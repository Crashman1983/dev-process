"""v2.120 Z (#378 rule 1): a red test that exactly one passenger adds is that passenger's.

The trees are real: every passenger is a branch with its own commit, `build_train` merges
them, and the suite is a real pytest session over the tree's own `tests_app/` with the
heal plugin (`red_ids` opts the stage in). Rule 1 needs the unit re-run that failed
again, so every red here is deterministic."""
import json
import sys
from pathlib import Path

import pytest

from test_train import _UNIT_STAGE, _aborting, _branch, _git, _load_train, _repo

APP = "def pay():\n    return 1\n"
BASE_TEST = "from app import pay\n\n\ndef test_pay():\n    assert pay() == 1\n"
NEW_RED = "def test_new():\n    assert False, 'the new test is red'\n"
UNIT = {"stage": "unit", "narrow": True}


def _stage(tmp_path: Path) -> str:
    script = tmp_path / "stage.py"
    script.write_text(_UNIT_STAGE)
    state = tmp_path / "heal-state"
    state.mkdir(exist_ok=True)
    return f"{sys.executable} {script} tests_app"


def _world(render, tmp_path, monkeypatch, passengers, *, main_app=APP, cfg_red_ids=(UNIT,)):
    """`passengers`: [(name, files, start)] — committed branches; `main` has `app.py` and
    `tests_app/test_base.py`. Returns (out, train)."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    (out / ".gitignore").open("a").write("\n.pytest_cache/\n__pycache__/\n")
    (out / "app.py").write_text(main_app)
    (out / "tests_app").mkdir()
    (out / "tests_app/test_base.py").write_text(BASE_TEST)
    (out / "tests_app/conftest.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parents[1]))\n")
    (out / "docs/process/testing.local.json").write_text(json.dumps({"red_ids": list(cfg_red_ids)}))
    _repo(out)
    for name, files, start in passengers:
        _branch(out, name, files, start=start, tier=1, reviewed=False)
    for k in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTHONPATH", "PYTEST_PLUGINS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HEAL_STATE", str(tmp_path / "heal-state"))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    train = _load_train(out)
    monkeypatch.setattr(train, "_run_gates", lambda *a, **k: True)
    return out, train


def _ride(out, train, tmp_path, monkeypatch, order, capsys=None, cfg=None, red_ids=(UNIT,)):
    """One train over `order` (boarding order), with the real plan, builds and suite."""
    written: list = []
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: written.append((state, worker)))
    real_plan = train.plan

    def plan(root, **kw):
        p = real_plan(root, **kw)
        for c in p["candidates"]:
            c["hours_waiting"] = len(order) - order.index(c["branch"]) if c["branch"] in order else 0
        return p
    monkeypatch.setattr(train, "plan", plan)
    rc = train.run(out, suite=_stage(tmp_path), deploy=None, push=False, min_candidates=1, max_wait_hours=0,
                   force=True, keep_branches=False, dry_run=False, red_ids=[dict(e) for e in red_ids], cfg=cfg)
    row = json.loads((out / ".git/process-train/phases.jsonl").read_text().splitlines()[-1])
    logs = sorted((out / ".git/process-train").glob("*.log"))
    return rc, row, written, logs[-1].read_text() if logs else ""


def _kinds(row, i=0):
    return sorted(row["rounds"][i]["runs"])


@pytest.mark.parametrize("order", [["alpha", "beta"], ["beta", "alpha"]])
def test_a_red_test_one_passenger_adds_drops_it_without_probe_or_base_run(render, tmp_path, monkeypatch, order):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"),
        ("beta", {"src/b.py": "b\n"}, "main")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, order)
    assert rc == 0, log
    first = row["rounds"][0]
    assert first["red_path"] == "dropped:alpha", (row["rounds"], log)
    assert first["offender"] == {"rule": "new-test", "candidate": "alpha",
                                 "ids": ["tests_app/test_new.py::test_new"]}, first
    assert _kinds(row) == ["first", "retry_unit"], first  # no probe, no base
    assert ("blocked", "alpha") in written and (out / "src/b.py").exists()


def test_a_single_passenger_adding_a_red_test_is_dropped_without_a_base_run(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [("alpha", {"tests_app/test_new.py": NEW_RED}, "main")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha"])
    assert row["rounds"][0]["offender"]["rule"] == "new-test", (row["rounds"], log)
    assert _kinds(row) == ["first", "retry_unit"]
    assert ("blocked", "alpha") in written


def test_a_red_test_two_stacked_passengers_define_is_bisected(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"),
        ("beta", {"src/b.py": "b\n"}, "alpha")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert row["rounds"][0]["offender"]["rule"] == "bisect", (row["rounds"], log)
    assert "rule 1: no new-test offender" in log


@pytest.mark.parametrize("color", [False, True])
@pytest.mark.parametrize("order", [["alpha", "beta"], ["beta", "alpha"]])
def test_a_renamed_test_is_not_new(render, tmp_path, monkeypatch, order, color):
    """Refute r3-1: beta renames `test_pay` to `test_payment`, alpha breaks `pay()`. The red
    test is defined nowhere on the base and only by beta — but beta's diff removes a test
    definition, so rule 1 stays off and the search drops the real offender, alpha."""
    renamed = BASE_TEST.replace("def test_pay(", "def test_payment(")
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"app.py": "def pay():\n    return 2\n"}, "main"),
        ("beta", {"tests_app/test_base.py": renamed}, "main")])
    if color:  # the user's git config must not hide the removed line (Neon cr2-1)
        _git(out, "config", "color.ui", "always")
        _git(out, "config", "color.diff", "always")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, order)
    assert row["rounds"][0]["red_path"] == "dropped:alpha", (row["rounds"], log)
    assert row["rounds"][0]["offender"]["rule"] == "bisect"
    assert "beta removes or renames a test" in log, log
    assert ("blocked", "beta") not in written


def test_a_renamed_test_on_a_red_main_is_a_red_base_nobody_blamed(render, tmp_path, monkeypatch):
    renamed = BASE_TEST.replace("def test_pay(", "def test_payment(")
    out, train = _world(render, tmp_path, monkeypatch, [
        ("beta", {"tests_app/test_base.py": renamed}, "main"),
        ("gamma", {"src/g.py": "g\n"}, "main")], main_app="def pay():\n    return 2\n")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["beta", "gamma"])
    assert rc == 1 and row["rounds"][-1]["red_path"] == "base-red", (row["rounds"], log)
    assert not [w for w in written if w[0] == "blocked"], written


def test_a_red_test_defined_elsewhere_on_the_base_is_not_new(render, tmp_path, monkeypatch):
    """A moved test (same name, new file): defined on the base — no rule 1."""
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"app.py": "def pay():\n    return 2\n"}, "main"),
        ("beta", {"tests_app/test_moved.py": BASE_TEST}, "main")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "alpha"}, (row["rounds"], log)


def test_a_git_grep_error_is_unknown_not_absent(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"), ("beta", {"src/b.py": "b\n"}, "main")])
    real_git = train._git
    monkeypatch.setattr(train, "_git", lambda root, *a, **k: (
        real_git(root, "grep", "--no-such-flag") if a[:1] == ("grep",) else real_git(root, *a, **k)))
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert row["rounds"][0]["offender"]["rule"] == "bisect", (row["rounds"], log)
    assert "git grep for test_new failed" in log


def test_a_git_error_in_the_stacked_check_turns_rule1_off(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"), ("beta", {"src/b.py": "b\n"}, "main")])
    real_git = train._git
    monkeypatch.setattr(train, "_git", lambda root, *a, **k: (
        real_git(root, "merge-base", "--is-ancestor", "no-such-ref", "HEAD")
        if a[:2] == ("merge-base", "--is-ancestor") else real_git(root, *a, **k)))
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert "git cannot tell whether" in log, log
    assert row["rounds"][0]["offender"]["rule"] == "bisect"


def test_a_parametrized_or_non_identifier_id_is_not_attributed(render, tmp_path, monkeypatch):
    param = "import pytest\n\n\n@pytest.mark.parametrize('x', [1])\ndef test_new(x):\n    assert False\n"
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": param}, "main"), ("beta", {"src/b.py": "b\n"}, "main")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "alpha"}, (row["rounds"], log)
    assert "file or function unknown" in log


def test_red_ids_of_two_passengers_are_bisected(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"),
        ("beta", {"tests_app/test_other.py": NEW_RED.replace("test_new", "test_other")}, "main")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert row["rounds"][0]["offender"]["rule"] == "bisect", (row["rounds"], log)


def test_a_passenger_dropping_the_narrow_opt_in_turns_rule1_off(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"),
        ("beta", {"docs/process/testing.local.json": json.dumps({"red_ids": []})}, "main")])
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"])
    assert "rule 1 off: the tree's red_ids differ" in log, log
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "alpha"}


def test_a_session_in_a_subdirectory_resolves_its_rootdir_from_the_sidecar(tmp_path):
    """Neon B3 / r2-3: the id is relative to its session's rootdir, never the tree's root."""
    repo = tmp_path / "r"
    (repo / "backend/tests").mkdir(parents=True)
    (repo / "backend/tests/test_x.py").write_text("def test_x():\n    pass\n")
    _git(tmp_path, "init", "-q", str(repo))
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    train = _proc_train()
    assert train._resolve_id(repo, str(repo / "backend"), "tests/test_x.py::test_x") == \
        ("backend/tests/test_x.py", "test_x")
    assert train._resolve_id(repo, str(repo), "tests/test_x.py::test_x") is None  # not at the root


def test_resolve_id_accepts_a_tagged_clone_rootdir(tmp_path):
    repo = tmp_path / "r"
    (repo / "backend/tests").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "backend/tests/test_x.py").write_text("def test_x():\n    pass\n")
    (repo / "tests/test_y.py").write_text("async def test_y():\n    pass\n")
    _git(tmp_path, "init", "-q", str(repo))
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    train = _proc_train()
    assert train._resolve_id(repo, ["clone", "", "backend"], "tests/test_x.py::test_x") == \
        ("backend/tests/test_x.py", "test_x")
    assert train._resolve_id(repo, ["clone", "", "."], "tests/test_y.py::test_y") == ("tests/test_y.py", "test_y")
    assert train._resolve_id(repo, ["clone", "", "../x"], "tests/test_y.py::test_y") is None
    assert train._resolve_id(repo, ["clone", "x", "."], "tests/test_y.py::test_y") is None
    assert train._resolve_id(repo, ["clone", "", "."], "tests/test_y.py::C::test_y") is None
    assert train._resolve_id(repo, "relative/dir", "tests/test_y.py::test_y") is None


def _proc_train():
    import importlib
    proc = Path(__file__).resolve().parents[1] / "template/scripts/process"
    sys.path.insert(0, str(proc))
    return importlib.import_module("train")


# --- the round's red ids: only this round's unit re-run, not under load (Neon r2-2, refute r3-3) ---

_RED_UNIT = """
import os
from pathlib import Path
def test_a(): pass
def test_c(): assert not (Path(os.environ["HEAL_STATE"]) / "RED").exists(), "real defect"
"""


def _red_unit_world(tmp_path, monkeypatch, unit=_RED_UNIT):
    script = tmp_path / "stage.py"
    script.write_text(_UNIT_STAGE)
    tests = tmp_path / "ut"
    tests.mkdir()
    (tests / "test_unit.py").write_text(unit)
    state = tmp_path / "heal-state"
    state.mkdir()
    (state / "RED").write_text("x")
    for k in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTHONPATH", "PYTEST_PLUGINS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HEAL_STATE", str(state))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    return f"{sys.executable} {script} {tests / 'test_unit.py'}"


ENTRY = {"stage": "unit", "rootdir": ".", "lastfailed": None, "stack": None, "lane": None, "narrow": True}


def test_the_red_ids_do_not_leak_into_the_next_round(render, tmp_path, monkeypatch):
    """Refute r3-3. Round 1: the unit re-run fails again — rule 1 is asked (and finds
    nothing: the tests live outside the tree), the search drops b2. Round 2: b1 aborts on
    every run on a green base — counted red, the retry is skipped. Rule 1 must not read
    round 1's re-run again."""
    run = _red_unit_world(tmp_path, monkeypatch)
    answer = {("b1", "b2"): run, ("b1",): "red", ("b2",): "abort"}
    r = _aborting(render, tmp_path, monkeypatch, n=2, red_ids=[ENTRY],
                  sh=lambda sub, cmd, nth: answer.get(sub, "green"))
    assert r.measure["rounds"][0]["red_path"] == "dropped:b1", (r.measure, r.log)
    assert "counted red" in r.log, r.log
    assert r.log.count("rule 1: no new-test offender") == 1, r.log


