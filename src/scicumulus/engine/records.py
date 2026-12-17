"""The rows of one execution: ``eworkflow``, ``eactivity``, ``eactivation``, ``ekeyspace``, ``efile``,
``eactivation_attempt`` and the workflow's relation tables.

Only the coordinator calls these, each inside a transaction it owns, so a crash leaves either
all or none of a step (loading an activity's input and generating its activations; storing an
activation's output tuples and its new status).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Table, case, delete, func, insert, null, select, update

from scicumulus.engine.planning import InputTuple, PlannedActivation
from scicumulus.engine.values import Value
from scicumulus.model import Activity, FieldDecl, Relation, RelationType, Status, WorkflowSpec, key
from scicumulus.provenance import tables as t
from scicumulus.provenance.store import ProvenanceStore, Registration, workflow_tables
from scicumulus.runner.task import ActivationResult

# eactivation_attempt.outcome
RUNNING, SUCCEEDED, FAILED, DUPLICATE, INTERRUPTED, LOST = (
    "running",
    "succeeded",
    "failed",
    "duplicate",
    "interrupted",
    "lost",
)


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class ActivityRow:
    actid: int
    status: Status


@dataclass(slots=True)
class Claimed:
    taskid: int
    workspace: str
    attempt: int
    first_key: int


class ExecutionRecords:
    def __init__(self, store: ProvenanceStore, spec: WorkflowSpec) -> None:
        self.store = store
        self.spec = spec
        self.schema = spec.schema
        metadata = workflow_tables(spec)
        self.tables = {table.name: table for table in metadata.sorted_tables}

    def table(self, relation: Relation | str) -> Table:
        return self.tables[relation.key if isinstance(relation, Relation) else key(relation)]

    # -- execution and activities ---------------------------------------------------------------
    def find_execution(self, conn: Connection, exec_tag: str) -> int | None:
        query = select(t.eworkflow.c.ewkfid).where(
            t.eworkflow.c.tag == self.schema, t.eworkflow.c.tagexec == exec_tag
        )
        return conn.execute(query).scalar()

    def create_execution(self, conn: Connection, exec_tag: str) -> int:
        ex = self.spec.execution
        (ewkfid,) = self.store.next_ids(conn, "wkfid_seq")
        conn.execute(
            insert(t.eworkflow).values(
                ewkfid=ewkfid,
                tagexec=exec_tag,
                expdir=str(self.spec.expdir),
                wfdir=str(self.spec.workflow_dir),
                tag=self.schema,
                maximumfailures=ex.max_failure,
                userinteraction=ex.user_interaction,
                reliability=ex.reliability,
                redundancy=ex.redundancy,
            )
        )
        return ewkfid

    def activities(self, conn: Connection, ewkfid: int, registration: Registration) -> dict[str, ActivityRow]:
        """The execution's activities, created as BLOCKED the first time."""
        rows = conn.execute(
            select(t.eactivity.c.tag, t.eactivity.c.actid, t.eactivity.c.status).where(
                t.eactivity.c.wkfid == ewkfid
            )
        ).all()
        result = {tag: ActivityRow(actid, Status(status)) for tag, actid, status in rows}
        for activity in self.spec.conceptual.activities:
            if activity.tag in result:
                continue
            (actid,) = self.store.next_ids(conn, "actid_seq")
            conn.execute(
                insert(t.eactivity).values(
                    actid=actid,
                    wkfid=ewkfid,
                    tag=activity.tag,
                    status=Status.BLOCKED.value,
                    cactid=registration.actids[activity.tag],
                    templatedir=activity.template,
                )
            )
            result[activity.tag] = ActivityRow(actid, Status.BLOCKED)
        return result

    def set_activity_status(self, conn: Connection, actid: int, status: Status, **times: datetime) -> None:
        conn.execute(
            update(t.eactivity).where(t.eactivity.c.actid == actid).values(status=status.value, **times)
        )

    def requeue_running(self, conn: Connection, actids: list[int]) -> int:
        """Activations left RUNNING by a run that stopped go back to READY (as in the original)."""
        running = select(t.eactivation.c.taskid).where(
            t.eactivation.c.actid.in_(actids), t.eactivation.c.status == Status.RUNNING.value
        )
        conn.execute(
            update(t.eactivation_attempt)
            .where(t.eactivation_attempt.c.taskid.in_(running), t.eactivation_attempt.c.outcome == RUNNING)
            .values(outcome=INTERRUPTED, endtime=now())
        )
        result = conn.execute(
            update(t.eactivation)
            .where(t.eactivation.c.actid.in_(actids), t.eactivation.c.status == Status.RUNNING.value)
            .values(status=Status.READY.value)
        )
        return result.rowcount

    def retry_failed(self, conn: Connection, actids: list[int]) -> int:
        """Failed activations of unfinished activities get ``max_failure`` new attempts."""
        result = conn.execute(
            update(t.eactivation)
            .where(
                t.eactivation.c.actid.in_(actids),
                t.eactivation.c.status == Status.FINISHED_WITH_ERROR.value,
            )
            .values(status=Status.READY.value, failure_tries=0)
        )
        return result.rowcount

    def machine(self, conn: Connection, hostname: str, address: str) -> int:
        m = t.emachine
        found = conn.execute(
            select(m.c.machineid).where(m.c.hostname == hostname, m.c.address == address)
        ).scalar()
        if found is not None:
            return int(found)
        (machineid,) = self.store.next_ids(conn, "machineid_seq")
        conn.execute(insert(m).values(machineid=machineid, hostname=hostname, address=address))
        return machineid

    # -- relations --------------------------------------------------------------------------------
    def load_dataset(
        self, conn: Connection, ewkfid: int, relation: Relation, rows: list[dict[str, Value]]
    ) -> int:
        if not rows:
            return 0
        iks = self.store.next_ids(conn, self.store.relation_sequence(self.schema, relation.name), len(rows))
        conn.execute(
            insert(self.table(relation)),
            [{"ewkfid": ewkfid, "ik": ik, **row} for ik, row in zip(iks, rows, strict=True)],
        )
        return len(rows)

    def propagate(
        self,
        conn: Connection,
        ewkfid: int,
        relation: Relation,
        fields: list[FieldDecl],
        upstream: Relation,
        oks: range | None = None,
    ) -> int:
        """Fill a dependent input with its upstream output: the input's ``ik`` is the output's ``ok``.

        ``oks`` limits it to some output tuples (pipelining hands them on as they are produced).
        """
        target, source = self.table(relation), self.table(upstream)
        columns = [f.key for f in fields]
        selected: list[Any] = [source.c.ewkfid, source.c.ok]
        selected += [source.c[c] if c in source.c else null() for c in columns]
        query = select(*selected).where(source.c.ewkfid == ewkfid).order_by(source.c.ok)
        if oks is not None:
            query = query.where(source.c.ok >= oks.start, source.c.ok < oks.stop)
        # counted apart: psycopg reports no row count (-1) for INSERT ... SELECT
        count = conn.execute(select(func.count()).select_from(query.subquery())).scalar_one()
        conn.execute(insert(target).from_select(["ewkfid", "ik", *columns], query))
        return int(count)

    def input_tuples(
        self,
        conn: Connection,
        ewkfid: int,
        relation: Relation,
        fields: list[FieldDecl],
        iks: range | None = None,
    ) -> list[InputTuple]:
        table = self.table(relation)
        query = select(table.c.ik, *(table.c[f.key] for f in fields)).where(table.c.ewkfid == ewkfid)
        if iks is not None:
            query = query.where(table.c.ik >= iks.start, table.c.ik < iks.stop)
        return [
            InputTuple(row[0], {f.key: row[i + 1] for i, f in enumerate(fields)})
            for row in conn.execute(query.order_by(table.c.ik))
        ]

    def input_tuple(
        self, conn: Connection, ewkfid: int, relation: Relation, fields: list[FieldDecl], ik: int
    ) -> InputTuple:
        table = self.table(relation)
        query = select(*(table.c[f.key] for f in fields)).where(table.c.ewkfid == ewkfid, table.c.ik == ik)
        row = conn.execute(query).one()
        return InputTuple(ik, {f.key: row[i] for i, f in enumerate(fields)})

    def insert_outputs(
        self, conn: Connection, ewkfid: int, relation: Relation, rows: list[tuple[int, dict[str, Value]]]
    ) -> range:
        """Insert ``(ik, values)`` rows; returns their ``ok`` values."""
        if not rows:
            return range(0)
        oks = self.store.next_ids(conn, self.store.relation_sequence(self.schema, relation.name), len(rows))
        conn.execute(
            insert(self.table(relation)),
            [
                {"ewkfid": ewkfid, "ik": ik, "ok": ok, **values}
                for ok, (ik, values) in zip(oks, rows, strict=True)
            ],
        )
        return oks

    def count(self, conn: Connection, ewkfid: int, relation: Relation) -> int:
        table = self.table(relation)
        return int(conn.execute(select(func.count()).where(table.c.ewkfid == ewkfid)).scalar_one())

    # -- activations ------------------------------------------------------------------------------
    def insert_activations(
        self, conn: Connection, actid: int, activity: Activity, planned: list[PlannedActivation]
    ) -> None:
        if not planned:
            return
        taskids = self.store.next_ids(conn, "taskid_seq", len(planned))
        relation = activity.inputs[0].key
        conn.execute(
            insert(t.eactivation),
            [
                {
                    "taskid": taskid,
                    "actid": actid,
                    "status": Status.READY.value,
                    "failure_tries": 0,
                    "workspace": str(p.workspace),
                    "extractor": activity.extractor,
                    "templatedir": activity.template,
                    "constrained": False,
                }
                for taskid, p in zip(taskids, planned, strict=True)
            ],
        )
        conn.execute(
            insert(t.ekeyspace),
            [
                {
                    "taskid": taskid,
                    "actid": actid,
                    "relationname": relation,
                    "iik": p.first_key,
                    "fik": p.last_key,
                    "relationtype": RelationType.INPUT.value,
                }
                for taskid, p in zip(taskids, planned, strict=True)
            ],
        )

    def claim(
        self,
        conn: Connection,
        actid: int,
        limit: int,
        *,
        max_failure: int,
        machineid: int,
        worker: str,
        slot: int | None,
    ) -> list[Claimed]:
        a, k, att = t.eactivation, t.ekeyspace, t.eactivation_attempt
        rows = conn.execute(
            select(a.c.taskid, a.c.workspace, k.c.iik)
            .join(k, (k.c.taskid == a.c.taskid) & (k.c.relationtype == RelationType.INPUT.value))
            .where(
                a.c.actid == actid,
                a.c.status == Status.READY.value,
                func.coalesce(a.c.failure_tries, 0) < max_failure,
            )
            .order_by(a.c.taskid)
            .limit(limit)
        ).all()
        claimed = []
        started = now()
        for taskid, workspace, iik in rows:
            last = conn.execute(select(func.max(att.c.attempt)).where(att.c.taskid == taskid)).scalar()
            attempt = (last or 0) + 1
            conn.execute(
                insert(att).values(
                    taskid=taskid,
                    attempt=attempt,
                    machineid=machineid,
                    worker=worker,
                    slot=slot,
                    starttime=started,
                    outcome=RUNNING,
                )
            )
            conn.execute(
                update(a)
                .where(a.c.taskid == taskid)
                .values(status=Status.RUNNING.value, starttime=started, endtime=None, machineid=machineid)
            )
            claimed.append(Claimed(taskid, workspace, attempt, iik))
        return claimed

    def activation_key(self, conn: Connection, taskid: int) -> tuple[int, int] | None:
        """``(actid, iik)`` of an activation: its activity and its (first) input tuple."""
        a, k = t.eactivation, t.ekeyspace
        row = conn.execute(
            select(a.c.actid, k.c.iik)
            .join(k, (k.c.taskid == a.c.taskid) & (k.c.relationtype == RelationType.INPUT.value))
            .where(a.c.taskid == taskid)
        ).first()
        return None if row is None else (int(row[0]), int(row[1]))

    def attempt_outcome(self, conn: Connection, taskid: int, attempt: int) -> str | None:
        att = t.eactivation_attempt
        query = select(att.c.outcome).where(att.c.taskid == taskid, att.c.attempt == attempt)
        return conn.execute(query).scalar()

    def end_attempt(self, conn: Connection, taskid: int, attempt: int, outcome: str, error: str) -> None:
        """Close an attempt that sends no result: its worker left or was lost, or a copy won."""
        att = t.eactivation_attempt
        conn.execute(
            update(att)
            .where(att.c.taskid == taskid, att.c.attempt == attempt, att.c.outcome == RUNNING)
            .values(outcome=outcome, endtime=now(), error=error)
        )

    def release_attempt(
        self, conn: Connection, taskid: int, attempt: int, outcome: str, error: str, lost_limit: int
    ) -> Status:
        """Close a running attempt whose worker left or was lost; the activation is READY again."""
        self.end_attempt(conn, taskid, attempt, outcome, error)
        att = t.eactivation_attempt
        lost = conn.execute(
            select(func.count()).where(att.c.taskid == taskid, att.c.outcome == LOST)
        ).scalar_one()
        status = Status.FINISHED_WITH_ERROR if lost >= lost_limit else Status.READY
        conn.execute(
            update(t.eactivation)
            .where(t.eactivation.c.taskid == taskid, t.eactivation.c.status == Status.RUNNING.value)
            .values(status=status.value, endtime=now() if status.is_final else None)
        )
        return status

    # -- redundancy and reliability --------------------------------------------------------------
    def finished_durations(self, conn: Connection, actid: int) -> list[float]:
        """Seconds that the finished activations of an activity ran."""
        a = t.eactivation
        rows = conn.execute(
            select(a.c.starttime, a.c.endtime).where(
                a.c.actid == actid,
                a.c.status == Status.FINISHED.value,
                a.c.starttime.is_not(None),
                a.c.endtime.is_not(None),
            )
        ).all()
        return [(end - start).total_seconds() for start, end in rows]

    def running_since(self, conn: Connection, actid: int) -> list[tuple[int, int, datetime]]:
        """``(taskid, failure_tries, starttime)`` of an activity's RUNNING activations."""
        a = t.eactivation
        rows = conn.execute(
            select(a.c.taskid, func.coalesce(a.c.failure_tries, 0), a.c.starttime)
            .where(a.c.actid == actid, a.c.status == Status.RUNNING.value, a.c.starttime.is_not(None))
            .order_by(a.c.taskid)
        ).all()
        return [(int(taskid), int(tries), start) for taskid, tries, start in rows]

    def requeue_copy(self, conn: Connection, taskid: int, failure_tries: int) -> None:
        """Make a RUNNING activation READY, so that a copy runs while the first attempt goes on."""
        a = t.eactivation
        conn.execute(
            update(a)
            .where(a.c.taskid == taskid, a.c.status == Status.RUNNING.value)
            .values(status=Status.READY.value, failure_tries=failure_tries)
        )

    def count_failure(self, conn: Connection, taskid: int, failure_tries: int) -> None:
        conn.execute(
            update(t.eactivation).where(t.eactivation.c.taskid == taskid).values(failure_tries=failure_tries)
        )

    def machine_attempts(self, conn: Connection, ewkfid: int) -> dict[int, tuple[int, int]]:
        """``machineid → (finished attempts, failed attempts)`` in an execution."""
        a, e, att = t.eactivation, t.eactivity, t.eactivation_attempt
        failed = func.sum(case((att.c.outcome == FAILED, 1), else_=0))
        rows = conn.execute(
            select(att.c.machineid, func.count(), failed)
            .join(a, a.c.taskid == att.c.taskid)
            .join(e, e.c.actid == a.c.actid)
            .where(e.c.wkfid == ewkfid, att.c.outcome.in_([SUCCEEDED, FAILED]), att.c.machineid.is_not(None))
            .group_by(att.c.machineid)
        ).all()
        return {int(m): (int(n), int(f or 0)) for m, n, f in rows}

    def activation_status(self, conn: Connection, taskid: int) -> tuple[Status, int]:
        status, tries = conn.execute(
            select(t.eactivation.c.status, t.eactivation.c.failure_tries).where(
                t.eactivation.c.taskid == taskid
            )
        ).one()
        return Status(status), int(tries or 0)

    def close_attempt(self, conn: Connection, result: ActivationResult, outcome: str) -> None:
        att = t.eactivation_attempt
        conn.execute(
            update(att)
            .where(att.c.taskid == result.taskid, att.c.attempt == result.attempt)
            .values(
                starttime=result.start,
                endtime=result.end,
                exitstatus=result.exit_status,
                outcome=outcome,
                error=result.error,
            )
        )

    def finish_activation(
        self, conn: Connection, result: ActivationResult, status: Status, failure_tries: int
    ) -> None:
        conn.execute(
            update(t.eactivation)
            .where(t.eactivation.c.taskid == result.taskid)
            .values(
                status=status.value,
                failure_tries=failure_tries,
                exitstatus=result.exit_status,
                commandline=result.command_line,
                tout=result.stdout,
                terr=result.stderr,
                starttime=result.start,
                endtime=result.end,
            )
        )

    def store_output_keys(
        self, conn: Connection, taskid: int, actid: int, relation: Relation, oks: range
    ) -> None:
        if not oks:
            return
        conn.execute(
            insert(t.ekeyspace).values(
                taskid=taskid,
                actid=actid,
                relationname=relation.key,
                iik=oks[0],
                fik=oks[-1],
                relationtype=RelationType.OUTPUT.value,
            )
        )

    def store_files(
        self, conn: Connection, actid: int, result: ActivationResult, operations: dict[str, str]
    ) -> None:
        if not result.files:
            return
        fileids = self.store.next_ids(conn, "fileid_seq", len(result.files))
        conn.execute(
            insert(t.efile),
            [
                {
                    "fileid": fileid,
                    "actid": actid,
                    "taskid": result.taskid,
                    "ftemplate": False,
                    "finstrumented": False,
                    "fdir": f.directory,
                    "fname": f.name,
                    "fsize": f.size,
                    "fdata": f.modified,
                    "foper": operations.get(f.field),
                    "fieldname": key(f.field),
                }
                for fileid, f in zip(fileids, result.files, strict=True)
            ],
        )

    def activation_counts(self, conn: Connection, actid: int) -> dict[Status, int]:
        rows = conn.execute(
            select(t.eactivation.c.status, func.count())
            .where(t.eactivation.c.actid == actid)
            .group_by(t.eactivation.c.status)
        ).all()
        return {Status(status): int(n) for status, n in rows}

    # -- removal ----------------------------------------------------------------------------------
    def delete_execution(self, conn: Connection, ewkfid: int) -> None:
        """Remove an execution: its relation tuples and its rows in the catalog."""
        for table in reversed(list(self.tables.values())):
            conn.execute(delete(table).where(table.c.ewkfid == ewkfid))
        acts = select(t.eactivity.c.actid).where(t.eactivity.c.wkfid == ewkfid)
        tasks = select(t.eactivation.c.taskid).where(t.eactivation.c.actid.in_(acts))
        conn.execute(delete(t.ekeyspace).where(t.ekeyspace.c.taskid.in_(tasks)))
        conn.execute(delete(t.efile).where(t.efile.c.actid.in_(acts)))
        conn.execute(delete(t.eactivation_attempt).where(t.eactivation_attempt.c.taskid.in_(tasks)))
        conn.execute(delete(t.eactivation).where(t.eactivation.c.actid.in_(acts)))
        conn.execute(delete(t.eactivity).where(t.eactivity.c.wkfid == ewkfid))
        conn.execute(delete(t.eworkflow).where(t.eworkflow.c.ewkfid == ewkfid))
