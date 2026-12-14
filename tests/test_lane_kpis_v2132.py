"""Lane and nightly measurements across library, web and pipeline projects."""
import json
import shlex
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from _helpers import init_repo, load_script
from test_select_armed import nightly_repo as nightly_repo
from test_select_armed import repo as repo
from test_select_armed import ts
from test_train import _aborting, _branch, _git, _train


@pytest.fixture
def cockpit(render, tmp_path):
    root = render(tmp_path, {"project_name": "library", "modules": {"telemetry": True}})
    init_repo(root)
    script = root / "scripts/process/process_kpis.py"
    return root, load_script(script)


def _phases(root, rows):
    path = root / ".git/process-train/phases.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


@pytest.mark.parametrize("shape", ["web", "lib"])
def test_attempt_lanes_from_kept_lines(render, tmp_path, monkeypatch, shape):
    root = render(tmp_path / "project", {"project_name": shape, "modules": {}})
    init_repo(root)
    _branch(root, "alpha", {"src/alpha.py": "alpha\n"})
    if shape == "web":
        lines = [
            "lane: remote host lane=edge fp=fp id=1 busy_window=0",
            "lane: remote host lane=edge fp=fp id=1 busy_window=0",
            "lane: remote other lane=spare fp=fp id=2 busy_window=0",
        ]
        expected = {"remote:edge": 1, "remote:spare": 1}
    else:
        lines = ["local suite"]
        expected = {"no-summary": 1}
    ssh = tmp_path / "ssh"
    marker = tmp_path / "ssh-used"
    ssh.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\nexit 99\n")
    ssh.chmod(0o755)
    monkeypatch.setenv("PROCESS_LANE_SSH", str(ssh))
    cmd = "printf '%s\\n' " + " ".join(map(shlex.quote, lines))
    before = datetime.now(timezone.utc).replace(microsecond=0)
    run = _train(root, "run", "--force", "--suite", cmd)
    assert run.returncode == 0, run.stdout + run.stderr
    row = json.loads((root / ".git/process-train/phases.jsonl").read_text())
    assert row["rounds"][0]["runs"]["first"]["lanes"] == expected
    assert before <= datetime.fromisoformat(row["started"]) <= datetime.fromisoformat(row["ended"])
    assert row["landed_head"] is None
    assert not marker.exists()


def test_attempt_lane_counts_after_remote_abort(render, tmp_path, monkeypatch):
    abort = 'printf "%s\\n" "lane: remote host lane=edge fp=fp id=1 busy_window=0"; exit 75'
    run = _aborting(render, tmp_path, monkeypatch, n=1,
                    sh=lambda subset, cmd, nth: abort if nth == 1 else "green")
    results = run.measure["rounds"][0]["runs"]
    assert results["first"]["lanes"] == {"remote:edge": 1}
    assert results["retry_abort"]["lanes"] == {"no-summary": 1}


def test_attempt_no_summary_on_uncaptured_retries(render, tmp_path, monkeypatch):
    retry = 'printf "%s\\n" "lane: remote host lane=edge fp=fp id=1 busy_window=0"'
    run = _aborting(render, tmp_path, monkeypatch, n=1, retry="make retry",
                    sh=lambda subset, cmd, nth: "red" if nth == 1 else retry)
    assert run.measure["rounds"][0]["runs"]["retry_failed"]["lanes"] == {"no-summary": 1}


def test_attempt_no_summary_on_frontend_lane(render, tmp_path):
    from test_frontend_lane_train import board, project

    suite = 'printf "%s\\n" "lane: remote host lane=edge fp=fp id=1 busy_window=0"'
    root, _, _ = project(render, tmp_path, suite=suite)
    board(root)
    result = _train(root, "run", "--frontend-lane")
    assert result.returncode == 0, result.stdout + result.stderr
    row = json.loads((root / ".git/process-train/phases.jsonl").read_text())
    assert row["rounds"][0]["runs"]["frontend lane"]["lanes"] == {"no-summary": 1}


def test_train_records_abort_cause(render, tmp_path, monkeypatch):
    run = _aborting(render, tmp_path, monkeypatch, n=1,
                    sh=lambda subset, cmd, nth: "abort" if nth == 1 else "green")
    [abort] = run.measure["rounds"][0]["aborts"]
    assert abort["cause"] == "marker"