def test_a_load_red_unit_rerun_gives_no_red_ids_and_no_rule1(render, tmp_path, monkeypatch):
    """Neon r2-2: the first run is quiet, the unit re-run red under load — the load rule's
    `retry_load` (the whole suite) supersedes it; rule 1 must not run on the re-run's ids."""
    run = _red_unit_world(tmp_path, monkeypatch, unit=_RED_UNIT.replace(
        '"real defect"', '"Failed: Timeout >1.0s"'))
    from test_train_load import QUIET, HIGH, LOW
    r = _aborting(render, tmp_path, monkeypatch, n=2, red_ids=[ENTRY],
                  sh=lambda sub, cmd, nth: run if nth <= 2 else ("exit 1" if sub == ("b1", "b2") else "green"),
                  run_load=lambda sub, nth: HIGH if nth == 2 else LOW, wait_load=QUIET)
    assert "retry_load" in r.measure["rounds"][0]["runs"], (r.measure, r.log)
    assert "rule 1" not in r.log, r.log


def test_a_session_id_in_two_sessions_is_not_attributed(tmp_path):
    """Neon cr1-7: two sessions share the relative id — which one failed again is unknown."""
    from types import SimpleNamespace
    train = _proc_train()
    tid = "tests/test_x.py::test_new"
    plan = SimpleNamespace(keep=[[tid], [tid]], first=[{"key": [str(tmp_path / "a")]}, {"key": [str(tmp_path / "b")]}])
    assert train._attribute_new(tmp_path, "main", tmp_path, ["p1", "p2"], {}, plan, [tid]) == \
        (None, f"{tid}: in 2 pytest sessions")


