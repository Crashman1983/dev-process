"""Codex continue (#558, the Codex arm, `autopilot.continue_codex`): the supervisor captures the
plan author's thread and the head it saw the worker alive at, resumes it with `codex exec resume`,
and proves the thread at the resumed run's first event; the chain holds any report of a resumed run
without that proof (`resume-unproven`).

Two kinds of tests:
- the supervisor itself (`C.launch`/`activate` or `C.supervise` in process) on a fake `codex`
  worker that prints a chosen first line, sleeps, writes a file and exits with a chosen code;
- `dispatch start`, the chain and the drain on the launch seam's `lab` (the supervisor process is a
  stand-in there, so the evidence the supervisor would write is written by the test)."""
import ast
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_dispatch_codex import _variant, fake_codex, mods as mods  # noqa: F401
from test_dispatch_continue import BRANCH, PLAN, _commit, _git, _plan_pass
from test_dispatch_launch_seam import _local_policy, _record, _start, lab as lab  # noqa: F401

THREAD = "01a29440-b664-71f0-be8e-215b8090aa87"  # the shape the CLI prints (task 0)
OTHER = "01a29440-0000-7000-8000-000000000000"
ARMED = {"autopilot": {"repair": True, "continue": True, "continue_codex": True}}
CONTINUE_ONLY = {"autopilot": {"repair": True, "continue": True}}
EFFORT_COMMAND = "{bin} exec --model {model} --sandbox workspace-write -c model_reasoning_effort={effort} {prompt}"


def started(thread: str) -> str:
    return json.dumps({"type": "thread.started", "thread_id": thread})


def has_codex_continue(codex) -> None:
    """At the base there is no Codex arm: an assertion, not an AttributeError further down."""
    for name in ("capture", "proven", "resumed", "resume_executable"):
        assert callable(getattr(codex, name, None)), f"this supervisor has no `{name}` (#558, Codex arm)"


# --- the fake worker ----------------------------------------------------------------------------

def worker(where: Path, name: str = "codex") -> Path:
    """A `codex` worker. Its last argument is its script (JSON): `first` (a line printed at once),
    `sleep` (seconds after it), `write` (a file written then, with the time in ns), `commit` (a file
    committed then), `after` (seconds after the write), `code` (the exit), `ignore_term`."""
    where.mkdir(parents=True, exist_ok=True)
    binary = where / name
    binary.write_text(f"#!{sys.executable}\n" + """import json, os, pathlib, signal, subprocess, sys, time
s = json.loads(sys.argv[-1]) if sys.argv[-1].startswith('{') else {}
if s.get('ignore_term'):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if s.get('first') is not None:
    print(s['first'], flush=True)
time.sleep(s.get('sleep', 0))
if s.get('write'):
    pathlib.Path(s['write']).write_text(str(time.time_ns()))
if s.get('commit'):
    pathlib.Path(s['commit']).write_text('work')
    subprocess.run(['git', 'add', '-A'], check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'work'], check=True)
time.sleep(s.get('after', 0))
raise SystemExit(s.get('code', 0))
""")
    binary.chmod(0o755)
    return binary


def _repo(where: Path) -> Path:
    where.mkdir(parents=True, exist_ok=True)
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["commit", "-q", "--allow-empty", "-m", "base"]):
        _git(where, *args)
    return where


def _resume_argv(binary: Path, thread: str, script: dict) -> list[str]:
    return [str(binary), "exec", "resume", "--json", "-c", "sandbox_mode=workspace-write", "-m", "gpt-6-sol",
            thread, json.dumps(script)]


def _wait(codex, d, rec, timeout: float = 60) -> str:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        got = codex.outcome(rec, d._same_process(rec))
        if got in ("completed", "failed", "interrupted"):
            return got
        time.sleep(0.03)
    pytest.fail("no terminal receipt")


def _wait_for(cond, timeout: float = 15) -> None:
    until = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > until:
            pytest.fail("timed out")
        time.sleep(0.02)


def _evidence(rec: dict, name: str) -> dict | None:
    path = Path(rec["evidence"]) / name
    return json.loads(path.read_text()) if path.is_file() else None


@pytest.fixture
def sv(mods, tmp_path):
    """The supervisor's modules, a git checkout and the fake worker."""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    return d, codex, out, _repo(tmp_path / "wt"), worker(tmp_path / "bin")


# --- AC-1: the capture is the supervisor's evidence ---------------------------------------------

def test_codex_plan_capture_is_supervisor_evidence(sv, tmp_path):
    """AC-1 (the supervisor): `capture.json` names the worker's thread and a `head_alive` read while
    it ran; without `capture=True`, `C.executable` still refuses `--json`."""
    d, codex, _out, wt, binary = sv
    argv = [str(binary), "exec", "--json", "--model", "gpt-6-sol", "--sandbox", "workspace-write", "p"]
    with pytest.raises(ValueError):
        codex.executable(argv, "gpt-6-sol", "plan", None)
    has_codex_continue(codex)
    assert codex.executable(argv, "gpt-6-sol", "plan", None, capture=True)
    with pytest.raises(ValueError):  # `--json` once, at its one place
        codex.executable([*argv[:3], "--json", *argv[3:]], "gpt-6-sol", "plan", None, capture=True)
    head = _git(wt, "rev-parse", "HEAD")
    rec = codex.launch(tmp_path / "ev", [str(binary), "exec", "--json", "--model", "m", "--sandbox",
                                         "workspace-write", json.dumps({"first": started(THREAD), "sleep": 1.2})],
                       wt, os.environ.copy(), {"phase": "plan", "model": "m"}, deadline_s=60, bind={"capture": True})
    assert json.loads((Path(rec["evidence"]) / "launch.json").read_text())["continue"] == {"capture": True}
    codex.activate(rec)
    assert _wait(codex, d, rec) == "completed"
    got = codex.capture(rec)
    assert got is not None and got["thread_id"] == THREAD and got["head_alive"] == head, got
    assert {k: got[k] for k in ("invocation", "pid", "pid_start")} == {k: rec[k] for k in ("invocation", "pid",
                                                                                            "pid_start")}
    assert codex.capture({**rec, "pid_start": "another"}) is None  # another run's evidence


