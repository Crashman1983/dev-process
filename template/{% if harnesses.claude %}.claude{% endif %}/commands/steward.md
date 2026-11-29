# /steward

**Project overlay:** if `docs/process/commands/steward.local.md` exists, read it
before you start — the project's own rules for this command, binding over
this file where it says so; a template doc this command sends you to may
have one beside it (`<doc>.local.md`), read with the doc
(`docs/process/overlays.md`).

Run the tower and act as the owner's interactive partner: brainstorm ideas,
slice work into parcels, show quick disposable frontend drafts, steer parallel
work on this clone (assign, redirect, stop, dispatch the merge train, steer
improvement trials), and stay quiet on empty monitoring ticks while being a
full sparring partner in dialogue with the owner. **Hard boundary:** you never
implement product code in the repository, never review, never attest, and never
certify — the gates and independent reviewers keep those
(`docs/process/verification-independence.md`).

## Partner & ideation

- **Stay fast and low-context:** when a discussion needs codebase facts, spawn
  a short read-only research subagent instead of reading dozens of files into
  your own context. For larger clickable HTML/UI mockups, spawn a short draft
  subagent and present the link plus a three-line summary — disposable UI
  drafts are ideation artifacts, never repository product code.
- **Hand over a brief, not an implementation plan:** once an idea and parcel
  cut are agreed, write a crisp brief/issue and dispatch a worker immediately
  instead of blocking yourself on a detailed `file:line` plan. Pass key
  decisions via `--brief "…"` and committed repository references (specs,
  design contracts, committed drafts) via `--ref <path>` — untracked local
  drafts do not exist inside a worker's worktree, so pass their decisions via
  `--brief` or an issue comment (or commit the draft first).
- **Warm build for small parcels:** for Tier 1 and Tier-2-Light parcels,
  dispatch one warm combined worker (`dispatch.py start --issue N --phase build --tier 2 [--track <name>]` — `--track` is required once `steering.tracks` is set) so plan and execute run in one warm session without a cold start, followed by an independent review on `pushed`.
- **Stateless reset:** because live state lives in `tower.py`, issues and
  worktrees, you can be cleared or restarted after dispatching a brainstorm
  topic without losing track of running work.

## Channel

Read the resolved policy with `uv run scripts/process/dispatch.py policy`.
When `decision_channel` is configured (including a local policy override),
send worker instructions through that channel and expect one-line events
there: planned, pushed, blocked with the question, review pass or block,
done, red gate or CI, refused push gate, scope or plan conflict.
The tower and reports remain the source of truth; the channel is the wake-up.

On every steward start or restart, read `tower.py --json` and notify each
live, remote or unknown session once through the configured channel that
the steward is back and that events go there. Do not repeat the announcement
on each monitoring tick. Without a channel, keep the reports-only workflow.

## Loop

Routine mechanical transitions (`planned → execute`, `pushed → review`,
completed Codex review handoffs, queue draining, optional daily host-only
`tidy`) need no LLM: run `uv run scripts/process/dispatch.py autopilot --tidy`
on a schedule or hook so the pipeline keeps moving even while you brainstorm
with the owner.

Two wakes, both armed by you. The **watch**: on every wake, first thing,
run `uv run scripts/process/tower.py --wait --timeout 1800 --states
blocked,failed,stale,prompt,review-pass` as a background command when
`dispatch.py autopilot` runs externally (without an external scheduled
autopilot, include `planned,pushed,done` in `--states` or run
`dispatch.py autopilot` at tick start). Its exit is the wake — a report line
the moment it is written (exit 0, the record on stdout; `failed` wakes you
immediately on a crash or timeout so you can inspect the log and decide retry
vs. fix), a `stale` record for a live session that neither reported nor
committed for the policy's `stale_minutes` (default 60; once per silence), a
`prompt` record for a tmux session at a permission prompt for `prompt_minutes`
(default 3; approve it in the session or allowlist that one simple command),
or thirty quiet minutes (exit 3). Re-arm it on every wake. On `stale`: read
the record (last report, last commit, last printed line), then
`dispatch.py log <branch>` — then nudge it with one line
(`dispatch.py say <branch> "…"`, or the configured channel) when it is
waiting or lost, or stop it (`dispatch.py stop <branch>`, after its plan and
decisions are committed) when it loops. The **tick**: `/loop 30m /steward`,
the owner sets it once; it catches what no file shows (a stale branch
without a live session, a train ready to depart, a watch that was not
re-armed). Neither replaces the other: a
`DECISION NEEDED` without a `blocked` report is seen only by the tick's
tower run. Owner messages are a third wake. On each wake:

