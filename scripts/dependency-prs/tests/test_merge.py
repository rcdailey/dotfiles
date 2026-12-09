"""`merge` approves and merges only the assessed head, and picks direct merge or auto-merge.

Each test runs the command through Click against a fake GitHub GraphQL endpoint that serves one
PR whose merge state changes per read, and asserts the mutations sent and the printed outcome.
"""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from click.testing import CliRunner

from dependency_prs import merge

HEAD = "a" * 40
OTHER_HEAD = "b" * 40
RULES = {"name": "master", "rules": {"nodes": []}}


class FakeGitHub:
    """Serves PR reads from a queue of merge states and records mutations by name."""

    def __init__(self, *states: str, **pr: Any) -> None:
        self.states = list(states)
        self.pr = {
            "id": "PR_1",
            "state": "OPEN",
            "isDraft": False,
            "headRefOid": HEAD,
            "viewerLatestReview": None,
            "autoMergeRequest": None,
            "baseRef": RULES,
            **pr,
        }
        self.repository = {"rebaseMergeAllowed": True, "squashMergeAllowed": True}
        self.mutations: list[tuple[str, dict[str, Any]]] = []
        self.auto_merge_error: str | None = None
        self.missing: set[int] = set()

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        for name in ("addPullRequestReview", "enablePullRequestAutoMerge", "mergePullRequest"):
            if name in query:
                self.mutations.append((name, variables))
                if name == "enablePullRequestAutoMerge" and self.auto_merge_error:
                    return {"errors": [{"message": self.auto_merge_error}]}
                return {"data": {}}
        if variables["number"] in self.missing:
            repository = {**self.repository, "pullRequest": None}
            errors = [{"message": f"no PR {variables['number']}"}]
            return {"data": {"repository": repository}, "errors": errors}
        status = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        pr = {**self.pr, "mergeStateStatus": status}
        return {"data": {"repository": {**self.repository, "pullRequest": pr}}}

    def names(self) -> list[str]:
        return [name for name, _ in self.mutations]


def run(fake: FakeGitHub, *targets: str) -> Any:
    with (
        mock.patch("dependency_prs._gh.graphql", fake.graphql),
        mock.patch("dependency_prs.merge.time.sleep"),
    ):
        return CliRunner().invoke(merge.cli, ["-R", "owner/repo", *targets])


class MergeTest(unittest.TestCase):
    def test_mergeable_pr_is_approved_then_merged_at_its_assessed_head(self) -> None:
        fake = FakeGitHub("CLEAN")
        result = run(fake, f"7:{HEAD}")
        self.assertEqual(result.output, "#7 merged (rebase)\n")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(fake.names(), ["addPullRequestReview", "mergePullRequest"])
        self.assertEqual(fake.mutations[1][1], {"id": "PR_1", "method": "REBASE", "head": HEAD})

    def test_moved_head_is_refused_without_approving(self) -> None:
        fake = FakeGitHub("CLEAN", headRefOid=OTHER_HEAD)
        result = run(fake, f"7:{HEAD}")
        self.assertIn("#7 failed: head moved to " + OTHER_HEAD, result.output)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(fake.mutations, [])

    def test_blocked_pr_gets_auto_merge(self) -> None:
        fake = FakeGitHub("BLOCKED")
        result = run(fake, f"7:{HEAD}")
        self.assertEqual(result.output, "#7 auto-merge enabled (rebase); GitHub reports BLOCKED\n")
        self.assertEqual(fake.names(), ["addPullRequestReview", "enablePullRequestAutoMerge"])

    def test_auto_merge_refused_as_clean_merges_directly(self) -> None:
        fake = FakeGitHub("BLOCKED")
        fake.auto_merge_error = "Pull request Pull request is in clean status"
        result = run(fake, f"7:{HEAD}")
        self.assertEqual(result.output, "#7 merged (rebase)\n")
        self.assertEqual(fake.names()[-1], "mergePullRequest")

    def test_unknown_merge_state_is_awaited_before_choosing(self) -> None:
        # First read is the approval step, then the merge step polls past UNKNOWN.
        fake = FakeGitHub("UNKNOWN", "UNKNOWN", "UNKNOWN", "CLEAN")
        result = run(fake, f"7:{HEAD}")
        self.assertEqual(result.output, "#7 merged (rebase)\n")
        self.assertNotIn("enablePullRequestAutoMerge", fake.names())

    def test_stale_auto_merge_on_mergeable_pr_is_merged_directly(self) -> None:
        fake = FakeGitHub("CLEAN", autoMergeRequest={"enabledAt": "2026-12-09T00:00:00Z"})
        result = run(fake, f"7:{HEAD}")
        self.assertEqual(result.output, "#7 merged (rebase)\n")

    def test_existing_approval_is_not_repeated(self) -> None:
        fake = FakeGitHub("CLEAN", viewerLatestReview={"state": "APPROVED"})
        run(fake, f"7:{HEAD}")
        self.assertEqual(fake.names(), ["mergePullRequest"])

    def test_base_without_rebase_or_squash_is_refused(self) -> None:
        fake = FakeGitHub("CLEAN")
        fake.repository = {"rebaseMergeAllowed": False, "squashMergeAllowed": False}
        result = run(fake, f"7:{HEAD}")
        self.assertIn("#7 failed: base branch master allows neither", result.output)
        self.assertEqual(fake.mutations, [])

    def test_ruleset_limits_the_method(self) -> None:
        rule = {"type": "PULL_REQUEST", "parameters": {"allowedMergeMethods": ["SQUASH"]}}
        fake = FakeGitHub("CLEAN", baseRef={"name": "master", "rules": {"nodes": [rule]}})
        result = run(fake, f"7:{HEAD}")
        self.assertEqual(result.output, "#7 merged (squash)\n")

    def test_one_failure_does_not_stop_the_others(self) -> None:
        fake = FakeGitHub("CLEAN")
        fake.missing.add(8)
        result = run(fake, f"8:{HEAD}", f"7:{HEAD}")
        self.assertEqual(result.output, "#8 failed: no PR 8\n#7 merged (rebase)\n")
        self.assertEqual(result.exit_code, 1)

    def test_malformed_target_is_a_usage_error(self) -> None:
        result = CliRunner().invoke(merge.cli, ["-R", "owner/repo", "7:abc"])
        self.assertEqual(result.exit_code, 2)
        self.assertIn("NUMBER:FULL_HEAD_SHA", result.output)


if __name__ == "__main__":
    unittest.main()
