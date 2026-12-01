"""v2.117 plan B (#492, #489, #481): the tower page answers "what is working
right now, what waits on whom" — one status rule, sections, the locked view,
the background build and the log follow."""
from __future__ import annotations

import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from test_tower_ui import _load_ui, _req_once, _start_server, _stop_server

T0 = 1_764_590_000  # the current session's start


@pytest.fixture
def ui(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "live", "modules": {"tower_ui": True}})
    mod = _load_ui(out, "tower_ui_live")
    table = {"worktrees": [{"path": str(out), "branch": "feat/9-x"}]}
    monkeypatch.setattr(mod._tower, "build", lambda *a, **k: table)
    monkeypatch.setattr(mod._dispatch, "records", lambda _r: [])
    monkeypatch.setattr(mod._dispatch, "queue_load", lambda *a, **k: [])
    return out, mod, table


def _live(**kw):
    return {"branch": "feat/9-x", "alive": True, "state": "live", "started": T0, "last_output": "working",
            "minutes_since_output": 3, **kw}


def _gone(**kw):
    return {"branch": "feat/9-x", "alive": False, "state": "gone", "started": T0, **kw}


def _rep(state, epoch, note="the note"):
    return {"worker": "feat/9-x", "state": state, "epoch": epoch, "note": note, "minutes_ago": 5}


def _status(mod, session, report=None, findings=(), hold=None, **kw):
    return mod._derive_status(session, report, list(findings), hold, **kw)


# --- the status rule: the newer word wins against the session start ---

@pytest.mark.parametrize("report, hold, want", [
    (_rep("blocked", T0 - 60), None, "running"),
    (_rep("blocked", T0 + 60), None, "blocked"),
    (_rep("failed", T0 - 60), None, "running"),
    (_rep("failed", T0 + 60), None, "failed"),
    (None, {"worker": "feat/9-x", "epoch": T0 - 60}, "running"),
    (None, {"worker": "feat/9-x", "epoch": T0 + 60}, "blocked"),
    (None, {"worker": "feat/9-x"}, "blocked"),  # an unknown time falls to the waiting side
], ids=["blocked-older", "blocked-newer", "failed-older", "failed-newer", "hold-older", "hold-newer",
        "hold-untimed"])
def test_live_session_against_older_and_newer_words(ui, report, hold, want):
    _out, mod, _t = ui
    status, note = _status(mod, _live(), report, hold=hold)
    assert status == want
    if want == "running" and report:
        assert "earlier: last report" in note


def test_live_with_stale_finding_stays_running_and_quiet(ui):
    _out, mod, table = ui
    table["sessions"] = [_live(minutes_since_output=95)]
    table["findings"] = [{"kind": "stale-worker", "severity": "medium", "branch": "feat/9-x",
                          "what": "feat/9-x: no commit", "because": "idle 95m"}]
    item, = mod.build_ui_state(_out)["items"]
    assert (item["status"], item["quiet_minutes"], item["section"]) == ("running", 95, "working")


@pytest.mark.parametrize("kind", ["waiting-for-input", "question-unrouted", "question"])
def test_live_waiting_findings_go_to_waiting(ui, kind):
    out, mod, table = ui
    table["sessions"] = [_live()]
    table["findings"] = [{"kind": kind, "severity": "medium", "branch": "feat/9-x",
                          "what": f"feat/9-x waits: {kind} text", "because": "x"}]
    item, = mod.build_ui_state(out)["items"]
    assert item["status"] == "running"
    assert (item["waits_on"], item["section"]) == ("steward", "waiting")
    assert f"{kind} text" in item["waits_on_text"]


def test_live_hold_older_shows_train_badge(ui):
    out, mod, table = ui
    table["sessions"] = [_live()]
    table["holds"] = [{"worker": "feat/9-x", "state": "blocked", "epoch": T0 - 600, "note": "train holds"}]
    item, = mod.build_ui_state(out)["items"]
    assert (item["status"], item["train"], item["waits_on"], item["section"]) == ("running", True, "train", "waiting")