def test_train_records_published_head(render, tmp_path):
    root = render(tmp_path / "lib", {"project_name": "lib", "modules": {}})
    init_repo(root)
    origin = tmp_path / "origin.git"
    _git(root, "clone", "-q", "--bare", str(root), str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "fetch", "-q", "origin")
    _branch(root, "alpha", {"src/alpha.py": "alpha\n"})
    run = _train(root, "run", "--force", "--push", "--suite", "true")
    assert run.returncode == 0, run.stderr
    row = json.loads((root / ".git/process-train/phases.jsonl").read_text())
    assert row["landed_head"] == _git(root, "rev-parse", "origin/main").stdout.strip()


def test_selected_landing_is_recorded_if_local_fast_forward_fails(render, tmp_path):
    from test_select_armed_train import SELECTED, _call, _heads, _phase, _runs, _world

    root, env = _world(render, tmp_path)
    before, _ = _heads(root)
    path = root / "app/pay/new.py"
    _branch(root, "alpha", {"app/pay/new.py": "published = True\n"})
    # The origin creates the obstruction only after accepting the push.
    hook = tmp_path / "origin.git/hooks/post-receive"
    hook.write_text(f"#!/bin/sh\necho obstruction > {shlex.quote(str(path))}\n")
    hook.chmod(0o755)
    log = _call(root, env, "train", "run", "--force", "--push", rc=1)
    assert [row[1:] for row in _runs(env)] == [SELECTED], log
    head, published = _heads(root)
    assert head == before and published != before
    assert path.read_text() == "obstruction\n"
    row = _phase(root)
    assert row["result"] == "red"
    assert row["landed_head"] == published
    assert row["selected"] is True


def test_waste_lane_counts_and_legacy(cockpit):
    root, kpis = cockpit
    _phases(root, [{"rounds": [{"runs": {"first": {"n": 2, "suite_s": 1,
                                                    "lanes": {"remote:edge": 1, "no-summary": 1}}}}]},
                   {"rounds": [{"runs": {"first": {"n": 1, "suite_s": 2}}}]}])
    assert kpis.waste_table(root)["lane"] == {
        "counts": {"remote:edge": 1, "no-summary": 1},
        "attempts": 2,
        "unavailable": "unavailable: predates lane attribution (1 rows)",
    }


def test_not_green_classes(cockpit):
    root, kpis = cockpit
    blame = {"offender": {"rule": "bisect"}}
    rows = [{"result": "red", "rounds": [{"red_path": path}]} for path in
            ("dropped:alpha", "conflicts", "undefined", "green", "none-survived", "surprise")]
    rows += [
        {"result": "red", "rounds": [blame, {"red_path": path}]}
        for path in ("aborted", "suite-aborted", "base-red", "push-rejected")
    ]
    rows += [{"result": "red", "rounds": [blame]},
             {"result": "red", "deployed": False, "branches": ["alpha"]},
             {"result": "preboard"}, {"result": "green"}]
    _phases(root, rows)
    result = kpis.waste_table(root)["trains"]
    assert result["classes"] == {"after-merge": 2, "environment": 1, "train-aborted": 1,
                                  "base": 1, "passenger": 1, "not-blamed": 5, "unknown": 1}
    assert result["runs"] == 13
    assert result["preboard"] == 1
    assert result["product_red"] == pytest.approx(1 / 13)
    assert result["blamed_then_stopped"] == 4


def test_published_train_that_aborts_is_after_merge(cockpit):
    root, kpis = cockpit
    landing = _git(root, "rev-parse", "HEAD").stdout.strip()
    row = {"landed_head": landing, "rounds": [{"red_path": "aborted"}]}
    _phases(root, [{**row, "result": "red"}, {**row, "result": "green"}])
    classes = kpis.waste_table(root)["trains"]["classes"]
    assert classes["after-merge"] == 1
    assert classes["train-aborted"] == 0


def test_wall_includes_staging(cockpit, monkeypatch, capsys):
    root, kpis = cockpit
    now = datetime.now(timezone.utc)
    started = now - timedelta(minutes=5)
    row = {"result": "green", "suite": 10, "started": started.isoformat(), "ended": now.isoformat()}
    _phases(root, [{**row, "started": (started - timedelta(days=1)).isoformat()}, {},
                   *[row] * 24, {**row, "started": now.isoformat()}])
    result = kpis.waste_table(root, started, now)["trains"]
    assert result["runs"] == 24 and result["legacy"] == 1
    assert result["wall_s"] == {"n": 24, "median": 300, "p90": 300}
    assert result["phase_sum_s"]["median"] == 10
    monkeypatch.setattr(kpis, "ROOT", root)
    kpis.train_phases(since=started)
    assert "(25 runs" in capsys.readouterr().out


