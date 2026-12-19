"""v2.117 plan C (harness): agy grants and trust per run (#491, #479), effort defaults
(#477), the plan-review cell and review routing (#478), the supervised read-only agy
review, and the prompt watcher's `pending_prompt` (plan B's tower reads it)."""
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_dispatch_codex import fake_codex, review_repo as review_repo

sys.dont_write_bytecode = True

MODULES = ("dispatch", "_dispatch_codex", "publish_guard", "attest", "attest_evidence", "check_review", "report", "process_git",
           "tower", "lane", "gate_invoke", "merge_route", "check_fix_streak", "plan_drift")
AGY_ONLY = {"project_name": "d", "harness": "antigravity", "harnesses": {"claude": False, "antigravity": True}}
SKILLS = ".agents/skills"


def _load(out: Path):
    path = str(out / "scripts/process")
    sys.path.insert(0, path)
    for name in MODULES:
        sys.modules.pop(name, None)
    return importlib.import_module("dispatch"), importlib.import_module("_dispatch_codex")


@pytest.fixture
def mods(render, tmp_path):
    loaded = {}

    def build(data=None):
        out = render(tmp_path / f"r{len(loaded)}", data or {"project_name": "d"})
        loaded["out"] = out
        return (out, *_load(out))
    yield build
    if "out" in loaded:
        with_path = str(loaded["out"] / "scripts/process")
        if with_path in sys.path:
            sys.path.remove(with_path)
    for name in MODULES:
        sys.modules.pop(name, None)


# --- grants (#491) -------------------------------------------------------------------------

_SCRIPT = re.compile(r"(?:(python3|python|uv run) )?(?:scripts/process/)?([a-z_]+\.py)(?: (policy|new|check|ask))?")
_SKILL_KEY = {"brainstorm": "brainstorm", "plan": "plan", "execute": "execute", "quick": "execute",
              "review": "review"}


def _named(text: str):
    """(form or None, script with its subcommand) for each process script the text gives as a
    command — in backticks; a bare name in prose (`… belongs to finish.py`) is no command."""
    for m in (m for span in re.findall(r"`([^`]+)`", text) for m in [_SCRIPT.match(span.strip())] if m):
        script = m.group(2) + (f" {m.group(3)}" if m.group(3) else "")
        if script.startswith("dispatch.py") and not m.group(3):
            continue  # prose about dispatch.py itself, not a command the worker runs
        yield m.group(1), script


_TOOL = re.compile(r"(mktemp|git|gh|npm|rm) [^`<]*")


def _tools(text: str):
    """Other commands the text gives in backticks (`mktemp -d`, `git …`)."""
    for span in re.findall(r"`([^`]+)`", text):
        m = _TOOL.match(span.strip())
        if m:
            yield m.group(0).strip()


def test_every_command_a_phase_names_is_granted(mods, tmp_path):
    """Round 2, finding 3: each process script a phase's prompt or agy skill tells the
    worker to run is granted to that phase — in the spelling the text uses."""
    out, d, _codex = mods(AGY_ONLY)
    wt = tmp_path / "wt"
    wt.mkdir()
    texts: dict[str, list[str]] = {k: [] for k in d.GRANT_KEYS}
    for phase, kw in [("brainstorm", {}), ("plan", {}), ("execute", {}), ("execute", {"warm": True}),
                      ("execute", {"quick": True}), ("review", {}), ("review", {"plan_review": True})]:
        for tier in (1, 2, 3):
            key = d.PLAN_REVIEW_CELL if kw.get("plan_review") else phase
            texts[key].append(d.prompt_for(phase, 7, tier, "7-w", "gemini-4-neon", **kw))
    for skill, key in _SKILL_KEY.items():
        for f in (out / SKILLS / skill).glob("SKILL.md*"):
            texts[key].append(f.read_text(encoding="utf-8"))
    checked = 0
    for key, chunks in texts.items():
        grants = d.agy_grants(wt, "7-w", key)
        commands = [g[len("command("):-1] for g in grants if g.startswith("command(")]
        for form, script in (x for t in chunks for x in _named(t)):
            forms = [form] if form else ["python3"]
            for f in forms:
                want = f"{f} scripts/process/{script}"
                assert any(want.startswith(c) for c in commands), f"{key}: `{want}` is not granted"
                checked += 1
        for tool in (x for t in chunks for x in _tools(t)):
            assert any(tool.startswith(c) for c in commands), f"{key}: `{tool}` is not granted"
            checked += 1
    assert checked > 15


def test_review_grants_never_write_and_extras_stay_in_the_worktree(mods, tmp_path):
    _out, d, _codex = mods()
    wt = tmp_path / "wt"
    wt.mkdir()
    review = d.agy_grants(wt, "7-w", "review")
    assert not any(g.startswith("write_file(") or " commit" in g or " push" in g for g in review)
    execute = d.agy_grants(wt, "7-w", "fix")  # fix runs with the execute grants
    assert f"write_file({wt.resolve()})" in execute
    assert "command(git push origin 7-w)" in execute and f"command(git -C {wt.resolve()} status)" in execute
    with pytest.raises(SystemExit, match="another branch"):
        d.agy_grants(wt, "7-w", "execute", {"execute": ["command(git push origin main)"]})
    with pytest.raises(SystemExit, match="outside the worktree"):
        d.agy_grants(wt, "7-w", "execute", {"execute": ["write_file(../elsewhere)"]})
    with pytest.raises(SystemExit, match="wildcards"):
        d.check_allow_extra({"plan": ["command(rm *)"]}, "p")


def test_an_agy_run_gets_its_own_grant_file_and_trust(mods, tmp_path, monkeypatch, capsys):
    out, d, _codex = mods(AGY_ONLY)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    path = d.write_grant_file(out, "7-w", 123, wt, d.agy_grants(wt, "7-w", "plan"))
    data = json.loads(path.read_text())
    assert data["trustedWorkspaces"] == [str(wt.resolve())]
    assert path.resolve().is_relative_to((out / ".git").resolve())  # outside every worktree
    d.drop_grant_file({"grant_file": str(path)})
    assert not path.exists()
    pol = d.load_policy(out)
    argv = d.build_argv(pol, "gemini-4-neon", "P", "7-w", 7, "plan", "medium", None, settings=str(path))
    assert argv[:3] == ["agy", "--settings", str(path)] and "-i" in argv
    # a project's own agy command without {settings} still gets the file, in front
    own = d.build_argv({**pol, "phases": {}, "command": "agy -p {prompt} --model {model}"}, "m", "P", "b", 1,
                       "plan", None, None, settings="/g.json")
    assert own[:3] == ["agy", "--settings", "/g.json"]
    assert d.own_settings(["agy", "--settings=/x"]) and not d.own_settings(own[3:])


# --- effort defaults (#477) and the plan-review cell (#478) ----------------------------------

def test_effort_defaults_fill_an_empty_cell_and_a_local_value_replaces_them(mods):
    out, d, _codex = mods()
    pol = d.load_policy(out, harness="codex")
    cell = d.cell_for(pol, 2, "review")
    assert cell.effort is None
    effort, note = d.effective_effort(pol, "review", cell, d.command_of(pol, "review", cell))
    assert (effort, note) == ("medium", None)
    argv = d.build_argv(pol, cell.model, "P", "b", 1, "review", effort, cell.command)
    assert argv[-3:-1] == ["-c", "model_reasoning_effort=medium"]
    # no {effort} in the command: dropped, with a note — never a silent pass-through
    bare = {**pol, "phases": {"review": {"command": "codex exec --model {model} --sandbox read-only {prompt}"}}}
    effort, note = d.effective_effort(bare, "review", cell, d.command_of(bare, "review", cell))
    assert effort is None and "no {effort}" in note
    (out / "docs/process/model-policy.codex.local.json").write_text(json.dumps({"effort_defaults": {"plan": "low"}}))
    local = d.load_policy(out, harness="codex")
    assert local["effort_defaults"] == {"plan": "low"}  # a local block replaces the template's whole


