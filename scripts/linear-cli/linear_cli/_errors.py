"""The CLI's failure type."""

from __future__ import annotations


class LinearError(Exception):
    """A failed Linear operation or lookup; the message is shown as ``error: <message>``.

    Commands raise it and let the root command group report it and exit 1 (see
    ``_click.HelpfulGroup``). Only commands that report each item's failure separately catch it.
    """
