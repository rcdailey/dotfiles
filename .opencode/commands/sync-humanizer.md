---
description: Sync the humanizer skill with upstream blader/humanizer
---

Sync `home/dot_config/opencode/exact_skills/humanizer/SKILL.md` with the upstream repository
[blader/humanizer](https://github.com/blader/humanizer).

The local skill is a semantic compression of upstream, not a summary. Effectiveness takes priority
over size. Upstream owns pattern detection; local sections own OpenCode delivery and user voice.

## Process

### 1. Check for upstream changes

The last synced upstream commit is the SHA in the newest `Upstream: blader/humanizer@<sha>` line of
this repository's commit messages (`git log -1 --grep`). If none exists, stop and report it.

Use `gh api` to compare that SHA with upstream `main` and keep the commits that change `SKILL.md`.
Inspect linked issues and PRs when commit messages do not explain the behavioral reason. If nothing
changed, stop and tell the user the skill is up to date.

### 2. Confirm with user

Show a summary of upstream changes and ask whether to proceed.

### 3. Identify ownership

Read the local skill. Capture these local-owned sections exactly:

- YAML frontmatter
- The document introduction from `# Humanizer` through the paragraph before `Choose the mode`
- `Choose the mode`
- `Core rules`
- `Internal process`
- `Compact example`

Treat the numbered pattern catalog and detection guidance as upstream-owned behavior.

### 4. Fetch upstream

Verify `/tmp/opencode` exists, then download the upstream skill:

```sh
gh api --method GET repos/blader/humanizer/contents/SKILL.md --jq '.content' | base64 -d > \
  /tmp/opencode/humanizer-upstream.md
```

Do not overwrite the local skill with this file.

### 5. Merge behavior

Read the downloaded upstream skill, then merge it into the local file surgically. Never rewrite the
local file wholesale.

Merge contract:

- Preserve every upstream numbered pattern as an individual local section. Never group patterns.
- Preserve each pattern's detection behavior: name, watch terms or rule, problem, exceptions, and
  one compact before/after example.
- Preserve upstream safeguards for source fidelity, false positives, information retention, and
  human writing signals.
- Import new patterns and semantic fixes. Keep upstream numbering unless upstream renumbers it.
- Compact only duplicated wording, scaffolding, theory, or oversized examples. Shorten an example
  only when it still demonstrates the same distinction and does not invent facts.
- Preserve local-owned sections exactly. Integrate upstream safety fixes into upstream-owned
  sections or report a conflict for primary review.
- Do not import upstream frontmatter, voice calibration, invocation modes, process/output ceremony,
  or duplicated showcase examples.
- Keep the upstream reference attribution once.
- When uncertain whether wording carries detection behavior, retain it, unless it fails the voice
  check below.
- Voice check: compare every watch term, rule, and example in the catalog (new, changed, or kept
  from earlier syncs) against the User Voice Profile
  (`~/.config/opencode/skills/humanizer/voice-profile.md`; stop if it is missing, and never copy its
  text into this repository). When one flags a phrase or habit the profile prescribes, remove the
  term or rule, or rewrite the example to show the same distinction without that phrase, and report
  it. Profile precedence is not enough: the catalog still drives edits to the user's own drafts.
  When the overlap is partial, ask the user.

### 6. Review

Read the file yourself and verify:

- Every local-owned section from step 3 matches its pre-sync version exactly
- Every upstream numbered pattern exists as an individual local section in the same order
- Every pattern has its problem and a compact example; applicable watch terms and exceptions remain
- Upstream source-fidelity, false-positive, and human-writing safeguards remain
- No catalog watch term, rule, or example flags a phrase or habit the User Voice Profile prescribes
- No upstream voice calibration, invocation modes, output ceremony, or showcase duplication leaked
  into local-owned sections
- No double blank lines or formatting artifacts

Run the repository checks that apply to the changed Markdown file. If issues remain, correct them
and review again.

### 7. Report

Tell the user what was synced: new or modified patterns, safeguards, examples, and structural
changes. Call out upstream content intentionally omitted as duplication or runtime ceremony, and
catalog items removed by the voice check. Give the `Upstream: blader/humanizer@<sha>` line for the
newest reviewed upstream commit; the commit that lands the sync ends its message with it.

## Rules

- MUST use `gh api` to fetch the upstream file (not webfetch or git clone)
- MUST preserve all local-owned sections
- MUST preserve upstream detection behavior except where it fails the voice check; effectiveness
  outranks token reduction
- MUST NOT collapse numbered patterns into categories or remove their calibration examples
- MUST edit the local skill surgically; MUST NOT overwrite it with the upstream file
- MUST NOT commit changes; leave that to the user
