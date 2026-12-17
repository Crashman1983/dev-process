# Autopilot · every state has a next step, checks run once, plans fail early

Release plan · 2026-12-17 · status: **plan only**. No implementation, model run or release is authorized by this document. Base: main at the previous release's tag (`0c8961fc`). Tier 3, because it changes dispatch, attestation, train and gate code.

Route per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung):
- Codex plan review in a fresh session, at most 2 rounds.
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
- **No new required prose rule where a check can do the job** (fix hierarchy, earlier release). The new rule text is limited to the repair and plan rule files, and it must stay net-shorter than today's text (AC-14).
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

**Umbrella.** `umbrella.py` `Part` (37–57) has issue, branch, plan, owns, rounds and state. It has no landing order or dependency (`check_range` 471ff checks ownership only). Each part lands through `finish --apply --tests`. There is no separate integration run (`docs/process/umbrella.md:51–53, 87–91`).

**Owner waits.** Owner questions with a veto window are `owner_questions.py` (443, 658, 826). LIVE-ACCEPT is evidence only (`ui_evidence.py:1627ff`). No owner wait times out, and none may.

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

Each mechanism has a flag in project config (`autopilot.*`, `train.*`), off by default, unless Activation order lists it as always on. With every flag off, decisions are the base's (AC-19).

### U1 · Chain: no silent end, bounded repair (flag `autopilot.repair`; holds always on)

1. **One hold path for every terminal outcome.**
   - Holds come from three sources:
     - a row judge's `Hold`;
     - a chain-tail refusal (`_chain_plan_gates`, `_chain_worktree_clean`, a queue error; `dispatch.py:7859–7871, 7966–7975, 8010–8078`);
     - a launch refusal in drain.
   - All three go through one function, `deliver_hold(record, reason, detail)`.
   - Persistence:
     - It appends to `<queue_dir>/holds.jsonl`.
     - Identity is record, reason, and the report's or queue entry's timestamp, so a repeated tick adds nothing.
     - A hold carries its recipient: the controller lease holder if `autopilot.lease` is armed, otherwise the policy `decision_channel`, otherwise the Tower board.
     - It records `delivered_at` once the recipient path accepted it. The board always shows it.
   - A hold closes when the record's report changes, the record is stopped, or a later hold supersedes it.
   - Before an advance removes a source record (`stop` in `CHAIN_TAIL`, 7375–7385), the intended queue entry is written first. A failed enqueue leaves the record and delivers a hold, and the record is never lost.
   - `judge_hold` keeps its existing reasons and diagnostics for `unknown` (7516–7522). The default row adds `reason=unmatched` with the record state.
2. **Priority before any repair.** Rows are ordered so that these states are matched first and never repaired:
   - stop, or a steward/operator hold;
   - an unresolved or unreadable owner question or veto (the existing owner rows, 7340–7347);
   - `blocked --class decision`;
   - an infra refusal (`autopilot-failed.marker`, 7217–7246).

   The same predicates are checked again under the branch lock immediately before launch.
3. **Repair rows** (armed by `autopilot.repair`). Each needs a *verified* trigger:

   | Row | Verified trigger | Action |
   |---|---|---|
   | `review.plan.blocked` | an attested `REVIEW work=<id>-plan … verdict=block` line committed for the current plan head | queue plan revision with a typed intent `{kind: plan-fix, report, head}`; fresh session from round 2; `PLAN_ROUND_CAP` applies (`check_review.py:2399`) |
   | `review.blocked` | an attested code `REVIEW … verdict=block` for the current head | queue execute with `{kind: code-fix, report, head}` on the existing repair path (2238–2248); fresh session from round 2; at `ROUND_CAP` a single-plan work delivers a hold plus the existing owner round-cap question; an umbrella part rolls (U3.6) |
   | `train.dropped` | a train `blocked` report whose tip equals the branch tip, read from reports independent of live session records (`train.py:7005–7019`) | queue execute `{kind: train-fix, signature, head}` |
   | conflict / rebuild | dispatched by `judge_pushed` *after* its origin and task checks (7653–7674), not by new rows ahead of it | conflict: `{kind: rebase, head}`; rebuild: queue the plan review (the advance it only describes today) |

   - **Queue intent.** The queue entry carries the typed intent, and the dispatched prompt reads it. The plan prompt gains the fix-report branch it lacks today (2204–2207).
   - **Repair attempt bound** (shipped with the rows, not later). Train-fix and rebase repairs are counted per failure signature: the red test ids or conflict paths, normalised. The count is kept across successor heads in `<queue_dir>/repairs.jsonl`. A second repair for the same signature delivers a hold instead. Review-round counting is unchanged.
