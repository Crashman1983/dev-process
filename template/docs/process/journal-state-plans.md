# Journal, State & Plans

Working memory lives under a repo-local `.process-work/` directory. Git records *what*
changed; these files record *why* and *what is in flight*.

## Journal

The journal captures the reasoning behind decisions — root-cause findings, why an
approach was chosen over alternatives, non-obvious constraints. Write it as decisions
are made, not at the end. Convert relative dates ("yesterday") to absolute ones.

**Path — shard it per branch when efforts run in parallel.** A single
`.process-work/journal/YYYY-MM-DD.md` is fine for solo, single-effort work; but a
shared daily file is the one piece of working memory that two parallel efforts both
append to, so they conflict on merge. When more than one effort is in flight, write to
`.process-work/journal/<branch-slug>/YYYY-MM-DD.md` — per-branch, exactly as state and
plans are already sharded, so parallel efforts never touch the same file. A branch
that starts with an issue number (`7-login`, `issue-7`) writes `issue-7/` instead:
one issue, one shard, found without knowing the slug (`attest.py` does this). The
cross-project daily view is recovered by globbing the shards; tooling that reads
journals does so recursively.

Journal duty scales with the tier: entries are expected from Tier 1 upward, or
whenever a non-obvious decision was made. Tier 0 changes need none — the
commit message carries them.

**Lines the tools write.** With the `telemetry` module, two measures land in the
journal that no agent writes: `attest.py` puts a `SIZE` line beside each code
review's REVIEW line, and `finish.py --apply` records a work's cost — one line per
phase, `COST work=<issue> phase=<p> wall_seconds=<n> tokens=<n>|- [in=<n>] [cr=<n>] [cw=<n>] [compactions=<n>] [not-measured: <reason>]`,
in the issue's shard — in a commit of its own (`docs: record cost — #<issue>`)
directly before the archive commit, which stays the branch's last. Wall time is
the phase's stretch of the dispatch window, waits included; the optional `in=`,
`cr=`, `cw=` and `compactions=` fields are added when transcripts were measured
and omitted when `tokens=-`; a work without a dispatch record or without an issue
in its branch name gets no line. No gate requires or refuses either line.
`process_kpis.py cost` reads the COST lines; `process_kpis.py rounds` and
`baseline` evaluate the SIZE lines, one per work and round counts.

## Branch-scoped state

`.process-work/state/<branch-slug>.md` is per-branch working memory: active work,
open risks, the next concrete action. It is the primary signal when restoring context
after a break. One file per branch. Wherever other efforts' state files are visible
(shared checkout, worktrees, or after a merge), treat them as read-only.

## Discovered work (inbox)

