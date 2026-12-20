"""Launchers (#382): every start names the launcher that starts it.

Driven through `d.start(…)` and `d.main([… "policy" …])`, captured at the spawn primitives as
the launch seam's tests do (`d.subprocess.Popen`, `d._tmux_start`, the supervisor). A project
runner is a tracked script in the rendered test repository. A policy key the base refuses is
caught as a result (`SystemExit` → its text), so on the base each test fails on the property
it names — the record, the argv, the printed line or the refusal text — not on the refusal."""
# ruff: noqa: F811  (the launch seam's fixtures, imported by name)
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from test_dispatch_launch_seam import (  # noqa: F401  (fixtures)
    AGY_ONLY, MODULES, Spy, _codex_cell, _launch_json, _local_policy, _policy, _record, _vetoed, lab, sup)
from test_dispatch_codex import review_repo  # noqa: F401  (the `sup` fixture's own)

sys.dont_write_bytecode = True

SENTINEL = "sk-or-SENTINEL-4242-do-not-leak"
WARN = ('WARNING: {cell} runs the codex command word without the supervisor — '
        'set "launcher": "codex" on the cell to supervise it')
SPAWNS = ("popen", "tmux_start", "supervisor")


# --- helpers -------------------------------------------------------------------------------------

def _go(d, capsys, **kw) -> dict:
    """One `d.start`, a policy refusal (`SystemExit`) caught as a result."""
    try:
        rc = d.start(**{"title": None, "dry_run": False, **kw})
        exit_text = None
    except SystemExit as exc:
        rc, exit_text = "exit", str(exc)
    said = capsys.readouterr()
    return {"rc": rc, "exit": exit_text, "out": said.out, "err": said.err}


def _policy_out(d, out: Path, capsys, *args: str) -> tuple[object, str]:
    try:
        rc = d.main(["--root", str(out), "policy", *args])
    except SystemExit as exc:
        rc = f"exit: {exc}"
    return rc, capsys.readouterr().out


def _load_refusal(d, out: Path, harness: str | None = None) -> str | None:
    try:
        d.load_policy(out, harness=harness)
    except SystemExit as exc:
        return str(exc)
    return None


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _runner(out: Path, tmp: Path, rel: str = "tools/run-model.sh", *, commit: bool = True,
            stage: bool = False) -> Path:
    """A project runner: it copies its input file and its environment next to the test."""
    path = out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = tmp / "seen"
    path.write_text(f"#!/bin/sh\ncp \"$1\" {seen}.input\nenv > {seen}.env\necho \"$@\" > {seen}.argv\n")
    path.chmod(0o755)
    if commit or stage:
        _git(out, "add", rel)
    if commit:
        _git(out, "commit", "-q", "-m", "runner")
    return path


def _command_launcher(out: Path, *, name: str = "or", rel: str = "tools/run-model.sh", cell_key: str = "plan",
                      cell: dict | None = None, env_keys=(), tier: str = "2", extra: dict | None = None) -> None:
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    row = {**pol["tiers"][tier], cell_key: cell or {"model": "or-model-1", "launcher": name}}
    _local_policy(out, {"launchers": {name: {"kind": "command", "path": rel, "env_keys": list(env_keys)}},
                        "tiers": {tier: row}, **(extra or {})})


def _wait_for(path: Path, timeout: float = 15) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline and not (path.exists() and path.stat().st_size):
        time.sleep(0.1)
    time.sleep(0.2)


def _drop_claude(out: Path) -> None:
    """No base CLI on PATH: the fake claude goes."""
    for part in os.environ["PATH"].split(os.pathsep):
        f = Path(part) / "claude"
        if f.is_file() and str(f).startswith(str(out.parent)):
            f.unlink()
    assert shutil.which("claude") is None or not shutil.which("claude").startswith(str(out.parent))


def _spawned(spy) -> list[dict]:
    return [c for c in spy.calls if c["kind"] in SPAWNS]


class Runs:
    """`subprocess.Popen` calls whose argv names a project runner, passed through."""

    def __init__(self, d, monkeypatch, marker: str):
        self.calls: list[dict] = []
        inner = d.subprocess.Popen

        def popen(argv, *a, **k):
            argv = list(argv)
            if Path(str(argv[0])).name != "git" and any(marker in str(x) for x in argv):
                self.calls.append({"argv": argv, "env": dict(k.get("env") or {}), "cwd": str(k.get("cwd"))})
            return inner(argv, *a, **k)
        monkeypatch.setattr(d.subprocess, "Popen", popen)


# --- AC-1: every record names its launcher -------------------------------------------------------

