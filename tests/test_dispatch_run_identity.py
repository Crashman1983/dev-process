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
from test_dispatch import answered_session  # noqa: F401  (fixture)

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
    yield from _probe_world(review_repo, tmp_path, monkeypatch, implementer=None)


@pytest.fixture
def authored_probe(review_repo, tmp_path, monkeypatch):
    """The probe world with an implementer of another family: a review's provider refusal is
    eligible for its refusal record (`codex_refused`)."""
    yield from _probe_world(review_repo, tmp_path, monkeypatch, implementer="claude-opus-5")


def _probe_world(review_repo, tmp_path, monkeypatch, *, implementer):
    out, d, codex = review_repo({"verdict": "pass", "findings": [], "criteria": ["AC-1: x"], "refute": []},
                                implementer=implementer)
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


def _every_route_mints_one_run_id(arm, request, capsys, tmp_path):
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


def test_every_route_mints_one_run_id_local(request, capsys, tmp_path):
    """AC-5, the local case."""
    _every_route_mints_one_run_id("local", request, capsys, tmp_path)


def test_every_route_mints_one_run_id_tmux(request, capsys, tmp_path):
    """AC-5, the tmux case."""
    _every_route_mints_one_run_id("tmux", request, capsys, tmp_path)


def test_every_route_mints_one_run_id_remote(request, capsys, tmp_path):
    """AC-5, the remote case."""
    _every_route_mints_one_run_id("remote", request, capsys, tmp_path)


def test_every_route_mints_one_run_id_supervised(request, capsys, tmp_path):
    """AC-5, the supervised case."""
    _every_route_mints_one_run_id("supervised", request, capsys, tmp_path)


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



# --- C7: the drain rule's bounds, and a block written after admission ----------------------------

def _ended_silent(p) -> dict:
    """B: a foreground execute that ran and ended (exit 0) with no report of its own yet."""
    p.worker_delay(0)
    assert p.start() == 0
    b = p.record()
    p.wait_end(b, "completed")
    return b


def _drained_over(p, b: dict) -> dict:
    """One chain tick with a plain execute row queued over B's ended record: what happened."""
    rec = p.record()
    replaced = rec is not None and rec.get("invocation") != b["invocation"]
    if replaced:
        p.started.append(rec)
        _worker_running(rec)
    return {"replaced": replaced, "executes": p.executes(), "queued": [e["phase"] for e in p.queued()],
            "refused": [h for h in p.holds("launch-refused")]}


def test_drain_rule_bounds(probe):
    """AC-11: a drained row over an ended `failed` record is refused as over a `blocked` one (the
    row stays, a `launch-refused` hold names B's run, nothing launches); over an ended `pushed`
    record the drained row still launches, as on the base. (The owner-answer resume over its
    own kept source: `test_owner_answer_resume_refuses_a_replacement_after_validation`.)"""
    p = probe
    b = _ended_silent(p)
    p.report("failed", b)
    _queue_execute(p)
    p.tick()
    got = _drained_over(p, b)
    print("OBSERVED failed", got)
    assert not got["replaced"], f"RED: the drain replaced B's ended `failed` record — {got}"
    assert got["executes"] == 1 and got["queued"] == ["execute"]
    assert any(b["run_id"] in json.dumps(h) for h in got["refused"]), got
    p.d._record_path(p.out, BRANCH).unlink()
    p.d._queue_save(p.out, [])
    c = _ended_silent(p)
    p.report("pushed", c)
    p.worker_delay(30)
    _queue_execute(p)
    p.tick()
    got = _drained_over(p, c)
    print("OBSERVED pushed", got)
    # the chain judges C's `pushed` (stop, review queued); the drained execute row launches as on the base
    assert got["replaced"] and "execute" not in got["queued"], f"the drain no longer launches over a `pushed` — {got}"


def test_drain_keeps_a_block_written_after_admission(probe):
    """AC-13 (plan review round 1, finding 1): a plain execute row is queued over B's ended
    record, which has no own report at admission. Right before the spawn — at the entry of the
    pre-spawn lock section — B's review handoff writes B's `blocked` under the branch lock. The
    drained start is refused (rc 3), the row stays, nothing launches and B's record stays."""
    p = probe
    b = _ended_silent(p)
    _queue_execute(p)
    real = p.d._fallback_launch
    fired: list = []

    def late_block(root, rec, *a, **k):
        if not fired:
            fired.append(1)
            with p.d._review_slot_lock(root, BRANCH):
                p.report("blocked", b)  # as `handoff` / `_emit_once_blocked` write it: under the branch lock
        return real(root, rec, *a, **k)
    p.mp.setattr(p.d, "_fallback_launch", late_block)
    p.tick()
    assert fired, "window not reached: the drained start never came to its spawn"
    got = _drained_over(p, b)
    print("OBSERVED", got)
    assert not got["replaced"], f"RED: the drain overwrote B after B's late `blocked` — {got}"
    assert got["executes"] == 1 and got["queued"] == ["execute"] and got["refused"], got


def test_late_legacy_handoff_pass_cannot_advance_replacement(probe):
    """AC-19 (round 2, finding 2): A ended with no report; a foreground B is admitted over A's
    record. Before B's spawn, a late id-less `review-pass` of A (an old handoff, a second
    later) is appended. Safe: B's start is refused under the branch lock (C3a: A's own report
    is no longer the admitted one) — or, were B started, the line would never be B's."""
    p = probe
    a = _ended_silent(p)
    real = p.d._fallback_launch
    seen: dict = {}

    def late_pass(root, rec, *x, **k):
        if "b" not in seen:
            seen["b"] = dict(rec)
            line = p.report("review-pass", None)  # id-less: a reporter from before the run id
            ledger = p.d._report.reports_path(p.out)
            rows = ledger.read_text().splitlines()
            assert json.loads(rows[-1])["state"] == "review-pass"
            rows[-1] = json.dumps({**line, "epoch": int(rec["started"]) + 1})  # it lands a second later
            ledger.write_text("\n".join(rows) + "\n")
        return real(root, rec, *x, **k)
    p.mp.setattr(p.d, "_fallback_launch", late_pass)
    p.worker_delay(30)
    rc = p.start()
    b = p.record()
    if rc == 0:
        p.started.append(b)
    lent = p.d.session_report(b, p.d._report.read_reports(p.out)) if b and b.get("invocation") != a["invocation"] \
        else None
    observed = {"rc": rc, "slot_is_a": (b or {}).get("invocation") == a["invocation"], "lent": lent}
    print("OBSERVED", observed)
    assert "b" in seen, "window not reached"
    assert lent is None, f"RED: B selects A's late pass — {observed}"
    assert rc == 3 and observed["slot_is_a"], observed


