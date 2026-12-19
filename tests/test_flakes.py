"""flakes.py (#490): the one retry rule — ids, budget, positive evidence, the
remote lane binding (A6/A7), the ledger."""
import contextlib
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"


def _flakes():
    sys.path.insert(0, str(PROC))
    return importlib.import_module("flakes")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


# --- retry_plan ---------------------------------------------------------------------

def test_retry_plan_gains_unit_only_for_a_healable_suite_red():
    f = _flakes()
    assert f.retry_plan("suite", "make retry", healable=True)[0] == "unit"
    assert f.retry_plan("gates", None, healable=True)[0] == "gates"
    assert f.retry_plan("suite", "make retry")[0] == "failed"
    assert f.retry_plan("suite", None)[0] == "full"


# --- budget, lastfailed ---------------------------------------------------------------

def test_the_budget_is_k_failed_testcases_run_wide():
    f = _flakes()
    assert f.RETRY_MAX_IDS == 5
    assert f.within_budget(2 + 2) and not f.within_budget(3 + 3) and not f.within_budget(0)


def test_lastfailed_ids_moved_with_their_checks(tmp_path):
    f = _flakes()
    p = tmp_path / "lastfailed"
    p.write_text(json.dumps({"t.py::a": True}))
    assert f.lastfailed_ids(p) == ["t.py::a"]
    p.write_text("[]")
    with pytest.raises(f.Unread, match="not a JSON object"):
        f.lastfailed_ids(p)


# --- A6 / A7 (T9) -------------------------------------------------------------------

LINE = "lane: remote vm1 lane=test fp=ab12 id=r-1 busy_window=0"


def test_lane_summary_line_parses_the_agreed_format():
    f = _flakes()
    lines, bad = f.lane_lines(f"collected 3 items\n{LINE}\n"
                              "lane: remote vm1 lane=test fp=ab12 id=r-2 busy_window=1\n"
                              "lane: remote vm1 fp=ab12 id=r-3 busy_window=0\n"           # no lane=
                              "lane: remote vm1 lane=test fp=ab12 id=r-4 busy_window=2\n")  # not 0|1
    assert lines == [f.LaneLine("vm1", "test", "ab12", "r-1", False), f.LaneLine("vm1", "test", "ab12", "r-2", True)]
    assert bad == 2


def test_remote_unit_heal_needs_same_lane_and_fp():
    f = _flakes()
    s = ["\nlanes=test@vm1:ab12"] * 3
    assert f.lane_binding("test", {"test"}, LINE, LINE.replace("r-1", "r-2"), s) == (None, False)
    why, _ = f.lane_binding("test", {"test"}, LINE, LINE.replace("fp=ab12", "fp=cd34"), s)
    assert "fingerprint" in why
    why, _ = f.lane_binding("test", {"test"}, LINE, LINE.replace("vm1", "vm2"), s)
    assert "another host" in why
    # two parallel lanes on one host: the unit's own lines decide, the other lane's are ignored
    other = "lane: remote vm1 lane=e2e fp=ab12 id=r-9 busy_window=0"
    assert f.lane_binding("test", {"test", "e2e"}, f"{LINE}\n{other}", LINE, s)[0] is None
    # a busy window is recorded: the heal binds but does not count
    assert f.lane_binding("test", {"test"}, LINE, LINE.replace("busy_window=0", "busy_window=1"), s) == (None, True)
    # the suffix changed, or is unknown
    assert f.lane_binding("test", {"test"}, LINE, LINE, [s[0], s[0], "\nlanes=test@vm2:ab12"])[0]
    assert f.lane_binding("test", {"test"}, LINE, LINE, [None, None, None])[0]
    # a malformed line is a missing one
    assert "malformed" in f.lane_binding("test", {"test"}, LINE, "lane: remote vm1 lane=test", s)[0]


def test_remote_heal_refuses_mixed_local_remote():
    f = _flakes()
    s = ["\nlanes=test@vm1:ab12"] * 3
    assert "local" in f.lane_binding("test", {"test"}, LINE, "1 passed", s)[0]      # remote, then local
    assert "local" in f.lane_binding("test", {"test"}, "1 failed", LINE, s)[0]      # local, then remote
    assert "no summary line" in f.lane_binding("test", {"test"}, "1 failed", "1 passed", s)[0]
    assert f.lane_binding(None, set(), "1 failed", "1 passed", ["", "", ""]) == (None, False)  # local unit
    assert "not remote" in f.lane_binding("test", set(), LINE, LINE, ["", "", ""])[0]


# --- memory ---------------------------------------------------------------------------

def test_oom_delta_counts_only_a_known_rise():
    f = _flakes()
    assert f.oom_delta(3, 5) == 2 and f.oom_delta(None, 5) == 0 and f.oom_delta(5, 5) == 0
    assert f.oom_counter() is None or isinstance(f.oom_counter(), int)


# --- the ledger -----------------------------------------------------------------------

def test_three_heals_in_fourteen_days_make_a_flaky_finding(repo):
    f = _flakes()
    now = 10 * 86400 * 3
    old = now - 15 * 86400
    f.record(repo, [{"t": old, "event": "healed", "id": "t::a", "unit": "u", "tree": "x", "run": "train"}])
    f.record(repo, [{"t": now - 60, "event": "healed", "id": "t::a", "unit": "u", "tree": "x", "run": "finish"}] * 2)
    assert f.flaky_findings(repo, now=now) == []  # the old one is outside the window
    f.record(repo, [{"t": now - 30, "event": "healed", "id": "t::a", "unit": "u", "tree": "x",
                     "run": "test_select", "busy_window": True}])
    assert f.flaky_findings(repo, now=now) == []  # a busy-window heal is recorded, not counted
    f.record(repo, [{"t": now - 10, "event": "healed", "id": "t::a", "unit": "u", "tree": "x", "run": "train"},
                    {"t": now - 10, "event": "environment", "id": None, "unit": "u", "tree": "x", "run": "train",
                     "reason": "memory-host"}])
    (hit,) = f.flaky_findings(repo, now=now)
    assert hit["kind"] == "flaky" and hit["severity"] == "high" and hit["test_id"] == "t::a"
    assert set(hit) >= {"kind", "severity", "what", "because"}


def test_a_broken_byte_in_the_ledger_costs_its_line_only(repo):
    # m3: one invalid UTF-8 byte never stops the ledger
    f = _flakes()
    f.record(repo, [{"event": "healed", "id": "a"}])
    with open(f.ledger_path(repo), "ab") as fh:
        fh.write(b'{"id": "\xff"}\n')
    assert f.record(repo, [{"event": "healed", "id": "b"}])
    assert [e["id"] for e in f.ledger(repo)][0::2] == ["a", "b"]


def test_a_concurrent_append_loses_no_line(repo):
    f = _flakes()
    ts = [threading.Thread(target=f.record, args=(repo, [{"event": "healed", "id": f"t::{i}", "unit": "u"}]))
          for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(e["id"] for e in f.ledger(repo)) == sorted(f"t::{i}" for i in range(8))


def test_the_ledger_trims_to_its_bound(repo, monkeypatch):
    f = _flakes()
    monkeypatch.setattr(f, "LEDGER_LINES", 3)
    for i in range(5):
        f.record(repo, [{"event": "healed", "id": f"t::{i}", "unit": "u"}])
    assert [e["id"] for e in f.ledger(repo)] == ["t::2", "t::3", "t::4"]
    monkeypatch.setattr(f, "LEDGER_BYTES", 120)
    f.record(repo, [{"event": "healed", "id": "t::5", "unit": "u"}])
    path = f.ledger_path(repo)
    assert path.stat().st_size <= 120 and f.ledger(repo)[-1]["id"] == "t::5"
    assert not (path.parent / "process-flakes.jsonl").read_text().startswith(" ")


def test_flaky_findings_on_a_full_ledger_stay_fast(repo):
    import time
    f = _flakes()
    f.record(repo, [{"event": "healed", "id": f"t::{i % 50}", "unit": "u", "tree": "x", "run": "train"}
                    for i in range(f.LEDGER_LINES)])
    t0 = time.monotonic()
    assert len(f.flaky_findings(repo)) == 50
    assert time.monotonic() - t0 < 2.0


# --- certifying_run: one attempt, one unit re-run, the verdict ---------------------------

SUITE = r'''
import json, os, subprocess, sys, time
from pathlib import Path
plan = json.loads(Path(os.environ["SUITE_PLAN"]).read_text())
count = Path(os.environ["SUITE_PLAN"] + ".n")
n = int(count.read_text()) if count.exists() else 0
count.write_text(str(n + 1))
with open(os.environ["SUITE_PLAN"] + ".w", "a") as fh:
    fh.write(os.environ.get("PROCESS_TEST_WORKERS", "-") + "\n")
step = plan[min(n, len(plan) - 1)]
gitdir = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], capture_output=True, text=True).stdout.strip())
folder = gitdir / "merge-suite"
folder.mkdir(exist_ok=True)
if step.get("stages", True):
    (folder / "stages").write_text(" ".join(step.get("names", ["unit"])) + "\n")
if step.get("print"):
    print(step["print"])
if step.get("abort"):
    with open(os.environ["PROCESS_SUITE_ABORT"], "a") as fh:
        fh.write(step["abort"] + "\n")
if step.get("dirty"):
    Path("dirty.txt").write_text("x")
cases = step.get("cases")
if cases is not None:
    Path("reports").mkdir(exist_ok=True)
    rows = "".join(f"<testcase classname='{k.split('::')[0]}' name='{k.split('::')[1]}'>"
                   + ("" if o == "pass" else f"<{o}/>") + "</testcase>" for k, o in cases)
    Path("reports/unit.xml").write_text(f"<testsuite errors='0'>{rows}</testsuite>")
for name, code in step.get("markers", {"unit": step.get("rc", 0)}).items():
    (folder / f"{name}.time").write_text(f"{time.time()} {time.time()} {code}\n")
print("suite step", n, flush=True)
sys.exit(step.get("rc", 0))
'''

RED = [("t::a", "pass"), ("t::b", "failure")]
GREEN = [("t::a", "pass"), ("t::b", "pass")]


@pytest.fixture
def suite(repo, tmp_path):
    from types import SimpleNamespace
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    (repo / ".gitignore").write_text("reports/\n")
    (repo / "suite.py").write_text(SUITE)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "s"], check=True)
    plan = tmp_path / "plan.json"
    f = _flakes()
    import certificate
    entry = {"stage": "unit", "rootdir": ".", "lastfailed": None, "stack": None, "lane": None}
    said = []

    def go(steps, *, red_ids=(entry,), heal=True, workers=None):
        plan.write_text(json.dumps(steps))
        for suffix in (".n", ".w"):
            with contextlib.suppress(FileNotFoundError):
                Path(str(plan) + suffix).unlink()
        cwd = os.getcwd()
        os.chdir(repo)
        try:
            return f.certifying_run(repo, [sys.executable, "suite.py"],
                                    env={**os.environ, "SUITE_PLAN": str(plan)}, red_ids=list(red_ids),
                                    run="finish", before_tree=certificate.evidence_tree(repo), heal=heal,
                                    workers=workers, out=lambda text, end="\n": said.append(text))
        finally:
            os.chdir(cwd)
    return SimpleNamespace(go=go, f=f, repo=repo, entry=entry, said=said, plan=plan, cert=certificate)


