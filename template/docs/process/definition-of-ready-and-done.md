# Definition of Ready & Definition of Done

Two **binding** checklists, each tied to a transition of a single unit of work
(an issue or a story):

- the **Definition of Ready (DoR)** gates *starting* work on it (the
  `Proposed → Ready` step);
- the **Definition of Done (DoD)** gates *finishing* it (the review/merge gate —
  closing the issue is the record).

This is per-work-item readiness and doneness. It is **not** the one-time
project-onboarding readiness (baseline committed, enforcement wired — CI or hooks, `PRODUCT.md`
onboarded) — that lives in `start-here.md` under "Definition of ready (project
onboarding)".

This document is the single visible **owner of the work-item checklists**.
Enforcement is delegated to the mechanisms named in each row — it does not add a
second gate. The tools that evaluate a row differ per harness and per installed
module; the checklist items do not. Where a named mechanism's module is not
installed, the item is carried by review judgment instead.

A **stack guide** is a project document that sharpens a row for its stack —
which viewports and states D8 needs, where R5's contract paths live, which
evidence D7 accepts. It never weakens a row. The project names its stack guides
in `review.local.md` in `docs/process/`, which every review reads, so this file stays
the template's and a project does not have to own it.

## Bindingness

Both are **always evaluated** at their gate, and **followed by default**. Every
item is either **met** or carries a **documented, justified deviation** a
reviewer can trace:

- a **DoR** deviation is recorded on the issue — a `## Deviations` heading in the
  issue **body**, where a reviewer finds it next to the acceptance criteria;
- a **DoD** deviation is named in the merging commit body / PR, per mandatory
  rule 8 (a skipped gate or dropped scope is documented there). Write it in
  the plan (or spec plan) as one line per deviation, so the merge train can
  carry it — the train writes its merge commits itself and copies each line
  verbatim below the subject (`train.py plan` shows how many ride along):

  ```
  DoD-deviation: <item> — <why>                 the issue closes as usual
  DoD-deviation: open AC-3 — <why>              the plan's issue stays open
  DoD-deviation: open AC-3, AC-4 of #42 — <why> #42 stays open
  DoD-deviation: continues #42 — <why>          #42 stays open (more merges follow)
  ```

  Only `open AC-<id>` or `continues` directly after the marker keeps an issue
  open: the train then writes `Refs #N` instead of `Closes #N` for the issues
  named right after it (`of #N` / `#N`), or the plan's own issues when none
  is named. An issue mentioned later in the `<why>` is not held.

Silent skipping is not allowed. This mirrors how the process already treats a
plan's `Applicable constraints` (satisfied or explicitly not-applicable) and
decision obligations (adopted or a recorded follow-up).

## Definition of Ready — gate: `Proposed → Ready`

A unit of work is ready to be started when:

| # | Item | Evaluated by (owner) |
| - | ---- | -------------------- |
| R1 | Typed (bug / chore / feature / finding / epic) | review (the issue template asks for the type) |
| R2 | Acceptance stated in **EARS** (`When <trigger>, the system shall <response>`), decomposed to include the **negative, edge, authorization, and invalidation/cleanup** cases; an epic carries scope + invariants instead | the issue-hygiene view and review; decomposed at the tier's design step — an upfront brainstorm (Tier 3) or the plan (Tier 2) (`workflow.md`) |
| R3 | Linked to its epic/story and the applicable design / decision records / product frame | brainstorm & plan review — Tier 2+: a `REVIEW work=<id>-plan` pass before execute (`workflow.md`, Plan; mandatory rule 4) |
| R4 | Dependencies known (GitHub issue links / sub-issues), and no open blocker remains | the project board and issue links; else review |
| R5 | A change with a UI surface has inspected the existing shared components, tokens and layout/interaction patterns and recorded a **UI reuse map** once per affected platform before implementation: element → existing owner → compose / reuse / extend / new *with reason* → affected consumers and how they are verified. Where the surface has a **design contract** (the `design-contracts` module), the plan also names the **contract IDs** it implements or amends in its `## Design Contract Trace`, and each surface's `ui-check` block names its `rules` files; a value the contract does not carry is amended there *first*, with provenance, then built. "Not applicable" is a valid entry when there is no UI change — an unexamined copy is not, and an ID the contract does not define is not | the plan (or quick-flow note) and its review; the `design-contracts` gate fails on an undefined ID and notes a surface change without any; where a stack guide exists it is the detail owner and may sharpen this row, never weaken it |

Recognizing the tier (`risk-tiers.md`) is part of getting to Ready: it decides
how much of the cycle runs (mandatory rule 2), and a Tier 2+ item is not ready
until it is tracked by an issue (enforced by the `github-issues`
issue-before-code gate where installed).

### The EARS patterns

R2's `When <trigger>, the system shall <response>` is the event-driven form —
EARS has five, and picking the right one is what makes a criterion gradeable
instead of vague:

- **Ubiquitous** — `The system shall <response>` — an invariant with no
  trigger (always true).
- **Event-driven** — `When <trigger>, the system shall <response>` — the
  default for behavior.
- **State-driven** — `While <state>, the system shall <response>` — behavior
  bound to a mode or condition.
- **Unwanted behaviour** — `If <undesired condition>, then the system shall
  <response>` — the natural form for the **negative** cases R2 requires; a
  criterion set without an If/then is usually missing its failure story.
- **Optional feature** — `Where <feature is present>, the system shall
  <response>` — configuration-dependent behavior.

Complex criteria combine them (`While <state>, when <trigger>, …`). The gates
check only presence and form, never which pattern — choosing it is design work.

