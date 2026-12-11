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

from test_tower_ui import _child_flow, _load_ui, _repo, _req_once, _start_server, _stop_server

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


@pytest.mark.parametrize("state", ["failed", "blocked"])
def test_remote_report_newer_than_the_local_started_wins(ui, state):
    """Code review R1 #4: sessions() reads local reports only; a remote host's
    newer word must still supersede the local `started`."""
    _out, mod, _t = ui
    sess = {**_live(), "alive": False, "state": "remote", "where": "another host",
            "report_state": "started", "report_epoch": T0, "report_note": ""}
    assert _status(mod, sess, _rep(state, T0 + 300, "remote word")) == (state, "remote word")
    assert _status(mod, sess, _rep("started", T0, ""))[0] == "running"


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



@pytest.mark.parametrize("severity, attention", [("high", True), ("medium", True), ("low", False)])
def test_branch_finding_the_status_does_not_read_stays_in_attention(ui, severity, attention):
    """Code review R2, refute 1: a high flaky on a working row changes neither
    status nor waits_on — it stays in Needs attention, beside the row."""
    out, mod, table = ui
    table["sessions"] = [_live()]
    table["findings"] = [{"kind": "flaky", "severity": severity, "branch": "feat/9-x",
                          "what": "t::refund failed 3 of 10", "because": "z", "test_id": "t::refund"}]
    st = mod.build_ui_state(out)
    item, = st["items"]
    assert [f["kind"] for f in item["findings"]] == ["flaky"]
    assert ([f.get("test_id") for f in st["attention"]] == ["t::refund"]) is attention
    assert not [f for f in st["attention"] if f["kind"] == "stale-worker"]


def test_row_status_findings_do_not_repeat_in_attention(ui):
    out, mod, table = ui
    table["findings"] = [{"kind": "stale-worker", "severity": "medium", "branch": "feat/9-x",
                          "what": "feat/9-x: no commit", "because": "z"}]
    assert mod.build_ui_state(out)["attention"] == []


def test_remote_preserve_keeps_each_branch_question(ui):
    """Code review R2 N2: a remote branch's question on a plan main also
    carries survives the cooldown — the branch is part of the key."""
    _out, mod, _t = ui
    q = {"plan": "p.md", "date": "2026-12-01", "who": "w", "question": "A or B?"}
    table = {"questions": [{**q, "branch": "main"}]}
    mod._apply_remote_preserve(table, {"remote_questions": [{**q, "branch": "feat/r", "remote": True}]})
    assert [x["branch"] for x in table["questions"]] == ["main", "feat/r"]


def test_a_branch_question_outside_the_row_plans_is_the_row_own(ui):
    """Code review R3 N2: the row that waits on a question shows it, so the
    Waiting list does not show it a second time."""
    out, mod, table = ui
    q = {"plan": ".process-work/plans/2026-12-01-other.md", "branch": "feat/9-x", "date": "2026-12-01",
         "who": "w", "question": "A or B?"}
    table["questions"] = [q]
    table["findings"] = [{"kind": "question", "severity": "high", "branch": "feat/9-x", "plan": q["plan"],
                          "what": "w asks", "because": "x"}]
    item, = mod.build_ui_state(out)["items"]
    assert item["plan_paths"] == [] and [x["question"] for x in item["questions"]] == ["A or B?"]
    assert item["waits_on"] == "steward"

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
                          "because": f"stderr: {out}/x failed", "paths": [f"{out}/tmp/x"]},
                         {"kind": "session-defect", "severity": "high", "branch": "feat/9-x", "what": "feat/9-x",
                          "because": f"anchor {out}/.git missing"}]
    plan = out / ".process-work/plans/2026-12-01-own.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan\nissue: #9\n", encoding="utf-8")
    table["questions"] = [{"plan": plan.relative_to(out).as_posix(), "branch": "feat/9-x",
                           "question": f"delete {out}/build?"}]
    raw = json.dumps(mod.build_ui_state(out))
    assert str(out) not in raw  # because, questions too (code review R1 #6)


