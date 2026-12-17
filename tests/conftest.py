import os

os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "false")  # before anything imports grpc

import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from scicumulus.provenance import ProvenanceStore, open_store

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


# -- provenance stores: SQLite, and PostgreSQL in Docker (testcontainers) -------------------------
POSTGRES_IMAGE = "postgres:17-alpine"
# how each database says that a table does not exist
NO_SUCH_TABLE = r'(no such table: {0}|relation "{0}" does not exist)'


@pytest.fixture(scope="session")
def postgres_server() -> Iterator[str]:
    """One PostgreSQL server for the test run; the tests that need it are skipped without Docker."""
    from testcontainers.community.postgres import PostgresContainer

    try:
        container = PostgresContainer(POSTGRES_IMAGE, driver=None)  # connects to Docker already
        container.start()
    except Exception as e:  # no Docker daemon, no image and no network, ...
        pytest.skip(f"PostgreSQL tests need Docker: {e}")
    try:
        yield container.get_connection_url()
    finally:
        container.stop()


@pytest.fixture
def postgres_url(postgres_server: str) -> Iterator[str]:
    """An empty database of its own on the test server."""
    import psycopg
    from sqlalchemy.engine import make_url

    name = f"t_{uuid.uuid4().hex[:16]}"
    admin = make_url(postgres_server)
    with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    try:
        yield admin.set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def store_target(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    """Where a test's provenance store lives: an SQLite folder or a PostgreSQL URL."""
    if request.param == "sqlite":
        return str(tmp_path / "db")
    return str(request.getfixturevalue("postgres_url"))


@pytest.fixture
def store(store_target: str) -> Iterator[ProvenanceStore]:
    s = open_store(store_target)
    yield s
    s.close()