def test_every_record_names_its_launcher(sup, capsys, monkeypatch, tmp_path):
    """AC-1: no launcher key anywhere — the default `claude`, an unsupervised `codex` word
    `other`, an agy tmux plan `agy`, `--harness codex` execute `codex`, an agy review `agy`;
    each with the arm's handle."""
    out, d, _codex, spy, _norm = sup()
    bin_dir = tmp_path / "bin"
    (bin_dir / "claude").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "claude").chmod(0o755)
    got = {}

    def one(name, **kw):
        spy.calls.clear()
        run = _go(d, capsys, root=out, issue=7, tier=2, branch="7-widget", **kw)
        rec = _record(d, out, "7-widget")
        got[name] = (run, rec, _spawned(spy))
        spy.reap()
        if rec is not None:
            d._record_path(out, "7-widget").unlink()
        return rec or {}

    rec = one("claude", phase="plan")
    assert rec.get("launcher") == "claude" and rec.get("handle") == rec.get("pid"), got["claude"]
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    _codex_cell(out, "plan", bin_dir / "codex")
    rec = one("codex_word", phase="plan")
    assert rec.get("launcher") == "other" and "invocation" not in rec, got["codex_word"]
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"],
                                        "plan": {"model": "gemini-4-neon", "command": "agy -p {prompt} --model {model}"}}},
                        "phases": {"plan": {"runner": "tmux"}}})
    rec = one("agy_plan", phase="plan")
    assert rec.get("launcher") == "agy" and rec.get("handle") == "@7" and rec.get("grant_file"), got["agy_plan"]
    _local_policy(out, {"tiers": {"2": pol["tiers"]["2"]}, "phases": {}})
    rec = one("codex_execute", phase="execute", harness="codex")
    assert rec.get("launcher") == "codex" and rec.get("handle") == rec.get("invocation"), got["codex_execute"]
    assert _launch_json(rec)["record"]["launcher"] == "codex"
    cell = {"model": "gemini-4-neon", "command": "agy -p {prompt} --model {model}"}
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "review": cell}}})
    rec = one("agy_review", phase="review")
    assert rec.get("harness") == "antigravity" and rec.get("launcher") == "agy", got["agy_review"]
    assert rec.get("handle") == rec.get("invocation")


# --- AC-2, AC-2b: `dispatch policy` --------------------------------------------------------------

def test_policy_prints_launcher_harness_effort(lab, capsys):
    """AC-2: a launcher/harness/effort line under every cell, `plan_review:`, one
    `phases.<p>:` line per row; the base's lines unchanged."""
    out, d, _codex, _spy, _norm = lab()
    _local_policy(out, {"phases": {"plan": {"runner": "tmux"}}, "effort_defaults": {"plan": "high"}})
    rc, text = _policy_out(d, out, capsys, "--tier", "2")
    assert rc == 0, text
    lines = text.splitlines()
    policy = d.load_policy(out)
    for ph in d.PHASES:
        cell = d.cell_for(policy, 2, ph)
        base = f"{ph}: {d.labelled(cell.model, cell.effort)}"
        assert base in lines, (base, lines)  # the base's line, byte for byte
        detail = lines[lines.index(base) + 1]
        assert detail.startswith("  launcher claude · harness "), (ph, detail)
    plan_detail = lines[next(i for i, ln in enumerate(lines) if ln.startswith("plan: ")) + 1]
    assert "harness claude" in plan_detail and plan_detail.endswith(("(cell)", "(effort_defaults)")), plan_detail
    review_detail = next(ln for ln in lines[lines.index(next(x for x in lines if x.startswith("review: "))):]
                         if ln.startswith("  launcher"))
    assert "harness route" in review_detail
    assert any(ln.startswith("plan_review: ") for ln in lines), lines
    assert [ln for ln in lines if ln.startswith("phases.")] == [
        f"phases.plan: command {policy['command']} (runner tmux)"], lines
    assert any(ln.startswith("command: ") for ln in lines)


def test_policy_details_match_harness_variant_start(sup, capsys):
    """AC-2b: an execute cell pinned to the Codex harness: the policy detail line names the
    launcher, harness, model and effort a `start --dry-run` of the same tier and class runs."""
    out, d, _codex, _spy, _norm = sup()
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "execute": {"model": "claude-opus-5", "harness": "codex"}}}})
    rc, text = _policy_out(d, out, capsys, "--tier", "2")
    assert rc == 0, text
    lines = text.splitlines()
    variant = d.load_policy(out, harness="codex")
    cell = d.cell_for(variant, 2, "execute")
    effort, _note = d.effective_effort(variant, "execute", cell, d.command_of(variant, "execute", cell))
    detail = next((lines[i + 1] for i, ln in enumerate(lines) if ln.startswith("execute: ")), "")
    assert detail.startswith(f"  launcher codex · harness codex · model {cell.model} · effort {effort or '-'} ("), \
        (detail, lines)
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", dry_run=True)
    assert run["rc"] == 0, run
    assert "UNVERIFIED Codex argv preview" in run["out"]
    assert f"with {d.labelled(cell.model, effort)} (" in run["out"]


# --- AC-3, AC-2c: a command launcher -------------------------------------------------------------

def test_command_launcher_starts_and_previews_without_base_cli(lab, capsys, monkeypatch, tmp_path):
    """AC-3: a committed `launchers` entry on an execute cell runs `[path, input file]`, also in
    the dry-run preview, with no `claude` on PATH; the input file holds exactly the fields, the
    prompt is not in argv, `PROCESS_*` is set, the record names entry, model, handle, start."""
    out, d, _codex, spy, _norm = lab()
    runner = _runner(out, tmp_path)
    _git(out, "push", "-q", "origin", "main")
    _command_launcher(out, cell_key="execute", tier="1")
    _drop_claude(out)
    runs = Runs(d, monkeypatch, "run-model.sh")
    dry = _go(d, capsys, root=out, issue=7, phase="execute", tier=1, branch="7-seam", dry_run=True)
    assert dry["rc"] == 0, dry
    shown = dry["out"].split("would start", 1)[-1]
    assert str(runner.resolve()) in shown and "launchers/" in shown and "<prompt" not in shown, dry
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=1, branch="7-seam")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-seam")
    assert rec and rec.get("launcher") == "or" and rec.get("model") == "or-model-1", rec
    assert rec.get("handle") == rec.get("pid") and rec.get("started"), rec
    [call] = runs.calls
    tail = call["argv"][-2:]
    assert tail[0] == str(runner.resolve()) and tail[1].endswith(".json"), call["argv"]
    data = json.loads(Path(tail[1]).read_text())
    assert set(data) == {"issue", "branch", "worktree", "plans", "phase", "cell", "tier", "cls", "model", "effort",
                         "prompt", "started"}, data
    assert data["prompt"] and data["prompt"] not in call["argv"] and data["model"] == "or-model-1"
    assert (Path(tail[1]).stat().st_mode & 0o777) == 0o600
    assert call["env"]["PROCESS_LAUNCH_INPUT"] == tail[1] and call["env"]["PROCESS_WORKER"] == "7-seam"
    assert call["env"]["PROCESS_PHASE"] == "execute"
    assert not any("claude" in Path(str(a)).name for a in call["argv"])