def test_hold_beside_blocked_report_keeps_badge(ui):
    out, mod, table = ui
    table["reports"] = [_rep("blocked", T0, "need a call")]
    table["holds"] = [{"worker": "feat/9-x", "state": "blocked", "epoch": T0}]
    table["findings"] = []  # tower.findings() drops the train-hold finding here (#336)
    item, = mod.build_ui_state(out)["items"]
    assert (item["status"], item["train"], item["waits_on"]) == ("blocked", True, "steward")


def test_session_defect_beside_live_session_is_failed(ui):
    _out, mod, _t = ui
    f = {"kind": "session-defect", "what": "feat/9-x", "because": "model drift"}
    assert _status(mod, _live(), findings=[f]) == ("failed", "model drift")


# --- ended: read from the current run's evidence ---

@pytest.mark.parametrize("session, report, want", [
    (_gone(), None, "ended"),
    (_gone(state="dead"), None, "ended"),
    (_gone(state="unknown", outcome="unknown"), None, "ended"),
    (_gone(state="unknown"), None, "idle"),
    (_gone(phase_over=True), None, "idle"),
    (_gone(), _rep("done", T0 - 600), "ended"),
    (_gone(), _rep("blocked", T0 - 600), "ended"),
    (_gone(), _rep("failed", T0 - 600), "ended"),
    (_gone(report_state="done"), _rep("done", T0 + 60), "idle"),
    (_gone(report_state="failed", report_note="boom"), _rep("failed", T0 + 60, "boom"), "failed"),
    (_gone(report_state="blocked", report_note="ask"), _rep("blocked", T0 + 60, "ask"), "ended"),
], ids=["gone", "dead", "codex-unknown", "tmux-unknown", "phase-over", "old-done", "old-blocked",
        "old-failed", "current-done", "current-failed", "current-blocked-gone"])
def test_ended_rules(ui, session, report, want):
    _out, mod, _t = ui
    status, note = _status(mod, session, report)
    assert status == want
    if session.get("state") == "unknown" and session.get("outcome") != "unknown":
        assert note == "liveness unknown (tmux unavailable)"
    if want == "ended" and report is not None and not session.get("report_state"):
        assert "previous run" in note
    if session.get("report_state") == "done":
        assert note.startswith("done")


def test_ended_is_urgent_and_waits_on_steward(ui):
    out, mod, table = ui
    table["sessions"] = [_gone()]
    item, = mod.build_ui_state(out)["items"]
    assert (item["status"], item["urgency"], item["waits_on"], item["group"]) == (
        "ended", mod._URGENCY["failed"], "steward", "worker")


def test_gone_session_with_busy_orphan_is_ended(ui):
    _out, mod, _t = ui
    procs = [{"label": "claude", "busy": True}]
    assert _status(mod, _gone(), procs=procs)[0] == "ended"


# --- prompt ---

def test_prompt_waits_on_permission_and_target_visible_locked(ui):
    out, mod, table = ui
    table["sessions"] = [_live(prompt="Allow git -C x?", prompt_target=f"git -C {out}/sub status",
                               prompt_minutes=7)]
    st = mod.build_ui_state(out, redact_screen=True)
    item, = st["items"]
    assert (item["status"], item["waits_on"]) == ("prompt", "permission")
    assert item["prompt_target"] == "git -C <wt>/sub status"
    assert "<wt>/sub" in item["note"] and "7 min" in item["note"]
    assert "Allow git" not in json.dumps(st)


def test_prompt_needs_a_live_local_run(ui):
    _out, mod, _t = ui
    assert _status(mod, _gone(prompt="Allow?"))[0] == "ended"
    assert _status(mod, {**_live(prompt="Allow?"), "state": "remote"})[0] == "running"


# --- processes on rows without a record ---

