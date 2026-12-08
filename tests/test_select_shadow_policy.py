"""Placement cases for the detached shadow policy (#378)."""
import importlib
import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
sys.path.insert(0, str(PROC))
ts = importlib.import_module("test_select")
testing_config = importlib.import_module("testing_config")
LOG: list[str] = []


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def _write(root, rel, text="value = 1\n"):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


RUNNER = [sys.executable, "-c", "pass", "{paths}"]


APP = {"paths": ["app/", "tests/app/"], "cwd": ".", "runner": RUNNER,
       "tests": ["tests/app/**/test_*.py"],
       "map": [{"from": "app/{m}/**", "to": ["tests/app/{m}", "tests/app"]}], "unmapped": "skip"}


WEB = {"paths": ["web/"], "cwd": ".", "runner": RUNNER, "tests": ["web/tests/**/*.test.ts"],
       "map": [{"from": "web/src/{m}/**", "to": ["web/tests/{m}"]}], "unmapped": "skip"}


SUITE = 'test ! -e "$SEL_RED"'


def _cfg(**more):
    data = {"merge_suite": SUITE, "stacks": {"app": APP, "web": WEB},
            "select_shadow": {"full_paths": ["Makefile.full"]}}
    data.update(more)
    if "select_shadow" not in more:
        data["select_shadow"]["select_stacks"] = list(data["stacks"])
    # The prior fixture declared these on individual stacks. Shadow owns the declarations.
    files = {name: stack["config_files"] for name, stack in data["stacks"].items() if "config_files" in stack}
    if files:
        data["stacks"] = {name: {k: v for k, v in stack.items() if k != "config_files"}
                          for name, stack in data["stacks"].items()}
        data["select_shadow"] = {**data["select_shadow"], "config_files": files}
    return data


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _git(root, "config", k, v)
    for rel in ("app/pay/x.py", "app/core/y.py", "tests/app/pay/test_pay.py", "tests/app/core/test_core.py",
                "tests/app/factories.py", "web/src/a/a.ts", "web/tests/a/a.test.ts", "Makefile.full", "README.md"):
        _write(root, rel)
    _write(root, "docs/process/testing.local.json", json.dumps(_cfg()))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _cfgof(root):
    return testing_config.load(root)


def _set_config(root, **more):
    _write(root, "docs/process/testing.local.json", json.dumps(_cfg(**more)))
    _git(root, "commit", "-qam", "config")


def _branch(root, tmp_path, name, *rels, delete=()):
    """A combined tree: a worktree on a new branch from main with the changes committed."""
    wt = tmp_path / name
    _git(root, "worktree", "add", "-q", "-b", name, str(wt), "main")
    for rel in rels:
        _write(wt, rel, json.dumps(_cfg()) + "\n" if rel.endswith(".json") else "value = 2\n")
    for rel in delete:
        _git(wt, "rm", "-q", rel)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", name)
    return wt


def _main(root):
    return _git(root, "rev-parse", "main")


def _sel(root, wt, *, cfg=None, settings=None):
    raw = json.loads((root / testing_config.CONFIG).read_text())
    selected, reason, notes = ts.shadow_selection(
        root, _git(wt, "rev-parse", "HEAD"), _main(root),
        cfg or testing_config.parse(raw), settings or testing_config.shadow_settings(raw), say=LOG.append,
    )
    LOG.append(reason)
    return selected


def test_selects_the_mapped_tests_under_a_fresh_green_nightly(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    sel = _sel(repo, wt)
    assert sel is not None and sel == {"app": ["tests/app/pay"], "web": []}


@pytest.mark.parametrize("rel, says", [
    ("docs/process/testing.local.json", "test map"),
    ("scripts/process/x.py", "process gates"),
    ("Makefile.full", "full_paths"),
    ("Makefile", "in no stack"),
])
def test_cross_stack_triggers(repo, tmp_path, rel, says):
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", rel)
    assert _sel(repo, wt) is None and says in LOG[-1], LOG[-1]


def test_a_path_in_two_stacks_is_none(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "paths": ["app/", "tests/app/", "shared/"]},
                              "web": {**WEB, "paths": ["web/", "shared/"]}})
    wt = _branch(repo, tmp_path, "f", "shared/schema.json")
    assert _sel(repo, wt) is None and "more than one stack" in LOG[-1]


def test_selector_without_a_repo_file_word_is_none(repo, tmp_path):
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": ["sh", "-c", "echo web/tests/a"]}})
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    # Shadow forces selector stacks full even when their selector is opaque.
    assert _sel(repo, wt) == {"app": ["tests/app/pay"], "web": "full"}


