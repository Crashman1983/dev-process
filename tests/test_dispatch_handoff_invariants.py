"""v2.135 B2 (from spike S1): I1/I2 at the handoff seam, proven through chain/drain/`dispatch stop`.

Real records, real queue, real `start` with a fake worker command (each launch appends one line
to a file). A kill is a BaseException no handler on the path catches. Every case runs twice:
armed (`autopilot.repair`) it must hold the invariant; disarmed it must reproduce the base."""
import datetime as dt
import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_dispatch import Q_BLOCK, Q_PLAN_TEXT, _fake_command, _load_dispatch, _repo
from test_dispatch_launch_seam import lab as lab  # noqa: F401  (AC-12 of the continue stream)


class Kill(BaseException):
    """A process death at this point: no except/finally on the path writes state for it."""


@pytest.fixture(params=[False, True], ids=["base", "armed"])
def world(request, render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "h", "modules": {}})
    _repo(out)
    launches = tmp_path / "launches"
    _fake_command(out, f'echo "$PROCESS_PHASE $PROCESS_WORKER $$" >> {launches}\nexec sleep 30\n')
    if request.param:
        pol = out / "docs/process/model-policy.json"
        data = json.loads(pol.read_text())
        data["autopilot"] = {"repair": True}
        pol.write_text(json.dumps(data))
    d = _load_dispatch(out)
    assert d.start(out, issue=5, phase="execute", tier=2, branch="b5", title=None, dry_run=False) == 0
    # the run's own worker reports (a current reporter stamps its PROCESS_RUN_ID, v2.142): written
    # in the start second, an id-less line would read as the predecessor's and is never lent
    d._report.write_report(out, "pushed", issue=5, note="", worker="b5",
                           run_id=d._load_record(out, "b5")[1].get("run_id"))
    for name, value in (("work_complete_on_origin", True), ("new_code_on_origin", True),
                        ("_tip_on_origin", "a" * 40), ("rebuild_needs_plan_review", []),
                        ("review_conflict", None)):
        monkeypatch.setattr(d, name, lambda *_a, _v=value, **_k: _v)
    w = World(d, out, launches, request.param, pytest.MonkeyPatch())
    yield w
    w.mp.undo()
    w.kill_workers()


class World:
    def __init__(self, d, out, launches, armed, monkeypatch):
        self.d, self.out, self.launches, self.armed, self.mp = d, out, launches, armed, monkeypatch

    def set_autopilot(self, block: dict) -> None:
        pol = self.out / "docs/process/model-policy.json"
        data = json.loads(pol.read_text())
        data["autopilot"] = block
        pol.write_text(json.dumps(data))

    def lines(self):
        return self.launches.read_text().splitlines() if self.launches.exists() else []

    def reviews(self) -> int:
        return sum(1 for ln in self.lines() if ln.startswith("review b5 "))

    def kill_workers(self):
        for ln in self.lines():
            try:
                os.killpg(int(ln.split()[-1]), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, ValueError):
                pass
        time.sleep(0.3)

    def live_review(self) -> bool:
        return any(r["branch"] == "b5" and r["phase"] == "review" and r["alive"] for r in self.d.records(self.out))

    def owner_stop(self) -> int:
        return self.d.main(["--root", str(self.out), "stop", "b5"])

    def tick(self):
        try:
            return self.d.chain(self.out)
        finally:
            time.sleep(1.0)  # a launched fake worker writes its line asynchronously

    def holds(self, reason=None):
        return [h for h in self.d.open_holds(self.out) if reason is None or h.get("reason") == reason]

    def wrap(self, name, before=None, after=None, once=True):
        real = getattr(self.d, name)
        fired = []

        def wrapper(*a, **kw):
            if once and fired:
                return real(*a, **kw)
            if before and before(*a, **kw):
                fired.append(1)
                raise Kill(name)
            rv = real(*a, **kw)
            if after:
                verdict = after(rv, *a, **kw)
                if verdict is not False and verdict is not None:
                    fired.append(1)
                if verdict == "kill":
                    raise Kill(name)
            return rv
        self.mp.setattr(self.d, name, wrapper)
        return fired


def _queued(w):
    return [e for e in w.d.queue_load(w.out) if e.get("branch") == "b5"]


# --- I1: no launch after a recorded stop or veto ---------------------------------------------

def test_i1_stop_after_handoff_before_drain(world):
    """Pause point: successor queued, source retired, drain not yet run (or refused for hours)."""
    w = world
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    assert len(_queued(w)) == 1 and w.reviews() == 0
    rc = w.owner_stop()
    w.mp.undo()
    w.tick()
    if w.armed:
        assert rc == 0 and w.reviews() == 0 and _queued(w) == []
    else:  # base: `stop` finds no record (exit 2), the entry survives, the successor launches
        assert rc == 2 and w.reviews() == 1


def test_i1_stop_between_source_removal_and_enqueue(world):
    """Pause point: the chain's own stop of the source returned; the owner stops the branch."""
    w = world
    rcs = []

    def owner_stop_now(rv, *_a, **_k):
        t = threading.Thread(target=lambda: rcs.append(w.owner_stop()))
        t.start()
        t.join(1.5)  # armed: blocks on the queue lock the handoff holds
        w.thread = t
        return True
    w.wrap("_stop", after=owner_stop_now)
    w.tick()
    w.thread.join(30)
    time.sleep(0.3)
    if w.armed:  # either cancelled before launch, or launched first and stopped by the owner
        assert rcs == [0] and not w.live_review() and _queued(w) == []
    else:
        assert rcs == [2] and w.live_review()


def test_i1_owner_stop_and_restart_between_judgement_and_stop(world):
    """Pause point: after the judgement, before the chain stops the source. The owner stops the
    branch and starts a fresh session on it."""
    w = world
    real_offer = w.d._chain_offer

    def offer(state):
        assert w.owner_stop() == 0
        assert w.d.start(w.out, issue=5, phase="execute", tier=2, branch="b5", title=None, dry_run=False) == 0
        return real_offer(state)
    w.mp.setattr(w.d, "_chain_offer", offer)
    w.tick()
    alive = {r["phase"] for r in w.d.records(w.out) if r["branch"] == "b5" and r["alive"]}
    # the replacement lives, no stale successor — armed (the handoff's re-read) and, since v2.142
    # (C4: the chain's stop takes the run it judged), unarmed too: the base stopped the replacement
    assert w.reviews() == 0 and alive == {"execute"}


def test_i1_veto_after_handoff_before_drain(world):
    """Pause point: successor queued, source retired; the owner vetoes before the drain."""
    w = world
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    oq = w.d._owner_questions()
    w.mp.undo()
    w.mp.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState("plan", (), False, True))
    w.tick()
    if w.armed:
        assert w.reviews() == 0 and w.holds("owner-veto")
    else:
        assert w.reviews() == 1


