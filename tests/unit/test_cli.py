from click.testing import CliRunner

from scicumulus import __version__
from scicumulus.cli import main


def test_version() -> None:
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output
