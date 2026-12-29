"""`research web search` and `web fetch`: budget accounting, fallbacks, and one result per page."""

import json
import os
import subprocess
import unittest
import uuid
from unittest import mock
from urllib.parse import parse_qs, urlparse

from _repo import repo_with
from click.testing import CliRunner
from research._cache import _InMemoryCache
from research._fetch import FetchError
from research._parallel import ParallelError
from research.cli import cli


def _result(url: str, content: str, title: str = "T") -> dict:
    return {"url": url, "title": title, "content": content, "published": None}


class _Session(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, {"OPENCODE_SESSION_ID": f"test-{uuid.uuid4()}"})
        patcher.start()
        self.addCleanup(patcher.stop)
        # The real cache is shared with the user's research sessions.
        cache = mock.patch("research._cache._cache_singleton", _InMemoryCache())
        cache.start()
        self.addCleanup(cache.stop)

    def invoke(self, *args: str) -> object:
        return CliRunner().invoke(cli, list(args))


class SearchTest(_Session):
    def search(self, outcome: object) -> object:
        kwargs = (
            {"side_effect": outcome}
            if isinstance(outcome, Exception)
            else {"return_value": outcome}
        )
        with mock.patch("research._parallel.search", **kwargs):
            return self.invoke("web", "search", "--", f"query {uuid.uuid4()}")

    def test_failure_is_reported_and_refunds_the_budget_call(self) -> None:
        result = self.search(ParallelError("search failed: rate limited after one retry"))
        self.assertEqual(result.exit_code, 1)
        self.assertIn("error: search failed: rate limited", result.output)
        self.assertIn("budget restored to 0/", result.output)

    def test_success_spends_one_call_and_lists_each_page_once(self) -> None:
        page = " ".join(f"word{i}" for i in range(40))
        result = self.search(
            [
                _result("https://example.com/docs/setup?utm_source=x", page),
                _result("https://www.example.com/docs/setup/", "Same URL, different tracking."),
                _result("https://example.com/en/docs/setup", f"Breadcrumb\n{page}"),
                _result("https://example.net/docs/setup", page),
                # Same words, but a different page: another name, version, item, or site.
                _result("https://example.com/docs/install", page),
                _result("https://example.com/v2/docs/setup", page),
                _result("https://example.com/docs/setup?id=2", page),
                _result("https://wiki.example.com/docs/setup", page),
                _result("https://other.example.com/docs/setup", page),
            ]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("budget call 1 of", result.output)
        self.assertEqual(result.output.count("Discovered:"), 6)
        self.assertIn("[3 duplicate or mirrored results hidden]", result.output)

    def test_comma_separated_domains_are_separate_filters(self) -> None:
        with mock.patch("research._parallel._post", return_value={"results": []}) as post:
            result = self.invoke(
                "web",
                "search",
                "--domain",
                "vite.dev, github.com/vitejs",
                "--exclude-domain",
                "a.example,b.example",
                "--",
                f"query {uuid.uuid4()}",
            )
        self.assertEqual(result.exit_code, 0, result.output)
        _, body, _ = post.call_args.args
        policy = body["advanced_settings"]["source_policy"]
        self.assertEqual(policy["include_domains"], ["vite.dev", "github.com/vitejs"])
        self.assertEqual(policy["exclude_domains"], ["a.example", "b.example"])

    def test_tracking_parameters_do_not_repeat_a_page(self) -> None:
        result = self.search(
            [
                _result("https://www.nngroup.com/articles/polyhierarchy/", "A"),
                _result("https://www.nngroup.com/articles/polyhierarchy?lm=x&pt=article", "B"),
                _result("https://docs.example.com/plans??utm_medium=affiliate", "C"),
                _result("https://docs.example.com/plans?%3Futm_medium=email", "D"),
                _result("https://example.org/a?srsltid=AfmBOo", "E"),
                _result("https://example.org/a?WT.mc_id=ms&trk=feed&_rsc=1x", "F"),
            ]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.output.count("Discovered:"), 3, result.output)


class FetchFallbackTest(_Session):
    def fetch(self, local: object, remote: object) -> object:
        url = f"https://example.com/{uuid.uuid4()}"
        with (
            mock.patch("research.web.fetch_markdown", side_effect=local),
            mock.patch("research._parallel.extract", side_effect=remote) as extract,
        ):
            result = self.invoke("web", "fetch", "--", url)
        return result, extract

    def test_local_failure_falls_back_to_parallel_extract(self) -> None:
        result, _ = self.fetch(FetchError("timeout"), ["# Rendered page"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("# Rendered page", result.output)

    def test_both_failing_is_reported_and_refunds_the_budget_call(self) -> None:
        result, _ = self.fetch(FetchError("timeout"), ParallelError("fetch failed: blocked"))
        self.assertEqual(result.exit_code, 1)
        self.assertIn("via Parallel Extract", result.output)
        self.assertIn("record the page as unreachable", result.output)
        self.assertIn("budget restored to 0/", result.output)

    def test_remote_failure_gives_one_next_step(self) -> None:
        cases = {
            "page missing": (
                ParallelError("fetch failed: not found (HTTP 404)", page_missing=True),
                "the URL does not exist",
            ),
            "tool error": (
                ParallelError("fetch failed: HTTP 401", "report this as a tool error"),
                "report this as a tool error",
            ),
        }
        for name, (error, advice) in cases.items():
            with self.subTest(name):
                result, _ = self.fetch(FetchError("timeout"), error)
                self.assertIn(advice, result.output)
                self.assertNotIn("unreachable", result.output)

    def test_missing_page_skips_the_remote_fallback(self) -> None:
        result, extract = self.fetch(FetchError("HTTP 404", 404), ["unused"])
        self.assertEqual(result.exit_code, 1)
        extract.assert_not_called()

    def test_remote_challenge_page_is_unreachable_not_content(self) -> None:
        challenge = "# Making sure you're not a bot!\n\nLoading...\n\nProtected by Anubis."
        extracted = {"results": [{"full_content": challenge}]}
        with (
            mock.patch("research.web.fetch_markdown", side_effect=FetchError("timeout")),
            mock.patch("research._parallel._post", return_value=extracted),
        ):
            result = self.invoke("web", "fetch", "--", f"https://example.com/{uuid.uuid4()}")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("record the page as unreachable", result.output)
        self.assertNotIn("Loading...", result.output)
        self.assertIn("No source URLs retrieved.", self.invoke("sources").output)


class _Response:
    """Stand-in for an HTTP response from the local fetcher's client."""

    def __init__(self, status: int, text: str, content_type: str = "text/html") -> None:
        self.status_code = status
        self.text = text
        self.headers = {"content-type": content_type}


_CHALLENGE_HTML = "<html><title>Making sure you're not a bot!</title><body>Anubis</body></html>"
_SHELL_HTML = (
    "<html><title>Board</title><body><p>This website requires JavaScript.</p>"
    "<script src='app.js'></script></body></html>"
)


class LocalFetchTest(_Session):
    """Fetch outcomes decided by the local client, with Parallel Extract as the last resort."""

    def fetch(
        self, url: str, responses: object, remote: object = None, rendered: str = _CHALLENGE_HTML
    ) -> tuple:
        def http_get(_url: str, **kwargs: object) -> _Response:
            return responses(browser="impersonate" in kwargs)

        with (
            mock.patch("research._fetch._http_get", side_effect=http_get),
            mock.patch("research._fetch.fetch_with_browser", return_value=rendered),
            mock.patch("research._parallel.extract", side_effect=remote) as extract,
        ):
            result = self.invoke("web", "fetch", "--", url)
        return result, extract

    def test_client_error_retries_as_a_non_browser_client(self) -> None:
        def responses(browser: bool) -> _Response:
            if browser:
                body = '{"error": "API calls must be invoked with an X-Requested-With header"}'
                return _Response(400, body, "application/json")
            return _Response(200, '{"name": "tzdata"}', "application/json")

        result, extract = self.fetch(f"https://quay.example/{uuid.uuid4()}", responses)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('"name": "tzdata"', result.output)
        extract.assert_not_called()

    def test_client_error_is_not_reported_as_a_missing_page(self) -> None:
        body = '{"error": "API calls must be invoked with an X-Requested-With header"}'
        result, extract = self.fetch(
            f"https://quay.example/{uuid.uuid4()}",
            lambda browser: _Response(400, body, "application/json"),
            ParallelError("fetch failed: blocked"),
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("X-Requested-With", result.output)
        self.assertNotIn("does not exist", result.output)
        extract.assert_called_once()

    def test_empty_search_is_not_reported_as_a_missing_page(self) -> None:
        page = "<html><title>xprt_state - search results</title><body>No results</body></html>"
        result, extract = self.fetch(
            f"https://lore.example/{uuid.uuid4()}/?q=xprt_state",
            lambda browser: _Response(404, page),
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("HTTP 404: page title 'xprt_state - search results'", result.output)
        self.assertIn("change the query", result.output)
        self.assertNotIn("does not exist", result.output)
        extract.assert_not_called()

    def test_remote_404_after_a_challenge_is_unreachable(self) -> None:
        for status in (200, 403):
            with self.subTest(status=status):
                result, _ = self.fetch(
                    f"https://lore.example/{uuid.uuid4()}",
                    lambda browser, status=status: _Response(status, _CHALLENGE_HTML),
                    ParallelError("fetch failed: http_error (HTTP 404)", page_missing=True),
                )
                self.assertEqual(result.exit_code, 1)
                self.assertIn("record the page as unreachable", result.output)
                self.assertNotIn("does not exist", result.output)

    def test_page_that_needs_javascript_is_rendered(self) -> None:
        result, extract = self.fetch(
            f"https://board.example/{uuid.uuid4()}",
            lambda browser: _Response(200, _SHELL_HTML),
            rendered="<html><body><p>The leading model scored 91 points.</p></body></html>",
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("The leading model scored 91 points.", result.output)
        extract.assert_not_called()

    def test_page_that_cannot_be_rendered_is_unreachable_not_content(self) -> None:
        walls = {
            "bot check": _CHALLENGE_HTML,
            # Too large for the check on the page source, so only its visible text gives it away.
            "bot check in a large page": "<html><title>board.example</title><body><p>Performing "
            f"security verification</p><script>{'x' * 60_000}</script></body></html>",
            "nothing": "<html><body></body></html>",
        }
        for static in (_SHELL_HTML, _CHALLENGE_HTML):
            for name, rendered in walls.items():
                with self.subTest(name, static=static):
                    result, _ = self.fetch(
                        f"https://board.example/{uuid.uuid4()}",
                        lambda browser, static=static: _Response(200, static),
                        ParallelError("fetch failed: blocked"),
                        rendered,
                    )
                    self.assertEqual(result.exit_code, 1, result.output)
                    self.assertIn("record the page as unreachable", result.output)
                    self.assertIn("budget restored to 0/", result.output)

    def fetch_article(self, table: str, prose: str = "") -> str:
        """Fetch an article whose table sits in a <b>, where text extraction drops it."""
        filler = "".join(f"<p>Paragraph {n} explains how usage is billed.</p>" for n in range(20))
        page = (
            f"<html><body><article><h1>Pricing</h1><b>{table}</b><p>{prose}</p>{filler}"
            "</article></body></html>"
        )
        result, _ = self.fetch(
            f"https://api.example/{uuid.uuid4()}", lambda browser: _Response(200, page)
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Paragraph 19 explains", result.output)
        return result.output

    def test_tables_lost_in_extraction_are_restored_with_aligned_columns(self) -> None:
        output = self.fetch_article(
            '<table><thead><tr><th rowspan="3">MODEL</th><th>flash</th><th>pro</th></tr></thead>'
            '<tbody><tr><td>CONTEXT</td><td colspan="2">1M</td></tr>'
            '<tr><td rowspan="0">PRICE</td><td>$0.15 in</td><td rowspan="2">$0.60 in</td></tr>'
            "<tr><td>$0.30 out</td></tr><tr><td>$0.05 hit</td><td>$0.10 hit</td></tr>"
            "</tbody></table>"
        )
        for row in (
            "| MODEL | flash | pro |",
            "| CONTEXT | 1M | 1M |",
            "| PRICE | $0.15 in | $0.60 in |",
            "| PRICE | $0.30 out | $0.60 in |",
            "| PRICE | $0.05 hit | $0.10 hit |",
        ):
            self.assertEqual(output.count(row), 1, output)

    def test_lost_table_is_restored_when_prose_mentions_its_values(self) -> None:
        output = self.fetch_article(
            "<table><tr><td>flash</td><td>$1</td><td>$2</td></tr>"
            "<tr><td>pro</td><td>$3</td><td>$14</td></tr></table>",
            "Use flash or pro. Plans start at $1 for 2 seats, or $3 for 14 seats.",
        )
        self.assertIn("| pro | $3 | $14 |", output)

    def test_lost_table_is_restored_with_the_table_nested_in_it(self) -> None:
        output = self.fetch_article(
            "<table><tr><td>Plan</td><td>Regions</td></tr><tr><td>Enterprise</td><td>"
            "<table><tr><td>Frankfurt</td><td>Tokyo</td></tr></table></td></tr></table>"
        )
        self.assertIn("| Plan | Regions |", output)
        self.assertIn("| Enterprise |", output)
        self.assertEqual(output.count("| Frankfurt | Tokyo |"), 1, output)

    def test_code_view_whose_text_is_dropped_is_restored(self) -> None:
        lines = "".join(
            f'<tr><td data-line="{n}"></td><td><span>Clause {n}</span> binds the Licensee.</td></tr>'
            for n in range(5)
        )
        output = self.fetch_article(f"<table>{lines}</table>")
        self.assertIn("Clause 4 binds the Licensee.", output)

    def test_wide_cell_does_not_push_later_rows_out_of_the_output(self) -> None:
        note = "Prices exclude taxes and apply to every region."
        output = self.fetch_article(
            f'<table><tr><td>alpha</td><td>one</td></tr><tr><td colspan="1000">{note}</td></tr>'
            "<tr><td>beta</td><td>two</td></tr></table>"
        )
        self.assertIn("| beta | two |", output)

    def test_lists_inside_table_cells_stay_in_the_table(self) -> None:
        prose = "<p>Each key works while the menu has focus, in every browser.</p>" * 10
        table = (
            "<table><tr><th>Key</th><th>Function</th></tr>"
            "<tr><td>Escape</td><td><ul><li>Closes submenu.</li><li>Moves focus.</li></ul></td></tr>"
            "<tr><td>Home</td><td>Moves to the first item.</td></tr></table>"
        )
        page = f"<html><body><article>{prose}{table}{prose}</article></body></html>"
        result, _ = self.fetch(
            f"https://keys.example/{uuid.uuid4()}", lambda browser: _Response(200, page)
        )
        self.assertRegex(result.output, r"\| Escape \|\s+Closes submenu\.\s+Moves focus\.\s+\|")
        self.assertNotIn("tables missing", result.output)

    def test_table_already_in_the_text_is_not_repeated(self) -> None:
        rows = "".join(
            f"<tr><td>Fluid {n}<sup><a href='#n{n}'>[{n}]</a></sup></td><td>H<sub>2</sub>O</td>"
            f"<td><b>A</b>pple</td><td>✓</td></tr>"
            for n in range(10)
        )
        prose = "<p>Each fluid was measured at room temperature by two laboratories.</p>" * 10
        page = f"<html><body><article>{prose}<table>{rows}</table>{prose}</article></body></html>"
        result, _ = self.fetch(
            f"https://lab.example/{uuid.uuid4()}", lambda browser: _Response(200, page)
        )
        self.assertEqual(result.output.count("Fluid 7"), 1, result.output)
        self.assertNotIn("tables missing", result.output)

    def test_rare_characters_in_the_page_are_kept(self) -> None:
        table = "<table><tr><td>Block</td><td>Extension B</td></tr></table>"
        output = self.fetch_article(table, "It starts with &#x20000; and then \U00020001.")
        self.assertIn("It starts with \U00020000 and then \U00020001.", output)

    def test_table_without_cells_does_not_break_the_page(self) -> None:
        self.fetch_article("<table><caption>Regional overview</caption><tbody></tbody></table>")

    def test_missing_search_result_is_reported_as_out_of_date(self) -> None:
        url = f"https://blog.example/{uuid.uuid4()}"
        found = [_result(url, "An excerpt.")]
        with mock.patch("research._parallel.search", return_value=found):
            self.invoke("web", "search", "--", f"query {uuid.uuid4()}")
        gone = _Response(404, "<html><title>Not Found</title></html>")
        cases = {f"{url}/": True, f"https://blog.example/{uuid.uuid4()}": False}
        for missing, from_search in cases.items():
            with self.subTest(from_search=from_search):
                result, _ = self.fetch(missing, lambda browser: gone)
                self.assertEqual(result.exit_code, 1)
                self.assertEqual("search result is out of date" in result.output, from_search)
                self.assertEqual("Do not guess" in result.output, not from_search)

    def test_missing_pdf_search_result_is_reported_as_out_of_date(self) -> None:
        url = f"https://papers.example/{uuid.uuid4()}.pdf"
        with mock.patch("research._parallel.search", return_value=[_result(url, "An excerpt.")]):
            self.invoke("web", "search", "--", f"query {uuid.uuid4()}")
        gone = subprocess.CompletedProcess(
            [], 1, "", "error: download failed: HTTP Error 404: Not Found"
        )
        with mock.patch("research.pdf.subprocess.run", return_value=gone):
            result = self.invoke("web", "fetch", "--", url)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("search result is out of date", result.output)

    def test_raw_wiki_url_is_read_as_a_web_page(self) -> None:
        url = f"https://raw.githubusercontent.com/wiki/acme/widget/{uuid.uuid4()}.md"
        with mock.patch("research.scout._clone.ensure_repo") as clone:
            result, _ = self.fetch(url, lambda browser: _Response(200, "# Home", "text/plain"))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("# Home", result.output)
        clone.assert_not_called()


class GitHubBinaryFileTest(_Session):
    """Binary repository files are reported as unreadable, not crashed on."""

    def test_binary_file_at_a_ref_is_reported_as_binary(self) -> None:
        clone, sha = repo_with(self, "logo.png", b"\x89PNG\r\n\x1a\n\x00\x00")
        repo = f"acme/{uuid.uuid4()}"
        reads = {
            "file URL": ("web", "fetch", "--", f"https://github.com/{repo}/blob/main/logo.png"),
            "repository file": ("scout", "cat", "--ref", "main", "--", repo, "logo.png"),
        }
        for name, args in reads.items():
            with (
                self.subTest(name),
                mock.patch("research.scout._clone.ensure_repo", return_value=clone),
                mock.patch("research.scout._clone.ensure_ref", return_value=sha),
                mock.patch("research.scout.local.ensure_repo", return_value=clone),
                mock.patch("research.scout.local.ensure_ref", return_value=sha),
            ):
                result = self.invoke(*args)
            self.assertIsInstance(result.exception, SystemExit, result.output)
            self.assertEqual(result.exit_code, 1, result.output)
            self.assertIn("error: binary file: logo.png", result.output)


_ARCHIVED_POST = '{"data": [{"title": "Archived title", "selftext": "Archived body"}]}'
_ARCHIVED_COMMENTS = '{"data": []}'
_OVERLOADED = '{"data": null, "error": "Timeout. Maybe slow down a bit"}'


_LIVE_POST = {
    "__typename": "SubredditPost",
    "postTitle": "Live title",
    "authorInfo": {"name": "op"},
    "isSelfPost": True,
    "score": 5,
    "commentCount": 2,
    "createdAt": "2026-12-14T15:02:23.542000+0000",
    "content": {"markdown": "Live body"},
}


def _live_comment(depth: int, body: str) -> dict:
    node = {
        "__typename": "Comment",
        "authorInfo": {"name": f"user{depth}"},
        "score": 3,
        "createdAt": "2026-12-14T15:06:26.407000+0000",
        "content": {"markdown": body},
    }
    return {"depth": depth, "node": node}


def _live_reddit(request_url: str, **kwargs: object) -> _Response:
    """Reddit's app API: an anonymous token, then the post and its comment tree by GraphQL."""
    if "access-token" in request_url:
        return _Response(200, '{"access_token": "token"}', "application/json")
    if kwargs["json"]["operationName"] == "PostsByIds":
        return _Response(200, json.dumps({"data": {"postsInfoByIds": [_LIVE_POST]}}))
    forest = {
        "trees": [_live_comment(0, "Top comment"), _live_comment(1, "Reply")],
        "pageInfo": {"hasNextPage": False},
    }
    return _Response(200, json.dumps({"data": {"postInfoById": {"commentForest": forest}}}))


class RedditThreadTest(_Session):
    """Reddit threads come live from Reddit's app API, else from the Arctic Shift archive, else
    from their rendered reddit.com page; old.reddit.com and Reddit's web routes refuse logged-out
    clients."""

    def fetch(self, archive: object, remote: object = None, live: object = None) -> tuple:
        post_id = uuid.uuid4().hex[:7]
        url = f"https://old.reddit.com/r/Example/comments/{post_id}/a_title/"

        def http_get(request_url: str, **_kwargs: object) -> _Response:
            if "arctic-shift" not in request_url:
                return _Response(403, "<html><title>Blocked</title></html>")
            return archive(request_url)

        blocked = _Response(403, "<html><title>Blocked</title></html>")
        with (
            mock.patch("research._fetch._http_get", side_effect=http_get),
            mock.patch(
                "research._reddit._http_post", side_effect=live or (lambda *_a, **_k: blocked)
            ),
            mock.patch("research._fetch.fetch_with_browser", return_value=_CHALLENGE_HTML),
            mock.patch("research._parallel.extract", side_effect=remote) as extract,
            mock.patch("research._reddit.time.sleep"),
        ):
            result = self.invoke("web", "fetch", "--", url)
        return result, extract, post_id

    def test_live_thread_comes_from_reddit(self) -> None:
        archive = mock.Mock(side_effect=AssertionError("archive not needed"))
        result, extract, _ = self.fetch(archive, live=_live_reddit)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Live body", result.output)
        self.assertIn("Top comment", result.output)
        self.assertIn("> Reply", result.output)
        archive.assert_not_called()
        extract.assert_not_called()

    def test_archive_reports_that_comments_may_be_missing(self) -> None:
        def archive(request_url: str) -> _Response:
            body = _ARCHIVED_POST if "/posts/" in request_url else _ARCHIVED_COMMENTS
            return _Response(200, body, "application/json")

        result, _, _ = self.fetch(archive)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("No comments in the Arctic Shift archive", result.output)

    def test_archive_overload_is_retried(self) -> None:
        calls: list[str] = []

        def archive(request_url: str) -> _Response:
            calls.append(request_url)
            if len(calls) == 1:
                return _Response(422, _OVERLOADED, "application/json")
            body = _ARCHIVED_POST if "/posts/" in request_url else _ARCHIVED_COMMENTS
            return _Response(200, body, "application/json")

        result, extract, _ = self.fetch(archive)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Archived body", result.output)
        extract.assert_not_called()

    def test_archive_failure_reads_the_www_reddit_page(self) -> None:
        result, extract, post_id = self.fetch(
            lambda _url: _Response(422, _OVERLOADED, "application/json"),
            ["# Rendered thread"],
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("# Rendered thread", result.output)
        extract.assert_called_once_with(f"https://www.reddit.com/r/Example/comments/{post_id}/")

    def test_login_wall_is_unreachable_not_content(self) -> None:
        wall = "To keep Reddit safe, accounts are required to access old Reddit. Log in."
        extracted = {"results": [{"full_content": wall}]}
        url = f"https://www.reddit.com/r/Example/{uuid.uuid4()}"
        with (
            mock.patch("research.web.fetch_markdown", side_effect=FetchError("HTTP 403", 403)),
            mock.patch("research._parallel._post", return_value=extracted),
        ):
            result = self.invoke("web", "fetch", "--", url)
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("record the page as unreachable", result.output)
        self.assertNotIn("Log in.", result.output)


class XPostTest(_Session):
    """X posts come from FxTwitter, else from vxTwitter; X shows logged-out clients no text.

    These cover only what happens when a service fails. How each service's replies are read is not
    covered, because a stand-in would only repeat this code's assumptions about them.
    """

    def fetch(self, fx: _Response, vx: _Response | None = None, remote: object = None) -> tuple:
        def http_get(request_url: str, **_kwargs: object) -> _Response:
            response = fx if "fxtwitter" in request_url else vx
            self.assertIsNotNone(response, f"unexpected request: {request_url}")
            return response

        url = f"https://x.com/acme/status/{uuid.uuid4().int % 10**19}?s=20"
        with (
            mock.patch("research._fetch._http_get", side_effect=http_get),
            mock.patch("research._parallel.extract", side_effect=remote) as extract,
        ):
            result = self.invoke("web", "fetch", "--", url)
        return result, extract

    def test_post_fxtwitter_does_not_serve_is_read_from_vxtwitter(self) -> None:
        answers = {
            "404": _Response(404, '{"code": 404, "status": null}', "application/json"),
            "tombstone": _Response(200, '{"status": {"type": "tombstone"}}', "application/json"),
            "malformed": _Response(200, '{"status": "ok"}', "application/json"),
        }
        body = {
            "tweetID": "1",
            "tweetURL": "https://twitter.com/acme/status/1",
            "text": "Still here",
            "user_name": "Acme",
            "user_screen_name": "acme",
            "date_epoch": 1798040997,
        }
        for name, answer in answers.items():
            with self.subTest(name):
                vx = _Response(200, json.dumps(body), "application/json")
                result, extract = self.fetch(answer, vx)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn("Still here", result.output)
                extract.assert_not_called()

    def test_post_no_source_serves_is_unreachable(self) -> None:
        result, _ = self.fetch(
            _Response(404, '{"code": 404, "status": null}', "application/json"),
            _Response(200, "<html><title>vxTwitter</title>Failed to scan your link!</html>"),
            ParallelError("fetch failed: not found (HTTP 404)", page_missing=True),
        )
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("record the page as unreachable", result.output)
        self.assertNotIn("does not exist", result.output)
        self.assertNotIn("found nothing", result.output)
        self.assertIn("budget restored to 0/", result.output)


class ArenaLeaderboardTest(_Session):
    """Arena rankings come from Arena's published dataset; its pages extract as menus only.

    Which table each page shows is not covered: only arena.ai can confirm it, and it blocks
    automated clients.
    """

    def fetch(
        self,
        path: str,
        tables: dict[tuple[str, str], int],
        status: int = 200,
        served: int | None = None,
        **fields: object,
    ) -> object:
        """Fetch a leaderboard page while the dataset holds `tables`, sized by (config, category).

        Each model is named after its table and rank. The dataset stops after `served` rows, and
        `fields` replace the values of every row.
        """

        def http_get(request_url: str, **_kwargs: object) -> _Response:
            parsed = urlparse(request_url)
            if parsed.hostname == "arena.ai":
                return _Response(
                    200, f"<html><body><p>{'Arena page text. ' * 80}</p></body></html>"
                )
            query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
            category = query["where"].rpartition("=")[2].strip("'")
            total = tables.get((query["config"], category), 0)
            start = int(query.get("offset", 0))
            end = min(start + int(query["length"]), total if served is None else served)
            ranks = range(start + 1, end + 1)
            rows = [
                {
                    "model_name": f"{query['config']}-{category}-{rank}",
                    "organization": "acme",
                    "license": "MIT",
                    "rating": 1500.4 - rank,
                    "rating_lower": 1490.4 - rank,
                    "rating_upper": 1510.4 - rank,
                    "vote_count": 1234.0,
                    "rank": rank,
                    "leaderboard_publish_date": "2026-12-28",
                    **fields,
                }
                for rank in ranks
            ]
            body = {"rows": [{"row": row} for row in rows], "num_rows_total": total}
            return _Response(status, json.dumps(body), "application/json")

        url = f"https://arena.ai/leaderboard/{path}"
        with (
            mock.patch("research._fetch._http_get", side_effect=http_get),
            mock.patch("research._fetch.time.sleep"),
            mock.patch("research._cache._cache_singleton", _InMemoryCache()),
        ):
            result = self.invoke("web", "fetch", "--max-chars", "100000", "--", url)
        self.assertEqual(result.exit_code, 0, result.output)
        return result

    def test_every_model_of_a_long_ranking_is_listed(self) -> None:
        table = ("text_style_control", "creative_writing")
        output = self.fetch("chat/text/creative-writing", {table: 230}).output
        for rank in (1, 101, 230):
            self.assertIn(f"| {rank} | text_style_control-creative_writing-{rank} |", output)

    def test_tracking_parameter_does_not_hide_the_ranking(self) -> None:
        output = self.fetch("code/webdev?utm_source=x&trk=y", {("webdev", "overall"): 1}).output
        self.assertIn("| 1 | webdev-overall-1 |", output)

    def test_page_without_a_published_table_is_read_itself(self) -> None:
        tables = {("webdev", "overall"): 1}
        for path in (
            "code/webdev/fullstack",
            "code/webdev/models/acme-1",
            "code/webdev?rankBy=labs",
            "methodology",
        ):
            with self.subTest(path):
                self.assertIn("Arena page text.", self.fetch(path, tables).output)

    def test_dataset_failure_reads_the_page_itself(self) -> None:
        for name, failure in {
            "error": {"status": 503},
            "incomplete": {"served": 100},
            "missing score": {"rating": None},
        }.items():
            with self.subTest(name):
                output = self.fetch("code/webdev", {("webdev", "overall"): 230}, **failure).output
                self.assertIn("Arena page text.", output)


if __name__ == "__main__":
    unittest.main()
