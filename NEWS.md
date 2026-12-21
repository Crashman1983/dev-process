# What is new in dev-process

For anyone who wants to know what a new version brings without knowing the
technical details. A few sentences per version: what changes for a project
that uses the template, and what it gains from that. The full technical
details are in the [CHANGELOG](CHANGELOG.md).

Deutsche Fassung: [NEWS-DE.md](NEWS-DE.md).

## v2.142.0 — Run identity: every run has its own id, every change to a branch's slot checks it

A rebuild with no new function. Every run now gets its own id when it starts, and every change to a branch's run record counts only if that id still matches, under one lock in one fixed order. This closes four proven races: a run could be stopped, unlinked, overwritten or moved on by another run's report. A queued start no longer overwrites an ended run whose report is blocked or failed; it waits until the steward releases the branch. It is on by default because it fixes bugs.

Known limits: packet binding and the remote repair check were cut at the plan cap and roll again, and the planned cleanup pieces were cut at code review, so cleanup behaves as before. The CHANGELOG lists them.

## v2.141.0 — Decide by rule: five shadow measures go, the red-test field stays a field

There were no 14-day data windows to decide on, so the owner decided by rule: what is unproven stays off and opt-in, and no protection is weakened. Five shadow measures that fed no open decision are removed, which makes the report shorter and the code smaller. A blocker still names a red test or gives a reason, with no hard rule. Nothing that gates, holds or stops changes.