def test_codex_plan_capture_argv_through_start(lab, capsys, home, monkeypatch):
    """AC-1 (the start): armed both, the Codex plan argv has `--json` right after `exec` (after
    `--ignore-user-config` under isolation) and `launch.json` has `continue.capture`, never the
    record copy."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    for isolated in (False, True):
        _local_policy(c.out, {"autopilot": {**ARMED["autopilot"], "codex_isolation": isolated}})
        rec = c.plan_record()
        launch = json.loads((Path(rec["evidence"]) / "launch.json").read_text())
        want = ["exec", *(["--ignore-user-config"] if isolated else []), "--json", "--model"]
        assert launch["argv"][1:1 + len(want)] == want, launch["argv"]
        assert launch.get("continue") == {"capture": True} and "continue" not in launch["record"], launch
        c.drop_record()


# --- AC-2: only a head the supervisor saw alive binds ------------------------------------------

class _InProcess:
    """`C.supervise` in this process (its signal handlers restored afterwards)."""

    def __init__(self, d, codex, monkeypatch):
        self.d, self.codex, self.mp = d, codex, monkeypatch

    def run(self, evidence: Path, wt: Path, argv: list[str], rec: dict, bind: dict) -> int:
        evidence.mkdir(parents=True)
        (evidence / "launch.json").write_text(json.dumps(
            {"argv": argv, "cwd": str(wt), "deadline_s": 60, "record": rec, "continue": bind}))
        (evidence / "go").touch()
        saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            return self.codex.supervise(evidence)
        finally:
            for s, h in saved.items():
                signal.signal(s, h)


def test_capture_binds_only_a_head_seen_alive(lab, capsys, home, monkeypatch, tmp_path):
    """AC-2: (a) a plan edit committed after the worker exits, from the post-reap step inside
    `supervise`, is not `head_alive`: no ledger row, the execute starts fresh (`no-session-id`);
    (b) a commit by the steward between the exit and the handoff: the same; (c) the plan's supervisor
    still alive at the handoff, HEAD equal to `head_alive`: the row is written and the review carries
    `author_session`."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    has_codex_continue(c.C)
    # (a) the real supervisor, in process: the worker writes the plan; after the reap a commit lands
    rec = c.plan_record()
    wt = Path(rec["worktree"])
    _commit(wt, PLAN, "# seam\n\ntier: 3\nissue: #7\n\n## Decisions\n", "plan")
    real_head = c.C._head
    late: list[str] = []

    def post_reap(cwd):
        if not late:
            late.append(_commit(wt, PLAN, "- [ ] a task written after the worker ended\n", "late", append=True))
        return real_head(cwd)
    monkeypatch.setattr(c.C, "_head", post_reap)
    me = {**rec, "pid": os.getpid(), "pid_start": c.d._proc_start(os.getpid())}
    binary = worker(tmp_path / "wbin", "fakeworker")  # the seam's spy stands in for any `codex` word
    _InProcess(c.d, c.C, monkeypatch).run(
        Path(me["evidence"]).parent / "inproc", wt,
        [str(binary), "exec", "--json", "x", json.dumps({"first": started(THREAD), "sleep": 0.8})],
        {**me, "evidence": str(Path(me["evidence"]).parent / "inproc")}, {"capture": True})
    me["evidence"] = str(Path(me["evidence"]).parent / "inproc")
    got = c.C.capture(me)
    assert got is not None and late and got["head_alive"] != late[0], (got, late)
    assert c.d.continue_carry(c.out, me, {"phase": "review", "plan_review": True}) == {}
    assert [r for r in c.d.continue_rows(c.out) if r["kind"] == "session"] == []
    # (b) a steward commit after the exit; (c) HEAD still the confirmed head
    for case in ("steward", "alive"):
        c.drop_record()
        rec = c.plan_record()
        wt = Path(rec["worktree"])
        head = _commit(wt, PLAN, f"# seam {case}\n\ntier: 3\nissue: #7\n\n## Decisions\n", f"plan {case}")
        c.capture(rec, head)
        if case == "steward":
            _commit(wt, "notes.md", "steward\n", "steward note")
        carried = c.d.continue_carry(c.out, rec, {"phase": "review", "plan_review": True})
        if case == "steward":
            assert carried == {}, carried
        else:
            assert carried["author_session"]["session"] == THREAD, carried
            [row] = [r for r in c.d.continue_rows(c.out) if r["kind"] == "session"]
            assert (row["harness"], row["end_head"], row["session"]) == ("codex", head, THREAD)


# --- AC-3: the resume argv and its checker --------------------------------------------------------

