# Risk Tiers

Scope — not code volume — sets the tier. A change that another component, contract, persisted schema, or auth boundary **depends on** is Tier 2+ even with a tiny diff. Being merely user-*visible* is not itself Tier 2: a self-contained behavior change nothing else builds on (a new flag, a one-function fix) is Tier 1.

| Tier | Scope | Route |
|---|---|---|
| **Tier 0** | No observable behavior change: docs, formatting, comments, inert assets, or a trivial mechanical single-file edit (typo, comment/log wording) | No-behavior: commit directly (no plan/review cycle; the branching rules in `commits.md` still apply; images and notes are a quiet range, `testing.md` "Inert changes"). Trivial mechanical edit: Quick flow — state goal + touched files + risk, then edit |
| **Tier 1** | Any small, self-contained observable behavior change (even in a single file/function) that does not alter a contract, persistence, auth, or another component. A new flag on an existing command, a bug fix in one function, a copy string with logic — user-*facing* but not user-*depended-upon* | Quick flow + a test |
| **Tier 2** | Changes behavior that another component, tool, or persisted state **depends on**: an interface/contract, a schema, a cross-component effect | Plan → execute → review before merge |
| **Tier 3** | Auth, persistence/migrations, security surface, or multi-repo contract | Plan + upfront design + review + (where configured) second-opinion review |

**Floor, not ceiling:** a label or convention may raise a tier; it never lowers the derived tier. Below the derived tier only with a one-line written justification.

**The tier attaches to the change, not to the effort's title.** A slice that merges in stages carries a tier *per stage*: a behaviour-neutral extraction stage whose proof is mechanical (a protected test set unchanged and green on every commit) derives Tier 2 — fresh bundle review, no cross-model/adversarial program — even when the slice's behaviour-changing stage is Tier 3. Paying the Tier 3 ritual twice because both stages share a heading is spend without risk behind it; the stage that changes behaviour pays it once. The one-line justification duty above covers the split: the stage plan names its own tier and why.

**Recognizing your tier.** The categories above only help if you can see your task in them. Ask, of the concrete change:

- Does it **read or write persistence** (a database, a file, a durable store)?
- Does **untrusted or user-controlled input leave the process** — a redirect, rendered markup, a query, a subprocess, a file path?
- Does it touch **auth**, an **interface/contract** other code depends on, or **more than one surface**?
- Could it **lose or corrupt data**, or is it a **repeated change to the same owner** (see mandatory rule 4)?

A yes to any of these lifts the change to **Tier 2+ regardless of diff size** — a ten-line redirect that reads a stored URL is Tier 2, not Tier 0. When in doubt, answer these questions for the concrete change: a yes lifts it, a no keeps it where its scope puts it. Size and importance are no reasons to tier up — a large change is split, not promoted; an unneeded Tier 3 costs a cross-model review, a refute and every round after them, and downstream that cost, not escaped defects, became the bottleneck.

**Hardening behind an intact guard.** One exception, and only when Tier 3 follows from the security surface alone — a change that also touches auth, persistence/migrations or a contract across repository boundaries stays Tier 3. A hardening that does not touch a boundary at its only enforcement point, behind a guard that stays in force independently of this diff, may then be Tier 2 instead of Tier 3 when (1) the tier claim runs the consumer search over the changed place (its callers, its routes) and names, for each path, the guard that stays in force, with its place (`file:line`) — where the changed place is the only check for even one path, the change is Tier 3; (2) two tests prove it: a unit test of the hardened check alone that is red against the previous version, and a test showing that the surviving guard blocks the attack without the hardening, on each path the consumer search names; and (3) the hardening lands at the boundary's owner, not as an added wrapper — a second change to the same check needs the decision of mandatory rule 4. Excluded — Tier 3 as before — are any change at a boundary's only enforcement point, a tightening included; a change to what reaches the only content check (its enumeration, resolution or decoding); a loosened or removed security control, one of two included and a parameter included; any change to gate code or its configuration (`scripts/process/`); and template updates that migrate enforcement (`## Template updates`). A change under this exception never goes below Tier 2, not even with the one-line written justification above; for the security surface, this exception is the only way below Tier 3; and it never lowers a tier that a label or the owner set.

**Verification scales too.** The tier sets not just *how much* review but *how independent* it must be (`verification-independence.md`): Tier 0–1 an in-context self-check; Tier 2 a fresh process reviewing a read-only bundle, not the producing context; Tier 3 additionally cross-model (where a second family is available) plus adversarial review. How hard the change is attacked — a refute, a fresh agent that tries to break it — scales with it too; `refute.md` owns that table. Production (plan, execute) needs no independence — warm in an interactive session, handed over through the committed plan by the dispatch chain (`verification-independence.md`, "Production needs no independence"); independence is spent on verification.

## Parceling, UI changes and Tier-2-Light

