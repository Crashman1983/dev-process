# Autopilot · every state has a next step, checks run once, plans fail early

Release plan · 2026-12-17 · status: **plan only**. No implementation, model run or release is authorized by this document. Base: main at the previous release's tag (`0c8961fc`). Tier 3, because it changes dispatch, attestation, train and gate code.

Route per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung):
- Codex plan review in a fresh session, at most 2 rounds; the owner allowed a third round (Decisions).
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

**Chain.** `CHAIN_ROWS` is at `dispatch.py:7335–7368`. The first match wins (`_chain_select`, 7388–7415). The catch-all `Row("default", …, "steward", "steward", "judge_hold")` is at 7367. `judge_hold` (7516–7522) returns an empty `Hold` except for some `unknown` diagnostics; nothing is persisted. Chain-tail refusals (7859–7871, 7966–7975) and queue errors only print. Holds are visible only in the read-only `controller_view` (8118ff). `autopilot()` (7285–7309) runs `TICK_STEPS` (7277–7282) under `_ChainLock` (7099–7102).

**Silent ends today:**
- **Plan-review block and code-review block:** the review writes `blocked` (4918–4919) → `default`.
- **Rejected handoff:** `_emit_once_blocked` (7217–7246) → `default`.
- **Train drop:** `train.py:7005–7019` writes a `blocked` report → `default`, or nothing if the session was already stopped [inferred].
- **Worker without report:** `no-report` (7348), silent.
- **Worker exit 0 without result and with a dirty tree:** the supervisor reports `completed` (`_dispatch_codex.py:620–621`). `terminal.json` holds `dirty_at_exit` and `readable_envelope` (633–639), but no reader uses them for execute (#570).
- **REPLAN rebuild and conflict with main:** both reach `execute.pushed` and hold on stderr through `judge_pushed` (7667–7673).

**Plan review by tier.** `_chain_plan_review_tier` (7917–7932) prints a message and returns `None` for Tier 2, so the work stalls. It sets `redirect` for Tier 3, which leads to `Advance(phase="review", plan_review=True)` (7961–7962). `start()` has no tier floor for plan reviews (3819–3839). The plan-review cell falls back through `cell_for` (531–536).

**Execute handoff.** The controller pushes only after review handoffs: `_autopilot_review_handoffs` skips `phase != "review"` (7165). Execute workers push and report themselves (#556).

**Tower and decisions.** A worker writes `DECISION NEEDED` and `report.py blocked --class decision`. `decision_channel` is static per policy (4049–4059); a configured channel reaches the prompt today (`tests/test_dispatch.py::test_the_policy_decision_channel_reaches_the_prompt`). The code has no active-controller concept and no cold start (#566, #567). `tower.py wait` (2731–2775) only wakes a caller that already runs.

**Next package.** Nothing picks the next approved issue (#568). The queue is filled only by `start`/`queue add` and the chain's own advance.

**Umbrella.** `umbrella.py` `Part` (37–57) has issue, branch, plan, owns, rounds and state. It has no landing order or dependency (`check_range` 471ff checks ownership only). A part lands through `finish --apply --tests`, `--apply --tests CMD`, or a bare `--apply` on a quiet range; `finish` skips the suite on a quiet range even with `--tests` (`finish.py:793–803`). There is no separate integration run (`docs/process/umbrella.md:87–92`).

**Owner waits.** The veto window is `veto_hours` (`owner_questions.py:443–445`) and the proceeded-record writer (658–663, 817–835). LIVE-ACCEPT is evidence only (`ui_evidence.py:1627ff`). No owner wait times out, and none may.

**Cost and time.** Token usage per issue is `issue_token_usage` (2616) and `_usage_events` (2631ff). Recorded costs are the `COST work=` lines that `finish.py:977–1054` writes, read by `process_kpis.recorded_costs` (298ff). There is no budget anywhere.

**Receipts.**
- **Certificate key:** `certificate.py` keys certificates by evidence tree plus evidence hash: suite, scope, lane and selection (168, 197, 410, 670). The local toolchain is not in the key [inferred].
- **Stamps:** `pre_push.py:599–607` and `train._suite_key` (2611) build their own digests from the same parts.
- **What already reads receipts:**
  - `finish` reads certificates (819–825).
  - The bundle preflight runs gates only (`make_review_bundle.py:164`).
  - The nightly never reads (`test_select.py:2144`).

**Train.** `departure()` (`train.py:1518–1541`) boards every eligible branch. There is no maximum and no adaptive size.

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
- `observe_events.append` (`observe_events.py:34`).

**Harness parity.**
- **#476:** done for supervised Codex and agy (`dispatch.py:602–609, 4883, 7158`). Remaining: a `codex exec` command in a Claude-policy cell without `harness` is unsupervised (3915, 4056, 4083).
- **#477:** AC-1 to AC-3 are done (167–168, 360–376, 3856–3888). Review effort defaults are `medium` (`docs/process/model-policy.codex.json:8`, `model-policy.antigravity.json:9–10`, `model-policy.json.jinja:10–11`).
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

## Design

Each behaviour-changing mechanism has a flag in project config (`autopilot.*`, `checks.*`, `train.*`), off by default. The always-on deltas are listed one by one in Activation order with their expected upgrade outcome; with every flag off, all other decisions are the base's (AC-19).

Three shared contracts recur below:
- **Transition record.** `<queue_dir>/transitions.jsonl`, written under the branch lock (`_review_slot_lock`, `dispatch.py:5436`). Each row is `{id, source_invocation, kind, state}` with `state ∈ queued | retired | cancelled | launched`. A row is appended, never rewritten.
- **Hold.** `hold_id` = digest of (scope, reason, input stamp). Scope is a record, an invocation, or `repo:<source>` when no record is readable. Holds go to `<queue_dir>/holds.jsonl`.
- **Acknowledgement.** A recipient acknowledges with `tower.py ack <hold_id>`, which is idempotent. A hold without an ack is re-offered with the same id; the board shows every open hold regardless.

### U1 · Chain: no silent end, bounded repair (flag `autopilot.repair`; holds always on)

1. **Every exit of a tick has a disposition.** `deliver_hold(scope, reason, detail)` is the only way a tick ends without advancing. Its sources:
   - **Snapshot failures** before row selection: an unreadable report stream (`report.py:388–391`), record or queue scan. These use the scope `repo:<source>`, so they are delivered without a readable session record (refute F8).
   - **Row judges:** a judge's `Hold`. The default row adds `reason=unmatched` with the record state.
   - **Chain-tail refusals:** `_chain_plan_gates`, `_chain_worktree_clean`, queue errors (`dispatch.py:7859–7871, 7966–7975, 8010–8078`).
   - **Owner-effect tail outcomes:** an owner-answer enqueue failure (`owner_questions.py:1733–1744`) and every other `None`-valued effect return.
   - **Launch refusals** in drain.
   - **Queue recovery:** an entry left `attempting` (`dispatch.py:6077`) with no matching live invocation. It returns to `pending` once if its source transition is still `retired`; otherwise it is held.

   Delivery details:
   - A repeated tick with the same inputs adds nothing, because the hold id is unchanged.
   - A hold closes when its input stamp changes, the record is stopped, or a later hold supersedes it.
   - Recipient: the lease holder if `autopilot.lease` is armed, else the policy `decision_channel`, else the board.
   - Dry run prints the holds it would deliver and writes nothing.
2. **Successor launch is fenced by the transition record** (review F1, refute F3).
   - An advance appends `queued` for its successor, then retires the source under the same branch lock: the record goes and a `retired` row is written.
   - The queue entry is launchable only when its transition has a `retired` row for the exact source invocation and no `cancelled` row.
   - `dispatch stop` appends `cancelled` for the record's invocation under the same lock before it removes the record.
   - Crash cases:
     - **Before retirement:** the source record still exists. The next tick repeats the advance, which finds the identical `queued` row and only retires.
     - **After retirement:** the entry is launchable.
     - **After a stop:** the entry is refused with a hold naming the stop.
   - The owner-answer path keeps its separate pin and recheck (`dispatch.py:6111–6137`).
3. **Priority before any repair.** These states match first and are never repaired:
   - stop, `cancelled`, or a steward/operator hold;
   - an unresolved or unreadable owner question or veto (7340–7347);
   - `blocked --class decision`;
   - an infra refusal (`autopilot-failed.marker`, 7217–7246).

   The same predicates are rechecked under the branch lock immediately before launch.
4. **Repair rows** (armed by `autopilot.repair`). Each needs a verified trigger:

   | Row | Verified trigger | Action |
   |---|---|---|
   | `review.plan.blocked` | an attested `REVIEW work=<id>-plan … verdict=block` line for the current plan head | plan revision `{kind: plan-fix, review_line, head}`; fresh session from round 2; `PLAN_ROUND_CAP` (`check_review.py:2399`) |
   | `review.blocked` | an attested code `REVIEW … verdict=block` for the current head | execute `{kind: code-fix, review_line, head}` on the repair path (2238–2248); fresh session from round 2; at `ROUND_CAP`, single-plan work gets a hold plus the existing owner round-cap question and an umbrella part rolls (U3.6) |
   | `train.dropped` | an unconsumed **typed drop receipt** (below) whose passenger OID equals the branch tip, with the record live and not `cancelled` | execute `{kind: train-fix, receipt, head}` |
   | conflict / rebuild | `judge_pushed` after its origin and task checks (7653–7674) | conflict: `{kind: rebase, head}`; rebuild: queue the plan review |

   - **Typed drop receipt** (review F5). Where the train drops a passenger (`train.py:7005–7019`), it appends to `<common>/process-drops.jsonl`: passenger branch, passenger OID, cause (`red` with failed ids, `conflict` with paths, `env`), and train round id. The prose report stays as it is.
     - A receipt is consumed once. Consumption is a `consumed` row keyed by the receipt id.
     - A drop for a stopped or retired passenger is not repaired; it is shown on the board.
     - A `conflict` cause is repaired only if the conflict reproduces against the current integration target (`git merge-tree`). A batch-only conflict keeps the existing route: the passenger rides the next train.
   - **Queue intent.** The queue entry carries the typed intent, and the dispatched prompt reads it. The plan prompt gains the fix-report branch it lacks today (2204–2207).
   - **Repair bounds** (shipped with the rows; review F5, refute F5). Both bounds are kept in `<queue_dir>/repairs.jsonl` across successor heads:
     - **Per work item:** a finite allowance of automatic train-fix and rebase repairs, `autopilot.repair.max_attempts` (default 3), independent of signatures and of review rounds. When it is used up, the chain delivers a hold.
     - **Per signature:** a second repair for the same normalised signature (red ids or conflict paths) delivers a hold early.

     Review-round counting is unchanged.
5. **Ready to land** (review F4). After a review pass on a route with no train, or for an umbrella part, the chain delivers a `ready-to-land` hold naming the exact `finish` command. Landing stays a lead act. Projects with a train keep boarding.
6. **Tier 2 plan review dispatched** (armed with `autopilot.repair`).
   - `_chain_plan_review_tier` (7917–7932) redirects Tier 2 to the dispatched plan review, as it does for Tier 3.
   - Armed, a warm `--phase build` for a Tier 2 plan that is not Tier-2-Light is refused with "run the plan phase". Tier-2-Light keeps warm build. Flag off keeps today's warm prompt (2208–2223).
7. **#563** (always on). `author_models` ignores review and plan-review rows. `relation()` already says `unknown` for an empty set (`attest_evidence.py:438–469`).
8. **#538** (always on, attest). A journal skip `skipped review … reviewer-unavailable` is read like the replan and class-test skips (`attest_evidence.py:686–689`). At Tier 2 it is accepted only together with a later cross-model pass on the same head.

### U2 · Execute publication and worker exit (#556, #570; flag `autopilot.execute_publish`)

1. **One publisher per invocation, chosen at launch.**
   - Armed, for eligible local supervised execute runs (not quick, not warm), the launch records `publisher=controller`. The prompt then tells the worker to commit, write a completion result and exit. The worker neither pushes nor reports.
     - The completion result follows the review result schema: invocation, exit commit and result digest.
     - `execute.md.jinja` gets a launch-mode branch, so the command text and the prompt agree (review F3).
   - Every other route keeps its current contract (2208–2248) and needs no completion result.
2. **Controller publication** (`_autopilot_execute_handoffs`, a `TICK_STEPS` sibling of the review handoffs at 7158). It runs in three separate steps (refute F1, F2):
   - **Preconditions.** The supervisor's terminal receipt is ended, successful and bound to the invocation. The result digest, exit head and exit cleanliness all match (`terminal.json`, `_dispatch_codex.py:620–639`). The head is ahead of base.
   - **Transport.** Under the branch lock, the controller rechecks stop, `cancelled`, veto and holds. It appends `intent {invocation, oid}` to `<queue_dir>/publish.jsonl` and releases the lock. It then pushes the exact OID through `publish_guard.push_argv` with the sanitized push environment, which carries `PROCESS_PUBLISH_INVOCATION`.
     - The pre-push hook stays the certification boundary.
     - As its last step after green, the hook takes the branch lock and checks that the invocation is not `cancelled` or stopped. If it is, the hook exits non-zero, and the remote ref and report stream stay unchanged.
     - After the transport, the controller appends `outcome {git_exit, hook: green|red}`.
   - **Report.** Under the reporting lock it rechecks invocation, head, veto and holds, then appends `pushed` bound to the invocation. The report is deduplicated by invocation.
   - **Stop timing.** A stop that lands before the hook's final check prevents the transport. A stop after it lets the push complete. The report is still written, because the ref moved, but the `cancelled` row keeps the chain from launching a successor.
3. **Recovery** at the next tick (review F2, refute F2). It reads `publish.jsonl` and the remote tip and distinguishes these cases:
   - **outcome `git_exit=0`, remote tip equals the OID, no report:** append the report once under the reporting lock, after the same rechecks. The recovered report drives a normal tick into review.
   - **intent with no outcome, remote tip equals the OID:** certification is unproven, so the chain delivers a hold and does not report.
   - **ref absent:** retry once, then hold.
   - **ref moved to another OID:** hold.
   - **remote unreadable:** wait one tick, then hold.
   - **another publisher pushed the same OID:** this case has no `outcome` row, so it holds.
4. **Exit without result** (always on, hold only). A supervised execute that exits 0 and has no readable completion result, where the route requires one, or that leaves a dirty tree gets one hold. The hold is bound to the invocation, start head, exit head and dirty paths. Nothing is committed, certified or pushed.

### U3 · Tower, questions, next package, effort layer

1. **Active controller** (flag `autopilot.lease`; review F8).
   - The lease `<common>/process-tower/controller.json` holds harness, session, generation and expiry.
   - Claim, renewal and handover are a compare-and-replace on the generation under `controller.lock`. A stale generation can neither renew nor deliver.
   - Armed, the `decision_channel` resolves from the live lease. With no live lease, it uses the policy channel, then the board. Disarmed, policy lookup is unchanged (4049–4059).
   - Delivery is idempotent by `hold_id` and question id. After a crash between acceptance and ack, the item is re-offered with the same id and the recipient deduplicates. A handover moves un-acked items to the new holder.
2. **Cold start** (#567, flag `autopilot.cold_start`, per host).
   - Trigger: an eligible non-owner question is unanswered and has no ack, and no live lease exists. Acceptance by the policy channel or the board does not count as an answer.
   - Action: one configured Tower turn (`tower.cold_start.command`), which claims the lease first. There is one turn per question id. A failed turn is retried once at the next tick, then held on the board.
   - Owner-only questions stay on the owner route.
3. **Owner questions collected** (always on, rendering only). `owner_questions.py digest` renders all open owner questions of one umbrella, or one tick, as one message. Each keeps its recommendation and veto window.
4. **Next package** (flag `autopilot.next_package`).
   - Candidates are open issues with the readiness label (`autopilot.ready_label`, default `ready-for-agent`; setting it is the owner's approval act). A candidate has no queue entry, record, open branch or merged work, and no open blockers.
   - Capacity is `autopilot.max_parallel` (a new key, default 2).
   - The controller claims a candidate through the tagged queue path (`_enqueue_start`, 5810) under the queue lock, then starts its plan phase. Inside an umbrella it takes the next part in `after=` order.
   - A refused candidate is held and skipped.
5. **Umbrella order** (always on, only for umbrellas that declare it). `umbrella-part` gains `after=<part>[,…]`, which is validated acyclic.
   - **Waiting.** A part with unlanded predecessors is `waiting`: it has its own row and no dwell clock.
   - **Landing order.** `check_range` (`umbrella.py:471ff`) refuses a landing before its predecessors, including a manual `finish`.
   - **Dropped predecessor.** Its dependents get one hold with an owner question: roll the dependents too (recommended), or drop the dependency.
6. **Cap roll in an umbrella** (armed with `autopilot.repair`). At a part's `rounds=` cap, the lead branch gets `umbrella-drop: <part> — round cap, rolls to next release` through the existing policy route, and the owner is informed. No owner `DECISION` line is written. Single-plan work keeps the owner round-cap question (`attest.py:523–542`).
7. **Umbrella integration is authoritative** (always on for umbrellas; review F6, refute F7; moved here from U6).
   - The landing boundary identifies the closing part from the pinned policy and the archive snapshot: the part after which no part is open.
   - On every apply path, including a bare `--apply` and a quiet range, the closing part requires one of two proofs: a run of the configured integration suite on the combined tree before publication, or an exact full integration receipt. A red leaves the target unchanged.
   - That run uses the shared certifying path with the U7.2 touched-test rule, so a test the range touches never heals there.
   - A moved target invalidates the proof.

### U4 · Watchdog (flags `autopilot.dwell`, `autopilot.budget`)

1. **Dwell limit.**
   - A config table holds the limits. Defaults are general practice: `started` 4 h; `planned`, `pushed` and `review-pass` 2 h; `blocked` 2 h without a queued next step.
   - `watch_dwell` measures from the *first* report of the current head, so a restart does not reset the clock. Past the limit it delivers a hold with `reason=dwell`.
   - It never runs on an owner wait: an open owner question, a veto window, a pending LIVE-ACCEPT, an owner round-cap question, or umbrella `waiting`.
   - The veto window keeps its own clock: `veto_hours` (`owner_questions.py:443–445`) and the proceeded-record writer (658–663, 817–835).
2. **Budget per issue and per umbrella** (review F9, refute F6).
   - **Scope.** A budget covers one controller clone (its Git common dir). Limits come from project config, with no template default.
   - **Ledger.** One locked ledger, `<common>/process-budget.json`, serves both admission and settlement.
   - **Admission.** Under the start lock, admission requires `spent + open reservations + per_start ≤ limit` for the issue and for its umbrella.
   - **Settlement.** It is idempotent per invocation, runs once the supervisor confirms termination, and replaces the reservation with the measured usage (`issue_token_usage`, 2616; plus wall time). Unknown usage is charged once at `per_start`.
     - A live or unreadable invocation stays reserved.
     - No reservation expires by time alone.
   - **Concurrency.** No harness enforces a per-phase token cap, so a budget scope allows **one unsettled phase at a time**. The stated bound is therefore "overrun ≤ one phase". With no budget set, nothing is serialised.
   - At the limit, the next start is held with `reason=budget`. Raising a budget is the owner's call.
3. **Zero idle model calls** (always on, observation only). Each tick appends rows run, model calls started and holds to the core file `<queue_dir>/ticks.jsonl`. A tick without a state change that started a model call is a finding.

### U5 · Harness parity (flag `autopilot.harness_parity`, except U5.3)

1. **#565.** `prepare_review` gains `since`. The dispatcher takes it from the previous blocking review of the same work and phase: `_standing_review` (6955) gains a `phase` argument for plan work (review F11), and `_review.blocking_report` (4032). The choice is recorded in `rec["delta"]`. It falls back to a full bundle when lineage is missing or gate code changed. `prompt_for` passes the same choice to Claude, agy and Copilot.
2. **#476.** A `codex` command word in a local review cell is supervised like the Codex harness (3915, 4130, 4410). The test at `tests/test_dispatch.py:1508` changes under the flag, and a test asserts the `; attest:` note.
3. **#477** (policy default, migration-noted). Review and plan-review effort defaults become `high` in the three policy files. A project keeps `medium` through `*.local.json`.
4. **#491.** Own-settings agy runs stop after the grace period, like granted runs (5261).

### U6 · Check once, read the receipt

1. **Toolchain in the test key** (always on). `env=` holds the interpreter version, runner version and lockfile hashes. It is built by the shared evidence constructor from the actual execution environment and added to the evidence in `certificate.py`, in `pre_push`'s "proved" part (599) and in `train._suite_key` (2611). Old evidence without `env=` counts as missing, so the first run after an upgrade reruns once. Receipt kinds and scopes stay distinct.
2. **Gate reuse** (flag `checks.reuse_gates`; review F10, refute F4).
   - Reuse lives inside `gate_runner`, after its existing eligibility checks: exact HEAD, active commands, local gate scripts and configuration, refs and modes (`gate_runner.py:645–754`).
   - The stamp becomes versioned. It must carry an explicit affirmative result, and its key gains the comparison base, the route and the station.
   - A malformed, old, red or unknown stamp is a miss.
   - The bundle preflight (`make_review_bundle.py:164`) and `finish` (503–520) call the runner instead of deciding reuse themselves.
3. **Nightly** unchanged.

### U7 · Train and test outcomes

1. **Adaptive size** (flag `train.adaptive`).
   - Applied at the batched boarding selection: `max_aboard = k` passengers in boarding order, and the rest ride the next train. The armed single-passenger route (`train.py:5294–5360`) is unchanged.
   - p = first-run green rounds ÷ rounds over the last 20 rounds in `phases.jsonl`. Rounds red for environment, lane, load, disk or base reasons are excluded.
   - k:
     - no eligible history → today's behaviour;
     - p = 1 → `train.max_aboard`;
     - p = 0 → 1;
     - otherwise clamp(floor(ln 0.5 / ln p), 1, `train.max_aboard`).
   - The departure threshold uses min(`min_candidates`, k).
2. **Touched tests never heal** (always on; it removes a false green). The first red is attributed before any heal, certify or merge decision in the shared certifying path. That path is used by the train (including the quiet-load path, 7403–7427, and the whole-suite FLAKY branch, 7450–7487), by `finish` (837–852), and by the U3.7 integration run.
   - A failed id in a file the range touches stays red.
   - If failure identities cannot be established, the run stays red.
   - The whole-suite path writes ledger entries.
3. **Quarantine** (flag `train.quarantine`; review F10).
   - Entries live in `<common>/process-quarantine.json`: test id, issue, an expiry of at most 14 days, and an author who is not the branch author.
   - They are read on branch-push runs only.
   - `test_select.run` returns an explicit outcome object, `suppressed_red`, through both the local and the scoped path, before any reusable proof writer runs.
   - Such a run writes no stamp and no certificate. The hook's transport markers stay distinct from green proof (`pre_push.py:563–570, 800–828`).
   - The merge boundary, the train and the nightly ignore the list.

### U8 · Plan quality at the source

1. **Fix discipline.**
   - **Repair rule** (always on). `rules/phase-repair.md` keeps every existing duty and phrases the duties as questions. It adds three:
     - a reproducing red test before the change;
     - a search for the same failure class, with the command and its hits;
     - whether the ACs and tasks still stand.

     The file may not grow in words.
   - **`fix_check.py`** (new; shadow always, armed by `checks.fix_check`; review F11). It is bound to the exact blocked artifact through the phase-specific review record (the `-plan` record for plan fixes, via U5.1's `phase` argument). It runs after a fix and in `make_review_bundle --since`.
     - (a) **Dropped ids.** An AC id or task id present at the blocked head is missing at the fix head without a `REPLAN … rebuild` line. The check compares through the existing parsers (`attest_evidence.criteria_rows`, `check_plan_structure` task parsing), and a moved id is fine. Armed, this holds the review queue.
     - (b) **Named tests.** Each named test in the fix report exists and runs green at head. Armed, this holds the review queue. Until T6 lands, gates run on the existing path.
     - (c) **Signals for the reviewer** (never block). These are fix spread outside the findings' files and ROOT-CAUSE sites, changed transition text, and possible truncation (a shorter last line without punctuation).
2. **Acceptance tests fail on the base** (`ac_base.py`, new; shadow always, armed by `checks.ac_base`; review F7).
   - **Parsing.** Proofs are resolved through the existing criteria and test-reference parsers (`attest_evidence.py:1485–1536, 1712–1765`), covering the line, form and table formats.
   - **Plan admission** validates only the declaration: the reference shape, the test path under the configured test roots, and a reason on `[no-base: <reason>]`. A test that does not exist yet is fine.
   - **Code-review admission** measures in two temporary detached worktrees at the exact base and candidate commits, never in the live checkout.
     - The copied inputs are committed test-only files from the candidate commit, validated as lying under test roots. A product file is refused.
     - The runner reads JUnit and separates a body `<failure>` from a setup `<error>`. Setup errors, collection errors, a missing case and a skip are **unknown**.
     - It passes on a body failure at base plus a pass at candidate.
     - The proof is keyed by both commit ids, the digest of the copied bytes and the runner inputs.
   - `[no-base]` criteria are listed without a receipt and judged in review.
3. **Facts and decisions before the plan** (shadow always, armed by `checks.plan_facts`).
   - `rules/phase-plan.md`: "Which decisions does this plan depend on — each written as `DECISION` or `DECISION NEEDED`?"
   - `check_plan_structure.py`:
     - (a) **Anchors.** Anchors in "Current state" are checked against the declared base ref: the file exists and the line is in range. The check is ported from `tools/map_anchors.py:29–111`.
     - (b) **Assumptions.** Each `[assumption]` names a spike task or a DECISION.
     - (c) **Open decisions.** `planned` needs no open `DECISION NEEDED`. Classification uses the shared owner-question classification (`owner_questions.py:81–83, 249, 1069`), so an owner question takes the owner route and an unresolved non-owner decision also stops `planned` (review F11).
4. **Consumer search by tool** (`consumers.py`, new; always on as evidence; review F11).
   - **Input contract.** `## Consumers` carries a fenced `consumers` block, with one line per declaration: `rename <old> -> <new>` or `remove <path-or-symbol>`.
   - **Output.** For each declaration it lists normalised matches: definitions, imports including `import … as`, re-exports, string paths and calls, in Python and JS/TS. Config can add languages.
   - **Evidence states.** "No block" (missing evidence) is distinct from "declared, zero hits".
   - The list goes into the plan bundle for the reviewer. Nothing blocks on counts.

### U9 · Shadow measures (none can block)

The raw rows are core files: holds, transitions, repairs, drops, ticks and publish. `process_kpis.py` computes the measures only where telemetry is rendered:
1. blocker-with-red-test;
2. cap-2-would-stop;
3. size vs rounds (#331);
4. lead time from approval to main, with its wait share (approval anchor = label time or plan-review pass);
5. changed-only would drop (`_blocks_since_round1`, with #380 `origin=`);
6. rejected-points repeat;
7. two axes;
8. vertical slices;
9. #553 I2.

## Acceptance and independent enforcement

Each AC names an executable case added by the task, and every new case must fail on the base. ACs run through the real entry points: the `autopilot` tick, `drain`, `dispatch stop`, the pre-push hook, `finish`, and train boarding.

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | **Every tick exit has a disposition.** Every `report.STATES` value (`report.py:58`) and every exit kind (snapshot failure, judge, tail, effect, queue recovery, launch, ready-to-land) maps to a row other than `default` or to an explicit hold, so a new state fails the test. Ticks over fixtures cover: a corrupt report stream (repo-scope hold), a damaged queue, an `attempting` entry without an invocation, an owner-resume enqueue failure, and a review pass on a minimal render (ready-to-land). A repeated tick adds nothing. A changed input closes the hold. A dry run writes nothing. | `tests/test_dispatch_chain_table.py::test_every_exit_has_a_disposition`, `::test_snapshot_failure_holds_at_repo_scope` |
| AC-2 | None of these is repaired: an unanswered decision, an owner veto, a stop, a steward hold followed by a drop, an infra refusal on either review row, or a train report without a typed receipt. A stop between enqueue and launch, and a crash on either side of retirement, never launch a cancelled successor. | `…::test_repair_never_overrides_owner_stop_or_infra`, `tests/test_dispatch.py::test_stop_cancels_queued_successor` |
| AC-3 | An attested plan or code block queues its typed repair. From round 2 on the session is fresh. At the code cap, single-plan work gets a hold plus an owner question, and an umbrella part writes its drop line with no owner DECISION. | `…::test_attested_block_queues_typed_repair`, `tests/test_umbrella.py::test_cap_rolls_part_without_owner_decision` |
| AC-4 | Repair bounds hold under three conditions: with budgets unset, with changing signatures (`max_attempts`), and with the same signature across a new head. A drop without a matching passenger OID, or for a stopped passenger, is not repaired. A batch-only conflict rides the next train. | `tests/test_dispatch_train_drop.py::test_repair_allowance_bounds_changing_signatures`, `::test_unpinned_or_stopped_drop_not_repaired` |
| AC-5 | Armed: a Tier 2 plan is redirected to the dispatched plan review, and a warm Tier 2 build is refused. Tier-2-Light, Tier 3 and the flag-off case are unchanged. | `tests/test_dispatch_chain_table.py::test_tier2_plan_review_dispatched`, `tests/test_dispatch.py::test_warm_tier2_refused_when_armed` |
| AC-6 | Armed publication covers six cases. (a) A controller-mode worker neither pushes nor reports. (b) The controller pushes the exact OID through the real hook and reports once. (c) A stop while the real hook is paused leaves the remote ref and the report stream unchanged. (d) A crash after a recorded green outcome yields one recovered report, and a tick then proceeds into review. (e) Intent without an outcome, the same OID pushed by another publisher, a moved ref, and an unreadable remote each hold. (f) A failed, unbound or mismatched terminal receipt holds. | `tests/test_dispatch_codex.py::test_execute_publication_*` |
| AC-7 | Exit 0 with no required completion result, or with a dirty tree, gives one hold with the invocation, heads and dirty paths. Nothing is pushed. Routes that need no result are unchanged. | `tests/test_dispatch_codex.py::test_exit_without_result_holds_once` |
| AC-8 | Dwell never fires on an owner wait or on umbrella `waiting`. It fires once on a stale `started`, and a restart does not reset it. The veto window keeps its own clock. | `tests/test_dispatch_watchdog.py::test_dwell_*` (new) |
| AC-9 | Two concurrent starts cannot both pass the last slot. A second phase is not admitted while one is unsettled. A live worker keeps its reservation past any deadline. Settlement racing admission settles exactly once. Unknown usage is charged once. With no budget set, nothing changes. | `tests/test_dispatch_watchdog.py::test_budget_*` |
| AC-10 | Armed lease: compare-and-replace refuses a stale generation, and a crash after acceptance re-offers the item with the same id, so it is delivered once. A handover moves un-acked items, and with no live lease the policy channel is used. Disarmed, `tests/test_dispatch.py::test_the_policy_decision_channel_reaches_the_prompt` is unchanged. Cold start runs one turn per unanswered non-owner question and none for owner-only questions. | `tests/test_dispatch_tower.py` (new) |
| AC-11 | Armed next package: only labelled, unclaimed, uncompleted, unblocked issues are taken, claimed before launch, within `max_parallel`. A refused candidate is held and skipped. | `tests/test_dispatch_enqueue.py::test_next_package_*` |
| AC-12 | Umbrella order and integration. A cyclic `after=` is refused. A manual `finish` before a predecessor lands is refused. A dropped predecessor gives one owner-question hold. A closing part landing by bare `--apply` or on a quiet range still runs the integration suite or matches an exact receipt. A red, a moved target, or a touched test that fails and then passes leaves the target and the certificate store unchanged. | `tests/test_umbrella.py::test_after_order_*`, `tests/test_finish.py::test_closing_part_integration_*` |
| AC-13 | Armed parity: the fix-review delta is chosen once for Codex and Claude, including plan-fix lineage, with a full bundle when lineage is missing or gate code changed. A `codex` cell review is supervised, and the attest note is asserted. | `tests/test_dispatch_codex.py::test_review_delta_*`, `tests/test_dispatch_harness.py::test_codex_cell_supervised` |
| AC-14 | `env=` changes the key, and old evidence is a miss. Gate reuse never happens on a red, malformed or old stamp, on a changed base, mode, route or station, on a changed gitignored local gate script, or on a `.process-work/`-only edit that turns a gate red. Test reuse never happens on a narrower suite or another lane. | `tests/test_certificate.py::test_env_in_key`, `tests/test_local_gates.py::test_reuse_*`, `tests/test_pre_push_reuse.py::test_no_reuse_*` |
| AC-15 | Adaptive: the passenger list is capped at k with the overflow riding next; no-history, p = 1 and p = 0 give their defined values. Touched tests never heal, on the quiet-load path or in `finish`. Quarantine suppression plus a separate real red stays red. A scoped suppression writes no stamp or certificate, and an exact-head push after expiry gates. | `tests/test_train.py::test_adaptive_*`, `tests/test_flakes.py::test_touched_never_heals_*`, `tests/test_pre_push.py::test_quarantine_*` |
| AC-16 | `fix_check` flags a dropped AC or task id and accepts a moved id and an ordinary Markdown list edit. Plan-fix lineage resolves the `-plan` review. Signals never block. | `tests/test_fix_check.py` (new) |
| AC-17 | `ac_base`: a body failure at base plus a pass at candidate is accepted. Collection, setup, missing and skip are unknown, and a base pass is flagged. Dirty candidate bytes are not measured, a product file is refused, and both the form and table proof formats resolve. Plan admission accepts a not-yet-existing test. The repair and plan rule files do not grow in words. | `tests/test_ac_base.py` (new), `tests/test_phase_rules.py` |
| AC-18 | Anchors outside "Current state" are ignored, and inside it a missing file and a line out of range are flagged. An open owner and an open non-owner `DECISION NEEDED` both stop `planned`. `consumers.py` finds aliased imports and re-exports, and it distinguishes "no block" from zero hits. | `tests/test_plan_structure.py::test_plan_facts_*`, `tests/test_consumers.py` (new) |
| AC-19 | **Shapes.** Upgrade from the previous tag with every flag off: a minimal render (no UI, device, train or telemetry) and the stock render, each with a live legacy invocation. Chain and train decisions on the fixture journal equal the base's except the always-on deltas, each with its listed outcome. With every flag on, a minimal render carries one work item from plan to ready-to-land and through `finish`. | `tests/test_autopilot_shapes.py::test_flags_off_upgrade`, `::test_flags_on_minimal_to_landing` (new) |
| AC-20 | `author_models` ignores review rows. A reviewer-unavailable skip passes Tier 2 only with a later cross-model pass on the same head. Every U9 measure computes on a fixture, appears in no exit code, and reads only core files. | `tests/test_attest_evidence.py`, `tests/test_telemetry.py` |

The release preflight runs the default, all-modules and copilot renders with their gates, plus `copier update` from the previous tag.

## Tasks, in order (umbrella parts; each runs only the tests its ACs name, plus `tests/test_core_docs.py`)

- [ ] **T1 · U1 + #563/#538** (AC-1–AC-5, AC-20 first half). In `dispatch.py`: transitions, holds, the exit dispositions, rows, typed intents, repair bounds, ready-to-land, the Tier 2 redirect and the warm refusal. Also `train.py` (drop receipt), `attest_evidence.py`, `owner_questions.py` (effect tail), `workflow.md.jinja:45`.
- [ ] **T2 · U8** (AC-16–AC-18). New files `fix_check.py`, `ac_base.py`, `consumers.py`; `check_plan_structure.py`; the rule files; the dispatcher hook; `make_review_bundle.py`. Gates run on the existing path until T6. Lands early, so the rest is built under it in shadow.
- [ ] **T3 · U2** (AC-6, AC-7). `dispatch.py` launch mode and `_autopilot_execute_handoffs`; `_dispatch_codex.py` completion schema and terminal reader; `publish_guard.py` env; `pre_push.py` final invocation check; `execute.md.jinja`.
- [ ] **T4 · U4** (AC-8, AC-9).
- [ ] **T5 · U3 incl. U3.7** (AC-10–AC-12). `dispatch.py`, `umbrella.py`, `owner_questions.py`, `tower.py`, `finish.py`. The shared certifying path's touched-test rule comes from T7. If T5 lands first, T5 adds that rule and T7 reuses it.
- [ ] **T6 · U6 + U5** (AC-13, AC-14). `certificate.py`, `pre_push.py`, `gate_runner.py`, `make_review_bundle.py`, `finish.py`, `_dispatch_codex.py:691–737`, policy files.
- [ ] **T7 · U7** (AC-15). `train.py`, `flakes.py`, `pre_push.py`, `test_select.py`, `finish.py` certifying path.
- [ ] **T8 · U9** (AC-20 second half).
- [ ] **T9 · Shapes and package** (AC-19). Release notes in EN and DE, with a "Für <Projekt>" migration section covering every flag, each always-on delta with its expected outcome, the effort default and the new core files. Correct the target-picture label.

At most two implementer agents at once, on disjoint parts.

## Activation order

A tag is not an activation. Each flag is armed per project, one at a time, with a 14-day window recorded in project config. Rollback is unsetting the flag.

**Always-on deltas and their expected upgrade outcome** (AC-19 checks each):

| Delta | Expected outcome after upgrade |
|---|---|
| holds and their delivery (U1.1) | a silent stop becomes a visible hold; no transition changes |
| transition record and stop `cancelled` row (U1.2) | the same launches as today; a successor of a stopped source no longer launches |
| ready-to-land hold (U1.5) | trainless or umbrella review-pass shows the `finish` command; nothing lands by itself |
| #563 (U1.7) | review rows no longer count as authors; the relation can turn `unknown` where only review rows existed |
| #538 (U1.8) | a reviewer-unavailable skip is accepted at Tier 2 only with a later cross-model pass |
| exit hold (U2.4) | one hold where a dirty exit was silent |
| digest (U3.3) | rendering only |
| `after=` (U3.5) | only where declared |
| umbrella integration (U3.7) | the closing part of an umbrella runs or matches the integration suite even on bare `--apply` |
| tick observation (U4.3) | a new core file |
| `env=` (U6.1) | the first push or train run after the upgrade reruns once |
| touched never heal (U7.2) | a flaky test in a touched file now stays red |
| U8 shadow, U8.4 evidence, U9 | signals only |

The U5.3 effort default is a policy default named in the migration notes.

**Armed in this order.** Safety and its prerequisites come before what consumes them:
1. `autopilot.dwell`, `autopilot.budget`
2. `autopilot.repair`
3. `checks.fix_check`
4. `checks.ac_base`
5. `autopilot.harness_parity`
6. `autopilot.execute_publish`
7. `autopilot.lease`
8. `autopilot.next_package`
9. `autopilot.cold_start`
10. `checks.reuse_gates`
11. `train.adaptive`
12. `train.quarantine`
13. `checks.plan_facts`

## Risks

- **A repair loops.** It is bounded by the unchanged caps, the per-work-item repair allowance, the per-signature bound, dwell (armed first) and the budget.
- **Controller push.** One publisher per invocation, a terminal receipt bound to the invocation, the exact OID, the hook as certification with a final cancellation check, a separate transport journal, and recovery that never reports without a recorded green outcome.
- **Over-blocking checks.** `fix_check` blocks only on dropped ids and red named tests. `ac_base` has `[no-base]`, and plan admission does not require the test to exist. Everything starts in shadow.
- **Scope.** Nine parts, so the cut rule applies.

## Cut rule

Every part is owner scope. A part that leaks in code review twice is not cut silently. The lead brings it to the owner with a recommendation to roll it to the next release. The lead's own discretionary pieces may be cut without asking, first cut first:
1. U3.3 digest grouping across ticks.
2. U6.1 `env=` on `pre_push` (the certificate key stays).
3. U8.4 language extensions beyond Python and JS/TS.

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
