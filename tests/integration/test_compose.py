"""Cluster mode in containers: docker-compose.yml with PostgreSQL, a coordinator and two workers.

Each container is a host of its own on the Compose network, so this is the multi-node test.
It builds the image (cached after the first time) and is skipped when Docker is not running.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.integration.test_examples import copy_example

ROOT = Path(__file__).resolve().parents[2]

pytestmark = [pytest.mark.docker, pytest.mark.slow, pytest.mark.timeout(900)]


class Compose:
    def __init__(self, work: Path) -> None:
        self.project = f"scicumulus-test-{uuid.uuid4().hex[:8]}"
        self.env = {
            **os.environ,
            "SCICUMULUS_WORKDIR": str(work),
            "SCICUMULUS_UID": str(os.getuid()),
            "SCICUMULUS_GID": str(os.getgid()),
            "SCICUMULUS_SLOTS": "1",
        }
        for name in ("SCICUMULUS_WORKFLOW", "SCICUMULUS_EXEC_TAG", "SCICUMULUS_TOKEN", "SCICUMULUS_WORKERS"):
            self.env.pop(name, None)

    def __call__(self, *args: str, timeout: float = 300, **env: str) -> subprocess.CompletedProcess[str]:
        command = ["docker", "compose", "-p", self.project, "-f", str(ROOT / "docker-compose.yml"), *args]
        return subprocess.run(
            command, env={**self.env, **env}, capture_output=True, text=True, timeout=timeout, check=False
        )

    def query(self, sql: str) -> list[list[str]]:
        result = self("run", "--rm", "-q", "coordinator", "query", "/work/example_1/SciCumulus.xml", sql)
        assert result.returncode == 0, result.stderr
        return [line.split(";") for line in result.stdout.splitlines()[1:]]


@pytest.fixture
def compose(tmp_path: Path) -> Iterator[Any]:
    if subprocess.run(["docker", "info"], capture_output=True, check=False).returncode != 0:
        pytest.skip("Docker is not running")
    xml = copy_example("example_1", tmp_path / "work")
    # Example 1 takes well under a second, so one worker could run all of it before the other
    # reaches the coordinator: a worker started before the coordinator listens retries up to 5 s
    # apart. With one slot per worker and activations of at least 3 s, the first worker cannot
    # reach act1's third activation before 6 s, so the second one always takes part.
    text = xml.read_text()
    assert text.count('activation="java') == 2
    xml.write_text(text.replace('activation="java', 'activation="sleep 3; java'))
    project = Compose(tmp_path / "work")
    built = project("build", "-q", timeout=900)
    assert built.returncode == 0, built.stderr
    yield project
    project("down", "-v", "--remove-orphans", timeout=120)


def test_compose_runs_example_1_on_two_worker_containers(compose: Any) -> None:
    run = compose("up", "--exit-code-from", "coordinator")
    assert run.returncode == 0, run.stdout + run.stderr
    assert (
        "act2      MAP       FINISHED  3            3         0       3 tuple(s) in OMod1Act2" in run.stdout
    )
    # every container ended well: the persistent workers stopped while they waited for work
    states = compose("ps", "-a", "--format", "{{.Service}} {{.ExitCode}}").stdout.split("\n")
    assert sorted(s for s in states if s) == ["coordinator 0", "postgres 0", "worker 0", "worker 0"]
    assert sorted(compose.query("SELECT id, t2 FROM omod1act2")) == [["0", "34"], ["1", "23"], ["2", "90"]]
    hosts = compose.query("SELECT DISTINCT m.hostname FROM public.emachine m")
    workers = compose.query("SELECT worker, count(*) FROM public.eactivation_attempt GROUP BY worker")
    assert len(hosts) == 2 and len(workers) == 2  # two worker containers took part
    assert sum(int(n) for _, n in workers) == 6
    # running it again resumes the finished execution; another tag starts a new one
    again = compose("up", "--exit-code-from", "coordinator", SCICUMULUS_EXEC_TAG="second")
    assert again.returncode == 0, again.stdout + again.stderr
    assert compose.query("SELECT tagexec FROM public.eworkflow ORDER BY ewkfid") == [
        ["example_1"],
        ["second"],
    ]