def test_stock_tier3_plan_review_is_sol_and_local_review_cells_win_below(mods):
    out, d, _codex = mods()
    pol = d.load_policy(out, harness="codex")
    assert d.cell_for(pol, 3, "plan_review").model == "gpt-6-sol"
    assert d.cell_for(pol, 3, "review").model == "gpt-6-astra"
    (out / "docs/process/model-policy.codex.local.json").write_text(
        json.dumps({"tiers": {"2": {"review": "gpt-6-luna"}}}))
    local = d.load_policy(out, harness="codex")
    assert d.cell_for(local, 2, "plan_review").model == "gpt-6-luna"  # no plan_review cell: the review one
    assert d.cell_for(local, 3, "plan_review").model == "gpt-6-sol"


# --- review routing (#478) -------------------------------------------------------------------

def _fake_bin(where: Path, name: str) -> None:
    where.mkdir(parents=True, exist_ok=True)
    f = where / name
    f.write_text("#!/bin/sh\nexit 0\n")
    f.chmod(0o755)


def test_an_ineligible_preferred_command_is_skipped_without_a_row(mods, tmp_path, monkeypatch):
    out, d, codex = mods()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "codex")
    _fake_bin(bin_dir, "agy")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(codex, "implementer_models", lambda *a: (["claude-opus-5"], 0))
    (out / "docs/process/model-policy.codex.local.json").write_text(json.dumps(
        {"phases": {"review": {"command": "codex exec --model {model} --sandbox read-only --yolo {prompt}"}}}))
    route = d.route_review(out, issue=7, branch="7-w", tier=2, cls=None, plan_review=True, plan_paths=["p.md"])
    assert route["skips"][0] == "ineligible:codex"
    assert not (d._records_dir(out) / "codex" / codex.UNAVAILABLE).exists()  # a static refusal: no row
    if shutil.which("bwrap"):
        assert route["chosen"] == "antigravity" and route["reason"].startswith("fallback: ")


def test_an_author_family_reviewer_is_skipped_and_none_other_is_residual(mods, tmp_path, monkeypatch):
    out, d, codex = mods()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "codex")
    _fake_bin(bin_dir, "bwrap")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin:/bin")
    monkeypatch.setattr(codex, "implementer_models", lambda *a: (["gpt-6-sol"], 0))
    route = d.route_review(out, issue=7, branch="7-w", tier=2, cls=None, plan_review=False, plan_paths=[])
    assert "author-family:codex" in route["skips"] and "absent:antigravity" in route["skips"]
    assert route["chosen"] == "base"  # the base Claude policy: another family than the author
    monkeypatch.setattr(codex, "implementer_models", lambda *a: (["claude-opus-5"], 0))
    (out / "docs/process/model-policy.codex.local.json").unlink(missing_ok=True)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # git, no codex or agy
    route = d.route_review(out, issue=7, branch="7-w", tier=2, cls=None, plan_review=False, plan_paths=[])
    assert route["reason"] == "none-other" and route["chosen"] == "base"


# --- the supervised agy review ---------------------------------------------------------------

def test_agy_executable_pins_the_review_shape(mods):
    _out, _d, codex = mods()
    ok = ["agy", "-p", "PROMPT", "--model", "gemini-4-neon", "--effort", "medium"]
    assert codex.agy_executable(ok, "gemini-4-neon", "medium", preview=True)
    for bad in (ok + ["--mode", "accept-edits"], ["agy", "--settings", "x", *ok[1:]], ["sh", *ok[1:]]):
        with pytest.raises(ValueError):
            codex.agy_executable(bad, "gemini-4-neon", "medium", preview=True)


def _bwrap_works() -> bool:
    if not shutil.which("bwrap"):
        return False
    r = subprocess.run(["bwrap", "--ro-bind", "/", "/", "--unshare-pid", "--", "true"], capture_output=True)
    return r.returncode == 0


FAKE_AGY = """#!/bin/sh
# tries what a reviewer must not do, then answers like `agy --output-format json`
touch "$WT/written" 2>/dev/null && echo WT-WRITTEN >&2
touch "$HOME/.agy-escape" 2>/dev/null && echo HOME-WRITTEN >&2
kill -0 "$SUPERVISOR" 2>/dev/null && echo SAW-SUPERVISOR >&2
[ -n "$SSH_AUTH_SOCK$TMUX" ] && echo SAW-AGENT >&2
touch "$TMPDIR/scratch" && echo SCRATCH-OK >&2
printf '%s' '{"type":"result","structured_output":{"verdict":"pass","findings":[],"criteria":[],"refute":[]}}'
"""


@pytest.mark.skipif(not _bwrap_works(), reason="no usable bubblewrap on this host")
def test_review_sandbox_blocks_writes_on_the_production_launch(mods, tmp_path, monkeypatch):
    """The launch dispatch uses (`agy_review_argv` under `launch`/`supervise`): the worktree
    and home stay unwritten, the supervisor is out of sight, the scratch folder works, the
    envelope's `structured_output` becomes the result and `stdout.log` the pinned log."""
    _out, _d, codex = mods()
    wt = tmp_path / "wt"
    wt.mkdir()
    agy = tmp_path / "bin" / "agy"
    agy.parent.mkdir()
    agy.write_text(FAKE_AGY)
    agy.chmod(0o755)
    review = tmp_path / "review"
    review.mkdir()
    schema = review / "schema.json"
    codex.atomic_json(schema, codex._schema(plan_review=False, gate=False))
    scratch = review / "scratch"
    scratch.mkdir()
    argv = codex.agy_review_argv([str(agy), "-p", "x", "--model", "gemini-4-neon"], str(schema), "review it",
                                 scratch)
    assert argv[argv.index("--") + 1:][-2:] == ["--json-schema", str(schema)]
    env = {**os.environ, "WT": str(wt), "SUPERVISOR": str(os.getpid()), "SSH_AUTH_SOCK": "/x", "TMUX": "/y"}
    rec = codex.launch(tmp_path / "ev", argv, wt, env,
                       {"phase": "review", "harness": "antigravity", "schema": str(schema),
                        "result": str(review / "result.json"), "scratch": str(scratch)}, deadline_s=60)
    codex.activate(rec)
    until = time.monotonic() + 60
    while time.monotonic() < until and not (Path(rec["evidence"]) / "terminal.json").exists():
        time.sleep(0.05)
    row = json.loads((Path(rec["evidence"]) / "terminal.json").read_text())
    err = (Path(rec["evidence"]) / "stderr.log").read_text()
    assert row["outcome"] == "completed", err
    assert "SCRATCH-OK" in err
    assert not {"WT-WRITTEN", "HOME-WRITTEN", "SAW-SUPERVISOR", "SAW-AGENT"} & set(err.split())
    assert not (wt / "written").exists() and not scratch.exists()  # the scratch folder goes with the run
    assert json.loads((review / "result.json").read_text())["verdict"] == "pass"
    assert row["stdout_sha256"] == codex.digest(Path(rec["evidence"]) / "stdout.log")


def test_an_interrupted_review_is_reported_once(mods, monkeypatch):
    out, d, codex = mods()
    rec = {"branch": "7-w", "issue": 7, "phase": "review", "harness": "antigravity", "invocation": "abc",
           "evidence": str(out / "ev"), "state": "gone", "model": "gemini-4-neon", "tier": 2}
    (out / "ev").mkdir()
    monkeypatch.setattr(d, "records", lambda root: [rec])
    monkeypatch.setattr(codex, "outcome", lambda r, alive: "interrupted")
    blocked = []
    monkeypatch.setattr(d, "_emit_once_blocked", lambda root, r, note: blocked.append(note))
    calls = []
    monkeypatch.setattr(d, "handoff", lambda root, branch, **k: calls.append(branch) or 3)
    assert d._autopilot_review_handoffs(out) == 1
    assert d._autopilot_review_handoffs(out) == 0  # the marker: never twice
    assert calls == ["7-w"] and len(blocked) == 1


# --- agy dialogs and the prompt watcher (plan B's `pending_prompt`) -------------------------

COMMAND_DIALOG = ["● Working", "Requesting permission for:", "  npm publish --tag next", "Run this command?",
                  "> 1. Yes, run command", "  2. Yes, and always allow", "  3. No", "↑/↓ Navigate · Enter select"]
TRUST_DIALOG = ["Do you trust the contents of this project?", "> Yes, I trust this folder", "  No, exit",
                "↑/↓ Navigate · Enter select"]


