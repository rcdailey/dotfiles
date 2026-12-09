"""List open Renovate and Dependabot PRs ranked for review."""

from __future__ import annotations

import re
from typing import Any

import click

from dependency_prs import _gh
from dependency_prs._errors import GhError
from dependency_prs._merge_method import BASE_REF_RULES, merge_method

# Logins of the Mend Renovate app, the self-hosted Renovate app, and Dependabot.
_AUTHORS = {"renovate", "renova-chan", "dependabot"}
_TYPE_RANK = {"major": 0, "unknown": 0, "minor": 1, "patch": 2}
_PAGE = 100

_LABEL_TYPE = re.compile(r"\b(major|minor|patch)\b", re.IGNORECASE)
_TITLE_TYPE = re.compile(r"\((major|minor|patch)\)", re.IGNORECASE)
# "1.2 -> 1.3", arrow characters Renovate uses, or Dependabot's "from 1.2 to 1.3".
_VERSIONS = re.compile(
    r"(v?\d+(?:\.\d+)*)(?: *(?:->|[\u2192\u279c\u2794]) *| +to +)(v?\d+(?:\.\d+)*)"
)
_BODY_NAME = re.compile(r"\[([^\]]+)\]\(")
_SECURITY_LABEL = re.compile(r"security|vulnerab", re.IGNORECASE)
_SKIP_MARKER = re.compile(r"<!-- upgrade-prs:skip head=([0-9a-f]{40}) -->")

_QUERY = (
    """query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    rebaseMergeAllowed squashMergeAllowed hasVulnerabilityAlertsEnabled
    vulnerabilityAlerts(states: OPEN, first: 100) {
      totalCount
      nodes { securityVulnerability { package { name } } securityAdvisory { ghsaId } }
    }
    pullRequests(states: OPEN, first: 100, orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      nodes {
        number title body createdAt headRefOid
        author { login }
        comments(last: 30) { nodes { body viewerDidAuthor } }
        labels(first: 20) { nodes { name } }
        commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
        """
    + BASE_REF_RULES
    + """
      }
    }
  }
}"""
)


@click.command()
@click.option("--repo", "-R", help="owner/name; default: the current directory's repository.")
def cli(repo: str | None) -> None:
    """List open Renovate and Dependabot PRs ranked for review.

    \b
    Order: security, major/unknown, minor, patch; oldest first within each.
    Output: header lines, then one line per PR:
      merge <base> <method>       one per PR base branch
      alerts unavailable          alerts disabled or unreadable; security then relies on labels
      truncated <prs|alerts> <n>  a list exceeded the query's 100-item page
      <number> <checks> <type>/<signal> <created> [security[=<ghsa>,...]] [base=<base>]
        [skip=<current|stale>] <author> <title> [<labels>]

    \b
    checks: fail (any check failed), pending (any unfinished), none (no checks), or pass.
    type/signal: best effort, first signal found wins: label, "(major)" style title suffix, then
      the version change in the title. unknown/none when nothing matches.
    security: the PR's package has an open Dependabot alert (=<GHSA IDs>), or a label mentions
      security. Packages come from title words and the linked names on the body's first line.
    method: what `merge` will use; rebase, else squash, else none. Merge commits are never used.
    base: shown only when PRs target more than one base branch.
    skip: the newest `<!-- upgrade-prs:skip head=<sha> -->` marker in the PR's last 30 comments
      written by you; current when <sha> is the PR's head commit, stale otherwise.
    Reads the 100 newest open PRs of any author; on `truncated prs`, the list is incomplete.
    """
    owner, name = _gh.resolve_repo(repo)
    response = _gh.graphql(_QUERY, {"owner": owner, "name": name})
    repository = (response.get("data") or {}).get("repository")
    if repository is None:
        raise GhError(f"GitHub query failed: {_gh.error_text(response)}")
    for line in _lines(repository):
        click.echo(line)


