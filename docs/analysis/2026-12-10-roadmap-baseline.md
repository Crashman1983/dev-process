# Roadmap v2.131–v2.135: goal, baseline and how we measure again

Status: binding (owner, 2026-12-10). This document is the yardstick. After v2.135 the process is measured again against the numbers below, with the same definitions, to see what the roadmap achieved and where further optimization potential lies.

## 1. Goal

**The process is a means; the product is the goal.** dev-process succeeds when the products built with it get better for their users, not when the process metrics improve.

Success criterion (owner, 2026-12-10): if after v2.135 the process is faster, needs fewer review rounds and fewer owner interventions, but the downstream product is not better suited to its main user's real work, the roadmap has failed.

Owner question that started it: "Entwickle ich das Richtige in der richtigen Qualität, wenn ich den Prozess anwende?" — answered by measuring both ("Beides messen").

Thesis: the process finds many local defects, but checks product-wide properties, real usage situations and recurring defect classes too little. At the same time, securing each story on its own costs a lot of repeated and administrative work. The problem is where review attention goes, not whether there is review.

## 2. Three quality axes (never combined into one number)

| Axis | Question | Measures |
|---|---|---|
| Effectiveness | Do we build the right thing? | owner tasks completed with the product, needed workarounds, owner verdict per feature, rework requests after acceptance, project product evidence (real-data trial, real benchmark) |
| Correctness | Does it work? | shipped defects by severity per shipped cohort (30-day window, every finder counts, one defect counted once), regressions, violated contracts, recurrence of defect families |
| Efficiency | At what cost? | lead time, owner interventions per issue, review rounds per issue, process work per issue (agent actions, bookkeeping commits), train time and red rate |

## 3. Baseline (2026-12-10)

Sources: one downstream project (25,504 commits, 2026-04-11 to 2026-12-10, eras E0–E8 by template version), a hand-picked sample of 44 downstream defects, and dev-process tags v2.90–v2.129. Numbers marked *direction* come from history and are not yet a cohort baseline; the cohort baseline is "Messpunkt Null" (section 5).

### 3.1 Downstream project, by era

| Era (template) | Product issues completed/week | Review rounds per issue (mean) | Process share of commits | Lead time median / p90 (days) | Owner issue-days/week |
|---|---|---|---|---|---|
| E1 (in-repo v1) | 52 | ~2.6 | 29 % | 0.13 / 55 | 8.4 |
| E2 v2.0–v2.10 | 96 | 1.8 | 37 % | 0.05 / 0.9 | 17.5 |
| E3 v2.14–v2.33 | 81 | 2.6 | 50 % | 0.25 / 1.9 | 23.5 |
| E4 v2.37–v2.57 | 42 | 2.8 | 56 % | 0.92 / 15.5 | 44.8 |
| E5 v2.61–v2.76 | 40 | 3.5 | 68 % | 0.27 / 4.1 | 33.2 |
| E6 v2.78–v2.95 | 26.5 | 3.7 | 64 % | 0.38 / 2.8 | 31.7 |
| E7 v2.97–v2.108 | 22 | 3.9 | 48 % | 3.0 / 53 | 91.4 (bulk triage) |
| E8 v2.114–v2.126 | 69 (short window, low confidence) | 4.8 | 66 % | 1.0 / 16.7 | 44.9 |

Product commits per week stayed at 300–490 throughout.

| Train era | Runs/week | Not green | Median | p90 | Train-minutes per boarded branch |
|---|---|---|---|---|---|
| E5 | 33 | 29 % | 31 min | 85 min | 25 |
| E6 | 37 | 41 % | 57 min | 109 min | 34 |
| E7 | 16 | 45 % | 58 min | 193 min | 53 |
| E8 | 15 | 38 % | 38 min | 103 min | 22 |

"Not green" includes environment exits.

### 3.2 Review loop (downstream)

- About 50 % of blockers from round 2 on are caused by the previous round's fix.
- 73 % of blockers are testable; 8 % are mechanical.
- 58 of the 76 most recent blockers point at plans, not code.
- Owner interventions per issue rose from 0.16 to about 1.2.
- Bookkeeping is about 30 % of all commits.
- Template updates: 113, each costing 6–28 commits downstream.

### 3.3 Defects (downstream sample of 44)

