"""Direct HTTP fetch with content extraction via trafilatura."""

from __future__ import annotations

import copy
import json
import re
import time
from collections import Counter
from html import unescape
from itertools import groupby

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

# Pages that build their content with scripts extracted to 33-295 characters of menus, column
# headers, or "requires JavaScript" notices. A real page this short only costs a browser render.
_THIN_CHARS = 400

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


_TABLE_XPATH = (
    "//table[not(ancestor::nav or ancestor::header or ancestor::footer or ancestor::aside)]"
)
# Both leave out tables nested in a table, which are handled as tables of their own. $depth is the
# number of tables around the text of the cell's own table, counting that table.
_ROW_XPATH = "./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr"
_TEXT_XPATH = (
    ".//text()[count(ancestor::table) = $depth and not(ancestor::script or ancestor::style)]"
)
_LINE_BREAKING_TAGS = ("br", "p", "div")
# Rare ideographs (CJK Extension B). Trafilatura removes characters that Python calls unprintable,
# which rules out Unicode's private-use characters.
_MARKS = range(0x20000, 0x2A6DE)


def _flatten_lists_in_cells(tree: lxml_html.HtmlElement) -> None:
    """Turn lists inside table cells into plain text, because trafilatura empties those cells."""
    for element in tree.xpath("//*[self::td or self::th]//*[self::ul or self::ol or self::li]"):
        element.text = f" {element.text or ''}"
        element.tail = f" {element.tail or ''}"
        element.drop_tag()


def _copy_table(table: lxml_html.HtmlElement) -> lxml_html.HtmlElement:
    """Copy a table out of its page, separating words that only a line break keeps apart."""
    copied = copy.deepcopy(table)
    for element in copied.iter(*_LINE_BREAKING_TAGS):
        element.text = f" {element.text or ''}"
        element.tail = f" {element.tail or ''}"
    return copied


def _cell_text(cell: lxml_html.HtmlElement) -> str:
    """Return the text of a cell in a copied table."""
    return " ".join("".join(cell.xpath(_TEXT_XPATH, depth=1)).split())


def _span(cell: lxml_html.HtmlElement, attribute: str) -> int:
    value = cell.get(attribute, "").strip()
    return min(int(value), 1000) if value.isdecimal() else 1


def _table_rows(table: lxml_html.HtmlElement) -> list[list[str]]:
    """Return a table's text by row, repeating a cell in every row and column it spans.

    Leaves out columns in which no cell starts, so a cell declared wider than the table does not
    add columns to it.
    """
    rows: list[dict[int, str]] = []
    starts: set[int] = set()
    for _, section in groupby(table.xpath(_ROW_XPATH), key=lambda tr: tr.getparent()):
        section_rows = list(section)
        spanning: dict[int, tuple[str, int]] = {}  # column: text and the last row it covers
        for index, tr in enumerate(section_rows):
            row = {column: text for column, (text, last) in spanning.items() if index <= last}
            column = 0
            for cell in tr.iterchildren("td", "th"):
                while column in row:
                    column += 1
                starts.add(column)
                text = _cell_text(cell)
                # A rowspan of 0 covers the rest of the section.
                last = index + (_span(cell, "rowspan") or len(section_rows)) - 1
                for _ in range(_span(cell, "colspan") or 1):
                    row[column] = text
                    spanning[column] = (text, last)
                    column += 1
            rows.append(row)
    return [[row.get(column, "") for column in sorted(starts)] for row in rows]


def markdown_table(rows: list[list[str]]) -> str:
    """Render rows, the first being the header, and skip rows whose cells are all empty."""
    lines = [
        f"| {' | '.join(text.replace('|', r'\|') for text in row)} |" for row in rows if any(row)
    ]
    return "\n".join([lines[0], "|" + "---|" * len(rows[0]), *lines[1:]])


def _mark_cells(table: lxml_html.HtmlElement, mark: str) -> int:
    """Put ``mark`` in each cell that has text and return how many were marked.

    The mark goes into the cell's longest piece of text, because extraction can keep a cell but
    drop its contents, or keep its contents but drop a footnote or button.
    """
    marked = 0
    depth = table.xpath("count(ancestor-or-self::table)")
    for tr in table.xpath(_ROW_XPATH):
        for cell in tr.iterchildren("td", "th"):
            text = max(
                cell.xpath(_TEXT_XPATH, depth=depth), key=lambda t: len(t.strip()), default=""
            )
            if not text.strip():
                continue
            if text.is_tail:
                text.getparent().tail = f"{mark}{text}"
            else:
                text.getparent().text = f"{mark}{text}"
            marked += 1
    return marked


