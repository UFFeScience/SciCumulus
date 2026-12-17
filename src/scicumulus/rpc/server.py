"""The coordinator's gRPC server (cluster mode).

One :class:`~scicumulus.engine.coordinator.Coordinator` serves all workers; every call holds
one lock (a condition, so that ``Claim`` can wait for work without polling). A worker keeps
its lease by calling the coordinator (a heartbeat, a claim, a result) at least once per lease;
when it misses it, its running activations are handed back and other workers run them.
"""

from __future__ import annotations

import hmac
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import grpc

from scicumulus import __version__
from scicumulus.engine.coordinator import Coordinator, Event, RunSummary
from scicumulus.engine.records import INTERRUPTED, LOST
from scicumulus.rpc.convert import result_from_pb, task_to_pb
from scicumulus.rpc.v1 import coordinator_pb2 as pb
from scicumulus.rpc.v1 import coordinator_pb2_grpc as pb_grpc
from scicumulus.runner.task import ActivationResult, ActivationTask

DEFAULT_PORT = 50051
DEFAULT_LEASE = 30.0
MAX_WAIT = 5.0  # the longest a Claim waits for work before answering WAIT
MESSAGE_LIMIT = 64 * 1024 * 1024
GRPC_OPTIONS = [
    ("grpc.max_receive_message_length", MESSAGE_LIMIT),
    ("grpc.max_send_message_length", MESSAGE_LIMIT),
]


@dataclass(slots=True)
class WorkerInfo:
    worker_id: str
    hostname: str
    address: str
    slots: int
    last_seen: float
    alive: bool = True
    told_done: bool = False


class CoordinatorService(pb_grpc.CoordinatorServicer):
    def __init__(
        self,
        coordinator: Coordinator,
        *,
        lease: float = DEFAULT_LEASE,
        on_event: Callable[[Event], None] | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.lease = lease
        self.heartbeat = lease / 3
        self.max_wait = min(MAX_WAIT, lease / 3)
        self.on_event = on_event
        self.cond = threading.Condition()  # reentrant: handlers may call each other's helpers
        self.workers: dict[str, WorkerInfo] = {}

    # -- RPCs ------------------------------------------------------------------------------------
    def Register(self, request: pb.RegisterRequest, context: grpc.ServicerContext) -> pb.RegisterReply:
        with self.cond:
            base = request.name or request.hostname or "worker"
            worker_id, n = base, 2
            while worker_id in self.workers:
                worker_id, n = f"{base}-{n}", n + 1
            info = WorkerInfo(
                worker_id=worker_id,
                hostname=request.hostname or "unknown",
                address=peer_address(context.peer()),
                slots=max(1, request.slots),
                last_seen=time.monotonic(),
            )
            self.workers[worker_id] = info
            self._update_capacity()
            self._emit(
                f"worker {worker_id} joined from {info.hostname} ({info.address}) with {info.slots} slot(s)"
            )
            self.cond.notify_all()
            return pb.RegisterReply(
                worker_id=worker_id,
                heartbeat_seconds=self.heartbeat,
                lease_seconds=self.lease,
                workflow=self.coordinator.spec.conceptual.tag,
                exec_tag=self.coordinator.exec_tag,
            )

    def Claim(self, request: pb.ClaimRequest, context: grpc.ServicerContext) -> pb.ClaimReply:
        deadline = time.monotonic() + min(max(request.wait_seconds, 0.0), self.max_wait)
        with self.cond:
            while True:
                info = self._alive(request.worker_id, context)
                if self.coordinator.done:
                    info.told_done = True
                    return pb.ClaimReply(state=pb.ClaimReply.DONE)
                assignments = []
                for slot in request.free_slots:
                    tasks = self._claim(info, slot)
                    if not tasks:
                        break
                    assignments.append(pb.Assignment(slot=slot, tasks=[task_to_pb(t) for t in tasks]))
                if assignments:
                    return pb.ClaimReply(state=pb.ClaimReply.WORK, assignments=assignments)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return pb.ClaimReply(state=pb.ClaimReply.WAIT)
                self.cond.wait(remaining)

    def Complete(self, request: pb.CompleteRequest, context: grpc.ServicerContext) -> pb.CompleteReply:
        with self.cond:
            info = self.workers.get(request.worker_id)
            if info is not None and info.alive:
                info.last_seen = time.monotonic()
            # a result from a worker that was lost is still offered: the coordinator ignores it
            # when its attempt was handed to another worker
            result = result_from_pb(request.result)
            accepted = self._complete(result)
            self.cond.notify_all()
            return pb.CompleteReply(accepted=accepted)

    def Heartbeat(self, request: pb.HeartbeatRequest, context: grpc.ServicerContext) -> pb.HeartbeatReply:
        with self.cond:
            info = self._alive(request.worker_id, context)
            cancel = [t for t in request.running if self.coordinator.owner(t) != info.worker_id]
            done = self.coordinator.done
            info.told_done |= done
            return pb.HeartbeatReply(cancel=cancel, done=done)

    def Leave(self, request: pb.LeaveRequest, context: grpc.ServicerContext) -> pb.LeaveReply:
        with self.cond:
            info = self.workers.get(request.worker_id)
            if info is not None and info.alive:
                info.alive = False
                self._release(info.worker_id, INTERRUPTED, "the worker left")
                self._update_capacity()
                self._emit(f"worker {info.worker_id} left")
                self.cond.notify_all()
            return pb.LeaveReply()

    # -- leases ----------------------------------------------------------------------------------
    def reap(self) -> list[str]:
        """Release the activations of the workers whose lease expired; returns those workers."""
        lost = []
        with self.cond:
            now = time.monotonic()
            for info in self.workers.values():
                if info.alive and now - info.last_seen > self.lease:
                    info.alive = False
                    lost.append(info.worker_id)
                    reason = f"no word from the worker for {self.lease:g} s"
                    self._emit(f"worker {info.worker_id} was lost: {reason}")
                    self._release(info.worker_id, LOST, reason)
            if lost:
                self._update_capacity()
                self.cond.notify_all()
        return lost

    def all_told(self) -> bool:
        """Whether every live worker has heard that the execution is over."""
        with self.cond:
            return all(i.told_done or not i.alive for i in self.workers.values())

    # -- helpers ---------------------------------------------------------------------------------
    def _alive(self, worker_id: str, context: grpc.ServicerContext) -> WorkerInfo:
        info = self.workers.get(worker_id)
        if info is None or not info.alive:
            context.abort(grpc.StatusCode.NOT_FOUND, f"unknown or lost worker {worker_id!r}: register again")
            raise AssertionError("unreachable")  # context.abort raises
        info.last_seen = time.monotonic()
        return info

    def _claim(self, info: WorkerInfo, slot: int) -> list[ActivationTask]:
        try:
            return self.coordinator.claim(info.worker_id, slot, hostname=info.hostname, address=info.address)
        except Exception as e:
            self._fatal(e)
            return []

    def _complete(self, result: ActivationResult) -> bool:
        try:
            return self.coordinator.complete(result)
        except Exception as e:
            self._fatal(e)
            return False

    def _release(self, worker: str, outcome: str, reason: str) -> None:
        try:
            self.coordinator.release(worker, outcome, reason)
        except Exception as e:
            self._fatal(e)

    def _fatal(self, error: Exception) -> None:
        """An error the coordinator cannot recover from stops the execution (it can be resumed)."""
        self.coordinator.abort(f"the execution stopped: {error}")
        self.cond.notify_all()

    def _update_capacity(self) -> None:
        self.coordinator.capacity = max(1, sum(i.slots for i in self.workers.values() if i.alive))

    def _emit(self, message: str) -> None:
        if self.on_event is not None:
            self.on_event(Event("worker", message))


def peer_address(peer: str) -> str:
    """The address in a gRPC peer string (``ipv4:10.0.0.5:51234``, ``ipv6:[::1]:51234``)."""
    kind, _, rest = peer.partition(":")
    if kind == "ipv6" and rest.startswith("["):
        return rest[1 : rest.index("]")]
    if kind == "ipv4":
        return rest.rpartition(":")[0]
    return rest or peer


class TokenCheck(grpc.ServerInterceptor):
    """Refuse calls that do not carry ``authorization: Bearer <token>``."""

    def __init__(self, token: str) -> None:
        self.expected = f"Bearer {token}".encode()

        def deny(request: Any, context: grpc.ServicerContext) -> Any:
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "wrong or missing token")

        self.deny: Any = grpc.unary_unary_rpc_method_handler(deny)

    def intercept_service(self, continuation: Callable[[Any], Any], details: Any) -> Any:
        given = dict(details.invocation_metadata).get("authorization", "")
        if hmac.compare_digest(str(given).encode(), self.expected):
            return continuation(details)
        return self.deny


