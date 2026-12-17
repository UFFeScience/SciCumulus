"""Cluster mode in one process: a coordinator server and workers over real gRPC on localhost."""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import grpc
import pytest

from scicumulus.engine.coordinator import LOST_LIMIT, Coordinator, Event, RunSummary
from scicumulus.engine.records import LOST
from scicumulus.model import FieldType, FileOperation, Operator, Status, WorkflowSpec
from scicumulus.provenance import ProvenanceStore
from scicumulus.rpc.convert import result_from_pb, result_to_pb, task_from_pb, task_to_pb
from scicumulus.rpc.server import CoordinatorService, peer_address, serve
from scicumulus.rpc.v1 import coordinator_pb2 as pb
from scicumulus.rpc.v1 import coordinator_pb2_grpc as pb_grpc
from scicumulus.rpc.worker import Worker, WorkerError
from scicumulus.runner import ActivationResult, ActivationTask, FileField, OutputField, ProducedFile
from tests.conftest import NO_SUCH_TABLE
from tests.unit.test_scheduler import DOUBLE, act, rows, workflow

SLOW = "sleep 0.2; " + DOUBLE


class Cluster:
    """A coordinator served in a thread; workers are added as threads."""

    def __init__(
        self, spec: WorkflowSpec, store: ProvenanceStore, lease: float, token: str | None, **kw: Any
    ) -> None:
        self.events: list[Event] = []
        reliability_interval = kw.pop("reliability_interval", 30.0)
        listen = kw.pop("listen", "127.0.0.1:0")
        self.coordinator = Coordinator(spec, store, on_event=self.events.append, **kw)
        self.coordinator.open()
        self.service = CoordinatorService(
            self.coordinator,
            lease=lease,
            on_event=self.events.append,
            reliability_interval=reliability_interval,
        )
        self.ready = threading.Event()
        self.stop = threading.Event()
        self.port = 0
        self.summary: RunSummary | None = None
        self.error: BaseException | None = None
        self.workers: list[threading.Thread] = []
        self.worker_errors: list[BaseException] = []

        def on_ready(port: int) -> None:
            self.port = port
            self.ready.set()

        def run() -> None:
            try:
                self.summary = serve(
                    self.coordinator,
                    listen=listen,
                    lease=lease,
                    token=token,
                    on_event=self.events.append,
                    on_ready=on_ready,
                    stop=self.stop,
                    service=self.service,
                )
            except BaseException as e:
                self.error = e
                self.ready.set()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        assert self.ready.wait(10) and self.error is None, self.error

    @property
    def target(self) -> str:
        return f"127.0.0.1:{self.port}"

    def add_worker(self, name: str, slots: int = 1, **kw: Any) -> Worker:
        node = Worker(self.target, slots=slots, name=name, connect_timeout=5.0, **kw)

        def run() -> None:
            try:
                node.run()
            except BaseException as e:
                self.worker_errors.append(e)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.workers.append(thread)
        return node

    def stub(self, token: str | None = None) -> tuple[Any, Any]:
        channel = grpc.insecure_channel(self.target)
        metadata = (("authorization", f"Bearer {token}"),) if token else ()
        return pb_grpc.CoordinatorStub(channel), metadata

    def wait(self, timeout: float = 30) -> RunSummary:
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the coordinator did not finish"
        for thread in self.workers:
            thread.join(10)
            assert not thread.is_alive(), "a worker did not exit"
        assert self.error is None, self.error
        assert self.summary is not None
        return self.summary


@pytest.fixture
def cluster(store: ProvenanceStore) -> Iterator[Callable[..., Cluster]]:
    made: list[Cluster] = []

    def make(spec: WorkflowSpec, lease: float = 30.0, token: str | None = None, **kw: Any) -> Cluster:
        c = Cluster(spec, store, lease, token, **kw)
        made.append(c)
        return c

    yield make
    for c in made:
        c.stop.set()
        c.thread.join(10)


def six(folder: Path, command: str = SLOW, n: int = 6, **kw: Any) -> WorkflowSpec:
    """One MAP activity with six tuples, then a MAP that doubles again."""
    return workflow(
        folder,
        act("act1", "MAP", command, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        act(
            "act2",
            "MAP",
            DOUBLE,
            inp="IAct2",
            out="OAct2",
            fields=[("ID", "io"), ("T2", "io")],
            dependency="act1",
        ),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(n)),
        **kw,
    )