def test_codex_resume_shape_and_its_checker(lab, capsys, home, monkeypatch):
    """AC-3: the resume argv is W5's shape (`-c sandbox_mode=workspace-write`, no `--sandbox`, no
    approval flag, `--ignore-user-config` exactly under isolation, the effort as `-c`);
    `resume_executable` refuses every other option and a foreign binary."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    has_codex_continue(c.C)
    import _launchers  # noqa: PLC0415

    entry = _launchers.entry({}, "codex")
    assert entry.resume is not None, "the codex entry has no resume slot"
    binary = str(c.bin.resolve())
    fresh = [binary, "exec", "--model", "gpt-6-sol", "--sandbox", "workspace-write", "-c",
             "model_reasoning_effort=high", "the prompt"]
    state = {"session": THREAD, "model": "gpt-6-sol", "effort": "high", "root": str(c.out)}
    got = entry.resume(state, fresh)
    assert got == [binary, "exec", "resume", "--json", "-c", "sandbox_mode=workspace-write", "-c",
                   "model_reasoning_effort=high", "-m", "gpt-6-sol", THREAD, "the prompt"], got
    _local_policy(c.out, {"autopilot": {**ARMED["autopilot"], "codex_isolation": True}})
    iso = [*fresh[:2], "--ignore-user-config", *fresh[2:]]
    got = entry.resume(state, iso)
    assert got[:5] == [binary, "exec", "resume", "--ignore-user-config", "--json"], got
    # no effort in the fresh argv: none on the resume
    plain = [binary, "exec", "--model", "gpt-6-sol", "--sandbox", "workspace-write", "p"]
    assert "model_reasoning_effort" not in " ".join(entry.resume({**state, "effort": None}, plain)[:-1])
    ok = dict(model="gpt-6-sol", effort=None, session=THREAD, isolated=False)
    good = [binary, "exec", "resume", "--json", "-c", "sandbox_mode=workspace-write", "-m", "gpt-6-sol", THREAD, "p"]
    assert c.C.resume_executable(good, **ok)
    for bad in ([*good[:3], "--sandbox", "workspace-write", *good[3:]],
                [*good[:3], "--approve-for-me", *good[3:]],
                [*good[:3], "--dangerously-bypass-approvals-and-sandbox", *good[3:]],
                [*good[:3], "--last", *good[3:]],
                [*good[:3], "--skip-git-repo-check", *good[3:]],
                ["/bin/echo", *good[1:]],
                [*good[:-2], OTHER, "p"]):
        with pytest.raises(ValueError):
            c.C.resume_executable(bad, **ok)
    # a refused shape through `start`: rc 3, nothing spawned
    c.ready()
    c.mp.setattr(c.C, "resume_executable", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("refused")))
    got = c.execute()
    assert got["rc"] == 3 and c.spawned() == [], got


# --- AC-4: admission ------------------------------------------------------------------------------

@pytest.mark.parametrize("case", ["effort", "effort-isolated", "own-session", "last", "approval", "model",
                                  "rollout", "approval-late"])
def test_codex_admission_misses_and_effort(lab, capsys, home, monkeypatch, case):
    """AC-4: `-c model_reasoning_effort=…` in the template is admitted (also under isolation);
    `exec resume` or `--last` gives `own-session-flags`; approval armed: no capture on the plan and
    a fresh execute (`approval-on-resume`) with the fresh argv byte for byte; a model change gives
    `model-changed`, a missing rollout `transcript-missing`; approval armed between admission and
    `shape` gives rc 3 and no spawn; the claude `own_session_flags` is unchanged."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    assert c.d.own_session_flags(["claude", "-c"]) is True  # the claude check keeps `-c`
    if case == "approval":
        _local_policy(c.out, {"autopilot": {**ARMED["autopilot"], "codex_auto_approval": True}})
        rec = c.plan_record()
        launch = json.loads((Path(rec["evidence"]) / "launch.json").read_text())
        assert "--json" not in launch["argv"] and "continue" not in launch, launch
        c.drop_record()
        _local_policy(c.out, ARMED)
    if case in ("effort", "effort-isolated"):
        c.template(EFFORT_COMMAND, effort="medium")
    c.ready()
    if case == "effort-isolated":
        _local_policy(c.out, {"autopilot": {**ARMED["autopilot"], "codex_isolation": True}})
    if case == "own-session":
        c.template("{bin} exec resume --model {model} --sandbox workspace-write {prompt}")
    if case == "last":
        c.template("{bin} exec --last --model {model} --sandbox workspace-write {prompt}")
    if case == "approval":
        _local_policy(c.out, {"autopilot": {**ARMED["autopilot"], "codex_auto_approval": True}})
    if case == "model":
        c.session_row(model="gpt-other")
    if case == "rollout":
        c.rollout.unlink()
    if case == "approval-late":
        real = c.d.continue_admission

        def admit_then_arm(*a, **k):
            got = real(*a, **k)
            _local_policy(c.out, {"autopilot": {**ARMED["autopilot"], "codex_auto_approval": True}})
            return got
        c.mp.setattr(c.d, "continue_admission", admit_then_arm)
    got = c.execute()
    reason = {"own-session": "own-session-flags", "last": "own-session-flags", "approval": "approval-on-resume",
              "model": "model-changed", "rollout": "transcript-missing"}.get(case)
    if case == "approval-late":
        assert got["rc"] == 3 and c.spawned() == [], got
        return
    if case in ("own-session", "last"):  # the base's strict shape then refuses the fresh start
        assert f"dispatch: continue → fresh ({reason})" in got["out"], got
        return
    if reason is None:
        assert got["rc"] == 0 and any("resuming the plan author's session" in ln for ln in got["out"]), got
        argv = c.launch()["argv"]
        assert argv[1:3] == ["exec", "resume"] and argv[-2] == THREAD, argv
        assert ("--ignore-user-config" in argv) is (case == "effort-isolated")
        assert "model_reasoning_effort=medium" in argv
        return
    assert got["rc"] == 0 and f"dispatch: continue → fresh ({reason})" in got["out"], got
    argv = c.launch()["argv"]
    assert "resume" not in argv[1:3] and "--json" not in argv, argv
    if case == "approval":  # the fresh argv byte for byte: the approved shape of the base
        assert argv[1:3] == ["exec", "--approve-for-me"], argv


# --- AC-5: the supervisor's verdict ---------------------------------------------------------------

@pytest.mark.parametrize("case", ["right", "other-thread", "other-event", "no-line", "exit-1"])
def test_resume_outcome_is_proven_in_the_supervisor(sv, tmp_path, case):
    """AC-5: the right thread with exit 0 is `completed`, `verified: true`, with `proof.json` written
    before the worker's first file write; another thread or another first event ends the worker
    before its later write and is `failed`, also with exit 0 (publication: `not-completed`); no line
    is `failed` and unverified; exit 1 on the right thread is `failed` with its proof; one attempt."""
    d, codex, out, wt, binary = sv
    has_codex_continue(codex)
    mark = tmp_path / "written"
    first = {"right": started(THREAD), "other-thread": started(OTHER), "exit-1": started(THREAD),
             "other-event": json.dumps({"type": "turn.started"}), "no-line": None}[case]
    script = {"first": first, "sleep": 1.0, "write": str(mark), "code": 1 if case == "exit-1" else 0}
    rec = codex.launch(tmp_path / "ev", _resume_argv(binary, THREAD, script), wt, os.environ.copy(),
                       {"phase": "execute", "model": "gpt-6-sol"}, deadline_s=60, bind={"resume": THREAD})
    codex.activate(rec)
    status = _wait(codex, d, rec)
    terminal = _evidence(rec, "terminal.json")
    proof = Path(rec["evidence"]) / "proof.json"
    assert terminal["attempt"] == 1 and _evidence(rec, "started.json")["attempt"] == 1
    if case == "right":
        assert status == "completed" and terminal["resume"] == {"session": THREAD, "thread_id": THREAD,
                                                                 "verified": True}, terminal
        assert proof.stat().st_mtime_ns <= int(mark.read_text()), "the proof came after the first write"
        assert codex.proven(rec) and codex.resumed(rec)
        return
    if case == "exit-1":  # the thread is proven; the exit is judged as a fresh execute's
        assert status == "failed" and terminal["resume"]["verified"] is True and codex.proven(rec), terminal
        return
    assert status == "failed" and terminal["resume"]["verified"] is False, terminal
    assert not proof.exists() and not codex.proven(rec) and codex.resumed(rec)
    if case in ("other-thread", "other-event"):
        assert not mark.exists(), "the worker ran past the thread check"
        import execute_publish  # noqa: PLC0415

        assert execute_publish.publish_one(out, {**rec, "branch": "7-x", "result": str(tmp_path / "none.json")}, d, codex,
                                           dry_run=True) == "not-completed"


def test_resume_refuses_a_foreign_argv_before_the_spawn(sv, tmp_path):
    """W6.1: a bound resume whose argv is not `exec resume … <thread> <prompt>` starts no worker."""
    d, codex, _out, wt, binary = sv
    has_codex_continue(codex)
    mark = tmp_path / "written"
    argv = _resume_argv(binary, OTHER, {"first": started(OTHER), "write": str(mark)})
    rec = codex.launch(tmp_path / "ev", argv, wt, os.environ.copy(), {"phase": "execute", "model": "m"},
                       deadline_s=60, bind={"resume": THREAD})
    codex.activate(rec)
    assert _wait(codex, d, rec) == "failed" and not mark.exists()
    assert _evidence(rec, "started.json") is None


# --- AC-6: stop wins ----------------------------------------------------------------------------

