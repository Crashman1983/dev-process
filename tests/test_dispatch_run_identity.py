"""Probe (v2.142 prep): race windows with PLAIN supervised runs on the base dispatcher.

Each case drives real `start` / `chain` / `stop` / `drain` on the rendered test project
(`review_repo`: a bare origin, branch 7-widget, the Codex variant on a fake CLI, the REAL
`_dispatch_codex` supervisor). Only the interleaving is forced: a monkeypatched seam runs the
competing actor at the named window. No packet, no `autopilot` flag: the shipped defaults."""
# ruff: noqa: F811
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from test_dispatch_codex import review_repo  # noqa: F401  (fixture)

BRANCH = "7-widget"
REAL_POPEN = subprocess.Popen


class Probe:
    def __init__(self, out, d, codex, delay_file, launches, mp):
        self.out, self.d, self.codex, self.delay_file, self.launches, self.mp = out, d, codex, delay_file, launches, mp

    def worker_delay(self, seconds: int) -> None:
        """How long the next fake `codex exec` worker lives before it exits 0."""
        self.delay_file.write_text(str(seconds))

    def start(self, phase="execute", **kw) -> int:
        return self.d.start(self.out, issue=7, phase=phase, tier=2, branch=BRANCH, title=None, dry_run=False,
                            harness="codex", **kw)

    def record(self) -> dict | None:
        p = self.d._record_path(self.out, BRANCH)
        return json.loads(p.read_text()) if p.is_file() else None

    def alive(self, rec) -> bool:
        return bool(self.d._same_process(rec))

    def wait_end(self, rec, wanted=None):
        until = time.monotonic() + 60
        while time.monotonic() < until:
            got = self.codex.outcome(rec, self.d._same_process(rec))
            if got in ("completed", "failed", "interrupted"):
                if wanted:
                    assert got == wanted, got
                return got
            time.sleep(0.03)
        pytest.fail("no terminal receipt")

    def lines(self) -> list[str]:
        return self.launches.read_text().splitlines() if self.launches.exists() else []

    def queued(self) -> list[dict]:
        return [e for e in self.d.queue_load(self.out) if e.get("branch") == BRANCH]

    def holds(self, reason=None):
        return [h for h in self.d.open_holds(self.out) if reason is None or h.get("reason") == reason]

    def reap(self, *recs):
        """SIGTERM each supervisor (it ends its own worker group), then SIGKILL every logged worker."""
        for rec in recs:
            if rec and rec.get("pid") and self.d._same_process(rec):
                try:
                    os.kill(int(rec["pid"]), signal.SIGTERM)
                except (ProcessLookupError, PermissionError, ValueError):
                    pass
        time.sleep(0.5)
        for ln in self.lines():
            try:
                os.kill(int(ln.split()[-1]), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, ValueError):
                pass

    def outcome(self, rec) -> str:
        return self.codex.outcome(rec, self.d._same_process(rec))

    def report(self, state: str) -> dict:
        return self.d._report.write_report(self.out, state, issue=7, note="", worker=BRANCH, model="gpt-6-sol")

    def tick(self, capsys=None):
        rc = self.d.chain(self.out)
        time.sleep(0.5)  # a launched fake worker logs its line asynchronously
        return rc

    def reviews(self) -> int:
        return sum(1 for ln in self.lines() if ln.startswith("review "))

    def executes(self) -> int:
        return sum(1 for ln in self.lines() if ln.startswith("execute "))