def test_command_launcher_accepts_effort_without_base_placeholder(lab, capsys, monkeypatch, tmp_path):
    """AC-2c: an explicit effort on a command-launcher cell starts although the displaced
    default command has no `{effort}`; the input file carries the effort."""
    out, d, _codex, _spy, _norm = lab()
    _runner(out, tmp_path)
    _git(out, "push", "-q", "origin", "main")
    _command_launcher(out, cell_key="execute", tier="1", cell={"model": "or-model-1", "effort": "high",
                                                                "launcher": "or"},
                      extra={"command": "claude -p --model {model} {prompt}"})
    runs = Runs(d, monkeypatch, "run-model.sh")
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=1, branch="7-seam")
    assert run["rc"] == 0, run
    [call] = runs.calls
    assert json.loads(Path(call["argv"][-1]).read_text())["effort"] == "high"


# --- AC-5: the codex word ------------------------------------------------------------------------

def test_unsupervised_codex_word_warns(lab, capsys, tmp_path):
    """AC-5: an unsupervised `codex` word on execute prints the R4 warning at start and in
    `dispatch policy`; the start itself runs as on the base."""
    out, d, _codex, spy, _norm = lab()
    _codex_cell(out, "execute", Path(os.environ["PATH"].split(os.pathsep)[0]) / "codex")
    _local_policy(out, {"tiers": {"1": json.loads((out / "docs/process/model-policy.local.json").read_text())
                                  ["tiers"]["2"]}})
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=1, branch="7-seam")
    assert run["rc"] == 0, run
    assert "dispatch: " + WARN.format(cell="execute") in (run["out"] + run["err"]).splitlines(), run
    rc, text = _policy_out(d, out, capsys, "--tier", "1")
    assert rc == 0 and "  " + WARN.format(cell="execute") in text.splitlines(), text


def test_codex_launcher_supervises_the_word(sup, capsys, tmp_path):
    """AC-5 (F2): `launcher: "codex"` on the cell runs the same `codex` word under the
    supervisor with harness `codex`; a command that is not the strict shape is refused with
    rc 3 and no spawn primitive is called."""
    out, d, codex, spy, _norm = sup()
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "launcher": "codex",
            "command": f"{binary} exec --model {{model}} --sandbox workspace-write {{prompt}}"}
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "execute": cell}}})
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget") or {}
    assert rec.get("harness") == "codex" and rec.get("invocation") and rec.get("launcher") == "codex", rec
    assert [c["kind"] for c in _spawned(spy)] == ["supervisor"]
    assert WARN.format(cell="execute") not in run["out"] + run["err"]
    spy.reap()
    d._record_path(out, "7-widget").unlink()
    spy.calls.clear()
    bad = {**cell, "command": f"{binary} exec --model {{model}} --full-auto --sandbox workspace-write {{prompt}}"}
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "execute": bad}}})
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget")
    assert run["rc"] == 3 and _spawned(spy) == [] and _record(d, out, "7-widget") is None, run
    assert "the Codex command must be" in run["err"]


def test_phase_codex_launcher_requires_supervision(lab):
    """AC-5: `phases.execute.launcher: "codex"` is refused at policy load, so no unsupervised
    run is ever labelled `codex`."""
    out, d, _codex, _spy, _norm = lab()
    _local_policy(out, {"phases": {"execute": {"launcher": "codex"}}})
    why = _load_refusal(d, out)
    assert why and "phases.execute.launcher" in why, why


# --- AC-6: refusals ------------------------------------------------------------------------------

def _refused_start(d, out, capsys, spy, runs, tmp_path) -> dict:
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 1, run
    assert "launcher `or`" in run["err"], run
    assert _spawned(spy) == [] and runs.calls == [] and _record(d, out, "7-seam") is None, run
    return run


