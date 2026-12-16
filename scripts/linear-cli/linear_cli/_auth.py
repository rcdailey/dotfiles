"""OAuth2 PKCE helpers and token storage for Linear authentication."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
import urllib.parse
from collections.abc import Callable, Generator
from http import HTTPStatus
from pathlib import Path
from typing import Any

# Only `auth login` and token refreshes need these; lazy loading keeps them off every other
# command's startup.
lazy import base64
lazy import hashlib
lazy import http.server
lazy import secrets
lazy import tempfile
lazy import threading
lazy import webbrowser

import click

from linear_cli import _http
from linear_cli._config import LINEAR_BASE_URL
from linear_cli._errors import LinearError

# The token endpoint shares the API's origin, so LINEAR_BASE_URL redirects both.
_LINEAR_TOKEN_URL = urllib.parse.urljoin(LINEAR_BASE_URL, "/oauth/token")
_LINEAR_AUTH_URL = "https://linear.app/oauth/authorize"
_OAUTH_TIMEOUT = 120
# Refresh this many seconds before expiry so a request does not race the expiry.
_REFRESH_MARGIN = 300
_HTML_SUCCESS = b"""<!DOCTYPE html>
<html><body><p>Authentication successful. You can close this tab.</p></body></html>"""


def _get_tokens_path() -> Path:
    """Return path to tokens file, respecting XDG_STATE_HOME."""
    state_home = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state_home) / "linear-cli" / "tokens.json"


def _post_token(form: dict[str, str]) -> dict:
    """Exchange a grant at the OAuth token endpoint; raises LinearError on failure."""
    try:
        response = _http.post(
            _LINEAR_TOKEN_URL,
            urllib.parse.urlencode(form).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
    except _http.TRANSPORT_ERRORS as exc:
        raise LinearError(f"OAuth token request failed: {exc}") from exc
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status >= HTTPStatus.BAD_REQUEST:
        reason = _oauth_error(data) or f"HTTP {response.status}"
        raise LinearError(f"OAuth token endpoint rejected the request: {reason}")
    if not isinstance(data, dict) or "access_token" not in data:
        raise LinearError("OAuth token endpoint returned no access token")
    return data


def _oauth_error(body: object) -> str | None:
    """Return the RFC 6749 error code and description from an error response body."""
    if not isinstance(body, dict) or not body.get("error"):
        return None
    description = body.get("error_description")
    return f"{body['error']} ({description})" if description else str(body["error"])


def load_tokens() -> dict | None:
    """Read tokens from storage. Returns None if missing or malformed."""
    path = _get_tokens_path()
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            return None
        return data
    except FileNotFoundError, json.JSONDecodeError, OSError:
        return None


def _private_dir() -> Path:
    """Return the token directory, created or tightened to owner-only access."""
    directory = _get_tokens_path().parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    return directory


def save_tokens(data: dict) -> None:
    """Replace the stored tokens atomically; the file is owner-only (0600) from creation.

    The tokens go to a sibling temporary file that mkstemp creates with mode 0600, which then
    replaces the old file, so no reader sees a partial write or a world-readable file.
    """
    path = _get_tokens_path()
    fd, temp = tempfile.mkstemp(dir=_private_dir(), prefix=".tokens-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file)
        Path(temp).replace(path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def clear_tokens() -> None:
    """Delete stored tokens file."""
    _get_tokens_path().unlink(missing_ok=True)


def _expiring(tokens: dict) -> bool:
    """Return whether the access token expires within the refresh margin."""
    return time.time() >= tokens.get("expires_at", 0) - _REFRESH_MARGIN


@contextlib.contextmanager
def _refresh_lock() -> Generator[None]:
    """Hold an exclusive lock that serializes token refreshes across processes."""
    fd = os.open(_private_dir() / "tokens.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def refresh_access_token(replaced_token: str | None) -> str:
    """Return a new access token in place of ``replaced_token``, which expired or was rejected.

    Linear rotates the refresh token on every refresh, so a refresh token works once and
    processes sharing the stored login must take turns. Under an exclusive lock this rereads the
    stored tokens; when another process already replaced ``replaced_token`` with a token that is
    not about to expire, it returns that one instead of refreshing again. Raises LinearError with
    the token endpoint's reason when the refresh fails.
    """
    with _refresh_lock():
        tokens = load_tokens() or {}
        if tokens.get("auth_type") != "oauth" or not tokens.get("refresh_token"):
            raise LinearError("no stored OAuth login to refresh; run 'linear auth login'")
        current = tokens.get("access_token")
        if current and current != replaced_token and not _expiring(tokens):
            return current
        client_id = tokens.get("client_id", "")
        try:
            new_data = _post_token(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": tokens["refresh_token"],
                    "client_id": client_id,
                }
            )
        except LinearError as exc:
            raise LinearError(f"OAuth refresh failed: {exc}; run 'linear auth login'") from exc
        save_tokens(
            {
                "access_token": new_data["access_token"],
                "refresh_token": new_data.get("refresh_token", tokens["refresh_token"]),
                "expires_at": time.time() + new_data.get("expires_in", 86399),
                "client_id": client_id,
                "auth_type": "oauth",
            }
        )
        return new_data["access_token"]


def get_access_token(tokens: dict | None) -> str | None:
    """Return the stored OAuth access token, refreshing it when it is about to expire.

    Returns None when no OAuth login is stored. Raises LinearError when a needed refresh fails.
    """
    if not tokens or tokens.get("auth_type") == "api_key":
        return None
    if _expiring(tokens):
        return refresh_access_token(tokens.get("access_token"))
    return tokens.get("access_token")


def send_authorized(send: Callable[[dict[str, str]], _http.Response]) -> _http.Response:
    """Call ``send`` with Linear's Authorization header and return its response.

    Credentials come from LINEAR_API_KEY, then a stored API key, then the stored OAuth token.
    When Linear answers 401 to the OAuth token, this refreshes it and calls ``send`` once more.
    A rejected API key is never retried with the OAuth token, which would silently switch
    workspaces. Raises LinearError when no credentials exist or the refresh fails.
    """
    header = _authorization()
    response = send({"Authorization": header})
    oauth_token = header.removeprefix("Bearer ")
    if response.status == HTTPStatus.UNAUTHORIZED and oauth_token != header:
        response = send({"Authorization": f"Bearer {refresh_access_token(oauth_token)}"})
    return response


def _authorization() -> str:
    api_key = os.environ.get("LINEAR_API_KEY")
    if api_key:
        return api_key
    tokens = load_tokens()
    if tokens and tokens.get("auth_type") == "api_key" and tokens.get("api_key"):
        return tokens["api_key"]
    token = get_access_token(tokens)
    if not token:
        raise LinearError("not authenticated; run 'linear auth login' or set LINEAR_API_KEY")
    return f"Bearer {token}"


def save_api_key(key: str) -> None:
    """Persist an API key to token storage."""
    save_tokens({"api_key": key, "auth_type": "api_key"})


def run_oauth_flow(client_id: str, port: int) -> dict:
    """Run full OAuth2 PKCE flow: open browser, capture callback, exchange code.

    Returns stored tokens dict.
    """
    # PKCE (RFC 7636): random verifier, S256 challenge.
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    redirect_uri = f"http://localhost:{port}/callback"

    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "read,write",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    auth_url = f"{_LINEAR_AUTH_URL}?{params}"

    captured: dict[str, str | None] = {}
    event = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            captured["code"] = (qs.get("code") or [None])[0]
            captured["state"] = (qs.get("state") or [None])[0]
            captured["error"] = (qs.get("error") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(_HTML_SUCCESS)))
            self.end_headers()
            self.wfile.write(_HTML_SUCCESS)
            event.set()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("localhost", port), _CallbackHandler)
    server.timeout = 1

    def _serve() -> None:
        start = time.time()
        while not event.is_set() and (time.time() - start) < _OAUTH_TIMEOUT:
            server.handle_request()
        server.server_close()

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()

    click.echo(f"Opening browser for authentication on port {port}...")
    webbrowser.open(auth_url)

    if not event.wait(timeout=_OAUTH_TIMEOUT + 2):
        raise LinearError("timeout waiting for OAuth callback")

    thread.join(timeout=2)

    if captured.get("error"):
        raise LinearError(f"OAuth error: {captured['error']}")
    if captured.get("state") != state:
        raise LinearError("OAuth state mismatch; possible CSRF attack")

    code = captured.get("code")
    if not code:
        raise LinearError("no authorization code received")

    token_data = _post_token(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        }
    )
    tokens: dict = {
        "access_token": token_data["access_token"],
        "refresh_token": token_data.get("refresh_token", ""),
        "expires_at": time.time() + token_data.get("expires_in", 86399),
        "client_id": client_id,
        "auth_type": "oauth",
    }
    save_tokens(tokens)
    return tokens
