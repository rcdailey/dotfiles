"""What to tell the agent when the server says a page does not exist."""

from __future__ import annotations

from urllib.parse import urlparse

from research._goals import is_search_result

_PAGE_MISSING_ADVICE = (
    "the URL does not exist. Do not guess another URL; discover it with a search restricted to "
    "the site's domain."
)
# Site search pages (lore.kernel.org, for one) answer a query with no matches with HTTP 404.
_QUERY_MISSING_ADVICE = (
    "the server found nothing for this query; the page itself may exist. Record no matches for "
    "these terms, or change the query."
)
_STALE_RESULT_ADVICE = (
    "the search result is out of date; the page is gone. Use another result or another query."
)


def missing_advice(url: str) -> str:
    if is_search_result(url):
        return _STALE_RESULT_ADVICE
    return _QUERY_MISSING_ADVICE if urlparse(url).query else _PAGE_MISSING_ADVICE
