"""The merge method a PR's base branch accepts."""

from __future__ import annotations

from typing import Any

# GraphQL selection on a PullRequest that merge_method reads.
BASE_REF_RULES = """baseRef { name rules(first: 50) { nodes { type parameters {
  ... on PullRequestParameters { allowedMergeMethods } } } } }"""


def merge_method(repository: dict[str, Any], base_ref: dict[str, Any]) -> str:
    """Return rebase, else squash, else none.

    Repository settings and every pull_request ruleset on the base branch must allow the method.
    Merge commits are never offered. ``repository`` needs ``rebaseMergeAllowed`` and
    ``squashMergeAllowed``; ``base_ref`` comes from ``BASE_REF_RULES``.
    """
    allowed = [
        method
        for method, setting in (("rebase", "rebaseMergeAllowed"), ("squash", "squashMergeAllowed"))
        if repository[setting]
    ]
    for rule in base_ref["rules"]["nodes"]:
        if rule["type"] != "PULL_REQUEST":
            continue
        rule_methods = {m.lower() for m in rule["parameters"]["allowedMergeMethods"]}
        allowed = [m for m in allowed if m in rule_methods]
    return allowed[0] if allowed else "none"