def test_i1_unreadable_veto_holds(world):
    w = world
    if not w.armed:
        pytest.skip("armed-only: the base reads no veto at launch")
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    oq = w.d._owner_questions()
    w.mp.setattr(oq, "veto_state", lambda *_a, **_k: "the own plans cannot be read")
    w.tick()
    assert w.reviews() == 0 and w.holds("owner-veto")


# --- I2: at most one launch per transition ----------------------------------------------------

def _second_tick_after_worker_death(w):
    w.mp.undo()
    w.kill_workers()  # worst case: the first worker already exited
    w.tick()
    w.tick()


def test_i2_kill_after_spawn_before_record(world):
    w = world
    w.wrap("_write_record", before=lambda _root, _b, rec: rec.get("phase") == "review")
    with pytest.raises(Kill):
        w.tick()
    assert w.reviews() == 1
    _second_tick_after_worker_death(w)
    if w.armed:
        assert w.reviews() == 1 and w.holds("attempting")
    else:
        assert w.reviews() == 2


def test_i2_kill_after_record_before_queue_removal(world):
    w = world
    w.wrap("settle", before=lambda _root, source, _scope, kind="idle", **_k: source == "drain" and kind == "advance")
    with pytest.raises(Kill):
        w.tick()
    assert w.reviews() == 1
    _second_tick_after_worker_death(w)
    if w.armed:
        assert w.reviews() == 1 and _queued(w) == []
    else:
        assert w.reviews() == 2


def test_i2_start_error_after_spawn(world):
    """Not a crash: `start` raises after the runner started (here: the record write fails)."""
    w = world

    def failing(_root, _b, rec):
        if rec.get("phase") == "review":
            raise OSError("disk full (fixture)")
        return False
    w.wrap("_write_record", before=failing)
    w.tick()
    assert w.reviews() == 1
    _second_tick_after_worker_death(w)
    if w.armed:
        assert w.reviews() == 1 and w.holds("attempting")
    else:
        assert w.reviews() == 2


@pytest.mark.parametrize("how", ["refused", "raised"])
def test_i2_failure_before_spawn_retries(world, how):
    """A start that fails before invoking any runner certainly did not launch: no `attempt`
    stays, no hold, and the next tick launches exactly once."""
    w = world
    if how == "refused":
        w.mp.setattr(w.d, "lane_verdict", lambda *_a, **_k: "held (fixture)")
        w.tick()
    else:
        def boom(*_a, **_k):
            raise OSError("worktree sync failed (fixture)")
        w.mp.setattr(w.d, "sync_worktree", boom)
        w.tick()
    assert w.reviews() == 0
    [entry] = _queued(w)
    assert "attempt" not in entry and not w.holds("attempting")
    w.mp.undo()
    w.tick()
    assert w.reviews() == 1 and _queued(w) == []


def test_i2_two_ticks_one_launch(world):
    w = world
    w.tick()
    w.tick()
    assert w.reviews() == 1


# --- crash sweep over the armed sequence: never two launches, never a silent end --------------

# point: (function, kill-after predicate, expected launches, expected hold or None)
ARMED_POINTS = {
    "entry-saved": ("_queue_save", lambda rv, _root, entries: any(e.get("source") and "attempt" not in e
                                                                  for e in entries) and "kill", 1, None),
    "source-retired": ("_stop", lambda rv, *_a, **_k: "kill", 1, None),
    "attempt-saved": ("_queue_save", lambda rv, _root, entries: any("attempt" in e for e in entries) and "kill",
                      0, "attempting"),
    "record-written": ("_remember_issue", lambda rv, *_a, **_k: "kill", 1, None),
}


@pytest.mark.parametrize("point", ARMED_POINTS)
def test_crash_sweep(world, point):
    w = world
    if not w.armed:
        pytest.skip("the sweep follows the armed write sequence")
    name, after, launches, hold = ARMED_POINTS[point]
    w.wrap(name, after=after)
    with pytest.raises(Kill):
        w.tick()
    _second_tick_after_worker_death(w)
    assert w.reviews() == launches
    if hold:
        assert w.holds(hold)  # an unknown outcome is held, never relaunched
    else:
        assert _queued(w) == []


def test_base_crash_between_stop_and_enqueue_is_a_silent_end(world):
    """Liveness, not I1/I2: the base removes the source before it queues the successor."""
    w = world
    if w.armed:
        pytest.skip("armed: covered by the sweep (entry-saved, source-retired)")
    w.wrap("queue_add", before=lambda *_a, **_k: True)
    with pytest.raises(Kill):
        w.tick()
    w.mp.undo()
    w.tick()
    assert w.reviews() == 0 and _queued(w) == [] and not w.d.records(w.out)
    assert not [h for h in w.holds() if "b5" in json.dumps(h)]


# --- B2: owner effects, the pre-spawn veto window, the veto lock, rollback, unlisted states ----

ASKED = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
VETOED = ASKED + dt.timedelta(hours=2)
B5_PLAN = ".process-work/plans/2026-12-09-b5.md"


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _ask_in_b5(w):
    """A real proceeded owner question in b5's own plan, asked by its execute session."""
    wt = Path(w.d._load_record(w.out, "b5")[1]["worktree"])
    (wt / B5_PLAN).parent.mkdir(parents=True, exist_ok=True)
    (wt / B5_PLAN).write_text(Q_PLAN_TEXT.replace("#7", "#5"))
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "plan")
    oq = w.d._owner_questions()
    assert oq.ask(wt, B5_PLAN, Q_BLOCK.encode(), now=ASKED) == 0
    return oq, wt, _git(wt, "log", "-1", "--format=%s").rsplit("=", 1)[1]


def _executes(w) -> int:
    return sum(1 for ln in w.lines() if ln.startswith("execute b5 "))


def test_i1_owner_effect_stop_between_retire_and_enqueue(world):
    """Owner effects (`_requeue`: veto return, proceed) go through the same handoff step: the
    owner's stop between the session's retirement and its successor's enqueue wins."""
    w = world
    rec = w.d._load_record(w.out, "b5")[1]
    ctx = SimpleNamespace(root=w.out, record=rec, issue=5, worktree=Path(rec["worktree"]))
    rcs = []

    def owner_stop_now(rv, *_a, **_k):
        t = threading.Thread(target=lambda: rcs.append(w.owner_stop()))
        t.start()
        t.join(1.5)  # armed: blocks on the queue lock the handoff step holds
        w.thread = t
        return True
    w.wrap("_stop", after=owner_stop_now)
    w.d._owner_questions()._requeue(ctx, w.d, "execute", "Owner veto q=0123456789: redo the execute phase.")
    w.thread.join(30)
    w.mp.undo()
    w.tick()
    if w.armed:
        assert rcs == [0] and _executes(w) == 1 and _queued(w) == []
    else:  # base: the stop finds no record (exit 2) and the successor queued after it launches
        assert rcs == [2] and _executes(w) == 2


