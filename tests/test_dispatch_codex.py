"""Kenni backport II (E1): Codex workers under dispatch — the variant, the catalog
check before every start, the supervisor's receipts, and a Codex review that
`handoff` verifies and attests in one step (ported from Kenni #2357, whose
harness kept Codex reviews advisory; the owner decided they attest)."""
import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import re

import pytest

from _helpers import init_repo

sys.dont_write_bytecode = True

MODULES = ("dispatch", "_dispatch_codex", "publish_guard", "owner_questions", "attest", "attest_evidence",
           "check_review", "report", "process_git", "tower", "lane", "gate_invoke", "merge_route", "check_fix_streak",
           "plan_drift", "form", "observe_events")
PLAN = ("# Plan\n\nissue: #7\ntier: 2\nplan-session model: claude-opus-5\n\n## Decisions\n\n"
        "## Acceptance criteria\n\n- AC-1: When x, the widget shall answer 42.\n\n"
        "## Acceptance → tests\n\nAC-1: tests/test_widget.py::test_widget\n")
TEST = "from widget import widget\n\ndef test_widget():\n    assert widget() == 42\n"


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def mods(render, tmp_path):
    out = render(tmp_path / "t", {"project_name": "d", "modules": {"telemetry": True}})
    path = str(out / "scripts/process")
    sys.path.insert(0, path)
    for name in MODULES:
        sys.modules.pop(name, None)
    try:
        yield (lambda name: importlib.import_module(name)), out
    finally:
        sys.path.remove(path)
        for name in MODULES:
            sys.modules.pop(name, None)


def fake_codex(where: Path, mode: str = "ok", result: dict | None = None, models=("gpt-6-sol",)) -> Path:
    """A `codex` on PATH: `app-server --stdio` answers the catalog, `exec` writes
    `result` to its `-o` path (a review) and exits 0."""
    where.mkdir(parents=True, exist_ok=True)
    binary = where / "codex"
    rows = [{"id": m, "model": m, "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]} for m in models]
    binary.write_text(f"#!{sys.executable}\n" + f"""import json, pathlib, sys, time
MODE, RESULT, ROWS = {mode!r}, {json.dumps(json.dumps(result))}, {rows!r}
if len(sys.argv) > 1 and sys.argv[1] == 'exec':
    assert sys.stdin.read() == ''
    if MODE == 'commit' and 'workspace-write' in sys.argv:  # an execute worker: one commit
        import subprocess
        pathlib.Path('landed.txt').write_text('work')
        subprocess.run(['git', 'add', 'landed.txt'], check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'feat: the work'], check=True)
    if '-o' in sys.argv and json.loads(RESULT) is not None:
        pathlib.Path(sys.argv[sys.argv.index('-o') + 1]).write_text(RESULT)
    print('reviewer stdout', flush=True)
    raise SystemExit(0)
for line in sys.stdin:
    r = json.loads(line)
    if 'id' not in r:
        continue
    m = r['method']
    if MODE == 'timeout':
        time.sleep(10)
    if MODE == 'eof':
        break
    if m == 'initialize':
        out = {{}}
    elif m == 'config/read':
        # project configuration lives in the asked directory (`.codex/config.toml`)
        here = pathlib.Path(r['params'].get('cwd') or '.') / '.codex/config.toml'
        custom = MODE == 'custom' or (here.exists() and 'model_provider' in here.read_text())
        out = {{'config': {{'model_provider': 'custom' if custom else None}}}}
        if MODE in ('base_url', 'catalog', 'profile'):
            out['config'][{{'base_url': 'openai_base_url', 'catalog': 'model_catalog_json', 'profile': 'profile'}}[MODE]] = 'x'
    elif m == 'account/read':
        out = {{'account': None if MODE == 'auth' else {{'type': 'chatgpt'}}}}
    elif m == 'model/list':
        if r['params'].get('cursor'):
            out = {{'data': ROWS, 'nextCursor': None}}
        else:
            out = {{'data': [{{'id': 'other', 'model': 'other'}}], 'nextCursor': 'page2'}}
    if MODE == 'error':
        print(json.dumps({{'id': r['id'], 'error': {{'message': 'failed'}}}}), flush=True)
    else:
        print(json.dumps({{'id': r['id'], 'result': out}}), flush=True)
""")
    binary.chmod(0o755)
    return binary


def _variant(out: Path, binary: Path, model: str = "gpt-6-sol") -> None:
    p = out / "docs/process/model-policy.codex.json"
    v = json.loads(p.read_text())
    for row in [v["default"], *v["tiers"].values(), *v["classes"].values()]:
        for ph in row:
            row[ph] = model
    v["command"] = f"{binary} exec --model {{model}} --sandbox workspace-write {{prompt}}"
    v["phases"]["review"]["command"] = f"{binary} exec --model {{model}} --sandbox read-only {{prompt}}"
    p.write_text(json.dumps(v))


# --- the variant -----------------------------------------------------------------------

def test_the_variant_is_whole_and_never_takes_the_claude_overlay(mods):
    mod, out = mods
    d = mod("dispatch")
    (out / d.LOCAL_POLICY).write_text(json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}}))
    v = d.load_policy(out, harness="codex")
    assert v["runner"] == "detached" and not v.get("env") and not v.get("decision_channel")
    assert d.model_for(v, 3, "review") == "gpt-6-astra"
    assert d.load_policy(out, harness="claude") == d.load_policy(out)
    # the project's values live in its own local file, laid over the variant
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"tiers": {"3": {"review": "gpt-6-sol"}},
                                                        "context_sources": ["AGENTS.md"]}))
    v = d.load_policy(out, harness="codex")
    assert d.model_for(v, 3, "review") == "gpt-6-sol" and v["context_sources"] == ["AGENTS.md"]


@pytest.mark.parametrize("bad", ["unknown", "missing", "malformed", "incomplete", "tmux", "claude-env", "timeout"])
def test_an_unknown_or_incomplete_variant_is_refused(mods, bad):
    mod, out = mods
    d = mod("dispatch")
    p = out / d.CODEX_POLICY
    v = json.loads(p.read_text())
    if bad == "missing":
        p.unlink()
    elif bad == "malformed":
        p.write_text("[]")
    elif bad == "incomplete":
        del v["tiers"]["2"]["brainstorm"]
    elif bad == "tmux":
        v["runner"] = "tmux"
    elif bad == "claude-env":
        v["env"] = {"CLAUDE_CODE_X": "1"}
    elif bad == "timeout":
        v["review_timeout_minutes"] = 0
    if bad not in ("missing", "malformed"):
        p.write_text(json.dumps(v))
    with pytest.raises(SystemExit):
        d.load_policy(out, harness="unknown" if bad == "unknown" else "codex")


def test_the_variant_files_are_gate_files(mods):
    mod, _out = mods
    cr = mod("check_review")
    assert cr.is_gate_path("docs/process/model-policy.codex.json")
    assert cr.is_gate_path("docs/process/model-policy.codex.local.json")


def test_the_harness_travels_through_queue_and_drain(mods, monkeypatch):
    mod, out = mods
    init_repo(out)
    d = mod("dispatch")
    base = {"issue": 7, "phase": "execute", "tier": 3, "branch": "7-x"}
    assert d._valid_entry({**base, "harness": "codex"}) == {**base, "harness": "codex"}
    assert d._valid_entry({**base, "harness": "other"}) is None
    calls = []
    monkeypatch.setattr(d, "start", lambda *a, **kw: calls.append(kw) or 0)
    d.queue_add(out, issue=7, phase="execute", tier=3, branch="7-x", harness="codex")
    assert d.queue_load(out)[0]["harness"] == "codex"
    assert d.drain(out) == 0 and calls[0]["harness"] == "codex" and d.queue_load(out) == []


def test_policy_prints_every_phase_of_the_variant(mods, capsys):
    mod, out = mods
    d = mod("dispatch")
    assert d.main(["--root", str(out), "policy", "--harness", "codex", "--tier", "3"]) == 0
    text = capsys.readouterr().out
    assert all(f"{ph}:" in text for ph in d.PHASES) and "gpt-6-astra" in text


# --- the catalog check -----------------------------------------------------------------

def test_the_catalog_check_pages_to_the_exact_model(mods, tmp_path):
    mod, _out = mods
    got = mod("_dispatch_codex").probe(str(fake_codex(tmp_path / "bin")), tmp_path, os.environ.copy(),
                                       "gpt-6-sol", "medium")
    assert got["model"] == "gpt-6-sol" and got["provider"] == "openai"


@pytest.mark.parametrize("mode, model, effort", [
    ("ok", "missing", None), ("auth", "gpt-6-sol", None), ("custom", "gpt-6-sol", None),
    ("base_url", "gpt-6-sol", None), ("catalog", "gpt-6-sol", None), ("profile", "gpt-6-sol", None),
    ("eof", "gpt-6-sol", None), ("error", "gpt-6-sol", None), ("timeout", "gpt-6-sol", None),
    ("ok", "gpt-6-sol", "high")])
def test_every_catalog_refusal_is_a_real_process_path(mods, tmp_path, mode, model, effort):
    mod, _out = mods
    with pytest.raises(ValueError):
        mod("_dispatch_codex").probe(str(fake_codex(tmp_path / "bin", mode)), tmp_path, os.environ.copy(),
                                     model, effort, timeout=0.5)


@pytest.mark.parametrize("argv", [
    ["codex", "exec", "--model", "m", "--sandbox", "workspace-write", "--json", "p"],
    ["codex", "exec", "--model", "m", "--sandbox", "read-only", "p"],
    ["wrapper", "exec", "--model", "m", "--sandbox", "workspace-write", "p"]])
def test_only_the_verified_cli_shape_runs(mods, argv):
    mod, _out = mods
    with pytest.raises(ValueError):
        mod("_dispatch_codex").executable(argv, "m", "execute", None, preview=True)


def _start_env(d, out, monkeypatch, tmp_path):
    monkeypatch.setattr(d, "_records_dir", lambda _: tmp_path / "records")
    (tmp_path / "records").mkdir(exist_ok=True)
    monkeypatch.setattr(d, "held_lanes", lambda _: set())
    monkeypatch.setattr(d, "disk_refusal", lambda _: None)
    monkeypatch.setattr(d, "override_refusal", lambda *a: None)


def test_a_refused_catalog_starts_nothing_and_records_the_way_out(mods, tmp_path, monkeypatch, capsys):
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    _variant(out, fake_codex(tmp_path / "bin", "auth"))
    _start_env(d, out, monkeypatch, tmp_path)
    wt = tmp_path / "wt"
    monkeypatch.setattr(d, "ensure_worktree", lambda *a: wt.mkdir(exist_ok=True) or wt)
    monkeypatch.setattr(d, "sync_worktree", lambda *a: None)
    monkeypatch.setattr(codex, "launch", lambda *a, **k: pytest.fail("a worker after a refused catalog"))
    rc = d.start(out, issue=7, phase="review", tier=2, branch="7-x", title=None, dry_run=False, harness="codex")
    err = capsys.readouterr().err
    assert rc == 3 and "no logged-in account" in err
    rows = (tmp_path / "records/codex" / codex.UNAVAILABLE).read_text().splitlines()
    row = json.loads(rows[-1])
    assert row["issue"] == 7 and row["phase"] == "review" and row["id"] in codex.unavailable_ids(tmp_path / "records")
    assert f"skipped cross-model work=7: codex unavailable {row['id']}" in err and "--harness claude" in err


def test_the_catalog_is_asked_in_the_worktree_the_worker_runs_in(mods, tmp_path, monkeypatch, capsys):
    """Downstream #240: Codex reads project configuration from its working directory —
    a provider only the worktree configures is refused, though the main checkout has none."""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    _variant(out, fake_codex(tmp_path / "bin"))
    _start_env(d, out, monkeypatch, tmp_path)
    wt = tmp_path / "wt"
    (wt / ".codex").mkdir(parents=True)
    (wt / ".codex/config.toml").write_text('model_provider = "custom"\n')
    monkeypatch.setattr(d, "ensure_worktree", lambda *a: wt)
    monkeypatch.setattr(d, "sync_worktree", lambda *a: None)
    monkeypatch.setattr(codex, "launch", lambda *a, **k: pytest.fail("a worker the catalog check would refuse"))
    rc = d.start(out, issue=7, phase="review", tier=2, branch="7-x", title=None, dry_run=False, harness="codex")
    assert rc == 3 and "provider" in capsys.readouterr().err
    assert (tmp_path / "records/codex" / codex.UNAVAILABLE).exists()


def test_a_dry_run_is_unverified_and_asks_no_catalog(mods, tmp_path, monkeypatch, capsys):
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    _start_env(d, out, monkeypatch, tmp_path)
    monkeypatch.setattr(codex, "probe", lambda *a: pytest.fail("a dry run asked the catalog"))
    assert d.start(out, issue=7, phase="execute", tier=2, branch="7-x", title=None, dry_run=True,
                   harness="codex") == 0
    assert "UNVERIFIED" in capsys.readouterr().out


def test_a_codex_cell_gets_no_shell_form_block_and_ignores_the_key(mods, tmp_path, monkeypatch):
    # #323: the block is Claude's permission matching; Codex has its own sandbox
    mod, out = mods
    d = mod("dispatch")
    _start_env(d, out, monkeypatch, tmp_path)
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"worker_shell_form": "OWN SHELL RULES"}))
    seen = []
    real = d.build_argv
    monkeypatch.setattr(d, "build_argv", lambda pol, model, prompt, *a, **k: seen.append(prompt)
                        or real(pol, model, prompt, *a, **k))
    for phase in ("plan", "execute", "review"):
        assert d.start(out, issue=7, phase=phase, tier=2, branch="7-x", title=None, dry_run=True,
                       harness="codex") == 0, phase
        assert d.SHELL_FORM not in seen[-1] and "OWN SHELL RULES" not in seen[-1], phase
    # the variant ignores the key: no type check refuses it there
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"worker_shell_form": 7}))
    d.load_policy(out, harness="codex")


def test_a_model_attest_cannot_place_is_refused_before_the_run(mods, tmp_path, monkeypatch, capsys):
    mod, out = mods
    d = mod("dispatch")
    _variant(out, fake_codex(tmp_path / "bin"), model="o9-mystery")
    _start_env(d, out, monkeypatch, tmp_path)
    rc = d.start(out, issue=7, phase="review", tier=2, branch="7-x", title=None, dry_run=True, harness="codex")
    assert rc == 3 and "no class" in capsys.readouterr().err


# --- the supervisor ----------------------------------------------------------------------

def _wait(codex, d, rec, wanted=None):
    # a failed review runs twice (one retry); ~2.3 s unloaded — the full suite on four
    # workers stretched it past an earlier 15 s budget once (2026-10-15)
    until = time.monotonic() + 60
    while time.monotonic() < until:
        got = codex.outcome(rec, d._same_process(rec))
        if got in ("completed", "failed", "interrupted"):
            if wanted:
                assert got == wanted
            return got
        time.sleep(0.03)
    pytest.fail("no terminal receipt")


@pytest.mark.parametrize("code, expected", [(0, "completed"), (7, "failed")])
def test_the_supervisor_writes_the_real_exit(mods, tmp_path, code, expected):
    mod, _out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    rec = codex.launch(tmp_path / "ev", [sys.executable, "-c", f"print('out');raise SystemExit({code})"], tmp_path,
                       os.environ.copy(), {"phase": "execute", "model": "m"}, deadline_s=60)
    codex.activate(rec)
    _wait(codex, d, rec, expected)
    assert "out" in (Path(rec["evidence"]) / "stdout.log").read_text()
    terminal = json.loads((Path(rec["evidence"]) / "terminal.json").read_text())
    assert terminal["exit_code"] == code
    terminal["invocation"] = "another"
    (Path(rec["evidence"]) / "terminal.json").write_text(json.dumps(terminal))
    assert codex.outcome(rec, False) == "unknown"


def test_the_deadline_interrupts_and_stop_reaps(mods, tmp_path):
    mod, _out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    rec = codex.launch(tmp_path / "ev", [sys.executable, "-c", "import time;time.sleep(60)"], tmp_path,
                       os.environ.copy(), {"phase": "execute", "model": "m"}, deadline_s=1)
    codex.activate(rec)
    _wait(codex, d, rec, "interrupted")
    rec = codex.launch(tmp_path / "ev2", [sys.executable, "-c", "import time;time.sleep(60)"], tmp_path,
                       os.environ.copy(), {"phase": "execute", "model": "m"}, deadline_s=60)
    codex.activate(rec)
    until = time.monotonic() + 5
    while not (Path(rec["evidence"]) / "started.json").exists() and time.monotonic() < until:
        time.sleep(0.03)
    assert codex.stop_owned(rec, d._same_process) is True


def test_a_review_without_a_valid_result_runs_once_more_then_fails(mods, tmp_path):
    mod, _out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps(codex._schema(plan_review=False, gate=False)))
    counter = tmp_path / "runs"
    argv = [sys.executable, "-c", f"import pathlib;p=pathlib.Path({str(counter)!r});"
                                  "p.write_text(p.read_text()+'x' if p.exists() else 'x')"]
    rec = codex.launch(tmp_path / "ev", argv, tmp_path, os.environ.copy(),
                       {"phase": "review", "model": "m", "schema": str(schema), "result": str(tmp_path / "r.json")},
                       deadline_s=60)
    codex.activate(rec)
    _wait(codex, d, rec, "failed")
    assert counter.read_text() == "xx"


# --- handoff: verified, attested, pushed -------------------------------------------------

@pytest.fixture
def review_repo(render, tmp_path, monkeypatch):
    """A rendered project on branch 7-widget (plan, code, test) with a bare origin, an
    implementer report, and the Codex variant pointing at a fake CLI."""
    def build(result: dict, *, implementer="claude-opus-5", tier=2, gate=False, sibling=False,
              shape="claude", telemetry=True):
        out = render(tmp_path / "r", {"project_name": "d", "harness": shape,
                                      "modules": {"telemetry": telemetry}})
        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        _git(out, "init", "-q", "-b", "main")
        _git(out, "config", "user.email", "t@t")
        _git(out, "config", "user.name", "t")
        _git(out, "remote", "add", "origin", str(origin))
        _variant(out, fake_codex(tmp_path / "bin", result=result))
        if sibling:  # an earlier plan of the same issue, already on main
            (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
            (out / ".process-work/plans/2026-10-01-widget-part-1.md").write_text(PLAN)
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "base")
        _git(out, "push", "-q", "origin", "main")
        _git(out, "checkout", "-q", "-b", "7-widget")
        (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
        (out / ".process-work/plans/2026-10-15-widget.md").write_text(PLAN.replace("tier: 2", f"tier: {tier}"))
        (out / "widget.py").write_text("def widget():\n    return 42\n")
        (out / "tests").mkdir(exist_ok=True)
        (out / "tests/test_widget.py").write_text(TEST)
        if gate:  # the diff touches gate code: the review must refute it
            (out / "scripts/process/extra_gate.py").write_text("X = 1\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "feat: widget")
        _git(out, "push", "-q", "origin", "7-widget")
        path = str(out / "scripts/process")
        sys.path.insert(0, path)
        for name in MODULES:
            sys.modules.pop(name, None)
        d = importlib.import_module("dispatch")
        codex = importlib.import_module("_dispatch_codex")
        monkeypatch.setattr(d, "ensure_worktree", lambda *a: out)
        monkeypatch.setattr(d, "sync_worktree", lambda *a: None)
        monkeypatch.setattr(d, "held_lanes", lambda _: set())
        monkeypatch.setattr(d, "disk_refusal", lambda _: None)
        monkeypatch.setattr(d, "override_refusal", lambda *a: None)
        monkeypatch.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
        monkeypatch.setenv("PROCESS_PHASE", "execute")
        if implementer:
            d._report.write_report(out, "pushed", issue=7, note="", worker="7-widget", model=implementer)
        return out, d, codex
    yield build
    for name in MODULES:
        sys.modules.pop(name, None)
    sys.path[:] = [p for p in sys.path if not p.endswith("/r/scripts/process")]


PASS = {"verdict": "pass", "findings": [], "criteria": ["AC-1: tests/test_widget.py::test_widget"], "refute": []}


def _run_review(out, d, codex, tier=2):
    assert d.start(out, issue=7, phase="review", tier=tier, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "completed")
    return rec


def test_a_codex_review_is_verified_attested_and_pushed_in_one_step(review_repo):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    assert rec["work"] == "7"  # one plan of the issue: the number stays the work (#290)
    assert d.handoff(out, "7-widget") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "REVIEW work=7 tier=2" in journal and "model=gpt-6-sol" in journal and "verdict=pass" in journal
    assert "cross-model" in journal  # the implementer is a Claude, the reviewer another family
    report = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    assert "work: 7" in report and "publish-waived:" in report and "AC-1: tests/test_widget.py::test_widget" in report
    assert _git(out, "status", "--porcelain") == ""
    assert _git(out, "rev-parse", "HEAD") == _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0]
    reports = [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]
    assert reports and reports[-1]["worker"] == "7-widget" and reports[-1]["model"] == "gpt-6-sol"
    # never attested twice
    lines = journal.count("REVIEW work=7")
    assert d.handoff(out, "7-widget") == 0
    again = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert again.count("REVIEW work=7") == lines
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["state"] == "attested"


def test_the_written_report_opens_with_its_header_block(review_repo, render, tmp_path):
    """#286 (Kenni #2686): the title stood above the header block, so the report gate read
    no `review:` and refused the push, and `report_header` read no `work:`."""
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    text = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    review = importlib.import_module("check_review")
    head = review.report_header(text)
    assert head.get("work") == ["7"] and head.get("review"), head
    # the github-issues report gate, as rendered with that module, reads the same file
    gated = render(tmp_path / "gated", {"project_name": "g", "modules": {"github_issues": True}})
    (gated / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    (gated / ".process-work/reviews/2026-10-21-7-codex-review.md").write_text(text)
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'scripts/process'); "
                        "import check_issues as g; hard, _ = g._check_reports(__import__('pathlib').Path('.'), None); "
                        "print('\\n'.join(hard))"], cwd=gated, capture_output=True, text=True)
    assert r.returncode == 0 and "header" not in r.stdout, r.stdout + r.stderr