def test_busy_process_lifts_idle_only(ui):
    out, mod, table = ui
    table["worktrees"][0]["processes"] = [{"label": "claude", "unit": None, "busy": True, "pid": 1, "started": 1},
                                          {"label": "bash", "unit": None, "busy": False, "pid": 2, "started": 1}]
    item, = mod.build_ui_state(out)["items"]
    assert (item["status"], item["note"]) == ("running", "busy: claude")
    assert [p["label"] for p in item["processes"]] == ["claude", "bash"]
    assert set(item["processes"][0]) == {"label", "unit", "busy"}  # no pid, no argv
    # a blocked report stays blocked whatever runs in the worktree (R1 refute A5)
    table["reports"] = [_rep("blocked", T0)]
    item, = mod.build_ui_state(out)["items"]
    assert item["status"] == "blocked"
    # a stale-worker finding stays stale (R1 refute A1)
    table["reports"] = []
    table["findings"] = [{"kind": "stale-worker", "severity": "medium", "branch": "feat/9-x",
                          "what": "feat/9-x: no commit; busy: claude", "because": "idle 2h"}]
    item, = mod.build_ui_state(out)["items"]
    assert item["status"] == "stale"


def test_busy_main_without_plan_is_kept(ui):
    out, mod, table = ui
    table["integration_ref"] = "origin/main"
    table["worktrees"][0]["branch"] = "main"
    assert mod.build_ui_state(out)["items"] == []
    table["worktrees"][0]["processes"] = [{"label": "pytest", "unit": None, "busy": True}]
    item, = mod.build_ui_state(out)["items"]
    assert (item["branch"], item["status"]) == ("main", "running")


# --- leftovers ---

@pytest.mark.parametrize("minutes, extra, leftover", [
    (7 * 60, {}, True),
    (5 * 60, {}, False),
    (None, {}, False),
    (7 * 60, {"findings": [{"kind": "stale-worker", "severity": "medium", "branch": "feat/9-x",
                            "what": "x", "because": "idle 7h"}]}, False),
    (7 * 60, {"reports": [_rep("blocked", T0)]}, False),
    (7 * 60, {"reports": [_rep("failed", T0)]}, False),
    (7 * 60, {"sessions": [_gone()]}, False),
], ids=["idle-7h", "idle-5h", "unknown-age", "stale-7h", "blocked-7h", "failed-7h", "ended-7h"])
def test_leftover_rule(ui, minutes, extra, leftover):
    out, mod, table = ui
    table["worktrees"][0]["minutes_since_commit"] = minutes
    table.update(extra)
    for r in table.get("reports") or []:
        r["minutes_ago"] = minutes
    item, = mod.build_ui_state(out)["items"]
    assert (item["group"] == "leftover") is leftover
    assert (item["section"] == "leftover") is leftover


@pytest.mark.parametrize("severity, leftover", [("high", False), ("medium", False), ("low", True)])
def test_leftover_keeps_rows_with_findings(ui, severity, leftover):
    out, mod, table = ui
    table["worktrees"][0]["minutes_since_commit"] = 8 * 60
    table["findings"] = [{"kind": "far-behind", "severity": severity, "branch": "feat/9-x",
                          "what": "feat/9-x is 900 commits behind", "because": "x"}]
    item, = mod.build_ui_state(out)["items"]
    assert (item["group"] == "leftover") is leftover


# --- matching, attention, questions ---

def test_finding_branch_field_decides(ui):
    _out, mod, _t = ui
    f = {"kind": "stale-worker", "branch": "feat/a", "what": "feat/b: no commit"}
    assert mod._finding_matches_branch(f, "feat/a")
    assert not mod._finding_matches_branch(f, "feat/b")


def test_unmatched_findings_go_to_attention(ui):
    out, mod, table = ui
    table["findings"] = [
        {"kind": "leftover-tmp", "severity": "medium", "what": "/dev/shm/x holds 2 GB", "because": "y",
         "paths": ["/dev/shm/x"], "source": "tmp_scan", "age_seconds": 12},
        {"kind": "flaky", "severity": "low", "branch": "feat/9-x", "what": "t::x flaked", "because": "z"},
    ]
    st = mod.build_ui_state(out, redact_screen=True)
    assert [f["kind"] for f in st["attention"]] == ["leftover-tmp"]
    assert st["attention"][0]["paths"] == ["/dev/shm/x"] and st["attention"][0]["source"] == "tmp_scan"
    item, = st["items"]
    assert [f["kind"] for f in item["findings"]] == ["flaky"]


