"""The ``scicumulus`` command."""

from __future__ import annotations

import secrets
import signal
import socket
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import click

from scicumulus import __version__
from scicumulus.cloud import (
    CloudError,
    CloudProvider,
    Machine,
    SizingRequest,
    VmRequest,
    WorkerLaunch,
    load_provider,
    load_sizer,
)
from scicumulus.cloud.base import check_cluster_name
from scicumulus.engine.coordinator import Coordinator, Event, ExecutionError, RunSummary
from scicumulus.engine.local import run_local
from scicumulus.model import Status, WorkflowSpec
from scicumulus.provenance import DatabaseError, ProvenanceStore, default_store_dir, open_store
from scicumulus.rpc.server import DEFAULT_LEASE, DEFAULT_PORT, serve
from scicumulus.rpc.worker import Worker, WorkerError
from scicumulus.runner import ActivationResult, ActivationTask
from scicumulus.spec import SpecError, read_spec, write_spec

DB_HELP = (
    "Provenance database: an SQLite store folder or a postgresql://USER@HOST/DATABASE URL "
    "(default: $SCICUMULUS_DB, else .scicumulus in the experiment directory). "
    "Leave the password out of the URL and set PGPASSWORD instead."
)


def _read(source: Path, strict: bool = False, repairs: bool = True) -> WorkflowSpec:
    try:
        spec = read_spec(source, strict=strict)
    except SpecError as e:
        raise click.ClickException(str(e)) from e
    for repair in spec.repairs if repairs else []:
        click.echo(f"{repair.code}: {repair.message}", err=True)
    return spec


def _store(spec: WorkflowSpec, db: str | None) -> ProvenanceStore:
    try:
        return open_store(db if db is not None else default_store_dir(spec))
    except DatabaseError as e:
        raise click.ClickException(str(e)) from e


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="scicumulus")
def main() -> None:
    """Run SciCumulus workflows and query their provenance."""


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write the converted file here instead of to standard output.",
)
@click.option("--strict", is_flag=True, help="Fail on legacy faults instead of repairing them.")
@click.option("--check", is_flag=True, help="Only read the file and report what was repaired.")
def convert(source: Path, output: Path | None, strict: bool, check: bool) -> None:
    """Convert a legacy SciCumulus.xml into a clean file in the same format.

    Known faults of the original files (placeholders, a stray quote, unnamed dependent
    relations, dataset names in the wrong case) are repaired and listed on standard error.
    """
    spec = _read(source, strict)
    if check:
        activities = ", ".join(f"{a.tag} ({a.operator})" for a in spec.conceptual.activities)
        click.echo(f"{spec.conceptual.tag}: {activities}; {len(spec.repairs)} repair(s) or default(s)")
        return
    if output is not None and output.resolve() == source.resolve():
        raise click.ClickException("refusing to overwrite the original file; choose another output")
    text = write_spec(spec, output)
    if output is None:
        click.echo(text, nl=False)
    else:
        output.write_text(text, encoding="utf-8")
        click.echo(f"wrote {output}", err=True)


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--db", envvar="SCICUMULUS_DB", help=DB_HELP)
@click.option(
    "--delete", is_flag=True, help="Remove the workflow, all its executions and its relation tables."
)
def setup(source: Path, db: str | None, delete: bool) -> None:
    """Register a workflow in the provenance catalog and create its relation tables.

    'scicumulus run' does this by itself; use setup to prepare a database in advance,
    or with --delete to remove a workflow (the original SciCumulusSetup -i and -d).
    """
    spec = _read(source)
    store = _store(spec, db)
    try:
        if delete:
            found = store.delete_workflow(spec.schema)
            click.echo(f"{'deleted' if found else 'not registered:'} {spec.schema} in {store.location}")
            return
        registration = store.register_workflow(spec)
    except DatabaseError as e:
        raise click.ClickException(str(e)) from e
    finally:
        store.close()
    if registration.created:
        click.echo(
            f"registered {registration.tag}: {len(registration.actids)} activities, "
            f"{len(registration.relids)} relation tables in {store.location}"
        )
    elif registration.updated:
        click.echo(f"{registration.tag} was registered; updated {', '.join(registration.updated)}")
    else:
        click.echo(f"{registration.tag} is already registered in {store.location}")


