"""The examples' own programs (Sleep.jar, SplitMap.jar, Filter.jar, Reduce.jar) through the runner."""

from pathlib import Path

import pytest

from scicumulus.engine.planning import InputTuple, build_task, plan_activations
from scicumulus.runner import run_activation
from scicumulus.spec import read_spec
from tests.conftest import EXAMPLES

pytestmark = [pytest.mark.java, pytest.mark.usefixtures("java_on_path")]


def first_task(name: str, values: dict[str, float], tmp_path: Path, activity: int = 0):
    spec = read_spec(EXAMPLES / name / "SciCumulus.xml")
    act = spec.conceptual.activities[activity]
    return build_task(spec, act, 1, tmp_path / "ws", InputTuple(1, values))


def test_map_with_sleep_jar(tmp_path: Path) -> None:
    result = run_activation(first_task("example_1", {"id": 1.0, "t1": 45.0, "t2": 23.0}, tmp_path))
    assert result.succeeded, (result.error, result.stderr)
    assert result.tuples == [["1", "23"]]
    assert "Sleep.jar ID=1 T2=23" in result.command_line


def test_split_map_with_split_map_jar(tmp_path: Path) -> None:
    result = run_activation(first_task("example_2", {"id": 0.0, "t1": 12.0, "t2": 34.0}, tmp_path))
    assert result.succeeded, result.error
    assert result.tuples == [[str(i), "34"] for i in range(10)]


@pytest.mark.parametrize(("t1", "kept"), [(2000.0, True), (2500.0, True), (3000.0, False)])
def test_filter_with_filter_jar(tmp_path: Path, t1: float, kept: bool) -> None:
    result = run_activation(first_task("example_3", {"id": 1.0, "t1": t1, "t2": t1 + 1}, tmp_path))
    assert result.succeeded, result.error
    assert result.tuples == ([["1", f"{t1:g}", f"{t1 + 1:g}"]] if kept else [])


def test_reduce_with_reduce_jar(tmp_path: Path) -> None:
    spec = read_spec(EXAMPLES / "example_5" / "SciCumulus.xml")
    act1 = spec.conceptual.activities[0]
    rows = [
        InputTuple(5, {"id": 4.0, "t1": 2000.0, "t2": 2300.0}),
        InputTuple(6, {"id": 5.0, "t1": 2000.0, "t2": 9000.0}),
    ]
    (planned,) = plan_activations(act1, rows, tmp_path)
    assert planned.fragment is not None
    planned.workspace.mkdir(parents=True)
    (planned.workspace / planned.fragment[0]).write_text(planned.fragment[1])
    result = run_activation(build_task(spec, act1, 1, planned.workspace, rows[0]))
    assert result.succeeded, result.error
    assert result.tuples == [["4", "11300"]]


def test_workflow_1_template_and_its_failure_hook(tmp_path: Path) -> None:
    ok = run_activation(first_task("workflow_1", {"id": 3.0, "t1": 0.0, "t2": 50.0}, tmp_path / "a"))
    assert ok.succeeded, (ok.error, ok.stderr)
    assert ok.command_line == "./experiment.cmd"
    assert ok.tuples == [["3", "50"]]
    assert (
        (tmp_path / "a" / "ws" / "experiment.cmd")
        .read_text()
        .startswith(f"java -jar {EXAMPLES / 'workflow_1'}/bin/Sleep.jar ID=3 T2=50")
    )
    failed = run_activation(first_task("workflow_1", {"id": 3.0, "t1": 0.0, "t2": 123.0}, tmp_path / "b"))
    assert not failed.succeeded
    assert failed.exit_status == 124
    assert failed.stdout.startswith("Error!!!!")
    assert failed.error == "extract: ERelation.txt is empty"
