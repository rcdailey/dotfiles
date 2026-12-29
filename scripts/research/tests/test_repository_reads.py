"""`research scout rg`, `find`, and `cat`: what they download, when they stop, what they return."""

import multiprocessing
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from click.testing import CliRunner
from research.cli import cli
from research.scout import _clone

_SERVER = Path(__file__).with_name("_ssh_server.py")
_LARGE_FILE_BYTES = 6_000_000
_STALL_AFTER = 2_000_000


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class _Repository(unittest.TestCase):
    """A served repository whose `large/` directory does not fit in the download limits."""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = "acme/widget"
        self.origin = self.root / "origins" / f"{self.repo}.git"
        self.origin.mkdir(parents=True)
        self.log = self.root / "connections"
        self.log.touch()
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "OPENCODE_SESSION_ID": f"test-{uuid.uuid4()}",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_SSH_COMMAND": f"{sys.executable} {_SERVER}",
                    "GIT_SSH_VARIANT": "ssh",
                    "FAKE_SSH_ROOT": str(self.root / "origins"),
                    "FAKE_SSH_LOG": str(self.log),
                    "FAKE_SSH_STALL_AFTER": str(_STALL_AFTER),
                    "FAKE_SSH_STALLS": "100",
                },
            )
        )
        self.enterContext(mock.patch.object(_clone, "CLONE_BASE", self.root / "clones"))
        self.git("init", "-q", "-b", "main")
        self.commit(
            {
                "large/data.txt": random.Random(0).randbytes(_LARGE_FILE_BYTES // 2).hex(),
                "docs/guide.md": "needle in the guide\n",
                "docs/guide.txt": "needle in the text\n",
                "src/app/main.md": "needle in the source\n",
                ".github/ci.md": "needle in the workflow\n",
            }
        )

    def git(self, *args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=self.origin,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit(self, files: dict[str, str]) -> str:
        for path, content in files.items():
            file = self.origin / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def scout(self, command: str, *args: str) -> object:
        return CliRunner().invoke(cli, ["scout", command, *args])

    def read(self, command: str, *args: str) -> str:
        result = self.scout(command, *args)
        self.assertEqual(result.exit_code, 0, result.output)
        return result.output

    def assert_no_open_connections(self) -> None:
        pids = [int(pid) for pid in self.log.read_text().split()]
        self.assertTrue(pids)
        deadline = time.monotonic() + 5
        while alive := [pid for pid in pids if _is_running(pid)]:
            self.assertLess(time.monotonic(), deadline, f"connections still open: {alive}")
            time.sleep(0.05)


class DownloadLimitTest(_Repository):
    def assert_whole_repository_search_stops(self, limit: str) -> None:
        result = self.scout("rg", "--", self.repo, "needle")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(limit, result.output)
        self.assertIn("--path", result.output)
        self.assert_no_open_connections()

    def test_oversized_search_stops_and_smaller_reads_still_work(self) -> None:
        with mock.patch.object(_clone, "MAX_DOWNLOAD_BYTES", 1_000_000):
            self.assert_whole_repository_search_stops("1 MB")
            self.assertIn("docs/guide.md", self.read("rg", "--path", "docs", self.repo, "needle"))
            self.assertIn("large/data.txt", self.read("find", self.repo, "*.txt"))
            self.assertIn("needle in the source", self.read("cat", self.repo, "src/app/main.md"))

    def test_filtered_search_downloads_only_the_files_it_selects(self) -> None:
        for filters in (("--glob", "*.md"), ("--glob", "!large"), ("--type", "md")):
            with self.subTest(filters), mock.patch.object(_clone, "MAX_DOWNLOAD_BYTES", 1_000_000):
                output = self.read("rg", *filters, self.repo, "needle")
                self.assertIn("docs/guide.md", output)
                self.assertIn("src/app/main.md", output)

    def test_media_is_downloaded_only_when_named(self) -> None:
        video = self.origin / "large" / "data.txt"
        video.rename(video.with_name("demo.mp4"))
        self.commit({"large/notes.md": "needle in the notes\n"})
        with mock.patch.object(_clone, "MAX_DOWNLOAD_BYTES", 1_000_000):
            self.assertIn("large/notes.md", self.read("rg", self.repo, "needle"))
            named = self.scout("rg", "--path", "large/demo.mp4", self.repo, "needle")
        self.assertIn("1 MB", named.output)

    def test_slow_search_stops_at_the_time_limit(self) -> None:
        with mock.patch.object(_clone, "MAX_DOWNLOAD_SECONDS", 2):
            self.assert_whole_repository_search_stops("2 second")

    def test_search_completes_when_only_its_first_connection_is_slow(self) -> None:
        with (
            mock.patch.dict(os.environ, {"FAKE_SSH_STALLS": "1"}),
            mock.patch.object(_clone, "_SLOW_SECONDS", 1),
            mock.patch.object(_clone, "MAX_DOWNLOAD_SECONDS", 10),
        ):
            self.assertIn("docs/guide.md", self.read("rg", "-l", self.repo, "needle"))
        self.assert_no_open_connections()

    def test_parallel_slow_searches_do_not_queue_for_each_other(self) -> None:
        def search(results: multiprocessing.Queue) -> None:
            result = self.scout("rg", "--", self.repo, "needle")
            results.put((result.exit_code, result.output))

        processes = multiprocessing.get_context("fork")
        results = processes.Queue()
        with mock.patch.object(_clone, "MAX_DOWNLOAD_SECONDS", 2):
            self.read("find", self.repo, "*.md")
            started = time.monotonic()
            searches = [processes.Process(target=search, args=(results,)) for _ in range(5)]
            for process in searches:
                process.start()
            outcomes = [results.get(timeout=30) for _ in searches]
            elapsed = time.monotonic() - started
            for process in searches:
                process.join()
        for exit_code, output in outcomes:
            self.assertEqual(exit_code, 1, output)
            self.assertIn("2 second", output)
        # One wait plus one download; queueing would take five downloads.
        self.assertLess(elapsed, 7)
        self.assert_no_open_connections()


class RepositoryReadTest(_Repository):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            mock.patch.dict(os.environ, {"FAKE_SSH_STALL_AFTER": str(10 * _LARGE_FILE_BYTES)})
        )

    def test_path_and_glob_both_restrict_a_search(self) -> None:
        for ref in ((), ("--ref", "main")):
            with self.subTest(ref=ref):
                output = self.read(
                    "rg", *ref, "--path", "docs", "--glob", "*.md", self.repo, "needle"
                )
                self.assertIn("docs/guide.md", output)
                self.assertNotIn("docs/guide.txt", output)
                self.assertNotIn("src/app/main.md", output)

    def test_search_that_selects_no_files_has_no_matches(self) -> None:
        for args in (("--glob", "*.rs"), ("--path", "docs", "--type", "rust")):
            with self.subTest(args):
                self.assertIn("no matches", self.read("rg", *args, self.repo, "needle"))

    def test_invalid_file_filter_is_an_error(self) -> None:
        self.commit({"images/logo.png": "x\n"})
        for path in ("docs", "images"):
            with self.subTest(path):
                result = self.scout("rg", "--path", path, "--type", "nonsense", self.repo, "needle")
                self.assertEqual(result.exit_code, 1, result.output)
                self.assertIn("nonsense", result.output)

    def test_find_expands_brace_alternatives(self) -> None:
        self.commit({"templates/{{cookiecutter.name}}/setup.cfg": "x\n"})
        cases = {
            "docs/*.{md,txt}": {"docs/guide.md", "docs/guide.txt"},
            "{docs/*,src/{app,lib}/**}.md": {"docs/guide.md", "src/app/main.md"},
            "{{cookiecutter.name}}/*": {"templates/{{cookiecutter.name}}/setup.cfg"},
            "{app,{{cookiecutter.name}}}/*": {
                "src/app/main.md",
                "templates/{{cookiecutter.name}}/setup.cfg",
            },
        }
        for pattern, expected in cases.items():
            with self.subTest(pattern):
                output = self.read("find", self.repo, pattern)
                self.assertEqual(set(output.split("\n\n", 1)[1].split()), expected)

    def test_whole_repository_search_covers_every_committed_file(self) -> None:
        self.commit({".gitignore": "docs/\n"})
        self.git("add", "-f", "docs")
        for ref in ((), ("--ref", "main")):
            with self.subTest(ref=ref):
                output = self.read("rg", *ref, "-l", self.repo, "needle")
                for path in ("docs/guide.md", "src/app/main.md", ".github/ci.md"):
                    self.assertIn(path, output)

    def test_missing_paths_are_reported(self) -> None:
        some = self.read("rg", "--path", "docs", "--path", "nope", self.repo, "needle")
        self.assertIn("omitted missing paths: nope", some)
        self.assertIn("docs/guide.md", some)
        for command in (("rg", "--path", "nope", self.repo, "x"), ("cat", self.repo, "nope")):
            with self.subTest(command):
                result = self.scout(*command)
                self.assertEqual(result.exit_code, 1, result.output)
                self.assertIn("not found: nope", result.output)

    def test_symlinks_inside_the_repository_are_followed(self) -> None:
        (self.origin / "manual").symlink_to("docs")
        (self.origin / "README.md").symlink_to("docs/guide.md")
        self.commit({})
        self.assertIn("needle in the guide", self.read("cat", self.repo, "README.md"))
        for path in ("manual", "manual/guide.md", "README.md"):
            with self.subTest(path):
                self.assertIn(
                    "needle in the guide", self.read("rg", "--path", path, self.repo, "needle")
                )

    def test_large_files_already_held_are_not_downloaded_again(self) -> None:
        self.commit({f"notes/{number}.md": f"needle {number}\n" for number in range(20)})
        self.read("rg", "--path", "large", self.repo, "needle")
        with (
            mock.patch.object(_clone, "MAX_DOWNLOAD_BYTES", 1_000_000),
            mock.patch.dict(os.environ, {"FAKE_SSH_STALL_AFTER": str(_STALL_AFTER)}),
        ):
            self.assertIn("notes/7.md", self.read("rg", "-l", self.repo, "needle"))

    def test_search_after_a_small_upstream_change_downloads_only_the_change(self) -> None:
        self.read("rg", self.repo, "needle")
        self.commit({"docs/guide.md": "needle was rewritten\n"})
        with (
            mock.patch.object(_clone, "STALE_SECONDS", -1),
            mock.patch.object(_clone, "MAX_DOWNLOAD_BYTES", 1_000_000),
            mock.patch.dict(os.environ, {"FAKE_SSH_STALL_AFTER": str(_STALL_AFTER)}),
        ):
            self.assertIn("rewritten", self.read("rg", self.repo, "needle"))

    def test_refresh_works_when_held_files_exceed_the_size_limit(self) -> None:
        self.commit({"big/data.txt": random.Random(1).randbytes(_LARGE_FILE_BYTES // 2).hex()})
        self.read("find", self.repo, "*.md")
        self.commit({"docs/first.md": "first change\n"})
        with mock.patch.object(_clone, "STALE_SECONDS", -1):
            self.read("find", self.repo, "*.md")
        for path in ("large", "big"):
            self.read("rg", "--path", path, self.repo, "0")
        with (
            mock.patch.object(_clone, "STALE_SECONDS", -1),
            mock.patch.object(_clone, "MAX_DOWNLOAD_BYTES", 1_000_000),
            mock.patch.object(_clone, "_POLL_SECONDS", 0.005),
        ):
            for number in range(8):
                self.commit({f"docs/{number}.md": f"change {number}\n"})
                self.assertIn(f"docs/{number}.md", self.read("find", self.repo, "*.md"))

    def test_stale_copy_is_refreshed_and_older_refs_stay_readable(self) -> None:
        old = self.git("rev-parse", "HEAD")
        self.assertIn("in the guide", self.read("cat", self.repo, "docs/guide.md"))
        self.commit({"docs/guide.md": "needle was rewritten\n"})
        with mock.patch.object(_clone, "STALE_SECONDS", -1):
            self.assertIn("rewritten", self.read("cat", self.repo, "docs/guide.md"))
            self.assertIn("rewritten", self.read("rg", "--path", "docs", self.repo, "needle"))
            old_guide = self.read("cat", "--ref", old, self.repo, "docs/guide.md")
        self.assertIn("in the guide", old_guide)
