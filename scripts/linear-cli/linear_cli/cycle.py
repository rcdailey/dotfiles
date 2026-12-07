"""Cycle listing commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._graphql import PAGE_INFO, nested_nodes
from linear_cli._models import Cycle
from linear_cli._render import cycle_dates_text
from linear_cli._resolve import Batch

_CYCLE_FIELDS = "number name startsAt endsAt isActive isNext isFuture isPrevious"


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Inspect a team's cycles."""


@cli.command("list")
@click.option("--team", "team_key", required=True, help="Team key (e.g. ENG).")
def list_cycles(team_key: str) -> None:
    """List a team's cycles by number: active, next, upcoming, previous, or past."""
    batch = Batch()
    get_team = batch.team_node(
        team_key, f"id timezone cycles {{ {PAGE_INFO} nodes {{ {_CYCLE_FIELDS} }} }}"
    )
    batch.run()
    team = get_team()
    nodes = nested_nodes(team, "team.cycles", _CYCLE_FIELDS)
    if not nodes:
        click.echo("no cycles found")
        return
    for node in sorted(nodes, key=lambda n: n["number"]):
        cycle = Cycle.from_graphql({**node, "team": team})
        name = f"  {cycle.name}" if cycle.name else ""
        click.echo(f"{cycle.number}  [{_status(node)}]  {cycle_dates_text(cycle)}{name}")


def _status(node: dict) -> str:
    """Name a cycle's position relative to today; 'next' is the upcoming cycle closest to it."""
    for flag, status in (
        ("isActive", "active"),
        ("isNext", "next"),
        ("isFuture", "upcoming"),
        ("isPrevious", "previous"),
    ):
        if node.get(flag):
            return status
    return "past"
