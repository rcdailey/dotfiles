"""Find the open PRs a pull request is stacked on.

A PR is stacked on another when its base branch is that PR's head branch in the same repository.
Fork PRs and PRs whose head is the default branch (such as a release PR from `main`) never count
as stack members, because their head name only coincides with a base branch.

Ceiling: only the 100 most recently updated open PRs are indexed; a stack member outside them ends
the chain early. Paginate `OPEN_PRS_FIELDS` if a repository regularly exceeds that.
"""

from __future__ import annotations

OPEN_PRS_FIELDS = """\
defaultBranchRef { name }
openPrs: pullRequests(states:OPEN, first:100, orderBy:{field:UPDATED_AT, direction:DESC}) {
  nodes { number headRefName baseRefName isCrossRepository }
}"""


def stack_parents(repository: dict) -> dict[str, dict]:
    """Index the repository's open stackable PRs by head branch."""
    default = (repository.get("defaultBranchRef") or {}).get("name")
    return {
        pr["headRefName"]: pr
        for pr in repository["openPrs"]["nodes"]
        if not pr["isCrossRepository"] and pr["headRefName"] != default
    }


def stack_below(number: int, base_branch: str, parents: dict[str, dict]) -> list[int]:
    """Open PRs below this PR in its stack, bottom first."""
    below: list[int] = []
    seen = {number}
    parent = parents.get(base_branch)
    while parent and parent["number"] not in seen:
        below.append(parent["number"])
        seen.add(parent["number"])
        parent = parents.get(parent["baseRefName"])
    return below[::-1]


def format_stack(below: list[int]) -> str:
    """Render the `stacked on` line that the review command reads."""
    return "stacked on: " + " > ".join(f"#{n}" for n in below)