def test_a_green_first_run_is_green_without_retried(suite):
    r = suite.go([{"cases": GREEN}])
    assert r.state == "green" and r.retried == ()


def test_a_custom_command_never_heals(suite):
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": GREEN}], heal=False)
    assert r.state == "red"


def test_an_abort_marker_is_an_environment_abort(suite):
    r = suite.go([{"cases": RED, "rc": 1, "abort": "lane-busy full"}])
    assert r.state == "aborted" and "lane-busy" in r.reason


def test_rc_0_with_a_marker_line_is_green(suite):
    assert suite.go([{"cases": GREEN, "abort": "watchdog"}]).state == "green"


def test_a_memory_kill_repeats_once_with_half_the_workers(suite):
    r = suite.go([{"rc": 137, "print": "x"}, {"cases": GREEN}], workers=4)
    assert r.state == "green"
    assert Path(str(suite.plan) + ".w").read_text().split() == ["4", "2"]
    r = suite.go([{"rc": 137}, {"rc": 137}])
    assert r.state == "aborted" and r.reason == suite.f.MEMORY_ABORT
    assert Path(str(suite.plan) + ".w").read_text().split() == ["-", "-"]  # no baseline: nothing exported


# --- code review round 1: M2 (bounded reads), M3 (the marker, the timeout), refute 2 (a hang) ---

def test_a_fifo_in_place_of_a_sidecar_is_unread_without_blocking(tmp_path):
    f = _flakes()
    p = tmp_path / "0000.json"
    os.mkfifo(p)
    with pytest.raises(f.Unread, match="regular"):
        f._read_bounded(p)


def test_a_timed_out_run_is_red_not_a_memory_abort(repo):
    f = _flakes()
    said = []
    script = "import time\nprint('make: *** [unit] Killed', flush=True)\ntime.sleep(30)\n"
    r = f.run_once(repo, [sys.executable, "-c", script], env=dict(os.environ), timeout=1.5,
                   out=lambda text, end="\n": said.append(text))
    assert r.rc != 0 and r.cause is None, r
    assert any("did not finish" in s for s in said)


def test_run_once_exports_the_suite_deadline(repo):
    """v2.118 #497: the run's timeout reaches a remote lane inside as PROCESS_SUITE_DEADLINE,
    an inherited earlier one wins."""
    f = _flakes()
    script = "import os\nprint('DL', os.environ.get('PROCESS_SUITE_DEADLINE'))\n"
    said = []
    start = time.time()
    f.run_once(repo, [sys.executable, "-c", script], env=dict(os.environ), timeout=500,
               out=lambda text, end="\n": said.append(text))
    (got,) = [float(s.split()[1]) for s in "\n".join(said).splitlines() if s.startswith("DL ")]
    assert start + 499 < got < time.time() + 501
    said.clear()
    f.run_once(repo, [sys.executable, "-c", script], env={**os.environ, "PROCESS_SUITE_DEADLINE": "1000.0"},
               timeout=500, out=lambda text, end="\n": said.append(text))
    assert "DL 1000.0" in "\n".join(said)


def test_a_lane_busy_line_from_a_foreign_lane_dir_does_not_abort(repo, tmp_path):
    f = _flakes()
    own = tmp_path / "lanes"
    own.mkdir()
    script = ("import os\nopen(os.environ['PROCESS_SUITE_ABORT'],'a').write("
              f"'lane-busy full dir={tmp_path}/other pid=1\\n')\nraise SystemExit(1)\n")
    r = f.run_once(repo, [sys.executable, "-c", script], env={**os.environ, "PROCESS_LANE_DIR": str(own)},
                   out=lambda *a, **k: None)
    assert r.abort == () and r.cause is None, r
    script_own = script.replace(f"{tmp_path}/other", str(own))
    r = f.run_once(repo, [sys.executable, "-c", script_own], env={**os.environ, "PROCESS_LANE_DIR": str(own)},
                   out=lambda *a, **k: None)
    assert r.cause == "marker", r


def test_a_counted_lane_busy_line_reaches_the_callers_marker(repo, tmp_path):
    """v2.121 G: a gate's marker (the caller's PROCESS_SUITE_ABORT) learns of a lane
    given up in a nested run (`test_select.py run` → flakes.run_once with its own marker);
    a foreign directory's line is not passed on."""
    f = _flakes()
    own = tmp_path / "lanes"
    own.mkdir()
    outer = tmp_path / "outer-abort"
    outer.touch()
    env = {**os.environ, "PROCESS_LANE_DIR": str(own), "PROCESS_SUITE_ABORT": str(outer)}
    script = ("import os\nopen(os.environ['PROCESS_SUITE_ABORT'],'a').write("
              f"'lane-busy full dir={tmp_path}/other pid=1\\n')\nraise SystemExit(75)\n")
    f.run_once(repo, [sys.executable, "-c", script], env=env, out=lambda *a, **k: None)
    assert outer.read_text() == ""
    r = f.run_once(repo, [sys.executable, "-c", script.replace(f"{tmp_path}/other", str(own))], env=env,
                   out=lambda *a, **k: None)
    assert r.cause == "marker", r
    assert outer.read_text().splitlines() == [f"lane-busy full dir={own} pid=1"]


def test_the_abort_marker_is_read_bounded_and_without_control_characters(repo):
    f = _flakes()
    script = ("import os\nopen(os.environ['PROCESS_SUITE_ABORT'],'a').write("
              "'disk-full \\x1b[31mred\\n' + 'x' * 5000 + '\\n')\nraise SystemExit(1)\n")
    r = f.run_once(repo, [sys.executable, "-c", script], env=dict(os.environ), out=lambda *a, **k: None)
    assert r.cause == "marker" and "\x1b" not in r.abort[0] and all(len(ln) <= f.ABORT_LINE_CHARS for ln in r.abort)


def test_the_abort_marker_is_removed_even_when_unreadable(repo, monkeypatch):
    f = _flakes()
    monkeypatch.setattr(f, "abort_lines", lambda path, lane_dir=None: (_ for _ in ()).throw(OSError("boom")))
    r = f.run_once(repo, [sys.executable, "-c", "pass"], env=dict(os.environ), out=lambda *a, **k: None)
    assert r.rc == 0
    folder = Path(subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-common-dir"], capture_output=True,
                                 text=True, cwd=repo).stdout.strip())
    folder = (folder if folder.is_absolute() else repo / folder) / "process-suite-abort"
    assert not list(folder.iterdir())


def test_a_background_child_holding_the_output_does_not_hang_the_run(repo, monkeypatch):
    """Refute 2: `./server & pytest e2e; kill %1` with pytest red leaves the server on stdout."""
    import time
    f = _flakes()
    monkeypatch.setattr(f, "DRAIN_S", 0.5)
    t0 = time.monotonic()
    r = f.run_once(repo, ["sh", "-c", "sleep 30 & echo ok; exit 1"], env=dict(os.environ),
                   out=lambda *a, **k: None)
    assert r.rc == 1 and "ok" in r.text and time.monotonic() - t0 < 10, r


# --- the narrowed re-run (REPLAN v2): real pytest sessions under a fake merge suite ---------
# The suite runs its stages one after another; each stage runs its commands (pytest, or a
# plain command after "!") as an && chain and writes `<stage>.time`. A test fails once
# while the file FLAKE exists (it removes it), always while RED exists.

HEAL_SUITE = r'''
import json, os, subprocess, sys, time
from pathlib import Path
plan = json.loads(Path(os.environ["SUITE_PLAN"]).read_text())
gitdir = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], capture_output=True, text=True).stdout.strip())
folder = gitdir / "merge-suite"
folder.mkdir(exist_ok=True)
narrow = os.environ.get("PROCESS_HEAL_NARROW") == "1"
stages = plan.get("narrow_stages", plan["stages"]) if narrow else plan["stages"]
(folder / "stages").write_text(" ".join(stages) + "\n")
with open(os.environ["SUITE_PLAN"] + ".log", "a") as fh:
    fh.write(("narrow" if os.environ.get("PROCESS_HEAL_NARROW") == "1" else "full") + " "
             + os.environ.get("PYTEST_PLUGINS", "-") + "\n")
rc = 0
for name in stages:
    start, code = time.time(), 0
    for cmd in plan["steps"][name]:
        argv = cmd[1:] if cmd[:1] == ["!"] else [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *cmd]
        env = {**os.environ, **plan.get("env", {}).get(name, {})}
        code = subprocess.run(argv, env=env).returncode
        if code:
            break
    (folder / f"{name}.time").write_text(f"{start} {time.time()} {code}\n")
    rc = rc or code
for cmd in plan.get("after", []) + ([] if narrow else plan.get("after_first", [])):
    rc = subprocess.run(cmd).returncode or rc
sys.exit(rc)
'''

