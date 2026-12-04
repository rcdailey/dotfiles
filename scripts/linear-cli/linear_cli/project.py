"""Project commands."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import Any

import click

from linear_cli._click import HelpfulGroup
from linear_cli._errors import LinearError
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, mutate, nested_nodes, paginate
from linear_cli._models import Issue, Project, ProjectUpdate
from linear_cli._queries import PROJECT_UPDATE_FIELDS
from linear_cli._render import (
    documents_text,
    echo_project_update,
    estimate_text,
    is_open,
    issue_times_text,
    percentage_text,
    sort_issues,
)
from linear_cli._resolve import Batch, is_none, is_uuid, team_filter, user_filter

_PROJECT_PAGE = f"{PAGE_INFO} nodes {{ name state startDate targetDate }}"
_PROJECTS_QUERY = f"""
query Projects($filter: ProjectFilter, $first: Int, $after: String) {{
  projects(filter: $filter, first: $first, after: $after) {{ {_PROJECT_PAGE} }}
}}
"""
_CREATE_MUTATION = """
mutation ProjectCreate($input: ProjectCreateInput!) {
  projectCreate(input: $input) { success project { name url } }
}
"""
_UPDATE_MUTATION = """
mutation ProjectUpdate($id: String!, $input: ProjectUpdateInput!) {
  projectUpdate(id: $id, input: $input) { success project { name } }
}
"""
# Every issue is fetched so milestone counts are exact; the view prints only a sorted slice.
_ISSUE_CONNECTION = f"""
    {PAGE_INFO}
    nodes {{
      identifier title sortOrder estimate createdAt startedAt completedAt updatedAt
      state {{ name type }} assignee {{ name }} projectMilestone {{ id }} documents {{ nodes {{ id }} }}
    }}
"""
_MILESTONE_FIELDS = "id name targetDate status progress"
_TEAM_STATE_FIELDS = "name type position"
# Selection for `project view`, embedded in a by-name or by-UUID projects lookup. Teams,
# milestones, and team states select pageInfo so the view can fetch any pages after the first.
# Linear's complexity score multiplies nested page sizes, so the first page of teams stays
# small: the default 50 teams times 50 states pushed the query past Linear's limit.
_VIEW_FIELDS = f"""
    id name url description content state startDate targetDate
    externalLinks {{ nodes {{ label url }} }}
    members {{ nodes {{ name }} }}
    teams(first: 5) {{
      {PAGE_INFO}
      nodes {{ id key name states {{ {PAGE_INFO} nodes {{ {_TEAM_STATE_FIELDS} }} }} }}
    }}
    issues(first: {MAX_PAGE}) {{ {_ISSUE_CONNECTION} }}
    projectMilestones {{ {PAGE_INFO} nodes {{ {_MILESTONE_FIELDS} }} }}
    projectUpdates(first: 3, orderBy: createdAt) {{ nodes {{ {PROJECT_UPDATE_FIELDS} }} }}