def test_optional_hook_fields_reach_the_state(ui):
    """Code review R1 #12: the documented optional fields are forwarded."""
    out, mod, table = ui
    table["findings"] = [{"kind": "flaky", "severity": "low", "what": "t", "because": "b",
                          "bytes": 5, "ram": True, "test_id": "t::x", "complete": False}]
    f, = mod.build_ui_state(out)["attention"]
    assert (f["bytes"], f["ram"], f["test_id"], f["complete"]) == (5, True, "t::x", False)


def test_dirty_main_plan_end_to_end(render, tmp_path):
    """Code review R1 #1/#9: through the real tower.build, a dirty main that
    changes a plan gets a row with that plan."""
    import subprocess
    out = render(tmp_path / "repo", {"project_name": "e2e", "modules": {"tower_ui": True}})
    _repo(out)
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(out), str(bare)], check=True)
    subprocess.run(["git", "-C", str(out), "remote", "add", "origin", str(bare)], check=True)
    subprocess.run(["git", "-C", str(out), "fetch", "-q", "origin"], check=True)
    mod = _load_ui(out, "tower_ui_e2e")
    assert not any(i["branch"] == "main" for i in mod.build_ui_state(out)["items"])
    plan = out / ".process-work/plans/2026-12-01-steward.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# S\nissue: #5\ntier: 3\n- [ ] steward task\n", encoding="utf-8")
    item = next(i for i in mod.build_ui_state(out)["items"] if i["branch"] == "main")
    assert item["plan_paths"] == [".process-work/plans/2026-12-01-steward.md"]



def test_main_question_stays_on_main_end_to_end(render, tmp_path, monkeypatch):
    """Code review R2 N1 (Neon's repro): main carries an open DECISION NEEDED;
    two worktrees forked from it change nothing. The inherited copy asks nothing
    for their branches: no steward wait, the idle one is a leftover, a quiet
    worker there still gets a high question-unrouted, and main's question shows
    once."""
    import os
    import subprocess
    old = f"@{int(time.time()) - 3 * 86400} +0000"
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_AUTHOR_DATE": old, "GIT_COMMITTER_DATE": old}

    def git(*args):
        subprocess.run(["git", "-C", str(out), *args], check=True, env=env, capture_output=True)
    out = render(tmp_path / "repo", {"project_name": "e2e", "modules": {"tower_ui": True}})
    plan = out / ".process-work/plans/2026-12-01-main.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan\ntier: 2\nissue: #9\n\n## Decisions\n\n"
                    "DECISION NEEDED 2026-12-01 steward: A or B?\n", encoding="utf-8")
    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(out), str(bare)], check=True, capture_output=True)
    git("remote", "add", "origin", str(bare))
    git("fetch", "-q", "origin")
    git("remote", "set-head", "origin", "main")
    for b in ("feat/9-x", "feat/10-other"):
        git("worktree", "add", "-q", "-b", b, str(tmp_path / b.replace("/", "-")), "origin/main")
    mod = _load_ui(out, "tower_ui_e2e_n1")
    monkeypatch.setattr(mod._dispatch, "records", lambda _r: [])
    real_build = mod._tower.build

    def build(*a, **k):
        t = real_build(*a, **k)
        t.setdefault("findings", []).append({"kind": "flaky", "severity": "low", "branch": "feat/10-other",
                                             "what": "t::x flaked once", "because": "z"})
        return t
    monkeypatch.setattr(mod._tower, "build", build)
    st = mod.build_ui_state(out)
    rows = {i["branch"]: i for i in st["items"]}
    assert [(q["branch"], q["question"]) for q in st.get("questions", [])] == [("main", "A or B?")]
    for b in ("feat/9-x", "feat/10-other"):
        assert rows[b]["waits_on"] != "steward" and not rows[b].get("questions"), rows[b]
    # 0 ahead: nothing in flight, not "paths unknown" (a medium finding would keep it out of Leftovers)
    assert rows["feat/10-other"]["section"] == "leftover", rows["feat/10-other"]["findings"]
    assert not [f for f in st["attention"] if f["kind"] == "question"]  # shown once, under Waiting
    table = mod._tower.build(out)
    quiet = {"branch": "feat/10-other", "phase": "execute", "alive": True, "state": "live",
             "minutes_since_output": 60, "phase_over": False}
    got = mod._tower.findings({**table, "sessions": [quiet], "overlaps": table.get("overlaps", [])}, 60)
    unrouted, = [f for f in got if f["kind"] in ("question-unrouted", "waiting-for-input")]
    assert (unrouted["kind"], unrouted["severity"]) == ("question-unrouted", "high")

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
    assert _wait(lambda: not srv._building)
    assert calls["n"] == 1  # the requests during the first build queued no second one


