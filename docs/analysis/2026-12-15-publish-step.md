# Publication through the dispatcher: one fenced publish step (P) with JSON reviews, fallback and execute handoff on top

tier: 3
issue: #556 (execute handoff); owner goals 2026-12-10 and 2026-12-14 (remote release, JSON reviews)
risk: elevated. P replaces the dispatcher's own pushes of worker branches. A defect could push past a stop or a veto (lost stop/veto) or report `pushed` for a commit the remote does not hold (false certificate).

Route: plan review Codex Sol, at most 2 rounds; Claude implements; code review and a separate refute by Codex Sol (owner 2026-12-14 "Claude baut, Codex reviewed").
Gate code: `_dispatch_codex.py`, `dispatch.py`, `report.py`, `attest.py` (shard argument only), new `publish.py`.

## Decisions and boundaries

- DECISION 2026-12-15 owner: the SSH remote hosts leave this release and come later, after automatic landing has run qualified; the release is "publication through the dispatcher" (roadmap deviation). Supersedes the 2026-12-11 decision placing SSH workers in this release.
- DECISION 2026-12-15 owner: #551 (same-round block clearing) and residual R9 (critical hold) leave this release; each gets its own later attempt. Supersedes the 2026-12-14 decision that this release takes the #551 fix; the supported #551 route stays the one in the v2.133 release note.
- DECISION 2026-12-15 owner: the execute handoff (#556) has the same trust as today's manual push of a finished branch — the project's installed pre-push hook runs exactly as on a manual push, only without a person. There is no separate certification instance owned by the controller. Supersedes the earlier lead ruling that branch code must not certify its own landing.
- DECISION 2026-12-15 owner: after this release a separate release tightens the process texts (duplicates and long rationales out, no duty removed); removing duties stays with v2.135 and its data.
- Owner direction 2026-12-15: hard mechanics only where a wrong step is irreversible or loses a veto or stop; everything else is model judgment with short wording. Each part below is marked **Hard** or **Judgment**.
- Earlier decisions that still hold: DECISION 2026-12-14 owner: JSON reviews take the place of `form-strict` in the activation queue; `form-strict` stays in shadow. DECISION 2026-12-14 owner: a Claude reviewer has the same read-only rights as the other reviewers by default. DECISION 2026-12-14 owner: the old self-attesting path may be removed once the activation row holds, no earlier than v2.135. DECISION 2026-12-14 owner: this release also takes #556 (roadmap deviation).
- Lead: threat model "accidents, not an attacker". Out of scope and unchanged: landing on the integration branch (`finish.py`, the train), journal pushes (`report.py`, `tidy.py`), lane pushes (`lane.py`).
- Lead (early-cut, applied before review): JSON reviews (J), automatic fallback (G4) and the execute handoff (K) each leaked in both earlier plan rounds. They are narrowed here so that every decision-changing part ships **shadow or manual**; only P and the manual paths through P are live. The upgrade comparison (G1) has no subject without #551/R9 and is cut.

## 1. Goal and the brake it removes

The dispatcher pushes a worker's branch on the worker's behalf at four places, each with its own rules:

| Path | Where | What it checks today |
|---|---|---|
| Review handoff `_finish` | `_dispatch_codex.py:1140-1149` | nothing: `git push origin HEAD:refs/heads/<b>`, no lease, no lock, no stop or veto check |
| Handoff resume after an unpushed attest | `_dispatch_codex.py:972-977, 1006-1012` → `_finish` | same as above |
| Autopilot push retry | `dispatch.py:7152-7172` → `handoff` | head equals the recorded attest commit; one-shot marker |
| Manual fallback | `dispatch.py:4818-4850` | slot lock, ancestor check, rollback with `reset --keep` |

Two of four can push after a stop or a veto, because nothing re-reads them between verification and push (Sol r2 J #1, G #7). Each new caller in the earlier plans (JSON handoff, automatic fallback, execute landing) invented a fifth variant; that was the main blocker class in both rounds.

**Goal.** One function owns every dispatcher push of a work branch. It checks stop, veto and head binding in one place, pushes exactly one commit, writes `pushed` only after the remote holds it, and resumes after a crash without pushing or reporting twice. The three callers become small.

## 2. P — the publish step (Hard, live with the update)

`publish.py: publish(root, *, kind, branch, invocation, base, oid, report_line) -> Outcome` with `kind ∈ {review-attest, fallback-skip, execute}`.

**Journal.** `<evidence>/publish-<invocation>.json`, written with `atomic_write_json` (`process_git.py:576`). States: `prepared → pushing → published → reported`, or `held` (with reason) or `abandoned`. It records `kind`, `branch`, `base`, `oid`, `remote_before` and each transition's time. The existing `intent.json` announce of the handoff (`INTENT`, `_dispatch_codex.py:871-918`) moves into this journal.

**Fence.** Taken under `_review_slot_lock(root, branch)` (`dispatch.py:4669`), which `stop` already takes (`dispatch.py:5405`). The checks differ by kind and are listed honestly:

| Check | review-attest | fallback-skip | execute |
|---|---|---|---|
| The session record still names `invocation` (generalises `_fallback_launch` `:4675-4684`) | yes | yes | yes |
| Local branch ref = `oid` | yes | yes | yes |
| `oid`'s only parent is `base` (the attest commit sits directly on the reviewed head) | yes | yes | — (`base = oid`) |
| Worktree clean | yes | yes | yes |
| `veto_state` at `oid` is false; unreadable counts as vetoed (`owner_questions.py:1478`) | yes | yes | yes |
| Remote tip read now (`ls-remote`) is `base` or an ancestor of `base` | yes | yes | yes |
| Automatic caller: its mode key read again, so a rollback revokes work in flight | — | yes | yes |

Any failed check → `held` with the reason, nothing pushed. For `review-attest`/`fallback-skip`, a held candidate commit is rolled back with the existing `reset --keep <base>` (`dispatch.py:4840-4850`) under the same lock.

**Push.** Exactly one commit, never `HEAD`: `git push --porcelain --no-follow-tags --recurse-submodules=no --force-with-lease=refs/heads/<b>:<remote_before|empty> origin <oid>:refs/heads/<b>` (pattern of `train.py:5460-5463`). Through the project's normal hooks: no `--no-verify`, no `core.hooksPath` override. The environment is `git_environment()` with these removed: every `PROCESS_SKIP*` variable, `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_REPLACE_REF_BASE`, and `GIT_NO_REPLACE_OBJECTS=1` set (the v2.133 hold review showed inherited Git variables redirect `-C` reads). If no pre-push hook is installed while the project's config says one is required, P holds with "hook missing" instead of pushing unchecked.

**After the push.** `ls-remote` must show `oid`; otherwise `held` ("push not verified"). Then P re-reads the local branch ref and the veto under the slot lock. If either moved during the push, P writes no `pushed`/`review-pass` and ends `held` ("changed during push"). The push itself has landed on the **work branch** only — never on the integration branch — and the existing chain still reads the veto at the worktree head (`owner-veto.return` row, `dispatch.py:7299`), so the vetoed work does not advance. This window is stated as the one residual: a veto written during the push is honoured by the chain, not by withholding the push.

**Report.** `report._append_report` (`report.py:303`) gains a file lock and a keyed compare-and-append: `append_once(p, record, key=f"{kind}:{invocation}", expect_newest=<snapshot>)`. If a line with the same key exists, nothing is appended (`reported`). If a hold or stop line for the branch arrived after P's snapshot, P appends nothing and ends `held`; a steward hold written during the push is never buried under a later `pushed`.

**Lock order.** P takes only the slot lock and the report file lock, in that order. It never takes `_owner_record_lock` (that lock already nests the queue lock through `_enqueue_return`, `owner_questions.py:1095-1100`, and drain holds the queue lock around start, `dispatch.py:3484-3489`). The veto is a commit on the work branch, so the ref re-read is enough.

**Recovery.** One entry point, `publish.resume(root, invocation)`, called by the CLI handoff, the autopilot tick and `dispatch.py publish --resume`. It reads the journal and `ls-remote`:
- remote = `oid` → published; write the report through `append_once`; no second push.
- remote = `remote_before` → not published; run the full fence again; push once.
- anything else, or unreadable → `abandoned`; roll back a candidate commit; hold with the reason.

**Shard.** `attest.py` picks its journal shard from `symbolic-ref HEAD` (`attest.py:197`). The candidate stays on the branch, so the shard is unchanged. No attest argument is added.

**Replaces.** `_finish` and its two resume branches; the tick push retry and its marker; the inline push, ancestor check and rollback in `fallback`. Each becomes one `publish`/`resume` call.

## 3. Callers

**J — JSON reviews (narrowed: shadow only in this release).** Hard: schema validation. Judgment: finding wording, notes, report prose.
- A Claude review keeps today's authoritative path (manual `form.py` report and `attest.py`, `review-checklist.md:78-90`). In `shadow`, the Claude reviewer is launched with the version-2 schema (the agy shape, `_dispatch_codex.py:156-163`) and additionally returns JSON. The dispatcher validates it and renders a report into the evidence directory only. It attests nothing, publishes nothing and writes no REVIEW line.
- Shadow compares the rendered report with the committed report of the same invocation: verdict, finding count by severity, AC rows, UI `Usability` line. A difference is a receipt row, never a decision.
- Codex and agy are unchanged except that their handoff publishes through P (`kind=review-attest`).
- Not in this release: `on` mode, dispatcher attestation of a Claude review, the model-pin certificate (Sol r2 J #5), the usability-veto latch across retries (J #2), the `publish-waived:` header (J #6), schema by tier and phase (J #7). They are the decision-changing half of J and need their own reviewed design once the shadow data exists. This closes the false-certificate blockers by not issuing the certificate.

**G4 — fallback (manual through P live; automatic shadow).** Hard: unavailability means `missing`, `auth`, or failed with no readable result; family eligibility as today; a start claim.
- Manual `dispatch.py fallback` keeps its behaviour and publishes through P (`kind=fallback-skip` for self-attesting targets; otherwise the fallback review's own attest commit through `review-attest`). The existing reject–repair–retry test (`tests/test_dispatch_codex.py:1665`) stays green: a held, unpublished candidate is resumable.
- Start claim (Sol G #8 both rounds): the fallback start creates `<evidence>/fallback-<branch>.claim` with `O_EXCL` before launch; a second start sees the claim and refuses. `stop` removes the claim under the slot lock.
- Automatic: the tick writes `would-fallback` receipts only (key `fallback.auto`, default `shadow`; `manual` and `on` are the other values; `on` is refused in this release).

**K — execute handoff #556 (CLI live; automatic shadow).** Hard: P and the holds below. Parity with a manual push: the pre-push hook runs as it would for a person.
- `dispatch.py land <branch>` binds the finished supervised execute run's completion receipt: issue, branch, clean worktree, exact commit, and the remote tip recorded **at start** of the run (new field `remote_at_start` in the session record, written by `start`).
- Holds with a reason and pushes nothing when: the receipt is missing or contradicts the record; the worktree is dirty; the branch ref moved from the receipt's commit; a veto or hold is open; the remote is not `remote_at_start` or an ancestor of the bound commit; the hook fails.
- On success P writes `pushed` with key `execute:<invocation>`; the review chain then starts unchanged (`judge_pushed`, `dispatch.py:7612`).
- Automatic: the tick writes `would-land` receipts only (key `execute.auto`, default `shadow`).
- Not in this release: certification on a separate test lane, a controller-owned sandbox (cut by owner decision; the project's hook is the certification).

## 4. What is simplified

- Four push paths become one function; the push-retry marker file and the separate resume branches disappear.
- The Claude review checklist is **not** extended in this release (J stays shadow). When J goes `on` later, its manual report/evidence/verdict/attest steps are deleted, not kept beside the JSON path.
- No new gate, form field, owner question, report kind or recurring checklist. New config keys: `fallback.auto`, `execute.auto` (both default `shadow`) and `review.json` (default `shadow`, values `off|shadow`).

## 5. Acceptance

Tests chosen by importer; the full suite is not run on the development host.

- **AC-P1 (stop).** A `stop` that completes between verification and push leaves the remote unchanged and the journal `held`; for each of the three kinds.
- **AC-P2 (veto).** An owner veto committed before the fence → nothing pushed. A veto committed during the push → push lands on the work branch, no `pushed`/`review-pass` line, journal `held`, chain holds at the veto row.
- **AC-P3 (steward hold).** A hold line appended during the push → no `pushed` line after it.
- **AC-P4 (crash).** Crash at each journal state, then `resume` from CLI handoff and from the tick: exactly one push, exactly one report line, or `abandoned` with rollback.
- **AC-P5 (remote moved).** Remote moves between fence and push → lease refuses, `held`, candidate rolled back.
- **AC-P6 (environment).** Inherited `GIT_DIR` pointing to another repository, `PROCESS_SKIP=gates`, and a replace ref: P pushes to the right repository through the hook, or holds; never skips the hook.
- **AC-P7 (regression).** Existing handoff, fallback and tick tests pass unchanged except where they assert the old push argv: `tests/test_dispatch_codex.py`, `tests/test_dispatch.py` (fallback, handoff, autopilot, stop), `tests/test_report.py`.
- **AC-J1.** With `review.json=shadow`, a Claude review's committed REVIEW line, attestation and report are byte-identical to `off`; the rendered shadow report and its comparison receipt exist in the evidence directory only.
- **AC-G1.** Two concurrent fallback starts: exactly one launches. `fallback.auto=shadow` changes no tick decision (pinned by a test with the key absent and set to `shadow`).
- **AC-K1.** Each hold reason of §3 K produces no push and a stated reason; a green run pushes once and writes `pushed` once; a second `land` call reports the existing result.
- **AC-K2.** `execute.auto` absent or `shadow` changes no tick decision.

## 6. Activation (later, one at a time, owner decision each)

Each automatic part stays shadow until its receipts qualify, judged from local receipts readable with telemetry off. Join key everywhere: `invocation` → `publish-<invocation>.json`. Missing or unjoinable receipts count as "not qualified".
- `review.json` on: every Claude review in the window has a shadow receipt; 0 verdict disagreements; 0 shadow passes where the committed review blocked.
- `fallback.auto` on: every unavailability row (`record_unavailable`) has a receipt; 0 `would-fallback` where the steward refused or a readable block existed.
- `execute.auto` on: 0 `would-land` where the steward then held or vetoed.
- Order: `review.json` → `fallback.auto` → `execute.auto`. Window: the observation period the project already uses for activation rows; no new fixed pilot length. Rollback is the key.

## 7. Exit rules (pre-set)

- P is the core. If P leaks a BLOCKER in both code-review rounds, the release does not ship.
- If J, G4 or K leaks a BLOCKER in two consecutive rounds, that part is cut from the release and P ships with the remaining callers (Codex/agy handoff and manual fallback always use P).

## 8. Tasks

| # | Task | Files | Proof |
|---|---|---|---|
| T1 | `publish.py`: journal, fence, push, verify, report, resume | new `publish.py`; `report.py` `append_once` | AC-P1..P6 |
| T2 | Handoff and resume through P; drop `_finish`, resume branches, intent announce | `_dispatch_codex.py:954-1149` | AC-P4, AC-P7 |
| T3 | Tick retry and manual fallback through P; start claim | `dispatch.py:4794-4881, 7140-7175` | AC-P7, AC-G1 |
| T4 | `land` CLI, `remote_at_start`, holds, `execute.auto` shadow receipts | `dispatch.py` start, new `land` command | AC-K1, AC-K2 |
| T5 | `review.json` shadow: schema v2 for Claude, render to evidence, comparison receipt | `_dispatch_codex.py` schema/render; `dispatch.py` launch | AC-J1 |
| T6 | Docs: one paragraph each in `tower.md` (publication), `review-checklist.md` (unchanged steps, shadow note); release notes | template docs | review |

## 9. Sources

Earlier drafts and their reviews (not shipped, kept for reference): the three remote-release plan drafts of 2026-12-14 and two Codex Sol rounds on them; the v2.133 hold review (inherited Git environment, replace refs).