def test_question_follows_owning_worktree(ui, tmp_path):
    out, mod, table = ui
    plan = out / ".process-work/plans/2026-12-01-own.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan\nissue: #9\ntier: 2\n", encoding="utf-8")
    rel = plan.relative_to(out).as_posix()
    other = tmp_path / "other"
    other.mkdir()
    table["worktrees"].append({"path": str(other), "branch": "main"})
    table["questions"] = [
        {"plan": rel, "branch": "main", "date": "2026-12-01", "who": "w", "question": "copy on main?"},
        {"plan": rel, "branch": "feat/9-x", "date": "2026-12-01", "who": "w", "question": "which way?"},
    ]
    st = mod.build_ui_state(out)
    item = next(i for i in st["items"] if i["branch"] == "feat/9-x")
    assert [q["question"] for q in item["questions"]] == ["which way?"]
    assert (item["waits_on"], item["section"]) == ("steward", "waiting")
    assert "which way?" in item["waits_on_text"]


# --- attribution fallback (T5) ---

def test_attribution_falls_back_to_changed_plans(ui):
    out, mod, table = ui
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    for i in range(1, 51):
        (plans / f"2026-11-01-{i:02}.md").write_text(f"# P\nissue: #{i}\ntier: 3\n- [ ] t\n", encoding="utf-8")
    own = plans / "2026-12-01-v2.117-tower.md"
    own.write_text("# Own\nissue: #492\ntier: 3\n- [ ] Own task\n", encoding="utf-8")
    rel = own.relative_to(out).as_posix()
    table["worktrees"][0]["branch"] = "plan/v2.117-tower"
    item, = mod.build_ui_state(out)["items"]
    assert item["plan_paths"] == []  # no number in the branch, nothing changed
    table["worktrees"][0]["plans_changed"] = [rel]
    item, = mod.build_ui_state(out)["items"]
    assert item["plan_paths"] == [rel]
    assert [t["text"] for t in item["tasks"]] == ["Own task"]
    assert item["issue"] == 492


def test_dirty_main_with_plan_gets_a_row(ui):
    out, mod, table = ui
    table["integration_ref"] = "origin/main"
    table["worktrees"][0]["branch"] = "main"
    own = out / ".process-work/plans/2026-12-01-steward.md"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text("# S\nissue: #5\ntier: 3\n", encoding="utf-8")
    table["worktrees"][0]["plans_changed"] = [own.relative_to(out).as_posix()]
    item, = mod.build_ui_state(out)["items"]
    assert item["branch"] == "main"


# --- what a locked viewer sees ---

SECRET = "SCREEN_SENTINEL_7f3a"


def test_locked_view_has_no_screen_text_anywhere(ui):
    out, mod, table = ui
    table["sessions"] = [
        _live(last_output=SECRET, prompt=f"Allow {SECRET}?", prompt_target="git status", prompt_minutes=3),
        {**_live(last_output=SECRET), "branch": "feat/other"},
        {**_live(last_output=SECRET, minutes_since_output=90), "branch": "feat/quiet"},
    ]
    table["findings"] = [
        {"kind": "permission-prompt", "severity": "high", "branch": "feat/9-x",
         "what": f"feat/9-x sits at a permission prompt for 3 min: {SECRET}", "because": "b"},
        {"kind": "question-unrouted", "severity": "high", "branch": "feat/quiet",
         "what": f"feat/quiet waits for input for 90 min: {SECRET}", "because": "b"},
        {"kind": "question-unrouted", "severity": "high",
         "what": f"feat/nowhere waits for input: {SECRET}", "because": "b"},
    ]
    locked = json.dumps(mod.build_ui_state(out, redact_screen=True))
    assert SECRET not in locked
    assert "git status" in locked  # the structured target stays visible
    assert SECRET in json.dumps(mod.build_ui_state(out, redact_screen=False))


