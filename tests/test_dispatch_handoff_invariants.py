"""Spike S1 (v2.135): I1/I2 at the chain handoff, proven through chain/drain/`dispatch stop`.

Real records, real queue, real `start` with a fake worker command (each launch appends one line
to a file). A kill is a BaseException no handler on the path catches. Every case runs twice:
armed (`autopilot.repair`) it must hold the invariant; disarmed it must reproduce the base."""
import json
import os
import signal
import threading
import time

import pytest

from test_dispatch import _fake_command, _load_dispatch, _repo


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
    d._report.write_report(out, "pushed", issue=5, note="", worker="b5")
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
    if w.armed:
        assert w.reviews() == 0 and alive == {"execute"}  # the replacement lives, no stale successor
    else:  # base: the chain stops the owner's replacement and launches the stale successor
        assert w.reviews() == 1 and alive == {"review"}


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
