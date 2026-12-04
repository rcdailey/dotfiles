"""Issue documents: create from Markdown, edit-file round trip, and discovery in issue output."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from click.testing import CliRunner

from linear_cli import document, issue

DOC_ID = "9afb88a9-8054-4082-bf28-532fc7af3217"


class FakeLinear:
    """Stands in for the Linear API so tests observe the mutations the CLI sends.

    Like Linear, a content update leaves the document's `updatedAt` unchanged.
    """

    def __init__(self) -> None:
        self.title = "Spec"
        self.content = "## Goal\n\nOld body."
        self.trashed = False
        self.mutations: list[tuple[str, dict]] = []

    def execute(self, query: str, variables: dict | None = None) -> dict:
        variables = variables or {}
        if "documentCreate" in query:
            self.mutations.append(("create", variables["input"]))
            doc = {"id": DOC_ID, "title": variables["input"]["title"], "url": "https://x"}
            return {"documentCreate": {"success": True, "document": doc}}
        if "documentUpdate" in query:
            self.mutations.append(("update", variables["input"]))
            self.title = variables["input"]["title"]
            self.content = variables["input"]["content"]
            return {"documentUpdate": {"success": True, "document": {"id": DOC_ID}}}
        if "query Documents(" in query:
            return {"documents": {"nodes": [self._document()]}}
        if "query Document(" in query:
            return {"document": self._document()}
        if "withComments" in variables:
            return {"issue": self._issue()}
        # Batched lookups alias the issue as q0.
        return {"q0": {"id": "issue-uuid"}}

    def _document(self) -> dict:
        return {
            "id": DOC_ID,
            "title": self.title,
            "content": self.content,
            "updatedAt": "2026-11-29T19:30:46.436Z",
            "trashed": self.trashed,
            "issue": {"identifier": "ENG-1", "title": "Issue"},
        }

    def _issue(self) -> dict:
        return {
            "id": "issue-uuid",
            "identifier": "ENG-1",
            "title": "Issue",
            "updatedAt": "2026-11-29T19:00:00.000Z",
            "documents": {"nodes": [{"id": DOC_ID, "title": self.title}]},
            "children": {
                "nodes": [
                    {"identifier": "ENG-2", "title": "With doc", "documents": {"nodes": [{}]}},
                    {"identifier": "ENG-3", "title": "Without", "documents": {"nodes": []}},
                ]
            },
        }


class DocumentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tempdir = mock.patch.object(tempfile, "tempdir", self.tmp.name)
        tempdir.start()
        self.addCleanup(tempdir.stop)
        self.linear = FakeLinear()
        for target in (
            "linear_cli.document.execute",
            "linear_cli.issue.execute",
            "linear_cli._resolve.execute",
        ):
            patcher = mock.patch(target, self.linear.execute)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runner = CliRunner()

    def view(self) -> tuple[str, Path]:
        result = self.runner.invoke(document.cli, ["view", DOC_ID])
        self.assertEqual(result.exit_code, 0, result.output)
        last = result.output.rstrip("\n").splitlines()[-1]
        self.assertTrue(last.startswith("edit file: "), result.output)
        return result.output, Path(last.removeprefix("edit file: "))

    def update(self, path: Path):
        return self.runner.invoke(document.cli, ["update", DOC_ID, "--from-file", str(path)])

    def test_create_sends_heading_as_title_and_keeps_source_file(self) -> None:
        source = Path(self.tmp.name) / "spec.md"
        source.write_text("# Tech spec\n\n## Goal\n\nBody.\n")
        result = self.runner.invoke(
            document.cli, ["create", "--issue", "ENG-1", "--from-file", str(source)]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            self.linear.mutations,
            [
                (
                    "create",
                    {"issueId": "issue-uuid", "title": "Tech spec", "content": "## Goal\n\nBody."},
                )
            ],
        )
        self.assertTrue(source.exists())

    def test_create_rejects_file_without_title_heading(self) -> None:
        source = Path(self.tmp.name) / "spec.md"
        source.write_text("Body only.\n")
        result = self.runner.invoke(
            document.cli, ["create", "--issue", "ENG-1", "--from-file", str(source)]
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("'# <title>'", result.output)
        self.assertEqual(self.linear.mutations, [])

    def test_list_prints_id_for_document_view(self) -> None:
        result = self.runner.invoke(document.cli, ["list"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.output, f"{DOC_ID}  Spec  [ENG-1]\n")

    def test_view_prints_title_heading_and_content(self) -> None:
        output, _ = self.view()
        self.assertTrue(output.startswith("# Spec\n"), output)
        self.assertIn("issue:    ENG-1 Issue", output)
        self.assertIn("## Goal\n\nOld body.", output)

    def test_view_of_deleted_document_says_so_and_writes_no_edit_file(self) -> None:
        self.linear.trashed = True
        result = self.runner.invoke(document.cli, ["view", DOC_ID])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("deleted (in trash)", result.output)
        self.assertNotIn("edit file:", result.output)

    def test_update_from_file_sets_title_and_content_then_deletes_file(self) -> None:
        _, path = self.view()
        path.write_text(path.read_text().replace("# Spec", "# New spec").replace("Old", "New"))
        result = self.update(path)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            self.linear.mutations,
            [("update", {"title": "New spec", "content": "## Goal\n\nNew body."})],
        )
        self.assertFalse(path.exists())

    def test_rejects_file_when_content_changed_after_view(self) -> None:
        _, path = self.view()
        self.linear.content = "Edited in Linear."
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("changed after the edit file was written", result.output)
        self.assertEqual(self.linear.mutations, [])
        self.assertTrue(path.exists())

    def test_rejects_update_of_deleted_document(self) -> None:
        _, path = self.view()
        self.linear.trashed = True
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("deleted (in trash)", result.output)
        self.assertEqual(self.linear.mutations, [])
        self.assertTrue(path.exists())

    def test_rejects_issue_edit_file(self) -> None:
        result = self.runner.invoke(issue.cli, ["view", "ENG-1"])
        self.assertEqual(result.exit_code, 0, result.output)
        path = Path(result.output.rstrip("\n").splitlines()[-1].removeprefix("edit file: "))
        result = self.update(path)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("edit file is for ENG-1", result.output)
        self.assertEqual(self.linear.mutations, [])

    def test_issue_view_lists_documents_and_counts_them_on_sub_issues(self) -> None:
        result = self.runner.invoke(issue.cli, ["view", "ENG-1"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(f"documents (1):\n  {DOC_ID}  Spec\n", result.output)
        lines = result.output.splitlines()
        self.assertIn("docs: 1", next(line for line in lines if "ENG-2" in line))
        self.assertNotIn("docs:", next(line for line in lines if "ENG-3" in line))


if __name__ == "__main__":
    unittest.main()
