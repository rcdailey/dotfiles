"""Edit files: a Linear entity's title and Markdown body as one Markdown document.

`issue view` and `document view` write the file; `update --from-file` reads it back. Frontmatter
records which entity the file came from (issue identifier or document UUID) and the entity's
version at write time, so an update can refuse a file written for another entity or one that
predates a newer change in Linear. Each entity type defines its own version token: one that
changes whenever the title or body changes in Linear.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from linear_cli._errors import LinearError


@dataclass(frozen=True)
class EditFile:
    """Parsed edit-file contents."""

    identifier: str
    version: str
    title: str
    body: str


def edit_dir() -> Path:
    """Return the edit-file directory, preferring OpenCode's pre-approved temp directory."""
    tmp = Path(tempfile.gettempdir())
    opencode_tmp = tmp / "opencode"
    return (opencode_tmp if opencode_tmp.is_dir() else tmp) / "linear"


def write_edit_file(identifier: str, version: str, title: str, body: str) -> Path:
    """Write the entity's edit file, replacing any earlier one, and return its path."""
    path = edit_dir() / f"{identifier}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Editors format Markdown on save (OpenCode runs rumdl through md-format). Rumdl honors a
    # nearer config's exclude even for named files, so formatting cannot rewrite Linear content.
    (path.parent / ".rumdl.toml").write_text('[global]\nexclude = ["*"]\n', encoding="utf-8")
    text = f"---\nidentifier: {identifier}\nversion: {version}\n---\n# {title}\n"
    if body := body.strip("\n"):
        text += f"\n{body}\n"
    path.write_text(text, encoding="utf-8")
    return path


def read_edit_file(path: Path) -> EditFile:
    """Parse an edit file. Raises LinearError naming the file and the first problem found."""
    lines = _read_lines(path)
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise LinearError(f"{path}: missing frontmatter")
    end = lines.index("---", 1)
    meta = dict(line.split(": ", 1) for line in lines[1:end] if ": " in line)
    identifier, version = meta.get("identifier"), meta.get("version")
    if not identifier or not version:
        raise LinearError(f"{path}: frontmatter needs identifier and version")
    title, body = _split_title(path, lines[end + 1 :], "first line after frontmatter")
    return EditFile(identifier, version, title, body)


def read_markdown(path: Path) -> tuple[str, str]:
    """Split a plain Markdown file into its leading `# ` title and the body below it.

    Raises LinearError when the file cannot be read or the first non-blank line is not a
    `# <title>` heading.
    """
    return _split_title(path, _read_lines(path), "first line")


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError) as exc:
        raise LinearError(f"{path}: {exc}") from exc


def check_edit_file(edit: EditFile, identifier: str, version: str, view_command: str) -> None:
    """Fail unless the edit file belongs to this entity and no change landed since it was written.

    The check and the mutation are separate requests, so a change landing between them still
    gets overwritten; Linear's update mutations have no conditional-write input to close that gap.
    """
    if edit.identifier != identifier:
        raise LinearError(f"edit file is for {edit.identifier}, not {identifier}")
    if edit.version != version:
        raise LinearError(
            f"{edit.identifier} changed after the edit file was written; "
            f"run `{view_command}` again and reapply the edits"
        )


def _split_title(path: Path, lines: list[str], where: str) -> tuple[str, str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    if not lines or not lines[0].startswith("# ") or not lines[0][2:].strip():
        raise LinearError(f"{path}: {where} must be '# <title>'")
    return lines[0][2:].strip(), "\n".join(lines[1:]).strip("\n")
