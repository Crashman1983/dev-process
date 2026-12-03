# Integration Code Review — `release/v2.120`

Reviewed `git diff main..HEAD` (up to `413eabc0`, combining Plan L `#505`, Plan S `#378`, Plan Z `#506`/`#378`, lead items L-1 and R11, Spec Kit/plain-plan docs, and CHANGELOG/NEWS). Workspace remained read-only (`git status --short` clean).

---

## Summary of Integration Checks

- **Merge damage:** Clean merges (`077916ad`, `b7f30b26`, `eee69049`); no conflict markers, dropped hunks, or duplicated definitions across `certificate.py`, `testing_config.py`, `flakes.py`, `pre_push.py`, `lane.py`, `train.py`, `test_select.py`, and `testing.md`.
- **Plan L + Plan Z + Lead L-1/R11:** No blocking issues found.
  - `PROCESS_TEST_SELECT` flows cleanly across `train.py` (`_GIT_ENV`, `main()`, `run()`, `_sh_verdict` via `flakes.clean_env`, `full_suite`, `_heal_units`), `lane.py` (base64url value passes `_foreign_paths`, `env_problem` untouched so remote runs do not exit 75), `certificate.py` (L-1 in `write` refuses when set in writer's `os.environ`, leaving `env_problem` intact), `test_select.py` (`_run_work` and `nightly` strip/pop it), and `pre_push.py` (R11 skips writing a full-pass stamp on `"merge-select"` in `hits`).
  - `testing_config.parse` leaves output dicts unchanged when `train_select` is absent (Lesson 4); `lane.PROFILE_KEYS` and `PROFILE_CONTRACT` are unchanged; `refs/lane-keep/` is disjoint from `refs/lane/`; `workflow.md.jinja` and `copier update` dry-run tests pass.
- **Plan S integration (blocking findings below):** Two reproduced integration defects allow a train selection to **miss a test that the full run would fail** (one across `quiet.py` ↔ `test_select.py`, one in `test_select.py`'s cross-stack ownership check). Note the owner decision in [2026-12-03-v2.120.md](docs/analysis/2026-12-03-v2.120.md#L38): *"If the integration review finds another way for a selection to miss a test the full run would fail, S leaves v2.120."*
- **Tests executed (read-only, `-p no:cacheprovider`, `PYTHONDONTWRITEBYTECODE=1`):**
  - `test_certificate.py`, `test_flakes.py`, `test_core_docs.py`, `test_merge_scope.py`, `test_context_cost.py`: **217 passed**
  - `test_train_select.py`, `test_train_select_wiring.py`, `test_train_attribution.py`: **231 passed**
  - `test_pre_push_reuse.py -k selection_certificate`: **1 passed**
  - `test_template_update_dry_run.py`, `test_lane_delta_push.py`: **77 passed**
  - `test_train.py` (all new T1/T6 tests): **17 passed**
  - `test_test_select.py`: **128 passed** (1 unrelated sandbox PID failure in pre-existing `test_timeout_kills_process_group`)

---

## Findings

### 1. `blocking` — `areas.inert` silently masks `train_select.full_paths`, letting a selection miss tests on changed fixtures/schemas/theme files

- **Location:** [quiet.py:90-110](template/scripts/process/quiet.py#L90-L110) (`test_input_of`), [test_select.py:888-897](template/scripts/process/test_select.py#L888-L897) (`_train_triggers`), [test_select.py:998-1001](template/scripts/process/test_select.py#L998-L1001) (`_train_selection`)
- **Evidence:**
  - `quiet.test_input_of(cfg, rel)` overrides `areas.inert` for every other path declaration in `testing.local.json` (`stack["tests"]`, `stack["pins"]`, `stack["map"]`, `stack["paths"]`, and fixed prefixes of `tests`/map targets), but was not updated for the new `train_select.full_paths` key.
  - `_train_selection` filters `changed` through `quiet.classify(wt, changed)` and passes only `nonquiet` to `_train_triggers(cfg, nonquiet, tracked)` (whereas `_train_plan` checks `conftest.py` at line 914 and `pins` at line 929 against full `changed`).
  - [testing.md:183-185](template/docs/process/testing.md#L183-L185) explicitly instructs projects to list *"tokens/theme, … schema/migrations, … and fixtures"* in `full_paths`. Any file with a suffix in `quiet.INERT_SUFFIXES` (`.md`, `.pdf`, `.svg`, `.png`, `.jpg`, etc.) under a broad `areas.inert` glob (e.g. `docs/**`, `assets/**`) outside a stack's `paths` is classified as `inert` even when explicitly listed in `train_select.full_paths`.
  - **Reproduced live:** With `"areas": {"inert": ["docs/**"]}` and `"train_select": {"full_paths": ["docs/fixtures/**", "docs/api-contract.md"]}`:
    - Changing `docs/api-contract.md` alongside `app/x.py` produced `quiet.classify -> {'app/x.py': 'code', 'docs/api-contract.md': 'inert'}` and `train_selection -> {'app': ..., 'web': []}` (`web` skipped with exit 0 instead of running full).
    - Changing only `docs/api-contract.md` produced `quiet.is_quiet == True`, so [train.py:3704](template/scripts/process/train.py#L3704) and [pre_push.py](template/scripts/process/pre_push.py) skip the entire merge suite.
- **Concrete fix:**
  1. In `quiet.test_input_of(cfg, rel)`, check `full_paths = (cfg.get("train_select") or {}).get("full_paths") or ()` and return `"train_select.full_paths"` when `any(rel == g or path_matches(g, rel) for g in full_paths)` (note `BOOKKEEPING` is already returned at `quiet.py:130` before `test_input_of` runs).
  2. In `test_select._train_triggers`, check `full_paths` against full `changed` (not only `nonquiet`) as defense-in-depth, mirroring `conftest.py` and `pins`. Add a regression test in `tests/test_train_select.py` (and `tests/test_quiet.py`).

---

### 2. `blocking` — Cross-stack `tests` globs outside a stack's own `paths` let a selection skip an edited failing test

- **Location:** [test_select.py:855-858](template/scripts/process/test_select.py#L855-L858) (`_owners`), [test_select.py:898-902](template/scripts/process/test_select.py#L898-L902) (`_train_triggers`), [test_select.py:918-928](template/scripts/process/test_select.py#L918-L928) (`_train_plan`)
- **Evidence:**
  - [testing_config.py:277-298](template/scripts/process/testing_config.py#L277-L298) does not require a stack's `tests` globs to be a subset of its `paths`, and [quiet.py:94-99](template/scripts/process/quiet.py#L94-L99) explicitly treats both `stack["tests"]` and their fixed directory prefixes as belonging to that stack regardless of `paths`.
  - In `test_select.py`, `_owners(stacks, p)` checks only `s["paths"]` minus `s["exclude"]` and ignores `s["tests"]` (and their fixed directory prefixes).
  - **Reproduced live:** In a valid two-stack config with a shared `tests/` root (`app`: `paths: ["app/", "tests/"]`, `tests: ["tests/app/**/test_*.py"]`; `api`: `paths: ["api/"]`, `tests: ["tests/api/**/test_*.py"]`), modifying `tests/api/test_y.py` to `assert False` yielded:
    - `_owners(stacks, "tests/api/test_y.py") == ["app"]` (passes `_train_triggers`),
    - `app` marked `"full"` (unmapped in `app`), `api` left with `mine == []` → `train_selection` returned `{'app': 'full', 'api': []}`.
    - Under `exec`, `app` runs `tests/app` (passes) and `api` skips with exit 0 — **the edited failing test `tests/api/test_y.py` never executes**. The same skip occurs when editing a helper under `tests/api/`.
- **Concrete fix:**
  - In `test_select._train_triggers`, compute `touched = set(owners) | {s["name"] for s in stacks if _is_test(s, p) or any(_under(p, _fixed_prefix(g)) for g in s["tests"])}` (using `quiet._under` / `quiet._fixed_prefix` or shared helpers). If `len(touched) > 1` (or `touched != set(owners)`), return `f"{p} touches more than one stack ({', '.join(sorted(touched))})"` so the full suite runs. Add a regression test in `tests/test_train_select.py`.

---

### 3. `major` — `Selection.rebind` returns `env={}` when `evidence_tree(wt)` is `None`, bypassing `train.py`'s `EnvironmentRed` guard

- **Location:** [test_select.py:802-814](template/scripts/process/test_select.py#L802-L814) (`Selection.rebind`), [train.py:3724-3730](template/scripts/process/train.py#L3724-L3730) & [train.py:3771-3772](template/scripts/process/train.py#L3771-L3772) (`judge`)
- **Evidence:**
  - `train.py:3724-3730` explicitly catches exceptions from `search_sel.rebind(wt, cfg)` and checks `if rebound is None:` to raise `EnvironmentRed` (Plan Z CR2 Neon 3), ensuring a Selection round never silently runs full on a probe or base.
  - However, `Selection.rebind` sets `tree = certificate.evidence_tree(wt) or ""` and, when `tree` is empty, still returns a non-`None` `Selection` with **`env={}`** (no `PROCESS_TEST_SELECT`).
  - `train.py:3771-3772` then executes `full_suite(wt, key, kind, rebound, rebound=True)` with `rebound.env == {}`. Because `PROCESS_TEST_SELECT` is absent, `test_select.py exec` runs the **full** suite on that probe or base inside a Selection bisect round, breaking monotonicity of the bisect and allowing an unrelated failure outside the selection to blame an innocent passenger.
- **Concrete fix:**
  - In `Selection.rebind`, when `certificate.evidence_tree(wt)` is `None`, raise `Unjudgeable("git cannot name the tree")` (which `train.py:3727` converts to `EnvironmentRed`, stopping without blame) instead of returning `Selection(..., env={})`. Add a unit test in `tests/test_train_select.py`.

---

### 4. `minor` — Passenger changing `stacks` or `train_select` gets a misleading `"checkout is behind — fast-forward it"` log line

- **Location:** [test_select.py:988-1003](template/scripts/process/test_select.py#L988-L1003) (`_train_selection`), [train.py:3003-3019](template/scripts/process/train.py#L3003-L3019) & [train.py:3786-3803](template/scripts/process/train.py#L3786-L3803)
- **Evidence:**
  - Under `#506` + LQ7, `train.py` already verified before departure that the checkout's `train_select` matches `base`, and lets a passenger modifying `testing.local.json` board with a note.
  - Inside `_train_selection`, `_config_problem(wt, cfg)` runs at line 988 **before** `paths_in_flight` (line 991) and `_train_triggers` (line 1001). When a passenger edits `stacks` or `train_select`, `_config_problem` compares `wt` HEAD (containing the passenger's commit) with `cfg` and returns `"the train checkout is behind in its test map — fast-forward it"`. Both paths safely run the full suite, but the advice is wrong: the checkout is at `base`, not behind.
- **Concrete fix:**
  - Move `paths_in_flight` ahead of `_config_problem(wt, cfg)` in `_train_selection` and return `(None, f"{testing_config.CONFIG} changes the test map")` immediately when `testing_config.CONFIG in changed`.

---

### 5. `minor` — Docs omissions/inaccuracies in `template/docs/process/testing.md` (R11 stamp rule, selection cert readers, `test_select.py check`)

- **Location:** [testing.md:211-213](template/docs/process/testing.md#L211-L213), [testing.md:352-356](template/docs/process/testing.md#L352-L356), [testing.md:372-388](template/docs/process/testing.md#L372-L388)
- **Evidence:**
  - Lead item R11 ([pre_push.py:373,396-400](template/scripts/process/pre_push.py#L373-L400): a merge push spared by a selection certificate writes no pre-push stamp) is in [CHANGELOG.md:142](CHANGELOG.md#L142) and tested in [test_pre_push_reuse.py:629](tests/test_pre_push_reuse.py#L629), but is missing from `testing.md`.
  - `testing.md:212-213` says *"only the train's push reads it, and only under a fresh green record"*, whereas [train.py:3752](template/scripts/process/train.py#L3752) also reads a selection certificate on a repeated combined tree and `pre_push.py` looks it up on any `merge`-class push.
  - `testing.md:352-356` (`test_select.py plan|run|check`) does not mention `exec`/`nightly` in its heading or that `check` now also flags stale `train_select.full_paths` globs and prints hints for remote lanes omitting `PROCESS_TEST_SELECT` ([test_select.py:1474-1486](template/scripts/process/test_select.py#L1474-L1486)).
- **Concrete fix:**
  - Update `testing.md:211-213` to state that a merge push (or a repeated train run) reads a selection certificate under a fresh green record and that a push spared by one writes no pre-push stamp, and update `testing.md:352-356` to note `exec`/`nightly` and `check`'s `full_paths` check and remote-lane hint (staying within `test_context_cost.py`'s budget).

---

### 6. `minor` — No end-to-end test runs real `train.py` against real `test_select.py` (`train_selection`, `exec`, `record_full_run`) + `pre_push.py`

- **Location:** [test_train_select_wiring.py:6-7,47-82](tests/test_train_select_wiring.py#L6-L82), [test_train_select.py](tests/test_train_select.py)
- **Evidence:**
  - `test_train_select_wiring.py` installs a `Fake` monkeypatch over `test_select.train_selection` and `test_select.record_full_run` for every test; `test_train_select.py` never runs `train.py`; `test_pre_push_reuse.py:629` calls `test_select.train_selection` and `certificate.write` directly rather than via `train.py`. As a result, contract bugs at the live `train.py` ↔ `test_select.py` seam (such as Finding 3) are not exercised by any test.
- **Concrete fix:**
  - Add one unmocked integration test driving real `test_select.py nightly` → real `train.py` (selected green via `test_select.py exec`, certifying with `sel.certify_evidence`, pushing through real `pre_push.py` hitting `"merge-select"` with no stamp) → real `train.py` (full green writing the full-run record via `record_full_run`).

---

VERDICT: block
