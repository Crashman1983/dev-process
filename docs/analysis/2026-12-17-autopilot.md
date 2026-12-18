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
   - **I3** No controller push unless this invocation's pinned process hook proved green for exactly (old ref, new OID), and no stop or veto was recorded before transport. No `pushed` report without a recorded successful transport for that attempt plus an exact remote read.
   - **I4** No reusable green (stamp, memo, certificate, publish proof) unless every failure of that run is positively attributed, no touched-file failure healed or was suppressed, and reuse sees the same attribution inputs, including the comparison range.
   - **I5** Where authoritative integration is enabled, no umbrella closes (report or archive) without a green integration run bound to its policy and target.
3. **Two groups.**
   - **Group A, released for implementation now.** Reviewed four times and not on a seam:
     - U1.1 holds and exit dispositions;
     - U1.6 Tier 2 plan review;
     - U1.7 #563 and U1.8 #538;
     - U2.4 exit hold;
     - U3.3 digest, U3.5 order and U3.6 cap roll;
     - U4.1 dwell;
     - U5 harness parity;
     - U7.1 adaptive train;
     - U8 plan quality;
     - U9 shadow measures.
   - **Group B, spike first.** These parts sit on the seams I1–I5: U1.2/U1.4 handoff and repair, U2.1–U2.3 controller publication, U3.7 closing integration, U6 receipts, U7.2/U7.3 touched tests and quarantine. The armed-only mechanisms that consume transitions and launch ids ride with them: U3.1/U3.2 lease and cold start, U3.4 next package, U4.2 budget.
     - Each seam gets a small throwaway spike with its invariant test.
     - The Group B sections are then rewritten from the spike's findings.
     - One short plan round follows, on Group B's changed text only.
4. **Triage.** A plan finding enters the plan only if it meets the owner's BLOCKER definition **and** is reachable with flags off or breaks an invariant. Everything else goes to code review as an implementation contract, or to the residuals list. Every rejection is written down.
5. **Plan quality active here, opt-in downstream.** From this release on, the maintainer route (MAINTAINING.md, "Weg einer Änderung") runs `fix_check`, `ac_base` and the plan-facts checks as **blocking** on dev-process's own plans and fix rounds. Rendered projects get them in shadow and arm them per project (`checks.*`).

## Design

Each behaviour-changing mechanism has a flag in project config (`autopilot.*`, `checks.*`, `train.*`), off by default. Each flag has module prerequisites (Activation order). The always-on deltas are listed one by one in Activation order with their expected upgrade outcome; with every flag off, all other decisions are the base's (AC-19).

**Shared contracts.** One lock order everywhere: the branch lock (`_review_slot_lock`, `dispatch.py:4668`) before the queue lock. Drain takes the entry's branch lock before the queue lock.

- **Transition log** `<queue_dir>/transitions.jsonl`. It is append-only and written under the branch lock. Each row has `{id, branch, source_invocation, launch_id, kind, state}`, with `state ∈ queued | retired | offered | launched | cancelled | consumed`.
  - The `launch_id` is allocated when the row is queued. It is the invocation id that budget and publication use later.
  - The rows of one branch form its dispatch state while no session record exists. Examples: a successor that has not launched yet, or a passenger offered to the train.
- **Hold** `hold_id` = digest of (scope, reason, input stamp). The scope is a record, an invocation, a transition, or `repo:<source>`. Holds are stored in `<queue_dir>/holds.jsonl`. For each hold, delivery, acknowledgement and answer are separate rows.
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
   - **Queue recovery:** an `attempting` entry (6077). If a `launched` row with its `launch_id` exists, the worker started; liveness decides what happens. Without one, the entry returns to `pending` once if its transition is still `retired`, otherwise it is held.

   A repeated tick adds nothing. A hold closes when its input stamp changes or a later hold supersedes it. A dry run writes nothing.
