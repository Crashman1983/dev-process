# Changelog archive — dev-process up to v2.89.0

The releases before v2.90.0, newest first, in the form of the
[CHANGELOG](../CHANGELOG.md): **Why**, **What changes**, **Effect**,
**Update** and **Details** where the history names them. The history was
written as a narrative by sub-project (SP1 to SP79); the Details line names
the sub-project where the history gives one. Versions without a tag carry no date.
Deutsche Fassung: [changelog-archive-DE.md](changelog-archive-DE.md).

## v2.89.0 — A fast check per candidate before the train boards · 2026-11-04

**Why.** Downstream, a mixed train ran its 50-minute merge suite, went red on a test that takes seconds (an anchor budget), and then paid a retry and a full restart. Nothing checked a candidate cheaply before it boarded (#386).

**What changes.**
- **`preboard` in `testing.local.json`** is an argv of seconds (`preboard_timeout`, default 120 s). `train.py run --preboard ""` switches it off for one run. The train runs it before the combined build:
  - **On the base first.** If it is red or cannot run there — a broken host, or main itself failing it — nobody is checked and the train goes on as without it. The preflight stays where it was, on the first combined tree.
  - **Then per candidate,** on the base merged with that candidate. The tree is built by `build_train` itself, in a second worktree, so plans are settled as in the real merge.
  - **Red twice** — the second time on a freshly rebuilt tree — means the candidate does not board and is reported `blocked`. A candidate that conflicts, times out or cannot run the check boards and is logged "not pre-checked".
  - Before anybody is reported, the base is checked once more and the preflight runs on its tree. A host that broke during the check, or lacks what only a candidate's check uses, holds nobody back.
  - When every candidate is dropped, nothing is built, and the run ends with result `preboard`.
- **Times and counts:** `phases.jsonl` carries the phase `preboard` (seconds) and `preboard_checks` (checked, dropped, not checked, reason). `train-phases` prints both, so a check that never runs is visible.

**Effect.** A candidate that fails a seconds-long guard leaves before the full suite, not after it. A broken guard, or main failing it, blames nobody.

**Changed sections.**
- `train.md` (The merge train — one full suite per batch; The run)
- `testing.md` (Test economy — scoped inner loop, full merge boundary)

**Update.** A pure update. Without `preboard` nothing changes. A guard that needs a project environment (`uv sync`, `npm install`) does not belong here; a fast test belongs first in its stack's `pins`.

Details: [Plan](docs/analysis/2026-11-04-v2.89.md) #386

## v2.88.0 — The train's red path, measured · 2026-11-04

**Why.** #378 proposed re-running only the red tests after a red train: the retry, the base and every bisection probe. Four plan rounds blocked that subset run. Its safety kept growing harder, and the last round found its saving unproven. When the offender adds the red test itself, the test does not exist on the base, so the subset falls back to the full suite. How often that happens had never been measured. The owner decided to measure first.

**What changes.**
- **Every run of the red path is counted, per round.** The train's `phases.jsonl` line carries `rounds`, with one entry for the first round and one per round after a drop. Each entry has `red_path`, how the round ended: `green`, `flaky`, `gate-flaky`, `base-red`, `undefined`, `dropped:<branch>`, `none-survived`, `conflicts`, `environment`, `push-rejected` or `aborted`. It also has `runs` by kind (`first`, `retry_gates`, `retry_failed`, `retry_full`, `base`, `probe`), each with its count, its build-and-gates seconds and its suite seconds kept apart.
- **Red tests, read only, from pytest's own record.** With `red_ids` in `testing.local.json`, the train reads each pytest stage's `lastfailed` file after a suite-red first run. Each entry names the `lastfailed` path, the pytest `rootdir` and the stage. The train records the red stages and, for each red test, whether it already existed on the base:
  - `true`: the test file is unchanged between base and board and defines the test itself;
  - `false`: the file or the test function is new;
  - `unknown`: anything else.

  A reader error costs a field, never the run.
- **`train-phases` prints the decision number.** Per run kind it prints the number of runs and the median suite seconds. Red rounds are sorted into capable, not capable or undetermined, with flake rounds and offender rounds counted apart. Only an offender round can be capable of a subset base and bisect. The saving is an upper bound, because the cost of a subset run is not measured yet.
- `train.md` "The red path, measured" and `testing.md` "Red tests" describe both.

**Effect.** The train runs as before. After some weeks of trains, the numbers say whether a subset run would save suite time, and in how many red rounds.

**Changed sections.**
- `testing.md` (Testing — how to shape a suite; Test economy — scoped inner loop, full merge boundary)
- `train.md` (The merge train — one full suite per batch; The run)

**Update.** A pure update. To contribute the numbers, set `red_ids` for the pytest stages. The merge suite must keep pytest's cache on (no `-p no:cacheprovider`), and two pytest stages that share a rootdir each need their own `cache_dir`.

Details: [Plan](docs/analysis/2026-11-04-v2.88.md) #378

## v2.87.0 — Less idle time and double work in the train · 2026-11-04

**Why.** The downstream steward reviewed a week of trains (28 October to 3 November): 42 runs, 39 % of the train minutes red. Four causes had a lever in the template. A tier-1 start ran the full execute flow. A session waited at a permission prompt for up to 155 minutes without anyone being told. A conflict with main showed up only in the train, after the last review. And a train called with its own `--suite` ran the suite a second time, because the hook did not accept that run (#376 #377 #379 #381).

**What changes.**
- **A tier-0/1 start without a plan of its own runs the quick flow** (#376). `dispatch.py start --phase execute --tier 0|1` sends `/quick` only when the branch carries no plan of its own, Spec Kit plans included, neither on origin nor at a local session's HEAD. An unreachable origin refuses instead of counting as "no plan". A branch with a plan runs that plan. The quick prompt ends with a tier-1 self-check through `attest.py`, a push and `report.py review-pass`, so the chain frees the session and the train takes the branch. When the scope grows, the session reports `blocked` with "needs /plan". `attest.py` accepts the issue that dispatch placed on the branch, as the train does, so a quick run on a branch whose name does not lead with its issue can write its pass (a remote session on such a branch cannot yet: #384). A tip without a fork point, as in a shallow clone, refuses the start instead of reading as "no plan".
- **A tmux worker at a permission prompt wakes the steward** (#377). After 10 silent minutes (`--prompt-minutes`, `PROCESS_PROMPT_MINUTES` or the policy's `prompt_minutes`; an invalid value is refused), the tower raises `permission-prompt` (high). The finding names the session, the minutes and the dialog line. `tower.py --wait --states prompt` wakes on it. The recogniser is the one `dispatch say` already used, now also for `Allow …?` and `(y/n)`, read over the last 15 screen lines. A detached `claude -p` run never shows a prompt and never gets the finding. The shell-form block of every worker prompt adds: a wait is a background job or one check per call, never an `until …; do sleep …; done` loop.
- **A code review starts only on a branch that merges into main** (#379). `make_review_bundle.py` refuses before the gate preflight when the branch conflicts with the integration ref. The refusal names the paths and the fix. A parent named with `--base` is named as the cause. A branch the graph merely suggests is named as a suspect, with both remedies. When the parent already resolved the conflict, the refusal says to rebase onto it. The check reads the tip the review session will read: origin's, or the local one where it is ahead. `dispatch.py start --phase review` and the chain's pushed → review step ask the same before a session starts. A check that cannot run says "could not check" with the base SHA and never counts as clean. A plan review is not checked.
- **`train.py plan` names pairwise conflicts between candidates** as a hint (#379). It does this only for candidates that may ride, in text and additively in `--json`. `train.py run` does not compute them.
- **`train.py run --suite X` is refused when `merge_suite` is set and `X.strip()` differs from it** (#381), by the same rule as `finish.py`. Equal after `strip` runs `merge_suite` itself. `--suite-differs-ok` allows the exception for a passenger that changes `merge_suite`, and the train log records it.

**Effect.** Shorter red minutes: small fixes skip the plan cycle, a stuck session is reported within minutes, a conflict is found before the last review, and a train no longer pays for its suite twice.

**Update.** A pure update. Anyone who calls the train with their own `--suite` drops it or sets it equal to `merge_suite`. A start with `--tier 0|1` on a branch without a plan now runs `/quick` instead of `/execute`.

Details: [Plan](docs/analysis/2026-11-04-v2.87.md) #376 #377 #379 #381

## v2.86.0 — Maintenance: nothing missing counts as passed · 2026-11-04

**Why.** Eight open defects, each a check that passed on a failure, a number that measured wrong, or a lookup that took the wrong thing — against the rule that a missing check never counts as passed.

**What changes.**
- **plan-structure and ui-check refuse a clone without a fork point** (#302). When an integration ref exists but the branch's fork cannot be found (a shallow clone, missing history), the gate refuses and names the remedy — `git fetch --unshallow` on a shallow clone — instead of checking nothing. On the integration branch itself, or without any integration ref, it stays a note.
- **testing_config refuses `inf` and `nan`** for `lanes.<name>.wait` and `stacks.<name>.timeout` (#309).
- **attest reads a JS/TS test inside a skipped suite as skipped** (#338): `describe.skip`, `.todo`, `.skip.each`, `xdescribe`, `context.skip`. The enclosing suite is found by bracket nesting, with strings, comments and regex literals blanked; an unclosed skipped suite counts as skipped.
- **KPI escapes:** the window opens at a work's first merge when that merge has no train row of its own, so host and clone count the same (#342).
- **KPI size:** with the git history unread, the bands print `unknown`, not 0 (#346).
- **The delta review bundle takes the previous round of the same work**, never a sibling phase's report that shares the issue number; without one it says so (#345).
- **publish_and_prune refuses before posting** when the comment read yields no inventory, empty output at exit 0 included (#347).
- **check_issues:** a finding restated with `origin=` — added or changed — is the same finding and owes no new `class=`/`at=` (#362).

**Effect.** Fewer silent passes and honest numbers; the only new refusal is a clone that cannot name its fork.

**Update.** A pure update. A push from a shallow clone with an integration ref is refused with the remedy; CI checkouts of the template use `fetch-depth: 0` and are unaffected.

Details: [Plan](docs/analysis/2026-11-04-v2.86.md) #302 #309 #338 #342 #345 #346 #347 #362

## v2.85.0 — A host that cannot run a stack · 2026-11-03

**Why.** Downstream, a Mac agent cannot run the backend stack; its preflight fails there. Every branch push that selected the stack was refused, and the only way past was `PROCESS_SKIP=tests` with the owner's word — three times in one day (#373, Kenni #2844). The skip protected nothing, since the merge suite runs on the gate host in the train anyway, and its ledger line carried no reason.

**What changes.**
- A stack may carry its own `preflight`. Exit 3 means "this host cannot run this stack"; any other non-zero "the host is broken".
- **On a branch push** a 3 leaves the stack **owed on the gate host**: its selector does not run, the other stacks do, and the output names it. Nothing counts as passed: no push certificate, no stamp.
- **Only a host check the integration branch has may defer.** The stack's `preflight` must stand there unchanged, its argv must name at least one repository file as its own argument, and every such file must be byte-identical to the integration branch's, no symlink. `sh -c "…"` and `-m module` never defer. A branch never declares its own stack unsuited.
- **A merge never defers.** The merge push (before any certificate counts), the train and `finish --tests` run every stack's preflight; any non-zero exit, 3 included, is the host's — the train stops as "environment" and blames nobody. `train.py --preflight ""` replaces only the global check.
- A stack's check runs only when the change gives the stack work; `preflight_timeout` is valid with stack preflights alone.
- **Every skip needs a reason.** `PROCESS_SKIP`, pre-commit's `SKIP=process-gates` and a hook's `--bypass NAME` require `PROCESS_SKIP_REASON="<why>"`; without it the push is refused, with it the ledger line keeps it. A dispatched session is refused first, as before.

**Effect.** A host that cannot run a stack pushes its branches without an owner skip, and still cannot merge them. Every remaining skip names its reason.

**Update.**
- A pure update. Without a stack `preflight` only the skip reason is new: set `PROCESS_SKIP_REASON` alongside any skip.
- To use it, give a stack a host check as a committed file that exits 3 where the host cannot run the stack, e.g. `"preflight": ["python3", "scripts/host_check.py"]`, and land it on main first.

**Changed sections.**
- `testing.md` (One test path: A host that cannot run a stack; Skipping)
- `train.md` (the train's preflight; Skipped gates)
- `git-hooks.md`

Details: [Plan](docs/analysis/2026-11-03-v2.85.md) #373

## v2.84.0 — Images and notes without the software chain; UI work that says how it was considered · 2026-11-03

**Why.** Two owner concerns. First, storing an image, a recording or a note ran the whole software chain: a test suite on the merge push, `--tests` in `finish`. The friction once pushed agent tooling into a separate repository (#366). Second, UI work should show that sizes, states, navigation forward and back and the project's own UI rules were considered — not judged by a machine, but considered (#368). Both had to stay content-driven, not a per-project switch.

**What changes.**
- **Quiet ranges.** A range whose every path is bookkeeping (`.process-work/`) or **inert** runs the gates and no suite, on the merge push too. `finish.py --apply` merges it without `--tests`, says so, and writes no merge certificate. The certificate itself is untouched.
- **What is inert.** The area `inert` in `testing.local.json` names where media and notes live. A path is inert only when all hold:
  - its type is an image, audio, video, `pdf` or prose (`md rst adoc`, not `txt`);
  - the integration branch's file names it — a branch never declares itself inert;
  - it is not protected (gate code, `docs/process/`, `.claude/`, `.github/`, `.specify/`, the copier answers);
  - no stack glob, pin target, `tests` directory or map target covers it.

  Every doubt is code. A build file, configuration or lockfile is never inert.
- **`quiet.py [BASE..HEAD]`** prints each path's class and exits 0 only for a quiet range, for projects whose own pre-push hook decides about the suite.
- **`ui-check`**, a new template gate in every project, no module switch:
  - A Tier 2+ plan the branch adds answers a `ui-check:` block when it declares a design contract or the branch changes UI paths (`areas.ui`, or a design-contract registry's `paths`).
  - One line per axis: board, viewports, themes, states, navigation, interaction, content extremes, accessibility, rules. `rules` names the UI rule files checked against, the reuse decision and every deviation; a registry's `rule_sources` makes it cite one of those.
  - A plan that only carries UI along writes `ui-check: n/a — <reason>`; one that declares a contract cannot.
  - The gate checks that the questions were answered, never the answers. The review bundle and the digest show each block with its counts and every `n/a`.
- **The gate starts observing.** Template gates on the runner's `OBSERVE_FIRST` list start as if their first record were `shadow --observe`, in `gate_modes.fold`. `gate_modes.py restore ui-check` arms it. A project gate of the same name keeps its mode; dropping one needs a record (`gate-handover` is red until then).
- **Gate modes.**
  - The sentinel no longer restores an observed gate on a breached guardrail; it never blocked, so there is nothing to roll back to.
  - `--observe` now applies only to a gate that never blocked. After a `restore`, or after any earlier record, it counts as plain shadow, and the CLI refuses it, also for template gates that blocked from their first run.

**Effect.** An image or a note lands with the gates and without the suite. UI plans carry a short, structured account of how the UI was considered, and the reviewer sees every `n/a`.

**Update.**
- A pure update. Without `areas.inert`, the only change in B is that `finish` merges a bookkeeping-only range without `--tests`.
- `ui-check` runs in every project, observing, and is silent without UI. Promote it with `gate_modes.py restore ui-check --reason …` once the branches in flight have merged.
- A project with its own pre-push hook calls `quiet.py` before its suite; a `testing.local.json` with only `areas` is valid for that.

**Changed sections.**
- `testing.md` (Inert changes — images and notes without the software chain; One test path; Areas)
- `commits.md` (Merging)
- `train.md` (Who pushes to main)
- `risk-tiers.md` (Tier 0)
- `optimization.md` (gate modes: new gate, new template gate)
- `review-checklist.md` (Surfaces)
- `design-contracts.md` (UI check)
- `/plan`

Details: [Plan](docs/analysis/2026-11-03-v2.84.md) #366 #368; follow-ups #371 #372

## v2.83.0 — Gates by what a change contains · 2026-11-03

**Why.** The owner's principle: gates apply by the content of a change. A UI lint has nothing to say to a backend-only push. Before this release, only a project's own gates could be limited to raw path globs, there was no shared notion of what the project's areas are, and the runner's summary called a skipped or disabled gate "passed". Separately, attest asked for another issue's criterion when the spec cited it as `#N/AC-x`, and recommended the very form already written (downstream #2840).

**What changes.**
- `testing.local.json` names the project's **areas** once, as globs: `"areas": {"ui": [...], "ios": [...]}`. An empty list means "no such content here".
- A local gate in `gates.local.json` may name the areas it is for (`"areas": ["ui"]`). It runs when its area is in the change and is skipped otherwise, with the reason in its event.
- Areas count as the union of the integration branch's file and the checkout's. A branch can widen an area, never narrow it to skip its own gate. A new area and the gate naming it can land together. If git cannot name the paths, or the checkout's file cannot be read, the gate runs.
- The summary line counts gates that were skipped, failed without blocking (shadow or sampled), or not run by their mode separately. It never calls them passed. With none of these, the wording is unchanged.
- A spec citing `#N/AC-x` no longer makes that criterion the work's own.

**Effect.** A project's checks for its product run where they apply, and the output says plainly what did not run.

**Update.** A pure update. Without `areas` nothing changes. Template gates are process gates and still run on every push.

**Changed sections.** `testing.md` (One test path, Areas — gates by what a change contains)

Details: [Plan](docs/analysis/2026-11-03-v2.83.md) #369 (in part) #366 #368 (next release)

## v2.82.0 — Works in a locked-down sandbox · 2026-11-03

**Why.** In a sandbox that reaches GitHub but not the package index, the process stopped twice. `specify init` writes the `/speckit-*` skills into the agent's skills directory. A project that ignored that directory never committed them, without a warning, so every fresh clone lacked the commands and needed the Spec Kit CLI, which the sandbox refuses (#363). And every gate that declares PyYAML was started through `uv run`, even when the system Python already had it. Without PyPI, uv failed. The gate runner then said only `FAILED gates: …`, and every push was refused (#365). An experiment in a fresh repo without network access confirmed both.

**What changes.**
- Setup commits `.specify/` and the kept skills, names the skills the flow uses, and shows the `.gitignore` form that works when the skills directory or its parent is ignored. The three dropped skills are removed for `.agents/skills` too, in skill and command form.
- The `speckit` gate reads the installed integrations' manifests and notes skills never committed to HEAD (naming the ignore rule), committed ones missing from the checkout, a dropped skill that came back, and a committed skill no manifest lists. It never blocks on a skill; odd manifest data or no git reads "unverified".
- A gate runs with the current Python when that Python provably carries the gate's declaration: requires-python, every requirement in an accepted version, and a findable module. Only otherwise does it go through uv. The gate runner itself is started the same way.
- When a gate most likely never ran because uv or an import failed, its section names a launch problem, not a gate finding. The gate stays red.
- `SYSTEM-REQUIREMENTS.md` gives the route without the package index: Python ≥ 3.11 with PyYAML 6, and hooks through `install_hooks.py`. A project's own pre-push hook calls the frame with `python3`.

**Effect.** With the skills committed and a Python that has PyYAML, a sandbox clone runs the Spec Kit flow, all gates and the push without reaching PyPI.

**Update.** A pure update. A project whose Spec Kit skills are not committed sees the new note and commits them once, adjusting `.gitignore` as the setup shows. A project with its own pre-push hook that runs `uv run scripts/process/pre_push.py` or `uv run scripts/process/gate_runner.py` switches to `python3` where it needs to work without the package index.

**Changed sections.** `modules/speckit.md` (Setup, What the gate enforces), `testing.md` (One test path, Gates must survive a fresh checkout)

Details: [Plan](docs/analysis/2026-11-03-v2.82.md) #363 #364 #365

## v2.81.0 — Measure correctly first · 2026-11-02

**Why.** Two independent analyses of which KPIs the process needs per step (#356, #357) found that the cockpit miscounted in a real project. It read only the first-parent chain of main: after main was merged into a branch and fast-forwarded onto it, 109 of 168 train merges in three weeks were missing, without a warning. `losses` showed "high" confidence over 93 issues without a single value, `cost` counted a message once per content block, and Codex reviews could not say where a finding came from. Empty columns gave no reason, so a project's missing configuration read as a gap in the template. The v2.80.1 plan rule had no severity and reached only the Claude command (#351, review of v2.80.1).

**What changes.**
- The population follows the second side of a merge without a marker, and every range stops at all earlier events, so nothing is counted twice. A `finish` range sums its commits' lines. The header names the events reached that way.
- `losses` takes its confidence from the issues with a value; `cost` counts a message once.
- Codex findings carry `origin=` (`draft`, `fix`, `late`, or none when the reviewer cannot tell).
- An empty token or escape value names its reason, for example "transcripts not configured" or "no Regression-of trailer since the window's start — unmeasured, not zero".
- `rounds` shows compliance with the owed record lines (ROOT-CAUSE, REPLAN, `kind=` on blockers), from the version that introduced each duty at the head the review saw, and shows optional fields as coverage, apart. `baseline` and `works` show the outliers' share of rounds and lines, `baseline` the revert rate, and `baseline --split-version vX.Y.Z` compares works by the version their first review saw.
- The plan rule from v2.80.1 now stands in `workflow.md` for every harness. An unsourced fact and an `[assumption]` get one severity: blocking only when what a decision rests on is contradicted by the code or contract, otherwise minor.

**Effect.** The cockpit's numbers cover the whole history and say where they are thin; whether a rule is followed and whether it works become measurable before the next rule is added.

**Update.** A pure update. A project with its own Codex review schema adds the optional `origin` field or leaves it out; no gate requires it. Numbers from `baseline`, `works`, `size` and `load` change where main was ever fast-forwarded onto a branch that merged it; compare new runs with new runs.

**Changed sections.** `review-checklist.md` (Completeness), `workflow.md` (Plan), `telemetry.md` (The KPI cockpit), command `/plan`

Details: [Plan](docs/analysis/2026-11-02-v2.81.md) #360 #356 #357 #351

## v2.80.1 — A plan cites what it builds on · 2026-10-30

**Why.** Downstream, a plan was written before the API contract was read, and took another agent session's message as fact. Three endpoints it planned to add were already in the contract. Rule 1 treated a sub-agent's summary as an assumption, but not a statement from another agent session, and `/plan` asked for evidence only for the consumers of a change, not for the facts the plan builds on (#351).

**What changes.**
- Rule 1: a statement from another agent session (a peer message, an agent-written issue comment, a hand-over) is `[assumption]` until checked against the artifact it describes.
- `/plan`: a Tier 2+ plan states what it relies on in existing code or a contract with its source (`path:line`, the contract section, or a command and its output) or tags it `[assumption]`; a plan whose work depends on an API names the contract place it read. No new section and no gate.
- Plan review: a fact the plan builds on with neither a source nor an `[assumption]` tag is a finding, and so is an `[assumption]` a decision rests on that a read could have settled.

**Update.** A pure update; no steps.

**Changed sections.** `mandatory-rules.md` (Mandatory Rules), `review-checklist.md` (Review Checklist; Completeness), command `/plan`

Details: #351

## v2.80.0 — Measure where the process grows, and cut it where it costs · 2026-10-28

**Why.** Projects slow down as they grow: Kenni clearly, spkiam beginning. An eight-week analysis of Kenni (9,111 commits, 281 train merges) found the share of pure process commits rising from about a third to two thirds, and the review rounds rising with a work's size and with the number of stacks it spans. The analysis ran by hand, because the KPI cockpit counted `works 0` on every clone: it took its merged works only from host-local data (#341). Cost per work (#314), value per round (#318) and escapes per tier (#320) were open questions without numbers. Separately, Kenni's `tidy.py --apply` could not push the spec directories it publishes: `plan-structure` judged their archived plans by today's rules, and a re-run of `publish_and_prune` would have posted 46 plans a second time (#343).

**What changes.**
- The cockpit reads merged works from git: every train merge (`train: merge <branch>`) and every `finish` archive commit on the integration branch is a merge event; its issues come from `Closes`/`Refs` lines, else from the plans it carries. A work is an issue with its events (stacked phases sum up); start is the earliest author time, end the last event. The header of each report names the source of its population, mixed ranges, merges whose plans git could not read, ranges unknown, works joined to no plan or REVIEW line, commits outside any merge range and a shallow clone. Escapes, the integration branch and the process version come from `tower.integration_ref`; a failed git read is unknown, never zero.
- `works` (new, #314): one row per merged work — tier, kind (`fix`, `change`, `template-update`), plan and code rounds, lead time, session time and sessions per model family where the host has them, product lines; median and p90 per tier and kind.
- `rounds` adds a table per round number (1, 2, 3, ≥4), code and plan reviews apart: median blockers, share of works still blocked, share of blocks on lines unchanged since round 1, median cost where the host has it (#318).
- `baseline` adds per tier: merged works, escapes over closed windows (open ones beside), median rounds and tokens; under about 20 works marked `thin` (#320).
- `load` (new): week by week over merge events — process and product lines and their ratio, median process files per merge, merges without a product file, the lines committed outside any merge range (a steward's records straight on the integration branch), the trend.
- `size` (new): review rounds by a work's product lines (<200, 200–500, 500–1500, >1500) with rounds per 100 product lines and process lines per product line per band; one stack against several (stacks from `testing.local.json`); the code files most works touched; the share of product lines on files that no longer exist.
- `report` runs `baseline`, `works`, `load` and `size` too. `load` and `size` classify paths with `tower.is_process_path` and say they are a proxy.
- `/plan` advises, without a field or gate: a plan expecting well over about 500 product lines checks a split into stacked plans along the contracts, work across stacks checks cutting the contract first; every split costs a fixed set of process, and `size` shows in the project whether it pays. An open approach starts with a throwaway spike (no review, no merge; its result is a plan). `/review`'s size warning and `/brainstorm` point there.
- `.process-work/.gitignore` ignores generated files under `reviews/` (`*.log`, `*.jsonl`, `*.json`, `*.txt`, `*.gz`, `*.patch`, `*.diff`); reports (`*.md`) and images stay versioned.
- `plan-structure` treats a plan that `publish_and_prune` archived (`specs/<slug>/plan.md` → `.process-work/plans/archive/<slug>.md`) as history when the same text stood there at the integration ref at Tier 2+ (new work under an old slug is still judged), as it already did for plans `/finish` archives (#343).
- `publish_and_prune` posts only the parts an issue does not hold yet, and its verify reads back every part of the run instead of any marker comment; issue comments it cannot read refuse before anything is posted (#343).
- A rule budget: a new check names its expected yield; one that over eight triaged weeks never blocked alone and found no confirmed defect is a candidate for removal — without eight covered, triaged weeks the answer is unknown. The monthly review asks for it.

**Effect.** The cockpit answers on any clone where the process load goes, how size and stacks drive rounds, and what a work costs per tier; the relief rules are advice the project can check against its own numbers instead of new gates.

**Update.** A pure update; a `tidy --apply` held back by #343 can run again after it — already posted parts are skipped. A project that already versions generated files under `.process-work/reviews/` removes them from the index once (`git rm -r --cached` on the new patterns); reports and images stay.

**Changed sections.** `improvement-monthly.md` (What you review), `journal-state-plans.md` (Review reports), `optimization.md` (The process as a check graph), `telemetry.md` (The KPI cockpit), `speckit.md` (The Tier 2+ flow), commands `/brainstorm`, `/plan`, `/review`

Details: [Plan](docs/analysis/2026-10-28-v2.80.md) #341 #314 #318 #320 #343

## v2.79.0 — Gates that hold in daily work, and the invariant in the plan · 2026-10-27

**Why.** Since v2.78 the consuming projects reported gates that decided wrongly in daily work. The merge train boarded a branch the steward had held with `report.py blocked` (#326). Two branches passed their branch push and review and failed only at the push to main, because a Transitions test cell named no path (#327). attest did not know test titles from `it.each` tables (#328) nor `*.vitest.*` files (#300). Interactive workers stalled for hours on a permission prompt for a shell form the allowlist cannot match (#323). The first project on a fresh install (spkiam) added `finish.py` without a remote (#330), attest messages that left the next step to guesswork (#332), and plan rounds that blocked on a wrong count (#329). Separately, three works needed about six code rounds each and converged only once their design named an explicit invariant (#312).

**What changes.**
- A branch whose latest holding report is a steward's or worker's `blocked` does not board the train, whatever its archived plan or REVIEW records say; the reason names the report. Only a newer `pushed` or `review-pass` releases it — `idle` from `dispatch stop`, `planned` and `done` do not. The train's own `blocked` (a conflict, red with it aboard) describes a run and holds nothing. A published report without a worker or with a non-numeric epoch is skipped instead of stopping the train. The train reads the reports of this host and the published ones of other hosts (`report.py blocked --sync`); it fetches them best effort.
- `plan-structure` owes test evidence from the first push of a bound Tier 2+ plan, not only once a task is ticked or at the merge push: every `AC-<id>` line and every Transitions test cell names `<path>::<test>` (the file may not exist yet) or `struck — <reason>`.
- A Transitions section carries an invariant line: `Invariant: <statement> — owner: <owner> — <path>::<test>`, or `Invariant: none — <reason>`. The gate reads it from the right, so the statement may contain ` — `; the owner may stand in backticks. The plan review's state-space step asks whether it holds for every transition.
- attest reads a test title as the literal that directly follows the test keyword — `it("x"`, `it.only("x"`, `test.skipIf(c)("x"`, RSpec `it "x" do`, Rails and ExUnit `test "x" do`, a call split after `it(` — so a table cell that mentions `should` declares nothing. An `it.each`/`test.each` title declares the names its template covers (`%d`, `%i`, `%$` only numbers, `%s`, `$name`, `${…}` any text); `describe.each` declares no test. Whether a table row produces exactly that name is not checked, and a string whose text is a whole test call still declares.
- `*.vitest.*` counts as a test file in attest's defaults, the review bundle and the human digest.
- attest refuses a `--journal-dir` that is the shard it adds itself (`issue-<N>`), names the full SHA when a short one resolves uniquely, and on a code-review block prints the round for ROOT-CAUSE and REPLAN and what the pass will need (`AC-<id>` lines, the `red_evidence.py` call). `red_evidence.py` refuses the same shard.
- Every worker prompt of the Claude policy ends with a shell-form block: one simple command per Bash call, no shell variables, expansions, brace groups, subshells or `eval`, files written with Write/Edit, reading with Read/Grep/Glob. The policy key `worker_shell_form` replaces it (`""` turns it off); the Codex variant ignores it. The remote hand-over names `report.py … --sync` instead of environment variables.
- `finish.py` in a repository without any remote merges locally: it runs the gates as the push to main would, runs the suite given with `--tests` (a bare `--tests-passed` is refused: no pre-push runs it), rebases onto a moved local main, fast-forwards, deletes the merged branch, and writes no certificate. Remote-tracking refs the gates anchor on, left without a remote, are refused with the command that removes them; a failing ref listing is a blocker too. A repository with another remote than `origin` keeps today's path.
- A wrong number or list in a plan that the work acts on (a count a test will check, the files a task changes) is `minor` with `action=fix`, never blocking unless it hides an undecided behaviour; a tally nothing acts on stays a `nit`.

**Effect.** A held branch stays held until someone says it is fixed; a plan's test evidence is complete before the first review instead of at the merge; table-driven Vitest and Jest tests can be traced; workers no longer wait on prompts the allowlist cannot answer; a local-only project finishes without a failing push.

**Update.**
1. Tier 2+ plans in flight on a branch: from the first push after the update every AC line and Transitions test cell needs `<path>::<test>` or `struck — <reason>`, and every Transitions section an `Invariant:` line. Plans on main and plans archived on main are not affected.
2. After a steward's or worker's `blocked` report, release the branch with `report.py pushed` after the fix, or `review-pass`; pushing alone no longer releases it.
3. A project that overrides `review_evidence.test_files` in its policy adds `*.vitest.*` itself.
4. A project that appends its own shell-form text to worker prompts sets `worker_shell_form`, or drops its own copy.

**Changed sections.** `commits.md` (Merging), `design-template.md` (Sections), `journal-state-plans.md` (Plans), `refute.md` (Refuting a plan), `review-checklist.md` (Completeness), `tower.md` (Dispatch and the model policy), `train.md` (Boarding — computed, never claimed; The run), `verification-independence.md` (The review bundle — the portable interface to any reviewer), commands `/execute`, `/finish`, `/plan`, `/review`

Details: [Plan](docs/analysis/2026-10-27-v2.79.md) #326 #327 #312 #328 #300 #332 #323 #330 #329

## v2.78.1 — A pass rests only on evidence that reaches the repository · 2026-10-25

**Why.** `attest` read ROOT-CAUSE and skip lines from every journal shard in the worktree, also uncommitted ones, while its commit carried only today's shard and explicit `--with` paths. Evidence in another day's uncommitted shard could authorize a committed pass without ever landing in the repository. Separately, `plan-structure` accepted a `## Transitions` table whose delimiter row named fewer cells than its header.

**What changes.**
- The evidence owner counts a journal line only when it is committed at the reviewed head or lies in a file the same attestation commits (today's shard, `--with`). Only this work's counted evidence — its ROOT-CAUSE and the skip kinds the journal may carry — can refuse a pass; foreign work and kinds read from the plan alone stay invisible. Such a line only in another uncommitted shard is refused with its file and line, never counted silently.
- Evidence appended to today's shard lands with the REVIEW line as before; no new record list sits beside the evidence owner.
- `attest` reads every record once and commits exactly the bytes it checked — each path once. A failing index or ref update exits non-zero and loses nothing.
- A blocking REVIEW line of the work that is neither committed nor carried by the attestation is refused by name instead of counted.
- A record staged with other bytes than the worktree and HEAD hold is refused instead of overwritten; the foreign staging stays.
- While it writes, `attest` holds the index's own `index.lock`, so a parallel `git add` fails instead of being overwritten; today's shard is appended through a descriptor checked for identity and content. A split index is refused.
- The attest commit runs `git commit`'s hooks as before (pre-commit, prepare-commit-msg, commit-msg) on the commit's own index; a hook that refuses stops the commit with the line written and staged. A hook that stages more into that commit is refused instead of committed, and `post-commit` does not run for it.
- A symlink or submodule committed as a record, or as a directory records lie under, is refused instead of read as an empty home.
- `attest --archive` no longer moves the plan: it refuses before reading anything and names the way to archive. Every way of moving a file after the check could lose another process's bytes; the gate recognizes a plan archived by a later `git mv` commit by its content, as it does after `/finish`.
- `plan-structure` compares the cell counts of a table's header and delimiter row (GFM) and reports a mismatch as a finding.

**Update.** No steps for the template's own commands. A script or habit that runs `attest … --archive <plan>` drops the flag: attest first (with `--with <plan>` when records are appended to it), then `git mv <plan> <archive path> && git commit` — the refusal names the path.

**Changed sections.** `verification-independence.md` (Bind the verdict to the reviewed range)

Details: [Plan](docs/analysis/2026-10-24-v2.77.3.md) #308

## v2.78.0 — A finding names its place; blocks on old code are counted · 2026-10-24

**Why.** The Claude Code team found by git blame that 59 % of repeatedly flagged code had been there since round 1 (#311). We wanted the same number for our review rounds and could not get it: in Kenni's 571 review reports only 24 % of the FINDING lines named a `file:line` at all, free in the title, and of 37 blockers in round 2 or later two could be measured.

**What changes.**
- A FINDING line has a place field, `at=<path>:<line>`, `<path>:<first>-<last>`, `<path>` or `-` (no single place). The github-issues report gate requires it on every blocker and major a branch adds, like `class=`; findings that stood at the fork point stay valid, and classifying or placing an old finding does not make it new. The review bundle and the Codex result schema ask for it; a Codex run started before the update is handed off with `at=-`.
- `process_kpis.py rounds` and `baseline` report old-code blocks (#311): the `sev=blocker` findings of code reviews in round 2 or later whose lines stand as they did at a head of round 1, as a share of the measured ones, per round and per work, with what could not be measured named by reason. The comparison is by tree content, so a rebase between rounds changes nothing while round 1's head exists.

**Effect.** From the first review after the update on, the cockpit shows how many late blocks fall on code round 1 already saw — the measure for #310 (stable finding ids, next) and for any change to the review rounds.

**Update.**
1. New blocker and major findings a branch adds carry `at=`; project-owned review prompts (briefs for other reviewers) add it to their FINDING form.
2. Reports on main stay valid.

**Changed sections.** `verification-independence.md` (The review bundle — the portable interface to any reviewer), module `github-issues` (Review and audit visibility), module `telemetry` (The KPI cockpit), command `/review`

Details: [Plan](docs/analysis/2026-10-24-v2.78.md) #311

## v2.77.2 — A pytest parameter with brackets keeps the whole id · 2026-10-23

**Why.** `red_evidence` cut a pytest parameter suffix at the last `[`, so a valid id such as `test_x[a[b]]` was read as `test_x[a` while `attest_evidence` reads `test_x`; a valid red-to-green proof was refused on the pytest and JUnit paths.

**What changes.**
- `attest_evidence` owns the test-name normalization as the public `attest_name`; `red_evidence` calls it on both paths and carries no own `[` rule.
- A parameter value may contain brackets, `]`, commas, Unicode or be empty; the identity is the function attest resolves.
- The written reference form is unchanged.

**Update.** No steps.

Details: [Plan](docs/analysis/2026-10-23-v2.77.2.md) #306

## v2.77.1 — Fixes from the v2.77.0 uptake · 2026-10-23

**Why.** v2.77.0 could report a fix as proven while no single test went from red to green: two JUnit cases with the same file and name but different classes were folded into one, so a red-then-skipped case beside an always-green one looked green. Separately, `process_kpis.py findings` crashed on any FINDING line, the review bundle named the next round for a second lens on a blocked head, and the plan-structure docstring described a looser Transitions heading than the gate enforces.

**What changes.**
- `red_evidence` keeps JUnit cases apart by file, class and name and refuses a written test reference the gate reads as another case of the run, or — with `--sites` — does not read as this test; nested Python classes keep their whole chain. The reference form for other languages is unchanged.
- `process_kpis.py findings` exits zero and counts distinct works; the bundle names the blocked round and the `--round` attest accepts; the docstring states the level-2-or-deeper Transitions rule.
- The lens-round rule now lives in `attest.py`; the bundle and the Codex handoff share it.

**Update.** No steps.

Details: [Plan](docs/analysis/2026-10-23-v2.77.1.md) #303

## v2.77.0 — Plans that decide the state space, review-fix rounds that fix the class · 2026-10-22

**Why.** In Kenni's review history (510 issues, 808 rounds), 39 % of the blocking findings in the longest works were plan gaps and 35 % came from the previous round's fix; review noise was none. Fix-induced defects grew with the size of a fix pass (6–9 findings: 46 % of next rounds blocked again, 10 or more: 86 %), and a red test first did not lower them (41 % against 40 %). Mandatory rule 4's "increment or rebuild" after the second block was prose, attest read a ROOT-CAUSE only in the plan while `red_evidence` writes it to the journal, and a required-records fact git could not tell fell away in silence for every fact but two.

**What changes.**
- Two required records (#293, #297): from the second blocked code round of a work, each follow-up block owes `REPLAN work=<id> round=<r>: increment|rebuild — <why>` in the plan; every blocked round owes a class test — `ROOT-CAUSE … — sites: <sibling sites> — <path>::<test>` with a test that stands at head (`red_evidence.py --sites` writes the form), or `sites: none — <reason>` for a round without a code defect. Only rounds and records the branch adds count, compared with its fork point by content; a reasoned `skipped replan|class-test` is the way out.
- attest refuses every pass a fact it cannot tell would leave undecided, and reads ROOT-CAUSE lines and the new skips in the journal too.
- `plan-structure` checks a plan's `## Transitions` table (also in a Spec Kit plan the branch adds): a `Test` column, at least one row, every cell filled, and once tests are due a `<path>::<test>` or `struck — <reason>` per row.
- The github-issues report gate requires `class=` on every blocker and major finding a branch adds.
- The plan review gains a STATE SPACE step and calibration (an undecided failure class is at least `major`); Execute gains "Fixing a review round" (sibling sites, differential test, passes above about 300 lines or six findings in steps, REPLAN first); a measured old/new differential counts as score 100; the failure catalog gains "Decision after an await on a stale snapshot"; the delta bundle warns on a large fix pass.
- Reports carry `round:`; `process_kpis.py baseline` counts blockers by origin, rounds with and without a plan review, fix findings against the fix-induced blockers of the next round, and skips by kind.

**Effect.** A second block can no longer be patched over without the rebuild question, a fix names the class it closes and the sites it checked, and the baseline shows whether fix-induced blockers and fix rounds go down.

**Update.**
1. Works already in flight: a pass after two or more blocked rounds the branch added owes the REPLAN lines and the class-test causes — or `skipped replan|class-test work=<id>: blocked before v2.77`; a new blocker or major finding of your own without `class=` gets one; a plan in flight with `## Transitions` gets a `Test` column.
2. Reports on main and plans already merged stay valid.

**Changed sections.** `design-template.md` (Sections), `failure-catalog.md` (Facts and state), `improvement-monthly.md` (What you review, What you produce), `journal-state-plans.md` (Review attestations), `mandatory-rules.md`, `refute.md` (Refuting a plan), `review-checklist.md` (Decisions — recorded, not embodied silently), `tower.md` (Dispatch and the model policy), `verification-independence.md` (The review bundle — the portable interface to any reviewer, Bind the verdict to the reviewed range, Enforcement), `workflow.md` (Execute, Review), module `github-issues` (Review and audit visibility), module `telemetry` (The KPI cockpit), commands `/execute`, `/plan`, `/review`

Details: [Plan](docs/analysis/2026-10-21-v2.77.md) #293 #297

## v2.76.1 — A dispatched Codex report is readable; another issue's criterion is not required · 2026-10-21

**Why.** Two template defects reached Kenni. The Codex dispatch wrote the report's title above its header block. The header is the block up to the first blank line, so the github-issues report gate read no `review:` and refused the push: twice on one day (Kenni #2683, #2691), each fixed by hand. `check_review.report_header` read no `work:` from such a report either. And attest counted every `AC-<id>` in a plan as a criterion of the work, including one the plan only cited from another issue ("up to the AC-11 measurement (#2659)"). It then refused a pass for a test that criterion never owed. A third came from Kenni #2338: the Codex handoff attested the issue number, and an issue split into several plans made attest refuse it, with no way to name the plan.

**What changes.**
- The Codex dispatch writes the header block first and the title after it (#286).
- A plan cites another issue's criterion qualified, `#2659/AC-11`: attest does not require it and names it in a note (#287). A bare `AC-<id>` stays the plan's own — prose cannot tell a citation from an own criterion with its origin — and its refusal now names the qualified form as the way out.
- A dispatched Codex review records its work: the issue number, or — when that number names several plans at the reviewed head — the slug of the plan it reviews. The handoff attests with it, and the fallback hint names it (#290).
- `verification-independence.md`: a read-only reviewer through opencode also needs redirects, pipes and chains denied — an allowed `git show*` let a review write `git show … > <file>`.

**Update.** A plan that names another issue's criterion writes it `#<issue>/AC-<id>`; a bare id stays required, and attest says so. A dispatched Codex report written before the update keeps its title on top: move it below the header block if the gate refuses it.

**Changed sections.** `journal-state-plans.md` (Plans), `verification-independence.md` (The review bundle — the portable interface to any reviewer)

Details: #286 #287 #290

## v2.76.0 — Deterministic checks before review, the measure of their effect · 2026-10-21

**Why.** Kenni's review history (315 reports, 1,694 findings, dev-process #277 step 0) showed that of the 423 blocking or major findings only 85 needed a reader's judgment; the rest a rule or a test could have caught. Seven of twenty findings where a check never took effect were rules that only printed a warning, seven more were rules that existed only as prose. A template update could not clear its own review, a train carrying one was refused, and a test run under `MAKEFLAGS=-n` passed the push hook.

**What changes.**
- Required records (#282): one table, `review_evidence.required_records` in `model-policy.json`, says what a work owes — a REFUTE for gate code and from Tier 3, a ROOT-CAUSE line after three fix commits on one file, the owner's `DECISION <date> owner:` behind a `review-waived:` line, wherever the plan lives (active, archive, Spec Kit) and already at `/finish`. attest refuses without the record or a reasoned `skipped <kind> work=<id>: <reason>` (the owner's word cannot be skipped); a project appends rows under `required_records_extra`. The bundle reads its refute warning from the same table.
- New core gate `plan-structure` (#278): in a Tier 2+ plan the branch adds — active or already archived, or raised here from Tier 1 — each `AC-<id>:` criterion has exactly one `shall`, an id used once, and — once a task is ticked and at the merge push — its planned test (`AC-<id>: <path>::<test>` or `struck — <reason>`, the grammar attest accepts); at the merge push no task is left `- [ ]` without `struck:` or `moved: #N`. Project sections, further `shall` words and a story registry come from `plan-structure.local.json`, read at the integration ref.
- The review checklist can be scoped to the diff (#281): `review-sections.local.json` maps sections to path classes; the bundle leaves out sections no touched class reaches and names them, and keeps every section when a path falls into no class.
- FINDING lines carry `class=mechanical|testable|judgment` and `rule=<check>` (#276); `process_kpis.py findings` counts them and names a check that repeats across works. The Codex reviewer writes both.
- `process_kpis.py baseline` (#277): per merged work in one or two date windows, the medians of tokens, review and fix rounds, findings and lead time, the tokens stated per phase, escaped works and the change-failure proxy. `testing.md` gains "Classes, not cases"; the github-issues module ships a verification-change template with "Replaces" and "Measure".
- Dispatch (#270): `start` and `queue add` take `--class`, the class travels through the chain; `report.py` takes the state `failed` (crash, timeout — listed high by the tower) and `--usage input=…,cached=…,output=…[,cost_usd=…]`, shown by `models`; a policy cell's `status_file` is a liveness signal. `deepseek-` is a model family of its own.
- `verification-independence.md` adds a reviewer through opencode (an OpenAI-compatible model such as DeepSeek): the model declared with `reasoning` and `tool_call`, read-only repository access, and a brief with `verified=` and a scope per lens — measured on this release's cross-model review, nine in ten findings held with read access, one in six from the diff alone.
- Fixes: a template update's own review report no longer counts as unseen project delta (#272); the gate judges a template update in a train on its own branch (#271); a test run under `MAKEFLAGS=-n` or a variable from `certificate_env` refuses the push, and a green stage retry writes the merge certificate (#265); an in-flight Spec Kit plan owes presence and own family in the gate and in `finish.py` (#266); `due_measurements.py` names a missing milestone file (#259).

**Effect.** Defects a rule or a test can catch are caught before the review, warnings that nobody had to follow became duties with an explicit way out, and the baseline shows whether fewer fix rounds and tokens per work follow — with escaped works as the guard.

**Update.**
1. Nothing is required for existing plans: `plan-structure` binds only plans a branch adds.
2. Stricter than before:
   - every Tier 3 code-review pass needs a REFUTE line of the work or `skipped refute work=<id>: <reason>`;
   - three fix commits on one file need a ROOT-CAUSE line or a skip;
   - a `review-waived:` plan in flight needs `DECISION <date> owner: …`; `/finish` asks for it before archiving;
   - a new Tier 2+ plan's criteria follow the EARS line form with one `shall` (a project writing in another language adds its word in `shall_words`);
   - a push under `MAKEFLAGS=-n` or a `certificate_env` variable is refused;
   - an in-flight Spec Kit plan blocks `finish.py` without its review.
3. Optional:
   - `plan-structure.local.json` for project sections and a story registry;
   - `review-sections.local.json` to scope the checklist;
   - `class=`/`rule=` on findings;
   - `--usage` and `status_file` for harnesses without transcripts.

**Changed sections.** `journal-state-plans.md` (Plans, Review attestations), `mandatory-rules.md`, `refute.md` (What happens with the findings), `start-here.md` (The standard setup), `testing.md` (Classes, not cases — new), `train.md` (The run), `tower.md` (The worker protocol), `verification-independence.md` (The review bundle — the portable interface to any reviewer), module `telemetry` (The KPI cockpit)

Details: [Plan](docs/analysis/2026-10-21-v2.76.md) #259 #265 #266 #270 #271 #272 #276 #277 #278 #281 #282

## v2.75.0 — Template updates survive a moving main, one fence reading, bookkeeping counted from the runs · 2026-10-19

**Why.** Kenni's v2.74 update needed its ack and its full Tier 3 review again after every train that moved main, although nothing in the update had changed; the train's retry message also named the wrong retry. The three readers of fenced blocks disagreed on what closes a fence, so a quoted `REVIEW … verdict=pass` or `review-waived:` could count as real. Refute and red-evidence lines were still typed by hand, a deleted plan escaped its review, and the v2.74 reviews left smaller residues in attest, finish, the design-contract gate and the review bundle.

**What changes.**
- Template update: the ack and the update's REVIEW carry over to a new main when the old base is an ancestor of the new one and the commits in between touch none of the update's paths; the gate names an expired ack (`ack_expired`), and an update REVIEW counts only when its head saw the update's answers, owned list and project delta.
- The train's retry message says what ran: green under the retry command, a gate flake, or the classic FLAKY.
- Fences: one walk (`check_review.fenced_lines`) for the REVIEW parser, the declaration reader and the clarification gate. They read fences as before. Where CommonMark's closing rule (nothing else on the line, so ` ```python ` inside a ` ```md ` example closes nothing) would read any line of a journal shard, plan or spec document differently, that is a hard finding — a quoted REVIEW or waiver that used to count is now refused. A fence still open at the end of a plan or journal shard that hides `tier:`, `issue:`, `review-waived:`, a REVIEW line, `DECISION NEEDED` or a clarification marker is a hard finding too (a note in the archive).
- A Tier 2+ plan deleted by a push, or moved where no arm reads a plan (`notes.txt`, a subfolder, `archive/<dir>/`), still owes its review; the dispatch chain queues no execute while a branch has no single fork point.
- `refute_line.py` writes the REFUTE line from the refuter's report: the brief now ends with `SCENARIO` and `PATTERN` lines, the tool counts them and takes the next round; the summary is the only free text.
- `red_evidence.py --junit PATH` measures red-before/green-after for any runner that writes JUnit XML (vitest, jest, XCTest); `PATH` is an untracked `.xml` file, and the old tree borrows the installed `node_modules`.
- `process_kpis.py models` shows each model's share of the dispatched sessions' tokens, subagents included.
- `finish.py --tests` without a command runs the configured `merge_suite`; `--tests-passed` is refused while one is set.
- attest: the lowest ranked model class reviews no plan, an unmeasured model report is refused with a hint, and a base without `review_evidence` takes HEAD's stricter tier floors.
- Design contracts: a shallow clone no longer dates old plans by its boundary (a note names `git fetch --unshallow`); status `legacy` registers a pre-registry norm with one note.
- The review bundle carries the `CLAUDE.md`/`AGENTS.md` of the folders a diff touches; `dispatch.py` uses the gate's fork point, and `--plan` finds a plan by the issue it declares.
- `testing.md`: a project whose `merge_scope` skips stages schedules a full run with an alert as the net under its selection.
- The changelog archive before v2.28.2 is now one entry per release, in English and German.

**Effect.** A template update is acknowledged and reviewed once, even when trains merge in between. A quoted example can no longer clear or waive a review, and a broken fence can no longer switch a gate off. Refute and red-evidence records come from the runs, and the token report shows whether mechanical steps really moved to the smaller model.

**Update.**
1. Nothing is required.
2. Stricter than before: a line like ` ```python ` inside a fence no longer closes it; a fence left open that hides `tier:`, `issue:`, `review-waived:` or a REVIEW line is now hard — close the fence. `finish.py --tests-passed` is refused where `merge_suite` is set (use `--tests`). Deleting a Tier 2+ plan without its review is refused on the merge push.
3. Optional: write refute reports in the `SCENARIO`/`PATTERN` form and append with `refute_line.py`; use `--junit` for suites other than pytest; with `merge_scope`, schedule the full run (`testing.md`).

**Changed sections.** `commits.md` (Merging), `journal-state-plans.md` (Review attestations), `refute.md` (The brief, What happens with the findings), `releases.md` (Updating the process template), `review-checklist.md` (Extending this list), `risk-tiers.md` (Template updates), `testing.md` (Test economy — scoped inner loop, full merge boundary), `tower.md` (Dispatch and the model policy), `verification-independence.md` (The review bundle — the portable interface to any reviewer, Enforcement), module `design-contracts` (The registry entry, Hard vs. best-effort (no false-green), Declaring the contract), `/execute`, `/finish`, `/review`

Details: [Plan](docs/analysis/2026-10-15-v2.75.md) #124 #125 #207 #228 #229 #230 #232 #250 #251 #252 #253 #254 #255 #256 #257 #262 #263

## v2.74.2 — `make -k` certifies again · 2026-10-16

**Why.** v2.74.0 refused certificates under MAKEFLAGS flags that change what runs, and it listed `-k` among them. Keep-going hides nothing: make runs the remaining targets after a failure and still exits non-zero. The template's own advice runs the suite as `make -k test-merge`. Kenni's merge suite does exactly that. Two trains failed: the tests that write certificates went red under the inherited `MAKEFLAGS=k`, and the main push was refused.

**What changes.**
- `-k` and `--keep-going` no longer block a certificate.
- `-i`, `-n`, `-t`, `--eval` and abbreviated long options still do.

**Update.** Nothing to do.

**Changed sections.** `testing.md` (Test economy — scoped inner loop, full merge boundary)

Details: #263

## v2.74.1 — The family name /review records clears again from own_family_from_tier · 2026-10-15

**Why.** `/review` records a pass with `--model <family>`, for example `claude`. From `own_family_from_tier` on, v2.74.0 counted only models whose class the ranks know (`claude-opus`), so a pass recorded the documented way cleared nothing in the gate, in `finish.py` and in the train. Kenni found it in the review of its v2.74 update, where it would have refused current Tier 3 passes.

**What changes.**
- A bare family name counts as the project's own family when a ranked class belongs to it (`claude` for `claude-*`). Another family's name (`codex`, `gpt`), a partial prefix (`claude-op`) or a non-name (`opus`) does not.
- The bare name stays classless: a plan review still needs the concrete model id.

**Update.** Nothing to do; only projects that set `own_family_from_tier` notice it.

**Changed sections.** `verification-independence.md` (Enforcement)

Details: #260

## v2.74.0 — Fewer project deviations, Codex handoff fixed, readable CHANGELOG · 2026-10-15

**Why.** After v2.73 Kenni still kept its own kernel text, two gate scripts of its own in the template directory and several overlays, only because the template lacked an option. The new Codex handoff left a failed push behind and asked the catalog in the wrong directory. The CHANGELOG was a commit log without structure.

**What changes.**
- The language of artifacts is a copier answer: `artifact_language: english` (as before) or `conversation` (code, commits, issues and contract docs in English, the operator's prose in the conversation language).
- `review_evidence.own_family_from_tier` lets only passes of the project's own model family clear a plan from that tier on; the gate, `finish.py` and the train ask the same owner.
- The `design_contracts` module has an opt-in duty: with `design-contract-declaration.local.json` every Tier 2+ plan declares its contract or `n/a — <reason>`.
- `due_measurements.py` reports due measurement milestones from `milestones.local.json` until a report carries `milestone: <id>`.
- `/execute` requires every handoff to carry forbidden paths, its ACs and the narrow proving command, and to return red before and green after the change; a larger model needs a named reason.
- Further fixes: a failed attest push is retried, the Codex catalog is asked in the worktree, test titles may hold commas, FINDING lines name their reviewer with `by=`, and MAKEFLAGS that change what runs (`-i`, `--eval`, abbreviations) certify nothing.

**Effect.** A project expresses its specifics through answers and local files instead of its own versions of template files; updates run without kernel conflicts and without gate scripts of its own. The CHANGELOG says per release why something changed and what it leads to, in English and German.

**Update.**
1. A project that writes its prose in the conversation language sets `artifact_language: conversation` in `.copier-answers.yml` before the update; a hand-kept language line in the kernel then goes away.
2. To use the new options: `own_family_from_tier` in `model-policy.local.json`, `milestones.local.json`, `design-contract-declaration.local.json`. Without them nothing changes.
3. Stricter than before: an AC line with a comma in its text that names no second reference is now one reference; MAKEFLAGS with an unknown long option certifies nothing.
4. For Kenni: the steps are in the Migration section of the [plan](docs/analysis/2026-10-15-v2.74.md); the old gate `check_tier3_claude_pass.py` goes only in a follow-up commit after the merge.

**Changed sections.** `kernel.md` (Always-on kernel, only with `conversation`), `start-here.md` (Purpose, Dialogue rules, only with `conversation`), `improvement-weekly.md` (Inputs, Steps), `optimization.md` (The record), `tower.md` (Dispatch and the model policy), `train.md` (The run), `verification-independence.md` (Enforcement), module `github-issues` (Review and audit visibility), module `design-contracts`, `/execute` and its Copilot prompt

Details: [Plan](docs/analysis/2026-10-15-v2.74.md) #231 #237 #239 #240 #241 #242 #243 #244 #245 #246 #247 #248

## v2.73.0 — Codex review attested, overlays for project notes, manual CI · 2026-10-15

**Why.** Kenni ran Codex workers, the per-package handoff rule and the opt-out of hosted CI as its own variants; the template adopts them so Kenni does not drift away. Project notes in template docs had no check for whether a template change breaks them.

**What changes.**
- `--harness codex` for `start`, `queue add` and `policy` starts a Codex worker under a supervisor with a time limit; it requires a logged-in Codex CLI.
- `dispatch.py handoff <branch>` checks evidence, attests and pushes; if Codex is unavailable, a trace remains, with the way out `--harness claude` or `skipped cross-model`.
- `/plan` requires `Execution: delegate | retain-context` with a rationale per larger package; `report.py --execution` and `process_kpis.py execution` show whether delegating costs review rounds.
- `ci.github: manual` renders workflows only via `workflow_dispatch` and without a guard script; it is enforced in the pre-push hook, allowed values are `true`, `false`, `manual`.
- Project notes on template docs and commands live in `docs/process/<doc>.local.md` or `docs/process/commands/<name>.local.md`, anchored with `extends`/`replaces: "<heading>" @<hash>`.
- The `overlays` gate turns red when an anchored section changes, until it is re-stamped with `--stamp`; `template_update.py` lists affected overlays.

**Effect.** Codex becomes a full reviewer and leaves a trace when it fails. Own rules no longer break unnoticed on template changes, but every change to an anchored section costs a review; Kenni no longer needs gate code in `.process-owned`.

**Update.**
1. Anyone who wants `ci.github: manual` sets the answer in `.copier-answers.yml` before the update. Allowed are `true`, `false` and `manual`; the string `"true"` is refused.
2. After the update, move your own notes in template docs and commands into overlays, anchor them and stamp them with `--stamp`. The kernel takes no overlay.
3. For Kenni, before the update: set `ci: {github: manual}` and move `legacy_preflight` out of `scripts/process/_dispatch_codex.py` into a file of its own outside `scripts/process/` — the template replaces that file.
4. For Kenni, afterwards: Codex values into `model-policy.codex.local.json`, own rules into overlays, empty `.process-owned`, adapt or drop the tests of the advisory Codex handoff.

**Changed sections.** `commits.md` (Merging), `start-here.md` (The standard setup, Anchors: what goes where…, Definition of ready), `tower.md` (Dispatch and the model policy), `verification-independence.md` (The review bundle…), `workflow.md` (Plan), modules `arch-onboarding`, `doc-drift-gate`, `feature-registry`, `git-hooks` (Honest ceiling), `sbom` (The gate), all commands and Copilot prompts (new overlay line under the title)

Details: [Plan](docs/analysis/2026-10-15-kenni-backport-2.md)

## v2.72.0 — Merge scope in the certificate, stage timings, struck ACs · 2026-10-15

**Why.** Kenni's changes should live in the template as far as possible. A render with Kenni's answers found 27 differing template files, seven of which Kenni carried as its own gate code in `.process-owned`; that made every template update there a migration.

**What changes.**
- `testing.local.json` knows `merge_scope`, an argv that names the stages of `merge_suite`; a narrower run never certifies a fuller push.
- The train and `finish --tests` delete old stage and timing files before the suite, and the train's memo applies only at the same scope.
- A staged merge suite leaves `stages` and one `<stage>.time` per stage in `<git-dir>/merge-suite/`; `process_kpis.py train-phases` shows median, maximum and skips per stage.
- `AC-<id>: struck — <reason>` or `dropped` removes an own AC from the test requirement; the review report must confirm every strike, otherwise attest refuses.
- Smaller changes: invalid `stale_minutes` and a wrong policy shape are reported, design-contract notes and `.process-work/inbox.md` merge with `merge=union`, CI cancels older runs on branches, never on `main`.
- Docs and commands from Kenni: two test lanes with bounded push waiting, coherent packages in `/plan` (median 53 instead of 183 turns), `/finish --tests` with the `merge_suite` string.

**Effect.** A narrower run can no longer release a fuller push, and the train shows which stage costs time. The first push after the update runs once more, because the configuration now carries `merge_scope`.

**Update.** No steps. Optional for Kenni, in this order:
1. Update to v2.72.0 with the entries in `.process-owned`.
2. Replace `certificate.py`, `testing_config.py`, `test_select.py`, `train.py` and `finish.py` with the new render.
3. Remove the five lines from `.process-owned`.

Details: [Plan](docs/analysis/2026-10-15-kenni-backport.md) #226 #234 #235 #221

## v2.71.0 — Evidence before the pass: cross-model, refute, one test per AC · 2026-10-14

**Why.** In one night Kenni merged six tier-2 branches, each with a pass in review round 1; an audit then found six major defects, four of them tests that cannot turn red. 4 of 4 gate-code branches skipped the refute, and the cross-model run was missing without notice, since both had only warned so far.

**What changes.**
- A code-review pass from tier 2 needs a report (`--with`) with one line `AC-<id>: <path>::<test>` per AC; `unproven` refuses the pass.
- The project declares its test files in `review_evidence` (`python_files`, `python_classes`, `test_files`); the test must really run, not be disabled.
- If the scope touches gate code, a pass from tier 2 needs a REFUTE line in its own plan or `skipped refute work=<id>: <reason>`.
- From `review_evidence.cross_model_from_tier` (default 3), the pass carries `cross-model` or `single-family` with `skipped cross-model`.
- A plan-review pass from tier 2 names, via `--model`, the model ID whose rank is not below the plan session's; plans carry `plan-session model: <id>`.
- Every rule has a committed way out `skipped <kind> work=<id>: <reason>` (`cross-model`, `refute`, `plan-review`, `ac-trace`).

**Effect.** A pass proves what it claims, and missing evidence is countable instead of silent. This costs more mandatory lines; a hand-written REVIEW line still bypasses the check, and whether a test actually checks its AC is for the reviewer to judge.

**Update.**
1. Tier 2+ reviews: write a report with one AC line per AC and attest with `--with`; plan reviews pass `--model`.
2. Plans carry `plan-session model: <id>`; a single-family pass on tier 3 needs `skipped cross-model work=<id>: <reason>`.
3. Spec Kit projects give the plan or `spec.md` AC IDs or put `skipped ac-trace work=<id>: <reason>` in the plan, otherwise every tier 2+ pass is refused.
4. For Kenni: the steps are in the Migration section of the [plan](docs/analysis/2026-10-14-review-evidence.md).

Details: [Plan](docs/analysis/2026-10-14-review-evidence.md) #225

## v2.70.0 — Generated inventories, reader search in the plan, news · 2026-10-13

**Why.** Around 200 blocking review findings from one project, sorted by cause, showed ~47% implementation errors and 10–16% missing knowledge of existing code. The knowledge gaps arose when reading code and from unknown readers, not from a missing overall specification.

**What changes.**
- `inventory.py update` generates inventories (environment variables, jobs, tables, tools) into `docs/inventory/<name>.md` from extractors in `docs/process/inventories.local.json`.
- `inventory.py check` compares byte for byte and is inactive without configuration; the project registers the check in `gates.local.json`.
- `inventory.py for-plan <plan>` lists the inventory lines of the files touched, and `/plan` carries them into the tasks.
- A plan that changes a constant, a default, a timeout, a format or an environment variable documents the search for readers and writers in `## Consumers`.
- FINDING lines optionally carry `kind=` (`knowledge-gap`, `requirement`, `implementation`, `test-gap`, `process`, `environment`), and `process_kpis.py rounds` counts blockers by it.
- Every user-visible change brings a fragment `news/<slug>.md` (`news.py new`); the steward renders `NEWS.md` weekly, with title and labels from `news.local.json`.

**Effect.** Planners and reviewers see inventory and readers before changing anything, and blockers can be analyzed by cause; non-technical readers see what is new. Each project has to write its extractors itself.

**Update.** No steps.

Details: [Plan](docs/analysis/2026-10-13-knowledge-anchors-plan.md) #223

## v2.69.0 — Plan drift measurement, fresh-worktree dry run, two release kinds · 2026-10-13

**Why.** A plan was over 1000 commits old when its execute started, and migrations that delete or replace scripts had no prescribed dry run in a fresh worktree. A test that committed in its own temp repo hit the pushing repo on push.

**What changes.**
- `dispatch.py start --phase execute` measures plan drift; mandate `plan_drift`: `mode` `shadow` (default, log only), `warn` or `block` (overridable with `--stale-plan-ok`).
- A migrating plan, or one that deletes or replaces a gate, hook or lane script, carries a `## Fresh-worktree dry run` with exit codes from a fresh `git worktree`.
- A release is either a plain update or a migration release with its own `Migration` section (`releases.md`).
- `tower.py --wait` wakes on silent workers with no report and no commit since the threshold (`--stale-minutes`, `PROCESS_STALE_MINUTES`, policy `stale_minutes`, otherwise 60), once per silence.
- pre-push removes the repo's git variables (`GIT_DIR`, `GIT_INDEX_FILE`, …) from child processes of gates, test runners and the merge suite.
- `DoD-deviation: …` lines of own plans go into the merge commit; `open AC-3 — …` or `continues #42 — …` keeps the issue open (`Refs #N`).

**Effect.** Stale plans are noticed before work builds on them, silent workers wake the steward, and tests can no longer modify the pushing repo. An issue does not close early when the plan names a deviation from the definition of done.

**Update.** No steps. Plan drift initially only logs; after two to four weeks `nodes` and `flow` show whether the thresholds fit, then the owner decides on `warn` or `block`.

Details: #213 #214 #217 #218 #219 #220

## v2.68.0 — Process as a verification graph: node measurement, gate modes, weekly loop · 2026-10-13

**Why.** The process should deliver more output at the same quality and therefore be able to weaken or remove gates. What was missing was a measurement of what a gate costs and catches, and a safe way to weaken it.

**What changes.**
- The gate runner writes one line per gate run (result, duration, commit, mode) to `process-gate-events.jsonl` in the shared git directory.
- `process_kpis.py nodes` shows cost, blocks and flips per gate, `losses` four loss measures, `outcomes` epics and bugs through to the delivered result.
- `gate_modes.py` sets a gate's mode (`block`, `shadow`, `sampled`, `off`) in the log `docs/process/gate-changes.local.jsonl`; weakening needs an owner line, core gates are exempt.
- The steward calls `gate_modes.py sentinel` daily (rollback when a guardrail breaks); `improvement-weekly.md` and `improvement-monthly.md` describe the loops.
- Token totals count an API message once instead of per line (previously inflated); `flow` ends at deploy, otherwise at merge, and says which.
- Behavior change: `optimize.py` `active()` returns an `Activation` whose truth value is on/off (in v2.67 `if active(...)` was always true), and two running trials switch each other off.

**Effect.** A project sees per gate what it costs and whether it catches anything, can observe a new gate in shadow before it blocks, and roll back automatically when a guardrail breaks. Price: every gate run writes a line, and every weakening costs an owner line.

**Update.** No steps. Optional: label bugs with `cause:*` and `channel:*` and set `outcomes.usable` in the mandate for epics (e.g. `label:acceptance`) so `outcomes` shows coverage.

Details: [Plan](docs/analysis/2026-10-12-closed-loop-plan.md)

## v2.67.0 — Optimization contract with frozen criteria and flow measurement · 2026-10-12

**Why.** The owner wanted a process that improves itself: observe, find the cause, review the improvement independently, deploy it in a bounded way, assess the effect. This lacked a contract that fixes criteria before the trial, and a measurement from the first phase to deploy.

**What changes.**
- `docs/process/optimization.md` describes the control loop; `optimize.py` keeps one record per improvement under `.process-work/optimizations/`.
- Before `piloting` it needs a mandate (`docs/process/optimization.local.json`), budgets and an independent `REVIEWED` line; afterwards criteria, limits, duration and budget are frozen byte for byte.
- A mechanism under trial asks `optimize.py active <flag>` (doubt means off); the owner may adopt, the steward only with `adopt` in the mandate, never the implementer.
- `process_kpis.py flow [--issue N]` follows an issue to deploy or merge: work and wait time, tokens, owner decisions and follow-up defects via the commit trailer `Regression-of: #N`.
- `graph.py build|context|missed` derives edges from plans, test map, git co-change and REVIEW lines and only recommends, never narrowing a gate.
- The steward gets the section "Improvement loop" (daily, not per tick).

**Effect.** A project can run process changes as a bounded trial without anyone loosening the criteria afterwards, and sees where an issue loses time and tokens. Without a mandate and records, nothing changes.

**Update.** No steps.

Details: [Concept and review](docs/analysis/2026-10-12-self-improving-process.md)

## v2.66.0 — One rule for own plans, plan review fail-closed · 2026-10-12

**Why.** Dispatch counted only added plans: a branch that changed the main plan of its issue went straight to execute without a plan review. In addition, `plan_review_due` misjudged or crashed on an unreachable origin or non-UTF-8 git output.

**What changes.**
- Own means a plan added by the branch or a base plan that declares an issue of the branch; dispatch and the train use the same rule.
- If a branch changes the main plan of an issue it was dispatched for, a plan review starts, and its pass releases the chain.
- A package for #72 on `70-pkg-…` does not review the plan of its epic #70.
- The prompt and wait message of a plan review name the due plans with their path and require one pass per plan.
- When in doubt, dispatch chooses the code review: on an unreachable origin, in a remote session, with `--dry-run` and with non-UTF-8 git output.
- In the train, a branch that deletes an active plan no longer counts as "unreadable", and a renamed plan counts only once.

**Effect.** A changed plan no longer bypasses the plan review, and an unclear situation resolves in the safe direction. A branch that changes a main plan needs a `-plan` pass beforehand, and `start --phase review` becomes a plan review for it.

**Update.** No steps.

Details: #207 #204 #201

## v2.65.0 — Environment preflight before every test run · 2026-10-10

**Why.** In Kenni a broken worktree venv showed up three times in one day as red certify and operator tests; in v2.64 only the train had a `--preflight`.

**What changes.**
- `testing.local.json` knows `preflight` (argv without shell) and `preflight_timeout` (default 600 s).
- It runs once before the first test command, in the pre-push frame, on `run --certify` and on manual runs; a certificate hit does not need it.
- If it is red, no test runs, no stamp and no certificate is produced, and the run ends with exit 2.
- The train uses it as the default for `--preflight` with the same time limit; a hanging preflight is killed along with its process group, `--preflight ""` runs without.
- On push, the process gates run before the preflight.

**Effect.** A broken host shows up as an environment error instead of a red test and uses up no test runs.

**Update.** No steps.

Details: #209

## v2.64.0 — One test path: selection, lanes and certificates from data · 2026-10-10

**Why.** `testing.md` described four rules for test selection and lanes that every project had to build itself. Kenni built `lane.py`, pre-push and selectors on its own, and `certify` ran the full suite there for a one-file change.

**What changes.**
- `docs/process/testing.local.json` describes per stack the runner, test globs, map, `select`, `merge_suite`, lanes and `certificate_env`; if it is missing only gates run, if it is broken the push is refused.
- `test_select.py plan|run|check` is the single selection rule for hook, `certify` and manual runs; `check` reports stale pins and map targets.
- `lane.py` holds the lanes `scoped` and `full` jointly for all stacks of a push; if the lane stays busy, no test runs.
- Certificates `push` and `merge` apply to an unchanged tree; a merge push without a certificate runs `merge_suite`, otherwise `full` per stack.
- `pre_push.py` is the single sequence of every push; `PROCESS_SKIP=gates|tests` is the logged owner escape hatch, and `gates.local.json` knows `exec` and `paths`.
- The train gains `--preflight CMD` and writes the merge certificate after a green suite; `finish.py --tests CMD` with `merge_suite` does the same. **Contract change:** `--tests-passed` writes none.

**Effect.** A project supplies data instead of its own scripts, a one-file change selects only its tests, and a green merge suite is not run again in the push.

**Update.** For Kenni:
1. Write `testing.local.json` with the stacks, set `unmapped: "skip"` and `merge_suite` to the merge target; reduce `.githooks/pre-push` to `exec uv run scripts/process/pre_push.py "$@"`.
2. Replace `finish --tests-passed` with `finish --tests <merge_suite>`, otherwise the suite runs in the push.

**Changed sections.** `testing.md` ("One test path"), `train.md`, `failure-catalog.md`, BOOTSTRAP

Details: #206

## v2.63.0 — Plan review is detected, Codex block counts only from score 80 · 2026-10-10

**Why.** In Kenni (#2480, #2483) a plan was changed after its plan pass, the review session started without `--plan-review` and aborted with "no code". Also, a project rule prevented the plan pass as soon as Codex blocked, although the independent score was 75 and only a residual remained.

**What changes.**
- `dispatch.py start --phase review` starts a plan review itself when the branch changes only plans and bookkeeping and an own tier 2+ plan has no pass for its current text.
- The state the session reviews is authoritative; if git cannot answer the question, it stays a code review.
- `--plan-review` still forces the plan review and is needed when a plan already on main is changed on the branch (#204).
- A block from a second model family counts only from score 80, as with plan reviews (`verification-independence.md`).
- A `review.local.md` may tighten the round count, not the threshold.

**Effect.** A changed plan is reviewed as a plan instead of aborting as a code review, and a residual below the threshold no longer prevents the plan pass.

**Update.** For Kenni: adjust the own rule that tightens the score threshold.

Details: #203

## v2.62.1 — A valid round with the same number supersedes the old line · 2026-10-10

**Why.** `attest.py` counts round = 1 + blocking rounds, so the round after a pass keeps its number; v2.62.0 nevertheless required a higher one for the superseding full round. In Kenni #2396 an old malformed delta line therefore stayed in place and every push remained refused.

**What changes.** A full round supersedes the old line even with the same number, provided it is a pass and its head descends from the old one.

**Update.** No steps.

Details: #199

## v2.62.0 — Four gate gaps from Kenni operations closed · 2026-10-10

**Why.** The Kenni steward reported four gaps on v2.61: stuck branches after merging main (#2240, #2396), a branch with an active plan rejected by the train, a Spec Kit plan made stale by `attest --with`, and `finish.py --tests` with `shell=True`. The last one triggered the consumers' security scanners.

**What changes.**
- A superseded REVIEW line no longer blocks when a valid full round of the same work follows with a higher round and a descending head; it becomes a note.
- The train counts a branch's active plan as its work when the branch adds it or it carries an issue of the branch.
- A Spec Kit plan no longer goes stale through appended records (REFUTE, ROOT-CAUSE, REVIEW, dated DECISION), an answered `DECISION NEEDED` or archiving.
- `finish.py --tests` runs without a shell: leading assignments (`FOO=1 make test`) count as environment, and shell operators are rejected before the first step.

**Effect.** Branches no longer get stuck after the merge, the own attestation no longer invalidates a review, and the scanners no longer fire. Multiple test stages therefore belong in a make target or script.

**Update.**
1. `finish.py --tests` with multiple stages or shell operators: move them into a make target or script.
2. For Kenni: Kenni maintains the scanner for merge commits in its own `.githooks/pre-commit` itself; the template ships none.

Details: #199

## v2.61.0 — Tier is recomputed, changed values are searched · 2026-10-09

**Why.** In Kenni #2454 a tier 2 plan rewrote the redirect path on which the only SSRF guard depended, without the tier being recomputed; in #2456 plan and review saw only the package list for an image tag, not Makefile, tests and docs, and the train ran red. Also, `template_update.py --help` started a `copier update` in the current checkout, presumably the cause of Kenni #2463.

**What changes.**
- From tier 2 the plan names the touched boundary and its independent guard (`file:line`); if the changed code is the only enforcement, it is tier 3.
- `review-checklist.md`, `/plan` and the plan brief in `refute.md` ask this question; if the tier does not hold, the review stops and the work is re-tiered.
- `/plan` inventories changed versions, paths and constants like a rename and cites the search; the code review searches for the old value itself once more.
- `template_update.py` reads arguments with argparse: `--help` changes nothing, unknown arguments and a directory without `.copier-answers.yml` are rejected before copier runs.

**Effect.** A change to the only enforcement of a guard is reviewed as tier 3, a value that appears in several places is found before the train, and `--help` is harmless again.

**Update.** No steps.

Details: #197

## v2.60.0 — Mechanical tasks run on Haiku · 2026-10-09

**Why.** Since v2.58.0 `/plan` cuts tasks so that a small model can execute them without a decision of its own; the `mechanical` class nevertheless ran on Sonnet.

**What changes.** In `model-policy.json`, `classes.mechanical.execute` now points to `claude-haiku-5`; `[design]` tasks stay on Opus, review and refute still follow the tier.

**Effect.** `[mechanical]` tasks run on the smaller model with the update.

**Update.** To stay on Sonnet, set in `model-policy.local.json`: `{"classes": {"mechanical": {"execute": "claude-sonnet-5"}}}`.

## v2.59.1 — The train does not retest an already green tree · 2026-10-09

**Why.** In Kenni train 20261009-0935 the bisection saw main+#2445 green; after #2456 was dropped, the rebuild, i.e. the same tree, ran through the suite for another 25 min. A docs-only branch thus held the lane for almost two hours.

**What changes.** `judge` skips the suite for trees that were already green in the same train; the gates still run.

**Update.** No steps.

## v2.59.0 — The train retries a red run cheaply · 2026-10-09

**Why.** The train used to always rebuild a red combined tree and run the whole suite again, even for a deterministic red. In Kenni this cost a second 24-minute run before the drop on a 25-minute `test-merge`.

**What changes.**
- Red gates run once more on the same worktree, and on green the suite follows; the log states decision and reason.
- On a red suite, `--retry` runs the project command on the same worktree; without `--retry` it rebuilds as before.
- `--retry` repeats what failed and what did not run, so stages behind the first red one are not merged untested.
- If the first run left something git sees, it rebuilds; the suite's own output therefore belongs in the gitignore.

**Effect.** A deterministic red now costs only the retry run of the failures, and the flake protection remains.

**Update.** For Kenni:
1. Run the suite as `make -k test-merge` so every stage runs once.
2. Pass `--retry "make test-merge-retry"` via `TRAIN_ARGS` or the `train` target; each stage runs only its failed tests.

Details: #193

## v2.58.0 — A plan is independently reviewed before code is written · 2026-10-09

**Why.** Between plan and execute nobody read the plan independently; the first independent look came with the code review. In Kenni #2454 a tier 2 plan covered all eight ACs and still had two gaps that would only have surfaced after a full execute round.

**What changes.**
- `review-checklist.md` begins every section with "Plan decides:"; the plan decides there for the touched dimensions, and the code review checks the code against it.
- Tier 2: A fresh subagent reviews the plan with the plan brief in `refute.md`, and the planner attests with `attest.py --plan-review --commit`.
- Tier 3: A dedicated plan-review session with a second model family reviews the plan.
- `dispatch.py chain` queues execute only once every own tier 2+ plan carries a passing plan review for its current text.
- `/plan` cuts tasks as `[mechanical]` where possible (exact files, contract, test, command); what needs judgment becomes `[design]`.
- Checks that read `.process-work/` are gates rather than tests behind the tree stamp.

**Effect.** Gaps in the plan surface before the code, and more tasks run on the smallest model. Limit: `chain` acts only on local sessions; after a plan review on another host the steward queues execute itself.

**Update.** For Kenni: Running tier 2+ plans need a plan pass before execute; work whose execute is already running is not affected. The mechanical cell in Kenni's `model-policy.json` can point to a smaller model.

**Changed sections.** `/plan`, `/review`, `workflow.md` (Plan), DoR R3, `tower.md`, `refute.md`, Copilot prompts

Details: #192

## v2.57.1 — Shared files no longer hold up reviewed branches · 2026-10-08

**Why.** A candidate did not board the train if it shared a file with a branch already on board. In Kenni, a whole train run waited on three reviewed branches just because of a shared test, contract document or registry file.

**What changes.** Git merges the batch in boarding order and the full suite runs on the combined tree; only on a real conflict is the later candidate kicked off with `blocked` and rebases.

**Effect.** Branches that change different parts of the same file now ride together. Known limit: if B is removed as the culprit after colliding with C, C still misses the train; candidates that certainly collide still count toward `--min-candidates`.

**Update.** No steps.

## v2.57.0 — Train and sessions no longer wait for pre-pushes · 2026-10-08

**Why.** On 08.10., serial pre-pushes in Kenni held the `scoped` lane all morning. An execute start was rejected for hours, and only one train ran while five candidates with a passed review waited.

**What changes.**
- The train (`departure`) no longer waits for a busy `scoped` lane; it runs the suite with `nice` on `full`, alongside the short runs.
- A session start, including execute, is no longer rejected when the `full` or `scoped` lane is busy; only the session's test runs wait at the lane.
- The gates already run before `planned` in the plan prompt and in `/plan`; `chain` starts no execute while the plan worktree is red and names the reason.
- A session starts at the origin state: lagging worktrees are fast-forwarded, diverging ones rejected; a review rejects a worktree ahead of origin.
- After a red batch, the suite on bare main is skipped if the train already saw that tree green (`green-suites`), except before blaming a passenger.

**Effect.** The train runs alongside the pre-pushes, execute starts no longer wait, and plan errors surface before execute. In Kenni, the push failed thirty times per branch on a missing `design-contract:` line.

**Update.** No steps. For Kenni: remove the local steps in `run_issue.sh` (`gate_runner`, pulling up to origin); the train runs without `--force`.

Details: Kenni #2441, #2446

## v2.56.1 — Review bundle no longer breaks the issues gate · 2026-10-08

**Why.** The issues gate read every `.md` in `.process-work/reviews/` as a report, including the gitignored review bundle (`*.bundle.md`), and the push failed because it lacks the `review:` header. In Kenni this happened twice in one day.

**What changes.** Files ignored by git no longer count as reports, and `testing.md` describes what test selection and the lane script should look like.

**Update.** No steps. For Kenni: selection (`Makefile`) and `scripts/lane.py` remain Kenni's code, with test subpackages and one lane hold per push; record the hold time before and after in #184.

Details: #186, #184

## v2.56.0 — Debug method, brainstorming in rounds, verified review blocks · 2026-10-08

**Why.** An unbiased comparison with Matt Pocock's `skills` v1.3.1 and Claude Code's `code-review` plugin showed methods the process lacked. Only those were adopted; no new gates, no new artifacts.

**What changes.**
- Debugging follows a fixed order (`workflow.md`): red loop, reproduce, falsifiable hypotheses, regression test at the seam, commit naming the confirmed hypothesis.
- Brainstorm asks questions bundled in rounds, each with a recommendation; with Spec Kit, `/speckit-clarify` records the answers.
- A blocking finding names its failure scenario; a defect whose path does not run through the change is pre-existing and becomes an issue instead of a block.
- A fresh process scores every block (0/25/50/75/100); below 80 it becomes a residual finding, and anything linters, type checkers or tests catch never blocks.
- Each review lens reports in at most about 400 words, most severe first, and ends with "Merge danger".
- `review-checklist.md` gains "Silent failures", `testing.md` names tautological and internals-bound tests, and `THIRD-PARTY-NOTICES.md` lists the adopted sources.

**Effect.** Debug sessions and reviews follow a fixed method; a block is evidenced rather than assumed, and weak findings no longer hold up the merge.

**Update.** No steps. For Kenni: the review session has a fresh subagent score every block before attesting it (a cheap model suffices); Kenni's own refute panel can become narrower (steward brief, point 2).

## v2.55.0 — Review gate checks content instead of history · 2026-10-08

**Why.** The gate inferred from commit history whether a review still applies, and left reviewed work looking unreviewed after an integration; in Kenni, three works changing the registry sat on one branch. Also, a conflict resolution passed on its own side even when it discarded `main`'s change.

**What changes.**
- A file at the pushed tip counts as reviewed if its content matches git's merge of the integration branch and the reviewed heads; colliding paths never count as reviewed.
- A conflict-free rebase or merge of `main` keeps a review with a fork-point base valid (#158), and reviewed works that merge cleanly count as reviewed together.
- Stricter: every conflict resolution needs a new round, and a commit that resets a reviewed file to `main`'s state is unreviewed.
- Any git error means "stale" (fail closed); the weaker `--cc` fallback after a failed `merge-tree` is gone.
- `/review` now says: rebase or merge `main` before round 1; a later conflict-free integration keeps the review.

**Effect.** Only real conflicts now cost a new review round. A verdict takes a median of 0.05 s instead of 25 s, and about 400 lines of gate code plus 28 tests are gone.

**Update.** Requires git 2.38 or newer (`merge-tree --write-tree`). For Kenni: branches with a conflict resolution need a new round; a conflict-free rebase no longer does.

Details: [Plan](docs/analysis/2026-10-07-review-gate-teardown.md) #158, Kenni #2439

## v2.54.2 — Review gate without timeout on large history · 2026-10-08

**Why.** In Kenni, the review gate ran 936 s and was aborted by the gate runner after 600 s; the train stood for hours with four finished candidates.

**What changes.** The stale check asks git each fact only once per run, and an aborted gate names the running and the longest finished phase.

**Effect.** In Kenni, the run on a pushed range of 900 commits dropped from 172 s to 92 s, the stale check from 39 s to 7.5 s. A timeout now reads as a performance problem with a named phase instead of a verdict.

**Update.** No steps. For Kenni: drop the local patch from #2436 to `check_review.py` and `gate_runner.py` with the update (own gate-code changes would otherwise be a tier-3 migration).

Details: #182, Kenni #2436

## v2.54.1 — Commands and prompts state the inventory and REVIEW rule · 2026-10-07

**Why.** The rule "one owner per acceptance criterion" was only in the module docs and the review checklist, so review found violations a round later. The Copilot review prompt and `AGENTS.md` had the `REVIEW` line written by hand, without `base` and `head` from the bundle.

**What changes.** `/execute` and the Copilot execute prompt state the owner rule, and the Copilot review prompt and `AGENTS.md` write the `REVIEW` line with `attest.py`.

**Update.** No steps.

## v2.54.0 — Two fewer gates, one owner per acceptance criterion · 2026-10-07

**Why.** In Kenni, one month had 12 `GRADE` lines against 126 `REVIEW` lines, and what they were meant to measure is already read from the review records by `rounds` and `models`. The `ac-text-drift` gate compared a criterion's text in spec and inventory because both carried it.

**What changes.**
- The GRADE gate is removed along with `process_kpis.py convergence` and the rework count in `cost`; `workflow.md`, the tasks template and `speckit.md` no longer require `GRADE` lines.
- The `telemetry` module stays as a cockpit, old lines stay as history, and a manifest with `telemetry: true` stays valid.
- An acceptance criterion's text has one place: spec or issue until merge, the inventory afterwards; everywhere else only the ID appears.
- The delivering change writes the inventory entry from the final `AC-n` lines as the last step before the review bundle.
- `ac-text-drift` is removed; the review checks whether entry and spec match (new question in `review-checklist.md`).

**Effect.** Two fewer gates, and no text lives in two places that can drift apart.

**Update.** No steps. For Kenni: `test_process_kpis_process.py` and `test_human_digest_process.py` expect `check_telemetry.py` and the `convergence` output and must be adjusted; Kenni's own `ac-text-drift` script in `gates.local.json` is untouched.

## v2.53.0 — Leaner review gate: digest and anchor chain removed · 2026-10-07

**Why.** `diff=<sha256>` was `sha256(git diff base head)`, a function of the two SHAs already in the line, and required recomputation, an integrity ledger, a cache and a fetch stamp. The delta anchor chain at tier 3 also gave the gate more code than checking value.

**What changes.**
- The diff digest, integrity ledger and `PROCESS_REVIEW_INTEGRITY`/`--full` are removed; `attest.py` writes only `base` and `head` and checks the fork point.
- Delta bundles (`--since`) are a reading aid on every tier, and the verdict always binds the whole branch; `mode=delta` and the tier-3 anchor chain are removed.
- An empty delta is named as such, a `--since` pointing at no commit and an older delta bundle are refused.
- A standing block is read at the tip; a block entry that the range deletes no longer stands.
- Legacy data stays valid: lines with `diff=` and `mode=` are read and the fields ignored, and any line with `base`/`head` counts as a full round.

**Effect.** `check_review.py` shrinks from 3,080 to 2,683 lines; with bundle, `attest` and tests, about 1,450 lines are gone. With an empty delta, the reviewer no longer sees no code while still vouching for the branch.

**Update.**
1. A branch that is mid review rounds at update time needs a review from the fork point; merged lines stay valid.

Details: [Plan](docs/analysis/2026-10-07-review-gate-teardown.md)

## v2.52.0 — Less process mechanics: only real errors block · 2026-10-07

**Why.** Measured in Kenni, completed works with review fell from 70 (26.08.–08.09.) to 18 (23.09.–07.10.), and the share of blocking reviews rose from 5% to 33%. On 07.10. the process blocked itself at least six times, for instance when `attest` refused two `pass` entries because the line said `round=6` instead of `round=5` (Kenni #2396).

**What changes.**
- Template updates with release-identical gate code are no longer a tier-3 migration (own changes stay tier 3); `releases.md` recommends updating every two to four weeks.
- `attest.py` no longer refuses bookkeeping: a too-high `--round` and wrongly numbered `ROOT-CAUSE` lines are only hints, and `--with <report>` commits report and plan lines together with the REVIEW line.
- Only an error someone will hit may block; wording issues are `nit`, and minor or nit findings yield a `pass` with residual points.
- From the second block on the same element, the fix session decides between increment and rebuild; after the third, the owner decides once and for good.
- Answered or struck-through `DECISION NEEDED` lines no longer stop the train, and plan, review and brainstorm sessions also start with a busy `scoped` lane (#177).
- A push with only process records runs the process gates without a suite; the tower shows `balance` and reports `process-heavy` above 40% process share.

**Effect.** Fewer self-blocks from bookkeeping and wording, and a template update no longer costs tier-3 rounds (v2.51.1 needed three). Cross-model review at tier 3, refute before the first round and the train with the full suite remain.

**Update.** No steps. For Kenni: `review.local.md` §11 currently sends every round after the second to the owner and should instead adopt the single owner decision per cap.

Details: #177, Kenni #2396, #2397, #2416

## v2.51.1 — Strict override guard and worktree fixes · 2026-10-07

**Why.** The guard against `model:`/`effort:` overrides in phase files had to read frontmatter the way Claude Code itself does (#173/#174), and several bugs appeared in Kenni in worktrees, with `say`, in slot counting and with spec plans.

**What changes.** `dispatch` reads phase frontmatter strictly without PyYAML and refuses ambiguous overrides; fixes for worktrees, `say`, slot counting and spec plans come with it.

**Update.** No steps. For Kenni: drop the local deviation from #2393 with the update.

Details: #170, #173, #174, #175, Kenni #2399, #2405, #2411, #2412, #2414

## v2.51.0 — Effort per policy cell, tier-3 review on Opus xhigh · 2026-10-05

**Why.** A cell in `model-policy.json` was just a model name, with no effort and no start command of its own. Also, in Kenni a `model:` override in a command file's frontmatter silently put plans on another model for weeks (#2317, #2299).

**What changes.**
- A cell in `model-policy.json` is a model name or `{"model": …, "effort": …, "command": …}`; `model-policy.local.json` replaces it entirely.
- Effort levels are `minimal`, `low`, `medium`, `high`, `xhigh`, `max`.
- The start command knows `{effort}` and can be set per cell (cell > `phases.<phase>.command` > `command`), for example to run only the tier-3 review on Codex.
- The tier-3 review runs on `{"model": "claude-opus-5", "effort": "xhigh"}` instead of `claude-fable-5-1`, so the attestation is `single-family`.
- `dispatch start` refuses if the command file sets `model:` or `effort:` in its frontmatter (`inherit` excepted); a template test keeps all files free of them.
- Workers get `PROCESS_EFFORT`, reports show the effort, and with `transcripts` in the policy the tower reports model drift.

**Effect.** Model, effort and start command are selectable per task class, tier or phase, a silent model override is no longer possible, and model drift becomes visible.

**Update.**
1. Projects with their own `command` in the local policy add `--effort={effort}` or set the tier-3 review cell locally; otherwise `dispatch start` refuses.
2. Clean up command files that set `model:` or `effort:` in the frontmatter.

Details: Kenni #2317, #2299, #2244, #2247

## v2.50.1 — Safe template source, spec tidy without data loss · 2026-10-05

**Why.** `template_update` passed an unchecked source on to Copier (executable with `GIT_ALLOW_PROTOCOL=ext`), and the spec tidy could delete spec folders that code still references (Kenni #2382). The process's rejections also did not say what to do.

**What changes.** `template_update` checks the source against the allowlist, the spec tidy no longer deletes spec folders that are still referenced, and rejections name the way out.

**Update.** No steps.

Details: #166, #167, #168, #169, Kenni #2382

## v2.50.0 — Gate checks the base of a full review round · 2026-10-05

**Why.** Since v2.49.1, `attest.py` and the bundle write a full round only against the fork point, but the gate did not check the base of existing entries (#160). It also checked the template in the working tree instead of the committed state (#161).

**What changes.**
- A `mode=full` REVIEW entry counts only if its base is the fork point of head and integration branch; a wrong entry is a malformed line.
- A locally fast-forwarded or forged `main`/`master` does not bypass the check; without an integration ref there is a single message (hard on the integration push).
- The gate always checks the template at the committed state; `template_verify --ack` works on the working tree, and an ack counts only after it is committed.
- On macOS, git commands of the template check name the shared bare clone via `--git-dir`, so `safe.bareRepository=explicit` no longer blocks them.
- The bundle gives an advisory warning "transition table missing": a plan uses state vocabulary without a `## Transitions` section; add own words via `transitions-vocabulary: …` in `review.local.md`.
- A second hint, "regression pin missing", appears when a delta bundle changes code but no test file.

**Effect.** A forged base no longer counts as a full round; against Kenni's journal (1079 entries), no new hard error arises on main. The effect of the two hints is not yet measured.

**Update.** No steps. Merged legacy entries are not checked; entries outside the pushed range are named in a single summary note.

Details: #160, #161, #163

## v2.49.1 — One merge base or none, template source hardened · 2026-10-05

**Why.** With several merge bases, one was silently chosen (Kenni #2381), and a template source like `--upload-pack=…` reached a git call. Kenni had made local fixes for this in #2352, which are now ported to the current code.

**What changes.** No merge base or several merge bases is now an error, and the template check rejects invalid paths and disallowed sources.

**Update.** No steps. For Kenni: replace the local delta from #2352 with the update (#2383).

Details: #160, #161, Kenni #2352, #2381, #2383

## v2.49.0 — Waiting without polling, tidying reports, model per class · 2026-10-05

**Why.** Kenni holds 58 MB in 983 report files under `.process-work/reviews/`, which the gate reads on every run. `/steward` waited for new reports through a harness-owned monitor, and mechanical subtasks could not be put on a cheaper model selectively (#157).

**What changes.**
- `tower.py --wait` blocks without model turns until a report with one of the `--states` arrives and prints it as JSON; `/steward` uses it.
- `--json --section NAME` prints only the named parts of the situation picture.
- `tidy.py` removes only reports of completed work (last verdict `pass`) that are older than `--days`, not the newest, and not named by any plan or journal.
- `tidy.py` deletes only via `git rm` reports that are tracked and identical to HEAD; without `--apply` it only lists them with sizes.
- After its ID, a task carries a class token (`[mechanical]`, `[design]`, or your own from `classes`) that applies before tier and phase; `dispatch.py policy --class C` names the model.
- Every subagent call names its model, the harness default is not a choice (`tower.md`); review and refute still follow the tier.

**Effect.** Waiting costs no model turns, report folders do not grow without bound, and mechanical subtasks run on the cheaper model. The effect of classes is not yet measurable per class; the per-issue token sum from v2.48 shows only the overall effect.

**Update.** No steps.

Details: #157

## v2.48.0 — Tier-3 follow-up rounds as delta, usage visible · 2026-10-05

**Why.** A tier-3 package downstream needed 5 rounds with 3 review lenses each on full bundles of 10,400–13,100 lines, because tier 3 had no delta (#155). The template check also cloned anew on every run (Kenni #2375).

**What changes.**
- A tier-3 follow-up round may use a delta bundle if it builds on a full round for exactly this state or a gapless delta chain; otherwise it never counts as a pass.
- A full bundle is enforced if the delta changes gate code, contract paths, decisions or the tier, or touches a file the anchor report does not name.
- A review lens reruns in the follow-up round only if it has open findings or names a touched file.
- `/execute` also checks host capabilities, credentials and integration fixtures named in the plan before the push; whatever cannot be checked is `DECISION NEEDED`.
- Every report carries a model; `/finish` names the issue's output tokens (policy key `transcripts`) and writes the `done` report itself, and `process_kpis.py cost --issue N` shows them too.
- The template check uses one filtered clone per process instead of two `ls-remote` calls plus a full clone; offline it still fails hard.

**Effect.** Tier-3 follow-up rounds review the fix instead of over 10,000 lines, per-issue usage is visible, and the template check clones less often. The effect is not yet measured; compare via `process_kpis.py rounds` and the new token numbers on the next tier-3 work.

**Update.** No steps.

Details: #155, Kenni #2375

## v2.47.0 — Fewer review rounds: failure catalog and upfront questions · 2026-10-05

**Why.** Kenni had 386 review entries in three weeks, 38% of them blocks, and tier-3 features needed 3–7 rounds. A second project had 10 blockers: 6 from the first draft, 2 introduced by a fix and 2 found late.

**What changes.**
- `docs/process/failure-catalog.md` is the single place for failure classes: the six previous ones from `refute.md` plus eleven new ones, each with input shape, test and helper.
- The design template's threat question applies at tier 3 and at high-risk tier 2 (gate code, data loss, authorization, migration, concurrency).
- New is the "Transitions" section for state machines, with tests per row class and negative tests (`/execute`); when a fact's computation changes, `/plan` inventories every reader.
- Round 1 names all blockers; a follow-up round checks the fix, open findings and the fixed failure class everywhere, and requires a full bundle if contract or risk scope changes.
- At tier 2, the review answers the refuter's questions itself, with a separate refute run only for data loss or concurrency; from tier 3 and for gate code it remains.
- `process_kpis.py rounds` shows tier, rounds and blockers by origin per work; FINDING lines have the optional field `origin=draft|fix|late`.

**Effect.** Failure classes are asked about in the plan instead of found in the third round, and tier 2 saves its own refute run. The effect is not yet measured; compare via `rounds` on the next comparable deliveries.

**Update.** No steps.

## v2.46.0 — Session context limited to current work · 2026-10-05

**Why.** At startup `process_context.py` read in all plans and specs, including unrelated ones; in the reference project (43 active plans, 91 spec folders) that was most of the context, and the same applied to `rehydrate.py` after compaction.

**What changes.**
- `process_context.py` shows only the current work in full (via `--issue N`, branch name or issue in the branch) and all other plans and specs as an index; without a match it shows only the index with a hint to `--issue N`.
- `--all` gives the previous output; `--cost` still measures everything and separates `mandatory` from `available`.
- After compaction `rehydrate.py` likewise shows only the current work in full, with the rest as at most 10 index lines.
- `publish_and_prune --stage` refuses forms like `GH-12` instead of guessing the issue.
- `tools/release.py` runs the full suite in parallel when pytest-xdist is installed (measured 465 s); otherwise it runs serially.
- doc-drift no longer reports a reference to a missing optional `*.local.*` file as drift.

**Effect.** In the reference project `process_context` drops from 428,644 to about 19,000 characters (−96 %) and `rehydrate` from 84,359 to 6,973 (−92 %). Nothing is silently dropped; the rest stays in the index.

**Update.** No steps.

Details: #140

## v2.45.0 — Tag and release only after green CI, fewer duplicate checks · 2026-10-03

**Why.** Tag and release ran without any suite and could bypass CI. The process also checked some things twice: Linux ran as `portable-smoke` next to the `test` job, and `fix-streak` was recomputed on every gate run.

**What changes.**
- `portable-smoke` now runs only on macOS and Windows; the `test` job covers Linux.
- Before tag and release, `tools/ci_evidence.py` requires a successful `push` run of `ci.yml` on `main` for exactly the target commit.
- `release-tag.yml` (also on `replace`) and `release-publish.yml` check this and now run only from `main`.
- A non-hexadecimal `sha` aborts instead of silently tagging HEAD.
- `fix-streak` is no longer a gate; the review bundle carries the hint once per round as a "Fix streak" section, and rules 4 and 6 remain.
- `tools/release.py` keeps its local run, `--no-suite` stays opt-in, and the remote steps name waiting for CI on `main`.

**Effect.** Tag and release can no longer bypass CI. Dropping the Linux smoke saves about 16 s of runner time plus setup per CI run; only the `::error::` annotation for Linux failures is lost.

**Update.**
1. If `portable-smoke (ubuntu-latest)` is a required check, remove it from branch protection.

## v2.44.1 — One owner for task sizing and `[P]` · 2026-10-03

**Why.** The docs contradicted each other: `/execute`, `workflow.md`, the tasks template and the Speckit module docs required "one atomic commit per task", while `/plan` and `commits.md` allowed two commits.

**What changes.** Everywhere the rule is now: a task is done when its behavior is green (one or two commits), and `/plan` is the sole owner of `[P]`.

**Effect.** The commit contradiction and the scattered `[P]` rules are gone; there is no new gate and no new phase.

**Update.** No steps.

## v2.44.0 — Avoid errors earlier, without new mandatory steps · 2026-10-03

**Why.** Existing process steps contradicted each other: `/execute` forbade what "Check existing code first" required, the tasks template conflicted with `/plan`, `testing.md` contradicted itself, and the Speckit docs conflicted with a gate that hard-failed on any companion file.

**What changes.**
- Spec Kit has one task per behavior (test, red, implementation, green); template, gate message, docs and constitution say the same.
- Existing plans with separate test and implementation tasks still pass the gate, and a story without a test reference still fails.
- The inventory for rename, remove and move belongs in the plan's tasks; `/execute` only compares the diff against the plan before the push.
- Before creating or changing a rule, parser or helper, `/execute` reads the existing owner with its callers and tests.
- The clarification gate blocks only on open markers in `plan.md` and `tasks.md` and on read errors; markers in companion files such as `research.md` are only hints with file and line.
- E2E by risk instead of count: "One per feature — floor AND ceiling" is removed, and changed critical contracts need a matching proof.

**Effect.** Errors surface in the plan instead of shortly before the push, and companion files no longer block; no mandatory sections, gates or review rounds are added. The savings are expected, not measured.

**Update.** No steps.

## v2.43.2 — Safe automatic template check, verified cleanup · 2026-10-02

**Why.** During automatic provenance rendering, Jinja extensions marked as trusted locally could run before review, and worktree cleanup could remove ignored work created only after the first approval.

**What changes.** Automatic rendering skips tasks and runs without trust, and before a worktree is removed the keep policy is re-checked with fresh records.

**Effect.** Locally trusted extensions no longer run before review, and ignored work created later is preserved. External writes during the check and the git deletion remain non-atomic.

**Update.** No steps.

## v2.43.1 — Docs on verified template updates refreshed · 2026-10-02

**Why.** Overviews and review hints no longer matched the current template.

**What changes.** The English and German overviews (including the German PDF) and the review and tier hints now describe owner confirmation, update provenance, review of the project delta and enforcement migrations.

**Effect.** Docs only, no change to runtime behavior.

**Update.** No steps.

## v2.43.0 — Verified template updates, faster CI · 2026-10-02

**Why.** A template update would otherwise have had to go through review again, including approved template files, although only the project delta is new. CI tests also took 322 seconds.

**What changes.**
- Both pinned template releases are re-rendered against the trusted source and compared with the project files; lost local customizations remain project delta.
- A pure, owner-confirmed template update passes without re-reviewing the template files.
- The project delta needs a fresh, digest-bound Tier 2 review; gate scripts, helpers and configuration remain Tier 3.
- Own and local files, hooks, Makefiles and changed or deleted tests stay in the project review; forged provenance grants no exception.
- CI tests run with two workers, grouped by test file.
- Audit leftovers: `prime` reads inbox content in all three harness adapters, the language checks cover every module, and the gate workflow names its required check.

**Effect.** The review effort of an update is limited to the project delta; CI time drops from a measured 322 to 183 seconds.

**Update.**
1. Enter baseline and target as release tags or full git SHAs; unpinned values are refused.
2. Follow the update order from `docs/process/releases.md` and attach the computed delta and behavior notes.
3. Commit the owner confirmation.

## v2.42.0 — Downstream fixes in the integration path, worker channels · 2026-10-02

**Why.** After earlier releases, residual defects remained in integration and review in the reference project (#142). On Windows, the output encoding of gate subprocesses could also differ from the runner's.

**What changes.**
- Integration and review are hardened: integration ranges fail closed, review coverage is pooled, and non-fast-forward pushes are protected.
- New: an owner-approved transition from brainstorm to plan, diagnosis of conflicting or dead workers, and additive project-local tower findings.
- `finish` works safely across worktrees and archive batches, and the model policy determines phase selection.
- The train's push timeout is configurable (default 30 minutes), so long pre-push gates are possible (#83).
- Worker channel events and the steward restart feedback are documented (#139).
- Gate subprocesses emit UTF-8.

**Effect.** Integration aborts on an unreadable state instead of guessing, and long gates no longer fail on the push timeout.

**Update.**
1. Update bundle producer, attestation writer and review gate together; new delta attestations carry `mode=delta`, existing full-review records stay valid.
2. Fetch the remote default branch before a protected push; non-fast-forward integration pushes need a named owner exception.

Details: #142, #83, #139

## v2.41.0 — Merged worktrees are removed, never work · 2026-10-01

**Why.** In the reference project, 111 dispatch worktrees stayed behind after merge, each with its own venv and `node_modules`, about 57 GB in total. The disk filled up and all sessions stalled.

**What changes.**
- The train removes the worktrees of branches it merged after a successful push and names every worktree it keeps, with the reason.
- `tidy.py` lists merged worktrees with their size, and `tidy.py --apply` removes them.
- A worktree is kept if it might carry work, for example through uncommitted, untracked or non-regenerable ignored files, or a running session.
- `dispatch.py start` refuses at 90 % disk usage and names the cleanup command (`PROCESS_DISK_LIMIT_PCT`).

**Effect.** Leftovers no longer fill the disk, and no unsaved work is lost.

**Update.** No steps.

Details: #136

## v2.40.1 — Hints name the project's hook installer · 2026-10-01

**Why.** The reference project manages its hooks in `.githooks/` without the git-hooks module, yet the hook doctor and docs sent it to `scripts/process/install_hooks.py`; `tower.md` also still advised putting `model-policy.json` in `.process-owned`, which has been obsolete since v2.39.0.

**What changes.** The repair hint names the project's own installer (`scripts/install_hooks.sh`, a `make hooks` target, otherwise `git config core.hooksPath .githooks`), and `tower.md` points to `model-policy.local.json`.

**Update.** No steps.

Details: #134

## v2.40.0 — Last project deviations reviewed and adopted into the template · 2026-10-01

**Why.** After porting to v2.39.0 the reference project had no owned files left, but four non-owned files still carried local changes that a future update would have overwritten.

**What changes.**
- doc-drift now checks the path in `` `path/file.py::symbol` `` pointers, so stale pointers show up.
- The owner digest lists every `<gate>-waived:` line, including the waiver of a project-own gate (`gates.local.json`).
- `check_architecture` and `check_issues` declare PyYAML (PEP 723).
- The reference project's `doc-drift-base` marker was not adopted because it is unused there and was already removed once in review as a bypass.

**Effect.** The reference project no longer has to carry local changes to these files. Both scripts also run standalone without PyYAML installed.

**Update.** No steps. If you have symbol pointers in checked documents, you may find dead ones after the update.

## v2.39.0 — Local extension points and a guard before main · 2026-09-30

**Why.** In the reference project 14 files sat in `.process-owned`, each one a manual port on every release. An inventory sorted every deviation.

**What changes.**
- `docs/process/gates.local.json` holds own gates (`{name: {module, command}}`); a module gate may be replaced by one of the same name, a core gate may not.
- `docs/process/model-policy.local.json` is layered over `model-policy.json` mapping by mapping.
- `docs/process/review.local.md` carries own review dimensions that only sharpen the review, never weaken it.
- A push to `main` needs the route of the train or `finish.py` (`PROCESS_MERGE_ROUTE`) or a named, logged owner exception.
- A `block` in the pushed range holds up the merge push until a later `pass` for the same work exists (standing block).
- `attest.py --archive` moves the own plan to the archive together with the `pass`, and `--commit` turns that into a commit of only those paths.

**Effect.** The template adopts the upstream candidates and offers three local files for the rest; afterwards `.process-owned` can be empty. A push to `main` now only works via a named route.

**Update.** No steps.

## v2.38.0 — Earlier rebuild question, measured evidence, release as a script · 2026-09-30

**Why.** A retrospective in the reference project showed: a guard needed four review rounds although all findings from round 2 on shared one cause. Red evidence and ROOT-CAUSE lines were written by hand, with errors, and the release consisted of a dozen manual steps.

**What changes.**
- The fix-streak check flags the second `fix` commit on the same file and requires a DECISION "increment or rebuild" before the next patch.
- After the findings, the refuter writes a PATTERN line with the common cause and the one owner that closes all findings, or "no common cause".
- `red_evidence.py` runs a pytest selection against the old state and the working tree; only a test that failed in the run counts as "red before".
- `red_evidence.py` writes the journal block and, with `--cause`, the ROOT-CAUSE line, and refuses if no test was red before or anything is red afterwards.
- `tools/release.py` does the local part of a template release in one run; `--check` reports every place not on the version.
- Known, not implemented: the REFUTE line is not yet generated from the refute report (#124).

**Effect.** The rebuild question comes after the second hit instead of the fourth, evidence is measured instead of typed, and a release is one script call.

**Update.** No steps.

Details: #124

## v2.37.0 — Path names read with `-z`, "unreadable" is not "empty" · 2026-09-29

**Why.** Without `-z`, git quotes names containing umlauts, newlines or tabs, and the quoted name matches no file. In the reference project the train read an archived Tier 2 plan this way as Tier 0, and the branch entered without review.

**What changes.**
- All process tools (train, tower, review bundle, `dispatch`, `template_update` and others) read path names with `-z`.
- `template_update` now sets own files and searches conflict markers name-safely; before, an update overwrote own files with an umlaut in the name.
- If git cannot deliver a list, it no longer counts as empty.
- The review gate then counts every active plan, `finish` blocks, and the train does not let the branch enter.
- tower reports a branch with an unreadable file list as `paths-unknown`, and `dispatch` then answers "cannot say".
- Known, not fixed: some places still read a git error as "no plans" or size 0, but none decides a merge.

**Effect.** No branch enters without review because a plan under a special-character name was unreadable. An update no longer overwrites own files with an umlaut in the name.

**Update.** No steps.

## v2.36.0 — Workers ask the steward, tower sees unanswered questions · 2026-09-29

**Why.** In the reference project a worker's question to the owner sat unanswered in chat for six hours. Also, git quotes plan names with umlauts, so `finish` reported a Tier 2 plan as done without review and the review gate let the merge push of a Tier 3 plan through without evidence.

**What changes.**
- The steward is the decision partner; the worker asks the owner only about product principles or destructive steps.
- A question goes into the plan as `DECISION NEEDED` with `blocked`, never into chat; the policy names the live channel (`decision_channel`).
- Before `pushed`, `/execute` has four new duties, including a `ROOT-CAUSE` line checked with `attest.py --dry-run` after a blocked round.
- tower reports a live worker that has printed nothing for 30 minutes as `waiting-for-input` (question routed) or `question-unrouted`.
- tower reads paths NUL-separated and prints names that are not UTF-8 masked.
- Known, not fixed: other tools still read paths without `-z` (follow-up in v2.37.0), and a worker on another host shows no screen here.

**Effect.** Questions land where someone reads them, and tower shows an unanswered one immediately. Plans with umlauts in the name no longer bypass review.

**Update.** No steps.

## v2.35.0 — The train knows the issue of a package branch · 2026-09-29

**Why.** A branch named after a larger issue (`<epic>-<package>-…`) but reviewed under its package's issue never entered the train, because its name carries only the epic's number.

**What changes.**
- One place answers "which issue does the branch belong to", and the train asks it on entry, for the branch's plans and for the merge's `Closes #N`.
- An issue reported in the worker report itself does not count.
- After the merge, the train removes the entries and dead records of the branch's issues; a reused branch name inherits no old issues.
- Code that reads the issue map and records creates no directory, queries no worker and skips broken entries.
- Known, not fixed: a branch merged outside the train keeps its entries until its issue is reassigned.
- Known, not fixed: a second, still running attempt on another branch loses its assignment once the issue is merged.

**Effect.** Package branches enter the train and their merge closes the right issue; before, such a branch entered but closed nothing.

**Update.** No steps.

## v2.34.0 — One refuter from Tier 2: owner check first, then edge cases · 2026-09-28

**Why.** Refute was mandatory only for gate code but has proven itself beyond that: in the stale check every round found real errors, about half of them from the previous fix round. The costliest blockers in the reference project came from a second owner of a rule.

**What changes.**
- Refute is graded by tier: Tier 0 none, Tier 1 optional, Tier 2 one run before the first review round (fix round: regression tests), Tier 3 and gate code again after every fix round.
- The refuter checks in fixed order: owner check, error read as success, edge cases and a sample of the evidence; pre-existing findings become issues.
- A second owner blocks on every tier unless a `DECISION` in the plan gives the reason.
- The review bundle warns when a plan at Tier 2 or higher carries no REFUTE line of its own.
- Only one owner now reads a plan's tier and waiver, the same for bundle and gate.

**Effect.** Errors surface before rather than in the fix round, and duplicate owners are looked for first; the price is one extra refute run at Tier 2. Known, not fixed: the delta refusal still counts design documents and plans with a review waiver, and `dispatch` still reads the tier with its own logic.

**Update.** No steps.

## v2.33.1 — Discard detection in the stale check, also within other reviews' range · 2026-09-27

**Why.** A review in the reference project showed that another review's `base..head` range excused more than the content this review had seen, so a merge there could discard reviewed code unnoticed.

**What changes.** The stale check again tests merges within another review's range for discards; if base or head is missing, everything since the branch point counts.

**Effect.** Discarded reviewed code is caught even within another review's range; five edge cases remain open and are documented.

**Update.** No steps.

## v2.33.0 — Evidence, train verdict and dispatch hardened · 2026-09-27

**Why.** Five process gaps came from reference-project findings: evidence lines were read inconsistently, the train's suite verdict and stale check had gaps, a train merge did not close out the work, and `dispatch` was weakly guarded.

**What changes.**
- One place defines where REVIEW, ROOT-CAUSE and REFUTE lines live; examples, comments and placeholders do not count.
- A red make call stays red, and "not present" applies only to the suite's own file or target.
- If the suite is missing only in the combined tree, that is blamed on the passenger who removed it.
- A train merge archives its own finished plans and closes this repository's issues via `Closes #N`; `plan-stays-active:` keeps a plan open.
- In the stale check, code counts as reviewed if another code review saw it within its `base..head` range; plan reviews cover no code.
- `dispatch`: `say` checks delivery, `chain` advances phases from reports, the queue is locked and deduplicated, and workers run under `nice` (`worker_nice`).

**Effect.** attest, bundle and gate evaluate evidence consistently, and a train merge leaves no finished plans or open issues behind. Every finding is backed by a test that fails against the previous version, or documented as a known limit.

**Update.** No steps.

## v2.32.5 — Stale check judges by a pinned table · 2026-09-26

**Why.** After the third patch to the stale check, trains were rejected daily in the reference project; the check now gathers facts from git and judges by a pinned table.

**What changes.** For clean merges, the stale check counts only what goes beyond git's own merge, and stays fail-closed on missing data or hidden changes.

**Effect.** Clean merges no longer reject the train, and malicious resolutions and discarded reviews do not slip through.

**Update.** No steps.

## v2.32.4 — REFUTE line as evidence, more precise suite detection · 2026-09-25

**Why.** A review of the refute port in the reference project blocked, and a fresh agent then found three majors with about 165 scenarios.

**What changes.** A REFUTE line needs `round=<n>:`, content and its plan's work id, and the train's "suite not present" detection is narrower.

**Effect.** Only genuine REFUTE evidence counts, and a stacked plan's line covers no other plan.

**Update.** No steps.

## v2.32.3 — The train takes only branches reviewed at their head · 2026-09-25

**Why.** A branch a train had already merged showed up as ready to board the next train after new commits, because the old `done` report and the old REVIEW pass still applied.

**What changes.** A branch boards the train only if its REVIEW pass covers the branch head and no unreviewed code follows it.

**Effect.** New commits after a train merge do not reach the next train without a new review.

**Update.** No steps.

## v2.32.2 — Refute of the residual-finding fixes from v2.31.6/7 · 2026-09-25

**Why.** A fresh agent tested the fixes from v2.31.6/7 with 27 scenarios; 8 failed.

**What changes.** The train's stale check and suite detection are corrected for renames, clean merges, missing prerequisites and further make variants.

**Effect.** False alarms on clean merges disappear, and the train report stays complete.

**Update.** No steps.

## v2.32.1 — The REFUTE warning withstands its own refute · 2026-09-25

**Why.** The rule from v2.32.0 was applied to its own implementation right away: a fresh agent found three majors and three minors in the REFUTE warning.

**What changes.** The REFUTE warning now also detects files moved away, more gate paths (incl. `Makefile`, `.github/workflows/`) and non-ASCII names, and ignores example lines.

**Effect.** The warning can be bypassed neither by renames nor by example lines.

**Update.** No steps.

## v2.32.0 — Refute before the first review for gate code · 2026-09-25

**Why.** Gate changes needed four or more review rounds in the reference project; a refute pass found more in two runs than three review rounds before.

**What changes.**
- If a diff changes `scripts/process/`, `.githooks/` or the gate configuration, a fresh agent attacks it before the review sees it.
- `docs/process/refute.md` (new) describes timing, role, a copyable brief and how to handle findings.
- The result is recorded as a line `REFUTE work=<id> round=<r>: …` in the plan.
- The review bundle warns on gate code without a REFUTE line, but does not block.
- `review.md` and `verification-independence.md` point to the new rule.

**Effect.** Gate code is attacked before review; every finding becomes a regression test or a DECISION. For now the warning is only a hint.

**Update.** No steps.

## v2.31.7 — "Suite not present" under `make train` too · 2026-09-25

**Why.** v2.31.6 detected "suite not present" only under `make:`; under `make train` the suite's make reports as `make[1]:`, and the case would have been red again.

**What changes.** The make level directly below the train's now counts; deeper levels stay red.

**Update.** No steps.

## v2.31.6 — Four residual findings in the train, tidy and the stale check · 2026-09-25

**Why.** The review of v2.31.5 left four residual findings open.

**What changes.** The train detects "suite not present" more narrowly and retries flakes after a drop, `tidy` survives unreadable files, and the stale check detects discarded conflict resolutions.

**Effect.** A failing test no longer looks like a missing suite, and a discarded review does not slip through.

**Update.** No steps.

## v2.31.5 — `stale_review` checks the rule instead of the symptom · 2026-09-25

**Why.** Round 3 of the review in the reference project showed: after `commit --amend` or a rebase, the reviewed state is no longer in the history, and the check let that through.

**What changes.** The stale check verifies the rule instead of the symptom: a reviewed state outside the history is invalid, everything unreviewed counts, and git errors lead to rejection.

**Effect.** A merged-in side branch, an amend next to the reviewed state and a merge with `-s ours` are now caught. The findings of an independent refute agent are in place as regression tests.

**Update.** No steps.

## v2.31.4 — Journal lines from two branches merge without conflict · 2026-09-25

**Why.** In the reference project, two reviewed branches blocked each other in the train over REVIEW lines appended to the same daily file.

**What changes.** `.process-work/journal/.gitattributes` sets `*.md merge=union`, so the merge keeps both lines; a project's own root `.gitattributes` is untouched.

**Update.** No steps.

## v2.31.3 — One reviewer set across all review rounds · 2026-09-25

**Why.** A new reviewer in a later round found old findings, and each of them became its own round.

**What changes.** `review.md` requires a fixed reviewer set per piece of work and lets follow-up rounds check only the fix and its surroundings; older findings become their own issues.

**Update.** No steps.

## v2.31.2 — Conflict resolutions in merge commits count as unreviewed · 2026-09-25

**Why.** Round 2 of the review in the reference project: the fix from v2.31.0 (`--no-merges`) missed a conflict hunk resolved by hand in a merge commit after the review.

**What changes.** The stale check reads merges via their combined diff (`--cc`): a conflict resolution counts as the work's code, a clean merge does not.

**Update.** No steps.

## v2.31.1 — Round counter counts rounds instead of block lines · 2026-09-25

**Why.** The first review of the round counter showed: several reviewer lenses of one round were counted multiple times.

**What changes.** `attest` counts unique blocked rounds instead of block lines, and `--exception` writes the `REVIEW-EXCEPTION` line even when no rule applies.

**Effect.** Several lenses of one round no longer count as several rounds, and exceptions always remain countable.

**Update.** No steps.

## v2.31.0 — Train distinguishes flake, missing suite and foreign passengers · 2026-09-25

**Why.** Findings from the reference project (trains 31 and 34): a bisection over a flake blames an uninvolved party, a passenger bringing a new make target turned the tree red, and the merge push rejected every train with several passengers.

**What changes.**
- If the combined tree is red, it runs a second time; if it is then green, the train reports FLAKY and merges.
- If the suite is missing on a tree, that tree is not comparable instead of red: main does not count as red, no prefix is blamed.
- Every red verdict logs the system load, and a rejected push says whether origin or the local pre-push hook rejected it.
- The review gate counts only non-merge commits descending from the reviewed state as "code after the review".
- `tidy` lists spec directories the pruner would reject, with the missing part as an owner decision; `--apply` no longer hands them over.

**Effect.** A flake no longer blocks the train, fellow passengers no longer cause rejection, and `tidy --apply` hands over nothing the pruner rejects.

**Update.** No steps.

## v2.30.0 — Fewer review rounds: count, cause first, then fix · 2026-09-24

**Why.** The analysis in the reference project showed that work with three or more rounds rose from 11 % to 23 %, mainly through fixes that created the next blocker themselves and an inflated round counter. Work of 3,000–5,500 lines added to this.

**What changes.**
- `attest` counts the round itself (1 plus recorded blocks) and rejects a deviating claim; plan reviews count separately (`--plan-review`).
- Before every round after a block, `attest` requires one line `ROOT-CAUSE work=<id> round=<r>: …` per block in the journal or plan.
- `--exception` lifts both rules and writes a countable `REVIEW-EXCEPTION` line.
- The review bundle warns from 30 files or 1,500 lines (`PROCESS_REVIEW_MAX_FILES`/`_LINES`).
- Per `review.md`, a fresh session takes over the fix when the same spot blocks twice.

**Effect.** A fix round starts only with a documented cause, the counter shows real rounds, and oversized work stands out early.

**Update.** No steps.

## v2.29.0 — Only a branch's own work releases it · 2026-09-24

**Why.** In the reference project, a template-update branch boarded the train while its own review was still running, because it only archived other people's long-approved plans.

**What changes.**
- In the train, an archived plan releases a branch only if it is the branch's own.
- A branch that changes `scripts/process/` or `.githooks/` boards, regardless of tier, only with a REVIEW pass for its own work.
- The review bundle marks invalid evidence as VOID: identical before/after pairs, identical images and known empty states under `docs/process/void-evidence/`.
- `model-policy.json` knows `env` globally and per phase (e.g. `CLAUDE_CODE_SUBAGENT_MODEL`), valid only for worker sessions.
- The tmux runner no longer removes policy variables together with the steward's `CLAUDE_CODE_*` variables.
- `tower.md` names the attest commit on the work branch as the way to deliver a verdict from the cloud.

**Effect.** Tidying up other people's plans no longer releases a branch, empty evidence does not count, and policy variables reach the workers.

**Update.** No steps.

## v2.28.2 — The merge suite is each stack's full suite · 2026-09-24

**Why.** In the reference project, the train ran only the backend suite; a CSS change broke a frontend pin, and nothing before the merge ran it.

**What changes.** `--suite` is now the full suite of every stack (`train.md`, `testing.md`), and `train.py run` without `--suite` warns on stderr that only the process gates run.

**Update.** No steps.

## v2.28.1 — Urgent fix: every push with history was rejected · 2026-09-24

**Why.** The annotated-tag resolution introduced in v2.27.1 wrote `^{{commit}}` in the gate runner. In a Jinja template that is Jinja syntax and renders to `^`, which is the parent commit. With the `git-hooks` module, the check of the pushed state therefore rejected every push whose commit has a predecessor. The test ran with a repo of a single commit and did not see it.

**What changes.**
- The gate runner now writes `^0` (no braces).
- A test with real history and an annotated tag.
- A guard test against double braces without a space in Python templates.

**Update.** Anyone who installed v2.27.1 or v2.28.0 and fails at push: update to v2.28.1.

## v2.28.0 — Review enforcement without CI sharpened · 2026-09-24

**Why.** An audit of the reference project showed three gaps, all undetected without CI:
- A Tier 2 plan could be merged to main without review (the obligation only applied on archiving).
- Code after the review note stayed green.
- A skipped hook or a merge via the platform button went unnoticed.

**What changes.**
- The push to main now requires the clearing pass from Tier 2.
- A pass is valid only for the `head` it names. Code changed later in the paths of the push invalidates it at the merge push and in `finish.py` (journal and plans excepted).
- A Tier 3 plan that is still active while commits on main claim its issue turns the gate red on every run, unless there is a pass or `review-waived:`.
- Active plans are recognized, like archived ones, by their short name without date.
- The recipe for cloud sessions installs the git hooks, because pushes happen there too.

## v2.27.1 — Findings of an independent functional audit of v2.27.0 fixed · 2026-09-24

**Why.** An independent functional audit of v2.27.0 found three bugs that broke documented paths.

**What changes.**
- `no-commit-to-branch` also ran at pre-push and blocked the merge push of `finish` and the train. It now runs only at commit.
- For an annotated tag, the check of the pushed state compared the tag object instead of the commit.
- With `ci.github=false`, doc-drift was red from the first run, because start-here named a script that is only rendered with CI.
- `template_update.py` raises an older standard installation to `sbom: true` (there, `sbom: false` was only derived from `regulated: false`).
- `check_issues` reads an empty response multiplied by old update helpers as empty.
- BOOTSTRAP names all files that need a `--skip` and then a merge in brownfield, and the path for installations under v2.24.0.
- The status table reads plans from all worktrees. A worker plan without an issue is now found.
- The review gate no longer reports a claimed issue as planless when a plan under Tier 2 names it.
- Outdated texts about removed modules are cleaned up, `fix-streak` reports OK, `make_review_bundle.py` and `tidy.py` know `--help`.
- From the audit of the reference project: in CI, the hook wiring reports nothing (there the job is the enforcement; it does not need local hooks). A review digest that cannot be computed in a shallow clone (the default of a cloud session) is a note instead of red.

## v2.27.0 — KISS pass by measurement, new logo, working documents removed · 2026-09-24

**Why.** An independent audit measured on the reference project what carries weight: which gates ever found something, which modules have artifacts, which scripts are used.

**What changes.**
- Removed is what was empty or unused in the reference project: the modules `contracts` (`contract-first`, `contracts-drift`), `arch_docs`, `github_master` (with `gh_sync`/`gh_board`) and `security_floor`, plus `trace.py`, `new_issue.*` and the workflow `cleanup-branches` (replaced by `tidy`).
- The `regulated` question is dropped. `sbom` stays and is now part of the standard setup, because an SBOM counts for productive use.
- An older manifest that names removed modules keeps working. `template_update.py` removes their files.
- Brought back from the reference project, where it proved itself:
  - the gate `fix-streak`: the third fix to a file in the branch is named (rule 6).
  - the gate `ac-text-drift`: an acceptance criterion reads the same in spec and inventory.
  - the check that a pre-push pushes the checked state (`PRE_COMMIT_TO_REF` against HEAD).
  - the attest always goes into the branch's journal folder, so parallel reviews no longer collide in one daily file.
  - in the train, the gate start via `gate_invoke`.
  - a second run when the base state is red, and the push from the staging worktree.
  - in the delta bundle only the findings of THIS operation, and never a stale bundle after a failed run.
  - a guide for the setup hook of cloud sessions (`tower.md`).
- There are now 15 gates instead of 16/18.
- Logo: `docs/assets/` holds the mark (`mark.svg`), the wordmark for light and dark surfaces and a social preview image (1280×640). Three agents run on their own lanes into a gate of four tiers each, whose opening is only one line wide, and leave it as one checked line: a check mark that ends in a merge point.
- Cleaned up: the working documents since July are removed from the tree. These are `docs/design/` and `docs/plans/` (67 drafts and plans, most from before the lean pass), `docs/pilots/`, the audit reports under `.process-work/reviews/` and `docs/CAPABILITIES.md`, which the overview replaces. They stay in git history; this CHANGELOG tells the development.
- The current Spec Kit draft now sits with the analysis under `docs/analysis/`.

## v2.26.0 — The session on the other host has a name · 2026-09-24

**Why.** In the reference project's pilot, the cloud start in the terminal printed only text, no JSON. The session ID appeared only in it, and the steward could not see which session to check.

**What changes.**
- `dispatch.py` now reads the session ID from the output of the hand-over (stdout or log of the tmux window).
- It is recognized via `phases.<phase>.handover_id` (regex, group 1) or as the first URL.
- `list`, `log` and the tower show it.

## v2.25.0 — Remote hand-over from a terminal · 2026-09-24

**Why.** In the reference project, handing a review over to a cloud session failed: the start command did not run without a terminal, and `dispatch.py` started it without one.

**What changes.**
- A remote phase with `"runner": "tmux"` now starts the hand-over command in a tmux window.
- `log` and `say` reach this window.
- `list` shows `HAND-OVER FAILED (exit N)` when the hand-over ended with an error, instead of reporting the phase as running.

## v2.24.0 — `pushed` is checked, findings of the greenfield audit fixed · 2026-09-24

**Why.** In the reference project, workers reported `pushed` three times in one day before the work was on origin. The steward then started the next phase on a branch without that work.

**What changes.**
- `report.py pushed` now refuses as long as the branch is not on origin with the worktree's HEAD, or origin has no new commit since the phase started.
- `dispatch.py` passes the start point along as `PROCESS_PHASE_BASE`.
- `--force` remains for an unreachable origin and marks the report as unverified.
- A greenfield audit by an independent agent (empty repo, all harnesses, `regulated`, hooks, Spec Kit, one Tier 2 run) found no blocker. Fixed:
  - `template_update.py` doubled the quotes of empty string answers (`github_repo: ''`) on every run. It now detects a HEAD installation before the run instead of via copier's downgrade error.
  - `scripts/process/.gitignore` and `.process-work/.gitignore` keep `__pycache__/` and the update deltas out of the worktree.
  - The Spec Kit setup also removes the three skills under `.github/skills` (Copilot).
  - `start-here.md` names `speckit` and `design-contracts` in the standard setup.
  - `workflow.md` says that `/report`, `/steward` and `/finish` are Claude Code commands and other harnesses call the scripts directly.
  - `rehydrate.py --check` confirms success, `train.py plan` without commits stops instead of failing, `finish.py` names `publish_and_prune` only for changes with a spec.
- The README is new and slim, with a pointer to the overview, which is now also available in English (`docs/OVERVIEW.md`).

*Documentation as entry point, no template change.*
- `docs/UEBERBLICK.md` (and identical as PDF) explains the process in eleven chapters and is the new entry point from the README.
- BOOTSTRAP names the five actual questions, recommends `template_update.py` for updates instead of an example dictionary that would have switched off modules, and explains parallel agents (model policy, `rehydrate.py --install`, steward, dispatch, train). Both were re-checked against a fresh headless render.
- SYSTEM-REQUIREMENTS drops GitLab and `parity` and adds tmux and the coordination scripts.
- The public repo names the origin project only as reference project and contains no operating details, client references or first names any more. The neutrality lists of the tests stay.

*License text in the rendered repo, SBOM generated instead of maintained.*
- Why: the template did not ship the license text, although Apache 2.0 requires it on redistribution. The repo SBOM was maintained by hand and stood at v1.37.0.
- Every set-up repository gets `docs/process/LICENSE` (Apache 2.0, identical to the repo `LICENSE`; a test keeps both equal) and `docs/process/NOTICE.md`. The license applies to the rendered process files, not to the code and content of the project. Changed process files carry a change notice.
- `tools/gen_sbom.py` now generates `docs/SBOM.md` and `docs/sbom.cdx.json` (CycloneDX 1.5, with hashes and dependency graph, deterministic) from `pyproject.toml` and `uv.lock`.
- `test_sbom.py` turns CI red as soon as either file is stale.

## Sub-project table (SP1–SP24)

The table was maintained up to SP24; from SP25 on, the narrative above carries the history alone.

| Sub-project | Content | Status |
|---|---|---|
| **SP1** Foundation | Core + adapters + copier init + additive brownfield drop-in | ✅ shipped |
| **SP2** Architecture onboarding | Architecture interview + verification against real code | ✅ shipped |
| **SP3** Process completion (multi-repo/multi-human) | feature-registry · github-issues · contracts-drift | ✅ slices 1–3 |
| **SP4** Process completion II | git-hooks (local enforcement pillar) · contract-first (interface-declared-first gate) · parity (capability×surface matrix, gap→issue) · security-floor (pattern floor over git-tracked files) | ✅ shipped |
| **Capstone** command-adapters | Harness-native slash commands (Claude / Copilot / AGENTS.md), pointing thinly to `docs/process/`, also checked by the doc-drift gate — closes the "as complete as the reference project" programme at `v1.0.0` | ✅ shipped |
| **SP7** ci-adapters | GitLab CI as second enforcement transport (`ci` namespace, includable job + root shim) · documented no-CI degradation · install fallbacks without `uv` (pipx / venv+pip / local clone) | ✅ shipped |
| **SP8** english-canon | All artifacts in English (halves the doc tokens per session) · kernel rule "dialogue in the user's language" · "when it is not worth it" honesty · journal duty only from Tier 2 | ✅ shipped |
| **SP9** audit-fixes | Three-axis audit: all confirmed false-greens closed (manifest load-bearing, arch fence, unborn-main hook, hooksPath guard) · failure modes with diagnosis instead of traceback · doc-drift understands document-relative links · doc drift cleaned up | ✅ shipped |
| **SP10** telemetry | Efficiency made measurable (audit finding, generalized from the reference project): `GRADE` trace convention in the journal · gate lints the trace format (no silent telemetry loss) · read-only KPI cockpit (`process_kpis.py`: effectiveness/convergence/suite/tempo/cost/cfr) · grader calibration suite with the three trust thresholds (≥20/≥5 · 0 false-PASS · ≥90 % ≤2 rounds) | ✅ shipped |
| **SP11** reaudit + public | Adversarial re-audit of the telemetry slice: false-greens closed (suite-shape alignment in the danger direction, filter=grammar, Unicode-round, typo-root) · failure modes speak instead of tracebacks · personal data out of the tree, English README entry, `uv.lock` committed, CI least-privilege | ✅ shipped |
| **SP12** verification-independence | Context independence of verification as core methodology (the gap after the telemetry slice): production warm (coherence), verification independent, tier-graded (0–1 self-check · 2 fresh bundle review · 3 cross-model + adversarial-refute) · review attests its independence, otherwise it counts one tier weaker | ✅ shipped |
| **SP13** anchor-guidance | Two portable gaps closed (from comparison with a mature adopter): the "anchor carries pointers, not drifting detail" discriminator is now spelled out in `start-here.md` (*does it drift on refactor? → not in the anchor*), plus how to scale anchors for large multi-stack repos (nested per-subtree anchors) — keeps the thin kernel thin | ✅ shipped |
| **SP14** junior-legibility | Three gaps closed from a junior simulation: a stack-neutral `review-checklist.md` (what a review really checks — completeness, correctness, **security** untrusted-input→sink, design/one owner, tests), a "How do I recognize my tier?" heuristic in `risk-tiers.md`, and an honest "pattern floor, not your security review" sentence in the security-floor module | ✅ shipped |
| **SP15** arch-docs | New opt-in module: stakeholder-facing architecture docs (arc42/C4-lite) as an `ARCHITECTURE-OVERVIEW.md` scaffold — context, quality goals, runtime, deployment, risks/tech debt, glossary; building blocks→arch block and decisions→ADRs *linked* instead of duplicated (one owner); the gate checks only what is mechanically honest (dead ADR refs hard, placeholders as note), never pretends "documented" | ✅ shipped |
| **SP16** review-breadth | `review-checklist.md` freed from its web bias: two stack-neutral dimensions added — **performance & efficiency** (N+1, unbounded fan-out, hot paths) and **observability & operability** (fail-fast instead of silent degradation, deploy-dependent questions phrased conditionally); untrusted-input→sink framed more broadly | ✅ shipped |
| **SP17** parallel-friction | Friction for parallel agents on one repo reduced: the one shared daily journal can be sharded per branch (`.process-work/journal/<branch-slug>/YYYY-MM-DD.md` — gate and cockpit read recursively, both layouts work); new "## Parallel efforts" section names the trade-off honestly (execution parallel+sharded, integration serialized by ff-only, never two efforts on one owner) | ✅ shipped |
| **SP18** decision-records | ADR generalized to the typed **decision record** (`Type: architecture \| product \| process`) — significant product/process decisions finally have a home; intent stays *one* value per record (atomicity forcing function). First **core gate** (`check_decisions.py`, always active since `adr/` is core): listing drift + invalid enums + incoherent status×intent pairs (`Superseded`+`keep`) hard, unfilled menus/missing type soft. Rule 4 anchors "significant decision → decision record" + patch-count gate (third patch wrong by default) | ✅ shipped |
| **SP19** review-enforcement | Review independence from prose to gated artifact: structured `REVIEW` attestation in the journal, second **core gate** (`check_review.py`). **Arithmetic** hard — a `pass` may not clear a tier that its independence flags do not support (self-review/warm clears no Tier 2+; Tier 3 needs `cross-model` or honest `single-family`). **Presence** hard — a merged (archived) Tier 3+ plan without clearing attestation fails, unless a named `review-waived:` exception. Identity/model truth stays attested (the gate cannot see the review runtime) — honest limit, no false-green | ✅ shipped |
| **SP20** issue-centricity | GitHub issues pulled more strongly into the flow: **issue-before-code** as a gate in the `github-issues` module — an *active* Tier 3+ plan without an `issue:` link (or a named `issue-waived:`) fails. Mirror image of the review gate: issues for active plans (start), reviews for archived ones (end), no overlap. Claim/heartbeat discipline sharpened (claim fields + cadence) — deliberately *not* gated (social/wall-clock not machine-checkable), honestly named as such. All opt-in under the module (portability) | ✅ shipped |
| **SP21** dependency-sequencing | Stories can declare dependencies (`blocked_by: [STORY-NNNN]`, sequencing, not decomposition). Feature-registry gate (owner extended, no parallel gate) checks hard: dangling ref, self-reference, **dependency cycle** (DFS, with path); soft: `done` story with unfinished blocker. Read-only `story_order.py` computes the ready-to-start set + topological order. "Blocked by #N" rendering into the issue stays an optional projection (registry = SSOT) | ✅ shipped |
| **SP22** github-master | Opt-in adapter that flips the direction of truth: **GitHub Issues = SSOT**, the file registry becomes a mirror — without network in CI. Two layers strictly separated: **sync** (`gh_sync.py`, pulls issues → committed `.process-work/github-snapshot.json`, network) vs. **gate** (`check_github_master.py`, hermetic offline over the snapshot). Hard master invariants: every living story has an issue ref + snapshot entry (complete on both sides), drift on title/status↔state; `null` slots for blocked_by/parent/board (later slices). The portable registry-master default stays untouched | ✅ shipped |
| **SP23** sub-issues | Decomposition: `parent: STORY-NNNN` (tree, orthogonal to `blocked_by`). Feature-registry gate extended (shared cycle DFS, one owner): parent dangling/self/**cycle** hard; soft: parent-done-before-child, literal child↔parent duplication. Epic test rule resolved: a parent may be `done` without its own test only if **all children are done** (the children's tests cover it), a leaf never. github-master drift-checks `parent` (sub-issues = master); `story_order.py` shows the epic→children hierarchy. Anti-dup honestly checkable only for literal equality | ✅ shipped |
| **SP24** project-board | GitHub project board (Backlog→Ready→In-progress→Review→Done) — **automated *and* gated**, without breaking hermeticity: `gh_board.py` (network) fills the `board_status` slot in the snapshot, the **gate checks offline** the consistency column↔story status↔issue state (unknown column / contradiction hard; `deprecated` exempt). Card movement (`--push`) is an explicit extension point (GitHub write, best-effort, never a gate). One canonical mapping table | ✅ shipped |

## v2.23.0 — Lane lock by lane and phase · 2026-09-24

**What changes.**
- `dispatch.py` now evaluates the lane lock by lane and phase instead of blanket.
- `lane.py status` is read line by line. A held `full` blocks only `execute` (plan and review run under the train). A held `scoped` or an unknown lane blocks everything.
- A remote phase sees neither `max_workers` nor the lane, because its load sits on the other host.
- `--dry-run` names the rule that allowed or refused, and keeps exit 3 on refusal.
- `tower.md` and the docstring say the same.

## v2.22.0 — Phases on another host · 2026-09-24

**Why.** The steward in the reference project found that the bottleneck is the CPU of the control host, not the number of slots. Reviews bind much of it and need only git.

**What changes.**
- The policy knows `phases.<phase>` with `command`, `runner` and `remote: true`.
- A remote phase start creates no worktree. The command is the handover (cloud session, ssh). The branch must be on origin. The prompt tells the worker to report with `--sync` under its own `PROCESS_HOST`.
- `list` shows REMOTE, `stop` forgets only the record, `tower.py --remote` sees the reports.
- `tower.md` says why reviews move first (git-only, CPU-heavy, and a fresh clone on another host is independence) and that a push from there passes no local pre-push hook.
- `rehydrate.py` prints only the last twelve decisions of a plan. A plan with 113 DECISION lines is a log, and every compaction paid for it.

## v2.21.0 — From the first steward day · 2026-09-23

**Why.** Two findings of the owner, both from operation.
1. The steward let a worker wait an hour on `planned`, because it ticked only every 30 minutes and was just passing a question through. The guide knew no watch.
2. A gate was red in the train and not reproducible in the root. The staging worktree lay under `.git/process-train/`, and a file lister that skips every path with a `.git` segment saw an empty tree.

**What changes.**
- Claude Code has a watch: `Monitor` on `tail -f` of the reports file wakes the steward at the next `planned`/`pushed`/`blocked`/`review-pass`/`done` immediately. It lives at most 30 minutes and is set again at each wake. The `/loop` tick remains the fallback (a `DECISION NEEDED` without `blocked` is seen only by the tower).
- Phase changes wait for nobody: after `planned` immediately `execute`, after `pushed` immediately `review`. The owner is informed, not asked.
- The staging worktree now lies as a sibling next to the root (`<root>-train`, like the dispatch worktrees). Only logs stay in the git common dir.

## v2.20.1 — Subagents in the worker: offload reading, never the change · 2026-09-23

**What changes.**
- `/execute` now says what a worker uses subagents for: search across the codebase, diagnosis from long test runs, doc comparison. Read much, return little.
- It also says what they are not for: the change itself. The subagent knows neither kernel nor ledger, and the worker would sign a commit it has not seen (rule 1). The exception remains the `[P]` protocol.
- `rehydrate.py --install` keeps the escapes of the settings file.

## v2.20.0 — Re-hydration as a mechanism, not a sentence · 2026-09-23

**Why.** So far only the kernel said "after a compaction, re-read kernel, rules and ledger". That is a sentence that has to survive the compaction it warns about. The owner noticed that workers do not do it.

**What changes.**
- New `scripts/process/rehydrate.py` prints what `/prime` reads and nothing more: kernel block, mandatory rules, active plans with tier/issue, DECISION ledger, open DECISION-NEEDED questions with the hint "do not decide yourself", next task, state file, journal shard. It runs as a Claude Code `SessionStart` hook for `compact|resume`.
- `rehydrate.py --install` writes the hook idempotently into `.claude/settings.json` without touching the rest of the file (it stays project-owned). `--check` says whether the hook is there.
- `/prime` stays for the cases the hook does not cover. `start-here.md` describes the mechanism.
- `dispatch.py` also replaces `{branch}` and `{issue}` in the policy `command`, so a harness can name the session. In Claude Code, `--remote-control={branch}` makes every worker visible in the Claude app (the `=` form; otherwise the optional name of the flag eats the prompt).

## v2.19.2 — Questions as a menu · 2026-09-23

**What changes.**
- The steward no longer passes a worker question on as a paragraph but as a selection.
- Where the harness has a question tool (Claude Code: `AskUserQuestion`): one question per worker, with the worker's options as clickable answers. The recommendation comes first and is marked "(Recommended)". Issue, branch and situation are in the question text.
- Without such a tool: a numbered list.
- Up to four open questions in one call, oldest first.

**Effect.** Works in the app and via Remote Control.

## v2.19.1 — Second independent review (v2.18/v2.19): 19 findings addressed · 2026-09-22

**Why.** A fresh reviewer read dispatch, tower, train, steward and model policy without prior knowledge. The hard findings:
- tmux workers counted as alive forever (the shell PID was not the worker).
- `stop` could hit foreign processes (recycled PID, PID 0 = own group).
- A foreign directory at the worktree path was accepted as a worktree.
- The tower did not see questions in a worker's worktree (it read only its own).
- The model KPIs counted rounds per report instead of per issue.
- The prompt ran through an interactive shell despite the docs.
- The steward had instructions without a mechanism ("file watch", "message into the window").

**What changes.**
- `dispatch.py` rewritten:
  - Liveness is the pane state (`pane_dead`, `remain-on-exit`), never a shell PID.
  - Records carry PID plus start time; `stop` ends only the recorded process.
  - The window runs a non-interactive `sh` with exact POSIX quoting and `exec`.
  - `{model}`/`{prompt}` are replaced also inside a token.
  - `CLAUDECODE`/`CLAUDE_CODE_*` are removed for both runners.
  - `issues.json` finds the branch of an issue even after a stop.
  - The prompt starts with the slash command and carries the question protocol.
  - New `dispatch.py say <branch> "<text>"` types a line into a tmux worker.
  - `log` shows the screen for tmux (a TUI log is escape codes), otherwise the log tail without ANSI.
  - The dirty check counts untracked files.
- Tower:
  - `questions` reads every worktree of this clone and, via `git show`, the branches of other hosts (`--remote`).
  - The question line tolerates bold text and a missing "who".
  - `sessions` shows the state (live/dead/gone/unknown).
- Train: an open `DECISION NEEDED` keeps the branch off the train.
- `process_context.py` carries `open_questions` per plan (`/prime` sees what is being waited for).
- KPI `models`: an issue is one unit, the model last reported per phase owns it, rounds count once per issue.
- Steward guide without inventions: tick via `/loop`, no file watch in the process; answers via `say` to the asking worker, never two writers on one plan.
- Trust boundary of the policy (`command` runs on the steward host, to be reviewed like CI configuration) stated in `tower.md` and in the policy itself.
- Note on permissions (`-p` needs a grant, interactive possibly a trust dialog).

## v2.19.0 — Visible workers and a question protocol · 2026-09-22

**Why.** Owner experience with the first steward: "I see too little, questions come late and without context". Two design gaps, now closed.

**What changes.**
- **Workers as tmux windows.**
  - Policy `runner: tmux`, `tmux_session`. `dispatch.py` opens one window of a tmux session per worker, interactive and to be opened by the human.
  - Output goes into the log via pipe-pane. The start runs shell, pipe, send-keys, so the first second is not lost and the TUI keeps its tty.
  - `dispatch.py log <branch>`.
  - The tower carries `sessions` with last output line and age per worker.
- **Question protocol.**
  - A question to the owner is a line in the plan: `DECISION NEEDED <date> <worker>: <question> — options: …; recommendation: …` plus `blocked`.
  - The tower carries `questions` and reports them as a high finding.
  - The answer is written back as a `DECISION` line; the worker reads the plan. Notes up to 1000 characters.
- **The steward watches instead of ticking.** File watch on reports and plans, the tick only as fallback. Questions are passed through completely and immediately: issue, branch, question, options, recommendation, situation.

Details: SP75

## v2.18.0 — Dispatch and model policy · 2026-09-21

**Why.** Two maintainer questions: "does the system start the sessions itself?" (no, until now) and "a different LLM per phase?" (yes, because the phases are separated by artifacts: plan and decisions ledger, then the bundle).

**What changes.**
- `docs/process/model-policy.json` is the one place to turn. It holds tier × phase → model, the project's own start command as template (`{model}`, `{prompt}`; the prompt is ONE argument, never passed through a shell) and `max_workers`. It is project-owned and belongs in `.process-owned`.
- `dispatch.py` starts a detached session per phase in the branch's worktree (`start --issue N --phase plan|execute|review`, finds the branch of the issue again). It keeps books in `.git/process-dispatch/`, shows liveness (`list`), and stops only its own children and only with a committed tree (`stop`, `--force`). It refuses when `max_workers` is reached or the lane is held.
- Measure instead of gut feeling: `report.py --model` (or `PROCESS_MODEL`/`PROCESS_PHASE` from dispatch) records which model ran which phase. `process_kpis.py models` (telemetry) slices review rounds to pass and blocks by tier × phase × model. It is honestly a proxy with confidence, the number by which the policy is measured.
- `/steward` assigns via dispatch and changes models only via the policy file.

Details: SP74

## v2.17.3 — Independent review of tower, train, report, design contract and ledger · 2026-09-21

**Why.** Maintainer: "check everything again, without bias". A fresh reviewer without context found 26 findings, six of them high, all with repro.

**What changes.**
- Train:
  - The tier from the raw text read fenced examples as a declaration (now `_unfenced`, as in the review gate).
  - A de-dated slug let a January pass clear a September plan of the same name (now the uniqueness rule of the gate).
  - A push to origin without an ancestor check could publish a main without local commits (now abort).
  - A failed local `branch -d` deleted on origin anyway (now coupled and reported).
  - The bisection blamed the first candidate when main was red (now a base check: a red main blames nobody).
  - Conflict dropouts stayed silent (now a `blocked` report).
- Tower:
  - main and `.process-work/` produced overlap findings.
  - A README counted as a plan.
  - A branch named differently locally overlapped with itself on origin.
  - A failed fetch was invisible (now finding `remote-unreachable`, no `--prune`).
- Report:
  - Hostnames were cut at the first dot (`build.eu`/`build.us` shared a ref).
  - Timeouts were uncaught.
- Design contract:
  - `Decision: GO/NO-GO meeting` counted as GO.
  - Fenced examples counted.
  - Any 64-hex number in the review counted as seal (now only a named `manifest.sha256:` line).
  - A subheading with an ID counted as a second definition.
- Seal: a nested `manifest.json` was exempt from the seal.
- Ledger: `--full` rechecked but did not write back, so a poisoned entry survived (now `--full` rebuilds the ledger).
- Docs aligned with the code; the threat model of the tower is named honestly.

## v2.17.2 — Guide wired in; the steward keeps the repo clean and the issues closed · 2026-09-20

**Why.** Maintainer question "is the guide adapted?": no, it was not. Tower, report, train and steward stood only in their own docs.

**What changes.**
- workflow.md "Parallel agents" explains the four and says explicitly that without a steward every session stays autonomous: gates and /finish still carry, the tower only makes things visible, the train only cheaper.
- /plan, /execute, /review and /finish name their `/report` state change. The train names the way past the /finish merge.
- README commands list.
- Steward, housekeeping section: daily `tidy.py --apply` for the safe part, an owner question for what tidy only lists, `remote-residue` from the tower.
- Steward, issues section: workers own their claims and closes. The steward closes stragglers with the merge ref, turns findings into typed issues, and releases dead claims after two hours.
- The train prints the referenced issues per merged branch.

## v2.17.1 — Backlog is not flight · 2026-09-20

**Why.** First remote run in the reference project: July branches, thousands of commits behind main, appeared as "in flight elsewhere".

**What changes.** A branch with no commit for 14 days is counted instead of listed and reported as one finding `remote-residue`.

## v2.17.0 — Tower across hosts · 2026-09-20

**Why.** Maintainer requirement: the process stays host-agnostic. In the reference project the control runs on one host and a detached worker on a second. The only channel every host already has is git, so git is the transport.

**What changes.**
- `report.py --sync` (or `PROCESS_REPORT_SYNC=1`) publishes a host's reports as a blob under `refs/process/reports/<host>` on origin. No ssh, nothing committed on a branch.
- `tower.py --remote` (or `PROCESS_TOWER_REMOTE=1`) fetches origin and these refs.
- Branches of other hosts appear as `elsewhere` with lead, paths in flight and age. They take part in the overlap check and can be stale like a local worker.
- The reports of all hosts are merged; per worker the most recent wins.
- Starting and stopping on the other host stays its own mechanism; the steward rule does not change.

## v2.16.1 — Train plan without leftovers · 2026-09-20

**Why.** First run in the reference project: 350 already merged branches appeared as "nothing ahead".

**What changes.** Backlog is the business of `tidy.py`, not a candidate. The plan shows only branches with a lead.

## v2.16.0 — Merge train and steward role · 2026-09-20

**Why.** Maintainer request: collect jobs and merge and deploy them efficiently at a good moment, instead of thirteen agents paying for thirteen full runs and deploys.

**What changes.**
- New merge train `train.py`. `plan` shows who may board and why not; the result is computed, never asserted.
- A branch boards only with an archived plan on the branch and a clearing REVIEW pass or waiver. A worker report counts only as a pointer, never as a substitute for a missing pass.
- A branch also boards only with no file overlap with a branch already aboard and no red gate.
- Departure at `--min-candidates` or `--max-wait-hours`, only when lanes are free; `--force` departs immediately.
- `run` creates a staging branch from main in its own worktree and merges the candidates in waiting order (conflict = drop out). Process gates and the full suite run ONCE on the combined tree.
- On red, a prefix bisection finds the first culprit; it drops out and is reported `blocked`.
- On green follow a fast-forward of main, `--push`, deletion of the branches, `done` per worker and `--deploy` once.
- New steward role (`/steward`): read the tower instead of asking sessions, work through findings by severity, assign, redirect. Stop only its own children, and only after a committed plan and decisions. Dispatch the train and write to the owner only on an event.
- The steward never implements, reviews or certifies. Model choice follows the tier, budget applies per issue.
- Docs: `docs/process/train.md`.

Details: SP73

## v2.15.0 — Tower: a computed picture of parallel work · 2026-09-20

**Why.** The maintainer's idea: an agent that coordinates many workers, talks to the maintainer, finds problems and steers resources. Before an agent judges, it needs a picture that is computed, not narrated. This deterministic core of a steward provides it.

**What changes.**
- New `tower.py`: a table built from state the process already keeps. It holds all worktrees of the clone with ahead/behind, paths in flight, dirty count and minutes since the last commit.
- It also holds overlaps of two worktrees on the same file (high) or the same directory (low), active plans with tier, issue, decisions count and design-contract binding, the day's reviews, red gates with age, lanes where they exist, and worker reports.
- Deterministic findings with reasons: overlap, Tier-2+ plan without issue, plan without decisions ledger, plan without tier, chronically red gate, silent worker with no commit and no report for an hour, blocked worker, branch far behind main. Options: `--json`, `--min-severity`, `--stale-minutes`.
- Worker protocol (`/report`, `report.py`): planned/pushed/review-pass/blocked/done/idle, one line per state change into the clone's shared git common dir, never committed.
- Docs: `docs/process/tower.md`.

**Effect.** The tower decides nothing and talks to no one. It is the steward's input, so that the steward's tokens go into judgement (assign, redirect, end) and not into asking thirteen workers.

Details: SP72

## v2.14.4 — No push waits blind · 2026-09-18

**Why.** Finding of 2026-09-18 in the reference project: the pre-push hook sat behind a full run, and the agent's tool call died after 40 minutes at 96 % of the scoped tests, five times in a row.

**What changes.**
- New rule in git-hooks.md and `/finish`: a hook that can run for minutes waits for a bounded time and aborts with the holder and a way out.
- The evidence is produced decoupled in the background (certify step, tree certificate); the push reads it.
- The tooling stays project-specific. In the reference project it is a lane script with two lanes and a certify target.

## v2.14.3 — Integrity ledger in the review gate · 2026-09-15

**Why.** Finding in the reference project: 628 digest-bound REVIEW lines, several git diffs per line, one canonical diff of large ranges ~3 s. The pre-push gate never finished. The inputs of a verification are immutable in the clone, and so is its result.

**What changes.**
- A record checked once is remembered in `.git/process-review-integrity`, "ok" as well as mismatch. A fabricated digest stays red on every run without being recomputed.
- Shards that the push itself changes are always checked fresh. Missing commits are searched for again every time.
- `--full` or `PROCESS_REVIEW_INTEGRITY=all` checks everything; `PROCESS_REVIEW_INTEGRITY=in-flight` checks only the changed shards (CI switch for huge journals).

## v2.14.2 — Plan binding to the named contract · 2026-09-15

**Why.** First run in the reference project: ID families span surfaces (E1 is a layer on web as in the app). An app plan was checked against the web contract, and `C8` did not count as `C08`.

**What changes.**
- A plan is checked only against the contract it names (path or `design-contract: <surface>` line).
- A plan with family IDs and no naming gets exactly one note.
- Zeros are not identity.

## v2.14.1 — Seal interop with render-kit freezers · 2026-09-15

**Why.** Trigger: three rounds already sealed in the reference project.

**What changes.**
- `seal.py --verify` and the design-contracts gate also read the manifest of a project's own render-kit freezer.
- The format is: `files` as a list `{path, sha256}`, dependencies as `externalDependencies` with folder-relative `../..` paths, `manifest.sha256` in sha256sum form `<hex>  manifest.json`.
- The formula stays the same, with one verifier.

## v2.14.0 — Design contracts as a module · 2026-09-15

**Why.** Generalized from practice in the reference project for web and app: UI work repeatedly failed because every agent renders something plausible and nobody can say which picture was *right*. In the reference project this was cured by one design contract per surface with stable IDs, sealed render rounds as reference, independent review with GO, and amend-before-code.

**What changes.** The template turns this into a module in the standard set, inert until the first registry entry:
- **Registry** (`docs/process/design-contracts/<surface>.json`): contract, status draft/accepted, sha256 pin, ID families, ADR, review, sealed reference, code paths.
- **Gate** `check_design_contracts.py`. Hard on: pin drift without re-pin, doubly defined ID, accepted without ADR or without a review with `Decision: GO`, review with a different seal than the reference, reference with a broken seal, active plan citing an ID the contract does not know. Note on: opaque pin, draft, boards from an older contract, surface push without cited ID.
- **`seal.py`**: manifest and sha256 over round folder and declared dependencies. `--verify` fails on edited, missing and undeclared files; drift of a dependency is exit 2.
- **Templates**: contract skeleton with § blocks and amendment log, review template with rubric/GO/seal hash, round README with procedure.
- **Binding without new chain links**: R5 now also names the contract IDs. D8 judges the AFTER image against the sealed board of the cited IDs. Review checklist "Surfaces" and rule 3 follow. The review bundle names the governing contract and the cited IDs.

**Effect.** The design itself stays a human and reviewer judgement against the boards. Render kit, export QA and token lints stay project-specific; the module describes only the pattern.

Details: SP71

## v2.13.0 — Evidence is computed, permanent red gets an age · 2026-09-10

**Why.** Maintainer finding from a second deployment: 15 of 16 review digests were never computed. It was plausible hex that no byte stream of any commit produces. The gate reported it on every run until nobody read it any more as permanent red. Third maintainer finding: two plans without a `tier:` line were invisible to every gate until they got one and two duties immediately became active.

**What changes.**
- **Evidence is computed, never typed.** `attest.py` writes the REVIEW line: the digest is recomputed from base/head with the gate's formula, a stale bundle is refused, the grammar is checked, the line is appended to the day's shard.
- The formula is ONE owner in check_review. `CANONICAL_DIFF` pins every git-config knob (algorithm, renames, prefix, abbrev, ext-diff, textconv) so a digest verifies the same on every clone. Legacy digests stay valid.
- A value that no formula produces is now called FABRICATED in the gate and counts as a missing review.
- **Permanent red gets an age.** gate_runner remembers each gate's first red day in `.git/` and prints the age with every failure. Digest section 8 shows it to the owner.
- **Switching off by omission closed.** An active plan and a specs/*/plan.md without a tier are now hard; archived ones stay a note.

Details: SP70

## v2.12.0 — Securing decisions in the plan · 2026-09-10

**Why.** Maintainer finding from a second process deployment: decisions made in dialogue do not land in the plan and are lost on compaction. The kernel protects itself, decisions not.

**What changes.**
- **`## Decisions` ledger in the plan**: one line `DECISION <date> <who>: <what> — because <why>` per decision, written before the next step. The plan, execute and prime commands and workflow.md carry the duty.
- **Re-hydration reads it**: process_context.py prints the ledger per active plan, so /prime, /execute and /review see it again after every compaction. The kernel directive names the section, byte-identical in all four copies.
- **Visible gap**: review-gate note for Tier-2+ plans without the section, also specs/*/plan.md.

**Effect.** The gate does not know a missing decision, but a reviewer asks when the ledger is empty.

Details: SP69

## v2.11.0 — tidy.py cleans up leftovers · 2026-09-08

**Why.** On the maintainer question "does the process clean up enough?". Measured on the reference project: 353 of 457 remote branches already merged, 9 of 35 spec directories finished, 5 active plans older than two weeks, all without a rhythm. Only plan-archive retention worked, because it sits hard in the hook and the fix is one command.

**What changes.**
- **`tidy.py`**: one report per leftover with the command. `--apply` does the safe part: merged remote branches, finished spec directories via publish_and_prune, folding the journal, old archives, template-delta.
- Old active plans and silent issues are only listed (owner decision).
- **Digest section 7**: the same numbers in front of the owner every week.

Details: SP68

## v2.10.1 — Evidence directory for Spec Kit plans · 2026-09-08

**What changes.** The evidence directory of a Spec Kit plan (`specs/NNN-x/plan.md`) is found via the directory, not via the file name `plan`.

## v2.10.0 — UI evidence: before/after pairs · 2026-09-08

**Why.** On the maintainer question "are screenshots stored for comparison and success control?". They were proof at the lower bound, but no comparison with the intent and invisible to the owner.

**What changes.**
- **DoD D8**: a before/after pair per viewport, theme and state under `.process-work/reviews/<slug>/`, linked from the review report. The after image is judged against the intent, not only against the lower bound.
- **Review bundle "UI evidence"**: lists the pair and every image the diff touches. A missing pair is a finding, not a skip. /review and the checklist require the verdict "matches the intent".
- **Digest section 6**: what changed on screen, with evidence pairs and changed pixel baselines as paths to open.
- **`check_baseline_duplicates.py`**: byte-identical screenshots under different names are proof of nothing. Ratchet with baseline pin.

**Effect.** First run on the reference project: 16 groups, among them "error" identical to "partially loaded".

Details: SP67

## v2.9.4 — Test lanes as a shared resource · 2026-09-07

**Why.** Finding in the reference project: four agents in four worktrees ran their scoped suites at the same time, load 6, everything crawled. A crawling gate gets bypassed.

**What changes.** testing.md: certificate transfer at the push and one flock track per host. Queue instead of throttle, no bypass.

## v2.9.3 — Three findings from a worker session closed generically · 2026-09-07

**Why.** Three findings from a worker session. On a worker host, a June copy of pre-push from `.git/hooks` ran for months, and a leaked GIT_DIR switched the real repo to `core.bare=true` through it. `gh issue comment` runs over GraphQL, whose secondary limit blocked for hours while the REST budget was untouched. Trigger for the deny list: project-internal identifiers in a spec snapshot.

**What changes.**
- **Hook doctor for `.githooks/`**: it also checks the other manager model. A tracked, populated hook directory without a matching `core.hooksPath` is never read by git and is hard, in gate_runner and in finish.
- **REST fallback when posting**: `publish_and_prune` falls back to `gh api …/comments` when `gh issue comment` fails at the GraphQL secondary limit. Verification reads via REST first.
- **Deny list before publishing**: `.publish-denylist` with project-owned regexes that both publish scripts (publish_and_prune and publish_review.sh) check before anything leaves the repo. A hit refuses the post and names the line.

## v2.9.2 — Certificates keyed by what they attest · 2026-09-07

**Why.** Finding in the reference project: parallel worktrees destroyed each other's certification with a slot file "the certified tree".

**What changes.** Certificates are keyed by what they attest: one entry per tree hash, never a single slot. Intermediate files are created per run via mktemp, never at a fixed shared path (testing.md).

## v2.9.1 — template_update.py re-sets recorded answers · 2026-09-07

**Why.** The first real run of `template_update.py` on the reference project uncovered a Copier pitfall: `modules` and `harnesses` are derived (`when: false`) answers that copier recomputes from the default on every update. The recorded answer does NOT win, and a disabled module silently comes back (observed: git-hooks including an anchor conflict).

**What changes.**
- The helper now re-sets every recorded answer as `--data`.
- BOOTSTRAP corrects the earlier claim "recorded modules dict wins".

## v2.9.0 — Token savers: context cost, journal compaction, template update · 2026-09-07

**Why.** The remaining three candidates from the maintainer question "what else can be automated by script". The hour of manual conflict resolution per release, measured on the reference project with five scripts, one doc and one command, becomes a mechanical port.

**What changes.**
- **Measure context cost** (`process_context.py --cost`): what a session start loads, grouped by anchor, commands, process docs, product frame, active plans, state/journal, all journal shards, spec directories. Plus the session-start estimate and the ten largest files. It counts chars/4, so figures are comparable with each other, not with the bill. Measure first, then trim.
- **Journal compaction** (`compact_journal.py`): shards older than N weeks are folded into a monthly archive. It keeps exactly the machine-read records (REVIEW, GRADE) verbatim and hands the prose to git. Gates and trace glob the archive like any shard; fenced quotes drop out with the prose. Dry run by default.
- **Template update with owner list** (`template_update.py` + `.process-owned`): copier update as before, the owner files stay as committed. The template's own delta per owner file (old release render against new) lands as a diff under `.process-work/template-delta/<ref>/`.

Details: SP66

## v2.8.1 — Note ledger in gate_runner and finish.py --apply · 2026-09-07

**Why.** Two token and time savers on the maintainer question "what else can be automated by script". Every gate note lands in the agent's context, and the notes are stable by construction (pre-adoption states, placeholders, freshness hints). So every push cost the same lines and buried the one that had changed. The tail checker printed the deterministic part to be typed in by hand.

**What changes.**
- **Note ledger in gate_runner**: the runner remembers the notes of the last run in `.git/`, prints only what is new and counts what was suppressed. `--all-notes` shows everything. A fresh checkout has no ledger and prints everything; CI inherits no local silence.
- **`finish.py --apply`**: the tail checker runs the deterministic part itself. Archive commit and rebase always run; merge, push and branch deletion only behind the package's full suite. `--tests CMD` runs it, `--tests-passed` asserts it.
- Every step prints its command, the first error stops in a state that git explains.

## v2.8.0 — Four process inventions from the reference project in the core · 2026-09-07

**Why.** Reference upstreaming: four process inventions from the reference project that carry generically are lifted into the core. A runner that does not start is a launch problem with a different owner than a regression. In the reference project, registration was silent and unnoticed for 25 days. There, a foreign decision paper in the tree blocked an uninvolved branch.

**What changes.**
- **Launch owner** (`gate_invoke.py`, pure stdlib): the one place that decides how a script declaring PEP 723 is launched. Children of the runner, `finish.py` and the review bundle run through it. "Not startable" is reported separately from "red".
- **Hook doctor** (same module): `.pre-commit-config.yaml` next to a set `core.hooksPath` means every registration is silent. gate_runner and finish block hard. A never-installed hook is a note or a finish blocker, respectively: a missing check is a blocker, never a skip.
- **Push-anchored presence** (check_review): an active Tier-3 plan that THIS push carries needs the clearing pass hard on the push to main/master, as a note otherwise. "Carries" means: file in the pushed range, or issue claimed via closing trailer/`(#N)` subject. The gate reads the target from `PRE_COMMIT_REMOTE_BRANCH` of the pre-commit framework or `PROCESS_PUSH_TARGETS` of a custom hook. Known limit: a server-side merged PR never pushes main locally; there finish.py remains the stop.
- **finish scoped to branch ownership**: only plans that the branch carries or claims are its review debt and archiving duty.
- **UI reuse duty**: DoR R5 / DoD D7 require a reuse map before implementation and a consumer proof after. Review checklist "Surfaces": nothing clipped, 24 px targets per WCAG 2.5.8, accessible name on every button/link, nothing obscured, four states, both themes. Stack guides sharpen, never lower.
- **Ratchet pattern** (testing.md): the baseline pins legacy, new findings and orphaned exceptions fail, the baseline can only shrink.
- **"Unmeasurable is not red"**: measuring gates refuse on a loaded host with their own exit code (EX_TEMPFAIL) instead of failing.

Details: SP65

## v2.7.8 — Records are guardrails, not concrete · 2026-08-29

**Why.** Recorded at the maintainer's request.

**What changes.**
- ADRs and contracts MAY be changed when the solution becomes more durable, technically better or clearer as a result. That alone is a sufficient reason.
- The two honesty duties are the whole bar. Name what gets better and why it holds in the long term (not merely "more convenient right now"). Make the change in the same effort as the code that requires it (Rule 4): supersession or a versioned contract change with all consumers, never silent drift.
- `adr/README` and `contract-first.md` carry the principle.

## v2.7.7 — Four-state rule for UI stories · 2026-08-28

**Why.** The hardening-wave analysis showed that about a quarter of the fixes in the reference project were cold, empty or offline states ("unknown stock rendered as empty", scope fallback while loading). "Unknown" is the state that ships broken when nobody names it: not-yet-resolved is neither empty nor an error.

**What changes.** The spec template now requires a table per touched surface with the states loading / empty / error / **unknown**, each with one expected behavior. These are the DoR-R2 twins, made concrete for UI.

## v2.7.6 — The test suite as a managed asset · 2026-08-27

**Why.** The maintainer's finding "still an extreme amount of time for tests". Measured: the Vitest suite grew by 43 % in two weeks, there were 69 E2E specs × 2 platforms, and stability proofs ran as 5× the full suite.

**What changes.**
- **E2E budget per feature = 1, floor AND ceiling.** A growing feature replaces its E2E proof. Platform variants only where behavior differs. Consolidation passes are maintenance. Every retired test needs a named cheaper replacement.
- **Stability proofs scoped × N, full × 1** (`testing.md`).
- **Test-estate trend in the owner digest.** Unit and E2E file counts now vs. 14 days ago, git-based, read-only.

**Effect.** Growth becomes visible before it feels like today again.

## v2.7.5 — Certificate transfer downhill too · 2026-08-21

**Why.** A live finding by the maintainer: the push gate pulls the full suite, and right after it the boundary run runs again, with no change in between.

**What changes.**
- **Stronger evidence replaces weaker.** A full-run trigger at push may memoize on a certificate that covers the same tree in a superset configuration (coverage run ⊇ plain run).
- The order at the coherence point is now boundary run → push → review → merge. One full run per batch; all later gates read the certificate instead of earning it again.
- Clarification: the review preflight runs only the process gates, never the suite.

## v2.7.4 — Push and certificate economy · 2026-08-20

**Why.** The maintainer's finding "deploy 20 min, push gate similar".

**What changes.**
- **Push at coherence points, not per commit.** The push gates price the pushed span; five related commits in one push cost one gate run. Limits: before building the bundle, before the session ends, often enough for parallel visibility (`commits.md`).
- **Paid completeness is transferable.** The boundary full run writes the certificates that later gates memoize on (coverage-tree cert). They are earned in the certifying configuration, never claimed. A deploy gate on the same tree becomes a memo hit instead of a double payment (`testing.md`).

## v2.7.3 — Test economy as a generic pattern · 2026-08-18

**Why.** The maintainer's question "full test run on every change?".

**What changes.**
- **Selection close to the edit, completeness close to the merge.** `testing.md` carries the ladder.
- Per task and per push, run the scoped set (module graph / `vitest related`, or an auditable module map). Honest full-run triggers cover everything that does not act via imports (config, tokens, global styles, schema, DI, fixtures).
- At the merge boundary, run the FULL suite exactly once for the whole batch. Several changes share one full run; selection is never the last safety net.
- `finish.py` prints the full-suite step before the merge.

## v2.7.2 — Two gate defects from a fresh clone · 2026-08-17

**Why.** Two defects from a fresh clone of the reference project, the first cold test bench after weeks of warm sessions.

**What changes.**
- **Digest binding degrades honestly.** After a rebase merge and branch deletion, the pre-merge SHAs exist in no fresh clone. Unresolvable artifact commits are now a Note ("unverifiable here") instead of a hard red, which would retroactively redden every clone for every correctly bound historical review. A digest MISMATCH stays hard.
- **Tier cap in the presence arithmetic.** The REVIEW grammar caps tier at 3. A plan on the extended downstream scale (`tier: 4/5`) clears at the gated ceiling (min(tier,3)) instead of an unmeetable bar, on the archive and the speckit path alike.

## v2.7.1 — Speckit presence and gate hygiene · 2026-08-17

**Why.** The finding in the reference project that "slices 009–016 ran past the strongest gate". Spec Kit plans live in `specs/<dir>/plan.md` and are never archived. The review-presence gate scanned only `.process-work/plans/archive/` and could not see the standard path.

**What changes.**
- **Speckit presence** (`speckit_unreviewed` in check_review): a fully ticked tasks.md plus a Tier-2+ plan without a waiver needs the clearing pass. `finish.py` blocks hard at the merge ritual. The review gate reports a Note only: a hard block at push would redden every push between the last tick and the review. `commits.md` names the speckit variant of the archive step: publish_and_prune instead of an archive move; finish prints the finished directories one by one.
- **Owner-brief note** (speckit gate): a spec.md without an Owner-brief section gets a Note. 2 of 6 new specs in the reference project had forgotten the brief.
- **Waiver honesty:** a plan with an `issue:` anchor owns its waivers there. Only trackerless waivers are flagged. The digest is aligned.
- **ADR noise:** the intent Note no longer applies to rejected/superseded records; historical records have no endorsement axis.

Details: SP64

## v2.7.0 — Owner loop: the human as a real node · 2026-08-13

**Why.** The maintainer's finding "I hardly review the slices, and often don't understand the specs". The human becomes a real node of the loop graph, with defined inbound edges instead of polling.

**What changes.**
- **Owner brief.** Mandatory preface of every spec: five plain sentences without jargon or file names (what / why / visible change / risk / "Your call"). It leads the staged issue comment and makes the influence window usable.
- **`human_digest.py`.** The inbound edges as ONE page: waiting specs with their brief and open questions, merges of the last N days, standing waiver debts, fix clusters. Read-only; missing sources are named instead of silently left empty.
- **Sampling audit.** One merged package per week, chosen deterministically by ISO week (no re-rolling). Review by exception instead of diff competition with the model reviewer (`verification-independence.md`).
- **owner-digest workflow.** Weekly on Monday plus dispatch; the digest goes into the step summary.

Details: SP63

## v2.6.2 — Using [P] groups for real · 2026-08-13

**What changes.** "Parallel edit, serial commit":
- [P] tasks run as concurrent subagents in the same worktree. Subagents edit their disjoint file package and deliver test evidence; they never commit.
- The orchestrator serializes the tail of each task (atomic commit, checkbox, gate) in dependency order.
- `/plan` sharpens [P] to "no shared touchpoint", including barrel exports, manifests and generated indexes. A wrong marker would be a working-tree collision.

## v2.6.1 — Slice economy sharpened · 2026-08-13

**Why.** The #688 finding "50 tasks, extremely long".

**What changes.**
- **Task grain.** One task = one behavior, test AND implementation. The TDD order lives IN the task, never as a task pair. The task is the unit of planning, checkbox, gate run and report: 50 tasks that could be 30 pay the ritual twenty times for nothing.
- **Tier per stage.** With stage merges, each stage carries its own tier. A behavior-neutral extraction stage with mechanical proof is Tier 2, even if the behavior-changing stage is Tier 3 (`risk-tiers.md`).
- **Mechanics before judgment.** All mechanical detectors run BEFORE the review bundle and their results go into it. The model reviewer verifies the mechanics layer instead of discovering it. A grep-able finding costs cents mechanically and a round via review.

Details: #688

## v2.6.0 — Longitudinal view: patterns between packages · 2026-08-13

**Why.** The finding in the reference project: "53 fix commits in 5 days, one scope cluster with 13 fixes, each one through all gates individually". The process governed the single package but had no organ for patterns BETWEEN packages.

**What changes.**
- **Fix-cluster advisory** (`process_kpis clusters`): Rule 6 across sessions; the counter lives in git. The debug command, `workflow.md` and the review checklist carry the stop rule "third fix on the same behavior = missing specification".
- **Invariants home.** Decision-record type `invariant` for cross-feature behavior rules. A `## Test` section is mandatory as the enforcement twin from Accepted; the decisions gate checks it.
- **Degradation debts.** `review-waived:`/`spec-waived:` without an issue ref gives a Note, "a debt with an owner".
- **KPI trigger.** Monthly process-kpis workflow: a KPI without a trigger does not exist.
- **`/finish`** (`finish.py`): the merge tail as ONE verdict. Clearing pass, green gates, clean tree, then the remaining ritual in order. Read-only; built against the observed tail failures #652/#653/#660.

Details: SP62, #652, #653, #660

## v2.5.2 — Round economy of the review loop documented · 2026-08-12

**Why.** The maintainer's finding "on every deviation the whole chain runs". The `--since` delta bundle had existed since v2.3.0, but no document and no command taught it.

**What changes.** `/review`, `workflow.md` (Review) and `verification-independence.md` now describe three price rules:
- Bundle the findings of a round: one fix pass, one push. Every additional head commit pays the push gates and tests again.
- Round 2+ as a delta bundle via `--since`. The full diff stays digest-bound; Tier 3 always reads in full.
- Rebase once, before the first round. Any later rebase invalidates the digests.

## v2.5.1 — Model routing as harness default · 2026-08-11

**What changes.**
- `model:` frontmatter on the phase commands: `/brainstorm` and `/plan` on the strongest model (judgment density: a spec or plan error costs a multiple downstream), `/review` on `opus`. Execution inherits the session working model.
- The `/speckit-*` commands stay untouched, since a Spec Kit update overwrites them. Routing lives in the wrapper commands.
- Docs in the speckit module updated.
- No new gate and no config axis: routing stays engine/harness behavior.

## v2.5.0 — Visibility package: issue at the idea, stage publishing, review economy · 2026-08-08

**Why.** From the maintainer's lifecycle review. The human's window of influence is the spec/design phase.

**What changes.**
- **Issue at the idea instead of the plan.** The tracking issue is created on brainstorm entry. An active `specs/*/spec.md` without an `issue:` line is a hard failure (issue-before-spec in the issues gate).
- **Stage publishing.** `publish_and_prune --stage` posts the finished spec (and design) as a dated read-only snapshot comment on the issue and prunes nothing. New issue comments are clarify input before `/plan`.
- **Review economy for subagent engines.** Task reviews only for owner/integration tasks (mechanics in the collective checkpoint). Round 2+ as a `--since` delta. The engine's final whole-branch review IS the attested merge review: one deep review on the strongest model instead of two (~5 instead of ~9 runs per #651-sized package).

Details: SP61, #651

## v2.4.0 — Engine freedom and hygiene · 2026-08-08

**Why.** From live operation of the SpecKit/Superpowers combination in the reference project.

**What changes.**
- "The execute engine is free, the artifacts are not": subagent-per-task engines are sanctioned in execute as long as the artifact invariants hold and the merge review remains the attested one.
- The **prose-tier detector** in the review gate makes the third-party-skill failure mode loud: a plan mentions "Tier N" but declares no `tier:` line, so all tier-keyed gates are unarmed (found live on #651).
- **"Merge leaves no residue"** in `commits.md`: delete the branch, `git worktree remove`/`prune`.
- The dispatchable **cleanup-branches workflow** (patch-identity-based, dry-run default, open-PR protection), in the repo and in the template.

Details: SP60, #651

## v2.3.0 — Downstream backflow from the DATEV fork · 2026-08-07

**Why.** The four generalizable contributions from the private DATEV fork, taken over by patch handoff (the fork may not open PRs).

**What changes.**
- **Copier render cache in the tests.** Each answer set renders once per session; each test gets its copy. The full suite drops from ~4.5 min to ~1.5 min.
- **Gate preflight before the review bundle.** Red gates do not produce a review-ready bundle; `--skip-preflight` is the deliberate way out.
- **Bounded delta re-reviews.** `--since` with full-artifact binding, carried-over prior findings and Tier-3 rejection.
- **Advisory finding ratchet.** `gate=judgement|possible|<rule>` on FINDING lines; `possible` marks automation candidates as a Note, never blocking.

Deliberately NOT taken over: model routing, CODEOWNERS hardening, mandatory SBOM, platform pinning (fork-local, congruent with the Lean pass) and the decision-adoption module (parked until usage evidence exists; the intent axis already carries the light version).

Details: SP59

## v2.2.0 — Plans have one home; license changes to Apache-2.0 · 2026-08-07

**Why.** An observation in the reference project: topic-triggered third-party skills (Superpowers brainstorming/planning) with their own file conventions can silently bypass duties that depend on artifact presence. A plan that never lands in `.process-work/plans/` triggers neither clarification nor review presence.

**What changes.**
- `journal-state-plans.md` fixes "Plans have exactly one home": skills help *within* phases, the artifact has exactly one home.
- The review gate gets the **unhomed-plan detector**. A `tier: 2+` declaration outside the sanctioned homes (`.process-work/`, `specs/`, `docs/process/`, harness directories) is a hard failure. Archives count as history; Tier 0/1 and fenced quotes stay out.
- **Spec-before-plan** in the speckit gate: an active Tier-2+ plan references its `specs/` directory or carries a reasoned `spec-waived:` line. Skipping the Spec Kit interrogation is a documented decision, never a silent behavior.
- License change (2026-08-07, after v2.1.0): from the Prosperity Public License 3.0.0 (non-commercial) to **Apache-2.0**. The core is deliberately open (open-core strategy: future commercial add-on components remain separate works).
- The MIT attribution for the two templates derived from GitHub Spec Kit is caught up (`THIRD-PARTY-NOTICES.md`, also rendered in adopter repos; provenance comments in the files).

Details: SP58

## v2.1.0 — Reference backflow: four process lessons and two ADR-gate fixes · 2026-08-07

**Why.** Four process lessons from live operation of the reference project that the generic core demonstrably still lacked after adoption. Two brownfield defects in the decision-records gate, uncovered by the ADR-corpus adoption in the reference project.

**What changes.**
- **Rule 1 sharpened.** Subagent summaries are `[assumption]` until spot-checked. The stop word "source?" means tool proof or retraction.
- **Review-round cap in the workflow.** After two unsuccessful review→fix rounds, back to planning. This is the review counterpart to the two-attempts Rule 6.
- **Bookkeeping discipline in `commits.md`.** Journal, plan and state travel in the work commit, no `record` chains. Evidence without an SSOT goes into the issue comment.
- **Anchor-budget check in the doc-drift gate.** Anchor > 200 lines gives a Note, never a Fail. It is the mechanical guard for the "does it drift on a refactor?" discriminator.
- **Status enum extended** by `Rejected` (a proposal that never applied) and `Deprecated` (applied once, now discouraged). Otherwise a dead proposal would stay `proposed` forever.
- **Seed record renumbered** from `adr-0001` to `adr-0000`, so an existing corpus that starts at 0001 can move in without collision.

Details: SP57

## v2.0.0 — Lean standard: refactoring onto GitHub + Spec Kit + pre-commit + dev-process kernel · 2026-08-06

**What changes.**
- The large refactoring (SP56, lean-standard) moves the process onto the standard stack GitHub + Spec Kit + pre-commit + dev-process kernel, after an independent design review (report: `.process-work/reviews/2026-08-06-speckit-hybrid-design-review.md`).
- Removed: the GitLab CI adapter, parity, `attention.py`/`who_is_working.py` (the GitHub UI takes over), `story_order` and the work-log axis of the registry, the custom hook installer, the artifact-v1 certificate ritual. Telemetry now runs on the three target KPIs only (convergence, cost, CFR). Profiles and toggles give way to the standard setup with a single `regulated` switch. contract-first and contracts-drift are merged into `contracts`.
- Rebuilt: feature-registry is now the feature inventory (capability → acceptance → test, hermetic). The hooks run on the pre-commit framework. github-master is registry-free (snapshot by issue number, DoR-at-rest, board consistency). Review is reduced to one attestation with an opt-in diff digest (verified instead of ritual).
- Built: the `speckit` module as the standard specification path — constitution pointer with gate guard, EARS/test-obligation overrides, command wrapper with kernel duties, clarification gate over `specs/`, `publish_and_prune` merge ritual with verified publish + SC accounting and flow-forward degradation.
- The change of product frame is documented in the README, and the exit scenario (freeze the pin) is recorded.
- Also the token-lean pass (`process_context.py`, prime diet, analyze/converge only for Tier 3).
- Also the Windows path fix: no more `|` in template paths, the OS smoke matrix is green again.
- **Breaking**: module keys and the install dialog have changed.
- SP55 (spec-deepening) deepens the specification phase with borrowings from GitHub Spec Kit, schema-preserving (analysis: `docs/analysis/2026-08-06-speckit-comparison.md`):
  - `[NEEDS CLARIFICATION: …]` marker convention in brainstorm instead of silent assumptions.
  - `design-template.md` as a core doc scaffold (intent, constraints, touchpoints, numbered EARS ACs, alternatives, open questions, Tier 3 threat question).
  - The review checklist gains "Specification quality" (testable criteria, honestly resolved questions, what/how separation, DoR-R2 twins).
  - Fifth **core gate** (`check_clarification.py`): an unresolved marker in an *active plan* is a hard failure (the plan presupposes an approved design), in the active design only a note (mid-flight stays green), the archive is history. A fenced block counts as a quotation, as in the review gate.

**Update.** Existing adopters migrate via `copier update` with an explicit `modules` dict (BOOTSTRAP, "Later").

Details: SP55, SP56

## v1.37.0 — Cross-platform hardening: `git` + `uv` as runtime contract · 2026-07-10

**What changes.**
- `git` + `uv` are the uniform runtime contract on Linux, macOS and Windows.
- The PEP-723 gate runner needs no system-wide Python and no PyYAML.
- Hook installation, hook logic and issue body generation exist as portable Python implementations behind compatible shell launchers.
- Claude, Copilot and AGENTS.md can be combined independently.
- New: OS smoke matrix.
- Manifest values are validated fail-closed.
- The release tag must match the project version.

Details: SP54

## v1.36.0 — Methodology fitness check: EARS pattern catalog and spike path · 2026-07-10

**Why.** The principles check of the chain brainstorm→EARS→plan showed two gaps.

**What changes.**
- The **EARS pattern catalog** is in the DoR doc: all five forms (ubiquitous/event/state/unwanted/optional), with unwanted behaviour as the natural form of the negative cases that R2 demands.
- The **spike path** in `workflow.md` covers open-ended work: timeboxed, the output is knowledge (journal/design/decision record), never product code. A follow-up feature runs through the normal cycle, the prototype is not promoted. Stopping at the timebox is a success.

Details: SP53

## v1.35.1 — Diverse audit of v1.35.0: four new angles, fixes · 2026-07-10

**What changes.** SP52 is a diverse audit of v1.35.0 from four deliberately new angles:
- Pragmatist/economics: verdict "process with unusually little theater", about 5.4k tokens of reading tax per session, gates 0.2–0.8 s, over-engineering candidates acquitted.
- Multi-harness degradation: 9 render combinations.
- Lifecycle: upgrades v1.13.0→HEAD conflict-free and byte-identical, 10x growth under 0.9 s.
- Technical writer over the SP48–51 prose.

Fixed:
- The Copilot anchor gets the route to workflow/commits.
- BOOTSTRAP "Later" without `--skip` (stale kernel after upgrade reproduced) and a hook reinstall note.
- `trace` without bare-digit noise (#7 matched 68/68 plans).
- The bundle has a `--plan` filter and a hard unknown-flag error.
- Soft note for non-archived Tier 2+ plans.
- doc-drift scans the Copilot instructions file.
- `gate_runner` names the hand-edit cause.
- No-CI DoR is satisfiable (hooks as authority).
- Quick questions with a single owner in `workflow.md`.
- Retention honesty.
- R2 owns the four acceptance cases.
- About 15 writer precision fixes.

Report: `.process-work/reviews/2026-07-10-sp52-diverse-audit.md`.

Details: SP52

## v1.35.0 — State-of-the-art comparison: six gaps closed

**Why.** The research (DORA, Diátaxis/arc42, supply chain, diagrams-as-code, AI guardrails) showed six gaps.

**What changes.**
- `testing.md` as a core doc: suite shape as a pyramid heuristic, property-based testing, regression pins, mutation testing on critical logic, honest coverage ceiling (trend instead of threshold gate). Wired in via rule 5 and the review checklist.
- `releases.md` as a core doc: SemVer, curated changelog, tag ritual with the version-triad invariant. Wired in via `commits.md`.
- Threat question for Tier 3 in brainstorm and review checklist ("What could an attacker do with this change?" — assets/inputs/trust boundaries).
- Diagrams-as-code convention (Mermaid in Markdown, diffable in the PR; the gate still parses no diagrams) in the arch-docs module doc and the overview scaffold.
- Platform hygiene in the onboarding DoR (secret scanning + push protection, Dependabot/Renovate), honestly framed as network services, not a hermetic gate.
- Branch lifetime "days, not weeks" in `commits.md` (small-batch finding behind trunk-based).

Details: SP51

## v1.34.1 — Deep audit: one blocker closed, SP49 regression fixed · 2026-07-10

**What changes.** SP50 is a deep audit of the cleaned-up state, from four independent angles with an execution mandate: adversarial, coherence, fresh adopter, robustness.
- 1 blocker closed: fence tracking is length-aware (quoted waivers in nested fences cleared the review/issue gate).
- SP49 regression fixed: only real issue refs count as clearing work-ids; the ref grammar moved to `check_review` (one owner).
- OSError diagnostics instead of tracebacks.
- security-floor with a regex backtracking budget and a zero-in-scope note.
- `gate_runner` with a gate timeout and bytecode-free.
- The last `adr_exists`/`_unfenced` copies are consolidated.
- `gh_board` argument hygiene.
- BOOTSTRAP update recipe for HEAD installs.
- `start-here` order and `git init -b main`.
- Commit traceability convention.

**Effect.** Adopter verdict: a solo dev reaches a green gate run and the first reviewed change without help.

Report: `.process-work/reviews/2026-07-10-sp50-deep-audit.md`.

Details: SP50

## v1.34.0 — KISS cleanup: one owner per behavior

**What changes.** SP49 cleans up on the basis of three parallel deep sweeps (dead code, duplicates, docs vs. code).

One owner per behavior:
- `check_review` owns the plan-field grammar and `_unfenced` (`check_issues`/`trace` import them). The issue regex is unified, cross-repo refs now also clear the review gate.
- `check_decisions` owns `adr_exists` (replaces 3 divergent copies).
- The review bundle imports the kernel block extraction (second block → honestly unavailable instead of silently the first).
- `gh_json` has one owner in the github-issues module.
- Non-importable twins (sbom/security-floor git helpers, EARS/epic heuristic) are pinned by a template test.

Functional:
- The sbom example policy no-opped on root manifests (bare+`**/` pairs).
- Dead manifest globs without a parser removed.
- `sbom` was missing from all three adapter module lists (test pins against `copier.yml`).
- `gh_board --push` no-op stub removed.
- github-master reports an empty mirror as advisory instead of silently OK.
- The `trace` FINDING matcher requires `key=value`.

Plus 12 doc coherence fixes ("one tier weaker" struck, DoR/DoD deviation channels separated, Copilot review prompt carries the grammar, among others).

Details: SP49

## v1.33.0 — Telemetry honesty: project individuality as a binding ceiling

**What changes.** SP48 documents the individuality of projects as a binding ceiling:
- Numbers apply only within a project against its own baseline (trends, ratios, catch/escape events as the most robust class).
- No cross-project benchmarking.
- Cockpit thresholds are starting values for recalibration.
- Goodhart/self-grading caveat.
- The module doc section "honest ceiling", the cockpit docstring and the README carry this.
- Module doc and cockpit are pinned by a template test.

Details: SP48

## v1.32.1 — Arc review of the depth arc: four defects in the bundle tool closed · 2026-07-10

**What changes.** An arc review of the depth arc with two independent reviewers.
- Four executable defects in the bundle tool closed: fence corruption on Markdown diffs, non-UTF-8 crash, IndexError on a missing option value, subdir invocation lost root sources.
- The grammar claim is honestly limited to the REVIEW half; the FINDING tokens are pinned to `check_issues` by a template test.
- The adr resolution sees raw rules, deviation counts only as a real heading, the dor slot has an exact key set.
- Doc coherence: conditional arch-onboarding reference, hard-path clause in github-issues.

## v1.32.0 — Depth II and III: architecture boundaries as floor rules, review bundle

**What changes.**
- SP46 (depth II — architecture boundaries as floor rules): there is no 14th module, the existing owner is used. security-floor can already do rules scoped by `applies_to`. New: optional `adr` field per rule (dangling links are a hard failure), example architecture rule, module doc section with an honest ceiling (regex floor, not an architecture review), ratchet trigger and arch-onboarding cross-reference.
- SP47 (depth III — review bundle as a portable reviewer interface): `make_review_bundle.py` (core) builds the one self-contained document from kernel, checklist, product frame, plans, diff and REVIEW grammar, which is imported directly from `check_review`. The FINDING tokens are pinned to `check_issues` by a template test. Dispatch recipes per harness are in verification-independence, `/review` points to the tool.

Details: SP46, SP47

## v1.31.0 — Depth I: DoR as a gate

**What changes.** SP45 makes the Definition of Ready a gate.
- `gh_sync` derives the ready facts from the live issue (typed/EARS/`## Deviations` body note as the named escape) and stores them as the `dor` slot in the snapshot.
- The hermetic github-master gate fails hard when an in-progress story links a non-ready issue without a deviation. Proposed has not started yet, done is the review gate's matter.
- An old snapshot degrades honestly to the re-sync note.

Details: SP45

## v1.30.1 — Merge-gate review of the v1.26–v1.30 arc · 2026-07-10

**What changes.** Merge-gate review of the v1.26–v1.30 arc, two independent reviewers.
- Blocker in the branch-protection script closed: an existing rule is never overwritten again (GET-404 ambiguity).
- The kernel gate enforces exactly one block and rejects an empty canon.
- `trace` precision: no bare-number grep, empty query refused.
- The ratchet is the single owner with all 13 modules.
- README/update-semantics coherence.

## v1.30.0 — Traceability as a tool: `trace.py`

**What changes.** SP44 delivers `trace.py`: the whole story of a unit of work in one command.
- Sources: story, issue (snapshot offline first, then `gh`, otherwise only the ref), active/archived plans, commits, parsed `REVIEW work=` attestations, reports including FINDINGs.
- Read-only, core.
- Unreachable sources are named instead of silently skipped.

Details: SP44

## v1.29.0 — Quick wins "reliable + readable": `setup_branch_protection.sh`

**What changes.** SP43:
- `setup_branch_protection.sh` is the one step that turns "gate runs" into "gate blocks", as an idempotent one-liner (non-destructive, honest failure modes for private repo/free plan).
- The Actions job id is aligned from `gates` to `process-gates`, so that the documented required-check context can be met at all.
- The SP history is moved from the README into this CHANGELOG.

Details: SP43

## v1.28.0 — Profiles instead of 13 module booleans, hardening ratchet

**What changes.** SP42 (meta-review "reach before depth" for solo devs/small teams):
- **Profiles** instead of 13 module booleans: one `profile` question (minimal/solo/team/custom) derives the module default; explicit `modules` still overrides.
- The **hardening ratchet** in start-here: switch a module on when its trigger occurs — first persistence → security_floor, second surface → parity, and so on. Loosening is a documented process decision.

Details: SP42

## v1.27.0 — Kernel survives compaction

**What changes.** SP41:
- A self-healing directive *inside* the kernel block: on resume/compaction, re-read kernel and rules. It is byte-identical in all four copies and therefore cannot be removed past the kernel gate.
- Phase re-hydration in `/execute`, `/review`, `/prime`.
- Honest limit and per-harness reality documented in start-here — a gate does not see the live context.

Details: SP41

## v1.26.0 — Kernel integrity as the fourth core gate: `check_kernel.py`

**Why.** A derived process made visible the gap "rules forgotten because ungated".

**What changes.** The always-loaded rule block must be byte-identical to `kernel.md` in every present anchor.

**Effect.** A silently deleted or changed rule blocks the merge.

Details: SP40

## v1.25.0 — 4-perspective functional audit: sbom gate hardened

**What changes.** SP39 (4-perspective functional audit):
- sbom gate hardened: SPDX `OR`/`AND` evaluation, only the root component is exempt, multi-license conjunction, exact coverage names, no doc-drift red run on a fresh render.
- `attention` counts only existing tests.
- DoR/DoD and tier route coherence.
- `ARCHITECTURE-OVERVIEW.md` is `.jinja`.
- BOOTSTRAP `github_master` key.
- Internal sprint refs removed from adopter code.

Details: SP39

## v1.24.0 — Binding Definition of Ready & Done

**What changes.** SP38:
- The binding **Definition of Ready & Done** as the core doc `definition-of-ready-and-done.md`: per unit of work, enforcement delegated to existing mechanisms, living checklists.
- The name collision with the project onboarding maturity in `start-here.md` is resolved.
- Hooked into brainstorm/review, rule 7 and the review checklist.
- Consolidation of backport patch 0013.

Details: SP38

## v1.23.0 — Backport batch 2: coordination dashboards

**What changes.** SP37 (backport batch 2):
- Read-only coordination dashboards under `github-issues`: `who_is_working.py` (concurrency preflight) and `attention.py` (where a human should look, including issue hygiene).
- Parallel-agents workflow section.
- The label-mutating lifecycle tools and the `status:hold`/`awaiting-ack` overlays are deliberately left out.

Details: SP37, #22

## v1.22.0 — Backport batch 1: pre-push checks pushed commits, `sbom` module

**What changes.** SP36 (backport batch 1 from the parallel process branch):
- pre-push checks the **pushed commits** instead of the working tree (throwaway worktree).
- New opt-in **`sbom`** module with CycloneDX license attestation.
- feature-registry advisory for under-granular acceptance.

Details: SP36

## v0.1.0 – v1.21.0 — Sub-projects SP1 to SP35 · 2026-07-01 – 2026-07-07

**What changes.** SP1 to SP35 shipped by `v1.21.0`:
- SP1 (Foundation).
- SP2 (architecture onboarding).
- SP3 (feature-registry, github-issues, contracts-drift).
- SP4 (git-hooks, contract-first, parity, security-floor).
- Capstone (command-adapters, `v1.0.0`): the full command set of the reference project, harness-native.
- SP7 (ci-adapters): GitLab CI and install fallbacks.
- SP8 (english-canon): English canon and honest economics.
- SP9 (audit-fixes): false greens closed, failure modes speak.
- SP10 (telemetry): GRADE trace and KPI cockpit, efficiency measurable.
- SP11: re-audit and public readiness.
- SP12 (verification-independence): verification independent, tier-graded.
- SP13 (anchor-guidance).
- SP14 (junior-legibility): review checklist, tier recognition.
- SP15 (arch-docs): arc42/C4-lite architecture documentation module.
- SP16 (review-breadth): performance/observability dimensions.
- SP17 (parallel-friction): journal sharding, parallel-efforts docs.
- SP18 (decision-records): typed decision record and core integrity gate.
- SP19 (review-enforcement): review independence as a gated attestation.
- SP20 (issue-centricity): issue-before-code for Tier 3+, sharpened claim discipline.
- SP21 (dependency-sequencing): `blocked_by`, cycle gate and ready-order tool.
- SP22 (github-master): issues as SSOT via a hermetic snapshot gate and sync.
- SP23 (sub-issues): `parent` decomposition, cycle/drift gate, hierarchy view.
- SP24 (project-board): hermetic column consistency gate and board automation.
- SP25 (github-master honesty pass): freshness disclosure and honest doc fixes.
- SP26: rule-5 consolidation — increment-vs-rewrite decision and gate refactor.
- SP27 (story-lifecycle-closure): done hard-requires an issue, DoR/DoD view, discovered-work inbox.
- SP28 (audit-hardening): six persona audits across two models — two live bugs fixed, consensus findings cleared, verified branches regression-secured.
- SP29 (tier-model): the scale collapsed from 0–4 to zero-based **0–3**. Tier 0 "direct commit", which was effectively fictitious under PR/merge duty, is folded into Tier 1; every remaining boundary carries weight; gate thresholds and anchor/docs are remapped.
- SP30 (decision-flow-wiring): decision records are hooked into the phases — brainstorm reads them as constraints, plan names its decision context, execute stops on a discovered fundamental decision, the review checklist asks about a missing, contradicted or silently obsolete record.
- SP31 (product-frame): `PRODUCT.md` as a **core** artifact — product frame with goals/non-goals/constraints, created in the init dialog, read by all phases as a direction constraint, always-active gate: missing is hard, not-onboarded an honest note, placeholder-after-onboarding and dead refs hard.
- SP32 (review-visibility): audits/reviews including prompt, verdict and findings as a report artifact and GitHub issue — `FINDING` grammar, `publish_review.sh` with campaign bundling under a parent issue, hermetic binding (unpublished without waiver hard, follow-up finding without issue hard, split campaign hard). Discovered work in the correct form: `finding`/`bug` templates with EARS ACs and an origin section, back-link and comment on the originating item as a convention.
- SP33 (gate-hardening from a 4-session audit): 8 reproduced gate defects closed — tier range validation, report header split at every level, shared fence/bullet discipline for REVIEW/GRADE, decisions section parser, github-master fail-clean, campaign ref normalization, symbol word boundary, code_roots scalar. Plus the patch `v1.20.1` from the SP33 review: Unicode digit crash in the tier check, header split on every heading style, honest symbol boundary.
- SP34 (flow-closure): plan archiving as a named merge step, baseline commit bypass, tracker-less waiver for done story and follow-up finding, neutral `kernel.md`, reviewer grammar in `/review`, sharpened Tier 1/2 boundary and Tier 0-1 as a self-check band.
- SP35 (economics/discoverability): the anchor lists active module docs, `/quick` carries its own steps, `/prime` reads inbox, which-artifact-when router, multi-agent SSOT honesty, mid-size trap named.

Details: SP1–SP35
