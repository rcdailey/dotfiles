"""Issue link (attachment) commands."""

from __future__ import annotations

import click

from linear_cli._click import HelpfulGroup
from linear_cli._errors import LinearError
from linear_cli._graphql import execute, mutate

_LINKS_QUERY = (
    "query Attachments($id: String!) { issue(id: $id) { attachments { nodes { title url } } } }"
)
_CREATE_MUTATION = """
mutation AttachmentCreate($input: AttachmentCreateInput!) {
  attachmentCreate(input: $input) { success attachment { title url } }
}
"""
_DELETE_MUTATION = (
    "mutation AttachmentDelete($id: String!) { attachmentDelete(id: $id) { success } }"
)


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """List, add, and remove URL links on issues."""


@cli.command("list")
@click.argument("issue_id")
def list_links(issue_id: str) -> None:
    """List URL links on an issue."""
    issue = execute(_LINKS_QUERY, {"id": issue_id}).get("issue")
    if not issue:
        raise LinearError(f"issue '{issue_id}' not found")

    nodes = (issue.get("attachments") or {}).get("nodes", [])
    if not nodes:
        click.echo("no links")
        return
    for link in nodes:
        title = link.get("title")
        click.echo(f"{title}: {link.get('url')}" if title else link.get("url"))


@cli.command("add")
@click.argument("issue_id")
@click.argument("url")
@click.option("--title", default=None, help="Optional display title for the link.")
def add_link(issue_id: str, url: str, title: str | None) -> None:
    """Add a URL link to an issue."""
    input_data: dict = {"issueId": issue_id, "url": url}
    if title:
        input_data["title"] = title

    result = mutate(
        _CREATE_MUTATION,
        {"input": input_data},
        "attachmentCreate",
        "link creation failed",
    )
    att = result.get("attachment") or {}
    label = att.get("title") or att.get("url", url)
    click.echo(f"link added: {label}")


@cli.command("remove")
@click.argument("link_id")
def remove_link(link_id: str) -> None:
    """Remove a link by its ID."""
    mutate(_DELETE_MUTATION, {"id": link_id}, "attachmentDelete", "link removal failed")
    click.echo(f"link removed: {link_id}")
