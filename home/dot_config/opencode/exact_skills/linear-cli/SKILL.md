---
name: linear-cli
description: >-
  Use when operating on Linear via the `linear` CLI: issues, projects, milestones,
  project updates, documents, comments, relations, links, labels, teams, states, cycles.
  Triggers on Linear issue keys (`ENG-`, `OPS-`), "file a ticket",
  "create/update/search issues", "order/rank/sequence issues", "remind me about an issue",
  "list milestones", "project update", "link a PR to the issue", screenshots or images in an
  issue, or any task naming Linear. Do NOT use for GitHub Issues,
  Jira, or other trackers.
---

# Linear CLI

Python CLI wrapping the Linear GraphQL API. Before the first `linear` call, run `linear --help`
once: it prints every command with its arguments, options, defaults, and option notes. Do not run
per-command `-h`. This skill covers only workflow and semantics that help omits.

## Auth

`linear auth login` stores tokens in `~/.local/state/linear-cli/tokens.json`; OAuth requires
`LINEAR_CLIENT_ID`. `LINEAR_API_KEY` overrides stored credentials when set. Parallel `linear`
processes can share one OAuth login.

A `warning: Linear ... budget low` line on stderr means the hourly rate limit is nearly spent; stop
loops and repeated reads until the printed reset time.

## Destructive operations

MUST NOT delete, remove, archive, or trash Linear data unless the user explicitly requested or
approved that specific removal. This covers `delete` and `remove` commands, `--force`, and
`linear api` mutations with the same effect. Otherwise, name what would be removed and ask.

## Identifier resolution

The CLI resolves names to UUIDs internally. Pass display names or keys for teams, states, labels,
projects, milestones, and users (name or email); never look up UUIDs first. `none` clears only the
options whose help says so; elsewhere it is literal text.

## Create in one shot

`linear issue create` accepts every field the issue needs at birth. Gather title, state, labels,
assignee, and description, then issue one `create` call. Do NOT create a bare issue and patch it
with `linear issue update` to set state or labels; that is the failure mode this skill exists to
prevent.

- Include any template prefix (`BE:`, `FE:`) in `--title`.
- Without `--state`, the issue lands in Triage.
- Set `--milestone` when the project has milestones.

Pass the description inline with a quoted heredoc:

```bash
linear issue create \
  --title "BE: Medscape OIDC processor and client config" \
  --team ENG \
  --state "Ready For Dev" \
  --label "Product" --label "Feature Work" --label "Back end" \
  --priority 2 --assignee me --estimate 3 \
  --project "Sprint 42" \
  --description "$(cat <<'EOF'
## Goal

Multi-line markdown body goes here.
EOF
)"
```

## Priority values

0 = No priority, 1 = Urgent, 2 = High, 3 = Medium, 4 = Low.

## Relations

`issue create` creates the issue and its relation atomically: if any relation fails, nothing is
created, so fix the reference and rerun the whole command.

Linear stores a relation once, on the source issue. `blocked-by` is that same row read from the
other side, so the CLI resolves it by swapping the two issues. `relation list` shows both
directions.

## Sub-issues

`linear issue view` shows the parent and sub-issues inline; no separate lookup is needed.

## Work order

To say which issues get done first, use `issue order`, not priority or `blocked-by` relations (those
express importance and hard dependencies, not sequence).

- Each issue has one workspace-wide position, so the order holds in every manually ordered list
  (project, milestone, team, cycle). Only named issues that are out of sequence move; unnamed issues
  between them keep their place. To sequence a whole milestone, name every open issue in it.
- `--sub-issues` orders a parent's sub-issues instead; that position is separate from the list
  position.
- `issue list`, `project view`, and `milestone view` show open issues in work order, so the top open
  issue is the next to work on; `issue view` shows sub-issues in sub-issue order. `issue search`
  ranks by relevance instead.
- When an open list's order does not look deliberate, propose a sequence with a one-line reason per
  move, and run `issue order` only after the user approves it. Signs: newest issues on top (Linear's
  default for new issues), an issue above one it is blocked by, in-progress work below unstarted
  work, or high priority below low.