Known limits: content-driven gates (#369) were planned again and cut at the plan cap; they stay open. The CHANGELOG lists what rolled again.

## v2.140.0 — Close the chain: a cold start that starts itself, a plan block that queues its own fix, Codex continues its session

Three places where the automated pipeline still waited for a person can now run on their own, each switched on one at a time per project. A due cold start that nobody answers starts itself after its veto window, and the board shows when and how to veto it. A plan review that blocks in round 1 queues one plan fix, which must pass a new review of the same plan. A Codex execute continues the plan author's session instead of starting cold, and only when the session is proven. A veto and a stop still win everywhere.

Known limits: the narrowed train search and the conflict repairs were moved to a later release, and with the shipped models Codex continues only at Tier 2. The CHANGELOG lists them.

## v2.139.0 — Gates and evidence: a tier floor from the touched paths, cleaner merges of main

A project can now have the review gate demand a minimum tier from the paths a change touches: gate code and paths the project lists need the tier they warrant, and a plan below it is refused unless it says why. `finish` can merge instead of stopping when a rebase conflicts but a merge is clean, and a clean merge of main no longer costs a new UI before/after pair. The quarantine also accepts `uv run python -m pytest`. Each is switched on one at a time per project.

Known limits: content-scoped gates, receipt binding to the environment, the `via=` token, the work-id grouping and the remote pin check were moved to a later release. The CHANGELOG lists them.

## v2.138.0 — Codex complete: the steward's choice travels, Codex approves in writable phases

When the steward picks a harness, model or effort for a piece of work, that pick can now travel with the work through every later phase instead of being lost at the next hand-over, and a single start can override the model or effort of a phase. A supervised Codex worker in a writable phase can approve its own actions through the CLI's automatic review. Both are switched on one at a time per project.

Known limits: continuing a Codex session, the exit-code report and packet binding were moved to a later release; the class is not carried, and a few hand-overs start fresh as before. The CHANGELOG lists them.

## v2.137.0 — One runner: every phase starts through one launch seam

Every model session now starts through one place in the dispatcher, and the record names which launcher started it. A project can pick per phase how a session starts, add its own launcher by configuration, and run a Codex cell under the supervisor by name. Codex runs show their activity from every output stream, and an opt-in isolation keeps the user's own Codex configuration out of a phase while carrying the project's effort. Also opt-in: after a passed plan review, the execute can continue the plan author's Claude session instead of starting fresh, and the outcome is logged for comparison.

Known limits: continue covers Claude only; Codex and Antigravity start fresh, and the fix after a blocked code review always starts fresh. The harness carry across hand-overs, packet binding, the Codex approval selection and the exit-code report were rolled to the next release; the rule for the blocker field waits for its first data window.

## v2.136.0 — Prove or remove: every mechanism shows its catch and its cost

A new read-only report lists every gate, check, flag, required record and review rule of the process with what it caught, what it cost, and which writer is still missing where there is no data, so mechanisms can be kept or removed on numbers instead of memory. Four items from the previous release are now available, each switched on one at a time per project: a quarantine for known flaky tests on a branch push, a controller lease, a visible one-command cold start for an unanswered question, and an automatic repair after a blocked supervised review. Reviews can require a second model family for gate code and a minimum reviewer, and a blocker now names a red test or says why there is none.

Known limits: the continuous worker, a local runner per phase, the Codex package lifecycle and the red-only train retry were moved to the next release by the owner; several smaller items were rolled under the cut rule and are listed in the CHANGELOG. The blocker field is enforced where the report is written, not later at attestation.

## v2.135.0 — Autopilot: every state has a next step, checks run once

The dispatcher can now carry approved work further on its own: every state it reaches either moves on, waits on purpose, or shows a hold with a reason on the Tower board, so nothing ends silently. Each new step is opt-in and switched on one at a time per project: a dwell limit per state, an automatic repair after a red train drop, publication of a sandboxed execute by the controller, an adaptive train size, receipts that later stations read instead of re-running the same tests, and an umbrella that closes only after a fresh integration run. Plans and fixes are checked at the source: a fix that drops an acceptance criterion or an acceptance test that already passes on the base is flagged before review. No route reads more than before; review routes carry up to 32 extra words for the plan-quality notes.

Known limits: flake quarantine, the attest exception for an unavailable reviewer, the controller lease and the cold start were moved to the next release; the budget and the next package are shown, not acted on; the repair acts only on a red train drop and holds in every other case.

## v2.134.0 — Structural rebuild: one source per rule, fewer words

Each process rule now lives in one place and reaches every tool the same way, and each phase asks a few concrete questions instead of long directions. Almost every route hands the model fewer words to read than before; the gains are modest, a few percent on code review and about a tenth on plan review. Reviews ask the reviewer to weigh each blocker against the strongest evidence that it does not hold. The supervised Codex and Antigravity review keeps exactly the previous release's input, because every measured new wording made that review worse in some way. A refute now has to come from a separate refuter, so a gate-code review that was already running under the previous release needs a fresh refute round before it can pass.

Known limits: the review return, its stop field and a fresh second checker were built and then dropped before release. The weighing sentence is not measured on the routes that carry it, and the first-solution study could not tell the releases apart.

## v2.133.1 — Guarded review push

When the dispatcher publishes a passed review, a stop or owner veto that is already there now prevents the push, and success is reported only once the exact reviewed attestation is on the server. A stopped run no longer leaves a review row behind.

Known limits: a push already running is not called back, and a worker whose own push got stuck is still pushed by hand.

## v2.133.0 — Clearer instructions for first solutions

The process now tells models which result to show instead of how to work, on every route and without dropping a protection. Reviews check the route and tier first, then effects and counterexamples. Fix rounds compare what changed before and after the repair. Invariant decisions come with a worked example of reuse. UI work states its intended hierarchy, and the implementer looks at the render early.

Known limits: the new wording ships without a measured proof of effect. The critical-hold gap after a squash (R9) and the fix for clearing a standing block (#551) were cut from this release and come later, as do JSON reviews and remote workers.

## v2.132.0 — Real world: a tighter critical hold, measured review independence, counted lanes and nightlies

A critical story can no longer slip past the owner through an earlier lowered draft, a missing review or a deleted plan; when in doubt the process holds and asks. The process now measures whether a review really came from a second model family, how long the train takes and what the nightly full suite catches, the basis for faster trains with test selection next. When the second model family is unavailable, one command records the reason and starts the review with the same family instead of leaving the work stuck. The extra third plan review for large stories is gone by default.

Known limitations: fully automatic single-family reviews, remote workers and structured review output come in the next release.

## v2.131.1 — A later plan-review round no longer lowers a critical risk unconfirmed

When one plan-review round saw a plan as critical and a later round as low, the critical hold let it through without the owner's confirmation. Now the highest risk any round saw counts, and lowering it needs the owner's confirmation again. The doc-drift gate no longer turns red over the optional product-evidence file.

## v2.131.0 — Truth: passive measurement, strict forms in shadow, and a hold for critical stories

This is the first release of the five-step roadmap. From the update on, the process measures itself and the product with fixed definitions. It counts refusals at attest, owner effort, shipped defects with their severity, review yield and test waste. The first 25 product issues after the update form the frozen baseline that later releases are compared against. A plan now declares its risk. A critical story reaches main only after the owner has confirmed two or three concrete examples of what it must do. Older plans are not affected. New plans and review reports are written through forms. The strict form check runs in shadow first, records what it would refuse and refuses nothing yet. A weekly product report asks the owner for a verdict on up to five landed features. Locking the tower now clears all numbers at once.

Known limitations: gate-log changes and real device runs come in v2.132. Targets drawn from one project's data stay hypotheses for that project.

## v2.130.0 — Status from facts, resume after an owner answer, and form helpers for review reports

A branch that has landed now frees its work slot by itself, even after it was deleted on origin; the WIP check says why a branch still counts. A `blocked` report that newer facts have overtaken shows in the tower as stale, with its age and who acts, but the hold stays in force until it is lifted. A `blocked` report must now carry a class and a note. Once the owner answers a question that a local session waited on and that session has ended, the controller starts the same phase again on its own. For review reports, `form.py` fills and replaces evidence rows, writes reasoned skip records and qualifies plan references; every attest refusal names the command that fixes it, and `attest.py --dry-run` checks a report before the commit. Gate events record the first meaningful failure line instead of a pytest header. Known limitations: hand-written new reports and plans are not refused yet (that comes in v2.131), and the resume after an answer works only for local sessions.

## v2.129.0 — Owner questions with a veto window, stacked branches that keep their review, docs conflicts without a new review, D8 by plan, and fairer train blame

A question for the owner whose answer can be reversed later no longer stops the work. The session goes on with its recommendation, the tower lists what was decided that way, and within a veto window (24 hours by default) the owner can send the work back with their own words. Questions about releases, data, secrets, costs or deploy still wait for the owner. A branch stacked on another keeps its review when the other was rebased or squashed before landing, as long as the landed change is the same. A merge conflict resolved only in texts or images under `docs/` no longer costs the code review; projects that build or test their docs can opt out. The UI-evidence check no longer asks for evidence of an earlier, already merged phase of the same issue. A red merge train only blames a change that actually reaches the red test, and its log keeps the failure text. Known limitations: after the owner answers a question that waited, the session is not resumed automatically yet (v2.130), and a few rare stacked and train cases still need a rebase or a plan name in the REVIEW line.

## v2.128.0 — A controller transition table, review passes through origin, hold reasons, and an armed merge train

The autopilot's rules now sit in one table, and the tower and steward can read for each session which rule applies, who acts next and what is checked next. A start can be queued and returns at once instead of waiting for the gates. A review passed on another computer reaches the merge train through origin without anyone relaying it. Held work says why it is held and who acts, an infrastructure abort is retried once, and the tower raises an alarm when an ended phase has not moved for four hours. After its comparison week a project can arm the merge train: a reviewed branch is then merged automatically, one at a time, with all checks and without deploying. Migrations, data and secrets still wait for the owner, and so does deploy. Known limitation: on an armed project the four-hour alarm can also fire for a branch that was already merged.

## v2.127.0 — Checked forms, train comparisons, test selection, and time to production

The template writes acceptance criteria, evidence and review headers in a consistent format and can check them at commit. Projects can schedule autopilot and collect a week of records showing when the merge train would have departed. The comparison only records decisions, and automatic departures are planned for v2.128. Projects can enable selected tests for eligible manual departures now and schedule the full suite every night. A failed overnight run makes the next eligible departure run the whole suite. The tower shows how long work takes to reach production, where it waits, and which times are estimates.

## v2.126.0 — Umbrella packages, more focused reviews, and a process risk register

Projects can group related changes under one umbrella so each part has its own files and can land separately. After two qualifying blocks in a plan's first review phase, work can proceed to implementation with the usual code review and tests. An independent reviewer can focus on the fix after a passing Tier 2 review when the change is small and the merge tests pass at the fixed commit. The risk register brings accepted risks back into view when work touches the same files or the team prepares a deployment. Update the checkouts used for gates, the merge train and workers before recording new plan-review blocks. The analysis of moving heavy process artifacts out of the product repository is a document only. The move itself is for a later release.

## v2.125.0 — Live try-outs, a frontend lane, and remote scoped push checks

The owner can try a frontend change in the running preview, switch between before and now with a Git stash, and decide whether to keep it. Projects can enable a faster route for changes inside their declared frontend paths that leave the API, dependencies and sensitive code untouched. With the owner's live acceptance and one fast code review, the merge train runs the frontend checks, and the push to the main line runs them fresh again. The project still handles deployment. Projects can also send the scoped tests for a branch push to a supported remote test queue. If the remote run cannot deliver a result, the push says how to retry or run the checks locally.

## v2.124.0 — One report ledger for the merge train, live acceptance across integration merges, and supervised live previews

Projects that run the merge train from a separate copy can move it to a linked project folder so it sees the same holds and approvals as the main copy. When a project brings in changes from its main line and the screens and their evidence stay the same, the owner's earlier acceptance can still count. On Linux, a project can choose to have its preview watched and stopped automatically when time runs out. The local test check now sees updates to linked components that Git was told to ignore, so it can pick the right tests. Running the push check on another machine and reviewing work that builds on changes still waiting to merge are planned for later.

## v2.123.0 — A train that judges right: the base guard runs the base, and strict boarding from worker reports

When tests fail because the main line itself broke, for example after a date change or a machine upgrade, the merge train no longer blames a change that was waiting in line: before it blames anyone, it now really tests the main line, and if that is broken it stops and names the real cause. A change that reached the train only through a worker's report now needs a fresh code review of its own; an old or already merged review, a review still standing on "block", or a branch built on top of a held change keeps it waiting, with a message that says what to do. Two tests that failed now and then are fixed. Letting a train in its own copy of the project see the holds and approvals of the main copy did not settle in review and comes back in a later release with a simpler approach. No project has to do anything after the update.

## v2.122.0 — Test selection on trial, owner live acceptance as the usability verdict, a live preview module, and train and lane fixes

A project can now let the merge train try out running only the tests a change can reach: the train still runs every test, but it notes each time whether the shorter list would have caught every failure. Once that has held long enough, the owner can decide to switch it on and make trains faster. When the owner has looked at a screen change in a running instance and accepted it, that acceptance can now replace the separate usability round in the code review; a review that found the screen not usable still blocks. A new optional module describes how to start such a live check and writes the acceptance into the plan. A train no longer hides a review session that is waiting for help, and the test machine warns when its storage needs tidying. No project has to do anything after the update; the new trial and the live acceptance are switched on per project, each in its own commit.

## v2.121.0 — Remote lane foundations, review fixes for two works on one branch, and gate aborts that blame nobody

Test runs on a remote machine no longer hold up the start of other work, can be given a time limit on the remote machine, and say what to do when the machine is busy. When two pieces of work share one branch, each now gets its own review, and an old review can no longer vouch for screens it did not judge. When a check gives up because the test machine is busy, the train no longer blames the change that was waiting; it stops, and the next train can take the change again. Letting the train run only the tests a change touches was planned for this release but needs one more fix, so it comes in the next one. No project has to do anything after the update.

## v2.120.0 — A faster merge train: delta push to remote lanes, one testing config for train and push, and a new red test blames its author

This release makes the merge train faster. When tests run on a remote machine, the code is sent there in seconds instead of half a minute, because only the changes travel, and the remote machine no longer fills up with copies. A train started from an out-of-date copy of the project whose test settings differ now stops at once and says how to fix it, instead of running all tests a second time at the push. When a change adds a test that fails, the train removes that change right away, without a long search for the culprit. The train still runs all tests every time; letting it run only the tests a change touches comes in a later release. No project has to do anything after the update.

## v2.119.0 — Host load no longer blames a candidate, attest pushes reuse a passed run, and a UI change must be usable

When tests fail only because the machine was busy, the merge train no longer throws out a good change or blames anyone. It waits for a quiet moment, runs the tests once more and merges, or tries again with the next train. A push that only adds review notes or a sign-off after a passing run no longer runs the tests again, so it takes seconds and cannot fail because the machine is busy. A screen change now has to be usable, not only correct: the reviewer judges each screenshot as a first-time user would, and a screen judged not usable cannot be merged. The steward gives its own view and a proposed fix with every screen question, and the owner sees a before and after before anything departs from the agreed design. Screenshots can be made with realistic but invented data, so long names and full lists show up in review without any customer data. Each project re-checks its open screen changes once after the update.

## v2.118.0 — Every visible UI change in front of the owner, a remote lane ready for routed stages, and the old steward overlay retired

The owner now sees every UI change that is visible on screen. The tower's LAN view has a "Screens changed" section with before and after pictures: work in progress first, then merged changes by day. The steward sends one line a day when something changed, and the weekly digest links the same pictures. Changes with no visible difference stay out of the way. A UI change can no longer be merged without its screenshots or a stated reason, so each project declares once where its screens live. A remote test lane is now ready for single merge stages. A hung run ends as an abort, never as red. The host cleans up everything the tests left behind, and a failed clean-up shows as a warning, never as the result. The old steward notes file is no longer read; a project that still has it renames it. A project that skipped v2.117 does that release's steps first; they are repeated in the CHANGELOG entry.

## v2.117.0 — Steward on `/tower`, plain owner questions, faster red runs, a current tower view, cross-model reviews and remote lanes

This release bundles several improvements into one update. The steward role now starts with `/tower`, because Claude Code took the name `/steward` for its own command; a project with its own notes on the steward command moves one file, and running steward sessions are restarted with `/tower`. The steward settles technical questions from workers itself and asks the owner only about goals, look and feel, costs and risks, in plain language and with a visible draft whenever it is about a screen. A test that fails only sometimes no longer forces the whole test suite to run again: a project can let just the failed tests run once more, and the test stays recorded as a defect to fix. A run the machine stopped for lack of memory no longer counts against anyone, and a new tidy command clears leftover copies from temporary folders. The tower's overview now shows what is working and what waits on whom, seconds old instead of minutes. Reviews go to a different AI model family on their own, the review check wastes fewer rounds, and it now verifies that a second model family really read the work. A test run can move to a stronger computer, and its results still count.

## v2.114.3 — Review of v2.108–v2.114: updates keep what a project has

An independent review of the last ten releases found defects the tests no longer covered. Updating a project no longer deletes or freezes modules and adapters it already has, including a registered inventory gate — also with a plain `copier update`, which until now deleted the files of every optional module on each update. The review gate again checks that a named test exists, instead of accepting a helper call or a log line, and records only what it checked. The merge train tells a red suite from a missing one again for common shell and Python options, and several gates and the tower web view now refuse instead of letting things through when they cannot read their input.

## v2.114.2 — Preserve opt-in modules and `harnesses.antigravity` in `.copier-answers.yml`

Fixes a bug in `template/.copier-answers.yml.jinja` where `harnesses.antigravity` and the four opt-in modules introduced in `v2.113.0` (`sim_pool`, `tower_ui`, `optimization`, `inventories`) were omitted when writing `.copier-answers.yml`, causing `copier update` / `template_update.py` to drop opted-in files on updates; locked with a `copier.yml` parity test.

## v2.114.1 — Fix JavaScript syntax error in `tower_ui.py`

Fixes a bug where `_HTML_PAGE` in `scripts/process/tower_ui.py` expanded `split("\n")` into a literal newline inside the embedded JavaScript, causing browsers to abort script execution with a `SyntaxError` and render a blank page; locked with an automated `node --check` regression test.

## v2.114.0 — Antigravity CLI (`agy`) harness & Gemini 4 worker/review support

Antigravity CLI (`agy`) is now a first-class harness alongside Claude Code and Codex: choose `harness: antigravity` (or `claude+antigravity` to run both side by side in the same repo) to render `AGENTS.md` and all 11 native `.agents/skills/<name>/SKILL.md` slash commands, dispatch Gemini 4 workers (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`) via `dispatch.py --harness antigravity` and `docs/process/model-policy.antigravity.json`, and run cross-model reviews with Gemini out of the box.

## v2.113.1 — Operational guardrails restored in lean agent commands

Follow-up polish to `v2.111.0`'s command diet: restores a handful of compact, high-value operational reminders directly inside `/steward`, `/plan`, `/review`, and `/execute` (~12 net lines total) — including the `ui-check:` syntax block, untracked-draft worktree rule, `AskUserQuestion` batching, `FINDING` blocker fields, skip/refute placement, and subagent escalation criteria — keeping the commands concise without losing day-to-day safeguards.

## v2.113.0 — Leaner attestation, simplified train shell parser & opt-in specialized modules

Fourth and final wave of the `dev-process` simplification pass: replaces ~900 lines of custom `index.lock`/`commit-tree` git plumbing and multi-language AST/JSX skip lexers in `attest.py` and `attest_evidence.py` with native `git commit --only` and a concise test-existence check (also trimming ~1,330 lines of obsolete seam/lexer micro-tests), simplifies `train.py`'s shell-command parser, extracts a tiny `mandate.py` core reader, and moves four specialized toolsets (`sim_pool`, `tower_ui`, `optimization`, `inventories`) behind opt-in `copier.yml` modules so default installs ship ~4,300 fewer lines of unused scripts while keeping all core gates, reviews, and `process_kpis.py` intact.

## v2.112.0 — Shared process primitives, batched journal reads & technical-debt cleanup

Third wave of the `dev-process` simplification pass: consolidates cross-platform file locking, atomic JSON/text writes, and git worktree parsing into single owners in `scripts/process/process_git.py` (fixing Windows and thread-safety gaps in `_ChainLock` and `_TrainLock`), switches `dispatch._plan_states()` from N per-shard `git show` calls to a single cached `cat-file --batch`, drops unneeded `.jinja` suffixes from four static gate scripts, removes dead code and the retired `v2.77` `attest --archive` shim, and folds two fragmented test files into their owning suites.

## v2.111.0 — Lean agent commands, trimmed process docs & repository housekeeping

Second wave of the `dev-process` simplification pass: trims `/plan`, `/execute`, `/review`, and `/steward` by ~75 % into concise checklists that point to single-owner rules in `docs/process/`, tightens core process docs by ~650 lines without removing any contracts or section headings, consolidates `tests/test_core_docs.py`, archives pre-`v2.90` changelogs, and cleans 104 closed analysis files and stale `v2.69` overviews out of the template repository.

## v2.110.0 — Fast CI test harness, shared git/render caching & Spec Kit lint cleanup

First wave of the `dev-process` simplification pass: fixes six `F541` lint defects in `scripts/process/check_speckit.py` (now covered together with `sbom` in rendered-script linting) and overhauls the template repository's test harness with a cross-worker shared Copier/git cache, in-process validation and `worksteal` parallelism so subsequent cleanup waves verify in minutes instead of ~20–24 minutes.

## v2.109.0 — Component-based UI hygiene, `track_refs`, consumer blast radius & Tier-2-Light alignment

Frontend teams building single-owner component libraries and design-token systems can now opt into lightweight, deterministic diff checks via `docs/process/ui-hygiene.local.json` (zero output when absent): even on fast Tier 1 branches, `ui-check` flags newly added raw color literals outside token files, blocks unreviewed raw HTML sinks (`dangerouslySetInnerHTML`, `.innerHTML`, etc.), requires new shared primitives to be registered in your component catalog, and can require a Tier 2+ plan when shared primitives or tokens change, while `make_review_bundle.py` automatically reports static consumer blast-radius counts for modified primitives. Projects can also attach default design references per track via `track_refs` in `model-policy.local.json` (auto-merged for non-review workers, never for reviewers), Tier-2-Light plans using `skipped plan-review work=<id>-plan: tier-2-light, ...` now flow cleanly through `dispatch.py chain` without weakening Tier 3, `REPLAN … rebuild`, or gate-code guards, and Tier 0 vs Tier 1 is sharpened so any observable behavior change gets a test.

## v2.108.0 — Minimalist LAN frontend (`tower_ui.py`) and race-safe queue operations

You can now inspect a repository's active worktrees, worker progress (including inline plan and Spec Kit task checklists and on-demand log tails), `queue.json`, red gates and overlaps from a single minimalist web page reachable over your trusted private LAN via `uv run scripts/process/tower_ui.py` — pure Python stdlib with zero external dependencies and no CDN. It binds to loopback by default, stays read-only until unlocked with a startup or environment Bearer token (`$TOWER_UI_TOKEN`), protects LAN logs and live terminal snippets, and exposes only safe allowlisted `dispatch.py` operations (`drain`, `autopilot`, `say`, Codex `handoff`, non-`--force` `stop`, and the new race-safe `queue move` / `queue drop`).

## v2.107.0 — Partner-Steward profile, zero-LLM autopilot and lean worker transitions

The Steward now acts as your interactive partner for brainstorming ideas, slicing parcels and showing quick disposable frontend drafts (via short research and draft subagents so its context stays lean) while never implementing, reviewing or attesting repository code. Routine phase handoffs, completed Codex review handoffs, queue draining and safe host-only cleanup (`tidy.apply_host`) now run deterministically with zero LLM tokens through `dispatch.py autopilot --tidy`, so the pipeline keeps moving while you talk and the Steward wakes only on exceptions, crashes (`failed`) and real decisions. Small Tier 1 and Tier-2-Light parcels can run plan and execute warm in one session (`--phase build` / `--warm`) with Steward `--brief`/`--ref` context, post-review-block fixes automatically stay at reviewer model strength via the optional `fix` policy cell, and `REPLAN … rebuild` now enforces a fresh plan review automatically without deadlocking after tasks are ticked off.

## v2.106.0 — Host hygiene, simulator pool, quiet docs, parceling and re-review relief

Finished agent worktrees, dead tmux windows, orphaned test processes, stale merge-train branches, old logs and excess macOS simulators no longer pile up on developer and steward machines: dispatching automatically reaps clean merged worktrees, tidying removes old local branches, logs, bundles and inactive build caches safely, and macOS projects can reuse a fixed pool of simulators (`sim_pool.py`) over multi-slot lanes instead of creating a new simulator for every issue. Documentation-only edits now reliably skip redundant frontend and backend test runs across `test_select`, `finish` and the merge train (with a one-line `"inert": "default"` opt-in), and local gate caches survive path-skipped gates and branch pushes. Frontend and UI improvements are easier to keep small and low-tier through parcel guidance, Tier-2-Light, an unsealed `"iterating"` design-contract mode and quieter UI checks; meanwhile, splitting work across phased PRs, updating release notes or task checklists after review, or force-pushing a clean rebase no longer triggers unnecessary re-reviews.

## v2.105.0 — Parallel gates, faster merge train and honest telemetry

Local process checks now run in parallel and remember a clean passing commit so finishing and pushing no longer repeat the exact same checks twice, while still re-running whenever branch, push target, local configuration or local gate scripts change. A stack with a custom test selector now runs its selected tests instead of falling back to the full suite, and the merge train reuses its own staging worktree safely in place, guards against overlapping runs, reads journal history in batches and deletes merged remote branches together instead of one by one. Cost and context reports now measure honestly across Claude and OpenAI/Codex transcripts without double-counting cached or reasoning tokens, track context compactions and cache hit rates, support optional model pricing, and show real per-phase context budgets alongside review sizes and exceptions.

## v2.104.0 — Fewer review rounds, leaner bundles and bounded context

A review now stops after three blocking rounds until the owner decides how to continue, and a plan review can no longer jump to a later round without recording the earlier ones. Speculative objections about imaginary future changes no longer block a review. Review packages are noticeably smaller and more accurate: plan reviews only carry what a plan reviewer needs, companion specifications are included automatically, binary changes no longer double the diff, and missing fix notes are flagged before a re-review starts. Long-running sessions stay light as well: Codex sessions no longer load the core rules twice, the overview table hides old finished reports and oversized file lists unless asked, tidying safely removes stale branch state files, and stalled permission prompts are flagged after three minutes instead of ten.

## v2.103.0 — The train merges what is on origin; a full disk warns before it halts; a fold carries no work

The merge train no longer reports a merge conflict, or blames a worker, when its own copy of a branch is simply older than the one on the server. It takes the server's copy. A nearly full disk now gets a warning; the train stops only when less than 2 GB is left. Tidying the journal no longer makes the review check red for work merged long ago. A test that tries several lanes and finds one busy no longer turns every failed run into an "aborted" one, so a broken main line is recognised as broken again.

## v2.102.0 — One reader for Markdown headings; a release run that spares the disk

The checks now read Markdown headings the way a reader sees them, all with one rule. A line with only `##`, a code block closed by a line that carries extra text, or a code fence inside a comment no longer makes a check see a heading the document does not show. Where a file can be read two ways, the check says so and names the line, instead of guessing. The template's own release tool no longer fills the disk or loses half-written release notes when a run fails.

## v2.101.0 — One user goal across Web and native apps

A team can keep one story for a behaviour that people expect on several devices. The story can point to a different open issue on each device. A shared plan can cite each platform’s design rules separately. Review reporting also shows how often people judged the same change.

## v2.100.0 — Hardening behind an intact guard; four review rules; one rule for report membership

Hardening that cannot reopen a security boundary, because another guard stays in force, may now be reviewed at Tier 2 instead of the heaviest Tier 3. It needs a search of every path, two tests and no change at the boundary's only check. Reviews now open with what the change is for, report their process ideas without applying them, trace each new field to where it ends up, and file one follow-up issue per cause. A check Kenni had to copy is now part of the template, so Kenni's next update of that file needs no review.

## v2.99.0 — A retired story keeps its id; no green gate without git; one rule for review passes

A story whose content moved elsewhere can now stay as a tombstone: empty, pointing to where its content went. Old plans that name it keep working, and its number is never handed out again. If git cannot run on a machine, the checks now fail instead of quietly passing. The tool that records a review no longer writes approvals the check would reject later. A fresh branch no longer compares itself with an out-of-date copy of the main line, attest understands more of how plans and tests are actually written, and a minor old finding may stay a named leftover instead of becoming an issue.

## v2.98.0 — The train loses no hours to foreign causes

A full disk on the machine that runs the merge train no longer makes the train blame and drop an innocent piece of work after hours of searching; it stops at once and says the disk is full. The train's planning step no longer slows down with every old branch lying around, and a commit that only mentions another issue now gets a clear message saying how to fix it.

## v2.97.0 — Steering with limits: open work measured and held, lanes for heavy runs

The improvement loop now sees open work, not only merged work: how many issues are in progress at once, how long each has run and how much it keeps growing, and whether new issues outrun closed ones. The value reading finds long-running product epics it used to miss. A session's start load per harness is measured, and a dry run of a template update says which changes a project must take now; from this release every change in the notes is marked required, recommended or optional. A project can now set limits in its mandate: how many issues each track may have in progress (the steward then starts nothing in a full track), how large the share of pure process work may grow, and how often template updates are taken. Two heavy test runs on one machine no longer collide.

## v2.95.0 — A load abort is no finding about a passenger

When a test run stops because the machine is overloaded or a lane stays busy, the merge train no longer searches for a culprit among the queued works and drops an innocent one. It waits for the load to fall, runs once more, and only if that also stops does a fresh run of the main line decide. A test that hangs every time is still found and its work taken off the train. A project's own watchdog can report such an abort by writing one line to a file the train names.

## v2.94.0 — Less repetition in the run; measurements the tools write

A work no longer runs the full checks for a plan review, and `finish` saves one run. Checks that only matter at the merge now stop a work already in `finish` and in the train, not first at the push. Texts that asked for a new review after a clean rebase are corrected. Two Spec Kit steps that nothing required are optional. The tools now record, without any new line for an agent, what each phase of a work cost, how large a work was at its review, and which fixes may repair an earlier work's regression. The template is frozen for new rules until 8 December.

## v2.93.0 — Stable acceptance ids; a design GO only with full coverage

Every acceptance criterion now keeps its identifier for good: a deleted one is marked as retired instead of disappearing, and the check compares against where the branch started, so a criterion can no longer be renumbered by accident. A plan that cites a criterion of the product's list is no longer misread as having a criterion of its own. A design round now lists its screens, states, screen sizes and themes in one file, and a GO needs every criterion it shows to be covered by a design state or an owner decision with an ID. The check computes that table itself.

## v2.92.0 — One registry checker for template and project; tokens from Claude Code transcripts

A project's list of what the product can do (the feature registry) can now take its own shape: one folder per capability, tests per platform, a story status. The template checks it, so a project needs no checker of its own. Every acceptance criterion gets a stable identifier and can say whether it already works or is still a target, and on which platform. One command assigns the identifiers to an existing registry. The process can also now count how many tokens the Claude Code sessions of an issue used, across all of its phases.

## v2.91.0 — The train plans faster and says who stays behind

Before it leaves, the merge train works out which branches may board. In a large repository with hundreds of old branches, that took over a quarter of an hour. It now reads only what it needs and asks git far fewer questions: on a test repository with 600 branches, planning drops from 44 to 9 seconds, with the same result. Every train run also says, for each branch that stays behind, why. Before, only the separate planning view did.

## v2.90.0 — The train keeps what it checked

The merge train now remembers exactly which commits it checked when it started, and merges those. A fix that a worker pushes during the run waits for the next train, instead of confusing the search for the branch that broke the tests and getting the wrong branch blamed. If a worker stops their branch while the train is running, the train leaves it out before it pushes. The cockpit now also shows a branch that is held back even when a later note covers that up. Messages to running sessions are only typed when the input field can be read and is empty.

## v2.89.0 — A fast check per candidate before the train boards

A project can now name a check that takes seconds, and the merge train runs it on each waiting branch before the long combined test run. A branch that fails it twice stays behind with a note to its worker, instead of turning a fifty-minute run red. If the check fails on the main branch itself, or the machine cannot run it, nobody is held back. The cockpit counts how often the check ran, held a branch back or could not run.

## v2.88.0 — The train's red path, measured

When the merge train goes red, it now records what it spent on finding out why: each retry, base check and search step, with its time. For projects that name their pytest results, it also records which tests were red and whether they already existed before the change. The cockpit turns that into a number: in how many red trains running only the red tests could have saved time. The train itself runs exactly as before. The idea of running only the red tests waits for that number, because four planning rounds could not show that it would save anything.

## v2.87.0 — Less idle time and double work in the train

Four changes against waiting and duplicate runs. A small fix without a plan of its own now goes through the short flow instead of the full one, and still reaches the merge train. A session stuck at a permission question is reported within ten minutes instead of waiting for hours. A branch that no longer fits onto the main branch is told so before its last review, not after it in the train. And a train started with its own test command no longer runs the tests twice.

## v2.86.0 — Maintenance: nothing missing counts as passed

Eight small fixes, all in the same direction: a check that could not look no longer passes. A copy of the repository with cut-off history is told to fetch the rest instead of being waved through; a test the runner skips no longer counts as proof; numbers the cockpit cannot measure say "unknown" instead of zero; and a review round no longer picks up the findings of a neighbouring phase.

## v2.85.0 — A host that cannot run a stack

A computer that cannot run one part of a project's tests — a Mac without the backend's environment, say — can now push its branches without asking the owner to switch the tests off. The project marks, in a check that already sits on the main branch, which hosts cannot run that part; the push then names it as owed and runs the rest, and nothing counts as tested that was not. Merging still runs everything on a host that can. Every remaining way to skip a check now has to say why, and that reason is kept in the log.

## v2.84.0 — Images and notes without the software chain

Storing an image, a recording or a note no longer runs the project's test suite. The process checks still run, and only file types that cannot change behaviour, in places the main branch has marked for them, count as such; a build file or a setting is always tested. User-interface plans now answer a short list of questions: sizes, light and dark, states, the way in and back, extreme content, accessibility, and which of the project's UI rules they followed. The check makes sure the questions were answered, not how well; that stays the reviewer's and the owner's judgement. It starts by only observing and blocks once the owner switches it on.

## v2.83.0 — Gates by what a change contains

A project can now say once which parts of its repository are user interface, iOS, backend and so on, and tie its own checks to them. A check for the user interface then runs only when a change touches the user interface, and the output says plainly which checks did not run and why, instead of reporting them as passed. A branch cannot switch off its own check by redefining these parts. A small fix also stops the process from demanding a test for another issue's criterion that the specification merely quotes.

## v2.82.0 — Works in a locked-down sandbox

In an environment that reaches GitHub but may not download packages, the process used to stop in two places. A fresh copy of the repository lost the specification commands, because their folder was excluded from version control. And the process checks tried to download a library the computer already had, failed, and blocked every upload without saying why. The setup now keeps these commands in the repository. The checks use what is already installed, and they say plainly when something is missing. A test in exactly such an environment now runs the whole way through.

## v2.81.0 — Measure correctly first

The process cockpit counted wrongly in a real project: after main had been merged into a branch and fast-forwarded onto it, most of three weeks' work was missing from its numbers, without a warning. It now follows that history, never counts a change twice, and says why a column is empty instead of showing a dash. It also shows how often the required review records are actually written, which few works carry most review rounds, and how numbers compare before and after a process version. The plan rule from v2.80.1 now reaches every agent harness and blocks only when what a plan builds on is wrong. No new gates.

## v2.80.1 — A plan cites what it builds on

A plan now names where each fact it relies on comes from — a file and line, the contract section, a command — or marks it as an assumption, and a plan that depends on an API names the part of the contract it read. A message from another agent session counts as an assumption until someone checks it against the code or contract. The plan review treats an unsourced fact as a finding. This follows a plan that planned three endpoints that already existed. No new gates.

## v2.80.0 — Measure where the process grows

The KPI cockpit now finds merged works in git, so it counts on any clone instead of showing zero. New reports show what each work cost, how process lines compare with product lines week by week, and how review rounds rise with a work's size and with the number of stacks it spans; existing reports add numbers per round and per tier. The plan command advises splitting large or cross-stack work and starting an open question with a throwaway spike, and says the project's own numbers decide whether a split pays. Generated review files are no longer versioned, and a new check has to name what it is expected to catch. No new gates. `tidy --apply` can push the spec directories it publishes again, and a re-run no longer posts their plans twice.

## v2.79.0 — Gates that hold in daily work

A branch the steward holds with a `blocked` report now stays off the merge train until a newer `pushed` or `review-pass` report releases it; stopping a worker session does not. A plan names the test for each acceptance criterion and each state transition from its first push, and a plan with a state table names the invariant that holds across it, with its owner and a test. The review gate recognizes table-driven `it.each` tests and `*.vitest.*` files, and no longer reads a table cell as a test. Workers started by dispatch are told to use shell commands the permission allowlist can match, so they stop waiting on prompts. `finish.py` works in a repository without a remote. A wrong count in a plan is a fix, not a block. The fix for co-passengers' code in a merge-train push (#322) comes in its own release.

## v2.78.1 — A pass cannot rest on evidence that never reaches the repository

A review pass could be authorized by a note in an uncommitted journal file from another day, so the evidence stayed outside the repository. Such a note now counts only when it is committed or travels with the attestation; otherwise the pass is refused and names the file. Only this work's counted notes can block a pass; foreign work and note kinds read from the plan alone stay invisible. The attestation no longer moves a finished plan into the archive, because moving a file can lose another program's edits; it says how to archive with a normal commit afterwards, as `/finish` already does. A blocking review line that was never committed is refused instead of counted, a file someone else staged differently is no longer overwritten, and while it writes the attestation holds git's own index lock, so a parallel `git add` fails instead of losing bytes. A symlink committed in place of a record is refused. The plan check also rejects a Transitions table whose header and separator row have different numbers of columns.

## v2.78.0 — A review finding says where it is

A blocking review finding now names its place in the code. With that, the KPI cockpit can tell how many late blocks fall on code the first review round had already seen, a sign that round 1 missed something or later rounds re-review old code. The number starts with the first review after the update.

## v2.77.2 — A bracket in a test parameter no longer hides a real fix

A pytest test whose parameter value contains brackets, such as `test_x[a[b]]`, was read under the wrong name, so a genuine failing-to-passing proof could be refused. The tool that measures the proof now uses the same test-name reading as the review gate, and a parameter may contain brackets, `]`, commas, Unicode or be empty.

## v2.77.1 — A fix is only proven by the test that actually turned green

A test report could make a fix look proven when no single test had gone from failing to passing: two tests with the same name in one file were treated as one. Test reports are now kept apart by file, class and name, and a test reference that another test also claims is refused. The telemetry report no longer crashes on a finding line, a review bundle names the round another reviewer already blocked, and the plan check's description matches the rule it enforces.

## v2.77.0 — Plans decide more up front, fixes close the whole class

Most extra review rounds came from gaps in the plan or from the previous fix. A plan for work with states, lifecycles or parsers now carries a table of states with a test per row, and the plan review asks for what is missing there. After a second blocked round the plan records whether to patch again or rebuild, and every fix names the places it checked and the test that covers them. A new report shows whether this lowers the rounds a piece of work needs.

## v2.76.1 — A Codex review report passes the check, and a cited criterion is no duty

A review written by the Codex reviewer no longer gets refused at the push for
a missing header. A plan that cites another issue's criterion as `#2659/AC-11` no longer has
to prove it with a test of its own. A Codex review of an issue split into
several plans now attests the plan it reviewed.

## v2.76.0 — Checks catch before the review what a rule can catch

A project's plans, reviews and test runs are checked for what a rule or a test can decide on its own: a plan's criteria are checked as they are written, warnings nobody had to follow became duties with a clear way out, and the review list shows only what the change touches. A new report shows whether that really saves review rounds and cost per piece of work, with the defects that still slip through as the guard. A reviewer from another model family now gets read access to the code, not only the change: with it, nine in ten of its findings held instead of one in six.

## v2.75.0 — A template update is reviewed once, even when other work merges in between

A project updating the template acknowledges and reviews the update once;
other work merging in the meantime no longer forces it to start over. The
review records can no longer be fooled by an example quoted in a plan, the
lines that summarize an attack on a change and the proof that a fix turned a
test green are written by tools from what actually ran, and a new report
shows how much of the work runs on which model.

## v2.74.2 — A suite that keeps going after a failure counts again

A project whose test suite runs every stage even after one fails gets its
test certificate again. Since 2.74.0 that mode blocked the merge, although
it hides no failure.

## v2.74.1 — A review recorded with the family name counts again

A project that lets only its own model family approve from a certain tier on
now also accepts reviews recorded with just the family name, as the review
command tells reviewers to write it. Before, such reviews were silently left
out and blocked the merge.

## v2.74.0 — A project adapts the template through answers instead of its own files

A project can now choose at setup whether its plans, journals and notes are
written in English or in the conversation language. Other wishes a project
could only meet with its own versions of template files are now settings:
that from a risk tier on a reviewer of its own model family must agree, that
every plan names its design rules, and which measurements fall due on which
day. Handing work to helper models now says clearly what goes along and what
comes back. Several faults found in use are fixed. The CHANGELOG explains for
each version why something changed and what it leads to, in English and
German.

## v2.73.0 — A second model helps with reviews, and projects without paid CI are supported

If the Codex CLI is installed on the machine, the template can now hand work
and reviews to Codex models as well. Such a review counts in full: it is
checked against the state that was reviewed and only then recorded. A model
from another family counts as an independent reviewer only if it is certain
that it did not also write the code. If Codex cannot be reached, the template
names a way out and records why it was needed. Plans now also say, for each
work package, whether a smaller helper model takes it on, and the template
measures whether that pays off. Projects without paid GitHub CI now choose
`manual`: the checks stay available as a button you start yourself, and the
push is what reliably checks.
A project's own rules for the process documents now live in separate
addition files instead of in the template's documents. If a new version
changes a place that such an addition builds on, the check reports it until
someone has looked at whether the two still fit together.

## v2.72.0 — What a project has learned flows back into the template

Kenni, the first project on this template, had improved a lot on its own
over the last few weeks. Much of that is now in the template, so the project
does not drift away and other projects get it too. This includes a
confirmation that tests have run, which for projects with test groups says
exactly which ones ran; timings for each test group; plans that give every
task its exact location, so a small model has to search less (measured:
about a third of the steps); and lessons from day-to-day operation. After
the update, the tests run once more before the first push. Two larger parts
are still waiting for a decision by the owner.

## v2.71.0 — A review only counts with evidence

A review now counts as passed only once its evidence is in. For every
requirement, a test must be named that would fail if the behavior broke.
Changes to the review tools themselves must have been attacked on purpose
beforehand. Where a second AI model is meant to act as a counter-reader, it
must have run. A plan is never reviewed by a smaller model than the one that
wrote it. Anyone who skips this on purpose writes one sentence giving the
reason; that way it stays visible and countable where corners were cut. The
trigger was a night in which six changes went through smoothly and a
follow-up review found six serious errors.

## v2.70.0 — Knowledge that already exists gets found

Many review rounds fail because an agent did not know about something that
already existed: a setting, a background service, another place that reads
the same data. Projects can now have such things listed automatically from
their code, and every plan gets the entries that concern it delivered right
along. Anyone who changes something that others read must prove that they
searched for all the readers. And there is now a log like this one for
projects too: every change that a user notices gets a few understandable
sentences, collected in a "What is new" file.

## v2.69.0 — Outdated plans stand out

Before an agent starts implementing, the process now checks how old the plan
is: how far has the code moved on since then, and how many of those changes
affect exactly the files the plan names? The trigger was a plan that was more
than 1000 changes old. For now this is only measured; later the process may
warn or stop. In addition, migrations are rehearsed beforehand in a fresh
environment, releases distinguish plain updates from migrations that need
project steps, and a worker that stays silent for a long time wakes the
coordinator.

## v2.68.0 — Every check is measured

Every automatic check now records what it costs and what it finds. This
makes it possible to show which checks are worth it. A check can be put on
trial so that it only observes instead of blocking, but only with the
owner's consent and never for the core checks. A watchdog undoes such a
relaxation on its own as soon as it causes harm. A weekly and a monthly
report are added.

## v2.67.0 — The process can improve itself

Recurring bottlenecks become limited experiments: an assumption, success
criteria set in advance, a trial run with an expiry date, and a decision
that is not made by whoever built the change. At the same time, the process
measures every piece of work from start to delivery: how long it was worked
on, how long it waited, and what it cost.

## v2.66.0 — Fewer mix-ups with plans

The coordinator and the merge train now use the same rule to recognize which
plans belong to a piece of work. Before, a piece of work could get stuck on
someone else's review or miss a review it needed. If a plan review fails or
is unclear, implementation does not start.

## v2.65.0 — A broken machine is recognized

Before every test run, the process checks whether the machine is ready. A
faulty machine now reports itself as such, instead of showing seemingly
failed tests that nobody caused.

## v2.64.0 — One consistent test flow

Which tests a change needs now follows from a mapping in the project instead
of from manual work. Heavy test runs no longer get in each other's way, and
a state that has already been checked is not tested again. This saves
waiting time on every push and every merge.

## v2.63.0 — Fewer unnecessary review rounds

The process now recognizes by itself when a plan needs to be reviewed,
instead of accidentally starting a code review where there is no code. An
objection from a second model only holds up the work if it is serious
enough.

## v2.62.0 — Four everyday gaps closed

Four errors in the automatic checks, noticed in a project's daily
operation, are fixed. Among other things, valid checks no longer got stuck
because of an old line, and security scanners no longer raise an alarm when
a piece of work is finished.

## v2.61.0 — The classification is recalculated

The review first asks whether a change is really as harmless as stated. If a
value is changed, such as a version or a path, every place that uses it must
demonstrably be found. The update helper no longer starts an update by
accident when run with `--help`.

## v2.60.0 — Simple tasks on the small model

Precisely described tasks that need no decision of their own are now handled
by a small, cheap model. Tasks that need judgment stay with the large model.
This lowers costs without touching the quality of the decisions.
