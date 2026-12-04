"""Issue management commands."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click

from linear_cli._click import HelpfulGroup
from linear_cli._edit_file import EditFile, check_edit_file, read_edit_file, write_edit_file
from linear_cli._errors import LinearError, die
from linear_cli._graphql import execute, nested_nodes, paginate
from linear_cli._models import Comment, Issue, priority_label
from linear_cli._queries import (
    COMMENTS_QUERY,
    ISSUE_CHILD_FIELDS,
    ISSUE_CONNECTION,
    ISSUE_HISTORY_QUERY,
    ISSUE_QUERY,
    ISSUE_SEARCH_QUERY,
    ISSUE_UPDATE_MUTATION,
    ISSUES_QUERY,
    MANUAL_ORDER,
)
from linear_cli._render import (
    echo_comments,
    echo_issue_summary,
    estimate_text,
    issue_times_text,
)
from linear_cli._resolve import Batch, is_none, project_filter, team_filter, user_filter
from linear_cli.relation import RELATION_TYPES, relation_input

_STATE_TYPES = ["triage", "backlog", "unstarted", "started", "completed", "canceled"]
_TIME_HELP = "ISO date/datetime or duration (e.g. 2026-09-20, -P1D = 1 day ago)."
_MAX_PAGE = 250
_USER_HELP = "user name, email, UUID, or 'me'"


def _print_scope(project_name: str | None, milestone_name: str | None) -> None:
    """Print an explicit query scope when project filters are active."""
    if not project_name:
        return
    scope = f"scope: project {project_name}"
    if milestone_name:
        scope += f", milestone {milestone_name}"
    click.echo(scope)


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


@dataclass(frozen=True)
class _CreateOptions:
    """CLI options of `issue create`."""

    title: str
    team_key: str
    description: str | None
    state_name: str | None
    priority: int
    assignee: str | None
    label_names: tuple[str, ...]
    parent_id: str | None
    estimate: float | None
    project_name: str | None
    milestone_name: str | None
    relations: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class _UpdateOptions:
    """CLI options of `issue update`."""

    title: str | None
    description: str | None
    edit_path: Path | None
    state_name: str | None
    priority: int | None
    assignee: str | None
    add_labels: tuple[str, ...]
    remove_labels: tuple[str, ...]
    estimate: str | None
    parent_id: str | None
    project_name: str | None
    milestone_name: str | None

    def has_single_issue_fields(self) -> bool:
        """Return whether any option other than --project and --milestone is set."""
        values = (
            self.title,
            self.description,
            self.edit_path,
            self.state_name,
            self.priority,
            self.assignee,
            self.estimate,
            self.parent_id,
        )
        return any(v is not None for v in values) or bool(self.add_labels or self.remove_labels)


def _issue_filter(opts: _IssueQuery, batch: Batch) -> tuple[dict, list[Callable[[], Any]]]:
    """Translate CLI filters into one server-side IssueFilter.

    Names stay in the filter for Linear to match, so no lookup request precedes the issue query.
    Existence checks ride in ``batch`` alongside it; the returned getters die with the same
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
        issue_filter["estimate"] = (
            {"null": True} if is_none(opts.estimate_filter) else {"eq": float(opts.estimate_filter)}
        )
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
    """Translate --cycle into a CycleFilter; dies on a value that is not a cycle reference."""
    if cycle == "active":
        return {"isActive": {"eq": True}}
    if cycle == "previous":
        return {"isPrevious": {"eq": True}}
    if not cycle.isdigit():
        die(f"unknown cycle value '{cycle}'; expected 'active', 'previous', or an integer")
    return {"number": {"eq": int(cycle)}}


def _team_checks(team_key: str, needs_active: bool, batch: Batch) -> list[Callable[[], Any]]:
    """Register the team's existence check, plus its active cycle when the filter needs one."""
    team = batch.team_node(team_key, "id activeCycle { number }" if needs_active else "id")
    if not needs_active:
        return [team]
    return [team, lambda: team().get("activeCycle") or die("no active cycle found for team")]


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