def test_the_report_header_names_the_round_attest_writes(review_repo):
    """#293 AC-5: findings are counted per round from the report's `round:` header — the
    handoff writes the round its own attest puts on the REVIEW line."""
    out, d, codex = review_repo(PASS)
    journal = out / ".process-work/journal/2026-10-16.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("REVIEW work=7 tier=2 reviewer=r model=claude-opus-5 independence=bundle,non-implementing "
                       "verdict=block round=1\n"
                       # v2.77 asks a class test of a blocked round; this fixture's block had no defect
                       "skipped class-test work=7: a fixture round, no code defect\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1")
    _git(out, "push", "-q", "origin", "7-widget")
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    text = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    head = importlib.import_module("check_review").report_header(text)
    lines = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert head.get("round") == ["2"] and "verdict=pass round=2" in lines, (head, lines)
    # the header block stays one block: `round:` sits before the first blank line
    assert "round: 2" in text.split("\n\n", 1)[0]


def test_a_second_lens_on_a_blocked_head_attests_that_round(review_repo):
    """A Codex lens of a round another lens already blocked on this head (its attest commit
    aside) is that round: one review round stays one blocked round, and owes no REPLAN and
    no class test of a round that never ran (v2.77 cross-model review)."""
    out, d, codex = review_repo(PASS)
    reviewed, base = _git(out, "rev-parse", "HEAD"), _git(out, "rev-parse", "main")
    journal = out / ".process-work/journal/2026-10-16.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("REVIEW work=7 tier=2 reviewer=r model=claude-opus-5 independence=bundle,non-implementing "
                       f"base={base} head={reviewed} verdict=block round=1\n"
                       "skipped class-test work=7: a fixture round, no code defect\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lens a")
    _git(out, "push", "-q", "origin", "7-widget")
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    text = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    head = importlib.import_module("check_review").report_header(text)
    lines = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert head.get("round") == ["1"] and "verdict=pass round=1" in lines, (head, lines)


def _blocked_lens(out, work: str) -> tuple[str, argparse.Namespace]:
    """Lens A blocked `work` on the current head: its attest commit adds the REVIEW line."""
    reviewed, base = _git(out, "rev-parse", "HEAD"), _git(out, "rev-parse", "main")
    journal = out / ".process-work/journal/2026-10-16.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(f"REVIEW work={work} tier=2 reviewer=r model=claude-opus-5 "
                       "independence=bundle,non-implementing "
                       f"base={base} head={reviewed} verdict=block round=1\n")
    return reviewed, argparse.Namespace(work=work, round_=None)


def test_the_lens_round_has_one_owner(mods):
    """#303: the lens-round rule lives in attest, not in the Codex harness."""
    load, out = mods
    attest = load("attest")
    src = (out / "scripts/process/_dispatch_codex.py").read_text()
    assert "def _blocked_round_at" not in src and "def _attest_commit" not in src
    assert "attest.blocked_round_at(" in src
    assert callable(attest.blocked_round_at)
    assert "attest.blocked_round_at(" in (out / "scripts/process/make_review_bundle.py").read_text()