def test_agy_dialogs_are_seen_with_their_target(mods):
    _out, d, _codex = mods()
    assert d.dialog_line(COMMAND_DIALOG) == "Requesting permission for:"
    assert d.grant_target(COMMAND_DIALOG) == "npm publish --tag next"
    assert d.dialog_line(TRUST_DIALOG) and d.grant_target(TRUST_DIALOG) == "trust"
    assert d.grant_target(COMMAND_DIALOG[:-1]) is None  # no footer at the bottom: not a dialog


def _tmux_record(d, out, **extra):
    rec = {"branch": "7-w", "issue": 7, "phase": "execute", "model": "gemini-4-neon", "tmux_window": "@9",
           "started": 1000, "worktree": str(out), **extra}
    d._write_record(out, "7-w", rec)
    return rec


def test_pending_prompt_contract(mods, monkeypatch):
    out, d, _codex = mods(AGY_ONLY)
    screen = {"lines": COMMAND_DIALOG + ["x" * 900]}
    screen["lines"][-1] = "↑/↓ Navigate"  # a long line above the footer keeps the dialog
    screen["lines"].insert(-1, "y" * 900)
    monkeypatch.setattr(d, "_pane_state", lambda w: "live")
    monkeypatch.setattr(d, "_screen", lambda w: screen["lines"])
    _tmux_record(d, out, grants="session")
    d.watch_prompts(out)
    pending = json.loads(d._record_path(out, "7-w").read_text())["pending_prompt"]
    assert set(pending) == {"target", "text", "since"} and pending["target"] == "npm publish --tag next"
    assert len(pending["text"]) <= 400 and isinstance(pending["since"], int)
    d.watch_prompts(out)  # still open: first sight stays
    assert json.loads(d._record_path(out, "7-w").read_text())["pending_prompt"]["since"] == pending["since"]
    screen["lines"] = ["> "]
    d.watch_prompts(out)
    assert "pending_prompt" not in json.loads(d._record_path(out, "7-w").read_text())
    # the run ended with a dialog open: removed too
    screen["lines"] = COMMAND_DIALOG
    d.watch_prompts(out)
    monkeypatch.setattr(d, "_pane_state", lambda w: "dead")
    d.watch_prompts(out)
    assert "pending_prompt" not in json.loads(d._record_path(out, "7-w").read_text())
    # a print-mode run has no screen: never a pending prompt
    d._record_path(out, "7-w").unlink()
    d._write_record(out, "8-w", {"branch": "8-w", "issue": 8, "phase": "execute", "pid": os.getpid(),
                                 "started": 1, "worktree": str(out)})
    screen["lines"] = COMMAND_DIALOG
    d.watch_prompts(out)
    assert "pending_prompt" not in json.loads(d._record_path(out, "8-w").read_text())


def test_a_failed_kill_keeps_the_record(mods, monkeypatch):
    out, d, _codex = mods(AGY_ONLY)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    monkeypatch.setattr(d, "_screen", lambda w: COMMAND_DIALOG)
    state = {"pane": "live"}
    monkeypatch.setattr(d, "_pane_state", lambda w: state["pane"])
    monkeypatch.setattr(d, "_tmux", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    grant = out / "grant.json"
    grant.write_text("{}")
    _tmux_record(d, out, grants="session", grant_file=str(grant),
                 pending_prompt={"target": "npm publish --tag next", "text": "t", "since": 1})
    assert [r["stopped"] for r in d.watch_prompts(out)] == [False]  # the window stays live: not stopped
    assert d._record_path(out, "7-w").exists() and grant.exists()
    state["pane"] = "unknown"  # tmux cannot say: uncertain, kept too
    assert not any(r["stopped"] for r in d.watch_prompts(out)) and d._record_path(out, "7-w").exists()
    # a run started after the listing is another run: never stopped for this one's dialog
    listed = d.records(out)
    replaced = json.loads(d._record_path(out, "7-w").read_text())
    d._write_record(out, "7-w", {**replaced, "started": 2000})
    assert d._stop_for_prompt(out, "7-w", listed[0], "x") is False
    d._write_record(out, "7-w", replaced)
    state["pane"] = "live"
    kills = []

    def tmux(*a):
        kills.append(a)
        state["pane"] = "gone"
        return subprocess.CompletedProcess(a, 0, "", "")
    monkeypatch.setattr(d, "_tmux", tmux)
    rows = d.watch_prompts(out)
    assert rows[0]["stopped"] is True and rows[0]["worker"] == "7-w" and rows[0]["since"] == 1
    assert set(rows[0]) == {"worker", "issue", "phase", "target", "since", "stopped"}
    assert not d._record_path(out, "7-w").exists() and not grant.exists()
    reports = d._report.read_reports(out)
    assert reports[-1]["state"] == "failed" and reports[-1]["note"].startswith("needs grant npm publish --tag next")


def test_writing_phase_prompts_carry_the_temp_space_rule(mods):
    _out, d, _codex = mods()
    for phase, kw in [("brainstorm", {}), ("plan", {}), ("execute", {}), ("execute", {"warm": True}),
                      ("execute", {"quick": True})]:
        assert d.TEMP_SPACE in d.prompt_for(phase, 7, 2, "7-w", "m", **kw)
    assert d.TEMP_SPACE not in d.prompt_for("review", 7, 2, "7-w", "m")


# --- the second plan-review lens (#478) --------------------------------------------------------

def _plan_repo(out: Path) -> str:
    def git(*a):
        return subprocess.run(["git", *a], cwd=out, capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "7-w")
    plan = out / ".process-work/plans/2026-12-01-w.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan\n\ntier: 3\n")
    git("add", "-A")
    git("commit", "-q", "-m", "plan")
    return ".process-work/plans/2026-12-01-w.md"


def _configure_second_lens(out: Path) -> None:
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({
        "review_routing": {"plan_review_also": {"from_tier": 3, "harness": "claude"}},
    }))


def test_absent_also_proceeds_configured_failure_blocks(mods, monkeypatch):
    out, d, _codex = mods()
    rel = _plan_repo(out)
    _configure_second_lens(out)
    rec = {"issue": 7, "tier": 3, "harness": "codex", "plan_review": True, "plan_paths": [rel]}
    monkeypatch.setattr(d, "runnable", lambda argv: "not installed")
    lens, note = d.second_lens(out, rec, "7-w")
    assert lens is None and "not set up here" in note and "execute proceeds" in note
    monkeypatch.setattr(d, "runnable", lambda argv: None)
    lens, _note = d.second_lens(out, rec, "7-w")
    assert lens["harness"] == "claude" and set(lens["plan_blobs"]) == {rel}
    assert d.second_lens(out, {**rec, "tier": 2}, "7-w") == (None, None)  # below from_tier
    assert d.second_lens(out, {**rec, "lens": lens}, "7-w") == (None, None)  # the lens itself
    assert d.second_lens(out, {**rec, "harness": None}, "7-w") == (None, None)  # claude passed it already
    # a configured lens that cannot start stays queued: execute never starts around it
    d.queue_add(out, issue=7, phase="review", tier=3, branch="7-w", plan_review=True, lens=lens)
    monkeypatch.setattr(d, "start", lambda root, **k: 3)
    d.drain(out)
    assert [e.get("lens") for e in d.queue_load(out)] == [lens]


def test_stale_lens_is_replaced_in_one_save(mods, monkeypatch):
    out, d, _codex = mods()
    rel = _plan_repo(out)
    stale = {"harness": "claude", "plan_blobs": {rel: "0" * 40}}
    d.queue_add(out, issue=7, phase="review", tier=3, branch="7-w", plan_review=True, lens=stale)
    saves = []
    real_save = d._queue_save
    monkeypatch.setattr(d, "_queue_save", lambda root, entries: saves.append([dict(e) for e in entries])
                        or real_save(root, entries))
    started = []
    monkeypatch.setattr(d, "start", lambda root, **k: started.append(k) or 3)
    d.drain(out)
    assert saves[0] == [{"issue": 7, "phase": "review", "tier": 3, "branch": "7-w", "plan_review": True}]
    assert d.queue_load(out) == saves[0] and len(started) == 0  # no duplicate, no stranded lens
    # a plain plan review already queued: the stale lens just goes
    d.queue_add(out, issue=7, phase="review", tier=3, branch="7-w", plan_review=True, lens=stale)
    assert len(d.queue_load(out)) == 2
    d.drain(out)
    assert d.queue_load(out) == saves[0]


