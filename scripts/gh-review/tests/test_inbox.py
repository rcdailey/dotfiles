import unittest
from unittest import mock

from click.testing import CliRunner
from gh_review import _rebase, inbox, stack
from gh_review._errors import GhError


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


APPROVED_AT = "2026-12-10T16:00:00Z"
PUSHED_AT = "2026-12-10T20:00:00Z"


def _file_change(patch_line: str, line_number: int) -> dict:
    patch = f"@@ -{line_number},2 +{line_number},3 @@ class Service\n context\n+{patch_line}"
    return {"filename": "service.ts", "status": "modified", "sha": "blob", "patch": patch}


def _approved_then_pushed(review_state: str = "APPROVED") -> dict:
    """A PR whose old head `old` was reviewed and whose branch now holds `new`."""
    pr = _pr(30, "dev", "feature", "main")
    pr["commits"] = {
        "totalCount": 1,
        "nodes": [
            {
                "commit": {
                    "oid": "new",
                    "abbreviatedOid": "new",
                    "committedDate": PUSHED_AT,
                    "messageHeadline": "generate proposals",
                }
            }
        ],
    }
    pr["reviews"] = {
        "nodes": [
            {
                "author": {"login": "me", "__typename": "User"},
                "submittedAt": APPROVED_AT,
                "state": review_state,
                "commit": {"oid": "old"},
            }
        ]
    }
    return pr


def _run_with_commits(pr: dict, commits: dict[str, list[dict]]) -> str:
    """Run the inbox with GitHub serving `commits` as sha -> changed files."""

    def rest(method: str, endpoint: str) -> object:
        if endpoint.startswith("repos/owner/repo/commits?sha=old"):
            return [{"sha": "old"}]
        sha = endpoint.removeprefix("repos/owner/repo/commits/")
        if sha not in commits:
            raise GhError("Not Found", status=404)
        return {"files": commits[sha]}

    with mock.patch.object(_rebase, "gh_rest_json", side_effect=rest):
        return _run([pr])


class InboxApprovedRebaseTest(unittest.TestCase):
    def test_rebase_of_standing_approval_is_skipped(self) -> None:
        output = _run_with_commits(
            _approved_then_pushed(),
            {"old": [_file_change("draft()", 10)], "new": [_file_change("draft()", 42)]},
        )

        block = _block(output, 30)
        self.assertIn("SKIP", block.splitlines()[0])
        self.assertIn("every commit has the patch you approved", block)

    def test_changed_patch_after_approval_needs_re_review(self) -> None:
        output = _run_with_commits(
            _approved_then_pushed(),
            {"old": [_file_change("draft()", 10)], "new": [_file_change("draft(retry)", 42)]},
        )

        block = _block(output, 30)
        self.assertIn("RE-REVIEW", block.splitlines()[0])
        self.assertIn("- new generate proposals", block)

    def test_dismissed_approval_needs_re_review_even_for_a_rebase(self) -> None:
        output = _run_with_commits(
            _approved_then_pushed("DISMISSED"),
            {"old": [_file_change("draft()", 10)], "new": [_file_change("draft()", 42)]},
        )

        self.assertIn("RE-REVIEW", _block(output, 30).splitlines()[0])

    def test_unreadable_approved_commit_needs_re_review(self) -> None:
        output = _run_with_commits(_approved_then_pushed(), {"new": [_file_change("draft()", 42)]})

        self.assertIn("RE-REVIEW", _block(output, 30).splitlines()[0])

    def test_rebase_with_a_new_comment_is_a_reply(self) -> None:
        pr = _approved_then_pushed()
        pr["comments"] = {
            "nodes": [
                {
                    "author": {"login": "dev", "__typename": "User"},
                    "createdAt": PUSHED_AT,
                    "body": "Can you look again?",
                }
            ]
        }

        output = _run_with_commits(
            pr, {"old": [_file_change("draft()", 10)], "new": [_file_change("draft()", 42)]}
        )

        block = _block(output, 30)
        self.assertIn("REPLY", block.splitlines()[0])
        self.assertIn("every commit has the patch you approved", block)
        self.assertNotIn("- new generate proposals", block)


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
