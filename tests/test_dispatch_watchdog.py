"""U4.1 dwell limits (`autopilot.dwell`): hold only, never on an owner wait, once per stale
state, and a restart does not reset the clock (AC-8). Synthetic fixtures only."""
import json
import subprocess
import time

import pytest

from test_dispatch_chain_table import _chain_setup


@pytest.fixture
def dwell_case(render_ro, tmp_path, monkeypatch):
    case = _chain_setup(render_ro, tmp_path, monkeypatch)
    d = case[0]
    monkeypatch.setattr(d, "watch_prompts", lambda *_a, **_kw: [])
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_kw: None)
    monkeypatch.setattr(d, "open_owner_veto", lambda *_a: False)
    flags = {"dwell": True}
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: flags, raising=False)
    return (*case, flags)


def _holds(d, root, reason=None):
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
    return [r for r in rows if r.get("kind") == "hold" and (reason is None or r["reason"] == reason)]


def _stale_started(rec, rep, reports, hours=5):
    then = int(time.time()) - hours * 3600
    rec.update(phase="execute", started=then)
    rep.update(state="started", epoch=then)
    reports[:] = [dict(rep)]


def test_dwell_fires_once_on_a_stale_started_and_a_restart_keeps_the_clock(dwell_case):
    d, root, rec, rep, _records, reports, events, _flags = dwell_case
    _stale_started(rec, rep, reports)
    d.autopilot(root)
    d.autopilot(root)
    held = _holds(d, root, "dwell")
    assert len(held) == 1 and held[0]["scope"] == "record:work"
    assert held[0]["detail"]["state"] == "started" and held[0]["detail"]["limit_hours"] == 4
    # the session restarts on the same head and reports `started` again: same clock, same hold
    now = int(time.time())
    rec.update(started=now)
    reports.append({**rep, "epoch": now})
    d.autopilot(root)
    assert len(_holds(d, root, "dwell")) == 1
    assert events == [("drain",)] * 3  # hold only: nothing stopped, nothing queued


def test_dwell_under_the_limit_and_flag_off_do_nothing(dwell_case):
    d, root, rec, rep, _records, reports, _events, flags = dwell_case
    _stale_started(rec, rep, reports, hours=9)
    flags["dwell"] = False
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    assert not (d.common_dir(root) / d.DISPATCH_DIR / "queue" / "dwell.json").exists()
    flags["dwell"] = True
    _stale_started(rec, rep, reports, hours=3)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []


@pytest.mark.parametrize("wait", ["question", "veto"])
def test_dwell_never_fires_on_an_owner_wait(dwell_case, monkeypatch, wait):
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    then = int(time.time()) - 30 * 3600
    rec.update(phase="plan", started=then, worktree=str(root))
    rep.update(state="blocked", epoch=then, blocked_class="decision" if wait == "question" else "red")
    reports[:] = [rep]
    if wait == "veto":
        monkeypatch.setattr(d, "open_owner_veto", lambda *_a: True)
    d.autopilot(root)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    waits = _holds(d, root, "owner-wait")
    assert len(waits) == 1 and waits[0]["source"] == "dwell"


def test_dwell_clocks_a_record_without_report_and_a_pending_queue_entry(dwell_case, monkeypatch):
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    rec.update(phase="plan", started=int(time.time()) - 5 * 3600)
    reports.clear()
    old = int(time.time()) - 3 * 3600
    d._queue_save(root, [{"intent": {"id": "i1", "at": old, "state": "pending", "start": {
        "issue": 43, "phase": "plan", "tier": None, "refs": [],
        **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
        **{k: None for k in ("branch", "title", "harness", "cls", "track", "over_wip", "brief",
                             "umbrella", "part")}}}}])
    d.autopilot(root)
    scopes = {h["scope"]: h["detail"] for h in _holds(d, root, "dwell")}
    assert set(scopes) == {"record:work", "queue:i1"}
    assert scopes["record:work"]["state"] == "no-report"


def test_dwell_a_new_head_starts_its_own_clock(dwell_case):
    """A commit after a long `started` does not inherit the old clock: no hold on the new head,
    and a restart on it keeps that (no) clock."""
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                    "-m", "new head"], cwd=root, check=True)
    subprocess.run(["git", "branch", "-q", "work"], cwd=root, check=True)
    _stale_started(rec, rep, reports)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    rec.update(started=int(time.time()))
    reports.append({**rep, "epoch": int(time.time())})
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []


def test_a_failed_channel_stays_on_the_board_and_is_retried(dwell_case, monkeypatch):
    """Delivery: a configured channel without a working transport leaves the hold on the
    board with one delivery row; a retry adds a row only when it succeeds."""
    d, root, *_ = dwell_case
    monkeypatch.setattr(d, "load_policy", lambda *_a, **_kw: {"decision_channel": "SendMessage to 'steward'"})
    sent = []
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: sent.append(hold["id"]) and False)
    hid = d.deliver_hold(root, "repo:test", "probe", "x", stamp=1)
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    rows = path.read_text().splitlines()
    d.deliver_hold(root, "repo:test", "probe", "x", stamp=1)
    assert path.read_text().splitlines() == rows and len(sent) == 2
    [held] = [h for h in d.open_holds(root) if h["id"] == hid]
    assert held["delivery"]["via"] == "board" and held["delivery"]["ok"] is False
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: True)
    d.deliver_hold(root, "repo:test", "probe", "x", stamp=1)
    assert len(path.read_text().splitlines()) == len(rows) + 1
    [held] = [h for h in d.open_holds(root) if h["id"] == hid]
    assert held["delivery"]["via"] == "channel" and held["delivery"]["ok"] is True
