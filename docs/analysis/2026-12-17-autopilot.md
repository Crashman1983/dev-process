# Autopilot · every state has a next step, checks run once, plans fail early

Release plan · 2026-12-17 · status: **plan only**. No implementation, model run or release is authorized by this document. Base: main at the previous release's tag (`0c8961fc`). Tier 3, because it changes dispatch, attestation, train and gate code.

Route per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung):
- Codex plan review in a fresh session, at most 2 rounds.
- Refute before the first code round.
- Codex code review in a fresh session.
- Claude builds and fixes.

The release is cut as an umbrella of nine parts (U1–U9) with a fixed cut order (Cut list). Parts land in the order of the Tasks section.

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

**Chain.** `CHAIN_ROWS` is at `dispatch.py:7335–7368`. The first match wins (`_chain_select`, 7388–7415). The catch-all `Row("default", …, "steward", "steward", "judge_hold")` is at 7367. `judge_hold` (7516–7522) returns an empty `Hold`: nothing is printed and nothing is persisted. Holds are visible only in the read-only `controller_view` (8118ff). `autopilot()` (7285–7309) runs `TICK_STEPS` (7277–7282) under `_ChainLock` (7099–7102).

**Silent ends today:**
- **Plan-review block and code-review block:** the review writes `blocked` (4918–4919) → `default`.
- **Rejected handoff:** `_emit_once_blocked` (7217–7246) → `default`.
- **Train drop:** `train.py:7005–7019` writes a `blocked` report → `default`, or nothing if the session was already stopped [inferred].
- **Worker without report:** `no-report` (7348), silent.
- **Worker exit 0 without result and with a dirty tree:** the supervisor reports `completed` (`_dispatch_codex.py:620–621`). `terminal.json` holds `dirty_at_exit` and `readable_envelope` (633–639), but no reader uses them for execute (#570).
- **REPLAN rebuild and conflict with main:** both reach `execute.pushed` and hold on stderr through `judge_pushed` (7667–7673).

**Plan review by tier.** `_chain_plan_review_tier` (7917–7932) prints a message and returns `None` for Tier 2, so the work stalls. It sets `redirect` for Tier 3, which leads to `Advance(phase="review", plan_review=True)` (7961–7962). `start()` has no tier floor for plan reviews (3819–3839). The plan-review cell falls back through `cell_for` (531–536).

**Execute handoff.** The controller pushes only after review handoffs: `_autopilot_review_handoffs` skips `phase != "review"` (7165). Execute workers push and report themselves (#556).

**Tower and decisions.** A worker writes `DECISION NEEDED` and `report.py blocked --class decision`. `decision_channel` is static per policy (4049–4059). The code has no active-controller concept and no cold start (#566, #567). `tower.py wait` (2731–2775) only wakes a caller that already runs.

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
- **#563:** `attest_evidence.author_models` counts review-phase `pushed` rows as authors.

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

### U1 · Chain rows: no silent hold

1. **Persisted holds.**
   - Every `Hold` with a reason becomes one record in `<queue_dir>/holds.jsonl`, keyed by record, row, reason and the report's timestamp. A repeated tick does not duplicate it.
   - `judge_hold` keeps its decision but always carries a reason: the default row gives `reason=unmatched`, with the record state.
   - The Tower `controller` section and `tower.py --section holds` (new) list open holds. A hold closes when the record's report changes.
2. **New rows**, all before `default`:

   | Row | Match | Action |
   |---|---|---|
   | `review.plan.blocked` | review, blocked, plan_review | Queue a plan revision (phase `plan`, fix report = the block). From round 2 on, the planner runs in a fresh session (`fresh=True`). |
   | `review.blocked` | review, blocked | Queue execute with `fix_report`, the existing repair path (2238–2248). Fresh session from round 2. The cap is checked first: at the cap, the row holds with `reason=round-cap` and owner question (single-plan work) or rolls (umbrella part, U3). |
   | `execute.rebuild` | execute, pushed, REPLAN rebuild without plan pass | Queue the plan review (the advance that `judge_pushed` only describes today). |
   | `execute.conflict` | execute, pushed, review conflict | Queue execute with intent `rebase` (worker work). On the second conflict on the same head: hold and deliver once. |
   | `train.dropped` | blocked, note `dropped from train` | Queue execute with `fix_report` = the drop note. A re-review counts only when it blocks (round rule unchanged). |
   | `handoff.rejected` | blocked, class `infra`, `autopilot-failed.marker` | Hold, deliver once. |
   | `worker.silent` | `no-report`, `started` past its dwell limit, or `unknown` | Hold, deliver once. Never restart automatically (a worker may still write). |

3. **Tier 2 plan review dispatched.**
   - `_chain_plan_review_tier` returns `redirect=True` for Tier 2 as for Tier 3. Tier-2-Light keeps its skip line.
   - The Tier 2 warm prompt (2209–2216) and `workflow.md.jinja:45` say "dispatched plan-review session, one family is enough". The fresh subagent of the plan session goes away.
   - The plan-review cell is unchanged, so the policy decides the model.
4. **#563.** `author_models` ignores rows of non-implementing phases (review, plan_review). It reports `unknown` instead of `same` when no implementing row remains.

### U2 · Execute handoff and worker exit (#556, #570)

1. **Controller handoff.**
   - Applies after a supervised execute run that exited 0, has a readable result, has a clean worktree and has a head ahead of base.
   - The controller certifies on the configured test lane: `test_select.py run --class push`, the same as `pre_push`.
   - It pushes through the normal hooks and reports `pushed` only after the remote tip equals the head.
   - A one-shot marker per invocation stops a second push or report.
   - It holds with a reason on red, dirty, diverged or missing result.
   - `_autopilot_review_handoffs` (7158) gets a sibling `_autopilot_execute_handoffs` in `TICK_STEPS`.
2. **Exit without result.**
   - Applies to a supervised execute with exit 0 and either no readable envelope or a dirty tree.
   - It gets a hold bound to invocation, start head, exit head and dirty paths (from `terminal.json`, `_dispatch_codex.py:633–639`), delivered once.
   - No automatic commit, certification, push or reuse of an earlier pass. Deduplicated by invocation.

### U3 · Tower, questions, next package and the effort layer (#566, #567, #568 part)

1. **Active controller.**
   - A lease file `<common>/process-tower/controller.json` holds harness, session and expiry.
   - It is taken by `dispatch.py controller claim` and renewed by every tick that the controller runs.
   - `decision_channel` resolves from the lease at dispatch time instead of from static policy (4049–4059). Without a live lease the channel is `report.py`, as today.
   - A handover moves pending questions to the new holder and notifies live workers once. The Tower shows recipient and delivery.
2. **Bounded cold start (#567, opt-in per host).**
   - Trigger: after a tick, an unresolved `blocked --class decision` exists and no live lease.
   - Action: start one configured Tower turn (`tower.cold_start.command` in project config) under a claim lease. At most one per question, bounded retry, and a receipt.
   - The answer goes back through `report.py` and the owner-question path. Off by default.
3. **Owner questions collected.**
   - Owner-only questions from all parts of one umbrella, or all work of one tick, go out in one digest (`owner_questions.py digest`, which renders the existing questions).
   - Each keeps its recommendation and veto window. Nothing is answered on the owner's behalf.
4. **Next package.**
   - Readiness is one state per issue, a label from project config: `ready-for-agent` or `ready-for-human`. Release approval stays the existing owner act.
   - After a tick with free capacity (new policy key `autopilot.max_parallel`, default 2; no such limit exists today), the controller starts the plan phase of the oldest ready issue with no open blockers. Inside an umbrella it starts the next part in umbrella order.
   - Off by default (`autopilot.next_package`).
5. **Umbrella order and waiting.**
   - `umbrella-part` gains `after=<part>[,<part>]`, validated acyclic.
   - A part whose predecessors are not landed is in state `waiting`: its own row, no dwell clock, shown in the Tower.
6. **Cap roll in an umbrella.**
   - When a part's `rounds=` cap is reached, U1's `review.blocked` row writes `umbrella-drop: <part> — round cap, rolls to next release` on the lead branch through the existing policy route, and informs the owner.
   - This is the rule the umbrella plan already states (`journal-state-plans.md`, "Several plans, one release": "a plan that is not ready at the cap rolls to the next release").
   - It writes no owner `DECISION` line. Single-plan work keeps the owner round-cap question (`attest.py:523–542`).

### U4 · Watchdog: dwell limits and budgets

1. **Dwell limit per state.**
   - A table in project config, `autopilot.dwell`, defaults from general practice:
     - `started` 4 h;
     - `planned`, `pushed` and `review-pass` 2 h each without progress;
     - `blocked` 2 h without a queued next step.
   - A tick step `watch_dwell` compares the report age against the table. Past the limit it writes a hold with `reason=dwell` and delivers it once.
   - **Never on owner waits:** open owner question, veto window, LIVE-ACCEPT pending, owner round-cap question, umbrella `waiting`. These are matched first and have no clock (AC-6).
2. **Budget per issue and per umbrella.**
   - Sources:
     - tokens from `issue_token_usage` (2616): fresh, cached and output counted apart;
     - wall time from the issue's phase history (2319ff).
   - The limits sit in project config (`autopilot.budget.issue`, `autopilot.budget.umbrella`) and have no template defaults; unset means off.
   - Reaching 100 % holds the next start of that issue or part, with `reason=budget`, and informs the owner. Raising a budget is the owner's decision (MAINTAINING.md, Grenzen).
   - A reservation is atomic per start, so two starts cannot both pass the last slot.
3. **Zero idle model calls.**
   - Every tick appends one observation: rows run, model calls started, holds.
   - A tick with no state change and a model call is a finding.

### U5 · Harness parity

1. **#565.** `prepare_review` gains `since`. The dispatcher derives it from the previous blocking review of the same work and phase (`_standing_review` 6955, `_review.blocking_report` 4032) and records `rec["delta"]`. It falls back to a full bundle when lineage is missing or gate code changed. `prompt_for` names the same choice for Claude, agy and Copilot instead of the prose rule.
2. **#476.** A `codex` command word in a local review cell is supervised like a Codex harness (3915, 4130, 4410). A test asserts the `; attest:` note. Remote outcome stays out of scope (Non-goals).
3. **#477.** Review and plan-review effort defaults become `high` in the three policy files. The issue closes on its existing tests.
4. **#491.** Own-settings runs are stopped after the grace period like granted runs (5261), and the issue closes.

### U6 · Check once, read the receipt

1. **One key owner.**
   - `certificate.py` evidence gains `env=`: a toolchain fingerprint (interpreter version, runner version, lockfile hashes), shaped like `lane_suffix`.
   - `pre_push.py:599` and `train._suite_key` (2611) derive from `certificate.evidence_hash` instead of building their own.
2. **Stations read.**
   - The bundle preflight and `finish` read the gate stamp and certificate for the identical tree before running. `finish` already does this for the suite.
   - The nightly keeps running fully: it is the safety net.
3. **Umbrella integration.**
   - The suite on the integration target after the last part lands is the authoritative run. It is named in the Tower `umbrellas` section.
   - When it is red, the first part whose landing turned the integration target red owns it.
   - The rule: walk the landed parts in landing order with their recorded merge certificates. If none can be identified, the lead owns it.

### U7 · Train

1. **Adaptive size.**
   - `departure()` gets `max_aboard`, taken in boarding order. The rest wait for the next train.
   - k = clamp(floor(ln 0.5 / ln p), 1, `train.max_aboard`), where p is the per-passenger first-run green rate over the last 20 rounds in `phases.jsonl`. Rounds red for environment, lane, load, disk or base reasons are excluded.
   - `plan` prints k and p.
   - Off by default (`train.adaptive`). When off, today's behaviour holds.
2. **Flakes never hide a change.**
   - The set of test files the board range touches goes into `flakes.session_problem` and `plan_narrow`. A failed id in that set never heals; its session runs whole and red stays red.
   - The same check runs in the whole-suite FLAKY branch (7450). That branch also writes ledger entries.
3. **Quarantine as data.**
   - `<common>/process-quarantine.json` holds: test id, issue, expiry (at most 14 days), and an author who is not the branch author.
   - It is read on branch-push runs only. The test still runs, and its result is reported and logged but not gating.
   - The merge boundary, the train and the nightly ignore the list.
   - An expired entry, a closed issue or a diff-touched test gates normally and says why.
   - The Tower lists entries. Off by default.

### U8 · Plan quality at the source

1. **Fix discipline.**
   - **Repair rule.** `rules/phase-repair.md` is rewritten as four questions, replacing today's paragraph and shorter than it:
     - Which test reproduces the finding red before you change anything?
     - Where else does the same failure class occur, with the search command and its hits?
     - Does your change touch anything a finding does not name?
     - After the fix, do the plan's sections, ACs and tasks still stand?
   - **Check `fix_check.py` (new),** run by the dispatcher after a fix execute and before the review is queued, and by `make_review_bundle --since`:
     - (a) The plan compared at the fix head with the plan at the last reviewed head: no section, AC row, task or transition removed without a `REPLAN … rebuild` line, and no truncated last line.
     - (b) The changed lines lie in files a finding names, or in files the ROOT-CAUSE `--sites` lists. A larger change needs `REPLAN … increment|rebuild`.
     - (c) Each named test in the fix report exists and runs green at head. The process gates run (receipt reuse, U6).
   - **Arming.** Shadow first: warn and log. Armed, it holds the review queue with the reason.
   - **#552 AC-4.** "Re-check what the fix broke" is (a) plus (c).
2. **Acceptance tests fail on the base.**
   - `ac_base.py` (new) reuses `red_evidence.py`'s runner on the plan's `AC-<id>: <path>::<test>` rows (`attest_evidence.criteria_rows`).
   - Each AC test runs at the merge base with the new tests copied in, and must not pass there.
   - It runs once per plan revision, before the first code review, and its receipt is keyed by tree (U6).
   - A test that passes on the base is a finding in the bundle (`ac-vacuous`). Armed, it blocks the review queue.
   - ACs marked `[no-base]` with a reason are skipped and listed, for a new file with no prior behaviour.
3. **Facts and decisions before the plan.**
   - **Plan rule.** `rules/phase-plan.md` gains one question: "Which decisions does this plan depend on, and is each one written as a `DECISION` line or `DECISION NEEDED`?" The plan phase writes decisions as it resolves them. Owner questions keep their path. It replaces, and does not add, the current "assumption" sentence.
   - **Check:** `check_plan_structure.py` gains:
     - (a) an anchor arm, ported from `tools/map_anchors.py`: each `path:line` exists and is in range; each named test exists;
     - (b) each `[assumption]` names a spike task or a `DECISION`;
     - (c) a plan reaches `planned` only without `DECISION NEEDED`.
   - Shadow first: warn. Armed: hard.
4. **Consumer search by tool.**
   - `consumers.py <symbol|path>` (new) prints the search command and hits for definitions, imports (also `import … as`, re-exports, string paths) and calls. It covers Python and JS/TS by default, and is extensible by project config.
   - `check_plan_structure.py` requires `## Consumers` when the plan renames or removes a named path or symbol. The section must carry the command, and the hit count must match a re-run.
   - Shadow first, then hard.

### U9 · Shadow measures (none can block)

These are added to `process_kpis.py` and to observation events:

1. **blocker-with-red-test:** a blocker finding whose ID has a ROOT-CAUSE or red-evidence line.
2. **cap-2-would-stop:** work items with a third blocking code round, and what that round found.
3. **size against rounds (#331):** per review range, `review_size`, joined to rounds per part and per umbrella.
4. **lead time from approval to main with its wait share:** `flow_items` gets an approval anchor (the plan-review pass, or the start for Tier 0–1), reusing `wait_s` and `owner_wait`.
5. **changed-only would drop:** blockers in round 2 and later on lines unchanged since round 1 (`_blocks_since_round1`). This also validates `origin=` (#380).
6. **rejected-points repeat:** a finding whose text matches a finding the same work already rejected (a residual or a disputed block).
7. **two axes:** the share of blockers that are standards-only (no AC, invariant or plan link).
8. **vertical slices:** for umbrella parts, findings that name a file owned by another part.
9. **#553 I2:** the invariant measurement over existing evidence.

## Acceptance and independent enforcement

Every AC test must fail on the base (U8.2, applied to this plan).

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | No chain state ends silent: a fixture per row of U1.2 plus `default` yields either an advance or a persisted hold with a reason. A repeated tick adds no second hold, and a changed report closes it. | `tests/test_dispatch_chain_table.py` |
| AC-2 | Plan-review and code-review blocks queue the repair phase. From round 2 on the session is fresh. At the code cap a single-plan work holds with an owner question. An umbrella part writes its drop line and no owner DECISION. | same, `tests/test_umbrella.py` |
| AC-3 | A Tier 2 plan without a plan pass is redirected to a dispatched plan review on the plan-review cell. Tier-2-Light still skips. Tier 3 is unchanged. | `tests/test_dispatch_chain_table.py`, `tests/test_dispatch_enqueue.py` |
| AC-4 | A supervised execute that is clean, readable and ahead is certified, pushed and reported once. Red, dirty, diverged or missing result holds with a reason. A restart does not push twice. | `tests/test_dispatch_codex.py` |
| AC-5 | Exit 0 with no result or a dirty tree gives exactly one hold with invocation, heads and dirty paths. Nothing is committed or pushed. | same |
| AC-6 | A dwell limit never fires on an open owner question, a veto window, a pending LIVE-ACCEPT, an owner round-cap question or an umbrella `waiting` part. It fires once on a stale `started`. | `tests/test_dispatch_watchdog.py` (new) |
| AC-7 | A budget at 100 % holds the next start. Two concurrent starts cannot both pass the last slot. With no budget configured, nothing changes. | same |
| AC-8 | Decision questions go to the leased controller. A lapsed lease falls back to `report.py`. A handover moves pending questions and notifies once. A cold start, when armed, runs at most one turn per question. | `tests/test_dispatch_tower.py` (new) |
| AC-9 | With `next_package` armed, the oldest ready, unblocked issue starts its plan within `max_parallel`. Umbrella `after=` order holds. A cyclic `after=` is refused. | `tests/test_dispatch_enqueue.py`, `tests/test_umbrella.py` |
| AC-10 | The fix-review delta is chosen by the dispatcher for Codex and Claude alike. It falls back to a full bundle without lineage or on gate code. A `codex` cell command in a review is supervised. | `tests/test_dispatch_codex.py`, `tests/test_dispatch_harness.py` |
| AC-11 | `env=` changes the key, so a different toolchain misses the certificate. `pre_push` and the train use the certificate's key. A matching receipt skips a re-run in preflight and finish. | `tests/test_certificate.py`, `tests/test_pre_push.py` |
| AC-12 | Adaptive k follows p and excludes environment reds. When off, boarding is unchanged. A failed test in a touched file never heals, on either path. Quarantine never applies at merge, train or nightly, nor to an expired or touched entry. | `tests/test_train.py`, `tests/test_flakes.py` |
| AC-13 | `fix_check` flags a dropped section, AC or task, a truncated plan, a change outside the named files and the ROOT-CAUSE sites without REPLAN, and a named test that is red or missing. | `tests/test_fix_check.py` (new) |
| AC-14 | `ac_base` flags an AC test that passes on the base, and skips `[no-base]` with a reason. The repair and plan rule files are shorter than on the base. | `tests/test_ac_base.py` (new), `tests/test_phase_rules.py` |
| AC-15 | The anchor arm flags a missing file, a line out of range or an unknown test. `DECISION NEEDED` stops `planned`. An `[assumption]` without a spike or DECISION is flagged. | `tests/test_plan_structure.py` |
| AC-16 | `consumers.py` finds aliased imports, re-exports and string paths. A rename without a matching `## Consumers` is flagged. | `tests/test_consumers.py` (new) |
| AC-17 | Every U9 measure is computed on a fixture journal, and none appears in any gate's exit code. | `tests/test_telemetry.py` |
| AC-18 | `author_models` ignores review-phase rows and says `unknown` when no author row remains. A recorded reviewer-unavailable journal skip is accepted with a later cross-model pass at Tier 2 (#538). | `tests/test_attest_evidence.py` |
| AC-19 | Generic: U1, U3, U4, U7 and U8 run on two synthetic project shapes (a library without UI or train, and a web service with train) in addition to the stock render. | `tests/test_autopilot_shapes.py` (new) |

Independent enforcement:
- The chain table test (AC-1) is a closed list: a new state without a row fails it.
- The release preflight runs the default, all-modules and copilot renders with their gates, and `copier update` from the previous tag.

## Tasks, in order (umbrella parts; each runs only the tests its ACs name, plus `tests/test_core_docs.py`)

- [ ] **T1 · U1 chain rows and persisted holds** (AC-1, AC-2 single-plan, AC-3, AC-18).
  - Files: `dispatch.py` (7312–7415, 7516–7522, 7917–7932, 2209–2216); `tower.py` (holds section); `attest_evidence.py` (`author_models`; journal skips `:686–689` for #538); `workflow.md.jinja:45`.
- [ ] **T2 · U2 execute handoff and exit hold** (AC-4, AC-5).
  - Files: `dispatch.py` (`TICK_STEPS`, new `_autopilot_execute_handoffs`); `_dispatch_codex.py` (handoff path, `terminal.json` reader).
- [ ] **T3 · U8 plan quality** (AC-13–AC-16).
  - Files: new `fix_check.py`, `ac_base.py` and `consumers.py`; `check_plan_structure.py`; `rules/phase-repair.md`; `rules/phase-plan.md`; dispatcher hook after fix execute; `make_review_bundle.py` `--since` path.
  - Lands early so the remaining parts are built under it (shadow).
- [ ] **T4 · U4 watchdog** (AC-6, AC-7). `dispatch.py` new `watch_dwell` tick step; budget reservation; config schema.
- [ ] **T5 · U3 tower, questions, next package, umbrella order** (AC-2 umbrella, AC-8, AC-9). `dispatch.py`, `umbrella.py`, `owner_questions.py`, `tower.py`.
- [ ] **T6 · U5 harness parity** (AC-10). `_dispatch_codex.py:691–737`, `dispatch.py:3915, 4130, 4410, 5261`; policy files; review adapters.
- [ ] **T7 · U6 receipts** (AC-11). `certificate.py`, `pre_push.py`, `train.py:2611`, `make_review_bundle.py:164`, `finish.py`.
- [ ] **T8 · U7 train** (AC-12). `train.py:1518–1541, 7450–7487`, `flakes.py`, quarantine reader, Tower.
- [ ] **T9 · U9 shadow measures** (AC-17). `process_kpis.py`, `observe_events.py`.
- [ ] **T10 · Shapes and package** (AC-19).
  - Release notes in EN and DE, with a "Für <Projekt>" migration section: new config keys, the Tier 2 plan-review route and the holds file.
  - Correct the target-picture label.

Implementation runs at most two implementer agents at once, on disjoint parts.

## Activation order

Everything ships in this release, but a tag is not an activation. Decision-changing mechanisms are armed one at a time per project. Each arm gets a 14-day observation window, recorded in project config with its date.

**Always on, not decision-changing:**
- persisted holds and their delivery (visibility only);
- #563;
- U5 parity;
- the U6 key consolidation;
- the flake touched-file rule (it only removes a false green);
- U9 shadows;
- U8 checks in shadow mode.

**Armed in this order**, each opt-in:
1. U1 repair rows and the dispatched Tier 2 plan review.
2. U2 execute handoff.
3. U8 fix check armed.
4. U8 `ac_base` armed.
5. U4 dwell and budget.
6. U3 next package and cold start.
7. U7 adaptive train.
8. U7 quarantine.
9. U8 anchor and consumer checks armed.

## Risks

- **A repair row loops.** Bounded by the unchanged round caps, the dwell limits and the budget. A row never restarts a silent worker.
- **Controller push.** It certifies before the push, uses a one-shot marker, verifies the remote tip, and never pushes a dirty or diverged tree.
- **`fix_check` (b) is too strict for a legitimate wider fix.** The REPLAN increment line is the documented exit, and the check starts in shadow.
- **`ac_base` cost.** It runs once per plan revision, is receipt-keyed and is selected to the AC tests only.
- **Scope.** Nine parts. The cut list is fixed, and parts that leak in review twice are cut, not argued.

## Cut list (first cut first)

1. U9 items 6–8 (rejected-points, two axes, vertical slices).
2. U7.3 quarantine data (the touched-file rule stays).
3. U3.2 cold start (#567).
4. U6.1 `env=` key (the stations-read part stays).
5. U7.1 adaptive train.
6. U3.4 next package.

**Never cut:**
- U1;
- U2;
- U4 owner-wait exemption and budget;
- U8.1 and U8.2;
- AC-1, AC-6, AC-13, AC-14.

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
