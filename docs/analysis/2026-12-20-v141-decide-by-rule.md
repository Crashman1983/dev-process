# Decide by rule · the decisions the data release was for, taken without the 14-day windows

Release plan (umbrella), 2026-12-20. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** `d87cb1b8` (main after the close-the-chain release).
- **Tier:** 3 overall (stream G changes the gate runner's event rows); stream D alone is tier 2.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung): a Codex plan review in a fresh session (at most 2 rounds), a Codex code review in a fresh session (at most 3 rounds); Claude builds and fixes.

| Stream | Plan | Owns |
|---|---|---|
| D · Decide by rule | this document, section "Stream D" | the decision table below, removal of five shadow measures, the class-3 text in `mechanisms.py` |
| G · Gates by content | [2026-12-20-v141-gates.md](2026-12-20-v141-gates.md) | #369: a scoped template gate reports `skipped` when its change has nothing for it to check |

## Goal

Take the decisions the roadmap held for data, now, by a written rule, and make the template lighter where the owner allowed it. Add #369's content-driven gate labels as an opt-in.

## Owner's scope (as given)

DECISION 2026-12-20 owner: "Habe keine Daten" — no project has run the new flags for a 14-day window.
DECISION 2026-12-20 owner: "Ohne Daten entscheiden (Empfohlen)".
DECISION 2026-12-20 owner: shadow measures "Fünf entfernen (Empfohlen)": `size_vs_rounds`, `approval_lead`, `rejected_repeat`, `two_axes` and `vertical_slices` are removed; `blocker_red_test`, `cap2_would_stop`, `changed_only_would_drop` and `i2_matched_repair` stay.
DECISION 2026-12-20 owner: blocker with a red test "Pflichtfeld bleibt (Empfohlen)": the field stays required (a test or a one-sentence reason); no hard rule.
DECISION 2026-12-20 owner: "Dann los" — after the lead named the scope: D and G; the Codex exit-code report and the other rolled items roll again.

Lead reading (not owner-said): deciding without the 14-day windows waives the activation rule for this release only. It is named as a roadmap deviation in the release notes.

## The rule (stream D)

Applied per registry `default_mode` group; it changes no default.

| Group | Rule | Result in this release |
|---|---|---|
| `blocking`, `required` | Live protections stay. Demoting one without data would be a lost protection. | unchanged |
| `off`, `opt-in`, `opt-in install`, `default` | Unproven stays off and opt-in; nothing is armed by default. | unchanged |
| `shadow`, `shadow --observe` (gates and checks) | Observe-only; kept while they feed an open decision or a gate. | unchanged |
| `shadow` measures (`shadow.*`) | Kept only if they feed an open decision; removal is the owner's. | five removed (owner), four kept |
| class-3 measures | Owner decisions recorded above. | cap stays 3; red-test field stays required, no hard rule |

## Stream D

**Changes.**

- D1. `process_kpis.py`: remove `_shadow_size`, `_plan_approvals`, `_shadow_approval_lead`, `_shadow_rejected_repeat`, `_shadow_two_axes`, `_shadow_slices` and their five `measure(...)` lines, plus helpers that only they use. The `shadow` command prints the four kept measures; the docstring says "four". Its exit code stays 0.
- D2. `mechanisms.json`: remove the five `shadow.*` entries.
- D3. `mechanisms.py`: `RED_TEST_DECIDED` reads `Decided: required field (test or reason), no hard rule`.
- D4. `autopilot.md.jinja`: the `shadow` row says four measures.
- D5. Tests: `tests/test_telemetry.py` drops the removed measures from `_SHADOW` and its asserts; `tests/test_mechanisms.py` follows D3.

**ACs.**

- D-AC1: When `process_kpis.py shadow --json` runs, it shall print exactly the four kept keys and exit 0. — red: `tests/test_telemetry.py::test_shadow_*` (the `_SHADOW` tuple).
- D-AC2: The registry shall hold no `shadow.*` entry without a writer in `process_kpis.py`, and every kept one has one. — red: `tests/test_mechanisms.py` (registry form test).
- D-AC3: `mechanisms.py --decisions` shall print the D3 text. — red: `tests/test_mechanisms.py::…red_test…`.

**Non-goals.** No other measure, gate, check or flag changes. `autopilot.repair_conflict` stays a known key (removing it would make an existing config that sets it an unknown key).

## Rules for every stream

1. **Fail closed.** With every flag off, decisions and argv equal the base, except the five removed shadow measures (report output only; they decide nothing).
2. **Triage.** A finding enters only as a BLOCKER: regression, false green, false certificate, data loss, lost veto or stop, missed core goal. Everything else is a residual; residuals never become issues.
3. **Registry.** G adds its own `mechanisms.json` entry; D only removes.
4. **Tests.** Locally only narrow selections, `-n 2`, an own basetemp under the scratchpad, deleted afterwards; `tests/test_route_words.py` before a push that touches template docs; its rows never grow.
5. **Cut rule.** An item that reaches the code cap is cut by the lead and rolled.

## Seams

| Seam | Owner | Rule for the other |
|---|---|---|
| `process_kpis.py` shadow section, `mechanisms.py` class-3 text | D | G touches neither |
| `gate_runner.py.jinja`, the scoped gates, their event rows | G | D touches none |
| `mechanisms.json` | both | D removes five entries, G adds one; the lead merges D first |
| `autopilot.md.jinja` | both | one row each |

## Not in this release (rolled again, named in the release notes)

- The Codex exit-code report: supervised runs already write their outcome; unsupervised runs would need a wrapper around the worker, which broke the pid, stop and veto contracts last time.
- Receipt binding to the environment (four non-convergences), the `via=` token (changes finding identity), the D8 work-id grouping, the remote pin check, packet binding.
- The narrowed train search and the conflict repair rows stay cut for the reasons recorded in the close-the-chain plan.

## Decisions

DECISION 2026-12-20 lead: two streams; D is built by the lead, G by one implementer.
