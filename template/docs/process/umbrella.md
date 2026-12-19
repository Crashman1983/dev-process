# Umbrella packages

Use an umbrella when independent parts share a contract or files. Each part
has its own issue, branch, plan, review, landing and deployment. Adoption is
optional.

## Register a package

On a dedicated lead branch, create
`.process-work/umbrellas/<YYYY-MM-DD>-<slug>.md`. Describe the contract and
landing order in prose. Put each machine declaration on its own line outside
code fences and close each fence before continuing the declarations. A list
marker is optional.

```text
umbrella-part: api issue=#41 branch=41-api plan=2026-07-04-api owns=server/api/,contracts/api.json rounds=3
umbrella-part: client issue=#42 branch=42-client plan=2026-07-04-client owns=web/src/api/
umbrella-grant: to=client path=contracts/api.json — update client fixtures with the contract
umbrella-grant: branch=fix-types path=web/src/api/types.ts — accommodate the integration fix
umbrella-drop: client — superseded by the new client project
```

Declare at least one part. Use lowercase letters, digits and hyphens for the
part ID, starting with a letter or digit and with at most 31 characters. Use a
positive issue number. The last component of the branch name must start with
that number, followed by a hyphen or the end of the name. Use a dated plan
stem without the `-plan` suffix. Issues, branches, and review IDs including
aliases must be distinct across active umbrella files, even for closed rows.
A fresh part starts without a plan on integration.

Use comma-separated repository-relative ownership globs without spaces.
A final slash matches descendants. For example, `server/api/` covers the
files inside the API directory. Globs cannot contain empty, `.` or `..` segments or
start in `.process-work`. An explicit grant with a reason lets a part edit a
path outside its ownership or a path shared by open owners. A `branch=` grant
names an exact branch outside the part bindings and releases only the named
path reservation. Open parts also reserve their own plan paths and issue
claims. Ownership and grant globs apply to product paths. Process bookkeeping
keeps its existing checks and the explicit umbrella and plan restrictions.

The committed policy is read from `refs/remotes/origin/main` when the local
`main` branch exists, otherwise from `refs/remotes/origin/master`. For an
umbrella checkout without either the local `main` or the origin `master`
tracking ref, the exact `refs/remotes/origin/main` ref can supply the target.
Preview and land the initial file with finish.

```sh
uv run scripts/process/finish.py
uv run scripts/process/finish.py --apply
```

While policy is active, use finish for every landing. This route checks the
final rebased commit and publishes it to the checked integration target.
Use a separate lead branch from that target for any policy change. Edit one
file at a time. Existing part identities and drops stay recorded. Append a
drop for an open part with its reason. The lead records binding decisions,
cap rulings and waivers in the affected part's own plan.

## Start and land each part

Run the tower before dispatching or landing a part.

```sh
uv run scripts/process/tower.py --json --section umbrellas --section findings
uv run scripts/process/dispatch.py start --issue 41 --phase plan --track process --umbrella 2026-07-04-package --part api
```

Stop action on a policy or part named by an `umbrella-unreadable` finding,
even if the table has no umbrella rows. For each due open part, supply both
assertions and use its project's track if steering is enabled. The part plan
must have a valid tier and exactly one
literal issue declaration, such as `issue: #41`. Keep design notes in that
plan. Push checks the committed range, including deletions, both sides of
renames, and issue claims. Branches without a binding still respect open
reservations.

An optional `rounds=` cap takes a value from 1 to 20. Local dispatch counts
distinct blocking code rounds on the committed worktree tip after sync.
A dry run for a new part checks the committed integration target that would
start its branch.
Remote starts require a part without this cap. To resume a capped part, first
land a lead edit that raises the cap above the count or removes it. A drop
closes the part instead; with `umbrella.cap_roll` in the policy the
controller names that drop line in a `cap-roll` hold at the cap, and the drop
lands through a lead edit as any other (docs/process/tower.md, "Umbrella flag"). Review clearance still follows the normal gates,
including any standing block. A ruling or waiver by itself leaves the local
cap in effect. The tower shows recorded rounds and local runtime history.
Use finish to judge clearance.

An optional `after=<part>[,<part>…]` names the parts of the same umbrella that
must land first; the order must not form a cycle. Until every predecessor has
landed the part is `waiting`: the tower shows it, no dwell clock runs on it, and
finish refuses to land it. The train does not board it either (the reason is
on the board) and checks the order again before its push. A dropped predecessor never lands. The controller
then holds its dependents once with an owner question: roll them too
(recommended) or drop the dependency, each a lead edit. An umbrella without
`after=` lands in any order, as before.

Complete the tasks in each part's plan and run finish in its branch. Follow
the preview's suite guidance, using `--apply --tests` for the configured full
suite or `--apply --tests CMD` for the project's full suite command. A quiet
range can land with bare `--apply`. Finish archives the part plan. Its archive
marker on integration closes the part and releases its reservations.

When the tower reports `umbrella-closed`, use a separate lead branch and
`git mv` to move the umbrella file to `.process-work/umbrellas/archive/`.
Preserve the exact file bytes and mode, commit the move alone, and land it
with `finish.py --apply`.
With `umbrella.authoritative_integration` in the policy the tower reports
`umbrella-integration-due` instead once every part is closed: make the same
archive move on a lead branch and land it with
`uv run scripts/process/finish.py --apply --tests`. Every closing landing (this
archive move, or the drop of the last open part) runs the configured suite
fresh on the closing commit; bare `--apply` is refused (docs/process/tower.md,
"Umbrella flag").

## Scope

Supported umbrella landings require an origin default and the finish route.
Train boarding, frontend-lane publication, manual or platform merges and
local-only landings are outside the workflow. Part plans that stay active
after landing and existing plans at adoption are also outside this workflow.
An active file relies on its archived plan markers. Archive the closed
umbrella before pruning those plans to keep reservations from reopening.
