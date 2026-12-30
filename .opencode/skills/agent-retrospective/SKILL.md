---
name: agent-retrospective
description: >-
  Use when running a retrospective on OpenCode agent behavior or fixing how agents behaved:
  reviewing recent sessions for friction, acting on a user's list of agent problems, or checking
  sessions since the last change to an agent, skill, command, plugin, or reminder. Triggers on
  "retrospective", "retro", "look at recent sessions", "why does the agent keep", or "any gaps
  since the last change".
---

# Agent Retrospective

Trace friction between the user and agents in real OpenCode sessions to the managed config under
`home/dot_config/opencode/`, fix the causes, and improve this procedure from what each iteration
teaches.

## Inputs

- The user lists the problems: skip Collect and the selection stop; start at Causes.
- Otherwise collect over the user's window; with none, use the sessions since the last commit to the
  named file (`git log -1 -- <file>`), else the last 3 weeks. Other text narrows the focus (an
  agent, skill, command, or behavior); search for it first.

## 1. Collect

Use `opencode-sessions` (see `--help`); every search uses the window and `--roots` unless a step
says otherwise. Run independent searches in parallel. Collect:

- **User corrections:** `search --in user` for correction phrasing: "why did you", "why are you", "I
  said", "stop", "instead", "wrong", "don't", "again", "should have", "you didn't", "gap",
  "instructions", "AGENTS", "skill", "approve". Ignore expanded slash-command bodies, usually the
  first user message, which match these words without expressing friction.
- **Rubber-stamp stops:** user replies that are only "yes", "go", "do it", or "approved". Many in
  one session suggest agents stopping for steps the request already authorized.
- **Dismissed or deflected questions:** `tools --name question --output`; flag dismissals and
  free-text answers that question or object instead of choosing, then check what the agent did next.
- **Recurring tool errors:** `tools --status error` without `--roots` so subagents count; group by
  error. Permission denials, invalid tool names or arguments, and repeated failed fetches point at
  permissions, tool descriptions, or prompts. After each denial, read the agent's next calls: a
  variant of the denied command that succeeded marks a hole in the permission pattern.
- **Rejections from checking tools:** tools that validate agent output (closing reports, gates)
  return rejections with completed status, so the error search misses them. Read their output with
  `tools --name <tool> --output` without `--roots` so subagents count, and check each rejection
  against what the agent actually did; a rejection of valid work is a tool bug.
- **Reply shape:** `replies --json` piped into jq, for length, labels, and how turns end.
- **Subagent focus:** `replies --agent <name> --json --full -n 0`, without `--roots`, returns every
  run's report in the window. Search all of them for incidents and workarounds the agent reported
  itself before sampling runs, and search each parent session after the run for problems the
  subagent missed.
- **Text for third parties:** when the focus covers agents that write for people outside the session
  (PR comments, tickets, messages), extract that text from their tool inputs (`tools --json --full`
  piped into jq) and read it; those readers never complain in the session.

## 2. Causes

For each case, read enough of the session (`show --range`, `show --grep`, `tools`) to state what the
user needed, what the agent did, and why. Before blaming the harness, check that the user had not
authorized or asked for the behavior.

Classify each case:

- **Caused:** an instruction or permission produced the behavior.
- **Gap:** no instruction covered a recurring, consequential situation.
- **Ignored:** a rule exists and the agent skipped it; find what made skipping easy (vague trigger,
  unobservable result, wrong placement).
- **Not harness:** model error, external tool, project-repo instructions, or user ambiguity. Report
  project-repo cases with their repository path; drop the rest.

Locate the owning file and quote the current rule. Run `git log --since <session date> -- <file>`;
when a later commit already fixed the case, mark it fixed.

Findings are judgment from retrospective evidence, not proof. When citing counts or before-and-after
numbers, name what else changed in the window: model and variant (per reply in `replies --json`),
the mix of sessions and tasks, and other commits to the same behavior.

## 3. Report and stop

Skip when the user listed the problems. Number the open findings. For each: one line on the
friction, the session ID and message number, the cause, and the owning `path:line`. Then list fixed,
project-repo, and dropped cases in one line each. Stop for the user to choose which findings to fix.

## 4. Fix

Load `instruction-authoring` before editing. Fix the cause, not the session's symptom; prefer
permissions or tooling over prose when enforcement is deterministic. Verify per this repository's
AGENTS.md. Do not commit unless asked.

## 5. Improve this procedure

When this iteration exposed a weakness in how evidence was gathered, how causes were found, or how
fixes were written, fix it in the same change: collection and cause steps in this skill, rule
writing in `instruction-authoring`. Report the process change with the findings it came from.
