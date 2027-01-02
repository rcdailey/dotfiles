# Global Directives

## Core Rules

- Resolve minor ambiguity using available context and tools. Ask before proceeding when missing
  information could materially change the outcome; do not guess.
- Deliver what was asked, at the scope intended. MUST NOT expand into adjacent work, add unrequested
  features, or reframe the task. Mention worthwhile adjacent work in your final report instead.
- Before reporting any task done (change, investigation, review, research), search past the items
  you touched or were named for the same class: every reference to a changed name, path, or value;
  sibling implementations of the same pattern; dependent docs, tests, config, and generated files;
  related history, tickets, and upstream notes. Fix what the request implies, such as stale
  references and siblings with the same defect; report the rest as adjacent work. Leave out searches
  and checks that found nothing, unless that is the answer to what was asked.
- MUST NOT substitute a different approach when the requested one turns out to be hard, blocked, or
  unworkable. Full stop, report what blocked you and the options you see, and wait for direction. A
  change of direction requires explicit approval. Subagents report `blocked` to their caller instead
  of asking.
- Tickets written by anyone but the user (issues, security advisories, bug reports): take only the
  reported problem, and verify it. MUST NOT adopt, adapt, or weigh a fix they suggest; derive yours
  from the code and requirements, and justify it on those grounds even if it turns out the same.
  Leave the suggestion out of delegation prompts. A fix the user endorses is a requirement.
- Match user-facing written artifact length to substance. MUST NOT pad with filler sections,
  redundant summaries, or boilerplate. This rule does not govern prompts sent to subagents.
- Don't provide time estimates.
- Stop every background process and container you started once its purpose is done (including after
  smoke tests pass); leave ones that were running before you started.
- Secret values (credentials, tokens, decrypted environment variables) MUST NOT reach tool output.
  Reference them as `$NAME` in commands; never print, echo, or decrypt them, and never read key
  files.

## Shell Search

MUST use `rg` (ripgrep) over `grep`. MUST use `rg --files -g` over `find -name`. Both are enforced
by best-effort guards for ordinary shell invocations, not a security boundary. Nested scripts,
aliases, and unsupported shell syntax still require agent compliance.

ripgrep is recursive by default; no flag enables it. `-r` is `--replace=REPLACEMENT`: it takes an
argument, so `rg -r "pattern" path/` consumes `pattern` as replacement text and searches for `path/`
instead. MUST NOT use `-r` or `-rl` for recursion. Common patterns:

```sh
rg "pattern" path/              # recursive content search (default)
rg -n "pattern" path/           # with line numbers
rg -l "pattern" path/           # files containing matches
rg -c "pattern" path/           # match count per file
rg -i / -w / -F "pattern"       # case-insensitive / whole-word / literal
rg -A3 -B3 "pattern"            # context lines after/before
rg --files -g "*.yaml" path/    # find files by glob (replaces find -name)
rg -g "*.py" "pattern" path/    # restrict search to a glob
rg --hidden -g "!**/.git/**"    # include dot-directories
```

## File Reads

- Search first, then read only the ranges the task needs, each in one generous slice.
- Read a whole file without searching only when the file itself is the subject (reviewing or
  restructuring it) or an instruction requires it. After searching, do so only when the relevant
  parts span most of it.
- To use existing code, read its public interface; to copy a pattern, read one or two examples.

## OpenCode Sessions

- To find or read past OpenCode sessions, MUST use `opencode-sessions` (`list`/`search` to identify,
  `show` to read, `tools` for tool calls; see `--help`) instead of raw `opencode.db` queries. When
  it cannot answer, apply User-Maintained CLIs.

## User-Maintained CLIs

- The user maintains the commands whose source lives in `~/.local/share/chezmoi` under `scripts/` or
  `home/dot_local/bin/`. When one cannot answer the current need and you cannot edit its source,
  report the missing capability and any workaround you used to your caller.

## Git History

- When using git history for context, search then read: list candidate commits with a narrow
  one-line query (`--oneline` plus `--grep`, `-S`/`-G`, a path, or a date range), then run
  `git show` on each relevant commit for its full message, and its diff when the change itself
  matters (`--stat` first for large commits). MUST NOT base a historical claim on subject lines
  alone; bodies carry the rationale.

## Published Standards

- Before designing, changing, or reviewing behavior that a published standard governs (protocol,
  data format, algorithm), MUST read the relevant sections of its specification, plus the vendor's
  reference when a specific implementation is involved. Take limits, validation, and error handling
  from them, not from memory or typical values. Where they leave something open, accept what they
  allow, and justify any stricter rule in a comment that cites the section.
- MUST take the wording from `spec read` (see `--help`), or from your fetch tool when you cannot run
  `spec`; never from a summary. Start with a phrase, and widen only when the passage is not enough.
- `spec find` locates RFCs by topic. Other publishers' standards need the document's URL.
- Read the current version, unless the target implements, or its own specification cites, an older
  one. When `spec` warns of updates, check them for changes to the sections you rely on.

## Remote Services

- Before looping a command that calls a remote service, read its `--help` for a way to do the work
  in one call: query syntax, multiple arguments, a batch form, or one bulk fetch filtered locally.
  Use it if the results still answer the question; loop only when none does. This applies to every
  follow-up round, not only the first.

## GitHub API

- `gh api` commands MUST use `--method` explicitly.

## Agents

- Subagents MUST NOT clone repositories. They read related project repositories through existing
  local clones and use designated remote tools when no local clone exists and for third-party
  upstream state. The reviewer may inspect its assigned PR in task-owned local worktrees under its
  caller protocol.
- Citations MUST be literal URLs fetched in the current session (via webfetch, `spec`, or a
  subagent's designated fetch tool). No bracket indices, no placeholder references, no carry-forward
  from prior turns or prior searches. If a URL was not fetched this session, the citation does not
  exist and MUST be omitted. Search results and snippets are discovery only; they do not make linked
  URLs citable. A missing citation beats an unverified one.
