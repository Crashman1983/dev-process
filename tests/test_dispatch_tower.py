"""v2.135 U3.1 lease and U3.2 cold start (AC-10), through the CLI and the autopilot tick.
Synthetic fixtures only; a controller turn is a fake `TURN_RUNNER`."""
import json
import threading
import time

import pytest

from test_dispatch import _load_dispatch, _repo


@pytest.fixture
def tower(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "t", "modules": {}})
    _repo(out)
    d = _load_dispatch(out)

    def arm(block):
        pol = out / "docs/process/model-policy.json"
        data = json.loads(pol.read_text())
        data["autopilot"] = block
        pol.write_text(json.dumps(data))
    return d, out, arm


def _cli(d, out, *args):
    try:
        return d.main(["--root", str(out), *args])
    except SystemExit as exc:  # an unknown subcommand on an older release
        return exc.code


def _lease(d, out, gen, channel="ctl"):
    return _cli(d, out, "lease", "--harness", "claude", "--session", "s1", "--channel", channel,
                "--generation", str(gen))


def test_lease_cas_refuses_a_stale_generation(tower):
    d, out, arm = tower
    arm({"lease": True})
    assert _lease(d, out, 0) == 0
    assert _lease(d, out, 0) == 2  # stale: someone holds generation 1
    assert _lease(d, out, 1) == 0


def test_a_stale_delivery_is_reoffered_with_the_same_id_and_acked_by_generation(tower, monkeypatch):
    d, out, arm = tower
    arm({"lease": True})
    sent = []
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: sent.append((channel, hold["id"])) or True)
    hid = d.deliver_hold(out, "repo:x", "fixture", "why", stamp=1, source="test")
    assert sent == []  # no lease, no policy channel: the board
    assert _lease(d, out, 0) == 0
    assert d.deliver_hold(out, "repo:x", "fixture", "why", stamp=1, source="test") == hid
    assert sent == [("ctl", hid)]  # re-offered to the current holder, same id
    assert d.deliver_hold(out, "repo:x", "fixture", "why", stamp=1, source="test") == hid
    assert sent == [("ctl", hid)]  # delivered under this generation: deduplicated
    assert _cli(d, out, "ack", hid, "2") == 2 and _cli(d, out, "ack", hid, "1") == 0
    assert _lease(d, out, 1) == 0  # handover: an acknowledged item does not move
    d.deliver_hold(out, "repo:x", "fixture", "why", stamp=1, source="test")
    assert sent == [("ctl", hid)]


def test_lease_off_keeps_the_policy_channel_lookup(tower, monkeypatch):
    d, out, _arm = tower
    sent = []
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: sent.append(channel) or True)
    d.deliver_hold(out, "repo:x", "fixture", "why", stamp=1, source="test")
    [hold] = d.open_holds(out)
    assert sent == [] and hold["delivery"]["via"] == "board" and "generation" not in hold["delivery"]


def test_cold_start_names_waiting_holds_without_a_live_lease(tower, monkeypatch):
    d, out, arm = tower
    arm({"cold_start": True, "lease": True})
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    waiting = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    d.deliver_hold(out, "record:b", "owner-veto", "owner's", stamp=1, source="owner")
    d.autopilot(out)
    cold = [h["detail"]["holds"] for h in d.open_holds(out) if h["reason"] == "cold-start-eligible"]
    assert cold == [[waiting]]  # owner questions keep their own route
    assert _lease(d, out, 0) == 0
    d.autopilot(out)
    assert not [h for h in d.open_holds(out) if h["reason"] == "cold-start-eligible"]


# --- B2 code review round 1 --------------------------------------------------------------------

def test_the_delivery_payload_carries_the_generation(tower, monkeypatch):
    """R1-11: the recipient learns the generation it acknowledges with from the delivery itself."""
    d, out, arm = tower
    arm({"lease": True})
    sent = []
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: sent.append(hold) or True)
    assert _lease(d, out, 0) == 0
    d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    assert [h.get("generation") for h in sent] == [1]


def test_a_handover_reoffers_the_unacknowledged_holds(tower, monkeypatch):
    """R1-11: a new holder receives every open un-acked hold at the handover itself."""
    d, out, arm = tower
    arm({"lease": True})
    sent = []
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: sent.append((channel, hold["id"])) or True)
    assert _lease(d, out, 0) == 0
    hid = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    acked = d.deliver_hold(out, "repo:y", "launch-refused", "why", stamp=2, source="test")
    assert _cli(d, out, "ack", acked, "1") == 0
    assert _cli(d, out, "lease", "--harness", "codex", "--session", "s2", "--channel", "ctl2",
                "--generation", "1") == 0
    assert ("ctl2", hid) in sent and ("ctl2", acked) not in sent


