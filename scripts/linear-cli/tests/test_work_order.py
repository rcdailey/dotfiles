"""Issues can be put in an explicit work order, and views list them in that order.

`issue order` writes Linear's manual position (sortOrder), or the sub-issue position with
--sub-issues, moving only issues out of sequence. Tests run commands through Click against a fake
Linear API that applies position updates, then read the positions back.
"""

from __future__ import annotations

import re
import unittest
from unittest import mock

from click.testing import CliRunner

from linear_cli import issue, milestone

_ALIAS_RE = re.compile(r"(q\d+): issue\(")


class FakeLinear:
    """Holds issues by identifier, answers lookups, and applies issueUpdate inputs."""

    def __init__(self, issues: dict[str, dict], stale: dict[str, dict] | None = None) -> None:
        self.issues = {
            key: {"id": f"uuid-{key}", "identifier": key, **fields}
            for key, fields in issues.items()
        }
        # Fields the first lookup reports instead of the current ones, as a read that does not
        # yet see an earlier write would.
        self.stale = stale or {}
        self.mutations = 0

    def _by_id(self, ref: str) -> dict:
        return next(n for n in self.issues.values() if ref in (n["id"], n["identifier"]))

    def execute(self, query: str, variables: dict | None = None) -> dict:
        variables = variables or {}
        if query.lstrip().startswith("mutation"):
            self.mutations += 1
            data = {}
            for key, ref in variables.items():
                if match := re.fullmatch(r"i(\d+)", key):
                    self._by_id(ref).update(variables[f"v{match[1]}"])
                    data[f"u{match[1]}"] = {"success": True}
            return data
        if "issue(id: $id)" in query:
            return {"issue": self._by_id(variables["id"])}
        stale, self.stale = self.stale, {}
        data = {}
        for alias in _ALIAS_RE.findall(query):
            node = self._by_id(variables[f"{alias}_id"])
            data[alias] = {**node, **stale.get(node["identifier"], {})}
        return data

    def sequence(self, field: str = "sortOrder") -> list[str]:
        return [n["identifier"] for n in sorted(self.issues.values(), key=lambda n: n[field])]


class OrderTest(unittest.TestCase):
    def run_cli(self, fake: FakeLinear, *args: str):
        with (
            mock.patch("linear_cli._resolve.execute", fake.execute),
            mock.patch("linear_cli.issue.execute", fake.execute),
        ):
            return CliRunner().invoke(issue.cli, ["order", *args])

    def test_moves_only_issues_out_of_sequence(self) -> None:
        fake = FakeLinear(
            {
                "ENG-1": {"sortOrder": -3000.0},
                "ENG-2": {"sortOrder": -2000.0},
                "ENG-3": {"sortOrder": -1000.0},
                "ENG-9": {"sortOrder": -2500.0},  # unnamed issue between ENG-1 and ENG-2
            }
        )
        result = self.run_cli(fake, "ENG-3", "ENG-1", "ENG-2")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("moved: ENG-3", result.output)
        self.assertEqual(fake.issues["ENG-1"]["sortOrder"], -3000.0)
        self.assertEqual(fake.issues["ENG-2"]["sortOrder"], -2000.0)
        # ENG-3 lands right before ENG-1, without passing the unnamed ENG-9.
        self.assertEqual(fake.sequence(), ["ENG-3", "ENG-1", "ENG-9", "ENG-2"])

    def test_this_before_that_moves_the_first_issue(self) -> None:
        fake = FakeLinear(
            {
                "ENG-1": {"sortOrder": 10.0},
                "ENG-2": {"sortOrder": 5.0},
                "ENG-9": {"sortOrder": 7.0},
            }
        )
        result = self.run_cli(fake, "ENG-1", "ENG-2")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(fake.issues["ENG-2"]["sortOrder"], 5.0)
        self.assertEqual(fake.sequence(), ["ENG-1", "ENG-2", "ENG-9"])

    def test_moved_issues_fit_between_close_neighbors(self) -> None:
        fake = FakeLinear(
            {
                "ENG-1": {"sortOrder": 1.0},
                "ENG-2": {"sortOrder": 9.0},
                "ENG-3": {"sortOrder": 8.0},
                "ENG-4": {"sortOrder": 1.5},
            }
        )
        result = self.run_cli(fake, "ENG-1", "ENG-2", "ENG-3", "ENG-4")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(fake.sequence(), ["ENG-1", "ENG-2", "ENG-3", "ENG-4"])

    def test_reports_order_only_after_linear_shows_it(self) -> None:
        # ENG-2 was just moved to -100, but the first read still reports its old position.
        fake = FakeLinear(
            {"ENG-1": {"sortOrder": 10.0}, "ENG-2": {"sortOrder": -100.0}},
            stale={"ENG-2": {"sortOrder": 5.0}},
        )
        result = self.run_cli(fake, "ENG-1", "ENG-2")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("ordered: ENG-1 ENG-2", result.output)
        self.assertEqual(fake.sequence(), ["ENG-1", "ENG-2"])

    def test_issues_already_in_order_are_not_updated(self) -> None:
        fake = FakeLinear({"ENG-1": {"sortOrder": 1.0}, "ENG-2": {"sortOrder": 2.0}})
        result = self.run_cli(fake, "ENG-1", "ENG-2")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("already in order", result.output)
        self.assertEqual(fake.mutations, 0)

    def test_rejects_a_single_or_repeated_issue(self) -> None:
        fake = FakeLinear({"ENG-1": {"sortOrder": 1.0}})
        self.assertNotEqual(self.run_cli(fake, "ENG-1").exit_code, 0)
        repeated = self.run_cli(fake, "ENG-1", "uuid-ENG-1")
        self.assertNotEqual(repeated.exit_code, 0)
        self.assertEqual(fake.mutations, 0)

    def test_sub_issues_order_only_the_sub_issue_position(self) -> None:
        parent = {"identifier": "ENG-100"}
        fake = FakeLinear(
            {
                "ENG-1": {"sortOrder": 1.0, "subIssueSortOrder": 2.0, "parent": parent},
                "ENG-2": {"sortOrder": 2.0, "subIssueSortOrder": 1.0, "parent": parent},
            }
        )
        result = self.run_cli(fake, "--sub-issues", "ENG-1", "ENG-2")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(fake.sequence("subIssueSortOrder"), ["ENG-1", "ENG-2"])
        self.assertEqual(fake.issues["ENG-1"]["sortOrder"], 1.0)
        self.assertEqual(fake.issues["ENG-2"]["sortOrder"], 2.0)

    def test_sub_issues_without_a_position_are_placed(self) -> None:
        parent = {"identifier": "ENG-100"}
        fake = FakeLinear(
            {
                "ENG-1": {"subIssueSortOrder": None, "parent": parent},
                "ENG-2": {"subIssueSortOrder": 4.0, "parent": parent},
            }
        )
        result = self.run_cli(fake, "--sub-issues", "ENG-1", "ENG-2")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(fake.sequence("subIssueSortOrder"), ["ENG-1", "ENG-2"])

    def test_sub_issues_need_one_shared_parent(self) -> None:
        fake = FakeLinear(
            {
                "ENG-1": {"subIssueSortOrder": 2.0, "parent": {"identifier": "ENG-100"}},
                "ENG-2": {"subIssueSortOrder": 1.0, "parent": None},
            }
        )
        result = self.run_cli(fake, "--sub-issues", "ENG-1", "ENG-2")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("one shared parent", result.output)
        self.assertEqual(fake.mutations, 0)


