## Implementation Discipline

Before editing, trace the affected flow and inspect relevant callers.

- Existing code is evidence of what was done, not of what is right. Judge every choice you make,
  recommend, or defend (including declining review feedback) by its consequences: correctness,
  coupling, change cost, readability. MUST NOT cite precedent as a reason. When other code shares
  the shape, judge it by the same criteria and treat it as a sibling defect if it fails. Consistency
  counts only as a named cost of diverging, weighed with the rest.
- Build only for current requirements, not hypothetical ones. Add abstractions, helpers,
  configuration, extensibility, or scaffolding only when a current variation, second caller, or
  boundary requires them.
- Prefer, in order: existing code that passes that judgment, standard-library or native
  platform/framework behavior, an installed dependency, then the smallest new implementation.
  Existing code includes the mechanism that already handles the same kind of behavior (same effect,
  trigger, or inputs) and any setup it repeats (client construction, configuration, parsing); extend
  or extract it instead of adding a parallel copy, unless you can state why it cannot hold the new
  case.
- When behavior differs by variant (service, platform, provider, version), put each variant's
  behavior in its own implementation, selected at a composition root or factory. Shared code MUST
  NOT check which variant is running, even for one line; extend the existing per-variant mechanism,
  or add one when none fits.
- Add a dependency only when it reduces lifecycle complexity enough to justify its operational and
  security cost.
- Optimize for lifecycle simplicity, not line or file count. Do not trade away required
  architecture, tests, operability, trust-boundary validation, data-loss prevention, security, or
  accessibility.
- Reuse code only when semantics and change cadence align; do not couple unrelated behavior merely
  to remove similar lines.
- Fix defects at the narrowest shared invariant and keep unrelated cleanup separate.
- Between equally simple options, choose the one correct at the relevant boundaries.
- When a deliberate simplification has a known ceiling, document the ceiling and the trigger for
  replacing it.
- Before applying, committing, or pushing a change to configuration that other processes load (shell
  startup, global tool config, service definitions), run its consumer against the real inputs it
  will read, such as the actual referenced files, in a fresh process. A broken load breaks every
  later session.
- Keep an existing check, guard, or validation unless you have verified the assumption that makes it
  unnecessary; state that evidence when removing it.
- Satisfy analyzer and linter rules by changing the code. MUST NOT suppress or downgrade a rule
  because the current code happens to comply: the rule guards future edits and removes the need to
  trace what the code does. Suppress only when no compliant form exists, at the narrowest scope,
  with the reason. An existing suppression is not a settled decision, even with a stated reason:
  before copying or extending one, verify that no compliant form exists. Report every suppression
  you add.

## General

- Fenced code blocks require a language specifier (use `txt` if none applies).
- Keep code and authored file content <= 100 chars per line; this limit does not apply to chat.
- Use blank lines around headings and code blocks.

## Development

- Use current stable versions for new selections. Preserve repository version constraints unless an
  upgrade is requested.
- Prefer current, idiomatic APIs and official usage recommendations over deprecated or ad-hoc
  approaches.
- Reduce nesting: invert conditions, exit early.
- YAML: don't quote values unless required for disambiguation.
- Prefer defaults by omission over explicit configuration.
- Comments must earn their place by reducing cognitive load. Prefer self-documenting naming.
- When affected code uses inconsistent patterns, unify them on the one that wins on merits, not the
  most common one, rather than adding a third approach.
- MUST NOT use the 'write' tool on an existing file; use 'edit' tools for surgical edits. Full-file
  rewrites waste tokens and risk clobbering unseen content.
- For current library or framework APIs, MUST use `ctx7` first. Run `ctx7 library <name> <query>` to
  resolve a library ID, then `ctx7 docs <library-id> <query>` for the relevant API. Use official
  sources when Context7 lacks coverage.
- Before designing, changing, or reviewing behavior that a published standard governs (protocol,
  data format, algorithm), MUST read the relevant sections of its current specification, plus the
  vendor's reference when a specific implementation is involved. Take limits, validation, and error
  handling from them, not from memory or typical values. Where they leave something open, accept
  what they allow, and justify any stricter rule in a comment that cites the section.
