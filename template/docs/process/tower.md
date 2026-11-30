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
| `questions` | open `DECISION NEEDED` lines in active plans | what only the owner can answer — relayed with options, answered as a `DECISION` line (a question kept in place and marked `(answered …)` before its colon counts as answered too) |
| `findings` | deterministic, each with a *because* | the list to act on |
| `--wait`, `--section` (flags) | `--wait [--timeout S] [--states a,b]` blocks on this host's reports file and prints each new matching line as JSON (exit 0; 3 on timeout; 2 outside a clone); with `stale` among the states it also ends on a live session silent too long, with `prompt` on a tmux session at a permission prompt (below); `--json --section NAME` (repeatable) prints only those keys | the steward's harness-neutral watch (`/steward`); a small read instead of the whole table |

## Findings (deterministic)

- **question** (high) — a worker wrote `DECISION NEEDED … — options: …; recommendation: …` into its plan: relay now, answer in the plan
- **overlap** (high for a shared file, low for a shared directory) — never with the integration branch, and `.process-work/` (which every branch writes) is not a shared directory
- **plan-without-issue** — Tier 2+ plan, no issue, not waived
- **plan-without-decisions** — Tier 2+ plan without a `## Decisions` section
- **plan-without-tier** — an active plan no gate can see
- **chronic-red** — a gate red for two days or more
- **stale-worker** — a branch with work (ahead or dirty) but no commit and no report for an hour (`--stale-minutes`, else `PROCESS_STALE_MINUTES`, else the policy's `stale_minutes`); a worker whose latest report is `review-pass`, `done` or `idle` is parked, not stale
- **permission-prompt** (high) — a live `runner: tmux` worker whose screen shows a permission dialog (its last 15 lines below the input line: `Do you want to …`, `Allow …?`, `(y/n)`, numbered Yes/No — `dispatch.dialog_line`, the recogniser `say` uses) and printed nothing for 3 minutes (`--prompt-minutes`, else `PROCESS_PROMPT_MINUTES`, else the policy's `prompt_minutes`); names the dialog line; approve it in the session or put that one simple command on the allowlist — never a wait loop, a worker runs one simple command per Bash call. No `question-unrouted` for that session: a prompt is no question for the steward. A detached `claude -p` run never shows a prompt (a tool it may not use is refused there), so it never has this finding
- **remote-unreachable** — `--remote` could not fetch; the table may be stale
- **remote-residue** — unmerged branches on origin untouched for 14 days, counted not listed
- **train-hold** (medium) — a live local branch ahead of the base that the train holds by its own rule (`tower.train_holds`, the one owner the train reads too), while a later report (`idle`, `planned`) hides the hold from the reports list; a `blocked` that is the latest report is the `blocked` finding instead
- **blocked** — a worker that reported `blocked` an hour ago and nothing since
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
steward reads the log, then nudges or stops it (`/steward`). With `prompt`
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
transition, the reason on `blocked` and `failed`. `failed` is a run that broke —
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
review. Two runners: `detached` starts the argv headless (output to a
log); `tmux` starts it as a window of one tmux session (`tmux_session`)
a human can open — interactive, visible, stoppable. The tmux window runs
a non-interactive `sh` that `exec`s the argv with exact POSIX quoting (no
aliases, no rc files), keeps the last screen when the worker exits, and
pipes the output to the log; liveness is the pane's own state, never a
shell pid. `dispatch.py list` shows state and each worker's last line
(the live screen for a tmux worker — a TUI's log is escape codes),
`dispatch.py log <branch>` more of it, `dispatch.py say <branch> "…"`
types a line into a tmux worker (the owner's answer to a question, a
redirect) and checks that it left the input line — a busy worker leaves
typed text sitting there, so `say` presses Enter again and exits non-zero,
naming the branch, when the text still has not gone; an input line it
cannot read after Enter (no `say_prompt` match) is no success either —
exit 6. `say` types only into an input line it can read and
that is empty: one screen before typing answers both — a dialog is exit 5,
an unreadable line exit 6 (nothing typed; set `say_prompt`), a line that
already holds text exit 7 (nothing typed). Before Enter it reads the line
once more; unreadable there, it clears what it typed (`C-u`) and exits 6
without Enter. Without `say_prompt` the input line is a `>` prompt, maybe
boxed, or the Claude Code TUI's `❯` — never a dialog's numbered `❯ 1. Yes`.
`dispatch.py stop <branch>` stops only what dispatch started,
only when the recorded process is still the recorded one (pid and start
time), and refuses while the worktree has uncommitted or untracked work
(a plan not committed dies with the process). It reports the stopped
session `idle` — unless the session's own final report already ended its
phase (`review-pass`, `planned`, `done` …): that report stays, so a
stopped finished review still boards the train. `max_workers` caps live
sessions per host (one whose phase is over by its own final report — a
plan's `planned`, a review's verdict — holds no slot; one that cannot be
told does); a held `full` or `scoped` lane blocks no start (a session's own test runs queue on the lane, the session does not), an unknown held lane counts as no free CPU and blocks every phase, and a remote phase sees neither cap nor lane. A local start
also refuses while the filesystem holding the worktrees has less than
2 GiB free (`PROCESS_DISK_FLOOR_GB`), naming the free space and
`python3 scripts/process/tidy.py --apply` — each worktree carries its own
environments, and merged ones are removed by the train and by tidy; at or
above 90% use (`PROCESS_DISK_LIMIT_PCT`) with room it starts and warns. The
train halts below the same floor, blaming nobody, and warns at the same
limit (`train.md`, "A full disk"). Both runners strip
the steward's own `CLAUDECODE`/`CLAUDE_CODE_*` variables from the
worker's environment: a worker is a session of its own. Local workers
start under `nice` (policy `worker_nice`, default 10, 0 = off): the merge
train's suite keeps its CPU while workers test, instead of a pause for
every worker.

**Effort per cell.** A policy cell is a model id or `{"model": …,
"effort": "minimal|low|medium|high|xhigh|max", "command": …}` — the
template runs the Tier 3 review on Opus at `xhigh`. `{effort}` in `command` is substituted like
`{model}`; for a cell without an effort the argv element carrying it is
dropped and the harness default applies. A cell whose effort its command
cannot carry (no `{effort}`) refuses the start and is flagged by
`dispatch.py policy`: an effort is never silently ignored. Workers get
`PROCESS_EFFORT`, reports record it, and `process_kpis.py models` keeps
`model (effort)` as a cell of its own. A cell's own `command` (with
`{model}` and `{prompt}`) wins over `phases.<phase>.command` and
`command`; runner and host stay the phase's. Another family for the Tier 3
review is a local cell, e.g. `{"model": "<codex model>", "effort": "xhigh",
"command": "codex exec --model {model} -c model_reasoning_effort={effort}
--sandbox read-only {prompt}"}` (a cell is an argv, no shell: dispatch's
detached runner closes the worker's stdin itself; a tmux cell that starts
`codex exec` needs a wrapper script that redirects stdin from `/dev/null`,
or Codex waits for input — downstream, two hours) — the review attestation is then
`cross-model`; the default Opus review is `single-family`
(`verification-independence.md`). The model has one owner: `start`
refuses while the phase's command file declares `model:` or `effort:` in
its frontmatter — read as the worker sees it (an existing worktree's
working copy, else the branch, else the integration ref), and refused too
when that copy is unreadable, its frontmatter's end is ambiguous (Claude
Code ends it at the first `---`, which must be a `---` line), or it
carries model/effort in any form but a plain top-level `key: value` line
(`model: inherit` is fine) — and where the policy names `transcripts` the tower
reports `model-drift` when a dispatched session's own assistant messages
show another model than the dispatched one.

A local cell whose command is not `claude` (a Codex cell in this policy) has
no live channel and no attest step: `start` omits `decision_channel` from its
prompt and says so, and a review prompt asks for the verdict and findings as
report text in the output — no attest.py, no git; the steward attests with
`--model <cell model>` from that output (`dispatch.py log`). Such a cell runs
on the plain runner, unsupervised; for a Codex review that attests end to
end, use the Codex variant below.

**Codex workers (`--harness codex`).** Prerequisite: an installed, logged-in
Codex CLI on the host (the template's system requirements: `codex exec`
with `--output-schema` and `-o`, `codex app-server --stdio`, the OpenAI
provider without profile or own endpoint). `start`, `queue add` and
`policy` take `--harness codex`; the choice travels through the queue and
the chain — never across a review: the phase on the other side of a review
(the fix round after a Codex review, the review of a Codex execute) takes
the default harness, so reviewer and implementer stay apart. Queue it with
`--harness codex` by hand where both sides should be Codex. The variant is `docs/process/model-policy.codex.json`, the
project's values (model ids, time limits, `context_sources`) are
`model-policy.codex.local.json` laid over it — never the Claude overlay. It
is complete (every phase at every tier), detached, without channel or
`CLAUDE*` environment, and every model in it needs a class in
`review_evidence`. Before every start the CLI's model catalog is asked
(login, provider, model, effort); a model it does not list is refused with
the ones it does — never substituted. `--dry-run` is an unverified preview.

A run belongs to a supervisor (`scripts/process/_dispatch_codex.py`): stdin
closed, its own process group, a deadline (`review_timeout_minutes`, default
15; `timeout_minutes`, default 120) that interrupts and reaps it, and
receipts in the dispatch records — `list` shows running, completed, failed,
interrupted or unknown (gone without a receipt); an ended run holds no
slot; `stop` signals only the verified supervisor and keeps the receipts.
A review gets a fresh bundle (a plan review: the due plan by name; more
than one due plan is refused — one run per plan), a JSON schema (verdict,
findings in the FINDING grammar, a line per acceptance criterion, and —
where the diff touches gate code — the refute attempts) and runs read-only.
An empty or off-schema result runs once more, then the run failed.

`dispatch.py handoff <branch>` then does in one step what a Claude reviewer
does itself: it checks the receipts, the schema and the digests against the
bundle and the worktree's HEAD, derives the independence (`cross-model` only
when the implementer's measured model is of another family, else
`single-family`; `--implementer <model>` names it when no report does),
writes the review report, runs `attest.py --dry-run` and then the attest
commit — attest.py from this checkout, with the worktree as its root — and
pushes the branch through the pre-push hook. At Tier 2 the reviewer's refute
rides its report; at Tier 3 gate code needs a separate run's REFUTE line in
the plan first (`refute.md`). A refused dry run leaves the worktree as it
was, reports `blocked` with attest's reasons and stays re-runnable: append
what attest asked for to the plan (uncommitted) and hand off again — the
plan then rides the attest. An attested run is never attested twice.

**Without Codex.** When the catalog check refuses, or a run fails or
returns no valid result, dispatch records a line with an id in
`<records>/codex/unavailable.jsonl` and prints the way out: start the
review with `--harness claude` on the tier's review cell, commit `skipped
cross-model work=<id>: codex unavailable <row-id> — <reason>` (a plan
review: `work=<id>-plan`), and attest that pass `single-family`. The tower
reports `codex-skip-unmatched` for such a skip whose row this host never
recorded, and `codex-block-overridden` when one family's block on a head is
followed by another family's pass on the same head.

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
question goes into the plan as `DECISION NEEDED` with a `blocked` report;
the steward decides it, or brings one that touches a product principle or
is destructive to the owner. The tower flags a live worker that printed
nothing for 30 minutes while its phase is not over: `waiting-for-input`
when it routed its question (an open `DECISION NEEDED`, a `blocked`
report), `question-unrouted` when it did not — then the question sits on
its screen, where nobody reads it. "Its phase is over" and "its own report"
are dispatch's answers (`phase_over`, `session_report`), the ones `chain`
acts on — the tasks read at origin as last fetched, no network. When the
phase end cannot be read, the finding is still raised, at medium. A worker
on another host shows no screen here; its reports speak for it.

Phases chain themselves: `dispatch.py chain` (from the steward's tick or
`dispatch.py autopilot`) stops a `planned` plan session and queues `execute`
once the process gates are green on the plan's worktree (a red verdict is said
on every tick until a new plan commit) and a Tier 2+ plan carries its plan
pass — at Tier 3 it first queues a plan review (`review --plan-review`), whose
pass queues execute. A `start --phase review` without the flag is a plan review
on its own when the branch changes nothing beyond plans and bookkeeping and an
own Tier 2+ plan has no pass for its current text (`plan_review_due`;
downstream two sessions started for a changed plan stopped with "no code");
stops a `pushed` execute session and queues `review` once the branch's plan on
origin has no open task (`pushed` comes at the first push) and origin carries
code beyond the last attestation (a commit recording a REVIEW line — an
attestation-only push reviews nothing); stops a `review-pass` review session
once its attestation is on origin — the report is the train's ticket. `blocked`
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
or whose start fails, stays queued and does not hold the lines behind it; one
line per issue and phase.

**Zero-LLM autopilot (`dispatch.py autopilot`).** Routine transitions need no
LLM session: `dispatch.py autopilot [--dry-run] [--tidy] [--tidy-hours N]
[--purge-caches]` acquires the chain lock non-blockingly (exit 75 if already
running), hands off completed local Codex review runs (with bounded one-shot
push retry and failure markers so broken runs never spam `blocked` reports),
runs `chain` and `drain` under a fresh remote-head cache, and with `--tidy`
runs interval-gated host-only hygiene (`tidy.apply_host()` — merged worktrees,
merged local branches, stale `train/*` branches when no train holds its lock,
untracked old bundles, old process logs, unavailable macOS simulators; never
touches tracked working-tree files or the git index). Run it on a schedule or
hook so the Steward watches only exception/judgment events
(`blocked,failed,stale,prompt,review-pass`).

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

