"""The guard stops a process's commands when that process is killed outright."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_for(condition: object, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():  # type: ignore[operator]
            return True
        time.sleep(0.05)
    return False


def start_parent(tmp_path: Path, release: bool) -> tuple[subprocess.Popen[bytes], Path]:
    """A process that starts a long command in its own group, as the runner does."""
    pidfile = tmp_path / "pid"
    command = f"echo $$ > {pidfile}.tmp; mv {pidfile}.tmp {pidfile}; sleep 60"
    script = textwrap.dedent(f"""
        import subprocess, time
        from scicumulus.runner.guard import guard
        p = subprocess.Popen(["/bin/bash", "-c", {command!r}], start_new_session=True)
        guard.watch(p.pid)
        if {release}:
            guard.release(p.pid)
        time.sleep(60)
    """)
    return subprocess.Popen([sys.executable, "-c", script]), pidfile


def test_commands_die_with_their_process(tmp_path: Path) -> None:
    parent, pidfile = start_parent(tmp_path, release=False)
    assert wait_for(pidfile.exists), "the command did not start"
    command = int(pidfile.read_text())
    assert alive(command)
    parent.send_signal(signal.SIGKILL)
    parent.wait()
    assert wait_for(lambda: not alive(command)), "the command outlived its parent"


def test_released_commands_are_left_alone(tmp_path: Path) -> None:
    parent, pidfile = start_parent(tmp_path, release=True)
    assert wait_for(pidfile.exists), "the command did not start"
    command = int(pidfile.read_text())
    parent.send_signal(signal.SIGKILL)
    parent.wait()
    time.sleep(0.5)
    try:
        assert alive(command)
    finally:
        os.killpg(command, signal.SIGKILL)
