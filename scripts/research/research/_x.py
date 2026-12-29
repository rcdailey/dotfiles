"""X (Twitter) post retrieval through FxTwitter, with vxTwitter as fallback.

X serves logged-out clients a page without the post, even in a browser. Two public services that
make X links previewable elsewhere return posts as JSON without an account. FxTwitter (operated by
the FxEmbed project, limited to 1000 requests per minute) also returns the author's thread and the
body of X articles, but since December 2026 it sometimes reports existing posts as unavailable, so
its "not found" is not evidence that a post is gone. X's own embed endpoints are no substitute:
they cut long posts at about 280 characters without saying so.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from urllib.parse import urlparse

import click

from research._fetch import FetchError, fetch_response

_X_HOSTS = ("x.com", "twitter.com")
# An author's /article/ link carries the id of the post holding the article; /i/article/ does not.
_POST_PATH_RE = re.compile(r"^/(?:(?:i/web|[^/]+)/status(?:es)?|(?!i/)[^/]+/article)/(\d+)")
_BLOCK_PREFIXES = {
    "header-one": "## ",
    "header-two": "### ",
    "header-three": "#### ",
    "blockquote": "> ",
    "unordered-list-item": "- ",
    "ordered-list-item": "1. ",
}


def x_post(url: str) -> str | None:
    """Return the post id when the URL points at an X post."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").removeprefix("www.").removeprefix("mobile.")
    match = _POST_PATH_RE.match(parsed.path) if host in _X_HOSTS else None
    return match.group(1) if match else None


def fetch_x_post(post_id: str) -> str:
    """Render a post as markdown, with the author's thread around it when FxTwitter serves it."""
    try:
        return _read_from(_fetch_fxtwitter, post_id)
    except FetchError as e:
        fx_error = e
        click.echo(f"[FxTwitter failed: {e}; trying vxTwitter]", err=True)
    try:
        return _read_from(_fetch_vxtwitter, post_id)
    except FetchError as e:
        # The services' 404s say nothing about the post, and neither does X's own answer to a
        # logged-out client, so the statuses are dropped and the fetch is marked as refused.
        raise FetchError(f"FxTwitter: {fx_error}; vxTwitter: {e}", refused=True) from e


def _read_from(service: Callable[[str], str], post_id: str) -> str:
    """Read a post from one service, treating a reply of unexpected shape as its failure."""
    try:
        return service(post_id)
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        raise FetchError("unexpected response") from e


def _json(url: str) -> dict:
    # Both services ask clients to identify themselves, and block shared browser User-Agents.
    response = fetch_response(url, as_browser=False)
    try:
        return json.loads(response.text)
    except json.JSONDecodeError as e:
        raise FetchError("no post data returned") from e


def _fetch_fxtwitter(post_id: str) -> str:
    payload = _json(f"https://api.fxtwitter.com/2/thread/{post_id}")
    linked = payload.get("status") or {}
    if linked.get("type") != "status":
        raise FetchError(f"post reported as {linked.get('reason', 'unavailable')}")
    thread = [post for post in payload.get("thread") or [] if post.get("type") == "status"]
    if len(thread) < 2 or linked["id"] not in [post["id"] for post in thread]:
        return _render_post(linked)
    parts = [f"Thread of {len(thread)} posts; the linked post is {linked['url']}"]
    return "\n\n---\n\n".join([*parts, *map(_render_post, thread)])


