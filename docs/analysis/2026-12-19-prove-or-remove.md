# Prove or remove · every mechanism shows its catch and its cost

Release plan (umbrella), 2026-12-19. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** main after the previous release, the autopilot release (integration head `7daaf9cb`).
- **Tier:** 3, because it changes attestation, train, dispatch and gate code.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung). The route holds for each part plan:
  - Codex plan review in a fresh session, at most 2 rounds.
  - Refute before the first code round.
  - Codex code review in a fresh session, at most 3 rounds.
  - Claude builds and fixes.

This umbrella fixes only three things: the scope, the streams with their file ownership, and the rules that hold for every stream. The design lives in the five stream plans:

| Stream | Plan | Owns |
|---|---|---|
| M · Measure | [2026-12-19-v136-measure.md](2026-12-19-v136-measure.md) | `process_kpis.py`, `docs/process/mechanisms.json` (new), the FINDING `via=` token |
| C · Review writer and attest | [2026-12-19-v136-attest.md](2026-12-19-v136-attest.md) | `attest_evidence.py`, `attest.py`, `check_review.py` (skip grammar, tier gate, `GATE_FILES`), `form.py`, `compact_journal.py`, `make_review_bundle.py`, `risk-tiers.md`, `model-policy*.json` |
| B · Test runs and receipts | [2026-12-19-v136-train.md](2026-12-19-v136-train.md) | `train.py`, `flakes.py`, `receipts.py`, `certificate.py`, `test_select.py`, `lane.py`, `pre_push.py`, `testing.md`, the `gate_runner.py` stamp functions, `finish.py` receipt lines |
| A · Controller | [2026-12-19-v136-controller.md](2026-12-19-v136-controller.md) | `dispatch.py`, `owner_questions.py`, `service_tick.py`, `tower.py`, `autopilot.md` |
| D · Edges | [2026-12-19-v136-edges.md](2026-12-19-v136-edges.md) | `finish.py` `apply()` step 2, `ui_evidence.py`, `check_review._plan_work_ids`, `gate_runner.py` `GATES` and selection, `testing_config.py` areas, the write-time lint hook and installer, follow-up docs and issue template |

## Goal

Every process mechanism shows what it catches and what it costs, or is named as unmeasured. A mechanism that costs time and catches nothing, measured with enough data, goes to the owner as a removal candidate. The items the previous release rolled are delivered here. These are the receipt environment binding, flake quarantine, the attest exception for an unavailable reviewer, the controller lease, the cold start, and the review-blocked and conflict repair rows.

## Owner's scope (as given)

DECISION 2026-12-17 owner: "v2.135 = Autopilot (Empfohlen)": prove-or-remove moves to this release.
DECISION 2026-12-17 owner: class 3, "Blocker mit rotem Test" and "Code-Cap 3 → 2". Both are measured in shadow from the previous release and decided in this one.
DECISION 2026-12-19 owner: "Fokussieren (Empfohlen)": this release covers the measurement tool, the rolled items and the small items. #382, #284 and #558 move to the next release. This is a roadmap deviation and is named in the release notes.
DECISION 2026-12-19 owner: "4 gleichzeitig (Empfohlen)": up to four implementers build at once, one per stream. The lead throttles to two if the host or the disk quota gets tight.
DECISION 2026-12-19 owner: class 3 "Code-Cap 3 → 2" → "Bei 3 bleiben (Empfohlen)" — the shadow measure, computed read-only on a downstream checkout, showed that a cap of 2 would have stopped about one work in seven, two thirds of which passed in round 3. The cap stays 3; the measure keeps running.
DECISION 2026-12-19 owner: class 3 "Blocker mit rotem Test" → "Erst als Pflichtfeld (Empfohlen)" — only about one blocker in ten names a test today. A BLOCKER finding must name a red test or give a one-sentence reason why there is none; it still counts either way. The share is measured, and the hard rule is decided in the next release. Stream C builds it: active on this repository's maintainer route, opt-in in rendered projects.
DECISION 2026-12-19 owner: #378 "Nicht jetzt, weiter messen (Empfohlen)" — rolled to the next release; stream B measures red trains and search time only.

## Non-goals