| Cause (any / primary) | Count |
|---|---|
| Architecture / ownership | 19 / 9 |
| Runtime / device only | 19 / 9 |
| Implementation | 17 / 11 |
| Incomplete acceptance criteria | 12 / 4 |
| Pre-existing | 11 / 3 |
| Wrong test | 5 / 1 |
| Test not run | 5 / 3 |
| Wrong goal | 3 / 3 |
| Review accepted it | 2 / 1 |

- 33 of 44 would have been catchable by a product-wide invariant (potential, not proven).
- 7 defect families recurred over 4–6 months, each fixed locally.
- 11 of 50 recent closures moved or waived device acceptance criteria.
- Only 3 `Regression-of` trailers exist in the whole history; of 41 shipped defects, 10 are dated exactly and 12 bounded.
- The owner found 14 of 44.

### 3.4 dev-process itself

| Version | Process Python lines |
|---|---|
| v2.90 | 37,691 |
| v2.100 | 44,703 |
| v2.110 | 53,700 |
| v2.114.3 (lean wave) | 53,399 |
| v2.117 | 60,434 |
| v2.120 | 66,230 |
| v2.125 | 73,118 |
| v2.129 | 84,457 |

- 61 % of the 41 tags v2.90–v2.129 are rework releases (fixing the process itself).
- All 31 part plans v2.122–v2.129 hit their review-round cap.
- At 2026-12-10, 92 issues were open, median age 35 days. After the roadmap cleanup, 37 off-roadmap issues were closed; the rest carry `roadmap:v2.131` … `roadmap:v2.134` or `roadmap:defect`.

## 4. North star (targets after v2.135)

| Axis | Metric | Today | Target | Kind |
|---|---|---|---|---|
| Effectiveness | owner tasks completed, workarounds, product evidence, owner verdict | not measured | better than baseline | hypothesis |
| Correctness | shipped defects by severity per cohort, 30 days, every finder, deduplicated | measurable from Messpunkt Null | −50 % severe | hypothesis |
| Correctness | recurrences in families with an active invariant | 7 families recur | 0 (early read 60 days, tracked 6 months) | hypothesis |
| Correctness | device ACs moved or waived at closure | 11/50 | ≤ 3/50 | target |
| Efficiency | shipped capabilities per week, by size class | 26–69 issues/week | +50 % | hypothesis |
| Efficiency | review rounds per issue; fix-induced blockers | 4.8; ~50 % | ≤ 3; ≤ 25 % | hypothesis |
| Efficiency | train median; product-red share | 38–58 min; 38–45 % not green | ≤ 20 min; < 25 % | target |
| Efficiency | owner interventions per issue | up to 1.2 | ≤ 0.4 | target |
| Process | process work per issue; repair releases per mechanism; process code (side number) | 61 % rework; 84.5k lines | falls; ≤ 1 repair tag; not above v2.130 | target |

Floors that hold in every release: no tier lowering, no lower review independence, security boundaries stay, no data loss, the downstream optimization mandate applies, owner load does not rise.

## 5. How we measure again

1. **Messpunkt Null.** v2.131 starts with passive capture only: every `attest` attempt with outcome and reason code, every gate block with rule id and checked input, device and candidate runs, defect issues with severity and finder. Events are kept complete. The next 25 closed downstream issues after capture starts form the frozen baseline cohort (issue ids, template version, adoption time and metric definitions in one file). What cannot be reconstructed is reported as "baseline unavailable" and compared concurrently (shadow vs. current path).
2. **Same definitions.** Every later number uses the same definition and denominator: shipped work, the same follow-up window, defects deduplicated across finders.
3. **Commands.** `process_kpis.py works --window … --json` (`rows[].plan_rounds`, `rows[].code_rounds`), `train-phases`, `flow-panel`, `outcomes`, `nodes --days 56 --json`, plus the v2.131 capture events. The weekly product report carries the effectiveness axis.
4. **After v2.135**, rerun the analyses that produced section 3 (per-era table, defect classification, history of tags and code size) for the window after v2.131, and put both side by side per axis. The full analysis scripts and raw tables are kept outside the repository with the owner; section 3 holds the numbers needed for the comparison.
5. **Reading the result.** Every result drawn from the one downstream project is reported as "one project" and not as general proof. A metric that improved while effectiveness did not is not a success. Targets marked *hypothesis* are re-set after the baseline cohort; a missed hypothesis is a finding, not a failure to hide.

## 6. Rules of the roadmap

