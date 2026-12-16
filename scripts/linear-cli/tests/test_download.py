"""`download` saves Linear uploads locally and never sends Linear credentials to another host."""

from __future__ import annotations

import http.client
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from click.testing import CliRunner

from linear_cli import _http, download

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
UPLOAD = "https://uploads.linear.app/org-uuid/file-uuid/screenshot.png"


def _response(status: int, body: bytes = b"", **headers: str) -> _http.Response:
    message = http.client.HTTPMessage()
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    return _http.Response(status, message, body)


class DownloadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.routes: dict[str, _http.Response] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        for patcher in (
            mock.patch.object(tempfile, "tempdir", self.tmp.name),
            mock.patch.object(_http, "get", self._get),
            mock.patch.dict(os.environ, {"LINEAR_API_KEY": "test-key"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _get(self, url: str, headers: dict[str, str]) -> _http.Response:
        self.requests.append((url, headers))
        return self.routes.get(url) or _response(404)

    def run_cli(self, *urls: str) -> tuple[int, str, str]:
        result = CliRunner().invoke(download.cli, list(urls))
        return result.exit_code, result.stdout, result.stderr

    def saved_path(self, stdout: str) -> Path:
        return Path(stdout.split(" -> ")[1].split(" (", maxsplit=1)[0])

    def test_saves_upload_with_linear_credentials_and_prints_its_path(self) -> None:
        self.routes[UPLOAD] = _response(200, PNG, Content_Type="image/png")
        code, stdout, stderr = self.run_cli(UPLOAD)
        self.assertEqual(code, 0, stderr)
        path = self.saved_path(stdout)
        self.assertEqual(path.read_bytes(), PNG)
        self.assertEqual(path.suffix, ".png")
        self.assertIn("(image/png)", stdout)
        self.assertEqual(self.requests[0][1].get("Authorization"), "test-key")

    def test_second_download_of_same_upload_reuses_the_saved_file(self) -> None:
        self.routes[UPLOAD] = _response(200, PNG, Content_Type="image/png")
        _, first, _ = self.run_cli(UPLOAD)
        code, second, stderr = self.run_cli(UPLOAD)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.saved_path(second), self.saved_path(first))
        self.assertIn("(image/png)", second)
        self.assertEqual(len(self.requests), 1)

    def test_redirect_to_another_host_drops_credentials(self) -> None:
        storage = "https://storage.example.com/signed?sig=abc"
        self.routes[UPLOAD] = _response(302, Location=storage)
        self.routes[storage] = _response(200, PNG, Content_Type="image/png")
        code, stdout, stderr = self.run_cli(UPLOAD)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.saved_path(stdout).read_bytes(), PNG)
        self.assertEqual([url for url, _ in self.requests], [UPLOAD, storage])
        self.assertNotIn("Authorization", self.requests[1][1])

    def test_rejects_urls_outside_linear_uploads_without_a_request(self) -> None:
        code, _, stderr = self.run_cli("https://example.com/image.png")
        self.assertEqual(code, 1)
        self.assertIn("not a Linear upload", stderr)
        self.assertEqual(self.requests, [])

    def test_failed_url_is_reported_while_the_others_still_download(self) -> None:
        missing = "https://uploads.linear.app/org-uuid/missing"
        self.routes[UPLOAD] = _response(200, PNG, Content_Type="image/png")
        code, stdout, stderr = self.run_cli(missing, UPLOAD)
        self.assertEqual(code, 1)
        self.assertIn(f"error: {missing}: HTTP 404", stderr)
        self.assertEqual(self.saved_path(stdout).read_bytes(), PNG)


if __name__ == "__main__":
    unittest.main()
