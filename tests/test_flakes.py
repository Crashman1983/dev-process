"""flakes.py (#490): the one retry rule — ids, budget, positive evidence, the
remote lane binding (A6/A7), the ledger."""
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
