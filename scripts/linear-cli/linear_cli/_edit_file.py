"""Edit files: a Linear entity's title and Markdown body as one Markdown document.

`issue view` and `document view` write the file; `update --from-file` reads it back. Frontmatter
records which entity the file came from (issue identifier or document UUID) and a version: a hash
of the title and body the file was written from. An update refuses a file written for another
entity or one whose title or body changed in Linear since. The hash, not `updatedAt`, is the
version because an issue's `updatedAt` also moves on relation, label, and other metadata changes,
and a document's stays put when its content changes.

The version also tells whether the file holds unsaved edits: its own title and body no longer
hash to it. A later view never overwrites such a file.
"""

from __future__ import annotations

import hashlib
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


def write_edit_file(identifier: str, title: str, body: str) -> tuple[Path, str | None]:
    """Write the entity's edit file; return its path and a warning for the caller to print.

    An existing file without unsaved edits is replaced. One with unsaved edits stays in place
    while Linear's title and body still match the version it was written from, since its edits
    still apply; otherwise it moves to the first free `<identifier>.local[-N].md` beside the fresh
    file, so no edits are lost.
    """
    path = edit_dir() / f"{identifier}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Editors format Markdown on save (OpenCode runs rumdl through md-format). Rumdl honors a
    # nearer config's exclude even for named files, so formatting cannot rewrite Linear content.
    (path.parent / ".rumdl.toml").write_text('[global]\nexclude = ["*"]\n', encoding="utf-8")
    version = _version(title, body)
    warning = None
    if path.exists():
        pending_version = _pending_edits_version(path)
        if pending_version == version:
            return path, (
                f"{path} has unsaved edits, kept because {identifier}'s title and body have not "
                "changed since it was written; its content differs from the output above"
            )
        if pending_version is not None:
            moved = _free_local_path(path)
            path.rename(moved)
            warning = (
                f"{identifier}'s title or body changed since {path} was written; its unsaved "
                f"edits moved to {moved}; reapply them to the new edit file"
            )
    text = f"---\nidentifier: {identifier}\nversion: {version}\n---\n# {title}\n"
    if body := body.strip("\n"):
        text += f"\n{body}\n"
    path.write_text(text, encoding="utf-8")
    return path, warning


def _version(title: str, body: str) -> str:
    """Hash title and body as the edit file stores them, so a file's own text reproduces it."""
    text = f"{title.strip()}\n{body.strip(chr(10))}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _pending_edits_version(path: Path) -> str | None:
    """Return the version an edited file was written from, `""` when unparseable, else None.

    A file that no longer parses was edited by hand, so it counts as edited from an unknown
    version.
    """
    try:
        edit = read_edit_file(path)
    except LinearError:
        return ""
    return None if _version(edit.title, edit.body) == edit.version else edit.version


def _free_local_path(path: Path) -> Path:
    candidate = path.with_name(f"{path.stem}.local.md")
    number = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}.local-{number}.md")
        number += 1
    return candidate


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


def check_edit_file(
    edit: EditFile, identifier: str, title: str, body: str, view_command: str
) -> None:
    """Fail unless the file is for this entity and its version matches Linear's title and body.

    The check and the mutation are separate requests, so a change landing between them still
    gets overwritten; Linear's update mutations have no conditional-write input to close that gap.
    """
    if edit.identifier != identifier:
        raise LinearError(f"edit file is for {edit.identifier}, not {identifier}")
    if edit.version != _version(title, body):
        raise LinearError(
            f"{edit.identifier}'s title or body changed after the edit file was written; "
            f"run `{view_command}` to get a fresh edit file (your edits move to a separate "
            "file), then reapply them"
        )


def _split_title(path: Path, lines: list[str], where: str) -> tuple[str, str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    if not lines or not lines[0].startswith("# ") or not lines[0][2:].strip():
        raise LinearError(f"{path}: {where} must be '# <title>'")
    return lines[0][2:].strip(), "\n".join(lines[1:]).strip("\n")
