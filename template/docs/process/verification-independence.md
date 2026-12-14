# Verification Independence

A check is worth only as much as its context is independent of the work it
checks. An agent that grades or reviews its own output, in the same context
that produced it, inherits that context's framing and blind spots — it tends to
confirm rather than catch. Preventing that is the whole reason a review gate
exists, so the gate's value is bounded by how independent it actually is.

The process spends independence like a budget: production needs none,
verification runs independent, and the degree of independence scales with the
tier.

## Production needs no independence

Brainstorm, plan, and execute are production. They live on coherence — the plan
follows from the design, the code from the plan. Independence is not
manufactured here, but where the coherence lives depends on who drives:

- **An interactive session** that plans may continue into execute in the
  same session — warm, no re-priming. This is the one place "warm" applies.
- **The dispatch chain** (`dispatch.py chain`, `tower.md`) hands plan →
  execute over in a fresh session: the committed plan with its `##
  Decisions` ledger is the hand-over artifact, so a plan the next session
  cannot execute without the conversation is an incomplete plan.

Review is never warm, whoever drives (below). This section owns the
statement; the workflow and tier docs point here.

## Verification runs independent

Grading and review are verification. Their entire job is to see what production
could not, so independence is not overhead — it is the property that makes the
check mean anything. Scale it to the tier (`risk-tiers.md`):

- **Tier 0–1** — an in-context self-check is enough; the change is small and
  self-contained enough that a blind spot is cheap. Tier 1's Quick flow reviews
  its own work (a light pass over the checklist), it does not dispatch a fresh
  reviewer — the tier that first requires independence is Tier 2.
- **Tier 2** — a fresh, independent process reviews from a read-only bundle
  (the diff plus the plan and the rules), not from the producing context. The
  implementing agent does not certify its own work. A single model is
  acceptable.
- **Tier 3** — independence should cross the model family **where a second
  family is available**: two families' blind spots are uncorrelated, and a
  same-family check, however fresh its context, can still miss what its family
  systematically misses. Where only one family is available, do not fake it —
  declare the `single-family` limitation in the attestation (below); the
  recorded flag is the honest degradation the process uses for every other
  environment-dependent gate, and the gate accepts it as the explicit
  alternative to `cross-model`. Add adversarial verification (`refute.md`)
  and, where configured, a second-opinion review: independent reviewers try
  to *refute* the change rather than confirm it, and a majority refutation
  blocks the merge.

## The review bundle — the portable interface to any reviewer

The read-only bundle is the seam that makes independence *and* model diversity
practical: one self-contained markdown document that is the reviewer's complete
input. `scripts/process/make_review_bundle.py` assembles it — reviewer preamble,
the kernel block, the review checklist, the product frame, the plan(s) under
review — the plans the branch touches, active or archived (`--plan <slug>`
names them instead, archive included) — the diff against a base ref with the
list of its files (a binary shows as path and size), and the output grammar: the `REVIEW` line is
imported from `check_review.py` itself (that half cannot drift from the gate),
the `FINDING` line's owner is the github-issues report gate and its tokens are
pinned to that gate by a template test. Sources it cannot read are named in
place.

On a branch carrying several works, build the code-review bundle with
`--work <id>` and attest with the same id. When the report key is unique, the
bundle asks for that plan's acceptance criteria and usability lines and uses
the selected work's review round. A shared issue or de-dated slug keeps the
judging block grouped. For manual recovery, use `--work <full stem>` and take
only that plan's lines from the group.

An older mixed report may include a fresh, exact SCREEN or DELTA reference to
another plan with separate report keys. Only the selected plan's lines cover
its judged screenshots. A shared acceptance-criterion id or a re-rendered
foreign screen calls for a fresh report.
The ambiguity check compares criteria of the plans whose screens the report
names and the plans the reviewed range touches or claims by issue, including
claimed archives.

The acceptance record is written only on the owner's real words in this
session. Git proves which screens it covers and that it stands in a commit
of its own; git cannot prove that the owner said it.