def _render_post(post: dict) -> str:
    author = post.get("author") or {}
    parts = [
        f"# {author.get('name')} (@{author.get('screen_name')}) on X",
        f"Source: {post.get('url')}",
        _meta(post.get("created_timestamp"), post, ("likes", "reposts", "quotes", "replies")),
    ]
    if parent := post.get("replying_to"):
        parts.append(f"Replying to @{parent.get('screen_name')}: {parent.get('url') or ''}".strip())
    parts.append(post.get("text") or "")
    if article := post.get("article"):
        parts.append(_render_article(article))
    if poll := post.get("poll"):
        choices = [f"- {c['label']}: {c['percentage']}%" for c in poll.get("choices") or []]
        parts.append("\n".join([f"Poll, {poll.get('total_votes')} votes:", *choices]))
    for item in (post.get("media") or {}).get("all") or []:
        parts.append(_render_media(item.get("type"), item.get("url"), item.get("altText")))
    if note := post.get("community_note"):
        parts.append(f"Community note: {note.get('text')}")
    if quote := post.get("quote"):
        is_post = quote.get("type") == "status"
        quoted = _render_post(quote) if is_post else f"(post {quote.get('reason', 'unavailable')})"
        parts.append(_quoted(quoted))
    return "\n\n".join(part for part in parts if part)


def _render_article(article: dict) -> str:
    """Render an X article, whose body is a list of Draft.js blocks."""
    content = article.get("content") or {}
    entities = {str(e["key"]): e["value"] for e in content.get("entityMap") or []}
    parts = [f"# {article.get('title')}"]
    for block in content.get("blocks") or []:
        text = (block.get("text") or "").strip()
        used = [entities.get(str(r["key"])) or {} for r in block.get("entityRanges") or []]
        extras = []
        for entity in used:
            data = entity.get("data") or {}
            if entity.get("type") == "TWEET":
                extras.append(f"https://x.com/i/status/{data.get('tweetId')}")
            else:
                extras.append(data.get("url") or data.get("markdown") or "")
        # Links follow the block's text: their positions count UTF-16 units, not characters.
        if line := " ".join(filter(None, [text, *extras])):
            parts.append(f"{_BLOCK_PREFIXES.get(block.get('type'), '')}{line}")
    return "\n\n".join(parts)


def _fetch_vxtwitter(post_id: str) -> str:
    # An unavailable post is answered with an HTML page, which `_json` rejects.
    post = _json(f"https://api.vxtwitter.com/i/status/{post_id}")
    if not post.get("tweetID"):
        raise FetchError("unexpected response")
    note = "(Read through vxTwitter, which omits the rest of a thread and the body of an article.)"
    return f"{_render_vx_post(post)}\n\n{note}"


def _render_vx_post(post: dict) -> str:
    parts = [
        f"# {post.get('user_name')} (@{post.get('user_screen_name')}) on X",
        f"Source: {post.get('tweetURL')}",
        _meta(post.get("date_epoch"), post, ("likes", "retweets", "replies")),
    ]
    if post.get("replyingTo"):
        parts.append(f"Replying to @{post['replyingTo']}")
    parts.append(post.get("text") or "")
    if article := post.get("article"):
        parts.append(f"## {article.get('title')}\n\n{article.get('preview_text')}")
    if poll := post.get("pollData"):
        choices = [f"- {o.get('name')}: {o.get('percent')}%" for o in poll.get("options") or []]
        parts.append("\n".join(["Poll:", *choices]))
    for item in post.get("media_extended") or []:
        parts.append(_render_media(item.get("type"), item.get("url"), item.get("altText")))
    if post.get("communityNote"):
        parts.append(f"Community note: {post['communityNote']}")
    if quote := post.get("qrt"):
        parts.append(_quoted(_render_vx_post(quote)))
    elif post.get("qrtURL"):
        parts.append(f"Quoted post: {post['qrtURL']}")
    return "\n\n".join(part for part in parts if part)


def _meta(timestamp: object, post: dict, counts: tuple[str, ...]) -> str:
    date = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(timestamp))) if timestamp else ""
    shown = [f"{post[count]} {count}" for count in counts if post.get(count) is not None]
    return " | ".join(filter(None, [date, *shown]))


def _render_media(kind: object, url: object, alt: object) -> str:
    return f"[{kind}{f': {alt}' if alt else ''}] {url}"


def _quoted(text: str) -> str:
    return "\n".join(f"> {line}".rstrip() for line in text.splitlines())