Work you spot mid-flow — a bug noticed while building something else, a missing
test, a follow-up — is **captured, not scope-crept into the current change**.
One line per item in `.process-work/inbox.md`; keep the current change focused on
its own scope. Triage the inbox when you surface for air: each item becomes a
tracked issue (from the `github-issues` module's issue templates, when installed)
or is deliberately dropped. A triaged issue gets the
**normal form** — the bug/finding templates with EARS acceptance criteria, an
`Origin` naming the item being worked when it surfaced, and a comment on that
origin issue so the trail runs both ways (module doc, "Discovered work keeps
the form and the trail"). This is discipline, not a gate — "did you capture
everything you noticed" is not mechanically decidable, so nothing checks it;
the value is that scope stays clean and nothing is silently lost. Parallel branches append without conflict: `.process-work/.gitattributes` merges
the inbox file with `merge=union`, so each item stays one whole line (a union merge can
bring back a line triage removed on the other side — triage after the merge).

## Plans

`.process-work/plans/YYYY-MM-DD-<feature>.md` holds the current implementation plan
(from the plan phase). Archived to `.process-work/plans/archive/` on merge. Designs
from the brainstorm phase live beside plans as `design-<topic>.md` — scaffold and
section prompts in `docs/process/design-template.md`.

An in-progress design may carry `[NEEDS CLARIFICATION: …]` markers for its open
questions (`design-template.md`); a **plan** may not — a plan is built from an
approved, clarification-free design. The core `clarification` gate enforces
exactly that line: a marker in an active plan is a hard failure, markers in an
active design are a visible note, and archived files are history.

**A plan's structure is checked when it is written** (core `plan-structure`
gate, #278), for every active Tier 2+ plan the branch adds — a plan already on
the integration branch is history:

- Each acceptance criterion is one EARS line, `AC-<id>: When <trigger>,
  <system> shall <response>`, with exactly one `shall` (a project writing in
  another language names its word, `shall_words`) and an id used once.
- Another issue's criterion is cited qualified, `#<issue>/AC-<id>`; attest
  then does not require it and names it. Legacy plans also bind bare
  `AC-<id>` mentions (#287). A regular plan with a valid sealed form block
  binds its declared criteria and treats other bare prose mentions as notes.
- From the first push, each criterion names its planned test in the review
  report's own grammar: `AC-<id>: <path>::<test>` (the test may not exist
  yet). Strike a criterion with `AC-<id>: struck — <reason>` or
  `AC-<id>: moved to #<issue>` (also `moved: #<issue>` or a qualified
  `owner/repo#<issue>`). A move may end with ` — <reason>`. The report
  confirms the strike. To keep an AC open in attest, add a separate
  `DoD-deviation: open AC-<id> — <reason>` line. The planned test was owed
  only at the merge, a missing test passed branch push and review and failed
  at main (#327). An archived plan the branch adds is read too: `/finish`
  archives before the merge push.
- A `## Transitions` section (`design-template.md`) carries its table, a test
  in every test cell from the first push, and an `Invariant: <statement> —
  owner: <owner> — <test>` line, or `Invariant: none — <reason>`.
- At the merge push, no task is left `- [ ]` without `struck: <reason>` or
  `moved: #<issue>`.
- A DECISION that still carries `[assumption]` is a note.

A project adds its own duties in `docs/process/plan-structure.local.json`,
read at the integration ref so a branch cannot lift its own: required
`sections` (`["Anchor Delta"]`), `shall_words`, and a `story_id` pattern with
the `registry` glob its ids must stand in. Without those two, a project whose
feature registry has its own configuration (`docs/process/feature-registry.local.json`
at the integration ref, read there too) gets the registry's id pattern and
stories instead: a story id the plan names must be a registered story, and a ref
in the loose form of the pattern that the strict one refuses (`DOC-US-12` for
three digits) fails as well.

The same file arms the plan-quality checks, one at a time, with
`"checks": {"fix_check": true, "ac_base": true, "plan_facts": true}`. Unset,
each runs in shadow and only reports:

- `plan_facts` — each backticked `<path>:<line>[–<line>]` anchor in the
  "Current state" section lies inside its file at the commit the plan's
  `Base:` line names; each `[assumption]` names a spike task or a DECISION;
  `report.py planned` finds no open `DECISION NEEDED`.
- `fix_check` (`fix_check.py`) — a fix keeps every `AC-<id>` and task id of
  the blocked plan unless it strikes it or names it in `REPLAN … rebuild`,
  and the tests its ROOT-CAUSE lines name stand green. Armed, the review
  start and the bundle hold on a finding.
- `ac_base` (`ac_base.py`) — each criterion's test fails on the base with an
  assertion (or the `expect=<Exception>` its line declares) and passes on the
  candidate; `[no-base: <reason>]` exempts a criterion for the review to judge.

`consumers.py` lists who uses what a plan's fenced `consumers` block under
`## Consumers` renames or removes; it is evidence and never blocks.

**Plans have exactly one home.** Every presence guarantee downstream (review
attestation, archive ritual, issue-before-code) keys on `.process-work/plans/`
— a plan written anywhere else silently escapes all of them. This matters with
topic-triggered third-party skills (brainstorming/planning assistants with
their own file conventions): a skill may help *inside* a phase, but the
artifact lands in the plan home (or `specs/` on the Spec Kit path), nowhere
else. The `review` gate enforces the loud half of this: a `tier: 2+`
declaration outside the sanctioned homes is a hard failure.

### Writing acceptance criteria

Start a regular plan's criteria before writing any AC ids into it.

```sh
python scripts/process/form.py ac add --plan "$plan" \
  --text "When the user saves, the editor shall keep the cursor." \
  --test "tests/test_editor.py::test_cursor_kept"
```

The writer creates a sealed block under `## Acceptance criteria` and assigns
the next free id. Use `--id` to choose an id, `ac edit --id ID --text TEXT`
to change the requirement, and `ac test --id ID --test PATH::TEST` to replace
its planned proof. Use `ac strike --id ID --reason REASON` or
`ac strike --id ID --move '#123'` to retire a criterion. Those commands
also take `--plan`. When a merge changes the rows, use `ac seal --plan`
to validate and reseal them. The seal covers the rows, including their line
breaks. Write criteria in the block. A declaration outside it conflicts with
the form, including a backticked id followed by a colon or a pipe row naming
an AC. Keep such layouts in legacy form. A conflict or invalid seal restores
legacy reading at attest and fails the bound plan gate. Spec Kit and existing
legacy plans keep their current format. An archived regular plan keeps its
reader when it moves to the archive.
Use `form.py check --plan "$plan"` to diagnose the file.

The writers lock per worktree and check the file again before replacement.
Finish any separate editor changes before running a writer.

**Decisions made in dialogue live in the plan, not in the conversation.**
Every plan (and every `specs/<feature>/plan.md`) carries a `## Decisions`
section — the ledger of choices the owner or the agent made while working,
one line each, written *before the next step starts*, never at the end:

```
## Decisions
- DECISION 2026-09-10 owner: variant B (single table), not A — because the
  export path stays one owner
- DECISION 2026-09-10 agent: skip the CSV export in this slice — because the
  owner deferred it to the follow-up issue
```

A conversation is the one artifact a compaction summarizes, and the
sentence carrying a decision is the first to go; the plan is re-read at
every re-hydration (`process_context.py` prints the ledger for `/prime`,
`/execute` and `/review`, and the kernel's compaction directive names it).
It prints full detail only for the current work — `--issue N`, else the
issue the branch is named after, else the spec dir named like the branch;
every other plan and spec dir is a one-line index entry (`--all` prints
them all in full). On `main` without `--issue` there is only the index.
A Tier 2+ plan without the section gets a note from the review gate: the
gate cannot know a decision is missing, but a reviewer who sees an empty
ledger asks.

A plan carries one machine-readable line, `tier: N`, recording the derived risk
tier (`risk-tiers.md`). It is the single tier source the `review` gate keys on:
once the plan is archived (i.e. the work merged), a declared `tier: 2` or higher
must have a clearing review attestation (below) or a named `review-waived:`
exception. An **active** plan (and a `specs/<feature>/plan.md`) without a
`tier:` line is a hard failure of the review gate: every tier-keyed duty
keys on that line, so omitting it switched them all off silently — off by
omission was the escape (observed downstream: two plans without the line
were invisible to every gate until it was added, and two duties armed at
once). Archived plans without the line are a note: history is not
re-litigated.

**From Tier 2 on, review is anchored to the push, not the archive.** Waiting
for the archive step means the proof arrives after the merge it was meant to
gate (observed downstream: a Tier 2 plan merged without a review, every gate
green, because it was never archived). So for an *active* `tier: 2` or higher
plan **this push carries** — its file is in the pushed
range, or a pushed commit claims its issue (a closing trailer such as
`closes #N`, or a `… (#N)` subject; a bare mention claims nothing) — the
review gate demands the clearing pass **on the push to main/master** and
reports the same finding as a note on every other push. The gate learns where
a push lands from the environment: the pre-commit framework's
`PRE_COMMIT_REMOTE_BRANCH`, or `PROCESS_PUSH_TARGETS` exported by a custom
hook from git's stdin. Somebody else's plan sitting in the tree is not this
push's proof to produce.

**A review covers the head it names.** The pass records the `head` it
reviewed; code committed afterwards in a path this push carries was never
reviewed, and the merge push (and `finish.py`) say so — re-review the delta
and attest again. Journal and plan bookkeeping after the reviewed head is
exempt.

**Merged past the process is caught after the fact.** A pull request merged
server-side never pushes main from a clone, and a hook can be skipped; neither
passes a gate. A Tier 3 plan that is still active while commits claiming its
issue already sit on the integration branch, without a clearing pass or a
`review-waived:` line, turns the review gate red on every later run until it is
reviewed or the exception is recorded. Where no CI enforces the gates, merge
by pushing main from a clone (`finish.py`, the train) — never by a platform's
merge button.

The reviewed range is recorded per REVIEW line (below), not per plan — the
former `review-binding: artifact-v1` plan field is retired; the gate reports
a leftover as a note.

With the `speckit` module on, an active Tier 2+ plan also either references
its `specs/NNN-…` directory or carries a `spec-waived: <reason>` line — the
spec interrogation comes before planning, and skipping it is a recorded
decision, never a silent one (the `speckit` gate enforces this). The waiver
fits when the issue already states what to build, with gradable acceptance
criteria; the reason names that issue (the speckit module doc, "Spec Kit or a
plain plan").

A waiver is an honest degradation — and a degradation without an owner
becomes the new normal. `review-waived:` and `spec-waived:` lines should name
their debt owner on the line itself (an issue ref `#N` or a URL); the gates
report a waiver without one as a note, never a failure. Skipping a review is
the owner's call, not the agent's: an active plan this push carries with a
`review-waived:` line also needs the owner's word in its decisions ledger —
`DECISION <date> owner: <why the review is skipped>` — or the review gate
refuses the merge push (the required-records table, `model-policy.json`
`review_evidence.required_records`; #282).

A plan may also carry an `issue: <ref>` line linking its tracking issue (`#N`,
`owner/repo#N`, or a URL). When the `github-issues` module is installed, an
*active* Tier 2+ plan must carry that link before code — issue-before-code — or
a named `issue-waived:` exception; the review gate also uses `issue:` to match a
review attestation to its plan.

A Tier 2+ plan also names its **decision context**: which decision records
(`docs/process/adr/`) it read as constraints, and any new or superseded record
the change entails — or states that none apply. It likewise names the
**product goal** (`PRODUCT.md`) the change serves, or that it is
product-neutral. Both are prose duties judged at the review
(`review-checklist.md`, Decisions and Product frame), deliberately not gated
fields: a machine could only check that *some* text is present, which invites
a ritual "none" — the substance is exactly what the reviewer's questions probe.

## Review reports

`.process-work/reviews/YYYY-MM-DD-<slug>.md` holds the full record of a
findings-producing review or audit — the prompt, the verdict, and one
structured `FINDING` line per finding — beside the one-line `REVIEW`
attestation below, which stays the journal's record. A UI story's
**before/after evidence pair** lives beside it in
`.process-work/reviews/<slug>/` (DoD D8): screenshots per viewport, theme
and state, which the review bundle lists and the owner digest points at. A
change without a plan keeps its pair under `reviews/<branch-leaf>/`. The
pairs are committed: the D8 arm of `review-gate`, the digest and the tower
read them from git trees by blob, never from a work tree. Format, publication to
GitHub Issues, and the gate binding are in the `github-issues` module doc;
without that module the reports are simply working memory.

Create a new report with `python scripts/process/form.py report new --work
W --reviewer NAME --model MODEL --bundle FILE`. Use the plain work id or
an exact plan slug, the bundle's literal `--round` when supplied, and
`--plan-review` for the plan phase. With an older bundle you can pass the
full `--base` and `--head` SHAs explicitly. Put findings and observations
before the final `## Acceptance` section. Add evidence with `form.py evidence
add --report R --ac ID --test PATH::TEST`, or use `--struck` or
`--unproven` in place of `--test`. Set the verdict with
`form.py report verdict --report R pass` or `block`, then run attest with
the report in `--with`. Use `form.py check --report R` to check form or
attest's `--dry-run` to evaluate the review without writing the journal.
Unmarked reports retain their existing formats. With the git-hooks module,
`form-check` validates the staged bytes of new or changed plans and reports.

`reviews/` versions only reports (`*.md`) and UI evidence (images). What a
review run generates beside them — `*.log`, `*.jsonl`, `*.json`, `*.txt`,
`*.gz`, `*.patch`, `*.diff`, and the `*.bundle.md` input — is ignored
(`.process-work/.gitignore`), at any depth under `reviews/`; a report or an
image never is, and `ui-fixture.json` in evidence directories neither (the
stress-fixture manifest the D8 gate reads). A generated file committed before that rule stays tracked
until it is taken out of the index once (`git rm -r --cached` on those
files); the reports and images stay.

## Review attestations

The `review` gate reads `REVIEW` lines from the journal — one per review, the
structured record of how independent the review actually was (see
`verification-independence.md`). Fields, space-separated `key=value` in any
order, values without spaces:

```
REVIEW work=42 tier=2 reviewer=fresh-agent model=claude-opus-5 independence=bundle,non-implementing verdict=pass round=1
```

A REVIEW names the range it reviewed with `base` and `head`. **Write the
line with `scripts/process/attest.py`** (`--bundle <bundle file>` or
`--base/--head`): it checks both commits exist and that a full round's base
is the head's fork point, validates the grammar and appends to the branch's
shard of today. A Tier 2+ pass also shows its evidence there — the review
report with one test per acceptance criterion, the gate-code refute, the
cross-model run or its reason (`verification-independence.md`, "Evidence at
the writer"). Never type the SHAs (observed on one deployment: 15 of 16
typed integrity values matched no commit):

```
REVIEW work=42 tier=2 reviewer=fresh-agent model=claude-opus-5 independence=bundle,non-implementing verdict=pass round=1 base=<git-sha> head=<git-sha>
```

| field | meaning |
|---|---|
| `work` | attribution: the issue number, or the archived plan's slug it reviews; a plan review is written `<id>-plan` — `attest.py --plan-review` appends `-plan`, so pass the plain id |
| `tier` | the reviewed change's tier (0–3) |
| `reviewer` | an id for the reviewing process (presence gated; truthfulness attested) |
| `model` | concrete reviewing model id (e.g. `claude-opus-5`, `gpt-6-astra`); `independence` records the relation to the implementer (`attest.py` compares plan-review classes via `review_evidence.ranks`; legacy family slugs remain readable) |
| `independence` | comma set ⊆ `bundle,non-implementing,cross-model,single-family` |
| `verdict` | `pass` \| `block` |
| `round` | the highest blocked round already recorded for this `work` + 1, gaps included (#397) (further reviewers of the round that just blocked attest that round) — counted by `attest.py`, not claimed: a re-check after a pass or a rebase keeps the round; plan reviews count apart as `work=<id>-plan` |
| `base` | the head's fork point from the integration branch (with `head`; optional only on older, headless records) |
| `head` | the reviewed branch head — code after it is unreviewed |

The journal only grows, and `.process-work/journal/.gitattributes` sets
`*.md merge=union` so concurrent branch appends merge without conflicts.

**Companion lines:**
- `ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sibling sites> — <path>::<test>`
  (or `sites: none — <reason>` for non-code blocks), journal or plan: required
  for blocked code rounds and after 3 fix commits on one file; prefer generating
  via `scripts/process/red_evidence.py` (supports pytest directly or `--junit`
  for other runners).
- `REPLAN work=<id> round=<r>: increment|rebuild — <why>` (plan only): required
  from the second blocked code round on (`rebuild` requires a fresh plan review).
- Either duty accepts `skipped replan|class-test work=<id>: <reason>` in the
  plan or journal.
- `REVIEW-EXCEPTION work=<id> round=<n>: <reason> …`: written by
  `attest.py --exception` on owner overrides.

Quote literal examples inside clean fenced blocks (` ``` ` / `~~~` closed on
their own line; nest with a longer outer fence) — ambiguous or unclosed fences
that swallow `tier:`, `issue:`, `review-waived:`, `REVIEW`, or `DECISION NEEDED`
are hard findings. Partial artifact metadata (`base`/`head`) is malformed.

## Parallel efforts

For an opt-in package with enforced part bindings, file ownership and separate
landings, see [Umbrella packages](umbrella.md).

- **Execution is parallel and contention-free:** one branch/worktree per effort,
  with branch-sharded state/plans/journal so concurrent runs never collide.
- **Integration is serialized:** fast-forward-only (fetch -> rebase -> gate ->
  merge -> push) so every merge passes gates against latest main.
- **Never two efforts on one owner:** declare *phase-of* or *supersede*
  (mandatory rule 4) instead of racing on the same behavior.

**Several plans, one release (optional pattern, no tooling).** Use it when a
goal or deadline spans a few largely independent topics; tightly coupled
features keep sequential cuts.
- **Umbrella plan.** One plan holds the table of plans, the file ownership,
  the interfaces between the plans and the merge order. A file outside a
  plan's list goes through the lead before anyone edits it.
- **Each plan as usual.** Each plan has its own branch, tier, plan review,
  refute and code review. Questions about the interfaces go to the lead, who
  answers them in the umbrella plan. Owner questions are asked in one round
  for all plans.
- **Round cap.** Set the rule up front: a plan that is not ready at the cap
  rolls to the next release, and the others ship without it. Interfaces are
  built so a missing plan leaves only an inert hook.
- **Integration.** Merge in the agreed order, run one integration review on
  the merged state, then the full suite. One owner approval covers the
  release.

Not gate-protected across parallel efforts until merge: duplicate Story IDs
(renumber on rebase), conflicting `PRODUCT.md` goals (caught in review), and
simultaneous campaign parent issue creation (`publish_review.sh`).

## Retention — growth is unbounded by design

Journals, archived plans, and review reports accumulate; history is cheap.
Prune routine residue via `scripts/process/tidy.py` (report; `--apply` executes
safe cleanup: merged remote branches, finished spec dirs, old archived plans,
old journal shards folded by `scripts/process/compact_journal.py` into monthly
`journal/archive/YYYY-MM.md` keeping `REVIEW`/`SIZE`/`COST`/`GRADE` records,
superseded reports of closed work, template-delta leftovers, and clean merged
worktrees). Decision records are never pruned; stale active plans and quiet
open issues are listed for the owner.