def _hanging_git(where: Path, sentinel: Path) -> None:
    """A `git` on PATH whose first `rev-parse HEAD` hangs while `sentinel` exists (it removes the
    sentinel, so every later call is the real git)."""
    where.mkdir(parents=True, exist_ok=True)
    real = subprocess.run(["sh", "-c", "command -v git"], capture_output=True, text=True).stdout.strip()
    g = where / "git"
    g.write_text(f"""#!/bin/sh
case "$*" in *rev-parse*HEAD*)
  if [ -e {sentinel} ]; then rm -f {sentinel}; touch {sentinel}.hung; sleep 60; fi;;
esac
exec {real} "$@"
""")
    g.chmod(0o755)


@pytest.mark.parametrize("case", ["resumed", "mismatch-ending", "capture-git-hangs"])
def test_stop_wins_over_the_resume_check(sv, tmp_path, monkeypatch, case):
    """AC-6: `dispatch stop` gives `interrupted` with `stop_owned` true and the record removed:
    during a resumed run, during the supervisor's own mismatch ending, and during a capture run whose
    `git rev-parse` hangs."""
    d, codex, out, wt, binary = sv
    has_codex_continue(codex)
    env = os.environ.copy()
    bind = {"resume": THREAD}
    argv = _resume_argv(binary, THREAD, {"first": started(THREAD), "sleep": 60})
    if case == "mismatch-ending":
        argv = _resume_argv(binary, THREAD, {"first": started(OTHER), "sleep": 60, "ignore_term": True})
    if case == "capture-git-hangs":
        sentinel = tmp_path / "hang"
        sentinel.touch()
        _hanging_git(tmp_path / "gitbin", sentinel)
        env["PATH"] = f"{tmp_path / 'gitbin'}{os.pathsep}{env['PATH']}"
        argv = [str(binary), "exec", "--json", "x", json.dumps({"first": started(THREAD), "sleep": 60})]
        bind = {"capture": True}
    meta = {"phase": "execute", "model": "m", "branch": "7-x", "issue": 7, "worktree": str(wt),
            "start_head": _git(wt, "rev-parse", "HEAD")}
    rec = codex.launch(tmp_path / "ev", argv, wt, env, meta,
                       deadline_s=120, bind=bind)
    d._write_record(wt, "7-x", {**rec, "harness": "codex"})
    codex.activate(rec)
    ev = Path(rec["evidence"])
    if case == "resumed":
        _wait_for(lambda: (ev / "proof.json").exists())
    elif case == "mismatch-ending":
        _wait_for(lambda: "ending the worker" in (ev / "supervisor.log").read_text())
    else:
        _wait_for(lambda: Path(f"{tmp_path / 'hang'}.hung").exists())
    t0 = time.monotonic()
    assert d._stop(wt, "7-x", force=True, keep_report=True) == 0
    assert time.monotonic() - t0 < 12
    assert codex.outcome(rec, False) == "interrupted" and not d._record_path(wt, "7-x").exists()


# --- the chain: a resumed record's reports wait for the proof (AC-5a to AC-5c, AC-7) ----------------

PUSHED_FACTS = (("work_complete_on_origin", True), ("new_code_on_origin", True), ("_tip_on_origin", "a" * 40),
                ("rebuild_needs_plan_review", []), ("review_conflict", None))


def _pushed_facts(c) -> None:
    for name, value in PUSHED_FACTS:
        c.mp.setattr(c.d, name, lambda *_a, _v=value, **_k: _v)


def _holds(c, reason: str) -> list[dict]:
    return [h for h in c.d.open_holds(c.out) if h.get("reason") == reason]


def test_wrong_thread_push_cannot_advance_chain(lab, capsys, home, monkeypatch):
    """AC-5a: a resumed run that pushed and reported `pushed` before its thread check holds
    `resume-unproven`: no successor, nothing stopped, no record written; the hold stands once the
    supervisor ended the worker (its `failed` receipt). A right thread that reports before its proof
    holds too, and the tick after `proof.json` exists queues the code review."""
    c = CodexWork(lab, capsys, home, monkeypatch, armed=CONTINUE_ONLY)
    c.bound_record()
    _pushed_facts(c)
    before = c.d._record_path(c.out, BRANCH).read_bytes()
    c.report("pushed")
    c.tick()
    assert c.queued() == [] and _holds(c, "resume-unproven"), capsys.readouterr()
    assert c.d._record_path(c.out, BRANCH).read_bytes() == before
    c.end("failed", 0, verified=False)  # the supervisor ended the wrong thread
    c.tick()
    assert c.queued() == [] and _holds(c, "resume-unproven"), capsys.readouterr()
    assert c.d._record_path(c.out, BRANCH).read_bytes() == before
    # the right thread, its report before the proof
    c.drop_record()
    rec = c.bound_record()
    c.report("pushed")
    c.end("completed", 0, verified=True)
    c.tick()
    assert c.queued() == [] and _holds(c, "resume-unproven"), capsys.readouterr()
    c.prove(rec)
    c.tick()
    [entry] = c.queued()
    assert entry["phase"] == "review" and not entry.get("plan_review"), entry


def test_unproven_resume_cannot_auto_proceed(lab, capsys, home, monkeypatch):
    """AC-5b: an unproven resume's `blocked` report holds `resume-unproven`: the owner-proceed and
    owner-answer judges never run, nothing is queued; the hold stands after the failed receipt."""
    c = CodexWork(lab, capsys, home, monkeypatch, armed=CONTINUE_ONLY)
    c.bound_record()
    ran: list[str] = []
    for fact in ("reversible_owner_questions_only",):
        c.mp.setattr(c.d, fact, lambda *_a, **_k: True)
    for judge in ("judge_owner_proceed", "judge_owner_answer"):
        c.mp.setattr(c.d, judge, lambda ctx, _j=judge: ran.append(_j) or c.d.Hold(reason="spied"))
    c.report("blocked")
    c.tick()
    assert ran == [] and c.queued() == [] and _holds(c, "resume-unproven"), (ran, capsys.readouterr())
    c.receipt("failed", 0, verified=False)
    c.tick()
    assert ran == [] and c.queued() == []


def test_pushed_resume_with_unreadable_launch_binding_holds(lab, capsys, home, monkeypatch):
    """AC-5c: a wrong-thread run reported `pushed`, its `launch.json` made unreadable, its failed
    receipt readable: `resume-unproven`, no successor, no error. A record without `resumed` with
    the same files is judged as on the base."""
    c = CodexWork(lab, capsys, home, monkeypatch, armed=CONTINUE_ONLY)
    rec = c.bound_record()
    _pushed_facts(c)
    c.end("failed", 0, verified=False)
    (Path(rec["evidence"]) / "launch.json").write_text("{torn")
    c.report("pushed")
    assert c.tick() == 0
    assert c.queued() == [] and _holds(c, "resume-unproven"), capsys.readouterr()
    plain = {k: v for k, v in rec.items() if k != "resumed"}
    c.d._write_record(c.out, BRANCH, plain)
    c.tick()
    assert [e["phase"] for e in c.queued()] == ["review"]