def test_a_local_overlay_without_the_new_placeholders_needs_no_project_step(mods):
    """T8: a downstream local policy (Kenni's shape: plain string cells, its own commands
    without {effort} or {settings}) keeps working on update — the default effort is dropped
    with a note, never a refusal, and no grant file is forced into a command."""
    out, d, _codex = mods()
    (out / "docs/process/model-policy.codex.local.json").write_text(json.dumps({
        "command": "codex exec --model {model} --sandbox workspace-write {prompt}",
        "phases": {"review": {"command": "codex exec --model {model} --sandbox read-only {prompt}"}},
        "tiers": {"2": {"review": "gpt-6-sol", "execute": "gpt-6-luna"}}}))
    pol = d.load_policy(out, harness="codex")
    for key in ("review", "plan_review", "execute"):
        cell = d.cell_for(pol, 2, key)
        assert d.effort_refusal(pol, key, cell) is None
        effort, _note = d.effective_effort(pol, key, cell, d.command_of(pol, key, cell))
        argv = d.build_argv(pol, cell.model, "P", "b", 1, d.base_phase(key), effort, cell.command)
        assert effort is None and "model_reasoning_effort" not in " ".join(argv)


def test_start_writes_records_and_drops_the_grant_file(mods, tmp_path, monkeypatch):
    """The production start of an agy phase: the settings file is in the argv, trusts the
    worktree, is named in the record (with `harness_source`), and goes when the launch fails."""
    out, d, _codex = mods(AGY_ONLY)
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(["git", *args], cwd=out, check=True, capture_output=True)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "agy")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(d, "ensure_worktree", lambda *a: wt)
    monkeypatch.setattr(d, "sync_worktree", lambda *a: None)
    monkeypatch.setattr(d, "held_lanes", lambda _: set())
    monkeypatch.setattr(d, "disk_refusal", lambda _: None)
    monkeypatch.setattr(d, "override_refusal", lambda *a: None)
    launched = []

    def tmux_start(session, window, cwd, argv, extra, log, **k):
        launched.append(argv)
        return (None, "tmux refused") if len(launched) == 1 else ("@5", None)
    monkeypatch.setattr(d, "_tmux_start", tmux_start)
    grants = d.common_dir(out) / d.GRANT_DIR

    def go():
        return d.start(out, issue=9, phase="brainstorm", tier=2, branch="9-ag", title=None, dry_run=False)
    assert go() == 1
    assert not list(grants.glob("*.json"))  # a failed launch leaves no grant file
    assert go() == 0
    rec = d._load_record(out, "9-ag")[1]
    path = Path(rec["grant_file"])
    assert rec["grants"] == "session" and rec["harness_source"] == "base"
    assert launched[-1][launched[-1].index("--settings") + 1] == str(path)
    assert json.loads(path.read_text())["trustedWorkspaces"] == [str(wt.resolve())]
    assert "-i" in launched[-1]


def test_only_a_chosen_harness_travels_to_the_next_phase(mods):
    _out, d, _codex = mods()
    legacy = {"phase": "plan", "harness": "codex"}  # before v2.117: no harness_source, counts as chosen
    assert d.carried_harness(legacy, "execute") == "codex"
    assert d.carried_harness({**legacy, "harness_source": "flag"}, "execute") == "codex"
    assert d.carried_harness({**legacy, "harness_source": "cell"}, "execute") is None
    assert d.carried_harness({**legacy, "harness_source": "route"}, "execute") is None
    assert d.carried_harness(legacy, "review") is None and d.carried_harness({**legacy, "phase": "review"},
                                                                              "execute") is None


def test_a_cell_harness_runs_the_cell_on_that_harness(mods, capsys, monkeypatch):
    out, d, _codex = mods()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    (out / "docs/process/model-policy.local.json").write_text(json.dumps(
        {"tiers": {"2": {**pol["tiers"]["2"], "brainstorm": {"model": "gpt-6-sol", "harness": "codex"}}}}))
    assert d.cell_for(d.load_policy(out), 2, "brainstorm").harness == "codex"
    rc = d.start(out, issue=9, phase="brainstorm", tier=2, branch="9-c", title=None, dry_run=True)
    said = capsys.readouterr()
    assert rc == 0, said.err
    assert "'exec'" in said.out and "'gpt-6-sol'" in said.out


# --- code review round 1 -----------------------------------------------------------------------

def test_cr1_a_base_review_that_cannot_launch_does_not_route_forever(mods, monkeypatch, capsys):
    """Neon 3 / refute 1: an agy-only render whose route ends on the base, agy missing: one
    refusal and one row — not a recursion writing a row per level."""
    out, d, codex = mods(AGY_ONLY)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    monkeypatch.setattr(d, "held_lanes", lambda _: set())
    monkeypatch.setattr(d, "disk_refusal", lambda _: None)
    monkeypatch.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
    monkeypatch.setattr(d, "rebuild_needs_plan_review", lambda *a, **k: [])
    monkeypatch.setattr(d, "review_conflict", lambda *a, **k: None)
    rc = d.start(out, issue=7, phase="review", tier=2, branch="7-w", title=None, dry_run=False)
    assert rc == 3, capsys.readouterr()
    rows = (d._records_dir(out) / "codex" / codex.UNAVAILABLE).read_text().splitlines()
    assert len(rows) == 1 and json.loads(rows[0])["harness"] == "antigravity"
    assert codex.unavailable_ids(d._records_dir(out)) == set()  # refute 3: no codex certificate
    assert "codex unavailable" not in capsys.readouterr().err


def test_cr1_a_cell_pinned_to_the_base_harness_wins_over_the_route(mods, tmp_path, monkeypatch, capsys):
    """Neon 6: `--harness` > cell harness > route > base, the base harness included."""
    out, d, codex = mods()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "codex")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(codex, "implementer_models", lambda *a: (["claude-opus-5"], 0))
    assert d.route_review(out, issue=7, branch="7-w", tier=2, cls=None, plan_review=False,
                          plan_paths=[])["chosen"] == "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    (out / "docs/process/model-policy.local.json").write_text(json.dumps(
        {"tiers": {"2": {**pol["tiers"]["2"], "review": {"model": "claude-opus-5", "harness": "claude"}}}}))
    monkeypatch.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
    d.start(out, issue=7, phase="review", tier=2, branch="7-w", title=None, dry_run=True)
    said = capsys.readouterr().out
    assert "review route" not in said and "claude-opus-5" in said


def test_cr1_candidates_are_judged_on_their_real_launch(mods, tmp_path, monkeypatch):
    """Neon 8: an effort its command cannot carry makes a candidate ineligible, not a launch
    that fails later."""
    out, d, codex = mods()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "codex")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin:/bin")
    monkeypatch.setattr(codex, "implementer_models", lambda *a: (["claude-opus-5"], 0))
    local = out / "docs/process/model-policy.codex.local.json"  # (a remote Codex phase is invalid already)
    local.write_text(json.dumps({"tiers": {"2": {"review": {"model": "gpt-6-sol", "effort": "high"}}},
                                 "phases": {"review": {"command": "codex exec --model {model} --sandbox "
                                                                  "read-only {prompt}"}}}))
    route = d.route_review(out, issue=7, branch="7-w", tier=2, cls=None, plan_review=False, plan_paths=[])
    assert "ineligible:codex" in route["skips"]


def test_cr1_an_agy_review_refuses_before_any_worktree_without_bwrap_or_with_two_plans(mods, monkeypatch,
                                                                                       tmp_path, capsys):
    """Neon 9: both refusals come before the dry run and before a worktree."""
    out, d, codex = mods(AGY_ONLY)
    _plan_repo(out)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "agy")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin:/bin")
    monkeypatch.setattr(d, "uncleared_plans", lambda *a, **k: ["a.md", "b.md"])
    monkeypatch.setattr(d, "ensure_worktree", lambda *a: pytest.fail("no worktree before the refusal"))
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-w", title=None, dry_run=True,
                   plan_review=True, harness="antigravity") == 3
    assert "2 plans are due" in capsys.readouterr().err
    real = shutil.which
    monkeypatch.setattr(d.shutil, "which", lambda n, *a, **k: None if n == "bwrap" else real(n, *a, **k))
    monkeypatch.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-w", title=None, dry_run=True,
                   harness="antigravity") == 3
    assert "no bwrap" in capsys.readouterr().err