def test_command_launcher_start_refusals(lab, capsys, monkeypatch, tmp_path):
    """AC-6, start time: a missing, untracked, symlink-escaping or non-executable entry path is
    rc 1 naming the entry and the cause; no spawn, no record, no fallback to `claude`."""
    out, d, _codex, spy, _norm = lab()
    runs = Runs(d, monkeypatch, "run-model")
    _command_launcher(out)  # missing
    assert "missing" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]
    _runner(out, tmp_path, commit=False)  # untracked
    assert "not committed in HEAD" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]
    outside = tmp_path / "outside.sh"
    outside.write_text("#!/bin/sh\nexit 0\n")
    outside.chmod(0o755)
    link = out / "tools/escape.sh"
    link.symlink_to(outside)
    _git(out, "add", "tools/escape.sh")
    _git(out, "commit", "-q", "-m", "escape")
    _command_launcher(out, rel="tools/escape.sh")
    assert "outside the main checkout" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]
    hidden = out / "tools/hidden.sh"  # a committed symlink to an untracked file inside the checkout
    hidden.write_text("#!/bin/sh\nexit 0\n")
    hidden.chmod(0o755)
    (out / "tools/inside.sh").symlink_to(hidden)
    _git(out, "add", "tools/inside.sh")
    _git(out, "commit", "-q", "-m", "inside")
    _command_launcher(out, rel="tools/inside.sh")
    assert "its target tools/hidden.sh" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]
    plain = out / "tools/plain.sh"
    plain.write_text("#!/bin/sh\nexit 0\n")
    plain.chmod(0o644)
    _git(out, "add", "tools/plain.sh")
    _git(out, "commit", "-q", "-m", "plain")
    _command_launcher(out, rel="tools/plain.sh")
    assert "not executable" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]


def test_command_launcher_refuses_staged_only_file(lab, capsys, monkeypatch, tmp_path):
    """AC-6: a runner only in the index (absent from `HEAD`) is refused."""
    out, d, _codex, spy, _norm = lab()
    runs = Runs(d, monkeypatch, "run-model")
    _runner(out, tmp_path, commit=False, stage=True)
    _command_launcher(out)
    assert "not committed in HEAD" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]


REFUSALS = [
    ("unknown name", {"tiers": {"2": {"plan": {"model": "m", "launcher": "nope"}}}}, "tiers.2.plan.launcher"),
    ("builtin name", {"launchers": {"claude": {"kind": "command", "path": "x.sh"}}}, "launchers.claude"),
    ("other name", {"launchers": {"other": {"kind": "command", "path": "x.sh"}}}, "launchers.other"),
    ("extra key", {"launchers": {"or": {"kind": "command", "path": "x.sh", "args": ["-v"]}}}, "launchers.or"),
    ("env value", {"launchers": {"or": {"kind": "command", "path": "x.sh", "env": {"K": "v"}}}}, "launchers.or"),
    ("bad env key", {"launchers": {"or": {"kind": "command", "path": "x.sh", "env_keys": ["GIT_DIR"]}}},
     "launchers.or.env_keys"),
    ("process env key", {"launchers": {"or": {"kind": "command", "path": "x.sh", "env_keys": ["PROCESS_X"]}}},
     "launchers.or.env_keys"),
    ("absolute path", {"launchers": {"or": {"kind": "command", "path": "/bin/sh"}}}, "launchers.or.path"),
    ("dotdot path", {"launchers": {"or": {"kind": "command", "path": "../x.sh"}}}, "launchers.or.path"),
    ("kind", {"launchers": {"or": {"kind": "binary", "path": "x.sh"}}}, "launchers.or.kind"),
    ("review cell", {"launchers": {"or": {"kind": "command", "path": "x.sh"}},
                     "tiers": {"2": {"review": {"model": "m", "launcher": "or"}}}}, "tiers.2.review.launcher"),
    ("plan_review cell", {"launchers": {"or": {"kind": "command", "path": "x.sh"}},
                          "default": {"plan_review": {"model": "m", "launcher": "or"}}}, "default.plan_review.launcher"),
    ("review phase", {"launchers": {"or": {"kind": "command", "path": "x.sh"}},
                      "phases": {"review": {"launcher": "or"}}}, "phases.review.launcher"),
    ("remote phase", {"launchers": {"or": {"kind": "command", "path": "x.sh"}},
                      "phases": {"plan": {"launcher": "or", "remote": True}}}, "phases.plan.launcher"),
    ("remote cell", {"launchers": {"or": {"kind": "command", "path": "x.sh"}}, "phases": {"plan": {"remote": True}},
                     "tiers": {"2": {"plan": {"model": "m", "launcher": "or"}}}}, "tiers.2.plan.launcher"),
    ("with command", {"launchers": {"or": {"kind": "command", "path": "x.sh"}},
                      "tiers": {"2": {"plan": {"model": "m", "launcher": "or",
                                               "command": "x {model} {prompt}"}}}}, "tiers.2.plan.launcher"),
    ("with harness", {"tiers": {"2": {"plan": {"model": "m", "launcher": "claude", "harness": "claude"}}}},
     "tiers.2.plan.launcher"),
    ("command under phase launcher", {"launchers": {"or": {"kind": "command", "path": "x.sh"}},
                                      "phases": {"plan": {"launcher": "or"}},
                                      "tiers": {"2": {"plan": {"model": "m", "command": "x {model} {prompt}"}}}},
     "tiers.2.plan.command"),
    ("contradicting builtin", {"tiers": {"2": {"plan": {"model": "m", "launcher": "agy"}}}}, "tiers.2.plan.launcher"),
    ("builtin at phase", {"phases": {"plan": {"launcher": "claude"}}}, "phases.plan.launcher"),
    ("codex without word", {"tiers": {"2": {"plan": {"model": "m", "launcher": "codex"}}}}, "tiers.2.plan.launcher"),
    ("codex on tmux", {"phases": {"plan": {"runner": "tmux"}},
                       "tiers": {"2": {"plan": {"model": "m", "launcher": "codex",
                                                "command": "codex exec --model {model} --sandbox workspace-write {prompt}"}}}},
     "tiers.2.plan.launcher"),
    ("top-level launcher", {"launcher": "claude"}, "`launcher`"),
]