def test_state_keeps_absolute_paths_out(ui):
    out, mod, table = ui
    table["findings"] = [{"kind": "leftover-tmp", "severity": "low", "what": f"{out}/tmp/x is large",
                          "because": "b", "paths": [f"{out}/tmp/x"]}]
    raw = json.dumps(mod.build_ui_state(out))
    assert str(out) not in raw


# --- the server: background build, generations, reserve slot, log lookup ---

@pytest.fixture
def srv_ui(ui, monkeypatch):
    out, mod, table = ui
    calls = {"n": 0}
    gate = threading.Event()
    gate.set()
    fail = {"next": False}

    def build_table(root, *, remote=False, slow=True):
        assert slow is False  # the server's core build leaves the slow sections out
        calls["n"] += 1
        gate.wait(10)
        if fail["next"]:
            fail["next"] = False
            raise RuntimeError("build broke")
        return {**table, "generated": calls["n"]}

    monkeypatch.setattr(mod, "build_table", build_table)
    monkeypatch.setattr(mod._tower, "slow_sections", lambda root, t: {"lanes": [], "findings": []})
    srv, _tok, th = _start_server(mod, out, host="127.0.0.1", cache_seconds=30.0)
    yield out, mod, srv, calls, gate, fail
    gate.set()
    _stop_server(srv, th)


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


def _auth_check(port: int, token: str = "x" * 16):
    return _req_once(port, "POST", "/api/auth/check", body=b"",
                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})


def test_cold_state_answers_at_once(srv_ui):
    _out, _mod, srv, calls, gate, _fail = srv_ui
    gate.clear()  # the first build hangs
    t0 = time.monotonic()
    with ThreadPoolExecutor(10) as ex:
        got = list(ex.map(lambda _i: _req_once(srv.bound_port, "GET", "/api/state"), range(10)))
    assert time.monotonic() - t0 < 2.5
    assert {c for c, _h, _b in got} == {503}
    assert all(h.get("retry-after") == "2" and json.loads(b)["building"] is True for _c, h, b in got)
    assert calls["n"] == 1  # single flight
    code, _h, _b = _auth_check(srv.bound_port)
    assert code in (401, 403)  # answered by its handler while the build hangs, not 503
    gate.set()
    assert _wait(lambda: _req_once(srv.bound_port, "GET", "/api/state")[0] == 200)


def test_auth_check_reachable_with_client_slots_full(ui, monkeypatch):
    out, mod, _table = ui
    monkeypatch.setattr(mod, "MAX_CONNECTIONS_PER_CLIENT", 2)
    token = "reserve_slot_token_1"
    srv, _gen, th = _start_server(mod, out, host="127.0.0.1", token=token)
    held = [socket.create_connection(("127.0.0.1", srv.bound_port), timeout=5.0) for _ in range(2)]
    try:
        for s in held:
            s.sendall(b"GET /api/state HTTP/1.1\r\n")  # unfinished: each holds a slot
        time.sleep(0.3)
        code, _h, body = _auth_check(srv.bound_port, token)
        assert (code, json.loads(body)) == (200, {"ok": True})
        code, hdrs, _b = _req_once(srv.bound_port, "GET", "/")
        assert code == 503 and hdrs.get("retry-after") == "2"  # the reserve serves auth only
    finally:
        for s in held:
            s.close()
        _stop_server(srv, th)


def test_forced_refresh_answers_at_once_with_old_snapshot(srv_ui):
    _out, _mod, srv, calls, gate, _fail = srv_ui
    assert _wait(lambda: srv.get_state() is not None)
    first = srv.get_state()
    time.sleep(1.1)
    gate.clear()
    snap = srv.get_state(force_refresh=True)
    assert snap["building"] is True and snap["built_at"] == first["built_at"]
    assert snap["generated"] == first["generated"]
    gate.set()
    assert _wait(lambda: srv.get_state()["generated"] > first["generated"])


