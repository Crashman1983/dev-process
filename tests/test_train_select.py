"""v2.120 S (#378): the train runs only the tests the combined diff reaches, under a fresh
green full run of the same suite (`train_select`, `nightly`, `record_full_run`, `exec`)."""
import base64
import importlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
SEL = PROC / "test_select.py"
sys.path.insert(0, str(PROC))
ts = importlib.import_module("test_select")
certificate = importlib.import_module("certificate")
testing_config = importlib.import_module("testing_config")


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def _write(root, rel, text="x = 1\n"):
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
            "train_select": {"full_paths": ["Makefile.full"]}}
    data.update(more)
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
    monkeypatch.setenv("SEL_RED", str(tmp_path / "RED"))
    monkeypatch.delenv(certificate.SELECT_ENV, raising=False)
    monkeypatch.setenv("PROCESS_LANE_HERE", "1")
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
        _write(wt, rel, json.dumps(_cfg()) + "\n" if rel.endswith(".json") else "x = 2\n")
    for rel in delete:
        _git(wt, "rm", "-q", rel)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", name)
    return wt


def _nightly(root, *args):
    return ts.nightly(root, _cfgof(root), ref=None, status=False) if not args else None


def _main(root):
    return _git(root, "rev-parse", "main")


def _red(root, on=True):
    path = Path(os.environ["SEL_RED"])
    if on:
        path.write_text("x")
    elif path.exists():
        path.unlink()


def _sel(root, wt):
    return ts.train_selection(root, wt, _main(root), _cfgof(wt), log=lambda m: LOG.append(m))


LOG: list[str] = []


# --- T1: the config key -------------------------------------------------------------------------

def test_absent_key_keeps_the_parsed_dict():
    data = {"merge_suite": "make t", "stacks": {"app": APP}}
    parsed = testing_config.parse(data)
    assert "train_select" not in parsed


def test_parsed_with_defaults():
    parsed = testing_config.parse(_cfg(train_select={"full_paths": []}))
    assert parsed["train_select"] == {"max_age_hours": 26.0, "full_paths": []}
    assert testing_config.SELECTION_KEYS == ("train_select",)


@pytest.mark.parametrize("bad", [
    {"merge_suite": None}, {"stacks": {}},
    {"train_select": {}}, {"train_select": {"full_paths": "x"}}, {"train_select": {"full_paths": [""]}},
    *({"train_select": {"full_paths": [], "max_age_hours": v}} for v in (0, -1, 169, True, "26", None, float("nan"), float("inf"))),
    {"train_select": {"full_paths": [], "other": 1}}, {"train_select": []},
])
def test_rejects(bad):
    data = _cfg()
    data.update(bad)
    data = {k: v for k, v in data.items() if v is not None or k != "merge_suite"}
    with pytest.raises(testing_config.ConfigError, match="train_select"):
        testing_config.parse(data)


@pytest.mark.parametrize("age", [1, 168, 26.5])
def test_max_age_bounds_accepted(age):
    assert testing_config.parse(_cfg(train_select={"full_paths": [], "max_age_hours": age}))[
        "train_select"]["max_age_hours"] == float(age)


# --- T2: the evidence ----------------------------------------------------------------------------

def test_selection_evidence_is_canonical():
    a = certificate.selection_evidence("S", {"web": ["b", "a", "a"], "app": "full"}, {"p": 1})
    b = certificate.selection_evidence("S", {"app": "full", "web": ["a", "b"]}, {"p": 1})
    assert a == b and a.startswith("S\nselect=")
    assert certificate.selection_evidence("S", {"app": []}, 1) != certificate.selection_evidence("S", {"app": "full"}, 1)
    assert certificate.selection_evidence(None, {"app": []}, 1) is None
    assert certificate.selection_evidence("S", {"app": []}, 1) != certificate.selection_evidence("S", {"app": []}, 2)
    with pytest.raises(ValueError):
        certificate.selection_evidence("S", {"app": "fulll"}, 1)


def test_split_scope_round_trips():
    assert certificate.split_scope("make t") == ("make t", None)
    assert certificate.split_scope("make t\nscope=b a\nlanes=vm@h:1") == ("make t\nlanes=vm@h:1", frozenset({"a", "b"}))
    assert certificate.split_scope("make t\nscope=a\nselect=f") == ("make t\nselect=f", frozenset({"a"}))


def test_select_certificate_never_satisfies_a_full_lookup(repo):
    tree = certificate.evidence_tree(repo)
    ok, _ = certificate.write(repo, "merge", certificate.selection_evidence("S", {"app": []}, 1),
                              before_tree=tree, writer="t")
    assert ok and certificate.find(repo, ("merge",), {"merge": "S"}) is None


# --- T3: train_selection --------------------------------------------------------------------------

def _green_nightly(root):
    _red(root, False)
    assert _nightly(root) == 0
    assert ts.read_record(root)["result"] == "green"


def test_without_the_key_returns_none_and_logs_nothing(repo, tmp_path):
    cfg = {k: v for k, v in _cfgof(repo).items() if k != "train_select"}
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    logs = []
    assert ts.train_selection(repo, wt, _main(repo), cfg, log=logs.append) is None and logs == []


