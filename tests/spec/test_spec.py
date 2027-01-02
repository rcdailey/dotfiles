"""Exercise the spec command against real RFCs and a local HTML standard.

Run with python -m unittest discover -s tests/spec. Needs network access: published RFC text never
changes, and an RFC that was replaced or updated stays that way.
"""

import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SPEC = Path(__file__).resolve().parents[2] / "home/dot_local/bin/executable_spec"

PAGES = {
    "/v1": """<html><head><title>Widget Protocol 1.0</title></head><body>
<nav><a href="/">Widget size menu entry</a></nav>
<h1>Widget Protocol</h1>
<table><tr><td>Latest version:</td><td><a href="/latest">link</a></td></tr></table>
<h2>1. Limits</h2>
<p>A widget name <em>MUST NOT</em> exceed <code>255</code> characters_total.</p>
<h3>1.1 Receivers</h3><p>Receivers SHOULD accept longer names.</p>
<h2>2. Errors</h2><p>Unrelated text.</p>
<section id="names"><h2>3. Names</h2>
<p>At most 2<sup>53</sup> - 1 names, each matching <code>^[a-z\\.\\-_]+$</code>.</p></section>
<h2>4. Registry</h2><table>"""
    + "<tr><td>entry</td><td>registered value</td></tr>\n" * 1_000
    + "</table></body></html>",
    "/latest": "<html><head><title>Widget Protocol 2.0</title></head><body><p>New.</p></body></html>",
}


class Publisher(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES[self.path].encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class SpecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cache = tempfile.TemporaryDirectory(prefix="spec-")
        cls.addClassCleanup(cache.cleanup)
        cls.env = os.environ | {"XDG_CACHE_HOME": cache.name}
        server = ThreadingHTTPServer(("127.0.0.1", 0), Publisher)
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.site = f"http://127.0.0.1:{server.server_port}"

    def spec(self, *args, status=0):
        result = subprocess.run(
            ["uv", "run", "--quiet", "--script", SPEC, *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout

    def test_phrase_split_across_lines_returns_only_its_passage(self):
        output = self.spec("read", "6749", "The authorization code string size")

        self.assertIn("4.1.2. Authorization Response", output)
        self.assertIn(
            "authorization code string size is left undefined by this\nspecification.", output
        )
        self.assertNotIn("If the resource owner grants the access request", output)

    def test_paragraph_split_across_printed_pages_is_whole(self):
        output = self.spec("read", "6749", "use the authorization code more than once")

        self.assertIn("MUST NOT use the authorization code\n      more than once.", output)

    def test_broad_query_is_limited_and_locates_the_rest(self):
        output = self.spec("read", "9110", "cache")
        wider = self.spec("read", "9110", "cache", "-n", "20")

        self.assertLess(len(output), 8_000)
        self.assertRegex(output, r"\d+ more matches")
        self.assertGreater(len(wider), len(output))

    def test_section_lists_subsections_until_asked_for_all(self):
        section = self.spec("read", "6749", "4.1.2")
        full = self.spec("read", "6749", "4.1.2", "--full")

        self.assertIn("4.1.2.1. Error Response", section)
        self.assertNotIn("unauthorized_client", section)
        self.assertIn("unauthorized_client", full)
        self.assertNotIn("4.1.3. Access Token Request", full)

    def test_read_warns_about_replaced_and_updated_rfcs(self):
        replaced = self.spec("read", "2616", "14.9")
        updated = self.spec("read", "6749", "4.1.2")

        self.assertRegex(replaced, r"WARNING: REPLACED.*RFC 9110")
        self.assertRegex(updated, r"WARNING: UPDATED BY.*RFC 9700")
        self.assertNotIn("REPLACED", updated)

    def test_html_standard_keeps_wording_and_reports_newer_version(self):
        output = self.spec("read", f"{self.site}/v1", "must not exceed 255 characters_total")

        self.assertIn("A widget name MUST NOT exceed `255` characters_total.", output)
        self.assertRegex(output, r"WARNING.*Widget Protocol 2\.0")
        self.assertNotIn("No exact match", output)

    def test_html_search_can_be_limited_to_a_section(self):
        output = self.spec("read", f"{self.site}/v1", "names?", "--in", "1.1")

        self.assertIn("Receivers SHOULD accept longer names.", output)
        self.assertNotIn("MUST NOT", output)

    def test_html_exponents_and_backslashes_keep_their_meaning(self):
        output = self.spec("read", f"{self.site}/v1", "At most")

        self.assertIn(r"At most 2^53 - 1 names, each matching `^[a-z\.\-_]+$`.", output)

    def test_url_fragment_opens_the_section_with_that_id(self):
        self.assertIn("3. Names", self.spec("read", f"{self.site}/v1#names"))
        self.spec("read", f"{self.site}/v1#absent", status=1)

    def test_long_section_is_cut_until_asked_for_all(self):
        section = self.spec("read", f"{self.site}/v1", "4")
        full = self.spec("read", f"{self.site}/v1", "4", "--full")

        self.assertLess(len(section), 8_000)
        self.assertRegex(section, r"\d+ more characters")
        self.assertEqual(full.count("registered value"), 1_000)

    def test_unfound_phrase_and_unusable_source_fail_differently(self):
        self.spec("read", "6749", "zzzqqq", status=1)
        self.spec("read", "file:///etc/hostname", status=2)

    def test_find_locates_an_rfc_by_abbreviation_and_marks_replaced_ones(self):
        self.assertIn("RFC 7636", self.spec("find", "PKCE"))
        self.assertRegex(self.spec("find", "HTTP/1.1", "-n", "50"), r"RFC 2616:.*REPLACED")


if __name__ == "__main__":
    unittest.main()
