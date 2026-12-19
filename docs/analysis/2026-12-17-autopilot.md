# Autopilot · every state has a next step, checks run once, plans fail early

Release plan · 2026-12-17 · status: **plan only**. No implementation, model run or release is authorized by this document. Base: main at the previous release's tag (`0c8961fc`). Tier 3, because it changes dispatch, attestation, train and gate code.

Route per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung):
- Codex plan review in a fresh session, at most 2 rounds; the owner allowed a third and a fourth round, then changed the method (Method from round 4).
- Refute before the first code round.
- Codex code review in a fresh session.
- Claude builds and fixes.

The release is cut as an umbrella of nine parts (U1–U9) with a cut rule (Cut rule). Parts land in the order of the Tasks section.

## Goal

The dispatcher carries approved work from plan to train without an LLM steward. Every state has a defined next step, a maximum dwell time and a budget, and a held state is visible and delivered once. Tests and gates run once per tree, and later stations read the receipt. Plans and fixes fail at the source: a fix may not create the next round's blocker, an acceptance test must fail on the base, and facts, decisions and consumers are settled before review. Everything new ships opt-in and is armed one mechanism at a time (Activation order).

## Owner's scope (as given, 2026-12-17)

1. v2.135 = Autopilot: mechanical transitions instead of steward turns (roadmap redirect).
2. "Einmal prüfen, oft lesen" in this release (class 2 of the target picture).
3. Shadow only: "Blocker mit rotem Test" and "Code-Cap 3 → 2"; the decision is due in the next release.
4. The Tier 2 plan review becomes a dispatched session; a single family is enough.
5. Good-practice additions:
   - an adaptive train;
   - flake quarantine;
   - a maximum dwell time per state;
   - a budget per issue.
   - Shadow measures: package size against rounds, and lead time from approval to main with its wait share.
6. Efforts with several plans are a layer of the autopilot:
   - budget per effort;
   - "waits for another part" is its own state;
   - a part at the cap rolls to the next release mechanically;
   - owner questions are collected into one round;
   - the next package follows the umbrella order;
   - the integration suite is the authoritative run.
7. Plan quality at the source, active in this release:
   - fix discipline with a check afterwards;
   - acceptance tests must fail on the base;
   - facts and decisions are settled before the plan;
   - a tool searches consumers.
   - In shadow: rounds from 2 on judge only what changed, a list of rejected points, two review axes, and vertical slices. #558, #382 and #284 moved to the next release.

The verbatim answers are in Decisions.

## Non-goals

- **No change to caps, quality floors or review independence.** No hold, veto or gate is removed. The cap values stay at 3 and 2. "Code-Cap 3 → 2" is measured only.
- **No change to round counting.** Train drops keep not counting toward the cap (`check_review.py` counts REVIEW block lines only, `attest.py:386–393`, `:473–481`). The target picture's label "zählt zur Runde" is corrected in the artifact (lead, see Decisions).
- **No remote review outcome.** `_remote_review_outcome` stays a stub that holds (`dispatch.py:7608–7618`). Remote rows keep their hold and are named in the release notes.
- **No Copilot dispatch handoff.** Copilot keeps its prompts. Its dispatch harness stays `other` (`dispatch.py:586–589`).
- **No #558, #382, #284 or #378.** All are in the next release.
- **No flake quarantine (U7.3).** Rolled to the next release (owner 2026-12-18, roadmap deviation).
- **No new required prose rule where a check can do the job** (fix hierarchy, earlier release). The new rule text is limited to the repair and plan rule files, and those files may not grow in words (AC-17).
- **No calibration on downstream numbers.** Defaults come from general practice. Project values go into project config with their source.

## Current state (file:line on the base, paths under `template/scripts/process/` unless noted)

**Chain.** `CHAIN_ROWS` is at `dispatch.py:7335–7368`. The first match wins (`_chain_select`, 7388–7415). The catch-all `Row("default", …, "steward", "steward", "judge_hold")` is at 7367. `judge_hold` (7516–7522) returns an empty `Hold` except for some `unknown` diagnostics; nothing is persisted. Chain-tail refusals (7859–7871, 7966–7975) and queue errors only print. Holds are visible only in the read-only `controller_view` (8118ff). `autopilot()` (7285–7309) runs `TICK_STEPS` (7277–7282) under `_ChainLock` (7099–7102). The branch lock is `_review_slot_lock` (4668); `stop` takes it (5436).

