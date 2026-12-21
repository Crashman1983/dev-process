# Run identity · one run per branch slot, every slot change checks it

Release plan (single stream), 2026-12-21. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** `6d2f9db7` (main after the rolled-items plan record).
- **Tier:** 3. It changes who may write or remove a branch's dispatch record, which report counts as a run's own, the lock every record writer takes, and one drain admission rule. It is **on by default, with no flag** (owner).
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung): a Codex plan review in a fresh session (at most 2 rounds), a Codex code review in a fresh session (at most 3 rounds); Claude builds and fixes.
- **First cut:** C6, the conversion of the three lock-free mutators and the two already-locked field writers (see Cut rule). It closes none of the four races, so cutting it keeps the goal.

## Owner's scope

DECISION 2026-12-21 owner: "Ein Umbau-Release".
DECISION 2026-12-21 owner: "Ja, autonom (Empfohlen)".

The second answer approved the lead's scope question. In that scope every run gets its own id, a change to the branch slot counts only while the id still matches, and one lock order holds everywhere. The four proven races are fixed. The release adds no new capability. Packet binding and the remote items stay out, and the change is on by default because it fixes bugs. Everything else in this plan is a lead decision or is marked LEAD READING.

## Goal

The dispatcher keeps exactly one run in each branch slot and never confuses that run with another one:

1. A stop, a retirement or a field update acts only on the run its caller judged. It never acts on a run that took the slot since that judgement.
2. No record writer and no record remover runs outside the branch lock. All of them take the locks in one order.
3. A run advances only on its own report, never on another run's line from the same second.
4. A drained queue row never overwrites an ended run whose `blocked` or `failed` report is still the steward's.

The four races that the base fails today must pass after the change (AC-1 to AC-4). Every other decision, argv, environment, record field, prompt and output line stays the base's, except for the `run_id` field and the `PROCESS_RUN_ID` variable this release adds.

## Why earlier attempts failed and what this changes

Both streams of the rolled-items plan were cut at plan review round 2, the cap ([2026-12-21-v142-rolled.md](2026-12-21-v142-rolled.md), Decisions). [Packet](2026-12-21-v142-packet.md) had 5 new blockers in round 2 and [Remote repair](2026-12-21-v142-remote.md) had 7. In each stream, each round found the same class one step further along the run. The packet plan's round-2 reason says it directly: the packet "must own the queue, the branch slot and the report identity; each of those lives outside a narrow launch option". The remote plan found a stop overtaken by a spawn and a replacement record superseding a hold.

The lead classified the 240 blockers since the prove-or-remove release:

| Class | Count |
|---|---|
| (A) run identity: a stop, report or write that reaches another run | 35 |
| (B) lock check-then-act: a read, then a write that another actor can overtake | 10 |
| both | 8 |

Together that is 36 % of the dispatcher blockers, and 56 % of the blockers in the two cut rolled-items plans. Each of those plans added its own identity check (`expect=`, `_same_source`, an invocation compare) to its own path. The next round then found the next path that had none.

This release does not add one more narrow check. It fixes the property underneath:

- every run carries a run id from admission on;
- every slot write and every slot unlink is one compare-and-swap on that id, under the branch lock;
- every lock holder uses one order.

Wiring gaps, CLI and git semantics, crash and write order, and cross-host races are other classes, and this release does not close them (Non-goals).

## Current state (base `6d2f9db7`)

Every path below is under `template/scripts/process/`.

**The slot.**
- One record file per branch: `_record_path` (`dispatch.py:2686`).
- `_write_record` (`dispatch.py:2702`) replaces it atomically. It drops the replaced run's grant file and notes the phase history.
- `_valid_record` (`dispatch.py:3657`) type-checks known fields and accepts unknown ones.

**Run identities today.**
- `started` is whole seconds: `started_at` (`dispatch.py:5144`), and the remote record's own `int(time.time())` (`dispatch.py:5381`).
- `invocation` is a uuid4, but only for supervised runs (`_dispatch_codex.py:502`, copied into the record and `launch.json` at `_dispatch_codex.py:505`) and refusal records (`dispatch.py:5240`). Local, tmux and remote records have none.
- `launch_id` is set only with `autopilot.repair` armed (`dispatch.py:4652`).
- `pid` + `pid_start`, and `tmux_window`.
- The worker's environment is `worker_vars` (`dispatch.py:5220`).

**Writers and their locks.**
- `_launch_local` writes at `dispatch.py:4483` and `_launch_supervised` at `dispatch.py:4424`, both inside `_fallback_launch` (`dispatch.py:5877`).
- `_fallback_launch` takes the branch lock only when a fallback intent or the drain's `_LAUNCH_CHECK` is present (`dispatch.py:5882-5885`). A plain foreground `start` therefore publishes under START_LOCK alone (`dispatch.py:4547`).
- `_launch_remote_tmux` (`dispatch.py:4369`) and `_launch_remote_run` (`dispatch.py:4395`) write after their `_fallback_launch` block.
- The refusal record of `codex_refused` is written under START, then branch (`dispatch.py:5254-5259`).
- `_pending_write` (`dispatch.py:6511`, from `watch_prompts` `dispatch.py:6452`) takes no lock and compares only `started` (`dispatch.py:6518`).
- `_continue_failed_row` (`dispatch.py:10190`) takes START and the slot lock file directly and non-blocking (`dispatch.py:10201`), then writes (`dispatch.py:10207`).
- `judge_plan_gates` holds the chain lock only. It compares `_chain_identity_matches` (`dispatch.py:12717`) and writes (`dispatch.py:12720`).

