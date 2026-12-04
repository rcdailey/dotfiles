"""Workflow state listing commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._errors import LinearError, die
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, nested_nodes, paginate
from linear_cli._models import State
from linear_cli._queries import STATE_FIELDS, STATES_QUERY
from linear_cli._resolve import Batch


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Inspect Linear workflow states."""


def _team_states(team_key: str) -> list[dict]:
    """Return every workflow state of one team."""
    batch = Batch()
    get_team = batch.team_node(team_key, f"id states {{ {PAGE_INFO} nodes {{ {STATE_FIELDS} }} }}")
    batch.run()
    return nested_nodes(get_team(), "team.states", STATE_FIELDS)


@cli.command("list")
@click.option("--team", "team_key", default=None, help="Team key (e.g. ENG).")
def list_states(team_key: str | None) -> None:
    """List workflow states, optionally filtered by team."""
    try:
        nodes = (
            _team_states(team_key)
            if team_key
            else paginate(STATES_QUERY, {"first": MAX_PAGE}, ["workflowStates"])
        )
    except LinearError as exc:
        die(str(exc))
    if not nodes:
        click.echo("no states found")
        return
    for node in sorted(nodes, key=lambda n: (n.get("type", ""), n.get("position", 0))):
        state = State.from_graphql(node)
        click.echo(f"{state.type:12}  {state.name:30}  ({state.id})")