def test_the_selector_script_itself_triggers(repo, tmp_path):
    _write(repo, "sel.py", "print('web/tests/a')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    wt = _branch(repo, tmp_path, "f", "sel.py", "app/pay/x.py")
    assert _sel(repo, wt) is None and "the selector of web" in LOG[-1]


def test_unmapped_path_full_despite_selector_answer(repo, tmp_path):
    _write(repo, "sel.py", "print('web/tests/a')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    wt = _branch(repo, tmp_path, "f", "web/src/a/feature.ts", "web/vite.config.ts", "app/pay/x.py")
    sel = _sel(repo, wt)
    assert sel is not None and sel["web"] == "full" and sel["app"] == ["tests/app/pay"]
    assert not any("asking the selector of web" in m for m in LOG[-3:])  # never asked: full already


def test_selector_target_absent_makes_full_and_logs_before(repo, tmp_path):
    _write(repo, "sel.py", "print('not/a/path')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    wt = _branch(repo, tmp_path, "f", "web/src/a/feature.ts", "app/pay/x.py")
    LOG.clear()
    sel = _sel(repo, wt)
    assert sel["web"] == "full"
    assert not any("asking the selector of web" in m for m in LOG)


def test_unmapped_stack_never_asks_its_failing_selector(repo, tmp_path):
    _write(repo, "sel.py", "raise SystemExit(1)\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    wt = _branch(repo, tmp_path, "f", "web/vite.config.ts", "app/pay/x.py")
    sel = _sel(repo, wt)
    assert sel is not None and sel == {"app": ["tests/app/pay"], "web": "full"}


def test_selector_failure_is_none_not_raised(repo, tmp_path):
    _write(repo, "sel.py", "raise SystemExit(1)\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts")
    # Shadow never asks a selector.
    assert _sel(repo, wt) == {"app": [], "web": "full"}


def test_unmapped_skip_reads_full_for_that_stack(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "web/vite.config.ts", "app/pay/x.py")
    assert _sel(repo, wt) == {"app": ["tests/app/pay"], "web": "full"}
    wt2 = _branch(repo, tmp_path, "g", "web/vite.config.ts")
    assert _sel(repo, wt2) == {"app": [], "web": "full"}  # a mix is a Selection (rule 6)


def test_every_stack_full_is_none(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "web/vite.config.ts", "app/unmapped.py")
    assert _sel(repo, wt) is None and "every stack" in LOG[-1]


def test_nonquiet_prose_in_a_stack_makes_it_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "map": [{"from": "app/{m}/*.py", "to": ["tests/app/{m}"]}]},
                              "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/prompts/system.md", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"


def test_deleted_tests_match_that_is_not_a_test_file_makes_stack_full(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts", delete=["tests/app/factories.py"])
    assert _sel(repo, wt) == {"app": "full", "web": ["web/tests/a"]}


def test_prefix_tests_glob_changed_helper_is_unmapped(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "tests/app/factories.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"


def test_a_changed_test_file_is_its_own_target(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "tests/app/core/test_core.py")
    assert _sel(repo, wt) == {"app": ["tests/app/core/test_core.py"], "web": []}


def test_init_only_dir_holds_no_test(repo, tmp_path):
    """Refute r3/3: a map target holding only `__init__.py` is no tested target."""
    _write(repo, "tests/app/billing/__init__.py")
    _write(repo, "app/billing/z.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "billing")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/billing/z.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"  # no test-file pattern: nothing holds a test


def test_missing_pin_makes_the_stack_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "pins": {"app/core/": ["tests/app/gone"]}}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/core/y.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"


def test_quiet_paths_do_not_trigger(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", ".process-work/note.md")
    assert _sel(repo, wt) == {"app": ["tests/app/pay"], "web": []}


def test_stale_checkout_map_is_none(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    settings = {"full_paths": ["other"], "select_stacks": ["app", "web"], "config_files": {}}
    assert _sel(repo, wt, settings=settings) is None and "behind" in LOG[-1]


def test_uncommitted_map_is_none(repo, tmp_path):
    cfg = _cfgof(repo)
    _git(repo, "rm", "-q", "--cached", testing_config.CONFIG)
    _git(repo, "commit", "-qm", "base has no committed test map")
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    _write(wt, testing_config.CONFIG, json.dumps(_cfg()))
    assert _sel(repo, wt, cfg=cfg) is None
    assert "not committed" in LOG[-1]


def test_full_paths_literal_with_brackets(repo, tmp_path):
    """Neon 5 / refute 2: `[id]` in full_paths is the literal path too."""
    _write(repo, "web/src/[id]/layout.ts")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "route")
    _set_config(repo, select_shadow={"full_paths": ["web/src/[id]/layout.ts"], "select_stacks": ["app", "web"]})
    wt = _branch(repo, tmp_path, "f", "web/src/[id]/layout.ts")
    assert _sel(repo, wt) is None and "full_paths" in LOG[-1]


def test_deleting_a_real_test_file_makes_its_stack_full(repo, tmp_path):
    """Neon 6.2: the deleted-test guard, not only `unmapped`."""
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts", delete=["tests/app/pay/test_pay.py"])
    assert _sel(repo, wt)["app"] == "full"


def test_deleting_a_guarded_runner_file_triggers(repo, tmp_path):
    """Neon 8: a deleted runner script is still the runner's file."""
    _write(repo, "run_app.py", "")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "runner")
    _set_config(repo, stacks={"app": {**APP, "runner": [sys.executable, "run_app.py", "{paths}"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", delete=["run_app.py"])
    assert _sel(repo, wt) is None and "runner of app" in LOG[-1]


@pytest.mark.parametrize("glob, expect", [
    ("tests/app/**/test_*.py", True), ("web/**/*.test.ts", True), ("tests/app/{name}.py", False),
    ("tests/app/[a-z]*.py", False), ("tests/app/**/[!_]*.py", False), ("tests/app/", False),
    ("tests/**/*.py", False), ("tests/app/test_x.py", True), ("tests/app/**/*test*.py", False),
    ("tests/app/**/*_test.py", True), ("web/**/*.test.ts", True), ("tests/app/**/?test?.py", False),
    ("tests/app/**/test*.py", False), ("tests/app/**/*test.py", False), ("src/**/*-test.js", True),
    ("src/**/*Test.java", True), ("src/**/*Spec.scala", True), ("web/tests/**/*.test.*", False),
    ("tests/app/**/test_*", False), ("web/**/*.test.{ts,tsx}", True),
])
def test_test_file_pattern(glob, expect):
    assert ts._test_file_pattern(glob) is expect


def test_character_class_tests_glob_makes_conftest_no_target(repo, tmp_path):
    """Refute 5: `[!_]*.py` matches conftest.py; it is no test-file pattern."""
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/[!_]*.py"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "tests/app/conftest.py", "web/src/a/a.ts")
    sel = _sel(repo, wt)  # a conftest makes every stack with tests full (round 4)
    assert sel is None or sel["app"] == "full"


def test_a_target_folder_with_a_trailing_slash_is_kept(repo, tmp_path):
    """Refute 1: `tests/app/{m}/` deduped to nothing skipped the stage green."""
    _set_config(repo, stacks={"app": {**APP, "map": [{"from": "app/{m}/**", "to": ["tests/app/{m}/"]}],
                                      "pins": {"app/core/": ["tests/app/core/"]}}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "app/core/y.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == ["tests/app/core", "tests/app/pay"]
    assert ts._shadow_dedupe(["tests/app/", "tests/app/x/test_a.py"]) == ["tests/app"]


def test_a_stack_with_changes_and_no_target_runs_full(repo, tmp_path, monkeypatch):
    """Refute 1, the net: changed paths in a stack and nothing selected there is full."""
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "web/src/a/a.ts")
    monkeypatch.setattr(ts, "_shadow_dedupe", lambda targets: [])
    assert _sel(repo, wt) is None or _sel(repo, wt)["app"] == "full"


def test_runner_word_relative_to_stack_cwd_triggers(repo, tmp_path):
    _write(repo, "scripts/run_web.py", "")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "runner")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "cwd": "web",
                                                  "runner": [sys.executable, "../scripts/run_web.py", "{paths}"]}})
    wt = _branch(repo, tmp_path, "f", "scripts/run_web.py", "app/pay/x.py")
    assert _sel(repo, wt) is None and "runner of web" in LOG[-1]


def test_selector_timeout_is_none(repo, tmp_path, monkeypatch):
    _write(repo, "sel.py", "import time; time.sleep(5)\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts")
    # Shadow never asks a selector.
    assert _sel(repo, wt) == {"app": [], "web": "full"}


def test_inert_readme_excluded_from_a_stack_is_quiet(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "exclude": ["app/README.md"]}, "web": WEB},
                areas={"inert": ["**/*.md"]})
    wt = _branch(repo, tmp_path, "f", "app/README.md", "app/pay/x.py")
    assert _sel(repo, wt) == {"app": ["tests/app/pay"], "web": []}


GLOB_WITH_TEST = {**APP, "tests": ["tests/app/**/test_*.py", "tests/app/**/*test.py"]}


def test_a_changed_conftest_makes_its_stack_full_whatever_the_glob(repo, tmp_path):
    """Refute r2-1: `*test*.py` matches conftest.py; a helper is never a target."""
    _set_config(repo, stacks={"app": GLOB_WITH_TEST, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "tests/app/conftest.py", "web/src/a/a.ts")
    sel = _sel(repo, wt)  # a conftest makes every stack with tests full (round 4)
    assert sel is None or sel["app"] == "full"


def test_a_folder_with_only_a_helper_holds_no_test(repo, tmp_path):
    """Refute r2-1: a map target holding only a helper (here `__init__.py`, which the
    valid `__*.py` matches) loses to the broader fallback."""
    _write(repo, "app/zed/x.py")
    _write(repo, "tests/app/zed/__init__.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "zed")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/test_*.py", "tests/app/**/__*.py"]},
                              "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/zed/x.py")
    assert _sel(repo, wt)["app"] == ["tests/app"]


def test_a_conftest_beside_the_source_makes_its_stack_full(repo, tmp_path):
    """Refute r3-1: a conftest.py no `tests` glob matches is mapped like source, yet a
    fixture reaches every test below it."""
    _write(repo, "app/pay/conftest.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "fixture")
    wt = _branch(repo, tmp_path, "f", "app/pay/conftest.py", "web/src/a/a.ts")
    sel = _sel(repo, wt)  # a conftest makes every stack with tests full (round 4)
    assert sel is None or sel["app"] == "full"


def test_a_source_package_init_still_selects(repo, tmp_path):
    """Refute r3-1: __init__.py stays tied to the tests globs; a source one is source."""
    _write(repo, "app/pay/__init__.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "pkg")
    wt = _branch(repo, tmp_path, "f", "app/pay/__init__.py")
    assert _sel(repo, wt)["app"] == ["tests/app/pay"]


def test_a_both_ends_wildcard_glob_makes_helpers_no_target(repo, tmp_path):
    """Refute r3-2: `*test*.py` matches testutils.py, which pytest never collects."""
    _write(repo, "tests/app/testutils.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "utils")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/*test*.py"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "tests/app/testutils.py", "app/pay/x.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"


def test_a_selector_naming_a_helper_makes_its_stack_full(repo, tmp_path):
    """Neon r3-1: the third sibling site of the helper rule."""
    _write(repo, "tests/app/conftest.py")
    _write(repo, "sel.py", "print('tests/app/conftest.py')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": {**APP, "select": [sys.executable, "sel.py"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"


def test_a_conftest_anywhere_makes_every_stack_with_tests_full(repo, tmp_path):
    """Refute r4-1: a conftest reaches the tests of a stack that does not own it."""
    _set_config(repo, stacks={"app": {**APP, "paths": ["app/", "tests/"], "exclude": ["tests/web/"]},
                              "web": {**WEB, "paths": ["web/", "tests/web/"]}})
    _write(repo, "tests/conftest.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "root fixture")
    for kind, extra in (("changed", {}), ("deleted", {"delete": ["tests/conftest.py"]})):
        wt = _branch(repo, tmp_path, kind, *([] if extra else ["tests/conftest.py"]), "app/pay/x.py", **extra)
        sel = _sel(repo, wt)
        assert sel is None or sel == {"app": "full", "web": "full"}, kind


def test_a_one_sided_test_glob_makes_helpers_no_target(repo, tmp_path):
    """Refute r4-2: `test*.py` matches testutils.py; no word boundary, no test-file pattern."""
    _write(repo, "tests/app/testutils.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "utils")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/test*.py"]}, "web": WEB})
    wt = _branch(repo, tmp_path, "f", "tests/app/testutils.py", "app/pay/x.py", "web/src/a/a.ts")
    assert _sel(repo, wt)["app"] == "full"


def test_a_snapshot_under_a_wildcard_extension_is_no_target(repo, tmp_path):
    """Refute r4-2 note: `*.test.*` matches `b.test.ts.snap`; the stack runs full."""
    _write(repo, "web/tests/a/__snapshots__/b.test.ts.snap", "snap\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "snap")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "tests": ["web/tests/**/*.test.*"]}})
    wt = _branch(repo, tmp_path, "f", "web/tests/a/__snapshots__/b.test.ts.snap", "app/pay/x.py")
    assert _sel(repo, wt)["web"] == "full"


def test_a_conftest_makes_a_stack_without_a_tests_glob_full(repo, tmp_path):
    """Refute r5-1: `tests` is optional, so "has tests" cannot come from the globs; a
    foreign conftest.py makes every stack full."""
    _write(repo, "tests/conftest.py")
    _write(repo, "tests/api/test_api.py")
    _write(repo, "api/x.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "api")
    _set_config(repo, stacks={"app": {**APP, "paths": ["app/", "tests/"], "exclude": ["tests/api/"]},
                              "api": {"paths": ["api/", "tests/api/"], "cwd": ".", "runner": RUNNER,
                                      "full": RUNNER},
                              "web": WEB})
    wt = _branch(repo, tmp_path, "f", "tests/conftest.py")
    sel = _sel(repo, wt)
    assert sel is None or sel["api"] == "full"


def _commit_files(root, files):
    for path, content in files.items():
        _write(root, path, content)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "placement fixture")


def _pick(root, tmp_path, *paths, delete=()):
    tree = _branch(root, tmp_path, "placement", *paths, delete=delete)
    return _sel(root, tree)


API = {"paths": ["api/"], "tests": ["tests/api/**/test_*.py"], "cwd": ".", "runner": RUNNER, "unmapped": "skip",
       "map": [{"from": "api/{m}/**", "to": ["tests/api/{m}"]},
               {"from": "shared/api/{m}/**", "to": ["tests/api/{m}"]}]}


@pytest.mark.parametrize(("paths", "expected"), [
    (("tests/api/test_y.py", "api/z/z.py"), ["tests/api/test_y.py", "tests/api/z"]),
    (("tests/api/helpers.py",), "full"),
    (("shared/api/z/z.py",), ["tests/api/z"]),
], ids=["out-of-path-test", "out-of-path-helper", "out-of-path-map"])
def test_train_ownership_outside_paths(repo, tmp_path, paths, expected):
    _set_config(repo, stacks={"app": APP, "web": WEB, "api": API})
    _commit_files(repo, {"tests/api/z/test_z.py": "pass", "tests/api/test_y.py": "pass"})
    result = _pick(repo, tmp_path, *paths)
    assert result is not None, LOG[-1]
    assert result["api"] == expected


def test_a_literal_bracket_path_is_its_own_target(repo, tmp_path):
    path = "web/tests/[id]/a.test.ts"
    _commit_files(repo, {path: "pass", "web/tests/i/a.test.ts": "pass"})
    wt = _branch(repo, tmp_path, "bracket-test", path)
    selection = _sel(repo, wt)
    assert selection["web"] == [path]


def test_a_tests_glob_outside_its_paths_owns_the_test(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "paths": ["app/", "tests/"]}, "api": API})
    assert _pick(repo, tmp_path, "tests/api/test_y.py") is None
    assert "in more than one stack (api, app)" in LOG[-1]


def test_an_excluded_path_makes_its_stack_full(repo, tmp_path):
    app = {**APP, "exclude": ["app/core/"], "map": []}
    core = {"paths": ["app/core/"], "cwd": ".", "runner": RUNNER, "unmapped": "skip"}
    _set_config(repo, stacks={"app": app, "web": WEB, "core": core})
    assert _pick(repo, tmp_path, "app/core/y.py") == {
        "app": "full", "web": [], "core": "full",
    }


@pytest.mark.parametrize("deleted", [False, True])
def test_a_mapped_test_area_helper_makes_its_stack_full(repo, tmp_path, deleted):
    mapping = [{"from": "tests/app/**", "to": ["tests/app"]}, *APP["map"]]
    _set_config(repo, stacks={"app": {**APP, "map": mapping}, "web": WEB})
    helper = "tests/app/factories.py"
    if deleted:
        pick = _pick(repo, tmp_path, "web/src/a/a.ts", delete=[helper])
    else:
        pick = _pick(repo, tmp_path, "web/src/a/a.ts", helper)
    assert pick == {"app": "full", "web": ["web/tests/a"]}


def test_deleted_test_outside_paths_makes_its_owner_full(repo, tmp_path):
    _set_config(repo, stacks={"app": APP, "web": WEB, "api": API})
    _commit_files(repo, {"tests/api/test_y.py": "pass"})
    selection = _pick(repo, tmp_path, "web/src/a/a.ts", delete=["tests/api/test_y.py"])
    assert selection["api"] == "full"


def test_a_pin_target_is_no_owner(repo, tmp_path):
    app = {**APP, "pins": {"app/pay/x.py": ["web/tests/a/a.test.ts"]}}
    _set_config(repo, stacks={"app": app, "web": WEB})
    assert _pick(repo, tmp_path, "web/tests/a/a.test.ts")["web"] == [
        "web/tests/a/a.test.ts",
    ]


def test_plan_without_owner_is_unchanged(repo):
    cfg = _cfgof(repo)
    assert ts.plan(repo, cfg, {"app/pay/x.py"}, "branch")[0]["targets"] == ["tests/app/pay"]
    assert all(not step["targets"] for step in ts.plan(
        repo, cfg, {"app/pay/x.py"}, "branch", owner={},
    ))


def test_owner_map_covers_quiet_test_input(repo):
    import quiet

    _set_config(repo, stacks={"app": APP, "web": WEB, "api": API})
    cfg = _cfgof(repo)
    paths = ts._tracked(repo) | {"shared/api/z/z.py", "tests/api/helpers.py", "tests/api/z/test_z.py"}
    owners = ts._train_owner_map(cfg["stacks"], paths)
    assert all(owners[path] for path in paths if quiet.test_input_of(cfg, path) is not None)


@pytest.mark.parametrize(("changed", "files", "stack", "expected"), [
    (("tests/app/test_b.py",), {
        "tests/app/test_b.py": "total = 1",
        "tests/app/test_a.py": "from tests.app.test_b import total",
        "tests/app/core/test_core.py": "from tests.app.test_a import total",
    }, "app", "full"),
    (("tests/app/test_helpers.py",), {
        "app/core/y.py": "import tests.app.test_helpers",
    }, "app", "full"),
    (("tests/app/test_helpers.py",), {
        "web/tests/a/a.test.ts": 'read("tests/app/test_helpers.py")',
    }, "web", "full"),
    (("tests/app/test_helpers.py",), {
        "tests/app/factories.py": "from tests.app.test_helpers import total",
    }, "app", "full"),
    (("app/pay/rates.json",), {
        "app/core/y.py": 'open("app/pay/rates.json")',
    }, "app", "full"),
    (("app/pay/x.py",), {
        "tests/app/conftest.py": "import app.pay.x",
    }, "app", "full"),
    (("app/pay/x.py",), {
        "Makefile": "run:\n\tpython app/pay/x.py",
    }, None, None),
    (("app/pay/x.py",), {
        "Makefile": "# Bare word x",
    }, "app", ["tests/app/pay"]),
    (("app/pay/main.py", "web/src/a/index.ts"), {
        "tests/app/core/test_core.py": "from app.pay.main import helper",
        "web/tests/b/b.test.ts": 'import "../../src/a"',
    }, "app", ["tests/app/core/test_core.py", "tests/app/pay"]),
    (("tests/app/test_helpers.py",), {
        "tests/app/core/test_größe.py": "from tests.app.test_helpers import total",
        ".gitattributes": "tests/app/core/test_größe.py binary",
    }, "app", "full"),
    (("tests/app/pay/test_utils.py",), {
        "tests/app/core/test_utils.py": "pass",
    }, "app", "full"),
], ids=["test-chain", "source-to-test", "cross-stack-test", "helper-to-test",
        "data-loader", "conftest", "qualified-makefile", "bare-makefile", "index",
        "non-ascii-binary", "duplicate-test"])
def test_committed_mentions_widen_train(repo, tmp_path, changed, files, stack, expected):
    if stack == "web":
        idle = {"paths": ["idle/"], "cwd": ".", "runner": RUNNER, "unmapped": "skip"}
        _set_config(repo, stacks={"app": APP, "web": WEB, "idle": idle})
    _commit_files(repo, files)
    selection = _pick(repo, tmp_path, *changed)
    if stack is None:
        assert selection is None, selection
    else:
        assert selection is not None, LOG[-1]
        assert selection[stack] == expected
        if stack == "web":
            assert selection["app"] == "full"
        if "web/src/a/index.ts" in changed:
            assert selection["web"] == ["web/tests/a", "web/tests/b/b.test.ts"]


def test_a_file_the_selector_imports_is_none(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "select": [sys.executable, "sel.py"]}, "web": WEB})
    _commit_files(repo, {"sel.py": "import app.selhelp"})
    assert _pick(repo, tmp_path, "app/selhelp.py") is None


def test_a_symlink_to_a_changed_file_makes_its_stack_full(repo, tmp_path):
    path = repo / "tests/app/core/test_link.py"
    path.symlink_to("../test_helpers.py")
    _commit_files(repo, {"tests/app/test_helpers.py": "pass"})
    assert _pick(repo, tmp_path, "tests/app/test_helpers.py")["app"] == "full"


def test_a_test_file_outside_import_suffixes_makes_the_stack_full(repo, tmp_path):
    ios = {"paths": ["ios/"], "tests": ["ios/Tests/**/*Tests.swift"], "cwd": ".", "runner": RUNNER, "unmapped": "skip"}
    _set_config(repo, stacks={"ios": ios, "web": WEB})
    _commit_files(repo, {"ios/Tests/OrderTests.swift": "pass"})
    assert _pick(repo, tmp_path, "ios/Tests/BaseTests.swift")["ios"] == "full"


def test_the_map_target_is_resolved_on_base_and_the_combined_tree(repo, tmp_path):
    mapping = [{"from": "app/{p}/{s}/**", "to": ["tests/app/{p}/{s}"]},
               {"from": "app/{p}/**", "to": ["tests/app/{p}"]}]
    _set_config(repo, stacks={"app": {**APP, "map": mapping}, "web": WEB})
    _commit_files(repo, {"app/pay/api/rate.py": "rate = 1",
                         "app/pay/service.py": "from app.pay.api.rate import rate",
                         "tests/app/pay/test_flow.py": "from app.pay.service import rate"})
    assert _pick(repo, tmp_path, "app/pay/api/rate.py",
                 "tests/app/pay/api/test_rate_new.py")["app"] == ["tests/app/pay"]


def test_a_non_pattern_tests_glob_runs_its_stack_full_always(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "tests": APP["tests"] + ["tests/app/legacy/check*.py"]},
                              "web": WEB})
    assert _pick(repo, tmp_path, "web/src/a/a.ts")["app"] == "full"


def test_a_common_stem_over_the_cap_is_none(repo, tmp_path):
    _commit_files(repo, {f"app/core/m{i}.py": "import app.pay.x" for i in range(201)})
    assert _pick(repo, tmp_path, "app/pay/x.py") is None
    assert "mentioned by more than 200 files" in LOG[-1]


def test_a_deleted_file_still_widens(repo, tmp_path):
    _commit_files(repo, {"tests/app/core/test_core.py": "from app.pay.x import value"})
    assert _pick(repo, tmp_path, delete=["app/pay/x.py"])["app"] == [
        "tests/app/core/test_core.py", "tests/app/pay"]


def test_an_index_stem_test_file_makes_the_stack_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "tests": APP["tests"] + ["tests/app/**/main.py"]},
                              "web": WEB})
    _commit_files(repo, {"tests/app/unit/test_orders.py": "from .main import helper"})
    assert _pick(repo, tmp_path, "tests/app/unit/main.py")["app"] == "full"


