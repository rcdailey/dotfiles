"""`issue history`: who changed what on an issue, one line per change event."""

from __future__ import annotations

import click

from linear_cli._graphql import PAGE_INFO, paginate
from linear_cli._models import priority_label
from linear_cli._render import estimate_text

_HISTORY_FIELDS = """
        createdAt actor { name } botActor { name }
        fromState { name } toState { name } fromAssignee { name } toAssignee { name }
        fromPriority toPriority fromEstimate toEstimate fromTitle toTitle
        addedLabels { name } removedLabels { name }
        fromProject { name } toProject { name }
        fromProjectMilestone { name } toProjectMilestone { name }
        fromCycle { number } toCycle { number } fromParent { identifier } toParent { identifier }
        fromTeam { key } toTeam { key } fromDueDate toDueDate
        updatedDescription attachment { title url } relationChanges { identifier type }
        archived trashed
"""
_HISTORY_QUERY = f"""
query IssueHistory($id: String!, $first: Int, $after: String) {{
  issue(id: $id) {{
    history(first: $first, after: $after) {{ {PAGE_INFO} nodes {{ {_HISTORY_FIELDS} }} }}
  }}
}}
"""


@click.command("history")
@click.argument("issue_id")
def history(issue_id: str) -> None:
    """Show who changed what on an issue, oldest first."""
    nodes = paginate(_HISTORY_QUERY, {"id": issue_id, "first": 100}, ["issue", "history"])
    if not nodes:
        click.echo("no history")
        return
    for node in sorted(nodes, key=lambda n: n.get("createdAt") or ""):
        changes = "; ".join(_changes(node))
        click.echo(f"{node.get('createdAt')}  {_actor(node)}  {changes}")


def _actor(node: dict) -> str:
    """Name who made a history change; integrations appear as bots, automation as system."""
    if name := (node.get("actor") or {}).get("name"):
        return name
    if name := (node.get("botActor") or {}).get("name"):
        return f"{name} (bot)"
    return "system"


def _changes(node: dict) -> list[str]:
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