def test_only_attest_commits_keep_a_blocked_round(review_repo):
    """Another lens of a blocked round is one whose head lies only attest commits above the
    blocked head — each adds a REVIEW line and changes nothing but reports, journal and
    records appended to a plan (`records_only`). A plan changed in its content, by a plan
    or a code fix, or a commit adding no REVIEW line, is a fix: the next round (v2.77
    cross-model review, rounds 2 and 3)."""
    out, _d, codex = review_repo(PASS)
    import attest  # this render's, on the path the fixture set (not one a previous test left)
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    for work in ("7-plan", "7"):
        _git(out, "checkout", "-q", "-B", f"t-{work}", "7-widget")
        _reviewed, args = _blocked_lens(out, work)
        plan.write_text(plan.read_text() + "\nREFUTE work=7 round=1: 3 scenarios, none held\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", f"docs: attest {work} round 1, lens a")
        assert attest.blocked_round_at(out, args, _git(out, "rev-parse", "HEAD")) == 1, work
        # the plan changed in its content: a fix, the next round
        plan.write_text(plan.read_text().replace("tier:", "Fixed.\n\ntier:", 1))
        _git(out, "commit", "-q", "-am", "plan: fix round 1")
        assert attest.blocked_round_at(out, args, _git(out, "rev-parse", "HEAD")) is None, work
    # an attest commit that archives the plan (`attest --archive`, a pass of another lens) moves it
    _git(out, "checkout", "-q", "-B", "t-archive", "7-widget")
    _reviewed, args = _blocked_lens(out, "7")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lens a")
    (out / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    _git(out, "mv", ".process-work/plans/2026-10-15-widget.md", ".process-work/plans/archive/2026-10-15-widget.md")
    archived = out / ".process-work/plans/archive/2026-10-15-widget.md"
    archived.write_text(archived.read_text() + "\nREFUTE work=7 round=1: 2 scenarios, none held\n")
    journal = out / ".process-work/journal/2026-10-16.md"
    journal.write_text(journal.read_text() + journal.read_text().replace("verdict=block", "verdict=pass")
                       .replace("reviewer=r", "reviewer=s"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lens b, archive")
    assert attest.blocked_round_at(out, args, _git(out, "rev-parse", "HEAD")) == 1
    # the move holds when git sees no rename: records that outweigh a short plan (v2.77 cross-model
    # review, round 5) — the archive rule pairs the deleted plan with its archived copy
    _git(out, "checkout", "-q", "-B", "t-archive-big", "7-widget")
    _reviewed, args = _blocked_lens(out, "7")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lens a")
    _git(out, "mv", ".process-work/plans/2026-10-15-widget.md", ".process-work/plans/archive/2026-10-15-widget.md")
    archived.write_text(archived.read_text() + "".join(
        f"\nREFUTE work=7 round=1: scenario {n} of a long refute, none held\n" for n in range(80)))
    journal.write_text(journal.read_text() + journal.read_text().replace("verdict=block", "verdict=pass")
                       .replace("reviewer=r", "reviewer=s"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lens b, archive")
    assert not any(k.startswith("R") for k in _git(out, "diff", "--name-status", "-M", "HEAD~1", "HEAD").split()[0::2])
    assert attest.blocked_round_at(out, args, _git(out, "rev-parse", "HEAD")) == 1
    # a lens line byte-identical to one already there (same model, same head) is still added (round 6)
    _git(out, "checkout", "-q", "-B", "t-twin", "7-widget")
    _reviewed, args = _blocked_lens(out, "7")
    journal.write_text(journal.read_text() + journal.read_text().replace("verdict=block", "verdict=pass"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lenses a and b")
    journal.write_text(journal.read_text() + journal.read_text().splitlines()[-1] + "\n")
    _git(out, "commit", "-q", "-am", "docs: attest 7 round 1, lens c")
    assert attest.blocked_round_at(out, args, _git(out, "rev-parse", "HEAD")) == 1
    # a record appended without a REVIEW line (a decision answering the block) is no attest commit
    _git(out, "checkout", "-q", "-B", "t-decision", "7-widget")
    _reviewed, args = _blocked_lens(out, "7")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest 7 round 1, lens a")
    plan.write_text(plan.read_text() + "\n- DECISION 2026-10-16 agent: the finding stays\n")
    _git(out, "commit", "-q", "-am", "plan: decide round 1")
    assert attest.blocked_round_at(out, args, _git(out, "rev-parse", "HEAD")) is None


def test_the_report_text_carries_no_round_it_was_not_given(mods):
    load, _out = mods
    codex = load("_dispatch_codex")
    rec = {"binding": {"base": "b", "head": "h", "diff_sha256": "x"}, "branch": "7-w", "model": "m",
           "invocation": "i", "result_sha256": "r", "issue": 7}
    result = {"verdict": "pass", "findings": [], "criteria": [], "refute": []}
    text = codex._report_text(rec, result, work="7", plan_review=True, review_round=3)
    assert text.split("\n\n", 1)[0].splitlines()[1:4] == ["phase: plan", "work: 7", "round: 3"]
    assert "round:" not in codex._report_text(rec, result, work="7", plan_review=False)


@pytest.mark.parametrize("gate", [False, True], ids=["light-duty", "full-duty"])
def test_a_refused_attest_leaves_the_worktree_clean_and_can_be_handed_off_again(review_repo, gate):
    unproven = {**PASS, "criteria": []}  # no line for AC-1: attest refuses the pass
    if gate:
        unproven["refute"] = ["survives: a stale stamp cannot reach the gate"]
    out, d, codex = review_repo(unproven, gate=gate)
    rec = _run_review(out, d, codex)
    assert rec["gate_code"] is gate
    head = _git(out, "rev-parse", "HEAD")
    assert d.handoff(out, "7-widget") == 1
    assert _git(out, "status", "--porcelain") == "" and _git(out, "rev-parse", "HEAD") == head
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert done["state"] == "refused" and "AC-1" in done["reasons"]
    assert [r["blocked_class"] for r in d._report.read_reports(out) if r.get("state") == "blocked"] == ["red"]
    # Full duty accepts the appended skip. Light duty still needs review evidence.
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    appended = plan.read_text() + "\nskipped ac-trace work=7: the criterion is checked by hand\n"
    if gate:  # T5: the reviewer's own refute counts for nothing; the plan's record does
        appended += "\nREFUTE work=7 round=1: 4 scenarios, 0 findings — a separate refuter, nothing found\n"
    plan.write_text(appended)
    if gate:
        assert d.handoff(out, "7-widget") == 0
        assert "skipped ac-trace" in _git(out, "show", "HEAD:.process-work/plans/2026-10-15-widget.md")
    else:
        assert d.handoff(out, "7-widget") == 1
        done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
        assert done["state"] == "refused" and "AC-1" in done["reasons"]
        assert _git(out, "rev-parse", "HEAD") == head and plan.read_text() == appended


def _single_family_reason(out):
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    plan.write_text(plan.read_text() + "\nskipped cross-model work=7: the implementer is of the reviewer's family\n")
    _git(out, "commit", "-qam", "docs: single-family reason")
    _git(out, "push", "-q", "origin", "7-widget")


def test_the_same_family_is_never_claimed_cross_model(review_repo):
    out, d, codex = review_repo(PASS, implementer="gpt-6-luna")
    _single_family_reason(out)  # v2.117 T8: a Tier 2 single-family pass names its reason
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "single-family" in journal and "cross-model" not in journal
    # an unmeasured implementer is no other family either
    base = _git(out, "merge-base", "main", "HEAD")
    assert codex.independence(out, base, "gpt-6-sol", None) == "single-family"
    assert codex.independence(out, base, "gpt-6-sol", ["claude-sonnet-5"]) == "cross-model"
    assert codex.independence(out, base, "claude-opus-5", ["claude-sonnet-5"]) == "single-family"
    # every implementing model counts: one Codex push among Claude pushes is no other family
    assert codex.independence(out, base, "gpt-6-sol", ["claude-sonnet-5", "gpt-6-luna"]) == "single-family"


def test_a_tampered_or_stale_review_is_never_handed_off(review_repo):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    Path(rec["result"]).write_text(json.dumps({**PASS, "verdict": "block", "findings": []}))
    assert d.handoff(out, "7-widget") == 3
    assert not list((out / ".process-work/reviews").glob("*-codex-*.md")) if (out / ".process-work/reviews").exists() else True
    assert "REVIEW work=7" not in "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))


def test_a_follow_up_without_an_issue_is_refused(review_repo):
    bad = {**PASS, "findings": [{"sev": "minor", "action": "follow-up", "kind": "implementation", "issue": "-",
                                 "class": "judgment", "rule": "-", "at": "-", "origin": "draft", "title": "later"}]}
    out, d, codex = review_repo(bad)
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 3


# --- the tower's traces ------------------------------------------------------------------

def test_the_tower_names_an_unrecorded_skip_and_an_overridden_block(review_repo):
    out, d, codex = review_repo(PASS)
    tower = importlib.import_module("tower")
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    plan.write_text(plan.read_text() + "\nskipped cross-model work=7: codex unavailable deadbeef0000 — no login\n")
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    head = _git(out, "rev-parse", "HEAD")
    base = _git(out, "merge-base", "main", "HEAD")
    (j / "2026-10-15.md").write_text(
        f"REVIEW work=7 tier=2 reviewer=codex model=gpt-6-sol independence=bundle,non-implementing,cross-model "
        f"verdict=block round=1 base={base} head={head}\n"
        f"REVIEW work=7 tier=2 reviewer=fresh model=claude-opus-5 independence=bundle,non-implementing,single-family "
        f"verdict=pass round=1 base={base} head={head}\n")
    kinds = {f["kind"]: f for f in tower.codex_findings(out, [{"path": str(out), "branch": "7-widget"}])}
    assert "deadbeef0000" in kinds["codex-skip-unmatched"]["what"]
    assert "gpt-" in kinds["codex-block-overridden"]["what"]
    row = codex.record_unavailable(d._records_dir(out), issue=7, phase="review", model="gpt-6-sol",
                                   branch="7-widget", reason="no login")
    plan.write_text(plan.read_text().replace("deadbeef0000", row))
    kinds = {f["kind"] for f in tower.codex_findings(out, [{"path": str(out), "branch": "7-widget"}])}
    assert "codex-skip-unmatched" not in kinds


# --- rehydrate --codex ---------------------------------------------------------------------

def test_rehydrate_gives_a_codex_session_the_whole_context_or_stops(render, tmp_path):
    out = render(tmp_path / "r", {"project_name": "d"})
    _git(out, "init", "-q", "-b", "main")
    run = [sys.executable, str(out / "scripts/process/rehydrate.py"), "--codex"]
    got = json.loads(subprocess.run(run, cwd=out, capture_output=True, text=True, check=True).stdout)
    text = got["hookSpecificOutput"]["additionalContext"]
    assert "## Source: docs/process/kernel.md" in text and "## Source: docs/process/model-policy.codex.json" in text
    # kernel.md and CLAUDE.md each have one `## Always-on kernel`; render(include_rules=False) adds none (was 3)
    assert text.count("## Always-on kernel") == 2
    assert "## Always-on kernel" not in text.split("## Working memory", 1)[1]
    assert "## Mandatory rules (full text)" not in text
    assert "# Rehydrated process context" not in text
    (out / "docs/process/model-policy.codex.local.json").write_text(json.dumps({"context_sources": ["NOTES.md"]}))
    got = json.loads(subprocess.run(run, cwd=out, capture_output=True, text=True, check=True).stdout)
    assert got["continue"] is False and "NOTES.md" in got["stopReason"]  # a missing source: no partial context
    (out / "NOTES.md").write_text("project notes\n")
    got = json.loads(subprocess.run(run, cwd=out, capture_output=True, text=True, check=True).stdout)
    assert "project notes" in got["hookSpecificOutput"]["additionalContext"]
    check = subprocess.run([*run, "--check"], cwd=out, capture_output=True, text=True)
    assert check.returncode == 1
    assert subprocess.run([*run, "--install"], cwd=out, capture_output=True, text=True).returncode == 0
    assert subprocess.run([*run, "--check"], cwd=out, capture_output=True, text=True).returncode == 0
    hooks = json.loads((out / ".codex/hooks.json").read_text())["hooks"]["SessionStart"]
    assert len(hooks) == 1 and hooks[0]["hooks"][0]["command"].endswith("--codex")


# --- review findings of v2.73 (code review / refute) -----------------------------------

def test_a_harness_never_crosses_a_review_in_the_chain(mods, monkeypatch):
    """A Codex review's fix round on Codex, or a Codex execute reviewed by Codex, would leave
    the review single-family: the other side of a review takes the default harness."""
    mod, out = mods
    init_repo(out)
    d = mod("dispatch")
    calls = []
    monkeypatch.setattr(d, "queue_add", lambda *a, **k: calls.append(k))
    monkeypatch.setattr(d, "drain", lambda *a: 0)
    monkeypatch.setattr(d, "stop", lambda *a, **k: 0)
    monkeypatch.setattr(d, "plan_review_state", lambda *a, allow_cap=False: (2, True))
    monkeypatch.setattr(d, "plan_gates", lambda *a: None)
    monkeypatch.setattr(d, "work_complete_on_origin", lambda *a: True)
    monkeypatch.setattr(d, "new_code_on_origin", lambda *a: True)
    monkeypatch.setattr(d, "_out", lambda *a: "")
    # a passed Codex plan review queues execute; a Codex execute queues its review; a Codex plan its execute
    for phase, report, plan_review, nxt, carried in (("review", "review-pass", True, "execute", None),
                                                     ("execute", "pushed", False, "review", None),
                                                     ("plan", "planned", False, "execute", "codex")):
        calls.clear()
        rec = {"branch": "7-x", "issue": 7, "phase": phase, "tier": 2, "harness": "codex", "worktree": str(out),
               "started": 1, "state": "gone", "plan_review": plan_review}
        monkeypatch.setattr(d, "records", lambda _r, rec=rec: [rec])
        monkeypatch.setattr(d, "_load_record", lambda *a, rec=rec: (out / "r", rec))
        monkeypatch.setattr(d, "session_report", lambda *a, s=report: {"state": s})
        assert d._chain(out) == 0
        assert [c.get("phase") for c in calls] == [nxt], (phase, calls)
        assert calls[0].get("harness") == carried, (phase, calls[0])


def test_an_issue_with_several_plans_is_attested_by_the_sessions_plan(review_repo, capsys):
    # the issue's number names two plans at head, and attest refuses it: the
    # review attests the plan it reviewed, by its slug (#290)
    out, d, codex = review_repo(PASS, sibling=True)
    rec = _run_review(out, d, codex)
    assert rec["work"] == "2026-10-15-widget"
    assert d.handoff(out, "7-widget") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "REVIEW work=2026-10-15-widget tier=2" in journal and "REVIEW work=7 " not in journal
    hint = codex.fallback_hint(7, "review", False, "r1", 2, rec["work"])
    assert "skipped cross-model work=2026-10-15-widget:" in hint
    assert "work=2026-10-15-widget-plan:" in codex.fallback_hint(7, "review", True, "r1", 2, rec["work"])


def test_a_failed_review_run_records_the_way_out(review_repo, capsys):
    out, d, codex = review_repo(None)  # the fake CLI writes no result: off schema
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")
    assert d.handoff(out, "7-widget") == 3
    err = capsys.readouterr().err
    rows = [json.loads(x) for x in (d._records_dir(out) / "codex" / codex.UNAVAILABLE).read_text().splitlines()]
    assert rows[-1]["head"] == rec["binding"]["head"] and f"codex unavailable {rows[-1]['id']}" in err
    assert "--tier 2" in err


def test_a_failed_attest_commit_leaves_the_worktree_clean_and_rerunnable(review_repo):
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    hooks = out / ".git/hooks"
    hooks.mkdir(exist_ok=True)
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    head = _git(out, "rev-parse", "HEAD")
    assert d.handoff(out, "7-widget") == 1
    assert _git(out, "status", "--porcelain") == "" and _git(out, "rev-parse", "HEAD") == head
    hook.unlink()
    assert d.handoff(out, "7-widget") == 0


def test_a_handoff_that_stopped_after_its_commit_finishes_without_a_second_line(review_repo):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    (Path(rec["evidence"]) / codex.HANDOFF).unlink()  # as if it crashed before its receipt
    journal = lambda: "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))  # noqa: E731
    lines = journal().count("REVIEW work=7")
    assert d.handoff(out, "7-widget") == 0
    assert journal().count("REVIEW work=7") == lines


def test_an_attested_handoff_whose_push_failed_pushes_again(review_repo):
    """Downstream #239: a failed push left `pushed=false` and every later handoff
    returned the old receipt — the attest commit never reached origin."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["pushed"] is False
    journal = lambda: "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))  # noqa: E731
    lines = journal().count("REVIEW work=7")
    hook.unlink()
    assert d.handoff(out, "7-widget") == 0
    assert _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0] == _git(out, "rev-parse", "HEAD")
    assert journal().count("REVIEW work=7") == lines


def test_an_attested_handoff_never_pushes_commits_made_after_it(review_repo):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    hook.unlink()
    (out / "later.txt").write_text("x\n")
    _git(out, "add", "later.txt")
    _git(out, "commit", "-q", "-m", "later")
    remote = _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0]
    assert d.handoff(out, "7-widget") == 1  # the old receipt: not pushed, and nothing pushed now
    assert _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0] == remote
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["pushed"] is False


def test_an_amended_attest_commit_is_never_pushed_again(review_repo):
    """Refute v2.74: an attest commit amended with unreviewed code passed `_committed_attest`."""
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    hook.unlink()
    (out / "evil.py").write_text("X = 1\n")
    _git(out, "add", "evil.py")
    _git(out, "commit", "-q", "--amend", "--no-edit")
    remote = _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0]
    assert d.handoff(out, "7-widget") == 1
    assert _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0] == remote


@pytest.mark.parametrize("issue", ["none", "", "#x"])
def test_a_finding_names_an_issue_or_none(review_repo, issue):
    bad = {**PASS, "findings": [{"sev": "minor", "action": "accept", "kind": "implementation", "issue": issue,
                                 "title": "t"}]}
    out, d, codex = review_repo(bad)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    _wait(codex, d, d._load_record(out, "7-widget")[1], "failed")  # off its schema: the run failed
    assert d.handoff(out, "7-widget") == 3


def test_t5_the_supervised_reviewers_own_refute_is_no_separate_refute(review_repo):
    """AC-10 (replaces the self-refute fixture): on gate code the reviewer's JSON `refute`
    array alone is reviewer-only evidence — it mints no REFUTE line, and the pass owes the
    separate refute, so the handoff attests nothing."""
    refuted = {**PASS, "refute": ["survives: a stale stamp cannot reach the gate"]}
    out, d, codex = review_repo(refuted, gate=True)
    rec = _run_review(out, d, codex)
    assert rec["gate_code"] is True
    assert "refute_report" not in rec or rec["refute_report"] is None
    # nothing to rate: the previous release's gate-code duty, word for word (owner decision
    # "Supervised input = previous release") — the lines it asks for still mint nothing
    assert ("`refute`: this diff touches gate code — attack it per docs/process/refute.md and give each "
            "attempt as one line (`survives: <attack>` or the defect it found).") in codex.review_prompt(rec)
    assert d.handoff(out, "7-widget") != 0
    assert "REVIEW work=7" not in _journal(out)
    plan = (out / ".process-work/plans/2026-10-15-widget.md").read_text()
    assert "REFUTE" not in plan and not list((out / ".process-work/reviews").glob("*-7-codex-*.md"))


REFUTER = ("# Refute of the widget gate\n\n- SCENARIO 1 OWNER: HELD — one stamp reader\n"
           "- SCENARIO 2 FAIL-OPEN: CONFIRMED — a missing stamp file reads as a fresh stamp\n\n"
           "PATTERN: no common cause\n")


def _with_refuter(out, report=REFUTER, name="7-refute-r1.md"):
    rel = f".process-work/reviews/{name}"
    (out / rel).parent.mkdir(parents=True, exist_ok=True)
    (out / rel).write_text(report)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: refuter report")
    _git(out, "push", "-q", "origin", "7-widget")
    return rel


def test_t5_a_rated_refuter_report_is_the_supervised_refute(review_repo):
    """AC-10: the independent refuter's report, committed on the branch, is bound at start;
    the reviewer rates its CONFIRMED scenario by the unchanged label; the handoff renders the
    rated file (the original kept) and the unchanged `refute_line.py` writes the plan's record,
    which rides the attest commit."""
    rated = {**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}
    out, d, codex = review_repo(rated, gate=True)
    rel = _with_refuter(out)
    rec = _run_review(out, d, codex)
    assert rec["refute_report"]["path"] == rel and rec["refute_report"]["confirmed"] == ["2 FAIL-OPEN"]
    prompt = codex.review_prompt(rec)
    # the trusted prompt names the report's path, never its branch-written labels
    assert rel in prompt and "2 FAIL-OPEN" not in prompt and "this diff touches gate code" not in prompt
    assert d.handoff(out, "7-widget") == 0
    plan = _git(out, "show", "HEAD:.process-work/plans/2026-10-15-widget.md")
    assert f"REFUTE work=7 round=1: 2 scenarios, 1 findings (1 major) — rated from `{rel}`" in plan
    rated_rel = rel.replace(".md", ".rated.md")
    text = _git(out, "show", f"HEAD:{rated_rel}")
    assert "SCENARIO 2 FAIL-OPEN: CONFIRMED MAJOR NEW — a missing stamp file" in text
    assert _git(out, "show", f"HEAD:{rel}") + "\n" == REFUTER  # the original stays as written
    assert "verdict=pass" in _journal(out)
    report = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    assert "REFUTE work=" not in report


def test_t5_a_rated_refuter_report_rides_a_tier_2_pass_without_gate_code(review_repo):
    """The data-loss/concurrency trigger at Tier 2 (no gate code): the rated file rides the
    attest commit beside the report and does not count as a second review report."""
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MINOR PRE-EXISTING"]})
    rel = _with_refuter(out)
    rec = _run_review(out, d, codex)
    assert rec["gate_code"] is False and rec["refute_report"]["path"] == rel
    assert d.handoff(out, "7-widget") == 0
    plan = _git(out, "show", "HEAD:.process-work/plans/2026-10-15-widget.md")
    assert "REFUTE work=7 round=1: 2 scenarios, 1 findings (1 minor; 1 pre-existing)" in plan
    assert "verdict=pass" in _journal(out)


def test_t5_a_missing_or_foreign_rating_makes_the_answer_unusable(review_repo):
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True)
    _with_refuter(out)
    rec = _run_review(out, d, codex)
    assert codex._validated({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, rec) is not None
    for refute in ([], ["1 OWNER: MINOR NEW"], ["2 FAIL-OPEN: MAJOR NEW", "2 FAIL-OPEN: MINOR NEW"],
                   ["survives: a stale stamp cannot reach the gate"]):
        assert codex._validated({**PASS, "refute": refute}, rec) is None, refute


def test_t5_a_refused_attest_takes_the_rated_record_back(review_repo):
    """The plan record the handoff wrote rides only an attest that succeeds: a refused dry run
    leaves the plan and the reviews folder as the review found them."""
    out, d, codex = review_repo({**PASS, "criteria": [], "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True)
    rel = _with_refuter(out)
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") != 0  # no AC line: attest refuses the pass
    assert "REFUTE" not in (out / ".process-work/plans/2026-10-15-widget.md").read_text()
    assert not (out / rel.replace(".md", ".rated.md")).exists()


HELD_ONLY = ("# Refute of the widget gate\n\n- SCENARIO 1 OWNER: HELD — one stamp reader\n"
             "- SCENARIO 2 FAIL-OPEN: HELD — a missing stamp file reads as stale\n\n"
             "PATTERN: no common cause\n")


def test_fix_an_all_held_refuter_report_takes_the_attack_the_prompt_asks_for(review_repo):
    """Fix check (supervised input) 1: a bound gate-code refuter report whose every scenario
    HELD has nothing to rate — prompt and bundle are the previous release's (the attack
    sentence, the REFUTE WARNING), the answer that follows the prompt is valid, and the
    handoff records the independent refute from the report, never from the attack lines."""
    attack = {**PASS, "refute": ["survives: a stale stamp cannot reach the gate"]}
    out, d, codex = review_repo(attack, gate=True)
    rel = _with_refuter(out, HELD_ONLY)
    rec = _run_review(out, d, codex)
    assert rec["refute_report"]["path"] == rel and rec["refute_report"]["confirmed"] == []
    assert "touches gate code — attack it per docs/process/refute.md" in codex.review_prompt(rec)
    bundle = Path(rec["binding"]["bundle"]).read_text()
    assert "**REFUTE WARNING:**" in bundle and "REFUTE TO RATE" not in bundle
    assert codex._validated(attack, rec) is not None
    assert codex._validated({**PASS, "refute": []}, rec) is None  # gate code: the attack is owed, as before
    assert d.handoff(out, "7-widget") == 0
    plan = _git(out, "show", "HEAD:.process-work/plans/2026-10-15-widget.md")
    assert f"REFUTE work=7 round=1: 2 scenarios, 0 findings — rated from `{rel}`" in plan, plan
    assert "SCENARIO 2 FAIL-OPEN: HELD" in _git(out, "show", f"HEAD:{rel.replace('.md', '.rated.md')}")
    assert "verdict=pass" in _journal(out)


def test_fix_a_stale_refuter_report_keeps_the_previous_releases_warning(review_repo):
    """Fix check (supervised input) 2: the supervised bundle follows the controller's binding —
    a report the gate moved past binds nothing, so the bundle keeps the previous release's
    REFUTE WARNING and never asks for ratings the prompt does not ask for."""
    out, d, codex = review_repo({**PASS, "refute": ["survives: a stale stamp cannot reach the gate"]}, gate=True)
    _with_refuter(out)
    (out / "scripts/process/extra_gate.py").write_text("X = 2\n")
    _git(out, "commit", "-qam", "fix: the gate again")
    _git(out, "push", "-q", "origin", "7-widget")
    rec = _run_review(out, d, codex)
    assert rec.get("refute_report") is None
    bundle = Path(rec["binding"]["bundle"]).read_text()
    assert "**REFUTE WARNING:** this diff changes gate code" in bundle and "REFUTE TO RATE" not in bundle
    assert "touches gate code — attack it" in codex.review_prompt(rec)


def test_fix_a_fresh_refuter_report_is_to_rate_in_prompt_and_bundle(review_repo):
    """The same decision the other way: a fresh report with a CONFIRMED scenario is rated in
    both the prompt and the bundle, and the warning gives way."""
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True)
    rel = _with_refuter(out)
    rec = _run_review(out, d, codex)
    bundle = Path(rec["binding"]["bundle"]).read_text()
    assert f"**REFUTE TO RATE:** `{rel}`" in bundle and "**REFUTE WARNING:**" not in bundle
    assert f"rate each CONFIRMED scenario of the refuter's report {rel}" in codex.review_prompt(rec)


def test_a_codex_plan_review_attests_the_plan(review_repo):
    plan_pass = {"verdict": "pass", "findings": [], "criteria": [], "refute": []}
    out, d, codex = review_repo(plan_pass, implementer=None)
    d._report.write_report(out, "planned", issue=7, note="", worker="7-widget", model="claude-opus-5")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   plan_review=True, harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "completed")
    assert d.handoff(out, "7-widget") == 0
    report = next((out / ".process-work/reviews").glob("*-7-plan-codex-*.md")).read_text()
    assert "phase: plan" in report
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "REVIEW work=7-plan" in journal and "cross-model" in journal


def test_rehydrate_stops_on_a_malformed_or_escaping_codex_policy(render, tmp_path):
    out = render(tmp_path / "r", {"project_name": "d"})
    _git(out, "init", "-q", "-b", "main")
    run = [sys.executable, str(out / "scripts/process/rehydrate.py"), "--codex"]
    local = out / "docs/process/model-policy.codex.local.json"
    for bad in ('{"context_sources": ["NOTES.md"]', '{"context_sources": [7]}', "[]",
                '{"context_sources": ["/etc/hostname"]}', '{"context_sources": ["../x"]}'):
        local.write_text(bad)
        got = json.loads(subprocess.run(run, cwd=out, capture_output=True, text=True, check=True).stdout)
        assert got.get("continue") is False, bad
    local.unlink()
    assert subprocess.run([*run, "--install"], cwd=out, capture_output=True, text=True).returncode == 0
    assert "/.codex/" in (out / ".git/info/exclude").read_text()
    assert _git(out, "status", "--porcelain", "--", ".codex") == ""


def test_the_tower_survives_a_corrupt_trace_and_forgets_finished_work(review_repo):
    out, d, codex = review_repo(PASS)
    tower = importlib.import_module("tower")
    folder = d._records_dir(out) / "codex"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / codex.UNAVAILABLE).write_text("[" * 200000 + "]" * 200000 + "\n")
    assert isinstance(codex.unavailable_ids(d._records_dir(out)), set)
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    head, base = _git(out, "rev-parse", "HEAD"), _git(out, "merge-base", "main", "HEAD")
    (j / "2026-10-15.md").write_text(
        f"REVIEW work=99 tier=2 reviewer=codex model=gpt-6-sol independence=bundle,non-implementing,cross-model "
        f"verdict=block round=1 base={base} head={head}\n"
        f"REVIEW work=99 tier=2 reviewer=fresh model=claude-opus-5 independence=bundle,non-implementing,single-family "
        f"verdict=pass round=1 base={base} head={head}\n")
    kinds = {f["kind"] for f in tower.codex_findings(out, [{"path": str(out), "branch": "7-widget"}])}
    assert "codex-block-overridden" not in kinds  # work 99 has no active plan: history, not a finding


def test_ci_true_renders_no_manual_wording(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    for name in ("process-gates.yml", "owner-digest.yml", "process-kpis.yml"):
        assert "ci.github: manual" not in (out / ".github/workflows" / name).read_text(), name


# --- refute round 2 ------------------------------------------------------------------------

def test_a_foreign_or_uncommitted_review_line_finishes_nothing(review_repo):
    out, d, codex = review_repo(None)  # the run fails: no result
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    (j / "2026-10-14.md").write_text(f"REVIEW work=7 tier=2 reviewer=fresh model=gpt-6-sol "
                                     f"independence=bundle,non-implementing,cross-model verdict=pass round=1 "
                                     f"base={rec['binding']['base']} head={rec['binding']['head']}\n")
    assert d.handoff(out, "7-widget") == 3
    assert not [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]


def test_a_review_without_receipt_is_no_way_out(review_repo, capsys):
    block = {"verdict": "block", "findings": [{"sev": "major", "action": "fix", "kind": "implementation",
                                               "issue": "-", "class": "testable", "rule": "mutation",
                                               "at": "src/widget.py:3", "origin": "draft", "title": "wrong"}], "criteria": [], "refute": [],
             }
    out, d, codex = review_repo(block)
    rec = _run_review(out, d, codex)
    (Path(rec["evidence"]) / "terminal.json").unlink()
    assert d.handoff(out, "7-widget") == 3
    err = capsys.readouterr().err
    assert "receipts are unknown" in err and "codex unavailable" not in err
    assert not (d._records_dir(out) / "codex" / codex.UNAVAILABLE).exists()


def test_a_codex_finding_names_its_reviewer(review_repo):
    """#247: the handoff's findings carry `by=codex`, so a later count can tell them apart."""
    block = {"verdict": "block", "findings": [{"sev": "major", "action": "fix", "kind": "implementation",
                                               "issue": "-", "class": "testable", "rule": "mutation",
                                               "at": "src/widget.py:3", "origin": "draft", "title": "wrong"}],
             "criteria": ["AC-1: tests/test_widget.py::test_widget"], "refute": []}
    out, d, codex = review_repo(block)
    _run_review(out, d, codex)
    d.handoff(out, "7-widget")
    report = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    assert ("FINDING sev=major action=fix kind=implementation issue=- by=codex origin=draft class=testable "
            "rule=mutation at=src/widget.py:3 wrong") in report


def test_a_codex_finding_says_where_it_came_from(review_repo):
    """v2.81 (#360): 4 of 137 Codex blocker/major findings downstream carried `origin=`, against
    395 of 525 from other reviewers — the schema had no field for it. `-` is the honest
    answer when the reviewer cannot tell, and then no `origin=` is written (it stays optional
    in the grammar)."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    spec = codex._schema(plan_review=False, gate=False)["properties"]["findings"]["items"]
    assert "origin" in spec["required"] and spec["properties"]["origin"]["enum"] == ["draft", "fix", "late", "-"]
    found = [{"sev": "major", "action": "fix", "kind": "implementation", "issue": "-", "class": "testable",
              "rule": "-", "at": "src/widget.py:3", "origin": o, "title": f"t{o}"} for o in ("fix", "-")]
    block = {"verdict": "block", "findings": found, "criteria": [], "refute": []}
    assert codex._validated(block, rec) is not None
    rec = {**rec, "result_sha256": "x", "invocation": "codex exec", "issue": 7}
    text = codex._report_text(rec, block, work="7", plan_review=False, review_round=2)
    assert "origin=fix" in text and "origin=-" not in text, text


def test_the_implementer_flag_never_overrides_a_measured_model(review_repo):
    out, d, codex = review_repo(PASS, implementer="gpt-6-luna")
    _single_family_reason(out)  # v2.117 T8: a Tier 2 single-family pass names its reason
    d._report.write_report(out, "pushed", issue=7, note="", worker="7-widget", model=None)  # not measured
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget", implementer="claude-opus-5") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "single-family" in journal and "cross-model" not in journal


# --- code review round 2: a red test for every round-1 fix ---------------------------------

def test_the_families_are_read_at_the_base_not_the_reviewed_branch(review_repo):
    """F1: a branch that draws its own family lines does not make its review cross-model."""
    out, d, codex = review_repo(PASS, implementer="gpt-6-luna")
    policy = out / "docs/process/model-policy.json"
    data = json.loads(policy.read_text())
    data["review_evidence"]["families"] = [*data["review_evidence"]["families"], "gpt-6-luna"]
    policy.write_text(json.dumps(data))
    _git(out, "commit", "-qam", "chore: luna is its own family")
    base, head = _git(out, "merge-base", "main", "HEAD"), _git(out, "rev-parse", "HEAD")
    assert codex.independence(out, head, "gpt-6-sol", ["gpt-6-luna"]) == "cross-model"  # the branch's own lines
    assert codex.independence(out, base, "gpt-6-sol", ["gpt-6-luna"]) == "single-family"


def test_the_implementer_flag_is_refused_when_every_model_is_measured(review_repo, capsys):
    """F2: `--implementer` stands in only for what no report measured."""
    out, d, codex = review_repo(PASS, implementer="gpt-6-luna")
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget", implementer="claude-opus-5") == 3
    assert "measured every implementing model" in capsys.readouterr().err
    assert "REVIEW work=7" not in "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))


def test_a_codex_session_reads_every_anchor_and_the_local_policy(render, tmp_path):
    """F3: AGENTS.md and CLAUDE.md both bind a Codex session; so do the project's Codex values."""
    out = render(tmp_path / "r", {"project_name": "d"})
    _git(out, "init", "-q", "-b", "main")
    (out / "AGENTS.md").write_text("agents anchor marker\n")
    (out / "CLAUDE.md").write_text("claude anchor marker\n")
    (out / "docs/process/model-policy.codex.local.json").write_text(json.dumps({"stale_minutes": 30}))
    run = [sys.executable, str(out / "scripts/process/rehydrate.py"), "--codex"]
    text = json.loads(subprocess.run(run, cwd=out, capture_output=True, text=True, check=True).stdout)[
        "hookSpecificOutput"]["additionalContext"]
    assert "agents anchor marker" in text and "claude anchor marker" in text
    assert "## Source: docs/process/model-policy.codex.local.json" in text


def test_a_codex_trace_that_cannot_be_read_costs_a_finding_not_the_table(review_repo, monkeypatch):
    """F4: any error in the Codex traces is a finding; the tower table still renders."""
    out, d, codex = review_repo(PASS)
    tower = importlib.import_module("tower")

    def broken(*_a):
        raise RuntimeError("trace unreadable")

    monkeypatch.setattr(tower, "codex_findings", broken)
    table = tower.build(out)
    assert any(f["kind"] == "local-findings-error" and "trace unreadable" in f["because"] for f in table["findings"])


def test_only_a_tracked_plan_with_appended_records_rides_a_review(review_repo):
    """F5: an untracked plan or a plan whose text changed is content, not a record."""
    out, d, codex = review_repo(PASS)
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    committed = plan.read_text()
    plan.write_text(committed + "\nskipped ac-trace work=7: checked by hand\n")
    assert codex._records_appended(out, ".process-work/plans/2026-10-15-widget.md")
    plan.write_text(committed.replace("answer 42", "answer 43"))
    assert not codex._records_appended(out, ".process-work/plans/2026-10-15-widget.md")
    with pytest.raises(ValueError, match="clean worktree"):
        codex.binding(out, out / "no-bundle")
    plan.write_text(committed)
    (out / ".process-work/plans/2026-10-16-other.md").write_text(PLAN)
    assert not codex._records_appended(out, ".process-work/plans/2026-10-16-other.md")
    with pytest.raises(ValueError, match="clean worktree"):
        codex.binding(out, out / "no-bundle")


def test_a_refused_handoff_leaves_no_folder_it_made(review_repo):
    """F7: git status hides an empty folder; the handoff removes the ones it created."""
    unproven = {**PASS, "criteria": []}
    out, d, codex = review_repo(unproven)
    reviews = out / ".process-work/reviews"
    if reviews.exists():
        _git(out, "rm", "-rq", ".process-work/reviews")
        _git(out, "commit", "-qm", "chore: no reviews yet")
        _git(out, "push", "-q", "origin", "7-widget")
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 1
    assert not reviews.exists()


@pytest.mark.parametrize("title", ["a\rb", "a b", "a\x0bb", "a\nb"])
def test_a_finding_renders_as_one_report_line(review_repo, title):
    """F8: every line separator splitlines knows would forge a second report line."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    bad = {**PASS, "findings": [{"sev": "minor", "action": "accept", "kind": "implementation", "issue": "-",
                                 "title": title}]}
    assert codex._validated(bad, rec) is None
    assert codex._validated({**PASS, "criteria": [f"AC-1: {title}"]}, rec) is None


def test_a_readable_result_off_its_schema_at_handoff_is_refused(review_repo, monkeypatch, capsys):
    """F-R2-1: a completed run with readable output stays on the refusal path."""
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    monkeypatch.setattr(codex, "_validated", lambda *_a: None)
    assert d.handoff(out, "7-widget") == 3
    assert "does not match its schema" in capsys.readouterr().err
    assert not (d._records_dir(out) / "codex" / codex.UNAVAILABLE).exists()


def test_a_bad_codex_policy_names_its_own_file(mods):
    mod, out = mods
    d = mod("dispatch")
    (out / "docs/process/model-policy.codex.local.json").write_text(json.dumps({"stale_minutes": 0}))
    with pytest.raises(SystemExit, match="model-policy.codex.json"):
        d.load_policy(out, "codex")


def test_a_handoff_reads_the_families_at_the_base(review_repo):
    """F1 through the call site (delta review round 3): the branch under review adds its
    implementer as a family of its own; the attested review stays single-family."""
    refuted = {**PASS, "refute": ["survives: changed family rules cannot judge this same diff"]}
    out, d, codex = review_repo(refuted, implementer="gpt-6-luna")
    _single_family_reason(out)  # v2.117 T8: a Tier 2 single-family pass names its reason
    # This gate-code case needs a separate refute for its single-family verdict.
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=7 round=1: survives: the base policy still governs\n")
    policy = out / "docs/process/model-policy.json"
    data = json.loads(policy.read_text())
    data["review_evidence"]["families"] = [*data["review_evidence"]["families"], "gpt-6-luna"]
    policy.write_text(json.dumps(data))
    _git(out, "commit", "-qam", "chore: luna is its own family")
    _git(out, "push", "-q", "origin", "7-widget")
    rec = _run_review(out, d, codex)
    assert rec["gate_code"] is True
    assert d.handoff(out, "7-widget") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "single-family" in journal and "cross-model" not in journal


# --- v2.117 plan C: the handoff's announced commit and the reviewed head (#478) ------------

def test_a_planted_attest_commit_without_intent_is_refused(review_repo):
    """Round 2, finding 4: only a commit this handoff announced (`intent.json`, written
    before it commits) finishes a stopped handoff — a planted one never does."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    ev = Path(rec["evidence"])
    intent = json.loads((ev / codex.INTENT).read_text())
    assert intent["state"] == "committed" and intent["reviewed_head"] == rec["binding"]["head"]
    assert intent["attest_commit"] == _git(out, "rev-parse", "HEAD")
    (ev / codex.HANDOFF).unlink()
    (ev / codex.INTENT).unlink()  # as if the commit had come from elsewhere
    assert codex._committed_attest(out, rec, rec["work"], False) is None


def test_second_lens_starts_after_the_first_attest_commit_and_names_the_reviewed_head(review_repo):
    """The first lens's receipt names the head it reviewed; its attest commit moves HEAD, and
    a second lens started then binds that new head (evidence matches them by tree, plan D)."""
    out, d, codex = review_repo(PASS)
    first = _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    done = json.loads((Path(first["evidence"]) / codex.HANDOFF).read_text())
    assert done["reviewed_head"] == first["binding"]["head"] != done["attest_commit"]
    assert _git(out, "rev-parse", "HEAD^") == first["binding"]["head"]
    d.stop(out, "7-widget", force=True)
    second = _run_review(out, d, codex)
    assert second["binding"]["head"] == done["attest_commit"]


def test_a_routed_review_whose_provider_refuses_routes_on(review_repo, tmp_path):
    """#478: the route picked Codex, its catalog refused the model — one row is recorded and
    the route runs once more without Codex (here: the base harness, a fake session)."""
    out, d, codex = review_repo(PASS)
    _variant(out, fake_codex(tmp_path / "bin2", result=PASS, models=("gpt-other",)))
    fake = tmp_path / "session.sh"
    fake.write_text("#!/bin/sh\nsleep 30\n")
    fake.chmod(0o755)
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"command": f"{fake} {{model}} {{prompt}}"}))
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False) == 0
    rec = d._load_record(out, "7-widget")[1]
    try:
        assert rec["harness_source"] == "route" and "harness" not in rec
        rows = (d._records_dir(out) / "codex" / codex.UNAVAILABLE).read_text().splitlines()
        assert len(rows) == 1 and f"unavailable:codex#{json.loads(rows[0])['id']}" in rec["route"]["skips"]
        assert rec["route"]["skips"].count(f"unavailable:codex#{json.loads(rows[0])['id']}") == 1
    finally:
        d.stop(out, "7-widget", force=True)


def _journal(out):
    return "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))


@pytest.mark.parametrize("planted", [{"invocation": "someone-else"}, {}])
def test_cr1_a_planted_attested_receipt_is_refused(review_repo, planted):
    """CR1 Neon 1: a receipt the run never wrote — another invocation, or this one with no
    announced attest commit — is tampering, never a passed review."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    receipt = {"invocation": rec["invocation"], "state": "attested", "verdict": "pass", "pushed": True,
               "report": "(forged)", **planted}
    (Path(rec["evidence"]) / codex.HANDOFF).write_text(json.dumps(receipt))
    assert d.handoff(out, "7-widget") == 3
    assert "REVIEW work=7" not in _journal(out)
    assert not [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]


def test_cr1_the_first_handoff_needs_a_clean_worktree(review_repo):
    """CR1 Neon 2: a record appended to the plan before the first handoff (by the reviewer,
    or anyone) would ride the attest commit unasked; only a refusal opens that door."""
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    committed = plan.read_text()
    plan.write_text(committed + "\nskipped ac-trace work=7: the criterion is checked by hand\n")
    assert d.handoff(out, "7-widget") == 3
    assert "REVIEW work=7" not in _journal(out)
    plan.write_text(committed)
    assert d.handoff(out, "7-widget") == 0


def test_cr1_the_exit_receipt_names_head_and_files_and_a_moved_head_is_refused(review_repo):
    """CR1 Neon 2: the supervisor records HEAD and changed files at the reviewer's exit;
    a reviewer that committed or edited is never attested."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    path = Path(rec["evidence"]) / "terminal.json"
    row = json.loads(path.read_text())
    assert row["head_at_exit"] == rec["binding"]["head"] and row["dirty_at_exit"] == []
    path.write_text(json.dumps({**row, "head_at_exit": "0" * 40}))
    assert d.handoff(out, "7-widget") == 3
    assert "REVIEW work=7" not in _journal(out)


def _bwrap_works() -> bool:
    if not shutil.which("bwrap"):
        return False
    return subprocess.run(["bwrap", "--ro-bind", "/", "/", "--unshare-pid", "--", "true"],
                          capture_output=True).returncode == 0


@pytest.mark.skipif(not _bwrap_works(), reason="no usable bubblewrap on this host")
def test_cr1_an_agy_review_attests_through_the_handoff(review_repo, tmp_path, monkeypatch):
    """CR1 Neon 15: an agy review end to end — the shipped review command, the sandboxed
    supervisor, the envelope's `structured_output`, and the handoff attesting it as agy's."""
    out, d, codex = review_repo(PASS)
    agy = tmp_path / "agybin" / "agy"
    agy.parent.mkdir()
    envelope = json.dumps({"type": "result", "structured_output": PASS})
    agy.write_text(f"#!/bin/sh\nprintf '%s' '{envelope}'\n")
    agy.chmod(0o755)
    monkeypatch.setenv("PATH", f"{agy.parent}{os.pathsep}{os.environ['PATH']}")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="antigravity") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "completed")
    assert d.handoff(out, "7-widget") == 0
    journal = _journal(out)
    assert "REVIEW work=7" in journal and "reviewer=antigravity" in journal and "verdict=pass" in journal
    assert [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]


