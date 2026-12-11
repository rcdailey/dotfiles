"""List PRs awaiting your review, with the deltas since your last pass."""

from __future__ import annotations

import re
import textwrap
from datetime import datetime

import click

from gh_review._click import RepoCommand
from gh_review._errors import GhError, die
from gh_review._gh import gh_graphql, split_repo
from gh_review._rebase import is_rebase_of
from gh_review._sanitize import is_bot, truncate_body
from gh_review._stack import OPEN_PRS_FIELDS, format_stack, stack_below, stack_parents

COMMENT_PREVIEW = 200

_TICKET_RE = re.compile(r"[A-Z]{2,}-\d+")

_INBOX_QUERY = (
    textwrap.dedent("""\
    query($owner:String!, $repo:String!) {
      viewer { login }
      repository(owner:$owner, name:$repo) {
        %s
        pullRequests(states:OPEN, first:50,
                     orderBy:{field:UPDATED_AT, direction:DESC}) {
          nodes {
            number title isDraft updatedAt baseRefName
            author { login __typename }
            commits(last:30) {
              totalCount
              nodes { commit { oid abbreviatedOid committedDate messageHeadline } }
            }
            reviews(first:50) {
              nodes { author { login __typename } submittedAt state commit { oid } }
            }
            reviewThreads(first:100) {
              nodes {
                isResolved
                comments(first:50) {
                  nodes { author { login __typename } createdAt body path }
                }
              }
            }
            comments(first:100) {
              nodes { author { login __typename } createdAt body }
            }
          }
        }
      }
    }""")
    % OPEN_PRS_FIELDS
)


def _parse(ts: str) -> datetime:
    """Parse a GitHub ISO-8601 timestamp into an aware datetime."""
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _ticket(title: str) -> str:
    """Extract a Linear/GitHub ticket key from a PR title, or '-'."""
    m = _TICKET_RE.search(title)
    return m.group(0) if m else "-"


def _my_last_review(reviews: list[dict], me: str) -> datetime | None:
    """Latest submission time of the viewer's own reviews, or None."""
    mine = [
        _parse(r["submittedAt"])
        for r in reviews
        if r["submittedAt"] and r["author"] and r["author"]["login"] == me
    ]
    return max(mine) if mine else None


def _standing_approval(reviews: list[dict], me: str) -> str | None:
    """Head commit of the viewer's approval while it is still their deciding review.

    Comment-only reviews never replace a decision; a later change request or a dismissal does.
    """
    decisions = [
        r
        for r in reviews
        if r["submittedAt"]
        and r["author"]
        and r["author"]["login"] == me
        and r["state"] != "COMMENTED"
    ]
    if not decisions:
        return None
    latest = max(decisions, key=lambda r: _parse(r["submittedAt"]))
    if latest["state"] != "APPROVED" or not latest["commit"]:
        return None
    return latest["commit"]["oid"]


def _rebases_approval(pr: dict, me: str, owner: str, name: str) -> bool:
    """True when every current commit repeats the patch of the viewer's standing approval."""
    approved = _standing_approval(pr["reviews"]["nodes"], me)
    commits = pr["commits"]
    if approved is None or commits["totalCount"] > len(commits["nodes"]):
        return False
    return is_rebase_of(owner, name, approved, [n["commit"]["oid"] for n in commits["nodes"]])


def _new_commits(commits: list[dict], since: datetime) -> list[dict]:
    """Commits landed after the given time, oldest first."""
    out = [c["commit"] for c in commits if _parse(c["commit"]["committedDate"]) > since]
    out.sort(key=lambda c: c["committedDate"])
    return out


def _is_other_human(comment: dict, me: str) -> bool:
    """True when a comment comes from a human who is not the viewer."""
    author = comment["author"]
    return bool(
        author
        and author["login"] != me
        and not is_bot(author["login"], author.get("__typename", ""))
    )