# exit statuses of 'scicumulus run'
EXIT_FAILED_ACTIVATIONS = 3
EXIT_INTERRUPTED = 130


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--db", envvar="SCICUMULUS_DB", help=DB_HELP)
@click.option(
    "--cores",
    type=click.IntRange(min=1),
    help="Activations to run at the same time (default: cores of <constraint>, else one per CPU).",
)
@click.option(
    "--exec-tag",
    envvar="SCICUMULUS_EXEC_TAG",
    help="Execution tag (default: $SCICUMULUS_EXEC_TAG, else workflow_exectag). Running a tag again "
    "resumes it.",
)
@click.option("--restart", is_flag=True, help="Delete the execution with this tag first and start over.")
@click.option("-v", "--verbose", is_flag=True, help="Report every activation.")
@click.option("-q", "--quiet", is_flag=True, help="Report only the summary and errors.")
def run(
    source: Path,
    db: str | None,
    cores: int | None,
    exec_tag: str | None,
    restart: bool,
    verbose: bool,
    quiet: bool,
) -> None:
    """Run a workflow on this machine (local mode), or resume it.

    Exit status: 0 when every activation finished, 3 when the workflow finished but some
    activations failed max_failure times, 1 when the execution stopped, 130 when interrupted.
    """
    spec = _read(source)
    store = _store(spec, db)

    on_event = _event_printer(quiet)

    def on_result(task: ActivationTask, result: ActivationResult) -> None:
        if verbose and not quiet:
            seconds = (result.end - result.start).total_seconds()
            outcome = f"{len(result.tuples)} tuple(s)" if result.succeeded else f"failed: {result.error}"
            click.echo(
                f"{task.activity}: activation {task.taskid} in {task.workspace} ({seconds:.1f} s): {outcome}",
                err=True,
            )

    _stop_on_sigterm()
    try:
        summary = run_local(
            spec,
            store,
            cores=cores,
            exec_tag=exec_tag,
            restart=restart,
            on_event=on_event,
            on_result=on_result,
        )
    except (ExecutionError, DatabaseError) as e:
        raise click.ClickException(str(e)) from e
    except KeyboardInterrupt:
        click.echo("interrupted: run the same command again to resume this execution", err=True)
        sys.exit(EXIT_INTERRUPTED)
    finally:
        store.close()
    _finish(spec, summary)


def _event_printer(quiet: bool) -> Callable[[Event], None]:
    def on_event(event: Event) -> None:
        if event.kind == "warning":
            click.echo(f"warning: {event.message}", err=True)
        elif not quiet:
            click.echo(event.message, err=True)

    return on_event


def _stop_on_sigterm() -> None:
    """Handle SIGTERM (docker stop, kill) like Ctrl-C, so running commands are stopped too."""

    def interrupt(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, interrupt)


def _warn_without_token(listen: str, token: str | None, on_event: Callable[[Event], None]) -> None:
    host = listen.rpartition(":")[0]
    if not token and host not in ("127.0.0.1", "localhost", "[::1]"):
        on_event(
            Event(
                "warning",
                f"no --token: any client that reaches {listen} can join as a worker; "
                "set SCICUMULUS_TOKEN on the coordinator and the workers",
            )
        )


def _finish(spec: WorkflowSpec, summary: RunSummary) -> None:
    _print_summary(spec, summary)
    if summary.aborted is not None:
        click.echo(summary.aborted, err=True)
        sys.exit(1)
    if summary.failed_activations:
        sys.exit(EXIT_FAILED_ACTIVATIONS)


