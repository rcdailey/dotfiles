"""Root CLI group."""

from __future__ import annotations

import click

from linear_cli._click import RecursiveHelpGroup
lazy from linear_cli import (
    api,
    auth,
    comment,
    cycle,
    document,
    download,
    issue,
    label,
    link,
    me,
    milestone,
    project,
    project_update,
    relation,
    state,
    team,
)


@click.group(
    cls=RecursiveHelpGroup,
    context_settings={"help_option_names": ["-h", "--help"]},
    lazy_commands={
        "api": lambda: api.cli,
        "auth": lambda: auth.cli,
        "comment": lambda: comment.cli,
        "cycle": lambda: cycle.cli,
        "document": lambda: document.cli,
        "download": lambda: download.cli,
        "issue": lambda: issue.cli,
        "label": lambda: label.cli,
        "link": lambda: link.cli,
        "me": lambda: me.cli,
        "milestone": lambda: milestone.cli,
        "project": lambda: project.cli,
        "project-update": lambda: project_update.cli,
        "relation": lambda: relation.cli,
        "state": lambda: state.cli,
        "team": lambda: team.cli,
    },
)
@click.version_option(version=__import__("linear_cli").__version__, prog_name="linear-cli")
def cli() -> None:
    """LLM-optimized Linear project management CLI."""