def test_launcher_policy_refusals(lab):
    """AC-6, load time: every R2 refusal is a `SystemExit` naming its key; `launcher` and
    `launchers` in a harness variant too."""
    out, d, _codex, _spy, _norm = lab()
    local = out / "docs/process/model-policy.local.json"
    missed = []
    for name, data, key in REFUSALS:
        if local.exists():
            local.unlink()
        _local_policy(out, data)
        why = _load_refusal(d, out)
        if not (why and key in why):
            missed.append((name, why))
    assert missed == []
    local.unlink()
    codex_local = out / "docs/process/model-policy.codex.local.json"
    for data in ({"launchers": {"or": {"kind": "command", "path": "x.sh"}}},
                 {"phases": {"plan": {"launcher": "or"}}}):
        _local_policy(out, data, name="model-policy.codex.local.json")
        why = _load_refusal(d, out, harness="codex") if (out / "docs/process/model-policy.codex.json").is_file() \
            else "launcher"
        assert why and "launcher" in why, (data, why)
        codex_local.unlink()


# --- AC-7, AC-7a, AC-7b, AC-7c: credentials ------------------------------------------------------

def test_credentials_stay_in_the_environment(lab, capsys, monkeypatch, tmp_path):
    """AC-7: a sentinel credential reaches the detached worker's environment and none of the
    record, the input file, argv or dispatch's output; an entry with an `env` key is refused."""
    out, d, _codex, _spy, _norm = lab()
    monkeypatch.setenv("OPENROUTER_API_KEY", SENTINEL)
    _runner(out, tmp_path)
    _command_launcher(out, env_keys=["OPENROUTER_API_KEY"])
    runs = Runs(d, monkeypatch, "run-model.sh")
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 0, run
    _wait_for(tmp_path / "seen.env")
    assert f"OPENROUTER_API_KEY={SENTINEL}" in (tmp_path / "seen.env").read_text()
    [call] = runs.calls
    rec_text = d._record_path(out, "7-seam").read_text()
    assert SENTINEL not in rec_text and json.loads(rec_text).get("launcher") == "or"
    assert SENTINEL not in Path(call["argv"][-1]).read_text()
    assert not any(SENTINEL in str(a) for a in call["argv"])
    assert SENTINEL not in run["out"] + run["err"]
    _local_policy(out, {"launchers": {"or": {"kind": "command", "path": "tools/run-model.sh",
                                             "env": {"OPENROUTER_API_KEY": "x"}}}})
    why = _load_refusal(d, out)
    assert why and "launchers.or" in why, why


@pytest.fixture
def tmux_lab(lab, tmp_path, monkeypatch):
    """`lab` with the real tmux primitives on a private tmux server under the test's tmp root."""
    if shutil.which("tmux") is None:
        pytest.skip("no tmux on this host")
    # a unix socket path is short (about 100 bytes): a deep tmp root gets a short private folder
    sock = tmp_path / "tmux"
    if len(str(sock)) > 60:
        sock = Path(tempfile.mkdtemp(prefix="tmx-"))
    else:
        sock.mkdir()
    for key in ("TMUX", "TMUX_PANE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TMUX_TMPDIR", str(sock))

    def build(session_env: dict[str, str]):
        out, d, codex, spy, norm = lab()
        import importlib
        fresh = importlib.util.spec_from_file_location("dispatch_real_tmux", out / "scripts/process/dispatch.py")
        real = importlib.util.module_from_spec(fresh)
        fresh.loader.exec_module(real)
        monkeypatch.setattr(d, "_tmux_start", real._tmux_start)
        monkeypatch.setattr(real, "_tmux", real._tmux)
        monkeypatch.setattr(d, "_tmux", real._tmux)
        env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
        env.update(session_env)
        subprocess.run(["tmux", "new-session", "-d", "-s", "launchers-test", "-n", "steward"], env=env, check=True)
        _local_policy(out, {"tmux_session": "launchers-test"})
        return out, d, spy
    yield build
    # the private server only: its socket folder named explicitly, never the host's own tmux
    subprocess.run(["tmux", "kill-server"], capture_output=True,
                   env={**{k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")},
                        "TMUX_TMPDIR": str(sock)})
    shutil.rmtree(sock, ignore_errors=True)


def _tmux_start_cmd(out, d, capsys, tmp_path, monkeypatch) -> dict:
    _runner(out, tmp_path)
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    _local_policy(out, {"launchers": {"or": {"kind": "command", "path": "tools/run-model.sh",
                                             "env_keys": ["OPENROUTER_API_KEY"]}},
                        "tiers": {"2": {**pol["tiers"]["2"], "plan": {"model": "or-model-1", "launcher": "or"}}},
                        "phases": {"plan": {"runner": "tmux"}}})
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 0, run
    _wait_for(tmp_path / "seen.env")
    return run


def test_tmux_command_launcher_receives_current_credentials(tmux_lab, capsys, monkeypatch, tmp_path):
    """AC-7a: a running tmux session started without the credential; a command launcher on a
    tmux phase declaring the key gets dispatch's current value; record and output carry none."""
    out, d, _spy = tmux_lab({})
    monkeypatch.setenv("OPENROUTER_API_KEY", SENTINEL)
    run = _tmux_start_cmd(out, d, capsys, tmp_path, monkeypatch)
    assert f"OPENROUTER_API_KEY={SENTINEL}" in (tmp_path / "seen.env").read_text()
    rec_text = d._record_path(out, "7-seam").read_text()
    assert SENTINEL not in rec_text and json.loads(rec_text).get("launcher") == "or"
    assert SENTINEL not in run["out"] + run["err"]


def test_tmux_command_launcher_unsets_missing_declared_credential(tmux_lab, capsys, monkeypatch, tmp_path):
    """AC-7c: a declared key absent from dispatch's environment is absent in the worker too,
    though the running tmux session holds an old value."""
    out, d, _spy = tmux_lab({"OPENROUTER_API_KEY": "old-session-value"})
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    _tmux_start_cmd(out, d, capsys, tmp_path, monkeypatch)
    seen = (tmp_path / "seen.env").read_text()
    assert "OPENROUTER_API_KEY" not in seen and "PROCESS_LAUNCH_INPUT=" in seen, seen


def test_launch_json_carries_no_credential(sup, capsys, monkeypatch):
    """AC-7b: a supervised Codex start with the sentinel in the environment writes
    `launch.json` whose argv and record copy carry no sentinel."""
    out, d, _codex, spy, _norm = sup()
    monkeypatch.setenv("OPENROUTER_API_KEY", SENTINEL)
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", harness="codex")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget")
    text = (Path(rec["evidence"]) / "launch.json").read_text()
    assert SENTINEL not in text and SENTINEL not in json.dumps(_launch_json(rec)["argv"])
    spy.reap()


