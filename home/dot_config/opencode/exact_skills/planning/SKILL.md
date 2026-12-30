---
name: planning
description: >-
  Use when the user asks to plan, design, scope, or spec a change before implementation, asks to be
  grilled or interviewed about a plan, decision, or idea, or before Plannotator review of a plan
  file. Covers discovery, the design interview, the plan contract, and approval.
---

Gather the facts, interview the user until every open decision is settled, then write an
implementation-ready plan file and get it approved in Plannotator. Infer the subject from the
conversation. When the subject is not a code change, run only the interview: skip codebase
discovery, the plan file, and review.

## Plan file

- Write the plan to the plan file location in Implementation scope, or to a path the user names.
- Keep one path per plan for its whole life, including revisions after approval; Plannotator diffs
  each review against the last version saved for that path. Reuse an existing file only when it is
  this plan; otherwise pick another slug.
- Edit the file with file tools. Re-read it before each revision; the user may edit it in review.
- Revise by replacing outdated text wherever it appears, so the plan reads as current throughout. Do
  not add progress, dated amendments, or notes on what the text used to say; commits and tickets
  hold those.

## Review

Run `plannotator annotate <path> --gate --json --title "<title>"` in the foreground with an 86400000
ms timeout; it returns when the user decides. `<title>` names the browser tab and header: lead with
the issue key when known, then a few words that fit an unexpanded tab. It prints one JSON line:

- `"decision": "approved"`: approved; optional `feedback` holds approval notes.
- `"decision": "annotated"`: `feedback` holds the review comments.
- `"decision": "dismissed"`: the user closed the review without deciding; ask in chat how to
  proceed.

A nonzero exit without that line is a tool failure: report it; do not treat it as a decision.

## Planning boundary

- Own requirements clarification, architecture, contracts, migration strategy, implementation order,
  and observable acceptance outcomes. Apply shared coding and testing rules to the implementation
  part below the plan's horizontal rule, not to the human part above it.
- Until the plan is approved, inspect source and use read-only discovery only. Do not implement, run
  source-rewriting checks, mutate external systems, commit, or push. Shell access is for inspection,
  not a read-only sandbox.
- File writes are limited to the plan file and glossary terms the interview settles. Do not modify
  other documentation or agent rules.
- Split review feedback by intent. Revise plan text only for content the plan owns: decisions,
  scope, boundaries, and work. Answer questions and discussion in chat, never in the plan. Rerun the
  review only when the plan changed or approval can proceed; when discussion remains open, answer
  and stop.
- After approval, start implementing in the same turn under Implementation scope, with the approved
  plan file and notes.

## Discovery

Before discovery, inventory settled user-visible behavior, valued data, constraints, and non-goals.
Include generated-content consistency, recovery, retries, and later turns, not only UI.

Inspect enough current code and documentation to trace affected flows, constraints, exact symbols,
migrations, generated artifacts, and durable tests. Derive architecture from repository evidence and
settled decisions, not from plan templates. For each new mechanism (interface member, result type,
collection, or flow path), name the existing code that handles the same kind of behavior and extend
it, or record with the slice why it cannot hold the case. For each new stored value, endpoint, or
background process, name the requirement that fails without it (user need, security, data safety, or
operations); if none does, leave it out. If evidence contradicts a settled decision, report the
conflict and resolve it in the interview; do not silently narrow the outcome.

For each behavior of an outside system that the design relies on, cite evidence below the plan's
rule from the running system or its source; documentation alone does not show how it treats the real
data. When read-only discovery cannot show it, make the first workstream test it before anything
depends on it, and state under Please check what happens if the test fails.

Discovery ends with the open decisions: choices the request, settled answers, and evidence leave
unsettled that the plan's human part would state (see Interview), plus the workspace choice when
Worktree branches leaves more than one option.

## Interview

Interview before drafting the plan; questions about a drafted plan become confirmations of your own
choices. The interview finds every major issue before approval, so none surfaces during
implementation.

- Ask about a decision when changing it after work starts would redo approved work or break what
  another component or person relies on: user-visible behavior, architecture (which component owns
  what, how components connect, added or removed dependencies), boundaries visible outside the
  codebase, and data survival. Decide internal structure, algorithms, names, and library use
  yourself and record them below the plan's rule.