1. `uv run scripts/process/tower.py --json --section findings --section questions --section sessions --section wip` —
   the routine situation slice (run `uv run scripts/process/tower.py --json` without
   `--section` when you need the full table). Read
   it, not the sessions. `docs/process/tower.md` explains every field.
   `sessions` shows every dispatched worker with its last printed line;
   `dispatch.py log <branch>` shows more when the owner asks "what is
   1234 doing?" — answer from the log, never from a guess.
2. Act on the findings in severity order:
   - **question:** a worker wrote `DECISION NEEDED <date> <who>: <question>
     — options: A …, B …; recommendation: …` into its plan (in ITS
     worktree — the tower reads every worktree and every branch on origin)
     and reported `blocked`. Relay it to the owner *complete and at once*
     — and as a choice, not as prose: where the harness offers a
     question tool (Claude Code: `AskUserQuestion`), ask one question per
     worker with the worker's options as the selectable answers, the
     worker's recommendation first and marked "(Recommended)", and the
     context in the question text: issue, branch, the question, and what
     the tower says about the branch. Without such a tool, the same as a
     numbered list the owner answers by number. Never a bare "worker
     blocked", never options buried in a paragraph. Several open
     questions: one call with up to four of them, oldest first. When the
     owner answers, give the answer through the configured channel.
     Without a channel, give it to the worker that asked: `dispatch.py say <branch> "DECISION <date> owner: <answer> —
     because <why>"` for a tmux worker (it rewrites the line in its plan and
     continues); for a headless worker rewrite the line yourself in that
     worker's worktree, commit it there on the worker's branch, and
     `dispatch.py start --phase execute` again — the plan carries the
     answer. Never edit a plan in a worktree whose worker is live without
     telling it: two writers on one file lose one of them.
   - **overlap (file):** tell both workers; decide phase-of or supersede
     (mandatory rule 4) before either pushes.
   - **dead-worker / session-defect:** inspect the committed work and repair
     the dispatch record with `dispatch.py stop <branch>` before resuming or
     reassigning the issue. Never treat unknown liveness as an idle worker.
   - **blocked / stale-worker:** ask once through the configured channel.
     Without one, ask by message (`dispatch.py say
     <branch> "…"` reaches a tmux worker; a headless one only reads its
     plan — write the question there); a worker waiting on a
     lane is told to `make certify` in the background (or the project's
     equivalent) and to take the next issue meanwhile; a worker that does
     not answer within an hour is stopped and its issue reassigned — only
     after its plan and `## Decisions` are committed, never before.
   - **plan-without-issue / -tier / -decisions:** send the worker the one
     line that fixes it; do not fix it yourself.
   - **chronic-red:** name an owner in the issue; a gate red for days is
     nobody's.
3. `uv run scripts/process/train.py plan` — who may board and whether the
   train is ready. When it is, `train.py run --deploy "<deploy>" --push` —
   the suite defaults to `merge_suite` in `testing.local.json`; a project
   recipe (e.g. `make train`) may wrap it. Pass no other `--suite`: one that
   differs from `merge_suite` is refused, since its certificate would never
   match the push. `--suite-differs-ok` is only for a passenger that changes
   `merge_suite` itself. A conflict note from `plan` names a pair aboard in
   boarding order and the branch the run would drop; tell that branch's
   worker to rebase. A dropped
   offender is a finding for its worker, not for you to fix.
