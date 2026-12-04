"""Workflow state listing commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, nested_nodes, paginate
from linear_cli._resolve import Batch

_STATE_FIELDS = "id name type position"
_STATES_QUERY = f"""
query States($first: Int, $after: String) {{
  workflowStates(first: $first, after: $after) {{ {PAGE_INFO} nodes {{ {_STATE_FIELDS} }} }}
}}
"""


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Inspect Linear workflow states."""


def _team_states(team_key: str) -> list[dict]:
    """Return every workflow state of one team."""
    batch = Batch()
    get_team = batch.team_node(team_key, f"id states {{ {PAGE_INFO} nodes {{ {_STATE_FIELDS} }} }}")
    batch.run()
    return nested_nodes(get_team(), "team.states", _STATE_FIELDS)


@cli.command("list")
@click.option("--team", "team_key", default=None, help="Team key (e.g. ENG).")
def list_states(team_key: str | None) -> None:
    """List workflow states, optionally filtered by team."""
    nodes = (
        _team_states(team_key)
        if team_key
        else paginate(_STATES_QUERY, {"first": MAX_PAGE}, ["workflowStates"])
    )
    if not nodes:
        click.echo("no states found")
        return
    for state in sorted(nodes, key=lambda n: (n.get("type", ""), n.get("position", 0))):
        click.echo(f"{state.get('type'):12}  {state.get('name'):30}  ({state.get('id')})")