def test_cr1_agy_dialogs_without_a_header_and_file_access_are_dialogs(mods):
    """Neon 10: a footer alone still is a dialog (never typed into); `File access` is named."""
    _out, d, _codex = mods()
    lost = ["> 1. Yes, run command", "  2. No", "↑/↓ Navigate · Enter select"]
    assert d.dialog_line(lost) is not None and d.grant_target(lost) == "unknown"
    files = ["File access", "  /etc/hosts", "> 1. Allow", "↑/↓ Navigate"]
    assert d.agy_dialog(files)[1] == "file"


def test_cr1_a_stop_rereads_the_screen(mods, monkeypatch):
    """Neon 10: an answered dialog is never a reason to kill the window."""
    out, d, _codex = mods(AGY_ONLY)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    monkeypatch.setattr(d, "_pane_state", lambda w: "live")
    monkeypatch.setattr(d, "_screen", lambda w: ["> "])  # answered by now
    kills = []
    monkeypatch.setattr(d, "_tmux", lambda *a: kills.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    rec = _tmux_record(d, out, grants="session")
    assert d._stop_for_prompt(out, "7-w", rec, "npm publish --tag next") is False and not kills


def test_cr1_settings_flag_form_never_takes_its_neighbour(mods):
    """Neon 11."""
    _out, d, _codex = mods()
    argv = d.build_argv({"command": "agy -i --settings={settings} --model {model} {prompt}"}, "m", "P")
    assert argv == ["agy", "-i", "--model", "m", "P"]


def test_cr1_every_push_spelling_is_checked(mods, tmp_path):
    """Neon 12: a full git path or flags before `push` do not slip past; malformed refuses."""
    _out, d, _codex = mods()
    wt = tmp_path / "wt"
    wt.mkdir()
    for bad in ("command(/usr/bin/git push origin main)", "command(git -c a=b -C x push origin main)",
                "command(git push)", "command(git push origin 7-w --force)", "nonsense"):
        with pytest.raises(SystemExit):
            d.agy_grants(wt, "7-w", "execute", {"execute": [bad]})


def test_cr1_an_oversized_result_is_no_result(mods, tmp_path):
    """Neon 13: the size bound holds before the retry, not only at handoff."""
    _out, _d, codex = mods()
    schema = tmp_path / "schema.json"
    codex.atomic_json(schema, codex._schema(plan_review=False, gate=False))
    result = tmp_path / "result.json"
    result.write_text(json.dumps({"verdict": "pass", "findings": [], "criteria": [],
                                  "refute": ["x" * (codex.MAX_RESULT_BYTES + 10)]}))
    assert codex._result_ok({"result": str(result), "schema": str(schema)}) is False


def test_cr1_the_second_lens_must_have_attested_the_bound_plan(mods):
    """Neon 14 / refute 2: a lens `review-pass` without its own `-plan` pass on the bound
    plan text queues no execute."""
    out, d, _codex = mods()
    rel = _plan_repo(out)
    blob = subprocess.run(["git", "rev-parse", f"HEAD:{rel}"], cwd=out, capture_output=True,
                          text=True).stdout.strip()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True, text=True).stdout.strip()
    rec = {"model": "claude-opus-5",
           "lens": {"harness": "claude", "plan_blobs": {rel: blob}, "work": "7", "tip": head}}
    assert "no `7-plan` pass" in d.lens_passed(out, rec)
    journal = out / ".process-work/journal/2026/12/01.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(f"REVIEW work=7-plan tier=3 round=1 reviewer=fresh-agent model=claude-opus-5 "
                       f"independence=bundle verdict=pass base={head} head={head}\n")
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "attest"], cwd=out, check=True)
    assert d.lens_passed(out, rec) is None
    assert d.lens_passed(out, {**rec, "lens": {**rec["lens"], "plan_blobs": {rel: "0" * 40}}})
    assert d._valid_entry({"issue": 7, "phase": "review", "plan_review": True,
                           "lens": {"harness": "claude", "plan_blobs": {}}}) is None  # Neon 17


def test_cr1_an_agy_failure_is_named_as_agy(mods):
    """Refute 3 / Neon 7: no `codex unavailable` way out and no Codex label for an agy run."""
    _out, _d, codex = mods()
    hint = codex.fallback_hint(7, "review", False, "r1", 2, "7", harness="antigravity")
    assert "codex unavailable" not in hint and "--harness codex" in hint
    rec = {"branch": "7-w", "harness": "antigravity", "model": "gemini-4-neon", "invocation": "abcdef123",
           "issue": 7, "result_sha256": "x", "route": {"reason": "first"},
           "binding": {"base": "b", "head": "h", "diff_sha256": "d"}}
    text = codex._report_text(rec, {"verdict": "pass", "findings": [], "criteria": [], "refute": []},
                              work="7", plan_review=False)
    assert text.startswith("review: antigravity review") and "route: first" in text and "Codex" not in text


def test_cr1_a_replaced_record_takes_its_grant_file_along(mods, tmp_path):
    """CR1 Neon 16: a gone (or supervised) record replaced by a new run left its grant file."""
    out, d, _codex = mods()
    old = tmp_path / "old-grants.json"
    old.write_text("{}")
    d._write_record(out, "7-w", {"branch": "7-w", "state": "gone", "grant_file": str(old)})
    d._write_record(out, "7-w", {"branch": "7-w", "state": "running", "grant_file": str(old)})
    assert old.exists()  # the same file is this run's own
    d._write_record(out, "7-w", {"branch": "7-w", "state": "running"})
    assert not old.exists()


