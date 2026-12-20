# Close the chain · the automation gaps the earlier releases rolled

Release plan (umbrella), 2026-12-20. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** the release commit `ac676216` of the gates-and-evidence release (on its integration branch; main once it merges).
- **Tier:** 3. The release changes the controller's chain, the drain, the train and the Codex supervisor.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung), for each stream plan: a Codex plan review in a fresh session (at most 2 rounds), a refute before the first code round, a Codex code review in a fresh session (at most 3 rounds); Claude builds and fixes.

| Stream | Plan | Owns |
|---|---|---|
| K · Cold start | [2026-12-20-v140-cold-start.md](2026-12-20-v140-cold-start.md) | the automatic cold-start launch for a shown `cold-start-due` hold past its veto window (#567): the launch decision, its command and its record |
| R · Repair | [2026-12-20-v140-repair.md](2026-12-20-v140-repair.md) | the plan-block repair row: what a round-1 plan-review block queues instead of a hold; the conflict rows are cut at plan review r1 |
| T · Train | [2026-12-20-v140-train.md](2026-12-20-v140-train.md) | a read-only measure of what a narrowed train search could save (#378); the narrowed search itself is cut at plan review r1 |
| W · Codex continue | [2026-12-20-v140-continue.md](2026-12-20-v140-continue.md) | Codex session continue (`exec resume`, #558) owned end to end by the supervisor: capture, resume, outcome, stop and veto |

## Goal

A piece of work runs from plan to merge without a person once its flags are armed: a shown cold-start hold starts its recommended turn after its veto window, a plan-review block queues its own repair and a Codex author continues its own session instead of starting cold.

## Owner's scope (as given)

DECISION 2026-12-20 owner: "A → B → C (Empfohlen)": Codex, then gates and evidence, then decisions on data after the 14-day windows.
DECISION 2026-12-20 owner: "Dann mach autonom weiter", given after the lead's status of the automated pipeline offered two next steps (arm the flags in a project, or close the rolled gaps first). The lead reads it as: close the automation gaps autonomously in this release. Arming flags in a project stays the owner's. The data decisions move one release later; they need the 14-day windows anyway, so the order A → B → C is kept. This is named as a roadmap deviation in the release notes.

## Non-goals

- **Nothing changes with every flag off.** Every decision, argv and record equals the base exactly.
- **No change to review routing, review independence, the supervised review input or the route words** (`tests/test_route_words.py` rows never grow; prose goes only into `docs/process/autopilot.md.jinja`).
- **No owner decision is taken by a mechanism.** A cold start takes only the recommendation the owner's veto window already allowed; a veto stays a stop.
- **No downstream names, model names from field reports or version strings** in plans, docs or tests.

## Rules for every stream

1. **Fail closed.** With every flag off, decisions and argv equal the base exactly. Anything ambiguous raises a visible hold, never a silent launch.
2. **Invariants carry over.** I1–I5 of the autopilot release stay true; every launch keeps the pre-spawn veto recheck inside `launch()`; a stop and a veto are never lost.
3. **One owner per hot region** (Seams). A stream that needs another's region adds one call line through the owner's function and names it in its Needs. Each stream writes its own new test file; `tests/test_dispatch.py` gets no new tests.
4. **Triage.** A plan or code finding enters only if it meets the owner's BLOCKER definition: a regression, a false green, a false certificate, data loss, a lost veto or stop, or a missed core goal. Everything else is a residual.
5. **Cut rule.** A stream item that leaks in code review twice, or reaches the code cap, is cut by the lead and rolled. Each stream names its first cut. W, rolled twice, starts from the recorded reasons in the earlier continue plans and is the first stream cut if it does not converge.
6. **Registry.** Each stream adds its own `mechanisms.json` entry per new flag in its own PR.
7. **Tests.** Locally only narrow selections, `-n 2`, an own basetemp under the scratchpad, deleted afterwards; `tests/test_route_words.py` before a push that touches template docs.

## Seams

| Seam | Owner | Rule for the other |
|---|---|---|
| owner-question windows and the cold-start launch (`owner_questions.py`, the cold-start code in `dispatch.py`) | K | — |
| the repair rows and `judge_hold` repair dispositions in `dispatch.py` | R | K and W add no repair rows |
| `train.py` retry and bisect | T | — |
| the Codex supervisor and `_dispatch_codex.py` resume path | W | the launch seam's argv stays the base when W's flag is off |
| `AUTOPILOT_FLAGS`, `CHECK_FLAGS`, `TRAIN_FLAGS` | each stream | one line per flag |
| `docs/process/autopilot.md.jinja` | each stream | one section per flag |
| `template/docs/process/mechanisms.json` | each stream | one entry per flag |

## Integration

- **Branches.** `integ/v2.140` is cut from main once the previous release is merged. Each stream works on `impl/v2.140-<stream>` with a draft PR to the integration branch.
- **Merge order.** In the order the streams pass code review. Then the lead's integration commit (release notes).
- **Release preflight** as in MAINTAINING.md, and `tests/test_route_words.py` on the integration branch before the release PR.

## Not in this release

- The data decisions (the next release, after the 14-day windows).
- The items rolled at the previous plan cap: content-scoped gates (#369), receipt binding to the environment, the `via=` token, the D8 work-id grouping, the remote pin check; and the Codex exit-code report and packet binding.

## Decisions

DECISION 2026-12-20 lead (plan review r1): the cold-start target is the shipped `cold-start-due` hold (stream K-1). Owner questions are untouched: a reversible one already proceeds on its recommendation, and an irreversible one is never approved by silence. The umbrella's earlier wording "unanswered owner question" is replaced by this target.
DECISION 2026-12-20 lead (plan review r1): the narrowed train search is cut. A full base verdict is needed before any narrowed blame (a red main must never blame a passenger), and the memo risk cuts narrowed probes, so nothing of the saving is left. T keeps only the read-only measure line, because the owner's ruling on #378 was to keep measuring. #378 rolls; a roadmap deviation for the release notes.
DECISION 2026-12-20 lead (plan review r1): both conflict repairs are cut (the armed train path lives in the train's region, and the pushed-conflict row could pass a steward hold). `autopilot.repair_conflict` stays a known key that changes nothing. A roadmap deviation for the release notes.
DECISION 2026-12-20 lead: four streams plan and build at once, one implementer each; throttle to two if the host gets tight.
DECISION 2026-12-20 lead (code review): T passed round 3 after two lead fixes (torn `retry_unit` entries). R passed round 3; its round-2 finding on a plan edit between a passing review and the execute drain is the base's behaviour for every plan and stays a residual. K and W reached the code cap: the lead fixed the round-3 findings and verified each red before, green after (K: the lease rule comes before the brief's claim line, a late owner veto shows no fresh command; W: a stop during the receipt write still wins, a relative `CODEX_HOME` starts fresh). W's comparison receipt join leaked twice and is cut (its plan's first cut): Codex rows show as the named `missing` cohort.
