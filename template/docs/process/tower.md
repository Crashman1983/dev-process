# The tower — situation table for parallel work

Several agents in several worktrees on one clone fail in ways nobody sees
until merge: two branches on the same owner, a worker looping on a busy
lane, a gate red for days, a plan without an issue that no gate can find.
The tower makes that state one computed table instead of thirteen
conversations.

    uv run scripts/process/tower.py                 # short text
    uv run scripts/process/tower.py --json          # the full table
    uv run scripts/process/tower.py --min-severity high

## What it contains

| Section | Source | What an orchestrator does with it |
| ------- | ------ | --------------------------------- |
| `worktrees` | `git worktree list`; ahead/behind the integration branch; paths in flight (merge-base…HEAD); dirty files; minutes since last commit | who is working where, how far from main |
| `overlaps` | intersection of in-flight paths between worktrees (file: high; same directory: low) | decide phase-of / supersede before both push |
| `plans` | active plans and `specs/*/plan.md`: tier, issue, `DECISION` count, `design-contract:` binding, waiver | what is planned, what lacks a ledger |
| `reviews` | today's `REVIEW` passes and blocks by work id | what cleared today |
| `gates` | the runner's red ledger with age, and for a gate the runner killed at its timeout the phase that was slow | chronic reds |
| `lanes` | `scripts/lane.py status` where the project has it | who holds the test lanes |
| `balance` | the last 7 days on the integration branch: commits touching only process records, mixed, product only; landed changes carrying product code | whether the process outweighs the work it guards |
| `reports` | the latest `report.py` line per worker | state each worker claims, and how long ago |
| `sessions` | every worker `dispatch.py` started: phase, model, where (tmux window or pid), alive, last printed line and when | the look at the workers; `dispatch.py log <branch>` for more |
| `questions` | open `DECISION NEEDED` lines in active plans | what a worker cannot decide — the steward decides a technical one or asks the owner ("A worker's decision partner", below), answered as a `DECISION` line (a question kept in place and marked `(answered …)` before its colon counts as answered too) |
| `vetoable` | questions a worker proceeded on its recommendation (`owner_questions.py ask`): question, options, the chosen one, the veto window, merged or not, state, the owner's commands | what the owner can still veto ("A worker's decision partner", below) |
| `owner_examples` | committed branch tips with critical holds, pending elevated examples or read failures | give the owner the confirmation previews or the restore instructions ("Confirming owner examples") |
| `findings` | deterministic, each with a *because* | the list to act on |
| `umbrellas` | committed umbrella groups with part states, local caps, observed plan and code verdicts, and local runtime | coordinate each open part and archive closed packages |
| `--wait`, `--section` (flags) | `--wait [--timeout S] [--states a,b]` blocks on this host's reports file and prints each new matching line as JSON (exit 0; 3 on timeout; 2 outside a clone); with `stale` among the states it also ends on a live session silent too long, with `prompt` on a tmux session at a permission prompt (below); `--json --section NAME` (repeatable) prints only those keys | the steward's harness-neutral watch (`/tower`); a small read instead of the whole table |

The text and JSON views include active [umbrella packages](umbrella.md).
Review rows show journal observations at the displayed commit SHA, using the
local branch when available and otherwise its origin tracking branch. Use
`finish` to judge clearance. Runtime sums local dispatch history and can be
unknown independently of the review rows. The driver reads both
`--json --section umbrellas --section findings`.

## Findings (deterministic)