def test_i1_veto_between_launch_gate_and_spawn(world):
    """A real owner veto that lands after the drain's gate (here: after the worktree sync)
    stops the launch under the branch lock; the entry is replaced by the veto's phase, and
    that rework then launches."""
    w = world
    oq, wt, qid = _ask_in_b5(w)
    res = []

    def veto_now(rv, *_a, **_k):
        t = threading.Thread(target=lambda: res.append(oq.veto(w.out, qid, b"no, by name", now=VETOED)))
        t.start()
        w.thread = t
        deadline = time.monotonic() + 60  # a lock-order mistake fails here instead of hanging
        while not _git(wt, "log", "-1", "--format=%s").startswith("decision: veto"):
            assert t.is_alive() and time.monotonic() < deadline
            time.sleep(0.1)
        # committed; its own return (armed) waits for the queue lock this drain holds
        return True
    w.wrap("sync_worktree", after=veto_now)
    w.tick()
    w.thread.join(60)
    assert res == [0]
    if not w.armed:  # base: nothing rechecks the veto at launch
        assert w.reviews() == 1
        return
    assert w.reviews() == 0 and w.holds("owner-veto")
    [entry] = _queued(w)
    assert entry["phase"] == "execute" and f"q={qid}" in entry["brief"]
    w.mp.undo()
    w.tick()
    assert w.reviews() == 0 and _executes(w) == 2 and _queued(w) == []


@pytest.mark.parametrize("flag", ["repair", "execute_publish"])
def test_veto_commits_under_the_branch_lock(world, flag):
    w = world
    w.set_autopilot({flag: True} if w.armed else {})
    oq, _wt, qid = _ask_in_b5(w)
    done = []
    with w.d._review_slot_lock(w.out, "b5"):
        t = threading.Thread(target=lambda: done.append(oq.veto(w.out, qid, b"no", now=VETOED)))
        t.start()
        t.join(1.5)
        blocked = t.is_alive()
    t.join(60)
    assert done == [0] and blocked == w.armed


def test_rollback_before_drain_holds_the_marked_successor(world):
    """B1 finding 2: the flag goes off after the armed handoff committed, before the drain."""
    w = world
    if not w.armed:
        pytest.skip("the rollback disarms an armed handoff")
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    assert len(_queued(w)) == 1
    w.mp.undo()
    w.set_autopilot({})
    w.tick()
    w.tick()
    assert w.reviews() == 0 and w.holds("handoff-unarmed") and len(_queued(w)) == 1


@pytest.mark.parametrize("point, hold", [("entry-saved", "handoff-unarmed"), ("source-retired", "handoff-unarmed"),
                                         ("attempt-saved", "attempting")])
def test_rollback_at_each_handoff_write(world, point, hold):
    """Killed at a write of the armed sequence, then the flag goes off: the marked entry holds,
    never launches as a legacy entry."""
    w = world
    if not w.armed:
        pytest.skip("follows the armed write sequence")
    name, after, _launches, _hold = ARMED_POINTS[point]
    w.wrap(name, after=after)
    with pytest.raises(Kill):
        w.tick()
    w.mp.undo()
    w.kill_workers()
    w.set_autopilot({})
    w.tick()
    w.tick()
    assert w.reviews() == 0 and w.holds(hold)


def test_unlisted_state_another_session_on_the_branch_holds(world):
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    assert w.d.start(w.out, issue=5, phase="execute", tier=2, branch="b5", title=None, dry_run=False) == 0
    w.kill_workers()  # the hand-started session ended: still not the handoff's source
    w.tick()
    assert w.reviews() == 0 and w.holds("handoff-unknown")


def test_a_source_without_its_worktree_holds_the_veto_probe(world):
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    path = w.d._queue_path(w.out)
    rows = json.loads(path.read_text())
    assert len(rows) == 1 and "source" in rows[0]  # the handoff's bound successor
    rows[0]["source"]["worktree"] = str(w.out.parent / "gone")
    path.write_text(json.dumps(rows))
    w.tick()
    assert w.reviews() == 0 and w.holds("owner-veto")


def test_a_tagged_intent_recovers_by_its_launch_id(world):
    """`start --enqueue`: a kill after the record write, before the entry's removal. Armed, the
    record carrying the intent's id proves the launch; the base holds `attempting`."""
    w = world
    payload = {"issue": 6, "phase": "plan", "tier": 1, "refs": [], "branch": "b6",
               **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
               **{k: None for k in ("title", "harness", "cls", "track", "over_wip", "brief", "umbrella", "part")}}
    assert w.d._enqueue_start(w.out, payload) == 0
    w.wrap("settle", before=lambda _root, source, scope, kind="idle", **_k: (
        source == "drain" and kind == "advance" and scope.startswith("queue:") and "/" not in scope))
    with pytest.raises(Kill):
        w.d.drain(w.out, True)
    w.mp.undo()
    w.d.drain(w.out, True)
    plans = sum(1 for ln in w.lines() if ln.startswith("plan b6 "))
    left = [e for e in w.d.queue_load(w.out) if "intent" in e]
    assert plans == 1
    if w.armed:
        assert left == [] and not w.holds("attempting")
    else:
        assert left and w.holds("attempting")


def test_a_tmux_failure_after_the_spawn_mark_holds(world):
    """Spawn marks on the tmux runner: a window reported as not made may still run — held."""
    w = world
    if not w.armed:
        pytest.skip("armed: the spawn mark")
    pol = w.out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["runner"] = "tmux"
    pol.write_text(json.dumps(data))
    w.mp.setattr(w.d, "_tmux_start", lambda *_a, **_k: (None, "tmux said no (fixture)"))
    w.tick()
    w.tick()
    assert w.holds("attempting") and "attempt" in _queued(w)[0]


# --- B2 code review round 1 ------------------------------------------------------------------

def test_stop_with_a_damaged_queue_keeps_the_source_until_it_can_cancel(world):
    """R1-1: a successor is staged, its source not retired (killed between the two writes), and
    the queue gets damaged. `dispatch stop` cannot cancel the successor, so it keeps the source
    and fails; once the queue is repaired, a second stop cancels both — nothing launches."""
    w = world
    if not w.armed:
        pytest.skip("armed: stop takes the queue lock")
    name, after, _n, _h = ARMED_POINTS["entry-saved"]
    w.wrap(name, after=after)
    with pytest.raises(Kill):
        w.tick()
    w.mp.undo()
    w.kill_workers()
    path = w.d._queue_path(w.out)
    good = path.read_text()
    path.write_text("{not json")
    assert w.owner_stop() != 0
    assert w.d._load_record(w.out, "b5") is not None  # the source stands: the stop said so
    path.write_text(good)  # the queue is repaired
    w.mp.setattr(w.d, "chain", w.d.drain)  # the drain alone: the source still stands, the gate waits
    w.tick()
    w.mp.undo()
    assert w.reviews() == 0
    assert w.owner_stop() == 0
    w.tick()
    assert w.reviews() == 0 and _queued(w) == [] and w.d._load_record(w.out, "b5") is None


