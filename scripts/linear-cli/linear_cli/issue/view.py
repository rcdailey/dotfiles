"""`issue view`: one or more issues in full, each with its edit file."""

from __future__ import annotations

import click

from linear_cli._edit_file import write_edit_file
from linear_cli._errors import LinearError
from linear_cli._graphql import execute, nested_nodes, paginate
from linear_cli._models import Comment, Issue, priority_label
from linear_cli._queries import COMMENTS_QUERY, ISSUE_CHILD_FIELDS, ISSUE_QUERY
from linear_cli._render import echo_comments, echo_issue_summary, estimate_text, issue_times_text


@click.command("view")
@click.argument("issue_ids", nargs=-1, required=True)
@click.option("--comments", "include_comments", is_flag=True, help="Include issue comments.")
def view(issue_ids: tuple[str, ...], include_comments: bool) -> None:
    """View issues by ID or identifier (e.g. ENG-123 ENG-124)."""
    failed = False
    for index, issue_id in enumerate(issue_ids):
        if index:
            click.echo("")
        try:
            _view_one(issue_id, include_comments)
        except LinearError as exc:
            click.echo(f"error: {issue_id}: {exc}", err=True)
            failed = True
    if failed:
        raise SystemExit(1)


def _view_one(issue_id: str, include_comments: bool) -> None:
    """Print one issue, then write its edit file and print the path."""
    data = execute(ISSUE_QUERY, {"id": issue_id, "withComments": include_comments})
    node = data.get("issue")
    if not node:
        raise LinearError("issue not found")
    comment_nodes: list[dict] = []
    if include_comments:
        comment_nodes = paginate(
            COMMENTS_QUERY,
            {"issueId": issue_id, "first": 100},
            ["issue", "comments"],
            first_page=node.get("commentThread") or {},
        )
    node["children"] = {"nodes": nested_nodes(node, "issue.children", ISSUE_CHILD_FIELDS)}

    issue = Issue.from_graphql(node)
    comment_count = len(comment_nodes) if include_comments else issue.comment_count
    _echo_issue_header(issue, comment_count)
    _echo_issue_body(issue)
    if include_comments:
        click.echo("")
        if comment_nodes:
            click.echo(f"comments ({len(comment_nodes)}):")
            echo_comments([Comment.from_graphql(node) for node in comment_nodes])
        else:
            click.echo("no comments")
    try:
        path = write_edit_file(
            node["identifier"], node["updatedAt"], node["title"], issue.description or ""
        )
    except OSError as exc:
        click.echo(f"warning: edit file not written: {exc}", err=True)
        return
    click.echo("")
    click.echo(f"edit file: {path}")


def _echo_issue_header(issue: Issue, comment_count: int) -> None:
    """Print the issue's title, status line, labels, placement, URL, and timestamps."""
    click.echo(f"# {issue.title}")
    click.echo(
        f"{issue.identifier}  {issue.state_name} ({issue.state_type})  "
        f"[{priority_label(issue.priority)}]  "
        f"assignee: {issue.assignee_name or 'unassigned'}  "
        f"estimate: {estimate_text(issue.estimate)}  comments: {comment_count}"
    )
    if issue.labels:
        click.echo(f"labels: {', '.join(issue.labels)}")
    placement = []
    if issue.project_name:
        project_state = f" ({issue.project_state})" if issue.project_state else ""
        placement.append(f"project: {issue.project_name}{project_state}")
    if issue.milestone_name:
        placement.append(f"milestone: {issue.milestone_name}")
    if issue.parent_identifier:
        placement.append(f"parent: {issue.parent_identifier} {issue.parent_title}")
    if placement:
        click.echo("  ".join(placement))
    click.echo(f"url: {issue.url}")
    click.echo(issue_times_text(issue))


def _echo_issue_body(issue: Issue) -> None:
    """Print the issue's sub-issues in work order, its documents, and its description."""
    if issue.children:
        click.echo("")
        click.echo(f"sub-issues ({len(issue.children)}, in work order):")
        children = [Issue.from_graphql(child) for child in issue.children]
        children.sort(key=lambda c: (c.sub_issue_sort_order is None, c.sub_issue_sort_order or 0.0))
        for child in children:
            echo_issue_summary(child, indent="  ")
    if issue.documents:
        click.echo("")
        click.echo(f"documents ({len(issue.documents)}):")
        for doc in issue.documents:
            click.echo(f"  {doc.get('id')}  {doc.get('title')}")
    if issue.description:
        click.echo("")
        click.echo(issue.description)