- **umbrella-unreadable** (high) — the committed policy, part state or review history could not be read. Pause action on the affected policy or part, including when there are no group rows.
- **umbrella-closed** — all parts have landed or dropped. A lead branch can land the exact umbrella archive move through finish.
- **umbrella-integration-due** (medium) — with `umbrella.authoritative_integration`: all parts are closed, but no closing landing with a green run of the configured `merge_suite` is on the target (or the policy cannot be read). Land the exact archive move with `finish.py --apply --tests`.
- **question** (high) — a worker wrote `DECISION NEEDED … — options: …; recommendation: …` into its plan: sort it now — decide or ask the owner ("A worker's decision partner") — and answer in the plan
- **owner-veto-followup** (medium) — the owner vetoed a question after its work merged: the local branch `owner-veto/<id>` holds a follow-up plan with an open steward question; nothing reverts on its own — turn it into a work item ("A worker's decision partner")
- **owner-veto-raced** (high) — the owner's line on a branch did not merge with its work: rerun `owner_questions.py veto <id>` with the owner's words (it is idempotent and opens the follow-up branch from the integration ref)
- **owner-veto-held** (high) — a vetoed branch has an open rework line, its phase is not queued and the controller will not return it (no dispatch record, a rework session that ended with the line open, a record that is `unknown` or `remote`, unreadable reports); never shown while a live rework session takes the veto or the controller returns the session itself. Its `command` is the complete line the controller would run — `dispatch.py queue add` with issue, phase, tier, branch and the controller's brief carrying the owner's words, for every open veto of that phase on the branch; it chains `dispatch.py stop <b> &&` in front only when the local session has positively ended — for a `remote` session (stop it on its host first) or one that may still run (check it first) the finding says so and gives the queue line alone, since the record is what keeps a second session off the branch
- **proceeded-touches-protected** (low) — a question proceeded on a branch that changes protected paths: the armed train holds it for the manual train; the owner sees it before the window closes
- **overlap** (high for a shared file, low for a shared directory) — never with the integration branch, and `.process-work/` (which every branch writes) is not a shared directory
- **plan-without-issue** — Tier 2+ plan, no issue, not waived
- **plan-without-decisions** — Tier 2+ plan without a `## Decisions` section
- **plan-without-tier** — an active plan no gate can see
- **chronic-red** — a gate red for two days or more
- **stale-worker** — a branch with work (ahead or dirty) but no commit and no report for an hour (`--stale-minutes`, else `PROCESS_STALE_MINUTES`, else the policy's `stale_minutes`); a worker whose latest report is `review-pass`, `done` or `idle` is parked, not stale. When processes run in the worktree, `what` names them ("busy: claude"): a busy process is no sign of progress, so the finding stays `medium`
- **permission-prompt** (high) — a live `runner: tmux` worker whose screen shows a permission dialog (its last 30 lines below the input line: `Do you want to …`, `Allow …?`, `(y/n)`, numbered Yes/No — `dispatch.dialog_line`, the recogniser `say` uses) and printed nothing for 3 minutes (`--prompt-minutes`, else `PROCESS_PROMPT_MINUTES`, else the policy's `prompt_minutes`); names the dialog line; approve it in the session or put that one simple command on the allowlist — never a wait loop, a worker runs one simple command per Bash call. No `question-unrouted` for that session: a prompt is no question for the steward. A detached `claude -p` run never shows a prompt (a tool it may not use is refused there), so it never has this finding
- **held** (high, or medium if the phase end is unreadable) marks a local
  session whose phase ended and whose report is at least four hours old.
  The finding can appear alongside a permission prompt. Set the threshold
  with `--hold-alarm-minutes`, `PROCESS_HOLD_ALARM_MINUTES`, or the policy's
  `hold_alarm_minutes`, in that order. CLI and environment accept zero for
  an immediate check. The policy requires a positive integer.
- **remote-unreachable** — `--remote` could not fetch; the table may be stale
- **remote-residue** — unmerged branches on origin untouched for 14 days, counted not listed
- **train-hold** (medium) — a live local branch ahead of the base that the train holds by its own rule (`tower.train_holds`, the one owner the train reads too), while a later report (`idle`, `planned`) hides the hold from the reports list; a `blocked` that is the latest report is the `blocked` finding instead
- **blocked** — a worker that reported `blocked` an hour ago and nothing since
- **stale-blocked** (medium) — a worker's hold is at least 24 hours old or a later report, commit, landing or session has overtaken it. The finding gives its age, report identity, superseding facts and who acts. The hold stays in force. A steward's hold stays firm and shows its age.
- **process-heavy** (low) — more than 40% of at least 20 commits in the last 7 days touch only process records: look where the rounds go and whether bookkeeping is batched
- **far-behind** — 50+ commits behind the integration branch

**A silent session wakes the watch.** A finding waits for someone to run
the table; a worker that hangs without a report would stay unseen until
the tick. So `--wait` with `stale` among its states looks at this host's
live dispatched sessions once a minute and ends with a synthetic record
`{"state": "stale", "worker": …, "last_report": …, "last_commit": …,
"last_output": …}` for one that wrote no report of its own and made no
commit in its worktree for the same budget (the policy's `stale_minutes`,
default 60) while its phase is not over — the same rule as `stale-worker`
(`quiet_too_long`, one owner), counted from the session's start at the
earliest. `last_output` is its last printed line (`dispatch.py log`).
Each silence is announced once (`stale-announced.json` beside the reports
file): a re-armed watch does not wake on it again, and a session that
commits or reports and then falls silent again is a new episode. The
steward reads the log, then nudges or stops it (`/tower`). With `prompt`
among the states the same look ends the wait on a tmux session at a
permission prompt for `prompt_minutes` (default 3): a synthetic
`{"state": "prompt", "worker": …, "line": …, "minutes_quiet": …}` record,
once per prompt (`prompt-announced.json`), the `permission-prompt` rule.

Brainstorm papers (`design-*` plans) and waived stale plans are listed but
never findings: they are not work in flight. Only date-prefixed files,
`design-*` papers and `specs/*/plan.md` are plans; a README in the plans
folder is not.

**Threat model, honestly.** The tower and the report ledger are plain
files in `.git/`, and `tower.py` runs the project's lane script from the
checked-out tree. Code that already runs in the repository can falsify them; the tower
is evidence for a steward, not a security boundary.

## The worker protocol

Workers report state transitions with `/report` (`scripts/process/report.py`):
`planned`, `pushed`, `review-pass`, `blocked`, `failed`, `done`, `idle`. One line per
transition. A `blocked` report requires `--class` and a non-empty `--note` explaining
what blocks the work and what would unblock it. Classes are `decision` (question),
`form` (invalid form), `red` (gate or review failure), `wait` (dependency),
`infra` (infrastructure), and `other`. Older reports read as `unclassified`.
Include the reason on `failed`, too. A steward that writes a
line for a worker's branch adds `--by steward` (optional; see the controller's
`owner-proceed.blocked` row below). `failed` is a run that broke —
a crash, a timeout, a signal — and the tower lists it at high severity; `blocked`
is a question or a red gate handed over (#270). A harness whose tokens no
transcript records states them with `--usage input=<n>,cached=<n>,output=<n>[,cost_usd=<x>]`
(`process_kpis.py models` and `baseline` read them). A policy cell's
`status_file` (a path in the worktree the worker rewrites with `{"updated_at":
"<ISO time>"}`) is a third liveness signal beside commits and reports, for a
harness that writes events but no commits. `dispatch.py start` and `queue add`
take `--class <name>` to pick a task class's cell, as `policy --class` does. `pushed` is verified, not believed:
report.py refuses it until the branch is on origin with the worktree's HEAD
and, for a dispatched phase, origin has moved past the commit the phase
started from (`PROCESS_PHASE_BASE`, set by dispatch) — so a steward never
starts the next phase on a branch without this phase's work. `--force`
records an unverifiable report (origin unreachable), marked as such.
Reports live in the clone's git common
dir, shared across worktrees on the machine, never committed. A worker on
another machine reports by message; the orchestrator writes the line for it.

## More than one host

The process stays host-agnostic: the steward may run on one machine and a
detached worker (a platform build that needs its own OS) on another. The
one channel every host already has is git, so that is the transport:

- a worker publishes its reports with `report.py --sync` (or
  `PROCESS_REPORT_SYNC=1`) as a blob under `refs/process/reports/<host>`
  on origin — nothing committed to a branch, no ssh;
- `tower.py --remote` (or `PROCESS_TOWER_REMOTE=1`) fetches origin and
  those refs: branches on origin that no local worktree carries appear
  as `elsewhere` (ahead/behind, paths in flight, minutes since commit),
  join the overlap check, and can be stale like a local worker; every
  host's reports are merged, the latest per worker wins.

Starting or stopping a worker on another host stays that host's own
mechanism (an ssh command, a remote session); the steward's rule does not
change: it stops only what it started, and only after plan and decisions
are committed. Host names come from `PROCESS_HOST` or the hostname.

## Dispatch and the model policy

A phase is a session. `scripts/process/dispatch.py start --issue N --phase
plan|execute|review [--tier T] [--track <name>]` (`--track` is required on
the first start once the mandate sets `steering.tracks`, "Work-in-progress
limits" below) opens (or reuses) the branch's worktree and starts a session with the model `docs/process/model-policy.json` assigns
to that tier and phase; the project's own start command is the policy's
`command` template (`{model}`, `{effort}`, `{prompt}` are substituted inside the argv
the template splits into; the prompt is one argv element, and it begins
with the phase's slash command so the command file owns the steps).
Between phases the artifacts carry the state: the plan and its
`## Decisions` ledger from plan to execute, the bundle from execute to
review. Two runners: `detached` starts headless (output to log); `tmux` starts
a visible window under `tmux_session` (`dispatch.py list` shows state and last
line, `dispatch.py log <branch>` shows more, `dispatch.py say <branch> "…"`
types into an idle prompt and exits non-zero if blocked or unreadable,
`dispatch.py stop <branch>` stops only verified dispatch-owned processes and
refuses dirty worktrees). `max_workers` caps live sessions per host (sessions
that already reported their final phase hold no slot); held `full`/`scoped`
test lanes and lanes running on a remote host allow starts. Other held
lanes, including custom remote lanes using `PROCESS_LANE_HERE=1`, block
starts. Local starts refuse
below `PROCESS_DISK_FLOOR_GB` (2 GiB free) and warn at `PROCESS_DISK_LIMIT_PCT`
(90% used; see `train.md`), strip `CLAUDECODE`/`CLAUDE_CODE_*`, and run under
`worker_nice` (default 10).

**Effort per cell.** A policy cell is a model id or `{"model": …,
"effort": "minimal|low|medium|high|xhigh|max", "command": …}` (`{effort}`
must appear in `command` when set; dropped otherwise). Workers receive
`PROCESS_EFFORT`, and `process_kpis.py models` tracks `model (effort)`. The
model has one owner: `start` refuses if the phase's command file declares
`model:` or `effort:` in frontmatter (`model: inherit` is allowed), and the
tower flags `model-drift` when transcripts show a different model.

**Codex workers (`--harness codex`).** Requires an installed, logged-in Codex
CLI (`codex exec` + `codex app-server --stdio`) and uses
`docs/process/model-policy.codex.json` (+ `model-policy.codex.local.json`).
`--harness codex` propagates through `queue` and `chain` except across review
boundaries (so reviewer and implementer stay on separate families) — only a
harness the steward chose with `--harness` travels; a cell's or the route's is
chosen again for the next phase. Its commands pass the effort as
`-c model_reasoning_effort={effort}`; a cell without an effort takes the
policy's `effort_defaults` (review and plan review: `medium`), dropped with a
note when a project's own command has no `{effort}`. A local overlay replaces
`effort_defaults` whole — `"effort_defaults": {}` clears every default. Cells
name model ids (`gpt-6-sol`, `gemini-4-neon`), never the display names a CLI
prints. A supervisor
(`scripts/process/_dispatch_codex.py`) enforces timeouts (`review_timeout_minutes`
15, `timeout_minutes` 120), schema validation (one retry), and receipts;
reviews run read-only on a fresh bundle.

`dispatch.py handoff <branch>` verifies receipts/digests, derives independence
(`cross-model` vs. `single-family`; `--implementer <model>` when no report
exists), writes the review report, runs `attest.py --dry-run` + `--commit`,
and pushes the attest commit itself (`<commit>:refs/heads/<branch>`, no tags,
no submodules, no force) through the project's pre-push hook; an inherited
`PROCESS_SKIP*` or a gate hook in `SKIP` is dropped for that push. Right
before the push and again right before `review-pass` it checks, under the
slot lock `stop` holds while it removes the record,
that the session record is still this run, the worktree is on the branch at
that commit and clean (every untracked file and submodule counted; an
assume-unchanged or skip-worktree flag refuses), and no owner veto is open
(unreadable counts as open); a revocation leaves the attest commit on the
branch (`push_error: revoked: …`) and turns the row into `blocked`. Every row
the handoff appends is written only while the session record still names this
run: a stopped or replaced run's outcome (a revocation, a hook refusal) stays
in its own `handoff.json` (`unreported`; the autopilot's own `blocked` in
`autopilot-unreported.json`), so the next session never reads it as its own. The pushed commit is the one the attest made: its parent is the
reviewed head and it changes exactly the announced attestation (the report,
one journal shard with the REVIEW line it adds, the announced plans) and is
recorded in `intent.json` right after the attest — a stopped handoff publishes
only that recorded commit, never a later, amended or merged HEAD, and one
stopped before recording it stays unpublished (a v2.133 handoff, whose intent
names no plans, is finished when its plans only gained records). A push counts only when git exits 0 and origin's
branch is exactly that commit; an unreadable origin after exit 0 is re-read on
the next handoff without a second push, and a saved success is replayed only
while origin is still exactly that commit. A foreground `handoff` pushes like
a manual push (the terminal's stdin, the caller's process session — a
credential prompt still works); the autopilot's push has no stdin, its own
process group, and is killed with its hook children past its timeout. Not
claimed: a push in flight is not recalled, and a veto written between the last
check and the row may still see the row (the chain's veto row reads it). A
steward hold before a review push is not read, and a `start` that replaces the
session between the last check and the row is not fenced.

A supervised review that fails without a readable
result records its invocation, work, round and reviewed head in
`<records>/codex/unavailable.jsonl`. Eligible launch refusals include a
missing CLI on PATH or a provider login refusal. Configuration refusals
remain diagnostic. A stop, deadline, unknown outcome or readable result
keeps the review on the normal refusal path.

The tower shows `review-fallback-available` for the latest qualifying
invocation at the current head when the integration range contains no block
for the work. The steward or owner can run `dispatch.py fallback --work <id>`
(with `--plan-review` for a plan review). Dispatch requires measured author
family evidence and a runnable review cell of that family. It commits
`skipped cross-model work=<id>: <harness> unavailable <row-id> — <reason>`
to the active plan, pushes the branch fast-forward and starts the review on
the published commit. A rejected push leaves the skip commit locally and
exits before launch. The command is explicit. With telemetry enabled,
`process_kpis.py independence` counts successful fallback launches in the
selected window. Tower matches each skip to the named harness's rows and
continues to flag `codex-block-overridden`.

**Antigravity workers (`--harness antigravity`).** Uses the installed, logged-in
Antigravity CLI (`agy`) with `docs/process/model-policy.antigravity.json`
(+ `model-policy.antigravity.local.json`) and Gemini 4 defaults (`gemini-4-hydrogen`,
`gemini-4-neon`, `gemini-4-carbon`; `gemini-3.5-flash-lite` for `[mechanical]`).
Brainstorm, plan and execute (fix, build) run interactively in `tmux` (`agy -i`):
only there does agy enforce grants. Each run gets its own session settings
file (`--settings`, under the git common dir, removed with the run) that
trusts its worktree only and grants what its phase's prompt and skill name —
read in the worktree, the read-only git and text commands, the phase's process
scripts in every spelling the text uses; a writing phase also writes its
worktree, commits and pushes its own branch to origin. Not a security
boundary: a test runner runs any code, a prefix bounds no trailing argument,
and a granted commit can pass `--no-verify` — only server-side branch protection
holds `main`.
More grants go into `allow_extra.<phase>` (no wildcards, paths inside the
worktree, a push only to the run's branch). A grant dialog agy still shows is
recorded as the record's `pending_prompt` (`dispatch.py watch-prompts`, run by
`autopilot` — run it at least once a minute, or the grace is measured late);
one that stood `grant_grace_minutes` (2) from first sight, and still shows the
same target when read again, stops the run with a `failed` report
`needs grant <target>` (`needs grant trust <worktree>` for the trust dialog) —
the record stays when the stop cannot be confirmed. An agy review runs under the Codex supervisor in
print mode with the output schema (`--output-format json --json-schema`,
`review_timeout_minutes` 30), inside a bubblewrap sandbox: the host read-only,
its own pid/ipc/session namespace, the steward's tmux, the session bus,
agents and container sockets hidden, one private scratch folder as `TMPDIR`.
The network stays (the provider needs it) and abstract sockets are a
residual; without `bwrap` an agy review is not routed. A failed agy review
uses the same fallback evidence store with `harness: antigravity`. Repositories rendered with `harness: antigravity` or `claude+antigravity`
also install `AGENTS.md` and native `.agents/skills/<name>/SKILL.md` commands so an
Antigravity CLI session can run `/tower` (the steward), `/plan`, `/execute`, or `/review` directly.

**Review routing.** A local review started without `--harness` runs on the
first harness of the base policy's `review_routing.review` (a plan review:
`.plan_review`) that is set up on this host (policy file and CLI; agy also
needs `bwrap`), can take the review with its effective cell and command, and
is of another family than every author model the reports measured. Each
skipped candidate is named in the record's `route` (`absent`, `missing`,
`invalid`, `ineligible`, `class`, `multi-plan`, `unclassed`, `author-family`,
or `unavailable` after a refused launch). Dispatch can route once more to
another eligible provider. A qualifying provider refusal with no remaining
candidate leaves a fallback offer. In the other no-candidate cases the base
harness runs as `none-other`, a residual the attest evidence judges.
`--harness` always wins (`reason: steward`). After a fresh render or `copier update`,
a passing plan review queues execute by default. To keep the former Tier 3 lens,
set `review_routing.plan_review_also` to `{"from_tier": 3, "harness": "claude"}` in
`docs/process/model-policy.local.json`. The lens binds the
plans' blob ids. A changed plan replaces the lens with a new plan review in the same
queue save. An unavailable lens harness lets execute proceed (residual), and a
configured lens that fails blocks like any review. A supervised review's handoff writes
`intent.json` before its attest commit (only an announced commit is ever
finished after a crash) and records `reviewed_head` in its receipt.

**Model by task class.** A task line may carry a class as a bracket token
after its id, beside `[P]` and `[US1]`: `[mechanical]` (zero-context, exact
paths), `[design]` (an interface, a data shape, a trade-off), or another
class the policy's `classes` defines; unmarked is `standard`. The class row
wins over the tier's cell — at every tier, so a `[mechanical]` task in a
Tier 3 plan runs on the cheaper model on purpose — and the tier over
`default` (`dispatch.model_for`, the one owner of the precedence);
`process_context.py` names the next task's class and resolved model.
A subagent spawn names its model from `dispatch.py policy [--tier T]
--class C` — the harness default is not a choice. Review and refutation
strength never follow the class: they follow the tier
(`verification-independence.md`).

**Handoff is separate from model selection.** `/plan` owns each packet's
`delegate | retain-context` choice and its context-cost criteria; `/execute`
owns the evidence, the serial integration and any escalation. A class names
the model a delegated packet runs on — a role, not a claim of equal
capability across families. Retaining the current context never changes the
session's model; a larger model for a handoff needs a specific reason —
neither the parent plan's tier nor an infrastructure failure is one.

A worker's decision partner is the steward: its start prompt says so, and
names the live channel when the policy sets one (`decision_channel`). A
question goes into the plan as `DECISION NEEDED` with a `blocked` report,
and the steward sorts it. *The steward's:* a technical question — how, not
what — it decides, records as `DECISION <date> steward: <what> — because
<why>`, and tells the owner in at most two plain sentences what it decided
and what that means for them; the owner may overrule. *The owner's:* a
question that touches a product principle, a goal or a priority beyond
the existing rules, taste (UI/UX), product or compatibility promises, costs
or risks the owner carries, or is destructive (deleting branches or data
included), and every step a gate or tool takes only on the owner's word — a
`DECISION <date> owner: …` line (round cap, review waiver), `attest.py
--exception`, `--over-wip`, widening the mandate, floors, budgets, a
release. The steward never writes an `owner` line or takes such a step for
itself. It asks the owner at once, in the owner's terms, not the worker's:
the frame in everyday language (what the work is for, why it stopped); for
a process question the flow it sits in, with "we are here"; per option the
consequence the owner would feel (time, cost, risk, what users notice),
with no formula, internal ID or term left untranslated; the recommendation
first; for a UI/UX question a visible draft — the one thing the question
waits for. Issue and branch go along as references, not as the
explanation. On a UI/UX question the steward gives its own `Usability:`
verdict and a fix, or an A/B with its pick — never a bare option. Where the
answer departs from the reference board or an owner-approved draft, the
worker builds nothing (`DECISION NEEDED`) and the steward shows the owner a
before/after (the current AFTER and a draft of the fix) before anything is
built. A reviewer's `Usability: limited` the steward either sends back as a
fix or accepts with its reasons as `DECISION <date> steward:
usability-limited work=<id> after=<id7>,… — <reasons>` (an owner grant,
#498: it covers only the AFTERs it names, a new render voids it; `not
usable` is never accepted). That line is a decision, not a review: the
steward still writes no REVIEW line and no report.

*Recommendation and veto window.* A worker that has a question for the owner
does not wait for the steward: in brainstorm, plan or execute (not quick) it
writes the owner form with its Write tool to a scratch file (the prompt's
temp space, never the plan) and runs `owner_questions.py ask --plan <plan>
--file <file>` (`--stdin` for a caller that may pipe); `ask` inserts the
block into the plan's `## Decisions` and commits it, so the plan stays
unedited until then (a plan with uncommitted edits is refused):

```
- DECISION NEEDED <date> owner: <question in plain words>
  - frame: <what the work is for, why it stopped, where in the flow it stands>
  - option A: <label> effect: <what the owner would feel: time, cost, risk, users>
  - option B: <label> effect: <…>
  - recommendation: A <why>
  - reversible: yes — <why undoing it is an ordinary code change> | no — <why>
```

`ask` gives the question an id (`q=<10 hex>`, the last field of every line it
writes) and commits the plan. Only a well-formed block that the worker
declares reversible, whose text names no owner step or irreversible class
(a cap, a waiver, an exception, a release, a budget, the goal or scope, data
and migrations, secrets, costs, a deploy, a publication, an owner-approved
basis, the policy's `owner_veto_words`) and whose branch changes no
protected path, proceeds: the line becomes
`DECISION <date> proceeded-on-recommendation (veto until <YYYY-MM-DDTHHMMZ>,
phase <p>): option <L> (<label>) — <question> — q=<id>` and the worker goes
on with its recommendation. Code can only make a question irreversible, never
reversible; unsure, malformed or unreadable waits as an open `DECISION NEEDED
<date> owner:` with a `blocked` report, as before. The window is
`owner_veto_hours` (policy, default 24, 1–336) from the proceed; the merge
does not wait for it. The tower's `vetoable` section shows each proceeded
question with its commands. `owner_questions.py digest [--umbrella <stem>]`
puts every open owner question in one message: the proceeded ones with their
veto window, the waiting ones and the holds that ask the owner, each with its
recommendation. It only reads; it answers nothing. Only `owner_questions.py veto <id>` and
`owner_questions.py answer <id> [--option <L>]`, with the owner's own words
(`--text` or `--stdin`, `--via session|bridge|…`), write an `owner` line for
a question id — a q-id `owner` line never backs a round cap, a review waiver
or an owner decision in the attest evidence; those keep their own lines and
`attest.py --exception`. A veto before the merge writes an open
`DECISION NEEDED <date> rework: owner veto — redo the <p> phase without
option <L>` line: train and finish hold the branch, and the controller
returns the phase to a new session once the running one ended (it never
types into a live one). The rework session marks the line answered in one
spelling only, the mark right after `rework` and the rest of the line kept:
`DECISION NEEDED <date> rework (answered <date>): owner veto — …`; a mark
anywhere else reads as malformed (`unknown` for the steward). Only the rework session marks it: the
steward never decides, marks or rewrites a `rework` line (the tower's `question`
finding for one says so), since a mark alone closes the veto with no rework done. A veto after the merge (W2) makes a local branch
`owner-veto/<id>` with a follow-up plan holding a steward question; there is
no automatic revert. A late veto (after the window) is recorded the same way
and marked ` (late)`. Two controller rows act on these lines:
`owner-veto.return` stops an ended session of a vetoed branch and queues the
phase named in the rework line once — never the rework session itself, and
never forward: a session before that phase (a plan before an execute veto)
runs its own row with its review and gates, and the next session of the
vetoed phase is the rework session — and `owner-proceed.blocked` takes a
`blocked` worker whose only open question is one reversible owner question,
spelled exactly as the form above (`- DECISION NEEDED <date> owner:`; any
other spelling stays the steward's), converts it to a proceed once and
queues the phase again. It takes only the worker's own `blocked`: the line
`report.py` wrote from the branch's checkout (its `branch`) in the phase
dispatch started (`PROCESS_PHASE`). A steward that holds a branch for the owner
reports `report.py blocked --class other --worker <branch> --by steward --note "<reason>"` (`--by` is optional
and recorded only when given), and that hold — like any line that cannot show
it is the worker's — is never converted. Only the latest report counts, so the
firm stop stays `dispatch.py stop <branch>`; a question that must wait for the
owner is written `reversible: no`. A fact either row cannot read shows as
`unknown: <why>` for the steward.

`owner-answer.blocked` queues the same phase when the owner answers the pinned
question with an option and the local waiting session has ended. The controller
checks the answer's parent and the committed question before queueing. It checks
the answer commit and latest report again before launch. A new report or a
same-second tie leaves the decision with the steward. The session ends on its own.

The tower flags a live worker that printed
nothing for 30 minutes while its phase is not over: `waiting-for-input`
when it routed its question (an open `DECISION NEEDED`, a `blocked`
report), `question-unrouted` when it did not — then the question sits on
its screen, where nobody reads it. "Its phase is over" and "its own report"
are dispatch's answers (`phase_over`, `session_report`), the ones `chain`
acts on — the tasks read at origin as last fetched, no network. When the
phase end cannot be read, the finding is still raised, at medium. A worker
on another host shows no screen here; its reports speak for it.

The controller stops a `planned` plan session and queues `execute`
once the process gates are green on the plan's worktree and a Tier 2+ plan carries its plan
pass — at Tier 3 it first queues a plan review (`review --plan-review`), whose
pass queues execute. A `start --phase review` without the flag is a plan review
on its own when the branch changes nothing beyond plans and bookkeeping and an
own Tier 2+ plan has no pass for its current text (`plan_review_due`;
downstream two sessions started for a changed plan stopped with "no code");
stops a `pushed` execute session and queues `review` once the branch's plan on
origin is readable and has no open task (`pushed` comes at the first push) and origin carries
code beyond the last attestation (a commit recording a REVIEW line — an
attestation-only push reviews nothing); stops a `review-pass` review session
once its attestation is on origin. `blocked`
queues nothing: the steward decides. A plan that gained `REPLAN … rebuild`
after a blocked round invalidates its prior plan review pass and requires a
new plan review before execute resumes (mandatory rule 4): `dispatch.py start`
refuses `execute` (and `chain` refuses to queue a code review) until a fresh
plan review passes covering the rebuilt plan (`REPLAN … increment` keeps the
prior plan pass intact). A report older than the session, a worker with
uncommitted work, or a pane tmux cannot be asked about is left alone. A
chained stop keeps the worker's report. `dispatch.py queue add` queues a phase
by hand, `dispatch.py queue list [--json]` inspects it read-only, `dispatch.py queue move`
and `dispatch.py queue drop` reorder or remove one entry under the same queue lock
(selected by 1-based `--index` or canonical `--issue` + `--phase` + flags, failing closed
when ambiguous), and `dispatch.py drain` starts what may start now, in order, under a lock
(two steward ticks never start a line twice): a line the caps or lanes refuse,
or whose start fails, stays queued and does not hold the lines behind it.
Legacy entries are deduplicated by issue, phase and flags.

`service_tick.py` enables the plan-gate retry and holds. A runner-confirmed
blocking abort gets one retry on the next eligible tick at the same commit.
The controller holds a judged red for the steward and caches it against the
checked commit and session. A plan-gate form failure goes through manual
`dispatch.py say <branch>`. Ask the writer to correct the plan and report
`planned`. Use the reviewer's `class=mechanical`, named `rule=`, and
`kind=process` or `kind=test-gap` to identify a code-review form finding.
Pass the selected review report to a manual fix with `--ref <path>`.

For a Git red, repair Git and re-dispatch if checking the same commit.
For an unknown, interrupted or exhausted attempt, pause the service timer
and let the active tick finish. For an interrupted attempt, verify the
prior runner and its children have stopped. Repair the checkout, then use
foreground `dispatch.py chain` to obtain a fresh verdict. Stop and re-dispatch
as needed. Foreground checks use the legacy gate path and leave the saved
retry budget intact. The saved hold still governs later service ticks.

A code REVIEW pass published from another host can board one completed own
active plan through the train's origin route. The branch must already be in
the train snapshot, and local and published reports must be readable. The train
refreshes branch and report inputs at boarding and before landing. Keep
writing explicit phase reports for the controller and follow the existing
closing checks and `blocked`, `failed` and `done` instructions.

`dispatch.py state --json` and `tower.py --json --section controller` show
the rule selected for each local dispatch record. Each rule declares who acts,
its checks in order and the action those checks allow. The view names the first
pending check and reads local files without refreshing origin or probing
workers. Saved gate evidence includes the full last observed HEAD, outcome,
actor and retry state. The timer evaluates the checks and performs the transition.
`CHAIN_ROWS` declares each per-session rule. New rules can use the default
and no-report cells. The actor reads `_session_state` for local sessions and
`_remote_review_outcome` for the terminal remote code-review row. The
plan-gate step uses `judge_plan_gates`, where only a green verdict advances.
A resume row can declare an `Advance.effect` after the clean-worktree,
dry-run and same-session checks. The attested rows use
`HOLD_REFUSED_OFFERS` to decide whether an offer refusal holds the session.
Routine tick steps belong in `TICK_STEPS` and run under the chain lock.

To queue one deferred attempt for a local runner, add `--enqueue` to
`dispatch.py start`. The command prints the intent ID after saving it. Exit
75 means the queue or its legacy migration lock is busy. The existing timer,
or a manual `dispatch.py chain`, applies the ordinary start checks when its
drain reaches the request. Plain `start`, remote handoff and `--dry-run` use
the foreground path. Real starts that share a Git common directory serialize
admission through launch and record publication.

Read the saved intent in `dispatch.py state` or `queue list`. A held request
carries the refusal reason. An `attempting` request left after interruption
means launch is uncertain. Check the session and worktree before using
`queue drop --index N` to clear it and submitting a new request. Reconcile
or clear tagged requests before using an older queue writer.

Queue writers refuse damaged files and identify the path or row. This applies
to legacy queues too. Pause the timer and other queue writers, back up the
named file, then correct the damaged row or restore a known-good copy.
Preserve valid entries and any `queue` branch record. Reconcile an
`attempting` entry before changing its state. Check the repaired queue with
`dispatch.py state --json` before restarting the timer.

**Zero-LLM autopilot (`dispatch.py autopilot`).** Routine transitions need no
LLM session: `dispatch.py autopilot [--dry-run] [--tidy] [--tidy-hours N]
[--purge-caches]` acquires the chain lock non-blockingly (exit 75 if already
running), hands off ended local supervised (Codex, agy) review runs — a failed
or timed-out one is reported `blocked` once (with bounded one-shot
push retry and failure markers so broken runs never spam `blocked` reports),
records open worker dialogs (`watch-prompts`),
runs `chain` and `drain` under a fresh remote-head cache, and with `--tidy`
runs interval-gated host-only hygiene (`tidy.apply_host()` — merged worktrees,
merged local branches, stale `train/*` branches when no train holds its lock,
untracked old bundles, old process logs, unavailable macOS simulators; never
touches tracked working-tree files or the git index). Run it on a schedule or
hook so the Steward watches only exception/judgment events
(`blocked,failed,stale,prompt,review-pass`).

**Holds and the board (always on, visibility only).** Every exit of a tick
advances, idles, completes, or holds once: an unreadable report stream,
record scan or queue (scope `repo:<source>`), a record the chain cannot move
(`unmatched`, `unknown`, `no-issue`, an owner row's hold, a refused tail
step), an existing `launch_refusal`, a failed or refused review handoff, a
successor the chain could not queue after it stopped a worker (`handoff:<branch>`,
with the `queue add` command; closed once that successor is queued in its
phase and plan-review mode, or its record runs under a new invocation), an open worker dialog and a worker stopped on one
(`prompt:<branch>`), a drain launch refusal, an `attempting` queue entry
(held until the entry itself changes), a dropped owner resume, a code or quick-review pass that
the attested tip itself records, with no block standing there, and that no active
train takes (`ready-to-land`, scope `ready:<branch>`, keyed to the attested
tip and naming the `finish.py --apply --tests` command in the branch worktree —
with the project's full-suite command in `--tests` when no `merge_suite` is
configured; landing stays a lead act, and the hold closes once the tip is on
an integration ref),
and a supervised execute that exited 0 dirty or without the result its
record requires (scope `exit:<branch>`, bound to its invocation, start and
exit heads and dirty paths; read before the chain can retire the record, and
closed only by a later exit of the same branch; nothing is pushed). A hold is `holds.jsonl` in the dispatch
queue folder, keyed by scope, reason and input stamp: a repeated tick adds
nothing, a changed stamp or a later judgement of the same scope closes it, a
dry run writes nothing (it is a read-only preview: no folder, no lock file).
A torn journal row is skipped; a journal that cannot be read never reaches a
decision. The tower's `board` section lists the open holds;
showing one acknowledges nothing. The `decision_channel` is a worker
instruction, not a transport: the template delivers holds to the board only,
and a configured channel is recorded as not reached (an in-process transport
hook, `dispatch.HOLD_SENDER`, is retried next tick when it fails). Each tick appends rows run, model calls started and holds
to `ticks.jsonl` beside it. None of this changes a decision.

**Autopilot flags (`autopilot` in the policy, all off by default).** With
every flag off, every decision is as before; a wrong value is refused.
`autopilot.dwell` (`true`): a record or queue entry past its limit gets one
`dwell` hold, nothing else — the limits are `autopilot.dwell_hours` (defaults
`started` 4, `no-report` 4, `planned`, `pushed`, `review-pass` 2, `blocked` 2
when no next step is queued, `queued` 2 for a pending or attempting entry).
A head ages from its first report pinned to it (the report's `head`, any
state), else from the first tick that sees it, against the current state's
limit; the clock survives a restart and a state change at the same head, and
an older head's report never ages a new one. An owner wait
(`blocked --class decision`, an open `DECISION NEEDED … owner` question in the
branch's own plans, or a veto window the `vetoable` section reads as open or
unknown; plans that cannot be read count as a wait) runs no clock and gets one
`owner-wait` hold, and work queued for that branch runs no clock either. A
`waiting` umbrella part (docs/process/umbrella.md) runs no clock either; once its
predecessor lands, its clock starts at the end of the wait.
`autopilot.tier2_review` (`true`): a locally routed plan session is told to
leave the plan review to the controller (commit, report `planned`, stop; a
remote plan keeps its own review); an uncleared Tier 2 plan goes to a
dispatched plan review as Tier 3 does; and a warm build is refused ("run the
plan phase") while the branch's committed Tier 2 plan is not a qualified
Tier-2-Light plan — whatever `--tier` says, and even with a review pass — or,
without a plan, when Tier 2 is requested.

**Umbrella flag (`umbrella` in the policy, off by default).**
`umbrella.cap_roll` (`true`): at a part's `rounds=` cap the tick raises one
`cap-roll` hold. It carries the line
`umbrella-drop: <part> — round cap, rolls to next release` and the command to
land it through the normal lead route; the tick writes nothing else — no
branch, no owner `DECISION`, no policy edit. Only origin's evidence counts,
read from origin's current tip (`git ls-remote`, never the cached `origin/*`):
the part's branch on origin carries a standing `block` for that phase (plan or code) and at
least `rounds=` blocking rounds of it, a local-only block counts for nothing.
A part the owner holds (an open or unknown veto window, a
`blocked --class decision` report) gets no hold. The hold closes once its
trigger clears; an unreadable origin keeps it as it is and raises none.
Single-plan work keeps its owner round-cap question.
`umbrella.authoritative_integration` (`true`, needs a configured `merge_suite`,
the standalone process pre-push guard as the effective hook — the pre-commit
chain is refused while armed — and exactly one push URL for origin):
no umbrella closes without a green integration run on its closing commit. The
landing that closes it — the exact archive move, or the drop of its last open
part — is never quiet and reuses no certificate: `finish.py --apply --tests`
runs the configured suite fresh, records the green for that commit only (no
reusable merge certificate), then lands on the leased target at origin's one
push URL with a one-shot authorization for exactly that push, valid only while
that finish runs and the testing configuration is the one the run used. The hook
compares the advertised remote tree with the pushed one, so a non-fast-forward
removal of an umbrella is a closing landing too. A
bare `--apply`, `--tests-passed` or another command is refused, as are a
closing push past finish (the pre-push hook, whatever `PROCESS_SKIP` says), a
closing train passenger or staged train (checked before any gate, suite memo or
certificate), and — the read fails closed — any
closing landing while the flag cannot be read — a policy file is unreadable
(only the flag is judged), the standalone guard is not installed, or no main worktree owns the repository (a bare one).
The flag is read from the main worktree's policy and its local overlay, for
every worktree. Until a closing landing with a green run is on the
target the tower shows `umbrella-integration-due` instead of `umbrella-closed`.

**Controller publication (`autopilot.execute_publish`, off by default).**
Armed, a local supervised Codex execute (not quick, warm or remote) whose
clone runs the standalone pre-push guard or no pre-push hook, and which has
no scoped test lane configured, is published by the controller; otherwise
the launch says why and keeps the worker route. The worker commits, writes
`{"head": …}` to the launch's completion file (`$PROCESS_COMPLETION`, kept in
the record's `result`, `.process-work/publish/completion-*.json`, ignored by
that exact rule) and exits without pushing. The launch also binds the
approved hook chain and the execute base (origin's branch commit at the
phase start). The tick step
`execute_publish` (before the chain) checks the exit receipt, the completion
digest and a clean exit head strictly ahead of the execute base (a restarted
execute with nothing new to commit still publishes) that keeps the launch
HEAD. A changed hook chain holds, before the push and again at the frame's
final check. It publishes only to one
absolute remote origin URL (`ssh://`, `git://`, `http(s)://` or
`host:path`), the same for fetch and push in both checkouts; a local,
relative or `file://` URL, a `pushurl` or a `pushInsteadOf` holds before
anything is pushed. The intent binds that URL; the hook checks it and every
read of origin uses it. Under the branch lock the step rechecks stop, veto
and a steward hold and appends an `intent` with a fresh nonce to
`publish.jsonl` in the dispatch queue folder. A steward hold is a `blocked`
line of the branch the worker did not write (the report stream read
strictly: an unreadable stream holds). Holds are judged per source (the
local stream or one published report ref, never a line's `host` field):
each source's newest steward block needs a later steward-side line of that
source that is not `blocked`; a worker's line never releases one. The step pushes
exactly that commit through a pinned hook (`-c core.hooksPath=<tmp>`) that
runs the controller checkout's `pre_push.py` and the controller's gate
runner over the branch (`gate_runner.py --root … --no-cache`), never the
branch's own. A publication never reuses evidence: the frame reads no stamp
and looks up no certificate, so its tests run fresh, and its gates run
uncached; a run that is green only through a heal writes no stamp. After its
checks the frame takes the branch lock once more, refreshes the published
reports from the bound URL under it (a failed fetch refuses), and rechecks (stop, veto, steward
hold, newest intent, the bound URL, the hook chain) and writes the proof
under `publish-proof/`: `green` only for a frame exit 0 on a fresh route
(`run`, or `no-tests` where nothing is testable) without a skip, exactly
the one ref update, no owed lane, no heal and no refused evidence (an
environment override such as `PYTEST_ADDOPTS` in `certificate_env`, a dirty
tree). After git exits the controller appends `outcome`. A `pushed`
report needs outcome 0, a green proof and an exact read of origin equal to
the commit, with stop, veto and steward hold checked again after that read;
it names the verified branch and commit, never the worktree's live HEAD.
The journal's `report` row holds the whole line before the stream gets it,
and the publication stays open on the board until the line is seen there
(a `reported` row). A crash in between, or a trimmed stream while the
session is open, gets that same line again once per invocation, after the
same checks as the first append; any mismatch holds. Once outcome 0 is recorded
nothing is pushed again: any other remote state holds. Recovery is simple:
one fresh attempt only after a recorded failed transport (a rejecting
remote, a hook that died) against the unchanged old ref whose process group
is confirmed gone. A transport that hit its deadline (the gate budget, the
configured suites and a margin), a dead tick that left no outcome, a red,
unknown or revoked proof (never re-run), an unsupported or changed
endpoint, an unreadable origin, a ref already at the commit or moved, a stop
or veto after the hook's final check (git still sends; the report is
withheld) and a second failed transport all hold once (scope
`publish:<branch>`). A busy lane waits without counting. The board lists
the open holds; an open publication whose session was stopped keeps a
`publication-without-session` hold from the journal. Known limit: the tick
holds the chain lock while it pushes, so a long frame delays the other tick
steps. Rollback: unset the flag; a record launched armed then holds
`flag-disarmed`.

### Project step for systemd user timers

On the dispatch host, use the dispatch account and its controller checkout.
Write the units under `~/.config/systemd/user/` with unique project names
and the actual absolute paths. Set `PATH` for `uv`, Git, tmux and the
project's worker commands. The account needs its usual noninteractive Git
and worker credentials.

On the train host, set `PROCESS_TRAIN_HOME` in both services to the
project's existing train checkout. It must share the controller's Git common
directory and meet the train's location rules. On a dispatch-only host,
install just the autopilot units and replace the
`Environment="PROCESS_TRAIN_HOME=…"` line with
`UnsetEnvironment=PROCESS_TRAIN_HOME`.

`process-autopilot-PROJECT.service`

```ini
[Unit]
Description=Process dispatch tick for PROJECT

[Service]
Type=oneshot
WorkingDirectory=/absolute/controller
Environment="PATH=/absolute/user/bin:/usr/local/bin:/usr/bin:/bin"
Environment="PROCESS_TRAIN_HOME=/absolute/train-home"
ExecStart="/absolute/user/bin/uv" run "/absolute/controller/scripts/process/service_tick.py" --root "/absolute/controller" --leg autopilot
SuccessExitStatus=75
KillMode=process
StandardOutput=journal
StandardError=journal
```

`process-autopilot-PROJECT.timer`

```ini
[Unit]
Description=Schedule process dispatch for PROJECT

[Timer]
OnActiveSec=2min
OnUnitInactiveSec=2min
AccuracySec=1s
Unit=process-autopilot-PROJECT.service

[Install]
WantedBy=timers.target
```

`process-train-PROJECT.service`

```ini
[Unit]
Description=Process train departure tick for PROJECT

[Service]
Type=oneshot
WorkingDirectory=/absolute/controller
Environment="PATH=/absolute/user/bin:/usr/local/bin:/usr/bin:/bin"
Environment="PROCESS_TRAIN_HOME=/absolute/train-home"
ExecStart="/absolute/user/bin/uv" run "/absolute/controller/scripts/process/service_tick.py" --root "/absolute/controller" --leg depart
SuccessExitStatus=75
StandardOutput=journal
StandardError=journal
```

`process-train-PROJECT.timer`

```ini
[Unit]
Description=Schedule process train departure for PROJECT

[Timer]
OnActiveSec=2min
OnUnitInactiveSec=2min
AccuracySec=1s
Unit=process-train-PROJECT.service

[Install]
WantedBy=timers.target
```

`KillMode=process` lets detached dispatch workers and tmux servers survive
their dispatch tick. Leave `RemainAfterExit` at its default so each timer
can start a fresh oneshot after completion. Exit 75 means contention and
counts as success for systemd. The departure journal shows comparisons,
armed waits, attempts and refusals. A legacy service without `--leg` still calls dispatch
and the comparison entry. Once armed, that entry directs the owner to the
dedicated departure leg.

1. Run `systemd-analyze --user verify` with the unit file paths, then run
   `systemctl --user daemon-reload` and
   `systemctl --user enable --now process-autopilot-PROJECT.timer process-train-PROJECT.timer`.
   Enable only the autopilot timer on a dispatch-only host. The user manager
   must stay running for unattended ticks.
2. Check both timer registrations with
   `systemctl --user list-timers process-autopilot-PROJECT.timer process-train-PROJECT.timer`.
   Use `journalctl --user -u process-train-PROJECT.service` to verify a
   scheduled comparison in the departure service while the train is off.
3. To opt out, run
   `systemctl --user disable --now process-autopilot-PROJECT.timer process-train-PROJECT.timer`
   for the installed timers. Let active ticks finish, remove the units and
   reload the user manager.

**Warm builds, post-block `fix` cells, Steward briefs, and `track_refs`.** For Tier 1 and
Tier-2-Light parcels, `dispatch.py start --issue N --phase build --tier 2 [--track <name>]` (alias for `--phase execute --warm`; `--track` is required once `steering.tracks` is set) runs plan and execute warm in one session without a cold-start handoff (refused without explicit Tier 1–2, on branches carrying a Tier 3+ plan, or on an uncleared `REPLAN … rebuild`, and never bypassing `brainstorm` approval); Tier 2 either runs a fresh subagent plan check before coding or — for a qualifying Tier-2-Light single-parcel change without gate code, `REPLAN … rebuild`, or a standing plan block (`risk-tiers.md`) — records `skipped plan-review work=<id>-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers` in the plan (recognized by `dispatch.py chain` strictly for Tier 2), then hands off to an independent `review` on `pushed`. Optional policy cells `fix` and `build` in `model-policy*.json` fall back to `execute` when omitted (and never widen `PHASES` or `merge_route.KNOWN_PHASES`): on a non-warm `execute` after a blocking `REVIEW` verdict on the branch's own work IDs (or with `--fix`), `dispatch.py` selects the `fix` cell (unless overridden by `--class`) so Tier 2+ post-block fixes stay at reviewer strength. Pass `--brief "<text>"` for compact brainstorm decisions and repeatable `--ref <repo-relative-path>` for committed repo files visible inside the worker's worktree (both refused on `review` to preserve reviewer independence; untracked local drafts travel via `--brief` or issue comment). Projects may also configure `"track_refs": {"<track>": ["<repo-relative-path>", ...]}` in `model-policy*.json` / `model-policy*.local.json` (e.g. `{"ui": ["docs/design/components.md", "docs/design/tokens.md"]}`) so non-review starts on that track automatically merge and deduplicate those refs ahead of CLI `--ref` (still capped at 10 and strictly never injected on `review`).

A phase may run on another host. The policy's `phases.<phase>` overrides
`command` and `runner` for that phase; `remote: true` makes dispatch hand
the work over instead of running it: no worktree here, the command starts
the session elsewhere (a cloud session, an ssh command) and exits, the
branch must already be on origin, and the worker's prompt tells it to
report with `--sync` under its own `PROCESS_HOST`. `tower.py --remote`
then shows its reports; `dispatch.py list` shows the record as REMOTE,
`stop` only forgets it. A hand-over command that needs a terminal (some
cloud-session starters exit at once when detached) gets one with
`"runner": "tmux"` on the phase: dispatch runs it in a tmux window, `log`
and `say` reach that window, and `list` shows `HAND-OVER FAILED (exit N)`
when it died with an error — a failed hand-over never passes for a running
remote session. `list`, `log` and the tower name the other host's session:
the first URL the hand-over printed, or what the phase's `handover_id`
regex captures (group 1) — for starters that print text, not JSON, the
session id is only in that text.

**How a remote verdict comes back — one supported path.** The record is
the reviewer's attest commit on the **work branch**: `attest.py` writes the
REVIEW line into the branch's journal shard, the session commits it and
pushes the work branch. The train reads passes from the branch's journal,
so nothing else is needed — once the steward has the commit locally:
`git fetch origin <branch>:<branch>` (the train boards local branches). A
`report.py --sync` report is only the pointer; a cloud environment may
refuse the push to `refs/process/reports/*` (observed downstream), and
that loses nothing. What the path needs is that the remote session may
push the work branch; where it may not, keep that phase local.

A cloud session starts from a fresh clone with none of this host's tools:
without them it cannot run the gates or the tests it is meant to judge. Give
the project a session-start hook that provisions what the gates and the
suite need (`uv`, the language runtimes, dependencies, browsers for UI
suites) and does nothing on a local checkout. In Claude Code the hook is a
`SessionStart` entry in the project settings of Claude Code, running
a script such as

    #!/bin/bash
    set -euo pipefail
    [ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0   # local checkout: nothing to do
    cd "${CLAUDE_PROJECT_DIR:-.}"
    command -v uv >/dev/null || pip install --quiet uv
    uv sync                        # or the project's own setup target
    uvx pre-commit install --hook-type pre-commit --hook-type pre-push  # the session pushes too
    python3 scripts/process/install_hooks.py   # the merge guard (git-hooks module);
                                               # own .githooks: the project's installer
    # export PATH additions for the session's shells via "$CLAUDE_ENV_FILE"

Make it idempotent and fast on a second start; a review that cannot run the
gates is a review of text, not of a working tree. Reviews are the phase to move first: they need
git, the bundle and the process gates, nothing local; a fresh clone on
another host is the independence `verification-independence.md` asks for;
and they bind the most CPU here. Execution with browser suites or local
services stays on the host that has them. A push from another host runs
no local pre-push hook: nothing is certified there — right for a review
that pushes only journal and attest lines, wrong for an execute phase.

Permissions belong to the command, not to dispatch: a headless `claude
-p` needs its tool permissions granted in the project's settings (an
allowlist for Bash, or `--permission-mode`), else it stops at the first
gate; an interactive worker in a fresh worktree may show a trust dialog
on first start — open the window once, or trust the worktrees' parent
directory beforehand. An allowlist cannot match a Bash command with
shell variables, `${…}`, `$(…)` or brace groups, and the worker waits on
a confirmation (downstream, for hours; #323): every prompt of the Claude
policy ends with a shell-form block — one simple command per Bash call,
files through Write/Edit, reading through Read/Grep/Glob, and a wait as a
background job or one check per call, never an `until …; do sleep …; done`
loop (#377: downstream, a worker stood at a permission prompt for 155 minutes). The policy key
`worker_shell_form` replaces it with the project's own string (copy the
template's wording to extend it), `""` drops it; the Codex variant
ignores the key, and a cell whose command is `codex` (the cross-model
`codex exec … --sandbox read-only`) gets no block — Codex runs in its
own sandbox.

Trust boundary: the policy's `command` is executed on the machine that
runs dispatch. It is a repository file — whoever can merge to it can run
code on the steward's host. Review a change to it like CI configuration.
The project's own choices go into `model-policy.local.json` in `docs/process/`,
laid over this policy mapping by mapping — never into a project-owned copy
of the policy, so a template update still reaches it. Sessions report their model
(`report.py … --model`, or `PROCESS_MODEL` set by dispatch), and the
telemetry module's `process_kpis.py models` cuts rounds-to-pass and
blocks by tier × phase × model — one issue is one unit, the last model
reported for a phase owns it — the number the policy is judged by. Above
it, each model's share of the dispatched sessions' tokens, subagents
included (from the policy's `transcripts`): whether `[mechanical]` steps
really moved to the smaller model.

### Work-in-progress limits (`steering`)

With a `steering` block in the mandate (`optimization.md`), `dispatch.py start`
holds an issue's **first** start (no `starts` in `phases/<issue>.json` yet —
brainstorm, plan or a quick execute) to its track's limit: `--track <name>` is
required once `tracks` is set, `process` is the fixed track of process work
(limit `process_issues_in_progress`), every other track has `wip_per_track`. Only a
block that sets one of these turns the check, its network step and the
publishing of reports on; a share limit or a cadence alone does not.
At the limit `start` exits 3 and names the limit, the track and its issues;
`--over-wip "<reason>"` starts anyway. Both write a `gate="wip"` row to the gate
events (`outcome` `refused` or `override`), which the tower's `wip:` line shows
for the last seven days. A later phase or a restart after `stop` is not checked;
the track stays in the phase history and every later worker inherits it
(`PROCESS_TRACK`). `dispatch.py track --issue N --track <name>` files work that
began before the limit — on the host where it runs; workers already running keep
no track until their next phase. An issue another host already claimed (its `started`
report, as fetched) is never a first start here: a continuation keeps its
track. A `done` or another report merely naming an issue is no beginning. `queue add` takes `--track` and `--over-wip` too; a
line refused for its limit waits.

In progress (`tower.in_progress`, the one rule): the issue of each worker's
latest report that is not `done`, `idle` or `failed` (`review-pass` counts),
or a dispatch record no report followed, including a hand-over to another host.
Before counting, a first start publishes this host's reports and fetches the
others' (15 s each); the result names each other host's age and says "may
undercount" when that failed. Work silent for 14 days is `dormant`: shown, not
counted. The train and `finish` publish their `done` under a `steering` block.
On a plan or execute start, an issue over `growth_max_commits` (its branch
commits) or `growth_max_days` (since its claim) gets a "split or finish" note in
the worker's prompt and a line for the steward; it never refuses. A first start
writes a `started` report and publishes it at once (also when the phase is handed
to another host), so the other host counts it before the worker's first report;
`dispatch.py stop` publishes its `idle` the same way.

### Merged means done

Before a WIP check, dispatch reads origin's branch advertisement and pins one
verified integration commit. A report frees its slot when its recorded tip
contains work of its own and that tip and every existing local or tracking tip
are ancestors of the pinned commit. If origin lists a tip for the worker, that
tip must also be an ancestor. After the worker branch is deleted on origin,
a successful advertisement without the branch leaves only the reported and
any remaining local or tracking tips to check. An active plan for the issue or
a `Refs #N` commit on the ancestry path keeps the issue open. A live sibling
branch of the issue still counts.

An unreadable origin advertisement or another unreadable merge fact keeps the
work counted and appears in the WIP diagnostic.
Check the remote with `git fetch origin`, set a missing remote default with
`git remote set-head origin -a`, or complete a shallow clone with
`git fetch --unshallow`. Use `tower.py --remote` to refresh before displaying
landing facts. Older reports and Codex handoff reports from the main checkout
carry no worker head pin. Those reports, squash merges, rewritten tips and
custom defaults without a recognized tracking ref keep counting until a
later report settles the work. The intake panel counts reports without a merge snapshot.

## Confirming owner examples

The **Owner examples** box reads committed plans on branch tips against the
integration ref. `tower.py --json --section owner_examples` extracts those rows.
Run Tower with `--remote` to include work in flight on other hosts. A
`held` row identifies work whose critical risk holds delivery. A
`would-hold` row shows the elevated case in shadow.

Run the displayed preview for the work. If the branch has no checkout here,
run it in a worktree on that branch. The read-only preview prints the
committed examples, risk and digest. Check the examples against the intended
outcomes before confirming.

```sh
uv run scripts/process/owner_questions.py confirm <work> --examples
uv run scripts/process/owner_questions.py confirm <work> --examples --digest <hex>
```

Only the owner runs the second command. It commits
`docs/process/confirmations/<work>.json` on the work's branch when the
previewed digest still matches. If the risk declaration or examples change,
preview and confirm again. To approve a changed risk class explicitly,
commit the new `risk:` line and pass the same `--risk <class>` to both
commands. From another checkout, put `--root <worktree>` before `confirm`.

For `review-head-unreadable` or `review-head-plan-missing`, the owner previews
each missing pin on the work's branch, then repeats the command with its
displayed digest. This confirmation needs no owner examples.

```sh
uv run scripts/process/owner_questions.py confirm --missing-pin <head> --work <work>
uv run scripts/process/owner_questions.py confirm --missing-pin <head> --work <work> --digest <hex>
```

For `plan-deleted`, restore the plan with a lowered `risk:` line under its
original work. A restored or lowered plan still requires owner examples
and confirmation with `--examples --risk <class>`.

## What the tower is not

It decides nothing and speaks to nobody. It is the input an orchestrating
agent reads instead of the sessions themselves — compact, testable, the
same on every run — so that the agent's tokens go into judgment (assign,
redirect, stop) and not into asking thirteen workers how they are doing.
The orchestrator never implements, reviews, or certifies: those stay with
the gates and the independent reviewer (`verification-independence.md`).

## Brainstorm and approval

`dispatch.py start --phase brainstorm --tier 2` (or Tier 3) starts a
`/brainstorm` design dialogue with the owner. Its model comes from the same
policy as the other phases. A `planned` report from this phase never chains
to execute. After the owner approves, the steward stops the brainstorm and
starts `--phase plan --owner-approved` for the same issue. A persistent phase
history prevents execute from bypassing this step even after stop or restart.

## Local findings

Project checks live in `tower.local.json` under docs/process, when needed:

```json
{"servers": {"command": ["python3", "scripts/check_unclaimed_servers.py"]}}
```

Each command runs from the repo root with a 30-second timeout and prints a
JSON list of objects with `kind`, `severity` (`high`, `medium`, `low`), `what`
and `because`. For an orphan server, include its port, pid, start time and
working directory in `what`, and claim/issue status in `because`. These checks
are read-only: they do not stop servers. Findings are added to core findings;
a malformed configuration, timeout or failed command becomes a high-severity
`local-findings-error`. Commands are trusted project code, reviewed like CI.

Template modules add finding sources in code: a row in `tower.py`'s
`FINDING_SOURCES` — `(module, function, ttl_seconds, timeout_seconds)` —
names a sibling module's `function(root) -> list[dict]` with the same four
fields, plus optional `branch` (attaches the finding to that worktree's row
in the LAN view), `paths`, `bytes`, `ram` and `test_id`. Each source runs in
its own thread under its timeout, its result is reused for its TTL and
carries `source` and `age_seconds`. An exception, an invalid item, a module
that cannot be loaded, a timeout, or a call still running from an earlier
build each cost one low `local-findings-error` naming the source — never
the table. These sources, `tower.local.json` commands, Codex traces and the
lane status are the slow sections: `tower.build(..., slow=False)` leaves
them out and `tower.slow_sections()` returns them, so the LAN view refreshes
them on their own clock; the CLI default runs everything.

**Template producers (#490, #493, #497).** Beside the project's checks the tower
reads three of its own, all registered in `FINDING_SOURCES`: `tmp_scan.py` — `leftover-tmp` (high when the leftover
is in RAM, low on disk: the user's unused temp copies ≥ 100 MB, untouched
6 h; `tidy.py --tmp` lists them, `--tmp --yes` removes the provably unused)
and `tmp-in-ram` (medium: the temp dir or a checkout of the project on a
tmpfs) — and `flakes.py` — `flaky` (high: a test healed three times in 14
days; testing.md, "Healing a red run"; and `environment-load`: the newest
train load line within 24 h, medium for a `load-stop`, low for a merge or a
measured red — train.md, "Load") — and `lane.py` — `lane-cleanup`
(from the local clean-up ledger only, no ssh, no cache: high when a leftover
process of a remote run is still alive after a later run's kill, medium for a
fresh leftover, low for owed clean-ups; testing.md, "Remote lanes"). Their
findings may carry `paths`, `bytes`, `ram` and `test_id`.

## Channel and restart

The resolved policy's `decision_channel` carries worker instructions and
one-line events: planned, pushed, blocked with the question, review pass or
block, done, red gate or CI, refused push gate, and scope or plan conflict.
The tower and reports stay the record. On steward start or restart, notify
all live, remote or unknown sessions once that the steward is back and events
go there. Without a channel, keep reports only.

## Minimal LAN view (`tower_ui.py`)

`uv run scripts/process/tower_ui.py` serves a single-repo, zero-dependency web
view of active worktrees/workers (with inline plan tasks and on-demand log
tails), `queue.json`, red gates, and overlaps — no external CDN, pure inline
HTML/CSS/JS, stdlib only.

- **Loopback default:** binds `127.0.0.1:8765` unless explicitly passed
  `--host 0.0.0.0` (or a specific interface IP / IPv6 address). Use
  `--allowed-host` (repeatable) when accessing via a custom LAN or Tailscale
  hostname; every request checks its `Host` header against the bound allowlist
  (preventing DNS rebinding).
- **Read-only by default & Bearer token:** write actions (`drain`, `autopilot`,
  `say`, `stop`, Codex `handoff`, and `queue move` / `queue drop`) invoke only
  allowlisted `dispatch.py` subcommands (`shell=False`) and require a Bearer
  token (from `$TOWER_UI_TOKEN` or generated once at startup) plus same-origin
  `Origin` / `Sec-Fetch-Site` checks. `--read-only` disables all write
  endpoints; on non-loopback binds, `/api/log` also requires the Bearer token
  by default (and `--auth-all` gates `/api/state` as well).
- **Safety boundaries:** `tower_ui.py` never passes `--force` to `dispatch.py
  stop` and never bypasses `dispatch.py say`'s exit-5 dialog guard. Stdlib
  HTTP provides no TLS — expose `--host` only on a trusted private LAN or over
  an SSH/WireGuard tunnel.
- **Status of a row:** the newer word wins against the session start. Only
  the start of the current dispatched session outranks a report or a train
  hold: a `blocked` or `failed` written after it shows `blocked` or `failed`,
  an older one shows as `earlier: …` under `running`. A busy process in the
  worktree lifts `idle` to `running` on a row without a record, nothing
  else. `ended` is a run whose session is gone or dead (or a Codex run
  without a receipt) with no terminal report of its own and its phase not
  over; tmux being unavailable shows `idle`, "liveness unknown".
- **Who a row waits on (`waits_on`):** `permission` (a prompt; its target is
  shown, the worktree as `<wt>/`), else `steward` (`failed`, `ended`,
  `blocked`, an open `DECISION NEEDED` in the row's own plans, or a
  `waiting-for-input` / `question-unrouted` finding), else `train` (a train
  hold, shown as a `train` badge even beside another status, or
  `review-pass`). The row carries the reason's text.
- **Sections:** Waiting (every row with `waits_on`, live or not, and the open
  questions), Working (`running`, waiting on no one, with minutes quiet),
  Needs attention (findings no row carries), Idle worktrees, and Leftovers —
  collapsed: idle rows without a session, a busy process or a high/medium
  finding, quiet for 6 hours. Every row names the processes in its worktree
  (systemd unit or command name, never arguments) or "no process attached".
- **Background build:** one builder thread builds the table once for both
  views; a request is answered from the last snapshot at once, with "as of N
  s ago" and "loading…" while the next build runs, and each slow section
  shows its own age. Before the first snapshot `/api/state` answers 503 with
  `Retry-After`. After an action, the next state waits for a build that
  started after it. A failed build keeps the last snapshot and shows why.
  Each client may hold 8 connections plus one reserve that serves only
  `POST /api/auth/check`, so Unlock answers while polls hold the rest.
- **Unlock and follow:** Unlock shows "checking…", then unlocks at once and
  refreshes behind a hint; 429 and 503 show the wait. An open log can be
  followed: one log at a time, every 2 s, the last 200 lines, pinned to the
  end until you scroll up; it stops when the page is hidden, on 401/429/503,
  on Lock and on switching logs. Lock drops the unlocked state and any
  response still in flight. `/api/log` reads only the requested record and a
  detached log's last 16 KiB.
- **What a locked viewer sees:** everything structured — statuses, notes,
  process names, the prompt target, findings and questions. The worker's
  screen (its last output, the prompt line and the screen excerpt in
  `permission-prompt` and `question-unrouted`) stays behind the token, like
  logs and controls; `--auth-all` gates the whole state. Absolute worktree
  and log paths never appear.
- **Screens changed (v2.118):** every before/after pair whose pixels
  changed (DoD D8), any tier. "In progress" comes first: the pairs on open
  branch tips that are not on the integration ref yet. The merged pairs
  follow, by the day they were first seen and by story, for 7 days. A
  pair with no visible change is not shown.
  - The list is built by a background job every 30 s. It reads
    committed blobs only, never a work tree.
  - Thumbnails are made in memory, never in a request; a missing one
    answers 503 with `Retry-After`.
  - The page loads at most 2 images at a time, only when the section is
    open and in view.
  - **The images are readable on the LAN without a token, like
    `/api/state`** (an owner decision). `GET /api/ui-image?id=<blob>`
    serves only the blob IDs of listed pairs, never a path or another
    blob. `--auth-all` gates it with the rest.
- **The steward's daily line:**
  With live acceptance enabled on integration, run
  `uv run scripts/process/ui_evidence.py today [--url <tower URL>]` on each
  round. Omit `--url` when Tower UI is off. Send successful, non-empty output
  to the owner, then run `uv run scripts/process/ui_evidence.py today --mark`
  to acknowledge the printed batch. The daily line includes pending live
  acceptances from git history. An unacknowledged batch is offered again.
  For projects without live acceptance, the screen-only command is
  `uv run scripts/process/ui_evidence.py today --mark --url <tower URL>`.


## Work to production

Run `uv run scripts/process/tower.py --flow [--days N] [--json]` or open **Work
to production** in the browser. The window defaults to 28 days and accepts 1–365.
Both views use locally available integration history. `PROCESS_TOWER_REMOTE`
applies to the ordinary tower table. The browser requests flow while the panel
is open and shares one calculation per server with at least 15 minutes between
attempts. The telemetry module supplies the calculation.

The cohort contains works with an end in the window. Lead and handoff
percentiles use the works that closed in one bounded, unmixed train merge on
the first-parent line. The panel counts exclusions, unclaimed events and mixed
events. Median and nearest-rank p90 use the samples with values and show low
confidence below five. Coverage distinguishes estimates, unknowns and
inapplicable samples.

The earliest bounded Git author time estimates work start. Merge commit time
estimates arrival on main. The main-to-production estimate can include
pre-push suite time and publication delay. The first attributable production
record supplies the observed endpoint.
Handoff gaps pair local `planned` reports with `execute` starts and local
`pushed` reports with `review` starts. The branch and issue must match uniquely.

The rework guard uses 30-day production follow-ups with successful deploy
coverage through the horizon. Without any local `Regression-of:` evidence
across these observed windows, their rework rate is unknown. The other guards
show revert commits per identified work, owner decisions and output tokens for
each work's latest recorded set when that set is complete. Shadow counts show
recorded Tier 2 plan verdicts and reviews of shipped heads.

Record deployments in the clone where the panel runs. When the deployed SHA is
known, bootstrap with `uv run scripts/process/deploy_record.py add --commit "<currently deployed sha>"`.
The first success establishes baseline ancestry with unknown arrival times.
Later records date newly reachable commits. Gaps in recording limit coverage.
Projects without a deploy step can set `"deploy": false` in
`docs/process/optimization.local.json` and use the start-to-main estimate.
