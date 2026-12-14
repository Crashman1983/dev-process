# Refute — attack a change before its first review round

A refute is a fresh agent whose only job is to break the change. Tests
written by the author test the author's picture of reality; the refuter tests
a different one — and costs minutes, not a review round. Downstream it found
more than the review rounds before it, again and again: half of what one
run found had been introduced by the previous fix round, and the most
expensive blockers came from a second owner of a rule the change did not
know about.

Gate code needs it most. It decides what may reach the integration branch —
`scripts/process/`, `.githooks/`, the gate runner's configuration and the
make targets a hook or the merge train calls — so a defect there does not
break one feature, it lets every later defect through, or blocks every later
push.

## When

Scaled to the tier (`risk-tiers.md`):

| Tier | Refute |
|---|---|
| 0 | none |
| 1 | optional — worth one run when the change parses input or runs concurrently (persistence, paths and subprocesses already lift a change to Tier 2); record the line in the journal, there is no plan or bundle |
| 2 | no separate run: the review itself works through the brief below — owner and second reader, fail-open, the catalog's edge cases, evidence — and answers it in its report. A separate run before the first review round only where the plan's threat and failure question names data loss or concurrency (gate code: next row); a fix round gets regression tests, not a new run |
| 3, and gate code at any tier | before the first review round. A fix round gets regression tests and the delta review, not a new run — except a fix that changes gate code: that fix is refuted again (the fix, not the whole branch) |

Plain documentation needs none.

## Who

A fresh agent — not the implementing session, no access to its context. It
reads the change, its plan and tests, builds scratch repositories outside
the project, and never edits the project or pushes. Same model family is
fine; the stance (refute) is what counts. It gets the diff, the plan with
its acceptance criteria and this document — not the previous round's
report, so it does not search where the last one did.

## What the refuter checks, in this order

One run is about fifteen scenarios; spend them in this order, and skip what
the change does not touch.

1. **Is there already an owner?** Does the diff introduce a rule, a path
   list, a pattern, a parser or a lookup that existing code already owns
   (mandatory rule 4)? Search the repository for it. A finding is a
   **differential test**: an input on which the new code and the existing
   owner judge differently. "Looks similar" is a note, not a finding. Only
   what the diff introduces is checked; a duplicate merely noticed on the
   way becomes an issue.
2. **Is a failure read as success?** Make the things the change relies on
   fail — a command exits non-zero, a tool is missing, a reference does not
   exist, a call times out — and check that the result fails closed, never
   "nothing found" and green.
3. **Edge cases**, from the failure catalog
   (`docs/process/failure-catalog.md`): only the classes the change touches.
4. **Does the evidence hold?** Remove one branch of the new code: does a
   test go red? Are the plan's red/green claims true?
5. **Is there a pattern?** After the first confirmed failure, the next
   applicable scenario varies one causal condition across the other
   consumers — the same kind of input read the same wrong way — then the
   order resumes. A closing line names the shared cause and its one owner,
   or "no common cause". Findings that share a cause, fixed one by one, come
   back in another form (downstream: four review rounds on one guard, one
   cause, the rewrite only in the fourth).

Gate code adds, within the same run:

- **Bypasses** — what should be refused but passes. Build the shapes real
  work produces: amend, rebase, reset + recommit, cherry-pick, a side branch
  merged in, merges with main (clean and with conflicts, resolved each way),
  the merge train's staging chain with several passengers, passengers
  without review, octopus and `-s ours` merges.
- **False refusals** — what should pass but is refused: the normal daily
  flows above, the attestation commit, fast-forwards, main moving on.
- **The environment matrix** — run it the way production runs it: through
  the make target (MAKELEVEL 1), inside the pre-push hook, with and without
  `gh`, in a shallow clone, with only a local main, with a default branch
  not called main.

The refuter writes no fixes, no style remarks and no design opinions — that
is the review's and the implementing session's work.

## Edge cases

The classes come from `docs/process/failure-catalog.md` — the one list; a
confirmed finding of a class not listed there adds the class in the fix.

## The brief