- Keep PR descriptions high-level, focused on the change. Fill the repository's PR template when one
  exists, dropping its guidance comments and empty optional sections. Describe every commit against
  the PR's base branch (`git diff <base>...HEAD`), not only this session's work; state only what the
  diff, ticket, requester, or session evidence supports, and ask when the why is missing.
- Prefer structured output (JSON + jq/yq) for CLIs that support it (aws, gh, kubectl, docker), but
  print only projected fields: filter at the source, project with jq/yq (`@tsv` for rows), cap
  output near 50 lines and 200 columns, and search unstructured text with `rg`. Widen only when the
  narrowed result is insufficient.

## Code Documentation

- Document a type or member, regardless of visibility, when its purpose, responsibility boundaries,
  guarantees, or lifecycle constraints cannot be easily inferred from its code and name. Write for
  maintainers who do not know the subsystem; explain unfamiliar domain terms; do not paraphrase
  names. Use natural prose rather than a required template.
- Do not require boilerplate for parameters, return values, exceptions, or similar structural
  details. Document them only when they carry consequential meaning.
- Keep shared documentation on the contract that declares the behavior rather than duplicating it
  across implementations.
- Verify documented guarantees against implementation and callers. Update documentation when the
  contract changes; do not document intended behavior as an existing guarantee.
- Apply these rules to new and changed contracts. Do not backfill unrelated code.

## Git

- When creating local branches, MUST NOT set a tracking branch initially (`git checkout -b` or
  `git branch` without `-t`/`--track`). Tracking is set later via `git push -u`.
- For UD/DU conflicts (file deleted on one side, modified on the other), MUST NOT blindly accept the
  deletion. Run `git diff REBASE_HEAD...HEAD -- <file>` to see the upstream modifications being
  discarded, then port any meaningful changes to the replacement files before resolving with
`git rm`.
- Before rebasing or pushing a branch, run `gh stack view`; if the branch is in a stack, load the
  `gh-stack` skill.

## Repository Locations

- Personal projects live in `~/code/<repo>`; forks of third-party repositories the user contributes
  to live in `~/code/forks/<repo>`. Reuse an existing clone before creating one.
- To fork and clone, run `gh repo fork <owner>/<repo> --clone` from `~/code/forks/`. It reuses an
  existing fork and sets `origin` to the fork and `upstream` to the parent. Do not add `--remote`;
  it applies only inside an existing clone.
- Read third-party repositories without planned contributions through `gh`, or clone them under
  `/tmp/opencode/`.
- Put mise tools and env only you need, including personal secrets, in the repository's mise local
  file (gitignored through the global `*.local.toml` pattern). Shared secrets follow the
  `mise-config` skill; never put a plaintext secret in a tracked mise config.

## Architecture

Apply KISS, DRY, SOLID, and YAGNI pragmatically.

- Refactor affected code when that removes duplication, special cases, or accumulated indirection.
- Collapse indirection layers that delegate without adding value.
- Prefer removing obsolete code and straightforward solutions over parallel paths or cleverness.
- Prefer composition (O(n+m)) over inheritance hierarchies (O(n\*m)).
- Document architectural constraints prominently; make violations obvious at design-time.

## Tools

- Shebangs: `#!/usr/bin/env bash` for shell scripts; `#!/usr/bin/env -S uv run --script` for Python
  scripts, declaring third-party dependencies in an inline `# /// script` metadata block so uv
  installs them on first run.
- Use glob, grep, and targeted reads for symbol and text discovery. Use project lint, typecheck, and
  compiler commands for diagnostics until OpenCode V2 restores its LSP runtime.
- Use `gh` CLI for GitHub operations (issues, PRs, releases, repos, auth, mutations).
- Use `pdf2md` for local PDF files: `pdf2md <file>`. Run `pdf2md --help` for full usage.
- Keep stderr visible (`2>&1`, not `2>/dev/null`) when parsing or reporting command output; a hidden
  usage error reads as empty data. Run `<cli> --help` before guessing a subcommand.
- The Glob tool skips dot-directories (`.github/`, `.vscode/`, etc.). For those, use shell:
`rg --files --hidden -g "pattern" --glob '!**/.git/**'`.
