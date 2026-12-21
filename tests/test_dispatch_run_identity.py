"""Run identity (v2.142): one run per branch slot; a run's stop, write and report are its own.

The four races (AC-1 to AC-4, proven red on the base with PLAIN supervised runs). Each case drives real `start` / `chain` / `stop` / `drain` on the rendered test project
(`review_repo`: a bare origin, branch 7-widget, the Codex variant on a fake CLI, the REAL
`_dispatch_codex` supervisor). Only the interleaving is forced: a monkeypatched seam runs the
competing actor at the named window. No packet, no `autopilot` flag: the shipped defaults."""
# ruff: noqa: F811
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from test_dispatch_codex import PASS, _run_review, review_repo  # noqa: F401  (fixture)
import test_dispatch_launch_seam as seam
from test_dispatch_launch_seam import AGY_ONLY, lab, sup  # noqa: F401  (fixtures)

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

    def report(self, state: str, run: dict | None) -> dict:
        """A line as `run`'s worker writes it: PROCESS_WORKER is the branch and, only when the
        record has one, PROCESS_RUN_ID its `run_id` (an old reporter, or `run=None`: none). It
        never reads the slot — a retried line stays the given run's."""
        saved = {k: os.environ.get(k) for k in ("PROCESS_WORKER", "PROCESS_RUN_ID")}
        os.environ["PROCESS_WORKER"] = BRANCH
        os.environ.pop("PROCESS_RUN_ID", None)
        if (run or {}).get("run_id"):
            os.environ["PROCESS_RUN_ID"] = run["run_id"]
        try:
            return self.d._report.write_report(self.out, state, issue=7, note="", worker=BRANCH, model="gpt-6-sol")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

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
    rep = p.report("pushed", a)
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

def test_chain_stop_never_reaches_a_replacement(probe):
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

def test_stop_never_unlinks_a_record_published_in_its_window(probe):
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
    p.report("blocked", b)
    return b


def test_control_chain_holds_ended_blocked(probe):
    """Control: with B's ended `blocked` record visible and nothing queued, the chain holds it
    for the steward and launches nothing — the hold the drained start must not bypass."""
    p = probe
    b = _ended_blocked(p)
    p.tick()
    print("HOLDS", p.holds())
    rec = p.record()
    assert rec and rec["invocation"] == b["invocation"] and p.executes() == 1 and p.reviews() == 0


def test_drain_after_the_snapshot_keeps_an_ended_blocked_record(probe):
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


def test_drain_keeps_an_ended_blocked_record(probe):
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

def _same_second_b(p, a: dict | None) -> tuple[dict, dict]:
    """A's `pushed` (as `a`'s worker writes it) and B's start in one wall-clock second (the
    window); retried, never faked."""
    for _ in range(6):
        while time.time() % 1 > 0.2:
            time.sleep(0.01)
        rep = p.report("pushed", a)
        b = _start_b(p)
        if b["started"] == rep["epoch"]:
            return rep, b
        p.started.append(b)
        p.reap(b)
        p.wait_end(b)
        p.d._record_path(p.out, BRANCH).unlink()
    pytest.fail("window not reached: B never started in the second of A's report")


def test_another_runs_pushed_is_never_lent(probe):
    """AC-4: B starts in the second A reported `pushed` (A: ended, worker-published; the line
    carries A's `run_id`). B never reports. Safe: B has no report of its own — the chain
    leaves it alone."""
    p = probe
    p.worker_delay(0)
    assert p.start() == 0
    a = p.record()
    p.wait_end(a, "completed")
    rep, b = _same_second_b(p, a)
    assert b["invocation"] != a["invocation"] and not b.get("publisher")
    assert rep.get("run_id") == a.get("run_id")
    lent = p.d.session_report(b, p.d._report.read_reports(p.out))
    assert lent is None, f"RED: A's same-second `pushed` is lent to B — {lent}"
    p.tick()
    rec = p.record()
    observed = {"b_outcome": p.outcome(b), "b_alive": p.alive(b),
                "slot_is_b": (rec or {}).get("invocation") == b["invocation"],
                "reviews": p.reviews(), "queued": [e["phase"] for e in p.queued()]}
    print("OBSERVED", observed)
    assert p.alive(b) and observed["slot_is_b"] and p.reviews() == 0, \
        f"RED: B advanced on A's report — {observed}"


