"""Approve assessed dependency PRs, then merge each or enable auto-merge."""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from typing import Any

import click

from dependency_prs import _gh
from dependency_prs._errors import GhError
from dependency_prs._merge_method import BASE_REF_RULES, merge_method

# GitHub recomputes a PR's merge state lazily after an approval or a base branch change and
# reports UNKNOWN until it finishes, so poll until it settles.
_SETTLE_ATTEMPTS = 15
_SETTLE_DELAY_SECONDS = 2.0
_MERGEABLE = {"CLEAN", "HAS_HOOKS", "UNSTABLE"}
_TARGET = re.compile(r"(\d+):([0-9a-f]{40})")

_PR_QUERY = (
    """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    rebaseMergeAllowed squashMergeAllowed
    pullRequest(number: $number) {
      id state isDraft headRefOid mergeStateStatus
      viewerLatestReview { state }
      autoMergeRequest { enabledAt }
      """
    + BASE_REF_RULES
    + """
    }
  }
}"""
)
_APPROVE = """mutation($id: ID!, $head: GitObjectID!) {
  addPullRequestReview(input: {pullRequestId: $id, commitOID: $head, event: APPROVE}) {
    clientMutationId
  }
}"""
_MERGE = """mutation($id: ID!, $method: PullRequestMergeMethod!, $head: GitObjectID!) {
  mergePullRequest(input: {pullRequestId: $id, mergeMethod: $method, expectedHeadOid: $head}) {
    clientMutationId
  }
}"""
_AUTO_MERGE = """mutation($id: ID!, $method: PullRequestMergeMethod!, $head: GitObjectID!) {
  enablePullRequestAutoMerge(
    input: {pullRequestId: $id, mergeMethod: $method, expectedHeadOid: $head}
  ) {
    clientMutationId
  }
}"""


@dataclass(frozen=True)
class _Target:
    number: int
    head: str


@dataclass(frozen=True)
class _Snapshot:
    repository: dict[str, Any]
    pr: dict[str, Any]


def _parse_targets(
    _ctx: click.Context, _param: click.Parameter, values: tuple[str, ...]
) -> list[_Target]:
    targets = []
    for value in values:
        match = _TARGET.fullmatch(value)
        if match is None:
            raise click.BadParameter(f"{value!r} is not NUMBER:FULL_HEAD_SHA")
        targets.append(_Target(int(match[1]), match[2]))
    numbers = [t.number for t in targets]
    if len(set(numbers)) != len(numbers):
        raise click.BadParameter("a PR is listed more than once")
    return targets


@click.command()
@click.option("--repo", "-R", help="owner/name; default: the current directory's repository.")
@click.argument("targets", nargs=-1, required=True, callback=_parse_targets)
def cli(repo: str | None, targets: list[_Target]) -> None:
    """Approve assessed PRs, then merge each or enable auto-merge.

    \b
    TARGETS: NUMBER:HEAD_SHA, the full head commit the assessment covered.
    Refuses a PR whose head moved; GitHub also rejects the merge if the head moves during the call.
    Approves every PR first (skipped when your latest review approves), then merges one at a time
    with the method `list` reports. After waiting for GitHub to compute the PR's merge state, it
    merges at once when mergeable, otherwise enables auto-merge. A rerun merges a PR whose
    auto-merge never fired once GitHub reports it mergeable.

    \b
    Output: one line per PR, in argument order:
      #<number> merged (<method>)
      #<number> auto-merge enabled (<method>); GitHub reports <merge state>
      #<number> auto-merge already enabled; GitHub reports <merge state>
      #<number> already merged
      #<number> failed: <reason>
    Exits 1 when any PR failed.
    """
    owner, name = _gh.resolve_repo(repo)
    outcomes: dict[int, str] = {}
    approved: list[_Target] = []
    for target in targets:
        try:
            outcome = _approve(owner, name, target)
        except GhError as exc:
            outcome = f"failed: {exc}"
        if outcome is None:
            approved.append(target)
        else:
            outcomes[target.number] = outcome
    for target in approved:
        try:
            outcomes[target.number] = _merge(owner, name, target)
        except GhError as exc:
            outcomes[target.number] = f"failed: {exc}"

    for target in targets:
        click.echo(f"#{target.number} {outcomes[target.number]}")
    if any(outcome.startswith("failed") for outcome in outcomes.values()):
        sys.exit(1)


def _approve(owner: str, name: str, target: _Target) -> str | None:
    """Approve the PR unless it is already approved; return an outcome when it cannot merge."""
    snapshot = _fetch(owner, name, target)
    if (outcome := _blocker(snapshot, target)) is not None:
        return outcome
    if (snapshot.pr["viewerLatestReview"] or {}).get("state") != "APPROVED":
        _gh.mutate(_APPROVE, {"id": snapshot.pr["id"], "head": target.head})
    return None


def _merge(owner: str, name: str, target: _Target) -> str:
    snapshot = _fetch(owner, name, target)
    for _ in range(_SETTLE_ATTEMPTS - 1):
        if snapshot.pr["mergeStateStatus"] != "UNKNOWN":
            break
        time.sleep(_SETTLE_DELAY_SECONDS)
        snapshot = _fetch(owner, name, target)
    if (outcome := _blocker(snapshot, target)) is not None:
        return outcome

    pr = snapshot.pr
    status = pr["mergeStateStatus"]
    method = merge_method(snapshot.repository, pr["baseRef"])
    variables = {"id": pr["id"], "method": method.upper(), "head": target.head}
    if status in _MERGEABLE:
        _gh.mutate(_MERGE, variables)
        return f"merged ({method})"
    if status == "DIRTY":
        return "failed: conflicts with the base branch"
    if pr["autoMergeRequest"] is not None:
        return f"auto-merge already enabled; GitHub reports {status}"
    try:
        _gh.mutate(_AUTO_MERGE, variables)
    except GhError as exc:
        # GitHub refuses auto-merge for a PR that became mergeable after the read above.
        if "clean status" not in str(exc):
            raise
        _gh.mutate(_MERGE, variables)
        return f"merged ({method})"
    return f"auto-merge enabled ({method}); GitHub reports {status}"


def _fetch(owner: str, name: str, target: _Target) -> _Snapshot:
    response = _gh.graphql(_PR_QUERY, {"owner": owner, "name": name, "number": target.number})
    repository = (response.get("data") or {}).get("repository") or {}
    pr = repository.get("pullRequest")
    if pr is None:
        raise GhError(_gh.error_text(response) or f"PR #{target.number} not found")
    return _Snapshot(repository, pr)


def _blocker(snapshot: _Snapshot, target: _Target) -> str | None:
    """Return the outcome for a PR that must not be approved or merged, else None."""
    pr = snapshot.pr
    if pr["state"] == "MERGED":
        return "already merged"
    if pr["state"] != "OPEN":
        return f"failed: PR is {pr['state'].lower()}"
    if pr["headRefOid"] != target.head:
        return f"failed: head moved to {pr['headRefOid']} after assessment; reassess"
    if pr["isDraft"]:
        return "failed: PR is a draft"
    if merge_method(snapshot.repository, pr["baseRef"]) == "none":
        base = pr["baseRef"]["name"]
        return f"failed: base branch {base} allows neither rebase nor squash merges"
    return None
