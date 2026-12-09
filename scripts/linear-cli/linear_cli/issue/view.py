"""`issue view`: one or more issues in full, each with its edit file."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

import click

from linear_cli._edit_file import write_edit_file
from linear_cli._errors import LinearError
from linear_cli._graphql import PAGE_INFO, nested_nodes, paginate
from linear_cli._models import Comment, Issue, priority_label
from linear_cli._queries import COMMENT_FIELDS, COMMENTS_QUERY
from linear_cli._render import (
    cycle_dates_text,
    echo_comments,
    echo_issue_summary,
    estimate_text,
    issue_times_text,
)
from linear_cli._resolve import Batch

_CHILD_FIELDS = """
        identifier title subIssueSortOrder state { name } priority assignee { name }
        labels { nodes { name } } estimate createdAt startedAt completedAt updatedAt
        documents { nodes { id } }
"""

# $withComments embeds the first page of full comments under the "commentThread" alias; without
# it, the plain "comments" field carries only IDs for the count.
_ISSUE_FIELDS = f"""
    id identifier title description priority estimate url
    createdAt startedAt completedAt updatedAt
    state {{ name type }}
    assignee {{ name }}
    labels {{ nodes {{ name }} }}
    project {{ name state }}
    projectMilestone {{ name }}
    cycle {{ number name startsAt endsAt team {{ timezone }} }}
    parent {{ identifier title }}
    children {{ {PAGE_INFO} nodes {{ {_CHILD_FIELDS} }} }}
    documents {{ nodes {{ id title }} }}
    comments @skip(if: $withComments) {{ nodes {{ id }} }}
    commentThread: comments(first: 100) @include(if: $withComments) {{
      {PAGE_INFO} nodes {{ {COMMENT_FIELDS} }}
    }}
"""


@click.command("view")
@click.argument("issue_ids", nargs=-1, required=True)
@click.option("--comments", "include_comments", is_flag=True, help="Include issue comments.")
def view(issue_ids: tuple[str, ...], include_comments: bool) -> None:
    """View issues by ID or identifier (e.g. ENG-123 ENG-124)."""
    failed = False
    for index, (issue_id, get_node) in enumerate(_fetch(issue_ids, include_comments)):
        if index:
            click.echo("")
        try:
            _view_one(issue_id, get_node(), include_comments)
        except LinearError as exc:
            click.echo(f"error: {issue_id}: {exc}", err=True)
            failed = True
    if failed:
        raise SystemExit(1)


def _fetch(
    issue_ids: tuple[str, ...], include_comments: bool
) -> list[tuple[str, Callable[[], dict]]]:
    """Pair each issue ID with a getter for its node, fetching every issue in one request.

    Linear fails the whole request when any issue is missing, so on failure each getter fetches
    its own issue and raises that issue's error.
    """
    batch = Batch()
    getters = [_add_issue(batch, issue_id, include_comments) for issue_id in issue_ids]
    try:
        batch.run()
    except LinearError as exc:
        if len(issue_ids) == 1:
            return [(issue_ids[0], partial(_raise, exc))]
        getters = [partial(_fetch_one, issue_id, include_comments) for issue_id in issue_ids]
    return list(zip(issue_ids, getters, strict=True))


def _raise(error: LinearError) -> dict:
    raise error


def _add_issue(batch: Batch, issue_id: str, include_comments: bool) -> Callable[[], dict]:
    return batch.issue(issue_id, _ISSUE_FIELDS, {"withComments": ("Boolean!", include_comments)})


def _fetch_one(issue_id: str, include_comments: bool) -> dict:
    batch = Batch()
    get_node = _add_issue(batch, issue_id, include_comments)
    batch.run()
    return get_node()


def _view_one(issue_id: str, node: dict, include_comments: bool) -> None:
    """Print one issue, then write its edit file and print the path."""
    comment_nodes: list[dict] = []
    if include_comments:
        comment_nodes = paginate(
            COMMENTS_QUERY,
            {"issueId": issue_id, "first": 100},
            ["issue", "comments"],
            first_page=node.get("commentThread") or {},
        )
    node["children"] = {"nodes": nested_nodes(node, "issue.children", _CHILD_FIELDS)}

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
        path, warning = write_edit_file(node["identifier"], node["title"], issue.description or "")
    except OSError as exc:
        click.echo(f"warning: edit file not written: {exc}", err=True)
        return
    click.echo("")
    if warning:
        click.echo(f"warning: {warning}", err=True)
    click.echo(f"edit file: {path}")


def _echo_issue_header(issue: Issue, comment_count: int) -> None:
    """Print the issue's title, status line, labels, placement, URL, and timestamps."""
    click.echo(f"# {issue.title}")
    cycle = f"{issue.cycle.number} ({cycle_dates_text(issue.cycle)})" if issue.cycle else "none"
    click.echo(
        f"{issue.identifier}  {issue.state_name} ({issue.state_type})  "
        f"[{priority_label(issue.priority)}]  "
        f"assignee: {issue.assignee_name or 'unassigned'}  "
        f"estimate: {estimate_text(issue.estimate)}  cycle: {cycle}  comments: {comment_count}"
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