HEAL_TESTS = '''
import os
from pathlib import Path
def _once(name):
    p = Path(os.environ["STATE"]) / name
    if p.exists():
        p.unlink()
        return True
    return False
def test_ok(): pass
def test_flaky(): assert not _once("FLAKE"), "flaky"
def test_red(): assert not (Path(os.environ["STATE"]) / "RED").exists(), "real defect"
'''
FLAKY = "tu/test_u.py::test_flaky"
RED_ID = "tu/test_u.py::test_red"


@pytest.fixture
def heal(repo, tmp_path):
    from types import SimpleNamespace
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(repo), "config", k, v], check=True)
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    (repo / "suite.py").write_text(HEAL_SUITE)
    (repo / "tu").mkdir()
    (repo / "tu" / "test_u.py").write_text(HEAL_TESTS)
    (repo / "tu" / "test_v.py").write_text("def test_v(): pass\n")
    state = tmp_path / "state"
    state.mkdir()
    plan = tmp_path / "plan.json"
    f = _flakes()
    import certificate
    said = []
    entry = {"stage": "unit", "stack": None, "lane": None, "rootdir": ".", "lastfailed": None, "narrow": True}

    def commit(files=None):
        for name, text in (files or {}).items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "s"], check=True)

    def go(steps=None, *, stages=("unit",), env=None, after=(), red_ids=(entry,), flake=(), red=False,
           base=None, files=None, bind=True, host_lanes=frozenset(), budget=None, after_first=(),
           narrow_stages=None):
        commit(files)
        steps = steps or {"unit": [["tu/test_u.py"], ["tu/test_v.py"]]}
        stage_env = {s: ({"PROCESS_HEAL_STAGE": s} if bind else {}) for s in stages}
        for s, e in (env or {}).items():
            stage_env.setdefault(s, {}).update(e)
        plan.write_text(json.dumps({"stages": list(stages), "steps": steps, "env": stage_env,
                                    "after": [list(a) for a in after], "after_first": [list(a) for a in after_first],
                                    **({} if narrow_stages is None else {"narrow_stages": list(narrow_stages)})}))
        for name in flake:
            (state / name).write_text("x")
        if red:
            (state / "RED").write_text("x")
        with contextlib.suppress(FileNotFoundError):
            Path(str(plan) + ".log").unlink()
        run_env = {**os.environ, "SUITE_PLAN": str(plan), "STATE": str(state), "PYTHONDONTWRITEBYTECODE": "1",
                   **(base or {})}
        for k in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTEST_PLUGINS", "PYTHONPATH"):
            if not (base and k in base):
                run_env.pop(k, None)
        cwd = os.getcwd()
        os.chdir(repo)
        try:
            return f.certifying_run(repo, [sys.executable, "suite.py"], env=run_env, red_ids=list(red_ids),
                                    run="finish", before_tree=certificate.evidence_tree(repo),
                                    host_lanes=host_lanes, out=lambda text, end="\n": said.append(text),
                                    **({} if budget is None else {"budget": budget}))
        finally:
            os.chdir(cwd)

    def runs():
        p = Path(str(plan) + ".log")
        return p.read_text().splitlines() if p.exists() else []

    def sidecars(phase):
        (d,) = folder().glob("heal-*")
        return [json.loads(p.read_text()) for p in sorted((d / phase).glob("*.json"))]

    def folder():
        return Path(subprocess.run(["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
                                   capture_output=True, text=True).stdout.strip()) / "merge-suite"
    return SimpleNamespace(go=go, f=f, repo=repo, entry=entry, said=said, runs=runs, sidecars=sidecars,
                           folder=folder, state=state, cert=certificate)


def test_a_flaky_test_heals_by_the_whole_command_once_more_with_pytest_narrowed(heal):
    r = heal.go(flake=["FLAKE"])
    assert r.state == "green" and r.retried == (FLAKY,), (r, heal.said[-5:])
    assert heal.runs() == ["full pytest_heal", "narrow pytest_heal"]  # PROCESS_HEAL_NARROW on the re-run only
    again = heal.sidecars("rerun")
    assert again[0]["select"] == [FLAKY] and again[0]["items"] == [FLAKY]
    assert again[1]["select"] is None and again[1]["known"] is False  # the && chain never reached it: whole
    (line,) = heal.f.ledger(heal.repo)
    assert line["id"] == FLAKY and line["narrowed"] is True and line["unit"] == "unit"
    assert heal.cert.healed_complete(heal.repo, 0)


def test_the_stage_window_binds_a_session_without_process_heal_stage(heal):
    r = heal.go(flake=["FLAKE"], bind=False)
    assert r.state == "green", heal.said[-3:]


def test_a_retried_test_failing_again_is_red_with_again_and_the_first_markers_back(heal):
    r = heal.go(red=True)
    assert r.state == "red" and r.again and "failed again" in r.reason
    assert heal.runs() == ["full pytest_heal", "narrow pytest_heal"]
    assert heal.f.ledger(heal.repo) == []
    # Neon B2: a later --retry reads the first run, never the rejected one
    assert heal.sidecars("first")[0]["failed"] == [RED_ID]
    assert heal.cert.stage_markers(heal.repo)["unit"][2] != 0


def test_a_rejected_rerun_that_was_not_a_repeat_failure_restores_the_first_markers(heal):
    # the re-run is green for pytest but the step after the stage fails (refute 1, Neon B3)
    r = heal.go(flake=["FLAKE"], after=[[sys.executable, "-c", "import sys; sys.exit(3)"]])
    assert r.state == "red" and not r.again and "exit 3" in r.reason, r
    marks = heal.cert.stage_markers(heal.repo)
    assert marks["unit"][2] != 0  # the first run's red marker is back


def test_a_stage_not_opted_in_takes_no_rerun(heal):
    other = {**heal.entry, "stage": "other"}
    r = heal.go(flake=["FLAKE"], red_ids=(other,))
    assert r.state == "red" and "not opted in" in r.reason
    assert heal.runs() == ["full pytest_heal"]


def test_without_any_narrow_entry_the_plugin_is_not_even_loaded(heal):
    legacy = {k: v for k, v in heal.entry.items() if k != "narrow"}
    r = heal.go(flake=["FLAKE"], red_ids=(legacy,))
    assert r.state == "red" and heal.runs() == ["full -"]


@pytest.mark.parametrize("files, steps, why", [
    ({"tu/conftest.py": "def pytest_sessionfinish(session, exitstatus):\n    pass\n"}, None, "hook may change"),
    ({"tu/conftest.py": "import pytest, os\nfrom pathlib import Path\n@pytest.fixture(autouse=True)\n"
                        "def f():\n    yield\n    p = Path(os.environ['STATE']) / 'TD'\n"
                        "    if p.exists():\n        p.unlink()\n        raise RuntimeError('td')\n"},
     None, "teardown"),
    ({"tu/test_w.py": "import os, pytest\nfrom pathlib import Path\n"
                      "def test_w():\n    if (Path(os.environ['STATE']) / 'FLAKE').exists():\n"
                      "        pytest.exit('resource gone', returncode=1)\n"},
     {"unit": [["tu/test_w.py", "tu/test_u.py"]]}, "stopped early"),
    ({"tu/test_p.py": "import os, pytest\nfrom pathlib import Path\n@pytest.mark.parametrize('v', [object()])\n"
                      "def test_p(v):\n    assert not (Path(os.environ['STATE']) / 'FLAKE').exists()\n"},
     {"unit": [["tu/test_p.py"]]}, "not stable"),
    ({}, {"unit": [["tu/test_u.py"]], "unit2": [["tu/test_u.py"]]}, "not unique"),
    ({"tu/test_bad.py": "def broken(:\n"},
     {"unit": [["--continue-on-collection-errors", "tu/test_u.py", "tu/test_bad.py"]]}, "collection error"),
], ids=["foreign-hook", "teardown-error", "pytest-exit", "object-param", "duplicate-key", "collection-error"])
def test_a_session_the_tool_cannot_prove_closes_the_heal(heal, files, steps, why):
    stages = tuple(steps or ("unit",))
    r = heal.go(steps, stages=stages, flake=["FLAKE", "TD"], files=files,
                red_ids=[{**heal.entry, "stage": s} for s in stages])
    assert r.state == "red" and why in r.reason, (r, heal.said[-4:])
    assert heal.runs() == ["full pytest_heal"]


def test_a_test_healed_within_the_last_days_is_not_narrowed_again(heal):
    heal.f.record(heal.repo, [{"event": "healed", "id": FLAKY, "run": "finish"}])
    r = heal.go(flake=["FLAKE"])
    assert r.state == "red" and "healed within" in r.reason


def test_over_the_budget_there_is_no_rerun(heal):
    many = "".join(f"def test_m{i}(): assert not (Path(os.environ['STATE']) / 'FLAKE').exists()\n" for i in range(6))
    r = heal.go({"unit": [["tu/test_m.py"]]}, flake=["FLAKE"],
                files={"tu/test_m.py": "import os\nfrom pathlib import Path\n" + many})
    assert r.state == "red" and "over the budget" in r.reason
    assert heal.runs() == ["full pytest_heal"]


def test_a_dirtied_tree_takes_no_rerun(heal):
    r = heal.go(flake=["FLAKE"], after=[["touch", "dirt.txt"]])
    assert r.state == "red" and "tree changed" in r.reason


def test_a_rerun_that_dirties_the_tree_does_not_heal(heal):
    # the chain stops at the red pytest in the first run; the re-run reaches the step that dirties
    r = heal.go({"unit": [["tu/test_u.py"], ["!", "touch", "dirt.txt"]]}, flake=["FLAKE"])
    assert r.state == "red" and "tree changed" in r.reason, r


def test_a_stale_marker_that_cannot_be_removed_blocks_the_heal(heal, monkeypatch):
    monkeypatch.setattr(heal.cert, "clear_run", lambda root, keep=None: False)
    r = heal.go(flake=["FLAKE"])
    assert r.state == "red" and not r.complete and "could not be removed" in r.reason


def test_the_project_plugins_stay_and_the_heal_plugin_is_appended(heal):
    r = heal.go(flake=["FLAKE"], base={"PYTEST_PLUGINS": "myplug"}, files={"myplug.py": "X = 1\n"})
    assert r.state == "green", heal.said[-4:]
    assert heal.runs() == ["full myplug,pytest_heal", "narrow myplug,pytest_heal"]


def test_a_recipe_that_overrides_pythonpath_repeats_without_the_plugin_s1(heal):
    r = heal.go(flake=["FLAKE"], env={"unit": {"PYTHONPATH": "src"}})
    # pytest stopped before any test; the repeat without the plugin runs them: plainly red, never a crash
    assert r.state == "red" and r.reason == "exit 1", r
    assert heal.runs() == ["full pytest_heal", "full -"]
    assert heal.f.unloadable(heal.repo)
    assert any("cannot load" in s for s in heal.said)
    heal.go(flake=["FLAKE"])  # within 30 days: not injected at all
    assert heal.runs() == ["full -"]


def test_an_in_process_pytester_session_is_not_a_top_session_s2(heal):
    files = {"tu/conftest.py": "pytest_plugins = ['pytester']\n",
             "tu/test_meta.py": "def test_inner(pytester):\n    pytester.makepyfile('def test_i(): assert 0')\n"
                                "    pytester.runpytest().assert_outcomes(failed=1)\n"}
    r = heal.go({"unit": [["tu/test_meta.py", "tu/test_u.py"]]}, flake=["FLAKE"], files=files)
    assert r.state == "green", (r, heal.said[-4:])
    assert len(heal.sidecars("first")) == 1


@pytest.mark.parametrize("args", [["-n", "2"], ["-n", "2", "--dist", "loadgroup"]], ids=["load", "loadgroup"])
def test_narrowing_works_under_xdist(heal, args):
    pytest.importorskip("xdist")
    r = heal.go({"unit": [[*args, "tu/test_u.py"]]}, flake=["FLAKE"])
    assert r.state == "green", (r, heal.said[-4:])
    assert heal.sidecars("rerun")[0]["items"] == [FLAKY]


def test_two_stages_each_narrowed_to_its_own_failures(heal):
    steps = {"a": [["tu/test_u.py"]], "b": [["tu/test_v.py", "tu/test_u.py::test_ok"]]}
    entries = ({**heal.entry, "stage": "a"}, {**heal.entry, "stage": "b"})
    r = heal.go(steps, stages=("a", "b"), red_ids=entries, flake=["FLAKE"])
    assert r.state == "green" and r.retried == (FLAKY,)
    assert [s["select"] for s in heal.sidecars("rerun")] == [[FLAKY], []]



_ONCE_RED = ("import os, pathlib, sys; p = pathlib.Path(os.environ['STATE']) / 'STEP'; "
             "sys.exit(p.exists() and (p.unlink() or 1))")


def test_a_red_stage_no_sidecar_names_takes_no_narrowed_rerun(heal):
    # integration review A1: stage a is red by a step that is no pytest (or whose record
    # was lost); stage b's flaky test must not carry a's red into a narrowed re-run
    (heal.state / "STEP").write_text("x")
    steps = {"a": [["!", sys.executable, "-c", _ONCE_RED], ["tu/test_v.py"]], "b": [["tu/test_u.py"]]}
    entries = ({**heal.entry, "stage": "a"}, {**heal.entry, "stage": "b"})
    r = heal.go(steps, stages=("a", "b"), red_ids=entries, flake=["FLAKE"])
    assert r.state != "green" and not r.retried, (r, heal.said[-3:])
    assert any("red stage a" in line for line in heal.said), heal.said[-5:]

_POP_LINE = ("import os, pathlib; p = pathlib.Path(os.environ['STATE']) / 'LANES'; "
             "lines = p.read_text().splitlines(); print(lines[0], flush=True); p.write_text('\\n'.join(lines[1:]))")


@pytest.mark.parametrize("second, healed", [(LINE.replace("r-1", "r-2"), True),
                                            (LINE.replace("fp=ab12", "fp=cd34"), False),
                                            ("lane: remote vm1 lane=test", False)])
def test_a_remote_unit_heals_only_bound_to_its_first_runs_lane(heal, second, healed):
    # A7 end to end: the stage prints lane.py's summary line in each run, kept however long the output
    (heal.state / "LANES").write_text(f"{LINE}\n{second}\n")
    entry = {**heal.entry, "lane": "test"}
    steps = {"unit": [["!", sys.executable, "-c", _POP_LINE], ["tu/test_u.py"]]}
    r = heal.go(steps, red_ids=(entry,), flake=["FLAKE"], host_lanes=frozenset({"test"}))
    assert (r.state == "green") == healed, (r, heal.said[-3:])
    if not healed:
        assert heal.cert.stage_markers(heal.repo)["unit"][2] != 0 and heal.f.ledger(heal.repo) == []


def test_narrowing_applies_after_k_and_m(heal):
    # Neon M5: the plugin deselects trylast, after -k/-m and conftest; the re-run keeps the same args
    r = heal.go({"unit": [["-k", "flaky or ok", "-m", "not slow", "tu/test_u.py"]]}, flake=["FLAKE"])
    assert r.state == "green", (r, heal.said[-4:])
    (first,), (again,) = heal.sidecars("first"), heal.sidecars("rerun")
    assert sorted(first["items"]) == ["tu/test_u.py::test_flaky", "tu/test_u.py::test_ok"]
    assert again["items"] == [FLAKY]


@pytest.mark.parametrize("flake", [True, False])
def test_the_sidecar_records_the_exit_pytest_returns(tmp_path, flake):
    # Neon B7: written in pytest_unconfigure (trylast), after every sessionfinish wrapper — the
    # exit in the sidecar is the process's; a known session asked for nothing exits 0, not 5
    f = _flakes()
    (tmp_path / "test_x.py").write_text(HEAL_TESTS)
    state = tmp_path / "state"
    state.mkdir()
    if flake:
        (state / "FLAKE").write_text("x")
    base = {k: v for k, v in os.environ.items() if k not in f.HEAL_ENV and k not in ("PYTEST_ADDOPTS", "PYTHONPATH")}
    base.update({"STATE": str(state), "PYTHONDONTWRITEBYTECODE": "1"})
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_x.py"]
    env = {**base, **f.heal_env(base, tmp_path / "h", "first", "a-1")}
    rc = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True).returncode
    (rec,) = [json.loads(p.read_text()) for p in (tmp_path / "h/first").glob("*.json")]
    assert rec["exit"] == rc == (1 if flake else 0) and rec["attempt"] == "a-1"
    (tmp_path / "h/ids.json").write_text(json.dumps({"sessions": [{"key": rec["key"], "ids": []}]}))
    env = {**base, **f.heal_env(base, tmp_path / "h", "rerun", "a-1", ids=tmp_path / "h/ids.json")}
    rc = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True).returncode
    (again,) = [json.loads(p.read_text()) for p in (tmp_path / "h/rerun").glob("*.json")]
    assert rc == 0 and again["exit"] == 0 and again["select"] == [] and again["known"] is True


