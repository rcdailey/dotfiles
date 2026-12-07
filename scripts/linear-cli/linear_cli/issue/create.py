"""`issue create`: one issue with every field and relation it needs at birth."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import click

from linear_cli._errors import LinearError
from linear_cli._resolve import Batch, team_filter
from linear_cli.issue._options import CYCLE_HELP, USER_HELP
from linear_cli.issue._placement import register_placement
from linear_cli.relation import RELATION_TYPES, relation_input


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
    cycle: str | None
    relations: tuple[tuple[str, str], ...]


@click.command("create")
@click.option("--title", required=True, help="Issue title.")
@click.option("--team", "team_key", required=True, help="Team key (e.g. ENG).")
@click.option("--description", default=None, help="Issue description (markdown).")
@click.option("--state", "state_name", default=None, help="State display name.")
@click.option("--priority", default=0, type=click.IntRange(0, 4), help="Priority (0-4).")
@click.option("--assignee", default=None, help=f"Assignee: {USER_HELP}.")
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
@click.option("--cycle", default=None, help=f"Cycle in --team: {CYCLE_HELP}.")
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
    get_cycle = batch.cycle_id(opts.cycle, team_filter(opts.team_key)) if opts.cycle else None
    get_assignee = batch.user_id(opts.assignee) if opts.assignee else None
    label_getters = [batch.label_id(name) for name in opts.label_names]
    get_parent = batch.issue(opts.parent_id) if opts.parent_id else None
    relation_getters = [(rel_type, batch.issue(ref), ref) for rel_type, ref in opts.relations]
    get_placement = register_placement(batch, opts.project_name, opts.milestone_name)
    batch.run()

    # The issue ID is chosen here so relations can join the creation mutation document.
    issue_id = str(uuid.uuid4())
    # The team resolves first so a missing team is reported rather than its missing state or cycle.
    team_id = get_team()
    optional = {
        "description": opts.description or None,
        "stateId": get_state() if get_state else None,
        "cycleId": get_cycle() if get_cycle else None,
        "assigneeId": get_assignee() if get_assignee else None,
        "labelIds": [get() for get in label_getters] or None,
        "parentId": get_parent()["id"] if get_parent else None,
        "estimate": opts.estimate,
    }
    input_data: dict = {
        "id": issue_id,
        "title": opts.title,
        "teamId": team_id,
        "priority": opts.priority,
        **{key: value for key, value in optional.items() if value is not None},
        **get_placement(None),
    }

    # Relations follow the issue in one mutation document, so they see the created issue, and a
    # failing relation means the issue is not created either.
    mutation = Batch("mutation")
    created = mutation.add(
        "issueCreate(input: $input) { success issue { identifier title url } }",
        {"input": ("IssueCreateInput!", input_data)},
    )
    for rel_type, get_related, _ in relation_getters:
        mutation.add(
            "issueRelationCreate(input: $input) { success }",
            {
                "input": (
                    "IssueRelationCreateInput!",
                    relation_input(issue_id, rel_type, get_related()["id"]),
                )
            },
        )
    mutation.run()
    if not mutation.all_succeeded():
        raise LinearError("issue creation failed")

    issue = (mutation.data.get(created) or {}).get("issue") or {}
    click.echo(f"created {issue.get('identifier')}  {issue.get('title')}")
    click.echo(issue.get("url"))
    for rel_type, _, related_ref in relation_getters:
        click.echo(f"relation created: {rel_type}  {related_ref}")