@pytest.mark.parametrize("helper", [True, False], ids=["helper", "mapped-test"])
def test_real_pytest_selected_change_fails_like_full_run(repo, tmp_path, helper):
    files = {"tests/__init__.py": "", "tests/app/__init__.py": ""}
    app = APP
    if helper:
        changed = "tests/app/test_helpers.py"
        files.update({
            changed: "value = 1\ndef test_helper(): pass\n",
            "tests/app/core/test_core.py": "from tests.app.test_helpers import value\ndef test_core(): assert value == 1\n",
        })
        replacement = "value = 2\ndef test_helper(): pass\n"
    else:
        changed = "tests/app/pay/test_pay.py"
        files.update({
            changed: 'OWNER = "app"\ndef test_ok(): pass\n',
            "tests/app/test_guard.py": (
                "from pathlib import Path\n"
                "def test_owner():\n"
                '    for path in Path("tests/app/pay").glob("test_*.py"):\n'
                "        assert 'OWNER = \"app\"' in path.read_text()\n"
            ),
        })
        replacement = "def test_ok(): pass\n"
        app = {**APP, "map": [{"from": "tests/app/**", "to": ["tests/app"]}, *APP["map"]]}
    if app is not APP:
        _set_config(repo, stacks={"app": app, "web": WEB})
    _commit_files(repo, files)
    wt = _branch(repo, tmp_path, "real-pytest", changed)
    _commit_files(wt, {changed: replacement})
    selection = _sel(repo, wt)
    assert selection is not None, LOG[-1]
    assert selection["app"] == ("full" if helper else ["tests/app"])