def test_provider_refusal_keeps_block_written_after_drain_admission(authored_probe):
    """AC-20 (round 2, finding 3): a review row is queued over A's ended record (no own report
    at admission). The provider probe refuses — and before `codex_refused` takes the branch
    lock, A's `blocked` lands. Safe: no provider-refusal record displaces A's record; A's block
    stays the slot's word and nothing launches."""
    p = authored_probe
    a = _ended_silent(p)
    assert p.d.queue_add(p.out, issue=7, phase="review", tier=2, branch=BRANCH, harness="codex")
    codex = p.codex
    fired: list = []

    def refuse(*_a, **_k):
        if not fired:
            fired.append(1)
            p.report("blocked", a)
        raise codex.ProviderUnavailable("auth", "no logged-in account")
    p.mp.setattr(codex, "probe", refuse)
    p.tick()
    rec = p.record()
    observed = {"fired": bool(fired), "slot": rec and {k: rec.get(k) for k in ("phase", "launch_refusal", "run_id")},
                "reviews": p.reviews(), "queued": [e["phase"] for e in p.queued()]}
    print("OBSERVED", observed)
    assert fired, "window not reached: the review's provider probe never ran"
    assert rec and not rec.get("launch_refusal") and rec.get("run_id") == a["run_id"], \
        f"RED: the refusal record displaced A's block — {observed}"
    assert p.reviews() == 0


# --- AC-7: every slot change holds the branch lock, every lock in the one order ------------------

LOCK_ORDER = ("chain.lock", "queue.lock", "dispatch-start.lock", ".review.lock", "controller.lock", "holds.lock")


def _rank(path) -> int | None:
    name = Path(path).name
    for i, word in enumerate(LOCK_ORDER):
        if name == word or (word.startswith(".") and name.endswith(word)):
            return i
    return None


class LockRecorder:
    """`process_git.FileLock` entry and exit per thread, ranked chain < Queue < START < branch <
    lease < holds; every record write (`_write_record`) and record unlink checked against the
    branch lock this thread holds."""

    def __init__(self, d, out: Path, mp):
        self.d, self.records = d, d._records_dir(out)
        self.local = threading.local()
        self.out_of_order: list[tuple] = []
        self.unlocked: list[tuple] = []
        self.changes = 0
        cls = d.process_git.FileLock
        enter, exit_ = cls.__enter__, cls.__exit__
        rec = self

        def entered(lock):
            got = enter(lock)
            rec._push(lock.path)
            return got

        def exited(lock, *exc):
            rec._pop(lock.path)
            return exit_(lock, *exc)
        mp.setattr(cls, "__enter__", entered)
        mp.setattr(cls, "__exit__", exited)
        write = d._write_record

        def write_record(root, branch, new):
            rec._change("write", d._record_path(root, branch))
            return write(root, branch, new)
        mp.setattr(d, "_write_record", write_record)
        unlink = Path.unlink

        def unlinked(path, *a, **k):
            if path.parent == rec.records and path.suffix == ".json" and path.name != d.QUEUE_FILE:
                rec._change("unlink", path)
            return unlink(path, *a, **k)
        mp.setattr(Path, "unlink", unlinked)

    def held(self) -> list:
        if not hasattr(self.local, "stack"):
            self.local.stack = []
        return self.local.stack

    def _push(self, path) -> None:
        stack, r = self.held(), _rank(path)
        if r is not None and any(h > r for _p, h in stack if h is not None):
            self.out_of_order.append(([Path(p).name for p, _h in stack], Path(path).name))
        stack.append((str(path), r))

    def _pop(self, path) -> None:
        stack = self.held()
        for i in range(len(stack) - 1, -1, -1):
            if stack[i][0] == str(path):
                del stack[i]
                return

    def _change(self, kind: str, record: Path) -> None:
        self.changes += 1
        lock = str(record.with_suffix(".review.lock"))
        if not any(p == lock for p, _r in self.held()):
            self.unlocked.append((kind, record.name, [Path(p).name for p, _r in self.held()]))

    def verdict(self, what: str) -> None:
        print("LOCKS", what, self.changes, self.unlocked, self.out_of_order)
        assert self.changes > getattr(self, "mark", 0), f"window not reached: {what} changed no record"
        self.mark = self.changes
        assert not self.unlocked, f"RED: {what} changed a record without its branch lock — {self.unlocked}"
        assert not self.out_of_order, f"RED: {what} took a lock below one it held — {self.out_of_order}"
        self.unlocked.clear()
        self.out_of_order.clear()


def _ended_record(p, **extra) -> dict:
    """An ended local run of the branch, published as a start would (a dead pid, its own id)."""
    gone = REAL_POPEN(["true"])
    pid_start = p.d._proc_start(gone.pid)
    gone.wait()
    rec = {"branch": BRANCH, "issue": 7, "phase": "execute", "tier": 2, "model": "gpt-6-sol", "runner": "detached",
           "started": int(time.time()), "pid": gone.pid, "pid_start": pid_start or "x", "worktree": str(p.out),
           "run_id": os.urandom(16).hex(), **extra}
    with p.d._review_slot_lock(p.out, BRANCH):
        p.d._write_record(p.out, BRANCH, rec)
    return rec