# --- rule 1 and the heal under a Selection (T5 with T3, Neon cr1-1) ---------------------------

FLAKY = ("import os\nfrom pathlib import Path\n\n\ndef test_flaky():\n"
         "    p = Path(os.environ['HEAL_STATE']) / 'FLAKE'\n    if p.exists():\n"
         "        p.unlink()\n        raise AssertionError('flaky')\n")


def _selecting(train, monkeypatch):
    """A fake S: every combined tree selects (`PROCESS_TEST_SELECT=board`), with evidence."""
    from test_train_select_wiring import FakeSel
    import test_select
    calls: list = []
    # Exercise selection through the decision seam without publishing a push.
    monkeypatch.setattr(train, "_selection_route", lambda *args, **kwargs: True)

    def choose(root, wt, base, cfg, *, log=None, route=True):
        calls.append(wt)
        return test_select.SelectionDecision(FakeSel({"unit": ["t"]}, {"PROCESS_TEST_SELECT": "board"},
                                                     "sel-evidence"))

    monkeypatch.setattr(test_select, "selection_decision", choose)
    monkeypatch.setattr(test_select, "record_full_run", lambda *a, **k: calls.append(("record", a, k)) or True,
                        raising=False)
    certs: list = []
    real = train._certify_merge

    def certify(*a, **k):
        res = real(*a, **k)
        certs.append((k.get("sel"), res))
        return res
    monkeypatch.setattr(train, "_certify_merge", certify)
    return calls, certs


