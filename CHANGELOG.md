# Changelog — dev-process

What changed in each release, why, and what it leads to — newest first. Each entry
has the same parts: **Why** (the problem that was observed), **What changes** (as a
project using the template sees it), **Effect**, **Update** (steps for existing
projects), and **Details** (the plan with the technical particulars, the issues);
a small fix release may leave out Effect, and an entry without a plan or issue has
no Details line.
A few plain sentences per release: [NEWS.md](NEWS.md). Deutsche Fassung:
[CHANGELOG-DE.md](CHANGELOG-DE.md). Releases before v2.90.0:
[docs/changelog-archive.md](docs/changelog-archive.md).

## v2.142.0 — Run identity: every run has its own id, every change to a branch's slot checks it · 2026-12-21

**Why.** Both rolled items planned for this release (packet binding, the remote repair check) were cut at the plan cap. Their plan reviews kept finding the same two defect classes, which also make up 36% of the dispatcher blockers since the prove-or-remove release: a run identified by its start second instead of an id, and a check on the branch's slot record that a second writer can undo before the act. Four races of these classes were reproduced red on the previous release with defaults only: the chain stopped a replacement run after judging its predecessor; an owner `stop` unlinked a record published inside its window; a drained start overwrote an ended `blocked` run, unjudged; and a run was advanced on another run's same-second `pushed`. The owner chose "Ein Umbau-Release" and then "Ja, autonom (Empfohlen)": one id per run, every slot change a compare-and-swap on it, one fixed lock order, the four races fixed, no new function, default on because it fixes bugs.

**What changes.** Always on, no flag.
- [required] **A run id at admission, on every route.** Each start mints a `run_id` (local, tmux, supervised, remote and the provider-refusal record), writes it on the branch record and `launch.json`, and hands it to the worker as `PROCESS_RUN_ID`. `report.py` stamps it on the worker's own branch lines; dispatch-written lines carry the record's id.
- [required] **A run's own report.** A line naming another `run_id` never belongs to this run. An id-less line in a run's start second is not lent to a record that carries a `run_id`, except a `blocked` or `failed` line, which holds as before. Records and lines without an id (written before the update) are selected as before.
- [required] **The branch lock is the slot's only door.** Every write and removal of a branch record is a compare-and-swap on the run under the branch lock, in one order: chain → Queue → START → branch → lease → holds. A plain foreground start now publishes under the branch lock as well. A start publishes only over the record and its own report as admitted, or into an empty slot; otherwise it refuses with rc 3 ("not starting — the branch slot of <b> changed since admission").
- [required] **Stops take the run they judged.** The chain stop, the handoff and the veto requeue stop only the run they judged; a replacement is left running ("holds another run than the one judged — not stopped", rc 3). An owner `dispatch.py stop` behaves as before.
- [recommended] **A drained start does not overwrite a run the steward owns.** A queued row whose branch holds an ended run with its own `blocked` or `failed` report waits under `launch-refused` until `dispatch.py stop <branch>`; nothing launches. An owner-answer resume is bound to the record it validated.
- [optional] **Lines in the states the drain protects** (`blocked`, `failed`) are appended under the branch's slot lock, so a late steward block is seen or lands after the new run's publication.
- [optional] **Cleanup retires only what it saw.** `forget_branch` retires each listed record under its branch lock, after re-reading its liveness there; a changed, live or unknown record is kept and named on stderr.
- [optional] Registry: `check.dispatch.run_identity` (`blocking`).

**Effect.** The four races are closed; a replaced run is no longer stopped, unlinked, overwritten or advanced on another run's report.

**Owner decisions.** "v2.142 mit verschobenen Punkten"; "Ja, autonom (Empfohlen)" (packet binding and remote check, both cut at the plan cap); "Ein Umbau-Release"; "Ja, autonom (Empfohlen)" (this rebuild, default on).