4. **Tier 2 plan review dispatched** (armed with `autopilot.repair`).
   - `_chain_plan_review_tier` (7917–7932) redirects Tier 2 to the dispatched plan review on the plan-review cell, as it does for Tier 3.
   - Warm `--phase build` for a Tier 2 plan that is not Tier-2-Light is refused with the hint "run the plan phase" when armed. Tier-2-Light keeps warm build. Flag off keeps today's warm prompt (2208–2223).
5. **#563** (always on). `author_models` ignores non-implementing phases (review, plan_review). `relation()` already returns `unknown` for an empty set (`attest_evidence.py:438–469`), so the only change is the filter.
6. **#538** (always on, attest). A journal skip `skipped review … reviewer-unavailable` is read like the replan and class-test skips (`attest_evidence.py:686–689`). At Tier 2 it is accepted only together with a later cross-model pass on the same head.

### U2 · Execute publication and worker exit (#556, #570; flag `autopilot.execute_publish`)

1. **One publisher per invocation, chosen at launch.**
   - Armed, for eligible local supervised execute runs (not quick, not warm), the prompt tells the worker to commit, then write a structured completion result (schema like the review result: invocation, exit commit, a digest of the result) and exit. The worker neither pushes nor reports.
   - Every other route keeps its current contract (2208–2248).
2. **Controller publication** (`_autopilot_execute_handoffs`, a `TICK_STEPS` sibling of review handoffs at 7158).
   - Preconditions: a readable completion result bound to the invocation; the exit commit equals the worktree head; a clean tree; the head is ahead of base.
   - Under the branch lock, the controller rechecks stop, veto and holds (as the review publisher does, `_dispatch_codex.py:1471–1492`). It then pushes the exact OID through `publish_guard.push_argv` (`publish_guard.py:67–80`), with the normal pre-push hook as the certification boundary (no separate test call).
   - After that it verifies the remote tip, rechecks stop, and appends `pushed` keyed by invocation.
   - **Recovery** on restart: an invocation-keyed `pushed` report or a remote tip equal to the exit commit means done. Otherwise it retries once, and a second failure delivers a hold.
3. **Exit without result** (always on, hold only). A supervised execute that exits 0 with no readable completion result or with a dirty tree gets one delivered hold. The hold is bound to invocation, start head, exit head and dirty paths (`terminal.json`, `_dispatch_codex.py:633–639`). Nothing is committed, certified or pushed.

### U3 · Tower, questions, next package, effort layer

1. **Active controller** (flag `autopilot.lease`).
   - A lease `<common>/process-tower/controller.json` holds harness, session, generation and expiry.
   - Claim, renewal and delivery are fenced by generation: a holder whose generation is stale can neither renew nor deliver.
   - Armed: `decision_channel` resolves from the live lease at dispatch time. With no live lease it falls back to the policy `decision_channel`, then to `report.py`. Disarmed, policy lookup is unchanged (4049–4059).
   - A handover moves undelivered questions to the new holder and notifies live workers once. The Tower shows recipient and delivery.