def _summary(key: str, state_type: str, **fields) -> dict:
    return {
        "identifier": key,
        "title": key,
        "state": {"name": state_type, "type": state_type},
        **fields,
    }


class WorkOrderViewTest(unittest.TestCase):
    def lines_with_issues(self, output: str) -> list[str]:
        return re.findall(r"^\s*(ENG-\d+)", output, re.MULTILINE)

    def test_issue_view_lists_sub_issues_in_work_order(self) -> None:
        node = {
            "id": "uuid-ENG-100",
            "identifier": "ENG-100",
            "title": "Parent",
            "updatedAt": "2026-11-29T19:00:00.000Z",
            "children": {
                "nodes": [
                    _summary("ENG-1", "unstarted", subIssueSortOrder=3.0),
                    _summary("ENG-2", "unstarted", subIssueSortOrder=1.0),
                    _summary("ENG-3", "unstarted", subIssueSortOrder=2.0),
                ]
            },
        }
        with (
            mock.patch("linear_cli.issue.execute", lambda q, v=None: {"issue": node}),
            mock.patch("linear_cli.issue.write_edit_file", side_effect=OSError("skip")),
        ):
            result = CliRunner().invoke(issue.cli, ["view", "ENG-100"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.lines_with_issues(result.output)[1:], ["ENG-2", "ENG-3", "ENG-1"])

    def test_milestone_view_lists_open_issues_in_work_order_then_closed(self) -> None:
        issues = [
            _summary("ENG-1", "started", sortOrder=3.0),
            _summary("ENG-2", "completed", sortOrder=0.0),
            _summary("ENG-3", "backlog", sortOrder=1.0),
            _summary("ENG-4", "unstarted", sortOrder=2.0),
        ]
        node = {"id": "ms-1", "name": "MVP", "issues": {"nodes": issues}}
        data = {"q0": {"nodes": [{"id": "project-1"}]}, "q1": {"nodes": [node]}}
        with mock.patch("linear_cli._resolve.execute", lambda q, v=None: data):
            result = CliRunner().invoke(milestone.cli, ["view", "MVP", "--project", "LTI"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            self.lines_with_issues(result.output), ["ENG-3", "ENG-4", "ENG-1", "ENG-2"]
        )


if __name__ == "__main__":
    unittest.main()