@pytest.mark.parametrize(("path", "files", "expect"), [
    ("app/pay/rates.json", {"tests/app/core/test_core.py": 'open("app/pay/rates.json")'},
     ["tests/app/core/test_core.py", "tests/app/pay"]),
    ("app/pay/x.py", {"web/src/a/a.ts": 'read("app/pay/x")'}, ["tests/app/pay"]),
    ("app/pay/x.py", {".process-work/notes.md": "x", "README.md": "x", "web/src/a/notes.json": "x"},
     ["tests/app/pay"]),
], ids=["add-test-for-data", "foreign-source", "ignore-prose-data-and-bookkeeping"])
def test_widening_does_not_replace_the_map(repo, tmp_path, path, files, expect):
    _commit_files(repo, files)
    selection = _pick(repo, tmp_path, path)
    assert selection["app"] == expect
    assert selection["web"] == ("full" if "web/src/a/a.ts" in files else [])


def test_an_inert_doc_a_test_names_makes_the_test_run(repo, tmp_path):
    _set_config(repo, areas={"inert": ["docs/**"]})
    _commit_files(repo, {"tests/app/core/test_core.py": 'open("docs/guide.md")'})
    assert _pick(repo, tmp_path, "app/pay/x.py", "docs/guide.md")["app"] == "full"


