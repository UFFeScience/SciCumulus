"""Every example, end to end in local mode, on a copy of its folder.

Each test checks the output relations against what the original computes for the same inputs
(see each example's README) and the provenance the run leaves: activities, activations,
attempts, key spaces and keys between relations.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scicumulus.engine.coordinator import RunSummary
from scicumulus.engine.local import run_local
from scicumulus.model import ExecModel, WorkflowSpec
from scicumulus.provenance import ProvenanceStore, open_store
from scicumulus.spec import read_spec
from tests.conftest import EXAMPLES

pytestmark = [pytest.mark.java, pytest.mark.usefixtures("java_on_path")]


def copy_example(name: str, destination: Path) -> Path:
    folder = destination / name
    shutil.copytree(
        EXAMPLES / name,
        folder,
        ignore=lambda d, names: [n for n in names if Path(d).name == "exp" and (Path(d) / n).is_dir()],
    )
    return folder / "SciCumulus.xml"


class Run:
    def __init__(self, spec: WorkflowSpec, store: ProvenanceStore, summary: RunSummary) -> None:
        self.spec, self.store, self.summary = spec, store, summary

    def rows(self, sql: str) -> list[tuple[Any, ...]]:
        return self.store.db.read_query(self.spec.schema, sql)[1]

    def relation(self, name: str, *columns: str) -> set[tuple[Any, ...]]:
        return {tuple(int(v) if isinstance(v, float) else v for v in row)
                for row in self.rows(f"SELECT {', '.join(columns)} FROM {name.lower()}")}  # fmt: skip


@pytest.fixture
def run_example(tmp_path: Path, store_target: str) -> Iterator[Any]:
    """Run an example on a copy of its folder, with its provenance in SQLite or PostgreSQL."""
    stores: list[ProvenanceStore] = []

    def run(name: str, cores: int | None = None, model: str | None = None) -> Run:
        spec = read_spec(copy_example(name, tmp_path))
        if model is not None:  # the examples' files say DYN_FAF
            spec.execution.exec_model = ExecModel(model)
        store = open_store(store_target)
        stores.append(store)
        summary = run_local(spec, store, cores=cores)
        result = Run(spec, store, summary)
        check_provenance(result)
        return result

    yield run
    for store in stores:
        store.close()


def check_provenance(run: Run) -> None:
    """What every successful run leaves in the store."""
    summary = run.summary
    assert summary.finished and summary.failed_activations == 0, summary
    assert run.rows("SELECT count(*) FROM public.eworkflow") == [(1,)]
    activities = run.rows("SELECT tag, status, starttime <= endtime FROM public.eactivity ORDER BY actid")
    assert activities == [(a.tag, "FINISHED", 1) for a in run.spec.conceptual.activities]
    activations = run.rows(
        "SELECT e.tag, a.status, a.failure_tries, a.exitstatus, a.workspace FROM public.eactivation a "
        "JOIN public.eactivity e ON a.actid = e.actid ORDER BY a.taskid"
    )
    for tag in {a[0] for a in activations}:
        mine = [a for a in activations if a[0] == tag]
        assert [a[1:4] for a in mine] == [("FINISHED", 0, 0)] * len(mine)
        assert [a[4] for a in mine] == [str(run.spec.expdir / tag / str(n)) for n in range(len(mine))]
    # one attempt per activation, and every activation has its input key space
    assert run.rows("SELECT outcome, count(*) FROM public.eactivation_attempt GROUP BY outcome") == (
        [("succeeded", len(activations))] if activations else []
    )
    assert run.rows("SELECT count(*) FROM public.ekeyspace WHERE relationtype = 'INPUT'") == [
        (len(activations),)
    ]
    for activity in run.spec.conceptual.activities:
        output = activity.outputs[0].key
        source = activity.inputs[0].key
        # every output tuple comes from a tuple of its activity's input
        assert run.rows(
            f"SELECT count(*) FROM {output} o LEFT JOIN {source} i ON o.ik = i.ik WHERE i.ik IS NULL"
        ) == [(0,)]
        for relation in activity.inputs:
            if relation.dependency:
                upstream = run.spec.conceptual.activity(relation.dependency)
                assert upstream is not None
                # a dependent input holds exactly its upstream output, keyed by ok
                out, inp = upstream.outputs[0].key, relation.key
                (produced,) = run.rows(f"SELECT count(*) FROM {out}")[0]
                (received,) = run.rows(f"SELECT count(*) FROM {inp}")[0]
                (matched,) = run.rows(f"SELECT count(*) FROM {out} o JOIN {inp} i ON i.ik = o.ok")[0]
                assert produced == received == matched


def test_example_1_map_map(run_example: Any) -> None:
    run = run_example("example_1")
    expected = {(0, 34), (1, 23), (2, 90)}
    assert run.relation("OMod1Act1", "id", "t2") == expected
    assert run.relation("OMod1Act2", "id", "t2") == expected
    assert run.rows("SELECT commandline FROM public.eactivation WHERE taskid = 1")[0][0] == (
        f"java -jar {run.spec.workflow_dir}/bin/Sleep.jar ID=0 T2=34"
    )


@pytest.mark.parametrize("model", ["DYN_FTF", "STA_FTF"])
def test_example_1_pipelined(run_example: Any, model: str) -> None:
    run = run_example("example_1", model=model)
    expected = {(0, 34), (1, 23), (2, 90)}
    assert run.relation("OMod1Act1", "id", "t2") == expected
    assert run.relation("OMod1Act2", "id", "t2") == expected


def test_example_2_split_map(run_example: Any) -> None:
    run = run_example("example_2")
    expected = {(i, 34) for i in range(10)}
    assert run.relation("OEx2Act1", "id", "t2") == expected
    assert run.relation("OEx2Act2", "id", "t2") == expected
    # the ten tuples of one SplitMap activation share the input's ik
    assert run.rows("SELECT count(DISTINCT ik), count(DISTINCT ok) FROM oex2act1") == [(1, 10)]
    assert [(a.tag, a.activations) for a in run.summary.activities] == [("act1", 1), ("act2", 10)]


def test_example_3_filter(run_example: Any) -> None:
    run = run_example("example_3")
    # Filter.jar keeps the tuples with T1 <= 2500
    assert run.relation("OEx3Act1", "id", "t1", "t2") == {
        (0, 1000, 1001),
        (1, 2000, 2001),
        (3, 2000, 2002),
        (5, 1000, 1002),
    }
    assert run.relation("OEx3Act2", "id", "t2") == {(0, 1001), (1, 2001), (3, 2002), (5, 1002)}
    assert [(a.tag, a.activations, a.outputs) for a in run.summary.activities] == [
        ("act1", 6, 4),
        ("act2", 4, 4),
    ]


def test_example_4_mr_query(run_example: Any) -> None:
    run = run_example("example_4")
    expected = {(0, 34), (1, 23), (2, 90)}  # every tuple has F = 1, so WHERE F>0 keeps all of them
    assert run.relation("OEx4Act1", "id", "t2") == expected
    assert run.relation("OEx4Act2", "id", "t2") == expected
    assert [(a.tag, a.activations) for a in run.summary.activities] == [("act1", 0), ("act2", 3)]
    # the query's output keeps the iks of the tuples it selected
    assert run.rows("SELECT count(*) FROM oex4act1 o JOIN iex4act1 i ON o.ik = i.ik AND o.id = i.id") == [
        (3,)
    ]


def test_example_5_reduce(run_example: Any) -> None:
    run = run_example("example_5")
    # Reduce.jar: one tuple per T1 group, with the group's smallest ID and the sum of T2
    expected = {(4, 11300), (2, 12400), (0, 5700)}
    assert run.relation("OMod1Act1", "id", "t2") == expected
    assert run.relation("OMod1Act2", "id", "t2") == expected
    fragments = sorted((run.spec.expdir / "act1").glob("*/IMod1Act1.hfrag"))
    assert [f.read_text() for f in fragments] == [
        "ID;T1;T2\n4;2000;2300\n5;2000;9000\n",
        "ID;T1;T2\n2;3000;9000\n3;3000;3400\n",
        "ID;T1;T2\n0;6000;3400\n1;6000;2300\n",
    ]
    # a group's output ik is the ik of its first tuple
    assert run.rows("SELECT count(*) FROM omod1act1 o JOIN imod1act1 i ON o.ik = i.ik AND o.id = i.id") == [
        (3,)
    ]


def test_workflow_1_template(run_example: Any) -> None:
    run = run_example("workflow_1", cores=8)  # 40 + 40 activations that sleep T2 ms (44 s in all)
    data = (EXAMPLES / "workflow_1" / "exp" / "Input.dataset").read_text().split()[1:]
    expected = sorted((float(i), float(t2)) for i, _, t2 in (line.split(";") for line in data))
    assert len(expected) == 40  # IDs 1 to 10, four times each
    assert sorted(run.rows("SELECT id, t2 FROM omod1act1")) == expected
    assert sorted(run.rows("SELECT id, t2 FROM omod1act2")) == expected
    workspace = run.spec.expdir / "act1" / "0"
    assert (
        workspace / "experiment.cmd"
    ).read_text() == f"java -jar {run.spec.workflow_dir}/bin/Sleep.jar ID=1 T2=300"
    assert os.access(workspace / "experiment.cmd", os.X_OK)


def test_workflow_1_pipelined(run_example: Any) -> None:
    from tests.unit.test_pipeline import activity_times, first_start

    run = run_example("workflow_1", cores=8, model="DYN_FTF")
    assert sorted(run.rows("SELECT id, t2 FROM omod1act2")) == sorted(
        run.rows("SELECT id, t2 FROM omod1act1")
    )
    assert len(run.rows("SELECT id FROM omod1act2")) == 40
    # act2 ran tuples while act1 still had some to run
    assert first_start(run.store, run.spec, "act2") < activity_times(run.store, run.spec)["act1"][2]


def test_one_command_runs_an_example(tmp_path: Path) -> None:
    source = copy_example("example_1", tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "scicumulus", "run", str(source)], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    assert (
        "act2      MAP       FINISHED  3            3         0       3 tuple(s) in OMod1Act2"
        in result.stdout
    )
    query = subprocess.run(
        [
            sys.executable,
            "-m",
            "scicumulus",
            "query",
            str(source),
            "SELECT id, t2 FROM omod1act2 ORDER BY id",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert query.stdout == "id;t2\n0;34\n1;23\n2;90\n"
