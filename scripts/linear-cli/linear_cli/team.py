"""Team listing and member commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._errors import LinearError, die
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, nested_nodes, paginate
from linear_cli._models import Team, User
from linear_cli._queries import TEAMS_QUERY, USER_FIELDS
from linear_cli._resolve import Batch


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Manage and inspect Linear teams."""


@cli.command("list")
def list_teams() -> None:
    """List all teams."""
    try:
        nodes = paginate(TEAMS_QUERY, {"first": MAX_PAGE}, ["teams"])
    except LinearError as exc:
        die(str(exc))

    if not nodes:
        click.echo("no teams found")
        return
    for node in nodes:
        team = Team.from_graphql(node)
        click.echo(f"{team.key}  {team.name}  ({team.id})")


@cli.command("members")
@click.argument("team_key")
def members(team_key: str) -> None:
    """List members of a team (accepts team key, e.g. ENG)."""
    batch = Batch()
    get_team = batch.team_node(team_key, f"id members {{ {PAGE_INFO} nodes {{ {USER_FIELDS} }} }}")
    batch.run()
    team = get_team()
    try:
        nodes = nested_nodes(team, "team.members", USER_FIELDS)
    except LinearError as exc:
        die(str(exc))
    if not nodes:
        click.echo("no members found")
        return
    for node in nodes:
        user = User.from_graphql(node)
        status = "active" if user.active else "inactive"
        click.echo(f"{user.name} <{user.email}>  [{status}]  ({user.id})")
