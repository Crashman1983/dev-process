"""v2.117 plan B (#492, #489, #481): the tower page answers "what is working
right now, what waits on whom" — one status rule, sections, the locked view,
the background build and the log follow."""
from __future__ import annotations

import json

import pytest

from test_tower_ui import _load_ui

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
