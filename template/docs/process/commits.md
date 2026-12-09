# Commits & Branching

## Message format

Conventional Commits: `type: imperative subject` where `type` is one of
`feat | fix | docs | refactor | test | chore | perf`. Subject under 72 characters,
imperative mood, no trailing period. Body (optional) explains *why*, wraps at ~72.
Name the plan slug or issue when the commit implements planned work — that
is what lets `git log --grep` correlate commits with the story/plan/review
chain. How an issue is named decides what it means: `(#N)` at the end of the
subject and a closing word anywhere in the message (`Closes #N`, `Fixes #N`,
`Resolves #N`) **claim** #N — the review gate then asks this push for #N's
plan and its review, wherever that plan lives (active, archived, already on
main). A mere reference is `see #N` in the subject or body; it claims nothing.

**A fix for a defect that escaped earlier work names its origin** in a
trailer: `Regression-of: #N` (the issue whose merged change introduced it;
several trailers for several origins). It is the one link from a follow-up
defect back to the work and the process version that produced it — the
telemetry module's `process_kpis.py flow` counts it as an escape of `#N`,
measured instead of guessed from file overlap (`docs/process/optimization.md`).
Name the origin only when it is known; a guess is worse than none.

## Atomicity

One logical change per commit. No multi-feature commits. A commit that touches tests
and implementation for the same behavior is atomic; a commit that mixes two unrelated
behaviors is not. A skipped gate or deliberately dropped scope is named in the body
(e.g. `skipped review: <reason>`).

**Push at coherence points, not per commit.** Atomicity is a property of
commits; pushing is a sync decision. The push-time gates price the *pushed
range* (diff against the merge base), so five coherent commits in one push
cost one gate run instead of five — batch by task group or review round.
Three honest bounds on batching: push before building a review bundle (the
verdict binds to the pushed head), push before a session ends (unpushed work
in an ephemeral environment is lost work), and push often enough that
parallel sessions see your claims and progress on the remote.

Process bookkeeping (journal entry, plan checkboxes, state file) rides in the
work's commit or one adjacent commit — never a chain of per-step `record`/
`reconcile` commits. Evidence that changes no tracked artifact (logs, screenshots,
verification output) goes to the issue or PR as a comment, not into the history.

## Branching

No direct commits to the main branch. The invariant is *isolation*: one feature
branch per effort, no cross-contamination between parallel efforts. A feature branch
is the default — and it lives **days, not weeks**: the further a branch drifts from
main, the more the merge costs and the later the gates see the work (the small-batch
finding behind trunk-based development). A branch that keeps growing is a scope
signal — split the work, merge what is green. Git worktrees are one isolation technique for when several agents or
tasks share a single machine and clone — separate clones, sessions, or sandboxes
satisfy the invariant just as well; the mechanism is the environment's choice. How
parallel efforts stay contention-free during execution and serialize at the merge is
in `journal-state-plans.md` (Parallel efforts).

## Merging

Merge only after the tier's review gate has passed (mandatory rule 7). Two
equivalent routes:

- **Local:** **archive the plan** → fetch → rebase → gate → `merge --ff-only` → push.
  A repository without any remote has nothing to fetch or push: rebase onto the
  local default branch, run the gates with the merge target
  (`PROCESS_PUSH_TARGETS=refs/heads/<default>` — no pre-push runs them), merge
  `--ff-only`, delete the branch. `finish.py --apply` does exactly that.
  A **quiet** range — bookkeeping and inert paths only, an image or a note
  (`testing.md`, "Inert changes") — takes the same route without a test run:
  branch, commit, `finish.py --apply`, no `--tests`, no train.
- **Hosted (PR/MR):** open a pull/merge request; the review gate runs as the PR
  review plus the `process-gates` CI job, and a linear-history merge ("rebase and
  merge" or a fast-forward-only setting) is the `--ff-only` equivalent. Where the
  platform enforces squash merges, atomicity shifts up one level: one logical
  change per PR. **Archive the plan in the last commit on the branch, before merge.**
  Without a CI adapter, or with `ci.github: manual` (workflows by hand only),
  neither route carries a hosted job: on the PR route
  too, the gate run is the pre-push hook on the gate host, and the platform's
  merge button passes no hook — it is no merge route.

**Archiving the plan is a merge step, not an afterthought.** The last commit on
the feature branch (before merge) moves the plan file from `.process-work/plans/`
to `.process-work/plans/archive/` — this is what the review-presence gate keys on
(`journal-state-plans.md`): it scans only the archive, so a Tier 2+ plan left in
the active directory is never presence-checked. Do it before the merge, while you
can still commit on the branch; archiving after the merge would need a direct
commit to the main branch, which the branching rule (and the `git-hooks`
pre-commit) forbid. With the `telemetry` module, `finish.py --apply` writes one
bookkeeping commit right before it, in the same run: `docs: record cost — #<issue>`,
the work's `COST` lines per phase in the journal (wall time including waits;
none for a work without a dispatch record or an issue in its branch name —
`journal-state-plans.md`). The archive commit stays the last.

