"""Local clone exploration: rg, find, cat."""

from __future__ import annotations

import os
import posixpath
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

import click

from research._render import DEFAULT_MAX_CHARS, truncate_output
from research._source_ledger import record_visible_sources
from research.scout import cli
from research.scout._clone import (
    checkout_files,
    current_head,
    ensure_ref,
    ensure_repo,
    list_files,
    list_paths,
    read_file,
    resolve_path,
)
from research.scout._common import file_text, github_url, parse_repo

# Map common file extension aliases to ripgrep type names.
_TYPE_ALIASES: dict[str, str] = {
    "tsx": "ts",
    "jsx": "js",
    "rs": "rust",
    "kt": "kotlin",
    "cs": "csharp",
}

# Files a text search cannot match but that can make up most of a repository's size. Listed here
# because the `mimetypes` module also counts text files as media, such as .svg, and .ts as video.
_IMAGE_SUFFIXES = (
    ".apng .avif .bmp .cur .gif .heic .heif .icns .ico .jfif .jp2 .jpeg .jpg .jxl .png .psd .tga "
    ".tif .tiff .webp"
)
_AUDIO_SUFFIXES = (
    ".aac .ac3 .aif .aifc .aiff .amr .ape .au .caf .flac .m4a .m4b .mid .midi .mka .mp2 .mp3 .oga "
    ".ogg .opus .wav .wma .wv"
)
_VIDEO_SUFFIXES = (
    ".3g2 .3gp .asf .avi .f4v .flv .m2ts .m2v .m4v .mkv .mov .mp4 .mpeg .mpg .ogv .vob .webm .wmv"
)
_MEDIA_SUFFIXES = frozenset(f"{_IMAGE_SUFFIXES} {_AUDIO_SUFFIXES} {_VIDEO_SUFFIXES}".split())


def _open_commit(owner: str, name: str, ref: str | None) -> tuple[Path, str]:
    """Return the local clone and the SHA to read: ``ref``, or the latest commit without one."""
    repo_dir = ensure_repo(owner, name)
    return repo_dir, ensure_ref(owner, name, ref) if ref else current_head(repo_dir)


def _partition_paths(
    repo_dir: Path, sha: str, paths: tuple[str, ...]
) -> tuple[list[str], list[str]]:
    """Return resolved and missing repo-relative search paths."""
    valid: list[str] = []
    missing: list[str] = []
    for path in paths:
        resolved = resolve_path(repo_dir, sha, path)
        if resolved is None:
            missing.append(path)
        else:
            valid.append(resolved)
    return valid, missing


def _report_missing_paths(valid: list[str], missing: list[str]) -> None:
    """Warn about omitted paths or fail when none of the requested paths exist."""
    if not missing:
        return
    message = ", ".join(missing)
    if valid:
        click.echo(f"warning: omitted missing paths: {message}", err=True)
        return
    click.echo(f"error: search paths not found: {message}", err=True)
    sys.exit(1)


def _split_alternatives(pattern: str, start: int) -> tuple[list[str], str] | None:
    """Split the brace group opening at ``start`` at its own commas, not those of nested groups.

    Returns the alternatives and the text after the group, or None if the group never closes.
    """
    alternatives = [""]
    depth = 0
    for index in range(start + 1, len(pattern)):
        character = pattern[index]
        if character == "}" and depth == 0:
            return alternatives, pattern[index + 1 :]
        if character == "," and depth == 0:
            alternatives.append("")
            continue
        depth += {"{": 1, "}": -1}.get(character, 0)
        alternatives[-1] += character
    return None


def _expand_braces(pattern: str) -> set[str]:
    """Return the globs that ``{a,b}`` alternatives stand for; pathlib has no syntax for them.

    Braces without alternatives stay as they are, since file names can contain them.
    """
    for start, character in enumerate(pattern):
        if character != "{" or not (group := _split_alternatives(pattern, start)):
            continue
        alternatives, after = group
        if len(alternatives) > 1:
            return {
                expanded
                for alternative in alternatives
                for expanded in _expand_braces(f"{pattern[:start]}{alternative}{after}")
            }
    return {pattern}


def _is_under(path: str, directory: str) -> bool:
    return directory in (".", path) or path.startswith(f"{directory}/")


