"""Edit-file round trip: `issue view` writes it, `issue update --from-file` applies it."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from click.testing import CliRunner
from fake_linear import FakeLinear

from linear_cli.issue import cli

UPDATED_AT = "2026-10-29T14:00:00.000Z"


class Linear(FakeLinear):
    """Holds one issue; tests change its fields to model edits made in Linear."""

    def __init__(self) -> None:
        super().__init__()
        self.updated_at = UPDATED_AT
        self.description = "## Goal\n\nOld body."

    @property
    def inputs(self) -> list[dict]:
        """The input of each issue update sent, in order."""
        return [args["input"] for field, args in self.mutations if field == "issueUpdate"]

    def field_issueUpdate(self, id: str, input: dict) -> dict:
        return {"success": True, "issue": {"identifier": "ENG-1", "title": input.get("title")}}

    def field_issue(self, id: str) -> dict:
        return {
            "id": "uuid-1",
            "identifier": "ENG-1",
            "title": "Old title",
            "description": self.description,
            "updatedAt": self.updated_at,
            "children": {"nodes": []},
        }


class EditFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tempdir = mock.patch.object(tempfile, "tempdir", self.tmp.name)
        tempdir.start()
        self.addCleanup(tempdir.stop)
        self.linear = Linear()
        self.linear.install(self)
        self.runner = CliRunner()

    def view(self) -> tuple[str, Path]:
        result = self.runner.invoke(cli, ["view", "ENG-1"])
        self.assertEqual(result.exit_code, 0, result.output)
        last = result.output.rstrip("\n").splitlines()[-1]
        self.assertTrue(last.startswith("edit file: "), result.output)
        return result.output, Path(last.removeprefix("edit file: "))

    def edit(self, path: Path) -> None:
        path.write_text(path.read_text().replace("Old body.", "Local body."))

    def update(self, path: Path, *extra: str):
        return self.runner.invoke(cli, ["update", "ENG-1", "--from-file", str(path), *extra])

    def test_view_prints_title_heading_and_writes_edit_file(self) -> None:
        output, path = self.view()
        self.assertTrue(output.startswith("# Old title\n"))
        text = path.read_text()
        self.assertTrue(text.startswith("---\nidentifier: ENG-1\n"), text)
        self.assertTrue(text.endswith("---\n# Old title\n\n## Goal\n\nOld body.\n"), text)

    def test_update_from_file_sets_title_and_description_then_deletes_file(self) -> None:
        _, path = self.view()
        path.write_text(path.read_text().replace("Old title", "New title").replace("Old", "New"))
        result = self.update(path)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            self.linear.inputs, [{"title": "New title", "description": "## Goal\n\nNew body."}]
        )
        self.assertFalse(path.exists())

    def test_update_from_file_accepts_blank_lines_before_title(self) -> None:
        _, path = self.view()
        path.write_text(path.read_text().replace("---\n# Old title", "---\n\n# New title"))
        result = self.update(path)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.linear.inputs[0]["title"], "New title")

    def test_view_excludes_edit_files_from_markdown_formatting(self) -> None:
        _, path = self.view()
        self.assertIn('exclude = ["*"]', (path.parent / ".rumdl.toml").read_text())

    def test_rejects_file_without_title_heading(self) -> None:
        _, path = self.view()
        path.write_text(path.read_text().replace("# Old title\n", ""))
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("'# <title>'", result.output)
        self.assertEqual(self.linear.mutations, [])
        self.assertTrue(path.exists())

    def test_rejects_file_without_frontmatter(self) -> None:
        _, path = self.view()
        path.write_text("# Old title\n\nBody.\n")
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("frontmatter", result.output)
        self.assertEqual(self.linear.mutations, [])

    def test_rejects_file_when_description_changed_after_view(self) -> None:
        _, path = self.view()
        self.linear.description = "Edited in Linear."
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("changed after the edit file was written", result.output)
        self.assertEqual(self.linear.mutations, [])
        self.assertTrue(path.exists())

    def test_update_succeeds_when_only_other_fields_changed_after_view(self) -> None:
        # Adding a relation, label, or comment bumps updatedAt without touching title or body.
        _, path = self.view()
        self.edit(path)
        self.linear.updated_at = "2026-10-29T15:00:00.000Z"
        result = self.update(path)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.linear.inputs[0]["description"], "## Goal\n\nLocal body.")

    def test_view_overwrites_file_without_local_edits(self) -> None:
        _, path = self.view()
        self.linear.description = "Edited in Linear."
        output, again = self.view()
        self.assertEqual(again, path)
        self.assertIn("Edited in Linear.", path.read_text())
        self.assertNotIn("warning", output)
        self.assertEqual(sorted(p.name for p in path.parent.glob("*.md")), ["ENG-1.md"])

    def test_view_keeps_local_edits_while_issue_body_unchanged(self) -> None:
        _, path = self.view()
        self.edit(path)
        self.linear.updated_at = "2026-10-29T15:00:00.000Z"
        output, again = self.view()
        self.assertEqual(again, path)
        self.assertIn("Local body.", path.read_text())
        self.assertIn("unsaved edits", output)
        result = self.update(path)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.linear.inputs[0]["description"], "## Goal\n\nLocal body.")

    def test_view_moves_local_edits_aside_when_issue_body_changed(self) -> None:
        _, path = self.view()
        self.edit(path)
        self.linear.description = "Edited in Linear."
        output, again = self.view()
        self.assertEqual(again, path)
        self.assertIn("Edited in Linear.", path.read_text())
        moved = path.with_name("ENG-1.local.md")
        self.assertIn(str(moved), output)
        self.assertIn("Local body.", moved.read_text())
        self.assertEqual(self.update(path).exit_code, 0)

    def test_repeated_conflicts_keep_every_set_of_local_edits(self) -> None:
        _, path = self.view()
        self.edit(path)
        self.linear.description = "First Linear edit."
        self.view()
        path.write_text(path.read_text().replace("First Linear edit.", "Second local body."))
        self.linear.description = "Second Linear edit."
        output, _ = self.view()
        second = path.with_name("ENG-1.local-2.md")
        self.assertIn(str(second), output)
        self.assertIn("Local body.", path.with_name("ENG-1.local.md").read_text())
        self.assertIn("Second local body.", second.read_text())

    def test_view_moves_aside_file_it_cannot_parse(self) -> None:
        _, path = self.view()
        path.write_text("Notes without frontmatter.\n")
        self.view()
        self.assertIn("Notes without", path.with_name("ENG-1.local.md").read_text())
        self.assertIn("Old body.", path.read_text())

    def test_rejects_file_for_another_issue(self) -> None:
        _, path = self.view()
        path.write_text(path.read_text().replace("identifier: ENG-1", "identifier: ENG-2"))
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("edit file is for ENG-2", result.output)
        self.assertEqual(self.linear.mutations, [])

    def test_rejects_from_file_with_title_flag(self) -> None:
        _, path = self.view()
        result = self.update(path, "--title", "Other")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(self.linear.mutations, [])

    def test_update_without_from_file_ignores_edit_file(self) -> None:
        _, path = self.view()
        path.write_text(path.read_text().replace("Old title", "New title"))
        result = self.runner.invoke(cli, ["update", "ENG-1", "--priority", "2"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.linear.inputs, [{"priority": 2}])
        self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()