**Spec-dir plans (`specs/<feature>/plan.md`) do not archive — their merge
boundary is the fully-ticked `tasks.md`.** The presence question is the same:
a spec dir whose tasks are all ticked and whose plan declares Tier 2+ needs
its clearing REVIEW pass before merging — `finish.py` blocks on it, the
review gate notes it. Post-merge, `publish_and_prune.py <feature-dir>`
publishes the outcome and clears the working set; a landscape of fully-ticked
spec dirs is the speckit shape of the residue this section forbids.

**Merge leaves no residue.** Delete the remote feature branch once it is
merged (enable GitHub's *Automatically delete head branches*, or run a
cleanup workflow), and remove the worktree that carried it
(`git worktree remove <path>`, then `git worktree prune`) — a landscape of
dead branches and orphaned worktrees is where the next agent picks the wrong
base. Retarget a PR stacked on the branch before deleting it — GitHub closes
a PR whose base vanishes. `scripts/process/tidy.py` measures the residue (merged remote
branches, finished spec directories, old archives, worktrees of merged
branches with their size) and `--apply` removes
the safe part — the fallback for a platform without auto-delete or a
cleanup workflow that does not run.

A stacked branch keeps its review records once its parent lands: a REVIEW
line whose base is the parent's tip stays valid after the parent reaches the
integration branch — also when the parent was rebased or squashed before it
landed, as long as the landed change is provably the same (an equal patch
digest of the landed range on the remote-tracking integration ref, still
there) and the child's reviewed head has not merged the integration branch
since. A parent that gained commits after the child forked and landed them
in one squash or merge, a landing that was edited or reverted, or a child
head that merged main needs a rebase onto the integration branch or a new
review. (A fast-forward landing puts each parent commit on main on its own;
there a later parent commit reads as a change landed after the parent.) Only the gate's and the train's
reading of existing records is relaxed; attest and the review bundle still
write a new round from the new fork point.

The whole tail — archive, merge, branch delete, worktree removal,
publish/prune — is checkable as one verdict: `scripts/process/finish.py`
(`/finish`) verifies the branch is done (clearing pass for the plans **this
branch owns** — carried in its commits or claimed by its issue references —
green gates, runnable hooks, clean tree) and prints the remaining steps in
order. It names a gate suite that *cannot start* apart from one that ran red,
and a registered hook that cannot run counts as a missing check, which is a
blocker, never a skip. With `--apply` it executes the deterministic part
itself — the cost commit where the telemetry module records one, archive
commit, rebase, and (only behind the batch's full suite,
`--tests` — the `merge_suite` — or `--tests CMD`; `--tests-passed` only without a `merge_suite`) the ff-only merge, push and branch
delete — so the tail is one command, not a transcript to retype. Without any
remote (`git remote` prints nothing) the merge is local: the gates run with the
merge target before the fast-forward, nothing is pushed, no merge certificate is
written (its only reader is the pre-push), and the merged branch is deleted;
`--tests-passed` is refused there (no pre-push runs the suite behind it); a
left-over tracking ref the gates anchor on (`origin/main`) blocks until removed
with `git branch -r -d`. A repository with any remote, even one not named
`origin`, keeps the push route. The tail failures it guards
against (merge without clearing pass, plan never archived, residue left
behind) were all observed in production; prefer the checker over improvising
the ritual from memory.

What a merged state becomes for consumers — version, changelog, tag — is the
release ritual: `docs/process/releases.md`.

When the optional `git-hooks` module is installed, a `pre-commit` hook enforces the
no-direct-main rule locally (bypassable for automation, and for the one-time
onboarding/baseline commit, via `SKIP=no-commit-to-branch`).