def test_selects_the_mapped_tests_under_a_fresh_green_nightly(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    sel = _sel(repo, wt)
    assert sel is not None and sel.selected == {"app": ["tests/app/pay"], "web": []}
    data = ts.decode_selection(sel.env[certificate.SELECT_ENV])
    assert data["tree"] == certificate.evidence_tree(wt) and data["stacks"] == sel.selected
    assert sel.evidence == certificate.selection_evidence(ts.merge_certificate_evidence(wt, _cfgof(wt)),
                                                          sel.selected, sel.policy)


def test_no_record_or_red_is_none(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert _sel(repo, wt) is None and "no full run on record" in LOG[-1]
    _red(repo)
    assert _nightly(repo) == 1
    assert _sel(repo, wt) is None and "is red" in LOG[-1]


def test_stale_or_future_record_is_none(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    cfg = _cfgof(wt)
    rec = ts.read_record(repo)
    assert ts.nightly_problem(repo, cfg, wt=wt, base=_main(repo), now=rec["ended"] + 27 * 3600)
    assert "future" in ts.nightly_problem(repo, cfg, wt=wt, base=_main(repo), now=rec["ended"] - 600)


def test_another_suite_is_none(repo, tmp_path):
    _green_nightly(repo)
    _set_config(repo, merge_suite="true")
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert _sel(repo, wt) is None and "another suite" in LOG[-1]


@pytest.mark.parametrize("rel, says", [
    ("docs/process/testing.local.json", "test map"),
    ("scripts/process/x.py", "process gates"),
    ("Makefile.full", "full_paths"),
    ("Makefile", "in no stack"),
])
def test_cross_stack_triggers(repo, tmp_path, rel, says):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", rel)
    assert _sel(repo, wt) is None and says in LOG[-1], LOG[-1]


def test_a_path_in_two_stacks_is_none(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "paths": ["app/", "tests/app/", "shared/"]},
                              "web": {**WEB, "paths": ["web/", "shared/"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "shared/schema.json")
    assert _sel(repo, wt) is None and "more than one stack" in LOG[-1]


def test_selector_without_a_repo_file_word_is_none(repo, tmp_path):
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": ["sh", "-c", "echo web/tests/a"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert _sel(repo, wt) is None and "names no repository file" in LOG[-1]


def test_the_selector_script_itself_triggers(repo, tmp_path):
    _write(repo, "sel.py", "print('web/tests/a')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "sel.py", "app/pay/x.py")
    assert _sel(repo, wt) is None and "the selector of web" in LOG[-1]


def test_unmapped_path_full_despite_selector_answer(repo, tmp_path):
    _write(repo, "sel.py", "print('web/tests/a')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts", "web/vite.config.ts", "app/pay/x.py")
    sel = _sel(repo, wt)
    assert sel is not None and sel.selected["web"] == "full" and sel.selected["app"] == ["tests/app/pay"]
    assert not any("asking the selector of web" in m for m in LOG[-3:])  # never asked: full already


def test_selector_target_absent_makes_full_and_logs_before(repo, tmp_path):
    _write(repo, "sel.py", "print('not/a/path')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts", "app/pay/x.py")
    LOG.clear()
    sel = _sel(repo, wt)
    assert sel.selected["web"] == "full"
    assert any("asking the selector of web" in m for m in LOG)


def test_unmapped_stack_never_asks_its_failing_selector(repo, tmp_path):
    _write(repo, "sel.py", "raise SystemExit(1)\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/vite.config.ts", "app/pay/x.py")
    sel = _sel(repo, wt)
    assert sel is not None and sel.selected == {"app": ["tests/app/pay"], "web": "full"}


def test_selector_failure_is_none_not_raised(repo, tmp_path):
    _write(repo, "sel.py", "raise SystemExit(1)\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts")
    assert _sel(repo, wt) is None and "selector failed" in LOG[-1]


def test_unmapped_skip_reads_full_for_that_stack(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/vite.config.ts", "app/pay/x.py")
    assert _sel(repo, wt).selected == {"app": ["tests/app/pay"], "web": "full"}
    wt2 = _branch(repo, tmp_path, "g", "web/vite.config.ts")
    assert _sel(repo, wt2).selected == {"app": [], "web": "full"}  # a mix is a Selection (rule 6)


def test_every_stack_full_is_none(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/vite.config.ts", "app/unmapped.py")
    assert _sel(repo, wt) is None and "every stack" in LOG[-1]


def test_nonquiet_prose_in_a_stack_makes_it_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "map": [{"from": "app/{m}/*.py", "to": ["tests/app/{m}"]}]},
                              "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/prompts/system.md", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"


def test_deleted_tests_match_that_is_not_a_test_file_makes_stack_full(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts", delete=["tests/app/factories.py"])
    assert _sel(repo, wt).selected == {"app": "full", "web": ["web/tests/a"]}


def test_prefix_tests_glob_changed_helper_is_unmapped(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/"]}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "tests/app/factories.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"


def test_a_changed_test_file_is_its_own_target(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "tests/app/core/test_core.py")
    assert _sel(repo, wt).selected == {"app": ["tests/app/core/test_core.py"], "web": []}


def test_init_only_dir_holds_no_test(repo, tmp_path):
    """Refute r3/3: a map target holding only `__init__.py` is no tested target."""
    _write(repo, "tests/app/billing/__init__.py")
    _write(repo, "app/billing/z.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "billing")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/"]}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/billing/z.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"  # no test-file pattern: nothing holds a test


def test_missing_pin_makes_the_stack_full(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "pins": {"app/core/": ["tests/app/gone"]}}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/core/y.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"


def test_quiet_paths_do_not_trigger(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", ".process-work/note.md")
    assert _sel(repo, wt).selected == {"app": ["tests/app/pay"], "web": []}


def test_oversized_selection_is_none(repo, tmp_path, monkeypatch):
    _green_nightly(repo)
    monkeypatch.setattr(ts, "SELECT_MAX_BYTES", 10)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert _sel(repo, wt) is None and "bytes encoded" in LOG[-1]


def test_encoded_value_passes_the_lane_path_check(repo):
    lane = importlib.import_module("lane")
    value = ts.encode_selection("t" * 40, {"web": ["web/src/routes/users/[id]/+page.test.ts"]})
    assert lane._foreign_paths(repo, ["make", "t"], {}, {certificate.SELECT_ENV: value}) is None


def test_rebind_drops_targets_absent_on_the_tree(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "tests/app/pay/test_new.py")
    sel = _sel(repo, wt)
    assert "tests/app/pay" in sel.selected["app"]
    sel = ts.Selection({"app": ["tests/app/pay/test_new.py", "tests/app/core"], "web": "full"},
                       sel.env, sel.evidence, sel.policy, "r", sel.tree)
    back = sel.rebind(repo, _cfgof(repo))
    assert back.selected == {"app": ["tests/app/core"], "web": "full"}
    assert ts.decode_selection(back.env[certificate.SELECT_ENV])["tree"] == certificate.evidence_tree(repo)


def test_stale_checkout_map_is_none(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    cfg = {**_cfgof(wt), "train_select": {"max_age_hours": 26.0, "full_paths": ["other"]}}
    assert ts.train_selection(repo, wt, _main(repo), cfg, log=LOG.append) is None and "behind" in LOG[-1]


def test_uncommitted_map_is_none(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    cfg = _cfgof(wt)
    _git(wt, "rm", "-q", "--cached", "docs/process/testing.local.json")
    _git(wt, "commit", "-qm", "untrack")
    assert ts.train_selection(repo, wt, _main(repo), cfg, log=LOG.append) is None
    assert "not committed" in LOG[-1]


def test_same_tree_same_evidence_in_another_checkout(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    wt2 = tmp_path / "again"
    _git(repo, "worktree", "add", "-q", "--detach", str(wt2), "f")
    a, b = _sel(repo, wt), _sel(repo, wt2)
    assert a.evidence == b.evidence and a.env == b.env


# --- T4: exec --------------------------------------------------------------------------------------

CHILD = [sys.executable, "-c", "import sys, pathlib; pathlib.Path(sys.argv[1]).write_text(' '.join(sys.argv[2:]))"]


def _exec(root, out, *opts, cwd=None, value=None, cmd=None):
    env = {**os.environ}
    env.pop(certificate.SELECT_ENV, None)
    if value is not None:
        env[certificate.SELECT_ENV] = value
    argv = [sys.executable, str(SEL), "exec", *opts, "--", *(cmd or [*CHILD, str(out), "{paths}"])]
    return subprocess.run(argv, cwd=cwd or root, capture_output=True, text=True, env=env)


def test_unset_runs_all_words(repo, tmp_path):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "tests/")
    assert r.returncode == 0 and out.read_text() == "tests/", r.stderr
    r = _exec(repo, out, "--stack", "app")
    assert r.returncode == 0 and out.read_text() == ""


def test_selected_targets_are_relative_to_cwd(repo, tmp_path):
    out = tmp_path / "out"
    tree = certificate.evidence_tree(repo)
    value = ts.encode_selection(tree, {"app": ["tests/app/pay", "-odd/test_x.py"], "web": "full"})
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", cwd=repo / "app", value=value)
    assert r.returncode == 0 and out.read_text() == "../tests/app/pay ../-odd/test_x.py", r.stderr
    r = _exec(repo, out, "--stack", "app", value=ts.encode_selection(tree, {"app": ["-x"]}))
    assert out.read_text() == "./-x"


def test_empty_list_runs_nothing_and_exits_0(repo, tmp_path):
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"app": []})
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=value)
    assert r.returncode == 0 and not out.exists() and "skipped" in r.stdout


def test_full_or_missing_stack_runs_all(repo, tmp_path):
    out = tmp_path / "out"
    tree = certificate.evidence_tree(repo)
    for stacks in ({"app": "full"}, {"web": []}):
        r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=ts.encode_selection(tree, stacks))
        assert r.returncode == 0 and out.read_text() == "ALL"


@pytest.mark.parametrize("value", [
    '{"v":1,"tree":"x","stacks":{}}', "v1.%%%", "v1." + base64.urlsafe_b64encode(b'{"v":true,"tree":"t","stacks":{}}').decode(),
    "v1." + base64.urlsafe_b64encode(b'{"v":2,"tree":"t","stacks":{}}').decode(),
    "v1." + base64.urlsafe_b64encode(b'{"v":1,"tree":null,"stacks":{"app":["a"]}}').decode(),
])
def test_malformed_runs_all_and_warns(repo, tmp_path, value):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=value)
    assert r.returncode == 0 and out.read_text() == "ALL" and "warning" in r.stderr


@pytest.mark.parametrize("target", ["/etc/x", "../x"])
def test_a_target_leaving_the_checkout_runs_all(repo, tmp_path, target):
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"app": [target]})
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=value)
    assert out.read_text() == "ALL" and "warning" in r.stderr


def test_tree_mismatch_runs_all(repo, tmp_path):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "ALL", value=ts.encode_selection("0" * 40, {"app": ["a"]}))
    assert out.read_text() == "ALL" and "another tree" in r.stderr


def test_paths_placeholder_required_once(repo, tmp_path):
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", cmd=[*CHILD, str(out)])
    assert r.returncode == 2
    r = _exec(repo, out, "--stack", "app", cmd=[*CHILD, str(out), "{paths}", "{paths}"])
    assert r.returncode == 2 and not out.exists()


def test_empty_command_exits_2(repo, tmp_path):
    assert _exec(repo, tmp_path / "o", "--stack", "app", cmd=["{paths}"]).returncode == 2


def test_runs_without_a_config_file_and_splits_at_first_dashes(repo, tmp_path):
    _git(repo, "rm", "-q", "docs/process/testing.local.json")
    _git(repo, "commit", "-qm", "no config")
    out = tmp_path / "out"
    r = _exec(repo, out, "--stack", "app", "--all", "A", cmd=[*CHILD, str(out), "--", "{paths}"])
    assert r.returncode == 0 and out.read_text() == "-- A", r.stderr


def test_exit_code_passes_through(repo, tmp_path):
    r = _exec(repo, tmp_path / "o", "--stack", "app", cmd=[sys.executable, "-c", "raise SystemExit(3)", "{paths}"])
    assert r.returncode == 3


def test_escape_regex_option(repo, tmp_path):
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"web": ["web/src/users/[id]/page.test.ts"]})
    _exec(repo, out, "--stack", "web", "--escape", "regex", value=value)
    assert out.read_text() == r"web/src/users/\[id\]/page\.test\.ts"
    _exec(repo, out, "--stack", "web", value=value)
    assert out.read_text() == "web/src/users/[id]/page.test.ts"


