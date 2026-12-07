"""Issue commands: list, search, view, history, create, update, order, and remind."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli.issue import create, history, listing, order, remind, update, view


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Create, list, view, and update Linear issues."""


cli.add_command(listing.list_issues, "list")
cli.add_command(listing.search, "search")
cli.add_command(view.view, "view")
cli.add_command(history.history, "history")
cli.add_command(create.create, "create")
cli.add_command(update.update, "update")
cli.add_command(order.order, "order")
cli.add_command(remind.remind, "remind")