def _thread_followup(thread: dict, me: str) -> dict | None:
    """The newest human follow-up awaiting the viewer in one review thread.

    A thread qualifies only when it is unresolved and the viewer commented in
    it. Anything another human wrote after the viewer's own last comment is
    unanswered, so thread state, not a timestamp watermark, decides. Replies
    that arrive while a review is still pending would otherwise predate its
    submission time and never surface.
    """
    if thread["isResolved"]:
        return None
    nodes = thread["comments"]["nodes"]
    mine = [i for i, c in enumerate(nodes) if c["author"] and c["author"]["login"] == me]
    if not mine:
        return None
    later = [c for c in nodes[mine[-1] + 1 :] if _is_other_human(c, me)]
    if not later:
        return None
    path = next((c.get("path") for c in nodes if c.get("path")), None)
    return {**later[-1], "where": f"thread {path}" if path else "thread"}


def _new_comments(pr: dict, me: str, since: datetime) -> list[dict]:
    """Unanswered thread follow-ups plus PR-level comments since `since`.

    Bots and the viewer are excluded as authors.
    """
    out = [
        followup
        for thread in pr["reviewThreads"]["nodes"]
        if (followup := _thread_followup(thread, me))
    ]
    out += [
        {**c, "where": "pr comment"}
        for c in pr["comments"]["nodes"]
        if _is_other_human(c, me) and _parse(c["createdAt"]) > since
    ]
    out.sort(key=lambda c: c["createdAt"])
    return out


def _render(pr: dict, me: str, stack_below: list[int], owner: str, name: str) -> str | None:
    """Render one PR block, or None if it should not appear in the inbox."""
    if pr["isDraft"]:
        return None
    author = pr["author"]["login"] if pr["author"] else "unknown"
    if author == me or (pr["author"] and is_bot(author, pr["author"]["__typename"])):
        return None

    num = pr["number"]
    ticket = _ticket(pr["title"])
    header = f"#{num}  {{label}}  {author}  {ticket}  {pr['title'].strip()}"
    if stack_below:
        header += "\n  " + format_stack(stack_below)

    last = _my_last_review(pr["reviews"]["nodes"], me)
    if last is None:
        head = pr["commits"]["nodes"][-1]["commit"] if pr["commits"]["nodes"] else None
        head_date = head["committedDate"] if head else pr["updatedAt"]
        return header.format(label="NEW") + f"\n  never reviewed; head {head_date}"

    commits = _new_commits(pr["commits"]["nodes"], last)
    comments = _new_comments(pr, me, last)
    since = last.isoformat().replace("+00:00", "Z")
    rebased = bool(commits) and _rebases_approval(pr, me, owner, name)
    if rebased:
        commits = []
    rebase_note = f"  rebased since your review ({since}); every commit has the patch you approved"

    if not commits and not comments:
        detail = (
            rebase_note if rebased else f"  no new commits or comments since your review ({since})"
        )
        return header.format(label="SKIP") + "\n" + detail

    label = "RE-REVIEW" if commits else "REPLY"
    lines = [header.format(label=label)]
    if rebased:
        lines.append(rebase_note)
    if commits:
        lines.append(f"  {len(commits)} commit(s) since your review ({since}):")
        lines += [f"    - {c['abbreviatedOid']} {c['messageHeadline']}" for c in commits]
    if comments:
        lines.append(f"  {len(comments)} new comment(s):")
        for c in comments:
            body = truncate_body(" ".join(c["body"].split()), COMMENT_PREVIEW)
            lines.append(f"    - {c['author']['login']} ({c['where']}): {body}")
    return "\n".join(lines)


@click.command(cls=RepoCommand)
@click.argument("repo", metavar="[REPO]")
def cli(repo: str) -> None:
    """List open PRs awaiting your review and what changed since your last pass."""
    owner, name = split_repo(repo)
    try:
        data = gh_graphql(_INBOX_QUERY, owner=owner, repo=name)
    except GhError as exc:
        die(str(exc))

    me = data["data"]["viewer"]["login"]
    repository = data["data"]["repository"]
    parents = stack_parents(repository)
    blocks = [
        b
        for pr in repository["pullRequests"]["nodes"]
        if (
            b := _render(pr, me, stack_below(pr["number"], pr["baseRefName"], parents), owner, name)
        )
    ]

    if not blocks:
        click.echo(f"no open PRs awaiting your review in {repo}")
        return
    click.echo("\n\n".join(blocks))
