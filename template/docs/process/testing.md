# Testing — how to shape a suite

Mandatory rule 5 says *what* a test must do: prove the acceptance it claims.
This document says *how to shape the suite* that does it. It is methodology,
not tooling — pick the runners your stack already uses.

## The shape: many fast, few slow

Order tests by scope, speed and cost — the classic pyramid, read as a
heuristic, not a quota:

- **Unit** (the base): one function/class, milliseconds, no I/O. Most tests
  live here because they run on every edit and localize a failure precisely.
- **Integration** (the middle): components together — a route hitting a real
  (test) database, a parser over real files. Slower, fewer, and the layer
  that catches wiring mistakes units cannot see.
- **End-to-end** (the tip): a handful of whole-workflow proofs, chosen by
  risk. Every changed **critical contract** — a path from input to durable
  state or visible outcome that users or other components depend on —
  needs fitting evidence of its *actual effect*: an end-to-end test, an
  integration test that exercises the real effect, or a manual trace where
  the review checklist's completeness section allows one; unit tests of one
  piece in isolation alone do not show the effect.

Inverting the shape (many E2E, few units) makes the suite slow and flaky and
is the most common failure mode. When an E2E test and a unit test would prove
the same thing, prefer the unit test.

**E2E evidence is risk-based, not counted per feature** — there is no
per-feature floor and no per-feature ceiling:

- **Fitting evidence per changed critical contract.** Name the test (or
  trace) that shows the contract's actual effect.
- **One test may serve several features** when its evidence fits the
  changed contract — name it instead of writing a duplicate.
- **New tests at the cheapest sufficient level.** Add an E2E test only for a
  critical flow that no cheaper test evidences sufficiently.
- **The rule is no reason to delete tests.** Existing E2E tests stay; a
  consolidation pass may retire a double proof only when a named cheaper
  test covers it, never merely deleted.

Two examples. *Already covered:* a change to checkout price rounding — the
existing checkout E2E test already asserts the charged total end to end; a
unit test pins the rounding rule and the existing E2E test is named as the
effect evidence, so no duplicate E2E test is written. *Second independent
flow:* the same feature adds a refund that writes a different ledger and
notifies another service — a second critical flow no existing test
evidences; it gets its own E2E (or real-effect integration) test, and no
count limit excludes it.

A platform variant (mobile/desktop) earns its own E2E test only where the
*behaviour* differs, not merely the rendering (the visual baseline owns
rendering). The suite is a managed asset: growth is reviewed like code
growth, and a periodic consolidation pass that retires double proofs is
maintenance, not loss.

## What earns a test beyond the happy path

Definition of Ready R2 already names them: the
**negative**, **edge**, **authorization** and **invalidation/cleanup**
cases. The missing negative twin, the closest input treated differently, is
where a bug most often hides. For a change to approval or release, trust,
deletion or concurrency, the first behaviour test covers the critical edge
case — the refusal, the revoked grant, the competing write — through the
path real callers take, at the cheapest level that reaches it. Two patterns worth reaching for:

- **Property-based testing** where the input space is large (parsers,
  serializers, calculations): state an invariant and let the framework
  search for counterexamples (Hypothesis, fast-check, jqwik, proptest …).
  Replay-capable or event-sourced logic gets a property or model test over
  random event sequences: append and replay give the same state, one refresh
  equals two, and the allowed reorderings do not change the result.
- **Regression pins**: every bug fixed — and every finding whose fix changes
  behavior — gets a test that fails on the old behavior; the suite is the
  ratchet that keeps a caught defect caught.

Two more places where a green suite proves less than it seems:

- **A fake speaks its producer's wire format.** A fake for a producer — an
  API, a WebSocket, a queue — returns what the producer really sends: the
  same field names, types, nulls and encodings, and for time, the same
  zone and offset (`2026-11-07T09:00:00+00:00`, not a naive local time). A
  suite with time in it runs in a time zone other than UTC, so a missing
  offset shows up as a wrong hour instead of passing by accident.
  Downstream, every implementation passed all of its acceptance tests
  because the fake returned naive local times, the producer sent UTC with an
  offset, and the run was in UTC; a runtime review found the blockers.
- **Failure paths from more than the start state.** A refusal, a timeout or
  a lost connection is tested from the states a user actually reaches — after
  an edit, mid-list, with a dialog open — not only from a freshly loaded
  screen. The same failure from a later state is a different test.