# --- AC-8: the veto recheck ----------------------------------------------------------------------

def test_command_launcher_keeps_the_veto_recheck(lab, capsys, monkeypatch, tmp_path):
    """AC-8 (I1, extends `test_dispatch_handoff_invariants.py::test_i1_veto_between_launch_gate_and_spawn`):
    with the launch check refusing, a command-launcher start raises `_LaunchVetoed`, reaches no
    spawn primitive and leaves no record."""
    out, d, _codex, spy, _norm = lab()
    _runner(out, tmp_path)
    _command_launcher(out)
    runs = Runs(d, monkeypatch, "run-model.sh")
    dry = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", dry_run=True)
    assert dry["rc"] == 0 and "run-model.sh" in dry["out"], dry  # the launcher is the one about to start
    _vetoed(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert runs.calls == [] and _record(d, out, "7-seam") is None


# --- AC-9: structure -----------------------------------------------------------------------------

def test_codex_and_agy_sit_behind_the_registry():
    """AC-9: `_start` calls `_launchers.resolve` exactly once and reaches `executable`,
    `agy_executable` and `probe` of `_dispatch_codex` only through the resolved entry."""
    source = Path(__file__).resolve().parent.parent / "template/scripts/process/dispatch.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    start = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_start")
    resolves, direct = 0, []
    for node in ast.walk(start):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            if node.func.value.id == "_launchers" and node.func.attr == "resolve":
                resolves += 1
            if node.func.attr in ("executable", "agy_executable", "probe") and node.func.value.id in (
                    "codex_run", "_dispatch_codex", "codex"):
                direct.append(node.func.attr)
    assert resolves == 1 and direct == [], (resolves, direct)


# --- AC-11: an explicit builtin ------------------------------------------------------------------

def test_explicit_builtin_is_a_no_op(lab, capsys):
    """AC-11: `launcher: "claude"` on a claude cell gives the no-key argv."""
    out, d, _codex, _spy, _norm = lab()
    base = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", dry_run=True)
    assert base["rc"] == 0, base
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = pol["tiers"]["2"]["plan"]
    cell = {"model": cell} if isinstance(cell, str) else dict(cell)
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "plan": {**cell, "launcher": "claude"}}}})
    named = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", dry_run=True)
    assert named["rc"] == 0 and named["out"] == base["out"], (named, base)


# --- K's need: the isolation flag's one place ------------------------------------------------------

