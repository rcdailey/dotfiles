"""The CLI's failure type."""

from __future__ import annotations


class GhError(Exception):
    """A failed GitHub call or lookup; the message is shown as ``error: <message>``.

    Commands raise it and let the root command group report it and exit 1 (see
    ``_click.HelpfulGroup``). ``merge`` catches it per PR so one failure does not stop the rest.
    """
