"""The workflows the interface shows: ``SciCumulus.xml`` files found under the folders it was given.

Each workflow keeps its provenance where ``scicumulus run`` puts it: the ``--db`` database when
one is given, else the SQLite store in its experiment folder. A store is opened only if it
exists, so looking at a workflow that never ran creates nothing on disk.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import inspect

from scicumulus.model import WorkflowSpec
from scicumulus.provenance import DatabaseError, ProvenanceStore, default_store_dir, open_store
from scicumulus.provenance.tables import CATALOG
from scicumulus.spec import SpecError, read_spec

SPEC_FILE = "SciCumulus.xml"
SKIPPED_FOLDERS = {"exp", "node_modules", "__pycache__", "venv"}
MAX_DEPTH = 5


@dataclass(frozen=True, slots=True)
class WorkflowEntry:
    id: str  # stable while the folders stay where they are: the folder's path below its root
    source: Path
    root: Path

    @property
    def folder(self) -> Path:
        return self.source.parent

    @property
    def display_path(self) -> str:
        """The file's path relative to the folder the interface was started on."""
        try:
            return str(self.source.relative_to(self.root.parent))
        except ValueError:
            return str(self.source)


class WorkflowNotFound(LookupError):
    pass


class Workspace:
    def __init__(self, paths: list[Path], db: str | None = None) -> None:
        self.paths = [p.resolve() for p in paths]
        self.db = db
        self._lock = threading.Lock()
        self._specs: dict[Path, tuple[float, WorkflowSpec | SpecError]] = {}
        self._stores: dict[str, ProvenanceStore] = {}
        self._ready: set[str] = set()  # stores whose catalog exists

    # -- finding workflows -----------------------------------------------------------------------
    def entries(self) -> list[WorkflowEntry]:
        found: list[WorkflowEntry] = []
        taken: set[str] = set()
        for path in self.paths:
            if path.is_file():
                sources, root = [path], path.parent
            else:
                sources, root = sorted(_find(path, 0)), path
            for source in sources:
                relative = source.parent.relative_to(root) if source.parent != root else Path(root.name)
                base = _slug(".".join(relative.parts)) or "workflow"
                wid, n = base, 2
                while wid in taken:
                    wid, n = f"{base}-{n}", n + 1
                taken.add(wid)
                found.append(WorkflowEntry(wid, source, root))
        return found

    def entry(self, wid: str) -> WorkflowEntry:
        for entry in self.entries():
            if entry.id == wid:
                return entry
        raise WorkflowNotFound(f"no workflow {wid!r}")

    # -- reading them ----------------------------------------------------------------------------
    def spec(self, entry: WorkflowEntry) -> WorkflowSpec:
        """The workflow as its file says now (read again when the file changes)."""
        mtime = entry.source.stat().st_mtime
        with self._lock:
            cached = self._specs.get(entry.source)
        if cached is None or cached[0] != mtime:
            try:
                value: WorkflowSpec | SpecError = read_spec(entry.source)
            except SpecError as e:
                value = e
            cached = (mtime, value)
            with self._lock:
                self._specs[entry.source] = cached
        if isinstance(cached[1], SpecError):
            raise cached[1]
        return cached[1]

    def forget(self, entry: WorkflowEntry) -> None:
        with self._lock:
            self._specs.pop(entry.source, None)

    def store_target(self, spec: WorkflowSpec) -> str:
        return self.db if self.db else str(default_store_dir(spec))

    def store(self, spec: WorkflowSpec) -> ProvenanceStore | None:
        """The workflow's provenance store, or None if it has none yet (nothing ever ran there)."""
        target = self.store_target(spec)
        with self._lock:
            store = self._stores.get(target)
        if store is None:
            if not self.db and not (Path(target) / "public.db").exists():
                return None
            try:
                store = open_store(target, migrate=False)
            except DatabaseError:
                if self.db:
                    raise
                return None
            with self._lock:
                store = self._stores.setdefault(target, store)
        if target not in self._ready:
            with store.db.engine.connect() as conn:
                if not inspect(conn).has_table("eworkflow", schema=CATALOG):
                    return None
            self._ready.add(target)
        return store

    def close(self) -> None:
        with self._lock:
            for store in self._stores.values():
                store.close()
            self._stores.clear()


def _find(folder: Path, depth: int) -> list[Path]:
    if depth > MAX_DEPTH:
        return []
    found = []
    try:
        children = sorted(folder.iterdir())
    except OSError:
        return []
    for child in children:
        if child.name == SPEC_FILE and child.is_file():
            found.append(child)
        elif child.is_dir() and not child.name.startswith(".") and child.name not in SKIPPED_FOLDERS:
            found += _find(child, depth + 1)
    return found


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.")
