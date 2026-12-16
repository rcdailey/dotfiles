"""Web search and fetch subcommand."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
from collections.abc import Iterable
from urllib.parse import urlparse

import click

from research import _mslearn as mslearn
from research._budget import budget_cache_hit, budget_refund, budget_reserve
from research._cache import (
    cache_url,
    get_cache,
    read_cached_content,
    read_cached_search,
    write_cached_content,
    write_cached_search,
)
from research._fetch import FetchError, fetch_markdown
from research._goals import record_seen
from research._mslearn import MsLearnError
from research._parallel import CHARS_PER_RESULT, ParallelError
from research._render import (
    DEFAULT_MAX_CHARS,
    apply_find,
    is_github_url,
    is_pdf_url,
    raw_github_to_blob,
    strip_github_host,
    truncate_output,
)
from research._search_results import format_search_results
from research._source_ledger import is_visible, record_source, record_visible_sources

DEFAULT_MAX_RESULTS = 10
_PAGE_MISSING_ADVICE = (
    "the URL does not exist. Do not guess another URL; discover it with a search restricted to "
    "the site's domain."
)
# Site search pages (lore.kernel.org, for one) answer a query with no matches with HTTP 404.
_QUERY_MISSING_ADVICE = (
    "the server found nothing for this query; the page itself may exist. Record no matches for "
    "these terms, or change the query."
)


def _missing_advice(url: str) -> str:
    return _QUERY_MISSING_ADVICE if urlparse(url).query else _PAGE_MISSING_ADVICE


def _is_mslearn_search(domains: tuple[str, ...], time_range: str | None) -> bool:
    """Route searches restricted to Microsoft Learn to its own index, which costs no API credit
    (it still uses a research budget call), ranks API reference pages web search misses, and
    returns no per-locale duplicates. It has no date filter, so dated searches stay on web
    search."""
    only_mslearn = [d.lower().removeprefix("www.") for d in domains] == [mslearn.DOMAIN]
    return only_mslearn and time_range is None


def _emit_retrieved_output(
    content: str,
    urls: Iterable[str],
    find: str | None,
    context: int,
    max_chars: int,
    offset: int,
    hint: str | None = None,
) -> None:
    """Apply fetch output options and record sources.

    The first URL names the page read and is recorded whenever the read matched; the rest (such as
    the entries of a release list) are recorded only when the rendered output shows them.
    """
    primary_source, *listed_sources = urls
    total_len = len(content)
    selected = content[offset:] if offset > 0 else content
    output, matched = apply_find(selected, find, context) if find else (selected, True)

    if not is_visible(output, primary_source):
        output = f"Source: {primary_source}\n\n{output}"
    if offset > 0:
        page = f"[offset {offset}; total chars {total_len}]"
        output = f"{output}\n\n{page}"

    rendered = truncate_output(output, max_chars, hint)
    if matched:
        record_source(primary_source)
        record_visible_sources(rendered, listed_sources)
    click.echo(rendered, nl=False)


@click.group(invoke_without_command=False)
def cli() -> None:
    """Web search via Parallel with local-first page fetching."""


def _split_commas(
    _ctx: click.Context, _param: click.Parameter, values: tuple[str, ...]
) -> tuple[str, ...]:
    """Accept "a.com,b.com" as two domains; agents often send a list as one joined string."""
    return tuple(part.strip() for value in values for part in value.split(",") if part.strip())


@cli.command(name="search")
@click.argument("query")
@click.option("--max-results", type=click.IntRange(min=1, max=20), default=DEFAULT_MAX_RESULTS)
@click.option(
    "--domain",
    "domains",
    multiple=True,
    callback=_split_commas,
    help="only return results from this domain, domain/path prefix, or suffix such as .gov",
)
@click.option(
    "--exclude-domain",
    "exclude_domains",
    multiple=True,
    callback=_split_commas,
    help="drop results from this domain, prefix, or suffix; applies within --domain too",
)
@click.option(
    "--time-range",
    type=click.Choice(["day", "week", "month", "year"]),
    help="only results published within this period",
)
@click.option("--critical", is_flag=True, help="use a reserved post-warning call")
def search_cmd(
    query: str,
    max_results: int,
    domains: tuple[str, ...],
    exclude_domains: tuple[str, ...],
    time_range: str | None,
    critical: bool,
) -> None:
    """Search the web via Parallel, or Microsoft Learn's own index; results are discovery only."""
    cache_key = (
        f"search:v10:{max_results}:{sorted(domains)}:{sorted(exclude_domains)}:{time_range}:{query}"
    )
    cached = read_cached_search(cache_key)
    if cached is not None:
        budget_cache_hit(get_cache())
        record_seen(cached)
        click.echo(cached)
        return

    cache = get_cache()
    budget_reserve(cache, None, critical=critical)

    try:
        if _is_mslearn_search(domains, time_range):
            results = mslearn.search(query, max_results)
        else:
            from research._parallel import search

            results = search(query, max_results, domains, exclude_domains, time_range)
        rendered = format_search_results(results, CHARS_PER_RESULT * max_results)
        write_cached_search(cache_key, rendered)
        record_seen(rendered)
        click.echo(rendered)
    except (ParallelError, MsLearnError) as e:
        budget_refund(cache)
        click.echo(f"error: {e}", err=True)
        sys.exit(1)