# --- T5: nightly, the record, and the whole cycle --------------------------------------------------

def test_green_writes_record_and_merge_certificate(repo):
    _green_nightly(repo)
    rec = ts.read_record(repo)
    cert = certificate.find(repo, ("merge",), {"merge": rec["evidence"]})
    assert cert is not None and rec["ended"] == cert["time"] and rec["writer"] == ts.NIGHTLY_WRITER
    assert rec["baseline"] == {"result": "green", "head": _main(repo), "stages": None, "ended": rec["ended"]}


def test_runs_even_with_a_certificate(repo, tmp_path):
    _green_nightly(repo)
    marker = tmp_path / "ran"
    _set_config(repo, merge_suite=f'touch "{marker}"')
    _green_nightly(repo)
    marker.unlink()
    assert _nightly(repo) == 0 and marker.exists()


def test_first_nightly_goes_green_and_same_head_rerun_after_red(repo):
    _red(repo)
    assert _nightly(repo) == 1 and ts.read_record(repo)["result"] == "red"
    _green_nightly(repo)  # same head, after a null-stage red: not deadlocked on its own running record


@pytest.mark.parametrize("setup, says", [
    (lambda r: os.environ.__setitem__("GNUMAKEFLAGS", "-i"), "-i"),
    (lambda r: _write(r, "stray.txt"), ""),
])
def test_refuses_before_running(repo, tmp_path, setup, says, monkeypatch):
    monkeypatch.setenv("GNUMAKEFLAGS", "")
    marker = tmp_path / "ran"
    _set_config(repo, merge_suite=f'touch "{marker}"')
    setup(repo)
    assert _nightly(repo) == 2 and not marker.exists() and ts.read_record(repo) is None


