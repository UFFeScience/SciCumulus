"""The coordinator and local mode, with workflows whose activities are shell commands."""

from __future__ import annotations

import os
import signal
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

import pytest

from scicumulus.engine.coordinator import Coordinator, Event, ExecutionError
from scicumulus.engine.local import run_local
from scicumulus.model import Status, WorkflowSpec
from scicumulus.provenance import ProvenanceStore, default_store_dir, open_store
from scicumulus.runner import ActivationResult, ActivationTask
from scicumulus.spec import read_spec

DATASET = "ID;T1;T2\n1;1;10\n2;1;20\n3;2;30\n"
# writes ID and 2*T2
DOUBLE = r"printf 'ID;T2\n%s;%s\n' %=ID% $((%=T2% * 2)) > ERelation.txt"


def act(
    tag: str,
    op: str,
    command: str,
    *,
    inp: str,
    out: str,
    fields: list[tuple[str, str]],
    dependency: str | None = None,
    operand: str | None = None,
) -> str:
    """An <activity>; ``fields`` are (name, where) with where in 'i', 'o', 'io'."""
    dep = f' dependency="{dependency}"' if dependency else ""
    opnd = f' operand="{operand}"' if operand else ""
    lines = [
        f'<activity tag="{tag}" type="{op}"{opnd} activation={quoteattr(command)}>',
        f'<relation reltype="Input" name="{inp}"{dep}/>',
        f'<relation reltype="Output" name="{out}"/>',
    ]
    for name, where in fields:
        attrs = (f' input="{inp}"' if "i" in where else "") + (f' output="{out}"' if "o" in where else "")
        lines.append(f'<field name="{name}" type="float"{attrs} decimalplaces="0"/>')
    return "\n".join([*lines, "</activity>"])


def workflow(
    folder: Path,
    *activities: str,
    dataset: str = DATASET,
    execution: str = 'execmodel="DYN_FAF" max_failure="1"',
    cores: int = 2,
    tag: str = "wf",
) -> WorkflowSpec:
    (folder / "exp").mkdir(parents=True, exist_ok=True)
    (folder / "exp" / "input.dataset").write_text(dataset)
    path = folder / "SciCumulus.xml"
    path.write_text(
        f"""<SciCumulus>
  <environment type="LOCAL"/>
  <constraint workflow_exectag="{tag}-1" cores="{cores}"/>
  <workspace workflow_dir="{folder}"/>
  <conceptualWorkflow tag="{tag}" description="">{"".join(activities)}</conceptualWorkflow>
  <executionWorkflow tag="{tag}" {execution} expdir="%=WFDIR%/exp">
    <relation name="IAct1" filename="input.dataset"/>
  </executionWorkflow>
</SciCumulus>"""
    )
    return read_spec(path, strict=True)


def chain(folder: Path, second: str = DOUBLE, **kw: Any) -> WorkflowSpec:
    """act1 (MAP, DOUBLE) → act2 (MAP, ``second``)."""
    return workflow(
        folder,
        act(
            "act1", "MAP", DOUBLE, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T1", "i"), ("T2", "io")]
        ),
        act(
            "act2",
            "MAP",
            second,
            inp="IAct2",
            out="OAct2",
            fields=[("ID", "io"), ("T2", "io")],
            dependency="act1",
        ),
        **kw,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ProvenanceStore]:
    s = open_store(tmp_path / "db")
    yield s
    s.close()


def rows(store: ProvenanceStore, spec: WorkflowSpec, sql: str) -> list[tuple[Any, ...]]:
    return store.db.read_query(spec.schema, sql)[1]