# -- messages -------------------------------------------------------------------------------------
def test_tasks_and_results_survive_the_protocol() -> None:
    task = ActivationTask(
        taskid=7, activity="act1", operator=Operator.REDUCE, workspace="/x/act1/0", command="run %=ID%",
        workflow_dir="/x", experiment_dir="/x/exp", input_key=3, input_values={"ID": "1", "S": ""},
        output_fields=[OutputField("ID", FieldType.FLOAT), OutputField("F", FieldType.FILE)],
        template="%=WFDIR%/t", extractor=None,
        files=[FileField("F", FileOperation.COPY, True, "/x/in.txt"), FileField("G")],
        attempt=2, fail_on_nonzero_exit=True, timeout=1.5,
    )  # fmt: skip
    assert task_from_pb(pb.Task.FromString(task_to_pb(task).SerializeToString())) == task
    start = datetime(2026, 12, 17, 10, 0, 0, 123456, tzinfo=UTC)
    result = ActivationResult(
        taskid=7, attempt=2, succeeded=True, start=start, end=start, command_line="run 1", exit_status=0,
        stdout="out", stderr="", error=None, tuples=[["1", "a.txt"], ["2", ""]],
        files=[ProducedFile("F", "/x/act1/0", "a.txt", 10, start), ProducedFile("G", "/d", "b", None, None)],
    )  # fmt: skip
    assert result_from_pb(pb.Result.FromString(result_to_pb(result).SerializeToString())) == result
    failed = ActivationResult(7, 1, succeeded=False, start=start, end=start, error="extract: x")
    assert result_from_pb(result_to_pb(failed)) == failed