- **Pure presentation / auto-escaped UI is Tier 1.** In the question above, *untrusted input leaving as rendered markup* refers to raw or unsanitized sinks (`innerHTML`, `dangerouslySetInnerHTML`, `v-html`, unvalidated `href`/redirect URLs, template injection) — **not** ordinary auto-escaped framework rendering (React, Vue, Svelte, SwiftUI). Styling, layout, responsive adjustments, copy, animations and local component state within **one** parcel — touching no raw HTML/URL sink, no auth, no API/persistence contract and no breaking shared-component export — are **Tier 1** (Quick flow + test).
- **Shared UI primitives & design tokens are Tier 2, not Tier 3.** Design tokens, theme variables, base UI primitives (`Button`, `Card`, `Input`, `Dialog`) and the app shell are depended on by other screens (Tier 2), but do not touch auth, persistence or security boundaries — they require one fresh Tier 2 bundle review, not a Tier 3 cross-model/refute program.
- **Peel the risk.** When a larger effort mixes a small high-risk core (auth flow, persistence schema, raw-HTML renderer) with broad low-risk presentation work, split the high-risk core into its own tiny Tier 2/3 parcel and execute the remaining screens as independent Tier 1 parcels. Projects may declare named `"parcels": {"<name>": ["<glob>", ...]}` in `docs/process/testing.local.json`; `make_review_bundle.py` lists touched parcels and advises splitting when a branch spans more than two.
- **Tier-2-Light (single-parcel fast track).** A small, self-contained Tier 2 change confined to a single parcel (≤ ~200 production lines, no persistence/migration, no auth or security surface, no concurrency, no gate code) may skip the separate upfront plan review by recording `skipped plan-review work=<id>-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers` in the plan itself (`journal-state-plans.md`) and proceed directly to Execute and its single independent Tier 2 code review (`dispatch.py chain` recognizes this line strictly for Tier 2 plans without gate code, `REPLAN … rebuild`, or a standing `-plan` block — never for Tier 3+).

**Tier 2 code evidence.** Product code with a known gate-code status of false can
use a fresh independent report and the exact reviewed tree's local, unscoped
merge-suite certificate. Record the certificate with
`test_select.py run --class merge --certify` at the reviewed head. Include visible
`work: <id>`, `review: pass` (or `verdict: pass`) and
`artifact: base=<sha> head=<sha>` headers followed by a substantive observation.
Tier 3, gate code, unknown gate status and cases without qualifying light evidence
use the full acceptance trace. See verification-independence.md, “Evidence at the writer.”

## Frontend lane

An opted-in project can use a provisional Tier 1 try-out stub for a change
within its committed frontend boundary, including shared primitives and design
tokens. The lane also covers views of data the backend already delivers and
the viewer is authorized to see. The pinned diff decides eligibility. Changes
to the API contract, dependencies, authorization or other declared exclusions
take their ordinary tier.

If the lane refuses the change or the fast review blocks, classify the full
change again before archiving the stub or publishing a worker review-pass.
Complete the plan and reviews owed by that tier. See [the workflow](workflow.md#frontend-try-out).

## Template updates

A pure template update uses computed provenance instead of another review of
released template code. `uv run --script scripts/process/template_verify.py --base <integration-base>`
re-renders both pinned releases with the recorded answers. It compares the
old project files too: deleting a local duty during an update is project delta,
even when the result is identical to the new release.

- **Pure update:** gates and project tests must pass; no REVIEW is needed for
  release-identical files. Mark its plan `template-update: true`. This is an
  opt-in to verification, not a waiver; the gate recomputes the evidence.
- **Project delta:** one independent Tier 2 reviewer covers that delta, with
  a REVIEW of the update range; no panel. Local files, owned
  files, hooks, Makefiles, deleted or edited tests and conflict resolutions
  stay project work. Answer changes stay project delta too.
- **Enforcement migration:** the project's own change to gate code or its
  configuration stays Tier 3 — a gate file that differs from the release
  (helpers can change enforcement transitively, so anything in
  `scripts/process/` counts). Gate code exactly as released is no
  migration: the release was reviewed and refuted upstream, and the
  acknowledgment covers its behavior notes (downstream, every release made
  every update a Tier 3 review of code no project line had touched).
  An update that drops the project's own change to a gate file back to
  the exact new release is no migration either (since v2.117): the tip is
  the released code. It needs a concrete successor in the release, the
  recorded answers unchanged and no owned or reserved path; the file
  stays project delta, so a Tier 2 review of the update range covers it.
  Deleting a project-only gate file, or keeping the own change, stays
  Tier 3.

The owner or steward acknowledges the release behavior notes with
`uv run --script scripts/process/template_verify.py --base <integration-base> --ack <owner>`; commit
the generated acknowledgment. This attests a decision, not file coverage; it
carries across main moves that leave the update alone (`releases.md`).
A missing render, changed source, mutable HEAD pin or mismatched file cannot
use the exemption. `releases.md` gives the update sequence.
