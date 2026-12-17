"""Activation generation for each operator, and the tasks sent to workers."""

from pathlib import Path

import pytest

from scicumulus.engine.planning import InputTuple, build_task, plan_activations
from scicumulus.model import FieldType, FileOperation, Operator
from scicumulus.runner import FileField, OutputField
from scicumulus.spec import parse_spec, read_spec
from tests.conftest import EXAMPLES


def tuples(*rows: tuple[int, float, float, float]) -> list[InputTuple]:
    return [InputTuple(ik, {"id": i, "t1": t1, "t2": t2}) for ik, i, t1, t2 in rows]


@pytest.mark.parametrize("name", ["example_1", "example_2", "example_3"])
def test_one_activation_per_tuple_in_ik_order(name: str, tmp_path: Path) -> None:
    act1 = read_spec(EXAMPLES / name / "SciCumulus.xml").conceptual.activities[0]
    planned = plan_activations(act1, tuples((3, 2, 0, 0), (1, 0, 0, 0), (2, 1, 0, 0)), tmp_path)
    assert [(p.number, p.workspace, p.keys, p.fragment) for p in planned] == [
        (0, tmp_path / "act1" / "0", [1], None),
        (1, tmp_path / "act1" / "1", [2], None),
        (2, tmp_path / "act1" / "2", [3], None),
    ]


def test_reduce_groups_by_operand_and_writes_fragments(tmp_path: Path) -> None:
    act1 = read_spec(EXAMPLES / "example_5" / "SciCumulus.xml").conceptual.activities[0]
    data = tuples(
        (1, 0, 6000, 3400), (2, 1, 6000, 2300), (3, 2, 3000, 9000),
        (4, 3, 3000, 3400), (5, 4, 2000, 2300), (6, 5, 2000, 9000),
    )  # fmt: skip
    planned = plan_activations(act1, data, tmp_path)
    assert [(p.number, p.keys, p.first_key, p.last_key) for p in planned] == [
        (0, [5, 6], 5, 6),
        (1, [3, 4], 3, 4),
        (2, [1, 2], 1, 2),
    ]
    # the name keeps its case: Reduce.jar opens IMod1Act1.hfrag
    assert planned[0].fragment == ("IMod1Act1.hfrag", "ID;T1;T2\n4;2000;2300\n5;2000;9000\n")
    assert planned[2].fragment == ("IMod1Act1.hfrag", "ID;T1;T2\n0;6000;3400\n1;6000;2300\n")


def test_reduce_with_two_operands_and_nulls(tmp_path: Path) -> None:
    source = EXAMPLES / "example_5" / "SciCumulus.xml"
    act1 = parse_spec(
        source.read_text().replace('operand="T1"', 'operand="T1,T2"'), source=source
    ).conceptual.activities[0]
    data = [
        InputTuple(1, {"id": 0.0, "t1": 1.0, "t2": 5.0}),
        InputTuple(2, {"id": 1.0, "t1": None, "t2": 5.0}),
        InputTuple(3, {"id": 2.0, "t1": 1.0, "t2": 5.0}),
        InputTuple(4, {"id": 3.0, "t1": 1.0, "t2": 6.0}),
    ]
    planned = plan_activations(act1, data, tmp_path)
    assert [p.keys for p in planned] == [[2], [1, 3], [4]]
    assert planned[0].fragment is not None and planned[0].fragment[1] == "ID;T1;T2\n1;;5\n"


def test_query_activities_have_no_activations(tmp_path: Path) -> None:
    act1 = read_spec(EXAMPLES / "example_4" / "SciCumulus.xml").conceptual.activities[0]
    with pytest.raises(ValueError, match="run SQL"):
        plan_activations(act1, [], tmp_path)


def test_build_task() -> None:
    spec = read_spec(EXAMPLES / "workflow_1" / "SciCumulus.xml")
    act1 = spec.conceptual.activities[0]
    task = build_task(
        spec, act1, 7, spec.expdir / "act1" / "6", InputTuple(7, {"id": 3.0, "t1": 0.0, "t2": 500.0})
    )
    assert task.taskid == 7
    assert task.operator is Operator.MAP
    assert task.command == "./experiment.cmd"
    assert task.template == "%=WFDIR%/template"
    assert task.workflow_dir == str(EXAMPLES / "workflow_1")
    assert task.experiment_dir == str(EXAMPLES / "workflow_1" / "exp")
    assert task.input_key == 7
    assert task.input_values == {"ID": "3", "T1": "0", "T2": "500"}
    assert task.output_fields == [OutputField("ID", FieldType.FLOAT), OutputField("T2", FieldType.FLOAT)]
    assert task.files == []
    assert task.fail_on_nonzero_exit is False


def test_build_task_with_file_fields(tmp_path: Path) -> None:
    source = EXAMPLES / "example_1" / "SciCumulus.xml"
    text = source.read_text().replace(
        '<field name="T1" type="float" input="IMod1Act1" decimalplaces="0"/>',
        '<field name="T1" type="float" input="IMod1Act1" decimalplaces="0"/>'
        '<field name="DATA" type="file" input="IMod1Act1" operation="COPY" instrumented="true"/>'
        '<field name="PLOT" type="file" output="OMod1Act1"/>',
    )
    spec = parse_spec(text, source=source)
    act1 = spec.conceptual.activities[0]
    first = InputTuple(1, {"id": 0.0, "t1": 1.0, "t2": 2.0, "data": "in/a.txt"})
    task = build_task(spec, act1, 1, tmp_path, first)
    assert task.files == [
        FileField("DATA", FileOperation.COPY, True, str(spec.expdir / "in" / "a.txt")),
        FileField("PLOT", FileOperation.MOVE, False, None),
    ]
    assert task.input_values["DATA"] == "in/a.txt"
