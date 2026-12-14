# Remote release, plan J (JSON reviews): every reviewer returns schema-checked JSON; dispatch writes and attests

tier: 3
issue: none (owner goal 2026-12-14)
risk: elevated. It moves the write of every review report and attestation into dispatch. A defect could attest a review that was not given, which is a false certificate.

Release: the remote release, after v2.132 and before v2.133 (umbrella v2.132, "Remote split off").
Route: plan review Sol, 2 rounds; Codex implements; code review per the Codex/Neon method.
Gate code: `_dispatch_codex.py`, `dispatch.py`, `form.py`, `attest.py`, `process_kpis.py`.

## Owner decisions

- DECISION 2026-12-14 owner: JSON reviews take the place of `form-strict` in the activation queue; `form-strict` stays in shadow.
- DECISION 2026-12-14 owner: a Claude reviewer has the same read-only rights as the other reviewers by default.
- DECISION 2026-12-14 owner: the old self-attesting path may be removed once the activation row holds, no earlier than v2.135.
- DECISION 2026-12-14 owner: this release also takes the upgrade comparison and the fix for #551 (roadmap deviation). The comparison evaluates the same active review journals with the old and new gates during the update and shows only changed decisions, newly blocked or newly released, with the reason. Unclear cases stay blocked. The #551 fix makes the pass after the owner's round-cap decision clear the blocks of the same round.

## 1. Goal and the brake it removes

**Owner goal (2026-12-14).** Every reviewer returns the same schema-checked JSON, Claude included.
- Dispatch validates it and writes the review report and the attestation from it.
- A reviewer never writes the report and never attests directly.

**Brake.** A Claude review fills `form.py report new`, `form.py evidence add` and `form.py report verdict` by hand, then runs `attest.py` itself (`dispatch.py:2234–2251`, `prompt_for` with `attests=True`). That brings two problems:
- Every form slip costs a refusal inside the review session. Those refusals are invisible: `form.py` CLI refusals write no observation, and `attest_table` counts only `attest` rows plus `form` rows with entry `bundle` or `push` (`process_kpis.py:5568–5571`).
- The model on a Claude REVIEW line is whatever the session passed as `--model`. It is declared, not measured, so independence is measured differently per harness.

Codex and agy already avoid both problems: schema JSON, `handoff`, and attest run by dispatch.

**Baseline.** Not measured per reviewer. Attest rows carry no reviewer (`attest.py:1336–1351`), and form CLI refusals carry no row. The first 14 days of shadow are the baseline (J5). The v2.131 chain metric (`process_kpis.py attest`, `rate` = mechanical refusals per `(work, head)` chain) is reused, not replaced.

**What it replaces.** It replaces the manual report-and-attest steps of every Claude review (review-checklist.md:78–90, the `form.py` trace). It catches one defect class: form errors and self-declared reviewer models on review records.

## 2. Reality check

| Exists | Where | Reuse |
|---|---|---|
| Schema (`verdict`, `findings`, `criteria`, `refute`; strict, everything required) | `_dispatch_codex.py:578–600` | extend it, version it |
| agy print-mode review: `-p … --output-format json --json-schema`, envelope `structured_output` | `agy_review_argv` `:140`, `structured_result` `:147` | same shape for claude |
| Read-only bubblewrap sandbox, scratch as `TMPDIR`, hidden sockets and environment | `sandboxed` `:101`, `_hidden` `:121` | unchanged |
| Supervisor: one retry on empty or off-schema output, receipts, `terminal.json` | `supervise` `:467–560` | add one retry reason (J2) |
| Shape validation with a hard-coded key set | `_validated` `:672–697` | key set from the stored schema's version |
| Report render (unmarked; AC lines from free-text `criteria`) | `_report_text` `:743–779` | replaced by the form writer (J3) |
| Verify, then `attest --dry-run`, `--commit` and push | `handoff` `:850–1003` | unchanged, harness-generic |
| Claude review prompt: fill the forms, run attest | `dispatch.py:2234–2251` | legacy path, kept |

