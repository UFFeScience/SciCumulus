"""The provenance store: one interface over SQLite (local mode) and PostgreSQL.

Only the coordinator writes to it. It replaces the original Setup (catalog and relation
tables) and the PL/pgSQL ``f_*`` functions (ids now come from :meth:`ProvenanceStore.next_ids`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, MetaData, Table, delete, func, insert, select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import OperationalError

from scicumulus.model import Activity, Operator, WorkflowSpec, key
from scicumulus.provenance import tables as t
from scicumulus.provenance.database import Database, DatabaseError, first_line, open_database

MIGRATIONS = Path(__file__).parent / "migrations"


class CatalogConflict(DatabaseError):
    """The workflow is already registered with a different structure."""


@dataclass(slots=True)
class Registration:
    """Ids of a workflow in the catalog (``cworkflow``, ``cactivity``, ``crelation``)."""

    tag: str
    wkfid: int
    actids: dict[str, int]
    relids: dict[str, int]
    created: bool
    updated: list[str] = field(default_factory=list)


class ProvenanceStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    @property
    def location(self) -> str:
        return self.db.url

    def close(self) -> None:
        self.db.dispose()

    # -- schema -----------------------------------------------------------------------------
    def migrate(self) -> None:
        """Create or upgrade the catalog to the current version."""
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        with self.db.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "head")

    def catalog_version(self) -> str | None:
        with self.db.begin() as conn:
            try:
                return conn.execute(text(f"SELECT version_num FROM {t.CATALOG}.alembic_version")).scalar()
            except Exception:
                return None

    # -- ids --------------------------------------------------------------------------------
    def next_ids(self, conn: Connection, sequence: str, count: int = 1) -> range:
        """Reserve ``count`` consecutive values of a sequence; the first value of a sequence is 1."""
        if count < 1:
            raise ValueError("count must be at least 1")
        seq = t.scicumulus_sequence
        dialect_insert = postgresql.insert if conn.dialect.name == "postgresql" else sqlite.insert
        stmt = (
            dialect_insert(seq)
            .values(name=sequence, last_value=count)
            .on_conflict_do_update(index_elements=[seq.c.name], set_={"last_value": seq.c.last_value + count})
            .returning(seq.c.last_value)
        )
        last = int(conn.execute(stmt).scalar_one())
        return range(last - count + 1, last + 1)

    # -- conceptual workflow (the original Setup) ------------------------------------------
    def register_workflow(self, spec: WorkflowSpec) -> Registration:
        """Store the conceptual workflow and create its schema and relation tables.

        A workflow already registered under the same tag is reused when its structure
        (activities, relations, fields, operands) is the same; the activation, description,
        template and extractor of its activities are updated. Otherwise :class:`CatalogConflict`.
        """
        tag = spec.schema
        new_schema = not self.db.schema_exists(tag)
        self.db.create_schema(tag)
        try:
            with self.db.begin() as conn:
                existing = conn.execute(select(t.cworkflow.c.wkfid).where(t.cworkflow.c.tag == tag)).scalar()
                if existing is not None:
                    return self._reuse(conn, spec, existing)
                registration = self._insert_catalog(conn, spec)
                workflow_tables(spec).create_all(conn)
                return registration
        except Exception:
            if new_schema:
                self.db.drop_schema(tag)
            raise

    def _insert_catalog(self, conn: Connection, spec: WorkflowSpec) -> Registration:
        cw = spec.conceptual
        (wkfid,) = self.next_ids(conn, "cwkfid_seq")
        conn.execute(insert(t.cworkflow).values(wkfid=wkfid, tag=spec.schema, description=cw.description))
        actids: dict[str, int] = {}
        for activity in cw.activities:
            (actid,) = self.next_ids(conn, "cactid_seq")
            actids[activity.tag] = actid
            conn.execute(insert(t.cactivity).values(actid=actid, wkfid=wkfid, **_activity_columns(activity)))
        relids: dict[str, int] = {}
        for activity in cw.activities:
            for relation in activity.relations:
                (relid,) = self.next_ids(conn, "relid_seq")
                relids[relation.key] = relid
                conn.execute(
                    insert(t.crelation).values(
                        relid=relid,
                        actid=actids[activity.tag],
                        rtype=relation.type.value,
                        rname=relation.key,
                        dependency=actids[relation.dependency] if relation.dependency else None,
                    )
                )
                for f in activity.fields_of(relation):
                    conn.execute(
                        insert(t.cfield).values(
                            fname=f.key,
                            relid=relid,
                            ftype=f.type.value,
                            decimalplaces=f.decimal_places,
                            fileoperation=f.operation.value if f.operation else None,
                            instrumented=None if f.instrumented is None else str(f.instrumented).lower(),
                        )
                    )
            for operand in activity.operands:
                (opid,) = self.next_ids(conn, "copid_seq")
                conn.execute(
                    insert(t.coperand).values(
                        opid=opid,
                        actid=actids[activity.tag],
                        oname="AGREG_FIELD" if activity.operator is Operator.REDUCE else "OPERAND",
                        numericvalue=0.0,
                        textvalue=operand,
                    )
                )
        return Registration(spec.schema, wkfid, actids, relids, created=True)

    def conflict(self, spec: WorkflowSpec) -> str | None:
        """How ``spec`` differs from the workflow registered under its tag, or None when
        registering it would not raise :class:`CatalogConflict`."""
        with self.db.engine.connect() as conn:
            wkfid = conn.execute(select(t.cworkflow.c.wkfid).where(t.cworkflow.c.tag == spec.schema)).scalar()
            if wkfid is None:
                return None
            stored = _describe_catalog(conn, wkfid)
        wanted = describe_spec(spec)
        return None if stored == wanted else _first_difference(stored, wanted)

    def _reuse(self, conn: Connection, spec: WorkflowSpec, wkfid: int) -> Registration:
        stored = _describe_catalog(conn, wkfid)
        wanted = describe_spec(spec)
        if stored != wanted:
            raise CatalogConflict(
                f"workflow {spec.schema!r} is already registered in {self.location} with a different "
                f"structure ({_first_difference(stored, wanted)}); delete it with "
                "'scicumulus setup --delete' or use another workflow tag"
            )
        rows = conn.execute(select(t.cactivity).where(t.cactivity.c.wkfid == wkfid)).mappings().all()
        actids = {row["tag"]: row["actid"] for row in rows}
        updated = []
        for activity in spec.conceptual.activities:
            row = next(r for r in rows if r["tag"] == activity.tag)
            columns = _activity_columns(activity)
            changed = {k: v for k, v in columns.items() if row[k] != v}
            if changed:
                conn.execute(update(t.cactivity).where(t.cactivity.c.actid == row["actid"]).values(**changed))
                updated += [f"{activity.tag}.{k}" for k in changed]
        relids = dict(
            conn.execute(
                select(t.crelation.c.rname, t.crelation.c.relid).where(
                    t.crelation.c.actid.in_(actids.values())
                )
            ).all()
        )
        return Registration(spec.schema, wkfid, actids, relids, created=False, updated=updated)

    def workflow_registered(self, tag: str) -> bool:
        with self.db.begin() as conn:
            return (
                conn.execute(select(t.cworkflow.c.wkfid).where(t.cworkflow.c.tag == key(tag))).first()
                is not None
            )

    def delete_workflow(self, tag: str) -> bool:
        """Remove a workflow, all its executions and its relation tables (the original ``setup -d``)."""
        tag = key(tag)
        with self.db.begin() as conn:
            wkfid = conn.execute(select(t.cworkflow.c.wkfid).where(t.cworkflow.c.tag == tag)).scalar()
            if wkfid is None:
                return False
            runs = select(t.eworkflow.c.ewkfid).where(t.eworkflow.c.tag == tag)
            acts = select(t.eactivity.c.actid).where(t.eactivity.c.wkfid.in_(runs))
            tasks = select(t.eactivation.c.taskid).where(t.eactivation.c.actid.in_(acts))
            conn.execute(delete(t.ekeyspace).where(t.ekeyspace.c.taskid.in_(tasks)))
            conn.execute(delete(t.efile).where(t.efile.c.actid.in_(acts)))
            conn.execute(delete(t.eactivation_attempt).where(t.eactivation_attempt.c.taskid.in_(tasks)))
            conn.execute(delete(t.eactivation).where(t.eactivation.c.actid.in_(acts)))
            conn.execute(delete(t.eactivity).where(t.eactivity.c.wkfid.in_(runs)))
            conn.execute(delete(t.eworkflow).where(t.eworkflow.c.tag == tag))
            cacts = select(t.cactivity.c.actid).where(t.cactivity.c.wkfid == wkfid)
            rels = select(t.crelation.c.relid).where(t.crelation.c.actid.in_(cacts))
            conn.execute(delete(t.cfield).where(t.cfield.c.relid.in_(rels)))
            conn.execute(delete(t.crelation).where(t.crelation.c.actid.in_(cacts)))
            conn.execute(delete(t.coperand).where(t.coperand.c.actid.in_(cacts)))
            conn.execute(delete(t.cactivity).where(t.cactivity.c.wkfid == wkfid))
            conn.execute(delete(t.cworkflow).where(t.cworkflow.c.wkfid == wkfid))
            prefix = f"{tag}."
            name = t.scicumulus_sequence.c.name
            conn.execute(delete(t.scicumulus_sequence).where(func.substr(name, 1, len(prefix)) == prefix))
            relations = MetaData()
            relations.reflect(conn, schema=tag)
            for table in reversed(relations.sorted_tables):  # output relations refer to input ones
                table.drop(conn)
        self.db.drop_schema(tag)
        return True

    # -- relation tables --------------------------------------------------------------------
    def relation_table(self, conn: Connection, schema: str, relation: str) -> Table:
        """A relation table as it is in the database (reflected), for reading."""
        return Table(key(relation), MetaData(), schema=key(schema), autoload_with=conn)

    def relation_sequence(self, schema: str, relation: str) -> str:
        return f"{key(schema)}.{key(relation)}_seq"


def open_store(target: str | Path, *, migrate: bool = True) -> ProvenanceStore:
    store = ProvenanceStore(open_database(target))
    try:
        if migrate:
            store.migrate()
        else:
            with store.db.begin():
                pass  # connect now, so that a wrong address or password is reported here
    except OperationalError as e:
        store.close()
        raise DatabaseError(
            f"cannot open the provenance database {store.db.url}: {first_line(e.orig or e)}"
        ) from e
    return store


def default_store_dir(spec: WorkflowSpec) -> Path:
    """Where local mode keeps its SQLite store: a hidden folder in the experiment directory."""
    return spec.expdir / ".scicumulus"


# -- helpers --------------------------------------------------------------------------------------
def workflow_tables(spec: WorkflowSpec) -> MetaData:
    """The relation tables of a workflow, built from its specification."""
    metadata = MetaData()
    cw = spec.conceptual
    for activity in cw.activities:
        for relation in activity.inputs:
            references = None
            if relation.dependency is not None:
                upstream = cw.activity(relation.dependency)
                assert upstream is not None
                references = upstream.outputs[0].key
            _relation(metadata, spec, activity, relation.name, output=False, references=references)
        for relation in activity.outputs:
            _relation(metadata, spec, activity, relation.name, output=True, references=activity.inputs[0].key)
    return metadata


def _relation(
    metadata: MetaData,
    spec: WorkflowSpec,
    activity: Activity,
    name: str,
    *,
    output: bool,
    references: str | None,
) -> Table:
    fields = [(f.name, f.type) for f in activity.fields_of(name)]
    return t.relation_table(metadata, spec.schema, key(name), fields, output=output, references=references)


def _activity_columns(activity: Activity) -> dict[str, Any]:
    return {
        "tag": activity.tag,
        "atype": activity.operator.value,
        "description": activity.description,
        "activation": activity.activation,
        "extractor": activity.extractor,
        "templatedir": activity.template,
    }


Structure = list[tuple[Any, ...]]


def describe_spec(spec: WorkflowSpec) -> Structure:
    """The structure the catalog stores for a workflow, in a comparable form."""
    result = []
    for a in spec.conceptual.activities:
        relations = []
        for r in a.relations:
            fields = sorted(
                (
                    f.key,
                    f.type.value,
                    f.decimal_places,
                    f.operation.value if f.operation else None,
                    None if f.instrumented is None else str(f.instrumented).lower(),
                )
                for f in a.fields_of(r)
            )
            relations.append((r.type.value, r.key, r.dependency, tuple(fields)))
        result.append((a.tag, a.operator.value, tuple(sorted(relations)), tuple(sorted(a.operands))))
    return sorted(result)


def _describe_catalog(conn: Connection, wkfid: int) -> Structure:
    acts = conn.execute(select(t.cactivity).where(t.cactivity.c.wkfid == wkfid)).mappings().all()
    tags = {a["actid"]: a["tag"] for a in acts}
    result = []
    for a in acts:
        relations = []
        for r in conn.execute(select(t.crelation).where(t.crelation.c.actid == a["actid"])).mappings():
            fields = sorted(
                (f["fname"], f["ftype"], f["decimalplaces"], f["fileoperation"], f["instrumented"])
                for f in conn.execute(select(t.cfield).where(t.cfield.c.relid == r["relid"])).mappings()
            )
            dependency = tags.get(r["dependency"]) if r["dependency"] is not None else None
            relations.append((r["rtype"], r["rname"], dependency, tuple(fields)))
        operands = sorted(
            o for (o,) in conn.execute(select(t.coperand.c.textvalue).where(t.coperand.c.actid == a["actid"]))
        )
        result.append((a["tag"], a["atype"], tuple(sorted(relations)), tuple(operands)))
    return sorted(result)


def _first_difference(stored: Structure, wanted: Structure) -> str:
    stored_by_tag = {s[0]: s for s in stored}
    wanted_by_tag = {w[0]: w for w in wanted}
    if set(stored_by_tag) != set(wanted_by_tag):
        return f"activities {sorted(stored_by_tag)} became {sorted(wanted_by_tag)}"
    for tag, w in wanted_by_tag.items():
        s = stored_by_tag[tag]
        if s[1] != w[1]:
            return f"activity {tag} was {s[1]}, now {w[1]}"
        if s[2] != w[2]:
            return f"the relations or fields of activity {tag} differ"
        if s[3] != w[3]:
            return f"the operands of activity {tag} differ"
    return "unknown difference"
