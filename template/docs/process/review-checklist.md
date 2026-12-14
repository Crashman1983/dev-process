# Review Checklist

What a competent review actually checks — the judgment the review gate supplies
that no machine gate can. These defects are not grep-able (that is why they need
a review, not a linter), so this is a checklist of *questions to ask*, not a
pattern to match. Framed neutrally: apply each to your stack.

Depth scales with the tier (`risk-tiers.md`): a Tier 0–1 change gets a light
pass over the relevant questions; Tier 2+ gets all of them; how *independent*
the reviewer must be also scales (`verification-independence.md`) — the
implementing agent does not self-certify.

**One list, two halves.** Each section opens with what a **plan decides**,
then asks what only the **code shows**. A plan names the decisions for the
dimensions its change touches — no section is filled in with "n/a" — and the
plan review (`workflow.md`, Plan) judges those halves: is a touched dimension
left undecided? The code review reads both: first whether the code does what
the plan decided (a deviation is itself a finding), then the questions below
each line. A decision made only in code is found a round too late — that is
what the Plan halves move forward.

**The report frames the findings.** Right after its header block (the
contiguous `key: value` run from the top to the first blank line — the only
part the gates read as the header), the report states the feature contract
in one sentence: what the change promises, and to whom. Every finding below
is read against that sentence. Process ideas the review turns up — a rule, a
gate, a template or command change — go under their own heading
(`## Process ideas`) and are never applied in that review: a diff applied
there lands after the verification and is an unreviewed diff.

**A docs conflict resolution keeps the review** (`testing.md`, "Inert changes"):
prose and media under `docs/` resolved in place after a merge of main or a rebase
need no new review unless the project sets `docs_conflict_review: true`; any other
resolution, `docs/process/` included, does.

## Does the declared tier hold?

Asked first, from Tier 2 up, by the plan review and the code review alike:
everything below scales with the tier, so a tier set too low skips exactly the
checks that would have caught it (downstream: a Tier 2 plan rewrote the
redirect path that held the only SSRF guard; nobody recomputed the tier, and
the threat question below is asked at Tier 3 only).

**Plan decides:** the tier with its reason, naming the boundary the change
touches (auth, persistence, a contract, a security surface — `risk-tiers.md`)
and the guard that enforces it independently of this diff, with its place
(`file:line`). When the changed code is the only place a boundary is
enforced, the change is Tier 3, without exception. A hardening elsewhere,
behind an intact guard, may be Tier 2: `risk-tiers.md`, "Hardening behind an
intact guard".

- Recompute the tier from the diff, not from the plan's claim. A tier that
  does not hold stops the review: the work is re-tiered and reviewed at the
  tier it has.

## Frontend lane fast review

Review the full bundle from the integration base to the kept product and
screenshot commit. Block for unintended or unauthorized disclosure, unsafe
sinks, login or permission bypass, an API-contract violation, or a broken
build or frontend state. Visible data the viewer is authorized and intended
to see is in scope. Record other findings as notes. A block ends this lane
attempt and the change proceeds at its ordinary tier.

## Completeness

**Plan decides:** for every acceptance criterion by its id, the task that
delivers it and the named test that proves it; where each new value ends up;
for a rename, removal, move, or a changed version, path, constant, default,
timeout (also across a process or client boundary), file format or ledger
line, file layout, environment variable or assumption about which process
something runs in, every reader and writer — found by a search the plan
quotes in `## Consumers` (command and hits), not by recall; the inventory
rows of the touched files (`inventory.py for-plan`, where the project keeps
inventories) in the tasks that touch them; and for a change a user notices,
the task that writes its news fragment (`news.md`).