def _show_issues(opts: _IssueQuery, term: str | None) -> None:
    """Fetch the first page with filter checks in one request, page on, and render."""
    if opts.cycle and not opts.team_key:
        raise SystemExit("error: --cycle requires --team")
    if opts.milestone_name and not opts.project_name:
        raise SystemExit("error: --milestone requires --project")
    batch = Batch()
    issue_filter, checks = _issue_filter(opts, batch)
    variables: dict = {"filter": issue_filter or None, "first": min(opts.limit, _MAX_PAGE)}
    field_vars: dict[str, tuple[str, Any]] = {
        "filter": ("IssueFilter", variables["filter"]),
        "first": ("Int", variables["first"]),
    }
    if term is None:
        query, path = ISSUES_QUERY, "issues"
        variables["sort"] = MANUAL_ORDER
        field_vars["sort"] = ("[IssueSortInput!]", MANUAL_ORDER)
        field = f"issues(filter: $filter, sort: $sort, first: $first) {{ {ISSUE_CONNECTION} }}"
    else:
        query, path = ISSUE_SEARCH_QUERY, "searchIssues"
        variables["term"] = term
        field_vars["term"] = ("String!", term)
        field = (
            f"searchIssues(term: $term, filter: $filter, first: $first) {{ {ISSUE_CONNECTION} }}"
        )
    alias = batch.add(field, field_vars)
    batch.run()
    for check in checks:
        check()
    try:
        nodes = paginate(
            query, variables, [path], limit=opts.limit, first_page=batch.data.get(alias) or {}
        )
    except LinearError as exc:
        die(str(exc))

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
            "--assignee", default=None, help=f"Assignee: {_USER_HELP}; or 'none' for unassigned."
        ),
        click.option("--creator", default=None, help=f"Creator: {_USER_HELP}."),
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


def _history_actor(node: dict) -> str:
    """Name who made a history change; integrations appear as bots, automation as system."""
    if name := (node.get("actor") or {}).get("name"):
        return name
    if name := (node.get("botActor") or {}).get("name"):
        return f"{name} (bot)"
    return "system"


def _history_changes(node: dict) -> list[str]:
    """Describe each field a history event changed."""
    changes: list[str] = []

    def transition(label: str, key: str, attr: str | None = None, fmt=str) -> None:
        old, new = node.get(f"from{key}"), node.get(f"to{key}")
        if attr:
            old, new = (old or {}).get(attr), (new or {}).get(attr)
        if old is None and new is None:
            return
        old_text = "none" if old is None else fmt(old)
        new_text = "none" if new is None else fmt(new)
        changes.append(f"{label}: {old_text} -> {new_text}")

    transition("state", "State", "name")
    transition("assignee", "Assignee", "name")
    transition("priority", "Priority", fmt=lambda p: priority_label(int(p)))
    transition("estimate", "Estimate", fmt=estimate_text)
    transition("title", "Title")
    labels = [f"+{ln['name']}" for ln in node.get("addedLabels") or []]
    labels += [f"-{ln['name']}" for ln in node.get("removedLabels") or []]
    if labels:
        changes.append(f"labels: {' '.join(labels)}")
    transition("project", "Project", "name")
    transition("milestone", "ProjectMilestone", "name")
    transition("cycle", "Cycle", "number")
    transition("parent", "Parent", "identifier")
    transition("team", "Team", "key")
    transition("due", "DueDate")
    if node.get("updatedDescription"):
        changes.append("description edited")
    if attachment := node.get("attachment"):
        changes.append(f"linked: {attachment.get('title') or attachment.get('url')}")
    for relation in node.get("relationChanges") or []:
        changes.append(f"relation: {relation.get('type')} {relation.get('identifier')}")
    if (archived := node.get("archived")) is not None:
        changes.append("archived" if archived else "unarchived")
    if (trashed := node.get("trashed")) is not None:
        changes.append("trashed" if trashed else "restored")
    return changes or ["other change"]


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """Create, list, view, and update Linear issues."""


@cli.command("list")
@_filter_options
def list_issues(**options: Any) -> None:
    """List issues with optional filters, in work order (Linear's manual order)."""
    _show_issues(_IssueQuery(**options), None)


@cli.command("search")
@click.argument("query")
@_filter_options
def search(query: str, **options: Any) -> None:
    """Full-text search across issue titles, descriptions, and comments."""
    _show_issues(_IssueQuery(**options), query)