def test_abort_seconds_bound_only_when_unambiguous(cockpit):
    root, kpis = cockpit
    _phases(root, [{"rounds": [
        {"runs": {"retry_abort": {"n": 1, "suite_s": 5}},
         "aborts": [{"cause": "memory-host"}, {"cause": "disk-full", "ended": None}]},
        {"runs": {"retry_abort": {"n": 1, "suite_s": 7}}, "aborts": [{"cause": "marker"}]},
        {"runs": {"retry_abort": {"n": 1, "suite_s": 3}}, "aborts": [{"cause": None}]},
    ]}])
    result = kpis.waste_table(root)["aborts"]
    assert result["counts"] == {"disk-full": 1, "marker": 1, "memory-host": 1, "unattributed": 1}
    assert result["retry_abort_s"] == {"marker": 7, "unattributed": 8}


def test_train_phases_adds_one_line_only(cockpit, monkeypatch, capsys):
    root, kpis = cockpit
    monkeypatch.setattr(kpis, "ROOT", root)
    _phases(root, [{"suite": 100.0} for _ in range(8)] + [{"plan": 30, "suite": 100} for _ in range(2)])
    assert kpis.train_phases() == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:5] == [
        "[train-phases] the last 20 train runs",
        "  plan      median     30 s, max     30 s (in 2/2 runs)",
        "  suite     median    100 s, max    100 s (in 10/10 runs)",
        "  no stage times recorded yet",
        "  0/10 runs ended red, 0 stopped by the preflight (the host, not a passenger)",
    ]
    assert len(lines) == 8
    assert sum("wall median" in line for line in lines) == 1


@pytest.fixture
def recorded(monkeypatch):
    rows = []
    monkeypatch.setitem(sys.modules, "observe_events",
                        SimpleNamespace(record_row=lambda root, kind, row: rows.append((kind, row.copy()))))
    return rows


@pytest.mark.parametrize(("mode", "expected", "rc"), [
    ("refusal", "refused", 2), ("prior-green", "refused", 2), ("busy", "busy", 75),
    ("abort", "unjudged", 75), ("stale", "unjudged", 2), ("red", "red", 1),
    ("green", "green", 0), ("error", "error", 2), ("status", None, 1),
])
def test_nightly_row_per_path(nightly_repo, monkeypatch, recorded, mode, expected, rc):
    import train

    root = nightly_repo
    path = root / ".git/process-nightly/full.json"
    if mode == "prior-green":
        assert ts.nightly(root, status=False) == 0
        recorded.clear()
    if mode in ("refusal", "prior-green"):
        monkeypatch.setattr(train, "_refuse_git_overrides", lambda: True)
    elif mode == "abort":
        monkeypatch.setattr(ts, "run", lambda *a, **kw: 75)
    elif mode == "error":
        def fail(*args, **kwargs):
            raise OSError("suite error")
        monkeypatch.setattr(ts, "run", fail)
    monkeypatch.setenv("NIGHT_MODE", mode)
    previous = path.read_bytes() if path.exists() else None
    if mode == "busy":
        with train._TrainLock(root):
            assert ts.nightly(root, status=False) == rc
    else:
        assert ts.nightly(root, status=mode == "status") == rc
    if expected is None:
        assert recorded == []
        return
    [(kind, row)] = recorded
    assert kind == "nightly"
    assert row["result"] == expected
    head = None if expected in ("refused", "busy") else _git(root, "rev-parse", "HEAD").stdout.strip()
    assert row["head"] == head
    assert row["at"] == row["started_at"] and row["attempt"].startswith("nightly:full:")
    if expected in ("refused", "busy"):
        assert (path.read_bytes() if path.exists() else None) == previous


def test_nightly_capture_failure_and_phases_guard(nightly_repo, monkeypatch, capsys):
    path = _phases(nightly_repo, [{"unattributed": [{"branch": "alpha"}]}])
    before = path.read_bytes()

    def fail(*args):
        raise OSError("capture failure")

    monkeypatch.setitem(sys.modules, "observe_events", SimpleNamespace(record_row=fail))
    assert ts.nightly(nightly_repo, status=False) == 0
    out = capsys.readouterr()
    assert "nightly — green, recorded" in out.out
    assert "capture failure" in out.err
    assert path.read_bytes() == before


