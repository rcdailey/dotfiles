"""GitHub CLI calls: GraphQL requests and repository resolution."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any

from dependency_prs._errors import GhError


def check_deps() -> None:
    """Fail unless the gh CLI is installed."""
    if not shutil.which("gh"):
        raise GhError("gh CLI not found")


def graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    """Run a GraphQL request and return the whole response, including any ``errors``.

    gh exits nonzero when the response has errors, but partial data is still useful (a token
    without alert access still reads the PRs), so callers decide which errors are fatal.
    """
    payload = json.dumps({"query": query, "variables": variables})
    result = subprocess.run(
        ["gh", "api", "graphql", "--input", "-"],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        raise GhError(result.stderr.strip() or "GitHub GraphQL request failed") from None


def error_text(response: dict[str, Any]) -> str:
    """Join the messages of a GraphQL response's errors."""
    return "; ".join(e.get("message", str(e)) for e in response.get("errors") or [])


def mutate(query: str, variables: dict[str, Any]) -> None:
    """Run a GraphQL mutation; raise GhError when GitHub reports any error."""
    response = graphql(query, variables)
    if response.get("errors"):
        raise GhError(error_text(response))


def resolve_repo(repo: str | None) -> tuple[str, str]:
    """Return (owner, name) for ``owner/name``, or for the current directory's repository."""
    if repo is None:
        result = subprocess.run(
            ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise GhError(f"no --repo given and no repository here: {result.stderr.strip()}")
        repo = result.stdout.strip()
    owner, _, name = repo.partition("/")
    if not owner or not name:
        raise GhError(f"invalid repo {repo!r}; expected owner/name")
    return owner, name
