# Publication through the dispatcher: one fenced publish step (P) for the review handoff and the execute handoff

tier: 3
issue: #556 (execute handoff); owner goals 2026-12-10 and 2026-12-14 (remote release)
risk: elevated. P replaces the dispatcher's own push of a reviewed work branch and adds the execute handoff. A defect could report `pushed` or `review-pass` after a stop, veto or steward hold (lost stop/veto), or for a commit the remote does not hold, or skip the pre-push gate (false certificate).

Route: plan review Codex Sol, at most 2 rounds; Claude implements; an independent Codex Sol refute of the implementation **before** the first code review, then code review Codex Sol (owner 2026-12-14 "Claude baut, Codex reviewed").
Gate code: `_dispatch_codex.py`, `dispatch.py`, `report.py`, new `publish.py`.

## Decisions and boundaries

- DECISION 2026-12-15 owner: the SSH remote hosts leave this release and come later, after automatic landing has run qualified; the release is "publication through the dispatcher" (roadmap deviation). Supersedes the 2026-12-11 decision placing SSH workers in this release.
- DECISION 2026-12-15 owner: #551 (same-round block clearing) and residual R9 (critical hold) leave this release; each gets its own later attempt. Supersedes the 2026-12-14 decision that this release takes the #551 fix.
- DECISION 2026-12-15 owner: the execute handoff (#556) has the same trust as today's manual push of a finished branch — the project's installed pre-push hook runs exactly as on a manual push, only the commands are run by the dispatcher. There is no separate certification instance owned by the controller. This supersedes #556 Ask 2 ("certification on the configured test lane"); Asks 1, 3, 4, 5 stand.
- DECISION 2026-12-15 owner: v2.134 is redirected to a structural rebuild of the review and work instructions (one source per rule, rendered per adapter) with the first effect measurement (roadmap deviation).
- DECISION 2026-12-15 owner ("Wir müssen mutig voran gehen"): prefer decisive simplification over cautious layering.
- DECISION 2026-12-14 owner: this release also takes #556 (roadmap deviation).
- Owner direction 2026-12-15: hard mechanics only where a wrong step is irreversible or loses a veto or stop; everything else is model judgment.
- **Lead, early-cut after plan round 1 (pre-set rule: a part that leaks in two consecutive rounds is narrowed or cut).**
  - **J (JSON reviews) leaves this release** and moves to v2.134. It leaked in all three plan rounds so far (two earlier, Sol r1 #9 and refute #8 here). A uniform JSON answer for every reviewer is the output half of v2.134's "one source, rendered per adapter", so it is designed there with the instruction source, not as a shadow second invocation here. The 2026-12-14 owner decisions on J (Claude reviewer read-only rights; old self-attesting path removable no earlier than v2.135; J replaces `form-strict` in the activation queue) carry over to v2.134 unchanged.
  - **G4 (automatic fallback) leaves this release.** Manual `dispatch.py fallback` stays exactly as it is, including its own skip publication and rollback (Sol r1 #8). Its automation is planned once P has run.
  - **P does no rollback.** A refused or revoked publication leaves the branch as it is; the existing paths that roll back keep doing so with their existing guards.
- Out of scope and unchanged: landing on the integration branch (`finish.py`, the train), journal pushes (`report.py`, `tidy.py`), lane pushes (`lane.py`), manual fallback, the Claude self-attesting review.

## 1. Goal and the brake it removes

**Review handoff today.** After a supervised (Codex or agy) review, `_finish` (`_dispatch_codex.py:1140-1150`) pushes `HEAD` with no lease, no lock and no check of stop, veto or steward hold; then `dispatch.handoff` (`dispatch.py:4918-4955`) writes `review-pass` or `blocked`. The autopilot retries a failed push once (`dispatch.py:7140-7175`). A stop or veto that arrives between the review result and the push does not prevent the push or the `review-pass` line.

**Execute today (#556).** A supervised execute worker that cannot certify inside its sandbox never pushes; the steward pushes by hand and reports `pushed`.

**Goal.** One function owns the dispatcher's push of a work branch and the success report that follows it. It authorizes before transport, pushes exactly one commit through the ordinary hook, and reports success only if the same authorization still holds afterwards — on the live path and on recovery alike. The execute handoff is the second caller.

## 2. P — the publish step (Hard, live with the update)

`publish.py`: `publish(root, *, kind, branch, invocation, oid, report) -> Outcome`, `kind ∈ {review, execute}`; `resume(root, invocation) -> Outcome`.

### 2.1 Authorization (one function, used three times)

`authorized(root, journal) -> str | None` (None = authorized, else the reason). Every read runs in one sanitized Git context (§2.3). It checks:
1. The session record names `invocation` (`dispatch._record_path`; `stop` removes it, `dispatch.py:5425-5441`).
2. The local branch ref and the bound worktree's `HEAD` both equal `oid`, and the worktree is clean.
3. `veto_state` at `oid` is false; unreadable counts as vetoed (`owner_questions.py:1478-1490`).
4. No steward hold is in force for the branch: the newest report row for the branch is not a `blocked` row written by the steward (`tower.md:385-391`; session selection takes the newest row, `dispatch.py:6605-6615`), and no report row for the branch is newer than the snapshot saved in the journal at step A.
5. The remote branch tip (`ls-remote` on the resolved endpoint, §2.3) is absent, equals `oid`, or is an ancestor of `oid`.
6. `kind=execute` only: §3.2's completion checks.

It is called **(A)** before transport, **(B)** after transport on the live path, and **(B')** in `resume`. A and B/B' are the same function; only step A saves the report snapshot.

### 2.2 Sequence and journal

Journal `<evidence>/publish-<invocation>.json`, `atomic_write_json` (`process_git.py:576`). Fields: `kind, branch, invocation, oid, endpoint, report` (the full report row to write), `report_snapshot` (newest report row id for the branch at A), `push_pid`, `state`, times.

1. Under the slot lock (`dispatch._review_slot_lock`, `dispatch.py:4669`): run **A**. Failure → state `refused` with the reason; nothing is pushed; P ends. Success → state `authorized`, journal written, **lock released**.
2. Transport, outside the lock, so `stop` never waits on a hook: run the push (§2.3) as a child process in its own process group; record `push_pid` and state `pushing` before it starts.
3. Under the slot lock: verify the remote tip equals `oid` (`ls-remote`). Not equal → state `unpublished` (push refused or failed; the reason from Git's output). Equal → run **B**. Failure → state `revoked` with the reason: the work branch holds `oid` on the remote but **no success report is written**. Success → append the stored `report` row, then state `reported`.

`stop` (`dispatch.py:5404-5441`) gains one step under its existing slot lock: if a journal for the session is in `pushing`, it kills `push_pid`'s process group and waits for it before removing the record. Because P releases the lock during transport, this cannot deadlock. A push that completed before the kill is caught by B's check 1 (record gone) → `revoked`.

`revoked` is the honest residual: a stop, veto or hold that arrives while Git is transferring cannot un-push a **work branch** (never the integration branch). It can only, and always does, prevent the success report, so the chain does not advance (`judge_pushed` needs `pushed`, `dispatch.py:7612`; review rows need `review-pass`).

### 2.3 Transport

- **Endpoint.** Resolve `remote.origin.pushurl` (or `url`) once; refuse (`refused: endpoint`) when the push URL and the fetch URL differ or more than one push URL is configured, as the train already does (`train.py:4438-4442`). `ls-remote` and `push` use that one URL.
- **Push.** `git push --porcelain --no-follow-tags --recurse-submodules=no --force-with-lease=refs/heads/<b>:<remote tip read at A, or empty> <url> <oid>:refs/heads/<b>`. Never `HEAD`, never an integration ref: P refuses a branch for which `merge_route.pushes_to_integration` (`merge_route.py:114`) is true.
- **Hook.** No `--no-verify`, no `core.hooksPath` override. Before A, `gate_invoke.hook_wiring_findings` (`gate_invoke.py:450`) must report the project's pre-push enforcement as wired when the project's hook policy requires it; otherwise `refused: hook`. A project whose policy is CI-only pushes without a local hook, exactly as a person would.
- **Environment.** `git_environment()` (`process_git.py:189-222`) with these removed: `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_REPLACE_REF_BASE`, `GIT_CONFIG*`, every `PROCESS_SKIP*`; `SKIP` with the template's registered gate hook IDs (`merge-route`, `process-gates`, per the template's pre-commit config) removed; `GIT_NO_REPLACE_OBJECTS=1`. The same environment serves every read in §2.1.

### 2.4 Recovery

`resume(root, invocation)` (called by the CLI handoff, the autopilot tick and `dispatch.py publish --resume <branch>`), under the slot lock:
- `authorized` / `pushing` with a live `push_pid` → wait for it, then step 3.
- `authorized` / `pushing` with no live process → `ls-remote`: equal to `oid` → step 3 (B'); else → `unpublished`.
- `unpublished` → the autopilot may run A and one new push **once per invocation** (the journal counts attempts; this keeps today's single automatic retry, `dispatch.py:7140-7175`); further attempts only from the CLI (`publish --resume`), as today's manual retry. `--dry-run` never pushes.
- `refused`, `revoked`, `reported` → terminal; resume prints the state and reason.

The commit-to-journal window of the review handoff stays with the existing recovery: `intent.json` and `_committed_attest` (`_dispatch_codex.py:871-931`) still prove that an attest commit belongs to this invocation before P is called. P's journal starts after that proof; an in-flight legacy receipt (`attested`, `pushed: false`) is resumed by calling P with the receipt's `attest_commit`.

### 2.5 Report

P is the only writer of the success row for its kinds: `review-pass` for `kind=review` (moved out of `dispatch.handoff`, `dispatch.py:4918-4955`; `blocked` rows for not-attested reviews stay there) and `pushed` for `kind=execute`. The journal state `reported` is the dedup record, written after the append; on resume in state `pushing`/`authorized` whose remote equals `oid`, P first searches the report file for a row carrying `invocation` and `oid` and skips the append when found. If report rotation (`report.py:269-306`) has removed it, a second row can appear — an accepted MINOR residual (identical content, same invocation; no decision changes).

## 3. Callers

### 3.1 Review handoff (live)

`_dispatch_codex.handoff` keeps verification, attest and its `intent.json` proof unchanged. `_finish` is replaced by `publish(kind=review, oid=attest_commit, report=<the review-pass row>)`. On `unpublished`, the attest commit stays on the branch exactly as today (`tests/test_dispatch_codex.py:817-833`), and the steward's repair-and-retry path works as before. `dispatch.handoff` writes `blocked` for a non-attested review as today and leaves `review-pass` to P.

### 3.2 Execute handoff #556 (CLI live; no automation)

`dispatch.py land <branch>` — run by the steward or controller, as today's manual push is. The person still decides "this run is finished"; the dispatcher does the binding, the push and the report.
- Binding (#556 Ask 1): the session record's supervised execute run has ended (`state` terminal in its done receipt, `_dispatch_codex.py:609-632`), its recorded HEAD equals the branch ref and the worktree is clean.
- Completion checks inside `authorized` for `kind=execute`: `oid` differs from the phase base (`PROCESS_PHASE_BASE` of the run, the same rule as `report.pushed_refusal`, `report.py:471-475`); the remote tip at the run's start is recorded in the session record by `start` (new field `remote_at_start`, "absent" allowed), and the current remote tip equals it or `oid`.
- An existing `pushed` row for the same branch and `oid` (an ordinary worker push) → `land` reports "already pushed" and writes nothing.
- Quick execute (`dispatch.py:7311-7320`) is out of scope: `land` refuses a quick-execute session.
- Holds (#556 Ask 4) are `refused` reasons; nothing is pushed.

## 4. Acceptance

Tests chosen by importer: `tests/test_publish.py` (new), `tests/test_dispatch_codex.py` (handoff), `tests/test_dispatch.py` (stop, autopilot tick, land), `tests/test_dispatch_chain_table.py` (rows unchanged), `tests/test_tower.py` (`pushed` refusal unchanged). The full suite runs in CI, not on the development host.

- **AC-1 (authorization before transport).** Each of §2.1 checks 1-6 failing at A → `refused`, remote unchanged, no report.
- **AC-2 (revocation during transport).** With the push held in a fake slow hook: `stop` returns promptly, kills the push, and no success report appears; an owner veto committed, or a steward hold appended, during the push → `revoked`, no success report, chain does not advance.
- **AC-3 (recovery = live).** Crash after the remote update and before step 3, followed by each of stop, veto, steward hold → `resume` ends `revoked`, no success report. Without revocation → exactly one report row.
- **AC-4 (retry).** Hook refusal → `unpublished`, attest commit retained; autopilot retries once, CLI retries on demand; `--dry-run` pushes nothing.
- **AC-5 (transport).** Inherited `GIT_DIR` of another repository, `GIT_CONFIG_PARAMETERS`, `PROCESS_SKIP=gates`, `SKIP=process-gates`, a replace ref, a differing `pushurl`: P pushes the right repository through the hook or refuses; never skips the gate.
- **AC-6 (execute).** Exit-zero run without a new commit → refused; moved remote since start → refused; dirty tree → refused; prior worker `pushed` for the same `oid` → no second row; green run → one push, one `pushed` row, review chain starts.
- **AC-7 (no change elsewhere).** Manual fallback, the Claude self-attesting review, `finish.py` and the train behave exactly as before (their existing tests unchanged). An in-flight legacy handoff receipt (`attested`, `pushed: false`) resumes through P.
- **AC-8 (rendered projects).** Two rendered synthetic projects — one with git hooks and the default modules, one without hooks, UI, device, train, test lane or telemetry — run their gates green, and a copier update from the previous release with an in-flight legacy receipt resumes it.

## 5. Tasks

| # | Task | Files | Proof |
|---|---|---|---|
| T1 | `publish.py`: `authorized`, journal, transport, verify, report, `resume` | new `publish.py` | AC-1..5 |
| T2 | Review handoff through P; `review-pass` moved into P; legacy receipt resume | `_dispatch_codex.py:1140-1150`; `dispatch.py:4918-4955, 7140-7175` | AC-3, AC-4, AC-7 |
| T3 | `stop` kills an in-flight push | `dispatch.py:5404-5441` | AC-2 |
| T4 | `land` CLI, `remote_at_start` in `start` | `dispatch.py` | AC-6 |
| T5 | Docs: replace the handoff push paragraph in `tower.md`; one paragraph on `land` replacing the manual push steps; release notes | template docs | review |

## 6. Exit rule

If P leaks a BLOCKER in both code-review rounds, the release does not ship. If only the execute handoff leaks twice, it is cut and P ships for the review handoff alone.

## 7. Sources

Earlier drafts of the remote release (2026-12-14) and their two Codex Sol plan rounds; Sol round 1 on this plan (review and refute, 2026-12-15); the v2.133 hold review (inherited Git environment, replace refs).

## Review round 1 (Codex Sol, 2026-12-15): review not-ready, refute refuted — lead answers

| Finding | Answer in this revision |
|---|---|
| Review 1, refute 2: recovery reports after stop/veto/hold | One `authorized` used at A, B and B' (§2.1, §2.4); report row and snapshot stored at A |
| Review 2, refute 1: lock across push; killed dispatcher | Lock released during transport; `stop` kills the push process group (§2.2) |
| Review 3, refute 3, refute 4: rollback erases veto / strands review | P never rolls back; attest commit retained on refusal (§3.1) |
| Review 4: commit-to-journal binding | Existing `intent.json` proof kept; P starts after it (§2.4) |
| Review 5, refute 9: report idempotency | P sole success writer; journal `reported`; search before append; rotation duplicate = MINOR residual (§2.5) |
| Review 6, refute 6: endpoint, env, `SKIP` | One resolved endpoint, sanitized env incl. `SKIP` gate IDs and `GIT_CONFIG*`, hook wiring check, no integration refs (§2.3) |
| Review 7, refute 5: execute completion | Phase-base rule, `remote_at_start`, terminal run, quick execute refused, prior push detected (§3.2) |
| Refute 7: hold before snapshot | Check 4 looks at the newest steward hold, not only new rows |
| Review 8: fallback change | Cut: manual fallback unchanged |
| Review 9, refute 8: J shadow changes Claude launch / hides regressions | Cut: J moves to v2.134 |
| Review 10: tick retry and activation | One automatic retry per invocation kept; no automation, no activation section |
| Review 11: tests, shapes, refute order | §4 names test owners and two rendered shapes; refute before first code review |
| Review 12: residual references | `attest.py` out of scope; #556 Ask 2 superseded explicitly |
