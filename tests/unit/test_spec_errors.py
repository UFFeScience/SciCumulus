"""Invalid workflow files: each is rejected with a message that names what is wrong."""

from pathlib import Path

import pytest

from scicumulus.spec import SpecError, parse_spec

ACT2 = """
    <activity tag="act2" type="MAP" activation="echo">
      <relation reltype="Input" name="I2" dependency="act1"/>
      <relation reltype="Output" name="O2"/>
      <field name="ID" type="float" input="I2" output="O2"/>
    </activity>"""


def workflow(
    act1_type: str = "MAP",
    act1_extra: str = "",
    fields: str = '<field name="ID" type="float" input="I1" output="O1"/>',
    act2: str = ACT2,
    execution: str = '<relation name="I1" filename="in.dataset"/>',
    exec_attrs: str = 'max_failure="2"',
    exec_tag: str = "wf",
) -> str:
    return f"""<SciCumulus>
  <constraint workflow_exectag="run-1" cores="2"/>
  <workspace workflow_dir="."/>
  <conceptualWorkflow tag="wf">
    <activity tag="act1" type="{act1_type}" activation="echo" {act1_extra}>
      <relation reltype="Input" name="I1"/>
      <relation reltype="Output" name="O1"/>
      {fields}
    </activity>{act2}
  </conceptualWorkflow>
  <executionWorkflow tag="{exec_tag}" execmodel="DYN_FAF" expdir="%=WFDIR%/exp" {exec_attrs}>
    {execution}
  </executionWorkflow>
</SciCumulus>"""


def parse(text: str) -> None:
    parse_spec(text, source=Path("/nonexistent/SciCumulus.xml"), strict=True)


def test_valid_workflow_parses() -> None:
    spec = parse_spec(workflow(), source=Path("/x/SciCumulus.xml"), strict=True)
    assert spec.repairs == []
    assert spec.workflow_dir == Path("/x")
    assert spec.execution.max_failure == 2
    assert spec.execution.cores == 2


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (workflow(act1_type="SLICED_MAP"), "SLICED_MAP is not supported"),
        (workflow(act1_type="EVALUATE"), "EVALUATE is not supported"),
        (workflow(act1_type="JOIN"), "unknown type 'JOIN'"),
        (workflow(fields='<field name="ID" type="float" input="Nope" output="O1"/>'), "input relation Nope"),
        (workflow(fields='<field name="ID" type="float" input="O1" output="O1"/>'), "input relation O1"),
        (workflow(fields='<field name="ID" type="int" input="I1" output="O1"/>'), "type 'int'"),
        (workflow(fields='<field name="ik" type="float" input="I1" output="O1"/>'), "reserved"),
        (
            workflow(fields='<field name="my id" type="float" input="I1" output="O1"/>'),
            "not a valid identifier",
        ),
        (
            workflow(
                fields='<field name="ID" type="float" input="I1"/><field name="T" type="float" input="I1"/>'
            ),
            "relation O1 has no fields",
        ),
        (workflow(act1_type="REDUCE"), "REDUCE needs operand"),
        (workflow(act1_type="REDUCE", act1_extra='operand="T9"'), "operand T9 is not a field"),
        (
            workflow(act2=ACT2.replace('dependency="act1"', 'dependency="act9"')),
            "'act9', which is not an activity",
        ),
        (workflow(act2=ACT2.replace('name="O2"', 'name="O1"')), "declared by both act1 and act2"),
        (workflow(act2=ACT2.replace('tag="act2"', 'tag="act1"')), "two activities are tagged act1"),
        (workflow(execution=""), "I1 of activity act1 has no dataset"),
        (
            workflow(execution='<relation name="I2" filename="x"/>'),
            "'I2' of <executionWorkflow> is not an input",
        ),
        (workflow(exec_tag="other"), "does not match"),
        (workflow(exec_attrs='max_failure="0"'), "max_failure must be at least 1"),
        (workflow(exec_attrs='max_failure="x"'), "max_failure must be an integer"),
        (workflow(exec_attrs='reliability="2"'), "reliability must be between 0 and 1"),
        (workflow(exec_attrs='execmodel="FAST"').replace('execmodel="DYN_FAF" ', ""), "execmodel 'FAST'"),
        ("<Workflow/>", "root element is <Workflow>"),
        ("<SciCumulus><conceptualWorkflow", "not well-formed"),
    ],
)
def test_invalid_workflow(text: str, message: str) -> None:
    with pytest.raises(SpecError, match=message.replace("(", r"\(").replace(")", r"\)")):
        parse(text)


