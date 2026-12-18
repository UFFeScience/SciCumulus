"""Questions the interface asks the provenance store. Everything here only reads.

Catalog tables are read through SQLAlchemy Core; relation tables and the SQL typed in the interface
go through :meth:`Database.read_query`, which runs in a read-only connection with a time limit.
"""

from __future__ import annotations

import bisect
import math
import statistics
import time
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Connection, func, inspect, select, text
from sqlalchemy.exc import DBAPIError

from scicumulus.model import Activity, FieldType, Relation, RelationType, Status, WorkflowSpec, key
from scicumulus.provenance import DatabaseError, ProvenanceStore
from scicumulus.provenance import tables as t
from scicumulus.web import schemas as s

QUERY_TIMEOUT = 10.0  # seconds, for SQL typed in the interface
MAX_ROWS = 10_000  # rows a query returns at most
MAX_SUMMARY_ROWS = 100_000  # rows read to summarize the fields of a relation
MAX_DIFFERENCES = 200
MAX_TEXT = 256 * 1024  # bytes of a workspace file shown
MAX_WORKSPACE_FILES = 500
HISTOGRAM_BINS = 20
FINAL = {Status.FINISHED.value, Status.FINISHED_WITH_ERROR.value, Status.ABORT.value}
ADDED_TABLES = {"eactivation_attempt", "scicumulus_sequence", "alembic_version"}
SUCCEEDED = "succeeded"

Row = list[float | int | str | None]


class NotFound(LookupError):
    pass


class BadRequest(ValueError):
    pass


# -- executions -------------------------------------------------------------------------------------
def execution_ids(conn: Connection, spec: WorkflowSpec) -> list[int]:
    w = t.eworkflow
    query = select(w.c.ewkfid).where(w.c.tag == spec.schema).order_by(w.c.ewkfid)
    return list(conn.execute(query).scalars())


def check_execution(conn: Connection, spec: WorkflowSpec, ewkfid: int) -> None:
    w = t.eworkflow
    tag = conn.execute(select(w.c.tag).where(w.c.ewkfid == ewkfid)).scalar()
    if tag != spec.schema:
        raise NotFound(f"workflow {spec.conceptual.tag} has no execution {ewkfid}")


def summaries(conn: Connection, ewkfids: Sequence[int]) -> dict[int, s.ExecutionSummary]:
    """One summary per execution, from four aggregate queries whatever the number of executions."""
    if not ewkfids:
        return {}
    w, ea, a, att = t.eworkflow, t.eactivity, t.eactivation, t.eactivation_attempt
    ids = list(ewkfids)
    tags = {i: tag for i, tag in conn.execute(select(w.c.ewkfid, w.c.tagexec).where(w.c.ewkfid.in_(ids)))}

    activities: dict[int, list[tuple[str | None, datetime | None, datetime | None]]] = defaultdict(list)
    for wkfid, status, start, end in conn.execute(
        select(ea.c.wkfid, ea.c.status, ea.c.starttime, ea.c.endtime).where(ea.c.wkfid.in_(ids))
    ):
        activities[wkfid].append((status, start, end))

    counts: dict[int, dict[str, int]] = defaultdict(dict)
    for wkfid, status, n in conn.execute(
        select(ea.c.wkfid, a.c.status, func.count())
        .select_from(a.join(ea, a.c.actid == ea.c.actid))
        .where(ea.c.wkfid.in_(ids))
        .group_by(ea.c.wkfid, a.c.status)
    ):
        counts[wkfid][status] = n

    tries: dict[int, tuple[int, datetime | None, datetime | None, datetime | None]] = {}
    joined = att.join(a, att.c.taskid == a.c.taskid).join(ea, a.c.actid == ea.c.actid)
    for wkfid, n, first, last_start, last_end in conn.execute(
        select(
            ea.c.wkfid,
            func.count(),
            func.min(att.c.starttime),
            func.max(att.c.starttime),
            func.max(att.c.endtime),
        )
        .select_from(joined)
        .where(ea.c.wkfid.in_(ids))
        .group_by(ea.c.wkfid)
    ):
        tries[wkfid] = (n, first, last_start, last_end)

    workers: dict[int, list[str]] = defaultdict(list)
    worker: str
    for wkfid, worker in conn.execute(
        select(ea.c.wkfid, att.c.worker)
        .select_from(joined)
        .where(ea.c.wkfid.in_(ids), att.c.worker.is_not(None))
        .distinct()
        .order_by(ea.c.wkfid, att.c.worker)
    ):
        workers[wkfid].append(worker)

    result = {}
    for i in ids:
        acts, count = activities.get(i, []), counts.get(i, {})
        n_attempts, first, last_start, last_end = tries.get(i, (0, None, None, None))
        state = _state(acts, count)
        starts = [start for _, start, _ in acts if start is not None]
        started = first or (min(starts) if starts else None)
        ends = [end for _, _, end in acts if end is not None]
        ended = max(ends) if ends and state in ("finished", "finished_with_errors") else None
        last_change = _latest([last_start, last_end, *ends, *starts])
        until = ended or last_change
        result[i] = s.ExecutionSummary(
            id=i,
            tag=tags.get(i, str(i)),
            state=state,
            started=started,
            ended=ended,
            last_change=last_change,
            elapsed=(until - started).total_seconds() if started and until else None,
            activations=sum(count.values()),
            finished=count.get(Status.FINISHED.value, 0),
            failed=count.get(Status.FINISHED_WITH_ERROR.value, 0),
            running=count.get(Status.RUNNING.value, 0),
            ready=count.get(Status.READY.value, 0) + count.get(Status.BLOCKED.value, 0),
            attempts=n_attempts,
            workers=workers.get(i, []),
        )
    return result