def test_first_build_failure_is_shown_and_retried(srv_ui):
    out, _mod, srv, calls, _gate, fail = srv_ui
    fail["next"] = True
    assert _req_once(srv.bound_port, "GET", "/api/state")[0] == 503
    assert _wait(lambda: srv.cold_error() is not None)
    code, _h, body = _req_once(srv.bound_port, "GET", "/api/state")
    data = json.loads(body)
    assert code == 503 and "build broke" in data["build_error"]["error"]
    assert str(out) not in body.decode()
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


def test_action_during_a_failing_build_is_built_at_once(srv_ui):
    """Code review R1 #3: the build after the action runs even though the one
    before it failed; the post-action state does not wait 30 s."""
    _out, _mod, srv, calls, gate, fail = srv_ui
    assert _wait(lambda: srv.get_state() is not None)
    gate.clear()
    time.sleep(1.1)
    srv.get_state(force_refresh=True)
    assert _wait(lambda: calls["n"] == 2)
    fail["next"] = True  # the build in flight fails ...
    srv.invalidate_cache()  # ... after an action ended during it
    got = {}
    t = threading.Thread(target=lambda: got.setdefault("s", srv.get_state()))
    t0 = time.monotonic()
    t.start()
    gate.set()
    t.join(10)
    assert time.monotonic() - t0 < 5
    assert got["s"]["generated"] == 3 and got["s"]["build_error"] is None


def test_one_build_serves_both_views(srv_ui, monkeypatch):
    _out, mod, srv, calls, _gate, _fail = srv_ui
    reads = []
    orig = mod._worktree_plans_and_tasks
    monkeypatch.setattr(mod, "_worktree_plans_and_tasks", lambda *a: (reads.append(a[1]), orig(*a))[1])
    assert _wait(lambda: srv.get_state() is not None)
    assert reads == ["feat/9-x"]  # both views share one plan read per worktree (bench, #473)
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


def test_log_record_removed_during_the_read_is_404(srv_ui, monkeypatch):
    _out, mod, srv, _calls, _gate, _fail = srv_ui

    def vanish(root, branch):
        raise FileNotFoundError("removed during the read")
    monkeypatch.setattr(mod._dispatch, "_load_record", vanish)
    code, _h, _b = _req_once(srv.bound_port, "GET", "/api/log?branch=feat/x&lines=5")
    assert code == 404


@pytest.mark.parametrize("rec, tmux", [
    ({"branch": "feat/x", "tmux_window": "s:1", "state": "live"}, True),
    ({"branch": "feat/x", "harness": "codex", "state": "gone"}, False),
], ids=["tmux", "codex"])
def test_log_loads_only_the_requested_tmux_or_codex_record(srv_ui, monkeypatch, rec, tmux):
    out, mod, srv, _calls, _gate, _fail = srv_ui
    log = out / "c.log"
    log.write_text("a\nb\n", encoding="utf-8")
    rec = {**rec, "log": str(log)}
    seen, screens = [], []
    monkeypatch.setattr(mod._dispatch, "_load_record", lambda r, b: (seen.append(b), (Path("x"), dict(rec)))[1])
    monkeypatch.setattr(mod._dispatch, "records", lambda _r: pytest.fail("records() read for one log"))
    monkeypatch.setattr(mod._dispatch, "last_output", lambda r, n=1: (screens.append(n), ("screen", 0))[1])
    code, _h, body = _req_once(srv.bound_port, "GET", "/api/log?branch=feat/x&lines=7")
    assert code == 200 and seen == ["feat/x"]
    assert (json.loads(body)["text"], screens) == (("screen", [7]) if tmux else ("a\nb", []))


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


# --- the page, in node with a stub DOM (skipped without node, like `node --check`) ---

