"""Codex complete, stream A1: armed `autopilot.codex_auto_approval`, a supervised Codex worker
in a writable phase (brainstorm, plan, execute and its build and fix cells) runs with
`--approve-for-me` at its one place, right after `exec` (after `--ignore-user-config` when
isolation is armed), and without `--sandbox` (the CLI refuses the pair and selects
`workspace-write` itself). A review, a plan review and the provider probe never get it, and
`executable` — the one argv owner — refuses it everywhere else. Flags off, the argv is the base's.

Driven through `d.start(…)` on the rendered test repository with a fake `codex` on PATH and
captured at `codex.launch` (`launch.json`) and `d.subprocess.Popen`. An armed policy key the
base does not know is caught as a result (`SystemExit` → its text), so on the base each test
fails on the property it names. No new name is imported at module level."""
# ruff: noqa: F811  (the launch seam's fixtures, imported by name)
import ast
import json
import os
import shutil
import subprocess
import sys

import pytest

from test_dispatch_codex import review_repo  # noqa: F401  (the `sup` fixture's own)
from test_dispatch_launch_seam import _launch_json, _local_policy, _record, sup  # noqa: F401

sys.dont_write_bytecode = True

APPROVE = "--approve-for-me"
BYPASS = "--dangerously-bypass-approvals-and-sandbox"
ISOLATE = "--ignore-user-config"
LOG_LINE = "approval: automatic (autopilot.codex_auto_approval)"
POLICY_LINE = "codex approval: automatic in writable phases"
# the host's own codex, resolved before any fixture puts a fake one first on PATH
REAL_CODEX = shutil.which("codex")


# --- helpers -------------------------------------------------------------------------------------

def _go(d, capsys, **kw) -> dict:
    """One `d.start`; a policy refusal (`SystemExit`) or a call the base lacks is a result."""
    try:
        rc = d.start(**{"title": None, "dry_run": False, **kw})
        exit_text = None
    except (SystemExit, TypeError) as exc:
        rc, exit_text = "exit", str(exc)
    said = capsys.readouterr()
    return {"rc": rc, "exit": exit_text, "out": said.out, "err": said.err}


def _would_start(said: str) -> list[str]:
    lines = said.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("dispatch: would start"))
    return ast.literal_eval(lines[at + 1].strip())


def _arm(out, *, approval: bool | None, isolation: bool = False) -> None:
    block = {"codex_isolation": isolation, **({} if approval is None else {"codex_auto_approval": approval})}
    _local_policy(out, {"autopilot": block})


def _dry(d, out, capsys, phase: str, **kw) -> list[str] | dict:
    run = _go(d, capsys, root=out, issue=7, phase=phase, tier=2, branch="7-widget", harness="codex",
              dry_run=True, **kw)
    if run["rc"] != 0:
        return run
    return _would_start(run["out"])


def _refused(fn) -> str | None:
    """The refusal text of one `executable` call, or None when it accepts."""
    try:
        fn()
    except (ValueError, TypeError) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def _log(d, out, capsys, branch: str) -> str:
    capsys.readouterr()
    rc = d.show_log(out, branch, 5)
    text = capsys.readouterr().out
    assert rc == 0, text
    return text


def _policy_text(d, out, capsys) -> str:
    capsys.readouterr()
    try:
        d.main(["--root", str(out), "policy", "--tier", "2"])
    except SystemExit as exc:
        return f"exit: {exc}"
    return capsys.readouterr().out


# --- AC-1: the one argv owner selects it ---------------------------------------------------------

