"""Local copies of GitHub repositories that download file contents only when a read needs them.

A copy starts with the latest commit and its directory listing, but no file contents (a git partial
clone). Every later download goes through ``_download``, which enforces the size and time limits;
all other git commands run with on-demand fetching disabled so that none can bypass them.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import NamedTuple

import click

CLONE_BASE = Path("/tmp/research-repos")
STALE_SECONDS = 3600  # 1 hour
CLONE_MAX_AGE = 7 * 24 * 3600  # 7 days before a clone is pruned
# Rename this when clones made by earlier versions become unusable, so they are replaced on next use.
MARKER = ".last_on_demand_fetch"

# Limits for one download. GitHub's reported repository size cannot replace them: it counts all
# history, so it rejects repositories whose current files are small.
MAX_DOWNLOAD_BYTES = 500_000_000
MAX_DOWNLOAD_SECONDS = 90
_POLL_SECONDS = 0.25

# Some connections to GitHub stay below 1 MB/s from the start while others opened minutes apart
# reach 10 MB/s, whichever way the files are requested. A download this far behind after its first
# bytes arrive restarts on a new connection. On a link that is always slow, the restarts only use up
# part of the time limit, so their number must leave time for a last uninterrupted attempt.
_SLOW_SECONDS = 5
_SLOW_BYTES = 5_000_000
_MAX_RESTARTS = 4

# Most data already held that a search may download again to request a whole directory at once.
_MAX_REPEATED_BYTES = 1_000_000

_LISTING_ADVICE = "the repository is too large or the connection too slow; retry once"
_FILES_ADVICE = "narrow the search with --path, --glob, or --type, or read single files"


class _SlowConnectionError(Exception):
    pass


class _Object(NamedTuple):
    id: str
    type: str
    content: bytes


class _Entry(NamedTuple):
    mode: str
    type: str
    id: str

    @property
    def is_file(self) -> bool:
        return self.type == "blob" and self.mode != "120000"  # the mode of a symlink


def _git(repo_dir: Path, *args: str, stdin: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    """Run a git command that must not download anything."""
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        input=stdin,
        capture_output=True,
        check=False,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    )


def _pack_bytes(packs: Path) -> int:
    total = 0
    for file in packs.glob("*"):
        with contextlib.suppress(FileNotFoundError):  # git renames packs once complete
            total += file.stat().st_size
    return total


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End git and its SSH connection, giving git a moment to remove its lock files."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=2)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _download(
    repo_dir: Path, *args: str, advice: str, stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    """Run a git command that downloads into ``repo_dir``; exit with ``advice`` at a limit.

    The command may run more than once, on a new connection each time, within one time limit.
    Callers hold the repository lock, or own ``repo_dir`` exclusively.
    """
    deadline = time.monotonic() + MAX_DOWNLOAD_SECONDS
    # An aborted caller would otherwise leave a download running with nothing enforcing the limits.
    previous_handler = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        for _ in range(_MAX_RESTARTS):
            with contextlib.suppress(_SlowConnectionError):
                return _attempt_download(repo_dir, args, advice, stdin, deadline, restartable=True)
        return _attempt_download(repo_dir, args, advice, stdin, deadline, restartable=False)
    finally:
        signal.signal(signal.SIGTERM, previous_handler)


def _attempt_download(
    repo_dir: Path,
    args: tuple[str, ...],
    advice: str,
    stdin: bytes,
    deadline: float,
    *,
    restartable: bool,
) -> subprocess.CompletedProcess[bytes]:
    """Run a download on one connection, raising _SlowConnectionError if a new one may be faster."""
    packs = repo_dir / ".git" / "objects" / "pack"
    bytes_before = _pack_bytes(packs)
    receiving_since: float | None = None
    # Git gets its own process group because its SSH connection outlives it otherwise. Automatic
    # maintenance is off because it repacks the clone in the background after the lock is released,
    # and later downloads failed while it ran. Packs therefore accumulate until the clone is pruned;
    # if git commands get slow on long-lived clones, repack under the lock.
    process = subprocess.Popen(
        ["git", "-c", "maintenance.auto=false", *args],
        cwd=repo_dir,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    unsent: bytes | None = stdin
    try:
        while True:
            try:
                stdout, stderr = process.communicate(unsent, timeout=_POLL_SECONDS)
                return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                unsent = None  # communicate() keeps sending the first call's input
            now = time.monotonic()
            received = _pack_bytes(packs) - bytes_before
            if received > 0 and receiving_since is None:
                receiving_since = now
            if now > deadline:
                limit = f"{MAX_DOWNLOAD_SECONDS} second"
            elif received > MAX_DOWNLOAD_BYTES:
                limit = f"{MAX_DOWNLOAD_BYTES // 1_000_000} MB"
            elif (
                restartable
                and receiving_since is not None
                and now - receiving_since > _SLOW_SECONDS
                and received < _SLOW_BYTES
            ):
                raise _SlowConnectionError
            else:
                continue
            click.echo(f"error: download stopped at the {limit} limit; {advice}", err=True)
            sys.exit(1)
    except BaseException:
        _stop(process)
        for partial in packs.glob("tmp_*"):
            partial.unlink(missing_ok=True)
        raise


def _ssh_url(owner: str, repo: str) -> str:
    return f"git@github.com:{owner}/{repo}.git"


def _repo_dir(owner: str, repo: str) -> Path:
    return CLONE_BASE / owner / repo


@contextlib.contextmanager
def _repo_lock(repo_dir: Path) -> Generator[None, None, None]:
    """Exclusive per-repo flock. Held only during mutations.

    Exits with an error after waiting as long as one download may take, so that calls queued behind
    downloads that hit a limit do not wait for each of them in turn.
    """
    lock_file = repo_dir.with_name(f"{repo_dir.name}.lock")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + MAX_DOWNLOAD_SECONDS
    with open(lock_file, "w") as fp:  # closing the file releases the lock
        while True:
            try:
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    click.echo(
                        f"error: gave up after the {MAX_DOWNLOAD_SECONDS} second limit waiting for "
                        "another call's download of this repository; retry once it finishes",
                        err=True,
                    )
                    sys.exit(1)
                time.sleep(_POLL_SECONDS)
        yield


def _do_clone(repo_dir: Path, owner: str, repo: str) -> None:
    click.echo(f"[cloning {owner}/{repo}]", err=True)
    repo_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=f".{repo}.clone-", dir=repo_dir.parent))
    try:
        result = _download(
            staging_dir,
            "clone",
            "--depth=1",
            "--filter=blob:none",
            "--no-checkout",
            "-q",
            _ssh_url(owner, repo),
            ".",
            advice=_LISTING_ADVICE,
        )
        if result.returncode != 0:
            click.echo(f"error: clone failed: {_message(result)}", err=True)
            sys.exit(1)
        (staging_dir / MARKER).touch()
        staging_dir.replace(repo_dir)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def _message(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode(errors="replace").strip()


def _do_pull_if_stale(repo_dir: Path, owner: str, repo: str) -> None:
    marker = repo_dir / MARKER
    if not marker.exists():
        marker.touch()
        return
    age = time.time() - marker.stat().st_mtime
    if age <= STALE_SECONDS:
        return
    click.echo(f"[updating {owner}/{repo} (stale: {int(age)}s)]", err=True)
    # Fetch the remote's current default branch; the shallow clone's refspec still names the
    # default branch at clone time, which fails once upstream renames or deletes it.
    result = _download(
        repo_dir, "fetch", "--depth=1", "-q", "origin", "HEAD", advice=_LISTING_ADVICE
    )
    if result.returncode != 0:
        click.echo(f"error: git fetch failed: {_message(result)}", err=True)
        sys.exit(1)
    update = _git(repo_dir, "update-ref", "HEAD", "FETCH_HEAD")
    if update.returncode != 0:
        click.echo(f"error: git update-ref failed: {_message(update)}", err=True)
        sys.exit(1)
    marker.touch()


def _is_ready(repo_dir: Path) -> bool:
    """True when clone is complete (marker exists)."""
    return (repo_dir / MARKER).exists()


def _remove_incomplete_clones(repo_dir: Path) -> None:
    """Remove interrupted target and staging directories while holding the repo lock."""
    candidates = [repo_dir, *_staging_dirs(repo_dir)]
    for candidate in candidates:
        if candidate.is_symlink() or candidate.is_file():
            candidate.unlink(missing_ok=True)
        elif candidate.exists():
            shutil.rmtree(candidate, ignore_errors=True)


def _staging_dirs(repo_dir: Path) -> list[Path]:
    """Return clone staging directories for a repository."""
    return list(repo_dir.parent.glob(f".{repo_dir.name}.clone-*"))


def _remove_staging_dirs(repo_dir: Path) -> None:
    """Remove abandoned staging directories while holding the repo lock."""
    for staging_dir in _staging_dirs(repo_dir):
        if staging_dir.is_symlink() or staging_dir.is_file():
            staging_dir.unlink(missing_ok=True)
        else:
            shutil.rmtree(staging_dir, ignore_errors=True)


def _cleanup_stale_clones(skip_owner: str, skip_repo: str) -> None:
    """Remove repo clones last fetched, or without a marker last changed, CLONE_MAX_AGE ago."""
    if not CLONE_BASE.exists():
        return
    now = time.time()
    for owner_dir in CLONE_BASE.iterdir():
        if not owner_dir.is_dir():
            continue
        for repo_dir in owner_dir.iterdir():
            if not repo_dir.is_dir():
                continue
            if owner_dir.name == skip_owner and repo_dir.name == skip_repo:
                continue
            marker = repo_dir / MARKER
            try:
                dated = marker if marker.exists() else repo_dir
                if now - dated.stat().st_mtime > CLONE_MAX_AGE:
                    shutil.rmtree(repo_dir, ignore_errors=True)
            except OSError:
                pass


def ensure_repo(owner: str, repo: str) -> Path:
    """Ensure repo is cloned and fresh; return local path.

    First call clones the latest commit without file contents.  Subsequent calls
    check the marker file and fetch when older than ``STALE_SECONDS``.
    Mutations are protected by a per-repo flock so parallel callers
    serialize only during clone/pull.

    Readiness is determined by the marker file, not directory existence,
    because ``git clone`` creates the target directory before it finishes
    populating files.

    Opportunistically removes sibling clones whose marker is older than
    ``CLONE_MAX_AGE`` (7 days) without blocking the caller.
    """
    repo_dir = _repo_dir(owner, repo)

    if _is_ready(repo_dir) and (repo_dir / ".git").is_dir():
        if _staging_dirs(repo_dir):
            with _repo_lock(repo_dir):
                _remove_staging_dirs(repo_dir)
        marker = repo_dir / MARKER
        age = time.time() - marker.stat().st_mtime
        if age > STALE_SECONDS:
            with _repo_lock(repo_dir):
                _do_pull_if_stale(repo_dir, owner, repo)
        threading.Thread(target=_cleanup_stale_clones, args=(owner, repo), daemon=True).start()
        return repo_dir

    # Clone needed; re-check under lock (another process may have won).
    with _repo_lock(repo_dir):
        if not (_is_ready(repo_dir) and (repo_dir / ".git").is_dir()):
            _remove_incomplete_clones(repo_dir)
            _do_clone(repo_dir, owner, repo)
    threading.Thread(target=_cleanup_stale_clones, args=(owner, repo), daemon=True).start()
    return repo_dir


def ensure_ref(owner: str, repo: str, ref: str) -> str:
    """Ensure ``ref`` is available locally and return the resolved SHA.

    Checks whether the ref resolves before fetching to avoid unnecessary
    network calls. The fetch (if needed) is protected by a per-repo flock.
    """
    repo_dir = ensure_repo(owner, repo)

    # Try resolving without fetch first (read-only, no lock needed).
    sha = _try_resolve(repo_dir, ref)
    if sha:
        return sha

    fetch_ref = ref
    if re.fullmatch(r"[0-9a-fA-F]{7,39}", ref):
        from research._ghapi import APIError, view_commit

        try:
            fetch_ref = view_commit(owner, repo, ref).get("sha", ref)
        except APIError:
            pass

    # FETCH_HEAD is shared by concurrent callers, so resolve it before releasing the lock.
    with _repo_lock(repo_dir):
        if not _fetch_ref(repo_dir, fetch_ref):
            from research._ghapi import renamed_branch

            current = renamed_branch(owner, repo, ref)
            if not current or not _fetch_ref(repo_dir, current):
                click.echo(f"error: ref not found: {ref}", err=True)
                sys.exit(1)
            click.echo(f"[branch {ref} was renamed to {current}; using {current}]", err=True)
            fetch_ref = current
        sha = (
            _try_resolve(repo_dir, fetch_ref)
            or _try_resolve(repo_dir, ref)
            or _resolve_one(repo_dir, "FETCH_HEAD")
        )
    if sha:
        return sha
    click.echo(f"error: could not resolve ref: {ref}", err=True)
    sys.exit(1)


def _fetch_ref(repo_dir: Path, ref: str) -> bool:
    result = _download(repo_dir, "fetch", "--depth=1", "origin", ref, advice=_LISTING_ADVICE)
    return result.returncode == 0


def _try_resolve(repo_dir: Path, ref: str) -> str | None:
    """Attempt to resolve ref to a SHA. Does NOT try FETCH_HEAD."""
    for candidate in (ref, f"origin/{ref}"):
        sha = _resolve_one(repo_dir, candidate)
        if sha:
            return sha
    return None


def _resolve_one(repo_dir: Path, ref: str) -> str | None:
    """Resolve a single ref candidate to a SHA, or None."""
    result = _git(repo_dir, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if result.returncode == 0:
        return result.stdout.decode().strip()
    return None


def current_head(repo_dir: Path) -> str:
    """Return the clone's current full commit SHA."""
    return _resolve_one(repo_dir, "HEAD") or "HEAD"


