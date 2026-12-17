from pathlib import Path

from click.testing import CliRunner

from scicumulus import __version__
from scicumulus.cli import main
from scicumulus.spec import read_spec
from tests.conftest import EXAMPLES


def test_version() -> None:
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_convert_writes_a_clean_file(tmp_path: Path) -> None:
    out = tmp_path / "SciCumulus.xml"
    source = EXAMPLES / "example_1" / "SciCumulus.xml"
    result = CliRunner().invoke(main, ["convert", str(source), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert "stray-quote:" in result.stderr
    converted = read_spec(out, strict=True)
    assert converted.repairs == []
    assert converted.workflow_dir == EXAMPLES / "example_1"


def test_convert_check_and_strict() -> None:
    source = str(EXAMPLES / "example_2" / "SciCumulus.xml")
    result = CliRunner().invoke(main, ["convert", "--check", source])
    assert result.exit_code == 0
    assert "example_2: act1 (SPLIT_MAP), act2 (MAP)" in result.stdout
    result = CliRunner().invoke(main, ["convert", "--strict", source])
    assert result.exit_code == 1
    assert "strict mode" in result.stderr


def test_convert_refuses_to_overwrite_the_original() -> None:
    source = str(EXAMPLES / "workflow_1" / "SciCumulus.xml")
    result = CliRunner().invoke(main, ["convert", source, "-o", source])
    assert result.exit_code == 1
    assert "refusing to overwrite" in result.stderr


def test_setup_registers_reuses_and_deletes(tmp_path: Path) -> None:
    source = str(EXAMPLES / "example_3" / "SciCumulus.xml")
    db = str(tmp_path / "db")
    runner = CliRunner()
    first = runner.invoke(main, ["setup", "--db", db, source])
    assert first.exit_code == 0, first.output
    assert "registered example_3: 2 activities, 4 relation tables" in first.stdout
    assert "already registered" in runner.invoke(main, ["setup", "--db", db, source]).stdout
    assert "deleted example_3" in runner.invoke(main, ["setup", "--db", db, "--delete", source]).stdout
    assert "not registered" in runner.invoke(main, ["setup", "--db", db, "--delete", source]).stdout


def test_run_prints_a_summary_and_query_reads_the_output(tmp_path: Path) -> None:
    from tests.unit.test_scheduler import chain

    spec = chain(tmp_path / "wf")
    source = str(spec.source)
    result = CliRunner().invoke(main, ["run", source, "-v"])
    assert result.exit_code == 0, result.output
    assert "act1 (MAP): 3 input tuple(s), 3 activation(s)" in result.stderr
    assert "act1: activation 1 in " in result.stderr
    lines = result.stdout.splitlines()
    assert lines[0].startswith("wf: execution wf-1 (id 1) finished in ")
    assert lines[1].split() == [
        "activity",
        "operator",
        "status",
        "activations",
        "finished",
        "failed",
        "output",
    ]
    assert lines[2].split() == ["act1", "MAP", "FINISHED", "3", "3", "0", "3", "tuple(s)", "in", "OAct1"]
    assert lines[-1] == f"provenance: {spec.expdir / '.scicumulus'}"
    result = CliRunner().invoke(main, ["query", source, "SELECT id, t2 FROM oact2 ORDER BY id"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "id;t2\n1;40\n2;80\n3;120\n"
    # running again resumes the finished execution and does nothing
    result = CliRunner().invoke(main, ["run", source, "-q"])
    assert result.exit_code == 0 and result.stderr == ""


def test_run_exit_status_when_activations_fail(tmp_path: Path) -> None:
    from tests.unit.test_scheduler import chain

    spec = chain(tmp_path / "wf", second="exit 1")
    result = CliRunner().invoke(main, ["run", str(spec.source), "-q"])
    assert result.exit_code == 3
    assert "act2      MAP       FINISHED  3            0         3       0 tuple(s) in OAct2" in result.stdout


def test_run_reports_execution_errors(tmp_path: Path) -> None:
    from tests.unit.test_scheduler import chain

    spec = chain(tmp_path / "wf")
    (spec.expdir / "input.dataset").write_text("ID;T1;T2\n1;1;x\n")
    result = CliRunner().invoke(main, ["run", str(spec.source)])
    assert result.exit_code == 1
    assert "line 2: field T2 is a float, but the value is 'x'" in result.stderr


def test_query_is_read_only(tmp_path: Path) -> None:
    from tests.unit.test_scheduler import chain

    spec = chain(tmp_path / "wf")
    CliRunner().invoke(main, ["run", str(spec.source), "-q"])
    result = CliRunner().invoke(main, ["query", str(spec.source), "DELETE FROM oact2"])
    assert result.exit_code == 1 and "readonly" in result.stderr