Binary harness sites that would misname a Claude run. Each one would put a wrong reviewer on a REVIEW line, a false certificate:
- `reviewer_of` (`_dispatch_codex.py:782–787`) returns `codex` for anything that is not agy;
- `rec["harness"] = "codex" if codex else "antigravity"` (`dispatch.py:4284`);
- `SUPERVISED`, `SCHEMA_HARNESSES` and `supervised_run` (`:593–600`);
- the `mine` test (`:748`);
- `supervised = codex or agy_review` (`:4082`);
- the multi-plan refusal that names `--harness claude` as the way out (`:4023–4027`).

Measured on this host, read-only. Claude Code 2.1.345 `--help` lists:
- `-p`, `--output-format json`, `--json-schema <schema>` (inline JSON in the example);
- `--permission-prompts none`, `--allowedTools`, `--disallowedTools`;
- `--restricted`, `--no-session-persistence`, `--setting-sources`.

`bwrap` is present. Not verified, so task J-0 records it:
- the envelope key;
- whether `x-` schema keys are tolerated;
- the exit code when the schema fails;
- a path versus inline schema;
- whether the CLI starts with a read-only config directory.

How the form checks treat a report today:
- They apply only to a report carrying the `required` marker (`attest.py:606–616`). A dispatched Codex report is unmarked, so it skips them.
- Rendering the same unmarked text for Claude would hide the form class, not remove it.
- So J3 renders through `form.py`'s writer.

## 3. Design

**J1. One schema, version 2, for every harness.**
- All fields are required (Codex strict mode). An empty list means none.
- Kept as they are: `verdict` and `findings`, the finding fields unchanged.
- `acceptance`: `[{ac, proof: test|struck|unproven, test}]`, with `test` set to `-` unless `proof` is `test`. This is Claude's `## Acceptance` trace, now structured. Today it is free text in `criteria`.
- `ui`: the `UX`/`SCREEN`/`DELTA`/`Usability` lines, which leave `criteria`. Empty without a UI section.
- `refute`: unchanged, and required non-empty for gate code (`x-gate-code`).
- `notes`: one-line strings. They hold what Claude writes as prose today: what a light Tier 2 review covered, and the terminal-state rows `field → origin → state → proof`.
- `effects`: `[{n, repeat_of, property, effect}]`, the v2.131 B4 `## Finding effects`. It stays shadow-only, as in B4.
- Plan-review variant (`x-plan-review`): `acceptance`, `ui` and `refute` must be empty. `findings` and `notes` stay.
- Dispatch computes these and never asks for them: `bundle: sha256=…`, `round:`, `model:`, the artifact range, and the REFUTE prefix.
- `x-schema: 2` goes in the stored schema. `_validated` takes its key set from that version. A run started on version 1 hands off as today (the AC test below).
- A Tier 3 refuter (a separate run that writes a REFUTE line in the plan) is not a reviewer. It is out of scope and stays as today.