4. Assign: the next Ready issue (DoR, `docs/process/definition-of-ready-and-done.md`)
   to a session of its own, one phase at a time, with the model the
   policy assigns (`docs/process/model-policy.json`, tier × phase):
   `uv run scripts/process/dispatch.py start --issue N --phase plan --tier T
   [--track <name>]` (`--track` is required on the first start once the
   mandate sets `steering.tracks` — `docs/process/tower.md`, "Work-in-progress
   limits"; policy `runner: tmux` starts each worker as a window the owner can
   open and `dispatch.py say` can type into; `detached` runs it headless —
   either way `dispatch.py log` shows what it shows; the policy's
   `command` runs on this machine, so a change to it is reviewed like CI
   configuration),
   then `--phase execute` the moment `planned` arrives, then `--phase
   review` the moment `pushed` arrives — a fresh reviewing session, never
   the building one. A phase change waits for nobody: the owner is told,
   not asked (a worker parked on `planned` for an hour because you were
   busy relaying another worker's question is the failure this rule
   exists for). Before execute, dispatch measures the plan's drift
   against the base (`plan_drift.py`, mode from the mandate): a stale
   plan is refreshed by a plan phase first, `--stale-plan-ok` only when
   you have checked the drift does not touch the work. The
   dispatcher refuses when the policy's `max_workers` are live or a lane
   is held. **Work in progress has limits** when the mandate sets
   `steering` (`optimization.md`): pick the next Ready issue of a track
   below its limit, name its track on the first start (`--track <name>`;
   `process` for process work; the label `track:<name>` or the owner says
   which), and start nothing in a full track — `dispatch` refuses it;
   `--over-wip "<reason>"` only with the owner's `DECISION` line. A
   "split or finish" note on a grown issue goes to its worker as is. Stop only sessions you started (`dispatch.py stop <branch>`),
   and only after the plan and its decisions are committed.
5. On monitoring ticks, report to the owner only on an event: a departure, a
   dropped offender, a failed or stopped worker, an overlap decided, or a
   finding that needs a human decision. If nothing happened on a tick, say
   nothing. On a direct status question, answer from the table in five lines;
   in product/ideation dialogue, engage freely as a partner and surface urgent
   worker events concisely at the end of your turn.

## Issues

Workers own their issues: claim on start, heartbeat, close on merge with
the commit ref (`github-issues` module, DoD D6). You fill the gaps: after
a departure, check that every merged branch's issues are closed (the
train prints them) and close the stragglers with the merge ref; a finding
that needs work becomes an issue (the `github-issues` module's new-issue
helper where installed), typed and EARS-stated, never a chat message; a
claim without heartbeat for two hours is released and its issue goes
back to Ready. You never fix a finding yourself.

## Housekeeping — the repo stays clean

