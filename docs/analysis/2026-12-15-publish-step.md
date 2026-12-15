# Publication through the dispatcher: guarded review push and the execute handoff (#556)

tier: 3
issue: #556 (execute handoff); owner goals 2026-12-10 and 2026-12-14 (remote release)
risk: elevated. The plan adds refuse-only checks to the dispatcher's existing review push and adds a `land` command for the execute handoff. A defect could still let a success report through after a stop, veto or steward hold (lost stop/veto) or report `pushed` for a commit the remote does not hold (false certificate).

Route: plan review Codex Sol — round 3 by owner decision (cap lifted once, 2026-12-15); Claude implements; an independent Codex Sol refute of the implementation **before** the first code review, then code review Codex Sol.
Gate code: `_dispatch_codex.py`, `dispatch.py`, new `publish_guard.py`.

## Decisions and boundaries

- DECISION 2026-12-15 owner: the plan-review cap is lifted once for a third round ("Dritte Planrunde erlauben", against the lead's recommendation to narrow to #556 only).
- DECISION 2026-12-15 owner: the SSH remote hosts leave this release and come later, after automatic landing has run qualified; the release is "publication through the dispatcher" (roadmap deviation). Supersedes the 2026-12-11 decision placing SSH workers in this release.
- DECISION 2026-12-15 owner: #551 (same-round block clearing) and residual R9 (critical hold) leave this release; each gets its own later attempt. Supersedes the 2026-12-14 decision that this release takes the #551 fix.
- DECISION 2026-12-15 owner: the execute handoff (#556) has the same trust as today's manual push of a finished branch — the project's installed pre-push hook runs exactly as on a manual push; only the commands are run by the dispatcher. There is no separate certification instance owned by the controller. This supersedes #556 Ask 2 ("certification on the configured test lane"); Asks 1, 3, 4, 5 stand.
- DECISION 2026-12-15 owner: v2.134 is redirected to a structural rebuild of the review and work instructions with the first effect measurement (roadmap deviation).
- DECISION 2026-12-14 owner: this release also takes #556 (roadmap deviation).
- Owner direction 2026-12-15: hard mechanics only where a wrong step is irreversible or loses a veto or stop; everything else is model judgment. Owner direction 2026-12-15 ("Wir müssen mutig voran gehen", said about v2.134): the lead applies it as preferring decisive simplification over cautious layering.
- **Lead, early-cut after plan rounds 1 and 2.** J (JSON reviews) moves to v2.134; the 2026-12-14 owner decisions on J carry over there. G4 (automatic fallback) leaves this release; manual fallback is unchanged.
- **Lead, round 2 ruling: no new publication engine.** Rounds 1 and 2 showed that a shared publish step with its own journal, recovery, process control, endpoint resolution and hook certification claims guarantees the local Git and report model cannot give (the lock does not serialize owner commits and report writes; a push in flight cannot be recalled). Round 3 therefore **keeps every existing transport, receipt, retry marker and recovery path** and adds only refuse-only checks around them. Every change is measured against today's code, which pushes `HEAD` and reports with no check at all (`_dispatch_codex.py:1140-1150`, `dispatch.py:4918-4955`).
- Out of scope and unchanged: landing on the integration branch (`finish.py`, the train), journal pushes, lane pushes, manual fallback, the Claude self-attesting review, endpoint configuration (named `origin`, as today), hook installation and wiring (as on a manual push).

## 1. Goal and what it removes

- **Review handoff.** Today a stop, an owner veto or a steward hold that exists before the push does not prevent the push or the `review-pass` row. Goal: such a revocation that exists at the check is honoured, and a success row is written only after the remote is seen to hold exactly the attested commit.
- **Execute handoff (#556).** Today the steward pushes a stalled finished run by hand and reports `pushed`. Goal: `dispatch.py land <branch>` runs those same commands behind refuse-only preconditions.

What the plan does **not** claim: it does not recall a push already in flight, does not serialize against owner or report writers, and does not certify that a hook ran. These are today's properties of a manual push as well; §5 lists the residual windows.

## 2. The guard (Hard, refuse-only)

`publish_guard.py: revoked(root, rec, oid) -> str | None` — None means no revocation seen; otherwise the reason. Reads only, in `git_environment()` (`process_git.py:189-222`). It checks:
1. The session record at `_record_path(root, branch)` exists and names the same `invocation` as `rec` (`stop` removes it, `dispatch.py:5425-5441`).
2. The bound worktree's `HEAD` and the local branch ref equal `oid`; the worktree is clean.
3. `veto_state` at the worktree is false; unreadable counts as vetoed (`owner_questions.py:1478-1490`).
4. No steward hold: the newest report row for the session (the existing selection, `dispatch.py:6605-6615`, which binds steward rows written from another checkout by `worker`) is not a `blocked` row for which `worker_wrote` is false (`owner_questions.py:1587-1595` — covers `--by steward` and the unmarked `--worker <b>` route from another checkout).

`remote_holds(root, branch, oid) -> bool`: `git ls-remote origin refs/heads/<branch>` returns exactly `oid`. An unreadable remote is `False`.

## 3. Review handoff (live)

In `_dispatch_codex._finish` (`:1140-1150`), which keeps its receipt, `attest_commit`, `pushed` flag and the existing recovery and one-shot retry marker (`_dispatch_codex.py:972-977, 1006-1012`; `dispatch.py:7140-7175`):
1. **Before transport:** `revoked(...)` with `oid = attest_commit`. A reason → `pushed: false`, `push_error = "revoked: <reason>"`, no push. The attest commit stays on the branch, exactly as on today's push refusal (`tests/test_dispatch_codex.py:817-833`), so a later legitimate retry still works.
2. **Transport:** today's command with one change: push the attest commit, not `HEAD` — `git push origin <attest_commit>:refs/heads/<branch>` — still a normal, non-force push through the project's hooks (no lease, no URL resolution; Sol r2 #4, #7, refute #6 do not arise). The environment additionally drops every `PROCESS_SKIP*` and removes the template's gate hook IDs (`merge-route`, `process-gates`) from `SKIP`; nothing else changes.
3. **After transport:** `pushed` is true only if Git exited 0 **and** `remote_holds(attest_commit)`; a nonzero exit is a failure even if the remote happens to hold the commit (Sol r2 #3).

In `dispatch.handoff` (`dispatch.py:4918-4955`), the row is still derived from the verdict exactly as today — `review-pass` for an attested pass, `blocked` for an attested block or a non-attested review (Sol r2 #6, refute #1 do not arise). One change: before writing **`review-pass`**, it calls `revoked(...)` and `remote_holds(...)` again; either failing → it writes `blocked` with the reason ("revoked after push: …" or "remote does not hold the attestation") instead. `blocked` rows are never suppressed.

Recovery and retry run through the same `_finish` and `handoff`, so they apply the same checks (Sol r1 #1: recovery = live).

## 4. Execute handoff — `dispatch.py land <branch>` (CLI only)

The steward's manual sequence today is: push the finished branch from its worktree, then `report.py pushed` there, which verifies the remote with `pushed_refusal` (`report.py:458-475`). `land` runs exactly that, behind refuse-only preconditions:

Preconditions (any failure → refuse with the reason; nothing pushed, nothing reported):
1. The session is a supervised `execute` (not `quick`, `dispatch.py:7311-7320`; not `review`).
2. Its `terminal.json` (`_dispatch_codex.py:620-632`) exists, `outcome == "completed"`, `dirty_at_exit` is empty, `head_at_exit` is set; the supervisor process is not alive.
3. Branch ref, worktree `HEAD` and `head_at_exit` are the same commit `oid`; the worktree is clean now.
4. `revoked(root, rec, oid)` is None.
5. Phase base: `start` now records `phase_base` (the value it already computes for `PROCESS_PHASE_BASE`, `dispatch.py:4374-4375`) and `phase_base_known` (false when the origin read failed) in the session record. `land` refuses when `phase_base_known` is false or missing (a record from before the update → "push by hand as before"), and when `oid == phase_base` (no new commit; same rule as `pushed_refusal`).
6. If `remote_holds(oid)` already and a `pushed` row for the branch and `oid` exists → print "already pushed" and stop (Sol r2 refute #8: only after the fresh exact check).

Then, in the worktree: `git push origin <oid>:refs/heads/<branch>` (normal push, hooks run, environment as in §3), followed by `report.py pushed` with `PROCESS_PHASE_BASE=<phase_base>` — the existing verifier writes the row only if the remote contains the commit and the phase made progress. A hook failure is a push failure: no report (#556 Ask 4). `revoked` is checked once more immediately before `report.py pushed`; a reason → no report, `land` exits nonzero with the reason.

A repeated `land` after success hits precondition 6 (#556 Ask 5). No journal, no automatic caller.

## 5. Residual windows (stated, not claimed away)

| Window | Today | After |
|---|---|---|
| Stop/veto/hold that exists before the push | ignored | honoured, no push |
| Stop/veto/hold written while Git is pushing | push lands, success row written | push lands on the **work branch** only; the success row is withheld if the check right before writing sees it |
| Revocation between that last check and the row append (milliseconds, no common lock) | — | row may be written; the chain's own veto row (`dispatch.py:7299`) still reads the veto at the worktree; a steward hold written after the row is newer and wins session selection |
| Hook skipped because the local installation is broken | same as a manual push | same as a manual push (owner parity decision) |

## 6. Acceptance

Tests chosen by importer: `tests/test_publish_guard.py` (new), `tests/test_dispatch_codex.py` (handoff), `tests/test_dispatch.py` (handoff, land, stop, tick), `tests/test_dispatch_chain_table.py` (unchanged), `tests/test_tower.py` (`pushed` refusal unchanged). Full suite in CI.

- **AC-1.** Each guard check 1-4 failing before transport → no push, `pushed: false` with `revoked:` reason, attest commit retained; includes a steward hold written with `--worker <b>` from another checkout without `--by`.
- **AC-2.** Each revocation written after the push and before `handoff` writes its row → `blocked` with the reason, never `review-pass`. An attested block → `blocked` as today, live and after restart.
- **AC-3.** Nonzero push exit with the remote already at the commit → `pushed: false`. Remote unreadable after push → `pushed: false`.
- **AC-4.** `PROCESS_SKIP=gates` and `SKIP=process-gates` inherited → the hook's gate still runs.
- **AC-5.** `land` refuses for: quick execute, review session, missing/failed/interrupted terminal, dirty at exit, live supervisor, head mismatch, dirty now, veto, steward hold, missing or unknown phase base, no new commit; "already pushed" only with a fresh exact remote match; hook failure → no row; green → one push, one `pushed` row, review chain starts (`judge_pushed`, `dispatch.py:7612`).
- **AC-6.** Existing handoff, retry and recovery tests pass unchanged except the push argv (`HEAD` → attest commit); manual fallback, `finish.py` and train tests unchanged; an in-flight legacy receipt (`attested`, `pushed: false`) retries through the guarded `_finish`.
- **AC-7 (rendered projects, T5).** Two rendered synthetic projects — default modules with git hooks, and one without hooks, UI, device, train, test lane or telemetry — run the dispatcher entry points end to end with a scripted fake reviewer and worker: review pass, review block, `land`, chain consumption, and a copier update with an in-flight legacy receipt.

## 7. Tasks

| # | Task | Files | Proof |
|---|---|---|---|
| T1 | `publish_guard.py`: `revoked`, `remote_holds`, environment filter | new | AC-1, AC-4 |
| T2 | `_finish`: guard before, exact-commit push, exit-and-remote rule after | `_dispatch_codex.py:1140-1150` | AC-1, AC-3, AC-6 |
| T3 | `handoff`: guard before `review-pass` | `dispatch.py:4918-4955` | AC-2 |
| T4 | `start` records `phase_base`/`phase_base_known`; `land` command | `dispatch.py` | AC-5 |
| T5 | Rendered-project end-to-end script (two shapes) | `tests/` | AC-7 |
| T6 | Docs: `tower.md` handoff paragraph and the manual-push steps replaced by `land`; release notes | template docs | review |

## 8. Exit rule

If the guarded review push leaks a BLOCKER in both code-review rounds, it is cut and `land` ships alone; if `land` leaks twice, the release does not ship.

## 9. Sources

Earlier drafts of the remote release (2026-12-14) and two Codex Sol rounds; Sol rounds 1 and 2 on this plan (2026-12-15); the v2.133 hold review.

## Review rounds 1-2 (Codex Sol, 2026-12-15) — lead answers

| Finding | Answer |
|---|---|
| r2 #1, refute #2, #3: stop before launch; resume uninterruptible | No process control, no resume engine; stop's effect is the guard (§2-3) and the residual is stated (§5) |
| r2 #2, refute #4, #7: late veto/hold, final remote read | Guard re-checked right before `review-pass`; final remote check is exact equality; remaining milliseconds window stated (§5) |
| r2 #3: equality turns failed push into success | Success needs exit 0 **and** exact remote (§3.3) |
| r2 #4: force lease with grafts | No lease, no force: normal push as today |
| r2 #5, refute #9: hook wiring certification | Not claimed; parity with a manual push (owner decision); skip variables stripped |
| r2 #6, refute #1: attested block | Row still derived from the verdict in `handoff`; only `review-pass` is guarded |
| r2 #7, refute #6: split push URL, URL rewrites | Named `origin` as today; no URL resolution |
| r2 #8: execute completion and baseline | `terminal.json` outcome, exit head, exit cleanliness, supervisor liveness; persisted `phase_base` with `phase_base_known`; legacy records refused (§4) |
| r2 #9, #11: report recovery, rotation | No new report writer or journal; existing receipts and markers |
| r2 #10: AC-8 without the feature | AC-7 runs the dispatcher entry points in both shapes (T5) |
| refute #5: unmarked steward hold | `worker_wrote` semantics (§2.4) |
| refute #8: old `pushed` row | "already pushed" only after a fresh exact remote match |
| r1 findings | Superseded by the narrower design; r1 #12 references fixed |