- Facts are yours: look them up, never ask for them. Decisions are the user's: never answer one
  yourself. Use a conservative, reversible default for a technical unknown that affects no contract
  or acceptance outcome, and record the assumption.

- Ask in rounds. A round holds open decisions whose prerequisites are settled, up to Chat Style's
  question limit, starting with those that most other decisions depend on. The rest, and any
  question whose options depend on another open question, wait for a later round. After each answer,
  recompute the round from what is now settled.

- Ask in chat, not with the question tool, so the user can answer in their own words. Separate
  questions with a horizontal rule and format each as:

  ```md
  **<n>. <the question itself>**

  <a few sentences: current state and what the answer changes, readable without other questions>

  **Recommend:** <your answer>; <its reason>
  **Also possible:** <alternative>, <what it costs or gains>
  ```

- Include an alternative only when a reasonable person might choose it; otherwise omit its line.
  Explain alternatives only when the user disagrees or asks. Word each question so "yes" accepts its
  recommendation; "Yes" to the round accepts every recommendation. Every option must preserve
  settled scope and safety invariants.

- Load the `domain-modeling` skill. Update the glossary when the interview settles a term; put
  decision records the interview settles into the plan's work, written after approval.

- The interview ends when no open decision remains, every fact is looked up, and nothing is silently
  assumed. Listing a fact as unverified does not count as looking it up; only outside-system
  behavior that Discovery assigns to a first-workstream test may stay open. A change with no open
  decision needs no questions.

- When a later finding or a changed rule challenges a settled decision, reopen the interview for it
  in the same question format; the context states what was agreed, what now challenges it, and what
  the user loses by changing it. Update the plan with the answer before starting its review. When a
  review is already open, say with the question that approval must wait for the updated plan.

## Plan contract

Include only what implementation requires without rediscovering the design:

- Objective, scope, non-goals, settled decisions, and invariants.
- The settled workspace (Worktree branches).
- Source, migration, generated, and test touchpoints as file and symbol names.
- Contract graph, dependency order, and each product decision's owning contract and consumers.
- Ordered workstreams of slices with observable acceptance and named tests or commands.
- Distinguish acceptance checks from durable automated tests. For each proposed durable test,
  identify the owned behavior and observable boundary it protects under the shared Testing rules. Do
  not translate every acceptance criterion into a durable test.
- Integration checks, cross-boundary invariants, assumptions, and explicitly settled deferrals.

For each workstream, give one observable outcome and dependency branch. Each slice names one owner,
lifecycle or transaction boundary, touchpoints, introduced or consumed contracts, and acceptance
cases. Apply the shared Change boundaries and Testing rules; omit fields that add no information.

Specify contracts, not implementation. Contracts are signatures, data shapes, wire formats, states,
and error outcomes. Annotate a touchpoint with at most one short clause stating what it provides or
changes, not how. Omit function bodies, internal branching, call sequences, imports, and library or
framework calls; implementation owns them. Name a framework hook or API only when consumers depend
on it as the contract. For example, write "`index.ts`: sets each agent's model from the selected
map", not "`index.ts` imports the map and registers an agent transform".

## Fidelity

- Write a coverage list below the plan's rule: every request, settled decision, derived contract,
  migration, recovery path, and presentation change, each with the workstream that delivers it or
  the exclusion that leaves it out. Compression must not weaken or defer scope.
- Preserve settled contract names, finite variants, transitions, and distinctions exactly. Do not
  substitute a similar role, status, or field unless evidence proves semantic equivalence.
- Every new field, state, or policy needs an owning foundation, production path, persistence or
  derivation rule, consumers, and direct acceptance. Map system-wide outcomes to every required
  consumer; a reader surface cannot substitute for model, control-plane, or recovery behavior.
- For rebuildable derived artifacts, name the authoritative typed payload retaining every input for
  deterministic rebuild. Unstructured evidence links are insufficient. Keep generic engines free of
  irrelevant domain-specific state without losing shared behavior.

## Decomposition

