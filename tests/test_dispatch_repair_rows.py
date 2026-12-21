# ruff: noqa: F811  (each test takes the imported `world` fixture as its argument)
"""v2.135 B2b (U1.4, from spike S5): repair rows on B2's handoff seam — I1/I2 through the real
entry points (`chain`, `drain`, `dispatch stop`, the train).

Minimal form: the `train.dropped` row (red, preboard-red) and the rebuild route repair; every
other trigger holds on the board. The B2 `world` (real records, queue and `start`, a fake worker
that appends one line per launch) runs each case base and armed: base must stay the base. The
store paths are spelled out here, so a base without the stores fails on its assertions."""
import hashlib
import json
import os
import signal
import subprocess
import time
from pathlib import Path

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
    w.d._report.write_report(w.out, "review-pass", issue=5, note="", worker="b5",
                             run_id=(w.d._load_record(w.out, "b5") or (None, {}))[1].get("run_id"))
    w.mp.setattr(w.d, "_attested_origin_tip", lambda *_a, **_k: tip, raising=False)
    w.mp.setattr(w.d, "_train_offer_hold", lambda *_a, **_k: None)
    w.mp.setattr(w.d, "_tip_passed", lambda *_a, **_k: True)  # the tip's own pass (offer-unproven aside)
    w.mp.setattr(w.d, "_same_chain_session", lambda *_a, **_k: True)
    w.mp.setattr(w.d, "_train_fix_pin", lambda *_a, **_k: None, raising=False)  # the world has no origin: TIP is synthetic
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
    assert _executes(w) == 1 and w.holds("owner-veto-held")  # a veto over a train-fix never becomes rework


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
    time.sleep(1.0)  # the fake worker writes its line asynchronously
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

def _seed_offer(w, oid, *, consumed_sig=None, quick=False):
    """An open offer of b5 at `oid` (optionally consumed once with signature `consumed_sig`)."""
    o = w.d.offer_id("b5", oid)
    w.mp.setattr(w.d, "_train_fix_pin", lambda *_a, **_k: None, raising=False)
    w.d._offer_append(w.out, {"kind": "offered", "offer_id": o, "branch": "b5", "oid": oid, "issue": 5,
                              "tier": 2, "source": {"started": 1, "phase": "review"},
                              **({"quick": True} if quick else {})})
    w.d._offer_append(w.out, {"kind": "open", "offer_id": o, **w.d._drops_at(w.out)})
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
    # the re-review's own line (v2.142: stamped by a current worker; id-less in the start second
    # it would never be lent)
    w.d._report.write_report(w.out, "review-pass", issue=5, note="", worker="b5",
                             run_id=w.d._load_record(w.out, "b5")[1].get("run_id"))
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


def test_an_unreadable_offer_store_holds_and_the_stop_still_stops(world, capsys):
    """A torn offers file holds the consumer; `dispatch stop` still stops (a branch-scoped stop
    row beside it, naming the damaged file), and once the file is repaired the stopped
    branch's drop is never repaired."""
    w = world
    _armed_only(w)
    _to_review_pass(w)
    good = _offers_path(w).read_text()
    _offers_path(w).write_text(good + '{"kind": "open", "off')  # a torn tail
    _drop(w)
    w.tick()
    assert w.holds("offers-unreadable") and _executes(w) == 1
    capsys.readouterr()
    assert w.owner_stop() == 0
    assert str(_offers_path(w)) in capsys.readouterr().err
    _offers_path(w).write_text(good)  # the operator repairs the file
    w.tick()
    assert _executes(w) == 1 and _fixes(w) == [] and w.holds("drop-stopped")


@pytest.mark.parametrize("armed", [False, True])
def test_a_torn_offer_file_never_blocks_a_stop(render, tmp_path, armed):
    """Flag off (or on), queue empty: a torn offers file — the stop works on every branch."""
    out = render(tmp_path / "repo", {"project_name": "h", "modules": {}})
    _repo(out)
    if armed:
        _arm(out)
    d = _load_dispatch(out)
    d._queue_dir(out).mkdir(parents=True, exist_ok=True)
    (d._queue_dir(out) / "offers.jsonl").write_text('{"kind": "offered", "offer_id": "x"')
    _git(out, "branch", "other")
    assert d.main(["--root", str(out), "stop", "other"]) in (0, 2)  # 2: nothing ran on it — the base word


def test_a_regular_file_at_the_queue_path_stops_as_the_base(render, tmp_path):
    """r3 #8: flags off, never armed, a regular file where the queue directory would be: `dispatch
    stop` takes the base path (branch lock only) — the offer probe is read-only and creates
    nothing."""
    out = render(tmp_path / "repo", {"project_name": "h", "modules": {}})
    _repo(out)
    d = _load_dispatch(out)
    queue = d._records_dir(out) / "queue"
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.write_text("not a directory\n")
    _git(out, "branch", "other")
    assert d.main(["--root", str(out), "stop", "other"]) == 2  # nothing ran on it — the base word
    assert queue.is_file() and queue.read_text() == "not a directory\n"


@pytest.mark.parametrize("left", ["offers-dir", "gen-only"])
def test_a_damaged_offer_history_flag_off_still_records_a_branch_stop(world, left):
    """Verify NEW: flag off after an armed past, the offers file is not a regular file (or only
    the generation counter is left): offer history counts as present — the stop records a
    branch stop row; restored and re-armed, the branch's earlier offer never repairs."""
    w = world
    _armed_only(w)
    _to_review_pass(w)
    offers = _offers_path(w)
    saved = offers.read_text()
    w.set_autopilot({})
    offers.unlink()
    if left == "offers-dir":
        offers.mkdir()
    assert (w.d._queue_dir(w.out) / "offers.gen").exists()
    w.owner_stop()
    stops = (w.d._queue_dir(w.out) / "offer-stops.jsonl").read_text().splitlines()
    assert [json.loads(ln)["branch"] for ln in stops] == ["b5"]
    if offers.is_dir():
        offers.rmdir()
    offers.write_text(saved)
    w.set_autopilot({"repair": True})
    _drop(w)
    w.tick()
    assert _executes(w) == 1 and w.holds("drop-stopped")


def test_an_unproven_tip_holds_and_keeps_the_source(world):
    """Armed, the review-pass at a tip without its own qualifying pass stages nothing: the
    source stands on a visible hold. Flag off the base retires it as before."""
    w = world
    _to_review_pass(w, tick=False)
    w.mp.setattr(w.d, "_tip_passed", lambda *_a, **_k: False)
    w.tick()
    if w.armed:
        assert w.d.records(w.out) and _offers(w) == [] and w.holds("offer-unproven")
    else:
        assert not w.d.records(w.out) and not w.holds("offer-unproven")