def _git_out(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _attest_line(out, line):
    journal = out / ".process-work/journal/2026/12/02.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text((journal.read_text() if journal.exists() else "") + line + "\n")
    _git_out(out, "add", "-A")
    _git_out(out, "commit", "-q", "-m", "attest")


def test_cr2_the_lens_pass_is_the_lens_own_on_its_work(mods):
    """CR2 R1: another plan's `-plan` pass by the same model, another harness's pass, or a
    pass from before the lens was queued is no lens pass."""
    out, d, _codex = mods()
    rel = _plan_repo(out)
    blob, tip = _git_out(out, "rev-parse", f"HEAD:{rel}"), _git_out(out, "rev-parse", "HEAD")
    rec = {"model": "claude-opus-5",
           "lens": {"harness": "claude", "plan_blobs": {rel: blob}, "work": "7", "tip": tip}}
    line = ("REVIEW work={w} tier=3 round=1 reviewer={r} model=claude-opus-5 independence=bundle "
            "verdict=pass base={h} head={h}")
    _attest_line(out, line.format(w="99-plan", r="fresh-agent", h=tip))  # another plan's pass
    assert d.lens_passed(out, rec)
    _attest_line(out, line.format(w="7-plan", r="codex", h=tip))  # the first lens's harness
    assert d.lens_passed(out, rec)
    # a pass on the bound text, but from before the lens was queued (at the later tip)
    later = {**rec, "lens": {**rec["lens"], "tip": _git_out(out, "rev-parse", "HEAD")}}
    _attest_line(out, line.format(w="7-plan", r="fresh-agent", h=tip))
    assert d.lens_passed(out, later)
    assert d.lens_passed(out, rec) is None  # the same line stands for a lens queued at `tip`
    assert "no bound plan, work or tip" in d.lens_passed(out, {**rec, "lens": {"harness": "claude",
                                                                                "plan_blobs": {rel: blob}}})


def test_cr2_a_plan_review_without_a_tier_takes_the_plan_tier(mods, monkeypatch):
    """CR2 R2: no or a low `--tier` never skips the lens silently: the plan's declared tier
    counts, and no tier at all queues no execute."""
    out, d, _codex = mods()
    rel = _plan_repo(out)
    _configure_second_lens(out)
    monkeypatch.setattr(d, "runnable", lambda argv: None)
    rec = {"issue": 7, "tier": None, "harness": "codex", "plan_review": True, "plan_paths": [rel]}
    lens, _note = d.second_lens(out, rec, "7-w", 3)
    assert lens and lens["work"] == "7" and lens["tip"] == _git_out(out, "rev-parse", "HEAD")
    assert d.second_lens(out, {**rec, "tier": 2}, "7-w", 3)[0]
    lens, note = d.second_lens(out, rec, "7-w", None)
    assert lens is None and note.endswith(d.NO_EXECUTE)


def test_cr2_a_lens_reads_origin_not_the_stale_local_ref(mods, tmp_path):
    """CR2 N1: the plan moved on origin while the lens sat queued; the local ref did not."""
    out, d, _codex = mods()
    rel = _plan_repo(out)
    origin = tmp_path / "origin.git"
    _git_out(tmp_path, "init", "-q", "--bare", str(origin))
    _git_out(out, "remote", "add", "origin", str(origin))
    _git_out(out, "push", "-q", "origin", "main", "7-w")
    lens = {"harness": "claude", "plan_blobs": {rel: _git_out(out, "rev-parse", f"HEAD:{rel}")}}
    assert d.lens_changed(out, "7-w", lens) == []
    other = tmp_path / "other"
    _git_out(tmp_path, "clone", "-q", "-b", "7-w", str(origin), str(other))
    _git_out(other, "config", "user.email", "t@t")
    _git_out(other, "config", "user.name", "t")
    (other / rel).write_text("# Plan\n\ntier: 3\n\nChanged on another host.\n")
    _git_out(other, "commit", "-qam", "plan: change")
    _git_out(other, "push", "-q", "origin", "7-w")
    assert d.lens_changed(out, "7-w", lens) == [rel]


def test_cr2_a_queued_lens_is_listed_and_droppable(mods, capsys):
    """CR2 N7: `queue drop --plan-review` finds a queued second lens; `queue list` shows it."""
    out, d, _codex = mods()
    rel = _plan_repo(out)
    lens = {"harness": "claude", "plan_blobs": {rel: _git_out(out, "rev-parse", f"HEAD:{rel}")},
            "work": "7", "tip": _git_out(out, "rev-parse", "HEAD")}
    d.queue_add(out, issue=7, phase="review", tier=3, branch="7-w", plan_review=True, lens=lens)
    assert d.queue_load(out)[0]["lens"] == lens  # work and tip survive the queue
    assert d._select_queue_index(d.queue_load(out), issue=7, phase="review", plan_review=True) == (0, None)
    assert d.main(["--root", str(out), "queue", "list"]) == 0
    assert "(lens claude)" in capsys.readouterr().out


@pytest.mark.skipif(not _bwrap_works(), reason="no usable bubblewrap on this host")
def test_review_sandbox_hides_a_socket_behind_a_symlinked_folder_and_skips_a_missing_one(mods, tmp_path,
                                                                                       monkeypatch):
    """On a GitHub runner `/var/run` links to `/run` and the docker socket exists: bwrap
    cannot bind over a path through an absolute symlink, so every agy review failed. The
    sandbox hides the resolved path, once, and skips a path that does not exist."""
    _out, _d, codex = mods()
    real = tmp_path / "run"
    real.mkdir()
    (real / "daemon.sock").write_text("SECRET")
    (tmp_path / "var-run").symlink_to(real)
    linked = tmp_path / "var-run" / "daemon.sock"
    monkeypatch.setattr(codex, "HIDDEN_SOCKETS", (str(linked), str(real / "daemon.sock"),
                                                  str(tmp_path / "missing" / "docker.sock")))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    argv = codex.sandboxed(["sh", "-c", f"cat {linked} 2>/dev/null; echo STARTED"], scratch)
    assert argv.count(str(real / "daemon.sock")) == 1
    assert str(tmp_path / "missing" / "docker.sock") not in argv
    r = subprocess.run(argv, capture_output=True, text=True)
    assert r.returncode == 0 and "STARTED" in r.stdout, r.stderr
    assert "SECRET" not in r.stdout


@pytest.mark.parametrize("base_harness", ["claude", "agy"])
def test_rendered_tier3_chain_queues_no_lens(mods, monkeypatch, base_harness):
    """AC-13: both defaults queue execute after a passed Tier 3 plan review."""
    out, d, _ = mods(AGY_ONLY if base_harness == "agy" else None)
    rel = _plan_repo(out)
    monkeypatch.setattr(d, "plan_review_state", lambda *_: (3, True))
    monkeypatch.setattr(d, "runnable", lambda _: None)
    rec = {"issue": 7, "tier": 3, "branch": "7-w", "phase": "review", "harness": "codex",
           "plan_review": True, "plan_paths": [rel]}
    status = {"state": "review-pass"}
    row = d._chain_select("local", "review", "review-pass", False, True, True)
    ctx = d.ChainContext(out, rec, status, 7, out, False, row=row)
    advance = d.judge_plan_review(ctx)
    assert advance.phase == "execute"
    assert "plan_review_also" not in d.load_policy(out)["review_routing"]
    d._chain_queue(d.ChainProgress(row, ctx, advance))
    queued, = d.queue_load(out)
    assert queued["phase"] == "execute" and not queued.get("lens")


@pytest.mark.parametrize("base_harness", ["claude", "antigravity"])
@pytest.mark.parametrize(("override", "expected"), [
    ({"harness": "codex"}, {"from_tier": 3, "harness": "codex"}),
    ({"from_tier": 2}, {"from_tier": 2, "harness": "claude"}),
])
def test_partial_local_plan_review_lens_keeps_old_defaults(mods, base_harness, override, expected):
    """AC-13: an update preserves each partial opt-in from the local policy."""
    data = {**AGY_ONLY, "modules": {"telemetry": True}} if base_harness == "antigravity" else None
    out, d, _ = mods(data)
    (out / d.LOCAL_POLICY).write_text(json.dumps({"review_routing": {"plan_review_also": override}}))
    assert d.load_policy(out)["review_routing"]["plan_review_also"] == expected


@pytest.mark.parametrize(("shape", "path", "proof", "relation"), [
    ("cli", "route", "argv", "cross"),
    ("service", "route", "argv", "cross"),
    ("cli", "flag", "argv", "cross"),
    ("service", "cell", "argv", "cross"),
    ("cli", "lens", "argv", "cross"),
    ("service", "remote", "none", "unknown"),
    ("cli", "remote-failed", None, None),
    ("cli", "remote-timeout", None, None),
    ("service", "other", "none", "unknown"),
    ("cli", "mixed", "argv", "unknown"),
    ("cli", "refused", None, None),
    ("service", "telemetry-off", None, None),
    ("cli", "lost", "argv", "cross"),
])
def test_review_start_row_every_path(mods, tmp_path, monkeypatch, capsys, shape, path, proof, relation):
    """AC-9, AC-10: capture follows a dispatch launch and measures only proven review models."""
    from datetime import datetime, timedelta, timezone
    from uuid import UUID
    from _helpers import load_script

    now = datetime.now(timezone.utc)
    render_data = {"project_name": shape, "modules": {"telemetry": path != "telemetry-off"}}
    if shape == "service" and path != "telemetry-off":
        render_data.update(harness="claude+antigravity", harnesses={"antigravity": True})
    out, d, _ = mods(render_data)
    rel = _plan_repo(out)
    if path == "lens":
        with (out / rel).open("a", encoding="utf-8") as plan:
            plan.write("issue: #7\n")
        _git_out(out, "commit", "-qam", "bind the plan to its issue")
    if shape == "service":
        (out / "routes.py").write_text("routes = {}\n")
        _git_out(out, "add", "routes.py")
        _git_out(out, "commit", "-qm", "add service")
    base, head = (_git_out(out, "rev-parse", ref) for ref in ("main", "HEAD"))
    base_epoch = int(_git_out(out, "show", "-s", "--format=%ct", base))
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "claude")
    _fake_bin(bin_dir, "other")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
    monkeypatch.setattr(d, "ensure_worktree", lambda *_: out)
    monkeypatch.setattr(d, "sync_worktree", lambda *_: None)
    monkeypatch.setattr(d, "held_lanes", lambda _: set())
    monkeypatch.setattr(d, "disk_refusal", lambda _: None)
    monkeypatch.setattr(d, "_remote_head", lambda *_: head)
    launched = []

    def tmux_start(session, window, cwd, argv, extra, log, **kwargs):
        launched.append((argv, cwd))
        return (None, "no tmux") if path == "refused" else ("@5", None)

    monkeypatch.setattr(d, "_tmux_start", tmux_start)
    policy = {"review_routing": {"review": ["claude"]}, "runner": "tmux"}
    if path == "cell":
        policy["tiers"] = {"2": {"review": {"model": "claude-opus-5", "harness": "claude"}}}
    if path.startswith("remote"):
        policy["phases"] = {"review": {"remote": True}}
    if path in ("remote-failed", "remote-timeout"):
        policy["phases"]["review"].update(runner="detached", command="false {prompt}")
    if path == "remote-timeout":
        def time_out(argv, *args, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

        run = subprocess.run
        monkeypatch.setattr(d.subprocess, "run", lambda argv, *a, **kw: (
            time_out(argv, *a, **kw) if kw.get("timeout") == 300 else run(argv, *a, **kw)))
    if path == "other":
        policy.update(review_routing=None, phases={"review": {"command": "other {prompt}"}})
    (out / d.LOCAL_POLICY).write_text(json.dumps(policy))
    expect_plan = path == "lens"
    author = {"issue": 7, "state": "planned" if expect_plan else "pushed",
              "branch": "7-w", "epoch": base_epoch, "model": "gpt-6-sol"}
    reports = [author, {**author, "epoch": base_epoch - 1, "model": "claude-opus-5"},
               {**author, "branch": "irrelevant", "model": "claude-opus-5"}]
    if path == "mixed":
        reports += [{**author, "model": "claude-opus-5"}, {**author, "model": None}]
    monkeypatch.setattr(d._report, "read_reports", lambda *a, **kw: reports)
    lens = ({"harness": "claude", "plan_blobs": d.plan_blobs(out, head, [rel])}
            if expect_plan else None)
    kwargs = {"issue": 7, "phase": "review", "tier": 2, "branch": "7-w", "title": None,
              "harness": "claude" if path == "flag" else None, "plan_review": expect_plan, "lens": lens}
    assert d.start(out, **kwargs, dry_run=True) == 0
    assert not list((out / ".git").glob("observations-*.jsonl")) and not launched
    if path == "lost":
        (out / ".git/observations.lock").mkdir()
    failed = path in ("refused", "remote-failed", "remote-timeout")
    assert d.start(out, **kwargs, dry_run=False) == int(failed)
    if path not in ("remote-failed", "remote-timeout"):
        assert len(launched) == 1
        assert launched[0][1] == out
    if path == "telemetry-off":
        assert not list((out / ".git").glob("observations-*.jsonl"))
        return
    if path == "lost":
        assert "lost review.start" in capsys.readouterr().err
        return
    obs = load_script(out / "scripts/process/observe_events.py")
    rows, _ = obs.read(out, now - timedelta(days=1), now + timedelta(days=1))
    rows = [r for r in rows if r["kind"] == "review.start"]
    if failed:
        assert rows == []
        return
    assert len(rows) == 1
    row, = rows
    assert UUID(row["attempt"]).version == 4
    expected_path = "route" if path == "mixed" else path
    assert row["path"] == expected_path and row["reviewer_proof"] == proof
    assert row["relation"] == relation and row["base"] == base and row["head"] == head
    assert row["author_models"] == (["claude-opus-5", "gpt-6-sol"] if path == "mixed" else ["gpt-6-sol"])
    assert row["reviewer_model"] == ("claude-opus-5" if proof == "argv" else None)
    assert row["authors_unmeasured"] == (1 if path == "mixed" else 0)
    assert row["work"] == "7" and row["plan_review"] is expect_plan
    assert row["round"] == (None if expected_path == "remote" else 1)


@pytest.mark.parametrize("command", ["codex", "configured-path"])
@pytest.mark.parametrize("same_family", [False, True])
def test_f_missing_candidate_is_classified_after_eligibility(mods, tmp_path, monkeypatch, command, same_family):
    """F-R2-1/6: a missing PATH binary differs from a broken configured path."""
    out, d, _codex = mods()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    variant = out / d.CODEX_POLICY
    config = json.loads(variant.read_text())
    binary = "codex" if command == "codex" else str(bin_dir / "codex")
    config["phases"]["review"]["command"] = f"{binary} exec --model {{model}} --sandbox read-only {{prompt}}"
    variant.write_text(json.dumps(config))
    missing = []
    chosen, reason = d._candidate(out, "codex", tier=2, cls=None, plan_review=False, plan_paths=[],
                                  author_families=["gpt-6" if same_family else "ranked"],
                                  rules={"ranks": {"claude": 1}, "families": ["gpt-6"]},
                                  missing_candidates=missing)
    assert chosen is None and reason == "absent:codex"
    assert missing == (["codex"] if command == "codex" and not same_family else [])


@pytest.mark.parametrize("cause", ["missing", "auth", "profile"])
def test_f_launch_refusal_binds_only_an_eligible_invocation(review_repo, tmp_path, monkeypatch, capsys, cause):
    out, d, codex = review_repo(None)
    bin_dir = tmp_path / "bin"
    (bin_dir / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(bin_dir))
    if cause == "missing":
        (bin_dir / "codex").unlink()
        (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"phases": {"review": {
            "command": "codex exec --model {model} --sandbox read-only {prompt}",
        }}}))
    else:
        fake_codex(bin_dir, mode=cause)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness="codex" if cause == "profile" else None) == 3
    rows = codex.unavailable_rows(d._records_dir(out))
    assert len(rows) == 1
    err = capsys.readouterr().err
    if cause == "profile":
        assert "profile cannot be verified" in err
        assert rows[0]["cause"] is None and d._load_record(out, "7-widget") is None
    else:
        row, = rows
        rec = d._load_record(out, "7-widget")[1]
        assert row["cause"] == cause and row["work"] == "7" and row["round"] == 1
        assert row["head"] == rec["start_head"] == _git_out(out, "rev-parse", "HEAD")
        assert row["invocation"] == rec["invocation"]
        assert "dispatch.py fallback --work 7" in err


