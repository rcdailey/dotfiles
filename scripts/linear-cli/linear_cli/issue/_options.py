"""Option help and value parsing shared by several issue commands."""

from __future__ import annotations

import click

from linear_cli._resolve import is_none

USER_HELP = "user name, email, UUID, or 'me'"
CYCLE_HELP = "'active', 'previous', or a cycle number"


def estimate_value(raw: str) -> float | None:
    """Parse an --estimate value; 'none' means no estimate."""
    if is_none(raw):
        return None
    try:
        return float(raw)
    except ValueError:
        raise click.BadParameter(
            f"'{raw}' is not a number or 'none'", param_hint="--estimate"
        ) from None