def test_control_earlier_second_not_lent(probe):
    p = probe
    p.worker_delay(0)
    assert p.start() == 0
    a = p.record()
    p.wait_end(a, "completed")
    rep = p.report("pushed", a)
    while int(time.time()) <= rep["epoch"]:
        time.sleep(0.05)
    b = _start_b(p)
    assert b["started"] > rep["epoch"]
    assert p.d.session_report(b, p.d._report.read_reports(p.out)) is None
    p.tick()
    rec = p.record()
    assert p.alive(b) and (rec or {}).get("invocation") == b["invocation"] and p.reviews() == 0


# --- AC-5: a run id at admission, on every route --------------------------------------------------

HEX32 = re.compile(r"[0-9a-f]{32}")


def _minted(rec: dict | None) -> str:
    rid = (rec or {}).get("run_id")
    assert isinstance(rid, str) and HEX32.fullmatch(rid), f"RED: no run id on the record — {rec}"
    return rid


def _spawned_with(rid: str) -> None:
    """Every spawn this start made carried PROCESS_RUN_ID == the record's id (at least one)."""
    got = seam.SPAWN_RUN_IDS[:]
    seam.SPAWN_RUN_IDS.clear()
    assert got and set(got) == {rid}, f"RED: the spawn's PROCESS_RUN_ID {got} is not the record's {rid}"


def _seam_start(d, spy, capsys, **kw) -> dict:
    return seam._start(d, spy, capsys, **kw)


def _dry_run_mints_nothing_visible(d, out, branch, capsys, **kw) -> None:
    path = d._record_path(out, branch)
    path.unlink(missing_ok=True)
    capsys.readouterr()
    assert d.start(out, title=None, dry_run=True, branch=branch, **kw) == 0
    said = capsys.readouterr()
    assert not path.exists()
    assert "run_id" not in said.out + said.err and "PROCESS_RUN_ID" not in said.out + said.err
    assert seam.SPAWN_RUN_IDS == []


@pytest.mark.parametrize("arm", ["local", "tmux", "remote", "supervised"])
def test_every_route_mints_one_run_id(arm, request, capsys, tmp_path):
    """AC-5: each arm's record carries a 32-hex `run_id`, two starts give two ids, and the
    worker's (supervisor's, hand-over's) environment carries PROCESS_RUN_ID equal to it; the
    provider-refusal record carries one too. A dry run writes no record and names no id."""
    if arm == "supervised":
        out, d, codex, spy, _norm = request.getfixturevalue("sup")()
        branch = "7-widget"
        ids = []
        for _ in range(2):
            run = _seam_start(d, spy, capsys, root=out, issue=7, phase="execute", tier=2, branch=branch,
                              harness="codex")
            assert run["rc"] == 0, run
            rec = seam._record(d, out, branch)
            rid = _minted(rec)
            assert seam._launch_json(rec)["record"].get("run_id") == rid  # the record copy in launch.json
            _spawned_with(rid)
            ids.append(rid)
            spy.reap()
            d._record_path(out, branch).unlink()
        assert ids[0] != ids[1]
        with pytest.MonkeyPatch.context() as mp:  # the provider-refusal record (`codex_refused`)
            def refuse(binary, cwd, env, model, effort=None, **k):
                raise codex.ProviderUnavailable("auth", "no logged-in account")
            mp.setattr(codex, "probe", refuse)
            run = _seam_start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch=branch,
                              harness="codex")
        refusal = seam._record(d, out, branch)
        assert run["rc"] == 3 and (refusal or {}).get("launch_refusal") is True, run
        assert _minted(refusal) not in ids
        _dry_run_mints_nothing_visible(d, out, branch, capsys, issue=7, phase="execute", tier=2, harness="codex")
        return
    out, d, _codex, spy, _norm = request.getfixturevalue("lab")(AGY_ONLY if arm == "tmux" else None)
    branch = "7-seam"
    phase = "plan"
    mark = None
    if arm == "remote":
        script, mark = seam._remote_script(tmp_path)
        phase = "review"
    ids = []
    for i in range(2):
        if arm == "remote":  # the remote tmux arm, then the remote run arm
            seam._remote(out, script, "tmux" if i == 0 else None)
        elif arm == "tmux" and i == 1:
            spy.dead_windows.add("@7")
            spy.tmux_result = ("@8", "")
            time.sleep(1.05)  # another grant file name
        run = _seam_start(d, spy, capsys, root=out, issue=7, phase=phase, tier=2, branch=branch)
        assert run["rc"] == 0, run
        rec = seam._record(d, out, branch)
        rid = _minted(rec)
        if arm == "remote" and i == 1:
            assert rec.get("handover") == "session-abc"
            assert json.loads(mark.read_text())["env"].get("PROCESS_RUN_ID") == rid, \
                "RED: the hand-over's environment has no PROCESS_RUN_ID"
            seam.SPAWN_RUN_IDS.clear()
        else:
            _spawned_with(rid)
        ids.append(rid)
        if arm != "tmux":
            d._record_path(out, branch).unlink()
    assert ids[0] != ids[1]
    _dry_run_mints_nothing_visible(d, out, branch, capsys, issue=7, phase=phase, tier=2)


