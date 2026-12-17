"""Connections to the provenance database: an SQLite folder (local mode) or PostgreSQL.

SQLite has no schemas, but attached databases behave like them: in a store folder,
``public.db`` is attached as ``public`` and each workflow's ``<tag>.db`` as ``"<tag>"``.
``public.eactivation`` and ``"workflow-1".omod1act1`` therefore mean the same on both
databases, and so does SQL that users write themselves (MR_QUERY, provenance queries).

The main database (``main.db``) is a file and the journal mode is the default rollback
journal, so a commit that touches the catalog and a relation table is atomic across files.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.pool import NullPool

from scicumulus.provenance.tables import CATALOG
from scicumulus.spec.validate import RESERVED_SCHEMAS

SCHEMA_NAME = re.compile(r"^[a-z0-9_][a-z0-9_.-]*$")


class DatabaseError(RuntimeError):
    """The provenance database cannot be opened or changed as asked."""


class Database:
    """An engine plus the few operations that differ between SQLite and PostgreSQL."""

    def __init__(self, engine: Engine, directory: Path | None = None) -> None:
        self.engine = engine
        self.directory = directory

    @property
    def dialect(self) -> str:
        return self.engine.dialect.name

    @property
    def url(self) -> str:
        if self.directory is not None:
            return str(self.directory)
        return self.engine.url.render_as_string(hide_password=True)

    @contextmanager
    def begin(self) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            yield conn

    def schema_exists(self, schema: str) -> bool:
        _check_schema(schema)
        if self.directory is not None:
            return (self.directory / f"{schema}.db").exists()
        with self.engine.connect() as conn:
            found = conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :s"), {"s": schema}
            ).first()
        return found is not None

    def create_schema(self, schema: str) -> None:
        _check_schema(schema)
        if self.directory is not None:
            workflows = [p for p in self.directory.glob("*.db") if p.stem not in ("main", CATALOG)]
            with sqlite3.connect(":memory:") as probe:
                limit = probe.getlimit(sqlite3.SQLITE_LIMIT_ATTACHED)
            # every connection attaches public plus one database per workflow
            if not (self.directory / f"{schema}.db").exists() and 1 + len(workflows) >= limit:
                raise DatabaseError(
                    f"{self.directory} already holds {len(workflows)} workflows, the most SQLite can attach; "
                    "use another store folder (--db) or PostgreSQL"
                )
            sqlite3.connect(self.directory / f"{schema}.db").close()
            return
        with self.engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))

    def drop_schema(self, schema: str) -> None:
        _check_schema(schema)
        if self.directory is not None:
            (self.directory / f"{schema}.db").unlink(missing_ok=True)
            return
        with self.engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))

    def dispose(self) -> None:
        self.engine.dispose()


def _check_schema(schema: str) -> None:
    if not SCHEMA_NAME.match(schema) or schema in RESERVED_SCHEMAS:
        raise DatabaseError(f"{schema!r} cannot be a workflow schema name")


def open_database(target: str | Path) -> Database:
    """``target`` is a PostgreSQL URL (``postgresql://…``) or an SQLite store folder."""
    value = str(target)
    if value.startswith(("postgresql:", "postgresql+psycopg:", "postgres:")):
        url = re.sub(r"^postgres(ql)?(\+\w+)?:", "postgresql+psycopg:", value)
        return Database(create_engine(url, pool_pre_ping=True))
    if "://" in value:
        raise DatabaseError(f"unsupported database {value!r}: give a folder (SQLite) or a postgresql:// URL")
    return _sqlite(Path(value))


def _sqlite(directory: Path) -> Database:
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)

    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(
            directory / "main.db", timeout=30.0, isolation_level=None, check_same_thread=False
        )
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"ATTACH DATABASE ? AS {CATALOG}", (str(directory / f"{CATALOG}.db"),))
        for path in sorted(directory.glob("*.db")):
            if path.stem not in ("main", CATALOG):
                conn.execute(f'ATTACH DATABASE ? AS "{path.stem}"', (str(path),))
        return conn

    # A new connection for each use attaches the schemas that exist at that moment.
    engine = create_engine("sqlite://", creator=connect, poolclass=NullPool)

    @event.listens_for(engine, "begin")
    def _begin(conn: Connection) -> None:
        # The driver runs in autocommit mode; transactions are explicit and include DDL.
        conn.exec_driver_sql("BEGIN")

    return Database(engine, directory)
