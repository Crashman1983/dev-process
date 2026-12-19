# ruff: noqa: F811  (each test takes the imported `world` fixture as its argument)
"""v2.135 B2b (U1.4, from spike S5): repair rows on B2's handoff seam — I1/I2 through the real
entry points (`chain`, `drain`, `dispatch stop`, the train).

Minimal form: the `train.dropped` row (red, preboard-red) and the rebuild route repair; every
other trigger holds on the board. The B2 `world` (real records, queue and `start`, a fake worker
that appends one line per launch) runs each case base and armed: base must stay the base. The
store paths are spelled out here, so a base without the stores fails on its assertions."""
import json
import os
import signal
import subprocess
import time

import pytest

from test_dispatch import _fake_command, _git, _load_dispatch, _repo
from test_dispatch_handoff_invariants import Kill, _queued, world  # noqa: F401  (the B2 fixture)

TIP = "b" * 40


def _executes(w) -> int:
    return sum(1 for ln in w.lines() if ln.startswith("execute b5 "))


def _offers_path(w):
    return w.d._queue_dir(w.out) / "offers.jsonl"


def _offers(w):
    path = _offers_path(w)
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


def _kinds(w):
    return [r["kind"] for r in _offers(w)]


def _common(out):
    common = subprocess.run(["git", "-C", str(out), "rev-parse", "--git-common-dir"], capture_output=True,
                            text=True, check=True).stdout.strip()
    return out / common


def _to_review_pass(w, *, tick=True, tip=TIP):
    """execute.pushed → review launched → review-pass on the comparison (unarmed train) route."""
    w.tick()
    assert w.reviews() == 1
    w.kill_workers()
    w.d._report.write_report(w.out, "review-pass", issue=5, note="", worker="b5")
    w.mp.setattr(w.d, "_attested_origin_tip", lambda *_a, **_k: tip)
    w.mp.setattr(w.d, "_train_offer_hold", lambda *_a, **_k: None)
    w.mp.setattr(w.d, "_tip_passed", lambda *_a, **_k: False)
    w.mp.setattr(w.d, "_same_chain_session", lambda *_a, **_k: True)
    if tick:
        w.tick()