def test_stop_cancels_a_tagged_start_without_a_branch(world):
    """R1-2: `start --enqueue` without `--branch` runs on the issue's branch; a stop of that
    branch cancels it."""
    w = world
    if not w.armed:
        pytest.skip("armed: the stop cancels queued work")
    payload = {"issue": 5, "phase": "execute", "tier": 2, "refs": [],
               **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
               **{k: None for k in ("branch", "title", "harness", "cls", "track", "over_wip", "brief", "umbrella",
                                    "part")}}
    assert w.d._enqueue_start(w.out, payload) == 0
    assert w.owner_stop() == 0
    assert [e for e in w.d.queue_load(w.out) if "intent" in e] == []
    w.d.drain(w.out, True)
    assert _executes(w) == 1  # the fixture's own start only


def test_a_veto_return_after_a_cancelling_stop_queues_nothing(world):
    """R1-2: the veto commits, then — before its return is queued — the owner's stop cancels the
    branch's staged successor. The return is not queued over that stop."""
    w = world
    if not w.armed:
        pytest.skip("armed: the return is authorized under the queue lock")
    oq, _wt, qid = _ask_in_b5(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()  # the successor is staged, the source retired: no record
    assert len(_queued(w)) == 1 and w.d._load_record(w.out, "b5") is None
    real = oq._enqueue_return

    def stop_first(*a, **kw):
        assert w.owner_stop() == 0  # cancels the staged successor
        return real(*a, **kw)
    w.mp.setattr(oq, "_enqueue_return", stop_first)
    assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
    w.mp.undo()
    assert _queued(w) == []
    w.tick()
    assert _executes(w) == 1 and w.reviews() == 0


def _stage_review(w):
    """Successor staged and its source retired; the drain has not run yet."""
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    [entry] = _queued(w)
    return entry


def test_the_launch_gate_holds_on_a_steward_hold_after_the_handoff(world):
    """R1-3: the steward holds the branch after the handoff retired its source."""
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    _stage_review(w)
    w.d._report.write_report(w.out, "blocked", issue=5, note="hold: owner asked to wait", worker="b5",
                             by="steward")
    w.tick()
    assert w.reviews() == 0 and w.holds("launch-held") and len(_queued(w)) == 1


def test_the_launch_gate_holds_on_a_switched_source_worktree(world):
    """R1-3: the source worktree now sits on another branch — its plans and vetoes are not b5's."""
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    entry = _stage_review(w)
    _git(entry["source"]["worktree"], "checkout", "-q", "-b", "elsewhere")
    w.mp.setattr(w.d, "sync_worktree", lambda *_a, **_k: None)  # the launch itself is not judged here
    w.tick()
    assert w.reviews() == 0 and w.holds("launch-held")


def test_a_veto_after_a_staged_review_leaves_one_successor(world):
    """R1-4: killed after staging the review (source kept), then a real veto: the veto's return
    replaces the staged review — one successor for the source, launched once."""
    w = world
    if not w.armed:
        pytest.skip("armed: the handoff step")
    oq, _wt, qid = _ask_in_b5(w)
    name, after, _n, _h = ARMED_POINTS["entry-saved"]
    w.wrap(name, after=after)
    with pytest.raises(Kill):
        w.tick()
    w.mp.undo()
    w.kill_workers()
    assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
    for _ in range(3):
        w.tick()
    assert w.reviews() == 0 and _executes(w) == 2
    assert [e["phase"] for e in _queued(w)] == []


def test_arming_repair_mid_tick_keeps_the_successor(world):
    """R1-6: the chain retires the source the legacy way (repair off), then the flag is armed
    before its queue step: the successor is still queued."""
    w = world
    if w.armed:
        pytest.skip("starts disarmed")
    real = w.d.stop

    def stop_then_arm(*a, **kw):
        rc = real(*a, **kw)
        w.set_autopilot({"repair": True})
        return rc
    w.mp.setattr(w.d, "stop", stop_then_arm)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    assert [e["phase"] for e in _queued(w)] == ["review"]


@pytest.mark.parametrize("effect", ["veto", "proceed"])
def test_owner_effect_through_the_chain_with_a_stop_at_the_retirement(world, effect):
    """R1-12: an owner effect run by the chain tick (not called directly) goes through the
    handoff step; the owner's stop at the source's retirement wins over its successor."""
    w = world
    w.kill_workers()  # the effect rows judge an ended session
    oq = w.d._owner_questions()
    brief = "Owner veto q=0123456789: redo the execute phase."
    if effect == "veto":
        w.mp.setattr(w.d, "open_owner_veto", lambda *_a, **_k: True)
        w.mp.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState("execute", (), False, True))
        w.mp.setattr(oq, "return_brief", lambda _v: brief)
    else:
        w.d._report.write_report(w.out, "blocked", issue=5, note="which name?", worker="b5",  # the worker's own
                                 blocked_class="decision", run_id=w.d._load_record(w.out, "b5")[1].get("run_id"))
        w.mp.setattr(w.d, "reversible_owner_questions_only", lambda *_a, **_k: True)
        w.mp.setattr(oq, "proceed_state", lambda *_a, **_k: oq.ProceedState("resume", "0123456789"))
        w.mp.setattr(oq, "_proceeded_option", lambda *_a, **_k: "A")
    rcs = []

    def owner_stop_now(rv, *_a, **_k):
        t = threading.Thread(target=lambda: rcs.append(w.owner_stop()))
        t.start()
        t.join(1.5)  # armed: blocks on the queue lock the handoff step holds
        w.thread = t
        return True
    w.wrap("_stop", after=owner_stop_now)
    w.tick()
    w.thread.join(30)
    time.sleep(0.3)
    live = [r for r in w.d.records(w.out) if r["branch"] == "b5" and r["alive"]]
    if w.armed:  # cancelled before its launch, or launched first and stopped by the owner
        assert rcs == [0] and _queued(w) == [] and live == []
    else:  # base: the stop finds no record (exit 2) and the effect's successor runs on
        assert rcs == [2] and [r["phase"] for r in live] == ["execute"]


# --- B2 code review round 2 ------------------------------------------------------------------

def test_crash_sweep_stop_while_disarmed_then_rearm(world):
    """R2-1: killed after staging the successor (source kept); the flag goes off, the owner
    stops the branch, the flag comes back. The marked row is cancelled by that stop under the
    queue lock whatever the flag says — nothing launches after it."""
    w = world
    if not w.armed:
        pytest.skip("follows the armed write sequence")
    name, after, _n, _h = ARMED_POINTS["entry-saved"]
    w.wrap(name, after=after)
    with pytest.raises(Kill):
        w.tick()
    w.mp.undo()
    w.kill_workers()
    w.set_autopilot({})
    assert w.owner_stop() == 0
    assert _queued(w) == [] and w.d._load_record(w.out, "b5") is None
    w.set_autopilot({"repair": True})
    w.tick()
    w.tick()
    assert w.reviews() == 0 and _queued(w) == []