def test_isolation_seam_puts_the_flag_at_its_one_place(sup, capsys, monkeypatch):
    """K3 seam (stream K wires `codex_isolated`): armed, the supervised Codex argv carries
    `--ignore-user-config` right after `exec` and `executable` accepts it there; the probe's
    `app-server` argv never carries it; off, the argv has no such flag."""
    out, d, codex, spy, _norm = sup()
    seen: list[list[str]] = []
    real_popen = d.subprocess.Popen

    def popen(argv, *a, **k):
        if "app-server" in list(argv):
            seen.append(list(argv))
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", harness="codex")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget")
    assert codex.ISOLATION_FLAG not in _launch_json(rec)["argv"]
    spy.reap()
    d._record_path(out, "7-widget").unlink()
    monkeypatch.setattr(d._launchers, "codex_isolated", lambda root: True)
    run = _go(d, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget", harness="codex")
    assert run["rc"] == 0, run
    argv = _launch_json(_record(d, out, "7-widget"))["argv"]
    assert argv[1:3] == ["exec", codex.ISOLATION_FLAG], argv
    assert seen and not any(codex.ISOLATION_FLAG in a for a in seen)
    with pytest.raises(ValueError):
        codex.executable(argv, "gpt-6-sol", "execute", None, preview=True)  # not armed: refused
    spy.reap()


# --- code review round 1 ------------------------------------------------------------------------

def test_policy_class_the_pinned_variant_lacks_still_prints(sup, capsys):
    """r1-1: flags off, `dispatch policy --class X` exits 0 when a class cell is pinned to a
    harness variant that has no class X: the base line, then a short note."""
    out, d, _codex, _spy, _norm = sup()
    _local_policy(out, {"classes": {"research": {"execute": {"model": "claude-opus-5", "harness": "codex"}}}})
    rc, text = _policy_out(d, out, capsys, "--tier", "2", "--class", "research")
    lines = text.splitlines()
    assert rc == 0 and "execute: claude-opus-5" in lines, text
    note = lines[lines.index("execute: claude-opus-5") + 1]
    assert note.startswith("  harness codex cannot resolve this cell"), note
    assert any(ln.startswith("command: ") for ln in lines)


def test_codex_launcher_never_applies_to_a_review(lab):
    """r1-2: `launcher: "codex"` on a review or plan-review cell is refused at load — a review
    keeps its route, lens and parity exactly as on the base."""
    out, d, _codex, _spy, _norm = lab()
    cell = {"model": "gpt-6-sol", "launcher": "codex",
            "command": "codex exec --model {model} --sandbox read-only {prompt}"}
    for key, where in (("review", "tiers.2.review.launcher"), ("plan_review", "tiers.2.plan_review.launcher")):
        _local_policy(out, {"tiers": {"2": {key: cell}}})
        why = _load_refusal(d, out)
        assert why and where in why, (key, why)
        (out / "docs/process/model-policy.local.json").unlink()


def test_a_harness_flag_wins_over_the_codex_launcher(sup, capsys, tmp_path):
    """r1-3: `--harness claude` wins over F2 (no supervisor, no `codex` label); F2 itself
    records `harness_source: launcher`, which the chain does not carry."""
    out, d, _codex, spy, _norm = sup()
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "launcher": "codex",
            "command": f"{binary} exec --model {{model}} --sandbox workspace-write {{prompt}}"}
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "plan": cell}}})
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-widget", harness="claude")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget") or {}
    assert [c["kind"] for c in _spawned(spy)] == ["popen"] and rec.get("launcher") == "other", (rec, run)
    assert d.carried_harness(rec, "execute") in (None, "claude")
    spy.reap()
    d._record_path(out, "7-widget").unlink()
    spy.calls.clear()
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-widget")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget") or {}
    assert rec.get("harness") == "codex" and rec.get("harness_source") == "launcher", rec
    assert d.carried_harness(rec, "execute") is None
    spy.reap()


def test_a_displaced_template_is_never_parsed(lab, capsys, monkeypatch, tmp_path):
    """r1-4: with a command launcher selected, an unparseable displaced template refuses
    neither the dry run nor the start."""
    out, d, _codex, _spy, _norm = lab()
    _runner(out, tmp_path)
    _command_launcher(out, extra={"phases": {"plan": {"command": 'claude -p "{prompt} --model {model}'}}})
    runs = Runs(d, monkeypatch, "run-model.sh")
    dry = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", dry_run=True)
    assert dry["rc"] == 0 and "run-model.sh" in dry["out"], dry
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 0 and len(runs.calls) == 1, run


def test_declared_keys_come_from_dispatch_in_a_detached_run(lab, capsys, monkeypatch, tmp_path):
    """r1-5: a declared key takes dispatch's current value over a same-named policy `env`
    entry in a detached run; absent from dispatch's environment, it is unset."""
    out, d, _codex, _spy, _norm = lab()
    _runner(out, tmp_path)
    _command_launcher(out, env_keys=["OPENROUTER_API_KEY"],
                      extra={"env": {"OPENROUTER_API_KEY": "policy-value"}})
    monkeypatch.setenv("OPENROUTER_API_KEY", SENTINEL)
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 0, run
    _wait_for(tmp_path / "seen.env")
    env = (tmp_path / "seen.env").read_text()
    assert f"OPENROUTER_API_KEY={SENTINEL}" in env and "policy-value" not in env, env
    _dispatch_stop(d, out)
    (tmp_path / "seen.env").unlink()
    monkeypatch.delenv("OPENROUTER_API_KEY")
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert run["rc"] == 0, run
    _wait_for(tmp_path / "seen.env")
    assert "OPENROUTER_API_KEY" not in (tmp_path / "seen.env").read_text()


def _dispatch_stop(d, out: Path) -> None:
    deadline = time.time() + 10
    while time.time() < deadline and any(r["branch"] == "7-seam" and r["alive"] for r in d.records(out)):
        time.sleep(0.2)
    d._record_path(out, "7-seam").unlink()


def test_a_tree_in_head_is_no_committed_runner(lab, capsys, monkeypatch, tmp_path):
    """r1-6: the entry's path in HEAD must be a blob — a directory there, an executable in the
    working tree, is refused."""
    out, d, _codex, spy, _norm = lab()
    runs = Runs(d, monkeypatch, "run-model")
    (out / "tools/run-model.sh").mkdir(parents=True)
    (out / "tools/run-model.sh/a.txt").write_text("x\n")
    _git(out, "add", "tools/run-model.sh/a.txt")
    _git(out, "commit", "-q", "-m", "a tree")
    shutil.rmtree(out / "tools/run-model.sh")
    _runner(out, tmp_path, commit=False)
    _command_launcher(out)
    assert "not committed in HEAD" in _refused_start(d, out, capsys, spy, runs, tmp_path)["err"]


# --- code review round 2 ------------------------------------------------------------------------