"""
# Continues the project's issue pages after the first page embedded in _VIEW_FIELDS.
_ISSUES_QUERY = f"""
query ProjectIssues($id: String!, $first: Int, $after: String) {{
  project(id: $id) {{ issues(first: $first, after: $after) {{ {_ISSUE_CONNECTION} }} }}
}}
"""
# Open issues shown per milestone; the rest, including closed issues, sit behind a printed
# drill-down command so the overview stays small without hiding that anything was cut.
_GROUP_LIMIT = 20


def _echo_issue_group(
    header: str, issues: list[Issue], drill_down: str, *, gap: bool, show_all: bool
) -> None:
    """Print one milestone heading with its open/total count and its issues.

    Without ``show_all``, only the top open issues print and a ``+N more`` line counts the rest.
    """
    issues = sort_issues(issues)
    open_count = sum(1 for issue in issues if is_open(issue))
    shown = issues if show_all else [issue for issue in issues if is_open(issue)][:_GROUP_LIMIT]
    if gap:
        click.echo("")
    click.echo(f"  {header}  open: {open_count}/{len(issues)}")
    for issue in shown:
        parts = [
            f"    {issue.identifier}  [{issue.state_name}]  {issue.title}",
            f"assignee: {issue.assignee_name or 'unassigned'}",
            f"estimate: {estimate_text(issue.estimate)}",
        ]
        if docs := documents_text(issue):
            parts.append(docs)
        parts.append(issue_times_text(issue))
        click.echo("  ".join(parts))
    hidden = len(issues) - len(shown)
    if hidden > 0:
        closed = len(issues) - open_count
        click.echo(f"    +{hidden} more ({closed} closed): {drill_down}")


def _echo_milestone_groups(proj: Project, issue_nodes: list[dict], show_all: bool) -> None:
    """Print each milestone with its issues, then issues outside any milestone."""
    by_milestone: dict[str | None, list[Issue]] = {}
    for node in issue_nodes:
        milestone_id = (node.get("projectMilestone") or {}).get("id")
        by_milestone.setdefault(milestone_id, []).append(Issue.from_graphql(node))
    if not proj.milestones and not by_milestone:
        return

    project_arg = shlex.quote(proj.name or proj.id or "")
    click.echo("")
    click.echo("milestones:")
    for index, ms in enumerate(proj.milestones):
        status = ms.get("status") or "unknown"
        date = ms.get("targetDate") or "no date"
        pct = percentage_text(ms.get("progress"))
        name = ms.get("name") or ""
        _echo_issue_group(
            f"{name}  [{status}]  target: {date}  progress: {pct}",
            by_milestone.pop(ms.get("id"), []),
            f"linear milestone view {shlex.quote(name)} --project {project_arg} --all",
            gap=index > 0,
            show_all=show_all,
        )
    unassigned = [issue for issues in by_milestone.values() for issue in issues]
    if unassigned:
        _echo_issue_group(
            "no milestone",
            unassigned,
            f"linear issue list --project {project_arg} --milestone none --limit {len(unassigned)}",
            gap=bool(proj.milestones),
            show_all=show_all,
        )


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """List, view, create, and update Linear projects."""


@cli.command("list")
@click.option("--team", "team_key", default=None, help="Filter by team key (e.g. ENG).")
@click.option("--lead", default=None, help="Project lead: user name, email, UUID, or 'me'.")
def list_projects(team_key: str | None, lead: str | None) -> None:
    """List projects."""
    project_filter: dict = {}
    if lead:
        project_filter["lead"] = user_filter(lead)
    if team_key:
        project_filter["accessibleTeams"] = {"some": team_filter(team_key)}
    variables: dict = {"filter": project_filter or None, "first": 50}
    first_page = None
    if team_key:
        batch = Batch()
        get_team = batch.team_id(team_key)
        alias = batch.add(
            f"projects(filter: $filter, first: $first) {{ {_PROJECT_PAGE} }}",
            {"filter": ("ProjectFilter", variables["filter"]), "first": ("Int", 50)},
        )
        batch.run()
        get_team()
        first_page = batch.data.get(alias) or {}

    nodes = paginate(_PROJECTS_QUERY, variables, ["projects"], first_page=first_page)
    if not nodes:
        click.echo("no projects found")
        return
    for node in nodes:
        proj = Project.from_graphql(node)
        dates = ""
        if proj.start_date or proj.target_date:
            dates = f"  {proj.start_date or '?'} -> {proj.target_date or '?'}"
        click.echo(f"{proj.name}  [{proj.state}]{dates}")


@cli.command("view")
@click.argument("id_or_name")
@click.option("--full", is_flag=True, help="Show full project update bodies instead of previews.")
@click.option(
    "--all", "show_all", is_flag=True, help="List every issue per milestone, including closed."
)
def view_project(id_or_name: str, full: bool, show_all: bool) -> None:
    """View project detail by ID or name."""
    batch = Batch()
    get_project = batch.project_node(id_or_name, _VIEW_FIELDS)
    batch.run()
    node = get_project()
    proj = _with_all_pages(Project.from_graphql(node), node)
    _echo_project_details(proj)
    issue_nodes = paginate(
        _ISSUES_QUERY,
        {"id": proj.id, "first": MAX_PAGE},
        ["project", "issues"],
        first_page=proj.issues_page,
    )
    _echo_milestone_groups(proj, issue_nodes, show_all)
    if proj.project_updates:
        click.echo("")
        click.echo(f"recent updates ({len(proj.project_updates)}):")
        for update_node in proj.project_updates:
            echo_project_update(ProjectUpdate.from_graphql(update_node), full=full, indent="  ")


def _with_all_pages(proj: Project, node: dict) -> Project:
    """Replace the first pages of the project's teams, milestones, and team states with every item.

    Teams past the first page arrive without states, so their states are fetched per team.
    """
    proj.milestones = nested_nodes(node, "project.projectMilestones", _MILESTONE_FIELDS)
    proj.teams = nested_nodes(node, "project.teams", "id key name")
    for team in proj.teams:
        team["states"] = {"nodes": nested_nodes(team, "team.states", _TEAM_STATE_FIELDS)}
    return proj


def _echo_project_details(proj: Project) -> None:
    """Print the project's fields, links, content, and teams with their workflow states."""
    click.echo(f"name:        {proj.name}")
    click.echo(f"id:          {proj.id}")
    click.echo(f"url:         {proj.url}")
    click.echo(f"state:       {proj.state}")
    click.echo(f"start:       {proj.start_date or 'not set'}")
    click.echo(f"target:      {proj.target_date or 'not set'}")
    click.echo(f"members:     {', '.join(proj.members) if proj.members else 'none'}")
    click.echo(f"description: {proj.description or 'none'}")
    if proj.external_links:
        click.echo("")
        click.echo("links:")
        for link in proj.external_links:
            click.echo(f"  {link.get('label')}  {link.get('url')}")
    if proj.content:
        click.echo("")
        click.echo(proj.content)
    if proj.teams:
        click.echo("")
        click.echo("teams:")
        for team in proj.teams:
            click.echo(f"  {team.get('key')}  {team.get('name')}")
            states = (team.get("states") or {}).get("nodes", [])
            for s in sorted(states, key=lambda s: (s.get("type", ""), s.get("position", 0))):
                click.echo(f"    {s.get('type', ''):12}  {s.get('name', '')}")


