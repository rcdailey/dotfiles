"""Direct HTTP fetch with content extraction via trafilatura."""

from __future__ import annotations

import json
import re
import time

import click
import trafilatura
from curl_cffi.requests import get as _http_get
from curl_cffi.requests.exceptions import ConnectionError as _CurlConnError
from curl_cffi.requests.exceptions import RequestException, Timeout
from lxml import html as lxml_html

from research._browser import fetch_with_browser

_TIMEOUT = 15.0
_RETRY_DELAY = 1.5  # seconds before retry attempt

# Identifies this tool honestly when a site challenges browser-like clients. Anubis (used by
# kernel.org and many other open-source hosts) challenges only User-Agents containing "Mozilla"
# and lets other low-harm clients through, but denies an empty User-Agent; lore.kernel.org also
# rejects curl's default one. See https://anubis.techaro.lol/docs/design/how-anubis-works.
_TOOL_USER_AGENT = "research/0.1 (+https://github.com/rcdailey/dotfiles)"

# Content-Type prefixes that indicate a binary/file response, not a web page.
_FILE_CONTENT_TYPES = (
    "application/pdf",
    "application/octet-stream",
    "application/zip",
    "application/gzip",
    "application/x-tar",
    "image/",
    "audio/",
    "video/",
)

# Server responses ask clients to wait before retrying; honor short waits only so a fetch stays
# within the caller's 120s command timeout. Some servers report the remaining seconds in
# x-ratelimit-reset rather than Retry-After.
_MAX_RATE_LIMIT_WAIT = 60.0

# Title markers that indicate a bot-challenge interstitial; checked on any page.
_CHALLENGE_TITLE_MARKERS = (
    "just a moment",
    "attention required",
    "security verification",
    "checking your browser",
    "making sure you're not a bot",
    "ddos-guard",
    # Reddit's login wall for logged-out clients
    "accounts are required to access",
)

# Body markers that indicate a bot-challenge page. Only checked on small
# documents: real content pages routinely contain these substrings in JS
# bundles and i18n strings (e.g. "CaptchaProvider", "Captcha verification
# failed"), while challenge interstitials are small standalone pages.
_CHALLENGE_BODY_MARKERS = (
    "security verification",
    "checking your browser",
    "just a moment",
    "cf-challenge",
    "cf_chl_",
    "challenge-platform",
    "captcha",
    "anubis",
    "proof-of-work",
    "ddos-guard",
)
_CHALLENGE_BODY_MAX_CHARS = 50_000

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

# Elements that markup itself hides from readers. Script-driven hiding (e.g. version switchers)
# is invisible in static HTML and stays in the output.
_HIDDEN_XPATH = "//*[@hidden or @aria-hidden='true' or @style] | //template"
_HIDDEN_STYLES = ("display:none", "visibility:hidden")


def _is_hidden(element: lxml_html.HtmlElement) -> bool:
    if element.tag == "template" or "hidden" in element.attrib:
        return True
    if element.get("aria-hidden") == "true":
        return True
    style = element.get("style", "").replace(" ", "").lower()
    return any(hidden in style for hidden in _HIDDEN_STYLES)


def _extract(html_text: str) -> str | None:
    """Convert a page to markdown, excluding content its markup hides."""
    try:
        tree = lxml_html.fromstring(html_text)
    except Exception:  # noqa: BLE001
        tree = None
    if tree is not None:
        for element in tree.xpath(_HIDDEN_XPATH):
            if _is_hidden(element) and element.getparent() is not None:
                element.drop_tree()
    return trafilatura.extract(
        tree if tree is not None else html_text,
        output_format="markdown",
        include_links=True,
        include_tables=True,
    )


# Statuses that say the page does not exist. Other client errors (400 from an API that refuses
# browsers, 401, 403) block this client, and another client may still get through.
_MISSING_STATUSES = (404, 410)
# Response bodies short enough to explain a client error, such as an API's JSON error message.
_ERROR_BODY_TYPES = ("application/json", "text/plain")
_ERROR_BODY_CHARS = 200