def test_the_generated_code_matches_the_proto_file(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    subprocess.run([sys.executable, str(root / "scripts" / "generate_protos.py"), str(tmp_path)], check=True)
    committed = root / "src" / "scicumulus" / "rpc" / "v1"
    generated = tmp_path / "scicumulus" / "rpc" / "v1"
    names = ["coordinator_pb2.py", "coordinator_pb2.pyi", "coordinator_pb2_grpc.py"]
    for name in names:
        assert (generated / name).read_text() == (committed / name).read_text(), (
            f"{name} is out of date: run 'uv run python scripts/generate_protos.py'"
        )


@pytest.mark.parametrize(
    ("peer", "address"),
    [("ipv4:10.0.0.5:51234", "10.0.0.5"), ("ipv6:[::1]:5000", "::1"), ("unix:/tmp/s", "/tmp/s")],
)
def test_peer_address(peer: str, address: str) -> None:
    assert peer_address(peer) == address


# -- whole runs -----------------------------------------------------------------------------------
def test_two_workers_share_an_execution(tmp_path: Path, store: ProvenanceStore, cluster: Any) -> None:
    spec = six(tmp_path / "wf")
    c = cluster(spec)
    c.add_worker("w-a", slots=2)
    c.add_worker("w-b", slots=2)
    summary = c.wait()
    assert summary.finished and summary.failed_activations == 0
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact2")) == [(float(i), 4.0 * i) for i in range(6)]
    by_worker = dict(
        rows(store, spec, "SELECT worker, count(*) FROM public.eactivation_attempt GROUP BY worker")
    )
    assert set(by_worker) == {"w-a", "w-b"} and sum(by_worker.values()) == 12
    assert rows(store, spec, "SELECT DISTINCT outcome FROM public.eactivation_attempt") == [("succeeded",)]
    assert rows(store, spec, "SELECT count(*) FROM public.emachine WHERE address = '127.0.0.1'") == [(1,)]
    messages = [e.message for e in c.events]
    assert any(m.startswith("worker w-a joined from ") and m.endswith("with 2 slot(s)") for m in messages)
    assert not c.worker_errors


def test_workers_pipeline_tuples(tmp_path: Path, store: ProvenanceStore, cluster: Any) -> None:
    from tests.unit.test_pipeline import activity_times, first_start, three_maps

    spec = three_maps(tmp_path / "wf", "DYN_FTF")
    c = cluster(spec)
    c.add_worker("w-a")
    c.add_worker("w-b")
    summary = c.wait()
    assert summary.finished and summary.failed_activations == 0
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact3")) == [(float(i), 8.0 * i) for i in range(1, 5)]
    assert first_start(store, spec, "act3") < activity_times(store, spec)["act1"][2]
    assert not c.worker_errors


def test_a_persistent_worker_serves_one_execution_after_another(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    first = cluster(six(tmp_path / "a"))
    messages: list[str] = []
    node = Worker(first.target, slots=2, name="standing", persistent=True, on_event=messages.append)
    thread = threading.Thread(target=node.run, daemon=True)
    thread.start()
    assert first.wait().finished
    assert thread.is_alive() and not node.worker_id  # it left, and waits for the next coordinator
    second_spec = six(tmp_path / "b", tag="other")
    second = cluster(second_spec, listen=first.target)  # a new coordinator at the same address
    assert second.wait().finished
    node.shutdown()
    thread.join(10)
    assert not thread.is_alive()
    assert node.completed == 24  # 12 activations in each execution
    by_execution = rows(
        store, second_spec, "SELECT w.tag, a.worker, count(*) FROM public.eactivation_attempt a "
        "JOIN public.eactivation e ON a.taskid = e.taskid JOIN public.eactivity t ON e.actid = t.actid "
        "JOIN public.eworkflow w ON t.wkfid = w.ewkfid GROUP BY w.tag, a.worker",
    )  # fmt: skip
    assert sorted(by_execution) == [("other", "standing", 12), ("wf", "standing", 12)]
    assert sum(m.startswith("joined ") for m in messages) == 2


def test_a_worker_that_joins_a_finished_execution_exits(tmp_path: Path, store: ProvenanceStore) -> None:
    from concurrent.futures import ThreadPoolExecutor

    spec = six(tmp_path / "wf", n=0)  # no tuples: over as soon as it opens
    coordinator = Coordinator(spec, store)
    coordinator.open()
    assert coordinator.done
    service = CoordinatorService(coordinator, lease=30.0)
    server = grpc.server(ThreadPoolExecutor(max_workers=4))
    pb_grpc.add_CoordinatorServicer_to_server(service, server)  # type: ignore[no-untyped-call]
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    try:
        messages: list[str] = []
        node = Worker(f"127.0.0.1:{port}", slots=1, on_event=messages.append)
        assert node.run() == 0
        assert messages == ["execution wf-1 of wf is already over"]
        assert not service.workers
    finally:
        server.stop(0)


def test_worker_names_are_made_unique(tmp_path: Path, cluster: Any) -> None:
    c = cluster(six(tmp_path / "wf"))
    stub, _ = c.stub()
    ids = [stub.Register(pb.RegisterRequest(name="node", hostname="h", slots=1)).worker_id for _ in range(3)]
    assert ids == ["node", "node-2", "node-3"]


def test_static_model_spreads_shares_over_all_slots(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    spec = workflow(
        tmp_path / "wf",
        act("act1", "MAP", SLOW, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(8)),
        execution='execmodel="STA_FAF"',
    )
    c = cluster(spec)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="a", hostname="h", slots=2))
    stub.Register(pb.RegisterRequest(name="b", hostname="h", slots=2))
    reply = stub.Claim(pb.ClaimRequest(worker_id="a", free_slots=[0, 1], wait_seconds=0))
    # 8 activations over 4 slots: 2 for each slot
    assert [(a.slot, [t.taskid for t in a.tasks]) for a in reply.assignments] == [(0, [1, 2]), (1, [3, 4])]


# -- leases ---------------------------------------------------------------------------------------
def test_a_lost_worker_does_not_hang_the_execution(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    spec = six(tmp_path / "wf")
    c = cluster(spec, lease=1.5)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="ghost", hostname="h", slots=2))
    claimed = stub.Claim(pb.ClaimRequest(worker_id="ghost", free_slots=[0, 1], wait_seconds=0))
    taken = [t for a in claimed.assignments for t in a.tasks]
    assert [t.taskid for t in taken] == [1, 2]  # then the ghost goes silent
    deadline = time.monotonic() + 10
    while not any(e.message.startswith("worker ghost was lost") for e in c.events):
        assert time.monotonic() < deadline, "the ghost's lease did not expire"
        time.sleep(0.1)
    # its late result is not taken
    late = result_to_pb(
        ActivationResult(1, 1, succeeded=True, start=datetime.now(UTC), end=datetime.now(UTC))
    )
    assert stub.Complete(pb.CompleteRequest(worker_id="ghost", result=late)).accepted is False
    c.add_worker("real", slots=2)
    summary = c.wait()
    assert summary.finished and summary.failed_activations == 0
    attempts = rows(
        store,
        spec,
        "SELECT taskid, attempt, worker, outcome FROM public.eactivation_attempt WHERE taskid <= 2",
    )
    assert sorted(attempts) == [(1, 1, "ghost", LOST), (1, 2, "real", "succeeded"),
                                (2, 1, "ghost", LOST), (2, 2, "real", "succeeded")]  # fmt: skip
    # a lost attempt is not a failure of the activation
    assert rows(store, spec, "SELECT max(failure_tries) FROM public.eactivation") == [(0,)]
    assert any(e.message == "worker ghost was lost: no word from the worker for 1.5 s" for e in c.events)