@pytest.mark.parametrize(("code", "result", "rc"), [
    ("raise SystemExit(0)", "green", 0), ("raise SystemExit(1)", "red", 1),
    ("raise SystemExit(75)", "aborted", 75), ("raise SystemExit(42)", "red", 42),
    ("import os, signal; os.kill(os.getpid(), signal.SIGTERM)", "aborted", 143),
    (None, "launch-failed", 127),
])
def test_nightly_job_outcomes(tmp_path, monkeypatch, recorded, code, result, rc):
    _git(tmp_path, "init", "-q")
    monkeypatch.chdir(tmp_path)
    cmd = [sys.executable, "-c", code] if code is not None else [str(tmp_path / "missing")]
    assert ts.main(["nightly", "--job", "backfill", "--", *cmd]) == rc
    [(_, row)] = recorded
    assert (row["job"], row["head"], row["result"]) == ("backfill", None, result)
    assert not (tmp_path / ".git/process-nightly").exists()
    assert not (tmp_path / ".git/process-train").exists()


def _schedule(root, since, **jobs):
    path = root / "docs/process/kpi.json"
    path.write_text(json.dumps({"nightly": {"since": since.isoformat(), "jobs": jobs}}))
    return path


def _attempt(job, day, result, *, hour=12, offset=0, head=None):
    at = datetime.combine(day, datetime.min.time(), timezone(timedelta(hours=offset))) + timedelta(hours=hour)
    when = at.isoformat()
    return {"job": job, "head": head, "at": when, "started_at": when,
            "attempt": f"nightly:{job}:{at.timestamp()}:1", "local_date": day.isoformat(), "result": result}


def test_nightly_calendar(cockpit, monkeypatch):
    root, kpis = cockpit
    today = date(2026, 11, 16)
    first = today - timedelta(days=14)
    assert kpis.nightly_report(root, [], today=today) == "unavailable: nightly schedule not declared"
    _schedule(root, first, ui={"days": ["mon", "tue", "wed", "thu", "fri"]})
    rows = [_attempt("ui", first, "green", hour=1, offset=9), _attempt("ui", first, "red"),
            _attempt("ui", first, "busy", hour=16), _attempt("ui", first + timedelta(days=1), "aborted"),
            _attempt("ui", today, "green")]
    read = []

    def runs(root, since, until, kind):
        read.append((since, until, kind))
        return rows, {}

    monkeypatch.setattr(kpis, "runs_rows", runs, raising=False)
    report = kpis.nightly_report(root, [], today=today)["ui"]
    assert (report["scheduled"], report["judged"], report["red"], report["target"]) == (10, 1, 1, .85)
    assert report["missed"] == {"aborted": 1, "absent": 8}
    assert read == [(first, today - timedelta(days=1), "nightly")]


def test_schedule_in_kpi_config_only(cockpit, monkeypatch):
    root, kpis = cockpit
    today = date.today()
    monkeypatch.syspath_prepend(str(root / "scripts/process"))
    import testing_config
    before = testing_config.load(root)
    _schedule(root, today - timedelta(days=14), full={"days": ["never"]})
    assert kpis.nightly_report(root, [], today=today) == "unavailable: kpi.json nightly malformed"
    assert testing_config.load(root) == before


def test_possible_selection_miss_by_commit(cockpit, monkeypatch):
    root, kpis = cockpit
    today = date.today()
    first = today - timedelta(days=14)
    _schedule(root, first, full={"days": "daily"})
    base = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "commit", "--allow-empty", "-qm", "selected landing")
    landed = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "commit", "--allow-empty", "-qm", "red tip")
    red = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "checkout", "--detach", base)
    _git(root, "commit", "--allow-empty", "-qm", "divergent landing")
    divergent = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "checkout", "--detach", base)
    _git(root, "commit", "--allow-empty", "-qm", "ordinary landing")
    _git(root, "merge", "--no-ff", "-m", "merge side", divergent)
    with_side_parent = _git(root, "rev-parse", "HEAD").stdout.strip()
    attempts = [_attempt("full", first + timedelta(days=i), result, head=head)
                for i, (result, head) in enumerate([
                    ("red", base), ("green", base), ("red", red), ("red", red),
                    ("red", with_side_parent), ("red", "0" * 40),
                ])]
    attempts.append(_attempt("full", first + timedelta(days=3), "green", hour=18, head=red))
    monkeypatch.setattr(kpis, "runs_rows", lambda *_: (attempts, {}), raising=False)
    phase_rows = [{"selected": True, "landed_head": landed},
                  {"selected": True, "landed_head": divergent, "ended": attempts[2]["at"]}]
    report = kpis.nightly_report(root, phase_rows, today=today)
    full = report["full"]
    assert (full["possible_selection_misses"], full["unattributed_reds"]) == (2, 3)
    assert (full["green"], full["red"]) == (2, 4)
    assert "confirmed" not in "\n".join(kpis._nightly_lines(report))


