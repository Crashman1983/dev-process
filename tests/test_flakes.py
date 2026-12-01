"""flakes.py (#490): the one retry rule — ids, budget, positive evidence, the
remote lane binding (A6/A7), the ledger."""
import contextlib
import importlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"


def _flakes():
    sys.path.insert(0, str(PROC))
    return importlib.import_module("flakes")


def _junit(path, cases, errors=None):
    rows = []
    for key, outcome in cases:
        cls, name = key.split("::")
        inner = "" if outcome == "pass" else f"<{outcome} message='x'/>"
        rows.append(f"<testcase classname='{cls}' name='{name}'>{inner}</testcase>")
    errs = errors if errors is not None else sum(o == "error" for _k, o in cases)
    path.write_text(f"<testsuites><testsuite name='s' tests='{len(cases)}' errors='{errs}'>"
                    + "".join(rows) + "</testsuite></testsuites>")
    return path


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


# --- JUnit, budget, positive evidence -------------------------------------------------

def test_read_junit_names_each_testcase_and_its_outcome(tmp_path):
    f = _flakes()
    r = f.read_junit(_junit(tmp_path / "j.xml", [("a::t1", "pass"), ("a::t2", "failure"), ("b::t3", "error"),
                                                 ("b::t4", "skipped")]))
    assert r.failed == ["a::t2", "b::t3"] and not r.unmatched_errors and len(r.cases) == 4


def test_a_collection_error_is_an_error_outside_any_testcase(tmp_path):
    f = _flakes()
    r = f.read_junit(_junit(tmp_path / "j.xml", [("a::t1", "failure")], errors=1))
    assert r.unmatched_errors and "collection" in f.first_allows(r)


@pytest.mark.parametrize("problem", ["entity", "symlink", "stale", "large", "broken"])
def test_a_report_the_rule_cannot_trust_is_unread(tmp_path, problem, monkeypatch):
    f = _flakes()
    p = _junit(tmp_path / "j.xml", [("a::t", "failure")])
    since = None
    if problem == "entity":
        p.write_text("<!DOCTYPE x [<!ENTITY e 'y'>]><testsuite><testcase classname='a' name='&e;'/></testsuite>")
    elif problem == "symlink":
        link = tmp_path / "l.xml"
        link.symlink_to(p)
        p = link
    elif problem == "stale":
        os.utime(p, (100, 100))
        since = 200
    elif problem == "large":
        monkeypatch.setattr(f, "REPORT_BYTES", 10)
    else:
        p.write_text("<testsuite>")
    with pytest.raises(f.Unread):
        f.read_junit(p, since=since)


def test_the_first_run_must_have_run_and_failed_named_tests(tmp_path):
    f = _flakes()
    assert f.first_allows(f.Report((), False)) == "the report holds no testcase"
    assert f.first_allows(f.Report((("a::t", "pass"),), False)) == "the report names no failed test"
    assert f.first_allows(f.Report((("a::t", "failure"),), False)) is None


def test_the_budget_is_k_failed_testcases_run_wide():
    f = _flakes()
    assert f.RETRY_MAX_IDS == 5
    assert f.within_budget(2 + 2) and not f.within_budget(3 + 3) and not f.within_budget(0)


@pytest.mark.parametrize("again, ok", [
    ([("a::t1", "pass"), ("a::t2", "pass")], True),
    ([("a::t1", "pass")], False),                                  # fewer testcases
    ([("a::t1", "pass"), ("a::t3", "pass")], False),               # the failed key is missing
    ([("a::t1", "pass"), ("a::t2", "skipped")], False),            # skipped is no pass
    ([("a::t1", "pass"), ("a::t2", "pass"), ("a::t2", "failure")], False),  # a duplicate key, one red
])
def test_the_rerun_is_positive_evidence_only_when_every_failed_key_passes(again, ok):
    f = _flakes()
    first = f.Report((("a::t1", "pass"), ("a::t2", "failure")), False)
    why = f.rerun_proves(first, f.Report(tuple(again), False), first.failed)
    assert (why is None) == ok, why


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
    entry = {"stage": "unit", "junit": "reports/unit.xml", "retry": [sys.executable, "suite.py"],
             "rootdir": ".", "lastfailed": None, "stack": None, "lane": None}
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


def test_a_red_stage_healed_by_its_own_rerun_is_green_with_retried_and_a_ledger_line(suite):
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": GREEN, "stages": False}])
    assert r.state == "green" and r.retried == ("t::b",), r
    assert r.first_log and "suite step 0" in Path(r.first_log).read_text()
    (line,) = suite.f.ledger(suite.repo)
    assert line["id"] == "t::b" and line["run"] == "finish" and line["event"] == "healed"
    assert any(suite.f.FLAKY_SAYS in s for s in suite.said)


def test_a_red_rerun_stays_red_and_records_nothing(suite):
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": RED, "rc": 1, "stages": False}])
    assert r.state == "red" and suite.f.ledger(suite.repo) == []