# --- v2.135 U5.2 (#476): a `codex` cell of a local review is supervised -----------------------

def test_codex_cell_supervised(review_repo, tmp_path, monkeypatch):
    """AC-13 [R]: armed `autopilot.harness_parity`, a review cell of the base policy whose command
    word is `codex` runs under the Codex supervisor like `--harness codex`: schema, handoff,
    attest, and the handoff's `; attest:` note on its report. Flag off: the base's unsupervised
    start, unchanged."""
    from test_dispatch_codex import PASS, _wait
    out, d, codex = review_repo(PASS)
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "command": f"{binary} exec --model {{model}} --sandbox read-only {{prompt}}"}
    local = out / "docs/process/model-policy.local.json"
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("\n/docs/process/model-policy.local.json\n")
    local.write_text(json.dumps({"tiers": {"2": {**pol["tiers"]["2"], "review": cell}}}))
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    spawned: list[list[str]] = []
    real_popen = subprocess.Popen

    def popen(argv, *a, **k):
        if "exec" in argv and any(Path(str(a)).name == "codex" for a in argv[:6]):  # `nice -n N env` wraps it
            spawned.append(list(argv))
            argv = ["true"]
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)

    def start() -> dict:
        assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False) == 0
        return d._load_record(out, "7-widget")[1]
    off = start()  # flag off: the base's unsupervised local cell
    assert "invocation" not in off and off.get("harness") is None and len(spawned) == 1
    assert "--output-schema" not in spawned[-1]
    d._record_path(out, "7-widget").unlink()

    local.write_text(json.dumps({"tiers": {"2": {**pol["tiers"]["2"], "review": cell}},
                                 "autopilot": {"harness_parity": True}}))
    rec = start()
    assert rec["harness"] == "codex" and rec["invocation"] and rec["harness_source"] == "base"
    assert len(spawned) == 1  # the supervisor runs it, not the plain launch
    _wait(codex, d, rec, "completed")
    assert d.handoff(out, "7-widget") == 0
    row = [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"][-1]
    assert row["note"].startswith("Codex pass attested") and "; attest: " in row["note"]
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "REVIEW work=7 tier=2" in journal and "model=gpt-6-sol" in journal


def test_codex_cell_with_other_flags_is_refused_when_armed(review_repo, tmp_path, monkeypatch, capsys):
    """Armed, a `codex` cell outside the verified CLI shape never falls back to an
    unsupervised run: the start is refused."""
    from test_dispatch_codex import PASS
    out, d, _codex = review_repo(PASS)
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol",
            "command": f"{binary} exec --model {{model}} --sandbox read-only --full-auto {{prompt}}"}
    (out / "docs/process/model-policy.local.json").write_text(json.dumps(
        {"tiers": {"2": {**pol["tiers"]["2"], "review": cell}}, "autopilot": {"harness_parity": True}}))
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    real_popen = subprocess.Popen

    def popen(argv, *a, **k):
        if "exec" in argv and any(Path(str(x)).name == "codex" for x in argv[:6]):
            pytest.fail("an unsupervised codex cell")
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False) == 3
    assert "the Codex command must be" in capsys.readouterr().err


