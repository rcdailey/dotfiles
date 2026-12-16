"""`research web search` and `web fetch`: budget accounting, fallbacks, and one result per page."""

import json
import os
import unittest
import uuid
from unittest import mock

from _repo import repo_with
from click.testing import CliRunner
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


class LocalFetchTest(_Session):
    """Fetch outcomes decided by the local client, with Parallel Extract as the last resort."""

    def fetch(self, url: str, responses: object, remote: object = None) -> tuple:
        def http_get(_url: str, **kwargs: object) -> _Response:
            return responses(browser="impersonate" in kwargs)

        with (
            mock.patch("research._fetch._http_get", side_effect=http_get),
            mock.patch("research._fetch.fetch_with_browser", return_value=_CHALLENGE_HTML),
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


if __name__ == "__main__":
    unittest.main()