# --- AC-7: with the proof, the chain cannot tell a resumed run from a fresh one ---------------------

AC7_CASES = ("pushed-alive", "exit0-noreport-pushed", "pushed-exit1", "vanished")


@pytest.mark.parametrize("disarm", [False, True], ids=["armed", "disarmed"])
@pytest.mark.parametrize("case", AC7_CASES)
def test_resumed_run_is_judged_as_a_fresh_execute(lab, capsys, home, monkeypatch, case, disarm):
    """AC-7 (no-base): a proven resumed record and a fresh supervised execute record, both through
    the real `start`, with the same receipt, get the same chain dispositions, holds, queue entries and
    record files — armed and with both flags removed after launch. A Codex record has no
    `continue_of`, and the ledger gets no `resume-failed` row for it."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    c.ready()
    _pushed_facts(c)
    steps = {"pushed-alive": [("report", "pushed")],
             "exit0-noreport-pushed": [("receipt", 0), ("tick", None), ("report", "pushed")],
             "pushed-exit1": [("receipt", 1), ("report", "pushed")],
             "vanished": [("vanish", None)]}[case]
    seen = {}
    for kind in ("fresh", "resumed"):
        _local_policy(c.out, ARMED)
        if kind == "resumed":
            got = c.execute()
            assert got["rc"] == 0 and any("resuming" in ln for ln in got["out"]), got
            rec = _record(c.d, c.out, BRANCH)
            c.prove(rec)
            assert "continue_of" not in rec and rec.get("resumed") is True, rec
        else:
            rec = c.fresh_record()
        if disarm:
            _local_policy(c.out, {"autopilot": {}})
        mark = c.holds_mark()
        trail = []
        for what, arg in steps:
            if what == "report":
                c.report(arg)
            elif what == "receipt":
                c.end("completed" if arg == 0 else "failed", arg, verified=True)  # the supervisor ended
            elif what == "vanish":
                c.spy.reap()
                c.mp.setattr(c.d, "_same_process", lambda _r: False)
            c.tick()
            trail.append(c.observe(mark))
        seen[kind] = trail
        c.mp.setattr(c.d, "_same_process", c.real_same)
        c.drop_record()
        c.d._queue_save(c.out, [e for e in c.d.queue_load(c.out) if e.get("branch") != BRANCH])
        time.sleep(1.1)  # the next start's second never equals this run's last report
    assert seen["resumed"] == seen["fresh"]
    assert not [r for r in c.d.continue_rows(c.out) if r.get("cohort") == "resume-failed"]


# --- AC-8: a drained Codex continue entry keeps the veto recheck -----------------------------------

def test_codex_continue_keeps_veto_recheck(lab, capsys, home, monkeypatch):
    """AC-8 (extends I1): a drained Codex execute entry with a valid `continue_of` meets a recorded
    owner veto: the veto holds it and nothing spawns."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    c.ready()
    c.d.queue_add(c.out, issue=7, phase="execute", tier=3, branch=BRANCH, harness="codex", continue_of=c.cont)
    [entry] = c.queued()
    assert entry["continue_of"] == c.cont
    oq = c.d._owner_questions()
    monkeypatch.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState("execute", (), False, True))
    c.d.drain(c.out)
    assert c.spawned() == [] and not c.d._record_path(c.out, BRANCH).exists()
    assert _holds(c, "owner-veto")


# --- AC-9: no writer outside the supervisor -------------------------------------------------------

FORBIDDEN = {"_write_record", "queue_add", "_continue_append"}


def _calls(tree: ast.AST) -> set[str]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "")
    return out


def _function(source: str, name: str) -> ast.AST:
    found = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert found, f"no function `{name}`"
    return found[0]


def test_no_writer_outside_the_supervisor(mods):
    """AC-9: `C.capture`, `C.proven`, `C.resumed`, `_codex_resume`, `resume_executable`, the chain's
    pre-row proof check and the comparison call none of the record, queue or ledger writers."""
    _mod, out = mods
    process = out / "scripts/process"
    sources = {name: (process / name).read_text() for name in ("_dispatch_codex.py", "_launchers.py", "dispatch.py",
                                                                "mechanisms.py")}
    for file, name in (("_dispatch_codex.py", "capture"), ("_dispatch_codex.py", "proven"),
                       ("_dispatch_codex.py", "resumed"), ("_dispatch_codex.py", "resume_executable"),
                       ("_launchers.py", "_codex_resume"), ("dispatch.py", "_resume_unproven"),
                       ("mechanisms.py", "_continue_works")):
        assert not _calls(_function(sources[file], name)) & FORBIDDEN, (file, name)


# --- AC-10: the flag needs `continue`; off, it is the previous release ----------------------------

def test_flag_needs_continue_and_off_is_the_previous_release(lab, capsys, home, monkeypatch):
    """AC-10: `continue_codex` without `continue` is refused at policy load; with `continue` armed and
    `continue_codex` off, the Codex plan argv, the `launch.json` keys and a fresh Codex execute
    (`no-session-id`) are the previous release's."""
    c = CodexWork(lab, capsys, home, monkeypatch, armed=CONTINUE_ONLY)
    assert "continue_codex" in c.d.AUTOPILOT_FLAGS
    with pytest.raises(SystemExit, match="continue_codex"):
        c.d._check_autopilot({"repair": True, "continue_codex": True}, "x")
    c.d._check_autopilot({"repair": True, "continue": True, "continue_codex": True}, "x")
    rec = c.plan_record()
    launch = json.loads((Path(rec["evidence"]) / "launch.json").read_text())
    assert "--json" not in launch["argv"] and set(launch) == {"argv", "cwd", "deadline_s", "record"}, launch
    c.drop_record()
    got = c.start(phase="execute", tier=3, harness="codex")
    assert got["rc"] == 0, got
    rec = _record(c.d, c.out, BRANCH)
    assert "resumed" not in rec and "session_id" not in rec
    [row] = [r for r in c.d.continue_rows(c.out) if r["kind"] == "launch"]
    assert (row["cohort"], row["reason"]) == ("fresh-ineligible", "no-session-id") and "harness" not in row


# --- AC-12: the comparison names a continued Codex work, never counts it ------------------------
# DECISION 2026-12-20 lead (code review r2): receipt join cut

