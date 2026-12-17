"""The reader on the six original workflow files, which are kept unchanged in examples/."""

from pathlib import Path

import pytest

from scicumulus.model import ExecModel, FieldType, Operator, RelationType
from scicumulus.spec import SpecError, parse_spec, read_spec, write_spec
from tests.conftest import EXAMPLE_NAMES, EXAMPLES

LEGACY = {"stray-quote", "placeholder-workflow-dir", "placeholder-database", "unnamed-dependent-input"}
EXPECTED_REPAIRS = {
    "example_1": LEGACY | {"placeholder-template", "default-max-failure", "dataset-name-case"},
    "example_2": LEGACY,
    "example_3": LEGACY,
    "example_4": LEGACY,
    "example_5": LEGACY | {"default-max-failure", "dataset-name-case"},
    "workflow_1": {"ignored-binary", "missing-workflow-dir"},
}
OPERATORS = {
    "example_1": Operator.MAP,
    "example_2": Operator.SPLIT_MAP,
    "example_3": Operator.FILTER,
    "example_4": Operator.MR_QUERY,
    "example_5": Operator.REDUCE,
    "workflow_1": Operator.MAP,
}


def xml(name: str) -> Path:
    return EXAMPLES / name / "SciCumulus.xml"


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_reads_original_file(name: str) -> None:
    spec = read_spec(xml(name))
    assert {r.code for r in spec.repairs} == EXPECTED_REPAIRS[name]
    assert spec.workflow_dir == EXAMPLES / name
    assert spec.expdir == EXAMPLES / name / "exp"
    assert spec.execution.exec_model is ExecModel.DYN_FAF
    act1, act2 = spec.conceptual.activities
    assert (act1.operator, act2.operator) == (OPERATORS[name], Operator.MAP)
    # act2 reads act1's output: a dependent input relation with act1's output fields
    (dep,) = act2.inputs
    assert dep.dependency == "act1"
    assert [f.key for f in act2.fields_of(dep)] == [f.key for f in act1.fields_of(act1.outputs[0])]
    # every dataset named in the file exists under that exact name
    for filename in spec.execution.input_files.values():
        assert (spec.expdir / filename).name in {p.name for p in spec.expdir.iterdir()}


def test_example_1_details() -> None:
    spec = read_spec(xml("example_1"))
    assert spec.conceptual.tag == "example_1"
    assert spec.execution.exec_tag == "example_1"
    assert spec.execution.cores == 3
    assert spec.execution.max_failure == 1
    assert spec.execution.reliability is None
    assert spec.database is None
    act1, act2 = spec.conceptual.activities
    assert act1.template is None
    assert act1.activation == "java -jar %=WFDIR%/bin/Sleep.jar ID=%=ID% T2=%=T2%"
    assert [r.name for r in act1.relations] == ["IMod1Act1", "OMod1Act1"]
    assert [f.name for f in act1.fields_of("IMod1Act1")] == ["ID", "T1", "T2"]
    assert [f.name for f in act1.fields_of("omod1act1")] == ["ID", "T2"]
    assert all(f.type is FieldType.FLOAT and f.decimal_places == 0 for f in act1.fields)
    assert [(r.name, r.type) for r in act2.relations] == [
        ("IMod1Act2", RelationType.INPUT),
        ("OMod1Act2", RelationType.OUTPUT),
    ]
    assert spec.execution.input_files == {"IMod1Act1": "Input.dataset"}


def test_example_3_unbound_field_joins_the_dependent_input() -> None:
    # act2 declares T1 with neither input nor output; it is one of act1's output fields
    act2 = read_spec(xml("example_3")).conceptual.activities[1]
    assert [f.name for f in act2.fields_of("IEx3Act2")] == ["ID", "T1", "T2"]
    assert [f.name for f in act2.fields_of("OEx3Act2")] == ["ID", "T2"]


def test_example_4_query_and_example_5_operand() -> None:
    act1 = read_spec(xml("example_4")).conceptual.activities[0]
    assert act1.activation.startswith("SELECT EWKFID, %=KEY%, ID, T2 FROM iex4act1")
    assert [f.name for f in act1.fields_of("IEx4Act1")] == ["ID", "T1", "T2", "F"]
    assert read_spec(xml("example_5")).conceptual.activities[0].operands == ["T1"]


def test_workflow_1_details() -> None:
    spec = read_spec(xml("workflow_1"))
    assert spec.conceptual.tag == "workflow-1"
    assert spec.schema == "workflow-1"
    assert spec.execution.exec_tag == "workflow_1-1"
    assert spec.execution.cores == 1
    assert (spec.execution.max_failure, spec.execution.reliability) == (5, 0.1)
    assert spec.database is not None and spec.database.port == 5432
    assert "chiron" not in repr(spec.database).split("password=")[1].split(",")[0]
    act1 = spec.conceptual.activities[0]
    assert act1.template == "%=WFDIR%/template"
    assert act1.activation == "./experiment.cmd"


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_converted_file_reads_back_identically_with_no_repairs(name: str, tmp_path: Path) -> None:
    spec = read_spec(xml(name))
    out = tmp_path / name / "SciCumulus.xml"
    out.parent.mkdir()
    out.write_text(write_spec(spec, out))
    again = read_spec(out, strict=True)
    assert again.repairs == []
    for part in ("conceptual", "execution", "workflow_dir", "database", "environment"):
        assert getattr(again, part) == getattr(spec, part), part


@pytest.mark.parametrize("name", ["example_1", "example_2", "example_3", "example_4", "example_5"])
def test_strict_mode_rejects_legacy_faults(name: str) -> None:
    with pytest.raises(SpecError, match="strict mode"):
        read_spec(xml(name), strict=True)


def test_workflow_dir_override() -> None:
    spec = read_spec(xml("workflow_1"), workflow_dir=EXAMPLES / "workflow_1")
    assert "missing-workflow-dir" not in {r.code for r in spec.repairs}


def test_writer_without_destination_keeps_an_absolute_workflow_dir() -> None:
    text = write_spec(read_spec(xml("example_2")))
    assert f'workflow_dir="{EXAMPLES / "example_2"}"' in text
    assert parse_spec(text).workflow_dir == EXAMPLES / "example_2"
