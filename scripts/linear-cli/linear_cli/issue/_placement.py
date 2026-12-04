"""Resolve --project and --milestone into issue input fields, for create and update."""

from __future__ import annotations

from collections.abc import Callable

import click

from linear_cli._errors import LinearError
from linear_cli._resolve import Batch, is_none, project_filter


def register_placement(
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
                raise LinearError(f"milestone '{milestone_name}' not found in project")
            fields["projectMilestoneId"] = milestones[0]["id"]
        elif get_scope:
            fields["projectId"], fields["projectMilestoneId"] = get_scope()
        return fields

    return get
