"""The provenance store on SQLite: catalog migrations, the Setup port and ids."""

import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import insert, inspect, select, text
from sqlalchemy.exc import IntegrityError

from scicumulus.provenance import CatalogConflict, DatabaseError, ProvenanceStore, open_database
from scicumulus.provenance import tables as t
from scicumulus.spec import SpecError, parse_spec, read_spec
from tests.conftest import EXAMPLES, ROOT

ADDED_TABLES = {"eactivation_attempt", "scicumulus_sequence", "alembic_version"}


def spec(name: str):
    return read_spec(EXAMPLES / name / "SciCumulus.xml")


def legacy_columns() -> dict[str, list[str]]:
    sql = (ROOT / "legacy" / "database" / "frigga-chiron.sql").read_text(encoding="latin-1")
    tables = {}
    for name, body in re.findall(r"CREATE TABLE (\w+) \((.*?)\n\);", sql, re.S):
        tables[name] = [line.split()[0] for line in body.strip().splitlines()]
    return tables


def test_catalog_has_every_original_table_and_column(store: ProvenanceStore) -> None:
    with store.db.begin() as conn:
        inspector = inspect(conn)
        actual = {
            name: [c["name"] for c in inspector.get_columns(name, schema="public")]
            for name in inspector.get_table_names(schema="public")
        }
    legacy = legacy_columns()
    assert set(legacy) == {
        "cworkflow", "cactivity", "crelation", "cfield", "coperand",
        "eworkflow", "eactivity", "eactivation", "emachine", "efile", "ekeyspace",
    }  # fmt: skip
    assert set(actual) == set(legacy) | ADDED_TABLES
    for name, columns in legacy.items():
        assert actual[name] == columns, name


def test_migration_matches_the_table_definitions(store: ProvenanceStore) -> None:
    with store.db.begin() as conn:
        context = MigrationContext.configure(
            conn, opts={"include_schemas": True, "version_table_schema": "public"}
        )
        diff = compare_metadata(context, t.metadata)
    assert significant(diff) == []


def significant(diff: list[Any]) -> list[Any]:
    """The differences, without those PostgreSQL's reflection makes up.

    PostgreSQL reflects a foreign key to a table in the default schema (``public``) without the
    schema, so each one shows as removed and added again; the version table is Alembic's own.
    """

    def fk(item: Any) -> tuple[str, str, str] | None:
        if isinstance(item, tuple) and item[0] in ("add_fk", "remove_fk"):
            target = next(iter(item[1].elements)).target_fullname.removeprefix("public.")
            return item[0], item[1].name, target
        return None

    fks = {fk(item) for item in diff} - {None}
    return [
        item
        for item in diff
        if not (isinstance(item, tuple) and item[0] == "remove_table" and item[1].name == "alembic_version")
        and not (
            (f := fk(item)) is not None
            and ({"add_fk": "remove_fk", "remove_fk": "add_fk"}[f[0]], f[1], f[2]) in fks
        )
    ]


def test_migrate_twice_is_harmless(store: ProvenanceStore) -> None:
    store.migrate()
    assert store.catalog_version() == "0001"


def test_sequences_start_at_one_and_are_independent(store: ProvenanceStore) -> None:
    with store.db.begin() as conn:
        assert store.next_ids(conn, "taskid_seq") == range(1, 2)
        assert store.next_ids(conn, "taskid_seq", 40) == range(2, 42)
        assert store.next_ids(conn, "fileid_seq") == range(1, 2)
        with pytest.raises(ValueError):
            store.next_ids(conn, "taskid_seq", 0)
    with store.db.begin() as conn:
        assert store.next_ids(conn, "taskid_seq") == range(42, 43)


