"""A worker (cluster mode): runs activations for a coordinator, one per slot at a time.

It registers, claims activations for its free slots, runs each one with the runner and sends
back the result. A heartbeat thread keeps its lease and stops activations the coordinator no
longer counts as this worker's. When the coordinator is unreachable the worker retries for
``connect_timeout`` seconds; when it no longer knows the worker (the lease expired, or the
coordinator was restarted) the worker stops what it was running and registers again.

A persistent worker serves one execution after another: when an execution is over, or its
coordinator goes away, it waits for the next coordinator at the same address, for as long as
it takes (a standing cluster, such as Docker Compose).
"""

from __future__ import annotations

import contextlib
import math
import os
import queue
import socket
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

import grpc

from scicumulus import __version__
from scicumulus.engine.records import now
from scicumulus.rpc.convert import result_to_pb, task_from_pb
from scicumulus.rpc.server import GRPC_OPTIONS
from scicumulus.rpc.v1 import coordinator_pb2 as pb
from scicumulus.rpc.v1 import coordinator_pb2_grpc as pb_grpc
from scicumulus.runner import ActivationResult, ActivationTask, run_activation

CLAIM_WAIT = 5.0
# a persistent worker asks a closing coordinator this often whether the next one has started
NEXT_EXECUTION_POLL = 2.0
RETRYABLE = (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED)

R = TypeVar("R")


class WorkerError(RuntimeError):
    """The worker cannot go on (the coordinator is unreachable or refuses it)."""


class _ShutDown(Exception):
    """shutdown() was called while the worker waited for a coordinator."""


def status_of(error: grpc.RpcError) -> grpc.StatusCode | None:
    return error.code() if isinstance(error, grpc.Call) else None