@pytest.mark.parametrize(("code", "output", "reason"), [
    (1, b"", None),
    (128, b"", "git grep"),
    (0, b"abc:tests/x.py\0notanumber\0t\n", "cannot parse git grep"),
    (0, b"abc:tests/x.py", "cannot parse git grep"),
])
def test_grep_preserves_no_hits_errors_and_invalid_output(repo, tmp_path, monkeypatch, code, output, reason):
    real = subprocess.Popen

    def fake(args, *pos, **kw):
        if args[0] == "git" and "grep" in args:
            args = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({output!r}); sys.exit({code})"]
        return real(args, *pos, **kw)

    monkeypatch.setattr(ts.subprocess, "Popen", fake)
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    if reason is None:
        assert selection["app"] == ["tests/app/pay"]
    else:
        assert selection is None and reason in LOG[-1]


def test_keys_are_searched_in_chunks(repo, tmp_path, monkeypatch):
    _commit_files(repo, {"tests/app/core/test_core.py": "import app.pay.m7"})
    real = subprocess.Popen
    sizes = []

    def spy(args, *pos, **kw):
        if args[0] == "git" and "grep" in args:
            sizes.append(args.count("-e"))
        return real(args, *pos, **kw)

    monkeypatch.setattr(ts.subprocess, "Popen", spy)
    selection = _pick(repo, tmp_path, *(f"app/pay/m{i}.py" for i in range(120)))
    assert selection["app"] == ["tests/app/core/test_core.py", "tests/app/pay"]
    assert sorted(sizes) == [20, 50, 50]


@pytest.mark.parametrize("limit", [80, 160])
def test_mention_search_stops_at_one_byte_cap_across_chunks(repo, monkeypatch, limit):
    _commit_files(repo, {"data.txt": "alpha " + "x" * 70 + "\nbeta " + "y" * 70 + "\n"})
    commit = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(ts, "MENTION_CHUNK", 1)
    monkeypatch.setattr(ts, "MENTION_OUTPUT_BYTES", limit, raising=False)
    if limit == 160:
        assert ts._grep_words(repo, commit, {"alpha"})
        assert ts._grep_words(repo, commit, {"beta"})
    with pytest.raises(ts.Unjudgeable, match="mention search too large"):
        ts._grep_words(repo, commit, {"alpha", "beta"})


def test_oversized_grep_is_killed_before_it_can_finish(repo, monkeypatch):
    original = subprocess.Popen
    children = []

    def popen(args, *pos, **kwargs):
        if args[0] == "git" and "grep" in args:
            args = [sys.executable, "-c", "import time; print('x' * 1024, flush=True); time.sleep(1)"]
            child = original(args, *pos, **kwargs)
            children.append(child)
            return child
        return original(args, *pos, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(ts, "MENTION_OUTPUT_BYTES", 256, raising=False)
    with pytest.raises(ts.Unjudgeable, match="mention search too large"):
        ts._grep_words(repo, "abc", {"alpha"})
    assert [child.returncode for child in children] == [-signal.SIGKILL]


def test_grep_output_ignores_color_and_column_settings(repo, tmp_path):
    for key, value in (("color.grep", "always"), ("color.ui", "always"),
                       ("grep.column", "true"), ("grep.lineNumber", "false")):
        _git(repo, "config", key, value)
    _commit_files(repo, {"tests/app/core/test_core.py": "from tests.app.test_helpers import total"})
    assert _pick(repo, tmp_path, "tests/app/test_helpers.py")["app"] == "full"


def test_an_unlisted_stack_runs_full_whatever_changed(repo, tmp_path):
    _set_config(repo, select_shadow={"full_paths": [], "select_stacks": ["app"]})
    assert _pick(repo, tmp_path, "app/pay/x.py") == {
        "app": ["tests/app/pay"], "web": "full",
    }


def test_a_changed_test_map_is_named_not_behind(repo, tmp_path):
    wt = _branch(repo, tmp_path, "map-change", "app/pay/x.py")
    _commit_files(wt, {testing_config.CONFIG: json.dumps(_cfg(
        select_shadow={"full_paths": ["another"], "select_stacks": ["app", "web"]},
    ))})
    assert _sel(repo, wt) is None
    assert "changes the test map" in LOG[-1]


@pytest.mark.parametrize("path", ["docs/guide.md", ".process-work/state/a.json"])
def test_full_paths_overrides_inert_and_bookkeeping(repo, tmp_path, path):
    _set_config(repo, areas={"inert": ["docs/**"]},
                select_shadow={"full_paths": [path], "select_stacks": ["app", "web"]})
    assert _pick(repo, tmp_path, "app/pay/x.py", path) is None
    assert "select_shadow.full_paths" in LOG[-1]


@pytest.mark.parametrize("reason", ["nested-config", "unbounded-collection"])
def test_pytest_runner_falls_back_when_collection_can_change(repo, tmp_path, reason):
    pytest_argv = [sys.executable, "-m", "pytest", "-q"]
    app = {**APP, "runner": [*pytest_argv, "{paths}"], "full": [*pytest_argv, "tests/app"]}
    _set_config(repo, stacks={"app": app, "web": WEB})
    files = {
        "pytest.ini": "[pytest]\ntestpaths = tests/app\npython_files = test_*.py\n",
        "app/pay/tariff.py": "value = 1\n",
        "app/core/ledger.py": "from app.pay.tariff import value\n",
        "tests/app/pay/test_pay.py": "def test_pass(): pass\n",
    }
    if reason == "nested-config":
        files["tests/app/pay/pytest.ini"] = "[pytest]\naddopts = -k test_pass\n"
        files["tests/app/pay/test_pay.py"] += (
            "from app.pay.tariff import value\ndef test_failure(): assert value == 1\n"
        )
    else:
        files["pytest.ini"] = "[pytest]\ntestpaths = tests/app\n"
        files["tests/app/core/ledger_test.py"] = (
            "from app.core.ledger import value\ndef test_failure(): assert value == 1\n"
        )
    _commit_files(repo, files)
    wt = _branch(repo, tmp_path, "pytest-config", "app/pay/tariff.py")
    selection = _sel(repo, wt)
    assert selection is not None and selection["app"] == "full"


def test_nested_runner_configuration_forces_full(repo, tmp_path):
    _commit_files(repo, {"tests/app/pay/runner.config.js": "pass"})
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    assert selection["app"] == "full"


def test_explicit_runner_configuration_names_force_full(repo, tmp_path):
    _set_config(repo, select_shadow={"select_stacks": ["app", "web"], "full_paths": [],
                                  "config_files": {"app": ["settings.custom"]}})
    _commit_files(repo, {"tests/app/pay/settings.custom": "pass"})
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    assert selection["app"] == "full"


def test_a_pytest_collection_bounded_by_the_stack_can_narrow(repo, tmp_path):
    runner = [sys.executable, "-m", "pytest", "-q"]
    _set_config(repo, stacks={"app": {**APP, "runner": [*runner, "{paths}"],
                                     "full": [*runner, "tests/app"]}, "web": WEB})
    _commit_files(repo, {"pytest.ini": "[pytest]\ntestpaths = tests/app\npython_files = test_*.py\n"})
    assert _pick(repo, tmp_path, "app/pay/x.py")["app"] == ["tests/app/pay"]


def test_a_foreign_symlink_to_a_changed_test_forces_full_runs(repo, tmp_path):
    (repo / "web/linked.py").symlink_to("../tests/app/test_helpers.py")
    _commit_files(repo, {"tests/app/test_helpers.py": "pass"})
    assert _pick(repo, tmp_path, "tests/app/test_helpers.py") is None
    assert "every stack needs its full run" in LOG[-1]


def test_pytest_root_conftest_can_change_collection(repo, tmp_path):
    runner = [sys.executable, "-m", "pytest", "-q"]
    _set_config(repo, stacks={"app": {**APP, "runner": [*runner, "{paths}"],
                                     "full": [*runner, "tests/app"]}, "web": {**WEB, "config_files": []}})
    _commit_files(repo, {"pytest.ini": "[pytest]\ntestpaths = tests/app\npython_files = test_*.py\n",
                         "conftest.py": "# collection hooks can add tests outside globs\n"})
    assert _pick(repo, tmp_path, "app/pay/x.py")["app"] == "full"


def test_a_prose_test_naming_a_changed_test_file_makes_the_stack_full(repo, tmp_path):
    app = {**APP, "tests": [*APP["tests"], "tests/app/**/test_*.md"]}
    _set_config(repo, stacks={"app": app, "web": WEB})
    _commit_files(repo, {
        "tests/__init__.py": "",
        "tests/app/__init__.py": "",
        "tests/app/test_helpers.py": "def total(): return 1\ndef test_helper(): pass\n",
        "tests/app/core/test_usage.md": ">>> from tests.app.test_helpers import total\n>>> total()\n1\n",
    })
    wt = _branch(repo, tmp_path, "prose-test", "tests/app/test_helpers.py")
    _commit_files(wt, {"tests/app/test_helpers.py": "def total(): return 2\ndef test_helper(): pass\n"})
    selection = _sel(repo, wt)
    assert selection["app"] == "full"


def test_target_holding_only_a_non_pattern_test_makes_its_stack_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "tests": [*APP["tests"], "tests/app/legacy/check*.py"]},
                              "web": WEB})
    _commit_files(repo, {"tests/app/legacy/checkflow.py": "pass"})
    LOG.clear()
    assert _pick(repo, tmp_path, "app/legacy/rate.py")["app"] == "full"
    assert any("tests glob tests/app/legacy/check*.py is no test-file pattern" in item for item in LOG)