- **Generic, not calibrated on one project.** The only downstream project is one measurement point (n=1), not the norm. Template defaults come from general practice; a threshold or target read from that project's data goes into its project config with its source. Metric definitions follow common industry measures where one exists (delivery frequency, lead time, change failure rate, time to restore), so they mean the same in any project. From v2.132 every new mechanism is tested on at least two synthetic project shapes besides the downstream one (library/CLI, web service, mobile app, data pipeline), and plan review asks whether it works for a project without UI, without device, or without a train.
- **Release ≠ activation.** A tag ships code; a discretionary change becomes effective only when its activation row (baseline, denominator, target, command and field, minimum sample, window, rollback, missing evidence, who acts) is met. Until then it runs in shadow.
- At most one decision-changing activation per project at a time. A pilot is active for at most 14 days, followed by 30 days of observation.
- Shadow runs measure decision differences, not product effects.
- Every new mechanism replaces existing work or provably catches a relevant, poorly covered defect. Plain addition must be justified.
- Duties are removed only with data (v2.135 cost-and-catch table, eight-week rule in MAINTAINING.md). The owner decides removal.
- At most two model families. Roles: family A implements, family B reviews independently, a fresh refuter never inherits the implementer's session, a deterministic release policy decides. Independence is measured, not declared.

## 7. The five releases (short)

