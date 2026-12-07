"""`issue remind`: schedule a reminder notification on an issue for the current user."""

from __future__ import annotations

from datetime import datetime

import click

from linear_cli._graphql import mutate

_REMINDER_MUTATION = """
mutation IssueReminder($id: String!, $reminderAt: DateTime!) {
  issueReminder(id: $id, reminderAt: $reminderAt) { success }
}
"""


class _ReminderTime(click.ParamType):
    """An ISO 8601 date and time; one without an offset is wall-clock time in the local zone."""

    name = "DATETIME"

    def convert(
        self, value: str | datetime, param: click.Parameter | None, ctx: click.Context | None
    ) -> datetime:
        if isinstance(value, datetime):
            return value
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            self.fail(f"'{value}' is not an ISO date and time such as 2027-01-04T09:00", param, ctx)
        # fromisoformat reads a bare date as midnight; a reminder needs an explicit time of day.
        if "T" not in value.upper() and " " not in value.strip():
            self.fail(f"'{value}' has no time of day; add one, such as {value}T09:00", param, ctx)
        return parsed.astimezone()


@click.command("remind")
@click.argument("issue_id")
@click.option(
    "--at",
    "remind_at",
    required=True,
    type=_ReminderTime(),
    help=(
        "Future time, ISO 8601: with an offset (2027-01-04T09:00-05:00, ...Z) or local "
        "wall-clock time (2027-01-04T09:00)."
    ),
)
def remind(issue_id: str, remind_at: datetime) -> None:
    """Remind yourself about an issue; replaces your existing reminder on it."""
    variables = {"id": issue_id, "reminderAt": remind_at.isoformat()}
    mutate(_REMINDER_MUTATION, variables, "issueReminder", "issue reminder failed")
    click.echo(f"reminder set: {issue_id} at {remind_at.isoformat()}")
