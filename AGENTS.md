# AGENTS.md

Chezmoi dotfiles repo. `.chezmoiroot` = `home/` means only `home/` contains managed dotfiles. Files
outside `home/` are repo infrastructure, not managed by chezmoi.

## Directory Structure

**Scripts:**

- `home/exact_git-scripts/` - Git helper scripts and subcommands
- `scripts/` - Source of the user's custom Python CLIs; fix or extend them here, not in
  `~/code/forks/` or an installed copy. Each command's wrapper in `home/dot_local/bin/` runs its
  project in-place via `uv_tool_exec` (`home/dot_local/lib/uv-tool.sh`), so edits take effect
  without `chezmoi apply`. Outside `home/` so chezmoi ignores build artifacts. Top-level
  `scripts/*.sh` are repo maintenance scripts, not user commands.

**Repo infrastructure (root):** linter, formatter, and pre-commit configs; custom pre-commit hooks
in `hooks/`; dev tool versions (`mise.toml`); repo-local OpenCode config, commands, and skills in
`.opencode/`; under `docs/`, ADRs in `decisions/`, troubleshooting records in `incidents/`, and tool
assessments to revisit in `evaluations/`. New incident and evaluation docs follow their folder's
`TEMPLATE.md`.

**Chezmoi internals:**

- `home/.chezmoiscripts/` - Lifecycle hooks; `run_onchange_` triggers on dependency changes
- `home/.chezmoitemplates/` - Reusable template snippets
- `.chezmoiexternal.toml` (or `.tmpl`) - External file dependencies (zsh plugins, upstream skills);
  distributed across subdirectories, not at repo root. Glob `**/.chezmoiexternal.toml*`.
- `.chezmoiremove` - Patterns for files chezmoi should remove from the target on apply. Can exist
  anywhere in the source state; patterns are relative to the containing directory. Glob
  `**/.chezmoiremove` to find existing ones.

**OpenCode (`home/dot_config/opencode/`):**

Source directories use `exact_` prefixes (chezmoi strips unmanaged files on apply), but target paths
under `~/.config/opencode/` do not have these prefixes.

- `opencode.jsonc.tmpl` - Main config (agent overrides, LSP, formatters, providers, MCP servers)
- `virtual-models.jsonc.tmpl` - Agent models per provider, applied at startup by the
  `virtual-models` plugin. A new agent needs a mapping under every provider (pre-commit enforces).
  MUST NOT set agent `model` in `opencode.jsonc` or agent files; it overrides the plugin.
- `permission-reviewer.jsonc.tmpl` - Model that decides `ask` results before they prompt the user.
  An `ask` rule in `opencode.jsonc` therefore means "review", not "prompt". To always prompt, add an
  `experimental.tool.auto` deny to `policies` and no `ask` rule for the same command.
- `AGENTS.md` - Global directives (the file at `~/.config/opencode/AGENTS.md`)
- `modify_private_cli.json` - Merges managed keys into `cli.json`, which OpenCode also writes
- `exact_skills/` - Skill definitions (target: `~/.config/opencode/skills/`). Each subdirectory
  contains a `SKILL.md`. Upstream skills come from `.chezmoiexternal.toml.tmpl` in this directory.
- `exact_agents/` - Custom agent definitions (target: `~/.config/opencode/agents/`). `build` is the
  only primary agent (built-in `plan` is disabled so sessions never switch agents and lose prompt
  caching); build plans through the `planning` skill, which submits via Plannotator. Read-only
  `acceptance` audits completed local work with a fresh high-capability model. Other specialists
  (`researcher`, `reviewer`, `upgrade-analyst`) are plain Markdown with self-contained protocols.
