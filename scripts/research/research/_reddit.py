"""Reddit thread retrieval: Reddit's app API live, the Arctic Shift archive as fallback.

Reddit refuses logged-out web clients: old.reddit.com redirects to a login wall (since mid-2026),
the .json API, the web client's comment partials, and our headless browser get HTTP 403, and
thread feeds were retired in November 2026. Reddit's Android app still reads threads through a
GraphQL API with an anonymous token, so this module poses as that app. That is a terms-of-service
gray area that risks only an IP block, since no account is involved.

Arctic Shift archives posts within minutes but comments a day or two late, and collects through
Reddit's Data API, whose unregistered access Reddit ends in 2027. When neither source serves a
thread, the caller's remote extractor reads the www.reddit.com page, often a copy indexed before
the thread had comments.
"""

from __future__ import annotations

import base64
import json
import re
import time
import uuid
from urllib.parse import urlparse

import click
from curl_cffi import CurlHttpVersion
from curl_cffi.requests import post as _http_post
from curl_cffi.requests.exceptions import RequestException

from research._fetch import FetchError, fetch_response

_REDDIT_HOSTS = (
    "www.reddit.com",
    "reddit.com",
    "old.reddit.com",
    "new.reddit.com",
    "np.reddit.com",
)
_THREAD_PATH_RE = re.compile(r"^/r/([^/]+)/comments/([a-z0-9]+)", re.IGNORECASE)

# The Android app's anonymous login and GraphQL API, as github.com/Nachtalb/redlib calls them
# (src/oauth.rs and src/backends/gql.rs). The API accepts only queries the app has registered, by
# hash, and Reddit replaces hashes with app releases: when a query starts failing, take its new
# hash from that project. Token and API requests need a browser TLS fingerprint, and the API
# refuses HTTP/2.
_TOKEN_URL = "https://www.reddit.com/auth/v2/oauth/access-token/loid"
_GQL_URL = "https://gql-fed.reddit.com/"
_APP_CLIENT_ID = "ohXpoqrZYub1kg"
_APP_USER_AGENT = "Reddit/Version 2026.42.0/Build 2642021/Android 15"
_POSTS_BY_IDS_HASH = "0e471495bcba33554b6c540b3cf1cae23dd5432a8b741dddc7fd6717dc2520a7"
_POST_COMMENTS_HASH = "314f29c2494fd78c7844ef2c6b09acb4bef5b37ab50b4ddc01691d6d5c8433f8"
# PostComments returns at most this many comments per request, nested to this depth.
_COMMENT_COUNT = 200
_COMMENT_DEPTH = 10
_APP_TIMEOUT = 15.0

_ARCTIC_SHIFT_API = "https://arctic-shift.photon-reddit.com/api"
# Arctic Shift answers HTTP 422 "Timeout. Maybe slow down a bit" to any request, even a lookup by
# ID, in bursts of 20-30 seconds while overloaded. Retries spaced across a burst sometimes
# succeed; the retries, shared by a thread's requests, are few because the live API is tried first.
_OVERLOADED_STATUS = 422
_OVERLOAD_RETRY_DELAY = 10.0
_OVERLOAD_RETRIES = 2
# The archive fetches comments a day or two after posting and updates scores and comment counts
# after about 36 hours.
_ARCHIVE_LAG_SECONDS = 2 * 24 * 3600


def reddit_thread(url: str) -> tuple[str, str] | None:
    """Return (subreddit, post id) when the URL points at a Reddit thread."""
    parsed = urlparse(url)
    if parsed.hostname not in _REDDIT_HOSTS:
        return None
    match = _THREAD_PATH_RE.match(parsed.path)
    return (match.group(1), match.group(2).lower()) if match else None


def fetch_thread(subreddit: str, post_id: str) -> str:
    """Render a thread as markdown from Reddit's app API, else from the Arctic Shift archive.

    Raises FetchError naming the www.reddit.com thread page as its `extract_url` when neither
    source serves the thread.
    """
    try:
        return _fetch_app_thread(post_id)
    except FetchError as e:
        live_error = e
        click.echo(f"[Reddit app API failed: {e}; trying Arctic Shift]", err=True)
    try:
        return _fetch_arctic_shift_thread(subreddit, post_id)
    except FetchError as e:
        # A new error drops the sources' HTTP statuses: their 404s say nothing about the page.
        raise FetchError(
            f"Reddit app API: {live_error}; Arctic Shift: {e}",
            extract_url=f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/",
        ) from e


def _render_comment(author: str, score: object, date: str, body: str, depth: int) -> str:
    """Render one comment as markdown, nesting replies as one blockquote level per depth."""
    prefix = "> " * depth
    text = f"**u/{author}** (score {score}, {date})\n\n{body.strip()}"
    return "\n".join(f"{prefix}{line}".rstrip() for line in text.splitlines())


def _comments_section(rendered: list[str], empty: str) -> str:
    if not rendered:
        return f"## Comments\n\n{empty}"
    return "## Comments\n\n" + "\n\n".join(rendered)