def _drop(w, oid=TIP, cause="red", signature=None, branch="b5"):
    """The train's receipt, written as the train writes it (one fsynced JSON line)."""
    row = {"kind": "drop", "receipt": os.urandom(16).hex(), "branch": branch, "oid": oid, "cause": cause,
           "round": "r1", "ts": time.time(), **({"signature": signature} if signature else {})}
    with open(_common(w.out) / "process-drops.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def _wrap_append(w, kind, *, after=True):
    """Kill right after (or before) the offers row of this kind is written."""
    real = w.d._offer_append
    fired = []

    def wrapper(root, row):
        if not fired and row["kind"] == kind:
            fired.append(1)
            if not after:
                raise Kill(kind)
            real(root, row)
            raise Kill(kind)
        return real(root, row)
    w.mp.setattr(w.d, "_offer_append", wrapper)
    return fired


def _armed_only(w):
    if not w.armed:
        pytest.skip("armed write sequence")


# --- the offer lifecycle through handoff_step ------------------------------------------------

def test_review_pass_stages_then_opens_the_offer(world):
    w = world
    _to_review_pass(w)
    assert not w.d.records(w.out)  # both: the source is retired
    if w.armed:
        assert _kinds(w) == ["offered", "open"]
        assert _offers(w)[0]["oid"] == TIP and _offers(w)[0]["branch"] == "b5"
    else:
        assert _offers(w) == []


def test_red_drop_of_an_open_offer_repairs_once(world):
    """AC-4 path: review-pass → offered → record retired → drop → train-fix [R]."""
    w = world
    _to_review_pass(w)
    _drop(w)
    w.tick()
    w.tick()
    if w.armed:
        assert _executes(w) == 2  # the first execute (fixture) and one train-fix
        assert [k for k in _kinds(w) if k in ("consumed", "disposed")] == ["consumed", "disposed"]
    else:
        assert _executes(w) == 1


def test_i1_kill_after_offered_then_stop_then_drop_launches_nothing(world):
    """B1 finding 1: staged offer, source still there; the stop closes the staged offer."""
    w = world
    _armed_only(w)
    _to_review_pass(w, tick=False)
    _wrap_append(w, "offered")
    with pytest.raises(Kill):
        w.tick()
    assert w.d.records(w.out)  # killed before the commit: the source stands
    assert w.owner_stop() == 0
    assert _kinds(w) == ["offered", "stopped"]
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and _queued(w) == [] and w.holds("drop-stopped")


def test_i1_kill_after_offered_disarm_stop_rearm_drop(world):
    """The offers analogue of B1 finding 2: a disarmed stop still closes a staged offer."""
    w = world
    _armed_only(w)
    _to_review_pass(w, tick=False)
    _wrap_append(w, "offered")
    with pytest.raises(Kill):
        w.tick()
    w.set_autopilot({})
    assert w.owner_stop() == 0
    w.set_autopilot({"repair": True})
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and w.holds("drop-stopped")


def test_i1_stop_after_open_then_drop_launches_nothing(world):
    w = world
    _to_review_pass(w)
    rc = w.owner_stop()
    _drop(w)
    w.tick()
    assert _executes(w) == 1
    if w.armed:
        assert rc == 0 and _kinds(w)[-2:] == ["stopped", "disposed"] and w.holds("drop-stopped")
    else:
        assert rc == 2  # base: nothing to stop


def test_i1_open_offer_disarm_stop_rearm_drop(world):
    """The routing case: the offer is open (source retired), the flag is off at the stop."""
    w = world
    _armed_only(w)
    _to_review_pass(w)
    assert _kinds(w) == ["offered", "open"]
    w.set_autopilot({})
    assert w.owner_stop() == 0
    w.set_autopilot({"repair": True})
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and w.holds("drop-stopped")


def test_i1_stop_after_consumption_before_drain(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _drop(w)
    real = w.d.drain
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    assert len(_queued(w)) == 1
    assert w.owner_stop() == 0
    w.mp.setattr(w.d, "drain", real)
    w.tick()
    assert _executes(w) == 1 and _queued(w) == []


def test_i1_veto_after_consumption_before_drain(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _drop(w)
    real = w.d.drain
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    assert len(_queued(w)) == 1
    w.mp.setattr(w.d, "drain", real)
    oq = w.d._owner_questions()
    w.mp.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState("plan", (), False, True))
    w.tick()
    assert _executes(w) == 1 and w.holds("owner-veto")


def test_kill_between_retirement_and_open_holds(world):
    w = world
    _armed_only(w)
    _to_review_pass(w, tick=False)
    _wrap_append(w, "open", after=False)
    with pytest.raises(Kill):
        w.tick()
    assert not w.d.records(w.out) and _kinds(w) == ["offered"]
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and w.holds("offer-unconfirmed")


def test_kill_after_offered_then_plain_tick_redoes_the_handoff_once(world):
    w = world
    _armed_only(w)
    _to_review_pass(w, tick=False)
    _wrap_append(w, "offered")
    with pytest.raises(Kill):
        w.tick()
    w.tick()
    assert _kinds(w) == ["offered", "open"] and not w.d.records(w.out)
    _drop(w)
    w.tick()
    w.tick()
    assert _executes(w) == 2


def test_a_refused_retirement_leaves_the_offer_staged_and_the_next_tick_opens_it(world):
    """A transient `_stop` refusal closes nothing for good: the offer stays `offered`, the
    source stands, a drop meanwhile waits, the next tick opens the same offer."""
    w = world
    _armed_only(w)
    _to_review_pass(w, tick=False)
    real = w.d._stop
    calls = []

    def refuse_once(*a, **k):
        if not calls:
            calls.append(1)
            return 1
        return real(*a, **k)
    w.mp.setattr(w.d, "_stop", refuse_once)
    w.tick()
    assert _kinds(w) == ["offered"] and w.d.records(w.out)
    _drop(w)
    w.mp.setattr(w.d, "repair_train_drops", lambda *_a, **_k: None)
    w.tick()
    assert _kinds(w) == ["offered", "open"] and not w.d.records(w.out)


# --- I2: repeated consumption gives one train-fix; a stopped offer never repairs ------------

def test_i2_kill_after_consumed_before_entry_holds(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _drop(w)
    _wrap_append(w, "consumed")
    with pytest.raises(Kill):
        w.tick()
    w.tick()
    w.tick()
    assert _executes(w) == 1 and w.holds("repair-unknown")


def test_i2_kill_after_entry_before_disposed_one_launch(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _drop(w)
    _wrap_append(w, "disposed", after=False)
    with pytest.raises(Kill):
        w.tick()
    w.tick()
    w.tick()
    assert _executes(w) == 2 and not w.holds("repair-unknown")


def test_i2_entry_launched_and_retired_before_the_repeat(world):
    """The hard interleaving: kill after the entry, a drain launches it, the train-fix ends and its
    record goes — the repeat finds neither entry nor record. Consumed-first: hold, never again."""
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _drop(w)
    _wrap_append(w, "disposed", after=False)
    with pytest.raises(Kill):
        w.tick()
    w.d.drain(w.out, True)
    assert _executes(w) == 2
    w.kill_workers()
    assert w.d.stop(w.out, "b5", force=True) == 0
    w.tick()
    w.tick()
    assert _executes(w) == 2 and w.holds("repair-unknown")


def test_i2_two_receipts_for_one_offer_one_repair(world):
    w = world
    _to_review_pass(w)
    _drop(w)
    _drop(w)
    w.tick()
    w.tick()
    assert _executes(w) == (2 if w.armed else 1)


@pytest.mark.parametrize("cause, hold", [("conflict", "drop-conflict"), ("env", None), ("unattributed", None)])
def test_other_causes_never_repair(world, cause, hold):
    """Conflict → rebase is not in the minimal form: it holds. No-blame causes ride the next train."""
    w = world
    _to_review_pass(w)
    _drop(w, cause=cause)
    w.tick()
    assert _executes(w) == 1
    if w.armed:
        assert bool(w.holds(hold)) if hold else not [h for h in w.holds() if h["source"] == "repair"]


# --- repair limits (per work item, per signature) -------------------------------------------

def _seed_offer(w, oid, *, consumed_sig=None):
    """An open offer of b5 at `oid` (optionally consumed once with signature `consumed_sig`)."""
    o = w.d.offer_id("b5", oid)
    w.d._offer_append(w.out, {"kind": "offered", "offer_id": o, "branch": "b5", "oid": oid, "issue": 5,
                              "tier": 2, "source": {"started": 1, "phase": "review"}})
    w.d._offer_append(w.out, {"kind": "open", "offer_id": o})
    if consumed_sig:
        w.d._offer_append(w.out, {"kind": "consumed", "offer_id": o, "receipt": "r-" + oid[:6],
                                  "launch_id": w.d._train_fix_launch_id(o), "branch": "b5",
                                  "signature": consumed_sig})


def _fixes(w):
    """The queued train-fix entries (the fixture's own review successor aside)."""
    return [e for e in _queued(w) if e.get("fix")]


def _sig(w, cause, files):
    return w.d._repair_signature({"cause": cause, "signature": files})


def test_the_same_signature_holds_early(world):
    w = world
    _armed_only(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    _seed_offer(w, "1" * 40, consumed_sig=_sig(w, "red", ["tests/test_a.py"]))
    _seed_offer(w, "2" * 40)
    time.sleep(0.05)
    _drop(w, oid="2" * 40, signature=["tests/test_a.py"])
    w.tick()
    assert _fixes(w) == [] and w.holds("repair-repeat")
    assert "consumed" not in _kinds(w)[-2:]


def test_an_unknown_signature_is_one_signature(world):
    w = world
    _armed_only(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    _seed_offer(w, "1" * 40, consumed_sig=_sig(w, "red", None))
    _seed_offer(w, "2" * 40)
    time.sleep(0.05)
    _drop(w, oid="2" * 40)
    w.tick()
    assert _fixes(w) == [] and w.holds("repair-repeat")


@pytest.mark.parametrize("limit, repairs", [(None, False), (4, True)])
def test_max_attempts_bounds_changing_signatures(world, limit, repairs):
    """Three train-fixes with three signatures already: the default limit (3) holds the fourth;
    `autopilot.repair_max_attempts` raises it [R]."""
    w = world
    _armed_only(w)
    if limit:
        w.set_autopilot({"repair": True, "repair_max_attempts": limit})
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    for n in "123":
        _seed_offer(w, n * 40, consumed_sig=_sig(w, "red", [f"tests/test_{n}.py"]))
    _seed_offer(w, "4" * 40)
    time.sleep(0.05)
    _drop(w, oid="4" * 40, signature=["tests/test_4.py"])
    w.tick()
    if repairs:
        assert len(_fixes(w)) == 1 and not w.holds("repair-limit")
    else:
        assert _fixes(w) == [] and w.holds("repair-limit")


def test_without_the_flag_no_receipt_is_consumed(world):
    """Flags off: a receipt (left by an earlier armed run) queues nothing, writes nothing [P]."""
    w = world
    if w.armed:
        w.set_autopilot({})
    _to_review_pass(w)
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and _queued(w) == [] and _offers(w) == []


def test_the_policy_validates_repair_max_attempts(world):
    w = world
    _armed_only(w)
    for bad in (0, -1, True, "3", 2.5):
        with pytest.raises(SystemExit, match="repair_max_attempts"):
            w.d._check_autopilot({"repair": True, "repair_max_attempts": bad}, "policy")
    w.d._check_autopilot({"repair": True, "repair_max_attempts": 5}, "policy")


# --- holds instead of repairs -----------------------------------------------------------------

def test_a_drop_at_a_moved_tip_holds(world):
    w = world
    _to_review_pass(w)
    _drop(w, oid="c" * 40)
    w.tick()
    assert _executes(w) == 1
    if w.armed:
        assert w.holds("drop-unmatched")


def test_a_receipt_older_than_its_offer_holds(world):
    w = world
    _armed_only(w)
    _drop(w)
    time.sleep(0.05)
    w.mp.setattr(w.d, "repair_train_drops", lambda *_a, **_k: None)
    _to_review_pass(w)
    w.mp.undo()
    w.mp.setattr(w.d, "_same_chain_session", lambda *_a, **_k: True)
    w.tick()
    assert _executes(w) == 1 and w.holds("drop-before-offer")


def test_a_re_offer_at_a_closed_tip_holds_visibly(world):
    """One offer per (branch, OID): a second review pass at a stopped offer's tip holds
    `offer-closed`, once, and the session stands."""
    w = world
    _to_review_pass(w)
    w.owner_stop()
    assert w.d.start(w.out, issue=5, phase="review", tier=2, branch="b5", title=None, dry_run=False) == 0
    w.kill_workers()
    w.d._report.write_report(w.out, "review-pass", issue=5, note="", worker="b5")
    w.tick()
    w.tick()
    if w.armed:
        assert w.d.records(w.out) and len(w.holds("offer-closed")) == 1
        assert _kinds(w).count("offered") == 1
    else:
        assert not w.d.records(w.out)


def test_the_retained_armed_route_offers_nothing_and_holds(world):
    """The armed train keeps the session as its evidence: no offer row, no receipt route, a
    visible `train-retained` hold."""
    w = world
    _to_review_pass(w, tick=False)
    w.mp.setattr(w.d, "_train_offer_hold", lambda *_a, **_k: w.d._TrainOffered("boarded: train r1"))
    w.tick()
    w.tick()
    assert w.d.records(w.out) and _offers(w) == []
    assert len(w.holds("train-retained")) == (1 if w.armed else 0)


def test_an_unreadable_drop_store_holds_and_closes_on_a_clean_read(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    path = _common(w.out) / "process-drops.jsonl"
    path.write_text('{"kind": "drop", "receipt"')  # a torn tail: the train was writing
    w.tick()
    assert w.holds("drops-unreadable") and _executes(w) == 1
    path.write_text("")
    _drop(w)
    w.tick()
    w.tick()
    assert not w.holds("drops-unreadable") and _executes(w) == 2


def test_an_unreadable_offer_store_holds_and_the_stop_refuses(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _offers_path(w).write_text(_offers_path(w).read_text() + "not json\n")
    _drop(w)
    w.tick()
    assert w.holds("offers-unreadable") and _executes(w) == 1
    assert w.owner_stop() != 0  # it may hold an open offer: the stop says so instead of guessing


def test_a_repeated_tick_adds_no_hold(world):
    w = world
    _armed_only(w)
    _to_review_pass(w)
    _drop(w, cause="conflict")
    w.tick()
    n = len(w.d._hold_rows(w.out))
    w.tick()
    w.tick()
    assert len(w.d._hold_rows(w.out)) == n


def _autopilot_tick(w):
    try:
        return w.d.autopilot(w.out)
    finally:
        time.sleep(1.0)


def test_a_repair_hold_outlives_the_autopilot_tick_that_raised_it(world):
    """The receipt is disposed with its hold: the full tick (which closes holds whose subject is
    gone) must not close it at once. Nothing runs on the branch: it stands until work does."""
    w = world
    _armed_only(w)
    _to_review_pass(w)
    w.owner_stop()
    _drop(w)
    _autopilot_tick(w)
    _autopilot_tick(w)
    assert len(w.holds("drop-stopped")) == 1 and _executes(w) == 1


def test_a_repair_hold_on_a_live_session_stands_while_it_runs(world):
    """A drop at a moved tip while a session of the branch runs: the hold binds that session and
    stays open over full ticks; it closes when the session ends."""
    w = world
    _armed_only(w)
    _to_review_pass(w)
    assert w.d.start(w.out, issue=5, phase="execute", tier=2, branch="b5", title=None, dry_run=False) == 0
    # the tick's chain step judges nothing here (the new session has no report of its own yet):
    # only the consumer runs, then the full tick's own hold closing
    w.mp.setattr(w.d, "_run_chain_unlocked", lambda root, **_k: (w.d.repair_train_drops(root), 0)[1])
    _drop(w, oid="c" * 40)
    _autopilot_tick(w)
    _autopilot_tick(w)
    assert len(w.holds("drop-unmatched")) == 1
    w.kill_workers()
    assert w.d.stop(w.out, "b5", force=True) == 0
    _autopilot_tick(w)
    assert not w.holds("drop-unmatched")


@pytest.fixture
def armed_world(render, tmp_path, monkeypatch):
    """The B2 world, armed only: one identity per case for the plan's AC proofs."""
    from test_dispatch_handoff_invariants import World
    out = render(tmp_path / "repo", {"project_name": "h", "modules": {}})
    _repo(out)
    launches = tmp_path / "launches"
    _fake_command(out, f'echo "$PROCESS_PHASE $PROCESS_WORKER $$" >> {launches}\nexec sleep 30\n')
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["autopilot"] = {"repair": True}
    pol.write_text(json.dumps(data))
    d = _load_dispatch(out)
    assert d.start(out, issue=5, phase="execute", tier=2, branch="b5", title=None, dry_run=False) == 0
    d._report.write_report(out, "pushed", issue=5, note="", worker="b5")
    for name, value in (("work_complete_on_origin", True), ("new_code_on_origin", True),
                        ("_tip_on_origin", "a" * 40), ("rebuild_needs_plan_review", []),
                        ("review_conflict", None)):
        monkeypatch.setattr(d, name, lambda *_a, _v=value, **_k: _v)
    w = World(d, out, launches, True, pytest.MonkeyPatch())
    yield w
    w.mp.undo()
    w.kill_workers()


def test_ac4_offered_passenger_drop_repairs(armed_world):
    """AC-4: review-pass → offered → record retired → red drop → exactly one train-fix [R]."""
    w = armed_world
    _to_review_pass(w)
    assert _kinds(w) == ["offered", "open"] and not w.d.records(w.out)
    _drop(w)
    w.tick()
    w.tick()
    assert _executes(w) == 2 and _kinds(w)[-2:] == ["consumed", "disposed"]


def test_ac4_the_explicit_stop_variant_does_not_repair(armed_world):
    w = armed_world
    _to_review_pass(w)
    assert w.owner_stop() == 0
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and w.holds("drop-stopped")


def test_ac4_repair_allowance_bounds_changing_signatures(armed_world):
    """Three train-fixes with three signatures: the default limit holds the fourth [R]."""
    w = armed_world
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    for n in "123":
        _seed_offer(w, n * 40, consumed_sig=_sig(w, "red", [f"tests/test_{n}.py"]))
    _seed_offer(w, "4" * 40)
    time.sleep(0.05)
    _drop(w, oid="4" * 40, signature=["tests/test_4.py"])
    w.tick()
    assert _fixes(w) == [] and w.holds("repair-limit")


def test_ac4_the_same_signature_holds_early(armed_world):
    w = armed_world
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    _seed_offer(w, "1" * 40, consumed_sig=_sig(w, "red", ["tests/test_a.py"]))
    _seed_offer(w, "2" * 40)
    time.sleep(0.05)
    _drop(w, oid="2" * 40, signature=["tests/test_a.py"])
    w.tick()
    assert _fixes(w) == [] and w.holds("repair-repeat")


# --- the train writes the receipts ------------------------------------------------------------

def test_preboard_drop_matches_by_branch_and_oid(world):
    w = world
    _to_review_pass(w)
    _drop(w, cause="preboard-red")
    w.tick()
    assert _executes(w) == (2 if w.armed else 1)


def test_the_train_writes_receipts_only_armed(world):
    from test_train import _load_train
    w = world
    train = _load_train(w.out)
    train._drop_receipt(w.out, "b5", TIP, "red", "r1", ["tests/test_a.py"])
    path = _common(w.out) / "process-drops.jsonl"
    assert path.exists() == w.armed
    if w.armed:
        row = json.loads(path.read_text())
        assert (row["branch"], row["oid"], row["cause"], row["signature"]) == ("b5", TIP, "red", ["tests/test_a.py"])


def _arm(out):
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["autopilot"] = {"repair": True}
    pol.write_text(json.dumps(data))
    subprocess.run(["git", "-C", str(out), "commit", "-qam", "arm repair"], check=True)


def _receipts(out):
    path = _common(out) / "process-drops.jsonl"
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize("armed", [False, True])
def test_the_real_train_writes_red_and_conflict_receipts_with_the_boarded_sha(render, tmp_path, armed):
    from test_train import _branch, _load_train, _run_in_process, _with_origin
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    if armed:
        _arm(out)
    _with_origin(out, tmp_path)
    _branch(out, "alpha", {"src/BROKEN": "x\n"})
    _branch(out, "beta", {"src/b.py": "b\n"})
    _branch(out, "gamma", {"src/b.py": "conflicts with beta\n"})
    train = _load_train(out)
    suite = "test ! -e src/BROKEN"
    _run_in_process(train, out, push=True, suite=suite, retry=suite)
    got = {(r["branch"], r["cause"], r["oid"]) for r in _receipts(out)}
    if armed:
        tip = {b: _git(out, "rev-parse", f"refs/heads/{b}").stdout.strip() for b in ("alpha", "gamma")}
        assert ("alpha", "red", tip["alpha"]) in got and ("gamma", "conflict", tip["gamma"]) in got
    else:
        assert got == set()


@pytest.mark.parametrize("armed", [False, True])
def test_the_real_preboard_writes_a_receipt_with_the_boarded_sha(render, tmp_path, monkeypatch, armed):
    from test_train import _branch, _load_train, _preboard_run
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _branch(out, "alpha", {"src/a.py": "a\n"})
    _branch(out, "bad", {"src/BROKEN": "x\n"})
    if armed:
        _arm(out)
    train = _load_train(out)
    rc, _builds, writes = _preboard_run(train, out, monkeypatch, preboard="test ! -e src/BROKEN",
                                        preboard_timeout=60)
    assert rc == 0 and writes and writes[0][2] == "bad"
    got = [(r["branch"], r["cause"], r["oid"], r.get("signature")) for r in _receipts(out)]
    if armed:
        sha = _git(out, "rev-parse", "refs/heads/bad").stdout.strip()
        assert got == [("bad", "preboard-red", sha, ["test ! -e src/BROKEN"])]
    else:
        assert got == []


# --- the rebuild route, real REPLAN fixtures through the tick and `start` --------------------

BR = "55-replan"
PLAN = ".process-work/plans/2026-11-29-55-replan.md"


def _commit_push(wt, msg):
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", msg)
    assert _git(wt, "push", "-q", "origin", BR).returncode == 0
    return _git(wt, "rev-parse", "HEAD").stdout.strip()


def _plan_pass(wt, base, head, rnd):
    j = wt / ".process-work/journal/2026-W48.md"
    j.parent.mkdir(parents=True, exist_ok=True)
    j.write_text((j.read_text() if j.exists() else "")
                 + f"REVIEW work=55-plan tier=2 reviewer=fresh model=claude-opus-5 "
                   f"independence=bundle,non-implementing verdict=pass round={rnd} "
                   f"base={base} head={head} diff={'0' * 64}\n")


def _launched(launches):
    return [ln.split()[0] for ln in launches.read_text().splitlines()] if launches.exists() else []


def _kill_all(launches):
    for ln in launches.read_text().splitlines() if launches.exists() else []:
        try:
            os.killpg(int(ln.split()[-1]), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, ValueError):
            pass
    time.sleep(0.3)


@pytest.fixture
def replan(render, tmp_path):
    """A Tier 2 plan reviewed and executing; then the worker pushes `REPLAN … rebuild` and
    reports `pushed` — with task 2 open, or (`done`) every task ticked."""
    def make(armed: bool, done: bool):
        out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
        _repo(out)
        bare = tmp_path / "origin.git"
        _git(tmp_path, "init", "-q", "--bare", str(bare))
        _git(out, "remote", "add", "origin", str(bare))
        launches = tmp_path / "launches"
        _fake_command(out, f'echo "$PROCESS_PHASE $PROCESS_WORKER $$" >> {launches}\nexec sleep 30\n')
        if armed:
            pol = out / "docs/process/model-policy.json"
            data = json.loads(pol.read_text())
            data["autopilot"] = {"repair": True}
            pol.write_text(json.dumps(data))
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "policy")
        _git(out, "push", "-q", "origin", "main")
        d = _load_dispatch(out)
        _git(out, "checkout", "-q", "-b", BR)
        (out / PLAN).parent.mkdir(parents=True, exist_ok=True)
        (out / PLAN).write_text("# Plan\n- tier: 2\n- issue: #55\n\n## Tasks\n- [ ] task 1\n- [ ] task 2\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "plan: 55")
        base = _git(out, "rev-parse", "main").stdout.strip()
        _plan_pass(out, base, _git(out, "rev-parse", "HEAD").stdout.strip(), 1)
        _commit_push(out, "review: 55-plan pass")
        _git(out, "checkout", "-q", "main")
        assert d.start(out, issue=55, phase="execute", tier=2, branch=BR, title=None, dry_run=False) == 0
        wt = d._worktrees(out)[BR]
        text = (wt / PLAN).read_text().replace("- [ ] task 1", "- [x] task 1")
        if done:
            text = text.replace("- [ ] task 2", "- [x] task 2")
        (wt / PLAN).write_text(text + "\nREPLAN work=55 round=2: rebuild — new design needed\n")
        (wt / "app.py").write_text("x = 1\n")
        _commit_push(wt, "feat: task 1, rebuild")
        d._report.write_report(out, "pushed", issue=55, note="", worker=BR, model="claude-sonnet-5")
        return d, out, wt, base, launches
    made = []

    def factory(armed, done):
        made.append(make(armed, done))
        return made[-1]
    yield factory
    for _d, _out, _wt, _base, launches in made:
        _kill_all(launches)


def _rebuild_first_leg(replan, armed):
    d, out, wt, base, launches = replan(armed, done=False)
    assert d.chain(out) == 0
    time.sleep(1.5)
    return d, out, [(r["phase"], bool(r.get("plan_review"))) for r in d.records(out)], launches


def test_a_rebuild_with_open_tasks_launches_its_plan_review(replan):
    """The real tick and drain: armed, `judge_pushed` routes the rebuild before its open-task
    return, through the handoff step, and `start` launches the plan review [R]."""
    d, out, recs, launches = _rebuild_first_leg(replan, True)
    assert _launched(launches) == ["execute", "review"] and recs == [("review", True)]
    assert d.queue_load(out) == []


def test_a_rebuild_with_open_tasks_holds_on_the_base(replan):
    """Flag off: the open-task return hides the rebuild; the session stays [P]."""
    _d, _out, recs, launches = _rebuild_first_leg(replan, False)
    assert _launched(launches) == ["execute"] and recs == [("execute", False)]


def _after_the_rebuild_review(replan, done, phase):
    """After the final plan-review lens of a rebuild, launched by the real `start`."""
    d, out, wt, base, launches = replan(True, done=done)
    assert d.chain(out) == 0
    time.sleep(1.5)
    assert _launched(launches) == ["execute", "review"]
    _kill_all(launches)
    _plan_pass(wt, base, _git(wt, "rev-parse", "HEAD").stdout.strip(), 2)
    _commit_push(wt, "review: 55-plan rebuild pass")
    d.plan_gates = lambda *_a, **_k: None  # the project's plan gates are not this route's subject
    d._report.write_report(out, "review-pass", issue=55, note="", worker=BR, model="claude-opus-5")
    assert d.chain(out) == 0
    time.sleep(1.5)
    assert _launched(launches) == ["execute", "review", phase]
    assert [(r["phase"], bool(r.get("plan_review"))) for r in d.records(out)] == [(phase, False)]


def test_after_the_rebuild_review_open_tasks_go_to_execute(replan):
    _after_the_rebuild_review(replan, False, "execute")


def test_after_the_rebuild_review_all_done_goes_to_code_review(replan):
    _after_the_rebuild_review(replan, True, "review")


def test_after_the_rebuild_review_all_done_goes_to_execute_on_the_base(replan, monkeypatch):
    """The base after the same plan pass (reached by hand: the base never routes the rebuild):
    `judge_plan_review` returns execute whatever the task state [P]."""
    d, out, wt, base, launches = replan(False, done=True)
    rec = {"branch": BR, "phase": "review", "plan_review": True, "issue": 55}
    _plan_pass(wt, base, _git(wt, "rev-parse", "HEAD").stdout.strip(), 2)
    _commit_push(wt, "review: 55-plan rebuild pass")
    monkeypatch.setattr(d, "plan_review_state", lambda *_a, **_k: (2, True))
    monkeypatch.setattr(d, "second_lens", lambda *_a, **_k: (None, None))
    ctx = d.ChainContext(*([out, rec] + [None] * (len(d.ChainContext._fields) - 2)))
    ctx = ctx._replace(worktree=rec) if "worktree" in ctx._fields else ctx
    adv = d.judge_plan_review(ctx)
    assert adv.phase == "execute" and not adv.plan_review