@pytest.fixture
def probe(review_repo, tmp_path, monkeypatch):
    out, d, codex = review_repo({"verdict": "pass", "findings": [], "criteria": ["AC-1: x"], "refute": []},
                                implementer=None)
    # the fake codex, wrapped: `exec` appends "<phase> <pid>" to a launch log, lives `delay` seconds, then
    # runs the original fake (exit 0); `app-server` passes straight through
    real = tmp_path / "bin" / "codex"
    orig = tmp_path / "bin" / "codex.orig"
    real.rename(orig)
    delay_file, launches = tmp_path / "delay", tmp_path / "launches"
    delay_file.write_text("0")
    real.write_text(f"""#!{sys.executable}
import os, sys, time
if len(sys.argv) > 1 and sys.argv[1] == 'exec':
    with open({str(launches)!r}, 'a') as fh:
        fh.write(os.environ.get('PROCESS_PHASE', '?') + ' ' + str(os.getpid()) + '\\n')
    time.sleep(int(open({str(delay_file)!r}).read() or 0))
os.execv({str(orig)!r}, [{str(orig)!r}, *sys.argv[1:]])
""")
    real.chmod(0o755)
    # never the host's real `claude`: the base review a drain launches runs this stand-in
    fake_claude = tmp_path / "bin" / "claude"
    fake_claude.write_text(f'#!/bin/sh\necho "$PROCESS_PHASE claude $$" >> {launches}\nexec sleep 30\n')
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    for name, value in (("work_complete_on_origin", True), ("new_code_on_origin", True),
                        ("_tip_on_origin", "a" * 40), ("rebuild_needs_plan_review", []),
                        ("review_conflict", None), ("route_review", None)):
        monkeypatch.setattr(d, name, lambda *_a, _v=value, **_k: _v)
    p = Probe(out, d, codex, delay_file, launches, monkeypatch)
    started: list[dict] = []
    real_start = d.start

    def tracking_start(*a, **k):
        rc = real_start(*a, **k)
        if (rec := p.record()) is not None:
            started.append(rec)
        return rc
    monkeypatch.setattr(d, "start", tracking_start)
    p.started = started
    yield p
    p.reap(*started)




def _ended_with_push(p) -> dict:
    """Run A: a plain supervised Codex execute that ran, ended (exit 0) and reported `pushed`."""
    p.worker_delay(0)
    assert p.start() == 0
    a = p.record()
    assert a["harness"] == "codex" and a.get("invocation") and not a.get("publisher")  # plain, worker-published
    p.wait_end(a, "completed")
    rep = p.report("pushed")
    assert "invocation" not in rep  # a worker's own `pushed` names no invocation
    return a


def _start_b(p, delay=30) -> dict:
    p.worker_delay(delay)
    assert p.start() == 0, "window not reached: B's foreground start was refused"
    b = p.record()
    assert b and p.alive(b)
    _worker_running(b)
    return b


def _worker_running(rec) -> None:
    """The supervisor is past its start-up (signal handler set) and owns a running worker — a run
    killed during its own interpreter start-up would be another, narrower window."""
    until = time.monotonic() + 30
    while not (Path(rec["evidence"]) / "started.json").exists():
        assert time.monotonic() < until, "B's supervisor never started its worker"
        time.sleep(0.02)


# --- 1: the chain's stop reaches a replacement --------------------------------------------------

def test_1_chain_stop_after_judgement_stops_a_replacement(probe):
    """A ended with its own push; the chain judges it (`execute.pushed` → review) and passes
    `_chain_same_session`. Before `_chain_stop`, a foreground start B takes the branch slot.
    Safe: the chain stops only the run it judged — B lives, B's record stays, no review for A."""
    p = probe
    a = _ended_with_push(p)
    real_offer = p.d._chain_offer
    window: dict = {}

    def offer(state):  # after the real same-session check, before `_chain_stop`
        assert state.ctx.record["invocation"] == a["invocation"]
        window["b"] = _start_b(p)
        return real_offer(state)
    p.mp.setattr(p.d, "_chain_offer", offer)
    p.tick()
    b = window["b"]  # window guard: the hook fired and B was live on disk with its own invocation
    assert b["invocation"] != a["invocation"]
    rec = p.record()
    observed = {"b_outcome": p.outcome(b), "b_alive": p.alive(b),
                "slot": (rec or {}).get("phase"), "slot_is_b": (rec or {}).get("invocation") == b["invocation"],
                "reviews": p.reviews(), "queued": [e["phase"] for e in p.queued()]}
    print("OBSERVED", observed)
    assert p.alive(b) and observed["slot_is_b"], f"RED: the chain stopped the replacement B — {observed}"


