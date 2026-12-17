"""Cluster mode with real processes: one coordinator and two workers, started from the CLI.

The workers run on this machine but only reach the coordinator over gRPC, as they would from
other machines; the workflow folder plays the part of the shared storage.
"""

from __future__ import annotations

import re
import signal
import time
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from tests.integration.helpers import LISTENING, Process, add_worker, query, run_cluster, start_coordinator
from tests.integration.test_examples import copy_example
from tests.unit.test_scheduler import DOUBLE, act, workflow

pytestmark = pytest.mark.slow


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


@pytest.mark.postgres
def test_cluster_mode_with_postgresql(tmp_path: Path, processes: list[Process], postgres_url: str) -> None:
    """The provenance of a cluster run in PostgreSQL, read back with 'scicumulus query --db'."""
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
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(8)),
    )
    source = spec.source
    assert source is not None
    port = start_coordinator(source, processes, db=postgres_url)
    coordinator = processes[-1]
    add_worker(source, processes, port, "node1", 2)
    add_worker(source, processes, port, "node2", 2)
    assert coordinator.finish() == 0, coordinator.stderr
    assert "postgresql+psycopg://test:***@" in coordinator.stderr  # the password is not shown
    workers = dict(
        query(source, "SELECT worker, count(*) FROM public.eactivation_attempt GROUP BY 1", postgres_url)
    )
    assert set(workers) == {"node1", "node2"} and sum(workers.values()) == 8
    assert not (source.parent / "exp" / ".scicumulus").exists()  # nothing went to SQLite
    # the database from SCICUMULUS_DB, the password from PGPASSWORD (out of the URL and of ps)
    url = make_url(postgres_url)
    without_password = f"postgresql://{url.username}@{url.host}:{url.port}/{url.database}"
    env = {"SCICUMULUS_DB": without_password, "PGPASSWORD": str(url.password)}
    read = Process("query", str(source), "SELECT id, t2 FROM oact1 ORDER BY id", cwd=source.parent, env=env)
    assert read.finish(60) == 0, read.stderr
    assert read.stdout.splitlines() == ["id;t2", *(f"{i};{2 * i}" for i in range(8))]
    # a wrong password is one clear line, not a traceback
    env["PGPASSWORD"] = "wrong"
    denied = Process("query", str(source), "SELECT 1", cwd=source.parent, env=env)
    assert denied.finish(60) == 1
    assert denied.stderr.splitlines()[-1].startswith(
        f"Error: cannot open the provenance database postgresql+psycopg://{url.username}@{url.host}:"
    ), denied.stderr
    assert 'password authentication failed for user "test"' in denied.stderr
    assert "Traceback" not in denied.stderr