2. **One commit point per handoff** (review R1, refute F1).
   - Under the branch lock the advance appends `queued`, then `retired`, and only then removes the source record. **`retired` is the commit point.**
   - Recovery:
     - `queued` without `retired`, record present → retire.
     - `retired`, record still present → remove the record.
     - Removal never comes before `retired`, so no third case exists.
   - Launch: drain takes the branch lock and the queue lock, appends `launched {launch_id}`, then spawns.
   - **`dispatch stop <branch>`** works on what the branch has:
     - a live record → `cancelled` for its invocation, then removal (today's path, `dispatch.py:5441ff`);
     - no record → `cancelled` for every unlaunched or `offered` transition of that branch.

     A cancelled transition never launches; drain refuses it with a hold.
   - The owner-answer path keeps its separate pin and recheck (6111–6137).
3. **Priority before any repair.** These states match first and are never repaired, and the same predicates are rechecked at launch:
   - stop or `cancelled`;
   - a steward/operator hold;
   - an unresolved or unreadable owner question or veto;
   - `blocked --class decision`;
   - an infra refusal.
4. **Repair rows** (armed by `autopilot.repair`; review R7, R8, refute F3, F4).

   | Row | Verified trigger | Action |
   |---|---|---|
   | `review.plan.blocked` | the **standing** plan block from the `-plan` review lineage (U8.1's phase-aware lookup) | plan revision `{kind: plan-fix, review_line, reviewed}`; fresh session from round 2; at `PLAN_ROUND_CAP` a hold plus the existing plan-cap owner question |
   | `review.blocked` | the standing code block from `_standing_review` (6955) | execute `{kind: code-fix, review_line, reviewed}` on the repair path (2238–2248); fresh session from round 2; at `ROUND_CAP`, single-plan work → hold plus the owner round-cap question, an umbrella part → roll (U3.6) |
   | `train.dropped` | a drop receipt matching an `offered` transition by offer id and passenger OID, not `cancelled` | one operation under the branch lock: `consumed` receipt, allowance +1, `queued {kind: train-fix}` |
   | conflict / rebuild | `judge_pushed` after its origin and task checks (7653–7674) | conflict: `{kind: rebase}`; rebuild: plan review, then by task state: all tasks complete → code review, otherwise execute |

   - **Standing block.** The reviewed OID must be an ancestor of the tip, and the commits since it may only be the attestation and bookkeeping (the existing lineage checks, 6955–6992). The block must be on origin, as the current handoff requires.
   - **Interactive plan review** attests a block as well as a pass (`attest.py:759–781`; prompt at 2249–2260). A block that is reported but not attested gets a hold, `unattested-block`.
   - **Train offer** (refute F3). When the chain offers a passing review to the train, it appends `offered {offer_id, passenger OID}` before it retires the record. Where the train drops a passenger (`train.py:7005–7027`), it writes a drop receipt to `<common>/process-drops.jsonl` with offer id, passenger OID, cause and round, next to the existing prose report. Each cause has its own disposition:
     - **`red` attributed to the passenger:** repair.
     - **`env`, no-blame red, or a conflict that does not reproduce against the current integration target** (`git merge-tree`): the passenger rides the next train, as today.
     - **A receipt without a matching `offered` row, or a cancelled one:** a hold on the board.
   - **Repair bounds** (`<queue_dir>/repairs.jsonl`, across heads):
     - per work item, `autopilot.repair.max_attempts` (default 3) automatic train-fix and rebase repairs, independent of signatures and review rounds;
     - per signature, a second repair for the same normalised signature holds early.

     Review-round counting is unchanged.
5. **Ready to land.** After a review pass on a route without a train, or for an umbrella part, the chain delivers a `ready-to-land` hold naming the `finish` command. Landing stays a lead act.
6. **Tier 2 plan review dispatched** (armed with `autopilot.repair`). `_chain_plan_review_tier` (7917–7932) redirects Tier 2 as it does Tier 3. When armed, a warm `--phase build` for a Tier 2 plan that is not Tier-2-Light is refused. With the flag off, today's warm prompt stays.
7. **#563** (always on). `author_models` ignores review and plan-review rows (`attest_evidence.py:438–469`).
8. **#538** (always on, attest; review R16). `reviewer-unavailable` becomes a kind in the shared skip grammar (`check_review.py:466–475`). The writer (`form.py:998–1012`) and the attest reader (`attest_evidence.py:686–689`) are updated together. The skip binds to work, phase and reviewed artifact. At Tier 2 it is accepted only together with a later cross-model pass on the same artifact. *As built (code review r1): its own grammar, read from the journal only and only when `attest_fixes` is armed; the shared skip grammar stays the base's; `form.py skip --kind reviewer-unavailable --head` writes it to today's journal shard, armed only — see A3.*

### U2 · Execute publication and worker exit (#556, #570; flag `autopilot.execute_publish`, needs the process hook)

1. **One publisher per invocation, chosen at launch.**
   - `publisher=controller` is chosen only when all of these hold:
     - the flag is armed;
     - the run is a local supervised execute, not quick or warm;
     - the clone's effective pre-push hook is the process hook, checked before launch.
   - In every other case, including a hookless render, the route keeps the legacy contract (2208–2248), where the worker pushes and reports.
   - Under the controller, the worker commits, writes a completion result (invocation, exit commit, digest) and exits. `execute.md.jinja` gets a launch-mode branch.
2. **Controller publication** (`_autopilot_execute_handoffs`, a `TICK_STEPS` sibling at 7158).
   - **Preconditions.** The terminal receipt is ended, successful and bound to the invocation. Digest, exit head and cleanliness match (`_dispatch_codex.py:620–639`). The head is ahead of base. The remote tip is read exactly and differs from the OID; an already-current ref holds (review R2).
   - **Transport.** Under the branch lock the controller runs the full `publish_guard.revoked` check (`publish_guard.py:135`) and a fresh steward-hold check. It appends `intent {invocation, attempt, ref, oid}` to `<queue_dir>/publish.jsonl`, releases the lock, and pushes the exact OID through `push_argv` with the sanitized environment carrying `PROCESS_PUBLISH_INVOCATION` and the attempt.
   - **The hook proves itself** (review R2, R3, R5, refute F2). After its test run, the process hook takes the branch lock again. It runs the same full revocation check plus the steward-hold check. The owner-record writer takes the same lock, so whichever comes first wins. A veto recorded after this check is a late veto and takes the existing late-veto route.

     The hook then writes `<queue_dir>/publish-proof/<invocation>-<attempt>.json` with ref, OID and verdict `green | suppressed_red | red | unknown`. Publication needs `green`; any other verdict makes the hook exit non-zero.
   - **Report.** A report needs a `green` proof for this invocation, ref and OID, plus an exact remote read equal to the OID, whether the report is written live or by recovery. Under the reporting lock the controller rechecks invocation, head, veto and holds, then appends `pushed` carrying the invocation and the execute attribution (model, issue, phase, checkout). Report consumers match on invocation when the field is present (`report.py:207–265`).
   - **Stopped or replaced session.** No `pushed` report is written. The outcome stays in the invocation's own receipt, `publish.jsonl`, and the board shows it.
3. **Recovery** at the next tick reads `publish.jsonl`, the proof file and the remote tip. `ls-remote` with exit 0 and no line means absent; a non-zero exit means unread.
   - **Green proof, remote equals the OID, no report:** recover the report once, with the rechecks.
   - **Intent without a green proof, remote equals the OID:** hold. This covers a foreign publisher of the same OID and a zero exit without proof.
   - **Ref absent or unchanged, no proof:** retry once with attempt+1, then hold.
   - **Ref moved to another OID:** hold.
   - **Remote unread:** wait one tick, then hold.
4. **Exit without result** (always on, hold only). This covers a supervised execute that exits 0 without a required completion result, or with a dirty tree. It gets one hold with the invocation, the heads and the dirty paths. Nothing is pushed.

### U3 · Tower, questions, next package, effort layer

1. **Active controller** (flag `autopilot.lease`; review R11).
   - The lease `<common>/process-tower/controller.json` holds harness, session, generation and expiry. It is changed by compare-and-replace on the generation under `controller.lock`.
   - Delivery carries the generation. The recipient's `tower.py ack <hold_id> <generation>` accepts only the current generation. A stale delivery is re-offered with the same id to the current holder, and the recipient deduplicates by id.
   - When armed, the channel resolves from the live lease, otherwise from the policy channel, otherwise the board. When disarmed, the lookup is unchanged (4049–4059).
2. **Cold start** (#567, flag `autopilot.cold_start`).
   - **Eligible:** a non-owner question that is unanswered with no live lease, whether or not it was acknowledged. An acknowledged but unanswered question past the `blocked` dwell limit is shown on the board as "acknowledged, unanswered" and becomes eligible.
   - **Turn claim.** Before it spawns, the controller appends a `turn {question_id, generation}` row under `controller.lock`. A second tick sees the claim and does not spawn. Each question gets one turn, a failed turn is retried once at the next tick, and then the question is held on the board.
   - **Owner questions.** Owner-only questions never enter this lifecycle and keep the existing late-veto route (`owner_questions.py:797–837`).
3. **Owner questions collected** (always on, rendering only). `owner_questions.py digest` renders the open owner questions of one umbrella, or of one tick, as one message.
4. **Next package** (flag `autopilot.next_package`; review R12).
   - **Candidates:** open issues with the readiness label (`autopilot.ready_label`, default `ready-for-agent`; setting it is the owner's approval act) that have no queue entry, record, open branch, merged work or open blocker.
   - **Capacity:** `autopilot.max_parallel` (new key, default 2).
   - **Claim:** through `_enqueue_start` (5810).
   - **At launch** under both locks, the controller rechecks the label, dependencies, active capacity and competing claims. A revoked, unreadable or over-capacity candidate is held and its entry dropped.
   - **Order:** inside an umbrella, parts go in `after=` order. Ties go to declaration order, then issue number.
5. **Umbrella order** (always on, only where declared). `umbrella-part` gains `after=<part>[,…]`, validated acyclic.
   - A part with unlanded predecessors is `waiting`, which has no dwell clock.
   - `check_range` (`umbrella.py:471ff`) refuses landing before the predecessors.
   - A dropped predecessor gives its dependents one owner-question hold.
6. **Cap roll in an umbrella** (armed with `autopilot.repair`). At a part's `rounds=` cap, the controller writes `umbrella-drop: <part> — round cap, rolls to next release` through the existing policy route, and no owner `DECISION` is written. Single-plan work keeps the owner round-cap question (`attest.py:523–542`).
7. **Umbrella integration is authoritative** (always on for umbrellas; review R6, refute F6).
   - **Closing part.** The landing boundary identifies the closing part from the pinned policy and the archive snapshot.
   - **Full run, no quiet skip.** For the closing part only, the quiet-range skip and bare `--apply` are not allowed. It must run one full suite: the configured `merge_suite`, the umbrella's pinned suite (`umbrella-suite: <cmd>` in the lead policy), or an explicit `--tests CMD`. Today's `--tests CMD` route therefore keeps working unchanged, with no configuration.
   - **Reuse.** A receipt is reused only for the configured suite with exact evidence.
   - **Integrity.** A red leaves the target unchanged, and the existing exact-target publication check stays (`finish.py:888–929`).
   - **Touched tests.** The run uses the shared certifying path with the U7.2 touched-test rule.
   - **Closing by drop.** If a drop closes the effort after all other parts have landed, the policy update is accepted, but the effort is reported closed only after the suite has run green on the integration target. A red there gets a hold.

### U4 · Watchdog (flags `autopilot.dwell`, `autopilot.budget`)

1. **Dwell limit.**
   - **Defaults:** `started` 4 h; `planned`, `pushed` and `review-pass` 2 h; `blocked` 2 h without a queued next step.
   - **Clock start:** the clock starts at the *first* report of the current head.
   - **Exempt:** no clock runs on owner waits or on umbrella `waiting`.
   - **Veto deadline:** the veto deadline keeps its own classification (`veto_hours`, `owner_questions.py:443–445`; proceeded records 658–663, 817–837).
2. **Budget per issue and per umbrella** (review R10, refute F8).
   - **Ledger and scope.** One controller clone (Git common dir), one ledger `<common>/process-budget.json`, one ledger lock for reservation and settlement. Limits come from project config; there is no template default.
   - **Admission.** Under the ledger lock, admission requires `spent + open reservations + per_start ≤ limit` for the issue and its umbrella. The reservation is keyed by the transition's `launch_id`, allocated before admission.
   - **Measurement per invocation.** Usage is filtered to the invocation's session (`_usage_events`, 2631ff), not the issue aggregate.
   - **Settlement** is idempotent per `launch_id`. It happens on positive termination evidence for the route:
     - supervised: the terminal receipt;
     - tmux: the existing pane-dead observation (4464–4493, 5044–5071);
     - a route without liveness: its end report.

     Unknown usage is charged once at `per_start`.
   - **Never launched.** A reservation with no `launched` row after its start returned is released.
   - **Launched, liveness unknown.** The reservation stays and the chain delivers a hold.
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

1. **Every reusable receipt binds the run that produced it** (review R14).

   | Receipt | Writer | Key (all must match, else miss) |
   |---|---|---|
   | merge/selected certificate | `certificate.py` (168–205) | merge evidence + `env` + `heal_policy` |
   | pre-push "proved" stamp | `pre_push.py` (592–607) | testing config + lane suffix + `env` + `heal_policy` |
   | train memo | `train._suite_key` (2611–2618) | `certificate.merge_evidence` + `evidence_hash` + `env` + `heal_policy` |
   | gate stamp | `gate_runner.py` (645–754) | its existing key + comparison base + route, versioned, explicit `result: green` |

   - **`env`** comes from the shared evidence constructor, built from the actual execution environment. It covers the interpreter path and version, the runner version, lockfile hashes and, on a scoped lane, the lane's executable identity. Unknown or old `env` is a miss.
   - **`heal_policy`** is the version of the touched-test rule (U7.2), so a heal from before this release is never reused.
   - **Before writing.** Attribution (U7.2) runs before any memo or certificate that can return green is written (`train.py:6731–6770, 7450–7487`).
2. **One duplicate removed: branch-push gates against review preflight** (review R4, refute F5; flag `checks.reuse_gates`).
   - Today a branch push runs the gates (`pre_push.py:625–634`), and the same-head review-bundle preflight runs them again (`make_review_bundle.py:164–177`).
   - Armed, both callers and `finish` (503–520) look up the gate runner's receipt by the effective gate contract: the key in the table above. The station is recorded as provenance only.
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
2. **Touched tests never heal** (always on). The first red is attributed before any heal, memo, certify or merge decision, in the shared certifying path. That path is used by the train (incl. quiet-load 7403–7427 and the FLAKY branch 7450–7487), by `finish` (837–852) and by U3.7.
   - A failed id in a touched file stays red.
   - If identities are unknown, the run stays red.
   - The whole-suite path writes ledger entries.
3. **Quarantine** (flag `train.quarantine`, needs the train module; review R5).
   - **Entries.** `<common>/process-quarantine.json`: test id, issue, expiry ≤ 14 days, and an author who is not the branch author.
   - **Scope.** Read on branch-push runs only.
   - **Verdicts.** Both paths carry one of four verdicts: `green | suppressed_red | red | unknown`. The local path returns an outcome object from `test_select.run`. The scoped path gets a distinct exit code from the remote command, which the hook maps to the verdict.
   - **When suppression applies.** Only when every failure is positively attributed to a quarantined id. Any other failure, or an unattributed one, is `red`.
   - **Proof.** `suppressed_red` writes no stamp, no certificate and no green publish proof. The hook's transport markers stay distinct from reusable proof (`pre_push.py:563–570, 800–828`).
   - **Where it is ignored.** The merge boundary, the train and the nightly ignore the list.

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
| AC-1 | Every exit of the top-level tick advances, is explicitly idle or completed, or holds once. The cases are: every `report.STATES` value; a corrupt report stream (repo-scope hold); an existing `launch_refusal` record; a damaged queue; `attempting` with and without a `launched` row; an owner-resume drop; a failed handoff step; ready-to-land on a minimal render. A repeated tick adds nothing, and a dry run writes nothing. | `tests/test_dispatch_chain_table.py::test_every_tick_exit_has_a_disposition` [R], `::test_snapshot_failure_holds_at_repo_scope` [R] |
| AC-2 | No repair for any of these: a decision, a veto, a stop, a steward hold, an infra refusal, or an unattested block. A stop that arrives with the record present, after `retired`, or after `offered` prevents the launch. A crash between `queued` and `retired`, and between `retired` and record removal, recovers to exactly one launch. | `…::test_repair_never_overrides_owner_stop_or_infra` [R], `tests/test_dispatch.py::test_stop_cancels_unlaunched_transition` [R], `::test_handoff_crash_recovery` [R] |
| AC-3 | Built from real attestation commits: a standing plan or code block (attestation and bookkeeping after the reviewed OID) queues its typed repair; an unpublished block does not. An interactive plan-review block is attested. At the plan cap and the code cap: single-plan work gets a hold plus an owner question, and an umbrella part rolls. A rebuild routes by task state. | `…::test_standing_block_queues_typed_repair` [R], `tests/test_umbrella.py::test_cap_rolls_part_without_owner_decision` [R] |
| AC-4 | Path `review-pass → offered → record retired → drop → train-fix` [R]. The explicit-stop variant does not repair. With budgets unset: `max_attempts` bounds changing signatures, and the same signature holds early. `env`, no-blame and batch-only conflict ride the next train. | `tests/test_dispatch_train_drop.py::test_offered_passenger_drop_repairs`, `::test_repair_allowance_bounds_changing_signatures` [R] |
| AC-5 | Armed: Tier 2 is redirected and a warm Tier 2 build is refused [R]. Tier-2-Light, Tier 3 and the flag-off case are unchanged [P]. | `tests/test_dispatch_chain_table.py::test_tier2_plan_review_dispatched`, `tests/test_dispatch.py::test_warm_tier2_refused_when_armed` |
| AC-6 | Through a real `git push`: (a) a controller-mode worker neither pushes nor reports; (b) a green proof plus an exact remote read gives one report with the invocation and attribution; (c) a stop or veto during the paused hook leaves the ref and the reports unchanged; (d) a crash after a green proof gives one recovered report and the next tick proceeds into review; (e) each of these holds: a hookless clone (legacy route at launch), a replaced hook, an already-current ref, a foreign same-OID push, a zero exit without proof, a moved ref, an unread remote, and a `suppressed_red` verdict; (f) a same-second replacement before reporting gets no `pushed`. | `tests/test_dispatch_codex.py::test_execute_publication_*` [R] |
| AC-7 | Exit 0 without a required result, or with a dirty tree, gives one hold [R]; routes that need no result are unchanged [P]. | `tests/test_dispatch_codex.py::test_exit_without_result_holds_once` |
| AC-8 | Dwell never fires on an owner wait or on `waiting`, and fires once on a stale `started`; a restart does not reset it [R]. | `tests/test_dispatch_watchdog.py::test_dwell_*` (new) |
| AC-9 | Two concurrent starts cannot both pass the last slot. A second phase waits while one is unsettled. Settlement happens through a real unsupervised tmux exit, after which the successor is admitted. A crash before spawn releases the reservation. Two phases are charged their own usage, not the issue aggregate twice. With no budget set, nothing changes [P]. | `tests/test_dispatch_watchdog.py::test_budget_*` [R] |
| AC-10 | Lease: CAS refuses a stale generation. A stale delivery is re-offered with the same id and deduplicated. A handover moves un-acked items. Disarmed, `tests/test_dispatch.py::test_the_policy_decision_channel_reaches_the_prompt` is unchanged [P]. Cold start: a turn claim stops a double spawn between two ticks; an acknowledged but unanswered question becomes eligible after dwell; owner-only questions never qualify. | `tests/test_dispatch_tower.py` (new) [R] |
| AC-11 | Next package: only eligible issues are taken. A label withdrawn while the issue is queued is held at launch. Capacity is rechecked at launch. Ties follow declaration order. | `tests/test_dispatch_enqueue.py::test_next_package_*` [R] |
| AC-12 | Umbrella: a cyclic `after=` is refused, a landing before a predecessor is refused, and a dropped predecessor gives one hold. The closing part on a quiet range or bare `--apply` must run a full suite. With no `merge_suite`, `--tests CMD` still lands. A red, a moved target, or a touched test that fails and then passes leaves the target and the certificate store unchanged. A drop that closes the effort reports closed only after a green integration run. | `tests/test_umbrella.py::test_after_order_*` [R], `tests/test_finish.py::test_closing_part_integration_*` [R] |
| AC-13 | Armed parity: the delta is recorded alike for Codex and Claude, and the bundle and obligations stay full [R]. A `codex` cell review is supervised, and the attest note is asserted [R]. | `tests/test_dispatch_codex.py::test_review_delta_navigation`, `tests/test_dispatch_harness.py::test_codex_cell_supervised` |
| AC-14 | Each receipt in the U6.1 table misses on an unknown or old `env`, a changed lane executable, or an old `heal_policy` [R]. Gate reuse: a branch push followed by a same-head review preflight runs the gates once [R]. It reruns on a red, malformed or old stamp, a changed base or route, a changed gitignored local gate script, or a `.process-work/`-only edit that turns a gate red [P/R]. | `tests/test_certificate.py::test_env_and_heal_policy_in_key`, `tests/test_local_gates.py::test_reuse_*`, `tests/test_pre_push_reuse.py::test_gate_lookup_on_exact_sha` |
| AC-15 | Adaptive: from a mixed-size history, k rises by one after a green round and halves after an attributed red; overflow boards first next time; invalid `max_aboard` is refused [R]. Touched tests never heal on any path, `finish` included, and the train memo is written only after attribution [R]. Quarantine with both flags armed, locally and scoped: suppression plus a separate real red is `red`; `suppressed_red` writes no stamp, certificate or publish proof; an exact-head push after expiry gates [R]. | `tests/test_train.py::test_adaptive_*`, `tests/test_flakes.py::test_touched_never_heals_*`, `tests/test_pre_push.py::test_quarantine_*` |
| AC-16 | `fix_check`, with harness parity off: it flags a dropped AC in a plan fix [R]. It accepts a moved id, a struck id, `sites: none` and an ordinary Markdown list edit [P]. Signals never block. | `tests/test_fix_check.py::test_a_dropped_criterion_in_a_plan_fix_is_a_finding`, `::test_the_review_start_holds_an_armed_plan_fix_that_drops_a_criterion`, `::test_moved_struck_listed_and_replanned_ids_are_accepted`, `::test_signals_never_block` [no-base: module absent at base] |
| AC-17 | `ac_base`: a body failure at base plus a pass at candidate is accepted. Collection, setup, overlay import failure, missing, skip and an ambiguous identity are unknown. A base pass is flagged. Dirty bytes are never measured; a symlink and a product file are refused; changed support files are carried. All three proof formats resolve. Plan admission accepts a test that does not exist yet. The rule files do not grow in words. | `tests/test_ac_base.py::test_a_body_assertion_at_base_and_a_pass_at_the_candidate_is_accepted`, `::test_collection_import_skip_ambiguous_missing_and_setup_are_unknown`, `::test_a_base_pass_is_flagged`, `::test_dirty_bytes_are_never_measured`, `::test_a_symlink_in_the_copy_is_refused`, `::test_all_three_proof_formats_resolve_alike`, `tests/test_phase_rules.py::test_u8_the_plan_quality_questions_stand_and_the_rule_does_not_grow` [no-base: module absent at base] |
| AC-18 | Anchors: the grammar, the base taken from the `Base:` line, the out-of-section case, and a missing base as a signal. Open owner and non-owner decisions stop `planned`. `consumers.py`: aliased imports, re-exports, "no block" vs zero hits, and undeclared Git renames in the bundle. | `tests/test_plan_structure.py::test_plan_facts_anchors_read_the_base_line_and_their_range_endpoints`, `::test_plan_facts_an_anchor_outside_current_state_is_not_read`, `::test_plan_facts_a_missing_base_is_a_signal_and_an_unknown_base_fails`, `::test_plan_facts_an_open_decision_stops_planned`, `tests/test_consumers.py::test_python_definition_aliased_import_and_call_and_reexport_are_found`, `::test_js_reexport_and_aliased_import_are_found`, `::test_no_block_is_said_apart_from_an_empty_block_and_from_zero_hits`, `::test_undeclared_renames_deletions_and_removed_exports_are_advisory` [no-base: module absent at base] |
| AC-19 | Shapes. **Flags off** (minimal render without hook, train or telemetry; stock render; an existing umbrella with no `merge_suite`; each with a live legacy invocation): decisions equal the base's, except the listed always-on deltas, each with its expected outcome. **Flags on**, per render, only for flags whose prerequisites the render has: one work item from plan to ready-to-land and through `finish`, plus an open decision and a failed fix proof that visibly hold their queues. | `tests/test_autopilot_shapes.py::test_flags_off_upgrade`, `::test_flags_on_per_render` (new) [R] |
| AC-20 | `author_models` ignores review rows [R]. `reviewer-unavailable` parses through the shared skip grammar, binds to work, phase and artifact, and passes Tier 2 only with a later cross-model pass [R]. Every U9 measure computes on a fixture, appears in no exit code, and reads only core files. | `tests/test_attest_evidence.py`, `tests/test_check_review.py`, `tests/test_telemetry.py` |

The release preflight runs the default, all-modules and copilot renders with their gates, plus `copier update` from the previous tag.

## Tasks, in order (umbrella parts; each runs only the tests its ACs name, plus `tests/test_core_docs.py`)

**Group A (released now; at most two implementers at once, on disjoint files):**
- [x] **A1 · U8 + phase-aware lookup** (AC-16–AC-18 with the round-4 amendments).
  - New files `fix_check.py`, `ac_base.py`, `consumers.py`.
  - `_standing_review(phase)`; `check_plan_structure.py`; the rule files; the repair-to-review hook; `make_review_bundle.py`.
  - The maintainer route in `MAINTAINING.md` and `tools/` runs the checks as blocking on dev-process's own plans.
- [ ] **A2 · Visibility and dwell** (AC-1 without the transition cases, AC-5, AC-7, AC-8).
  - `dispatch.py`: `deliver_hold`, the board in `tower.py`, the exit dispositions of the top-level tick, U2.4 exit hold, U4.1 dwell, U1.6 Tier 2 (flag `autopilot.tier2_review`).
- [x] **A3 · Harness parity and attest fixes** (AC-13, AC-20 first half).
  - U5 (flag `autopilot.harness_parity`); U1.7/U1.8 (flag `checks.attest_fixes`).
  - Needs A1's phase-aware lookup.
  - As built: `autopilot.harness_parity` is read from the base model policy with its local overlay (`dispatch._harness_parity`, never a harness variant); `checks.attest_fixes` is `plan_quality.attest_fixes` in `plan-structure.local.json`, read at the integration target like A1's checks. U5.4 already held on the base (an own-settings run records `grants: "own-settings"` and is stopped after the grace period); a [P] test pins it. U5.3: the template policy files keep `medium`.
  - U5.3 maintainer setting: the maintainer's own code and plan review runs of dev-process use `high` effort (Codex: `-c model_reasoning_effort="high"`), set in the maintainer's review path, not in a tracked policy file; the rendered policies keep `medium`.
  - U5.3 migration recommendation (release notes): downstream projects are recommended to set `"effort_defaults": {"review": "high", "plan_review": "high"}` in their `docs/process/model-policy.local.json` (each harness variant's local file where one is used); rendered policies stay `medium`, so nothing changes until a project opts in.
  - Code review r1 fixes: the `reviewer-unavailable` line is no kind of the shared skip grammar (`SKIP_KINDS`, `records_only` and the Spec Kit coverage gate stay the base's with every flag off). It has its own grammar (`work=` and `head=` required), is read only from journal records (a shard committed or carried) and only when `attest_fixes` is armed; a plan carrying it changes the plan as on the base,. It clears a single-family pass only beside a later cross-model REVIEW pass of the same work and phase at the attested tier or higher on the same base and head (later: a later line of the same shard file, or a shard of a later day). Armed, every local review cell whose command is `codex` is supervised, a queued second lens included; a lens bound to another harness is refused, naming the mismatch. The delta's `since` is dropped when the worktree head moved between the choice and the sync.
  - Code review r2 fixes: the companion pass is an attest block — a REVIEW pass at the shared independence floor (`independence_problems`) with its `FAMILY relation=cross` line (an owner's exception writes none, so it never qualifies); its keys are the resolved work (a code slug such as `release-plan` keeps its own). `form.py skip --kind reviewer-unavailable --head <oid>` is the writer: armed only, it appends the complete line to today's journal shard (`attest._journal_target`), never the plan. `compact_journal.py` keeps the line like a REVIEW record; order is read from the shard each archive section names. Under armed parity a base-policy `codex` plan-review cell with two due plans is refused with the exit that resolves differently (parity off in the local policy for that start, or a non-codex cell; `start` has no plan selector). A report row's `phase` counts only as a recognized string.
- [ ] **A4 · Umbrella order, digest, adaptive train, shadow** (AC-12 order cases, AC-15 adaptive cases, AC-20 second half).
  - U3.3, U3.5, U3.6 (flag `umbrella.cap_roll`), U7.1, U9.

**Group B (spike first):**
- [ ] **B0 · Spikes**, throwaway, each with its invariant test:
  - S1 handoff, stop and launch (I1, I2);
  - S2 controller publication (I3);
  - S3 receipts, touched tests and quarantine (I4);
  - S4 closing integration (I5).
- [ ] **B1 · Rewrite the Group B sections** from the spikes' findings and the open round-4 findings. Then one plan round on the changed text only.
- [ ] **B2 to B5 · Implement Group B** per the rewritten sections: U1.2/U1.4 with U3.1/U3.2/U3.4/U4.2; U2.1–U2.3; U3.7; U6 with U7.2/U7.3.

**Package:**
- [ ] **T9 · Shapes and package** (AC-19).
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

Flags arm one at a time per project with a 14-day window; rollback is unsetting. On dev-process's own maintainer route, the `checks.*` plan-quality flags are on from this release.

**Order** (checks before the automation that consumes them):
1. `autopilot.dwell`
2. `checks.plan_facts`, `checks.fix_check`, `checks.ac_base`
3. `checks.attest_fixes`, `autopilot.tier2_review`, `umbrella.cap_roll`
4. `autopilot.harness_parity`
5. `train.adaptive`
6. **Group B flags**, ordered after the spikes:
   - `autopilot.repair`
   - `autopilot.budget`
   - `autopilot.execute_publish`
   - `autopilot.lease`
   - `autopilot.cold_start`
   - `autopilot.next_package`
   - `umbrella.authoritative_integration`
   - `checks.receipt_binding`
   - `checks.reuse_gates`
   - `train.touched_never_heal`
   - `train.quarantine`

## Risks

- **A repair loops.** It is bounded by the unchanged caps, the per-work-item allowance, the per-signature bound, dwell and budget.
- **Controller push.** A publisher is chosen only with the process hook in place. The hook writes an invocation-bound green proof after a final full revocation check. A report needs that proof plus an exact remote read.
- **Over-blocking checks.** `fix_check` blocks only on dropped ids and red named tests, and honours the declared exceptions. `ac_base` has `[no-base]` and an "unknown" outcome. Everything starts in shadow.
- **Scope.** Nine parts. The cut rule applies.

## Cut rule

Every part is owner scope. A part that leaks in code review twice is brought to the owner with a recommendation to roll it. The lead's own discretionary pieces may be cut without asking:
1. U3.3 digest grouping across ticks.
2. U8.4 language extensions beyond Python and JS/TS.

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
