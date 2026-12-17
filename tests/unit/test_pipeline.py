"""FTF models: a MAP after a MAP gets each tuple as soon as it is produced (pipelining)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from scicumulus.engine.coordinator import Coordinator, Event, pipeline_links
from scicumulus.engine.local import run_local
from scicumulus.model import ExecModel, WorkflowSpec
from scicumulus.provenance import ProvenanceStore
from tests.unit.test_scheduler import DOUBLE, act, rows, workflow

FIELDS = [("ID", "io"), ("T2", "io")]
SLOW_4 = "[ %=ID% = 4 ] && sleep 2; " + DOUBLE  # the last tuple of act1 takes long


def three_maps(
    folder: Path, model: str, first: str = SLOW_4, n: int = 4, max_failure: int = 1
) -> WorkflowSpec:
    return workflow(
        folder,
        act("act1", "MAP", first, inp="IAct1", out="OAct1", fields=FIELDS),
        act("act2", "MAP", DOUBLE, inp="IAct2", out="OAct2", fields=FIELDS, dependency="act1"),
        act("act3", "MAP", DOUBLE, inp="IAct3", out="OAct3", fields=FIELDS, dependency="act2"),
        dataset="ID;T2\n" + "".join(f"{i};{i}\n" for i in range(1, n + 1)),
        execution=f'execmodel="{model}" max_failure="{max_failure}"',
    )


def as_time(value: Any) -> datetime:
    """A timestamp read back from either database, as naive UTC."""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    assert isinstance(moment, datetime)
    return moment if moment.tzinfo is None else moment.astimezone(UTC).replace(tzinfo=None)


def activity_times(store: ProvenanceStore, spec: WorkflowSpec) -> dict[str, tuple[str, datetime, datetime]]:
    sql = "SELECT tag, status, starttime, endtime FROM public.eactivity"
    return {tag: (status, as_time(start), as_time(end)) for tag, status, start, end in rows(store, spec, sql)}


def first_start(store: ProvenanceStore, spec: WorkflowSpec, tag: str) -> datetime:
    sql = (
        "SELECT min(a.starttime) FROM public.eactivation_attempt a JOIN public.eactivation e "
        f"ON a.taskid = e.taskid JOIN public.eactivity t ON e.actid = t.actid WHERE t.tag = '{tag}'"
    )
    return as_time(rows(store, spec, sql)[0][0])


def test_links_are_map_to_map_as_in_the_original(tmp_path: Path) -> None:
    def a(tag: str, op: str, dependency: str | None) -> str:
        inp = "IAct1" if dependency is None else f"I{tag}"
        return act(tag, op, DOUBLE, inp=inp, out=f"O{tag}", fields=FIELDS, dependency=dependency)

    spec = workflow(
        tmp_path / "wf",
        a("m1", "MAP", None),
        a("m2", "MAP", "m1"),  # the first MAP after m1: pipelined
        a("m3", "MAP", "m1"),  # a second one waits for m1 to finish
        a("m4", "MAP", "m2"),  # chains go on
        a("f1", "FILTER", "m1"),
        a("m5", "MAP", "f1"),  # after a FILTER: not pipelined
        execution='execmodel="DYN_FTF"',
    )
    assert pipeline_links(spec) == {"m1": "m2", "m2": "m4"}


@pytest.mark.parametrize("model", ["DYN_FTF", "STA_FTF"])
def test_tuples_go_through_the_pipeline_before_the_first_activity_ends(
    tmp_path: Path, store: ProvenanceStore, model: str
) -> None:
    spec = three_maps(tmp_path / "wf", model)
    summary = run_local(spec, store, cores=2)
    assert summary.finished and summary.failed_activations == 0
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact3")) == [(float(i), 8.0 * i) for i in range(1, 5)]
    times = activity_times(store, spec)
    assert {tag: status for tag, (status, _, _) in times.items()} == {
        "act1": "FINISHED", "act2": "FINISHED", "act3": "FINISHED"
    }  # fmt: skip
    act1_end = times["act1"][2]
    assert first_start(store, spec, "act2") < act1_end
    assert first_start(store, spec, "act3") < act1_end  # tuple 1 was through before tuple 4 was done
    # numbered in the order the tuples arrived, as FAF numbers them (by ok)
    workspaces = rows(
        store, spec, "SELECT e.workspace, k.iik FROM public.eactivation e JOIN public.ekeyspace k "
        "ON e.taskid = k.taskid AND k.relationtype = 'INPUT' JOIN public.eactivity t ON e.actid = t.actid "
        "WHERE t.tag = 'act2'",
    )  # fmt: skip
    by_key = sorted(workspaces, key=lambda w: w[1])
    assert [Path(w).name for w, _ in by_key] == ["0", "1", "2", "3"]


def test_first_activity_first_waits_for_the_whole_activity(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = three_maps(tmp_path / "wf", "DYN_FAF")
    assert run_local(spec, store, cores=2).finished
    assert first_start(store, spec, "act2") >= activity_times(store, spec)["act1"][2]


def test_failed_tuples_do_not_flow_on(tmp_path: Path, store: ProvenanceStore) -> None:
    """Tuple 2 always fails; tuple 3 fails once and then flows on."""
    first = "[ %=ID% = 2 ] && exit 1; [ %=ID% = 3 ] && [ ! -e tried ] && { touch tried; exit 1; }; " + DOUBLE
    spec = three_maps(tmp_path / "wf", "DYN_FTF", first=first, max_failure=2)
    summary = run_local(spec, store, cores=2)
    assert summary.finished and summary.failed_activations == 1
    assert sorted(rows(store, spec, "SELECT id FROM oact3")) == [(1.0,), (3.0,), (4.0,)]
    assert activation_counts(store, spec) == [("act1", 4), ("act2", 3), ("act3", 3)]


def test_a_resumed_pipeline_does_not_plan_tuples_twice(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = three_maps(tmp_path / "wf", "DYN_FTF", first=DOUBLE)
    from scicumulus.runner import run_activation

    first = Coordinator(spec, store)
    first.open()
    assert first.acts["act2"].status.value == "PIPELINED"
    (task,) = first.claim("w", 0)
    assert first.complete(run_activation(task))
    (task,) = first.claim("w", 0)
    assert task.activity == "act2"  # the tuple goes on before act1's next one
    # the coordinator stops here (a crash): act2 has one activation, which was running
    summary = run_local(spec, store, cores=2)
    assert summary.resumed and summary.finished and summary.failed_activations == 0
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact3")) == [(float(i), 8.0 * i) for i in range(1, 5)]
    assert activation_counts(store, spec) == [("act1", 4), ("act2", 4), ("act3", 4)]


def test_an_empty_first_activity_finishes_the_pipeline(tmp_path: Path, store: ProvenanceStore) -> None:
    spec = three_maps(tmp_path / "wf", "DYN_FTF", n=0)
    summary = run_local(spec, store, cores=1)
    assert summary.finished
    assert [(a.tag, a.status.value, a.activations) for a in summary.activities] == [
        ("act1", "FINISHED", 0), ("act2", "FINISHED", 0), ("act3", "FINISHED", 0)
    ]  # fmt: skip


def stop_after_one_tuple(spec: WorkflowSpec, store: ProvenanceStore) -> None:
    """Run act1's first activation and stop, as a coordinator that crashed would."""
    from scicumulus.runner import run_activation

    coordinator = Coordinator(spec, store)
    coordinator.open()
    (task,) = coordinator.claim("w", 0)
    assert task.activity == "act1" and coordinator.complete(run_activation(task))


