"""`project update --state` resolves a project status display name to its ID."""

from __future__ import annotations

import unittest

from click.testing import CliRunner
from fake_linear import FakeLinear

from linear_cli.project import cli

PROJECT_ID = "11111111-2222-3333-4444-555555555555"
STATUSES = [{"id": "status-started", "name": "In Progress"}, {"id": "status-done", "name": "Done"}]


class Linear(FakeLinear):
    def field_projects(self, **_: object) -> dict:
        return {"nodes": [{"id": PROJECT_ID}]}

    def field_projectStatuses(self) -> dict:
        return {"nodes": STATUSES}

    def field_projectUpdate(self, id: str, input: dict) -> dict:
        return {"success": True, "project": {"name": "Roadmap"}}


class ProjectUpdateStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.linear = Linear()
        self.linear.install(self)
        self.runner = CliRunner()

    def test_state_name_sets_status_id_case_insensitively(self) -> None:
        result = self.runner.invoke(cli, ["update", "Roadmap", "--state", "done"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            self.linear.mutations,
            [("projectUpdate", {"id": PROJECT_ID, "input": {"statusId": "status-done"}})],
        )

    def test_state_combines_with_other_fields_for_uuid_reference(self) -> None:
        result = self.runner.invoke(
            cli, ["update", PROJECT_ID, "--name", "Renamed", "--state", "In Progress"]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            self.linear.mutations,
            [
                (
                    "projectUpdate",
                    {"id": PROJECT_ID, "input": {"name": "Renamed", "statusId": "status-started"}},
                )
            ],
        )

    def test_unknown_state_fails_without_mutation(self) -> None:
        result = self.runner.invoke(cli, ["update", "Roadmap", "--state", "Shipped"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("project status 'Shipped' not found", result.output)
        self.assertEqual(self.linear.mutations, [])


if __name__ == "__main__":
    unittest.main()