def test_refuses_a_set_certificate_env_variable(repo, monkeypatch):
    _set_config(repo, certificate_env=["SKIP_SLOW"])
    monkeypatch.setenv("SKIP_SLOW", "1")
    assert _nightly(repo) == 2 and ts.read_record(repo) is None


def test_refuses_off_the_integration_tip_and_foreign_ref(repo, tmp_path):
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert ts.nightly(wt, _cfgof(wt), ref=None, status=False) == 2
    assert ts.nightly(repo, _cfgof(repo), ref="f", status=False) == 2
    assert ts.read_record(repo) is None


def test_nightly_without_config(repo):
    _git(repo, "rm", "-q", "docs/process/testing.local.json")
    _git(repo, "commit", "-qm", "no config")
    r = subprocess.run([sys.executable, str(SEL), "nightly"], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 2, r.stdout + r.stderr
    r = subprocess.run([sys.executable, str(SEL), "nightly", "--status"], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 1


def test_green_exit_without_certificate_records_unjudged(repo):
    _green_nightly(repo)
    _set_config(repo, merge_suite='echo x >> dirty.txt')
    assert _nightly(repo) == 2 and ts.read_record(repo)["result"] == "unjudged"


def test_busy_lane_records_unjudged(repo, monkeypatch):
    _green_nightly(repo)
    monkeypatch.setattr(ts, "run", lambda *a, **k: ts.EX_TEMPFAIL)
    assert _nightly(repo) == 75 and ts.read_record(repo)["result"] == "unjudged"


def test_running_record_before_the_suite(repo, tmp_path, monkeypatch):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")

    def boom(*a, **k):
        assert ts.read_record(repo)["result"] == "running"
        assert ts.train_selection(repo, wt, _main(repo), _cfgof(wt)) is None
        raise KeyboardInterrupt

    monkeypatch.setattr(ts, "run", boom)
    with pytest.raises(KeyboardInterrupt):
        _nightly(repo)
    assert ts.read_record(repo)["result"] == "unjudged"


def test_suite_never_sees_a_leaked_select_variable(repo, tmp_path, monkeypatch):
    seen = tmp_path / "env"
    _set_config(repo, merge_suite=f'echo "${{{certificate.SELECT_ENV}:-unset}}" > "{seen}"')
    monkeypatch.setenv(certificate.SELECT_ENV, "v1.leak")
    assert _nightly(repo) == 0 and seen.read_text().strip() == "unset"


def test_red_then_stale_ref_green_stays_off(repo, tmp_path):
    """Refute r3/1: red on H5, then a nightly on an older local ref H3 goes green: selection stays off."""
    h3 = _main(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "H5")
    h5 = _main(repo)
    _git(repo, "update-ref", "refs/remotes/origin/main", h5)
    _red(repo)
    assert ts.nightly(repo, _cfgof(repo), ref="origin/main", status=False) == 1
    _red(repo, False)
    _git(repo, "update-ref", "refs/heads/main", h3)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "reset", "-q", "--hard", h3)
    assert ts.nightly(repo, _cfgof(repo), ref="main", status=False) == 2
    rec = ts.read_record(repo)
    assert rec["result"] != "green" and rec["baseline"]["head"] == h5


def test_green_none_evidence_or_no_certificate_refused(repo):
    tree = certificate.evidence_tree(repo)
    assert ts.record_full_run(repo, tree, None, "green") is False
    assert ts.record_full_run(repo, tree, "never-certified", "green") is False
    assert ts.record_full_run(repo, tree, "S\nselect=x", "green") is False
    assert ts.read_record(repo) is None


def _certify_full(root, evidence):
    tree = certificate.evidence_tree(root)
    ok, _ = certificate.write(root, "merge", evidence, before_tree=tree, writer="t")
    assert ok
    return tree


def test_green_needs_stage_superset_for_a_train(repo):
    head = _main(repo)
    tree = _certify_full(repo, "S\nscope=x y")
    # a red of known stages (a red of unknown stages only a nightly clears: Neon 1)
    assert ts.record_full_run(repo, tree, "S\nscope=x y", "red", head=head) is True
    time.sleep(0.01)
    _certify_full(repo, "S\nscope=y")
    assert ts.record_full_run(repo, tree, "S\nscope=y", "green", head=head, writer="train") is False
    _certify_full(repo, "S\nscope=x y")  # certified after the reds (refute 4)
    assert ts.record_full_run(repo, tree, "S\nscope=x y", "green", head=head, writer="train") is True


def test_partial_stage_red_keeps_union(repo):
    head = _main(repo)
    tree = _certify_full(repo, "S\nscope=x y")
    assert ts.record_full_run(repo, tree, "S\nscope=x y", "green", head=head) is True
    ts.record_full_run(repo, tree, "S\nscope=x", "red", head=head)
    assert ts.read_record(repo)["stages"] == ["x", "y"]
    _certify_full(repo, "S\nscope=x")
    assert ts.record_full_run(repo, tree, "S\nscope=x", "green", head=head, writer="train") is False


def test_null_stage_red_is_cleared_by_a_train_only_without_merge_scope(repo):
    head = _main(repo)
    tree = certificate.evidence_tree(repo)
    ts.record_full_run(repo, tree, None, "red", head=head)
    time.sleep(0.01)
    _certify_full(repo, "S")
    assert ts.record_full_run(repo, tree, "S", "green", head=head, writer="train") is True
    ts.record_full_run(repo, tree, None, "red", head=head)
    _certify_full(repo, "S\nscope=x")
    assert ts.record_full_run(repo, tree, "S\nscope=x", "green", head=head, writer="train") is False


def test_nightly_stage_removed_on_newer_head(repo):
    head = _main(repo)
    tree = _certify_full(repo, "S\nscope=x y")
    ts.record_full_run(repo, tree, "S\nscope=x y", "green", head=head)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "drop y")
    new = _main(repo)
    _certify_full(repo, "S\nscope=x")
    assert ts.record_full_run(repo, tree, "S\nscope=x", "green", head=new, writer="train") is False
    assert ts.record_full_run(repo, tree, "S\nscope=x", "green", head=new) is True