COUNTS = (
    "SELECT t.tag, count(*) FROM public.eactivation e JOIN public.eactivity t ON e.actid = t.actid "
    "GROUP BY t.tag"
)


def activation_counts(store: ProvenanceStore, spec: WorkflowSpec) -> list[tuple[str, int]]:
    return sorted(rows(store, spec, COUNTS))


def test_resuming_with_a_faf_model_keeps_feeding_a_pipelined_activity(
    tmp_path: Path, store: ProvenanceStore
) -> None:
    spec = three_maps(tmp_path / "wf", "DYN_FTF", first=DOUBLE)
    stop_after_one_tuple(spec, store)
    spec.execution.exec_model = ExecModel.DYN_FAF
    summary = run_local(spec, store, cores=2)
    assert summary.resumed and summary.finished and summary.failed_activations == 0
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact3")) == [(float(i), 8.0 * i) for i in range(1, 5)]
    assert activation_counts(store, spec) == [("act1", 4), ("act2", 4), ("act3", 4)]


def test_resuming_with_an_ftf_model_hands_on_what_was_produced(
    tmp_path: Path, store: ProvenanceStore
) -> None:
    spec = three_maps(tmp_path / "wf", "DYN_FAF", first=DOUBLE)
    stop_after_one_tuple(spec, store)
    spec.execution.exec_model = ExecModel.DYN_FTF
    events: list[Event] = []
    summary = run_local(spec, store, cores=2, on_event=events.append)
    assert summary.resumed and summary.finished and summary.failed_activations == 0
    assert any(
        e.activity == "act2" and e.message.endswith("as they are produced (1 already)") for e in events
    )
    assert sorted(rows(store, spec, "SELECT id, t2 FROM oact3")) == [(float(i), 8.0 * i) for i in range(1, 5)]
    assert activation_counts(store, spec) == [("act1", 4), ("act2", 4), ("act3", 4)]
