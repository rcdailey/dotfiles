"""Root group class: reports failures and shows full help on usage errors."""

from __future__ import annotations

import click

from dependency_prs._errors import GhError


class HelpfulGroup(click.Group):
    """Click group that reports command failures.

    A GhError prints ``error: <message>`` and exits 1, so commands raise it instead of handling
    errors themselves. Usage errors print the failing command's help and exit 2.
    """

    def invoke(self, ctx: click.Context) -> None:
        try:
            return super().invoke(ctx)
        except GhError as exc:
            click.echo(f"error: {exc}", err=True)
            raise SystemExit(1) from None
        except click.UsageError as exc:
            click.echo(exc.format_message(), err=True)
            if exc.ctx is not None:
                click.echo("", err=True)
                click.echo(exc.ctx.get_help(), err=True)
            raise SystemExit(exc.exit_code) from None