**Unlinkers.**
- `_stop` (`dispatch.py:6679`) loads whatever the slot holds (`dispatch.py:6681`) and unlinks it at `dispatch.py:6692`, `6713`, `6720`, `6739` and `6785`. It does this under the branch lock that `stop` takes (`dispatch.py:6675`), with no expected identity.
- The callers of `stop`/`_stop`:
  - `_chain_stop` (`dispatch.py:13118`, with repair off);
  - `_handoff_locked` (`dispatch.py:13648`, after `_same_source` at `dispatch.py:13601`);
  - the CLI `stop_branch` (`dispatch.py:8094-8095`) and `_stop_cancelling` (`dispatch.py:8144`);
  - the owner-veto requeue with repair off (`owner_questions.py:1667`).
- `_stop_for_prompt` (`dispatch.py:6535`) checks `started` + `tmux_window` with no lock, kills the window and unlinks (`dispatch.py:6570`).
- `forget_branch` (`dispatch.py:1784`) runs with no lock and no identity. It unlinks every non-alive record of the merged branch, and records of other branches whose issue is done (`dispatch.py:1814`). Its callers are `auto_reap_worktrees` (`dispatch.py:2262`, reached from `_start` `dispatch.py:4949` and from the chain), `finish.py:1424` and `train.py:8161`.

**Locks.**
- `process_git.FileLock` (`process_git.py:599`) is a per-path `threading.Lock` plus `flock`. It is not reentrant: a second entry for the same path in one thread blocks.
- The Queue lock is `_QueueLock` (`dispatch.py:6857`). Its entry migrates a legacy queue under START (`dispatch.py:6843`).
- START_LOCK is `dispatch.py:4005`.
- The branch lock is `_review_slot_lock` (`dispatch.py:5872`).
- The orders seen today:
  - chain lock, then auto-reap, then `_chain`, then drain (`dispatch.py:9530-9548`);
  - drain: Queue → START → branch;
  - `_handoff_locked`: Queue → branch (`dispatch.py:13596`);
  - `_stop_cancelling`: Queue (non-blocking) → branch;
  - `_continue_failed_row`: START → branch;
  - cold start: branch → lease (`dispatch.py:11320`, `dispatch.py:11397`).
- No inversion was found. The defect is coverage: two writer lock sets that do not exclude each other, three lock-free mutators and one chain-locked writer.

**Comparators that decide slot ownership, and disagree.**
- `_same_source` (`dispatch.py:13122`): started, phase, branch, invocation, launch_id.
- `_same_chain_session` (`dispatch.py:13861`): started, phase, branch, then `_chain_identity_matches` (`dispatch.py:13879`, the session fields of `blocked.py:11`, with no invocation or launch_id).
- `_pending_write`: started only.
- `watch_prompts` (`dispatch.py:6479`) and `_stop_for_prompt`: started and tmux_window.
- `_stop`: no comparison at all.

**Report selection.**
- `session_report` (`dispatch.py:8982-8996`) filters by invocation only for `publisher == "controller"`. Otherwise it takes the newest line of the branch whose epoch is at or after the record's `started` second.
- Dispatch writes report lines on a run's behalf at these sites:
  - `_publish_claim` (`dispatch.py:5790`);
  - `handoff` (`dispatch.py:6180`);
  - `_stop_for_prompt` (`dispatch.py:6558`);
  - `_stop`'s `idle` (`dispatch.py:6778`);
  - `_emit_once_blocked` (`dispatch.py:9571`);
  - the controller's `pushed` (`execute_publish.py:620`).
- `make_report` (`report.py:257`) reads `PROCESS_WORKER`, `PROCESS_PHASE` and `PROCESS_MODEL` from the environment.

**Admission over an ended record.**
- A tagged intent refuses any record on its branch (`dispatch.py:4898-4907`).
- A drained legacy row calls `start` like a foreground start (`dispatch.py:7639-7650`). It may overwrite any ended record. Only a live session (`dispatch.py:4924`) or unknown liveness (`dispatch.py:4919`) refuses it.
- The chain judges its snapshot (`dispatch.py:13804`) and drains afterwards (`dispatch.py:13835`). A refused drained start waits and delivers `launch-refused` (`dispatch.py:7693-7703`).

**The four races, red on this base** with plain supervised runs and defaults only (probe file `tests/test_probe_races.py`, branch `probe/v142-races`; 5 red, 2 controls green, run 2026-12-21):

1. The chain judges A `execute.pushed` and passes `_chain_same_session`. A foreground B then takes the slot before `_chain_stop`. `_chain_stop` calls `stop()`, which stops B and launches A's review.
2. An owner `stop` on A runs `stop_owned`. Before the unlink, a foreground start B publishes; B never takes the branch lock. `_stop` then unlinks B's record, and B runs with no record.
3. A queued plain execute drains over B's ended `blocked` record. This happens both sequentially (an admission rule) and between the chain's snapshot and its drain (a race). B's `blocked` is never judged.
4. B starts in the second in which A reported `pushed`. `session_report` lends A's line to B, so B is stopped and reviewed.

## The invariant

Every branch slot holds at most one record. Every record written from this release on carries a `run_id`, minted once at admission for every route (local, tmux, supervised, remote, refusal). Every write or unlink of a slot is a compare-and-swap. Under the branch lock, it re-reads the slot and acts only if the slot still holds the run its caller expects. "Expects" means either the record the caller judged or read, or "the record admission saw, or nothing" for a new start. Otherwise it changes nothing and says so. Every holder of more than one of these locks takes them in the order chain → Queue → START → branch → lease → holds. A report that names a `run_id` belongs to that run only. A report without one is selected as on the base.

## Changes

All changes are in `dispatch.py` unless noted. Every site not named here stays byte-identical.

### C1 · A run id at admission, on every route