def test_register_creates_the_catalog_rows(store: ProvenanceStore) -> None:
    r = store.register_workflow(spec("example_1"))
    assert (r.created, r.wkfid, r.actids) == (True, 1, {"act1": 1, "act2": 2})
    assert r.relids == {"imod1act1": 1, "omod1act1": 2, "imod1act2": 3, "omod1act2": 4}
    with store.db.begin() as conn:
        assert conn.execute(text("SELECT tag FROM public.cworkflow")).all() == [("example_1",)]
        acts = conn.execute(
            text("SELECT actid, tag, atype, activation, templatedir FROM public.cactivity")
        ).all()
        assert acts == [
            (1, "act1", "MAP", "java -jar %=WFDIR%/bin/Sleep.jar ID=%=ID% T2=%=T2%", None),
            (2, "act2", "MAP", "java -jar %=WFDIR%/bin/Sleep.jar ID=%=ID% T2=%=T2%", None),
        ]
        rels = conn.execute(text("SELECT relid, actid, rtype, rname, dependency FROM public.crelation")).all()
        assert rels == [
            (1, 1, "INPUT", "imod1act1", None),
            (2, 1, "OUTPUT", "omod1act1", None),
            (3, 2, "INPUT", "imod1act2", 1),
            (4, 2, "OUTPUT", "omod1act2", None),
        ]
        fields = conn.execute(text("SELECT relid, fname, ftype, decimalplaces FROM public.cfield")).all()
        assert sorted(fields) == [
            (1, "id", "float", 0), (1, "t1", "float", 0), (1, "t2", "float", 0),
            (2, "id", "float", 0), (2, "t2", "float", 0),
            (3, "id", "float", 0), (3, "t2", "float", 0),
            (4, "id", "float", 0), (4, "t2", "float", 0),
        ]  # fmt: skip


def test_register_creates_relation_tables_like_the_original(store: ProvenanceStore) -> None:
    store.register_workflow(spec("workflow_1"))
    with store.db.begin() as conn:
        inspector = inspect(conn)
        assert sorted(inspector.get_table_names(schema="workflow-1")) == [
            "imod1act1", "imod1act2", "omod1act1", "omod1act2",
        ]  # fmt: skip
        columns = {
            name: [c["name"] for c in inspector.get_columns(name, schema="workflow-1")]
            for name in ("imod1act1", "omod1act1", "imod1act2", "omod1act2")
        }
        assert columns == {
            "imod1act1": ["ewkfid", "ik", "id", "t1", "t2"],
            "omod1act1": ["ewkfid", "ik", "ok", "id", "t2"],
            "imod1act2": ["ewkfid", "ik", "id", "t2"],
            "omod1act2": ["ewkfid", "ik", "ok", "id", "t2"],
        }
        assert inspector.get_pk_constraint("omod1act1", schema="workflow-1")["constrained_columns"] == [
            "ewkfid", "ok",
        ]  # fmt: skip
        fks = {
            name: [(fk["referred_table"], fk["constrained_columns"], fk["referred_columns"])
                   for fk in inspector.get_foreign_keys(name, schema="workflow-1")]
            for name in columns
        }  # fmt: skip
        assert fks == {
            "imod1act1": [],
            "omod1act1": [("imod1act1", ["ewkfid", "ik"], ["ewkfid", "ik"])],
            "imod1act2": [("omod1act1", ["ewkfid", "ik"], ["ewkfid", "ok"])],
            "omod1act2": [("imod1act2", ["ewkfid", "ik"], ["ewkfid", "ik"])],
        }
        # the original's own query style works: schema-qualified, lower-case names
        assert conn.execute(text('SELECT count(*) FROM "workflow-1".omod1act1')).scalar() == 0


def test_foreign_keys_are_enforced(store: ProvenanceStore) -> None:
    store.register_workflow(spec("example_1"))
    with pytest.raises(IntegrityError), store.db.begin() as conn:
        table = store.relation_table(conn, "example_1", "OMod1Act1")
        conn.execute(insert(table).values(ewkfid=1, ik=99, ok=1, id=0.0, t2=1.0))


def test_a_failed_transaction_rolls_back_the_catalog_and_the_relations_together(
    store: ProvenanceStore,
) -> None:
    store.register_workflow(spec("example_1"))
    with pytest.raises(RuntimeError), store.db.begin() as conn:
        store.next_ids(conn, "taskid_seq")
        conn.execute(
            insert(store.relation_table(conn, "example_1", "imod1act1")).values(ewkfid=1, ik=1, id=0.0)
        )
        raise RuntimeError("crash")
    with store.db.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM example_1.imod1act1")).scalar() == 0
        assert (
            conn.execute(
                text("SELECT count(*) FROM public.scicumulus_sequence WHERE name = 'taskid_seq'")
            ).scalar()
            == 0
        )