**Silent ends today:**
- **Plan-review block and code-review block:** the review writes `blocked` (4918–4919) → `default`.
- **Rejected handoff:** `_emit_once_blocked` (7217–7246) → `default`.
- **Train drop:** `train.py:7005–7027` attempts a `blocked` report regardless of session liveness → `default`; after a train offer the review record is already gone (7375–7384).
- **Worker without report:** `no-report` (7348), silent.
- **Worker exit 0 without result and with a dirty tree:** the supervisor reports `completed` (`_dispatch_codex.py:620–621`). `terminal.json` holds `dirty_at_exit` and `readable_envelope` (633–639), but no reader uses them for execute (#570).
- **REPLAN rebuild and conflict with main:** both reach `execute.pushed` and hold on stderr through `judge_pushed` (7667–7673).

**Plan review by tier.** `_chain_plan_review_tier` (7917–7932) prints a message and returns `None` for Tier 2, so the work stalls. It sets `redirect` for Tier 3, which leads to `Advance(phase="review", plan_review=True)` (7961–7962). `start()` has no tier floor for plan reviews (3819–3839). The plan-review cell falls back through `cell_for` (531–536).

**Execute handoff.** The controller pushes only after review handoffs: `_autopilot_review_handoffs` skips `phase != "review"` (7165). Execute workers push and report themselves (#556).

**Tower and decisions.** A worker writes `DECISION NEEDED` and `report.py blocked --class decision`. `decision_channel` is static per policy (4049–4059); a configured channel reaches the prompt today (`tests/test_dispatch.py::test_the_policy_decision_channel_reaches_the_prompt`). The code has no active-controller concept and no cold start (#566, #567). `tower.py wait` (2731–2775) only wakes a caller that already runs.

**Next package.** Nothing picks the next approved issue (#568). The queue is filled only by `start`/`queue add` and the chain's own advance.

**Umbrella.** `umbrella.py` `Part` (37–57) has issue, branch, plan, owns, rounds and state. It has no landing order or dependency (`check_range` 471ff checks ownership only). A part lands through `finish --apply --tests`, `--apply --tests CMD`, or a bare `--apply` on a quiet range; `finish` skips the suite on a quiet range even with `--tests` (`finish.py:793–803`). There is no separate integration run (`docs/process/umbrella.md:87–92`).

**Owner waits.** The veto deadline is `veto_hours` (`owner_questions.py:443–445`), set when a record proceeds (658–663). Deadline classification and a veto's late or post-merge follow-up are separate (797–804, 817–837). LIVE-ACCEPT is evidence only (`ui_evidence.py:1627ff`). No owner wait times out, and none may.

**Cost and time.** Token usage per issue is `issue_token_usage` (2616) and `_usage_events` (2631ff). Recorded costs are the `COST work=` lines that `finish.py:977–1054` writes, read by `process_kpis.recorded_costs` (298ff). There is no budget anywhere.

**Receipts.**
- **Certificate key:** `certificate.py` keys certificates by evidence tree plus evidence hash: suite, scope, lane and selection (168, 197, 410, 670). The local toolchain is not in the key [inferred].
- **Stamps:** `pre_push`'s "proved" part hashes testing config and the lane suffix (592–607). `train._suite_key` (2611–2618) already uses `certificate.merge_evidence` and `certificate.evidence_hash`.
- **What already reads receipts:**
  - `finish` reads certificates (819–825).
  - The bundle preflight runs gates only (`make_review_bundle.py:164`).
  - The nightly never reads (`test_select.py:2144`).

**Train.** `departure()` (`train.py:1518–1541`) decides whether to depart; the batched selection boards every eligible branch. There is no maximum and no adaptive size.

**Flakes.**
- **Retry rule:** #490 is implemented in `flakes.py`: retry rule, ledger at `<common>/process-flakes.jsonl`, a finding after 3 heals in 14 days, and one heal per 14 days per test (805, 822).
- **Gap 1, touched tests heal:** a test in a file the change touches can still heal.
- **Gap 2, no ledger on the whole-suite path:** the train's whole-suite FLAKY path (7450–7487) writes no ledger entry.
- **Gap 3, quarantine is prose only:** quarantine exists only as text (`docs/process/testing.md:981–990`).

**Fix rounds.**
- **Repair prompt and rule:** `dispatch.py:2238–2248` with `docs/process/rules/phase-repair.md`, covering ROOT-CAUSE, the differential test, the step rule and REPLAN.
- **Duties:** `attest_evidence.py:138–140` and `fix_round_record_problems` (3625–3652).
- **Fix-size warning:** advisory only (`FIX_PASS_MAX_LINES = 300`, `make_review_bundle.py:1046, 1070–1085`).
- **No before/after plan comparison:** nothing compares a plan before and after a fix for dropped sections, ACs or tasks. Only `check_plan_structure.py:711–730` checks grammar and required sections at head.
- **Named tests at attest:** checked for existence only (`attest_evidence.py:2236–2241`).

**Acceptance tests.** `red_evidence.py` runs tests at `--before <ref>` with the new tests copied in. It is used for fix class tests only. No gate runs AC tests against the base (`attest_evidence.criteria_rows` lists them).

**Facts, decisions, consumers.**
- **DECISION lines:** recognised by `check_review.py:413–416`; their content is not parsed.
- **No anchor check in the template:** the template has no `file:line` anchor check. The maintainer tool `tools/map_anchors.py` has one.
- **Consumers:** `## Consumers` is prose only, and no script reads it.

**Measurement.** `process_kpis.py` already has the following:
- `works_table` (3685–3727) with plan and code rounds and product lines;
- `size_table` (3888);
- `flow_items` (3239), with lead, work and wait but no approval anchor;
- `owner_wait` (6422);
- `_blocks_since_round1` (1225), the objective "late" measure;
- `observe_events.append` (telemetry module).

**Harness parity.**
- **#476:** done for supervised Codex and agy (`dispatch.py:602–609, 4883, 7158`). Remaining: a `codex exec` command in a Claude-policy cell without `harness` is unsupervised (3915, 4056, 4083).
- **#477:** AC-1 to AC-3 are done (167–168, 360–376, 3856–3888). Review effort defaults are `medium` (`template/docs/process/model-policy.codex.json:8`, `template/docs/process/model-policy.antigravity.json:9–10`, `template/docs/process/model-policy.json.jinja:10–11`).
- **#491:** done (1167–1284, 5213–5290). Remaining: own-settings runs are never stopped (5261).
- **#565:** `prepare_review` (`_dispatch_codex.py:691–737`) never passes `--since`. Claude, Copilot and interactive agy decide the delta from prose.
- **#563:** `attest_evidence.author_models` counts review-phase `pushed` rows as authors; `relation()` already says `unknown` for an empty author set (438–469).

**Downstream evidence (one project, orientation only, never a template threshold).** 109 recent review blockers from 19 work items:

| Round | Blockers | Main causes |
|---|---|---|
| 1 | 48 | wrong fact about the code 12, acceptance test that cannot fail or is missing 12, open decision 10, missed consumer 7 |
| 2 and later | 61 | caused by the previous fix 25–44, late finds on unchanged text 8, carried open defects 6 |

Caveats:
- 96 of the 109 are rooted in the plan.
- Existing tools would have caught 17, and a strict plan-time red test 18.
- Two items hold about half the rows, and part of the fix attribution is inferred.

## Method from round 4 (owner decision 2026-12-17)

Four plan rounds did not converge: 9, 7, 9 and 10 review blockers. Each round attacked the previous round's protocol text. The owner chose a change of method; the scope stays.

1. **Fail closed.** Any automation whose trigger, start, transport or receipt cannot be positively established delivers a visible hold and does nothing else. **With every flag off, decisions equal the base exactly.** Only visibility stays always on: holds, the board, the exit dispositions, the digest, the tick observation, U8 signals, U8.4 evidence and U9. Every decision-changing delta has a flag (Activation order).
2. **Invariants instead of protocols for irreversible acts.** The plan states what must never happen. Each invariant is proven by a crash-point and interleaving test through the real entry points: kill at every write of the sequence, and stop or veto at every pause point. Lock order, row sequences and file formats in the design sections are sketches. Code review judges them, not plan review.
   - **I1** No launch after a recorded stop or veto of its source or branch.
   - **I2** At most one launch per transition. A launch counts only on invocation-bound runner evidence; an ambiguous start holds.
   - **I3** No controller push unless this invocation's pinned process hook proved green for exactly (old ref, new OID), and no stop or veto was recorded before **the pinned hook's final check under the branch lock** (git sends after the hook exits, so a later stop cannot stop the transport; it only withholds the report and holds). No `pushed` report without a recorded successful transport for that attempt (an `outcome` row with rc 0, written after git exits; a green proof is not a transport) plus an exact remote read. *(Wording fixed after spike S2.)*
   - **I4** No reusable green (stamp, memo, certificate, publish proof) unless every failure of that run is positively attributed, no touched-file failure healed or was suppressed, and reuse sees the same attribution inputs, including the comparison range.
   - **I5** Where authoritative integration is enabled, no umbrella closes (report or archive) without a green integration run bound to its policy and target.
3. **Two groups.**
   - **Group A, released for implementation now.** Reviewed four times and not on a seam:
     - U1.1 holds and exit dispositions;
     - U1.6 Tier 2 plan review;
     - U1.7 #563 (U1.8 #538 rolled to the next release, owner 2026-12-18);
     - U2.4 exit hold;
     - U3.3 digest, U3.5 order and U3.6 cap roll;
     - U4.1 dwell;
     - U5 harness parity;
     - U7.1 adaptive train;
     - U8 plan quality;
     - U9 shadow measures.
   - **Group B, spike first.** These parts sit on the seams I1–I5: U1.2/U1.4 handoff and repair, U2.1–U2.3 controller publication, U3.7 closing integration, U6 receipts, U7.2 touched tests (U7.3 quarantine rolled to the next release, owner 2026-12-18). The armed-only mechanisms that consume the handoff seam and its launch ids ride with them: U3.1/U3.2 lease and cold start, U3.4 next package, U4.2 budget.
     - Each seam gets a small throwaway spike with its invariant test.
     - The Group B sections are then rewritten from the spike's findings.
     - One short plan round follows, on Group B's changed text only.
4. **Triage.** A plan finding enters the plan only if it meets the owner's BLOCKER definition **and** is reachable with flags off or breaks an invariant. Everything else goes to code review as an implementation contract, or to the residuals list. Every rejection is written down.
5. **Plan quality active here, opt-in downstream.** From this release on, the maintainer route (MAINTAINING.md, "Weg einer Änderung") runs `fix_check`, `ac_base` and the plan-facts checks as **blocking** on dev-process's own plans and fix rounds. Rendered projects get them in shadow and arm them per project (`checks.*`).

## Design

Each behaviour-changing mechanism has a flag in project config (`autopilot.*`, `checks.*`, `train.*`), off by default. Each flag has module prerequisites (Activation order). The always-on deltas are listed one by one in Activation order with their expected upgrade outcome; with every flag off, all other decisions are the base's (AC-19).

**Shared contracts** (rewritten from spike S1; no transition log). Group B anchors are on the Group A merge (`2d7ef733`), not on the plan's `Base:`; function names lead. Names not on that merge are new (`_launch_gate`, `receipts.reusable`, `execute_publish.py`).

- **Lock order: the queue lock, then the branch lock** (`_review_slot_lock`). This is the order today: the drain holds the queue lock around `start`, and `start` takes the branch lock (`codex_refused`, `_fallback_launch`). `FileLock` is not reentrant, so the inverse order deadlocks. `veto()` takes the branch lock inside its owner-record lock (`_owner_record_lock`), around its commit (U1.3); no dispatch path takes the owner-record lock while holding the queue or branch lock (contract for code review).
- **Existing structures carry the dispatch state:** a queue entry is "queued"; the removal of the source record is "retired" (the commit point); the entry's `attempt` mark is "launch attempted"; the `launch_id` written into the new record is the launch evidence; removing an entry under the queue lock is "cancelled". A second launch log would need its own crash order against queue and record, so the launch seam has none (U1.4's train offers keep their own small store).
- **`launch_id`.** Allocated when a successor entry is written (U1.2) and passed to `start`, which writes it into the record as its `invocation`. Armed, every record gets an `invocation` (today only supervised runs have one; no flag-off decision reads it); budget (U4.2) and publication (U2) use the same id.
- **Hold** `hold_id` = digest of (scope, reason, input stamp). The scope is a record, an invocation, a queue entry (`launch_id`), or `repo:<source>`. Holds are stored in `<queue_dir>/holds.jsonl`. For each hold, delivery, acknowledgement and answer are separate rows.
- **Board.** The Tower board view (`tower.py`) lists every open hold. It is the durable fallback; showing a hold there counts neither as acknowledged nor as answered.

### U1 · Chain: no silent end, bounded repair (flag `autopilot.repair`; holds always on)

1. **Every exit of the top-level tick has a disposition.** `autopilot()` (`dispatch.py:7285–7309`) runs all `TICK_STEPS`. Each step, and each exit inside `_chain`, either advances, is explicitly idle or completed, or calls `deliver_hold(scope, reason, detail)`. The exits are:
   - **Snapshot failures** before row selection: an unreadable report stream (`report.py:388–391`), record or queue scan. Scope `repo:<source>`.
   - **Existing `launch_refusal` records**, which the record loop skips today (6139–6150): one hold each.
   - **Row judges:** the `default` row adds `reason=unmatched`.
   - **Chain-tail refusals** (7859–7871, 7966–7975, 8010–8078).
   - **Owner effects:** an owner-answer enqueue failure or a dropped owner resume (`owner_questions.py:1733–1744`, `dispatch.py:6579–6605`).
   - **Failed handoff steps:** review and execute handoffs.
   - **Launch refusals** in drain.
   - **Queue recovery** (rewritten from S1). An entry with an `attempt` mark is recovered only on evidence. If the record on its branch carries the entry's `launch_id`, the launch happened: the entry is removed and liveness decides from there. Otherwise the outcome is unknown: one `attempting` hold, never relaunched; `queue drop` or `dispatch stop` clears it. There is no "return to `pending` once": the mark is written before `start`'s own refusals and before the spawn, so missing evidence cannot prove that nothing spawned (I2).

   A repeated tick adds nothing. A hold closes when its input stamp changes or a later hold supersedes it. A dry run writes nothing.
2. **One locked handoff step** (rewritten from spike S1; armed by `autopilot.repair`). Today the chain stops the source (`_chain_stop` → `stop`) and queues the successor (`queue_add`) in two separate locked steps with pauses between them; S1 reproduced I1 and I2 breaks at each pause.
   - **Handoff, one critical section** under the queue lock, then the branch lock:
     1. re-read the source record and require the judged identity (`started`, `phase`, plus `invocation` when present); otherwise queue nothing;
     2. append the successor entry with a fresh `launch_id` and `source {started, phase, invocation?, worktree}`;
     3. retire the source with `_stop`. **The record removal is the commit point**;
     4. if the stop is refused, remove the entry again.
   - **Every successor goes through this step:** chain advances, repair rows (U1.4), and the owner effects in `owner_questions.py` (`_requeue`, proceed, answer), which today stop first and queue afterwards. The owner-answer path keeps its pin and recheck. A successor entry is never written outside the step, except that an entry whose source is already retired may be replaced under the queue lock (the `owner-veto` exit, U1.3).
   - **Recovery.** Entry present and source record still present (a kill before the commit): the drain does not launch it; the next tick redoes the handoff, deduplicated on the same entry. Record gone: the entry is launchable. There is no third state.
   - **Launch,** in the drain under the queue lock, for an entry with a `launch_id`: run the launch gate (U1.3); save the `attempt` mark on the entry; call `start(launch_id=…)`. Then:
     - rc 0 → remove the entry;
     - a refusal or exception before any runner was invoked → clear the mark; today's retry applies;
     - a failure after a runner was invoked (an in-process spawn mark set by each of the four runners: process, tmux, Codex, remote) → hold `attempting`.
     - Tagged intents (`start --enqueue`) recover by `launch_id` the same way.
   - **`dispatch stop <branch>`** takes the queue lock, removes every queued entry of the branch (successors and tagged intents), then runs today's `stop`; exit 0 when it cancelled something. The drain launches only under the same lock, so a successor either launched before the stop (and the stop stops it) or never launches. Contract: a stop that waits on a drain running `start` gets a timeout with a busy message, not an unbounded wait.
   - **Flag off with a pending mark.** A flag-off drain never launches an entry that carries `attempt`: it holds `attempting`, as Group A's tagged intents do. `_valid_entry` keeps the fields. Such an entry exists only after the flag was armed, so a never-armed project decides as the base. Migration note: unset the flag and clear held entries (`queue drop`) before downgrading to an older release, whose `_valid_entry` drops the fields and would relaunch.
3. **Priority before any repair.** These states match first and are never repaired, and the same predicates are rechecked at launch:
   - a stop (the record or the entry is gone);
   - a steward/operator hold;
   - an unresolved or unreadable owner question or veto;
   - `blocked --class decision`;
   - an infra refusal.

   **Launch gate** (from S1; new, armed only). The drain's new `_launch_gate` is the single place for launch-time rechecks, under the queue lock: the source is retired, and the predicates above hold for the source worktree at the successor's phase. Three rules close the spike's residuals:
   - **Pre-spawn veto recheck** (armed). `veto()` takes the branch lock around its commit (a lock, not a decision change), and `_start` rechecks the veto under the branch lock immediately before the spawn (the shape of `_fallback_launch`). A veto that lands after the drain's gate and before the spawn therefore still stops the launch.
   - **No fail-open veto probe.** In the launch gate, a source without a worktree, or a missing worktree directory, holds instead of passing (the spike's gate skipped the first, and `veto_state` returns False for the second; `veto_state` itself is unchanged for its other callers).
   - **`owner-veto` hold exit.** Under the queue lock the held entry is replaced by one for the veto's target phase, so the hold does not wait on a record that no longer exists.
4. **Repair rows** (armed by `autopilot.repair`; review R7, R8, refute F3, F4).

   | Row | Verified trigger | Action |
   |---|---|---|
   | `review.plan.blocked` | the **standing** plan block from the `-plan` review lineage (U8.1's phase-aware lookup) | plan revision `{kind: plan-fix, review_line, reviewed}`; fresh session from round 2; at `PLAN_ROUND_CAP` a hold plus the existing plan-cap owner question |
   | `review.blocked` | the standing code block from `_standing_review` (6955) | execute `{kind: code-fix, review_line, reviewed}` on the repair path (2238–2248); fresh session from round 2; at `ROUND_CAP`, single-plan work → hold plus the owner round-cap question, an umbrella part → the U3.6 cap-roll hold (hold-only, owner 2026-12-18) |
   | `train.dropped` | a drop receipt matching an open offer (below) by offer id and passenger OID, not stopped | one operation under the queue lock: the `train-fix` entry, allowance +1, offer `consumed` |
   | conflict / rebuild | `judge_pushed` after its origin and task checks (7653–7674) | conflict: `{kind: rebase}`; rebuild: plan review, then by task state: all tasks complete → code review, otherwise execute |

   - **Standing block.** The reviewed OID must be an ancestor of the tip, and the commits since it may only be the attestation and bookkeeping (the existing lineage checks, 6955–6992). The block must be on origin, as the current handoff requires.
   - **Interactive plan review** attests a block as well as a pass (`attest.py:759–781`; prompt at 2249–2260). A block that is reported but not attested gets a hold, `unattested-block`.
   - **Train offer** (refute F3; rewritten after S1, which moved `offered`/`consumed` out of the launch seam into repair). Offers live in `<queue_dir>/offers.jsonl`, U1.4's own state. The chain offers a passing review through the handoff step (U1.2): step 2 appends `offered {offer_id, passenger OID, source}` instead of a successor entry, and step 3 retires the record. `dispatch stop <branch>` appends `stopped` for every open offer of the branch under the queue lock. An `offered` row whose source record still exists (a kill before the commit) is not open; the next tick redoes the handoff, deduplicated on the same offer. Consumption is idempotent: the `train-fix` entry's `launch_id` derives from the offer id, so a repeated consumption after a kill finds the entry (or the record carrying it) and adds nothing; `consumed` follows. **Invariants** (new tests, not spiked): a drop receipt for a stopped offer never queues a repair (I1); one offer yields at most one `train-fix` launch (I2). Where the train drops a passenger (`train.py:7005–7027`), it writes a drop receipt to `<common>/process-drops.jsonl` with offer id, passenger OID, cause and round, next to the existing prose report. Each cause has its own disposition:
     - **`red` attributed to the passenger:** repair.
     - **`env`, no-blame red, or a conflict that does not reproduce against the current integration target** (`git merge-tree`): the passenger rides the next train, as today.
     - **A receipt without a matching open offer, or for a stopped one:** a hold on the board.
   - **Repair bounds** (`<queue_dir>/repairs.jsonl`, across heads):
     - per work item, `autopilot.repair.max_attempts` (default 3) automatic train-fix and rebase repairs, independent of signatures and review rounds;
     - per signature, a second repair for the same normalised signature holds early.

     Review-round counting is unchanged.
5. **Ready to land.** After a review pass on a route without a train, or for an umbrella part, the chain delivers a `ready-to-land` hold naming the `finish` command. Landing stays a lead act.
6. **Tier 2 plan review dispatched** (armed with `autopilot.repair`). `_chain_plan_review_tier` (7917–7932) redirects Tier 2 as it does Tier 3. When armed, a warm `--phase build` for a Tier 2 plan that is not Tier-2-Light is refused. With the flag off, today's warm prompt stays.
7. **#563** (always on). `author_models` ignores review and plan-review rows (`attest_evidence.py:438–469`).
8. **#538** — **rolled to the next release, owner 2026-12-18: the reviewer-unavailable exception grew new gaps every code round; `skipped cross-model` stays the path.** ~~(always on, attest; review R16). `reviewer-unavailable` becomes a kind in the shared skip grammar (`check_review.py:466–475`). The writer (`form.py:998–1012`) and the attest reader (`attest_evidence.py:686–689`) are updated together. The skip binds to work, phase and reviewed artifact. At Tier 2 it is accepted only together with a later cross-model pass on the same artifact.~~

### U2 · Execute publication and worker exit (#556, #570; flag `autopilot.execute_publish`)

U2.1–U2.3 rewritten from spike S2. The controller publishes because the worker cannot certify or push from its sandbox (#556); a worker-push route leaves that defect in place.

1. **One publisher per invocation, chosen at launch.**
   - `publisher=controller` is chosen only when all of these hold:
     - the flag is armed (`execute_publish` joins `AUTOPILOT_FLAGS`; without it `_check_autopilot` raises, `autopilot_settings` swallows the error and every flag goes silently off);
     - the run is a local supervised execute, not quick or warm;
     - the clone's effective pre-push hook is the standalone guard, or there is none (hookless), checked at launch as the armed train checks it (`test_select.standalone_guard`). Any other hook chain (for example pre-commit pre-push hooks) keeps the legacy route, because the pinned hook replaces the clone's chain. Lead default, not an owner question: such projects do not get controller publication in this release.
   - In every other case the route keeps the legacy contract, where the worker pushes and reports.
   - Under the controller, the worker commits, writes a completion result (invocation, exit commit, digest) to a launch-unique path stored in `rec.result`, and exits. A missing result is U2.4's `exit-without-result` hold. The launch prompt and `execute.md.jinja` get a launch-mode branch that tells the worker not to push; a worker that pushes anyway makes the controller hold `already-current`.
2. **Controller publication** (`execute_publish.py`, a `TICK_STEPS` step before the chain).
   - **Preconditions.** The terminal receipt is ended, successful and bound to the invocation. Digest, exit head and cleanliness match the completion result. The head is ahead of base. The remote tip is read exactly and differs from the OID; an already-current ref holds. The remote read tells *absent* (`ls-remote` exit 0, no line) from *unread* (non-zero); `publish_guard.remote_tip` returns None for both today; a new exact read is added beside it and existing callers are unchanged.
   - **Transport.** After the worker's process group has ended, under the branch lock, the controller runs `publish_guard.revoked` and the steward-hold check, picks a fresh `nonce`, and appends `intent {invocation, nonce, ref, oid}` to `<queue_dir>/publish.jsonl`. It releases the lock and pushes the exact OID with `-c core.hooksPath=<tmp>`, whose `pre-push` runs the controller home's frame, never the branch's own `pre_push.py`. The frame's children get no `GIT_CONFIG_*` (`_armed_child_env`). After git exits, the controller appends `outcome {invocation, nonce, rc}`. **The outcome row is the only record of a successful transport.**
   - **The pinned hook proves green.** After its test run the frame takes the branch lock and runs its final check: same invocation, newest intent, no `revoked`, no steward hold. It then writes `<queue_dir>/publish-proof/<invocation>-<nonce>.json` with verdict `green` (frame exit 0, no skip, exactly one ref line equal to (ref, old, new) of the intent) or `red | unknown | revoked`; anything but `green` exits non-zero. There is no `suppressed_red` in this release (U7.3 rolled).
   - **Veto.** Publication does not rely on a lock shared with the owner-record writer (the earlier claim that the writer takes the slot lock was wrong; it runs under `_owner_record_lock`). A veto commits the plan on the branch (`_commit_plan`), so HEAD moves, the frame's "pushed commit is HEAD" check goes red before the final check, and `revoked` sees "moved off oid" before the report. No shared lock is needed here. (U1.3's `veto()` branch lock serves the launch gate.)
   - **Cancellation boundary (I3).** A stop or veto before the hook's final check refuses the push. A stop after it cannot stop git's send; the push lands, no report is written, and one hold names it.
   - **Report.** Needs outcome rc 0 **and** a green proof for (invocation, nonce, ref, old, new) **and** an exact remote read equal to the OID, rechecked under the branch lock, whether live or by recovery. The controller then appends `pushed` with the invocation and the execute attribution (model, issue, phase, checkout). Only `pushed` consumers match on invocation.
   - **Red frame.** Holds at once (`frame-red`) and is never re-run. A busy lane (exit 75) is retried without counting.
3. **Recovery** at the next tick reads `publish.jsonl` (not only the records, so an open publication whose record was stopped or retired stays on the board), the proof and the remote tip:
   - **Outcome rc 0, green proof, remote = OID, no report:** recover the report once, with the rechecks.
   - **Green proof, remote = OID, no outcome row:** hold `transport-unrecorded`. A kill during transport cannot be told apart from a foreign push after our hook went green.
   - **Remote = OID without a green proof, or after a failed transport:** hold.
   - **Ref absent or unchanged, no green proof:** retry once with a new nonce, then hold. Only a missing proof or a green proof without transport counts toward the one retry.
   - **Ref moved to another OID:** hold.
   - **Remote unread:** hold at once; the hold closes when a later read succeeds.
   - **Implementation contracts (not spiked, for code review):** the steward-hold check (the spike's `steward_held` reads `blocked --by steward` since the start, never clears and is untested); Codex workspace-write access to the completion path (fallback: a git-ignored path in the worktree); the launch wiring with the flag on; the chain after a `pushed` report; the chain lock held while a full frame runs inside the tick (bound it by a per-tick budget, or the tick holds the publication and moves on).
4. **Exit without result** (always on, hold only). This covers a supervised execute that exits 0 without a required completion result, or with a dirty tree. It gets one hold with the invocation, the heads and the dirty paths. Nothing is pushed.

### U3 · Tower, questions, next package, effort layer

1. **Active controller** (flag `autopilot.lease`; review R11). Amended 2026-12-18 (owner, cut rule): rolled to the next release — no lease, no `lease`/`ack` subcommands; `lease` is not a known flag.
   - The lease `<common>/process-tower/controller.json` holds harness, session, generation and expiry. It is changed by compare-and-replace on the generation under `controller.lock`.
   - Delivery carries the generation. The recipient's `tower.py ack <hold_id> <generation>` accepts only the current generation. A stale delivery is re-offered with the same id to the current holder, and the recipient deduplicates by id.
   - When armed, the channel resolves from the live lease, otherwise from the policy channel, otherwise the board. When disarmed, the lookup is unchanged (4049–4059).
2. **Cold start** (#567, flag `autopilot.cold_start`). Amended 2026-12-18 (owner, cut rule): rolled to the next release with U3.1 (and R4-10) — no turn claim or spawn; `cold_start` is not a known flag.
   - **Eligible:** a non-owner question that is unanswered with no live lease, whether or not it was acknowledged. An acknowledged but unanswered question past the `blocked` dwell limit is shown on the board as "acknowledged, unanswered" and becomes eligible.
   - **Turn claim** (simplified after S1; same pattern as the queue's `attempt` mark, independent of the handoff seam, as is U3.1). Before it spawns, the controller appends a `turn {question_id, generation, launch_id}` row under `controller.lock`; after the spawn the turn's session id is its evidence. A second tick sees the claim and does not spawn. A claim without evidence holds the question on the board; it is never retried blind. Each question gets one turn.
   - **Owner questions.** Owner-only questions never enter this lifecycle and keep the existing late-veto route (`owner_questions.py:797–837`).
3. **Owner questions collected** (always on, rendering only). `owner_questions.py digest` renders the open owner questions of one umbrella, or of one tick, as one message.
4. **Next package** (flag `autopilot.next_package`; review R12). Amended 2026-12-18 (owner, cut rule): display only — armed, the tick prints "next package would be: #N (reason)" in the order below and claims, queues and starts nothing.
   - **Candidates:** open issues with the readiness label (`autopilot.ready_label`, default `ready-for-agent`; setting it is the owner's approval act) that have no queue entry, record, open branch, merged work or open blocker.
   - **Capacity:** `autopilot.max_parallel` (new key, default 2).
   - **Claim:** through `_enqueue_start` (5810).
   - **At launch** the drain's launch gate (U1.3) rechecks the label, dependencies, active capacity and competing claims under the queue lock alone (simplified after S1: the claim is already a tagged intent with `attempting`, and "both locks" would invert the lock order). A revoked, unreadable or over-capacity candidate is held and its entry dropped.
   - **Order:** inside an umbrella, parts go in `after=` order. Ties go to declaration order, then issue number.
5. **Umbrella order** (always on, only where declared). `umbrella-part` gains `after=<part>[,…]`, validated acyclic.
   - A part with unlanded predecessors is `waiting`, which has no dwell clock.
   - `check_range` (`umbrella.py:471ff`) refuses landing before the predecessors.
   - A dropped predecessor gives its dependents one owner-question hold.
6. **Cap roll in an umbrella** (armed with `autopilot.repair`). At a part's `rounds=` cap, the controller writes `umbrella-drop: <part> — round cap, rolls to next release` through the existing policy route, and no owner `DECISION` is written. Single-plan work keeps the owner round-cap question (`attest.py:523–542`). Amended — owner 2026-12-18: at the cap the controller raises a cap-roll hold carrying the exact drop line and lead-route command; it does not land the policy edit itself.
7. **Umbrella integration is authoritative** (rewritten from spike S4 in a narrower form; flag `umbrella.authoritative_integration` in the policy's `umbrella` block, needs a configured `merge_suite`; off = base).
   - **The close is gated, not the parts.** Part landings are unchanged, including the quiet range, `--tests CMD` and `--tests-passed`. No closing part is identified.
   - **The closing landing** is the exact archive move of the policy, or the lead drop of its last open part (`umbrella._lead_change` names the umbrella it closes). It is never quiet. It lands only through `finish --apply --tests`, which runs the configured `merge_suite` on the rebased lead tip (the target's code plus bookkeeping) and pushes with the existing lease on the exact target. Refused with the exact command and nothing applied: bare `--apply`, `--tests-passed`, another command, or no configured suite.
   - **No reuse (plan review B1, finding 7).** The closing landing never reuses a certificate: a suite may read `.process-work/`, which the evidence tree omits. The configured suite runs on the closing commit itself, so the verdict binds policy and target literally (I5).
   - **Report.** Until a closing landing with a green run is on the target, the tower shows `umbrella-integration-due` (medium) with the command, instead of `umbrella-closed`.
   - **Integrity.** A red, a kill or a moved target leaves origin unchanged; the lease is the commit point. Every run is fresh.
   - **Every route** (gaps S4 found):
     - the pre-push hook refuses a closing push that bypasses `finish` (it judges the lead range today but does not consult the close);
     - the flag read fails closed for this gate: an unreadable policy refuses the closing landing (`dispatch.umbrella_flag` returns off today);
     - the train refuses a quiet passenger that would close an umbrella.
   - **Touched tests.** The run is `finish`'s certifying run, so U7.2 applies there; I5 inherits I4.
   - **Rolled to the next release:** the hook recording its merge-route green as a certificate. Until then a close after a hook-only green pays one more suite run.

### U4 · Watchdog (flags `autopilot.dwell`, `autopilot.budget`)

1. **Dwell limit.**
   - **Defaults:** `started` 4 h; `planned`, `pushed` and `review-pass` 2 h; `blocked` 2 h without a queued next step.
   - **Clock start:** the clock starts at the *first* report of the current head.
   - **Exempt:** no clock runs on owner waits or on umbrella `waiting`.
   - **Veto deadline:** the veto deadline keeps its own classification (`veto_hours`, `owner_questions.py:443–445`; proceeded records 658–663, 817–837).
2. **Budget per issue and per umbrella** (review R10, refute F8). Amended 2026-12-18 (owner, cut rule): display only — armed, the tick prints spend against limit per issue and umbrella as an estimate (`per_start` × recorded phase starts); no ledger, admission, reservation or settlement.
   - **Ledger and scope.** One controller clone (Git common dir), one ledger `<common>/process-budget.json`, one ledger lock for reservation and settlement. Limits come from project config; there is no template default.
   - **Admission.** Under the ledger lock, admission requires `spent + open reservations + per_start ≤ limit` for the issue and its umbrella. The reservation is keyed by the queue entry's `launch_id`, allocated at enqueue (U1.2), before admission.
   - **Measurement per invocation.** Usage is filtered to the invocation's session (`_usage_events`, 2631ff), not the issue aggregate.
   - **Settlement** is idempotent per `launch_id`. It happens on positive termination evidence for the route:
     - supervised: the terminal receipt;
     - tmux: the existing pane-dead observation (4464–4493, 5044–5071);
     - a route without liveness: its end report.

     Unknown usage is charged once at `per_start`.
   - **Never launched.** The entry is gone and no record carries the `launch_id`: the reservation is released.
   - **Launched, liveness unknown.** The entry is held `attempting` (U1.1): the reservation stays. (Simplified after S1; the overrun bound is unchanged.)
   - **One unsettled phase per budget scope.** The stated bound is therefore "overrun ≤ one phase". With no budget set, nothing is serialised.
   - **Cold-start turns** count in `ticks.jsonl`, not against an issue budget, and are capped at one per question.
3. **Zero idle model calls** (always on, observation). Each tick appends rows run, model calls started and holds to `<queue_dir>/ticks.jsonl`.

### U5 · Harness parity (flag `autopilot.harness_parity`, except U5.3)

1. **#565 as navigation.** `prepare_review` gains `since`, taken from the standing block's reviewed OID (the U8.1 lookup) and recorded in `rec["delta"]`.
   - The review bundle and the review obligations stay **full**. The delta only marks what changed, so changed-only judging stays a shadow measure (U9.5).
   - When lineage is missing or gate code changed, there is no `since`.
   - `prompt_for` passes the same choice to every harness.
2. **#476.** A `codex` command word in a local review cell is supervised like the Codex harness (3915, 4130, 4410).
3. **#477** (policy default, migration-noted). Review and plan-review effort default to `high` in the three policy files.
4. **#491.** Own-settings agy runs stop after the grace period (5261).

### U6 · Check once, read the receipt

U6.1 and U7.2 rewritten from spike S3. Flags live in `docs/process/testing.local.json` (`checks.receipt_binding`, `checks.reuse_gates`, `train.touched_never_heal`), not in `plan_quality.*`. They are emitted into the push `proved` hash only when set, so with flags off the hash is unchanged; arming binding changes it, so every old push stamp misses once, as intended.

1. **One predicate binds every reusable receipt** (flag `checks.receipt_binding`; review R14).
   - **Where I4 breaks today** (S3): a narrowed unit heal (`train._heal_units`, `flakes.certifying_run`) writes a certificate with `retried` that no reader checks; a `--retry` green and a whole re-run (`run_judged(retry_full)`) write a plain certificate and train memo; a quiet-load re-run certifies with stage names; a branch-push heal writes the push stamps; the push stamp's tree hit accepts any comparison base.
   - **Attribution with the green.** Every reusable receipt (certificate, train memo, full-run record, push stamp) carries `attribution` in the same atomic write as its green: `heal_policy`, the digest of the touched set of its comparison range (`base...tree`), and the healed ids. Line receipts (train memo, push stamps) append `hp=<heal_policy>` to their key. Every writer goes through one attribution constructor and one range constructor; a writer not wired (scoped, nightly, frontend lane) writes no attribution and therefore never hits when armed.
   - **One reader predicate.** Armed, every reader goes through `receipts.reusable(record, reader)`: no or an old `heal_policy` is a miss; a receipt whose run healed hits only a reader whose touched-set digest is equal; a first-run-clean receipt had nothing to attribute, so its range is not compared. Readers read the flag themselves (`certificate.find` included); the `reader` argument only supplies the range, so a caller that passes none is bound, not fail-open.
   - **The writer decides once per tree and invocation.** A tree that a suite run of this invocation saw red gets a reusable receipt **only** through the narrowed heal of named ids, none of them touched. `--retry`, the whole re-run and the load re-run may still decide the merge as today, but write no memo, certificate or full-run record.
   - **Push stamps.** A tree hit needs the exact key, comparison base included (today the tree regex accepts any `base=`). `test_select.run` returns a small outcome (`rc`, `healed`) — the only slice of U7.3's outcome object that stays — so a branch-push heal writes no sha, tree or reach stamp under binding.
   - **Gate stamps** (decided fail-closed): under the flag, a gate run that went red→green in the same invocation writes no reusable gate stamp. Today a train gate flake re-runs and the second run writes a clean stamp.
   - **`env`** ~~stays as specified, and like `hp=` enters a key only when binding is armed: from the shared evidence constructor (interpreter path and version, runner version, lockfile hashes, on a scoped lane the lane's executable identity); unknown or old `env` is a miss.~~ Amended 2026-12-18: rolled to the next release (B4 code cap). It binds the environment, not attribution, so I4 does not depend on it; `hp=` and the range binding stay.
   - **Contracts for code review:** the range is built by one owner across stations (train `base...tree`, hook since the fork, `finish` merge base); a mismatch is a miss (one extra suite run), never a false green. A tainted green must still meet the train's fresh-full obligation (`fresh_full`).
2. **One duplicate removed: branch-push gates against review preflight** (review R4, refute F5; flag `checks.reuse_gates`).
   - Today a branch push runs the gates (`pre_push.py:625–634`), and the same-head review-bundle preflight runs them again (`make_review_bundle.py:164–177`).
   - Armed, both callers and `finish` (503–520) look up the gate runner's receipt by the effective gate contract: the gate stamp's existing key (head, branch, targets, refs including the comparison base, configs, scripts) plus route, versioned, with an explicit `result: green`. The lookup calls `receipts.reusable`. The station is recorded as provenance only.
   - A station whose inputs or obligations differ changes the key and misses.
   - The armed exact-SHA push path no longer returns early (614–631); it goes through the gate runner lookup, and test reuse stays.
   - The existing fresh-verdict exclusions are kept.
3. **Nightly** unchanged.

### U7 · Train and test outcomes

1. **Adaptive size** (flag `train.adaptive`, needs the train module; review R15).
   - **Rule.** Additive increase, multiplicative decrease over the batched boarding selection. The armed single-passenger route (`train.py:5294–5360`) is unchanged.
   - **Config.** `train.max_aboard` is an integer from 1 to 20, default 4, validated in config. `k` starts at `max_aboard`.
   - **Adjustment.** After a first-run green round with k passengers aboard, `k = min(k + 1, max_aboard)`. After a red round attributed to the batch (not environment, lane, load, disk or base), `k = max(1, ⌊k / 2⌋)`. k is stored in `phases.jsonl` with round id, passengers, first-run verdict and red cause class.
   - **Overflow.** Passengers that did not fit board first on the next train (by first offer time).
   - **Departure.** The departure threshold uses min(`min_candidates`, k), and `plan` prints k.
2. **Touched tests never heal** (flag `train.touched_never_heal`; the earlier "always on" contradicted the Activation order, and the flag wins). A merge-decision rule, independent of I4.
   - **The decision comes first,** on the first red and before the whole retry ladder (`flakes.retry_plan`), in the train and in `flakes.plan_narrow`, which serves `finish` and `test_select`. Refusing only the narrowed heal would fall through to `--retry` and the whole re-run, which heal blind.
   - **A known touched id stays red:** a failed id whose file (resolved from its session rootdir) is in `base...tree` ends the ladder; no retry, the search runs.
   - **Unknown ids** (no per-id report) follow the base merge decision; with binding armed they write no receipt. Making them red blamed an innocent passenger for an untouched flake on main in S3, and would remove all flake tolerance for projects without per-id reports.
   - **Contract:** the narrowed unit re-run still runs on a touched red, for localization only (so #378's rule keeps its input); its green is never accepted.
   - The whole-suite path needs no ledger entries for I4: it no longer certifies.
3. **Quarantine — rolled to the next release** (owner 2026-12-18, roadmap deviation). No quarantine file, no `suppressed_red` verdict and no remote exit-code mapping in this release. Only the `healed` signal of `test_select.run` stays (U6.1). Without quarantine, I4's "or was suppressed" clause is vacuous.

### U8 · Plan quality at the source

1. **Fix discipline.**
   - **Repair rule** (always on). `rules/phase-repair.md` keeps every existing duty, including the `sites: none` exception, and adds three questions: a reproducing red test first, a search for the same class with command and hits, and whether ACs and tasks still stand. The file may not grow in words.
   - **Phase-aware review lookup** (ships here, independent of U5; review R9, refute F7). `_standing_review` (6955) gains `phase`, so a plan fix resolves the `-plan` block.
   - **`fix_check.py`** (new; shadow always, armed by `checks.fix_check`). It runs against the standing block's reviewed artifact, after a fix and in `make_review_bundle --since`.
     - **(a) Dropped ids** (holds when armed). A stable AC or task id present at the blocked artifact is missing at the fix head. The comparison is per artifact (plan, tasks), via the existing parsers (`attest_evidence.criteria_rows`, the `check_plan_structure` task parser). A moved id is fine. A struck id, a `REPLAN … rebuild` line, or the repair rule's `sites: none` exception counts as declared.
     - **(b) Named tests** (holds when armed). Each named test in the fix report exists and runs green at head, through the existing gate path.
     - **(c) Signals only:** fix spread outside the findings' files and ROOT-CAUSE sites, changed transition text, possible truncation.
2. **Acceptance tests fail on the base** (`ac_base.py`, new; shadow always, armed by `checks.ac_base`; review R13).
   - **Parsing.** Proofs resolve through the existing criteria and test-reference parsers in all three formats (`attest_evidence.py:1485–1536, 1712–1765`).
   - **Plan admission** validates the declaration only: the reference shape, a path under the test roots, and a reason on `[no-base: …]`.
   - **Code-review admission** measures in two detached worktrees:
     - **Commits.** The base is the merge base of the candidate commit and the integration target at admission.
     - **Overlay.** Regular files only (no symlinks) under the configured test roots that are new or changed in the candidate commit. This includes changed support files (conftest, fixtures). A product file is refused.
     - **Runner.** The existing runner adapters and case identity (`red_evidence.py:114–150, 171–234`, JUnit file, classname, name).
     - **Pass.** A body `<failure>` at base plus a pass at candidate. Any exception in the body counts as failure.
     - **Unknown.** Collection errors, setup `<error>`s, an import of an overlay file that fails, a missing case, a skip, or an ambiguous identity.
     - **Key.** Both commit ids, the digest of the copied bytes and the runner inputs.
   - **`[no-base]`** criteria are listed without a receipt and judged in review.
3. **Facts and decisions before the plan** (shadow always, armed by `checks.plan_facts`).
   - **Rule question.** `rules/phase-plan.md`: "Which decisions does this plan depend on — each written as `DECISION` or `DECISION NEEDED`?"
   - **(a) Anchors.** An anchor is `` `<repo-relative path>:<line>[–<line>]` `` inside the "Current state" section. The base is the commit id in backticks on the plan's `Base:` line. With no base, the check is skipped and the result is a signal. The checker is ported from `tools/map_anchors.py:29–111`.
   - **(b) Assumptions.** Each `[assumption]` names a spike task or a DECISION.
   - **(c) Open decisions.** `planned` needs no open `DECISION NEEDED`. The shared owner-question classification (`owner_questions.py:81–83, 249, 1069`) applies, so an owner question stays on the owner route and an unresolved non-owner decision also stops `planned`.
4. **Consumer search by tool** (`consumers.py`, new; always on as evidence).
   - **Input.** A fenced `consumers` block under `## Consumers`, one declaration per line: `rename <old> -> <new>` or `remove <path-or-symbol>`.
   - **Matches** for each declaration: definitions, imports including `import … as`, re-exports, string paths and calls, in Python and JS/TS.
   - **"No block"** is distinct from "zero hits".
   - **Bundle evidence.** The bundle also lists Git-detected deletions and renames (`git diff -M --name-status`) that are not declared.
   - **Nothing blocks** on counts.

### U9 · Shadow measures (none can block)

Raw rows are core files: holds, transitions, repairs, drops, ticks, publish. `process_kpis.py` computes the measures only where telemetry is rendered:
1. blocker-with-red-test;
2. cap-2-would-stop;
3. size vs rounds (#331);
4. lead time approval→main with wait share;
5. changed-only would drop (`_blocks_since_round1`, #380);
6. rejected-points repeat;
7. two axes;
8. vertical slices;
9. #553 I2.


### Group A amendments from review round 4

- **U8.1 `fix_check`** (review R4-8).
  - A removal exception covers only the ids it names. `sites: none` keeps its existing no-code-defect meaning and does not excuse missing ids.
  - Fix validation runs at the normal repair-to-review boundary, not only with `--since`.
  - A fix report that names no tests is a finding when the blocking review named a test.
- **U8.2 `ac_base`** (review R4-8, refute R4-7).
  - The base failure must be an assertion failure in the case's body, or match a declared `expect=<ExceptionType>` on the AC line. Any other body exception is **unknown**.
  - Armed, an unknown result holds admission unless the criterion carries a reviewed `[no-base: …]`.
- **U8.3 anchors** (review R4-15).
  - The base is the admission comparison commit. A plan `Base:` line that differs from it is a finding, not a signal.
  - Both endpoints of a range are checked against the committed blob. The verdict is `checked`, `unchecked` (with the reason) or `failed`.
- **U8.4 consumers** (review R4-15). For changed Python and JS/TS files, removed exported symbols are listed as advisory inputs to the search.
- **U4.1 dwell** (review R4-10).
  - Clocks also run for a record with no report, a `pending` or `attempting` queue entry, and an `offered` transition.
  - An owner wait gets no action but one durable visible hold.
  - When the fallback channel fails, the hold stays on the board and delivery is retried at the next tick.
- **U5.3 effort** (review R4-14). The template policy files keep `medium`. dev-process's own policy uses `high`, and the migration notes recommend it.
- **T9 preflight** (review R4-14). The `agents_md`, CI-adapter, brownfield and portable variants named in `MAINTAINING.md:184–199` are added.
- **Citations** (review R4-16).
  - The launch-refusal skip is `dispatch.py:8068–8070`.
  - Dropped owner resumes are at 6139–6155, and offers at 6579–6607.
  - The lineage predicate ("attestation and bookkeeping after the reviewed OID") is named separately from `_standing_review`'s verdict selection.

Group B findings of review round 4 (R4-1 to R4-7, R4-9, R4-11 to R4-13) and refute round 4 (F1 to F6) are inputs to the spikes. They are answered when the Group B sections are rewritten.

## Acceptance and independent enforcement

Each AC names its executable cases. Each case is marked **[R]** (regression: fails on the base, passes after) or **[P]** (preserved: passes on both). ACs run through the real entry points: the `autopilot` tick, `drain`, `dispatch stop`, a real `git push` through the hook, `finish`, and train boarding.

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | Every exit of the top-level tick advances, is explicitly idle or completed, or holds once. The cases are: every `report.STATES` value; a corrupt report stream (repo-scope hold); an existing `launch_refusal` record; a damaged queue; `attempting` with and without a record carrying its `launch_id`; an owner-resume drop; a failed handoff step; ready-to-land on a minimal render. A repeated tick adds nothing, and a dry run writes nothing. | `tests/test_dispatch_chain_table.py::test_every_tick_exit_has_a_disposition` [R], `::test_snapshot_failure_holds_at_repo_scope` [R] |
| AC-2 | No repair for any of these: a decision, a veto, a stop, a steward hold, an infra refusal, or an unattested block. *(Rewritten after S1.)* Through `chain`/`drain`/`dispatch stop`: a stop at each pause of the handoff (before it, inside it, between it and the drain) prevents the launch, and an owner stop-and-restart before the handoff leaves the replacement alone (I1); a veto after the handoff, an unreadable veto, and a veto landing between the launch gate and the spawn hold `owner-veto` (I1); a kill after the spawn, a kill after the record write, and an exception after the spawn give at most one launch or one `attempting` hold, and a kill at each armed write (entry saved, source retired, `attempt` saved, record written) has its exact outcome (I2); a failure before any runner retries once; two ticks give one launch [P]; owner effects (`_requeue`, proceed, answer) go through the same step; flag off with an `attempt` mark holds. | `tests/test_dispatch_handoff_invariants.py`: priority — stop `test_i1_stop_*`, veto `test_i1_veto_*`, `test_i1_unreadable_veto_holds`, `test_an_unbound_row_meets_the_owner_veto`, steward hold `test_the_launch_gate_holds_on_a_steward_hold_after_the_handoff`, infra and a second decision `test_owner_proceed_still_holds_on_a_newer_block`, `test_owner_proceed_same_second_second_block_holds` (S1's cases [R], plus new: owner-effect handoffs, pre-spawn veto, flag-off mark); the U1.4 repair rows' own priority cases ride with B2b |
| AC-3 | ~~Built from real attestation commits: a standing plan or code block (attestation and bookkeeping after the reviewed OID) queues its typed repair; an unpublished block does not. An interactive plan-review block is attested.~~ (Amended — DECISION 2026-12-19 B2b scope, proof ~~`…::test_standing_block_queues_typed_repair` [R]~~ struck: the `review.plan.blocked` and `review.blocked` repair rows hold; a standing block stays the chain's existing board hold, AC-1.) At the plan cap and the code cap: single-plan work gets a hold plus an owner question, and an umbrella part rolls (amended — owner 2026-12-18: at the cap the controller raises a cap-roll hold carrying the exact drop line and lead-route command; it does not land the policy edit itself; the test asserts the hold and its command). ~~A rebuild routes by task state …~~ (amended — DECISION 2026-12-19 B2b code r2: the rebuild route is cut.) Armed, through the real tick, drain and `start` on a real `REPLAN … rebuild` fixture: pushed with open tasks, a visible `rebuild-held` hold, nothing launches, the session stays; after the final plan-review lens (the same review state on both revisions) with every task done (Spec Kit `specs/<feature>/plan.md` read too), a visible `rebuild-held` hold, nothing launches, the plan review stays; with a task open, execute on both revisions; flag off the base as before. | `tests/test_dispatch_repair_rows.py::test_a_rebuild_with_open_tasks_holds_armed` [R], `tests/test_dispatch_repair_rows.py::test_after_the_rebuild_review_all_done_holds_armed` [R], `tests/test_dispatch_repair_rows.py::test_after_the_rebuild_review_open_tasks_go_to_execute` [P], `tests/test_dispatch_repair_rows.py::test_a_spec_kit_rebuild_holds_armed` [R], `tests/test_dispatch_repair_rows.py::test_a_rebuild_whose_local_tip_differs_from_origin_holds_armed` [R], `tests/test_umbrella.py::test_cap_rolls_part_without_owner_decision` [R] |
| AC-4 | Path `review-pass → offered → record retired → drop → train-fix` [R]. The explicit-stop variant does not repair, also with the flag off at the stop; a kill at each offer write and a repeated consumption give at most one train-fix launch, or a hold (I1, I2). With budgets unset: `autopilot.repair_max_attempts` (default 3) bounds changing signatures, and the same signature (an unknown one included) holds early. `env` and no-blame ride the next train; ~~batch-only conflict rides the next train~~ a conflict drop holds (amended — DECISION 2026-12-19 B2b scope: no `{kind: rebase}` row). The retained-armed route, unmatched, moved-tip and early receipts, stopped, unconfirmed and consumed-without-evidence offers, an unreadable store and a re-offer at a closed tip hold visibly. (Proof re-pointed — ~~`tests/test_dispatch_train_drop.py::test_offered_passenger_drop_repairs`, `::test_repair_allowance_bounds_changing_signatures`~~.) | `tests/test_dispatch_repair_rows.py::test_ac4_offered_passenger_drop_repairs` [R], `tests/test_dispatch_repair_rows.py::test_ac4_the_explicit_stop_variant_does_not_repair` [R], `tests/test_dispatch_repair_rows.py::test_ac4_repair_allowance_bounds_changing_signatures` [no-base: the allowance counts consumed offer rows, a store the base never had — seeded], `tests/test_dispatch_repair_rows.py::test_ac4_the_same_signature_holds_early` [no-base: the signature is read from consumed offer rows — seeded], `tests/test_dispatch_repair_rows.py::test_a_real_train_drop_launches_the_train_fix` [R], `tests/test_dispatch_repair_rows.py::test_ac4_a_published_pass_dropped_red_repairs_once` [R] (end to end, nothing seeded); the I1/I2 crash and interleaving cases: the rest of that file |
| AC-5 | Armed: Tier 2 is redirected and a warm Tier 2 build is refused [R]. Tier-2-Light, Tier 3 and the flag-off case are unchanged [P]. | `tests/test_dispatch_chain_table.py::test_tier2_plan_review_dispatched`, `tests/test_dispatch.py::test_warm_tier2_refused_when_armed` |
| AC-6 | *(Rewritten after S2.)* Through a real `git push` and the real tick: one report per invocation with intent, outcome rc 0, green proof and an exact remote read, and a second tick adds nothing; a kill after each write (intent, proof, transport, outcome, report) gives a retry, a recovered report or a `transport-unrecorded` hold, never two reports; a stop or veto in the hook before its final check refuses the push, after it the push lands with no report and one hold; a stop or veto between transport and report withholds the report; a foreign push (before, after our intent, after our green proof) holds; an unread remote holds and recovers once; a hookless render and a branch that rewrites its own `pre_push.py` are judged by the controller home's frame; an exit without a completion result publishes nothing; a red frame holds and is never re-run; flag off decides as the base [P]. Every report satisfies I3. | `tests/test_execute_publish.py` (S2's cases [R]) |
| AC-7 | Exit 0 without a required result, or with a dirty tree, gives one hold [R]; routes that need no result are unchanged [P]. | `tests/test_dispatch_codex.py::test_exit_without_result_holds_once` |
| AC-8 | Dwell never fires on an owner wait or on `waiting`, and fires once on a stale `started`; a restart does not reset it [R]. | `tests/test_dispatch_watchdog.py::test_dwell_*` (new) |
| AC-9 | Budget, display only (amended 2026-12-18): armed past its limit, starts, queue and records equal flags-off and nothing is refused or reserved; the tick shows the estimate per issue (and umbrella) against its limit; disarmed it shows nothing [P]. | `tests/test_dispatch_watchdog.py::test_budget_*` [R] |
| AC-10 | Rolled to the next release with U3.1/U3.2 (amended 2026-12-18): `lease` and `cold_start` are rejected as unknown `autopilot` keys; the decision channel is unchanged (`tests/test_dispatch.py::test_the_policy_decision_channel_reaches_the_prompt`) [P]. | `tests/test_dispatch.py::test_the_autopilot_policy_block_is_validated` [R] |
| AC-11 | Next package, display only (amended 2026-12-18): armed, the queue bytes, records and starts equal flags-off; the tick shows the one eligible candidate (labelled, no open `blocked by` issue, no work yet) in umbrella `after=` and declaration order, then issue number; an unreadable queue, records, issues or dependencies show "unknown (reason)", never a candidate; tested through a fake `gh` on PATH. | `tests/test_dispatch_enqueue.py::test_next_package_*` [R] |
| AC-12 | Umbrella: a cyclic `after=` is refused, a landing before a predecessor is refused, and a dropped predecessor gives one hold. *(Closing integration rewritten after S4.)* Armed: the closing landing (archive or last-part drop) is refused bare, as a claim or with another command, and lands only through `finish --apply --tests`, which runs the suite fresh (no certificate stands in, B1 finding 7); the tower shows `umbrella-integration-due` until then; a red run, a kill after the suite or at the leased push, and a target moved with code leave origin unchanged; flag off equals the base [P]. A closing push that bypasses `finish`, an unreadable policy, and a train passenger that would close are refused. | `tests/test_umbrella.py::test_after_order_*` [R], `tests/test_umbrella_integration.py` (S4's cases [R], plus new: hook bypass, unreadable flag, train passenger) |
| AC-13 | Armed parity: the delta is recorded alike for Codex and Claude, and the bundle and obligations stay full [R]. A `codex` cell review is supervised, and the attest note is asserted [R]. | `tests/test_dispatch_codex.py::test_review_delta_navigation`, `tests/test_dispatch_harness.py::test_codex_cell_supervised` |
| AC-14 | Each reusable receipt misses on an old `heal_policy` [R] (env binding rolled to the next release). *(Binding added after S3.)* Armed binding: a touched red→green and an unattributed red→green leave no reusable green; a healed certificate is reused only under its own range; a push stamp is not reused under another comparison base; a kill after a heal or after a whole-re-run green leaves nothing reusable; a branch-push heal writes no push stamp; a gate red→green in one invocation writes no reusable gate stamp; a reader that passes no range is bound. Gate reuse: a branch push (a real `git push` through the hook) followed by a same-head review preflight runs the gates once [P] (the base already reuses sequential clean-head runs; overlapping concurrent callers may still both run — residual, not a false green). It reruns on a red, malformed, minimal or old stamp, a changed base, route or push destination, a changed gitignored local gate script, or a `.process-work/`-only edit that turns a gate red [P]. | `tests/test_certificate.py::test_heal_policy_in_key`, `tests/test_receipt_i4.py` (S3's cases [R], plus new: healed signal, gate taint, reader without range), `tests/test_local_gates.py::test_reuse_*`, `tests/test_pre_push_reuse.py::test_gate_lookup_on_exact_sha` |
| AC-15 | Adaptive: from a mixed-size history, k rises by one after a green round and halves after an attributed red; overflow boards first next time; invalid `max_aboard` is refused [R]. Touched tests (armed): a known touched id that fails and then passes stays red on the train and the certifying path (`finish`, `test_select`), before any retry; unknown ids follow the base decision and write no receipt under binding; ids resolve against their session rootdir [R]. ~~Quarantine with both flags armed, locally and scoped: suppression plus a separate real red is `red`; `suppressed_red` writes no stamp, certificate or publish proof; an exact-head push after expiry gates [R].~~ (U7.3 rolled to the next release, owner 2026-12-18.) | `tests/test_train.py::test_adaptive_*`, `tests/test_receipt_i4.py::test_a_touched_test_red_then_green_leaves_no_reusable_green`, `::test_the_certifying_path_never_heals_a_touched_id`, `::test_ids_resolve_against_their_session_rootdir` |
| AC-16 | `fix_check`, with harness parity off: it flags a dropped AC in a plan fix [R]. It accepts a moved id, a struck id, `sites: none` and an ordinary Markdown list edit [P]. Signals never block. | `tests/test_fix_check.py::test_a_dropped_criterion_in_a_plan_fix_is_a_finding`, `::test_the_review_start_holds_an_armed_plan_fix_that_drops_a_criterion`, `::test_moved_struck_listed_and_replanned_ids_are_accepted`, `::test_signals_never_block` [no-base: module absent at base] |
| AC-17 | `ac_base`: a body failure at base plus a pass at candidate is accepted. Collection, setup, overlay import failure, missing, skip and an ambiguous identity are unknown. A base pass is flagged. Dirty bytes are never measured; a symlink and a product file are refused; changed support files are carried. All three proof formats resolve. Plan admission accepts a test that does not exist yet. The rule files do not grow in words. | `tests/test_ac_base.py::test_a_body_assertion_at_base_and_a_pass_at_the_candidate_is_accepted`, `::test_collection_import_skip_ambiguous_missing_and_setup_are_unknown`, `::test_a_base_pass_is_flagged`, `::test_dirty_bytes_are_never_measured`, `::test_a_symlink_in_the_copy_is_refused`, `::test_all_three_proof_formats_resolve_alike`, `tests/test_phase_rules.py::test_u8_the_plan_quality_questions_stand_and_the_rule_does_not_grow` [no-base: module absent at base] |
| AC-18 | Anchors: the grammar, the base taken from the `Base:` line, the out-of-section case, and a missing base as a signal. Open owner and non-owner decisions stop `planned`. `consumers.py`: aliased imports, re-exports, "no block" vs zero hits, and undeclared Git renames in the bundle. | `tests/test_plan_structure.py::test_plan_facts_anchors_read_the_base_line_and_their_range_endpoints`, `::test_plan_facts_an_anchor_outside_current_state_is_not_read`, `::test_plan_facts_a_missing_base_is_a_signal_and_an_unknown_base_fails`, `::test_plan_facts_an_open_decision_stops_planned`, `tests/test_consumers.py::test_python_definition_aliased_import_and_call_and_reexport_are_found`, `::test_js_reexport_and_aliased_import_are_found`, `::test_no_block_is_said_apart_from_an_empty_block_and_from_zero_hits`, `::test_undeclared_renames_deletions_and_removed_exports_are_advisory` [no-base: module absent at base] |
| AC-19 | Shapes. **Flags off** (minimal render without hook, train or telemetry; stock render; an existing umbrella with no `merge_suite`; each with a live legacy invocation): decisions equal the base's, except the listed always-on deltas, each with its expected outcome. **Flags on**, per render, only for flags whose prerequisites the render has: one work item from plan to ready-to-land and through `finish`, plus an open decision and a failed fix proof that visibly hold their queues. | `tests/test_autopilot_shapes.py::test_flags_off_upgrade`, `::test_flags_on_per_render` (new) [R] |
| AC-20 | `author_models` ignores review rows [R]. ~~`reviewer-unavailable` parses through the shared skip grammar, binds to work, phase and artifact, and passes Tier 2 only with a later cross-model pass [R].~~ (rolled to the next release, owner 2026-12-18: the reviewer-unavailable exception grew new gaps every code round; `skipped cross-model` stays the path.) Every U9 measure computes on a fixture, appears in no exit code, and reads only core files. | `tests/test_attest_evidence.py`, `tests/test_check_review.py`, `tests/test_telemetry.py` |

The release preflight runs the default, all-modules and copilot renders with their gates, plus `copier update` from the previous tag.

## Tasks, in order (umbrella parts; each runs only the tests its ACs name, plus `tests/test_core_docs.py`)

**Group A (released now; at most two implementers at once, on disjoint files):**
- [x] **A1 · U8 + phase-aware lookup** (AC-16–AC-18 with the round-4 amendments).
  - New files `fix_check.py`, `ac_base.py`, `consumers.py`.
  - `_standing_review(phase)`; `check_plan_structure.py`; the rule files; the repair-to-review hook; `make_review_bundle.py`.
  - The maintainer route in `MAINTAINING.md` and `tools/` runs the checks as blocking on dev-process's own plans.
- [x] **A2 · Visibility and dwell** (AC-1 without the transition cases, AC-5, AC-7, AC-8).
  - `dispatch.py`: `deliver_hold`, the board in `tower.py`, the exit dispositions of the top-level tick, U2.4 exit hold, U4.1 dwell, U1.6 Tier 2 (flag `autopilot.tier2_review`).
- [x] **A3 · Harness parity and attest fixes** (AC-13, AC-20 first half).
  - U5 (flag `autopilot.harness_parity`); U1.7 (flag `checks.attest_fixes`); U1.8 rolled to the next release, owner 2026-12-18.
  - Needs A1's phase-aware lookup.
  - As built: `autopilot.harness_parity` is read from the base model policy with its local overlay (`dispatch._harness_parity`, never a harness variant); `checks.attest_fixes` is `plan_quality.attest_fixes` in `plan-structure.local.json`, read at the integration target like A1's checks. U5.4 already held on the base (an own-settings run records `grants: "own-settings"` and is stopped after the grace period); a [P] test pins it. U5.3: the template policy files keep `medium`.
  - U5.3 maintainer setting: the maintainer's own code and plan review runs of dev-process use `high` effort (Codex: `-c model_reasoning_effort="high"`), set in the maintainer's review path, not in a tracked policy file; the rendered policies keep `medium`.
  - U5.3 migration recommendation (release notes): downstream projects are recommended to set `"effort_defaults": {"review": "high", "plan_review": "high"}` in their `docs/process/model-policy.local.json` (each harness variant's local file where one is used); rendered policies stay `medium`, so nothing changes until a project opts in.
  - Code review r1 fixes (U5): armed, every local review cell whose command is `codex` is supervised, a queued second lens included; a lens bound to another harness is refused, naming the mismatch. The delta's `since` is dropped when the worktree head moved between the choice and the sync. The r1 U1.8 notes are superseded (U1.8 rolled).
  - Code review r2 fixes: under armed parity a base-policy `codex` plan-review cell with two due plans is refused with the exit that resolves differently (parity off in the local policy for that start, or a non-codex cell; `start` has no plan selector). A report row's `phase` counts only as a recognized string. The r2 U1.8 notes (companion block, journal writer, compaction) are superseded (U1.8 rolled).
  - Code review r3 fixes: U1.8 removed (`form.py`, `compact_journal.py` and the shared skip grammar are the base's). U1.7's filter is one function (`attest_evidence.review_row`) used by attest, dispatch routing and the supervised Codex handoff (`implementer_models`). A remote review hand-over gets no `since`: its runner checks out the tip it finds, not a pinned commit.
- [x] **A4 · Umbrella order, digest, adaptive train, shadow** (AC-12 order cases, AC-15 adaptive cases, AC-20 second half).
  - U3.3, U3.5, U3.6 (flag `umbrella.cap_roll`), U7.1, U9.

**Group B (spike first):**
- [x] **B0 · Spikes**, throwaway, each with its invariant test (findings rewritten into the sections above):
  - S1 handoff, stop and launch (I1, I2): seven breaks reproduced on the base; one locked handoff step, `launch_id` evidence and `dispatch stop` under the queue lock hold them; the transition log is cut.
  - S2 controller publication (I3): 19 of the 25 cases fail on the base, all pass with a pinned-hook frame, a nonce after worker exit and an `outcome` row; two I3 wording fixes.
  - S3 receipts and touched tests (I4): one predicate plus attribution written with the green; binding alone gives I4 in the train; quarantine recommended to roll (owner: rolled).
  - S4 closing integration (I5): 8 of 9 cases fail on the base; gating the closing landing, not the closing part, is ~100 product lines.
- [x] **B1 · Rewrite the Group B sections** from the spikes' findings and the open round-4 findings. Then one plan round on the changed text only (done: not-ready, 7 blockers; triaged under "Plan review B1 — answers"; no further plan round, the invariant tests below carry the findings).
- [x] **B2 · Handoff seam** (U1.1 queue recovery, U1.2, U1.3 launch gate, U3.4 and U4.2 display only; AC-1 queue cases, AC-2, AC-9, AC-11; U3.1/U3.2 and AC-10 rolled, owner 2026-12-18).
  - As built: the launch evidence is a record's `launch_id`, not `invocation` (an agy record with an `invocation` reads as supervised); `dispatch.handoff_step` is the one step for chain successors, owner effects and automatic veto returns (marked too), reconciles every row its source staged, and turns a queue it cannot use into a visible `handoff-held`; an owner-proceed successor binds the block it resolved (report epoch and conversion commit), so the launch gate accepts that block and still holds on a newer one.
  - As built: `dispatch stop` is the base stop unless the queue holds a marked row (then it cancels under the queue lock whatever the flag says) or queued work in an armed project; a row whose branch cannot be told is never deleted — the stop refuses and the source stands; budget and next package only print on the tick (`per_start` estimate; "next package would be").
  - `dispatch.py`, `owner_questions.py`: the handoff step, the launch gate with the pre-spawn veto recheck, `veto()` under the branch lock, `dispatch stop` under the queue lock, an `invocation` on every record, spawn marks on all four runners, the flag-off mark guard.
  - Every new Group B flag (`autopilot.*`, `checks.*`, `train.*`, `umbrella.*`) joins its validator with a test before any task forks, or `_check_autopilot` raises and all flags go silently off.
  - **Rollback (B1 finding 2):** every successor the armed handoff creates carries a marker; while `autopilot.repair` is off, a marked entry holds until it is cancelled or resumed explicitly. Legacy entries keep the base handling.
  - **Veto lock (B1 finding 3):** `veto()` takes the branch lock whenever `autopilot.repair` **or** `autopilot.execute_publish` is armed.
  - **Unlisted states hold (B1 finding 5, rule 1):** any recovery state the design does not list delivers a hold.
  - Invariant tests: S1's `tests/test_dispatch_handoff_invariants.py` moved in (stop at each pause, veto, kills at each write, crash sweep, failure before spawn, two ticks), plus new cases for the owner-effect handoffs, the pre-spawn veto window, rollback at both handoff writes and before drain, and direct versus queued budget admission (B1 finding 8, contract).
- [x] **B2b · Repair rows** (U1.4; AC-3, AC-4). Not spiked yet: a small spike S5 first, on `offers.jsonl` (`staged`/`open`/`stopped`/`consumed`), the rebuild route behind `judge_pushed`'s open-task return and after the final plan-review lens (R4-5, Refute R4-4), and the retained-armed and preboard drop routes (R4-4). Invariant tests: kill after `offered` → stop → drop → drain launches nothing (B1 finding 1; stop cancels staged and open offers before it removes the source), a repeated offer consumption, a stopped offer. If S5 leaves an invariant open, U1.4 goes to the owner as a roll question.
  - As built: `<queue_dir>/offers.jsonl` rows under the queue lock — `offered` in the handoff step, `open` only after the source's retirement (a refused retirement leaves it staged for the next tick), `stopped` by every `dispatch stop` while a staged or open offer stands (flag off too), `consumed` → the `train-fix` entry → `disposed`; offer id from (branch, OID). The train writes `<common>/process-drops.jsonl` receipts (red, conflict, preboard-red) with the boarded SHA and a signature (red tests' files, preboard command). Only `red`/`preboard-red` repair, bounded per branch by `autopilot.repair_max_attempts` (default 3) and early on a repeated signature, counted from the `consumed` rows. Effective today: the train knows a red's test files only under rule 1's `red_ids` opt-in (kept per offender at blame time); without them every red has the one unknown signature, so a branch's second red train-fix holds early (`repair-repeat`) before the limit is reached, and a preboard signature is its command (one preboard repair per branch and command). The key is `autopilot.repair_max_attempts` (`autopilot.repair` stays a boolean). The train-fix entry pins the drop's offer, boarded OID and the identity of the train's own `blocked` line (`train_fix`); consumption and the launch gate read origin fresh and hold (`repair-moved`) unless origin's branch is exactly that OID (moved, deleted or unreadable). The launch gate reads past only that exact report (no `by`, class `red`); any other report since the source — a steward's, a decision, infra, a look-alike note — still holds. Preboard receipts are written with the preboard notes after `_run_batch` exits. An offer is staged only when the exact tip carries its own qualifying pass, else `offer-unproven` holds and the source stays; a quick run's drop holds (`repair-quick`); `dispatch stop` with a damaged offers file writes a branch stop to `offer-stops.jsonl` (the consumer honours it); an open offer has its own dwell clock (`dwell`, state `offered`), closed on consumption or stop (code review r1, r2). Code cap r3, each a visible hold rather than new machinery: the final pre-spawn check also requires the source checkout's HEAD to equal the boarded OID (`repair-moved`); a veto's return snapshot and its locked recheck include the branch's offers and branch stops, so a veto over an open, stopped or consumed offer queues nothing and holds (`owner-veto-held`); offers and stops carry a monotonic generation written under the queue lock (`offers.gen`) and a stop whose order cannot be told counts; the train's exact report is set aside and then the standing-hold release rules (`tower.train_holds`) run, so a steward `blocked` followed by `started` still holds; the `open` row records the drops file's length and a receipt the file held before it holds (`repair-early`); the qualifying pass is read from the full journal at the tip by the standing-review lookup (fenced quotations are no records), must be the standing verdict and bound to the tip, else `offer-unproven`; the rebuild check reads the local tip the final lens cleared and its task check reads the one origin value it compared; local ≠ origin or unreadable rebuild metadata is `rebuild-held`, never execute; `dispatch stop` treats offer history as present when `offers.jsonl` exists in any form or `offers.gen` exists (a non-regular offers file then records a branch stop row), and a never-armed repo (neither) takes the base path; an owner veto over a queued train-fix is never turned into rework past the pin — a visible `owner-veto-held`, nothing launches; an open offer whose tip is in the integration branch gets a terminal `disposed` row (why `landed`), so it is no longer open and its clock cannot restart (unreadable: the clock stays). Verify-only follow-up: one narrow commit for points 7, 9, 10, 11 and the stop probe.
  - As built: the rebuild route is cut (DECISION 2026-12-19 B2b code r2): armed, a pushed rebuild with open tasks and the final lens of a rebuild with every task done hold visibly (`rebuild-held`) and launch nothing; proven through the real tick, drain and `start` on a real REPLAN fixture. Everything else holds on the board (`drop-*`, `offer-unconfirmed`, `offer-closed`, `repair-unknown`, `repair-repeat`, `repair-limit`, `repair-moved`, `repair-quick`, `offer-unproven`, `rebuild-held`, `train-retained`, `drops-unreadable`, `offers-unreadable`); `review.plan.blocked`, `review.blocked` and conflict → rebase hold (DECISION 2026-12-19 B2b scope).
- [x] **B3 · Controller publication** (U2.1–U2.3; AC-6). After B4's `healed` slice. **Proof (B1 finding 4):** the hook's publish proof is one of I4's reusable greens — green only through `receipts.reusable`, the `healed` signal, and no owed lane; a healed touched failure or owed work gives `red`/`unknown`. **Final authorization (B1 finding 3)** takes the branch lock that `veto()` takes. **Rejected transport (B1 finding 5):** one fresh guarded attempt against an unchanged old ref, then a hold; the once-only report is keyed by invocation in `publish.jsonl`, not by the trimmed report stream. New `execute_publish.py`; `dispatch.py` launch, prompt and tick step; `pre_push.py` proof writer; `report.py` `pushed` with invocation; `execute.md.jinja`; the board reads `publish.jsonl`; `tower.md`. Invariant tests: S2's suite moved to `tests/test_execute_publish.py` (25 cases), plus the launch wiring with the flag on and the chain after `pushed`.
  - As built: `launch_plan` needs a Codex execute, `hook_state` `guard` or `none`, no `scoped_lane` and a completion path matching the anchored ignore rule (`/publish/completion-*.json` in `.process-work/.gitignore`); it binds `publish_hook` (rechecked before the intent and at the final authorization, a change holds) and `publish_base` (origin's branch commit at the phase start: the commit must lie strictly ahead of it, not of the launch HEAD). Origin must be one absolute remote URL, the same for fetch and push in both checkouts; the intent binds it, the hook checks it, every read uses it. A publication proof never reuses evidence: the frame reads no stamp and looks up no certificate, its tests run fresh (`run`), through the controller's `gate_runner.py --root <candidate> --no-cache --dispatch-verdict`; a healed run writes no stamp; an evidence refusal is `unknown`. Recovery: any non-green proof holds (never re-run); one fresh attempt only after a recorded failed transport whose process group is gone; a timeout, a dead tick without an outcome, and anything after `outcome` rc 0 other than an exact read hold.
  - As built: the final authorization takes `_review_slot_lock` (B2's `veto()` takes it while the flag is armed; tests use the real `owner_questions.veto()`), refreshes the published reports from the bound URL under that lock (a failed fetch revokes) and judges steward holds per source (local stream or report ref, never the row's `host` field); an execute start that cannot ask origin refuses (rc 3), and `launch_plan` keeps the worker route for an unread base. The report names the verified (branch, OID); the journal's `report` row carries the whole line and stays open on the board until the line is seen (`reported` row); a replay runs the first append's checks (invocation, outcome rc 0, green proof, exact remote tip, revocation) and holds on any mismatch. Residual: the tick holds the chain lock across the transport.
- [x] **B4 · Receipts and touched tests** (U6, U7.2; AC-14, AC-15 touched cases). New `receipts.py`; `certificate.py`, `train.py`, `flakes.py`, `pre_push.py`, `test_select.py`, `finish.py`, `testing_config.py`, `gate_runner.py`. Invariant tests: S3's `tests/test_receipt_i4.py` moved in (flags-off cases stay strict xfail; the armed unattributed case follows the unknown-ids rule), plus new cases for the branch-push `healed` signal, the gate red→green taint, a reader without range, and the full `test_train.py`, `test_pre_push.py`, `test_test_select.py`, `test_finish.py` runs with flags off.
  - As built: `certificate.find` reads `checks.receipt_binding` itself (an unreadable config binds; a caller's range can add binding, never remove it); `test_select.run` returns an `Outcome` (an int with `healed`). Under `train.touched_never_heal` only known touched ids stay red (the narrowed re-run localizes, its green is refused); unknown ids and an unreadable range follow the base decision, and binding writes no receipt for them.
  - As built: `env` is not bound (cut at the code cap, rolls to the next release); keys carry `hp=` and, on push stamps, the selection's range. Touched ids come only from this attempt's sidecars (file-only ids resolved from the session root; no `lastfailed`): a measure-only project gets no receipt, never a false one. An aborted or killed attempt's finished sessions are classified before any repeat, and a green repeat writes no receipt. Gate stamps bind the push destinations and are read only as a complete receipt of this lookup's context; binding alone governs them, `checks.reuse_gates` only cross-station reuse. A certificate hit under binding writes no push stamp; a committed tree that went red taints the train's later greens of it, and `train --push` hands gate-red heads to the hook (`PROCESS_GATE_TAINT`).
- [x] **B5 · Closing integration** (U3.7; AC-12 closing cases). **No certificate reuse for the closing landing (B1 finding 7):** the configured suite runs on the closing commit, so the verdict binds policy and target literally; the reuse clause in U3.7 is struck. `umbrella.py`, `finish.py`, `tower.py`, `certificate.py`, `pre_push.py`, `train.py`, `umbrella.md`, `tower.md`. Invariant tests: S4's `tests/test_umbrella_integration.py` moved in, plus new cases for the hook bypass, the fail-closed flag read and the train refusal.
  - As built: one detector `umbrella.closing(target, tip)` (the range removes an active policy, or edits it so no part stays open) serves finish, the hook and the train; a passenger preview judges from the fork, a publication (the hook, non-fast-forward included) compares the advertised remote tree with the pushed one. `umbrella.integration_state` reads only the flag from the main worktree's raw policy JSON (base laid under the local overlay), fail-closed: unreadable when the source cannot be established (no worktree listing, bare common repo), a policy file cannot be read, the value is no boolean, or it is armed without the standalone pre-push guard as the effective hook (the pre-commit chain is refused while armed, code-cap decision). A green closing run of `finish --apply --tests` (fresh; no certificate lookup, no quiet skip) writes only the commit-bound closing receipt (`certificate.write_close`, B4's checks), never a reusable merge certificate. It then pushes with the lease to origin's single pinned push URL under a one-shot authorization bound to URL, ref, old, new, the fingerprint of the `testing.local.json` the run used, and the live finish (pid and start time). The hook takes that authorization atomically at its final check, only while that finish is a live ancestor, on every route and whatever `PROCESS_SKIP` says. The train refuses a closing passenger at boarding and before the push, and checks every staged tree before its gates, suite, memo or certificate (and once more before landing).
  - As built: the tower shows `umbrella-closed` under the flag only when a closing receipt's commit is on the target with the target's exact policy; otherwise it shows `umbrella-integration-due`. The archive after a closing drop runs the suite once more. Residuals:
    - A bare common repository, or failed worktree discovery, always refuses the closing landing while the policy may be armed.
    - Without procfs the invocation check falls back to `ps`.
    - Whoever can write the git common dir can forge an authorization.
    - The pinned-URL push moves `refs/remotes/origin/<default>` by hand.
    - A closing staged combination stops the whole train departure (`EnvironmentRed`), not just the offending passenger.

**Package:**
- [x] **T9 · Shapes and package** (AC-19).
  - As built: release notes EN/DE (CHANGELOG, NEWS) name every deviation, the flags-off differences, the activation order with prerequisites, the new core files and the route-words result; the flag reference is `docs/process/autopilot.md`. Preflight on the integration head: default, all-modules with both harnesses, copilot and agents_md renders pass their 16 active gates; an update from the previous release's tag has no conflict and passes its gates.
  - Release notes in EN and DE, with a migration section covering every flag with its prerequisites, the visibility-only always-on items, the effort recommendation and the new core files.
  - The preflight variants named in `MAINTAINING.md:184–199`.
  - Correct the target-picture label.

## Activation order

A tag is not an activation. **With every flag off, decisions equal the base exactly.** Only visibility is always on:
- holds;
- the board;
- the exit dispositions;
- the U2.4 exit hold;
- the U3.3 digest;
- the U4.3 tick observation;
- U8 signals and U8.4 evidence;
- U9;
- rule-file wording.

`after=` acts only where an umbrella declares it.

Flags arm one at a time per project with a 14-day window; rollback is unsetting (for `autopilot.repair`, then clear held `attempting` entries, U1.2). On dev-process's own maintainer route, the `checks.*` plan-quality flags are on from this release.

**Order** (checks before the automation that consumes them):
1. `autopilot.dwell`
2. `checks.plan_facts`, `checks.fix_check`, `checks.ac_base`
3. `checks.attest_fixes`, `autopilot.tier2_review`, `umbrella.cap_roll`
4. `autopilot.harness_parity`
5. `train.adaptive`
6. **Group B flags**, ordered after the spikes (receipts before the automation that reads them; `train.quarantine` is gone with U7.3):
   1. `checks.receipt_binding` (testing.local.json)
   2. `train.touched_never_heal` (testing.local.json; needs the train module)
   3. `checks.reuse_gates` (testing.local.json)
   4. `umbrella.authoritative_integration` (policy `umbrella` block; needs a configured `merge_suite`; the closing landing always runs the suite fresh)
   5. `autopilot.repair` (handoff seam, launch gate, repair rows)
   6. `autopilot.budget` (display only; any time)
   7. `autopilot.execute_publish` (needs a local supervised execute and the standalone guard or no hook; after 1, since the frame's green reuses receipts)
   8. `autopilot.next_package` (display only; any time) — `autopilot.lease` and `autopilot.cold_start` rolled to the next release

## Risks

- **A repair loops.** It is bounded by the unchanged caps, the per-work-item allowance, the per-signature bound, dwell and budget.
- **Controller push.** A publisher is chosen only with the standalone guard or no hook. The pinned frame writes a nonce-bound green proof after its final check; a report needs that proof, an `outcome` row with rc 0 and an exact remote read. The frame runs inside the tick under the chain lock (bounded per tick, B3 contract).
- **Stops wait on the queue lock.** `dispatch stop` waits while a drain runs `start`, and `_stop` runs under the queue lock (up to the SIGTERM wait); a timeout with a busy message bounds it (B2 contract).
- **Fail-closed costs.** Holds instead of retries after an ambiguous spawn; healed trees are re-measured once; a close after a hook-only green pays one suite run.
- **Effort.** Group B is about 1,200–1,400 product lines and 1,700 test lines by the spikes' estimates; the spike suites run minutes, not seconds.
- **Over-blocking checks.** `fix_check` blocks only on dropped ids and red named tests, and honours the declared exceptions. `ac_base` has `[no-base]` and an "unknown" outcome. Everything starts in shadow.
- **Scope.** Nine parts. The cut rule applies.

## Cut rule

Every part is owner scope. A part that leaks in code review twice is brought to the owner with a recommendation to roll it. The lead's own discretionary pieces may be cut without asking:
1. U3.3 digest grouping across ticks.
2. U8.4 language extensions beyond Python and JS/TS.

Group B, after the spikes: U7.3 quarantine is rolled (owner 2026-12-18, roadmap deviation). At B2's second code review (owner 2026-12-18): the handoff core is fixed; U4.2 budget and U3.4 next package ship as display-only shadow; U3.2 cold start and U3.1 lease (with R4-10) roll to the next release (roadmap deviation). If U2 leaks twice, the recommendation is to ship only an exact remote = `terminal.head_at_exit` check with U2.4 and roll U2.1–U2.3. U3.7 already rolls "the hook records its green as a certificate".

## Decisions

DECISION 2026-12-17 owner: "v2.135 = Autopilot (Empfohlen)" — the dispatcher should carry work without manual LLM steps; prove-or-remove moves to the next release.
DECISION 2026-12-17 owner: Klasse 2 "In v2.135 mit rein (Empfohlen)"; Klasse 3 "Blocker mit rotem Test (Empfohlen), Code-Cap 3 → 2 (Empfohlen)" — check once in this release; the two loop options in shadow, decided in the next release; "REPLAN ohne eigenen Plan-Zyklus" and "Bewerter je Blocker streichen" not chosen.
DECISION 2026-12-17 owner: "om" (answer to the proposal to dispatch the Tier 2 plan review as its own session, single family enough; read by the lead as "ok" and announced as such, not contradicted since).
DECISION 2026-12-17 owner: "nimm die Punkte auf." — adaptive train, flake quarantine, dwell limit per state, budget per issue; shadow: package size against rounds, lead time approval→main with wait share; #378 moved to the next release.
DECISION 2026-12-17 owner: "ja" — efforts with several plans as a layer of the autopilot (budget per effort, waiting state, mechanical cap roll, collected owner questions, umbrella order, integration suite authoritative).
DECISION 2026-12-17 owner: "Erst zählen, dann v2.135 (Empfohlen)" — count blocker classes downstream (read-only) before choosing plan-quality levers.
DECISION 2026-12-17 owner: "So übernehmen (Empfohlen)" — fix discipline with a check afterwards, acceptance tests must fail on the base, facts and decisions before the plan, consumer search by tool are active; changed-only rounds, rejected-points list, two review axes, vertical slices in shadow; #558, #382, #284 to the next release.
DECISION 2026-12-17 owner: "los gehts" — start planning this release.
DECISION 2026-12-17 owner: "Dritte Planrunde, alles drin" — after round 2 (not-ready), the plan keeps its full scope and gets a third Codex plan round.
DECISION 2026-12-17 owner: "Vierte Runde, alles drin" — after round 3 (not-ready), the plan keeps its full scope and gets a fourth Codex plan round.
DECISION 2026-12-17 owner: "Methode wechseln (Empfohlen)" — after round 4 (not-ready, 10 BLOCKER): full scope stays; fail-closed clause, invariants with crash-point tests instead of protocol text, Group A released for implementation, spikes for the Group B seams, then one short plan round on Group B only; findings outside the BLOCKER definition go to residuals.
DECISION 2026-12-17 owner: "Hier aktiv, downstream Opt-in (Empfohlen)" — plan-quality checks block on dev-process's own maintainer route from this release; rendered projects get them in shadow and arm them per project.

DECISION 2026-12-18 owner: "B bauen, Quarantäne nach v2.136 (Empfohlen)" — Group B is built as rewritten from the spikes; U7.3 quarantine rolls to the next release, only S3's `healed` signal from `test_select.run` stays (a branch-push heal writes no push stamp under binding). **Roadmap deviation:** flake quarantine was owner scope for this release.
DECISION 2026-12-18 owner (A1 and A2 at the code cap): "Fixen + Nachprüfung (Empfohlen)".
DECISION 2026-12-18 owner (A3 at the code cap): "Ausnahme nach v2.136, Rest fixen (Empfohlen)" — U1.8 #538 rolled to the next release; `skipped cross-model` stays the path. **Roadmap deviation.**
DECISION 2026-12-18 owner (A4 at the code cap): "Fixen + Nachprüfung, Halt reicht (Empfohlen)" — the umbrella cap roll is hold-only; the controller raises a cap-roll hold with the drop line and the lead-route command and does not land the policy edit.
DECISION 2026-12-18 B2 cut rule — owner: "Kern fixen, Zusätze nur anzeigen (Empfohlen)". Budget (U4.2) and next package (U3.4) ship as display-only shadow; cold start (U3.2) and lease (U3.1) roll to the next release (roadmap deviation).
DECISION 2026-12-18 B2 code cap — lead (owner autonomy mandate): fix + verify-only re-check.
DECISION 2026-12-18 B4 code cap — lead (owner autonomy mandate): fix + verify-only re-check; env binding cut, rolls to the next release (deviation).
DECISION 2026-12-19 B3 code cap — lead (owner autonomy mandate): fix + verify-only re-check; publication proofs never reuse evidence.
DECISION 2026-12-19 B5 code cap — lead (owner autonomy mandate): fix + verify-only re-check; armed closing integration supports only the standalone pre-push guard (the pre-commit chain is refused while armed).
DECISION 2026-12-19 T9 route words — lead (owner autonomy mandate): with every flag off no route grows against the previous release's tag: the new flag documentation moves to `docs/process/autopilot.md`, reached from hold messages and the release notes, not from the read graph; the execute adapters lose the duplicate publication bullet (the dispatcher appends it when chosen). The route-words pin moves to the previous release's tag and the strict-drop tests (v2.134's one-time aim) become non-growth tests. As built: everything v2.135 added to `tower.md`, `testing.md`, `train.md`, `umbrella.md` and the telemetry module doc moves, the always-on parts too (holds and the board, the owner-question digest, umbrella `after=`, the shadow measures); those files are the previous release's again. One kept growth: the non-supervised review, refuter and warm-plan-review rows (adapter, bundle-only, start prompt) carry the review bundle's plan-quality section in shadow, +15..32 words per call, reads unchanged — U8 shows the unarmed AC-BASE note and PLAN-FACTS verdict to the reviewer (owner "Hier aktiv, downstream Opt-in", code review r2 finding 10), so it stays as the one allowance (`route_words.PLAN_QUALITY_WORDS`).
DECISION 2026-12-19 B2b scope — lead (owner autonomy mandate): U1.4 ships minimal (train.dropped + rebuild); review-blocked and conflict rows hold (deviation).
DECISION 2026-12-19 B2b code r2 — lead (owner autonomy mandate): the armed rebuild route (all-tasks-done → code review after the final lens) is cut and rolls to the next release (roadmap deviation). Armed, a rebuild that would have taken the new route shows a visible hold and launches nothing; flag off equals the base.
DECISION 2026-12-19 B2b code cap — lead (owner autonomy mandate): B2b code cap — fix + verify-only re-check; where a fix needs new mechanics, the case holds visibly instead.

- Lead 2026-12-17: train drops keep not counting toward the round cap (verified: only REVIEW block lines count). The target picture's "zählt zur Runde" is corrected; a change of round counting would be an owner decision and is not proposed.
- Lead 2026-12-17: activation one mechanism at a time (Activation order); new capabilities opt-in until proven in more than one deployment (MAINTAINING.md, Grenzen).
- Lead 2026-12-17: budgets have no template default; raising one is the owner's call.
- Lead 2026-12-17: triage of the open issues labelled for the previous release:
  - fold #552 (AC-4 → U8.1), #538 (attest skip for reviewer-unavailable → T1), #380 (→ U9.5), #331 (→ U9.3), #553 I2 (→ U9.9);
  - move #537, #536, #372, #369, #354, #294, #275, #268, #267 to the next release;
  - close #483 as delivered by the structural rebuild, its word aim missed and recorded there.
- Lead 2026-12-17: Pocock's skills informed U8 as method only, no text is taken: decision frontier ("grilling"), pre-agreed test seams and anti-patterns ("tdd"), reproduce first ("diagnosing-bugs"), and checks before rules ("retro").

## Plan review round 1 — answers

Codex review r1 (not-ready, 9 BLOCKER, 5 MAJOR, 1 MINOR) and refute r1 (refuted, 12 scenarios). All accepted unless noted; the design sections above carry the change.

| Finding | Answer |
|---|---|
| R1, F5 holds incomplete | U1.1: one `deliver_hold` for judge, tail, queue and launch outcomes; intent written before `stop`; identity, recipient, delivery, closure; AC-1 through the real tick incl. damaged queue. |
| R2, F4 repair over owner/infra states | U1.2 priority list, rechecked under the branch lock before launch; repair rows need an attested block line for the current head; AC-2. |
| R3, F6 loops, overlapping rows | Conflict and rebuild stay in `judge_pushed` after its checks; typed queue intent; per-signature repair bound across heads, shipped with the rows; drops read from reports; AC-4. |
| R4, F1–F3 publication | U2 rewritten: one publisher chosen at launch, structured completion result, exact-OID push through `publish_guard` with the normal hook as certification, lock-held stop/veto recheck, invocation-keyed recovery; no `test_select --class push`; AC-6. |
| R5, F9 receipt reuse | U6 narrowed: `env=` in the test key only, kinds and scopes stay distinct; gate reuse only on an affirmative stamp matching full tree, mode, base and route; negative ACs (AC-14). |
| R6, F10 quarantine | A run that suppressed a failure writes no stamp or certificate; touched-file attribution before every heal/certify/merge path incl. quiet load; AC-15. |
| R7, F12 `ac_base` | Measured body failure on base plus pass at head, collection/setup/missing = unknown via `red_evidence`; keyed by both trees and case; `[no-base: reason]` without receipt; AC-17. |
| R8 activation | Dwell and budget armed first; repair bounds ship with the rows; armed warm Tier 2 build is refused (lighter than rerouting it); AC-5. |
| R9, F7 umbrella | `after=` enforced at landing incl. manual `finish`; dropped predecessor → one owner-question hold for dependents; authoritative combined suite runs in the last part's `finish` before publication; AC-12. |
| R10 budget/lease | Reservation under the start lock for issue and umbrella together, reconciled per invocation, unknown charged at `per_start`, expiry at deadline; lease generation fencing; AC-9, AC-10. |
| R11 next package | Only labelled, unclaimed, uncompleted, unblocked issues; claim through the tagged queue before launch; refused candidate held and skipped; the label is the owner's approval act; AC-11. |
| R12 U8 contracts | Repair rule keeps every existing duty (no growth); `fix_check` compares stable ids against the blocked head, moves allowed, spread is a signal only; anchors only in "Current state" against the base ref; future test names resolved at review admission; owner-question parser for open decisions; consumer matches go to the reviewer, no count equality. |
| R13 opt-in and cut | Every behaviour-changing mechanism has a flag and off baseline (Activation order); AC-19 upgrade fixture with flags off; cut list replaced by a cut rule — owner scope is never cut without the owner. |
| R14, F11 adaptive | Cap at the batched boarding selection; armed single-passenger route unchanged; no-history, p=1, p=0 defined; AC-15 on the passenger list. |
| R15 baseline wording | Corrected in Current state; #563 is a filter only; #477 effort default is a migration-noted policy default; #491 behind a flag. |
| F8 decision channel | Lease routing is its own flag; disarmed, policy lookup is unchanged; the existing live-channel test stays (AC-10). |

## Plan review round 2 — answers

Codex review r2 (not-ready, 7 BLOCKER, 5 MAJOR, 1 MINOR) and refute r2 (refuted, 8 scenarios). All accepted; the design sections carry the change.

| Finding | Answer |
|---|---|
| R1, F3 successor outlives stop | U1.2 transition record: successor launchable only after a `retired` row for the exact source invocation; `stop` writes `cancelled` under the same lock; crash on either side covered; AC-2. |
| R2, F2 recovery conflates origin and report | U2.2/U2.3 separate transport journal (intent, outcome); report recovered once only after a recorded green outcome; intent-only, foreign publisher, moved, absent and unreadable ref each have their own case; AC-6(d)(e). |
| R3, F1 stop during hook, terminal receipt | Final cancellation check inside the hook under the branch lock; stated stop timing; terminal receipt must be ended, successful, invocation-bound with matching digest, head and cleanliness; envelope only in controller mode; sanitized env; `execute.md.jinja` launch-mode branch; AC-6(c)(f), AC-7. |
| R4, F8 funnel gaps | U1.1 dispositions for snapshot (repo-scope hold), effect tail, queue recovery of `attempting`, ready-to-land on trainless/umbrella routes; dry run writes nothing; AC-1 enumerates `report.STATES` and exit kinds. |
| R5, F5 drop receipt, changing signatures | Typed drop receipt written by the train with passenger OID and cause, consumed once; stopped passenger not repaired; batch-only conflicts keep the train route; per-work-item `max_attempts` across signatures; AC-4. |
| R6, F7 umbrella integration | U3.7 (moved into T5): closing part identified from pinned policy and archive; integration run or exact receipt on every apply path incl. bare/quiet; shared certifying path with the touched-test rule; AC-12. |
| R7 `ac_base` bytes | Existing parsers incl. form/table; plan admission validates declarations only; code admission in detached worktrees at exact commits, committed test-only inputs, JUnit body vs setup; key on commit ids, copied-bytes digest, runner inputs; AC-17. |
| R8 ack and lease | `hold_id`, idempotent `tower.py ack`, lease compare-and-replace under a lock, re-offer with the same id; cold start on unanswered non-owner questions without a live lease; AC-10. |
| R9, F6 budget | Scope = one controller clone; one locked ledger for admission and settlement; settlement idempotent after confirmed termination; no time-only expiry; one unsettled phase per budget scope, bound stated as "overrun ≤ one phase"; AC-9. |
| R10, F4 receipts | Gate reuse inside `gate_runner` after its eligibility checks, versioned affirmative stamp, key + base/route/station; callers use the runner; `env=` from the shared constructor, old evidence a miss; `suppressed_red` outcome through local and scoped paths; AC-14, AC-15. |
| R11 check contracts | `fix_check` bound via phase-specific review record (`_standing_review` gains `phase`), parsers for ACs/tasks, transition text and truncation are signals; shared DECISION NEEDED classification; `consumers` fenced input block, "no block" ≠ zero hits; AC-16, AC-18. |
| R12 off baseline | Always-on deltas listed with expected outcomes; U5.1/U5.2/U5.4 behind `autopilot.harness_parity`; T2 uses the existing gate path until T6; raw rows are core files, KPIs telemetry-only; AC-19 with live legacy invocation and a flags-on minimal render to landing; named test functions. |
| R13 baseline | Umbrella landing routes and the veto clock corrected in Current state; veto window distinct from dwell in AC-8. |

## Plan review round 3 — answers

Codex review r3 (not-ready, 9 BLOCKER, 7 MAJOR, 1 MINOR) and refute r3 (refuted, 8 scenarios). All accepted. Direction of the answers: reuse existing mechanisms, fewer new states.

| Finding | Answer |
|---|---|
| R1, F1 stop after retirement, crash, lock order | `retired` is the single commit point, written before record removal; recovery on both sides; `stop` cancels unlaunched/offered transitions by branch; one lock order (branch, then queue); `launched {launch_id}` before spawn; AC-2. |
| R2, F2 hook not proven | Controller publisher only with the effective process hook (checked at launch, hookless keeps legacy); hook writes an invocation/attempt/ref/OID-bound proof; live and recovered reports need it plus an exact remote read; already-current, absent vs unread, retry rules; AC-6(e). |
| R3 veto during hook, stopped run's report | Final hook check = full `publish_guard.revoked` + steward hold under the branch lock, ordered against the owner-record writer; stopped/replaced → outcome stays in its receipt, no `pushed`; `pushed` carries invocation and attribution; AC-6(c)(f). |
| R4, F5 duplicates remain | Names the pair removed (branch-push gates vs same-head review preflight); key = effective gate contract, station as provenance; exact-SHA push goes through the runner lookup; execution count asserted; AC-14. |
| R5 transport-only green | Four verdicts through local and scoped paths and the hook proof; controller needs `green`; suppression only with every failure attributed; AC-6(e), AC-15. |
| R6, F6 umbrella landing path, closing by drop | Closing part: no quiet/bare apply, but `merge_suite`, pinned `umbrella-suite`, or `--tests CMD` all count; reuse only for configured exact evidence; drop-closing waits for a green integration run; AC-12, AC-19 existing umbrella. |
| R7, F4 repair triggers | Standing block via existing lineage (attestation + bookkeeping after reviewed OID), published; interactive plan review attests blocks; plan-cap disposition; rebuild routes by task state; AC-3 from real attestation commits. |
| R8, F3 drops after offer, coverage | `offered` transition retained as dispatch state; drop receipt matched by offer id and OID; consume + allowance + successor as one operation; env/no-blame/batch-only ride next train; AC-1 through the top-level tick incl. refusal records, owner-resume drops, handoff failures. |
| R9, F7 U8 order | Phase-aware lookup ships in T2; checks armed before repair and automation; delta is navigation only, bundle and obligations stay full; AC-19 flags-on with an open decision and a failed fix proof. |
| R10, F8 budget | `launch_id` before admission; one ledger lock; usage per invocation session; termination evidence per route (terminal receipt, pane-dead, end report); never-launched release; AC-9 incl. real tmux exit. |
| R11 lease/cold start | Generation-fenced ack, re-offer with same id; separate delivery/ack/answer rows; turn claim before spawn; ack-but-unanswered → board, eligible after dwell; owner-only outside; AC-10. |
| R12 next package | Recheck label, dependencies, capacity and claims at launch under both locks; tie-break declaration order then issue number; AC-11. |
| R13 U8 contracts | `ac_base`: merge-base rule, regular-file overlay under test roots incl. support files, existing runner adapters and case identity, ambiguous = unknown; `fix_check` per-artifact ids, strike/`sites: none`/REPLAN; anchor grammar and `Base:` source; undeclared Git renames as evidence; AC-16–AC-18. |
| R14 reuse binding | Receipt table with writer and key per format; `env` incl. lane executable, unknown = miss; `heal_policy` version; attribution before any memo/certificate; `env` on pre_push removed from the cut list; AC-14. |
| R15 adaptive | Replaced by additive increase / halving, `max_aboard` default 4 validated, overflow boards first; AC-15 on mixed-size history. |
| R16 release contract | Rule deltas in the upgrade table; #538 through shared grammar, writer and reader; prerequisites per flag; AC cases marked [R]/[P]; T5 owns the first certifying-path change. |
| R17 citations | Corrected in Current state. |

## Plan review B1 — answers

One round on the Group B text (not-ready, 7 blockers, 1 major). Triage per Method rule 4: a finding enters only if it breaks an invariant or is reachable with flags off; it enters as one sentence plus a named invariant test in its task.

| Finding | Triage | Where |
|---|---|---|
| 1 stop opens a staged offer | enters (I1) | B2b test: kill → stop → drop → drain |
| 2 rollback protects only attempted successors | enters (I1) | B2 marker plus hold while repair is off |
| 3 veto commits during final authorization | enters (I1/I3) | B2 veto lock not gated on repair; B3 final authorization takes it |
| 4 zero frame exit yields a proof | enters (I4) | B3 proof through `receipts.reusable` and `healed`; B4's slice comes first |
| 5 rejected green push has no next action | contract (no invariant broken; rule 1) | B3: one fresh attempt, then hold; unlisted states hold |
| 6 check-once permits two concurrent runs | residual (no false green); AC-14 sequential case is [P] | AC-14 |
| 7 certificate omits the umbrella policy | enters (I5) | B5: no reuse for the closing landing |
| 8 budget excludes direct starts | contract | B2 test: direct versus queued admission |
| R4-5 / Refute R4-4 rebuild route | open, not spiked | B2b spike S5 |
| R4-10 escalation under a renewed lease | contract: escalation under a live lease holds | B2 |
| R4-13 cap per umbrella part | resolved by hold-only cap roll | U1.4 row |
| R4-1..R4-3, Refute R4-2, R4-4, R4-9, R4-11 | covered by findings 1–8 above | — |