def test_over_the_budget_there_is_no_rerun(suite):
    many = [(f"t::x{i}", "failure") for i in range(6)]
    r = suite.go([{"cases": many, "rc": 1}, {"cases": GREEN}])
    assert r.state == "red" and "over the budget" in r.reason
    assert Path(str(suite.plan) + ".n").read_text() == "1"


def test_a_retry_that_writes_no_fresh_marker_cannot_heal(suite):
    suite.entry["retry"] = ["true"]
    r = suite.go([{"cases": RED, "rc": 1}])
    assert r.state == "red" and "marker" in r.reason


@pytest.mark.parametrize("again", [[("t::a", "pass")], [("t::a", "pass"), ("t::b", "skipped")],
                                   [("t::a", "pass"), ("t::b", "pass"), ("t::b", "error")]])
def test_a_rerun_report_without_positive_evidence_stays_red(suite, again):
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": again, "stages": False}])
    assert r.state == "red", r


def test_a_stage_without_a_healable_entry_stays_red(suite):
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": GREEN}], red_ids=())
    assert r.state == "red" and "not healable" in r.reason


def test_a_custom_command_never_heals(suite):
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": GREEN}], heal=False)
    assert r.state == "red"


def test_a_dirtied_tree_takes_no_rerun(suite):
    r = suite.go([{"cases": RED, "rc": 1, "dirty": True}, {"cases": GREEN}])
    assert r.state == "red" and "tree changed" in r.reason


def test_a_stale_marker_that_cannot_be_removed_blocks_the_heal(suite, monkeypatch):
    monkeypatch.setattr(suite.cert, "clear_run", lambda root: False)
    r = suite.go([{"cases": RED, "rc": 1}, {"cases": GREEN}])
    assert r.state == "red" and not r.complete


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


def test_a_second_attempt_does_not_see_the_first_attempts_markers(suite):
    # memory repeat: the second attempt starts clean; a stage only the first attempt marked
    r = suite.go([{"rc": 137, "markers": {"unit": 0, "old": 0}, "names": ["unit", "old"]},
                  {"cases": RED, "rc": 1}, {"cases": GREEN, "stages": False}])
    assert r.state == "green", r
    folder = Path(subprocess.run(["git", "-C", str(suite.repo), "rev-parse", "--absolute-git-dir"],
                                 capture_output=True, text=True).stdout.strip()) / "merge-suite"
    assert not (folder / "old.time").exists()


# --- code review round 1: M2 (the report), M3 (the marker, the timeout), refute 2 (a hang) ---

def test_html_in_a_failure_message_is_no_dtd(tmp_path):
    f = _flakes()
    p = tmp_path / "j.xml"
    p.write_text("<testsuite errors='0'><testcase classname='a' name='t'>"
                 "<failure message='bad page'>&lt;!DOCTYPE html&gt;&lt;html/&gt;</failure>"
                 "<system-out><![CDATA[<!DOCTYPE html><!ENTITY x 'y'>]]></system-out>"
                 "</testcase></testsuite>")
    assert f.read_junit(p).failed == ["a::t"]


def test_a_dtd_in_utf16_is_refused(tmp_path):
    f = _flakes()
    p = tmp_path / "j.xml"
    text = ("<?xml version='1.0' encoding='UTF-16'?><!DOCTYPE x [<!ENTITY e 'y'>]>"
            "<testsuite><testcase classname='a' name='&e;'/></testsuite>")
    p.write_bytes(text.encode("utf-16"))
    with pytest.raises(f.Unread, match="DTD"):
        f.read_junit(p)


def test_nested_testsuites_are_read_whole(tmp_path):
    f = _flakes()
    p = tmp_path / "j.xml"
    p.write_text("<testsuite name='top' errors='1'>"
                 "<testsuite name='inner' errors='1'><testcase classname='a' name='t'><error/></testcase>"
                 "<testcase classname='a' name='u'/></testsuite></testsuite>")
    r = f.read_junit(p)
    assert r.failed == ["a::t"] and len(r.cases) == 2 and not r.unmatched_errors


def test_a_fifo_in_place_of_the_report_is_unread_without_blocking(tmp_path):
    f = _flakes()
    p = tmp_path / "j.xml"
    os.mkfifo(p)
    with pytest.raises(f.Unread, match="regular"):
        f.read_junit(p)


def test_a_timed_out_run_is_red_not_a_memory_abort(repo):
    f = _flakes()
    said = []
    script = "import time\nprint('make: *** [unit] Killed', flush=True)\ntime.sleep(30)\n"
    r = f.run_once(repo, [sys.executable, "-c", script], env=dict(os.environ), timeout=1.5,
                   out=lambda text, end="\n": said.append(text))
    assert r.rc != 0 and r.cause is None, r
    assert any("did not finish" in s for s in said)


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