def test_auto_approval_selected_by_the_single_argv_owner(sup, capsys):
    """AC-1: armed, the dry-run argv of a supervised Codex plan, execute and fix carries
    `--approve-for-me` at its one place and no `--sandbox`, with and without armed isolation;
    the record names `approval: automatic`, `log` prints the line, `policy` names it. Off
    (absent or false), the argv, the record and both prints equal the unarmed ones."""
    out, d, codex, spy, _norm = sup()
    base = {}
    for approval in (None, False):
        _arm(out, approval=approval)
        for phase, kw in (("plan", {}), ("execute", {}), ("execute", {"fix": True})):
            argv = _dry(d, out, capsys, phase, **kw)
            assert isinstance(argv, list) and APPROVE not in argv and "--sandbox" in argv, (phase, argv)
            base.setdefault((phase, bool(kw)), argv)
            assert argv == base[(phase, bool(kw))], (approval, phase, argv)
        assert POLICY_LINE not in _policy_text(d, out, capsys)
    for isolation in (False, True):
        _arm(out, approval=True, isolation=isolation)
        for phase, kw in (("plan", {}), ("execute", {}), ("execute", {"fix": True})):
            argv = _dry(d, out, capsys, phase, **kw)
            assert isinstance(argv, list), (phase, kw, argv)
            place = ["exec", ISOLATE, APPROVE] if isolation else ["exec", APPROVE]
            assert argv[1:1 + len(place)] == place and argv.count(APPROVE) == 1, (isolation, phase, argv)
            assert "--sandbox" not in argv and "workspace-write" not in argv, argv
            # nothing else moves: the base argv without its sandbox pair, plus the flags
            plain = [a for a in argv if a not in (APPROVE, ISOLATE)]
            want = [a for a in base[(phase, bool(kw))] if a not in ("--sandbox", "workspace-write")]
            if not isolation:
                assert plain[:-1] == want[:-1], (plain, want)
    # a real start: the worker argv at `codex.launch`, the record and the log
    _arm(out, approval=True)
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", harness="codex")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget")
    argv = _launch_json(rec)["argv"]
    assert argv[1:3] == ["exec", APPROVE] and "--sandbox" not in argv, argv
    assert rec.get("approval") == "automatic", rec
    assert LOG_LINE in _log(d, out, capsys, "7-widget").splitlines()
    assert POLICY_LINE in _policy_text(d, out, capsys).splitlines()
    spy.reap()
    d._record_path(out, "7-widget").unlink()
    # off again: no record field, no log line
    _arm(out, approval=False)
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", harness="codex")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget")
    assert "approval" not in rec and APPROVE not in _launch_json(rec)["argv"], rec
    assert LOG_LINE not in _log(d, out, capsys, "7-widget")
    spy.reap()


# --- AC-2: the refusals --------------------------------------------------------------------------