## Definition of Done — gate: review / merge

A change is done when:

| # | Item | Evaluated by (owner) |
| - | ---- | -------------------- |
| D1 | Every acceptance criterion has a passing test | feature-inventory entry (capability → tests, gate-checked) + **review** (`review-checklist.md`) |
| D2 | All **active** process gates are green | the gate runner (pre-push / CI) |
| D3 | **Affected docs updated** — module docs, decision records, API/contract, README; no stale references | **review** judgment; path validity by the doc-drift gate |
| D4 | Decision obligations reconciled (adopted, or deferred with a follow-up); a new significant decision is recorded before the code that assumes it | the core `decision-records` gate + review (mandatory rule 4) |
| D5 | Atomic, conventional commit(s); any skipped gate or dropped scope named in the commit | `commits.md` + review (mandatory rule 8) |
| D6 | Issue status set at each phase transition, and the issue closed with the commit ref on merge | the claim/lifecycle convention + review (`github-issues` module) |
| D7 | UI reuse decisions (R5) are traced to actual consumers: a changed shared owner is verified in its representative consumers and relevant states, no unexplained copy or local re-skin of a shared control remains, and the surface meets the **UI acceptance floor** (`review-checklist.md`, Surfaces) with browser evidence, not a token-lint alone | **review** (`review-checklist.md`); the stack guide, where one exists, names the evidence |
| D8 | A UI story carries its **before/after evidence pair**: screenshots of the touched surface per representative viewport and theme, BEFORE and AFTER, rendered from the declared stress fixture (`ui_fixture` in `testing.local.json`: synthetic data at real name lengths and volumes; `ui_evidence.py fixture --dir <dir>` writes the `ui-fixture.json` manifest beside the pair), under `.process-work/reviews/<slug>/` (named `before-`/`after-<story>-<viewport>-<theme>[-<state>].png`), linked from the review report. The implementer looks at the most revealing of these renders as soon as the intended state shows and corrects in scope; it is the final AFTER only if nothing changed since. The reviewer judges the AFTER picture **against the intent** (spec, four-state table, mockup where one exists) — and, where the surface has an accepted design contract, **against the sealed reference board** of each contract ID the plan cites, with the tests and snapshots citing those IDs — not only against the acceptance floor. Pixel baselines changed in the same diff are part of the evidence; a baseline byte-identical to another name proves nothing. **Any tier:** a change without a plan keeps its pair under `.process-work/reviews/<branch-leaf>/` (`fix/812-button-color` → `reviews/812-button-color/`). The only exception is a line `ui-check: n/a — <reason>` written in this push (in the plan, or in a commit message for a planless change); a byte-identical pair (nothing visible changed) counts only for a Tier 2+ plan, whose reviewer weighs it | **`review-gate` (`ui_evidence.py`, armed where `areas.ui` or a design contract declares UI)** — on the merge push, a UI change without a fresh pair (an after-image not in the base, a well-formed image, no void state) or a fresh `n/a` blocks; on other pushes it is a note. `uv run scripts/process/ui_evidence.py check` shows it for the branch. **review** — the bundle lists the pair, an INVISIBLE line for an identical pair, the USABILITY judging block (D9) with each pair's `@<id>`, every image the diff touches, and the governing contract; the owner sees every visible pair in the digest and the tower |
| D9 | A UI story's screenshots are **judged for usability, not only described**: every fresh AFTER (a new screen too, an identical pair too) gets a verdict against six keys — `purpose`, `primary`, `controls`, `volume`, `states`, `tasks` — the whole screen before the delta. At Tier 2+ the **code reviewer** writes it in the review report (`UX <key>: ok\|issue\|n/a — <reason>` per key, `SCREEN <rest> @<id>:` above `DELTA <rest> @<id>:` per pair, one `Usability: usable\|limited\|not usable — <reasons>`; `review-checklist.md`, Surfaces). At Tier 0–1 the implementer writes a commit line `usability: usable — <reasons>` at or after the last UI change. `limited` and `not usable` block; a steward's dated `DECISION <date> steward: usability-limited work=<id> after=<id7>,… — <reasons>` lets `limited` pass (owner grant), `not usable` never. Where the project opts in, a counting `LIVE-ACCEPT` supplies the Tier 2+ usability verdict and review vetoes still apply. | **`attest.py`** refuses a Tier 2+ code pass whose reports (riding or committed in the round) lack a well-formed block for the judged pairs, or carry `limited` (without the steward's line) or `not usable`. **`review-gate`** (`ui_evidence.py`, the D8 arm) reads the newest round's reports of each carried plan at the merge push — a missing, malformed or blocking verdict blocks, a note on other pushes; at Tier 0–1 the commit line. The bundle lists the judged pairs with the `@<id>` to write |

The **Review** phase (`workflow.md`, `review-checklist.md`) owns the DoD gate: it
does not pass unless each applicable item is met or a documented deviation is
present. A verified pure template update uses computed provenance and an
owner/steward acknowledgment instead of a new REVIEW (`risk-tiers.md`,
`releases.md`); the applicable Done items, gates and project tests still apply.

## Amending these checklists

The DoR and DoD are **living**. When a human expresses a new readiness or
completion expectation — even in passing, e.g. "before we start, X must be true"
or "at the end, Y must have happened" — treat it as an instruction to **update
the relevant checklist here** (add or change a DoR/DoD item), not as a one-off
for the current task. Propose the edit as part of the work, so the expectation is
enforced from then on for every unit of work. Removing or weakening an item is
itself a change that needs a stated reason.