def test_record_writes_are_serialized(repo):
    head = _main(repo)
    tree = certificate.evidence_tree(repo)
    import threading
    errors = []

    def w(v):
        try:
            ts.record_full_run(repo, tree, None, v, head=head)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=w, args=(v,)) for v in ("red", "unjudged") * 4]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and ts.read_record(repo)["result"] in ("red", "unjudged")


def test_train_red_switches_selection_off(repo, tmp_path):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert _sel(repo, wt) is not None
    assert ts.record_full_run(repo, certificate.evidence_tree(repo), None, "red", head=_main(repo), writer="train")
    assert _sel(repo, wt) is None


def test_status_exit_codes(repo):
    assert ts.nightly(repo, _cfgof(repo), ref=None, status=True) == 1
    _green_nightly(repo)
    assert ts.nightly(repo, _cfgof(repo), ref=None, status=True) == 0
    cfg = _cfgof(repo)
    cfg["merge_suite"] = "other"
    assert ts.nightly(repo, cfg, ref=None, status=True) == 1


def test_end_to_end_selection_cycle(repo, tmp_path):
    """nightly green → train selects → nightly red → train runs full → full green train → selects."""
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f1", "app/pay/x.py")
    assert _sel(repo, wt) is not None
    _red(repo)
    assert _nightly(repo) == 1
    assert _sel(repo, wt) is None
    # the fix lands through a full train: merge it, run the full suite, certify, record
    _red(repo, False)
    _git(repo, "merge", "-q", "--ff-only", "f1")
    out: list[str] = []
    assert ts.run(repo, _cfgof(repo), set(), "merge", certify=True, lookup=False, certified=out) == 0 and out
    assert ts.record_full_run(repo, certificate.evidence_tree(repo), out[-1], "green",
                              head=_main(repo), writer="train") is True
    wt2 = _branch(repo, tmp_path, "f2", "app/core/y.py")
    sel = _sel(repo, wt2)
    assert sel is not None and sel.selected == {"app": ["tests/app/core"], "web": []}


# --- T6: the hook and check --------------------------------------------------------------------------

def _train_push_state(repo, tmp_path):
    """The train's push: a worktree at the combined commit, `main` still the base."""
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    sel = _sel(repo, wt)
    tree = certificate.evidence_tree(wt)
    ok, _ = certificate.write(wt, "merge", sel.certify_evidence(
        certificate.run_evidence(wt, SUITE, None)), before_tree=tree, writer="train")
    assert ok
    return wt


def test_merge_push_reads_the_trains_selection_certificate(repo, tmp_path):
    wt = _train_push_state(repo, tmp_path)
    _red(repo)  # a suite run would be red: a hit runs none
    hits: list[str] = []
    assert ts.run(wt, _cfgof(wt), set(), "merge", certify=False, hits=hits) == 0
    assert hits == ["merge-select"]


def test_full_certificate_hit_is_merge(repo, tmp_path):
    wt = _train_push_state(repo, tmp_path)
    tree = certificate.evidence_tree(wt)
    certificate.write(wt, "merge", ts.merge_certificate_evidence(wt, _cfgof(wt)), before_tree=tree, writer="t")
    hits: list[str] = []
    assert ts.run(wt, _cfgof(wt), set(), "merge", certify=False, hits=hits) == 0 and hits == ["merge"]


def test_certify_run_never_uses_a_selection_certificate(repo, tmp_path):
    wt = _train_push_state(repo, tmp_path)
    _red(repo)
    assert ts.run(wt, _cfgof(wt), set(), "merge", certify=True) == 1


def test_merge_push_runs_full_when_the_nightly_is_red(repo, tmp_path):
    wt = _train_push_state(repo, tmp_path)
    ts.record_full_run(repo, certificate.evidence_tree(repo), None, "red", head=_main(repo))
    _red(repo)
    assert ts.run(wt, _cfgof(wt), set(), "merge", certify=False, hits=[]) == 1


def test_merge_push_without_a_base_runs_full(repo, tmp_path, monkeypatch):
    wt = _train_push_state(repo, tmp_path)

    def broken(*a, **k):
        raise ts.GitReadError("ambiguous")

    monkeypatch.setattr(ts, "merge_base", broken)
    _red(repo)
    assert ts.run(wt, _cfgof(wt), set(), "merge", certify=False, hits=[]) == 1


def test_merge_push_without_the_key_is_unchanged(repo, tmp_path):
    wt = _train_push_state(repo, tmp_path)
    cfg = {k: v for k, v in _cfgof(wt).items() if k != "train_select"}
    _red(repo)
    assert ts.run(wt, cfg, set(), "merge", certify=False, hits=[]) == 1


def test_check_names_stale_full_paths_and_hints_lanes(repo):
    cfg = _cfgof(repo)
    cfg["train_select"]["full_paths"].append("gone/**")
    cfg["lanes"] = {"vm": {"host": "h", "env": ["LANG"]}}
    findings, hints = ts.check_selection(repo, cfg)
    assert findings == ["train_select.full_paths: gone/** matches no tracked path"]
    assert hints and certificate.SELECT_ENV in hints[0]
    cfg.pop("train_select")
    assert ts.check_selection(repo, cfg) == ([], [])


# --- code review round 1 ---------------------------------------------------------------------------

def test_partial_red_keeps_unknown_stages_of_a_nonGreen_baseline(repo):
    """Neon 1: red(stages unknown) then red(scope=x) must not let a train green on x clear it."""
    head = _main(repo)
    tree = certificate.evidence_tree(repo)
    ts.record_full_run(repo, tree, None, "red", head=head)
    ts.record_full_run(repo, tree, "S\nscope=x", "red", head=head)
    assert ts.read_record(repo)["stages"] is None
    time.sleep(0.01)
    _certify_full(repo, "S\nscope=x")  # newer than both reds: only the stage rule refuses
    assert ts.record_full_run(repo, tree, "S\nscope=x", "green", head=head, writer="train") is False


def test_scoped_record_never_satisfies_an_unscoped_suite(repo):
    """Neon 2: a record of `scope=x` is no full run of a suite without merge_scope."""
    head = _main(repo)
    tree = certificate.evidence_tree(repo)
    ev = f"{SUITE}\nscope=x"
    _certify_full(repo, ev)
    assert ts.record_full_run(repo, tree, ev, "green", head=head) is True
    assert "scoped" in ts.nightly_problem(repo, _cfgof(repo))


