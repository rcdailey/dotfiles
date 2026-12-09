"""`list` prints the merge method per base and ranks bot PRs: security, major, minor, patch.

Each test runs the command through Click against a fake GitHub GraphQL response and asserts the
printed lines, which `/upgrade-prs` parses.
"""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from click.testing import CliRunner

from dependency_prs import list as list_command

HEAD = "c" * 40
BASE = {"name": "main", "rules": {"nodes": []}}


def pr(number: int, title: str, created: str, **fields: Any) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "body": "",
        "createdAt": f"{created}T00:00:00Z",
        "headRefOid": HEAD,
        "author": {"login": "renovate"},
        "comments": {"nodes": []},
        "labels": {"nodes": []},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
        "baseRef": BASE,
        **fields,
    }


def repository(*prs: dict[str, Any], alerts: list[tuple[str, str]] | None = None) -> Any:
    alert_nodes = [
        {"securityVulnerability": {"package": {"name": p}}, "securityAdvisory": {"ghsaId": g}}
        for p, g in alerts or []
    ]
    return {
        "data": {
            "repository": {
                "rebaseMergeAllowed": True,
                "squashMergeAllowed": True,
                "hasVulnerabilityAlertsEnabled": True,
                "vulnerabilityAlerts": {"totalCount": len(alert_nodes), "nodes": alert_nodes},
                "pullRequests": {"totalCount": len(prs), "nodes": list(prs)},
            }
        }
    }


def run(response: Any) -> list[str]:
    with mock.patch("dependency_prs._gh.graphql", return_value=response):
        result = CliRunner().invoke(list_command.cli, ["-R", "owner/repo"])
    assert result.exit_code == 0, result.output
    return result.output.splitlines()


class ListTest(unittest.TestCase):
    def test_ranks_security_then_major_minor_patch_oldest_first(self) -> None:
        lines = run(
            repository(
                pr(1, "Update a (1.2.0 -> 1.2.1)", "2026-01-01"),
                pr(2, "Update b (1.2.0 -> 1.3.0)", "2026-01-03"),
                pr(3, "Update c (1.2.0 -> 1.4.0)", "2026-01-02"),
                pr(4, "Update d (1.0 -> 2.0)", "2026-01-04"),
                pr(5, "Bump lodash from 4.1 to 4.2", "2026-01-05", author={"login": "dependabot"}),
                pr(6, "Fix typo", "2026-01-01", author={"login": "human"}),
                alerts=[("lodash", "GHSA-1"), ("other", "GHSA-2")],
            )
        )
        self.assertEqual(
            lines,
            [
                "merge main rebase",
                (
                    "5 pass minor/version 2026-01-05 security=GHSA-1 app/dependabot"
                    " Bump lodash from 4.1 to 4.2"
                ),
                "4 pass major/version 2026-01-04 app/renovate Update d (1.0 -> 2.0)",
                "3 pass minor/version 2026-01-02 app/renovate Update c (1.2.0 -> 1.4.0)",
                "2 pass minor/version 2026-01-03 app/renovate Update b (1.2.0 -> 1.3.0)",
                "1 pass patch/version 2026-01-01 app/renovate Update a (1.2.0 -> 1.2.1)",
            ],
        )

    def test_label_beats_title_and_unknown_when_no_signal(self) -> None:
        lines = run(
            repository(
                pr(1, "Update x (major) 1.0 -> 1.1", "2026-01-01", labels={"nodes": []}),
                pr(2, "Update y 1.0 -> 2.0", "2026-01-02", labels={"nodes": [{"name": "patch"}]}),
                pr(3, "Update z", "2026-01-03"),
            )
        )
        self.assertEqual(
            [line.split(" ")[:3] for line in lines[1:]],
            [
                ["1", "pass", "major/title"],
                ["3", "pass", "unknown/none"],
                ["2", "pass", "patch/label"],
            ],
        )

    def test_skip_marker_is_current_only_for_the_head_it_names(self) -> None:
        def marker(sha: str, mine: bool = True) -> dict[str, Any]:
            body = f"<!-- upgrade-prs:skip head={sha} -->\nwaiting on upstream"
            return {"body": body, "viewerDidAuthor": mine}

        lines = run(
            repository(
                pr(1, "Update a 1.0 -> 1.1", "2026-01-01", comments={"nodes": [marker(HEAD)]}),
                pr(2, "Update b 1.0 -> 1.1", "2026-01-02", comments={"nodes": [marker("d" * 40)]}),
                pr(
                    3,
                    "Update c 1.0 -> 1.1",
                    "2026-01-03",
                    comments={"nodes": [marker(HEAD, False)]},
                ),
            )
        )
        self.assertIn("skip=current", lines[1])
        self.assertIn("skip=stale", lines[2])
        self.assertNotIn("skip=", lines[3])

    def test_unreadable_alerts_and_check_states(self) -> None:
        response = repository(
            pr(1, "Update a 1.0 -> 1.1", "2026-01-01", commits={"nodes": []}),
            pr(2, "Update b 1.0 -> 1.1", "2026-01-02", labels={"nodes": [{"name": "security"}]}),
        )
        response["data"]["repository"]["vulnerabilityAlerts"] = None
        lines = run(response)
        self.assertEqual(lines[1], "alerts unavailable")
        self.assertTrue(lines[2].startswith("2 pass minor/version 2026-01-02 security app/"))
        self.assertTrue(lines[3].startswith("1 none "))

    def test_no_bot_prs_prints_nothing(self) -> None:
        self.assertEqual(run(repository(pr(1, "Fix", "2026-01-01", author={"login": "me"}))), [])


if __name__ == "__main__":
    unittest.main()