@cli.command(name="fetch")
@click.argument("url")
@click.option("--find", help="show only paragraphs matching this pattern")
@click.option("-C", "--context", type=int, default=0, help="paragraphs of context around matches")
@click.option("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
@click.option("--offset", type=int, default=0, help="char offset into content for pagination")
@click.option("--critical", is_flag=True, help="use a reserved post-warning call")
def fetch_cmd(
    url: str,
    find: str | None,
    context: int,
    max_chars: int,
    offset: int,
    critical: bool,
) -> None:
    """Fetch a URL as clean markdown."""
    url = raw_github_to_blob(url)
    # Check for reroutes before burning budget
    if is_github_url(url):
        path = strip_github_host(url)
        parts = path.split("/")

        # Skip non-repo paths; let them fall through to normal web fetch
        if len(parts) >= 2 and parts[0] not in ("orgs", "topics", "settings", "features"):
            owner, repo_name = parts[0], parts[1]

            if len(parts) >= 4 and parts[2] == "discussions" and parts[3].isdigit():
                number = int(parts[3])
                from research._ghapi import APIError, view_discussion
                from research._render import format_issue_body
                from research.scout.issues import _format_comments

                try:
                    data = view_discussion(owner, repo_name, number)
                except APIError as e:
                    click.echo(f"error: {e}", err=True)
                    sys.exit(1)
                category = (data.get("category") or {}).get("name", "")
                cat_str = f" [{category}]" if category else ""
                output = format_issue_body(
                    data["number"],
                    data.get("title", "N/A") + cat_str,
                    "open",
                    data.get("createdAt", ""),
                    data.get("body", ""),
                    url,
                )
                output += _format_comments(data.get("comments", []))
                _emit_retrieved_output(
                    output,
                    [url],
                    find,
                    context,
                    max_chars,
                    offset,
                )
                return

            elif len(parts) >= 4 and parts[2] == "issues" and parts[3].isdigit():
                number = int(parts[3])
                from research._ghapi import APIError, view_issue
                from research._render import format_issue_body

                try:
                    data = view_issue(owner, repo_name, number)
                except APIError as e:
                    click.echo(f"error: {e}", err=True)
                    sys.exit(1)
                output = format_issue_body(
                    data["number"],
                    data.get("title", "N/A"),
                    data.get("state", "unknown"),
                    data.get("createdAt", ""),
                    data.get("body", ""),
                    url,
                )
                _emit_retrieved_output(
                    output,
                    [url],
                    find,
                    context,
                    max_chars,
                    offset,
                )
                return

            elif len(parts) >= 4 and parts[2] in ("pull", "pulls") and parts[3].isdigit():
                number = int(parts[3])
                from research._ghapi import APIError, view_pr
                from research._render import format_issue_body

                try:
                    data = view_pr(owner, repo_name, number)
                except APIError as e:
                    click.echo(f"error: {e}", err=True)
                    sys.exit(1)
                merged_at = data.get("mergedAt")
                state_str = data.get("state", "unknown")
                if merged_at:
                    state_str += f" (merged {merged_at[:10]})"
                output = format_issue_body(
                    data["number"],
                    data.get("title", "N/A"),
                    state_str,
                    data.get("createdAt", ""),
                    data.get("body", ""),
                    url,
                )
                _emit_retrieved_output(
                    output,
                    [url],
                    find,
                    context,
                    max_chars,
                    offset,
                )
                return

            elif len(parts) >= 5 and parts[2:4] == ["releases", "tag"]:
                tag = "/".join(parts[4:])
                from research._ghapi import APIError, view_release

                try:
                    data = view_release(owner, repo_name, tag)
                except APIError as e:
                    click.echo(f"error: {e}", err=True)
                    sys.exit(1)
                source = data.get("url") or url
                lines = [
                    f"## Release: {data.get('tagName', tag)}",
                    f"Source: {source}",
                ]
                if data.get("publishedAt"):
                    lines.append(f"Published: {data['publishedAt'][:10]}")
                if data.get("body"):
                    lines.extend(["", data["body"]])
                _emit_retrieved_output(
                    "\n".join(lines),
                    [source],
                    find,
                    context,
                    max_chars,
                    offset,
                    "use linked PRs or commits for narrower evidence",
                )
                return

            elif len(parts) == 3 and parts[2] == "releases":
                from research._ghapi import APIError, list_releases

                try:
                    releases = list_releases(owner, repo_name, 31)
                except APIError as e:
                    click.echo(f"error: {e}", err=True)
                    sys.exit(1)
                lines = []
                sources = []
                for release in releases[:30]:
                    tag = release.get("tagName", "N/A")
                    published = (release.get("publishedAt") or "")[:10] or "N/A"
                    source = release.get("url")
                    if not source:
                        source = f"https://github.com/{owner}/{repo_name}/releases/tag/{tag}"
                    sources.append(source)
                    lines.append(f"- {tag} ({published})\n  Source: {source}")
                if len(releases) > 30:
                    lines.append("... more results available")
                _emit_retrieved_output(
                    "\n".join(lines),
                    [url, *sources],
                    find,
                    context,
                    max_chars,
                    offset,
                )
                return

            elif len(parts) >= 4 and parts[2] == "blob":
                ref = parts[3]
                file_path = "/".join(parts[4:])
                from research.scout._clone import ensure_ref, ensure_repo
                from research.scout._common import file_text

                repo_dir = ensure_repo(owner, repo_name)
                sha = ensure_ref(owner, repo_name, ref)
                result_proc = subprocess.run(
                    ["git", "show", f"{sha}:{file_path}"],
                    capture_output=True,
                    cwd=repo_dir,
                    check=False,
                )
                if result_proc.returncode != 0:
                    click.echo(f"error: file not found: {file_path} at ref {ref}", err=True)
                    sys.exit(1)
                content = f"Source: {url}\n\n{file_text(result_proc.stdout, file_path)}"
                _emit_retrieved_output(content, [url], find, context, max_chars, offset)
                return

            elif len(parts) >= 4 and parts[2] == "commit":
                sha = parts[3]
                from research._ghapi import APIError, view_commit
                from research._render import kv_line, section_heading

                try:
                    data = view_commit(owner, repo_name, sha)
                except APIError as e:
                    click.echo(f"error: {e}", err=True)
                    sys.exit(1)
                commit_obj = data.get("commit", {})
                committer = commit_obj.get("committer", {})
                author = commit_obj.get("author", {})
                lines = [
                    f"## Commit {sha[:8]}\n",
                    kv_line("Date", committer.get("date", "N/A")[:10]),
                    kv_line("Author", author.get("name", "N/A")),
                    kv_line("Source", url),
                    "",
                ]
                if commit_obj.get("message"):
                    lines.append(commit_obj["message"])
                stats = data.get("stats", {})
                if stats:
                    lines.append(
                        f"\n**Changes:** +{stats.get('additions', 0)} -{stats.get('deletions', 0)}"
                    )
                files = data.get("files", [])
                if files:
                    lines.append(section_heading("Files changed"))
                    for f in files:
                        additions = f.get("additions", 0)
                        deletions = f.get("deletions", 0)
                        lines.append(
                            f"\n**{f.get('filename', '?')}** "
                            f"({f.get('status', 'modified')}, +{additions} -{deletions})"
                        )
                    lines.append("\nPatches omitted.")
                _emit_retrieved_output(
                    "\n".join(lines),
                    [url],
                    find,
                    context,
                    max_chars,
                    offset,
                )
                return

            elif len(parts) >= 3 and parts[2] == "wiki":
                pass  # fall through to web fetch; wiki pages are HTML

            elif len(parts) == 2:
                from research.scout.explore import _render_orient

                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    _render_orient(owner, repo_name, ref=None, brief=True)
                _emit_retrieved_output(
                    buffer.getvalue(),
                    [url],
                    find,
                    context,
                    max_chars,
                    offset,
                )
                return

    if is_pdf_url(url):
        from research.pdf import _do_pdf

        _do_pdf(url, find, context, max_chars, offset, critical)
        return

    base_url = cache_url(url)
    cache = get_cache()

    cached = read_cached_content(base_url)
    if cached is not None:
        budget_cache_hit(cache, base_url)
        markdown = cached
    else:
        budget_reserve(cache, base_url, critical=critical)
        try:
            markdown = fetch_markdown(url)
        except FetchError as e:
            msg = str(e)
            if "file, not an HTML page" in msg:
                from research.pdf import _do_pdf

                _do_pdf(url, find, context, max_chars, offset, critical)
                return
            if e.page_missing:
                budget_refund(cache, base_url)
                click.echo(f"error: fetch failed: {msg}; {_missing_advice(url)}", err=True)
                sys.exit(1)
            click.echo(f"[local fetch failed: {msg}; trying Parallel Extract]", err=True)
            try:
                from research._parallel import extract

                markdown = extract(e.extract_url or url)
            except ParallelError as remote:
                budget_refund(cache, base_url)
                # Behind a bot challenge, Parallel's "not found" can mean it was refused too.
                missing = remote.page_missing and not e.challenged
                advice = (
                    _missing_advice(url)
                    if missing
                    else remote.advice or "record the page as unreachable"
                )
                click.echo(
                    f"error: fetch failed locally ({msg}) and via Parallel Extract "
                    f"({remote.reason}); {advice}",
                    err=True,
                )
                sys.exit(1)
        write_cached_content(base_url, markdown)

    total_len = len(markdown)
    if offset > 0:
        markdown = markdown[offset:]

    if find:
        output, matched = apply_find(markdown, find, context)
    else:
        output = markdown
        matched = True

    if offset > 0:
        output = f"[starting at char offset {offset}; total length {total_len}]\n\n" + output

    if matched:
        record_source(url)
    click.echo(truncate_output(output, max_chars), nl=False)
