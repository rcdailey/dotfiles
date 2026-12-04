"""Team listing and member commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, nested_nodes, paginate
from linear_cli._resolve import Batch

_TEAMS_QUERY = f"""
query Teams($first: Int, $after: String) {{
  teams(first: $first, after: $after) {{ {PAGE_INFO} nodes {{ id key name }} }}
}}
"""
_USER_FIELDS = "id name email active"


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Manage and inspect Linear teams."""


@cli.command("list")
def list_teams() -> None:
    """List all teams."""
    nodes = paginate(_TEAMS_QUERY, {"first": MAX_PAGE}, ["teams"])
    if not nodes:
        click.echo("no teams found")
        return
    for team in nodes:
        click.echo(f"{team.get('key')}  {team.get('name')}  ({team.get('id')})")


@cli.command("members")
@click.argument("team_key")
def members(team_key: str) -> None:
    """List members of a team (accepts team key, e.g. ENG)."""
    batch = Batch()
    get_team = batch.team_node(team_key, f"id members {{ {PAGE_INFO} nodes {{ {_USER_FIELDS} }} }}")
    batch.run()
    nodes = nested_nodes(get_team(), "team.members", _USER_FIELDS)
    if not nodes:
        click.echo("no members found")
        return
    for user in nodes:
        status = "active" if user.get("active", True) else "inactive"
        click.echo(f"{user.get('name')} <{user.get('email')}>  [{status}]  ({user.get('id')})")
