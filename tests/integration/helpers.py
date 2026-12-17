"""Running the CLI as separate processes: a coordinator, workers, a local run."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any

from scicumulus.provenance import default_store_dir, open_store
from scicumulus.spec import read_spec

LISTENING = re.compile(r"listening on 127\.0\.0\.1:(\d+)")


class Process:
    """A CLI process whose stderr is collected by a thread (so that it never blocks on a pipe)."""

    def __init__(self, *args: str, cwd: Path, env: dict[str, str] | None = None) -> None:
        env = {**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})}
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


def start_coordinator(
    source: Path, processes: list[Process], lease: float = 10, port: int = 0, db: str | None = None
) -> str:
    """Start a coordinator; returns its port."""
    options = ["--listen", f"127.0.0.1:{port}", "--lease", str(lease), *(["--db", db] if db else [])]
    coordinator = Process("coordinator", str(source), *options, cwd=source.parent)
    processes.append(coordinator)
    return coordinator.wait_for(LISTENING).group(1)


def run_cluster(
    source: Path, processes: list[Process], slots: tuple[int, ...] = (2, 2), lease: float = 10
) -> Process:
    """Start a coordinator and one worker per entry of ``slots``; returns the coordinator."""
    port = start_coordinator(source, processes, lease)
    coordinator = processes[-1]
    for i, n in enumerate(slots, 1):
        add_worker(source, processes, port, f"node{i}", n)
    return coordinator


def add_worker(source: Path, processes: list[Process], port: str, name: str, slots: int) -> Process:
    worker = Process("worker", f"127.0.0.1:{port}", "--slots", str(slots), "--name", name, cwd=source.parent)
    processes.append(worker)
    return worker


def query(source: Path, sql: str, db: str | None = None) -> list[tuple[Any, ...]]:
    spec = read_spec(source)
    store = open_store(db or default_store_dir(spec))
    try:
        return store.db.read_query(spec.schema, sql)[1]
    finally:
        store.close()
