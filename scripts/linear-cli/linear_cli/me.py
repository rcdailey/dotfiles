"""Show the authenticated user's profile."""

from __future__ import annotations

import click

from linear_cli._graphql import execute
from linear_cli._queries import VIEWER_QUERY


@click.command()
def cli() -> None:
    """Print the authenticated user's info."""
    data = execute(VIEWER_QUERY)
    user = data.get("viewer") or {}
    click.echo(f"id:           {user.get('id')}")
    click.echo(f"name:         {user.get('name')}")
    click.echo(f"display name: {user.get('displayName')}")
    click.echo(f"email:        {user.get('email')}")
    click.echo(f"active:       {bool(user.get('active', True))}")