@pytest.mark.parametrize(("route", "fallback"), [
    ({"preferred": "antigravity", "chosen": "base", "skips": [], "reason": "first"}, False),
    ({"preferred": "codex", "chosen": "codex", "skips": [], "reason": "first"}, False),
    ({"preferred": "antigravity", "chosen": "codex", "skips": ["unavailable:antigravity#ab"],
      "reason": "first"}, True),
    ({"preferred": None, "chosen": "codex", "skips": [], "reason": "steward"}, True),
])
def test_cr2_only_a_real_fallback_is_named_fallback(review_repo, route, fallback):
    """CR2 N2: a first choice that is the base harness (an agy-only render) is no fallback."""
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    d._write_record(out, "7-widget", {**d._load_record(out, "7-widget")[1], "route": route})
    assert d.handoff(out, "7-widget") == 0
    note = [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"][-1]["note"]
    assert ("route: fallback" in note) is fallback, note


# --- v2.119 U (#498): the usability block rides in `criteria` -----------------------------

def test_review_prompt_names_ux_lines_in_criteria(mods, tmp_path):
    load, _out = mods
    codex = load("_dispatch_codex")
    schema = tmp_path / "schema.json"
    schema.write_text("{}")
    text = codex.review_prompt({"schema": str(schema), "binding": {"bundle": "b.md"}})
    assert "`UX`/`SCREEN`/`DELTA`/`Usability` lines, put them in `criteria` after the AC lines" in text
    # v2.133 Q7: the first-round order is a trusted instruction, not bundle evidence
    assert ("Follow the review route; check its tier first and stop on mismatch. Then effects and "
            "counterexamples. Name every blocker.") in text
    schema.write_text(json.dumps({"x-plan-review": True}))
    plan_text = codex.review_prompt({"schema": str(schema), "binding": {"bundle": "b.md"}})
    assert "`UX`/`SCREEN`" not in plan_text
    # v2.133 Q7: the supervised plan review names its route, as the ordinary plan prompt does
    assert 'docs/process/refute.md ("Refuting a plan")' in plan_text
    assert "Refuting a plan" not in text


def test_criteria_ux_lines_rendered_verbatim(mods):
    load, _out = mods
    codex = load("_dispatch_codex")
    rec = {"binding": {"base": "b", "head": "h", "diff_sha256": "x"}, "branch": "7-w", "model": "m",
           "invocation": "i", "result_sha256": "r", "issue": 7}
    block = ["AC-1: tests/test_widget.py::test_widget", "UX volume: issue — names cut at forty characters",
             "SCREEN list-375-light @abcdef1: the whole list, search on top",
             "DELTA list-375-light @abcdef1: the column is wider", "Usability: limited — names cut"]
    result = {"verdict": "block", "findings": [], "criteria": block, "refute": []}
    text = codex._report_text(rec, result, work="7", plan_review=False, review_round=2)
    assert all(f"\n{line}\n" in text for line in block), text
    assert "round: 2" in text.split("\n\n", 1)[0]


def test_prepare_review_passes_work_and_plan(review_repo, tmp_path):
    out, _d, codex = review_repo(PASS)
    review = codex.prepare_review(out, tmp_path / "reviews", tier=2, plan_review=False, plan_paths=[], work="7")
    assert review["work"] == "7"
    assert review["plan"] == ".process-work/plans/2026-10-15-widget.md"
    assert "This review is for work `7`" in Path(review["binding"]["bundle"]).read_text()
    prompt = codex.review_prompt(review)
    assert "criterion of the plan `.process-work/plans/2026-10-15-widget.md` (work `7`) only" in prompt
    plan_review = codex.prepare_review(out, tmp_path / "reviews", tier=2, plan_review=True,
                                       plan_paths=[review["plan"]], work="7")
    assert "This review is for work" not in Path(plan_review["binding"]["bundle"]).read_text()


def test_prepare_review_cleans_dir_on_binding_failure(review_repo, tmp_path, monkeypatch):
    out, _d, codex = review_repo(PASS)
    parent = tmp_path / "reviews"

    def bad_binding(_cwd, bundle):
        assert bundle.is_file()
        raise ValueError("fixture binding failure")

    monkeypatch.setattr(codex, "binding", bad_binding)
    with pytest.raises(ValueError, match="fixture binding failure"):
        codex.prepare_review(out, parent, tier=2, plan_review=False, plan_paths=[])
    assert list(parent.iterdir()) == []


@pytest.mark.parametrize("work", ["", "-h", "--skip-preflight"])
def test_prepare_review_rejects_invalid_work_before_subprocess(review_repo, tmp_path, monkeypatch, work):
    out, _d, codex = review_repo(PASS)
    parent = tmp_path / "reviews"
    monkeypatch.setattr(codex.subprocess, "run", lambda *_, **_kw: pytest.fail("bundle runner called"))
    with pytest.raises(ValueError, match="work must be a non-empty ID"):
        codex.prepare_review(out, parent, tier=2, plan_review=False, plan_paths=[], work=work)
    assert not parent.exists()


@pytest.mark.parametrize("moved", [False, True])
def test_review_work_once_before_bundle(review_repo, tmp_path, monkeypatch, capsys, moved):
    out, d, codex = review_repo(PASS)
    calls = []
    head = _git(out, "rev-parse", "HEAD").strip()
    directory = tmp_path / "review"
    directory.mkdir()
    schema = directory / "schema.json"
    rec = {"schema": str(schema), "result": str(directory / "result.json"), "plan_paths": [],
           "binding": {"head": "f" * 40 if moved else head}}

    def review_work(*args):
        calls.append("review_work")
        return "widget"

    def prepare(*args, **kwargs):
        calls.append("prepare_review")
        assert kwargs.get("work") == "widget"
        return rec

    def launch(*args, **kwargs):
        calls.append("launch")
        assert args[4]["work"] == "widget"
        raise ValueError("fixture launch intercepted")

    monkeypatch.setattr(d, "review_work", review_work)
    monkeypatch.setattr(codex, "prepare_review", prepare)
    monkeypatch.setattr(codex, "review_prompt", lambda _: "prompt")
    monkeypatch.setattr(codex, "launch", launch)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness="codex") == 3
    assert calls == ["review_work", "prepare_review"] + ([] if moved else ["launch"])
    assert not directory.exists()
    assert ("worktree moved" in capsys.readouterr().err) == moved


def test_supervised_shared_issue_keeps_grouped_bundle(review_repo):
    out, d, codex = review_repo(PASS)
    sibling = out / ".process-work/plans/2026-10-16-beta.md"
    sibling.write_text(PLAN)
    for name in ("widget", "beta"):
        screens = out / ".process-work/reviews" / name
        screens.mkdir(parents=True)
        (screens / f"after-{name}-375-light.png").write_bytes(name.encode())
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: carry both works")
    _git(out, "push", "-q", "origin", "7-widget")
    rec = _run_review(out, d, codex)
    body = Path(rec["binding"]["bundle"]).read_text()
    assert rec["work"] == "7"
    assert "--work <full stem>" in body and "This review is for work" not in body
    assert "SCREEN widget-375-light" in body and "SCREEN beta-375-light" in body


def test_two_works_get_two_bundles(review_repo, tmp_path):
    out, _d, codex = review_repo(PASS)
    (out / ".process-work/plans/2026-10-16-beta.md").write_text(PLAN.replace("#7", "#8"))
    for name in ("widget", "beta"):
        screens = out / ".process-work/reviews" / name
        screens.mkdir(parents=True)
        (screens / f"after-{name}-375-light.png").write_bytes(name.encode())
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: carry two independent works")
    states = []
    for work, own, other in (("7", "widget", "beta"), ("8", "beta", "widget")):
        rec = codex.prepare_review(out, tmp_path / "reviews", tier=2, plan_review=False, plan_paths=[], work=work)
        body = Path(rec["binding"]["bundle"]).read_text()
        assert f"SCREEN {own}-375-light" in body and f"SCREEN {other}-375-light" not in body
        states.append(rec["binding"]["bundle_sha256"])
    assert states[0] != states[1]


def test_handoff_ac_lines_of_selected_plan(review_repo):
    out, d, codex = review_repo(PASS)
    beta = PLAN.replace("#7", "#8").replace(
        "\n\n## Acceptance → tests",
        "\n- AC-2: When called, beta shall do something distinct.\n\n## Acceptance → tests",
    )
    (out / ".process-work/plans/2026-10-16-beta.md").write_text(
        beta + "AC-2: tests/test_beta.py::test_beta\n")
    (out / "tests/test_beta.py").write_text("def test_beta():\n    assert True\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: carry another plan with its own AC-1")
    _git(out, "push", "-q", "origin", "7-widget")
    assert _run_review(out, d, codex)["plan"].endswith("-widget.md")
    assert d.handoff(out, "7-widget") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "REVIEW work=7 tier=2" in journal and "verdict=pass" in journal


@pytest.mark.parametrize("implementer", ["gpt", "gpt-6-luna"])
def test_handoff_unchanged_with_start_rows(review_repo, implementer):
    """AC-12: the route record and the real attested handoff keep their existing evidence."""
    from datetime import datetime, timedelta, timezone
    from _helpers import load_script

    now = datetime.now(timezone.utc)
    out, d, codex = review_repo(PASS, implementer=implementer)
    _single_family_reason(out)
    rec = _run_review(out, d, codex)
    obs = load_script(out / "scripts/process/observe_events.py")
    rows, _ = obs.read(out, now - timedelta(days=1), now + timedelta(days=1))
    starts = [row for row in rows if row["kind"] == "review.start"]
    assert len(starts) == 1
    assert starts[0]["harness"] == "codex" and starts[0]["reviewer_proof"] == "argv"
    assert starts[0]["head"] == rec["binding"]["head"] and starts[0]["base"] == rec["binding"]["base"]
    assert rec["route"] == {"preferred": None, "chosen": "codex", "reason": "steward",
                            "author_models": [], "skips": []}
    assert d.handoff(out, "7-widget") == 0
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    assert "single-family" in journal and "cross-model" not in journal
    assert _git(out, "status", "--porcelain") == ""


def test_supervisor_does_not_count_a_review_when_worker_never_started(review_repo, monkeypatch):
    """AC-9, AC-10: the supervisor's PID is insufficient when its worker exec fails."""
    from datetime import datetime, timedelta, timezone
    from _helpers import load_script

    now = datetime.now(timezone.utc)
    out, d, codex = review_repo(PASS)
    activate = codex.activate

    def remove_worker_before_activation(rec):
        evidence = Path(rec["evidence"])
        executable = json.loads((evidence / "launch.json").read_text())["argv"][0]
        Path(executable).unlink()
        activate(rec)

    monkeypatch.setattr(codex, "activate", remove_worker_before_activation)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")
    assert not (Path(rec["evidence"]) / "started.json").exists()
    obs = load_script(out / "scripts/process/observe_events.py")
    rows, _ = obs.read(out, now - timedelta(days=1), now + timedelta(days=1))
    assert not [row for row in rows if row["kind"] == "review.start"]