# --- AC-6: report stamping and selection ----------------------------------------------------------

def _load_dispatch(out: Path):
    spec = importlib.util.spec_from_file_location("dispatch_run_identity", out / "scripts/process/dispatch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _report_cli(out: Path, env: dict, *args: str) -> subprocess.CompletedProcess:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PROCESS_")}
    return subprocess.run([sys.executable, "scripts/process/report.py", *args], cwd=out, capture_output=True,
                          text=True, env={**clean, **env})


def test_reports_name_their_run(probe):
    """AC-6: `report.py` stamps PROCESS_RUN_ID only on its own worker's line; dispatch's `idle`
    (a stop) and `handoff`'s line carry the record's id."""
    p = probe
    out, d = p.out, p.d
    env = {"PROCESS_WORKER": BRANCH, "PROCESS_RUN_ID": "f" * 32, "PROCESS_MODEL": "m"}
    r = _report_cli(out, env, "idle", "--note", "own")
    assert r.returncode == 0, r.stderr
    own = d._report.read_reports(out)[-1]
    assert own["worker"] == BRANCH and own.get("run_id") == "f" * 32, f"RED: not stamped — {own}"
    r = _report_cli(out, env, "idle", "--worker", "main", "--note", "other")
    assert r.returncode == 0, r.stderr
    other = d._report.read_reports(out)[-1]
    assert other["worker"] == "main" and "run_id" not in other
    # the review handoff's line names the run
    p.worker_delay(0)
    assert p.start(phase="review") == 0
    rec = p.record()
    p.wait_end(rec, "completed")
    before = len(d._report.read_reports(out))
    d.handoff(out, BRANCH)  # its verdict (a pass, or `blocked` when attest refuses here) is not the point
    written = [x for x in d._report.read_reports(out)[before:] if x.get("worker") == BRANCH]
    assert [x["state"] for x in written] in (["review-pass"], ["blocked"]), written
    assert written[0].get("run_id") == _minted(rec), f"RED: handoff's line names no run — {written[0]}"
    # a stop's `idle` names the run it stopped (a live local run: dispatch writes its `idle`)
    d._record_path(out, BRANCH).unlink(missing_ok=True)
    worker = REAL_POPEN(["sleep", "30"], start_new_session=True)
    try:
        live = {"branch": BRANCH, "issue": 7, "phase": "execute", "tier": 2, "model": "m", "runner": "detached",
                "started": int(time.time()), "pid": worker.pid, "pid_start": d._proc_start(worker.pid),
                "run_id": "c" * 32}
        d._record_path(out, BRANCH).write_text(json.dumps(live))
        assert d.stop(out, BRANCH, force=True) == 0
    finally:
        worker.kill()
        worker.wait()
    idle = [x for x in d._report.read_reports(out) if x.get("state") == "idle"][-1]
    assert "stopped by dispatch" in idle["note"] and idle.get("run_id") == "c" * 32, \
        f"RED: the stop's idle names no run — {idle}"


