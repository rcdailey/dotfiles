"""Updates resolve users and milestones by name, and `none` clears a field.

Each test runs a command through Click against a fake Linear API and asserts the mutation input
the CLI sends, or that no mutation is sent when a lookup fails.
"""

from __future__ import annotations

import unittest
from typing import Any

from click.testing import CliRunner
from fake_linear import FakeLinear

from linear_cli import issue, milestone, project

PROJECT_ID = "11111111-2222-3333-4444-555555555555"
USERS = [
    {"id": "user-robert", "name": "Robert Dailey", "email": "robert@example.com"},
    {"id": "user-sam-a", "name": "Sam", "email": "sam.a@example.com"},
    {"id": "user-sam-b", "name": "Sam", "email": "sam.b@example.com"},
]
MILESTONE: dict[str, Any] = {
    "id": "ms-hardening",
    "name": "Hardening",
    "issues": {
        "pageInfo": {"hasNextPage": False},
        "nodes": [{"identifier": "ENG-1", "state": {"name": "Done"}}],
    },
}
EMPTY_MILESTONE: dict[str, Any] = {"id": "ms-empty", "name": "Empty", "issues": {"nodes": []}}


class Linear(FakeLinear):
    """Answers name lookups from fixed data."""

    def field_projects(self, **_: object) -> dict:
        return {"nodes": [{"id": PROJECT_ID}]}

    def field_projectMilestones(self, filter: dict, **_: object) -> dict:
        name = filter["name"]["eqIgnoreCase"].lower()
        return {"nodes": [m for m in (MILESTONE, EMPTY_MILESTONE) if m["name"].lower() == name]}

    def field_users(self, filter: dict) -> dict:
        ref = filter["or"][0]["name"]["eqIgnoreCase"].lower()
        return {"nodes": [u for u in USERS if ref in (u["name"].lower(), u["email"].lower())]}

    def field_issueUpdate(self, id: str, input: dict) -> dict:
        return {"success": True, "issue": {"identifier": id}}

    def field_projectMilestoneUpdate(self, id: str, input: dict) -> dict:
        return {"success": True, "projectMilestone": {}}

    def field_projectMilestoneDelete(self, id: str) -> dict:
        return {"success": True}

    def field_projectUpdate(self, id: str, input: dict) -> dict:
        return {"success": True, "project": {}}


class UpdateByNameTest(unittest.TestCase):
    def setUp(self) -> None:
        self.linear = Linear()
        self.linear.install(self)
        self.runner = CliRunner()

    def run_ok(self, cli, args: list[str]) -> str:
        result = self.runner.invoke(cli, args)
        self.assertEqual(result.exit_code, 0, result.output)
        return result.output

    def run_fails(self, cli, args: list[str], message: str) -> None:
        result = self.runner.invoke(cli, args)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn(message, result.output)
        self.assertEqual(self.linear.mutations, [])

    def test_issue_update_none_clears_fields(self) -> None:
        self.run_ok(
            issue.cli,
            [
                "update",
                "ENG-1",
                "--assignee",
                "none",
                "--estimate",
                "none",
                "--parent",
                "none",
                "--project",
                "none",
                "--milestone",
                "none",
            ],
        )
        cleared = {
            "assigneeId": None,
            "estimate": None,
            "parentId": None,
            "projectId": None,
            "projectMilestoneId": None,
        }
        self.assertEqual(
            self.linear.mutations, [("issueUpdate", {"id": "ENG-1", "input": cleared})]
        )

    def test_multi_issue_update_clears_milestone(self) -> None:
        self.run_ok(issue.cli, ["update", "ENG-1", "ENG-2", "--milestone", "none"])
        cleared = {"projectMilestoneId": None}
        self.assertEqual(
            self.linear.mutations,
            [
                ("issueUpdate", {"id": "ENG-1", "input": cleared}),
                ("issueUpdate", {"id": "ENG-2", "input": cleared}),
            ],
        )

    def test_milestone_name_cannot_combine_with_project_none(self) -> None:
        self.run_fails(
            issue.cli,
            ["update", "ENG-1", "--project", "none", "--milestone", "Hardening"],
            "--milestone needs a project",
        )

    def test_issue_update_assigns_user_by_name(self) -> None:
        self.run_ok(issue.cli, ["update", "ENG-1", "--assignee", "robert dailey"])
        self.assertEqual(
            self.linear.mutations,
            [("issueUpdate", {"id": "ENG-1", "input": {"assigneeId": "user-robert"}})],
        )

    def test_ambiguous_user_name_fails_without_mutation(self) -> None:
        self.run_fails(issue.cli, ["update", "ENG-1", "--assignee", "Sam"], "matches several users")

    def test_unknown_user_fails_without_mutation(self) -> None:
        self.run_fails(issue.cli, ["update", "ENG-1", "--assignee", "Nobody"], "not found")

    def test_milestone_update_by_name(self) -> None:
        self.run_ok(
            milestone.cli,
            [
                "update",
                "hardening",
                "--project",
                "LTI",
                "--target-date",
                "2026-12-01",
                "--description",
                "none",
            ],
        )
        self.assertEqual(
            self.linear.mutations,
            [
                (
                    "projectMilestoneUpdate",
                    {
                        "id": "ms-hardening",
                        "input": {"targetDate": "2026-12-01", "description": None},
                    },
                )
            ],
        )

    def test_milestone_delete_without_issues(self) -> None:
        self.run_ok(milestone.cli, ["delete", "empty", "--project", "LTI"])
        self.assertEqual(self.linear.mutations, [("projectMilestoneDelete", {"id": "ms-empty"})])

    def test_milestone_delete_refuses_attached_issues_including_closed(self) -> None:
        self.run_fails(milestone.cli, ["delete", "Hardening", "--project", "LTI"], "ENG-1 [Done]")

    def test_milestone_delete_force_lists_affected_issues(self) -> None:
        output = self.run_ok(milestone.cli, ["delete", "Hardening", "--project", "LTI", "--force"])
        self.assertEqual(
            self.linear.mutations, [("projectMilestoneDelete", {"id": "ms-hardening"})]
        )
        self.assertIn("ENG-1", output)

    def test_unknown_milestone_fails_without_mutation(self) -> None:
        self.run_fails(
            milestone.cli, ["delete", "Nope", "--project", "LTI"], "milestone 'Nope' not found"
        )

    def test_project_update_sets_and_clears_dates_and_lead(self) -> None:
        self.run_ok(
            project.cli,
            [
                "update",
                PROJECT_ID,
                "--start-date",
                "2026-01-05",
                "--target-date",
                "none",
                "--lead",
                "robert@example.com",
            ],
        )
        self.assertEqual(
            self.linear.mutations,
            [
                (
                    "projectUpdate",
                    {
                        "id": PROJECT_ID,
                        "input": {
                            "startDate": "2026-01-05",
                            "targetDate": None,
                            "leadId": "user-robert",
                        },
                    },
                )
            ],
        )

    def test_project_update_clears_lead(self) -> None:
        self.run_ok(project.cli, ["update", PROJECT_ID, "--lead", "none"])
        self.assertEqual(
            self.linear.mutations,
            [("projectUpdate", {"id": PROJECT_ID, "input": {"leadId": None}})],
        )


if __name__ == "__main__":
    unittest.main()
