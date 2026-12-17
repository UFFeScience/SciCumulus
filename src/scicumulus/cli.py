"""The ``scicumulus`` command."""

from __future__ import annotations

import click

from scicumulus import __version__


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="scicumulus")
def main() -> None:
    """Run SciCumulus workflows and query their provenance."""
