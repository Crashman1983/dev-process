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
  then does not require it and names it. A bare `AC-<id>` is always this
  plan's own criterion — prose cannot tell a citation from an own criterion
  with its origin (#287).
- From the first push, each criterion names its planned test in the review
  report's own grammar: `AC-<id>: <path>::<test>` (the test may not exist
  yet) or `AC-<id>: struck — <reason>` — attest knows no other proof. Owed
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

**Plans have exactly one home.** Every presence guarantee downstream (review
attestation, archive ritual, issue-before-code) keys on `.process-work/plans/`
— a plan written anywhere else silently escapes all of them. This matters with
topic-triggered third-party skills (brainstorming/planning assistants with
their own file conventions): a skill may help *inside* a phase, but the
artifact lands in the plan home (or `specs/` on the Spec Kit path), nowhere
else. The `review` gate enforces the loud half of this: a `tier: 2+`
declaration outside the sanctioned homes is a hard failure.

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
decision, never a silent one (the `speckit` gate enforces this).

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
and state, which the review bundle lists and the owner digest points at. Format, publication to
GitHub Issues, and the gate binding are in the `github-issues` module doc;
without that module the reports are simply working memory.

`reviews/` versions only reports (`*.md`) and UI evidence (images). What a
review run generates beside them — `*.log`, `*.jsonl`, `*.json`, `*.txt`,
`*.gz`, `*.patch`, `*.diff`, and the `*.bundle.md` input — is ignored
(`.process-work/.gitignore`), at any depth under `reviews/`; a report or an
image never is. A generated file committed before that rule stays tracked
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
| `work` | attribution: the issue number, or the archived plan's slug it reviews |
| `tier` | the reviewed change's tier (0–3) |
| `reviewer` | an id for the reviewing process (presence gated; truthfulness attested) |
| `model` | concrete reviewing model id (e.g. `claude-opus-5`, `gpt-6-astra`); `independence` records the relation to the implementer (`attest.py` compares plan-review classes via `review_evidence.ranks`; legacy family slugs remain readable) |
| `independence` | comma set ⊆ `bundle,non-implementing,cross-model,single-family` |
| `verdict` | `pass` \| `block` |
| `round` | the highest blocked round already recorded for this `work` + 1, gaps included (#397) (further reviewers of the round that just blocked attest that round) — counted by `attest.py`, not claimed: a re-check after a pass or a rebase keeps the round; plan reviews count apart as `work=<id>-plan` |
| `base` | the head's fork point from the integration branch (with `head`; optional only on older, headless records) |
| `head` | the reviewed branch head — code after it is unreviewed |
| `diff`, `mode` | legacy, written until v2.53: a digest of `base...head` and `full`/`delta` — read and ignored |

The journal only grows, and `.process-work/journal/.gitattributes` says so to git (`*.md merge=union`): two branches that append to the same file merge by keeping both sides' lines — no conflict in the merge train. It is scoped to the journal directory; a project's own root `.gitattributes` is untouched.

Companion lines. `ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sibling sites> — <path>::<test>` (journal or plan): each blocking round's fix names its cause, the other places the same defect can live, and the class test that went red before the fix — or `ROOT-CAUSE work=<id> round=<r>: <cause> — sites: none — <reason>` for a round without a code defect (a refuted block, bookkeeping). Everything after the `sites:` segment is the test list, read as a report's `AC-<id>:` line is (a title may hold ` — ` itself); the older form `<cause> — <the test>` still names a cause. `attest.py` notes a missing cause before the next round (the fixing session checks it with `--dry-run`); the required-records table makes it a refusal of a Tier 2+ pass: after three fix commits on one file in the reviewed range a `ROOT-CAUSE` line of the work (`root-cause`, #282), and for every blocked code round the branch adds one in the `sites:` form whose test stands at head in a declared test file — named exactly or by the unique end of a tracked path, so a pytest id relative to `backend/` counts (`class-test`, v2.77). `red_evidence.py --cause … --sites …` writes that line from a measured run — the test names and exit codes come from the run, cause and sites are the only free text; pytest is measured directly, any other runner (vitest, jest, XCTest) through the JUnit XML it writes (`--junit PATH`, a test case's `file` attribute naming the file where the runner writes one). `REPLAN work=<id> round=<r>: increment|rebuild — <why>` (the plan only): from the second blocked code round on, each one records mandatory rule 4's call before its fix (`replan`, v2.77); a `rebuild` takes a new plan review. A blocked round counts when its `REVIEW … verdict=block` line, in the worktree as the round counter reads it, is absent from the record files at the fork point — compared by line content, wherever the line went; a `ROOT-CAUSE` or skip line in the journal counts the same way, only when the branch adds it. Either duty takes a reasoned `skipped replan|class-test work=<id>: <reason>` instead, in the plan or the journal. `REVIEW-EXCEPTION work=<id> round=<n>: <reason> …`: written by `attest.py --exception` when the owner overrides a rule — countable, never silent.

A `REVIEW` inside a ```-fenced block is a quotation and is ignored (quote
literal examples only there). A fence opens on a line that starts, after any
indentation, with ` ``` ` or `~~~`, and closes on the next line that starts
with a run of its character at least as long. Where CommonMark's rule — a
closing fence carries nothing else on its line, so ` ```python ` inside a
` ```md ` example closes nothing — would read any line of a journal shard, a
plan or a spec document differently, that is a hard finding: make each fence
close on a line of its own, and nest with a longer outer fence. A fence still
open at the end of a journal shard or an active plan that swallows a `tier:`,
`issue:`, `review-waived:`, `REVIEW` or `DECISION NEEDED` line is a hard
finding too (a note in the archive). Grammar and the independence arithmetic the gate
enforces on a `pass` are in `verification-independence.md`.

A record carries none of `base`/`head`/`diff`, or all three; partial
artifact metadata is malformed.

## Parallel efforts

The process runs several efforts at once cleanly, and the split between what is
parallel and what is serialized is deliberate:

- **Execution is parallel and contention-free.** One feature branch or worktree per
  effort (the isolation invariant in `commits.md`), and all working memory is sharded
  per effort — state per branch, plans per feature, journal per branch. Two efforts in
  flight never write the same file, so nothing conflicts *while they run*.
- **Integration is serialized, by design.** Merging is fast-forward-only
  (fetch → rebase → gate → merge → push), one branch at a time. When another effort
  merges first, rebase onto the moved main and re-run the gates before merging. That
  rebase-and-re-gate is the friction — and it is the price of a linear history in which
  **every merge passed the gates against the actual latest main, not merely in
  isolation**. It is not a defect to remove; it is the guarantee.
- **Never two efforts on one owner.** Two efforts on the same behavior must declare
  *phase-of* or *supersede* (mandatory rule 4), never race — that is the one kind of
  parallelism the process forbids, because it produces conflicting accretion no merge
  can reconcile.

**What is *not* gate-protected across parallel efforts — know these.** The
sharding above prevents file conflicts; it does not prevent semantic collisions
on shared single-source-of-truth artifacts. These serialize only through
ordinary git merge + the ff-only re-gate, and a gate catches each only *after*
both efforts land:
- **Story-ID space.** Two efforts can both claim `STORY-0042` off the same base;
  the duplicate-id check fails at the *second* merge, forcing a manual renumber.
  Reserve ids up front, or let the second effort renumber on rebase.
- **`PRODUCT.md` coherence.** Git auto-merges edits to different lines, so one
  effort adding a Goal and another adding a contradicting Non-goal merge clean
  with no gate noticing the incoherence — only the review's product-frame
  questions can. Coordinate frame edits, or review the merged frame.
- **Campaign parent issues.** Two agents publishing a report near-simultaneously
  both see "no parent yet" and each create one (`publish_review.sh` is
  best-effort, network, not race-safe); the offline gate flags the split only
  after both reports coexist. Create the campaign parent first, then publish.

## Retention — growth is unbounded by design

Nothing here expires automatically: journals, archived plans, review reports
and branch state files accumulate, and the gates stay fast well past a
thousand files — history is cheap, and `git log` is the reader. When the
volume itself starts to bother you (searching, cloning), prune by age as an
ordinary change: delete or move journal shards and archived plans older than
what you still reference, in a commit that says so. `scripts/process/compact_journal.py`
does the routine form of it: shards older than N weeks (default 8) are folded
into a monthly `journal/archive/YYYY-MM.md` that keeps exactly the machine-read
records (`REVIEW`, `SIZE`, `COST`, `GRADE`) verbatim — the gates glob the archive
like any shard — and drops the prose, which git still holds. Dry run by
default, `--apply` writes. Decision records are never pruned (they are not
working memory at all). Review reports (the audit trail the review gate's
waivers point at) go only by one rule, owned by `tidy.py`
(`old_review_reports`), failing closed: a top-level report whose header
names exactly one work (`work:`, else `review:` — a file name never
decides), of closed work (latest journal `REVIEW` verdict pass, and no
active plan, `specs/*/plan.md` or spec.md references or mentions it —
issues by number, whatever repository), whose file name no open work
reaches, not that work's newest report, older than the
window, without a `campaign:` header, named by no plan, archived plan or
journal shard, and tracked with its working bytes equal to HEAD's blob
(`git rm`, never a plain delete). A headerless report is kept. Evidence directories
(`reviews/<slug>/`) stay. Deletion by commit shrinks the checkout and what
each gate run reads; history keeps the rest.

Residue accrues where removal depends on remembering, so the pruning has
one owner: `scripts/process/tidy.py` reports every kind of residue with the
command that removes it — merged remote branches, finished spec
directories, old archived plans, old journal shards (folded, records kept),
superseded review reports of closed work (the rule above), a leftover template-delta directory, worktrees of merged branches (kept,
with the reason, while they hold uncommitted, untracked or ignored-but-not-
regenerable files, a nested worktree, a live session or a lock) — and
`--apply` executes the safe part.
Active plans past the window and quiet open issues are only listed: they
are the owner's call. The weekly digest carries the same report, so the
numbers are seen before they are felt.