**Known limitations — roadmap deviations.** The release replaces the planned rolled items: packet binding (#284) and the remote repair check were cut at plan review round 2 and roll again; both are meant to build on the run id. Cut at code review round 2: the cleanup pieces (reap binding with a busy hold, an orphan pass, tidy retirement, train/finish keeping a busy record's ref and worktree). Rounds 1 and 2 found eleven blockers there and none of the four races depends on them; reap, tidy, train and finish behave as before, apart from `forget_branch`'s check above. Not covered: cross-host races (a line fetched from another host after the check), and a stop during the supervisor's interpreter start-up (fails safe: outcome unknown, record kept).

**Residuals.** The cut cleanup races predate this release: a stale cleanup caller can still retire a replacement that ended between its listing steps, and a refused worktree removal can leave a record behind. A hand-run `report.py` without `PROCESS_RUN_ID` in a run's very first second is not lent to it. A stop on a branch waits for a start's spawn on the same branch (for a remote hand-over up to its 300 s timeout). `forget_branch` waits for the branch lock instead of skipping it. A branch named `issues` still shares its record file with the issue map, as before.

**Flags-off differences.** These are the differences: records and report lines carry `run_id`; workers see `PROCESS_RUN_ID` (a synchronous remote hand-over also sees `PROCESS_SLOT_LOCK_HELD`); a hand-queued row over an ended `blocked`/`failed` run waits; the chain's stop of a replaced run refuses with rc 3.

**Update.** `template_update.py` as usual. Runs in flight at the update keep their id-less records and are judged as before until they end; the first start after the update mints ids. A pure update: no project step beyond `template_update.py`.

**Details.** Plan [docs/analysis/2026-12-21-run-identity.md](docs/analysis/2026-12-21-run-identity.md); the cut streams in `2026-12-21-v142-rolled.md`, `2026-12-21-v142-packet.md` and `2026-12-21-v142-remote.md`.

## v2.141.0 — Decide by rule: five shadow measures go, the red-test field stays a field · 2026-12-20

**Why.** The eleventh roadmap release was planned as "decisions on data" after 14-day windows of armed flags. The owner said "Habe keine Daten" (no project has run those windows) and chose "Ohne Daten entscheiden (Empfohlen)": decide now, by a written rule, and keep what is unproven off and opt-in.

**What changes.**
- [recommended] **Five shadow measures removed** (owner: "Fünf entfernen (Empfohlen)"). `process_kpis.py shadow` no longer computes code rounds by size step, lead time from plan approval to main, accepted findings raised again, blockers by kind × origin, or plan task lines that name their test. None of them fed an open decision. The four that do stay: blockers with a test (`blocker_red_test`), a code cap of two (`cap2_would_stop`), the changed-only judge (`changed_only_would_drop`) and matched repairs (`i2_matched_repair`); `tier_below_floor` still prints when the tier floor is armed. Their `mechanisms.json` entries are removed with them.
- [optional] **The red-test ruling is recorded** (owner: "Pflichtfeld bleibt (Empfohlen)"). A BLOCKER finding still names a red test or gives a one-sentence reason why there is none, and it counts either way. There is no hard rule. `mechanisms.py --decisions` prints "Decided: required field (test or reason), no hard rule".
- [optional] **The rule, for everything else** (umbrella plan, rule table): blocking and required mechanisms stay as they are; flags that are off or opt-in stay off; settings keep their defaults; shadow gates and checks keep observing. Nothing is armed by default and no protection is demoted.

**Effect.** Less code and a shorter `shadow` report. No gate, check, hold or exit code changes.

**Owner decisions.** "Habe keine Daten"; "Ohne Daten entscheiden (Empfohlen)"; "Fünf entfernen (Empfohlen)"; "Pflichtfeld bleibt (Empfohlen)"; "Dann los".

**Known limitations — roadmap deviations.** The decisions were taken without the 14-day windows; the activation rule is waived for this release only. Content-driven gate activation (#369) was planned again as labels inside the gates and cut at the plan cap: round 2 found four new false-label paths in a design that would save no time; #369 stays open and needs a runner-side design with the shared stack map. Rolled again without a new plan: the Codex exit-code report (supervised runs already record their outcome; unsupervised runs would need a wrapper around the worker), receipt binding to the environment, the `via=` token, the D8 work-id grouping, the remote pin check and packet binding.

**Residuals.** A script that read one of the five removed keys from `shadow --json` gets no value for it.

**Flags-off differences.** `shadow --json` prints four keys instead of nine (plus `tier_below_floor` when the floor is armed). The `--decisions` class-3 line reads "no hard rule".

**Update.** `template_update.py` as usual. A pure update: no project step beyond `template_update.py`.

**Changed sections.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella plan [docs/analysis/2026-12-20-v141-decide-by-rule.md](docs/analysis/2026-12-20-v141-decide-by-rule.md) with the stream plans `2026-12-20-v141-rule.md` and `2026-12-20-v141-gates.md` (cut).

## v2.140.0 — Close the chain: a cold start that starts itself, a plan block that queues its own fix, Codex continues its session · 2026-12-20

**Why.** The tenth roadmap release. The automated pipeline still stopped for a person at three places the earlier releases had rolled: a due cold start nobody answered, a plan review that blocked in round 1, and a Codex execute that started cold instead of continuing the plan author's session. After the status of the automated pipeline the owner said "Dann mach autonom weiter"; the lead read it as: close these gaps autonomously in this release, arming flags in a project stays the owner's.

**What changes.** Everything that changes a decision is opt-in, one flag per mechanism (Update). With every flag off, the decisions equal the previous release.
- [optional] **Automatic cold-start launch** (`autopilot.cold_start_launch`, needs `autopilot.cold_start` and `autopilot.lease`; window `autopilot.cold_start_window_minutes`, 5–1440, default 60, #567). Armed, a shown `cold-start-due` hold that nobody answers starts its own command once its window has passed. The board shows the start time, the exact command and `dispatch.py cold-start veto <key>`; a veto stays a stop. The tick claims the controller lease before the start, rechecks the whole policy, the record, the report, the question, the owner veto and the brief right before the spawn, and starts each question at most once. An unknown outcome stays shown as `cold-start-unproven` and is never retried. Owner questions are never launched.
- [optional] **Plan-block repair** (`autopilot.repair_plan`, needs `autopilot.repair`). Armed, a supervised plan review whose own receipt proves a round-1 block queues one `plan` fix pinned to the review's attest commit, counted against `autopilot.repair_max_attempts`. The fix must return to a passing review of the same plan (`plan-fix-unreviewed` otherwise); a fix that asks the owner holds `plan-fix-owner`; at the umbrella part's own round cap it holds `round-cap`.
- [optional] **Codex continue** (`autopilot.continue_codex`, needs `autopilot.continue`, #558). Armed, the supervisor of a local, unapproved Codex plan captures its thread, and the execute runs `codex exec resume <thread>` with the same model. A resumed worker whose first event names another thread is ended; any report of a resumed run without the thread proof holds `resume-unproven`. Another model, approval for execute, a missing rollout or a relative `CODEX_HOME` starts fresh with the reason shown.
- [optional] **Narrowed-search measure** (`process_kpis.py train-phases`, #378). One read-only line lists the offender rounds a narrowed train search could take, with the probe seconds as the ceiling and the base seconds as a mandatory cost. The train records no confirming unit re-run yet, so every round shows as an unverified candidate.

**Effect.** With the flags armed, a due cold start, a round-1 plan block and a Codex execute no longer wait for a person; a veto and a stop still win everywhere.

**Owner decisions.** "Dann mach autonom weiter": the lead ran this release end to end. The order of releases stays "A → B → C (Empfohlen)"; the data decisions move one release later (they need the 14-day windows anyway) — a roadmap deviation.

**Known limitations — roadmap deviations.** Cut at the plan cap and rolled: the narrowed train search itself (#378; a red main must never blame a passenger, so a full base verdict stays mandatory, and the memo risk cut the narrowed probes — nothing of the saving was left), both conflict repair rows (the armed train path lies in the train's region, and the pushed-conflict row could pass a steward hold; `autopilot.repair_conflict` stays a known key that changes nothing). Cut at code review: the Codex continue comparison's receipt join (Codex rows show as the named `missing` cohort and never count as continued). Narrowed: with the shipped Codex model policy, continue resumes at Tier 2 (with `autopilot.carry` and `autopilot.tier2_review`) and starts fresh at Tier 3, unless `--model` is passed at the plan or the project sets equal plan and execute models; the cold-start launch never starts a remote record or a gone worktree.

**Residuals.** A hand answer can still land in the milliseconds between the last check and the exec; a veto after the spawn cannot stop the started turn. A cause that persists after a refused cold start cycles each window (due, refused, fresh due). A wrong-thread Codex worker can still write or push before its first event is checked; nothing advances from it, and its effects stay for the steward. A plan edit between a passing review and the execute drain is the base's behaviour for every plan. Some cold-start tests pause threads for about half a second.

**Flags-off differences.** `autopilot.cold_start_launch`, `autopilot.cold_start_window_minutes`, `autopilot.repair_plan` and `autopilot.continue_codex` are new known keys; unset, they change nothing. `dispatch.py cold-start veto` exists and exits 2 while unarmed. `train-phases` prints one new line when a candidate round exists.

**Update.** `template_update.py` as usual. Arm one flag at a time per project, each for a 14-day window: `autopilot.cold_start_launch` (with `autopilot.cold_start` and `autopilot.lease`); `autopilot.repair_plan` (with `autopilot.repair`); `autopilot.continue_codex` (with `autopilot.continue`, and `autopilot.carry` for the shipped route). Rollback is unsetting the flag. A pure update: no project step beyond `template_update.py`.

**Changed sections.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella plan [docs/analysis/2026-12-20-close-the-chain.md](docs/analysis/2026-12-20-close-the-chain.md) with the stream plans `2026-12-20-v140-{cold-start,repair,train,continue}.md`; #378, #558, #567.

## v2.139.0 — Gates and evidence: a tier floor from the touched paths, cleaner merges of main · 2026-12-20

**Why.** The ninth roadmap release. Several gate and evidence items had been rolled since the prove-or-remove release: a plan could declare a lower tier than the paths it touches demand, a rebase in `finish` stopped on conflicts a merge resolves cleanly, a clean merge of main cost a new UI before/after pair, and the quarantine refused the common `uv run` form. The owner set the order: Codex, then gates and evidence, then decisions on data.

**What changes.** Everything that changes a decision is opt-in, one flag per mechanism (Update). With every flag off, the decisions equal the previous release.
- [optional] **Tier floor** (`review_evidence.tier_floor` in `docs/process/model-policy.local.json`, #275). Armed on the integration branch, gate code and the paths in an optional `docs/process/risk-paths.local.json` raise the floor of a push; the review gate refuses a merge push whose plan declares a tier below it, naming each path and rule. A branch cannot arm the floor or change its rules for itself. A plan line `tier-below-floor: <reason>` lifts the finding to a note and is counted in `process_kpis.py shadow`. A push that reaches floor 2 or more without a plan is refused. While armed, a push with a known destination neither reads nor writes the reusable green stamps.
- [optional] **Merge fallback in `finish`** (`checks.finish_merge` in `docs/process/testing.local.json`, #536). Armed, when the rebase stops on conflicts that a merge of the integration branch resolves cleanly, `finish` aborts the rebase and merges instead. Main never fast-forwards onto the branch's merge: `finish` lands a commit with main's old tip as first parent, pushes that exact commit only while origin is still at the tip it read, and refuses otherwise.
- [optional] **D8 across a clean merge** (`checks.d8_clean_merge`, #537). Armed, a `ui-check: n/a` stays valid on an ordinary push when every later commit is a conflict-free merge of an integration commit whose tree equals git's own merge, and no `usability: not usable` line is on the range.
- [optional] **Quarantine through uv** (`checks.quarantine_uv`, needs `checks.quarantine`). Armed, a branch-push step `uv run [--frozen|--locked] python -m pytest …` counts as a direct pytest run for the quarantine when the launcher checks show that uv starts the project environment's own interpreter, checked before and after the run.

**Effect.** A plan cannot ship gate code or other risky paths below the tier they need, and ordinary merges of main stop costing a rebase stop or a new UI evidence pair.

**Owner decisions.** "Autonom weiter (Empfohlen)": the lead ran this release end to end. The order of releases stays "A → B → C (Empfohlen)".

**Known limitations — roadmap deviations.** Cut by the lead at the plan cap and rolled to a later release: content-scoped gates (#369; after narrowing only one gate was left and lost-stop paths stayed open — the next attempt checks content inside each gate), receipt binding to the environment (the fourth non-convergence — the next attempt takes the digest inside the run), the `via=` finding token (it changes finding identity and the pinned supervised review input), the D8 work-id grouping (#537, second part) and the remote pin check for a review repair. Narrowed: the tier floor has no cross-stack rule (#275 AC-2) and adds no line to `/plan` or to any review bundle — the floor shows in the gate's own output (#275 AC-4/5); the D8 rule applies only to ordinary push legs, never train legs; the merge fallback covers the remote landing only, a local landing without a remote keeps the base; the uv form accepts only `python -m pytest`, not the `pytest` entry point or `--no-sync`.

**Residuals.** A pure update that deletes a released gate file, or a train passenger that restores a gate file to the release, can still raise the floor (a false refusal, never a false green). With both merge flags armed, the merge push of a landing commit can still hit the D8 stop. The rollback check and reset in `finish` are two git calls. A uv release that moves the environment or the interpreter sends the step back to the retry ladder.

**Flags-off differences.** A launcher or interpreter path that is not a regular file (for example a FIFO) is now refused at once instead of being read (fail-closed hardening). The pre-push hook passes the destination's old SHA to the gates in an environment variable that only the armed floor reads. `review_evidence.tier_floor`, `checks.finish_merge`, `checks.d8_clean_merge` and `checks.quarantine_uv` are new known keys; unset, they change nothing.

**Update.** `template_update.py` as usual. Arm one flag at a time per project, each for a 14-day window: `review_evidence.tier_floor` (optionally with `docs/process/risk-paths.local.json`); `checks.finish_merge`; `checks.d8_clean_merge`; `checks.quarantine_uv` (with `checks.quarantine`). Rollback is unsetting the flag. A pure update: no project step beyond `template_update.py`.

**Changed sections.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella plan [docs/analysis/2026-12-20-gates-evidence.md](docs/analysis/2026-12-20-gates-evidence.md) with the stream plans `2026-12-20-v139-{floor,gates,evidence,merge}.md`; #275, #369, #536, #537.

## v2.138.0 — Codex complete: the steward's choice travels, Codex approves in writable phases · 2026-12-20

**Why.** The eighth roadmap release. The previous release put every phase behind one launch seam but cut what Codex still lacked: a steward's harness, model and effort choice was lost at the next hand-over, and a supervised Codex worker could not approve its own actions in a writable phase. The owner set the order of the next releases: Codex first, then gates and evidence, then decisions on data.

**What changes.** Everything that changes a decision is opt-in, one flag per mechanism (Update). With every flag off, the argv and the decisions equal the previous release.
- [optional] **Carry** (`autopilot.carry`, needs `autopilot.repair`, #284). Armed, the steward's own `--harness`, `--model` and `--effort` of an author start travel with the work as one `carry` field: the chain's next phase, the plan review and its lens, the fix after a proven code-review block, the owner returns and the drain's replacements get it. A review copies it and never applies it. It is applied only while the flag is armed at that start and only when both routes are local; a carried launch records `harness_source: "carry"`, so after disarming every later start is the base's.
- [optional] **Model and effort overrides** (`start` / `queue add --model M --effort E`; the option is the opt-in). Author phases only. The command must carry each value through its one slot (`{model}` after `--model`; `{effort}` after `--effort`, as `--effort={effort}`, or for Codex as `-c model_reasoning_effort={effort}`), with no other literal, and the built argv must name exactly that value; otherwise rc 2 and nothing spawns. `start --enqueue` refuses overrides, in a dry run too.
- [optional] **Codex approval** (`autopilot.codex_auto_approval`). Armed, a supervised Codex worker in a writable phase runs `codex exec --approve-for-me`, which replaces `--sandbox workspace-write`. Reviews, the provider probe and an unsupervised `codex` word never get it. The record carries `approval: "automatic"`.

**Effect.** A steward who picks a model for a piece of work keeps that pick through the chain, and a Codex execute can run without stopping on approval prompts.

**Owner decisions.** Order of the next releases: "A → B → C (Empfohlen)" — Codex now, gates and evidence next, decisions on data after the 14-day windows. "Autonom weiter": the lead ran this release end to end.

**Known limitations — roadmap deviations.** Cut by the lead at the plan cap and rolled to a later release: Codex session continue (`exec resume`; it leaked again in both plan rounds — the next attempt puts capture, resume, outcome, stop and veto inside the supervisor), the exit-code report (wrapping the worker broke the stop and veto contracts — the next attempt takes the exit code from the process that already owns the run), and packet binding (#284 AC-1/2). Narrowed: the class is not carried; nothing is carried after a train drop, after a veto return with no record left, into the steward's printed veto-return command, when a remote execute cell turns the start into a fix, or when `launcher: "codex"` replaces a carried harness — each starts as on the base. An approved Codex run is never continued. Rolled again: continue for the fix after a code-review block and for Antigravity.

**Residuals.** A carried model refused at start stays queued with a `launch-refused` hold until the steward acts. A refused stale-lens merge leaves two rows for the steward. A real armed approval run with a model has not been exercised; the argv shape is checked against the installed CLI's parser.

**Flags-off differences.** `start` takes `--model` and `--effort` (and `--e` stays the abbreviation of `--enqueue`); `queue add` takes them too. A Codex command that ends in `--approve-for-me` or in the sandbox bypass is refused, also with every flag off (fail-closed hardening). `autopilot.carry` and `autopilot.codex_auto_approval` are new known policy keys; unset, they change nothing.

**Update.** `template_update.py` as usual. Arm one flag at a time per project, each for a 14-day window: `autopilot.carry` (with `autopilot.repair`); `autopilot.codex_auto_approval`. Rollback is unsetting the flag. A pure update: no project step beyond `template_update.py`.

**Changed sections.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella plan [docs/analysis/2026-12-20-codex-complete.md](docs/analysis/2026-12-20-codex-complete.md) with the stream plans `2026-12-20-v138-{carry,approval,exit,continue}.md`; #284, #558.

## v2.137.0 — One runner: every phase starts through one launch seam · 2026-12-20

**Why.** The seventh roadmap release. Every phase started through its own branch of the dispatcher, so a project could neither pick how a phase is launched nor rely on Codex runs carrying effort, activity and configuration the same way as Claude runs. The owner moved three items here from the previous release: a local runner per phase (#382), the Codex package lifecycle (#284) and the continuous worker (#558).

**What changes.** Everything that changes a decision is opt-in, one flag per mechanism (Update). With every flag off, the argv and the decisions equal the previous release.
- [recommended] **One launch seam** (core, no flag). Every local start goes through `launch()` with a `LaunchSpec`; the pre-spawn veto recheck now sits inside it. A pure refactor: the argv, the locks, the exit codes and the messages are unchanged.
- [recommended] **Launcher registry** (core, visibility always on, #382). `claude`, `codex` and `agy` are entries behind the seam. The record names the launcher of every start, and `dispatch policy` shows the resolved launcher per cell, from the same functions `_start` uses.
- [optional] **Own launchers** (`launchers` in the dispatch policy, `launcher` on a cell or on `phases.<p>`). A `command` launcher runs a file committed in `HEAD` with one JSON input file (argument and `PROCESS_LAUNCH_INPUT`), never the prompt in argv. Declared `env_keys` are forwarded from dispatch's environment on detached and tmux runs. Refused on review cells and remote phases.
- [optional] **A supervised Codex cell by name** (`launcher: "codex"` on a cell). A non-review Codex cell runs under the Codex supervisor, recorded as `harness_source: launcher`. An unsupervised `codex` command word gets a visible warning.
- [recommended] **Codex activity from every stream** (core, always on, #284 AC-5). `dispatch list`, `dispatch log`, the Tower row and the stale-session report read stdout and stderr of a supervised run; credentials in the shown text are redacted.
- [optional] **Codex effort isolation** (`autopilot.codex_isolation`). Armed, every supervised Codex phase runs with `--ignore-user-config` after `exec` and the effort selected by the project reaches the argv, with a built-in default of `medium` per cell; the provider probe stays unchanged.
- [optional] **Continue the author's session** (`autopilot.continue`, needs `autopilot.repair`, #558). After a dispatched plan-review pass, the execute resumes the plan author's Claude session (`--resume`) instead of starting fresh; a Codex-launched execute starts fresh as before. The cleared plan, Spec Kit's `tasks.md` included, is checked again after the worktree sync; a failed resume never retries fresh in the same checkout. Launches are logged in `process-dispatch/continue.jsonl` for a numbers-only comparison.

**Effect.** A project can choose per phase how a model session starts, add its own launcher by configuration, and see what a Codex run is doing. Continue is ready to measure.

**Owner decisions.** Scope as given: #382, #284 and #558 moved here; up to four implementers. The class-3 blocker field stays a required field (see deviations). #378 stays unbuilt; red trains and search time keep being measured.

**Known limitations — roadmap deviations.** Cut by the lead under the cut rule and rolled to the next release: the harness and class carry across hand-overs (#284 AC-3) and its model and effort override flags; packet binding (#284 AC-1/2); Codex approval selection (#284 AC-4); the exit-code report and wrapper stop for detached and tmux runs; continue for Codex (`exec resume`), for the fix after a code-review block and for Antigravity. Narrowed: continue applies only after a dispatched plan review; a Tier 2 plan cleared by an attested in-session review starts a fresh execute as before. The provider probe does not get `--ignore-user-config`. The class-3 hard rule for the blocker field is not decided: no 14-day data window exists yet, the decision moves to the release after the first window. Rolled again from the previous release: the tier floor (#275), content-scoped gates (#369), the `finish` merge fallback (#536), #537, receipt binding to the environment, the `via=` finding token, the automatic cold-start launch, the plan-block and conflict repair rows, the remote pin check for a review repair, and the direct `uv run pytest` form for quarantine.

**Residuals.** Redaction of shown activity is a floor, not a guarantee. A command launcher's input file stays behind after a veto or a failed spawn. A vetoed continue can leave a `continued` row in the continue log. The tmux launcher tests skip where tmux is not installed.

**Flags-off differences.** The record names the launcher of each start, and `dispatch policy` prints the launcher per cell. A supervised Codex run shows stderr activity. `autopilot.codex_isolation`, `autopilot.continue`, `launcher` and `launchers` are new known policy keys; unset, they change nothing.

**Update.** `template_update.py` as usual. Arm one flag at a time per project, each for a 14-day window: `autopilot.codex_isolation`; `autopilot.continue` (with `autopilot.repair`); an own launcher. Rollback is unsetting the flag or the key. A pure update: no project step beyond `template_update.py`.

**Changed sections.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms), `docs/process/tower.md` (# The tower — situation table for parallel work; ## Dispatch and the model policy)

**Details.** Umbrella plan [docs/analysis/2026-12-19-one-runner.md](docs/analysis/2026-12-19-one-runner.md) with the stream plans `2026-12-19-v137-{seam,launchers,codex,continue}.md`; #382, #284, #558.

## v2.136.0 — Prove or remove: every mechanism shows its catch and its cost · 2026-12-19

**Why.** The sixth roadmap release. The process has gathered gates, checks, flags, required records and review rules over many releases, and nobody could say per mechanism what it catches and what it costs. Removing one without data repeats the old cuts that grew back. Four items were rolled from the previous release: flake quarantine, the controller lease, the cold start for unanswered questions and the repair rows. The owner's two class-3 questions (a blocker must name a red test; code cap 3 → 2) had been measured in shadow and were due.

**What changes.** Everything that changes a decision is opt-in, one flag per mechanism (Update). With every flag off, decisions equal the previous release.
- [recommended] **Mechanism report** (`scripts/process/mechanisms.py [--json] [--decisions] [--days N]`, core, read-only; described in its `--help`). The registry `docs/process/mechanisms.json` names every gate, check, flag, required record, review rule, tier exception and shadow measure. The report gives one row per entry: n, catches, cost and escapes in scope, each with its source and confidence, an attribution status kept apart from the missing fields, and for each missing field the writer it lacks. It decides nothing; `--decisions` prints a numbers-only list for the owner. Without the telemetry module the telemetry fields read `missing: telemetry module off`.
- [optional] **Flake quarantine** (`checks.quarantine` in `docs/process/testing.local.json`, #490). `flakes.py quarantine add|drop|list` keeps entries with an issue, an owner and a 14-day bound, added from the integration-branch checkout. On a local branch push only, a red that comes solely from valid entries passes after a green re-run without them, and leaves no reusable receipt. Anything ambiguous (another launcher, `uv run pytest`, a relative `PATH` entry, a set `PYTHONPATH`, a revoked entry) takes the unchanged retry ladder. The merge boundary, the train, `finish`, the nightly run and remote lanes ignore the list. Open entries show on the Tower.
- [optional] **Controller lease** (`autopilot.lease`, `autopilot.lease_minutes`, #566). `dispatch.py lease claim|release|show`; the board names the holder, new workers are told its channel, and only the holder acknowledges a hold (`dispatch.py hold ack --credential`).
- [optional] **Cold start, visible** (`autopilot.cold_start`, local `autopilot.cold_start_command`, #567). An unresolved non-owner decision with nobody listening raises a `cold-start-due` hold that carries a one-command start for the owner. It never starts anything itself; a protected path, an unreadable view or a newer steward hold withdraws it.
- [optional] **Review-blocked repair** (`autopilot.repair_review`, needs `autopilot.repair`). A standing supervised review block with a proven handoff receipt queues one bounded repair pinned to the reviewed commit. Any other review holds `block-unproven`; a remote execute route holds `repair-remote`.
- [optional] **Review writer** (`review_evidence.gate_code_cross_model` and `review_evidence.review_floor` `{armed, accept}` in `docs/process/model-policy.json` or its `.local.json`, #268, #267). Armed, a gate-code pass needs a second model family regardless of the tier threshold, and a pass by a reviewer below the policy's review cell is refused. The floor is read at the reviewed base and at the integration tip.
- [optional] **Unavailable reviewer at Tier 2** (`review_evidence.journal_cross_model_skip`, #538). A `skipped cross-model` recorded in the branch's journal lifts the Tier 2 cross-model duty when armed, without a plan edit.
- [optional] **Blocker field** (owner class 3; active on this repository's maintainer route, `review_evidence.blocker_red_field`). A BLOCKER names a red test (`— red: path::name`) or gives one sentence why there is none (`— no red test: …`). `form.py report verdict` refuses a blocker without it when armed; a block always counts. The share is measured; the hard rule is decided in the next release.
- [optional] **Write-time lint** (`install_hooks.py --write-lint`, Claude harness with the git-hooks module, #294). A Ruff check after each file write, reporting only, never fixing.
- [recommended] **Finding bundles** (#354). A follow-up issue may bundle several causes of one owner per work (`refute.md`, issue template `finding-bundle.md`); the default routing is unchanged.

**Effect.** The owner can decide prove or remove per mechanism from one table instead of from memory. The four rolled items are available to arm one at a time.

**Owner decisions.** Code cap stays 3; the measure keeps running. A blocker names a red test or gives a reason, as a required field first; the hard rule is decided in the next release. #378 (red-only train retry) is not built; red trains and search time are measured.

**Known limitations — roadmap deviations.** Moved to the next release by the owner: the continuous worker (#558), a local runner per phase (#382), the Codex package lifecycle (#284), the red-only train retry (#378). Rolled by the lead under the cut rule: the tier floor (#275), content-scoped gates (#369), the `finish` merge fallback (#536), #537, receipt binding to the environment, the `via=` finding token, the automatic cold-start launch, the plan-block and conflict repair rows (`autopilot.repair_conflict` is a known key that changes nothing), the remote pin check for a review repair, and the direct `uv run pytest` form for quarantine. Shipped narrower than planned: the blocker field is enforced where the report is written, not by an attest hold; running workers are not notified on a lease handover (the board shows the generation); an acknowledged but unanswered question past its dwell limit does not become eligible for cold start. #538 covers symptom 1 only; symptom 2 did not reproduce. #372 is recommended for close (its remainder is a model study).

**Residuals.** The mechanism report's historical attribution is best-effort and every row is a decision input, never a certificate. On an ambiguous fork the review floor applies if any integration candidate arms it. A push killed outright can leave a held quarantine folder under the git common dir; it is never read again. The write-lint installer has a window of one file replace against a concurrent settings save.

**Flags-off differences.** Two things differ from the previous release with every flag off. If Git cannot read a `docs/process/model-policy.local.json` that is tracked at the integration target (a damaged object store), a range-less Tier 1+ pass is refused, because the review floor's arm cannot be read; an absent file or invalid JSON is not refused. And `autopilot.lease`, `lease_minutes`, `cold_start`, `repair_review` and `repair_conflict` are now known policy keys and are accepted (the previous release refused them as unknown); set, each stays inert until armed as described. The mechanism report is new and read-only.

**Update.** `template_update.py` as usual. Arm one flag at a time per project, each for a 14-day window: `review_evidence.blocker_red_field`; `review_evidence.gate_code_cross_model` and `review_evidence.review_floor.armed`; `review_evidence.journal_cross_model_skip` (all `review_evidence` keys in `docs/process/model-policy.json` or its `.local.json`); `autopilot.lease`; `autopilot.cold_start` (with a local `cold_start_command`); `autopilot.repair_review`; `checks.quarantine`. Run `mechanisms.py --decisions` before deciding on a mechanism. Rollback is unsetting the flag. A pure update: no project step beyond `template_update.py`.

**Changed sections.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms), `docs/process/refute.md` (# Refute — attack a change before its first review round; ## What happens with the findings), `docs/process/testing.md` (# Testing — how to shape a suite; ## Suite discipline)
- `docs/process/modules/git-hooks.md` (# Module: git-hooks — local enforcement via pre-commit; ## Install (once per clone); ## Bypass — sanctioned and otherwise; ## Honest ceiling), `docs/process/modules/github-issues.md` (# Module: github-issues; ## The issue field; ## Templates; ## Discovered work keeps the form and the trail)

**Details.** Umbrella plan [docs/analysis/2026-12-19-prove-or-remove.md](docs/analysis/2026-12-19-prove-or-remove.md) with the stream plans `2026-12-19-v136-{measure,attest,train,controller,edges}.md`; #490, #566, #567, #268, #267, #538, #294, #354, #372.

## v2.135.0 — Autopilot: every state has a next step, checks run once, plans fail early · 2026-12-19

**Why.** The fifth roadmap release. Approved work still needed a steward turn at almost every transition: a chain tick could end without saying why, a repair after a train drop had to be started by hand, an execute in a sandbox could not publish its own work, and a closing umbrella landed without the integration suite. Tests and gates ran again at every station although an earlier station had already proved the same tree. Plans and fixes reached review with blockers that a check could have caught at the source: a fix that dropped an acceptance criterion, an acceptance test that already passed on the base, facts and consumers settled only in review.

**What changes.** Everything that changes a decision is opt-in, one flag per mechanism (Update). With every flag off, decisions equal the previous release. Always on: visibility only (holds, the board, exit dispositions, the digest, tick observations, plan-quality signals, shadow measures, rule-file wording).
- [recommended] **Holds instead of silent ends** (always on). Every exit of the dispatcher tick either advances, is explicitly idle or done, or raises a hold with scope, reason and detail. Holds live in `<queue_dir>/holds.jsonl`, are listed on the Tower board and are delivered once; delivery, acknowledgement and answer are separate rows.
- [optional] **Handoff seam and bounded repair** (`autopilot.repair`). A successor is queued under the queue lock with a `launch_id`; the drain's launch gate rechecks stop, veto and the source's report before it starts, and launches at most once per transition. `dispatch stop` and an owner veto win over a queued launch. A red train drop of a reviewed branch queues one `train-fix` repair pinned to the dropped commit; anything ambiguous (a moved, deleted or unreadable branch, a steward hold, a quick passenger, a rebuild) holds visibly instead. Repairs are bounded by the unchanged caps and `autopilot.repair_max_attempts` (default 3).
- [optional] **Dwell limit** (`autopilot.dwell`). A state past its dwell time (`started` 4 h; `planned`, `pushed`, `review-pass`, `blocked` without a next step 2 h) raises one hold; owner waits and umbrella `waiting` have no clock.
- [optional] **Controller publication of an execute** (`autopilot.execute_publish`, #556, #570). When the worker cannot push from its sandbox, the controller publishes: the controller's own pinned hook frame runs the gates and tests fresh against the candidate (no cached or reused green), writes a green proof, pushes to the one remote-only endpoint and writes the report only after an exact remote read. A stop, veto, steward hold, foreign push, changed hook chain or timeout holds. An execute that exits without a required result or with a dirty tree raises one hold (always on).
- [optional] **Tier 2 plan review as its own session** (`autopilot.tier2_review`); a single model family is enough.
- [optional] **Harness parity** (`autopilot.harness_parity`). Reviews record the delta since the last reviewed commit for Codex and Claude alike (#565, navigation only: bundle and obligations stay full); a `codex` command in a local review cell is supervised (#476); own-settings Antigravity runs stop after the grace period (#491).
- [required] **Review effort default** `high` for review and plan review in the three policy files (#477).
- [optional] **Receipts bound to their tests** (`docs/process/testing.local.json`: `checks.receipt_binding`, `checks.reuse_gates`, `train.touched_never_heal`). Armed, a green reached only through a heal, a repeated run or an unattributed red→green leaves no reusable receipt; a test the change touched that fails and then passes stays red. The gate stamp names the route, the push destinations and the interpreter, so a later station reads the receipt instead of running the gates again.
- [optional] **Adaptive train** (`train.adaptive`, `train.max_aboard` 1–20, default 4). The batch grows by one after a green round and halves after a red round attributed to the batch; overflow boards first next time.
- [optional] **Umbrella order and closing integration** (`umbrella` policy block). `after=` orders parts; a landing before its predecessor is refused and a dropped predecessor raises one hold. `cap_roll`: a part at the cap raises a hold with the drop line and the lead-route command (hold only, no automatic policy edit). `authoritative_integration` (needs a configured `merge_suite`, the standalone pre-push guard — a pre-commit hook chain is refused while armed — and exactly one push URL for origin): the closing landing (archive or last-part drop) lands only through `finish --apply --tests` with a fresh suite run; the hook, the train and a bare push refuse it, and the Tower shows `umbrella-integration-due` until then.
- [optional] **Plan quality at the source** (`checks.plan_facts`, `checks.fix_check`, `checks.ac_base`, `checks.attest_fixes`; in shadow unless armed; on for dev-process's own maintainer route). `fix_check.py` flags a fix that drops an acceptance criterion or task id or names a test that is not green; `ac_base.py` checks that each acceptance test fails on the base (`[no-base: …]` and "unknown" are honoured); facts and decisions are settled before the plan; a tool searches consumers. The repair and plan rules ask for a reproducing red test first and a search for the same class; the rule files do not grow in words.
- [optional] **Display only** (shadow): `autopilot.budget` shows the estimate per issue and umbrella against its limit; `autopilot.next_package` shows the next eligible package in umbrella order. Neither refuses, reserves, claims or starts anything.
- [optional] **Shadow measures** in `process_kpis.py` where telemetry is rendered: blocker with a red test, cap 2 would stop, size vs rounds, lead time approval→main with wait share, changed-only would drop, rejected-points repeat, two axes, vertical slices.
- [recommended] **One reference page** `docs/process/autopilot.md` describes every new mechanism and flag; hold messages point to it. The existing process pages are unchanged, so no route reads more than in the previous release.

**Effect.** With the flags armed one at a time, the dispatcher carries approved work from plan to train without a steward turn at each step, and every state it cannot carry shows up as a hold with a reason. A tree is checked once, and later stations read its receipt. Plan and fix blockers that a machine can see are found before review.

**Known limitations — roadmap deviations.** Planned for this release and not shipped. Rolled to the next release: flake quarantine (U7.3, owner), the attest exception for an unavailable reviewer (U1.8, #538, owner; `skipped cross-model` stays the path), the active controller lease (U3.1) and the cold start for unanswered questions (U3.2, #567; owner, cut rule), and receipt binding to the environment (`env`; lead, code cap — receipts are bound to the heal policy, the interpreter and the touched range). Shipped narrower than planned: the budget per issue and effort (U4.2) and the next package (U3.4) are display-only (owner, cut rule); the umbrella cap roll is hold-only and lands no policy edit (owner); repair rows ship in their minimal form — only a red train drop of a reviewed branch queues a repair, while review-blocked repair, conflict repair and the automatic rebuild route raise a visible hold (lead, code cap). Remote review outcomes stay a hold, and Copilot has no dispatch handoff (non-goals).

**Route words.** Measured on 507 routes against the previous release: no route reads more, the execute and phase routes deliver the same words, and the review and refuter routes deliver up to 32 more words per call (the always-on plan-quality notes in the review bundle).

**Flags-off differences.** Three things differ from the previous release even with every flag off. An unreadable `docs/process/testing.local.json` makes every receipt lookup miss, so tests and gates run again (before, it was ignored for lookups). Gate children see `PROCESS_GATE_STATION`, the station that started them. The new policy keys are validated, and an unknown `autopilot` key (for example `lease` or `cold_start`) is refused; invalid policy JSON still counts as all flags off.

**Update.** `template_update.py` as usual. Then arm flags one at a time per project, each for a 14-day window, in this order: `autopilot.dwell`; the `checks.*` plan-quality flags; `checks.attest_fixes`, `autopilot.tier2_review`, `umbrella.cap_roll`; `autopilot.harness_parity`; `train.adaptive`; `checks.receipt_binding`, `train.touched_never_heal`, `checks.reuse_gates`; `umbrella.authoritative_integration` (needs `merge_suite`, the standalone pre-push guard and one push URL); `autopilot.repair`; `autopilot.execute_publish` (needs a local supervised execute and the standalone guard or no hook). `autopilot.budget` and `autopilot.next_package` are display-only and can be armed at any time. Rollback is unsetting the flag; for `autopilot.repair`, then clear held `attempting` queue entries. Arming `checks.receipt_binding` makes every old push stamp miss once. Review effort moves to `high`; set it back in the project policy if wanted. New core files (written only where their mechanism runs): `<queue_dir>/holds.jsonl`, `<queue_dir>/offers.jsonl` with `offers.gen` and `offer-stops.jsonl`, `<common>/process-drops.jsonl`, `<queue_dir>/publish.jsonl` and the completion files in `.process-work/publish/`. A pure update: no project step beyond `template_update.py`.

**Details.** Plan [docs/analysis/2026-12-17-autopilot.md](docs/analysis/2026-12-17-autopilot.md); #556, #565, #567, #570, #476, #477, #491, #552, #331, #380.

## v2.134.0 — Structural rebuild: one source per rule, phase questions, fewer delivered words · 2026-12-16

**Why.** The fourth roadmap release. Each adapter kept its own paraphrase of the same process rules: Claude, Antigravity and Copilot read different wordings, and the review checklist reached a reviewer twice. Generic directives, restated format text and incident anecdotes made every route longer without adding a check. A supervised reviewer's own attack counted as the independent refute. A pilot showed that newer review wording made reviewers stricter and wordier without finding more.

**What changes.**
- [recommended] One source per rule. The review, refuter and phase rules live in `docs/process/rules/`. The Claude commands include them, the Antigravity skills and Copilot prompts read them, and the dispatcher and the bundle builder read them from the controller's own checkout. A missing or mismatched rule file stops with a message, and the rule files are gate paths, so a change to them gets review and refute.
- [recommended] Phase questions replace directive paragraphs in brainstorm, plan, implement, self-check, quick and repair. The repair rule asks for the fix hierarchy (product, test, machine check, replaced instruction, a new rule last). The first-render question applies only to a change with a UI surface. DoD D8 calls the reviewer's judgment of the AFTER against the intent design quality.
- [recommended] Fewer delivered words and reads on every route except the supervised review, measured on 507 routes against the previous release. The review adapters no longer ask the reviewer to re-read the checklist the bundle already carries. The bundle-only output grammar keeps one executable example per route. The adapters, `workflow.md`, `refute.md` and `overlays.md` drop duplicates and rationale.
- [recommended] Review judgment. On every review route except the supervised one, the judgment rule ends with "Weigh each blocker against the strongest contrary evidence (a test, a guard, the plan's scope or waiver); block only if it still holds." The supervised Codex and Antigravity review input (prompt and bundle) is the previous release's, word for word (owner decision). It differs in two lines only when a refuter report with confirmed scenarios is bound.
- [required] Independent refute. A reviewer's own `refute` lines and a `REFUTE` line in a review report no longer count as the separate refute. The refuter reports scenarios without severity, and the reviewer rates each confirmed one. `refute_rated.py` writes the rated file, and `refute_line.py` turns it into the plan's `REFUTE` record. The supervised handoff does both itself. A previous-release gate-code review that is still in flight and passes now needs a fresh refute round before it attests (fail closed).
- [optional] `form.py report verdict` and `attest.py --dry-run` name a verdict that contradicts its severities. They never refuse a block.

**Effect.** A rule changes in one file and reaches every route the same way. Every route except the supervised review delivers fewer words and reads, with each removed sentence accounted for in the plan's protection map.

**Known limitations.** The aims are not met: code review drops about 4–5 %, plan review about 10 %, and some routes by a single word. Planned for this release but cut before shipping: the one-shot return of a MAJOR-only block with its `stop` field (a MAJOR-only block takes the next normal round, as before), the candidate's fresh-verifier instruction (the previous release's verifier texts stay), and the append of a previous-release PASS's own attack lines. AC-2 exception (owner decisions): the supervised review rows stay at the previous release's words plus 2 words per call for the schema key `"x-refute": null`, with fewer reads. Study A measured only the supervised route; each tested wording broke at least one of its hard rules there, so that input is the previous release's and was not measured again. The weighing sentence on all other review routes is unmeasured. Study B (first plans and first code, run on an earlier candidate) found no loss and no gain at a ceiling, so its power to tell the releases apart is not established; Study C is designed but has not run. The single-family fallback instruction in `dispatch.py` has no route-word row; the previous release did not measure it either.

**Update.** `template_update.py` as usual; the Claude `execute` and `quick` commands and the Antigravity `execute` skill become templates, which the update handles. A gate-code review started under the previous release that passes is refused at attest: run a refute round (separate refuter report, rated), then attest.

**Details.** Plan [docs/analysis/2026-12-15-structural-rebuild.md](docs/analysis/2026-12-15-structural-rebuild.md) with the protection map and the old/new route table; #483.

**Changed sections.**
- `docs/process/rules/` (new: `review-first-round.md`, `review-judgment.md`, `review-refuter.md`, `phase-brainstorm.md`, `phase-plan.md`, `phase-implement.md`, `phase-self-check.md`, `phase-quick.md`, `phase-repair.md`), `scripts/process/process_rules.py` (new), `scripts/process/refute_rated.py` (new), `scripts/process/_dispatch_codex.py`, `scripts/process/dispatch.py`, `scripts/process/make_review_bundle.py`, `scripts/process/attest.py`, `scripts/process/attest_evidence.py`, `scripts/process/check_review.py`, `scripts/process/form.py`, `scripts/process/refute_line.py`
- `docs/process/workflow.md` (# Workflow; ## Brainstorm; ## Plan; ## Execute; ## Quick; ## Debug), `docs/process/refute.md` (# Refute — attack a change before its first review round; ## The brief; ## What happens with the findings), `docs/process/verification-independence.md` (# Verification Independence; ## The review bundle — the portable interface to any reviewer), `docs/process/overlays.md` (# Overlays: project notes on template docs; ## What an overlay says; ## The check: does a central change still fit?), `docs/process/definition-of-ready-and-done.md` (## Definition of Done — gate: review / merge)
- `.claude/commands/{brainstorm,commit,debug,execute,finish,plan,prime,quick,report,review,tower}.md`, `.agents/skills/{brainstorm,commit,debug,execute,finish,plan,prime,quick,report,review,tower}/SKILL.md`, `.github/prompts/{brainstorm,commit,debug,execute,plan,prime,quick,review}.prompt.md`, `AGENTS.md`

## v2.133.1 — Guarded review push · 2026-12-15

**Why.** A stop, an owner veto or a steward hold that existed before the dispatcher's review push did not prevent the push or the `review-pass` row, and the push sent `HEAD` and reported success on git's exit code alone.

**What changes.**
- [recommended] `dispatch.py handoff` pushes the attest commit itself (no tags, no submodules, no force) through the project's pre-push hook, with any inherited `PROCESS_SKIP*` and gate-hook `SKIP` dropped. Right before the push and right before `review-pass` it checks, under the slot lock that `stop` holds while it removes the record, that the session is still this run, the worktree is on the branch at that commit and clean (untracked files and submodules included; index flags that hide edits refuse), and no owner veto is open (unreadable counts as open).
- [recommended] The pushed commit is the exact commit the attest made, recorded right after it — never a later, amended or merged HEAD. A handoff that stopped before recording it leaves the attestation unpublished; one the v2.133 scripts left after their attest commit is finished when its plans only gained records. A revocation keeps the attest commit and writes `blocked`.
- [recommended] Every row the handoff or the autopilot appends is written only while the session still names the run; a stopped or replaced run's outcome stays in its own receipt (`unreported`).
- [recommended] The push counts only when git exits 0 and origin's branch is exactly that commit; an unreadable origin is re-read on the next handoff without a second push, and a saved success is replayed only while origin still holds that commit. A foreground handoff keeps the terminal for the push; the autopilot's push has no stdin and is killed with its hook children past its timeout.

**Effect.** A stop or veto that exists at the check is honoured, and a success row needs the exact commit on origin.

**Known limitations.** A push in flight is not recalled; a veto written between the last check and the row can still see the row (the chain's veto row reads it); a steward hold before a review push is not read; a `start` that replaces the session between the last identity check and the row append is not fenced (as before). The execute handoff (`land`) was cut from this release: a stalled execute run is still pushed and reported by hand.

**Update.** Nothing to do. A review handoff in flight from the previous version is retried through the guard.

**Details.** Plan `docs/analysis/2026-12-15-publish-step.md`; the execute handoff (#556) stays open.

**Changed sections.**
- `scripts/process/dispatch.py`, `scripts/process/_dispatch_codex.py`, `scripts/process/publish_guard.py` (new), `docs/process/tower.md` (# The tower — situation table for parallel work; ## Dispatch and the model policy)

## v2.133.0 — Clearer instructions: worked invariants, observable-result review wording, intended visual hierarchy · 2026-12-15

**Why.** The third roadmap release, about first-solution quality. Several process instructions told models *how* to work instead of *what result to show*. Some repeated a rule on the same route, and some were blanket directives ("fix every major") that cost rounds without catching more. Invariant decisions had no worked example of reuse, so two plans could pin the same rule with different tests. Visual work had no stated hierarchy, and the implementer saw the render only at review.

**What changes.**
- [recommended] Review and refute wording states the observable result. The first round reads "Follow the review route; check its tier first and stop on mismatch. Then effects and counterexamples. Name every blocker." on every entry path, including the supervised Codex prompt. The Tier 2 brief varies one causal condition after the first confirmed failure. `PATTERN` names the cause and owner shared by confirmed findings. The plan checklist asks for each consumer hit grouped by shared decision, with a case where outcomes differ.
- [recommended] The fix-round prompt reads "Fix blockers first. Fix majors in scope or justify residuals." and asks to compare the first differing effect before and after the repair. The blanket "fix every major" directive is gone. The delta round names its full-review escalation once.
- [recommended] Execute adapters: diagnose failed methods and try permitted equivalents. Only a block or a hold *that stops this work*, or a contradiction, ends in `DECISION NEEDED`. An integration-only hold does not stop building and review.
- [recommended] Invariants: the design template's worked example keeps "at most one open review", names both submit outcomes, a forbidden row and an equivalent caller reusing the proof. The ADR template's `invariant` type names result, owner and distinguishing case, and criteria and transitions touching the rule cite the record and reuse its test.
- [recommended] UI: the design template states reading order, grouping and emphasis, and delegates with the approved reference or the task intent and constraints. D8 asks the implementer to inspect the most revealing required AFTER early and reuse it while current. Quick reaches D8 on every adapter. The D9 keys read "visual hierarchy leads to the primary action", "each control's effect is clear, with labels and grouping where needed" and "captured states are visibly distinct and unambiguous". R5 cites applicable rule files only (`rules: n/a` stays valid). The design-contracts precedence names repository values as governing.

**Effect.** Models get shorter, result-shaped directions on each route without losing a protection: every replaced sentence keeps its protected failure for the same reader (protection map in the details).

**Known limitations.** The wording ships without an offline proof of effect (owner decision). Several routes still grow by a few words (about 0.5–2 %), and D8 names one extra early inspection by the implementer. The critical hold is unchanged: residual R9 (a critical draft lowered before review and renamed so that git does not pair it at 50 %, after a post-review squash) stays open. Its fix was cut after code review and is re-planned. The #551 fix (writer guard and explicit clear command) is not in this release. Until it comes, use the existing route: a pass at round N+1 outranks the round-N blocks. Never type `--round` by hand on a new head. The reviewer-independence decision (#554), JSON reviews, remote workers and the automatic fallback come later.

**Changed sections.**
- `scripts/process/dispatch.py`, `scripts/process/_dispatch_codex.py`, `scripts/process/make_review_bundle.py`, `scripts/process/ui_evidence.py`, `docs/process/adr/template.md`, `docs/process/definition-of-ready-and-done.md`, `docs/process/design-template.md`, `docs/process/refute.md`, `docs/process/review-checklist.md`, `docs/process/testing.md`, `docs/process/verification-independence.md`, `docs/process/workflow.md`, `docs/process/modules/design-contracts.md`, `.claude/commands/execute.md`, `.agents/skills/execute/SKILL.md`

**Update.** `template_update.py` as usual.

**Details.** [docs/analysis/2026-12-14-v2.133-first-pass.md](docs/analysis/2026-12-14-v2.133-first-pass.md) with the [protection map](docs/analysis/2026-12-14-v2.133-protection-map.md); #372, #552, #553.

## v2.132.0 — Real world: a tighter critical hold, measured review independence, counted lanes and nightlies, and a single-family way out · 2026-12-14

**Why.** The second roadmap release. The critical hold could still be released by a draft lowered before review, a missing reviewed commit or a deleted plan. Review independence was only declared, not measured. Lane attempts, train wall time and the nightly full suite were not counted, so the roadmap's train goal had no baseline. When Codex and Antigravity were both unavailable, a review stalled until someone wrote the skip by hand.

**What changes.**
- [required] The critical hold checks every readable plan version in the incoming history. A missing reviewed commit holds its work; the owner exit is `owner_questions.py confirm --missing-pin <head> --work <work>` (preview, then repeat with `--digest`). A deleted or renamed critical plan stays held until restored with a lower risk line and `confirm --risk`. Merging the integration branch can inherit a hold; the owner's confirmation or a rebase clears it. A plan that never carried a critical or invalid risk line behaves as before, also when it is renamed.
- [required] Issue, PR, comment and commit text is data: a source of requirements only. Plan reviews ask which component owns each product property the plan relies on.
- [recommended] Fresh renders and `copier update` drop the default extra Tier 3 plan review. To keep it, set `review_routing.plan_review_also` to `{"from_tier": 3, "harness": "claude"}` in `docs/process/model-policy.local.json`.
- [recommended] The gate sentinel reads both gate-log generations and restores weak gates when one is unreadable.
- [optional] With telemetry: `process_kpis.py independence` counts cross-family, same-family, declared and unknown review launches. `observe_events.py record` and `process_kpis.py runs` handle run, invariant and nightly rows by attempt; `outcomes` computes device ACs over the frozen cohort.
- [optional] After a recorded Codex or Antigravity unavailability, the tower shows `review-fallback-available`, and the steward or owner runs `dispatch.py fallback --work <id>` (`--plan-review` for a plan review). It commits the reasoned skip and starts the same-family review. It refuses on a block in range, a stale row or an unknown author family.
- [optional] `waste` and `train-phases` show lane attempts, abort causes, median and p90 wall time and not-green classes. Nightly jobs declared in `docs/process/kpi.json` report missed dates out of 14 and possible selection misses, also without a train (`test_select.py nightly --job NAME -- CMD`). The tower shows host repository state as `lane-repo`.

**Effect.** A critical story no longer slips past the owner through history or a missing review. Review independence, train time and nightly catches are measured with fixed definitions, the baseline for test selection, the next activation. A missing second model family no longer stalls review work.

**Known limitations.** After a post-review squash, a critical draft that was lowered before review and renamed in a way git does not detect can still pass; the fix comes in the next release. Full automatic single-family review, remote workers and JSON review output come in the next release. Gate-event rule ids and the `review-family` gate are deferred.

**Changed sections.**
- `scripts/process/critical_hold.py`, `scripts/process/check_review.py`, `scripts/process/owner_questions.py`, `scripts/process/dispatch.py`, `scripts/process/_dispatch_codex.py`, `scripts/process/tower.py`, `scripts/process/observe_events.py`, `scripts/process/process_kpis.py`, `scripts/process/gate_modes.py`, `scripts/process/form.py`, `scripts/process/train.py`, `scripts/process/test_select.py`, `scripts/process/lane.py`, `docs/process/model-policy.json`, `docs/process/mandatory-rules.md`, `docs/process/refute.md`, `docs/process/tower.md`, `docs/process/train.md`, `docs/process/testing.md`, `docs/process/optimization.md`, `docs/process/verification-independence.md`, `docs/process/news.md`, `AGENTS.md`, `CLAUDE.md`, `.claude/commands/{plan,review,execute,prime,tower}.md`, `.agents/skills/{plan,review,execute,prime,tower}/SKILL.md`, `.github/prompts/{plan,review,execute,prime}.prompt.md`

**Update.** `template_update.py` as usual. If you want the Tier 3 extra plan review back, set it in `model-policy.local.json` (above).

**Details.** [docs/analysis/2026-12-11-v2.132.md](docs/analysis/2026-12-11-v2.132.md) with its parts [hold](docs/analysis/2026-12-11-v2.132-hold.md), [trust](docs/analysis/2026-12-11-v2.132-trust.md), [fallback](docs/analysis/2026-12-11-v2.132-fallback.md) and [lanes](docs/analysis/2026-12-11-v2.132-lanes.md); #313, #476, #477, #478, #488, #513, #516.

## v2.131.1 — A later plan-review round no longer lowers a critical risk unconfirmed, and doc-drift is green again · 2026-12-11

**Why.** A downstream plan review found that the critical hold took the risk from the latest plan-review round. When round 1 reviewed a plan at `risk: critical` and round 2 at `risk: low`, the hold was released without the owner's confirmation. After the v2.131 update, the doc-drift gate was red in every project without `product-evidence.json`, an optional file.

**What changes.**
- [required] The hold takes the highest risk any reviewed round saw. Lowering it still needs the owner's `owner_questions.py confirm <work> --risk`. The tower shows such a plan as `downgrade-unconfirmed`.
- [recommended] The weekly guide names `product-evidence.json` as optional, so doc-drift no longer reports it. A placeholder file created only for the gate can be removed.
- [optional] `docs/process/news.md` names the weekly step that renders the news (step 7).

**Changed sections.**
- `scripts/process/critical_hold.py`, `docs/process/news.md`, `docs/process/improvement-weekly.md`

**Update.** `template_update.py` as usual.

**Details.** [docs/analysis/2026-12-11-v2.131.md](docs/analysis/2026-12-11-v2.131.md).

## v2.131.0 — Truth: passive measurement, strict forms in shadow, and a hold for critical stories · 2026-12-11

**Why.**
- **Measurement.** The roadmap v2.131–v2.135 measures whether the process builds the right thing and builds it right, and it must not tune itself on one project's history. Until now, attest refusals, owner effort, shipped defects and review yield could not be counted with fixed definitions, so no later change could be compared with a baseline.
- **Forms.** v2.130 brought form helpers, but new plans and review reports could still be written by hand with form errors. A table of acceptance criteria was not read reliably (#289), and a few issue-header and range shapes were refused for no reason (#291, #487).
- **Product.** A story that touches data, money or rights could land without the owner ever seeing concrete examples of what it should do. Nothing tracked each week whether the product actually got better for its main user.

**What changes.**

*Measurement (passive, nothing changes a decision)*

- [recommended] Use `process_kpis.py attest` to compare mechanical refusals per submission chain over UTC windows. Dry-run refusals and eligible armed bundle or push refusals count toward the rate. Monthly observations are clone-local and labelled `observed` when read.
- [recommended] Use `process_kpis.py owner-touch` to check owner effort per exposed issue. After `form-strict` is armed, the weekly report and the local tower evaluate completed UTC ISO weeks and show the owner the weaken command when a threshold is crossed. Loosening a gate stays the owner's decision.
- [recommended] After 25 qualifying product issues close following the update, run `process_kpis.py cohort freeze`, commit the cohort file, and verify it with `cohort check` before using it as activation evidence.
- [optional] Add `docs/process/kpi.json` to set the project's product and exclusion labels. By default `type:process` and `type:finding` are excluded.
- [recommended] Use `Introduced-by:`, `Duplicate-of:` and `severity:*` on bug reports. Existing `Introduced by:` links still count. `outcomes` counts each linked shipped defect once within 30 days of delivery, and reads device ACs waived at closure.
- [optional] Use `yield`, `waste` and `losses` to review findings, recorded train attempts and blocking owner wait. A wait that cannot be measured completely is reported as unavailable, with its reason, never as a partial number.

*Strict forms (ship in shadow)*

- [recommended] Create new plans with `form.py plan new` and new review reports with the bundle's `form.py report new` command. Existing unmarked files keep their legacy route.
- [required] Rename any project-defined gate named `form-strict` in `docs/process/gates.local.json`. The template reserves that name.
- [recommended] `form-strict` ships in shadow: it records what it would refuse and refuses nothing. Use `gate_modes.py status form-strict` to see the effective mode. Arming follows the roadmap's activation rule, after the critical hold's pilot.
- [optional] Acceptance criteria may use the documented list or table forms. Table recognition only adds obligations: attest still requires evidence for every criterion it required before.
- [optional] Record finding effects with `form.py finding effect` and criterion provenance with `form.py ac meta` (stored at `.process-work/<work>/ac-provenance.json`; the plan's seal stays intact).

*Product (one active hold, everything else in shadow)*

- [recommended] Declare `risk: low`, `risk: elevated` or `risk: critical` in the plan header, before the first line starting with `## `. A plan without it behaves as before. An unchanged older plan never holds.
- [required] Critical work is held before main until the owner confirms it. Record two or three distinct owner examples with expected outputs, map each to a live sealed criterion with a test, preview the digest with `owner_questions.py confirm <work> --examples`, and have the owner confirm it. The train, the armed train and finish enforce this. An invalid or conflicting risk value in a changed plan counts as critical; a downgrade needs `confirm --risk`.
- [recommended] The tower lists owner examples awaiting confirmation. The elevated hold runs in shadow only and counts what it would have held.
- [recommended] Use the weekly `process_kpis.py product` report for effectiveness, correctness and efficiency: select up to five landed features and record the owner's verdict.
- [optional] Add project evidence commands in `docs/process/product-evidence.json`. They run from a clean checkout at the integration revision.
- [optional] `process_kpis.py judge` shows evidence fill rates; `review_eval.py` writes unblinded calibration receipts that decide nothing.

*Tower*

- [optional] Locking the tower UI now also clears the flow metrics and the status lines at once, so nothing from the unlocked session stays visible until fresh data arrives.

**Effect.** From the update on, the process collects the numbers the roadmap is measured by (the baseline cohort, "Messpunkt Null"), with fixed definitions that mean the same in any project. Critical stories reach main only with the owner's confirmed examples. Every other new rule first shows, in shadow, what it would have changed.

**Known limitations.**
- Gate-log changes (rule ids, checked input, retention), real device runs and candidate runs come in v2.132.
- Observations are clone-local and monthly; their coverage is reported as `observed`, never complete.
- Targets read from one project's data are hypotheses for that project, not template defaults.

**Changed sections.**
- `scripts/process/observe_events.py`, `scripts/process/attest_codes.py`, `scripts/process/owner_touch.py`, `scripts/process/process_kpis.py`, `scripts/process/attest.py`, `scripts/process/tower.py`, `scripts/process/tower_ui.py`, `docs/process/optimization.md`, `docs/process/improvement-weekly.md`, `docs/process/modules/github-issues.md`, `.github/ISSUE_TEMPLATE/bug.md`
- `scripts/process/form.py`, `scripts/process/form_strict.py`, `scripts/process/gate_modes.py`, `scripts/process/gate_modes_core.py`, `scripts/process/gate_runner.py`, `scripts/process/pre_push.py`, `scripts/process/make_review_bundle.py`, `scripts/process/check_plan_structure.py`, `scripts/process/check_review.py`, `scripts/process/attest_evidence.py`, `.claude/commands/plan.md`, `.claude/commands/review.md`, `.agents/skills/plan/SKILL.md`, `.agents/skills/review/SKILL.md`, `.github/prompts/plan.prompt.md`, `.github/prompts/review.prompt.md`, `AGENTS.md`, `docs/process/workflow.md`
- `scripts/process/critical_hold.py`, `scripts/process/review_eval.py`, `scripts/process/train.py`, `scripts/process/finish.py`, `scripts/process/owner_questions.py`, `docs/process/tower.md`

**Update.** `template_update.py` as usual. Rename a project gate called `form-strict` if you have one. After 25 product issues have closed, freeze the baseline cohort with `process_kpis.py cohort freeze`.

**Details.** [docs/analysis/2026-12-11-v2.131.md](docs/analysis/2026-12-11-v2.131.md) with its parts [capture](docs/analysis/2026-12-11-v2.131-capture.md), [forms](docs/analysis/2026-12-11-v2.131-forms.md) and [product](docs/analysis/2026-12-11-v2.131-product.md); roadmap and baseline: [docs/analysis/2026-12-10-roadmap-baseline.md](docs/analysis/2026-12-10-roadmap-baseline.md); #289, #291, #310, #316, #317, #329, #487.

## v2.130.0 — Status from facts, resume after an owner answer, and form helpers for review reports · 2026-12-10

**Why.**
- **Status.** A merged branch kept its work slot when its worker branch was deleted on origin after the merge. A `blocked` report stayed in the tower long after newer facts had overtaken it, and it could carry no reason. After the owner answered a waiting question, the steward had to restart the phase by hand.
- **Forms.** Review reports and plans were written by hand and failed attest on form errors. A refusal did not say how to fix it, and the gate event recorded a pytest header instead of the failure.

**What changes.**

*Status from facts*


- [required] Project scripts that call `report.py blocked` must supply `--class` and a non-empty `--note`. Legacy report rows remain readable.
- [recommended] Use the WIP diagnostic to check why a merged branch still counts. Dispatch checks the reported head, every existing local or tracking tip and any worker tip listed by origin. A merged branch can free its slot after deletion on origin. An unreadable origin advertisement, an active plan or a `Refs #N` commit keeps the slot occupied. Intake continues to count without a verified merge snapshot.
- [recommended] Use the tower's stale-blocked finding to see the hold's age, superseding facts and who acts. The hold stays in force.
- [optional] The controller queues the same phase after the owner answers a pinned question and the waiting local session has ended. The queue checks the answer and report again at launch.


*Form helpers for review reports and plans*


- [recommended] Use `form.py evidence set` to replace the rows of one acceptance criterion in a marked review report. When adding or replacing a test reference, the writer checks the report's artifact head using attest's policy selection, including its fallback to the artifact base if the fork is unreadable.
- [recommended] Use the repair named by attest. `form.py skip` writes a reasoned record for the plan's work id, with `-plan` for a plan review. Use `form.py plan qualify` for eligible plan prose, then commit the edit and rebuild the bundle.
- [recommended] Use `--bundle` to take base and head from the review bundle. Set the report's verdict and run `attest.py --dry-run` with the same arguments and files as the final commit. Run the probe again after each edit.
- [recommended] Read the form rule or first meaningful diagnostic in the gate event's `reason` field. Form events also record affected paths.
- [recommended] Start a fix round through dispatch to receive the blocking review's report when exactly one committed report matches its work and reviewed artifact (#480).


**Effect.** The tower and the controller act on what has happened (merged, answered, ended) instead of on what a worker last wrote, and a form error costs one named command instead of a review round.

**Known limitations.**
- New review reports and plans written by hand are not refused yet; the strict form duty comes in v2.131.
- The resume after an owner answer covers local sessions only. Remote sessions stay with the steward (v2.132).
- A stale `blocked` never releases a hold by itself; only the steward or the owner lifts it.

**Changed sections.**
- `scripts/process/dispatch.py`, `scripts/process/tower.py`, `scripts/process/tower_ui.py`, `scripts/process/report.py`, `scripts/process/owner_questions.py`, `scripts/process/train.py`, `docs/process/tower.md` (Findings, worker protocol, dispatch), `docs/process/train.md` (where the train runs, migrate a separate train clone), `.claude/commands/tower.md`, `.agents/skills/tower/SKILL.md`
- `scripts/process/form.py`, `scripts/process/attest.py`, `scripts/process/attest_evidence.py`, `scripts/process/check_review.py`, `scripts/process/gate_runner.py`, `scripts/process/make_review_bundle.py`, `.claude/commands/execute.md`, `.claude/commands/plan.md`, `.claude/commands/report.md`, `.claude/commands/review.md`, `.agents/skills/execute/SKILL.md`, `.agents/skills/report/SKILL.md`, `.agents/skills/review/SKILL.md`, `.github/prompts/review.prompt.md`, `AGENTS.md`

**Update.** `template_update.py` as usual. Project scripts that call `report.py blocked` add `--class` and `--note`.

**Details.** [docs/analysis/2026-12-10-v2.130.md](docs/analysis/2026-12-10-v2.130.md) with its parts [status](docs/analysis/2026-12-10-v2.130-status.md) and [forms](docs/analysis/2026-12-10-v2.130-forms.md); #480.

## v2.129.0 — Owner questions with a veto window, stacked branches that keep their review, docs conflicts without a new review, D8 by plan, and fairer train blame · 2026-12-10

**Why.**
- **Owner questions.** Every owner question stopped its session until the owner answered, even when the decision could be reversed later. The owner's availability, not the session, was the measured bottleneck.
- **Stacked branches (#540).** A branch stacked on a parent lost its review as soon as the parent was rebased or squashed before landing, although the landed change was the same.
- **Docs conflicts (#539).** A merge conflict resolved only in prose or images under `docs/` dropped the code review.
- **D8 (downstream #3282).** A bare-issue REVIEW line pulled an already merged earlier phase of the same issue into the UI-evidence check.
- **Train blame (#535).** A red train run could blame a passenger whose change does not reach the red test, and the train log did not keep the failure text.

**What changes.**

*Owner questions with a veto window (Q)*

- [recommended] **A reversible owner question no longer waits for the owner.** In brainstorm, plan and execute (not quick) the worker passes the owner form (frame, options with their effect, recommendation, reversible yes/no) to `scripts/process/owner_questions.py ask --plan <plan> --file <file>` (or `--stdin`). It writes the question into the plan's `## Decisions` and commits the plan. A well-formed question that the worker declares reversible, whose text names no owner step or irreversible class (cap, waiver, exception, release, budget, goal/scope, data and migrations, secrets, cost, deploy, publication, owner-approved basis) and whose branch changes no protected path, proceeds on the recommendation with a veto window. Everything else waits as before. The merge does not wait for the window. `ask` judges with the project's policy from the main checkout, never the branch's copy; if that policy cannot be read, the question waits. Asking the same question again reports its state: exit 3 while it waits, exit 2 (refused) once the owner vetoed it, exit 0 when it proceeded or was answered.
- [recommended] **The owner answers or vetoes by question id.** `owner_questions.py veto <id> --text "…"` or `answer <id> [--option <L>] --text "…"` (`--via session|bridge|…`) are the only writers of a q-id `owner` line. Such a line never counts as a round cap, a review waiver or an owner decision in the attest evidence.
  - A veto before the merge writes a rework line. Train and `finish.py` hold the branch, and the controller returns the phase to a fresh session once the running one has ended. A veto never moves a session forward past its plan review and gates. The rework session marks the line answered as `DECISION NEEDED <date> rework (answered <date>): …`; any other spelling reads as malformed.
  - A veto after the merge creates a local branch `owner-veto/<id>` with a follow-up plan; nothing is reverted automatically. Once the follow-up merges, the decision stays vetoed and a second veto with other words is refused.
  - A veto after the window is recorded and marked `(late)`.
  - A `veto` or `answer` on a plan the worker is still editing waits 30 s and then exits 4. The message says the veto or answer was NOT recorded and gives the retry command with the same `--via`.
- [recommended] **The tower shows what was decided on the recommendation.** A new `vetoable` section (text, JSON and the LAN view box "Decided on the recommendation") lists each proceeded question with its options, the chosen one, the window, merged or not, and the commands. New findings: `owner-veto-followup`, `owner-veto-raced`, `owner-veto-held`, `proceeded-touches-protected`.
- [recommended] **The controller returns a vetoed phase on its own.** Two new rows: `owner-veto.return` requeues a vetoed phase once its session has ended. `owner-proceed.blocked` converts a worker's `blocked` report into a proceed once, when its only open question is one reversible question spelled exactly `- DECISION NEEDED <date> owner:`; any other spelling stays with the steward. `dispatch.py state` and the tower's `controller` section show when and why the steward holds a vetoed branch (actor `steward`, reason `owner-veto`). An unreadable fact shows as `unknown: <why>`.
- [recommended] **The steward gets one complete command for a held veto.** `owner-veto-held` appears only when the controller will not return the phase itself: no dispatch record, a rework that ended with its line open, an `unknown` or `remote` record, or unreadable reports. Its advice (also in `command`) is the `dispatch.py queue add` line the controller would queue, with tier, branch and the owner's words of every open veto of that phase. It starts with `dispatch.py stop <branch> &&` only when the local session has positively ended. For a remote session, or one that may still run, it first says to stop or check that session on its host.
- [required] **A steward's `blocked` always stops the controller.** `owner-proceed.blocked` converts only the worker's own `blocked`: the line written from the branch's own checkout in the phase dispatch started. A steward's `report.py blocked --worker <branch>`, a line marked with the new optional `report.py --by steward`, and older lines without these fields are never converted. Without `--by`, reports are written exactly as before. `dispatch.py stop <branch>` stays the firm stop.
- [recommended] The tower no longer invites the steward to decide an owner veto's `rework` line; only the rework session marks it answered. `tower.md`, `/tower` and the antigravity tower skill say the same.
- [optional] **New policy keys** `owner_veto_hours` (default 24, 1–336) and `owner_veto_words` (extra words that always make a question wait). Absent keys change nothing; invalid values are refused at load. The controller reads them from the project root.
- [optional] The flow panel counts proceeded and vetoed questions; a quoted owner line (`owner ("…")`) now counts as an owner decision there. Worker grants include `owner_questions.py ask` for brainstorm, plan and execute; `veto` and `answer` are never granted to a worker.

*Stacked branches keep their review (#540)*

- [recommended] **A stacked branch keeps its review after its parent lands.** A full-round REVIEW line whose base is the parent's tip stays valid when the parent was rebased or squashed before it landed and the landed change is provably the same: an equal canonical patch digest of a landed first-parent span on the remote-tracking integration ref, the change still there, and the child's reviewed head has not merged the integration branch since. No force-push, no new branch, no new review. The gate (`check_review.py`) and train boarding read it. A parent that gained commits and landed them in one squash or merge, a landing edited or reverted on main, a local-only `main`, a shallow clone or grafted history still refuse as before. `docs/process/commits.md` describes the rule.

*Docs conflicts keep the review (#539)*

- [optional] **A merge conflict resolved in prose or media under `docs/` no longer drops the code review.** After a merge of main or a rebase, the review gate, `finish` and train boarding keep the review for an in-place content conflict in a `docs/` file of an inert type (Markdown, reStructuredText, AsciiDoc, PDF, images, audio, video). The push prints a note, and the gates still run on it. Still reviewed: `docs/process/**` (ADRs included), records, Spec Kit plans and specs, registry files, every rename, copy, add/add or modify/delete conflict, a file that is not a regular file on every side, a leftover conflict marker and a criss-cross merge base. Paths outside `docs/` need `areas.inert` on the integration branch, as before.
- [recommended] **Projects whose `docs/` are built or tested opt out** with `"docs_conflict_review": true` in `docs/process/testing.local.json`. The key wins over `areas.inert` and counts on either side. A broken or unreadable configuration on either side also means no exemption. Commit the key in its own commit after the updated scripts are on the integration branch: older scripts reject unknown keys.

*D8 judges the reviewed plan (downstream #3282)*

- [required] **A bare-issue REVIEW line no longer pulls a merged sibling plan into D8 when that is provably safe.** For a Tier 2+ `REVIEW work=<issue number>` line that several plans declare, `ui_evidence.py` leaves out an already merged sibling plan when all of these hold: the sibling stood on main at the fork point and the push leaves it unchanged; a plan of the same issue that the push changes is judged with real evidence (no `ui-check: n/a`) at the same or a higher tier; all pushed UI lies within that plan's ownership as declared on main; and the push carries no screenshots or review report for the sibling. In every other case all matched plans are judged as before (fail closed). Nothing to do in projects.
- [recommended] A bare-issue REVIEW line that matches several plans is now named in a note (D8 and the review gate). Notes only, nothing blocks.
- [optional] Prefer `work=<plan slug>` over a bare issue number when one issue has several plans (phases).

*Fairer train blame (#535)*

- [recommended] **A red train run blames a passenger only when its change reaches the red test.** When bisection names an offender whose own diff provably reaches no red test (by the `train_select` map, as the armed selection reads it), the train runs it once alone. Red alone: blamed as before. Green alone: not blamed, it rides the next train, and the train row lists it under `unattributed`. A tip left unattributed once is blamed the next time. Wherever reach is unknown, the train blames exactly as before. A red tree is never merged. Projects without `train_select` and `red_ids` see no change.
- [optional] **The train log keeps the failure text.** Every train command that does not end green (also when killed at its timeout) writes the last 200 lines (at most 32 KiB) of its output into the local run log under `<git-common-dir>/process-train/`, cleaned of escape and control characters.

**Known limitations.**
- Q: after the owner answers a question that waited (irreversible), the session is not resumed automatically; the steward requeues it. This follows in v2.130.
- Q: a decision whose work is already merged can only be vetoed, not confirmed. Two vetoes in different phases of one branch give two findings. Two simultaneous `veto` calls on the same question are not serialised.
- #540: with a fast-forward landing, a commit the parent gained after the child forked reads as a separate later landing, and the child keeps its review (its content is still judged by the coverage check). A parent that landed by merge while the child already merged main ("S3") is still refused. The search for the landed span is bounded; past the bound the line is refused. In those cases, rebase the child onto the integration branch.
- #539: a later edit of a resolved doc in a commit of its own is not told apart from the resolution.
- D8: only the first leg of a push or train can narrow. A train passenger with a bare-issue REVIEW line that does not ride first may still be asked for the merged sibling's evidence; write `work=<plan slug>` there.
- #535: the reach rule trusts the selection map as far as the armed selection does; a wrong map can misattribute a red but never merges one. A single non-reaching passenger that is red twice under load is still blamed.

**Effect.** Reversible owner questions no longer stop the work; the owner reviews them when available and can still send the work back. Stacked branches, docs-only conflicts and phased issues no longer cost a new review or evidence for work that is already reviewed, and a red train names the change that actually broke the test.

**Changed sections.**
- `scripts/process/owner_questions.py` (new), `scripts/process/dispatch.py`, `scripts/process/finish.py`, `scripts/process/tower.py`, `scripts/process/tower_ui.py`, `scripts/process/report.py`, `docs/process/tower.md`, `.claude/commands/tower.md`, `.agents/skills/tower/SKILL.md`
- `scripts/process/check_review.py`, `scripts/process/train.py`, `scripts/process/quiet.py`, `scripts/process/testing_config.py`, `scripts/process/ui_evidence.py`, `scripts/process/attest_evidence.py`, `docs/process/commits.md`, `docs/process/train.md`, `docs/process/testing.md`, `docs/process/review-checklist.md`
- `docs/process/workflow.md`, `AGENTS.md`, `.github/copilot-instructions.md`

**Update.** `template_update.py` as usual. Projects whose `docs/` are built or tested add `"docs_conflict_review": true` afterwards (see above).

**Details.** [docs/analysis/2026-12-09-v2.129.md](docs/analysis/2026-12-09-v2.129.md) and its part plans; #535, #539, #540.

## v2.128.0 — A controller transition table, review passes through origin, hold reasons, and an armed merge train · 2026-12-09

**Why.**
- **Controller.** The autopilot chain was spread over branches in `dispatch.py`, the tower and the steward could not read why a session sat where it did, and `dispatch start` ran the gates in front of the caller.
- **Review passes from other hosts.** A review pass written on another host reached the train only when someone relayed it as a local report.
- **Held work.** A hold did not say whether it was a form error, an infrastructure failure or a judgement, and an ended phase the controller had not moved went unnoticed.
- **Merge train.** After the v2.127 comparison week the hours between a review pass and the merge were still the measured bottleneck.

**What changes.**

*Controller (C)*

- [recommended] **Read the controller's state with `dispatch.py state` or `tower.py --json --section controller`.** Both show, per session, the selected rule, the actor and the next pending check from the same declared transition table that drives the service tick. Behaviour is unchanged. An unreadable dispatch record shows as unknown and holds.
- [optional] **Queue a start with `dispatch.py start --enqueue`.** It records one deferred local launch attempt and returns; the service tick or `dispatch.py chain` launches it. Exit 75 means a busy lock. Remote handoff stays a foreground command.
- [required] **Repair a damaged start queue before using it.** Pause its writers, back up and repair the named file, then check with `dispatch.py state --json`. Reconcile a held or ambiguous attempt before dropping and resubmitting it.

*Review passes through origin (O)*

- [recommended] **Publish the full code REVIEW pass at the plan's tier.** A branch already in the train checkout, with one own active plan whose tasks are complete, can board on that published pass without a local `review-pass` report. Before landing, the train rechecks the published tip and the report snapshot; a change stops the batch.
- [required] **Keep reporting phase outcomes and holds through the usual worker workflow.** The controller still closes phases from those reports.

*Hold reasons and alarm (B)*

- [recommended] **Read the reason and actor of a hold with `tower.py --json` or the controller view.** Held findings carry a reason class (`form`, `infra`, `judgement`, `unknown`) and who acts (`controller` or `steward`). The text view shows the `held` line with its cause. A runner-confirmed blocking abort is retried once on the same commit by the service tick.
- [required] **Recover an interrupted or exhausted gate attempt only with the service timer paused.** See Update.
- [optional] **Tune the held alarm.** The tower marks a local session whose phase has ended, or cannot be checked, after its report is four hours old. Set `hold_alarm_minutes`, `PROCESS_HOLD_ALARM_MINUTES` or `--hold-alarm-minutes`.

*Armed merge train (A)*

- [optional] **Arm the train after the comparison week with `train.py arm --why "<reason>"`.** Arming needs seven days of comparisons on seven UTC dates, one direct origin endpoint, `main` or `master` and no preboard. The departure leg also needs the `git_hooks` guard and a committed `merge_suite`. It (`service_tick.py --leg depart`) takes one passenger with an independent attested pass at its exact tip, runs fresh gates and one full merge suite in a staging checkout and pushes under a lease on the base. Migration, data and secrets paths are held over the whole history. Deploy stays the owner's. `train.py arm --status` and `train.py disarm` check and revoke it; the tower shows `train-armed` and `train-arm-unknown`. Without arming nothing changes.

**Known limitations.**
- After a successful armed departure no `done` report is written, so the four-hour held alarm can fire on a session that is already merged (armed projects only).
- Form failures are not yet returned to their writer automatically. The steward sends them with `dispatch.py say` (plan) or passes the review report with `--ref` (code). This follows in v2.129.
- Phase ends are still taken from worker reports, not derived from origin, and attest flags are not filled from the dispatch record. Boarding on a published pass covers one own active plan only.
- The armed train takes one local passenger per departure. Multi-passenger departures, preboard checks and origin-only branches use the manual train, and there is no dedicated train clone. A held offer is offered again each tick and held again, without departing.
- The held alarm covers local dispatch sessions only. A foreground `dispatch.py chain` on a missing worktree still skips the gates, as before this release.
- Remote handoff, stricter cleanup before the chain and stricter checks of older record fields stay as they were.

**Effect.** The rule-based steps sit in one table that the controller runs and the steward and tower read, and a start can be queued instead of waiting for the gates. Reviews on other hosts reach the train on their own, holds say who acts, and an armed project can merge a reviewed branch without a manual departure.

**Changed sections.**
- `docs/process/tower.md`, `.claude/commands/tower.md`, `.agents/skills/tower/SKILL.md`, `scripts/process/dispatch.py`, `scripts/process/tower.py`
- `docs/process/train.md`, `scripts/process/train.py`, `scripts/process/service_tick.py`, `scripts/process/pre_push.py`, `scripts/process/report.py`, `scripts/process/check_review.py`
- `scripts/process/blocked.py`

**Update.** `template_update.py` as usual.

- An overlay anchored to the tower guide's heading "Project step for a systemd user timer" must use the new heading "Project step for systemd user timers".
- Before recovering an interrupted or exhausted gate attempt, pause the service timer, let the active tick finish and confirm the old runner has stopped. Repair the checkout and run foreground `dispatch.py chain` with the runner present for a fresh verdict.
- To arm the train, add the departure service and timer from the tower guide (`process-train-PROJECT` on `--leg depart`) with `PROCESS_TRAIN_HOME` set in both units. Run `train.py arm --why "<reason>"` on a terminal in the train checkout with the owner's consent and confirm with `arm --status`. Unset inherited Git repository variables such as `GIT_ALTERNATE_OBJECT_DIRECTORIES` for the armed service. A refused attempt leaves its `train/armed-<stamp>` checkout and ref; remove them and land the passenger with the manual train.

Details: [Plan](docs/analysis/2026-12-08-v2.128.md) with its parts [controller](docs/analysis/2026-12-08-v2.128-core.md), [review passes through origin](docs/analysis/2026-12-08-v2.128-origin.md), [hold reasons](docs/analysis/2026-12-08-v2.128-blocked.md) and [armed train](docs/analysis/2026-12-08-v2.128-arm.md).

## v2.127.0 — Checked forms, train comparisons, test selection, and time to production · 2026-12-08

**Why.**
- **Plan and review forms.** Hand-written criteria and report headers could fail late, and a project copy of a checker could disagree with the template gate.
- **Dispatch and the merge train.** Autopilot needed a session or a manual trigger, and projects had no record of when an automatic train would have departed.
- **Test selection.** Shadow runs showed what could narrow, while the existing manual train still ran its usual full suite.
- **Time to production.** A merge did not show when a change reached production or where it had waited along the way.

**What changes.**

*Plan and review forms*

- [recommended] **Write criteria, evidence and review report headers with `form.py`.** The tool assigns criterion IDs in a sealed block, writes headers from the review bundle and validates changes to the report verdict. A bare AC reference in prose is no longer a criterion. The staged `form-check` hook checks changed plans and reports at commit when the git-hooks module is installed. Each rule has one checker, and the gate runner owns the template's `feature-registry` check. Existing legacy plans and reports stay readable.
- [required] **Move any local `feature-registry` override to its own gate name.** The gate runner now reserves `feature-registry` for the template checker.

*Autopilot timer*

- [optional] **Schedule autopilot with a systemd user timer.** Each tick runs the existing `dispatch.py autopilot` in a oneshot service, then invokes `train.py depart` in the existing train checkout if `PROCESS_TRAIN_HOME` is set. Exit 75 counts as contention. Hard failures show up in the unit status and journal.

*Train comparison week*

- [optional] **Collect a week of comparisons alongside manual departures.** `train.py depart` and offers after a confirmed review pass record whether the train would have departed, including candidates, migration/data/secrets paths that would be held, and lane or threshold waits. Comparison never stages, merges, pushes or deploys and supplies no gate evidence. A refused review-pass comparison is a note on stderr and dispatch closes the phase normally (L-Z4). Arming automatic departures is planned for v2.128 after the comparison week.

*Armed test selection*

- [optional] **Arm test selection for the existing manual train.** Selection applies only to `train.py run --push` through the standalone push guard. Use `test_select.py arm --without-evidence --why "<reason>"` to record explicit consent, `arm --status` to check arming and the full-run record, and `disarm` to switch it off locally. The nightly full suite is the safety net. A red nightly flags the suspect commits and forces the next non-quiet armed departure to run the full suite. A fresh green full run from the nightly or the train restores selection.

*Time to production*

- [recommended] **Open the tower's Work to production panel or run `tower.py --flow`.** See median and p90 from work start to production, waits at the plan and review handoffs, and time from main to production. The panel labels Git-based estimates and uses `deploy_record.py` for observed production endpoints. It shows reverts and recorded rework, owner decision counts and recorded token cost, plus shadow counters for skipped Tier 2 plan reviews and reviews after merge. These metrics feed no gates.

**Not in this release.** No-wait starts, the service ledger, stale-block alarms, dependency repair, a dedicated train checkout, automatic departures, cross-host boarding, and automatic rechecks of pushes that bypass the train.

**Effect.** Form errors surface at commit. Projects can collect evidence for automatic departures, shorten eligible manual train runs with a nightly full suite, and see where work waits before it reaches production.

**Changed sections.**
- `docs/process/journal-state-plans.md`, `docs/process/review-checklist.md`, `docs/process/modules/feature-registry.md`, `docs/process/modules/git-hooks.md`, `scripts/process/form.py`
- `docs/process/tower.md` (Findings, worker protocol, dispatch), `docs/process/train.md` (where the train runs, migrate a separate train clone), `scripts/process/service_tick.py`, `scripts/process/train.py`
- `docs/process/testing.md`, `scripts/process/test_select.py`
- `docs/process/modules/telemetry.md`, `docs/process/optimization.md`, `scripts/process/deploy_record.py`, `scripts/process/process_kpis.py`

**Update.** `template_update.py` as usual.

- If a local gate overrides `feature-registry`, move the extra check to its own gate name and point project instructions at the template gate runner. Keep the existing mode history. Check registration with `gate_runner.py --list` and effective modes with `gate_modes.py status`, and record any intended mode change under the appropriate name. If the project owns its pre-commit config, copy the `form-check` entry, install the pre-commit stage and verify with `pre-commit run form-check` on the intended staged files.
- To schedule autopilot, install the timer and oneshot from the tower guide under the dispatch account on the dispatch host. Set the controller paths and `PATH`. For the comparison week, point `PROCESS_TRAIN_HOME` at the existing integration checkout sharing the controller's Git common directory. Unset it on dispatch-only hosts. Keep `SuccessExitStatus=75`. Verify and reload the units, check an idle tick and its new comparison row, then enable the timer. Verify its schedule and check the service status and journal. Review one week of rows against manual use, then disable the comparison schedule.
- To enable test selection, update main and every train and gate checkout first. Commit `train_select` in `docs/process/testing.local.json` separately from the template update. Set `select_stacks`, `full_paths` with tracked literal roots, and `full_stages`. Configure `merge_suite` and `merge_scope`, ensure the suite writes its stage list and timing markers, and wrap recipes that may narrow with `test_select.py exec`. Install the standalone guard with `install_hooks.py` in the existing train checkout. Schedule `test_select.py nightly` there and check `nightly --status`. Point the tower there too. Once the key is on the integration branch, arm with the owner's explicit consent and verify with `arm --status`. Use `shadow-report` to inspect available observations. Deploy only commits covered by a green full run.
- With telemetry enabled, record the currently deployed SHA once if known, then run `uv run scripts/process/deploy_record.py add --commit "<deployed sha>"` after each successful production deploy. Otherwise the first recorded success sets the baseline. Verify with `deploy_record.py last` in the same Git common directory the tower reads. Report recording errors as warnings independently of the deployment result. Projects without a deploy step can set `"deploy": false` in their mandate and use time to main.

Details: [Plan](docs/analysis/2026-12-08-v2.127.md) with its parts [plan and review forms](docs/analysis/2026-12-08-v2.127-form.md), [autopilot timer](docs/analysis/2026-12-08-v2.127-service.md), [train comparison](docs/analysis/2026-12-08-v2.127-train.md), [armed test selection](docs/analysis/2026-12-08-v2.127-selection.md) and [time to production](docs/analysis/2026-12-08-v2.127-measure.md).

## v2.126.0 — Umbrella packages, more focused reviews, and a process risk register · 2026-12-07

**Why.**
- **Umbrella packages (#494).** When parallel changes shared files or a contract, the lead had to coordinate which branch could edit which files and which part could land first.
- **Review calibration (#486).** Plan reviews could keep circling around findings that could be carried forward. Small fixes after a passing Tier 2 review could require another review of the entire branch.
- **Process risk register.** Accepted risks were spread across archived plans and review reports, making them easy to miss when changing the same files or preparing a deployment.

**What changes.**

*Umbrella packages (#494)*

- [optional] **Register an umbrella on the integration branch.** Give each part its own issue, branch, plan and file ownership. Supply `--umbrella <stem> --part <id>` to `dispatch.py start`. Push and finish enforce open reservations, and `finish.py --apply` lands each part separately. Once all parts close, archive the umbrella in a separate lead finish.
- [optional] **See part status, recorded review rounds and local runtime in the tower's `umbrellas` section.** Dispatch and the tower read committed integration policy from a feature checkout. Set `rounds=` to stop local starts once the part reaches that many blocking code-review rounds. Dry runs check the starting commit too. Malformed code fences that obscure declarations cause the affected checks to stop.

*Review calibration (#486)*

- [required] **Update the installed readers on gate, train and worker checkouts before `attest.py --plan-review` writes blocks with `phase=plan`.** Existing records need no migration.
- [recommended] **Use the shared blocker scale and steward handoff.** Two qualifying blocks on distinct reviewed commits of the same active Tier 2 or Tier 3 plan cap its first review phase. The committed revision can proceed through the normal plan gates without an owner decision. Code review and integration tests still apply.
- [recommended] **Use one independent report and a matching local merge-suite certificate for eligible Tier 2 product code.** For code reviews, the default `ROOT-CAUSE` and class-test requirements apply to Tier 3 and gate code.
- [recommended] **Review a qualifying Tier 2 fix as a delta.** A reviewer from a different model family can review up to 50 added and deleted lines in total against the latest full-range pass. The report header must name both commits and the merge-suite certificate must match the fixed commit. Use a full-range review for excluded changes such as gate code or suite inputs, and for any further edit after a delta pass.
- [optional] **Add stable labels, backticked paths and applicable tags to residual findings.** Keep residuals in the plan or review records. An existing correctness or security defect on the main line still follows the normal issue process.

*Process risk register*

- [recommended] **Check open risks where you plan work and deployment.** The register brings residuals, documented deviations and accepted findings from merged records into execute briefs, the CLI and browser tower, and the integration-base preview in `train.py plan`. Share the scoped preview with the owner before deploying. `tidy.py` retains records of risks and their closure.

*Process artifacts*

- [optional] **Read the analysis of moving heavy process artifacts out of the product repository.** This release adds the analysis document only, with no change in behavior. Implementation is for a later release.

**Effect.** Related parts can land separately under a shared file policy. Review effort follows the risk of the change, and accepted risks are visible when the affected files are changed again or a deployment is prepared.

**Changed sections.**
- `docs/process/umbrella.md`, `docs/process/tower.md`, `scripts/process/umbrella.py`
- `docs/process/verification-independence.md` (“What blocks, and when the rounds stop” and “Tier 2 post-pass delta”), `docs/process/refute.md`, `scripts/process/attest.py`
- `docs/process/risks.md`, `scripts/process/risks.py`, `tidy.py`, `train.py`

**Update.** `template_update.py` as usual. Complete the reader rollout above before writing marked plan-review blocks. The risk register needs no project configuration. Projects that opt into umbrella packages land the first umbrella on a dedicated lead branch with `finish.py --apply` against the origin default branch.

Details: [Plan](docs/analysis/2026-12-07-v2.126.md) with its parts [umbrella packages](docs/analysis/2026-12-07-v2.126-umbrella.md), [review calibration](docs/analysis/2026-12-07-v2.126-calib.md), [risk register](docs/analysis/2026-12-07-v2.126-register.md) and [process artifact analysis](docs/analysis/2026-12-07-v2.126-analysis.md).

## v2.125.0 — Live try-outs, a frontend lane, and remote scoped push checks · 2026-12-07

**Why.**
- **Live try-out and frontend lane (#528).** A small change to fonts or layout could take hours to land, even when the owner could judge it in seconds and the backend stayed unchanged.
- **Remote scoped push checks (#512).** Local load could repeatedly time out the scoped tests on a branch push while the project had a remote test machine available.

**What changes.**

*Live try-out (#528)*

- [optional] **Try a frontend change in a running preview.** Start with a Tier 1 stub plan and use a Git stash to switch between before and now. When the owner says to keep the change, commit the frontend edit and screen captures together, then record the owner's live acceptance in the stub.
- [recommended] **Check the kept record with `live.py accept --check --show-frontend-lane`.** The extra line reports path and configuration eligibility. A lane miss takes the ordinary route at the tier the change requires, for example Tier 2 for a shared token change.

*Frontend lane (#528)*

- [optional] **Enable `frontend_lane` for frontend-only changes.** Product edits must stay within the declared frontend paths and leave the API contract, dependencies and their manifests and lockfiles unchanged. Exclude authentication, permission checks and raw HTML sinks.
- [required] **Carry the owner's `LIVE-ACCEPT` and one passing fast Gemini code review.** Keep the Tier 1 stub active and preserve the original commit chain. The lane checks the declared before and after screen captures, refuses a moved base and archives the stub in staging.
- [recommended] **Run `train.py run --frontend-lane` for one eligible branch.** The train runs the configured build, type checks and frontend tests. Add `--push` to publish through the installed push hook. For the exact qualifying integration update, the hook runs the process gates and reruns the frontend suite fresh, without reading or writing stamps or certificates. Deployment stays a project step.

*Remote scoped push checks (#512)*

- [optional] **Set `"scoped_lane": "full"` to run a branch push's scoped test stage on the remote `full` queue.** The push hook hands the selected command to `lane.py run --expect-head` with the pushed commit. The routed stage bypasses stamps and certificates.
- [recommended] **On exit 75, follow the push diagnostic.** Check `lane.py status` and `lane.py doctor --lane full` and retry, or set `PROCESS_LANE_HERE=1` to run the ordinary checks locally.

**Effect.** The owner can compare and approve a small frontend edit in the preview, and an eligible change can land and publish after the frontend checks. Projects with a supported remote queue can move scoped branch-push tests off the developer machine.

**Changed sections.**
- `docs/process/modules/live-preview.md` (Try-out round), `scripts/process/live.py`
- `docs/process/train.md` (Frontend lane), `docs/process/testing.md`, `scripts/process/frontend_lane.py`, `train.py`, `testing_config.py`
- `docs/process/testing.md` (Scoped branch pushes on remote `full`), `scripts/process/pre_push.py`, `lane.py`

**Update.** `template_update.py` as usual. Put new project configuration in a separate commit after the updated scripts reach the integration branch and every train or gate checkout that reads it.

**Migration.**
- [required] **If opting into the frontend lane** commit `ui_live_acceptance: true` and the `frontend_lane` policy in `docs/process/testing.local.json`. Declare the path boundaries, screen IDs and suite command. Install the project's pre-push hook before using `--push`.
- [required] **If opting into remote scoped checks** provision the same supported remote `full` queue that the train uses and verify it with `lane.py doctor --lane full`. Push the opt-in or a subsequent policy change with `PROCESS_LANE_HERE=1` and integrate it before routing branch pushes.

Details: [Plan](docs/analysis/2026-12-06-v2.125.md) with its parts [try-out](docs/analysis/2026-12-06-v2.125-tryout.md), [frontend lane](docs/analysis/2026-12-06-v2.125-lane.md) and [remote scoped checks](docs/analysis/2026-12-06-v2.125-remote.md).

## v2.124.0 — One report ledger for the merge train, live acceptance across integration merges, and supervised live previews · 2026-12-06

**Why.**
- **Train ledger (#509).** A train in a separate clone could miss worker reports, holds and approvals recorded in the main checkout.
- **Live acceptance (#520, part 1).** Merging the integration branch could invalidate an owner's acceptance even when the owner would see exactly the same screens.
- **Live preview (#522).** Starting and stopping a live preview, checking its exposure and keeping track of its deadline were manual jobs.
- **Scoped test selection (#503).** A changed submodule commit could be hidden from local test selection by `ignore = all` in `.gitmodules`.

**What changes.**

*Train worktree (#509)*

- [recommended] **Run a dedicated train from a linked worktree of the main checkout.** It holds the integration branch and shares the report ledger, train lock and train history with the main checkout.
- [required] **A linked worktree that runs the train must be locked in Git.** The train also refuses to clear or reuse a staging path that it cannot verify as its own.
- [optional] **`"train_worktree": true` requires a locked linked worktree.** The train reads the declaration from committed HEAD.

*Live acceptance and preview (#520, #522)*

- [recommended] **A live acceptance can carry across an integration merge.** Both fork points must have the same committed UI policy with live acceptance enabled, UI files and judged after images must remain byte-identical regular files, and the original review range must have no outstanding usability veto. Changed symlinks or submodule pointers invalidate the record even when Git is configured to ignore submodule changes.
- [optional] **The `live_preview` module can supervise one Linux development workload.** It checks synthetic data, production ports and authentication settings, watches TCP listeners and stops the run on request or at its deadline. Heavy suites using the same local `full` lane lock wait while the preview is running. Manual start and stop remain the default.

*Scoped test selection (#503)*

- [recommended] **Local scoped test selection sees changed submodule commits** even under `ignore = all`, so the configured path mapping can select the tests responsible for that submodule.

**Effect.** The train and steward see the same holds and approvals. An integration merge that leaves the screens and their evidence untouched can spare the owner another live check. A supervised preview can release its test slot when the live window ends.

**Changed sections.**
- `docs/process/train.md` (opening, Boarding — computed, never claimed, The run, new Where the train runs), `scripts/process/train.py`, `testing_config.py`
- `docs/process/modules/live-preview.md` (What it ships, Before, Supervised start, Stop, Final checklist, Opt-in and daily check), `docs/process/live-preview.example.json`, `scripts/process/ui_evidence.py`, `live.py`, `live_supervise.py`, `lane.py`
- `scripts/process/check_review.py` (paths for scoped test selection)

**Update.** `template_update.py` as usual. Put new project configuration in a separate commit after the updated scripts reach the integration branch and every train or gate checkout that reads it.

**Migration.**
- [recommended] **For a train in a separate clone:** follow the steward-led [cutover](template/docs/process/train.md#migrate-a-separate-train-clone). Stop the old launchers, carry forward held commits and reissue active holds, then move the old clone aside and repoint the launchers to the locked worktree. Before enabling them, verify the hold inventory in the main checkout and run the documented cutover check. With an eligible candidate, `uv run scripts/process/train.py run --dry-run --force` must announce a dry-run departure.
- [required] **For a train already in a linked worktree:** run `git worktree lock <train-path>` if it is unlocked. Check that `git worktree list --porcelain` shows `locked` for that path.
- [required] **If opting into supervision:** commit the single-workload policy and a supported local `full` lane configuration on the integration branch. Run `git fetch origin`, update the work branch and run `uv run scripts/process/live.py preflight` before the first start. Check the printed lane lock against the lock the certifying runs use. Inspect any `unresolved` run for leftovers before clearing its state by hand.
- [recommended] **For supervised runs:** keep the printed run ID for `uv run scripts/process/live.py stop <run_id>`. Use `uv run scripts/process/live.py status` to check the run state.

Details: [Plan](docs/analysis/2026-12-05-v2.124.md) with its parts [ledger](docs/analysis/2026-12-05-v2.124-ledger.md), [accept](docs/analysis/2026-12-05-v2.124-accept.md), [supervise](docs/analysis/2026-12-05-v2.124-supervise.md) and [push](docs/analysis/2026-12-05-v2.124-push.md). The remote push gate (#512) moves to v2.125. Review of branches stacked on unmerged work (#520, part 2) moves to #455.

## v2.123.0 — A train that judges right: the base guard runs the base, and strict boarding from worker reports · 2026-12-05

**Why.**
- **Base guard (#524).** Before it blamed a passenger, the train meant to check that the integration base was green. A green remembered from an earlier run (a merge certificate, the suite memo, or a tree seen green) satisfied that check without running anything. When main had turned red outside the tree (a date, a host or dependency upgrade), the train blamed an innocent passenger.
- **Boarding from worker reports (#521, #523).** A `review-pass` report let a branch board even when a REVIEW block was committed after the pass, or when the pass came from an earlier, already merged review. A branch stacked on a held branch rode in with the held branch's commits.
- **Flaky tests (#515).** Two tests failed now and then: the migration capacity probe, where both fake jobs could pick the same resource, and the shadow worker's wall-cap test, which raced against `/proc`.

**What changes.**

*Base guard (#524)*

- [required] **Before a blame that rests on a remembered green base, the train runs the base for real.** That covers a base answered by a certificate, by the memo or by a tree seen green, and also a prefix judged green without a run. If the real base is red, the train stops as `base-red`; if its suite reads undefined (for example after a host upgrade), it stops as an environment problem. In both cases it blames nobody. A drop behind a prefix that really ran green is confirmed by that run and is reported as before. The cost: when it fires, one real base run per train.

*Strict boarding from worker reports (#521, #523)*

- [required] **A `review-pass` report boards a branch only with a fresh code review.** The covering pass must be one the branch adds over the base, its head must not already be in the base, and it must be a code review, not a plan review (`work=<id>-plan` while plan `<id>` exists). Each changed check keeps today's condition and adds the new one, so boarding can only get stricter.
- [required] **A standing REVIEW block refuses boarding.** It is judged against the pinned base and the branch with the same keys and ranking as the push gate: the branch's work, issues its commits claim, and plan ids of claimed issues. A later pass clears a block under the same key, so a plan block followed by a plan pass still boards.
- [required] **A branch that contains a held branch's head does not board** (`HELD_PARENT`). The check uses ancestry, outside the integration base; the integration branch itself is never a held parent. The refusal names the held branch and the way out (`report.py pushed --worker <branch>`, or rebase with `--onto`).
- [recommended] A read that fails refuses only the affected candidate, with a reason that names both pinned SHAs. A branch rebased after its review, whose reviewed commit is missing from the train checkout, is refused with that commit's SHA: fetch it, or review and attest the rebased branch again.

*Tests*

- [optional] The migration capacity probe's fake jobs pick their resource by their own stdout file, and the wall-cap test counts a process that vanished between two reads as reaped.

**Effect.** **Base guard:** a red main no longer costs an innocent passenger a `blocked` report. **Boarding:** a branch with a standing block, a stale pass or a held parent waits instead of turning the push red.

**Changed sections.**
- `scripts/process/train.py` (base guard, boarding)
- `docs/process/train.md`

**Update.** `template_update.py` as usual. No project steps are required. After the update, a branch that boarded through an old or merged pass, or that carries a held branch's commits, is refused with a reason that names the fix.

Details: [Plan](docs/analysis/2026-12-05-v2.123.md) with its parts [guard](docs/analysis/2026-12-05-v2.123-guard.md) and [boarding](docs/analysis/2026-12-05-v2.123-boarding.md); #515, #521, #523, #524. Deferred to v2.124: holds and approvals from the main checkout for a train in its own clone (#509; plan C did not converge and starts again from whether the clone is needed), the live mode (#522, #520), and the push gate on the remote lane (#512).

## v2.122.0 — Test selection on trial, owner live acceptance as the usability verdict, a live preview module, and train and lane fixes · 2026-12-05

**Why.**
- **Test selection (#378).** A train should take 10–15 minutes, and that needs a train that runs only the tests a change can reach. In v2.120 and v2.121 the integration review found a missed test each time, so selection could not certify yet.
- **Live acceptance (#519, #518; downstream pilot #3210).** When the owner had already judged a running instance live, the code review still owed a full usability block for the same screens. A plan's AC lines written as prose escaped the plan gate, and the AC ambiguity check compared against every plan on the branch.
- **Train (L-D1, #509).** A train drop could suppress a review session's own `blocked` report, and a hold check that raised before the push reported nobody.
- **Remote lanes (#516).** Pack files on a remote lane host grew without a warning.

**What changes.**

*Test selection on trial (#378)*

- [optional] **`select_shadow` turns on a trial run of test selection.** Each train round computes the selection beside the full suite and records whether it would have held every test that went red. The selection never changes which tests run, the verdict, the certificate, the deadline or a push. The work runs after the train lock is released, in a bounded background worker (load gate, time cap, memory cap, disk floor). `python3 scripts/process/test_select.py shadow-report` shows the result and whether the arming criteria are met; arming selection is a later owner decision.

*Owner live acceptance (#519, #518)*

- [optional] **`ui_live_acceptance: true` lets a recorded owner live acceptance stand in for the usability verdict** of a Tier 2+ UI change. The record is a `LIVE-ACCEPT` line in the plan; it counts only on the reviewed head, before the clearing pass, with no UI change after it. A `not usable` verdict from any review round still blocks, also after plan renames, issue changes and the archive move. The steward's daily line lists each acceptance (`ui_evidence.py today [--url …]`, acknowledged with `today --mark` after it was sent).
- [recommended] The AC ambiguity check compares only against plans whose screens the report names or that the reviewed range touches. A criterion moved to a follow-up issue is struck with `AC-<id>: moved to #<issue>`; the plan gate also catches AC lines written as prose.

*Live preview module*

- [optional] **New copier module `live_preview`**: a procedure and an example config for starting the project's own instance for an owner live check, and `live.py accept`, which writes the `LIVE-ACCEPT` line from git (head and screenshot ids). `accept --check` verifies the committed record.

*Train and remote lanes*

- [recommended] A train drop no longer suppresses a session's `blocked` report, and a hold check that raises before the push reports the dropped passengers and pushes nothing.
- [optional] `lane.py doctor` warns when a remote lane host holds more than 16 packs, shows the free disk, and prints the manual, lock-protected repack command to run as the lane user in a quiet window.

**Effect.** **Selection:** the evidence for a faster train builds up without loosening any gate. **Live acceptance:** a UI change the owner already judged live needs no second usability round. **Train:** a blocked session stays visible after a train drop.

**Changed sections.**
- `scripts/process/test_select.py`, `train.py`, `testing_config.py` (selection trial), `ui_evidence.py`, `attest_evidence.py`, `make_review_bundle.py`, `check_plan_structure.py` (live acceptance, AC checks), `dispatch.py` (L-D1), `lane.py` (doctor), `gate_runner.py`, `live.py` (module)
- `docs/process/testing.md`, `tower.md`, `journal-state-plans.md`, `definition-of-ready-and-done.md`, `review-checklist.md`, `verification-independence.md`, `modules/live-preview.md` (module), the tower command and skill, the agent instruction files (module list)

**Update.** `template_update.py` as usual. No project steps are required.
- A new key (`select_shadow`, `ui_live_acceptance`) goes in its own commit, after the updated scripts are on the integration branch and in every train or gate checkout; never in the same branch as the template update.
- With `ui_live_acceptance`: the steward sends the output of `ui_evidence.py today` to the owner and only then runs `today --mark`.

Details: [Plan](docs/analysis/2026-12-04-v2.122.md) with its parts [shadow](docs/analysis/2026-12-04-v2.122-shadow.md), [attest](docs/analysis/2026-12-04-v2.122-attest.md), [live](docs/analysis/2026-12-04-v2.122-live.md), [train](docs/analysis/2026-12-04-v2.122-train.md), [remote](docs/analysis/2026-12-04-v2.122-remote.md); #378, #516, #518, #519. Deferred to v2.123: the train pass arm and report mirror (#509), the push gate on the remote lane (#512), supervised start and stop of the live instance (V-b), and the base guard (#524).

## v2.121.0 — Remote lane foundations, review fixes for two works on one branch, and gate aborts that blame nobody · 2026-12-04

**Why.**
- **Remote lanes (#511, #513).** A held remote lane blocked session starts. A run had no budget that started on the host. Busy hosts and failed pushes gave no recovery hint.
- **Two works on one branch (#510).** A review bundle grouped every plan on the branch, and an older mixed report could lend another plan's screenshot or AC evidence to the plan under review. Downstream handoffs got stuck.
- **Gate aborts (downstream #3204).** A lane give-up inside a project gate (a recipe behind `make`) counted as a failed gate and blamed the passenger.

**What changes.**

*Remote lanes (#511, #513)*

- [recommended] **A held remote lane no longer blocks session starts.** Host setup, preflights and commands receive the hold and slot identity, and nested same-lane recipes reuse the hold.
- [optional] **`lane.py run --timeout SECONDS`** sets a budget that starts on the host. The existing `run_timeout` keeps its caller-side cutoff.
- [recommended] Busy hosts and failed pushes print recovery hints. `doctor` reports capacity and fingerprint cache failures. A run whose fingerprint cannot be recorded returns 75 before it publishes artifacts, and a failed publish restores the previous fingerprint.

*Review fixes for two works on one branch (#510)*

- [recommended] **A review bundle can take `--work <id>`** and asks only for that plan's criteria and screenshot evidence when its report keys are unique. Supervised Codex and antigravity reviews pass the work on. Bundles with shared report keys stay grouped and name the manual route.
- [recommended] **Attest resolves an explicit slug to its own plan**, including an archived plan beside an active one on the same issue.
- [recommended] **An older report lends no evidence it no longer backs.** A mixed report may name another plan's SCREEN or DELTA pair only when it is exact and fresh. An accompanying report supplies AC lines only while its screens are still judged at the reviewed head.

*Gate aborts (downstream #3204)*

- [recommended] **A lane give-up inside a gate counts as aborted, not failed** (`gate_runner.py`, `train.py`). Each gate gets a private abort marker; a `lane-busy` line survives wrappers that map exit 75 to 2, and counts even when the runner kills the gate after the line was written. The runner exits 75 when an abort is the only reason it is not green, and the train stops at once with `suite-aborted`, without blaming a passenger (a suite abort, unlike a gate abort, is retried first). A nested run passes its counted `lane-busy` lines on to the gate's marker.
- [recommended] Each gate receives `PROCESS_SUITE_DEADLINE` five seconds before the runner's 600-second cutoff, so a lane wait, local or remote, ends with the abort marker before the kill. A `lane-busy` line that names a test's own temporary lane directory is ignored.
- [recommended] **`PROCESS_LANE_HERE` counts only `1`, `true` or `yes`.** Any other non-empty value, including `0`, stops `lane.py run` with exit 2, and a certificate taken under it certifies nothing.

**Effect.** **Remote lanes:** session starts no longer wait for a held lane. **Reviews:** two works on one branch get separate bundles and no borrowed evidence. **Gate aborts:** a busy lane inside a gate no longer drops a good passenger.

**Changed sections.**
- `scripts/process/train.py` (gate aborts), `gate_runner.py` (abort markers, deadline), `lane.py` (holds, `--timeout`, hints, `PROCESS_LANE_HERE`), `certificate.py`, `testing_config.py`, `dispatch.py`, `_dispatch_codex.py`, `make_review_bundle.py`, `attest_evidence.py`, `ui_evidence.py`, `check_review.py`
- `docs/process/testing.md` (Remote lanes), `docs/process/train.md` (aborted gates), `docs/process/journal-state-plans.md`, `docs/process/verification-independence.md`, `docs/process/tower.md`, the review command and skill

**Update.** `template_update.py` as usual. No project steps are required.
- A project that sets `PROCESS_LANE_HERE=0` or another value unsets it or uses `1`.
- For a stuck review handoff: retry the handoff the branch record selects; use a manual review with the full plan stem when the bundle names shared report keys.

Details: [Plan](docs/analysis/2026-12-04-v2.121.md) with its parts [remote](docs/analysis/2026-12-04-v2.121-remote.md), [review](docs/analysis/2026-12-04-v2.121-review.md); #510, #511, #513. Deferred to v2.122: test selection in the train (#378; the integration review found a missed test, see the plan), #509, #512.

## v2.120.0 — A faster merge train: delta push to remote lanes, one testing config for train and push, and a new red test blames its author · 2026-12-03

**Why.** A green downstream train takes about 21–28 minutes. The goal is 10–15 minutes without new hardware.
- **Lane push (#505).** A routed stage spent about 30–35 s pushing to its remote lane. Clean-up and prune removed every ref from the host repo, so each push resent the whole history and added a duplicate pack. Measured locally on a 1.25 GiB pack: 71.3 s without a kept ref, 0.9 s with one.
- **Stale checkout config (#506).** A train whose checkout was behind the base ran another `merge_suite` than the push checks. Every certificate missed, and the push ran the suite again: about 25 minutes more per affected train.
- **Red test attribution (#378).** A red test that one passenger adds cost a probe and a base run before that passenger was dropped. A red train can cost up to 72 minutes of bisect.

**What changes.**

*Lane push (#505)*

- [recommended] **A push sends only the delta** (`lane.py`). The host keeps one ref pair per clone and lane (`refs/lane-keep/…`), which clean-up and prune never touch. It keeps at most 32 pairs; the least recently used go first. A push now sends only the objects the host lacks.
- [optional] **The host repo stays small.** Each remote run merges the host repo's small packs (phase `maintain` in `lane: timing`). It never prunes, and it only rolls a small input (the packs git's geometric split would roll, at most 128 MiB). A damaged host repo drops the kept refs, so the next push heals it. A failed or slow repack prints one `lane: ⚠ … host repo maintenance …` line, never changes the verdict, and is not retried for a day.
- [optional] **`lane.py doctor` shows the host repo**: packs, size and kept pairs. When it holds big duplicate packs from earlier versions, it prints the one-time command that compacts them.

*Stale checkout config (#506)*

- [recommended] **The train's config is the base's** (`train.py`). Before anything boards, the train compares the testing config it loaded with the base's committed one on `merge_suite`, `merge_scope`, `certificate_env` and `red_ids`. A difference is refused with exit 2 ("nothing boarded"), and so is a checkout that moved before the lock. A behind checkout with equal keys and an unreadable base config are notes. A passenger that changes the keys gets one note per train.
- [recommended] **The train certifies under both configs' `certificate_env` names**: its own and the combined tree's. A tree whose config cannot be read gets no certificate. A passenger that adds a name no longer sees the train certify a run with it set.

*Red test attribution (#378)*

- [recommended] **Rule 1: a new red test is its author's** (`train.py`, `flakes.py`). A red test that failed again in the round's narrowed re-run, is defined nowhere on the base, and is defined by exactly one unstacked passenger whose diff removes no test is that passenger's. The passenger is dropped without a probe or a base run. Every doubt falls back to the base check and the bisection.
- [recommended] Each dropping round records `offender` (`rule`: `new-test` or `bisect`); `process_kpis.py train-phases` counts them.

**Effect.** The expected saving per lever on a downstream train; the measured result follows after the update. **Lane push:** about 35 s per routed stage becomes a few seconds, and the host repo no longer grows by a full history per run. **Stale checkout:** the extra full suite at the push, about 25 minutes per affected train, goes away. **Red test:** a new red test drops its author in one round, without a probe or a base run. Other red trains still bisect, as before (up to 72 minutes). **The boundary stage stays.** The full boundary stage, about 17 minutes, is unchanged: only test selection shortens it, and that follows in a later release. This release alone does not reach the 10–15 minute goal.

**Changed sections.**
- `scripts/process/lane.py` (kept refs, host repo maintenance, `doctor`), `scripts/process/train.py` (config check, Rule 1, `certificate_env`), `scripts/process/flakes.py` (the narrowed re-run's confirmed red), `scripts/process/process_kpis.py` (`train-phases`)
- `docs/process/testing.md` (Remote lanes, Remote lanes after v2.118: "Delta push"; Healing a red run)
- `docs/process/train.md` (intro: "The train's config is the base's"; The run: step 3; Red, undefined, aborted: "Rule 1")
- `docs/process/modules/speckit.md` (The Tier 2+ flow: "Spec Kit or a plain plan"), `docs/process/workflow.md` (Brainstorm, Plan), `docs/process/journal-state-plans.md` (the `spec-waived:` paragraph): when a plain plan with `spec-waived: #N` replaces Spec Kit; docs only, the gate is unchanged

**Update.** `template_update.py` as usual. No project steps are required.
- Optional, for a host used with v2.117–v2.119: after the first run of each clone on this version, run `git -C <remote_root>/repo.git repack -d --geometric=2` once on the host. `lane.py doctor --lane <lane>` then shows no compaction hint.
- A train refused with "testing config differs from" wants `git merge --ff-only` of the checkout, then the same command again.

Details: [Plan](docs/analysis/2026-12-03-v2.120.md) with its parts [lane](docs/analysis/2026-12-03-v2.120-lane.md), [train](docs/analysis/2026-12-03-v2.120-train.md); #505, #506, #378

## v2.119.0 — Host load no longer blames a candidate, attest pushes reuse a passed run, and a UI change must be usable · 2026-12-02

**Why.**
- **Load timeouts (#501).** A downstream merge train dropped a candidate that was fine. Its first run had 51 red tests, nearly all test-runner timeouts. The retry started at once, under the same load (13 on 8 CPUs), and still had one timeout. The base alone was green, so the bisect blamed the candidate. On a quiet machine the combined tree was all green, and the test that had timed out took 1.9 s. It cost about 110 minutes and a second train. Nothing read the failures of a red run, the load was read once at the end, and only an aborted run waited for the load to fall.
- **Attest pushes (#499).** An attest push on code that had already passed ran the test selection again, and under host load it failed. The code push before it had left no stamp, because an uncommitted review note sat in `.process-work/`. A one-line plan edit since then made the tree differ as well.
- **Usability (#498).** A downstream screen got a new folder tree. Every gate passed, the reviewer passed it, and it matched the sealed reference board, yet it was not usable. The tree duplicated the list's navigation, real names did not fit the column, two kinds of entry looked alike, and the search field sat below what it filters. The screenshots showed two short seed names, and the reviewer only described what the AFTER showed.

**What changes.**

*Load timeouts (#501)*

- [recommended] **A red run under host load is the environment, not the candidate** (`train.py`, `flakes.py`).
  - Every suite run samples the host's one-minute load (start, end, every 10 s) and reads the runner's own failure sections: pytest and vitest, jest and Playwright provisionally. Output outside those sections never counts.
  - A red run whose failures are all timeouts, while every red stage peaked at 1.0 load per CPU or more, is red under load. The train waits until the load falls below the CPU count, then runs once more, quietly, with the configured workers. All waits of one train share 30 minutes (phase `load_wait`, one line per minute). When the red set is unknown (pytest-timeout's thread banner, a kill at the suite timeout), that re-run is the whole suite on a rebuilt tree, never `--retry`.
  - A green re-run merges with `environment: load — red under load, green at quiet load`, never FLAKY. Its certificate carries `reason: load`, the load and `retried` (ids, `stage:<name>` or `suite`); a load reason without `retried` is refused.
  - Nobody is blamed or dropped under load: the retry, the bisect probes and the base check each get one quiet repeat. A quiet re-run that stays red below 2.0 load per CPU is a measurement, so a real slow regression is still dropped. Red at 2.0 or more, or the 30 minutes spent, ends the run as `environment` / `load-stop`: nothing merges, nobody is blamed, the candidates ride the next train. A passenger commit stopped twice in a row is then measured whatever the load.
  - Preboard: with a merge suite, a check red under load boards unchecked and the suite decides. Without a suite, or for a candidate whose range is quiet (the suite skips it), the check waits and repeats once; only a green repeat boards.
  - The train log and the stage record show peak and mean load. The tower shows `environment-load` (medium after a `load-stop`, low otherwise). A heal after a load wait is recorded in the flake ledger but never counted `flaky`. `process_kpis train-phases` counts load stops apart from the preflight.
- [optional] **`timeout_signatures`** in `docs/process/testing.local.json`: literal texts (never regexes, at most 20, each at most 200 characters) that the train also reads as a timeout inside a failure section, for disguised timeouts such as `"Unable to find an element by"`. A declared text still merges only through a green quiet re-run. `uv run scripts/process/flakes.py timeouts <file|-> [--signature '<text>']` shows what the train reads from a captured red run.

*Attest pushes (#499)*

- [recommended] **Notes no longer cost the push stamp** (`pre_push.py`). Notes are prose or media under `.process-work/`. Left uncommitted, or committed while the push runs, they keep the stamp (`stamp written — uncommitted notes left aside (N file(s))`). Any other file, a script under `.process-work/` included, still voids it. After such a run the stamp has no same-commit line, so the next push of that tree runs the gates again.
- [recommended] **A branch push reuses the newest stamped ancestor across bookkeeping and inert paths.** When the change since that ancestor (up to 200 back) is bookkeeping and inert paths only, the gates run and the tests do not: `pre-push: <head> differs from <ancestor> only in bookkeeping and inert paths — passed before, no tests to run`. It needs the same configuration, lane and code paths since the fork, a stamp written after that push's own green test run (a new `reach` stamp line, never written on a reuse), and real ancestry: no rebase or amend. A submodule or symlink change is never quiet. A merge push never uses this route.

*Usability (#498)*

- [required] **A usability verdict for every fresh screenshot** (DoD D9, `ui_evidence.py`, `attest.py`). A new screen and an identical pair are judged too. The verdict covers six keys, `purpose`, `primary`, `controls`, `volume`, `states` and `tasks`, the whole screen before the change.
  - Tier 2+: the code reviewer writes the block into the review report: `UX <key>: ok|issue|n/a — <reason>` per key, per pair a `SCREEN <rest> @<id>:` line above a `DELTA <rest> @<id>:` line (the `@<id>` binds the verdict to the AFTER image), and exactly one `Usability: usable|limited|not usable — <reasons>`.
  - Tier 0–1: the implementer writes a commit line `usability: usable — <reasons>` at or after the last UI change.
  - `limited` and `not usable` block. The steward may let `limited` pass with `DECISION <date> steward: usability-limited work=<id> after=<id7>,… — <reasons>`, added to the plan or a journal shard (Tier 0–1: a commit message at or after the verdict, without `work=`). It covers only the AFTER images it names. `not usable` always blocks.
  - `attest.py` refuses a Tier 2+ pass without a valid block. The D8 arm of `review-gate` reads the newest round's reports at the merge push; `uv run scripts/process/ui_evidence.py check` shows it for the branch.
- [recommended] **The review bundle asks for the judgement.** Its VISUAL lines are replaced by a USABILITY block: the six keys, the exact pairs the gates will ask for with the `@<id>` to write, each directory's stress fixture, the steward lines that cover the pairs, and a warning when a screenshot is older than the branch's last UI commit. The cross-model and `/review` prompts ask for these lines.
- [recommended] **Stress data is the default fixture.** The new key `ui_fixture` in `docs/process/testing.local.json` declares the project's synthetic-data generator (`{"generator": [argv], "min_longest": <int>, "min_entries": 20, "timeout": 300}`), or `"none — <reason>"`. Before capturing, the screenshot harness runs `uv run scripts/process/ui_evidence.py fixture --dir .process-work/reviews/<story>/`, which validates the generator's output and writes `ui-fixture.json` (tracked). Where a generator is declared, a pair without a valid manifest does not count for D8. A project with UI and no declaration gets a note.
- [recommended] **The steward judges before it relays.** With every UI question it gives its own `Usability:` verdict and a fix, or an A/B with its pick, never a bare option. Where the answer departs from the reference board, the owner sees a before/after before anything is built.

**Effect.** A red run caused by a busy host no longer drops a good candidate or blames anyone; it waits, re-runs quietly and merges, or stops and tries again with the next train. An attest or review-note push after a green code push takes seconds and cannot fail on timeouts in tests whose code did not change. A screen that passes every gate but is not usable no longer reaches acceptance unnoticed, and the screenshots show real lengths and volumes from synthetic data only.

**Changed sections.**
- `scripts/process/train.py` (load watch, quiet re-run, `load-stop`, preboard), `scripts/process/flakes.py` (timeout scan, `timeouts` command, load ledger, `environment-load`), `scripts/process/certificate.py` (`reason`, `load`), `scripts/process/testing_config.py` (`timeout_signatures`, `ui_fixture`), `scripts/process/process_kpis.py` (`train-phases`)
- `scripts/process/pre_push.py` (notes, `reach`, the delta rule), `scripts/process/test_select.py` (`hits`)
- `scripts/process/ui_evidence.py` (usability verdict, `fixture`), `scripts/process/attest_evidence.py` (the Tier 2+ refusal), `scripts/process/make_review_bundle.py` (USABILITY block), `scripts/process/dispatch.py` and `scripts/process/_dispatch_codex.py` (review prompts), `.process-work/.gitignore` (`ui-fixture.json` tracked, `*.partial` ignored)
- `docs/process/train.md` (Red, undefined, aborted: "Load"), `docs/process/testing.md` (Test economy — scoped inner loop, full merge boundary: the push gate's stamp, `timeout_signatures`, `ui_fixture`; Healing a red run), `docs/process/tower.md` (Local findings)
- `docs/process/definition-of-ready-and-done.md` (Definition of Done — gate: review / merge: D8, new D9), `docs/process/review-checklist.md` (Surfaces — the UI acceptance floor), `docs/process/journal-state-plans.md` (Review reports), `docs/process/workflow.md` (Quick)
- `.claude/commands/tower.md` and the tower skill (Loop), `.claude/commands/review.md` and the review skill, `.claude/commands/quick.md` and the quick skill

**Update.** `template_update.py` as usual, then the migration. An overlay anchored on a changed section is re-read and re-stamped; the overlay gate names it.

**Migration.**
- **A. Coming from v2.117 or earlier.** First do the Migration of v2.118 (its blocks A and B, in its entry below). Its B2 (declare the UI) and B3 (pairs on open UI branches) are what the steps here build on.
- **B. Every project.**
   - B1. Recommended, where `uv run scripts/process/ui_evidence.py check` prints `D8: armed`. **Declare the stress fixture:** add `"ui_fixture"` to `docs/process/testing.local.json`, a generator per the contract in `testing.md` or `"none — <reason>"`, and commit the file. Check: `uv run scripts/process/ui_evidence.py check` prints `stress fixture: [...]` or `stress fixture: none — …` and no `is not committed` note, and `git status --porcelain --ignored -- docs/process/testing.local.json` prints nothing.
   - B2. Recommended, with B1's generator. **Wire the screenshot harness:** before it captures, it runs `uv run scripts/process/ui_evidence.py fixture --dir .process-work/reviews/<story>/` and stops when that fails; the manifest is committed with the pair. Once the integration branch declares a generator, every open UI branch, of any tier, needs the manifest in its pair directory. Check, on a branch with a real story: the command exits 0 and prints `stress fixture: .process-work/reviews/<story>/ui-fixture.json — N entries, longest L characters`, and after the commit `git ls-files .process-work/reviews/<story>/ui-fixture.json` prints the path.
   - B3. Required. **Open UI branches, of any tier.** Once a branch contains the update: a Tier 2+ branch runs a review round whose report carries the `Usability:` block (`limited` passes only with the steward's `usability-limited` line); a Tier 0–1 branch adds a commit with `usability: usable — <reasons>` after its last UI commit. Check: on each such branch, `uv run scripts/process/ui_evidence.py check` exits 0.
   - B4. Optional. **Check that the train reads your runner's failures.** The train log holds no suite output, so capture a red run: `make <merge-suite target> 2>&1 | tee /tmp/red.log`. Check: `uv run scripts/process/flakes.py timeouts /tmp/red.log` prints `parsed: yes` and `timeouts: N of N` for a run that only timed out. `signatures: 0` on such a run means the rule never fires: do B5.
   - B5. Optional. **Disguised timeouts:** add `"timeout_signatures": ["<literal text>", …]` to `docs/process/testing.local.json`, only for texts that mean "waited too long" in your suite, and commit it. Check: `uv run python -c "import sys,pathlib; sys.path.insert(0,'scripts/process'); import testing_config as t; print((t.load(pathlib.Path('.')) or {}).get('timeout_signatures'))"` prints the list (a malformed one raises `ConfigError`), and `uv run scripts/process/flakes.py timeouts /tmp/red.log --signature '<text>'` counts `signatures` above 0.
   - B6. Optional. **Plan and spec prose as inert paths:** where no stack reads them, add their glob (or `"@default"`, which holds `docs/**` and `specs/**`) to `areas.inert` in `testing.local.json` on the integration branch, and commit. A branch that declares its own `areas.inert` sees it after it merges the integration branch. Check, on the integration branch, with a sample path (prints `inert`, exits 0): `uv run python -c 'import sys; sys.path.insert(0,"scripts/process"); from pathlib import Path; import quiet, testing_config as t; from process_git import path_matches; c=t.config_at(Path("."),"HEAD"); p=sys.argv[1]; ok=bool(c) and any(path_matches(g,p) for g in c["areas"].get("inert",[])) and quiet.inert_type(p) and not quiet.is_protected_path(p) and not quiet.test_input_of(c,p); print("inert" if ok else "code"); sys.exit(0 if ok else 1)' <a plan path>`.

**Residuals.**
- The load rule covers the train only. `finish --tests`, `test_select` and the push gate still read a load timeout as red.
- A stage on a remote lane is not judged: its host's load is not reported yet.
- Runners outside pytest and vitest get no load rule unless their failure sections are known; jest and Playwright are provisional.
- A candidate that makes the suite itself heavier passes once its quiet re-run stays under 2.0 load per CPU; the stage times show the growth.
- After two load stops of the same commit the train measures whatever the load, so a host that stays loaded can then still blame falsely. The tower's `environment-load` shows the series before that.
- A test that deadlocks only under load never becomes a `flaky` finding; it shows as `environment-load`.
- Without a merge suite, a base check red under load still lets every candidate board unchecked, as before.
- The push stamp is per worktree: an attest pushed from another worktree of the same clone gets no reuse. A remote lane still refuses a dirty worktree before the run. A project hook that runs its own selection gets none of this.
- A stamp from before the update has no `reach` line: the first push after the update gets no ancestor reuse.
- The gates check only the structure and order of the usability block, not whether a SCREEN line really reads the whole screen. A Tier 0–1 verdict is the implementer's own. A hand-written `usable` report added in the push satisfies the merge arm when nothing else of that round speaks; attest binds only passes written through it.
- The fixture manifest shows that the generator ran, not that the pictures used its data or that it holds no customer data.
- A code change without a re-render keeps the old verdict; the bundle warns about it.
- A steward-accepted `limited` ships a known weakness by design.
- A train merge git cannot resolve cleanly can read a passenger's UI change as not covered: a visible false red.

Details: [Plan](docs/analysis/2026-12-02-v2.119.md) with its parts [train](docs/analysis/2026-12-02-v2.119-train.md), [push](docs/analysis/2026-12-02-v2.119-push.md), [ui](docs/analysis/2026-12-02-v2.119-ui.md); #501, #499, #498

## v2.118.0 — Every visible UI change in front of the owner, a remote lane ready for routed stages, and the old steward overlay retired · 2026-12-02

**Why.**
- **Screenshots (#495).** The owner wants to see screenshots of every visible UI change, at any tier, collected in one place and announced once a day, and nothing for a change that shows no difference. Until now nobody checked DoD D8 (a before/after screenshot pair per UI story). The weekly digest listed file paths only, with no pairing and no visibility check, and the tower showed no pictures at all. Nobody knew whether the cross-model reviewer opened the images it was handed.
- **Remote lane (#497).** v2.117's remote lane measured one command honestly, but a real merge suite could not use it:
  - A hung test ran until the caller's timeout killed everything, and that read as red, not as an infrastructure abort.
  - Processes the tests left behind (`setsid`, a double fork) kept running on the host.
  - The host's login profile (`MAKEFLAGS`, `PYTHONPATH`, a `sitecustomize`) reached the run unseen.
  - An absolute path inside a word (`--cov-report=json:/tmp/x`) passed the check.
  - Outputs written to `/tmp` or `$HOME` were lost on the host.
  - A failed clean-up on the host was invisible.
- **Steward overlay (#484).** v2.117 still read the old steward overlay `docs/process/commands/steward.local.md` as a fallback. That kept the name alive and hid the rename for another release.

**What changes.**

*UI evidence (#495)*

- [required] **D8 is a gate** (`review-gate`, new owner `scripts/process/ui_evidence.py`).
  - It arms when the pushed range touches a UI path. UI paths are the design-contract `paths` plus `areas.ui` in `docs/process/testing.local.json`, read as a union of the base and tip trees and this checkout's file, as `ui-check` reads them in that checkout. A union only arms more, never less. The train and linked worktrees see only a committed file: a file this checkout has but the tip does not carry arms the gate here, with a note to commit it.
  - On the merge push, including `finish.py` and the train's staging run, it blocks a UI change that lacks a fresh before/after pair, or a fresh `ui-check: n/a — <reason>` line.
    - A fresh pair has an after image that is not in the base tree, is a well-formed image, and is not a known void state.
    - Each carried plan owes its own pair or its own `n/a`.
    - A change without a plan keeps its pair under `.process-work/reviews/<branch-leaf>/`, or writes the `n/a` line in a commit message of the push.
    - A byte-identical pair counts only for a Tier 2+ plan.
  - An `n/a` an archived plan already had does not count again when the plan is renamed or edited.
  - Each train merge is judged on its own delta.
  - A malformed `testing.local.json` in any of these sources is a finding, never silence. Only a base whose file cannot be read gives a note instead, when the tip has the file and it reads cleanly: the branch repairs it. A deleted file is no repair, and the base's own `areas.ui` still counts when it is JSON.
  - On other pushes the gate gives a note.
  - `uv run scripts/process/ui_evidence.py check` shows the result for the current branch, as hard findings.
- [recommended] **Visibility is measured.** A pure-stdlib PNG decode compares each pair. Fewer than 16 pixels that change by more than 24 in any channel means "nothing visible": such a pair is never shown to the owner. Anything that cannot be measured counts as visible and is labelled "not measured": JPEG/WebP/GIF, 16-bit, interlaced, a size change, or a new or removed screen. Verdicts are cached in the git directory, never in the work tree.
- [recommended] **The tower's LAN view gets "Screens changed"** (module `tower_ui`).
  - "In progress" comes first: visible pairs on open branch tips that are not merged yet. Merged pairs follow, by the day first seen and by story, for 7 days.
  - Each card shows the AFTER large and the BEFORE beside it, with the changed region outlined. Tapping opens the full image with an after ⇄ before toggle.
  - Images are served only by allow-listed blob ID (`GET /api/ui-image`). They are **readable on the LAN without a token, like `/api/state`** (an owner decision); `--auth-all` gates them with the rest.
  - Thumbnails are made in the background, never in a request. The page loads at most 2 images at a time.
- [recommended] **The steward's daily line.** `uv run scripts/process/ui_evidence.py today --mark --url <tower URL>` prints `N screens changed (M merged, K in progress): <URL>`. It prints at most once a day, and nothing on a day without a new visible change. The day is marked only after the line is out. Where `tower_ui.py` runs (module `tower_ui`), the `/tower` command and skill tell the steward to send it.
- [recommended] **Digest section 6** shows the visible pairs, grouped by day and story.
  - Each pair gets an after link and a before link: the GitHub blob view in CI, or a path relative to the `-o` file, with the picture embedded.
  - The section also lists the window's `ui-check: n/a` reasons and the pixel-baseline count.
- [recommended] **Review bundle.**
  - It lists every evidence directory of a plan, or the range's own pairs when there is no plan.
  - It reads an identical pair as **INVISIBLE** ("right only if the plan says nothing visible changes"). VOID stays for one image under several names and for a known void state.
  - It gives each visible pair a **VISUAL** line: open the AFTER and the BEFORE and say what the AFTER shows.
  - Measured on the production agy path (bwrap, schema, no grants): Gemini stated a code drawn only in the AFTER pixels in 3 of 3 trials, and so did the Opus control. So the cross-model reviewer owns the visual check (`VISUAL_ROUTE = "reviewer"`).

*Remote lane (#497)*

- [required] **The run environment is an allowlist.** The host's wrapper starts under `env -i` and `python3 -E -s`. The command, the profile checks, `setup` and doctor's probes see only `HOME USER LOGNAME SHELL TMPDIR`, `PATH=/usr/local/bin:/usr/bin:/bin`, the new lane key `host_env` (names → values, `~/` expanded on the host) and the caller's `env` names. Anything the run needs from the login profile now goes into `host_env`. The profile contract changed (`contract: 2`), so the fingerprint changes once.
- [recommended] **A deadline per run.** It is the earlier of the new lane key `run_timeout` (counted from the ssh script's first line on the host) and `PROCESS_SUITE_DEADLINE` − 120 s. The train's suite (`_sh_verdict`) and the heal's re-run (`flakes.run_once`) now export `PROCESS_SUITE_DEADLINE` from their timeout. Past the deadline, the host kills the run and reports `deadline: <phase>`. A host that does not answer 45 s later is cut off locally. Both end 75, so the suite reads aborted, never red. Fetch and clean-up stay inside the suite's deadline. A malformed `PROCESS_SUITE_DEADLINE` is exit 2.
- [recommended] **The host kills the whole tree.** The wrapper is a subreaper. After the command it kills every descendant (TERM, 5 s, KILL), `setsid` and double-forked ones too. A survivor is recorded on the host, killed by the next run, and reported as a warning, never as the verdict. The new lane key `runner` (an argv, e.g. a pid-namespace wrapper) wraps only the command. It must keep the wrapper's uid: this is checked in the fingerprint and by doctor, and another uid is `env` (75).
- [recommended] **Foreign paths are refused.** Every path token in the command is checked, inside a word too (`json:/x`, `${A:-/x}`, `-I/x`, a quoted `"/x"` in `sh -c`), and so are the caller's `env` values. A path inside the checkout is refused, as before. Outside it, only `/usr /bin /sbin /lib /lib32 /lib64 /etc /proc /sys`, `/dev/null`, `/dev/stdin`, `/dev/stdout`, `/dev/stderr`, `/dev/fd/*` and the new lane key `host_paths` (absolute prefixes) pass. A relative `../` that leaves the checkout is refused. A refusal exits 2 before anything is pushed. The cost: a path-shaped literal in inline code is refused too. The way out is a `host_paths` prefix or a script file.
- [recommended] **`lane.py run --out REL`.** A per-run output directory, cleared first. The command gets `PROCESS_LANE_OUT` and `PROCESS_LANE_ROOT`. After a measured run, REL holds the run's files and `REL/.lane.json` (`root`, `lane`, `host`, `id`, `fp`, `exit`, and `timing` for a remote run), so a local post-step can relativize host paths. After 75 it is empty. On a remote lane, REL must lie strictly inside an `artifacts` path. A local lane keeps the same contract.
- [recommended] **A clean-up failure is never the verdict.** An owed clean-up, a leftover process, or ignored files the command left outside `artifacts`/`--out` (`stray`, new lane key `scratch` for caches) is a `⚠` line. Owed clean-ups and leftovers also go into `<git common dir>/process-lanes/remote/<lane>.cleanup.json`. A cancelled run (Ctrl-C, a killed caller) is owed too, so its clone does not wait for the 24-hour prune. The next run retries 20 owed runs at a time. The tower shows `lane-cleanup` (high: a leftover still alive after a later run; medium: a fresh leftover; low: owed clean-ups only).
- [recommended] **Doctor.** Its v2.117 hint is inverted: a `merge_suite` that wraps `lane.py run` itself now warns, because state the suite keeps outside the clone stays on the host, so route each stage instead. ✗ when `run_timeout` ≥ `merge_suite_timeout` (default 3600 s) − 120 s. ✓/✗ for `runner`. ✗ for live leftovers on the host. `·` for owed clean-ups and run folders older than a day. Probes run under the run's environment.
- [recommended] **An uncertain remote run is 75, never red.** An unexpected error after the push (a report nested too deep to parse, `.lane.json` that cannot be written on a full disk) ends 75 with an abort line, not a traceback with exit 1.
- [recommended] **The run cannot forge its verdict.** The caller sends a fresh nonce per run on the ssh stdin, never in argv or the environment. The host's wrapper reads it before anything starts, the command gets an empty stdin, and only a report that carries the nonce counts. The ssh session must also end the way the wrapper ends: with the command's exit for a measured run, else 75. The wrapper empties its own output area after the command, so files the command planted there are never installed. Text the command prints, such as a fake `lane: remote …` line, never decides anything.
- [optional] **Phase times.** After a measured remote run, a separate line `lane: timing lane=<l> id=<id> queue=… push=… clone=… host_queue=… checks=… setup=… command=… reprobe=… collect=… ssh=… fetch=… cleanup=…` (seconds) shows where the time went, and `.lane.json` carries the same as `timing`. The `lane: remote …` summary line is unchanged.
- [optional] **Heal key.** `pytest_heal` also maps `--flag=word:<path in the clone>`, so a narrowed stage can write `--cov-report=json:$PROCESS_LANE_OUT/c.json`.

*Steward overlay (#484)*

- [required] **`docs/process/commands/steward.local.md` is no longer read.** This concerns a project that still has the file. The `/tower` command and skill read only `docs/process/commands/tower.local.md`. The overlay gate (`check_overlays.py`) names a leftover `steward.local.md` with the `git mv` to make and turns red. It refuses to `--stamp` it, and rehydration no longer offers it.

**Effect.** A UI change cannot merge without a picture of its result or a stated reason. The owner sees every visible change, merged or in progress, on the phone through the tower, gets one line a day when something changed, and the weekly digest lists the same pictures. A merge suite can route each heavy stage to another host and keep its markers, retry and stores local. A hang ends 75 before the caller's kill, the host is left clean, and nothing from the login profile or the gate host's file system slips into the measurement unseen. A failed clean-up becomes a warning and a tower finding, never the verdict. The steward overlay has one name.

**Changed sections.**
- `scripts/process/ui_evidence.py` (new), `scripts/process/check_review.py` (D8 arm, `plan_moves`), `scripts/process/check_ui.py` (`registries(root, ref)`), `scripts/process/human_digest.py` (section 6), `scripts/process/make_review_bundle.py` (UI evidence), `scripts/process/tower_ui.py` (module `tower_ui`: Screens changed, `/api/ui-image`), `scripts/process/dispatch.py` (the execute grant names `ui_evidence.py check`)
- `scripts/process/lane.py`, `scripts/process/testing_config.py` (lane keys `runner`, `host_env`, `host_paths`, `run_timeout`, `scratch`; reserved `PROCESS_LANE_OUT`, `PROCESS_LANE_ROOT`, `PROCESS_SUITE_DEADLINE`), `scripts/process/train.py` (`_sh_verdict`: deadline export), `scripts/process/flakes.py` (`run_once`: deadline export), `scripts/process/heal_plugin/pytest_heal.py` (`rel()`), `scripts/process/tower.py` (`FINDING_SOURCES`: `lane`)
- `scripts/process/check_overlays.py` (retired overlay names), `scripts/process/rehydrate.py` (through `overlays()`)
- `docs/process/definition-of-ready-and-done.md` (D8), `docs/process/review-checklist.md` (UI), `docs/process/journal-state-plans.md` (reviews), `docs/process/tower.md` (Minimal LAN view (`tower_ui.py`); Local findings), `docs/process/testing.md` (Areas; Test economy: "Remote lanes after v2.118"), `docs/process/overlays.md` (what turns the gate red)
- `.claude/commands/tower.md` and `.agents/skills/tower/SKILL.md` (/tower: Loop — the daily screens line; the overlay fallback removed), `.claude/commands/execute.md` and the execute skill (D8 sentence), `/quick`

**Update.** `template_update.py` as usual, then the migration. A project that skipped v2.117 does block A first; every project then does block B. An overlay anchored on a changed section is re-read and re-stamped; the overlay gate names it.

**Migration.**
- **A. Coming from v2.116 or earlier.** First do v2.117's steps. They are repeated here unchanged, except A2, which is now required wherever the file exists. A1 and A3 apply to every project, A2 only if the file exists; the others only where their condition holds or the project opts in.
   - A1. Required. Old command files gone: `test ! -e .claude/commands/steward.md && test ! -e .agents/skills/steward` succeeds. A project that owns one of them (`.process-owned`) — the update restores it unchanged — deletes it by hand, or renames its own copy to `tower`, changes every `/steward` inside it to `/tower` (heading, `/loop` line) and moves its `.process-owned` line along. Check: `! grep -q 'steward' .process-owned` and `! grep -rq '/steward' .claude/commands .agents/skills` succeed.
   - A2. Required only if `docs/process/commands/steward.local.md` exists (from this release on the file is no longer read at all, and the overlay gate turns red while it exists): `git mv` it to `docs/process/commands/tower.local.md`; set its head to `overlay-of: .claude/commands/tower.md` (an Antigravity-only project: `.agents/skills/tower/SKILL.md`); rename an anchor on `"# /steward"` to `"# /tower"`; re-read, then `python3 scripts/process/check_overlays.py --stamp docs/process/commands/tower.local.md`. Check: `python3 scripts/process/check_overlays.py` is green.
   - A3. Required. Running steward sessions: stop a `/loop … /steward` (it now starts Claude Code's pull-request watcher) and restart with `/tower`. Check: the session's scheduled tasks name no `/steward`, and `/tower` starts the steward's loop.
   - A4. Optional, per stage (narrowed re-test). Pick a merge-suite stage whose post-steps do not read what its tests produced (goldens, `git diff --exit-code`, leak, duration or warning checks). Confirm it has no step that can fail the stage besides its tests, such as a `--cov-fail-under` threshold or a certificate check. If it does, leave the stage out. Wrap only its non-verdict writes, such as a trend line or a coverage memo of the tree: `if [ -z "$$PROCESS_HEAL_NARROW" ]; then <write>; fi`. Then add `{"stage": "<stage>", "narrow": true}` to `red_ids`. Optionally set `PROCESS_HEAL_STAGE=<stage>` in the stage's recipe. Check: `grep -n PROCESS_HEAL_NARROW Makefile` shows only write lines, no threshold or check. `python3 -c 'import sys; from pathlib import Path; sys.path.insert(0, "scripts/process"); import testing_config as t; print([e for e in t.load(Path("."))["red_ids"] if e.get("narrow")])'` lists the stage. A red run of the stage prints `flakes: <n> failed test(s) in <stage>: …`, not `flakes: no narrowed re-run — …`.
   - A5. Optional (memory). Add `"test_workers": <n>` to `testing.local.json` and read `PROCESS_TEST_WORKERS` in the stage's pytest call. Check: `grep -n PROCESS_TEST_WORKERS Makefile` shows the call.
   - A6. Required only if `red_ids` has `junit` or `retry` keys (an earlier, unreleased form): replace them with `"narrow": true`. Check: `! grep -nE '"(junit|retry)"' docs/process/testing.local.json`.
   - A7. Required only for a project that owns `docs/process/model-policy.json` (or the Codex/agy policy) in `.process-owned` and wants routing or agy grants: copy the new keys from the template — `review_routing`, `effort_defaults`, and for agy `phases`, `review_timeout_minutes`, `grant_grace_minutes`; for Codex `-c model_reasoning_effort={effort}` in both commands. Check: `grep -c '"review_routing"' docs/process/model-policy.json` prints 1, and `python3 scripts/process/dispatch.py start --issue <n> --phase review --dry-run` prints a `review route —` line.
   - A8. Required only for a project whose agy local overlay sets a top-level `command`: the template's `phases.<phase>.command` now wins for brainstorm, plan, execute and review — move the command into `phases.<phase>.command` and replace an own `--settings …` with `{settings}` (its keys into `allow_extra`). Check: the dry run prints neither "grants are NOT applied" nor an unexpected command.
   - A9. Recommended, only for a project whose local Codex `command` has no `{effort}`: add `-c model_reasoning_effort={effort}` before `{prompt}` (otherwise the effort is dropped with a note). Check: the dry-run argv of a review shows `model_reasoning_effort=medium`.
   - A10. Recommended: stop passing `--harness` by hand for reviews; a project that wants every review on its own harness sets `"review_routing": {"review": ["claude"], "plan_review": ["claude"]}` in `model-policy.local.json`. Check: the dry run names the chosen harness and reason.
   - A11. Optional, to adopt a remote lane (an existing `lanes` configuration without `host` keeps working unchanged):
     - A11.1. Provision the host (packages, git identity, `/tmp` on disk, the same Python build) and run `git init --bare <remote_root>/repo.git` there.
     - A11.2. Add the lane keys to `docs/process/testing.local.json` and commit the file; a project that keeps it excluded must track it first. Check: `python3 scripts/process/lane.py doctor --lane full` exits 0 and prints `✓ docs/process/testing.local.json is HEAD's`.
     - A11.3. Route the heavy commands through `scripts/process/lane.py run --lane full -- …`, and give each narrowed stage that runs there `"lane": "full"` in its `red_ids` entry. Check: `lane.py doctor` prints no `merge_suite` hint and no `red_ids` lane hint. Note: from v2.118 on, doctor warns the other way round: its `merge_suite` line now flags a suite that wraps `lane.py run` itself, so its absence no longer shows that anything is routed. Route each stage as B6 says; B6's check is what shows it.
     - A11.4. After every re-provisioning, run the check of A11.2 again.
   - A12. Recommended: restart a running `tower_ui.py` server so it runs the new code. Check: the page header shows "as of N s ago" and the sections Waiting, Working and Leftovers.
   - A13. Recommended: a server started with a long `--cache-seconds` (for example 900, as a workaround for slow builds) drops it; the default is enough now. Check: `pgrep -af tower_ui.py` shows no `--cache-seconds`.
   - A14. Required only for a template update in flight that dropped its own gate change back to the release: that path moves from migration to project delta, so the acknowledgment's fingerprint changes. Run `uv run --script scripts/process/template_verify.py --base <integration-base> --ack <owner>`, then commit the acknowledgment. Check: `uv run --script scripts/process/template_verify.py --base <integration-base>` reports no `ack_expired`.
   - A15. Optional: a project that wants the old cross-model floor sets `review_evidence.cross_model_from_tier` in `docs/process/model-policy.local.json`. Check: `grep -n cross_model_from_tier docs/process/model-policy.local.json` shows the value the project wants, or nothing.
- **B. Every project (also coming from v2.117).**
   - B1. Required only if `docs/process/commands/steward.local.md` still exists: do A2. Check: `test ! -e docs/process/commands/steward.local.md` succeeds and `python3 scripts/process/check_overlays.py` is green.
   - B2. Required. **Declare the UI.** Without it the D8 gate stays off and says so. `docs/process/testing.local.json` carries `areas.ui` with the globs of your screens, or `"ui": []` when the repository has none, or a design contract with `paths`. Commit the file: the merge train and linked worktrees see only a committed one. Check: `uv run scripts/process/ui_evidence.py check` prints `D8: armed (N globs)` or `D8: no UI in this repository`, never `D8 unarmed`, and no `is not committed` note; with a `testing.local.json`, `git status --porcelain --ignored -- docs/process/testing.local.json` prints nothing.
   - B3. Required. **Open UI branches.** Before merging each open UI branch, once it contains the update, add the before/after pair on it, under `.process-work/reviews/<slug or branch-leaf>/`. Where nothing visible changed, write `ui-check: n/a — <reason>` into its plan, or into a commit message when there is no plan. Check: on each such branch, `uv run scripts/process/ui_evidence.py check` exits 0 and prints `D8: armed (N globs)` or `D8: no UI in this repository`.
   - B4. Required only for a project with a remote lane (a lane with `host`). Put everything the run needs from the host's login profile (a toolchain `PATH`, a cache dir) into the lane's `host_env`, commit `docs/process/testing.local.json`, then run `python3 scripts/process/lane.py doctor --lane <name>`. Check: doctor exits 0, prints `· fingerprint … cached` and no `✗` line. A project without a remote lane has nothing to do here: its keys and certificates are unchanged.
   - B5. Required only for a project with a remote lane whose commands name a path outside the checkout (a tool under `/opt` or `/srv`, a host cache). List its prefix in `host_paths`, or write it relative or under `$PROCESS_LANE_OUT`. Check: `python3 scripts/process/lane.py run --lane <name> -- <your command>` does not exit 2 with "outside the checkout".
   - B6. Recommended for a suite that wraps `lane.py run` around itself: route each heavy stage instead (`python3 scripts/process/lane.py run --lane <name> --out <dir strictly inside a declared artifacts path>/<stage> -- …` inside the stage's recipe) and read outputs from `--out`. Check: `python3 scripts/process/lane.py doctor --lane <name>` prints no "wraps `lane.py run`" line.
   - B7. Recommended: set `run_timeout` on a remote lane below `merge_suite_timeout` − 120 s (default 3480 s). Check: doctor shows no `✗ run_timeout` line and no `` · hint: no `run_timeout` `` line.
   - B8. Optional: the first routed run's `⚠ … stay on the host` line lists ignored files the stages write outside `--out`. Move each one a post-step reads under `$PROCESS_LANE_OUT`, and list each pure cache in `scratch`. Check: the second run prints no such line.
   - B9. Recommended: restart a running `tower_ui.py`. Check: `curl -s <tower URL>/api/state` contains the key `"screens"`.

**Residuals.**
- An uncommitted `testing.local.json` arms D8 only in the checkout that has it; linked worktrees and the merge train do not see it, so B2 requires it committed.
- Codex is not measured (its credit is used up). It gets no image attachment; a follow-up measures it with `tools/seed_visual_review.py`.
- Screenshots are readable by anyone on the LAN (an owner decision). Only listed pair blobs are served, and `--auth-all` still gates them.
- Visibility is PNG-only. JPEG/WebP/GIF pairs are always shown, as "not measured". The threshold is calibrated on one downstream pair plus synthetic tests.
- The gate checks presence, freshness and bytes, not pixels. A re-encoded copy or a stale render passes. The bundle lists its paths but marks it neither INVISIBLE (that is for byte-identical pairs) nor VISUAL; at Tier 0–1 nobody looks at it (owner-accepted).
- An after image restored from older history (not in the base tree) passes the freshness check.
- In CI the digest dates a pair by its commit (no persistent cache there); the tower and the daily line use "first seen".
- A stale worktree keeps its old story under "In progress" until its branch goes.
- Two honest states that render the same read as VOID, a false red the agent sees.
- Whether a GitHub step summary shows repository images of a private repository is unverified; the digest uses links.
- A screens-job failure shows as an error in the `screens` field and an empty section, not as an attention finding.
- A visible change split from its plan by a forged `train: merge` commit subject on the branch itself passes D8; the fake merge stays in the history.
- A path the host's shell assembles from local pieces (`"$A$B"`) is not seen by the path check.
- Root-owned survivors that `runner` does not contain cannot be killed (the template never calls `sudo`). They stay a high finding and a warning on every run until someone clears them.
- A daemon that `setup` starts dies with the walk before the command. Provision services on the host, not in `setup`.
- Ignored files written outside `--out` are a warning, not 75. A post-step that reads one may read a stale local copy.
- Each routed stage pays its own clone and `setup`.
- A local lane keeps a hang as red (the caller's kill). Only remote lanes get the deadline class.
- More than 200 owed clean-ups: the oldest go to the host's 24-hour prune.
- A run cancelled while its clone is still being written can leave that clone on the host: the next run already cleared the owed id. It costs disk space only; remove such folders by hand.
- A process the kill walk could not end may still write into the run's output area between its clearing and the manifest. On a host with `kernel.yama.ptrace_scope=0`, a command could read the nonce from its wrapper's memory. Both need a hostile suite.
- `clone` in the phase times counts whole seconds and includes the wrapper's start.
- The host's `repo.git` is cloned whole, so a stray `refs/heads/*` in it shows up as `origin/*` in the run's clone. Keep `remote_root` dedicated to the lane.
- An absolute path split by empty quotes inside `sh -c` (`/usr/.""./x`), or written as `file:///x` or `://x` in a colon list, is not seen by the path check.

Details: [Plan](docs/analysis/2026-12-01-v2.118.md) with its parts [ui](docs/analysis/2026-12-01-v2.118-ui.md), [lane](docs/analysis/2026-12-01-v2.118-lane.md); #495, #497, #484

## v2.117.0 — Steward on `/tower`, plain owner questions, faster red runs, a current tower view, cross-model reviews and remote lanes · 2026-12-01

**Why.** Claude Code now ships a built-in `/steward` (a watcher for one pull request), so typing `/steward` in a project ran nothing: "A custom /steward isn't loaded, because Claude Code has a built-in command of that name. To use the custom one, rename it." A steward relayed a worker's plan-review block to the owner almost word for word, and the owner could not tell whether it was a problem at all; the steward command said "relay complete to the owner immediately", while `tower.md` already said the steward decides a worker's technical question. One flaky test in a long merge-suite stage cost a 29-minute full re-run, and once a deploy went out with `SKIP_COVERAGE_GATE=1` instead; runs killed for memory were blamed on tests, and leftover checkouts in a RAM `/tmp` held 11 GB on one host. With four workers running, the tower's LAN view showed almost only `stale`, `blocked` or `idle`, minutes old. A plan review sat for an hour at an Antigravity (`agy`) permission dialog, reviews were routed to Codex or Gemini by hand, and only a Codex review was attested automatically. `attest.py` cost needless rounds, and a declared `cross-model` was never checked against who wrote the code. A project's full suite needs more memory and time than the agents' machine can spare, and a suite run by hand elsewhere left no evidence the gates could trust.

**What changes.**

*The steward and the owner*
- [required] **The steward command is `/tower`** in Claude Code and Antigravity (`.claude/commands/tower.md`, `.agents/skills/tower/`); the role is still the steward. Docs, `BOOTSTRAP.md` and the loop line (`/loop 30m /tower`) follow. An update removes the old command files.
- [required] **Its overlay moves to `docs/process/commands/tower.local.md`.** Until v2.118 (#484) the command also reads an old `steward.local.md`; the overlay gate turns red on it, naming the vanished `overlay-of:` target, until it is moved.
- [recommended] **The steward sorts every worker question first** (`tower.md`, "A worker's decision partner", now the one place for it: the worker start prompt, the tower's `question` finding, `/plan` and `/execute` point there instead of restating an older rule): a technical question — how, not what — it decides itself as `DECISION <date> steward: …` and tells the owner in at most two plain sentences, who may overrule. Goals, priorities beyond the existing rules, taste (UI/UX), product or compatibility promises, costs or risks the owner carries, destructive steps, and every step a gate takes only on the owner's word (`DECISION <date> owner:` lines, `attest.py --exception`, `--over-wip`, widening the mandate, floors, budgets, release) stay the owner's; the steward never writes an `owner` line for itself.
- [recommended] **An owner question is asked in the owner's terms:** the frame in everyday language, for a process question the flow with "we are here", per option the consequence the owner would feel (time, cost, risk, what users notice) with nothing left untranslated, the recommendation first, and a visible draft before a UI/UX question. In Claude Code, sketches and mockups go in the `AskUserQuestion` option preview. The steward command, the Antigravity skill, `AGENTS.md` and the Copilot instructions point to this rule and keep the relay guardrails.

*Red runs, memory and temp space*
- [recommended] **A red run can re-test only what failed, opt-in per stage.** One retry rule covers the train's merge suite, `finish --tests` and `test_select` steps. On a red run the whole command runs once more with `PROCESS_HEAL_NARROW=1`. Each pytest session that is safe to narrow then runs only its failed tests, at most five in total; everything else runs whole. A project opts a unit in with `{"stage": "<stage>", "narrow": true}` in `red_ids` (`docs/process/testing.local.json`), or `{"stack": "<name>", "narrow": true}` for a `test_select` step, optionally with `"lane"`. Without that entry nothing changes. The tool checks everything else itself: a session that stopped early, had a setup or collection error, or failed more than five tests runs whole. A green re-run certifies the tree, also for the merge. The certificate carries `retried` and `first_log`. Each healed test lands in `<git-common-dir>/process-flakes.jsonl` and is printed as "flaky — a defect"; three heals in 14 days raise a `flaky` finding on the tower. A test that fails again is a real red.
- [required] **Under `PROCESS_HEAL_NARROW` a recipe may skip only steps that cannot fail the stage**: a trend line, a report, or the write of a memo or certificate. It must skip a write that would record the narrowed run as a full measurement, such as a coverage memo for the tree. It must never skip a threshold (`--cov-fail-under`), a certificate check, or a diff or leak check. A stage with such a step sets no `narrow`, unless that step still runs and can fail on the narrowed run. The tool cannot see a skipped check; the entry is the project's word.
- [required] **A memory kill is an environment abort, never a red test.** This covers exit 137 or −9, `Error 137` or `Killed` from make at any level, and a rise in the host's `oom_kill` count. Nobody is blamed. `finish` and `test_select` repeat once and exit 75 after a second kill. `"test_workers": <n>` in `testing.local.json` exports `PROCESS_TEST_WORKERS`, halved for the repeat; read it in your runner (`pytest -n "${PROCESS_TEST_WORKERS:-4}"`). A timeout stays red.
- [required] **A lane host change during a run certifies nothing.** The lane host is read before every certifying run and must be unchanged after it.
- [recommended] **Temp space stays clean.** `scripts/process/tidy.py --tmp` lists your leftovers in temp space, RAM first, each with the reason it stays. `--tmp --yes` removes only folders that are provably unused and hold nothing the project lacks. It keeps nested repositories, registered and linked worktrees, and clones with local commits, a stash or changes. The steward may run it without asking. The tower shows `leftover-tmp` (high in RAM, low on disk) and `tmp-in-ram`. The new rule: never put checkouts, worktrees or build output on a tmpfs. Create scratch folders with `mktemp -d` and remove them when the run ends.

*The tower view*
- [recommended] **One status rule** (`tower_ui.py`): the newer word wins against the session start. A `blocked` or `failed` report or a train hold written after the current session started shows as such; an older one shows as `earlier: …` under `running`. A run whose session is gone or dead with no report of its own and its phase not over is `ended` instead of `idle`. A busy process in a worktree without a record lifts `idle` to `running`.
- [recommended] **What waits on whom:** each row carries `waits_on` (`permission` with the prompt's target, `steward`, or `train`) and its reason. The page has sections: Waiting (rows that wait, and the open `DECISION NEEDED` questions), Working (with minutes quiet), Needs attention (findings no row speaks for, including any high or medium finding on a row whose status does not show it), Idle worktrees, and Leftovers. Leftovers are collapsed: idle rows without a session, a busy process or a high/medium finding, quiet for 6 hours. Every row names the processes in its worktree (systemd unit or command name, never arguments).
- [recommended] **A question shows on the branch that asked it.** A plan copy a branch inherited unchanged from `main` asks nothing for that branch. `main`'s own question stays on `main`, and a quiet worker on another branch still gets `question-unrouted` (high).
- [recommended] **Plans of a row:** a branch whose name resolves no issue (`plan/…`, `fix/…`) gets the plans it changed itself, committed or not (#472's attribution first). A branch with no commits of its own has nothing in flight, not "paths unknown".
- [recommended] **Freshness:** one background builder builds the table once for both views. A request is answered at once from the last snapshot, with "as of N s ago" and "loading…"; the slow sections (local checks, Codex traces, lanes, finding sources) refresh on their own clock and show their own age. Plans are parsed once per content. On a synthetic clone (10 worktrees, 500 plans) the age on screen fell from p95 36 s to 13 s.
- [recommended] **Unlock and logs:** Unlock answers at once (a reserved connection serves only the token check) and shows "checking…", 429 or 503 with the wait. An open log can be followed live: every 2 s, the last 200 lines, pinned to the end until you scroll up. Lock drops the unlocked state and any reply still in flight.
- [optional] **Finding sources for modules** (`tower.py`, `FINDING_SOURCES`): a template module can add findings with an optional `branch`, `paths`, `bytes`, `ram` and `test_id`; each source runs under its own timeout and costs one low `local-findings-error` when it breaks, never the table. `tmp_scan` (temp leftovers) runs on every slow refresh with a 10 s timeout and keeps only its own cache, so a removal by `tidy.py --tmp --yes` shows at once; `flakes` is reused for 300 s.
- [optional] **Prompt detection** reads the last 30 screen lines (was 15) and takes a harness's recorded `pending_prompt` first.

*Harnesses and review routing*
- [recommended] **Reviews go to another model family on their own.** A review started without `--harness` runs on the first harness of the policy's new `review_routing` that is set up on the host and is of another family than the authors: plan reviews Codex → agy → Claude, code reviews agy → Codex → Claude. Every skipped candidate is named in the run's `route`; `--harness` still wins. From Tier 3 a plan review passed on another harness also gets a second Claude review of the same plan text before execute starts; execute waits for that review's own pass.
- [recommended] **agy reviews are attested like Codex reviews.** They run under the same supervisor in print mode with the output schema, inside a read-only `bwrap` sandbox (host read-only, own process namespace, tmux, session bus and agent sockets hidden), and `dispatch.py handoff <branch>` verifies, attests and pushes them. Without `bwrap` the route skips agy.
- [recommended] **agy workers get their own grants per run.** Brainstorm, plan and execute run `agy -i` in tmux with a per-run settings file that trusts only the worktree and allows what the phase's prompt names; more grants go into `allow_extra.<phase>`. This is no security boundary — only server-side branch protection holds `main`.
- [recommended] **A waiting agy dialog is visible.** `dispatch.py watch-prompts` (run by `autopilot`) records it as the run's `pending_prompt` (target, text, since), which the tower shows; a dialog still open after `grant_grace_minutes` (2) stops the run with a `failed` report `needs grant <target>`.
- [optional] **Effort per review.** Codex commands pass `-c model_reasoning_effort={effort}`; a cell without an effort takes `effort_defaults` (`medium` for review and plan review; a local `{}` clears them). A Tier 3 plan review has its own `plan_review` cell (Codex: `gpt-6-sol`); a cell may name its `harness`.

*Review evidence (`attest.py`)*
- [recommended] **Range from what the reviewer saw** (`attest.py`). With no `--base`/`--head` and no bundle, attest takes the range from the riding report's `artifact: base=… head=…` header. A short hex SHA is resolved and printed. A ref such as `HEAD` or a branch name counts only when the bundle or the report names the same commit. Reports that name different ranges are refused.
- [recommended] **Plan-review work id.** `--plan-review` appends `-plan` to `--work`, so pass the plain id. `--work X-plan` is now written once as `X-plan`. A plan whose own slug ends in `-plan` keeps its name, and when both readings match a plan, attest refuses and names both.
- [recommended] **All refusals in one run.** A malformed field no longer hides the evidence refusals. The round-cap refusal lists every accepted id, and a plan review gets no "no root cause" note.
- [recommended] **Gate code named.** When plan text names gate code, the refusal names the token and its line, and points to `skipped cross-model work=<id>-plan: <reason>`. For a template update whose gate code is exactly as released, the owed-REFUTE message says so. That check runs only when a REFUTE is owed and missing, with a 60 s deadline, and keeps the old text on any doubt.
- [required] **Own gate change dropped back to the release is Tier 2** (`template_verify.py`). Four conditions must hold: the release ships the file, the tip equals the new release byte for byte, the recorded answers are unchanged, and the path is not owned or reserved. The path then stays in the project delta, so a Tier 2 review of the update range covers it. Keeping the own change, or deleting a project-only gate file, stays Tier 3.
- [recommended] **The author's family is measured** (Tier 2+). attest reads the work's report rows: this branch, since the base, local and published. A declared `cross-model` whose measured author is of the reviewer's family is refused: attest the cross-model lens first. Once a cross-model lens of the same content is recorded, a same-family second lens is written as `single-family` and needs no skip line. attest writes a `FAMILY` line after each Tier 2+ pass for this. When the author is not measured, attest prints a note and the declaration stands.
- [required] **Cross-model from Tier 2** (`model-policy.json`: `review_evidence.cross_model_from_tier: 2`, was 3). A Tier 2 code review of gate code now needs `cross-model`, or `single-family` plus `skipped cross-model work=<id>: <reason>`. A branch keeps the value of the policy at its base until it rebases, and a project may set its own value in `model-policy.local.json`.
- [optional] **A fix after a pass can carry the passed report's lines.** A new review report with the header `carries: .process-work/reviews/<passed report>.md` takes that report's `AC-<n>` lines. It also needs an `artifact:` header naming the attested range, and it names what the fix touched. attest re-checks every carried test at the new head. It refuses the carry, so every line must be named again, when:
  - the fix touches a test, a test helper, test data or fixtures, a runner or CI configuration, or `docs/process/testing.json`;
  - the plan or spec changed since the pass;
  - the carrying report rides beside another review report.

  An earlier review's report that rides again unchanged supplies no lines. Only a reviewer that writes its own report can carry; the supervised Codex/Antigravity report has no `carries:` field.
- [optional] `compact_journal.py` keeps `FAMILY` lines like `REVIEW` lines.

*Remote test lanes*
- [optional] **A lane can run on another host over ssh.** A lane in `docs/process/testing.local.json` with `host` and `remote_root` sends `lane.py run --lane <name> -- …` to that host. The host gets the exact commit and runs it in a fresh clone under its own queue. Before the command it checks itself: git identity, a temp dir not in RAM, `require`, `match_local` (outputs that must equal this machine's, such as the Python build), `setup`, the project's preflights. Output streams back, and the exit code passes through. Declared `artifacts`, `red_ids` reports and the merge suite's stage records come back all or nothing; only the variables in `env` travel. Other keys: `tools` (the commands whose output is the host's fingerprint), `busy_window` with `policy: defer`, and `PROCESS_LANE_SSH` for the ssh command. Anything that keeps a run from being a measurement is exit 75 with a `lane-busy … remote` line, never green and never red: the host busy or unreachable, a dropped connection, a failed check, tools changed during the run. A lane without `host` behaves as before.
- [optional] **Only committed policy travels.** A remote run refuses a dirty worktree and a `testing.local.json` that is not exactly the committed one (untracked, excluded or skip-worktree). Otherwise the host would test another policy than the gates read.
- [optional] **`lane.py doctor --lane <name>`** checks a host read-only (ssh, the bare repo, the profile, the config being the committed one) and stores its fingerprint. Run it after every (re-)provisioning.
- [optional] **Evidence names the host.** Certificates, the train's memo and pre-push stamps from a remote run are keyed by the host's fingerprint. A re-provisioned host is a new key, so old proof is not reused for new tools. A remote run counts for this clone; nothing is shared between clones.
- [optional] **The narrowed re-run works over a remote lane.** Its per-session records go to the run clone and come back. Each remote run continues the attempt's numbering, and a record is never overwritten, so two stages cannot hide each other's failure. A venv inside the clone (`backend/.venv/bin/python`) matches between runs. The re-run must show the same host and fingerprint as the first run.

**Effect.** The steward starts again with one command and asks the owner fewer, plainer questions. A flaky test costs a short re-run of itself instead of a full suite or a skipped gate and stays on record as a defect; memory kills and RAM leftovers no longer turn into red tests. The tower view answers "what is working right now, and what waits on whom" with seconds-old state. Reviews reach another model family without hand routing, `cross-model` now means a second family read the work, and fewer rounds are lost to attest slips. A heavy suite can move to a stronger machine and still yield certificates the gates trust.

**Changed sections.**
- `.claude/commands/steward.md` (all sections — removed; the text lives on in `.claude/commands/tower.md`)
- `.agents/skills/steward/SKILL.md` (removed; now `.agents/skills/tower/SKILL.md`)
- `.claude/commands/tower.md` (new, replaces `.claude/commands/steward.md`, with the changed /steward and Loop sections)
- `.agents/skills/tower/SKILL.md` (new, replaces `.agents/skills/steward/SKILL.md`)
- `.claude/commands/plan.md` (/plan), `.agents/skills/plan/SKILL.md`, `.github/prompts/plan.prompt.md`
- `.claude/commands/execute.md` (/execute)
- `.claude/commands/review.md`, `.agents/skills/review/SKILL.md`, `.github/prompts/review.prompt.md` (/review)
- `AGENTS.md` (Steward channel; Temp space — new)
- `.github/copilot-instructions.md` (Steward channel; Temp space — new)
- `docs/process/tower.md` (The tower — situation table for parallel work; What it contains; Findings (deterministic); Dispatch and the model policy; Local findings; Minimal LAN view (`tower_ui.py`))
- `docs/process/workflow.md` (Workflow; Parallel agents)
- `docs/process/testing.md` (Testing — how to shape a suite; Test economy — scoped inner loop, full merge boundary; Healing a red run — new; Temp space — new)
- `docs/process/train.md` (The merge train — one full suite per batch; Red, undefined, aborted)
- `docs/process/verification-independence.md` (Verification Independence; The review bundle — the portable interface to any reviewer, with "A fix after a pass"; Enforcement)
- `docs/process/risk-tiers.md` (Template updates: "Enforcement migration")
- `docs/process/releases.md` (Updating the process template)
- `docs/process/journal-state-plans.md` (Review attestations: the `work` row)
- `docs/process/model-policy.json` (`review_routing`, `effort_defaults`, `review_evidence.cross_model_from_tier`; the Antigravity render also `phases`, `review_timeout_minutes`, `grant_grace_minutes`)
- `docs/process/model-policy.codex.json` (commands with `{effort}`, `effort_defaults`, `tiers.3.plan_review`)
- `docs/process/model-policy.antigravity.json` (`phases`, `effort_defaults`, timeouts, Tier 3 review cell `gemini-4-neon`)
- `scripts/process/flakes.py`, `scripts/process/heal_plugin/pytest_heal.py`, `scripts/process/tmp_scan.py` (new)
- `scripts/process/`: `train.py`, `finish.py`, `test_select.py`, `certificate.py`, `testing_config.py` (`red_ids` `narrow`, `test_workers`, remote lane profile), `tidy.py` (`--tmp`), `tower.py`, `tower_ui.py`, `process_kpis.py`, `lane.py`, `pre_push.py`, `dispatch.py`, `_dispatch_codex.py`, `attest.py`, `attest_evidence.py`, `template_verify.py`, `compact_journal.py`

**Update.** `template_update.py` as usual, then the migration: steps 1–3 apply to every project; the other steps only where their condition holds or the project opts in. An overlay anchored on a changed section is re-read and re-stamped (the overlay gate names it).

**Migration.**
1. Required. Old command files gone: `test ! -e .claude/commands/steward.md && test ! -e .agents/skills/steward` succeeds. A project that owns one of them (`.process-owned`) — the update restores it unchanged — deletes it by hand, or renames its own copy to `tower`, changes every `/steward` inside it to `/tower` (heading, `/loop` line) and moves its `.process-owned` line along. Check: `! grep -q 'steward' .process-owned` and `! grep -rq '/steward' .claude/commands .agents/skills` succeed.
2. Required only if `docs/process/commands/steward.local.md` exists: `git mv` it to `docs/process/commands/tower.local.md`; set its head to `overlay-of: .claude/commands/tower.md` (an Antigravity-only project: `.agents/skills/tower/SKILL.md`); rename an anchor on `"# /steward"` to `"# /tower"`; re-read, then `python3 scripts/process/check_overlays.py --stamp docs/process/commands/tower.local.md`. Check: `python3 scripts/process/check_overlays.py` is green.
3. Required. Running steward sessions: stop a `/loop … /steward` (it now starts Claude Code's pull-request watcher) and restart with `/tower`. Check: the session's scheduled tasks name no `/steward`, and `/tower` starts the steward's loop.
4. Optional, per stage (narrowed re-test). Pick a merge-suite stage whose post-steps do not read what its tests produced (goldens, `git diff --exit-code`, leak, duration or warning checks). Confirm it has no step that can fail the stage besides its tests, such as a `--cov-fail-under` threshold or a certificate check. If it does, leave the stage out. Wrap only its non-verdict writes, such as a trend line or a coverage memo of the tree: `if [ -z "$$PROCESS_HEAL_NARROW" ]; then <write>; fi`. Then add `{"stage": "<stage>", "narrow": true}` to `red_ids`. Optionally set `PROCESS_HEAL_STAGE=<stage>` in the stage's recipe. Check: `grep -n PROCESS_HEAL_NARROW Makefile` shows only write lines, no threshold or check. `python3 -c 'import sys; from pathlib import Path; sys.path.insert(0, "scripts/process"); import testing_config as t; print([e for e in t.load(Path("."))["red_ids"] if e.get("narrow")])'` lists the stage. A red run of the stage prints `flakes: <n> failed test(s) in <stage>: …`, not `flakes: no narrowed re-run — …`.
5. Optional (memory). Add `"test_workers": <n>` to `testing.local.json` and read `PROCESS_TEST_WORKERS` in the stage's pytest call. Check: `grep -n PROCESS_TEST_WORKERS Makefile` shows the call.
6. Required only if `red_ids` has `junit` or `retry` keys (an earlier, unreleased form): replace them with `"narrow": true`. Check: `! grep -nE '"(junit|retry)"' docs/process/testing.local.json`.
7. Required only for a project that owns `docs/process/model-policy.json` (or the Codex/agy policy) in `.process-owned` and wants routing or agy grants: copy the new keys from the template — `review_routing`, `effort_defaults`, and for agy `phases`, `review_timeout_minutes`, `grant_grace_minutes`; for Codex `-c model_reasoning_effort={effort}` in both commands. Check: `grep -c '"review_routing"' docs/process/model-policy.json` prints 1, and `python3 scripts/process/dispatch.py start --issue <n> --phase review --dry-run` prints a `review route —` line.
8. Required only for a project whose agy local overlay sets a top-level `command`: the template's `phases.<phase>.command` now wins for brainstorm, plan, execute and review — move the command into `phases.<phase>.command` and replace an own `--settings …` with `{settings}` (its keys into `allow_extra`). Check: the dry run prints neither "grants are NOT applied" nor an unexpected command.
9. Recommended, only for a project whose local Codex `command` has no `{effort}`: add `-c model_reasoning_effort={effort}` before `{prompt}` (otherwise the effort is dropped with a note). Check: the dry-run argv of a review shows `model_reasoning_effort=medium`.
10. Recommended: stop passing `--harness` by hand for reviews; a project that wants every review on its own harness sets `"review_routing": {"review": ["claude"], "plan_review": ["claude"]}` in `model-policy.local.json`. Check: the dry run names the chosen harness and reason.
11. Optional, to adopt a remote lane (an existing `lanes` configuration without `host` keeps working unchanged):
    1. Provision the host (packages, git identity, `/tmp` on disk, the same Python build) and run `git init --bare <remote_root>/repo.git` there.
    2. Add the lane keys to `docs/process/testing.local.json` and commit the file; a project that keeps it excluded must track it first. Check: `python3 scripts/process/lane.py doctor --lane full` exits 0 and prints `✓ docs/process/testing.local.json is HEAD's`.
    3. Route the heavy commands through `scripts/process/lane.py run --lane full -- …`, and give each narrowed stage that runs there `"lane": "full"` in its `red_ids` entry. Check: `lane.py doctor` prints no `merge_suite` hint and no `red_ids` lane hint.
    4. After every re-provisioning, run the check of 11.2 again.
12. Recommended: restart a running `tower_ui.py` server so it runs the new code. Check: the page header shows "as of N s ago" and the sections Waiting, Working and Leftovers.
13. Recommended: a server started with a long `--cache-seconds` (for example 900, as a workaround for slow builds) drops it; the default is enough now. Check: `pgrep -af tower_ui.py` shows no `--cache-seconds`.
14. Required only for a template update in flight that dropped its own gate change back to the release: that path moves from migration to project delta, so the acknowledgment's fingerprint changes. Run `uv run --script scripts/process/template_verify.py --base <integration-base> --ack <owner>`, then commit the acknowledgment. Check: `uv run --script scripts/process/template_verify.py --base <integration-base>` reports no `ack_expired`.
15. Optional: a project that wants the old cross-model floor sets `review_evidence.cross_model_from_tier` in `docs/process/model-policy.local.json`. Check: `grep -n cross_model_from_tier docs/process/model-policy.local.json` shows the value the project wants, or nothing.

**Residuals.**
- A check skipped under `PROCESS_HEAL_NARROW` is invisible to the tool; only the rule and the project's `narrow` entry guard it.
- `PROCESS_HEAL_NARROW` reaches every stage of the re-run, not only the opted-in one.
- Stages run in parallel (`make -j`) never narrow.
- A recipe that sets its own `PYTHONPATH` hides the plugin: it never narrows (the run repeats once without it and the plugin stays off for 30 days).
- A multi-step `test_select` run may re-run an earlier step that already healed; the outcome is right, only the time is spent.
- A `--retry` or full-run heal writes no line to the flake ledger; only narrowed heals are counted.
- Data that is not under git, next to a clean clone in `/tmp`, is removed with that clone.
- Tower freshness on a large real clone is measured only on the synthetic one (p95 13 s against the 15 s budget); the page's "as of N s ago" shows the real age.
- A worktree under a symlinked parent directory may show its processes as "no process attached".
- The age of a cached source finding (`flakes`) does not advance during its 300 s cache.
- A follow-up log poll can overlap once after switching between logs; write buttons can keep their old state until the next state answer (the server checks the token on every write).
- A malformed `pending_prompt` (not an integer time) is ignored without a note; the screen and `stale` still apply.
- agy grants limit a cooperative worker, not an attacker: a test runner runs any code and a commit can pass `--no-verify`.
- The review sandbox keeps the network; abstract sockets and sockets outside the hidden folders stay reachable.
- With no harness of another family set up, a review runs on the base harness as `none-other`; the attest evidence judges it.
- `pending_prompt` is measured from first sight, so the 2-minute grace needs `autopilot` at least once a minute.
- An `also` harness not set up on the host lets execute proceed without the Tier 3 second review (named in the chain output).
- A `REVIEW` or `FAMILY` line typed by hand bypasses attest, as before.
- When no report row measures the author, `cross-model` stands as declared; attest prints a note.
- A journal outside `.process-work/` (`--journal-dir`) counts as content, so a second lens must be attested again after an attest commit there.
- A carry is refused rather than allowed whenever a changed path might move a test, so some harmless fixes still need every line named.
- The release-identity wording is checked only when the attested head is the checked-out `HEAD`.
- In an issue worked in phases, a report from an earlier phase that is already on the base can ride again unchanged; it is not recognised as used.
- A local absolute path inside a remote lane's `env` value or a glued option (`-I/abs/…`) is not detected. Keep `env` values free of checkout paths.
- Two remote stages of one attempt that run at the same time make the second one exit 75 instead of healing. The merge suite runs its stages one after another.
- A tool upgrade on a remote host between the final re-probe and the certificate write is not seen.

Details: [Plan](docs/analysis/2026-12-01-v2.117.md) with its parts [ops](docs/analysis/2026-12-01-v2.117-ops.md), [tower](docs/analysis/2026-12-01-v2.117-tower.md), [harness](docs/analysis/2026-12-01-v2.117-harness.md), [lane](docs/analysis/2026-12-01-v2.117-lane.md), [review](docs/analysis/2026-12-01-v2.117-review.md); [v2.115](docs/analysis/2026-12-01-v2.115.md), [v2.116](docs/analysis/2026-12-01-v2.116.md); #475, #453, #484, #490, #493, #492, #489, #473, #481, #472, #476, #477, #478, #479, #491, #292, #488, #487, #485, #486

## v2.114.3 — Review of v2.108–v2.114: updates keep what a project has; attestation, merge train and gates read correctly again · 2026-11-30

**Why.** A review of the last ten releases found defects the green suite did not show, because `v2.113.0` deleted the tests that covered them: an update could delete a project's opt-in modules (and turn a registered inventory gate red) or freeze an Antigravity project's adapters; the attestation accepted a called helper or a log line as the named test; the merge train misread `bash -eo pipefail …` and `python3 -I -m pytest`; and several gates failed open or misread their input.

**What changes.**
- [required] **Updates keep the modules and harness a project has:** `modules` is a real answer once one is recorded (no longer hidden), so copier's comparison render of an update reads it as recorded — before, every update since `v2.113.0` deleted the files of an opt-in module switched on, and a plain `copier update` brought a core module switched off back. A module whose key an older answers file does not record counts as installed (it was standard before `v2.113.0`), a recorded `false` beside the module's own file counts as the lost record it is (also where `template_update.py` runs without PyYAML), and the Antigravity adapters follow the `harness` answer.
- [required] **The attestation checks the named test again:** a called helper (also in an arrow, lambda or expression body, after `try`), a log line or a Playwright `test.describe`/`test.step` title no longer passes for a test, while attributes, modifiers and qualifiers still name a declared one (`@Test(.tags(.critical)) func …`, `void TestFoo::addsTwo()`, `[Theory, InlineData(1)]`, a title literal on its own line or after a `.each` table). A Python test method resolves along the base classes in Python's order, a base's skip mark reaches it, a name the class sets to `None` hides it, and a class pytest does not collect (an `__init__` of its own or inherited, a `@dataclass`, with no base from elsewhere) is refused. `attest.py` refuses before its first write when git's index is locked, a record was staged anew or a `--with` path is ignored by git, stages and commits each path literally (`r[1].md` is not a pattern), takes the line back out when `git add` fails, and commits only the bytes it checked.
- [required] **Gates no longer fail open:** an unreadable journal no longer lets a Tier-2-Light skip clear a plan; the UI hygiene scan reads URLs, unquoted `href=//…`, regex literals and plain CSS (`//` is a comment only at a line's start or after a space or `;{},)`) and lines holding a lone CR or U+2028.
- [recommended] **Merge train reads options per interpreter** (`bash -eo pipefail`, `python -I`, `python -Im`, `ruby -Ilib`, `ruby -C dir`, `ruby -W:…`, `perl -MTest::More`, `node --test-reporter …`, `node --env-file …`) and nested `$((…))`, so a red suite is red and a missing suite file is undefined.
- [recommended] **Antigravity review classes:** a policy that names `claude-` a family reads Claude models as another family, not as a smaller Gemini class.
- [recommended] **tower UI:** a client holds at most eight connections and must send its headers, and then its body, within 15 s each; a worker's note no longer marks another branch failed; remote overlaps and findings (questions, far-behind branches, failed or blocked remote workers) stay between fetches, a remote `blocked` once; a stale token stops polling while a rate limit keeps a right one; a non-ASCII token is a 401, not a 500. Steward instructions name `optimize.py` only where the optimization module is installed.

**Changed sections.**
- `.claude/commands/steward.md` (Improvement loop — the process gets measurably better)
- `AGENTS.md` (Steward channel)
- `.github/copilot-instructions.md` (Steward channel)

**Update.**
- Plain update (`migration: false`). A project installed with `v2.113.0`–`v2.114.1` that never chose the four opt-in modules gets their files on this update (its answers do not say it declined them); to keep them off, run once `copier update --trust --defaults --data 'modules={<all thirteen keys>, sim_pool: false, tower_ui: false, optimization: false, inventories: false}'` — a partial mapping or `modules.<key>=…` does not work; the plain-copier recipes in `BOOTSTRAP.md` list all thirteen keys. From then on a plain `copier update --defaults` keeps the recorded set.
- An Antigravity project installed with `v2.114.0` or `v2.114.1` may get a conflict in `AGENTS.md` (section "Steward channel"): its answers file did not record the harness, so copier sees the file as the project's own. Take the incoming side.

## v2.114.2 — Preserve opt-in modules and `harnesses.antigravity` in `.copier-answers.yml` · 2026-11-30

**Why.** `template/.copier-answers.yml.jinja` still listed only the pre-`v2.113.0` harness and module keys, so `harnesses.antigravity` and the four opt-in modules (`sim_pool`, `tower_ui`, `optimization`, `inventories`) were silently dropped when writing `.copier-answers.yml` — causing subsequent `copier update` / `template_update.py` runs to delete those opted-in files even when explicitly enabled.

**What changes.**
- [required] **Persist & recognize all harness & module keys (`template/.copier-answers.yml.jinja`, `scripts/process/gate_runner.py`, `tests/test_one_owner.py`):** writes `harnesses.antigravity` and `modules.{sim_pool, tower_ui, optimization, inventories}` back to `.copier-answers.yml`, registers them in `gate_runner.KNOWN_HARNESSES` / `KNOWN_MODULES`, and adds a one-owner parity test comparing `copier.yml` against both.

**Update.**
- Plain update (`migration: false`). Projects using `tower_ui`, `optimization`, `inventories`, or `sim_pool` can now pass `--data modules='{..., tower_ui: true, optimization: true, inventories: true}'` once and have those keys retained across future `template_update.py` runs.

## v2.114.1 — Fix JavaScript syntax error in `tower_ui.py` HTML page · 2026-11-30

**Why.** `_HTML_PAGE` in `scripts/process/tower_ui.py` (introduced in `v2.108.0`) was a regular triple-quoted Python string rather than a raw string (`r"""..."""`), so `split("\n")` inside the embedded `<script>` expanded into a literal newline — causing a browser `SyntaxError` that prevented the page from loading any data even though HTTP 200 was returned.

**What changes.**
- [recommended] **Raw string for `_HTML_PAGE` & JS syntax regression test (`scripts/process/tower_ui.py`, `tests/test_tower_ui.py`):** changes `_HTML_PAGE` to a raw string (`r"""<!DOCTYPE html>`) so all JavaScript escape sequences stay intact, and adds a regression test that checks literal escape preservation and runs `node --check` over the embedded `<script>` block.

**Update.**
- Plain update (`migration: false`).

## v2.114.0 — Antigravity CLI (`agy`) harness & Gemini 4 worker/review support · 2026-11-30

**Why.** Teams running `dev-process` across Claude Code, Codex, and Google Antigravity CLI (`agy`) needed Antigravity as a first-class harness — both as an interactive steward/worker session reading `AGENTS.md` + native `.agents/skills/*/SKILL.md` slash commands and as a dispatched worker/reviewer running Gemini 4 models (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`).

**What changes.**
- [optional] **Antigravity & multi-harness template adapters (`copier.yml`, `AGENTS.md`, `.agents/skills/*/SKILL.md`):** adds `antigravity` and `claude+antigravity` to `harness` choices. `antigravity` renders `AGENTS.md` (kernel-checked by `check_kernel.py`), all 11 native Antigravity/Codex skills under `.agents/skills/<name>/SKILL.md` (drift-checked by `check_doc_drift.py` and sanctioned in `check_review.py`), and Gemini 4 defaults in `docs/process/model-policy.json`; `claude+antigravity` renders both Claude Code and Antigravity adapters side by side in the same repository.
- [recommended] **Antigravity worker dispatch & Gemini 4 pricing (`scripts/process/dispatch.py`, `docs/process/model-policy.antigravity.json`, `docs/process/tower.md`):** adds `antigravity` to `HARNESSES` (`dispatch.py start/policy/queue add --harness antigravity`), ships `docs/process/model-policy.antigravity.json` (+ `.local.json` overlay) using `agy -p {prompt} --model {model} --effort {effort} --mode accept-edits` with Gemini 4 defaults (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-3.5-flash-lite`) and USD pricing loaded by `dispatch.load_pricing()`, omits Claude's `SHELL_FORM` block for `agy`, and strips `ANTIGRAVITY_*` env vars on nested starts.
- [recommended] **Gemini cross-model family (`docs/process/model-policy.json`, `scripts/process/attest_evidence.py`, `scripts/process/check_review.py`):** adds `"gemini-"` to `review_evidence.families` so Gemini 4 models qualify for cross-model reviews against Claude and Codex, and registers `docs/process/model-policy.antigravity*.json` in `GATE_FILES`.

**Changed sections.**
- `tower.md` (Dispatch and the model policy)

**Update.**
- Plain update (`migration: false`). Existing Claude/Codex repositories immediately gain `docs/process/model-policy.antigravity.json`, `dispatch.py --harness antigravity`, and `"gemini-"` cross-model recognition; to also install `AGENTS.md` and `.agents/skills/` alongside `.claude/`, switch `harness` to `claude+antigravity` (or `antigravity`).

## v2.113.1 — Operational guardrails restored in lean agent commands · 2026-11-30

**Why.** After trimming `/plan`, `/execute`, `/review`, and `/steward` in `v2.111.0`, a line-by-line review showed that while all rules remained in `docs/process/`, a few high-friction operational edge cases were no longer visible directly inside the command prompts (untracked UI drafts in worker worktrees, `AskUserQuestion` batching, tmux `prompt`/`stale` handling, the `ui-check:` syntax block, skip/refute line placement, `FINDING` blocker fields, and subagent escalation criteria).

**What changes.**
- [recommended] **Sharpened lean commands (`.claude/commands/steward.md`, `plan.md`, `review.md`, `execute.md`):** restores ~12 net lines of high-leverage operational reminders directly inside the four trimmed commands — untracked-draft worktree rule, `AskUserQuestion` batching, `prompt`/`stale` triage, and `merge_suite` constraint in `/steward`; the compact 9-axis `ui-check:` syntax block (including `inherited` and no-`n/a`-with-design-contract) and skip-line placement in `/plan`; `FINDING` `class=`/`at=<path>:<line>` fields, `REFUTE` placement, and delta-to-full-bundle escalation in `/review`; and subagent input checklist + named-judgment escalation rule in `/execute`.

**Changed sections.**
- `.claude/commands/execute.md` (/execute)
- `.claude/commands/plan.md` (/plan)
- `.claude/commands/review.md` (/review)
- `.claude/commands/steward.md` (/steward; Partner & ideation; Loop)

**Update.**
- Plain update (`migration: false`).

## v2.113.0 — Leaner attestation, simplified train shell parser & opt-in specialized modules · 2026-11-30

**Why.** Three subsystems carried disproportionate technical complexity relative to their core duty: `attest_evidence.py` and `attest.py` combined a 600-line multi-language AST/comment/string/JSX skip lexer with ~350 lines of custom `index.lock`/`dir_fd`/`commit-tree`/manual-hook git plumbing (and >1,300 lines of seam-injection and lexer micro-tests), `train.py` maintained a ~185-line hand-rolled POSIX shell substitution and Perl/Ruby/Node flag-cluster parser solely to classify exit-2/127 suite failures, and every default project render unconditionally shipped ~4,300 lines of specialized tools (`tower_ui.py`, `sim_pool.py`, `optimize.py`, `due_measurements.py`, `inventory*.py`) that most repositories never use.

**What changes.**
- [recommended] **Simplified attestation write phase & test-evidence check (`scripts/process/attest.py`, `scripts/process/attest_evidence.py`, `tests/test_attest_evidence.py`):** replaces the custom `index.lock`/`O_NOFOLLOW`/`dir_fd`/`commit-tree`/manual-hook CAS plumbing with native `git add` + `git commit --only -- <paths>` (preserving unrelated staged files, split-index compatibility, and native commit hooks while keeping symlink and `HEAD`-moved guards), simplifies test-existence and direct-skip verification to a concise ~100-line Python AST + multi-language check (relying on `red_evidence.py` for runtime proof), and slims `tests/test_attest_evidence.py` by ~1,330 lines of obsolete seam-injection and lexer micro-cases.
- [recommended] **Simplified merge-train shell parser (`scripts/process/train.py`, `tests/test_train.py`):** replaces the hand-rolled shell substitution and interpreter flag-cluster parser with concise `shlex`-based command/target/entry-file helpers while keeping the full `read_facts`/`decide` suite-verdict matrix green.
- [optional] **Core diet with four opt-in specialized modules (`copier.yml`, `scripts/process/mandate.py`, `sim_pool.py`, `tower_ui.py`, `optimize.py`, `due_measurements.py`, `inventory*.py`):** extracts the 115-line core `mandate.py` reader (`load_mandate`, `steering`, `holds_wip`) so `dispatch.py`, `tower.py`, `plan_drift.py`, `report.py`, `template_update.py`, and `process_kpis.py` stay decoupled, and gates `sim_pool` (`sim_pool.py`), `tower_ui` (`tower_ui.py`), `optimization` (`optimize.py`, `due_measurements.py`, `improvement-weekly.md`, `improvement-monthly.md`), and `inventories` (`inventory.py`, `check_inventory.py`, `inventory_config.py`) behind opt-in `copier.yml` module flags (default `false`; `telemetry` and `process_kpis.py` stay intact in the standard set).

**Effect.**
- Cuts ~2,100 net lines from attestation, train, and tests, removes ~4,300 lines of unused specialized scripts from default rendered projects, and keeps every core gate, review, and KPI contract intact.

**Update.**
- Pure update (`migration: false`). Projects using `tower_ui.py`, `sim_pool.py`, `optimize.py`/`due_measurements.py`, or `inventory.py` can opt back in via `--data` (`modules.tower_ui`, `modules.sim_pool`, `modules.optimization`, `modules.inventories`).

## v2.112.0 — Shared process primitives, batched journal reads & technical-debt cleanup · 2026-11-30

**Why.** Cross-platform locking, atomic JSON/text writes, and `git worktree list --porcelain` parsing were duplicated across `dispatch.py`, `train.py`, `tidy.py`, `tower.py`, `lane.py`, and `_dispatch_codex.py` — leaving `_ChainLock` and `_TrainLock` unprotected on Windows and `_ChainLock` without thread-level serialization — while `dispatch._plan_states()` spawned one `git show` subprocess per journal shard, four static gate scripts still carried `.jinja` suffixes despite having zero Jinja tags, dead helpers (`live_children`, `_delete_branch`) and the retired `v2.77` `attest --archive` shim lingered, and two historical regression-dump test files (`test_audit_hardening.py`, `test_residuals_243.py`) fragmented ownership across seven suites.

**What changes.**
- [recommended] **Single-owner cross-platform primitives (`scripts/process/process_git.py`, `dispatch.py`, `train.py`, `tidy.py`, `tower.py`, `lane.py`, `_dispatch_codex.py`):** centralizes `FileLock`, `try_file_lock`, `atomic_write_text`, `atomic_write_json`, `is_inside`, `worktree_list`, `git_run`, `git_out`, and `git_bytes` in `process_git.py`; wires `_FileLock`, `_ChainLock`, `_TrainLock`, `_try_train_lock`, worktree enumeration (`dispatch.worktree_entries`, `tower.worktrees`, `tidy.merged_local_branches`), and atomic state writes onto those single owners, closing the Windows and in-process thread-locking gaps on `_ChainLock` and `_TrainLock`.
- [recommended] **Batched journal reads in `dispatch._plan_states()` (`scripts/process/dispatch.py`):** replaces N per-shard `git show` subprocesses with `check_review._journal_blobs` + cached `cat-file --batch` (`_blob_texts`), matching the merge train and review gate.
- [optional] **Static scripts, dead-code removal & test consolidation (`gate_runner.py`, `check_architecture.py`, `check_doc_drift.py`, `check_issues.py`, `attest.py`, `tools/bench_train_plan.py`, `tests/`):** drops zero-tag `.jinja` suffixes from four static scripts, removes unused `dispatch.live_children` and `train._delete_branch`, removes the retired `v2.77` `attest --archive` refusal shim and four retired `v2.27` module flags in `tools/bench_train_plan.py`, and folds `tests/test_audit_hardening.py` + `tests/test_residuals_243.py` into their owning test files.

**Effect.**
- Eliminates cross-script duplication and Windows/thread lock gaps, removes O(N) `git show` overhead in `dispatch.py chain` on mature repos, and trims unnecessary Jinja rendering and fragmented test files.

**Update.**
- Pure update (`migration: false`).

## v2.111.0 — Lean agent commands, trimmed process docs & repository housekeeping · 2026-11-30

**Why.** Process commands (`/plan`, `/execute`, `/review`, `/steward`) had grown to 120–300 lines each by duplicating rules already owned by `docs/process/*.md`, several core docs carried low-level script/IPC internals and pre-`v2.53` history, `tests/test_core_docs.py` repeated ~1,568 lines of prose-wording checks, and the template repository kept 104 closed analysis plans, stale `v2.69` overview documents/PDF, and over 60 old changelog entries directly on `main`.

**What changes.**
- [recommended] **Lean agent commands & harness pointers (`.claude/commands/*.md`, `.github/prompts/*.prompt.md`, `AGENTS.md`, `.github/copilot-instructions.md`):** compresses `/plan`, `/execute`, `/review`, and `/steward` from 874 lines (~61 KB) down to ~140 lines (~15 KB) of sharp step checklists pointing to single-owner rules in `docs/process/*.md` (preserving all headings, overlay hooks, and safety contracts), collapses the repeated 5-line overlay preamble to 1 line across all remaining commands/prompts, and tightens the `## Steward channel` block in `AGENTS.md` and `.github/copilot-instructions.md`.
- [recommended] **Trimmed core process docs (`docs/process/train.md`, `testing.md`, `tower.md`, `verification-independence.md`, `journal-state-plans.md`, `refute.md`, `releases.md`, `optimization.md`):** removes ~650 lines of duplicated script/IPC/parser internals and pre-`v2.53` relics while keeping every `##` section heading, contract, and copy-pasteable starter configuration intact.
- [optional] **Template repository & doc-test diet (`tests/test_core_docs.py`, `docs/`, `CHANGELOG*.md`, `README*.md`, `BOOTSTRAP.md`):** removes 104 closed `docs/analysis/*.md` records (preserved in git history), the stale `v2.69` `OVERVIEW.md`/`UEBERBLICK.md`/PDF and `tools/build_overview_pdf.py`, and three October 2026 maintenance logs; archives `v2.28.2`–`v2.89.0` into `docs/changelog-archive*.md`; and consolidates `tests/test_core_docs.py` from 1,568 lines to ~225 lines of single-owner invariant and command line-budget checks.

**Effect.**
- Cuts per-session command/prompt token overhead sharply (up to ~75 % smaller on `/plan`, `/execute`, `/review`, `/steward`), keeps one authoritative owner per rule, and removes ~19,000 net lines of historical weight from the template repository.

**Update.**
- Pure update (`migration: false`).

## v2.110.0 — Fast CI test harness, shared git/render caching & Spec Kit lint cleanup · 2026-11-30

**Why.** The repository's Linux CI test job had grown to ~20–24 minutes due to repeated per-test Copier renders across workers, thousands of full 164-file `git init`/`add`/`commit` cycles, a 96-case Cartesian TOCTOU matrix, and subprocess-per-case validation loops; meanwhile `test_rendered_lint.py` omitted active modules `speckit` and `sbom`, hiding six `F541` lint errors in `check_speckit.py`, and `test_stale_review.py` leaked a monkeypatched `subprocess.run`.

**What changes.**
- [recommended] **Spec Kit lint fix (`scripts/process/check_speckit.py`):** removes six extraneous `f`-string prefixes (`F541`) surfaced once `test_rendered_lint.py` covers all active modules (including `speckit` and `sbom`).
- [optional] **Faster, leaner test harness & CI (`.github/workflows/ci.yml`, `tests/conftest.py`, `tests/_helpers.py`, `pyproject.toml`):** runs Linux pytest with `-n auto --dist worksteal`, shares a cross-worker locked & normalized Copier render cache (`render_ro`, `render_git`, and `.git`-grafting `init_repo()`), replaces 55 `py_compile` subprocesses with in-process `compile()`, module-scopes pure script fixtures (`ev_mod`, `_train_mod`, `_dispatch_mod`, cached `_mod`/`_train`), de-multiplies the `test_attest_evidence.py` TOCTOU matrix from 96 Cartesian cases to 30 orthogonal cases with cached per-pair seeds, validates malformed inventory configs in-process, fixes a leaked `subprocess.run` monkeypatch in `test_stale_review.py`, pins default `ruff` lint selection (`E4, E7, E9, F`) in `pyproject.toml`, and folds `test_dor_dod.py` + `test_spine.py` into `test_core_docs.py`.

**Effect.**
- Cuts repository CI turnaround dramatically while preserving full invariant coverage and catching lint defects across all active modules.

**Update.**
- Pure update (`migration: false`).

## v2.109.0 — Component-based UI hygiene, `track_refs`, consumer blast radius & Tier-2-Light alignment · 2026-11-29

**Why.** Teams building component-based frontends (single-owner UI primitives and design tokens, e.g. React + Playwright) had to repeat `--ref` design docs on every UI track start, lacked lightweight opt-in diff checks for raw colors, raw HTML sinks, unlisted shared components and shared-primitive blast radius (especially on Tier 1 `/quick` branches), and hit two process rough edges: `dispatch.py chain` stalled on Tier-2-Light plans using `skipped plan-review` while `risk-tiers.md` used `work=<id>:` instead of `work=<id>-plan:`, and Tier 0 overlapped with Tier 1 on single-function behavior changes.

**What changes.**
- [optional] **Opt-in component-based UI hygiene & consumer blast radius (`scripts/process/check_ui.py`, `scripts/process/make_review_bundle.py`, `scripts/process/check_review.py`):** adding `docs/process/ui-hygiene.local.json` (protected in `check_review.GATE_FILES`; zero output when absent) enables deterministic diff checks on both Tier 1 (planless) and Tier 2+ branches using the integration branch's copy as a non-weakening floor (`color_includes_ui`, `color_token_owners`, `token_allowlist`, `component_catalog`, symlink/loop containment, single-owner `process_git.fork_point`, hunk-aware `--literal-pathspecs`/`--no-renames`/`--src-prefix=a/ --dst-prefix=b/` diff parser, quote-aware comment stripper): flags newly added raw hex/`rgb()`/`hsl()` literals outside `token_owners`/`token_allowlist`, flags raw HTML sinks (`dangerouslySetInnerHTML`, `.innerHTML`, `.outerHTML`, `.insertAdjacentHTML(`, `v-html`, `{@html`) without a bound Tier 2+ plan, enforces `component_catalog` registration for newly added or moved-in components under `component_dirs`, and optionally requires a Tier 2+ plan on shared primitive/token changes (`require_plan_for_shared`). `make_review_bundle.py` surfaces newly added shared components, static consumer import counts (direct, side-effect CSS, `require()`, `@import`, and named/type barrel imports) for modified primitives/tokens, and hygiene findings in the UI evidence section while preserving the DoD D8 screenshot hint. `testing.md` adds a copy-pasteable React + Playwright starter configuration and `gate_modes.py restore ui-check` guidance.
- [optional] **Track-scoped default refs (`track_refs` in `model-policy*.json` / `model-policy*.local.json`, `scripts/process/dispatch.py`):** optional `"track_refs": {"<track>": ["<repo-relative-path>", ...]}` mapping validated fail-closed in `load_policy()` (trimmed keys, strict `list`, `_validate_refs` + symlink-loop protection) and automatically merged & deduplicated ahead of CLI `--ref` for non-review starts on that track (including tracks inherited via history, `wip_check`, or `tower.issue_facts`; capped at `MAX_REFS = 10` and strictly never injected on `review`).
- [recommended] **Tier-2-Light `skipped plan-review` fix & Tier 0/1 sharpening (`scripts/process/dispatch.py`, `risk-tiers.md`, `tower.md`, `plan.md`):** unifies Tier-2-Light skip notation to `skipped plan-review work=<id>-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers` across `risk-tiers.md`, `tower.md`, `plan.md`, and Tier 2 warm build prompts, and recognizes it in `dispatch.py:_plan_states()` strictly for Tier 2 plans from the plan's own readable text — never Tier 3+, never from historical journal shards, never bypassing `REPLAN … rebuild`, gate code (in plan prose or committed git diff), or a standing `-plan` block (canonically normalized across `71-plan` / `#71-plan` / `owner/repo#71-plan` over `-z` journal shards and validated passes only). Sharpens `risk-tiers.md` Tier 0 vs Tier 1 so any observable behavior change belongs in Tier 1 (Quick flow + a test) while preserving Tier 2/3 rows, the four tier questions, and the intact-guard exception verbatim.

**Effect.**
- Component-based frontend teams keep design tokens and single-owner primitives clean even on fast Tier 1 branches, give workers automatic design-doc context per track without repeating `--ref`, give reviewers instant consumer blast-radius counts, and run Tier-2-Light parcels through `dispatch.py chain` without deadlocks or weakened Tier 3/gate-code guards.

**Changed sections.**
- `risk-tiers.md` (Risk Tiers; Parceling, UI changes and Tier-2-Light)
- `testing.md` (Areas — gates by what a change contains)
- `tower.md` (Dispatch and the model policy)

**Update.**
- Pure update (`migration: false`).
- Optional for frontend projects: add `docs/process/ui-hygiene.local.json` and `"track_refs"` in `docs/process/model-policy.local.json` (see React + Playwright starter snippet in `docs/process/testing.md`), then arm blocking mode with `uv run scripts/process/gate_modes.py restore ui-check --reason "ui hygiene baseline clean"`.

Details: [Plan](docs/analysis/2026-11-29-v2.109.md)

## v2.108.0 — Minimalist LAN frontend (`tower_ui.py`) and race-safe queue operations · 2026-11-29

**Why.** Operators running parallel workers and the zero-LLM autopilot wanted a quiet, zero-dependency web view reachable from another device on their trusted LAN showing active items, plan progress, the queue, red gates and overlaps, plus rudimentary safe controls without duplicating `dispatch.py` or `tower.py` logic.

**What changes.**
- [optional] **Minimalist single-repo LAN view (`scripts/process/tower_ui.py`):** stdlib-only `ThreadingHTTPServer` serving one calm offline page (pure inline HTML/CSS/JS, zero CDN, light/dark `prefers-color-scheme`, pure DOM `textContent` with strict CSP, 5 s polling only while the tab is visible and active inputs/scroll preserved). Shows active worktrees/sessions (with inline plan + Spec Kit `tasks.md` checklists, on-demand tail-bounded `/api/log`, and `say` / Codex `handoff` / non-`--force` `stop`), `queue.json` (`↑` / `↓` / `✕`), red gates and overlaps. Binds `127.0.0.1:8765` by default; explicit `--host` enables LAN access with `Host` allowlist (DNS-rebinding protection), same-origin `Origin` + `Sec-Fetch-Site: same-origin` CSRF checks, per-client auth throttling, fail-closed Bearer token (`$TOWER_UI_TOKEN` or startup-generated) for writes and non-loopback `/api/log` (plus `--read-only`, `--auth-all`, `--allowed-host`), LAN terminal-output redaction on unauthenticated `/api/state`, stripped local filesystem paths, process-group timeout cleanup, and `TOWER_UI_TOKEN` stripped from spawned `dispatch.py` child environments.
- [recommended] **Race-safe queue operations & hardened locking (`scripts/process/dispatch.py`, `scripts/process/tower.py`):** adds `dispatch.py queue move` (`--to` or `--delta`), `dispatch.py queue drop` (1-based `--index` or canonical `--issue` + `--phase` + `--plan-review`/`--warm`/`--fix`, fail-closed on ambiguity or out-of-range), `dispatch.py queue list --json`, and side-effect-free `queue_load(read_only=True)` (never creates directories or quarantines corrupt `queue.json` on read). Hardens `_FileLock` cross-platform (POSIX `fcntl` + Windows `msvcrt.LK_NBLCK` retry + `BaseException` cleanup), `_QueueLock` migration rollback, and enforces worktree symlink containment + 256 KiB regular-file caps in `tower.plans()` and `tower.questions()`.

**Effect.**
- Teams get an instant, low-noise LAN monitor and basic queue/worker controls with zero extra dependencies while keeping all process invariants, locking and trust boundaries strictly inside `dispatch.py` and `tower.py`.

**Changed sections.**
- `tower.md` (Dispatch and the model policy; Minimal LAN view (`tower_ui.py`))

**Update.**
- Pure update (`migration: false`).
- Optional: run `uv run scripts/process/tower_ui.py` locally, or `uv run scripts/process/tower_ui.py --host 0.0.0.0` on a trusted private LAN / SSH or WireGuard tunnel (stdlib HTTP has no TLS).

Details: [Plan](docs/analysis/2026-11-29-v2.108.md)

## v2.107.0 — Partner-Steward profile, zero-LLM autopilot and lean worker transitions · 2026-11-29

**Why.** Multi-agent operation showed that keeping the Steward as a silent air-traffic controller created friction in both directions:
- routine mechanical phase transitions (`planned → execute`, `pushed → review`, completed Codex review handoffs, queue draining and host-local cleanup) repeatedly woke the Steward LLM and stalled whenever the owner was brainstorming ideas or reviewing frontend drafts with the Steward;
- Tier 1 and Tier-2-Light parcels paid a cold-start session and model switch between `plan` and `execute` even though production needs no independence, while post-review-block `execute` rounds downgraded back to a smaller model (increasing round-2/3 fix-induced blockers), and `chain`/`start` did not yet enforce a fresh plan review after `REPLAN … rebuild`.

**What changes.**
- [recommended] **Partner-Steward profile:** `steward.md` and `tower.md` reframe the Steward as the owner's interactive product/engineering partner (ideation, brainstorming, parcel slicing, brief authoring and disposable frontend drafts via short research/draft subagents) while preserving the strict non-implementing, non-reviewing, non-attesting boundary. Steward watch states add `failed` and narrow to exception/judgment events (`blocked,failed,stale,prompt,review-pass`) when `dispatch.py autopilot` handles routine transitions.
- [recommended] **Zero-LLM autopilot & host-only tidy:** `dispatch.py autopilot [--dry-run] [--tidy] [--tidy-hours N] [--purge-caches]` runs under a non-blocking `_ChainLock` (exit 75 on contention): hands off completed local Codex review runs (with bounded one-shot push retry, failure markers, `SystemExit` isolation and `PROCESS_PHASE` restoration), runs `chain` + `drain` under a fresh remote-head cache, and optionally runs interval-gated host-only hygiene via `tidy.collect_host_items()` + `tidy.apply_host()` (sanitized git env stripping hook `LOCAL_ENV_VARS`, fail-closed untracked `.bundle.md` check, exclusive non-blocking `train.lock` guard around `train/*` pruning; never modifies tracked working-tree files or the git index).
- [recommended] **Lean worker transitions & `REPLAN … rebuild` guard:** `PHASES` remains `("brainstorm", "plan", "execute", "review")` for full backwards compatibility (`merge_route.KNOWN_PHASES` and existing `model-policy*.local.json` stay valid). Optional policy cells `fix` and `build` fall back to `execute` (`--class` still wins over tier); Tier 2+ post-block execute rounds automatically select the `fix` cell (via canonical `has_review_block()`, or explicit `--fix`, never on `/quick`). Tier 1–2 parcels can run warm combined plan+execute via `--phase build` / `--warm` (fail-closed to explicit Tier 1–2, refusing Tier 3 plans, `brainstorm` bypasses and uncleared `REPLAN … rebuild`). `--brief` and repeatable committed `--ref` paths pass Steward decisions and references cleanly to non-review workers (single-pass `build_argv` placeholder substitution, symlink containment check). `REPLAN … rebuild` invalidates prior plan passes and blocks `execute`, `build`, `review` and `chain` code-review queuing until a fresh plan review passes covering the rebuild lines (staying clear after `- [x]` task ticking).

**Effect.**
- The Steward stays fast, conversational and low-token for ideation, UI drafts and decisions while routine phase chaining and host cleanup run deterministically at zero LLM tokens; small parcels skip unnecessary cold starts, and post-block fixes keep reviewer-grade model strength.

**Changed sections.**
- `tower.md` (The tower — situation table for parallel work; Dispatch and the model policy)
- `.claude/commands/steward.md` (/steward; Partner & ideation; Loop; Housekeeping — the repo stays clean)

**Update.**
- Pure update (`migration: false`). Existing `model-policy*.local.json` files need no changes.
- Optional: schedule `uv run scripts/process/dispatch.py autopilot --tidy` on a cron/timer or hook and watch `--states blocked,failed,stale,prompt,review-pass` in `/steward`.

Details: [Plan](docs/analysis/2026-11-29-v2.107.md)

## v2.106.0 — Host hygiene, simulator pool, quiet docs, parceling and re-review relief · 2026-11-29

**Why.** Real-world multi-agent operation exposed five everyday friction points across host resources, documentation changes, UI iteration and re-reviews:
- finished agent worktrees, dead tmux windows, orphaned grandchild test processes, stale `train/*` branches, old logs/bundles/stamps and per-issue macOS CoreSimulator instances piled up until disks filled;
- pure documentation edits (`README.md`, `frontend/README.md`, `docs/process/adr/*.md`) still triggered frontend/backend test suites in `train.py`, `finish.py` and `test_select.py`, while `test_select --class merge --certify` wrote a `"push"` certificate instead of `"merge"`, `gate_runner.py` invalidated its clean-HEAD stamp on path-skipped `exec` gates, feature-branch push targets and `shadow_failed` notes, and `check_plan_structure.py`/`check_ui.py` ran ~4 serial git subprocesses per archived plan;
- routine auto-escaped UI layout/styling changes were escalated to Tier 3, design-contract redesigns lacked an unsealed iteration mode, and `check_ui.py` triggered on docs/lockfiles and bled another surface's `extra_axes` onto undeclared plans;
- splitting work across phased PRs for one issue inherited Phase 1's blocking rounds and could hit a Tier-3 push deadlock, post-review `tasks.md`/`NEWS.md`/`CHANGELOG.md` updates or clean rebases + force-pushes invalidated reviews, and `check_doc_drift.py` / `plan_names_gate_code()` tripped on fenced examples, bare relative links, constants, parametrized pytest IDs and negated mentions.

**What changes.**
- [recommended] **Worktree, process, tmux and disk hygiene**.
  - `dispatch.py` auto-reaps clean merged worktrees (and their verified-merged local branches) on `start()`/`chain()`, extends `DISPOSABLE_IGNORED` for common frontend/mobile/test caches plus strictly validated `worktree_disposable_ignored` in `testing.local.json` (read at the integration ref, fail-closed), adds a 24h activity grace period (`PROCESS_EMPTY_WORKTREE_GRACE_S`) before reaping empty aborted worktrees, supports optional `max_worktrees` in `model-policy.json`, kills dead/stopped tmux windows on `stop()`, `_start()` overwrite and `forget_branch()`, uses `os.killpg` on stop timeouts, and makes `_ChainLock` non-blocking (Exit `75`).
  - `process_git.run_isolated()` and `kill_process_group()` isolate test/gate/lane subprocesses in their own Unix process group and terminate surviving grandchildren on timeout/interrupt (with Windows fallback); `train.py` adds configurable `merge_suite_timeout`/`deploy_timeout`, `SIGTERM` handling and full `_cleanup()` (including `refs/heads/train/<stamp>`) on abort; `merge_route.py` prunes expired stamps on write; `report.py` rotates `reports.jsonl` (max 500 lines / 512 KiB) and fetches with `--prune`; `finish.py` calls `dispatch.forget_branch()`; `tidy.py --apply` cleans merged local branches, stale `train/*` branches, old `.bundle.md` files and dispatch/train logs, batches remote deletes, and adds `--purge-caches` for safe cache cleanup inside inactive worktrees (preserving the `rc = 1` contract).
- [recommended] **Multi-slot lanes and bounded macOS simulator pool**.
  - `testing_config.py` and `lane.py` add optional per-lane `"slots": N` and `"resources": [...]` (leaving `DEFAULT_LANES` and single-slot lock/status contracts unchanged), acquiring exclusive slot locks with `PROCESS_LANE_SLOT`/`PROCESS_LANE_RESOURCE` export and clean FD/env restoration.
  - New stdlib tool `scripts/process/sim_pool.py` (`run`, `status`, `prune`) reuses a bounded pool of `dp-pool-*` macOS iOS simulators (default 3 slots on local `ios-sim` lane), exports `PROCESS_SIM_UDID`/`SIMULATOR_UDID`/`PROCESS_SIM_NAME`, and resets app state without creating a simulator per issue; `tidy.py` reports simulator residue on macOS and runs safe `xcrun simctl delete unavailable` on `--apply`.
- [recommended] **Honest quiet docs, working merge certificates and faster gates**.
  - `testing_config.py` adds opt-in `"inert": "default"` / `"@default"` (`DEFAULT_INERT`, intersected with branch narrowing) and per-stack `"exclude"` / `"include_docs"`; `quiet.py` exempts pure ADR prose `docs/process/adr/*.md` while keeping process rules protected; `test_select.py` stops in-stack prose docs outside test directories from escalating `unmapped="full"`, fixes `run --class merge --certify` to call `clear_run()` and write a `"merge"` certificate via `run_evidence()`, and adds `test_select.py scope`.
  - `train.py` skips `merge_suite` on quiet batches (gates still run), keys `green-suites` on `certificate.evidence_tree()` and reuses valid `"merge"` certificates; `finish.py --apply --tests <merge_suite>` honors quiet ranges and merge certificates while still running custom `--tests` commands.
  - `gate_runner.py` computes `_stamp_context()` over runnable gates (so skipped `exec` gates still cache), normalizes feature-branch `push_targets`, and replays `shadow_failed` notes on cache hits; `check_review._unhomed_plans()` prunes `node_modules`/`.venv`/build directories via `os.walk`; `check_plan_structure.bound_set()` and `check_ui.py` batch archived plan checks in ~2 git calls instead of ~4×N.
- [recommended] **Parceling, UI tier clarity and `design-contracts` iterating mode**.
  - `risk-tiers.md` adds `## Parceling, UI changes and Tier-2-Light` (preserving the core tier table, questions and intact-guard section verbatim): clarifies auto-escaped UI styling/layout in one parcel as Tier 1, shared UI primitives/tokens as Tier 2, a single-parcel Tier-2-Light fast track using existing `skipped plan-review`, and risk peeling; `workflow.md` cross-references it.
  - `testing_config.py` and `make_review_bundle.py` add optional `"parcels"` configuration with touched-parcel reporting and a non-blocking split advisory when > 2 parcels are touched.
  - `check_design_contracts.py` supports `status: "iterating"` (single note, defers ADR/GO/seal checks while keeping contract/pin/ID checks hard); `check_ui.py` ignores non-UI docs/lockfiles in `branch_ui`, stops cross-surface `extra_axes` bleed on undeclared plans, and normalizes relative `./`/`../` paths in `rules:`.
- [required] **Phased-issue support, strict rebase digest, post-review bookkeeping and doc-drift fixes**.
  - `check_review.py` and `attest.py` keep `round` strictly monotonic across phases of an issue while isolating `ROUND_CAP` and plan-review predecessor checks to rounds strictly above the last merged `verdict=pass` on the integration ref, and avoid the Tier-3 push deadlock for new follow-up phase plans when the integration ref already holds a standing `tier >= 2` pass.
  - Shared `_is_post_review_bookkeeping()` exempts `.process-work/`, `specs/*/tasks.md`, `NEWS*.md`, `CHANGELOG*.md` and `changelog.d/*` from invalidating a review; `check_review.canonical_diff_digest()` and `attest.py` add optional `patch=<32-hex>` (strict LF-split, host-config-independent SHA-256 preserving whitespace/indentation, modes, symlinks, hunk function context and binaries, plus anti-evil-merge checks on `train/*`) so clean rebases + force-pushes pass on fresh clones without weakening review security.
  - `check_doc_drift.py` strips fences/comments via `check_review.readable`, enforces repo-root containment, resolves `./`/`../` strictly against `doc.parent` and bare Markdown links `doc.parent`-first, and recognizes module constants and parametrized pytest IDs; `attest_evidence.plan_names_gate_code()` ignores explicitly negated gate-path mentions in the same clause.

**Effect.**
- Agent hosts stay clean on disk, processes and macOS simulators; pure doc edits skip redundant front/backend test runs; frontend overhauls stay parcel-sized at Tier 1/2 instead of Tier 3; and clean rebases, post-review bookkeeping and phased issues stop triggering false re-reviews.

**Changed sections.**
- `risk-tiers.md` (Parceling, UI changes and Tier-2-Light)
- `testing.md` (Test economy — scoped inner loop, full merge boundary)
- `workflow.md` (Plan)
- `modules/design-contracts.md` (The registry entry)

**Update.**
- Pure update (`migration: false`). No mandatory project steps.
- Optional: set `"areas": {"inert": "default"}` and `"parcels": {...}` in `docs/process/testing.local.json`, use `scripts/process/sim_pool.py run -- <cmd>` on macOS instead of `xcrun simctl create`, and set `"status": "iterating"` on a design contract during active UI redesigns.

Details: [Plan](docs/analysis/2026-11-29-v2.106.md)

## v2.105.0 — Parallel gates, faster merge train and honest telemetry · 2026-11-29

**Why.** Local pushes, the merge train and KPI reporting spent minutes on serial or redundant work, while token and context measurements left blind spots:
- `gate_runner.py` executed every active gate serially, repeated setup lookups per gate, re-ran unchanged clean commits across `finish`/`pre-push`, and `certificate.evidence_tree()` spawned three git subprocesses and left loose tree objects behind; pure-stdlib hooks (`merge_route.py`, `report.py`) paid `uv run` overhead, and `process-gates.yml` did not cache `uv`;
- in `test_select.py`, a stack with a `select` command and default `unmapped="full"` escalated to `full` even when the selector returned targets; merge pushes ran stack preflights before checking an already-matching local merge certificate;
- `train.py` read journal shards one `git show` per file, recreated the staging worktree on every probe/retry without an exclusive run lock, deleted merged remote branches one push at a time, and walked entire `node_modules`/`.venv` trees in `_nested_repository()`; `plan_drift.py` ran three full `git ls-tree -r` walks for a handful of named paths, and `dispatch._remote_head()` repeated uncached `ls-remote` calls inside one `start()`/`chain()`;
- transcript parsing missed OpenAI/Codex cache/reasoning fields (risking double-counting) and Claude Code `compact_boundary` events, `process_kpis.py report` computed `flow_items()` five times, `rounds` lacked `--window`/`--json` and did not evaluate `SIZE`/`REVIEW-EXCEPTION` lines, and `process_context.py --cost` lumped all on-demand commands into `mandatory`.

**What changes.**
- [recommended] **Parallel gate execution, fail-closed Clean-HEAD Gate-Stamp, 1-subprocess `evidence_tree()` and leaner CI/hooks**.
  - `gate_runner.py` runs independent active gates in parallel (`--jobs N`, default `min(4, cpu_count)`; `--jobs 1` forces serial) with deterministic main-thread stdout/stderr and serial `gate_events` recording, deduplicates `base_ref`/`protected_gates`/`_pep723`, and caches clean-HEAD passes under `<git-common-dir>/process-gates-ok/<sha256>` (`--no-cache` bypasses; fail-closed across symbolic branch vs. `train/*` vs. detached HEAD, push mode/targets, integration refs, `.copier-answers.yml`, all `docs/process/**/*.local.*`, active local `command` gate scripts, `certificate_env`, `SKIP_SBOM`, `CI`, `--warn`, `--all-notes`, `shadow_failed` and active `exec` local gates; clears stale per-worktree `process-red-ledger` on hit).
  - `certificate.evidence_tree()` computes the bit-identical Git tree OID from a single `git ls-tree -z HEAD` without writing loose objects, and `pre_push.py` forwards it into `test_select.run()`.
  - `.pre-commit-config.yaml` runs pure-stdlib `merge_route.py --hook-check` via `language: python` (`python scripts/process/merge_route.py --hook-check`), `dispatch.py` invokes `report.py` via `python3`, and `process-gates.yml` enables `uv` caching (`enable-cache: true`, `cache-dependency-glob: "scripts/process/gate_runner.py"`).
- [required] **Fixed `test_select` selector escalation, faster merge train and batched git checks**.
  - `test_select.py` runs non-empty selector targets (`action="run"`) even under default `unmapped="full"` while remaining fail-closed (`action="full"`) when the selector returns nothing; pre-indexes tracked and test directories (`O(1)` lookup, shared with `graph.py`); and checks local certificates before merge stack preflights (preserving `#373`).
  - `train.py` reads journal shards in one `cat-file --batch` via `check_review._blob_texts()` (using `git diff --raw --no-abbrev` on branches), guards writing `run()` invocations with an exclusive non-blocking `train.lock` (Exit `75` on contention), reuses existing `refs/heads/train/*` worktrees safely in place via `checkout --force -B` + `clean -ffdx` (`fresh_tree=True` on retry and disk-full; refuses detached/foreign worktrees and submodules), and deletes merged remote branches in non-atomic `--porcelain` batches (distinguishing `[remote rejected]` hook/auth failures from lease rejects).
  - `dispatch._nested_repository()` bounds walks in `node_modules` (depth 1 + `@scope/<pkg>/.git`), `.venv`/`venv` (`src/<pkg>/.git`) and disposable caches; `_remote_head_or_none()` calls `ls-remote` first and memoizes strictly within a scoped `start()`/`chain()` context; `plan_drift.py` replaces 3× `ls-tree -r` with 1× `cat-file --batch-check=%(objecttype)` + `git_environment()` and returns `unknown` for missing explicit tips.
- [recommended] **Honest token, compaction, pricing and context-cost telemetry**.
  - `dispatch.py` normalizes OpenAI/Codex usage (`prompt_tokens`, `completion_tokens`, `cached_input_tokens`, `prompt_tokens_details.cached_tokens`, `input_tokens_details.cached_tokens`) without double-counting cached or reasoning tokens, counts Claude Code `compact_boundary` events without tainting `unstamped`/`sessions`, caches parsed transcripts per process by `(realpath, mtime_ns, size)`, and exposes single-pass `phase_usage_details()` (preserving `PhaseCost` 4-tuple and 5-tuple arities).
  - `check_review.COST_LINE` / `cost_line()` and `finish.py --apply` record optional `in=`, `cr=`, `cw=`, `compactions=` fields when transcripts are measured (omitted when `tokens=-`; accepted by `attest._cost_only`); `check_review.SIZE_LINE` defines one grammar owner for journal `SIZE` lines.
  - `process_kpis.py` computes `flow_items()` once in `report()`, adds `rounds --window SINCE:UNTIL --json` and `SIZE`/`REVIEW-EXCEPTION` reporting, unifies `#`-normalized `_rounds_of_issue()` with single-issue-safe `_work_group()` across `models()` and `execution()`, keeps 4-key legacy `recorded_costs()` dicts, and computes cache-hit rate plus optional USD estimates from `"pricing"` in `docs/process/model-policy*.local.json` (`not configured` / `partial: unpriced models: …` / `estimated`, never silent `$0`).
  - `process_context.py --cost` adds `startup_always_on`, `on_demand_commands` (with command overlays) and `phase_budgets` (identical with and without `--all`) while leaving all existing keys unchanged.

**Effect.**
- Clean re-runs of local gates finish in milliseconds, active gate runs finish faster in parallel, merge trains avoid redundant worktree rebuilds and serial git/push calls, and KPI reports deliver an honest token, cache-hit, compaction and cost baseline.

**Changed sections.**
- `journal-state-plans.md` (Journal)
- `modules/telemetry.md` (The KPI cockpit)

**Update.**
- Pure update. No project steps.
- Optional: to see USD estimates in `process_kpis.py cost`, add a `"pricing"` map (USD per 1M tokens) to `docs/process/model-policy.local.json`.

Details: [Plan](docs/analysis/2026-11-29-v2.105.md)

## v2.104.0 — Fewer review rounds, leaner bundles and bounded context · 2026-11-29

**Why.** Long-running reviews and multi-worktree sessions lost tokens and rounds to unbounded context, repeated findings and six bundle/gate defects (#449):
- the 3-round review limit was prose only, plan-review passes could silently downgrade unattested follow-up rounds to round 1, and speculative "a future writer could …" findings kept reopening static guards;
- delta review bundles with binary files printed the diff twice, omitted companion `specs/<dir>/spec.md` files, and sent full code checklists and duplicated new-plan diffs to plan reviewers;
- JS tests mentioning `.skip` in string literals false-positived as skipped, and standing-block checks could mismatch `#42` vs `42`;
- `rehydrate --codex` injected the kernel and mandatory rules twice, `process_context` missed `journal/issue-<N>/` shards, `tower --json` grew unboundedly with old `done` reports and large diffs, `compact_journal` dropped `ROOT-CAUSE`/`REPLAN`/`REFUTE`/`skipped`/`DECISION owner:` lines, and `model-policy*.json` carried 9 KB of prose comments.

**What changes.**
- [required] **Enforced 3-round review cap, attested plan-review chain and static-guard boundary** (#449).
  - After three distinct blocking rounds (`len(blocks) >= 3`), starting another round requires a cap-bound owner decision (`DECISION <YYYY-MM-DD> owner: round-cap work=<id> …`) or `--exception` / `REVIEW-EXCEPTION` (checked on newly pushed records only — existing history stays green).
  - A plan-review `pass` claiming round 2 or higher is refused unless every prior round is attested as a `block`.
  - Plans for static/structural guards list their covered bypass classes as a closed list; hypothetical future-writer scenarios without a reachable path in the diff are `minor`, not `block`.
- [required] **Correct review bundles and evidence checks**.
  - `--since` bundles with binary files emit `--stat=200` once instead of doubling the delta diff; `specs/<dir>/spec.md` is embedded alongside `plan.md`; `--plan-review` bundles filter the checklist to plan-review obligations, omit code-only warnings and skip duplicate diff hunks for newly added plans.
  - `--since` code bundles (Tier 2+) warn early when `ROOT-CAUSE` or `REPLAN` records are missing (optional `--strict-records` fails closed).
  - JS/TS skip checks ignore string literals while keeping template interpolations (`${...}`) and non-JS languages (such as Rust lifetimes) fail-closed; `latest_verdicts` and standing-block checks normalize `#42` and `42` canonically.
- [recommended] **Bounded long-running context, lazy tower sections and safer cleanup**.
  - `rehydrate --codex` drops the duplicated kernel/rules/overlay block and preserves early, `[pinned]` and recent decisions within its 12-item budget; `process_context` resolves `journal/issue-<N>/` after `_scope()` and caps plan/spec indexes.
  - `tower --json` filters `done` reports older than 7 days (`--all-reports` keeps all) and caps `in_flight` to 20 paths (`--full-paths` keeps all) after `overlaps()`/`findings()`; `--section` computes only required dependencies; `codex_findings` deduplicates identical shards across worktrees; `prompt_minutes` default drops from 10 to 3 minutes; `/steward` polls lean sections.
  - `compact_journal` uses `markdown_read` and preserves all structured gate records; `tidy` safely `git rm`s merged or stale `.process-work/state/<slug>.md` files while protecting unmerged branches; `model-policy*.json` comments shrink by over 70 %, and `REVIEW model=` docs consistently name concrete model IDs.

**Effect.**
- Reviews converge within three rounds with smaller, accurate bundles and fewer wasted re-runs; long-running Codex, Steward and Tower loops stay bounded in tokens and surface stalled prompts faster.

**Changed sections.**
- `journal-state-plans.md` (Review attestations)
- `review-checklist.md` (Design — one owner per behavior)
- `tower.md` (Findings (deterministic))
- `verification-independence.md` (The review bundle — the portable interface to any reviewer; Independence is attested, not assumed)
- `.claude/commands/review.md` (/review)
- `.claude/commands/steward.md` (/steward; Loop)
- `.github/prompts/review.prompt.md` (review)

**Update.**
- Pure update. No project steps.
- `prompt_minutes` now defaults to `3` (was `10`); projects wanting another threshold can set it in `docs/process/model-policy.local.json`.

Details: [Plan](docs/analysis/2026-11-28-v2.104.md) #449

## v2.103.0 — The train merges what is on origin; a full disk warns before it halts; a fold carries no work · 2026-11-25

**Why.** Kenni's train lost runs on 24 and 25 November to four defects in the train and the review gate (#445–#448):
- a local branch behind origin was reported as a merge conflict, and its worker was blamed;
- the 90 % disk limit halted the train three times;
- folding old journal shards made the review gate red for work long merged;
- a test that tried several lanes and caught a busy one turned every red run, the red base included, into an abort.

**What changes.**
- [required] **The train fetches the branches and merges origin's tip when the local branch is only behind it** (#445).
  - It fetches the branches from origin before the plan (`--prune`, explicit refspec).
  - A branch whose local head is an ancestor of `origin/<branch>` boards origin's tip, and the train says so.
  - A diverged branch is held without blame; the message gives the command for each direction.
  - Deleting and `done` work with the tip seen and the tip merged.
  - A failed fetch is named.
- [required] **The disk limit warns; only less than 2 GiB free halts** (#446).
  - At `PROCESS_DISK_LIMIT_PCT` (default 90) the train and `dispatch` warn once per disk and run.
  - Below `PROCESS_DISK_FLOOR_GB` (default 2) they halt as `disk-full`.
  - While a suite runs, the train samples free space. A red or undefined run whose lowest reading fell below the floor is an abort, and nobody is blamed.
  - `DiskUse.full` is replaced by `over_pct` and `low_free`.
- [required] **A deleted journal shard carries no work into a push** (#447). The review gate counts only the `journal/issue-<W>/` shards the pushed tip still holds. A `compact_journal` fold or a prune no longer surfaces a block that already stands on main.
- [required] **Only a real give-up writes a `lane-busy` abort** (#448).
  - `lane.hold` no longer writes the abort line. `lane.give_up` does, called by `lane.py run` and `wait`, by `test_select` and by `finish` when they give up.
  - The line carries `dir=<lane directory>`. The train counts only its own lane directory and lines without `dir=`.
  - A relative `lane_dir` is anchored at the project root.
- [recommended] **A project's test harness removes `PROCESS_SUITE_ABORT`** and the other run variables from its tests' environment (`testing.md`). A library caller that stops after `LaneBusy` calls `lane.give_up`.

**Effect.**
- A stale local branch, a full-but-usable disk, a journal fold or a test probing lanes no longer costs a train run or blames a worker.

**Changed sections.**
- `testing.md` (Unmeasurable is not red)
- `tower.md` (Dispatch and the model policy)
- `train.md` (Boarding — computed, never claimed; The run; Red, undefined, aborted)

**Update.**
- Pure update. New variable `PROCESS_DISK_FLOOR_GB` (default 2).
- A script that read `DiskUse.full` reads `low_free` (the halt) or `over_pct` (the warning).
- A project test harness that passes `PROCESS_SUITE_ABORT` to its tests should remove it.

Details: [Plan](docs/analysis/2026-11-25-v2.103.md) #445 #446 #447 #448

## v2.102.0 — One reader for Markdown headings; a release run that spares the disk · 2026-11-23

**Why.**
- The gates read Markdown headings with about ten patterns of their own (#443, found in Kenni's registry checker). The inputs were found on v2.101.0:
  - `##` with "Regel" on the next line read as the heading "Regel";
  - a fence line such as ```` ```suffix ```` closed a code block;
  - a fence marker inside an HTML comment hid everything after it;
  - U+2028 split a heading.

  A design contract could thereby treat a clause as defined that the rendered document does not show.
- `tools/release.py` stopped on a full disk with a traceback and left a half-written version bump. The suite filled pytest's default temp directory, about 15 GB per run.

**What changes.**
- [required] **One reader for headings.** `markdown_read.py` (new, stdlib only) owns `headings()`, `visible_lines()` and `ambiguity_problem()`. The record readers (`fenced_lines`, `readable`, `uncommented`) move there unchanged and stay importable from `check_review`.
  - **Gates on the reader:** the design-contract gate, the overlays gate, the plan-structure gate, the product frame, the decisions gate, Spec Kit, and the Transitions and Decisions headings. Each reads headings by CommonMark's ATX rules: indent up to 3, never across a line, closing `#` stripped.
  - **What counts as visible:** the reader sees only the text the record readers see.
- [required] **A file that reads two ways is red.** Every gate that reads headings asks `ambiguity_problem` on the same file and fails hard on:
  - fence drift, for example ```` ```suffix ````;
  - a comment that closes inside a fence;
  - U+2028 and other odd line separators;
  - an inline comment spanning a heading;
  - an unclosed comment;
  - a fence indented 4+ spaces without a matching closer;
  - `<!-->`.

  No gate guesses which reading the renderer takes. Template docs are clean, and in Kenni no gated file goes red (4452 files scanned).
- [recommended] **Behaviour changes, named:**
  - a heading inside an HTML comment no longer counts (for example as a required plan section);
  - an indented heading (up to 3 spaces) counts everywhere;
  - a bare `##` never joins the next line;
  - the design-contract Trace also ends at a level-1 heading;
  - an ADR `## Status` indented 4 or more spaces is indented code and no longer counts.
- [optional] **`tools/release.py`.** These are maintainer tooling changes; adopters are unaffected.
  - It checks free space (`RELEASE_MIN_FREE_GB`, default 18) before the bump.
  - It runs the suite in its own temp folder and removes it afterwards.
  - If a step fails before staging, it restores exactly the files the bump and the SBOM wrote, and never the release notes.

**Effect.**
- Every gate reads the same headings a reader sees. A document whose fences or comments can be read two ways is reported instead of read silently.

**Changed sections.**
- `overlays.md` (Overlays: project notes on template docs; What an overlay says)

**Update.**
- Pure update. Overlay anchors keep their hashes, checked against the v2.101 reader for every rendered template doc and all of Kenni's anchors.
- A project file that reads two ways now fails its gate. The message names the line and what to change.
- Not read, as before: headings in list items, block quotes or raw HTML blocks, and setext headings outside the plan-structure gate.

Details: [Plan](docs/analysis/2026-11-23-v2.102.md) #443

## v2.101.0 — Shared behaviour across surfaces · 2026-11-21

**Why.** Kenni tracks shared behaviour with different delivery and proof status on Web, iPhone and Mac. In v2.100 a plan citing separate contracts could fail because they used the same ID prefix.

**What changes.**
- [required] A shared plan can scope its design citations under `### Surface: <surface>` within the Design Contract Trace. The gate and review bundle use the same scope.
- [recommended] Check a decision-critical technical assumption at an existing consumer during planning. The first execution task can supply a new test.
- [optional] Record a target issue per surface. Projects can enable implementation references and story groups in the feature registry.
- [optional] The rounds report counts verdicts, distinct reviewed scopes and verdicts with unknown scope.

**Effect.** A team can review one user goal across surfaces and see where implementation or proof is still due.

**Changed sections.**
- `workflow.md` (Workflow, Plan)
- `modules/design-contracts.md` (Module: design-contracts, Binding a plan to its contract, Declaring the contract)
- `modules/feature-registry.md` (Module: feature-registry — the feature inventory, One entry per file, Acceptance items, Writing rule and split rule, Configuration, Hard vs. best-effort (no false-green))
- `modules/telemetry.md` (Module: telemetry, The KPI cockpit)

**Update.** Pure update. Existing plans and scalar issue references keep working. Projects opting into implementation references should first inventory the required code references.

Details: [v2.101 specification](docs/analysis/2026-11-21-v2.101-issues.md) · [#441](https://github.com/Crashman1983/dev-process/issues/441)

## v2.100.0 — Hardening behind an intact guard; four review rules; one rule for report membership · 2026-11-20

**Why.**
- Downstream (Kenni #488), a consolidation behind guards that stayed in force ran two days as Tier 3. The template had no way to tier hardening below Tier 3 (#434).
- Kenni's reviews use four rules the template lacked: the feature contract first, process ideas reported but not applied, a field trace to the terminal state, one follow-up issue per cause (#436).
- Kenni had to copy the report-membership rule out of `check_review.report_of`. That project delta made every template update of the file a review (#439).

**What changes.**
- [recommended] **Hardening behind an intact guard may be Tier 2** (`risk-tiers.md`). The exception has a limit, three conditions and exclusions.
  - **Limit:** it applies only when Tier 3 follows from the security surface alone.
  - **Conditions:**
    1. the tier claim runs the consumer search and names the surviving guard per path, with `file:line`;
    2. two tests prove it: the hardened check alone, red against the previous version, and the surviving guard blocking the attack without the hardening;
    3. the hardening lands at the boundary's owner.
  - **Excluded:** any change at a boundary's only enforcement point, a loosened or removed security control, any change to gate code, and template updates that migrate enforcement.
  - **Floor:** a change under the exception never goes below Tier 2. The table, the four questions and the categories are unchanged.
- [recommended] **Four review rules** (`review-checklist.md`, `refute.md`):
  - the report states the feature contract in one sentence after its header block;
  - process ideas go under `## Process ideas` and are never applied in the review;
  - the terminal-state bullet gains the vocabulary `persisted | emitted | displayed | cached | ignored by design | future work`, and a table for fields carried across persistence, an API or a worker; a field without one blocks at the usual threshold;
  - follow-up issues are grouped by cause, the cause named once.
- [optional] **`check_review.report_matches_work`** is the public report-to-work predicate (`"issue"`, `"slug"` or None). `report_of` uses it and behaves as before, and `tidy.py` calls it instead of a one-element `report_of`.

**Effect.**
- Hardening that cannot reopen a boundary no longer pays the Tier-3 ritual.
- A review names what the change is for before its findings, and keeps its own process ideas out of the diff.

**Changed sections.**
- `risk-tiers.md` (Risk Tiers)
- `review-checklist.md` (Review Checklist; Does the declared tier hold?; Completeness)
- `refute.md` (Refuting a plan; What happens with the findings)
- `modules/github-issues.md` (Discovered work keeps the form and the trail)
- `.claude/commands/review.md`
- `.github/prompts/review.prompt.md`

**Update.**
- Pure update. No new configuration key.
- Kenni: take v2.99 and v2.100 in one update. Its `scripts/process/check_review.py` then takes the template's `report_matches_work`, and afterwards the file is the render.

Details: [Plan](docs/analysis/2026-11-20-v2.100.md) #434 #436 #439

## v2.99.0 — A retired story keeps its id; no green gate without git; one rule for review passes · 2026-11-20

**Why.**
- Kenni could not dissolve duplicate stories. An empty story was refused, and a deleted one broke every plan that named it and freed its id for reuse (#428).
- On a fresh branch whose tip equals `origin/main`, a lagging local `main` became the base, so changes already on main read as new (#429).
- With `git` missing or timing out, the base search read "no fork point" and the base-scoped gates passed with a note (#430).
- `attest.py` wrote Tier-2 passes the review gate then rejected, and the append-only journal had to be edited by hand (#418).
- attest read registry shorthand as plan criteria and missed loop-generated test titles (#423). A pre-existing refute finding always had to become an issue (#421). The steward's start example lacked `--track` (#420).

**What changes.**
- [required] **No gate is green when git cannot run.** One probe (`process_git.repo_probe`, `git rev-parse --git-dir` under `LC_ALL=C`) runs at the gate runner's entry and before every base search. A directory without `.git` that git searched upward stays today's "no range" note. Anything else fails hard with `git cannot run (…)`: no git on `PATH`, a timeout, dubious ownership, a stale worktree `.git` file, a `GIT_DIR` that names nothing. The base search reads strictly. The registry gate, `--assign-ids`, `check_issues`, `dispatch`, the plan and UI gates and the review gate's history fail closed. `GitReadError` now lives in `process_git`; `check_review` re-exports it.
- [required] **A story can retire as a tombstone.** A story with the field `retired_into` (the stories its content moved to, or `[]`) and `acceptance: []`, with every id it ever had under `retired`, is green. It counts as no missing coverage and its id stays known to the plan gate. It needs no tests, no status and no issue. Hard:
  - an item left in `acceptance`, or no `acceptance` key;
  - an empty `retired`, or `split_into` on a retired entry;
  - tests on the tombstone;
  - a `retired_into` naming an unknown story or itself, or closing a cycle. Chains are allowed.

  With `stable_ids`, a tombstone of the base that disappears is hard (paired by id). A ref to a tombstone's item is a note naming its successors, and hard when there are none.
- [required] **attest refuses a pass the gate would reject.** `check_review.independence_problems` is the one owner of the pass arithmetic: Tier 2+ needs `non-implementing` and `bundle`, Tier 3 `cross-model` or `single-family`. `attest.py` checks it before writing anything.
- [recommended] **A lagging local main no longer decides the base.** When a remote ref contains the tip, a local ref of the same name (or another remote) that is only behind it is skipped. A tip on the integration branch then has no base, as it should. A merge push keeps today's rule word for word. The merge push judging its range from the server's `main` is #431.
- [recommended] **attest reads registry shorthand and loop titles.**
  - `, #AC5` and `/AC73` after a qualified `SID#ACn` are registry refs.
  - A bare `AC<n>` that the registry resolves to an item of a story the plan names makes attest refuse with "qualify `AC<n>` as `<SID>#AC<n>` (line N)" instead of demanding a report line. A plan's own declared `AC<n>` stays its criterion.
  - Template-literal test titles with `${…}` match like `.each` titles, and ``path::`Title` `` names a test.
- [optional] **A pre-existing finding below the threshold stays a residual.** `refute.md` owns the rule. A pre-existing finding becomes an issue when it breaks an AC or DoD of merged work, is a correctness or security defect on main, or the owner decides so. Otherwise it is named as `residual <label>: <reason>` in the REFUTE line's summary (with github-issues: `FINDING … action=accept`).
- [recommended] **`process_git.git_ignored`** is the public owner of "does git ignore it" (`None`: git cannot tell). `check_issues._git_ignored` stays as a wrapper with its old signature.
- [optional] **The steward's start example shows `[--track <name>]`**, required on a first start once `steering.tracks` is set. A docs test pins every start example.

**Effect.**
- A project can merge and dissolve stories without breaking plans or freeing ids.
- A broken git can no longer turn the gates green.
- attest writes only what the gate accepts, and its refusals say what to qualify.

**Changed sections.**
- `refute.md` (What happens with the findings)
- `tower.md` (Dispatch and the model policy)
- `verification-independence.md` (The review bundle — the portable interface to any reviewer)
- `modules/feature-registry.md` (Stable ids; Hard vs. best-effort (no false-green); new: Retiring a story)
- `.claude/commands/steward.md` (Loop)

**Update.**
- Pure update. One new story field, `retired_into`; no new configuration key.
- A clone with dubious ownership, a stale worktree `.git` file or a dangling `GIT_DIR` now fails the gates instead of passing them: fix the clone (`git config --global --add safe.directory <path>`).
- A script that imports `check_issues._git_ignored` keeps working; switch it to `process_git.git_ignored`.

Details: [Plan](docs/analysis/2026-11-20-v2.99.md) #418 #420 #421 #423 #428 #429 #430; follow-up #431

## v2.98.0 — The train loses no hours to foreign causes · 2026-11-16

**Why.**
- Measured in Kenni (last 50 trains): an issue waited a median 4.8 h against 1.1 h of work; 21 of 50 trains ended red; a bisect took up to 3.7 h; the plan phase took a median 346 s before every train.
- The last two Kenni trains ran 6 h and 4 h, red for reasons outside the passengers' code — a full disk, and a review finding about a commit that only mentioned another issue — and the bisect took most of the time (#424, #425, #426).

**What changes.**
- [recommended] **A full disk blames nobody.** The train checks the disk under its worktrees and the temp directory (`PROCESS_DISK_LIMIT_PCT`, default 90 %) before building a tree, before the gates and around each suite run. Over the limit it halts: `result="environment"`, `red_path="disk-full"`, nobody blamed, nothing merged, passengers dropped earlier still reported. A red run that leaves the disk full is an abort under the v2.95 rule, without waiting for load and without a fresh base. A passenger that fills the disk inside its own tree is still found; one that leaves files outside it halts the train instead of being blamed. dispatch's disk refusal inside a suite writes an abort line. `train-phases` counts `disk-full` apart.
- [recommended] **The plan phase reads only branches that can board.** A branch with no archived plan of its own and no `review-pass` report is counted after its ahead/behind check and gets a short line (`not read further: it cannot board`); the expensive reads are skipped. Decisions stay the same. In a bench with 200 such branches the plan took 7.3 s instead of 12.9 s. `PROCESS_TRAIN_PLAN_PROFILE` prints the time per section.
- [optional] **A claim by `(#N)` names its commit and the way out.** The rule is unchanged: `(#N)` at the end of a subject and closing words claim the issue. The review finding now names each claiming commit and says how to resolve it (reword to `see #N`, drop the closing word, or review #N's plan); a `Closes #N` written by the train names the passenger. `commits.md` tells a claim from a reference. `finish` shows a red gate's findings instead of only its summary line.

**Effect.**
- Trains stop losing hours to a full disk; the plan phase stops growing with stale branches; a commit that only mentions another issue is fixed in one step.

**Changed sections.**
- `commits.md` (Message format)
- `testing.md` (Unmeasurable is not red)
- `tower.md` (Dispatch and the model policy)
- `train.md` (Departure; The run; Red, undefined, aborted)
- `modules/telemetry.md` (The KPI cockpit)

**Update.**
- Pure update. No new configuration key.
- A train on a disk over 90 % now halts as `disk-full` instead of running; free space or set `PROCESS_DISK_LIMIT_PCT`.
- `train.py plan` shows branches that cannot board in one short line.

Details: [Plan](docs/analysis/2026-11-16-v2.98.md) #424 #425 #426

## v2.97.0 — Steering with limits: open work measured and held, lanes for heavy runs · 2026-11-13

**Why.**
- Comparing Kenni with a second adopter project (#411–#417): the template costs both about the same per commit, yet Kenni moves slower — 65 issues in progress at once, 156 opened against 26 closed in two weeks, 32 template releases in 30 days. The improvement loop measured none of it.
- `outcomes` read only the 100 most recently updated issues and 50 sub-issues per epic, so a long-running product epic was invisible (#417).

**What changes.**
- [recommended] **`outcomes` reads every open issue and every issue changed in the window**, paged and under a budget (`rateLimit`, a page cap). Sub-issues are read past 50 and resolved only for a `label:`/`title:` marker. A cut list says `complete: false` and names the cut; an epic whose sub-issues were not all read is `missing`, never usable.
- [optional] **New reading `process_kpis.py intake`** (telemetry): issues opened and closed per week, the open backlog, and the issues in progress (label and the workers' latest reports, other hosts fetched first) with claim time, days since the claim and growth — commits on their branches and commits landed through their merge events.
- [optional] **`process_context.py --cost` measures the anchor load:** an `entry_load` block with lines and tokens per harness anchor, subtree anchors and overlays per command; `--trend` gives the same sums at each template release.
- [recommended] **`template_update.py --dry-run` names what an update requires:** per release since the installed one its `[required]` changes and the counts of the others, and the overlays whose anchored sections the template changed.
- [optional] **Release notes carry a mark** from this release on: every change is `[required]`, `[recommended]` or `[optional]`. `required` means security, a broken contract, data loss or a defect that blocks work.
- [required] **Work-in-progress limits from the mandate.** A new `steering` block (`optimization.md`; the key names of an existing project's block are kept): `dispatch.py start` holds an issue's first start to its track's limit (`wip_per_track`, `process_issues_in_progress` for the track `process`), exits 3 at the limit and names it; `--over-wip "<reason>"` starts anyway and records it. Once `tracks` is set, a first start needs `--track <name>` — a steward that starts work without it is refused. In progress counts both hosts (reports published and fetched on a first start; the train and `finish` publish their `done`); silent work is `dormant` after 14 days. A grown issue (`growth_max_commits`, `growth_max_days`) gets a "split or finish" note.
- [recommended] **The process share has a limit.** `share` and the tower judge the process-only share against `steering.process_share_max` over its weeks (default 40 % over 4); the weekly pass ranks an action when it is over.
- [optional] **Update cadence.** `template_update.py --dry-run` names the last update and, with `steering.kit_update_cadence_days`, whether the next is due, due now (a `[required]` change) or can wait.
- [recommended] **`finish --tests` and the train hold lane `full`.** Two heavy runs on one host no longer overlap; the train holds it from after the preboard to before its push. A train that cannot take it ends `lane-held`, nobody blamed. Only with the template's `lane.py`.
- [recommended] **`report.py` refuses a worker that is no branch** (or a detached `HEAD`): the train and the tower match reports by branch. `done` and `idle` may name a known branch already deleted after its merge.

**Effect.**
- The steward and the weekly pass see open work and growth, not only merged work, and the steward starts nothing in a full track; an update can be batched when nothing in it is required.

**Changed sections.**
- `optimization.md` (Goals and how they are measured; The process as a check graph)
- `improvement-weekly.md` (Inputs; Steps; Report)
- `releases.md` (Updating the process template)
- `testing.md` (Test economy)
- `tower.md` (Dispatch and the model policy)
- `train.md` (Departure; The run; Red, undefined, aborted)
- `modules/github-issues.md` (Example label schema)
- `modules/telemetry.md` (The KPI cockpit)
- `commands/prime.md`, `commands/report.md`, `commands/steward.md` (Loop; Housekeeping)

**Update.**
- New optional configuration: the mandate's `steering` block. Without it nothing changes in dispatch.
- **With `steering.tracks` set**, every first start needs `--track <name>`: update the steward's overlay and any script that calls `dispatch.py start` or `queue add`; file work already running with `dispatch.py track --issue N --track <name>`.
- A report under a name that is no branch now exits 2.
- `outcomes` makes more `gh` calls (a few pages per run); on a large repository a run can end `complete: false`.

Details: [Plan v2.96](docs/analysis/2026-11-13-v2.96.md), [Plan v2.97](docs/analysis/2026-11-13-v2.97.md) #411 #412 #413 #414 #415 #416 #417

## v2.95.0 — A load abort is no finding about a passenger · 2026-11-11

**Why.**
- In Kenni, red trains used 37 % of train minutes, 971 of their 1,196 minutes in retry and bisect (process audit, PR #407).
- Train 0519 was a load timeout in a test with a 10 s budget at load 8.2; the base alone was green, yet the search for a culprit took almost three hours.
- Today a lane that stays busy, or a project watchdog, ends as an ordinary red. Under `make -k` an exit 75 becomes make's exit 2. The train then searches and drops a passenger who caused nothing.

**What changes.**
- **A marker the train sets and reads.** For every suite run the train creates an empty file under `<git-common-dir>/process-train/suite-abort/` and passes its path as `PROCESS_SUITE_ABORT`, only to suite runs and preboard probes, never to gates, preflight, deploy or push. A tool that aborts a run for load or a time limit appends one line. `lane.py` does so when a lane stays busy.
- **A run that aborts blames nobody.** A non-zero exit with a marker line, or an exit 75 at the top level, is an abort.
  - The train waits until the load drops below the CPU count (at most 600 s) and repeats the run once on a rebuilt tree.
  - If the repeat aborts too, a fresh base run decides. After a green base the run goes once more: its green or red stands, so a load that passed meanwhile blames nobody. Only if it aborts again it counts red, so a test that hangs every time is still found and its passenger dropped. A red base ends as `base-red`. An aborted base ends the round as `suite-aborted`, result `environment`: nobody blamed, nothing merged.
  - An aborted run never feeds the green memo, a merge certificate or the tree cache. A preboard probe that aborts boards unchecked.
- **Reporting.** Passengers dropped earlier in the same train for a real red are reported on every environment stop and on a red base; a passenger that only conflicted is not.
- **Telemetry.** `red_path="suite-aborted"`, run kind `retry_abort`, `rounds[].aborts` with reason, wait and how the wait ended. `train-phases` names suite aborts apart from a red preflight and counts consecutive trains that stopped on the same kind and subject (the line's first two words).
- **Unchanged:** without a marker and without an exit 75 at the top level, the train decides as before. A green run stays green.

**Effect.**
- A load spike or a busy lane costs one repeat and at most a fresh base and one more run, instead of a search over all passengers and a wrong drop.

**Changed sections.**
- `train.md` (The run; Red, undefined, aborted (new))
- `testing.md` (Unmeasurable is not red)

**Update.**
- Pure update. No new configuration key.
- For projects:
  - A lane that stays busy now ends as an abort, not red, also under `make -k`.
  - A project watchdog can report an abort by appending a line to `$PROCESS_SUITE_ABORT` (`O_APPEND`, without `O_CREAT`).
  - Nested runs and tests that provoke an abort on purpose should run without the variable; otherwise a real red costs extra runs.
  - An exit 75 at the top level of the suite is an abort.

Details: [Plan](docs/analysis/2026-11-10-v2.95.md) PR #407

## v2.94.0 — Less repetition in the run; measurements the tools write · 2026-11-10

**Why.**
- A process audit of the template and of Kenni's history (PR #407) found that a work runs the same checks several times on unchanged content, and that texts invite review rounds the code does not require.
  - `finish` said a rebase voids review digests, which no longer exist since v2.53; a clean rebase keeps the review.
  - `workflow.md` archived the plan before the bundle, the other rules after the pass.
  - The `finish` tail listed `publish_and_prune` steps for other branches' specs.
  - Plan-review bundles ran the full gate runner although the plan reviewer reads no code.
- Merge-only checks were hard only in the push hook. `finish` and the train found such a red only when the push was refused.
- Decisions about the process lacked data that no tool recorded: cost per phase, size at the first review, regressions, who found a finding.
- Owner decision 2026-11-10: the template is frozen until 2026-12-08 — no new rules, gates or required lines. This release only removes effort, corrects text and adds measurements that tools write.

**What changes.**
- **Texts.**
  - The rebase text in `finish` (four places) and in `releases.md`: a rebase that applies cleanly keeps the review; a conflict resolution needs a new round.
  - `workflow.md` and `commits.md`: the plan is archived after the review pass, in a commit of its own.
  - `MAINTAINING.md` records the freeze.
  - `test_select`: a stack that selects through its `select` command no longer reports every source file without a map entry as "skipped here" (Kenni #2954).
- **`finish`.**
  - The tail lists only the branch's own specs; without a fork point it lists all, marked "range unknown".
  - `/finish` starts with `finish.py --apply` (without a train: `--apply --tests`); the separate preview run is gone. `--apply` prints the own specs' `publish_and_prune` lines.
  - Without a remote, the local merge reuses the gate result `check()` saw in the same process on the same HEAD, with a clean tree and the same target.
- **Merge target for the gates.** `finish` and the train pass `PROCESS_PUSH_TARGETS` to the gate runner, so merge-only checks block there, before the push. The train passes none for its base or for a tree equal to the base, which are never pushed. A merge-only red now goes through the train's search for the culprit instead of a refused push. The merge hook still runs its gates (no memo in this release).
- **Plan-review bundles run no preflight.** `/plan` runs the gates after the plan commit, before the bundle.
- **`/speckit-analyze` and `/speckit-converge` are optional at every tier.** No incident and no gate stood behind them as Tier 3 steps.
- **Measurements, written by tools or computed by readers, never by an agent:**
  - `SIZE work=<id> round=<r> lines=<n> files=<n>`: attest writes it beside each code-review REVIEW line — the branch's changed lines without tests, bookkeeping, lock files and changelogs. The REVIEW line itself is unchanged. The bundle header prints the same number. No reader computes from it yet.
  - `COST work=<issue> phase=<p> wall_seconds=<n> tokens=<n>|- [not-measured: <reason>]`: `finish --apply` writes one line per phase in a commit of its own, `docs: record cost — #<issue>`, directly before the archive commit. The phase history now records phase starts. No line without a dispatch record, an issue in the branch name or a fork point. `process_kpis.py cost` reads the lines.
  - Regression suspicion in `process_kpis.py works --window`: for each fix commit, `git blame` at its parent names the merge that wrote the changed lines. A line of an earlier work's merge is a suspicion of that work's regression; review fixes, later phases of the same issue, lock files and changelogs are not. Counted apart from `Regression-of:` trailers. Nothing is written.
  - A finding without `by=` takes the model family of its round's single REVIEW line in `rounds` and `coverage`, shown apart from `by=` in the report.

**Effect.**
- Fewer gate runs per work: none for a plan-review bundle, one fewer in `finish`, and a merge-only red is caught before the push.
- Fewer review rounds started by stale texts.
- The project's history starts carrying cost per phase, size per review round and a regression count, without an agent writing a line.

**Changed sections.**
- `commits.md` (Merging)
- `journal-state-plans.md` (Journal; Retention — growth is unbounded by design)
- `releases.md` (Updating the process template)
- `workflow.md` (Plan; Review)
- `speckit.md` (Setup (once per repo, after the copier render); The Tier 2+ flow)
- `telemetry.md` (The KPI cockpit)
- `/finish`, `/plan`

**Update.**
- Pure update. No new configuration key, no new line for agents.
- For projects:
  - New journal lines `SIZE` and `COST`, only with the telemetry module; compaction keeps them.
  - An extra commit `docs: record cost — #<issue>` before the archive commit of `finish --apply`.
  - `phases/<issue>.json` carries `starts`.
  - Merge-only checks block in `finish` and in the train instead of at the push.
  - `/finish` starts with `--apply`.

Details: [Plan](docs/analysis/2026-11-10-v2.94.md) PR #407

## v2.93.0 — Stable acceptance ids; a design GO only with full coverage · 2026-11-09

**Why.**
- An acceptance item's id was only unique per story. A deleted item left a gap that `--assign-ids` refilled, and moving text up renumbered items silently. A plan citing `NAV-US-003#AC19` could then mean another item, and `attest` read that `AC19` as a criterion of the work (#404 I4).
- A design round reached GO without anyone checking that every visible acceptance item had a design state or an owner decision. Nothing listed the round's states, viewports and themes, so "covered" was a claim in a review file (#404 B).
- The review template's unfilled choice `GO | GO with conditions | NO GO` read as GO.

**What changes.**
- **Stable ids, compared at the fork point** (#404 I4).
  - A deleted item goes into the story's `retired` list, optionally with `split_into` naming its successors. A retired id is never reused.
  - The checker reads the registry at the fork point (`merge_base`) and checks every story that exists there and today:
    - a base id must not vanish without `retired`;
    - a new id must be higher than every base id;
    - an item's text must not move to another id.
  - Without a base (no registry there yet, an unreadable or invalid base configuration, a symlink or a non-UTF-8 blob, a shallow clone, criss-cross, the integration base itself), the checker gives a note, never an error and never a silent OK.
  - References `<Story>#AC<n>` must point at an existing item. A reference to a retired id with `split_into` is a note.
  - `--assign-ids` numbers from the maximum, the base included, so it never reuses an id the base held.
  - `stable_ids: false` in `feature-registry.json` turns the comparison off. It counts only when both the base and the branch say false, so a branch cannot lift the duty for itself.
- **`attest` reads `NAV-US-003#AC19` as a registry reference, not a plan criterion.** An own `AC-19` and a bare `AC19` still count.
- **Design rounds list their states** (#404 B).
  - A round folder carries `states.json`: surfaces, stories, viewports, themes, variants, the element map (each element with one owner and an optional role), and views with their states. `not_applicable` holds catalogue states with a reason.
  - `state_catalogue` on the registry entry names the states every view must answer. The catalogue is the union of the base and the branch, so a push cannot drop a state for its own GO.
  - The duty starts when a push touches the round: a new reference, `draft` → `accepted`, a changed review path, seal or review file, or a new entry file.
  - An accepted, sealed round is checked hard only when the push touches it. Registry or catalogue changes elsewhere give notes, so cleaning up stories never turns unrelated pushes red.
- **Anchors and computed coverage.**
  - An item's `design` holds anchors `<round>/<view>#<state>`. The registry checker validates them when the design-contracts module is active.
  - An item is visible to a round when it has no `owned_by` and its surfaces meet the round's. It is covered by an anchor or by an owner decision with an ID: `DECISION <date> owner <ID>: change|drop <Story>#AC<n> — <reason>`. In a contract, a decision counts only bound to its round (`owner <round>/<ID>`).
  - An accepted entry with GO whose round has an uncovered visible item is an error that names each item.
  - Coverage lost against the fork point is an error for an item that exists and is visible at both ends. Deleted stories and retired items do not count.
  - `check_design_contracts.py --coverage <surface>` prints the table, and the review bundle shows it.
- **Decision lines.** An unfilled choice (`GO | GO with conditions | NO GO`, `GO / NO GO`, `GO or NO GO`) is no decision. A table after the line does not hide it. Decisions in HTML comments and reasons left as placeholders (`<reason>`, `TODO`, `…`) decide nothing.

**Effect.**
- A reference to an acceptance item keeps meaning the same item across releases, and a renumbering shows up in the gate.
- A design GO states, in a computed table, which items it covers and why.

**Changed sections.**
- `feature-registry.md` (Acceptance items; Writing rule and split rule; Stable ids (new); Configuration; Migration; Hard vs. best-effort (no false-green))
- `design-contracts.md` (The registry entry; Hard vs. best-effort (no false-green); The round's state list and element map (new); Coverage — computed, and a GO only with all of it (new); Seed)
- `round-README.md` (Contents; states.json — state list and element map (new); Workflow of a round)
- `surface-contract.md` (9. Decisions)
- `independent-review.md`

**Update.**
- Projects that delete acceptance items list them in `retired`, or set `"stable_ids": false` in `feature-registry.json`. The setting takes effect once the update is merged, because it is read at the base.
- A design round that a push touches needs `states.json` in its folder; `templates/states.example.json` shows the form. Owner decisions on items carry an ID, and items carry `design` anchors.

Details: [Plan](docs/analysis/2026-11-09-v2.93.md) #404

## v2.92.0 — One registry checker for template and project; tokens from Claude Code transcripts · 2026-11-09

**Why.**
- Downstream, the project ran its own feature-registry checker beside the template's. It had a different layout, a different story shape and status, and tests per platform. Its 1714 acceptance items were plain strings, referenced by position (#404).
- Token cost was never measured. The `transcripts` glob could not address Claude Code's per-project directory, so `cost --issue`, `models` and `finish` said `not measured` (#403).

**What changes.**
- **Configurable registry checker** (#404 part A, owner decision).
  - `docs/process/feature-registry.json` holds the template defaults, and a project's choices go into `docs/process/feature-registry.local.json`. Without a local file the checker behaves as before, apart from the item ids below.
  - A `capabilities` layout puts one directory per capability, with a head file `_capability.json` that carries the id `prefix`, and one file per story.
  - Configurable:
    - the id pattern;
    - required story fields;
    - platforms (`surfaces`) and shared proof layers;
    - `tests` or per-platform `test_mapping`;
    - an issue list;
    - an optional story status;
    - roots for test references;
    - `planned:` placeholders;
    - retired fields.
  - Unknown configuration keys fail.
  - Both configuration files count as gate code.
- **Acceptance items carry an `id`** (`AC<n>`, unique per story; references are `<story>#AC<n>`). Optional item fields are validated where present:
  - `surfaces`;
  - `state` (`proven`/`target`, per platform possible; a target needs an `issue`);
  - `tests` per platform;
  - `owned_by` for behaviour a shared layer such as the backend proves for every platform.

  An item without any platform has an implicit one.
- **Test references:** the file must exist. A `::node` is checked segment by segment (AST for Python, substring otherwise), as a note by default or as a failure with `node_check: hard`. A `planned:` placeholder is never proof.
- **One loader for every reader.** The product-frame, issues and plan-structure gates read the registry through the new core module `registry_config.py`.
  - The issues gate checks existence with batched GraphQL queries instead of one `gh` call per reference.
  - Its rule "done needs an issue", which no configuration could reach any more, is gone.
  - The plan-structure gate takes the story pattern from the registry only where the local registry file exists at the integration ref.
- **Migration:** `check_feature_registry.py --assign-ids [--write]` numbers items by position, takes the next free number on a collision, reports ids that do not conform, and keeps the files' formatting.
- **Tokens from Claude Code** (#403).
  - The placeholder `{worktree_slug}` follows Claude Code's project-directory rule; the recommended glob is `~/.claude/projects/{worktree_slug}/**/*.jsonl`.
  - A session file counts only when its `cwd` is the worktree, and its subagent files follow it.
  - The phase history keeps time windows per issue and branch, so every phase of an issue counts, even after the chain stopped the session. A reused branch name, a reopened issue and two issues alternating on one branch are attributed right.
  - One owner, `dispatch.token_reason`, names why tokens are missing: `not-configured`, `no-record`, `no-files`, `remote` or `partial`.
- **Testing guidance:** a fake returns its producer's real wire format, with time zones; time-dependent suites run outside UTC; failure paths are tested from later states too.
- **Probe build:** a cheap build from the design package alone, before the freeze, finds the places an implementer would have to improvise.

**Effect.**
- The project can drop its own checker and keep only project rules. On the project's real registry, the checker finds exactly the 1714 items without an id, and `--assign-ids --write` migrates them.
- Token cost per issue becomes measurable for Claude Code sessions.

**Changed sections.**
- `feature-registry.md` (rewritten: Proven behaviour and addressable targets — not a work log; Acceptance items; Writing rule and split rule; Test refs; Configuration; Overlay: the project's choices; Migration)
- `github-issues.md` (Prerequisites (optional); The issue field)
- `telemetry.md` (The KPI cockpit)
- `testing.md` (What earns a test beyond the happy path)
- `design-contracts.md` (Probe build — a completeness check before the freeze)
- `workflow.md` (Spike)
- `journal-state-plans.md` (Plans)
- `overlays.md` (Where an overlay lives)

**Update.**
- Projects with acceptance items without an `id` run `python scripts/process/check_feature_registry.py --assign-ids --write` once.
- Items that already carry `surfaces` or `tests` need the project's `surfaces` in `feature-registry.local.json`.
- For token measurement, set `"transcripts": "~/.claude/projects/{worktree_slug}/**/*.jsonl"` in `model-policy.local.json`; with `CLAUDE_CONFIG_DIR`, use that path.

Details: [Plan](docs/analysis/2026-11-09-v2.92.md) #404 #403

## v2.91.0 — The train plans faster and says who stays behind · 2026-11-04

**Why.** Downstream, with 603 branches and 247 journal shards:
- `train plan` and every train start took more than 16 minutes (#398).
- Branches stayed behind without a reason in `run`'s output (#399).

On a synthetic repository of the same shape (600 branches, 250 plans), `plan` took 44 s. 94 % of that was starting 14,625 git processes.

**What changes.**
- **Planning reads less.**
  - Branches already merged into the base are sorted out with one `for-each-ref --merged` before any diff; `plan --json` counts them in `no_lead`.
  - Record texts are read once per blob with one `cat-file --batch` and kept per process, never for the working tree.
  - The conflict notes of `plan` come from one `merge-tree --stdin` for all pairs; older git checks pair by pair as before.
  - Two candidates that share no commit beyond the base cost no `merge-base`.
  - The dispatch placement is read once per planning.
  - The own-family rule is read at the snapshot base.
- **Who stays behind, and why.**
  - Every `run` prints the reasons of each candidate that does not board, in `plan`'s words, plus one line for the branches with nothing ahead. It does so whether the run departs, holds or finds nothing to do.
  - A departing run writes the lines into its log before the first build.
  - A holding run overwrites `<git-common-dir>/process-train/last-hold.txt`.
- **Planning time is measured:** a phase `plan` in `phases.jsonl` and in `process_kpis.py train-phases`.
- **Two deliberate verdict changes, both stricter or neutral:**
  - An unreadable plan diff of an already merged branch no longer blocks the other candidates.
  - In one rare case two plans count as two: the base history has a merge, and one side deleted the plan and added it again.

**Effect.** `plan` on the synthetic repository: 43.6 s → 9.2 s, with the same candidates and verdicts. A steward sees in every `run` why a branch did not board.

**Changed sections.**
- `train.md` (Departure — a number, not a judgment; The run)

**Update.** A pure update. Old `phases.jsonl` rows without `plan` stay readable; the plan median counts only rows that carry it.

Details: [Plan](docs/analysis/2026-11-04-v2.91.md) #398 #399

## v2.90.0 — The train keeps what it checked · 2026-11-04

**Why.** Downstream, on one day:
- A train blamed a passenger that had nothing to do with the red test. Another passenger's fix arrived mid-run, the bisection probes already had it and the red tree did not (#391).
- A hold set during a run did not reach the push (#335), and the tower did not show a hold that the train saw (#336).
- `dispatch say` left its text unsent in the input field (#390).
- A remote quick run could not attest on a branch not named for its issue (#384).
- attest miscounted rounds after a replaced block round, so a pass tied with a block and a merge push stayed held (#397).

**What changes.**
- **One snapshot at boarding.** The train reads every branch's SHA and the base's in one `for-each-ref`. Everything it reads for content uses those commits: diffs, plans, review coverage and the template-update check. So does every build of the run, the probes and the rebuild after a drop included. A branch's identity (its issues, its own plans, `Closes`/`Refs`) is still read by name.
  - A commit that arrives during the run rides a later train.
  - A branch that moved since boarding is kept: no `done`, no cleanup. Origin's copy is deleted only with a lease on the boarded SHA.
  - After a push, `done` names the issue again; before, `log base..b` came back empty.
- **Holds before the push.** The train reads the reports again before it pushes. A passenger whose worker reported `blocked` during the run, even if a release followed, leaves the batch, together with any passenger stacked on it. The rest is rebuilt and judged; the phase line names them in `held`. The train compares report sets, never another host's clock.
- **One owner of the hold rule.** `tower.train_holds` serves both the train and the tower. The new tower finding `train-hold` shows a hold that a later report (`idle`, `planned`) hides.
- **`dispatch say`** reads the current Claude Code input line: `❯` with a no-break space, as well as `>`. It never takes a numbered dialog option for the input line. It types only into a readable, empty line, otherwise exit 6 or 7 with nothing typed. If the line turns unreadable after typing, it clears the text before Enter.
- **A remote quick start** needs a branch named `<issue>-…`, because the remote session attests its issue by the branch name.
- **attest** counts the next round past the highest block round, gaps included.

**Effect.** No wrong blame for a moved passenger, no merge over a fresh hold, no half-typed message in a worker's input.

**Changed sections.**
- `train.md` (The merge train — one full suite per batch; Boarding — computed, never claimed)
- `tower.md` (the findings list; the `say` paragraph)

**Update.** A pure update. Remote quick runs need a branch name `<issue>-…`. A local `say_prompt` override written for the `❯` input line can go.

Details: [Plan](docs/analysis/2026-11-04-v2.90.md) #391 #335 #336 #390 #384 #397