def _apply_filters(files: list[str], filters: list[str], search_paths: list[str]) -> list[str]:
    """Return the files that ripgrep would search with ``filters``.

    Runs ripgrep over empty files with the same names, so its own glob and type rules decide which
    files to download.
    """
    with tempfile.TemporaryDirectory() as names:
        for directory in {posixpath.dirname(file) for file in files}:
            Path(names, directory).mkdir(parents=True, exist_ok=True)
        for file in files:
            Path(names, file).touch()
        result = subprocess.run(
            ["rg", "--files", "--null", "--hidden", "--no-ignore", *filters, "--", *search_paths],
            capture_output=True,
            cwd=names,
            check=False,
        )
    if result.returncode > 1:
        click.echo(f"error: search failed: {os.fsdecode(result.stderr).strip()}", err=True)
        sys.exit(1)
    return [posixpath.normpath(os.fsdecode(file)) for file in result.stdout.split(b"\0") if file]


def _files_to_search(
    repo_dir: Path, sha: str, search_paths: list[str], filters: list[str]
) -> list[str]:
    """Return the files a search covers, leaving out media files unless a path names one."""
    files = [
        file
        for file in list_files(repo_dir, sha)
        if any(_is_under(file, path) for path in search_paths)
        and (file in search_paths or PurePosixPath(file).suffix.lower() not in _MEDIA_SUFFIXES)
    ]
    if not filters:
        return files
    present = [path for path in search_paths if any(_is_under(file, path) for file in files)]
    # Runs even without files, so that ripgrep still rejects an invalid filter.
    return _apply_filters(files, filters, present or ["."])


@cli.command(name="rg")
@click.argument("repo")
@click.argument("pattern")
@click.option("--path", "paths", multiple=True, help="search path (repeatable; default: repo root)")
@click.option("--glob", "-g", "globs", multiple=True, help="file glob filter (repeatable)")
@click.option("--type", "filetypes", multiple=True, help="ripgrep type filter (repeatable)")
@click.option("--context", "-C", type=int, default=0, help="lines of context around matches")
@click.option("--after-context", "-A", type=int, default=0, help="lines of context after matches")
@click.option("--before-context", "-B", type=int, default=0, help="lines of context before matches")
@click.option("--max-count", "-m", type=click.IntRange(min=1), help="max matches per file")
@click.option("--ignore-case", "-i", is_flag=True, help="case-insensitive search")
@click.option("--fixed-strings", "-F", is_flag=True, help="treat pattern as literal string")
@click.option("--word-regexp", "-w", is_flag=True, help="match whole words only")
@click.option("--files-with-matches", "-l", is_flag=True, help="list matching files only")
@click.option("--count", "-c", is_flag=True, help="count matching lines per file")
@click.option("--line-number", "-n", is_flag=True, hidden=True, help="always on; accepted")
@click.option("--ref", help="branch, tag, or SHA")
@click.option("--max-chars", type=click.IntRange(min=0), default=DEFAULT_MAX_CHARS)
def rg_cmd(
    repo: str,
    pattern: str,
    paths: tuple[str, ...],
    globs: tuple[str, ...],
    filetypes: tuple[str, ...],
    context: int,
    after_context: int,
    before_context: int,
    max_count: int | None,
    ignore_case: bool,
    fixed_strings: bool,
    word_regexp: bool,
    files_with_matches: bool,
    count: bool,
    line_number: bool,
    ref: str | None,
    max_chars: int,
) -> None:
    """Search a repo with ripgrep, downloading only the files the paths and filters select."""
    owner, name = parse_repo(repo)
    repo_dir, sha = _open_commit(owner, name, ref)
    valid_paths, missing_paths = _partition_paths(repo_dir, sha, paths)
    _report_missing_paths(valid_paths, missing_paths)
    filters = [
        *(f"--type={_TYPE_ALIASES.get(ft, ft)}" for ft in filetypes),
        *(f"--glob={g}" for g in globs),
    ]
    files = _files_to_search(repo_dir, sha, valid_paths or ["."], filters)
    if not files:
        click.echo("no matches")
        return
    # Ripgrep fails on a path that was not written because it holds no selected file.
    search_paths = [
        path for path in valid_paths or ["."] if any(_is_under(file, path) for file in files)
    ]
    args = [
        "rg",
        "--line-number",
        "--no-heading",
        "--with-filename",
        "--color=never",
        "--max-columns=200",
        "--max-columns-preview",
        "--no-follow",
        # Accept lookaround and backreferences, which only the PCRE2 engine supports.
        "--engine=auto",
        # Search every committed file. Ignore files must not apply: which of them are present
        # depends on the paths earlier calls downloaded.
        "--hidden",
        "--no-ignore",
        *(["--ignore-case"] if ignore_case else []),
        *(["--fixed-strings"] if fixed_strings else []),
        *filters,
        *(["-C", str(context)] if context > 0 else []),
        *(["-A", str(after_context)] if after_context > 0 else []),
        *(["-B", str(before_context)] if before_context > 0 else []),
        *(["--max-count", str(max_count)] if max_count else []),
        *(["-w"] if word_regexp else []),
        *(["-l"] if files_with_matches else []),
        *(["-c"] if count else []),
        "--regexp",
        pattern,
        "--",
        *search_paths,
    ]
    checkout = checkout_files(repo_dir, sha, files)
    result = subprocess.run(args, capture_output=True, text=True, cwd=checkout, check=False)

    if result.returncode == 0:
        source = github_url(owner, name, "tree", sha)
        output = f"source: {source}\n\n{result.stdout}"
        rendered = truncate_output(
            output,
            max_chars,
            "narrow the pattern, --path, or file globs",
        )
        record_visible_sources(rendered, [source])
        click.echo(rendered, nl=False)
    elif result.returncode == 1:
        click.echo("no matches")
    else:
        click.echo(f"error: search failed: {result.stderr.strip()}", err=True)
        sys.exit(1)