def _train_green_meanwhile(repo, rc_override=None):
    """A `run` that, while the nightly's suite runs, lets a full train record green on a
    newer integration tip (an empty commit on the same tree)."""
    real_run = ts.run

    def fake(*a, **k):
        rc = real_run(*a, **k) if rc_override is None else rc_override
        tree = certificate.evidence_tree(repo)
        newer = _git(repo, "commit-tree", tree, "-p", _main(repo), "-m", "newer")
        _git(repo, "update-ref", "refs/heads/main", newer)
        ev = k["certified"][-1] if k["certified"] else SUITE
        if not k["certified"]:
            _certify_full(repo, ev)
        assert ts.record_full_run(repo, tree, ev, "green", head=newer, writer="train") is True
        return rc

    return fake


@pytest.mark.parametrize("rc_override, rc", [(None, 2), (75, 75)])
def test_refused_green_or_unjudged_never_clobbers_a_newer_record(repo, monkeypatch, capsys, rc_override, rc):
    """Neon 3: a nightly that ends refused or unjudged while a full train recorded a
    green on a newer tip leaves that green (sibling sites: the refused-green path and
    the `finally` unjudged path)."""
    _green_nightly(repo)
    monkeypatch.setattr(ts, "run", _train_green_meanwhile(repo, rc_override))
    assert _nightly(repo) == rc
    rec = ts.read_record(repo)
    assert rec["result"] == "green" and rec["head"] == _main(repo) and rec["writer"] == "train"
    err = capsys.readouterr().err
    assert "recorded: trains run the full suite" not in err  # Neon r2-2: nothing was recorded


def test_merge_scope_runs_once_and_after_the_triggers(repo, tmp_path, monkeypatch):
    """Neon 4: no merge_scope before the config check and the triggers; once per selection."""
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "Makefile.full")
    calls = []
    real = ts.merge_certificate_evidence
    monkeypatch.setattr(ts, "merge_certificate_evidence", lambda *a: calls.append(1) or real(*a))
    assert _sel(repo, wt) is None and calls == []
    wt2 = _branch(repo, tmp_path, "g", "app/pay/x.py")
    assert _sel(repo, wt2) is not None and len(calls) == 1


def test_full_paths_literal_with_brackets(repo, tmp_path):
    """Neon 5 / refute 2: `[id]` in full_paths is the literal path too."""
    _write(repo, "web/src/[id]/layout.ts")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "route")
    _set_config(repo, train_select={"full_paths": ["web/src/[id]/layout.ts"]})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/src/[id]/layout.ts")
    assert _sel(repo, wt) is None and "full_paths" in LOG[-1]


def test_deleting_a_real_test_file_makes_its_stack_full(repo, tmp_path):
    """Neon 6.2: the deleted-test guard, not only `unmapped`."""
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts", delete=["tests/app/pay/test_pay.py"])
    assert _sel(repo, wt).selected["app"] == "full"


def test_malformed_record_fields_are_off_not_a_crash(repo, tmp_path):
    """Neon 7: a corrupt record is no green and never crashes the train."""
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    path = certificate._common(repo) / ts.NIGHTLY_DIR / "full.json"
    for bad in ({"head": 123}, {"head": "--all"}, {"stages": "xy"}, {"ended": "x"}):
        rec = {**json.loads(path.read_text()), **bad}
        path.write_text(json.dumps(rec))
        assert _sel(repo, wt) is None
        assert ts.record_full_run(repo, certificate.evidence_tree(repo), None, "red") is True
        _green_nightly(repo)


@pytest.mark.parametrize("target", ["a\x00b", "a\\b"])
def test_decode_rejects_nul_and_backslash(target):
    with pytest.raises(ValueError):
        ts.decode_selection(ts.encode_selection("t", {"app": [target]}))


def test_deleting_a_guarded_runner_file_triggers(repo, tmp_path):
    """Neon 8: a deleted runner script is still the runner's file."""
    _write(repo, "run_app.py", "")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "runner")
    _set_config(repo, stacks={"app": {**APP, "runner": [sys.executable, "run_app.py", "{paths}"]}, "web": WEB})
    _green_nightly(repo)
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
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "tests/app/conftest.py", "web/src/a/a.ts")
    sel = _sel(repo, wt)  # a conftest makes every stack with tests full (round 4)
    assert sel is None or sel.selected["app"] == "full"


def test_a_target_folder_with_a_trailing_slash_is_kept(repo, tmp_path):
    """Refute 1: `tests/app/{m}/` deduped to nothing skipped the stage green."""
    _set_config(repo, stacks={"app": {**APP, "map": [{"from": "app/{m}/**", "to": ["tests/app/{m}/"]}],
                                      "pins": {"app/core/": ["tests/app/core/"]}}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "app/core/y.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == ["tests/app/core", "tests/app/pay"]
    assert ts._dedupe(["tests/app/", "tests/app/x/test_a.py"]) == ["tests/app"]


def test_a_stack_with_changes_and_no_target_runs_full(repo, tmp_path, monkeypatch):
    """Refute 1, the net: changed paths in a stack and nothing selected there is full."""
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "web/src/a/a.ts")
    monkeypatch.setattr(ts, "_dedupe", lambda targets: [])
    assert _sel(repo, wt) is None or _sel(repo, wt).selected["app"] == "full"


def test_nightly_on_a_stale_local_ref_is_refused(repo):
    """Refute 3: HEAD must be the tip of the first integration ref, whatever --ref names."""
    h3 = _main(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "H5")
    _git(repo, "update-ref", "refs/remotes/origin/main", _main(repo))
    _git(repo, "reset", "-q", "--hard", h3)
    _git(repo, "update-ref", "refs/heads/main", h3)
    assert ts.nightly(repo, _cfgof(repo), ref="main", status=False) == 2 and ts.read_record(repo) is None


def test_an_older_certificate_never_clears_a_newer_red(repo):
    """Refute 4: same head, a green from a certificate older than the red end is refused."""
    head = _main(repo)
    tree = _certify_full(repo, "S")
    time.sleep(0.01)
    ts.record_full_run(repo, tree, None, "red", head=head)
    assert ts.record_full_run(repo, tree, "S", "green", head=head, writer="train") is False
    time.sleep(0.01)
    _certify_full(repo, "S")
    assert ts.record_full_run(repo, tree, "S", "green", head=head, writer="train") is True


# --- the deferred edge tests -----------------------------------------------------------------------

def test_runner_word_relative_to_stack_cwd_triggers(repo, tmp_path):
    _write(repo, "scripts/run_web.py", "")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "runner")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "cwd": "web",
                                                  "runner": [sys.executable, "../scripts/run_web.py", "{paths}"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "scripts/run_web.py", "app/pay/x.py")
    assert _sel(repo, wt) is None and "runner of web" in LOG[-1]