@cli.command("view")
@click.argument("issue_ids", nargs=-1, required=True)
@click.option("--comments", "include_comments", is_flag=True, help="Include issue comments.")
def view(issue_ids: tuple[str, ...], include_comments: bool) -> None:
    """View issues by ID or identifier (e.g. ENG-123 ENG-124)."""
    failed = False
    for index, issue_id in enumerate(issue_ids):
        if index:
            click.echo("")
        try:
            _view_one(issue_id, include_comments)
        except LinearError as exc:
            click.echo(f"error: {issue_id}: {exc}", err=True)
            failed = True
    if failed:
        raise SystemExit(1)


def _view_one(issue_id: str, include_comments: bool) -> None:
    """Print one issue, then write its edit file and print the path."""
    data = execute(ISSUE_QUERY, {"id": issue_id, "withComments": include_comments})
    node = data.get("issue")
    if not node:
        raise LinearError("issue not found")
    comment_nodes: list[dict] = []
    if include_comments:
        comment_nodes = paginate(
            COMMENTS_QUERY,
            {"issueId": issue_id, "first": 100},
            ["issue", "comments"],
            first_page=node.get("commentThread") or {},
        )
    node["children"] = {"nodes": nested_nodes(node, "issue.children", ISSUE_CHILD_FIELDS)}

    issue = Issue.from_graphql(node)
    comment_count = len(comment_nodes) if include_comments else issue.comment_count
    _echo_issue_header(issue, comment_count)
    _echo_issue_body(issue)
    if include_comments:
        click.echo("")
        if comment_nodes:
            click.echo(f"comments ({len(comment_nodes)}):")
            echo_comments([Comment.from_graphql(node) for node in comment_nodes])
        else:
            click.echo("no comments")
    try:
        path = write_edit_file(
            node["identifier"], node["updatedAt"], node["title"], issue.description or ""
        )
    except OSError as exc:
        click.echo(f"warning: edit file not written: {exc}", err=True)
        return
    click.echo("")
    click.echo(f"edit file: {path}")


def _echo_issue_header(issue: Issue, comment_count: int) -> None:
    """Print the issue's title, status line, labels, placement, URL, and timestamps."""
    click.echo(f"# {issue.title}")
    click.echo(
        f"{issue.identifier}  {issue.state_name} ({issue.state_type})  "
        f"[{priority_label(issue.priority)}]  "
        f"assignee: {issue.assignee_name or 'unassigned'}  "
        f"estimate: {estimate_text(issue.estimate)}  comments: {comment_count}"
    )
    if issue.labels:
        click.echo(f"labels: {', '.join(issue.labels)}")
    placement = []
    if issue.project_name:
        project_state = f" ({issue.project_state})" if issue.project_state else ""
        placement.append(f"project: {issue.project_name}{project_state}")
    if issue.milestone_name:
        placement.append(f"milestone: {issue.milestone_name}")
    if issue.parent_identifier:
        placement.append(f"parent: {issue.parent_identifier} {issue.parent_title}")
    if placement:
        click.echo("  ".join(placement))
    click.echo(f"url: {issue.url}")
    click.echo(issue_times_text(issue))


def _echo_issue_body(issue: Issue) -> None:
    """Print the issue's sub-issues in work order, its documents, and its description."""
    if issue.children:
        click.echo("")
        click.echo(f"sub-issues ({len(issue.children)}, in work order):")
        children = [Issue.from_graphql(child) for child in issue.children]
        children.sort(key=lambda c: (c.sub_issue_sort_order is None, c.sub_issue_sort_order or 0.0))
        for child in children:
            echo_issue_summary(child, indent="  ")
    if issue.documents:
        click.echo("")
        click.echo(f"documents ({len(issue.documents)}):")
        for doc in issue.documents:
            click.echo(f"  {doc.get('id')}  {doc.get('title')}")
    if issue.description:
        click.echo("")
        click.echo(issue.description)