def test_approval_refusals(sup, capsys, monkeypatch):
    """AC-2: `executable` refuses `--approve-for-me` on a review even when armed, refuses it
    unarmed (a policy command that carries it gives rc 3 and no spawn), refuses it at another
    place, refuses it beside `--sandbox`, and always refuses the sandbox bypass."""
    out, d, codex, spy, _norm = sup()
    m = "gpt-6-sol"
    armed = ["codex", "exec", APPROVE, "--model", m, "P"]
    # the armed shape is accepted for a writable phase, isolated or not, with or without an effort
    for phase in ("brainstorm", "plan", "execute"):
        assert _refused(lambda: codex.executable(armed, m, phase, None, preview=True, approval=True)) is None
    assert _refused(lambda: codex.executable([*armed[:-1], "-c", "model_reasoning_effort=high", "P"], m,
                                             "execute", "high", preview=True, approval=True)) is None
    assert _refused(lambda: codex.executable(["codex", "exec", ISOLATE, APPROVE, "--model", m, "P"], m,
                                             "execute", None, preview=True, isolated=True, approval=True)) is None
    refusals = {
        "review, armed": lambda: codex.executable(armed, m, "review", None, preview=True, approval=True),
        "review, armed, read-only": lambda: codex.executable(
            ["codex", "exec", APPROVE, "--model", m, "--sandbox", "read-only", "P"], m, "review", None,
            preview=True, approval=True),
        "unarmed": lambda: codex.executable(armed, m, "execute", None, preview=True),
        "unarmed, beside the sandbox": lambda: codex.executable(
            ["codex", "exec", APPROVE, "--model", m, "--sandbox", "workspace-write", "P"], m, "execute", None,
            preview=True),
        "armed, beside the sandbox": lambda: codex.executable(
            ["codex", "exec", APPROVE, "--model", m, "--sandbox", "workspace-write", "P"], m, "execute", None,
            preview=True, approval=True),
        "armed, another place": lambda: codex.executable(
            ["codex", "exec", "--model", m, APPROVE, "P"], m, "execute", None, preview=True, approval=True),
        "armed, before isolation": lambda: codex.executable(
            ["codex", "exec", APPROVE, ISOLATE, "--model", m, "P"], m, "execute", None, preview=True,
            isolated=True, approval=True),
        "armed, missing": lambda: codex.executable(
            ["codex", "exec", "--model", m, "--sandbox", "workspace-write", "P"], m, "execute", None,
            preview=True, approval=True),
        "armed, twice": lambda: codex.executable(
            ["codex", "exec", APPROVE, APPROVE, "--model", m, "P"], m, "execute", None, preview=True,
            approval=True),
        "bypass, armed": lambda: codex.executable(["codex", "exec", BYPASS, "--model", m, "P"], m, "execute",
                                                  None, preview=True, approval=True),
        "bypass, unarmed": lambda: codex.executable(
            ["codex", "exec", "--model", m, "--sandbox", "workspace-write", BYPASS, "P"], m, "execute", None,
            preview=True),
    }
    for name, call in refusals.items():
        why = _refused(call)
        assert why and why.startswith("ValueError"), (name, why)
    # a review policy command that carries the flag: rc 3 and nothing spawned, armed or not
    pol_path = out / "docs/process/model-policy.codex.json"
    v = json.loads(pol_path.read_text())
    for phase, sandbox in (("execute", "workspace-write"), ("review", "read-only")):
        cmd = f"codex exec {APPROVE} --model {{model}} --sandbox {sandbox} {{prompt}}"
        for approval in (False, True):  # armed execute: the shape adds a second flag, refused
            _arm(out, approval=approval)
            row = {**v, "command": cmd} if phase == "execute" else {
                **v, "phases": {**v["phases"], "review": {**v["phases"]["review"], "command": cmd}}}
            pol_path.write_text(json.dumps(row))
            spy.calls.clear()
            run = _go(d, capsys, root=out, issue=7, phase=phase, tier=2, branch="7-widget", harness="codex")
            assert run["rc"] == 3 and not spy.calls, (phase, approval, run)
            assert _record(d, out, "7-widget") is None, (phase, approval)
    pol_path.write_text(json.dumps(v))


# --- AC-3: review and probe never get it ---------------------------------------------------------

def test_review_and_probe_never_get_approval(sup, capsys, monkeypatch):
    """AC-3: armed, the review and plan-review argv and every probe argv (`codex app-server`)
    equal the unarmed ones."""
    out, d, codex, spy, _norm = sup()
    probes: list[list[str]] = []
    real_popen = d.subprocess.Popen

    def popen(argv, *a, **k):
        if "app-server" in list(argv):
            probes.append(list(argv))
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)
    got = {}
    for approval in (False, True):
        _arm(out, approval=approval)
        got[approval] = {name: _dry(d, out, capsys, "review", **kw)
                         for name, kw in (("review", {}), ("plan_review", {"plan_review": True}))}
        probes.clear()
        run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", harness="codex")
        assert run["rc"] == 0, run
        got[approval]["probes"] = probes[:]
        spy.reap()
        d._record_path(out, "7-widget").unlink()
    assert got[True] == got[False], got
    assert got[True]["probes"] and not any(APPROVE in a for a in got[True]["probes"])
    for name in ("review", "plan_review"):
        argv = got[True][name]
        assert isinstance(argv, list) and APPROVE not in argv and "--sandbox" in argv, (name, argv)


# --- AC-5: the armed argv parses on the installed codex ------------------------------------------

