"""Issues join and leave cycles by team-relative reference, and cycles show where agents read.

Each test runs a command through Click against a fake Linear API and asserts the mutation input
the CLI sends, or the text it prints.
"""

from __future__ import annotations

import tempfile
import unittest
from typing import Any
from unittest import mock

from click.testing import CliRunner
from fake_linear import FakeError, FakeLinear

from linear_cli import cycle, issue

EMPTY_PAGE = {"pageInfo": {"hasNextPage": False}, "nodes": []}
# Cycles run Monday to Sunday in Berlin: midnight Berlin is 23:00 UTC the day before.
CYCLES: list[dict[str, Any]] = [
    {
        "id": "cyc-41",
        "number": 41,
        "name": None,
        "startsAt": "2026-11-22T23:00:00.000Z",
        "endsAt": "2026-12-06T23:00:00.000Z",
        "isPrevious": True,
    },
    {
        "id": "cyc-43",
        "number": 43,
        "name": "Launch",
        "startsAt": "2026-12-20T23:00:00.000Z",
        "endsAt": "2027-01-03T23:00:00.000Z",
        "isNext": True,
        "isFuture": True,
    },
    {
        "id": "cyc-42",
        "number": 42,
        "name": "Hardening",
        "startsAt": "2026-12-06T23:00:00.000Z",
        "endsAt": "2026-12-20T23:00:00.000Z",
        "isActive": True,
    },
]
TEAM = {"id": "team-eng", "timezone": "Europe/Berlin", "cycles": {**EMPTY_PAGE, "nodes": CYCLES}}
# Each issue's team answers cycle lookups with that team's own cycle.
ISSUE_CYCLES = {"ENG-1": "cyc-eng", "ENG-2": "cyc-eng", "OPS-1": "cyc-ops", "OPS-2": None}


class Linear(FakeLinear):
    """Answers team, cycle, and issue lookups from fixed data."""

    def field_teams(self, filter: dict) -> dict:
        return {"nodes": [TEAM] if filter["key"]["eqIgnoreCase"].lower() == "eng" else []}

    def field_cycles(self, filter: dict, first: int) -> dict:
        number = filter.get("number", {}).get("eq")
        active = filter.get("isActive", {}).get("eq")
        matches = [c for c in CYCLES if c["number"] == number or (active and c.get("isActive"))]
        return {"nodes": matches if filter["team"]["key"]["eqIgnoreCase"] == "ENG" else []}

    def field_issue(self, id: str, **_: object) -> dict:
        if id not in ISSUE_CYCLES:
            raise FakeError("Entity not found: Issue")
        cycle_id = ISSUE_CYCLES[id]
        return {
            "id": f"uuid-{id}",
            "identifier": id,
            "title": "Issue",
            "updatedAt": "2026-12-07T10:00:00.000Z",
            "priority": 0,
            "team": {"cycles": {"nodes": [{"id": cycle_id}] if cycle_id else []}},
            "cycle": {**CYCLES[2], "team": {"timezone": "Europe/Berlin"}},
            "children": EMPTY_PAGE,
            "comments": {"nodes": []},
        }

    def field_issueCreate(self, input: dict) -> dict:
        return {"success": True, "issue": {"identifier": "ENG-9", "title": input["title"]}}

    def field_issueUpdate(self, id: str, input: dict) -> dict:
        if id not in ISSUE_CYCLES:
            raise FakeError("Entity not found: Issue")
        return {"success": True, "issue": {"identifier": id, "title": "Issue"}}


class CycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.linear = Linear()
        self.linear.install(self)
        self.runner = CliRunner()

    def invoke(self, cli, args: list[str], exit_code: int = 0) -> str:
        result = self.runner.invoke(cli, args)
        self.assertEqual(result.exit_code, exit_code, result.output)
        return result.output

    def updates(self) -> list[tuple[str, Any]]:
        return [(args["id"], args["input"]) for field, args in self.linear.mutations]

    def test_create_assigns_cycle_resolved_in_team(self) -> None:
        self.invoke(issue.cli, ["create", "--title", "T", "--team", "ENG", "--cycle", "active"])
        (field, args), *_ = self.linear.mutations
        self.assertEqual((field, args["input"]["cycleId"]), ("issueCreate", "cyc-42"))

    def test_create_with_unknown_cycle_creates_nothing(self) -> None:
        output = self.invoke(
            issue.cli, ["create", "--title", "T", "--team", "ENG", "--cycle", "99"], exit_code=1
        )
        self.assertIn("cycle '99' not found", output)
        self.assertEqual(self.linear.mutations, [])

    def test_update_uses_cycle_of_issue_team(self) -> None:
        self.invoke(issue.cli, ["update", "OPS-1", "--cycle", "active"])
        self.assertEqual(self.updates(), [("OPS-1", {"cycleId": "cyc-ops"})])

    def test_update_none_removes_cycle(self) -> None:
        self.invoke(issue.cli, ["update", "ENG-1", "ENG-2", "--cycle", "none"])
        self.assertEqual(
            self.updates(), [("ENG-1", {"cycleId": None}), ("ENG-2", {"cycleId": None})]
        )

    def test_update_many_gives_each_issue_its_team_cycle(self) -> None:
        self.invoke(issue.cli, ["update", "ENG-1", "OPS-1", "--cycle", "3"])
        self.assertEqual(
            self.updates(), [("ENG-1", {"cycleId": "cyc-eng"}), ("OPS-1", {"cycleId": "cyc-ops"})]
        )

    def test_update_many_reports_bad_issues_and_moves_the_rest(self) -> None:
        output = self.invoke(
            issue.cli, ["update", "ENG-1", "NOPE-1", "OPS-2", "--cycle", "3"], exit_code=1
        )
        self.assertIn("error: NOPE-1:", output)
        self.assertIn("error: OPS-2: cycle '3' not found", output)
        self.assertEqual(self.updates(), [("ENG-1", {"cycleId": "cyc-eng"})])

    def test_rejects_unknown_cycle_value_before_any_request(self) -> None:
        output = self.invoke(issue.cli, ["update", "ENG-1", "--cycle", "current"], exit_code=1)
        self.assertIn("unknown cycle value 'current'", output)
        self.assertEqual(self.linear.requests, 0)

    def test_list_shows_status_and_inclusive_dates_in_team_timezone(self) -> None:
        output = self.invoke(cycle.cli, ["list", "--team", "ENG"])
        self.assertEqual(
            output.splitlines(),
            [
                "41  [previous]  2026-11-23 to 2026-12-06",
                "42  [active]  2026-12-07 to 2026-12-20  Hardening",
                "43  [next]  2026-12-21 to 2027-01-03  Launch",
            ],
        )

    def test_view_header_shows_cycle_number_and_dates(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(tempfile, "tempdir", tmp),
        ):
            output = self.invoke(issue.cli, ["view", "ENG-1"])
        self.assertIn("cycle: 42 (2026-12-07 to 2026-12-20)", output.splitlines()[1])


if __name__ == "__main__":
    unittest.main()