def test_selector_timeout_is_none(repo, tmp_path, monkeypatch):
    _write(repo, "sel.py", "import time; time.sleep(5)\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": [sys.executable, "sel.py"]}})
    _green_nightly(repo)
    monkeypatch.setattr(ts, "SELECT_TIMEOUT_S", 0.5)
    wt = _branch(repo, tmp_path, "f", "web/src/a/a.ts")
    assert _sel(repo, wt) is None and "did not answer" in LOG[-1]


def test_another_lane_suffix_is_none(repo, tmp_path, monkeypatch):
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    monkeypatch.setattr(certificate, "lane_suffix", lambda root: "\nlanes=vm@h:new")
    assert _sel(repo, wt) is None and "another suite" in LOG[-1]


def test_inert_readme_excluded_from_a_stack_is_quiet(repo, tmp_path):
    _set_config(repo, stacks={"app": {**APP, "exclude": ["app/README.md"]}, "web": WEB},
                areas={"inert": ["**/*.md"]})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/README.md", "app/pay/x.py")
    assert _sel(repo, wt).selected == {"app": ["tests/app/pay"], "web": []}


def test_exec_relativizes_from_a_symlinked_cwd(repo, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(repo)
    out = tmp_path / "out"
    value = ts.encode_selection(certificate.evidence_tree(repo), {"app": ["tests/app/pay"]})
    r = _exec(repo, out, "--stack", "app", cwd=link / "app", value=value)
    assert r.returncode == 0 and out.read_text() == "../tests/app/pay", r.stderr


def test_branch_push_never_reads_a_selection_certificate(repo, tmp_path):
    wt = _train_push_state(repo, tmp_path)
    hits: list[str] = []
    ts.run(wt, _cfgof(wt), {"app/pay/x.py"}, "branch", certify=False, hits=hits)
    assert "merge-select" not in hits


def test_merge_scope_record_cycle(repo, tmp_path):
    """Neon 6.1: merge_scope end to end — refusal on an empty tip scope, stage markers, coverage."""
    _write(repo, "scope.py", "import os,sys; print(os.environ.get('SEL_SCOPE', 'a b'))\n")
    stages = 'd=$(git rev-parse --absolute-git-dir)/merge-suite; mkdir -p "$d"; echo "a b" > "$d/stages"; ' \
             'for s in a b; do echo "1 2 0" > "$d/$s.time"; done; test ! -e "$SEL_RED"'
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "scope")
    _set_config(repo, merge_suite=stages, merge_scope=[sys.executable, "scope.py"])
    os.environ["SEL_SCOPE"] = ""
    try:
        assert _nightly(repo) == 2 and ts.read_record(repo) is None  # no stage on the tip
    finally:
        os.environ.pop("SEL_SCOPE")
    assert _nightly(repo) == 0
    rec = ts.read_record(repo)
    assert rec["stages"] == ["a", "b"] and ts.nightly_problem(repo, _cfgof(repo)) is None
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py")
    assert _sel(repo, wt) is not None
    os.environ["SEL_SCOPE"] = "a c"
    try:
        assert _sel(repo, wt) is None and "lacks stages c" in LOG[-1]
    finally:
        os.environ.pop("SEL_SCOPE")


# --- code review round 2 ---------------------------------------------------------------------------

GLOB_WITH_TEST = {**APP, "tests": ["tests/app/**/test_*.py", "tests/app/**/*test.py"]}  # *test.py: conftest.py


def test_a_changed_conftest_makes_its_stack_full_whatever_the_glob(repo, tmp_path):
    """Refute r2-1: `*test*.py` matches conftest.py; a helper is never a target."""
    _set_config(repo, stacks={"app": GLOB_WITH_TEST, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "tests/app/conftest.py", "web/src/a/a.ts")
    sel = _sel(repo, wt)  # a conftest makes every stack with tests full (round 4)
    assert sel is None or sel.selected["app"] == "full"


def test_a_folder_with_only_a_helper_holds_no_test(repo, tmp_path):
    """Refute r2-1: a map target holding only a helper (here `__init__.py`, which the
    valid `__*.py` matches) loses to the broader fallback."""
    _write(repo, "app/zed/x.py")
    _write(repo, "tests/app/zed/__init__.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "zed")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/test_*.py", "tests/app/**/__*.py"]},
                              "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/zed/x.py")
    assert _sel(repo, wt).selected["app"] == ["tests/app"]


def test_nightly_with_a_lagging_second_remote(repo):
    """Refute r2-2: a mirror remote sorted first never makes the real tip unrunnable,
    and its stale commit is never recorded."""
    old = _main(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "newer")
    new = _main(repo)
    _git(repo, "update-ref", "refs/remotes/origin/main", new)
    _git(repo, "update-ref", "refs/remotes/backup/main", old)
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    _git(repo, "symbolic-ref", "refs/remotes/backup/HEAD", "refs/remotes/backup/main")
    assert ts.nightly(repo, _cfgof(repo), ref=None, status=False) == 0
    assert ts.read_record(repo)["head"] == new
    assert ts.nightly(repo, _cfgof(repo), ref=None, status=True) == 0  # Neon r3-2: _record_health's base
    assert ts.nightly(repo, _cfgof(repo), ref="origin/main", status=False) == 0
    _git(repo, "reset", "-q", "--hard", old)
    assert ts.nightly(repo, _cfgof(repo), ref=None, status=False) == 2
    assert ts.nightly(repo, _cfgof(repo), ref="backup/main", status=False) == 2
    assert ts.read_record(repo)["head"] == new


@pytest.mark.parametrize("baseline", [[], "", 0, False, {"result": "red", "ended": "x"},
                                      {"result": "red", "ended": True}])
