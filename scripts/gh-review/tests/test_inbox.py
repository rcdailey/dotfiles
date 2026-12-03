import unittest
from unittest import mock

from click.testing import CliRunner
from gh_review import inbox, stack


def _pr(
    number: int, author: str, head: str, base: str, *, draft: bool = False, fork: bool = False
) -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
        "isDraft": draft,
        "isCrossRepository": fork,
        "updatedAt": "2026-10-01T00:00:00Z",
        "headRefName": head,
        "baseRefName": base,
        "author": {"login": author, "__typename": "User"},
        "commits": {"nodes": []},
        "reviews": {"nodes": []},
        "reviewThreads": {"nodes": []},
        "comments": {"nodes": []},
    }


def _repository(prs: list[dict]) -> dict:
    return {
        "defaultBranchRef": {"name": "main"},
        "openPrs": {"nodes": prs},
        "pullRequests": {"nodes": prs},
    }


def _run(prs: list[dict]) -> str:
    data = {"data": {"viewer": {"login": "me"}, "repository": _repository(prs)}}
    with mock.patch.object(inbox, "gh_graphql", return_value=data):
        result = CliRunner().invoke(inbox.cli, ["owner/repo"])
    if result.exit_code != 0:
        raise AssertionError(result.output)
    return result.output


def _run_stack(prs: list[dict], number: int) -> str:
    target = next(pr for pr in prs if pr["number"] == number)
    data = {"data": {"repository": {**_repository(prs), "pullRequest": target}}}
    with mock.patch.object(stack, "gh_graphql", return_value=data):
        result = CliRunner().invoke(stack.cli, ["owner/repo", str(number)])
    if result.exit_code != 0:
        raise AssertionError(result.output)
    return result.output


def _block(output: str, number: int) -> str:
    return next(b for b in output.split("\n\n") if b.startswith(f"#{number} "))


class InboxStackTest(unittest.TestCase):
    def test_lists_every_open_pr_below_bottom_first_including_omitted_ones(self) -> None:
        output = _run(
            [
                _pr(3, "dev", "c", "b"),
                _pr(2, "dev", "b", "a", draft=True),
                _pr(1, "me", "a", "main"),
            ]
        )

        self.assertIn("stacked on: #1 > #2", _block(output, 3))
        self.assertEqual([b.split()[0] for b in output.split("\n\n")], ["#3"])

    def test_pr_on_a_branch_with_no_open_pr_has_no_stack_line(self) -> None:
        output = _run([_pr(5, "dev", "e", "merged-branch"), _pr(6, "dev", "f", "main")])

        self.assertNotIn("stacked on", output)

    def test_branch_cycle_terminates(self) -> None:
        output = _run([_pr(7, "dev", "x", "y"), _pr(8, "dev", "y", "x")])

        self.assertIn("stacked on: #8", _block(output, 7))
        self.assertIn("stacked on: #7", _block(output, 8))

    def test_fork_pr_is_not_a_stack_member(self) -> None:
        output = _run(
            [_pr(20, "dev", "feature-x", "main", fork=True), _pr(21, "dev", "y", "feature-x")]
        )

        self.assertNotIn("stacked on", output)

    def test_default_branch_head_is_not_a_stack_member(self) -> None:
        output = _run([_pr(10, "dev", "main", "production"), _pr(11, "dev", "feature", "main")])

        self.assertNotIn("stacked on", output)


class StackCommandTest(unittest.TestCase):
    def test_resolves_stack_for_a_pr_the_inbox_omits(self) -> None:
        prs = [
            _pr(3, "me", "c", "b", draft=True),
            _pr(2, "dev", "b", "a"),
            _pr(1, "me", "a", "main"),
        ]

        self.assertEqual(_run_stack(prs, 3).strip(), "stacked on: #1 > #2")

    def test_reports_an_unstacked_pr(self) -> None:
        self.assertEqual(_run_stack([_pr(6, "dev", "f", "main")], 6).strip(), "not stacked")


if __name__ == "__main__":
    unittest.main()
