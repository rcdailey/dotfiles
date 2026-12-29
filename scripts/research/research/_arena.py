"""Arena (arena.ai, formerly LMArena) rankings, read from the dataset Arena publishes.

Leaderboard pages draw their rankings with scripts, so extraction returns only the site's menu.
Arena publishes the same tables on Hugging Face as `lmarena-ai/leaderboard-dataset`, one subset per
arena with a `category` column for its sub-rankings. The mapping below was checked against scores
shown on indexed Arena pages in December 2026. Pages that match no table (model pages, or rankings
Arena does not publish) are left to ordinary page fetching.
"""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, quote, urlparse

import click

from research._fetch import FetchError, fetch_response, markdown_table
from research._search_results import url_key

_DATASET = "lmarena-ai/leaderboard-dataset"
_API = f"https://datasets-server.huggingface.co/filter?dataset={quote(_DATASET, safe='')}"
_PAGE_ROWS = 100  # the API's maximum

# Page names mapped to dataset subsets.
_SUBSETS = {
    "text": "text",
    "vision": "vision",
    "document": "document",
    "search": "search",
    "webdev": "webdev",
    "image-to-webdev": "webdev",
    "text-to-image": "text_to_image",
    "image-edit": "image_edit",
    "text-to-video": "text_to_video",
    "image-to-video": "image_to_video",
    "video-edit": "video_edit",
    "agent": "agent_capability",
}
# Style control discounts answers preferred for length and formatting. These arenas publish both
# scorings, and each page shows one of them unless its `scoring` parameter asks for the other.
_DEFAULT_SCORING = {
    "text": "style-control",
    "vision": "style-control",
    "document": "raw",
    "search": "raw",
}
# Categories the dataset names differently from the page; the rest differ only in `-` and `_`.
_CATEGORIES = {
    ("vision", "creative-writing"): "creative_writing_vision",
    ("webdev", "html"): "webdev-html",
    ("webdev", "react"): "webdev-react",
    ("image-to-webdev", "overall"): "image_to_webdev",
    ("image-edit", "single-image"): "overall",
    ("image-edit", "single-image-agentic"): "agentic",
    ("image-edit", "multi-image"): "multi_image_edit",
    ("image-edit", "multi-image-agentic"): "multi_image_edit_agentic",
}
_HEADER = ["Rank", "Model", "Organization", "License", "Score", "Score interval", "Based on"]
_PATH_RE = re.compile(
    r"^/leaderboard/(?:(?:chat|code|image|video)/)?([a-z-]+)(?:/([a-z0-9-]+))?/?$"
)


def arena_table(url: str) -> tuple[str, str] | None:
    """Return the dataset (subset, category) an Arena leaderboard page would show.

    The category may not exist in the dataset; `fetch_arena_table` settles that. Query parameters
    can change the ranking (`rankBy=labs` ranks companies), so any but the known ones return None;
    `url_key` has dropped those that only track visits.
    """
    parsed = urlparse(url)
    match = _PATH_RE.match(parsed.path) if parsed.hostname == "arena.ai" else None
    if not match or match[1] not in _SUBSETS:
        return None
    arena, category = match[1], match[2] or "overall"
    subset = _SUBSETS[arena]
    options = dict(parse_qsl(urlparse(url_key(url)).query, keep_blank_values=True))
    if options.pop("rankBy", "models") != "models":
        return None
    if arena in _DEFAULT_SCORING:
        scoring = options.pop("scoring", _DEFAULT_SCORING[arena])
        if scoring not in ("raw", "style-control"):
            return None
        subset += "_style_control" if scoring == "style-control" else ""
    if options:
        return None
    return subset, _CATEGORIES.get((arena, category), category.replace("-", "_"))


def fetch_arena_table(subset: str, category: str) -> str | None:
    """Render the latest ranking as a markdown table, or None when the dataset cannot supply it."""
    try:
        rows = _rows(subset, category)
        if not rows:
            return None
        published = rows[0]["leaderboard_publish_date"]
        table = markdown_table([_HEADER, *map(_cells, rows)])
    except (FetchError, KeyError, TypeError, ValueError) as e:
        reason = e if isinstance(e, FetchError) else "unexpected response"
        click.echo(f"[Arena dataset failed: {reason}; reading the page itself]", err=True)
        return None
    return (
        f"# Arena leaderboard: {subset}, category {category}\n"
        f"Published {published} | {len(rows)} models\n"
        f"Source: Arena's dataset https://huggingface.co/datasets/{_DATASET}\n\n{table}"
    )


def _rows(subset: str, category: str) -> list[dict]:
    where = quote(f"\"category\"='{category}'")
    query = f"{_API}&config={subset}&split=latest&where={where}&orderby={quote('"rank"')}"
    rows: list[dict] = []
    while True:
        url = f"{query}&offset={len(rows)}&length={_PAGE_ROWS}"
        payload = json.loads(fetch_response(url, as_browser=False).text)
        page = [entry["row"] for entry in payload["rows"]]
        rows += page
        if len(rows) >= payload["num_rows_total"]:
            return rows
        if not page:
            raise FetchError(f"only {len(rows)} of {payload['num_rows_total']} rows returned")


def _cells(row: dict) -> list[str]:
    # The agent arena scores sessions on an index; the others rate votes between two answers.
    if "index_score" in row:
        score, low, high = (row[f"index_score{part}"] for part in ("", "_ci_lower", "_ci_upper"))
        sample = f"{row['session_count']:.0f} sessions"
    else:
        score, low, high = (row[f"rating{part}"] for part in ("", "_lower", "_upper"))
        sample = f"{row['vote_count']:.0f} votes"
    names = [str(row[key]) for key in ("rank", "model_name", "organization", "license")]
    return [*names, f"{score:.0f}", f"{low:.0f} to {high:.0f}", sample]