class FetchError(Exception):
    """HTTP fetch or content extraction failed.

    `status` is set for HTTP error responses; `challenged` marks a fetch that ended on a
    bot-challenge page, where another crawler's "not found" is not evidence the page is missing.
    `extract_url`, when set, is the page a remote extractor should read in place of the requested
    URL, for sites whose requested host refuses every client but a full browser render.
    """

    def __init__(
        self,
        message: str,
        status: int | None = None,
        challenged: bool = False,
        extract_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.challenged = challenged
        self.extract_url = extract_url

    @property
    def page_missing(self) -> bool:
        """The server says the page does not exist; another fetcher cannot recover it."""
        return self.status in _MISSING_STATUSES


def _is_challenge_page(text: str) -> bool:
    """Return True if the response body looks like a bot-challenge page."""
    match = _TITLE_RE.search(text)
    if match:
        title = match.group(1).lower()
        if any(marker in title for marker in _CHALLENGE_TITLE_MARKERS):
            return True
    if len(text) > _CHALLENGE_BODY_MAX_CHARS:
        return False
    lower = text.lower()
    return any(marker in lower for marker in _CHALLENGE_BODY_MARKERS)


def is_challenge_markdown(markdown: str) -> bool:
    """Return True if extracted markdown is a bot-challenge page rather than the page itself.

    Judges only the first line, the page title in extracted output, because real pages also
    mention captchas or Anubis in their body.
    """
    first_line = next((line for line in markdown.splitlines() if line.strip()), "")
    title = first_line.lstrip("# ").lower()
    return any(marker in title for marker in _CHALLENGE_TITLE_MARKERS)


def _media_type(response: object) -> str:
    return response.headers.get("content-type", "").split(";")[0].strip().lower()


def _is_html_challenge(response: object) -> bool:
    return _media_type(response) == "text/html" and _is_challenge_page(response.text)


def _refetch_as_tool(url: str, reason: str) -> object | None:
    """Refetch a page that refused the browser identity, as a self-identified non-browser client.

    Returns None when that request is blocked too, leaving the next fallback to the caller;
    a missing page still raises, since no other client can recover it.
    """
    click.echo(f"[{reason}; retrying with a non-browser User-Agent]", err=True)
    try:
        response = fetch_response(url, as_browser=False)
    except FetchError as e:
        if e.page_missing:
            raise
        return None
    return None if _is_html_challenge(response) else response


def _rate_limit_wait(response: object) -> float | None:
    """Seconds a 429 response asks the client to wait, when short enough to honor."""
    if response.status_code != 429:
        return None
    for header in ("retry-after", "x-ratelimit-reset"):
        try:
            wait = float(response.headers.get(header, ""))
        except ValueError:
            continue
        return wait + 1 if wait <= _MAX_RATE_LIMIT_WAIT else None
    return None


def _http_error(response: object) -> str:
    """Name the status with the server's own explanation: a short message body, or an HTML
    page's title, which can show the error is a real page (a search with no results)."""
    message = f"HTTP {response.status_code}"
    if _media_type(response).startswith(_ERROR_BODY_TYPES):
        detail = response.text
    elif match := _TITLE_RE.search(response.text):
        detail = f"page title {match.group(1).strip()!r}"
    else:
        return message
    detail = " ".join(detail.split())[:_ERROR_BODY_CHARS]
    return f"{message}: {detail}" if detail else message


def fetch_response(url: str, *, as_browser: bool = True) -> object:
    """Fetch URL and return response; raises FetchError on failure.

    By default presents Safari's TLS fingerprint and headers, which servers that reject
    non-browser handshakes require; `as_browser=False` sends curl's own handshake with
    `_TOOL_USER_AGENT` instead.

    Retries once after a short delay on timeout or HTTP 5xx, and after the
    server's requested wait on HTTP 429 when that wait is short. Other errors
    (4xx, connection refused) fail immediately.
    """
    identity = (
        {"impersonate": "safari"} if as_browser else {"headers": {"User-Agent": _TOOL_USER_AGENT}}
    )
    for attempt in range(2):
        try:
            response = _http_get(
                url,
                allow_redirects=True,
                timeout=_TIMEOUT,
                **identity,
            )
            if response.status_code >= 400:
                if response.status_code >= 500 and attempt == 0:
                    time.sleep(_RETRY_DELAY)
                    continue
                wait = _rate_limit_wait(response)
                if wait is not None and attempt == 0:
                    click.echo(f"[rate limited; retrying in {wait:.0f}s]", err=True)
                    time.sleep(wait)
                    continue
                raise FetchError(
                    _http_error(response),
                    response.status_code,
                    challenged=_is_html_challenge(response),
                )
            return response
        except Timeout as e:
            if attempt == 0:
                time.sleep(_RETRY_DELAY)
                continue
            raise FetchError("timeout") from e
        except _CurlConnError as e:
            raise FetchError(f"URL unreachable: {e}") from e
        except RequestException as e:
            raise FetchError(f"URL unreachable: {e}") from e
    raise FetchError("timeout")  # unreachable; satisfies type checker


def _pretty_json(text: str) -> str:
    """Indent JSON so `find` matches individual keys by line instead of one huge line."""
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except json.JSONDecodeError:
        return text


def fetch_markdown(url: str) -> str:
    """Fetch a URL directly and extract content as clean markdown.

    Raises FetchError on network errors, non-HTML responses, or when
    content extraction fails. When the response looks like a bot-challenge
    page, retries as a self-identified non-browser client, then with a
    headless browser.
    """
    # Imported here because the site handlers build on this module's fetch primitives.
    from research._reddit import fetch_thread, reddit_thread
    from research._stackexchange import fetch_post, stackexchange_post

    if thread := reddit_thread(url):
        return fetch_thread(*thread)
    if post := stackexchange_post(url):
        return fetch_post(*post)

    try:
        response = fetch_response(url)
        if _is_html_challenge(response):
            response = _refetch_as_tool(url, "challenge page detected") or response
    except FetchError as e:
        refused = e.status is not None and 400 <= e.status < 500 and e.status != 429
        if not refused or e.page_missing:
            raise
        response = _refetch_as_tool(url, f"HTTP {e.status}")
        if response is None:
            raise

    content_type = response.headers.get("content-type", "")
    if any(content_type.startswith(t) for t in _FILE_CONTENT_TYPES):
        raise FetchError("URL serves a file, not an HTML page; try `research pdf URL` instead")

    media_type = content_type.split(";")[0].strip().lower()
    if media_type == "text/plain":
        return response.text
    if media_type == "application/json" or media_type.endswith("+json"):
        return _pretty_json(response.text)

    if _is_challenge_page(response.text):
        click.echo("[browser fallback: challenge page detected]", err=True)
        try:
            html = fetch_with_browser(url)
        except Exception as e:
            raise FetchError(f"browser fallback failed: {e}", challenged=True) from e
        if _is_challenge_page(html):
            raise FetchError("browser fallback failed: still a challenge page", challenged=True)
        markdown = _extract(html)
        if not markdown:
            raise FetchError("browser fallback failed: no content extracted")
        return markdown

    markdown = _extract(response.text)
    if markdown:
        return markdown

    # trafilatura found nothing; page likely requires JS rendering.
    click.echo("[browser fallback: no content extracted from static HTML]", err=True)
    try:
        html = fetch_with_browser(url)
    except Exception as e:
        raise FetchError(f"no content extracted (browser fallback failed: {e})") from e
    markdown = _extract(html)
    if not markdown:
        raise FetchError("no content extracted (page may require JavaScript)")
    return markdown