def _every_slot_change_holds_the_branch_lock_in_order(world, request, capsys, tmp_path, monkeypatch):
    """AC-7: a foreground supervised, local and remote-run start; a chain tick that stops and
    drains a legacy row; `_stop_cancelling`; the armed `_handoff_locked`; `_continue_failed_row`;
    `judge_plan_gates`' write; `_pending_write`; `_stop_for_prompt`; `forget_branch` from a
    start's reap. Every record write and unlink holds that branch's lock, and no lock is taken
    below one already held. A seeded branch-then-START helper is flagged."""
    if world == "local":
        return _lab_slot_changes(request.getfixturevalue("lab"), capsys, tmp_path, monkeypatch)
    p = request.getfixturevalue("probe")
    d, out = p.d, p.out
    locks = LockRecorder(d, out, p.mp)
    # the seeded inversion: branch, then START — flagged
    t = threading.Thread(target=_inverted, args=(d, out))
    t.start()
    t.join(10)
    assert locks.out_of_order, "the recorder does not see a branch → START inversion"
    locks.out_of_order.clear()
    # a foreground supervised start
    _ended_with_push(p)
    locks.verdict("a foreground supervised start")
    # the chain's tick: A's push judged → stop (repair off), a legacy review row queued and drained
    p.tick()
    assert p.reviews() == 1 and (p.record() or {}).get("phase") == "review"
    p.started.append(p.record())
    locks.verdict("a chain tick that stops and drains a legacy row")
    # `_stop_cancelling` (the CLI stop of a live run)
    assert d._stop_cancelling(out, BRANCH, force=True) == 0 and p.record() is None
    locks.verdict("_stop_cancelling")
    # the armed handoff: queue lock, then the branch lock; its `_stop` retires the source
    src = _ended_record(p)
    try:
        d.handoff_step(out, src, {"issue": 7, "phase": "review", "tier": 2, "branch": BRANCH, "harness": "codex"})
    except d.HandoffRefused as exc:
        print("handoff refused:", exc)
    locks.verdict("the armed _handoff_locked")
    d._queue_save(out, [])
    with d._review_slot_lock(out, BRANCH):
        d._record_path(out, BRANCH).unlink(missing_ok=True)
    # `_continue_failed_row`: the field on the record of its launch id
    cont = _ended_record(p, launch_id="l" * 32, continue_of={"session": "s-1"})
    assert d._continue_failed_row(out, cont)
    assert (p.record() or {}).get("continue_failed") == "resume-failed"
    locks.verdict("_continue_failed_row")
    # `judge_plan_gates`' write of its red head
    head = d._out(out, "rev-parse", "HEAD")
    gates = _ended_record(p, phase="plan")
    ctx = d.ChainContext(root=out, record=d._load_record(out, BRANCH)[1], report=None, issue=7, worktree=out,
                         dry_run=False, head=head)
    assert d.judge_plan_gates(ctx, lambda _wt: "FAILED gates: x").status == "red"
    assert (p.record() or {}).get("plan_gates_red") == head and p.record()["run_id"] == gates["run_id"]
    locks.verdict("judge_plan_gates")
    # C6: `_pending_write`, `_stop_for_prompt`, and `forget_branch` as a start's reap runs it (under START)
    pend = _dead_tmux_record(p)
    d._pending_write(out, BRANCH, pend, {"target": "x", "text": "t", "since": 1})
    assert (p.record() or {}).get("pending_prompt", {}).get("target") == "x"
    locks.verdict("_pending_write")
    dialog = ["Run command?", "  npm publish --tag next", "> 1. Yes", "  2. No", "↑/↓ Navigate · Enter select"]
    pane = {"state": "live"}
    p.mp.setattr(d, "_screen", lambda _w: dialog)
    p.mp.setattr(d, "_pane_state", lambda _w: pane["state"])
    p.mp.setattr(d, "_tmux", lambda *a_: pane.update(state="gone") or subprocess.CompletedProcess(a_, 0, "", ""))
    assert d._stop_for_prompt(out, BRANCH, pend, (d.grant_target(dialog) or d.dialog_line(dialog))[:d.PENDING_MAX],
                              d.prompt_pattern(out)) and p.record() is None
    locks.verdict("_stop_for_prompt")
    _ended_record(p)
    with d._FileLock(d._records_dir(out) / d.START_LOCK):
        d.forget_branch(out, BRANCH, wait_s=0)
    assert p.record() is None
    locks.verdict("forget_branch from a start's reap")


def test_every_slot_change_holds_the_branch_lock_in_order_supervised(request, capsys, tmp_path, monkeypatch):
    """AC-7, the supervised case."""
    _every_slot_change_holds_the_branch_lock_in_order("supervised", request, capsys, tmp_path, monkeypatch)


def test_every_slot_change_holds_the_branch_lock_in_order_local(request, capsys, tmp_path, monkeypatch):
    """AC-7, the local case."""
    _every_slot_change_holds_the_branch_lock_in_order("local", request, capsys, tmp_path, monkeypatch)


