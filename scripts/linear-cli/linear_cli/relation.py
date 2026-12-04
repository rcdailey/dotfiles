"""Issue relation commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._errors import LinearError
from linear_cli._graphql import execute, mutate

_RELATIONS_QUERY = """
query IssueRelations($id: String!) {
  issue(id: $id) {
    relations { nodes { id type relatedIssue { id identifier title } } }
    inverseRelations { nodes { type issue { identifier title } } }
  }
}
"""
_CREATE_MUTATION = """
mutation IssueRelationCreate($input: IssueRelationCreateInput!) {
  issueRelationCreate(input: $input) { success issueRelation { id } }
}
"""
_DELETE_MUTATION = """
mutation IssueRelationDelete($id: String!) { issueRelationDelete(id: $id) { success } }
"""

RELATION_TYPES = ["blocks", "blocked-by", "related", "duplicate", "similar"]

# Linear's IssueRelationType enum has no "blockedBy": blocking is stored once, directionally, and
# "blocked by" is the same row read from the other issue. So the CLI keeps the term and resolves it
# by swapping the two issues.
_INVERSE_DISPLAY: dict[str, str] = {"blocks": "blocked-by"}


def _resolve(issue_id: str, type: str, related_id: str) -> tuple[str, str, str]:
    """Map a CLI relation type onto the API's directional form.

    Returns the issue that owns the relation, the API type, and the other issue.
    """
    if type.lower() == "blocked-by":
        return related_id, "blocks", issue_id
    return issue_id, type.lower(), related_id


def relation_input(issue_id: str, type: str, related_id: str) -> dict:
    """Return the IssueRelationCreateInput for a relation given in CLI terms."""
    source_id, api_type, target_id = _resolve(issue_id, type, related_id)
    return {"issueId": source_id, "relatedIssueId": target_id, "type": api_type}


def _names(issue: dict | None, ref: str) -> bool:
    """Return whether ``ref`` is the issue's identifier or UUID, ignoring case."""
    return ref.lower() in {((issue or {}).get(key) or "").lower() for key in ("id", "identifier")}


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """List, add, and remove issue relations."""


@cli.command("list")
@click.argument("issue_id")
def list_relations(issue_id: str) -> None:
    """List relations on an issue."""
    issue = execute(_RELATIONS_QUERY, {"id": issue_id}).get("issue")
    if not issue:
        raise LinearError(f"issue '{issue_id}' not found")

    # Linear stores each relation once, on the source issue. Read from the target's
    # inverseRelations, the other issue is under "issue" rather than "relatedIssue".
    rows = [
        (node.get("type") or "unknown", node.get("relatedIssue") or {})
        for node in (issue.get("relations") or {}).get("nodes", [])
    ]
    for node in (issue.get("inverseRelations") or {}).get("nodes", []):
        rel_type = node.get("type") or "unknown"
        rows.append((_INVERSE_DISPLAY.get(rel_type, rel_type), node.get("issue") or {}))

    if not rows:
        click.echo("no relations")
        return
    for rel_type, other in rows:
        click.echo(f"{rel_type}  {other.get('identifier')}  ({other.get('title')})")


@cli.command("add")
@click.argument("issue_id")
@click.argument("type", type=click.Choice(RELATION_TYPES, case_sensitive=False))
@click.argument("related_id")
def add_relation(issue_id: str, type: str, related_id: str) -> None:
    """Add a relation between two issues."""
    result = mutate(
        _CREATE_MUTATION,
        {"input": relation_input(issue_id, type, related_id)},
        "issueRelationCreate",
        "relation creation failed",
    )
    click.echo(f"relation created: {type}  {(result.get('issueRelation') or {}).get('id')}")


@cli.command("remove")
@click.argument("issue_id")
@click.argument("type", type=click.Choice(RELATION_TYPES, case_sensitive=False))
@click.argument("related_id")
def remove_relation(issue_id: str, type: str, related_id: str) -> None:
    """Remove a relation between two issues."""
    source_id, api_type, target_id = _resolve(issue_id, type, related_id)
    issue = execute(_RELATIONS_QUERY, {"id": source_id}).get("issue")
    if not issue:
        raise LinearError(f"issue '{source_id}' not found")

    relation_id = next(
        (
            node.get("id")
            for node in (issue.get("relations") or {}).get("nodes", [])
            if node.get("type") == api_type and _names(node.get("relatedIssue"), target_id)
        ),
        None,
    )

    if not relation_id:
        raise LinearError(f"relation '{type} {related_id}' not found on issue '{issue_id}'")

    mutate(
        _DELETE_MUTATION,
        {"id": relation_id},
        "issueRelationDelete",
        "relation removal failed",
    )
    click.echo(f"relation removed: {type}  {related_id}")
