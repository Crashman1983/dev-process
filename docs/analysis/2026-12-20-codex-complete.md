# Codex complete · the Codex items the previous release cut

Release plan (umbrella), 2026-12-20. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** the previous release's commit `cebf5ed1` on main.
- **Tier:** 3. The release changes the chain's hand-over, the Codex argv owner, the supervisor's exit receipt and the spawn of local runs.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung), for each stream plan:
  - a Codex plan review in a fresh session, at most 2 rounds;
  - a refute before the first code round;
  - a Codex code review in a fresh session, at most 3 rounds;
  - Claude builds and fixes.

This umbrella fixes the scope, the streams with their file ownership, the rules for every stream, and the receipt rule. The design is in the four stream plans.

| Stream | Plan | Owns |
|---|---|---|
| C · Carry | [2026-12-20-v138-carry.md](2026-12-20-v138-carry.md) | the steward's choice across every hand-over, and the `--model`/`--effort` overrides. Owns `carried_harness` and the new carry helpers, `_chain_handoff`, `_chain_queue`, `_handoff_locked`, `review_block_fix`, the route read in `judge_review_blocked`, and the drain's veto replacement in `_launch_gate`. Also the `owner_questions.py` returns, `_note_phase`, and the `start`/`queue add` CLI and kwargs. Also `_valid_entry`, `queue_add`, the drain's pass to `start`, and the harness, cell, model and effort resolution in `_start` admission |
| A · Approval and packet | [2026-12-20-v138-approval.md](2026-12-20-v138-approval.md) | `_dispatch_codex.executable` and the codex entry's `shape` and `check` in `_launchers.py` (approval); the packet admission helper and its one call in `_start`, the packet text in `prompt_for`, the packet recheck line in the `resume_recheck` hook |
| X · Exit report | [2026-12-20-v138-exit.md](2026-12-20-v138-exit.md) | the new `_exit_wrapper.py`, the wrap in `_launch_local` and `_tmux_start`, `LaunchSpec.exit_receipt`, the new chain row `no-report.exit` and its judge. `_stop` stays as on the base |
| W · Codex continue | [2026-12-20-v138-continue.md](2026-12-20-v138-continue.md) | the codex `resume` slot in `_launchers.py`, the new `resume_executable` and the receipt fields in `supervise` (`_dispatch_codex.py`). Also the `continue_*` functions and the continue blocks in `_start` (as in the previous release), the new chain row `resume.receipt` and its judge, the continue rows in `mechanisms.py`. The optional fix arm too |

## Goal

A steward who starts a work on Codex keeps Codex through every hand-over, and keeps the class, model and effort chosen for it. A Codex execute can continue the plan author's thread. It advances only on a receipt that proves the resume worked. A Codex worker may get automatic approval for writable phases, chosen in one place. A Codex execute can be bound to a committed packet. A local detached or tmux run that ends without a report leaves its exit code as its final report.

## Owner's scope (as given)

DECISION 2026-12-20 owner: "A → B → C (Empfohlen)": this release finishes Codex; the next release takes gates and evidence; the one after takes data decisions.
DECISION 2026-12-20 owner: "Autonom weiter": the lead runs this release autonomously.

