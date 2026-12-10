import datetime as dt
import hashlib
import json
import subprocess
import sys

import pytest

from test_train import (
    _branch,
    _git,
    _load_train,
    _phases,
    _repo,
    _run_in_process,
    _states_of,
    _train,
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


RISK_PLAN = ".process-work/plans/archive/2026-09-20-risky.md"
RISK_TEXT = """# Risky

tier: 2
issue: #7
risk: critical

## Owner examples

- EX-1: cancel a paid order → retain its receipt
- EX-2: cancel an unpaid order → release its reservation
"""


def _risk_repo(render, tmp_path):
    out = render(tmp_path / "holds", {"project_name": "d", "modules": {}})
    _repo(out)
    return out


def _hold_module(out):
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import critical_hold
    except ModuleNotFoundError as exc:
        pytest.fail(str(exc))
    finally:
        sys.path.pop(0)
    return critical_hold


def test_unconfirmed_critical_is_held(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    result = _train(out, "plan", "--json")
    assert result.returncode == 0, result.stderr
    candidate, = json.loads(result.stdout)["candidates"]
    assert not candidate["eligible"]
    assert any("critical hold" in reason and "unconfirmed" in reason
               for reason in candidate["reasons"])


@pytest.mark.parametrize("change", ["risk: low", "", None])
def test_downgrade_after_review_held(render, tmp_path, change):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    plan = out / RISK_PLAN
    if change is None:
        plan.unlink()
        (plan.parent / "other.md").write_text("# Another cleared work\n\ntier: 1\nissue: #8\n")
    else:
        plan.write_text(RISK_TEXT.replace("risk: critical", change))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "change risk after plan review")
    checked = _git(out, "rev-parse", "HEAD").stdout.strip()
    expected = "plan-deleted" if change is None else "downgrade-unconfirmed"
    finish = subprocess.run(
        [sys.executable, str(out / "scripts/process/finish.py"), "."],
        cwd=out, capture_output=True, text=True,
    )
    _git(out, "checkout", "-q", "main")

    assert [(h.work, h.issue, h.reason) for h in _hold_module(out).status(out, checked, base)] == [
        ("2026-09-20-risky", 7, expected)]
    result = _train(out, "plan", "--json")
    candidate, = json.loads(result.stdout)["candidates"]
    assert not candidate["eligible"]
    assert any(expected in reason for reason in candidate["reasons"])
    assert finish.returncode == 1 and expected in finish.stdout


@pytest.mark.parametrize(("risk", "reasons"), [
    ("risk: low", []), ("", []), ("risk: elevated", []),
    ("risk: elevated\nrisk: low", ["unconfirmed"]),
])
def test_risk_status_and_shadow(render, tmp_path, risk, reasons):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT.replace("risk: critical", risk)}, archive=False)
    hold = _hold_module(out)
    assert [h.reason for h in hold.status(out, "risky", "main")] == reasons
    observation, = hold.inspect(out, "risky", "main")
    assert observation.outcome == ("would-hold" if risk == "risk: elevated"
                                   else "held" if reasons else "clear")