_HARNESS = r"""
class N {
  constructor(tag) { this.tagName = tag; this.children = []; this._t = ""; this.className = "";
    this.style = {}; this.dataset = {}; this.disabled = false; this.value = "";
    this.scrollTop = 0; this.scrollHeight = 1000; this.clientHeight = 100; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...children) { this._t = ""; this.children = children; }
  querySelector(s) { return find(this, n => s === "#" + n.id); }
  get childNodes() { return this.children; }
  set textContent(v) { this._t = String(v); this.children = []; }
  get textContent() { return this._t + this.children.map(c => c.textContent).join(" "); }
  focus() {} setSelectionRange() {} addEventListener() {} setAttribute(k, v) { this[k] = String(v); } removeAttribute(k) { delete this[k]; }
}
const ids = new Map();
const listeners = {};
globalThis.document = {
  getElementById(id) { if (!ids.has(id)) ids.set(id, new N("div")); return ids.get(id); },
  createElement(t) { return new N(t); },
  querySelectorAll() { return []; },
  querySelector(s) { const k = "qs:" + s; if (!ids.has(k)) ids.set(k, new N("div")); return ids.get(k); },
  activeElement: null, visibilityState: "visible",
  addEventListener(e, f) { listeners[e] = f; },
};
globalThis.window = { confirm: () => true };
const pending = [];
globalThis.fetch = (url, opts) => new Promise(resolve => pending.push({ url, opts, resolve }));
let nextTimer = 1;
const intervals = new Map();
globalThis.setInterval = (fn, ms) => { const id = nextTimer++; intervals.set(id, { fn, ms }); return id; };
globalThis.clearInterval = (id) => { intervals.delete(id); };
globalThis.setTimeout = (fn) => { Promise.resolve().then(fn); return 0; };
const resp = (status, body, headers) => ({ status, ok: status >= 200 && status < 300,
  headers: { get: k => (headers || {})[k] }, json: async () => body });
const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };
const find = (n, pred) => { if (pred(n)) return n; for (const c of n.children) { const f = find(c, pred); if (f) return f; } return null; };
const btn = (id, label) => find(document.getElementById(id), n => n.tagName === "button" && n.textContent === label);
const text = (id) => document.getElementById(id).textContent;
const all = () => [...ids.values()].map(n => n.textContent).join(" | ");
const take = (frag) => { const i = pending.findIndex(p => p.url.includes(frag)); return i < 0 ? null : pending.splice(i, 1)[0]; };
const fire = (ms) => { for (const v of [...intervals.values()]) if (v.ms === ms) v.fn(); };
const state = (extra) => Object.assign({ repo: "r", needs_token: true, read_only: false, auth_all: false,
  items: [], queue: [], questions: [], attention: [], age_seconds: 1, building: false }, extra || {});
const row = (extra) => Object.assign({ key: "feat/a", branch: "feat/a", status: "running", section: "working",
  group: "worker", has_record: true, detached: false, processes: [], tasks: [], findings: [], questions: [],
  note: "" }, extra || {});
async function unlock() {
  take("/api/state").resolve(resp(200, state()));
  await flush();
  const box = document.getElementById("token-controls");
  box.children[0].value = "tok_123456789";
  box.children[1].onclick();
  await flush();
  const checking = text("token-controls");
  take("/api/auth/check").resolve(resp(200, { ok: true }));
  await flush();
  return checking;
}
const out = {};
const SCENARIO = process.argv[2];
(async () => {
  __PAGE__
  await flush();
  if (SCENARIO === "unlock") {
    out.checking = await unlock();
    out.controls = text("token-controls");
    out.statePending = pending.filter(p => p.url.startsWith("/api/state")).length;
    out.fresh = text("fresh-line");
  } else if (SCENARIO === "poll") {
    fire(5000); fire(5000);
    out.calls = pending.filter(p => p.url.startsWith("/api/state")).length;
  } else if (SCENARIO === "lock-late-state") {
    await unlock();
    const late = take("/api/state");
    btn("token-controls", "Token active (lock)").onclick();
    late.resolve(resp(200, state({ items: [row({ note: "UNLOCKED_ONLY" , waits_on_text: "UNLOCKED_ONLY"})] })));
    await flush();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    out.leak = all().includes("UNLOCKED_ONLY");
    out.controls = text("token-controls");
  } else if (SCENARIO === "follow") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    find(document.getElementById("working-box"), n => n.className === "item-btn").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(200, { text: "first" }));
    await flush();
    btn("working-box", "Follow").onclick();
    take("/api/log").resolve(resp(200, { text: "second" }));
    await flush();
    out.interval = [...intervals.values()].some(v => v.ms === 2000);
    fire(2000);
    const p = take("/api/log");
    out.lines200 = !!p && p.url.endsWith("lines=200");
    out.pinned = find(document.getElementById("working-box"), n => n.tagName === "pre").scrollTop === 1000;
    p.resolve(resp(503, {}, { "Retry-After": "7" }));
    await flush();
    out.stopped = ![...intervals.values()].some(v => v.ms === 2000);
    out.echo = text("cmd-echo");
  } else if (SCENARIO === "lock-late-log") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    find(document.getElementById("working-box"), n => n.className === "item-btn").onclick();
    btn("working-box", "Show log").onclick();
    const late = take("/api/log");
    btn("token-controls", "Token active (lock)").onclick();
    late.resolve(resp(200, { text: "LATE_LOG" }));
    await flush();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    out.leak = all().includes("LATE_LOG");
  } else if (SCENARIO === "hidden") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    find(document.getElementById("working-box"), n => n.className === "item-btn").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(200, { text: "x" }));
    await flush();
    btn("working-box", "Follow").onclick();
    take("/api/log").resolve(resp(200, { text: "y" }));
    await flush();
    document.visibilityState = "hidden";
    listeners.visibilitychange();
    out.stopped = ![...intervals.values()].some(v => v.ms === 2000);
  } else if (SCENARIO === "token-429-401") {
    await unlock();
    take("/api/state").resolve(resp(429, {}, { "Retry-After": "60" }));
    await flush();
    out.after429 = text("token-controls");
    out.echo429 = text("cmd-echo");
    document.getElementById("btn-refresh").onclick();
    take("/api/state").resolve(resp(401, {}));
    await flush();
    out.after401 = text("token-controls");
  } else if (SCENARIO === "lock-clears-all") {
    await unlock();
    document.getElementById("flow-panel").open = true;
    take("/api/state").resolve(resp(200, state({ items: [row()],
      attention: [{ kind: "question-unrouted", severity: "high", what: "SCREEN_X" }],
      flow: JSON.parse(process.argv[3]), flow_age_seconds: 4, gates: [{ gate: "GATE_X" }] })));
    await flush();
    const privateContent = () => ["SCREEN_X", "Start → production", "Updated 4 s ago", "GATE_X"]
      .filter(value => all().includes(value));
    out.before = privateContent();
    btn("token-controls", "Token active (lock)").onclick();
    await flush();
    out.during = privateContent();
    out.controlsDuring = text("token-controls");
    take("/api/state").resolve(resp(503, {}, { "Retry-After": "2" }));
    await flush();
    out.leak = privateContent();
    out.controls = text("token-controls");
  } else if (SCENARIO === "log-401") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    find(document.getElementById("working-box"), n => n.className === "item-btn").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(401, {}));
    await flush();
    out.controls = text("token-controls");
  } else if (SCENARIO === "follow-401" || SCENARIO === "follow-429") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    find(document.getElementById("working-box"), n => n.className === "item-btn").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(200, { text: "x" }));
    await flush();
    btn("working-box", "Follow").onclick();
    take("/api/log").resolve(resp(200, { text: "y" }));
    await flush();
    fire(2000);
    take("/api/log").resolve(resp(SCENARIO === "follow-401" ? 401 : 429, {}, { "Retry-After": "9" }));
    await flush();
    out.stopped = ![...intervals.values()].some(v => v.ms === 2000);
    out.echo = text("cmd-echo");
  } else if (SCENARIO === "switch") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row(), row({ key: "feat/b", branch: "feat/b" })] })));
    await flush();
    const rowBtn = (b) => find(document.getElementById("working-box"),
      n => n.className === "item-btn" && n.textContent.includes(b));
    rowBtn("feat/a").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(200, { text: "a1" }));
    await flush();
    btn("working-box", "Follow").onclick();
    take("/api/log").resolve(resp(200, { text: "a2" }));
    await flush();
    fire(2000);
    const oldA = take("/api/log");
    rowBtn("feat/b").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(200, { text: "b1" }));
    await flush();
    btn("working-box", "Follow").onclick();
    oldA.resolve(resp(200, { text: "OLD_A" }));
    await flush();
    fire(2000);
    out.bPending = pending.filter(p => p.url.includes("feat%2Fb")).length;
    take("/api/log").resolve(resp(200, { text: "b2" }));
    await flush();
    rowBtn("feat/a").onclick();
    out.leak = all().includes("OLD_A");
  } else if (SCENARIO === "unpin") {
    await unlock();
    take("/api/state").resolve(resp(200, state({ items: [row()] })));
    await flush();
    find(document.getElementById("working-box"), n => n.className === "item-btn").onclick();
    btn("working-box", "Show log").onclick();
    take("/api/log").resolve(resp(200, { text: "x" }));
    await flush();
    btn("working-box", "Follow").onclick();
    take("/api/log").resolve(resp(200, { text: "y" }));
    await flush();
    const pre = find(document.getElementById("working-box"), n => n.tagName === "pre");
    out.pinnedFirst = pre.scrollTop === 1000;
    pre.scrollTop = 200;
    pre.onscroll();
    fire(2000);
    take("/api/log").resolve(resp(200, { text: "z" }));
    await flush();
    out.pinnedAfter = find(document.getElementById("working-box"), n => n.tagName === "pre").scrollTop === 1000;
  } else if (SCENARIO === "risks") {
    for (const extra of [{}, { age_seconds: null, risks: { open: 0, error: null } },
                         { age_seconds: 4, building: true, risks: { open: 2, error: null } },
                         { risks: { open: null, error: "Risk register unavailable" } }]) {
      take("/api/state").resolve(resp(200, state(extra)));
      await flush();
      out.labels = (out.labels || []).concat(text("fresh-line"));
      fire(5000);
    }
  } else if (SCENARIO === "flow") {
    document.getElementById("flow-panel").open = true;
    const snapshot = state({ flow: JSON.parse(process.argv[3]), flow_age_seconds: 4 });
    take("/api/state").resolve(resp(200, snapshot));
    await flush();
    const box = document.getElementById("flow-box");
    const headline = box.children[0];
    out.status = text("flow-status");
    out.headline = headline?.textContent;
    out.title = headline?.children[0]?.textContent;
    out.values = headline?.children[1]?.children.map(n => n.textContent);
    out.text = box.textContent;
    const coverage = find(box, n => n.tagName === "details");
    if (coverage) {
      out.coverage = coverage.textContent;
      out.coverageTitle = coverage.children[0].textContent;
      out.coverageOpen = !!coverage.open;
      out.footer = box.children.at(-1).textContent;
      coverage.open = true;
      fire(5000);
      take("flow=1").resolve(resp(200, snapshot));
      await flush();
      out.coverageStillOpen = !!find(box, n => n.tagName === "details")?.open;
    }
  } else if (SCENARIO === "sections") {
    take("/api/state").resolve(resp(200, state({
      items: [row({ key: "w", branch: "feat/w", status: "blocked", section: "waiting", waits_on: "steward",
                    waits_on_text: "needs a call", train: true }),
              row({ key: "l", branch: "feat/l", status: "idle", section: "leftover", group: "leftover",
                    has_record: false, processes: [{ label: "nvim", busy: true }] })],
      attention: [{ kind: "leftover-tmp", severity: "medium", what: "/dev/shm/x", paths: ["/dev/shm/x"] }],
      questions: [{ plan: "p.md", branch: "main", question: "which way?" }] })));
    await flush();
    out.waiting = text("waiting-box");
    out.waitingHead = text("waiting-heading");
    out.leftover = text("leftover-box");
    out.attention = text("attention-box");
  } else if (SCENARIO === "dup-questions") {
    const q = (branch) => ({ plan: "p.md", branch, question: "A or B?" });
    take("/api/state").resolve(resp(200, state({
      items: [row({ key: "m", branch: "main", status: "running", section: "waiting", waits_on: "steward",
                    waits_on_text: "asks", questions: [q("main")] }),
              row({ key: "f", branch: "feat/7-x", status: "running", section: "waiting", waits_on: "steward",
                    waits_on_text: "asks", questions: [q("feat/7-x")] })],
      questions: [q("main"), q("feat/7-x"), q("feat/8-y")] })));
    await flush();
    out.waitingHead = text("waiting-heading");
    out.waiting = text("waiting-box");
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture
def page(ui, tmp_path):
    import re
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    _out, mod, _t = ui
    script, = re.findall(r"<script[^>]*>(.*?)</script>", mod._HTML_PAGE, re.S)
    js = tmp_path / "harness.js"
    js.write_text(_HARNESS.replace("__PAGE__", script), encoding="utf-8")

    def run(scenario: str, payload=None) -> dict:
        r = subprocess.run([node, str(js), scenario, json.dumps(payload)],
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    return run


def test_page_unlock_shows_at_once(page):
    got = page("unlock")
    assert got["checking"].strip() == "checking…"
    assert got["controls"].strip() == "Token active (lock)" and got["statePending"] == 1
    assert "loading…" in got["fresh"]


def test_page_polls_one_at_a_time(page):
    assert page("poll")["calls"] == 1


def test_page_lock_drops_late_state(page):
    got = page("lock-late-state")
    assert got["leak"] is False and "Unlock" in got["controls"]


def test_page_follow_polls_pins_and_stops(page):
    got = page("follow")
    assert got["interval"] and got["lines200"] and got["pinned"]
    assert got["stopped"] and "7 s" in got["echo"]


def test_page_lock_drops_late_log(page):
    assert page("lock-late-log")["leak"] is False


def test_page_follow_stops_when_hidden(page):
    assert page("hidden")["stopped"] is True


def test_page_token_429_keeps_401_clears(page):
    """(guard) the v2.114.3 token behaviour."""
    got = page("token-429-401")
    assert got["after429"].strip() == "Token active (lock)" and "60 s" in got["echo429"]
    assert "Unlock" in got["after401"]


def test_page_sections(page):
    got = page("sections")
    assert "waits on the steward:" in got["waiting"] and "needs a call" in got["waiting"]
    assert "train" in got["waiting"] and "which way?" in got["waiting"]
    assert got["waitingHead"] == "Waiting (2)"
    assert "holds nvim" in got["leftover"]
    assert "/dev/shm/x" in got["attention"]


@pytest.mark.parametrize("kind", ["estimated", "no_deploy", "unavailable"])
def test_page_promotes_start_to_production_headline(page, kind):
    from datetime import datetime, timezone

    snapshot = _child_flow(datetime(2026, 12, 8, tzinfo=timezone.utc))
    if kind == "estimated":
        snapshot["deploy"].update(ok=2, failed=0, matched=1, why=None)
        snapshot["rows"]["start_prod"].update(
            median_h=2, p90_h=3, estimated=1, unknown=1, na=0,
            reasons={"git_time_estimate": 1, "no_matching_deploy": 1},
        )
        snapshot["rows"]["main_prod"] = {**snapshot["rows"]["start_prod"], "median_h": 1, "p90_h": 1}
        snapshot["guards"]["rework"]["why"] = "evidence_missing"
    elif kind == "unavailable":
        snapshot = {"v": 1, "days": 28, "why": "module_unavailable"}
    got = page("flow", snapshot)
    assert got["status"] == "Updated 4 s ago"
    assert got["title"] == "Start → production"
    assert got["text"].count("Start → production") == 1
    if kind == "estimated":
        assert got["values"] == ["Median 2 h", "p90 3 h"]
        assert "Estimate" in got["headline"]
    else:
        assert got["values"] == ["Median —", "p90 —"]
        reason = "No production deploy configured" if kind == "no_deploy" else "Telemetry module unavailable"
        assert reason in got["headline"]
    if kind != "unavailable":
        assert "Shadow: Tier 2 plan review skipped" in got["text"]
        assert "Shadow: review after merge" in got["text"] and "Merged heads" in got["text"]
        assert "shipped" not in got["text"]
        assert got["coverageTitle"] == "Coverage"
        assert got["coverageOpen"] is False and got["coverageStillOpen"] is True
        assert "Cohort — identified 2" in got["coverage"] and "Deploy — ok" in got["coverage"]
        assert "2026-12-08T00:00:00Z" in got["footer"] and "aaaaaaaaaaaa" in got["footer"]


def test_page_waiting_counts_each_question_once_per_branch(page):
    """Code review R3 N2: a row's question is not repeated; another branch's
    question with the same text is not hidden."""
    got = page("dup-questions")
    assert got["waitingHead"] == "Waiting (3)"
    assert "feat/8-y" in got["waiting"]


def test_page_lock_clears_every_box_and_offers_unlock(page):
    """Code review R1 #5."""
    got = page("lock-clears-all", {"v": 1, "days": 28, "why": "module_unavailable"})
    assert got["before"] == ["SCREEN_X", "Start → production", "Updated 4 s ago", "GATE_X"]
    assert got["during"] == got["leak"] == []
    assert "Unlock" in got["controlsDuring"] and "Unlock" in got["controls"]