def _lab_slot_changes(lab, capsys, tmp_path, monkeypatch) -> None:
    """AC-7's lab world: a foreground local start and a remote-run hand-over."""
    lout, ld, _lcodex, spy, _norm = lab()
    llocks = LockRecorder(ld, lout, monkeypatch)
    run = seam._start(ld, spy, capsys, root=lout, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 0, run
    llocks.verdict("a foreground local start")
    with ld._review_slot_lock(lout, "7-seam"):
        ld._record_path(lout, "7-seam").unlink()
    script, _mark = seam._remote_script(tmp_path)
    seam._remote(lout, script, None)
    run = seam._start(ld, spy, capsys, root=lout, issue=7, phase="review", tier=2, branch="7-seam")
    assert run["rc"] == 0, run
    llocks.verdict("a remote-run start")


def _inverted(d, out) -> None:
    """The seeded helper: the branch lock, then START — the inversion the recorder flags."""
    with d._review_slot_lock(out, BRANCH), d._FileLock(d._records_dir(out) / d.START_LOCK):
        pass


# --- AC-9: a stop takes the run its caller judged --------------------------------------------------

def _live_local(p, started: int, **extra) -> tuple[dict, subprocess.Popen]:
    worker = REAL_POPEN(["sleep", "60"], start_new_session=True)
    rec = {"branch": BRANCH, "issue": 7, "phase": "execute", "tier": 2, "model": "gpt-6-sol", "runner": "detached",
           "started": started, "pid": worker.pid, "pid_start": p.d._proc_start(worker.pid),
           "run_id": os.urandom(16).hex(), **extra}
    return rec, worker


def test_judged_stops_refuse_a_same_second_replacement(probe):
    """AC-9: two local runs of one phase start in one second, repair off, no `launch_id`. The
    slot holds B. (a) The veto requeue (`owner_questions._requeue`) judged A; (b) the armed
    handoff judged A. Each refuses: no stop, B's record kept, nothing queued. (c) The CLI stop
    on the same slot stops B, as on the base."""
    p = probe
    d, out = p.d, p.out
    now = int(time.time())
    a, wa = _live_local(p, now)
    b, wb = _live_local(p, now)
    try:
        with d._review_slot_lock(out, BRANCH):
            d._write_record(out, BRANCH, b)
        oq = d._owner_questions()
        ctx = d.ChainContext(root=out, record=a, report=None, issue=7, worktree=out, dry_run=False)
        got = oq._requeue(ctx, d, "plan", "redo the plan without the vetoed option")
        observed = {"b_alive": d._same_process(b), "slot": (p.record() or {}).get("run_id") == b["run_id"],
                    "queued": [e["phase"] for e in p.queued()]}
        print("OBSERVED veto", got, observed)
        assert observed["b_alive"] and observed["slot"], f"RED: the veto requeue stopped B, judged A — {observed}"
        assert got is None and observed["queued"] == []
        with pytest.raises(d.HandoffRefused):
            d.handoff_step(out, a, {"issue": 7, "phase": "review", "tier": 2, "branch": BRANCH, "harness": "codex"})
        assert d._same_process(b) and (p.record() or {}).get("run_id") == b["run_id"] and p.queued() == []
        assert d._stop(out, BRANCH, force=True, keep_report=True, **_expect(d, a)) == 3  # `_stop` itself
        assert d._same_process(b)
        assert d.stop(out, BRANCH, force=True) == 0  # (c) the CLI: the record it reads under the lock
        assert p.record() is None and wb.wait(timeout=20) is not None  # B got its signal
    finally:
        for w in (wa, wb):
            w.kill()
            w.wait()


def _expect(d, rec: dict) -> dict:
    import inspect
    return {"expect": rec} if "expect" in inspect.signature(d._stop).parameters else {}


# --- AC-14: an owner-answer resume is bound to the run it validated --------------------------------

def _owner_answer_resume_refuses_a_replacement_after_validation(slot, answered_session, capsys):
    """AC-14 (plan review round 1, finding 2): repair off, an owner-answer resume validated
    against ended A. Before `start` takes START, a foreground B on the same worktree and answer
    commit publishes and exits without a report. The drained resume refuses (rc 3): the row
    waits with its reason, nothing launches, B's record stays. Over A itself it still launches."""
    from test_dispatch import _fake_command, _git as _dgit
    q = answered_session
    out, d = q.root, q.d
    wt = out.with_name("waiting worktree")
    _dgit(out, "checkout", "main")
    _dgit(out, "worktree", "add", str(wt), "7-feature")
    q.rec["worktree"] = str(wt)
    d._write_record(out, q.rec["branch"], q.rec)
    _fake_command(out, "exit 0\n")
    check = d._answer_launch_problem
    b = {**q.rec, "started": int(time.time()), "start_head": q.answer, "run_id": "b" * 32}

    def b_publishes_after_the_check(root, entry):
        assert check(root, entry) is None
        if slot == "replacement":
            with d._review_slot_lock(root, b["branch"]):
                d._write_record(root, b["branch"], b)  # B ran and ended: no pid, no report
        return None
    p = pytest.MonkeyPatch()
    p.setattr(d, "_answer_launch_problem", b_publishes_after_the_check)
    try:
        with d._ChainLock(out):
            assert d._chain(out) == 0
    finally:
        p.undo()
    [record] = d.records(out)
    said = capsys.readouterr()
    if slot == "source":
        assert record["start_head"] == q.answer and record["pid"] > 0 and "1 started, 0 waiting" in said.out
        return
    observed = {"run_id": record.get("run_id"), "pid": record.get("pid"), "queue": d.queue_load(out)}
    print("OBSERVED", observed, said.err)
    assert "pid" not in record and record.get("run_id") == "b" * 32, f"RED: the resume launched over B — {observed}"
    [entry] = observed["queue"]
    assert entry.get("resume") and "no longer the branch's run" in entry.get("resume_wait", ""), entry


def test_owner_answer_resume_refuses_a_replacement_after_validation_source(answered_session, capsys):
    """AC-14, the source case."""
    _owner_answer_resume_refuses_a_replacement_after_validation("source", answered_session, capsys)


def test_owner_answer_resume_refuses_a_replacement_after_validation_replacement(answered_session, capsys):
    """AC-14, the replacement case."""
    _owner_answer_resume_refuses_a_replacement_after_validation("replacement", answered_session, capsys)


# --- AC-8: no slot mutation outside the CAS (static) -----------------------------------------------

import ast  # noqa: E402

PROCESS = Path(__file__).resolve().parents[1] / "template" / "scripts" / "process"
_RECORD_SOURCES = ("_record_path", "_load_record")


def _called(node: ast.AST, names) -> bool:
    return any(isinstance(n, ast.Call) and (getattr(n.func, "id", None) in names or getattr(n.func, "attr", None)
                                            in names) for n in ast.walk(node))


def _has_lock_literal(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Constant) and n.value == ".review.lock" for n in ast.walk(node))


def _tainted(fn: ast.AST, source) -> set[str]:
    """Names this function binds from an expression `source` accepts, or from such a name."""
    names: set[str] = set()
    changed = True
    while changed:
        changed = False
        for n in ast.walk(fn):
            if isinstance(n, ast.Assign):
                value, targets = n.value, n.targets
            elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value is not None:
                value, targets = n.value, [n.target]
            else:
                continue
            if source(value) or any(isinstance(x, ast.Name) and x.id in names for x in ast.walk(value)):
                for t in targets:
                    for x in ast.walk(t):
                        if isinstance(x, ast.Name) and x.id not in names:
                            names.add(x.id)
                            changed = True
    return names


def slot_mutations(source: str, filename: str = "<seed>") -> list[tuple[str, str, int]]:
    """(rule, function, line) for each of the three rules: `_write_record` outside `_slot_cas`;
    `.unlink(` on a path from `_record_path(`/`_load_record(` outside `_slot_cas`; a
    `FileLock`/`_FileLock` on a `.review.lock` path outside `_review_slot_lock`."""
    tree = ast.parse(source, filename)
    found = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        inner = {id(x) for f in ast.walk(fn) if f is not fn and isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                 for x in ast.walk(f)}
        records = _tainted(fn, lambda v: _called(v, _RECORD_SOURCES))
        lock_paths = _tainted(fn, _has_lock_literal)
        for n in ast.walk(fn):
            if id(n) in inner or not isinstance(n, ast.Call):
                continue
            name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            if name == "_write_record" and fn.name != "_slot_cas":
                found.append(("write", fn.name, n.lineno))
            if name == "unlink" and isinstance(n.func, ast.Attribute) and fn.name != "_slot_cas":
                recv = n.func.value
                base = recv.value if isinstance(recv, ast.Subscript) else recv
                if (isinstance(base, ast.Call) and getattr(base.func, "id", None) in _RECORD_SOURCES) or \
                        (isinstance(base, ast.Name) and base.id in records):
                    found.append(("unlink", fn.name, n.lineno))
            if name in ("FileLock", "_FileLock") and fn.name != "_review_slot_lock":
                args = [*n.args, *(k.value for k in n.keywords)]
                if any(_has_lock_literal(a) or any(isinstance(x, ast.Name) and x.id in lock_paths for x in ast.walk(a))
                       for a in args):
                    found.append(("lock", fn.name, n.lineno))
    return found