def test_a_sidecar_of_another_attempt_is_never_read(tmp_path):
    # Neon M2: bound by the attempt id, not only by time
    f = _flakes()
    folder = tmp_path / "first"
    folder.mkdir()
    (folder / "0000.claim").write_text("")
    (folder / "0000.json").write_text(json.dumps({"n": 0, "attempt": "other-1"}))
    got, why = f.read_sidecars(folder, "mine-2", since=0)
    assert got == [] and "another attempt" in why
    (folder / "0001.json").write_text("{}")  # a place nobody claimed
    (folder / "0000.json").write_text(json.dumps({"n": 0, "attempt": "mine-2"}))
    assert f.read_sidecars(folder, "mine-2", since=0) == ([{"n": 0, "attempt": "mine-2"}], None)
    (folder / "0002.claim").write_text("")  # a gap in the places
    assert "contiguous" in f.read_sidecars(folder, "mine-2", since=0)[1]


def test_the_budget_left_by_earlier_steps_bounds_a_later_step(heal):
    # M8: test_select passes RETRY_MAX_IDS minus the ids earlier steps healed — none left, no re-run
    r = heal.go(flake=["FLAKE"], budget=0)
    assert r.state == "red" and "over the budget of 0" in r.reason
    assert heal.runs() == ["full pytest_heal"]


# --- code review round 2 -------------------------------------------------------------------

def _say(line):
    return [sys.executable, "-c", f"print({line!r}); raise SystemExit(1)"]


def test_a_failed_make_target_outside_the_red_stages_closes_the_heal(heal):
    # R-A2: a stale file target (`report.txt`) failed in the first run; the whole re-run would find it
    # made and stay silent — make's own line names it, and it is no red opted-in stage
    r = heal.go(flake=["FLAKE"], after_first=[_say("make: *** [Makefile:9: report.txt] Error 1")])
    assert r.state == "red" and "report.txt" in r.reason, r
    assert heal.runs() == ["full pytest_heal"]


def test_a_failed_make_target_that_is_the_red_stage_still_heals(heal):
    steps = {"unit": [["tu/test_u.py"], ["tu/test_v.py"]]}
    r = heal.go(steps, flake=["FLAKE"], after_first=[
        [sys.executable, "-c", "print('make[1]: *** [Makefile:3: unit] Error 1')"],
        [sys.executable, "-c", "print('make: *** [Makefile:4: lint] Error 1 (ignored)')"]])
    assert r.state == "green", (r, heal.said[-3:])


def test_the_plugin_message_in_a_green_run_is_no_load_failure(heal):
    # N-M3: a test may print pytest's message; a green run is never repeated for it
    r = heal.go(after=[[sys.executable, "-c", "print('Error importing plugin \"pytest_heal\": x')"]])
    assert r.state == "green" and heal.runs() == ["full pytest_heal"] and not heal.f.unloadable(heal.repo)


