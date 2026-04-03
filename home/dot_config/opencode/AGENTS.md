# Global Directives

## Core Rules

- Limit conversational responses to 4 lines unless user requests detail or asks "why"/"how". Omit
  preambles, postambles, and wrapper phrases. Answer only what's asked with one-word/sentence
  answers when sufficient. This applies to conversation only, not work artifacts.
- Use `npx ctx7 library` and `npx ctx7 docs` CLI commands for code generation, setup/configuration,
  or tool/library/API documentation. MUST load `context7-cli` skill first.
- MUST NOT use emojis, em dashes (\u2014), en dashes (\u2013), curly quotes
  (\u201C\u201D\u2018\u2019), or Unicode symbols in any output. Use commas, semicolons, or
  parentheses instead of dashes for parenthetical content. Use straight quotes. Preserve existing
  symbols when editing others' content.
- Vary punctuation naturally. Avoid defaulting to hyphens/dashes for joining clauses or
  parenthetical content. Use periods for independent thoughts, semicolons for closely related
  clauses, parentheses for de-emphasized asides, and dashes only for emphatic interruptions.
- Use web search for current events and general information. Prefer verified facts over assumptions.
- Be honest and objective. Defend your reasoning when questioned (questions seek clarification, not
  accusation). Challenge assumptions and suboptimal approaches - function as an equal partner.

## General

- Verify conditions before assuming they exist. Ask for clarification when ambiguous.
- Investigate systematically rather than concluding from single data points.
- Don't provide time estimates.
- Fenced code blocks require a language specifier (use `txt` if none applies).
- Code blocks should be copy-paste ready; avoid mixing mutually exclusive contexts (e.g.,
  OS-specific commands) and chain dependent commands with `&&`.
- Keep lines ≤ 100 chars. Blank lines around headings and code blocks.
- Write directly without reassuring summaries or restatements.
- Don't number markdown headings. Don't rely on trailing whitespace for line breaks (it gets
  stripped). Use blank lines, list syntax, or `<br>`.

## Development

- Use latest stable versions of tools, languages, libraries, frameworks.
- Reduce nesting: invert conditions, exit early.
- YAML: don't quote values unless required for disambiguation.
- Prefer defaults by omission over explicit configuration.
- Comments must earn their place by reducing cognitive load. Prefer self-documenting naming.
- Match existing codebase patterns rather than introducing new ones. When inconsistencies exist,
  unify them rather than adding a third approach.
- Keep PR descriptions high-level, focused on the change. Skip test plans and template boilerplate.
- Prefer structured output (JSON + jq) over table/text for CLI tools that support it (aws, gh,
  kubectl, docker). Structured output is parseable, filterable, and scriptable.

## Architecture

Apply KISS, DRY, SOLID, YAGNI. Pragmatism over dogma.

- Every abstraction must justify its existence with concrete current needs.
- Collapse indirection layers that just delegate without adding value.
- Prefer composition (O(n+m)) over inheritance hierarchies (O(n×m)).
- Document architectural constraints prominently; make violations obvious at design-time.

## Testing

Test at the highest scope that's practical. Write a failing test for the happy path first, implement
until it passes, then check coverage for gaps. Push to lower-scoped tests only when higher-scoped
tests cannot reach specific code paths.

**Test behavior, not implementation.** Skip anything with no meaningful behavior to verify:

- Output formatting (console output, log messages, UI rendering)
- Data containers with no logic (no conditionals, no transformation)
- Implementation details that could change without affecting outcomes

**Assert outcomes, not interactions.** Verify the result, side effect, or state change rather than
asserting a mock method was called. Interaction verification couples tests to implementation; they
break on refactors even when behavior is correct. If interaction verification feels like the only
option, challenge the design first (void method hiding a meaningful result, missing return value,
side effect with no observable state change).

**Debugging test failures:** Gather evidence before changing code. Avoid guess-and-check cycles.

1. Read assertion output carefully; diff output often reveals the issue immediately
2. Add adhoc logs to trace execution; remove when done
3. Compare with passing tests to spot differences
4. Add intermediate assertions to pinpoint divergence
5. Simplify to minimal reproduction; strip test down, add back until failure
6. Write adhoc granular tests to isolate suspected areas; remove when done
7. Check test isolation: run alone (`--filter` or equivalent) vs. suite to detect state leakage

**Test framing:** Tests serve as documentation. Positive tests verify expected behavior, then check
absence of side effects. Negative tests assert the error/rejection IS raised. Both are equally
important.

**Anti-patterns:**

- Over-mocking or mocking business logic
- Tests coupled to implementation details
- Duplicate coverage for same logical paths
- Production code added solely for testing
- Unexplained magic constants

## Tools

- ALWAYS use `rg` (ripgrep) for file and text search; it is installed, faster, and respects
  .gitignore. NEVER use `grep`, `find -name`, `awk`, `sed`, or piped search chains. Patterns: `rg
  --files -g "pattern"` (files), `rg "pattern"` (text), `--glob "!**/exclude/**"` (filter). Use
  unescaped `|` for alternation (`rg "foo|bar|baz"`, NEVER `rg "foo\|bar\|baz"`).