def serve(
    coordinator: Coordinator,
    *,
    listen: str = f"0.0.0.0:{DEFAULT_PORT}",
    lease: float = DEFAULT_LEASE,
    token: str | None = None,
    on_event: Callable[[Event], None] | None = None,
    on_ready: Callable[[int], None] | None = None,
    stop: threading.Event | None = None,
    service: CoordinatorService | None = None,
) -> RunSummary:
    """Serve ``coordinator`` (already opened) until its execution is over; returns the summary.

    ``on_ready`` receives the port (useful with port 0). Setting ``stop`` ends the server early,
    leaving the execution as it is: running the coordinator again resumes it. ``service`` is
    for tests that need its lock; it must serve ``coordinator``.
    """
    service = service or CoordinatorService(coordinator, lease=lease, on_event=on_event)
    server = grpc.server(
        ThreadPoolExecutor(max_workers=64, thread_name_prefix="rpc"),
        interceptors=[TokenCheck(token)] if token else [],
        options=GRPC_OPTIONS,
    )
    pb_grpc.add_CoordinatorServicer_to_server(service, server)  # type: ignore[no-untyped-call]
    try:
        port = server.add_insecure_port(listen)
    except RuntimeError as e:
        raise OSError(f"cannot listen on {listen}: {e}") from e
    server.start()
    if on_event is not None:
        on_event(
            Event("execution", f"coordinator {__version__} listening on {listen.rpartition(':')[0]}:{port}")
        )
    if on_ready is not None:
        on_ready(port)
    stop = stop or threading.Event()
    try:
        with service.cond:
            while not coordinator.done and not stop.is_set():
                service.cond.wait(min(service.heartbeat, 1.0))
                service.reap()
        # let every worker hear that the execution is over before the server goes away
        deadline = time.monotonic() + service.heartbeat + service.max_wait + 1.0
        while not stop.is_set() and not service.all_told() and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        server.stop(grace=1.0).wait()
    return coordinator.summary()
