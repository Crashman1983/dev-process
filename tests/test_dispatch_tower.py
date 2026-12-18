"""v2.135 U3.1 lease and U3.2 cold start (AC-10), through the CLI and the autopilot tick.
Synthetic fixtures only. Cold start is hold-only in this release: no controller turn spawns."""
import json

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
    waiting = d.deliver_hold(out, "repo:x", "fixture", "why", stamp=1, source="test")
    d.deliver_hold(out, "record:b", "owner-veto", "owner's", stamp=1, source="owner")
    d.autopilot(out)
    cold = [h["detail"]["holds"] for h in d.open_holds(out) if h["reason"] == "cold-start-eligible"]
    assert cold == [[waiting]]  # owner questions keep their own route
    assert _lease(d, out, 0) == 0
    d.autopilot(out)
    assert not [h for h in d.open_holds(out) if h["reason"] == "cold-start-eligible"]
