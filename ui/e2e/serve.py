"""Start ``scicumulus ui`` on a copy of the demo workflow with two executions recorded.

Run by Playwright (see playwright.config.ts): ``uv run python e2e/serve.py --port 8766``.
Execution ``demo-a`` finishes; ``demo-b`` runs with a ``fail3`` file, so input line 3 fails
on both of its attempts (max_failure 2) and its tuple is missing downstream.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEMO = Path(__file__).parent / "demo"


def scicumulus(*args: str, expect: int) -> None:
    done = subprocess.run([sys.executable, "-m", "scicumulus", *args], check=False)
    if done.returncode != expect:
        sys.exit(f"scicumulus {' '.join(args)} exited with {done.returncode}, expected {expect}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="8766")
    port = parser.parse_args().port
    root = Path(tempfile.mkdtemp(prefix="scicumulus-e2e-"))
    folder = root / "demo"
    shutil.copytree(DEMO, folder)
    spec = str(folder / "SciCumulus.xml")
    scicumulus("run", "-q", spec, "--exec-tag", "demo-a", expect=0)
    (folder / "fail3").touch()
    scicumulus("run", "-q", spec, "--exec-tag", "demo-b", "--cores", "2", expect=3)
    (folder / "fail3").unlink()
    command = [sys.executable, "-m", "scicumulus", "ui", str(root), "--port", port, "--no-open"]
    os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