- **Full acceptance trace.** Use `form.py report new` with the bundle's
  range, work, phase and round. Put findings above `## Acceptance` and use
  `form.py evidence add` for the test that fails when the criterion breaks.
  Record `--struck` for a struck criterion or `--unproven` for a
  `kind=test-gap` finding. `attest.py` checks the trace for Tier 3, gate
  code, and work without qualifying light evidence. Check the
  named test, not its name: does it pass on a stub, a mocked-away call, or
  state outside its temp dir? Downstream, four of six missed majors in one
  night were tests that could not go red (#225).
- **Light Tier 2 product code.** Use one independent report and record what
  you reviewed below its header. Set `pass` with `form.py report verdict`,
  then pass the final report to attest.
  A matching local unscoped merge certificate from
  `test_select.py run --class merge --certify` makes the per-criterion
  trace optional. Named tests still have to exist and run at the head.
- Does every new field, value, or side-effect reach its **terminal state**,
  named from one vocabulary: `persisted | emitted | displayed | cached |
  ignored by design | future work`? Trace it from where it is created to where
  it is used — a value that is produced and never read is dead data. For a
  field carried across persistence, an API or a worker, the report carries a
  table `field → origin → terminal state → proof` (the test or `file:line`
  that shows it arrive). A field with no terminal state is a finding; it
  blocks once its failure scenario meets the threshold in
  `verification-independence.md` ("What blocks").
- For a changed name, version, path or constant: **run the search for the
  old value yourself** and quote it (command and hits) — any hit left outside
  the intended ones is a finding; a blast radius asserted without a search is
  not evidence.
- In a plan review: a fact about existing code or a contract that the plan
  builds on, with neither a source nor an `[assumption]` tag, is a finding
  (`workflow.md`, Plan, "Facts the plan builds on"); so is an
  `[assumption]` a decision, task or criterion rests on that a read could
  have settled. One severity rule for both: blocking when a decision, task or
  acceptance criterion rests on it and the code or contract contradicts it;
  otherwise a minor finding, fixed by adding the source or reading it — the
  severities are the ones `verification-independence.md` gives in "What
  blocks", and an unverified fact that holds is never a block.
- In a plan review: a change to something others read with no
  `## Consumers`, or one that names intent instead of a search and its hits,
  is a finding. A user-visible change without its news fragment, or a
  fragment a non-technical reader cannot follow, is a finding (minor). For
  a wrong count or list in the plan, the severity is the one
  `verification-independence.md` gives in "What blocks".
- A plan that migrates or deletes or replaces a gate, hook or lane script:
  does it carry `## Fresh-worktree dry run` (`design-template.md`) with real
  commands and exit codes from a fresh worktree without caches, and a
  consumer search of every removed path that includes existence probes? A
  missing or intent-only section blocks the plan review.
- Are **all execution paths** handled: the happy path, the error path, the retry
  path, and any async/deferred path?
- Does every **changed critical contract** have **fitting evidence of its
  actual effect** (`testing.md`) — an end-to-end or real-effect integration
  test, an existing test named because it already covers the contract, or a
  manual trace — that input becomes the intended durable state or visible
  outcome, not just a unit test of one piece in isolation? No count applies:
  a contract already covered needs no duplicate E2E test, and a second
  independent critical flow gets its own evidence.

## Correctness

**Plan decides:** the error and return shape of every new or changed
interface (what a caller gets on failure); idempotence where a call can be
retried; for every risk the spec names, its countermeasure and the test that
proves it; every signature, schema or API the plan cites, checked against the
code with its place (`file:line`), not recalled.

- What happens at the **boundaries**: empty input, a duplicate, a value at the
  limit, a concurrent caller, a collision? Each is a common source of a silent
  wrong answer or an unhandled crash.
- Is **error handling** deliberate — does a failure surface, retry, or roll
  back, rather than being swallowed or crashing on the next line?
- If the operation can be retried, is it **idempotent**?
- The input shapes and failure classes behind these questions, with how to
  test each: `docs/process/failure-catalog.md`.

## Silent failures — the defect that passes every test

**Plan decides:** for each new failure path, whether the operation stops
or proceeds (fail closed or open, and why), and who is told.

The most expensive defects downstream were not crashes but failures nobody
saw: a lock released while its owner could still write, an attachment lost
without a trace, a check that failed open. Walk every place in the diff that
handles a failure (adapted from Claude Code's `silent-failure-hunter`):

- **Catch blocks:** does each catch only what it expects? Name what else it
  would swallow. An empty catch, or one that only logs and continues, needs a
  reason in the code.
- **Fallbacks and defaults:** a default value, a retry that gives up, an
  optional chain (`?.`, `.get(..., default)`) that skips a step — is the
  caller or the user told, or does the result just look normal?
- **Fail open vs. closed:** when an auth, permission, lock or validation
  step errors, does the operation stop, or does it proceed as if the step
  had passed?
- **Cleanup on the error path:** is the lock released, the transaction
  rolled back, the temporary file removed — and is anything released while
  another party can still act on it?
- **The message:** does the error name the operation and what to do, so the
  next person can debug it from the log alone?

## Performance & efficiency

**Plan decides:** a bound on every external input and call — size, count,
a timeout per call *and* a deadline for the whole operation — and how a load
stays bounded (pagination, streaming).

- Does the change add work that grows with the input — an **N+1** query, a loop
  that re-fetches or re-computes per item, an **unbounded** collection, a full
  scan where a keyed lookup exists?
- Are expensive calls (I/O, network, database, subprocess) made **once and
  reused**, not repeated inside a loop?
- Is anything **unbounded loaded into memory** — a whole file, an unpaginated
  result set, a growing cache with no eviction?
- Both directions: catch the accidental blow-up on a hot path, but do not
  gold-plate a cold one — flag premature optimization too.

## Security — untrusted input reaching a sink

**Plan decides:** where untrusted input enters, which sinks it reaches and
where it is validated — at Tier 2 as well; at Tier 3 also the threat answer
below.

The dangerous class a junior most often misses. Untrusted input is not only a
web form — a request body, a CLI argument, a config value, a file, a queue
message are all external. For every place such input flows, ask: does it reach a
**sink** without validation?

- A **redirect** target (open redirect — validate the scheme and destination).
- **Rendered markup** or a template (injection / XSS).
- A **query** or command string (injection).
- A **subprocess** invocation (argv list, never a shell string).
- A **file path** (path traversal — resolve and confine to a root).
- **Deserialization** of external data.

Also: is **authorization fail-closed** (deny by default, not allow on error)?
Are **secrets** kept out of logs, responses, and the repository?

At **Tier 3**, ask the threat question explicitly before the detail checks:
*what could an attacker do with this change?* Name the assets it touches, the
new inputs it accepts, and any trust boundary it crosses (user→server,
service→service, repo→CI) — three lines in the review, not a workshop. A
change that adds an input, a credential, or a boundary and cannot answer this
is not ready to pass.

## Observability & operability

**Plan decides:** what is logged or measured at each new failure point,
which new dependency or config fails fast at startup, and how the change is
released and reverted (migration compatibility, rollback without a data fix).

- When this **fails in production, will anyone know**? Is there a log, metric,
  or trace at the failure point carrying enough context to diagnose it — the
  ids, not the secrets?
- Are messages at the **right level** — an expected condition is not an error, a
  real failure is not swallowed at debug?
- Does a new **dependency or config fail fast** at startup, rather than only
  when the code path that needs it first runs (in a server, at 3am on the first
  request; in a batch job, halfway through the run)?
- Is the change **safe to release and reverse**? Where it is deployed
  incrementally, is a migration backward-compatible for any window in which the
  old and new versions run together; and can the change be reverted without a
  data fix?

## Design — one owner per behavior

**Plan decides:** the owner of each behavior the change adds or alters —
the existing one extended, or a new one with its reason; for a static or
structural guard (AST pin, import ban, writer inventory), the closed list of
bypass classes it closes.

- Does this change **duplicate** an existing behavior instead of changing its
  owner? A second function, flag, wrapper, or fallback that overlaps something
  already there adds accretion — find the owning layer and change it there
  (mandatory rule 4). A second owner proven by a differential test (an input
  on which both judge differently, `refute.md`) blocks when its outcome
  meets [What blocks, and when the rounds stop](verification-independence.md#what-blocks-and-when-the-rounds-stop).
  Keep the plan's `DECISION` for a deliberate second owner.
- For a **static or structural guard** (AST pin, import ban, writer
  inventory): judge it against the plan's closed list of bypass classes — a
  finding outside that list without a reachable production path in the diff,
  or a failure scenario resting only on a hypothetical future edit ("a future
  writer could …"), is a residual (`minor`), never a block.
- Is the code **readable** — intention-revealing names, small single-purpose
  units, no magic values (mandatory rule 9, `code-craft.md`)?

## Decisions — recorded, not embodied silently

The non-mechanical counterpart of the `decision-records` gate: the gate checks
the integrity of records that *exist*; only a review can notice one that is
*missing*. Ask of the change as a whole (mandatory rule 4):

- Does it **embody a significant, hard-to-reverse decision** — architectural,
  product, or process — that has **no decision record**? A choice of storage
  model, protocol, dependency, or irreversible data shape hidden inside a diff
  is a decision made silently.
- Does it **contradict an `Accepted` record**? Then either the change or the
  record is wrong — resolve the conflict, do not merge the contradiction.
- Does it make an existing record **obsolete in practice** while leaving the
  file untouched? A record the code no longer honors is a lie to the next
  reader — supersede it in the same change.
- Is this a **`fix:` on a behaviour that is already collecting fixes**? The
  review sees the branch; git sees the series. A third fix on the same
  behaviour within days is not a fix to approve but a missing invariant to
  demand: the rule belongs in an invariant record (Type: invariant) with a
  table/property test pinning the whole rule (`workflow.md`, Debug) — a
  path-pin approved here invites path-fix number four.
- From the **second blocked round** of the work: does the plan carry
  `REPLAN work=<id> round=<r>: increment|rebuild — <reason>` for each blocked
  round after the first (mandatory rule 4)? A `rebuild` without a new plan
  review after it is a finding: the rebuilt layer was never read as a plan.

## Product frame — direction, not drift

The frame (`PRODUCT.md`) is what development is checked against; the
product-frame gate keeps it present and reference-clean, but only a review can
judge the change against its content:

- Does the change **serve a stated goal** — or is it product-neutral
  infrastructure? Work that serves no goal and is not infrastructure is scope
  arriving uninvited.
- Does it **violate a non-goal**? Then either the change is wrong or the frame
  is — change `PRODUCT.md` deliberately in the same change, or do not merge.
- Does it **shift scope while `PRODUCT.md` stays untouched**? A scope change
  that only lives in code is silent drift; the frame must move with it.

## Specification quality — the spec is an artifact too

The review sees the plan/design beside the diff; judge the words with the same
care as the code. The `clarification` gate catches only the literal
`[NEEDS CLARIFICATION]` marker — everything below is the judgment it cannot
supply:

- Is every acceptance criterion **individually testable** — a concrete trigger
  and observable response (EARS), not "works correctly" or "is fast"? A
  criterion no test could fail is not a criterion.
- Did the design **resolve its open questions honestly** — answered or carried
  as a *written, named assumption* — rather than silently deleting the marker?
  An assumption load-bearing enough to change the design belongs in the text,
  not in the author's head.
- Does the spec stay at the **what/why** while the plan owns the *how* — or do
  implementation details in the spec pre-empt decisions the plan should make
  (and double the places a change must edit)?
- Do the negative, edge, authorization, and invalidation/cleanup **twins**
  (DoR R2) actually appear as criteria — not only the happy path?

## Surfaces — the UI acceptance floor

**Plan decides:** the four states, the reuse map (DoR R5) and the design
contract IDs the surface follows — and for a new navigation surface, what it
does that the existing one does not.

For any change with a UI surface. These are the defects that ship when nobody
opens the page: each is cheap to see and expensive to discover from a user.
Evidence is the rendered state (a browser, a screenshot, an in-page check),
never the stylesheet.

- Is **nothing clipped or pushed past the viewport** — at a narrow width, with
  long labels, dense content, a wrapped toolbar, an open menu, and 200% text?
- Do **independent controls have separate, unobscured hit areas** — at least
  24 × 24 CSS px per target (WCAG 2.5.8) or a named, reviewed exception — and
  does firing one never trigger its neighbour?
- Does **every button and link carry an accessible name**, and is nothing
  interactive **covered** by another layer? "Visible" is owned by
  reachability: a control under a backdrop is not present.
- Are the **four states** the spec named (loading / empty / error / unknown)
  all rendered as specified — in particular, is *not yet resolved* never
  shown as *empty*?
- Was it checked in **both themes** and on the representative viewports the
  spec names?
- Does the plan's **`ui-check` block** hold up against what was built — each
  axis it claims covered visibly covered, each `n/a` and each `ui-check: n/a`
  line a real reason, and the `rules` it names actually followed? The gate
  only proves the questions were answered.
- Does the **UI reuse map** (DoR R5) trace to what was actually mounted —
  the existing owner reused or extended, or a new one with its reason —
  rather than a copied style or a local override on a shared control?

- Does the **AFTER picture match the intent**? Open the before/after pair
  the story carries (DoD D8, `.process-work/reviews/<slug>/`) beside the
  spec's Owner brief and four-state table: is what was asked for what is
  on screen — and is each state the picture of *that* state? A story
  without the pair is not done; a pair whose images are byte-identical
  under different names is evidence of nothing (the harness rendered the
  wrong thing — observed: desktop renders under mobile names), and so is
  a pair that shows only a loading state. The review bundle names such
  images as VOID; a project puts screenshots of its known void states (a
  loading placeholder) under `docs/process/void-evidence/`, and any
  evidence image identical to one is void too.
- **When the bundle shows `LIVE-ACCEPT`.** The owner judged the listed pixels
  live. Skip the usability block for that work and judge the invisible side.
  Question whether the record reflects the owner's words and whether its
  insert-only commit sits directly on `head=`. Write a blocking FINDING for
  a visible defect. Any `Usability:` line other than `usable — <reason>`
  still blocks, subject to the dated steward decision for `limited`.
  Only a higher round with a complete usable block lifts a review veto.
- **Judge usability, do not only describe** (DoD D9). For each pair the
  bundle's **USABILITY** block lists, open the AFTER first and read it as a
  user who has never seen it, top to bottom — the whole screen before the
  delta — then the BEFORE. Write into your report:
  - one line per key, each `ok`, `issue` or `n/a` with a reason:
    `UX purpose:` (each element has a distinct purpose; a new navigation
    surface says what it does that the existing one does not),
    `UX primary:` (the primary action sits where the eye starts — hierarchy,
    size and contrast lead to it), `UX controls:` (every control's effect
    is clear from its label and grouping), `UX volume:` (the layout holds
    with real lengths and volumes — the stress render: no clipped label, no
    collapsed spacing), `UX states:` (each state is unambiguous and visibly
    distinct: empty, error, focus, hover, selection where captured), `UX tasks:` (the screen serves the plan's
    tasks, or its stated intent);
  - per pair `SCREEN <rest> @<id>: <the whole AFTER screen>` **above**
    `DELTA <rest> @<id>: <what changed, or none>` — the `@<id>` the bundle
    prints binds the verdict to these pixels;
  - one `Usability: usable|limited|not usable — <reasons>`. `usable` beside
    any `UX … issue` is malformed. **`limited` and `not usable` block:**
    write the FINDING with a fix. Where the fix departs from the sealed
    reference board or an owner-approved draft, say so — the owner decides,
    from a before/after the steward shows before anything is built. Only a
    steward's dated `usability-limited` decision lets `limited` pass.
  An **INVISIBLE** pair (before and after byte-identical) says "nothing
  visible changed": a finding when the plan promises a visible change, right
  for a refactor — it is judged all the same (`DELTA … none`).
- Were the screenshots rendered from the project's **stress fixture**
  (`ui_fixture`, real name lengths and volumes, synthetic data) — the bundle
  shows each directory's `ui-fixture.json` — and does a story that touches
  **focus, hover or error states** capture them (`…-<state>.png`), and an
  empty state where the screen has one (`…-empty`)?
- Where the surface has a **design contract** (the `design-contracts` module):
  does the AFTER picture match the **sealed reference board** for each ID
  the plan cites, do the tests and snapshots cite those IDs, and is every
  deviation an amendment in the contract with provenance — not a silent
  re-interpretation? A plan that cites no ID for a surface change, or an ID
  the contract does not define, is a finding.

Where a stack guide exists it sharpens this floor with the framework's
specifics (which token, which component library); it does not lower it.

## Tests prove acceptance

**Plan decides:** the test that goes red first for each criterion and risk,
and the layer it runs at.

- Does a **test map to each acceptance criterion** the change claims? A feature
  without a test proving its acceptance is not done (mandatory rule 5).
- Where the change promotes criteria into the feature inventory: does each
  entry's text say what the spec's `AC-n` line says, and does nothing else in
  the diff restate a criterion instead of naming its id
  (feature-registry module, "One owner per criterion")?
- Is the suite **shaped** right for what changed (`testing.md`): the new tests
  at the cheapest layer that proves the behavior, the negative/edge/
  authorization/invalidation twins present, and a bug fix carrying its regression pin?

## Definition of Done

- Is every applicable **Definition of Done** item met or carried as a documented
  deviation (`definition-of-ready-and-done.md`)? Review owns the DoD gate — in
  particular the items no other category above covers: **affected docs updated**
  (module docs, decision records, API/contract, README), and the **issue status
  set at each transition and closed with the commit ref**.

## Each finding, once: could a check have found it?

Ask it of every finding you write, and record the answer where the finding
lives: **could a linter, type checker or gate rule have produced this?**

- **No** — it needed a reader; that is what a review is for. Move on.
- **Yes, and a rule exists** — say which; the rule was bypassed or is too weak.
- **Yes, and no rule exists** — this is the one worth naming. A finding a
  machine could make is otherwise found again, by a paid reader, on every
  future change; written as a rule once, it is found for free forever after.

This is not a category of defect but a disposition, so it does not block
anything: it is a standing invitation to convert the mechanical part of review
into the gate set, which is the only part of review cost that can go to zero.
Where the `github-issues` module is on, the answer is the `FINDING` line's
`gate=` field and unconverted ones are listed back to you; without it, the
question is still worth asking — just untracked.

## Extending this list

This is the neutral floor. A project with a specific stack or risk surface
extends it in `review.local.md` in `docs/process/` — the framework's known footguns,
the domain's invariants, its layering rules, where its stack guides live. The
review command and the review bundle carry that file right after this list, so
a dispatched reviewer sees it too. The bundle also carries the `CLAUDE.md` and
`AGENTS.md` of every top-level folder the diff touches: the stack rules a
monorepo keeps there reach a reviewer that runs without tools. It sharpens, it never *removes* a category to
make a review pass — and the project never has to own this file or the review
command. A line `transitions-vocabulary: saga, ledger` there adds the
project's own state-machine words to those the bundle looks for when it notes
a likely missing transitions table.