def test_session_report_selects_by_run_id(render, tmp_path):
    """AC-6 (selection): for a record with `run_id`, another id's line is skipped, an id-less
    line of the start second is never lent (C5a), a later id-less line and an own-id line of
    the start second are selected; a record without `run_id` keeps the base's rule."""
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    a, b = "a" * 32, "b" * 32
    rec = {"branch": "7-work", "started": 100, "run_id": b}
    foreign = {"worker": "7-work", "state": "pushed", "epoch": 100, "run_id": a}
    assert mod.session_report(rec, [foreign]) is None, "RED: another run's same-second line is lent"
    assert mod.session_report(rec, [{**foreign, "epoch": 105}]) is None
    idless = {"worker": "7-work", "state": "pushed", "epoch": 100}
    assert mod.session_report(rec, [idless]) is None, "RED: an id-less start-second line is lent"
    assert mod.session_report(rec, [{**idless, "epoch": 101}])["epoch"] == 101
    assert mod.session_report(rec, [idless, {**foreign, "run_id": b, "state": "planned"}])["state"] == "planned"
    legacy = {"branch": "7-work", "started": 100}
    assert mod.session_report(legacy, [idless]) == idless  # the base's `>=` for a record without an id


def test_same_run_compares_ids_and_falls_back_for_old_records(render, tmp_path):
    """C2: both ids → equal ids and branch; neither → the site's base comparator; one → two runs."""
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    same_run = getattr(mod, "_same_run", None)
    assert callable(same_run), "RED: no `_same_run`"
    a = {"branch": "7-work", "started": 100, "run_id": "a" * 32}
    assert same_run(a, {**a, "pid": 5}, legacy=lambda *_: False)
    assert not same_run(a, {**a, "run_id": "b" * 32}, legacy=lambda *_: True)
    assert not same_run(a, {**a, "branch": "8-x"}, legacy=lambda *_: True)
    old = {"branch": "7-work", "started": 100}
    assert same_run(old, dict(old), legacy=lambda x, y: True)
    assert not same_run(old, dict(old), legacy=lambda x, y: False)
    assert not same_run(a, old, legacy=lambda *_: True) and not same_run(old, a, legacy=lambda *_: True)
    assert mod._legacy_same(old, dict(old)) and not mod._legacy_same(old, {**old, "pid": 9})


# --- AC-16: a reused pre-upgrade reporter cannot lend a push --------------------------------------

def test_reused_pre_upgrade_worktree_cannot_lend_a_push(probe):
    """AC-16: A ends after an id-less `pushed` (its worker reused a reporter from before the
    update: PROCESS_RUN_ID unset, the worktree's own `report.py`). B starts in that second.
    `session_report(b)` is None (C5a: an id-less line of B's start second is never lent), B
    lives and is not reviewed."""
    p = probe
    p.worker_delay(0)
    assert p.start() == 0
    a = p.record()
    p.wait_end(a, "completed")
    rep, b = _same_second_b(p, None)
    assert "run_id" not in rep and b["started"] == rep["epoch"]
    lent = p.d.session_report(b, p.d._report.read_reports(p.out))
    assert lent is None, f"RED: A's id-less same-second `pushed` is lent to B — {lent}"
    p.tick()
    rec = p.record()
    assert p.alive(b) and (rec or {}).get("invocation") == b["invocation"] and p.reviews() == 0