# -- a whole run ----------------------------------------------------------------------------------
def test_map_chain_and_its_provenance(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf")
    events: list[Event] = []
    summary = run_local(spec, store, on_event=events.append)
    assert summary.finished and not summary.resumed and summary.failed_activations == 0
    assert [(a.tag, a.status, a.activations, a.finished, a.outputs) for a in summary.activities] == [
        ("act1", Status.FINISHED, 3, 3, 3),
        ("act2", Status.FINISHED, 3, 3, 3),
    ]
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact2")) == [(1.0, 40.0), (2.0, 80.0), (3.0, 120.0)]
    # a dependent input's ik is its upstream output's ok
    assert rows(store, spec, "SELECT count(*) FROM iact2 i JOIN oact1 o ON i.ik = o.ok AND i.id = o.id") == [
        (3,)
    ]
    # every output tuple points to the input tuple it came from
    assert rows(store, spec, "SELECT count(*) FROM oact1 o JOIN iact1 i ON o.ik = i.ik AND o.id = i.id") == [
        (3,)
    ]
    activations = rows(
        store,
        spec,
        "SELECT a.status, a.failure_tries, a.exitstatus, a.workspace, a.commandline "
        "FROM public.eactivation a JOIN public.eactivity e ON a.actid = e.actid WHERE e.tag = 'act1' "
        "ORDER BY a.taskid",
    )
    assert [r[:3] for r in activations] == [("FINISHED", 0, 0)] * 3
    assert [r[3] for r in activations] == [str(spec.expdir / "act1" / str(n)) for n in range(3)]
    assert activations[0][4] == r"printf 'ID;T2\n%s;%s\n' 1 $((10 * 2)) > ERelation.txt"
    assert rows(store, spec, "SELECT status FROM public.eactivity ORDER BY actid") == [
        ("FINISHED",),
        ("FINISHED",),
    ]
    assert rows(store, spec, "SELECT outcome, count(*) FROM public.eactivation_attempt GROUP BY outcome") == [
        ("succeeded", 6)
    ]
    keys = rows(store, spec, "SELECT relationtype, count(*) FROM public.ekeyspace GROUP BY relationtype")
    assert sorted(keys) == [("INPUT", 6), ("OUTPUT", 6)]
    assert rows(store, spec, "SELECT tagexec, maximumfailures FROM public.eworkflow") == [("wf-1", 1)]
    messages = [e.message for e in events]
    assert "act1 (MAP): 3 input tuple(s), 3 activation(s)" in messages
    assert "act2 finished: 3 finished, 0 failed" in messages


def test_activations_run_in_parallel(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = workflow(
        tmp_path / "wf",
        act(
            "act1",
            "MAP",
            "sleep 0.3; " + DOUBLE,
            inp="IAct1",
            out="OAct1",
            fields=[("ID", "io"), ("T2", "io")],
        ),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(6)),
    )
    started = time.monotonic()
    assert run_local(spec, store, cores=3).finished
    assert time.monotonic() - started < 1.5  # 6 activations of 0.3 s on 3 slots, not 1.8 s in a row


def test_split_map_filter_reduce(tmp_path: Path, store: ProvenanceStore) -> None:
    split = "{ echo 'ID;K;T2'; for k in 0 1 2; do echo \"%=ID%;$k;%=T2%\"; done; } > ERelation.txt"
    keep_k_below_2 = (
        r"if [ %=K% -lt 2 ]; then printf 'ID;K;T2\n%=ID%;%=K%;%=T2%\n'; "
        "else echo 'ID;K;T2'; fi > ERelation.txt"
    )
    total = "awk -F';' 'NR>1 {s+=$3; k=$2} END {print \"K;T2\"; print k\";\"s}' IAct3.hfrag > ERelation.txt"
    spec = workflow(
        tmp_path / "wf",
        act(
            "act1", "SPLIT_MAP", split, inp="IAct1", out="OAct1",
            fields=[("ID", "io"), ("T1", "i"), ("K", "o"), ("T2", "io")],
        ),
        act(
            "act2", "FILTER", keep_k_below_2, inp="IAct2", out="OAct2",
            fields=[("ID", "io"), ("K", "io"), ("T2", "io")], dependency="act1",
        ),
        act(
            "act3", "REDUCE", total, inp="IAct3", out="OAct3",
            fields=[("ID", "io"), ("K", "io"), ("T2", "io")], dependency="act2", operand="K",
        ),
    )  # fmt: skip
    summary = run_local(spec, store)
    assert summary.finished
    assert [(a.tag, a.activations, a.outputs) for a in summary.activities] == [
        ("act1", 3, 9),
        ("act2", 9, 6),
        ("act3", 2, 2),
    ]
    # K=0 and K=1 groups: sum of T2 over IDs 1..3 (10+20+30); ID comes from the group's first tuple
    assert sorted(rows(store, spec, "SELECT k, t2, id FROM oact3")) == [(0.0, 60.0, 1.0), (1.0, 60.0, 1.0)]
    # a REDUCE output's ik is the smallest ik of its group
    assert rows(
        store,
        spec,
        "SELECT count(*) FROM oact3 o WHERE o.ik = (SELECT min(i.ik) FROM iact3 i WHERE i.k = o.k)",
    ) == [(2,)]


def test_query_activity_between_programs(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = workflow(
        tmp_path / "wf",
        act("act1", "MAP", DOUBLE, inp="IAct1", out="OAct1",
            fields=[("ID", "io"), ("T1", "i"), ("T2", "io")]),
        act(
            "act2", "MR_QUERY", "SELECT %=KEY%, ID, T2 FROM iact2 WHERE T2 > 30 AND ewkfid = %=EWKFID%",
            inp="IAct2", out="OAct2", fields=[("ID", "io"), ("T2", "io")], dependency="act1",
        ),
        act("act3", "MAP", DOUBLE, inp="IAct3", out="OAct3",
            fields=[("ID", "io"), ("T2", "io")], dependency="act2"),
    )  # fmt: skip
    summary = run_local(spec, store)
    assert summary.finished
    assert [(a.tag, a.activations, a.outputs) for a in summary.activities] == [
        ("act1", 3, 3),
        ("act2", 0, 2),
        ("act3", 2, 2),
    ]
    # act1 doubles T2 (20 → 40, 30 → 60), the query keeps T2 > 30, act3 doubles again
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact3")) == [(2.0, 80.0), (3.0, 120.0)]


def test_an_activity_with_no_input_tuples_finishes(tmp_path: Path, store: ProvenanceStore) -> None:
    drop_all = "echo 'ID;T2' > ERelation.txt"
    spec = workflow(
        tmp_path / "wf",
        act(
            "act1",
            "FILTER",
            drop_all,
            inp="IAct1",
            out="OAct1",
            fields=[("ID", "io"), ("T1", "i"), ("T2", "io")],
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
    summary = run_local(spec, store)
    assert summary.finished
    assert [(a.tag, a.status, a.activations, a.outputs) for a in summary.activities] == [
        ("act1", Status.FINISHED, 3, 0),
        ("act2", Status.FINISHED, 0, 0),
    ]


# -- failures -------------------------------------------------------------------------------------
# succeeds on attempt number T1 (a counter file per ID in the experiment directory)
FLAKY = (
    "n=$(cat %=EXPDIR%count_%=ID% 2>/dev/null || echo 0); n=$((n + 1)); echo $n > %=EXPDIR%count_%=ID%; "
    "echo attempt $n >&2; if [ $n -ge %=T1% ]; then " + DOUBLE + "; fi"
)


def flaky(folder: Path, dataset: str, execution: str) -> WorkflowSpec:
    return workflow(
        folder,
        act("act1", "MAP", FLAKY, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T1", "i"), ("T2", "io")]),
        act(
            "act2",
            "MAP",
            DOUBLE,
            inp="IAct2",
            out="OAct2",
            fields=[("ID", "io"), ("T2", "io")],
            dependency="act1",
        ),
        dataset=dataset,
        execution=execution,
    )


def test_failed_activations_are_retried_up_to_max_failure(tmp_path: Path, store: ProvenanceStore) -> None:
    # ID 1 succeeds at once, ID 2 on its 3rd attempt, ID 3 never
    spec = flaky(
        tmp_path / "wf", "ID;T1;T2\n1;1;10\n2;3;20\n3;99;30\n", 'execmodel="DYN_FAF" max_failure="3"'
    )
    summary = run_local(spec, store)
    assert summary.finished and summary.failed_activations == 1
    act1 = summary.activities[0]
    assert (act1.status, act1.finished, act1.failed, act1.outputs) == (Status.FINISHED, 2, 1, 2)
    states = rows(
        store, spec, "SELECT a.status, a.failure_tries, a.terr FROM public.eactivation a ORDER BY taskid"
    )
    assert states[:3] == [
        ("FINISHED", 0, "attempt 1\n"),
        ("FINISHED", 2, "attempt 3\n"),
        ("FINISHED_WITH_ERROR", 3, "attempt 3\n"),
    ]
    attempts = rows(
        store, spec,
        "SELECT taskid, attempt, outcome, error FROM public.eactivation_attempt "
        "WHERE taskid <= 3 ORDER BY taskid, attempt",
    )  # fmt: skip
    assert [a[:3] for a in attempts] == [
        (1, 1, "succeeded"),
        (2, 1, "failed"), (2, 2, "failed"), (2, 3, "succeeded"),
        (3, 1, "failed"), (3, 2, "failed"), (3, 3, "failed"),
    ]  # fmt: skip
    assert attempts[-1][3] == "extract: ERelation.txt was not written"
    # the workflow goes on with the tuples that were produced
    assert sorted(rows(store, spec, "SELECT id FROM oact2")) == [(1.0,), (2.0,)]


def test_max_failure_one_means_a_single_attempt(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = flaky(tmp_path / "wf", "ID;T1;T2\n1;2;10\n", 'execmodel="DYN_FAF"')
    summary = run_local(spec, store)
    assert summary.failed_activations == 1
    assert rows(store, spec, "SELECT count(*) FROM public.eactivation_attempt") == [(1,)]


def test_user_interaction_stops_and_a_rerun_retries(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = flaky(
        tmp_path / "wf",
        "ID;T1;T2\n1;1;10\n2;3;20\n",
        'execmodel="DYN_FAF" max_failure="2" user_interaction="true"',
    )
    first = run_local(spec, store)
    assert first.aborted is not None and "act1 has 1 failed activation(s)" in first.aborted
    assert not first.finished
    assert [(a.tag, a.status) for a in first.activities] == [
        ("act1", Status.RUNNING),
        ("act2", Status.BLOCKED),
    ]
    # running again resumes: the failed activation gets new attempts (its 3rd succeeds)
    second = run_local(spec, store)
    assert second.resumed and second.finished and second.ewkfid == first.ewkfid
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact2")) == [(1.0, 40.0), (2.0, 80.0)]


# -- executions -----------------------------------------------------------------------------------
def test_resume_runs_interrupted_activations_again(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf")
    first = Coordinator(spec, store)
    first.open()
    claimed = first.claim("local", 0) + first.claim("local", 1)  # then the process dies
    assert [t.taskid for t in claimed] == [1, 2]
    events: list[Event] = []
    summary = run_local(spec, store, on_event=events.append)
    assert summary.resumed and summary.finished
    assert events[0].message.startswith("resuming execution wf-1 (id 1): 2 interrupted and 0 failed")
    assert rows(store, spec, "SELECT count(*), count(DISTINCT ik) FROM oact1") == [(3, 3)]
    attempts = rows(
        store, spec, "SELECT taskid, attempt, outcome FROM public.eactivation_attempt WHERE taskid <= 3"
    )
    assert sorted(attempts) == [(1, 1, "interrupted"), (1, 2, "succeeded"), (2, 1, "interrupted"),
                                (2, 2, "succeeded"), (3, 1, "succeeded")]  # fmt: skip


def test_a_finished_execution_is_not_run_again(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf")
    run_local(spec, store)
    again = run_local(spec, store)
    assert again.resumed and again.finished
    assert rows(store, spec, "SELECT count(*) FROM public.eactivation") == [(6,)]


def test_exec_tags_and_restart(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf")
    one = run_local(spec, store)
    two = run_local(spec, store, exec_tag="second")
    assert (one.ewkfid, two.ewkfid) == (1, 2)
    assert rows(store, spec, "SELECT ewkfid, count(*) FROM oact2 GROUP BY ewkfid ORDER BY ewkfid") == [
        (1, 3),
        (2, 3),
    ]
    three = run_local(spec, store, exec_tag="second", restart=True)
    assert three.ewkfid == 3 and not three.resumed
    assert rows(store, spec, "SELECT ewkfid, count(*) FROM oact2 GROUP BY ewkfid ORDER BY ewkfid") == [
        (1, 3),
        (3, 3),
    ]
    assert rows(store, spec, "SELECT ewkfid, tagexec FROM public.eworkflow ORDER BY ewkfid") == [
        (1, "wf-1"),
        (3, "second"),
    ]


def test_interrupting_a_run_leaves_it_resumable(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf")

    def interrupt(task: ActivationTask, result: ActivationResult) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_local(spec, store, on_result=interrupt)
    summary = run_local(spec, store)
    assert summary.resumed and summary.finished
    assert rows(store, spec, "SELECT count(*) FROM oact2") == [(3,)]


def test_cancel_stops_running_commands(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = workflow(
        tmp_path / "wf",
        act(
            "act1",
            "MAP",
            "sleep 30; " + DOUBLE,
            inp="IAct1",
            out="OAct1",
            fields=[("ID", "io"), ("T1", "i"), ("T2", "io")],
        ),
    )
    timer = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))  # Ctrl-C
    timer.start()
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        run_local(spec, store)
    assert time.monotonic() - started < 5


def test_static_model_gives_each_slot_its_share(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = workflow(
        tmp_path / "wf",
        act("act1", "MAP", DOUBLE, inp="IAct1", out="OAct1", fields=[("ID", "io"), ("T2", "io")]),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(7)),
        execution='execmodel="STA_FAF"',
    )
    coordinator = Coordinator(spec, store, slots_per_worker=2)
    coordinator.open()
    assert [len(coordinator.claim("local", s)) for s in range(4)] == [3, 3, 1, 0]
    assert run_local(spec, store, cores=2, exec_tag="sta").finished


def test_pipelined_models_run_first_activity_first_for_now(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf", execution='execmodel="DYN_FTF"')
    events: list[Event] = []
    assert run_local(spec, store, on_event=events.append).finished
    assert events[0].kind == "warning" and "pipelining is not implemented yet" in events[0].message


def test_late_and_duplicate_results_are_ignored(tmp_path: Path, store: ProvenanceStore) -> None:
    from scicumulus.runner import run_activation

    spec = chain(tmp_path / "wf")
    events: list[Event] = []
    coordinator = Coordinator(spec, store, on_event=events.append)
    coordinator.open()
    (task,) = coordinator.claim("local", 0)
    result = run_activation(task)
    coordinator.complete(result)
    coordinator.complete(result)
    assert events[-1].kind == "warning" and "ignored a late result of activation 1" in events[-1].message
    assert rows(store, spec, "SELECT count(*) FROM oact1") == [(1,)]


def test_a_missing_dataset_stops_the_execution(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = chain(tmp_path / "wf")
    (spec.expdir / "input.dataset").unlink()
    with pytest.raises(ExecutionError, match="activity act1: cannot read dataset"):
        run_local(spec, store)


def test_default_store_is_in_the_experiment_directory(tmp_path: Path) -> None:
    spec = chain(tmp_path / "wf")
    store = open_store(default_store_dir(spec))
    try:
        assert run_local(spec, store).finished
    finally:
        store.close()
    assert (spec.expdir / ".scicumulus" / "wf.db").exists()
