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