def _state(
    activities: list[tuple[str | None, datetime | None, datetime | None]], counts: dict[str, int]
) -> s.ExecutionState:
    if not activities and not counts:
        return "not_started"
    if activities and all(status in FINAL for status, _, _ in activities):
        failed = counts.get(Status.FINISHED_WITH_ERROR.value, 0) > 0 or any(
            status != Status.FINISHED.value for status, _, _ in activities
        )
        return "finished_with_errors" if failed else "finished"
    return "unfinished"


def _latest(values: Iterable[datetime | None]) -> datetime | None:
    present = [v for v in values if v is not None]
    return max(present) if present else None


def execution_detail(
    conn: Connection, store: ProvenanceStore, spec: WorkflowSpec, ewkfid: int, wid: str
) -> s.ExecutionDetail:
    check_execution(conn, spec, ewkfid)
    summary = summaries(conn, [ewkfid])[ewkfid]
    w, ea, a, ca = t.eworkflow, t.eactivity, t.eactivation, t.cactivity
    settings = conn.execute(select(w).where(w.c.ewkfid == ewkfid)).mappings().one()

    rows = conn.execute(
        select(ea.c.actid, ea.c.tag, ea.c.status, ea.c.starttime, ea.c.endtime, ca.c.atype)
        .select_from(ea.join(ca, ea.c.cactid == ca.c.actid, isouter=True))
        .where(ea.c.wkfid == ewkfid)
        .order_by(ea.c.actid)
    ).all()
    counts: dict[int, dict[str, int]] = defaultdict(dict)
    query = (
        select(a.c.actid, a.c.status, func.count())
        .select_from(a.join(ea, a.c.actid == ea.c.actid))
        .where(ea.c.wkfid == ewkfid)
        .group_by(a.c.actid, a.c.status)
    )
    for actid, status, n in conn.execute(query):
        counts[actid][status] = n
    durations = _durations(conn, ewkfid)

    activities = []
    for actid, tag, status, start, end, atype in rows:
        declared = spec.conceptual.activity(tag)
        count = counts.get(actid, {})
        times = durations.get(tag, [])
        activities.append(
            s.ActivityState(
                tag=tag,
                operator=atype or (declared.operator.value if declared else "?"),
                status=status,
                started=start,
                ended=end,
                inputs=[r.name for r in declared.inputs] if declared else [],
                outputs=[r.name for r in declared.outputs] if declared else [],
                activations=sum(count.values()),
                finished=count.get(Status.FINISHED.value, 0),
                failed=count.get(Status.FINISHED_WITH_ERROR.value, 0),
                running=count.get(Status.RUNNING.value, 0),
                ready=count.get(Status.READY.value, 0) + count.get(Status.BLOCKED.value, 0),
                median_seconds=statistics.median(times) if times else None,
            )
        )
    return s.ExecutionDetail(
        workflow=wid,
        summary=summary,
        exec_model=spec.execution.exec_model.value,
        max_failure=settings["maximumfailures"],
        reliability=settings["reliability"],
        redundancy=bool(settings["redundancy"]),
        user_interaction=bool(settings["userinteraction"]),
        expdir=settings["expdir"],
        activities=activities,
        relations=_relation_states(conn, spec, ewkfid),
    )


def _durations(conn: Connection, ewkfid: int) -> dict[str, list[float]]:
    """Seconds taken by the attempts that succeeded, per activity."""
    att, a, ea = t.eactivation_attempt, t.eactivation, t.eactivity
    query = (
        select(ea.c.tag, att.c.starttime, att.c.endtime)
        .select_from(att.join(a, att.c.taskid == a.c.taskid).join(ea, a.c.actid == ea.c.actid))
        .where(ea.c.wkfid == ewkfid, att.c.outcome == SUCCEEDED)
    )
    result: dict[str, list[float]] = defaultdict(list)
    for tag, start, end in conn.execute(query):
        if start is not None and end is not None:
            result[tag].append((end - start).total_seconds())
    return result


def _relation_states(conn: Connection, spec: WorkflowSpec, ewkfid: int) -> list[s.RelationState]:
    result = []
    for activity, relation in _relations(spec):
        try:
            tuples = conn.execute(
                text(f"SELECT count(*) FROM {_table(spec, relation)} WHERE ewkfid = :id"), {"id": ewkfid}
            ).scalar_one()
        except DBAPIError:
            tuples = 0
        result.append(
            s.RelationState(
                name=relation.name,
                kind=_kind(relation),
                activity=activity.tag,
                dependency=relation.dependency,
                tuples=tuples,
                fields=[f.name for f in activity.fields_of(relation)],
            )
        )
    return result


def _relations(spec: WorkflowSpec) -> list[tuple[Activity, Relation]]:
    return [(a, r) for a in spec.conceptual.activities for r in [*a.inputs, *a.outputs]]


def find_relation(spec: WorkflowSpec, name: str) -> tuple[Activity, Relation]:
    for activity, relation in _relations(spec):
        if relation.key == key(name):
            return activity, relation
    raise NotFound(f"workflow {spec.conceptual.tag} has no relation {name!r}")


def _kind(relation: Relation) -> Literal["Input", "Output"]:
    return "Input" if relation.type is RelationType.INPUT else "Output"


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table(spec: WorkflowSpec, relation: Relation) -> str:
    return f"{_quote(spec.schema)}.{_quote(relation.key)}"


