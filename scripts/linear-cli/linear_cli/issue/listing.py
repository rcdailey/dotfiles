"""`issue list` and `issue search`: filtered issue lists."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import click

from linear_cli._errors import LinearError
from linear_cli._graphql import MAX_PAGE, paginate
from linear_cli._models import Issue
from linear_cli._queries import ISSUE_CONNECTION, ISSUES_QUERY
from linear_cli._render import echo_issue_summary
from linear_cli._resolve import Batch, is_none, project_filter, team_filter, user_filter
from linear_cli.issue._options import USER_HELP, estimate_value

_SEARCH_QUERY = f"""
query SearchIssues($term: String!, $filter: IssueFilter, $first: Int, $after: String) {{
  searchIssues(term: $term, first: $first, after: $after, filter: $filter) {{
    {ISSUE_CONNECTION}
  }}
}}
"""
# Linear's manual order: ascending Issue.sortOrder, the work order `issue order` sets.
_MANUAL_ORDER = [{"manual": {"order": "Ascending"}}]
_STATE_TYPES = ["triage", "backlog", "unstarted", "started", "completed", "canceled"]
_TIME_HELP = "ISO date/datetime or duration (e.g. 2026-09-20, -P1D = 1 day ago)."


@dataclass(frozen=True)
class _IssueQuery:
    """CLI filter options shared by `issue list` and `issue search`."""

    team_key: str | None
    state_types: tuple[str, ...]
    assignee: str | None
    creator: str | None
    label: str | None
    cycle: str | None
    estimate_filter: str | None
    project_name: str | None
    milestone_name: str | None
    created_after: str | None
    updated_after: str | None
    started_after: str | None
    completed_after: str | None
    limit: int


def _filter_options(func: Callable) -> Callable:
    """Attach the filter options shared by `issue list` and `issue search`."""
    options = [
        click.option("--team", "team_key", default=None, help="Team key (e.g. ENG)."),
        click.option(
            "--state",
            "state_types",
            multiple=True,
            type=click.Choice(_STATE_TYPES, case_sensitive=False),
            help="Filter by state type; repeat to match any of several.",
        ),
        click.option(
            "--assignee", default=None, help=f"Assignee: {USER_HELP}; or 'none' for unassigned."
        ),
        click.option("--creator", default=None, help=f"Creator: {USER_HELP}."),
        click.option("--label", default=None, help="Label name to filter by."),
        click.option(
            "--cycle", default=None, type=str, help="Cycle: 'active', 'previous', or number."
        ),
        click.option(
            "--estimate",
            "estimate_filter",
            default=None,
            type=str,
            help="Estimate: 'none' or a number.",
        ),
        click.option("--project", "project_name", default=None, help="Project name or UUID."),
        click.option(
            "--milestone",
            "milestone_name",
            default=None,
            help="Milestone name, or 'none' for issues outside milestones (requires --project).",
        ),
        click.option("--created-after", default=None, help=_TIME_HELP),
        click.option("--updated-after", default=None, help=_TIME_HELP),
        click.option("--started-after", default=None, help=_TIME_HELP),
        click.option("--completed-after", default=None, help=_TIME_HELP),
        click.option("--limit", default=50, show_default=True, help="Maximum number of issues."),
    ]
    for option in reversed(options):
        func = option(func)
    return func


@click.command("list")
@_filter_options
def list_issues(**options: Any) -> None:
    """List issues with optional filters, in work order (Linear's manual order)."""
    _show_issues(_IssueQuery(**options), None)


@click.command("search")
@click.argument("query")
@_filter_options
def search(query: str, **options: Any) -> None:
    """Full-text search across issue titles, descriptions, and comments."""
    _show_issues(_IssueQuery(**options), query)


def _show_issues(opts: _IssueQuery, term: str | None) -> None:
    """Fetch the first page with filter checks in one request, page on, and render."""
    if opts.cycle and not opts.team_key:
        raise click.UsageError("--cycle requires --team", click.get_current_context())
    if opts.milestone_name and not opts.project_name:
        raise click.UsageError("--milestone requires --project", click.get_current_context())
    batch = Batch()
    issue_filter, checks = _issue_filter(opts, batch)
    variables: dict = {"filter": issue_filter or None, "first": min(opts.limit, MAX_PAGE)}
    field_vars: dict[str, tuple[str, Any]] = {
        "filter": ("IssueFilter", variables["filter"]),
        "first": ("Int", variables["first"]),
    }
    if term is None:
        query, path = ISSUES_QUERY, "issues"
        variables["sort"] = _MANUAL_ORDER
        field_vars["sort"] = ("[IssueSortInput!]", _MANUAL_ORDER)
        field = f"issues(filter: $filter, sort: $sort, first: $first) {{ {ISSUE_CONNECTION} }}"
    else:
        query, path = _SEARCH_QUERY, "searchIssues"
        variables["term"] = term
        field_vars["term"] = ("String!", term)
        field = (
            f"searchIssues(term: $term, filter: $filter, first: $first) {{ {ISSUE_CONNECTION} }}"
        )
    alias = batch.add(field, field_vars)
    batch.run()
    for check in checks:
        check()
    nodes = paginate(
        query, variables, [path], limit=opts.limit, first_page=batch.data.get(alias) or {}
    )
    _print_scope(opts.project_name, opts.milestone_name)
    if not nodes:
        click.echo("no issues found")
        return
    # Show only the timestamps the caller filtered on; the rest rarely answer a list query.
    times = tuple(
        label
        for label, value in (
            ("created", opts.created_after),
            ("started", opts.started_after),
            ("completed", opts.completed_after),
            ("updated", opts.updated_after),
        )
        if value
    )
    for node in nodes:
        echo_issue_summary(
            Issue.from_graphql(node),
            show_project=not opts.project_name,
            show_milestone=not opts.milestone_name,
            times=times,
        )


def _print_scope(project_name: str | None, milestone_name: str | None) -> None:
    """Print an explicit query scope when project filters are active."""
    if not project_name:
        return
    scope = f"scope: project {project_name}"
    if milestone_name:
        scope += f", milestone {milestone_name}"
    click.echo(scope)


def _issue_filter(opts: _IssueQuery, batch: Batch) -> tuple[dict, list[Callable[[], Any]]]:
    """Translate CLI filters into one server-side IssueFilter.

    Names stay in the filter for Linear to match, so no lookup request precedes the issue query.
    Existence checks ride in ``batch`` alongside it; the returned getters fail with the same
    not-found errors a separate lookup would raise.
    """
    cycle = _cycle_filter(opts.cycle) if opts.cycle else None
    checks: list[Callable[[], Any]] = []
    issue_filter: dict = {}
    if opts.team_key:
        issue_filter["team"] = team_filter(opts.team_key)
        needs_active = opts.cycle in ("active", "previous")
        checks += _team_checks(opts.team_key, needs_active, batch)
    if opts.state_types:
        issue_filter["state"] = {"type": {"in": [s.lower() for s in opts.state_types]}}
    if opts.assignee:
        issue_filter["assignee"] = (
            {"null": True} if is_none(opts.assignee) else user_filter(opts.assignee)
        )
    if opts.creator:
        issue_filter["creator"] = user_filter(opts.creator)
    if opts.label:
        issue_filter["labels"] = {"name": {"eqIgnoreCase": opts.label}}
    if cycle:
        issue_filter["cycle"] = cycle
    if opts.estimate_filter is not None:
        estimate = estimate_value(opts.estimate_filter)
        issue_filter["estimate"] = {"null": True} if estimate is None else {"eq": estimate}
    if opts.project_name:
        checks += _project_scope(opts.project_name, opts.milestone_name, issue_filter, batch)
    # Linear's DateTimeOrDuration scalar parses and validates these values server-side.
    for key, value in (
        ("createdAt", opts.created_after),
        ("updatedAt", opts.updated_after),
        ("startedAt", opts.started_after),
        ("completedAt", opts.completed_after),
    ):
        if value:
            issue_filter[key] = {"gt": value}
    return issue_filter, checks


def _cycle_filter(cycle: str) -> dict:
    """Translate --cycle into a CycleFilter; fails on a value that is not a cycle reference."""
    if cycle == "active":
        return {"isActive": {"eq": True}}
    if cycle == "previous":
        return {"isPrevious": {"eq": True}}
    if not cycle.isdigit():
        raise LinearError(
            f"unknown cycle value '{cycle}'; expected 'active', 'previous', or an integer"
        )
    return {"number": {"eq": int(cycle)}}


def _team_checks(team_key: str, needs_active: bool, batch: Batch) -> list[Callable[[], Any]]:
    """Register the team's existence check, plus its active cycle when the filter needs one."""
    team = batch.team_node(team_key, "id activeCycle { number }" if needs_active else "id")
    if not needs_active:
        return [team]

    def check_active_cycle() -> None:
        if not team().get("activeCycle"):
            raise LinearError("no active cycle found for team")

    return [team, check_active_cycle]


def _project_scope(
    project_name: str, milestone_name: str | None, issue_filter: dict, batch: Batch
) -> list[Callable[[], Any]]:
    """Add project and milestone conditions to ``issue_filter``; return their existence checks."""
    project = project_filter(project_name)
    issue_filter["project"] = project
    checks: list[Callable[[], Any]] = [batch.project_id(project_name)]
    if is_none(milestone_name):
        issue_filter["projectMilestone"] = {"null": True}
    elif milestone_name:
        issue_filter["projectMilestone"] = {"name": {"eqIgnoreCase": milestone_name}}
        checks.append(batch.milestone(milestone_name, project))
    return checks