def test_an_own_settings_agy_run_is_stopped_after_the_grace_period(mods, tmp_path, monkeypatch):
    """v2.135 U5.4 (#491) [P]: an agy run whose command passes its own `--settings` is started
    with `grants: "own-settings"` and, like a granted run, stopped once its dialog outstays the
    grace period — already so on the base (the plan's "never stopped" did not hold); kept."""
    out, d, _codex = mods(AGY_ONLY)
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(["git", *args], cwd=out, check=True, capture_output=True)
    bin_dir = tmp_path / "bin"
    _fake_bin(bin_dir, "agy")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    pol = json.loads((out / d.POLICY).read_text())  # an agy-only render: the base policy is agy's
    own = pol["phases"]["brainstorm"]["command"].replace("{settings}", "/own/settings.json")
    (out / d.LOCAL_POLICY).write_text(json.dumps({"phases": {"brainstorm": {"command": own}}}))
    wt = tmp_path / "wt"
    wt.mkdir()
    for name, value in (("ensure_worktree", lambda *a: wt), ("sync_worktree", lambda *a: None),
                        ("held_lanes", lambda _: set()), ("disk_refusal", lambda _: None),
                        ("override_refusal", lambda *a: None), ("_tmux_start", lambda *a, **k: ("@5", None))):
        monkeypatch.setattr(d, name, value)
    assert d.start(out, issue=9, phase="brainstorm", tier=2, branch="9-ag", title=None, dry_run=False) == 0
    rec = d._load_record(out, "9-ag")[1]
    assert rec["grants"] == "own-settings" and "grant_file" not in rec
    d._write_record(out, "9-ag", {**rec, "pending_prompt": {"target": "npm publish --tag next", "text": "t",
                                                            "since": 1}})
    state = {"pane": "live"}
    monkeypatch.setattr(d, "_screen", lambda w: COMMAND_DIALOG)
    monkeypatch.setattr(d, "_pane_state", lambda w: state["pane"])

    def tmux(*a):
        state["pane"] = "gone"
        return subprocess.CompletedProcess(a, 0, "", "")
    monkeypatch.setattr(d, "_tmux", tmux)
    rows = d.watch_prompts(out)
    assert rows and rows[0]["stopped"] is True and not d._record_path(out, "9-ag").exists()


def test_queued_lens_with_a_codex_cell_is_refused_when_armed(review_repo, tmp_path, monkeypatch, capsys):
    """U5.2 [R], code review r1-3: armed, a queued second plan-review lens bound to `claude`
    whose tier cell resolves to `codex` never launches unsupervised — `drain` refuses it,
    naming the mismatch, and the lens stays queued."""
    from test_dispatch_codex import PASS
    out, d, _codex = review_repo(PASS, tier=3)
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "command": f"{binary} exec --model {{model}} --sandbox read-only {{prompt}}"}
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("\n/docs/process/model-policy.local.json\n")
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({
        "tiers": {"3": {**pol["tiers"]["3"], "plan_review": cell}},
        "review_routing": {"plan_review_also": {"from_tier": 3, "harness": "claude"}},
        "autopilot": {"harness_parity": True}}))
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    monkeypatch.setattr(d, "runnable", lambda argv: None)
    rel = ".process-work/plans/2026-10-15-widget.md"
    lens, _note = d.second_lens(out, {"issue": 7, "tier": 3, "harness": "codex", "plan_review": True,
                                      "plan_paths": [rel]}, "7-widget")
    assert lens and lens["harness"] == "claude"
    real_popen = subprocess.Popen

    def popen(argv, *a, **k):
        if "exec" in argv and any(Path(str(x)).name == "codex" for x in argv[:6]):
            pytest.fail("an unsupervised codex lens")
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)
    d.queue_add(out, issue=7, phase="review", tier=3, branch="7-widget", plan_review=True, lens=lens)
    d.drain(out)
    assert "the second lens binds harness `claude` but its review cell's command is `codex`" \
        in capsys.readouterr().err
    assert [e.get("lens") for e in d.queue_load(out)] == [lens]
    assert not d._record_path(out, "7-widget").exists()


def test_open_and_stopped_dialogs_hold_through_the_tick(mods, monkeypatch):
    """AC-1: the tick's prompt watcher gives each outcome a disposition — an open dialog holds
    once and settles when the dialog is gone; a worker stopped on its dialog holds after its
    record is removed, until the branch has work again."""
    out, d, _codex = mods(AGY_ONLY)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    monkeypatch.setattr(d, "_run_chain_unlocked", lambda *_a, **_kw: 0)
    screen = {"lines": COMMAND_DIALOG}
    state = {"pane": "live"}
    monkeypatch.setattr(d, "_screen", lambda w: screen["lines"])
    monkeypatch.setattr(d, "_pane_state", lambda w: state["pane"])
    _tmux_record(d, out)
    d.autopilot(out)
    d.autopilot(out)
    [held] = d.open_holds(out)
    assert (held["scope"], held["reason"]) == ("prompt:7-w", "prompt")
    assert held["detail"]["target"] == "npm publish --tag next"
    screen["lines"] = ["> "]
    d.autopilot(out)
    assert d.open_holds(out) == []

    # an agy run past its grace is stopped on its dialog: held although the record is gone
    grant = out / "grant.json"
    grant.write_text("{}")
    _tmux_record(d, out, grants="session", grant_file=str(grant),
                 pending_prompt={"target": "npm publish --tag next", "text": "t", "since": 1})
    screen["lines"] = COMMAND_DIALOG

    def tmux(*a):
        state["pane"] = "gone"
        return subprocess.CompletedProcess(a, 0, "", "")

    monkeypatch.setattr(d, "_tmux", tmux)
    d.autopilot(out)
    assert not d._record_path(out, "7-w").exists()
    d.autopilot(out)
    [held] = d.open_holds(out)
    assert (held["scope"], held["reason"]) == ("prompt:7-w", "prompt-stopped")


def test_two_due_plans_under_a_parity_codex_cell_name_a_real_exit(review_repo, tmp_path, monkeypatch, capsys):
    """Code review r2-5: armed, the base policy's own `codex` plan-review cell is supervised, and a
    schema run attests one plan — with two due the refusal names the exit that resolves
    differently (parity off for this start, or a non-codex cell), never `--harness claude`."""
    from test_dispatch_codex import PASS, _git
    out, d, _codex = review_repo(PASS, tier=3)
    second = out / ".process-work/plans/2026-10-16-gadget.md"
    second.write_text((out / ".process-work/plans/2026-10-15-widget.md").read_text().replace("widget", "gadget"))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: a second plan")
    _git(out, "push", "-q", "origin", "7-widget")
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "command": f"{binary} exec --model {{model}} --sandbox read-only {{prompt}}"}
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("\n/docs/process/model-policy.local.json\n")
    local = out / "docs/process/model-policy.local.json"
    policy = {"tiers": {"3": {**pol["tiers"]["3"], "plan_review": cell}}}
    local.write_text(json.dumps({**policy, "autopilot": {"harness_parity": True}}))
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    spawned: list[list[str]] = []
    real_popen = subprocess.Popen

    def popen(argv, *a, **k):
        if "exec" in argv and any(Path(str(x)).name == "codex" for x in argv[:6]):
            spawned.append(list(argv))
            argv = ["true"]
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)

    def start(**k) -> int:
        return d.start(out, issue=7, phase="review", tier=3, branch="7-widget", title=None, dry_run=False,
                       plan_review=True, **k)
    assert start() == 3
    err = capsys.readouterr().err
    assert "2 plans are due" in err and '"harness_parity": false' in err and "--harness claude" not in err, err
    assert start(harness="claude") == 3 and "2 plans are due" in capsys.readouterr().err  # the same cell
    local.write_text(json.dumps({**policy, "autopilot": {"harness_parity": False}}))  # the named exit
    assert start() == 0 and len(spawned) == 1, capsys.readouterr().err