# -- attempts (the timeline) ------------------------------------------------------------------------
def attempts(conn: Connection, ewkfid: int, taskid: int | None = None) -> list[s.AttemptOut]:
    att, a, ea, m = t.eactivation_attempt, t.eactivation, t.eactivity, t.emachine
    query = (
        select(
            att.c.taskid,
            att.c.attempt,
            ea.c.tag,
            att.c.worker,
            att.c.slot,
            m.c.hostname,
            att.c.starttime,
            att.c.endtime,
            att.c.exitstatus,
            att.c.outcome,
            att.c.error,
        )
        .select_from(
            att.join(a, att.c.taskid == a.c.taskid)
            .join(ea, a.c.actid == ea.c.actid)
            .join(m, att.c.machineid == m.c.machineid, isouter=True)
        )
        .where(ea.c.wkfid == ewkfid)
        .order_by(att.c.starttime, att.c.taskid, att.c.attempt)
    )
    if taskid is not None:
        query = query.where(att.c.taskid == taskid)
    return [
        s.AttemptOut(
            taskid=r[0],
            attempt=r[1],
            activity=r[2],
            worker=r[3],
            slot=r[4],
            machine=r[5],
            started=r[6],
            ended=r[7],
            exit_status=r[8],
            outcome=r[9],
            error=r[10],
        )
        for r in conn.execute(query)
    ]


# -- relations --------------------------------------------------------------------------------------
@dataclass(slots=True)
class Ranges:
    """The key ranges of one relation that each activation read or wrote (``ekeyspace``)."""

    starts: list[int] = field(default_factory=list)
    entries: list[tuple[int, int, int]] = field(default_factory=list)  # (iik, fik, taskid), sorted

    def add(self, first: int, last: int, taskid: int) -> None:
        self.entries.append((first, last, taskid))

    def done(self) -> Ranges:
        self.entries.sort()
        self.starts = [e[0] for e in self.entries]
        return self

    def find(self, value: int) -> int | None:
        i = bisect.bisect_right(self.starts, value) - 1
        if i >= 0 and self.entries[i][0] <= value <= self.entries[i][1]:
            return self.entries[i][2]
        return None


def _keyspace(conn: Connection, ewkfid: int, relation: str | None = None) -> list[tuple[Any, ...]]:
    k, a, ea = t.ekeyspace, t.eactivation, t.eactivity
    query = (
        select(k.c.taskid, k.c.relationname, k.c.relationtype, k.c.iik, k.c.fik, a.c.status, ea.c.tag)
        .select_from(k.join(a, k.c.taskid == a.c.taskid).join(ea, a.c.actid == ea.c.actid))
        .where(ea.c.wkfid == ewkfid)
    )
    if relation is not None:
        query = query.where(k.c.relationname == relation)
    return list(conn.execute(query))


def relation_page(
    conn: Connection,
    store: ProvenanceStore,
    spec: WorkflowSpec,
    ewkfid: int,
    name: str,
    *,
    offset: int = 0,
    limit: int = 50,
    where: str | None = None,
    order: str | None = None,
    descending: bool = False,
) -> s.RelationPage:
    check_execution(conn, spec, ewkfid)
    activity, relation = find_relation(spec, name)
    output = relation.type is RelationType.OUTPUT
    fields = activity.fields_of(relation)
    columns = ["ik", *(["ok"] if output else []), *[f.key for f in fields]]
    sort = (order or ("ok" if output else "ik")).lower()
    if sort not in columns:
        raise BadRequest(f"no column {order!r} in {relation.name}")
    condition = f"ewkfid = {int(ewkfid)}"
    if where and where.strip():
        if ";" in where:
            raise BadRequest("the filter is one condition: leave out ';'")
        condition += f" AND ({where})"
    table = _table(spec, relation)
    listed = ", ".join(_quote(c) for c in columns)
    direction = "DESC" if descending else "ASC"
    _, counted = _read(store, spec, f"SELECT count(*) FROM {table} WHERE {condition}")
    total = int(counted[0][0])
    _, rows = _read(
        store,
        spec,
        f"SELECT {listed} FROM {table} WHERE {condition} ORDER BY {_quote(sort)} {direction}, "
        f"{_quote(columns[1] if output else 'ik')} LIMIT {int(limit)} OFFSET {int(offset)}",
    )

    ranges = Ranges()
    for taskid, _, rtype, iik, fik, _, _ in _keyspace(conn, ewkfid, relation.key):
        if rtype == relation.type.value and iik is not None and fik is not None:
            ranges.add(iik, fik, taskid)
    ranges.done()
    position = 1 if output else 0
    activations = [ranges.find(int(r[position])) if r[position] is not None else None for r in rows]

    summaries_ = _field_summaries(store, spec, table, condition, fields)
    missing = _missing_outputs(conn, ewkfid, activity) if output else []
    return s.RelationPage(
        name=relation.name,
        kind=_kind(relation),
        activity=activity.tag,
        table=f"{spec.schema}.{relation.key}",
        total=total,
        offset=offset,
        columns=columns,
        rows=[[_value(v) for v in r] for r in rows],
        activations=activations,
        fields=summaries_,
        missing=missing,
    )


