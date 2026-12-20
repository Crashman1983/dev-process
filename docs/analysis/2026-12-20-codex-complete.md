# Codex complete · the Codex items the previous release cut

Release plan (umbrella), 2026-12-20. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** the previous release's commit `cebf5ed1` on main.
- **Tier:** 3. The release changes the chain's hand-over and the Codex argv owner.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung), for each stream plan:
  - a Codex plan review in a fresh session, at most 2 rounds (both done; the round-2 findings are closed by lead rulings at the cap);
  - a refute before the first code round;
  - a Codex code review in a fresh session, at most 3 rounds;
  - Claude builds and fixes.

This umbrella fixes the scope, the build streams with their file ownership, the rules for every stream, and what is cut. The design is in the stream plans.

| Stream | Plan | Owns |
|---|---|---|
| C · Carry | [2026-12-20-v138-carry.md](2026-12-20-v138-carry.md) | the steward's harness, model and effort across the hand-overs from a record, and the `--model`/`--effort` overrides. Owns the new carry helpers, `_chain_handoff`, `_chain_queue`, `_handoff_locked`, `review_block_fix`, the drain's veto and stale-lens replacements in `_launch_gate`, the `owner_questions.py` returns from a record, the `start`/`queue add` CLI and kwargs, `_valid_entry`, `queue_add`, the drain's pass to `start`, and the model and effort resolution in `_start` admission. `carried_harness` stays the base |
| A · Approval | [2026-12-20-v138-approval.md](2026-12-20-v138-approval.md) | `_dispatch_codex.executable` and the codex entry's `shape` and `check` in `_launchers.py`, plus `codex_auto_approved` |
| (cut) X · Exit report | [2026-12-20-v138-exit.md](2026-12-20-v138-exit.md) | not built; rolls |
| (cut) W · Codex continue | [2026-12-20-v138-continue.md](2026-12-20-v138-continue.md) | not built; rolls |

The lead's integration commit adds the registry lines and the release notes.

## Goal

A steward who starts a work on Codex keeps Codex through the hand-overs from a record, and keeps the model and effort chosen for it. A steward can name the model and effort of one author start. A Codex worker may get automatic approval for writable phases, chosen in one place.

## Owner's scope (as given)

DECISION 2026-12-20 owner: "A → B → C (Empfohlen)": this release finishes Codex; the next release takes gates and evidence; the one after takes data decisions.
DECISION 2026-12-20 owner: "Autonom weiter": the lead runs this release autonomously.

