"""The ``scicumulus`` command."""

from __future__ import annotations

import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import click

from scicumulus import __version__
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


def _read(source: Path, strict: bool = False) -> WorkflowSpec:
    try:
        spec = read_spec(source, strict=strict)
    except SpecError as e:
        raise click.ClickException(str(e)) from e
    for repair in spec.repairs:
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
    host = listen.rpartition(":")[0]
    if not token and host not in ("127.0.0.1", "localhost", "[::1]"):
        on_event(
            Event(
                "warning",
                f"no --token: any client that reaches {listen} can join as a worker; "
                "set SCICUMULUS_TOKEN on the coordinator and the workers",
            )
        )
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