Copy, fill in the angle brackets, hand it over:

    You are an independent, adversarial reviewer. Work only in scratch
    directories outside the repository; do not modify it, do not push.
    When loading project modules directly, set sys.dont_write_bytecode first.

    Subject: <files / functions> — intended semantics: <two to five rules,
    or the plan's acceptance criteria>.

    In this order, about fifteen scenarios in all:
    1. OWNER — does the diff re-implement a rule existing code already owns?
       Prove it with an input on which both judge differently.
    2. FAIL-OPEN — make what it relies on fail (non-zero exit, missing tool,
       missing reference, timeout); it must fail closed.
    3. EDGE CASES — the classes of docs/process/failure-catalog.md that
       the change touches.
    4. EVIDENCE — remove one branch: does a test go red? Are the plan's
       red/green claims true?
    <gate code only: 5. BYPASSES, FALSE REFUSALS and the ENVIRONMENT MATRIX
    as docs/process/refute.md lists them.>
    After the first CONFIRMED, the next scenario varies one causal condition
    across consumers; then resume the order. PATTERN — one line: the shared
    cause and its one owner, or "no common cause".

    Run every scenario against the change AND against the integration
    branch. Report each as CONFIRMED (with the failing test, its output, and
    NEW — passes on the integration branch — or PRE-EXISTING) or HELD, with a
    severity (BLOCKER/MAJOR/MINOR) and what you could not test. No fixes.
    End the report with one line per scenario and the PATTERN line:
      SCENARIO <label>: HELD
      SCENARIO <label>: CONFIRMED <BLOCKER|MAJOR|MINOR> <NEW|PRE-EXISTING> — <what broke>
      PATTERN: <shared cause and owner, or "no common cause">

## Refuting a plan

The plan review before execute (`workflow.md`, Plan) takes the same stance
on a plan, in the same run — no extra agent. There is no code yet, so the
attack is on the plan's claims and gaps, each answered from the repository:

    You review a plan before any code exists. Attack it; do not polish it.
    Plan: <bundle>. Spec and its acceptance criteria: <ref>.
    0. TIER — does the declared tier hold? Name the boundary the change
       touches and the guard that enforces it independently of this diff
       (file:line); the changed code as its only enforcement is Tier 3.
       That holds without exception; a hardening elsewhere, behind an
       intact guard, may be Tier 2: docs/process/risk-tiers.md,
       "Hardening behind an intact guard".
    1. OWNER — does the plan add a rule, parser, path list or lookup the
       code already owns? Name the owner (file:line); the plan extends it.
       For a product property the plan relies on or changes, which component owns it?
       A property without an owner is a finding, at most MAJOR unless the BLOCKER
       scale applies.
    2. CLAIMS — is every signature, schema, API, existing test or behaviour
       the plan cites true in the code (file:line)? A wrong claim is the
       cheapest finding there is. For a changed name, version, path,
       constant, default, timeout, format, layout or environment variable,
       run the search for its readers and writers: `## Consumers` quotes it,
       and every hit is in a task. Rows of `inventory.py for-plan` for the
       touched files belong in the tasks that touch them.
    Mark each blocking FINDING with its `kind=` (`knowledge-gap` when the
    plan misses something that already exists).
    3. FAIL-OPEN — for each thing the plan relies on (a call, a tool, a
       file, a time limit): what happens when it fails or hangs? Does the
       plan decide fail closed, with a bound and a deadline?
    4. EDGE CASES — which classes of docs/process/failure-catalog.md does
       the change touch, and does the plan name a test for each?
    5. GAPS — which plausible implementation passes the checks the plan
       names yet breaks a promise? Show it reachable in the supplied source.
       Each spec risk without a countermeasure and a test is one.
    6. EXECUTABLE — could a small model run each `[mechanical]` task
       without deciding anything? A task that hides a judgment is either
       decided in the plan or marked `[design]` with that judgment named.
    7. STATE SPACE — which states and windows does the change create or
       read that the plan does not enumerate (a value read before an await
       and decided on after it, a second writer, a retry, a half-done
       step)? Does it handle an open grammar (paths, refs, markup, a
       command line) by listing cases instead of a parser or the owner's
       reader? Does it rest on an unmeasured premise (a tool's behaviour,
       a size, a share — asserted, not observed)? Is the plan stale
       against the base — a cited line, owner or behaviour changed since
       it was written? Does the `Invariant:` line hold for every
       transition in the table, and is its owner the only writer of the
       state?
    <gate code only: 8. the BYPASSES and FALSE REFUSALS above, as the test
    cases the plan must name.>
    Report each finding with its failure scenario (what an executor would
    build, and how it breaks); no rewrites of the plan, no style remarks.
    An undecided failure class is MAJOR unless its scenario meets the
    BLOCKER scale in docs/process/verification-independence.md,
    "What blocks, and when the rounds stop".