def test_a_second_veto_without_a_record_replaces_the_first_return(world):
    """R2-2: no record (the successor staged, its source retired, then cancelled); a first veto
    queues its return, marked; a second veto on the branch commits while that return waits.
    The drain's launch gate reads both: the first return is replaced, never launched, and the
    rework that runs carries both vetoes."""
    w = world
    if not w.armed:
        pytest.skip("armed: the return is marked")
    oq, wt, q1 = _ask_in_b5(w)
    second = Q_BLOCK.replace("Which list order does the overview use?", "Which colour does the badge use?")
    assert oq.ask(wt, B5_PLAN, second.encode(), now=ASKED) == 0
    q2 = _git(wt, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    assert q2 != q1
    _stage_review(w)
    assert w.owner_stop() == 0 and _queued(w) == [] and w.d._load_record(w.out, "b5") is None
    assert oq.veto(w.out, q1, b"no, by name", now=VETOED) == 0
    [first] = _queued(w)
    assert first.get("launch_id") and first["source"]["worktree"] == str(wt) and f"q={q1}" in first["brief"]
    assert oq.veto(w.out, q2, b"no, blue", now=VETOED) == 0
    assert [e["brief"] for e in _queued(w)] == [first["brief"]]  # the second return was not added
    w.tick()
    assert _executes(w) == 1 and w.holds("owner-veto")  # held at the gate, not launched
    [fresh] = _queued(w)
    assert f"q={q1}" in fresh["brief"] and f"q={q2}" in fresh["brief"]
    w.tick()
    assert _executes(w) == 2 and _queued(w) == []


def test_stop_preserves_rows_it_cannot_resolve_and_refuses(world, monkeypatch):
    """R2-3: a branchless queued start whose branch cannot be told (an unreadable umbrella
    policy) is never deleted by a stop; the stop refuses visibly and the source stands."""
    w = world
    if not w.armed:
        pytest.skip("armed: the stop cancels queued work")
    w.d.queue_add(w.out, issue=9, phase="plan", tier=1, branch=None)
    w.d.queue_add(w.out, issue=8, phase="plan", tier=1, branch="b8")
    before = w.d._queue_path(w.out).read_bytes()

    def unreadable(*_a, **_k):
        raise w.d._umbrella.PolicyError("umbrella policy unreadable (fixture)")
    monkeypatch.setattr(w.d, "_umbrella_binding", unreadable)
    assert w.owner_stop() == 1
    assert w.d._queue_path(w.out).read_bytes() == before
    assert w.d._load_record(w.out, "b5") is not None
    monkeypatch.undo()
    assert w.owner_stop() == 0
    assert sorted(e["issue"] for e in w.d.queue_load(w.out)) == [8, 9]


def _decision_block_in_b5(w):
    """b5's execute worker wrote a reversible owner question and reported `blocked --class
    decision` from its own checkout, with the environment dispatch gave it (PROCESS_WORKER,
    PROCESS_RUN_ID — an id-less line in the run's start second is never lent, C5a); then the
    session ended."""
    import sys
    wt = Path(w.d._load_record(w.out, "b5")[1]["worktree"])
    (wt / B5_PLAN).parent.mkdir(parents=True, exist_ok=True)
    (wt / B5_PLAN).write_text(Q_PLAN_TEXT.replace("#7", "#5") + Q_BLOCK)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "worker: a question for the owner")
    r = subprocess.run([sys.executable, str(w.out / "scripts/process/report.py"), "blocked", "--class", "decision",
                        "--issue", "5", "--note", "Owner choice"], cwd=wt,
                       env={**os.environ, "PROCESS_PHASE": "execute", "PROCESS_WORKER": "b5",
                            "PROCESS_RUN_ID": w.d._load_record(w.out, "b5")[1]["run_id"]},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    w.kill_workers()
    return wt


def test_owner_proceed_chain_then_drain_launches_the_resolved_block(world):
    """R2-8: owner-proceed converts the question and retires the parked session; the launch gate
    accepts the very block it resolved (bound report and conversion commit) — chain → drain,
    no stop in between — and the phase resumes once."""
    w = world
    wt = _decision_block_in_b5(w)
    w.tick()
    w.tick()
    assert _git(wt, "log", "-1", "--format=%s").startswith("decision: controller-proceeded q=")
    assert _executes(w) == 2 and _queued(w) == []
    assert not w.holds("launch-held")


def test_owner_proceed_still_holds_on_a_newer_block(world):
    """R2-8: the bound block is accepted; a newer `blocked` written after the conversion holds."""
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    _decision_block_in_b5(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    [entry] = _queued(w)
    assert entry["source"]["commit"] and entry["source"]["report"]
    time.sleep(1.1)  # a later epoch
    w.d._report.write_report(w.out, "blocked", issue=5, note="infra down", worker="b5", blocked_class="infra")
    w.tick()
    assert _executes(w) == 1 and w.holds("launch-held") and len(_queued(w)) == 1


def test_owner_proceed_bound_epoch_does_not_accept_a_steward_block(world):
    """R2-8: the binding accepts only the worker's own decision block it resolved — a steward
    block carrying the same epoch still holds."""
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    _decision_block_in_b5(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    [entry] = _queued(w)
    rep = {"state": "blocked", "epoch": entry["source"]["report"], "by": "steward", "branch": "b5",
           "phase": "execute", "class": "decision"}
    assert not w.d._resolved_block(entry["source"]["worktree"], "b5", entry["source"], rep,
                                   _git(entry["source"]["worktree"], "rev-parse", "HEAD"), [rep])


def test_stop_in_a_never_armed_project_with_an_unreadable_policy_is_the_base(world, monkeypatch):
    """R2-13 (with R3-1: an armed stop locks even over an empty queue, so the flag is read): never
    armed, no queue, an OS error on the policy — the read is swallowed and the stop is the base
    stop."""
    w = world
    if w.armed:
        pytest.skip("never armed")
    reads = []

    def unreadable(*_a, **_k):
        reads.append(1)
        raise PermissionError("model-policy.json: permission denied (fixture)")
    monkeypatch.setattr(w.d, "autopilot_settings", unreadable)
    assert w.owner_stop() == 0
    assert w.d._load_record(w.out, "b5") is None and reads


def test_stop_in_a_never_armed_project_with_queued_work_is_the_base(world, monkeypatch):
    """R2-13: never armed, unmarked queued work, an unreadable policy: the base stop; the
    queued row stays (base)."""
    w = world
    if w.armed:
        pytest.skip("never armed")
    w.d.queue_add(w.out, issue=9, phase="plan", tier=1, branch="b9")
    before = w.d._queue_path(w.out).read_bytes()

    def unreadable(*_a, **_k):
        raise PermissionError("model-policy.json: permission denied (fixture)")
    monkeypatch.setattr(w.d, "autopilot_settings", unreadable)
    assert w.owner_stop() == 0
    assert w.d._queue_path(w.out).read_bytes() == before


# --- B2 code review round 3 ------------------------------------------------------------------

def test_armed_stop_holds_the_queue_lock_over_an_empty_queue(world):
    """R3-1: the queue reads empty when the owner's stop begins; a tick's handoff runs while the
    stop retires the session. Armed, the stop holds the queue lock throughout: the handoff waits
    and then finds its source gone — nothing launches after the stop."""
    w = world
    if not w.armed:
        pytest.skip("armed: the stop takes the queue lock")
    assert _queued(w) == []
    real, qlock = w.d.stop, w.d._QueueLock
    at_lock, got_lock = threading.Event(), threading.Event()
    seen = {}

    class ObservedQueueLock(qlock):
        def __enter__(self):
            if threading.current_thread() is seen.get("tick"):
                at_lock.set()  # the tick's handoff is at the queue lock now
                got = super().__enter__()
                got_lock.set()
                return got
            return super().__enter__()

    def stop_with_a_handoff_racing(*a, **kw):
        t = threading.Thread(target=w.tick)
        seen["tick"] = t
        t.start()
        assert at_lock.wait(60)  # the handoff provably reached the lock
        # the stop holds the queue lock here: the tick cannot get it until the stop is done
        seen["blocked"] = not got_lock.wait(3)
        rc = real(*a, **kw)
        seen["blocked_through_stop"] = not got_lock.is_set()
        w.thread = t
        return rc
    w.mp.setattr(w.d, "_QueueLock", ObservedQueueLock)
    w.mp.setattr(w.d, "stop", stop_with_a_handoff_racing)
    assert w.owner_stop() == 0
    w.thread.join(60)
    w.mp.undo()
    assert seen["blocked"] is True and seen["blocked_through_stop"] is True
    assert w.reviews() == 0 and _queued(w) == [] and w.d._load_record(w.out, "b5") is None


def _ended_without_record(w):
    w.kill_workers()
    assert w.d.stop(w.out, "b5", force=True) == 0  # the base stop: the record goes, the queue stays


@pytest.mark.parametrize("kind", ["row", "intent"])
def test_an_unbound_row_meets_the_owner_veto(world, kind):
    """R3-2: an `execute` queued by hand (a plain row, or a tagged intent) before the owner
    vetoes: the veto defers to that queued work, and the drain holds it on the veto instead of
    launching it."""
    w = world
    oq, _wt, qid = _ask_in_b5(w)
    _ended_without_record(w)
    if kind == "row":
        w.d.queue_add(w.out, issue=5, phase="execute", tier=2, branch="b5")
    else:
        payload = {"issue": 5, "phase": "execute", "tier": 2, "refs": [], "branch": "b5",
                   **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
                   **{k: None for k in ("title", "harness", "cls", "track", "over_wip", "brief", "umbrella",
                                        "part")}}
        assert w.d._enqueue_start(w.out, payload) == 0
    assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
    if not w.armed:  # base: only a top-level row defers the return; nothing reads the veto at launch
        assert len(w.d.queue_load(w.out)) == (1 if kind == "row" else 2)
        w.d.drain(w.out, True)
        time.sleep(1.0)
        assert _executes(w) == 2
        return
    assert len(w.d.queue_load(w.out)) == 1  # deferred to the queued work
    w.d.drain(w.out, True)
    time.sleep(1.0)
    assert _executes(w) == 1 and w.holds("owner-veto") and len(w.d.queue_load(w.out)) == 1


def test_owner_proceed_same_second_second_block_holds(world):
    """R3-3: the proceed binds the exact report it resolved; a second decision block of the same
    worker and phase in the same second (the later row wins a tie) holds the launch."""
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    _decision_block_in_b5(w)
    w.mp.setattr(w.d, "drain", lambda *_a, **_k: 0)
    w.tick()
    w.mp.undo()
    [entry] = _queued(w)
    [first] = [r for r in w.d._report.read_reports(w.out) if r.get("worker") == "b5" and r["state"] == "blocked"]
    second = {k: v for k, v in first.items() if k != "host"}
    second["note"] = "a second question, same second"
    w.d._report._append_report(w.d._report.reports_path(w.out), second)
    assert entry["source"]["report"] == w.d.report_identity(first)
    w.tick()
    assert _executes(w) == 1 and w.holds("launch-held") and len(_queued(w)) == 1


def test_the_launch_gate_reads_a_published_steward_hold(world):
    """R3-4: a steward hold another host published (a fetched report ref) holds the launch."""
    w = world
    if not w.armed:
        pytest.skip("armed: the launch gate")
    _stage_review(w)
    row = {"worker": "b5", "state": "blocked", "epoch": int(time.time()) + 1, "by": "steward",
           "note": "hold: wait for the owner", "branch": "main", "phase": ""}
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=w.out, input=json.dumps(row) + "\n",
                          capture_output=True, text=True, check=True).stdout.strip()
    _git(w.out, "update-ref", "refs/process/reports/otherhost", blob)
    w.tick()
    assert w.reviews() == 0 and w.holds("launch-held") and len(_queued(w)) == 1


def test_a_veto_refuses_when_the_plan_changed_while_it_waited(world):
    """R3-5: the plan changes while the veto waits for the branch lock: the veto refuses and the
    plan keeps the change (no stale copy is committed over it)."""
    w = world
    if not w.armed:
        pytest.skip("armed: the veto takes the branch lock")
    oq, wt, qid = _ask_in_b5(w)
    done = []
    with w.d._review_slot_lock(w.out, "b5"):
        t = threading.Thread(target=lambda: done.append(oq.veto(w.out, qid, b"no, by name", now=VETOED)))
        t.start()
        t.join(2)
        assert t.is_alive()  # waiting for the lock
        path = wt / B5_PLAN
        path.write_text(path.read_text() + "\n- worker note written meanwhile\n")
        _git(wt, "add", "-A")
        _git(wt, "commit", "-qm", "worker: a note")
    t.join(60)
    text = (wt / B5_PLAN).read_text()
    assert done == [2] and "worker note written meanwhile" in text
    assert oq.find(oq.q_lines(text), qid).get("owner") is None
    assert _git(wt, "log", "-1", "--format=%s") == "worker: a note"


def test_a_never_armed_veto_with_an_unreadable_policy_is_recorded(world, monkeypatch):
    """R3-6: never armed, the policy cannot be read: the owner's veto is still recorded; the
    automatic return, whose authorization is unknown, is held, never queued."""
    w = world
    if w.armed:
        pytest.skip("never armed")
    oq, wt, qid = _ask_in_b5(w)
    _ended_without_record(w)

    def unreadable(*_a, **_k):
        raise PermissionError("model-policy.json: permission denied (fixture)")
    monkeypatch.setattr(oq._dispatch(), "autopilot_settings", unreadable)  # the module `veto` uses
    assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
    assert _git(wt, "log", "-1", "--format=%s") == f"decision: veto q={qid}"
    monkeypatch.undo()
    assert w.d.queue_load(w.out) == [] and w.holds("owner-veto-held")


# --- A3a: the `review.blocked` row's successor (`autopilot.repair_review`) --------------------

def _review_block(render, base):
    from test_dispatch_repair_rows import review_block_world
    return review_block_world(render, base)


def _rb_after_kill(w):
    """The process died: its patches are gone, the worker too; two later ticks with drain."""
    w.kill_workers()
    w.tick()
    w.tick()


def test_crash_sweep_review_block_source(render, tmp_path):
    """AC-11: a kill at each write of the review-block handoff — never two fix launches, and
    never a silent end: an unknown outcome or a consumed block without its entry is held."""
    from test_dispatch_repair_rows import RB
    points = {
        "entry-saved": ("_queue_save", lambda rv, _root, entries: any(
            e.get("source") and e.get("branch") == RB and "attempt" not in e for e in entries) and "kill", 1, None),
        "source-retired": ("_stop", lambda rv, *_a, **_k: "kill", 1, None),
        "attempt-saved": ("_queue_save", lambda rv, _root, entries: any("attempt" in e for e in entries) and "kill",
                          0, "attempting"),
        "record-written": ("_remember_issue", lambda rv, *_a, **_k: "kill", 1, None),
        "consumed-written": ("_repairs_append", lambda rv, *_a, **_k: "kill", 0, "repair-repeat"),
    }
    for point, (name, after, launches, hold) in points.items():
        w = _review_block(render, tmp_path / point)
        try:
            step = pytest.MonkeyPatch()
            fired = w.wrap(name, after=after, mp=step)
            with pytest.raises(Kill):
                w.tick()
            step.undo()
            assert fired, point
            _rb_after_kill(w)
            assert w.executes() == launches, (point, w.executes(), w.reasons())
            assert len(w.repairs()) == 1, point  # consumed once, before the entry
            if hold:
                assert w.holds(hold), (point, w.reasons())
            else:
                assert w.queued() == [], point
        finally:
            w.close()


RB_Q_PLAN = ".process-work/plans/2026-12-09-q.md"


def _review_block_with_a_question(render, base):
    """The review-block world whose branch carries a real proceeded owner question (asked
    before the review, so the block sits on top of it): a veto can then land at any pause."""
    from test_dispatch_repair_rows import RB, review_block_world
    asked = {}

    def ask(w):
        (w.out / RB_Q_PLAN).write_text(Q_PLAN_TEXT)
        _git(w.out, "add", "-A")
        _git(w.out, "commit", "-qm", "plan: the question")
        oq = w.d._owner_questions()
        # asked by the branch's execute session (its record is replaced by the review's later):
        # the question records its deciding phase, so a veto returns a real VetoState
        step = pytest.MonkeyPatch()
        step.setattr(oq, "_record", lambda _root, branch: {"branch": branch, "issue": 7, "phase": "execute"})
        try:
            assert oq.ask(w.out, RB_Q_PLAN, Q_BLOCK.encode(), now=ASKED) == 0
        finally:
            step.undo()
        assert "phase execute)" in (w.out / RB_Q_PLAN).read_text()
        asked["qid"] = _git(w.out, "log", "-1", "--format=%s").rsplit("=", 1)[1]
        _git(w.out, "push", "-q", "origin", RB)
    w = review_block_world(render, base, before_review=ask)
    oq = w.d._owner_questions()
    assert _rb_veto(w, oq) is False  # readable, and no veto yet — not a diagnostic
    return w, oq, asked["qid"]


def _rb_veto(w, oq):
    """The veto reader's verdict for the branch's fix, as the drain probes it."""
    from test_dispatch_repair_rows import RB
    probe = {"branch": RB, "worktree": str(w.out), "phase": "execute", "issue": 7, "plan_review": False}
    return oq.veto_state(w.out, probe, None, w.d._this())


def _a_real_veto(w, oq):
    state = _rb_veto(w, oq)
    assert isinstance(state, oq.VetoState), state  # a valid veto, not the unreadable fallback
    return state


def _lock_attempt(w, mp, suffix):
    """An event set inside the lock acquire: a thread registered in `who` calls `__enter__` on a
    lock file ending in `suffix` (the real attempt, before it blocks)."""
    cls = w.d._FileLock
    real = cls.__enter__
    who, seen = set(), threading.Event()

    def enter(self):
        if threading.current_thread() in who and str(self.path).endswith(suffix):
            seen.set()
        return real(self)
    mp.setattr(cls, "__enter__", enter)
    return who, seen


def _paused(w, name, act, mp):
    """At `name` (after it returns), run `act()` once — the deterministic pause."""
    real = getattr(w.d, name)
    fired = []

    def wrapper(*a, **kw):
        rv = real(*a, **kw)
        if not fired:
            fired.append(1)
            act()
        return rv
    mp.setattr(w.d, name, wrapper)
    return fired


def test_i1_stop_or_veto_at_each_pause_of_a_review_repair(render, tmp_path):
    """AC-11 (I1): the real `dispatch stop` and the real veto writer at each pause of the
    repair launch nothing — before the tick; between the judgement and the handoff; inside the
    locked handoff (after `consumed`, the stop waits for the locks); between the handoff and the
    drain; between the drain gate and the spawn. A later red report of the same phase holds the
    staged fix (R1)."""
    # before the tick: the stopped review is no source any more
    w = _review_block(render, tmp_path / "before")
    try:
        assert w.stop() == 0
        w.tick()
        w.tick()
        assert w.executes() == 0 and w.queued() == [] and w.repairs() == []
    finally:
        w.close()
    # between the judgement and the handoff: the stop wins, the handoff finds no source
    w = _review_block(render, tmp_path / "judged")
    try:
        step, rcs = pytest.MonkeyPatch(), []
        real = w.d.review_block_fix

        def stop_first(ctx):
            rcs.append(w.stop())
            return real(ctx)
        step.setattr(w.d, "review_block_fix", stop_first)
        w.tick()
        step.undo()
        w.tick()
        assert rcs == [0] and w.executes() == 0 and w.queued() == [] and w.repairs() == []
    finally:
        w.close()
    # inside the locked handoff: a stop started after `consumed` reaches the queue lock the
    # handoff holds (seen at its real acquire), waits, then cancels the queued fix
    w = _review_block(render, tmp_path / "locked")
    try:
        step, rcs, threads = pytest.MonkeyPatch(), [], []
        who, seen = _lock_attempt(w, step, "queue.lock")

        def race():
            t = threading.Thread(target=lambda: rcs.append(w.stop()))
            who.add(t)
            t.start()
            threads.append(t)
            assert seen.wait(60), "the stop never tried the queue lock"
            assert t.is_alive() and rcs == []  # it waits on the lock this handoff holds
        fired = _paused(w, "_repairs_append", race, step)
        w.tick(drain=False)
        threads[0].join(60)
        step.undo()
        assert fired and rcs == [0] and len(w.repairs()) == 1
        w.tick()
        w.tick()
        assert w.executes() == 0 and w.queued() == []
    finally:
        w.close()
    # before the tick: the real veto writer — the veto's own row comes first, no repair
    w, oq, qid = _review_block_with_a_question(render, tmp_path / "before-veto")
    try:
        assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
        _a_real_veto(w, oq)
        w.tick(drain=False)
        # no repair: nothing consumed; the only queued work is the veto's own rework (its brief
        # names the question; no fix, pin or repair flag), never the block's fix
        assert w.repairs() == [], w.reasons()
        assert [(e["phase"], f"q={qid}" in str(e.get("brief")), bool(e.get("fix")), "train_fix" in e,
                 "repair_flag" in e) for e in w.queued()] == [("execute", True, False, False, False)], w.queued()
        w.tick()
        w.tick()
        rec = w.d._load_record(w.out, w.rec["branch"])[1]
        assert w.executes() == 1 and w.repairs() == [] and not rec.get("fix") and not rec.get("train_fix"), rec
    finally:
        w.close()
    # between the judgement and the handoff: the veto lands, the handoff's pin no longer holds
    w, oq, qid = _review_block_with_a_question(render, tmp_path / "judged-veto")
    try:
        step, res = pytest.MonkeyPatch(), []
        real = w.d.review_block_fix

        def veto_first(ctx):
            res.append(oq.veto(w.out, qid, b"no, by name", now=VETOED))
            return real(ctx)
        step.setattr(w.d, "review_block_fix", veto_first)
        w.tick()
        step.undo()
        _a_real_veto(w, oq)
        w.tick()
        assert res == [0] and w.executes() == 0, w.reasons()
    finally:
        w.close()
    # inside the locked handoff: the veto writer reaches the branch lock the handoff holds (seen
    # at its real acquire), commits after it; the drain then reads the veto
    w, oq, qid = _review_block_with_a_question(render, tmp_path / "locked-veto")
    try:
        step, res, threads = pytest.MonkeyPatch(), [], []
        who, seen = _lock_attempt(w, step, ".review.lock")

        def race():
            t = threading.Thread(target=lambda: res.append(oq.veto(w.out, qid, b"no, by name", now=VETOED)))
            who.add(t)
            t.start()
            threads.append(t)
            assert seen.wait(60), "the veto never tried the branch lock"
            assert t.is_alive() and res == []
        fired = _paused(w, "_repairs_append", race, step)
        w.tick(drain=False)
        threads[0].join(60)
        step.undo()
        assert fired and res == [0]
        _a_real_veto(w, oq)
        w.tick()
        assert w.executes() == 0 and w.holds("owner-veto-held"), w.reasons()
    finally:
        w.close()
    # between the handoff and the drain: the real veto writer
    w, oq, qid = _review_block_with_a_question(render, tmp_path / "staged-veto")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1 and w.executes() == 0
        assert oq.veto(w.out, qid, b"no, by name", now=VETOED) == 0
        _a_real_veto(w, oq)
        w.tick()
        assert w.executes() == 0 and w.holds("owner-veto-held"), w.reasons()
    finally:
        w.close()
    # between the drain gate and the spawn: the veto commits while the drain is past its gate
    w, oq, qid = _review_block_with_a_question(render, tmp_path / "gate-veto")
    try:
        w.tick(drain=False)
        step, res, threads = pytest.MonkeyPatch(), [], []

        def veto_now():
            t = threading.Thread(target=lambda: res.append(oq.veto(w.out, qid, b"no, by name", now=VETOED)))
            t.start()
            threads.append(t)
            deadline = time.monotonic() + 60
            while not _git(w.out, "log", "-1", "--format=%s").startswith("decision: veto"):
                assert t.is_alive() and time.monotonic() < deadline
                time.sleep(0.1)
        fired = _paused(w, "sync_worktree", veto_now, step)
        w.tick()
        step.undo()
        threads[0].join(60)
        assert fired and res == [0]
        _a_real_veto(w, oq)
        assert w.executes() == 0 and w.holds("owner-veto-held"), w.reasons()
    finally:
        w.close()
    # a later red report of the same phase after the staging: held, never launched
    w = _review_block(render, tmp_path / "later")
    try:
        w.tick(drain=False)
        time.sleep(1.1)
        w.d._report.write_report(w.out, "blocked", issue=7, note="the re-review blocks again", worker=w.rec["branch"],
                                 blocked_class="red", extra={"phase": "review"})
        assert [r for r in w.d._report.read_reports(w.out) if r.get("note") == "the re-review blocks again"][-1][
            "phase"] == "review"  # the same phase as the source's own `blocked`
        w.tick()
        assert w.executes() == 0 and w.holds("launch-held"), w.reasons()
    finally:
        w.close()


def test_a_staged_repair_successor_needs_its_flag_at_launch(render, tmp_path):
    """AC-12 (R4): the row's flag rides its successor. Disarmed after the staging, the drain
    holds `repair-disarmed`; disarmed between the drain gate and the runner, the pre-spawn
    check holds it; armed again, it launches once. A stop cancels a disarmed staged fix."""
    w = _review_block(render, tmp_path / "flag")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        w.arm(review=False)
        w.tick()
        assert w.executes() == 0 and w.holds("repair-disarmed") and len(w.queued()) == 1
        w.arm()
        step = pytest.MonkeyPatch()
        w.wrap("sync_worktree", mp=step, after=lambda rv, *_a, **_k: w.arm(review=False) or True)
        w.tick()
        step.undo()
        assert w.executes() == 0 and w.holds("repair-disarmed") and len(w.queued()) == 1
        w.arm()
        w.tick()
        assert w.executes() == 1 and w.queued() == []
        w.tick()
        assert w.executes() == 1
    finally:
        w.close()
    w = _review_block(render, tmp_path / "stop")
    try:
        w.tick(drain=False)
        w.arm(review=False)
        assert w.stop() == 0
        w.arm()
        w.tick()
        assert w.executes() == 0 and w.queued() == []
    finally:
        w.close()


# --- continue (#558): a continued launch keeps the veto recheck -------------------------------

def test_continued_launch_keeps_veto_recheck(lab, capsys, tmp_path, monkeypatch):
    """AC-12 (extends I1): armed `autopilot.continue`, a drained execute entry carrying a valid
    `continue_of` meets a recorded owner veto: the veto holds it and nothing spawns."""
    from test_dispatch_continue import BRANCH, Ready

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    r = Ready(lab, capsys)
    r.d.queue_add(r.out, issue=7, phase="execute", tier=3, branch=BRANCH, continue_of=r.cont)
    [entry] = [e for e in r.d.queue_load(r.out) if e.get("branch") == BRANCH]
    assert entry["continue_of"] == r.cont
    oq = r.d._owner_questions()
    monkeypatch.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState("execute", (), False, True))
    r.d.drain(r.out)
    assert r.spawned() == [] and r.d._record_path(r.out, BRANCH).exists() is False
    assert [h for h in r.d.open_holds(r.out) if h.get("reason") == "owner-veto"]
