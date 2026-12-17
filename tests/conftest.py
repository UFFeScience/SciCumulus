import os

os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "false")  # before anything imports grpc

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
EXAMPLE_NAMES = ["example_1", "example_2", "example_3", "example_4", "example_5", "workflow_1"]


def find_java() -> Path | None:
    """A working java (macOS has a /usr/bin/java stub that only says no runtime is installed)."""
    candidates = []
    if os.environ.get("JAVA_HOME"):
        candidates.append(Path(os.environ["JAVA_HOME"]) / "bin" / "java")
    candidates.append(Path("/opt/homebrew/opt/openjdk/bin/java"))
    if found := shutil.which("java"):
        candidates.append(Path(found))
    for java in candidates:
        try:
            if subprocess.run([java, "-version"], capture_output=True, timeout=30).returncode == 0:
                return java
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


JAVA = find_java()


@pytest.fixture
def java_on_path(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Put a working java first on PATH for activations that run ``java -jar``."""
    if JAVA is None:
        pytest.skip("no Java runtime: the examples' programs are jar files")
    monkeypatch.setenv("PATH", f"{JAVA.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    yield JAVA


@pytest.fixture
def examples() -> Path:
    return EXAMPLES
