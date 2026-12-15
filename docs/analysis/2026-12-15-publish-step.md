# Publication through the dispatcher: guarded review push and the execute handoff (#556)

tier: 3
issue: #556 (execute handoff); owner goals 2026-12-10 and 2026-12-14 (remote release)
risk: elevated. The plan adds refuse-only checks to the dispatcher's existing review push (the `land` command for the execute handoff was CUT, owner 2026-12-15). A defect could still let a success report through after a stop, veto or steward hold (lost stop/veto) or report `pushed` for a commit the remote does not hold (false certificate).

Route: plan review Codex Sol — round 3 by owner decision (cap lifted once, 2026-12-15); Claude implements; an independent Codex Sol refute of the implementation **before** the first code review, then code review Codex Sol.
Gate code: `_dispatch_codex.py`, `dispatch.py`, new `publish_guard.py`.

## Decisions and boundaries

- DECISION 2026-12-15 owner: "#556 streichen, Rest fertig" — land (#556) cut after code round 3 (early-cut rule); guarded review push ships; fixes re-checked by Codex without a full round.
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
- **Execute handoff (#556) — CUT (owner 2026-12-15).** The steward still pushes a stalled finished run by hand and reports `pushed`.

What the plan does **not** claim: it does not recall a push already in flight, does not serialize against owner or report writers, and does not certify that a hook ran. These are today's properties of a manual push as well; §5 lists the residual windows.

## 2. The guard (Hard, refuse-only)

`publish_guard.py: revoked(root, rec, oid) -> str | None` — None means no revocation seen; otherwise the reason. Local reads only, in `git_environment()` (`process_git.py:189-222`); every network read happens **before** it. It checks:
1. The session record at `_record_path(root, branch)` exists and names the same `invocation` as `rec` (`stop` removes it under the slot lock, `dispatch.py:5404-5441`).
2. The bound worktree's symbolic `HEAD` is `refs/heads/<branch>`, it and the local branch ref equal `oid`, and the worktree is clean.
3. `veto_state` at the worktree is false; unreadable counts as vetoed (`owner_questions.py:1478-1490`).

The review guard does **not** read steward holds (round 3: the controller's own failure row would read as one and break the retry). A steward hold before a review push is handled as today. (CUT: `land` would have checked holds itself, §4.)

`remote_tip(root, branch) -> str | None`: `git ls-remote origin refs/heads/<branch>` (fully qualified, exact ref), the OID or None when absent or unreadable.

**Commit points under the slot lock.** The final `revoked` check and the action it authorizes run under `_review_slot_lock(root, branch)` (`dispatch.py:4669`), which `stop` holds while it removes the record: (a) final check + **spawning** the push process, then the lock is released while Git runs; (b) final check + **appending** a success row. So a completed `stop` is never followed by a push start or a success row. The veto writer does not take this lock; its residual is in §5.
## 3. Review handoff (live)

In `_dispatch_codex._finish` (`:1140-1150`), which keeps its receipt, `attest_commit`, `pushed` flag and the existing recovery and one-shot retry marker (`_dispatch_codex.py:972-977, 1006-1012`; `dispatch.py:7140-7175`):
1. **Before transport, commit point (a):** `revoked(...)` with `oid = attest_commit`. A reason → `pushed: false`, `push_error = "revoked: <reason>"`, no push. The attest commit stays on the branch exactly as on today's push refusal (`tests/test_dispatch_codex.py:817-833`), so a later legitimate retry still works.
2. **Transport:** `git push --no-follow-tags --recurse-submodules=no origin <attest_commit>:refs/heads/<branch>` — a normal, non-force push through the project's hooks with the dispatcher's existing branch-only options (`dispatch.py:4839-4840`). The environment additionally drops every `PROCESS_SKIP*` and removes the template's gate hook IDs (`merge-route`, `process-gates`) from `SKIP`.
3. **After transport:** `pushed` is true only if Git exited 0 **and** `remote_tip == attest_commit`. A nonzero exit is a failure even if the remote happens to hold the commit. A zero exit with an unreadable remote records `pushed: false, verify: "unreadable"`; the existing one-shot retry then re-reads the remote first and, on an exact match, marks it pushed without a second push.

In `dispatch.handoff` (`dispatch.py:4918-4955`), the row is derived from the verdict exactly as today — `review-pass` for an attested pass, `blocked` for an attested block or a non-attested review. One change: `review-pass` is appended at commit point (b) — `revoked(...)` under the slot lock, then the append. A reason → `blocked` with "revoked after push: <reason>". No second remote read (the receipt already proved the exact tip). `blocked` rows are never suppressed.

Recovery and retry run through the same `_finish` and `handoff`, so they apply the same checks.

## 4. Execute handoff — `dispatch.py land <branch>` (CLI only) — CUT (owner 2026-12-15, after code round 3)

The steward's manual sequence today is: push the finished branch from its worktree, then `report.py pushed`. `land` does the same for an eligible session; the manual route stays documented and valid for every other session (legacy records, non-supervised execute, quick execute).

`land` takes a per-invocation lock (`<evidence>/land.lock`, `FileLock`) for its whole run, so two callers serialize; its durable state is `<evidence>/land.json` (`atomic_write_json`): `{oid, transport: "ok"|"failed"|null, reported: bool}`, which survives report rotation.

Preconditions (any failure → refuse with the reason; nothing pushed, nothing reported):
1. A current local session record for a supervised `execute` with a valid issue and branch (not `quick`, `dispatch.py:7311-7320`).
2. The validated receipt from the existing reader `terminal(rec)` (`_dispatch_codex.py:451-475`; it rejects foreign invocation or identity and nonzero exit with `completed`): `outcome == "completed"`, `dirty_at_exit` empty, `head_at_exit` set; the supervisor is not alive.
3. `head_at_exit == oid`, and §2 checks 1-3 hold (symbolic `HEAD` on the branch, clean, no veto).
4. Holds: the newest report row for the session (existing selection, `dispatch.py:6605-6615`) is not a `blocked` row that is a steward hold (`worker_wrote` false, `owner_questions.py:1587-1595`) and not a worker `blocked --class decision` row. A worker's own non-decision `blocked` row (the #556 case: certification failed in the sandbox) does not stop `land`.
5. Phase base: `start` now records `phase_base` and `phase_base_read` ∈ {`ref`, `absent`, `unreadable`} from one exact `ls-remote origin refs/heads/<branch>` at phase start (distinguishing a missing ref from an unreadable origin, which `phase_base()` collapses, `dispatch.py:426-429`). `land` refuses for `unreadable` or a record without the field, and when `oid == phase_base`.
6. Remote state, read **before** the final check: `remote_tip`. Allowed: equal to `phase_base` (or absent when `phase_base_read == absent`) → transport; equal to `oid` → only if `land.json` says `transport: "ok"` for this `oid` (restart after a successful push) → skip to reporting; equal to `oid` without that record, or anything else → refuse "remote moved or already published outside land — verify and report by hand".

Transport, at commit point (a) under the slot lock: final `revoked` check, spawn `git push --no-follow-tags --recurse-submodules=no origin <oid>:refs/heads/<branch>` from the worktree (hooks run, environment as in §3), release the lock, wait. Record `transport` in `land.json`. Nonzero exit → no report (#556 Ask 4).

Reporting: read `remote_tip`; it must equal `oid` exactly. Then at commit point (b): final `revoked` check and hold check 4, then append the `pushed` row through the report module with the explicit issue, branch and head `oid` pinned (not `report.py pushed`, whose ancestry rule fits a manual report), then `reported: true` in `land.json`. A rerun with `reported: true` prints "already pushed" (#556 Ask 5). A crash between append and `reported` can produce one duplicate row on rerun — stated residual, no decision changes (identical content).

## 5. Residual windows (stated, not claimed away)

| Window | Today | After |
|---|---|---|
| Stop/veto/hold that exists before the push | ignored | honoured, no push |
| Stop/veto/hold written while Git is pushing | push lands, success row written | push lands on the **work branch** only; the success row is withheld if the check right before writing sees it |
| Stop | push and row regardless | a completed stop is never followed by a push start or success row (slot lock commit points) |
| Owner veto between the final check and the append (no common lock) | — | row may be written; the chain's veto row (`dispatch.py:7299`) still reads the veto at the worktree |
| Steward hold before a **review** push | ignored | ignored as today (the review guard does not read holds) |
| Hook skipped because the local installation is broken | same as a manual push | same as a manual push (owner parity decision) |
| `start` replaces the session between the final identity check and the row append | — | residual, pre-existing (the old code pushed with no lock at all), not made worse: the old run's row may be read by the replacement |
| Attest OID read from the branch right after the attest subprocess returns | — | residual: a same-parent amendment in that window would be persisted as the attest commit; needs concurrent local tampering |

## 6. Acceptance

Tests chosen by importer: `tests/test_publish_guard.py` (new), `tests/test_dispatch_codex.py` (handoff), `tests/test_dispatch.py` (handoff, stop, tick), `tests/test_dispatch_chain_table.py` (unchanged), `tests/test_tower.py` (`pushed` refusal unchanged). Full suite in CI.

- **AC-1.** Each guard check 1-3 failing before transport → no push, `pushed: false` with `revoked:` reason, attest commit retained. A hook refusal, then hook fixed → manual and autopilot retry publish the same attest commit (the controller's own `blocked` row does not stop it). A `stop` completed during the remote probe → zero push starts.
- **AC-2.** A veto written after the push and before commit point (b) → `blocked` with the reason, never `review-pass`. A stop or replacement seen there (lead AC change, code round 2) → never `review-pass` and no branch row at all: the reason and the row the run would have written are audited in that invocation's `handoff.json` (`unreported`), so a replacement session never reads them as its own; the same holds for every handoff append (a stopped run's hook-failure `blocked` included). An attested block → `blocked` as today, live and after restart. Zero exit with an unreadable remote → retry re-reads and reports without a second push.
- **AC-3.** Nonzero push exit with the remote already at the commit → `pushed: false`. Remote unreadable after push → `pushed: false`.
- **AC-4.** `PROCESS_SKIP=gates` and `SKIP=process-gates` inherited → the hook's gate still runs.
- **AC-5. CUT (land, owner 2026-12-15).** `land` refuses with zero pushes and zero rows for: quick execute, review session, missing/failed/interrupted receipt, foreign invocation, missing identity, `completed` with nonzero exit, dirty at exit, live supervisor, head mismatch, detached `HEAD` at the same OID, dirty now, veto, steward hold (marked and unmarked), worker decision block, unreadable or missing phase base, no new commit, remote moved or advanced to a descendant, remote at `oid` without a `land` transport record. Concurrent callers → one push, one row. Crash after push before report → rerun reports without pushing. Hook failure → no row. `push.followTags=true` with an annotated tag → tag not published. Green → one push, one `pushed` row with the pinned head, review chain starts (`judge_pushed`, `dispatch.py:7612`). A worker's non-decision `blocked` row does not stop `land`.
- **AC-6.** Existing handoff, retry and recovery tests pass unchanged except the push argv (`HEAD` → attest commit); manual fallback, `finish.py` and train tests unchanged; an in-flight legacy receipt (`attested`, `pushed: false`) retries through the guarded `_finish`.
- **AC-7 (rendered projects, T5).** Two rendered synthetic projects — default modules with git hooks, and one without hooks, UI, device, train, test lane or telemetry — run the dispatcher entry points end to end with a scripted fake reviewer and worker: review pass, review block, chain consumption, and a copier update with an in-flight legacy receipt (CUT: `land`; the execute phase is pushed and reported by hand in these tests).

## 7. Tasks

| # | Task | Files | Proof |
|---|---|---|---|
| T1 | `publish_guard.py`: `revoked`, `remote_holds`, environment filter | new | AC-1, AC-4 |
| T2 | `_finish`: guard before, exact-commit push, exit-and-remote rule after | `_dispatch_codex.py:1140-1150` | AC-1, AC-3, AC-6 |
| T3 | `handoff`: guard before `review-pass` | `dispatch.py:4918-4955` | AC-2 |
| T4 | CUT (owner 2026-12-15): `start` records `phase_base`/`phase_base_known`; `land` command | `dispatch.py` | AC-5 |
| T5 | Rendered-project end-to-end script (two shapes) | `tests/` | AC-7 |
| T6 | Docs: `tower.md` handoff paragraph; (CUT: `land` added as the steward action for eligible sessions, the manual route kept for the rest); release notes | template docs | review |

## 8. Activation

The guarded review push is a live correction of an existing path. (CUT: `land`, the manual steward command.) Automatic landing is **not** activated by this release; a later plan defines its baseline, denominator, minimum sample, window, rollback and decision owner, counting recovered stalled handoffs, false successes, duplicate reports and missed revocations.

## 9. Exit rule

If the guarded review push leaks a BLOCKER in both code-review rounds, it is cut. (`land` leaked in every round and was CUT after code round 3, owner 2026-12-15.)

## 10. Sources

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

## Review round 3 (Codex Sol, owner-lifted cap) — lead rulings, binding; no further plan round

| Finding | Ruling |
|---|---|
| r3 #1, refute #1: own failure row read as steward hold | Review guard reads no holds; holds before a review push as today (§2, §5) |
| r3 #2: stop during network wait | Network reads first; final check + spawn / append under the slot lock (§2 commit points) |
| (CUT) r3 #3, refute #4: `land` reports a different tip | Exact full-ref equality before the row; row written with pinned head, not `report.py pushed` (§4) |
| (CUT) r3 #4, refute #5: restart and concurrency | Per-invocation lock and `land.json`; restart reports without pushing; duplicate-after-crash residual stated |
| r3 #5: receipt validation | Existing `terminal(rec)` reader (§4.2) |
| r3 #6: docs and phase base | Manual route kept; `phase_base_read` distinguishes absent/unreadable |
| r3 #7: activation | §8: live correction + manual command; automation needs its own plan |
| refute #2: transient remote read | `verify: unreadable` → retry re-reads, no second push |
| (CUT) refute #3: worker decision block | `land` refuses on a worker `blocked --class decision` row |
| refute #6: detached HEAD | Symbolic `HEAD` check (§2.2) |
| refute #7: follow tags | `--no-follow-tags --recurse-submodules=no` |

Remaining risk is carried into implementation: refute before the first code review, code review max 2 rounds, exit rule §9.