@cli.command("create")
@click.option("--name", required=True, help="Project name.")
@click.option(
    "--team", "team_keys", required=True, multiple=True, help="Team key (repeatable, e.g. ENG)."
)
@click.option("--description", default=None, help="Project description (markdown).")
@click.option("--start-date", default=None, help="Start date (YYYY-MM-DD).")
@click.option("--target-date", default=None, help="Target date (YYYY-MM-DD).")
def create_project(
    name: str,
    team_keys: tuple[str, ...],
    description: str | None,
    start_date: str | None,
    target_date: str | None,
) -> None:
    """Create a project."""
    batch = Batch()
    team_getters = [batch.team_id(key) for key in team_keys]
    batch.run()
    input_data: dict = {"name": name, "teamIds": [get() for get in team_getters]}
    if description:
        input_data["description"] = description
    if start_date:
        input_data["startDate"] = start_date
    if target_date:
        input_data["targetDate"] = target_date

    result = mutate(
        _CREATE_MUTATION, {"input": input_data}, "projectCreate", "project creation failed"
    )
    project = result.get("project") or {}
    click.echo(f"created project: {project.get('name', name)}")
    click.echo(project.get("url"))


@dataclass(frozen=True)
class _ProjectUpdateOptions:
    """CLI options of `project update`."""

    name: str | None
    description: str | None
    state_name: str | None
    start_date: str | None
    target_date: str | None
    lead: str | None


@cli.command("update")
@click.argument("id_or_name")
@click.option("--name", default=None, help="New project name.")
@click.option("--description", default=None, help="New project description.")
@click.option("--state", "state_name", default=None, help="New project status display name.")
@click.option("--start-date", default=None, help="Start date (YYYY-MM-DD), or 'none' to clear.")
@click.option("--target-date", default=None, help="Target date (YYYY-MM-DD), or 'none' to clear.")
@click.option(
    "--lead", default=None, help="Lead: user name, email, UUID, or 'me'; or 'none' to clear."
)
def update_project(id_or_name: str, **options: Any) -> None:
    """Update a project by ID or name."""
    opts = _ProjectUpdateOptions(**options)
    input_data: dict = {}
    if opts.name:
        input_data["name"] = opts.name
    if opts.description is not None:
        input_data["description"] = opts.description
    for key, value in (("startDate", opts.start_date), ("targetDate", opts.target_date)):
        if value is not None:
            input_data[key] = None if is_none(value) else value
    if is_none(opts.lead):
        input_data["leadId"] = None
    lead_by_name = opts.lead is not None and not is_none(opts.lead)
    if not input_data and not opts.state_name and not lead_by_name:
        raise LinearError("no updates specified")

    batch = Batch()
    get_project = None if is_uuid(id_or_name) else batch.project_id(id_or_name)
    get_status = batch.project_status_id(opts.state_name) if opts.state_name else None
    get_lead = batch.user_id(opts.lead) if opts.lead and lead_by_name else None
    batch.run()
    project_id = get_project() if get_project else id_or_name
    if get_status:
        input_data["statusId"] = get_status()
    if get_lead:
        input_data["leadId"] = get_lead()
    result = mutate(
        _UPDATE_MUTATION,
        {"id": project_id, "input": input_data},
        "projectUpdate",
        "project update failed",
    )
    project = result.get("project") or {}
    click.echo(f"updated project: {project.get('name', id_or_name)}")