def _print_summary(spec: WorkflowSpec, summary: RunSummary) -> None:
    state = "finished" if summary.finished else "stopped"
    click.echo(
        f"{summary.workflow}: execution {summary.exec_tag} (id {summary.ewkfid}) {state} "
        f"in {summary.elapsed:.1f} s"
    )
    rows = [("activity", "operator", "status", "activations", "finished", "failed", "output")]
    for a in summary.activities:
        activity = spec.conceptual.activity(a.tag)
        output = activity.outputs[0].name if activity is not None else ""
        rows.append(
            (
                a.tag,
                str(a.operator),
                str(a.status),
                "-" if a.operator.is_query else str(a.activations),
                "-" if a.operator.is_query else str(a.finished),
                "-" if a.operator.is_query else str(a.failed),
                f"{a.outputs} tuple(s) in {output}" if a.status is not Status.BLOCKED else "",
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        click.echo("  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip())
    click.echo(f"provenance: {summary.store}")


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--listen",
    default=f"0.0.0.0:{DEFAULT_PORT}",
    show_default=True,
    help="Address and port to serve workers on (port 0: any free port, reported on start).",
)
@click.option("--db", envvar="SCICUMULUS_DB", help=DB_HELP)
@click.option(
    "--exec-tag",
    envvar="SCICUMULUS_EXEC_TAG",
    help="Execution tag (default: $SCICUMULUS_EXEC_TAG, else workflow_exectag). Running a tag again "
    "resumes it.",
)
@click.option("--restart", is_flag=True, help="Delete the execution with this tag first and start over.")
@click.option(
    "--lease",
    type=click.FloatRange(min=1.0),
    default=DEFAULT_LEASE,
    show_default=True,
    help="Seconds without word from a worker before its activations go to other workers.",
)
@click.option(
    "--token",
    envvar="SCICUMULUS_TOKEN",
    help="Shared secret that workers must present (default: $SCICUMULUS_TOKEN).",
)
@click.option("-q", "--quiet", is_flag=True, help="Report only the summary and errors.")
def coordinator(
    source: Path,
    listen: str,
    db: str | None,
    exec_tag: str | None,
    restart: bool,
    lease: float,
    token: str | None,
    quiet: bool,
) -> None:
    """Coordinate a workflow run by workers on other machines (cluster mode), or resume it.

    Workers join with 'scicumulus worker HOST:PORT'. The workflow and experiment directories
    must be on storage that every worker sees at the same path. The coordinator exits when the
    execution is over, with the exit status of 'scicumulus run'.
    """
    spec = _read(source)
    store = _store(spec, db)
    on_event = _event_printer(quiet)
    _warn_without_token(listen, token, on_event)
    _stop_on_sigterm()
    try:
        run = Coordinator(spec, store, exec_tag=exec_tag, restart=restart, on_event=on_event)
        run.open()
        summary = serve(run, listen=listen, lease=lease, token=token, on_event=on_event)
    except (ExecutionError, DatabaseError, OSError) as e:
        raise click.ClickException(str(e)) from e
    except KeyboardInterrupt:
        click.echo("interrupted: start the coordinator again to resume this execution", err=True)
        sys.exit(EXIT_INTERRUPTED)
    finally:
        store.close()
    _finish(spec, summary)


@main.command()
@click.argument("address", metavar="COORDINATOR")
@click.option(
    "--slots", type=click.IntRange(min=1), help="Activations to run at the same time (default: one per CPU)."
)
@click.option("--name", help="Name shown in the provenance (default: HOSTNAME-PID).")
@click.option(
    "--token",
    envvar="SCICUMULUS_TOKEN",
    help="Shared secret of the coordinator (default: $SCICUMULUS_TOKEN).",
)
@click.option(
    "--connect-timeout",
    type=click.FloatRange(min=0.0),
    default=60.0,
    show_default=True,
    help="Seconds to keep trying while the coordinator cannot be reached.",
)
@click.option(
    "--persistent",
    is_flag=True,
    help="Keep running: after an execution, or when the coordinator goes away, wait for the next "
    "coordinator at COORDINATOR (for a standing cluster). --connect-timeout does not apply.",
)
@click.option("-q", "--quiet", is_flag=True, help="Report only errors.")
def worker(
    address: str,
    slots: int | None,
    name: str | None,
    token: str | None,
    connect_timeout: float,
    persistent: bool,
    quiet: bool,
) -> None:
    """Run activations for a coordinator at COORDINATOR (HOST:PORT) until its execution is over.

    With --persistent the worker serves one execution after another until it is stopped (Ctrl-C
    or SIGTERM); stopped while it waits for work, it exits with status 0.
    """

    def on_event(message: str) -> None:
        if not quiet:
            click.echo(message, err=True)

    _stop_on_sigterm()
    node = Worker(
        address,
        slots=slots,
        name=name,
        token=token,
        connect_timeout=connect_timeout,
        persistent=persistent,
        on_event=on_event,
    )
    try:
        node.run()
    except WorkerError as e:
        raise click.ClickException(str(e)) from e
    except KeyboardInterrupt:
        if persistent and node.idle:
            click.echo("stopped", err=True)
            return
        click.echo("interrupted: the coordinator hands this worker's activations to others", err=True)
        sys.exit(EXIT_INTERRUPTED)


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("sql")
@click.option("--db", envvar="SCICUMULUS_DB", help=DB_HELP)
def query(source: Path, sql: str, db: str | None) -> None:
    """Run a read-only SQL query over a workflow's relations and the catalog.

    Unqualified table names are the workflow's relations (omod1act1); the catalog is in
    public (public.eactivation). Rows are printed separated by ';', with a header line.
    """
    spec = _read(source)
    store = _store(spec, db)
    try:
        columns, rows = store.db.read_query(spec.schema, sql)
    except DatabaseError as e:
        raise click.ClickException(str(e)) from e
    finally:
        store.close()
    click.echo(";".join(columns))
    for row in rows:
        click.echo(";".join(_text(v) for v in row))


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


# -- the web interface ------------------------------------------------------------------------------
@main.command()
@click.argument("paths", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option("--host", default="127.0.0.1", show_default=True, help="Address to listen on.")
@click.option("--port", default=8000, show_default=True, type=click.IntRange(0, 65535), help="Port.")
@click.option("--db", envvar="SCICUMULUS_DB", help=DB_HELP)
@click.option(
    "--read-only", is_flag=True, help="Only show provenance: do not save workflow files or start executions."
)
@click.option("--open/--no-open", "open_browser", default=False, help="Open the interface in a browser.")
def ui(
    paths: tuple[Path, ...], host: str, port: int, db: str | None, read_only: bool, open_browser: bool
) -> None:
    """Serve the web interface for the workflows found in PATHS (default: this folder).

    PATHS are folders searched for SciCumulus.xml files, or the files themselves. Each workflow's
    provenance is read where 'scicumulus run' keeps it: --db when given, else the SQLite store in
    its experiment folder. Anyone who can reach the address can run commands through the workflows
    it saves and starts, so it listens on this machine only unless --host says otherwise.
    """
    try:
        import uvicorn

        from scicumulus.web.api import STATIC, create_app
        from scicumulus.web.workspace import Workspace
    except ImportError as e:
        raise click.ClickException(
            f"the web interface needs the 'ui' extra ({e.name} is missing): "
            "uv sync --extra ui, or pip install 'scicumulus[ui]'"
        ) from e
    workspace = Workspace(list(paths) or [Path.cwd()], db=db)
    found = workspace.entries()
    click.echo(
        f"{len(found)} workflow{'s' if len(found) != 1 else ''} found in "
        + ", ".join(map(str, workspace.paths))
    )
    if host not in ("127.0.0.1", "localhost", "::1") and not read_only:
        click.echo(
            f"warning: listening on {host}: whoever reaches it can save workflows and start executions "
            "(their commands run as you); add --read-only to only show provenance",
            err=True,
        )
    if not (STATIC / "index.html").is_file():
        click.echo(
            "note: the pages are not built (npm run build in ui/); only the API at /api is served", err=True
        )
    app = create_app(workspace, allow_changes=not read_only)
    shown = f"[{host}]" if ":" in host else host
    url = f"http://{shown}:{port}/"
    click.echo(f"SciCumulus interface at {url} (Ctrl+C stops it)")
    if open_browser:
        import webbrowser

        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


# -- cloud mode -------------------------------------------------------------------------------------
@main.group()
def cloud() -> None:
    """Cloud mode: the workers run on machines from a provider.

    Built-in providers: static (your machines, over SSH), docker (containers on a Docker engine)
    and aws (EC2); others plug in as packages. 'cloud run' starts the machines, coordinates the
    execution on them and stops them. 'up', 'status' and 'down' keep a cluster of persistent
    workers for 'scicumulus coordinator' runs. As in cluster mode, the workflow and experiment
    folders must be on storage that every machine sees at the same path.
    """


def _cloud_options(command: Callable[..., None]) -> Callable[..., None]:
    command = click.option(
        "--cluster", help="Cluster name (default: the file's cluster_name, else the workflow tag)."
    )(command)
    command = click.option(
        "-o",
        "--option",
        "options",
        multiple=True,
        metavar="KEY=VALUE",
        help="A provider option (repeat it); see the README for each provider's.",
    )(command)
    command = click.option(
        "--provider", required=True, help="Where the machines come from: static, docker, aws, or a plugin."
    )(command)
    return click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))(command)


def _sizing_options(command: Callable[..., None]) -> Callable[..., None]:
    command = click.option(
        "--yes", is_flag=True, help="Do not ask before starting machines that cost money."
    )(command)
    command = click.option(
        "--sizer", default="fixed", show_default=True, help="How the machines are chosen (or a plugin)."
    )(command)
    command = click.option(
        "--vm-type", help="Machine type, for the fixed sizer (default: the file's first <vm>)."
    )(command)
    command = click.option(
        "--slots",
        type=click.IntRange(min=1),
        help="Slots per worker (default: the cores of its <vm>, else 1).",
    )(command)
    return click.option(
        "--workers", type=click.IntRange(min=1), help="Machines to start, for the fixed sizer (default 2)."
    )(command)


def _provider(name: str, options: tuple[str, ...]) -> CloudProvider:
    values = {}
    for option in options:
        key, sep, value = option.partition("=")
        if not sep or not key:
            raise click.BadParameter(f"{option!r} is not KEY=VALUE", param_hint="-o")
        values[key.strip()] = value
    try:
        return load_provider(name, values)
    except CloudError as e:
        raise click.ClickException(str(e)) from e


def _cluster(spec: WorkflowSpec, cluster: str | None) -> str:
    name = cluster or (spec.cloud.cluster_name if spec.cloud and spec.cloud.cluster_name else None)
    try:
        return check_cluster_name(name or spec.conceptual.tag)
    except CloudError as e:
        raise click.ClickException(f"{e}: choose one with --cluster") from e


def _plan(
    spec: WorkflowSpec,
    provider: CloudProvider,
    sizer: str,
    request: SizingRequest,
    yes: bool,
) -> list[VmRequest]:
    try:
        plan = [r for r in load_sizer(sizer).size(request) if r.count > 0]
    except CloudError as e:
        raise click.ClickException(str(e)) from e
    if not plan:
        raise click.ClickException(f"the {sizer} sizer chose no machines")
    described = ", ".join(f"{r.count} x {r.vm_type or provider.name} ({r.slots} slot(s))" for r in plan)
    if provider.costs_money and not yes:
        click.confirm(f"Start {described} on {provider.name}? They cost money until stopped.", abort=True)
    return plan


def _address(advertise: str | None, provider: CloudProvider, port: int) -> str:
    """HOST:PORT the machines reach the coordinator at."""
    host = advertise or provider.coordinator_host or socket.getfqdn()
    tail = host.rpartition(":")[2]
    return host if ":" in host and tail.isdigit() and not host.endswith("]") else f"{host}:{port}"


def _print_machines(machines: list[Machine]) -> None:
    rows = [("name", "state", "type", "address", "id")]
    rows += [(m.name, m.state, m.vm_type, m.address, m.id) for m in sorted(machines, key=lambda m: m.name)]
    widths = [max(len(r[i]) for r in rows) for i in range(5)]
    for row in rows:
        click.echo("  ".join(v.ljust(w) for v, w in zip(row, widths, strict=True)).rstrip())


def _stop_cluster(provider: CloudProvider, cluster: str) -> None:
    try:
        stopped = provider.stop(cluster)
    except CloudError as e:
        click.echo(f"could not stop the machines of cluster {cluster}: {e}", err=True)
        click.echo(f"stop them with 'scicumulus cloud down' (cluster {cluster})", err=True)
        return
    click.echo(f"cluster {cluster}: {len(stopped)} machine(s) stopped", err=True)


@cloud.command("run")
@_cloud_options
@_sizing_options
@click.option("--listen", default=f"0.0.0.0:{DEFAULT_PORT}", show_default=True, help="Coordinator address.")
@click.option(
    "--advertise",
    help="HOST or HOST:PORT at which the machines reach this coordinator (default: the provider's, "
    "else this machine's name; the port of --listen).",
)
@click.option("--db", envvar="SCICUMULUS_DB", help=DB_HELP)
@click.option(
    "--exec-tag",
    envvar="SCICUMULUS_EXEC_TAG",
    help="Execution tag (default: $SCICUMULUS_EXEC_TAG, else workflow_exectag). Running a tag again "
    "resumes it.",
)
@click.option("--restart", is_flag=True, help="Delete the execution with this tag first and start over.")
@click.option(
    "--token",
    envvar="SCICUMULUS_TOKEN",
    help="Shared secret of the coordinator and the workers (default: $SCICUMULUS_TOKEN, else a new one).",
)
@click.option("--keep", is_flag=True, help="Leave the machines running afterwards ('cloud down' stops them).")
@click.option("-q", "--quiet", is_flag=True, help="Report only the summary and errors.")
def cloud_run(
    source: Path,
    provider: str,
    options: tuple[str, ...],
    cluster: str | None,
    workers: int | None,
    slots: int | None,
    vm_type: str | None,
    sizer: str,
    yes: bool,
    listen: str,
    advertise: str | None,
    db: str | None,
    exec_tag: str | None,
    restart: bool,
    token: str | None,
    keep: bool,
    quiet: bool,
) -> None:
    """Start machines, run a workflow on them as the coordinator, then stop them.

    The exit status is that of 'scicumulus run'. Run the same command again to resume an
    interrupted execution.
    """
    spec = _read(source)
    name = _cluster(spec, cluster)
    machines = _provider(provider, options)
    store = _store(spec, db)
    try:
        plan = _plan(spec, machines, sizer, SizingRequest(spec, workers, slots, vm_type, store), yes)
        existing = machines.machines(name)
    except CloudError as e:
        store.close()
        raise click.ClickException(str(e)) from e
    except BaseException:
        store.close()
        raise
    if existing:
        store.close()
        raise click.ClickException(
            f"cluster {name} already has machines: run 'scicumulus coordinator' for them, or stop "
            "them with 'scicumulus cloud down'"
        )
    on_event = _event_printer(quiet)
    token = token or secrets.token_urlsafe(24)
    started = False

    def start(port: int) -> None:
        nonlocal started
        launch = WorkerLaunch(spec, name, _address(advertise, machines, port), token)
        started = True
        up = machines.start(launch, plan)
        on_event(
            Event(
                "execution",
                f"cluster {name}: started {len(up)} {provider} machine(s) for {launch.coordinator}",
            )
        )

    _stop_on_sigterm()
    try:
        run = Coordinator(spec, store, exec_tag=exec_tag, restart=restart, on_event=on_event)
        run.open()
        summary = serve(run, listen=listen, token=token, on_event=on_event, on_ready=start)
    except (ExecutionError, DatabaseError, OSError, CloudError) as e:
        raise click.ClickException(str(e)) from e
    except KeyboardInterrupt:
        click.echo("interrupted: run the same command again to resume this execution", err=True)
        sys.exit(EXIT_INTERRUPTED)
    finally:
        if started and not keep:
            _stop_cluster(machines, name)
        store.close()
    if keep:
        click.echo(
            f"cluster {name}: the machines keep running ('scicumulus cloud down' stops them)", err=True
        )
    _finish(spec, summary)


@cloud.command("up")
@_cloud_options
@_sizing_options
@click.option(
    "--advertise",
    help=f"HOST or HOST:PORT at which the machines reach the coordinator (default: the provider's, else "
    f"this machine's name; port {DEFAULT_PORT}).",
)
@click.option("--token", envvar="SCICUMULUS_TOKEN", help="Shared secret (default: $SCICUMULUS_TOKEN).")
def cloud_up(
    source: Path,
    provider: str,
    options: tuple[str, ...],
    cluster: str | None,
    workers: int | None,
    slots: int | None,
    vm_type: str | None,
    sizer: str,
    yes: bool,
    advertise: str | None,
    token: str | None,
) -> None:
    """Start machines with persistent workers, for coordinators started later.

    Run 'scicumulus coordinator FILE' where the machines reach it; the workers serve one
    execution after another until 'scicumulus cloud down'.
    """
    spec = _read(source)
    name = _cluster(spec, cluster)
    machines = _provider(provider, options)
    plan = _plan(spec, machines, sizer, SizingRequest(spec, workers, slots, vm_type), yes)
    launch = WorkerLaunch(spec, name, _address(advertise, machines, DEFAULT_PORT), token)
    try:
        if machines.machines(name):
            raise CloudError(f"cluster {name} already has machines ('scicumulus cloud status')")
        up = machines.start(launch, plan)
    except CloudError as e:
        raise click.ClickException(str(e)) from e
    _print_machines(up)
    click.echo(f"cluster {name}: workers wait for a coordinator at {launch.coordinator}", err=True)
    if not token:
        click.echo("no --token: start the coordinator without one, on a trusted network", err=True)


@cloud.command("status")
@_cloud_options
def cloud_status(source: Path, provider: str, options: tuple[str, ...], cluster: str | None) -> None:
    """List the machines of a cluster."""
    name = _cluster(_read(source, repairs=False), cluster)
    try:
        found = _provider(provider, options).machines(name)
    except CloudError as e:
        raise click.ClickException(str(e)) from e
    if found:
        _print_machines(found)
    else:
        click.echo(f"cluster {name} has no machines", err=True)


@cloud.command("down")
@_cloud_options
def cloud_down(source: Path, provider: str, options: tuple[str, ...], cluster: str | None) -> None:
    """Stop the machines of a cluster (a busy worker hands its activations back first)."""
    name = _cluster(_read(source, repairs=False), cluster)
    try:
        stopped = _provider(provider, options).stop(name)
    except CloudError as e:
        raise click.ClickException(str(e)) from e
    click.echo(f"cluster {name}: {len(stopped)} machine(s) stopped", err=True)