def test_build_failure_keeps_snapshot_and_releases(srv_ui):
    _out, _mod, srv, calls, _gate, fail = srv_ui
    assert _wait(lambda: srv.get_state() is not None)
    first = srv.get_state()
    fail["next"] = True
    time.sleep(1.1)
    srv.get_state(force_refresh=True)
    assert _wait(lambda: srv.get_state()["build_error"] is not None)
    snap = srv.get_state()
    assert snap["generated"] == first["generated"] and "build broke" in snap["build_error"]["error"]
    time.sleep(1.1)
    srv.get_state(force_refresh=True)
    assert _wait(lambda: srv.get_state()["generated"] > first["generated"])
    assert srv.get_state()["build_error"] is None


def test_action_is_followed_by_a_later_generation(srv_ui):
    _out, _mod, srv, calls, gate, _fail = srv_ui
    assert _wait(lambda: srv.get_state() is not None)
    gate.clear()
    time.sleep(1.1)
    srv.get_state(force_refresh=True)  # a build starts before the action ...
    assert _wait(lambda: calls["n"] == 2)
    srv.invalidate_cache()  # ... the action ends during it
    got = {}
    t = threading.Thread(target=lambda: got.setdefault("s", srv.get_state()))
    t.start()
    time.sleep(0.2)
    assert t.is_alive()  # the state after an action waits for the build after it
    gate.set()
    t.join(10)
    assert got["s"]["generated"] == 3 and calls["n"] == 3


def test_one_build_serves_both_views(srv_ui):
    _out, _mod, srv, calls, _gate, _fail = srv_ui
    assert _wait(lambda: srv.get_state() is not None)
    a, b = srv.get_state(redact_screen=False), srv.get_state(redact_screen=True)
    assert calls["n"] == 1 and a["generated"] == b["generated"] == 1


def _write_record(mod, out: Path, branch: str, content: str) -> Path:
    p = mod._dispatch._record_path(out, branch)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


@pytest.mark.parametrize("content", ["[1, 2]", "null", "{not json", '"text"',
                                     json.dumps({"branch": "feat__x", "log": "x"})],
                         ids=["array", "null", "bad-json", "string", "mismatch"])
def test_log_lookup_rejects_bad_records(srv_ui, monkeypatch, content):
    out, mod, srv, _calls, _gate, _fail = srv_ui
    _write_record(mod, out, "feat/x", content)
    monkeypatch.setattr(mod._dispatch, "records", lambda _r: pytest.fail("records() read for one log"))
    code, _h, body = _req_once(srv.bound_port, "GET", "/api/log?branch=feat/x&lines=5")
    assert (code, json.loads(body)["error"]) == (404, "no dispatched record for branch")


def test_log_lookup_loads_only_the_requested_record(srv_ui, monkeypatch):
    out, mod, srv, _calls, _gate, _fail = srv_ui
    log = out / "w.log"
    log.write_text("one\ntwo\nthree\n", encoding="utf-8")
    _write_record(mod, out, "feat/x", json.dumps({"branch": "feat/x", "log": str(log), "pid": 0}))
    seen = []
    orig = mod._dispatch._load_record
    monkeypatch.setattr(mod._dispatch, "_load_record", lambda r, b: (seen.append(b), orig(r, b))[1])
    monkeypatch.setattr(mod._dispatch, "records", lambda _r: pytest.fail("records() read for one log"))
    code, _h, body = _req_once(srv.bound_port, "GET", "/api/log?branch=feat/x&lines=2")
    assert code == 200 and json.loads(body)["text"] == "two\nthree"
    assert seen == ["feat/x"]


def test_log_tail_reads_bounded_bytes(ui, monkeypatch, tmp_path):
    _out, mod, _table = ui
    log = tmp_path / "big.log"
    log.write_bytes(b"x" * 4_000_000 + b"\nlast line\n")
    read = []
    orig_open = Path.open

    def spy_open(self, *a, **k):
        fh = orig_open(self, *a, **k)
        if self == log:
            real = fh.read
            fh.read = lambda n=-1: (read.append(n), real(n))[1]  # type: ignore[method-assign]
        return fh

    monkeypatch.setattr(Path, "open", spy_open)
    text, mins = mod._record_output({"branch": "b", "log": str(log), "runner": "detached"}, 3)
    assert text.endswith("last line") and mins == 0
    assert read and all(0 < n <= mod.MAX_LOG_BYTES for n in read)