def _list_entries(repo_dir: Path, sha: str) -> dict[str, _Entry]:
    """Return every file and directory in a commit by path."""
    result = _git(repo_dir, "ls-tree", "-r", "-t", "-z", sha)
    if result.returncode != 0:
        click.echo(f"error: git ls-tree failed: {_message(result)}", err=True)
        sys.exit(1)
    entries: dict[str, _Entry] = {}
    for line in result.stdout.split(b"\0"):
        if line:
            entry, _, path = line.partition(b"\t")
            entries[os.fsdecode(path)] = _Entry(*entry.decode().split(" "))
    return entries


def list_paths(repo_dir: Path, sha: str) -> list[str]:
    """Return every file and directory path in a commit."""
    return list(_list_entries(repo_dir, sha))


def list_files(repo_dir: Path, sha: str) -> list[str]:
    """Return every regular file path in a commit, leaving out symlinks and submodules."""
    return [path for path, entry in _list_entries(repo_dir, sha).items() if entry.is_file]


def _parse_object(output: bytes) -> _Object | None:
    header = re.match(rb"([0-9a-f]+) (\w+) \d+\n", output)
    if not header:
        return None
    return _Object(header[1].decode(), header[2].decode(), output[header.end() : -1])


def _read_object(repo_dir: Path, sha: str, path: str) -> _Object | None:
    """Return the object at a path, following symlinks inside the repository; None if absent."""
    command = ("cat-file", "--batch", "--follow-symlinks")
    spec = os.fsencode(f"{sha}:{path}\n")
    if found := _parse_object(_git(repo_dir, *command, stdin=spec).stdout):
        return found
    # Git reports a path as missing both when it does not exist and when its content, or a symlink
    # on the way to it, is not downloaded yet.
    with _repo_lock(repo_dir):
        result = _download(repo_dir, *command, advice="retry once", stdin=spec)
    if result.returncode != 0:
        click.echo(f"error: could not read {path}: {_message(result)}", err=True)
        sys.exit(1)
    return _parse_object(result.stdout)