Two tests that pass and prove nothing (adapted from Matt Pocock's `tdd`, MIT):

- **Tautological:** the expected value is computed the way the code computes
  it (`assert add(a, b) == a + b`, a snapshot recorded from the code under
  test), so it can never disagree. Expected values come from a source
  independent of the code — a literal worked out by hand, an example from
  the spec, a known-good output — never from an old assertion the spec
  contradicts.
- **Coupled to internals:** it mocks the code's own collaborators, calls
  private functions, or checks a side channel (querying the table instead of
  reading through the interface), so it breaks on a refactor and survives a
  real regression. Mock only at the system's boundary — the network, the
  clock, a third-party API — and assert what a caller can observe, layout on
  the rendered geometry.

## Classes, not cases

A structural rule or a recurring defect is caught once, as a class — never
by one more hand-written test per special case (#277). Each new case of a
known kind then costs a line, not a test file:

- **A structural invariant goes into a declarative rule file.** Imports,
  layers, patterns, and "only the owner calls this" belong in a lint,
  import, pattern or owner rule with its allowlist. A test that greps or
  parses source to enforce one rule is the shape to retire.
- **Repeated example cases become a table or a property.** One
  parametrized test reads the decision table from the spec. A property
  searches the cases nobody listed: idempotence, a round trip, two readers
  that must agree.
- **Failure paths are injected at the owner's seam.** A single fixture
  that makes the git runner, the file reader or the transaction fail covers
  every caller's error path at once.
- **A new verification tool names what it replaces.** That can be tests
  deleted, review checklist items, refute scope, or a warn-only text. It
  also names the baseline numbers it should move
  (`process_kpis.py baseline`). A tool that replaces nothing only adds cost.

## Coverage numbers — the honest ceiling

Line coverage measures *execution*, not *verification* — a suite can execute
80% of lines and assert nothing (review AI-generated tests for assertion
substance, not test count). The discipline is the same one the telemetry
module applies to its numbers, where installed: **no universal threshold
gate.** A coverage number is useful
only as a within-project trend (falling coverage on changed code is a review
question) and as a map of what is *untested*, never as a target to optimize.
If you want a stronger signal on critical logic, run **mutation testing**
(Stryker, PIT, mutmut …) there — the mutation score asks the right question
("would the suite notice broken code?") at a compute cost that is only worth
paying on the code that matters most.

## Test economy — scoped inner loop, full merge boundary

Not every change pays for the full suite; **selection runs near the edit,
completeness runs near the merge.** The ladder:

- **Per task** (inner loop): the tests the task names plus the tests its
  changed files reach — via the runner's module graph (`vitest related`,
  coverage-based selectors) or an auditable module map (changed
  `src/<pkg>/` → `tests/<pkg>/`). A scoped green is labeled scoped; it is
  evidence, never the verdict.
- **Per push**: the scoped set again — with **honest fallbacks to full**:
  a changed file the map cannot place, and the categories whose effects do
  not travel through imports (config, tokens/theme, global styles, schema/
  migrations, DI registration, fixtures) always run full. With `unmapped:
  skip`, a branch push names what fell outside the map and leaves the full
  run to the merge boundary: a fault only a full run finds then surfaces in
  the train and sends a batch back instead of one branch — bounded, because
  the train bisects, against a full run paid on every branch push
  (downstream: ten minutes per attempt). A push to the integration branch
  always keeps the full fallback.
- **Per merge boundary** (the batch), the full suite covers the combined
  change by default. `finish.py` names the step. A stage-gate task is its
  speckit twin. Without armed selection, selection is never the last net
  before a merge. With it, the nightly full run is the net
  ([Armed test selection](#armed-test-selection)). A full suite covers every stack.

Why the ladder is safe: selection fails exactly where dependencies bypass
the import graph — and those categories are enumerated as full-run
triggers, while the merge boundary or nightly full run re-proves everything. Why it
is worth it: an inner loop that pays the full suite per push pays it ten
times per batch for what one boundary run proves.

**Completeness paid once must be transferable.** The boundary full run
should also *write* whatever certificate later gates memoize on — a
coverage tree-cert, a build stamp — so a deploy gate that would re-prove
the same tree becomes a memo hit instead of a second full payment. A
deploy re-running the suite the boundary just ran, on the same tree, is
the same double payment this section exists to remove; conversely, a
cert written by a run that did not actually measure the certified thing
(coverage claimed from a non-coverage run) is a false green — the
boundary run earns the cert by running in the certifying configuration.
A certificate is **keyed by what it certifies** — one entry per tree hash,
never a single slot holding "the" certified tree: parallel worktrees each
earn their own, and the last writer must not be able to erase another's
proof (observed: a slot file let concurrent worktrees invalidate each
other's boundary runs). The same goes for any scratch file the run
writes — per run (`mktemp`), never a fixed shared path.

**A remote lane pays for this clone.** Certificates live in the clone's
common dir and another clone pays its own — except through a remote lane: a
`lane.py run` on a configured host pays for this clone, because it exits 0
only when the host ran the pushed tree, clean before and after, under one tool
profile. Every reuse key — certificate, the train's memo, a pre-push stamp —
names that host's fingerprint, so a re-provisioned host is a new key. No
store is shared or imported; the local writers write, recording the host.

The transfer works downhill too: **stronger evidence supersedes weaker.**
A push-time full-run trigger may memo-hit on a certificate that covers
the same tree in a configuration that is a strict superset (a coverage
run covers a plain run) — so the order at a coherence point is: boundary
run first (writes the cert), then push (the gate reads it), then review
and merge (the bundle preflight runs the process gates, never the
suite). One full run per batch; every later gate reads the certificate
instead of re-earning it.

**A bookkeeping-only push runs no suite.** A push whose range changes
nothing outside `.process-work/` and the plans — attest lines, review
reports, decisions, root causes — changes no tested code: the project's push
hook runs the process gates for it, not a test suite, and a certificate is
keyed by the tree without those paths, so a bookkeeping commit on a green
tree is a memo hit. Downstream, half the commits of two weeks were
bookkeeping-only, and one docs-only pre-push held the scoped lane for
fifteen minutes while queued sessions waited. Fewer such pushes help too:
a review round's report and its `REVIEW` line are one commit
(`attest.py --commit --with <report>`), a fix's `ROOT-CAUSE` line rides
the fix commit, and a round is pushed once.
The same holds for **inert** paths (below, "Inert changes"): a range of
bookkeeping and inert paths only is *quiet* — gates, no suite, on the merge
push too.
Two consequences keep the memo honest. A check that reads the bookkeeping
paths (a journal scanned for client names) is a process gate, not a test:
gates run on every push, a test behind the tree memo would not see a
journal that changed. And a certificate written under a bypass (`SKIP_*`,
`--no-verify`) certifies nothing: no later push may read it as a hit.

**Test lanes are a shared resource — queue, do not thrash.** Several
agents in several worktrees on one host each running "their" scoped suite
at the same time do not finish faster; they crawl together (observed: load
6 on four agents), and a crawling gate is the one that gets bypassed. Two
answers, neither a bypass: the certificate transfer above — a tree the
boundary run already certified needs no scoped run at push — and a
**test lane** — two per host (`lane.py`): `full` for the long runs (the
boundary suite, coverage; run them under `nice`), `scoped` for the short ones
(a push's selected tests, `--certify`). A scoped run never queues behind a
full run; runs within one lane wait their turn. The sum of work is the same;
every single run is fast, and nobody reaches for `--no-verify`.
**A push never waits for tests inside an agent's tool call** (downstream: a
tool call died at 40 minutes with the tests at 96 %, five times in a row): the
lane wait is bounded (the lane's `wait`), and past it the push stops with exit
75 naming the holder. The way out is `test_select.py run --certify` started in
the background; the push then reads its certificate. Never retry the push in a
loop.
A merge commit of already-verified branches is not exempt by itself — the
combination is new — but it is exactly what the boundary run certifies
once, for every later gate to read.

**One test path — shipped, not rewritten per project.** The ladder above is
code. A project supplies data; the template owns the sequence:

- **`docs/process/testing.local.json`** — per stack: the `paths` it owns, a
  `runner` argv with `{paths}`, its `full` command, the test globs (`tests`),
  a `map` (`backend/src/app/{pkg}/{sub}/**` → `backend/tests/{pkg}/{sub}`,
  `backend/tests/{pkg}`: the first target that exists wins, and the run
  names the fallback), `pins` (subject → tests; a deleted subject fires
  too), `unmapped` (`full` by default; `skip` only where every merge runs
  a full suite), an optional local `select` command for what a map cannot
  express (NUL-separated paths on stdin, targets on stdout), a `timeout`.
  Beside the stacks: `merge_suite` (the train's default `--suite`),
  `merge_scope` (an argv whose stdout names the stages `merge_suite` will
  run, for a suite that selects its stages — "Stages" below),
  `preflight` (an argv checking the environment — interpreter, venv, disk,
  logins — once before any test of a push, a `--certify` or the train;
  `preflight_timeout`, default 600 s, for the train's too; on a push the
  process gates run first, so a host that breaks a gate is refused as that
  gate; `preflight_timeout` holds for every preflight, a stack's too — in
  the train for all of them together, chained into one check), `preboard`
  (an argv the train runs per candidate before the combined build, seconds
  long; `preboard_timeout`, default 120 s — `train.md`), `red_ids` ("Red
  tests" below), `timeout_signatures` (literal texts — never regexes — the
  train also reads as a timeout in a red run's failures, e.g.
  `"Unable to find an element by"`; at most 20, each ≤ 200 characters;
  train.md, "Load"), `lanes`, `lane_dir`,
  `certificate_env`, `areas` (what a change contains — "Areas" below), and
  `ui_fixture` — the stress data of UI screenshots (DoD D8): `{"generator":
  [argv], "min_longest": <int>, "min_entries": 20, "timeout": 300}`, or
  `"none — <reason>"` for a UI with no names or lists. The **generator
  contract**: it seeds the project's screenshot environment with
  **synthetic** data only and never reads production or customer data; its
  longest list holds at least `min_entries` entries and its longest name at
  least `min_longest` characters (the longest realistic name in the
  project's own domain); it can seed the empty state; it prints one JSON
  object, `{"synthetic": true, "entries": <int>, "longest": <int>,
  "empty": <bool>}`. The screenshot harness runs `uv run
  scripts/process/ui_evidence.py fixture --dir .process-work/reviews/<story>/`
  before it captures (it validates the output and writes `ui-fixture.json`);
  the D8 gate checks that manifest, never runs the generator. That the
  pictures were rendered from that data, and that it holds no customer data,
  is the reviewer's and the project's to check.
  `ui_live_acceptance` (optional JSON boolean) allows an owner's committed
  `LIVE-ACCEPT` to cover Tier 2+ usability when it is `true` at the work's
  fork point. A UI path or judged after image changed since acceptance
  requires fresh acceptance or the reviewer's judging block.
  An optional `frontend_lane` selects the fast frontend route, with
  `ui_live_acceptance: true` committed at the base. Set `paths` to frontend
  globs with literal first segments, `contract` to API-contract globs and
  `excluded` to all other out-of-bound inputs, including authentication,
  permissions, raw sinks, test and build inputs. Set optional `dependencies`
  for project-specific dependency inputs. The lists take relative globs.
  Use the exclusions for inputs under the reserved record homes as well.
  Set `suite` to the build, type-check and frontend-test shell command and
  `screens` to the unique IDs for the project harness's D8 before/after
  captures. The project keeps the harness and suite inputs outside the granted
  boundary. From an integration checkout, inspect the committed policy with
  `uv run --script scripts/process/frontend_lane.py config --base HEAD`.
  The [frontend train](train.md#frontend-lane) runs the suite fresh on the
  staged merge. With `--push`, the hook independently judges the exact
  advertised `old..new` for a single existing integration ref. On a green
  verdict, it runs the process gates with those pins and the frontend suite
  fresh, even for inert changes. The lane runs bypass reusable push and gate
  stamps and test certificates. The separate nightly full suite covers the
  wider tree.
  No file: the gates run, no tests.
  A malformed file refuses the push — a typo in a map must not skip tests.
- **`scripts/process/test_select.py plan|run|check`** — the one selection
  rule, for the hook and by hand. A changed test file selects itself; a
  deleted file counts like a changed one; a path in no stack counts only
  for pins. `check` names stale pins and map
  targets that match nothing.
- **`scripts/process/pre_push.py`** — the one sequence of every push: the
  merge guard; branch updates only (tags and deletions end there); the
  pushed commit is this checkout's HEAD; class `merge` when a branch update
  lands on an integration branch. A green frontend-lane push follows the
  fresh gate and suite route above. The ordinary route uses scope
  `process-only` when it changes
  nothing but bookkeeping and inert paths (`quiet.py`, "Inert changes"); the
  stamp; the process gates; the
  tests; a stamp. Every installed guard reaches it (`merge_route.py
  --stdin` hands the push over); a project with its own hook calls it
  with the Python that has PyYAML (`exec python3 scripts/process/pre_push.py
  "$@"`; on Windows `py -3`) — `uv run` may pick its own Python without
  PyYAML, and a host without the package index then starts no gate (#365);
  where that Python is missing, `uv run` remains the route. Exit 0 may push, 1
  refused, 2 cannot judge (a red preflight among them: the host's failure,
  no test ran, nothing stamped or certified), 75 a lane stayed busy (no
  test ran).
  The stamp (per worktree) is reused three ways: the same commit, class,
  scope and configuration passed before → nothing runs; the same evidence
  tree (HEAD's tree without `.process-work/`) → the gates only; and on a
  branch push, the newest ancestor (up to 200 back) whose `reach` line
  matches — the same configuration, lane and code paths since the fork,
  written only after that push's own green selection run, never on a tree,
  delta or certificate hit — when the change since it is bookkeeping and inert
  paths only (`quiet.py`; listed with submodules shown, a link or gitlink
  is never quiet) → the gates only (`<head> differs from <ancestor> only in
  bookkeeping and inert paths — passed before, no tests to run`). A merge
  push never uses that third route (#499). Notes — prose or media under
  `.process-work/` — left uncommitted, or committed during the run, do not
  cost the stamp; any other file, a script under `.process-work/` included,
  does. After notes were left aside or HEAD moved, the stamp has no
  same-commit line: the gates read the working tree, so only the routes
  that run them again reuse it. A project hook that runs its own selection
  gets no stamp; exec the frame to get the reuse.
- **`scripts/process/lane.py`** — lanes `scoped` and `full` per host
  (`flock`; without it, unqueued and said once). A push holds one lane once
  for all its stacks — released between stages, another push took the gap
  and the first paid its 30-minute run twice (downstream). A run that
  already holds the lane re-enters it. `finish --tests` holds `full` around
  its suite, and the train holds `full` from after the preboard to before
  its push (the push's own pre-push takes the lane then); with the template's
  `lane.py` only, never over a lane script of the project's own. Whoever wants
  `full` during a train waits at most the lane's `wait` (3600 s by default)
  and then stops with 75, naming the train — a red round can run longer.
  A lane may declare `"slots": N` (or `"resources": [...]`) in
  `testing.local.json` to cap parallel holders at `N` and export
  `PROCESS_LANE_SLOT` / `PROCESS_LANE_RESOURCE` to the child.
- **Remote lanes** (`lane.py`, v2.117) — a lane with `host` and
  `remote_root` runs `lane.py run --lane <name> -- …` on that host over ssh
  (`PROCESS_LANE_SSH`, default `ssh -o BatchMode=yes …`): the exact HEAD
  goes to `<remote_root>/repo.git` (only the objects the host lacks) with
  your `origin/<default>`; a fresh run
  clone, the host's own lock (its queue), the host profile — the template's
  checks (git identity, a temp dir not in RAM), `require`, `match_local`
  (outputs equal to this gate host's, e.g. the Python build and the kernel),
  the project's preflights and `setup` — and the environment check (`make -n`,
  `certificate_env`) run there, before the command. Output streams back,
  the exit passes through, declared `artifacts` and `red_ids` reports come
  back (ignored, untracked paths only), the merge suite's stage records too.
  Only committed state travels (a dirty worktree is refused, and so is a
  `testing.local.json` that is not exactly HEAD's — untracked, excluded or
  skip-worktree: the host would test another policy), only the variables
  in `env` travel. Artifacts come back all or nothing, checked against the
  run's manifest; a transfer cut short is "lost at fetch" and the host keeps
  the run for a day. A heal re-run (`PROCESS_HEAL_*`, `PYTEST_PLUGINS`) goes
  to the same lane: its ids and sidecar folder map to the run clone's git
  dir, and the sidecars come home with the stage records. Anything that keeps a run from being a
  measurement — the host busy, unreachable, a dropped connection, a failed
  check, a checkout moved or dirty after the run, tools changed during it —
  is exit 75 with a `lane-busy … remote <host> <reason>` abort line: never
  green, never red. Each run prints `lane: remote <host> lane=<name>
  fp=<fingerprint> id=<id> busy_window=0|1`. `busy_window` (the host's
  clock) warns by default, `policy: defer` gives up. Only `lane.py run`
  goes remote — a suite whose heavy commands do not run through it stays
  here. `lane.py doctor --lane <name>` checks the host read-only and caches
  its fingerprint: **run it after every (re-)provisioning** — that is what
  retires certificates of the old tools. Set `PROCESS_LANE_HERE` to `1`,
  `true`, or `yes` to run a remote lane here (keyed as local). Other
  non-empty values, including `0`, make `lane.py run` exit 2. Unset the
  variable to use the configured routing.

  **Scoped branch pushes on remote `full`.** Set `"scoped_lane": "full"`
  in `testing.local.json` for one static stack at the repository root.
  Leave `select` and `test_workers` unset. Use direct test commands for
  the runner and full fallback, without an inner lane or evidence wrapper.
  The pushed tree must be free of gitlinks. Use an absolute `lane_dir`, a
  local `scoped` lane with the push's `wait`, and a remote `full` with
  `run_timeout`, one slot, no resources, and empty `env` and `host_env`.
  The train and push must use the same local `lane_dir` and remote host and
  root. The push spends its `scoped.wait` across the local and host `full`
  queues. Zero tries each lock once.

  The push must fork from the fetched `origin/main` tip and carry the
  same test configuration. The hook selects one command from the pushed
  tree and the remote wrapper runs it from that checkout. Empty,
  bookkeeping-only and empty-selection ranges stop after the gates.
  Routed pushes bypass push stamps and certificates. They verify the
  remote report without installing artifacts, test records or a
  fingerprint cache.

  The run cutoff is the earliest of the stack timeout, the lane's own
  run timeout, and the inherited suite deadline minus the 120-second run
  reserve. Report fetch and cleanup have their own limits, capped at the
  effective suite deadline minus 15 seconds. Guards, startup and
  teardown also take time. Exit 75 means the remote run did not deliver an
  acceptable result. Check `lane.py status` and `lane.py doctor --lane full`,
  then retry or explicitly use `PROCESS_LANE_HERE=1` for ordinary local
  scoped checks.

  Provision the shared queue, check it with `lane.py doctor --lane full`,
  and run a representative planned test command there from a clean clone.
  Push the opt-in or any policy change with `PROCESS_LANE_HERE=1` and
  integrate it first. For a queue change, suspend routed pushes, drain
  the old queue and settle its cleanup debt. Refresh the train and push
  checkouts before resuming on the new queue. Remove the opt-in before
  switching to an unsupported profile.
- **Every test run on a remote lane.** In project recipes for full targets,
  E2E targets or single tests, use
  `lane.py run --lane <remote> [--out out/<x>] [--timeout S] -- <cmd>`.
  Commit what the host should test and provision services on the host.
  Every configured stack preflight must pass on the remote host. Setup,
  preflights and the command receive the host's `PROCESS_LANE_HELD` mark.
  When the lane uses multiple slots or names resources, they also receive
  `PROCESS_LANE_SLOT` and, when configured, `PROCESS_LANE_RESOURCE`.
  Drain callers and the host, commit the new `slots` or `resources`, and
  update every checkout before resuming after a capacity change. Doctor
  reports the number of holders and checks whether it can cache the host's
  fingerprint. A run whose fingerprint cannot be recorded returns 75
  before publishing artifacts. Nested calls to the same lane reuse its
  hold. A nested call to another remote lane exits 2. A held remote lane
  allows session starts, and an explicit
  `PROCESS_LANE_HERE=1` prints a notice that the run uses the caller's CPU
  and local evidence. A custom remote lane running here can block
  session starts like other custom local lanes.

- **Lanes inside gates.** The gate runner creates a fresh `PROCESS_SUITE_ABORT` marker for every
  gate. Wrappers such as `make` must pass the variable through to
  `lane.py`. A `lane-busy` line marks the gate aborted if it names the
  project's lane directory or omits `dir=`. This applies even if a wrapper
  maps the lane's exit 75 to 2 or the runner kills the gate after the line
  was written. The runner exits 75 when an abort is the only blocking
  result. A failed blocking gate still takes precedence.
  The runner exports `PROCESS_SUITE_DEADLINE` five seconds before its
  600-second kill time, preserving any earlier inherited deadline.
  Local and remote lane waits use that deadline to give up in time to
  write the marker. Remote runs also use it to cap execution time.
  A nested run (`test_select.py run`, the flake runner) passes the
  counted `lane-busy` lines of its own marker on to the gate's marker.
  Known limit: a local lane obtained just before the deadline is not
  capped while its command runs; when the runner kills that gate, no
  marker line exists and the gate counts as failed.

- **Remote lanes after v2.118** (#497) — what a routed suite can rely on:
  - **Route stages, not the suite.** Put `lane.py run --lane <remote>` into
    each heavy stage's recipe; the suite itself (markers, retry, stores under
    `$HOME`) runs here. A `merge_suite` that wraps `lane.py run` itself loses
    every state it writes outside the clone — doctor warns about it.
  - **Exit codes.** The command's exit when measured (report and every
    artifact back, tree exact before and after) — also when the host's
    clean-up failed (`⚠ … clean-up owed for <id>`), a process survived the
    kill (`⚠ … leftover process(es)`) or the command left ignored files
    outside `artifacts`/`--out` (`⚠ … stay on the host`). 2 for a project
    error before anything is pushed (a foreign path, a bad `--out`, a
    malformed `PROCESS_SUITE_DEADLINE`). 75 for everything that is no
    measurement, `deadline: <phase>` among them.
  - **Deadline.** Pass `--timeout SECONDS` for a per-run budget that
    starts at the first line of the remote SSH script. Local runs and caller
    runs using HERE print a notice when they ignore `--timeout`. Nested runs
    on the remote host report that the outer run controls the deadline.
    The lane's `run_timeout` applies from before the caller queues when the
    option is omitted. With either budget, the caller's absolute
    `PROCESS_SUITE_DEADLINE` minus 120 s can end the run sooner. With
    `--timeout`, the local queue and push spend only the suite deadline and
    their usual wait/transport budgets. When the run deadline expires the
    host kills the tree and reports `deadline`. The caller cuts off an
    unresponsive host after a 45 s grace and returns 75. Without a timeout
    or suite deadline, a manual run has no run deadline. Doctor flags
    `run_timeout` values at or above `merge_suite_timeout` (default 3600 s)
    minus 120 s.
  - **Kill path.** The host's wrapper is a subreaper: after the command it
    kills every descendant (TERM, 5 s, KILL), `setsid`/double-forked ones
    too; a survivor is recorded and killed by the next run. `setup` and the
    checks run under the same walk: a daemon that `setup` starts dies before
    the command — provision services on the host, not in `setup`. Not
    reached: a process handed to a service manager outside the tree
    (`systemd-run`, a container daemon). `runner` (lane
    key, an argv such as a pid-namespace wrapper) wraps only the command and
    must keep the wrapper's uid (checked in the fingerprint; another uid is
    `env`, 75: tests that skip as root would pass unseen).
  - **Environment.** The allowlisted environment starts with
    `HOME USER LOGNAME SHELL TMPDIR`, `PATH=/usr/local/bin:/usr/bin:/bin`
    and the lane's `host_env` (`~/` expanded on the host). The run also
    receives the caller's `env` names and the host's lane variables.
    Fingerprint probes use the host profile. Put what the host needs
    (a toolchain `PATH`, a cache dir) into `host_env`. Re-run doctor after the
    update: the fingerprint is probed under this environment now.
  - **Foreign paths.** Every path token in the command — inside a word too
    (`json:/x`, `${A:-/x}`, `-I/x`, a quoted `"/x"` in `sh -c`) — and in the
    `env` values is checked: inside this checkout is refused (the host has
    another one), outside it only what lies under
    `/usr /bin /sbin /lib /lib32 /lib64 /etc /proc /sys` (whole path
    components: `/libexec` is not under `/lib`), `/` itself, `/dev/null`,
    `/dev/stdin`, `/dev/stdout`, `/dev/stderr`, `/dev/fd/*` and the lane's
    `host_paths` prefixes pass; a relative `../` that leaves the checkout is refused. The
    price: a path-shaped literal in inline code (`'/runs/'` in a
    `python -c`) is refused too — list a `host_paths` prefix or move the code
    into a script file. A path the host's shell assembles (`$HOME/x`,
    `${PROCESS_LANE_OUT}/x`, `"$A$B"`) is not seen.
  - **`--out REL`.** `lane.py run --out out/<stage>` clears that directory
    first and gives the command `PROCESS_LANE_OUT` (its absolute path where
    the command runs) and `PROCESS_LANE_ROOT` (that checkout's root). REL
    must be git-ignored, hold no tracked file, and on a remote lane lie
    strictly inside an `artifacts` path. After a measured run REL holds the
    run's files and a `.lane.json` (`root`, `lane`, `host`, `id`, `fp`,
    `exit`; remote: `timing`) — relativize host paths against its `root`; after 75 it is
    empty. A local lane keeps the same contract (`host`/`id`/`fp` null).
    A narrowed pytest stage may pass `--cov-report=json:` followed by a path
    under `$PROCESS_LANE_OUT`: the heal key maps the run's clone either way.
  - **Verdict channel.** Only the wrapper's report decides, and only with the
    run's nonce (sent on the ssh stdin, never seen by the command) and an
    ssh exit that matches it; the wrapper empties its output area before it
    collects. Any unexpected error after the push is 75 with an abort line.
    A measured run prints `lane: timing …` (seconds per phase) on its own
    line; the `lane: remote …` line stays as the heal binding reads it.
  - **Clean-up is never the verdict.** A cancelled run is owed as well. An
    owed clean-up or a leftover goes into
    `<git common dir>/process-lanes/remote/<lane>.cleanup.json`; the next run
    retries 20 owed runs at a time, the tower shows `lane-cleanup`, doctor
    lists live leftovers (✗), owed runs and day-old run folders (·).
    Ignored files the command writes outside `artifacts`/`--out` stay on the
    host and are named once per run — declare them, or list a cache in the
    lane's `scratch` (`fnmatch` names, `.coverage*`).
  - **Delta push (v2.120).** The host keeps `refs/lane-keep/<clone>/<lane>/`
    `{head,base}` (32 pairs, by last use), so a push sends only what is new.
    Each run rolls small packs with git's geometric repack (`maintain` in
    `lane: timing`) and never prunes; a damaged host repo drops the kept
    refs, so the next push is full. Doctor shows free space on the filesystem
    holding `objects/pack`. It warns when there are more than 16 packs eligible
    for a geometric roll or the roll would exceed 128 MiB. Run the printed
    `flock … git -C … repack -a -d --keep-unreachable --write-bitmap-index`
    command on the host as the lane user who owns the remote root, in a
    quiet window without lane runs or pushes. On Git older than 2.20, doctor
    reports the minimum version instead. Doctor reports unpaired files and
    leftover temporary files. Keep any unpaired file and inspect it in a quiet
    window with `git index-pack` or `git fsck`. Ask before any removal.
    Never run `git gc --prune=now` or `git prune` on a host repo while runs may
    be live.
- **`sim_pool.py`** (macOS, optional `modules.sim_pool: true`) — reuses a bounded pool of
  named `dp-pool-*` iOS simulators (default 3 slots on lane `ios-sim`)
  instead of running `xcrun simctl create` per issue or worktree. Agents
  must never create one-off simulators per issue; run simulator tests via
  `sim_pool.py run -- <cmd>` (exports `PROCESS_SIM_UDID` / `SIMULATOR_UDID`)
  and prune unavailable or excess pool simulators with `sim_pool.py prune --apply`
  (or `tidy.py --apply` for unavailable devices).
- **`scripts/process/certificate.py`** — `push` and `merge` certificates,
  keyed by the evidence tree (without `.process-work/`) and what ran.
  Written only on a clean tree that the run left unchanged, with no
  `MAKEFLAGS` assignment or flag that changes what runs (`-i`, `-n`, `-t`,
  `--eval`, …; `-k` and `-s` pass, they hide nothing) and no
  `certificate_env` variable set.
  `test_select.py run --certify` writes `push`; the train and `finish.py
  --tests` (its `merge_suite`) write `merge`; `finish --tests-passed` is a
  claim, writes nothing and is refused while `merge_suite` is set. A branch push accepts either; a merge push only
  `merge` — without one it runs `merge_suite`, else every stack's `full`,
  else it is refused.
- **A host that cannot run a stack.** A stack may set `preflight` (an argv
  naming a repo file identical to the integration branch — not `-m` or
  `sh -c`, no symlink). Exit `3` means "this host cannot run this stack" (any
  other non-zero means broken host): on a branch push the stack is left owed on
  the gate host (no push certificate/stamp); on a merge push, train, or
  `finish --tests`, any non-zero exit stops as `environment` (a host that
  cannot run a stack cannot merge).
- **Skipping** is the owner's: `PROCESS_SKIP=gates` / `PROCESS_SKIP=tests` (and
  `SKIP=process-gates` / `--bypass NAME`) are refused from dispatched sessions,
  require `PROCESS_SKIP_REASON="<why>"`, write no stamp/certificate, and append
  to the override ledger.

Keep stack maps pointing to the closest test package, run parallel tests with
bounded workers in the stack's `runner` argv (never in shared `addopts`, using
`PYTEST_XDIST_WORKER` for isolated ports/temp dirs), and measure lane hold time
and `process_kpis.py train-phases` when tuning.

**Stages & `red_ids`.** A staged `merge_suite` writes chosen stage names to
`<git-dir>/merge-suite/stages` (worktree git dir, cleaned before selection) and
per-stage `<start> <end> <exit>` timings to `<stage>.time`. With `merge_scope`
configured, the merge certificate records `scope=<stages>` from that run (and
any project skipping stages via `merge_scope` must also run an unattended
daily full suite across all stacks on the integration branch). Optional
`"red_ids": [{"stage": "…", "rootdir": "…", "lastfailed": "…"}]` lets
`train-phases` classify red rounds from pytest's `lastfailed` cache without
changing what runs. An entry with `"narrow": true` opts its unit into the
narrowed re-run (below).

### Healing a red run

One retry rule for every run that certifies (`scripts/process/flakes.py`,
#490): the train's `merge_suite`, `finish --tests` with exactly that command,
and `test_select` steps. A green re-run of what failed, on the same tree,
certifies that tree — also for the merge.

- **Opt in per unit.** `{"stage": "test-boundary", "narrow": true}` in
  `red_ids` (a merge-suite stage), or `{"stack": "backend", "narrow": true}`
  (a `test_select` step); optional `"lane"`, the lane the unit runs on. With
  the entry the project states: **this stage's post-steps do not read what its
  tests produced** (goldens, `git diff --exit-code`, leak, duration or warning
  checks).
- **What `PROCESS_HEAL_NARROW` may skip: only steps that cannot fail the
  stage.** A trend line, a report, the *write* of a memo or certificate that
  nothing checks on this run. Never a step that can make the stage red — a
  coverage threshold (`--cov-fail-under`), a gate that checks a certificate, a
  diff or leak check: skipped, it ran zero times (the first run's red stopped
  the recipe before it), and the narrowed run certifies the tree without it.
  A stage with such a step sets no `narrow`, unless that step still runs on
  the narrowed run and can fail there. A write that would record the narrowed
  run as complete (a coverage memo of the tree) must be skipped: the narrowed
  run measured a few tests, not the tree.
- **The whole command runs once more, pytest narrowed.** Every certifying
  run loads the `pytest_heal` plugin (`scripts/process/heal_plugin/`: appended
  to `PYTEST_PLUGINS`, its folder first on `PYTHONPATH`). Each top-level pytest
  session writes a sidecar to `<git-dir>/merge-suite/heal-<attempt>/first/`.
  On a red run the same command runs again with `PROCESS_HEAL_NARROW=1`: each
  pytest session that may narrow keeps only its failed tests (a green one keeps
  none and exits 0); everything else — other sessions, non-pytest steps, the
  recipe's own checks, stages the first run never reached — runs whole.
- **When a session may narrow** (the tool's proof, no project assertion): it
  belongs to an opted-in stage (`PROCESS_HEAL_STAGE=<stage>` in the stage's
  recipe, or else one stage window that overlaps no other), its command is
  unique in the run, every item reported, nothing stopped early (`-x`,
  `pytest.exit`, a crashed worker, a collection error), only test calls failed
  (no setup or teardown error), no plugin outside pytest, xdist and pytest-cov
  has a `sessionfinish`/`terminal_summary` hook, the failure count is its failed
  tests (a coverage threshold is not), the parameters print stably, and no
  failed test was healed in the last 14 days. The failed tests over the run are
  at most `RETRY_MAX_IDS` (5); the tree, the lane host and `make -n` unchanged.
  Otherwise the run stays red as before (the train keeps `--retry` or a full
  rebuild).
- **When the re-run counts as green.** Exit 0; every session reappears with
  the same command and ran exactly what it was asked; each retried test passed
  setup, call and teardown with the same parameters; every stage has a fresh
  green marker; the tree is unchanged; a remote unit shows the same lane, host
  and fingerprint in `lane.py`'s summary line in both runs. A retried test that
  fails again is a deterministic red (the train blames without `--retry`; a
  failing test that only one passenger adds drops that passenger at once,
  `train.md`, "Rule 1"); any other rejection puts the first run's markers back
  and falls back as before.
- **A recipe that hides the plugin** (its own `PYTHONPATH`): pytest stops with
  `Error importing plugin "pytest_heal"`; the run repeats once without the
  plugin, and for 30 days the plugin is not loaded in this repository
  (`<git-common-dir>/process-heal-unloadable`) — it never narrows, and is never
  red because of the plugin.
- **What it leaves.** The certificate carries `retried` (the ids) and
  `first_log` (the first run's tail); each id lands in
  `<git-common-dir>/process-flakes.jsonl` (`"narrowed": true`) and is printed
  with "flaky — a defect". Three heals of one test in 14 days are a `flaky`
  finding on the tower. Healing does not make a flaky test acceptable (Suite
  discipline).
- **The environment first.** A run killed for memory (exit 137, `Killed`, a
  rise of the host's `oom_kill`), refused by its lane (75) or marked aborted
  (`PROCESS_SUITE_ABORT`) measured nothing: no test is blamed. `finish` and
  `test_select` repeat once after a memory kill and exit 75 after a second.
  `"test_workers": <n>` in `testing.local.json` exports
  `PROCESS_TEST_WORKERS=<n>` to every certifying run and half of it to the
  repeat after a memory kill — read it in your runner (`pytest -n
  "${PROCESS_TEST_WORKERS:-4}"`).
- **Timeouts under host load** (train only, v2.119): a red run whose failures
  are timeouts on a loaded host waits and re-runs once, quietly; a narrowed
  re-run after that wait is recorded with `"load": true` and never counts
  towards `flaky` (train.md, "Load").
- **Receipt binding and touched tests (opt-in).** With
  `"checks": {"receipt_binding": true}` in `testing.local.json`, every
  reusable green (certificate, train memo, push stamp) carries its
  attribution in the same write: the binding version, the touched files of
  its comparison range and the healed ids. A healed receipt is reused only
  by a reader with the same range. A tree that went red keeps a receipt only
  through the narrowed heal of named tests the change does not touch; a
  `--retry`, whole or load re-run may still merge, but writes no memo or
  certificate. A push green only through a heal writes no stamp, and a gate
  run that went red then green in one train writes no gate stamp — nor
  does the push hook when `train --push` publishes that head. A commit
  that went red once in a train (a dirty start included) keeps no reusable
  green of that train, in memory or on disk. Every
  bound receipt also names its test environment (`env`: the interpreter
  and pytest version each configured test command runs, tracked lockfiles,
  remote lane identity), sampled before and after the run; another, a
  changed or an unknown environment is a miss. Each command that may run
  (the suite, each stack's `runner` and `full`) is probed itself; one
  wrapped in `make`, npm or a shell line, with an inline assignment
  (`VAR=… cmd`) or a `uv run` option that picks the interpreter has an
  unknown environment, so it keeps no reusable receipt. The nightly full-run record carries its certificate's
  attribution and is read the same way; a miss runs the full suite again.
  Binding alone governs the gate runner's stamps (older stamps are neither
  read nor written). Arming it changes the stamp key, so older stamps
  miss once. With
  `"train": {"touched_never_heal": true}`, a failed test whose file the
  change touches stays red on the train, in `finish` and in `test_select`,
  before any retry or load wait — named by the narrowing sidecars or by a
  `red_ids` `lastfailed` report; a test that cannot be named follows the
  old decision.
  With `"checks": {"reuse_gates": true}`, the gate runner writes an
  affirmative gate receipt (versioned, `result: green`, its route, with
  binding armed its environment; the calling station only as provenance),
  and a branch push,
  the review-bundle preflight and `finish` on the same clean head read it
  instead of running the gates again. A red, malformed or older receipt, a
  moved comparison base, another route or an edited local gate script runs
  them. A push whose exact commit passed before still reuses its tests, but
  asks the gate runner instead of stopping early. Two overlapping callers
  may both run the gates.

**Trial test selection.** With `select_shadow` in
`docs/process/testing.local.json`, the train runs its full suite and the
selection decides nothing. Set `select_stacks` to the stacks to observe and
`full_paths` to the paths or globs that require a full run (`[]` is allowed).
Optional `config_files` maps stack names to literal runner configuration
basenames. A stack with its own `select` runs full in the observation.
Configure `red_ids` to compare observed red tests with the predicted targets.
After a departure, round jobs and the result store live under
`<git-common-dir>/process-train/` in `shadow-jobs/` and
`select-shadow.jsonl`. Run `python3 scripts/process/test_select.py shadow-report`
in the checkout the train runs from. Pending, unfinished and unrecorded rounds
show gaps in the evidence. The worker shares the train's disk. When load or
free space prevents work, a later departure can try the pending jobs. The worker reads the launch commit with `git archive`. An `export-ignore` rule on the
scripts folder prevents that worker from starting. Opt in with its own commit
after the template update reaches the integration branch and every train and
gate checkout. Arming requires owner approval.

### Armed test selection

An opted-in project can run selected tests in the existing manual train with
`train.py run --push`. Use the standalone stdin guard installed by
`python3 scripts/process/install_hooks.py` from the optional git-hooks module.
When that guard is unavailable, the train uses its ordinary full test path.
A certificate labelled **selected tests only** applies to that selection.
Only a full suite can supply a full certificate.

1. Configure the existing all-stage command as `merge_suite` and set
   `merge_scope` to report the stages for ordinary certificate reuse. Give the
   scope script its own argument so changes to that file force a full run. The
   suite must write its actual stage list to `merge-suite/stages` and fresh
   `<stage>.time` markers in the Git directory for every declared stage.
   Each stage that can narrow uses a recipe of this form.
   ```sh
   python3 scripts/process/test_select.py exec --stack app --all tests/app -- pytest -q {paths}
   ```
   A recipe without `exec` runs in full and still carries the selected label
   on a selected departure. Stacks with their own `select` command run full.
2. Once every train and gate checkout has been updated, commit the opt-in on
   its own in `docs/process/testing.local.json`.
   ```json
   "train_select": {"select_stacks": ["app"], "full_paths": ["docs/**"], "full_stages": ["unit", "lint"]}
   ```
   List only stacks that may narrow and declare every stage in the full
   suite. Each `full_paths` glob needs a literal root outside bookkeeping.
   An empty list means no extra full-run paths. Optional `config_files`
   maps stack names to literal configuration basenames. Optional
   `max_age_hours` accepts 1–168 hours and defaults to 26.
3. Schedule the nightly in the existing train home. It takes the train lock
   before fetching and fast-forwarding to the origin integration tip. A
   busy lock exits 75. Without `merge_suite_timeout`, it uses the ordinary
   train timeout.
   ```cron
   30 2 * * * cd '<train home>' && python3 scripts/process/test_select.py nightly
   ```
   Run `python3 scripts/process/test_select.py nightly --status` to check the
   record. Status reads the locally tracked origin tip.
4. In the train home, record the owner's explicit consent with
   `python3 scripts/process/test_select.py arm --without-evidence --why "<reason>"`.
   Shadow observations can show historical misses. Arming requires
   explicit consent because a missed test may fail after the merge and all
   intervening integration commits can be suspect. Deploy only heads
   covered by a green full run. Check arming and health with
   `python3 scripts/process/test_select.py arm --status`.
5. Point the tower at the same home with
   `python3 scripts/process/tower.py --json --section findings '<train home>'`.
   A red nightly switches off narrowing and reports `selection-suspect`
   over the first-parent range since the last full green. An unhealthy net
   requires each non-quiet armed departure to prove the whole suite fresh.
   A fresh green nightly or a pushed train that proves every declared stage
   restores selection.
6. Disarm immediately with `python3 scripts/process/test_select.py disarm`.
   The committed opt-in can stay in place. Check for `armed: off` with
   `test_select.py arm --status`.

## Nightly coverage

With telemetry enabled, the built-in nightly records one observation per
invocation, including busy, refused and unjudged attempts. The optional
`nightly` schedule in [optimization.md](optimization.md#nightly-schedule)
lets the cockpit count completed scheduled dates in the runner's local
calendar. Use `process_kpis.py train-phases --nights 14` or
`process_kpis.py waste --json` to see judged and missed dates. Status checks
only read the full-suite record.

A project job works in a clone without a train. Run the command from the
project root through the observer, with its arguments after `--`.

```sh
python3 scripts/process/test_select.py nightly --job integration -- make test-integration
```

The runner passes argv directly and uses `merge_suite_timeout` from
`docs/process/testing.local.json`. The built-in nightly default of one hour
applies when no timeout is configured. Exit 0 counts as green. Exit 75, a
timeout or a signal counts as aborted. A launch failure exits 127, and
other exits count as red. The job name `full` is reserved for the built-in
suite that supplies selection evidence.

A possible selection miss means a selected landing appears in the
first-parent history between the latest earlier green full attempt in the
window and a red full attempt. The report cannot tell whether the failing
test was selected. Each red attempt contributes, including a red followed by
a green on the same date.

In train attempt counts, `no-summary` means the output provides no remote
lane summary. Local runs, early aborts and attempts without captured output
can all produce this count.

## Areas — gates by what a change contains

A project's own gates apply to what a change contains: a UI lint has nothing to
say to a backend-only push. `testing.local.json` names the project's **areas**
once, as globs (`process_git`'s glob, the same matcher as everywhere):

```json
"areas": {"ui": ["frontend/src/**"], "ios": ["ios/**"], "backend": []}
```

An empty list is a statement — "this repository has no such content" — not a
mistake. A local gate in `docs/process/gates.local.json` names the areas it is
for (`"areas": ["ui"]`), or raw `"paths"`, or both. It runs when a path in
flight matches, and is skipped otherwise, with its reason in the gate event
and a skipped count in the summary.

The skip only ever errs towards running. If git cannot name the paths in
flight, the gate runs. The areas count as the **union** of the integration
branch's file and this checkout's: a branch can widen an area but never narrow
it to skip its own gate. If this checkout's file cannot be read, a gate whose
areas are all on the integration branch runs; one whose area is there neither is
red with that cause.
Which areas a gate names is `gates.local.json`'s — gate configuration, guarded
like gate code, not by the areas. A branch may introduce an area and the gate that
names it together; until the area is on the integration branch, that gate runs
and a note says so. An area named nowhere is a broken list, not "nothing to
check". The summary line never calls a gate that was skipped, or failed in
shadow, "passed".

The template's own gates are process gates — plans, reviews, records, specs —
and run on every push; areas are for the project's checks of its product. One
area feeds template gates: `areas.ui`, beside the design-contract registries'
`paths`, is what counts as UI for both `ui-check` (`check_ui.py`, observing in
shadow mode until armed) and the D8 arm of `review` (`check_review.py` with
`ui_evidence.py`), which is hard on the merge push as soon as UI is declared —
a UI change without a fresh before/after pair or a `ui-check: n/a — <reason>`
line blocks the merge (DoD D8). Both read the working tree's
`testing.local.json` beside the committed one (D8: the base and tip trees),
so an uncommitted file arms them in the checkout that has it — and only there.
D8 and the merge train see only a committed config: a linked worktree (the
train's staging run, a worker's worktree) has no copy of an uncommitted file,
so D8 notes "not committed" where it sees one. Commit the file. The union only
arms more, a malformed file in any source is a finding, and a base whose file
cannot be read does not block the branch that repairs it when the tip's file
reads cleanly (a note says so).

### Component-based UI hygiene & blast radius (opt-in)

Component-based frontends (single-owner UI primitives and design tokens) can
opt into deterministic diff hygiene by adding `docs/process/ui-hygiene.local.json`
(gate configuration; zero output when absent). When configured, `check_ui.py`
also checks Tier 1 (`/quick`) branches — not only branches with a bound Tier 2+
plan — with the integration branch's copy as the non-weakening floor:

- **Token discipline (`check_color_literals: true`):** added raw hex/`rgb()`/`hsl()`
  literals outside `token_owners` and `token_allowlist` (allowing CSS variable
  calls like `rgb(var(--color-brand))`, comments, URL fragments, HTML entities,
  and tests/stories).
- **Raw HTML sinks (`check_raw_sinks: true`):** added `dangerouslySetInnerHTML`,
  `.innerHTML`, `.outerHTML`, `.insertAdjacentHTML(`, `v-html`, or `{@html` on a
  branch without a bound Tier 2+ plan (`risk-tiers.md`).
- **Single-owner component catalog (`component_dirs` + `component_catalog`):**
  every newly added (or moved-in) component implementation file under
  `component_dirs` must be referenced in `component_catalog` (note: barrel files
  like `<Component>/index.tsx` are skipped — name component files explicitly, e.g.
  `Dialog.tsx`).
- **Shared-primitive Tier 2 guard (`require_plan_for_shared: true`):** changes
  under `component_dirs` or `token_owners` require a bound Tier 2+ plan.
- **Consumer blast radius in review bundles:** `make_review_bundle.py` surfaces
  newly added shared components, static consumer import counts for modified
  primitives/tokens, and hygiene findings directly in the UI evidence section.

Because `ui-check` starts in observing (`shadow`) mode, arm blocking enforcement
once your baseline is clean:
`uv run scripts/process/gate_modes.py restore ui-check --reason "ui hygiene baseline clean"`.

Compact **React + Playwright** starter configuration:

**`docs/process/testing.local.json`**

```json
{
  "areas": {"ui": ["src/components/**", "src/pages/**", "src/styles/**"]},
  "parcels": {
    "design-system": ["src/components/ui/**", "src/styles/tokens.css"],
    "checkout": ["src/pages/checkout/**", "e2e/checkout.spec.ts"]
  }
}
```

**`docs/process/ui-hygiene.local.json`**

```json
{
  "token_owners": ["src/styles/tokens.css", "src/theme/**"],
  "component_dirs": ["src/components/ui/**"],
  "component_catalog": "docs/design/components.md",
  "require_plan_for_shared": true,
  "check_color_literals": true,
  "check_raw_sinks": true
}
```

**`docs/process/model-policy.local.json`** (excerpt)

```json
{
  "track_refs": {
    "ui": ["docs/design/components.md", "docs/design/tokens.md"]
  }
}
```

## Inert changes — images and notes without the software chain

An image, a recording, a PDF or a note changes no tested code. The area
`inert` names where such files live:

```json
"areas": {"inert": ["assets/**", "notes/**", "**/*.png"]}
```

A range whose every path is bookkeeping (`.process-work/`) or inert is
**quiet**: pushes run gates without suites and `finish.py --apply` merges
without `--tests` (writing no merge certificate). `scripts/process/quiet.py`
is the single owner (`quiet.py [BASE..HEAD]`, exits 0 only on quiet ranges).
A path counts as inert only when all hold (every doubt is code): media/prose
extension only (images, audio/video, `pdf`, `md`/`rst`/`adoc` — never `txt`,
config, scripts, or code), listed in the integration branch's `inert` area
(branches cannot declare themselves inert), not a protected process path
(`scripts/process/`, `docs/process/`, `.claude/`, `.github/`, `.specify/`,
`.copier-answers.yml`), and not matched by any stack's `paths`/`tests`/pin
target (renames check both sides).

**A conflict resolved in prose keeps the code review.** A merge of main or a
rebase that needs a conflict resolution normally makes the review stale: the
resolution is content nobody reviewed. One kind is exempt by default. Prose
and media under `docs/` (the inert file types above) count as non-code for
this check, without an `inert` declaration. The review gate, finish and train
boarding then keep the review across the resolution. The review gate says so
in one note on the push, and the gates still run on it. The exemption needs all of
these:

- git reported a conflict on the path when it merged the reviewed head with
  main;
- it is an in-place content conflict: a regular file on every side and at
  the merge base, no rename or copy, no add/add or modify/delete, no
  conflict marker left (`<<<<<<<` or `>>>>>>>` at a line start);
- the path is no code for `quiet.py`, with `docs/**` added to `inert` on
  both sides. Paths outside `docs/` need `inert` as the integration branch
  declares it;
- the path is not under `docs/process/` (ADRs included), and is no record,
  Spec Kit plan or spec.

A project whose docs are built or tested sets `"docs_conflict_review": true`
in `testing.local.json`. Then every resolution under `docs/` needs a review
again, whatever `inert` names. Either side may set it: the integration
branch or the pushed tip. An unreadable configuration on either side also
means no exemption. Registry files under `docs/process/` stay code.

## Ratchets — a threshold that only ever tightens

For legacy debt you cannot gate from day one, pin existing findings by exact
identity in a tracked baseline file: fail on any **new** finding and on any
**stale** baseline entry that no longer occurs so the baseline only shrinks
(e.g., `scripts/process/check_baseline_duplicates.py --write-baseline` for
duplicate screenshots).

## Unmeasurable is not red

When a measurement gate's precondition fails (host load, busy lane, missing
service), exit with a temporary-failure code (`75` / `EX_TEMPFAIL`) rather
than failing as a code regression. Under the merge train (`train.md`, "Red,
undefined, aborted"), `lane.give_up` and tools stopping for environment
reasons append one line to `PROCESS_SUITE_ABORT`, and a disk below
`PROCESS_DISK_FLOOR_GB` halts cleanly as `disk-full` without blaming a
passenger. Project test harnesses must unset `PROCESS_SUITE_ABORT`,
`PROCESS_WORKER`, `PROCESS_TRACK`, and isolate `PROCESS_LANE_DIR` for child
tests so tests that provoke aborts never abort the outer train.

## Suite discipline

- A **flaky test is a defect**, not weather: fix it or quarantine it the same
  day with an issue (or an inbox entry, tracker-less) — a suite people retry is a suite people ignore.
  Where a project quarantines (the template ships none), the quarantine is
  data, not a skip marker: one entry per test with its issue
  and an expiry at most 14 days out. Only the branch-push runner honours it;
  the merge boundary always runs the test, and the switch that enables the
  quarantine must not be inheritable by the merge suite. An entry without
  issue or date, dated too far out, past its date, or whose issue is closed
  skips nothing and says why. The owner or the steward adds an entry, never
  the author of the branch it would unblock.
- A **viewport or device matrix multiplies the whole E2E run**: every extra
  width runs every spec again. Keep the per-push run on the widths the change
  needs (one desktop, one mobile) and run the full matrix nightly.
- **Stability proofs run scoped × N, full × 1.** Proving a fix is not flaky
  means repeating the *affected files* N times plus one full run — never N
  consecutive full runs; five full suites for one stability claim is the
  repetition cost the scoped set exists to carry.
- The **scoped set** must stay fast enough to run before every push,
  alongside the pre-push process gates (test economy, above); the full suite
  must stay fast enough to run at every merge boundary — split a slow tier
  behind an explicit marker rather than letting either run grow past
  patience.
- Test code is code: mandatory rule 9 (written to be read) applies — a test
  nobody understands proves nothing when it fails.

## Temp space

A tmpfs is RAM: `/dev/shm`, and `/tmp` on hosts that mount it so (Debian 13
does by default). Leftover checkouts there held 11 GB of RAM on one host and
got its suite OOM-killed (#493).

- Never put checkouts, worktrees, suite copies or build output on a tmpfs.
  Use your scratchpad or a disk `TMPDIR`.
- Make scratch folders with `mktemp -d` (mode `0700`: only you can reach it,
  which also lets the steward remove a leftover safely).
- Remove what a run creates (`trap 'rm -rf "$d"' EXIT`, `finally`).
- `scripts/process/tidy.py --tmp` lists your leftovers, RAM first, each with
  why it stays; `tidy.py --tmp --yes` removes those that are provably unused
  and hold nothing the project lacks (a registered worktree only through
  `dispatch.py`'s keep policy; a clone only when the project holds every
  commit, with no stash and no local change). The steward may run it without
  asking and reports what it removed. The tower shows `leftover-tmp` and
  `tmp-in-ram`.

## Test under the conditions the change creates

A test run in the author's shell tests the author's environment. A change
that sets an environment variable, starts a subprocess, writes where a
hook or the merge train later reads, or only runs on a push path is
proven only by one run under the conditions it creates itself: the
variables it sets present, the real entry point (the make target, the
hook, the push, the train's worktree), not a direct call of the function.
Downstream, a variable a gate set for its own run leaked into the test
suite it started, and every test that passed in the author's shell failed
under the hook.

For gate, train, finish and hook code this run is required before
`pushed` (`/execute`). The refuter attacks the same rule from the other
side — the *environment* class of the failure catalog
(`docs/process/failure-catalog.md`).

## Gates must survive a fresh checkout

A project-level gate is trustworthy only if a fresh checkout can bootstrap and
run it from tracked inputs. Local caches such as `.venv`, `node_modules`, build
outputs, or a previously prepared agent workspace are conveniences, not part
of the gate contract. The documented gate command must provide a
reproducible bootstrap from lockfiles or an equivalent pinned environment (for example
`uv run`, the project's package-manager install, or a versioned container).

Exercise that contract in CI or a disposable checkout. Report a missing cache
or bootstrap defect separately from a product failure: both block a trustworthy
gate, but they have different owners and fixes. A command that passes only in a
warm development tree is not a reproducible gate.

### Without the package index

A sandbox may reach GitHub but not PyPI. The process gates still run there:
a gate whose PEP-723 declaration the running Python provably carries
(Python >= 3.11, PyYAML 6, the module findable) starts with that Python;
only otherwise does it go through `uv run --script`, which needs the
package index or a warm uv cache (#365). So the route without the index is
a Python >= 3.11 with PyYAML 6 (a system package will do) and the hooks
from `python3 scripts/process/install_hooks.py` — `pre-commit` itself
comes from PyPI, and its entries start through `uv run`. A project's own
pre-push hook calls `python3 scripts/process/pre_push.py` (on Windows
`py -3`). When uv cannot provide a declaration, the gate stays red and its
section names a launch problem, not a gate finding.

Review binding: the review checklist's "Tests prove acceptance" section is
where this document is enforced — mapping per criterion, the effect evidence for changed critical contracts, and the
negative/edge/authorization/invalidation cases are review questions, not
suggestions.
