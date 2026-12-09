"""Root CLI group."""

from __future__ import annotations

import click

from dependency_prs import list as list_command
from dependency_prs import merge
from dependency_prs._click import HelpfulGroup
from dependency_prs._gh import check_deps


@click.group(cls=HelpfulGroup, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=__import__("dependency_prs").__version__, prog_name="dependency-prs")
def cli() -> None:
    """List, approve, and merge Renovate and Dependabot PRs."""
    check_deps()


cli.add_command(list_command.cli, "list")
cli.add_command(merge.cli, "merge")
