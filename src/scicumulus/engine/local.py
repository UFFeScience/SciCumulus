"""Local mode: the coordinator and one worker with ``cores`` slots, in one process.

Activations run in threads (each one runs its command in a subprocess). The coordinator is
called from the main thread only. Ctrl-C stops the running commands and leaves the execution
as it is: running the same command again resumes it.
"""

from __future__ import annotations

import os
import queue
import threading
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from scicumulus.engine.coordinator import REDUNDANCY_INTERVAL, Coordinator, Event, ExecutionError, RunSummary
from scicumulus.engine.records import now
from scicumulus.model import WorkflowSpec
from scicumulus.provenance.store import ProvenanceStore
from scicumulus.runner import ActivationResult, ActivationTask, run_activation

WORKER = "local"


@dataclass(slots=True)
class _SlotFree:
    slot: int


def default_cores(spec: WorkflowSpec) -> int:
    return spec.execution.cores or os.cpu_count() or 1


def run_local(
    spec: WorkflowSpec,
    store: ProvenanceStore,
    *,
    cores: int | None = None,
    exec_tag: str | None = None,
    restart: bool = False,
    on_event: Callable[[Event], None] | None = None,
    on_result: Callable[[ActivationTask, ActivationResult], None] | None = None,
    redundancy_interval: float = REDUNDANCY_INTERVAL,
) -> RunSummary:
    slots = cores or default_cores(spec)
    coordinator = Coordinator(
        spec,
        store,
        exec_tag=exec_tag,
        capacity=slots,
        restart=restart,
        on_event=on_event,
        redundancy_interval=redundancy_interval,
    )
    coordinator.open()
    results: queue.Queue[tuple[ActivationTask, ActivationResult] | _SlotFree] = queue.Queue()
    cancel = threading.Event()
    stops: dict[tuple[int, int], threading.Event] = {}  # (taskid, attempt) → stops that command
    free = list(range(slots - 1, -1, -1))
    busy = 0
    with ThreadPoolExecutor(max_workers=slots, thread_name_prefix="slot") as pool:
        try:
            while True:
                while free and not coordinator.done:
                    batch = coordinator.claim(WORKER, free[-1])
                    if not batch:
                        break
                    for task in batch:
                        stops[task.taskid, task.attempt] = threading.Event()
                    pool.submit(_run_batch, batch, free.pop(), results, cancel, stops)
                    busy += 1
                if busy == 0:
                    if coordinator.done:
                        break
                    raise ExecutionError(
                        "nothing is running and nothing can be claimed, but the execution is not over"
                    )
                try:
                    item = results.get(timeout=0.5)  # wake up now and then, so Ctrl-C works everywhere
                except queue.Empty:
                    coordinator.tick()
                    continue
                if isinstance(item, _SlotFree):
                    free.append(item.slot)
                    busy -= 1
                    continue
                task, result = item
                if on_result is not None:
                    on_result(task, result)
                coordinator.complete(result)
                coordinator.tick()
                for key in [k for k in stops if k not in coordinator.running]:
                    stops.pop(key).set()  # finished, or a copy that lost the race
        except BaseException:
            cancel.set()  # stop the commands; their activations stay RUNNING until the next run
            for stop in list(stops.values()):
                stop.set()
            raise
    return coordinator.summary()


def _run_batch(
    batch: list[ActivationTask],
    slot: int,
    results: queue.Queue[tuple[ActivationTask, ActivationResult] | _SlotFree],
    cancel: threading.Event,
    stops: dict[tuple[int, int], threading.Event],
) -> None:
    try:
        for task in batch:
            if cancel.is_set():
                return
            stop = stops.get((task.taskid, task.attempt))
            if stop is None or stop.is_set():
                continue
            try:
                result = run_activation(task, stop)
            except Exception:  # a bug in the runner must not hang the execution
                result = ActivationResult(
                    task.taskid,
                    task.attempt,
                    succeeded=False,
                    start=now(),
                    end=now(),
                    error=f"runner error: {traceback.format_exc(limit=3)}",
                )
            if cancel.is_set():
                return
            if stop.is_set():
                continue  # another attempt finished first
            results.put((task, result))
    finally:
        results.put(_SlotFree(slot))