def read_file(repo_dir: Path, sha: str, path: str) -> bytes:
    """Return a file's content at a commit; exit with an error when there is no such file."""
    found = _read_object(repo_dir, sha, path)
    if found is None:
        click.echo(f"error: file not found: {path}", err=True)
        sys.exit(1)
    if found.type != "blob":
        click.echo(f"error: not a file: {path}", err=True)
        sys.exit(1)
    return found.content


def resolve_path(repo_dir: Path, sha: str, path: str) -> str | None:
    """Return the repo-relative path to read for ``path``, or None when it does not exist.

    A path that goes through a symlink resolves to a path with the same content, which is the
    symlink's target unless the repository holds identical copies of it.
    """
    path = posixpath.normpath(path.strip("/") or ".")
    if path == ".":
        return path
    entry = _git(repo_dir, "ls-tree", sha, "--", path).stdout
    if entry and not entry.startswith(b"120000 "):
        return path
    target = _read_object(repo_dir, sha, path)
    if target is None:
        return None
    for line in _git(repo_dir, "ls-tree", "-r", "-t", "-z", sha).stdout.split(b"\0"):
        entry, _, name = line.partition(b"\t")
        if entry.endswith(f" {target.type} {target.id}".encode()):
            return os.fsdecode(name)
    return None