CFG = {"merge_suite": None, "train_select": {"full_paths": []}}


def test_rule1_under_a_selection_drops_without_a_base_run(render, tmp_path, monkeypatch):
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"), ("beta", {"src/b.py": "b\n"}, "main")])
    calls, _certs = _selecting(train, monkeypatch)
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"],
                                  cfg={**CFG, "merge_suite": _stage(tmp_path)})
    assert row["rounds"][0]["offender"]["rule"] == "new-test", (row["rounds"], log)
    assert _kinds(row) == ["first", "retry_unit"], row["rounds"][0]  # no rebound base, no probe
    assert [c for c in calls if not isinstance(c, tuple)], log  # the board tree selected
    assert ("blocked", "alpha") in written


def test_a_healed_selection_run_certifies_selection_evidence_never_full(render, tmp_path, monkeypatch):
    """The narrowed re-run of a Selection certifies the Selection's writer evidence."""
    out, train = _world(render, tmp_path, monkeypatch, [("alpha", {"tests_app/test_flaky.py": FLAKY}, "main")])
    (tmp_path / "heal-state").mkdir(exist_ok=True)
    (tmp_path / "heal-state" / "FLAKE").write_text("x")
    calls, certs = _selecting(train, monkeypatch)
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha"],
                                  cfg={**CFG, "merge_suite": _stage(tmp_path)})
    assert row["rounds"][0]["red_path"] == "flaky", (row["rounds"], log)
    assert "retry_unit" in row["rounds"][0]["runs"], row["rounds"][0]
    assert certs and all(sel is not None for sel, _res in certs), certs
    written_ev = [res[1] for _sel, res in certs if res[0]]
    assert written_ev and all(ev.endswith("\nselect=fake") for ev in written_ev), (certs, log)
    assert not [c for c in calls if isinstance(c, tuple) and c[0] == "record"], calls