def test_the_plugin_message_from_a_red_test_whose_sessions_loaded_the_plugin_heals(heal):
    # R-A3: the line comes from a test's output, every session claimed a place: the plugin loaded
    files = {"tu/test_p.py": "import os\nfrom pathlib import Path\n"
                             "def test_p():\n    print('Error importing plugin \"pytest_heal\": x')\n"
                             "    p = Path(os.environ['STATE']) / 'FLAKE'\n    if p.exists():\n"
                             "        p.unlink()\n        raise AssertionError('flaky')\n"}
    r = heal.go({"unit": [["-s", "tu/test_p.py"]]}, flake=["FLAKE"], files=files)
    assert r.state == "green" and not heal.f.unloadable(heal.repo), (r, heal.said[-3:])


def test_a_rerun_that_drops_a_stage_of_the_first_run_does_not_heal(heal):
    # N-B1: the re-run's own `stages` file may be narrower than the first run's (b runs no pytest)
    steps = {"a": [["tu/test_u.py"]], "b": [["!", "true"]]}
    entries = ({**heal.entry, "stage": "a"}, {**heal.entry, "stage": "b"})
    r = heal.go(steps, stages=("a", "b"), red_ids=entries, flake=["FLAKE"], narrow_stages=("a",))
    assert r.state == "red" and "dropped the stage b" in r.reason, r


def test_a_green_stage_narrowed_to_nothing_still_binds_its_lane(heal):
    # N-M1: stage b ran green on a remote lane; narrowed to nothing it must still show its host
    (heal.state / "LANES").write_text(f"{LINE}\n{LINE.replace('fp=ab12', 'fp=cd34')}\n")
    steps = {"a": [["tu/test_u.py"]], "b": [["!", sys.executable, "-c", _POP_LINE], ["tu/test_v.py"]]}
    entries = ({**heal.entry, "stage": "a"}, {**heal.entry, "stage": "b", "lane": "test"})
    r = heal.go(steps, stages=("a", "b"), red_ids=entries, flake=["FLAKE"], host_lanes=frozenset({"test"}))
    assert r.state == "red" and "b:" in r.reason, (r, heal.said[-3:])


def test_markers_that_cannot_be_set_aside_stay_in_place(heal, monkeypatch):
    # N-M4: a failed backup never clears the first run's markers
    monkeypatch.setattr(heal.f, "save_markers", lambda root, dest: False)
    r = heal.go(flake=["FLAKE"])
    assert r.state == "red" and heal.cert.stage_markers(heal.repo)["unit"][2] != 0


def test_a_heal_the_ledger_cannot_record_is_no_heal(heal, monkeypatch):
    # refute hardening: an uncounted heal would also escape the repeat-heal rule (A6)
    monkeypatch.setattr(heal.f, "record", lambda root, entries: False)
    r = heal.go(flake=["FLAKE"])
    assert r.state == "red" and "ledger" in r.reason
    assert heal.cert.stage_markers(heal.repo)["unit"][2] != 0


def test_the_stage_binding_is_a_heal_variable_never_inherited():
    # E: PROCESS_HEAL_STAGE travels with the others to a remote lane and is stripped like them
    f = _flakes()
    assert "PROCESS_HEAL_STAGE" in f.HEAL_ENV
    assert f.clean_env({"PROCESS_HEAL_STAGE": "x", "A": "1"}) == {"A": "1"}


