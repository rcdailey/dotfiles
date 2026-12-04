"""Issue comment commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._graphql import mutate, paginate
from linear_cli._models import Comment
from linear_cli._queries import COMMENTS_QUERY
from linear_cli._render import echo_comments

_CREATE_MUTATION = """
mutation CommentCreate($issueId: String!, $body: String!, $parentId: String) {
  commentCreate(input: { issueId: $issueId, body: $body, parentId: $parentId }) {
    success comment { id createdAt }
  }
}
"""
_UPDATE_MUTATION = """
mutation CommentUpdate($id: String!, $body: String!) {
  commentUpdate(id: $id, input: { body: $body }) { success comment { id updatedAt } }
}
"""
_DELETE_MUTATION = "mutation CommentDelete($id: String!) { commentDelete(id: $id) { success } }"


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """List, add, edit, and delete comments on Linear issues."""


@cli.command("list")
@click.argument("issue_id")
def list_comments(issue_id: str) -> None:
    """List comments on an issue."""
    nodes = paginate(COMMENTS_QUERY, {"issueId": issue_id, "first": 100}, ["issue", "comments"])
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
    result = mutate(_CREATE_MUTATION, variables, "commentCreate", "comment creation failed")
    comment = result.get("comment") or {}
    click.echo(f"comment created: {comment.get('id')}  at {comment.get('createdAt')}")


@cli.command("edit")
@click.argument("comment_id")
@click.option("--body", required=True, help="New comment body (markdown).")
def edit_comment(comment_id: str, body: str) -> None:
    """Edit an existing comment."""
    result = mutate(
        _UPDATE_MUTATION,
        {"id": comment_id, "body": body},
        "commentUpdate",
        "comment update failed",
    )
    comment = result.get("comment") or {}
    click.echo(f"comment updated: {comment.get('id')}  at {comment.get('updatedAt')}")


@cli.command("delete")
@click.argument("comment_id")
def delete_comment(comment_id: str) -> None:
    """Delete a comment by ID."""
    mutate(_DELETE_MUTATION, {"id": comment_id}, "commentDelete", "comment deletion failed")
    click.echo(f"comment deleted: {comment_id}")