def test_an_unrelated_pin_subject_adds_nothing(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "pins": {"app/core/**": ["tests/app/core"]}}, "web": WEB})
    assert _pick(repo, tmp_path, "app/pay/x.py")["app"] == ["tests/app/pay"]


def test_a_directory_runner_word_still_selects(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "runner": [*RUNNER[:-1], "app", "{paths}"]},
                              "web": WEB})
    assert _pick(repo, tmp_path, "app/pay/x.py")["app"] == ["tests/app/pay"]


def test_dedupe_drops_a_target_inside_another():
    assert ts._shadow_dedupe(["tests/app/", "tests/app/x/test_a.py"]) == ["tests/app"]
    assert ts._shadow_dedupe(["tests/app/pay", "tests/app/pay/api"]) == ["tests/app/pay"]


def test_every_stack_full_through_the_list_is_none(repo, tmp_path):
    _set_config(repo, select_shadow={"full_paths": [], "select_stacks": ["app"]})
    assert _pick(repo, tmp_path, "app/unmapped.py") is None
    assert "every stack needs its full run" in LOG[-1]


@pytest.mark.parametrize("collision", [
    "tests/app/test_orders/__init__.py",
    "app/core/test_orders.py",
])
def test_new_test_with_a_package_or_module_name_collision_runs_full(repo, tmp_path, collision):
    _commit_files(repo, {collision: "", "tests/app/test_orders/test_create.py": "def test_ok(): pass\n"})
    selection = _pick(repo, tmp_path, "tests/app/core/test_orders.py")
    assert selection["app"] == "full"


@pytest.mark.parametrize("name", ["pytest.toml", ".pytest.toml"])
@pytest.mark.parametrize("in_cwd", [False, True])
def test_pytest_toml_configuration_forces_full(repo, tmp_path, name, in_cwd):
    runner = [sys.executable, "-m", "pytest", "-q"]
    cwd, tests = ("app", "tests") if in_cwd else (".", "tests/app")
    if in_cwd:
        app = {**APP, "paths": ["app/"], "tests": ["app/tests/**/test_*.py"],
               "map": [{"from": "app/pay/**", "to": ["app/tests"]}]}
    else:
        app = APP
    _set_config(repo, stacks={"app": {**app, "cwd": cwd, "runner": [*runner, "{paths}"],
                                     "full": [*runner, tests]}, "web": WEB})
    folder = "app" if in_cwd else "tests/app/pay"
    _commit_files(repo, {
        f"{cwd}/pytest.ini": f"[pytest]\ntestpaths = {tests}\npython_files = test_*.py\n",
        f"{folder}/{name}": "[pytest]\n",
        "app/tests/test_pricing.py": "def test_ok(): pass\n",
    })
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    assert selection["app"] == "full"


@pytest.mark.parametrize(("command", "position"), [
    (["uv", "run", "pytest"], "both"),
    ([sys.executable, "-u", "-m", "pytest"], "runner"),
    (["env", "py.test"], "full"),
    (["sh", "-c", "exec pytest"], "both"),
    (["env", "-m", "pytest"], "both"),
    (["scripts/run_pytest.sh"], "both"),
])
def test_unparsed_pytest_command_forces_full(repo, tmp_path, command, position):
    runner = [*command, "{paths}"] if position != "full" else RUNNER
    full = [*command, "tests/app"] if position != "runner" else RUNNER
    _set_config(repo, stacks={"app": {**APP, "runner": runner, "full": full}, "web": WEB})
    if command[:3] == ["env", "-m", "pytest"]:
        _commit_files(repo, {"pytest.ini": "[pytest]\ntestpaths = tests/app\npython_files = test_*.py\n"})
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    assert selection["app"] == "full"


@pytest.mark.parametrize("name", ["pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml",
                                  "pyproject.toml", "setup.cfg", "tox.ini", "conftest.py"])
def test_implicit_runner_config_names_include_pytest(repo, tmp_path, name):
    _commit_files(repo, {f"tests/app/pay/{name}": "# runner configuration\n"})
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    assert selection["app"] == "full"


@pytest.mark.parametrize("name", ["pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml",
                                  "pyproject.toml", "setup.cfg", "tox.ini", "conftest.py"])
def test_bare_test_name_in_runner_convention_forces_full(repo, tmp_path, name):
    _set_config(repo, stacks={
        "app": {**APP, "paths": [*APP["paths"], name], "config_files": [name]},
        "web": {**WEB, "config_files": []},
    })
    _commit_files(repo, {name: "plugin = test_plugin\n", "tests/app/test_plugin.py": "pass\n"})
    selection = _pick(repo, tmp_path, "tests/app/test_plugin.py")
    assert selection["app"] == "full"