def test_ack_reads_the_generation_under_the_lease_lock(tower):
    """R1-11: an ack is judged and written under `controller.lock`, so a handover cannot slip in
    between its generation check and its write."""
    d, out, arm = tower
    arm({"lease": True})
    assert _lease(d, out, 0) == 0
    hid = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    _path, lock = d._lease_paths(out)
    done = []
    with d._FileLock(lock):
        t = threading.Thread(target=lambda: done.append(_cli(d, out, "ack", hid, "1")))
        t.start()
        t.join(1.5)
        waited = t.is_alive()
    t.join(30)
    assert waited and done == [0]


def _turn_runner(monkeypatch, d, session="sess-1"):
    calls = []

    def run(_root, hold, generation, launch_id):
        calls.append((hold["id"], generation, launch_id))
        return session
    monkeypatch.setattr(d, "TURN_RUNNER", run, raising=False)
    return calls


def _age_ack(d, out, hid, hours):
    path = d._holds_path(out)
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
    for row in rows:
        if row.get("kind") == "ack" and row.get("id") == hid:
            row["at"] -= int(hours * 3600)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _expire_lease(d, out):
    path, _lock = d._lease_paths(out)
    data = json.loads(path.read_text())
    data["expiry"] = int(time.time()) - 1
    path.write_text(json.dumps(data))


def test_cold_start_claims_one_turn_per_question(tower, monkeypatch):
    """R1-10 (AC-10): the turn is claimed before it spawns; a second tick spawns nothing."""
    d, out, arm = tower
    arm({"cold_start": True, "lease": True})
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    calls = _turn_runner(monkeypatch, d)
    hid = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    d.autopilot(out)
    d.autopilot(out)
    assert [c[0] for c in calls] == [hid]
    turns = d._turns(d._hold_rows(out))
    assert turns[hid]["session"] == "sess-1" and turns[hid]["launch_id"] == calls[0][2]


def test_cold_start_a_claim_without_evidence_holds(tower, monkeypatch):
    d, out, arm = tower
    arm({"cold_start": True, "lease": True})
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    calls = _turn_runner(monkeypatch, d, session=None)
    hid = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    d.autopilot(out)
    d.autopilot(out)
    assert len(calls) == 1
    assert [h["detail"]["question"] for h in d.open_holds(out) if h["reason"] == "turn-unconfirmed"] == [hid]


def test_cold_start_an_acknowledged_question_is_eligible_after_dwell(tower, monkeypatch):
    d, out, arm = tower
    arm({"cold_start": True, "lease": True})
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    calls = _turn_runner(monkeypatch, d)
    assert _lease(d, out, 0) == 0
    hid = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    assert _cli(d, out, "ack", hid, "1") == 0
    _expire_lease(d, out)
    d.autopilot(out)
    assert calls == []  # acknowledged: the dwell limit first
    _age_ack(d, out, hid, 3)
    d.autopilot(out)
    assert [c[0] for c in calls] == [hid]


def test_cold_start_owner_questions_never_qualify(tower, monkeypatch):
    """Ownership, not the hold's source: an owner wait written by the dwell watch is the owner's."""
    d, out, arm = tower
    arm({"cold_start": True, "lease": True})
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    calls = _turn_runner(monkeypatch, d)
    d.deliver_hold(out, "record:b", "owner-wait", "owner's", stamp=1, source="dwell")
    d.deliver_hold(out, "record:c", "owner-veto", "owner's", stamp=1, source="chain")
    d.deliver_hold(out, "record:e", "some-new-reason", "?", stamp=1, source="chain")  # unknown: the owner's
    d.autopilot(out)
    assert calls == []


def test_escalation_under_a_renewed_live_lease_holds(tower, monkeypatch):
    """R4-10: the holder keeps renewing its lease and leaves an acknowledged question unanswered
    past the limit — it is held on the board, never escalated to a turn over the live holder."""
    d, out, arm = tower
    arm({"cold_start": True, "lease": True})
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    calls = _turn_runner(monkeypatch, d)
    assert _lease(d, out, 0) == 0
    hid = d.deliver_hold(out, "repo:x", "launch-refused", "why", stamp=1, source="test")
    assert _cli(d, out, "ack", hid, "1") == 0
    _age_ack(d, out, hid, 3)
    assert _lease(d, out, 1) == 0  # renewed
    d.autopilot(out)
    assert calls == []
    assert [h["detail"]["question"] for h in d.open_holds(out) if h["reason"] == "acknowledged-unanswered"] == [hid]
