"""The coordinator: activity states, activation generation, claims and results.

It follows the original's ``EWorkflow.iterateExecution`` and ``EProvenance``:

* An activity is BLOCKED until every activity it depends on has FINISHED. Then its input is
  loaded (a dataset, or its upstream output) and, in the same transaction, its activations are
  generated and it becomes RUNNING. A query activity runs its SQL instead and FINISHES.
* Under DYN_FTF and STA_FTF a MAP fed by a MAP is PIPELINED as soon as that MAP starts: each
  output tuple is handed on, with its activation, in the transaction that stores it.
* An activation is READY, then RUNNING once a worker claims it. When it fails it goes back to
  READY until it has failed ``max_failure`` times, then it is FINISHED_WITH_ERROR.
* An activity FINISHES when all its activations are FINISHED or FINISHED_WITH_ERROR. With
  ``user_interaction`` a failed activation stops the execution instead.
* Running the same workflow with the same execution tag resumes it: RUNNING activations go back
  to READY and finished work is kept.

The coordinator is not thread-safe: the local runner calls it from one thread, and the gRPC
server (cluster mode) serialises calls with a lock.
"""

from __future__ import annotations

import socket
import statistics
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Connection

from scicumulus.engine.dataset import DatasetError, read_dataset
from scicumulus.engine.planning import PROGRAM_OPERATORS, InputTuple, build_task, plan_activations
from scicumulus.engine.query import QueryError, run_query
from scicumulus.engine.records import (
    DUPLICATE,
    FAILED,
    RUNNING,
    SUCCEEDED,
    ActivityRow,
    ExecutionRecords,
    now,
)
from scicumulus.engine.values import FieldValueError, Value, parse_value
from scicumulus.model import Activity, Operator, Status, WorkflowSpec
from scicumulus.provenance.store import ProvenanceStore
from scicumulus.runner.task import ActivationResult, ActivationTask

# an activation whose worker is lost this many times is given up
LOST_LIMIT = 3
# redundancy: how often running activations are compared with the finished ones (as in the original)
REDUNDANCY_INTERVAL = 15.0
# an activation running longer than mean + SLOW_DEVIATIONS * stddev of its activity gets a copy
SLOW_DEVIATIONS = 2.33


# activities that have activations to run (PIPELINED: a MAP fed by the MAP before it, FTF)
ACTIVE = (Status.RUNNING, Status.PIPELINED)


def pipeline_links(spec: WorkflowSpec) -> dict[str, str]:
    """FTF pipelines, as in the original: upstream MAP tag → the first MAP that reads its output.

    Only MAP → MAP links are pipelined; any other activity waits for its dependencies to finish.
    """
    links: dict[str, str] = {}
    activities = spec.conceptual.activities
    for activity in reversed(activities):  # the first dependent MAP in the file wins
        if activity.operator is not Operator.MAP:
            continue
        upstream = activity.inputs[0].dependency
        if upstream is None:
            continue
        source = spec.conceptual.activity(upstream)
        if source is not None and source.operator is Operator.MAP:
            links[source.tag] = activity.tag
    return links


class ExecutionError(RuntimeError):
    """The execution cannot go on (a dataset or a query is wrong, the store refused a write)."""


@dataclass(slots=True)
class Event:
    """Something that happened in the execution, for progress output (and later the UI)."""

    kind: str  # execution, activity, activation, warning
    message: str
    activity: str | None = None
    taskid: int | None = None


@dataclass(slots=True)
class ActivityProgress:
    tag: str
    operator: Operator
    status: Status
    activations: int = 0
    finished: int = 0
    failed: int = 0
    pending: int = 0  # READY or RUNNING
    outputs: int = 0  # tuples in its output relation for this execution


@dataclass(slots=True)
class RunSummary:
    workflow: str
    exec_tag: str
    ewkfid: int
    resumed: bool
    store: str
    activities: list[ActivityProgress] = field(default_factory=list)
    aborted: str | None = None
    elapsed: float = 0.0

    @property
    def finished(self) -> bool:
        return self.aborted is None and all(a.status is Status.FINISHED for a in self.activities)

    @property
    def failed_activations(self) -> int:
        return sum(a.failed for a in self.activities)


@dataclass(slots=True)
class _Activity:
    model: Activity
    actid: int
    status: Status
    total: int = 0