def test_cycle_is_rejected() -> None:
    act1_input = '<relation reltype="Input" name="I1" dependency="act2"/>'
    text = workflow(execution="").replace('<relation reltype="Input" name="I1"/>', act1_input)
    with pytest.raises(SpecError, match="cycle: act1 → act2 → act1"):
        parse(text)


def test_dependency_on_activity_with_two_outputs_is_rejected() -> None:
    text = workflow().replace(
        '<relation reltype="Output" name="O1"/>',
        '<relation reltype="Output" name="O1"/><relation reltype="Output" name="O1b"/>',
    )
    with pytest.raises(SpecError, match="exactly one output relation"):
        parse(text)


def test_doctype_and_entities_are_refused() -> None:
    evil = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>' + workflow()
    with pytest.raises(SpecError, match="forbidden XML construct"):
        parse(evil)


def test_stray_quote_is_repaired_only_outside_strict_mode() -> None:
    text = workflow().replace('workflow_dir="."', 'workflow_dir="."" ')
    with pytest.raises(SpecError, match="strict mode"):
        parse(text)
    spec = parse_spec(text, source=Path("/x/SciCumulus.xml"))
    assert [r.code for r in spec.repairs] == ["stray-quote"]


def test_named_dependent_input_without_fields_inherits_upstream_fields() -> None:
    act2 = ACT2.replace('input="I2" ', "")
    spec = parse_spec(workflow(act2=act2), source=Path("/x/SciCumulus.xml"))
    assert [r.code for r in spec.repairs] == ["dependent-input-fields"]
    assert [f.name for f in spec.conceptual.activities[1].fields_of("I2")] == ["ID"]


def test_dataset_name_case_is_repaired(tmp_path: Path) -> None:
    (tmp_path / "exp").mkdir()
    (tmp_path / "exp" / "In.dataset").write_text("ID\n1\n")
    text = workflow(execution='<relation name="I1" filename="in.dataset"/>')
    spec = parse_spec(text, source=tmp_path / "SciCumulus.xml")
    assert [r.code for r in spec.repairs] == ["dataset-name-case"]
    assert spec.execution.input_files == {"I1": "In.dataset"}


def test_cloud_settings_are_read_and_secrets_ignored() -> None:
    text = workflow().replace(
        '<constraint workflow_exectag="run-1" cores="2"/>',
        """<credentials access_key="AK" secret_access_key="SK"/>
        <environment cluster_name="c1" type="CLOUD_AMAZON"/>
        <constraint workflow_exectag="run-1" max_time="3600" max_financial_cost="12.5" alfa1="0.3"/>
        <machineTypes image="ami-1" user="root" password="pw">
          <vm type="m1.small" financial_cost="0.06" disk_space="160" ram="2" gflops="4.4"
              platform="linux" cores="1"/>
        </machineTypes>""",
    )
    spec = parse_spec(text, source=Path("/x/SciCumulus.xml"))
    assert spec.environment == "CLOUD_AMAZON"
    assert spec.execution.cores is None
    assert spec.cloud is not None
    assert spec.cloud.cluster_name == "c1"
    assert spec.cloud.limits == {"max_time": 3600.0, "max_financial_cost": 12.5, "alfa1": 0.3}
    assert [(v.type, v.cores, v.ram, v.gflops) for v in spec.cloud.vm_types] == [("m1.small", 1, 2, 4.4)]
    assert {r.code for r in spec.repairs} == {"ignored-credentials", "ignored-machine-password"}
    assert "SK" not in repr(spec) and "pw" not in repr(spec)