@cli.command("history")
@click.argument("issue_id")
def history(issue_id: str) -> None:
    """Show who changed what on an issue, oldest first."""
    try:
        nodes = paginate(ISSUE_HISTORY_QUERY, {"id": issue_id, "first": 100}, ["issue", "history"])
    except LinearError as exc:
        die(str(exc))

    if not nodes:
        click.echo("no history")
        return
    for node in sorted(nodes, key=lambda n: n.get("createdAt") or ""):
        changes = "; ".join(_history_changes(node))
        click.echo(f"{node.get('createdAt')}  {_history_actor(node)}  {changes}")


@cli.command("create")
@click.option("--title", required=True, help="Issue title.")
@click.option("--team", "team_key", required=True, help="Team key (e.g. ENG).")
@click.option("--description", default=None, help="Issue description (markdown).")
@click.option("--state", "state_name", default=None, help="State display name.")
@click.option("--priority", default=0, type=click.IntRange(0, 4), help="Priority (0-4).")
@click.option("--assignee", default=None, help=f"Assignee: {_USER_HELP}.")
@click.option("--label", "label_names", multiple=True, help="Label name (repeatable).")
@click.option(
    "--parent", "parent_id", default=None, help="Parent issue identifier (e.g. ENG-123) or UUID."
)
@click.option("--estimate", default=None, type=float, help="Story point estimate.")
@click.option("--project", "project_name", default=None, help="Project name to assign.")
@click.option(
    "--milestone",
    "milestone_name",
    default=None,
    help="Milestone name; --project needed only if the name is ambiguous.",
)
@click.option(
    "--relation",
    "relations",
    multiple=True,
    type=(click.Choice(RELATION_TYPES, case_sensitive=False), str),
    metavar="TYPE ISSUE",
    help="Relation from the new issue, e.g. --relation blocked-by ENG-1 (repeatable).",
)
def create(**options: Any) -> None:
    """Create a new issue."""
    opts = _CreateOptions(**options)
    # One lookup request resolves every name and validates relation targets, so a typo fails
    # before the issue exists.
    batch = Batch()
    get_team = batch.team_id(opts.team_key)
    get_state = (
        batch.state_id(opts.state_name, team_filter(opts.team_key)) if opts.state_name else None
    )
    get_assignee = batch.user_id(opts.assignee) if opts.assignee else None
    label_getters = [batch.label_id(name) for name in opts.label_names]
    get_parent = batch.issue(opts.parent_id) if opts.parent_id else None
    relation_getters = [(rel_type, batch.issue(ref), ref) for rel_type, ref in opts.relations]
    get_placement = _register_placement(batch, opts.project_name, opts.milestone_name)
    batch.run()

    # The issue ID is chosen here so relations can join the creation mutation document.
    issue_id = str(uuid.uuid4())
    optional = {
        "description": opts.description or None,
        "stateId": get_state() if get_state else None,
        "assigneeId": get_assignee() if get_assignee else None,
        "labelIds": [get() for get in label_getters] or None,
        "parentId": get_parent()["id"] if get_parent else None,
        "estimate": opts.estimate,
    }
    input_data: dict = {
        "id": issue_id,
        "title": opts.title,
        "teamId": get_team(),
        "priority": opts.priority,
        **{key: value for key, value in optional.items() if value is not None},
        **get_placement(None),
    }

    targets = [(rel_type, get()["id"], ref) for rel_type, get, ref in relation_getters]
    decls = ["$input: IssueCreateInput!"]
    fields = ["issueCreate(input: $input) { success issue { id identifier title url } }"]
    variables: dict = {"input": input_data}
    for index, (rel_type, related_id, _) in enumerate(targets):
        decls.append(f"$r{index}: IssueRelationCreateInput!")
        fields.append(f"r{index}: issueRelationCreate(input: $r{index}) {{ success }}")
        variables[f"r{index}"] = relation_input(issue_id, rel_type, related_id)
    # Fields run in order, so relations see the created issue. Linear applies a mutation document
    # atomically: if any relation fails, the issue is not created either.
    mutation = f"mutation({', '.join(decls)}) {{\n  " + "\n  ".join(fields) + "\n}"
    try:
        data = execute(mutation, variables)
    except LinearError as exc:
        die(str(exc))
    results = [data.get("issueCreate")] + [data.get(f"r{i}") for i in range(len(targets))]
    if not all((result or {}).get("success") for result in results):
        die("issue creation failed")

    issue = (data.get("issueCreate") or {}).get("issue") or {}
    click.echo(f"created {issue.get('identifier')}  {issue.get('title')}")
    click.echo(issue.get("url"))
    for rel_type, _, related_ref in targets:
        click.echo(f"relation created: {rel_type}  {related_ref}")


