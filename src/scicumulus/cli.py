"""The ``scicumulus`` command."""

from __future__ import annotations

from pathlib import Path

import click

from scicumulus import __version__
from scicumulus.model import WorkflowSpec
from scicumulus.provenance import DatabaseError, ProvenanceStore, default_store_dir, open_store
from scicumulus.spec import SpecError, read_spec, write_spec

DB_HELP = (
    "Provenance database: an SQLite store folder or a postgresql:// URL "
    "(default: .scicumulus in the experiment directory)."
)


def _read(source: Path, strict: bool = False) -> WorkflowSpec:
    try:
        spec = read_spec(source, strict=strict)
    except SpecError as e:
        raise click.ClickException(str(e)) from e
    for repair in spec.repairs:
        click.echo(f"{repair.code}: {repair.message}", err=True)
    return spec


def _store(spec: WorkflowSpec, db: str | None) -> ProvenanceStore:
    try:
        return open_store(db if db is not None else default_store_dir(spec))
    except DatabaseError as e:
        raise click.ClickException(str(e)) from e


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
    spec = _read(source, strict)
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


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--db", help=DB_HELP)
@click.option(
    "--delete", is_flag=True, help="Remove the workflow, all its executions and its relation tables."
)
def setup(source: Path, db: str | None, delete: bool) -> None:
    """Register a workflow in the provenance catalog and create its relation tables.

    'scicumulus run' does this by itself; use setup to prepare a database in advance,
    or with --delete to remove a workflow (the original SciCumulusSetup -i and -d).
    """
    spec = _read(source)
    store = _store(spec, db)
    try:
        if delete:
            found = store.delete_workflow(spec.schema)
            click.echo(f"{'deleted' if found else 'not registered:'} {spec.schema} in {store.location}")
            return
        registration = store.register_workflow(spec)
    except DatabaseError as e:
        raise click.ClickException(str(e)) from e
    finally:
        store.close()
    if registration.created:
        click.echo(
            f"registered {registration.tag}: {len(registration.actids)} activities, "
            f"{len(registration.relids)} relation tables in {store.location}"
        )
    elif registration.updated:
        click.echo(f"{registration.tag} was registered; updated {', '.join(registration.updated)}")
    else:
        click.echo(f"{registration.tag} is already registered in {store.location}")
