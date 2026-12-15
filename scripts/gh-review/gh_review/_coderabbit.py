"""CodeRabbit review-body conventions."""

from __future__ import annotations

import re

LOGIN = "coderabbitai"

# Findings not posted inline (quiet mode, outside-diff range, nitpicks) are collapsed into counted
# groups such as "Other comments: 1" or "Nitpick comments (3)".
_FINDINGS_GROUP = re.compile(r"\bcomments?\s*(?::\s*|\()\d+", re.IGNORECASE)
# Inside a findings group, per-file subgroups are counted too: "src/app.py: 2", "src/app.py (2)".
_COUNTED_SUMMARY = re.compile(r"(?::\s*\d+|\(\d+\))\s*$")
# Outside-diff findings sit in a callout, one block per finding, each summary ending with its
# location: "Major · Title · <code>path/file.sh:4-9</code>".
_FINDING_LOCATION = re.compile(r"<code>[^<]+:\d+(?:-\d+)?</code>\s*$")
# Findings grouped by severity under "Actionable comments" have a summary whose only text is the
# count; the severity is the alt text of a badge image: '<img alt="Major" src="..."/> 1'.
# Quiet-mode groups use the same shape, padded and with a separator:
# '&nbsp;<img alt="Additional comments"/> · 3'.
_BADGE_ALT = re.compile(r"<img\b[^>]*\balt=\"([^\"]+)\"", re.IGNORECASE)
# Under "Additional findings", each finding is its own block whose summary is a severity badge in
# <sub> followed by the finding title: '<sub><picture><img alt="Major" .../></picture></sub> Title'.
_SEVERITY_BADGE = re.compile(r"<sub><picture>.*?<img\b[^>]*\balt=\"([^\"]+)\"", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_BARE_COUNT = re.compile(r"(?:·\s*)?(\d+)")
_NBSP = re.compile(r"&nbsp;", re.IGNORECASE)
# The walkthrough comment collapses its merge-risk assessment: "Merge Risk: Moderate · ...".
_MERGE_RISK = re.compile(r"^Merge Risk:")


def render_details(summary: str, in_kept: bool) -> str | None:
    """Keep findings, their groups, and the merge risk; drop prompts, fix diffs, review info."""
    text = _NBSP.sub(" ", _TAG.sub("", summary)).strip()
    badge = _BADGE_ALT.search(summary)
    count = _BARE_COUNT.fullmatch(text)
    if badge and count:
        return f"{badge.group(1)}: {count.group(1)}"
    severity = _SEVERITY_BADGE.match(summary)
    if severity and text:
        return f"{severity.group(1)}: {text}"
    if (
        _FINDINGS_GROUP.search(summary)
        or _FINDING_LOCATION.search(summary)
        or _MERGE_RISK.match(text)
        or (in_kept and _COUNTED_SUMMARY.search(summary))
    ):
        return summary
    return None