@cli.command("update")
@click.argument("issue_ids", nargs=-1, required=True)
@click.option("--title", default=None, help="New title.")
@click.option("--description", default=None, help="New description (markdown).")
@click.option(
    "--from-file",
    "edit_path",
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Edit file from `issue view`; sets title and description, then deletes the file.",
)
@click.option("--state", "state_name", default=None, help="New state display name.")
@click.option("--priority", default=None, type=click.IntRange(0, 4), help="New priority (0-4).")
@click.option("--assignee", default=None, help=f"Assignee: {_USER_HELP}; or 'none' to unassign.")
@click.option("--add-label", "add_labels", multiple=True, help="Label name to add (repeatable).")
@click.option(
    "--remove-label", "remove_labels", multiple=True, help="Label name to remove (repeatable)."
)
@click.option("--estimate", default=None, help="Story point estimate, or 'none' to clear.")
@click.option(
    "--parent",
    "parent_id",
    default=None,
    help="Parent issue identifier (e.g. ENG-123) or UUID, or 'none' to detach.",
)
@click.option(
    "--project", "project_name", default=None, help="Project name to assign, or 'none' to remove."
)
@click.option(
    "--milestone",
    "milestone_name",
    default=None,
    help=(
        "Milestone name, resolved within --project, the issue's project, or the workspace; "
        "or 'none' to remove."
    ),
)
def update(issue_ids: tuple[str, ...], **options: Any) -> None:
    """Update issues; several IDs accept only --project and --milestone."""
    opts = _UpdateOptions(**options)
    if opts.edit_path and (opts.title is not None or opts.description is not None):
        raise click.UsageError("--from-file cannot be combined with --title or --description")
    if len(issue_ids) == 1:
        _update_one(issue_ids[0], opts)
        return
    if opts.has_single_issue_fields() or not (opts.project_name or opts.milestone_name):
        raise click.UsageError("multiple issues support only --project and --milestone")
    _update_many(issue_ids, opts.project_name, opts.milestone_name)


def _update_one(issue_ref: str, opts: _UpdateOptions) -> None:
    """Resolve every name in one lookup request, then apply one issue update."""
    edit = _read_edit(opts.edit_path) if opts.edit_path else None
    title, description = (edit.title, edit.body) if edit else (opts.title, opts.description)
    batch = Batch()
    get_issue = _register_issue_context(batch, issue_ref, opts, with_version=edit is not None)
    get_assignee = (
        batch.user_id(opts.assignee) if opts.assignee and not is_none(opts.assignee) else None
    )
    add_getters = [batch.label_id(name) for name in opts.add_labels]
    remove_getters = [batch.label_id(name) for name in opts.remove_labels]
    get_parent = (
        batch.issue(opts.parent_id) if opts.parent_id and not is_none(opts.parent_id) else None
    )
    get_placement = _register_placement(batch, opts.project_name, opts.milestone_name)

    cleared = {
        "assigneeId": is_none(opts.assignee),
        "parentId": is_none(opts.parent_id),
    }
    input_data: dict = {key: None for key, clear in cleared.items() if clear}
    if title:
        input_data["title"] = title
    if description is not None:
        input_data["description"] = description
    if opts.priority is not None:
        input_data["priority"] = opts.priority
    if opts.estimate is not None:
        input_data["estimate"] = _estimate_value(opts.estimate)
    if not input_data and not batch and not (opts.project_name or opts.milestone_name):
        die("no updates specified")

    batch.run()
    issue_node = get_issue() if get_issue else {}
    if edit:
        check_edit_file(edit, issue_node["identifier"], issue_node["updatedAt"], "issue view")
    if opts.state_name:
        input_data["stateId"] = _issue_state_id(issue_node, opts.state_name)
    if get_assignee:
        input_data["assigneeId"] = get_assignee()
    input_data.update(
        _label_delta([get() for get in add_getters], [get() for get in remove_getters])
    )
    if get_parent:
        input_data["parentId"] = get_parent()["id"]
    input_data.update(get_placement(issue_node.get("project")))

    try:
        issue = _update_issue(issue_ref, input_data)
    except LinearError as exc:
        die(str(exc))
    if opts.edit_path:
        opts.edit_path.unlink(missing_ok=True)
    click.echo(f"updated {issue.get('identifier')}  {issue.get('title')}")