def _parse_only(binary: str, argv: list[str], tmp) -> subprocess.CompletedProcess:
    """`argv` on the real CLI: an empty CODEX_HOME and HOME, no credentials, stdin closed —
    it stops at the login check, so no model is called."""
    home, codex_home, cwd = tmp / "home", tmp / "codex-home", tmp / "repo"
    for p in (home, codex_home, cwd):
        p.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=cwd, check=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "CODEX_HOME": str(codex_home)}
    return subprocess.run([binary, *argv[1:-1], "x"], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)


def test_armed_argv_parses_on_supported_codex(sup, capsys, tmp_path):
    """AC-5: the unit half always runs (armed: no `--sandbox`; `executable` refuses the pair);
    the CLI half runs the production armed and unarmed argv on the host's codex, if any, and
    both exit at the login check, not at argument parsing."""
    out, d, codex, spy, _norm = sup()
    argvs = {}
    for approval in (False, True):
        _arm(out, approval=approval, isolation=True)
        argvs[approval] = _dry(d, out, capsys, "execute")
        assert isinstance(argvs[approval], list), argvs[approval]
    armed, unarmed = argvs[True], argvs[False]
    assert APPROVE in armed and "--sandbox" not in armed, armed
    assert "--sandbox" in unarmed and APPROVE not in unarmed, unarmed
    pair = [*armed[:4], "--sandbox", "workspace-write", *armed[4:]]
    why = _refused(lambda: codex.executable(pair, "gpt-6-sol", "execute", "medium", preview=True,
                                            isolated=True, approval=True))
    assert why and why.startswith("ValueError"), why
    real = REAL_CODEX
    if not real:
        pytest.skip("no codex on this host — the parse half needs the installed CLI")
    spy.watch.add(real)  # the spy stands in for every worker word: the host's CLI passes through
    version = subprocess.run([real, "--version"], capture_output=True, text=True, timeout=30,
                             env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    if not version.stdout.startswith("codex-cli"):
        pytest.skip(f"`{real}` is not the Codex CLI")
    for name, argv in (("armed", armed), ("unarmed", unarmed)):
        done = _parse_only(real, argv, tmp_path / name)
        said = done.stdout + done.stderr
        assert "Not logged in" in said, (name, done.returncode, said)
        assert "Usage:" not in said and "cannot be used with" not in said, (name, said)


def test_a_switch_in_the_prompt_position_is_refused(sup):
    """Code review round 1: the final argument is the prompt slot, but a template that ends in the
    approval switch or the sandbox bypass (no prompt after it) is refused, armed or not."""
    _out, _d, codex, _spy, _norm = sup()
    m = "gpt-6-sol"
    for last in (APPROVE, "--dangerously-bypass-approvals-and-sandbox",
                 "--dangerously-bypass-approvals-and-sandbox=1"):
        for phase, kw in (("review", {}), ("review", {"approval": True}), ("execute", {})):
            sandbox = "read-only" if phase == "review" else "workspace-write"
            argv = ["codex", "exec", "--model", m, "--sandbox", sandbox, last]
            assert _refused(lambda: codex.executable(argv, m, phase, None, preview=True, **kw)) is not None, (last, phase, kw)


def test_an_option_in_the_prompt_slot_is_refused(sup):
    """Code review round 2: the final argument is the prompt; a template that ends in any option
    (a sandbox switch included) has no prompt there and is refused, armed or not."""
    _out, _d, codex, _spy, _norm = sup()
    m = "gpt-6-sol"
    for last in ("--sandbox", "--sandbox=workspace-write", "-s"):
        armed = ["codex", "exec", APPROVE, "--model", m, last]
        assert _refused(lambda: codex.executable(armed, m, "execute", None, preview=True, approval=True)) is not None, last
    # code review round 3: unarmed, admission stays the base's (the base admits this shape)
    base = ["codex", "exec", "--model", m, "--sandbox", "workspace-write", "--sandbox"]
    assert _refused(lambda: codex.executable(base, m, "execute", None, preview=True)) is None