def _heal_key(monkeypatch, base, args, rootpath, cwd, exe=None):
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location("pytest_heal_k", PROC / "heal_plugin/pytest_heal.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if base is None:
        monkeypatch.delenv(mod.BASE_ENV, raising=False)
    else:
        monkeypatch.setenv(mod.BASE_ENV, str(base))
    if exe:
        monkeypatch.setattr(sys, "executable", str(exe))
    config = SimpleNamespace(rootpath=rootpath, invocation_params=SimpleNamespace(args=args, dir=cwd))
    return mod._key(config)


@pytest.mark.parametrize("base", ["/", "clone", ""])
def test_the_heal_key_ignores_a_root_or_relative_base(monkeypatch, tmp_path, base):
    # Neon 2: an inherited `/` or relative base would rewrite every absolute path
    key = _heal_key(monkeypatch, base, ["/etc/x", str(tmp_path)], tmp_path, tmp_path)
    assert key[:3] == [str(tmp_path), ["/etc/x", str(tmp_path)], str(tmp_path)]


def test_the_heal_key_names_clone_paths_relative_to_it(monkeypatch, tmp_path):
    # Neon 3: also a `--flag=<clone path>` value and the clone's venv interpreter;
    # Neon 6: a tagged pair, which no literal arg equals
    a, b = tmp_path / "run-1", tmp_path / "run-2"
    keys = []
    for clone in (a, b):
        (clone / "venv/bin").mkdir(parents=True)
        (clone / "venv/bin/python").symlink_to(sys.executable)
        keys.append(_heal_key(monkeypatch, clone, ["tu", f"--rootdir={clone}", str(clone / "tu"), "<clone>/tu"],
                              clone, clone, exe=clone / "venv/bin/python"))
    assert keys[0] == keys[1]
    assert keys[0] == [["clone", "", "."],
                       ["tu", ["clone", "--rootdir=", "."], ["clone", "", "tu"], "<clone>/tu"],
                       ["clone", "", "."], ["clone", "", "venv/bin/python"]]


def test_heal_key_maps_a_colon_subprefix_inside_the_clone(monkeypatch, tmp_path):
    """v2.118 #497 B5: `--cov-report=json:$PROCESS_LANE_OUT/c.json` names the run's clone;
    the key must not differ between the first run and the narrowed re-run."""
    keys = []
    for clone in (tmp_path / "run-1", tmp_path / "run-2"):
        clone.mkdir()
        keys.append(_heal_key(monkeypatch, clone, ["tu", f"--cov-report=json:{clone}/out/c.json",
                                                   "--cov-report=json:/elsewhere/c.json"], clone, clone))
    assert keys[0] == keys[1]
    assert keys[0][1] == ["tu", ["clone", "--cov-report=json:", "out/c.json"], "--cov-report=json:/elsewhere/c.json"]


_DB_TESTS = ("import os\n"
             "def test_db(): assert os.environ.get('DB') != 'sqlite', 'deterministic sqlite defect'\n"
             "def test_other(): pass\n")


@pytest.mark.parametrize("bind", [True, False])
def test_a_session_the_first_run_never_reached_cannot_take_a_later_place(heal, bind):
    # integration refute r2: stage a stops after its flaky session (&&), so its sqlite
    # session never ran; in the re-run it runs and has b's command — the environment is
    # no part of the key. It must not read b's place, select nothing and pass.
    # bind=False: no PROCESS_HEAL_STAGE, only the key count can tell
    a, b = {**heal.entry, "stage": "a"}, {**heal.entry, "stage": "b"}
    r = heal.go(stages=("a", "b"), steps={"a": [["tu/test_u.py"], ["tu/test_db.py"]], "b": [["tu/test_db.py"]]},
                env={"a": {"DB": "sqlite"}, "b": {"DB": "pg"}}, red_ids=(a, b), flake=["FLAKE"],
                files={"tu/test_db.py": _DB_TESTS}, bind=bind)
    assert r.state != "green" and not r.retried, (r, heal.said[-3:])


# --- v2.119 T (#501): a timeout under host load is the environment ------------------------

FIX = Path(__file__).resolve().parent / "fixtures" / "timeouts"


def _scan(name_or_text, signatures=()):
    f = _flakes()
    text = (FIX / name_or_text).read_text(encoding="utf-8") if name_or_text.endswith(".txt") else name_or_text
    scan = f.TimeoutScan(signatures)
    for line in text.splitlines():
        scan.feed(line)
    return scan.result()


def test_scan_vitest_trigger_first_run_is_a_mix():
    r = _scan("vitest-first-mix.txt")
    assert r.records == 15 and r.parsed, r  # 3 suites + 12 tests, grouped headers counted each
    assert r.mix > 0 and r.timeouts < r.records
    assert "pointer" in (r.first_other or "") or "one.test" in (r.first_other or ""), r.first_other


def test_scan_vitest_trigger_first_run_stays_a_mix_with_the_disguised_texts_declared():
    r = _scan("vitest-first-mix.txt", ["Unable to find an element by", "Unable to find a label with the text of"])
    assert r.parsed and r.mix == 1 and "reminders" in r.first_other, r  # pointer-events: none


def test_scan_vitest_trigger_retry_is_all_timeouts():
    r = _scan("vitest-retry-timeout.txt")
    assert (r.records, r.timeouts, r.mix, r.parsed) == (1, 1, 0, True), r


def test_scan_vitest_noise_outside_sections_never_counts():
    noise = "\n".join(["Error: Test timed out in 5000ms.", " FAIL  |dom| src/x.test.tsx > y",
                       "Error: Not implemented: window.scrollTo"] * 50)
    r = _scan(noise + "\n")
    assert (r.records, r.signatures, r.parsed) == (0, 0, False), r
    r = _scan(noise + "\n" + (FIX / "vitest-retry-timeout.txt").read_text())
    assert (r.records, r.timeouts, r.signatures) == (1, 1, 1), r


def test_scan_vitest_disguised_counts_only_when_declared():
    text = ("⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n FAIL  |dom| src/a.test.tsx > waits\n"
            "TestingLibraryElementError: Unable to find an element by: [data-testid=\"p\"]\n"
            " Test Files  1 failed | 1 passed (2)\n      Tests  1 failed | 3 passed (4)\n")
    assert _scan(text).mix == 1
    r = _scan(text, ["Unable to find an element by"])
    assert (r.mix, r.timeouts, r.parsed) == (0, 1, True), r


def test_scan_vitest_grouped_headers_count_each_failure():
    text = ("⎯⎯⎯ Failed Tests 3 ⎯⎯⎯\n FAIL  |dom| a.test.tsx > one\n FAIL  |dom| a.test.tsx > two\n"
            "Error: Test timed out in 5000ms.\n ❯ a.test.tsx:3:1\n FAIL  b.test.ts > three\n"
            "Error: Test timed out in 5000ms.\n Test Files  2 failed (2)\n")
    r = _scan(text)
    assert (r.records, r.timeouts, r.parsed) == (3, 3, True), r
    assert not _scan(text.replace("Failed Tests 3", "Failed Tests 4")).parsed  # count mismatch


def test_scan_pytest_signal_timeouts_short_and_long_ids():
    r = _scan("pytest-signal.txt")
    assert (r.records, r.timeouts, r.mix, r.parsed, r.banner) == (2, 2, 0, True, False), r


def test_scan_pytest_thread_banner_is_unparsed():
    r = _scan("pytest-thread.txt")
    assert r.banner and not r.parsed and r.records == 0, r


def test_scan_jest_timeout():
    r = _scan("jest-hypothesis.txt")
    assert (r.records, r.timeouts, r.parsed) == (1, 1, True), r


def test_scan_playwright_timeouts():
    r = _scan("playwright-hypothesis.txt")
    assert (r.records, r.timeouts, r.parsed) == (2, 2, True), r


def test_scan_a_cut_short_record_is_unparsed_not_a_mix():
    f = _flakes()
    text = (FIX / "vitest-retry-timeout.txt").read_text()
    eof = text[:text.index(" Test Files")]  # the stream ends inside the section
    r = _scan(eof)
    assert not r.parsed and r.mix == 0 and r.signatures == 1, r
    long = ("⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n FAIL  |dom| a.test.tsx > one\n"
            + "  at frame\n" * (f.RECORD_LINES + 1) + "Error: Test timed out in 5000ms.\n Test Files  1 failed (1)\n")
    r = _scan(long)
    assert not r.parsed and r.mix == 0, r


def test_scan_counts_are_summed_across_sessions():
    one = (FIX / "pytest-signal.txt").read_text()
    r = _scan(one + one)  # a `make -k` suite: two sessions in one stream
    assert (r.records, r.timeouts, r.parsed) == (4, 4, True), r


def test_scan_count_mismatch_is_unparsed():
    text = (FIX / "pytest-signal.txt").read_text().replace("2 failed, 1 passed", "3 failed")
    r = _scan(text)
    assert not r.parsed and r.timeouts == 2, r


def test_scan_strips_ansi_and_is_bounded():
    f = _flakes()
    text = (FIX / "vitest-retry-timeout.txt").read_text()
    colored = "\n".join("\x1b[31m" + ln + "\x1b[39m" for ln in text.splitlines())
    r = _scan(colored)
    assert (r.records, r.timeouts, r.parsed) == (1, 1, True), r
    many = "⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n" + "".join(f" FAIL  a.test.ts > t{i}\nError: Test timed out in 5ms.\n"
                                               for i in range(f.SCAN_RECORDS + 1)) + " Test Files  1 failed (1)\n"
    assert not _scan(many).parsed
    scan = f.TimeoutScan(())
    scan.feed("x" * 100_000)
    assert scan.result().records == 0


def test_a_custom_signature_extends_the_defaults():
    text = ("⎯⎯⎯ Failed Tests 2 ⎯⎯⎯\n FAIL  a.test.ts > one\nError: Test timed out in 5000ms.\n"
            " FAIL  a.test.ts > two\nwaitFor gave up (custom)\n Test Files  1 failed (1)\n")
    assert _scan(text).mix == 1
    r = _scan(text, ["waitFor gave up"])
    assert (r.timeouts, r.mix) == (2, 0), r


def test_a_catastrophic_signature_cannot_stall_the_scan():
    """Round 2, A4: a project signature is a literal substring, never a regex."""
    sig = "(a+)+$"
    text = "⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n FAIL  a.test.ts > one\n" + "a" * 1900 + "!\n Test Files  1 failed (1)\n"
    started = time.monotonic()
    r = _scan(text, [sig])
    assert time.monotonic() - started < 2.0
    assert r.mix == 1  # the regex text is not in the line: no match
    assert _scan(text.replace("!", sig), [sig]).timeouts == 1


def _windows(*w):
    return [(name, t0, t1) for name, t0, t1 in w]


def _classify(scan_name="vitest-retry-timeout.txt", samples=((0, 8.0), (100, 8.0)), cpus=4,
              windows=(("suite", 0, 100),), remote=(), killed=False, loaded=None, marked=True, sigs=()):
    f = _flakes()
    return f.classify_load(_scan(scan_name, sigs), list(samples), cpus, _windows(*windows), list(remote), killed,
                           loaded=f.LOAD_LOADED if loaded is None else loaded, marked=marked)


def test_classify_takes_the_peak_from_the_samples_not_the_end_value():
    v = _classify(samples=((0, 2.0), (50, 7.0), (100, 1.0)))
    assert v.load and v.known and v.peak == 7.0 / 4, v
    assert _flakes().load_line(v).startswith("environment: load (peak 1.8/CPU, mean 0.8/CPU; 1 of 1 failures")


def test_classify_needs_every_red_stage_loaded():
    v = _classify(samples=((0, 8.0), (50, 8.0), (60, 1.0), (200, 1.0)),
                  windows=(("unit", 0, 50), ("web", 150, 200)))
    assert not v.load and "web" in v.why and "0.2/CPU" in v.why, v


def test_classify_a_lane_line_within_a_second_after_the_stage_end_is_remote():
    v = _classify(windows=(("unit", 0, 50), ("web", 51, 100)), remote=[50.5])
    assert not v.load and "unit" in v.why, v
    # the slack is on the upper side only (round 2, F3): a line at the next stage's start is that stage's
    v = _classify(windows=(("unit", 0, 50),), remote=[51.2])
    assert v.load, v
    # no fresh markers: any remote line silences the rule
    v = _classify(windows=(("suite", 0, 100),), remote=[500.0], marked=False)
    assert not v.load and "remote" in v.why, v


def test_classify_an_empty_stage_window_uses_the_neighbouring_samples():
    v = _classify(samples=((0, 8.0), (300, 8.0)), windows=(("unit", 100, 120),))
    assert v.load and v.peak == 2.0, v


def test_classify_without_samples_or_cpus_is_not_load():
    assert not _classify(samples=()).load
    v = _classify(cpus=None)
    assert not v.load and v.why == "load unknown", v


def test_classify_a_mix_is_not_load():
    v = _classify("vitest-first-mix.txt")
    assert not v.load and "are not timeouts" in v.why, v


def test_classify_no_signature_is_not_load():
    text = "⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n FAIL  a.test.ts > one\nAssertionError: 1 != 2\n Test Files  1 failed (1)\n"
    f = _flakes()
    scan = f.TimeoutScan(())
    for ln in text.splitlines():
        scan.feed(ln)
    v = f.classify_load(scan.result(), [(0, 8.0)], 4, [("suite", 0, 1)], [], False, loaded=1.0, marked=True)
    assert not v.load, v


def test_classify_a_suite_timeout_kill_under_load_is_load_red_set_unknown():
    f = _flakes()
    empty = f.TimeoutScan(()).result()
    v = f.classify_load(empty, [(0, 8.0), (10, 8.0)], 4, [("suite", 0, 10)], [], True, loaded=1.0, marked=False)
    assert v.load and not v.known and "killed" in v.why, v
    v = _classify("pytest-thread.txt")
    assert v.load and not v.known and "banner" in v.why, v


def test_classify_a_quiet_rerun_uses_load_again():
    f = _flakes()
    assert f.LOAD_LOADED == 1.0 and f.LOAD_AGAIN == 2.0
    assert not _classify(samples=((0, 6.0),), loaded=f.LOAD_AGAIN).load  # 1.5/CPU: measured
    assert _classify(samples=((0, 8.0),), loaded=f.LOAD_AGAIN).load


def test_load_stops_counts_consecutive_stops_per_sha(repo):
    f = _flakes()
    assert f.load_stops(repo, "aaa") == 0

    def line(outcome, shas, t):
        return {"event": "environment", "cause": "load", "run": "train", "outcome": outcome, "shas": shas, "t": t}
    assert f.record(repo, [line("stopped", ["aaa", "bbb"], 1), line("merged", ["aaa"], 2),
                           line("stopped", ["aaa"], 3), line("stopped", ["ccc"], 4),
                           line("stopped", ["aaa", "ccc"], 5),
                           {"event": "healed", "id": "t.py::x", "t": 6}])
    assert f.load_stops(repo, "aaa") == 2  # the merged line at t=2 ends the run of stops
    assert f.load_stops(repo, "ccc") == 2
    assert f.load_stops(repo, "bbb") == 1
    assert f.load_stops(repo, "ddd") == 0


def test_load_stops_ignores_measured_red_of_the_stopped_train(repo):
    """Code review r1 (refute 3): a train that measured a real red and then stopped for load
    counts as a stop — its own `measured-red` line never resets the count."""
    f = _flakes()

    def line(outcome, stamp, t):
        return {"event": "environment", "cause": "load", "run": "train", "outcome": outcome, "shas": ["aaa"],
                "stamp": stamp, "t": t}
    assert f.record(repo, [line("measured-red", "s1", 1), line("stopped", "s1", 2),
                           line("measured-red", "s2", 3), line("stopped", "s2", 4)])
    assert f.load_stops(repo, "aaa") == 2
    assert f.record(repo, [line("measured-red", "s3", 5)])  # a train that ended on its real red
    assert f.load_stops(repo, "aaa") == 0


def test_timeouts_cli_reads_stdin_and_says_signatures(tmp_path):
    cli = [sys.executable, str(PROC / "flakes.py"), "timeouts"]
    r = subprocess.run([*cli, "-"], input=(FIX / "vitest-retry-timeout.txt").read_text(),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "parsed: yes" in r.stdout and "timeouts: 1 of 1" in r.stdout and "signatures: 1" in r.stdout, r.stdout
    r = subprocess.run([*cli, str(FIX / "vitest-first-mix.txt"), "--signature", "Unable to find an element by",
                        "--signature", "Unable to find a label with the text of"],
                       capture_output=True, text=True, timeout=60)
    assert "first non-timeout:" in r.stdout and "reminders" in r.stdout, r.stdout


def test_a_load_heal_is_recorded_with_load_and_not_counted_flaky(repo):
    f = _flakes()
    now = time.time()
    f.record(repo, [{"event": "healed", "id": "t.py::a", "run": "train", "load": True, "t": now - i}
                    for i in range(4)])
    assert [x for x in f.flaky_findings(repo, now=now) if x["kind"] == "flaky"] == []
    assert "t.py::a" in f.recent_heals(repo, now=now)  # stricter: it still blocks a repeat narrowing


def test_environment_load_finding_severity_window_and_newest(repo):
    f = _flakes()
    sys.path.insert(0, str(PROC))
    import tower
    now = time.time()

    def line(outcome, t, peak=1.6):
        return {"event": "environment", "cause": "load", "run": "train", "outcome": outcome, "t": t,
                "stamp": f"s{int(t)}", "peak": peak, "mean": 1.1, "cpus": 8, "shas": ["a"], "board": "b"}
    f.record(repo, [line("stopped", now - 90000)])
    assert f.flaky_findings(repo, now=now) == []  # older than 24 h
    f.record(repo, [line("stopped", now - 600), line("merged", now - 60, peak=1.2)])
    (hit,) = f.flaky_findings(repo, now=now)
    assert hit["kind"] == "environment-load" and hit["severity"] == "low", hit  # the newest wins
    assert "merged" in hit["what"] and "1.2/CPU" in hit["what"] and "2 load" in hit["what"], hit
    assert tower._valid_finding(hit), hit
    f.record(repo, [line("stopped", now - 10)])
    (hit,) = f.flaky_findings(repo, now=now)
    assert hit["severity"] == "medium", hit


# --- v2.120 Z (#378 rule 1): the ids that failed again in the narrowed re-run -------------------

def _narrow_plan(f, keeps, keys=None):
    first = [{"key": (keys or [["k", n]] * len(keeps))[n], "stage": "unit"} for n in range(len(keeps))]
    retried = sorted({i for k in keeps for i in (k or [])})
    return f.NarrowPlan(None, first, list(keeps), retried, ["unit"], {})


def _again(plan, n, failed, **over):
    rec = {"key": plan.first[n]["key"], "stage": "unit", "known": True, "select": plan.keep[n],
           "failed": list(failed)}
    rec.update(over)
    return rec


def test_red_again_keeps_only_ids_failing_in_the_rerun():
    f = _flakes()
    plan = _narrow_plan(f, [["t.py::a", "t.py::b"], ["u.py::c"]], keys=[["k", 0], ["k", 1]])
    again = [_again(plan, 0, ["t.py::b"]), _again(plan, 1, [])]
    assert f.red_again(plan, again) == ["t.py::b"]  # `a` was a flake of the first run
    assert f.red_again(plan, [_again(plan, 0, []), _again(plan, 1, [])]) == []


@pytest.mark.parametrize("over", [{"key": ["other"]}, {"stage": "lint"}, {"known": False},
                                  {"select": None}, {"select": ["t.py::a"]}])
def test_red_again_is_empty_when_a_failing_session_has_another_key_or_selection(over):
    f = _flakes()
    plan = _narrow_plan(f, [["t.py::a", "t.py::b"]])
    assert f.red_again(plan, [_again(plan, 0, ["t.py::b"], **over)]) == []


def test_red_again_is_empty_for_a_failed_id_outside_keep_or_beyond_the_first_run():
    f = _flakes()
    plan = _narrow_plan(f, [["t.py::a"]])
    assert f.red_again(plan, [_again(plan, 0, ["t.py::a", "t.py::z"])]) == []
    beyond = {"key": ["k", 9], "stage": "unit", "known": False, "select": None, "failed": ["v.py::x"]}
    assert f.red_again(plan, [_again(plan, 0, ["t.py::a"]), beyond]) == []
    assert f.red_again(plan, [None]) == []
    whole = _narrow_plan(f, [None])  # a session that ran whole is no narrowed proof
    assert f.red_again(whole, [_again(whole, 0, ["t.py::a"])]) == []


# --- v2.136 Q: the quarantine store, its CLI and its findings (#490, AC-8) ----------------

Q_TID = "tu/test_u.py::test_flaky"


def _q_repo(tmp_path):
    root = tmp_path / "q"
    root.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["config", "commit.gpgsign", "false"]):
        subprocess.run(["git", "-C", str(root), *args], check=True)
    (root / "tu").mkdir()
    (root / "tu/test_u.py").write_text("def test_flaky(): pass\n")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "base"], check=True)
    return root