def _extract(html_text: str) -> str | None:
    """Convert a page to markdown, excluding content its markup hides.

    Trafilatura drops some data tables, such as price lists, without a trace. Those are appended
    after the text, since their position in it is unknown. Comparing texts cannot tell which tables
    it dropped, because it reformats the cells it keeps and prose can repeat the values of a dropped
    table, so each table's cells carry a mark through the extraction.
    """
    try:
        tree = lxml_html.fromstring(html_text)
    except Exception:  # noqa: BLE001
        tree = None
    marked_tables = []
    if tree is not None:
        for element in tree.xpath(_HIDDEN_XPATH):
            if _is_hidden(element) and element.getparent() is not None:
                element.drop_tree()
        _flatten_lists_in_cells(tree)
        # All tables are copied before any is marked, because a copy includes the tables nested in it.
        tables = [(table, _copy_table(table)) for table in tree.xpath(_TABLE_XPATH)]
        page_text = unescape(html_text)  # a page can write any character as an entity
        unused = (mark for mark in map(chr, _MARKS) if mark not in page_text)
        for (table, copied), mark in zip(tables, unused, strict=False):
            if marked := _mark_cells(table, mark):
                marked_tables.append((copied, mark, marked))
    markdown = trafilatura.extract(
        tree if tree is not None else html_text,
        output_format="markdown",
        include_links=True,
        include_tables=True,
    )
    if not marked_tables:
        return markdown
    kept = Counter(markdown or "")
    markdown = (markdown or "").translate({ord(mark): None for _, mark, _ in marked_tables})
    lost = [
        markdown_table(_table_rows(copied))
        for copied, mark, marked in marked_tables
        if kept[mark] * 2 < marked
    ]
    if lost:
        markdown = "\n\n".join([markdown, "[tables missing from the text above]", *lost])
    return markdown.strip()


# Statuses that say the page does not exist. Other client errors (400 from an API that refuses
# browsers, 401, 403) block this client, and another client may still get through.
_MISSING_STATUSES = (404, 410)
# Response bodies short enough to explain a client error, such as an API's JSON error message.
_ERROR_BODY_TYPES = ("application/json", "text/plain")
_ERROR_BODY_CHARS = 200


class FetchError(Exception):
    """HTTP fetch or content extraction failed.

    `status` is set for HTTP error responses; `refused` marks a site that turns clients like this
    one away (a bot check, X's login wall), where another crawler's "not found" is not evidence
    the page is missing.
    `extract_url`, when set, is the page a remote extractor should read in place of the requested
    URL, for sites whose requested host refuses every client but a full browser render.
    """

    def __init__(
        self,
        message: str,
        status: int | None = None,
        refused: bool = False,
        extract_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.refused = refused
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
    return len(text) <= _CHALLENGE_BODY_MAX_CHARS and _has_challenge_marker(text)


def _has_challenge_marker(text: str) -> bool:
    lower = text.lower()
    return any(marker in lower for marker in _CHALLENGE_BODY_MARKERS)


def _may_need_rendering(html_text: str, markdown: str) -> bool:
    """Return True for a scripted page with so little text that scripts may supply the rest."""
    return len(markdown) < _THIN_CHARS and "<script" in html_text.lower()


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
                    refused=_is_html_challenge(response),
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
    from research._arena import arena_table, fetch_arena_table
    from research._reddit import fetch_thread, reddit_thread
    from research._stackexchange import fetch_post, stackexchange_post
    from research._x import fetch_x_post, x_post

    if thread := reddit_thread(url):
        return fetch_thread(*thread)
    if post := stackexchange_post(url):
        return fetch_post(*post)
    if post_id := x_post(url):
        return fetch_x_post(post_id)
    if (table := arena_table(url)) and (ranking := fetch_arena_table(*table)):
        return ranking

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
        return _render(url, "challenge page detected", challenged=True)
    markdown = _extract(response.text)
    if markdown and not _may_need_rendering(response.text, markdown):
        return markdown
    return _render(url, "little or no content in static HTML", challenged=False)


def _render(url: str, reason: str, *, challenged: bool) -> str:
    """Extract a page after a headless browser ran its scripts; raises FetchError on failure."""
    click.echo(f"[browser fallback: {reason}]", err=True)
    try:
        html = fetch_with_browser(url)
    except Exception as e:
        raise FetchError(f"browser fallback failed: {e}", refused=challenged) from e
    markdown = _extract(html) or ""
    # A challenge page too large for the check on its source still shows little text.
    if _is_challenge_page(html) or (
        len(markdown) < _THIN_CHARS and _has_challenge_marker(markdown)
    ):
        raise FetchError("browser fallback failed: challenge page", refused=True)
    if not markdown:
        raise FetchError("browser fallback failed: no content extracted")
    return markdown