# --- 2: `_stop` unlinks a record published after it loaded the slot -----------------------------

def test_2_stop_unlinks_a_record_published_inside_its_window(probe):
    """Owner `stop` on live A: `_stop` loads A, `stop_owned` ends A; before `p.unlink()` a
    foreground start B (no branch lock) publishes its record. Safe: B's start waits for the
    branch lock, or `_stop` unlinks only A's record — never B's while B's supervisor lives."""
    p = probe
    p.worker_delay(30)
    assert p.start() == 0
    a = p.record()
    _worker_running(a)
    real_stop_owned = p.codex.stop_owned
    window: dict = {}

    def stop_owned(rec, same_process):
        ok = real_stop_owned(rec, same_process)
        if rec.get("invocation") == a["invocation"] and "thread" not in window:
            assert ok and not p.alive(a)  # A really ended: B's start is not refused as a live slot
            p.worker_delay(30)
            res: list = []
            t = threading.Thread(target=lambda: res.append(p.d.start(
                p.out, issue=7, phase="execute", tier=2, branch=BRANCH, title=None, dry_run=False,
                harness="codex")))
            t.start()
            t.join(20)
            window.update(thread=t, res=res, blocked=t.is_alive(), b=p.record())
        return ok
    p.mp.setattr(p.codex, "stop_owned", stop_owned)
    rc = p.d.stop(p.out, BRANCH, force=False, keep_report=True)
    window["thread"].join(60)
    assert rc == 0
    if window["blocked"]:  # GREEN: B's start waited for the branch lock `stop` holds
        b = p.record()
        p.started.append(b)
        assert b and b["invocation"] != a["invocation"] and p.alive(b)
        return
    b = window["b"]  # window guard: B published inside `_stop`'s window, before its unlink
    assert window["res"] == [0] and b and b["invocation"] != a["invocation"]
    p.started.append(b)
    observed = {"b_alive": p.alive(b), "record_after_stop": p.record()}
    print("OBSERVED", observed)
    assert not (p.alive(b) and p.record() is None), f"RED: `_stop` unlinked live B's record — {observed}"


# --- 3: a drained plain execute over a foreground run's ended record ----------------------------

def _queue_execute(p):
    assert p.d.queue_add(p.out, issue=7, phase="execute", tier=2, branch=BRANCH, harness="codex")
    assert [e["phase"] for e in p.queued()] == ["execute"]


def _ended_blocked(p) -> dict:
    p.worker_delay(0)
    assert p.start() == 0, "window not reached: the foreground start beside a queued row was refused"
    b = p.record()
    p.wait_end(b, "completed")
    p.report("blocked")
    return b


def test_3_control_the_chain_holds_an_ended_blocked_execute(probe):
    """Control: with B's ended `blocked` record visible and nothing queued, the chain holds it
    for the steward and launches nothing — the hold the drained start must not bypass."""
    p = probe
    b = _ended_blocked(p)
    p.tick()
    print("HOLDS", p.holds())
    rec = p.record()
    assert rec and rec["invocation"] == b["invocation"] and p.executes() == 1 and p.reviews() == 0


def test_3_drain_overwrites_a_foreground_record_after_the_snapshot(probe):
    """A plain execute row is queued. The chain snapshots the records (none for 7-widget); before
    its drain, a foreground start B runs, ends and reports `blocked`. Safe: the drained start
    does not replace B's ended, unjudged record (it is refused or held). Observed: see assertion."""
    p = probe
    _queue_execute(p)
    real_drain = p.d.drain
    window: dict = {}

    def drain(root, queued_starts):  # after the chain's snapshot and judgements, before the drain
        window["b"] = _ended_blocked(p)
        return real_drain(root, queued_starts)
    p.mp.setattr(p.d, "drain", drain)
    p.tick()
    b = window["b"]  # window guard
    rec = p.record()
    replaced = rec is not None and rec.get("invocation") != b["invocation"]
    if replaced:  # the drained execute really runs: its supervisor owns a worker
        p.started.append(rec)
        _worker_running(rec)
        time.sleep(0.3)
    b_seen = [h for h in p.holds() if b["invocation"] in json.dumps(h)]
    observed = {"replaced": replaced, "slot_phase": (rec or {}).get("phase"), "executes": p.executes(),
                "queued": [e["phase"] for e in p.queued()], "holds_naming_b": len(b_seen)}
    print("OBSERVED", observed)
    # the race-specific harm: B's `blocked` is never judged — no hold names it (the sequential
    # control below shows the overwrite itself happens without any race)
    assert not replaced or b_seen, f"RED: B's ended `blocked` vanished unjudged under the drained start — {observed}"