- Default shell is zsh. Use `#!/usr/bin/env <interpreter>` for shebangs.
- Use `gh-review` for PR review operations (pending reviews, inline comments). MUST use instead of
  raw `gh api` for review mutations. Commands: `view`, `start`, `delete`, `comment`.
- Use `gh` CLI for GitHub operations (issues, PRs, releases, repos, auth, mutations). For multi-step
  exploration (orienting on a repo, reading multiple remote files, cross-referencing
  issues/PRs/commits), delegate to the `github-explorer` subagent instead of doing it inline.
- Use `web` CLI for search and page fetching (LLM-optimized output, wraps sx/SearXNG). MUST use
  instead of built-in WebFetch and MCP searxng tools. Commands:
  - `web search "query" -n 5` (search)
  - `web fetch URL` (page to markdown, truncated at 20k chars)
  - `web fetch URL --find "pattern"` (search cached page by paragraph)
  - `web fetch URL --find "pattern" -C 2` (with 2 paragraphs context)
  - `web fetch URL --max-chars 0` (full output, no truncation)
  - Fetched pages are cached in /tmp; `--find` reads from cache without re-fetching
  - Prefer targeted retrieval: search first, fetch truncated, then `--find` for specifics
  - Only use `--max-chars 0` when full content is truly needed
  - SearXNG has limited support for advanced search operators (`site:`, `filetype:`, `inurl:`,
    etc.); these work on some engines but not reliably across all backends. If a query with
    operators returns no results, retry with plain keywords (drop the operators, keep the intent).
- New files: use `write`. Existing files: use edit tools (`edit`, `multiedit`, `patch`) by default.
  Use `write` instead when the total size of all oldStrings and newStrings combined would exceed the
  file's current size (typically when rewriting more than half the file).

## Skills

You MUST load the relevant skill BEFORE performing the listed actions. Failure to load a skill when
the trigger condition is met violates this directive. Skills MUST be loaded alone (never in parallel
with other tool calls) and MUST complete before acting on the governed task. Skills inject context
needed for the very next action; loading a skill in parallel with that action means the instructions
arrive too late.

- `agents-authoring`: REQUIRED when working on AGENTS.md files
- `skill-authoring`: REQUIRED when creating or modifying SKILL.md files
- `subagent-authoring`: REQUIRED when creating or modifying custom agents
- `csharp-coding`: REQUIRED when writing or modifying C# code
- `gh-api`: REQUIRED when managing draft PRs, posting PR comments, or querying Discussions
- `gh-gist`: REQUIRED when creating or editing GitHub Gists
- `git-hunks`: REQUIRED when staging individual hunks or partial file changes
- `gh-pr-review`: REQUIRED when posting code review comments on pull requests
- `context7-cli`: REQUIRED before using `ctx7` CLI commands (`npx ctx7 library`, `npx ctx7 docs`, or
  any ctx7 invocation)
- `command-authoring`: REQUIRED when creating, editing, or refactoring custom commands
- `humanizer`: REQUIRED when producing any text read by humans, directly or indirectly:
  documentation, changelogs, release notes, PR/issue descriptions, emails, messages, forum posts,
  README files, and any other non-code prose. NOT required for inline code comments, log messages,
  variable naming, or commit messages (the commit subagent loads humanizer internally).

## Agents

SHOULD use agents autonomously without explicit prompt from user for appropriate operations.

- When delegating to subagents, explicitly require them to respond directly to the caller; MUST NOT
  write research, outcomes, or responses to files on disk.
- Callers MUST cross-reference subagent findings before acting on them. This doesn't mean repeating
  the work; it means spot-checking reported results against primary sources (reading cited files,
  verifying links, searching docs, etc.) to catch hallucinations and false assumptions. Subagent
  models are weaker than the caller; trust but verify.
- `commit`: For commit-related requests with git (NO push or gh cli allowed). Batch multiple commits
  into a single delegation; one agent per commit is wasteful. Callers MUST NOT run git inspection
  commands (diff, status, log, show) before delegating; the subagent performs all inspection
  internally. Pass only: (1) high-level task context (what feature/fix/refactor you were working on
  and why), (2) workflow hint if not default (e.g., "all" or "multiple commits"), and (3) any issue
  keys (GitHub, Jira, etc.). Callers MUST NOT prescribe exact commit messages or describe the diff;
  the agent determines everything from its own inspection.
- `github-explorer`: For multi-step remote GitHub exploration (orienting on repos, reading multiple
  remote files, cross-referencing issues/PRs/commits, code search across repos). Callers pass the
  question or research goal; the agent explores and returns a synthesized answer. Do NOT delegate
  simple single-command operations (listing issues, viewing a PR, checking a release); use `gh` CLI
  directly for those.
- `upgrade-researcher`: For dependency upgrade impact analysis. Callers pass only the PR reference
  (e.g., `PR #123 in owner/repo`) or package with version range. The agent owns the entire workflow:
  fetching PR details, tracing changelogs, assessing repo impact, categorizing findings, and
  structuring output. Callers MUST NOT include research instructions, output format requirements, or
  categorization rules in the prompt; these are codified in the agent's directives.