def test_no_slot_mutation_outside_the_cas():
    """AC-8: the static scan over `template/scripts/process/*.py`; it flags a seeded source with
    each of its three rules."""
    seeded = {
        "write": "def f(root, b, rec):\n    _write_record(root, b, rec)\n",
        "unlink": "def f(root, b):\n    found = _load_record(root, b)\n    p, rec = found\n    p.unlink()\n",
        "lock": "def f(root, b):\n    slot = _record_path(root, b).with_suffix('.review.lock')\n"
                "    with _FileLock(slot, nonblocking=True):\n        pass\n",
    }
    for rule, src in seeded.items():
        assert [r for r, _f, _l in slot_mutations(src)] == [rule], (rule, slot_mutations(src))
    assert slot_mutations("def _slot_cas(root, b, new):\n    _write_record(root, b, new)\n"
                          "    _record_path(root, b).unlink()\n") == []
    offenders = [(rule, fn, f"{path.name}:{line}") for path in sorted(PROCESS.glob("*.py"))
                 for rule, fn, line in slot_mutations(path.read_text(encoding="utf-8"), str(path))]
    print("OFFENDERS", offenders)
    assert not offenders, f"RED: slot mutations outside `_slot_cas` — {offenders}"  # no allowlist (finding 6)


# --- compatibility guard: records from before the run id ------------------------------------------

def _as_old(p, **change) -> dict:
    """The slot's record rewritten in the base's shape: no `run_id`."""
    with p.d._review_slot_lock(p.out, BRANCH):
        rec = {k: v for k, v in (p.record() or {}).items() if k != "run_id"}
        rec.update(change)
        p.d._write_record(p.out, BRANCH, rec)
    return rec


def test_records_without_run_id_keep_base_selection(probe):
    """A record in the base's shape (no `run_id`) gets its same-second id-less report as on the
    base, is judged and stopped by the chain (its review queued and started), and is stopped by
    the CLI."""
    p = probe
    p.worker_delay(0)
    assert p.start() == 0
    p.wait_end(p.record(), "completed")
    rep = p.report("pushed", None)
    old = _as_old(p, started=rep["epoch"])
    assert p.d.session_report(old, p.d._report.read_reports(p.out)) == rep  # the base's `epoch >= started`
    p.worker_delay(30)
    p.tick()
    review = p.record()
    assert review and review["phase"] == "review" and p.reviews() == 1, review
    p.started.append(review)
    _as_old(p)
    assert p.d.stop(p.out, BRANCH, force=True) == 0 and p.record() is None


# --- AC-10: the converted mutators keep a replacement published in their window -------------------

class _Window:
    """At the first call of `d.<name>` after arming, run B publishes its record from another
    thread under the branch lock; the call waits up to 1 s for it. Code that holds the branch
    lock there makes B wait until it is done; code that does not lets B in mid-step."""

    def __init__(self, d, out, mp, name: str, b: dict, branch: str = BRANCH, *, after: bool = False):
        self.d, self.out, self.b, self.branch = d, out, b, branch
        self.fired, self.published, self.thread = False, threading.Event(), None
        real = getattr(d, name)

        def hooked(*a, **k):
            got = real(*a, **k) if after else None  # `after`: B publishes once the call has read
            if not self.fired:
                self.fired = True
                self.thread = threading.Thread(target=self._publish)
                self.thread.start()
                self.published.wait(1.0)
            return got if after else real(*a, **k)
        mp.setattr(d, name, hooked)

    def _publish(self) -> None:
        with self.d._review_slot_lock(self.out, self.branch):
            self.d._write_record(self.out, self.branch, self.b)
        self.published.set()

    def done(self) -> None:
        assert self.fired, "window not reached"
        self.thread.join(10)
        assert self.published.is_set()


def _dead_tmux_record(p, **extra) -> dict:
    return _ended_record(p, runner="tmux", tmux_window="s:7", grants="session", **extra)


def _field_writers_and_reapers_keep_a_replacement(window, probe):
    """AC-10: a same-second replacement B publishes inside each converted mutator's window —
    between `_pending_write`'s read and write, `_stop_for_prompt`'s check and unlink,
    `forget_branch`'s listing and unlink, `judge_plan_gates`' load and write. B's record is
    unchanged and on file afterwards."""
    p = probe
    d, out = p.d, p.out
    if window == "stop_for_prompt":
        a = _dead_tmux_record(p)
        dialog = ["Run command?", "  npm publish --tag next", "> 1. Yes", "  2. No", "↑/↓ Navigate · Enter select"]
        pane = {"state": "live"}
        p.mp.setattr(d, "_screen", lambda _w: dialog)
        p.mp.setattr(d, "_pane_state", lambda _w: pane["state"])
        p.mp.setattr(d, "_tmux", lambda *a_: pane.update(state="gone") or subprocess.CompletedProcess(a_, 0, "", ""))
        target = (d.grant_target(dialog) or d.dialog_line(dialog))[:d.PENDING_MAX]
    else:
        a = _ended_record(p, phase="plan" if window == "judge_plan_gates" else "execute")
    b = {**a, "run_id": os.urandom(16).hex()}  # same second, same fields: another run
    # The hook points exist on the base too, so the base runs into the same window: B publishes
    # just before the mutator's write, after `_stop_for_prompt`'s read, after the reap's listing.
    hook = {"pending_write": "_write_record", "stop_for_prompt": "_load_record", "forget_branch": "records",
            "judge_plan_gates": "_write_record"}[window]
    w = _Window(d, out, p.mp, hook, b, after=window in ("forget_branch", "stop_for_prompt"))
    if window == "pending_write":
        d._pending_write(out, BRANCH, a, {"target": "x", "text": "t", "since": 1})
    elif window == "stop_for_prompt":
        d._stop_for_prompt(out, BRANCH, a, target, d.prompt_pattern(out))
    elif window == "forget_branch":
        kept = d.forget_branch(out, BRANCH)  # the base's signature: no `wait_s`
        assert kept is None or BRANCH in kept
    else:
        head = d._out(out, "rev-parse", "HEAD")
        ctx = d.ChainContext(root=out, record=a, report=None, issue=7, worktree=out, dry_run=False, head=head)
        d.judge_plan_gates(ctx, lambda _wt: "FAILED gates: x")
    w.done()
    p.mp.undo()
    got = p.record()
    print("OBSERVED", window, got)
    assert got == b, f"RED: {window} changed or removed B, published in its window — {got}"


def test_field_writers_and_reapers_keep_a_replacement_pending_write(probe):
    """AC-10, the pending_write case."""
    _field_writers_and_reapers_keep_a_replacement("pending_write", probe)


def test_field_writers_and_reapers_keep_a_replacement_stop_for_prompt(probe):
    """AC-10, the stop_for_prompt case."""
    _field_writers_and_reapers_keep_a_replacement("stop_for_prompt", probe)


def test_field_writers_and_reapers_keep_a_replacement_forget_branch(probe):
    """AC-10, the forget_branch case."""
    _field_writers_and_reapers_keep_a_replacement("forget_branch", probe)


