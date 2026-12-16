"""Local git repositories standing in for cloned GitHub repositories."""

import subprocess
import tempfile
import unittest
from pathlib import Path


def repo_with(test: unittest.TestCase, path: str, content: str | bytes) -> tuple[Path, str]:
    """Return a local git repository holding one committed file, and the commit's SHA."""
    repo = Path(test.enterContext(tempfile.TemporaryDirectory()))
    file = repo / path
    if isinstance(content, bytes):
        file.write_bytes(content)
    else:
        file.write_text(content)

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    git("init", "-q")
    git("add", path)
    git("commit", "-q", "-m", "init")
    return repo, git("rev-parse", "HEAD")