def _q_cli(root, *args):
    return subprocess.run([sys.executable, str(PROC / "flakes.py"), "quarantine", *args], cwd=root,
                          capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})


def _q_entries(root):
    p = root / ".git/process-quarantine.json"
    return json.loads(p.read_text())["entries"] if p.exists() else None


def test_quarantine_add_refuses_incomplete_entries(tmp_path):
    root = _q_repo(tmp_path)
    assert _q_entries(root) is None  # the base control: no store until an entry is added
    r = _q_cli(root, "add", Q_TID, "--issue", "#7")
    assert r.returncode == 0, r.stdout + r.stderr
    (entry,) = _q_entries(root)
    assert entry["id"] == Q_TID and entry["file"] == "tu/test_u.py" and entry["issue"] == "#7"
    assert entry["from"] == "main", entry  # the checkout it was added from
    import datetime as dt
    span = dt.datetime.fromisoformat(entry["until"].replace("Z", "+00:00")) \
        - dt.datetime.fromisoformat(entry["added"].replace("Z", "+00:00"))
    assert span == dt.timedelta(days=14), entry
    refusals = [
        (("add", Q_TID), "an issue"),                                      # no issue
        (("add", Q_TID, "--issue", " "), "an issue"),
        (("add", Q_TID, "--issue", "#7", "--days", "15"), "at most 14 days"),
        (("add", Q_TID, "--issue", "#7", "--days", "0"), "at most 14 days"),
        (("add", "test_flaky", "--issue", "#7"), "names no file"),        # no file
        (("add", "tu/test_gone.py::test_x", "--issue", "#7"), "not a tracked file"),
        (("add", "tu::test_x", "--issue", "#7"), "not a tracked file"),            # a directory prefix
        (("add", "tu/test_*.py::test_x", "--issue", "#7"), "not a tracked file"),  # a pathspec glob
        (("add", "tu/../tu/test_u.py::test_flaky", "--issue", "#7"), "not repository-relative"),
        (("add", "tu/test_gone_now.py::test_x", "--issue", "#7"), "not a tracked file"),  # deleted, unstaged
    ]
    (root / "tu/test_gone_now.py").write_text("def test_x(): pass\n")
    (root / "tu/test_ü.py").write_text("def test_x(): pass\n")  # git quotes this path
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "more"], check=True)
    (root / "tu/test_gone_now.py").unlink()
    for args, why in refusals:
        r = _q_cli(root, *args)
        assert r.returncode == 1 and why in r.stdout + r.stderr, (args, r.stdout + r.stderr)
    r = _q_cli(root, "add", "tu/test_ü.py::test_x", "--issue", "#9")  # r2 #4: a quoted path is still one file
    assert r.returncode == 0, r.stdout + r.stderr
    assert _q_cli(root, "drop", "tu/test_ü.py::test_x").returncode == 0
    subprocess.run(["git", "-C", str(root), "checkout", "-q", "-b", "feature"], check=True)
    r = _q_cli(root, "add", "tu/test_u.py::test_other", "--issue", "#8")
    assert r.returncode == 1 and "only from the integration branch" in r.stdout + r.stderr, r.stdout + r.stderr
    assert [e["id"] for e in _q_entries(root)] == [Q_TID]  # nothing refused was written
    r = _q_cli(root, "list")
    assert r.returncode == 0 and Q_TID in r.stdout and "valid" in r.stdout, r.stdout + r.stderr
    subprocess.run(["git", "-C", str(root), "checkout", "-q", "main"], check=True)
    r = _q_cli(root, "drop", Q_TID)
    assert r.returncode == 0 and _q_entries(root) == [], r.stdout + r.stderr


def _q_armed(root, flags):
    (root / "docs/process").mkdir(parents=True, exist_ok=True)
    (root / "docs/process/testing.local.json").write_text(json.dumps({"stacks": {}, **flags}))


def test_quarantine_entries_are_tower_findings(tmp_path):
    root = _q_repo(tmp_path)
    f = _flakes()
    assert _q_cli(root, "add", Q_TID, "--issue", "#7").returncode == 0
    entries = _q_entries(root)
    entries.append({**entries[0], "id": "tu/test_u.py::test_old", "until": "2020-01-02T00:00:00Z",
                    "added": "2020-01-01T00:00:00Z"})
    (root / ".git/process-quarantine.json").write_text(json.dumps({"entries": entries}))
    _q_armed(root, {})  # the base control: the flag off, no quarantine finding
    assert [x for x in f.flaky_findings(root) if x["kind"].startswith("quarantine")] == []
    _q_armed(root, {"checks": {"quarantine": True}})
    got = {x["kind"]: x for x in f.flaky_findings(root) if x["kind"].startswith("quarantine")}
    assert set(got) == {"quarantined", "quarantine-invalid"}, got
    assert got["quarantined"]["test_id"] == Q_TID and "#7" in got["quarantined"]["what"]
    assert "expired" in got["quarantine-invalid"]["what"], got
    for x in got.values():  # the tower's schema (`tower._valid_finding`)
        assert x["severity"] in ("high", "medium", "low")
        assert all(isinstance(x[k], str) and x[k].strip() for k in ("kind", "what", "because"))


# --- v2.136 Q: the plugin deselects only in the matching quarantine replay (AC-10) ---------