2. **Cold start** (#567, flag `autopilot.cold_start`, per host).
   - Trigger: after a tick, a `blocked --class decision` has no delivery because no live lease exists.
   - Action: start one configured Tower turn (`tower.cold_start.command`), claiming the lease first. One turn per question id. A failed turn is retried once at the next tick, then a hold is delivered on the board.
   - Owner-only questions stay on the owner route and never go to a cold-started turn.
3. **Owner questions collected** (always on, rendering only). `owner_questions.py digest` renders all open owner questions of one umbrella, or of one tick, as one message. Each keeps its recommendation and veto window, and nothing is answered on the owner's behalf.
4. **Next package** (flag `autopilot.next_package`).
   - Candidates: open issues that carry the project's readiness label (`autopilot.ready_label`, default `ready-for-agent`, set by the owner as the approval act). The issue has no queue entry, record, open branch or merged work, and has no open blockers.
   - Capacity is `autopilot.max_parallel` (a new key, default 2).
   - The controller claims a candidate through the existing tagged queue path (`_enqueue_start`, 5810) under the queue lock, then starts its plan phase. Inside an umbrella, the next part in `after=` order is taken.
   - A refused candidate gets a delivered hold and is skipped, so the next candidate proceeds.
5. **Umbrella order** (always on for umbrellas that declare it). `umbrella-part` gains `after=<part>[,…]`, validated acyclic.
   - **Waiting.** A part whose predecessors are not landed is `waiting`: its own row, no dwell clock, shown in the Tower.
   - **Landing order.** `check_range` (`umbrella.py:471ff`) refuses a landing before its predecessors, including a manual `finish`.
   - **Dropped predecessor.** Its dependents get one delivered hold with an owner question: "roll the dependents too (recommended), or drop the dependency". They do not wait forever.
6. **Cap roll in an umbrella** (armed with `autopilot.repair`). When a part's `rounds=` cap is reached, the lead branch gets `umbrella-drop: <part> — round cap, rolls to next release` through the existing policy route, and the owner is informed. This is the rule the umbrella plan already states (`journal-state-plans.md`, "Several plans, one release"). No owner `DECISION` line is written. Single-plan work keeps the owner round-cap question (`attest.py:523–542`).

### U4 · Watchdog (flags `autopilot.dwell`, `autopilot.budget`)

1. **Dwell limit.**
   - A table in project config holds the limits. Defaults are general practice: `started` 4 h; `planned`, `pushed` and `review-pass` 2 h; `blocked` 2 h without a queued next step.
   - A tick step `watch_dwell` compares against the *first* report of the current head, not the latest, so restarts do not reset it. Past the limit it delivers a hold with `reason=dwell`.
   - It never runs on an owner wait: open owner question, veto window, pending LIVE-ACCEPT, owner round-cap question, umbrella `waiting`. These match first and carry no clock. The veto deadline (`owner_questions.py:826`) stays its own clock.
2. **Budget per issue and per umbrella.**
   - Limits come from project config and have no template default.
   - Spent = reconciled usage from transcripts (`issue_token_usage`, 2616: fresh, cached and output apart) plus wall time from the phase history.
   - **Admission**, under the existing start lock (3666–3702): `spent + open reservations + autopilot.budget.per_start` must stay ≤ limit for both the issue and its umbrella in one locked write to `<common>/process-budget.json`. The reservation is keyed by invocation.
   - **Reconciliation** at invocation end replaces the reservation by the measured usage. Unknown usage (no transcript) is charged at `per_start` and marked `unknown`. A crashed invocation's reservation expires with its deadline.
   - Reaching the limit holds the next start with `reason=budget` and informs the owner. Raising a budget is the owner's call.
   - The overrun is bounded by one running phase, and this is stated in the Tower.
3. **Zero idle model calls** (always on, observation only). Each tick appends rows run, model calls started and holds. A tick without a state change that started a model call is a finding.

### U5 · Harness parity

1. **#565** (always on). `prepare_review` gains `since`, derived by the dispatcher from the previous blocking review of the same work and phase (`_standing_review` 6955, `_review.blocking_report` 4032) and recorded in `rec["delta"]`. It falls back to a full bundle without lineage or when gate code changed. `prompt_for` passes the same choice to Claude, agy and Copilot. This is the delta rule the prose already states, now chosen once.
2. **#476** (always on). A `codex` command word in a local review cell is supervised like the Codex harness (3915, 4130, 4410). The test at `tests/test_dispatch.py:1508` changes accordingly. A test asserts the `; attest:` note.
3. **#477.** Review and plan-review effort defaults become `high` in the three policy files. This is a policy default, named in the migration notes. A project keeps `medium` through its `*.local.json`.
4. **#491** (flag `autopilot.stop_own_settings`). Own-settings agy runs stop after the grace period like granted runs (5261).

### U6 · Check once, read the receipt

1. **Toolchain in the test key** (always on). `certificate.py` evidence gains `env=`: interpreter version, runner version and lockfile hashes, shaped like `lane_suffix`. The train memo already uses `evidence_hash` (`train.py:2603–2618`), and `pre_push`'s "proved" part adds `env=` the same way (599). Receipt kinds (push, merge, selected) and their scopes stay distinct.
2. **Gate reuse** (flag `checks.reuse_gates`). The bundle preflight and `finish` may skip the process gates only on an *affirmative* gate stamp whose inputs match the station:
   - the full HEAD tree, including `.process-work/`;
   - the effective gate mode;
   - the comparison base and route.

   The `gate_runner` stamp (`gate_runner.py:28–30, 645ff`) is extended with base, mode and route, and records the result. A red, unknown or mismatched stamp reruns.
3. **Nightly** unchanged: it always runs fully.
4. **Umbrella integration** (always on).
   - The last part's `finish --apply --tests` runs the merge suite on the combined tree (integration target plus the last part) *before* it publishes, so a red leaves the target unchanged. A full matching merge certificate is reused.
   - A red there belongs to the last part.
   - Projects without a train use the same finish route.

### U7 · Train

1. **Adaptive size** (flag `train.adaptive`).
   - Applied at the batched boarding selection, not in `departure()`: `max_aboard = k` passengers in boarding order, the rest ride the next train. The armed single-passenger route (`train.py:5294–5360`) is unchanged.
   - p = first-run green rounds ÷ rounds, over the last 20 rounds in `phases.jsonl`. Rounds red for environment, lane, load, disk or base reasons are excluded.
   - k:
     - no eligible history → today's behaviour (no cap);
     - p = 1 → `train.max_aboard`;
     - p = 0 → 1;
     - otherwise clamp(floor(ln 0.5 / ln p), 1, `train.max_aboard`).
   - The departure threshold uses min(`min_candidates`, k). `plan` prints k and p.
2. **Touched tests never heal** (always on, it removes a false green).
   - The first red is attributed before *any* heal, certify or merge path, including the quiet-load path (7403–7427) and the whole-suite FLAKY branch (7450–7487).
   - A failed id in a file the board range touches stays red.
   - If failure identities cannot be established, the round stays red.
   - The whole-suite FLAKY path writes ledger entries.
3. **Quarantine** (flag `train.quarantine`).
   - Entries live in `<common>/process-quarantine.json`: test id, issue, expiry of at most 14 days, and an author who is not the branch author.
   - Read on branch-push runs only. The test still runs and its result is logged, but it does not gate.
   - A run in which quarantine suppressed a failure writes **no** stamp and **no** certificate. Nothing reusable carries the suppressed red past expiry or into another checkout.
   - The merge boundary, the train and the nightly ignore the list. An expired entry, a closed issue or a diff-touched test gates normally.

### U8 · Plan quality at the source

1. **Fix discipline.**
   - **Repair rule** (always on). `rules/phase-repair.md` keeps every existing duty: ROOT-CAUSE with `--sites`, differential test, staged repair, REPLAN, attest dry-run. It phrases them as questions and adds three:
     - "Which test reproduces the finding red before you change anything?"
     - "Where else does the same failure class occur — search command and hits?"
     - "Do the plan's ACs and tasks still stand after your fix?"
   - The rule file may not grow in words (AC-14).
   - **`fix_check.py`** (new; shadow always, armed by `checks.fix_check`). It runs after a fix execute and in `make_review_bundle --since`, against the exact blocked artifact (the head of the blocking review):
     - (a) **Plan integrity.** No AC id, task id or transition id present at the blocked head is missing at the fix head without a `REPLAN … rebuild` line. A moved id is fine. A last line that ends without punctuation and is shorter than before is a truncation.
     - (b) **Named tests.** Each named test in the fix report exists and runs green at head. The process gates run, with the receipt reused under U6.2.
     - (c) **Fix spread** (signal only, never blocks). Changed hunks outside the files the findings and ROOT-CAUSE sites name are listed in the bundle for the reviewer.
   - Armed, (a) and (b) hold the review queue with the reason.
   - This covers #552 AC-4.
2. **Acceptance tests fail on the base** (`ac_base.py`, new; shadow always, armed by `checks.ac_base`).
   - Each runnable `AC-<id>: <path>::<test>` must resolve to one test case.
   - The case runs at the merge base with the declared test-side files copied in, then at the candidate head. It reuses `red_evidence.py`'s runner and refusal logic: collection, setup or missing results are **unknown**, never red (`red_evidence.py:467–518`). The JUnit/pytest evidence is reused.
   - Pass condition: a measured failure in the test body on the base and a pass at head.
   - The proof is keyed by both trees, the case and the runner inputs.
   - A criterion that cannot show a base failure (for example a new file with no prior behaviour) carries `[no-base: <reason>]`. It is listed, gets no red/green receipt, and is judged in review.
   - Test names that do not exist yet are resolved at review admission, not at plan time.
3. **Facts and decisions before the plan** (shadow always, armed by `checks.plan_facts`).
   - `rules/phase-plan.md` replaces its assumption sentence with: "Which decisions does this plan depend on — each written as `DECISION` or `DECISION NEEDED`?"
   - `check_plan_structure.py` gains three checks:
     - (a) **Anchors.** Anchors in the plan's "Current state" section are checked against the plan's declared base ref: the file exists and the line is in range. This is ported from `tools/map_anchors.py:29–111`.
     - (b) **Assumptions.** Each `[assumption]` names a spike task or a DECISION.
     - (c) **Open decisions.** `planned` needs no unresolved `DECISION NEEDED`, using the owner-question parser (`owner_questions.py:81–83`).
4. **Consumer search by tool** (`consumers.py`, new; always on as evidence).
   - For each path or symbol a plan declares renamed or removed, it lists normalised matches: definitions, imports including `import … as`, re-exports, string paths, and calls. Python and JS/TS are covered, and projects can add languages in config.
   - The list is attached to the plan bundle for the reviewer. `check_plan_structure` requires `## Consumers` to carry the command, and the reviewer compares the matches.

### U9 · Shadow measures (none can block)

These measures go into `process_kpis.py` and observation events:

1. **blocker-with-red-test:** a blocker finding whose id has a ROOT-CAUSE or red-evidence line.
2. **cap-2-would-stop:** work items that had a third blocking code round, and what that round found.
3. **size vs rounds (#331):** review-range size joined to rounds per part and per umbrella.
4. **lead time from approval to main, with its wait share:** `flow_items` gets an approval anchor, either the readiness label time or the plan-review pass, and reuses `wait_s` and `owner_wait`.
5. **changed-only would drop:** blockers from round 2 on that sit on lines unchanged since round 1 (`_blocks_since_round1`). This also checks the `origin=` tags (#380).
6. **rejected-points repeat:** a finding whose normalised text matches one the same work already rejected.
7. **two axes:** the share of blockers with no AC, invariant or plan link.
8. **vertical slices:** findings in umbrella parts that name a file owned by another part.
9. **#553 I2:** the invariant measurement over existing evidence.

## Acceptance and independent enforcement

Each AC names an executable case: `file::test`, added by the task. Every new case must fail on the base. ACs run through the real entry points: the `autopilot` tick, `drain`, the pre-push hook, `finish`, and train boarding.

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | A tick over a fixture per terminal outcome either advances or delivers exactly one hold with a reason. The outcomes covered are: every U1.3 row, `default`, a failed tail check, a damaged queue, a failed enqueue (the record survives) and a refused launch. A repeated tick adds nothing. A changed report closes the hold. | `tests/test_dispatch_chain_table.py::test_every_terminal_outcome_advances_or_holds_once` |
| AC-2 | None of these is repaired: an unanswered decision, an owner veto, a stop, a steward hold followed by a drop, an infra refusal on either review row, or a train report on a review row without an attested block. A stop arriving between selection and launch prevents the launch. | `tests/test_dispatch_chain_table.py::test_repair_never_overrides_owner_stop_or_infra` |
| AC-3 | An attested plan or code block queues its typed repair. From round 2 on the session is fresh. At the code cap, single-plan work gets a hold plus an owner question, and an umbrella part writes its drop line and no owner DECISION. | `…::test_attested_block_queues_typed_repair`, `tests/test_umbrella.py::test_cap_rolls_part_without_owner_decision` |
| AC-4 | The second train-fix or rebase repair for the same failure signature delivers a hold, including across a new head and for a drop read after the record was removed. | `tests/test_dispatch_train_drop.py::test_repeated_signature_holds` |
| AC-5 | Armed: a Tier 2 plan without a pass is redirected to the dispatched plan review, and a warm Tier 2 build is refused. Tier-2-Light and Tier 3 are unchanged, and everything is unchanged with the flag off. | `tests/test_dispatch_chain_table.py::test_tier2_plan_review_dispatched`, `tests/test_dispatch.py::test_warm_tier2_refused_when_armed` |
| AC-6 | Armed publication covers four cases. (a) A worker under a controller-mode prompt neither pushes nor reports. (b) The controller pushes the exact OID through the real hook and reports once. (c) A stop during the hook prevents the push and the report. (d) A crash after the push, or a worker that already published, is recognised on restart, with no second push or report. Red, dirty, diverged or unknown-tip runs hold. | `tests/test_dispatch_codex.py::test_execute_publication_*` |
| AC-7 | Exit 0 with no completion result or with a dirty tree gives one hold with invocation, heads and dirty paths, and nothing is pushed. | `tests/test_dispatch_codex.py::test_exit_without_result_holds_once` |
| AC-8 | Dwell never fires on any owner wait or umbrella `waiting`. It fires once on a stale `started`, and a restart does not reset the clock. | `tests/test_dispatch_watchdog.py` (new) |
| AC-9 | Two concurrent starts for parts of one umbrella cannot both pass the last budget slot. A crash releases the reservation at its deadline. Unknown usage is charged at `per_start`. With no budget set, nothing changes. | same |
| AC-10 | Armed lease: a stale-generation holder can neither renew nor deliver, a handover during delivery delivers once, and with no live lease the policy channel is used. Disarmed: `tests/test_dispatch.py::test_the_policy_decision_channel_reaches_the_prompt` is unchanged. A cold start runs one turn per question and never receives an owner-only question. | `tests/test_dispatch_tower.py` (new) |
| AC-11 | Armed next package: only labelled, unclaimed, uncompleted, unblocked issues are taken, claimed before launch, within `max_parallel`. A refused candidate gets a hold, and the next candidate starts. | `tests/test_dispatch_enqueue.py::test_next_package_*` |
| AC-12 | Umbrella order: a cyclic `after=` is refused, a manual `finish` before a predecessor lands is refused, and a dropped predecessor gives its dependents one owner-question hold. The last part's red combined suite leaves the target unchanged. | `tests/test_umbrella.py`, `tests/test_finish.py` |
| AC-13 | The fix-review delta is chosen by the dispatcher alike for Codex and Claude, with a full bundle when lineage is missing or gate code changed. A `codex` cell review is supervised, and the attest note is asserted. | `tests/test_dispatch_codex.py`, `tests/test_dispatch_harness.py` |
| AC-14 | `env=` changes the key. Gate reuse never happens on a red stamp, on a changed base, mode or route, or on a `.process-work/`-only edit that turns a gate red. Test reuse never happens on a narrower suite or another lane. | `tests/test_certificate.py`, `tests/test_pre_push_reuse.py` |
| AC-15 | Adaptive boarding: the actual passenger list is capped at k and the overflow rides next. With no history behaviour is today's, and p = 1 and p = 0 give their defined values. Touched tests never heal on any path, including the quiet-load path. A run where quarantine suppressed a failure writes no stamp or certificate, so an exact-head push after expiry runs and gates. | `tests/test_train.py`, `tests/test_flakes.py`, `tests/test_pre_push.py` |
| AC-16 | `fix_check` flags a dropped AC, task or transition id and a truncation, and accepts a moved id. A red or missing named test is flagged. The spread signal never blocks. | `tests/test_fix_check.py` (new) |
| AC-17 | `ac_base`: a body failure on the base plus a pass at head is accepted. A collection error, setup error, missing case or skip is unknown. A pass on the base is flagged. `[no-base]` needs a reason. The repair and plan rule files do not grow in words. | `tests/test_ac_base.py` (new), `tests/test_phase_rules.py` |
| AC-18 | Anchors outside "Current state" are ignored. Inside it, a missing file and a line out of range are flagged. An answered `DECISION NEEDED` passes and an open one stops `planned`. `consumers.py` finds aliased imports and re-exports, and the bundle lists them. | `tests/test_plan_structure.py`, `tests/test_consumers.py` (new) |
| AC-19 | With every flag off, an upgrade from the previous tag of a minimal render (no UI, device, train or telemetry) and of the stock render makes the same chain and train decisions on a fixture journal. The two exceptions are the always-on items listed in Activation order. | `tests/test_autopilot_shapes.py` (new) |
| AC-20 | `author_models` ignores review rows. A reviewer-unavailable skip passes Tier 2 only with a later cross-model pass on the same head. Every U9 measure computes on a fixture and appears in no exit code. | `tests/test_attest_evidence.py`, `tests/test_telemetry.py` |

Independent enforcement:
- AC-1 is a closed list: a new report state without a row fails it.
- The release preflight runs the default, all-modules and copilot renders with their gates, plus `copier update` from the previous tag.

## Tasks, in order (umbrella parts; each runs only the tests its ACs name, plus `tests/test_core_docs.py`)

- [ ] **T1 · U1 + U5.1/U5.2** (AC-1–AC-5, AC-13, AC-20 first half). `dispatch.py` rows, holds, tail, queue intent, repair bounds, Tier 2 redirect and warm refusal; `attest_evidence.py`; `_dispatch_codex.py:691–737`; `workflow.md.jinja:45`.
- [ ] **T2 · U8** (AC-16–AC-18). New files `fix_check.py`, `ac_base.py`, `consumers.py`; `check_plan_structure.py`; `rules/phase-repair.md`, `rules/phase-plan.md`; dispatcher hook; `make_review_bundle.py`. Lands early so the rest is built under it in shadow.
- [ ] **T3 · U2** (AC-6, AC-7). `dispatch.py` prompt route and `_autopilot_execute_handoffs`; `_dispatch_codex.py` completion schema and reader; `publish_guard.py` reuse.
- [ ] **T4 · U4** (AC-8, AC-9).
- [ ] **T5 · U3** (AC-10–AC-12). `dispatch.py`, `umbrella.py`, `owner_questions.py`, `tower.py`, `finish.py`.
- [ ] **T6 · U6 + U5.3/U5.4** (AC-14). `certificate.py`, `pre_push.py`, `gate_runner.py`, `make_review_bundle.py:164`, `finish.py`, policy files.
- [ ] **T7 · U7** (AC-15). `train.py` boarding selection and red paths, `flakes.py`, `pre_push.py`, `test_select.py`.
- [ ] **T8 · U9** (AC-20 second half).
- [ ] **T9 · Shapes and package** (AC-19). Release notes in EN and DE, with a "Für <Projekt>" migration section listing every flag and its off baseline, the effort default and the holds file. Correct the target-picture label.

At most two implementer agents at once, on disjoint parts.

## Activation order

A tag is not an activation. Each flag is armed per project, one at a time, with a 14-day window recorded in project config. Rollback is unsetting the flag.

**Always on** (no decision-changing effect, or it removes a false green):
- holds and their delivery;
- U1.5 (#563);
- U1.6 (#538);
- U2.3 exit hold;
- U3.3 digest rendering;
- U3.5 order, only where declared;
- U5.1 and U5.2;
- U6.1 key;
- U6.4;
- U7.2;
- U8 checks in shadow;
- U8.4 evidence;
- U9;
- U4.3 observation.

U5.3 is a policy default named in the migration notes.

**Armed in this order.** Safety and its prerequisites come before what consumes them:
1. `autopilot.dwell` and `autopilot.budget`
2. `autopilot.repair`: repair rows with their bounds, Tier 2 plan review, cap roll
3. `checks.fix_check`
4. `checks.ac_base`
5. `autopilot.execute_publish`
6. `autopilot.lease`
7. `autopilot.next_package`
8. `autopilot.cold_start`
9. `checks.reuse_gates`
10. `train.adaptive`
11. `train.quarantine`
12. `checks.plan_facts`
13. `autopilot.stop_own_settings`

## Risks

- **A repair loops.** It is bounded by the unchanged caps, the per-signature repair bound (shipped with the rows), the dwell limit (armed first) and the budget.
- **Controller push.** One publisher per invocation, the exact OID, the normal hook, a lock-held recheck of stop and veto, and invocation-keyed recovery.
- **Over-blocking checks.** `fix_check` (c) and the consumer list are signals only. `ac_base` has an explicit `[no-base]` exit. Everything starts in shadow.
- **Scope.** Nine parts. See the cut rule.

## Cut rule

Every part is owner scope. A part that leaks in code review twice is not cut silently. The lead brings it to the owner with a recommendation to roll it to the next release. The lead's own discretionary pieces may be cut without asking, first cut first:
1. U3.3 digest grouping across ticks (per-umbrella grouping stays).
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