class Coordinator:
    def __init__(
        self,
        spec: WorkflowSpec,
        store: ProvenanceStore,
        *,
        exec_tag: str | None = None,
        capacity: int = 1,
        restart: bool = False,
        on_event: Callable[[Event], None] | None = None,
        redundancy_interval: float = REDUNDANCY_INTERVAL,
    ) -> None:
        self.spec = spec
        self.store = store
        self.exec_tag = exec_tag or spec.execution.exec_tag
        # slots of all workers: STA_* models hand each slot about activations / capacity at once
        self.capacity = max(1, capacity)
        self.restart = restart
        self.on_event = on_event
        self.records = ExecutionRecords(store, spec)
        self.ewkfid = 0
        self.resumed = False
        self.aborted: str | None = None
        self.acts: dict[str, _Activity] = {}
        self._by_actid: dict[int, _Activity] = {}
        self.machines: dict[tuple[str, str], int] = {}
        self.running: dict[tuple[int, int], str] = {}  # (taskid, attempt) → worker
        self.started = time.monotonic()
        self.redundancy_interval = redundancy_interval
        self.last_redundancy_check = self.started
        # FTF: upstream MAP tag → the MAP that gets its tuples one by one, and back (set by open)
        self.pipeline: dict[str, str] = {}
        self.pipelined_from: dict[str, str] = {}

    # -- setup -----------------------------------------------------------------------------------
    def open(self) -> None:
        """Register the workflow, create or resume the execution and prepare what can start."""
        registration = self.store.register_workflow(self.spec)
        with self.store.db.begin() as conn:
            existing = self.records.find_execution(conn, self.exec_tag)
            if existing is not None and self.restart:
                self.records.delete_execution(conn, existing)
                existing = None
            if existing is None:
                self.ewkfid = self.records.create_execution(conn, self.exec_tag)
            else:
                self.ewkfid, self.resumed = existing, True
            rows = self.records.activities(conn, self.ewkfid, registration)
            # a pipelined activity stays pipelined if the execution resumes with a FAF model
            pipelined = self.spec.execution.exec_model.is_pipelined
            self.pipeline = {
                up: down
                for up, down in pipeline_links(self.spec).items()
                if pipelined or rows[down].status is Status.PIPELINED
            }
            self.pipelined_from = {down: up for up, down in self.pipeline.items()}
            unfinished = [r.actid for r in rows.values() if r.status in ACTIVE]
            requeued = self.records.requeue_running(conn, unfinished) if self.resumed else 0
            retried = self.records.retry_failed(conn, unfinished) if self.resumed else 0
        for activity in self.spec.conceptual.activities:
            row: ActivityRow = rows[activity.tag]
            self.acts[activity.tag] = _Activity(activity, row.actid, row.status)
        self._by_actid = {a.actid: a for a in self.acts.values()}
        if self.resumed:
            self._emit(
                "execution",
                f"resuming execution {self.exec_tag} (id {self.ewkfid}): {requeued} interrupted and "
                f"{retried} failed activation(s) will run again",
            )
        else:
            self._emit("execution", f"execution {self.exec_tag} (id {self.ewkfid}) in {self.store.location}")
        with self.store.db.begin() as conn:
            for act in self.acts.values():
                if act.status in ACTIVE and act.model.operator in PROGRAM_OPERATORS:
                    act.total = sum(self.records.activation_counts(conn, act.actid).values())
        self._advance()

    def machine(self, hostname: str, address: str) -> int:
        """The ``emachine`` id of a worker's host."""
        if (hostname, address) not in self.machines:
            with self.store.db.begin() as conn:
                self.machines[hostname, address] = self.records.machine(conn, hostname, address)
        return self.machines[hostname, address]

    # -- progress --------------------------------------------------------------------------------
    @property
    def done(self) -> bool:
        if self.aborted is not None:
            return not self.running
        return all(a.status.is_final for a in self.acts.values())

    def _advance(self) -> None:
        """Start the activities whose dependencies finished; finish those with nothing left to run."""
        changed = True
        while changed and self.aborted is None:
            changed = False
            for act in self.acts.values():
                upstream = self.pipelined_from.get(act.model.tag)
                if (
                    act.status is Status.BLOCKED
                    and upstream is not None
                    and self.acts[upstream].status in ACTIVE
                ):
                    self._start_pipelined(act, self.acts[upstream])
                    changed = True
                if act.status is Status.BLOCKED and all(
                    self.acts[d].status is Status.FINISHED for d in act.model.dependencies
                ):
                    self._prepare(act)
                    changed = True
                if act.status is Status.RUNNING and act.model.operator.is_query:
                    self._run_query(act)
                    changed = True
                if act.status in ACTIVE and act.model.operator in PROGRAM_OPERATORS:
                    changed |= self._check_finished(act)

    def _prepare(self, act: _Activity) -> None:
        conceptual = self.spec.conceptual
        model = act.model
        with self.store.db.begin() as conn:
            loaded = 0
            for relation in model.inputs:
                fields = model.fields_of(relation)
                if relation.dependency is None:
                    filename = self.spec.execution.input_files[relation.name]
                    path = self.spec.expdir / filename
                    try:
                        rows = read_dataset(path, fields)
                    except DatasetError as e:
                        raise ExecutionError(f"activity {model.tag}: {e}") from e
                    loaded += self.records.load_dataset(conn, self.ewkfid, relation, rows)
                else:
                    upstream = conceptual.activity(relation.dependency)
                    assert upstream is not None
                    loaded += self.records.propagate(conn, self.ewkfid, relation, fields, upstream.outputs[0])
            act.status = Status.RUNNING
            self.records.set_activity_status(conn, act.actid, Status.RUNNING, starttime=now())
            if model.operator in PROGRAM_OPERATORS:
                relation = model.inputs[0]
                tuples = self.records.input_tuples(conn, self.ewkfid, relation, model.fields_of(relation))
                planned = plan_activations(model, tuples, self.spec.expdir)
                for p in planned:
                    if p.fragment is not None:
                        p.workspace.mkdir(parents=True, exist_ok=True)
                        (p.workspace / p.fragment[0]).write_text(p.fragment[1], encoding="utf-8")
                self.records.insert_activations(conn, act.actid, model, planned)
                act.total = len(planned)
                self._emit(
                    "activity",
                    f"{model.tag} ({model.operator}): {loaded} input tuple(s), {len(planned)} activation(s)",
                    model.tag,
                )
            else:
                self._emit("activity", f"{model.tag} ({model.operator}): {loaded} input tuple(s)", model.tag)

    def _start_pipelined(self, act: _Activity, upstream: _Activity) -> None:
        """FTF: a MAP after a MAP starts with it and gets each of its output tuples as it is stored."""
        with self.store.db.begin() as conn:
            act.status = Status.PIPELINED
            self.records.set_activity_status(conn, act.actid, Status.PIPELINED, starttime=now())
            fed = 0
            if self.records.count(conn, self.ewkfid, upstream.model.outputs[0]):
                # outputs stored before (an execution started as FAF, resumed as FTF): hand them all on
                fed = self._feed(conn, act, upstream, None)
        self._emit(
            "activity",
            f"{act.model.tag} ({act.model.operator}): pipelined, it gets the tuples of "
            f"{upstream.model.tag} as they are produced" + (f" ({fed} already)" if fed else ""),
            act.model.tag,
        )

    def _feed(self, conn: Connection, act: _Activity, upstream: _Activity, oks: range | None) -> int:
        """Copy upstream output tuples into a pipelined activity's input and plan their activations."""
        relation = act.model.inputs[0]
        fields = act.model.fields_of(relation)
        self.records.propagate(conn, self.ewkfid, relation, fields, upstream.model.outputs[0], oks)
        tuples = self.records.input_tuples(conn, self.ewkfid, relation, fields, oks)
        if oks is None:  # everything so far, except what was already planned
            tuples = tuples[act.total :]
        planned = plan_activations(act.model, tuples, self.spec.expdir, start=act.total)
        self.records.insert_activations(conn, act.actid, act.model, planned)
        act.total += len(planned)
        return len(planned)

    def _run_query(self, act: _Activity) -> None:
        model = act.model
        try:
            tuples = run_query(self.store.db, self.spec, model, self.ewkfid)
        except QueryError as e:
            raise ExecutionError(str(e)) from e
        with self.store.db.begin() as conn:
            output = model.outputs[0]
            self.records.insert_outputs(conn, self.ewkfid, output, [(tup.ik, tup.values) for tup in tuples])
            act.status = Status.FINISHED
            self.records.set_activity_status(conn, act.actid, Status.FINISHED, endtime=now())
        self._emit("activity", f"{model.tag} finished: the query returned {len(tuples)} tuple(s)", model.tag)

    def _check_finished(self, act: _Activity) -> bool:
        upstream = self.pipelined_from.get(act.model.tag)
        if act.status is Status.PIPELINED and upstream and self.acts[upstream].status is not Status.FINISHED:
            return False  # more tuples may come
        with self.store.db.begin() as conn:
            counts = self.records.activation_counts(conn, act.actid)
            pending = counts.get(Status.READY, 0) + counts.get(Status.RUNNING, 0)
            if pending:
                return False
            failed = counts.get(Status.FINISHED_WITH_ERROR, 0)
            if failed and self.spec.execution.user_interaction:
                self.aborted = (
                    f"activity {act.model.tag} has {failed} failed activation(s) and user_interaction is on: "
                    "the execution stops here. Check the provenance (eactivation.terr), fix the cause and "
                    "run the same command again to retry them"
                )
                self._emit("execution", self.aborted, act.model.tag)
                return False
            act.status = Status.FINISHED
            self.records.set_activity_status(conn, act.actid, Status.FINISHED, endtime=now())
        finished = counts.get(Status.FINISHED, 0)
        self._emit(
            "activity", f"{act.model.tag} finished: {finished} finished, {failed} failed", act.model.tag
        )
        return True

    # -- claims and results ----------------------------------------------------------------------
    def claim(
        self,
        worker: str = "local",
        slot: int | None = None,
        *,
        hostname: str | None = None,
        address: str = "",
    ) -> list[ActivationTask]:
        """Activations for one free slot of a worker: one (DYN) or a static share (STA)."""
        if self.aborted is not None:
            return []
        machineid = self.machine(hostname or socket.gethostname(), address)
        dynamic = self.spec.execution.exec_model.is_dynamic
        # FTF: later activities first, so that a tuple goes through the pipeline before new ones start
        order = reversed(self.acts.values()) if self.pipeline else iter(self.acts.values())
        for act in order:
            if act.status not in ACTIVE or act.model.operator not in PROGRAM_OPERATORS:
                continue
            limit = 1 if dynamic else max(1, self._expected(act) // self.capacity)
            with self.store.db.begin() as conn:
                claimed = self.records.claim(
                    conn,
                    act.actid,
                    limit,
                    max_failure=self.spec.execution.max_failure,
                    machineid=machineid,
                    worker=worker,
                    slot=slot,
                )
                if not claimed:
                    continue
                relation = act.model.inputs[0]
                fields = act.model.fields_of(relation)
                tasks = []
                for c in claimed:
                    first: InputTuple = self.records.input_tuple(
                        conn, self.ewkfid, relation, fields, c.first_key
                    )
                    tasks.append(
                        build_task(
                            self.spec, act.model, c.taskid, Path(c.workspace), first, attempt=c.attempt
                        )
                    )
                    self.running[c.taskid, c.attempt] = worker
            return tasks
        return []

    def _expected(self, act: _Activity) -> int:
        """How many activations an activity will have: a pipelined one, as many as its head."""
        while act.status is Status.PIPELINED and act.model.tag in self.pipelined_from:
            act = self.acts[self.pipelined_from[act.model.tag]]
        return act.total

    def complete(self, result: ActivationResult) -> bool:
        """Store an activation's result: its output tuples, or a failure (retried if attempts remain).

        Returns False for a result that is not taken: a late result of an attempt that was handed
        to another worker, or a duplicate of an activation that has already finished.
        """
        self.running.pop((result.taskid, result.attempt), None)
        with self.store.db.begin() as conn:
            found = self.records.activation_key(conn, result.taskid)
            act = self._by_actid.get(found[0]) if found else None
            if found is None or act is None:
                raise ExecutionError(f"activation {result.taskid} is not part of execution {self.ewkfid}")
            input_key = found[1]
            outcome = self.records.attempt_outcome(conn, result.taskid, result.attempt)
            if outcome != RUNNING:
                self._emit(
                    "warning",
                    f"ignored a late result of activation {result.taskid} "
                    f"(attempt {result.attempt}: {outcome})",
                    act.model.tag,
                    result.taskid,
                )
                return False
            status, tries = self.records.activation_status(conn, result.taskid)
            if status is Status.FINISHED:
                self.records.close_attempt(conn, result, DUPLICATE)
                return False
            rows = None
            if result.succeeded:
                try:
                    rows = self._output_rows(act.model, result, input_key)
                except FieldValueError as e:
                    result.succeeded, result.error = False, f"extract: {e}"
            if rows is not None:
                output = act.model.outputs[0]
                oks = self.records.insert_outputs(conn, self.ewkfid, output, rows)
                self.records.store_output_keys(conn, result.taskid, act.actid, output, oks)
                operations = {
                    f.name.upper(): f.operation.value for f in act.model.fields if f.operation is not None
                }
                self.records.store_files(conn, act.actid, result, operations)
                self.records.close_attempt(conn, result, SUCCEEDED)
                self.records.finish_activation(conn, result, Status.FINISHED, tries)
                downstream = self.pipeline.get(act.model.tag)
                if downstream is not None and self.acts[downstream].status is Status.PIPELINED:
                    self._feed(conn, self.acts[downstream], act, oks)
                for copy in self._attempts_of(result.taskid):  # copies that lost the race stop
                    del self.running[result.taskid, copy]
                    self.records.end_attempt(
                        conn, result.taskid, copy, DUPLICATE, f"attempt {result.attempt} finished first"
                    )
            else:
                tries += 1
                self.records.close_attempt(conn, result, FAILED)
                if self._attempts_of(result.taskid):
                    status = Status.RUNNING  # a copy still runs: it decides
                    self.records.count_failure(conn, result.taskid, tries)
                    again = "a copy is still running"
                else:
                    max_failure = self.spec.execution.max_failure
                    status = Status.READY if tries < max_failure else Status.FINISHED_WITH_ERROR
                    self.records.finish_activation(conn, result, status, tries)
                    again = "will run again" if status is Status.READY else "gave up"
                self._emit(
                    "activation",
                    f"{act.model.tag}: activation {result.taskid} failed (attempt {result.attempt} of "
                    f"{self.spec.execution.max_failure}, {again}): {result.error}",
                    act.model.tag,
                    result.taskid,
                )
        self._advance()
        return True

    # -- workers ---------------------------------------------------------------------------------
    def owner(self, taskid: int, attempt: int) -> str | None:
        """The worker running an attempt of an activation, if it is still running."""
        return self.running.get((taskid, attempt))

    def _attempts_of(self, taskid: int) -> list[int]:
        return [attempt for t, attempt in self.running if t == taskid]

    def running_on(self, worker: str) -> list[tuple[int, int]]:
        """The (taskid, attempt) of the activations a worker is running."""
        return [key for key, w in self.running.items() if w == worker]

    def release(
        self, worker: str, outcome: str, reason: str, only: Collection[tuple[int, int]] | None = None
    ) -> list[int]:
        """Hand back the activations a worker was running (``only`` those attempts, if given): it
        left (``interrupted``), was lost, or does not have them.

        They go back to READY without counting as failures, as when an execution resumes. An
        activation whose worker was lost ``LOST_LIMIT`` times is FINISHED_WITH_ERROR, so that a
        program that brings its worker down cannot stop the execution forever.
        """
        keys = [key for key in self.running_on(worker) if only is None or key in only]
        if not keys:
            return []
        with self.store.db.begin() as conn:
            for taskid, attempt in keys:
                del self.running[taskid, attempt]
                error = f"{reason} (worker {worker})"
                if self._attempts_of(taskid):  # a copy still runs: the activation stays RUNNING
                    self.records.end_attempt(conn, taskid, attempt, outcome, error)
                    continue
                status = self.records.release_attempt(conn, taskid, attempt, outcome, error, LOST_LIMIT)
                found = self.records.activation_key(conn, taskid)
                assert found is not None
                act = self._by_actid[found[0]]
                gave_up = " and gave up" if status is Status.FINISHED_WITH_ERROR else ""
                self._emit(
                    "activation",
                    f"{act.model.tag}: activation {taskid} was handed back{gave_up}: "
                    f"{reason} (worker {worker})",
                    act.model.tag,
                    taskid,
                )
        self._advance()
        return [taskid for taskid, _ in keys]

    # -- redundancy and reliability ----------------------------------------------------------------
    def tick(self) -> bool:
        """Periodic work (redundancy); call it every second or so. True when activations became READY."""
        if not self.spec.execution.redundancy or self.aborted is not None:
            return False
        if time.monotonic() - self.last_redundancy_check < self.redundancy_interval:
            return False
        self.last_redundancy_check = time.monotonic()
        return bool(self.copy_slow_activations())

    def copy_slow_activations(self) -> list[int]:
        """Hand out again the activations that run much longer than their activity's finished ones.

        As in the original (``redundancy="true"``, every 15 s): an activation RUNNING for longer
        than mean + 2.33 * stddev of the finished activations of its activity counts one failure
        and becomes READY, so that a copy runs elsewhere while it goes on. The first attempt to
        finish wins; the others are stopped. Unlike the original, an activation with no attempts
        left is not given up while it runs.
        """
        copied = []
        max_failure = self.spec.execution.max_failure
        moment = now()
        with self.store.db.begin() as conn:
            for act in self.acts.values():
                if act.status not in ACTIVE or act.model.operator not in PROGRAM_OPERATORS:
                    continue
                durations = self.records.finished_durations(conn, act.actid)
                if not durations:
                    continue
                limit = statistics.fmean(durations)
                if len(durations) > 1:
                    limit += SLOW_DEVIATIONS * statistics.stdev(durations)
                for taskid, tries, start in self.records.running_since(conn, act.actid):
                    elapsed = (moment - start).total_seconds()
                    if elapsed <= limit or tries + 1 >= max_failure:
                        continue
                    self.records.requeue_copy(conn, taskid, tries + 1)
                    copied.append(taskid)
                    self._emit(
                        "activation",
                        f"{act.model.tag}: activation {taskid} has run for {elapsed:.1f} s, longer than "
                        f"{limit:.1f} s (mean + {SLOW_DEVIATIONS} stddev of its activity): a copy will run "
                        f"(attempt {tries + 2} of {max_failure})",
                        act.model.tag,
                        taskid,
                    )
        return copied

    def machine_reliability(self) -> dict[int, tuple[int, int]]:
        """``machineid → (finished attempts, failed attempts)`` in this execution."""
        with self.store.db.begin() as conn:
            return self.records.machine_attempts(conn, self.ewkfid)

    def abort(self, message: str) -> None:
        """Stop handing out activations: the execution cannot go on."""
        if self.aborted is None:
            self.aborted = message
            self._emit("execution", message)

    def _output_rows(
        self, activity: Activity, result: ActivationResult, input_key: int
    ) -> list[tuple[int, dict[str, Value]]]:
        """Output tuples keyed by the activation's input ``ik`` (REDUCE: the group's smallest)."""
        fields = activity.fields_of(activity.outputs[0])
        return [
            (input_key, {f.key: parse_value(v, f.type, f.name) for f, v in zip(fields, values, strict=True)})
            for values in result.tuples
        ]

    # -- summary ---------------------------------------------------------------------------------
    def summary(self) -> RunSummary:
        result = RunSummary(
            workflow=self.spec.conceptual.tag,
            exec_tag=self.exec_tag,
            ewkfid=self.ewkfid,
            resumed=self.resumed,
            store=self.store.location,
            aborted=self.aborted,
            elapsed=time.monotonic() - self.started,
        )
        with self.store.db.begin() as conn:
            for act in self.acts.values():
                counts = self.records.activation_counts(conn, act.actid)
                result.activities.append(
                    ActivityProgress(
                        tag=act.model.tag,
                        operator=act.model.operator,
                        status=act.status,
                        activations=sum(counts.values()),
                        finished=counts.get(Status.FINISHED, 0),
                        failed=counts.get(Status.FINISHED_WITH_ERROR, 0),
                        pending=counts.get(Status.READY, 0) + counts.get(Status.RUNNING, 0),
                        outputs=self.records.count(conn, self.ewkfid, act.model.outputs[0]),
                    )
                )
        return result

    def _emit(self, kind: str, message: str, activity: str | None = None, taskid: int | None = None) -> None:
        if self.on_event is not None:
            self.on_event(Event(kind, message, activity, taskid))