def _read_edit(path: Path) -> EditFile:
    """Parse an edit file; dies naming the file and the first problem found."""
    try:
        return read_edit_file(path)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        die(f"{path}: {exc}")


def _register_issue_context(
    batch: Batch, issue_ref: str, opts: _UpdateOptions, *, with_version: bool
) -> Callable[[], dict] | None:
    """Register the issue fields an update needs, or nothing when it needs none.

    State and milestone names resolve through the issue's own team and project, nested in the
    same lookup request, so the issue is never fetched on its own.
    """
    fields = []
    variables: dict[str, tuple[str, Any]] = {}
    if with_version:
        fields.append("identifier updatedAt")
    if opts.state_name:
        fields.append("team { states(filter: $states) { nodes { id } } }")
        variables["states"] = ("WorkflowStateFilter", {"name": {"eqIgnoreCase": opts.state_name}})
    if opts.milestone_name and not is_none(opts.milestone_name) and not opts.project_name:
        fields.append("project { id projectMilestones(filter: $milestones) { nodes { id } } }")
        variables["milestones"] = (
            "ProjectMilestoneFilter",
            {"name": {"eqIgnoreCase": opts.milestone_name}},
        )
    if not fields:
        return None
    return batch.issue(issue_ref, " ".join(["id", *fields]), variables)


def _issue_state_id(issue_node: dict, state_name: str) -> str:
    """Return the state matched within the issue's team; dies when the team has no such state."""
    states = ((issue_node.get("team") or {}).get("states") or {}).get("nodes", [])
    if not states:
        die(f"state '{state_name}' not found")
    return states[0]["id"]


def _label_delta(added: list[str], removed: list[str]) -> dict:
    """Return label delta fields; they leave labels the command does not name untouched."""
    delta: dict = {}
    if kept := [label_id for label_id in added if label_id not in removed]:
        delta["addedLabelIds"] = kept
    if removed:
        delta["removedLabelIds"] = removed
    return delta


def _register_placement(
    batch: Batch, project_ref: str | None, milestone_ref: str | None
) -> Callable[[dict | None], dict]:
    """Register --project and --milestone lookups; the getter returns the input fields they set.

    'none' clears a field. A milestone name resolves within --project when given, else within
    the issue's own project (``own_project``: the issue's ``project`` node with milestones
    matching the name), else across the workspace, where it must be unique and also sets the
    project.
    """
    clear_project, clear_milestone = is_none(project_ref), is_none(milestone_ref)
    project_name = None if clear_project else project_ref
    milestone_name = None if clear_milestone else milestone_ref
    if clear_project and milestone_name:
        raise click.UsageError("--milestone needs a project; it cannot combine with --project none")
    get_project = batch.project_id(project_name) if project_name else None
    get_milestone = (
        batch.milestone(milestone_name, project_filter(project_name))
        if project_name and milestone_name
        else None
    )
    get_scope = (
        batch.milestone_scope(milestone_name) if milestone_name and not project_name else None
    )

    def get(own_project: dict | None) -> dict:
        fields: dict = {}
        if clear_project or get_project:
            fields["projectId"] = get_project() if get_project else None
        if clear_milestone or get_milestone:
            fields["projectMilestoneId"] = get_milestone()["id"] if get_milestone else None
        if get_scope and own_project:
            milestones = (own_project.get("projectMilestones") or {}).get("nodes", [])
            if not milestones:
                die(f"milestone '{milestone_name}' not found in project")
            fields["projectMilestoneId"] = milestones[0]["id"]
        elif get_scope:
            fields["projectId"], fields["projectMilestoneId"] = get_scope()
        return fields

    return get


