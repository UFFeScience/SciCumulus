"""The ``scicumulus`` command."""

from __future__ import annotations

from pathlib import Path

import click

from scicumulus import __version__
from scicumulus.spec import SpecError, read_spec, write_spec


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="scicumulus")
def main() -> None:
    """Run SciCumulus workflows and query their provenance."""


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write the converted file here instead of to standard output.",
)
@click.option("--strict", is_flag=True, help="Fail on legacy faults instead of repairing them.")
@click.option("--check", is_flag=True, help="Only read the file and report what was repaired.")
def convert(source: Path, output: Path | None, strict: bool, check: bool) -> None:
    """Convert a legacy SciCumulus.xml into a clean file in the same format.

    Known faults of the original files (placeholders, a stray quote, unnamed dependent
    relations, dataset names in the wrong case) are repaired and listed on standard error.
    """
    try:
        spec = read_spec(source, strict=strict)
    except SpecError as e:
        raise click.ClickException(str(e)) from e
    for repair in spec.repairs:
        click.echo(f"{repair.code}: {repair.message}", err=True)
    if check:
        activities = ", ".join(f"{a.tag} ({a.operator})" for a in spec.conceptual.activities)
        click.echo(f"{spec.conceptual.tag}: {activities}; {len(spec.repairs)} repair(s) or default(s)")
        return
    if output is not None and output.resolve() == source.resolve():
        raise click.ClickException("refusing to overwrite the original file; choose another output")
    text = write_spec(spec, output)
    if output is None:
        click.echo(text, nl=False)
    else:
        output.write_text(text, encoding="utf-8")
        click.echo(f"wrote {output}", err=True)
