"""Project update commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, mutate, nested_nodes, paginate_limited
from linear_cli._models import ProjectUpdate
from linear_cli._queries import PROJECT_UPDATE_FIELDS
from linear_cli._render import echo_more, echo_project_update
from linear_cli._resolve import Batch, resolve_project_id

_HEALTH_CHOICES = ["onTrack", "atRisk", "offTrack"]
_ALL_QUERY = f"""
query ProjectUpdatesAll($first: Int, $after: String) {{
  projectUpdates(first: $first, after: $after, orderBy: createdAt) {{
    {PAGE_INFO} nodes {{ {PROJECT_UPDATE_FIELDS} project {{ name }} }}
  }}
}}
"""
_CREATE_MUTATION = """
mutation ProjectUpdateCreate($input: ProjectUpdateCreateInput!) {
  projectUpdateCreate(input: $input) { success projectUpdate { id health url } }
}
"""


@click.group("project-update", cls=HelpfulGroup)
def cli() -> None:
    """List and create Linear project updates."""


@cli.command("list")
@click.argument("project_id_or_name", required=False, default=None)
@click.option("--full", is_flag=True, help="Show full update bodies instead of previews.")
@click.option(
    "--limit", default=50, show_default=True, type=click.IntRange(1), help="Maximum updates."
)
def list_updates(project_id_or_name: str | None, full: bool, limit: int) -> None:
    """List project updates. Omit project to list all recent workspace updates."""
    if project_id_or_name is None:
        nodes, more = paginate_limited(_ALL_QUERY, {"first": MAX_PAGE}, ["projectUpdates"], limit)
    else:
        nodes, more = _project_updates(project_id_or_name, limit)
    if not nodes:
        click.echo("no project updates found")
        return

    for node in nodes:
        echo_project_update(ProjectUpdate.from_graphql(node), full=full)
    if more:
        echo_more(limit)


def _project_updates(project_ref: str, limit: int) -> tuple[list[dict], bool]:
    """Return up to ``limit`` of one project's updates and whether more exist."""
    batch = Batch()
    first = min(limit + 1, MAX_PAGE)
    get_project = batch.project_node(
        project_ref,
        f"id projectUpdates(first: {first}, orderBy: createdAt) "
        f"{{ {PAGE_INFO} nodes {{ {PROJECT_UPDATE_FIELDS} }} }}",
    )
    batch.run()
    nodes = nested_nodes(
        get_project(),
        "project.projectUpdates",
        PROJECT_UPDATE_FIELDS,
        arguments="orderBy: createdAt",
        limit=limit + 1,
    )
    return nodes[:limit], len(nodes) > limit


@cli.command("add")
@click.argument("project_id_or_name")
@click.option("--body", required=True, help="Update body text.")
@click.option(
    "--health",
    default="onTrack",
    show_default=True,
    type=click.Choice(_HEALTH_CHOICES),
    help="Project health status.",
)
def add_update(project_id_or_name: str, body: str, health: str) -> None:
    """Create a project update."""
    project_id = resolve_project_id(project_id_or_name)
    result = mutate(
        _CREATE_MUTATION,
        {"input": {"projectId": project_id, "body": body, "health": health}},
        "projectUpdateCreate",
        "project update creation failed",
    )
    update = result.get("projectUpdate") or {}
    click.echo(f"created: {update.get('id')}")
    click.echo(f"health:  {update.get('health')}")
    click.echo(f"url:     {update.get('url')}")