| Release | Theme | Core |
|---|---|---|
| v2.131 | Truth | passive capture first; mandatory forms for new reports and plans; reality-first as plan fields; judge shadow fields (product property and release effect per finding); weekly product report; review yield and test-waste KPIs |
| v2.132 | Real world | Critical holds, measurement of independence and existing lanes, observation of project invariant runs, and the one-command availability fallback. The first product invariant remains a project responsibility with four checks on the device host. |
| v2.133 | Product invariants | [Released](2026-12-14-v2.133-first-pass.md#decisions-and-boundaries) with I, Q and U wording. Comparative effect remains open. Both hold changes were cut. |
| Publication (separate draft) | Dispatcher | Branch publication and #556. Automatic fallback, SSH workers, #551 and R9 remain separate. |
| v2.134 | Instructions and review decisions | [One source per rule, rendered per adapter, a common JSON response and the first effect measurement](2026-12-15-v2.134-convergence.md). Earlier convergence candidates remain conditional backlog. |
| v2.135 | Prove or remove | Compare results against §§3–5. Keep empirical model choice and the cost and benefit of each duty here. Only the owner retires duties. |

### v2.134 planning update · 2026-12-15

**Handoff.** The [plan for Claude](2026-12-15-v2.134-convergence.md#release-boundaries) starts at v2.133.0. The sequence above reflects the December 15 publication draft at `plan/publish-step@7fc3ee27`. Verify its actual release and activation decisions at integration. This redirects .134 and supersedes the separate text release proposal. The December 14 queue below is historical. JSON reviews take the former strict-forms slot. Strict forms remain in shadow. No shadow result can grant a pass. #554 remains deferred until trustworthy invocation binding exists. No new live slot or change to §§4–6.

**What remains.** The [v2.133 protection map](2026-12-14-v2.133-protection-map.md) records accepted growth and one earlier D8 inspection. Repeat measurements on the delivered paths. [#483](https://github.com/Crashman1983/dev-process/issues/483) owns consolidation. [#552](https://github.com/Crashman1983/dev-process/issues/552) owns justified decisions and repair evidence. [#553](https://github.com/Crashman1983/dev-process/issues/553) owns the first solution and matched invariant proof. [#372](https://github.com/Crashman1983/dev-process/issues/372) owns rendered quality. Preserve independent reviews and refutation. Keep an inconsistent block visible for clarification without silently releasing it or starting a routine repair.

**Proposed evidence.** The [three studies](2026-12-15-v2.134-convergence.md#three-independent-studies) compare .133 with the frozen .134 instruction candidate separately for first review, first solution and UI. Hold transport fixed and test JSON independently. Budget at most 48 + 48 + 24 primary calls, 30 scoring calls and 10 reserve calls within 72 hours total. The visual comparison is optional again for this proposal. No partial samples, pooled verdict or automatic adoption. Dedicated refuter and repair comparisons remain open. Project adoption and live outcomes are measured separately.

**Earlier convergence scope.** Reviewer-written red tests (evidence by defect class for plans), one report per round, release by product property and evidence reuse still depend on their [specific prerequisites](2026-12-15-v2.134-convergence.md#release-boundaries). [#558](https://github.com/Crashman1983/dev-process/issues/558) remains an independent candidate. Hold session continuity constant during the studies.

### v2.133 planning update · 2026-12-14

**Scope after review.** [#553](https://github.com/Crashman1983/dev-process/issues/553) defines the [invariant interface](2026-12-14-v2.133-first-pass.md#product-invariants) through the existing criterion, transition or invariant decision and its test. [#552](https://github.com/Crashman1983/dev-process/issues/552) applies it from planning through repair. [#372](https://github.com/Crashman1983/dev-process/issues/372) applies the same method to visual work. [#404](https://github.com/Crashman1983/dev-process/issues/404) keeps design-round coverage and decision write-back. [#554](https://github.com/Crashman1983/dev-process/issues/554) carries the decision-changing part of [#478](https://github.com/Crashman1983/dev-process/issues/478) after measurement and trustworthy invocation binding; with the remote release paused it is deferred and stays open.

**Replacement budget.** Correct the blanket major directive and repeated delta escalation. The [replacement map](2026-12-14-v2.133-first-pass.md#replacement-map) replaces instructions at their source. Keep exact mechanical tasks and genuine stops. Leave approved design choices open and continue independent work within authority. Preserve all reviews, refutations and gates. Neither required actions nor delivered words may increase per route. The [visual substitutions](2026-12-14-v2.133-first-pass.md#visual-quality-within-the-same-steps) reuse existing renders and verdicts.

**Evaluation.** The [paired comparison](2026-12-14-v2.133-first-pass.md#comparison-budget-and-rollback) counts wrong decisions on originals and corrected cases and isolates wording changes at fixed model settings. Owner 2026-12-14: at most 160 model runs and 3 days; the optional #372 design-model comparison is dropped. Owner, later the same day: Q and U wording ship directly without the offline proof; the comparison stays a later optional measurement. Keep model selection with v2.135 and reviewer independence with #554.

**Schedule update against §8.** v2.132 merged in #555 (`5c9b09d7`). Owner 2026-12-14: the remote release (JSON reviews, remote hosts with #556, gates with #551 and the upgrade comparison, automatic fallback) is paused after two not-ready review rounds; v2.133 comes first and builds on v2.132 alone. Only the draft [plan J](2026-12-14-remote-json-reviews.md) is on main. The activation queue stays the v2.132 one: critical hold, test selection in the train, `form-strict` (shadow), `review-family` (deferred again with #554). One decision-changing activation at a time. This update changes no live decision, baseline or quality floor. The original owner record below remains historical.

## 8. Decisions of 2026-12-10

Owner decisions (quoted answers):
- "Beides messen": measure whether the right thing is built and whether it is built right.
- "Nur riskante Stories": owner examples only for risky stories, bound to their content, with expected outputs.
- "Bauen ja, Ausliefern gestuft" and "Kritisch sofort, erhöht Schatten": unconfirmed risky stories are always built; critical ones are held before main until the owner confirms; for elevated ones the hold runs in shadow first.
- "Zwei Schritte": v2.131 = forms + measurement + oracle assurance (novelties that change decisions in shadow); v2.132 = remote agents.
- "Ja, Entfernen nur mit dir": every duty proves its benefit with a KPI; the system proposes removal, the owner decides.
- "Wöchentlich", "Vor allem ich": weekly product judge; the owner is the main user; per-feature verdict and local usage counters without content.
- "5 in v2.131, Rest nach Daten": #310, #316, #317, #329, #294 in v2.131; the rest waits for data.
- "Pläne streng in v2.131", "Helfer jetzt, Pflicht 131": v2.130 ships form helpers; mandatory forms for reports and plans come in v2.131.
- Roadmap: "Wir werden die Roadmap einhalten" — binding; deviations are pointed out before acting.
- "Backlog + Notizen": off-roadmap issues closed; process code and duties stay until v2.135.
- v2.130 approved for release by the owner ("130 ist freigegeben").

- "ich möchte ja den Prozess nicht auf Kenny kalibrieren … generisch für alle Arten von Software" and "es gibt gerade kein zweites Projekt … mit deinem allgemeinen Wissen dafür sorgen": no calibration on the one downstream project; general knowledge and synthetic project shapes stand in for a second project (section 6).

Lead decisions:
- Roadmap built in review loops: two rounds of an independent plan reviewer, one blind planner on the same data, one external cross-check; all seven review blockers disposed and fixed (see the roadmap artifact).
- Binding evidence (attestations, journals, round reports) stays in the commit tree during this roadmap; only a shadow export of one non-binding record class is tried.
- Process code size is a side number, not a target; process work in use is the measure.