def _app_post(url: str, headers: dict[str, str], body: dict) -> dict:
    """POST JSON as Reddit's app and return the JSON response."""
    try:
        response = _http_post(
            url,
            headers=headers,
            json=body,
            impersonate="chrome",
            http_version=CurlHttpVersion.V1_1,
            timeout=_APP_TIMEOUT,
        )
    except RequestException as e:
        raise FetchError(f"URL unreachable: {e}") from e
    if response.status_code >= 400:
        raise FetchError(f"HTTP {response.status_code}")
    try:
        data = json.loads(response.text)
    except json.JSONDecodeError as e:
        raise FetchError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise FetchError("unexpected response")
    return data


def _app_headers() -> dict[str, str]:
    """Sign in anonymously as a new Android device and return its API request headers."""
    device = str(uuid.uuid4())
    headers = {
        "User-Agent": _APP_USER_AGENT,
        "client-vendor-id": device,
        "X-Reddit-Device-Id": device,
    }
    basic = base64.b64encode(f"{_APP_CLIENT_ID}:".encode()).decode()
    login = {**headers, "Authorization": f"Basic {basic}"}
    token = _app_post(_TOKEN_URL, login, {"scopes": ["*"]}).get("access_token")
    if not isinstance(token, str):
        raise FetchError("anonymous sign-in returned no token")
    return {**headers, "Authorization": f"Bearer {token}", "Accept": "application/json"}


def _app_query(headers: dict[str, str], operation: str, query_hash: str, variables: dict) -> dict:
    """Run one of the app's registered GraphQL queries and return its data."""
    body = {
        "operationName": operation,
        "variables": variables,
        "extensions": {"persistedQuery": {"version": 1, "sha256Hash": query_hash}},
    }
    query_headers = {
        **headers,
        "X-APOLLO-OPERATION-NAME": operation,
        "X-APOLLO-OPERATION-ID": query_hash,
    }
    response = _app_post(_GQL_URL, query_headers, body)
    data = response.get("data")
    if not isinstance(data, dict):
        raise FetchError(f"{operation} failed: {json.dumps(response.get('errors'))[:200]}")
    return data


def _author(node: dict) -> str:
    return (node.get("authorInfo") or {}).get("name") or "[deleted]"


def _fetch_app_thread(post_id: str) -> str:
    """Render a thread live from Reddit's app API."""
    headers = _app_headers()
    posts = _app_query(
        headers,
        "PostsByIds",
        _POSTS_BY_IDS_HASH,
        {
            "ids": [f"t3_{post_id}"],
            "includePostContentPostHint": True,
            "includePostContentThumbnailEnabled": True,
        },
    ).get("postsInfoByIds")
    # Logged out, Reddit withholds NSFW and gated posts as null.
    post = posts[0] if isinstance(posts, list) and posts else None
    if not isinstance(post, dict):
        raise FetchError("post withheld from logged-out clients or deleted")
    parts = [
        f"# {(post.get('postTitle') or '').strip()}",
        (
            f"r/{(post.get('subreddit') or {}).get('name', '?')} | u/{_author(post)} | "
            f"{(post.get('createdAt') or '')[:10]} | score {post.get('score', '?')} | "
            f"{post.get('commentCount', '?')} comments | source: Reddit"
        ),
    ]
    if not post.get("isSelfPost", True) and post.get("url"):
        parts.append(f"Link: {post['url']}")
    body = ((post.get("content") or {}).get("markdown") or "").strip()
    if body:
        parts.append(body)

    variables = {
        "id": f"t3_{post_id}",
        "sortType": "CONFIDENCE",
        "count": _COMMENT_COUNT,
        "maxDepth": _COMMENT_DEPTH,
        "includeConsistencyToken": False,
        "includePremiumAvatarTreatment": False,
    }
    data = _app_query(headers, "PostComments", _POST_COMMENTS_HASH, variables)
    forest = (data.get("postInfoById") or {}).get("commentForest") or {}
    rendered = []
    # Trees arrive depth-first; entries without a node are collapsed "more replies" stubs.
    for tree in forest.get("trees") or []:
        node = tree.get("node")
        if not isinstance(node, dict):
            continue
        rendered.append(
            _render_comment(
                _author(node),
                node.get("score", "?"),
                (node.get("createdAt") or "")[:10],
                ((node.get("content") or {}).get("markdown") or "[deleted]"),
                int(tree.get("depth") or 0),
            )
        )
    if (forest.get("pageInfo") or {}).get("hasNextPage"):
        rendered.append(f"[More comments exist beyond the first {_COMMENT_COUNT}.]")
    section = _comments_section(rendered, "No comments.")
    return "\n\n".join(parts) + f"\n\n---\n\n{section}"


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
    if time.time() - float(post.get("created_utc") or 0) < _ARCHIVE_LAG_SECONDS:
        parts.append(
            "[Archive note: this post is under 2 days old; its comments may be missing and its "
            "score and comment count stale.]"
        )
    comments, _ = _arctic_shift_json(f"/comments/tree?link_id={post_id}&limit=9999", retries)
    rendered: list[str] = []
    _arctic_shift_comments(comments, 0, rendered)
    section = _comments_section(rendered, "No comments in the Arctic Shift archive.")
    return "\n\n".join(parts) + f"\n\n---\n\n{section}"
