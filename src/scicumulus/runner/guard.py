"""Stop the commands of a process that dies without stopping them itself (SIGKILL, a crash).

Commands run in their own process groups, so a worker or ``scicumulus run`` can stop them, and
they do not get the signals of the terminal. When that process is killed outright, nothing
stops them: they keep running and writing into workspaces that a retry is using. A small guard
process reads the process groups of running commands from a pipe; when the pipe closes because
its parent died, it kills the groups still listed.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading

GUARD = """
import os, signal, sys
for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(s, signal.SIG_IGN)
groups = set()
for line in sys.stdin:
    line = line.strip()
    if line[:1] == "+":
        groups.add(int(line[1:]))
    elif line[:1] == "-":
        groups.discard(int(line[1:]))
for group in groups:
    try:
        os.killpg(group, signal.SIGKILL)
    except OSError:
        pass
"""


class ProcessGuard:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.pid = 0  # the process the guard belongs to (a fork needs its own guard)

    def _start(self) -> subprocess.Popen[str] | None:
        if self.process is not None and self.pid == os.getpid() and self.process.poll() is None:
            return self.process
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-c", GUARD],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                start_new_session=True,  # not stopped by Ctrl-C in the terminal of its parent
            )
        except OSError:
            self.process = None  # commands still run; they are just not stopped if this process dies
        self.pid = os.getpid()
        return self.process

    def _send(self, line: str) -> None:
        with self.lock:
            process = self._start()
            if process is None or process.stdin is None:
                return
            with contextlib.suppress(OSError, ValueError):
                process.stdin.write(line + "\n")
                process.stdin.flush()

    def watch(self, group: int) -> None:
        """Kill process group ``group`` if this process dies before :meth:`release`."""
        self._send(f"+{group}")

    def release(self, group: int) -> None:
        self._send(f"-{group}")


guard = ProcessGuard()