def test_continue_comparison_names_codex_continued_missing(mods):
    """AC-12 (after the cut): a Codex `continued` launch makes its work the named `missing` cohort,
    whatever its receipt says; claude rows count as before."""
    mod, _out = mods
    m = mod("mechanisms")
    rows = [{"kind": "launch", "cohort": "continued", "issue": 1, "branch": "1-a", "launch_id": "a" * 32,
             "harness": "codex"},
            {"kind": "launch", "cohort": "continued", "issue": 4, "branch": "4-d", "launch_id": "d" * 32},
            {"kind": "launch", "cohort": "resume-failed", "issue": 5, "branch": "5-e", "launch_id": "e" * 32}]
    works = m._continue_works(rows)
    assert works == {(1, "1-a"): "missing", (4, "4-d"): "continued", (5, "5-e"): "refused-then-fresh"}
    assert "resume-failed" not in m.CONTINUE_COHORTS


def test_codex_receipt_cohort_survives_an_earlier_refusal(mods):
    """Code r2 finding 3: an earlier refusal of the same work does not mask a later Codex resume —
    the work stays the named `missing`, never `refused-then-fresh`."""
    mod, _out = mods
    m = mod("mechanisms")
    rows = [{"kind": "launch", "cohort": "refused", "issue": 6, "branch": "6-f", "launch_id": "f" * 32},
            {"kind": "launch", "cohort": "continued", "issue": 6, "branch": "6-f", "launch_id": "9" * 32,
             "harness": "codex"}]
    assert m._continue_works(rows) == {(6, "6-f"): "missing"}


def test_missing_receipt_preserves_branch_attribution(mods, monkeypatch):
    """Code r2 finding 4: one issue on two branches, one of them a named `missing` Codex work — a
    report reviewed on the missing branch never counts for the other branch's cohort."""
    import types  # noqa: PLC0415

    mod, out = mods
    m, d = mod("mechanisms"), mod("dispatch")
    rows = [{"kind": "launch", "cohort": "continued", "issue": 9, "branch": "9-a", "launch_id": "a" * 32,
             "harness": "codex"},
            {"kind": "launch", "cohort": "fresh-ineligible", "issue": 9, "branch": "9-b", "launch_id": "b" * 32}]
    monkeypatch.setattr(d, "continue_rows", lambda _root: rows)
    monkeypatch.setattr(d, "phase_usage_details", lambda *_a: [])
    monkeypatch.setattr(m, "_report_issue", lambda _ctx, _w, issue: issue == 9)
    monkeypatch.setattr(m, "_on_branch", lambda _ctx, head, branch: head == "h-a" and branch == "9-a")
    monkeypatch.setattr(m, "_code_rounds", lambda *_a: 1)
    report = types.SimpleNamespace(unreadable=False, works=["9"], head="h-a",
                                   findings=[{"sev": "blocker"}, {"sev": "major"}])
    kpis = types.SimpleNamespace(_shadow_reports=lambda _root: [report])
    data = m._continue_data(types.SimpleNamespace(root=out, kpis=kpis, kpis_error=None))
    fresh = data["cohorts"]["fresh"]
    assert fresh["n"] == 1 and fresh["findings"] is None and fresh["excluded_findings"] == 1, fresh
    assert data["cohorts"]["missing"]["works"] == ["#9 9-a"], data


# --- the dispatch-level fixture ------------------------------------------------------------------

@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("CODEX_HOME", str(h / ".codex"))
    return h


class CodexWork:
    """One issue on the Codex harness, armed, on the launch seam's `lab`: a plan record, its capture
    evidence (written as the supervisor writes it), its ledger row through the chain's carry, a cleared
    plan, the rollout on this host — a `continue_of` as the chain would queue it."""

    def __init__(self, lab, capsys, home, monkeypatch, *, armed=ARMED):
        self.out, self.d, self.C, self.spy, _norm = lab(branch=BRANCH)
        self.capsys, self.home, self.mp = capsys, home, monkeypatch
        self.bin = Path(os.environ["PATH"].split(os.pathsep)[0]) / "codex"
        _variant(self.out, self.bin)
        _local_policy(self.out, armed)
        self.mp.setattr(self.d, "plan_gates", lambda *_a, **_k: None)
        self.mp.setattr(self.d, "route_review", lambda *_a, **_k: None)
        self.real_same = self.d._same_process

    def start(self, **kw) -> dict:
        return _start(self.d, self.spy, self.capsys, root=self.out, issue=7, branch=BRANCH, **kw)

    def plan_record(self) -> dict:
        got = self.start(phase="plan", tier=3, harness="codex")
        assert got["rc"] == 0, got
        return _record(self.d, self.out, BRANCH)

    def drop_record(self) -> None:
        self.spy.reap()
        self.d._record_path(self.out, BRANCH).unlink(missing_ok=True)
        self.spy.calls.clear()

    def capture(self, rec: dict, head: str, thread: str = THREAD) -> None:
        (Path(rec["evidence"]) / "capture.json").write_text(json.dumps(
            {"invocation": rec["invocation"], "pid": rec["pid"], "pid_start": rec["pid_start"],
             "thread_id": thread, "head_alive": head}))

    def template(self, command: str, effort: str | None = None) -> None:
        """The variant's execute and plan command (`{bin}` the fake CLI), an effort default."""
        p = self.out / "docs/process/model-policy.codex.json"
        v = json.loads(p.read_text())
        v["command"] = command.replace("{bin}", str(self.bin))
        if effort:
            v["effort_defaults"] = {**v.get("effort_defaults", {}), "plan": effort, "execute": effort}
        p.write_text(json.dumps(v))

    def ready(self) -> None:
        rec = self.plan_record()
        self.wt = Path(rec["worktree"])
        head = _commit(self.wt, PLAN, "# seam\n\ntier: 3\nissue: #7\n\n## Decisions\n", "plan")
        self.capture(rec, head)
        carried = self.d.continue_carry(self.out, rec, {"phase": "review", "plan_review": True})
        assert carried.get("author_session", {}).get("session") == THREAD, carried
        _plan_pass(self.wt, "cross", 3)
        self.cont = {**carried["author_session"], "tip": _git(self.wt, "rev-parse", "HEAD")}
        day = self.home / ".codex/sessions/2026/12/20"
        day.mkdir(parents=True, exist_ok=True)
        self.rollout = day / f"rollout-2026-12-20T16-19-58-{THREAD}.jsonl"
        self.rollout.write_text("{}\n")
        self.drop_record()

    def execute(self, **kw) -> dict:
        return self.start(phase="execute", tier=3, harness="codex", **{"continue_of": self.cont, **kw})

    def session_row(self, **changes) -> None:
        path = self.d._records_dir(self.out) / self.d.CONTINUE_FILE
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        for r in rows:
            if r["kind"] == "session":
                r.update(changes)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def launch(self) -> dict:
        rec = _record(self.d, self.out, BRANCH)
        return json.loads((Path(rec["evidence"]) / "launch.json").read_text())

    def spawned(self) -> list[dict]:
        return [c for c in self.spy.calls if c["kind"] in ("popen", "tmux_start", "supervisor")]

    def resumed_record(self) -> dict:
        """A continued Codex execute through the real `start` (the supervisor a stand-in)."""
        self.ready()
        got = self.execute()
        assert got["rc"] == 0 and any("resuming" in ln for ln in got["out"]), got
        return _record(self.d, self.out, BRANCH)

    def bound_record(self) -> dict:
        """A fresh supervised Codex execute (valid on the base too) given the binding a resumed start
        writes: `resumed` and the thread on the record, `continue.resume` in `launch.json`. The chain's
        reading of a resumed run, independent of how the start got there."""
        rec = self.fresh_record()
        rec.update(resumed=True, session_id=THREAD)
        self.d._write_record(self.out, BRANCH, rec)
        path = Path(rec["evidence"]) / "launch.json"
        launch = json.loads(path.read_text())
        path.write_text(json.dumps({**launch, "record": {**launch["record"], "resumed": True, "session_id": THREAD},
                                    "continue": {"resume": THREAD}}))
        return rec

    def fresh_record(self) -> dict:
        got = self.start(phase="execute", tier=3, harness="codex")
        assert got["rc"] == 0, got
        return _record(self.d, self.out, BRANCH)

    def prove(self, rec: dict, thread: str = THREAD) -> None:
        (Path(rec["evidence"]) / "proof.json").write_text(json.dumps(
            {"invocation": rec["invocation"], "pid": rec["pid"], "pid_start": rec["pid_start"], "thread_id": thread}))

    def end(self, outcome: str, code: int, *, verified: bool) -> None:
        """The supervisor ended: its stand-in gone, its receipt written."""
        self.spy.reap()
        self.receipt(outcome, code, verified=verified)

    def receipt(self, outcome: str, code: int, *, verified: bool) -> None:
        rec = _record(self.d, self.out, BRANCH)
        row = {"invocation": rec["invocation"], "pid": rec["pid"], "pid_start": rec["pid_start"],
               "exit_code": code, "outcome": outcome, "attempt": 1}
        if rec.get("resumed"):
            row["resume"] = {"session": THREAD, "thread_id": THREAD, "verified": verified}
        (Path(rec["evidence"]) / "terminal.json").write_text(json.dumps(row))

    def report(self, state: str) -> None:
        time.sleep(1.1)  # a report counts for the session that started before it
        self.d._report.write_report(self.out, state, issue=7, note="", worker=BRANCH)

    def tick(self) -> int:
        real = self.d.drain
        self.mp.setattr(self.d, "drain", lambda *_a, **_k: 0)
        try:
            return self.d.chain(self.out)
        finally:
            self.mp.setattr(self.d, "drain", real)

    def queued(self) -> list[dict]:
        return [e for e in self.d.queue_load(self.out) if e.get("branch") == BRANCH]

    def holds_mark(self) -> set[str]:
        return {json.dumps(h, sort_keys=True) for h in self.d.open_holds(self.out)}

    def observe(self, mark: set[str] = frozenset()) -> dict:
        """What the chain did, without the run's own ids."""
        rec = _record(self.d, self.out, BRANCH)
        keep = ("phase", "branch", "issue", "state")
        return {"queued": [{k: e.get(k) for k in ("phase", "plan_review", "branch")} for e in self.queued()],
                "holds": sorted(str(h.get("reason")) for h in self.d.open_holds(self.out)
                                if json.dumps(h, sort_keys=True) not in mark),
                "record": None if rec is None else {k: rec.get(k) for k in keep}}


