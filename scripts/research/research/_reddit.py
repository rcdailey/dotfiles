"""Reddit thread retrieval from the Arctic Shift archive API.

Reddit refuses logged-out clients on every route a plain HTTP client can use: old.reddit.com
redirects to a login wall (since mid-2026), the .json API, comment partials, and our headless
browser get HTTP 403, and thread feeds were retired in November 2026. Arctic Shift archives posts
and comments within minutes of creation and serves them as JSON. When it cannot serve a thread,
the caller's remote extractor reads the www.reddit.com page, which still renders for it.

Arctic Shift collects through Reddit's Data API. Reddit announced the end of unregistered Data
API access in 2027; if Arctic Shift loses access, threads are left to the remote extractor alone.
"""

from __future__ import annotations

import json
import re
import time
from urllib.parse import urlparse

import click

from research._fetch import FetchError, fetch_response

_REDDIT_HOSTS = (
    "www.reddit.com",
    "reddit.com",
    "old.reddit.com",
    "new.reddit.com",
    "np.reddit.com",
)
_THREAD_PATH_RE = re.compile(r"^/r/([^/]+)/comments/([a-z0-9]+)", re.IGNORECASE)
_ARCTIC_SHIFT_API = "https://arctic-shift.photon-reddit.com/api"
# Arctic Shift answers HTTP 422 "Timeout. Maybe slow down a bit" to any request, even a lookup by
# ID, in bursts of 20-30 seconds while overloaded. Retries spaced across a burst usually succeed;
# the retries, shared by a thread's requests, leave room for the remote extractor within the
# caller's 120s command timeout.
_OVERLOADED_STATUS = 422
_OVERLOAD_RETRY_DELAY = 10.0
_OVERLOAD_RETRIES = 4


def reddit_thread(url: str) -> tuple[str, str] | None:
    """Return (subreddit, post id) when the URL points at a Reddit thread."""
    parsed = urlparse(url)
    if parsed.hostname not in _REDDIT_HOSTS:
        return None
    match = _THREAD_PATH_RE.match(parsed.path)
    return (match.group(1), match.group(2).lower()) if match else None


def fetch_thread(subreddit: str, post_id: str) -> str:
    """Render a thread from the Arctic Shift archive as markdown.

    Raises FetchError naming the www.reddit.com thread page as its `extract_url` when the archive
    cannot serve the thread.
    """
    try:
        return _fetch_arctic_shift_thread(subreddit, post_id)
    except FetchError as e:
        # A new error drops the archive's HTTP status: its 404 says nothing about the thread.
        raise FetchError(
            f"Arctic Shift: {e}",
            extract_url=f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/",
        ) from e


def _render_comment(author: str, score: object, date: str, body: str, depth: int) -> str:
    """Render one comment as markdown, nesting replies as one blockquote level per depth."""
    prefix = "> " * depth
    text = f"**u/{author}** (score {score}, {date})\n\n{body.strip()}"
    return "\n".join(f"{prefix}{line}".rstrip() for line in text.splitlines())


def _comments_section(rendered: list[str]) -> str:
    if not rendered:
        return "## Comments\n\nNo comments loaded."
    return "## Comments\n\n" + "\n\n".join(rendered)


def _utc_date(timestamp: object) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(float(timestamp or 0)))


def _arctic_shift_json(path: str, retries: int) -> tuple[list, int]:
    """Return the response's data list and the overload retries left for the thread's requests."""
    while True:
        try:
            response = fetch_response(f"{_ARCTIC_SHIFT_API}{path}")
            break
        except FetchError as e:
            if e.status != _OVERLOADED_STATUS or retries == 0:
                raise
        retries -= 1
        click.echo(f"[Arctic Shift overloaded; retrying in {_OVERLOAD_RETRY_DELAY:.0f}s]", err=True)
        time.sleep(_OVERLOAD_RETRY_DELAY)
    try:
        data = json.loads(response.text).get("data")
    except (json.JSONDecodeError, AttributeError) as e:
        raise FetchError(f"Arctic Shift returned invalid JSON: {e}") from e
    return (data if isinstance(data, list) else []), retries


def _arctic_shift_comments(children: list, depth: int, rendered: list[str]) -> None:
    """Flatten a Reddit-style comment listing depth-first; collapsed "more" stubs are skipped."""
    for child in children:
        if child.get("kind") != "t1":
            continue
        comment = child.get("data", {})
        rendered.append(
            _render_comment(
                comment.get("author", "[deleted]"),
                comment.get("score", "?"),
                _utc_date(comment.get("created_utc")),
                comment.get("body", ""),
                depth,
            )
        )
        replies = comment.get("replies")
        if isinstance(replies, dict):
            _arctic_shift_comments(replies.get("data", {}).get("children", []), depth + 1, rendered)


def _fetch_arctic_shift_thread(subreddit: str, post_id: str) -> str:
    """Render a thread from the Arctic Shift archive; raises FetchError when it is not archived."""
    posts, retries = _arctic_shift_json(f"/posts/ids?ids={post_id}", _OVERLOAD_RETRIES)
    if not posts:
        raise FetchError("thread not in Arctic Shift archive")
    post = posts[0]
    parts = [
        f"# {post.get('title', '').strip()}",
        (
            f"r/{post.get('subreddit', subreddit)} | u/{post.get('author', '[deleted]')} | "
            f"{_utc_date(post.get('created_utc'))} | score {post.get('score', '?')} | "
            f"{post.get('num_comments', '?')} comments | source: Arctic Shift archive"
        ),
    ]
    if not post.get("is_self", True) and post.get("url"):
        parts.append(f"Link: {post['url']}")
    if post.get("selftext", "").strip():
        parts.append(post["selftext"].strip())
    comments, _ = _arctic_shift_json(f"/comments/tree?link_id={post_id}&limit=9999", retries)
    rendered: list[str] = []
    _arctic_shift_comments(comments, 0, rendered)
    return "\n\n".join(parts) + f"\n\n---\n\n{_comments_section(rendered)}"