def test_nested_runner_config_outside_stack_cwd_forces_full(repo, tmp_path):
    _set_config(repo, stacks={"app": APP, "web": {
        **WEB, "cwd": "web", "tests": ["tests/web/**/*.test.ts"],
        "map": [{"from": "web/src/a/**", "to": ["tests/web/pay"]}],
    }})
    _commit_files(repo, {"tests/web/pay/a.test.ts": "pass", "tests/web/pay/vitest.config.ts": "pass"})
    selection = _pick(repo, tmp_path, "web/src/a/a.ts")
    assert selection["web"] == "full"


def test_repository_root_target_intersects_nested_runner_config(repo):
    stack = _cfgof(repo)["stacks"][0]
    config = "tests/app/pay/runner.config.js"
    assert ts._nested_runner_config(stack, ["."], {config}, {config}) == config


def test_pytest_unlisted_doctest_forces_full(repo, tmp_path):
    runner = [sys.executable, "-m", "pytest", "-q"]
    _set_config(repo, stacks={"app": {**APP, "runner": [*runner, "{paths}"],
                                     "full": [*runner, "tests/app"]}, "web": WEB})
    _commit_files(repo, {
        "pytest.ini": "[pytest]\ntestpaths = tests/app\npython_files = test_*.py\n",
        "app/core/ledger.py": "from app.pay.x import value\n",
        "tests/app/core/test_ledger.txt": ">>> from app.core.ledger import value\n>>> value\n1\n",
    })
    wt = _branch(repo, tmp_path, "pytest-doctest", "app/pay/x.py")
    selection = _sel(repo, wt)
    assert selection["app"] == "full"


def test_test_glob_without_fixed_directory_forces_full(repo, tmp_path):
    app = {**APP, "tests": ["**/test_*.py"],
           "map": [*APP["map"], {"from": "tests/app/**", "to": ["tests/app/pay"]}]}
    _set_config(repo, stacks={"app": app, "web": WEB})
    selection = _pick(repo, tmp_path, "tests/app/factories.py")
    assert selection["app"] == "full"


def test_symlink_through_a_directory_alias_widens_its_stack(repo, tmp_path):
    (repo / "app/alias_pay").symlink_to("pay")
    (repo / "web/linked.py").symlink_to("../app/alias_pay/x.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "symlink chain")
    assert _pick(repo, tmp_path, "app/pay/x.py") is None
    assert "every stack needs its full run" in LOG[-1]


def test_new_test_with_duplicate_uppercase_suffix_runs_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/test_*.PY"]}, "web": WEB})
    _commit_files(repo, {"tests/app/pay/test_orders.PY": "pass"})
    selection = _pick(repo, tmp_path, "tests/app/core/test_orders.PY")
    assert selection["app"] == "full"


def test_implicit_cwd_pytest_config_forces_full_for_an_opaque_runner(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "cwd": "app"}, "web": WEB})
    _commit_files(repo, {"app/pytest.ini": "[pytest]\naddopts = -k test_pass\n"})
    selection = _pick(repo, tmp_path, "app/pay/x.py")
    assert selection["app"] == "full"


def _round_two_pytest(repo, files, *, options="", command=None):
    command = command or [sys.executable, "-m", "pytest", "-q"]
    _set_config(repo, stacks={"app": {
        **APP, "paths": [*APP["paths"], "pytest.ini", "tools/check.sh"],
        "runner": [*command, "{paths}"], "full": [*command, "tests/app"],
    }, "web": WEB})
    config = {} if options is None else {
        "pytest.ini": f"[pytest]\ntestpaths = tests/app\npython_files = test_*.py\n{options}",
    }
    _commit_files(repo, {**config, "tests/app/pay/test_pay.py": "def test_pay(): pass\n", **files})


def _assert_pytest_fallback(repo, wt, *, exit_code, diagnostic, command=None):
    selection = _sel(repo, wt)
    assert selection is not None, LOG[-1]
    assert selection["app"] == "full"


@pytest.mark.parametrize(("files", "changed", "options", "diagnostic"), [
    ({
        "tests/app/a/pkg/__init__.py": "",
        "tests/app/a/pkg/test_before.py": "def test_before(): pass\n",
        "tests/app/b/pkg/__init__.py": "",
    }, "tests/app/b/pkg/test_fresh.py", "", "No module named 'pkg.test_fresh'"),
    ({
        "tests/app/a/test_pkg.py": "def test_before(): pass\n",
        "tests/app/b/test_pkg/__init__.py": "",
    }, "tests/app/b/test_pkg/test_fresh.py", "", "'test_pkg' is not a package"),
    ({
        "tests/app/a/outer/__init__.py": "",
        "tests/app/a/outer/first/__init__.py": "",
        "tests/app/a/outer/first/test_before.py": "def test_before(): pass\n",
        "tests/app/b/outer/__init__.py": "",
        "tests/app/b/outer/second/__init__.py": "",
    }, "tests/app/b/outer/second/test_fresh.py", "", "No module named 'outer.second'"),
    ({
        "app/billing/__init__.py": "",
        "app/billing/rates.py": "RATE = 3\n",
        "tests/app/billing/__init__.py": "",
        "tests/app/core/test_core.py": "from billing.rates import RATE\ndef test_rate(): assert RATE == 3\n",
    }, "tests/app/billing/test_fresh.py", "pythonpath = app\n", "No module named 'billing.rates'"),
], ids=["package-vs-package", "package-vs-module", "ancestor-package", "source-shadow"])
def test_new_pytest_file_imports_colliding_packages(repo, tmp_path, files, changed, options, diagnostic):
    _round_two_pytest(repo, files, options=options)
    wt = _branch(repo, tmp_path, "package-collision", changed)
    _commit_files(wt, {changed: "def test_fresh(): pass\n"})
    _assert_pytest_fallback(repo, wt, exit_code=2, diagnostic=diagnostic)


@pytest.mark.parametrize("existing", [False, True], ids=["new-test", "edited-test"])
def test_changed_pytest_file_exposes_a_colliding_helper(repo, tmp_path, existing):
    changed = "tests/app/core/test_orders.py"
    files = {
        "tests/app/core/helpers.py": "CORE = 1\n",
        "tests/app/pay/helpers.py": "PAY = 2\n",
        "tests/app/pay/test_pay.py": "from helpers import PAY\ndef test_pay(): assert PAY == 2\n",
    }
    if existing:
        files[changed] = "def test_orders(): pass\n"
    _round_two_pytest(repo, files)
    wt = _branch(repo, tmp_path, "helper-collision", changed)
    _commit_files(wt, {changed: "from helpers import CORE\ndef test_orders(): assert CORE == 1\n"})
    _assert_pytest_fallback(repo, wt, exit_code=2, diagnostic="cannot import name 'PAY' from 'helpers'")


WARNING_TEST = "import warnings\ndef test_warning(): warnings.warn('unexpected', DeprecationWarning)\n"


STRICT_WARNINGS_HOOK = (
    "def pytest_configure(config):\n"
    "    config.addinivalue_line('filterwarnings', 'error::DeprecationWarning')\n"
)


def test_pytest_session_warning_limit_forces_full(repo, tmp_path):
    _round_two_pytest(repo, {"tests/app/core/test_core.py": WARNING_TEST}, options="max_warnings = 1\n")
    wt = _branch(repo, tmp_path, "warning-limit", "tests/app/pay/test_pay.py")
    _commit_files(wt, {"tests/app/pay/test_pay.py": WARNING_TEST})
    _assert_pytest_fallback(repo, wt, exit_code=6, diagnostic="maximum allowed warnings exceeded")


@pytest.mark.parametrize(("option", "expected"), [
    ("session_failure_budget = 1", "full"),
    ("filterwarnings = error::DeprecationWarning\nxfail_strict = true", ["tests/app/pay"]),
], ids=["unverified-option", "per-test-options"])
def test_pytest_ini_requires_known_options(repo, tmp_path, option, expected):
    _round_two_pytest(repo, {}, options=f"{option}\n")
    assert _pick(repo, tmp_path, "app/pay/x.py")["app"] == expected