def test_activations_whose_claim_reply_was_lost_are_handed_out_again(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    """A worker that stays alive but never got its claim's reply (it gave up on the call, the
    connection broke) must not keep the activations: the execution would never end."""
    spec = six(tmp_path / "wf")
    c = cluster(spec, lease=1.5)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="forgetful", hostname="h", slots=2))
    claimed = stub.Claim(pb.ClaimRequest(worker_id="forgetful", free_slots=[0, 1], wait_seconds=0))
    assert [t.taskid for a in claimed.assignments for t in a.tasks] == [1, 2]  # the reply is "lost"
    stop = threading.Event()

    def heartbeats() -> None:  # alive, but running nothing
        while not stop.wait(0.3):
            stub.Heartbeat(pb.HeartbeatRequest(worker_id="forgetful"))

    beating = threading.Thread(target=heartbeats, daemon=True)
    beating.start()
    try:
        c.add_worker("real", slots=2)
        summary = c.wait()
    finally:
        stop.set()
        beating.join(5)
    assert summary.finished and summary.failed_activations == 0
    attempts = rows(
        store,
        spec,
        "SELECT taskid, attempt, worker, outcome FROM public.eactivation_attempt WHERE taskid <= 2",
    )
    assert sorted(attempts) == [(1, 1, "forgetful", LOST), (1, 2, "real", "succeeded"),
                                (2, 1, "forgetful", LOST), (2, 2, "real", "succeeded")]  # fmt: skip
    assert rows(store, spec, "SELECT max(failure_tries) FROM public.eactivation") == [(0,)]
    assert not any(e.message.startswith("worker forgetful was lost") for e in c.events)  # it was alive
    handed_back = [e.message for e in c.events if "the reply to its claim was lost" in e.message]
    assert len(handed_back) == 2


def test_activations_longer_than_the_lease_stay_with_their_worker(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    spec = six(tmp_path / "wf", command="sleep 2.5; " + DOUBLE, n=2)
    c = cluster(spec, lease=1.0)
    c.add_worker("steady", slots=2)
    summary = c.wait()
    assert summary.finished and summary.failed_activations == 0
    outcomes = rows(store, spec, "SELECT DISTINCT attempt, outcome FROM public.eactivation_attempt")
    assert outcomes == [(1, "succeeded")]
    assert not any("handed back" in e.message for e in c.events)


def test_a_lost_worker_is_told_to_register_again(tmp_path: Path, cluster: Any) -> None:
    c = cluster(six(tmp_path / "wf"), lease=1.0)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="slow", hostname="h", slots=1))
    time.sleep(1.6)
    with pytest.raises(grpc.RpcError) as info:
        stub.Heartbeat(pb.HeartbeatRequest(worker_id="slow"))
    assert info.value.code() is grpc.StatusCode.NOT_FOUND


def test_heartbeats_cancel_activations_that_are_not_the_workers(tmp_path: Path, cluster: Any) -> None:
    c = cluster(six(tmp_path / "wf"))
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="a", hostname="h", slots=1))
    stub.Register(pb.RegisterRequest(name="b", hostname="h", slots=1))
    (assignment,) = stub.Claim(pb.ClaimRequest(worker_id="a", free_slots=[0], wait_seconds=0)).assignments
    task = assignment.tasks[0]
    mine = [pb.AttemptRef(taskid=task.taskid, attempt=task.attempt)]
    other = [pb.AttemptRef(taskid=task.taskid, attempt=task.attempt + 1)]
    assert list(stub.Heartbeat(pb.HeartbeatRequest(worker_id="a", running=mine)).cancel) == []
    assert list(stub.Heartbeat(pb.HeartbeatRequest(worker_id="a", running=other)).cancel) == other
    assert list(stub.Heartbeat(pb.HeartbeatRequest(worker_id="b", running=mine)).cancel) == mine


