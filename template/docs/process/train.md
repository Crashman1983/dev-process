# The merge train — one full suite per batch

Every finished branch paying its own full run and its own deploy is the
most expensive shape parallel work can take: thirteen agents, thirteen
suites, thirteen deploys. The train collects finished branches and merges
them as one batch behind **one** full suite at a good moment
(`scripts/process/train.py`; `testing.md`, "one full run per batch").

    uv run scripts/process/train.py plan                       # who may board, why not, ready?
    uv run scripts/process/train.py run [--suite "<full suite>"] --deploy "<deploy>" --push

## Where the train runs

The root worktree is the checkout that starts the train. Keep it clean and on
the integration branch. Use the main checkout itself or give the train a
dedicated, **locked linked worktree** (the train home). To create a home,
switch the main checkout to a work branch or detach it, then run these
commands from the main checkout. Replace `<main>` with its directory name
and `<integration>` with its integration branch, usually `main`.

```sh
git worktree add "../<main>-train-home" "<integration>"
git worktree lock --reason "train home" "../<main>-train-home"
```

Git allows the integration branch in one worktree at a time. The home owns
that branch, and `finish.py --apply` fast-forwards it when it is clean. Point
each scheduler, script and steward session that launches the train at the
home. If dispatch sets `max_worktrees`, budget one slot for it.

