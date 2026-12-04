"""Parallel CLI processes share one OAuth refresh, and the token file stays private.

Linear replaces both tokens on every refresh, so a refresh token works once. Each test runs real
`linear` processes against a local stand-in for Linear's token and GraphQL endpoints that
enforces that rotation and counts refresh requests.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_PROCESSES = 4
# Holding each refresh open widens the window in which unsynchronized processes would overlap.
_REFRESH_DELAY = 0.3


class _Linear:
    """Token rotation state shared by the stand-in's request handlers."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.generation = 0
        self.refreshes = 0
        self.revoked = False

    def tokens(self) -> tuple[str, str]:
        return f"access-{self.generation}", f"refresh-{self.generation}"


def _handler(linear: _Linear) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/oauth/token":
                self._refresh(urllib.parse.parse_qs(body.decode()))
            else:
                self._graphql()

        def _refresh(self, form: dict[str, list[str]]) -> None:
            time.sleep(_REFRESH_DELAY)
            with linear.lock:
                linear.refreshes += 1
                current = linear.tokens()[1]
                if linear.revoked or form.get("refresh_token") != [current]:
                    self._reply(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "invalid_grant", "error_description": "refresh token is invalid"},
                    )
                    return
                linear.generation += 1
                access, refresh = linear.tokens()
            self._reply(
                HTTPStatus.OK,
                {"access_token": access, "refresh_token": refresh, "expires_in": 86399},
            )

        def _graphql(self) -> None:
            with linear.lock:
                valid = self.headers["Authorization"] == f"Bearer {linear.tokens()[0]}"
            if not valid:
                self._reply(HTTPStatus.UNAUTHORIZED, {"errors": [{"message": "invalid token"}]})
                return
            viewer = {"id": "u1", "name": "Robert", "email": "r@example.com", "active": True}
            self._reply(HTTPStatus.OK, {"data": {"viewer": viewer}})

        def _reply(self, status: HTTPStatus, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


class TokenRefreshTest(unittest.TestCase):
    def setUp(self) -> None:
        self.linear = _Linear()
        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self.linear))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.token_dir = Path(state.name) / "linear-cli"
        self.token_dir.mkdir()
        self.token_file = self.token_dir / "tokens.json"
        access, refresh = self.linear.tokens()
        self.token_file.write_text(
            json.dumps(
                {
                    "access_token": access,
                    "refresh_token": refresh,
                    "expires_at": time.time() - 60,
                    "client_id": "client",
                    "auth_type": "oauth",
                }
            ),
            encoding="utf-8",
        )
        env = {k: v for k, v in os.environ.items() if k != "LINEAR_API_KEY"}
        port = server.server_address[1]
        self.env = {
            **env,
            "XDG_STATE_HOME": state.name,
            "LINEAR_BASE_URL": f"http://127.0.0.1:{port}/graphql",
        }

    def run_parallel(self) -> list[subprocess.CompletedProcess[str]]:
        processes = [
            subprocess.Popen(
                [sys.executable, "-m", "linear_cli", "me"],
                env=self.env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(_PROCESSES)
        ]
        results = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            results.append(
                subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
            )
        return results

    def test_parallel_processes_refresh_once_and_all_succeed(self) -> None:
        results = self.run_parallel()
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("email:        r@example.com", result.stdout)
        self.assertEqual(self.linear.refreshes, 1)
        stored = json.loads(self.token_file.read_text(encoding="utf-8"))
        self.assertEqual((stored["access_token"], stored["refresh_token"]), self.linear.tokens())

    def test_token_file_and_directory_are_private_after_refresh(self) -> None:
        self.token_dir.chmod(0o755)
        self.token_file.chmod(0o644)
        results = self.run_parallel()
        self.assertEqual([r.returncode for r in results], [0] * _PROCESSES)
        self.assertEqual(stat.S_IMODE(self.token_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.token_dir.stat().st_mode), 0o700)

    def test_failed_refresh_reports_the_token_endpoint_reason(self) -> None:
        self.linear.revoked = True
        results = self.run_parallel()
        for result in results:
            self.assertEqual(result.returncode, 1)
            self.assertIn("refresh token is invalid", result.stderr)
            self.assertIn("linear auth login", result.stderr)


if __name__ == "__main__":
    unittest.main()