def test_a_worker_that_leaves_hands_its_activations_back(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    spec = six(tmp_path / "wf")
    c = cluster(spec)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="leaving", hostname="h", slots=1))
    stub.Claim(pb.ClaimRequest(worker_id="leaving", free_slots=[0], wait_seconds=0))
    stub.Leave(pb.LeaveRequest(worker_id="leaving"))
    c.add_worker("staying", slots=3)
    assert c.wait().finished
    assert rows(
        store,
        spec,
        "SELECT worker, outcome FROM public.eactivation_attempt WHERE taskid = 1 ORDER BY attempt",
    ) == [
        ("leaving", "interrupted"),
        ("staying", "succeeded"),
    ]


def test_an_activation_whose_worker_keeps_dying_is_given_up(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = six(tmp_path / "wf")
    coordinator = Coordinator(spec, store)
    coordinator.open()
    for attempt in range(1, LOST_LIMIT + 1):
        (task,) = coordinator.claim(f"w{attempt}", 0)
        assert (task.taskid, task.attempt) == (1, attempt)
        assert coordinator.release(f"w{attempt}", LOST, "no word") == [1]
    assert rows(store, spec, "SELECT status FROM public.eactivation WHERE taskid = 1") == [
        ("FINISHED_WITH_ERROR",)
    ]
    assert coordinator.claim("w9", 0)[0].taskid == 2


# -- workers --------------------------------------------------------------------------------------
def test_workers_need_the_token(tmp_path: Path, cluster: Any) -> None:
    c = cluster(six(tmp_path / "wf"), token="s3cret")
    stub, _ = c.stub()
    with pytest.raises(grpc.RpcError) as info:
        stub.Register(pb.RegisterRequest(name="x", hostname="h", slots=1))
    assert info.value.code() is grpc.StatusCode.UNAUTHENTICATED
    with pytest.raises(WorkerError, match="UNAUTHENTICATED"):
        Worker(c.target, token="wrong", connect_timeout=1).run()
    c.add_worker("good", slots=3, token="s3cret")
    assert c.wait().finished


def test_a_worker_gives_up_when_no_coordinator_answers() -> None:
    started = time.monotonic()
    with pytest.raises(WorkerError, match=re.escape("cannot reach the coordinator at 127.0.0.1:9")):
        Worker("127.0.0.1:9", connect_timeout=1.0).run()
    assert time.monotonic() - started < 10


def test_a_worker_stops_activations_it_lost(tmp_path: Path, store: ProvenanceStore, cluster: Any) -> None:
    spec = six(tmp_path / "wf", command="sleep 30; " + DOUBLE)
    c = cluster(spec, lease=3.0)  # heartbeats every second
    node = c.add_worker("w", slots=1)
    deadline = time.monotonic() + 10
    while not node.running and time.monotonic() < deadline:
        time.sleep(0.05)
    (key,) = node.running
    # the coordinator hands the activation to someone else (as if this worker's lease had expired)
    with c.service.cond:
        c.coordinator.release("w", LOST, "test")
        c.coordinator.claim("other", 0)
    deadline = time.monotonic() + 10
    while key in node.running and time.monotonic() < deadline:
        time.sleep(0.05)
    assert key not in node.running, "the heartbeat did not stop the activation"
    c.stop.set()


def test_an_execution_error_stops_the_workers(tmp_path: Path, store: ProvenanceStore, cluster: Any) -> None:
    spec = workflow(
        tmp_path / "wf",
        act("act1", "MAP", DOUBLE, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        act("act2", "MR_QUERY", "SELECT ik, id, t2 FROM nowhere", inp="IAct2", out="OAct2",
            fields=[("ID", "io"), ("T2", "io")], dependency="act1"),
        dataset="ID;T2\n1;1\n2;2\n",
    )  # fmt: skip
    c = cluster(spec)
    c.add_worker("w", slots=2)
    summary = c.wait()
    assert summary.aborted is not None
    assert re.search(NO_SUCH_TABLE.format("nowhere"), summary.aborted), summary.aborted
    assert [(a.tag, a.status) for a in summary.activities] == [
        ("act1", Status.FINISHED),
        ("act2", Status.RUNNING),
    ]
    assert not c.worker_errors


# -- redundancy and reliability -------------------------------------------------------------------
def test_redundancy_across_workers(tmp_path: Path, store: ProvenanceStore, cluster: Any) -> None:
    """Activation 4's first attempt hangs: a copy runs, and the hung attempt is stopped."""
    command = "if [ %=ID% = 4 ] && [ ! -e hung ]; then touch hung; sleep 60; fi; sleep 0.2; " + DOUBLE
    spec = workflow(
        tmp_path / "wf",
        act("act1", "MAP", command, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(1, 7)),
        execution='execmodel="DYN_FAF" max_failure="2" redundancy="true"',
    )
    c = cluster(spec, lease=3.0, redundancy_interval=0.3)
    c.add_worker("a", slots=2)
    c.add_worker("b", slots=2)
    begin = time.monotonic()
    summary = c.wait()
    assert time.monotonic() - begin < 20, "the hung attempt was waited for"
    assert summary.finished and summary.failed_activations == 0
    outcomes = rows(store, spec, "SELECT attempt, outcome FROM public.eactivation_attempt WHERE taskid = 4")
    assert sorted(outcomes) == [(1, "duplicate"), (2, "succeeded")]
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact1")) == [(float(i), 2.0 * i) for i in range(1, 7)]


def reliability_spec(folder: Path) -> WorkflowSpec:
    return workflow(
        folder,
        act("act1", "MAP", SLOW, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(1, 9)),
        execution='execmodel="DYN_FAF" max_failure="3" reliability="0.5"',
    )


def fail(stub: Any, worker: str, times: int) -> None:
    for _ in range(times):
        (assignment,) = stub.Claim(
            pb.ClaimRequest(worker_id=worker, free_slots=[0], wait_seconds=0)
        ).assignments
        task = assignment.tasks[0]
        now = datetime.now(UTC)
        failed = ActivationResult(
            task.taskid, task.attempt, succeeded=False, start=now, end=now, error="boom"
        )
        assert stub.Complete(pb.CompleteRequest(worker_id=worker, result=result_to_pb(failed))).accepted


def test_unreliable_machines_get_no_more_work(tmp_path: Path, store: ProvenanceStore, cluster: Any) -> None:
    spec = reliability_spec(tmp_path / "wf")
    c = cluster(spec, reliability_interval=3600)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="bad", hostname="flaky-host", slots=1))
    stub.Register(pb.RegisterRequest(name="good", hostname="sound-host", slots=1))
    fail(stub, "bad", 2)
    assert c.service.check_reliability()
    reply = stub.Claim(pb.ClaimRequest(worker_id="bad", free_slots=[0], wait_seconds=0))
    assert reply.state == pb.ClaimReply.EXCLUDED
    assert reply.message == (
        "flaky-host (127.0.0.1) is no longer used: 2 of its 2 attempt(s) failed, so its reliability "
        "0.00 is below the workflow's 0.5"
    )
    with pytest.raises(grpc.RpcError) as info:  # nor do new workers on it
        stub.Register(pb.RegisterRequest(name="again", hostname="flaky-host", slots=1))
    assert info.value.code() is grpc.StatusCode.FAILED_PRECONDITION
    good = stub.Claim(pb.ClaimRequest(worker_id="good", free_slots=[0], wait_seconds=0))
    assert good.state == pb.ClaimReply.WORK
    assert c.coordinator.aborted is None


