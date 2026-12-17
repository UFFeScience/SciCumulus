"""Faults with real processes: killed workers, a killed coordinator, failing activations.

Every test checks that the execution ends (none hangs), what the provenance says happened,
and, where a process is killed outright, that the commands it started do not outlive it.
"""

from __future__ import annotations

import os
import re
import signal
import socket
import time
from pathlib import Path

import pytest

from scicumulus.model import WorkflowSpec
from tests.integration.helpers import Process, add_worker, query, run_cluster, start_coordinator
from tests.unit.test_scheduler import DOUBLE, act, workflow

pytestmark = pytest.mark.slow

FIELDS = [("ID", "io"), ("T2", "io")]


def spec_of(
    folder: Path, command: str, n: int, execution: str = 'execmodel="DYN_FAF" max_failure="1"'
) -> Path:
    spec: WorkflowSpec = workflow(
        folder,
        act("act1", "MAP", command, inp="IAct1", out="OAct1", fields=FIELDS),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(1, n + 1)),
        execution=execution,
    )
    assert spec.source is not None
    return spec.source


def hanging(tmp_path: Path) -> tuple[str, Path]:
    """A command that writes its pid and hangs until ``fast`` exists; then it just runs."""
    fast = tmp_path / "fast"
    return f"test -e '{fast}' || {{ echo $$ > '{tmp_path}'/pid.%=ID%; sleep 60; }}; {DOUBLE}", fast


def pids(tmp_path: Path, n: int, timeout: float = 30) -> list[int]:
    deadline = time.monotonic() + timeout
    while len(found := sorted(tmp_path.glob("pid.*"))) < n:
        assert time.monotonic() < deadline, f"only {len(found)} of {n} commands started"
        time.sleep(0.1)
    time.sleep(0.2)  # let the last one finish writing
    return [int(p.read_text()) for p in found]


def dead(pid: int, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_a_killed_worker_does_not_hang_the_execution(tmp_path: Path, processes: list[Process]) -> None:
    command, fast = hanging(tmp_path)
    source = spec_of(tmp_path / "wf", command, 4)
    coordinator = run_cluster(source, processes, slots=(4,), lease=3)
    worker = processes[1]
    commands = pids(tmp_path, 4)
    worker.popen.send_signal(signal.SIGKILL)
    worker.finish(10)
    assert all(dead(pid) for pid in commands), "the killed worker's commands kept running"
    fast.touch()
    port = coordinator.wait_for(re.compile(r"listening on 127\.0\.0\.1:(\d+)")).group(1)
    add_worker(source, processes, port, "rescuer", 2)
    assert coordinator.finish(60) == 0, coordinator.stderr
    assert "worker node1 was lost" in coordinator.stderr
    attempts = query(source, "SELECT worker, outcome, count(*) FROM public.eactivation_attempt GROUP BY 1, 2")
    assert sorted(attempts) == [("node1", "lost", 4), ("rescuer", "succeeded", 4)]
    assert query(source, "SELECT max(failure_tries) FROM public.eactivation") == [(0,)]
    assert sorted(query(source, "SELECT id, t2 FROM oact1")) == [(float(i), 2.0 * i) for i in range(1, 5)]


def test_a_restarted_coordinator_resumes_and_workers_rejoin(tmp_path: Path, processes: list[Process]) -> None:
    source = spec_of(tmp_path / "wf", "sleep 0.5; " + DOUBLE, 12)
    port = free_port()
    start_coordinator(source, processes, lease=10, port=port)
    first = processes[0]
    add_worker(source, processes, str(port), "node1", 1)
    add_worker(source, processes, str(port), "node2", 1)
    deadline = time.monotonic() + 30
    while (
        query(source, "SELECT count(*) FROM public.eactivation_attempt WHERE outcome = 'succeeded'")[0][0] < 2
    ):
        assert time.monotonic() < deadline, first.stderr
        time.sleep(0.1)
    first.popen.send_signal(signal.SIGKILL)
    first.finish(10)
    time.sleep(1.0)  # the workers find it gone
    start_coordinator(source, processes, lease=10, port=port)
    second = processes[-1]
    assert second.finish(90) == 0, second.stderr
    assert "resuming execution" in second.stderr
    for worker in processes[1:3]:
        assert worker.finish(30) == 0, worker.stderr
        assert "joining again" in worker.stderr
    assert sorted(query(source, "SELECT id, t2 FROM oact1")) == [(float(i), 2.0 * i) for i in range(1, 13)]
    assert query(source, "SELECT count(*) FROM public.eactivation WHERE status <> 'FINISHED'") == [(0,)]


def test_failed_activations_are_retried_on_any_worker(tmp_path: Path, processes: list[Process]) -> None:
    """Each activation fails its first attempt; activation 3 fails every time (max_failure=2)."""
    command = "[ %=ID% = 3 ] && exit 1; [ -e tried ] || { touch tried; exit 1; }; " + DOUBLE
    source = spec_of(tmp_path / "wf", command, 6, 'execmodel="DYN_FAF" max_failure="2"')
    coordinator = run_cluster(source, processes, slots=(1, 1))
    assert coordinator.finish(60) == 3, coordinator.stderr  # some activations failed max_failure times
    for worker in processes[1:]:
        assert worker.finish(30) == 0, worker.stderr
    activations = query(
        source, "SELECT taskid, status, failure_tries FROM public.eactivation ORDER BY taskid"
    )
    assert activations == [
        (i, "FINISHED_WITH_ERROR", 2) if i == 3 else (i, "FINISHED", 1) for i in range(1, 7)
    ]
    outcomes = query(source, "SELECT outcome, count(*) FROM public.eactivation_attempt GROUP BY outcome")
    assert sorted(outcomes) == [("failed", 7), ("succeeded", 5)]
    assert sorted(query(source, "SELECT id FROM oact1")) == [(float(i),) for i in (1, 2, 4, 5, 6)]


def test_a_killed_local_run_resumes(tmp_path: Path, processes: list[Process]) -> None:
    command, fast = hanging(tmp_path)
    source = spec_of(tmp_path / "wf", command, 4)
    run = Process("run", str(source), "--cores", "2", cwd=source.parent)
    processes.append(run)
    commands = pids(tmp_path, 2)
    run.popen.send_signal(signal.SIGKILL)
    run.finish(10)
    assert all(dead(pid) for pid in commands), "the killed run's commands kept running"
    fast.touch()
    again = Process("run", str(source), "--cores", "2", cwd=source.parent)
    processes.append(again)
    assert again.finish(60) == 0, again.stderr
    assert "resuming execution" in again.stderr
    assert sorted(query(source, "SELECT id, t2 FROM oact1")) == [(float(i), 2.0 * i) for i in range(1, 5)]
    outcomes = query(source, "SELECT outcome, count(*) FROM public.eactivation_attempt GROUP BY outcome")
    assert sorted(outcomes) == [("interrupted", 2), ("succeeded", 4)]
