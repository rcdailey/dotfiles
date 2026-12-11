"""Detect pushes that only rebase a patch the viewer already approved."""

from __future__ import annotations

import re

from gh_review._errors import GhError
from gh_review._gh import gh_rest_json

# The commit endpoint returns at most this many files without pagination; a full page may be
# truncated, so it cannot prove two commits match.
_COMMIT_FILES_PAGE = 300
_LIST_COMMITS_MAX = 100
_HUNK_HEADER_RE = re.compile(r"^@@ .*$", re.MULTILINE)

type Fingerprint = tuple[tuple[str, str, str, str], ...]


def _fingerprint(owner: str, name: str, sha: str) -> Fingerprint | None:
    """One commit's own diff with hunk line numbers removed, or None when unknowable."""
    files = gh_rest_json("GET", f"repos/{owner}/{name}/commits/{sha}").get("files", [])
    if len(files) >= _COMMIT_FILES_PAGE:
        return None
    return tuple(
        sorted(
            (
                f["filename"],
                f.get("previous_filename") or "",
                f["status"],
                _HUNK_HEADER_RE.sub("@@", f["patch"]) if "patch" in f else f.get("sha") or "",
            )
            for f in files
        )
    )


def is_rebase_of(owner: str, name: str, approved_sha: str, current_shas: list[str]) -> bool:
    """True when the PR's current commits carry the same patches as the approved head.

    Pairs the current commits, oldest first, with the same number of commits ending at the
    approved head, and compares each commit's own diff. Only hunk line numbers are ignored, so
    moving the same commits onto a newer base matches. Conflict resolution, changed context
    lines, merge commits, and a reshaped commit list do not. Lookup failures count as a mismatch
    so a real change is never hidden.
    """
    if not current_shas or len(current_shas) > _LIST_COMMITS_MAX:
        return False
    try:
        history = gh_rest_json(
            "GET",
            f"repos/{owner}/{name}/commits?sha={approved_sha}&per_page={len(current_shas)}",
        )
        approved_shas = [c["sha"] for c in reversed(history)]
        if len(approved_shas) != len(current_shas):
            return False
        for old, new in zip(approved_shas, current_shas, strict=True):
            old_patch = _fingerprint(owner, name, old)
            if old_patch is None or old_patch != _fingerprint(owner, name, new):
                return False
    except GhError:
        return False
    return True