def _stored_sizes(repo_dir: Path, object_ids: set[str]) -> dict[str, int]:
    """Return the compressed size of each of the objects that the clone holds."""
    result = _git(
        repo_dir,
        "cat-file",
        "--batch-check=%(objectname) %(objectsize:disk)",
        stdin="".join(f"{object_id}\n" for object_id in object_ids).encode(),
    )
    if result.returncode != 0:
        click.echo(f"error: git cat-file failed: {_message(result)}", err=True)
        sys.exit(1)
    answers = (line.split(" ") for line in result.stdout.decode().splitlines())
    return {object_id: int(size) for object_id, size in answers if size != "missing"}


def _covering_objects(
    repo_dir: Path, sha: str, entries: dict[str, _Entry], files: list[str]
) -> set[str]:
    """Return the fewest objects that contain ``files`` and no other regular file."""
    unselected = {path for path, entry in entries.items() if entry.is_file}.difference(files)
    # Directories that cannot be requested whole; "" is the repository root.
    partial = {parent for path in unselected for parent in _parents(path)}
    covering = set()
    for file in files:
        whole = [parent for parent in _parents(file) if parent not in partial]
        covering.add(whole[-1] if whole else file)
    if "" in covering:
        return {_git(repo_dir, "rev-parse", f"{sha}^{{tree}}").stdout.decode().strip()}
    return {entries[path].id for path in covering}