- `exact_commands/` - Slash commands (target: `~/.config/opencode/commands/`)
- `exact_plugins/` - Plugins (target: `~/.config/opencode/plugins/`). Hooks that rewrite model
  requests MUST keep earlier conversation content byte-identical across requests of every kind
  (compaction and generate requests extend the agent loop's); edits invalidate prompt caching and
  signed thinking. Inject reminders via `lib/system-reminder.ts`. Tools for permission-scoped agents
  MUST pass `options: DIRECT_TOOL` (`lib/direct-tool.ts`); Code Mode tools are unreachable without
  `execute`, which also grants unpermissioned `fetch`.
- `.chezmoitemplates/` - Reusable template partials scoped to OpenCode config. Template names share
  a global namespace across all `.chezmoitemplates/` directories in the source state; prefix names
  with `opencode-` to avoid collisions. `opencode-coding-directives.md` renders into both
  `exact_agents/build.md.tmpl` and `coding-directives.md.tmpl`; `opencode-testing-directives.md`
  into `build.md.tmpl` and `acceptance.md.tmpl`. Check every consumer when changing one; keep
  primary-only rules in `build.md.tmpl`.

## Conventions

**Test ownership:**

- Self-contained projects keep tests in their own `tests/` directory (e.g.,
  `scripts/<project>/tests/`).
- Managed code without a project-level test directory uses root `tests/<component>/`, grouped by
  tool or purpose, not language. Create directories only when adding tests.
- Durable tests cover only code with its own logic: `scripts/<project>/`, directory plugins
  (`*.test.ts` beside their modules), and the suites under Test execution. Verify everything else
  (tool installs, config values, delegating wrappers, agents, skills, commands, single-file plugins
  and extensions) by template rendering, `chezmoi apply --dry-run`, pre-commit, or a disposable
  check. Global test-first rules apply only inside this scope. MUST NOT run OpenCode to verify any
  plugin.
- A test that pins a config value, package ID, or path is a defect, not precedent: delete it when a
  change touches that value; never update it.

**Test execution:**

- Run affected behavioral suites separately; pre-commit is for static checks, not test execution.
- OpenCode plugin integration: run `bun test tests/opencode` from the repo root.
- OpenCode test dependencies: run `bun install --cwd tests/opencode --frozen-lockfile` first.
- OpenCode directory plugins: run `bun test home/dot_config/opencode/exact_plugins`.
- Commit-msg hook: run `python -m unittest discover -s tests/commit` (requires rumdl, commitlint,
  and yq).
- `spec` command: run `python -m unittest discover -s tests/spec` (requires uv and network access;
  it reads real RFCs).
- Document new root-suite commands here; project-owned commands belong in that project's guidance.

**Commit messages:** Conventional Commits, enforced by commitlint (`commitlint.config.mjs`; `wip`
subjects bypass it). Scopes name a broad area, never a single tool; omit the scope when a commit
spans areas:

- `agents` - OpenCode and its agents, skills, commands, and plugins
- `scripts` - custom CLIs in `scripts/` and `home/dot_local/bin/`
- `shell` - zsh startup, functions, and prompt
- `terminal` - terminal emulator and multiplexer
- `git` - git config, git helpers, and git UIs
- `tooling` - tool installation, updates, and per-app configs
- `repo` - repo infrastructure: linters, pre-commit, Renovate, `docs/`, root tests

Classify the semantic outcome first; paths only decide the type when no behavior changes:

- `docs:` - `docs/**`, `*.md`, including AGENTS.md and skill or agent prose
- `chore:` - root linter, formatter, pre-commit, and `mise.toml` config
- `test:` - `tests/**`, `scripts/*/tests/**`
- `feat:` / `fix:` / `refactor:` / `perf:` - managed dotfiles, scripts, plugins, and agent or skill
  behavior, judged by what changes for the user or agent at runtime

Use `!` for changes that break an existing workflow or require manual migration after apply.

**Platform exclusion:** Prefer `.chezmoiignore` patterns over template conditionals.

**File removal:** When removing managed files outside `exact_` directories, list their target names
(e.g., `config.d/file.ssh`, not `private_config.d/private_file.ssh`) in `.chezmoiremove` in the
nearest remaining source directory above them; create that file if it does not exist. Delete an
entry only after every machine has applied it, and delete a `.chezmoiremove` left with no entries.

## Shell Init Order (Critical)

Zsh loads: `.zshenv` -> `.zshrc` -> numbered configs in `dot_config/exact_zsh/`

- P10k instant prompt must be early in .zshrc; nothing after it may print or read the terminal
- Completion dirs join fpath before compinit (03); fzf-tab loads after compinit and before
  widget-wrapping plugins (04). Plugins are chezmoi externals in `home/dot_local/share/zsh-plugins/`
  sourced in a fixed order by `04-plugins.sh`; there is no plugin manager.
- mise split: shims in `.zshenv` for shells that skip `.zshrc`, full `mise activate` in 01 for
  interactive ones. OpenCode shell commands get their directory's mise env from the `mise-env`
  plugin, not shell startup files.
- Tool-presence checks (`$+commands[x]`) for mise-managed tools must run after `mise activate`
- Cache generator output with `_source_cached` (07) instead of `eval "$(tool ...)"`

## Upstream References

Sync commands start from the SHA in the newest `Upstream: <owner>/<repo>@<sha>` line of this repo's
commit messages; every sync commit ends with that line for the newest upstream commit it reviewed.

### planning skill interview (upstream sync)

The Interview section of `home/dot_config/opencode/exact_skills/planning/SKILL.md` absorbs the
grilling skill from [mattpocock/skills](https://github.com/mattpocock/skills) by intent, with no
copy of upstream text. Port upstream changes with `.opencode/commands/sync-grilling.md`.

### humanizer skill (upstream sync)

`home/dot_config/opencode/exact_skills/humanizer/SKILL.md` is a semantic compression of
[blader/humanizer](https://github.com/blader/humanizer), not a verbatim copy. Sync it with
`.opencode/commands/sync-humanizer.md`. MUST merge upstream detection behavior into the local
structure; MUST NOT overwrite the skill. Preserve every local-owned section exactly.

The User Voice Profile lives only in the unmanaged `~/.config/opencode/skills/humanizer/` file
`voice-profile.md`. This repository is public: MUST NOT add that profile, or any health, employer,
or other personal detail about the user, to a file or commit message here.

## Constraints

### Git Operations

MUST NOT run any git mutation (add, commit, reset, push, rebase, merge) unless the user's request
authorizes it; ask otherwise.

Work in the main checkout directly on `master`; create a worktree or feature branch only when the
user requests one.