@cli.command(name="find")
@click.argument("repo")
@click.argument("pattern")
@click.option("--limit", "-L", type=int, default=100, help="max results (0 = no limit)")
@click.option("--ref", help="branch, tag, or SHA")
@click.option("--max-chars", type=click.IntRange(min=0), default=DEFAULT_MAX_CHARS)
def find_cmd(
    repo: str,
    pattern: str,
    limit: int,
    ref: str | None,
    max_chars: int,
) -> None:
    """Find files and directories by glob pattern, at any depth, without downloading contents."""
    owner, name = parse_repo(repo)
    repo_dir, sha = _open_commit(owner, name, ref)
    anywhere = [PurePosixPath("**") / glob for glob in _expand_braces(pattern)]
    matches = sorted(
        path
        for path in list_paths(repo_dir, sha)
        if any(PurePosixPath(path).full_match(glob) for glob in anywhere)
    )

    if not matches:
        click.echo("no matches")
        return
    total = len(matches)
    if limit > 0:
        matches = matches[:limit]
    source = github_url(owner, name, "tree", sha)
    output = f"source: {source}\n\n"
    output += "\n".join(matches)
    if limit > 0 and total > limit:
        output += f"\n\n... {total - limit} more matches (increase --limit)"
    rendered = truncate_output(
        output,
        max_chars,
        "narrow the filename pattern or reduce --limit",
    )
    record_visible_sources(rendered, [source])
    click.echo(rendered)


@cli.command(name="cat")
@click.argument("repo")
@click.argument("path")
@click.option("--limit", "-L", type=int, default=240, help="max lines (0 = no limit)")
@click.option("--offset", type=int, default=0, help="skip first N lines")
@click.option("--ref", help="branch, tag, or SHA")
@click.option("--max-chars", type=click.IntRange(min=0), default=DEFAULT_MAX_CHARS)
def cat_cmd(
    repo: str,
    path: str,
    limit: int,
    offset: int,
    ref: str | None,
    max_chars: int,
) -> None:
    """Read one file, downloading only that file."""
    owner, name = parse_repo(repo)
    repo_dir, sha = _open_commit(owner, name, ref)
    content = file_text(read_file(repo_dir, sha, path), path)

    all_lines = content.split("\n")
    total = len(all_lines)
    lines = all_lines
    if offset:
        lines = lines[offset:]
    if limit > 0:
        lines = lines[:limit]
    source = github_url(owner, name, "blob", sha, path)
    output = f"source: {source}\n\n" + "\n".join(lines)
    shown_through = offset + len(lines)
    if shown_through < total:
        output += (
            f"\n\n... {total - shown_through} more lines; continue with --offset {shown_through}"
        )
    rendered = truncate_output(
        output,
        max_chars,
        "reduce --limit, then continue with --offset",
    )
    record_visible_sources(rendered, [source])
    click.echo(rendered)