def _parents(path: str) -> list[str]:
    """Return the directories containing a path, innermost first, ending with the root as ""."""
    parents = []
    while path:
        path = posixpath.dirname(path)
        parents.append(path)
    return parents


def _fetch_missing_files(repo_dir: Path, sha: str, files: list[str]) -> None:
    """Download, in one request, the contents of ``files`` that the clone does not hold yet.

    Requests whole directories where possible when most files are missing, because GitHub takes
    about twice as long to answer for thousands of individually listed files. That downloads the
    files already held again, so above ``_MAX_REPEATED_BYTES`` of them, and when few files are
    missing, only the missing files are requested.
    """
    entries = _list_entries(repo_dir, sha)
    selected = {entries[file].id for file in files}
    held = _stored_sizes(repo_dir, selected)
    wanted = selected - held.keys()
    if not wanted:
        return
    if len(wanted) > len(held) and sum(held.values()) <= _MAX_REPEATED_BYTES:
        wanted = _covering_objects(repo_dir, sha, entries, files)
    # refetch makes git request file contents although it already holds the directory listing. The
    # filter excludes nothing (GitHub rejects files over 100 MB) but must stay: with --no-filter, git
    # does not mark the contents as available from the server, and later fetches write second copies
    # of them, which count as downloaded. unpackLimit keeps small downloads in pack files, where
    # _download measures them.
    result = _download(
        repo_dir,
        *("-c", "fetch.negotiationAlgorithm=noop"),
        *("-c", "fetch.unpackLimit=1"),
        "fetch",
        "-q",
        "--no-tags",
        "--no-write-fetch-head",
        "--recurse-submodules=no",
        "--refetch",
        "--filter=blob:limit=100g",
        "--stdin",
        "origin",
        advice=_FILES_ADVICE,
        stdin="".join(f"{object_id}\n" for object_id in wanted).encode(),
    )
    if result.returncode != 0:
        click.echo(f"error: git fetch failed: {_message(result)}", err=True)
        sys.exit(1)


def _remove_stale_snapshots(snapshots: Path, current: Path) -> None:
    for snapshot in snapshots.iterdir():
        if snapshot != current and time.time() - snapshot.stat().st_mtime > STALE_SECONDS:
            shutil.rmtree(snapshot, ignore_errors=True)


def checkout_files(repo_dir: Path, sha: str, paths: list[str]) -> Path:
    """Return a directory holding at least the files ``paths`` (from ``list_files``) at a commit.

    Each commit has its own directory that only gains files, so a refresh or a parallel call never
    changes files another call is searching.
    """
    snapshots = repo_dir / "snapshots"
    snapshot = snapshots / sha
    files = snapshot / "files"
    with _repo_lock(repo_dir):
        _fetch_missing_files(repo_dir, sha, paths)
        files.mkdir(parents=True, exist_ok=True)
        os.utime(snapshot)
        _remove_stale_snapshots(snapshots, snapshot)
        # The index remembers which files are already written (read-tree -m keeps that, checkout-index
        # -u records it), so later calls leave them alone. `git checkout` cannot replace the pair: it
        # compares every listed file with every file in the commit, which is slow for thousands.
        for command, stdin in (
            (("read-tree", "-m", sha), b""),
            (
                ("checkout-index", "-q", "-u", "-f", "-z", "--stdin"),
                b"".join(os.fsencode(path) + b"\0" for path in paths),
            ),
        ):
            result = subprocess.run(
                ["git", f"--git-dir={repo_dir / '.git'}", f"--work-tree={files}", *command],
                cwd=files,
                input=stdin,
                capture_output=True,
                check=False,
                env={
                    **os.environ,
                    "GIT_INDEX_FILE": str(snapshot / "index"),
                    "GIT_LFS_SKIP_SMUDGE": "1",
                    "GIT_NO_LAZY_FETCH": "1",
                },
            )
            if result.returncode != 0:
                click.echo(f"error: git {command[0]} failed: {_message(result)}", err=True)
                sys.exit(1)
    return files