- **No removal without data.** A mechanism with no data is instrumented, not removed. Removal is an owner decision per mechanism, taken from the M report. This release ships the tool and the decision list. It ships a removal only where the owner decides one on data.
- No runner abstraction (#382), no Codex packet lifecycle (#284), no multi-phase worker (#558).
- No new always-on duty. Everything that changes a decision is opt-in, one flag per mechanism.

## Rules for every stream

1. **Fail closed.** With every flag off, decisions equal the base exactly. Visibility may be always on.
2. **Invariants carry over.** The previous release's I1–I5 stay true. A stream that touches their seams adds its crash-point test to the existing invariant tests and leaves the protocols unchanged.
3. **One owner per hot file.** A file in the table above is edited only by its stream. Each seam below has one owner, and the other stream uses that owner's function without editing it. Work inside one stream runs one after another. It is never split by function ownership inside one file.
4. **Triage as in the previous release.** A plan or code finding enters only if it meets the owner's BLOCKER definition: regression, false green, false certificate, data loss, lost veto or stop, or a missed core goal. Everything else is a residual.
5. **Cut rule.** A stream item that leaks in code review twice, or reaches the code cap, is cut by the lead and rolled to the next release. The item's stream continues. The cut is a lead decision, recorded in the stream's plan and named in the release notes. Owner scope (M and the rolled items) is cut only with a recommendation to the owner.
6. **Tests.** Locally, only the narrow tests a change needs run, with `-n 2` and an own basetemp under the scratchpad that is deleted afterwards. The wide selection runs in the stream's draft PR on CI. The integration branch runs the full suite on CI.

## Seams

| Seam | Owner | Rule for the others |
|---|---|---|
| `check_review._plan_work_ids` | D | C does not touch it |
| `gate_runner.py` stamp functions | B | D owns `GATES`, `with_local_gates`, the area selection |
| `finish.py` | D owns `apply()` step 2 (rebase/merge); B owns the receipt and memo lines | — |
| `tower.py` | A | others add rows to the findings list only |
| `model-policy*.json` | C | — |
| `process_kpis.py` | M | other streams that need a number name it in M's registry |
| FINDING grammar | M adds `via=` only | C does not change the grammar |
| `via=` writers outside M | M edits the one-token lines in `refute.md`, `check_issues` keys, `risks.py` keys, the telemetry module doc and `_dispatch_codex.py` (one token at the review prompt); C adds the token in `make_review_bundle.py` | no other edits in those files |
| `docs/process/mechanisms.json` | M creates it | each stream adds the entries for its own new keys in its last task, after M has merged; the completeness test names any missing one |
| `testing_config.py` parse and `checks`/`train` keys | B | D adds its own key block (`finish`, `d8`, `gates`) after B's |
| `testing.md` | B | D adds the content-scoped gate paragraph after B's sections |

## Integration

- **Branches.** `integ/v2.136` is created from main once the previous release is merged. Each stream works on `impl/v2.136-<stream>` from that branch, with its own draft PR to `integ/v2.136`.
- **Merging.** A stream merges into the integration branch after its code review passes, and the integration branch's CI runs the full suite.
- **Merge order.** M first, because it is the most disjoint. Then the streams in the order their reviews pass.
- **Release preflight** as in MAINTAINING.md: PR CI, the renders and their gates, and a copier update from the previous tag.
- **Release notes** are drafted while the streams build.

## Decisions

The decisions are listed in the scope section above. Lead decisions follow here as they are taken.

DECISION 2026-12-19 lead: the unowned files that only need the `via=` token go to M, and the bundle lines go to C; every stream registers its own new keys in `mechanisms.json` after M merges (seams table).
DECISION 2026-12-19 lead: D may change the one stamp-hit print in `gate_runner.py` (a skipped gate reads as skipped); B keeps the stamp functions. D's tests go in D's own test file, not in `tests/test_receipt_i4.py`.
DECISION 2026-12-19 lead: C6 (blocker red-test field) may edit `tools/plan_quality.py` and one sentence in `MAINTAINING.md`; both are maintainer files without a stream owner.
DECISION 2026-12-19 lead: #275 tier floor rolled to the next release at stream C's plan review round 1 (cut rule; three of six blockers sat in it).