- `_start` mints `run_id = uuid.uuid4().hex` next to `started_at` (`dispatch.py:5144`), before `worker_vars` (`dispatch.py:5220`).
- `worker_vars` gains `PROCESS_RUN_ID`. Through `spec.extra` it reaches the local worker (`_worker_env`), the supervisor and its worker (`_codex_env`), and the remote hand-over's environment.
- The id goes into each of these records:
  - the record built in `record_step` (`dispatch.py:5470`);
  - the remote record (`dispatch.py:5380`);
  - the refusal record of `codex_refused` (`dispatch.py:5237`).
- A supervised run's `launch.json` gets the id through its existing copy of the record (`_dispatch_codex.py:505`). `_dispatch_codex.py` does not change.
- A dry run mints an id but writes and prints nothing new.
- No output line names the id.
- `_valid_record` adds `run_id` to its string-typed fields (`dispatch.py:3660`).
- The cold-start arm writes no branch record and is not touched.

### C2 · One comparator: `_same_run(a, b, legacy)`

- **Both records carry `run_id`:** they are the same run exactly when the ids and the branch are equal.
- **Neither carries one** (records from before this release): the call site's own base comparator decides, passed as `legacy`. That keeps today's decision for every old record.
- **Only one carries one:** they are different runs. A record never gains a `run_id` after it is written, because only admission mints one.

| Site | Becomes | `legacy` (the base comparator, unchanged) |
|---|---|---|
| `_same_source` at `_handoff_locked` (`dispatch.py:13601`) | `_same_run` | `_same_source` |
| `_same_chain_session` (`dispatch.py:13870`) | `_same_run` for the identity; the `unknown` and `remote` checks stay | started, phase, branch, then `_chain_identity_matches` |
| `judge_plan_gates` (`dispatch.py:12717`) | `_same_run` | `_chain_identity_matches` |
| `_pending_write` (`dispatch.py:6518`) | `_same_run` | started |
| `watch_prompts` (`dispatch.py:6479`), `_stop_for_prompt` (`dispatch.py:6541`) | `_same_run` | started and tmux_window |
| `_stop` with an expectation (C4) | `_same_run` | `_same_source` |
| publish check (C3), `forget_branch` (C6) | `_same_run` | `_legacy_same`: started, phase, branch, invocation, launch_id, pid, pid_start, tmux_window |

These comparators stay as they are, deliberately:

| Comparator | Why it stays |
|---|---|
| `_fallback_launch`'s intent check (`dispatch.py:5889`) | It binds a review fallback row to the refusal record's `invocation`, which is a uuid4 per refusal record. Run id adds nothing. |
| `_session_gone` (`dispatch.py:6193`) and `publish_guard.revoked` (`publish_guard.py:148`) | Supervised runs only. `invocation` is already unique per supervised run. |
| `_launch_gate` (`dispatch.py:7997`) | Repair-only. It compares a queue entry's `source`, which carries no run id. Any record that is not the source holds or waits, and nothing launches over it, so it fails safe. |
| cold start (`dispatch.py:11161`, `dispatch.py:11216`) | Its own launch log, behind its own flag. |
| `_continue_failed_row`'s `launch_id` compare | Armed only. `launch_id` is unique per launch. |

### C3 · The branch lock is the slot's only door

- **The lock.** `_review_slot_lock(root, branch)` keeps its signature and becomes reentrant within one thread. A `threading.local` holds the set of slot lock paths this thread holds, and a nested entry for a held path yields without acquiring again. This is needed because `FileLock` is not reentrant: without it, `_slot_cas` inside `_fallback_launch` would deadlock the thread. Other threads and processes still block on the lock, as before; the set is per thread, so race 2's second thread really waits.
- **The non-blocking form.** `_review_slot_try(root, branch)` is the same lock taken non-blocking, raising `BlockingIOError` when busy. It is a separate helper because existing tests replace `_review_slot_lock` with two-argument wrappers (`tests/test_execute_publish.py:381`, `:394`, `:1156`), and those wrappers must keep working.
- **The helper.** `_slot_cas(root, branch, expect, new, *, absent_ok=False, same=None) -> bool` is the only caller of `_write_record` and the only code that unlinks a record file.
  - It enters `_review_slot_lock` only when this thread does not already hold that slot, so a test's wrapper around the lock runs once per real acquisition, as on the base. Then it reads the raw slot.
  - It acts only if the slot holds `same(expect, current)`, or is empty with `absent_ok`, or is empty with `expect is None`.
  - Then it writes `new`, or unlinks when `new is None`, and returns True. Otherwise it changes nothing and returns False.
  - The default for `same` is `_same_run` with `_legacy_same`.
- **The start's publication.**
  - `LaunchSpec` (`dispatch.py:4224`) gains `slot_expect`: admission's record of the branch from `all_records` (`dispatch.py:4918`), or None. Both constructions pass it (`dispatch.py:5390`, `dispatch.py:5628`).
  - `_fallback_launch` always takes the branch lock; the early return at `dispatch.py:5883-5885` goes. Under the lock, before it yields, it checks that the slot is empty or holds `_same_run(current, slot_expect)`. Otherwise it drops the grant file and raises `_SlotChanged(ValueError)`. Every arm catches `_SlotChanged` itself. It prints `dispatch: not started — the branch slot of <branch> changed since admission (<run_id or started of the record now there>)` and returns rc 3, with no spawn and no record written. It never escapes as a raw `ValueError`: in `_drain` that would reach `except Exception: … raise` and end the tick. The drain treats the rc 3 as any refused start (`launch-refused`, the row stays).
  - The fallback-intent check and the drain's `_LAUNCH_CHECK` keep their place and their effect inside the same lock.