def _lines(repository: dict[str, Any]) -> list[str]:
    prs = [
        pr
        for pr in repository["pullRequests"]["nodes"]
        if (pr["author"] or {}).get("login") in _AUTHORS
    ]
    if not prs:
        return []
    bases = {pr["baseRef"]["name"]: pr["baseRef"] for pr in prs}
    lines = [f"merge {base} {merge_method(repository, bases[base])}" for base in sorted(bases)]

    pr_total = repository["pullRequests"]["totalCount"]
    if pr_total > _PAGE:
        lines.append(f"truncated prs {pr_total}")
    alerts = repository.get("vulnerabilityAlerts")
    if alerts and alerts["totalCount"] > _PAGE:
        lines.append(f"truncated alerts {alerts['totalCount']}")
    if not (repository["hasVulnerabilityAlertsEnabled"] and alerts):
        lines.append("alerts unavailable")

    advisories = [
        (a["securityVulnerability"]["package"]["name"], a["securityAdvisory"]["ghsaId"])
        for a in (alerts or {}).get("nodes", [])
    ]
    rows = [_row(pr, advisories) for pr in prs]
    rows.sort(key=lambda r: (not r["security"], _TYPE_RANK[r["type"]], r["created"]))
    show_base = len(bases) > 1
    lines.extend(_format(row, show_base=show_base) for row in rows)
    return lines


def _row(pr: dict[str, Any], advisories: list[tuple[str, str]]) -> dict[str, Any]:
    labels = [label["name"] for label in pr["labels"]["nodes"]]
    first_body_line = (pr["body"] or "").split("\n", 1)[0]
    names = set(pr["title"].split(" ")) | set(_BODY_NAME.findall(first_body_line))
    ghsa = sorted({ghsa for package, ghsa in advisories if package in names})
    update_type, signal = _update_type(pr["title"], labels)
    return {
        "number": pr["number"],
        "checks": _checks(pr),
        "type": update_type,
        "signal": signal,
        "created": pr["createdAt"],
        "advisories": ghsa,
        "security": bool(ghsa) or any(_SECURITY_LABEL.search(label) for label in labels),
        "base": pr["baseRef"]["name"],
        "skip": _skip(pr),
        "author": f"app/{pr['author']['login']}",
        "title": pr["title"],
        "labels": labels,
    }


def _format(row: dict[str, Any], *, show_base: bool) -> str:
    parts = [str(row["number"]), row["checks"], f"{row['type']}/{row['signal']}"]
    parts.append(row["created"][:10])
    if row["advisories"]:
        parts.append(f"security={','.join(row['advisories'])}")
    elif row["security"]:
        parts.append("security")
    if show_base:
        parts.append(f"base={row['base']}")
    if row["skip"]:
        parts.append(f"skip={row['skip']}")
    parts += [row["author"], row["title"]]
    if row["labels"]:
        parts.append(f"[{','.join(row['labels'])}]")
    return " ".join(parts)


def _update_type(title: str, labels: list[str]) -> tuple[str, str]:
    for label in labels:
        if match := _LABEL_TYPE.search(label):
            return match[1].lower(), "label"
    if match := _TITLE_TYPE.search(title):
        return match[1].lower(), "title"
    if match := _VERSIONS.search(title):
        return _semver_type(match[1], match[2]), "version"
    return "unknown", "none"


def _semver_type(old: str, new: str) -> str:
    a = old.removeprefix("v").split(".")
    b = new.removeprefix("v").split(".")
    if a[0] != b[0]:
        return "major"
    if a[1:2] != b[1:2]:
        return "minor"
    return "patch"


def _checks(pr: dict[str, Any]) -> str:
    commits = pr["commits"]["nodes"]
    rollup = commits[0]["commit"]["statusCheckRollup"] if commits else None
    state = (rollup or {}).get("state")
    if not state:
        return "none"
    if state == "SUCCESS":
        return "pass"
    if state in ("PENDING", "EXPECTED"):
        return "pending"
    return "fail"


def _skip(pr: dict[str, Any]) -> str | None:
    marked = [
        match[1]
        for comment in pr["comments"]["nodes"]
        if comment["viewerDidAuthor"] and (match := _SKIP_MARKER.search(comment["body"]))
    ]
    if not marked:
        return None
    return "current" if marked[-1] == pr["headRefOid"] else "stale"
