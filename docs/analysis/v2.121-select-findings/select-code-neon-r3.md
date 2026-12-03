## Independent Code Review — Plan S (`v2.120-select`, Round 3)

Reviewed `git diff 8737cb5e223b68af8da19e90958ae10127418e29..HEAD` (including Round 2 fix commits `68eef01d` and `f770ab84`) against [2026-12-03-v2.120.md](docs/analysis/2026-12-03-v2.120.md) and [2026-12-03-v2.120-select.md](file://$S/wt-120-select/docs/analysis/2026-12-03-v2.120-select.md).

### Verification Summary

- **Tests executed (read-only):**
  - `tests/test_train_select.py`, `tests/test_core_docs.py`, `tests/test_merge_scope.py`: **182 passed**.
  - `tests/test_test_select.py`, `tests/test_certificate.py`: **189 passed** (the single failure, `test_timeout_kills_process_group`, is pre-existing/untouched by S and due to process-group isolation inside the sandbox).
- **Round 2 fixes (`68eef01d`, `f770ab84`):**
  - **Refute 1 (`HELPER_NAMES` / `_helper`):** Properly blocks `conftest.py` and `__init__.py` as targets across all three sites in `_train_plan` ([test_select.py:819-823](file://$S/wt-120-select/template/scripts/process/test_select.py#L819-L823), [test_select.py:897-929](file://$S/wt-120-select/template/scripts/process/test_select.py#L897-L929)). Passing `collected` to `plan()` introduces no regression for pins because `_train_plan` checks and merges pins against the full `tracked`/`dirs` sets separately. One minor test gap remains on the third sibling site (Finding 1).
  - **Refute 2 (`_integration_tip` / `_overtaken_by`):** Correctly skips lagging remote integration refs while continuing to refuse stale local or remote refs that a remote integration ref strictly contains ([test_select.py:1188-1217](file://$S/wt-120-select/template/scripts/process/test_select.py#L1188-L1217), [test_select.py:1310-1320](file://$S/wt-120-select/template/scripts/process/test_select.py#L1310-L1320)). No fail-open path introduced. One minor test gap remains on the `_record_health` sibling site (Finding 2).
  - **Neon 1 (`baseline` + `_finite`):** `read_record` explicitly rejects any non-`None`, non-dict `baseline` (including falsy values); `_fields_ok` validates `ended`; `_finite` rejects `bool`, `NaN`, and `inf` at all three time sites (`_green_refusal`, `record_full_run`, `_record_health`) ([test_select.py:1030-1058](file://$S/wt-120-select/template/scripts/process/test_select.py#L1030-L1058), [test_select.py:1097](file://$S/wt-120-select/template/scripts/process/test_select.py#L1097), [test_select.py:1170](file://$S/wt-120-select/template/scripts/process/test_select.py#L1170), [test_select.py:1249](file://$S/wt-120-select/template/scripts/process/test_select.py#L1249)). Well-tested.
  - **Neon 2 (`nightly` stderr wording):** Captures `wrote` from `record_full_run` and prints `"not recorded: another writer recorded since this run started"` when `if_running` skips the write ([test_select.py:1339-1356](file://$S/wt-120-select/template/scripts/process/test_select.py#L1339-L1356)). Verified by [test_train_select.py:870-881](file://$S/wt-120-select/tests/test_train_select.py#L870-L881).
- **Security, concurrency, and broader diff (`testing_config.py`, `certificate.py`, `test_select.py`, `testing.md`):**
  - No command/option injection, path traversal, or `flock`/atomicity defects found (`os.execvp` with `./`-prefixed leading-`-` paths, strict `decode_selection` validation, `_rev()` guard on `_is_ancestor`, `ref in refs` allowlist in `nightly`, `flock` + `os.replace` under `.lock`).
  - Lead-owned items (`certificate.write` L-1 guard and `pre_push.py` L-4 stamp guard) and accepted residuals (R1–R15) are not re-reported.

---

### Findings

#### 1. Missing regression test for selector answers naming a helper (`Refute 1` sibling site)
- **Severity:** minor
- **Location:** [template/scripts/process/test_select.py:922](file://$S/wt-120-select/template/scripts/process/test_select.py#L922) / [tests/test_train_select.py:1086-1103](file://$S/wt-120-select/tests/test_train_select.py#L1086-L1103)
- **Evidence:** Commit `68eef01d` and the Round 2 plan table state that all three sibling sites of Refute 1 are covered and that each fix has a test that failed before it, including *"the selector answer (one naming a helper runs the stack full)"* (`if any(not _present(t, tracked, dirs) or _helper(t) for t in answer):`). However, `tests/test_train_select.py` only tests sites 1 and 2 (`test_a_changed_conftest_makes_its_stack_full_whatever_the_glob` and `test_a_folder_with_only_a_conftest_holds_no_test`); no test invokes a stack `select` command returning `conftest.py` or `__init__.py`. Removing `or _helper(t)` on line 922 leaves the entire test suite green.
- **Concrete fix:** Add a test in [tests/test_train_select.py](file://$S/wt-120-select/tests/test_train_select.py) where a stack's `select` script prints a tracked helper (e.g. `tests/app/conftest.py`) for a mapped change and assert `_sel(repo, wt).selected["app"] == "full"`.

#### 2. Missing regression check for `nightly --status` (`_record_health`) with a lagging second remote (`Refute 2` sibling site)
- **Severity:** minor
- **Location:** [template/scripts/process/test_select.py:1255-1256](file://$S/wt-120-select/template/scripts/process/test_select.py#L1255-L1256) / [tests/test_train_select.py:1106-1122](file://$S/wt-120-select/tests/test_train_select.py#L1106-L1122)
- **Evidence:** Commit `68eef01d` notes `_record_health`'s default `base = _integration_tip(root)[1]` as the second sibling site of the Refute 2 fix (before `68eef01d`, `nightly --status` failed with exit 1 on a repo where a lagging remote sorted first, because `new` was not an ancestor of `old`). `test_nightly_with_a_lagging_second_remote` calls `ts.nightly(..., status=False)` four times and never calls `status=True` or `nightly_problem(repo, cfg)`.
- **Concrete fix:** Add `assert ts.nightly(repo, _cfgof(repo), ref=None, status=True) == 0` right after line 1117 in `test_nightly_with_a_lagging_second_remote` ([tests/test_train_select.py:1117](file://$S/wt-120-select/tests/test_train_select.py#L1117)).

VERDICT: pass-with-findings