def test_3_sequential_drain_overwrites_an_ended_record(probe):
    """Not a race: B ended `blocked` before the tick, the row is queued — one chain tick."""
    p = probe
    _queue_execute(p)
    b = _ended_blocked(p)
    p.tick()
    rec = p.record()
    replaced = rec is not None and rec.get("invocation") != b["invocation"]
    if replaced:
        p.started.append(rec)
        _worker_running(rec)
        time.sleep(0.3)
    observed = {"replaced": replaced, "slot_phase": (rec or {}).get("phase"), "executes": p.executes(),
                "holds_naming_b": len([h for h in p.holds() if b["invocation"] in json.dumps(h)])}
    print("OBSERVED", observed)
    # base admission (no race): a plain start may replace an ended record; the chain's hold is visibility only
    assert not replaced, f"RED (admission rule, not a race): the drain replaced B's held record — {observed}"


# --- 4: `session_report` lends another invocation's `pushed` -------------------------------------

def _same_second_b(p) -> tuple[dict, dict]:
    """A's `pushed` and B's start in one wall-clock second (the window); retried, never faked."""
    for _ in range(6):
        while time.time() % 1 > 0.2:
            time.sleep(0.01)
        rep = p.report("pushed")
        b = _start_b(p)
        if b["started"] == rep["epoch"]:
            return rep, b
        p.started.append(b)
        p.reap(b)
        p.wait_end(b)
        p.d._record_path(p.out, BRANCH).unlink()
    pytest.fail("window not reached: B never started in the second of A's report")


def test_4_a_never_reporting_run_advances_on_anothers_pushed(probe):
    """B starts in the second A reported `pushed` (A: ended, worker-published). B never reports.
    Safe: B has no report of its own — the chain leaves it alone. Observed: see assertion."""
    p = probe
    p.worker_delay(0)
    assert p.start() == 0
    a = p.record()
    p.wait_end(a, "completed")
    rep, b = _same_second_b(p)
    assert b["invocation"] != a["invocation"] and not b.get("publisher")
    lent = p.d.session_report(b, p.d._report.read_reports(p.out))
    assert lent is not None and lent["epoch"] == rep["epoch"]  # the base lends A's line to B
    p.tick()
    rec = p.record()
    observed = {"b_outcome": p.outcome(b), "b_alive": p.alive(b),
                "slot_is_b": (rec or {}).get("invocation") == b["invocation"],
                "reviews": p.reviews(), "queued": [e["phase"] for e in p.queued()]}
    print("OBSERVED", observed)
    assert p.alive(b) and observed["slot_is_b"] and p.reviews() == 0, \
        f"RED: B advanced on A's report — {observed}"


def test_4_control_an_earlier_second_is_not_lent(probe):
    p = probe
    p.worker_delay(0)
    assert p.start() == 0
    p.wait_end(p.record(), "completed")
    rep = p.report("pushed")
    while int(time.time()) <= rep["epoch"]:
        time.sleep(0.05)
    b = _start_b(p)
    assert b["started"] > rep["epoch"]
    assert p.d.session_report(b, p.d._report.read_reports(p.out)) is None
    p.tick()
    rec = p.record()
    assert p.alive(b) and (rec or {}).get("invocation") == b["invocation"] and p.reviews() == 0