def test_green_second_parent_cannot_bound_a_selection_miss(cockpit, monkeypatch):
    root, kpis = cockpit
    today = date.today()
    green_day = today - timedelta(days=2)
    _schedule(root, green_day, full={"days": "daily"})
    base = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "commit", "--allow-empty", "-qm", "selected landing")
    landed = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "checkout", "--detach", base)
    _git(root, "commit", "--allow-empty", "-qm", "green side")
    green = _git(root, "rev-parse", "HEAD").stdout.strip()
    _git(root, "checkout", "--detach", landed)
    _git(root, "merge", "--no-ff", "-m", "merge green side", green)
    red = _git(root, "rev-parse", "HEAD").stdout.strip()
    assert not kpis._selected_between(root, green, red, {landed})
    attempts = [_attempt("full", green_day, "green", head=green),
                _attempt("full", today - timedelta(days=1), "red", head=red)]
    monkeypatch.setattr(kpis, "runs_rows", lambda *_: (attempts, {}))
    full = kpis.nightly_report(root, [{"selected": True, "landed_head": landed}], today=today)["full"]
    assert (full["possible_selection_misses"], full["unattributed_reds"]) == (0, 1)


@pytest.mark.parametrize(("shape", "jobs"), [
    ("lib", ("full",)), ("web", ("full", "ui")), ("pipe", ("backfill",)),
])
def test_nightly_report_shapes(cockpit, monkeypatch, capsys, shape, jobs):
    root, kpis = cockpit
    today = date.today()
    first = today - timedelta(days=14)
    _schedule(root, first, **{job: {"days": "daily"} for job in jobs})
    if shape != "pipe":
        _phases(root, [{"result": "green"}])
    monkeypatch.setattr(kpis, "runs_rows", lambda *_: ([_attempt(job, first, "green") for job in jobs], {}),
                        raising=False)
    monkeypatch.setattr(kpis, "ROOT", root)
    assert kpis.train_phases() == 0
    output = capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["process_kpis.py", "waste", "--json"])
    assert kpis.main() == 0
    waste = json.loads(capsys.readouterr().out)
    for job in jobs:
        assert f"nightly {job}: judged 1/14 scheduled" in output
        assert waste["nightly"][job]["judged"] == 1


def test_record_to_report_contract(cockpit, monkeypatch):
    root, kpis = cockpit
    monkeypatch.syspath_prepend(str(root / "scripts/process"))
    before = date.today()
    assert ts._nightly_job(root, "backfill", [sys.executable, "-c", "pass"]) == 0
    [stored], coverage = kpis.runs_rows(root, before, date.today(), "nightly")
    assert (stored["kind"], stored["job"], stored["head"], stored["result"]) == ("nightly", "backfill", None, "green")
    assert stored["at"] == stored["started_at"]
    assert stored["attempt"].startswith("nightly:backfill:")
    month = datetime.fromisoformat(stored["at"]).astimezone(timezone.utc).strftime("%Y-%m")
    assert month in coverage
    day = date.fromisoformat(stored["local_date"])
    tomorrow = day + timedelta(days=1)
    _schedule(root, day, backfill={"days": "daily"})
    assert kpis.nightly_report(root, [], today=tomorrow)["backfill"]["judged"] == 1


def test_nightly_job_timeout(tmp_path, monkeypatch, recorded):
    _git(tmp_path, "init", "-q")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ts, "_nightly_timeout", lambda cfg: .01)
    assert ts.main(["nightly", "--job", "ui", "--", sys.executable, "-c",
                    "import time; time.sleep(30)"]) == 75
    [(_, row)] = recorded
    assert row["result"] == "aborted"


