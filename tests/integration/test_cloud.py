"""Cloud mode with real processes: the static provider (SSH replaced by a local shell) and the
docker provider (worker containers; skipped when Docker is not running)."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.integration.helpers import Process, query
from tests.integration.test_examples import copy_example
from tests.unit.test_scheduler import chain

ROOT = Path(__file__).resolve().parents[2]
COMMAND = f"{sys.executable} -m scicumulus"
PER_EXECUTION = """
    SELECT DISTINCT w.tagexec, a.worker
    FROM public.eactivation_attempt a
    JOIN public.eactivation e ON a.taskid = e.taskid
    JOIN public.eactivity t ON e.actid = t.actid
    JOIN public.eworkflow w ON t.wkfid = w.ewkfid
    ORDER BY w.tagexec, a.worker
"""


def worker_pids(cluster: str) -> list[int]:
    ps = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    marker = f"--name scicumulus-{cluster}-"
    return [int(line.split()[0]) for line in ps.splitlines() if " worker " in line and marker in line]


@pytest.fixture
def ssh(tmp_path: Path) -> Iterator[str]:
    """An 'ssh' that runs the remote command here: 'fake-ssh HOST sh -s' runs 'sh -s'."""
    fake = tmp_path / "fake-ssh"
    fake.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    fake.chmod(0o755)
    yield str(fake)
    for pid in worker_pids("wf"):  # whatever a failed test left running
        os.kill(pid, signal.SIGKILL)


def static(ssh: str, hosts: str = "node-a,node-b") -> list[str]:
    return ["--provider", "static", "-o", f"hosts={hosts}", "-o", f"ssh={ssh}", "-o", f"command={COMMAND}"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_cloud_run_on_static_machines(tmp_path: Path, ssh: str) -> None:
    spec = chain(tmp_path / "wf")
    source = str(spec.source)
    run = Process(
        "cloud",
        "run",
        source,
        *static(ssh),
        "--listen",
        "127.0.0.1:0",
        "--advertise",
        "127.0.0.1",
        cwd=tmp_path,
    )
    assert run.finish() == 0, run.stderr
    assert "cluster wf: started 2 static machine(s) for 127.0.0.1:" in run.stderr
    assert "cluster wf: 2 machine(s) stopped" in run.stderr
    by_worker = query(spec.source, "SELECT worker, count(*) FROM public.eactivation_attempt GROUP BY worker")
    assert sorted(w for w, _ in by_worker) == ["scicumulus-wf-0", "scicumulus-wf-1"]
    assert sum(n for _, n in by_worker) == 6
    assert worker_pids("wf") == []  # stopped
    logs = sorted(p.name for p in (spec.expdir / ".workers").iterdir())
    assert logs == ["scicumulus-wf-0.log", "scicumulus-wf-1.log"]
    assert (
        "persistent: serving the coordinator at 127.0.0.1:"
        in (spec.expdir / ".workers" / logs[0]).read_text()
    )


def test_a_standing_cluster_serves_one_coordinator_after_another(tmp_path: Path, ssh: str) -> None:
    spec = chain(tmp_path / "wf")
    source = str(spec.source)
    port = free_port()

    def cloud(*args: str) -> Process:
        command = Process("cloud", *args, cwd=tmp_path)
        assert command.finish() == 0, command.stderr
        return command

    up = cloud("up", source, *static(ssh), "--advertise", f"127.0.0.1:{port}", "--token", "lab-secret")
    assert f"cluster wf: workers wait for a coordinator at 127.0.0.1:{port}" in up.stderr
    standing = sorted(worker_pids("wf"))
    assert len(standing) == 2
    assert cloud("status", source, *static(ssh)).stdout.count("scicumulus-wf-") == 2
    env = {"SCICUMULUS_TOKEN": "lab-secret"}
    for tag in ("first", "second"):
        coordinator = Process(
            "coordinator", source, "--listen", f"127.0.0.1:{port}", "--exec-tag", tag, cwd=tmp_path, env=env
        )
        assert coordinator.finish() == 0, coordinator.stderr
        assert re.search(r"worker scicumulus-wf-[01] joined", coordinator.stderr)
    # the same two workers served both executions and still wait for work. Whether both join an
    # execution depends on timing: a waiting worker retries every few seconds, and these
    # executions are short enough for one worker to finish alone.
    assert sorted(worker_pids("wf")) == standing
    workers = query(spec.source, PER_EXECUTION)
    assert sorted({tag for tag, _ in workers}) == ["first", "second"]  # each served by 1 or 2 workers
    assert all(name in {"scicumulus-wf-0", "scicumulus-wf-1"} for _, name in workers)
    assert "cluster wf: 2 machine(s) stopped" in cloud("down", source, *static(ssh)).stderr
    assert worker_pids("wf") == []
    assert "cluster wf has no machines" in cloud("status", source, *static(ssh)).stderr


def test_static_needs_enough_hosts(tmp_path: Path, ssh: str) -> None:
    source = str(chain(tmp_path / "wf").source)
    run = Process("cloud", "up", source, *static(ssh, hosts="only-one"), "--workers", "2", cwd=tmp_path)
    assert run.finish() == 1
    assert "Error: 2 machines asked for, but only 1 host(s) are listed" in run.stderr


# -- docker -------------------------------------------------------------------------------------------
@pytest.fixture
def image() -> str:
    if subprocess.run(["docker", "info"], capture_output=True, check=False).returncode != 0:
        pytest.skip("Docker is not running")
    built = subprocess.run(
        ["docker", "build", "-q", "-t", "scicumulus:latest", str(ROOT)],
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert built.returncode == 0, built.stderr
    return "scicumulus:latest"


def containers(cluster: str) -> list[str]:
    listed = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"label=scicumulus.cluster={cluster}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return listed.stdout.split()


@pytest.mark.docker
@pytest.mark.timeout(900)
def test_cloud_run_on_docker_containers(tmp_path: Path, image: str) -> None:
    source = copy_example("example_1", tmp_path)
    run = Process(
        "cloud", "run", str(source), "--provider", "docker", "-o", f"image={image}", "--listen", "0.0.0.0:0",
        cwd=tmp_path,
    )  # fmt: skip
    try:
        assert run.finish(timeout=300) == 0, run.stderr
    finally:
        subprocess.run(["docker", "rm", "-f", *containers("example_1")], capture_output=True, check=False)
    assert "cluster example_1: started 2 docker machine(s) for host.docker.internal:" in run.stderr
    assert sorted(query(source, "SELECT id, t2 FROM omod1act2")) == [(0, 34), (1, 23), (2, 90)]
    workers = query(source, "SELECT DISTINCT worker FROM public.eactivation_attempt ORDER BY worker")
    assert workers == [("scicumulus-example_1-0",), ("scicumulus-example_1-1",)]
    assert containers("example_1") == []  # stopped and removed
    missing = Process(
        "cloud", "run", str(source), "--provider", "docker", "-o", "image=scicumulus:none", cwd=tmp_path
    )
    assert missing.finish() == 1
    assert "image scicumulus:none not found: build it with 'docker compose build'" in missing.stderr
    assert containers("example_1") == []