def test_review_start_authors_match_the_active_plan(review_repo):
    """AC-10: include the bound plan's qualified alias and exclude an archived sibling."""
    from datetime import datetime, timedelta, timezone
    from _helpers import load_script

    now = datetime.now(timezone.utc)
    out, d, codex = review_repo(PASS)
    active = out / ".process-work/plans/2026-10-15-widget.md"
    active.write_text(active.read_text() + "\nissue: example/component#18\n")
    archived = active.parent / "archive/old-widget.md"
    archived.parent.mkdir(parents=True, exist_ok=True)
    archived.write_text("# Old widget\n\nissue: #7\nissue: #8\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "test: add distinct plan aliases")
    _git(out, "push", "-q", "origin", "7-widget")
    d._report.write_report(out, "pushed", issue=8, note="", worker="7-widget", model="gpt-6-sol")
    d._report.write_report(out, "pushed", issue=18, note="", worker="7-widget",
                           model=d._report.UNMEASURED)
    _run_review(out, d, codex)
    obs = load_script(out / "scripts/process/observe_events.py")
    rows, _ = obs.read(out, now - timedelta(days=1), now + timedelta(days=1))
    row, = [r for r in rows if r["kind"] == "review.start"]
    assert row["author_models"] == ["claude-opus-5"]
    assert row["authors_unmeasured"] == 1 and row["relation"] == "unknown"


def test_review_observation_cannot_delay_the_supervisor_deadline(review_repo, tmp_path, monkeypatch):
    """AC-9, AC-12: telemetry may wait for I/O while the supervisor interrupts the worker."""
    from threading import Event

    out, d, codex = review_repo(PASS)
    evidence = tmp_path / "deadline-evidence"
    evidence.mkdir()
    config = {"cwd": str(out), "argv": [sys.executable, "-c", "import time; time.sleep(60)"],
              "deadline_s": 1, "review_start_path": "flag",
              "record": {"invocation": "deadline", "phase": "review", "harness": "codex"}}
    codex.atomic_json(evidence / "launch.json", config)
    (evidence / "go").touch()
    terminal_written, capture_started = Event(), Event()
    recorded = []
    atomic_json = codex.atomic_json

    def observe(*_a, **_kw):
        capture_started.set()
        recorded.append(terminal_written.wait(10))

    def write(path, row):
        atomic_json(path, row)
        if path.name == "terminal.json":
            terminal_written.set()

    monkeypatch.setattr(d, "_record_review_start", observe)
    monkeypatch.setattr(codex, "atomic_json", write)
    monkeypatch.setattr(codex.signal, "signal", lambda *_a: None)
    assert codex.supervise(evidence) == 0
    assert (evidence / "started.json").is_file() and capture_started.is_set()
    assert json.loads((evidence / "terminal.json").read_text())["outcome"] == "interrupted"
    assert recorded == [True]


@pytest.mark.parametrize(("plan_review", "case"), [
    (False, "success"), (True, "success"), (False, "agy"), (False, "rejected"),
    (True, "block"), (False, "unknown-author"), (False, "new-session"),
    (False, "stopped"), (False, "moved"), (False, "changed-output"),
    (False, "stop-during-push"),
])
def test_f_explicit_fallback(review_repo, tmp_path, monkeypatch, capsys, plan_review, case):
    """F-R2-2/3/5: the latest invocation, range, author and push fence the explicit escape."""
    agy = case == "agy"
    success = case in ("success", "agy")
    failed_harness = "antigravity" if agy else "codex"
    out, d, codex = review_repo(None, implementer=None if case == "unknown-author" else "claude-opus-5",
                                shape="claude+antigravity" if agy else "claude", telemetry=not agy)
    bin_dir = tmp_path / "bin"
    (bin_dir / "git").symlink_to(shutil.which("git"))
    if agy:
        cli = bin_dir / "agy"
        cli.write_text(f"#!{sys.executable}\nraise SystemExit(7)\n")
        cli.chmod(0o755)
        sandbox = bin_dir / "bwrap"
        sandbox.write_text(f"#!{sys.executable}\nimport os, sys\n"
                           "argv = sys.argv[sys.argv.index('--') + 1:]\nos.execv(argv[0], argv)\n")
        sandbox.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    if plan_review and case != "unknown-author":
        d._report.write_report(out, "planned", issue=7, note="", worker="7-widget", model="claude-opus-5")
    head = _git(out, "rev-parse", "HEAD")
    if case == "block":
        journal = out / ".process-work/journal/fallback.md"
        journal.parent.mkdir(parents=True, exist_ok=True)
        suffix = "-plan" if plan_review else ""
        journal.write_text(f"REVIEW work=7{suffix} tier=2 base={head} head={head} reviewer=codex verdict=block "
                           "independence=cross-model round=1 model=gpt-6-sol\n")
        _git(out, "add", str(journal))
        _git(out, "commit", "-qm", "test: standing block above reviewed head")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness=failed_harness, plan_review=plan_review) == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")
    assert d.handoff(out, "7-widget") == 3
    assert _git(out, "rev-parse", "HEAD") == rec["binding"]["head"]
    assert codex.unavailable_ids(d._records_dir(out), failed_harness)
    cli = bin_dir / "claude"
    cli.write_text(f"#!{sys.executable}\n")
    cli.chmod(0o755)
    (out / ".git/info/exclude").write_text(d.LOCAL_POLICY + "\n")
    (out / d.LOCAL_POLICY).write_text(json.dumps({"command": f"{cli} --model {{model}} {{prompt}}",
                                                  "runner": "detached", "nice": 0}))
    if case == "new-session":
        d._write_record(out, "7-widget", {**rec, "invocation": "newer"})
    if case == "stopped":
        assert d.stop(out, "7-widget", force=True) == 0
    if case == "moved":
        _git(out, "commit", "--allow-empty", "-qm", "test: newer head")
    if case == "changed-output":
        Path(rec["result"]).write_text('{"verdict":"block"}')
    if case == "rejected":
        hook = tmp_path / "origin.git/hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    if case == "stop-during-push":
        original_git = d._git

        def stop_during_push(root, *args):
            if args[0] == "push":
                stopped = subprocess.run(
                    [sys.executable, d.__file__, "--root", str(out), "stop", "7-widget", "--force"],
                    timeout=5, capture_output=True, text=True, check=False,
                )
                assert stopped.returncode == 0, stopped.stderr
            return original_git(root, *args)

        monkeypatch.setattr(d, "_git", stop_during_push)
    before = _git(out, "rev-parse", "HEAD")
    extra = ["--plan-review"] if plan_review else []
    tower = importlib.import_module("tower")
    offers = [r for r in tower.codex_findings(out, []) if r["kind"] == "review-fallback-available"]
    assert len(offers) == (0 if case in ("block", "new-session", "stopped", "moved", "changed-output") else 1)
    if offers:
        assert failed_harness in offers[0]["what"] and "without a readable result" in offers[0]["what"]
    assert d.main(["--root", str(out), "fallback", "--work", "7", *extra]) == (0 if success else 3)
    remote = _git(out, "ls-remote", "origin", "refs/heads/7-widget").split()[0]
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    if success:
        result = d._load_record(out, "7-widget")[1]
        assert result["harness_source"] == "family-fallback" and result["plan_review"] == plan_review
        assert result["start_head"] == remote == _git(out, "rev-parse", "HEAD")
        key = "7-plan" if plan_review else "7"
        assert f"skipped cross-model work={key}: {failed_harness} unavailable " in plan.read_text()
        evidence = importlib.import_module("attest_evidence")
        assert "cross-model" in evidence._bound_skips(plan.read_text(), {key})
        assert "cross-model" not in evidence._bound_skips(plan.read_text(), {"7" if plan_review else "7-plan"})
        observations = list((out / ".git").glob("observations-*.jsonl"))
        fallback_rows = [json.loads(line) for path in observations for line in path.read_text().splitlines()
                         if json.loads(line)["kind"] == "review.fallback"]
        if agy:
            assert fallback_rows == []
        else:
            assert len(fallback_rows) == 1 and fallback_rows[0]["row"] == result["fallback_row"]
        assert _git(out, "diff-tree", "--no-commit-id", "--name-only", "-r", remote) == str(plan.relative_to(out))
    else:
        if case != "stop-during-push":
            assert before == _git(out, "rev-parse", "HEAD")
        if case == "rejected":
            assert remote == before
            assert "skipped cross-model work=7:" not in plan.read_text()
            assert [r for r in tower.codex_findings(out, [])
                    if r["kind"] == "review-fallback-available"] == offers
        expected = {"rejected": "push rejected", "block": "review block", "unknown-author": "pushed reports",
                    "new-session": "no qualifying", "stopped": "one current", "moved": "stale",
                    "changed-output": "readable output", "stop-during-push": "stopped"}
        assert expected[case] in capsys.readouterr().err
        latest = d._load_record(out, "7-widget")
        assert latest is None or latest[1]["harness_source"] != "family-fallback"
        if case == "stop-during-push":
            assert latest is None
            assert _git(out, "rev-parse", "HEAD") == remote
        if case == "rejected":
            hook.unlink()
            assert d.main(["--root", str(out), "fallback", "--work", "7"]) == 0
            assert d._load_record(out, "7-widget")[1]["harness_source"] == "family-fallback"


@pytest.mark.parametrize("result", [{"verdict": "block"}, {"findings": ["partial"]}, {"verdict": "pass"}])
def test_f_readable_attempt_is_never_unavailability(review_repo, result):
    """F-R2-1: an off-schema first attempt can leave evidence before the retry."""
    out, d, codex = review_repo(None)
    binary = Path(json.loads((out / d.CODEX_POLICY).read_text())["phases"]["review"]["command"].split()[0])
    count = binary.parent / "attempt"
    source = binary.read_text()
    binary.write_text(source.replace("    print('reviewer stdout', flush=True)", f"""
    p = pathlib.Path({str(count)!r})
    if not p.exists():
        p.touch()
        pathlib.Path(sys.argv[sys.argv.index('-o') + 1]).write_text({json.dumps(result)!r})
    else:
        raise SystemExit(7)
"""))
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")
    assert d.handoff(out, "7-widget") == 3
    assert not (d._records_dir(out) / "codex" / codex.UNAVAILABLE).exists()


@pytest.mark.parametrize("outcome", ["interrupted", "unknown"])
def test_f_stop_or_unknown_is_never_unavailability(review_repo, outcome):
    out, d, codex = review_repo(None)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")
    path = Path(rec["evidence"]) / "terminal.json"
    if outcome == "unknown":
        path.unlink()
    else:
        receipt = json.loads(path.read_text())
        path.write_text(json.dumps({**receipt, "outcome": outcome}))
    assert d.handoff(out, "7-widget") == 3
    assert not (d._records_dir(out) / "codex" / codex.UNAVAILABLE).exists()


def test_f_agy_unwrapped_readable_result_vetoes_unavailability(mods, tmp_path):
    mod, _ = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps(codex._schema(plan_review=False, gate=False)))
    argv = [sys.executable, "-c", """print('{"verdict":"block"}'); raise SystemExit(7)"""]
    rec = codex.launch(tmp_path / "ev", argv, tmp_path, os.environ.copy(),
                       {"phase": "review", "harness": "antigravity", "model": "m",
                        "schema": str(schema), "result": str(tmp_path / "result.json")}, deadline_s=60)
    codex.activate(rec)
    _wait(codex, d, rec, "failed")
    assert codex.terminal(rec)["readable_envelope"] is True


def _without_codex(out, d, tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    (bin_dir / "git").symlink_to(shutil.which("git"))
    (bin_dir / "codex").unlink()
    claude = bin_dir / "claude"
    claude.write_text(f"#!{sys.executable}\n")
    claude.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    (out / ".git/info/exclude").write_text(f"{d.LOCAL_POLICY}\n{d.CODEX_LOCAL_POLICY}\n")
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"phases": {"review": {
        "command": "codex exec --model {model} --sandbox read-only {prompt}",
    }}}))
    (out / d.LOCAL_POLICY).write_text(json.dumps({
        "command": f"{claude} --model {{model}} {{prompt}}", "runner": "detached", "nice": 0,
    }))


@pytest.mark.parametrize(("tier", "rc"), [(1, 0), (2, 3)])
def test_f_r1_missing_codex_only_refuses_when_cross_model_is_required(
    review_repo, tmp_path, monkeypatch, tier, rc,
):
    """AC-1/11: a missing command restores the legacy base route below the floor."""
    out, d, codex = review_repo(None, tier=tier)
    _without_codex(out, d, tmp_path, monkeypatch)
    assert d.start(out, issue=7, phase="review", tier=tier, branch="7-widget", title=None,
                   dry_run=False) == rc
    rec = d._load_record(out, "7-widget")[1]
    rows = codex.unavailable_rows(d._records_dir(out))
    if tier == 1:
        assert rec["route"]["reason"] == "none-other"
        assert "absent:codex" in rec["route"]["skips"]
        assert rec["model"].startswith("claude") and rec["pid"]
        assert not rows
    else:
        assert rec["launch_refusal"]
        assert [row["cause"] for row in rows] == ["missing"]


def test_f_r1_missing_codex_keeps_an_unhanded_block(review_repo, tmp_path, monkeypatch, capsys):
    """AC-3/6: a refusal cannot erase the current supervised veto."""
    out, d, codex = review_repo({
        **PASS, "verdict": "block", "criteria": [],
        "findings": [{"sev": "major", "action": "fix", "kind": "implementation", "issue": "-",
                      "class": "testable", "rule": "mutation", "at": "widget.py:1",
                      "origin": "draft", "title": "wrong"}],
    })
    rec = _run_review(out, d, codex)
    slot = d._record_path(out, "7-widget")
    original = slot.read_bytes()
    _without_codex(out, d, tmp_path, monkeypatch)
    head = _git(out, "rev-parse", "HEAD")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False) == 3
    assert "dispatch.py fallback --work" not in capsys.readouterr().err
    assert not [r for r in importlib.import_module("tower").codex_findings(out, [])
                if r["kind"] == "review-fallback-available"]
    assert d.main(["--root", str(out), "fallback", "--work", "7"]) != 0
    assert slot.read_bytes() == original
    assert json.loads(Path(rec["result"]).read_text())["verdict"] == "block"
    assert _git(out, "rev-parse", "HEAD") == head


def test_f_r1_handoff_writes_an_audit_row_when_the_round_cannot_bind(review_repo, monkeypatch, capsys):
    """AC-2: a binding failure keeps the manual audit trail."""
    out, d, codex = review_repo(None)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None,
                   dry_run=False, harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")

    def unreadable_round(*_args):
        raise ValueError("the reviewed round cannot be read")

    monkeypatch.setattr(d, "_fallback_round", unreadable_round)
    assert d.handoff(out, "7-widget") == 3
    row, = codex.unavailable_rows(d._records_dir(out))
    assert row["cause"] is None and row["head"] == rec["binding"]["head"]
    err = capsys.readouterr().err
    assert row["id"] in err and "dispatch.py fallback --work" not in err


# --- the return cut (owner 2026-12-16): a MAJOR-only block takes the next normal round ---

def _finding(sev: str, title: str = "wrong") -> dict:
    return {"sev": sev, "action": "fix", "kind": "implementation", "issue": "-", "class": "testable",
            "rule": "-", "at": "widget.py:1", "origin": "draft", "title": f"{title} ({sev})"}


def _answer(verdict: str, *sevs: str, criteria=None) -> dict:
    return {"verdict": verdict, "findings": [_finding(s) for s in sevs],
            "criteria": ["AC-1: tests/test_widget.py::test_widget"] if criteria is None else criteria,
            "refute": []}


MAJOR_ONLY = _answer("block", "major", "minor")
# what a removed return would have asked for: a PASS keeping the major as a residual
B_PASS = {**_answer("pass"), "findings": [{**_finding("major", "M1 wrong"), "action": "accept"}]}


def _sequence(out, d, answers) -> Path:
    """The fake `codex exec` answers the n-th call with `answers[n]` (a dict is written as
    the result, a str as raw bytes, None writes nothing, `{"__sleep__": s}` hangs) and logs
    every prompt it was given, one JSON line per launch."""
    binary = Path(json.loads((out / d.CODEX_POLICY).read_text())["phases"]["review"]["command"].split()[0])
    calls = binary.parent / "calls.jsonl"
    source = binary.read_text()
    binary.write_text(source.replace("    print('reviewer stdout', flush=True)", f"""
    calls = pathlib.Path({str(calls)!r})
    n = len(calls.read_text().splitlines()) if calls.exists() else 0
    with calls.open('a') as fh:
        fh.write(json.dumps(sys.argv[-1]) + '\\n')
    answers = json.loads({json.dumps(json.dumps(answers))})
    a = answers[min(n, len(answers) - 1)]
    target = pathlib.Path(sys.argv[sys.argv.index('-o') + 1])
    if isinstance(a, dict) and '__write__' in a:
        target.write_text(json.dumps(a['__write__']))
        if a['__then__'] == 'sleep':
            time.sleep(60)
        raise SystemExit(a['__then__'])
    if isinstance(a, dict) and '__sleep__' in a:
        time.sleep(a['__sleep__'])
    elif isinstance(a, dict):
        target.write_text(json.dumps(a))
    elif isinstance(a, str):
        target.write_text(a)
    print('reviewer stdout', flush=True)
"""))
    return calls


def _prompts(calls: Path) -> list[str]:
    return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []


def _attested(out) -> str:
    return "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))


def _b_run(review_repo, answers, **kw):
    out, d, codex = review_repo(None, **kw)
    calls = _sequence(out, d, answers)
    rec = _run_review(out, d, codex)
    return out, d, codex, rec, calls


def test_return_cut_the_schema_has_no_stop(mods):
    load, _out = mods
    schema = load("_dispatch_codex")._schema(plan_review=False, gate=False)
    assert "stop" not in schema["properties"] and "stop" not in schema["required"]


def test_return_cut_a_major_only_block_is_attested_after_its_own_calls(review_repo):
    """The return cut: the schema retry inside the one turn, then the MAJOR-only block is
    attested as answered — no further call, no saved answers, the receipt binds to it."""
    out, d, codex, rec, calls = _b_run(review_repo, ["not json", MAJOR_ONLY, B_PASS, B_PASS])
    prompts = _prompts(calls)
    assert len(prompts) == 2 and prompts[0] == prompts[1], "two first-turn attempts, no return"
    row = codex.terminal(rec)
    assert row["outcome"] == "completed" and "answers" not in row
    assert row["result_sha256"] == codex.digest(Path(rec["result"]))
    assert not hasattr(codex, "returnable") and not hasattr(codex, "return_prompt")
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out) and "verdict=pass" not in _attested(out)


@pytest.mark.parametrize("first", [_answer("block", "major"), _answer("block", "minor", "nit"),
                                   _answer("block", "blocker", "major")],
                         ids=["major-only", "minor-only", "with-a-blocker"])
def test_return_cut_a_block_stands_after_one_call(review_repo, first):
    """A MAJOR-only, MINOR-only or BLOCKER block stands as answered after one call; a bare
    PASS behind it is never asked for."""
    out, d, codex, rec, calls = _b_run(review_repo, [first, _answer("pass")])
    assert len(_prompts(calls)) == 1
    assert "answers" not in codex.terminal(rec)
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out) and "verdict=pass" not in _attested(out)


@pytest.mark.parametrize("line", ["Usability: usable", "Usability: not usable — the list cuts every name",
                                  "Usability: limited — the names are cut at forty characters"],
                         ids=["reasonless-usable", "not-usable", "limited"])
def test_a_first_answer_usability_veto_rides_its_block(review_repo, line):
    """The D9 veto reader on the answer — a reasonless `Usability: usable` counts as a veto,
    as it does today; the block stands with the line in its report."""
    first = _answer("block", "major", criteria=["AC-1: tests/test_widget.py::test_widget", line])
    out, d, codex, rec, calls = _b_run(review_repo, [first, _answer("pass")])
    assert len(_prompts(calls)) == 1
    assert codex.answer_vetoes(first)
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out)
    report = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    assert f"\n{line}\n" in report


def test_return_cut_a_previous_release_invocation_validates_against_its_stored_schema(review_repo, monkeypatch):
    """An invocation launched with the previous release's schema (no `x-refute`) is validated
    against that stored schema and hands off unchanged; this release's schema refuses an
    answer that still carries the cut `stop` field."""
    out, d, codex = review_repo(None)
    real = codex._schema

    def old(**kw):
        s = real(**kw)
        s.pop("x-refute")
        return s

    monkeypatch.setattr(codex, "_schema", old)
    calls = _sequence(out, d, [MAJOR_ONLY, B_PASS])
    rec = _run_review(out, d, codex)
    assert len(_prompts(calls)) == 1
    assert "answers" not in codex.terminal(rec) and not codex.current(json.loads(Path(rec["schema"]).read_text()))
    assert codex._validated(MAJOR_ONLY, rec) == MAJOR_ONLY
    assert codex._validated({**MAJOR_ONLY, "stop": "none"}, rec) is None
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out)