A code-review bundle is refused before its gate preflight when the branch does
not merge cleanly into the integration ref (`check_review.integration_conflict`,
#379): the refusal names the conflicting paths and the fix — merge main, then
review. When the conflicting commits are shared with another branch the
reviewed one forked from later than from main, the refusal names that branch
as a suspect with both remedies (rebase it first if it is the parent); only a
parent named with `--base` is asserted, since a parent, a child and a backup
copy look the same in the graph. A check that cannot run says "could not check" with the base
SHA and never counts as clean. `dispatch.py start --phase review` and the
chain's pushed → review step ask the same question before a session starts;
a plan review (`--plan-review`) is not checked — it reads no code. When the
check cannot run, the bundle carries the note as a `**MERGE WARNING:**` line.

The checklist can be scoped to the diff (#281):
`docs/process/review-sections.local.json`, read at the base, maps path classes
to globs (`{"classes": {"ui": ["frontend/**"], …}, "sections": {"Surfaces":
["ui"], …}}`; a section key is the start of its `## ` heading). The bundle then
leaves out a mapped section whose classes the branch's paths do not reach, and
names what it left out. It keeps every section without the file, with a
malformed one, or when a path falls into no class — leaving out what a diff
may touch would be a silent gap.

Dispatching is harness-plumbing around that artifact — pick what exists:

    python scripts/process/make_review_bundle.py -o /tmp/bundle.md

- **Claude Code:** `claude -p --tools "" < /tmp/bundle.md` (a fresh process —
  not the implementing session; tools off, so the bundle is all it sees, which
  is what `bundle` attests; stdin, because an argv bundle hits the shell's
  argument limit).
- **Codex CLI:** `timeout 1800 codex exec "$(cat /tmp/bundle.md)" < /dev/null`
  (stdin closed: an open stdin left Codex waiting for input — downstream, two
  sessions hung about two hours each; the bound is `gtimeout` on macOS, or the
  harness's own deadline) — this is the cross-model
  path when the implementer was a Claude, and vice versa. A dispatched Codex
  review (`dispatch.py … --harness codex`, an installed and logged-in Codex
  CLI on the host) attests end to end: `dispatch.py handoff <branch>`
  verifies its result against the bundle and the Git artifact, writes the
  review report and runs attest.py in one step — `cross-model` only when the
  implementer's model is measured and of another family (`tower.md`, "Codex
  workers"). A review without `--harness` is routed to another family than
  the measured authors where one is set up (`tower.md`, "Review routing"); an
  agy review attests the same way under the same supervisor. Its residual: whoever runs attest.py by hand with a report of
  their own bypasses handoff — the process's threat model is accidents, not
  an attacker. Gate code reviewed `single-family` at Tier 2 needs a REFUTE in
  the plan (or `skipped refute`): the reviewer's own refute counts only
  cross-model.
- **An OpenAI-compatible model through opencode** (e.g. DeepSeek behind a
  hosted endpoint): `opencode run -m <provider>/<model> --variant high < /tmp/bundle.md`,
  run in the repository. Declare the model in `opencode.json` with
  `"reasoning": true, "tool_call": true`, or opencode treats it as a plain
  model: no effort levels, and thinking ran to the output limit without an
  answer (v2.76). Grant read access only — `read`, `grep`, `glob`, `list`
  and the reading git commands (`git diff*`, `git log*`, `git show*`,
  `git grep*`) — with `edit`, `webfetch` and every other shell command
  denied, so the review stays `non-implementing`. Deny redirects, pipes and
  chains too (`*>*`, `*<*`, `*|*`, `*;*`, `*&*`, `*$(*`, ``*`*``): a pattern
  matches the whole command line, so `git show*` alone let a reviewer write
  `git show … > <file>`.
- **Any chat model:** paste the bundle as the whole prompt.

**Give a reviewer the code, not only the diff, where the harness allows a
read-only repository.** Measured on the v2.76 cross-model review: from the
bundle alone, about one finding in six held — the rest concerned code outside
the diff's hunks the reviewer could not see. With read access, nine in ten
held, each naming the lines it read. Three brief rules carried that: read the
surrounding code before claiming anything about it; mark each finding
`verified=yes|no`; and give each run a scope — the files of its lens, other
files read only to check a claim, a defect met outside the scope one line
marked `scope=out`. The run's cost is its steps: each tool call resends the
growing context, so the scope bounds tokens and time alike.

The reviewer's independence flags follow from the dispatch, not from wishful
attestation: a fresh process over the bundle is `bundle,non-implementing`; add
`cross-model` only when the reviewing family really differs, else declare
`single-family` (the honest degradation above).

**Delta rounds.** After a failed round, `--since <head the last round
reviewed>` builds a bundle whose diff is only the fixes since that head, plus
the prior round's report from `.process-work/reviews/` (the newest one of
this work: a header `work:` equal to one of its issues — same repository — or
plan slugs; without a `work:` header, a file name or `review:` value naming
it as a whole word; issues first; never another item's) and the full-branch
stat — the reviewer re-reads what changed and what it was told, not the whole
branch again. The delta is a reading aid, at every tier: the bundle's
`REVIEW_ARTIFACT` line still names the whole branch (fork point and head), so
the verdict vouches for all of it. Pair this with batching: one fix pass and one
push per round, never a drip of per-finding commits that each re-pay the
push-time gates and tests.

**A fix after a pass** (v2.117, owner: "Prüfung bleibt, weniger Papierkram").
The fix still gets its review round; its report need not name every
criterion again. A header line `carries: <the passed report's path>` takes
the passed report's `AC-<n>` lines; the new report names what the fix
touched, and its own line wins. `attest.py` reads the carried lines from
that report's blob in the one attest commit that added the work's pass of
this tier and round (not an owner's exception), re-checks each named test
at the new head, and refuses the carry whole — every line named again —
when the carrying report has no `artifact:` line naming the attested range,
`carries:` names anything but one report under `.process-work/reviews/`,
or the fix changes what a test runs: a test file, a file under a test,
fixture or test-data folder or the carried tests' own folders, a runner or
CI configuration (`pyproject.toml`, `pytest.ini`, `tox.ini`, `noxfile.py`,
`Makefile`, `justfile`, `package.json`, `jest.config.*`, `vitest.config.*`,
`.mocharc*`, `karma.conf.*`, `playwright.config.*`, `.github/`, …) — or
when the plan or spec differs at all from the pass (a record appended or
an answer edited included). Struck
criteria are never carried. The carrying report rides alone; an earlier
review's report riding again unchanged supplies no lines: any report in
the tree of a commit that recorded a review of the work, whatever its
verdict or an owner's exception, at any path. Only a reviewer
that writes its own report can carry: the supervised Codex/Antigravity
report has no `carries:` field (v2.117).

**Tier 2 post-pass delta.** A reviewer from a different measured model family
can review `git diff P..H` when P is the reviewed head of the work's latest
committed verdict, a full-range Tier 2 pass. The same Tier 2 plan must identify
the work at P and H. The check considers its work aliases at both heads.
Count at most 50 added plus deleted lines from P. For
bookkeeping paths use the prior attestation's commit as the baseline. A
further edit after a delta pass requires a new full-range review.
Gate code, runners, CI or test configuration, including `.copier-answers.yml`
and `docs/process/testing.local.json`, plus binaries and gitlinks, require a
full round. A changed path directly named in a configured suite command,
including an explicit test file, also requires a full round. Use a full
round for inline interpreter code or when the runner paths cannot be read
from the command. A branch with gate-code changes requires a full round
even when its fix touches only product files. The same reviewer writes one substantive
pass report with visible `work: <id>`, `review: pass` (or `verdict: pass`)
and `artifact: base=<P> head=<H>` headers. Certify the merge suite at H with
`test_select.py run --class merge --certify`, then pass the report to
`attest.py --with <report> --base <P> --head <H> --commit` with the normal
work, model and independence flags. The ordinary REVIEW line binds P to H.
If a fact is missing, review the whole range from the integration fork.

**What each round judges.** This paragraph owns the rule; `/review` and the
bundle preamble carry it. Round 1 checks the tier first and stops on a
mismatch; then effects and counterexamples before the remaining duties. It
names every blocker, not the first — a blocker held back is a round. A delta round judges the fix diff and the open
findings, and re-checks the fixed failure class everywhere it can recur, not
only at the fixed spot (downstream, a fifth of the blockers were introduced
by the previous fix). Route older defects and residuals using [What happens with the findings](refute.md#what-happens-with-the-findings). Its `DELTA_TOUCHES` line lists the files
the delta changes. A delta round over gate or security code needs a
reviewer with tools — one that runs the changed code and its tests against
the old and the new head, not only reads the bundle: a fix there is where a
window or a sibling path opens unseen. If the fix changed a contract, the architecture or the
risk scope, the reviewer says so and asks for a full bundle instead of
judging the delta. Each blocker carries its `kind=` and its place `at=` on the FINDING line
(`knowledge-gap` when the author did not know something that already
existed; `requirement`, `implementation`, `test-gap`, `process`,
`environment` otherwise) — the count shows which part of the process the
blocks come from, and a `knowledge-gap` fix also writes the missing fact to
where it belongs (an inventory note, a registry story, a decision record,
the architecture doc), so the next author finds it. A plan review's report
carries `phase: plan` in its header; a report carries the `round: <n>` the
bundle names, when it names one (it leaves the header out rather than guess), so findings count per round. (Until v2.53 a Tier 3 delta needed an anchoring full
round and a containment check of its files; both are gone — the verdict
binds the whole branch either way, and the machinery that judged a delta's
reach was a source of defects of its own.)

**What blocks, and when the rounds stop.** **BLOCKER** is a regression, a
false green, a false certificate, data loss, or a missed core goal. A finding
must score at least 80 to block. **MAJOR** is another defect introduced by the
change. Fix it in scope or record it as a residual. It cannot alone justify
another round. **MINOR** covers pre-existing gaps the change leaves in place,
rare edge cases and wrong counts. Record them as residuals. **NIT** is
wording.

A blocking finding names the input or state, the path through the change and
the wrong outcome. Before attesting a block, a fresh process checks them
against the strongest contrary evidence in the bundle. Score 0 when
disproved, 25 when evidence is missing (name it), 50 when real but minor or
rare, 75 when verified and reachable, and 100 when confirmed; a challenge
alone lowers no substantiated score. A measured old/new
difference scores 100. The scorer can refute the measurement. Apply the same threshold to plan
reviews and second-family verdicts. Route pre-existing findings through
refute.md's “What happens with the findings.”

A plan for a static or structural guard (AST pin,
import ban, writer inventory) names the bypass classes it closes as a
closed list: a finding outside that list without a reachable production path in the
diff, or a failure scenario that rests only on a hypothetical future edit
("a future writer could …"), is a residual (`minor`), never a block. From the
second blocked
round of the work the fix session — a fresh one, on the model the policy
names for the tier's plan phase — decides *increment vs. rebuild the owning
layer* and records it in the plan before the next round as
`REPLAN work=<id> round=<r>: increment|rebuild — <reason>`, one line for
every blocked round after the first (mandatory rule 4; `attest.py` asks for
them); a `rebuild` gets a new plan review before the code changes. That is
not an owner question. At the code-review cap of three blocking rounds the owner
decides once — merge with named residuals, cut scope, or rebuild — and the
decision covers the rest of the work: record it as
`DECISION <YYYY-MM-DD> owner: round-cap work=<id> …` in the plan or journal
(`attest.py` and `check_review.py` refuse a further round without it or an
explicit `--exception`), and go back to the owner on a later round only when
the decision's premise no longer holds (downstream: one feature, eight
rounds, six owner decisions, and the rebuild came after round four). Every
prior blocking round of a plan review is attested in the journal before a
later plan-review pass can claim `round >= 2`.
A project's `review.local.md` may tighten the code-review cap. Keep the
score threshold and the single owner decision at the cap.

**Plan review cap.** Two independent, committed `phase=plan` blocks on
distinct reviewed heads of the same unambiguous active Tier 2 or Tier 3
plan cap its first review phase. Both heads must belong to the incoming
range and share the recorded fork. A later verdict, a legacy block for
the plan, an earlier phase at the integration base, a rebuild or uncertain
provenance uses the ordinary plan-review path. Update the installed
readers on gate, train and worker checkouts before writing `phase=plan`.
Older lines retain their standing verdicts.

The steward records the block using the reviewed range and report, closes
the reviewer session and requeues the plan phase on the same branch
(`dispatch.py handoff <branch>` for supervised Codex and
`dispatch.py start --phase plan --issue <id> --track <track> --branch <branch> --tier <tier> --brief <findings>`
for the revision). A blocked report alone queues nothing. The planner
revises the plan, records remaining risks under `## Residuals`, commits
and reports `planned`. After a qualifying pair, the normal plan gates
can queue execute without an owner decision. The cap clears only the
qualifying plan blocks. Boarding and integration still require the
ordinary code review and testing evidence.

## Bind the verdict to the reviewed range

Independence is incomplete if the branch can change after review without
invalidating the verdict. For a full round the bundle names the head's
integration fork and the reviewed head:

    REVIEW_ARTIFACT base=<git-sha> head=<git-sha>

`attest.py --bundle` writes both onto the `REVIEW` line — never typed by hand.
A full round's `base` must be the head's unique fork point from the integration
branch.

**What counts as reviewed is content, not history.** Using git 2.38+
(`merge-tree --write-tree`), the gate merges the integration branch with every
clearing review's head carried by the tip: files matching that merge stay
reviewed across clean rebases/merges of main; code committed after the reviewed
head, conflict resolutions, or any git failure marks the review stale. For a
plan file (`attest --with`, `check_review.records_only`), only process records
(`REFUTE`, `ROOT-CAUSE`, `REPLAN`, `REVIEW`, dated `DECISION`) appended as a
trailing paragraph, an in-place answered `DECISION NEEDED`, or a clean `git mv`
into `plans/archive/` stay bookkeeping-only; any other edit invalidates the
review. Unmerged records whose `base` is not their head's fork point clear
nothing (and become a note once superseded by a valid full round).

## Independence is attested, not assumed

The one step that is supposed to be independent is easy to run in the wrong
context by accident. So the review records how it ran — bundle-only, by a
non-implementing process, and (at Tier 3) cross-model — as part of its result.
A `pass` that cannot make those claims does not clear the tier — the gate
blocks it. This makes the independence claim explicit and reviewable rather
than assumed.

The record is a structured `REVIEW` line in the journal, one per review:

```
REVIEW work=42 tier=2 reviewer=fresh-agent model=claude-opus-5 independence=bundle,non-implementing verdict=pass round=1
```

A record written by `scripts/process/attest.py` additionally carries `base`
and `head`, the reviewed range from the bundle's `REVIEW_ARTIFACT` line; the
exact grammar is in `journal-state-plans.md`.

`independence` is a comma set drawn from `bundle,non-implementing,cross-model,
single-family`; `single-family` is the explicit honesty flag for "only one
model family was available — I did not fake cross-model". Grammar and fields
are documented with the other working-memory records in
`journal-state-plans.md`.

The `REVIEW` line is the attestation; it is deliberately one line. Tier 3
reviews and audit campaigns additionally write a **report file**
(`.process-work/reviews/`) carrying the full record — the prompt the reviewer
ran with, the verdict, and each finding with its disposition; a Tier 2 report
is encouraged where findings are worth tracking. When the `github-issues`
module is on, reports are published as issues (campaigns bundled under a
parent) and the gate binds them: unpublished-without-waiver and untracked
follow-up findings fail (see the module doc).

## Frontend lane attestation

Use one fresh Gemini reviewer with `bundle,non-implementing` independence
for the full integration-base to kept-head artifact. The owner judges the
kept UI live and the reviewer can work in parallel once that head is fixed.
Record round 1 at Tier 1 under the full dated stub stem. Keep
`fast-review-r1.md` under the stub's evidence slug, with the following header
above the first blank line.

```text
work: <full dated stub stem>
phase: code
round: 1
review: pass
artifact: base=<integration SHA> head=<kept SHA>
```

For a block, use `review: block` and attest a block. Use the default journal
and commit the report with the attestation via `attest.py --bundle <bundle>
--with <report> --commit`. The other attest arguments name the work, tier,
reviewer, recorded Gemini model, independence and verdict. The committed
records attest to the review and the capture artifacts attest to the project
workflow.

## Enforcement

The `review` gate (`scripts/process/check_review.py`, core and always-on)
enforces what a language-agnostic gate honestly can, and no more:

- **Arithmetic.** A `verdict=pass` may not claim to clear a tier its flags do
  not support: a self-review (`non-implementing` absent) or a warm review
  (`bundle` absent) cannot clear Tier 2+, and a Tier 3 pass must carry
  `cross-model` or the explicit `single-family` acknowledgment. This is the
  independence expectation above, turned from prose into a check.
- **Evidence at the writer** (#225, `attest_evidence.py`). `attest.py`
  checks the evidence at the reviewed head. Full evidence applies to plan
  reviews, Tier 3 and code whose gate status is positive or unknown.
  A Tier 2 product-code pass may instead use one fresh independent report
  with visible `work: <id>`, `review: pass` (or `verdict: pass`) and
  `artifact: base=<sha> head=<sha>` lines before the first blank line, then
  substantive review observations. Before attesting, run
  `test_select.py run --class merge --certify` on the reviewed head for
  a configured local unscoped merge suite. The certificate must match
  that tree and suite. Claims may be omitted on this route and any
  named test must exist and run at the reviewed head. Without light
  evidence supply the complete trace. A trace skip alone cannot supply
  evidence on the light route. Other evidence duties still apply:
  - from `review_evidence.cross_model_from_tier` (`model-policy.json`,
    default 2 since v2.117, before 3; a project may set its own value in
    `model-policy.local.json`; a base older than these rules takes the
    checkout's stricter floor) a code-review pass carries `cross-model`, or
    `single-family` plus `skipped cross-model` — the declaration names why
    the second family did not run. On a qualifying local provider refusal
    the steward or owner can run `dispatch.py fallback --work <id>` (add
    `--plan-review` for the plan). The command checks the latest invocation,
    reviewed head, author-family evidence and standing review records before
    publishing the skip and starting the review. The skip binds to work and
    review kind and can cover later passes of that work. The value is read at the reviewed
    **base**: a branch based on a policy that still says 3 keeps 3 until it
    rebases, and a base without the key takes the default. The push gate's
    tier arithmetic (`independence_problems`) still asks this from Tier 3
    only; a REVIEW line typed by hand bypasses attest (named residual);
  - from `review_evidence.own_family_from_tier` (default 4, never) only a
    pass by the project's own family — a model `ranks` places, or the bare
    family name `/review` records (`claude`) — clears a plan and proves its code current (`check_review`, `finish.py`, the
    train); another family's pass stays a valid line but clears nothing
    alone. A project whose second family attests (`dispatch.py handoff`)
    but must not decide alone sets 3. Read at the base, like every rule
    here;
  - a reviewed range that touches gate code needs a `REFUTE` line of the
    work (`refute.md`, "Gate code is enforced") or `skipped refute`;
  - where the full trace is owed, the review report (`--with .process-work/reviews/<report>.md`) has one
    line per acceptance criterion of the plan — `AC-<n>: <path>::<test>`,
    the test that goes red when that behaviour breaks; several tests on one
    line are separated by `,` or `;` before the next `<path>::` (or `::`),
    so a title may hold commas of its own — and the named test
    stands at head where its runner collects it, not switched off (the
    project declares its test files: `review_evidence.python_files`,
    `python_classes`, `test_files`; `skipped ac-trace` where the criteria live
    outside the plan); `AC-<n>: unproven` refuses the pass. A criterion a
    `DoD-deviation: open AC-<id>` keeps open needs no line. One struck with
    its reason (`AC-<id>: struck — <reason>`, or `dropped`, lower case) needs
    no test, but the report confirms the strike (`AC-<id>: struck`, naming no
    test), so a strike added after the plan review is one the reviewer saw —
    a plan strikes only its own criteria, a spec's only the spec;
  - a plan-review pass names its concrete model, of no lower class
    (`review_evidence.ranks`) than the plan session's — the newest `planned`
    report, else the plan's `plan-session model: <id>` line, which counts only
    where no `planned` report exists: one that measured no model leaves the
    class open — and never of the lowest class (`skipped plan-review`); a plan
    naming gate code is reviewed `cross-model` or with the reasoned
    `single-family`;
  - every pass: the work's plan at the reviewed head is the plan on disk —
    plan lines (REFUTE, ROOT-CAUSE, REPLAN, DECISION, skips) are committed
    before the bundle, or appended after the plan's last line and attested with
    `--with` the plan.

  The thresholds are read at the reviewed base, so a branch does not loosen
  them for its own pass. The push gate does not re-check evidence: a REVIEW
  line typed by hand bypasses it (a named residual; the writer is the one
  documented path).
- **Presence.** Archived plans declaring `tier: N` with N ≥ 2 need a clearing
  `verdict=pass` `REVIEW` matching their work and tier, or an explicit
  `review-waived: <reason>` line. The gate also checks active Tier 2+ plans
  touched by the pushed range and plans whose issues its commits claim:
  review is due before the integration push, not only after archival. Missing
  review is a hard failure on an integration push and a note on other branch
  pushes; archived-plan failures remain hard. An active Tier 3 plan whose
  issue is already claimed on the integration branch also fails without a
  clearing review or waiver, and so does a Tier 2+ plan the push deletes
  (judged by its text at the fork point; a move into the archive is judged
  where it went).
- **Verified template updates.** A plan marked `template-update: true` may
  replace a new REVIEW with computed provenance only for a pure,
  owner/steward-acknowledged update. Both pinned releases are re-rendered;
  local project delta still needs a fresh Tier 2 REVIEW of the update range (one
  taken before main moved on still counts while main left the update's paths
  alone, `releases.md`), and
  the project's own changes to gate code retain Tier 3 (released gate code
  is template provenance like any other file). Failed provenance or a saved report
  cannot grant an exemption (`risk-tiers.md`, `releases.md`).
- **Reviewed range.** A `REVIEW` carrying `base`/`head` names what was
  reviewed: a full round's base must be its head's fork point, and code
  after the head is unreviewed.

What the gate **cannot** do is verify the reviewer was *truthfully* a different
agent or model — it never sees the review runtime. That claim stays attested.
The gate makes a weak, absent, or over-claiming attestation *block the merge*
instead of being weighed by a human; it does not pretend to check identity.
The gate also checks review coverage for later changes and standing block
verdicts in the pushed range. The `review-waived:` escape records an explicit,
auditable exception; it does not prove independent review.

## Sampling audit — the human reviews by exception

The human owner does not out-review the model reviewers, and should not try:
their comparative advantage is intent, product taste, and the running
surface, not diff-reading. The owner's standing verification duty is a
**sampling audit**: one merged work item per week, chosen *deterministically*
(the owner digest picks it by ISO week — no re-rolling until a convenient
one comes up), read deep and post-merge from the full bundle. The point is
not to catch what the gates missed on that one item — it is that no agent
ever knows which item will be drawn, and that the owner's trust in the gates
stays calibrated by contact instead of by dashboard. Findings route through
the normal channel (issues, FINDING grammar); a sampling audit that keeps
finding real defects is the signal to tighten the gates, not to sample more.

## Why this is efficient, not just safe

Independence costs tokens and wall-clock, so the process buys it only where it
pays: at verification, scaled by risk. Production stays fast; the
expensive fresh, cross-model, adversarial pass fires only at the tier where an
escaped defect is most expensive. The saving is real where a team currently
re-primes between production steps or runs several correlated checks; for a
lean setup it is mostly a reallocation — the same budget spent where it catches
more.

One distinction matters here: an in-context self-grade is fine as an
*advisory* signal for measurement (it costs little and its trace is useful),
but it must not be *trusted as the gate* — read as assurance, a self-grade in
the producing context is the worst of both, a model call that returns false
comfort. Prefer one trustworthy independent check over several correlated ones.

**Refute before review.** How hard a change is attacked before and during its review scales
with the tier — `refute.md` owns the table and the brief; the edge cases that broke downstream
are in `docs/process/failure-catalog.md`.

### Delta after an integration merge

A delta bundle shows the branch's first-parent commits since the reviewed head,
plus each two-parent merge's remerge-diff (the conflict resolution). It omits
changes merely imported from main. Its `REVIEW_ARTIFACT` still names the whole
branch. Octopus merges or a base outside the first-parent chain need a full
bundle.
