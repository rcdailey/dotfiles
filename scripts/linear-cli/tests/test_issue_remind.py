"""`issue remind` sets a reminder at an absolute time; wall-clock times use the local time zone."""

from __future__ import annotations

import os
import time
import unittest
from datetime import UTC, datetime
from unittest import mock

from click.testing import CliRunner
from fake_linear import FakeError, FakeLinear

from linear_cli.issue import cli


class Linear(FakeLinear):
    def field_issueReminder(self, id: str, reminderAt: str) -> dict:
        return {"success": True}


class PastReminderLinear(FakeLinear):
    def field_issueReminder(self, id: str, reminderAt: str) -> dict:
        raise FakeError("Reminder time must be in the future")


class IssueRemindTest(unittest.TestCase):
    def setUp(self) -> None:
        self.linear = Linear()
        self.linear.install(self)
        self.runner = CliRunner()
        patcher = mock.patch.dict(os.environ, {"TZ": "America/New_York"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(time.tzset)
        time.tzset()

    def remind_at(self) -> datetime:
        [(field, args)] = self.linear.mutations
        self.assertEqual((field, args["id"]), ("issueReminder", "ENG-1"))
        return datetime.fromisoformat(args["reminderAt"])

    def test_wall_clock_time_uses_local_time_zone(self) -> None:
        result = self.runner.invoke(cli, ["remind", "ENG-1", "--at", "2027-01-04T09:00"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.remind_at(), datetime(2027, 1, 4, 14, tzinfo=UTC))
        self.assertIn("2027-01-04T09:00:00-05:00", result.output)

    def test_time_with_offset_keeps_that_instant(self) -> None:
        result = self.runner.invoke(cli, ["remind", "ENG-1", "--at", "2027-01-04T09:00+01:00"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.remind_at(), datetime(2027, 1, 4, 8, tzinfo=UTC))

    def test_utc_designator_is_accepted(self) -> None:
        result = self.runner.invoke(cli, ["remind", "ENG-1", "--at", "2027-01-04T09:00Z"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.remind_at(), datetime(2027, 1, 4, 9, tzinfo=UTC))

    def test_date_without_time_is_rejected_without_mutation(self) -> None:
        result = self.runner.invoke(cli, ["remind", "ENG-1", "--at", "2027-01-04"])
        self.assertEqual(result.exit_code, 2)
        self.assertIn("time of day", result.output)
        self.assertEqual(self.linear.mutations, [])

    def test_unparseable_time_is_rejected_without_mutation(self) -> None:
        result = self.runner.invoke(cli, ["remind", "ENG-1", "--at", "tomorrow 9am"])
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(self.linear.mutations, [])

    def test_linear_rejection_is_reported(self) -> None:
        linear = PastReminderLinear()
        linear.install(self)
        result = self.runner.invoke(cli, ["remind", "ENG-1", "--at", "2020-01-04T09:00"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("error: Reminder time must be in the future", result.output)


if __name__ == "__main__":
    unittest.main()