The home shares the report ledger, the train lock and the train history
through the Git common directory. A separate clone has its own ledger, so
approvals and holds from the main checkout never reach it (#509). The red ledger
is per worktree. The home reads its own red ledger at departure and runs the
process gates on the combined tree before merging.

A project can commit `"train_worktree": true` in
`docs/process/testing.local.json` to require a linked worktree. A main worktree
reads the declaration at committed HEAD before planning, including in a sparse
checkout. An invalid declaration or a true value in a main worktree causes
exit 2. A clone whose HEAD predates the declaration still needs to be retired.
Linked worktrees require a Git worktree lock with either value or with the
key absent. Start the train with `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`,
`GIT_COMMON_DIR` and `GIT_OBJECT_DIRECTORY` unset.

Reserve `<root>-train` and `<root>-train-preboard` for the train. Before a batch
starts, Git must clear any previous staging tree and, when preboard is
enabled, any previous probe tree. An occupant must be a registered `train/*`
worktree whose on-disk Git metadata matches this repository's registration.
A symlink, an unrelated occupant, a missing directory that Git still lists
or a Git removal failure causes exit 2 before the batch. Move an unrelated
occupant aside or resolve the Git registration or removal error before retrying.

### Migrate a separate train clone

Have the steward supervise the cutover. Use absolute paths for `MAIN` (the
main checkout), `OLD` (the old clone) and `HOME_WT` (the new home).

1. Confirm why the project used a separate clone and raise any requirement
   the home cannot meet on #509. Update the process scripts in every checkout
   that reads `testing.local.json` before committing the new key.
2. Disable the old scheduled, queued and manual launchers. Disable the old
   clone's hooks, including hooks reached through `core.hooksPath`, without
   changing hooks used by another checkout. Confirm from the process list and
   launchers that all old train invocations have exited, including fetch and
   planning. With launches disabled, cross-check the lock in the old clone's
   common directory. A missing lock skips only this cross-check.

   ```sh
   OLD_COMMON=$(git -C "$OLD" rev-parse --path-format=absolute --git-common-dir) || exit 1
   OLD_LOCK="$OLD_COMMON/process-train/train.lock"
   if [ -e "$OLD_LOCK" ]; then
       flock -n "$OLD_LOCK" true || exit 1
   fi
   ```

3. Inventory the old train's effective holds with this command. Repeat it
   with `"$MAIN"` in place of `"$OLD"` to verify the reissued holds later.

   ```sh
   python3 -B - "$OLD" <<'EOF'
   import json
   import sys
   from pathlib import Path

   root = Path(sys.argv[1]).resolve()
   sys.path.insert(0, str(root / "scripts/process"))
   import tower

   print(json.dumps({worker: record.get("note", "")
                     for worker, record in sorted(tower.train_holds(root).items())},
                    indent=2))
   EOF
   ```

   Before moving the clone aside, push the held branches to origin so the
   held commits are available to the new home. Confirm origin contains
   the held tips, including origin-only parents and work whose local copy
   is behind. Resolve a divergent branch with its owner before proceeding.
   Fetch in the main checkout. Reissue each hold that still applies from
   there with `python3 scripts/process/report.py blocked --class other --by steward --worker <branch>
   --note "<reason>"`. Choose the applicable class from `decision`, `form`,
   `red`, `wait`, `infra`, and `other`. Check the destination inventory for each branch and
   reason. Have workers issue a fresh `review-pass` in the main checkout where
   one is needed.
4. Create and lock the home as above. Set up its environment and re-install
   the project's pre-push hook there. If the project uses the template's
   hook setup, run `python3 scripts/process/install_hooks.py` after installing
   its pre-commit hooks. Increase the dispatch limit if needed.
5. Move the old clone aside, for example to `"$OLD.retired"`, and retain it
   so its local work stays readable. Commit the declaration through the
   normal route and fast-forward the home to the integration tip on origin.
   Repoint every launcher and leave it disabled during verification.
6. With an eligible candidate available, run this check in the home's
   Python environment. It verifies the old path is absent, the home shares
   the main checkout's Git common dir, the home is locked and current with
   origin, HEAD declares the key and a dry run announces departure.

   ```sh
   python3 - "$MAIN" "$HOME_WT" "$OLD" <<'EOF'
   import json
   import os
   import subprocess
   import sys
   from pathlib import Path

   main, home = (Path(arg).resolve() for arg in sys.argv[1:3])
   old = os.path.abspath(sys.argv[3])

   def git(root, *args):
       return subprocess.run(["git", "-C", root, *args], check=True,
                             capture_output=True).stdout

   def common(root):
       path = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
       return Path(os.fsdecode(path.removesuffix(b"\n"))).resolve()

   if os.path.lexists(old):
       raise SystemExit("the old clone is still at its path")
   if main == home or common(main) != common(home):
       raise SystemExit("the home must be a linked worktree of the main checkout")
   listing = git(main, "worktree", "list", "--porcelain", "-z")
   for entry in listing.split(b"\0\0"):
       path, *fields = entry.split(b"\0")
       if (path.startswith(b"worktree ")
               and Path(os.fsdecode(path[9:])).resolve() == home
               and any(field == b"locked" or field.startswith(b"locked ") for field in fields)):
           break
   else:
       raise SystemExit("the home is not locked in the main checkout's worktree list")
   branch = os.fsdecode(git(home, "symbolic-ref", "--short", "HEAD")).strip()
   git(home, "fetch", "-q", "origin")
   git(home, "merge-base", "--is-ancestor", f"refs/remotes/origin/{branch}", "HEAD")
   blob = git(home, "show", "HEAD:docs/process/testing.local.json")
   if json.loads(blob).get("train_worktree") is not True:
       raise SystemExit("the home's HEAD does not declare train_worktree")
   run = subprocess.run([sys.executable, "scripts/process/train.py", "run", "--dry-run", "--force"],
                        cwd=home, stdout=subprocess.PIPE, text=True)
   print(run.stdout, end="")
   if run.returncode or "train: dry run — no merge, no suite" not in run.stdout.splitlines():
       raise SystemExit("the home did not announce a dry-run departure")
   print("ok")
   EOF
   ```

7. Once the check passes and the steward verifies each reissued hold in
   `tower.train_holds` from the main checkout, re-enable the repointed launchers.

## Comparison week

Run `python3 scripts/process/train.py depart [--root PATH]` from the existing
integration checkout. The command records whether the current board would
depart. It uses the same eligibility rules as the manual train, then labels
passengers with a changed `migration`, `migrations`, `data`, `secret` or
`secrets` path component as `would hold`. The match ignores case and covers
both sides of a committed rename. These passengers stay off the comparison
board. The thresholds are `PROCESS_TRAIN_MIN` (default 3) and
`PROCESS_TRAIN_MAX_WAIT_H` (default 4). A busy lane other than `scoped` or a
red gate ledger can delay the comparison decision.

The command refreshes origin branch and published-report refs when origin is
configured. It appends one JSON line to
`<git-common-dir>/process-train/comparison.jsonl` under the manual train's
lock. Each row has `kind: "comparison"`, a UTC `timestamp`, the `trigger`,
the pinned `base_sha`, `candidates` with their SHAs, eligibility, reasons
and `would_hold` paths, and the `would_depart` result and `reason`.
The trigger identifies a scheduled or terminal `depart`, or a review-pass
`offer` with the branch and exact origin tip. An origin-only branch can
trigger a comparison. The candidates still come from locally represented
branches. A report that has yet to be published cannot supply a remote hold.

Exit 0 means the comparison row was recorded, including an empty or waiting
board. Exit 75 means the train lock was busy. Exit 2 means the comparison
was refused. During comparison, departures use the manual train, with
deploy an explicit owner decision. The comparison record supplies no gate
evidence.

To collect a week of comparisons with the systemd user timer:

1. Follow the [tower guide](tower.md) to install the project-local user timer
   and paired departure oneshot service. Set `PROCESS_TRAIN_HOME` in both
   services to the absolute path of this project's existing integration
   checkout, locked if linked. Keep `SuccessExitStatus=75` in the units.
2. Verify a new comparison row in the common-directory record after a
   scheduled tick. Check the departure unit's journal and both timer
   registrations with `systemctl --user list-timers`.
3. Keep the comparison rows for one week and review departures, path holds,
   threshold waits and lane waits alongside manual use.

### Arm and disarm the train

Confirm that the same direct origin endpoint served the comparison week.
Use one identical fetch and push URL, with direct HTTPS, `ssh://` or the
canonical absolute path of a local repository. Before arming, check the
standalone installer hook, commit the merge suite configuration and leave
both the staging and preboard worktree paths unused. Split or rewritten
origins, wrapped hooks, configured preboard checks and existing staging
checkouts use the manual train.

Run `uv run scripts/process/train.py arm --why "<reason>"` from the train
checkout on a terminal, read the preview and type `arm` to confirm. The
evidence needs at least seven elapsed days of departure comparisons on seven
UTC dates, with the latest departure within 24 hours. The integration branch
must be `main` or `master`. Run `uv run scripts/process/train.py arm --status`.
Exit 0 means armed. Exit 1 prints off or unknown.

An armed offer needs the session's review identity from dispatch, and that
session must be the completed one whose pass is still current. It refreshes
branches and reports from the pinned endpoint, reads every local and
published report strictly, and takes the base only from `origin/<main>`; a
missing or ambiguous base ref refuses. It walks every incoming commit. A passenger merge, a carried branch head, a changed symlink
or gitlink, or a path under `migration`, `migrations`, `migrate`, `data`,
`secret` or `secrets`, a `.env` or `.env.*` file, a `.pem`, `.key`, `.p12`,
`.pfx` or `.sql` file, the testing configuration or the process gate code
records a `held` row with those paths for the owner. A clean, eligible
passenger records a `boarded` row only when the session's own attestation is
an independent pass at tier 2 (or the plan's higher tier) that still covers
the tip, with no standing block and no hold in any report. An archived plan,
a report or a waiver alone does not clear an armed passenger. Dispatch keeps the session in both cases,
and keeps a refused session for a retry at the same tip. Deploy remains an
owner action.

The dedicated departure leg (`service_tick.py --leg depart`, which runs
`train.py depart --allow-armed`) departs with one passenger. Under the train
lock it requires a clean integration checkout at origin's integration tip,
the committed testing configuration with a `merge_suite` and no preboard,
no `PROCESS_SKIP`, an unaltered suite environment, the verified standalone
pre-push guard, and absent, unregistered staging and preboard paths. It
refreshes branches and reports from the pinned endpoint, rechecks each
boarded offer of the current arm generation (exact local and origin tip,
eligibility, the whole history, the reports, the same completed review
session with the same attested pass and its coverage), and reads the red ledger strictly. With nobody
eligible, a red gate or a busy lane it records a `wait` row and exits 0.

Otherwise it records a `depart` row before staging. That attempt consumes the
session and tip for good, also across disarm and re-arm. The train merges the
passenger into a new `train/armed-<stamp>` checkout at the pinned base, checks
that the result is the offered commits plus one merge with parents
`[base, passenger tip]` and no protected path, then runs the configured
preflight, the process gates fresh (`--no-cache --dispatch-verdict`) and one
full merge suite, and certifies that run. A red or aborted gate, a `git`
judgement, any other runner exit, a red or aborted suite, a tracked edit or a
missing certificate ends the attempt without a retry. The train pushes the
judged SHA to the pinned endpoint with
`--force-with-lease=refs/heads/<main>:<base>`, no tags and no submodules,
through a private copy of the verified guard. The pre-push frame adds only
refusals in this case: fresh gates, no stamp or tree reuse, a full merge
certificate from the staging run, then a final check of the review decision,
the passenger's reports and the staged tree. The re-read of the same arm
generation comes last. A disarm seen there stops the push; once that check
passed, Git may still update origin. After a successful push the local
integration branch fast-forwards to the same SHA and the staging checkout is
removed. Deploy, branch and worktree cleanup stay with the owner.

Exit 0 means a recorded wait or a published departure, 75 a busy train lock,
2 a refusal before any attempt (no row), and 1 a failed or rejected attempt.
A refused attempt leaves its staging checkout and `train/armed-<stamp>` ref
for inspection. The next armed departure refuses until the owner removes
them, and the passenger then goes through the manual train. The
`<stamp>-armed.log` in the train directory records each step.

Run `uv run scripts/process/train.py disarm` to revoke the owner decision
without restarting the project. Verify that `arm --status` prints off and
returns 1. Dedicated ticks resume comparisons.

## Run settings

**`--suite` is the full suite of every stack**: backend, frontend, whatever
the repository ships. A stack the command leaves out is untested at the
merge, and nothing downstream catches it when there is no CI. Put one make
target behind it (e.g. `make test-merge` = frontend + backend) rather than a
single stack's runner. `--suite` defaults to `merge_suite` in
`docs/process/testing.local.json`; that is also the command the push to main
checks the merge certificate against (`testing.md`, "One test path").
With `merge_suite` set, a `--suite` that differs from it after `strip`
(the rule `finish.py` certifies by) is refused before anything boards: its
certificate would never match, and the push would run the suite again. A
`--suite` equal but for blanks at the ends runs `merge_suite` itself.
`--suite-differs-ok` lets a deliberate difference run, for a passenger that
changes `merge_suite` itself; the train log records it.
Without either the train runs the process gates only and says so.

**The train's config is the base's (#506).** Before anything boards the
train compares its testing config — the one it loaded, from the checkout's
HEAD — with the base's committed one on the keys a merge depends on
(`merge_suite`, `merge_scope`, `certificate_env`, `red_ids`). A difference is refused (exit 2, nothing boarded): the
checkout is behind, and its certificate would not match or it would heal by
a list the tree no longer has — fast-forward the checkout and run it again.
A checkout that moves while the train plans is refused after the lock the
same way. A behind checkout with equal keys departs with a note; a base
config that cannot be read is a note, not a refusal. A passenger that
changes those keys itself departs with one note per train, naming what the
change means for this train (a new `merge_suite` or `merge_scope`: the push
runs the tree's suite again). A train certifies under the `certificate_env`
names of its own config and of the combined tree's; a tree whose config
cannot be read gets no certificate.

`--preflight "<cmd>"` checks the environment — tools, logins, disk — on the
first combined tree, before any gate; without it the train takes the
`preflight` of `testing.local.json` followed by every stack's own
`preflight` — the same checks a push and `--certify` run before their tests;
a merge runs every stack, so a stack's exit 3 ("not this host") is red here
too — limited by its `preflight_timeout` (600 s without
one); `--preflight ""` replaces the global check with none for this train —
the stacks' own still run. Red there is the host's, not a
passenger's: the run stops, nobody is blamed, nothing is retried or bisected,
and no branch is reported blocked. Downstream, an expired login and a full
disk each cost a whole release run that read as a red train; the disk the
train now checks itself, with or without a preflight ("A full disk", below).

`preboard` in `testing.local.json` (`preboard_timeout`, 120 s without one;
`--preboard ""` switches it off for one run) is a guard that takes seconds,
run per candidate before the combined build (#386). The order is:
1. **The base.** The check runs on the base alone. If it is red or cannot
   run there — a broken host, or main itself failing it — nobody is
   checked, and the train goes on as without it.
2. **Each candidate.** The check runs on the base merged with that
   candidate. The tree comes from `build_train` in a second worktree
   (`<root>-train-preboard`), so plans are settled as in the real merge.
3. **Red twice.** A candidate red on a freshly rebuilt tree a second time
   does not board and is reported `blocked`. One that conflicts, times out
   or cannot run the check boards and is logged "not pre-checked".

The counts (`preboard_checks`) and the seconds (`preboard`) stand in the
phase line, and `train-phases` prints them, so a check that never runs is
seen. It is no second suite and needs no project environment: no `uv sync`
or `npm install` in the fresh worktree. A fast test belongs first in its
stack's `pins`, so the branch push already runs it. A candidate stacked on
one that was dropped carries the dropped one's commits, as with any drop.
Before a candidate is reported, the train checks the base once more and
runs the preflight on the base's tree: a host that broke during the check,
or lacks what only the candidates' check uses, holds nobody back. The probe
worktree's path is `<root>-train-preboard`, like `<root>-train` for the
staging tree. A dispatched branch named `train-preboard` or `train` would
occupy a reserved path. The train refuses the run with exit 2 if it needs
that path. See “Where the train runs”.

## Boarding — computed, never claimed

A local branch boards when it is ahead of the integration branch and

- carries an **archived plan** added on the branch (the `/finish` archive
  step) whose Tier 2+ plan is **cleared by a REVIEW pass** on the branch's
  journal, or is waived; a worker report `review-pass`
  (`report.py`) is accepted as the pointer when no archived plan exists,
  never as a substitute for a missing pass. The report needs a code review
  whose pass is new on the branch and whose reviewed head is outside the
  boarding base. A plan review (`work=<X>-plan` for plan `X`) counts only
  toward clearing a standing block with the same review key. The train
  checks for standing `verdict=block` records using the push gate's rules
  for ranking verdicts and determining which work the range carries.
  Only the branch's **own** plan
  counts: one whose issue number or slug the branch name carries, or one
  the base did not have. Archiving another work's cleared plan is
  housekeeping — it clears nothing (a template-update branch once boarded
  on seven such plans while its own review still ran). Its own **active**
  plan — added by the branch, or on the base with one of the branch's
  issues, the one rule the merge's archiving asks too — names its work as
  well: a pass with `work=<stem>` is its own, and one with its slug where
  no other plan the merged tree may hold — the base's, active or archived,
  or another candidate's new one — shares that slug (downstream, such a branch was refused until the
  pass said its issue number);
- can also board on a **published code REVIEW pass** for one changed own
  ordinary active plan with all tasks complete and a declared tier. The pass
  must be fresh, cover the pinned branch tip and meet the plan's tier. This
  route applies to a branch already in the train checkout's snapshot at the
  tip selected from origin. It requires successful branch and report
  refreshes and readable local and published report sources. An effective
  `blocked` report, a latest `done` or `failed` report, an open decision or a
  standing review block holds boarding. The plan and comparison output
  identify the route as `origin pass at <tip12>`.
- changes the gates' code (`scripts/process/`, `.githooks/`) only with a
  **REVIEW pass for its own work**, whatever its tier — no Tier 0-1 plan,
  waiver or report lets unreviewed gate code onto main;
- has each of its own **Spec Kit plans** (`specs/<slug>/plan.md`, own by
  the same rule) at Tier 2+ cleared by a REVIEW pass for **that plan's**
  work (`work=<slug>` or an issue it declares) covering the head, or
  waived — also one with no code yet (the train cannot tell which change
  belongs to which plan; a pass for the issue they share clears both). The slug and issues count as the branch's own work like an
  active plan's stem. One issue split into two spec plans on one branch is
  two works: a pass for the one never clears the other, even where its
  range saw both (downstream, the train refused such a branch outright,
  and the workaround review merged the two);
- is not held by a **`blocked` report**: its latest report among
  `blocked`, `pushed` and `review-pass` (`report.py`, this host's and the
  ones other hosts published with `--sync`) is not `blocked` — a
  steward's, say. The train's own `blocked` after a conflict or a red run
  (its note starts `dropped from train`) describes that run and holds
  nothing: a conflict with a passenger that never landed would hold the
  branch for nothing, so the hold reads past it. A newer `pushed` (after the fix or the rebase) or `review-pass` releases
  it; `idle` (what `dispatch.py stop` writes) and `planned` do not
  (downstream, a branch the steward had held boarded on its records,
  #326). The train fetches the published reports first, best effort: a
  host it cannot reach, or a clone without origin, leaves a note and
  boards on the reports this clone has. A branch whose range contains the
  head of a held branch (local or on origin) is held too because merging it
  would bring in the held branch's commits;

**What boarding read stays what the train merges (#391, #335).**
- **One snapshot.** Before it, the train fetches every branch of origin into
  its tracking ref (`git fetch --prune origin
  "+refs/heads/*:refs/remotes/origin/*"`), best effort: a failed fetch is a
  note, the snapshot reads the tracking refs the clone has, and a conflict
  report names the failed fetch. Boarding takes a snapshot of every branch's
  SHA and the base's in one `for-each-ref`. A local branch that only lags
  behind `origin/<branch>` (a worker pushed from another host) boards at
  origin's tip, and `plan` and `run` say "boards origin's tip: local is
  behind"; origin behind the local branch, or no copy on origin, boards the
  local head. Where neither contains the other, patch content decides
  (`git cherry`): every commit of origin's side has an equivalent locally —
  the local head boards ("boards local: local is a rebase of origin's
  commits"); else every local commit has one on origin — origin's tip
  boards ("boards origin's tip: origin is a rebase of local's commits").
  Only where both sides carry patches of their own is the branch held — no
  `blocked`, nobody blamed, also when the base already contains its local
  head — and listed among those left behind, with the command for each
  direction (`git branch -f <b> origin/<b>`, or `git push
  --force-with-lease origin <b>`). The integration branch is never swapped.
  Every content read (diffs, plans, review coverage, the template-update
  check) and every build of the run use the SHA that merges; a branch's
  identity (its issues, its work ids) is still read by name.
- **New commits.** A commit that arrives during the run rides a later
  train. Probes and the rebuild after a drop see exactly the trees the red
  run saw.
- **After the merge.** A branch that moved since boarding is kept, with no
  `done` and no cleanup. A local branch at its head as boarding saw it, or
  at the SHA that merged (a fast-forward to origin's tip during the run),
  has not moved: it gets `done`, and its local ref is deleted guarded by the
  value just read. A branch that boarded at origin's tip has moved, too,
  when origin's copy is no longer that tip (`git ls-remote`, unreadable
  counts as moved): no `done`, its local branch stays, and the train says
  "origin's <b> moved during the run". So has a branch whose local rebase
  boarded when origin's copy is neither the pre-rebase copy boarding saw
  nor the merged SHA; otherwise that pre-rebase copy, whose patches all
  merged, is deleted under a lease on the SHA just read. Origin's copy is deleted only with a lease on the merged
  SHA, or on an older origin SHA that the merged one contains.
- **Holds before the push.** The train reads the reports again before it
  pushes. A passenger whose worker reported `blocked` during the run, even
  if a release followed, leaves the batch, together with any passenger
  stacked on it. The rest is rebuilt and judged again, and the phase line
  names them in `held`. The train compares report sets, never another
  host's clock. A hold written while the push's own pre-push gates run is
  the one window left.
- **Published passes before landing.** When a passenger boards on a
  published pass, the hold check refreshes the branch tracking refs and
  report refs together after the green verdict. Each remaining passenger
  that boarded on a published pass must still have its published tip at
  its boarded SHA; a passenger that boarded the usual way may sit at a
  local SHA origin never had and is not checked. A moved or missing tip, a
  changed report snapshot or an unreadable refresh stops the batch before
  push or local fast-forward. Changes published after that refresh are
  picked up on a subsequent check.

(The root worktree's red ledger must show no red gate for the train to depart.
This applies to the whole train.)

A file shared with a branch aboard holds nobody back: git merges the batch
in boarding order, a real conflict drops the later candidate with a
`blocked` report (its worker's word to rebase; the report holds nothing), and the gates read the clean merge of
reviewed works as reviewed (`verification-independence.md`). Downstream
the former overlap rule kept three reviewed branches a whole train behind
for one shared test, contract doc or registry file.

`train.py plan` prints every candidate with its reasons; `--json` gives an
orchestrator the same. It also names, as a note, every pair of candidates
that may board and conflict with each other, with the paths
(`check_review._auto_merge`; `conflicts` in `--json`, `paths` null where
git could not tell). The rebase can start before the train drops one of
them. `train.py run` does not compute these hints.

## Departure — a number, not a judgment

The train departs when at least `--min-candidates` (default 3) are aboard,
or the oldest has waited longer than `--max-wait-hours` (default 4), and
no lane but `scoped` is held where the project has a lane script (see
`tower.md`, lanes). The suite runs on `full`, niced beside the short
`scoped` runs. The train holds `full` itself from after the preboard to
before its push, so no other heavy run comes and goes between two of its
suite runs; its children get its lane directory (`PROCESS_LANE_DIR`). If
`full` stays held, the round ends `result="environment"`,
`red_path="lane-held"`, nobody blamed, nothing merged; a train that waited for every pre-push to finish left once
a day downstream, with five reviewed candidates waiting.
`--force` departs with whatever boarded. Environment:
`PROCESS_TRAIN_MIN`, `PROCESS_TRAIN_MAX_WAIT_H`.

**Adaptive size (opt-in).** With `"train": {"adaptive": true}` in
`docs/process/testing.local.json`, at most k passengers board a batched
train. k starts at `train.max_aboard`, an integer from 1 to 20, default 4.
The first attempt's verdict and riders are recorded when it ends. A green
first attempt with k aboard that lands as it ran raises k by one, up to the
ceiling. A red first attempt that the train attributes to a passenger halves
k, down to 1. Everything else keeps k: a red caused by the environment, the
lane, the load, the disk or the base, a drop left unattributed, and a green
attempt rebuilt because a passenger was held during the run. The train departs at the lower of
`--min-candidates` and k. `plan` prints k. Passengers that did not fit board
first next time, in the order they were first offered. Each run's phases row
keeps k, the next k, the passengers, the first run's verdict, the red cause
and the overflow under `adaptive`. The armed single-passenger route is
unchanged, and so is every run with the flag off.

**Who stays behind, and why (#399).** Every `run` prints, for each candidate
that does not board, its reasons in the words `plan` uses, and one line
counting the branches with nothing ahead of the base. It does so whether
the run departs, holds or finds nothing to do. A departing run writes the
lines into its train log before the first build. A holding run and one
with nothing to do overwrite `<git-common-dir>/process-train/last-hold.txt`
with the time, the outcome and the reasons, so a run that is asked often
leaves one file, not a growing log.

**Planning cost (#398).** Branches already merged into the base are sorted
out with one `for-each-ref --merged`, before any diff; `plan --json` counts
them in `no_lead`. Record texts are read once per blob, the conflict notes
of `plan` come from one `merge-tree --stdin` for all pairs, and two
candidates that share no commit beyond the base cost no `merge-base`.
A branch with no archived plan, `review-pass` report or possible published
pass for a changed own active plan is read no further than its lead (#426). `plan` shows
it on a short line, `· <branch> (+ahead/-behind, not read further: it
cannot board)`, without files, hours or DoD deviations, and with a short
reason from what is already read: its hold, a `done` report, or "no
archived plan … (run /finish first)", and "git could not read …" when
git could not read what every branch needs (the base's archive);
`--json` marks it `"skipped": true`.
Its open questions and gate-code findings show once it can board. A
branch whose archive git cannot read is read in full and refused as
unreadable. `PROCESS_TRAIN_PLAN_PROFILE=1` prints the seconds of each
planning section as one JSON line on stderr.

## Frontend lane

Run `uv run --script scripts/process/train.py run --frontend-lane` from the
integration checkout. The train takes the oldest eligible passenger on the
current integration base and departs with one passenger. It rechecks the
committed owner acceptance and fast review on the staged merge after archiving
the active stub, then runs the committed frontend suite fresh and runs the
process gates. A refusal names the failed condition.

Run `uv run --script scripts/process/train.py run --frontend-lane --push` to publish.
Install the project's pre-push hook first. It must call the dev-process push
frame. The train pushes the exact judged SHA from staging, then fast-forwards
the local integration branch to that SHA after the push succeeds. If the hook
or remote refuses the push, the local integration branch and work branch stay
where they were. Omit `--push` for a local landing.

The merge guard and process gates still run on the push. For a single existing
integration ref with a green verdict on the advertised `old..new`, the hook
runs the configured frontend suite fresh, including for inert frontend assets.
The blocking built-in UI gate can yield its shared primitive and token planning
rule during both lane gate runs. The raw sink, color and catalog checks still
apply. Both runs avoid reusable test certificates and push and gate stamps.
Updates outside the lane follow the ordinary push checks.

The train accepts the project suite from base policy and refuses `--suite`,
`--suite-differs-ok`, `--min-candidates`, `--preboard`, `--retry` and `--deploy`
in this mode.

### Project deployment and timing

Configure a project-owned frontend-only deploy command, for example
`make deploy-frontend`. The project calls it after a successful integration
push to deploy and verify the frontend artifact for that published SHA.
For the optional Tower production panel, record the published SHA after the
project confirms a successful production deployment. See
[Work to production](tower.md#work-to-production).
The panel estimates time on main from the merge commit and uses the deploy
record for observed production time.

Start the release benchmark timer when the owner accepts the kept head of a
representative change, such as a font-weight edit. Attest the review and run
`uv run --script scripts/process/train.py run --frontend-lane --push`. Stop the timer when
the integration push succeeds and verify that the remote integration ref names
the judged SHA. Record capture, staging suite, gate runs, push suite, local
fast-forward and deployment timings separately. The D8 acceptance test records
`acceptance_to_integration_push_seconds` in pytest's JUnit XML using a temporary
Git remote.

## The run

1. A staging branch `train/<stamp>` from the integration branch, in its own
   worktree next to the root (`<root>-train`, a sibling like dispatch's
   worktrees, never under `.git/` — tools that skip every path with a
   `.git` segment would see an empty tree there) — the root worktree is
   not touched until the end.
2. Candidates merged in order (`--no-ff`); a conflict drops that candidate
   and continues. The merge finishes the passenger's work: its own active
   plans with a clearing review (or none required) move to the archive
   inside the merge commit — the chain stays merges only — and the merge
   message says `Closes #N` for the issues of its own plans, so the forge
   closes them when the merge lands. A plan left active after its merge
   kept claiming its files, and the review gate blamed later, separately
   reviewed changes on it; it now names such a plan as residue instead. A
   plan that must outlive the merge says `plan-stays-active: <why>`; it
   stays, and its issue stays open. Another work's plan the passenger only
   touched is left alone. The `DoD-deviation:` lines of its own plans and
   spec plans ride into the merge body between the subject and the
   `Closes` lines (rule 7); one that leaves an AC open or the work
   continuing turns that issue's `Closes #N` into `Refs #N`
   (`definition-of-ready-and-done.md`, Bindingness).
3. The process gates, then the full suite, run **once** on the combined
   tree. The gate runner starts the way the pre-push hook starts it
   (`gate_invoke`); a runner that cannot start is a tooling error (exit 2,
   before any worktree), never "main is red". Red: the **same tree runs once more** — red then green on
   identical code is a flaky test, reported as FLAKY and merged, never
   bisected (bisecting a flake blames whoever sits in the prefix). How
   much runs again is one rule (`retry_plan`): red gates re-run the gates
   on the same worktree; a red suite runs the project's `--retry` command
   there, or, without one, the rebuilt tree's whole suite. `--retry` re-runs
   **what failed and what did not run** — a suite that stops at its first
   red stage never reached the later ones, and a retry of the failures
   alone would merge them untested (e.g. `pytest --lf`, which runs
   everything when nothing failed, per stage, after a `make -k` suite).
   A green `--retry` writes a merge certificate only when every stage of
   the run's `stages` file carries a green marker (#265): then the suite's
   whole scope has run green on that tree. A stage still unrun or red, or
   no stage list at all, writes none, and the merge push runs the suite once
   more — never a certificate for what nobody ran.
   A run that left anything git sees in the worktree (a snapshot baseline
   it generated, a rewritten lockfile) gets the rebuilt tree instead: the
   retry would pass on that residue — keep the suite's own output
   gitignored. Red twice: a red test that exactly one passenger adds is that
   passenger's (rule 1, #378, below) — dropped without a probe or a base run.
   Otherwise the base is checked once (a red main blames nobody
   and aborts; its suite runs fresh before blaming a passenger), then bisection
   over boarding-order prefixes drops the first offender (with a `blocked`
   report) and rebuilds the rest. Each such round records how its offender
   was found: `offender` = `{"rule": "new-test" | "bisect" | "solo" | "unattributed", "candidate", …}`
   (reach before blame, #535, below)
   (`process_kpis.py train-phases` counts the rounds by rule). A suite that does not exist on a tree reads
   *undefined* (not comparable; if present on base, a passenger broke it ->
   red); exit 0 is green; `train.py:decide()` classifies red vs. undefined vs.
   aborted (run with `LC_ALL=C` for GNU make; every red logs load average).
   Conflicting candidates are dropped with a `blocked` (`rebase`) report.
4. Green: a clean worktree run writes the `merge` certificate
   (`certificate.py`) so the push skips re-running the suite. With `--push`,
   the train pushes to the integration branch first, then fast-forwards local
   main (refusing if local main has unpushed commits). Merged worktrees are
   removed via `dispatch.py` unless protected by uncommitted/untracked/kept
   ignored files (e.g. `.env`), nested worktrees, live sessions, or locks;
   merged branches are deleted (`--keep-branches` keeps them), workers get
   `done` reports, and `--deploy` runs once.

See “Where the train runs” for the checkout setup. Logs live in
`<git-common-dir>/process-train/<stamp>.log` with per-phase timings
appended to `phases.jsonl` (`process_kpis.py train-phases`, including per-round
`red_path`, `runs`, `aborts`, and optional `red_ids` from pytest `lastfailed`;
`unattributed` lists `{branch, sha}` of each passenger a round left unblamed,
only when there is one).

Each phase row also carries the time it took the train lock (`started`)
and the published integration commit (`landed_head`), if the push succeeded.
`process_kpis.py train-phases --since START` reports wall time from lock to
finish and includes staging time. `process_kpis.py waste --since START --until END
--json` uses the same start time for its half-open window. Rows without a
start are counted separately.

Each recorded run kind counts `lanes` by attempt. A run reporting multiple
remote lanes contributes once to each. A run without a kept remote summary
contributes to `no-summary`. Recorded abort entries carry their `cause`
when known. The cockpit attributes a round's abort-retry suite time when all
of its aborts share one known cause and counts the remaining time as
unattributed.

## Red, undefined, aborted

A suite run returns one of four outcomes: **green** (exit 0), **red** (tree
defect; may blame a passenger), **undefined** (suite missing on tree), or
**aborted** (unmeasured environment failure — never merges, blames, or
certifies).

**Abort contract (`PROCESS_SUITE_ABORT`):** before each suite run, the train
creates a fresh empty marker file in `PROCESS_SUITE_ABORT`. Tools stopping for
external reasons (load watchdog, `lane.give_up`, nested timeout, full disk)
append one `<kind> <subject> <details>` line (append-only, no create) and exit
non-zero; top-level exit `75` (`EX_TEMPFAIL`) also signals an abort. Nested
test runs and tests that intentionally provoke aborts must unset
`PROCESS_SUITE_ABORT` in their test environment.

Project gates have their own abort markers. If the gate runner returns 75,
including on a gate retry or a base check, the train stops with
`suite-aborted` before assigning blame or merging anything.

**Retry rule:** an aborted run waits until host load drops below CPU count (or
600 s) and retries once (`abort_wait`). If it aborts again, the train runs a
fresh base check: green base -> one final retry (a third abort counts red,
unless its cause is `memory-host`: then `suite-aborted`, nobody blamed); red
base -> `base-red`; aborted base -> `suite-aborted` (`environment`).

**The abort table (#490):** the first row that applies decides — exit 0 is
green; a timeout; a marker line (cause `marker`); exit 75 (`tempfail`); a
process killed — exit 137 or −9, a make line `Error 137` or `Killed`
(`memory-exit`); a rise of the host's `oom_kill` counter in `/proc/vmstat`
during the run (`memory-host`; unknown on macOS and Windows); then today's
red and undefined rows. With `test_workers` configured every suite run exports
`PROCESS_TEST_WORKERS`, halved after a memory abort.

**A red suite, healed:** `retry_plan` (`scripts/process/flakes.py`) answers
`"unit"` when the narrowed re-run may run (testing.md, "Healing a red run"):
the train runs the suite once more on the same tree with each failed pytest
session narrowed to its failed tests, and counts the round green (`flaky`) only
on the tool's proof; the certificate carries `retried`. A retried test that
fails again is a deterministic red — no `--retry`, the search starts. Any other
rejection puts the first run's stage markers back and takes `"failed"`
(`--retry`) or `"full"` (a rebuild), as without opted-in units.

**Rule 1: a new red test is its author's (#378).** When this round's
narrowed re-run proved that tests failed again — not under load, and with
the tree's `red_ids` equal to the train's — each such test id
(`file::name`, a plain name) is looked up: defined nowhere on the base
(`git grep`), defined by exactly one passenger's tip, that passenger stacked
on no other, and its diff against the base removes no `def test…(` (a
renamed or moved test is not new). Then that passenger is dropped as the
offender, without a probe or a base run. Any doubt — a git error, a
parametrized id, two authors — and the base check and the bisection run as
before; the log names why.

**Reach before blame (#535).** Where rule 1's preconditions hold but it
names nobody, the red test ids of the re-run are resolved to their files on the
red tree (each id in exactly one pytest session, its file defining the test).
When bisection then names an offender, its own diff — from its one fork off
the train's base to its tip — goes through the train's guarded selection
(`train_select`, as the armed selection asks it, armed or not). The offender
**provably does not reach** a red test only when every red file has exactly
one owning stack whose selection is a list of targets, no listed target of
any stack holds a red file, and no pin of a stack selected full names one.
Such an offender is blamed only on a red of its own: a first red prefix or a
single passenger aboard already is that run (rule `solo`); otherwise it runs
once alone (a bisection probe, memo off). Red alone: blamed, rule `solo`.
Green alone, with the suite run: it leaves this departure **unattributed** —
no `blocked` report (its review-pass report stands, so it rides the next
train), the round's `red_path` stays `dropped:<branch>`, the row's
`unattributed` list names it, and the rest runs as a new round; the red
combined tree is never merged. A load or environment stop of that run is
today's stop: nobody blamed, nothing merged. Any other answer (undefined,
green without a suite run, a build that does not merge alone) blames as
before. **The cap:** a tip an earlier train left unattributed is blamed as
before, without the solo run; the train rows (`phases.jsonl`) are read
before it, and a symlink, a non-regular file, a file over 8 MiB, an
unreadable or non-UTF-8 file, a cut or corrupt row, or a malformed
`unattributed` also blame as before (a missing file is the first train).
**Unknown means today's behaviour:** no `train_select`, unresolved or
ambiguous red ids, rule 1's preconditions not holding, a selection that is
off or full (a changed `conftest.py` or `testing.local.json`, a quiet-only
diff), a criss-cross fork, a tip that is no full commit SHA, or any error —
bisection blames as it always did. The rule trusts the selection map exactly
as far as the armed selection does: a wrong map can mis-attribute a red, but
never merges a red tree.

**The failure text in the log (#535).** Every command the train runs
(suite, retry, preflight, preboard check, gates, deploy) that does not end green (red, undefined, aborted, killed at
its timeout) and printed anything adds a block to the run log after its
`$ cmd → …` line: `failure text of <cmd>: last N of M lines`, then each kept
line after `| `. The lines are cleaned first — escape sequences (CSI, OSC,
DCS, APC, PM, SOS, other two-byte ones, an unterminated string to the end of
the line), control characters but tab, C1 and the Unicode line separators —
then cut to 500 characters; the block keeps the last 200 lines or 32 KiB,
whichever is smaller. No output line can read as a train line. The block is
what the terminal already showed, in the local, unshared log; nothing else
is redacted.

**Load: a timeout under host load is the environment (v2.119, #501).** Every
suite run samples the host's one-minute load (start, end, every 10 s) and
reads the runner's own failure sections (pytest, vitest; jest and Playwright
provisionally) — never noise outside them. A red run whose failures are all
timeouts while every red stage peaked at 1.0 load/CPU or more is red **under
load**: the train waits until the load falls below the CPUs (all waits of one
train share 30 min, the phase `load_wait`, one line per minute), then runs
once more, quietly, with the configured workers. The first run's retry is
that quiet re-run (red set unknown — the thread banner, a kill at the suite
timeout: always the whole suite on a rebuilt tree, never `--retry`); a retry,
probe or base run red under load gets one quiet repeat. Green merges and says
`environment: load — red under load, green at quiet load`, never FLAKY; the
certificate carries `reason: load`, the load and `retried` (ids, `stage:<name>`
or `suite`). A quiet re-run red under 2.0 load/CPU is a measurement: the normal
path runs. Red at 2.0/CPU or more, or the budget spent: `load-stop`
(`environment`), nobody is blamed, nothing merges, the candidates ride the
next train. A passenger SHA stopped twice in a row (the ledger
`process-flakes.jsonl`) is measured whatever the load (the backstop). A stage
on a remote lane is not judged (its host's load is unknown). Without a merge
suite (or for a quiet range, which skips it) a preboard check red under load waits and repeats once; only a green
repeat boards, any other end but a measured red keeps the candidate off this
train unreported (a `stopped` load line counts it for the backstop). Literal texts in
`timeout_signatures` (testing.md) add the project's disguised timeouts;
`python3 scripts/process/flakes.py timeouts <file|->` shows what the train
reads from a captured red run.

**Full disk guard:** the train and `dispatch.py start` check worktree and temp
disks against `PROCESS_DISK_FLOOR_GB` (default `2` GiB free; `0` disables) and
`PROCESS_DISK_LIMIT_PCT` (default `90%` used). Over the percentage limit with
free room logs a warning; below the floor halts cleanly as `environment` /
`disk-full` (nobody blamed). While a suite runs, a background sampler tracks
minimum free space so a run that fails on a full disk counts as `disk-full`
abort, immediately rebuilds once without load wait, and blames a passenger only
if the rebuilt tree fills the disk again.

## Who pushes to main — the merge route

A push to main is the merge, and the pre-push guard
(`scripts/process/merge_route.py`, installed by `install_hooks.py` where it
reads git's own pre-push ref lines — every ref of the push, and the SHA
the remote holds) decides it before any gate. Observed downstream: a review
session reset its branch onto main and published 16 commits past a `block`.

- **Plan and review sessions never push to main.** The phase is the
  strictest of `PROCESS_PHASE` and every live dispatch record of this
  session (same worktree, same branch, or an ancestor process). A record the
  guard cannot read — or a phase it cannot determine — refuses the push;
  `dispatch.py stop <branch>` clears a record whose session has ended.
- **The route is named.** The train and `finish.py --apply` set
  `PROCESS_MERGE_ROUTE=train|finish` for their own push to main and for
  nothing else. Any other push to main is refused. `finish` merges a quiet
  range (bookkeeping and inert paths only, `testing.md`) without a test run
  and without a certificate; the gates and the review verdict still run on
  its push.
- **The owner override** — `PROCESS_OWNER_OVERRIDE="<reason>" git push …` —
  passes a push past the train. It needs a reason, is refused from a
  dispatched session, and appends one line (time, user, host, branch, head,
  kind, reason, targets) to `<git-common-dir>/process-owner-overrides.log`.
- **Skipped gates** (`SKIP=process-gates`, or `--bypass NAME` from a
  project's own hook switch) on a push to main keep the phase bar, need no
  route, skip the standing-block check with the gates, are refused from a
  dispatched session, need the owner's reason (`PROCESS_SKIP_REASON`), and
  land in the same ledger with it.

The review gate adds the verdict: on the merge push, a work whose latest
REVIEW (highest round; a tie goes to the block) is `verdict=block` stops the
push, whatever its tier, read from the commits of the pushed range
(`check_review.py`; `--standing-block <sha>[:<remote_sha>]` for a custom
hook that reads git's ref lines). The markers are environment variables and
can be forged; the guard makes the intent explicit and the bypasses
visible. `--no-verify`, `SKIP=merge-route` and a clone without hooks stay
out of its reach.

## What the train does not do

It does not review or attest. It merges what the process already cleared,
and it earns the one thing a batch must earn: the full suite on the
*combination*, which no branch could have run alone. The merge certificate
it writes records exactly that run; the coverage certificate, where the
project keeps one, comes from the same run.

## Push timeout

Git pushes get 1800 seconds by default so full pre-push hooks can finish.
Set `PROCESS_TRAIN_PUSH_TIMEOUT_SECONDS` to a positive integer to change it,
for example `PROCESS_TRAIN_PUSH_TIMEOUT_SECONDS=2400 uv run scripts/process/train.py run --push`.
An invalid value refuses the push; other Git operations keep their 300-second timeout.