@cli.command("order")
@click.argument("issue_ids", nargs=-1, required=True)
@click.option(
    "--sub-issues",
    is_flag=True,
    help=(
        "Order among their shared parent's sub-issues; without it, the order applies in every "
        "manually ordered list (project, milestone, team, cycle)."
    ),
)
def order(issue_ids: tuple[str, ...], sub_issues: bool) -> None:
    """Put issues in work order, first to last; moves only issues out of sequence."""
    if len(issue_ids) < _MIN_ORDERED:
        raise click.UsageError("name at least two issues, first to last")
    field = "subIssueSortOrder" if sub_issues else "sortOrder"
    nodes = _order_nodes(issue_ids, field)
    identifiers = [node["identifier"] for node in nodes]
    if len({node["id"] for node in nodes}) < len(nodes):
        die(f"each issue may appear once: {' '.join(identifiers)}")
    parents = [(node.get("parent") or {}).get("identifier") for node in nodes]
    if sub_issues and (None in parents or len(set(parents)) > 1):
        listing = ", ".join(
            f"{i} -> {p or 'none'}" for i, p in zip(identifiers, parents, strict=True)
        )
        die(f"--sub-issues needs issues with one shared parent; parents: {listing}")
    scope = f" under {parents[0]}" if sub_issues else ""

    # Reads shortly after a write can return positions from before it, so success is reported
    # only once a read after the last write shows the requested order.
    moved: set[int] = set()
    for attempt in range(_ORDER_ATTEMPTS):
        if attempt:
            nodes = _order_nodes(issue_ids, field)
        positions = [node.get(field) for node in nodes]
        moves = _work_order_moves(positions)
        if not moves:
            break
        final = [moves.get(index, position) for index, position in enumerate(positions)]
        for index in range(1, len(final)):
            if not final[index - 1] < final[index]:
                die(
                    f"no room to place {identifiers[index]} after {identifiers[index - 1]}; "
                    "their positions are too close"
                )
        _apply_positions(nodes, field, moves)
        moved.update(moves)
    else:
        die(f"Linear still reports {' '.join(identifiers)} out of order; rerun the command")

    if not moved:
        click.echo(f"already in order{scope}: {' '.join(identifiers)}")
        return
    click.echo(f"ordered{scope}: {' '.join(identifiers)}")
    click.echo(f"moved: {' '.join(identifiers[index] for index in sorted(moved))}")


# Each attempt reads positions and writes the moves; a final read must confirm the order.
_ORDER_ATTEMPTS = 3
_MIN_ORDERED = 2


def _order_nodes(issue_refs: tuple[str, ...], field: str) -> list[dict]:
    """Read each issue's ID, identifier, parent, and position ``field`` in one request."""
    batch = Batch()
    getters = [
        batch.issue(ref, f"id identifier {field} parent {{ identifier }}") for ref in issue_refs
    ]
    batch.run()
    return [get() for get in getters]


def _apply_positions(nodes: list[dict], field: str, moves: dict[int, float]) -> None:
    """Write new positions for the moved issues in one mutation request."""
    decls, fields, variables = [], [], {}
    for index, position in moves.items():
        decls += [f"$i{index}: String!", f"$v{index}: IssueUpdateInput!"]
        fields.append(f"u{index}: issueUpdate(id: $i{index}, input: $v{index}) {{ success }}")
        variables[f"i{index}"] = nodes[index]["id"]
        variables[f"v{index}"] = {field: position}
    # Linear applies a mutation document atomically, so a failure moves no issue.
    mutation = f"mutation({', '.join(decls)}) {{\n  " + "\n  ".join(fields) + "\n}"
    try:
        data = execute(mutation, variables)
    except LinearError as exc:
        die(str(exc))
    if not all((data.get(f"u{index}") or {}).get("success") for index in moves):
        die("issue order update failed")


# Largest gap between a moved issue and the kept issue it follows. Positions Linear assigns
# are typically hundreds apart, so a moved issue rarely passes an issue that was not named.
_ORDER_STEP = 1.0