# --- AC-13: end to end on the shipped Codex policy -------------------------------------------------

@pytest.mark.parametrize("case", ["tier2", "tier3", "tier3-model", "tier2-no-carry"])
def test_tier3_codex_plan_review_execute_resumes_with_documented_flags(lab, capsys, home, monkeypatch, case):
    """AC-13: the shipped Codex model policy through the real drain and model resolution, armed with
    `repair`, `continue`, `continue_codex` and `carry`: (a) a Tier 2 `plan --harness codex` resumes at
    its execute; (b) Tier 3 starts fresh (`model-changed`, the shipped models differ); (c) Tier 3 with
    `--model <the execute model>` at the plan resumes (`carry` takes the model along); (d) without
    `carry`, Tier 2 starts fresh (`harness-changed`)."""
    out, d, codex, spy, _norm = lab(branch=BRANCH)
    fake_codex(Path(os.environ["PATH"].split(os.pathsep)[0]), models=("gpt-6-sol", "gpt-6-astra", "gpt-6-luna"))
    flags = {"repair": True, "continue": True, "continue_codex": True, "carry": case != "tier2-no-carry",
             "tier2_review": True}  # a Tier 2 plan reaches a dispatched plan review only with it
    _local_policy(out, {"autopilot": flags})
    monkeypatch.setattr(d, "plan_gates", lambda *_a, **_k: None)
    monkeypatch.setattr(d, "route_review", lambda *_a, **_k: None)
    tier = 3 if case.startswith("tier3") else 2
    kw = {"model": "gpt-6-sol"} if case == "tier3-model" else {}
    got = _start(d, spy, capsys, root=out, issue=7, branch=BRANCH, phase="plan", tier=tier, harness="codex", **kw)
    assert got["rc"] == 0, got
    rec = _record(d, out, BRANCH)
    wt = Path(rec["worktree"])
    head = _commit(wt, PLAN, f"# seam\n\ntier: {tier}\nissue: #7\n\n## Decisions\n", "plan")
    (Path(rec["evidence"]) / "capture.json").write_text(json.dumps(
        {"invocation": rec["invocation"], "pid": rec["pid"], "pid_start": rec["pid_start"], "thread_id": THREAD,
         "head_alive": head}))
    day = home / ".codex/sessions/2026/12/20"
    day.mkdir(parents=True)
    (day / f"rollout-2026-12-20T16-19-58-{THREAD}.jsonl").write_text("{}\n")

    def tick():
        real = d.drain
        monkeypatch.setattr(d, "drain", lambda *_a, **_k: 0)
        try:
            assert d.chain(out) == 0, capsys.readouterr()
        finally:
            monkeypatch.setattr(d, "drain", real)

    def report(state):
        time.sleep(1.1)
        d._report.write_report(out, state, issue=7, note="", worker=BRANCH)

    def ended(r):  # the supervisor ended: its stand-in gone, its receipt written
        spy.reap()
        if r.get("evidence"):
            (Path(r["evidence"]) / "terminal.json").write_text(json.dumps(
                {"invocation": r["invocation"], "pid": r["pid"], "pid_start": r["pid_start"], "exit_code": 0,
                 "outcome": "completed", "attempt": 1}))

    report("planned")
    ended(rec)
    tick()
    [review] = [e for e in d.queue_load(out) if e.get("branch") == BRANCH]
    assert review["phase"] == "review" and review["author_session"]["session"] == THREAD, review
    d.drain(out)
    rrec = _record(d, out, BRANCH)
    assert rrec["phase"] == "review", rrec
    _plan_pass(wt, rrec["model"], tier)
    report("review-pass")
    ended(rrec)
    tick()
    [execute] = [e for e in d.queue_load(out) if e.get("branch") == BRANCH]
    assert execute["phase"] == "execute" and execute.get("continue_of"), execute
    capsys.readouterr()
    d.drain(out)
    said = capsys.readouterr().out
    erec = _record(d, out, BRANCH)
    assert erec is not None and erec["phase"] == "execute", said
    if case in ("tier2", "tier3-model"):
        argv = json.loads((Path(erec["evidence"]) / "launch.json").read_text())["argv"]
        assert argv[1:3] == ["exec", "resume"] and argv[-2] == THREAD and erec["resumed"] is True, (argv, said)
    else:
        why = "model-changed" if case == "tier3" else "harness-changed"
        assert f"continue → fresh ({why})" in said, said


