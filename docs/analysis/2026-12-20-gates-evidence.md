# Gates and evidence · the items rolled since the prove-or-remove release

Release plan (umbrella), 2026-12-20. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** the previous release's merge commit `6281b1bd` on main.
- **Tier:** 3. The release changes the gate runner, the review gate and the receipts.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung), for each stream plan:
  - a Codex plan review in a fresh session, at most 2 rounds;
  - a refute before the first code round;
  - a Codex code review in a fresh session, at most 3 rounds;
  - Claude builds and fixes.

This umbrella fixes the scope, the build streams with their file ownership, the rules for every stream, and what is cut. The design is in the stream plans.

| Stream | Plan | Owns |
|---|---|---|
| F · Floor | [2026-12-20-v139-floor.md](2026-12-20-v139-floor.md) | the tier floor (#275): the risk-paths data file, the floor computation, its check in the review gate and the `tier-below-floor:` line; the `via=` finding token is cut (Decisions) |
| (cut) G · Gates | [2026-12-20-v139-gates.md](2026-12-20-v139-gates.md) | not built; #369 rolls (Decisions) |
| E · Evidence | [2026-12-20-v139-evidence.md](2026-12-20-v139-evidence.md) | the direct `uv run python -m pytest` form for flake quarantine (`flakes.py`); receipt binding to the environment is cut (Decisions) |
| M · Merge | [2026-12-20-v139-merge.md](2026-12-20-v139-merge.md) | the `finish` merge fallback (#536) and the D8 clean-merge rule on ordinary pushes (#537, first part, `ui_evidence.py`); work-id grouping and the remote pin check are cut (Decisions) |

The lead's integration commit adds the release notes.

## Goal

A gate, a receipt or a review verdict says green only for what it actually checked: a tier no lower than the paths require, gates that run where the change has content for them, receipts that hold only in the environment they were made in. And the ordinary merges of main stop costing a rebase stop or a new UI evidence pair.

## Owner's scope (as given)

DECISION 2026-12-20 owner: "A → B → C (Empfohlen)": after Codex comes gates and evidence; the data decisions follow after the 14-day windows.
DECISION 2026-12-20 owner: "Autonom weiter (Empfohlen)": the lead runs this release autonomously, with the same rules as the previous one.

The scope is the roadmap's list for this release: the tier floor (#275), content-scoped gates (#369), receipt binding to the environment, the `via=` finding token, the remote pin check for a review repair, the `finish` merge fallback (#536), #537, and the direct `uv run pytest` form for quarantine.

Each of these has been rolled at least once. Each stream plan starts from the recorded reason and names how its design avoids it:
- **#275** was cut at plan review round 1 of the prove-or-remove release (three findings on the floor; v136-attest Decisions).
- **`via=`** was cut twice: it changes finding identity in existing gates (v136-measure, v136-attest Decisions).
- **env binding** was cut at plan cap round 2: the receipt signature fans out to callers outside the stream, and a red is invalidated across environment variants (v136-train Decisions).
- **`uv run pytest` for quarantine** was rolled because the launcher identity cannot be verified cheaply (v136-train Decisions).

## Non-goals

- **Nothing changes with every flag off.** Every decision, receipt key and gate run equals the base exactly. The gate-code default of #275 AC-6 is behind the floor's flag too.
- **No change to review routing, review independence or the supervised review input.**
- **No new required record or duty.** Every mechanism is opt-in and registered in `mechanisms.json`.
- **No downstream names, model names from field reports or version strings** in plans, docs or tests.

## Rules for every stream

1. **Fail closed.** With every flag off, decisions and argv equal the base exactly. A skipped gate is never a pass: it leaves an event and no reusable receipt. Without a stack map every gate runs.
2. **Route words.** No row of `tests/test_route_words.py` may grow; the supervised rows deliver exactly the pin's words (owner decision). Prose for a new mechanism goes into `docs/process/autopilot.md.jinja` or a doc no route reads, never into `tower.md`, `refute.md`, `risk-tiers.md`, the commands, the skills or the review bundle's always-on text. Any output a route needs comes from a script at run time. A stream that touches `template/` docs, commands or bundles runs `tests/test_route_words.py` locally before each push.
3. **One owner per hot region** (table above and Seams). A stream that needs another's region adds one call line through the owner's function and names it in its Needs. Each stream writes its own new test file.
4. **Triage.** A plan or code finding enters only if it meets the owner's BLOCKER definition: a regression, a false green, a false certificate, data loss, a lost veto or stop, or a missed core goal. Everything else is a residual.
5. **Cut rule.** A stream item that leaks in code review twice, or reaches the code cap, is cut by the lead and rolled to the next release. The cut is a lead decision, recorded in the stream's plan and named in the release notes. Each stream names its first cut.
6. **Tests.** Locally, only the narrow tests a change needs run, with `-n 2` and an own basetemp under the scratchpad that is deleted afterwards. The wide selection runs in the stream's draft PR on CI. The integration branch runs the full suite on CI.

## Seams

| Seam | Owner | Rule for the other |
|---|---|---|
| The stack map (`testing.local.json` stacks) and its reader | G | F calls G's reader for the cross-stack rule; until G merges, F's cross-stack rule is off |
| `GATE_FILES` | F | G reads it unchanged |
| `gate_runner.py` `GATES` and the run loop | G | — |
| The review gate (`check_review.py`) and the review bundle (`make_review_bundle.py`) | F | — |
| `receipts.py`, `certificate.py` | E | M and G add no receipt keys |
| `flakes.py` | E | — |
| `finish.py`, `ui_evidence.py` | M | — |
| `docs/process/autopilot.md.jinja` | each stream | one section per flag |
| `template/docs/process/mechanisms.json` | each stream | one entry per new flag, in the stream's own PR (the registry test needs it); the lead resolves the line conflicts at merge |
| `CHECK_FLAGS`, `AUTOPILOT_FLAGS` | each stream | one line per flag; the later merge resolves the conflict |

## Integration

- **Branches.** `integ/v2.139` is cut from `6281b1bd`. Each stream works on `impl/v2.139-<stream>` from it, with its own draft PR to the integration branch.
- **Merge order.** F, E and M in the order they pass code review. Then the lead's integration commit (release notes).
- **Release preflight** as in MAINTAINING.md: PR CI, the renders and their gates, and a copier update from the previous tag; `tests/test_route_words.py` runs on the integration branch before the release PR.
- **Release notes** are drafted while the streams build, and name every cut and narrowing.

## Not in this release

- The data decisions (the release after the 14-day windows): prove or remove per mechanism, the class-3 hard rule, #378, the automatic cold start, the plan-block and conflict repair rows.
- The Codex items the previous release cut: Codex session continue, the exit-code report, packet binding.

## Decisions

The owner's decisions are in the scope section above. Lead decisions follow.

DECISION 2026-12-20 lead: four streams plan and build at once, one implementer each; the lead throttles to two if the host or the disk quota gets tight.
DECISION 2026-12-20 lead: `via=` joins F as its first cut; it ships only if it leaves finding identity and every supervised row unchanged.
DECISION 2026-12-20 lead: each stream registers its own flags in `mechanisms.json` in its PR, because the registry test fails a draft PR whose flag has no entry.
DECISION 2026-12-20 lead (plan review round 1): all four stream plans were blocked; each is narrowed rather than extended. Cut and rolled to a later release, each named in the release notes: the `via=` token (it changes finding identity and the supervised bundles' grammar lines), the D8 work-id grouping (#537, second part) and the remote pin check for a review repair. Narrowed: F judges only the plans a push carries and adds no bundle line; G scopes only the Spec Kit gate; E binds only push and merge certificates and never a remote lane's, and accepts only `uv run python -m pytest` for quarantine; M's D8 rule applies only to ordinary push legs.
DECISION 2026-12-20 lead (plan review round 2, at the cap): G is cut and #369 rolls: after round 1 only the Spec Kit gate was scoped, which misses #369's goal, and round 2 found four more lost-stop paths. Next attempt: each gate checks its own content inside the gate. F's cross-stack rule (#275 AC-2) goes with G's reader.
DECISION 2026-12-20 lead (plan review round 2, at the cap): receipt binding to the environment is cut a fourth time and rolls; next attempt takes the digest inside the run and keeps no config key while disarmed. E ships the quarantine `uv run python -m pytest` form only.
DECISION 2026-12-20 lead (plan review round 2, at the cap): F and M are ready to build with the cap rulings in their plans; M's D8 rule applies only to clean merge commits with no usability veto on the range, and `finish` moves main only conditionally on the tip it read. Three build streams: F, E, M.