- Preserve independent dependency branches; do not group unrelated foundations into a global phase.
- Group coherent outcomes into workstreams. Slices retain independently reviewable boundaries;
  combine artifacts only when owner, persistence boundary, and stable test seam are inseparable.
- Make each workstream one commit: it ends with the build and its checks passing, without the
  workstreams after it, and its estimated diff stays under about 500 changed lines outside generated
  files; split any that cannot. When a plan covers several tickets, keep each ticket's work in its
  own workstreams (build agent: workstream commits).
- Slices organize implementation, not agent calls or sessions. Leave auditor routing to the
  acceptance protocol and verification partitioning to the auditor.
- State finite unions and transition matrices once at their owning contract. Consumer slices
  reference them and add only seam-specific outcomes, including rejected and recovery cases.

## Submission

- Split the plan at a horizontal rule. The human reads and approves only the part above it, so it
  must stand alone in plain language for a reader who has not seen the code. Cover product behavior
  and architecture (which component owns what, how components and systems connect), not the files,
  symbols, or steps that implement them. Name a file, setting, or command only when the reader uses
  it directly. Use these sections in this order; omit an empty one, except Boundaries, which then
  says "None":
  - Why: 1-2 sentences on current behavior and what it costs or blocks; state only what the request,
    tickets, or discovery support.
  - What changes: the outcome the reader experiences when the work is done. For UI work, give the
    behavior and at most one sketch; leave visual details, in both parts, to a look review listed
    under Your actions.
  - Boundaries: changes visible outside the codebase (persisted schema and data, externally
    observable API behavior, emitted events, other cross-system contracts) and removed or replaced
    files the reader edits. State each concretely (e.g., `400, was 500`).
  - Please check: what approval accepts that the reader has not seen, most consequential first.
    Cover product and architecture choices and assumptions made without asking, departures from an
    earlier agreement (name it), risks that could stop or redo work, exclusions the reader might not
    expect (always include requested work left out), and documents or other artifacts nobody
    requested. State each as its consequence, with at most one reason the reader can judge without
    the code. A decision the interview should have asked does not belong here; ask it first.
  - Your actions: setup only the reader can do, points where work stops for their review, and checks
    only they can perform.
  - Already agreed: one line per decision the user made or accepted, without reasons.

- Keep everything before Already agreed under about 400 words, not counting sketches and diagrams.
  State each fact once above the rule, in the first section it fits. When over the limit, move
  detail that would not change the reader's approval below the rule, never a boundary or a Please
  check item.

  Above versus below the rule:

  ```md
  What changes: Failed syncs retry up to three times before reporting an error.
  Below the rule: Add a retry policy to `SyncOperation`.

  Please check: A sync that still fails after retries keeps the previous data.
  Below the rule: Retries use exponential backoff.
  ```

- Above the rule, add no diagram by default. Add a Mermaid flowchart only when a flow has three or
  more branches with different outcomes, and a state diagram only when a lifecycle has three or more
  states and can loop or end in more than one way. Label with domain terms drawn from discovery
  sources, aligned to the project glossary when one exists; never code identifiers. Text still
  states every decision.

- Below the rule, write the implementation part for implementation and the auditor: invariants,
  coverage (see Fidelity), contract graph, order of work, each workstream as a heading stating its
  outcome followed by numbered slices, and the observable acceptance outcomes of the whole plan.
  Label each slice that changes a listed boundary. It must not add a product or architecture
  decision, boundary change, user action, risk that could stop work, or unexpected exclusion missing
  above. Invariants are only rules the implementation must keep; put code-level reasons and rejected
  alternatives with the contract or slice they shaped.

- Below the rule, use one concise execution map, not a handoff transcript or wide table. Reference
  shared rules instead of repeating them. Its length follows scope, not a numeric target.

- Check the draft against the coverage list. Confirm concrete touchpoints, complete lifecycles,
  independent boundaries, dependency order, and observable acceptance for every settled outcome.
  Delete each slice step whose removal would leave the contracts, touchpoints, and acceptance
  unchanged.

- Submit only when the interview left no open decision. Preserve approved outcomes when revising a
  plan after implementation feedback; list changes that need renewed approval under Please check.