@pytest.mark.parametrize("configured", [None, 7200])
def test_nightly_job_uses_project_or_default_timeout(tmp_path, monkeypatch, recorded, configured):
    import train

    if configured is not None:
        config = tmp_path / ts.testing_config.CONFIG
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"merge_suite_timeout": configured}))
    timeouts = []

    def run(cmd, *, cwd, timeout):
        timeouts.append(timeout)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ts, "run_isolated", run)
    assert ts._nightly_job(tmp_path, "backfill", ["runner"]) == 0
    assert timeouts == [train.DEFAULT_SUITE_TIMEOUT if configured is None else configured]


def test_nightly_bare_separator_keeps_parser_exit(nightly_repo, recorded, capsys):
    with pytest.raises(SystemExit) as exc:
        ts.main(["nightly", "--"])
    assert exc.value.code == 2
    assert "unrecognized arguments: --" in capsys.readouterr().err
    assert recorded == []


def test_nightly_unreadable_attempt_is_visible(cockpit, monkeypatch):
    root, kpis = cockpit
    today = date.today()
    _schedule(root, today - timedelta(days=14), full={"days": "daily"})
    row = _attempt("full", today - timedelta(days=1), "green")
    del row["local_date"]
    monkeypatch.setattr(kpis, "runs_rows", lambda *_: ([row], {}), raising=False)
    assert kpis.nightly_report(root, [], today=today) == "unavailable: malformed nightly observation"


def test_nightly_reader_exception_keeps_both_commands_working(cockpit, monkeypatch, capsys):
    root, kpis = cockpit
    _schedule(root, date.today() - timedelta(days=1), full={"days": "daily"})

    def read(*args):
        raise TypeError("reader failed")

    monkeypatch.setattr(kpis, "runs_rows", read)
    monkeypatch.setattr(kpis, "ROOT", root)
    assert kpis.train_phases() == 0
    assert "unavailable: nightly observations: reader failed" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["process_kpis.py", "waste", "--json"])
    assert kpis.main() == 0
    assert json.loads(capsys.readouterr().out)["nightly"] == "unavailable: nightly observations: reader failed"


def test_nightly_missing_reader_does_not_import_itself(cockpit, monkeypatch):
    root, kpis = cockpit
    today = date.today()
    _schedule(root, today - timedelta(days=1), full={"days": "daily"})
    monkeypatch.delattr(kpis, "runs_rows")
    monkeypatch.setitem(sys.modules, "process_kpis", SimpleNamespace(runs_rows=lambda *_: []))
    assert kpis.nightly_report(root, [], today=today) == "unavailable: nightly observations"


@pytest.mark.parametrize("shape", ["lib", "pipe"])
def test_no_second_host_unchanged(tmp_path, monkeypatch, recorded, capfd, request, shape):
    ssh = tmp_path / "ssh"
    marker = tmp_path / "ssh-used"
    ssh.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\nexit 99\n")
    ssh.chmod(0o755)
    monkeypatch.setenv("PROCESS_LANE_SSH", str(ssh))
    if shape == "lib":
        root = request.getfixturevalue("nightly_repo")
        # Narrow the synthetic policy to one stack with no lanes.
        config_path = root / ts.testing_config.CONFIG
        config = json.loads(config_path.read_text())
        config["stacks"].pop("web")
        config["train_select"]["select_stacks"] = ["app"]
        config["select_shadow"]["select_stacks"] = ["app"]
        config_path.write_text(json.dumps(config))
        _git(root, "commit", "-qam", "library profile")
        _git(root, "push", "-q", "origin", "main")
        assert ts.nightly(root, status=False) == 0
        baseline = capfd.readouterr()
        first = ts.read_record(root)
        monkeypatch.setattr(ts, "_record_nightly", lambda *_: None)
        assert ts.nightly(root, status=False) == 0
        assert capfd.readouterr() == baseline
        second = ts.read_record(root)
        for key in ("result", "head", "tree", "green_head", "proved_stages"):
            assert first[key] == second[key]
    else:
        _git(tmp_path, "init", "-q")
        monkeypatch.chdir(tmp_path)
        command = [sys.executable, "-c", "import sys; print(sys.argv[1]); raise SystemExit(42)", "a; b"]
        baseline = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
        assert ts.main(["nightly", "--job", "backfill", "--", *command]) == baseline.returncode
        actual = capfd.readouterr()
        assert (actual.out, actual.err) == (baseline.stdout, baseline.stderr)
        assert not (tmp_path / ".git/process-train").exists()
    assert len(recorded) == 1
    assert not marker.exists()