def test_red_ids_are_the_rerun_failures_not_the_first_runs(render, tmp_path, monkeypatch):
    """T2: the first run fails a flaky test and the new red one; the unit re-run fails only
    the new one — rule 1 reads the re-run, drops its author, and the flaky one's stays."""
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"),
        ("beta", {"tests_app/test_flaky.py": FLAKY}, "main")])
    (tmp_path / "heal-state").mkdir(exist_ok=True)
    (tmp_path / "heal-state" / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["beta", "alpha"])
    first = row["rounds"][0]
    assert first.get("offender") == {"rule": "new-test", "candidate": "alpha",
                                     "ids": ["tests_app/test_new.py::test_new"]}, (row["rounds"], log)
    assert ("blocked", "beta") not in written


def test_a_full_retry_gives_no_red_ids(render, tmp_path, monkeypatch):
    """T2: no narrowed re-run (the unit has no `narrow`) — the retry runs whole, rule 1 never
    reads anything, the bisection finds the offender."""
    plain = {"stage": "unit"}
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"tests_app/test_new.py": NEW_RED}, "main"), ("beta", {"src/b.py": "b\n"}, "main")],
        cfg_red_ids=(plain,))
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ["alpha", "beta"], red_ids=(plain,))
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "alpha"}, (row["rounds"], log)
    assert "retry_unit" not in row["rounds"][0]["runs"] and "rule 1" not in log, log


def test_a_healed_full_green_with_push_records_no_full_run(render, tmp_path, monkeypatch):
    """Neon cr2-5 (L-5): a narrowed re-run's green is no whole-suite green — pushed, it still
    writes no full-run record (only `full_suite`'s own certified green does)."""
    out, train = _world(render, tmp_path, monkeypatch, [("alpha", {"tests_app/test_flaky.py": FLAKY}, "main")])
    (tmp_path / "heal-state").mkdir(exist_ok=True)
    (tmp_path / "heal-state" / "FLAKE").write_text("x")
    import test_select
    from test_train import _commit_config

    suite = _stage(tmp_path)
    scope = ["printf", "unit"]
    cfg = {
        "merge_suite": suite, "merge_scope": scope, "red_ids": [dict(UNIT)],
        "stacks": {"unit": {"paths": ["tests_app/"], "runner": ["true", "{paths}"], "unmapped": "skip"}},
        "train_select": {"select_stacks": ["unit"], "full_paths": [], "full_stages": ["unit"]},
    }
    _commit_config(out, cfg, "test: opt in before the healed run")
    records: list = []
    monkeypatch.setattr(test_select, "selection_decision", lambda *a, **k: test_select.SelectionDecision())
    monkeypatch.setattr(test_select, "record_full_run", lambda *a, **k: records.append((a, k)) or True,
                        raising=False)
    real = train._git

    def git(cwd, *args, **kw):
        from types import SimpleNamespace
        if args[:1] == ("push",):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return real(cwd, *args, **kw)
    monkeypatch.setattr(train, "_git", git)
    monkeypatch.setattr(train, "_write", lambda *a, **k: None)
    rc = train.run(out, suite=suite, deploy=None, push=True, min_candidates=1, max_wait_hours=0,
                   force=True, keep_branches=False, dry_run=False, red_ids=[dict(UNIT)],
                   merge_scope=scope, cfg=cfg)
    log = sorted((out / ".git/process-train").glob("*.log"))[-1].read_text()
    row = json.loads((out / ".git/process-train/phases.jsonl").read_text().splitlines()[-1])
    assert row["rounds"][0]["red_path"] == "flaky", (row["rounds"], log)
    assert rc == 0 and "pushed" in log, (rc, log)
    assert records == [], records