def test_field_writers_and_reapers_keep_a_replacement_judge_plan_gates(probe):
    """AC-10, the judge_plan_gates case."""
    _field_writers_and_reapers_keep_a_replacement("judge_plan_gates", probe)


# --- AC-17 / AC-21: a reaped record is never stranded, and the orphan pass keeps a replacement -----

@pytest.fixture
def reap_world(render, tmp_path):
    from _helpers import init_repo
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    init_repo(out)
    return out, _load_dispatch(out)


def _merged_worktree(out: Path, name: str) -> Path:
    """A worktree of branch `name` with one commit of its own, fast-forwarded into main."""
    wt = out.parent / f"wt-{name}"
    subprocess.run(["git", "worktree", "add", "-q", "-b", name, str(wt), "main"], cwd=out, check=True)
    (wt / f"{name}.txt").write_text(f"{name}\n")
    subprocess.run(["git", "add", "-A"], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-q", "-m", name], cwd=wt, check=True)
    subprocess.run(["git", "merge", "-q", "--ff-only", name], cwd=out, check=True)
    return wt


def _ended_on(d, out: Path, branch: str, wt: Path | None, **extra) -> dict:
    gone = REAL_POPEN(["true"])
    pid_start = d._proc_start(gone.pid)
    gone.wait()
    rec = {"branch": branch, "issue": 7, "phase": "execute", "tier": 2, "model": "m", "runner": "detached",
           "started": int(time.time()), "pid": gone.pid, "pid_start": pid_start or "x",
           "run_id": os.urandom(16).hex(), **({"worktree": str(wt)} if wt else {}), **extra}
    with d._review_slot_lock(out, branch):
        d._write_record(out, branch, rec)
    return rec


def _on_file(d, out: Path, branch: str) -> dict | None:
    p = d._record_path(out, branch)
    return json.loads(p.read_text()) if p.is_file() else None


def _ref(out: Path, branch: str) -> bool:
    return subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=out,
                          capture_output=True).returncode == 0


class _Holder:
    """Another thread holds `branch`'s lock until `release()`."""

    def __init__(self, d, out, branch):
        self.go, self.held = threading.Event(), threading.Event()
        self.t = threading.Thread(target=self._hold, args=(d, out, branch))
        self.t.start()
        assert self.held.wait(10)

    def _hold(self, d, out, branch):
        with d._review_slot_lock(out, branch):
            self.held.set()
            self.go.wait(30)

    def release(self):
        self.go.set()
        self.t.join(10)


def test_busy_reap_eventually_retires_the_record_after_worktree_removal(reap_world, capsys, monkeypatch):
    """AC-17 (plan review round 1, finding 5). (a) tidy's `apply_host` removes a merged
    branch's worktree with an ended record: the record goes, a tagged intent for the branch is
    no longer refused by it. (b) A reap while another thread holds the branch lock: record,
    worktree and ref stay (CR r1 B5), the notice names the branch; once released, the next reap
    retires the record through its ordinary path. (c) finish's `forget_branch` past its wait leaves one `reap-busy` hold,
    a second call adds none; the retirement in (b) closes it. (d) The orphan pass leaves alone
    a refusal record with no `worktree` and an unmerged ended `blocked` record."""
    out, d = reap_world
    # (a) tidy forgets what it removes
    wt = _merged_worktree(out, "7-tidied")
    _ended_on(d, out, "7-tidied", wt)
    spec = importlib.util.spec_from_file_location("tidy_run_identity", out / "scripts/process/tidy.py")
    tidy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tidy)
    items = tidy.collect_host_items(out)
    assert str(wt) in [str(x) for x in items["worktrees"]], items
    assert tidy.apply_host(out, {"worktrees": items["worktrees"], "local_branches": []}) == 0
    assert not wt.exists()
    left = _on_file(d, out, "7-tidied")
    print("OBSERVED (a)", left)
    assert left is None, f"RED: tidy removed the worktree and stranded its record — {left}"
    assert not any(r["branch"] == "7-tidied" for r in d._record_files(out, strict=True))  # the 4904 refusal's input
    # (b) a busy reap keeps the record and the ref, and names the branch
    wt = _merged_worktree(out, "7-busy")
    rec = _ended_on(d, out, "7-busy", wt)
    holder = _Holder(d, out, "7-busy")
    try:
        capsys.readouterr()
        d.auto_reap_worktrees(out)
        said = capsys.readouterr().err
        assert wt.exists()  # CR r1 B5: a kept record keeps its worktree too
        print("OBSERVED (b)", _on_file(d, out, "7-busy"), _ref(out, "7-busy"), said)
        assert _on_file(d, out, "7-busy") == rec and _ref(out, "7-busy"), "RED: the busy reap took the record"
        assert "7-busy record kept — its slot is busy" in said
        # (c) finish's call waits (shortened here), then holds `reap-busy` once
        monkeypatch.setattr(d, "STOP_QUEUE_WAIT_S", 0.3)
        assert "7-busy" in d.forget_branch(out, "7-busy")
        assert "7-busy" in d.forget_branch(out, "7-busy")
        busy = [h for h in d.open_holds(out) if h.get("reason") == "reap-busy"]
        assert [h["scope"] for h in busy] == ["record:7-busy"], busy
    finally:
        holder.release()
    d.auto_reap_worktrees(out)  # the slot is free: the ordinary reap retires it, worktree and ref with it
    assert _on_file(d, out, "7-busy") is None and not _ref(out, "7-busy") and not wt.exists()
    assert not [h for h in d.open_holds(out) if h.get("reason") == "reap-busy"]  # closed by the retirement
    # (d) what the orphan pass never takes
    refusal = _ended_on(d, out, "7-refused", None, launch_refusal="provider")
    subprocess.run(["git", "branch", "7-refused", "main"], cwd=out, check=True)
    gone_wt = out.parent / "wt-7-open"
    subprocess.run(["git", "branch", "7-open", "main"], cwd=out, check=True)
    subprocess.run(["git", "worktree", "add", "-q", str(gone_wt), "7-open"], cwd=out, check=True)
    (gone_wt / "o.txt").write_text("o\n")
    subprocess.run(["git", "add", "-A"], cwd=gone_wt, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "open"], cwd=gone_wt, check=True)
    subprocess.run(["git", "worktree", "remove", "--force", str(gone_wt)], cwd=out, check=True)
    blocked = _ended_on(d, out, "7-open", gone_wt)
    d.auto_reap_worktrees(out)
    assert _on_file(d, out, "7-refused") == refusal and _on_file(d, out, "7-open") == blocked