def _fake_agy(where: Path, answers) -> Path:
    """An `agy` that answers the n-th launch of this run with `answers[n]` in its JSON
    envelope. Inside the read-only sandbox it counts earlier launches in its own stderr
    log (the supervisor's, readable), where it also logs each prompt."""
    where.mkdir(parents=True, exist_ok=True)
    agy = where / "agy"
    agy.write_text(f"#!{sys.executable}\n" + f"""import json, os, sys
answers = json.loads({json.dumps(json.dumps(answers))})
log = os.readlink('/proc/self/fd/2')
try:
    n = sum(1 for ln in open(log) if ln.startswith('AGY-CALL '))
except OSError:
    n = 0
prompt = sys.argv[sys.argv.index('-p') + 1]
print('AGY-CALL ' + json.dumps(prompt), file=sys.stderr, flush=True)
a = answers[min(n, len(answers) - 1)]
print(json.dumps({{"type": "result", "structured_output": a}} if isinstance(a, dict) else a), flush=True)
""")
    agy.chmod(0o755)
    return agy


@pytest.mark.skipif(not _bwrap_works(), reason="no usable bubblewrap on this host")
def test_return_cut_agy_unusable_first_attempt_then_a_major_only_block_is_attested(
        review_repo, tmp_path, monkeypatch):
    """The return cut through the sandboxed agy launch: the schema retry, then the block."""
    out, d, codex = review_repo(None)
    agy = _fake_agy(tmp_path / "agybin", ["not json", MAJOR_ONLY, B_PASS, B_PASS])
    monkeypatch.setenv("PATH", f"{agy.parent}{os.pathsep}{os.environ['PATH']}")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="antigravity") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "completed")
    prompts = [json.loads(ln[len("AGY-CALL "):]) for ln in
               (Path(rec["evidence"]) / "stderr.log").read_text().splitlines() if ln.startswith("AGY-CALL ")]
    assert len(prompts) == 2 and prompts[0] == prompts[1]
    assert "answers" not in codex.terminal(rec)
    assert d.handoff(out, "7-widget") == 0
    journal = _journal(out)
    assert "reviewer=antigravity" in journal and "verdict=block" in journal


def test_a_first_answer_veto_with_live_acceptance_active_rides_its_block(review_repo):
    """With `ui_live_acceptance` on: a reasonless `Usability: usable` line is a veto — the
    block keeps the line in its attested report."""
    out, d, codex = review_repo(None)
    cfg = out / "docs/process/testing.local.json"
    local = json.loads(cfg.read_text()) if cfg.exists() else {}
    cfg.write_text(json.dumps({**local, "ui_live_acceptance": True}))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "live acceptance on")
    _git(out, "push", "-q", "origin", "7-widget")
    assert importlib.import_module("ui_evidence").live_acceptance_on(out, "HEAD")
    first = _answer("block", "major", criteria=["AC-1: tests/test_widget.py::test_widget", "Usability: usable"])
    refuted = ["survives: the config change cannot pass the gate"]  # where the diff is gate code
    calls = _sequence(out, d, [{**first, "refute": refuted}, {**_answer("pass"), "refute": refuted}])
    rec = _run_review(out, d, codex)
    assert len(_prompts(calls)) == 1 and "answers" not in codex.terminal(rec)
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out)
    report = next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()
    assert "\nUsability: usable\n" in report


# --- the guarded review push (#556 plan, §2-3) ------------------------------------------

def _guard(out):
    return importlib.import_module("publish_guard")


class _Starts(list):
    """The review pushes started in-process, with each call's keyword arguments in `kw`."""
    kw: list


def _count_pushes(monkeypatch, guard) -> list:
    starts = _Starts()
    starts.kw = []
    real = guard.spawn_push

    def counted(*a, **k):
        starts.append(a)
        starts.kw.append(k)
        return real(*a, **k)

    monkeypatch.setattr(guard, "spawn_push", counted)
    return starts


def _remote(out):
    line = _git(out, "ls-remote", "origin", "refs/heads/7-widget")
    return line.split()[0] if line else ""


def _last_row(d, out):
    return [r for r in d._report.read_reports(out) if r.get("worker") == "7-widget"][-1]


@pytest.mark.parametrize("revocation", ["stop", "replaced", "dirty", "detached", "veto", "veto-unreadable"])
def test_ac1_a_revocation_before_the_push_publishes_nothing_and_keeps_the_attest_commit(
        review_repo, monkeypatch, revocation):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    guard, oq = _guard(out), importlib.import_module("owner_questions")
    starts = _count_pushes(monkeypatch, guard)
    real = guard.revoked
    before = _remote(out)

    def revoke_then_check(root, r, oid, dd=None):
        if revocation == "stop":
            d._record_path(out, "7-widget").unlink(missing_ok=True)
        elif revocation == "replaced":
            d._write_record(out, "7-widget", {**r, "invocation": "another"})
        elif revocation == "dirty":
            (out / "stray.txt").write_text("x\n")
        elif revocation == "detached":
            _git(out, "checkout", "-q", "--detach", oid)
        elif revocation == "veto":
            monkeypatch.setattr(oq, "veto_state", lambda *a: oq.VetoState("execute", (), False, True))
        else:
            monkeypatch.setattr(oq, "veto_state", lambda *a: "cannot read the plans")
        return real(root, r, oid, dd)

    monkeypatch.setattr(guard, "revoked", revoke_then_check)
    rows = len(d._report.read_reports(out))
    assert d.handoff(out, "7-widget") == 1
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert done["state"] == "attested" and done["pushed"] is False
    assert done["push_error"].startswith("revoked: ")
    assert starts == [] and _remote(out) == before
    # the attest commit stays on the branch, as after a refused push
    assert _git(out, "rev-parse", "7-widget") == done["attest_commit"] != before
    if revocation in ("stop", "replaced"):
        # refute r1 #5: a stopped or replaced run's diagnostic stays in its own receipt — a branch
        # row would be read as the replacement session's word
        assert len(d._report.read_reports(out)) == rows
    else:
        assert _last_row(d, out)["state"] == "blocked"


def test_ac1_a_stop_during_the_remote_probe_starts_no_push(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    guard = _guard(out)
    real_tip = guard.remote_tip
    monkeypatch.setattr(guard, "remote_tip", lambda *a: None)  # the push lands, origin cannot be read
    assert d.handoff(out, "7-widget") == 1
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert done["pushed"] is False and done.get("verify") == "unreadable"
    starts = _count_pushes(monkeypatch, guard)

    def stop_while_probing(root, branch):
        d._record_path(out, "7-widget").unlink(missing_ok=True)  # `stop` completes meanwhile
        return None

    monkeypatch.setattr(guard, "remote_tip", stop_while_probing)
    assert d.handoff(out, "7-widget") == 1
    assert starts == []
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["push_error"].startswith("revoked: ")
    monkeypatch.setattr(guard, "remote_tip", real_tip)


def test_ac1_a_hook_refusal_then_a_fixed_hook_publishes_the_same_attest_commit(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    commit = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["attest_commit"]
    assert _last_row(d, out)["state"] == "blocked"  # the controller's own row: no hold for the retry
    hook.unlink()
    assert d.handoff(out, "7-widget") == 0
    assert _remote(out) == commit and _last_row(d, out)["state"] == "review-pass"


@pytest.mark.parametrize("revocation", ["stop", "veto"])
def test_ac2_a_revocation_during_the_push_withholds_review_pass(review_repo, monkeypatch, revocation):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    guard, oq = _guard(out), importlib.import_module("owner_questions")
    real = guard.wait_push

    def revoke_while_pushing(proc):
        got = real(proc)
        if revocation == "stop":
            d._record_path(out, "7-widget").unlink()
        else:
            monkeypatch.setattr(oq, "veto_state", lambda *a: oq.VetoState("execute", (), False, True))
        return got

    monkeypatch.setattr(guard, "wait_push", revoke_while_pushing)
    rows = len(d._report.read_reports(out))
    assert d.handoff(out, "7-widget") == 1
    if revocation == "stop":  # refute r1 #5: the receipt, not the branch stream
        assert len(d._report.read_reports(out)) == rows
        receipt = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
        assert "stopped" in receipt["unreported"]["reason"]
    else:
        row = _last_row(d, out)
        assert row["state"] == "blocked" and "revoked after push" in row["note"]
    assert not [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]
    assert _remote(out) == _git(out, "rev-parse", "HEAD")  # the push itself landed on the work branch


def test_ac2_an_attested_block_stays_blocked(review_repo):
    block = {"verdict": "block", "findings": [{"sev": "major", "action": "fix", "kind": "implementation",
                                               "issue": "-", "class": "testable", "rule": "mutation",
                                               "at": "src/widget.py:3", "origin": "draft", "title": "wrong"}],
             "criteria": [], "refute": []}
    out, d, codex = review_repo(block)
    _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    row = _last_row(d, out)
    assert row["state"] == "blocked" and "block attested" in row["note"] and "revoked" not in row["note"]
    assert d.handoff(out, "7-widget") == 0  # after a restart: the receipt, the same row
    assert _last_row(d, out)["state"] == "blocked"


def test_ac2_a_zero_exit_with_unreadable_origin_retries_without_a_second_push(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    guard = _guard(out)
    real_tip = guard.remote_tip
    monkeypatch.setattr(guard, "remote_tip", lambda *a: None)
    assert d.handoff(out, "7-widget") == 1
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert done["pushed"] is False and done["verify"] == "unreadable"
    assert _remote(out) == done["attest_commit"]  # git exited 0: the commit is there
    monkeypatch.setattr(guard, "remote_tip", real_tip)
    starts = _count_pushes(monkeypatch, guard)
    assert d.handoff(out, "7-widget") == 0
    assert starts == [] and _last_row(d, out)["state"] == "review-pass"
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["pushed"] is True


def test_ac3_a_nonzero_exit_is_a_failure_even_when_origin_holds_the_commit(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    guard = _guard(out)

    def push_then_fail(wt, oid, branch, **_k):
        return subprocess.Popen(["sh", "-c", f"git -C '{wt}' push -q origin {oid}:refs/heads/{branch} && exit 1"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    monkeypatch.setattr(guard, "spawn_push", push_then_fail)
    assert d.handoff(out, "7-widget") == 1
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert _remote(out) == done["attest_commit"] and done["pushed"] is False


def test_ac3_an_unreadable_origin_after_the_push_is_no_success(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    monkeypatch.setattr(_guard(out), "remote_tip", lambda *a: None)
    assert d.handoff(out, "7-widget") == 1
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["pushed"] is False
    assert _last_row(d, out)["state"] == "blocked"


def test_ac4_an_inherited_gate_skip_never_reaches_the_push_hook(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    seen = out.parent / "hook-env.txt"
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho \"P=${{PROCESS_SKIP:-}} S=${{SKIP:-}}\" > '{seen}'\nexit 0\n")
    hook.chmod(0o755)
    monkeypatch.setenv("PROCESS_SKIP", "gates")
    monkeypatch.setenv("PROCESS_SKIP_REASON", "inherited")
    monkeypatch.setenv("SKIP", "process-gates,merge-route")
    assert d.handoff(out, "7-widget") == 0
    assert seen.read_text().strip() == "P= S="


def test_ac6_the_push_names_the_attest_commit_not_head(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    guard = _guard(out)
    starts = _count_pushes(monkeypatch, guard)
    assert d.handoff(out, "7-widget") == 0
    (wt, oid, branch), = starts
    assert oid == _git(out, "rev-parse", "HEAD") and branch == "7-widget"
    assert guard.push_argv(wt, oid, branch)[-1] == f"{oid}:refs/heads/7-widget"


def test_ac6_a_legacy_unpushed_receipt_retries_through_the_guard(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    hook.unlink()
    path = Path(rec["evidence"]) / codex.HANDOFF
    legacy = json.loads(path.read_text())
    path.write_text(json.dumps({k: v for k, v in legacy.items() if k != "verify"}))  # an older receipt
    (out / "stray.txt").write_text("x\n")  # a dirty worktree revokes the retry
    assert d.handoff(out, "7-widget") == 1
    assert json.loads(path.read_text())["push_error"].startswith("revoked: ")
    (out / "stray.txt").unlink()
    assert d.handoff(out, "7-widget") == 0


# --- code round 1 (refute and review of impl/publish-guard) ------------------------------

def test_r1_an_owner_commit_after_the_attest_is_never_pushed(review_repo, monkeypatch):
    """Review r1 #1: the push names the commit the attest made, never the HEAD after it."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    starts = _count_pushes(monkeypatch, _guard(out))
    before = _remote(out)
    real = codex._finish

    def owner_commits_first(*a):
        (out / "owner.txt").write_text("unreviewed\n")
        _git(out, "add", "owner.txt")
        _git(out, "commit", "-q", "-m", "owner: unreviewed")
        return real(*a)

    monkeypatch.setattr(codex, "_finish", owner_commits_first)
    assert d.handoff(out, "7-widget") == 1
    assert starts == [] and _remote(out) == before
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert done["attest_commit"] == _git(out, "rev-parse", "HEAD~1") and done["pushed"] is False
    assert not [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]


@pytest.mark.parametrize("receipt", ["current", "pre-upgrade"])
def test_r1_a_replayed_success_receipt_needs_origin_at_the_attest_commit(review_repo, receipt):
    """Review r1 #3, refute r1 #1: a saved `pushed: true` is re-read against origin first."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    assert d.handoff(out, "7-widget") == 0
    path = Path(rec["evidence"]) / codex.HANDOFF
    if receipt == "pre-upgrade":
        path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items()
                                    if k not in ("push_error", "verify")}))
    head = _git(out, "rev-parse", "HEAD")
    moved = _git(out, "commit-tree", f"{head}^{{tree}}", "-p", head, "-m", "elsewhere")
    _git(out, "push", "-q", "origin", f"{moved}:refs/heads/7-widget")
    passes = len([r for r in d._report.read_reports(out) if r.get("state") == "review-pass"])
    assert d.handoff(out, "7-widget") == 1
    assert len([r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]) == passes
    row = _last_row(d, out)
    assert row["state"] == "blocked" and "NOT pushed" in row["note"]


def test_r1_the_fixed_hook_retry_runs_through_the_autopilot_tick(review_repo, monkeypatch):
    """Review r1 #8: the retry of a refused push as the controller runs it, not by hand."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    commit = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["attest_commit"]
    hook.unlink()
    monkeypatch.setattr(d, "_chain", lambda *a, **k: 0)
    monkeypatch.setattr(d, "drain", lambda *a, **k: 0)
    d.autopilot(out)
    assert _remote(out) == commit and _last_row(d, out)["state"] == "review-pass"


@pytest.mark.skipif(not _bwrap_works(), reason="no usable bubblewrap on this host")
def test_r1_an_agy_review_push_is_guarded_too(review_repo, tmp_path, monkeypatch):
    """Review r1 #8: the shared adapter path — an agy review's push honours a revocation."""
    out, d, codex = review_repo(PASS)
    agy = tmp_path / "agybin" / "agy"
    agy.parent.mkdir()
    envelope = json.dumps({"type": "result", "structured_output": PASS})
    agy.write_text(f"#!/bin/sh\nprintf '%s' '{envelope}'\n")
    agy.chmod(0o755)
    monkeypatch.setenv("PATH", f"{agy.parent}{os.pathsep}{os.environ['PATH']}")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="antigravity") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "completed")
    oq, guard = importlib.import_module("owner_questions"), _guard(out)
    monkeypatch.setattr(oq, "veto_state", lambda *a: oq.VetoState("execute", (), False, True))
    starts = _count_pushes(monkeypatch, guard)
    before = _remote(out)
    assert d.handoff(out, "7-widget") == 1
    assert starts == [] and _remote(out) == before
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["push_error"].startswith("revoked: ")


# --- code round 2 -------------------------------------------------------------------------

def test_r2_an_amended_attest_commit_without_a_receipt_is_never_published(review_repo, monkeypatch):
    """Review r2 #4: the recovered candidate must change exactly the announced attestation."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    real = codex._finish

    def died(*a, **k):
        raise KeyboardInterrupt("the handoff died after its attest commit")

    monkeypatch.setattr(codex, "_finish", died)
    with pytest.raises(KeyboardInterrupt):
        d.handoff(out, "7-widget")
    monkeypatch.setattr(codex, "_finish", real)
    assert not (Path(rec["evidence"]) / codex.HANDOFF).exists()
    (out / "extra.py").write_text("X = 1\n")
    _git(out, "add", "extra.py")
    _git(out, "commit", "-q", "--amend", "--no-edit")
    starts, before = _count_pushes(monkeypatch, _guard(out)), _remote(out)
    assert d.handoff(out, "7-widget") != 0
    assert starts == [] and _remote(out) == before
    assert not [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]


def test_r2_only_the_autopilot_push_is_noninteractive(review_repo, monkeypatch):
    """Review r2 #6: a foreground handoff keeps the terminal and session; the autopilot's not."""
    out, d, codex = review_repo(PASS)
    _run_review(out, d, codex)
    starts = _count_pushes(monkeypatch, _guard(out))
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.handoff(out, "7-widget") == 1
    hook.unlink()
    monkeypatch.setattr(d, "_chain", lambda *a, **k: 0)
    monkeypatch.setattr(d, "drain", lambda *a, **k: 0)
    d.autopilot(out)
    assert [k.get("interactive") for k in starts.kw] == [True, False]


def test_r2_a_stopped_reviews_push_failure_stays_in_its_receipt(review_repo, monkeypatch):
    """Review r2 #7, refute r2 #2: a hook refusal of a run stopped and replaced meanwhile is
    audited in that run's receipt; the replacement never reads it as its own."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    guard = _guard(out)
    real = guard.wait_push

    def replaced_while_pushing(proc):
        got = real(proc)
        d._write_record(out, "7-widget", {**rec, "invocation": "replacement", "phase": "execute",
                                          "started": int(time.time())})
        return got

    monkeypatch.setattr(guard, "wait_push", replaced_while_pushing)
    rows = len(d._report.read_reports(out))
    assert d.handoff(out, "7-widget") == 1
    assert len(d._report.read_reports(out)) == rows
    receipt = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert receipt["unreported"]["state"] == "blocked" and "another run" in receipt["unreported"]["reason"]
    replacement = d._load_record(out, "7-widget")[1]
    assert (d.session_report(replacement, d._report.read_reports(out)) or {}).get("state") != "blocked"


# --- code round 3 ---------------------------------------------------------------------------

def _crash_after_attest(monkeypatch, d, codex, out):
    """The handoff dies right after its attest commit (before any push or receipt)."""
    real = codex._finish

    def died(*a, **k):
        raise KeyboardInterrupt("the handoff died after its attest commit")

    monkeypatch.setattr(codex, "_finish", died)
    with pytest.raises(KeyboardInterrupt):
        d.handoff(out, "7-widget")
    monkeypatch.setattr(codex, "_finish", real)


def _review_pass_rows(d, out):
    return [r for r in d._report.read_reports(out) if r.get("state") == "review-pass"]


def test_r3_a_colored_or_external_diff_config_still_proves_the_attest_commit(review_repo, tmp_path):
    """Review r3 #5: attest parsing pins machine-readable diff output — a user's
    `color.diff=always` or `diff.external` never turns the attest commit into none."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    ext = tmp_path / "ext-diff.sh"
    ext.write_text("#!/bin/sh\necho 'external diff output'\n")
    ext.chmod(0o755)
    _git(out, "config", "color.ui", "always")
    _git(out, "config", "color.diff", "always")
    _git(out, "config", "diff.external", str(ext))
    assert d.handoff(out, "7-widget") == 0
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    head = _git(out, "rev-parse", "HEAD")
    assert done["attest_commit"] == head and _remote(out) == head


@pytest.mark.parametrize("how", ["stopped", "replaced"])
def test_r3_the_autopilots_fallback_block_never_lands_on_another_session(review_repo, how):
    """Review r3 #3, refute r3 #3: `_emit_once_blocked` appends only while the record still
    names the invocation; otherwise the diagnostic stays in that run's evidence."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    if how == "stopped":
        d._record_path(out, "7-widget").unlink()
    else:
        d._write_record(out, "7-widget", {**rec, "invocation": "replacement", "started": int(time.time())})
    rows = len(d._report.read_reports(out))
    d._emit_once_blocked(out, rec, "Codex handoff failed: synthetic")
    assert len(d._report.read_reports(out)) == rows
    assert "synthetic" in (Path(rec["evidence"]) / "autopilot-unreported.json").read_text()


def test_r3_a_reviewer_leftover_the_status_config_hides_is_never_attested(review_repo, monkeypatch):
    """Review r3 #4: the exit snapshot and the final guard list every untracked file, whatever
    `status.showUntrackedFiles` says."""
    out, d, codex = review_repo(PASS)
    _git(out, "config", "status.showUntrackedFiles", "no")
    (out / "stray.txt").write_text("x\n")
    _run_review(out, d, codex)
    starts, before = _count_pushes(monkeypatch, _guard(out)), _remote(out)
    assert d.handoff(out, "7-widget") != 0
    assert starts == [] and _remote(out) == before and not _review_pass_rows(d, out)


def test_r3_a_skip_worktree_edit_after_the_attest_is_never_pushed(review_repo, monkeypatch):
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    guard = _guard(out)
    real = guard.revoked

    def hide_an_edit(root, r, oid, dd=None):
        if not (out / "widget.py").read_text().startswith("#"):
            _git(out, "update-index", "--skip-worktree", "widget.py")
            (out / "widget.py").write_text("# unreviewed\n")
        return real(root, r, oid, dd)

    monkeypatch.setattr(guard, "revoked", hide_an_edit)
    starts, before = _count_pushes(monkeypatch, guard), _remote(out)
    assert d.handoff(out, "7-widget") != 0
    assert starts == [] and _remote(out) == before and not _review_pass_rows(d, out)
    assert json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())["pushed"] is False


def _legacy_intent(codex, rec):
    """The intent a v2.133 handoff wrote: `committing`, no `plans`, no recorded commit."""
    path = Path(rec["evidence"]) / codex.INTENT
    intent = json.loads(path.read_text())
    path.write_text(json.dumps({k: intent[k] for k in ("invocation", "state", "reviewed_head", "report")}
                               | {"state": "committing"}))


@pytest.mark.parametrize("plan_change, publishes", [("records", True), ("content", False), ("merge", False)])
def test_r3_a_legacy_intent_lets_appended_plan_records_ride_but_no_plan_content(
        review_repo, monkeypatch, plan_change, publishes):
    """Review r3 #6: a handoff the v2.133 scripts left after their attest commit (no `plans` in
    the intent) is recovered; a plan in its commit must be the parent's text plus records."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    _crash_after_attest(monkeypatch, d, codex, out)
    _legacy_intent(codex, rec)
    plan = out / ".process-work/plans/2026-10-15-widget.md"
    if plan_change == "merge":  # the same tree as the attest commit, with a foreign second parent
        reviewed = rec["binding"]["head"]
        side = _git(out, "commit-tree", f"{reviewed}^{{tree}}", "-p", reviewed, "-m", "side")
        _git(out, "reset", "-q", "--hard",
             _git(out, "commit-tree", "HEAD^{tree}", "-p", reviewed, "-p", side, "-m", "attest"))
    else:
        if plan_change == "records":
            plan.write_text(plan.read_text() + "\nskipped ac-trace work=7: checked by hand\n")
        else:
            plan.write_text(plan.read_text().replace("tier: 2", "tier: 1"))
        _git(out, "add", str(plan))
        _git(out, "commit", "-q", "--amend", "--no-edit")
    head, before = _git(out, "rev-parse", "HEAD"), _remote(out)
    rc = d.handoff(out, "7-widget")
    if publishes:
        assert rc == 0 and _remote(out) == head and _review_pass_rows(d, out)
    else:
        assert rc != 0 and _remote(out) == before and not _review_pass_rows(d, out)


@pytest.mark.parametrize("tamper", ["report", "announced-plan", "merge", "no-recorded-commit"])
def test_r3_recovery_publishes_only_the_attest_commit_recorded_right_after_it(review_repo, monkeypatch, tamper):
    """Review r3 #1: a stopped handoff publishes only the exact commit it recorded right after
    attest made it — an amendment inside the report or an announced plan, a merge with the
    same tree, or a commit never recorded publishes nothing."""
    out, d, codex = review_repo(PASS)
    rec = _run_review(out, d, codex)
    _crash_after_attest(monkeypatch, d, codex, out)
    ipath = Path(rec["evidence"]) / codex.INTENT
    intent = json.loads(ipath.read_text())
    if tamper == "report":
        (out / intent["report"]).write_text((out / intent["report"]).read_text() + "\nverdict: pass, trust me\n")
        _git(out, "add", intent["report"])
        _git(out, "commit", "-q", "--amend", "--no-edit")
    elif tamper == "announced-plan":
        plan = ".process-work/plans/2026-10-15-widget.md"
        ipath.write_text(json.dumps({**intent, "plans": [plan]}))
        (out / plan).write_text((out / plan).read_text().replace("tier: 2", "tier: 1"))
        _git(out, "add", plan)
        _git(out, "commit", "-q", "--amend", "--no-edit")
    elif tamper == "merge":
        reviewed = rec["binding"]["head"]
        side = _git(out, "commit-tree", f"{reviewed}^{{tree}}", "-p", reviewed, "-m", "side")
        merge = _git(out, "commit-tree", "HEAD^{tree}", "-p", reviewed, "-p", side, "-m", "attest")
        _git(out, "reset", "-q", "--hard", merge)
    else:  # died between the commit and recording it
        ipath.write_text(json.dumps({k: v for k, v in intent.items() if k != "attest_commit"}
                                    | {"state": "committing"}))
    starts, before = _count_pushes(monkeypatch, _guard(out)), _remote(out)
    assert d.handoff(out, "7-widget") != 0
    assert starts == [] and _remote(out) == before and not _review_pass_rows(d, out)


# --- v2.134 x the guarded review push: T5 attest commits publish through the guard ---

def _pushed_exactly_the_attest(out, codex, rec, starts) -> dict:
    receipt = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    intent = json.loads((Path(rec["evidence"]) / codex.INTENT).read_text())
    head = _git(out, "rev-parse", "HEAD").strip()
    assert receipt["pushed"] is True and receipt["attest_commit"] == intent["attest_commit"] == head
    assert _remote(out) == head and len(starts) == 1
    return receipt


def test_merge_t5_a_rated_refuter_report_rides_a_proven_guarded_attest(review_repo, monkeypatch):
    """The rated file the handoff writes is announced in the intent, so the exact-paths rule
    proves the attest commit and the guard pushes it."""
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True)
    rel = _with_refuter(out)
    rec = _run_review(out, d, codex)
    starts = _count_pushes(monkeypatch, _guard(out))
    assert d.handoff(out, "7-widget") == 0
    _pushed_exactly_the_attest(out, codex, rec, starts)
    assert rel.replace(".md", ".rated.md") in _git(out, "show", "--name-only", "--format=", "HEAD")
    assert codex._committed_attest(out, rec, "7", False, _remote(out))


# --- code review round 1 (structural rebuild): vetoes, verdicts and refute bindings ---

WIDGET_PLAN = ".process-work/plans/2026-10-15-widget.md"


def _png(red: int) -> bytes:
    """A small synthetic RGBA screenshot (the stdlib writer of `ui_evidence`)."""
    ue = importlib.import_module("ui_evidence")
    return ue.encode_png(40, 30, [bytes([red, 160, 0, 255] * 40) for _ in range(30)])


def _live_ui(out):
    """Code review r2 (R9): live acceptance that counts. The setting is on in the
    integration-base commit (main, which the branch is rebased onto), the widget counts as
    UI, a synthetic before/after pair is committed, and the owner's `LIVE-ACCEPT` record
    has its own commit naming the after shot — `live_acceptance(...).counts` holds."""
    ue = importlib.import_module("ui_evidence")
    _git(out, "checkout", "-q", "main")
    (out / ue.CONFIG).write_text(json.dumps({"ui_live_acceptance": True, "areas": {"ui": ["widget.py"]}}))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: opt in to live acceptance")
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "7-widget")
    _git(out, "rebase", "-q", "main")
    shots = out / ue.EVIDENCE_DIR / "widget"
    shots.mkdir(parents=True, exist_ok=True)
    (shots / "before-list-375-light.png").write_bytes(_png(0))
    (shots / "after-list-375-light.png").write_bytes(_png(200))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: the widget's screenshots")
    head = _git(out, "rev-parse", "HEAD")
    after = _git(out, "rev-parse", f"HEAD:{ue.EVIDENCE_DIR}/widget/after-list-375-light.png")[:7]
    plan = out / WIDGET_PLAN
    line = ue.live_acceptance_line("2026-12-15", head, [after], "fits the long names, accepted")
    plan.write_text(plan.read_text() + "\n## Decisions\n\n" + line + "\n")
    _git(out, "commit", "-qam", "docs: record acceptance")
    _git(out, "push", "-q", "-f", "origin", "7-widget")
    base = _git(out, "merge-base", "main", "HEAD")
    assert ue.live_acceptance_on(out, base)
    live = ue.live_acceptance(out, WIDGET_PLAN, "HEAD", base=base)
    assert live.counts, live.reasons


def _report(out) -> str:
    return next((out / ".process-work/reviews").glob("*-7-codex-*.md")).read_text()


def test_r1_ruling4_a_veto_in_an_invalid_first_attempt_rides_the_retried_block(review_repo):
    """Ruling 4 on the schema retry: an off-schema attempt carries the veto; the retried
    MAJOR-only block is attested and its report keeps the veto."""
    veto = "Usability: limited — the names are cut at forty characters"
    out, d, codex, rec, calls = _b_run(review_repo, [{**MAJOR_ONLY, "criteria": [veto], "refute": "x"}, MAJOR_ONLY,
                                                     B_PASS])
    assert len(_prompts(calls)) == 2 and "answers" not in codex.terminal(rec)
    assert codex.terminal(rec)["signals"]["vetoes"][0]["line"] == veto
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out) and f"\n{veto}\n" in _report(out)


