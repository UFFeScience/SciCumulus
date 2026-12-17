"""Redundancy: copies of slow activations, and attempts that run side by side."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from scicumulus.engine import coordinator as coordinator_module
from scicumulus.engine.coordinator import Coordinator, Event
from scicumulus.engine.local import run_local
from scicumulus.engine.records import LOST
from scicumulus.model import WorkflowSpec
from scicumulus.provenance import ProvenanceStore, open_store
from scicumulus.runner import ActivationResult
from tests.unit.test_scheduler import DOUBLE, act, rows, workflow

FIELDS = [("ID", "io"), ("T2", "io")]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ProvenanceStore]:
    s = open_store(tmp_path / "db")
    yield s
    s.close()


def spec_with(folder: Path, command: str, execution: str, n: int = 4) -> WorkflowSpec:
    return workflow(
        folder,
        act("act1", "MAP", command, inp="IAct1", out="OAct1", fields=FIELDS),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(1, n + 1)),
        execution=execution,
    )


def result(taskid: int, attempt: int, seconds: float = 1.0, ok: bool = True, value: int = 0) -> Any:
    end = datetime.now(UTC)
    return ActivationResult(
        taskid,
        attempt,
        succeeded=ok,
        start=end - timedelta(seconds=seconds),
        end=end,
        exit_status=0 if ok else 1,
        tuples=[[str(value), str(value)]] if ok else [],
        error=None if ok else "boom",
    )


def later(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """Move the coordinator's clock forward."""
    moment = datetime.now(UTC) + timedelta(seconds=seconds)
    monkeypatch.setattr(coordinator_module, "now", lambda: moment)


def attempts(store: ProvenanceStore, spec: WorkflowSpec, taskid: int) -> list[tuple[int, str]]:
    sql = f"SELECT attempt, outcome FROM public.eactivation_attempt WHERE taskid = {taskid} ORDER BY attempt"
    return rows(store, spec, sql)


def activation(store: ProvenanceStore, spec: WorkflowSpec, taskid: int) -> tuple[str, int]:
    sql = f"SELECT status, failure_tries FROM public.eactivation WHERE taskid = {taskid}"
    return rows(store, spec, sql)[0]


def started(spec: WorkflowSpec, store: ProvenanceStore, max_failure: int = 3) -> Coordinator:
    """Three activations finished in about a second; the fourth is running."""
    c = Coordinator(spec, store, capacity=4)
    c.open()
    tasks = [c.claim(f"w{i}", 0)[0] for i in range(4)]
    for task, seconds in zip(tasks[:3], (0.9, 1.0, 1.1), strict=False):
        assert c.complete(result(task.taskid, 1, seconds, value=task.taskid))
    return c


def test_a_slow_activation_gets_a_copy_and_the_first_to_finish_wins(
    tmp_path: Path, store: ProvenanceStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = spec_with(tmp_path / "wf", DOUBLE, 'execmodel="DYN_FAF" max_failure="3" redundancy="true"')
    c = started(spec, store)
    assert c.copy_slow_activations() == []  # 4 has run for less than 1.23 s (mean + 2.33 stddev)
    later(monkeypatch, 5)
    assert c.copy_slow_activations() == [4]
    assert activation(store, spec, 4) == ("READY", 1)  # the copy counts as a failure, as in the original
    (copy,) = c.claim("w9", 0)
    assert (copy.taskid, copy.attempt) == (4, 2)
    assert (c.owner(4, 1), c.owner(4, 2)) == ("w3", "w9")
    later(monkeypatch, 0)
    assert c.copy_slow_activations() == []  # the copy has just started
    assert c.complete(result(4, 2, value=4))
    assert attempts(store, spec, 4) == [(1, "duplicate"), (2, "succeeded")]
    assert c.owner(4, 1) is None  # so a heartbeat tells w3 to stop it
    assert not c.complete(result(4, 1, value=4))  # and its result, if it comes, is not taken
    assert activation(store, spec, 4) == ("FINISHED", 1)
    assert c.done
    assert rows(store, spec, "SELECT count(*) FROM oact1") == [(4,)]


def test_no_copy_without_attempts_left_or_without_redundancy(
    tmp_path: Path, store: ProvenanceStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = spec_with(tmp_path / "a", DOUBLE, 'execmodel="DYN_FAF" max_failure="1" redundancy="true"')
    c = started(spec, store)
    later(monkeypatch, 60)
    assert c.copy_slow_activations() == []  # the original gave it up while it ran; here it goes on
    assert activation(store, spec, 4) == ("RUNNING", 0)
    spec = spec_with(tmp_path / "b", DOUBLE, 'execmodel="DYN_FAF" max_failure="3"', n=4)
    c = Coordinator(spec, store, redundancy_interval=0)
    c.open()
    assert not c.tick()  # redundancy is off


def test_a_failed_copy_leaves_the_other_attempt_running(
    tmp_path: Path, store: ProvenanceStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = spec_with(tmp_path / "wf", DOUBLE, 'execmodel="DYN_FAF" max_failure="3" redundancy="true"')
    c = started(spec, store)
    later(monkeypatch, 5)
    assert c.copy_slow_activations() == [4]
    c.claim("w9", 0)
    assert c.complete(result(4, 2, ok=False))
    assert activation(store, spec, 4) == ("RUNNING", 2)  # attempt 1 still runs
    assert c.complete(result(4, 1, ok=False))
    assert activation(store, spec, 4) == ("FINISHED_WITH_ERROR", 3)
    assert attempts(store, spec, 4) == [(1, "failed"), (2, "failed")]


def test_a_lost_worker_leaves_the_copy_running(
    tmp_path: Path, store: ProvenanceStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = spec_with(tmp_path / "wf", DOUBLE, 'execmodel="DYN_FAF" max_failure="3" redundancy="true"')
    c = started(spec, store)
    later(monkeypatch, 5)
    c.copy_slow_activations()
    c.claim("w9", 0)
    assert c.release("w3", LOST, "no word") == [4]
    assert activation(store, spec, 4) == ("RUNNING", 1)
    assert c.complete(result(4, 2, value=4))
    assert attempts(store, spec, 4) == [(1, "lost"), (2, "succeeded")]


def test_redundancy_in_local_mode(tmp_path: Path, store: ProvenanceStore) -> None:
    """Activation 4's first attempt hangs; its copy runs at once and the first attempt is stopped."""
    command = "if [ %=ID% = 4 ] && [ ! -e hung ]; then touch hung; sleep 60; fi; sleep 0.2; " + DOUBLE
    spec = spec_with(tmp_path / "wf", command, 'execmodel="DYN_FAF" max_failure="2" redundancy="true"')
    events: list[Event] = []
    begin = time.monotonic()
    summary = run_local(spec, store, cores=2, on_event=events.append, redundancy_interval=0.2)
    assert time.monotonic() - begin < 20, "the hung attempt was waited for"
    assert summary.finished and summary.failed_activations == 0
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact1")) == [(float(i), 2.0 * i) for i in range(1, 5)]
    assert attempts(store, spec, 4) == [(1, "duplicate"), (2, "succeeded")]
    assert any("activation 4 has run for" in e.message and "a copy will run" in e.message for e in events)