Refute the plan's claims within the plan review itself. Use
[What blocks, and when the rounds stop](verification-independence.md#what-blocks-and-when-the-rounds-stop)
for scoring, the two-round cap and the steward handoff. Attest the actual
plan verdict with `attest.py --plan-review`. Code refutation follows the
route in the table above.

## What happens with the findings

Fix a new defect with a test that failed before the fix, or record the
accepted risk and reason. A pre-existing correctness or security defect
on main follows normal issue routing. A historical AC or DoD miss on its own
is a residual. Assess it for a correctness or security defect on main
before filing. An explicit owner DECISION can also direct issue filing.
Use `FINDING … action=accept` for accepted risks and reserve
`action=follow-up` for findings that require an issue.

Give every residual a stable label and identify affected paths in backticks
in the plan's `## Residuals` list, a REFUTE summary's
`residual <label>: <reason>`, accepted FINDING titles or `DoD-deviation:`
lines. Optional tags `[production]`, `[data]` and `[security]` can be combined.
See `risks.md` for the tag vocabulary. Keep review findings in the report
or REFUTE summary that recorded them.

Follow-up issues are grouped by cause: one issue per cause, which it names
once, listing every finding that cause explains — not one issue per finding.
Several findings with one cause point at one missing owner (mandatory rule
4); the `PATTERN` line already names it. Bundling the follow-ups of one work
into a single issue is a separate proposal (#354).

A second owner proven by a differential test blocks when its result meets
the [blocker scale](verification-independence.md#what-blocks-and-when-the-rounds-stop).
Retain the plan's `DECISION` for a deliberate second owner, naming and
testing the divergences across the boundary.

Then one line in the plan, so the reviewer sees what was attacked — in a
Spec Kit plan after its last line and a blank line, where the attestation
commit adds it without making the plan's own review stale
(`verification-independence.md`):

    REFUTE work=<id> round=<r>: <n> scenarios, <k> findings — <fixed / DECISION / issue / residual …>

`scripts/process/refute_line.py <report> --plan <plan> --summary "<fixed /
DECISION …>"` writes it: it counts the report's `SCENARIO` lines (findings by
severity, pre-existing ones named), takes the next round, and appends the line.
The summary is the only free text; it refuses a report without scenarios or a
`PATTERN` line, and a work id or round the line could not count under.

Each plan records its own `REFUTE` line (active plan under `.process-work/plans/`
or active `specs/<dir>/plan.md` touched by the branch / with unticked tasks);
stacked plans and sibling plans of the same issue do not share lines. After a
fix round, a delta re-review (`--since`) expects a fresh `REFUTE` round when
the delta touches gate code.

**Enforcement:** `review_evidence.required_records` in `model-policy.json`
(evaluated by `scripts/process/required_records.py`) requires a `REFUTE` line
(or `skipped refute work=<id>: <reason>`) in the plan for any Tier 2+ pass
touching gate code (`scripts/process/`, `.githooks/`, `.github/workflows/`,
`Makefile`, `.pre-commit-config.yaml`, local gate/policy files) and any Tier 3
pass — committed at head or appended after the plan's last line with
`attest.py --with`. At Tier 2 with a `cross-model` reviewer, the reviewer may
include `REFUTE` directly in its review report instead of a separate run; at
Tier 3, the separate run in the plan remains required. Fenced, commented, or
placeholder (`<id>`, `<cause>`) lines never count.