class Worker:
    def __init__(
        self,
        target: str,
        *,
        slots: int | None = None,
        name: str | None = None,
        token: str | None = None,
        connect_timeout: float = 60.0,
        persistent: bool = False,
        on_event: Callable[[str], None] | None = None,
    ) -> None:
        self.target = target
        self.slots = slots or os.cpu_count() or 1
        self.hostname = socket.gethostname()
        self.name = name or f"{self.hostname}-{os.getpid()}"
        self.metadata = (("authorization", f"Bearer {token}"),) if token else ()
        self.persistent = persistent
        self.connect_timeout = math.inf if persistent else connect_timeout
        self.on_event = on_event
        self.channel = grpc.insecure_channel(target, options=GRPC_OPTIONS)
        self.stub: Any = pb_grpc.CoordinatorStub(self.channel)  # type: ignore[no-untyped-call]
        self.worker_id = ""
        self.heartbeat = 10.0
        self.lock = threading.Lock()
        self.running: dict[tuple[int, int], threading.Event] = {}  # (taskid, attempt) → its cancel event
        self.stop = threading.Event()
        self.rejoin = threading.Event()
        self.completed = 0
        self.idle = True  # not part of an execution (before joining, between executions)
        self.closed = threading.Event()

    # -- calls -----------------------------------------------------------------------------------
    def _call(self, method: Callable[..., R], request: Any, timeout: float) -> R:
        """Call the coordinator, retrying while it is unreachable (for up to ``connect_timeout``)."""
        first_failure: float | None = None
        delay = 0.2
        while True:
            try:
                return method(request, timeout=timeout, metadata=self.metadata)
            except grpc.RpcError as e:
                if status_of(e) not in RETRYABLE or self.stop.is_set():
                    raise
                first_failure = first_failure or time.monotonic()
                if time.monotonic() - first_failure > self.connect_timeout:
                    details = e.details() if isinstance(e, grpc.Call) else str(e)
                    raise WorkerError(f"cannot reach the coordinator at {self.target}: {details}") from e
                if self.closed.wait(delay):
                    raise _ShutDown from e
                delay = min(delay * 2, 5.0)

    def register(self) -> bool:
        """Join the coordinator's execution; False when it is over (a persistent worker waits instead)."""
        waiting = False
        while True:
            try:
                reply = self._call(
                    self.stub.Register,
                    pb.RegisterRequest(
                        name=self.name, hostname=self.hostname, slots=self.slots, version=__version__
                    ),
                    timeout=10.0,
                )
            except grpc.RpcError as e:
                raise WorkerError(f"the coordinator refused the worker: {_details(e)}") from e
            if not reply.over:
                break
            if not self.persistent:
                self._emit(f"execution {reply.exec_tag} of {reply.workflow} is already over")
                return False
            if not waiting:
                self._emit(
                    f"execution {reply.exec_tag} of {reply.workflow} is over: waiting for the next one"
                )
                waiting = True
            if self.closed.wait(NEXT_EXECUTION_POLL):
                raise _ShutDown
        self.worker_id = reply.worker_id
        self.heartbeat = reply.heartbeat_seconds
        self.rejoin.clear()
        self._emit(
            f"joined {reply.workflow} (execution {reply.exec_tag}) at {self.target} as {self.worker_id} "
            f"with {self.slots} slot(s)"
        )
        return True

    # -- main loop -------------------------------------------------------------------------------
    def run(self) -> int:
        """Run activations until the coordinator says the execution is over; returns how many.

        A persistent worker goes on with the next execution, until it is interrupted.
        """
        if self.persistent:
            self._emit(f"persistent: serving the coordinator at {self.target}, one execution after another")
        try:
            while True:
                excluded = self._execution()
                if excluded is not None:
                    raise WorkerError(f"the coordinator stopped using this worker: {excluded}")
                if not self.persistent or self.closed.is_set():
                    return self.completed
        except _ShutDown:
            return self.completed
        finally:
            self.channel.close()

    def shutdown(self) -> None:
        """Let the current execution finish, then stop instead of waiting for the next one."""
        self.closed.set()

    def _execution(self) -> str | None:
        """Take part in one execution; returns why the worker was excluded, if it was."""
        self.stop = threading.Event()
        self.worker_id = ""
        if not self.register():
            return None
        self.idle = False
        beats = threading.Thread(target=self._heartbeats, args=(self.stop,), name="heartbeat", daemon=True)
        beats.start()
        free = list(range(self.slots))
        freed: queue.Queue[int] = queue.Queue()
        try:
            with ThreadPoolExecutor(max_workers=self.slots, thread_name_prefix="slot") as pool:
                try:
                    excluded = self._loop(pool, free, freed)
                except BaseException:
                    self._cancel_all()
                    raise
                # leaving the block waits for the running activations (and sends their results)
        finally:
            self.stop.set()
            self._leave()
            self.idle = True
        return excluded

    def _loop(self, pool: ThreadPoolExecutor, free: list[int], freed: queue.Queue[int]) -> str | None:
        """Claim and run activations until the execution is over; returns why, if excluded."""
        while True:
            while not freed.empty():
                free.append(freed.get_nowait())
            if self.rejoin.is_set():
                self._cancel_all()
                self._emit("the coordinator no longer knows this worker: joining again")
                if not self.register():
                    return None
            if not free:
                with contextlib.suppress(queue.Empty):
                    free.append(freed.get(timeout=1.0))
                continue
            try:
                reply = self._call(
                    self.stub.Claim,
                    pb.ClaimRequest(
                        worker_id=self.worker_id, free_slots=sorted(free), wait_seconds=CLAIM_WAIT
                    ),
                    timeout=CLAIM_WAIT + 30.0,
                )
            except grpc.RpcError as e:
                if status_of(e) is grpc.StatusCode.NOT_FOUND:
                    self.rejoin.set()
                    continue
                raise WorkerError(f"claim failed: {_details(e)}") from e
            if reply.state == pb.ClaimReply.DONE:
                self._cancel_all()  # what still runs is not needed: copies that lost, lost attempts
                self._emit(f"the execution is over; {self.completed} activation(s) run here")
                return None
            if reply.state == pb.ClaimReply.EXCLUDED:
                self._emit(f"{reply.message}; finishing the running activation(s)")
                return str(reply.message)
            for assignment in reply.assignments:
                tasks = [task_from_pb(t) for t in assignment.tasks]
                with self.lock:
                    for task in tasks:
                        self.running[task.taskid, task.attempt] = threading.Event()
                free.remove(assignment.slot)
                pool.submit(self._run_batch, assignment.slot, tasks, freed)

    def _run_batch(self, slot: int, tasks: list[ActivationTask], freed: queue.Queue[int]) -> None:
        try:
            for task in tasks:
                with self.lock:
                    cancel = self.running.get((task.taskid, task.attempt))
                if cancel is None or cancel.is_set():
                    continue
                try:
                    result = run_activation(task, cancel)
                except Exception:  # a bug in the runner must not take the slot down
                    result = ActivationResult(
                        task.taskid,
                        task.attempt,
                        succeeded=False,
                        start=now(),
                        end=now(),
                        error=f"runner error: {traceback.format_exc(limit=3)}",
                    )
                # stays in the heartbeats until the coordinator has the result: one that a worker
                # does not report for a lease is handed out again
                if not cancel.is_set():  # else: handed to another worker, or the worker is stopping
                    self._send(result)
                with self.lock:
                    self.running.pop((task.taskid, task.attempt), None)
        finally:
            freed.put(slot)

    def _send(self, result: ActivationResult) -> None:
        try:
            reply = self._call(
                self.stub.Complete,
                pb.CompleteRequest(worker_id=self.worker_id, result=result_to_pb(result)),
                timeout=60.0,
            )
        except (grpc.RpcError, WorkerError, _ShutDown) as e:
            # the coordinator hands the activation out again: this worker stops reporting it
            self._emit(f"could not send the result of activation {result.taskid}: {_details(e)}")
            return
        if reply.accepted:
            self.completed += 1
        else:
            self._emit(f"the coordinator did not take the result of activation {result.taskid}")

    # -- heartbeats ------------------------------------------------------------------------------
    def _heartbeats(self, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat):
            if self.rejoin.is_set():
                continue
            with self.lock:
                running = [pb.AttemptRef(taskid=t, attempt=a) for t, a in self.running]
            try:
                reply = self.stub.Heartbeat(
                    pb.HeartbeatRequest(worker_id=self.worker_id, running=running),
                    timeout=max(self.heartbeat, 1.0),
                    metadata=self.metadata,
                )
            except grpc.RpcError as e:
                if status_of(e) is grpc.StatusCode.NOT_FOUND:
                    self.rejoin.set()
                continue  # unreachable for now: the claim loop decides when to give up
            with self.lock:
                for ref in reply.cancel:
                    if (ref.taskid, ref.attempt) in self.running:
                        self.running[ref.taskid, ref.attempt].set()
            if reply.cancel:
                stopped = ", ".join(f"{r.taskid} (attempt {r.attempt})" for r in reply.cancel)
                self._emit(f"stopped activation(s) {stopped}: no longer this worker's")

    # -- leaving ---------------------------------------------------------------------------------
    def _cancel_all(self) -> None:
        with self.lock:
            for cancel in self.running.values():
                cancel.set()

    def _leave(self) -> None:
        if not self.worker_id:
            return
        with contextlib.suppress(grpc.RpcError):  # the coordinator is gone, or the execution is over
            self.stub.Leave(pb.LeaveRequest(worker_id=self.worker_id), timeout=5.0, metadata=self.metadata)
        self.worker_id = ""

    def _emit(self, message: str) -> None:
        if self.on_event is not None:
            self.on_event(message)


def _details(error: BaseException) -> str:
    if isinstance(error, grpc.Call):
        return f"{error.code().name}: {error.details()}"
    return str(error)