def test_risk_gate_fails_closed_on_nonregular_plan(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    path = out / RISK_PLAN
    path.unlink()
    path.symlink_to("elsewhere")
    _git(out, "add", "--", RISK_PLAN)
    _git(out, "commit", "-qm", "replace plan with a symlink")
    assert [h.reason for h in _hold_module(out).status(out, "HEAD", "main")] == ["plan-unreadable"]


def _confirmed_plan():
    work = "2026-09-20-risky"
    examples = [line for line in RISK_TEXT.splitlines() if line.startswith("- EX-")]
    digest = hashlib.sha256("\n".join((work, "risk: critical", *examples)).encode()).hexdigest()
    rows = [
        "- AC-1: When a paid order is cancelled, the system shall retain the receipt.",
        "- AC-1: `tests/test_risky.py::test_paid`",
        "- AC-2: When an unpaid order is cancelled, the system shall free the stock.",
        "- AC-2: `tests/test_risky.py::test_unpaid`",
    ]
    seal = hashlib.sha256(("\n".join(rows) + "\n").encode()).hexdigest()[:16]
    sealed = "\n".join(["## Criteria", "", f"<!-- form:criteria v1 seal={seal} -->",
                        *rows, "<!-- /form:criteria -->", ""])
    return {
        RISK_PLAN: RISK_TEXT + "\n" + sealed,
        f".process-work/{work}/ac-provenance.json": json.dumps({"work": work, "plan": RISK_PLAN, "rows": {
            "AC-1": {"source": "EX-1", "verified": "passed", "kind": "unit"},
            "AC-2": {"source": "EX-2", "verified": "passed", "kind": "unit"},
        }}),
        f"docs/process/confirmations/{work}.json": json.dumps({
            "work": work, "issue": 7, "risk": "critical", "digest": digest,
            "confirmed_at": dt.datetime.now(dt.timezone.utc).isoformat(), "via": "session",
        }),
    }


def test_staging_tree_held_though_tips_clear(render, tmp_path, capsys):
    out = _risk_repo(render, tmp_path)
    test_path = "tests/test_risky.py"
    (out / test_path).parent.mkdir(exist_ok=True)
    (out / test_path).write_text("def test_paid():\n    pass\n\ndef test_unpaid():\n    pass\n")
    _git(out, "add", "--", test_path)
    _git(out, "commit", "-qm", "add reusable tests")
    origin = _with_origin(out, tmp_path)
    base = _git(out, "rev-parse", "main").stdout
    _branch(out, "risky", _confirmed_plan(), archive=False)
    _branch(out, "cleanup", {"src/cleanup.py": "pass\n"}, delete=(test_path,))
    train = _load_train(out)
    board = train.plan(out, min_candidates=1, max_wait_hours=0)
    assert {c["branch"] for c in board["candidates"] if c["eligible"]} == {"risky", "cleanup"}

    assert _run_in_process(train, out, push=True, keep_branches=True) == 1
    assert "ex-unmapped" in capsys.readouterr().err
    assert _git(origin, "rev-parse", "main").stdout == base
    assert _phases(out)[-1]["result"] == "environment"


def test_armed_offer_and_authorize_refuse_unconfirmed_critical(render, tmp_path, monkeypatch):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    train = _load_train(out)
    base = _git(out, "rev-parse", "main").stdout.strip()
    tip = _git(out, "rev-parse", "risky").stdout.strip()
    monkeypatch.setattr(train, "_armed_env_problem", lambda: None)
    monkeypatch.setattr(train, "_armed_origin", lambda _root: "endpoint")
    monkeypatch.setattr(train, "_armed_review_current", lambda *_args: True)
    monkeypatch.setattr(train, "_armed_reports", lambda *_args: ("reports", None))
    monkeypatch.setattr(train, "_armed_staged_problem", lambda *_args: None)
    generation = {"generation": "generation", "endpoint_digest": hashlib.sha256(b"endpoint").hexdigest()}
    monkeypatch.setattr(train, "arm_state", lambda _root: {"state": "armed", **generation})
    context = {
        "home": str(out), "worktree": str(out), "branch": "risky", "tip": base,
        "endpoint": "endpoint", "review": {}, "old": base, "new": tip,
        "report_digest": "reports", **generation,
    }

    assert "unconfirmed" in (train._armed_authorize(context) or "")
    assert "unconfirmed" in (train._armed_veto(out, {}, "risky", tip=tip, base=base) or "")


@pytest.mark.parametrize(("add_phase", "rebase"), [(False, False), (True, False), (False, True)])
def test_new_issue_alias_cannot_hide_a_reviewed_critical_plan(render, tmp_path, add_phase, rebase):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=7-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    if add_phase:
        (out / ".process-work/plans/another-phase.md").write_text("# Another phase\n\nissue: #7\nrisk: low\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "lower earlier risk")
    if rebase:
        _git(out, "checkout", "-q", "main")
        _git(out, "commit", "--allow-empty", "-qm", "advance integration")
        _git(out, "checkout", "-q", "risky")
        _git(out, "rebase", "main")
        base = _git(out, "rev-parse", "main").stdout.strip()
    assert [h.reason for h in _hold_module(out).status(out, "HEAD", base)] == ["downgrade-unconfirmed"]


def test_a_plan_deleted_before_departure_base_is_not_a_new_hold(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    (out / RISK_PLAN).unlink()
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "retire plan")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "--ff-only", "risky")
    _branch(out, "other", {"src/other.py": "pass\n"})
    assert _hold_module(out).status(out, "other", "main") == []