def test_register_again_reuses_and_updates_activations(store: ProvenanceStore, tmp_path: Path) -> None:
    first = store.register_workflow(spec("example_2"))
    again = store.register_workflow(spec("example_2"))
    assert (again.created, again.wkfid, again.actids, again.relids, again.updated) == (
        False, first.wkfid, first.actids, first.relids, [],
    )  # fmt: skip
    text_ = (
        (EXAMPLES / "example_2" / "SciCumulus.xml").read_text().replace("SplitMap.jar T2", "SplitMap.jar  T2")
    )
    changed = parse_spec(text_, source=EXAMPLES / "example_2" / "SciCumulus.xml")
    assert store.register_workflow(changed).updated == ["act1.activation"]


def test_register_rejects_a_different_structure_under_the_same_tag(store: ProvenanceStore) -> None:
    store.register_workflow(spec("example_2"))
    source = EXAMPLES / "example_2" / "SciCumulus.xml"
    text_ = source.read_text().replace(
        '<field name="T1" type="float" input="IEx2Act1"', '<field name="T1" type="string" input="IEx2Act1"'
    )
    with pytest.raises(CatalogConflict, match="relations or fields of activity act1 differ"):
        store.register_workflow(parse_spec(text_, source=source))


def test_delete_removes_the_workflow_and_its_schema(store: ProvenanceStore) -> None:
    store.register_workflow(spec("example_1"))
    store.register_workflow(spec("example_3"))
    with store.db.begin() as conn:
        store.next_ids(conn, store.relation_sequence("example_1", "IMod1Act1"))
        store.next_ids(conn, store.relation_sequence("example_3", "IEx3Act1"))
    assert store.delete_workflow("example_1") is True
    assert store.delete_workflow("example_1") is False
    assert not store.workflow_registered("example_1")
    assert store.workflow_registered("example_3")
    assert not store.db.schema_exists("example_1")
    with store.db.begin() as conn:
        assert conn.execute(text("SELECT tag FROM public.cworkflow")).all() == [("example_3",)]
        assert conn.execute(text("SELECT count(*) FROM public.crelation")).scalar() == 4
        names = [
            n for (n,) in conn.execute(text("SELECT name FROM public.scicumulus_sequence ORDER BY name"))
        ]
        assert "example_3.iex3act1_seq" in names
        assert not any(n.startswith("example_1.") for n in names)
    # registering it again starts from a clean schema
    assert store.register_workflow(spec("example_1")).created


def test_datetimes_and_flags_round_trip(store: ProvenanceStore) -> None:
    store.register_workflow(spec("example_1"))
    start = datetime(2026, 12, 17, 9, 30, tzinfo=timezone(timedelta(hours=-3)))
    with store.db.begin() as conn:
        conn.execute(insert(t.eworkflow).values(ewkfid=1, tagexec="x", tag="example_1", userinteraction=True))
        conn.execute(insert(t.eactivity).values(actid=1, wkfid=1, tag="act1", starttime=start))
        row = conn.execute(select(t.eactivity.c.starttime)).one()
        assert row.starttime == start and row.starttime.tzinfo == UTC
        raw = conn.execute(text("SELECT userinteraction, redundancy FROM public.eworkflow")).one()
        assert tuple(raw) == ("T", "F")
        assert conn.execute(select(t.eworkflow.c.userinteraction)).scalar() is True
        with pytest.raises(Exception, match="naive datetime"):
            conn.execute(
                insert(t.eactivity).values(actid=2, wkfid=1, tag="act2", starttime=datetime(2026, 1, 1))
            )


def test_reserved_and_invalid_schema_names(tmp_path: Path) -> None:
    db = open_database(tmp_path)
    for name in ("public", "main", "Bad Name"):
        with pytest.raises(DatabaseError, match="cannot be a workflow schema"):
            db.create_schema(name)
    text_ = (
        (EXAMPLES / "workflow_1" / "SciCumulus.xml").read_text().replace('tag="workflow-1"', 'tag="public"')
    )
    with pytest.raises(SpecError, match="reserved by the database"):
        parse_spec(text_, source=EXAMPLES / "workflow_1" / "SciCumulus.xml")


def test_sqlite_attach_limit_gives_a_clear_error(tmp_path: Path) -> None:
    db = open_database(tmp_path)
    for i in range(9):
        db.create_schema(f"w{i}")
    with pytest.raises(DatabaseError, match="the most SQLite can attach"):
        db.create_schema("w9")


def test_unsupported_database_url(tmp_path: Path) -> None:
    with pytest.raises(DatabaseError, match="unsupported database"):
        open_database("mysql://localhost/x")