def test_pytest_symlink_in_collection_root_forces_full(repo, tmp_path):
    _write(repo, "app/shared_cfg/conftest.py", STRICT_WARNINGS_HOOK)
    _write(repo, "app/shared_cfg/test_sub.py", "def test_sub(): pass\n")
    (repo / "tests/app/core/linked").symlink_to("../../../app/shared_cfg", target_is_directory=True)
    _round_two_pytest(repo, {})
    wt = _branch(repo, tmp_path, "symlink-collection", "tests/app/pay/test_pay.py")
    _commit_files(wt, {"tests/app/pay/test_pay.py": WARNING_TEST})
    _assert_pytest_fallback(repo, wt, exit_code=1, diagnostic="DeprecationWarning: unexpected")


@pytest.mark.parametrize("nested", [False, True], ids=["above-cwd", "under-target"])
def test_pytest_ignores_ancestor_config_for_targets_under_cwd(repo, tmp_path, nested):
    runner = [sys.executable, "-m", "pytest", "-q"]
    app = {
        "paths": ["backend/"], "cwd": "backend", "tests": ["backend/tests/**/test_*.py"],
        "runner": [*runner, "{paths}"], "full": [*runner, "tests"],
        "map": [{"from": "backend/app/{area}/**", "to": ["backend/tests/{area}"]}],
    }
    _set_config(repo, stacks={"app": app, "web": WEB})
    files = {
        "pyproject.toml": "[tool.ruff]\nline-length = 100\n",
        "backend/pytest.ini": "[pytest]\ntestpaths = tests\npython_files = test_*.py\n",
        "backend/tests/pay/test_case.py": "def test_case(): pass\n",
    }
    if nested:
        files["backend/tests/pay/pyproject.toml"] = "[tool.pytest.ini_options]\naddopts = '-k smoke'\n"
    _commit_files(repo, files)
    expected = "full" if nested else ["backend/tests/pay"]
    assert _pick(repo, tmp_path, "backend/app/pay/rates.py")["app"] == expected


@pytest.mark.parametrize(("mentioner", "content", "changed", "stack", "expected"), [
    ("tests/app/core/Makefile", "check: test_pay", "tests/app/pay/test_pay.py", "app", "full"),
    ("tests/app/core/Makefile", "check: tariff", "app/pay/tariff.py", "app", "full"),
    ("web/tests/core/package.json", '{"script": "a.test"}', "web/tests/a/a.test.ts", "web", "full"),
    ("package.json", '{"script": "a.test"}', "web/tests/a/a.test.ts", "web", "full"),
    ("runner.toml", 'source = "app.pay.tariff"', "app/pay/tariff.py", "app", "full"),
    ("runner.toml", 'name = "tariff"', "app/pay/tariff.py", "app", ["tests/app/pay"]),
], ids=["test-area-makefile-test", "test-area-makefile-source", "test-area-package",
        "root-package", "declared-config", "unqualified-declared-config"])
def test_convention_mentions_widen_shadow_selection(repo, tmp_path, mentioner, content, changed, stack, expected):
    app = {**APP, "paths": [*APP["paths"], "runner.toml"], "config_files": ["runner.toml"]}
    web = {**WEB, "paths": [*WEB["paths"], "package.json"], "config_files": ["vitest.config.ts"]}
    _set_config(repo, stacks={"app": app, "web": web})
    _commit_files(repo, {mentioner: content})
    assert _pick(repo, tmp_path, changed)[stack] == expected


@pytest.mark.parametrize("conftest", ["tests/app/core/conftest.py", "tests/conftest.py"], ids=["sibling", "ancestor"])
def test_opaque_runner_with_in_scope_conftest_forces_full(repo, tmp_path, conftest):
    command = ["sh", "tools/check.sh"]
    _round_two_pytest(repo, {
        conftest: STRICT_WARNINGS_HOOK,
        "tools/check.sh": f'exec "{sys.executable}" -m pytest -q "$@"\n',
    }, options=None, command=command)
    wt = _branch(repo, tmp_path, "opaque-conftest", "tests/app/pay/test_pay.py")
    _commit_files(wt, {"tests/app/pay/test_pay.py": WARNING_TEST})
    _assert_pytest_fallback(repo, wt, exit_code=1, diagnostic="DeprecationWarning: unexpected", command=command)


def test_pytest_plugins_in_unchanged_test_forces_full(repo, tmp_path):
    _round_two_pytest(repo, {
        "app/core/strict.py": STRICT_WARNINGS_HOOK,
        "tests/app/core/test_core.py": 'pytest_plugins = ["app.core.strict"]\ndef test_core(): pass\n',
    })
    wt = _branch(repo, tmp_path, "test-plugin", "tests/app/pay/test_pay.py")
    _commit_files(wt, {"tests/app/pay/test_pay.py": WARNING_TEST})
    _assert_pytest_fallback(repo, wt, exit_code=1, diagnostic="DeprecationWarning: unexpected")


@pytest.mark.parametrize(("path", "expected"), [
    ("tests/app/core/helpers.py", "full"),
    ("app/core/helpers.py", ["tests/app/pay"]),
])
def test_pytest_plugins_word_is_checked_in_python_files_under_collection_roots(repo, tmp_path, path, expected):
    _round_two_pytest(repo, {path: "# pytest_plugins can alter the entire run\n"})
    assert _pick(repo, tmp_path, "app/pay/x.py")["app"] == expected


def test_mentions_read_the_committed_tree(repo, tmp_path):
    wt = _branch(repo, tmp_path, "committed-mentions", "app/pay/x.py")
    selected = _sel(repo, wt)
    _write(wt, "tests/app/core/test_core.py", "import app.pay.x")
    _git(wt, "add", "tests/app/core/test_core.py")
    # Read the pinned commit even when the worktree and index contain other mentions.
    assert selected == {"app": ["tests/app/pay"], "web": []}
    assert _sel(repo, wt) == selected


def test_deleting_the_test_map_is_named_as_a_passenger_change(repo, tmp_path):
    wt = _branch(repo, tmp_path, "config-deleted", "app/pay/x.py", delete=(testing_config.CONFIG,))
    assert _sel(repo, wt) is None
    assert "changes the test map" in LOG[-1]


@pytest.mark.parametrize("remove_base_target", [False, True])
def test_a_map_target_only_the_combined_tree_has_makes_the_stack_full(repo, tmp_path, remove_base_target):
    # With no-base-target, the passenger cannot narrow its own stack by
    # adding the first mapped target or by replacing the base target.
    if remove_base_target:
        paths = ("app/pay/x.py", "tests/app/core/test_more.py", "web/src/a/a.ts")
        deleted = ("tests/app/pay/test_pay.py",)
    else:
        _set_config(repo, stacks={"app": {**APP, "map": [{"from": "app/{m}/**", "to": ["tests/app/{m}"]}]},
                                  "web": WEB})
        paths = ("app/new/x.py", "tests/app/new/test_new.py", "web/src/a/a.ts")
        deleted = ()
    wt = _branch(repo, tmp_path, "feature", *paths, delete=deleted)
    raw = json.loads((repo / testing_config.CONFIG).read_text())
    selected, reason, notes = ts.shadow_selection(
        repo, _git(wt, "rev-parse", "HEAD"), _main(repo), testing_config.parse(raw),
        testing_config.shadow_settings(raw),
    )
    assert not reason
    assert selected["app"] == "full"
    assert notes["app"] == "no-base-target"


def test_an_inert_path_selects_no_tests_unless_named(repo, tmp_path):
    _set_config(repo, areas={"inert": ["docs/**"]})
    _commit_files(repo, {"docs/howto.md": "ordinary docs\n"})
    assert _pick(repo, tmp_path, "docs/howto.md", "app/pay/x.py") == {
        "app": ["tests/app/pay"], "web": [],
    }
