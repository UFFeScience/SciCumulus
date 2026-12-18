"""Executions started from the interface.

The interface never writes provenance itself: it starts the same command a person would type
(``scicumulus run``, ``scicumulus coordinator`` or ``scicumulus cloud run``) and stops it the way
Ctrl+C would, with SIGTERM, which the command turns into an interruption that can be resumed.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from scicumulus.model import WorkflowSpec
from scicumulus.web import schemas as s
from scicumulus.web.workspace import WorkflowEntry

LOG_LINES = 400


class RunRefused(RuntimeError):
    pass


@dataclass(slots=True)
class Run:
    id: int
    workflow: str
    schema: str
    exec_tag: str
    mode: str
    command: list[str]
    started: datetime
    process: subprocess.Popen[bytes]
    log: deque[str] = field(default_factory=lambda: deque(maxlen=LOG_LINES))
    ended: datetime | None = None
    exit_status: int | None = None

    @property
    def alive(self) -> bool:
        return self.exit_status is None

    def out(self) -> s.RunOut:
        return s.RunOut(
            id=self.id,
            workflow=self.workflow,
            exec_tag=self.exec_tag,
            mode=self.mode,
            command=self.command,
            started=self.started,
            ended=self.ended,
            exit_status=self.exit_status,
            log="\n".join(self.log),
        )


class Runs:
    def __init__(self, db: str | None = None) -> None:
        self.db = db
        self._runs: dict[int, Run] = {}
        self._lock = threading.Lock()
        self._next = 1

    def command(self, entry: WorkflowEntry, spec: WorkflowSpec, request: s.RunIn) -> tuple[str, list[str]]:
        exec_tag = request.exec_tag or spec.execution.exec_tag
        base = [sys.executable, "-m", "scicumulus"]
        if request.mode == "local":
            command = [*base, "run", str(entry.source)]
            if request.cores:
                command += ["--cores", str(request.cores)]
        elif request.mode == "cluster":
            command = [*base, "coordinator", str(entry.source)]
            if request.listen:
                command += ["--listen", request.listen]
        else:
            if not request.provider:
                raise RunRefused("cloud mode needs a provider")
            command = [*base, "cloud", "run", str(entry.source), "--provider", request.provider]
            if request.workers:
                command += ["--workers", str(request.workers)]
            if request.cores:
                command += ["--slots", str(request.cores)]
            if request.listen:
                command += ["--listen", request.listen]
            for name, value in request.options.items():
                command += ["-o", f"{name}={value}"]
            if request.accept_cost:
                command.append("--yes")
        command += ["--exec-tag", exec_tag]
        if request.restart:
            command.append("--restart")
        if self.db:
            command += ["--db", self.db]
        return exec_tag, command

    def start(self, entry: WorkflowEntry, spec: WorkflowSpec, request: s.RunIn) -> Run:
        exec_tag, command = self.command(entry, spec, request)
        with self._lock:
            if self.live(spec.schema, exec_tag) is not None:
                raise RunRefused(f"execution {exec_tag} is already running from this interface")
            env = {**os.environ, "PYTHONUNBUFFERED": "1"}
            process = subprocess.Popen(
                command,
                cwd=entry.folder,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
            run = Run(
                id=self._next,
                workflow=entry.id,
                schema=spec.schema,
                exec_tag=exec_tag,
                mode=request.mode,
                command=[_shown(c) for c in command[2:]],
                started=datetime.now(UTC),
                process=process,
            )
            self._runs[run.id] = run
            self._next += 1
        threading.Thread(target=self._follow, args=(run,), name=f"run-{run.id}", daemon=True).start()
        return run

    def _follow(self, run: Run) -> None:
        assert run.process.stdout is not None
        for line in run.process.stdout:
            run.log.append(line.decode("utf-8", "replace").rstrip("\n"))
        status = run.process.wait()
        run.ended = datetime.now(UTC)
        run.exit_status = status

    def get(self, run_id: int) -> Run:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            raise LookupError(f"no run {run_id}")
        return run

    def all(self) -> list[Run]:
        with self._lock:
            return sorted(self._runs.values(), key=lambda r: r.id, reverse=True)

    def live(self, schema: str, exec_tag: str) -> Run | None:
        return next(
            (r for r in self._runs.values() if r.alive and r.schema == schema and r.exec_tag == exec_tag),
            None,
        )

    def stop(self, run_id: int) -> Run:
        run = self.get(run_id)
        if run.alive:
            run.process.send_signal(signal.SIGTERM)
        return run

    def close(self, timeout: float = 10.0) -> None:
        """Interrupt every run still going (each can be resumed with the same tag)."""
        live = [r for r in self.all() if r.alive]
        for run in live:
            run.process.send_signal(signal.SIGTERM)
        for run in live:
            try:
                run.process.wait(timeout)
            except subprocess.TimeoutExpired:
                run.process.kill()


def _shown(argument: str) -> str:
    """Command arguments as shown in the interface (a database URL without its password)."""
    if "://" in argument and "@" in argument:
        scheme, rest = argument.split("://", 1)
        credentials, host = rest.rsplit("@", 1)
        user = credentials.split(":", 1)[0]
        return f"{scheme}://{user}@{host}"
    return argument
