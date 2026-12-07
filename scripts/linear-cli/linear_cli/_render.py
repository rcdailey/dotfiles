"""Shared concise renderers for Linear models."""

from __future__ import annotations

lazy from datetime import UTC, datetime, timedelta
lazy from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import click

from linear_cli._models import Comment, Cycle, Issue, ProjectUpdate, priority_label

_UPDATE_PREVIEW_LEN = 200
CLOSED_STATE_TYPES = frozenset({"completed", "canceled", "duplicate"})


def is_open(issue: Issue) -> bool:
    """Return whether an issue still needs work (not completed, canceled, or duplicate)."""
    return issue.state_type not in CLOSED_STATE_TYPES


def sort_issues(issues: list[Issue]) -> list[Issue]:
    """Order open issues in work order (Linear's manual order), then closed ones, newest first."""
    open_issues = sorted(
        (issue for issue in issues if is_open(issue)),
        key=lambda issue: (issue.sort_order is None, issue.sort_order or 0.0),
    )
    closed = sorted(
        (issue for issue in issues if not is_open(issue)),
        key=lambda issue: issue.updated_at or "",
        reverse=True,
    )
    return open_issues + closed


def echo_more(limit: int) -> None:
    """Say that a list stopped at ``limit`` items and more exist; Linear gives no total count."""
    click.echo(f"+more: rerun with --limit {limit * 2}")


def estimate_text(estimate: float | None) -> str:
    """Format an issue estimate."""
    if estimate is None:
        return "-"
    return str(int(estimate)) if estimate == int(estimate) else str(estimate)


def cycle_dates_text(cycle: Cycle) -> str:
    """Format a cycle's first and last day, inclusive, in its team's time zone.

    Linear's end time is exclusive: a cycle that runs through Sunday ends at midnight starting
    Monday, so the last day is the one just before that moment.
    """
    try:
        zone = ZoneInfo(cycle.timezone) if cycle.timezone else UTC
    except ZoneInfoNotFoundError:
        zone = UTC
    start = datetime.fromisoformat(cycle.starts_at).astimezone(zone).date()
    end = datetime.fromisoformat(cycle.ends_at).astimezone(zone) - timedelta(microseconds=1)
    return f"{start} to {end.date()}"


def percentage_text(value: float | None) -> str:
    """Format an API percentage value."""
    return f"{value:.0f}%" if value is not None else "0%"


ALL_TIMES = ("created", "started", "completed", "updated")


def echo_issue_summary(
    issue: Issue,
    *,
    indent: str = "",
    show_project: bool = False,
    show_milestone: bool = False,
    times: tuple[str, ...] = ALL_TIMES,
) -> None:
    """Print one issue summary line.

    Callers drop the project or milestone when their scope already names it, and limit ``times``
    to the timestamps the reader needs.
    """
    parts = [
        (
            f"{indent}{issue.identifier}  {issue.state_name}  "
            f"[{priority_label(issue.priority)}]  {issue.title}"
        )
    ]
    if show_project:
        parts.append(f"project: {issue.project_name or 'none'}")
    if show_milestone and issue.milestone_name:
        parts.append(f"milestone: {issue.milestone_name}")
    if issue.assignee_name:
        parts.append(f"assignee: {issue.assignee_name}")
    if issue.labels:
        parts.append(f"labels: {', '.join(issue.labels)}")
    parts.append(f"estimate: {estimate_text(issue.estimate)}")
    if docs := documents_text(issue):
        parts.append(docs)
    if time_text := issue_times_text(issue, times):
        parts.append(time_text)
    click.echo("  ".join(parts))


def documents_text(issue: Issue) -> str:
    """Format the issue's document count so agents notice attached docs; empty when none."""
    return f"docs: {len(issue.documents)}" if issue.documents else ""


def issue_times_text(issue: Issue, times: tuple[str, ...] = ALL_TIMES) -> str:
    """Format the named lifecycle timestamps, omitting stages the issue has not reached."""
    values = {
        "created": issue.created_at,
        "started": issue.started_at,
        "completed": issue.completed_at,
        "updated": issue.updated_at,
    }
    return "  ".join(f"{label}: {values[label]}" for label in times if values[label])


def echo_project_update(update: ProjectUpdate, *, full: bool, indent: str = "") -> None:
    """Print one project update header and its body, previewed unless ``full``."""
    suffix = f" ({update.project_name})" if update.project_name else ""
    click.echo(f"{indent}[{update.health}] {update.created_at} by {update.user_name}{suffix}")
    body = update.body or ""
    if not full and len(body) > _UPDATE_PREVIEW_LEN:
        body = body[:_UPDATE_PREVIEW_LEN] + "... [truncated; pass --full]"
    for line in body.splitlines():
        click.echo(f"{indent}  {line}" if line else "")


def _echo_comment(comment: Comment, indent: str) -> None:
    header = f"{indent}{comment.id}  {comment.created_at}  {comment.author}"
    if comment.synced_services:
        header += f"  synced: {', '.join(comment.synced_services)}"
    click.echo(header)
    for line in (comment.body or "").splitlines():
        click.echo(f"{indent}  {line}" if line else "")


def echo_comments(comments: list[Comment]) -> None:
    """Print comments as threads: each root followed by its indented replies, oldest first.

    A reply whose root is outside ``comments`` prints as a root so no comment is dropped.
    """
    ordered = sorted(comments, key=lambda c: c.created_at or "")
    ids = {c.id for c in ordered}
    replies: dict[str, list[Comment]] = {}
    for comment in ordered:
        if (parent_id := comment.parent_id) in ids and parent_id is not None:
            replies.setdefault(parent_id, []).append(comment)
    for comment in ordered:
        if comment.parent_id in ids:
            continue
        _echo_comment(comment, "")
        for reply in replies.get(comment.id, []):
            _echo_comment(reply, "  ")