def test_no_reliable_machine_left_stops_the_execution(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    spec = reliability_spec(tmp_path / "wf")
    c = cluster(spec, reliability_interval=3600)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="bad", hostname="flaky-host", slots=1))
    fail(stub, "bad", 1)
    c.service.check_reliability()
    reply = stub.Claim(pb.ClaimRequest(worker_id="bad", free_slots=[0], wait_seconds=0))
    assert reply.state == pb.ClaimReply.DONE
    summary = c.wait()
    assert summary.aborted is not None
    assert "every worker's machine is below the workflow's reliability 0.5" in summary.aborted


def test_a_worker_on_an_excluded_machine_finishes_and_exits(
    tmp_path: Path, store: ProvenanceStore, cluster: Any
) -> None:
    spec = reliability_spec(tmp_path / "wf")
    c = cluster(spec)
    stub, _ = c.stub()
    stub.Register(pb.RegisterRequest(name="other", hostname="other-host", slots=1))  # keeps the run going
    machine = c.coordinator.machine(socket.gethostname(), "127.0.0.1")
    node = c.add_worker("w", slots=1)
    deadline = time.monotonic() + 10
    while not node.running and time.monotonic() < deadline:
        time.sleep(0.05)
    with c.service.cond:
        c.service.excluded[machine] = "excluded by the test"
    c.workers[0].join(15)
    assert not c.workers[0].is_alive()
    (error,) = c.worker_errors
    assert isinstance(error, WorkerError)
    assert str(error) == "the coordinator stopped using this worker: excluded by the test"
    # what it was running when excluded finished and was taken
    assert rows(
        store, spec, "SELECT DISTINCT outcome FROM public.eactivation_attempt WHERE worker = 'w'"
    ) == [("succeeded",)]