def test_orphan_reap_keeps_replacement_published_after_candidate_scan(reap_world, monkeypatch):
    """AC-21 (plan review round 2, finding 4): the orphan pass judged A (worktree gone, merged);
    B publishes in the slot after that scan. `forget_branch` is bound to A: B stays."""
    out, d = reap_world
    wt = _merged_worktree(out, "7-orphan")
    subprocess.run(["git", "worktree", "remove", str(wt)], cwd=out, check=True)
    a = _ended_on(d, out, "7-orphan", wt)
    b = {**a, "run_id": os.urandom(16).hex()}
    real, scans = d._has_own_commits, []

    def own_commits(root, branch):
        got = real(root, branch)
        scans.append(sys._getframe(1).f_code.co_name)
        if scans[-1] == "_reap_orphans":  # the candidate scan's last check passed A: now B publishes
            with d._review_slot_lock(out, "7-orphan"):
                d._write_record(out, "7-orphan", b)
        return got
    monkeypatch.setattr(d, "_has_own_commits", own_commits)
    d.auto_reap_worktrees(out)
    monkeypatch.undo()
    got = _on_file(d, out, "7-orphan")
    print("OBSERVED", scans, got)
    assert got == b, f"RED: the orphan pass retired B, which it never judged — {got}"


# --- code review r1, blocker 1: a steward's block never lands between the final check and the spawn

def _steward_line_after_the_final_slot_check(probe, state: str) -> dict:
    """CR r1 B1 / r2 B1: a drained execute row over A's ended, silent record passes its final
    slot check under the branch lock; right then the steward runs `report.py <state> --by
    steward` (a state C7 protects). The line is appended under the same lock: it is not in the
    stream when B's record is published (the start saw the slot as it was, or the line comes
    after B). Returns B's record."""
    p = probe
    d, out = p.d, p.out
    _ended_silent(p)
    _queue_execute(p)
    p.worker_delay(30)
    real_check, real_publish = d._slot_refusal, d._publish_slot
    steward: dict = {}

    def steward_blocks():
        cls = ("--class", "other") if state == "blocked" else ()
        steward["cli"] = _report_cli(out, {}, state, "--by", "steward", "--worker", BRANCH, "--issue", "7",
                                     *cls, "--note", "steward: hold this branch")

    def checked(root, branch, admitted):
        why = real_check(root, branch, admitted)
        if why is None and "thread" not in steward:
            steward["thread"] = threading.Thread(target=steward_blocks)
            steward["thread"].start()
            steward["thread"].join(3.0)  # it cannot append while this start holds the branch lock
        return why

    def published(root, spec):
        steward["at_publish"] = [r for r in d._report.read_reports(root)
                                 if r.get("worker") == BRANCH and r.get("by") == "steward"]
        return real_publish(root, spec)
    p.mp.setattr(d, "_slot_refusal", checked)
    p.mp.setattr(d, "_publish_slot", published)
    p.tick()
    assert "thread" in steward, "window not reached: the drained start never passed its final check"
    steward["thread"].join(30)
    assert steward["cli"].returncode == 0, steward["cli"].stderr
    print("OBSERVED", steward.get("at_publish"))
    assert steward.get("at_publish") == [], \
        f"RED: the steward's {state} was appended inside the start's final lock section — {steward.get('at_publish')}"
    b = p.record()
    p.started.append(b)
    p.mp.undo()
    return b


def test_steward_block_after_the_final_slot_check_waits_for_the_publication(probe):
    """CR r1 B1: the `blocked` case; once the line lands in B's start second, `steward_held`
    holds B's publication."""
    b = _steward_line_after_the_final_slot_check(probe, "blocked")
    out = probe.out
    import execute_publish  # noqa: PLC0415 — the rendered sibling, on sys.path through dispatch
    assert execute_publish.steward_held(out, b), "the steward's block in B's start second does not hold B"


def test_steward_failed_after_the_final_slot_check_waits_for_the_publication(probe):
    """CR r2 B1: the `failed` case — C7 protects a `failed` as it does a `blocked`, so the line
    takes the same branch lock."""
    _steward_line_after_the_final_slot_check(probe, "failed")


# --- code review r1, blocker 2: a launch nothing admitted fails closed -----------------------------

def test_a_launch_nothing_admitted_fails_closed(lab, capsys, tmp_path):
    """CR r1 B2: `launch()` with `admitted=None` expects an empty slot — over an occupied one it
    refuses (rc 3), spawns nothing and leaves the record; over an empty one the record it
    publishes carries a minted 32-hex `run_id`, which the worker's PROCESS_RUN_ID equals."""
    out, d, _codex, spy, _norm = lab()
    other = {"branch": "7-seam", "issue": 7, "phase": "execute", "started": 1, "run_id": "e" * 32}
    with d._review_slot_lock(out, "7-seam"):
        d._write_record(out, "7-seam", other)
    seam.SPAWN_RUN_IDS.clear()
    rc = d.launch(out, seam._seam_spec(d, out, tmp_path))
    on_file = json.loads(d._record_path(out, "7-seam").read_text())
    print("OBSERVED", rc, on_file, spy.calls)
    assert on_file == other, f"RED: a launch nothing admitted wrote over the slot's run — {on_file}"
    assert rc == 3 and spy.calls == []
    with d._review_slot_lock(out, "7-seam"):
        d._record_path(out, "7-seam").unlink()
    assert d.launch(out, seam._seam_spec(d, out, tmp_path)) == 0
    rec = json.loads(d._record_path(out, "7-seam").read_text())
    assert re.fullmatch(r"[0-9a-f]{32}", rec.get("run_id") or ""), f"RED: published without a run id — {rec}"
    assert seam.SPAWN_RUN_IDS == [rec["run_id"]]


# --- code review r1, blockers 3-6: cleanup acts only on the run it judged -------------------------

def _load_tidy(out: Path):
    spec = importlib.util.spec_from_file_location("tidy_run_identity", out / "scripts/process/tidy.py")
    tidy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tidy)
    return tidy


def test_cleanup_never_acts_on_a_replacement(reap_world, monkeypatch):
    """CR r1 B3 (a): a stale reap bound to A finds B in the slot: B's record and B's issue
    placement both stay."""
    out, d = reap_world
    wt = _merged_worktree(out, "7-stale")
    a = _ended_on(d, out, "7-stale", wt)
    b = {**a, "run_id": os.urandom(16).hex()}
    with d._review_slot_lock(out, "7-stale"):
        d._write_record(out, "7-stale", b)
    d._remember_issue(out, 7, "7-stale")
    d.forget_branch(out, "7-stale", expect=a, wait_s=0)
    placed = d.issues_of(out, "7-stale")
    print("OBSERVED (a)", _on_file(d, out, "7-stale"), placed)
    assert _on_file(d, out, "7-stale") == b
    assert placed == {7}, f"RED: a reap bound to A cleared B's issue placement — {placed}"


