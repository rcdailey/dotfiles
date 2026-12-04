"""`issue update`: change one issue, or move several issues to a project or milestone."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click

from linear_cli._edit_file import check_edit_file, read_edit_file
from linear_cli._errors import LinearError
from linear_cli._graphql import mutate
from linear_cli._resolve import Batch, is_none
from linear_cli.issue._options import USER_HELP, estimate_value
from linear_cli.issue._placement import register_placement

_UPDATE_MUTATION = """
mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) { success issue { identifier title } }
}
"""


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


@click.command("update")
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
@click.option("--assignee", default=None, help=f"Assignee: {USER_HELP}; or 'none' to unassign.")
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
    edit = read_edit_file(opts.edit_path) if opts.edit_path else None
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
    get_placement = register_placement(batch, opts.project_name, opts.milestone_name)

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
        input_data["estimate"] = estimate_value(opts.estimate)
    if not input_data and not batch and not (opts.project_name or opts.milestone_name):
        raise LinearError("no updates specified")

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

    issue = _update_issue(issue_ref, input_data)
    if opts.edit_path:
        opts.edit_path.unlink(missing_ok=True)
    click.echo(f"updated {issue.get('identifier')}  {issue.get('title')}")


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
    """Return the state matched within the issue's team; fails when the team has no such state."""
    states = ((issue_node.get("team") or {}).get("states") or {}).get("nodes", [])
    if not states:
        raise LinearError(f"state '{state_name}' not found")
    return states[0]["id"]


def _label_delta(added: list[str], removed: list[str]) -> dict:
    """Return label delta fields; they leave labels the command does not name untouched."""
    delta: dict = {}
    if kept := [label_id for label_id in added if label_id not in removed]:
        delta["addedLabelIds"] = kept
    if removed:
        delta["removedLabelIds"] = removed
    return delta


def _update_issue(issue_ref: str, input_data: dict) -> dict:
    """Apply one issue update and return the updated issue node."""
    variables = {"id": issue_ref, "input": input_data}
    result = mutate(_UPDATE_MUTATION, variables, "issueUpdate", "issue update failed")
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
    get_placement = register_placement(batch, project_name, milestone_name)
    batch.run()
    update_input = get_placement(None)

    mutation = Batch("mutation")
    aliases = [
        mutation.add(
            "issueUpdate(id: $id, input: $input) { success issue { identifier title } }",
            {"id": ("String!", ref), "input": ("IssueUpdateInput!", update_input)},
        )
        for ref in issue_refs
    ]
    # One bad reference rejects the whole document; the per-issue pass below reports it.
    with contextlib.suppress(LinearError):
        mutation.run()
    if mutation.all_succeeded():
        for alias in aliases:
            issue = (mutation.data.get(alias) or {}).get("issue") or {}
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