The scope is the five items the previous release cut under the cut rule:
1. harness and class carry across every hand-over, with the model and effort overrides (#284 AC-3), stream C;
2. Codex continue through `codex exec resume <thread_id>` with a safe outcome receipt (#558), stream W;
3. Codex approval selection (#284 AC-4), stream A;
4. packet binding (#284 AC-1/2), stream A;
5. the exit-code report for detached and tmux runs (#382 AC-4, second half), stream X. The wrapper stop is cut at plan review round 1.

Optional, only if it fits: continue after a code-review block (the fix arm, W) and agy continue (not planned, see Decisions).

## Non-goals

- **Nothing changes with every flag off.** Every decision and argv equals the base exactly.
- **No remote continue, and no remote exit report.** A remote route has no checkout pin, and the remote tmux arm already has its own `exit_file`.
- **No change to review routing or review independence.** A carry, an override or an approval never reaches a review.
- **No gate or evidence work.** That is the next release.

## Rules for every stream

1. **Fail closed.** With every flag off, decisions and argv equal the base exactly. Visibility may be always on.
2. **Invariants carry over.** I1–I5 of the autopilot release stay true. Every launch keeps the pre-spawn veto recheck inside `launch()`.
3. **Bound at launch.** A mechanism that changes how a run's outcome is judged stores its arming on the record at launch. Every later reader (chain, stop, publication) reads the record, never the live flag. Disarming changes future launches only. The claude continue arm, shipped before, keeps its live-flag reads unchanged.
4. **One owner per hot region** (table above). A stream that needs another's region adds one call line through the owner's function and names it in its Needs. Each stream writes its own new test file. `tests/test_dispatch.py` gets no new tests.
5. **Triage.** A plan or code finding enters only if it meets the owner's BLOCKER definition: a regression, a false green, a false certificate, data loss, a lost veto or stop, or a missed core goal. Everything else is a residual.
6. **Cut rule.** A stream item that leaks in code review twice, or reaches the code cap, is cut by the lead and rolled to the next release. The cut is a lead decision, recorded in the stream's plan and named in the release notes.
7. **Tests.** Locally, only the narrow tests a change needs run, with `-n 2` and an own basetemp under the scratchpad that is deleted afterwards. The wide selection runs in the stream's draft PR on CI. The integration branch runs the full suite on CI.

## The receipt rule (W; X in part)

Two previous findings lost a stop or held a good run, because the outcome was read from more than one place and at the wrong time. In each case a judge decided from a report or a missing report before the run's receipt existed, or a judge read the live flag. The rule:

1. **One writer.** The run's receipt is written once, by the process that saw the exit: the Codex supervisor (`terminal.json`) or the exit wrapper (`exit.json`). For a resumed Codex run the supervisor folds the resume check into the receipt's `outcome`. That check is exit zero plus a `thread.started` id equal to the admitted id. Every existing receipt reader (publication, the exit hold, `outcome`) then fails closed unchanged.
2. **Bound at launch.** The record names the receipt and the role at launch (`continue_bind`, `exit_receipt`). No judge asks whether the flag is on now.
3. **One reader before advance (W only).** X gates nothing: it only adds one `failed` report for a run that left none, after a locked fresh re-read of the reports. A pure function of record and receipt, `pending | ok | failed(reason) | unknown`, is asked before any judge that advances, queues or reports, right after the owner-veto row. Pending holds and stops nothing, on the `pushed` row and the `no-report` row alike, except that an owner veto retires a pending run through the base veto path. Only `ok` falls through to the normal judges. No report path decides a resume's outcome.
4. **No stored verdict, no record rewrite.** For a receipt-backed run (a Codex resume, a wrapped local run) the chain writes no record field after launch. Ledger rows are measurement only, append-only and keyed by launch id, and no judge of such a run reads them. So no writer races `dispatch stop`. The claude arm of continue is unchanged from the previous release (its failure writer and live-flag reads stay; W0 is cut at plan review round 1), and X excludes its records.
5. **Stop always wins.** No gate blocks `dispatch stop` or the owner-veto return row. `dispatch stop` itself is unchanged.

## Seams

| Seam | Owner | Rule for the others |
|---|---|---|
| `start`/`_start` kwargs, the `start` and `queue add` CLI, `_valid_entry`, `queue_add`, the drain's pass to `start` | C | A adds `packet` through C's validator and pass; W adds no new entry field (it reuses `continue_of`). `_START_INPUTS` (`start --enqueue`) is unchanged: it refuses overrides and `--packet` |
| `_start` admission, harness to effort (`cell_for` to `effective_effort`) | C | A adds one call to its packet helper after the plan-drift check; W keeps its continue blocks |
| `_dispatch_codex.py` | A: `executable`. W: the new `resume_executable`, `supervise`'s receipt fields and the thread reader | X does not touch it |
| `_launchers.py` | A: `Launcher.shape`/`check`, `codex_auto_approved`. W: `_RESUME["codex"]` | — |
| `resume_recheck` hook in `_start` | W (continue). A adds one packet-recheck line before W's block | — |
| `LaunchSpec`, `_launch_local`, `_tmux_start` | X | the others do not edit them; `_stop` is not edited by anyone |
| `CHAIN_ROWS` | lead | W adds `resume.receipt` right after `owner-veto.return`, before the owner-proceed and owner-answer rows; X adds `no-report.exit` right before `no-report` |
| The record build in `_start` (D:5249–5263) | C | each stream adds its own keys in one line, written only when set, so L's goldens hold: `carry` (C), `packet` and `approval` (A), `exit_receipt` (X), `continue_bind` (W) |
| `review_block_fix` | C | it calls W's `continue_carry` with one line, as `_chain_handoff` does already; W fills the fix arm inside that function |
| `AUTOPILOT_FLAGS` | each stream | one line per flag |
| `docs/process/autopilot.md.jinja` | each stream | one section per flag |
| `template/docs/process/mechanisms.json` | lead | all entries land in one integration commit after all streams merged |

## Flags

| Flag | Stream | Requires | Off |
|---|---|---|---|
| `autopilot.carry` | C | `autopilot.repair` | the base's `carried_harness` only |
| `autopilot.codex_auto_approval` | A | — | no approval flag, `executable` refuses it |
| `--packet <path>` on `start`/`queue add` | A | a supervised Codex execute, not `--enqueue`, not with `execute_publish` | no packet: the whole phase, as the base |
| `--model`, `--effort` on `start`/`queue add` | C | an author phase, a command with a `{model}` slot, not `--enqueue` | the cell's model and effort |
| `autopilot.exit_report` | X | — | no wrapper; the stop is the base's either way |
| `autopilot.continue_codex` | W | `autopilot.continue` | an armed codex execute starts fresh, as the previous release |
| `autopilot.continue_fix` (optional) | W | `autopilot.continue` | every fix starts fresh |

## Integration

- **Branches.** `integ/v2.138` is cut from `cebf5ed1`. Each stream works on `impl/v2.138-<stream>` from it, with its own draft PR to the integration branch.
- **Merge order.** C first, because it owns the admission and queue seams. Then A and X, in either order. W comes last, because it builds on A's approval helper, on C's carry for its steward-path test, and on the chain rows. All four build in parallel from the start. A, X and W rebase onto C when it merges.
- **Release preflight** as in MAINTAINING.md: PR CI, the renders and their gates, and a copier update from the previous tag.
- **Release notes** are drafted while the streams build.

## Not in this release

- Gates and evidence (next release) and data decisions (the one after), by the owner's order.
- The items the previous release rolled again stay rolled, each with its reason in the previous umbrella: the tier floor (#275), content-scoped gates (#369), the `finish` merge fallback (#536), #537, receipt binding to the environment, the `via=` finding token, the automatic cold-start launch, the plan-block and conflict repair rows, the remote pin check for a review repair, and the direct `uv run pytest` form for quarantine.
- Residuals of the previous release stay residuals: the continue comparison can mask missing usage when a measured fix shares the phase; the launcher input file stays behind after a veto.

## Decisions

The owner's decisions are in the scope section above. Lead decisions follow.

DECISION 2026-12-20 lead: four streams build at once, one implementer each, as in the previous release; the lead throttles to two if the host or the disk quota gets tight.
DECISION 2026-12-20 lead: the receipt rule above binds W and X. A design that reads the live flag or decides a resume's outcome from a report is out of scope.
DECISION 2026-12-20 lead: agy continue is not planned. Its plan and execute run interactive in tmux, and its id comes only from `-p` JSON output; continuing it would change the base's agy author phases. It rolls and is named in the release notes.
DECISION 2026-12-20 lead: the fix arm of continue is optional in W. It is planned behind its own flag, built only after W's core passes its first code round, and it is the first cut.
DECISION 2026-12-20 lead: the model and effort overrides are opt-in by the CLI option itself, with no policy flag. An absent option is the base.
DECISION 2026-12-20 lead: packet binding is opt-in by the `--packet` option itself, with no policy flag. Without it the whole phase runs, as on the base (#284 AC-2's explicit choice).
DECISION 2026-12-20 lead (plan review round 1): all four stream plans were blocked; each is simplified by refusals and narrowings rather than new handling. X is cut to the exit report (no wrapper stop, no pgid), W drops W0, C keeps the carry only in its own field and refuses unsafe overrides, A drops `--sandbox` when approval is armed and refuses the packet's unsafe paths. Each change is recorded in its stream plan.