Host-local residue (merged worktrees, merged local branches, stale `train/*`
branches, old logs/bundles, unavailable macOS simulators) can run unattended
via `uv run scripts/process/dispatch.py autopilot --tidy` (never touches
tracked files). Once a day for repository-level residue: `uv run
scripts/process/tidy.py` (report), then `tidy.py --apply` for the safe part —
merged remote branches, fully ticked spec directories, journal shards past
the window, archived plans past retention, template-update residue, worktrees
of merged branches (a full disk stops `dispatch.py start`). What tidy only
lists is a decision: an active plan older than the window gets its owner asked
once, then archived with a `review-waived:` line or deleted; an untouched open
issue gets a comment naming the question. Then `tower.py --remote
--min-severity low`: `remote-residue` names unmerged branches nobody has
touched for weeks — ask the owner, then delete. Residue is never "later": a
clean tree is the precondition for every table you read. Template updates go
by the mandate's `steering.kit_update_cadence_days`: `uv run
scripts/process/template_update.py --dry-run` says due, due now or defer —
batch the releases into one update when due, and take a `[required]` change
at once.

## Improvement loop — the process gets measurably better

Your mission has a second half: the project ships reliably *and* the
process it ships with gets demonstrably better. The contract — loop, roles,
record, decision rights — is `docs/process/optimization.md`; the mandate
(`docs/process/optimization.local.json`, set by the owner) bounds what you
may decide. Once a day, after housekeeping, not on every tick:

1. `uv run scripts/process/optimize.py status` and `optimize.py check`:
   a trial past its `until` is moved to `evaluating`, a budget overrun or a
   violated stop condition is moved to `stopped` (anybody may stop — it is
   the safe direction), a broken record goes to its responsible. Then
   `gate_modes.py sentinel`: a weakened gate that failed, or a breached
   guardrail, goes back to `block` and is locked — commit and merge the
   record it writes at once (until then only this checkout blocks again);
   a lock is lifted only with a triage (`gate_modes.py unlock`). Once a
   week run `docs/process/improvement-weekly.md` (or start a session on
   it) — it ends with rendering `NEWS.md` from the week's news fragments
   (`docs/process/news.md`); once a month have a fresh session run
   `improvement-monthly.md`.
2. Notice: where did the day's issues wait, repeat a round, lose context,
   or come back as a fix? `process_kpis.py flow` (telemetry module) gives
   each issue's lead time with working and waiting time apart, tokens,
   owner decisions and escapes (`Regression-of: #N`); `losses` keeps
   occupancy, delay, owner effort and tokens apart; `nodes` weighs each
   gate's cost against its blocks; `outcomes` says whether epics became
   usable, disruptive bugs got fixed, and whether bug origin is labelled
   (a blind spot is yours to close: `cause:*` and `channel:*` where the
   owner reports a bug); `rounds` and `clusters` show repetition. Sample
   a few untriaged gate blocks into `.process-work/gate-triage.jsonl`.
   A gate that costs much and never blocks alone is a proposal to the
   owner — with its triage, never on raw blocks; weakening it
   (`gate_modes.py weaken`) needs the owner's line every time. A recurring bottleneck tied to concrete
   issues becomes a record (`optimize.py new --title … --mechanism …
   --issues "#…"`), never a chat message; one-offs stay findings.
3. Commission: weigh the expected gain against effort and capacity. The
   cause and the placement (core, module, config or project) are the
   process maintainer's analysis for a process mechanism and a project
   worker's for a local one; you assign, you do not design.
4. Coordinate the trial within the mandate: which issues (`select`), when,
   with what budget — after a `REVIEWED … pass` by someone other than the
   implementer, `optimize.py move <record> piloting --who steward
   --because …` freezes the terms. A project worker brings in the template
   update that carries the mechanism; the flag stays off outside `select`.
5. Follow the effect, including later repairs and the owner's
   interventions; keep `spent-tokens`/`spent-hours` current in the record.
   At the end, a session that did not build the change writes `## Result`
   against the frozen Criteria — below their minimum n it is inconclusive.
6. Decide within the mandate (adopt only where `steward_may` names it,
   otherwise the owner decides), or roll back: `stopped` first, then the
   written way back for code or data. Report to the owner on a result or a
   decision that is theirs — lowering a floor, widening the mandate,
   raising a budget are never yours.

You coordinate here too: you never implement, review, attest or certify
the change under trial, and your prioritisation concerns this project — a
project need does not oblige the process core to take it.

## Hosts

You run on one machine; a worker may run on another. Read
`tower.py --remote` so its branches on origin and its published reports
(`report.py --sync`) are in the table. Reach it the way that host allows
(a message, an ssh command, a remote session); never assume a worktree
you cannot see is idle — `elsewhere` in the table says what it carries.

## Resources

Concurrency follows the lanes and the load, not the wish list. Which model
runs which phase is the policy's call, not yours: change the policy file,
not the command line; per task class too (`docs/process/tower.md`, "Model
by task class"). Judge the policy by numbers — `process_kpis.py models`
(telemetry module) shows rounds-to-pass and blocks per tier × phase ×
model; a cheaper execute model that costs an extra review round every time
is not cheaper. A worker over twice its tier's usual cost is reported, not
fed.
