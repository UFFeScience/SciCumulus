"""Cluster mode with real processes: one coordinator and two workers, started from the CLI.

The workers run on this machine but only reach the coordinator over gRPC, as they would from
other machines; the workflow folder plays the part of the shared storage.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import pytest

from scicumulus.provenance import default_store_dir, open_store
from scicumulus.spec import read_spec
from tests.integration.test_examples import copy_example
from tests.unit.test_scheduler import DOUBLE, act, workflow

pytestmark = pytest.mark.slow

LISTENING = re.compile(r"listening on 127\.0\.0\.1:(\d+)")


class Process:
    """A CLI process whose stderr is collected by a thread (so that it never blocks on a pipe)."""

    def __init__(self, *args: str, cwd: Path) -> None:
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        self.popen = subprocess.Popen(
            [sys.executable, "-m", "scicumulus", *args],
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.lines: list[str] = []
        self.stdout = ""
        self.changed = threading.Condition()
        assert self.popen.stderr is not None and self.popen.stdout is not None
        self.readers = [
            threading.Thread(target=self._read_err, args=(self.popen.stderr,), daemon=True),
            threading.Thread(target=self._read_out, args=(self.popen.stdout,), daemon=True),
        ]
        for reader in self.readers:
            reader.start()

    def _read_err(self, stream: IO[str]) -> None:
        for line in stream:
            with self.changed:
                self.lines.append(line.rstrip("\n"))
                self.changed.notify_all()

    def _read_out(self, stream: IO[str]) -> None:
        self.stdout = stream.read()

    def wait_for(self, pattern: re.Pattern[str], timeout: float = 30) -> re.Match[str]:
        deadline = time.monotonic() + timeout
        with self.changed:
            while True:
                for line in self.lines:
                    if match := pattern.search(line):
                        return match
                remaining = deadline - time.monotonic()
                assert remaining > 0 and self.popen.poll() is None, f"no {pattern.pattern!r} in {self.lines}"
                self.changed.wait(min(remaining, 0.5))

    def finish(self, timeout: float = 120) -> int:
        code = self.popen.wait(timeout)
        for reader in self.readers:
            reader.join(5)
        return code

    @property
    def stderr(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def processes() -> Iterator[list[Process]]:
    started: list[Process] = []
    yield started
    for p in started:
        if p.popen.poll() is None:
            p.popen.kill()
            p.popen.wait(10)


def run_cluster(source: Path, processes: list[Process], slots: tuple[int, ...] = (2, 2)) -> Process:
    """Start a coordinator and one worker per entry of ``slots``; returns the coordinator."""
    coordinator = Process(
        "coordinator", str(source), "--listen", "127.0.0.1:0", "--lease", "10", cwd=source.parent
    )
    processes.append(coordinator)
    port = coordinator.wait_for(LISTENING).group(1)
    for i, n in enumerate(slots, 1):
        add_worker(source, processes, port, f"node{i}", n)
    return coordinator


def add_worker(source: Path, processes: list[Process], port: str, name: str, slots: int) -> Process:
    worker = Process("worker", f"127.0.0.1:{port}", "--slots", str(slots), "--name", name, cwd=source.parent)
    processes.append(worker)
    return worker


def query(source: Path, sql: str) -> list[tuple[Any, ...]]:
    spec = read_spec(source)
    store = open_store(default_store_dir(spec))
    try:
        return store.db.read_query(spec.schema, sql)[1]
    finally:
        store.close()


def test_one_coordinator_and_two_workers(tmp_path: Path, processes: list[Process]) -> None:
    spec = workflow(
        tmp_path / "wf",
        act(
            "act1",
            "MAP",
            "sleep 0.3; " + DOUBLE,
            inp="IAct1",
            out="OAct1",
            fields=[("ID", "io"), ("T2", "io")],
        ),
        act(
            "act2",
            "MAP",
            DOUBLE,
            inp="IAct2",
            out="OAct2",
            fields=[("ID", "io"), ("T2", "io")],
            dependency="act1",
        ),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(12)),
    )
    source = spec.source
    coordinator = run_cluster(source, processes)
    assert coordinator.finish() == 0, coordinator.stderr
    for worker in processes[1:]:
        assert worker.finish(30) == 0, worker.stderr
        assert "the execution is over" in worker.stderr
    assert "act2" in coordinator.stdout and "FINISHED" in coordinator.stdout

    assert sorted(query(source, "SELECT id, t2 FROM oact2")) == [(float(i), 4.0 * i) for i in range(12)]
    workers = dict(query(source, "SELECT worker, count(*) FROM public.eactivation_attempt GROUP BY worker"))
    assert set(workers) == {"node1", "node2"}, workers
    assert sum(workers.values()) == 24
    assert query(source, "SELECT DISTINCT outcome FROM public.eactivation_attempt") == [("succeeded",)]
    assert query(source, "SELECT count(*) FROM public.eactivation WHERE status <> 'FINISHED'") == [(0,)]


@pytest.mark.java
@pytest.mark.usefixtures("java_on_path")
def test_an_example_gives_the_same_relations_in_cluster_mode(
    tmp_path: Path, processes: list[Process]
) -> None:
    """Example 3 (FILTER, then MAP) on two workers gives the relations of local mode."""
    source = copy_example("example_3", tmp_path)
    coordinator = run_cluster(source, processes)
    assert coordinator.finish() == 0, coordinator.stderr
    for worker in processes[1:]:
        assert worker.finish(30) == 0, worker.stderr

    def relation(sql: str) -> set[tuple[int, ...]]:
        return {tuple(int(v) for v in row) for row in query(source, sql)}

    assert relation("SELECT id, t1, t2 FROM oex3act1") == {
        (0, 1000, 1001),
        (1, 2000, 2001),
        (3, 2000, 2002),
        (5, 1000, 1002),
    }
    assert relation("SELECT id, t2 FROM oex3act2") == {(0, 1001), (1, 2001), (3, 2002), (5, 1002)}


def test_a_stopped_worker_hands_its_activations_back(tmp_path: Path, processes: list[Process]) -> None:
    """SIGTERM (docker stop) makes a worker stop its commands and leave; another one finishes."""
    fast = tmp_path / "fast"  # once it exists, the command no longer sleeps
    command = f"test -e '{fast}' || sleep 60; " + DOUBLE
    spec = workflow(
        tmp_path / "wf",
        act("act1", "MAP", command, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        dataset="ID;T2\n1;1\n",
    )
    source = spec.source
    assert source is not None
    coordinator = run_cluster(source, processes, slots=(1,))
    worker = processes[1]
    port = coordinator.wait_for(LISTENING).group(1)
    worker.wait_for(re.compile("joined"))
    deadline = time.monotonic() + 30
    while query(source, "SELECT count(*) FROM public.eactivation_attempt") != [(1,)]:
        assert time.monotonic() < deadline, "the worker took no activation"
        time.sleep(0.2)
    started = time.monotonic()
    worker.popen.send_signal(signal.SIGTERM)
    assert worker.finish(30) == 130, worker.stderr
    assert time.monotonic() - started < 10, "the worker did not stop its command"
    assert query(source, "SELECT worker, outcome FROM public.eactivation_attempt") == [
        ("node1", "interrupted")
    ]
    assert coordinator.popen.poll() is None, coordinator.stderr  # the execution goes on

    fast.touch()
    add_worker(source, processes, port, "node2", 1)
    assert coordinator.finish(120) == 0, coordinator.stderr
    attempts = query(source, "SELECT worker, outcome FROM public.eactivation_attempt ORDER BY attempt")
    assert attempts == [("node1", "interrupted"), ("node2", "succeeded")]