def test_return_cut_a_veto_in_an_invalid_attempt_outlives_a_clean_retried_pass(review_repo, capsys):
    """Return cut (fix check): live acceptance active, the off-schema first attempt carries a
    veto and the retry is a clean PASS — the carried veto still stops the pass."""
    out, d, codex = review_repo(None)
    _live_ui(out)
    veto = "Usability: limited — the names are cut at forty characters"
    refuted = ["survives: the config change cannot pass the gate"]
    calls = _sequence(out, d, [{**MAJOR_ONLY, "criteria": [veto], "refute": 7}, {**B_PASS, "refute": refuted}])
    rec = _run_review(out, d, codex)
    assert len(_prompts(calls)) == 2
    assert codex.terminal(rec)["signals"]["vetoes"][0]["line"] == veto
    capsys.readouterr()
    assert d.handoff(out, "7-widget") != 0
    said = capsys.readouterr()
    assert f"has a usability veto (`{veto}`)" in said.out + said.err  # the carried line refuses the pass
    assert "verdict=pass" not in _attested(out)


def test_r1_ruling5_a_pass_beside_a_rated_refuter_blocker_is_unusable(review_repo):
    """Ruling 5: a rated refuter BLOCKER needs an actionable blocker finding naming its
    scenario; a PASS can carry none, so a PASS rating a BLOCKER is unusable — and so is a
    block whose blocker finding names another scenario."""
    rated = ["2 FAIL-OPEN: BLOCKER NEW"]
    out, d, codex = review_repo({**PASS, "refute": rated}, gate=True)
    _with_refuter(out)
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    _wait(codex, d, rec, "failed")  # both attempts rate a BLOCKER beside a PASS: unusable
    assert codex._validated({**PASS, "refute": rated}, rec) is None
    blocker = {**_finding("blocker", "2 FAIL-OPEN: a missing stamp reads fresh"), "action": "fix"}
    other = {**_finding("blocker", "the carry"), "action": "fix"}
    assert codex._validated({**PASS, "verdict": "block", "findings": [blocker], "refute": rated}, rec) is not None
    assert codex._validated({**PASS, "verdict": "block", "findings": [other], "refute": rated}, rec) is None
    assert d.handoff(out, "7-widget") != 0 and "verdict=pass" not in _journal(out)


def test_r1_ruling6_a_report_of_an_issue_two_plans_share_binds_neither(review_repo):
    """Ruling 6: the refuter report binds to exactly one plan through the work resolver; a
    report named by the issue that two sibling plans declare is no report of this plan."""
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True, sibling=True)
    _with_refuter(out)  # 7-refute-r1.md: work 7 resolves to two plans
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    assert rec.get("refute_report") is None
    _wait(codex, d, rec)
    own = _with_refuter(out, name="2026-10-15-widget-refute-r1.md")
    head = _git(out, "rev-parse", "HEAD")
    bound = codex.refuter_report(out, head, ".process-work/plans/2026-10-15-widget.md")
    assert bound is not None and bound["path"] == own, bound


def test_r1_ruling6_the_rated_file_records_the_refuted_range(review_repo):
    """Ruling 6: the rated file names the range the refuter saw — base, head, gate digest."""
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True)
    rel = _with_refuter(out)
    rec = _run_review(out, d, codex)
    assert rec["refute_report"]["refuted"].startswith(f"refuted: base={rec['binding']['base']} head=")
    assert d.handoff(out, "7-widget") == 0
    text = _git(out, "show", f"HEAD:{rel.replace('.md', '.rated.md')}")
    assert re.search(r"^refuted: base=\S+ head=\S+ gate_sha256=[0-9a-f]{64}$", text, re.M)


def test_r1_ruling6_a_gate_change_after_the_report_is_not_covered_by_it(review_repo, capsys):
    """Ruling 6: a gate change committed after the refuter wrote its report is a revision it
    never saw — the report is not offered, and the gate-code pass owes a new refute."""
    out, d, codex = review_repo({**PASS, "refute": ["2 FAIL-OPEN: MAJOR NEW"]}, gate=True)
    _with_refuter(out)
    (out / "scripts/process/extra_gate.py").write_text("X = 2\n")
    _git(out, "commit", "-qam", "fix: the gate again")
    _git(out, "push", "-q", "origin", "7-widget")
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                   harness="codex") == 0
    rec = d._load_record(out, "7-widget")[1]
    assert rec.get("refute_report") is None
    _wait(codex, d, rec)
    capsys.readouterr()
    assert d.handoff(out, "7-widget") != 0
    said = capsys.readouterr()
    assert "has no REFUTE line at head" in said.out + said.err  # refused for the refute, not another record and "verdict=pass" not in _journal(out)


def _legacy(rec):
    schema = json.loads(Path(rec["schema"]).read_text())
    schema.pop("x-refute")
    Path(rec["schema"]).write_text(json.dumps(schema))


def test_r1_ruling7_a_previous_release_block_keeps_its_attack_in_its_report(review_repo):
    """Ruling 7, code review r2 (ruling 6): a previous-release BLOCK's attack (an old receipt,
    known by its stored schema) is rendered into its attested report, as that release wrote
    it, and never becomes a plan REFUTE record."""
    attack = ["survives: a stale stamp cannot reach the gate"]
    out, d, codex = review_repo({**_answer("block", "blocker"), "refute": attack}, gate=True)
    rec = _run_review(out, d, codex)
    _legacy(rec)
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _journal(out)
    assert f"REFUTE work=7 round=1: {attack[0]}" in _git(out, "show", f"HEAD:{_committed_report(out)}")
    assert "REFUTE" not in _git(out, "show", "HEAD:.process-work/plans/2026-10-15-widget.md")


def _committed_report(out) -> str:
    return next(p for p in _git(out, "show", "--name-only", "--format=", "HEAD").split()
                if re.search(r"-7-codex-[0-9a-f]{8}\.md$", p))


def _fix_commit(out, blocked=False):
    (out / "widget.py").write_text("def widget():\n    return 42  # fixed\n")
    if blocked:  # the blocked round's class record, so only the refute requirement is left
        plan = out / ".process-work/plans/2026-10-15-widget.md"
        plan.write_text(plan.read_text() + "\nROOT-CAUSE work=7 round=1: the widget — sites: none — no code defect\n")
    _git(out, "commit", "-qam", "fix: widget")
    _git(out, "push", "-q", "origin", "7-widget")


def test_r2_ruling5_a_previous_release_pass_owes_a_fresh_refute_and_a_quoted_invocation_gives_none(
        review_repo, capsys):
    """Code review r2 (ruling 5): no previous-release compatibility append — an in-flight
    previous-release gate-code PASS gets no plan record from its own attack and is refused
    for a fresh refute; a later review whose report body quotes that old invocation gets no
    credit from it either."""
    attack = ["survives: a stale stamp cannot reach the gate"]
    out, d, codex = review_repo({**PASS, "refute": attack}, gate=True)
    rec = _run_review(out, d, codex)
    _legacy(rec)
    capsys.readouterr()
    assert d.handoff(out, "7-widget") != 0
    said = capsys.readouterr()
    assert "has no REFUTE line at head" in said.out + said.err
    assert "REFUTE" not in (out / ".process-work/plans/2026-10-15-widget.md").read_text()
    binary = Path(json.loads((out / d.CODEX_POLICY).read_text())["phases"]["review"]["command"].split()[0])
    fake_codex(binary.parent, result={**PASS, "criteria": [*PASS["criteria"], f"invocation: {rec['invocation']}"]})
    _fix_commit(out)
    _run_review(out, d, codex)
    capsys.readouterr()
    assert d.handoff(out, "7-widget") != 0
    said = capsys.readouterr()
    assert "has no REFUTE line at head" in said.out + said.err
    assert "verdict=pass" not in _journal(out)


def test_r1_ruling7_an_old_block_then_a_new_pass_without_a_refute_is_refused(review_repo, capsys):
    """Ruling 7 (lead's test): a previous-release BLOCK followed by a new-schema gate-code
    PASS without an independent refute is refused."""
    attack = ["survives: a stale stamp cannot reach the gate"]
    out, d, codex = review_repo(None, gate=True)
    _sequence(out, d, [{**_answer("block", "blocker"), "refute": attack}, {**PASS, "refute": attack}])
    rec = _run_review(out, d, codex)
    _legacy(rec)
    assert d.handoff(out, "7-widget") == 0
    _fix_commit(out, blocked=True)
    _run_review(out, d, codex)
    capsys.readouterr()
    assert d.handoff(out, "7-widget") != 0
    said = capsys.readouterr()
    assert "has no REFUTE line at head" in said.out + said.err  # refused for the refute, not another record
    assert "verdict=pass" not in _journal(out)
    assert "REFUTE" not in _git(out, "show", "HEAD:.process-work/plans/2026-10-15-widget.md")


# --- owner 2026-12-15: a BLOCKER any attempt stated stands over the schema retry -----------

def test_r2_owner_a_blocker_in_a_first_attempt_turns_the_retried_pass_into_a_block(review_repo):
    """An off-schema attempt lists a BLOCKER, its retry passes — the handoff attests a block
    carrying that blocker."""
    out, d, codex, rec, calls = _b_run(review_repo, [_answer("pass", "blocker"), PASS, B_PASS])
    assert len(_prompts(calls)) == 2 and "answers" not in codex.terminal(rec)
    assert d.handoff(out, "7-widget") == 0
    assert "verdict=block" in _attested(out) and "verdict=pass" not in _attested(out)
    assert "an attempt of this review stated a BLOCKER: wrong (blocker)" in _report(out)


# --- code review r3: the attested report, the rating grammar --------------------------------
def test_r3_ruling1_a_captured_blocker_rides_the_retried_block_into_the_committed_report(review_repo):
    """Lead ruling 1 on the schema retry: an off-schema attempt states a BLOCKER, its retry
    blocks on a MAJOR only — the committed report carries that BLOCKER, at its original place
    and class."""
    leak = {**_finding("blocker", "the stamp leaks"), "at": "widget.py:2", "class": "mechanical"}
    out, d, codex, rec, _calls = _b_run(review_repo, [{**_answer("pass"), "findings": [leak]}, MAJOR_ONLY, B_PASS])
    assert d.handoff(out, "7-widget") == 0
    report = _git(out, "show", f"HEAD:{_committed_report(out)}")
    assert "verdict: block" in report and report.count("the stamp leaks (blocker)") == 1
    line = next(x for x in report.splitlines() if "the stamp leaks (blocker)" in x)
    assert line.startswith("FINDING sev=blocker") and "class=mechanical" in line and "at=widget.py:2" in line


def test_r3_ruling1_a_captured_blocker_rides_an_unrelated_retried_block_too(review_repo):
    """Lead ruling 1: the retry blocks with another BLOCKER — the captured BLOCKER still
    stands in the committed report beside it, once each."""
    leak = {**_finding("blocker", "the stamp leaks"), "at": "widget.py:2"}
    out, d, codex, rec, _calls = _b_run(review_repo, [{**_answer("pass"), "findings": [leak]},
                                                      _answer("block", "blocker")])
    assert d.handoff(out, "7-widget") == 0
    report = _git(out, "show", f"HEAD:{_committed_report(out)}")
    assert report.count("the stamp leaks (blocker)") == 1 and report.count("wrong (blocker)") == 1