def test_page_log_401_clears_the_token(page):
    """Code review R1 #5: a 401 from /api/log clears the token (v2.114.3 rule)."""
    assert "Unlock" in page("log-401")["controls"]


@pytest.mark.parametrize("scenario", ["follow-401", "follow-429"])
def test_page_follow_stops_on_401_and_429(page, scenario):
    got = page(scenario)
    assert got["stopped"]
    if scenario == "follow-429":
        assert "9 s" in got["echo"]


def test_page_target_switch_drops_the_old_response_and_keeps_one_poll(page):
    """Code review R1 #8: the old target's late response neither shows nor frees
    the in-flight guard of the new target."""
    got = page("switch")
    assert got["bPending"] == 1 and got["leak"] is False


def test_page_scrolling_up_unpins_the_follow(page):
    got = page("unpin")
    assert got["pinnedFirst"] and got["pinnedAfter"] is False


def test_risk_field_follows_the_slow_refresh(render, tmp_path, monkeypatch):
    from _helpers import init_repo
    from test_risks import BASE, RISK, commit, git, write

    out = render(tmp_path, {"project_name": "live", "modules": {"tower_ui": True}})
    init_repo(out, msg="init")
    mod = _load_ui(out, "tower_ui_risks")
    started, release = threading.Event(), threading.Event()
    real = mod._tower.slow_sections

    def slow(root, table):
        started.set()
        assert release.wait(10)
        return real(root, table)

    monkeypatch.setattr(mod._tower, "slow_sections", slow)
    monkeypatch.setattr(mod, "SLOW_SECTIONS_SECONDS", 0.1)
    srv, tok, th = _start_server(mod, out, host="127.0.0.1", cache_seconds=0.1)

    def state(headers=None):
        code, _, raw = _req_once(srv.bound_port, "GET", "/api/state", headers=headers)
        return json.loads(raw) if code == 200 else {}

    try:
        assert _wait(lambda: state().get("repo"))
        assert started.wait(5) and "risks" not in state()
        release.set()
        assert _wait(lambda: state().get("risks") == {"open": 0, "error": None}, timeout=30.0)
        write(out, BASE, RISK)
        commit(out)
        assert _wait(lambda: state().get("risks") == {"open": 1, "error": None}, timeout=30.0)
        oid = git(out, "rev-parse", f"HEAD:{BASE}").decode().strip()
        (out / ".git/objects" / oid[:2] / oid[2:]).unlink()
        unknown = {"open": None, "error": "Risk register unavailable"}
        assert _wait(lambda: state().get("risks") == unknown, timeout=30.0)
        assert state({"Authorization": f"Bearer {tok}"})["risks"] == unknown
        assert srv.get_state(redact_screen=True)["risks"] == unknown
        assert srv.get_state(redact_screen=False)["risks"] == unknown

        def slow_failure(*args):
            raise OSError("slow scan failed")

        monkeypatch.setattr(mod._tower, "slow_sections", slow_failure)
        # poll through the state request: the slow refresh starts on a build, and a build is
        # what a request triggers — waiting on srv._slow alone can sit idle under CI load
        assert _wait(
            lambda: state() is not None
            and any(f.get("what") == "slow sections" for f in (srv._slow or {}).get("findings", [])),
            timeout=30.0,
        )
        assert _wait(lambda: state().get("risks") == unknown, timeout=30.0)
    finally:
        release.set()
        _stop_server(srv, th)


def test_page_risk_header_reports_loading_count_and_unknown(page):
    assert page("risks")["labels"] == [
        "as of 1 s ago · Risks loading",
        "Open risks: 0",
        "as of 4 s ago · loading… · Open risks: 2",
        "as of 1 s ago · Risks unknown",
    ]