**J2. The Claude review is supervised, in print mode, sandboxed.** Option 1 of the brief.
- `claude_review_argv(argv, schema, prompt, scratch)`:
  - drops the trailing prompt (the claude command ends in `{prompt}`, unlike agy's `-p {prompt}` slicing);
  - drops `--permission-mode X` and `--dangerously-skip-permissions`;
  - appends `-p <prompt> --output-format json --json-schema <schema JSON> --permission-prompts none --no-session-persistence --setting-sources user --allowedTools "Read Grep Glob Bash" --disallowedTools "Edit Write NotebookEdit WebFetch WebSearch"`;
  - runs inside `sandboxed(...)`.
- Schema support is probed once per start from `--help` (`json-schema` present).
  - Without it, the flag is dropped, and `structured_result` falls back to parsing the envelope's `result` text as JSON.
  - Either way the supervisor validates, and one retry follows (same as Codex).
- `_result_ok` for a version-2 schema also checks each `acceptance.test` with form's `_checked_test` at the reviewed head. The supervisor runs outside the sandbox.
- A refused attempt 1 retries once with the refusal reason appended to the prompt. Today's retry is blind.
- `harness = "claude"` is set at every binary site listed in §2. `reviewer_of` maps harness to name with no default, and an unknown harness raises.
- **Boundary.** The OS layer (bwrap: host read-only, scratch the only writable folder) is the boundary. The CLI tool lists are a second layer only.
  - Without `bwrap` (a macOS host, for example), the JSON path runs with `--restricted`, which means no command tools. The record carries `sandbox: restricted`, and the report header says so.
  - Not a fallback to the self-attesting path: the reviewer still cannot attest, because the restricted CLI has no command tools to run `attest.py` with.
- **What the reviewer loses, and why that is acceptable.**
  - It keeps: reading the worktree, the bundle and the repository; `git log` and `git show`; running tests whose writes go to `TMPDIR` (`PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider` are set in the environment).
  - It loses: editing, committing, `attest.py`, `form.py` and `report.py`; and builds that write into the worktree (gradle, npm caches).
  - A criterion it cannot run becomes `unproven` with a `test-gap` finding. Test runs are the gates' and the train's evidence anyway, and the reviewer's job is judgment and checking that the named test can go red.
  - Network stays, as for agy (a residual already in tower.md).
- **Config directory.** Task J-0 decides between two ways, recorded in the fixture:
  - the CLI runs with `CLAUDE_CONFIG_DIR` on the read-only host plus `--no-session-persistence`;
  - or the config directory is a scratch copy holding settings only, with credentials read in place. A credential refresh then fails loudly, which is never a silent logout.
  - Never: a writable bind of the user's config directory. That would let a reviewer plant a hook that runs outside the sandbox later.

**J3. Dispatch writes the report through the form writer.**
- `review_report(rec, result)` builds the report through `form.py`'s own functions. It is called in-process, so the same validation runs:
  - `_new_report` with `--bundle`, which gives the marked `required` report and the `bundle:` hash;
  - one `_evidence_rows` row per `acceptance`, via `_checked_test`;
  - `_finding_effect` per `effects` entry, in shadow per B4;
  - the findings above `## Acceptance` in today's `FINDING` line format, with `by=<harness>`;
  - `notes` under `# Review`, `ui` lines after the AC rows, and REFUTE lines as today.
- Then `form_findings(rel, data)` runs on the result. Any finding is a dispatch defect: `ValueError("renderer: …")`, the worktree is restored, and nothing is attested. It never becomes a review round.
- `handoff` passes `--bundle <bundle>` to attest, so the form checks run on dispatched reports too.
- The handoff environment sets `PROCESS_ATTEST_VIA=handoff:<invocation>`.
- This renderer replaces `_report_text` for every harness when `review_json.mode` is `on`. That gives one report shape for Codex, agy and Claude.

**J4. Modes and the old path.** One project key: `review_json.mode` in `model-policy.local.json`, one of `legacy | shadow | on`. Absent means `shadow`.
- `legacy`: today, byte-identical.
- `shadow`: today's self-attesting Claude review, plus one prompt line asking it to also write its verdict as schema-2 JSON to `$PROCESS_REVIEW_JSON`, a file in the run's evidence folder.
  - When the record ends, `dispatch.py review-shadow <branch>` runs (from autopilot `chain`, once per record). It validates the file, renders the would-be report into the evidence folder (never committed), and compares it with the committed report:
    - verdict;
    - findings by `(sev, kind, at)`;
    - AC rows by `(ac, proof, test)`;
    - whether `form_findings` passes.
  - It writes one `review.json_shadow` observation through `observe_events.append`.
  - Shadow can never fail the old review: every error is caught and becomes `outcome: error`.
- `on`: a Claude review cell is supervised (J2) and attested by `handoff` (J3). A Codex or agy run uses the J3 renderer too. The self-attest prompt is no longer issued.
- Exceptions in `on` that take the legacy path, recorded as `legacy: <reason>` in the record:
  - a multi-plan Claude plan review. One schema verdict attests one plan (`:4023`). A per-plan loop is cut;
  - an interactive `/review` run by a person.
- Unavailability. A failed Claude JSON run records a row with `harness: claude` and prints the hint `dispatch.py start … --review-json legacy`. It never prints "codex unavailable".
- A failed fallback run (J7) never triggers another fallback.

**J5. Measurement in the existing stores.**
- `attest.py`'s observation row gains `reviewer` (`args.reviewer`) and `via: handoff|direct` (from `PROCESS_ATTEST_VIA`).
- `form.py main` writes a `form` row with `entry: cli` on a `Findings` refusal. It carries `work` and `head` from the report header when they can be read; otherwise the row is `unattributed`, as today.
- A supervised attempt refused by the schema or the AC check writes a `review.schema_refused` row (`attempt`, `work`, `head`, `harness`, `reason`).
- `process_kpis.py attest` counts `form/cli` and `review.schema_refused` as mechanical refusals of their chain. Without this, an off-schema result dropped before attest would earn false credit (the v2.131 forms trap, risk 8).
- It adds `by_reviewer: {<reviewer>/<via>: {chains, mech_refusals, rate}}`. `_attest_sample` stays the sample rule: 40 chains and 5 issues per side.
- `independence` (T) gains `reviewer_proof: envelope` when the claude or agy envelope's model usage contains the cell model. That is measurement only and refuses nothing.

## 4. Acceptance criteria (all red today unless marked)

- AC-1: The schema shall be one version-2 object for every harness, with every property required, and a plan variant with empty `acceptance`/`ui`/`refute`. `tests/test_dispatch_codex.py::test_j_schema_v2_one_for_all_harnesses`
- AC-2: When a run started on schema version 1 is handed off, it shall attest as today. `tests/test_dispatch_codex.py::test_j_schema_v1_run_still_hands_off`
- AC-3: When `review_json.mode` is `on`, a Claude review cell shall start under the supervisor with the J2 argv inside `sandboxed`, and its record shall carry `harness: claude`. `tests/test_dispatch_harness.py::test_j_claude_review_supervised_argv`
- AC-4: The REVIEW line and the report name shall carry `claude` for a Claude run, and an unknown harness shall raise. `tests/test_dispatch_codex.py::test_j_reviewer_of_has_no_default`
- AC-5: When the CLI lacks `--json-schema`, dispatch shall parse the envelope's `result` text, validate it and retry once. `tests/test_dispatch_codex.py::test_j_no_schema_flag_validates_after_the_fact`
- AC-6: When attempt 1 names a test that does not exist at the head, the supervisor shall retry with the reason, and a second refusal shall end `failed` with a `review.schema_refused` row. `tests/test_dispatch_codex.py::test_j_bad_ac_test_retries_then_fails`
- AC-7: The handoff report shall be a marked form report that passes `form_findings` and attest with `--bundle`. A renderer finding shall refuse with the worktree restored. `tests/test_dispatch_codex.py::test_j_report_rendered_through_form_writer`
- AC-8: The sandboxed reviewer shall not modify the worktree, run `attest.py` or reach the user's config directory for writing; a write attempt shall leave `dirty_at_exit` empty. `tests/test_dispatch_codex.py::test_j_claude_reviewer_cannot_write_or_attest` (needs `bwrap`; skipped and named where it is absent)
- AC-9: Without `bwrap`, dispatch shall run with `--restricted` and record `sandbox: restricted`. `tests/test_dispatch_harness.py::test_j_no_bwrap_runs_restricted`
- AC-10: When `review_json.mode` is `legacy`, start, prompt and handoff shall be byte-identical to main. `tests/test_dispatch_harness.py::test_j_legacy_mode_unchanged`
- AC-11: In `shadow`, the Claude review shall attest itself as today. `review-shadow` shall write one comparison row, and an invalid or missing JSON file shall give `outcome: error` without touching the review. `tests/test_dispatch.py::test_j_shadow_compares_and_never_fails`
- AC-12: A multi-plan Claude plan review in `on` shall take the legacy path with `legacy: multi-plan`. `tests/test_dispatch_harness.py::test_j_multi_plan_stays_legacy`
- AC-13: A failed Claude JSON run shall record a `harness: claude` row and never print "codex unavailable". `tests/test_dispatch_codex.py::test_j_claude_failure_is_not_codex_unavailable`
- AC-14: `process_kpis.py attest --json` shall count `form/cli` and `review.schema_refused` rows as chain refusals and report `by_reviewer` with `via`. `tests/test_telemetry.py::test_j_attest_counts_cli_and_schema_refusals_by_reviewer`
- AC-15: The attest observation shall carry `reviewer` and `via`, and `form.py` shall observe a CLI refusal. `tests/test_attest.py::test_j_attest_row_reviewer_via`, `tests/test_form.py::test_j_cli_refusal_observed`
- AC-16: Two shapes shall work. A library/CLI render (`claude` only, telemetry on) runs a Claude JSON code review to an attested pass. A data-pipeline render (`claude+antigravity`, telemetry off) runs an agy and a Claude review through the same renderer. Neither has UI, device or train. `tests/test_dispatch_harness.py::test_j_two_shapes`
- AC-17 (green, must stay): today's Codex and agy handoff tests and `tests/test_github_issues.py` schema pins.

## 5. Activation

| Change | Kind | Baseline | Denominator | Target | Command/field | Min. sample | Window | Rollback | Who acts |
|---|---|---|---|---|---|---|---|---|---|
| J5 rows | measurement | — | — | — | — | — | — | — | — |
| J4 `shadow` | measurement (a prompt line and a file, no decision) | — | — | — | `review.json_shadow` | — | with the update | `mode: legacy` | — |
| J4 `on` (Claude JSON path, one renderer) | decision-changing | `by_reviewer["claude/direct"].rate` over the 14 shadow days | review chains `(work, head)` with reviewer claude | **0** form-class refusals per chain on `claude/handoff`; shadow validity ≥ 95 % after retry; verdict agreement 100 % (any disagreement holds) | `process_kpis.py attest --json` `by_reviewer`; `review.json_shadow` | 40 chains, 5 issues per side (`_attest_sample`) | 14 days shadow + 14 days on | a disagreement or a refusal increase → `mode: legacy` | steward arms; owner weakens |

- The one-open rule applies. `on` is decision-changing and uses the same chain metric as v2.131 `form-strict`. It is armed only after form-strict's row has closed in that project. Until then it stays `shadow`.
- The legacy path is not removed in this release. Removal is the owner's, and the roadmap has no deletion wave before v2.135.

## 6. Interfaces

- **F (single-family fallback, v2.132 `2026-12-11-v2.132-fallback.md`).** F's full automation moves to this release:
  - start-time decision under `START_LOCK`;
  - the skip line rides the fallback review's own attest commit (F round 1, ruling 2).
  - That needs a dispatch-owned handoff, so F automation is allowed only where the fallback target runs the JSON path (`mode: on`, or a Codex or agy target).
  - With `mode` `legacy` or `shadow` and a Claude target, F stays the v2.132 one-command `dispatch.py fallback`.
  - Contract: `start(_fallback={row, cause, harness})` writes it into the record, and `handoff(rec)` appends `skipped cross-model work=<id>[-plan]: <h> unavailable <row> — <reason>` to the attest commit's `--with` plan.
  - The `harness: claude` rows from J4 never enable a fallback, because Claude is the fallback.
- **Remote (`2026-12-11-v2.132-remote.md`, redesigned in this release).** A remote reviewer returns the same version-2 JSON in its result envelope, bound to the reviewed head and bundle hash. The controller's dispatch runs `handoff`'s verify → render → attest on the controller. A remote host never runs attest. `handoff` is split into `verify(rec) → result`, `render(rec, result) → report` and `attest(rec, report)`, so remote calls the same three steps. Remote itself is not designed here.
- **T (v2.132).** `review.start` stays. J adds `harness: claude` on the supervised path and `reviewer_proof: envelope`.

## 7. Risks

| # | Risk | Severity | Countermeasure |
|---|---|---|---|
| 1 | a Claude run attested as `codex` | BLOCKER (false certificate) | no default in `reviewer_of`; every binary site in §2; AC-4 |
| 2 | dispatched reports skip form checks, so the class is hidden | BLOCKER (false green) | marked report through the writer, `--bundle` to attest; AC-7 |
| 3 | an off-schema result dropped before attest earns credit | BLOCKER (false green on the activation row) | `review.schema_refused` counted per chain; AC-14 |
| 4 | the reviewer writes or attests from inside the sandbox | BLOCKER (false certificate) | bwrap host read-only, `dirty_at_exit`, no writable config bind; AC-8 |
| 5 | shadow breaks today's Claude review | BLOCKER (regression) | shadow only reads a file after the end; errors caught; AC-11 |
| 6 | CLI drift (flags, envelope) | MAJOR | `--help` probe, J-0 fixture, after-the-fact validation |
| 7 | a reviewer that cannot run worktree-writing builds misses a defect | MAJOR | `unproven` plus `test-gap`; the gates and the train run tests |
| 8 | a credential refresh fails inside the sandbox | MINOR | loud `failed`, a `harness: claude` row, `legacy` hint |

Residuals:
- `via` comes from an environment variable and is measurement, not proof.
- A person's interactive `/review` stays self-attesting.

## 8. Core slice and cut list

- **Core:** J1 without `effects`; J2 with bwrap; J3; J4 `legacy`/`shadow`/`on` and the binary sites; J5 rows and `by_reviewer`. AC-1 to AC-8, AC-10, AC-11, AC-13 to AC-17.
- **Cut first:**
  1. `effects` (B4 stays on the form command);
  2. the reason in the retry prompt;
  3. `--restricted` without bwrap (then no JSON path without bwrap: `legacy: no-sandbox`);
  4. `reviewer_proof: envelope`;
  5. the shadow comparison beyond verdict and AC rows.

## 8a. Carried from the previous release (lead)

- Critical hold R9 (hold plan, 2026-12-11-v2.132-hold.md): after a post-review squash with readable old commits, a critical draft that was lowered before review and renamed releases in four shapes. Those shapes are a heavy rewrite, a delete and an add split across separate commits, and a two-step rename chain. Close it by taking pin-history stems that share an issue id with the pinned plan, and by following rename sources transitively. This is a tightening, so it is live with the update.

## 9. Implementation tasks (Codex)

| # | Task | Files | Tests (red first) |
|---|---|---|---|
| J-0 | Record a fixture from one live `claude -p --output-format json --json-schema` run on a trivial prompt inside `sandboxed` (the only live call; run by the steward, not in CI). It records: the envelope key, exit code on schema failure, inline vs path schema, `x-` keys, the config directory outcome. Commit the fixture; the tests use a stub binary that replays it | `tests/fixtures/claude_print_envelope*.json` | — |
| J-1 | schema v2, `x-schema`, version-keyed `_validated`, `_result_ok` AC test check, retry reason | `template/scripts/process/_dispatch_codex.py` | AC-1, AC-2, AC-6 |
| J-2 | `claude_review_argv`, schema probe, envelope `result` fallback, restricted mode, `reviewer_of` without default, `harness: claude` rows and hint | `_dispatch_codex.py`, `template/scripts/process/dispatch.py` (`SUPERVISED`, `SCHEMA_HARNESSES`, `supervised_run`, `:748`, `:4082`, `:4284`, `:4023`) | AC-3–AC-5, AC-8, AC-9, AC-12, AC-13 |
| J-3 | `review_report` via form functions; `form_findings` self-check; `--bundle` and `PROCESS_ATTEST_VIA` in handoff; `handoff` split into verify, render, attest | `_dispatch_codex.py`, `template/scripts/process/form.py` (importable helpers, no CLI change) | AC-7 |
| J-4 | `review_json.mode`; shadow prompt line; `review-shadow` subcommand and the autopilot `chain` call | `dispatch.py` | AC-10, AC-11 |
| J-5 | attest row `reviewer`/`via`; `form` CLI refusal row; `review.schema_refused`; `by_reviewer` | `template/scripts/process/attest.py`, `form.py`, `_dispatch_codex.py`, `template/scripts/process/{% if modules.telemetry %}process_kpis.py{% endif %}` | AC-14, AC-15 |
| J-6 | docs: tower.md "Codex workers" and agy paragraph (`:222–235`) become "Supervised reviews"; review-checklist.md `:78–90` says dispatch writes the trace from `acceptance`; verification-independence.md; `review_json` documented (no default key) | `template/docs/process/tower.md`, `template/docs/process/review-checklist.md`, `template/docs/process/verification-independence.md` | `tests/test_core_docs.py` |
| J-7 | two shapes and a legacy byte-identity render | `tests/test_dispatch_harness.py` | AC-10, AC-16 |

Existing tests to run (they touch or stub the changed functions):
- `tests/test_dispatch_codex.py`, `tests/test_dispatch_harness.py`, `tests/test_dispatch.py`, `tests/test_dispatch_chain_table.py`, `tests/test_dispatch_remote_lane.py`;
- `tests/test_github_issues.py` (pins `_schema` finding fields);
- `tests/test_review_bundle.py`, `tests/test_review.py`, `tests/test_check_review.py`, `tests/test_umbrella.py`;
- `tests/test_attest.py`, `tests/test_attest_evidence.py`, `tests/test_attest_codes.py`;
- `tests/test_form.py`, `tests/test_form_fixes.py`, `tests/test_form_strict.py`;
- `tests/test_telemetry.py`, `tests/test_observe_events.py`;
- `tests/test_tower.py`, `tests/test_tower_live.py`;
- `tests/test_core_docs.py`.
