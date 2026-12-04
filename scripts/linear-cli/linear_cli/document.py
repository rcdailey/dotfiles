"""Document commands."""

from __future__ import annotations

import hashlib
from pathlib import Path

import click

from linear_cli._click import HelpfulGroup
from linear_cli._edit_file import check_edit_file, read_edit_file, read_markdown, write_edit_file
from linear_cli._errors import LinearError, die
from linear_cli._graphql import MAX_PAGE, PAGE_INFO, execute, paginate_limited
from linear_cli._models import Document
from linear_cli._queries import (
    DOCUMENT_CREATE_MUTATION,
    DOCUMENT_DELETE_MUTATION,
    DOCUMENT_LIST_FIELDS,
    DOCUMENT_QUERY,
    DOCUMENT_UPDATE_MUTATION,
    DOCUMENTS_QUERY,
)
from linear_cli._render import echo_more
from linear_cli._resolve import Batch, project_filter

_FILE = click.Path(exists=True, dir_okay=False, path_type=Path)


@click.group(cls=HelpfulGroup)
def cli() -> None:
    """List, view, create, update, and delete Linear documents."""


@cli.command("list")
@click.option("--project", "project_ref", default=None, help="Filter by project name or UUID.")
@click.option(
    "--limit", default=50, show_default=True, type=click.IntRange(1), help="Maximum documents."
)
def list_documents(project_ref: str | None, limit: int) -> None:
    """List documents."""
    doc_filter = {"project": project_filter(project_ref)} if project_ref else None
    batch = Batch()
    # The project check rides in the same request; an unknown project is an error, not an
    # empty list.
    get_project = batch.project_id(project_ref) if project_ref else None
    alias = batch.add(
        f"documents(first: $first, filter: $filter) {{ {PAGE_INFO} nodes {{ {DOCUMENT_LIST_FIELDS} }} }}",
        {"filter": ("DocumentFilter", doc_filter), "first": ("Int", min(limit + 1, MAX_PAGE))},
    )
    batch.run()
    if get_project:
        get_project()
    try:
        nodes, more = paginate_limited(
            DOCUMENTS_QUERY,
            {"filter": doc_filter, "first": MAX_PAGE},
            ["documents"],
            limit,
            first_page=batch.data.get(alias) or {},
        )
    except LinearError as exc:
        die(str(exc))

    if not nodes:
        click.echo("no documents found")
        return
    for node in nodes:
        doc = Document.from_graphql(node)
        parent = doc.project_name or doc.issue_identifier
        line = f"{doc.id}  {doc.title}"
        click.echo(f"{line}  [{parent}]" if parent else line)
    if more:
        echo_more(limit)


def _version(doc: Document) -> str:
    """Return the document's edit-file version: a hash of its title and content.

    Linear keeps a document's `updatedAt` unchanged when its content changes, so the timestamp
    cannot detect a newer edit.
    """
    text = f"{doc.title}\n{doc.content or ''}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _fetch_document(doc_id: str) -> Document:
    """Fetch one document; dies when the request fails or the document does not exist."""
    try:
        data = execute(DOCUMENT_QUERY, {"id": doc_id})
    except LinearError as exc:
        die(str(exc))
    node = data.get("document")
    if not node:
        die(f"document '{doc_id}' not found")
    return Document.from_graphql(node)


@cli.command("view")
@click.argument("doc_id")
def view_document(doc_id: str) -> None:
    """View a document by ID, then write its edit file and print the path."""
    doc = _fetch_document(doc_id)
    click.echo(f"# {doc.title}")
    if doc.issue_identifier:
        click.echo(f"issue:    {doc.issue_identifier} {doc.issue_title}")
    else:
        click.echo(f"project:  {doc.project_name or 'none'}")
    click.echo(f"creator:  {doc.creator_name or 'unknown'}")
    click.echo(f"updated:  {doc.updated_at}")
    click.echo(f"url:      {doc.url}")
    if doc.trashed:
        click.echo("status:   deleted (in trash); no edit file written")
    if doc.content:
        click.echo("")
        click.echo(doc.content)
    if doc.trashed:
        return
    try:
        path = write_edit_file(doc.id, _version(doc), doc.title, doc.content or "")
    except OSError as exc:
        click.echo(f"warning: edit file not written: {exc}", err=True)
        return
    click.echo("")
    click.echo(f"edit file: {path}")


@cli.command("create")
@click.option(
    "--issue", "issue_ref", required=True, help="Issue identifier (e.g. ENG-123) or UUID."
)
@click.option(
    "--from-file",
    "source_path",
    required=True,
    type=_FILE,
    help="Markdown file; its first '# ' line is the title, the rest the content. Left in place.",
)
def create_document(issue_ref: str, source_path: Path) -> None:
    """Create a document attached to an issue."""
    try:
        title, content = read_markdown(source_path)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        die(f"{source_path}: {exc}")
    batch = Batch()
    get_issue = batch.issue(issue_ref)
    batch.run()
    input_data = {"issueId": get_issue()["id"], "title": title, "content": content}
    try:
        data = execute(DOCUMENT_CREATE_MUTATION, {"input": input_data})
    except LinearError as exc:
        die(str(exc))
    result = data.get("documentCreate") or {}
    if not result.get("success"):
        die("document creation failed")
    doc = result.get("document") or {}
    click.echo(f"created document {doc.get('id')}  {doc.get('title')}")
    click.echo(doc.get("url"))


@cli.command("update")
@click.argument("doc_id")
@click.option(
    "--from-file",
    "edit_path",
    required=True,
    type=_FILE,
    help="Edit file from `document view`; sets title and content, then deletes the file.",
)
def update_document(doc_id: str, edit_path: Path) -> None:
    """Update a document's title and content from its edit file."""
    try:
        edit = read_edit_file(edit_path)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        die(f"{edit_path}: {exc}")
    current = _fetch_document(doc_id)
    if current.trashed:
        die(f"document '{doc_id}' is deleted (in trash); not updated")
    check_edit_file(edit, current.id, _version(current), f"document view {current.id}")
    input_data = {"title": edit.title, "content": edit.body}
    try:
        data = execute(DOCUMENT_UPDATE_MUTATION, {"id": current.id, "input": input_data})
    except LinearError as exc:
        die(str(exc))
    result = data.get("documentUpdate") or {}
    if not result.get("success"):
        die("document update failed")
    edit_path.unlink(missing_ok=True)
    doc = result.get("document") or {}
    click.echo(f"updated document {doc.get('id')}  {doc.get('title')}")


@cli.command("delete")
@click.argument("doc_id")
def delete_document(doc_id: str) -> None:
    """Delete a document by ID."""
    try:
        data = execute(DOCUMENT_DELETE_MUTATION, {"id": doc_id})
    except LinearError as exc:
        die(str(exc))
    if not (data.get("documentDelete") or {}).get("success"):
        die("document deletion failed")
    click.echo(f"document deleted: {doc_id}")