- A team setting can move an issue to the top or bottom of the order when its status changes; check
  the order after status changes when the sequence matters.

## Milestones

Drill down top-down: `project view` groups issues under each milestone (plus a "no milestone" group)
with an `open: N/M` count and the top open issues. When a group is cut, its `+N more:` line prints
the exact command for the rest; run that instead of guessing. Closed issues count toward that line;
pass `project view --all` to list every issue. `milestone delete` refuses while any issue, open or
closed, is attached; move issues first, or pass `--force` once the user approves that they lose it.

## Cycles

To schedule into a cycle other than the active one, run `cycle list` first and pass that cycle's
number. Cycle dates in output are the first and last day, inclusive, in the team's time zone.

## Linking issues

Four distinct mechanisms; pick by intent:

- `linear relation add` for issue-to-issue semantics. Use for dependency graphs and duplicate
  merges.
- `linear issue update <ID> --parent <PARENT-ID>` for parent/child hierarchy (sub-issues).
- `linear link add` for issue-to-URL attachments (GitHub PRs, design docs, external refs).
- `linear document create --issue <ID>` for Markdown authored locally (specs, design notes); it
  becomes an editable Linear document on the issue. The source file is used once; later edits go
  through the edit-file workflow below.

## Issue documents

`issue view` lists each attached document's ID and title; issue lines in lists, `project view`, and
`milestone view` show `docs: N` when an issue has any. Read one with `document view <ID>`.

## Images and uploaded files

Screenshots and files in Linear Markdown (descriptions, comments, documents, updates) and in
`link list` attachments point to `https://uploads.linear.app/...`, which requires Linear
credentials; webfetch cannot open them. When their content matters, pass every such URL to one
`linear download` call, then read each printed local path with the read tool, which shows PNG, JPEG,
GIF, WebP, and PDF content.

## Comments and updates

`linear issue view` shows only a comment count; add `--comments` to read them in the same call.
Comment output shows each ID, nests replies under their thread root, and marks threads synced with
an external service (e.g. `synced: slack`). `comment add --parent <root ID>` replies in that thread
and its synced copy.

`issue view` accepts several IDs; view them in one call instead of looping.

To change an existing issue or document title or body, edit the file named on the last line of its
`linear issue view` or `linear document view` output (`edit file: <path>`), then run
`linear issue update <ID> --from-file <path>` or `linear document update <ID> --from-file <path>`.
Never resend the full body inline.

- The `# ` line is the title; everything below it is the body. Leave the frontmatter alone.
- `view` output already shows the file's title and body verbatim. MUST NOT read the file; edit it
  directly. Read it only after an edit fails because its old text did not match, or when `view`
  warns that it kept the file's unsaved edits.
- Keep each paragraph and list item on one line; never hard-wrap the body.
- Other `issue update` flags combine with `--from-file`; `--title` and `--description` do not.
- Only a title or body change in Linear since the view rejects the update. View again: the new edit
  file holds the current text, and `view` names the file your unsaved edits moved to. Reapply them
  to the new edit file.

Pass multiple issue IDs to set or clear one project, milestone, or cycle in a batch; a bad ID is
reported while the valid issues still update.

Never chain mutations with `&&`; an earlier mutation remains applied if a later one fails. Run
independent verification reads separately so one timeout does not skip the remaining checks.

## Project context

For project status, schedule risk, or milestone dates, start with `project view`: it shows the
project and milestone target dates and progress, each open issue's assignee and estimate, external
links (PRDs, designs), content, and the 3 most recent project updates.

To find issues by keyword, use `issue search`; do not pipe `issue list` into a text search.

Lists of workspace settings, milestones, and sub-issues are always complete. `document list` and
`project-update list` stop at `--limit` (default 50); a `+more:` line means more exist, so rerun
with the `--limit` it prints.

## Raw API access

Use `linear api` (JSON output) only when `linear --help` shows no command for the data. Pass `-` as
the query to read it from stdin.

## Discovery before mutation

When creating issues within a project, `linear project view <name>` returns teams and their workflow
states in one call; no separate `team list` or `state list` needed. Labels are workspace-scoped: run
`linear label groups`, then `label list --group <name>`.
