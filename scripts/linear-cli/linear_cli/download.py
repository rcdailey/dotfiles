"""`download`: save files uploaded to Linear so agents can open them locally.

Images and files embedded in Linear Markdown live at uploads.linear.app and need the same
credentials as the API, so generic web fetchers cannot read them. Upload URLs name immutable
files, so each one downloads once per scratch directory and later calls reuse the saved file.
"""

from __future__ import annotations

import hashlib
import mimetypes
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import click

from linear_cli import _auth, _http
from linear_cli._config import scratch_dir
from linear_cli._errors import LinearError

_UPLOADS_ORIGIN = "https://uploads.linear.app"
_MAX_REDIRECTS = 3
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


@click.command()
@click.argument("urls", nargs=-1, required=True)
def cli(urls: tuple[str, ...]) -> None:
    """Download Linear uploads (uploads.linear.app URLs) and print each local path.

    Use for images and files embedded in issue, comment, or document Markdown, or linked as
    issue attachments.
    """
    failed = False
    for url in urls:
        try:
            path, mime = _download(url)
        except LinearError as exc:
            click.echo(f"error: {url}: {exc}", err=True)
            failed = True
            continue
        click.echo(f"{url} -> {path} ({mime or 'unknown type'})")
    if failed:
        raise SystemExit(1)


def _download(url: str) -> tuple[Path, str | None]:
    """Return the upload's local path and MIME type, downloading it unless already saved."""
    if _origin(url) != _UPLOADS_ORIGIN:
        raise LinearError(f"not a Linear upload; only {_UPLOADS_ORIGIN} URLs are supported")
    parts = urlsplit(url)
    directory = scratch_dir() / "uploads"
    stem = hashlib.sha256(parts.path.encode()).hexdigest()[:16]
    if saved := next((p for p in directory.glob(f"{stem}.*") if p.suffix != ".part"), None):
        return saved, mimetypes.guess_type(saved)[0]

    response = _fetch(url)
    mime = (response.headers.get("Content-Type") or "").split(";")[0].strip() or None
    suffix = (mime and mimetypes.guess_extension(mime)) or Path(parts.path).suffix or ".bin"
    path = directory / f"{stem}{suffix}"
    partial = path.with_name(f"{stem}.part")
    try:
        directory.mkdir(parents=True, exist_ok=True)
        partial.write_bytes(response.body)
        partial.replace(path)
    except OSError as exc:
        raise LinearError(f"could not save {path}: {exc}") from exc
    return path, mime


def _fetch(url: str) -> _http.Response:
    """GET the upload, following redirects; only Linear's upload host receives credentials."""
    for _ in range(_MAX_REDIRECTS + 1):
        try:
            response = _get(url)
        except _http.TRANSPORT_ERRORS as exc:
            raise LinearError(f"download failed: {exc}") from exc
        location = response.headers.get("Location")
        if response.status not in _REDIRECTS or not location:
            break
        url = urljoin(url, location)
    else:
        raise LinearError(f"more than {_MAX_REDIRECTS} redirects")
    if response.status != HTTPStatus.OK:
        raise LinearError(f"HTTP {response.status}")
    return response


def _get(url: str) -> _http.Response:
    if _origin(url) == _UPLOADS_ORIGIN:
        return _auth.send_authorized(lambda auth: _http.get(url, auth))
    return _http.get(url, {})


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()