def test_tidy_retires_only_the_run_it_judged(reap_world, monkeypatch):
    """CR r1 B3 (b): tidy judges A before it removes the worktree; B publishes while the
    worktree is removed: B stays."""
    out, d = reap_world
    wt = _merged_worktree(out, "7-tidy")
    a = _ended_on(d, out, "7-tidy", wt)
    b = {**a, "run_id": os.urandom(16).hex()}
    tidy = _load_tidy(out)
    items = tidy.collect_host_items(out)
    real = d.remove_worktree

    def removed_then_b(root, path, base):
        got = real(root, path, base)
        with d._review_slot_lock(out, "7-tidy"):
            d._write_record(out, "7-tidy", b)
        return got
    monkeypatch.setattr(d, "remove_worktree", removed_then_b)
    monkeypatch.setitem(sys.modules, "dispatch", d)
    tidy.apply_host(out, {"worktrees": [x for x in items["worktrees"] if str(x) == str(wt)], "local_branches": []})
    monkeypatch.undo()
    got = _on_file(d, out, "7-tidy")
    print("OBSERVED", got)
    assert got == b, f"RED: tidy retired B, published after it judged A — {got}"


def test_retirement_rereads_liveness_under_the_lock(reap_world, monkeypatch):
    """CR r1 B4: listed ended, the record reads live (or unknown) on its re-read under the branch
    lock: it is kept and named, and no tmux window is killed."""
    out, d = reap_world
    for state in ("live", "unknown"):
        branch = f"7-{state}"
        rec = _ended_on(d, out, branch, None, runner="tmux", tmux_window=f"s:{state}")
        listed, kills = [{**r, "alive": False, "state": "dead"} for r in d.records(out)], []  # listed ended
        monkeypatch.setattr(d, "records", lambda _root, _l=listed: [dict(r) for r in _l])
        monkeypatch.setattr(d, "_probe_liveness",
                            lambda r, _s=state: {**r, "alive": _s == "live", "state": _s})
        monkeypatch.setattr(d, "_tmux", lambda *a: (kills.append(a) if a[0] == "kill-window" else None)
                            or subprocess.CompletedProcess(a, 0, "", ""))
        kept = d.forget_branch(out, branch, wait_s=0)
        monkeypatch.undo()
        print("OBSERVED", state, _on_file(d, out, branch), kills)
        assert _on_file(d, out, branch) == rec and not kills, \
            f"RED: retired a run that reads {state} under the lock — {kills}"
        assert branch in kept


def test_a_busy_reap_keeps_the_worktree_and_the_placement(reap_world, monkeypatch):
    """CR r1 B5 (a): an expired empty worktree (no commits of its own) whose slot is busy: the
    reap keeps the worktree, the record and the ref; once free, the next reap removes all
    three."""
    out, d = reap_world
    wt = out.parent / "wt-7-empty"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "7-empty", str(wt), "main"], cwd=out, check=True)
    rec = _ended_on(d, out, "7-empty", wt, started=1)
    monkeypatch.setattr(d, "_empty_worktree_grace_s", lambda: 0)
    monkeypatch.setattr(d, "_empty_worktree_age_s", lambda *_a: 10 ** 6)
    holder = _Holder(d, out, "7-empty")
    try:
        d.auto_reap_worktrees(out)
        print("OBSERVED (a)", wt.exists(), _on_file(d, out, "7-empty"), _ref(out, "7-empty"))
        assert wt.exists() and _on_file(d, out, "7-empty") == rec and _ref(out, "7-empty"), \
            "RED: the busy reap removed the worktree and stranded the record"
    finally:
        holder.release()
    d.auto_reap_worktrees(out)
    assert not wt.exists() and _on_file(d, out, "7-empty") is None and not _ref(out, "7-empty")


def test_a_busy_record_of_another_branch_keeps_the_issue_placed(reap_world):
    """CR r1 B5 (b): a busy abandoned record on another branch for the merged issue keeps the
    issue placed, so the next call selects and retires it."""
    out, d = reap_world
    _merged_worktree(out, "8-done")
    d._remember_issue(out, 8, "8-done")
    old = _ended_on(d, out, "8-abandoned", None, issue=8)
    holder = _Holder(d, out, "8-abandoned")
    try:
        d.forget_branch(out, "8-done", wait_s=0)
    finally:
        holder.release()
    print("OBSERVED", d.issues_of(out, "8-done"), _on_file(d, out, "8-abandoned"))
    assert d.issues_of(out, "8-done") == {8}, "RED: the placement was cleared with a kept record — it strands"
    assert _on_file(d, out, "8-abandoned") == old
    assert not d.forget_branch(out, "8-done", wait_s=0)
    assert _on_file(d, out, "8-abandoned") is None and d.issues_of(out, "8-done") == set()


def test_the_orphan_pass_never_deletes_a_moved_ref(reap_world, monkeypatch):
    """CR r1 B6: the orphan pass judged a merged ref; the ref moves to unmerged work before the
    deletion. The record is retired, the ref stays at its new tip."""
    out, d = reap_world
    wt = _merged_worktree(out, "7-moved")
    subprocess.run(["git", "worktree", "remove", str(wt)], cwd=out, check=True)
    _ended_on(d, out, "7-moved", wt)
    tip = {}
    real = d.forget_branch

    def moved_then_forget(root, branch, **kw):  # new work lands on the ref after the judgment
        if branch == "7-moved" and not tip:
            subprocess.run(["git", "checkout", "-q", "7-moved"], cwd=out, check=True)
            (out / "new.txt").write_text("new\n")
            subprocess.run(["git", "add", "new.txt"], cwd=out, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "new work"], cwd=out, check=True)
            tip["oid"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True,
                                        text=True).stdout.strip()
            subprocess.run(["git", "checkout", "-q", "main"], cwd=out, check=True)
        return real(root, branch, **kw)
    monkeypatch.setattr(d, "forget_branch", moved_then_forget)
    d.auto_reap_worktrees(out)
    monkeypatch.undo()
    assert tip, "window not reached: the orphan pass never retired the record"
    now = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/heads/7-moved"], cwd=out,
                         capture_output=True, text=True).stdout.strip()
    print("OBSERVED", tip, now)
    assert now == tip["oid"], f"RED: the orphan pass force-deleted a ref that moved to new work — {now!r}"
    assert _on_file(d, out, "7-moved") is None