def _work_order_moves(positions: list[float | None]) -> dict[int, float]:
    """Return new positions, by index, for the issues that must move so positions increase.

    The longest run of issues already in sequence keeps its positions; on ties the run that
    keeps later issues wins, so `order A B` with B first moves A next to B. Every other issue
    moves just after the kept issue before it, or just before the next kept issue when it
    precedes them all. Issues without a position always move. The caller must check that the
    result increases: floating-point positions can run out of room between close neighbors.
    """
    count = len(positions)
    # run[i]: length of the longest increasing run of positioned issues that starts at i.
    run = [0] * count
    successor: list[int | None] = [None] * count
    for i in reversed(range(count)):
        start_position = positions[i]
        if start_position is None:
            continue
        run[i] = 1
        for j in range(i + 1, count):
            position = positions[j]
            if position is not None and position > start_position and run[j] + 1 >= run[i]:
                run[i], successor[i] = run[j] + 1, j
    kept: set[int] = set()
    start = max(range(count), key=lambda i: (run[i], i))
    cursor: int | None = start if run[start] else None
    while cursor is not None:
        kept.add(cursor)
        cursor = successor[cursor]

    moves: dict[int, float] = {}
    index = 0
    while index < count:
        if index in kept:
            index += 1
            continue
        end = index
        while end < count and end not in kept:
            end += 1
        size = end - index
        # A moved group sits between kept issues, so its neighbors keep their positions.
        low = positions[index - 1] if index else None
        high = positions[end] if end < count else None
        if low is not None and high is not None:
            step = min(_ORDER_STEP, (high - low) / (size + 1))
            values = [low + step * (n + 1) for n in range(size)]
        elif low is not None:
            values = [low + _ORDER_STEP * (n + 1) for n in range(size)]
        elif high is not None:
            values = [high - _ORDER_STEP * (size - n) for n in range(size)]
        else:
            values = [_ORDER_STEP * n for n in range(size)]
        moves.update(zip(range(index, end), values, strict=True))
        index = end
    return moves


def _estimate_value(raw: str) -> float | None:
    """Parse an --estimate value; 'none' clears the estimate."""
    if is_none(raw):
        return None
    try:
        return float(raw)
    except ValueError:
        raise click.BadParameter(
            f"'{raw}' is not a number or 'none'", param_hint="--estimate"
        ) from None


def _update_issue(issue_ref: str, input_data: dict) -> dict:
    """Apply one issue update and return the updated issue node."""
    data = execute(ISSUE_UPDATE_MUTATION, {"id": issue_ref, "input": input_data})
    result = data.get("issueUpdate") or {}
    if not result.get("success"):
        raise LinearError("issue update failed")
    return result.get("issue") or {}


def _update_many(
    issue_refs: tuple[str, ...], project_name: str | None, milestone_name: str | None
) -> None:
    """Move several issues with one lookup and one mutation request.

    A milestone name without --project must be unique in the workspace and also sets its
    project. Linear applies a mutation document atomically, so one bad reference rejects every
    aliased update. Only then does each issue get its own request, so valid issues still move and
    each failure is reported separately.
    """
    batch = Batch()
    get_placement = _register_placement(batch, project_name, milestone_name)
    batch.run()
    update_input = get_placement(None)

    decls = ["$input: IssueUpdateInput!"]
    fields = []
    variables: dict = {"input": update_input}
    for index, ref in enumerate(issue_refs):
        decls.append(f"$i{index}: String!")
        fields.append(
            f"u{index}: issueUpdate(id: $i{index}, input: $input) "
            "{ success issue { identifier title } }"
        )
        variables[f"i{index}"] = ref
    mutation = f"mutation({', '.join(decls)}) {{\n  " + "\n  ".join(fields) + "\n}"
    try:
        data = execute(mutation, variables)
    except LinearError:
        data = {}
    results = [data.get(f"u{index}") or {} for index in range(len(issue_refs))]
    if results and all(result.get("success") for result in results):
        for result in results:
            issue = result.get("issue") or {}
            click.echo(f"updated {issue.get('identifier')}  {issue.get('title')}")
        return

    failed = False
    for ref in issue_refs:
        try:
            issue = _update_issue(ref, update_input)
        except LinearError as exc:
            click.echo(f"error: {ref}: {exc}", err=True)
            failed = True
            continue
        click.echo(f"updated {issue.get('identifier')}  {issue.get('title')}")
    if failed:
        raise SystemExit(1)