def _read(store: ProvenanceStore, spec: WorkflowSpec, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    try:
        return store.db.read_query(spec.schema, sql, timeout=QUERY_TIMEOUT)
    except DatabaseError as e:
        raise BadRequest(str(e)) from e


def _field_summaries(
    store: ProvenanceStore, spec: WorkflowSpec, table: str, condition: str, fields: Sequence[Any]
) -> list[s.FieldSummary]:
    if not fields:
        return []
    listed = ", ".join(_quote(f.key) for f in fields)
    _, rows = _read(store, spec, f"SELECT {listed} FROM {table} WHERE {condition} LIMIT {MAX_SUMMARY_ROWS}")
    result = []
    for i, f in enumerate(fields):
        values = [r[i] for r in rows if r[i] is not None]
        numbers = [float(v) for v in values if isinstance(v, int | float | Decimal)]
        numeric = f.type is FieldType.FLOAT and numbers and len(numbers) == len(values)
        low = min(numbers) if numeric else None
        high = max(numbers) if numeric else None
        result.append(
            s.FieldSummary(
                name=f.name,
                type=f.type.value,
                distinct=len(set(values)),
                minimum=low,
                maximum=high,
                bins=_histogram(numbers, low, high) if numeric and low is not None else [],
            )
        )
    return result


def _histogram(values: list[float], low: float, high: float | None) -> list[int]:
    assert high is not None
    if high == low:
        return [len(values)]
    bins = [0] * HISTOGRAM_BINS
    width = (high - low) / HISTOGRAM_BINS
    for v in values:
        bins[min(int((v - low) / width), HISTOGRAM_BINS - 1)] += 1
    return bins


def _missing_outputs(conn: Connection, ewkfid: int, activity: Activity) -> list[s.MissingOutput]:
    """Activations of the activity that ended with an error, so wrote no output."""
    result = []
    for taskid, _, rtype, iik, _, status, tag in _keyspace(conn, ewkfid):
        if tag == activity.tag and rtype == RelationType.INPUT.value and status in FINAL - {"FINISHED"}:
            result.append(s.MissingOutput(ik=iik, taskid=taskid, status=status))
    return sorted(result, key=lambda m: m.ik)


def _rows_between(
    store: ProvenanceStore,
    spec: WorkflowSpec,
    ewkfid: int,
    relation: Relation,
    activity: Activity,
    first: int,
    last: int,
) -> s.TupleOut:
    output = relation.type is RelationType.OUTPUT
    columns = ["ik", *(["ok"] if output else []), *[f.key for f in activity.fields_of(relation)]]
    keycol = "ok" if output else "ik"
    names, rows = _read(
        store,
        spec,
        f"SELECT {', '.join(_quote(c) for c in columns)} FROM {_table(spec, relation)} "
        f"WHERE ewkfid = {int(ewkfid)} AND {keycol} BETWEEN {int(first)} AND {int(last)} "
        f"ORDER BY {keycol} LIMIT 1000",
    )
    return s.TupleOut(relation=relation.name, columns=names, rows=[[_value(v) for v in r] for r in rows])


# -- one activation ---------------------------------------------------------------------------------
def activation_detail(
    conn: Connection, store: ProvenanceStore, spec: WorkflowSpec, ewkfid: int, taskid: int
) -> s.ActivationDetail:
    check_execution(conn, spec, ewkfid)
    a, ea, ca, w = t.eactivation, t.eactivity, t.cactivity, t.eworkflow
    row = (
        conn.execute(
            select(
                a,
                ea.c.tag.label("activity"),
                ea.c.wkfid,
                ca.c.atype,
                ca.c.activation.label("declared"),
                ca.c.templatedir.label("declared_template"),
            )
            .select_from(
                a.join(ea, a.c.actid == ea.c.actid).join(ca, ea.c.cactid == ca.c.actid, isouter=True)
            )
            .where(a.c.taskid == taskid)
        )
        .mappings()
        .first()
    )
    if row is None or row["wkfid"] != ewkfid:
        raise NotFound(f"execution {ewkfid} has no activation {taskid}")
    declared = spec.conceptual.activity(row["activity"])
    inputs: list[s.TupleOut] = []
    outputs: list[s.TupleOut] = []
    k = t.ekeyspace
    for relname, rtype, iik, fik in conn.execute(
        select(k.c.relationname, k.c.relationtype, k.c.iik, k.c.fik).where(k.c.taskid == taskid)
    ):
        if declared is None or iik is None or fik is None:
            continue
        relation = next((r for r in declared.relations if r.key == relname), None)
        if relation is None:
            continue
        tuples = _rows_between(store, spec, ewkfid, relation, declared, iik, fik)
        (inputs if rtype == RelationType.INPUT.value else outputs).append(tuples)
    max_failure = conn.execute(select(w.c.maximumfailures).where(w.c.ewkfid == ewkfid)).scalar()
    workspace = row["workspace"]
    files, note = workspace_files(conn, spec, ewkfid, taskid, workspace)
    return s.ActivationDetail(
        taskid=taskid,
        activity=row["activity"],
        operator=row["atype"] or (declared.operator.value if declared else "?"),
        status=row["status"],
        failure_tries=row["failure_tries"],
        exit_status=row["exitstatus"],
        command=row["commandline"],
        declared_command=row["declared"] or (declared.activation if declared else ""),
        template=row["declared_template"],
        workspace=workspace,
        workspace_note=note,
        started=row["starttime"],
        ended=row["endtime"],
        stdout=row["tout"],
        stderr=row["terr"],
        attempts=attempts(conn, ewkfid, taskid),
        inputs=inputs,
        outputs=outputs,
        files=files,
        max_failure=max_failure,
    )


def allowed_roots(conn: Connection, spec: WorkflowSpec, ewkfid: int) -> list[Path]:
    """Folders whose files the interface may show: the workflow's and the execution's experiment folder."""
    w = t.eworkflow
    expdir = conn.execute(select(w.c.expdir).where(w.c.ewkfid == ewkfid)).scalar()
    roots = [spec.workflow_dir, spec.expdir]
    if expdir:
        roots.append(Path(str(expdir).replace("%=WFDIR%", str(spec.workflow_dir))))
    return [r.resolve() for r in roots]


def _inside(path: Path, roots: Sequence[Path]) -> bool:
    return any(path == r or path.is_relative_to(r) for r in roots)


def workspace_folder(conn: Connection, spec: WorkflowSpec, ewkfid: int, workspace: str | None) -> Path:
    if not workspace:
        raise NotFound("this activation has no workspace")
    folder = Path(workspace).resolve()
    if not _inside(folder, allowed_roots(conn, spec, ewkfid)):
        raise NotFound("the workspace is outside the workflow and experiment folders")
    if not folder.is_dir():
        raise NotFound(f"the workspace {workspace} is not on this machine")
    return folder


def workspace_files(
    conn: Connection, spec: WorkflowSpec, ewkfid: int, taskid: int, workspace: str | None
) -> tuple[list[s.FileOut], str | None]:
    f = t.efile
    recorded = {}
    for fdir, fname, fieldname, foper, ftemplate, finstrumented in conn.execute(
        select(f.c.fdir, f.c.fname, f.c.fieldname, f.c.foper, f.c.ftemplate, f.c.finstrumented).where(
            f.c.taskid == taskid
        )
    ):
        recorded[str(Path(fdir or "") / (fname or ""))] = (
            fieldname,
            foper,
            bool(ftemplate),
            bool(finstrumented),
        )
    try:
        folder = workspace_folder(conn, spec, ewkfid, workspace)
    except NotFound as e:
        return [], str(e)
    result: list[s.FileOut] = []
    for path in sorted(folder.rglob("*")):
        if len(result) >= MAX_WORKSPACE_FILES:
            break
        if not path.is_file() or path.is_symlink():
            continue
        relative = str(path.relative_to(folder))
        info = recorded.get(str(path)) or recorded.get(relative)
        fieldname, foper, template, instrumented = info or (None, None, False, False)
        result.append(
            s.FileOut(
                path=relative,
                size=path.stat().st_size,
                recorded=info is not None,
                field=fieldname,
                operation=foper,
                template=template,
                instrumented=instrumented,
            )
        )
    return result, None


def read_workspace_file(
    conn: Connection, spec: WorkflowSpec, ewkfid: int, taskid: int, relative: str
) -> s.FileContent:
    a, ea = t.eactivation, t.eactivity
    row = conn.execute(
        select(a.c.workspace, ea.c.wkfid)
        .select_from(a.join(ea, a.c.actid == ea.c.actid))
        .where(a.c.taskid == taskid)
    ).first()
    if row is None or row[1] != ewkfid:
        raise NotFound(f"execution {ewkfid} has no activation {taskid}")
    folder = workspace_folder(conn, spec, ewkfid, row[0])
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise NotFound(f"no file {relative!r} in the workspace")
    size = path.stat().st_size
    with path.open("rb") as handle:
        data = handle.read(MAX_TEXT)
    try:
        content: str | None = None if b"\0" in data[:8192] else data.decode("utf-8")
    except UnicodeDecodeError:
        content = None
    return s.FileContent(name=relative, size=size, text=content, truncated=size > MAX_TEXT)


# -- the provenance screen --------------------------------------------------------------------------
def tables(conn: Connection, spec: WorkflowSpec) -> list[s.TableOut]:
    inspector = inspect(conn)
    result = []
    for schema in (t.CATALOG, spec.schema):
        try:
            names = sorted(inspector.get_table_names(schema=schema))
        except DBAPIError:
            continue
        for name in names:
            try:
                rows = conn.execute(
                    text(f"SELECT count(*) FROM {_quote(schema)}.{_quote(name)}")
                ).scalar_one()
            except DBAPIError:
                rows = 0
            result.append(
                s.TableOut(
                    schema_name=schema,
                    name=name,
                    rows=rows,
                    added=schema == t.CATALOG and name in ADDED_TABLES,
                )
            )
    return result


def run_sql(store: ProvenanceStore, spec: WorkflowSpec, sql: str) -> s.QueryOut:
    started = time.monotonic()
    columns, rows = _read(store, spec, sql)
    return s.QueryOut(
        columns=columns,
        rows=[[_value(v, keep_bool=True) for v in r] for r in rows[:MAX_ROWS]],
        truncated=len(rows) > MAX_ROWS,
        seconds=time.monotonic() - started,
    )


def _value(value: Any, keep_bool: bool = False) -> Any:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return value if keep_bool else int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    return str(value)


# -- lineage ----------------------------------------------------------------------------------------
@dataclass(slots=True)
class Index:
    """How the tuples of one execution were read and written, from ``ekeyspace``."""

    reads: dict[str, Ranges]  # input relation key -> who read which keys
    writes: dict[str, Ranges]  # output relation key -> who wrote which keys
    task_reads: dict[int, list[tuple[str, int, int]]]
    task_writes: dict[int, list[tuple[str, int, int]]]
    tasks: dict[int, tuple[str, str | None]]  # taskid -> (activity, status)
    upstream: dict[str, str | None]  # input relation key -> the output relation it comes from
    consumers: dict[str, list[str]]  # output relation key -> input relations that read it


def build_index(conn: Connection, spec: WorkflowSpec, ewkfid: int) -> Index:
    reads: dict[str, Ranges] = defaultdict(Ranges)
    writes: dict[str, Ranges] = defaultdict(Ranges)
    task_reads: dict[int, list[tuple[str, int, int]]] = defaultdict(list)
    task_writes: dict[int, list[tuple[str, int, int]]] = defaultdict(list)
    tasks = {}
    for taskid, relname, rtype, iik, fik, status, tag in _keyspace(conn, ewkfid):
        tasks[taskid] = (tag, status)
        if iik is None or fik is None:
            continue
        if rtype == RelationType.INPUT.value:
            reads[relname].add(iik, fik, taskid)
            task_reads[taskid].append((relname, iik, fik))
        else:
            writes[relname].add(iik, fik, taskid)
            task_writes[taskid].append((relname, iik, fik))
    a, ea = t.eactivation, t.eactivity
    for taskid, status, tag in conn.execute(
        select(a.c.taskid, a.c.status, ea.c.tag)
        .select_from(a.join(ea, a.c.actid == ea.c.actid))
        .where(ea.c.wkfid == ewkfid)
    ):
        tasks[taskid] = (tag, status)
    upstream: dict[str, str | None] = {}
    consumers: dict[str, list[str]] = defaultdict(list)
    for activity in spec.conceptual.activities:
        for relation in activity.inputs:
            source = None
            if relation.dependency is not None:
                up = spec.conceptual.activity(relation.dependency)
                if up is not None and up.outputs:
                    source = up.outputs[0].key
                    consumers[source].append(relation.key)
            upstream[relation.key] = source
    return Index(
        {k: v.done() for k, v in reads.items()},
        {k: v.done() for k, v in writes.items()},
        task_reads,
        task_writes,
        tasks,
        upstream,
        consumers,
    )


def lineage(
    conn: Connection, store: ProvenanceStore, spec: WorkflowSpec, ewkfid: int, name: str, tuple_key: int
) -> list[s.LineageStep]:
    """The tuples a tuple came from, back to the workflow's input files.

    ``tuple_key`` is the tuple's ``ok`` in an output relation, its ``ik`` in an input relation.
    """
    check_execution(conn, spec, ewkfid)
    index = build_index(conn, spec, ewkfid)
    activities = {r.key: (a, r) for a, r in _relations(spec)}
    _, start = find_relation(spec, name)
    steps: list[s.LineageStep] = []
    queue: list[tuple[str, int]] = [(start.key, tuple_key)]
    seen: set[tuple[str, int]] = set()
    while queue and len(steps) < 100:
        relkey, value = queue.pop(0)
        if (relkey, value) in seen or relkey not in activities:
            continue
        seen.add((relkey, value))
        activity, relation = activities[relkey]
        if relation.type is RelationType.OUTPUT:
            taskid = index.writes.get(relkey, Ranges()).find(value)
            steps.append(_step(store, spec, ewkfid, index, activity, relation, value, value, taskid))
            for inrel, first, last in index.task_reads.get(taskid, []) if taskid is not None else []:
                inact, inrelation = activities[inrel]
                steps.append(_step(store, spec, ewkfid, index, inact, inrelation, first, last, taskid))
                source = index.upstream.get(inrel)
                if source is not None:
                    queue += [(source, k) for k in range(first, min(last, first + 50) + 1)]
        else:
            taskid = index.reads.get(relkey, Ranges()).find(value)
            steps.append(_step(store, spec, ewkfid, index, activity, relation, value, value, taskid))
            source = index.upstream.get(relkey)
            if source is not None:
                queue.append((source, value))
    return steps


def _step(
    store: ProvenanceStore,
    spec: WorkflowSpec,
    ewkfid: int,
    index: Index,
    activity: Activity,
    relation: Relation,
    first: int,
    last: int,
    taskid: int | None,
) -> s.LineageStep:
    tuples = _rows_between(store, spec, ewkfid, relation, activity, first, last)
    status = index.tasks.get(taskid, ("", None))[1] if taskid is not None else None
    return s.LineageStep(
        relation=relation.name,
        kind=_kind(relation),
        activity=activity.tag,
        taskid=taskid,
        status=status,
        columns=tuples.columns,
        rows=tuples.rows,
    )


# -- comparing two executions -----------------------------------------------------------------------
def compare(
    conn: Connection, store: ProvenanceStore, spec: WorkflowSpec, a_id: int, b_id: int, relation: str | None
) -> s.Comparison:
    check_execution(conn, spec, a_id)
    check_execution(conn, spec, b_id)
    sums = summaries(conn, [a_id, b_id])
    a_sum, b_sum = sums[a_id], sums[b_id]

    phases = _phases(conn, a_id, a_sum.started), _phases(conn, b_id, b_sum.started)
    tags = [act.tag for act in spec.conceptual.activities]
    phase_rows = [
        s.PhaseOut(
            activity=tag,
            a_start=phases[0].get(tag, (None, None))[0],
            a_end=phases[0].get(tag, (None, None))[1],
            b_start=phases[1].get(tag, (None, None))[0],
            b_end=phases[1].get(tag, (None, None))[1],
        )
        for tag in tags
    ]
    durations = _durations(conn, a_id), _durations(conn, b_id)
    duration_rows = []
    for tag in tags:
        da, db = sorted(durations[0].get(tag, [])), sorted(durations[1].get(tag, []))
        duration_rows.append(
            s.DurationStats(
                activity=tag,
                a_median=_percentile(da, 50),
                b_median=_percentile(db, 50),
                a_p10=_percentile(da, 10),
                b_p10=_percentile(db, 10),
                a_p90=_percentile(da, 90),
                b_p90=_percentile(db, 90),
            )
        )

    result = s.Comparison(
        a=a_sum,
        b=b_sum,
        phases=phase_rows,
        durations=duration_rows,
        relation=None,
        columns=[],
        same=0,
        only_a=0,
        only_b=0,
        differ=0,
        differences=[],
        input_relation=None,
        input_columns=[],
        input_differences=[],
        settings=_settings(conn, a_id, b_id, a_sum, b_sum),
    )
    final = _final_output(spec, relation)
    if final is not None:
        _compare_outputs(conn, store, spec, a_id, b_id, final, result)
    roots = [(act, r) for act in spec.conceptual.activities for r in act.inputs if r.dependency is None]
    if roots:
        _compare_inputs(store, spec, a_id, b_id, *roots[0], result)
    return result


def _phases(
    conn: Connection, ewkfid: int, origin: datetime | None
) -> dict[str, tuple[float | None, float | None]]:
    att, a, ea = t.eactivation_attempt, t.eactivation, t.eactivity
    query = (
        select(ea.c.tag, func.min(att.c.starttime), func.max(att.c.endtime))
        .select_from(att.join(a, att.c.taskid == a.c.taskid).join(ea, a.c.actid == ea.c.actid))
        .where(ea.c.wkfid == ewkfid)
        .group_by(ea.c.tag)
    )
    result = {}
    for tag, first, last in conn.execute(query):
        result[tag] = (
            (first - origin).total_seconds() if first and origin else None,
            (last - origin).total_seconds() if last and origin else None,
        )
    return result


def _percentile(values: Sequence[float], p: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * p / 100
    low = math.floor(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def _settings(
    conn: Connection, a_id: int, b_id: int, a_sum: s.ExecutionSummary, b_sum: s.ExecutionSummary
) -> list[s.SettingDiff]:
    w, att, a, ea = t.eworkflow, t.eactivation_attempt, t.eactivation, t.eactivity
    rows = {r["ewkfid"]: r for r in conn.execute(select(w).where(w.c.ewkfid.in_([a_id, b_id]))).mappings()}

    def slots(ewkfid: int) -> int:
        query = (
            select(att.c.worker, att.c.slot)
            .select_from(att.join(a, att.c.taskid == a.c.taskid).join(ea, a.c.actid == ea.c.actid))
            .where(ea.c.wkfid == ewkfid)
            .distinct()
        )
        return len(conn.execute(query).all())

    def text_of(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    ra, rb = rows[a_id], rows[b_id]
    pairs = [
        ("Execution tag", ra["tagexec"], rb["tagexec"]),
        ("max_failure", ra["maximumfailures"], rb["maximumfailures"]),
        ("Reliability", ra["reliability"], rb["reliability"]),
        ("Redundancy", bool(ra["redundancy"]), bool(rb["redundancy"])),
        ("User interaction", bool(ra["userinteraction"]), bool(rb["userinteraction"])),
        ("Workers", ", ".join(a_sum.workers) or None, ", ".join(b_sum.workers) or None),
        ("Worker slots used", slots(a_id), slots(b_id)),
        ("Experiment folder", ra["expdir"], rb["expdir"]),
    ]
    return [s.SettingDiff(name=n, a=text_of(x), b=text_of(y)) for n, x, y in pairs]


def _final_output(spec: WorkflowSpec, name: str | None) -> tuple[Activity, Relation] | None:
    if name:
        activity, relation = find_relation(spec, name)
        if relation.type is not RelationType.OUTPUT:
            raise BadRequest(f"{relation.name} is not an output relation")
        return activity, relation
    read = {r.dependency for a in spec.conceptual.activities for r in a.inputs if r.dependency}
    finals = [(a, a.outputs[0]) for a in spec.conceptual.activities if a.outputs and a.tag not in read]
    return finals[-1] if finals else None


def _origins(
    index: Index, relkey: str, value: int, memo: dict[tuple[str, int], frozenset[tuple[str, int]]]
) -> frozenset[tuple[str, int]]:
    """The workflow input tuples (relation, ik) an output tuple derives from."""
    if (relkey, value) in memo:
        return memo[(relkey, value)]
    memo[(relkey, value)] = frozenset()  # guards against cycles in damaged data
    taskid = index.writes.get(relkey, Ranges()).find(value)
    found: set[tuple[str, int]] = set()
    for inrel, first, last in index.task_reads.get(taskid, []) if taskid is not None else []:
        source = index.upstream.get(inrel)
        for k in range(first, min(last, first + 10_000) + 1):
            if source is None:
                found.add((inrel, k))
            else:
                found |= _origins(index, source, k, memo)
    memo[(relkey, value)] = frozenset(found)
    return memo[(relkey, value)]


@dataclass(slots=True)
class Lines:
    """The keys of a workflow input relation in one execution, in file order: line n is ``keys[n-1]``."""

    keys: dict[str, list[int]]

    def line(self, relkey: str, ik: int) -> int | None:
        keys = self.keys.get(relkey, [])
        i = bisect.bisect_left(keys, ik)
        return i + 1 if i < len(keys) and keys[i] == ik else None

    def ik(self, relkey: str, line: int) -> int | None:
        keys = self.keys.get(relkey, [])
        return keys[line - 1] if 0 < line <= len(keys) else None


def _lines(store: ProvenanceStore, spec: WorkflowSpec, ewkfid: int) -> Lines:
    keys = {}
    for activity in spec.conceptual.activities:
        for relation in activity.inputs:
            if relation.dependency is None:
                _, rows = _read(
                    store,
                    spec,
                    f"SELECT ik FROM {_table(spec, relation)} WHERE ewkfid = {int(ewkfid)} "
                    f"ORDER BY ik LIMIT {MAX_SUMMARY_ROWS}",
                )
                keys[relation.key] = [int(r[0]) for r in rows]
    return Lines(keys)


Origin = frozenset[tuple[str, int]]  # the workflow input lines (relation, line) a tuple derives from


def _output_groups(
    conn: Connection,
    store: ProvenanceStore,
    spec: WorkflowSpec,
    ewkfid: int,
    activity: Activity,
    relation: Relation,
) -> tuple[list[str], dict[Origin, list[Row]], Index, Lines]:
    """The output tuples of one execution, grouped by the input lines they derive from.

    ``ik`` and ``ok`` are numbered across executions, so tuples of two executions are matched on the
    lines of the workflow's input files they come from, which ``ekeyspace`` records.
    """
    fields = [f.key for f in activity.fields_of(relation)]
    _, rows = _read(
        store,
        spec,
        f"SELECT ok{''.join(', ' + _quote(f) for f in fields)} FROM {_table(spec, relation)} "
        f"WHERE ewkfid = {int(ewkfid)} ORDER BY ok LIMIT {MAX_SUMMARY_ROWS}",
    )
    index = build_index(conn, spec, ewkfid)
    lines = _lines(store, spec, ewkfid)
    memo: dict[tuple[str, int], frozenset[tuple[str, int]]] = {}
    groups: dict[Origin, list[Row]] = defaultdict(list)
    for position, row in enumerate(rows, 1):
        found = _origins(index, relation.key, int(row[0]), memo)
        origin = frozenset(
            (relkey, line) for relkey, ik in found if (line := lines.line(relkey, ik)) is not None
        ) or frozenset({(relation.key, -position)})  # no recorded origin: matched on position
        groups[origin].append([_value(v) for v in row[1:]])
    return fields, groups, index, lines


def _compare_outputs(
    conn: Connection,
    store: ProvenanceStore,
    spec: WorkflowSpec,
    a_id: int,
    b_id: int,
    final: tuple[Activity, Relation],
    result: s.Comparison,
) -> None:
    activity, relation = final
    columns, groups_a, index_a, lines_a = _output_groups(conn, store, spec, a_id, activity, relation)
    _, groups_b, index_b, lines_b = _output_groups(conn, store, spec, b_id, activity, relation)
    result.relation, result.columns = relation.name, columns
    for origin in sorted(set(groups_a) | set(groups_b), key=_origin_order):
        in_a, in_b = groups_a.get(origin), groups_b.get(origin)
        if in_a is not None and in_b is not None:
            if sorted(map(_sortable, in_a)) == sorted(map(_sortable, in_b)):
                result.same += 1
                continue
            result.differ += 1
            why = "the values differ"
        elif in_a is not None:
            result.only_a += 1
            why = _why_missing(index_b, lines_b, origin, "B")
        else:
            result.only_b += 1
            why = _why_missing(index_a, lines_a, origin, "A")
        if len(result.differences) < MAX_DIFFERENCES:
            result.differences.append(
                s.TupleDiff(
                    line=_origin_order(origin)[0],
                    a=in_a[0] if in_a else None,
                    b=in_b[0] if in_b else None,
                    why=why,
                )
            )


def _origin_order(origin: Origin) -> tuple[int, int]:
    keys = sorted(k for _, k in origin)
    return (keys[0] if keys else 0, len(keys))


def _sortable(row: Row) -> tuple[Any, ...]:
    return tuple((0, v) if isinstance(v, int | float) else (1, str(v)) for v in row)


def _why_missing(index: Index, lines: Lines, origin: Origin, run: str) -> str:
    """Follow the input lines forward through the other run to the first place they stopped."""
    frontier = [
        (relkey, ik)
        for relkey, line in sorted(origin)
        if line > 0 and (ik := lines.ik(relkey, line)) is not None
    ]
    if not frontier:
        return f"its input line is not in {run}"
    for _ in range(50):
        if not frontier:
            break
        relkey, value = frontier[0]
        taskid = index.reads.get(relkey, Ranges()).find(value)
        if taskid is None:
            return f"no activation read it in {run}"
        activity, status = index.tasks.get(taskid, ("?", None))
        if status == Status.FINISHED_WITH_ERROR.value:
            return f"{activity} #{taskid} ended with an error in {run}"
        if status not in FINAL:
            return f"{activity} #{taskid} has not finished in {run}"
        if status != Status.FINISHED.value:
            return f"{activity} #{taskid} ended as {status} in {run}"
        writes = index.task_writes.get(taskid, [])
        if not writes:
            return f"{activity} #{taskid} wrote no tuple in {run}"
        frontier = [
            (consumer, k)
            for outrel, first, last in writes
            for consumer in index.consumers.get(outrel, [])
            for k in range(first, min(last, first + 50) + 1)
        ]
        if not frontier:
            return f"{activity} #{taskid} wrote other tuples in {run}"
    return f"not in {run}"


def _compare_inputs(
    store: ProvenanceStore,
    spec: WorkflowSpec,
    a_id: int,
    b_id: int,
    activity: Activity,
    relation: Relation,
    result: s.Comparison,
) -> None:
    fields = [f.key for f in activity.fields_of(relation)]
    listed = "".join(", " + _quote(f) for f in fields)
    tables_ = []
    for ewkfid in (a_id, b_id):
        _, rows = _read(
            store,
            spec,
            f"SELECT ik{listed} FROM {_table(spec, relation)} WHERE ewkfid = {int(ewkfid)} "
            f"ORDER BY ik LIMIT {MAX_SUMMARY_ROWS}",
        )
        tables_.append({line: [_value(v) for v in r[1:]] for line, r in enumerate(rows, 1)})
    ta, tb = tables_
    result.input_relation, result.input_columns = relation.name, fields
    for line in sorted(set(ta) | set(tb)):
        if ta.get(line) == tb.get(line):
            continue
        if len(result.input_differences) >= MAX_DIFFERENCES:
            break
        why = "only in A" if line not in tb else "only in B" if line not in ta else "the values differ"
        result.input_differences.append(s.TupleDiff(line=line, a=ta.get(line), b=tb.get(line), why=why))


# -- live updates -----------------------------------------------------------------------------------
def fingerprint(conn: Connection, ewkfid: int) -> tuple[Any, ...]:
    """Changes whenever the execution makes progress; cheap enough to ask every second."""
    summary = summaries(conn, [ewkfid]).get(ewkfid)
    if summary is None:
        return ()
    return (
        summary.state,
        summary.finished,
        summary.failed,
        summary.running,
        summary.ready,
        summary.attempts,
        summary.last_change,
    )