def test_r3_ruling3_a_blocker_rating_comes_from_the_rating_grammar_of_a_bound_label(mods, tmp_path):
    """Lead ruling 3: a label carrying `: BLOCKER` rated MINOR captures no BLOCKER; a BLOCKER
    rating of a bound label does; a BLOCKER rating of an unbound label does not."""
    load, _out = mods
    codex = load("_dispatch_codex")
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps({"properties": {}, "x-refute": {"confirmed": ["2 API: BLOCKER threshold"]}}))
    result = tmp_path / "result.json"

    def captured(*rated):
        result.write_text(json.dumps({**PASS, "refute": list(rated)}))
        signals = {"vetoes": []}
        codex._capture_signals({"schema": str(schema), "result": str(result)}, signals, 1)
        return [x["line"] for x in signals.get("blockers") or []]
    assert captured("2 API: BLOCKER threshold: MINOR NEW") == []
    assert captured("9 ELSEWHERE: BLOCKER NEW") == []
    assert captured("2 API: BLOCKER threshold: BLOCKER NEW") == ["2 API: BLOCKER threshold: BLOCKER NEW"]
    # a valid block that already lists the blocker finding (title and place) carries no second
    # copy of it; a `refute` string never counts as the finding (fix check r3, ruling A)
    rated, own = "2 API: BLOCKER threshold: BLOCKER NEW", _finding("blocker", "2 API: the limit is skipped")
    answer = {**PASS, "verdict": "block", "findings": [own], "refute": [rated]}
    assert [f["title"] for f in codex._carried(answer, [{"line": rated}, {"line": own["title"], "finding": own}])] \
        == [f"an attempt of this review stated a BLOCKER: {rated}"]


def test_r3_fixcheck_a_a_refute_string_never_stands_for_the_captured_finding(review_repo):
    """Fix check r3 (ruling A): an off-schema attempt states a BLOCKER, the retry's valid PASS
    repeats its title only as a `refute` string — the report still carries the finding."""
    leak = {**_finding("blocker", "the stamp leaks"), "at": "widget.py:2"}
    out, d, codex, rec, _calls = _b_run(review_repo, [{**_answer("pass"), "findings": [leak]},
                                                      {**PASS, "refute": ["the stamp leaks (blocker)"]}, B_PASS])
    assert d.handoff(out, "7-widget") == 0
    report = _git(out, "show", f"HEAD:{_committed_report(out)}")
    assert any(x.startswith("FINDING sev=blocker") and "the stamp leaks (blocker)" in x for x in report.splitlines())


@pytest.mark.parametrize("place", ["widget.py:2\n", "wid\x81get.py:2", "widget.py:1-" + "9" * 4301])
def test_r3_fixcheck_b_a_captured_place_with_a_control_character_renders_as_none(review_repo, place):
    """Fix check r3 (ruling B): a captured location with a newline, any other unprintable
    character or an endpoint too long to convert is no valid place — the handoff still
    runs, the FINDING renders `at=-`, whole, and the findings reader parses every line."""
    import importlib.machinery  # noqa: PLC0415
    import importlib.util  # noqa: PLC0415
    source = next((Path(__file__).resolve().parent.parent / "template/scripts/process").glob("*check_issues.py*"))
    spec = importlib.util.spec_from_loader("check_issues_r3",
                                           importlib.machinery.SourceFileLoader("check_issues_r3", str(source)))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    leak = {**_finding("blocker", "the stamp leaks"), "at": place}
    out, d, codex, rec, _calls = _b_run(review_repo, [{**_answer("pass"), "findings": [leak]}, MAJOR_ONLY])
    assert d.handoff(out, "7-widget") == 0
    parsed = gate.report_findings(_git(out, "show", f"HEAD:{_committed_report(out)}"))
    assert [err for _f, err, _line in parsed if err] == []
    leaked = [f for f, _e, _l in parsed if f and "the stamp leaks" in f["title"]]
    assert len(leaked) == 1 and leaked[0]["at"] == "-"


def test_fallback_check_long_valid_places_are_kept_and_distinct(mods):
    """Fallback check: a valid repository-relative place keeps its value whatever its length —
    two captured BLOCKERs with one title at two long places are both carried."""
    load, _out = mods
    codex = load("_dispatch_codex")
    places = ["d/" + "a" * 300 + ".py:3", "d/" + "b" * 300 + ".py:4"]
    caught = [{"line": "same title", "finding": {**_finding("blocker", "same title"), "at": at}} for at in places]
    carried = codex._carried({**PASS, "verdict": "block", "findings": []}, caught)
    assert [f["at"] for f in carried] == places


# --- v2.135 U5.1 (#565): the review delta is navigation, the same for every harness ---------

def _arm_parity(out: Path, **extra) -> None:
    local = out / "docs/process/model-policy.local.json"
    with (out / ".git/info/exclude").open("a") as fh:  # the reviewed worktree stays clean
        fh.write("\n/docs/process/model-policy.local.json\n")
    data = json.loads(local.read_text()) if local.is_file() else {}
    data.update({"autopilot": {"harness_parity": True}}, **extra)
    local.write_text(json.dumps(data))


def _blocked_then_fixed(out: Path) -> str:
    """A standing code block of work 7 at the current head, then a fix commit on top:
    the blocked (reviewed) OID."""
    base, blocked = _git(out, "rev-parse", "main"), _git(out, "rev-parse", "HEAD")
    journal = out / ".process-work/journal/2026-10-16.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(f"REVIEW work=7 tier=2 reviewer=fresh model=gpt-6-sol independence=bundle,non-implementing,"
                       f"cross-model verdict=block round=1 base={base} head={blocked} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: block 7")
    (out / "widget.py").write_text("def widget():\n    return 42  # fixed\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: widget")
    _git(out, "push", "-q", "origin", "7-widget")
    return blocked


def test_review_delta_navigation(review_repo, tmp_path, monkeypatch):
    """AC-13 [R]: armed, the standing block's reviewed OID is recorded as `delta` alike for a
    Codex and a Claude review and named in both prompts; the bundle and its obligations stay
    full. Flag off: no `delta`, no sentence."""
    out, d, codex = review_repo(PASS)
    blocked = _blocked_then_fixed(out)
    head = _git(out, "rev-parse", "HEAD")
    choice = {"since": blocked, "why": "standing block"}
    assert d.review_delta(out, "7-widget", 7, plan_review=False, head=head) == choice
    # no lineage: the blocked head itself, or no standing block
    assert d.review_delta(out, "7-widget", 7, plan_review=False, head=blocked)["since"] is None
    assert d.review_delta(out, "7-widget", 7, plan_review=True, head=head)["since"] is None

    # the bundle is built exactly as without `since`: same diff, gate duty and refute duty
    plain = codex.prepare_review(out, tmp_path / "a", tier=2, plan_review=False, plan_paths=[], work="7")
    nav = codex.prepare_review(out, tmp_path / "b", tier=2, plan_review=False, plan_paths=[], work="7",
                               since=blocked)
    assert "delta" not in plain and nav["delta"] == choice
    assert nav["binding"]["diff_sha256"] == plain["binding"]["diff_sha256"]
    full, navigated = (Path(r["binding"]["bundle"]).read_text() for r in (plain, nav))
    assert full == navigated and "Delta re-review" not in navigated
    assert (json.loads(Path(nav["schema"]).read_text()) == json.loads(Path(plain["schema"]).read_text()))
    note = codex.delta_note(blocked)
    assert note in codex.review_prompt(nav) and note not in codex.review_prompt(plain)
    claude_prompt = d.prompt_for("review", 7, 2, "7-widget", "claude-opus-5", delta=blocked)
    assert note in claude_prompt and note not in d.prompt_for("review", 7, 2, "7-widget", "claude-opus-5")

    # through `start`: a Codex run and a Claude run record the same choice
    launched: list[list[str]] = []

    def fake_launch(parent, argv, cwd, env, metadata, **_k):
        launched.append(argv)
        return {**metadata, "pid": os.getpid(), "invocation": uuid_hex(), "evidence": str(tmp_path)}
    monkeypatch.setattr(codex, "launch", fake_launch)
    monkeypatch.setattr(codex, "activate", lambda rec: None)
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    bin_dir = tmp_path / "bin"
    (bin_dir / "claude").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def start(**k) -> dict:
        d._record_path(out, "7-widget").unlink(missing_ok=True)
        assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False, **k) == 0
        return d._load_record(out, "7-widget")[1]
    off_codex = start(harness="codex")
    assert "delta" not in off_codex and note not in launched[-1][-1]  # flag off: the base's start
    assert "delta" not in start()
    _arm_parity(out)
    armed = start(harness="codex")
    assert armed["delta"] == choice and note in launched[-1][-1]
    claude = start()
    assert claude["delta"] == choice and claude.get("harness") is None


def uuid_hex() -> str:
    import uuid
    return uuid.uuid4().hex


def test_review_delta_drops_since_when_the_head_moves_during_start(review_repo, tmp_path, monkeypatch):
    """U5.1 [R], code review r1-4: the branch moves between the delta choice and the worktree
    sync — neither the Claude nor the Codex run gets the stale hint, and both records say so."""
    out, d, codex = review_repo(PASS)
    blocked = _blocked_then_fixed(out)
    note = codex.delta_note(blocked)
    _arm_parity(out)
    moved = {"n": 0, "on": False}

    def sync(*_a, **_k):  # the worktree sync lands one more commit (once `on`)
        if not moved["on"]:
            return None
        moved["n"] += 1
        (out / "widget.py").write_text(f"def widget():\n    return 42  # moved {moved['n']}\n")
        _git(out, "commit", "-qam", f"fix: moved {moved['n']}")
        return None
    monkeypatch.setattr(d, "sync_worktree", sync)
    launched: list[list[str]] = []

    def fake_launch(parent, argv, cwd, env, metadata, **_k):
        launched.append(argv)
        return {**metadata, "pid": os.getpid(), "invocation": uuid_hex(), "evidence": str(tmp_path)}
    monkeypatch.setattr(codex, "launch", fake_launch)
    monkeypatch.setattr(codex, "activate", lambda rec: None)
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    bin_dir = tmp_path / "bin"
    (bin_dir / "claude").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    real_popen = subprocess.Popen

    def popen(argv, *a, **k):
        if any(Path(str(x)).name == "claude" for x in argv[:6]):
            launched.append(list(argv))
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(d.subprocess, "Popen", popen)
    for kw in ({"harness": "codex"}, {}):  # the control: an unmoved head keeps the hint in both
        d._record_path(out, "7-widget").unlink(missing_ok=True)
        n = len(launched)
        assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                       **kw) == 0
        assert d._load_record(out, "7-widget")[1]["delta"]["since"] == blocked, kw
        assert len(launched) == n + 1 and any(note in str(a) for a in launched[-1]), kw
    moved["on"] = True
    gone = {"since": None, "why": "the reviewed head moved during start"}
    for kw in ({"harness": "codex"}, {}):
        d._record_path(out, "7-widget").unlink(missing_ok=True)
        _git(out, "push", "-q", "-f", "origin", "7-widget")
        assert d.review_delta(out, "7-widget", 7, plan_review=False,
                              head=_git(out, "rev-parse", "HEAD"))["since"]  # the choice before the sync
        n = len(launched)
        assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                       **kw) == 0
        rec = d._load_record(out, "7-widget")[1]
        assert rec["delta"] == gone, kw
        assert len(launched) == n + 1 and not any(note in str(a) for a in launched[-1]), kw



@pytest.mark.parametrize("case", ["dirty", "no-result", "clean"])
def test_exit_without_result_holds_once(mods, monkeypatch, case):
    """AC-7 (U2.4): a supervised execute that exits 0 with a dirty tree, or without a
    completion result its record requires, holds once — bound to the invocation, its start
    and exit heads and the dirty paths — and nothing is pushed or reported [R]; a clean exit
    that needs no result is unchanged [P]."""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    init_repo(out)
    head = _git(out, "rev-parse", "HEAD")
    script = "open('stray.txt', 'w').write('x')" if case == "dirty" else "pass"
    meta = {"phase": "execute", "model": "m", "harness": "codex", "branch": "7-x", "issue": 7}
    if case == "no-result":
        meta["result"] = str(out.parent / "result.json")
    rec = codex.launch(out.parent / "ev", [sys.executable, "-c", script], out, os.environ.copy(), meta,
                       deadline_s=60)
    codex.activate(rec)
    _wait(codex, d, rec, "completed")
    monkeypatch.setattr(d, "records", lambda *_a, **_kw: [{**rec, "state": "gone"}])
    monkeypatch.setattr(d, "_chain", lambda *_a, **_kw: 0)
    monkeypatch.setattr(d, "drain", lambda *_a, **_kw: 0)
    reports = len(d._report.read_reports(out))
    holds = out / ".git/process-dispatch/queue/holds.jsonl"
    d.autopilot(out)
    d.autopilot(out)
    rows = [json.loads(line) for line in holds.read_text().splitlines()] if holds.is_file() else []
    opened = [r for r in rows if r.get("kind") == "hold"]
    if case == "clean":
        assert opened == []
    else:
        assert len(opened) == 1
        hold = opened[0]
        assert hold["scope"] == "exit:7-x" and hold["stamp"][0] == rec["invocation"]
        assert hold["reason"] == ("dirty-exit" if case == "dirty" else "exit-without-result")
        detail = hold["detail"]
        assert detail["invocation"] == rec["invocation"]
        assert detail["start_head"] == head and detail["exit_head"] == head
        assert detail["dirty"] == (["stray.txt"] if case == "dirty" else [])
    assert len(d._report.read_reports(out)) == reports  # nothing reported
    assert _git(out, "rev-parse", "HEAD") == head  # nothing committed or pushed



@pytest.mark.parametrize("released", ["before the tick", "between scan and retirement"])
def test_a_dirty_exit_hold_survives_the_chain_retiring_its_record(mods, monkeypatch, released):
    """AC-7 (U2.4): a supervised execute exits 0 dirty and reports `pushed`; the real chain
    retires its record in the same tick (`execute.pushed`: stop, queue review). The exit
    receipt is read before the chain runs and again under the lock right before the record
    goes — so a worker that exits between the scan and the retirement holds too — and the
    hold outlives the record; a later clean exit of the branch closes it. Only origin facts
    are stubbed."""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    init_repo(out)
    meta = {"phase": "execute", "model": "m", "harness": "codex", "branch": "7-x", "issue": 7}

    def run(script, wait=True):
        rec = codex.launch(out.parent / f"ev-{len(script)}", [sys.executable, "-c", script], out,
                           os.environ.copy(), meta, deadline_s=60)
        codex.activate(rec)
        if wait:
            _wait(codex, d, rec, "completed")
        d._write_record(out, "7-x", {**rec, "worktree": str(out), "tier": 2})
        return rec

    for name, value in (("work_complete_on_origin", True), ("new_code_on_origin", True),
                        ("rebuild_needs_plan_review", []), ("review_conflict", None),
                        ("auto_reap_worktrees", [])):
        monkeypatch.setattr(d, name, lambda *_a, value=value, **_kw: value)
    monkeypatch.setattr(d, "_tip_on_origin", lambda *_a, **_kw: _git(out, "rev-parse", "HEAD"))
    monkeypatch.setattr(d, "drain", lambda *_a, **_kw: 0)
    gate = out.parent / "release"
    dirty = (f"import os, time\nwhile not os.path.exists({str(gate)!r}): time.sleep(0.05)\n"
             "open('stray.txt', 'w').write('x')")
    rec = run(dirty, wait=False)
    real_scan = d._autopilot_exit_holds

    def scan_then_release(root, **kw):
        result = real_scan(root, **kw)
        if not gate.exists():  # the worker exits after the scan, before the chain retires it
            gate.touch()
            _wait(codex, d, rec, "completed")
            (out / "stray.txt").unlink()
        return result

    monkeypatch.setattr(d, "_autopilot_exit_holds", scan_then_release)
    if released == "before the tick":
        gate.touch()
        _wait(codex, d, rec, "completed")
        (out / "stray.txt").unlink()  # the tree is clean again when the chain looks: only the receipt knows
    d._report.write_report(out, "pushed", issue=7, note="", worker="7-x", model="m")
    d.autopilot(out)
    assert d._load_record(out, "7-x") is None  # the chain retired it
    assert [e.get("phase") for e in d.queue_load(out)] == ["review"]
    d.autopilot(out)
    [held] = d.open_holds(out)
    assert held["reason"] == "dirty-exit" and held["detail"]["invocation"] == rec["invocation"]
    # a later clean exit of the same branch is the hold's own input changing: it closes
    d._queue_save(out, [])
    run("pass")
    d.autopilot(out)
    assert d.open_holds(out) == []



def test_a_refused_review_handoff_holds_through_the_tick(review_repo, monkeypatch):
    """AC-1: attest refuses the review's verdict (the real handoff, run by the tick): the
    refusal holds once — the tick that ran it and every later tick read the same receipt."""
    out, d, codex = review_repo({**PASS, "criteria": []})  # no line for AC-1: attest refuses
    rec = _run_review(out, d, codex)
    monkeypatch.setattr(d, "_run_chain_unlocked", lambda *_a, **_kw: 0)
    d.autopilot(out)
    done = json.loads((Path(rec["evidence"]) / codex.HANDOFF).read_text())
    assert done["state"] == "refused"
    holds = d.common_dir(out) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    before = holds.read_text()
    d.autopilot(out)
    assert holds.read_text() == before
    [held] = d.open_holds(out)
    assert (held["reason"], held["source"], held["detail"]["step"]) == ("handoff-failed", "handoff", "attest")



def test_a_git_timeout_at_start_never_stops_the_supervised_worker(mods, tmp_path, monkeypatch):
    """B1: the start head comes from the record; a fallback lookup that times out costs only
    the field — the worker still runs and the exit receipt is written."""
    mod, out = mods
    codex = mod("_dispatch_codex")
    init_repo(out)
    evidence = tmp_path / "timeout-evidence"
    evidence.mkdir()
    marker = tmp_path / "ran"
    codex.atomic_json(evidence / "launch.json", {
        "cwd": str(out), "argv": [sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')"],
        "deadline_s": 60, "record": {"invocation": "slow-git", "phase": "execute", "harness": "codex"}})
    (evidence / "go").touch()
    real, calls = codex._head, []

    def head(wt):
        calls.append(wt)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(["git", "rev-parse", "HEAD"], 30)
        return real(wt)

    monkeypatch.setattr(codex, "_head", head)
    monkeypatch.setattr(codex.signal, "signal", lambda *_a: None)
    assert codex.supervise(evidence) == 0
    assert marker.is_file()
    row = json.loads((evidence / "terminal.json").read_text())
    assert row["outcome"] == "completed" and row["head_at_start"] is None



@pytest.mark.parametrize("armed", [False, True])
def test_handoff_ignores_a_review_phase_push_when_armed(review_repo, monkeypatch, capsys, armed):
    """Code review r3-2 [R]: a Claude implementation push, then a Codex review session's own
    push (`phase: review`), then `dispatch handoff`: armed `plan_quality.attest_fixes`, the review
    row names no author and the handoff declares `cross-model`; flag off, the base's
    `single-family`."""
    out, d, codex = review_repo(PASS)
    if armed:
        _git(out, "checkout", "-q", "main")
        (out / "docs/process/plan-structure.local.json").write_text(
            json.dumps({"plan_quality": {"attest_fixes": True}}))
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "arm attest_fixes")
        _git(out, "push", "-q", "origin", "main")
        _git(out, "checkout", "-q", "7-widget")
        _git(out, "merge", "-q", "--no-edit", "main")
        _git(out, "push", "-q", "origin", "7-widget")
    rec_model = d.cell_for(d.load_policy(out, harness="codex"), 2, "review").model
    monkeypatch.setenv("PROCESS_PHASE", "review")  # the Codex review session's own attest push
    d._report.write_report(out, "pushed", issue=7, note="", worker="7-widget", model=rec_model)
    monkeypatch.setenv("PROCESS_PHASE", "execute")
    rec = _run_review(out, d, codex)
    assert rec["model"] == rec_model
    rc = d.handoff(out, "7-widget")
    err = "".join(capsys.readouterr())
    journal = "\n".join(p.read_text() for p in (out / ".process-work/journal").glob("**/*.md"))
    lines = [ln for ln in journal.splitlines() if ln.startswith("REVIEW work=7")]
    if armed:
        assert rc == 0 and lines and "cross-model" in lines[-1], err
    else:  # the base: the review push counts as an author, so single-family without a skip
        assert rc != 0 and not lines and "declares single-family without a reason" in err, err



def test_a_remote_review_gets_no_delta(review_repo, monkeypatch):
    """Code review r3-5: a remote runner checks out the tip it finds, not a pinned commit — armed,
    a remote review hand-over chooses no `since` and its prompt names none (fail closed)."""
    out, d, _codex = review_repo(PASS)
    _blocked_then_fixed(out)
    _arm_parity(out)
    real_pp = d.phase_policy
    monkeypatch.setattr(d, "phase_policy", lambda policy, phase: {**real_pp(policy, phase), "remote": True})
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
    monkeypatch.setattr(d, "review_delta", lambda *a, **k: pytest.fail("a remote start chose a delta"))
    prompts = []
    real_prompt = d.prompt_for
    monkeypatch.setattr(d, "prompt_for", lambda *a, **k: prompts.append(k) or real_prompt(*a, **k))
    assert d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=True) == 0
    assert prompts and all("delta" not in k for k in prompts)
