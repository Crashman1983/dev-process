import pytest

from test_train import (
    _branch,
    _git,
    _load_train,
    _phases,
    _repo,
    _run_in_process,
    _states_of,
    _with_origin,
)


@pytest.fixture
def train_with_failed_hold_check(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    origin = _with_origin(out, tmp_path)
    _branch(out, "alpha", {"src/BROKEN": "x\n"})
    _branch(out, "beta", {"src/b.py": "b\n"})
    train = _load_train(out)

    def fail_hold_check(root, seen):
        raise RuntimeError("hold check failed")

    monkeypatch.setattr(train._tower, "held_since", fail_hold_check)
    return train, out, origin


def _run_until_failed_hold_check(train, out):
    suite = "test ! -e src/BROKEN"
    with pytest.raises(RuntimeError, match="^hold check failed$"):
        _run_in_process(train, out, push=True, suite=suite, retry=suite)


def _blocked_reports(train, out):
    return [row for row in _states_of(train, out) if row[1] == "blocked"]


def test_a_failed_hold_check_still_reports_the_offender(train_with_failed_hold_check):
    train, out, _origin = train_with_failed_hold_check

    _run_until_failed_hold_check(train, out)

    stamp = _phases(out)[-1]["stamp"]
    blocked = _blocked_reports(train, out)
    assert blocked == [("alpha", "blocked", f"dropped from train {stamp}: red with it aboard")]


def test_a_failed_hold_check_pushes_nothing(train_with_failed_hold_check):
    train, out, origin = train_with_failed_hold_check
    local_before = _git(out, "rev-parse", "refs/heads/main").stdout
    origin_before = _git(origin, "rev-parse", "refs/heads/main").stdout

    _run_until_failed_hold_check(train, out)

    assert _git(origin, "rev-parse", "refs/heads/main").stdout == origin_before
    assert _git(out, "rev-parse", "refs/heads/main").stdout == local_before


def test_a_failed_hold_check_reports_no_conflicted_passenger(train_with_failed_hold_check):
    train, out, _origin = train_with_failed_hold_check
    _branch(out, "gamma", {"src/b.py": "conflicts with beta\n"})

    _run_until_failed_hold_check(train, out)

    stamp = _phases(out)[-1]["stamp"]
    log = (out / f".git/process-train/{stamp}.log").read_text(encoding="utf-8")
    assert "conflict: gamma dropped" in log
    blocked = _blocked_reports(train, out)
    assert blocked == [("alpha", "blocked", f"dropped from train {stamp}: red with it aboard")]


def test_an_environment_red_hold_check_reports_the_offender_once(train_with_failed_hold_check, monkeypatch):
    train, out, _origin = train_with_failed_hold_check

    def fail_hold_check(root, seen):
        raise train.EnvironmentRed("hold check failed")

    monkeypatch.setattr(train._tower, "held_since", fail_hold_check)

    suite = "test ! -e src/BROKEN"
    assert _run_in_process(train, out, push=True, suite=suite, retry=suite) == 1

    phase = _phases(out)[-1]
    assert phase["result"] == "environment"
    stamp = phase["stamp"]
    blocked = _blocked_reports(train, out)
    assert blocked == [("alpha", "blocked", f"dropped from train {stamp}: red with it aboard")]