- **The arms.**
  - The local write (`dispatch.py:4483`) and the supervised write (`dispatch.py:4424`), both already inside that block, become `_slot_cas(expect=slot_expect, absent_ok=True)`.
  - The remote writes (`dispatch.py:4369`, `dispatch.py:4395`) also become `_slot_cas(expect=slot_expect, absent_ok=True)`. Each remote arm's `_fallback_launch` block extends over its existing `spec.observe` and the write, so the spawn and the record write happen in one lock section and no other actor can come between them. The order of the steps inside stays the base's.
  - The remote arms' existing failure exits (rc 1 for a failed hand-over) stay where they are, inside that section.
- **The empty slot is allowed.** "The slot as admitted, or now empty" is required: an owner `stop` may remove the admitted dead record while the start waits for the lock (race 2's green path).
- **The refusal record.** `codex_refused` (`dispatch.py:5254-5259`) keeps its lock and its `_unhanded_review(prior)` check, and writes through `_slot_cas(expect=prior, absent_ok=True)`.
- **What a stop waits for.** The branch lock now covers a plain start from the pre-spawn check through the record write. For the supervised arm that span includes `codex_run.launch`, the record write, `_remember_issue`, the steering claim (when `steering` is configured) and `activate`. That is the span the drain's armed path already holds the lock for today. A `stop` of that branch waits for it; a `stop` of another branch does not.

### C4 · Stops take the run their caller expects

- `stop(root, branch, *, force, keep_report=False, expect=None)` and `_stop(..., expect=None)`.
- After the load at `dispatch.py:6681`, with `expect` set and `not _same_run(expect, rec, legacy=_same_source)`, `_stop` prints `dispatch: <branch> holds another run than the one judged — not stopped` and returns 3. Nothing is signalled, no report is written and the record is kept.
- `_stop` keeps a copy of the record as read, before the defect repair mutates `rec` (`dispatch.py:6722-6728`). Every unlink (`dispatch.py:6692`, `6713`, `6720`, `6739`, `6785`) becomes `_slot_cas(expect=<that copy>, new=None)`.
- Under the lock `stop` holds, with every writer now taking it, that CAS cannot fail for current writers. If it fails, `_stop` prints that the slot was replaced during the stop and that the record is kept, and returns 3.
- **The callers:**

| Caller | `expect` | On refusal |
|---|---|---|
| CLI `stop_branch` (`dispatch.py:8094-8095`), `_stop_cancelling` (`dispatch.py:8144`) | None: the record `_stop` loads under the lock. LEAD READING of "CLI stop: the record it read": the CLI reads under the lock, so its behaviour is the base's and no owner stop is lost. | as on the base |
| `_chain_stop` (`dispatch.py:13118`) | `ctx.record` | rc 3: the tail delivers `refused-stop` (`_tail_hold`); nothing is queued |
| `_handoff_locked` (`dispatch.py:13648`) | `found[1]`, the re-read already compared by `_same_run` | the existing roll-back and `HandoffRefused` |
| `owner_questions._requeue` (`owner_questions.py:1667`) | `ctx.record` | the existing "could not be stopped … retried next tick". The veto stays open, and the next tick judges the record now in the slot, so the veto is not lost. |

### C5 · Reports carry the run id; `session_report` respects it

- **`report.make_report`** (`report.py:257`) gains `run_id` (a sentinel default). An explicit value wins, and None means the line gets no field. The default takes `PROCESS_RUN_ID` from the environment only when the line's `worker` equals `PROCESS_WORKER`. So a worker that writes `--worker <other branch>` never stamps its own id on another branch's line. The CLI (`report.py:634`) uses the default.
- **Dispatch-written lines pass the record's id:**
  - `_publish_claim` (`dispatch.py:5785`, gains a `run_id` parameter from `rec`);
  - `handoff` (`dispatch.py:6180`);
  - `_stop_for_prompt` (`dispatch.py:6558`);
  - `_stop`'s `idle` (`dispatch.py:6778`);
  - `_emit_once_blocked` (`dispatch.py:9571`);
  - `execute_publish.py:620` (`rec.get("run_id")`).
- **Branch-level lines keep the default** and therefore stay unstamped outside a worker of that branch: `finish.py:1429`, `train.py:8155`, `train.py:8356`.
- **`session_report`** (`dispatch.py:8982`): when the record carries `run_id`, a line that carries a different `run_id` is skipped. Everything else is the base's: the controller-`pushed` filter, the epoch rule and the newest-wins rule. Lines without `run_id` are still selected by branch and second.
- **Its readers** all go through `session_report` and get the filter. That covers every `dispatch.py` caller, `owner_questions.py:1759`, `owner_questions.py:2087` and `tower.py:742`, `1320`, `1761`, `1826`.
- **The synthetic record at `dispatch.py:7910`** (a queue source) has no `run_id`, so its selection is the base's.

**Readers that select by branch without `session_report`, deliberately untouched:**

| Reader | Why it stays |
|---|---|
| `owner_questions.newest_block` (`owner_questions.py:1729`) | It requires the branch's single newest line to equal the identity of the record's own `blocked`, which was picked through `session_report`. A newer line of another run makes it "changed", so it fails safe. |
| `execute_publish.py:212` | It looks for a steward hold on the branch, and only for `publisher=controller` records (flag off by default). Any run's steward hold should stop a publication. |
| `_the_train_drop` (`dispatch.py:7844`) | It matches train-written lines by report identity. Train lines name no run. |
| dwell clock (`dispatch.py:11739`), umbrella order (`dispatch.py:11940`), `tower.py:1466`, `tower.py:1776`, `train.py:5333` | Visibility and ordering only, per branch by design ("the branch's last word"). No stop, queue or advance reads them. |

**Other branch-keyed readers from the inventory, deliberately untouched:**

| Reader | Why it stays |
|---|---|
| hold stamps and `_close_gone_holds` (`dispatch.py:11417`) | Stamps carry `started` and `invocation`. A same-second local replacement shares a stamp, so its hold is not re-delivered; the hold itself stays open and names the branch. Visibility only. |
| `_note_phase` (`dispatch.py:2789`) | Phase history, coalesced by phase and `started`. It decides no slot ownership. |
| `review_route` (`dispatch.py:1196`) | It reads the current review record's route for plan D. Whatever run is in the slot is the one asked about. |
| `_same_line` (`dispatch.py:7173`), `_queue_scope` (`dispatch.py:11505`), `_record_scope` (`dispatch.py:11512`) | Queue identity and hold scopes. They name a branch, not a run. |
| `_records_by_launch_id` (`dispatch.py:7737`) | It already reads by id (`launch_id`, armed). |

### C6 · The lock-free mutators and the other field writers (first cut)

- **`_pending_write`** (`dispatch.py:6511`) reads the stored record inside `_slot_cas(expect=rec, same=_same_run(legacy=started))`. It never resurrects a removed record (`absent_ok` False).
- **`watch_prompts`'s** replacement check (`dispatch.py:6479`) uses `_same_run(legacy=started and tmux_window)`.
- **`_stop_for_prompt`** (`dispatch.py:6535`) runs its load, identity check, kill, report and unlink under `_review_slot_lock(root, branch)`, and unlinks through `_slot_cas(expect=<loaded>)`. Its callers (`_autopilot_prompts` `dispatch.py:11811`, the CLI `dispatch.py:14168`) hold no slot lock.
- **`forget_branch`** (`dispatch.py:1784`): for each listed non-alive record it does the following:
  1. enter `_review_slot_lock(root, rec_branch, nonblocking=True)`;
  2. re-read the slot;
  3. require it still not alive and `_same_run(listed, current)`;
  4. kill the window, drop the grant file and unlink through `_slot_cas`.

  A busy lock skips that record; it stays for the next reap or for `stop`. The lock is non-blocking because `finish.py` and `train.py` call `forget_branch` and their own locks are outside this order.
- **`_continue_failed_row`** (`dispatch.py:10201`) takes `_review_slot_lock(..., nonblocking=True)` in place of the raw `FileLock` on the slot path, and writes through `_slot_cas(expect=on_disk)`. Its only caller is a chain judge (`dispatch.py:12444`, via `continue_dead_resume`), which holds no slot lock, so reentrancy never turns its non-blocking attempt into a silent skip.
- **`judge_plan_gates`** (`dispatch.py:12713-12720`): its load, compare and write run inside `_review_slot_lock(root, branch)` through `_slot_cas(expect=current, same=_same_run(legacy=_chain_identity_matches))`. The order is chain → branch.

### C7 · The drain does not overwrite a run the steward owns (race 3)

- **Marking the drained start.** `_drain` passes `_drained=True` to `start` (`dispatch.py:7639`). `start`/`_start` take it as a private keyword, as they take `_queued_intent`. It is part of `again`, so a re-route keeps it. It is not keyed on `_SPAWNED` (the launch-seam goldens set it) or on `_LAUNCH_CHECK` (None when unarmed).
- **The rule.** In `_start`, under START, after the slot read at `dispatch.py:4907`, a drained start refuses when all of these hold:
  - the slot's record is ended: not live, not `unknown`, not `remote`, and no `launch_refusal`;
  - the record's own report is `blocked` or `failed`. That report is `session_report` with C5, over the reports without train-written lines (`tower._train_written`), as `handoff` and `_emit_once_blocked` read them (`dispatch.py:6155`, `dispatch.py:9567`). A steward's `blocked` counts: it is the steward's word;
  - the entry is not an owner-answer resume (`resume`).
- **The refusal.** It prints `dispatch: not starting — <branch> holds an ended run (<run_id or started>) whose <state> report is the steward's; dispatch.py stop <branch> releases it` and returns 3. The drain's existing path then applies (`dispatch.py:7693-7703`): the entry waits and stays queued, the `launch-refused` hold names the reason, and nothing launches. The chain's next tick judges that record by its row, as on the base.
- **LEAD READING of "unjudged report".** It means a report the chain hands to the steward. For every chain row, a record whose own report is `blocked` or `failed` is either retired before its successor is queued, or held:
  - the repair-off tail stops before it queues (`CHAIN_TAIL`, `dispatch.py:12296-12306`);
  - the owner effects stop before they queue;
  - the armed handoff queues and retires in one critical section.

  Such a record still on file is therefore held or not yet judged. The owner-answer resume is the one designed exception: it keeps its ended source (`retire=False`), so it is exempt. A grep for `retire=False` over `template/scripts/process/*.py` finds only that route (`owner_questions.py:1871`; the docstring at `dispatch.py:13572`).
- **What does not change.** Ended records with any other own report (`pushed`, `planned`, `review-pass`, `done`, `idle`, `started`), or with no report, keep today's overwrite. Foreground starts keep today's rule: races 1 and 4 need a foreground start over an ended `pushed`. Tagged intents keep theirs (`dispatch.py:4904`).

### C8 · Registry and docs

- **`template/docs/process/mechanisms.json`** gets one entry:

  ```json
  {"id": "check.dispatch.run_identity", "kind": "check", "default_mode": "blocking", "source": {"script": "scripts/process/dispatch.py"}, "catch": "none", "cost": "none", "missing": {"catch": "slot refusals per run id", "cost": "slot refusals per run id"}, "scope": []}
  ```

  `blocking` is the mode of the existing always-on script checks. `required` is used only by record and rule kinds.
- **No row in `template/docs/process/autopilot.md.jinja`.** That page documents opt-in autopilot mechanisms, and this is none. The one new refusal surfaces as the "drain launch refusal" hold that the page already lists. No behaviour text there changes.
- The release notes (EN/DE) name the drain rule, the stop refusal, the new record field and the new environment variable.

## Compatibility

- **Records written before the upgrade** (no `run_id`):
  - every comparison falls back to the site's base comparator (C2);
  - `session_report` selects their reports as on the base;
  - `_stop` without an expectation stops them as on the base;
  - with an expectation (the chain, the handoff, the veto requeue), `_same_source` decides. That is today's handoff check, and it passes for an unchanged record.
- **Reports without `run_id`** (an older `report.py` in a worktree forked before the update, a remote worker on an older template, a steward's `--worker` hold, train and finish lines) are selected as on the base. Race 4's window stays open only for such lines (Risks).
- **Mixed versions during a copier update.** Records live in this clone's common directory, and `copier update` replaces every script at once.
  - A supervisor that is already running keeps its loaded old modules. It writes no branch record (the dispatcher writes it), so nothing changes there.
  - A `dispatch.py chain` or `start` process that started before the update and finishes after it can still write without the branch lock. That is the base's behaviour, for one tick at most.
  - A new start then publishes over the old record by `_same_run(…, _legacy_same)`. Both sides lack `run_id` there, so the legacy compare holds.
- **In-flight runs at upgrade** keep their records without `run_id` until they end. Their workers' environment has no `PROCESS_RUN_ID`, so their reports have no `run_id` and are selected as on the base. The first start after the upgrade mints ids.
- **Readers outside the dispatcher** (`merge_route.py`'s pre-push guard, `tower.py`, `train.py`) ignore an unknown record key. No reader rejects unknown report keys.

## Acceptance and independent enforcement

**Test setup.**
- The probe tests move into `tests/test_dispatch_run_identity.py`, renamed after their property. They keep the `review_repo` fixture from `tests/test_dispatch_codex.py`, the real `_dispatch_codex` supervisor and the wrapped fake `codex`/`claude`.
- Two adaptations:
  - `Probe.report(state, run)` takes the run's record explicitly and writes a line as that run's worker would. It sets `PROCESS_WORKER` and, only when that record has one, `PROCESS_RUN_ID` to the record's `run_id`. It never reads the slot: test 4's `_same_second_b` unlinks the slot before each retry, and a retried `pushed` must still be A's. On the base there is no `run_id`, so the base's window is exercised.
  - In test 4, the base-window line `assert lent is not None` becomes the property `assert session_report(b, …) is None`.
- Every new test reads new fields with `.get`, so a red on the base is an assertion, never a `KeyError` or `TypeError`.

| AC | Criterion | Test |
|---|---|---|
| AC-1 | **Race 1.** A ended with its own push. After `_chain_same_session` passes, a foreground B takes the slot. The chain's tick calls no `stop_owned` for B, B lives, the slot holds B, no review is queued for A, and the tail delivers `refused-stop`. Red on the base: `_chain_stop` → `stop()` stops B (observed: B interrupted, slot empty, one review). | `tests/test_dispatch_run_identity.py::test_chain_stop_never_reaches_a_replacement` |
| AC-2 | **Race 2.** Owner `stop` on live A. Inside `stop_owned`'s window a foreground start B runs in a thread. B's start waits for the branch lock until `stop` returns, then launches. B lives and its record is on file. Red on the base: B publishes inside the window (it holds START only) and `_stop` unlinks live B's record. | `…::test_stop_never_unlinks_a_record_published_in_its_window` |
| AC-3 | **Race 3.** A plain execute row is queued. (a) B ended `blocked` before the tick. (b) B ends `blocked` between the chain's snapshot and its drain. In both, the drained start is refused with rc 3, the row stays queued, `launch-refused` names B's run, nothing launches, and B's record stays. Red on the base: the drain replaces B's ended record in both cases. | `…::test_drain_keeps_an_ended_blocked_record`, `…::test_drain_after_the_snapshot_keeps_an_ended_blocked_record` |
| AC-4 | **Race 4.** B starts in the second of A's `pushed`, which carries A's `run_id`. B never reports. `session_report(b)` is None, B lives and stays in the slot, and no review is queued. Red on the base: `session_report` lends A's line, and B is stopped and reviewed. | `…::test_another_runs_pushed_is_never_lent` |
| AC-5 | **Run id on every route.** A start through each arm writes a 32-hex `run_id`, and two starts give two ids. The arms: local detached, local tmux, supervised Codex (record and `launch.json`), remote tmux, remote run, and the provider-refusal record. The worker's (or supervisor's, or hand-over's) environment carries `PROCESS_RUN_ID` equal to it. A dry run writes no record and prints exactly the base's lines. Red on the base: the record has no `run_id`. | `…::test_every_route_mints_one_run_id` |
| AC-6 | **Report stamping and selection.** `report.py` run with `PROCESS_WORKER=b`, `PROCESS_RUN_ID=x` writes `run_id x`; with `--worker other` it writes none. `_stop`'s `idle` and `handoff`'s line carry the record's id. For a record with `run_id`, `session_report` skips a same-second line of another id and still selects a same-second line without one. Red on the base: no line carries `run_id`, and the other id's line is selected. | `…::test_reports_name_their_run` |
| AC-7 | **Lock coverage and order.** A recorder wraps `process_git.FileLock` entry and exit, ranking Queue < START < branch per thread. It drives these paths: a foreground local, supervised and remote-run start; a drained legacy row; a chain tick that stops; `_stop_cancelling`; the armed `_handoff_locked`; `_continue_failed_row`; `judge_plan_gates`' write; `forget_branch` from a start's reap; `_pending_write`; `_stop_for_prompt`. Every record write and unlink happens while the thread holds that branch's lock, and no acquisition ranks below a lock already held. A seeded helper that takes branch, then START, is flagged by the recorder. Red on the base: the plain start and `_pending_write` write with no branch lock held. | `…::test_every_slot_change_holds_the_branch_lock_in_order` |
| AC-8 | **No lock-free mutator (static).** An AST scan of `template/scripts/process/*.py` checks three rules: `_write_record` is called only from `_slot_cas`; no `.unlink(` on a path from `_record_path(` or `_load_record(` exists outside `_slot_cas`; no `FileLock`/`_FileLock` on a `.review.lock` path exists outside `_review_slot_lock`. The checker flags a seeded source with each of the three. Red on the base: eight `_write_record` callers, and the unlinks in `_stop`, `_stop_for_prompt` and `forget_branch`. | `…::test_no_slot_mutation_outside_the_cas` |
| AC-9 | **Expected-run stops.** Two local runs of one phase start in one second, both while `autopilot.repair` is off, so neither has a `launch_id`. (a) With repair off, the veto requeue judges A and finds B in the slot. (b) With repair armed before the tick, the handoff judges A and finds B. Each refuses (rc 3 or `HandoffRefused`), calls no stop, keeps B's record and queues nothing. The next tick judges B. CLI `dispatch stop` on the same slot stops B as on the base. Red on the base: in (a) the veto requeue's `stop` stops B; in (b) `_same_source` compares started, phase, branch, and an invocation and `launch_id` that are absent on both sides, so it passes and `_stop` stops B. | `…::test_judged_stops_refuse_a_same_second_replacement` |
| AC-10 | **The converted mutators.** In each of these windows a same-second replacement B publishes, and B's record is unchanged and on file afterwards: between `_pending_write`'s read and write; between `_stop_for_prompt`'s check and unlink; between `forget_branch`'s listing and unlink; between `judge_plan_gates`' load and write. Red on the base: `_pending_write` writes `pending_prompt` into B, and the others unlink or overwrite B. | `…::test_field_writers_and_reapers_keep_a_replacement` |
| AC-11 | **The drain rule's bounds.** A drained row over an ended `failed` record is refused as in AC-3. A drained owner-answer resume over its kept ended `blocked` source still launches. A drained row over an ended `pushed` record still launches, as on the base. Red on the base: the `failed` record is overwritten. | `…::test_drain_rule_bounds` |
| AC-12 | **The registry.** It holds `check.dispatch.run_identity`, kind `check`, `default_mode` `blocking`. Red on the base: the entry is absent. | `tests/test_mechanisms_registry.py::test_run_identity_entry` |

**Guards, green on the base by design (not ACs), in the narrow selection:**
- **The launch-seam goldens.** The tests are `tests/test_dispatch_launch_seam.py::test_golden_local_detached`, `::test_golden_local_tmux_and_agy_grants`, `::test_golden_supervised_arms` and `::test_golden_remote_arms`. Their fixtures under `tests/fixtures/launch_seam/` (`local_detached.json`, `local_tmux_agy.json`, `supervised.json`, `remote.json`) stay byte-identical.
  - Every environment the goldens capture passes `_process_env` (`tests/test_dispatch_launch_seam.py:87`, used for the supervisor, the remote run, the local popen and `_tmux_start` at lines 113, 118, 121 and 132), except the remote hand-over's own mark (`handover`, line 454). The prompt lists no environment variable. The harness gets two edits, in the precedent of `NEW_FIELDS`/`_strip_new`. First, `_golden_fields` asserts that `run_id` is 32-hex and equal in the record and the `launch.json` record, and `_strip_new` then drops it. Second, `_process_env` and the remote hand-over's captured environment drop `PROCESS_RUN_ID` after an assertion that it equals the record's id.
  - The fixture JSON, the argv, the cwd, every other `PROCESS_*` variable, rc, the output lines and the spawn evidence are compared unchanged.
- **The probe controls.** `test_3_control_the_chain_holds_an_ended_blocked_execute` and `test_4_control_an_earlier_second_is_not_lent` move as `…::test_control_chain_holds_ended_blocked` and `…::test_control_earlier_second_not_lent`.
- **`…::test_records_without_run_id_keep_base_selection`.** A record written in the base's shape, with no `run_id`, is judged, stopped by the chain and by the CLI, and gets its same-second id-less report exactly as on the base.
- **The narrow selection:**
  - `tests/test_dispatch.py`, `tests/test_dispatch_codex.py`, `tests/test_dispatch_launch_seam.py`, `tests/test_dispatch_chain_table.py`, `tests/test_dispatch_enqueue.py`, `tests/test_dispatch_repair_rows.py`, `tests/test_dispatch_repair_plan.py`, `tests/test_dispatch_continue.py`, `tests/test_dispatch_continue_codex.py`, `tests/test_dispatch_carry.py`, `tests/test_dispatch_watchdog.py`, `tests/test_dispatch_view.py`, `tests/test_dispatch_harness.py`, `tests/test_execute_publish.py`;
  - `tests/test_tower.py`, `tests/test_tower_live.py`, `tests/test_mechanisms_registry.py`, `tests/test_route_words.py`;
  - the owner-question tests.

  The full suite runs in CI on the draft PR.

## Tasks, in order

1. **Red first.** Move the probe tests (adapted as above) and write AC-5 to AC-12. See each fail on the base for the property its row names (`tools/plan_quality.py ac-base`).
2. **C1, C2, C5.** The run id, the comparator, report stamping and `session_report` (AC-4, AC-5, AC-6).
3. **C3, C4.** The reentrant slot lock, `_slot_cas`, the always-locked publication and the expected-run stops (AC-1, AC-2, AC-7, AC-8, AC-9). Then the golden harness edits, with the goldens green.
4. **C7.** The drain rule (AC-3, AC-11).
5. **C6.** The mutators (AC-7 and AC-8 in full, AC-10).
6. **C8**, the release notes, the narrow selection, then a draft PR for full CI.

## Non-goals

- **Packet binding**, the remote pin, and cross-host fencing of a hand-over. The remote arms only get the run id and the CAS write; who stops a remote session is unchanged.
- **No new capability, flag or command**, and no change to `_START_INPUTS`, `queue add`, `_valid_entry`, the chain rows, `phase_over`, the veto and answer rows, `stop_owned`, the supervisor or its receipts. Receipts stay bound by `invocation`, which is unique per supervised run; the record links `run_id` to `invocation`. LEAD READING of "receipts carry run_id": `launch.json` carries it through the record copy, and no receipt reader needs it.
- **The supervisor start-up side finding.** A stop during the supervisor's interpreter start-up, before its SIGTERM handler, kills the run with no terminal receipt (outcome unknown, rc 3, record kept). It fails safe (record kept, steward sees `unknown`), and closing it changes the supervisor. It is not covered here.
- **The other blocker classes:** wiring gaps, CLI and git semantics, crash and write order.

## Risks

- **Regression from default ON (the main risk).** Every changed site is listed in C1–C7, and every other site is byte-identical. Each kind of change has its own guard: the goldens pin argv, environment, record and output; the compatibility guard pins old records; the narrow selection covers chain, queue, repair, continue, carry, owner questions, tower and publication. The full suite runs in CI before merge.
- **A stop now waits for a start's spawn on the same branch.** For a remote run this is up to the hand-over's 300 s timeout (`dispatch.py:4384`). The chain's handoff of that branch waits as well. A stop that used to find no record ("not started by this tool") now finds the record and removes it. Other branches are unaffected.
- **The steering claim publish now runs under the branch lock** for a non-fallback supervised start (seconds of network time). It already ran under START.
- **Race 4 stays open for id-less lines**: an older `report.py` in an old worktree, a remote worker on an older template, a steward line. Such a line in a new run's start second is still lent, as on the base. Closing it would drop lines the chain needs (a lost hold or a stalled chain).
- **A steward who queued a row by hand over a `blocked` or `failed` run** now sees it wait (`launch-refused`) until `dispatch stop <branch>`. That is visible and is the point of race 3. Existing tests that relied on the overwrite would turn red in the narrow selection and are read case by case, never rewritten to pass.
- **`forget_branch` skips a busy slot**, so a dead record can stay one reap longer.
- **A copier update during a running tick** leaves one tick's old writers unlocked (Compatibility).
- **Tests that wrap or count `_review_slot_lock`** (`tests/test_execute_publish.py:381`, `:394`, `:1156`; `tests/test_dispatch_handoff_invariants.py`; `tests/test_dispatch_cold_start_launch.py:461`) may now see one more acquisition: a start's publication under the lock. They are in the narrow selection. A count that changes is read against the property it guards, and is never adjusted only to pass.

## Cut rule

- The first cut is C6: the conversion of `_pending_write`, `_stop_for_prompt`, `watch_prompts`, `forget_branch`, `_continue_failed_row` and `judge_plan_gates`, with AC-10.
- None of the four races depends on C6. Race 2's writer is the foreground start (C3), and race 1's stop is `_chain_stop` (C4). So the cut still closes all four.
- If C6 is cut, two things change:
  - AC-8's scan keeps a named allowlist of exactly the sites C6 would convert;
  - AC-7 drops `_pending_write`, `_stop_for_prompt`, `forget_branch` and `judge_plan_gates` from its driven paths.

  Both are recorded as rolled, with this reason, in the release notes.
- C1–C5 and C7 are not cut: each closes one of the four races. A plan that does not converge at plan review round 2 is cut whole and rolls, and the reason is recorded here.

## Decisions

DECISION 2026-12-21 lead: the run id is a uuid4 minted in `_start` at admission, beside `started`, for every route that writes a branch record (local, tmux, supervised, remote, refusal). Cold start writes no branch record and is out.
DECISION 2026-12-21 lead: `_same_run` compares run ids when both records carry one, treats a record pair where only one carries an id as two runs, and otherwise uses each site's base comparator. Old records keep exactly today's decisions.
DECISION 2026-12-21 lead: `_slot_cas` is the only writer and the only remover of a record file. It runs under the branch lock, which becomes reentrant within a thread, because `FileLock` is not.
DECISION 2026-12-21 lead: `_fallback_launch` always takes the branch lock. A new start may publish only over the record admission saw, or into an empty slot.
DECISION 2026-12-21 lead: the lock order is chain → Queue → START → branch → lease → holds. `forget_branch` takes the branch lock non-blocking because its callers' own locks are outside this order.
DECISION 2026-12-21 lead (LEAD READING): the CLI `stop`'s expectation is the record it reads under the branch lock, so an owner stop behaves as on the base. The chain stop, the handoff and the veto requeue pass the record they judged.
DECISION 2026-12-21 lead: a report naming a `run_id` belongs to that run only. Lines without one are selected as on the base. A worker stamps its id only on its own branch's lines, and dispatch-written lines carry the record's id explicitly.
DECISION 2026-12-21 lead (LEAD READING): an "unjudged report" is a `blocked` or `failed` report of an ended run still on file. A drained start (not a foreground start, not an owner-answer resume) refuses with rc 3 over it, so the row waits under `launch-refused` and nothing launches.
DECISION 2026-12-21 lead: receipts stay bound by `invocation`. `launch.json` carries `run_id` through the record copy, and `_dispatch_codex.py` does not change.
DECISION 2026-12-21 lead: the registry entry is `check.dispatch.run_identity` with `default_mode` `blocking`. `autopilot.md.jinja` gets no row, because no autopilot behaviour text changes.
DECISION 2026-12-21 lead: the launch-seam fixtures stay byte-identical. The harness asserts and then strips `run_id` and `PROCESS_RUN_ID`, as it already does for `NEW_FIELDS`.
