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


def _ride(out, train, tmp_path, monkeypatch, order, capsys=None):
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
                   force=True, keep_branches=False, dry_run=False, red_ids=[dict(UNIT)])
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


@pytest.mark.parametrize("order", [["alpha", "beta"], ["beta", "alpha"]])
def test_a_renamed_test_is_not_new(render, tmp_path, monkeypatch, order):
    """Refute r3-1: beta renames `test_pay` to `test_payment`, alpha breaks `pay()`. The red
    test is defined nowhere on the base and only by beta — but beta's diff removes a test
    definition, so rule 1 stays off and the search drops the real offender, alpha."""
    renamed = BASE_TEST.replace("def test_pay(", "def test_payment(")
    out, train = _world(render, tmp_path, monkeypatch, [
        ("alpha", {"app.py": "def pay():\n    return 2\n"}, "main"),
        ("beta", {"tests_app/test_base.py": renamed}, "main")])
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
    from test_train import _load_train as load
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
    assert load is not None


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