def test_a_malformed_baseline_is_no_record(repo, baseline):
    """Neon r2-1: a falsy or ill-typed baseline is an unreadable record, so a train's
    scoped green cannot clear it."""
    head = _main(repo)
    tree = certificate.evidence_tree(repo)
    ts.record_full_run(repo, tree, None, "red", head=head)
    path = certificate._common(repo) / ts.NIGHTLY_DIR / "full.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "result": "running", "baseline": baseline}))
    assert ts.read_record(repo) is None
    time.sleep(0.01)
    _certify_full(repo, "S\nscope=x")
    assert ts.record_full_run(repo, tree, "S\nscope=x", "green", head=head, writer="train") is False


@pytest.mark.parametrize("value, ok", [(1.0, True), (3, True), (True, False), (float("nan"), False),
                                       (float("inf"), False), ("1", False), (None, False)])
def test_finite_time(value, ok):
    assert ts._finite(value) is ok


# --- code review round 3 ---------------------------------------------------------------------------

def test_a_conftest_beside_the_source_makes_its_stack_full(repo, tmp_path):
    """Refute r3-1: a conftest.py no `tests` glob matches is mapped like source, yet a
    fixture reaches every test below it."""
    _write(repo, "app/pay/conftest.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "fixture")
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/conftest.py", "web/src/a/a.ts")
    sel = _sel(repo, wt)  # a conftest makes every stack with tests full (round 4)
    assert sel is None or sel.selected["app"] == "full"


def test_a_source_package_init_still_selects(repo, tmp_path):
    """Refute r3-1: __init__.py stays tied to the tests globs; a source one is source."""
    _write(repo, "app/pay/__init__.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "pkg")
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/__init__.py")
    assert _sel(repo, wt).selected["app"] == ["tests/app/pay"]


def test_a_both_ends_wildcard_glob_makes_helpers_no_target(repo, tmp_path):
    """Refute r3-2: `*test*.py` matches testutils.py, which pytest never collects."""
    _write(repo, "tests/app/testutils.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "utils")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/*test*.py"]}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "tests/app/testutils.py", "app/pay/x.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"


def test_a_selector_naming_a_helper_makes_its_stack_full(repo, tmp_path):
    """Neon r3-1: the third sibling site of the helper rule."""
    _write(repo, "tests/app/conftest.py")
    _write(repo, "sel.py", "print('tests/app/conftest.py')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sel")
    _set_config(repo, stacks={"app": {**APP, "select": [sys.executable, "sel.py"]}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "app/pay/x.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"


def test_a_release_merge_into_another_default_refuses_the_nightly(repo):
    """Residual (plan, round 4): with `develop` the default, `origin/main` holding the
    tip after a --no-ff release merge refuses the nightly until develop moves on. Safe
    and visible: the trains run full meanwhile. Narrowing the comparison to the same
    branch name let stale tips through (round-4 attacks 3 and 4)."""
    tip = _main(repo)
    merge = _git(repo, "commit-tree", certificate.evidence_tree(repo), "-p", tip, "-m", "release")
    _git(repo, "update-ref", "refs/remotes/origin/develop", tip)
    _git(repo, "update-ref", "refs/remotes/origin/main", merge)
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert ts.nightly(repo, _cfgof(repo), ref=None, status=False) == 2
    assert ts.nightly(repo, _cfgof(repo), ref="origin/develop", status=False) == 2
    assert ts.read_record(repo) is None


# --- code review round 4 (conservative) ------------------------------------------------------------

def test_a_conftest_anywhere_makes_every_stack_with_tests_full(repo, tmp_path):
    """Refute r4-1: a conftest reaches the tests of a stack that does not own it."""
    _set_config(repo, stacks={"app": {**APP, "paths": ["app/", "tests/"], "exclude": ["tests/web/"]},
                              "web": {**WEB, "paths": ["web/", "tests/web/"]}})
    _write(repo, "tests/conftest.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "root fixture")
    _green_nightly(repo)
    for kind, extra in (("changed", {}), ("deleted", {"delete": ["tests/conftest.py"]})):
        wt = _branch(repo, tmp_path, kind, *([] if extra else ["tests/conftest.py"]), "app/pay/x.py", **extra)
        sel = _sel(repo, wt)
        assert sel is None or sel.selected == {"app": "full", "web": "full"}, kind


def test_a_one_sided_test_glob_makes_helpers_no_target(repo, tmp_path):
    """Refute r4-2: `test*.py` matches testutils.py; no word boundary, no test-file pattern."""
    _write(repo, "tests/app/testutils.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "utils")
    _set_config(repo, stacks={"app": {**APP, "tests": ["tests/app/**/test*.py"]}, "web": WEB})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "tests/app/testutils.py", "app/pay/x.py", "web/src/a/a.ts")
    assert _sel(repo, wt).selected["app"] == "full"


def test_a_snapshot_under_a_wildcard_extension_is_no_target(repo, tmp_path):
    """Refute r4-2 note: `*.test.*` matches `b.test.ts.snap`; the stack runs full."""
    _write(repo, "web/tests/a/__snapshots__/b.test.ts.snap", "snap\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "snap")
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "tests": ["web/tests/**/*.test.*"]}})
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "web/tests/a/__snapshots__/b.test.ts.snap", "app/pay/x.py")
    assert _sel(repo, wt).selected["web"] == "full"


def test_nightly_on_a_stale_local_branch_with_a_slash_is_refused(repo):
    """Refute r4-3: default `release/1.x`, the local branch one commit behind."""
    old = _main(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "newer")
    _git(repo, "update-ref", "refs/remotes/origin/release/1.x", _main(repo))
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release/1.x")
    _git(repo, "checkout", "-q", "-b", "release/1.x", old)
    assert ts.nightly(repo, _cfgof(repo), ref="release/1.x", status=False) == 2
    assert ts.read_record(repo) is None


def test_nightly_on_a_frozen_legacy_branch_is_refused(repo):
    """Refute r4-4: the default moved to `main`, `origin/master` stayed behind."""
    old = _main(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "newer")
    _git(repo, "update-ref", "refs/remotes/origin/main", _main(repo))
    _git(repo, "update-ref", "refs/remotes/origin/master", old)
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    _git(repo, "checkout", "-q", "--detach", old)
    assert ts.nightly(repo, _cfgof(repo), ref="origin/master", status=False) == 2
    assert ts.read_record(repo) is None


# --- code review round 5 ---------------------------------------------------------------------------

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
    _green_nightly(repo)
    wt = _branch(repo, tmp_path, "f", "tests/conftest.py")
    sel = _sel(repo, wt)
    assert sel is None or sel.selected["api"] == "full"
