"""Issue comment commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._errors import LinearError, die
from linear_cli._graphql import execute, paginate
from linear_cli._models import Comment
from linear_cli._queries import (
    COMMENT_CREATE_MUTATION,
    COMMENT_DELETE_MUTATION,
    COMMENT_UPDATE_MUTATION,
    COMMENTS_QUERY,
)
from linear_cli._render import echo_comments


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """List, add, edit, and delete comments on Linear issues."""


@cli.command("list")
@click.argument("issue_id")
def list_comments(issue_id: str) -> None:
    """List comments on an issue."""
    try:
        nodes = paginate(
            COMMENTS_QUERY,
            {"issueId": issue_id, "first": 100},
            ["issue", "comments"],
        )
    except LinearError as exc:
        die(str(exc))

    if not nodes:
        click.echo("no comments")
        return
    echo_comments([Comment.from_graphql(node) for node in nodes])


@cli.command("add")
@click.argument("issue_id")
@click.option("--body", required=True, help="Comment body (markdown).")
@click.option("--parent", "parent_id", default=None, help="Parent comment UUID for threading.")
def add_comment(issue_id: str, body: str, parent_id: str | None) -> None:
    """Add a comment to an issue."""
    variables: dict = {"issueId": issue_id, "body": body}
    if parent_id:
        variables["parentId"] = parent_id

    try:
        data = execute(COMMENT_CREATE_MUTATION, variables)
    except LinearError as exc:
        die(str(exc))

    result = data.get("commentCreate") or {}
    if not result.get("success"):
        die("comment creation failed")

    comment = result.get("comment") or {}
    click.echo(f"comment created: {comment.get('id')}  at {comment.get('createdAt')}")


@cli.command("edit")
@click.argument("comment_id")
@click.option("--body", required=True, help="New comment body (markdown).")
def edit_comment(comment_id: str, body: str) -> None:
    """Edit an existing comment."""
    try:
        data = execute(COMMENT_UPDATE_MUTATION, {"id": comment_id, "body": body})
    except LinearError as exc:
        die(str(exc))

    result = data.get("commentUpdate") or {}
    if not result.get("success"):
        die("comment update failed")

    comment = result.get("comment") or {}
    click.echo(f"comment updated: {comment.get('id')}  at {comment.get('updatedAt')}")


@cli.command("delete")
@click.argument("comment_id")
def delete_comment(comment_id: str) -> None:
    """Delete a comment by ID."""
    try:
        data = execute(COMMENT_DELETE_MUTATION, {"id": comment_id})
    except LinearError as exc:
        die(str(exc))
    if not (data.get("commentDelete") or {}).get("success"):
        die("comment deletion failed")
    click.echo(f"comment deleted: {comment_id}")
