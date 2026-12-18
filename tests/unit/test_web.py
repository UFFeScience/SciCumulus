"""The JSON API of the web interface, on SQLite and on PostgreSQL."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scicumulus.engine.local import run_local
from scicumulus.model import WorkflowSpec
from scicumulus.provenance import default_store_dir, open_store
from scicumulus.spec import read_spec
from scicumulus.web.api import create_app
from scicumulus.web.edit import hide_secrets
from scicumulus.web.workspace import Workspace
from tests.unit.test_scheduler import DOUBLE, act, workflow

# act1 fails for the IDs that have a file fail<ID> in the workflow folder
FAILING = "if [ -e %=WFDIR%/fail%=ID% ]; then exit 1; fi; " + DOUBLE


def make(folder: Path) -> WorkflowSpec:
    return workflow(
        folder,
        act(
            "act1", "MAP", FAILING, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T1", "i"), ("T2", "io")]
        ),
        act(
            "act2",
            "MAP",
            DOUBLE,
            inp="IAct2",
            out="OAct2",
            fields=[("ID", "io"), ("T2", "io")],
            dependency="act1",
        ),
    )


class Site:
    def __init__(self, root: Path, spec: WorkflowSpec, target: str, db: str | None) -> None:
        self.root, self.spec, self.target, self.db = root, spec, target, db
        self.workspace = Workspace([root], db=db)
        self.client = TestClient(create_app(self.workspace, static=None))
        self.client.__enter__()

    def run(self, exec_tag: str) -> int:
        spec = read_spec(self.spec.source or self.root / "wf" / "SciCumulus.xml")
        store = open_store(self.target)
        try:
            run_local(spec, store, exec_tag=exec_tag)
        finally:
            store.close()
        return int(self.get("/api/workflows/wf/executions")[0]["id"])

    def get(self, url: str, status: int = 200, **params: Any) -> Any:
        response = self.client.get(url, params=params)
        assert response.status_code == status, response.text
        return response.json()

    def post(self, url: str, body: Any, status: int = 200) -> Any:
        response = self.client.post(url, json=body)
        assert response.status_code == status, response.text
        return response.json()


@pytest.fixture
def site(tmp_path: Path, store_target: str) -> Iterator[Site]:
    spec = make(tmp_path / "wf")
    sqlite = not store_target.startswith("postgresql")
    target = str(default_store_dir(spec)) if sqlite else store_target
    s = Site(tmp_path, spec, target, None if sqlite else store_target)
    yield s
    s.client.__exit__(None, None, None)


def test_a_workflow_that_never_ran(site: Site) -> None:
    [found] = site.get("/api/workflows")
    assert (found["id"], found["tag"], found["executions"], found["last_execution"]) == ("wf", "wf", 0, None)
    assert [a["operator"] for a in found["activities"]] == ["MAP", "MAP"]
    assert site.get("/api/workflows/wf/executions") == []
    assert site.get("/api/workflows/nope", 404)["detail"] == "no workflow 'nope'"
    if site.db is None:  # looking created no SQLite store
        assert not default_store_dir(site.spec).exists()


def test_execution_overview_timeline_and_relations(site: Site) -> None:
    eid = site.run("first")
    [found] = site.get("/api/workflows")
    assert found["executions"] == 1 and found["last_execution"]["state"] == "finished"

    detail = site.get(f"/api/workflows/wf/executions/{eid}")
    summary = detail["summary"]
    assert (summary["tag"], summary["activations"], summary["finished"], summary["failed"]) == (
        "first",
        6,
        6,
        0,
    )
    assert summary["attempts"] == 6 and summary["workers"] == ["local"] and summary["elapsed"] > 0
    assert [(a["tag"], a["status"], a["finished"]) for a in detail["activities"]] == [
        ("act1", "FINISHED", 3),
        ("act2", "FINISHED", 3),
    ]
    assert [(r["name"], r["kind"], r["tuples"]) for r in detail["relations"]] == [
        ("IAct1", "Input", 3),
        ("OAct1", "Output", 3),
        ("IAct2", "Input", 3),
        ("OAct2", "Output", 3),
    ]
    attempts = site.get(f"/api/workflows/wf/executions/{eid}/attempts")
    assert len(attempts) == 6 and {a["outcome"] for a in attempts} == {"succeeded"}
    assert all(a["started"] <= a["ended"] for a in attempts)

    page = site.get(f"/api/workflows/wf/executions/{eid}/relations/OAct2", limit=2, order="t2", desc=True)
    assert page["total"] == 3 and page["columns"] == ["ik", "ok", "id", "t2"]
    assert [r[2:] for r in page["rows"]] == [[3, 120], [2, 80]]
    assert all(isinstance(a, int) for a in page["activations"])
    t2 = next(f for f in page["fields"] if f["name"] == "T2")
    assert (t2["distinct"], t2["minimum"], t2["maximum"], sum(t2["bins"])) == (3, 40, 120, 3)

    filtered = site.get(f"/api/workflows/wf/executions/{eid}/relations/IAct1", where="t2 > 15")
    assert filtered["total"] == 2 and [r[1] for r in filtered["rows"]] == [2, 3]
    url = f"/api/workflows/wf/executions/{eid}/relations/IAct1"
    assert "query failed" in site.get(url, 400, where="nope > 1")["detail"]
    assert site.get(url, 400, where="1=1; DELETE FROM iact1")["detail"].startswith(
        "the filter is one condition"
    )
    assert site.get(url, 400, order="nope")["detail"] == "no column 'nope' in IAct1"
    site.get(f"/api/workflows/wf/executions/{eid}/relations/Nope", 404)
    site.get("/api/workflows/wf/executions/999", 404)


def test_activation_detail_files_and_lineage(site: Site) -> None:
    eid = site.run("first")
    page = site.get(f"/api/workflows/wf/executions/{eid}/relations/OAct2")
    row, taskid = page["rows"][1], page["activations"][1]
    detail = site.get(f"/api/workflows/wf/executions/{eid}/activations/{taskid}")
    assert (detail["activity"], detail["status"], detail["exit_status"]) == ("act2", "FINISHED", 0)
    assert detail["declared_command"] == DOUBLE and "%=" not in detail["command"]
    assert [a["outcome"] for a in detail["attempts"]] == ["succeeded"]
    assert [t["relation"] for t in detail["inputs"]] == ["IAct2"]
    assert detail["outputs"][0]["rows"] == [row]
    assert "ERelation.txt" in [f["path"] for f in detail["files"]]

    files = f"/api/workflows/wf/executions/{eid}/activations/{taskid}/file"
    content = site.get(files, path="ERelation.txt")
    assert content["text"].startswith("ID;T2") and not content["truncated"]
    for outside in ("../../../SciCumulus.xml", "/etc/hosts", "nope.txt"):
        site.get(files, 404, path=outside)

    ok = row[1]
    steps = site.get(f"/api/workflows/wf/executions/{eid}/relations/OAct2/lineage", key=ok)
    assert [(s["relation"], s["kind"]) for s in steps] == [
        ("OAct2", "Output"),
        ("IAct2", "Input"),
        ("OAct1", "Output"),
        ("IAct1", "Input"),
    ]
    first_id = steps[0]["rows"][0][2]
    assert steps[-1]["rows"][0][1] == first_id  # the same ID all the way back
    assert steps[-1]["rows"][0][3] * 4 == steps[0]["rows"][0][3]  # doubled twice


def test_compare_matches_tuples_on_their_input_lines(site: Site) -> None:
    a = site.run("a")
    (site.root / "wf" / "fail3").touch()  # line 3 fails in act1 of run b
    dataset = site.root / "wf" / "exp" / "input.dataset"
    dataset.write_text(dataset.read_text().replace("2;1;20", "2;1;21"))  # line 2 changes
    b = site.run("b")
    result = site.get("/api/workflows/wf/compare", a=a, b=b)
    assert (result["a"]["tag"], result["b"]["tag"], result["relation"]) == ("a", "b", "OAct2")
    assert (result["same"], result["differ"], result["only_a"], result["only_b"]) == (1, 1, 1, 0)
    differs, missing = result["differences"]
    assert (differs["line"], differs["a"], differs["b"], differs["why"]) == (
        2,
        [2, 80],
        [2, 84],
        "the values differ",
    )
    assert missing["line"] == 3 and missing["b"] is None
    assert missing["why"].startswith("act1 #") and missing["why"].endswith("ended with an error in B")
    assert [(d["line"], d["a"], d["b"]) for d in result["input_differences"]] == [(2, [2, 1, 20], [2, 1, 21])]
    assert [p["activity"] for p in result["phases"]] == ["act1", "act2"]
    assert all(d["a_median"] is not None for d in result["durations"])
    settings = {x["name"]: (x["a"], x["b"]) for x in result["settings"]}
    assert settings["Execution tag"] == ("a", "b") and settings["max_failure"] == ("1", "1")

    page = site.get(f"/api/workflows/wf/executions/{b}/relations/OAct1")
    assert [(m["status"]) for m in page["missing"]] == ["FINISHED_WITH_ERROR"]


def test_tables_and_read_only_sql(site: Site) -> None:
    site.run("first")
    tables = {(t["schema_name"], t["name"]): t for t in site.get("/api/workflows/wf/tables")}
    assert tables[("public", "eactivation")]["rows"] == 6
    assert tables[("public", "eactivation_attempt")]["added"]
    assert not tables[("public", "eactivation")]["added"]
    assert tables[("wf", "oact2")]["rows"] == 3

    result = site.post("/api/workflows/wf/query", {"sql": "SELECT id, t2 FROM oact2 ORDER BY id"})
    assert result["columns"] == ["id", "t2"] and result["rows"] == [[1, 40], [2, 80], [3, 120]]
    for sql in (
        "DELETE FROM public.eactivation",
        "COMMIT; DELETE FROM public.eactivation",
        "DROP TABLE oact2",
    ):
        assert site.post("/api/workflows/wf/query", {"sql": sql}, 400)["detail"].startswith("query failed")
    assert site.post("/api/workflows/wf/query", {"sql": "SELECT count(*) FROM public.eactivation"})[
        "rows"
    ] == [[6]]


def test_live_updates(site: Site) -> None:
    eid = site.run("first")
    with site.client.stream("GET", f"/api/workflows/wf/executions/{eid}/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = response.iter_lines()
        seen = [next(lines) for _ in range(4)]
    assert "event: change" in seen and f'data: {{"execution": {eid}}}' in seen


def test_the_editor_checks_and_saves_in_the_original_format(site: Site) -> None:
    detail = site.get("/api/workflows/wf")
    assert detail["not_editable"] is None and "<SciCumulus>" in detail["xml"]
    workflow_in = detail["editable"]
    assert [a["dependency"] for a in workflow_in["activities"]] == [None, "act1"]
    assert [f["name"] for f in workflow_in["activities"][1]["fields"] if f["input"]] == ["ID", "T2"]

    workflow_in["exec_tag"] = "edited"
    workflow_in["max_failure"] = 3
    check = site.post("/api/workflows/wf/check", workflow_in)
    assert check["ok"] and 'workflow_exectag="edited"' in check["xml"] and 'max_failure="3"' in check["xml"]

    bad = {**workflow_in, "activities": [{**workflow_in["activities"][0], "tag": "has space"}]}
    check = site.post("/api/workflows/wf/check", bad)
    assert not check["ok"] and "activity tag 'has space'" in check["errors"][0]
    assert site.client.put("/api/workflows/wf", json=bad).status_code == 400

    source = site.root / "wf" / "SciCumulus.xml"
    before = source.read_text()
    response = site.client.put("/api/workflows/wf", json=workflow_in)
    assert response.status_code == 200, response.text
    assert (site.root / "wf" / "SciCumulus.xml.bak").read_text() == before
    spec = read_spec(source, strict=True)
    assert (spec.execution.exec_tag, spec.execution.max_failure) == ("edited", 3)
    assert [a.tag for a in spec.conceptual.activities] == ["act1", "act2"]
    assert site.get("/api/workflows/wf")["summary"]["model"] == "DYN_FAF"

    fresh = site.post("/api/check", {"folder": "copy", "workflow": {**workflow_in, "tag": "copy"}})
    assert fresh["ok"] and '<conceptualWorkflow tag="copy"' in fresh["xml"]
    created = site.post("/api/workflows", {"folder": "copy", "workflow": {**workflow_in, "tag": "copy"}})
    assert created["summary"]["tag"] == "copy" and (site.root / "copy" / "SciCumulus.xml").exists()
    assert site.post("/api/workflows", {"folder": "../out", "workflow": workflow_in}, 400)


def test_the_editor_warns_before_a_run_would_meet_another_structure(site: Site) -> None:
    site.run("first")
    workflow_in = site.get("/api/workflows/wf")["editable"]
    assert site.post("/api/workflows/wf/check", workflow_in)["warnings"] == []
    one = {**workflow_in, "activities": workflow_in["activities"][:1]}
    warnings = site.post("/api/workflows/wf/check", one)["warnings"]
    assert len(warnings) == 1 and "activities ['act1', 'act2'] became ['act1']" in warnings[0]
    assert site.post("/api/workflows/wf/check", {**one, "tag": "other"})["warnings"] == []


def test_a_read_only_interface_changes_nothing(site: Site, tmp_path: Path) -> None:
    client = TestClient(create_app(Workspace([site.root], db=site.db), allow_changes=False, static=None))
    detail = client.get("/api/workflows/wf").json()
    assert client.put("/api/workflows/wf", json=detail["editable"]).status_code == 403
    assert client.post("/api/workflows/wf/runs", json={}).status_code == 403
    assert client.get("/api/info").json()["runs_allowed"] is False


@pytest.mark.slow
def test_runs_started_and_stopped_from_the_interface(site: Site) -> None:
    run = site.post("/api/workflows/wf/runs", {"exec_tag": "fromui", "cores": 2})
    assert run["command"][:3] == ["scicumulus", "run", str(site.root / "wf" / "SciCumulus.xml")]
    done = wait_for_run(site, run["id"])
    assert done["exit_status"] == 0, done["log"]
    [execution] = site.get("/api/workflows/wf/executions")
    assert (execution["tag"], execution["state"], execution["finished"]) == ("fromui", "finished", 6)

    slow = site.root / "wf" / "SciCumulus.xml"
    slow.write_text(slow.read_text().replace("if [ -e", "sleep 30; if [ -e", 1))
    run = site.post("/api/workflows/wf/runs", {"exec_tag": "slow"})
    deadline = time.monotonic() + 30
    while not any(x["tag"] == "slow" and x["running"] for x in site.get("/api/workflows/wf/executions")):
        assert time.monotonic() < deadline, site.get(f"/api/runs/{run['id']}")["log"]
        time.sleep(0.2)
    [slow_execution] = [x for x in site.get("/api/workflows/wf/executions") if x["tag"] == "slow"]
    assert slow_execution["state"] == "running"
    assert site.post("/api/workflows/wf/runs", {"exec_tag": "slow"}, 409)["detail"].startswith(
        "execution slow"
    )
    site.post(f"/api/runs/{run['id']}/stop", {})
    stopped = wait_for_run(site, run["id"])
    assert stopped["exit_status"] == 130 and "interrupted" in stopped["log"]
    [slow_execution] = [x for x in site.get("/api/workflows/wf/executions") if x["tag"] == "slow"]
    assert slow_execution["state"] == "unfinished"


def wait_for_run(site: Site, run_id: int, timeout: float = 60) -> Any:
    deadline = time.monotonic() + timeout
    while (run := site.get(f"/api/runs/{run_id}"))["exit_status"] is None:
        assert time.monotonic() < deadline, run["log"]
        time.sleep(0.2)
    return run


def test_the_pages_are_served_with_a_fallback_to_index(tmp_path: Path) -> None:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>SciCumulus</title>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    client = TestClient(create_app(Workspace([tmp_path]), static=static))
    assert "<title>SciCumulus</title>" in client.get("/").text
    assert "<title>SciCumulus</title>" in client.get("/executions/wf/1/timeline").text
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/api/nope").status_code == 404
    assert client.get("/api/workflows").json() == []


def test_passwords_are_hidden_from_the_interface() -> None:
    xml = '<database name="x" username="u" password="secret" port="5432"/><a access_key=\'AKIA\' token="t"/>'
    shown = hide_secrets(xml)
    assert "secret" not in shown and "AKIA" not in shown and 'token="t"' not in shown
    assert 'username="u"' in shown and 'port="5432"' in shown


def test_the_interface_was_generated_from_this_api() -> None:
    from scicumulus.web import openapi

    committed = Path(__file__).parents[2] / "ui" / "openapi.json"
    assert committed.read_text() == openapi.schema(), (
        "ui/openapi.json is out of date: run 'uv run python -m scicumulus.web.openapi > ui/openapi.json' "
        "and 'npm run types' in ui/"
    )
