"""MR_QUERY activities: SQL over the workflow's relations."""

import pytest
from sqlalchemy import insert

from scicumulus.engine.query import QueryError, query_sql, run_query
from scicumulus.provenance import DatabaseError, ProvenanceStore
from scicumulus.spec import parse_spec, read_spec
from tests.conftest import EXAMPLES, NO_SUCH_TABLE


def load(store: ProvenanceStore, schema: str, relation: str, rows: list[dict[str, float]]) -> None:
    with store.db.begin() as conn:
        conn.execute(insert(store.relation_table(conn, schema, relation)), rows)


def test_query_sql_replaces_the_original_tags() -> None:
    act1 = read_spec(EXAMPLES / "example_4" / "SciCumulus.xml").conceptual.activities[0]
    assert query_sql(act1, 7) == "SELECT EWKFID, IK, ID, T2 FROM iex4act1 WHERE F>0 AND ewkfid=7"


def test_example_4_query(store: ProvenanceStore) -> None:
    spec = read_spec(EXAMPLES / "example_4" / "SciCumulus.xml")
    store.register_workflow(spec)
    load(store, "example_4", "IEx4Act1", [
        {"ewkfid": 1, "ik": 1, "id": 0, "t1": 12, "t2": 34, "f": 1},
        {"ewkfid": 1, "ik": 2, "id": 1, "t1": 45, "t2": 23, "f": 0},
        {"ewkfid": 1, "ik": 3, "id": 2, "t1": 56, "t2": 90, "f": 1},
        {"ewkfid": 2, "ik": 4, "id": 9, "t1": 0, "t2": 0, "f": 1},
    ])  # fmt: skip
    rows = run_query(store.db, spec, spec.conceptual.activities[0], 1)
    assert sorted((r.ik, r.values["id"], r.values["t2"]) for r in rows) == [(1, 0.0, 34.0), (3, 2.0, 90.0)]


def test_unqualified_names_resolve_in_the_workflows_own_schema(store: ProvenanceStore) -> None:
    # examples 1 and 5 both have a relation named imod1act1
    store.register_workflow(read_spec(EXAMPLES / "example_1" / "SciCumulus.xml"))
    source = EXAMPLES / "example_5" / "SciCumulus.xml"
    text = (
        source.read_text()
        .replace('type="REDUCE" operand="T1"', 'type="MR_QUERY"')
        .replace(
            "java -jar %=WFDIR%/bin/Reduce.jar IMod1Act1",
            "SELECT ik, id, t2 FROM imod1act1 WHERE ewkfid=%=EWKFID%",
        )
    )
    spec = parse_spec(text, source=source)
    store.register_workflow(spec)
    load(store, "example_1", "imod1act1", [{"ewkfid": 1, "ik": 1, "id": 100, "t1": 0, "t2": 0}])
    load(store, "example_5", "imod1act1", [{"ewkfid": 1, "ik": 1, "id": 5, "t1": 0, "t2": 7}])
    rows = run_query(store.db, spec, spec.conceptual.activities[0], 1)
    assert [(r.ik, r.values) for r in rows] == [(1, {"id": 5.0, "t2": 7.0})]


def query_spec(sql: str):
    source = EXAMPLES / "example_4" / "SciCumulus.xml"
    text = source.read_text().replace(
        "SELECT EWKFID, %=KEY%, ID, T2 FROM iex4act1 WHERE F>0 AND ewkfid=%=EWKFID%", sql
    )
    return parse_spec(text, source=source)


def test_queries_cannot_write(store: ProvenanceStore) -> None:
    spec = query_spec("DELETE FROM iex4act1")
    store.register_workflow(spec)
    load(store, "example_4", "IEx4Act1", [{"ewkfid": 1, "ik": 1, "id": 0, "t1": 0, "t2": 0, "f": 1}])
    with pytest.raises(QueryError, match=r"readonly|read-only|query_only"):
        run_query(store.db, spec, spec.conceptual.activities[0], 1)
    with store.db.begin() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM example_4.iex4act1").scalar() == 1


def test_a_query_cannot_end_its_read_only_transaction(store: ProvenanceStore) -> None:
    spec = query_spec("SELECT 1")
    store.register_workflow(spec)
    load(store, "example_4", "IEx4Act1", [{"ewkfid": 1, "ik": 1, "id": 0, "t1": 0, "t2": 0, "f": 1}])
    with pytest.raises(DatabaseError, match="query failed"):
        store.db.read_query(spec.schema, "COMMIT; DELETE FROM example_4.iex4act1")
    with store.db.begin() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM example_4.iex4act1").scalar() == 1


def test_query_result_must_cover_the_output_fields(store: ProvenanceStore) -> None:
    spec = query_spec("SELECT %=KEY%, ID FROM iex4act1")
    store.register_workflow(spec)
    with pytest.raises(QueryError, match="also needs t2"):
        run_query(store.db, spec, spec.conceptual.activities[0], 1)


def test_aliases_name_the_result_columns(store: ProvenanceStore) -> None:
    spec = query_spec("SELECT %=KEY% AS ik, ID, T1 + T2 AS t2 FROM iex4act1 WHERE ewkfid=%=EWKFID%")
    store.register_workflow(spec)
    load(store, "example_4", "IEx4Act1", [{"ewkfid": 1, "ik": 1, "id": 0, "t1": 1, "t2": 2, "f": 0}])
    rows = run_query(store.db, spec, spec.conceptual.activities[0], 1)
    assert [(r.ik, r.values) for r in rows] == [(1, {"id": 0.0, "t2": 3.0})]


def test_sql_errors_are_reported(store: ProvenanceStore) -> None:
    spec = query_spec("SELECT nope FROM nowhere")
    store.register_workflow(spec)
    with pytest.raises(QueryError, match=r"query failed: " + NO_SUCH_TABLE.format("nowhere")):
        run_query(store.db, spec, spec.conceptual.activities[0], 1)


def test_read_query_needs_an_existing_schema(store: ProvenanceStore) -> None:
    with pytest.raises(DatabaseError, match="does not exist"):
        store.db.read_query("example_9", "SELECT 1")


def test_read_query_timeout(store: ProvenanceStore) -> None:
    store.register_workflow(read_spec(EXAMPLES / "example_4" / "SciCumulus.xml"))
    slow = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n"
    with pytest.raises(DatabaseError, match="interrupted"):
        store.db.read_query("example_4", slow, timeout=0.2)