def test_a_quick_passengers_drop_holds(world):
    """A planless quick run's drop: `repair-quick`, nothing enqueued (`--fix` is no /quick)."""
    w = world
    _armed_only(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    _seed_offer(w, "1" * 40, quick=True)
    time.sleep(0.05)
    _drop(w, oid="1" * 40)
    w.tick()
    assert _fixes(w) == [] and w.holds("repair-quick")


def test_an_open_offer_has_a_dwell_clock_that_closes_on_consumption(world):
    """The source retired, an open offer still ages: past the limit a visible dwell hold
    (state `offered`); consumed, the clock and its hold close."""
    w = world
    _armed_only(w)
    w.set_autopilot({"repair": True, "dwell": True, "dwell_hours": {"review-pass": 0.0001}})
    _to_review_pass(w)
    time.sleep(1.0)
    w.d._autopilot_dwell(w.out)
    held = [h for h in w.holds("dwell") if (h.get("detail") or {}).get("state") == "offered"]
    assert len(held) == 1 and held[0]["detail"]["branch"] == "b5"
    _drop(w)
    w.tick()
    w.d._autopilot_dwell(w.out)
    assert not [h for h in w.holds("dwell") if (h.get("detail") or {}).get("state") == "offered"]


def test_a_veto_return_over_an_open_offer_holds_after_a_stop(world):
    """r3 #2: veto → stop → return. The source retired into an open train offer; the veto
    commits, the owner's stop runs before its return is queued: the return snapshot names the
    offer, so nothing is queued blind — a visible `owner-veto-held`. Flag off: the base."""
    from test_dispatch_handoff_invariants import VETOED, _ask_in_b5
    w = world
    _armed_only(w)
    oq, _wt, qid = _ask_in_b5(w)
    _to_review_pass(w)
    assert _kinds(w) == ["offered", "open"] and not w.d.records(w.out)
    real = oq._enqueue_return

    def stop_first(*a, **kw):
        assert w.owner_stop() == 0  # stops the open offer
        return real(*a, **kw)
    w.mp.setattr(oq, "_enqueue_return", stop_first)
    assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
    assert _queued(w) == [] and w.holds("owner-veto-held") and _kinds(w)[-1] == "stopped"
    w.tick()
    assert _executes(w) == 1


@pytest.mark.parametrize("stop_gen", ["none", "after", "before"])
def test_a_branch_stop_is_ordered_by_generation_not_clock(world, stop_gen):
    """r3 #3: a branch-scoped stop row against an open offer. No generation, or a later one
    (written at a wall clock that ran backwards, ts 0) — the offer counts as stopped; an earlier
    generation predates the offer — it repairs."""
    w = world
    _armed_only(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    _seed_offer(w, "1" * 40)
    staged = _offers(w)[0]["gen"]
    row = {"kind": "branch-stop", "branch": "b5", "ts": 0.0,
           **({"gen": staged + 5} if stop_gen == "after" else {"gen": staged - 1} if stop_gen == "before" else {})}
    with open(w.d._queue_dir(w.out) / "offer-stops.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    time.sleep(0.05)
    _drop(w, oid="1" * 40)
    w.tick()
    if stop_gen == "before":
        assert len(_fixes(w)) == 1 and not w.holds("drop-stopped")
    else:
        assert _fixes(w) == [] and w.holds("drop-stopped")


def test_a_receipt_written_before_the_offer_opened_holds(world):
    """r3 #5: the receipt is newer than `offered` but the drops file held it before the `open`
    row — the source still stood: `repair-early`, never a launch."""
    w = world
    _armed_only(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.mp.setattr(w.d, "_train_fix_pin", lambda *_a, **_k: None, raising=False)
    o = w.d.offer_id("b5", "1" * 40)
    w.d._offer_append(w.out, {"kind": "offered", "offer_id": o, "branch": "b5", "oid": "1" * 40, "issue": 5,
                              "tier": 2, "source": {"started": 1, "phase": "review"}})
    time.sleep(0.05)
    _drop(w, oid="1" * 40)
    w.d._offer_append(w.out, {"kind": "open", "offer_id": o, **w.d._drops_at(w.out)})
    w.tick()
    assert _fixes(w) == [] and w.holds("repair-early") and _kinds(w)[-1] == "disposed"


def test_an_open_offer_clock_closes_when_its_tip_landed(world):
    """r3 #10: an open offer's dwell clock closes on positive evidence that the offered tip is
    in the integration branch; while that cannot be read the clock stays."""
    w = world
    _armed_only(w)
    w.set_autopilot({"repair": True, "dwell": True, "dwell_hours": {"review-pass": 0.0001}})
    _git(w.out, "checkout", "-q", "-b", "side")
    (w.out / "side.txt").write_text("side\n")
    _git(w.out, "add", "side.txt")
    _git(w.out, "commit", "-q", "-m", "side")
    tip = _git(w.out, "rev-parse", "HEAD").stdout.strip()
    _git(w.out, "checkout", "-q", "main")
    _to_review_pass(w, tip=tip)
    time.sleep(1.0)

    def offered():
        w.d._autopilot_dwell(w.out)
        return [h for h in w.holds("dwell") if (h.get("detail") or {}).get("state") == "offered"]
    assert len(offered()) == 1
    _git(w.out, "merge", "-q", "--ff-only", "side")
    real = w.d._review.integration_refs
    w.mp.setattr(w.d._review, "integration_refs", lambda *_a, **_k: (_ for _ in ()).throw(OSError("unreadable")))
    assert len(offered()) == 1  # not told: the clock stays
    w.mp.setattr(w.d._review, "integration_refs", real)
    assert offered() == []
    # terminal: the landed offer is no longer open — a later unreadable read cannot restart its clock
    assert _offers(w)[-1]["kind"] == "disposed" and _offers(w)[-1]["why"] == "landed"
    w.mp.setattr(w.d._review, "integration_refs", lambda *_a, **_k: (_ for _ in ()).throw(OSError("unreadable")))
    time.sleep(1.0)
    assert offered() == [] and not w.d._offers_peek(w.out, "b5")
    assert w.owner_stop() == 2  # nothing open to stop: the base word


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
    d._report.write_report(out, "pushed", issue=5, note="", worker="b5",  # the worker's own line names its run
                           run_id=d._load_record(out, "b5")[1].get("run_id"))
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
    """Three train-fixes with three signatures: the default limit holds the fourth [no-base: the
    allowance counts consumed offer rows, a store the base never had — seeded here]."""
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
    """[no-base: the signature is read from consumed offer rows, a store the base never had —
    seeded here]."""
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


@pytest.mark.parametrize("armed", [False, True])
def test_preboard_receipts_wait_for_the_end_of_the_batch(render, tmp_path, monkeypatch, armed):
    """A mixed batch (bad fails its preboard, alpha survives): a controller tick while the
    survivor's batch is built consumes nothing — the receipt is written with its note after
    `_run_batch` exits; the tick after the run consumes it."""
    from test_train import _branch, _load_train, _preboard_run, _with_origin
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _branch(out, "alpha", {"src/a.py": "a\n"})
    _branch(out, "bad", {"src/BROKEN": "x\n"})
    if armed:
        _arm(out)
    _with_origin(out, tmp_path)  # the consumer checks origin's branch at the boarded OID
    d = _load_dispatch(out)
    sha = _git(out, "rev-parse", "refs/heads/bad").stdout.strip()
    o = d.offer_id("bad", sha)
    d._offer_append(out, {"kind": "offered", "offer_id": o, "branch": "bad", "oid": sha, "issue": 1, "tier": 2,
                          "source": {"started": int(time.time()) - 60, "phase": "review"}})
    d._offer_append(out, {"kind": "open", "offer_id": o, **d._drops_at(out)})
    d.drain = lambda *_a, **_k: 0  # the consumption is the subject, not the launch

    def consumed():
        return [r for r in d._offers_load(out) if r["kind"] == "consumed"]
    train = _load_train(out)
    seen: list[int] = []
    real_build = train.build_train

    def tick_then_build(*a, **k):  # a controller tick at every build, the survivor's batch included
        assert d.chain(out) == 0
        seen.append(len(consumed()))
        return real_build(*a, **k)
    monkeypatch.setattr(train, "build_train", tick_then_build)
    rc, _builds, writes = _preboard_run(train, out, monkeypatch, preboard="test ! -e src/BROKEN",
                                        preboard_timeout=60)
    assert rc == 0 and writes and writes[0][2] == "bad"
    assert seen and set(seen) == {0}
    assert d.chain(out) == 0
    assert len(consumed()) == (1 if armed else 0)


def _train_drop_world(render, tmp_path):
    """Armed, a real origin; alpha passed review (an open offer at its tip, its source retired);
    the real train boards alpha and beta and drops alpha red — its own `blocked` report and its
    drop receipt written by `train.run`."""
    from test_train import _branch, _load_train, _run_in_process, _with_origin
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _arm(out)
    _with_origin(out, tmp_path)
    launches = tmp_path / "launches"
    _fake_command(out, f'echo "$PROCESS_PHASE $PROCESS_WORKER $$" >> {launches}\nexec sleep 30\n')
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fake worker")
    _branch(out, "alpha", {"src/BROKEN": "x\n"})
    _branch(out, "beta", {"src/b.py": "b\n"})
    for b in ("main", "alpha", "beta"):
        _git(out, "push", "-q", "origin", b)
    d = _load_dispatch(out)
    oid = _git(out, "rev-parse", "refs/heads/alpha").stdout.strip()
    wt = tmp_path / "wt-alpha"  # the retired review's worktree: the veto check reads it
    assert _git(out, "worktree", "add", "-q", str(wt), "alpha").returncode == 0
    # the store rows spelled out (no helper the base lacks): offer id = the passenger's branch and OID
    o = hashlib.sha256(json.dumps(["offer", "alpha", oid]).encode()).hexdigest()[:32]
    drops = _common(out) / "process-drops.jsonl"
    offers = d._queue_dir(out) / "offers.jsonl"
    offers.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    with open(offers, "a", encoding="utf-8") as fh:
        for row in ({"kind": "offered", "offer_id": o, "branch": "alpha", "oid": oid, "issue": 1, "tier": 2,
                     "source": {"started": int(now) - 60, "phase": "review", "worktree": str(wt)}, "ts": now},
                    {"kind": "open", "offer_id": o, "ts": now,
                     "drops_at": drops.stat().st_size if drops.exists() else 0}):
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    suite = "test ! -e src/BROKEN"
    _run_in_process(_load_train(out), out, push=True, suite=suite, retry=suite)
    return d, out, launches, oid


PASS_LINE = ("REVIEW work=1 tier=2 reviewer=fresh model=cross independence=bundle,non-implementing "
             "verdict=pass round=1\n")


def _alpha_review(render, tmp_path, armed, journal):
    """A real review session of alpha (issue #1) whose tip adds `journal` to the review journal;
    beta rides along. Returns (d, out, launches) with the review launched and killed."""
    from test_train import _branch, _with_origin
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    if armed:
        _arm(out)
    _with_origin(out, tmp_path)
    launches = tmp_path / "launches"
    _fake_command(out, f'echo "$PROCESS_PHASE $PROCESS_WORKER $$" >> {launches}\nexec sleep 30\n')
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fake worker")
    _branch(out, "alpha", {"src/BROKEN": "x\n"})
    _git(out, "checkout", "-q", "alpha")  # the review's own record for issue #1, added at the tip
    (out / ".process-work/journal/review.md").write_text(journal)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: 1")
    _git(out, "checkout", "-q", "main")
    _branch(out, "beta", {"src/b.py": "b\n"})
    for b in ("main", "alpha", "beta"):
        _git(out, "push", "-q", "origin", b)
    d = _load_dispatch(out)
    assert d.start(out, issue=1, phase="review", tier=2, branch="alpha", title=None, dry_run=False) == 0
    time.sleep(1.5)
    _kill_all(launches)
    d._report.write_report(out, "review-pass", issue=1, note="", worker="alpha", model="claude-opus-5")
    return d, out, launches


@pytest.mark.parametrize("armed", [False, True])
def test_ac4_a_published_pass_dropped_red_repairs_once(render, tmp_path, armed):
    """AC-4 end to end, nothing seeded: a review session passes (its pass published at the tip),
    `chain` offers it, the real `train.run` drops it red, `chain` → drain launches exactly one
    train-fix execute. Flag off: the review retires and nothing repairs [R]."""
    from test_train import _load_train, _run_in_process
    d, out, launches = _alpha_review(render, tmp_path, armed, PASS_LINE)
    try:
        real_drain, d.drain = d.drain, lambda *_a, **_k: 0  # the offer tick launches nothing
        assert d.chain(out) == 0
        assert not d.records(out)  # the review retired on both revisions
        suite = "test ! -e src/BROKEN"
        _run_in_process(_load_train(out), out, push=True, suite=suite, retry=suite)
        d.drain = real_drain
        assert d.chain(out) == 0
        time.sleep(1.5)
        assert _launched(launches) == (["review", "execute"] if armed else ["review"])
        assert [r["phase"] for r in d.records(out)] == (["execute"] if armed else [])
    finally:
        _kill_all(launches)


@pytest.mark.parametrize("armed", [False, True])
def test_a_quoted_pass_in_a_fenced_block_proves_no_offer(render, tmp_path, armed):
    """r3 #6: the tip adds a `REVIEW … verdict=pass` only inside a fenced quotation — the
    standing-review lookup reads no record there. Armed: `offer-unproven`, the review stands;
    flag off: the base retires it."""
    d, out, launches = _alpha_review(render, tmp_path, armed, "Quoted from the brief:\n\n```\n" + PASS_LINE + "```\n")
    try:
        d.drain = lambda *_a, **_k: 0
        assert d.chain(out) == 0
        held = [h for h in d.open_holds(out) if h.get("reason") == "offer-unproven"]
        if armed:
            assert [r["phase"] for r in d.records(out)] == ["review"] and held
            assert not (d._queue_dir(out) / "offers.jsonl").exists()
        else:
            assert not d.records(out) and not held
    finally:
        _kill_all(launches)


def _kinds_at(out):
    path = _load_dispatch(out)._queue_dir(out) / "offers.jsonl"
    return [json.loads(ln)["kind"] for ln in path.read_text().splitlines()]


def _advance(out, branch, oid):
    """The branch moves on past the dropped OID (in its worktree, and on origin)."""
    wt = out.parent / "wt-alpha"
    (wt / "src/later.py").write_text("later\n")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "later work")
    assert _git(wt, "push", "-q", "origin", branch).returncode == 0
    new = _git(out, "rev-parse", f"refs/heads/{branch}").stdout.strip()
    assert new != oid
    return new


def test_a_real_train_drop_launches_the_train_fix(render, tmp_path):
    """Train drop → chain → drain: the train's own diagnostic `blocked` is the repair's trigger
    (the train-report rule), not a hold — the train-fix execute launches [R]."""
    d, out, launches, oid = _train_drop_world(render, tmp_path)
    try:
        assert d.chain(out) == 0
        time.sleep(1.5)
        assert _launched(launches) == ["execute"]
        assert [r["phase"] for r in d.records(out) if r["branch"] == "alpha"] == ["execute"]
        assert d.queue_load(out) == [] and _kinds_at(out)[-2:] == ["consumed", "disposed"]
        assert not [h for h in d.open_holds(out) if h.get("reason") == "launch-held"]
    finally:
        _kill_all(launches)


@pytest.mark.parametrize("by, note", [("steward", "dropped from train r9: the steward holds it"),
                                      (None, "dropped from train r9: decision — the owner decides")])
def test_another_blocked_after_the_drop_still_holds_the_train_fix(render, tmp_path, by, note):
    """Only the exact report the receipt names is read past: a later `blocked` — the steward's
    (`--by steward`), or one whose note merely starts like the train's — still holds."""
    d, out, launches, _oid = _train_drop_world(render, tmp_path)
    try:
        time.sleep(1.1)
        d._report.write_report(out, "blocked", issue=1, note=note, worker="alpha", by=by,
                               blocked_class="decision" if by is None else None)
        assert d.chain(out) == 0
        time.sleep(1.0)
        assert _launched(launches) == []
        assert [h for h in d.open_holds(out) if h.get("reason") == "launch-held"]
    finally:
        _kill_all(launches)


def test_a_train_fix_holds_when_the_branch_moved_before_consumption(render, tmp_path):
    """The train boarded A, the branch advanced to B: the drop is not consumed, a hold stands."""
    d, out, launches, oid = _train_drop_world(render, tmp_path)
    try:
        _advance(out, "alpha", oid)
        assert d.chain(out) == 0
        time.sleep(1.0)
        assert _launched(launches) == [] and not [e for e in d.queue_load(out) if e.get("fix")]
        assert [h for h in d.open_holds(out) if h.get("reason") == "repair-moved"]
    finally:
        _kill_all(launches)


def test_a_train_fix_holds_when_the_checkout_is_ahead_unpublished(render, tmp_path):
    """r3 #1: origin still stands at the boarded OID, but the source checkout carries an
    unpublished commit — the final pre-spawn check reads its HEAD: `repair-moved`, no spawn."""
    d, out, launches, oid = _train_drop_world(render, tmp_path)
    try:
        wt = out.parent / "wt-alpha"
        (wt / "src/local.py").write_text("local\n")
        _git(wt, "add", "-A")
        _git(wt, "commit", "-q", "-m", "local only")
        assert d.chain(out) == 0
        time.sleep(1.0)
        assert _launched(launches) == []
        assert [h for h in d.open_holds(out) if h.get("reason") == "repair-moved"]
    finally:
        _kill_all(launches)


def test_a_steward_block_then_started_still_holds_the_train_fix(render, tmp_path):
    """r3 #4: the standing-hold release rules run once the train's own report is set aside: the
    steward's `blocked` is not released by a later `started` — the train-fix holds."""
    d, out, launches, _oid = _train_drop_world(render, tmp_path)
    try:
        time.sleep(1.1)
        d._report.write_report(out, "blocked", issue=1, note="hold: the owner asked to wait", worker="alpha",
                               by="steward")
        time.sleep(1.1)
        d._report.write_report(out, "started", issue=1, note="", worker="alpha")
        assert d.chain(out) == 0
        time.sleep(1.0)
        assert _launched(launches) == []
        assert [h for h in d.open_holds(out) if h.get("reason") == "launch-held"]
    finally:
        _kill_all(launches)


def test_a_real_veto_over_a_queued_train_fix_holds(render, tmp_path, monkeypatch):
    """Verify 9: the owner vetoes (a real ask and veto commit in the source worktree) while the
    train-fix is queued. It is never turned into rework past the pin: a visible
    `owner-veto-held`, nothing launches — also on the next drain."""
    from test_dispatch import Q_BLOCK, Q_PLAN_TEXT
    from test_dispatch_handoff_invariants import ASKED, VETOED
    d, out, launches, oid = _train_drop_world(render, tmp_path)
    try:
        real_drain = d.drain
        monkeypatch.setattr(d, "drain", lambda *_a, **_k: 0)
        assert d.chain(out) == 0
        [fix] = [e for e in d.queue_load(out) if e.get("fix")]
        assert fix["train_fix"]["oid"] == oid
        wt = out.parent / "wt-alpha"
        plan = ".process-work/plans/2026-12-09-alpha.md"
        (wt / plan).parent.mkdir(parents=True, exist_ok=True)
        (wt / plan).write_text(Q_PLAN_TEXT.replace("#7", "#1"))
        _git(wt, "add", "-A")
        _git(wt, "commit", "-q", "-m", "plan")
        oq = d._owner_questions()
        assert oq.ask(wt, plan, Q_BLOCK.encode(), now=ASKED) == 0
        qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
        assert oq.veto(out, qid, b"no, by name", now=VETOED) == 0
        monkeypatch.setattr(d, "drain", real_drain)
        for _ in range(2):
            assert d.chain(out) == 0
            time.sleep(1.0)
        assert _launched(launches) == []
        assert [e["launch_id"] for e in d.queue_load(out)] == [fix["launch_id"]]  # never rework
        assert [h for h in d.open_holds(out) if h.get("reason") == "owner-veto-held"]
    finally:
        _kill_all(launches)


def _origin_only(out, branch, *, delete=False):
    """Another clone moves (or deletes) origin's branch; this controller's refs stay put."""
    other = out.parent / f"elsewhere-{os.urandom(3).hex()}"
    origin = _git(out, "remote", "get-url", "origin").stdout.strip()
    assert _git(out.parent, "clone", "-q", origin, str(other)).returncode == 0
    if delete:
        assert _git(other, "push", "-q", "origin", "--delete", branch).returncode == 0
        return
    _git(other, "checkout", "-q", branch)
    (other / "src/elsewhere.py").write_text("elsewhere\n")
    _git(other, "add", "-A")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "elsewhere")
    assert _git(other, "push", "-q", "origin", branch).returncode == 0


@pytest.mark.parametrize("delete", [False, True])
def test_a_train_fix_holds_when_origin_moves_inside_the_tick(render, tmp_path, monkeypatch, delete):
    """Consumed at A (the entry pins A); within the same `chain` call, before its drain, another
    clone moves origin's branch (or deletes it) while the local ref stays at A: the drain reads
    origin fresh and holds."""
    d, out, launches, oid = _train_drop_world(render, tmp_path)
    try:
        real_drain = d.drain

        def drain_after_a_move(*a, **k):
            fix = [e for e in d.queue_load(out) if e.get("fix")]
            assert len(fix) == 1 and fix[0]["train_fix"]["oid"] == oid
            _origin_only(out, "alpha", delete=delete)
            return real_drain(*a, **k)
        monkeypatch.setattr(d, "drain", drain_after_a_move)
        assert d.chain(out) == 0
        time.sleep(1.0)
        assert _git(out, "rev-parse", "refs/heads/alpha").stdout.strip() == oid
        assert _launched(launches) == []
        assert [h for h in d.open_holds(out) if h.get("reason") == "repair-moved"]
    finally:
        _kill_all(launches)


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
        d._report.write_report(out, "pushed", issue=55, note="", worker=BR, model="claude-sonnet-5",
                               run_id=d._load_record(out, BR)[1].get("run_id"))  # the worker's line names its run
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


def test_a_rebuild_with_open_tasks_holds_armed(replan):
    """Armed (the rebuild route is cut, DECISION 2026-12-19 B2b code r2): a visible
    `rebuild-held` hold, nothing launched, the session stays [R]."""
    d, out, recs, launches = _rebuild_first_leg(replan, True)
    assert _launched(launches) == ["execute"] and recs == [("execute", False)]
    assert d.queue_load(out) == [] and [h for h in d.open_holds(out) if h["reason"] == "rebuild-held"]


def test_a_rebuild_with_open_tasks_holds_on_the_base(replan):
    """Flag off: the open-task return hides the rebuild; the session stays [P]."""
    _d, _out, recs, launches = _rebuild_first_leg(replan, False)
    assert _launched(launches) == ["execute"] and recs == [("execute", False)]


@pytest.fixture
def rebuild_review(render, tmp_path):
    """The same valid state on either revision: a reviewed Tier 2 plan, then a pushed
    `REPLAN … rebuild` with code (task 2 open, or every task ticked), its plan review launched
    by the real `start` and passed at the tip (round 2). `chain` then judges that review."""
    made = []

    def make(armed: bool, done: bool, *, speckit: bool = False, unpushed: bool = False, patch=None):
        top = tmp_path / f"r{len(made)}"
        top.mkdir()
        out = render(top / "repo", {"project_name": "d", "modules": {"speckit": True} if speckit else {}})
        _repo(out)
        _git(top, "init", "-q", "--bare", str(top / "origin.git"))
        _git(out, "remote", "add", "origin", str(top / "origin.git"))
        launches = top / "launches"
        made.append(launches)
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
        plan, tasks = ("specs/55-replan/plan.md", "specs/55-replan/tasks.md") if speckit else (PLAN, PLAN)
        (out / plan).parent.mkdir(parents=True, exist_ok=True)
        if speckit:
            (out / plan).write_text("# Plan\n- tier: 2\n- issue: #55\n")
            (out / tasks).write_text("- [ ] T1 task 1\n- [ ] T2 task 2\n")
        else:
            (out / plan).write_text("# Plan\n- tier: 2\n- issue: #55\n\n## Tasks\n- [ ] task 1\n- [ ] task 2\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "plan: 55")
        base = _git(out, "rev-parse", "main").stdout.strip()
        _plan_pass(out, base, _git(out, "rev-parse", "HEAD").stdout.strip(), 1)
        _commit_push(out, "review: 55-plan pass")
        text = (out / tasks).read_text().replace("- [ ] T1", "- [x] T1").replace("- [ ] task 1", "- [x] task 1")
        if done:
            text = text.replace("- [ ] T2", "- [x] T2").replace("- [ ] task 2", "- [x] task 2")
        (out / tasks).write_text(text)
        (out / plan).write_text((out / plan).read_text() + "\nREPLAN work=55 round=2: rebuild — new design needed\n")
        (out / "app.py").write_text("x = 1\n")
        _commit_push(out, "feat: task 1, rebuild")
        _git(out, "checkout", "-q", "main")
        assert d.start(out, issue=55, phase="review", tier=2, branch=BR, title=None, dry_run=False,
                       plan_review=True) == 0
        time.sleep(1.5)
        assert _launched(launches) == ["review"]
        _kill_all(launches)
        wt = d._worktrees(out)[BR]
        _plan_pass(wt, base, _git(wt, "rev-parse", "HEAD").stdout.strip(), 2)
        _commit_push(wt, "review: 55-plan rebuild pass")
        if unpushed:  # the final lens's own artifact (the local tip) is not what origin carries
            (wt / "later.py").write_text("y = 2\n")
            _git(wt, "add", "-A")
            _git(wt, "commit", "-q", "-m", "later, not pushed")
        d.plan_gates = lambda *_a, **_k: None  # the project's plan gates are not this route's subject
        for name, wrap in (patch or {}).items():
            setattr(d, name, wrap(getattr(d, name)))
        d._report.write_report(out, "review-pass", issue=55, note="", worker=BR, model="claude-opus-5")
        assert d.chain(out) == 0
        time.sleep(1.5)
        held = bool([h for h in d.open_holds(out) if h["reason"] == "rebuild-held"])
        return _launched(launches)[1:], [(r["phase"], bool(r.get("plan_review"))) for r in d.records(out)], held
    yield make
    for launches in made:
        _kill_all(launches)


def test_after_the_rebuild_review_all_done_holds_armed(rebuild_review):
    """Armed: the final lens of a rebuild with every task done would have taken the cut route
    (code review) — a visible `rebuild-held` hold, nothing launched, the plan review stays [R]."""
    assert rebuild_review(True, True) == ([], [("review", True)], True)


def test_after_the_rebuild_review_all_done_goes_to_execute_on_the_base(rebuild_review):
    """The same review state flag off: `judge_plan_review` returns execute, as before [P]."""
    assert rebuild_review(False, True) == (["execute"], [("execute", False)], False)


def test_after_the_rebuild_review_open_tasks_go_to_execute(rebuild_review):
    """An open task: execute on either revision [P]."""
    for armed in (False, True):
        assert rebuild_review(armed, False) == (["execute"], [("execute", False)], False), armed


def test_a_spec_kit_rebuild_holds_armed(rebuild_review):
    """Spec Kit: the `REPLAN … rebuild` line in `specs/<feature>/plan.md` is seen — held too."""
    assert rebuild_review(True, True, speckit=True) == ([], [("review", True)], True)


def test_a_rebuild_whose_local_tip_differs_from_origin_holds_armed(rebuild_review):
    """r3 #7: the rebuild check reads the artifact the final lens cleared (the local worktree
    tip); local and origin differ — `rebuild-held`, nothing launched, even with a task open."""
    assert rebuild_review(True, False, unpushed=True) == ([], [("review", True)], True)


def test_a_rebuild_with_unreadable_plans_holds_armed(rebuild_review):
    """Verify 7: the rebuild metadata cannot be read at the cleared tip — `rebuild-held`, never
    execute (even with a task open)."""
    assert rebuild_review(True, False, patch={"_rebuild_reviewed": lambda _real: lambda *_a, **_k: None}) == (
        [], [("review", True)], True)


def test_the_rebuild_task_check_reads_the_origin_value_compared(rebuild_review):
    """Verify 7: the task check reads exactly the origin tip the rebuild check compared — no
    second resolve of origin (a task open there: execute)."""
    asked, compared = [], []

    def spy_origin(real):
        def tip(*a, **k):
            compared.append(real(*a, **k))
            return compared[-1]
        return tip

    def spy_tasks(real):
        def done(root, tip):
            asked.append(tip)
            return real(root, tip)
        return done
    got = rebuild_review(True, False, patch={"_tip_on_origin": spy_origin, "_tasks_done_at": spy_tasks})
    assert got == (["execute"], [("execute", False)], False)
    assert asked and asked[-1] in compared and asked[-1]


# --- A3a (stream A plan, 2026-12-19): the `review.blocked` row --------------------------------
# A supervised Codex review blocks: its own receipt (`handoff.json`), written by the real
# supervised handoff with the fake Codex CLI, and its own attest commit on origin prove the
# block; the row hands off one execute fix through `handoff_step`. The policy is valid on both
# revisions: a key is written only when the revision's validator knows it.

import importlib  # noqa: E402
import sys  # noqa: E402

from test_dispatch_codex import MODULES, _run_review, _variant, fake_codex  # noqa: E402
from test_dispatch_codex import PLAN as WIDGET_PLAN  # noqa: E402
from test_dispatch_codex import TEST as WIDGET_TEST  # noqa: E402

BLOCK_RESULT = {"verdict": "block",
                "findings": [{"sev": "major", "action": "fix", "kind": "implementation", "issue": "-",
                              "class": "testable", "rule": "mutation", "at": "widget.py:2", "origin": "draft",
                              "title": "the widget answers the wrong number"}],
                "criteria": ["AC-1: tests/test_widget.py::test_widget"], "refute": []}
RB = "7-widget"


class ReviewBlock:
    """The supervised review world: `out` is the branch checkout (the fixture's worktree)."""

    def __init__(self, out, d, codex, tmp_path):
        self.out, self.d, self.codex, self.tmp = out, d, codex, tmp_path
        self.launches = tmp_path / "launches"
        self.mp = pytest.MonkeyPatch()
        self.rec = None

    def known(self) -> set:
        return set(getattr(self.d, "AUTOPILOT_FLAGS", ())) | set(getattr(self.d, "AUTOPILOT_SETTINGS", ()))

    def policy(self, autopilot: dict) -> None:
        """The local overlay (untracked, excluded): the fake worker and the armed flags."""
        fake = self.tmp / "fake-session.sh"
        fake.write_text(f'#!/bin/sh\necho "$PROCESS_PHASE $PROCESS_WORKER $$" >> {self.launches}\nexec sleep 30\n')
        fake.chmod(0o755)
        local = self.out / "docs/process/model-policy.local.json"
        local.write_text(json.dumps({"command": f"{fake} --model {{model}} {{prompt}}", "max_workers": 2,
                                     "autopilot": {k: v for k, v in autopilot.items() if k in self.known()}}))

    def arm(self, review=True) -> None:
        self.policy({"repair": True, **({"repair_review": True} if review else {})})

    def executes(self) -> int:
        return sum(1 for ln in (self.launches.read_text().splitlines() if self.launches.exists() else [])
                   if ln.startswith("execute "))

    def tick(self, *, drain=True) -> None:
        if not drain:
            real = self.d.drain
            self.d.drain = lambda *_a, **_k: 0
        try:
            self.d.chain(self.out)
        finally:
            if not drain:
                self.d.drain = real
            time.sleep(1.2)  # a launched fake worker writes its line asynchronously

    def holds(self, reason=None):
        return [h for h in self.d.open_holds(self.out) if reason is None or h.get("reason") == reason]

    def reasons(self) -> set:
        return {h.get("reason") for h in self.d.open_holds(self.out)}

    def queued(self):
        return [e for e in self.d.queue_load(self.out) if e.get("branch") == RB]

    def repairs(self):
        path = self.d._queue_dir(self.out) / "repairs.jsonl"
        return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []

    def receipt_path(self) -> Path:
        return Path(self.rec["evidence"]) / self.codex.HANDOFF

    def origin_tip(self) -> str:
        return _git(self.out, "ls-remote", "origin", f"refs/heads/{RB}").stdout.split()[0]

    def stop(self) -> int:
        return self.d.main(["--root", str(self.out), "stop", RB])

    def wrap(self, name, before=None, after=None, mp=None):
        """Kill (or act) once at `name`: `before(*a)` truthy kills before the call; `after(rv, *a)`
        returning "kill" kills after it. `mp` (else the world's own) holds the patch."""
        real = getattr(self.d, name)
        fired = []

        def wrapper(*a, **kw):
            if fired:
                return real(*a, **kw)
            if before and before(*a, **kw):
                fired.append(1)
                raise Kill(name)
            rv = real(*a, **kw)
            if after and (verdict := after(rv, *a, **kw)):
                fired.append(1)
                if verdict == "kill":
                    raise Kill(name)
            return rv
        (mp or self.mp).setattr(self.d, name, wrapper)
        return fired

    def kill_workers(self):
        _kill_all(self.launches)

    def close(self):
        self.mp.undo()
        self.kill_workers()
        path = str(self.out / "scripts/process")
        sys.path[:] = [p for p in sys.path if p != path]
        for name in MODULES:
            sys.modules.pop(name, None)


def _exclude_local(out):
    exclude = _common(out) / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with open(exclude, "a", encoding="utf-8") as fh:
        fh.write("docs/process/model-policy.local.json\n")


def _supervised_project(render, base: Path, result: dict, mp):
    """`test_dispatch_codex.review_repo`'s project under `base` (one test builds several):
    branch 7-widget (plan, code, test) on a bare origin, an implementer report, and the Codex
    variant pointing at a fake CLI that answers `result`."""
    out = render(base / "r", {"project_name": "d", "modules": {"telemetry": True}})
    origin = base / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                 ("remote", "add", "origin", str(origin))):
        _git(out, *args)
    _variant(out, fake_codex(base / "bin", result=result))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-b", RB)
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/plans/2026-10-15-widget.md").write_text(WIDGET_PLAN)
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text(WIDGET_TEST)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    _git(out, "push", "-q", "origin", RB)
    sys.path.insert(0, str(out / "scripts/process"))
    for name in MODULES:
        sys.modules.pop(name, None)
    d = importlib.import_module("dispatch")
    codex = importlib.import_module("_dispatch_codex")
    mp.setattr(d, "ensure_worktree", lambda *a: out)
    mp.setattr(d, "sync_worktree", lambda *a: None)
    mp.setattr(d, "held_lanes", lambda _: set())
    mp.setattr(d, "disk_refusal", lambda _: None)
    mp.setattr(d, "override_refusal", lambda *a: None)
    mp.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
    mp.setattr(d, "watch_prompts", lambda *_a, **_kw: [])
    mp.setenv("PROCESS_PHASE", "execute")
    d._report.write_report(out, "pushed", issue=7, note="", worker=RB, model="claude-opus-5")
    return out, d, codex


def review_block_world(render, base: Path, result=BLOCK_RESULT, *, handoff=True, before_review=None) -> ReviewBlock:
    """A Tier 2 code review of 7-widget by the supervised Codex runner ended `block`; with
    `handoff` the real `dispatch.handoff` attested and pushed it and reported `blocked`.
    `before_review(w)` runs on the branch before the review starts (and pushes what it commits)."""
    base.mkdir(parents=True, exist_ok=True)
    mp = pytest.MonkeyPatch()
    out, d, codex = _supervised_project(render, base, result, mp)
    _exclude_local(out)
    w = ReviewBlock(out, d, codex, base)
    w.mp = mp
    w.arm()
    if before_review is not None:
        before_review(w)
    w.rec = _run_review(out, d, codex)
    if handoff:
        d.handoff(out, RB)
        assert json.loads(w.receipt_path().read_text())["pushed"] is True
    return w


def test_a_proven_code_block_launches_one_fix(render, tmp_path):
    """AC-8: the block the supervised handoff attested and pushed, through tick and drain: one
    execute fix launch, bound to the block (its launch id rides the record and the `consumed`
    row); a second tick adds nothing (I2)."""
    w = review_block_world(render, tmp_path)
    try:
        attest = json.loads(w.receipt_path().read_text())["attest_commit"]
        assert w.origin_tip() == attest
        blocked = [r for r in w.d._report.read_reports(w.out) if r.get("state") == "blocked"]
        assert blocked[-1].get("invocation") == w.rec["invocation"]  # R1: the handoff names its run
        w.tick()
        assert w.executes() == 1
        rows = w.repairs()
        assert [(r["kind"], r.get("repair"), r["branch"], r["oid"]) for r in rows] == [
            ("consumed", "review-block", RB, attest)]
        rec = w.d._load_record(w.out, RB)[1]
        assert rec["phase"] == "execute" and rec.get("launch_id") == rows[0]["launch_id"]
        w.tick()
        w.tick()
        assert w.executes() == 1 and len(w.repairs()) == 1
    finally:
        w.close()


def test_a_block_from_another_writer_holds(render, tmp_path):
    """AC-9: another writer publishes a block on the branch after the review started; the
    source's own attestation then cannot push (its receipt says so). `block-unproven`, nothing
    launched — the foreign block proves nothing."""
    w = review_block_world(render, tmp_path, handoff=False)
    try:
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", "-b", RB, str(tmp_path / "origin.git"), str(other))
        journal = other / ".process-work/journal/review.md"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text("REVIEW work=7 tier=2 reviewer=fresh model=cross independence=bundle,non-implementing "
                           "verdict=block round=1\n")
        _git(other, "add", "-A")
        _git(other, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", "review: 7")
        _git(other, "push", "-q", "origin", RB)
        w.d.handoff(w.out, RB)
        assert json.loads(w.receipt_path().read_text()).get("pushed") is False
        w.tick()
        assert w.executes() == 0 and w.holds("block-unproven")
    finally:
        w.close()


def test_review_block_hold_conditions(render, tmp_path):
    """AC-10: each condition holds its named reason and launches nothing; undone, the next
    condition is judged on the same proven block."""
    w = review_block_world(render, tmp_path)
    d = w.d
    try:
        receipt = w.receipt_path()
        saved = receipt.read_text()
        attest = json.loads(saved)["attest_commit"]

        def held(reason):
            w.tick(drain=False)
            assert w.executes() == 0 and reason in w.reasons(), (reason, w.reasons())
            assert w.queued() == [] and w.repairs() == []

        # no receipt (an unsupervised review publishes none)
        receipt.unlink()
        held("block-unproven")
        receipt.write_text(saved)
        # unreadable lineage: the attest commit the receipt and its committed intent both name is
        # not an object here
        intent = receipt.parent / w.codex.INTENT
        intent_saved = intent.read_text()
        receipt.write_text(json.dumps({**json.loads(saved), "attest_commit": "f" * 40}))
        intent.write_text(json.dumps({**json.loads(intent_saved), "attest_commit": "f" * 40}))
        held("lineage-unreadable")
        receipt.write_text(saved)
        intent.write_text(intent_saved)
        # ambiguous: equally ranked blocks disagree
        real = d._standing_review
        w.mp.setattr(d, "_standing_review", lambda *a, **k: (real(*a, **k)[0], True))
        held("block-ambiguous")
        w.mp.setattr(d, "_standing_review", real)
        # the round cap
        w.mp.setattr(d._review, "ROUND_CAP", 1)
        held("round-cap")
        w.mp.setattr(d._review, "ROUND_CAP", 3)
        # the local tip differs from origin's
        (w.out / "later.txt").write_text("later\n")
        _git(w.out, "add", "-A")
        _git(w.out, "commit", "-q", "-m", "later, unpublished")
        held("repair-moved")
        _git(w.out, "reset", "-q", "--hard", attest)
        # a quick run is never repaired here
        path = d._records_dir(w.out) / f"{RB}.json"
        rec_text = path.read_text()
        path.write_text(json.dumps({**json.loads(rec_text), "quick": True}))
        w.tick(drain=False)
        assert w.executes() == 0 and w.queued() == [] and w.repairs() == []
        path.write_text(rec_text)
        # an owner question in the branch's own plans
        step = pytest.MonkeyPatch()
        step.setattr(d, "_unresolved_decision", lambda *_a, **_k: "open question q=0123456789")
        held("owner-question")
        step.undo()
        # an owner veto (its own row comes first)
        oq = d._owner_questions()
        step.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState("plan", (), False, True))
        w.tick(drain=False)
        assert w.executes() == 0 and w.repairs() == [] and w.queued() == []
        step.undo()
        # origin moved since the block
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", "-b", RB, str(tmp_path / "origin.git"), str(other))
        (other / "later.txt").write_text("later\n")
        _git(other, "add", "-A")
        _git(other, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", "later")
        _git(other, "push", "-q", "origin", RB)
        held("repair-moved")
        _git(w.out, "push", "-q", "-f", "origin", f"{attest}:refs/heads/{RB}")
        # a steward hold and a decision block are later reports: the row never matches them
        time.sleep(1.1)
        d._report.write_report(w.out, "blocked", issue=7, note="the steward holds it", worker=RB, by="steward")
        w.tick(drain=False)
        assert w.executes() == 0 and w.repairs() == [] and "unmatched" in w.reasons()
        time.sleep(1.1)
        d._report.write_report(w.out, "blocked", issue=7, note="a question", worker=RB, blocked_class="decision")
        w.tick(drain=False)
        assert w.executes() == 0 and w.repairs() == [] and w.queued() == []
    finally:
        w.close()


def _remote_execute(w, on=True):
    """`phases.execute.remote` in the local overlay (the fake worker command stays)."""
    local = w.out / "docs/process/model-policy.local.json"
    data = json.loads(local.read_text())
    data["phases"] = {"execute": {"remote": True}} if on else {}
    local.write_text(json.dumps(data))


def test_remote_review_repair_holds_without_a_checkout_pin(render, tmp_path):
    """A remote execute session gets no enforced checkout pin: the review repair holds
    `repair-remote` and spawns nothing — at the row, and for a fix staged before the switch."""
    w = review_block_world(render, tmp_path / "row")
    try:
        _remote_execute(w)
        w.tick()
        assert w.executes() == 0 and w.queued() == [] and w.repairs() == [] and w.holds("repair-remote")
    finally:
        w.close()
    w = review_block_world(render, tmp_path / "staged")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        _remote_execute(w)
        w.tick()
        assert w.executes() == 0 and len(w.queued()) == 1 and w.holds("repair-remote"), w.reasons()
    finally:
        w.close()


def test_receipt_cannot_bind_a_foreign_block_of_the_same_head(render, tmp_path):
    """Another writer's block of the same reviewed head, on top of the source's attest commit,
    proves nothing even when the receipt and both checkouts point at it."""
    w = review_block_world(render, tmp_path)
    try:
        receipt = json.loads(w.receipt_path().read_text())
        attest = receipt["attest_commit"]
        shown = _git(w.out, "show", "--format=", "--unified=0", attest, "--", ".process-work/journal/").stdout
        [own] = [ln[1:] for ln in shown.splitlines() if ln.startswith("+REVIEW")]
        [shard] = [ln[6:] for ln in shown.splitlines() if ln.startswith("+++ b/")]
        foreign = own.replace("round=1", "round=2")
        assert foreign != own
        with open(w.out / shard, "a", encoding="utf-8") as fh:
            fh.write(foreign + "\n")
        _git(w.out, "add", "-A")
        _git(w.out, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", "review: foreign")
        _git(w.out, "push", "-q", "origin", RB)
        tip = _git(w.out, "rev-parse", "HEAD").stdout.strip()
        w.receipt_path().write_text(json.dumps({**receipt, "attest_commit": tip}))
        w.tick()
        assert w.executes() == 0 and w.repairs() == [] and w.holds("block-unproven"), w.reasons()
    finally:
        w.close()


def test_non_object_handoff_receipt_holds_and_tick_continues(render, tmp_path):
    """A receipt that is valid JSON but no object holds `block-unproven`; the tick goes on."""
    w = review_block_world(render, tmp_path)
    try:
        w.receipt_path().write_text("[]")
        w.d.chain(w.out)  # never raises
        assert w.executes() == 0 and w.repairs() == [] and w.holds("block-unproven"), w.reasons()
    finally:
        w.close()


def test_review_repair_retries_after_queue_conflict_is_removed(render, tmp_path):
    """A queue refusal (an equal entry of another route) spends nothing: once that entry is
    gone, the same block is repaired once."""
    w = review_block_world(render, tmp_path)
    try:
        assert w.d.queue_add(w.out, issue=7, phase="execute", tier=2, branch=RB, fix=True)
        w.tick(drain=False)
        assert w.repairs() == [] and len(w.queued()) == 1 and "source" not in w.queued()[0]
        w.d._queue_save(w.out, [e for e in w.d.queue_load(w.out) if e.get("branch") != RB])
        w.tick()
        assert w.executes() == 1 and len(w.repairs()) == 1
    finally:
        w.close()


def _remote_codex_fix(w):
    """The fix cell pinned to the Codex harness, whose own variant runs `execute` remotely; the
    base policy's execute route stays local."""
    local = w.out / "docs/process/model-policy.local.json"
    data = json.loads(local.read_text())
    cell = {"model": "gpt-6-sol", "harness": "codex"}
    data["default"] = {"fix": cell}
    data["tiers"] = {t: {"fix": cell} for t in ("0", "1", "2", "3")}
    local.write_text(json.dumps(data))
    (w.out / w.d.CODEX_LOCAL_POLICY).write_text(json.dumps({"phases": {"execute": {"remote": True}}}))
    _exclude = _common(w.out) / "info" / "exclude"
    with open(_exclude, "a", encoding="utf-8") as fh:
        fh.write(w.d.CODEX_LOCAL_POLICY + "\n")


def _no_fix_record(w) -> bool:
    found = w.d._load_record(w.out, RB)
    return found is None or found[1].get("phase") != "execute"


def test_review_repair_holds_when_the_selected_harness_is_remote(render, tmp_path):
    """The route `start` would select (the fix cell's harness and that harness's own
    `phases.execute`) decides: remote holds `repair-remote` — at the row, and for a fix staged
    before the switch — and no runner is called."""
    w = review_block_world(render, tmp_path / "row")
    try:
        _remote_codex_fix(w)
        assert not w.d.phase_policy(w.d.load_policy(w.out), "execute")["remote"]  # the base stays local
        w.tick()
        assert w.holds("repair-remote") and w.queued() == [] and w.repairs() == [] and _no_fix_record(w), w.reasons()
    finally:
        w.close()
    w = review_block_world(render, tmp_path / "staged")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        _remote_codex_fix(w)
        w.tick()
        assert w.holds("repair-remote") and len(w.queued()) == 1 and _no_fix_record(w), w.reasons()
    finally:
        w.close()


def test_review_repair_requires_the_attest_commit_recorded_in_intent(render, tmp_path):
    """A commit with the same parent and the same attestation content, but not the one the
    committed intent recorded, is no proof — even when the receipt, origin and the checkout all
    name it."""
    w = review_block_world(render, tmp_path)
    try:
        receipt = json.loads(w.receipt_path().read_text())
        attest = receipt["attest_commit"]
        _git(w.out, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "--amend", "-m", "attest: twin")
        twin = _git(w.out, "rev-parse", "HEAD").stdout.strip()
        assert twin != attest and _git(w.out, "rev-parse", f"{twin}^").stdout == _git(w.out, "rev-parse",
                                                                                       f"{attest}^").stdout
        _git(w.out, "push", "-q", "-f", "origin", f"{twin}:refs/heads/{RB}")
        w.receipt_path().write_text(json.dumps({**receipt, "attest_commit": twin}))
        w.tick()
        assert w.executes() == 0 and w.repairs() == [] and w.holds("block-unproven"), w.reasons()
    finally:
        w.close()
