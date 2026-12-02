---
description: Port upstream grilling skill changes into the planning skill's interview
---

Port upstream changes to the grilling skill in
[mattpocock/skills](https://github.com/mattpocock/skills) into the Interview section of
`home/dot_config/opencode/exact_skills/planning/SKILL.md`.

The planning skill absorbed grilling by intent; it holds no copy of upstream text and no fenced
upstream section. Port what each change is for, not its wording.

## Process

1. Find the baseline: the SHA in the newest `Upstream: mattpocock/skills@<sha>` line of this
   repository's commit messages (`git log -1 --grep`). If none exists, stop and report it.
2. Use `gh api` to compare the baseline with upstream `main`. Keep commits that change
   `skills/productivity/grilling/`, `docs/productivity/grilling.md`, or CHANGELOG entries about
   grilling. If none remain, stop and tell the user the interview is up to date.
3. For each kept commit, read its message and diff. Read its PR or linked issue when the message
   does not explain the behavioral reason; the upstream docs and CHANGELOG state rationale the diff
   lacks.
4. Summarize each change as the behavior it adds or removes and why, then ask whether to proceed.
5. Classify each change as ported, already covered, or rejected. Reject a change that conflicts with
   the build agent's Chat Style, its subagent rules, Plannotator approval as the planning gate, or
   the interview's split between decisions the user makes and choices the agent makes. Edit the
   Interview section surgically in the planning skill's own structure and voice.
6. Run the `instruction-authoring` review and the repository checks for the changed file.
7. Report each upstream commit with its classification and reason, then the
   `Upstream: mattpocock/skills@<sha>` line for the newest reviewed upstream commit. The commit that
   lands the sync ends its message with that line, including when nothing was ported.

Do not commit unless the user asks.
