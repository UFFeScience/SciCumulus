"""The JSON API under ``/api`` and, when built, the interface's pages at ``/``."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, TypeVar

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Connection, select
from starlette.concurrency import run_in_threadpool

from scicumulus import __version__
from scicumulus.model import WorkflowSpec
from scicumulus.provenance import DatabaseError, ProvenanceStore
from scicumulus.provenance import tables as t
from scicumulus.spec import SpecError, parse_spec
from scicumulus.web import edit
from scicumulus.web import queries as q
from scicumulus.web import schemas as s
from scicumulus.web.runs import RunRefused, Runs
from scicumulus.web.workspace import SPEC_FILE, WorkflowEntry, WorkflowNotFound, Workspace

T = TypeVar("T")
EVENT_INTERVAL = 1.0  # seconds between checks for progress, for Server-Sent Events
STATIC = Path(__file__).parent / "static"


def create_app(workspace: Workspace, *, allow_changes: bool = True, static: Path | None = STATIC) -> FastAPI:
    """``allow_changes``: whether the interface may save workflow files and start executions."""
    runs = Runs(workspace.db)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await run_in_threadpool(runs.close)
        workspace.close()

    app = FastAPI(
        title="SciCumulus",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.workspace = workspace
    app.state.runs = runs

    for error, status in (
        (q.NotFound, 404),
        (WorkflowNotFound, 404),
        (LookupError, 404),
        (q.BadRequest, 400),
        (SpecError, 422),
        (RunRefused, 409),
        (DatabaseError, 503),
    ):
        app.add_exception_handler(error, _handler(status))

    # -- helpers ----------------------------------------------------------------------------------
    def entry_spec(wid: str) -> tuple[WorkflowEntry, WorkflowSpec]:
        entry = workspace.entry(wid)
        return entry, workspace.spec(entry)

    def store_of(spec: WorkflowSpec) -> ProvenanceStore:
        store = workspace.store(spec)
        if store is None:
            raise q.NotFound(f"workflow {spec.conceptual.tag} has not run yet: it has no provenance")
        return store

    @contextmanager
    def reading(store: ProvenanceStore) -> Iterator[Connection]:
        with store.db.engine.connect() as conn:
            try:
                yield conn
            finally:
                conn.rollback()

    def live(spec: WorkflowSpec, summary: s.ExecutionSummary) -> s.ExecutionSummary:
        if summary.state == "unfinished" and runs.live(spec.schema, summary.tag) is not None:
            summary.state = "running"
            if summary.started is not None:
                summary.elapsed = (datetime.now(UTC) - summary.started).total_seconds()
        return summary

    def summary_of(entry: WorkflowEntry) -> s.WorkflowSummary:
        try:
            spec = workspace.spec(entry)
        except SpecError as e:
            return s.WorkflowSummary(
                id=entry.id,
                tag=None,
                description="",
                file=entry.display_path,
                folder=str(entry.folder),
                activities=[],
                model=None,
                executions=0,
                last_execution=None,
                repairs=[],
                error=str(e),
            )
        executions: list[s.ExecutionSummary] = []
        error = None
        try:
            store = workspace.store(spec)
            if store is not None:
                with reading(store) as conn:
                    ids = q.execution_ids(conn, spec)
                    executions = [live(spec, x) for x in q.summaries(conn, ids[-1:]).values()]
                    count = len(ids)
            else:
                count = 0
        except DatabaseError as e:
            count, error = 0, str(e)
        return s.WorkflowSummary(
            id=entry.id,
            tag=spec.conceptual.tag,
            description=spec.conceptual.description,
            file=entry.display_path,
            folder=str(entry.folder),
            activities=[
                s.ActivityBrief(tag=a.tag, operator=a.operator.value) for a in spec.conceptual.activities
            ],
            model=spec.execution.exec_model.value,
            executions=count,
            last_execution=executions[0] if executions else None,
            repairs=[s.RepairOut(code=r.code, message=r.message) for r in spec.repairs],
            error=error,
        )

    def detail_of(entry: WorkflowEntry) -> s.WorkflowDetail:
        spec = workspace.spec(entry)
        ex = spec.execution
        editable, why = edit.to_input(spec)
        return s.WorkflowDetail(
            summary=summary_of(entry),
            environment=spec.environment,
            description=spec.conceptual.description,
            activities=[
                s.ActivityOut(
                    tag=a.tag,
                    operator=a.operator.value,
                    description=a.description,
                    activation=a.activation,
                    template=a.template,
                    extractor=a.extractor,
                    operands=list(a.operands),
                    relations=[
                        s.RelationOut(name=r.name, kind=q._kind(r), dependency=r.dependency)
                        for r in a.relations
                    ],
                    fields=[
                        s.FieldOut(
                            name=f.name,
                            type=f.type.value,
                            input=f.input,
                            output=f.output,
                            decimal_places=f.decimal_places,
                            operation=f.operation.value if f.operation else None,
                        )
                        for f in a.fields
                    ],
                )
                for a in spec.conceptual.activities
            ],
            execution=s.ExecutionSettingsOut(
                tag=ex.tag,
                exec_tag=ex.exec_tag,
                exec_model=ex.exec_model.value,
                expdir=ex.expdir,
                input_files=dict(ex.input_files),
                max_failure=ex.max_failure,
                user_interaction=ex.user_interaction,
                redundancy=ex.redundancy,
                reliability=ex.reliability,
                fail_on_nonzero_exit=ex.fail_on_nonzero_exit,
                cores=ex.cores,
            ),
            xml=edit.hide_secrets(entry.source.read_text(encoding="utf-8", errors="replace")),
            store=open_database_label(workspace.store_target(spec)),
            editable=editable,
            not_editable=why,
        )

    def changes_allowed() -> None:
        if not allow_changes:
            raise HTTPException(403, "this interface was started with --read-only")

    # -- the API ----------------------------------------------------------------------------------
    @app.get("/api/info")
    def info() -> s.Info:
        return s.Info(
            version=__version__,
            database=open_database_label(workspace.db) if workspace.db else "SQLite, one store per workflow",
            dialect="postgresql" if workspace.db else "sqlite",
            folders=[str(p) for p in workspace.paths],
            runs_allowed=allow_changes,
        )

    @app.get("/api/workflows")
    def workflows() -> list[s.WorkflowSummary]:
        return [summary_of(e) for e in workspace.entries()]

    @app.get("/api/workflows/{wid}")
    def workflow(wid: str) -> s.WorkflowDetail:
        return detail_of(workspace.entry(wid))

    @app.post("/api/workflows/{wid}/check")
    def check_workflow(wid: str, body: s.WorkflowIn) -> s.SpecCheck:
        entry, spec = entry_spec(wid)
        result, xml = edit.check(body, spec, entry.source)
        store = workspace.store(spec)
        if xml is not None and store is not None:
            changed = parse_spec(xml, source=entry.source)
            difference = store.conflict(changed)
            if difference is not None:
                result.warnings.append(
                    f"Workflow tag {changed.conceptual.tag!r} already has executions with another structure "
                    f"({difference}). Saving is fine, but running it then needs a new workflow tag, or "
                    "'scicumulus setup --delete' to delete the executions recorded under this one."
                )
        return result

    @app.put("/api/workflows/{wid}")
    def save_workflow(wid: str, body: s.WorkflowIn) -> s.WorkflowDetail:
        changes_allowed()
        entry, spec = entry_spec(wid)
        result, xml = edit.check(body, spec, entry.source)
        if xml is None:
            raise q.BadRequest("; ".join(result.errors))
        edit.save(entry.source, xml)
        workspace.forget(entry)
        return detail_of(entry)

    def new_destination(folder_name: str) -> Path:
        root = workspace.paths[0] if workspace.paths[0].is_dir() else workspace.paths[0].parent
        folder = (root / folder_name).resolve()
        if not folder.is_relative_to(root) or folder == root:
            raise q.BadRequest("the folder must be a new folder inside " + str(root))
        return folder / SPEC_FILE

    @app.post("/api/check")
    def check_new_workflow(body: s.NewWorkflowIn) -> s.SpecCheck:
        return edit.check(body.workflow, None, new_destination(body.folder))[0]

    @app.post("/api/workflows")
    def new_workflow(body: s.NewWorkflowIn) -> s.WorkflowDetail:
        changes_allowed()
        destination = new_destination(body.folder)
        if destination.exists():
            raise q.BadRequest(f"{destination} exists already")
        result, xml = edit.check(body.workflow, None, destination)
        if xml is None:
            raise q.BadRequest("; ".join(result.errors))
        edit.save(destination, xml)
        found = next((e for e in workspace.entries() if e.source == destination), None)
        if found is None:
            raise q.BadRequest(f"saved {destination}, but it is not inside the folders this interface shows")
        return detail_of(found)

    @app.get("/api/workflows/{wid}/executions")
    def executions(wid: str) -> list[s.ExecutionSummary]:
        _, spec = entry_spec(wid)
        store = workspace.store(spec)
        if store is None:
            return []
        with reading(store) as conn:
            found = q.summaries(conn, q.execution_ids(conn, spec))
        return [live(spec, x) for x in sorted(found.values(), key=lambda x: x.id, reverse=True)]

    @app.get("/api/workflows/{wid}/executions/{eid}")
    def execution(wid: str, eid: int) -> s.ExecutionDetail:
        _, spec = entry_spec(wid)
        store = store_of(spec)
        with reading(store) as conn:
            detail = q.execution_detail(conn, store, spec, eid, wid)
        live(spec, detail.summary)
        run = runs.live(spec.schema, detail.summary.tag)
        detail.run = run.out() if run else None
        return detail

    @app.get("/api/workflows/{wid}/executions/{eid}/attempts")
    def attempts(wid: str, eid: int) -> list[s.AttemptOut]:
        _, spec = entry_spec(wid)
        with reading(store_of(spec)) as conn:
            q.check_execution(conn, spec, eid)
            return q.attempts(conn, eid)

    @app.get("/api/workflows/{wid}/executions/{eid}/relations/{name}")
    def relation(
        wid: str,
        eid: int,
        name: str,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 50,
        where: str | None = None,
        order: str | None = None,
        desc: bool = False,
    ) -> s.RelationPage:
        _, spec = entry_spec(wid)
        store = store_of(spec)
        with reading(store) as conn:
            return q.relation_page(
                conn,
                store,
                spec,
                eid,
                name,
                offset=offset,
                limit=limit,
                where=where,
                order=order,
                descending=desc,
            )

    @app.get("/api/workflows/{wid}/executions/{eid}/relations/{name}/lineage")
    def lineage(wid: str, eid: int, name: str, key: int) -> list[s.LineageStep]:
        _, spec = entry_spec(wid)
        store = store_of(spec)
        with reading(store) as conn:
            return q.lineage(conn, store, spec, eid, name, key)

    @app.get("/api/workflows/{wid}/executions/{eid}/activations/{taskid}")
    def activation(wid: str, eid: int, taskid: int) -> s.ActivationDetail:
        _, spec = entry_spec(wid)
        store = store_of(spec)
        with reading(store) as conn:
            return q.activation_detail(conn, store, spec, eid, taskid)

    @app.get("/api/workflows/{wid}/executions/{eid}/activations/{taskid}/file")
    def activation_file(wid: str, eid: int, taskid: int, path: str) -> s.FileContent:
        _, spec = entry_spec(wid)
        with reading(store_of(spec)) as conn:
            return q.read_workspace_file(conn, spec, eid, taskid, path)

    @app.get("/api/workflows/{wid}/executions/{eid}/events")
    async def events(wid: str, eid: int, request: Request) -> StreamingResponse:
        _, spec = await run_in_threadpool(entry_spec, wid)
        store = store_of(spec)

        def look() -> tuple[Any, ...]:
            with reading(store) as conn:
                return (*q.fingerprint(conn, eid), runs.live(spec.schema, _tag(conn, eid)) is not None)

        async def stream() -> AsyncIterator[str]:
            last: tuple[Any, ...] | None = None
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                try:
                    now = await run_in_threadpool(look)
                except DatabaseError:
                    now = last or ()
                if now != last:
                    last = now
                    yield f"event: change\ndata: {json.dumps({'execution': eid})}\n\n"
                else:
                    yield ": still here\n\n"
                await asyncio.sleep(EVENT_INTERVAL)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/workflows/{wid}/compare")
    def compare(wid: str, a: int, b: int, relation: str | None = None) -> s.Comparison:
        _, spec = entry_spec(wid)
        store = store_of(spec)
        with reading(store) as conn:
            result = q.compare(conn, store, spec, a, b, relation)
        live(spec, result.a)
        live(spec, result.b)
        return result

    @app.get("/api/workflows/{wid}/tables")
    def tables(wid: str) -> list[s.TableOut]:
        _, spec = entry_spec(wid)
        with reading(store_of(spec)) as conn:
            return q.tables(conn, spec)

    @app.post("/api/workflows/{wid}/query")
    def query(wid: str, body: s.QueryIn) -> s.QueryOut:
        _, spec = entry_spec(wid)
        return q.run_sql(store_of(spec), spec, body.sql)

    @app.post("/api/workflows/{wid}/runs")
    def start_run(wid: str, body: s.RunIn) -> s.RunOut:
        changes_allowed()
        entry, spec = entry_spec(wid)
        return runs.start(entry, spec, body).out()

    @app.get("/api/runs")
    def list_runs() -> list[s.RunOut]:
        return [r.out() for r in runs.all()]

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: int) -> s.RunOut:
        return runs.get(run_id).out()

    @app.post("/api/runs/{run_id}/stop")
    def stop_run(run_id: int) -> s.RunOut:
        changes_allowed()
        return runs.stop(run_id).out()

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
    def unknown(rest: str) -> None:
        raise HTTPException(404, f"no API at /api/{rest}")

    if static is not None and (static / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=static / "assets", check_dir=False), name="assets")
        index = static / "index.html"

        @app.get("/{page:path}", include_in_schema=False)
        def page(page: str) -> FileResponse:
            candidate = (static / page).resolve()
            if page and candidate.is_file() and candidate.is_relative_to(static.resolve()):
                return FileResponse(candidate)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


def _tag(conn: Connection, ewkfid: int) -> str:
    return str(conn.execute(select(t.eworkflow.c.tagexec).where(t.eworkflow.c.ewkfid == ewkfid)).scalar())


def open_database_label(target: str) -> str:
    """Where provenance is kept, as shown to people (a URL without its password)."""
    return re.sub(r"://([^:@/]*):[^@/]*@", r"://\1@", target)


def _handler(status: int) -> Callable[[Request, Exception], Any]:
    def handle(request: Request, error: Exception) -> JSONResponse:
        message = str(error.args[0]) if isinstance(error, LookupError) and error.args else str(error)
        return JSONResponse({"detail": message}, status_code=status)

    return handle