# --- code review round 1 ---------------------------------------------------------------------------

def test_comparison_reads_the_real_ledger_writer(lab, capsys, home, monkeypatch):
    """Code r1 finding 1, after the r2 cut: the launch writer tags a Codex row `harness: codex`, so the
    comparison names it in the `missing` cohort (also when every work is missing, never "no ledger
    rows") and never counts it as `continued`, whatever its receipt says."""
    import types  # noqa: PLC0415

    c = CodexWork(lab, capsys, home, monkeypatch)
    rec = c.resumed_record()
    [row] = [r for r in c.d.continue_rows(c.out) if r["kind"] == "launch"]
    assert row.get("harness") == "codex", row
    import importlib  # noqa: PLC0415

    sys.modules.pop("mechanisms", None)  # this render's module, not another test's
    m = importlib.import_module("mechanisms")
    ctx = types.SimpleNamespace(root=c.out, kpis=None, kpis_error="telemetry off")
    for verified in (None, False, True):
        if verified is not None:
            c.receipt("completed", 0, verified=verified)
        data = m._continue_data(ctx)
        assert data["cohorts"]["missing"]["n"] == 1 and data["cohorts"]["continued"]["n"] == 0, data
    assert rec["resumed"] is True


def test_done_from_an_unproven_resume_holds(lab, capsys, home, monkeypatch):
    """Code r1 finding 2: a `done` report of an unproven resume holds `resume-unproven`; it is never
    settled `completed`."""
    c = CodexWork(lab, capsys, home, monkeypatch, armed=CONTINUE_ONLY)
    c.bound_record()
    c.end("failed", 0, verified=False)
    c.report("done")
    c.tick()
    assert _holds(c, "resume-unproven"), capsys.readouterr()


@pytest.mark.parametrize("at", ["unclean", "digest", "terminal"])
def test_stop_during_mismatch_finalization_wins(sv, tmp_path, monkeypatch, at):
    """Code r1 finding 3, r2 finding 1: a SIGTERM that lands after the supervisor chose `failed` for
    a mismatch, before it wrote the receipt — while it reads the worktree or hashes the logs — ends
    `interrupted`: the stop wins and can retire the record."""
    d, codex, _out, wt, binary = sv
    guard = sys.modules["publish_guard"] if "publish_guard" in sys.modules else __import__("publish_guard")
    owner, name = {"unclean": (guard, "unclean"), "digest": (codex, "digest"),
                   "terminal": (codex, "atomic_json")}[at]
    real = getattr(owner, name)

    def late_stop(*a):
        if at != "terminal" or Path(a[0]).name == "terminal.json":  # lead fix at the code cap: during the write
            os.kill(os.getpid(), signal.SIGTERM)  # the supervisor's own handler: `interrupted`
        return real(*a)
    monkeypatch.setattr(owner, name, late_stop)
    ev = tmp_path / "ev"
    ev.mkdir()
    rec = {"invocation": "i" * 32, "phase": "execute", "model": "m", "evidence": str(ev),
           "start_head": _git(wt, "rev-parse", "HEAD")}
    argv = _resume_argv(binary, THREAD, {"first": started(OTHER), "sleep": 30})
    (ev / "launch.json").write_text(json.dumps({"argv": argv, "cwd": str(wt), "deadline_s": 60, "record": rec,
                                                "continue": {"resume": THREAD}}))
    (ev / "go").touch()
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        codex.supervise(ev)
    finally:
        for s, h in saved.items():
            signal.signal(s, h)
    me = {**rec, "pid": os.getpid(), "pid_start": d._proc_start(os.getpid())}
    assert codex.terminal(me)["outcome"] == "interrupted"
    assert codex.outcome(me, False) == "interrupted"


def test_resume_accepts_the_executable_the_fresh_launch_accepted(lab, capsys, home, monkeypatch, tmp_path):
    """Code r1 finding 4: a `codex` on PATH that is a symlink to a differently named file starts
    fresh; its resume runs the same resolved file."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    target = tmp_path / "opt" / "codex-0.179"
    target.parent.mkdir()
    target.write_bytes(c.bin.read_bytes())
    target.chmod(0o755)
    c.bin.unlink()
    c.bin.symlink_to(target)
    c.ready()
    got = c.execute()
    assert got["rc"] == 0 and any("resuming" in ln for ln in got["out"]), got
    argv = c.launch()["argv"]
    assert argv[0] == str(target.resolve()) and argv[1:3] == ["exec", "resume"], argv


def test_codex_continues_with_policy_configured_codex_home(lab, capsys, home, monkeypatch, tmp_path):
    """Code r2 finding 2: admission looks for the rollout under the CODEX_HOME the worker gets —
    the policy's `env` first, then the dispatcher's own."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    c.ready()
    worker_home = tmp_path / "worker-codex"
    moved = worker_home / c.rollout.relative_to(home / ".codex")
    moved.parent.mkdir(parents=True)
    c.rollout.rename(moved)
    p = c.out / "docs/process/model-policy.codex.json"
    v = json.loads(p.read_text())
    v["env"] = {**v.get("env", {}), "CODEX_HOME": str(worker_home)}
    p.write_text(json.dumps(v))
    got = c.execute()
    assert got["rc"] == 0 and any("resuming the plan author's session" in ln for ln in got["out"]), got


def test_a_relative_policy_codex_home_starts_fresh(lab, capsys, home, monkeypatch):
    """Lead fix at the code cap (r3 finding 2): a relative CODEX_HOME resolves differently for the
    dispatcher and the worker, so the resume is never admitted on it: a visible fresh start."""
    c = CodexWork(lab, capsys, home, monkeypatch)
    c.ready()
    p = c.out / "docs/process/model-policy.codex.json"
    v = json.loads(p.read_text())
    v["env"] = {**v.get("env", {}), "CODEX_HOME": "rel-codex"}
    p.write_text(json.dumps(v))
    got = c.execute()
    assert got["rc"] == 0 and any("continue → fresh (codex-home-relative)" in ln for ln in got["out"]), got