The scope was the five items the previous release cut under the cut rule. After the two plan rounds, this release builds two of them, one narrowed:
1. harness carry across the hand-overs from a record, with the model and effort overrides (#284 AC-3), stream C, narrowed (below);
2. Codex approval selection (#284 AC-4), stream A.

## Cut in this release (each rolls to the next release and is named in the release notes)

- **X, the exit report** (#382 AC-4, second half). Wrapping the worker breaks the pid, stop and veto contracts. The reason and the next attempt are in its plan.
- **W, Codex continue** (#558), with its optional fix arm. Next attempt: continue owned by the supervisor end to end. The reason is in its plan.
- **Packet binding** (#284 AC-1/2). All round-2 blockers of A were packet blockers. The reason and the next attempt are in A's plan.
- **The train-drop carry.** The fix queued from a train-drop offer starts fresh.
- **The class carry.** The class stays the base resolution.
- **The no-record veto carry.** A veto return with no record left is fresh, and the phase history is not touched.
- **The remote-route carry.** No carry is applied when the successor's base route, or its carried route, is remote.

## Non-goals

- **Nothing changes with every flag off.** Every decision and argv equals the base exactly.
- **No change to review routing or review independence.** A carry, an override or an approval never reaches a review.
- **No gate or evidence work.** That is the next release.
- **No change to `dispatch stop`, the chain rows, the supervisor's receipt or the continue arm.**

## Rules for every stream

1. **Fail closed.** With every flag off, decisions and argv equal the base exactly. Visibility may be always on.
2. **Invariants carry over.** I1–I5 of the autopilot release stay true. Every launch keeps the pre-spawn veto recheck inside `launch()`.
3. **Applied at start time.** C's carry is applied by `_start` only while its flag is armed, and a carried launch records `harness_source: "carry"`, which the base rule ignores. Disarming restores the base on the next start and on every later return.
4. **One owner per hot region** (table above). A stream that needs another's region adds one call line through the owner's function and names it in its Needs. Each stream writes its own new test file. `tests/test_dispatch.py` gets no new tests.
5. **Triage.** A plan or code finding enters only if it meets the owner's BLOCKER definition: a regression, a false green, a false certificate, data loss, a lost veto or stop, or a missed core goal. Everything else is a residual.
6. **Cut rule.** A stream item that leaks in code review twice, or reaches the code cap, is cut by the lead and rolled to the next release. The cut is a lead decision, recorded in the stream's plan and named in the release notes.
7. **Tests.** Locally, only the narrow tests a change needs run, with `-n 2` and an own basetemp under the scratchpad that is deleted afterwards. The wide selection runs in the stream's draft PR on CI. The integration branch runs the full suite on CI.

## Seams

| Seam | Owner | Rule for the other |
|---|---|---|
| `start`/`_start` kwargs, the `start` and `queue add` CLI, `_valid_entry`, `queue_add`, the drain's pass to `start` | C | A adds nothing here. `_START_INPUTS` (`start --enqueue`) is unchanged: it refuses overrides |
| `_start` admission, model and effort (`effective_cell` to `effective_effort`) | C | — |
| `_dispatch_codex.executable` | A | C's override is checked by it unchanged |
| `_launchers.py` `Launcher.shape`/`check`, `codex_auto_approved` | A | — |
| The record build in `_start` (D:5249–5263) | C | each stream adds its own keys in one line, written only when set, so L's goldens hold: `carry`, `carried` and the `carry` sources (C), `approval` (A) |
| `AUTOPILOT_FLAGS` | each stream | one line per flag |
| `docs/process/autopilot.md.jinja` | each stream | one section per flag |
| `template/docs/process/mechanisms.json` | lead | all entries land in one integration commit after both streams merged |

## Flags

| Flag | Stream | Requires | Off |
|---|---|---|---|
| `autopilot.carry` | C | `autopilot.repair` | the base's `carried_harness` only |
| `--model`, `--effort` on `start`/`queue add` | C | an author phase, the one `{model}`/`{effort}` slot in the command, not `--enqueue` | the cell's model and effort |
| `autopilot.codex_auto_approval` | A | — | no approval flag, `--sandbox` as on the base, `executable` refuses the flag |

## Integration

- **Branches.** `integ/v2.138` is cut from `cebf5ed1`. Each stream works on `impl/v2.138-<stream>` from it, with its own draft PR to the integration branch.
- **Merge order.** C first, then A. Both build in parallel from the start; A rebases onto C when it merges. Then the lead's integration commit (registry lines, release notes).
- **Release preflight** as in MAINTAINING.md: PR CI, the renders and their gates, and a copier update from the previous tag.
- **Release notes** are drafted while the streams build, and name every cut and narrowing above.

## Not in this release

- Gates and evidence (next release) and data decisions (the one after), by the owner's order.
- The items the previous release rolled again stay rolled, each with its reason in the previous umbrella: the tier floor (#275), content-scoped gates (#369), the `finish` merge fallback (#536), #537, receipt binding to the environment, the `via=` finding token, the automatic cold-start launch, the plan-block and conflict repair rows, the remote pin check for a review repair, and the direct `uv run pytest` form for quarantine.
- Residuals of the previous release stay residuals: the continue comparison can mask missing usage when a measured fix shares the phase; the launcher input file stays behind after a veto.

## Decisions

The owner's decisions are in the scope section above. Lead decisions follow; the earlier ones are kept as history where a later one supersedes them.

DECISION 2026-12-20 lead: four streams build at once, one implementer each, as in the previous release; the lead throttles to two if the host or the disk quota gets tight. (Superseded at round 2: two streams build.)
DECISION 2026-12-20 lead: the receipt rule above binds W and X. A design that reads the live flag or decides a resume's outcome from a report is out of scope.
DECISION 2026-12-20 lead: agy continue is not planned. Its plan and execute run interactive in tmux, and its id comes only from `-p` JSON output; continuing it would change the base's agy author phases. It rolls and is named in the release notes.
DECISION 2026-12-20 lead: the fix arm of continue is optional in W. It is planned behind its own flag, built only after W's core passes its first code round, and it is the first cut.
DECISION 2026-12-20 lead: the model and effort overrides are opt-in by the CLI option itself, with no policy flag. An absent option is the base.
DECISION 2026-12-20 lead: packet binding is opt-in by the `--packet` option itself, with no policy flag. Without it the whole phase runs, as on the base (#284 AC-2's explicit choice).
DECISION 2026-12-20 lead (plan review round 1): all four stream plans were blocked; each is simplified by refusals and narrowings rather than new handling. X is cut to the exit report (no wrapper stop, no pgid), W drops W0, C keeps the carry only in its own field and refuses unsafe overrides, A drops `--sandbox` when approval is armed and refuses the packet's unsafe paths. Each change is recorded in its stream plan.
DECISION 2026-12-20 lead (plan review round 2, at the cap): X is cut and rolls to the next release; wrapping the worker breaks the pid, stop and veto contracts. It leaves the build streams.
DECISION 2026-12-20 lead (plan review round 2, at the cap): W is cut again and rolls to the next release; the next attempt puts continue inside the supervisor end to end (stop, veto and capture), not split across chain judges. It leaves the build streams, and the receipt rule leaves this umbrella with it.
DECISION 2026-12-20 lead (plan review round 2, at the cap): A ships approval selection (A1) only; packet binding (#284 AC-1/2) is cut and rolls, because all three round-2 blockers were packet blockers.
DECISION 2026-12-20 lead (plan review round 2, at the cap): C ships with six narrowings that close its six round-2 findings: no carry onto a remote route; a carried launch's source is `carry`, never `flag`; the stale-lens merge needs the same branch; no class carry; no no-record veto carry and no history key; an override only through its one placeholder slot.
DECISION 2026-12-20 lead (plan review round 2, at the cap): two build streams, C and A, plus the lead's integration commit; merge order C, then A.
