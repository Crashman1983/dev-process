# Process optimization — the improvement contract

The process improves itself from real results, not from opinion. Agents
notice where development takes too long, burns tokens or produces follow-up
defects; they design a change, try it in a bounded way, and keep only what
the evidence carries. This document is the contract: the loop, who owns
which step, what a record must hold, and what nobody may do.

**The loop:** observe → find the cause → design a change → review it
independently → use it in a bounded trial → judge the effect against criteria
fixed beforehand → adopt or roll back.

A change is judged only once its effect in development is known. A merged
change or a published release does not end an experiment.

## Goals and how they are measured

| Goal | Measure | Where it comes from |
|---|---|---|
| Lead time | estimated work start to observed production, with median, p90 and coverage for lead and handoff gaps | `tower.py --flow` (telemetry module) |
| Tokens | every dispatched session of planning, execution, review and repair; cache shares apart (sessions started outside dispatch are not counted) | `flow`, `cost --issue N` (policy `transcripts`) |
| Follow-up defects | recorded fixes reaching production within observed 30-day follow-ups, linked by `Regression-of: #N` | `tower.py --flow`, `cfr` (proxy) |
| Owner effort | owner `DECISION` lines in uniquely paired committed local plans | `tower.py --flow` (decision-count proxy) |
| Recovery time | detection to working again | not measured until the project records incidents |
| Value kept | the original acceptance criteria hold and the work is usable as intended | DoD (`definition-of-ready-and-done.md`) |
| Value delivered | an epic becomes usable; a disruptive bug reported by the owner is fixed fast | `process_kpis.py outcomes` (the mandate's `outcomes` markers) |

The goals are never folded into one score. Security, correctness and
acceptance are the floor; time, tokens and owner effort are optimized above
it. Building, running and maintaining the optimization counts as cost too.

The weekly product report (`process_kpis.py product`) keeps three measures separate.

- **Effectiveness** uses owner verdicts, workarounds and project product evidence
  for work merged that week.
- **Correctness** shows shipped defects and unconfirmed risky landings. The
  elevated shadow result follows attributed defects for 30 days after delivery.
- **Efficiency** shows lead time, rounds per issue and recorded owner touches per
  exposed issue. Owner touches are a proxy for the owner's effort.

Every number states whether it is **measured**, **estimated** or **missing**
(a reading whose source was cut says so beside it — `complete: false` — and keeps that quality),
and the cockpit's honest ceiling applies (telemetry module): within one
project only, trends over absolutes, events over rates.

## The process as a check graph

Every step that checks or holds up work is a node: the gates of the gate
runner, reviews and refutations, test selection, the train, tier routing.
The loop changes the graph — adds, changes or weakens nodes — so the
measurement starts at the node:

- `process_kpis.py nodes` weighs each gate's cost against its blocks, from
  the gate runner's event log. Raw blocks stay raw; what a block was comes
  only from triage (`.process-work/gate-triage.jsonl`), and `unknown` is no
  evidence for weakening anything.
- `process_kpis.py losses` keeps four loss measures apart — occupancy, delay,
  owner effort, tokens — and never sums them.
- `process_kpis.py outcomes` says what the work is for: epics to usable,
  disruptive bugs to fixed, and how well bug origin (cause × channel) is
  labelled.

A node changes through `scripts/process/gate_modes.py`, and only there: the
append-only record `docs/process/gate-changes.local.jsonl` sets each gate's mode
— `block` (default), `shadow` (runs and records, never blocks), `sampled`
(runs on a stable share of commits, never blocks) or `off`.

- **Weakening** needs an owner decision line, every time, in this release.
  Core gates and the mandate's `guardrails.protected` gates cannot be
  weakened at all.
- **A weakening counts once it is on the remote integration branch**
  (`origin`'s default branch, never a local `main`, which at pre-push time
  may be the very commit pushed); a branch cannot weaken a gate for its own
  push, nor un-protect one in its copy of the mandate (the base's
  `protected` list holds too). Without a remote, no weakening counts. A
  restore counts at once — in the working tree that holds it; merge it
  promptly so every other checkout blocks again too.
- **The sentinel** (`gate_modes.py sentinel`, deterministic, run daily by
  the steward) only restores: a shadow or sampled gate that failed on a
  clean commit, and every still-active weakening that touches a breached
  guardrail (`guardrails.limits` in the mandate), newest first. Newest
  first is containment, not a claim about the cause. A restored gate is
  locked until `unlock` records a triage. It reads the gate event log of
  the checkout it runs in: runs on other hosts, in CI (whose log ends with
  the runner) or on a dirty tree are not seen — run it where the gates run.
- **A new gate** can be observed first: `weaken GATE --to shadow --observe`
  (owner line as always) lets its failures stand, so false alarms are
  counted before it blocks. Never for a gate that used to block. The
  sentinel restores an observed gate neither on its own failure nor on a
  breached guardrail: it never blocked, there is nothing to roll back to.
- **A new template gate starts observed.** A gate on the runner's
  `OBSERVE_FIRST` list (today `ui-check`) begins as if its first record were
  `shadow --observe` — the default lives in `gate_modes.fold`, the one place
  modes come from, so `status`, the runner and the sentinel agree.
  `gate_modes.py restore NAME --reason …` arms it. A project gate of the same
  name in `gates.local.json` (here or on the integration branch) keeps its
  own mode; dropping it needs a record for the name — the gate runner is red
  (`gate-handover`) until one says whether the template's gate blocks or
  observes.
- **The record** lives in `docs/process/gate-changes.local.jsonl`, under review
  like any process configuration; the owner line in it is text, and review
  is what backs it.
- **A new check** is new executable behaviour: it comes in through the
  project's normal code review. Setting a reviewed check's mode is
  configuration. Running a check without blocking does not make it
  harmless — it can still change files or call a service.
- **The rule budget.** Every rule costs in every work: a check runs, a
  record is written, a reviewer reads it. A new rule or check therefore
  names its expected yield — the failure it stops and roughly how often.
  A check that over eight weeks never blocked alone and found no confirmed
  defect (`nodes`, triage) is a candidate for removal — but only when the
  event log covers those eight weeks and its blocks are triaged; otherwise
  the answer is "unknown", not "candidate".
- **Evidence for weakening** is triage, not raw blocks (`nodes`; failures in
  shadow or sampled mode count apart, as what the gate would have stopped). Keep a
  residual sample (`sampled`) rather than `off`; `off` wants a replacement
  shown on known failing inputs, or the owner's explicit judgement. Never
  argue a rare, severe class (security, destructive changes) from "no
  catches in the sample".

Not every node is a gate. **Plan drift** (`scripts/process/plan_drift.py`)
is asked by `dispatch.py start --phase execute`: for each active plan the
issue declares, how many commits the integration branch has gained since
the plan was last written, and how many of them change a file the plan
names. A plan hundreds of commits old costs the worker its first hour, or
gets built against code that is gone. The node writes a `plan-drift` line
to the same event log, so `nodes` weighs it like a gate and `flow` shows
each issue's last verdict. Its mode and limits are the mandate's
(`plan_drift`: `mode` shadow | warn | block, `max_touching`, `max_behind`);
it starts in `shadow`, whose events calibrate the limits. `warn` tells the
steward and puts a re-check note into the worker's prompt; `block` refuses
the start until the plan is refreshed (the plan phase), or the steward
passes `--stale-plan-ok`, which the event records. The mandate is the
owner's file, so the owner turns the node up — on the shadow evidence.

**Steering** (`steering` in the mandate) sets the limits the steward and the
weekly pass apply to the flow of work, each optional — a missing key is no
limit, a wrong one is named and ignored (`optimize.steering`, the one reader):
`tracks` (name → description; `process` is the fixed track of process work),
`wip_per_track`, `process_issues_in_progress`, `process_share_max` and
`process_share_window_weeks` (read by `share` and the tower), `kit_update_cadence_days`
(read by `template_update.py --dry-run`), `growth_max_commits` and
`growth_max_days` (the "split or finish" note). `dispatch.py start` holds a
first start to its track's limit (`tower.md`, "Work-in-progress limits").

Two briefs run the loop, in any harness: `improvement-weekly.md` (the
steward's weekly pass: last prognosis, a few triaged blocks, blind spots,
one ranked action) and `improvement-monthly.md` (a fresh, advisory review
of the graph, the decisions, the signals and the guardrails).

## Roles

Two standing roles carry the loop. Independent reviewers and specialised
workers join for bounded tasks; scripts collect and compute the numbers.

| Responsibility | Steward (this project) | Process maintainer (the process source upstream) |
|---|---|---|
| Coordinate the project's development | owns it | supports with process mechanisms |
| Notice operational problems | records bottlenecks and their impact | analyses recurring causes |
| Prioritise improvements | the project's needs and capacity | technical process work and its generic value |
| Build process changes | commissions and coordinates | owns them in the process repository |
| Project-specific changes | commissions project workers | supplies interfaces and recommendations |
| Generic usability | supplies the project's requirements | owns it |
| Rollout in the project | coordinates update, pilot and rollback | supplies a versioned change and migration notes |
| Judge the effect | owns the project's adoption decision | owns the analysis and the mechanism's improvement |

Both roles are sessions that restart. What makes them standing is the
record: decisions and evidence live in files, messages only coordinate.

- **The steward** stays a coordinator: it never implements, reviews,
  attests or certifies (`verification-independence.md`). Its prioritisation
  concerns this project; it creates no obligation for the process core.
- **The process maintainer** may decline a proposed generalisation and
  recommend a project-local solution, and may start work that keeps the
  process maintainable and portable even when no project reports a defect.
  Its role is described where the process is maintained, not in every
  project that uses it.
- **Nobody signs off their own change.** The record names its
  `implementer`; the review before the trial and the adoption decision are
  someone else's — `optimize.py` refuses both from the implementer.

## Placement

Every proposal gets a reasoned placement before it is built:

| Placement | Where | Example |
|---|---|---|
| `core` | the process core | experiment states, hand-over contract, validity of evidence |
| `module` | an optional process module | a dependency graph, more measurement adapters |
| `config` | the project's configuration | budgets, model policy, quality floors, concurrency limits |
| `project` | the project itself | deployment integration, domain acceptance checks |

For `core` and `module` changes: no project paths, infrastructure or
business rules built in; project values come through existing or clearly
defined configuration (`*.local.json`); optional capabilities stay optional;
the change is proven in a minimal project without the project's extensions
and in every affected supported variant (harnesses, CI adapters, module
sets); existing contracts and migrations are honoured; a new abstraction
needs a demonstrated reuse. A change can be right for this project and wrong
for the core — then it is built locally.

## The record

One file per improvement: `.process-work/optimizations/OPT-NNNN-<slug>.md`,
created by `uv run scripts/process/optimize.py new --title … --mechanism …`.
Its header carries the machine fields, its sections the substance. The
record is **plain Markdown** — no HTML or comment (not even in inline code:
write `a < b`), no code fence, no link reference definition, no line break
but `\n` — so what the tool reads is what a reader sees; placeholders are
`TODO` paragraphs. The header holds `key: value` lines, the Log only
the lines `optimize.py` writes, and the Log is append-only; below
`## Result` only Result, Decision and Log stand as headings; a heading or
header field that appears twice is a problem; names are compared without
case or spacing (`Maintainer` is the `maintainer`).

| Part | Holds |
|---|---|
| header | `state`, `responsible` (who decides the project's trial), `implementer`, `mechanism`, `placement`, `flag`, `select`, `until`, `budget-tokens`, `budget-hours`, `issues`, `upstream`, `supersedes`/`superseded-by`; `spent-tokens`/`spent-hours` as the trial runs |
| Observation | affected issues, what was observed, evidence and its data quality |
| Hypothesis | the suspected cause and why the change should help |
| Placement | core, module, config or project — and why there |
| Trial | baseline, process version, which work is in, exclusions |
| Limits | budget, duration, quality floors, stop conditions |
| Criteria | success criteria: metric, minimum n, minimum effect |
| Generality | affected supported variants and the checks that prove them |
| Rollback | how use stops, and the safe way back for code or data already changed |
| Result | measured against the criteria: time, tokens, interventions, escapes, upkeep |
| Decision | adopt, reject, roll back, or continue in a new record |
| Log | one dated line per transition, `REVIEWED` and `FROZEN` lines |

The record is the one place of an improvement. Implementation issues may
live in different repositories and are linked from it; the steward owns the
project's decision in the record, the process maintainer owns the generic
adoption in the upstream issue and release. Each decision has exactly one
owner.

A record that answers a measurement milestone (`due_measurements.py`)
carries one line `milestone: <id>` in its free text, not in the header —
the header holds `key: value` lines only. Without that line the milestone
stays due: fail-loud, not silently done.

### States

`proposed` → `designed` → `piloting` → (`stopped` →) `evaluating` →
`adopted` | `rejected` | `rolled-back` | `superseded`; a proposal can be
`rejected` before it runs. `optimize.py move <record> <state> --who …
--because …` writes a transition only when the state's needs hold:

- `designed`: Observation, Hypothesis and Placement filled; `placement` set.
- `piloting`: a mandate exists; Trial, Limits, Criteria, Generality and
  Rollback filled; `select`, `until` (within the mandate's
  `max_pilot_days`) and both budgets set; a `REVIEWED … pass` line on exactly
  these terms by someone other than the implementer
  (`optimize.py review`). The move writes the `FROZEN` line.
- `adopted`: Result and Decision filled; by the owner, or by the steward
  where the mandate allows it; never by the implementer.

`optimize.py check` and `active` re-derive state, review, mandate, and freeze
integrity directly from the record and git history (so hand-edited states,
altered frozen terms above `## Result`, or removed Log entries fail closed;
only `state`, `spent-tokens`, `spent-hours`, and `superseded-by` may change
after `FROZEN`). An experiment does not ease its own criteria; new criteria require a new record that `supersedes` this one.

### Bounded use and rollback

A process change under trial ships behind a flag, off by default — every
other project keeps today's behaviour. The mechanism asks
`optimize.py active <flag> --issue N --tier T --class C` (or imports
`optimize.active`), and the answer is yes only while exactly one `piloting`
record carries the flag, its terms are intact, today is not past `until`,
and the work matches `select` (`issues=…`, `tiers=…`, `classes=…`,
`parity=odd|even` for a concurrent control group, or `all`). Every doubt
reads as off.

Rollback has two steps. **Stop use:** move the record to `stopped` — the
flag is off at once; anybody may stop an experiment, because stopping is the
safe direction. **Undo effects:** code or data the trial already changed
needs its own safe way back, written in `## Rollback` before the trial
starts.

## Decision rights

A one-time **mandate** (`docs/process/optimization.local.json`, from
`optimization.example.json`) states the project's goals, floors,
budgets and the steward's rights. Without it, analysis is allowed and a
trial is not.

| Decision | Who |
|---|---|
| Reprioritise work within the existing rules | steward |
| Investigate and build improvements | process maintainer (upstream), project workers (local) |
| Start a trial within the mandate | steward, after the independent review |
| Take a change into the process source | process maintainer, through that repository's review and release path |
| Stop a trial whose stop condition is violated | anyone — the steward, the owner, an automatic guard |
| Lower a quality floor, widen the mandate, raise a budget | the owner |
| Change fundamental product or compatibility promises | the owner |

The mandate is a process file: a change to it is the owner's decision and is
reviewed like any change to the process configuration.

## Measuring honestly

- Keep measured values, estimates and missing values apart.
- Compare like with like: comparable issues within this project.
- Count failed and abandoned attempts.
- Name changes in task mix, model, host or test procedure during the window.
- Attribute later defects afterwards (`Regression-of: #N`).
- Report **inconclusive** when the data cannot carry a decision — below the
  minimum n fixed in the Criteria, the result is inconclusive by rule.
- Generalise from one project only with a stated reason why it transfers.

Telemetry writes monthly `observations-YYYY-MM.jsonl` files in the Git common
directory. Worktrees of a clone share these files. Coverage is `observed` when
a file was read. The reader counts invalid rows and torn tails, and lists
committed REVIEW lines without a matching write observation as `unobserved`.

- `process_kpis.py attest` uses UTC half-open windows. The rate is mechanical
  refusals per `(work, head)` chain. It includes dry runs and eligible armed
  bundle and push refusals and shows shadow observations separately. Save
  the baseline as JSON and pass it to the later window with `--baseline`.
  A successful dry run records the outcome `would-write`. It counts in the
  chain denominator and leaves the REVIEW line unwritten.
- `process_kpis.py owner-touch` counts newly committed owner lines on the
  integration branch by UTC ISO week and divides by the issues whose plans
  changed that week. Five exposed issues are required per sample.
  Compare the last two completed ISO weeks before arming with completed
  weeks after arming. Two weeks above the baseline produce a weekly advisory.
  The local tower shows the weaken command for the owner to decide on when
  the last completed week exceeds the baseline by more than 20%.
- Run `process_kpis.py cohort freeze` after 25 qualifying product issues close
  following adoption. Commit `cohort.json` in `docs/process` and validate it with
  `process_kpis.py cohort check`. The optional tracked `kpi.json` in that directory
  uses `product_labels` (empty accepts any) and `exclude_labels` (defaults to
  `type:process` and `type:finding`).
- `process_kpis.py outcomes` follows explicit `Introduced-by:` and
  `Duplicate-of:` links. It counts each root once when filed after delivery
  and within 30 days, and marks deliveries still inside that horizon
  preliminary. Device AC waiver counts use the plan and provenance at issue
  closure.
- `process_kpis.py yield` joins review findings with their report authors,
  grouping ambiguous joins. `process_kpis.py waste` shows recorded train
  attempts and suite time. `process_kpis.py losses` shows blocking owner wait
  within measured idle spans and reports response time after proceeding
  separately. Missing measurements carry a reason.

These commands and observations require the `telemetry` module.

### Nightly schedule

The optional `nightly` object in `kpi.json` under `docs/process` declares
when each job is expected. The `since` date is inclusive. Use `"daily"` or a list of
three-letter lowercase weekdays.

```json
{
  "nightly": {
    "since": "2026-01-01",
    "jobs": {
      "full": {"days": "daily"},
      "integration": {"days": ["mon", "tue", "wed", "thu", "fri"]}
    }
  }
}
```

Schedule jobs separately in your scheduler. The cockpit reads the last 14
calendar days by default and excludes today's date. A date counts as judged
if at least one attempt went green or red. The latest judged attempt supplies
the daily verdict. Without a judged attempt, the last outcome or an absent
attempt explains the missed date. The daily target is 12 of 14 and other
schedules target at least 85% of scheduled dates. Fewer than 10 scheduled
dates give an inconclusive result. See [testing.md](testing.md#nightly-coverage)
for the built-in and project commands.


Starting points, set in the mandate and calibrated against the baseline:
about 20–30 issues for a first bottleneck analysis, 30 days of follow-up for
escapes, one live trial per project at a time (`optimize.py check` refuses a
second piloting record, whatever its mechanism or flag), and an optimization
budget of about 10 % of the measured tokens and execution time over 30 days,
setup counted apart. Small samples prove nothing about rare severe defects.

Every loop has a success criterion, a time and token budget and an exit
rule. The existing diagnosis and review round limits stay in force.

## Rhythm

The steward runs `optimize.py status` and `optimize.py check` in its daily
housekeeping, not on every tick: an expired trial is moved to `evaluating`,
a budget overrun stopped, a broken record fixed by its responsible. The
analysis itself is cheap reading (`process_kpis.py flow`, `report`); it must
not cost more than it saves.

## Not a gate yet

The rules above are enforced where they are used: `active` turns a tampered
or expired experiment off, `move` and `review` refuse. A project that runs
experiments may register `optimize.py check` as its own gate in
`docs/process/gates.local.json`. Whether the check becomes a core gate is
decided once real experiments have run.

## Done means

**Effective for the project, placed in the right repository, independently
reviewed, and proven for the affected generic scope.** A positive trial in
one project does not prove portability; a correct release of the process
does not prove value in the project.

### Arming the form gate

`form-strict` starts in shadow. New plans and reports carry the marker from
`form.py plan new` and `form.py report new`. The bundle diagnoses incomplete
legacy plans and records them as ineligible. A project with its own gate
named `form-strict` needs to rename it. Push stamps from before the update
are renewed on the next push.

1. Wait until the critical hold has run for 14 days. Commit the cohort from
   `process_kpis.py cohort freeze` and verify it with `cohort check`.
2. Save the previous 14 days as JSON with
   `process_kpis.py attest --since START --until END --json`. Require at
   least 40 chains from at least five issues, a positive baseline rate and
   at most 10% unclassified. Use `process_kpis.py owner-touch` to capture
   owner touches per exposed issue. Keep shadow when telemetry is absent
   or the baseline is inconclusive, and record the reason in the weekly report.
3. Arm with `gate_modes.py restore form-strict --reason "form gate pilot, baseline RATE"`.
   Measure the next 14 days with `attest --baseline FILE`, then observe for
   30 days. Compare with the baseline for a 50% reduction in mechanical
   refusals per chain and no increase in owner touches per exposed issue.
   The weekly report shows the rate, `would_refuse`, and owner touches.
4. A rollback trigger gives the owner
   `gate_modes.py weaken form-strict --to shadow --decision "owner …" [--hold-until YYYY-MM-DD]`.
   Commit the owner record to the integration branch. The sentinel respects
   the hold date in UTC, which defaults to 30 days after the record.
   `gate_modes.py status form-strict` shows the effective mode, its source
   record and the hold date.

Record judge metadata with `form.py finding effect REPORT --n N --property PROPERTY
--effect EFFECT` or `form.py ac meta PLAN AC-N --source SOURCE --verified LEVEL --kind KIND`.
An optional `--repeat-of` records a finding ID. The judge counts unresolved
IDs and incomplete metadata without using them to decide a verdict.