def test_a_displaced_agy_command_admits_nothing(lab, capsys, monkeypatch, tmp_path):
    """r2-1: on an Antigravity-only policy a command launcher's start runs no check derived from
    the displaced `agy` command — no reviewer classification of a model it never hands to agy."""
    out, d, _codex, spy, _norm = lab(AGY_ONLY)
    _runner(out, tmp_path)
    _command_launcher(out, cell={"model": "or-unclassed-9", "launcher": "or"})
    dry = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", dry_run=True)
    assert dry["rc"] == 0 and "run-model.sh" in dry["out"], dry
    run = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    spawned = _spawned(spy)
    assert run["rc"] == 0 and len(spawned) == 1 and "run-model.sh" in str(spawned[0]), (run, spawned)


def test_a_dry_run_admits_the_launcher_as_a_start(lab, capsys, monkeypatch, tmp_path):
    """r2-2: the dry run refuses a missing or uncommitted launcher file exactly as a start does:
    rc 1, the same message, no `would start`."""
    out, d, _codex, spy, _norm = lab()
    runs = Runs(d, monkeypatch, "run-model")
    _command_launcher(out)  # missing
    for cause in ("missing", "not committed in HEAD"):
        dry = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", dry_run=True)
        real = _refused_start(d, out, capsys, spy, runs, tmp_path)
        assert dry["rc"] == 1 and cause in dry["err"] and "would start" not in dry["out"], dry
        assert dry["err"].strip().splitlines()[-1] == real["err"].strip().splitlines()[-1], (dry, real)
        _runner(out, tmp_path, commit=False)  # then untracked


def test_admission_checks_the_argv_it_spawns(lab, capsys, monkeypatch, tmp_path):
    """r2-3: admission checks exactly the `argv[0]` selected for spawn — a path that changes
    after the one resolve cannot leave the spawned file unchecked."""
    out, d, _codex, spy, _norm = lab()
    _runner(out, tmp_path)
    swapped = _runner(out, tmp_path, "tools/run-model-b.sh", commit=False)  # executable, never committed
    _command_launcher(out)
    runs = Runs(d, monkeypatch, "run-model")
    real = d._launchers.Launcher.resolved
    seen: list[int] = []

    def resolved(self, main):
        seen.append(1)
        return Path(os.path.realpath(swapped)) if len(seen) == 1 else real(self, main)
    monkeypatch.setattr(d._launchers.Launcher, "resolved", resolved)
    run = _refused_start(d, out, capsys, spy, runs, tmp_path)
    assert "not committed in HEAD" in run["err"], run


# --- K3 wired: isolation through the codex launcher ---------------------------------------------

def _would_start(said: str) -> list[str]:
    lines = said.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("dispatch: would start"))
    return ast.literal_eval(lines[at + 1].strip())


def test_armed_isolation_reaches_the_codex_launcher_and_the_policy_print(sup, capsys, tmp_path):
    """K3 after R: armed `autopilot.codex_isolation`, an F2 cell (`launcher: "codex"`) runs with
    the explicit isolated effort and `--ignore-user-config` at its place, as a parity promotion
    does; `dispatch policy` shows that effort and the one isolation line."""
    out, d, codex, _spy, _norm = sup()
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "launcher": "codex",
            "command": f"{binary} exec --model {{model}} --sandbox workspace-write {{prompt}}"}
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"effort_defaults": {}}))
    for armed in (False, True):
        _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "plan": cell}},
                            "autopilot": {"codex_isolation": armed}})
        dry = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-widget", dry_run=True)
        assert dry["rc"] == 0, dry
        argv = _would_start(dry["out"])
        rc, text = _policy_out(d, out, capsys, "--tier", "2")
        plan = text.splitlines()[text.splitlines().index("plan: gpt-6-sol  via `" + cell["command"] + "`") + 1]
        if not armed:
            assert codex.ISOLATION_FLAG not in argv and "model_reasoning_effort=medium" not in argv, argv
            assert "codex isolation" not in text and "effort -" in plan, (plan, text)
            continue
        assert argv[1:3] == ["exec", codex.ISOLATION_FLAG], argv
        assert argv[-3:-1] == ["-c", "model_reasoning_effort=medium"], argv
        assert rc == 0 and "launcher codex · harness codex" in plan and "effort medium (isolated)" in plan, plan
        assert "codex isolation: on (effort medium, user config ignored)" in text.splitlines(), text


def test_armed_isolation_keeps_the_project_effort_of_an_explicit_codex_launcher(sup, capsys, tmp_path):
    """Code review round 3 (lead fix at the cap): an F2 cell with a bare `codex exec` template
    keeps the effort the project chose — a base `effort_defaults` entry or the cell's own
    effort — under armed isolation, instead of the isolated default or a refusal."""
    out, d, _codex, _spy, _norm = sup()
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    bare = {"model": "gpt-6-sol", "launcher": "codex",
            "command": f"{binary} exec --model {{model}} --sandbox workspace-write {{prompt}}"}
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"effort_defaults": {}}))
    for cell, extra in ((bare, {"effort_defaults": {"plan": "high"}}), ({**bare, "effort": "high"}, {})):
        _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "plan": cell}},
                            "autopilot": {"codex_isolation": True}, **extra})
        dry = _go(d, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-widget", dry_run=True)
        assert dry["rc"] == 0, (cell, dry)
        argv = _would_start(dry["out"])
        assert argv[-3:-1] == ["-c", "model_reasoning_effort=high"], (cell, argv)