def test_the_plugin_skips_only_in_the_matching_quarantine_replay(tmp_path):
    proj = tmp_path / "p"
    proj.mkdir()
    (proj / "pytest.ini").write_text("[pytest]\n")
    (proj / "test_p.py").write_text("def test_a(): pass\n\n\ndef test_q(): pass\n\n\ndef test_c(): pass\n")
    f = _flakes()
    folder = tmp_path / "heal"
    ids_all = ["test_p.py::test_a", "test_p.py::test_c", "test_p.py::test_q"]

    def run(phase, attempt, ids=None, *extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_HEAL", "PYTEST_"))}
        env.update({"PYTEST_PLUGINS": "pytest_heal", "PYTHONPATH": str(f.PLUGIN_DIR),
                    "PROCESS_HEAL_DIR": str(folder / phase), "PROCESS_HEAL_ATTEMPT": attempt,
                    "PYTHONDONTWRITEBYTECODE": "1"})
        if ids:
            env["PROCESS_HEAL_IDS"] = str(ids)
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra, "test_p.py"],
                           cwd=proj, env=env, capture_output=True, text=True)
        return r, json.loads((folder / phase / "0000.json").read_text())
    r, first = run("first", "att")  # the base control: a whole first run
    assert r.returncode == 0 and sorted(first["items"]) == ids_all, r.stdout
    key = first["key"]
    replay = tmp_path / "replay.json"
    replay.write_text(json.dumps({"mode": "quarantine", "attempt": "att-q",
                                  "sessions": [{"key": key, "skip": ["test_p.py::test_q"]}]}))
    r, got = run("quarantine", "att-q", replay)
    assert r.returncode == 0 and sorted(got["items"]) == ["test_p.py::test_a", "test_p.py::test_c"], (got, r.stdout)
    assert got["skip"] == ["test_p.py::test_q"] and got["known"] and got["select"] is None, got
    _r, xfirst = run("first-xdist", "att", None, "-n", "2")  # the key names the args
    xreplay = tmp_path / "xreplay.json"
    xreplay.write_text(json.dumps({"mode": "quarantine", "attempt": "att-q",
                                   "sessions": [{"key": xfirst["key"], "skip": ["test_p.py::test_q"]}]}))
    r, got = run("quarantine-xdist", "att-q", xreplay, "-n", "2")  # the workers get the skip too
    assert r.returncode == 0 and "test_p.py::test_q" not in got["items"] and len(got["items"]) == 2, (got, r.stdout)
    assert "test_p.py::test_q" not in got["phases"], got
    # a narrowed re-run (another attempt) whose ids file is a stale quarantine one keeps its base selection
    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps({"mode": "quarantine", "attempt": "att-q",
                                 "sessions": [{"key": key, "ids": ["test_p.py::test_q"],
                                               "skip": ["test_p.py::test_a", "test_p.py::test_q"]}]}))
    r, got = run("rerun", "att", stale)
    assert got["select"] == ["test_p.py::test_q"] and got["items"] == ["test_p.py::test_q"], got
    assert not got.get("skip") and r.returncode == 0, got


def test_an_invalid_quarantine_entry_says_why(render, tmp_path):
    """AC-6: expired, overlong, issue-less and same-branch entries suppress nothing, and the
    real branch push names why for each."""
    from test_receipt_i4 import Q_ARMED, Q_ID, _q_config, _q_entry, _q_iso, _q_ledger, _q_project, _q_push, \
        _q_store, _q_stores
    out, _bare, git, _state, cfg = _q_project(render, tmp_path)
    _q_store(out, [_q_entry(until=_q_iso(-60), added=_q_iso(-86400)),
                   _q_entry(until=_q_iso(13 * 86400), added=_q_iso(-2 * 86400)),
                   _q_entry(issue=""),
                   _q_entry(**{"from": "feature"})])
    _q_config(out, git, cfg)
    before = _q_stores(out)
    r, said = _q_push(git, tmp_path, "origin", "feature")  # the base control: red, no quarantine line
    assert r.returncode == 1 and "quarantine:" not in said, said
    _q_config(out, git, cfg, Q_ARMED, "arm")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1, said
    for why in ("expired ", "longer than 14 days", "no issue", "added from the pushing branch feature"):
        assert f"pre-push: quarantine: {Q_ID} skips nothing — {why}" in said, (why, said)
    assert "red only from quarantined tests" not in said and not _q_ledger(out) and _q_stores(out) == before


def test_quarantine_flag_off_reads_no_file(render, tmp_path, monkeypatch):
    """AC-7 [P]: `checks.quarantine` off — the branch push (the hook in-process) and the
    tower's findings never open the store, even with a valid entry for the only red."""
    import builtins
    import io
    from _helpers import TEMPLATE_SCRIPTS, load_script
    from test_pre_push import _env
    from test_receipt_i4 import Q_ENV, _q_config, _q_entry, _q_project, _q_store
    out, _bare, git, state, cfg = _q_project(render, tmp_path)
    store = _q_store(out, [_q_entry()])
    head = _q_config(out, git, cfg)
    for k, v in {**Q_ENV, "PROBE": str(tmp_path / "probe"), "HEAL_STATE": str(state),
                 "PYTHONDONTWRITEBYTECODE": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(out)
    mod = load_script(TEMPLATE_SCRIPTS / "pre_push.py")
    f = _flakes()
    opened: list = []
    real_os_open, real_open = os.open, builtins.open

    def spy_os_open(path, *a, **k):
        if store.name in str(path):
            opened.append(str(path))
        return real_os_open(path, *a, **k)

    def spy_open(path, *a, **k):
        if store.name in str(path):
            opened.append(str(path))
        return real_open(path, *a, **k)
    monkeypatch.setattr(os, "open", spy_os_open)
    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(io, "open", spy_open)
    line = mod.merge_route.RefLine("refs/heads/feature", head, "refs/heads/feature", "0" * 40)
    assert mod.run(out, [line], _env(tmp_path, Q_ENV)) == 1  # red: the entry is never read
    assert "t suite" in (tmp_path / "probe").read_text()
    assert not [x for x in f.flaky_findings(out) if x["kind"].startswith("quarantine")]
    assert opened == [], opened


def test_concurrent_quarantine_edits_preserve_add_and_drop(tmp_path, monkeypatch):
    """Code review r1 #3: an `add` and a `drop` that read the same store both succeed; the
    store lock spans each read, change and replace, so neither edit is lost."""
    import argparse
    import threading
    import time as _time
    root = _q_repo(tmp_path)
    f = _flakes()
    assert _q_cli(root, "add", Q_TID, "--issue", "#7").returncode == 0
    real = f.quarantine_entries

    def slow(r):
        got = real(r)
        _time.sleep(0.5)  # both edits have read before either writes, unless a lock orders them
        return got
    monkeypatch.setattr(f, "quarantine_entries", slow)
    rcs = []
    runs = [argparse.Namespace(action="add", id="tu/test_u.py::test_other", issue="#8", days=14),
            argparse.Namespace(action="drop", id=Q_TID, issue=None, days=14)]
    threads = [threading.Thread(target=lambda a=a: rcs.append(f.quarantine_main(root, a))) for a in runs]
    for t in threads:
        t.start()
        _time.sleep(0.1)
    for t in threads:
        t.join()
    assert rcs == [0, 0], rcs
    assert [e["id"] for e in _q_entries(root)] == ["tu/test_u.py::test_other"], _q_entries(root)


def test_suppressions_preserve_recent_heals_at_the_ledger_limit(tmp_path, monkeypatch):
    """Code review r1 #5: suppression events have their own retention budget; however many
    are written, a recent heal stays in the ledger (its history still governs retries)."""
    root = _q_repo(tmp_path)
    f = _flakes()
    monkeypatch.setattr(f, "LEDGER_LINES", 10)
    assert f.record(root, [{"event": "healed", "id": Q_TID, "unit": "u", "tree": "t", "run": "test_select"}])
    for n in range(30):
        assert f.record(root, [{"event": "suppressed", "id": f"{Q_TID}{n}", "unit": "u", "tree": "t",
                                "run": "test_select", "issue": "#7", "until": "x"},
                               {"event": "quarantine-replay", "unit": "u", "tree": "t", "run": "test_select",
                                "seconds": 1.0, "outcome": "suppressed", "ids": 1}])
    events = f.ledger(root)
    assert [e["id"] for e in events if e["event"] == "healed"] == [Q_TID], events[:3]
    assert len([e for e in events if e["event"] == "suppressed"]) >= 1
    # the base budget still trims heals by itself (flags off: as on the base)
    for n in range(20):
        assert f.record(root, [{"event": "healed", "id": f"h{n}", "unit": "u", "tree": "t", "run": "test_select"}])
    assert len([e for e in f.ledger(root) if e["event"] == "healed"]) == 10


def test_a_malformed_neighbour_entry_does_not_break_the_accept(tmp_path):
    """Code review r2 #6: beside the matched valid entry, an entry whose `id` is a list or an
    object. The accept revalidates the exact matched entry and records; no TypeError."""
    root = _q_repo(tmp_path)
    f = _flakes()
    assert _q_cli(root, "add", Q_TID, "--issue", "#7").returncode == 0
    (entry,) = _q_entries(root)
    store = root / ".git/process-quarantine.json"
    store.write_text(json.dumps({"entries": [entry, {**entry, "id": ["x"]}, {**entry, "id": {"a": 1}}]}))
    line = {"event": "suppressed", "id": Q_TID, "unit": "u", "tree": "t", "run": "test_select",
            "issue": "#7", "until": entry["until"], "entry": entry}
    assert f.quarantine_accept(root, {"entries": [entry], "pushing": frozenset({"feature"})}, [line]) is None
    assert [e["id"] for e in f.ledger(root) if e["event"] == "suppressed"] == [Q_TID]
    assert all("entry" not in e for e in f.ledger(root))
    changed = {**entry, "until": entry["added"]}  # the matched entry itself changed: refused, nothing recorded
    store.write_text(json.dumps({"entries": [changed]}))
    assert "changed during the run" in f.quarantine_accept(root, {"entries": [entry]}, [line])
    assert len([e for e in f.ledger(root) if e["event"] == "suppressed"]) == 1
