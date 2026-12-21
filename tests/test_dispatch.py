import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from _helpers import init_repo


def _git(root: Path, *args: str):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True)


def _dispatch(out: Path, *args: str, env=None):
    return subprocess.run([sys.executable, str(out / "scripts/process/dispatch.py"), *args],
                          cwd=out, capture_output=True, text=True, env=env)


def _repo(out: Path) -> None:
    init_repo(out)


def _fake_command(out: Path, script: str) -> None:
    # the policy's command template points at a fake session: it records its
    # argv and env and sleeps, so start/list/stop can be observed
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    fake = out.parent / "fake-session.sh"
    fake.write_text("#!/bin/sh\n" + script)
    fake.chmod(0o755)
    data["command"] = f"{fake} --model {{model}} {{prompt}}"
    data["max_workers"] = 2
    pol.write_text(json.dumps(data))


def _fake_lane(out: Path, status: str) -> None:
    # the project's own lane tool: one status line per lane (scripts/lane.py)
    lane = out / "scripts" / "lane.py"
    lane.write_text(f"import sys\nprint({status!r})\n")


FULL_HELD = "scoped: free\nfull: held by pid 1 — test-boundary (train/x) since 09:28 (0 min)"


def _load_dispatch(out: Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("dispatch_under_test", out / "scripts/process/dispatch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LANE_TABLE = [
    (set(), {"plan": True, "execute": True, "review": True}),
    ({"full"}, {"plan": True, "execute": True, "review": True}),
    ({"scoped"}, {"plan": True, "execute": True, "review": True}),  # #177; execute: its tests queue, not its start
    ({"scoped", "full"}, {"plan": True, "execute": True, "review": True}),
    ({"gpu"}, {"plan": False, "execute": False, "review": False}),
    ({"scoped", "gpu"}, {"plan": False, "execute": False, "review": False}),
]


@pytest.fixture(scope="module")
def _dispatch_mod(render_ro):
    return _load_dispatch(render_ro({"project_name": "d", "modules": {}}))


@pytest.mark.parametrize("held,allowed", LANE_TABLE)
@pytest.mark.parametrize("phase", ["plan", "execute", "review", "brainstorm"])
def test_lane_rule_by_lane_and_phase(_dispatch_mod, held, allowed, phase):
    verdict = _dispatch_mod.lane_verdict(held, phase)
    assert (verdict is None) == allowed.get(phase, allowed["plan"]), verdict
    if verdict:
        assert phase in verdict and any(name in verdict for name in held)


def test_lane_status_is_parsed_line_by_line(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    d = _load_dispatch(out)
    _fake_lane(out, FULL_HELD)
    assert d.held_lanes(out) == {"full"}
    _fake_lane(out, "scoped: free\nfull: free — last held by nobody")  # a label is not a holder
    assert d.held_lanes(out) == set()


SCOPED_HELD = "scoped: held by pid 1 — pre-push (issue-9) since 09:28 (15 min)\nfull: free"


@pytest.mark.parametrize("lanes,lane", [(FULL_HELD, "full"), (SCOPED_HELD, "scoped")])
def test_a_held_test_lane_refuses_no_start(render, tmp_path, lanes, lane):
    # #177: a worker's pre-push holds `scoped`; plan and review are model-bound,
    # and an execute session's tests queue on the lane, its start does not
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    _fake_lane(out, lanes)
    r = _dispatch(out, "start", "--issue", "8", "--phase", "execute", "--branch", "b8")
    assert r.returncode == 0, r.stderr
    _dispatch(out, "stop", "b8", "--force")
    r = _dispatch(out, "start", "--issue", "8", "--phase", "plan", "--branch", "b8")
    assert r.returncode == 0, r.stderr
    _dispatch(out, "stop", "b8", "--force")


def test_policy_resolves_by_tier_and_phase(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    r = _dispatch(out, "policy", "--tier", "3")
    assert r.returncode == 0, r.stderr
    assert "plan: claude-opus-5" in r.stdout and "review: claude-opus-5 (xhigh)" in r.stdout
    assert "execute: claude-opus-5\n" in r.stdout  # a plain cell prints no effort
    r = _dispatch(out, "policy", "--tier", "1")
    assert "execute: claude-sonnet-5" in r.stdout
    r = _dispatch(out, "policy")  # no tier: default row
    assert "execute: claude-sonnet-5" in r.stdout and "plan: claude-opus-5" in r.stdout


def test_start_list_stop_lifecycle(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    marker = tmp_path / "seen"
    _fake_command(out, f'echo "$1 $2 phase=$PROCESS_PHASE worker=$PROCESS_WORKER model=$PROCESS_MODEL issue=$PROCESS_ISSUE" > {marker}\n'
                       f'printf "%s" "$3" > {marker}.prompt\nsleep 30\n')
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--tier", "2", "--title", "Login Flow!")
    assert r.returncode == 0, r.stderr
    assert "started plan for #7 on 7-login-flow with claude-opus-5" in r.stdout
    deadline = time.time() + 10
    while time.time() < deadline and (
            not marker.exists() or "\n" not in marker.read_text() or not marker.with_suffix(".prompt").exists()):
        time.sleep(0.1)
    seen = marker.read_text()
    assert "--model claude-opus-5" in seen and "phase=plan" in seen and "worker=7-login-flow" in seen
    prompt = (marker.with_suffix(".prompt")).read_text()
    assert "/plan" in prompt and "issue #7" in prompt and "report.py <state> --issue 7 --model claude-opus-5" in prompt
    wt = out.parent / "repo-7-login-flow"
    assert wt.is_dir() and _git(wt, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "7-login-flow"
    r = _dispatch(out, "list")
    assert "7-login-flow: plan #7 claude-opus-5" in r.stdout and "LIVE" in r.stdout
    # a second start on the same branch is refused; the cap holds
    assert _dispatch(out, "start", "--issue", "7", "--phase", "execute").returncode == 3
    assert _dispatch(out, "start", "--issue", "8", "--phase", "plan", "--branch", "b8").returncode == 0
    r = _dispatch(out, "start", "--issue", "9", "--phase", "plan", "--branch", "b9")
    assert r.returncode == 3 and "max_workers=2" in r.stderr
    # uncommitted work in the worktree: stop refuses without --force
    (wt / "draft.md").write_text("plan in progress")
    _git(wt, "add", "draft.md")
    r = _dispatch(out, "stop", "7-login-flow")
    assert r.returncode == 3 and "uncommitted or untracked work" in r.stderr
    _git(wt, "reset", "-q", "draft.md")
    r = _dispatch(out, "stop", "7-login-flow")  # untracked counts too
    assert r.returncode == 3 and "untracked" in r.stderr
    r = _dispatch(out, "stop", "7-login-flow", "--force")
    assert r.returncode == 0 and "stopped 7-login-flow" in r.stdout
    r = _dispatch(out, "list")
    assert "7-login-flow" not in r.stdout and "b8" in r.stdout
    # the next phase for #7 finds its branch again although the record is gone
    r = _dispatch(out, "start", "--issue", "7", "--phase", "execute", "--dry-run")
    assert r.returncode == 0 and "on 7-login-flow" in r.stdout
    # a record whose pid was recycled by another process is not "ours": stop refuses to kill
    rec_dir = Path(_git(out, "rev-parse", "--git-common-dir").stdout.strip())
    rec_dir = (rec_dir if rec_dir.is_absolute() else out / rec_dir) / "process-dispatch"
    rec = json.loads((rec_dir / "b8.json").read_text())
    rec["pid_start"] = "not-the-real-start"
    (rec_dir / "b8.json").write_text(json.dumps(rec))
    r = _dispatch(out, "stop", "b8", "--force")
    assert r.returncode == 0 and "gone" in r.stdout
    assert subprocess.run(["kill", "-0", str(rec["pid"])]).returncode == 0  # still running: not ours to kill
    os.killpg(os.getpgid(rec["pid"]), 15)
    # the forced stop reported idle for the worker
    t = json.loads(subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json"],
                                  cwd=out, capture_output=True, text=True).stdout)
    states = {x["worker"]: x["state"] for x in t["reports"]}
    assert states["7-login-flow"] == "idle"
    # stopping something dispatch did not start is refused
    assert _dispatch(out, "stop", "foreign").returncode == 2


def test_remote_phase_hands_over_without_a_worktree(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path.parent / f"{tmp_path.name}-origin.git"  # outside the rendered tree
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    marker = tmp_path / "handover"
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    cloud = out.parent / "start-cloud.sh"
    cloud.write_text(f'#!/bin/sh\nprintf "%s|%s|%s|%s|%s|%s" "$1" "$2" "$3" "$PROCESS_PHASE" "$4" "$PROCESS_EFFORT" > {marker}\necho session-abc\n')
    cloud.chmod(0o755)
    local = out.parent / "local.sh"
    local.write_text("#!/bin/sh\nsleep 30\n")
    local.chmod(0o755)
    data["command"] = f"{local} {{prompt}}"
    data["phases"] = {"review": {"command": f"{cloud} {{branch}} {{model}} {{prompt}} {{effort}}", "remote": True}}
    pol.write_text(json.dumps(data))
    # the branch must be on origin first — a review of unpushed work is nothing
    r = _dispatch(out, "start", "--issue", "4", "--phase", "review", "--branch", "b4")
    assert r.returncode == 3 and "not on origin" in r.stderr
    _git(out, "branch", "b4")
    _git(out, "push", "-q", "origin", "b4")
    r = _dispatch(out, "start", "--issue", "4", "--phase", "review", "--tier", "3", "--branch", "b4")
    assert r.returncode == 0, r.stderr
    assert "handed review for #4" in r.stdout and "session-abc" in r.stdout
    seen = marker.read_text().split("|")
    assert seen[0] == "b4" and seen[1] == "claude-opus-5" and seen[3] == "review"
    assert seen[4:] == ["xhigh", "xhigh"]  # the Tier 3 review cell's effort: argv and env
    assert "--sync" in seen[2] and "/review" in seen[2]
    # no environment to set by hand: the shell-form block forbids the variable a remote worker was told to set
    assert "PROCESS_REPORT_SYNC" not in seen[2] and "PROCESS_HOST" not in seen[2]
    assert "one simple command per Bash call" in seen[2]  # a remote Claude cell gets the block too
    assert not (out.parent / "repo-b4").exists()  # no local worktree for a remote phase
    r = _dispatch(out, "list")
    assert "b4: review #4" in r.stdout and "another host" in r.stdout and "REMOTE" in r.stdout
    # a remote record does not count against this host's cap; local phases keep the local command
    r = _dispatch(out, "start", "--issue", "5", "--phase", "plan", "--branch", "b5", "--dry-run")
    assert r.returncode == 0 and "local.sh" in r.stdout and "(remote, " not in r.stdout
    r = _dispatch(out, "stop", "b4")
    assert r.returncode == 0 and "another host" in r.stdout
    assert "b4" not in _dispatch(out, "list").stdout
    # a bad per-phase command is refused up front
    data["phases"] = {"review": {"command": "cloud-start only"}}
    pol.write_text(json.dumps(data))
    assert "{prompt}" in _dispatch(out, "policy").stderr


def test_remote_phase_skips_local_cap_and_lanes(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path.parent / f"{tmp_path.name}-origin.git"  # outside the rendered tree
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    marker = tmp_path / "handover"
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    cloud = out.parent / "start-cloud.sh"
    cloud.write_text(f'#!/bin/sh\necho "$PROCESS_PHASE" > {marker}\necho session-xyz\n')
    cloud.chmod(0o755)
    local = out.parent / "local.sh"
    local.write_text("#!/bin/sh\nsleep 30\n")
    local.chmod(0o755)
    data["command"] = f"{local} {{prompt}}"
    data["max_workers"] = 1
    data["phases"] = {"review": {"command": f"{cloud} {{prompt}}", "remote": True}}
    pol.write_text(json.dumps(data))
    assert _dispatch(out, "start", "--issue", "6", "--phase", "plan", "--branch", "b6").returncode == 0
    _git(out, "branch", "b7")
    _git(out, "push", "-q", "origin", "b7")
    _fake_lane(out, "scoped: held by pid 1 — x (y) since 09:00 (1 min)\nfull: free")
    # cap and lane refuse a local phase ...
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--branch", "b7")
    assert r.returncode == 3 and "max_workers=1" in r.stderr
    # ... but not a remote one: its load lies on the other host
    r = _dispatch(out, "start", "--issue", "7", "--phase", "review", "--branch", "b7")
    assert r.returncode == 0, r.stderr
    assert marker.read_text().strip() == "review"
    _dispatch(out, "stop", "b6", "--force")


def test_a_session_whose_phase_is_over_holds_no_slot(render, tmp_path):
    """Kenni #2414: a plan session that reported `planned` still counted
    against max_workers until somebody stopped it."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")  # max_workers=2
    try:
        for b in ("b1", "b2"):
            assert _dispatch(out, "start", "--issue", b[1:], "--phase", "plan", "--branch", b).returncode == 0
        r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--branch", "b3", "--dry-run")
        assert r.returncode == 3 and "max_workers=2" in r.stderr
        env = dict(os.environ, PROCESS_PHASE="plan")
        r = subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "planned", "--issue", "1",
                            "--worker", "b1", "--model", "m", "--force"], cwd=out, capture_output=True,
                           text=True, env=env)
        assert r.returncode == 0, r.stderr
        r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--branch", "b3", "--dry-run")
        assert r.returncode == 0, r.stderr
        # the same branch's live session still refuses, phase over or not
        r = _dispatch(out, "start", "--issue", "1", "--phase", "execute", "--branch", "b1", "--dry-run")
        assert r.returncode == 3 and "already has a live session" in r.stderr
    finally:
        for b in ("b1", "b2"):
            _dispatch(out, "stop", b, "--force")


def test_worktree_path_taken_by_a_foreign_directory_is_refused(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    (out.parent / "repo-b1").mkdir()
    (out.parent / "repo-b1" / "secret.txt").write_text("not a worktree")
    r = _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1")
    assert r.returncode != 0 and "not a worktree" in r.stderr
    assert (out.parent / "repo-b1" / "secret.txt").read_text() == "not a worktree"


def test_prompt_inside_a_token_and_env_stripped(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    marker = tmp_path / "seen"
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    fake = out.parent / "fake.sh"
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$2" > {marker}\necho "CC=${{CLAUDECODE:-unset}} CCE=${{CLAUDE_CODE_ENTRY:-unset}} $1" >> {marker}\nsleep 30\n')
    fake.chmod(0o755)
    data["command"] = f"{fake} --name={{branch}}-{{issue}} --prompt={{prompt}}"  # placeholders inside tokens
    pol.write_text(json.dumps(data))
    env = dict(os.environ, CLAUDECODE="1", CLAUDE_CODE_ENTRY="steward")
    r = _dispatch(out, "start", "--issue", "2", "--phase", "plan", "--branch", "b2", env=env)
    assert r.returncode == 0, r.stderr
    deadline = time.time() + 10
    while time.time() < deadline and not marker.exists():
        time.sleep(0.1)
    time.sleep(0.3)
    seen = marker.read_text()
    assert seen.startswith("--prompt=/plan issue #2") and "CC=unset CCE=unset --name=b2-2" in seen
    _dispatch(out, "stop", "b2", "--force")


@pytest.mark.parametrize("runner", ["detached", "tmux"])
def test_policy_env_reaches_the_worker_only(render, tmp_path, runner):
    # worker sessions run built-in subagents on a cheaper model; the
    # steward's own CLAUDE_CODE_* is still stripped, the policy's value wins
    if runner == "tmux" and shutil.which("tmux") is None:
        pytest.skip("tmux not installed")
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    marker = tmp_path / "seen"
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    fake = out.parent / "fake.sh"
    fake.write_text(f'#!/bin/sh\necho "SUB=${{CLAUDE_CODE_SUBAGENT_MODEL:-unset}} '
                    f'X=${{X_TOP:-unset}} CCE=${{CLAUDE_CODE_ENTRY:-unset}}" > {marker}\nsleep 30\n')
    fake.chmod(0o755)
    session = f"envtest{os.getpid()}"
    data.update({"command": f"{fake} {{prompt}}", "runner": runner, "tmux_session": session,
                 "env": {"CLAUDE_CODE_SUBAGENT_MODEL": "haiku", "X_TOP": "top"},
                 "phases": {"plan": {"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}}}})
    pol.write_text(json.dumps(data))
    env = dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="opus", CLAUDE_CODE_ENTRY="steward")
    try:
        r = _dispatch(out, "start", "--issue", "4", "--phase", "plan", "--branch", "b4", env=env)
        assert r.returncode == 0, r.stderr
        deadline = time.time() + 15
        while time.time() < deadline and not (marker.exists() and marker.read_text()):
            time.sleep(0.1)
        assert marker.read_text().strip() == "SUB=sonnet X=top CCE=unset"
    finally:
        _dispatch(out, "stop", "b4", "--force")
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def test_policy_env_must_not_set_process_vars(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["phases"] = {"review": {"env": {"PROCESS_PHASE": "x"}}}
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "policy")
    assert r.returncode != 0 and "PROCESS_*" in r.stderr
    data["phases"] = {}
    data["env"] = {"A": 1}
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "policy")
    assert r.returncode != 0 and "must map names to strings" in r.stderr

def test_dry_run_and_bad_policy(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    r = _dispatch(out, "start", "--issue", "3", "--phase", "review", "--tier", "3", "--dry-run")
    assert r.returncode == 0 and "would start review for #3" in r.stdout and "claude-opus-5 (xhigh)" in r.stdout
    assert "--effort=xhigh" in r.stdout  # the default command carries the cell's effort
    assert not (out.parent / "repo-issue-3").exists()
    pol = out / "docs/process/model-policy.json"
    pol.write_text('{"command": "claude -p"}')
    r = _dispatch(out, "policy")
    assert r.returncode != 0 and "{prompt}" in r.stderr


def test_dry_run_names_the_lane_rule(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_lane(out, FULL_HELD)
    r = _dispatch(out, "start", "--issue", "9", "--phase", "plan", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "lane rule" in r.stdout and "allowed" in r.stdout and "full" in r.stdout
    r = _dispatch(out, "start", "--issue", "9", "--phase", "execute", "--dry-run")
    assert r.returncode == 0, r.stderr  # a held test lane never refuses a start
    _fake_lane(out, "gpu: held by pid 1 — render (issue-9) since 09:28 (15 min)")
    r = _dispatch(out, "start", "--issue", "9", "--phase", "execute", "--dry-run")
    assert r.returncode == 3  # a refusal is never a green dry run
    assert "lane rule" in r.stderr and "refused" in r.stderr


def test_report_carries_model_and_kpis_cut_by_it(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {"telemetry": True}})
    _repo(out)
    _git(out, "branch", "w5")  # a worker is a branch (v2.97 B8)
    env = dict(os.environ, PROCESS_PHASE="execute")
    r = subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "pushed", "--issue", "5",
                        "--worker", "w5", "--model", "claude-sonnet-5", "--force"], cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 0
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    (j / "2026-09-21.md").write_text(
        "REVIEW work=5 tier=2 reviewer=fresh model=cross independence=bundle,non-implementing verdict=block round=1\n"
        "REVIEW work=5 tier=2 reviewer=fresh model=cross independence=bundle,non-implementing verdict=pass round=2\n")
    # a second report of the same phase does not count the rounds twice
    subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "done", "--issue", "5",
                    "--worker", "w5", "--model", "claude-sonnet-5"], cwd=out, capture_output=True, text=True, env=env)
    r = subprocess.run([sys.executable, str(out / "scripts/process/process_kpis.py"), "models"],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "execute" in r.stdout and "claude-sonnet-5" in r.stdout and "2.0 (1/1 pass)" in r.stdout
    assert "confidence: low" in r.stdout
    # a re-dispatch with another model supersedes: the last execute model owns the issue
    subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "pushed", "--issue", "5",
                    "--worker", "w5", "--model", "claude-opus-5", "--force"], cwd=out, capture_output=True, text=True, env=env)
    r = subprocess.run([sys.executable, str(out / "scripts/process/process_kpis.py"), "models"],
                       cwd=out, capture_output=True, text=True)
    assert "claude-opus-5" in r.stdout and "claude-sonnet-5" not in r.stdout
    # the effort is part of the cell: the same model at another effort is another row
    subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "pushed", "--issue", "5",
                    "--worker", "w5", "--model", "claude-opus-5", "--force"], cwd=out, capture_output=True, text=True,
                   env={**env, "PROCESS_EFFORT": "xhigh"})
    recs = [json.loads(x) for x in (out / ".git/process-tower/reports.jsonl").read_text().splitlines()]
    assert recs[-1]["effort"] == "xhigh" and "effort" not in recs[0]  # absent when unset: records unchanged
    r = subprocess.run([sys.executable, str(out / "scripts/process/process_kpis.py"), "models"],
                       cwd=out, capture_output=True, text=True)
    assert "claude-opus-5 (xhigh)" in r.stdout, r.stdout


def test_the_execution_mode_is_reported_and_kpis_cut_by_it(render, tmp_path):
    """Kenni backport II (E2): a packet's mode — delegated to a subagent or kept in the
    session — is measured, so delegating can be judged by the review rounds it costs."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {"telemetry": True}})
    _repo(out)
    kpis = [sys.executable, str(out / "scripts/process/process_kpis.py"), "execution"]
    r = subprocess.run(kpis, cwd=out, capture_output=True, text=True)
    assert r.returncode == 0 and "nothing measured yet" in r.stdout
    for worker in ("w5", "w6", "w7"):  # a worker is a branch (v2.97 B8)
        _git(out, "branch", worker)

    def rep(issue, mode):
        return subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "done", "--issue", str(issue),
                               "--worker", f"w{issue}", "--model", "claude-sonnet-5", "--execution", mode],
                              cwd=out, capture_output=True, text=True)
    assert rep(5, "delegate").returncode == 0
    assert rep(6, "retain-context").returncode == 0 and rep(6, "delegate").returncode == 0
    assert rep(7, "sometimes").returncode == 2  # only the two modes
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    (j / "2026-10-15.md").write_text(
        "REVIEW work=5 tier=2 reviewer=fresh model=cross independence=bundle,non-implementing verdict=block round=1\n"
        "REVIEW work=5 tier=2 reviewer=fresh model=cross independence=bundle,non-implementing verdict=pass round=2\n")
    r = subprocess.run(kpis, cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rows = {ln.split()[0]: ln.split() for ln in r.stdout.splitlines() if ln.startswith("  ") and ln.split()[0] in
            ("delegate", "retain-context", "mixed")}
    assert rows["delegate"][1:4] == ["1", "2.0", "1"] and rows["mixed"][1] == "1", r.stdout
    recs = [json.loads(x) for x in (out / ".git/process-tower/reports.jsonl").read_text().splitlines()]
    assert recs[0]["execution"] == "delegate"


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")
def test_stop_keeps_the_final_report_of_a_finished_phase(render, tmp_path):
    """Downstream: `dispatch stop` wrote `idle` over a review's `review-pass`, and
    three finished branches would have dropped out of the train. A session whose
    own final report ended its phase keeps it; one that did not gets `idle`."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    assert _dispatch(out, "start", "--issue", "5", "--phase", "review", "--branch", "b5").returncode == 0
    assert _dispatch(out, "start", "--issue", "6", "--phase", "plan", "--branch", "b6").returncode == 0
    time.sleep(1.1)  # the report's epoch is in seconds: after the start, not in its second
    subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "review-pass", "--issue", "5",
                    "--worker", "b5", "--model", "m"], cwd=out, check=True, capture_output=True)
    assert _dispatch(out, "stop", "b5", "--force").returncode == 0
    assert _dispatch(out, "stop", "b6", "--force").returncode == 0
    reports = _load_dispatch(out)._report.read_reports(out)
    last = {r["worker"]: r["state"] for r in reports}
    assert last["b5"] == "review-pass", reports
    assert last["b6"] == "idle", reports


def test_tmux_runner_starts_a_window_with_log_and_stops_it(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    fake = out.parent / "fake-interactive.sh"
    # an input line `say` can read: an unreadable one is no success (Kenni #2405)
    fake.write_text('#!/bin/sh\necho "hello from $PROCESS_WORKER phase=$PROCESS_PHASE"\necho "prompt-has-issue: $3"\n'
                    'while :; do printf "> "; read line || sleep 60; echo "got: $line"; done\n')
    fake.chmod(0o755)
    session = f"t{os.getpid()}"
    data.update({"command": f"{fake} --model {{model}} {{prompt}}", "runner": "tmux", "tmux_session": session})
    pol.write_text(json.dumps(data))
    try:
        r = _dispatch(out, "start", "--issue", "11", "--phase", "execute", "--tier", "2", "--branch", "w11")
        assert r.returncode == 0, r.stderr
        assert f"tmux {session}:w11" in r.stdout
        deadline = time.time() + 10
        text = ""
        while time.time() < deadline and "prompt-has-issue" not in text:
            time.sleep(0.2)
            text = _dispatch(out, "log", "w11", "--lines", "200").stdout  # the prompt wraps over many lines
        assert "hello from w11 phase=execute" in text and "issue #11" in text and "LIVE" not in text
        assert "— live" in text
        t = json.loads(subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json"],
                                      cwd=out, capture_output=True, text=True).stdout)
        s = next(x for x in t["sessions"] if x["branch"] == "w11")
        assert s["alive"] and s["state"] == "live" and s["where"] == f"tmux {session}:w11" and s["last_output"]
        # a line typed into the worker reaches its stdin
        r = _dispatch(out, "say", "w11", "DECISION 2026-09-22 owner: B — because cheaper")
        assert r.returncode == 0, r.stderr
        r = _dispatch(out, "stop", "w11")
        assert r.returncode == 0 and "stopped w11" in r.stdout
        assert subprocess.run(["tmux", "list-panes", "-t", f"{session}:w11"], capture_output=True).returncode != 0
        # a worker that exits by itself is DEAD, not live: the shell pid is not the worker
        fake.write_text('#!/bin/sh\necho "done quickly"\n')
        r = _dispatch(out, "start", "--issue", "12", "--phase", "execute", "--branch", "w12")
        assert r.returncode == 0, r.stderr
        deadline = time.time() + 10
        text = ""
        while time.time() < deadline and "dead" not in text:
            time.sleep(0.2)
            text = _dispatch(out, "list").stdout
        assert "w12" in text and "DEAD" in text and "done quickly" in text
        assert _dispatch(out, "say", "w12", "hello").returncode == 3
        r = _dispatch(out, "stop", "w12")
        assert r.returncode == 0 and "dead" in r.stdout
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")
def test_remote_phase_with_tmux_runner_hands_over_from_a_terminal(render, tmp_path):
    # a hand-over CLI that refuses to start without a terminal: the tmux runner
    # gives it one; a failed hand-over shows as FAILED, never as a running review
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path.parent / f"{tmp_path.name}-origin.git"  # outside the rendered tree
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "branch", "b6")
    _git(out, "push", "-q", "origin", "b6")
    cloud = out.parent / "cloud.sh"
    cloud.write_text('#!/bin/sh\nif [ -t 0 ]; then echo "cloud session started for $1"; sleep 30; '
                     'else echo "needs a terminal" >&2; exit 1; fi\n')
    cloud.chmod(0o755)
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    session = f"t-{os.getpid()}"
    data["tmux_session"] = session
    data["phases"] = {"review": {"command": f"{cloud} {{branch}} {{prompt}}", "remote": True, "runner": "tmux"}}
    pol.write_text(json.dumps(data))
    try:
        r = _dispatch(out, "start", "--issue", "6", "--phase", "review", "--branch", "b6")
        assert r.returncode == 0, r.stderr
        assert "from tmux" in r.stdout
        for _ in range(160):  # generous: a loaded CI host starts tmux panes slowly
            if "cloud session started for b6" in _dispatch(out, "log", "b6").stdout:
                break
            time.sleep(0.25)
        assert "cloud session started for b6" in _dispatch(out, "log", "b6").stdout
        assert "REMOTE (hand-over window live)" in _dispatch(out, "list").stdout
        # a hand-over that fails shows as such
        _dispatch(out, "stop", "b6")
        cloud.write_text('#!/bin/sh\necho "login required"; exit 4\n')
        r = _dispatch(out, "start", "--issue", "6", "--phase", "review", "--branch", "b6")
        assert r.returncode == 0, r.stderr
        for _ in range(160):  # generous: a loaded CI host starts tmux panes slowly
            if "HAND-OVER FAILED (exit 4)" in _dispatch(out, "list").stdout:
                break
            time.sleep(0.25)
        assert "HAND-OVER FAILED (exit 4)" in _dispatch(out, "list").stdout
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def test_remote_hand_over_names_the_session_it_started(render, tmp_path):
    # a starter that prints text, not JSON: the session id is read from that
    # text — by the policy's handover_id regex, else the first URL
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path.parent / f"{tmp_path.name}-origin.git"  # outside the rendered tree
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    for b in ("b7", "b8"):
        _git(out, "branch", b)
        _git(out, "push", "-q", "origin", b)
    cloud = out.parent / "cloud.sh"
    cloud.write_text('#!/bin/sh\necho "Starting cloud session..."\n'
                     'echo "Session session_01AbC started: https://claude.ai/code/session_01AbC"\n')
    cloud.chmod(0o755)
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["phases"] = {"review": {"command": f"{cloud} {{prompt}}", "remote": True}}
    pol.write_text(json.dumps(data))
    assert _dispatch(out, "start", "--issue", "7", "--phase", "review", "--branch", "b7").returncode == 0
    assert "session: https://claude.ai/code/session_01AbC" in _dispatch(out, "list").stdout
    data["phases"]["review"]["handover_id"] = r"Session (session_\w+) started"
    pol.write_text(json.dumps(data))
    assert _dispatch(out, "start", "--issue", "8", "--phase", "review", "--branch", "b8").returncode == 0
    listing = _dispatch(out, "list").stdout
    assert "b8" in listing and "session: session_01AbC" in listing
    assert "session session_01AbC" in _dispatch(out, "log", "b8").stdout
    data["phases"]["review"]["handover_id"] = "(unclosed"
    pol.write_text(json.dumps(data))
    assert "not a regex" in _dispatch(out, "policy").stderr


# --- say checks delivery; phases chain; the queue skips; workers run niced ---

class _Pane:
    """A fake tmux pane: send-keys are recorded, capture-pane shows `screens`
    one after the other (the last one repeats)."""

    def __init__(self, screens):
        self.screens, self.keys = list(screens), []

    def __call__(self, *args):
        if args[0] == "send-keys":
            self.keys.append(args[-1])
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[0] == "capture-pane":
            screen = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
            return subprocess.CompletedProcess(args, 0, screen, "")
        return subprocess.CompletedProcess(args, 0, "", "")


def _say_setup(render, tmp_path, monkeypatch, screens):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    pane = _Pane(screens)
    monkeypatch.setattr(mod, "_tmux", pane)
    monkeypatch.setattr(mod, "_sleep", lambda _s: None)
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (tmp_path / "r.json",
                                                              {"tmux_window": "@1", "state": "live"}))
    return out, mod, pane


BOX = "╭──────╮\n│ > {} │\n╰──────╯\n"


def test_say_presses_enter_again_until_the_text_left_the_input_line(render, tmp_path, monkeypatch):
    stuck, empty = BOX.format("Lane a is free for you"), BOX.format("")
    # before typing, typed before Enter, then the loop: two stuck screens, one empty
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [empty, stuck, stuck, stuck, empty])
    assert mod.say(out, "w1", "Lane a is free for you") == 0
    assert pane.keys == ["Lane a is free for you", "Enter", "Enter", "Enter"]


def test_say_fails_naming_the_branch_when_the_text_never_leaves(render, tmp_path, monkeypatch, capsys):
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [BOX.format(""), BOX.format("the train is through")])
    assert mod.say(out, "w1", "the train is through") == 4
    assert pane.keys.count("Enter") == 1 + mod.SAY_RETRIES
    assert "w1" in capsys.readouterr().err


def test_say_counts_a_queued_message_as_delivered(render, tmp_path, monkeypatch):
    # mid-turn: the harness shows the message above an empty input line
    screen = "> decision text\n  (queued)\n" + BOX.format("")
    # before typing, typed before Enter (refute v2.90: the text must show), then queued
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch,
                                [BOX.format(""), BOX.format("decision text"), screen])
    assert mod.say(out, "w1", "decision text") == 0
    assert pane.keys == ["decision text", "Enter"]


def test_say_fails_naming_the_branch_when_the_input_line_is_unreadable(render, tmp_path, monkeypatch, capsys):
    """Kenni #2405: a screen without a prompt line was "said" (exit 0) — here
    it turns unreadable only after Enter."""
    unreadable = "some output\nno prompt here\n"
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch,
                                [BOX.format(""), BOX.format("decision text"), unreadable])
    assert mod.say(out, "w1", "decision text") == 6
    err = capsys.readouterr().err
    assert "w1" in err and "input line unreadable" in err and "say_prompt" in err, err
    assert pane.keys == ["decision text", "Enter"]


def test_say_types_nothing_into_an_input_line_it_cannot_read(render, tmp_path, monkeypatch, capsys):
    """#390: typed blind, the text could sit unsent in the line."""
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, ["some output\nno prompt here\n"])
    assert mod.say(out, "w1", "decision text") == 6 and pane.keys == []
    err = capsys.readouterr().err
    assert "w1" in err and "input line unreadable — nothing typed" in err and "say_prompt" in err, err


def test_say_types_nothing_into_an_input_line_that_holds_text(render, tmp_path, monkeypatch, capsys):
    """#390: typed onto the owner's half-written line, Enter would send both."""
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [BOX.format("half a sentence")])
    assert mod.say(out, "w1", "decision text") == 7 and pane.keys == []
    err = capsys.readouterr().err
    assert "w1" in err and "input line holds text — nothing typed" in err, err


def test_say_clears_what_it_typed_when_the_line_turns_unreadable_before_enter(render, tmp_path, monkeypatch,
                                                                              capsys):
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [BOX.format(""), "busy\nno prompt here\n"])
    assert mod.say(out, "w1", "decision text") == 6
    assert pane.keys == ["decision text", "C-u"]  # cleared, never Enter
    err = capsys.readouterr().err
    assert "w1" in err and "not sent; cleared" in err, err


# #390 AC-2: the current Claude Code TUI, as a live worker's capture-pane shows
# it (masked) — `❯` and a no-break space, no side borders, between two rules
RULE = "─" * 58


def _tui(typed=""):
    return ("✻ xxxxxx xxx xx · xxxx x:xx xx\n"
            "                    xxx xxxx? /xxxxx xx xxxx · ✔ xxxxxx xxxxxxxxx\n"
            f"{RULE}\n❯\u00a0{typed}\n{RULE}\n"
            "  xxxxx ? · xx ?\n  ⏵⏵ xxxxxx xxxxx xx (xxxxx+xxx xx xxxxx) · ← x xxxxx\n")


def test_the_default_input_line_reads_the_current_tui(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    pattern = mod.prompt_pattern(out)

    def lines(screen):
        return [ln for ln in screen.splitlines() if ln.strip()]

    assert mod._input_line(lines(_tui()), pattern) == ""  # readable and empty
    assert mod._input_line(lines(_tui("half a sentence")), pattern) == "half a sentence"
    assert mod._input_line(lines(_tui("trailing\u00a0 ")), pattern) == "trailing"
    assert mod._input_line(lines(_tui().replace("\u00a0", " ")), pattern) == ""  # a plain space too
    assert mod._input_line(["> old style"], pattern) == "old style"  # `>` stays
    assert mod.dialog_line(lines(_tui()), pattern) is None  # the status lines are no dialog


def test_a_numbered_dialog_option_is_never_the_input_line(render, tmp_path, monkeypatch):
    dialog = ("❯\u00a0earlier message\nBash command\n  gh pr view 12\n"
              "Do you want to proceed?\n❯ 1. Yes\n  2. Yes, and don't ask again\n  3. No\n")
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [dialog])
    pattern = mod.prompt_pattern(out)
    screen = [ln for ln in dialog.splitlines() if ln.strip()]
    assert mod._input_line(screen, pattern) == "earlier message"  # not "1. Yes"
    assert mod.dialog_line(screen, pattern) == "Do you want to proceed?"
    assert mod.say(out, "w1", "go on") == 5 and pane.keys == []


def test_say_delivers_on_the_current_tui(render, tmp_path, monkeypatch):
    text = "DECISION owner: keep it"
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [_tui(), _tui(text), _tui()])
    assert mod.say(out, "w1", text) == 0 and pane.keys == [text, "Enter"]
    out2, mod2, pane2 = _say_setup(render, tmp_path / "b", monkeypatch, [_tui("owner typing")])
    assert mod2.say(out2, "w1", text) == 7 and pane2.keys == []


def test_drain_skips_a_refused_line_instead_of_waiting_on_it(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    for issue, phase in ((1, "execute"), (2, "plan"), (3, "review")):
        mod.queue_add(out, issue=issue, phase=phase, tier=2, branch=None)
    started = []

    def fake_start(root, *, issue, phase, **_kw):
        if phase == "execute":
            return 3  # a held lane refuses execute
        started.append((issue, phase))
        return 0

    monkeypatch.setattr(mod, "start", fake_start)
    mod.drain(out)
    assert started == [(2, "plan"), (3, "review")]
    assert [e["issue"] for e in mod.queue_load(out)] == [1]


def test_chain_moves_each_report_to_its_next_phase(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    recs = [
        {"branch": "a", "issue": 1, "tier": 2, "phase": "plan", "started": 1},
        {"branch": "b", "issue": 2, "tier": 2, "phase": "execute", "started": 1},
        {"branch": "c", "issue": 3, "tier": 2, "phase": "execute", "started": 1},
        {"branch": "d", "issue": 4, "tier": 2, "phase": "review", "started": 1},
        {"branch": "e", "issue": 5, "tier": 2, "phase": "review", "started": 1},
        {"branch": "f", "issue": 6, "tier": 2, "phase": "execute", "started": 1},
    ]
    reports = [{"worker": "a", "state": "planned", "epoch": 1}, {"worker": "b", "state": "pushed", "epoch": 1},
               {"worker": "c", "state": "pushed", "epoch": 1}, {"worker": "d", "state": "review-pass", "epoch": 1},
               {"worker": "e", "state": "review-pass", "epoch": 1}, {"worker": "f", "state": "blocked", "epoch": 1}]
    stopped, started = [], []
    monkeypatch.setattr(mod, "records", lambda root: recs)
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (None, next(r for r in recs if r["branch"] == b)))
    monkeypatch.setattr(mod, "plan_tier_on_origin", lambda root, b: None)
    monkeypatch.setattr(mod._report, "read_reports", lambda root, **_kw: reports)
    monkeypatch.setattr(mod, "new_code_on_origin", lambda root, b, **_kw: b == "b")  # c: an attestation only
    monkeypatch.setattr(mod, "work_complete_on_origin", lambda root, b: True)
    monkeypatch.setattr(mod, "_attested_origin_tip", lambda root, b: "d" * 40 if b == "d" else None)
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: stopped.append((b, kw.get("keep_report"))) or 0)
    monkeypatch.setattr(mod, "start", lambda root, *, issue, phase, **_kw: started.append((issue, phase)) or 0)
    mod.chain(out)
    assert stopped == [("a", True), ("b", True), ("d", True)]
    assert started == [(1, "execute"), (2, "review")]


def _origin_pair(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "t")
    (work / "a.py").write_text("a = 0\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-q", "origin", "main")
    _git(work, "fetch", "-q", "origin")
    _git(work, "checkout", "-q", "-b", "w")
    return work


def _commit_file(root, rel, text, msg):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", msg)


_REVIEW_LINE = "REVIEW work={} tier=3 reviewer=fresh model=cross independence=bundle,non-implementing verdict={} round={}"


@pytest.fixture
def offer_session(render, tmp_path, monkeypatch):
    out = render(tmp_path / "controller", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _commit_file(work, ".process-work/journal/review.md", _REVIEW_LINE.format("7", "pass", 1) + "\n", "attest")
    _git(work, "push", "-q", "origin", "w")
    tip = _git(work, "rev-parse", "HEAD").stdout.strip()
    # Chain still holds the real lock and reads the real origin, session and report.
    monkeypatch.setattr(mod, "auto_reap_worktrees", lambda *_a: [])
    monkeypatch.setattr(mod, "drain", lambda *_a: 0)

    def record(*, phase="review", state="review-pass", quick=False, plan_review=False, **extra):
        now = int(time.time())
        rec = {"branch": "w", "issue": 7, "tier": 1 if quick else 3, "phase": phase,
               "started": now, "quick": quick, "plan_review": plan_review, "worktree": str(work), **extra}
        mod._write_record(work, "w", rec)
        if state is not None:
            mod._report.write_report(work, state, issue=7, note="", worker="w", model="fixture")
        return rec

    return mod, work, tip, record


@pytest.mark.parametrize(("phase", "state", "quick", "plan_review", "offered", "stopped"), [
    ("execute", "review-pass", True, False, True, True),
    ("review", "review-pass", False, False, True, True),
    ("execute", "done", True, False, False, True),
    ("execute", "pushed", True, False, False, False),
    ("review", "review-pass", False, True, False, True),
])
def test_chain_offers_origin_confirmed_review_pass(
        offer_session, monkeypatch, capsys, phase, state, quick, plan_review, offered, stopped):
    """AC-4: only the two final review-pass paths offer the exact origin tip under the chain lock."""
    mod, work, tip, record = offer_session
    rec = record(phase=phase, state=state, quick=quick, plan_review=plan_review)
    events = []
    real_stop = mod.stop

    def offer(root, *, branch, tip):
        assert mod._load_record(work, "w")[1]["started"] == rec["started"]
        with pytest.raises(mod._ChainBusy), mod._ChainLock(work):
            pytest.fail("the offer ran outside the chain lock")
        events.append(("offer", root, branch, tip))
        return {"state": "comparison", "reason": "comparison enabled"}

    def stop(root, branch, *, force, keep_report, **kw):  # v2.142: `expect`, the judged run
        events.append(("stop", root, branch, force, keep_report))
        return real_stop(root, branch, force=force, keep_report=keep_report, **kw)

    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=offer))
    monkeypatch.setattr(mod, "stop", stop)
    monkeypatch.setattr(mod, "plan_review_state", lambda *_a, **_kw: (1, True))
    monkeypatch.setattr(mod, "plan_gates", lambda *_a: None)
    monkeypatch.setattr(mod, "second_lens", lambda *_a: (None, ""))
    assert mod.chain(work) == 0
    assert events == ([("offer", work, "w", tip)] if offered else []) + (
        [("stop", work, "w", False, True)] if stopped else [])
    assert (mod._load_record(work, "w") is None) is stopped
    assert ("train candidate" in capsys.readouterr().out) is offered


def test_ready_to_land_holds_on_a_trainless_review_pass(offer_session, monkeypatch, capsys):
    """AC-1 ready-to-land on a minimal render, through the real tick, offer and board: a review
    pass no active train takes holds once, keyed to the branch and the attested tip and naming
    the `finish` command [R]; it outlives the retired record and closes once the tip lands."""
    mod, work, tip, record = offer_session
    record()
    monkeypatch.setattr(mod, "watch_prompts", lambda *_a, **_kw: [])
    assert mod.autopilot(work) == 0
    assert mod._load_record(work, "w") is None  # the phase ended as before
    assert "train candidate" in capsys.readouterr().out
    mod.autopilot(work)  # the record is gone: the hold stays, nothing is added
    tower = subprocess.run([sys.executable, str(Path(mod.__file__).parent / "tower.py"), "--json",
                            "--section", "board"], cwd=work, capture_output=True, text=True, check=False)
    assert tower.returncode == 0, tower.stderr
    board = json.loads(tower.stdout)["board"]
    assert [(h["scope"], h["reason"]) for h in board] == [("ready:w", "ready-to-land")]
    assert board[0]["detail"]["tip"] == tip
    # a minimal project has no merge_suite: the command asks for the full-suite command
    command = f'cd {shlex.quote(str(work))} && uv run scripts/process/finish.py --apply --tests "<full-suite command>"'
    assert board[0]["detail"]["command"] == command
    assert "no merge_suite is configured" in board[0]["detail"]["why"]
    text = subprocess.run([sys.executable, str(Path(mod.__file__).parent / "tower.py")],
                          cwd=work, capture_output=True, text=True, check=False).stdout
    assert f"run: {command}" in text  # the text board shows the action too
    # with a merge_suite, `--tests` alone runs it
    (work / "docs/process").mkdir(parents=True, exist_ok=True)
    (work / "docs/process/testing.local.json").write_text(json.dumps({"merge_suite": "make test"}))
    assert mod._finish_command(work, {"worktree": str(work)})["command"] == (
        f"cd {shlex.quote(str(work))} && uv run scripts/process/finish.py --apply --tests")
    (work / "docs/process/testing.local.json").unlink()
    # landed (the tip is on the integration ref): the hold closes
    _git(work, "push", "-q", "origin", "w:main")
    _git(work, "fetch", "-q", "origin")
    mod.autopilot(work)
    assert mod.open_holds(work) == []


@pytest.mark.parametrize("newer", [
    _REVIEW_LINE.format("7", "block", 2),
    _REVIEW_LINE.format("7-plan", "pass", 1),
    _REVIEW_LINE.format("7", "block", 2) + "\n" + _REVIEW_LINE.format("9", "pass", 2),
    "UNRELATED",
])
def test_ready_to_land_needs_a_pass_at_the_offered_tip(offer_session, monkeypatch, capsys, newer):
    """A stale review-pass report whose tip since recorded a newer BLOCK (or only a plan-review
    pass) offers as before, but puts no `finish` command on the board."""
    mod, work, _tip, record = offer_session
    if newer == "UNRELATED":  # the tip records only another issue's pass (verify A2 finding 4)
        body = _REVIEW_LINE.format("8", "pass", 1) + "\n"
    else:
        body = _REVIEW_LINE.format("7", "pass", 1) + f"\n{newer}\n"
    _commit_file(work, ".process-work/journal/review.md", body, "newer")
    _git(work, "push", "-q", "origin", "w")
    record()
    monkeypatch.setattr(mod, "watch_prompts", lambda *_a, **_kw: [])
    assert mod.autopilot(work) == 0
    assert mod._load_record(work, "w") is None  # the legacy chain decision is unchanged
    assert "train candidate" in capsys.readouterr().out
    assert mod.open_holds(work) == []


def test_chain_missing_offer_keeps_legacy_transition(offer_session, monkeypatch, capsys):
    """AC-5: D can land before Z."""
    mod, work, _, record = offer_session
    record()
    monkeypatch.setitem(sys.modules, "train", SimpleNamespace())
    assert mod.chain(work) == 0
    assert mod._load_record(work, "w") is None
    assert mod._report.read_reports(work)[-1]["state"] == "review-pass"
    assert "train candidate" in capsys.readouterr().out


@pytest.mark.parametrize(("failure", "reason"), [
    ("refusal", "train is held"),
    ("none", "not callable"),
    ("non-callable", "not callable"),
    ("exception", "offer failed"),
    ("system exit", "offer exited"),
    ("import error", "import of train halted"),
    ("lookup error", "lookup failed"),
    ("not a dict", "invalid result"),
    ("unknown state", "invalid result"),
    ("missing reason", "invalid result"),
    ("non-string reason", "invalid result"),
])
def test_chain_notes_failed_offer_and_ends_the_phase(offer_session, monkeypatch, capsys, failure, reason):
    """AC-5 under L-Z3: the train only records a comparison, so a failed offer is a note —
    the review-pass session still ends its phase like the path before the train shipped."""
    mod, work, tip, record = offer_session
    record()
    calls = []

    def failed_offer(root, *, branch, tip):
        calls.append((root, branch, tip))
        if failure == "exception":
            raise RuntimeError("offer failed")
        if failure == "system exit":
            raise SystemExit("offer exited")
        return {
            "refusal": {"state": "refused", "reason": "train is held"},
            "not a dict": ["comparison", "list"],
            "unknown state": {"state": "accepted", "reason": ""},
            "missing reason": {"state": "comparison"},
            "non-string reason": {"state": "comparison", "reason": None},
        }[failure]

    class BrokenLookup:
        def __getattr__(self, _name):
            raise RuntimeError("lookup failed")

    module = {
        "none": SimpleNamespace(offer=None),
        "non-callable": SimpleNamespace(offer="offer"),
        "import error": None,
        "lookup error": BrokenLookup(),
    }.get(failure, SimpleNamespace(offer=failed_offer))
    monkeypatch.setitem(sys.modules, "train", module)
    assert mod.chain(work) == 0
    assert mod._load_record(work, "w") is None
    assert mod._report.read_reports(work)[-1]["state"] == "review-pass"
    output = capsys.readouterr()
    assert f"comparison not recorded for w at {tip}" in output.err and reason in output.err
    assert "train candidate" in output.out
    called = failure not in {"none", "non-callable", "import error", "lookup error"}
    assert calls == [(work, "w", tip)] * called


def _arm_record(work, text="{}"):
    path = Path(_git(work, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    path = path / "process-train" / "train-arm.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.mark.parametrize("arm", ["armed", "unknown", "raising", "no reader", "unreadable", "linked"])
def test_armed_offer_retry_keeps_exact_tip(offer_session, tmp_path, monkeypatch, capsys, arm):
    """AC-8: an armed or unknown train keeps a refused session; each tick retries its exact tip."""
    mod, work, tip, record = offer_session
    rec = record()
    path = _arm_record(work)
    if arm == "unreadable":
        path.unlink()
        path.parent.rmdir()
        path.parent.write_text("not a directory")
    if arm == "linked":  # the train reads a linked directory as unknown, never as absence
        path.unlink()
        path.parent.rmdir()
        (tmp_path / "elsewhere").mkdir()
        path.parent.symlink_to(tmp_path / "elsewhere")
    offers = []

    def offer(root, *, branch, tip, review=None):
        offers.append((branch, tip, review))
        return {"state": "refused", "reason": "train armed: no boarding authority yet"}

    def arm_hold(_root):
        if arm == "raising":
            raise RuntimeError("arm read failed")
        return True

    train = SimpleNamespace(offer=offer)
    if arm != "no reader":
        train.arm_hold = arm_hold
    monkeypatch.setitem(sys.modules, "train", train)
    monkeypatch.setattr(mod, "stop", lambda *_a, **_kw: pytest.fail("an armed refusal stopped the session"))
    assert mod.chain(work) == 0
    assert mod.chain(work) == 0
    assert offers == [("w", tip, None)] * 2
    assert mod._load_record(work, "w")[1] == {**rec, "state": "gone"}
    err = capsys.readouterr().err
    assert f"comparison not recorded for w at {tip}" in err and "kept for a retry" in err

    # A moved tip is no longer the attested origin head: the session waits, it is not offered.
    _commit_file(work, "a.py", "a = 1\n", "advance local branch")
    assert mod.chain(work) == 0
    assert len(offers) == 2 and mod._load_record(work, "w")[1]["started"] == rec["started"]


@pytest.mark.parametrize("outcome", ["boarded", "held"])
def test_armed_offer_outcome_keeps_the_session_with_its_reason(offer_session, monkeypatch, capsys, outcome):
    """AC-8: a decided armed offer keeps the record as evidence and shows held paths."""
    mod, work, tip, record = offer_session
    rec = record()
    _arm_record(work)
    proof = SimpleNamespace(tip=tip, work="w", identity=(("work", "w"), ("head", "base")))
    monkeypatch.setattr(mod, "phase_attestation", lambda root, r, t: proof, raising=False)
    offers = []

    def offer(root, *, branch, tip, review=None):
        offers.append(review)
        return {"state": "offered", "outcome": outcome, "reason": "protected history" if outcome == "held"
                else "boarded", **({"paths": ["db/migrations/1.sql"]} if outcome == "held" else {})}

    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=offer, arm_hold=lambda _r: True))
    monkeypatch.setattr(mod, "stop", lambda *_a, **_kw: pytest.fail("an armed outcome stopped the session"))
    assert mod.chain(work) == 0
    (review,) = offers
    assert review["session"]["started"] == rec["started"] and review["session"]["branch"] == "w"
    assert review["attestation"] == [["work", "w"], ["head", "base"]]
    assert mod._load_record(work, "w")[1] == {**rec, "state": "gone"}
    out = capsys.readouterr().out
    assert f"train offer for w at {tip} {outcome}" in out
    assert ("db/migrations/1.sql" in out) is (outcome == "held")
    assert "train candidate" not in out


def test_disarmed_offer_keeps_the_comparison_note_and_stop(offer_session, monkeypatch, capsys):
    """AC-8: a valid off decision keeps L-Z4: the refused offer is a note and the phase ends."""
    mod, work, tip, record = offer_session
    record()
    _arm_record(work)
    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(
        offer=lambda root, *, branch, tip: {"state": "refused", "reason": "busy"},
        arm_hold=lambda _r: False))
    assert mod.chain(work) == 0
    assert mod._load_record(work, "w") is None
    assert "train candidate" in capsys.readouterr().out


@pytest.mark.parametrize("guard", [
    "dry run", "unreachable origin", "tip mismatch", "not an attestation",
    "dirty", "replaced", "remote", "unknown", "no report",
])
def test_chain_does_not_offer_unconfirmed_review_pass(offer_session, monkeypatch, capsys, guard):
    """AC-6: the offer runs only after every existing chain guard permits stopping."""
    mod, work, _, record = offer_session
    rec = record(state=None if guard == "no report" else "review-pass",
                 remote=guard == "remote", **({"tmux_window": "%1"} if guard == "unknown" else {}))
    if guard == "unreachable origin":
        _git(work, "remote", "set-url", "origin", str(work / "absent.git"))
    elif guard == "tip mismatch":
        _commit_file(work, "a.py", "a = 1\n", "advance local branch")
    elif guard == "not an attestation":
        _commit_file(work, "a.py", "a = 1\n", "push code instead")
        _git(work, "push", "-q", "origin", "w")
    elif guard == "dirty":
        (work / "a.py").write_text("a = 1\n")
    elif guard == "replaced":
        is_attestation = mod._is_attestation

        def replace_session(root, tip):
            mod._write_record(work, "w", {**rec, "started": rec["started"] + 1})
            return is_attestation(root, tip)

        monkeypatch.setattr(mod, "_is_attestation", replace_session)
    elif guard == "unknown":
        monkeypatch.setattr(mod, "_pane_state", lambda *_a: "unknown")

    def unexpected(*_a, **_kw):
        pytest.fail(f"{guard} allowed an offer or stop")

    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=unexpected))
    monkeypatch.setattr(mod, "stop", unexpected)
    assert mod.chain(work, dry_run=guard == "dry run") == 0
    assert mod._load_record(work, "w") is not None
    if guard in ("dirty", "replaced", "dry run"):
        assert "train candidate" not in capsys.readouterr().out


@pytest.mark.parametrize("change", ["new start", "new process in same second"])
def test_chain_does_not_stop_a_replacement_created_during_offer(offer_session, monkeypatch, change):
    """AC-6: an offer can wait while an operator replaces the judged session."""
    mod, work, tip, record = offer_session
    rec = record(pid=0)
    if change == "new start":
        replacement = {**rec, "started": rec["started"] + 1}
    else:
        replacement = {**rec, "pid": 42, "pid_start": "fixture"}

    def offer(root, *, branch, tip: str):
        offered.append(tip)
        mod._write_record(root, branch, replacement)
        return {"state": "comparison", "reason": "comparison enabled"}

    def unexpected(*_a, **_kw):
        pytest.fail("the chain tried to stop a replacement session")

    offered = []
    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=offer))
    monkeypatch.setattr(mod, "stop", unexpected)
    assert mod.chain(work) == 0
    assert mod._load_record(work, "w")[1]["started"] == replacement["started"]
    assert offered == [tip]


def test_chain_does_not_stop_a_session_that_became_unknown_during_offer(offer_session, monkeypatch):
    """AC-6: the pane can become unknown during the offer without a record change."""
    mod, work, tip, record = offer_session
    rec = record(tmux_window="%1")
    monkeypatch.setattr(mod, "_pane_state", lambda _window: "live")

    def offer(root, *, branch, tip):
        offered.append(tip)
        assert mod._load_record(root, branch)[1]["state"] == "live"
        monkeypatch.setattr(mod, "_pane_state", lambda _window: "unknown")
        return {"state": "comparison", "reason": "comparison enabled"}

    def unexpected(*_a, **_kw):
        pytest.fail("the chain tried to stop an unknown session")

    offered = []
    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=offer))
    monkeypatch.setattr(mod, "stop", unexpected)
    assert mod.chain(work) == 0
    assert offered == [tip]
    assert mod._load_record(work, "w")[1] == {**rec, "state": "unknown"}


def test_new_code_on_origin_sees_past_bookkeeping_and_stops_at_the_attestation(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _commit_file(work, "a.py", "a = 1\n", "code")
    _git(work, "push", "-q", "origin", "w")
    assert mod.new_code_on_origin(work, "w")
    _commit_file(work, ".process-work/journal/j.md", "REVIEW …\n", "docs: attest")
    _git(work, "push", "-q", "origin", "w")
    assert not mod.new_code_on_origin(work, "w")  # an attestation-only push is no work for a review
    assert mod.attest_on_origin(work, "w")
    _commit_file(work, ".process-work/plans/p.md", "# plan\n", "plan note")
    _commit_file(work, "a.py", "a = 2\n", "more code")
    assert not mod.attest_on_origin(work, "w")  # local head moved past what origin holds
    _git(work, "push", "-q", "origin", "w")
    assert mod.new_code_on_origin(work, "w")


def test_local_workers_start_niced(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    if shutil.which("nice"):
        assert mod.niced({}, ["claude", "x"]) == ["nice", "-n", "10", "env", "claude", "x"]
        assert mod.niced({"worker_nice": 5}, ["claude"]) == ["nice", "-n", "5", "env", "claude"]
        assert mod.niced({"worker_nice": None}, ["c"]) == ["nice", "-n", "10", "env", "c"]
    assert mod.niced({"worker_nice": 0}, ["claude"]) == ["claude"]
    for bad in ("high", 5.9, True):
        with pytest.raises(SystemExit):
            mod.niced({"worker_nice": bad}, ["claude"])


# --- refute of the chain: each case a downstream way it went wrong ---


def test_a_queue_file_does_not_break_the_records(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    mod.queue_add(out, issue=1, phase="plan", tier=1, branch=None)
    assert mod.records(out) == []
    assert _dispatch(out, "list").returncode == 0


def test_chain_waits_for_open_tasks_and_ignores_old_reports(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    recs = [{"branch": "x", "issue": 1, "tier": 2, "phase": "execute", "started": 100},
            {"branch": "y", "issue": 2, "tier": 2, "phase": "plan", "started": 100},
            {"branch": "z", "issue": 3, "tier": 2, "phase": "plan", "started": 100, "state": "unknown"}]
    reports = [{"worker": "x", "state": "pushed", "epoch": 200},
               {"worker": "y", "state": "planned", "epoch": 50},    # from before this session
               {"worker": "z", "state": "planned", "epoch": 200}]   # tmux cannot be asked
    stopped = []
    monkeypatch.setattr(mod, "records", lambda root: recs)
    monkeypatch.setattr(mod._report, "read_reports", lambda root, **_kw: reports)
    monkeypatch.setattr(mod, "new_code_on_origin", lambda root, b, **_kw: True)
    monkeypatch.setattr(mod, "work_complete_on_origin", lambda root, b: False)  # first push, tasks open
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: stopped.append(b) or 0)
    monkeypatch.setattr(mod, "start", lambda root, **_kw: 0)
    mod.chain(out)
    assert stopped == [] and mod.queue_load(out) == []


def test_an_unknown_pane_is_not_stopped(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    rec = tmp_path / "rec.json"
    rec.write_text("{}")
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (rec, {"state": "unknown", "branch": b}))
    assert mod.stop(out, "w", force=False) == 3 and rec.exists()


def test_the_queue_keeps_one_line_per_issue_and_phase(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    mod.queue_add(out, issue=4, phase="execute", tier=None, branch=None)
    mod.queue_add(out, issue=4, phase="execute", tier=2, branch="issue-4")
    assert len(mod.queue_load(out)) == 1


def test_a_start_that_exits_does_not_wedge_the_queue(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    for issue in (10, 11, 12):
        mod.queue_add(out, issue=issue, phase="plan", tier=1, branch=None)

    def fake_start(root, *, issue, **_kw):
        if issue == 11:
            raise SystemExit("worktree path taken")
        return 0

    monkeypatch.setattr(mod, "start", fake_start)
    mod.drain(out)
    assert [e["issue"] for e in mod.queue_load(out)] == [11]


def test_two_drains_start_each_line_once_and_adds_are_not_lost(render, tmp_path, monkeypatch):
    import threading
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    for issue in range(5):
        mod.queue_add(out, issue=issue + 1, phase="plan", tier=1, branch=None)
    started, lock = [], threading.Lock()

    def slow_start(root, *, issue, **_kw):
        time.sleep(0.05)
        with lock:
            started.append(issue)
        return 0

    monkeypatch.setattr(mod, "start", slow_start)
    threads = [threading.Thread(target=mod.drain, args=(out,)) for _ in range(2)]
    threads += [threading.Thread(target=mod.queue_add, args=(out,),
                                 kwargs={"issue": 100 + i, "phase": "review", "tier": 2, "branch": None})
                for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(started) == sorted(set(started))  # nothing started twice
    left = {e["issue"] for e in mod.queue_load(out)}
    assert all(i in set(started) | left for i in range(100, 120))  # no add lost


def test_a_corrupt_queue_is_kept_aside_not_dropped(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    q = mod._queue_path(out)
    q.write_text("{not json")
    original = q.read_bytes()
    with pytest.raises(SystemExit, match="queue unknown"):
        mod.queue_load(out)
    assert q.read_bytes() == original
    assert mod.queue_load(out, read_only=True) == []
    q.write_text(json.dumps([{"issue": "abc", "phase": "plan"}, {"issue": 2, "phase": "plan", "tier": "zz"},
                             {"issue": 3, "phase": "plan", "branch": 5}, {"issue": 4, "phase": "plan"}]))
    original = q.read_bytes()
    with pytest.raises(SystemExit, match="invalid row 1"):
        mod.queue_load(out)
    assert q.read_bytes() == original
    assert [e["issue"] for e in mod.queue_load(out, read_only=True)] == [4]


def test_a_journal_note_is_no_attestation_and_a_merge_counts_its_own_code(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _commit_file(work, "a.py", "a = 1\n", "code")
    _commit_file(work, ".process-work/journal/j.md", "why I chose X\n", "journal note mid-work")
    _git(work, "push", "-q", "origin", "w")
    assert mod.new_code_on_origin(work, "w")
    _commit_file(work, ".process-work/journal/j.md", "why I chose X\nREVIEW work=w verdict=pass\n", "attest")
    _git(work, "push", "-q", "origin", "w")
    assert mod.new_code_on_origin(work, "w") is False
    # a merge whose conflict resolution writes code after the attestation
    _git(work, "checkout", "-q", "-b", "side", "main")
    _commit_file(work, "a.py", "a = 'side'\n", "side")
    _git(work, "checkout", "-q", "w")
    subprocess.run(["git", "merge", "-q", "--no-edit", "side"], cwd=work, capture_output=True)
    (work / "a.py").write_text("a = 'resolved'\n")
    _git(work, "commit", "-q", "-am", "merge side")
    _git(work, "push", "-q", "origin", "w")
    assert mod.new_code_on_origin(work, "w")
    assert mod.new_code_on_origin(work, "nosuch") is None


def test_open_tasks_on_origin_mean_the_work_is_not_done(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _commit_file(work, ".process-work/plans/2026-01-01-w.md", "# w\n\n- [x] one\n- [ ] two\n", "plan")
    _git(work, "push", "-q", "origin", "w")
    assert mod.work_complete_on_origin(work, "w") is False
    _commit_file(work, ".process-work/plans/2026-01-01-w.md", "# w\n\n- [x] one\n- [x] two\n", "done")
    _git(work, "push", "-q", "origin", "w")
    assert mod.work_complete_on_origin(work, "w") is True


def test_origin_is_asked_for_exactly_this_branch(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _git(work, "push", "-q", "origin", "HEAD:refs/heads/feat/w")
    assert mod._remote_head(work, "w") == ""
    _git(work, "push", "-q", "origin", "w")
    assert mod._remote_head(work, "w") == _git(work, "rev-parse", "w").stdout.strip()


def test_say_finds_a_long_wrapped_input_and_a_pasted_placeholder(render, tmp_path, monkeypatch):
    long = "x" * 900
    wrapped = "> earlier message\n" + "│ > " + long[:70] + " │\n" + "".join(f"│ {long[i:i + 70]} │\n"
                                                                     for i in range(70, 900, 70))
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [BOX.format(""), wrapped])
    assert mod.say(out, "w1", long) == 4
    out2, mod2, _pane = _say_setup(render, tmp_path / "b", monkeypatch,
                                   [BOX.format(""), BOX.format("[Pasted text #1 +3 lines]")])
    assert mod2.say(out2, "w1", "a\nb\nc") == 4


def test_a_say_prompt_without_a_group_falls_back(render, tmp_path, monkeypatch):
    out, mod, _pane = _say_setup(render, tmp_path, monkeypatch, ["> \n", "> hello\n", "> \n"])
    monkeypatch.setattr(mod, "load_policy", lambda root, **_k: {"say_prompt": "^>"})
    assert mod.say(out, "w1", "hello") == 0


def test_a_missing_harness_is_a_refusal_and_assignments_survive_nice(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    assert mod.runnable(["no-such-harness-xyz", "p"]) is not None
    assert mod.runnable(["FOO=bar", "sh", "-c", "true"]) is None
    assert mod.runnable(["/nonexistent/claude"]) is not None
    if shutil.which("nice"):
        argv = mod.niced({}, ["FOO=bar", "sh", "-c", 'test "$FOO" = bar'])
        assert subprocess.run(argv).returncode == 0


# --- second refute of the chain ---


def test_say_never_types_or_presses_enter_into_a_dialog(render, tmp_path, monkeypatch):
    dialog = "> earlier\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n"
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [dialog])
    assert mod.say(out, "w1", "1 more thing: stop") == 5 and pane.keys == []  # open before: nothing typed
    typed_then_dialog = BOX.format("run it") + "Do you want to proceed?\n❯ 1. Yes\n"
    out2, mod2, pane2 = _say_setup(render, tmp_path / "b", monkeypatch,
                                   [BOX.format(""), BOX.format("run it"), typed_then_dialog])
    assert mod2.say(out2, "w1", "run it") == 5 and pane2.keys == ["run it", "Enter"]  # no extra Enter
    delivered = "> Do you want to know more?\n" + BOX.format("")
    out3, mod3, _p3 = _say_setup(render, tmp_path / "c", monkeypatch,
                                 [BOX.format(""), BOX.format("Do you want to know more?"), delivered])
    assert mod3.say(out3, "w1", "Do you want to know more?") == 0  # delivered text is no dialog


def test_work_complete_reads_only_the_branchs_own_plan_and_skips_fenced_examples(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _git(work, "checkout", "-q", "main")
    _commit_file(work, ".process-work/plans/2026-01-01-other.md", "# other\n\n- [ ] not mine\n", "other plan")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "fetch", "-q", "origin")
    _git(work, "checkout", "-q", "w")
    _git(work, "merge", "-q", "--no-edit", "main")
    _commit_file(work, ".process-work/plans/2026-01-01-other.md", "# other\n\n- [ ] not mine\n- note\n", "touch")
    _commit_file(work, ".process-work/plans/2026-01-02-w.md",
                 "# w\n\ntier: 3\n\n- [x] done\n\n```\n- [ ] an example\n```\n", "own plan")
    _git(work, "push", "-q", "origin", "w")
    assert mod.work_complete_on_origin(work, "w") is True
    assert mod.plan_tier_on_origin(work, "w") == 3


def test_chain_does_not_stop_a_session_that_changed_since_it_was_judged(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    judged = [{"branch": "a", "issue": 1, "tier": 2, "phase": "plan", "started": 1}]
    now = {"branch": "a", "issue": 1, "tier": 2, "phase": "execute", "started": 5}  # restarted meanwhile
    stopped = []
    monkeypatch.setattr(mod, "records", lambda root: judged)
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (None, now))
    monkeypatch.setattr(mod._report, "read_reports",
                        lambda root, **_kw: [{"worker": "a", "state": "planned", "epoch": 3}])
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: stopped.append(b) or 0)
    monkeypatch.setattr(mod, "start", lambda root, **_kw: 0)
    mod.chain(out)
    assert stopped == []


def test_queue_lines_are_strict_and_a_branch_named_queue_does_not_collide(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    q = mod._queue_path(out)
    q.write_text(json.dumps([{"issue": True, "phase": "plan"}, {"issue": 7.9, "phase": "plan"},
                             {"issue": "8", "phase": "plan"}]))
    original = q.read_bytes()
    with pytest.raises(SystemExit, match="invalid row 1"):
        mod.queue_load(out)
    assert q.read_bytes() == original
    assert [e["issue"] for e in mod.queue_load(out, read_only=True)] == [8]
    q.write_text(json.dumps({"not": "a list"}))
    original = q.read_bytes()
    with pytest.raises(SystemExit, match="expected a list"):
        mod.queue_load(out)
    assert q.read_bytes() == original
    assert mod._record_path(out, "queue") != q
    rec = mod._record_path(out, "queue")
    rec.write_text(json.dumps({"branch": "queue", "issue": 1, "phase": "plan", "pid": 0}))
    assert [r["branch"] for r in mod.records(out)] == ["queue"]  # a branch named queue is a record


def test_a_bulleted_review_line_is_an_attestation(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _commit_file(work, "a.py", "a = 1\n", "code")
    _commit_file(work, ".process-work/journal/j.md", "- REVIEW work=w verdict=pass\n", "attest")
    _git(work, "push", "-q", "origin", "w")
    assert mod.new_code_on_origin(work, "w") is False and mod.attest_on_origin(work, "w")


def test_say_answers_a_question_asked_in_prose(render, tmp_path, monkeypatch):
    question = "● Do you want to keep the old API or drop it?\n" + BOX.format("")
    typed = "● Do you want to keep the old API or drop it?\n" + BOX.format("keep it")
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [question, typed, question])
    assert mod.say(out, "w1", "keep it") == 0 and pane.keys == ["keep it", "Enter"]


def test_an_archived_foreign_plan_is_not_the_branchs_own(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)
    _git(work, "checkout", "-q", "main")
    _commit_file(work, ".process-work/plans/2026-01-01-other.md", "# other\n\ntier: 3\nissue: #5\n\n- [ ] open\n", "x")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "fetch", "-q", "origin")
    _git(work, "checkout", "-q", "w")
    _git(work, "merge", "-q", "--no-edit", "main")
    (work / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    _git(work, "mv", ".process-work/plans/2026-01-01-other.md", ".process-work/plans/archive/2026-01-01-other.md")
    _commit_file(work, ".process-work/plans/2026-01-02-w.md", "# w\n\ntier: 1\nissue: #6\n\n- [x] done\n", "own")
    _git(work, "push", "-q", "origin", "w")
    assert mod.work_complete_on_origin(work, "w") is True and mod.plan_tier_on_origin(work, "w") == 1


# --- the start prompt names the steward as decision partner ---

def test_the_start_prompt_names_the_steward_and_the_execute_duties(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    for phase in ("plan", "execute", "review"):
        text = mod.prompt_for(phase, 7, 2, "7-work", "m")
        assert "Your decision partner is the steward, not the owner" in text, phase
        assert "DECISION NEEDED" in text and "report.py blocked" in text and "never a question in chat" in text
        assert "report.py blocked --class decision" in text and "non-empty note" in text
        assert "reach the steward live" not in text
    execute = mod.prompt_for("execute", 7, 2, "7-work", "m")
    assert "ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sites> — <tests>" in execute
    assert "attest.py --dry-run" in execute and "The duties before `pushed` are in /execute" in execute
    live = mod.prompt_for("plan", 7, 2, "7-work", "m", channel="SendMessage to 'steward'")
    assert "reach the steward live via SendMessage to 'steward'" in live


def test_the_policy_decision_channel_reaches_the_prompt(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    seen = []
    monkeypatch.setattr(mod, "prompt_for", lambda *a, **k: seen.append(k.get("channel")) or "p")
    for channel, expected in (("SendMessage to 'steward'", "SendMessage to 'steward'"), ("  ", None), (7, None)):
        policy = json.loads((out / "docs/process/model-policy.json").read_text())
        policy["decision_channel"] = channel
        monkeypatch.setattr(mod, "load_policy", lambda _root, p=policy, **_k: p)
        mod.start(out, issue=7, phase="plan", tier=2, branch="7-work", title=None, dry_run=True)
        assert seen[-1] == expected, channel


def test_a_codex_cell_gets_no_live_channel_and_reports_instead_of_attesting(render, tmp_path, monkeypatch, capsys):
    """#175: a Codex review cell was told to use the steward's SendMessage
    channel and to run attest.py — neither exists in its read-only sandbox."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    policy = json.loads((out / "docs/process/model-policy.json").read_text())
    policy["decision_channel"] = "SendMessage to 'steward'"
    policy["tiers"]["3"]["review"] = {"model": "gpt-x", "command": "codex exec --model {model} --sandbox read-only {prompt}"}
    monkeypatch.setattr(mod, "load_policy", lambda _root, **_k: policy)
    monkeypatch.setattr(mod, "runnable", lambda _argv: None)
    seen = []
    real = mod.build_argv
    monkeypatch.setattr(mod, "build_argv", lambda pol, model, prompt, *a, **k: seen.append(prompt) or real(pol, model, prompt, *a, **k))
    assert mod.start(out, issue=7, phase="review", tier=3, branch="7-work", title=None, dry_run=True) == 0
    prompt = seen[-1]
    assert "SendMessage" not in prompt
    assert "do not run attest.py or git" in prompt and "--model gpt-x" in prompt and "attest the REVIEW line" not in prompt
    # #225: the steward's attest refuses a report without one line per criterion
    assert "`AC-<id>: <path>::<test>`" in prompt and "`AC-<id>: unproven`" in prompt
    # v2.119 U (#498): the reviewer writes the usability block the bundle asks for
    assert "`UX`/`SCREEN`/`DELTA`/`Usability:` lines when the bundle's UI section asks for them" in prompt
    assert "decision_channel omitted: `codex` cell has no live channel" in capsys.readouterr().out
    # the Claude cell keeps both
    assert mod.start(out, issue=7, phase="review", tier=2, branch="7-work", title=None, dry_run=True) == 0
    assert "SendMessage to 'steward'" in seen[-1] and "attest the REVIEW line" in seen[-1]
    assert "asks for `UX`/`SCREEN`/`DELTA`/`Usability:` lines, write them into your review report" in seen[-1]


# --- #323: the shell-form block, so the permission allowlist can match a worker's commands ---

def _started_prompts(mod, monkeypatch) -> list[str]:
    seen: list[str] = []
    real = mod.build_argv
    monkeypatch.setattr(mod, "build_argv",
                        lambda pol, model, prompt, *a, **k: seen.append(prompt) or real(pol, model, prompt, *a, **k))
    return seen


def test_the_shell_form_block_names_what_the_allowlist_cannot_match(render, tmp_path):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    for phrase in ("one simple command per Bash call", "shell variables", "`${…}`", "`$(…)`", "backticks",
                   "brace groups", "subshells", "`eval`", "Write/Edit", "redirection", "`tee`", "heredoc",
                   "Read/Grep/Glob"):
        assert phrase in mod.SHELL_FORM, phrase
    # fix round 1: input redirection (`<`) writes nothing — the rule is about writing files
    assert "never write files via output redirection, `tee` or a heredoc" in mod.SHELL_FORM
    assert "never an `until …; do sleep …; done` loop" in mod.SHELL_FORM  # #377: a wait is one command


def test_a_codex_command_cell_of_the_claude_policy_gets_no_shell_form_block(render, tmp_path, monkeypatch):
    """Fix round 1: the documented cross-model cell (`codex exec … --sandbox read-only`) runs
    Codex in its own sandbox, even under the Claude policy — Write/Edit rules are not its tools."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    policy = json.loads((out / "docs/process/model-policy.json").read_text())
    policy["tiers"]["3"]["review"] = {"model": "gpt-x",
                                      "command": "codex exec --model {model} --sandbox read-only {prompt}"}
    monkeypatch.setattr(mod, "load_policy", lambda _root, **_k: policy)
    monkeypatch.setattr(mod, "runnable", lambda _argv: None)
    seen = _started_prompts(mod, monkeypatch)
    assert mod.start(out, issue=7, phase="review", tier=3, branch="7-work", title=None, dry_run=True) == 0
    assert mod.SHELL_FORM not in seen[-1]
    assert mod.start(out, issue=7, phase="review", tier=2, branch="7-work", title=None, dry_run=True) == 0
    assert seen[-1].endswith("\n\n" + mod.SHELL_FORM)  # the Claude cell keeps it


def test_every_claude_phase_prompt_ends_with_the_shell_form_block(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 2, plan_pass=True)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    seen = _started_prompts(mod, monkeypatch)
    for phase in ("brainstorm", "plan", "execute", "review"):
        assert mod.start(out, issue=7, phase=phase, tier=2, branch="b", title=None, dry_run=True) == 0, phase
        assert seen[-1].endswith("\n\n" + mod.SHELL_FORM), phase  # after the drift note, the last word


def test_a_claude_cell_started_through_npx_gets_the_shell_form_block(render, tmp_path, monkeypatch):
    # the block follows the policy, not the command's first word (`npx claude …`, `env X=1 claude …`)
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    policy = json.loads((out / "docs/process/model-policy.json").read_text())
    policy["tiers"]["2"]["plan"] = {"model": "m", "command": "npx claude --model {model} {prompt}"}
    monkeypatch.setattr(mod, "load_policy", lambda _root, **_k: policy)
    monkeypatch.setattr(mod, "runnable", lambda _argv: None)
    seen = _started_prompts(mod, monkeypatch)
    assert mod.start(out, issue=7, phase="plan", tier=2, branch="7-work", title=None, dry_run=True) == 0
    assert mod.SHELL_FORM in seen[-1]


@pytest.mark.parametrize("value", ["", "Own shell rules: one command per call."])
def test_the_local_policy_replaces_or_drops_the_shell_form_block(render, tmp_path, monkeypatch, value):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    (out / mod.LOCAL_POLICY).write_text(json.dumps({"worker_shell_form": value}))
    seen = _started_prompts(mod, monkeypatch)
    assert mod.start(out, issue=7, phase="plan", tier=2, branch="7-work", title=None, dry_run=True) == 0
    assert mod.SHELL_FORM not in seen[-1]
    if value:
        assert seen[-1].endswith("\n\n" + value)
    else:
        assert not seen[-1].endswith("\n\n")


@pytest.mark.parametrize("value", [None, 7, ["one command"], {"text": "x"}, True])
def test_a_shell_form_that_is_no_string_is_refused(render, tmp_path, value):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    (out / mod.LOCAL_POLICY).write_text(json.dumps({"worker_shell_form": value}))
    with pytest.raises(SystemExit, match="worker_shell_form"):
        mod.load_policy(out)


def test_the_shell_form_block_survives_build_argv_unchanged(render, tmp_path):
    # the substitution also runs over the inserted prompt: the block names none of its keys
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    for key in ("{model}", "{branch}", "{issue}", "{effort}", "{prompt}"):
        assert key not in mod.SHELL_FORM, key
    policy = mod.load_policy(out)
    prompt = "/plan issue #7" + "\n\n" + mod.SHELL_FORM
    argv = mod.build_argv(policy, "m", prompt, "7-work", 7, "plan", "high",
                          "claude --model {model} --remote-control={branch} --effort {effort} {prompt}")
    assert argv[-1] == prompt


# --- the session's own report, and whether its phase is over: one answer for chain and tower ---

def test_a_report_from_before_the_session_is_not_its_word(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    rec = {"branch": "7-work", "started": 100}
    reports = [{"worker": "7-work", "state": "planned", "epoch": 50},
               {"worker": "other", "state": "blocked", "epoch": 200}]
    assert mod.session_report(rec, reports) is None
    reports.append({"worker": "7-work", "state": "pushed", "epoch": 120})
    reports.append({"worker": "7-work", "state": "blocked", "epoch": 110})
    assert mod.session_report(rec, reports)["state"] == "pushed"


def test_phase_over_follows_each_phase_and_the_tasks_on_origin(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)

    def over(phase, state):
        return mod.phase_over(out, {"branch": "7-work", "phase": phase}, {"state": state} if state else None)

    assert over("plan", "planned") and over("review", "review-pass") and over("review", "blocked")
    assert over("execute", "done") and over("plan", "idle")
    assert not over("plan", None) and not over("execute", "blocked") and not over("plan", "pushed")
    for done, expected in ((True, True), (False, False), (None, None)):
        monkeypatch.setattr(mod, "work_complete_on_origin", lambda _root, _b, _local=False, d=done: d)
        assert over("execute", "pushed") is expected, done


def test_of_two_reports_in_one_second_the_later_line_wins(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    reports = [{"worker": "7-work", "state": "pushed", "epoch": 150}, {"worker": "7-work", "state": "done", "epoch": 150}]
    assert mod.session_report({"branch": "7-work", "started": 100}, reports)["state"] == "done"


def test_phase_over_reads_the_local_branch_without_origin_and_says_unknown_when_it_cannot_tell(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "config", k, v], cwd=out, check=True)
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=out, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=out, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "7-work"], cwd=out, check=True)
    plan = out / ".process-work/plans/2026-09-29-work.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Work\n\ntier: 2\nissue: #7\n\n- [x] one\n- [ ] two\n")
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "plan"], cwd=out, check=True)
    mod = _load_dispatch(out)
    rec, rep = {"branch": "7-work", "phase": "execute"}, {"state": "pushed"}

    def fetched():  # what `git push` / `git fetch` leave: origin's tip as last seen
        subprocess.run(["git", "update-ref", "refs/remotes/origin/7-work", "HEAD"], cwd=out, check=True)

    assert mod.phase_over(out, rec, rep, local=True) is None  # never pushed: cannot be told
    fetched()
    assert mod.phase_over(out, rec, rep, local=True) is False  # an open task on origin
    plan.write_text(plan.read_text().replace("- [ ] two", "- [x] two"))
    subprocess.run(["git", "commit", "-q", "-am", "done"], cwd=out, check=True)
    # ticked but not pushed: origin still has the open task, as chain sees it
    assert mod.phase_over(out, rec, rep, local=True) is False
    fetched()
    assert mod.phase_over(out, rec, rep, local=True) is True
    assert mod.phase_over(out, rec, rep) is None  # live origin cannot be asked here: unknown


# --- the merge guard's side of dispatch (merge_route.py) ------------------------------

@pytest.mark.parametrize("phase", ["plan", "review"])
@pytest.mark.parametrize("remote", [False, True])
def test_plan_and_review_prompts_forbid_the_push_to_main(render, tmp_path, phase, remote):
    # a supplement, not the enforcement (the pre-push hook is): observed downstream, a
    # review prompt that only said "never fix code" ended with its branch pushed to main
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    text = mod.prompt_for(phase, 7, 2, "7-work", "m", remote=remote)
    assert "never push to main" in text and "Push only branch `7-work`" in text


def test_the_execute_prompt_keeps_the_merge_tail_open(render, tmp_path):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    assert "never push to main" not in mod.prompt_for("execute", 7, 2, "7-work", "m")


def test_a_record_is_replaced_in_one_step(render, tmp_path, monkeypatch):
    # the guard reads the records while a dispatch may be writing one: a half file
    # must never be what it sees, and a failed write leaves the old record whole
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    mod._write_record(out, "7-work", {"branch": "7-work", "phase": "review", "pid": 1})
    folder = out / ".git" / "process-dispatch"
    assert [p.name for p in folder.iterdir()] == ["7-work.json"]

    def broken(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(mod.os, "replace", broken)
    with pytest.raises(OSError):
        mod._write_record(out, "7-work", {"branch": "7-work", "phase": "execute", "pid": 2})
    assert [p.name for p in folder.iterdir()] == ["7-work.json"]
    assert json.loads((folder / "7-work.json").read_text())["phase"] == "review"


def test_session_pid_is_the_worker_or_the_pane(render, tmp_path, monkeypatch):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    assert mod.session_pid({"pid": 4242}) == 4242
    assert mod.session_pid({"remote": True}) == 0
    assert mod.session_pid({"pid": "junk"}) == 0
    monkeypatch.setattr(mod, "_tmux", lambda *a: subprocess.CompletedProcess(a, 0, "777\n", ""))
    assert mod.session_pid({"tmux_window": "@3", "pid": 1}) == 777
    monkeypatch.setattr(mod, "_tmux", lambda *a: subprocess.CompletedProcess(a, 1, "", "gone"))
    assert mod.session_pid({"tmux_window": "@3"}) == 0



@pytest.mark.parametrize("branch, issue, found", [
    ("feat/7-login", 7, True), ("7-login", 7, True), ("issue-7", 7, True),
    ("2026-09-30-login", 2026, False), ("70s-look", 70, False),
])
def test_find_branch_reads_the_issue_as_its_owner_does(render, tmp_path, branch, issue, found):
    """Refute round 2, F3: dispatch read issue numbers from branch names its own way —
    `feat/7-login` was no branch of #7, a dated branch one of #2026."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "branch", branch)
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib

        import dispatch
        importlib.reload(dispatch)
        got = dispatch.find_branch(out, issue)
    finally:
        sys.path.pop(0)
        for m in ("dispatch", "report", "check_review"):
            sys.modules.pop(m, None)

    assert (got == branch) if found else got is None, got


def _usage(pct, free=None):
    """`pct` GiB used of 100, the rest free — or `free` GiB free beside them."""
    import collections
    usage = collections.namedtuple("usage", "total used free")
    free = 100 - pct if free is None else free
    return usage(int((pct + free) * 2**30), int(pct * 2**30), int(free * 2**30))


@pytest.mark.parametrize("pct,refused", [(99, True), (98.5, True), (95, False), (90, False), (40, False)])
def test_a_disk_under_the_floor_refuses_a_local_start_and_names_the_cleanup(render, tmp_path, monkeypatch,
                                                                            capsys, pct, refused):
    # #136: 111 merged worktrees, each with its own venv, filled the disk and stalled every session.
    # #446: under 2 GiB free (`PROCESS_DISK_FLOOR_GB`) refuses; over the 90 % limit with room warns
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    d = _load_dispatch(out)
    monkeypatch.delenv(d.DISK_LIMIT_ENV, raising=False)
    monkeypatch.delenv(d.DISK_FLOOR_ENV, raising=False)
    seen = []
    # one reader of the disk (v2.98): process_git.disk_use
    monkeypatch.setattr(d.process_git.shutil, "disk_usage", lambda p: seen.append(Path(p)) or _usage(pct))
    rc = d.start(out, issue=4, phase="plan", tier=None, branch="b4", title=None, dry_run=True)
    err = capsys.readouterr().err
    assert seen and seen[0] == out.parent  # the filesystem the worktrees go to
    if refused:
        assert rc == 3 and f"{100 - pct:.1f} GiB free" in err and "PROCESS_DISK_FLOOR_GB" in err, err
        assert "python3 scripts/process/tidy.py --apply" in err, err
    elif pct >= 90:
        assert rc == 0 and "not starting" not in err, err
        assert f"dispatch: warning — the filesystem holding {out.parent} is {pct}% full" in err, err
        assert f"{100 - pct:.1f} GiB free" in err and "python3 scripts/process/tidy.py --apply" in err, err
    else:
        assert rc == 0 and "full" not in err and "warning" not in err, err


@pytest.mark.parametrize("value", ["abc", "0", "-5", "150", "nan", "inf"])
def test_a_misconfigured_disk_limit_refuses_naming_it(render, tmp_path, monkeypatch, value):
    d = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    monkeypatch.setattr(d.process_git.shutil, "disk_usage", lambda p: _usage(10))
    monkeypatch.setenv(d.DISK_LIMIT_ENV, value)
    why = d.disk_refusal(tmp_path)
    assert why and d.DISK_LIMIT_ENV in why and repr(value) in why


@pytest.mark.parametrize("value", ["abc", "-1", "nan", "inf"])
def test_a_misconfigured_disk_floor_refuses_naming_it(render, tmp_path, monkeypatch, value):
    """r2 N4: a misconfigured floor refuses here, as a misconfigured limit does."""
    d = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    monkeypatch.setattr(d.process_git.shutil, "disk_usage", lambda p: _usage(10))
    monkeypatch.setenv(d.DISK_FLOOR_ENV, value)
    why = d.disk_refusal(tmp_path)
    assert why and d.DISK_FLOOR_ENV in why and repr(value) in why


def test_an_unreadable_disk_use_lets_the_start_through_with_a_note(render, tmp_path, monkeypatch, capsys):
    d = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    monkeypatch.delenv(d.DISK_LIMIT_ENV, raising=False)
    monkeypatch.delenv(d.DISK_FLOOR_ENV, raising=False)

    def broken(_p):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(d.process_git.shutil, "disk_usage", broken)
    assert d.disk_refusal(tmp_path) is None
    err = capsys.readouterr().err
    assert "not checked" in err and "I/O error" in err


@pytest.mark.parametrize("pct, var, value, marked", [
    (99, None, None, True), (95, None, None, False), (40, None, None, False),
    (99, "PROCESS_DISK_LIMIT_PCT", "abc", False), (99, "PROCESS_DISK_FLOOR_GB", "abc", False),
])
def test_a_full_disk_refusal_appends_the_abort_line_for_the_train(render, tmp_path, monkeypatch, pct, var,
                                                                  value, marked):
    """v2.98 B1: a refusal for a full disk inside a train's suite run (PROCESS_SUITE_ABORT set)
    appends `disk-full <path> <use>% <free> GiB free` to the marker — the run aborts, nobody is
    blamed. A disk over the limit with room (#446: a warning), a free disk or a misconfigured
    bound writes nothing."""
    d = _load_dispatch(render(tmp_path / "repo", {"project_name": "d", "modules": {}}))
    monkeypatch.setattr(d.process_git.shutil, "disk_usage", lambda p: _usage(pct))
    monkeypatch.delenv(d.DISK_LIMIT_ENV, raising=False)
    monkeypatch.delenv(d.DISK_FLOOR_ENV, raising=False)
    if var:
        monkeypatch.setenv(var, value)
    marker = tmp_path / "marker"
    marker.write_text("earlier line\n")
    monkeypatch.setenv("PROCESS_SUITE_ABORT", str(marker))
    assert bool(d.disk_refusal(tmp_path)) is (pct == 99)
    added = marker.read_text().splitlines()[1:]
    assert added == ([f"disk-full {tmp_path} 99% 1.0 GiB free"] if marked else []), added


def test_lane_and_dispatch_write_the_abort_marker_through_one_writer(render, tmp_path, monkeypatch):
    """Refute v2.98: lane.py and dispatch each had a copy of the marker writer. Both call
    `process_git.note_suite_abort` now, and the bytes are that writer's: one line each, line
    breaks made spaces, appended."""
    import importlib.util
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    d = _load_dispatch(out)
    spec = importlib.util.spec_from_file_location("lane_one_writer", out / "scripts/process/lane.py")
    lane = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lane)
    real = d.process_git.note_suite_abort
    calls: list[str] = []
    for mod in {id(m): m for m in (d.process_git, lane.process_git)}.values():
        monkeypatch.setattr(mod, "note_suite_abort", lambda line: calls.append(line) or real(line))
    monkeypatch.setattr(d.process_git.shutil, "disk_usage", lambda p: _usage(99))
    monkeypatch.delenv(d.DISK_LIMIT_ENV, raising=False)
    monkeypatch.delenv(d.DISK_FLOOR_ENV, raising=False)
    marker, again = tmp_path / "marker", tmp_path / "again"
    marker.write_text("")
    again.write_text("")
    monkeypatch.setenv("PROCESS_SUITE_ABORT", str(marker))
    lane.give_up("full", "held by pid 1 — a\nlabel", where=tmp_path)
    assert d.disk_refusal(tmp_path)
    busy = f"lane-busy full dir={tmp_path.resolve()} held by pid 1 — a"
    assert calls == [f"{busy}\nlabel", f"disk-full {tmp_path} 99% 1.0 GiB free"], calls
    monkeypatch.setenv("PROCESS_SUITE_ABORT", str(again))
    for line in calls[:]:
        real(line)
    assert marker.read_bytes() == again.read_bytes() == \
        f"{busy} label\ndisk-full {tmp_path} 99% 1.0 GiB free\n".encode()


def test_a_full_disk_refusal_never_creates_the_marker(render, tmp_path, monkeypatch):
    """Append only, never creating it: a marker the train removed stays gone."""
    d = _load_dispatch(render(tmp_path / "repo", {"project_name": "d", "modules": {}}))
    monkeypatch.setattr(d.process_git.shutil, "disk_usage", lambda p: _usage(99))
    monkeypatch.delenv(d.DISK_LIMIT_ENV, raising=False)
    monkeypatch.delenv(d.DISK_FLOOR_ENV, raising=False)
    gone = tmp_path / "gone"
    monkeypatch.setenv("PROCESS_SUITE_ABORT", str(gone))
    assert d.disk_refusal(tmp_path)
    assert not gone.exists()


def test_conftest_drops_the_suite_abort_marker_of_an_outer_train(tmp_path):
    """This repository's own train runs its suite with PROCESS_SUITE_ABORT set; a dispatch test
    that refuses a start would append `disk-full …` to the outer marker and abort that train.
    The conftest removes the variable for every test."""
    here = Path(__file__).resolve().parent
    suite = tmp_path / "suite"
    suite.mkdir()
    shutil.copy2(here / "conftest.py", suite / "conftest.py")
    (suite / "test_env.py").write_text(
        "import os\n\ndef test_no_marker():\n    assert 'PROCESS_SUITE_ABORT' not in os.environ\n")
    marker = tmp_path / "outer-marker"
    marker.write_text("")
    env = {**os.environ, "PROCESS_SUITE_ABORT": str(marker), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(suite),
                        "--basetemp", str(tmp_path / "bt")], cwd=suite, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_disk_floor_reaches_the_command_line(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    r = _dispatch(out, "start", "--issue", "4", "--phase", "plan", "--branch", "b4",
                  env={**os.environ, "PROCESS_DISK_FLOOR_GB": "1000000000"})
    assert r.returncode == 3 and "GiB free, under the floor of 1e+09 GiB" in r.stderr, r.stderr
    assert "tidy.py --apply" in r.stderr
    assert not (tmp_path / "repo-b4").exists()  # no worktree, no session


def test_a_task_class_row_wins_over_the_tier_and_the_default(render, tmp_path):
    """A spawn names its model from the class row; the tier and the default
    only fill what the class leaves open (one precedence, one owner)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["classes"] = {"mechanical": {"execute": "small-x"}}
    pol.write_text(json.dumps(data))
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib
        d = importlib.import_module("dispatch")
        policy = d.load_policy(out)
        assert d.model_for(policy, 3, "execute", "mechanical") == "small-x"
        assert d.cell_for(policy, 3, "review", "mechanical")[:3] == ("claude-opus-5", "xhigh", None)
        assert d.model_for(policy, 3, "execute", "standard") == data["tiers"]["3"]["execute"]
        assert d.model_for(policy, 9, "execute") == data["default"]["execute"]
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("dispatch", None)
    r = _dispatch(out, "policy", "--tier", "3", "--class", "mechanical")
    assert r.returncode == 0 and "execute: small-x" in r.stdout, r.stdout + r.stderr


def test_an_unknown_task_class_refuses_naming_it(render, tmp_path):
    """A typo in a class must not silently fall back to the tier's model."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    r = _dispatch(out, "policy", "--class", "mechanicl")
    assert r.returncode != 0 and "mechanicl" in r.stdout + r.stderr


def test_a_malformed_classes_block_refuses(render, tmp_path):
    """`classes` is validated like the rest of the policy: phase keys, string models."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["classes"] = {"mechanical": {"deploy": "x"}}
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "policy")
    assert r.returncode != 0 and "classes" in r.stdout + r.stderr


# --- effort per cell ------------------------------------------------------------------

def test_an_effort_cell_follows_the_one_precedence_and_wins_whole(render, tmp_path):
    """Class over tier over default, as for models; the winning cell is taken
    whole — a class cell without an effort must not borrow the tier's."""
    d = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    policy = {"default": {"execute": {"model": "dm", "effort": "low"}},
              "tiers": {"3": {"execute": {"model": "tm", "effort": "high"}}},
              "classes": {"mechanical": {"execute": "cm"}}}
    assert d.cell_for(policy, 3, "execute", "mechanical")[:3] == ("cm", None, None)
    assert d.cell_for(policy, 3, "execute")[:3] == ("tm", "high", None)
    assert d.cell_for(policy, 9, "execute")[:3] == ("dm", "low", None)
    assert d.model_for(policy, 3, "execute") == "tm"  # the thin wrapper keeps its callers


@pytest.mark.parametrize("cell", [{"model": "x", "effort": "ultra"}, {"effort": "low"},
                                  {"model": "x", "effort": "low", "speed": 1}, 7],
                         ids=["unknown-level", "no-model", "unknown-key", "not-a-cell"])
def test_a_malformed_cell_refuses_naming_it(render, tmp_path, cell):
    """A typo in an effort must not fall back to the harness default unseen."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["tiers"]["2"]["review"] = cell
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "policy")
    assert r.returncode != 0 and "tiers.2.review" in r.stderr, r.stdout + r.stderr


def test_the_effort_element_is_dropped_without_an_effort(render, tmp_path):
    """A cell without an effort leaves the harness default: neither an empty
    `--effort=` nor a dangling flag that would eat the next argument."""
    d = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    policy = {"command": "h --model {model} --effort={effort} -c reason={effort} --x {effort} {prompt}"}
    assert d.build_argv(policy, "m", "P") == ["h", "--model", "m", "P"]
    assert d.build_argv(policy, "m", "P", effort="max") == [
        "h", "--model", "m", "--effort=max", "-c", "reason=max", "--x", "max", "P"]
    # an element that merely contains the effort goes alone; the flag before it stays
    assert d.build_argv({"command": "c --flag {effort}x {prompt}"}, "m", "P") == ["c", "--flag", "P"]
    assert d.build_argv({"command": "c -p --effort={effort} {prompt}"}, "m", "P") == ["c", "-p", "P"]
    assert d.build_argv({"command": "c --a=b {effort} {prompt}"}, "m", "P") == ["c", "--a=b", "P"]


def test_an_effort_the_command_cannot_carry_refuses_the_start(render, tmp_path):
    """An effort set in the policy but never passed would be silently ignored:
    the start refuses and `policy` flags the cell."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "exit 0\n")  # `--model {model} {prompt}`: no {effort}
    r = _dispatch(out, "start", "--issue", "3", "--phase", "review", "--tier", "3", "--dry-run")
    assert r.returncode == 3 and "{effort}" in r.stderr, r.stdout + r.stderr
    r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--tier", "3", "--dry-run")
    assert r.returncode == 0, r.stderr  # a cell without effort still starts
    r = _dispatch(out, "policy", "--tier", "3")
    assert r.returncode == 0 and "review: claude-opus-5 (xhigh)  WARNING" in r.stdout, r.stdout


def test_a_worker_gets_its_cells_effort(render, tmp_path):
    """PROCESS_EFFORT lets report.py record the effort; a cell without one sets
    it empty, so a value from the steward's own environment cannot leak in."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    marker = tmp_path / "seen"
    # one line per session: the prompt spans paragraphs (the shell-form block, #323)
    _fake_command(out, f'printf "%s effort=%s\\n" "$(echo "$*" | tr "\\n" " ")" "$PROCESS_EFFORT" >> {marker}\n')
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["command"] = data["command"].replace("{prompt}", "--effort={effort} {prompt}")
    data["tiers"]["2"]["plan"] = {"model": "m2", "effort": "high"}
    pol.write_text(json.dumps(data))
    env = {**os.environ, "PROCESS_EFFORT": "stale"}
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--tier", "2", env=env)
    assert r.returncode == 0 and "with m2 (high)" in r.stdout, r.stdout + r.stderr
    r = _dispatch(out, "start", "--issue", "8", "--phase", "plan", "--tier", "1", env=env)
    assert r.returncode == 0, r.stderr
    deadline = time.time() + 10
    while time.time() < deadline and (not marker.exists() or len(marker.read_text().splitlines()) < 2):
        time.sleep(0.1)
    lines = sorted(marker.read_text().splitlines(), key=lambda s: "m2" not in s)
    assert "--model m2 --effort=high" in lines[0] and lines[0].endswith("effort=high")
    assert "--effort" not in lines[1] and lines[1].endswith("effort=")


def test_a_cell_command_wins_over_the_phase_and_the_top_level_command(render, tmp_path):
    """A second family is one cell: its own CLI, while the phase keeps its
    runner and host — and {effort} is substituted in it like anywhere."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["phases"] = {"review": {"command": "phase-cli --model {model} {prompt}"}}
    data["tiers"]["3"]["review"] = {"model": "other-1", "effort": "minimal",
                                    "command": "sh -c true --model {model} -c reasoning={effort} {prompt}"}
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "start", "--issue", "3", "--phase", "review", "--tier", "3", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "with other-1 (minimal)" in r.stdout and "'reasoning=minimal'" in r.stdout and "phase-cli" not in r.stdout
    r = _dispatch(out, "start", "--issue", "3", "--phase", "review", "--tier", "2", "--dry-run")
    assert "phase-cli" in r.stdout  # a plain cell keeps the phase's command
    r = _dispatch(out, "policy", "--tier", "3")
    assert "review: other-1 (minimal)  via `sh -c true" in r.stdout and "WARNING" not in r.stdout, r.stdout


@pytest.mark.parametrize("command", ["cli {prompt}", "cli --model {model}", 7], ids=["no-model", "no-prompt", "not-a-string"])
def test_a_cell_command_without_model_or_prompt_refuses_naming_the_cell(render, tmp_path, command):
    """A cell command that cannot carry the model or the prompt would start
    the wrong session or none — refused like the top-level command."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["tiers"]["3"]["review"] = {"model": "x", "command": command}
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "policy")
    assert r.returncode != 0 and "tiers.3.review.command" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("key", ["model", "effort"])
def test_a_phase_command_file_that_overrides_the_model_refuses_the_start(render, tmp_path, key):
    """Kenni #2317: `model:` frontmatter on a command silently replaced the
    dispatched model; `effort:` would do the same to the cell's effort."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cmd = out / ".claude/commands/plan.md"
    cmd.write_text(f"---\ndescription: plan\n{key}: haiku\n---\n" + cmd.read_text())
    _git(out, "commit", "-qam", "override")  # the worker sees the committed file
    r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--tier", "2", "--dry-run")
    assert r.returncode == 3 and "one owner for the model" in r.stderr and f"{key}:" in r.stderr, r.stderr
    r = _dispatch(out, "start", "--issue", "3", "--phase", "execute", "--tier", "2", "--dry-run")
    assert r.returncode == 0, r.stderr  # only the phase's own file counts


@pytest.mark.parametrize("harness", ["claude", "copilot", "agents_md"])
def test_no_rendered_command_or_skill_declares_model_or_effort(render_raw, tmp_path, harness):
    """The policy is the one owner of model and effort: a rendered command,
    prompt or skill file with such frontmatter would override every dispatch."""
    out = render_raw(tmp_path, {"project_name": "d", "harness": harness})
    d = _load_dispatch(out)
    files = [p for p in out.rglob("*.md") if {"commands", "prompts", "skills"} & set(p.relative_to(out).parts)]
    assert files or harness == "agents_md"
    assert not [(str(p.relative_to(out)), d.frontmatter_overrides(p.read_text())) for p in files
                if d.frontmatter_overrides(p.read_text()) != []]


def _transcript(path: Path, *models: str, started: float = 0, sidechain: str = "") -> None:
    import datetime
    ts = datetime.datetime.fromtimestamp(started + 5, datetime.timezone.utc).isoformat()
    lines = [json.dumps({"type": "assistant", "timestamp": ts, "message": {"model": m}}) for m in models]
    if sidechain:
        lines.append(json.dumps({"type": "assistant", "isSidechain": True, "timestamp": ts,
                                 "message": {"model": sidechain}}))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def test_model_drift_reads_the_sessions_own_assistant_messages(render, tmp_path):
    """A dated id is the dispatched alias; a subagent (sidechain) on another
    model is a choice, not drift; without `transcripts` nothing is read."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    d = _load_dispatch(out)
    wt = tmp_path / "wt"
    rec = {"model": "claude-opus-5", "worktree": str(wt), "started": time.time() - 60}
    _transcript(tmp_path / "t" / "wt" / "a.jsonl", "claude-opus-5-20261001", "<synthetic>",
                started=rec["started"], sidechain="claude-sonnet-5")
    pattern = str(tmp_path / "t" / "*" / "*.jsonl")
    assert d.model_drift(out, rec) == []  # no transcripts glob in the policy
    assert d.model_drift(out, rec, pattern) == []
    _transcript(tmp_path / "t" / "wt" / "b.jsonl", "claude-haiku-5", started=rec["started"])
    assert d.model_drift(out, rec, pattern) == ["claude-haiku-5"]
    # an earlier phase's transcript in the same worktree is not this session's
    assert d.model_drift(out, {**rec, "started": time.time() + 3600}, pattern) == []


def test_the_tower_reports_model_drift_only_with_transcripts(render, tmp_path):
    """Visible drift where the harness's transcripts are configured; no new
    noise where they are not."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--tier", "2", "--branch", "b7")
    assert r.returncode == 0, r.stderr
    rec = next(x for x in _load_dispatch(out).records(out) if x["branch"] == "b7")
    # the harness keeps transcripts per working directory: `{worktree}` names it
    _transcript(Path(str(tmp_path / "t") + rec["worktree"]) / "s.jsonl", "claude-haiku-5", started=rec["started"])

    def tower():
        r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json", "--section", "findings"],
                           cwd=out, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return [f for f in json.loads(r.stdout)["findings"] if f["kind"] == "model-drift"]

    try:
        assert tower() == []
        pol = out / "docs/process/model-policy.json"
        data = json.loads(pol.read_text())
        data["transcripts"] = str(tmp_path / "t") + "{worktree}/*.jsonl"
        pol.write_text(json.dumps(data))
        drift = tower()
        assert len(drift) == 1 and "claude-opus-5" in drift[0]["what"] and "claude-haiku-5" in drift[0]["what"], drift
        assert drift[0]["severity"] == "high"
    finally:
        _dispatch(out, "stop", "b7", "--force")


@pytest.mark.parametrize(("text", "keys"), [
    ("---\nmodel: inherit\neffort: 'inherit'\n---\nbody", []),
    ("# Title\n\n---\nmodel: haiku\n---\n", []),
    ("---\nmodel: haiku\n", []),
    ("\ufeff---\n\"model\": x\n---\n", None),
    ("---\r\neffort: low\r\n---\r\n", ["effort"]),
    ("---\nModel: x\ndescription: plan\n---\n", []),
    ("---\nmodel: inherit # the policy owns it\n---\n", []),
    ("---\r\n# owner: policy\r\nmodel: inherit  # c\r\n---\r\n", []),
    ("---\n\"model\": \"inherit\"\n---\n", []),
    ("---\nmodel: 'haiku' # c\n---\n", ["model"]),
    # #173/#174: what a strict reader cannot decide is no "no override"
    ("---\ndescription: x\n  model: nested\n---\n", None),
    ("---\n{model: haiku}\n---\n", None),
    ("---\nmodel:inherit\n---\n", None),
    ("---\n[model, haiku]\n---\n", None),
    ("---\n\tmodel: haiku\n---\n", None),
    ("---\ndescription: x\n...\nmodel: haiku\n---\n", None),
    ("---\ndescription: model: haiku\n---\n", None),
    ("---\nmodel: \"haiku\n---\n", None),
    # refute of 64628bb..7ebd8ba: the region Claude Code reads (opener `^---\s*\n`
    # in JavaScript's whitespace class, the end at the first `---`) is the one decided
    ("---\xa0\nmodel: opus\n---\n", None),
    ("---\ufeff\nmodel: opus\n---\n", None),
    ("---\nmodel: opus\n----\n", None),
    ("---\nmodel: opus\n--- end\n", None),
    ("---\nmodel: opus\ndescription: x---\nbody\n", None),
    ("---\nmodel: inherit\n  opus\n---\n", ["model"]),
    ("---\nmodel:\n---\n", []),
    ("---\nallowed-tools:\n- Bash\n- Read\ndescription: x\n---\n", []),
    ("---\nmodel:\n- opus\n---\n", None),
    ("---\nmodel: inherit\nmodel: opus\n---\n", None),
    ("\ufeff---\ndescription: x\n---\n", []),
    ("\ufeff---\r\nmodel: opus\r\n---\r\n", None),
], ids=["inherit", "horizontal-rule", "unclosed", "bom-quoted-key", "crlf", "other-case",
        "inherit-comment", "crlf-comment", "quoted-inherit", "quoted-comment", "nested", "flow-mapping",
        "no-space", "flow-sequence", "tab-indent", "document-marker", "in-a-value", "unclosed-quote",
        "nbsp-opener", "bom-in-opener", "four-dash-close", "close-with-text", "close-inline",
        "inherit-continued", "empty-model", "block-list", "model-list", "duplicate", "bom-plain",
        "bom-crlf-model"])
def test_only_a_real_frontmatter_override_counts(_dispatch_mod, text, keys):
    """`inherit` defers to the dispatched model, and a `---` rule in a body
    is no header — refusing those would block a correct start; a header the
    strict reader cannot decide that mentions model/effort is None (refused)."""
    assert _dispatch_mod.frontmatter_overrides(text) == keys


def test_the_override_check_reads_the_workers_branch_and_harness(render, tmp_path):
    """The worker runs the branch tip, not the steward's checkout; a Codex
    command never reads Claude's command file."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cmd = out / ".claude/commands/plan.md"
    clean = cmd.read_text()
    cmd.write_text("---\nmodel: haiku\n---\n" + clean)
    _git(out, "commit", "-qam", "override on main")
    _git(out, "checkout", "-qb", "b5")
    cmd.write_text(clean)
    _git(out, "commit", "-qam", "clean on the branch")
    _git(out, "checkout", "-q", "main")
    start = ("start", "--issue", "5", "--phase", "plan", "--tier", "2", "--dry-run")
    r = _dispatch(out, *start, "--branch", "b5")
    assert r.returncode == 0, r.stderr  # the branch decides
    r = _dispatch(out, *start, "--branch", "b6")
    assert r.returncode == 3 and "one owner" in r.stderr  # a new branch starts from main
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["command"] = "codex exec --model {model} {prompt}"
    pol.write_text(json.dumps(data))
    r = _dispatch(out, *start, "--branch", "b6")
    assert r.returncode == 0, r.stderr


def test_a_header_that_cannot_be_decided_refuses_the_start(render, tmp_path):
    """#173: `{model: haiku}` slipped past the line pattern as no override."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cmd = out / ".claude/commands/plan.md"
    cmd.write_text("---\n{model: haiku}\n---\n" + cmd.read_text())
    _git(out, "commit", "-qam", "flow")
    r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--tier", "2", "--dry-run")
    assert r.returncode == 3 and "cannot be decided strictly" in r.stderr, r.stderr
    assert "flow-style" in r.stderr
    # a refusal names what could not be decided — no claim of a model mention
    cmd.write_text("---\ndescription: a --- b\n---\nbody\n")
    _git(out, "commit", "-qam", "ambiguous end")
    r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--tier", "2", "--dry-run")
    assert r.returncode == 3 and "end is ambiguous" in r.stderr and "mentions model" not in r.stderr, r.stderr


def test_an_existing_worktree_is_checked_on_disk(render, tmp_path):
    """#174: the worker runs the worktree's working copy, not the committed file."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cmd = out / ".claude/commands/plan.md"
    cmd.write_text("---\nmodel: inherit\n---\n" + cmd.read_text())
    _git(out, "commit", "-qam", "inherit")
    wt = tmp_path / "wt-b8"
    _git(out, "worktree", "add", "-q", "-b", "b8", str(wt))
    start = ("start", "--issue", "8", "--phase", "plan", "--tier", "2", "--branch", "b8", "--dry-run")
    assert _dispatch(out, *start).returncode == 0
    local = wt / ".claude/commands/plan.md"
    local.write_text(local.read_text().replace("model: inherit", "model: haiku"))
    r = _dispatch(out, *start)
    assert r.returncode == 3 and "declares model:" in r.stderr, r.stderr
    local.unlink()
    assert _dispatch(out, *start).returncode == 0  # absent: nothing overrides


def test_an_unreadable_command_blob_refuses_the_start(render, tmp_path):
    """#174: a blob git cannot show was read as "no override"."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cmd = out / ".claude/commands/plan.md"
    cmd.write_text("---\nmodel: inherit\n---\nunique body 7f3a\n")
    _git(out, "commit", "-qam", "inherit")
    blob = _git(out, "rev-parse", "HEAD:.claude/commands/plan.md").stdout.strip()
    obj = out / ".git/objects" / blob[:2] / blob[2:]
    obj.chmod(0o644)
    obj.write_bytes(b"corrupt")
    r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--tier", "2", "--dry-run")
    assert r.returncode == 3 and "unreadable" in r.stderr, r.stderr


@pytest.mark.parametrize(("seen", "dispatched", "same"), [
    ("claude-opus-5-20261001", "claude-opus-5", True),
    ("claude-opus-5[1m]", "claude-opus-5", True),
    ("claude-opus-5", "claude-opus-5[1m]", True),
    ("claude-opus-5-5", "claude-opus-5", False),
    ("claude-opus-5-5", "opus", True),
    ("claude-sonnet-5", "opus", False),
    ("anthropic.claude-haiku-5-v1", "haiku", True),
])
def test_same_model_normalises_suffixes_and_aliases(render, tmp_path, seen, dispatched, same):
    """A context suffix, a date, or a family alias is the same dispatch, not drift."""
    d = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    assert d._same_model(seen, dispatched) is same


def test_model_drift_reads_each_transcript_once(render, tmp_path):
    """The tower asks per session; a large transcript is parsed once per version."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    d = _load_dispatch(out)
    rec = {"model": "claude-opus-5", "worktree": str(tmp_path / "wt"), "started": time.time() - 60}
    f = tmp_path / "t" / "wt" / "a.jsonl"
    _transcript(f, "claude-opus-5", started=rec["started"])
    pattern = str(tmp_path / "t" / "*" / "*.jsonl")
    assert d.model_drift(out, rec, pattern) == []
    (key,) = [k for k in d._TRANSCRIPTS if k[0] == str(f)]
    d._TRANSCRIPTS[key] = [(math.inf, "from-the-cache")]
    assert d.model_drift(out, rec, pattern) == ["from-the-cache"]


def test_report_validates_the_effort_against_dispatchs_levels(render, tmp_path):
    """A typo must not become a KPI cell: the flag refuses, the env is noted and dropped."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cli = [sys.executable, str(out / "scripts/process/report.py"), "idle", "--model", "m"]
    r = subprocess.run([*cli, "--effort", "turbo"], cwd=out, capture_output=True, text=True)
    assert r.returncode == 2 and "turbo" in r.stderr
    r = subprocess.run(cli, cwd=out, capture_output=True, text=True, env={**os.environ, "PROCESS_EFFORT": "turbo"})
    assert r.returncode == 0 and "PROCESS_EFFORT" in r.stderr, r.stderr
    r = subprocess.run([*cli, "--effort", "minimal"], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    recs = [json.loads(x) for x in (out / ".git/process-tower/reports.jsonl").read_text().splitlines()]
    assert "effort" not in recs[0] and recs[1]["effort"] == "minimal"


def test_drift_from_an_unversioned_alias_is_low(render, tmp_path):
    """An alias lets the harness pick the version: another member of the family
    is no drift, another family is worth a look but no alarm."""
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        spec = importlib.util.spec_from_file_location("tower_under_test", out / "scripts/process/tower.py")
        tower = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tower)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    table = {"overlaps": [], "plans": [], "gates": [], "worktrees": [], "reports": [],
             "sessions": [{"branch": "b", "phase": "plan", "model": m, "model_drift": ["claude-sonnet-5"],
                           "model_alias": alias, "alive": False, "state": "dead", "report_state": "done"}
                          for m, alias in (("opus", True), ("claude-opus-5", False))]}
    drift = [f["severity"] for f in tower.findings(table, 60) if f["kind"] == "model-drift"]
    assert sorted(drift) == ["high", "low"]


def test_a_session_starts_on_what_origin_holds(render, tmp_path):
    # downstream a review read the plan commit while the execute commits sat on
    # origin (pushed from another worktree): the worktree is fast-forwarded first
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    bare = tmp_path.parent / f"{tmp_path.name}-origin.git"  # outside the rendered tree
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    assert _dispatch(out, "start", "--issue", "9", "--phase", "plan", "--branch", "b9").returncode == 0
    _dispatch(out, "stop", "b9", "--force")
    wt = out.parent / "repo-b9"
    _git(wt, "push", "-q", "origin", "b9")
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", "-b", "b9", str(bare), str(other))
    for c in ("user.email=t@t", "user.name=t"):
        _git(other, "config", *c.split("="))
    (other / "work.txt").write_text("execute\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "execute")
    _git(other, "push", "-q", "origin", "b9")
    pushed = _git(other, "rev-parse", "HEAD").stdout.strip()
    r = _dispatch(out, "start", "--issue", "9", "--phase", "review", "--branch", "b9")
    assert r.returncode == 0, r.stderr
    assert "fast-forwarded" in r.stdout
    assert _git(wt, "rev-parse", "HEAD").stdout.strip() == pushed
    _dispatch(out, "stop", "b9", "--force")
    # ahead of origin: a review attests what is pushed, an execute goes on
    (wt / "local.txt").write_text("unpushed\n")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "unpushed")
    r = _dispatch(out, "start", "--issue", "9", "--phase", "review", "--branch", "b9")
    assert r.returncode == 3 and "push first" in r.stderr
    r = _dispatch(out, "start", "--issue", "9", "--phase", "execute", "--branch", "b9")
    assert r.returncode == 0, r.stderr
    _dispatch(out, "stop", "b9", "--force")
    # diverged: refused for every phase
    (other / "more.txt").write_text("more\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "more")
    _git(other, "push", "-q", "origin", "b9")
    r = _dispatch(out, "start", "--issue", "9", "--phase", "execute", "--branch", "b9")
    assert r.returncode == 3 and "diverged" in r.stderr


@pytest.mark.parametrize("service_tick", [False, True])
def test_chain_queues_no_execute_while_the_plan_gates_are_red(render, tmp_path, monkeypatch, capsys,
                                                               request, service_tick):
    # a plan session stops before it pushes: downstream a missing
    # `design-contract:` line first turned the execute push red, thirty times
    if service_tick:
        p = request.getfixturevalue("service_plan")
        _assert_service_red(p, monkeypatch, capsys, "red", "form")
        return
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    rec = {"branch": "a", "issue": 1, "tier": 2, "phase": "plan", "started": 1, "worktree": str(out)}
    written, started, judged = [], [], []
    verdicts = iter(["FAILED gates: design-contracts", None])
    monkeypatch.setattr(mod, "records", lambda root: [rec])
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (None, rec))
    mod._record_path(out, "a").parent.mkdir(parents=True, exist_ok=True)
    mod._record_path(out, "a").write_text(json.dumps(rec))  # on file: the memo goes through `_slot_cas`
    monkeypatch.setattr(mod, "_write_record", lambda root, b, r: written.append(r) or rec.update(r))
    monkeypatch.setattr(mod._report, "read_reports",
                        lambda root, **_kw: [{"worker": "a", "state": "planned", "epoch": 1}])
    monkeypatch.setattr(mod, "plan_gates", lambda wt: judged.append(wt) or next(verdicts))
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: 0)
    monkeypatch.setattr(mod, "start", lambda root, *, issue, phase, **_kw: started.append(phase) or 0)
    mod.chain(out)
    assert started == [] and len(judged) == 1
    assert written[-1]["plan_gates_red"] == _git(out, "rev-parse", "HEAD").stdout.strip()
    mod.chain(out)  # the same plan commit: not judged again, but said again
    assert len(judged) == 1 and started == []
    assert written[-1]["plan_gates_reason"] == "FAILED gates: design-contracts"
    (out / "fix.md").write_text("design-contract: none\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix the plan")
    mod.chain(out)  # a new plan commit is judged again, green: execute
    assert len(judged) == 2 and started == ["execute"]


def test_plan_gates_reads_the_runner_verdict(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    runner = out / "scripts/process/gate_runner.py"
    runner.write_text("import sys\nprint('FAILED gates: design-contracts')\nsys.exit(1)\n")
    assert mod.plan_gates(out) == "FAILED gates: design-contracts"
    runner.write_text("print('all gates green')\n")
    assert mod.plan_gates(out) is None
    runner.unlink()
    assert mod.plan_gates(out) is None  # no gates in this project


@pytest.fixture
def service_plan(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    runner = out / "scripts/process/gate_runner.py"
    bundled_runner = runner.read_text()
    runner.write_text(
        "import os, sys\n"
        "from pathlib import Path\n"
        "with (Path.cwd() / '.git' / 'gate-calls').open('a') as log:\n"
        "    print(' '.join(sys.argv[1:]), file=log)\n"
        "print('ABORTED gates: child text')\n"
        "print('FAILED gates: git', file=sys.stderr)\n"
        "raise SystemExit(int(os.environ['TEST_GATE_STATUS']))\n"
    )
    _repo(out)
    _git(out, "checkout", "-qb", "b")
    d = _load_dispatch(out)
    now = int(time.time())
    rec = {"branch": "b", "issue": 7, "tier": 1, "phase": "plan",
           "started": now, "worktree": str(out), "pid": 1, "pid_start": "original"}
    d._write_record(out, "b", rec)
    d._report.reports_path(out).write_text(
        json.dumps({"worker": "b", "state": "planned", "epoch": now}) + "\n")
    launches = []
    monkeypatch.setattr(d, "start", lambda _root, *, phase, **_kw: launches.append(phase) or 0)
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda _root: [])
    monkeypatch.setattr(d, "say", lambda *_a: pytest.fail("the controller must not send to the pane"))
    monkeypatch.setattr(d, "_tmux", lambda *_a: pytest.fail("the fixture has no pane"))
    return SimpleNamespace(
        root=out, d=d, rec=rec, launches=launches, runner=runner, bundled_runner=bundled_runner,
        history=out / ".git/process-dispatch/phases/7.json",
        record=d._record_path(out, "b"), calls=out / ".git/gate-calls",
        tick=lambda *args: d.main(["--root", str(out), "autopilot", "--service-tick", *args]),
        head=lambda: _git(out, "rev-parse", "HEAD").stdout.strip(),
        memo=lambda: d.issue_history(out, 7)["plan_gate_actions"]["b"],
        replace=lambda: d._write_record(out, "b", {**rec, "pid_start": "replacement"}),
    )


@pytest.mark.parametrize(("exit_status", "outcome"), [(0, "green"), (3, "red"), (75, "abort")])
def test_service_plan_reads_the_bundled_runners_verdict(service_plan, exit_status, outcome):
    """AC-B1: a child verdict on either stream has no effect on B's classification."""
    p = service_plan
    p.runner.write_text(p.bundled_runner)
    probe = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "print('ABORTED gates: child stdout')\n"
        "print('FAILED gates: git', file=sys.stderr)\n"
        "with Path(os.environ['PROCESS_SUITE_ABORT']).open('a') as marker:\n"
        "    if sys.argv[1] == '75': marker.write('lane-busy full held by another run\\n')\n"
        "raise SystemExit(int(sys.argv[1]))\n"
    )
    (p.root / "probe.py").write_text(probe)
    (p.root / "docs/process/gates.local.json").write_text(json.dumps({
        "probe": {"module": None, "exec": [sys.executable, "probe.py", str(exit_status)]},
    }))
    _git(p.root, "add", "-A")
    _git(p.root, "commit", "-qm", "configure one gate")
    assert p.tick() == 0
    assert p.memo()["outcome"] == outcome
    assert p.launches == (["execute"] if outcome == "green" else [])


@pytest.mark.parametrize(("phase", "verdict", "reason"), [
    ("review", "red", "judgement"), ("plan", "git-red", "judgement"),
])
def test_service_plan_red_is_saved_for_the_checking_session(service_plan, monkeypatch, capsys,
                                                            phase, verdict, reason):
    """AC-B1/B2: a judged red never reruns or queues execute in either gate context."""
    p = service_plan
    if phase == "review":
        p.d._write_record(p.root, "b", {**p.rec, "phase": "review", "plan_review": True})
        p.d._report.reports_path(p.root).write_text(
            json.dumps({"worker": "b", "state": "review-pass", "epoch": p.rec["started"]}) + "\n")
        monkeypatch.setattr(p.d, "plan_review_state", lambda *_a, **_kw: (1, True))
    _assert_service_red(p, monkeypatch, capsys, verdict, reason)


def _assert_service_red(p, monkeypatch, capsys, verdict, reason):
    monkeypatch.setenv("TEST_GATE_STATUS", "21" if verdict == "git-red" else "20")
    assert p.tick() == 0
    assert p.memo()["outcome"] == verdict
    assert p.memo()["head"] == p.head()
    before = p.history.read_bytes()
    assert p.tick() == 0
    assert p.calls.read_text().splitlines() == ["--dispatch-verdict"]
    assert p.history.read_bytes() == before and not p.launches
    assert f"[{reason}; steward]" in capsys.readouterr().err
    assert "plan_gates_red" not in json.loads(p.record.read_text())


@pytest.mark.parametrize("conclusion", ["green", "abort", "missing", "replacement", "dirty"])
def test_service_plan_has_one_same_head_retry(service_plan, monkeypatch, conclusion):
    """AC-B2: only a confirmed abort opens the one retry, and it is spent first."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", "22")
    assert p.tick() == 0
    assert p.memo()["outcome"] == "abort" and not p.memo()["retry_spent"]
    if conclusion == "missing":
        p.runner.unlink()
        _git(p.root, "update-index", "--skip-worktree", str(p.runner.relative_to(p.root)))
    elif conclusion == "replacement":
        p.replace()
    elif conclusion == "dirty":
        run = p.d.process_git.run_isolated

        def dirty(*a, **kw):
            result = run(*a, **kw)
            (p.root / "dirty.txt").write_text("worker editing")
            return result

        monkeypatch.setattr(p.d.process_git, "run_isolated", dirty)
    elif conclusion == "green":
        monkeypatch.setenv("TEST_GATE_STATUS", "0")
    assert p.tick() == 0
    if conclusion == "green":
        assert p.launches == ["execute"]
        assert p.memo()["outcome"] == "green" and p.memo()["retry_spent"]
        p.replace()
        monkeypatch.setenv("TEST_GATE_STATUS", "22")
        assert p.tick() == 0
        assert p.memo()["outcome"] == "abort" and p.memo()["retry_spent"]
        assert p.tick() == 0
        assert len(p.calls.read_text().splitlines()) == 3
        return
    assert not p.launches
    if conclusion == "abort":
        assert p.memo()["outcome"] == "abort" and p.memo()["retry_spent"]
        p.replace()
        assert p.tick() == p.tick() == 0
        assert len(p.calls.read_text().splitlines()) == 2
        _git(p.root, "commit", "--allow-empty", "-qm", "new head")
        assert p.tick() == 0
        assert p.memo()["head"] == p.head() and not p.memo()["retry_spent"]
    elif conclusion == "dirty":
        assert p.memo()["outcome"] == "pending" and p.memo()["retry_spent"]
    else:
        assert len(p.calls.read_text().splitlines()) == 1
        assert p.tick() == 0 and not p.launches


@pytest.mark.parametrize("fault", ["timeout", "interrupt", "reservation", "result", "replaced", "moved"])
def test_service_plan_keeps_uncertain_reservations_parked(service_plan, monkeypatch, fault):
    """AC-B2: failures cannot create an advancement or reset an uncertain budget."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", "0")
    save, run = p.d._save_json, p.d.process_git.run_isolated

    def save_history(path, data):
        if path == p.history:
            outcome = data.get("plan_gate_actions", {}).get("b", {}).get("outcome")
            if (fault == "reservation" and outcome == "pending") or (fault == "result" and outcome == "green"):
                raise OSError("history write failed")
        save(path, data)

    def run_gate(*a, **kw):
        if fault == "timeout":
            raise subprocess.TimeoutExpired(a[0], 1)
        if fault == "interrupt":
            raise KeyboardInterrupt
        result = run(*a, **kw)
        if fault == "replaced":
            p.replace()
        if fault == "moved":
            _git(p.root, "commit", "--allow-empty", "-qm", "new head")
        return result

    with monkeypatch.context() as m:
        m.setattr(p.d, "_save_json", save_history)
        m.setattr(p.d.process_git, "run_isolated", run_gate)
        if fault == "interrupt":
            with pytest.raises(KeyboardInterrupt):
                p.tick()
        else:
            assert p.tick() == 0
    assert not p.launches
    if fault == "reservation":
        assert not p.calls.exists() and "plan_gate_actions" not in json.loads(p.history.read_text())
        return
    before = p.history.read_bytes()
    assert p.memo()["outcome"] == "pending"
    p.replace()
    _git(p.root, "commit", "--allow-empty", "-qm", "repair")
    assert p.tick() == 0 and not p.launches and p.history.read_bytes() == before
    assert p.d.chain(p.root) == 0 and p.launches == ["execute"]
    assert p.history.read_bytes() == before


@pytest.mark.parametrize("status", ["1", "75", "13", "21"])
def test_service_plan_requires_a_fresh_verdict_after_a_same_head_repair(service_plan, monkeypatch, status):
    """AC-B1/B2: exit status owns verdict provenance and re-dispatch can repair a Git red."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", status)
    assert p.tick() == 0 and not p.launches
    assert p.memo()["outcome"] == ("git-red" if status == "21" else "unknown")
    p.replace()
    monkeypatch.setenv("TEST_GATE_STATUS", "0")
    assert p.tick() == 0
    if status == "21":
        assert p.launches == ["execute"] and p.memo()["outcome"] == "green"
    else:
        assert not p.launches and p.memo()["outcome"] == "unknown"


@pytest.mark.parametrize("history", [None, "{", "[]", '{"plan_gate_actions": []}', '{"branches": null}'])
def test_service_plan_holds_on_missing_or_damaged_history(service_plan, monkeypatch, history):
    """AC-B2: damaged history cannot replenish an automatic retry."""
    p = service_plan
    if history is None:
        p.history.unlink()
    else:
        p.history.write_text(history)
        p.replace()
        assert p.history.read_text() == history
    monkeypatch.setenv("TEST_GATE_STATUS", "0")
    assert p.tick() == 0 and not p.calls.exists() and not p.launches


@pytest.mark.parametrize("legacy", ["absent", "older", "damaged"])
def test_foreground_repair_requires_an_existing_runner(service_plan, monkeypatch, legacy):
    """AC-B2: confirmed absence is safe for an ordinary first check only."""
    p = service_plan
    if legacy == "older":
        legacy_head = p.head()
        _git(p.root, "commit", "--allow-empty", "-qm", "new head")
    monkeypatch.setenv("TEST_GATE_STATUS", "22")
    assert p.tick() == p.tick() == 0
    assert p.memo()["retry_spent"]
    if legacy != "absent":
        p.d._write_record(p.root, "b", {**p.rec, "plan_gates_red": legacy_head if legacy == "older" else []})
    before = p.history.read_bytes()
    p.runner.unlink()
    _git(p.root, "update-index", "--skip-worktree", str(p.runner.relative_to(p.root)))
    assert p.d.chain(p.root) == 0 and not p.launches
    assert p.history.read_bytes() == before


@pytest.mark.parametrize("history", ["absent", "other-branch", "damaged", "dangling", "unreadable"])
def test_foreground_repair_treats_damaged_history_as_unknown(service_plan, monkeypatch, history):
    """AC-B2: only a genuinely absent history lets foreground recovery skip the runner."""
    p = service_plan
    if history == "unreadable" and os.geteuid() == 0:
        pytest.skip("root reads a mode-0 file")
    monkeypatch.setenv("TEST_GATE_STATUS", "22")
    assert p.tick() == p.tick() == 0
    p.runner.unlink()
    _git(p.root, "update-index", "--skip-worktree", str(p.runner.relative_to(p.root)))
    if history in ("absent", "dangling"):
        p.history.unlink()
    if history == "other-branch":
        p.history.write_text(json.dumps({"branches": {"x": {}}}))
    elif history == "damaged":
        p.history.write_text("{")
    elif history == "dangling":
        p.history.symlink_to("missing-history.json")
    elif history == "unreadable":
        p.history.chmod(0)
    try:
        assert p.d.chain(p.root) == 0
    finally:
        if history == "unreadable":
            p.history.chmod(0o644)
    assert p.launches == (["execute"] if history in ("absent", "other-branch") else [])


def test_pending_projection_names_the_unresolved_attempt(service_plan):
    """AC-B4: the held alarm says a parked attempt is unresolved, as the guard does."""
    p = service_plan
    session = p.d._blocked.session_identity(p.rec)
    slot = {"head": "a" * 40, "session": session, "attempt": 1, "outcome": "pending",
            "retry_spent": False, "diagnostic": ""}
    history = {"plan_gate_actions": {"b": slot}}
    assert p.d._blocked.project(history, p.rec)["diagnostic"] == "a prior plan-gate attempt is unresolved"
    named = {"plan_gate_actions": {"b": {**slot, "diagnostic": "runner timed out"}}}
    assert p.d._blocked.project(named, p.rec)["diagnostic"] == "runner timed out"


def test_service_plan_preserves_an_invalid_legacy_memo(service_plan, monkeypatch):
    """AC-B2: an unreadable dispatch record memo supplies no advancement."""
    p = service_plan
    p.d._write_record(p.root, "b", {**p.rec, "plan_gates_red": []})
    monkeypatch.setenv("TEST_GATE_STATUS", "0")
    assert p.tick() == 0 and not p.calls.exists() and not p.launches


@pytest.mark.parametrize("runner_state", ["absent", "dangling", "unrunnable", "absent-after-red"])
def test_service_plan_checks_runner_availability(service_plan, monkeypatch, capsys, runner_state):
    """AC-B2: only confirmed first-check absence can advance without a runner verdict."""
    p = service_plan
    spent = runner_state == "absent-after-red"
    if spent:
        monkeypatch.setenv("TEST_GATE_STATUS", "22")
        assert p.tick() == 0
        monkeypatch.setenv("TEST_GATE_STATUS", "20")
        assert p.tick() == 0
        assert p.memo()["outcome"] == "red" and p.memo()["retry_spent"]
        p.replace()
        _git(p.root, "update-index", "--skip-worktree", str(p.runner.relative_to(p.root)))
        p.runner.unlink()
    elif runner_state == "unrunnable":
        monkeypatch.setattr(sys.modules["gate_invoke"], "gate_runner_argv", lambda _root: None)
    else:
        p.runner.unlink()
        if runner_state == "dangling":
            p.runner.symlink_to("missing-runner.py")
        _git(p.root, "add", "-A")
        _git(p.root, "commit", "-qm", "change runner availability")

    before_calls = p.calls.read_bytes() if spent else None
    capsys.readouterr()
    assert p.tick() == 0
    assert (p.calls.read_bytes() if p.calls.exists() else None) == before_calls
    if runner_state == "absent":
        assert p.launches == ["execute"]
        assert "plan_gate_actions" not in json.loads(p.history.read_text())
    else:
        assert not p.launches
        assert p.memo()["outcome"] == "unknown" and p.memo()["retry_spent"] is spent
        assert "[unknown; steward]" in capsys.readouterr().err


@pytest.mark.parametrize(("memo", "outcome"), [("matching", "legacy-red"), ("damaged", "unknown")])
def test_service_plan_projects_a_legacy_memo_ahead_of_settled_evidence(service_plan, monkeypatch,
                                                                      capsys, memo, outcome):
    """AC-B3: saved projections agree with the guard when both memo formats exist."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", "20")
    assert p.tick() == 0
    rec = {**p.rec, "plan_gates_red": p.head() if memo == "matching" else []}
    p.d._write_record(p.root, "b", rec)
    capsys.readouterr()
    before = p.history.read_bytes(), p.record.read_bytes(), p.calls.read_bytes()
    assert p.tick("--dry-run") == 0
    assert f'"outcome": "{outcome}"' in capsys.readouterr().out
    item = next(i for i in p.d.controller_view(p.root)["items"] if i["subject"] == "b")
    assert item["plan_gate"]["outcome"] == outcome
    projection = p.d.plan_gate_projection(p.root, rec, head=p.head())
    assert projection["outcome"] == outcome
    assert (p.history.read_bytes(), p.record.read_bytes(), p.calls.read_bytes()) == before


@pytest.mark.parametrize("missing", ["plan", "code"])
def test_pushed_judgement_holds_unknown_when_origin_facts_cannot_be_read(service_plan, monkeypatch, missing):
    """AC-B3: the reason follows the origin fact without changing the chain transition."""
    p = service_plan
    monkeypatch.setattr(p.d, "work_complete_on_origin", lambda *_: None if missing == "plan" else True)
    monkeypatch.setattr(p.d, "new_code_on_origin", lambda *_: None if missing == "code" else True)
    rec = {**p.rec, "phase": "execute"}
    reports = [{"worker": "b", "state": "pushed", "epoch": p.rec["started"]}]
    row, ctx = p.d._chain_context(p.root, rec, reports, False)
    assert row.judge == "judge_pushed"
    hold = p.d.judge_pushed(ctx)
    assert isinstance(hold, p.d.Hold)
    assert (hold.reason, hold.actor) == ("unknown", "steward")


def test_service_plan_does_not_stop_a_same_second_replacement_after_green(service_plan, monkeypatch):
    """AC-B2: the ordinary tail still checks the full identity after a verdict."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", "0")
    queue_load = p.d.queue_load

    def replace_before_queue_read(root, **kw):
        if p.memo()["outcome"] == "green":
            p.replace()
        return queue_load(root, **kw)

    monkeypatch.setattr(p.d, "queue_load", replace_before_queue_read)
    assert p.tick() == 0 and not p.launches and p.record.exists()


def test_service_plan_projects_only_saved_evidence(service_plan, monkeypatch, capsys):
    """AC-B3: dry-run and controller view read saved state, including the full head."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", "22")
    assert p.tick() == 0
    saved = p.head()
    _git(p.root, "commit", "--allow-empty", "-qm", "unobserved head")
    before = p.history.read_bytes(), p.record.read_bytes(), p.calls.read_bytes()
    assert p.tick("--dry-run") == 0
    dry = capsys.readouterr().out
    assert saved in dry and "abort" in dry and p.head() not in dry
    item = next(i for i in p.d.controller_view(p.root)["items"] if i["subject"] == "b")
    assert item["plan_gate"]["last_observed_head"] == saved
    assert item["plan_gate"]["outcome"] == "abort"
    assert item["plan_gate"]["actor"] == "controller" and not item["plan_gate"]["retry_spent"]
    assert set(item["plan_gate"]) == {"last_observed_head", "outcome", "actor", "retry_spent"}
    assert "child text" not in dry
    assert (p.history.read_bytes(), p.record.read_bytes(), p.calls.read_bytes()) == before


def test_plain_autopilot_keeps_the_legacy_plan_memo(service_plan, monkeypatch):
    """AC-B3: foreground autopilot uses the legacy diagnostic and record."""
    p = service_plan
    monkeypatch.setenv("TEST_GATE_STATUS", "1")
    assert p.d.autopilot(p.root) == 0
    assert p.calls.read_text().splitlines() == [""]
    assert json.loads(p.record.read_text())["plan_gates_red"] == p.head()
    assert "plan_gate_actions" not in json.loads(p.history.read_text())
    assert p.tick() == 0  # legacy red at this head is held without inventing retry authority
    assert p.calls.read_text().splitlines() == [""] and not p.launches


def _plan_pass(out: Path, tier: int, work: str = "2026-10-09-fetch") -> None:
    """Attest a plan pass on the branch's current head, as attest.py writes it."""
    base = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    with (j / "2026-10-09-b.md").open("a") as fh:
        fh.write(f"REVIEW work={work}-plan tier={tier} reviewer=fresh model=cross "
                 f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "attest the plan")


def _planned_branch(out: Path, tier: int, plan_pass: bool):
    """A branch adding a Tier `tier` plan, its session reported `planned`."""
    _repo(out)
    _git(out, "checkout", "-q", "-b", "b")
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-10-09-fetch.md").write_text(f"# fetch\n\ntier: {tier}\nissue: #7\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan")
    if plan_pass:
        _plan_pass(out, tier)


def _chain_planned(mod, out, monkeypatch, *, phase="plan", plan_review=False, state="planned", branch="b",
                   cls=None, classes=None, tick=False, remote=False):
    now = time.time()
    rec = {"branch": branch, "issue": 7, "tier": None, "phase": phase, "started": now, "worktree": str(out),
           "plan_review": plan_review, **({"cls": cls} if cls else {}), **({"remote": True} if remote else {})}
    queued = []
    monkeypatch.setattr(mod, "records", lambda root: [rec])
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (None, rec))
    monkeypatch.setattr(mod._report, "read_reports",
                        lambda root, **_kw: [{"worker": branch, "state": state, "epoch": now}])
    monkeypatch.setattr(mod, "plan_gates", lambda wt: None)
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: 0)
    monkeypatch.setattr(mod, "plan_tier_on_origin", lambda root, b: None)
    monkeypatch.setattr(mod, "start", lambda root, *, issue, phase, plan_review=False, **_kw:
                        queued.append((phase, plan_review)) or (classes is not None and classes.append(_kw.get("cls")))
                        or 0)
    if tick:  # the real autopilot tick around the real chain
        monkeypatch.setattr(mod, "auto_reap_worktrees", lambda *_a: [])
        mod.autopilot(out)
    else:
        mod.chain(out)
    return queued


@pytest.mark.parametrize("armed", [False, True])
def test_armed_tier2_plan_review_dispatched_through_the_tick(render, tmp_path, monkeypatch, armed):
    """AC-5 (U1.6) with a real uncleared Tier 2 plan through the autopilot tick: armed, the plan
    goes to a dispatched plan review [R]; flag off, the chain waits on the plan session as
    before [P]."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 2, plan_pass=False)
    with (out / ".git/info/exclude").open("a") as fh:  # a host's local policy is not the worker's work
        fh.write("docs/process/model-policy.local.json\n")
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"autopilot": {"tier2_review": armed}}))
    queued = _chain_planned(_load_dispatch(out), out, monkeypatch, tick=True)
    assert queued == ([("review", True)] if armed else [])


def test_armed_tier2_keeps_the_remote_plan_route(render, tmp_path, monkeypatch):
    """Armed, a remotely routed plan keeps today's prompt — the controller cannot hand a remote
    plan to a dispatched review — and the tick leaves the remote record to its host."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 2, plan_pass=False)
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("docs/process/model-policy.local.json\n")
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"autopilot": {"tier2_review": True}}))
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    prompts = _started_prompts(mod, monkeypatch)
    assert mod.start(out, issue=73, phase="plan", tier=None, branch="73-p", title=None, dry_run=True) == 0
    assert "the controller dispatches the plan review" in prompts[-1]  # local: the handoff
    real_pp = mod.phase_policy
    monkeypatch.setattr(mod, "phase_policy", lambda policy, phase: {**real_pp(policy, phase), "remote": True})
    mod.start(out, issue=74, phase="plan", tier=None, branch="74-p", title=None, dry_run=True)
    assert "do not review the plan yourself" not in prompts[-1] and "/plan issue #74" in prompts[-1]
    _git(out, "checkout", "-q", "b")
    assert _chain_planned(mod, out, monkeypatch, tick=True, remote=True) == []


@pytest.mark.parametrize("tier,plan_pass,queued", [
    (2, False, []),                         # Tier 2: the plan session owes its subagent review
    (2, True, [("execute", False)]),
    (3, False, [("review", True)]),         # Tier 3: a dispatched plan review first
    (3, True, [("execute", False)]),
    (1, False, [("execute", False)]),       # Tier 0-1: no plan review
])
def test_chain_queues_execute_only_after_a_plan_review(render, tmp_path, monkeypatch, tier, plan_pass, queued):
    # #192: downstream a Tier 2 plan bounded bytes but not runtime and cited an
    # incomplete signature — found only after execute would have run
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, tier, plan_pass)
    assert _chain_planned(_load_dispatch(out), out, monkeypatch) == queued


def test_a_criss_cross_branch_gets_no_execute_without_its_plan_review(render, tmp_path, monkeypatch, capsys):
    # refute v2.75 r3: with two fork points the gate's merge base is ambiguous; its own
    # plans then read as none, and "no plan" queued execute past a Tier 3 plan review
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "b")
    (out / "f1.txt").write_text("1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "F1")
    _git(out, "checkout", "-q", "main")
    (out / "m1.txt").write_text("1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "M1")
    m1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "merge", "-q", "--no-ff", "-m", "M2", "b")
    _git(out, "checkout", "-q", "b")
    _git(out, "merge", "-q", "--no-ff", "-m", "F2", m1)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-10-19-big.md").write_text("# big\n\ntier: 3\nissue: #7\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan")
    _git(out, "update-ref", "refs/remotes/origin/main", "main")
    assert _chain_planned(_load_dispatch(out), out, monkeypatch) == []
    assert "no execute queued" in capsys.readouterr().err


def test_a_passed_plan_review_queues_execute(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=True)
    mod = _load_dispatch(out)
    assert _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True,
                          state="review-pass") == [("execute", False)]


@pytest.mark.parametrize("with_cap", [False, True])
def test_a_plan_review_pass_without_its_line_waits(render, tmp_path, monkeypatch, with_cap):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    if with_cap:
        _commit_cap_round(out, 1, "#7-plan")
        _commit_cap_round(out, 2, "7-plan")
    mod = _load_dispatch(out)
    assert _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True,
                          state="review-pass") == []


def test_a_plan_review_prompt_reviews_the_plan_not_the_code(render, tmp_path):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    p = mod.prompt_for("review", 7, 3, "b", "m", plan_review=True)
    assert "--plan-review" in p and "Refuting a plan" in p and "never edit the plan" in p
    assert "--plan-review" not in mod.prompt_for("review", 7, 3, "b", "m")


def test_a_plan_pass_counts_for_the_plan_text_it_reviewed(render, tmp_path, monkeypatch):
    # refutation: an issue id shared by two plans, or a plan edited after its
    # review, must not ride on another text's pass
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 2, plan_pass=True)
    mod = _load_dispatch(out)
    assert mod.plan_review_state(out, out) == (2, True)
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "\n- [ ] a task added after the review\n")
    _git(out, "commit", "-q", "-am", "edit the plan after its review")
    assert mod.plan_review_state(out, out) == (2, False)
    # a second plan of the same issue: the first one's fresh pass does not clear it
    _plan_pass(out, 2)
    (out / ".process-work/plans/2026-10-09-ios.md").write_text("# ios\n\ntier: 2\nissue: #7\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "second plan, same issue")
    assert mod.plan_review_state(out, out) == (2, False)
    _plan_pass(out, 2, work="7")  # attested by issue id, on a head holding both texts
    assert mod.plan_review_state(out, out) == (2, True)
    # #225: a skip line appended after the plan rides the attestation, as REFUTE lines do
    plan.write_text(plan.read_text() + "\nskipped cross-model work=7-plan: no second family on this host\n")
    _git(out, "commit", "-q", "-am", "docs: the plan review's reason")
    assert mod.plan_review_state(out, out) == (2, True)
    # ... but a DECISION binds the executor: added after the pass, the plan is due again
    plan.write_text(plan.read_text() + "\nDECISION 2026-10-14 owner: task 2 also rewrites the gate\n")
    _git(out, "commit", "-q", "-am", "docs: a decision after the review")
    assert mod.plan_review_state(out, out) == (2, False)


@pytest.mark.parametrize("case, due", [
    ("plan-no-pass", True),          # a first plan review
    ("plan-changed-after-pass", True),  # downstream #2480/#2483: the delta plan round
    ("plan-passed", False),
    ("plan-and-code", False),        # code to review
    ("tier-1", False),
    ("no-branch", False),
])
def test_a_review_start_tells_a_plan_review_from_a_code_review(render, tmp_path, case, due):
    """#203: a review session started for a changed plan took it for a code
    review and stopped with "no code"."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 1 if case == "tier-1" else 3, plan_pass=case in ("plan-passed", "plan-changed-after-pass"))
    if case == "plan-changed-after-pass":
        plan = out / ".process-work/plans/2026-10-09-fetch.md"
        plan.write_text(plan.read_text() + "- DECISION 2026-10-10: Laufzeit begrenzt.\n")
        _git(out, "commit", "-qam", "plan delta")
    if case == "plan-and-code":
        (out / "src").mkdir(exist_ok=True)
        (out / "src/fetch.py").write_text("x = 1\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "code")
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    reason = mod.plan_review_due(out, "nope" if case == "no-branch" else "b")
    assert bool(reason) is due, reason


def test_a_review_start_on_a_changed_plan_starts_a_plan_review(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _git(out, "checkout", "-q", "main")
    r = _dispatch(out, "start", "--issue", "7", "--phase", "review", "--branch", "b", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "dispatch: plan review —" in r.stdout and "Tier 3 plan has no pass" in r.stdout, r.stdout


def _with_origin(out: Path, tmp_path: Path) -> Path:
    bare = tmp_path.parent / f"{tmp_path.name}-origin.git"  # outside the rendered tree
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "origin", "main", "b")
    return bare


def test_the_review_mode_reads_origins_tip_not_a_stale_local_one(render, tmp_path):
    """Refute #203: local `b` held only the plan while origin carried code — the
    session reviews origin's state, so that decides."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _with_origin(out, tmp_path)
    plan_only = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "src").mkdir(exist_ok=True)
    (out / "src/fetch.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "code")
    _git(out, "push", "-q", "origin", "b")
    _git(out, "checkout", "-q", "main")
    _git(out, "branch", "-f", "b", plan_only)  # the local ref is stale
    _git(out, "update-ref", "-d", "refs/remotes/origin/b")  # and nothing fetched
    mod = _load_dispatch(out)
    assert mod.plan_review_due(out, "b") is None


def test_the_review_mode_reads_a_plan_delta_pushed_from_elsewhere(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=True)
    _with_origin(out, tmp_path)
    passed = _git(out, "rev-parse", "HEAD").stdout.strip()
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "- DECISION 2026-10-10: Laufzeit begrenzt.\n")
    _git(out, "commit", "-qam", "plan delta")
    _git(out, "push", "-q", "origin", "b")
    _git(out, "checkout", "-q", "main")
    _git(out, "branch", "-f", "b", passed)
    mod = _load_dispatch(out)
    assert mod.plan_review_due(out, "b")


def test_a_spec_kit_document_is_plan_text_for_the_review_mode(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    (out / "specs/7-fetch").mkdir(parents=True)
    (out / "specs/7-fetch/spec.md").write_text("# spec\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "spec")
    _git(out, "checkout", "-q", "main")
    assert _load_dispatch(out).plan_review_due(out, "b")


def test_plan_review_flag_forces_a_plan_review_on_a_branch_with_code(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    (out / "src").mkdir(exist_ok=True)
    (out / "src/fetch.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "code")
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    seen = []
    real = mod.prompt_for
    monkeypatch.setattr(mod, "prompt_for", lambda *a, **kw: seen.append(kw.get("plan_review")) or real(*a, **kw))
    for forced in (False, True):
        assert mod.start(out, issue=7, phase="review", tier=3, branch="b", title=None, dry_run=True,
                         plan_review=forced) == 0
    assert seen == [False, True]


def test_the_review_mode_reads_a_local_branch_ahead_of_origin(render, tmp_path):
    """Refute #203: an unpushed plan delta on a branch whose pushed plan has its
    pass — the worktree keeps the local state, so that decides."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=True)
    _with_origin(out, tmp_path)
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "- DECISION 2026-10-10: Laufzeit begrenzt.\n")
    _git(out, "commit", "-qam", "plan delta, not pushed")
    _git(out, "checkout", "-q", "main")
    assert _load_dispatch(out).plan_review_due(out, "b")


def test_the_review_mode_fetches_a_plan_delta_it_has_not_seen(render, tmp_path):
    """The delta exists only on origin, pushed from another clone: it is fetched."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=True)
    bare = _with_origin(out, tmp_path)
    other = tmp_path.parent / f"{tmp_path.name}-other"
    subprocess.run(["git", "clone", "-q", "-b", "b", str(bare), str(other)], check=True)
    _git(other, "config", "user.email", "t@t")
    _git(other, "config", "user.name", "t")
    _git(other, "config", "commit.gpgsign", "false")
    plan = other / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "- DECISION 2026-10-10: Laufzeit begrenzt.\n")
    _git(other, "commit", "-qam", "plan delta elsewhere")
    _git(other, "push", "-q", "origin", "b")
    _git(out, "checkout", "-q", "main")
    assert _load_dispatch(out).plan_review_due(out, "b")


# --- #207: plan_review_due fails closed; #204: one rule for a branch's own plans ----------

def test_an_origin_that_cannot_be_asked_is_a_code_review(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    assert mod.plan_review_due(out, "b")  # no origin at all: the local branch decides
    _git(out, "remote", "add", "origin", str(tmp_path / "gone.git"))
    assert mod.plan_review_due(out, "b") is None  # unreachable: no "absent branch"


def test_a_remote_session_is_judged_by_origin_alone(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=True)
    _with_origin(out, tmp_path)
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "- DECISION 2026-10-10: Laufzeit begrenzt.\n")
    _git(out, "commit", "-qam", "plan delta, not pushed")
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    assert mod.plan_review_due(out, "b")  # a local worktree keeps the delta
    assert mod.plan_review_due(out, "b", remote=True) is None  # a remote worker sees origin's passed plan


def test_a_dry_run_fetches_nothing(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=True)
    bare = _with_origin(out, tmp_path)
    other = tmp_path.parent / f"{tmp_path.name}-other"
    subprocess.run(["git", "clone", "-q", "-b", "b", str(bare), str(other)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _git(other, "config", k, v)
    plan = other / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "- DECISION 2026-10-10: Laufzeit begrenzt.\n")
    _git(other, "commit", "-qam", "plan delta elsewhere")
    _git(other, "push", "-q", "origin", "b")
    _git(out, "checkout", "-q", "main")
    r = _dispatch(out, "start", "--issue", "7", "--phase", "review", "--branch", "b", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert not (out / ".git/FETCH_HEAD").exists()
    origin_tip = _git(out, "ls-remote", "origin", "refs/heads/b").stdout.split()[0]
    assert subprocess.run(["git", "cat-file", "-e", origin_tip], cwd=out).returncode != 0


def test_a_path_that_is_not_utf8_is_a_code_review_not_a_crash(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    odd = out / os.fsdecode(b".process-work/notes-\xff.md")
    odd.parent.mkdir(parents=True, exist_ok=True)
    odd.write_text("x\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a name git keeps as bytes")
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    assert mod.plan_review_due(out, "b") is None
    assert mod.start(out, issue=7, phase="review", tier=3, branch="b", title=None, dry_run=True) == 0


def test_a_waived_plan_owes_no_plan_review(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "\nreview-waived: owner decision 2026-10-12\n")
    _git(out, "commit", "-qam", "waive")
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    assert mod.plan_review_due(out, "b") is None
    assert mod.plan_review_state_at(out, _git(out, "rev-parse", "b").stdout.strip()) == (3, True)


def test_a_failed_diff_is_no_plan_only_branch(render, tmp_path, monkeypatch):
    """Mutant #207: the diff's return code ignored read an empty list as "plans only"."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    real = mod._git
    monkeypatch.setattr(mod, "_git", lambda root, *a: subprocess.CompletedProcess(a, 128, "", "boom")
                        if a[:1] == ("diff",) else real(root, *a))
    assert mod.plan_review_due(out, "b") is None


def test_code_moved_into_bookkeeping_is_code_to_review(render, tmp_path):
    """Mutant #207: without --no-renames a source file moved under .process-work/
    showed only its new path, and the branch looked like plans only."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    (out / "src").mkdir(exist_ok=True)
    (out / "src/fetch.py").write_text("x = 1\n" * 20)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "code on main")
    _git(out, "checkout", "-q", "-b", "b")
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-10-09-fetch.md").write_text("# fetch\n\ntier: 3\nissue: #7\n\n## Decisions\n")
    _git(out, "mv", "src/fetch.py", ".process-work/fetch.py")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan, and code moved")
    _git(out, "checkout", "-q", "main")
    assert _load_dispatch(out).plan_review_due(out, "b") is None


def test_only_a_review_start_asks_for_a_plan_review(render, tmp_path, monkeypatch):
    """Mutant #207: the phase guard dropped made an execute start a plan review."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    seen = []
    real = mod.prompt_for
    monkeypatch.setattr(mod, "prompt_for", lambda *a, **kw: seen.append(kw.get("plan_review")) or real(*a, **kw))
    for forced in (False, True):
        assert mod.start(out, issue=7, phase="execute", tier=3, branch="b", title=None, dry_run=True,
                         plan_review=forced) == 0
    assert seen == [False, False]


def _epic_on_main(out: Path, *, issue: int, passed: bool) -> str:
    """A Tier 3 plan already on main; a branch `<issue>-slice` changes only it."""
    _repo(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    rel = ".process-work/plans/2026-10-01-epic.md"
    (out / rel).write_text("# epic\n\ntier: 3\nissue: #70\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "epic plan on main")
    _git(out, "checkout", "-q", "-b", f"{issue}-slice")
    (out / rel).write_text((out / rel).read_text() + "- DECISION 2026-10-12: slice first.\n")
    _git(out, "commit", "-qam", "change the epic plan")
    if passed:
        _plan_pass(out, 3, work="2026-10-01-epic")
    return rel


def test_a_branch_changing_its_plan_on_main_gets_a_plan_review(render, tmp_path):
    """#204: dispatch counted only added plans; the train also counts a plan on the
    base that declares one of the branch's issues — now one rule."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    rel = _epic_on_main(out, issue=70, passed=False)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    due = mod.plan_review_due_plans(out, "70-slice")
    assert due and due[1] == [rel], due
    assert f"`{rel}`" in mod.prompt_for("review", 70, 3, "70-slice", "m", plan_review=True, plan_paths=due[1])
    # a plan on main for another issue is not this branch's own
    out2 = render(tmp_path / "other", {"project_name": "d", "modules": {}})
    _epic_on_main(out2, issue=71, passed=False)
    _git(out2, "checkout", "-q", "main")
    assert _load_dispatch(out2).plan_review_due(out2, "71-slice") is None


def test_the_plan_pass_of_a_changed_main_plan_lets_the_chain_go_on(render, tmp_path):
    """Plan review #204, MAJOR-4: the chain asks with the branch, or it waits forever."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _epic_on_main(out, issue=70, passed=True)
    mod = _load_dispatch(out)
    assert mod.plan_review_state(out, out, "70-slice") == (3, True)
    assert mod.plan_review_state(out, out) == (None, False)  # without the branch: no own plan


def test_completion_and_tier_ask_only_the_branchs_added_plans(render, tmp_path):
    """Plan review #204, MAJOR-1: an epic's plan a package changes is not the package's to finish."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    rel = _epic_on_main(out, issue=70, passed=False)
    mod = _load_dispatch(out)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert mod.own_plans_at(out, head, "70-slice") == []
    assert mod.own_plans_at(out, head, "70-slice", include_base=True) == [rel]



def test_a_package_ticking_its_epics_plan_is_judged_by_its_own_plan(render, tmp_path):
    """Refute v2.66 BLOCKER: the epic's plan on main counted as the package's own,
    and the chain waited for an epic pass the package's plan review never gives."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _epic_on_main(out, issue=70, passed=False)  # 70-slice changes the epic plan
    plans = out / ".process-work/plans"
    (plans / "2026-10-12-pkg.md").write_text("# pkg\n\ntier: 2\nissue: #72\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "the package's own plan")
    _plan_pass(out, 2, work="2026-10-12-pkg")
    mod = _load_dispatch(out)
    mod._remember_issue(out, 72, "70-slice")  # dispatched for the package's issue, not the epic's
    assert mod.plan_review_state(out, out, "70-slice") == (2, True)
    _git(out, "checkout", "-q", "main")
    assert mod.plan_review_due(out, "70-slice") is None


def test_a_branch_adding_a_delta_plan_still_owes_its_main_plan_a_review(render, tmp_path, capsys,
                                                                       monkeypatch):
    """Refute v2.66 round 2: deciding by "adds a plan" skipped the amended Tier 3
    plan of the very issue the branch was dispatched for."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    rel = _epic_on_main(out, issue=70, passed=False)  # 70-slice amends #70's plan on main
    (out / ".process-work/plans/2026-10-12-delta.md").write_text("# delta\n\ntier: 2\nissue: #70\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a delta plan")
    _plan_pass(out, 2, work="2026-10-12-delta")
    mod = _load_dispatch(out)
    mod._remember_issue(out, 70, "70-slice")
    assert mod.plan_review_state(out, out, "70-slice") == (3, False)
    assert mod.uncleared_plans(out, _git(out, "rev-parse", "HEAD").stdout.strip(), "70-slice") == [rel]
    # the chain says which pass it waits for
    _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True, state="review-pass",
                   branch="70-slice")
    assert f"waiting for the `-plan` pass on its worktree for {rel}" in capsys.readouterr().out


def test_the_chain_passes_the_branch_to_the_plan_pass_it_waits_for(render, tmp_path, monkeypatch):
    """Review v2.66: the chain asked without the branch and waited forever on a main plan's pass."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _epic_on_main(out, issue=70, passed=True)
    mod = _load_dispatch(out)
    assert _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True, state="review-pass",
                          branch="70-slice") == [("execute", False)]


@pytest.mark.parametrize("forced", [False, True])
def test_a_plan_review_start_names_the_due_plans(render, tmp_path, monkeypatch, forced):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    rel = _epic_on_main(out, issue=70, passed=False)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    seen = []
    real = mod.prompt_for
    monkeypatch.setattr(mod, "prompt_for", lambda *a, **kw: seen.append(kw.get("plan_paths")) or real(*a, **kw))
    assert mod.start(out, issue=70, phase="review", tier=3, branch="70-slice", title=None, dry_run=True,
                     plan_review=forced) == 0
    assert seen == [[rel]], seen


def test_a_remote_review_start_asks_with_origin_alone(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    real_pp = mod.phase_policy
    monkeypatch.setattr(mod, "phase_policy", lambda policy, phase: {**real_pp(policy, phase), "remote": True})
    asked = []
    monkeypatch.setattr(mod, "plan_review_due_plans", lambda root, b, **kw: asked.append(kw) or None)
    mod.start(out, issue=7, phase="review", tier=3, branch="b", title=None, dry_run=True)
    assert asked and asked[0].get("remote") is True and asked[0].get("fetch") is False, asked


@pytest.mark.parametrize("passed,queued", [(False, [("review", True)]), (True, [("execute", False)])])
def test_a_planned_branch_changing_its_main_plan_gets_its_plan_review_first(render, tmp_path, monkeypatch,
                                                                             passed, queued):
    """#204 on the chain: without the branch the main plan was no plan, and execute ran unreviewed."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _epic_on_main(out, issue=70, passed=passed)
    assert _chain_planned(_load_dispatch(out), out, monkeypatch, branch="70-slice") == queued


def test_an_invalid_stale_threshold_is_said_not_swallowed(render, tmp_path, capsys):
    """Kenni #2564: a typo in `stale_minutes` silently fell back to the tower's default."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"stale_minutes": "sixty"}))
    assert mod.stale_minutes(out) is None
    err = capsys.readouterr().err
    assert "ignoring the policy for the stale threshold" in err and "stale_minutes" in err
    # a policy of the wrong shape is said too, never a crash of the tower (refute)
    policy = out / "docs/process/model-policy.json"
    (out / "docs/process/model-policy.local.json").unlink()
    good = policy.read_text()
    for bad in ("[1]", json.dumps({**json.loads(good), "phases": [1]}),
                json.dumps({**json.loads(good), "tiers": [1]}),
                json.dumps({**json.loads(good), "tiers": {"2": [1]}}),
                json.dumps({**json.loads(good), "default": [1]})):
        policy.write_text(bad)
        assert mod.stale_minutes(out) is None
        assert "ignoring the policy" in capsys.readouterr().err
    # no policy at all: the default is meant, nothing to say
    policy.unlink()
    assert mod.stale_minutes(out) is None and capsys.readouterr().err == ""


def test_dispatch_judges_the_branch_by_the_gates_fork_point(render, tmp_path):
    """#207 item 5: dispatch had a fork-point rule of its own — a ref that already
    contains the tip answered with the tip itself, so nothing looked changed. One rule
    now: `check_review.merge_base`, and no base is a code review."""
    out = render(tmp_path, {"project_name": "d"})
    run = lambda *a: subprocess.run(["git", *a], cwd=out, capture_output=True, text=True, check=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    run("add", "-A")
    run("commit", "-q", "-m", "base")
    run("checkout", "-q", "-b", "feat")
    (out / "x.py").write_text("X = 1\n")
    run("add", "-A")
    run("commit", "-q", "-m", "code")
    probe = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, 'scripts/process'); "
             "import dispatch, check_review; "
             "print(repr(dispatch._integration_base(__import__('pathlib').Path('.'), 'HEAD')), "
             "repr(check_review.merge_base(__import__('pathlib').Path('.'), 'HEAD') or ''))")
    got = subprocess.run([sys.executable, "-c", probe], cwd=out, capture_output=True, text=True)
    a, b = got.stdout.split()
    assert a == b and a != "''", got.stdout + got.stderr
    run("checkout", "-q", "main")
    run("merge", "-q", "--ff-only", "feat")  # main now contains the tip
    run("checkout", "-q", "feat")
    got = subprocess.run([sys.executable, "-c", probe], cwd=out, capture_output=True, text=True)
    a, b = got.stdout.split()
    assert a == b, got.stdout + got.stderr
    tip = run("rev-parse", "HEAD").stdout.strip()
    assert tip not in a, "a ref containing the tip is no fork point"


def test_fork_problem_fails_closed_when_git_cannot_run(render, tmp_path):
    """#430: a checkout git cannot read is no branch without a range — a plan review
    must not be skipped on it."""
    out = render(tmp_path, {"project_name": "d"})
    mod = _load_dispatch(out)
    assert mod.fork_problem(out, "HEAD") is None  # Wächter: a plain tree has no range
    (out / ".git").write_text(f"gitdir: {tmp_path}/gone/.git/worktrees/d\n")
    why = mod.fork_problem(out, "HEAD")
    assert why and "git cannot run" in why, why


def _with_class(out: Path) -> None:
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["classes"] = {"mechanical": {"plan": "small-x", "execute": "small-x"}}
    pol.write_text(json.dumps(data))


def test_start_and_queue_take_the_task_class(render, tmp_path):
    """#270: only `policy` knew `--class`; a start and a queued line now pick the class
    cell, and the class is chosen once, at queue time."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _with_class(out)
    _repo(out)
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--tier", "2", "--class", "mechanical",
                  "--dry-run")
    assert r.returncode == 0 and "small-x" in r.stdout, r.stdout + r.stderr
    r = _dispatch(out, "queue", "add", "--issue", "7", "--phase", "plan", "--tier", "2", "--class", "mechanical")
    assert r.returncode == 0 and "class mechanical" in r.stdout, r.stdout + r.stderr
    r = _dispatch(out, "queue", "add", "--issue", "8", "--phase", "plan", "--class", "mechanicl")
    assert r.returncode != 0 and "mechanicl" in r.stdout + r.stderr


def test_the_task_class_travels_through_the_queue_to_the_next_phase(render, tmp_path, monkeypatch):
    """#270 refute: chain and drain carried the class untested."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _with_class(out)
    _planned_branch(out, 1, plan_pass=False)
    seen = []
    assert _chain_planned(_load_dispatch(out), out, monkeypatch, cls="mechanical", classes=seen) \
        == [("execute", False)]
    assert seen == ["mechanical"]


def test_a_class_the_policy_lost_leaves_a_hand_queue_hint(render, tmp_path, monkeypatch, capsys):
    """Refute of #270: `queue_add` refuses an unknown class with SystemExit; chain caught
    only OSError, so one lost class stopped the whole chain run."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 1, plan_pass=False)
    assert _chain_planned(_load_dispatch(out), out, monkeypatch, cls="gone") == []
    err = capsys.readouterr().err
    assert "could not be queued" in err and "--class gone" in err, err


def test_an_empty_task_class_is_refused(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    r = _dispatch(out, "policy", "--class", "")
    assert r.returncode != 0 and "task class" in r.stdout + r.stderr


def test_a_failed_report_ends_the_phase(render, tmp_path):
    """#270: a crash or timeout is over, so chain stops the session instead of waiting."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    for phase in ("plan", "execute", "review"):
        assert mod.phase_over(out, {"branch": "7-work", "phase": phase}, {"state": "failed"}) is True


def test_a_status_file_travels_from_the_policy_cell_to_the_tower(render, tmp_path):
    """Cross-model review: tests wrote `status_file` into the record by hand, so neither
    `start` storing it nor the tower's `sessions()` reading it was pinned."""
    from datetime import datetime, timezone
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["tiers"]["2"]["plan"] = {"model": "m-status", "status_file": ".harness/status.json"}
    pol.write_text(json.dumps(data))
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--tier", "2", "--branch", "b7")
    assert r.returncode == 0, r.stderr
    try:
        rec = next(x for x in _load_dispatch(out).records(out) if x["branch"] == "b7")
        status = Path(rec["worktree"]) / ".harness/status.json"
        assert rec["status_file"] == str(status), rec
        status.parent.mkdir(parents=True, exist_ok=True)
        status.write_text(json.dumps({"updated_at": datetime.now(timezone.utc).isoformat()}))
        r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json", "--section", "sessions"],
                           cwd=out, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        row = next(s for s in json.loads(r.stdout)["sessions"] if s["branch"] == "b7")
        assert row["status_minutes_ago"] == 0, row
    finally:
        _dispatch(out, "stop", "b7", "--force")


# --- #376: a Tier 0/1 start without an own plan runs the quick flow ---


def _start_prompt(mod, out, monkeypatch, *, tier, branch="b", issue=7):
    """The prompt a dry-run execute start builds, or None when it refused."""
    seen = []
    real = mod.prompt_for
    monkeypatch.setattr(mod, "prompt_for", lambda *a, **kw: seen.append(real(*a, **kw)) or seen[-1])
    rc = mod.start(out, issue=issue, phase="execute", tier=tier, branch=branch, title=None, dry_run=True)
    return (seen[-1] if seen else None), rc


def _code_branch(out: Path) -> None:
    """A branch `b` with code and no plan of its own."""
    _repo(out)
    _git(out, "checkout", "-q", "-b", "b")
    (out / "src").mkdir(exist_ok=True)
    (out / "src/fix.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "code")


@pytest.mark.parametrize("tier", [0, 1])
def test_a_tier_0_or_1_start_without_an_own_plan_sends_quick(render, tmp_path, monkeypatch, tier):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _code_branch(out)
    _with_origin(out, tmp_path)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    prompt, rc = _start_prompt(mod, out, monkeypatch, tier=tier)
    assert rc == 0 and prompt.startswith("/quick issue #7"), prompt
    assert "acceptance criteria" in prompt and "root cause" in prompt
    assert f"attest.py --work 7 --tier {tier}" in prompt and "review-pass" in prompt
    assert "needs /plan" in prompt and "write no plan" in prompt
    assert "## Decisions" not in prompt and "/execute" not in prompt


@pytest.mark.parametrize("where", ["plan", "speckit", "local-only"])
def test_a_tier_1_start_with_an_own_tier_1_plan_keeps_the_plan(render, tmp_path, monkeypatch, where):
    """A Tier 1 plan from a plan session (the chain queues its execute at the
    plan session's --tier 1) is the plan to execute; a plan not pushed yet too."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    if where == "speckit":
        _repo(out)
        _git(out, "checkout", "-q", "-b", "b")
        (out / "specs/7-fix").mkdir(parents=True)
        (out / "specs/7-fix/plan.md").write_text("# fix\n\ntier: 1\nissue: #7\n")
        (out / "specs/7-fix/tasks.md").write_text("- [ ] T1 fix\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "spec plan")
        _with_origin(out, tmp_path)
    elif where == "local-only":
        _code_branch(out)
        _with_origin(out, tmp_path)  # origin holds b without the plan
        plans = out / ".process-work/plans"
        plans.mkdir(parents=True, exist_ok=True)
        (plans / "2026-10-09-fix.md").write_text("# fix\n\ntier: 1\nissue: #7\n\n## Decisions\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "plan, not pushed")
    else:
        _planned_branch(out, 1, plan_pass=False)
        _with_origin(out, tmp_path)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    prompt, rc = _start_prompt(mod, out, monkeypatch, tier=1)
    assert rc == 0 and prompt.startswith("/execute the committed plan for issue #7"), prompt


def test_a_tier_1_start_over_a_tier_2_plan_runs_that_plan(render, tmp_path, monkeypatch):
    """The branch's plan decides, whatever --tier says (a plan session started at
    --tier 1 that wrote a Tier 2 plan): never /quick over a plan."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 2, plan_pass=True)
    _with_origin(out, tmp_path)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    prompt, rc = _start_prompt(mod, out, monkeypatch, tier=1)
    assert rc == 0 and prompt.startswith("/execute the committed plan"), prompt


def test_a_tier_1_start_refuses_when_origin_cannot_be_asked(render, tmp_path, monkeypatch, capsys):
    """An unreachable origin is no "no plan": it may hold the branch's plan."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _code_branch(out)
    _git(out, "checkout", "-q", "main")
    _git(out, "remote", "add", "origin", str(tmp_path / "gone.git"))
    mod = _load_dispatch(out)
    prompt, rc = _start_prompt(mod, out, monkeypatch, tier=1)
    err = capsys.readouterr().err
    assert rc == 3 and prompt is None and "origin" in err and "plan" in err, err


@pytest.mark.parametrize("branch,remote,refused", [("paket-b", True, True), ("26-fix", True, False),
                                                    ("paket-b", False, False)])
def test_a_remote_quick_start_needs_a_branch_leading_with_its_issue(render, tmp_path, monkeypatch, capsys,
                                                                    branch, remote, refused):
    """#384: the quick run attests its issue on the steward's host, which knows
    a remote branch's issue by its name alone — a remote start elsewhere would
    attest nothing; a local one keeps its placement."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _code_branch(out)
    _with_origin(out, tmp_path)
    _git(out, "branch", branch, "b")
    _git(out, "push", "-q", "origin", branch)
    _git(out, "checkout", "-q", "main")
    mod = _load_dispatch(out)
    real_pp = mod.phase_policy
    monkeypatch.setattr(mod, "phase_policy", lambda policy, phase: {**real_pp(policy, phase), "remote": remote})
    prompt, rc = _start_prompt(mod, out, monkeypatch, tier=1, branch=branch, issue=26)
    err = capsys.readouterr().err
    if refused:
        assert rc == 3 and prompt is None, (rc, err)
        assert "a remote quick run attests its issue by the branch name" in err and "`26-…`" in err, err
    else:
        assert rc == 0 and prompt.startswith("/quick issue #26"), (rc, err, prompt)


def test_a_quick_start_records_quick(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    r = _dispatch(out, "start", "--issue", "7", "--phase", "execute", "--tier", "1", "--branch", "b7")
    assert r.returncode == 0, r.stderr
    try:
        rec = next(x for x in _load_dispatch(out).records(out) if x["branch"] == "b7")
        assert rec.get("quick") is True, rec
    finally:
        _dispatch(out, "stop", "b7", "--force")
    r = _dispatch(out, "start", "--issue", "8", "--phase", "execute", "--tier", "2", "--branch", "b8")
    assert r.returncode == 0, r.stderr
    try:
        rec = next(x for x in _load_dispatch(out).records(out) if x["branch"] == "b8")
        assert not rec.get("quick"), rec
    finally:
        _dispatch(out, "stop", "b8", "--force")


def test_a_quick_runs_review_pass_ends_its_phase_and_frees_the_session(render, tmp_path, monkeypatch, capsys):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    quick = {"branch": "q", "issue": 7, "tier": 1, "phase": "execute", "quick": True, "started": 1}
    monkeypatch.setattr(mod, "work_complete_on_origin", lambda *a, **kw: None)  # no plan to read
    assert mod.phase_over(out, quick, {"state": "review-pass"}) is True
    assert mod.phase_over(out, quick, {"state": "pushed"}) is False  # the self-check is still to come
    assert mod.phase_over(out, {**quick, "quick": False}, {"state": "review-pass"}) is False
    recs = [quick, {**quick, "branch": "p", "issue": 8}]
    reports = [{"worker": "q", "state": "review-pass", "epoch": 2}, {"worker": "p", "state": "pushed", "epoch": 2}]
    stopped = []
    monkeypatch.setattr(mod, "records", lambda root: recs)
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (None, next(r for r in recs if r["branch"] == b)))
    monkeypatch.setattr(mod._report, "read_reports", lambda root, **_kw: reports)
    monkeypatch.setattr(mod, "new_code_on_origin", lambda root, b, **_kw: True)
    monkeypatch.setattr(mod, "_attested_origin_tip", lambda root, b: "a" * 40)
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: stopped.append(b) or 0)
    monkeypatch.setattr(mod, "start", lambda root, **_kw: 0)
    mod.chain(out)
    err = capsys.readouterr()
    assert stopped == ["q"] and mod.queue_load(out) == [], err
    assert "cannot read its plan" not in err.err + err.out


def _conflicting_branch(root: Path, branch: str, rel: str = "widget.py") -> None:
    """`branch` and main change `rel` differently: the branch conflicts with main."""
    _git(root, "checkout", "-q", "-b", branch)
    _commit_file(root, rel, "w = 1\n", "branch: widget")
    _git(root, "checkout", "-q", "main")
    _commit_file(root, rel, "w = 2\n", "main: widget")


def test_a_code_review_of_a_branch_that_conflicts_with_main_is_not_started(render, tmp_path):
    """#379: the train would drop it anyway — later, after a whole review."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "clean")
    _commit_file(out, "gadget.py", "g = 1\n", "branch: gadget")
    _git(out, "checkout", "-q", "main")
    _conflicting_branch(out, "feat")
    # a clean branch starts as before
    r = _dispatch(out, "start", "--issue", "6", "--phase", "review", "--tier", "2", "--branch", "clean", "--dry-run")
    assert r.returncode == 0 and "would start review" in r.stdout, r.stderr
    assert "conflict" not in r.stderr and "could not check" not in r.stderr
    r = _dispatch(out, "start", "--issue", "5", "--phase", "review", "--tier", "2", "--branch", "feat", "--dry-run")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "widget.py" in r.stderr and "merge main into the branch" in r.stderr, r.stderr
    assert "would start" not in r.stdout
    # a plan review does not touch the code: not checked
    r = _dispatch(out, "start", "--issue", "5", "--phase", "review", "--tier", "2", "--branch", "feat",
                  "--plan-review", "--dry-run")
    assert r.returncode == 0 and "would start review" in r.stdout, r.stderr
    assert "conflict" not in r.stderr


def test_the_chain_queues_no_review_of_a_branch_that_conflicts_with_main(render, tmp_path, monkeypatch):
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    work = _origin_pair(tmp_path)  # on branch w
    _commit_file(work, "a.py", "a = 1\n", "code")
    _git(work, "push", "-q", "origin", "w")
    _git(work, "checkout", "-q", "main")
    _commit_file(work, "a.py", "a = 2\n", "main moves")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "fetch", "-q", "origin")
    recs = [{"branch": "w", "issue": 2, "tier": 2, "phase": "execute", "started": 1}]
    stopped, started = [], []
    monkeypatch.setattr(mod, "records", lambda root: recs)
    monkeypatch.setattr(mod, "_load_record", lambda root, b: (None, recs[0]))
    monkeypatch.setattr(mod._report, "read_reports", lambda root, **_kw: [{"worker": "w", "state": "pushed", "epoch": 1}])
    monkeypatch.setattr(mod, "new_code_on_origin", lambda root, b, **_kw: True)
    monkeypatch.setattr(mod, "work_complete_on_origin", lambda root, b: True)
    monkeypatch.setattr(mod, "stop", lambda root, b, **kw: stopped.append(b) or 0)
    monkeypatch.setattr(mod, "queue_add", lambda root, **kw: started.append(kw["phase"]))
    mod.chain(work)
    assert stopped == [] and started == []


def test_a_code_review_start_judges_origins_tip_not_a_stale_local_ref(render, tmp_path):
    """Refute v2.87: local `feat` still conflicts, origin's `feat` merged main in —
    the session reviews origin's tip, so that decides; a stale ref never refuses."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _conflicting_branch(out, "feat")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(out, "remote", "add", "origin", str(bare))
    stale = _git(out, "rev-parse", "feat").stdout.strip()
    _git(out, "checkout", "-q", "feat")
    _git(out, "merge", "-q", "-X", "theirs", "main", "-m", "merge main")
    _git(out, "push", "-q", "origin", "main", "feat")
    _git(out, "checkout", "-q", "main")
    _git(out, "branch", "-f", "feat", stale)  # the local ref lags behind origin
    r = _dispatch(out, "start", "--issue", "5", "--phase", "review", "--tier", "2", "--branch", "feat", "--dry-run")
    assert r.returncode == 0 and "would start review" in r.stdout, r.stdout + r.stderr
    assert "widget.py" not in r.stderr


def test_a_tier_1_start_refuses_in_a_clone_without_the_fork(render, tmp_path, monkeypatch, capsys):
    """Refute v2.87: a shallow clone has no fork point — no fork reads as no
    plan, so a branch carrying its own plan went to /quick."""
    src = render(tmp_path / "src", {"project_name": "d", "modules": {}})
    _planned_branch(src, 1, plan_pass=False)
    _git(src, "checkout", "-q", "main")
    for i in range(4):
        _commit_file(src, f"m{i}.py", f"m = {i}\n", f"main {i}")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], check=True)
    out = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "2", "--single-branch", "-b", "main",
                    f"file://{bare}", str(out)], check=True)
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    mod = _load_dispatch(src)
    quick, why = mod.quick_start(out, "b")
    assert not quick and why and "no fork point" in why and "--unshallow" in why, why


def test_say_presses_no_enter_into_a_dialog_that_opened_while_typing(render, tmp_path, monkeypatch, capsys):
    """Refute v2.90: an empty line before typing, a permission dialog after — Enter would
    have picked option 1 and approved the command."""
    dialog = ("❯ go on\nBash command\n  rm -rf build\n"
              "Do you want to proceed?\n❯ 1. Yes\n  2. No\n")
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [_tui(), dialog])
    assert mod.say(out, "w1", "go on") == 5
    assert "Enter" not in pane.keys and "typed, not sent" in capsys.readouterr().err


def test_say_reports_nothing_delivered_when_the_typed_text_never_showed(render, tmp_path, monkeypatch, capsys):
    """Refute v2.90: the keys went nowhere (copy mode) — the line stays empty; no Enter,
    no "said"."""
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [_tui(), _tui(), _tui()])
    assert mod.say(out, "w1", "the lane is free") == 6
    assert pane.keys == ["the lane is free", "C-u"]
    assert "does not show the typed text" in capsys.readouterr().err


def test_typed_text_that_starts_like_a_list_item_is_the_input_line(render, tmp_path, monkeypatch):
    """DeepSeek v2.90: `❯ 1. do this` with no dialog on screen is typed text, not an option."""
    text = "1. do this first"
    out, mod, pane = _say_setup(render, tmp_path, monkeypatch, [_tui(), _tui(text), _tui()])
    assert mod.say(out, "w1", text) == 0 and pane.keys == [text, "Enter"]


# --- steering: the WIP limit of a first start, the track, the growth note (v2.97 B2-B4) --------

def _steering(out: Path, **steering) -> None:
    (out / "docs/process/optimization.local.json").write_text(json.dumps({"steering": steering}))


def _wip_repo(render, tmp_path, marker: Path | None = None, **steering) -> Path:
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    seen = (f'echo "track=$PROCESS_TRACK sync=$PROCESS_REPORT_SYNC" >> {marker}\n' if marker else "")
    _fake_command(out, seen + "sleep 30\n")
    pol = out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["max_workers"] = 6
    pol.write_text(json.dumps(data))
    _steering(out, **steering)
    return out


def _events(out: Path) -> list[dict]:
    path = out / ".git/process-gate-events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _stop_all(out: Path, *branches: str) -> None:
    for b in branches:
        _dispatch(out, "stop", b, "--force")


def _wait_for(path: Path, lines: int = 1) -> list[str]:
    deadline = time.time() + 10
    while time.time() < deadline and (not path.exists() or len(path.read_text().splitlines()) < lines):
        time.sleep(0.1)
    return path.read_text().splitlines()


TRACKS = {"tracks": {"A": "product", "B": "platform"}, "wip_per_track": 1, "process_issues_in_progress": 1}


def test_a_first_start_at_the_tracks_limit_is_refused_and_the_override_recorded(render, tmp_path):
    marker = tmp_path / "seen"
    out = _wip_repo(render, tmp_path, marker, **TRACKS)
    try:
        r = _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1", "--track", "A")
        assert r.returncode == 0, r.stderr
        r = _dispatch(out, "start", "--issue", "2", "--phase", "plan", "--branch", "b2")
        assert r.returncode == 3 and "--track" in r.stderr and "A, B, process" in r.stderr
        r = _dispatch(out, "start", "--issue", "2", "--phase", "plan", "--branch", "b2", "--track", "C")
        assert r.returncode == 3 and "unknown track C" in r.stderr
        r = _dispatch(out, "start", "--issue", "2", "--phase", "plan", "--branch", "b2", "--track", "A")
        assert r.returncode == 3, r.stderr
        assert "track A" in r.stderr and "limit 1" in r.stderr and "#1" in r.stderr
        assert "may undercount" in r.stdout + r.stderr  # no origin: the other hosts are not read
        [refused] = _events(out)
        assert refused["gate"] == "wip" and refused["outcome"] == "refused" and refused["mode"] == "block"
        # the first phase is checked whatever its name: a brainstorm, a quick execute (dry runs log nothing)
        for phase, tier in (("brainstorm", "2"), ("execute", "1")):
            r = _dispatch(out, "start", "--issue", "3", "--phase", phase, "--tier", tier, "--branch", "b3",
                          "--track", "A", "--dry-run")
            assert r.returncode == 3 and "track A" in r.stderr, (phase, r.stderr)
        assert len(_events(out)) == 1
        # another track has its own limit
        assert _dispatch(out, "start", "--issue", "4", "--phase", "plan", "--branch", "b4", "--track", "B",
                         "--dry-run").returncode == 0
        r = _dispatch(out, "start", "--issue", "2", "--phase", "plan", "--branch", "b2", "--track", "A",
                      "--over-wip", "owner: the release fix cannot wait")
        assert r.returncode == 0, r.stderr
        override = _events(out)[-1]
        assert {k: override[k] for k in ("gate", "mode", "outcome", "override", "track", "limit", "in_progress",
                                         "reason", "issue")} == {
            "gate": "wip", "mode": "block", "outcome": "override", "override": True, "track": "A", "limit": 1,
            "in_progress": [1], "reason": "owner: the release fix cannot wait", "issue": 2}
        assert _wait_for(marker)[0] == "track=A sync=1"  # the worker inherits the track and syncs
    finally:
        _stop_all(out, "b1", "b2")


def test_a_first_start_reports_its_claim_so_the_other_host_can_count_it(render, tmp_path):
    """A local record is never fetched by another host: a first start under `steering` writes a
    `started` report with issue and track (and tries to publish it); a later phase writes none."""
    out = _wip_repo(render, tmp_path, None, **TRACKS)
    try:
        assert _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1",
                         "--track", "A").returncode == 0
        reports = (out / ".git/process-tower/reports.jsonl").read_text().splitlines()
        started = [json.loads(line) for line in reports if '"started"' in line]
        assert [(r["issue"], r["track"], r["worker"]) for r in started] == [(1, "A", "b1")]
        _stop_all(out, "b1")
        assert _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1").returncode == 0
        again = (out / ".git/process-tower/reports.jsonl").read_text().count('"started"')
        assert again == 1  # a restart is no first start
    finally:
        _stop_all(out, "b1")


def test_work_begun_on_another_host_is_no_first_start_and_keeps_its_track(render, tmp_path):
    """The other host's `started` claim (as fetched) marks the issue begun: a continuation here is
    not checked against the limit and inherits its track, even after a `stop` there. A `done` or
    another report merely naming an issue is no beginning."""
    import importlib.util
    out = _wip_repo(render, tmp_path, None, **TRACKS)
    try:
        assert _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1",
                         "--track", "A").returncode == 0
        spec = importlib.util.spec_from_file_location("rep_other", out / "scripts/process/report.py")
        rep = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rep)
        import os
        os.environ["PROCESS_HOST"] = "other-host"
        try:
            # a `done` or a steward's report naming #3 is no beginning: #3 still needs its track
            rep.write_report(out, "done", issue=3, note="mentioned in a commit", worker="b1")
            # another host's claim on #2 (its first start there), then its `idle` after a stop
            rep.write_report(out, "started", issue=2, note="first start (dispatch)", worker="b2", track="A")
            rep.write_report(out, "idle", issue=2, note="stopped there", worker="b2", track="A")
        finally:
            del os.environ["PROCESS_HOST"]
        r = _dispatch(out, "start", "--issue", "2", "--phase", "execute", "--tier", "1", "--branch", "b2",
                      "--dry-run")
        assert r.returncode == 0, r.stderr  # no --track asked, no limit applied
        r = _dispatch(out, "start", "--issue", "3", "--phase", "plan", "--branch", "b3", "--dry-run")
        assert r.returncode == 3 and "--track" in r.stderr
    finally:
        _stop_all(out, "b1")


def test_a_later_phase_and_a_restart_after_stop_are_not_checked_and_keep_the_track(render, tmp_path):
    marker = tmp_path / "seen"
    out = _wip_repo(render, tmp_path, marker, **TRACKS)
    try:
        assert _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1",
                         "--track", "A").returncode == 0
        _wait_for(marker)
        assert _dispatch(out, "stop", "b1", "--force").returncode == 0  # `idle`: #1 is in progress no more
        assert _dispatch(out, "start", "--issue", "2", "--phase", "plan", "--branch", "b2", "--track", "A",
                         "--over-wip", "x").returncode == 0
        _wait_for(marker, 2)
        # track A is at its limit with #2; #1 has started before: no check, no --track
        r = _dispatch(out, "start", "--issue", "1", "--phase", "execute", "--branch", "b1")
        assert r.returncode == 0, r.stderr
        rec_dir = out / ".git/process-dispatch"
        assert json.loads((rec_dir / "b1.json").read_text())["track"] == "A"
        assert json.loads((rec_dir / "phases/1.json").read_text())["track"] == "A"
        assert _wait_for(marker, 3)[-1] == "track=A sync=1"
    finally:
        _stop_all(out, "b1", "b2")


def test_two_first_starts_at_once_do_not_pass_the_limit(render, tmp_path):
    out = _wip_repo(render, tmp_path, **TRACKS)
    try:
        procs = [subprocess.Popen([sys.executable, str(out / "scripts/process/dispatch.py"), "start", "--issue",
                                   str(n), "--phase", "plan", "--branch", f"b{n}", "--track", "A"],
                                  cwd=out, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for n in (1, 2)]
        codes = sorted(p.wait(timeout=120) for p in procs)
        for p in procs:
            p.communicate()
        assert codes == [0, 3]
    finally:
        _stop_all(out, "b1", "b2")


def test_without_steering_or_tracks_no_track_is_asked(render, tmp_path):
    out = _wip_repo(render, tmp_path)
    (out / "docs/process/optimization.local.json").unlink()
    r = _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1", "--dry-run")
    assert r.returncode == 0 and "wip" not in r.stdout + r.stderr, r.stderr
    _steering(out, wip_per_track=1)  # a limit without tracks: untracked work counts against none
    r = _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1", "--dry-run")
    assert r.returncode == 0, r.stderr


def test_the_queue_keeps_the_track_and_waits_on_the_limit(render, tmp_path):
    out = _wip_repo(render, tmp_path, **TRACKS)
    try:
        assert _dispatch(out, "start", "--issue", "1", "--phase", "plan", "--branch", "b1",
                         "--track", "A").returncode == 0
        r = _dispatch(out, "queue", "add", "--issue", "2", "--phase", "plan", "--branch", "b2")
        assert r.returncode != 0 and "--track" in r.stderr  # a first start without a track never queues
        r = _dispatch(out, "queue", "add", "--issue", "2", "--phase", "plan", "--branch", "b2", "--track", "A")
        assert r.returncode == 0 and "#2 plan on b2 track A" in r.stdout, r.stderr
        r = _dispatch(out, "drain")
        assert "0 started, 1 waiting" in r.stdout
        assert "#2 plan waits" in r.stderr and "track A" in r.stderr
        r = _dispatch(out, "queue", "add", "--issue", "3", "--phase", "plan", "--branch", "b3", "--track", "A",
                      "--over-wip", "owner said so")
        assert r.returncode == 0, r.stderr
        r = _dispatch(out, "drain")
        assert "1 started, 1 waiting" in r.stdout, r.stdout + r.stderr
        assert _events(out)[-1]["outcome"] == "override" and _events(out)[-1]["issue"] == 3
    finally:
        _stop_all(out, "b1", "b2", "b3")


def test_the_track_command_writes_the_issues_track(render, tmp_path):
    out = _wip_repo(render, tmp_path, **TRACKS)
    r = _dispatch(out, "track", "--issue", "5", "--track", "Z")
    assert r.returncode == 2 and "unknown track Z" in r.stderr
    r = _dispatch(out, "track", "--issue", "5", "--track", "process")
    assert r.returncode == 0, r.stderr
    assert json.loads((out / ".git/process-dispatch/phases/5.json").read_text())["track"] == "process"
    # the first start of #5 needs no --track now, and counts against the process track
    r = _dispatch(out, "start", "--issue", "5", "--phase", "plan", "--branch", "b5", "--dry-run")
    assert r.returncode == 0 and "track process" in r.stdout, r.stdout + r.stderr


def _grown(out: Path) -> None:
    _git(out, "checkout", "-q", "-b", "7-grow")
    for n in (1, 2):
        (out / f"g{n}.txt").write_text(str(n))
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", f"feat: g{n}")
    _git(out, "checkout", "-q", "main")


def test_a_grown_issue_gets_a_split_or_finish_note_on_plan_and_execute_never_a_refusal(
        render, tmp_path, monkeypatch, capsys):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _grown(out)
    mod = _load_dispatch(out)
    seen = _started_prompts(mod, monkeypatch)
    _steering(out, growth_max_commits=1)
    for phase in ("plan", "execute", "review"):
        assert mod.start(out, issue=7, phase=phase, tier=2, branch="7-grow", title=None, dry_run=True) == 0
        err = capsys.readouterr().err
        if phase == "review":
            assert "split or finish" not in seen[-1] and "growth" not in err
        else:
            assert "split or finish" in seen[-1] and "2 commits" in seen[-1], phase
            assert "dispatch: growth — #7" in err and "split or finish" in err
    _steering(out, growth_max_commits=5)
    assert mod.start(out, issue=7, phase="plan", tier=2, branch="7-grow", title=None, dry_run=True) == 0
    assert "split or finish" not in seen[-1]
    # the days count from the claim: the earliest phase start in the history
    phases = out / ".git/process-dispatch/phases"
    phases.mkdir(parents=True, exist_ok=True)
    (phases / "7.json").write_text(json.dumps({"phase": "plan", "branch": "7-grow", "branches": {
        "7-grow": {"starts": [["plan", time.time() - 20 * 86400]]}}}))
    _steering(out, growth_max_days=10)
    assert mod.start(out, issue=7, phase="execute", tier=2, branch="7-grow", title=None, dry_run=True) == 0
    assert "split or finish" in seen[-1] and "20 days" in seen[-1]


def test_p45_remote_heads_scope_caches_within_scope_and_skips_empty_batch(render, tmp_path, monkeypatch):
    """P4.5 (N1): `_remote_heads_scope` caches `ls-remote` results only within the scope,
    clears on exit, and never runs `ls-remote` when `branches` is empty."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-b", "feat/one")
    (out / "f1.txt").write_text("1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: one")
    sha = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "push", "-q", "origin", "feat/one")
    _git(out, "checkout", "-q", "main")

    mod = _load_dispatch(out)
    calls: list[tuple[str, ...]] = []
    real_run = mod.subprocess.run

    def counting_run(cmd, *a, **kw):
        if isinstance(cmd, list) and "ls-remote" in cmd:
            calls.append(tuple(cmd))
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(mod.subprocess, "run", counting_run)

    # Empty branches list: zero ls-remote calls
    with mod._remote_heads_scope(out, branches=[]):
        pass
    assert calls == []

    # Prefetched batch: 1 ls-remote for multiple lookups (present + absent)
    with mod._remote_heads_scope(out, branches=["feat/one", "feat/missing"]):
        assert mod._remote_head(out, "feat/one") == sha
        assert mod._remote_head(out, "feat/one") == sha
        assert mod._remote_head(out, "feat/missing") == ""
    assert len(calls) == 1

    # Outside scope: fresh lookup again (no global stale cache)
    assert mod._remote_head(out, "feat/one") == sha
    assert len(calls) == 2


# --- v2.106 P6: auto-reap, empty worktree grace, dead tmux kill, non-blocking chain ---

def test_start_auto_reaps_merged_worktrees(render, tmp_path):
    """P6.1: auto_reap_worktrees removes clean merged worktrees & their local branch,
    never touching `exclude_branch`."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    wt_a = tmp_path / "wt-a"
    wt_b = tmp_path / "wt-b"
    _git(out, "worktree", "add", "-q", "-b", "feat/a", str(wt_a))
    (wt_a / "a.txt").write_text("a\n")
    _git(wt_a, "add", "a.txt")
    _git(wt_a, "commit", "-q", "-m", "feat: a")
    _git(out, "merge", "--ff-only", "feat/a")
    _git(out, "worktree", "add", "-q", "-b", "feat/b", str(wt_b))
    (wt_b / "b.txt").write_text("b\n")
    _git(wt_b, "add", "b.txt")
    _git(wt_b, "commit", "-q", "-m", "feat: b")
    _git(out, "merge", "--ff-only", "feat/b")

    mod = _load_dispatch(out)
    removed = mod.auto_reap_worktrees(out, exclude_branch="feat/b")
    assert removed == ["feat/a"]
    assert not wt_a.exists()
    assert wt_b.exists()
    branches = _git(out, "branch", "--format=%(refname:short)").stdout.splitlines()
    assert "feat/a" not in branches and "feat/b" in branches


def test_empty_worktree_grace_period(render, tmp_path, monkeypatch):
    """P6.1: an abandoned worktree with no own commits is kept within the grace window
    and becomes removable once aged past `PROCESS_EMPTY_WORKTREE_GRACE_S`."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    wt = tmp_path / "wt-empty"
    _git(out, "worktree", "add", "-q", "-b", "feat/empty", str(wt))
    mod = _load_dispatch(out)
    entry = next(e for e in mod.worktree_entries(out) if e["branch"] == "feat/empty")

    # Fresh empty worktree -> kept
    monkeypatch.setenv("PROCESS_EMPTY_WORKTREE_GRACE_S", "86400")
    why_fresh = mod.worktree_keep_reason(out, entry, "main", [])
    assert why_fresh and "no commits of its own" in why_fresh

    # Aged past grace window -> removable
    monkeypatch.setenv("PROCESS_EMPTY_WORKTREE_GRACE_S", "0")
    assert mod.worktree_keep_reason(out, entry, "main", []) is None


def test_dead_tmux_window_killed_on_stop_and_forget(render, tmp_path, monkeypatch):
    """P6.2: dead and remote tmux windows are killed by stop() and forget_branch(),
    and _ChainLock returns exit 75 when already held."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    killed: list[str] = []

    def fake_tmux(*args):
        if args[:2] == ("kill-window", "-t"):
            killed.append(args[2])
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:1] == ("display-message",):
            return subprocess.CompletedProcess(args, 0, "1\n", "")  # dead pane
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(mod, "_tmux", fake_tmux)
    mod._write_record(out, "feat/dead1", {"branch": "feat/dead1", "issue": 1, "phase": "plan",
                                          "tmux_window": "@91", "started": 1})
    rc = mod.stop(out, "feat/dead1", force=False)
    assert rc == 0 and "@91" in killed

    mod._write_record(out, "feat/dead2", {"branch": "feat/dead2", "issue": 2, "phase": "plan",
                                          "tmux_window": "@92", "started": 1})
    mod.forget_branch(out, "feat/dead2")
    assert "@92" in killed

    # Non-blocking _ChainLock returns 75 on contention (Unix)
    if os.name != "nt":
        with mod._ChainLock(out):
            assert mod.chain(out, dry_run=True) == 75


def test_v2107_optional_cells_precedence_merge_and_codex_compat(render, tmp_path):
    """v2.107 T1: OPTIONAL_CELLS (fix, build) preserve PHASES, honor --class over tier,
    merge atomically without inheriting effort, map effort_refusal to phases.execute, and
    stay optional in model-policy.codex.json."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    assert mod.PHASES == ("brainstorm", "plan", "execute", "review")
    policy = mod.load_policy(out)
    # Tier 2 execute is sonnet, Tier 2 fix is opus; build falls back to execute
    assert mod.model_for(policy, 2, "execute") == "claude-sonnet-5"
    assert mod.model_for(policy, 2, "fix") == "claude-opus-5"
    assert mod.model_for(policy, 2, "build") == "claude-sonnet-5"
    # Explicit --class mechanical wins over tiers.2.fix
    assert mod.model_for(policy, 2, "fix", "mechanical") == "claude-haiku-5"
    # Explicit classes.<c>.fix wins over classes.<c>.execute
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({
        "classes": {"mechanical": {"execute": "claude-haiku-5", "fix": "claude-sonnet-5"}},
        "tiers": {"3": {"fix": {"model": "claude-opus-5", "effort": "high"}}},
        "phases": {"execute": {"command": "claude -p --model {model} --effort={effort} {prompt}"}},
    }))
    pol2 = mod.load_policy(out)
    assert mod.model_for(pol2, 2, "fix", "mechanical") == "claude-sonnet-5"
    assert mod.cell_for(pol2, 3, "fix").effort == "high"
    # effort_refusal maps optional cell `fix` to `phases.execute.command`
    pol_no_top_effort = {**pol2, "command": "claude -p --model {model} {prompt}"}
    assert mod.effort_refusal(pol_no_top_effort, "fix", mod.cell_for(pol2, 3, "fix")) is None
    # Atomic cell replacement: overriding fix with plain model drops effort
    merged = mod._merged(pol2, {"tiers": {"3": {"fix": {"model": "claude-sonnet-5"}}}})
    assert mod.cell_for(merged, 3, "fix").effort is None
    # Codex variant remains valid when fix/build are omitted
    codex_raw = json.loads((out / "docs/process/model-policy.codex.json").read_text())
    codex_raw["default"].pop("fix", None)
    for t in ("0", "1", "2", "3"):
        codex_raw["tiers"][t].pop("fix", None)
    (out / "docs/process/model-policy.codex.json").write_text(json.dumps(codex_raw))
    codex_pol = mod.load_policy(out, harness="codex")
    assert mod.model_for(codex_pol, 2, "fix") == codex_pol["tiers"]["2"]["execute"]
    # `dispatch.py policy --tier 2` prints configured fix cell
    r = _dispatch(out, "policy", "--tier", "2")
    assert r.returncode == 0 and "fix: claude-opus-5" in r.stdout, r.stdout + r.stderr


def test_v2107_warm_build_fail_closed_and_prompt(render, tmp_path, monkeypatch, capsys):
    """v2.107 T2: --warm / --phase build requires explicit Tier 1 or 2, refuses Tier 3 plans,
    never bypasses brainstorm approval, checks both plan.md and execute.md in override_refusal."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}, "harnesses": {"claude": True}})
    _repo(out)
    mod = _load_dispatch(out)
    seen = _started_prompts(mod, monkeypatch)

    # Refused when tier is None, 0, 3, or phase is non-execute
    assert mod.start(out, issue=10, phase="build", tier=None, branch="10-w", title=None, dry_run=True) == 3
    assert mod.start(out, issue=10, phase="build", tier=0, branch="10-w", title=None, dry_run=True) == 3
    assert mod.start(out, issue=10, phase="build", tier=3, branch="10-w", title=None, dry_run=True) == 3
    assert mod.start(out, issue=10, phase="plan", tier=2, branch="10-w", title=None, dry_run=True, warm=True) == 3

    # Allowed for explicit Tier 2 on clean branch; prompt names plan + subagent check + execute
    assert mod.start(out, issue=10, phase="build", tier=2, branch="10-w", title=None, dry_run=True) == 0
    assert "/plan then /execute issue #10 warm" in seen[-1]
    assert "attest.py --plan-review" in seen[-1]

    # Refused when branch already carries an own Tier 3 plan
    _git(out, "checkout", "-q", "-b", "11-t3")
    p = out / ".process-work/plans/2026-11-29-11-t3.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Plan\n- tier: 3\n- issue: #11\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: tier 3")
    _git(out, "checkout", "-q", "main")
    assert mod.start(out, issue=11, phase="build", tier=2, branch="11-t3", title=None, dry_run=True) == 3
    assert "Tier 3" in capsys.readouterr().err

    # Never bypasses brainstorm approval gate (even with --owner-approved)
    phases = out / ".git/process-dispatch/phases"
    phases.mkdir(parents=True, exist_ok=True)
    (phases / "12.json").write_text(json.dumps({"phase": "brainstorm", "branch": "12-bs"}))
    assert mod.start(out, issue=12, phase="build", tier=2, branch="12-bs", title=None,
                     dry_run=True, owner_approved=True) == 3
    assert "brainstorm awaits owner approval" in capsys.readouterr().err

    # Warm build checks plan.md as well as execute.md via 6-arg override_refusal
    plan_cmd = out / ".claude/commands/plan.md"
    plan_cmd.write_text("---\nmodel: claude-opus-5\n---\n# /plan\n")
    _git(out, "add", ".claude/commands/plan.md")
    _git(out, "commit", "-q", "-m", "chore: model override in plan.md")
    assert mod.start(out, issue=10, phase="execute", tier=2, branch="10-w", title=None, dry_run=True) == 0
    assert mod.start(out, issue=10, phase="build", tier=2, branch="10-w", title=None, dry_run=True) == 3
    assert ".claude/commands/plan.md" in capsys.readouterr().err


def test_v2107_auto_fix_round_canonical_and_epic_isolation(render, tmp_path, capsys):
    """v2.107 T2: has_review_block() uses canonical verdict keys (42 == #42), ranks across
    aliases, ignores fenced issue lines, reads remote-ahead origin tips, isolates unplaced
    package branches from epic plans, and never activates for Tier 0/1 /quick runs."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "origin", "main")
    mod = _load_dispatch(out)

    # Branch 42-feat with round-1 block on work=42
    _git(out, "checkout", "-q", "-b", "42-feat")
    plan = out / ".process-work/plans/2026-11-29-42-feat.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan\n- tier: 2\n- issue: #42\n\n## Decisions\n- [ ] task\n")
    j = out / ".process-work/journal/2026-W48.md"
    j.parent.mkdir(parents=True, exist_ok=True)
    base = _git(out, "rev-parse", "main").stdout.strip()
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: 42")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    j.write_text(f"REVIEW work=42 tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=block round=1 "
                 f"base={base} head={head} diff={'0' * 64}\n"
                 "REVIEW work=unrelated verdict=block round=broken\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: block 42")
    _git(out, "push", "-q", "origin", "42-feat")
    _git(out, "checkout", "-q", "main")

    assert mod.has_review_block(out, "42-feat", 42) is True
    assert mod.start(out, issue=42, phase="execute", tier=2, branch="42-feat", title=None, dry_run=True) == 0
    stdout = capsys.readouterr().out
    assert "using fix cell claude-opus-5" in stdout and "with claude-opus-5" in stdout

    # Round-2 pass on canonical `#42` clears the block -> back to sonnet
    _git(out, "checkout", "-q", "42-feat")
    j.write_text(j.read_text() + f"REVIEW work=#42 tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=pass round=2 "
                 f"base={base} head={head} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: pass #42")
    _git(out, "push", "-q", "origin", "42-feat")
    _git(out, "checkout", "-q", "main")
    assert mod.has_review_block(out, "42-feat", 42) is False
    assert mod.start(out, issue=42, phase="execute", tier=2, branch="42-feat", title=None, dry_run=True) == 0
    assert "with claude-sonnet-5" in capsys.readouterr().out

    # Cross-alias: round-1 block on plan slug `81-alias` cleared by round-2 pass on `81`
    _git(out, "checkout", "-q", "-b", "81-alias")
    p81 = out / ".process-work/plans/2026-11-29-81-alias.md"
    p81.write_text("# Plan\n- tier: 2\n- issue: #81\n\n```\n- issue: #70\n```\n")
    j.write_text(f"REVIEW work=81-alias tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=block round=1 "
                 f"base={base} head={head} diff={'0' * 64}\n"
                 f"REVIEW work=81 tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=pass round=2 "
                 f"base={base} head={head} diff={'0' * 64}\n"
                 f"REVIEW work=70 tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=block round=1 "
                 f"base={base} head={head} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: 81 cross-alias pass + fenced 70")
    _git(out, "checkout", "-q", "main")
    # Fenced `- issue: #70` ignored AND round-2 pass on 81 supersedes round-1 block on 81-alias
    assert mod.has_review_block(out, "81-alias", 81) is False

    # Explicit --fix forces fix cell; --fix refused with --warm
    assert mod.start(out, issue=42, phase="execute", tier=2, branch="42-feat", title=None,
                     dry_run=True, fix=True) == 0
    assert "with claude-opus-5" in capsys.readouterr().out
    assert mod.start(out, issue=42, phase="build", tier=2, branch="42-feat", title=None,
                     dry_run=True, fix=True) == 3

    # Tier 1 /quick run (no own plan) NEVER selects fix cell even with a standing block or default.fix
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({
        "tiers": {"1": {"plan": "claude-sonnet-5", "execute": "claude-sonnet-5", "review": "claude-sonnet-5",
                        "brainstorm": "claude-sonnet-5"}},
    }))
    _git(out, "checkout", "-q", "-b", "90-quick")
    j.write_text(f"REVIEW work=90 tier=1 reviewer=self model=claude-sonnet-5 "
                 f"independence=bundle verdict=block round=1 base={base} head={head} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: quick 90 block")
    _git(out, "checkout", "-q", "main")
    assert mod.start(out, issue=90, phase="execute", tier=1, branch="90-quick", title=None, dry_run=True) == 0
    out_q = capsys.readouterr().out
    assert "with claude-sonnet-5" in out_q and "using fix cell" not in out_q
    assert mod.start(out, issue=90, phase="execute", tier=1, branch="90-quick", title=None,
                     dry_run=True, fix=True) == 3
    (out / "docs/process/model-policy.local.json").unlink(missing_ok=True)

    # Epic branch isolation (even when unplaced and touching epic plan on main!)
    epic_p = out / ".process-work/plans/2026-11-29-70-epic.md"
    epic_p.parent.mkdir(parents=True, exist_ok=True)
    epic_p.write_text("# Epic\n- tier: 2\n- issue: #70\n\n- [ ] pkg\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: epic 70")
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-b", "70-pkg-auth")
    epic_p.write_text(epic_p.read_text().replace("- [ ] pkg", "- [x] pkg"))
    j.write_text(f"REVIEW work=70 tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=block round=1 "
                 f"base={base} head={head} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: epic 70 block on unplaced pkg branch")
    _git(out, "checkout", "-q", "main")
    assert mod.has_review_block(out, "70-pkg-auth", 72) is False


def test_v2107_replan_rebuild_guard_in_start_and_chain(render, tmp_path, monkeypatch, capsys):
    """v2.107 T2: REPLAN … rebuild invalidates prior plan pass (ignoring fenced examples and
    REPLAN … increment), blocks execute/warm/review starts and chain code-review queuing,
    clears once a new plan review passes AND stays cleared after execute ticks `- [x]` tasks
    so `_chain()` queues code review without deadlocking, then re-blocks on round-3 rebuild."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "origin", "main")
    mod = _load_dispatch(out)

    _git(out, "checkout", "-q", "-b", "55-replan")
    plan = out / ".process-work/plans/2026-11-29-55-replan.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan\n- tier: 2\n- issue: #55\n\n```\n"
                    "REPLAN work=55 round=2: rebuild — example only\n```\n\n## Decisions\n- [ ] task 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: 55")
    plan_head = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert mod.rebuild_needs_plan_review(out, "55-replan", plan_head) == []
    base = _git(out, "rev-parse", "main").stdout.strip()
    j = out / ".process-work/journal/2026-W48.md"
    j.parent.mkdir(parents=True, exist_ok=True)
    j.write_text(f"REVIEW work=55-plan tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=pass round=1 "
                 f"base={base} head={plan_head} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: 55-plan pass")
    assert mod.plan_review_state(out, out, "55-replan") == (2, True)

    # Real REPLAN increment appended after plan pass does NOT invalidate plan pass
    plan.write_text(plan.read_text() + "\nREPLAN work=55 round=2: increment — localized fix\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: increment")
    tip_inc = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert mod.plan_review_state_at(out, tip_inc, "55-replan") == (2, True)
    assert mod.rebuild_needs_plan_review(out, "55-replan", tip_inc) == []

    # Real REPLAN rebuild invalidates plan pass and blocks execute, warm, AND code review starts
    plan.write_text(plan.read_text() + "\nREPLAN work=55 round=2: rebuild — new design needed\n")
    (out / "app.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: rebuild")
    _git(out, "push", "-q", "origin", "55-replan")
    tip_reb = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")

    assert mod.plan_review_state_at(out, tip_reb, "55-replan") == (2, False)
    assert mod.rebuild_needs_plan_review(out, "55-replan", tip_reb) == [".process-work/plans/2026-11-29-55-replan.md"]
    assert mod.start(out, issue=55, phase="execute", tier=2, branch="55-replan", title=None, dry_run=True) == 3
    assert "REPLAN" in capsys.readouterr().err
    assert mod.start(out, issue=55, phase="build", tier=2, branch="55-replan", title=None, dry_run=True) == 3
    assert "REPLAN" in capsys.readouterr().err
    assert mod.start(out, issue=55, phase="review", tier=2, branch="55-replan", title=None, dry_run=True) == 3
    assert "REPLAN" in capsys.readouterr().err

    # A new plan review pass covering tip_reb clears the guard...
    _git(out, "checkout", "-q", "55-replan")
    j.write_text(j.read_text() + f"REVIEW work=55-plan tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=pass round=2 "
                 f"base={base} head={tip_reb} diff={'0' * 64}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review: 55-plan rebuild pass")
    # ...AND execute ticking `- [ ] task 1` -> `- [x] task 1` keeps it cleared (no Catch-22 deadlock!)
    plan.write_text(plan.read_text().replace("- [ ] task 1", "- [x] task 1"))
    (out / "app.py").write_text("x = 2\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: complete rebuilt task")
    _git(out, "push", "-q", "origin", "55-replan")
    tip_done = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")

    assert mod.rebuild_needs_plan_review(out, "55-replan", tip_done) == []
    assert mod.start(out, issue=55, phase="execute", tier=2, branch="55-replan", title=None, dry_run=True) == 0

    # Real `_chain()` test: after execute ticks `- [x]` and reports `pushed`, `_chain()` queues review!
    queued: list[tuple[int, str, bool]] = []
    monkeypatch.setattr(mod, "stop", lambda *a, **k: 0)
    monkeypatch.setattr(mod, "drain", lambda *a, **k: 0)
    monkeypatch.setattr(mod, "queue_add", lambda r, *, issue, phase, plan_review=False, **k:
                        queued.append((issue, phase, plan_review)))
    mod._write_record(out, "55-replan", {"branch": "55-replan", "issue": 55, "phase": "execute",
                                         "tier": 2, "started": 1, "pid": 999999, "pid_start": "1"})
    mod._report.write_report(out, "pushed", issue=55, note="done", worker="55-replan", model="claude-sonnet-5")
    assert mod.chain(out) == 0
    assert queued == [(55, "review", False)]

    # Adding a brand-new round-3 rebuild re-blocks `_chain()`!
    queued.clear()
    _git(out, "checkout", "-q", "55-replan")
    plan.write_text(plan.read_text() + "\nREPLAN work=55 round=3: rebuild — second rebuild\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: round-3 rebuild")
    _git(out, "push", "-q", "origin", "55-replan")
    _git(out, "checkout", "-q", "main")
    assert mod.chain(out) == 0
    assert queued == []
    assert "REPLAN" in capsys.readouterr().err


def test_v2107_brief_refs_validation_queue_and_single_pass_argv(render, tmp_path, monkeypatch):
    """v2.107 T2: --brief and --ref are refused on review, validated against traversal/symlinks
    (including non-existent leaves under symlinked parents)/control chars, persisted in queue.json
    without _same_line collision, and never corrupted by single-pass build_argv()."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    seen = _started_prompts(mod, monkeypatch)

    draft = out / "docs/design/draft.html"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text("<h1>Draft</h1>\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: draft")

    # Symlink file & symlink parent directory escaping repo root
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    outside = outside_dir / "secret.txt"
    outside.write_text("secret\n")
    (out / "escape.txt").symlink_to(outside)
    (out / "escape_dir").symlink_to(outside_dir)

    # Refused on review
    assert mod.start(out, issue=20, phase="review", tier=2, branch="20-b", title=None,
                     dry_run=True, brief="steer reviewer") == 3
    assert mod.start(out, issue=20, phase="review", tier=2, branch="20-b", title=None,
                     dry_run=True, refs=["docs/design/draft.html"]) == 3

    # Bad refs & brief rejected (including non-existent leaf under escaping symlink parent!)
    for bad_ref in ("../outside", "/etc/passwd", "a\\b", "`id`", "-flag",
                    "escape.txt", "escape_dir/nonexistent.txt"):
        assert mod.start(out, issue=20, phase="plan", tier=2, branch="20-b", title=None,
                         dry_run=True, refs=[bad_ref]) == 3, bad_ref
    assert mod.start(out, issue=20, phase="plan", tier=2, branch="20-b", title=None,
                     dry_run=True, brief="   ") == 3
    assert mod.start(out, issue=20, phase="plan", tier=2, branch="20-b", title=None,
                     dry_run=True, brief="x" * 2001) == 3
    assert mod.start(out, issue=20, phase="plan", tier=2, branch="20-b", title=None,
                     dry_run=True, brief="bad\x00nul") == 3

    # Valid brief containing `{issue}` is preserved verbatim by single-pass build_argv
    brief_text = "Keep literal {issue} and {branch} placeholders intact"
    assert mod.start(out, issue=20, phase="plan", tier=2, branch="20-b", title=None,
                     dry_run=True, brief=brief_text, refs=["docs/design/draft.html"]) == 0
    assert brief_text in seen[-1] and "`docs/design/draft.html`" in seen[-1]
    assert "(read before starting)" in seen[-1]
    argv = mod.build_argv(mod.load_policy(out), "claude-opus-5", seen[-1], "20-b", 20, "plan")
    assert brief_text in argv[-1]

    # Queue separates execute vs build (warm) vs fix, validates on load, and preserves brief/refs
    mod.queue_add(out, issue=20, phase="execute", tier=2, branch="20-b")
    mod.queue_add(out, issue=20, phase="build", tier=2, branch="20-b",
                  brief="parcel note", refs=["docs/design/draft.html"])
    mod.queue_add(out, issue=20, phase="execute", tier=2, branch="20-b", fix=True)
    loaded = mod.queue_load(out)
    assert len(loaded) == 3
    warm_entry = next(e for e in loaded if e.get("warm"))
    assert warm_entry["phase"] == "execute" and warm_entry["brief"] == "parcel note"
    assert warm_entry["refs"] == ["docs/design/draft.html"]
    # Tampered queue entry is dropped on load
    assert mod._valid_entry({"issue": 20, "phase": "review", "tier": 2, "brief": "no"}, root=out) is None
    assert mod._valid_entry({"issue": 20, "phase": "plan", "tier": 2, "refs": ["escape_dir/x"]}, root=out) is None


def test_v2107_autopilot_codex_handoff_bounds_env_and_host_tidy(render, tmp_path, monkeypatch):
    """v2.107 T3: autopilot holds _ChainLock (exit 75), rejects NaN/inf/<=0 --tidy-hours,
    isolates SystemExit from failing Codex handoffs, bounds push retries & restores
    PROCESS_PHASE in real handoff(), and gates host-only tidy on non-.json stamp."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)

    # Invalid / non-finite --tidy-hours refused
    for bad_h in (0, -1, float("nan"), float("inf"), float("-inf")):
        assert mod.autopilot(out, tidy=True, tidy_hours=bad_h) == 2

    # Lock contention -> exit 75
    if os.name != "nt":
        with mod._ChainLock(out):
            assert mod.autopilot(out, dry_run=True) == 75

    # Real handoff() PROCESS_PHASE save/restore + push-retry "now pushed" transition
    import _dispatch_codex as codex_mod
    ev_push = out / ".git/process-dispatch/codex/ev-push"
    ev_push.mkdir(parents=True, exist_ok=True)
    head_sha = _git(out, "rev-parse", "HEAD").stdout.strip()
    (ev_push / "handoff.json").write_text(json.dumps({
        "state": "attested", "pushed": False, "attest_commit": head_sha,
    }))
    mod._write_record(out, "feat/push-ok", {
        "branch": "feat/push-ok", "issue": 80, "phase": "review", "harness": "codex",
        "model": "gpt-6-sol", "started": 1, "pid": 999999, "pid_start": "1",
        "worktree": str(out), "evidence": str(ev_push), "invocation": "inv-push",
    })
    mod._report.write_report(out, "blocked", issue=80,
                             note="Codex block attested (r.md); the attest commit is NOT pushed: net",
                             worker="feat/push-ok", model="gpt-6-sol")
    monkeypatch.setenv("PROCESS_PHASE", "execute")
    monkeypatch.setattr(codex_mod, "handoff", lambda r, rec, implementer=None, **_k: {
        "state": "attested", "verdict": "block", "report": "r.md", "pushed": True,
    })
    # Real handoff() transitions from "NOT pushed" to pushed (writing updated report) AND restores env
    assert mod.handoff(out, "feat/push-ok", suppress_duplicate_block=True) == 0
    assert os.environ.get("PROCESS_PHASE") == "execute"
    reps_80 = [r for r in mod._report.read_reports(out) if r.get("worker") == "feat/push-ok"]
    assert len(reps_80) == 2 and "NOT pushed" not in reps_80[-1]["note"]
    # A duplicate blocked call with no transition IS suppressed
    assert mod.handoff(out, "feat/push-ok", suppress_duplicate_block=True) == 0
    assert len([r for r in mod._report.read_reports(out) if r.get("worker") == "feat/push-ok"]) == 2
    monkeypatch.delenv("PROCESS_PHASE", raising=False)
    mod.forget_branch(out, "feat/push-ok")

    # Corrupt handoff.json + refused handoff.json + moved-HEAD unpushed + SystemExit handoff
    ev_corrupt = out / ".git/process-dispatch/codex/ev-corrupt"
    ev_corrupt.mkdir(parents=True, exist_ok=True)
    (ev_corrupt / "handoff.json").write_text("{corrupt")
    mod._write_record(out, "feat/corrupt", {
        "branch": "feat/corrupt", "issue": 81, "phase": "review", "harness": "codex",
        "model": "gpt-6-sol", "started": 1, "pid": 999999, "pid_start": "1",
        "worktree": str(out), "evidence": str(ev_corrupt),
    })

    ev_refused = out / ".git/process-dispatch/codex/ev-refused"
    ev_refused.mkdir(parents=True, exist_ok=True)
    (ev_refused / "handoff.json").write_text(json.dumps({"state": "refused", "reasons": "missing"}))
    mod._write_record(out, "feat/refused", {
        "branch": "feat/refused", "issue": 84, "phase": "review", "harness": "codex",
        "model": "gpt-6-sol", "started": 1, "pid": 999999, "pid_start": "1",
        "worktree": str(out), "evidence": str(ev_refused),
    })

    ev_moved = out / ".git/process-dispatch/codex/ev-moved"
    ev_moved.mkdir(parents=True, exist_ok=True)
    (ev_moved / "handoff.json").write_text(json.dumps({
        "state": "attested", "pushed": False, "attest_commit": "deadbeef" * 5,
    }))
    mod._write_record(out, "feat/moved", {
        "branch": "feat/moved", "issue": 82, "phase": "review", "harness": "codex",
        "model": "gpt-6-sol", "started": 1, "pid": 999999, "pid_start": "1",
        "worktree": str(out), "evidence": str(ev_moved),
    })

    # Completed Codex run whose handoff raises SystemExit -> caught, marked failed, does NOT abort autopilot!
    ev_fail = out / ".git/process-dispatch/codex/ev-fail"
    ev_fail.mkdir(parents=True, exist_ok=True)
    mod._write_record(out, "feat/fail", {
        "branch": "feat/fail", "issue": 83, "phase": "review", "harness": "codex",
        "model": "gpt-6-sol", "started": 1, "pid": 999999, "pid_start": "1",
        "worktree": str(out), "evidence": str(ev_fail),
    })
    monkeypatch.setattr(codex_mod, "outcome", lambda rec, alive: "completed")
    handoff_calls: list[str] = []

    def fake_handoff(r, b, implementer=None, *, suppress_duplicate_block=False, interactive=True):
        handoff_calls.append(b)
        raise SystemExit("simulated report failure")

    monkeypatch.setattr(mod, "handoff", fake_handoff)

    # --dry-run --tidy leaves no stamp
    assert mod.autopilot(out, dry_run=True, tidy=True) == 0
    stamp = out / ".git/process-dispatch/autopilot-tidy.stamp"
    assert not stamp.exists()

    # Live tick isolates SystemExit, runs one-shot push retry on feat/push-ok, skips refused & moved-HEAD
    assert mod.autopilot(out, tidy=True, tidy_hours=24) == 0
    assert sorted(handoff_calls) == ["feat/fail", "feat/push-ok"]
    assert (ev_fail / "autopilot-failed.marker").is_file()
    assert (ev_push / "autopilot-push-retried.marker").is_file()
    assert (ev_corrupt / "autopilot-failed.marker").is_file()
    assert stamp.is_file() and not stamp.name.endswith(".json")
    assert "PROCESS_PHASE" not in os.environ

    # Second tick: zero retries, zero duplicate blocked reports, tidy interval-gated
    rep_count_before = len(mod._report.read_reports(out))
    tidy_calls: list[int] = []
    import tidy as tidy_mod
    monkeypatch.setattr(tidy_mod, "apply_host", lambda *a, **k: (tidy_calls.append(1), 0)[1])
    assert mod.autopilot(out, tidy=True, tidy_hours=24) == 0
    assert sorted(handoff_calls) == ["feat/fail", "feat/push-ok"]
    assert len(mod._report.read_reports(out)) == rep_count_before
    assert tidy_calls == []


def test_v2108_queue_drop_move_and_read_only_load(render, tmp_path):
    """v2.108: queue_load(read_only=True) never mutates disk or quarantines corrupt JSON;
    queue move/drop support 1-based --index and race-safe canonical keys fail-closed."""
    out = render(tmp_path / "repo", {"project_name": "qops", "modules": {}})
    _repo(out)
    # Side-effect-free queue list on fresh repo creates no process-dispatch/queue directory
    r0 = _dispatch(out, "queue", "list", "--json")
    assert r0.returncode == 0 and json.loads(r0.stdout) == []
    assert not (out / ".git/process-dispatch").exists()

    # Corrupt queue.json is NOT renamed/quarantined by read-only `queue list`
    qdir = out / ".git/process-dispatch/queue"
    qdir.mkdir(parents=True)
    qfile = qdir / "queue.json"
    qfile.write_text("{corrupt", encoding="utf-8")
    r_ro = _dispatch(out, "queue", "list", "--json")
    assert r_ro.returncode == 0 and json.loads(r_ro.stdout) == []
    assert qfile.is_file() and qfile.read_text(encoding="utf-8") == "{corrupt"
    assert not list(qdir.glob("queue.corrupt-*.json"))
    qfile.unlink()

    # Populate diverse canonical entries including --phase build (--warm), --fix, --plan-review
    assert _dispatch(out, "queue", "add", "--issue", "10", "--phase", "plan", "--tier", "2").returncode == 0
    assert _dispatch(out, "queue", "add", "--issue", "10", "--phase", "execute", "--tier", "2").returncode == 0
    assert _dispatch(out, "queue", "add", "--issue", "10", "--phase", "execute", "--fix", "--tier", "2").returncode == 0
    assert _dispatch(out, "queue", "add", "--issue", "11", "--phase", "build", "--tier", "2").returncode == 0
    assert _dispatch(out, "queue", "add", "--issue", "12", "--phase", "review", "--plan-review", "--tier", "3").returncode == 0

    txt = _dispatch(out, "queue", "list").stdout
    assert "(plan-review)" in txt and "(warm)" in txt and "(fix)" in txt
    data = json.loads(_dispatch(out, "queue", "list", "--json").stdout)
    assert [(e["issue"], e["phase"], bool(e.get("warm")), bool(e.get("fix")), bool(e.get("plan_review"))) for e in data] == [
        (10, "plan", False, False, False),
        (10, "execute", False, False, False),
        (10, "execute", False, True, False),
        (11, "execute", True, False, False),
        (12, "review", False, False, True),
    ]

    # Fail-closed validation on bad selectors/flags/bounds
    assert _dispatch(out, "queue", "drop", "--issue", "10").returncode == 2  # ambiguous (3 lines)
    assert _dispatch(out, "queue", "drop", "--index", "0").returncode == 2
    assert _dispatch(out, "queue", "drop", "--index", "-1").returncode == 2
    assert _dispatch(out, "queue", "drop", "--index", "99").returncode == 2
    assert _dispatch(out, "queue", "drop", "--issue", "10", "--phase", "execute", "--plan-review").returncode == 2
    assert _dispatch(out, "queue", "drop", "--issue", "10", "--phase", "plan", "--warm").returncode == 2
    assert _dispatch(out, "queue", "drop", "--issue", "10", "--warm").returncode == 2
    assert _dispatch(out, "queue", "move", "--index", "1", "--to", "0").returncode == 2
    assert _dispatch(out, "queue", "move", "--index", "1", "--to", "99").returncode == 2
    assert _dispatch(out, "queue", "move", "--index", "1", "--delta", "0").returncode == 2

    # Move by canonical key + --delta=-1 (including --phase build normalization)
    r_m1 = _dispatch(out, "queue", "move", "--issue", "11", "--phase", "build", "--delta=-1")
    assert r_m1.returncode == 0, r_m1.stderr
    data = json.loads(_dispatch(out, "queue", "list", "--json").stdout)
    assert data[2]["issue"] == 11 and data[2].get("warm") is True

    # Boundary no-op with --delta=-1 on position 1
    assert _dispatch(out, "queue", "move", "--issue", "10", "--phase", "plan", "--delta=-1").returncode == 0
    # Move by --to 1
    assert _dispatch(out, "queue", "move", "--issue", "12", "--phase", "review", "--plan-review", "--to", "1").returncode == 0
    data = json.loads(_dispatch(out, "queue", "list", "--json").stdout)
    assert data[0]["issue"] == 12 and data[0].get("plan_review") is True

    # Drop exact canonical entry without touching sibling #10 entries
    r_d1 = _dispatch(out, "queue", "drop", "--issue", "10", "--phase", "execute", "--fix")
    assert r_d1.returncode == 0, r_d1.stderr
    data = json.loads(_dispatch(out, "queue", "list", "--json").stdout)
    assert not any(e["issue"] == 10 and e.get("fix") for e in data)
    assert any(e["issue"] == 10 and e["phase"] == "execute" and not e.get("fix") for e in data)

    # Drop by 1-based --index
    assert _dispatch(out, "queue", "drop", "--index", "1").returncode == 0
    data = json.loads(_dispatch(out, "queue", "list", "--json").stdout)
    assert all(e["issue"] != 12 for e in data)

    # Python API: reject bool args, handle empty queue, non-ASCII digits, and hand-edited duplicates
    import importlib.util
    spec = importlib.util.spec_from_file_location("dispatch_q_v2108", out / "scripts/process/dispatch.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.queue_drop(out, index=True) == 2
    assert mod.queue_move(out, issue=True, delta=1) == 2
    assert mod.queue_move(out, index=1, delta=True) == 2

    qfile.write_text(json.dumps([
        {"issue": "²", "phase": "plan"},
        {"issue": 50, "phase": "plan", "tier": 2, "branch": None},
        {"issue": 50, "phase": "plan", "tier": 2, "branch": None},
    ]), encoding="utf-8")
    loaded = mod.queue_load(out, read_only=True)
    assert len(loaded) == 2
    original = qfile.read_bytes()
    assert _dispatch(out, "queue", "drop", "--index", "1").returncode != 0
    assert qfile.read_bytes() == original
    qfile.write_text(json.dumps(loaded), encoding="utf-8")
    assert mod.queue_drop(out, issue=50, phase="plan") == 2  # duplicate canonical lines refused
    assert mod.queue_drop(out, index=1) == 0
    assert mod.queue_drop(out, index=1) == 0
    assert mod.queue_drop(out, index=1) == 2  # empty queue


def test_v2109_track_refs_merge_validation_and_review_isolation(render, tmp_path, monkeypatch, capsys):
    """v2.109 T1: model-policy `track_refs` auto-merges into non-review starts (including
    tracks resolved via history or `tower.issue_facts`), enforces MAX_REFS and fail-closed
    validation, and is strictly NEVER injected on `review`."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    seen = _started_prompts(mod, monkeypatch)

    for rel in ("docs/design/components.md", "docs/design/tokens.md", "docs/design/extra.md"):
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# ref\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: design refs")

    local_policy = out / "docs/process/model-policy.local.json"
    # Fail-closed validation: non-dict, null value, untrimmed track key, traversal, symlink escape
    outside = tmp_path / "outside.md"
    outside.write_text("secret\n")
    (out / "escape_ref.md").symlink_to(outside)
    for bad in (
        {"track_refs": ["docs/design/tokens.md"]},
        {"track_refs": {"ui": None}},
        {"track_refs": {" ui ": ["docs/design/tokens.md"]}},
        {"track_refs": {"": ["docs/design/tokens.md"]}},
        {"track_refs": {"ui": ["../outside.md"]}},
        {"track_refs": {"ui": ["escape_ref.md"]}},
        {"track_refs": {"ui": [f"docs/r{i}.md" for i in range(11)]}},
    ):
        local_policy.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(SystemExit):
            mod.load_policy(out)

    # Valid track_refs in model-policy.local.json
    local_policy.write_text(json.dumps({
        "track_refs": {
            "ui": ["docs/design/components.md", "docs/design/tokens.md"],
        }
    }), encoding="utf-8")

    # Merges & deduplicates ahead of CLI --ref on plan/build/execute
    assert mod.start(out, issue=61, phase="plan", tier=2, branch="61-ui", title=None,
                     dry_run=True, track="ui",
                     refs=["docs/design/tokens.md", "docs/design/extra.md"]) == 0
    prompt = seen[-1]
    assert "`docs/design/components.md`, `docs/design/tokens.md`, `docs/design/extra.md`" in prompt

    # Warm build also receives track_refs
    assert mod.start(out, issue=61, phase="build", tier=2, branch="61-ui", title=None,
                     dry_run=True, track="ui") == 0
    assert "`docs/design/components.md`, `docs/design/tokens.md`" in seen[-1]
    assert "tier-2-light" in seen[-1]

    # Combined track_refs + CLI --ref exceeding MAX_REFS fails closed (exit 3)
    extra9 = [f"docs/design/e{i}.md" for i in range(9)]
    assert mod.start(out, issue=61, phase="plan", tier=2, branch="61-ui", title=None,
                     dry_run=True, track="ui", refs=extra9) == 3
    assert "at most 10" in capsys.readouterr().err

    # Review phase on the same track succeeds and NEVER injects track_refs
    assert mod.start(out, issue=61, phase="review", tier=2, branch="61-ui", title=None,
                     dry_run=True, track="ui") == 0
    assert "Reference artifacts" not in seen[-1]
    assert "docs/design/components.md" not in seen[-1]

    # Cross-host / pre-history track resolved via wip_check -> tower.issue_facts gets track_refs
    import tower as _tower
    monkeypatch.setattr(mod, "steering_settings", lambda _root: {"tracks": {"ui": "Frontend", "api": "Backend"}})
    monkeypatch.setattr(mod, "begun_elsewhere", lambda _root, _issue: True)
    monkeypatch.setattr(_tower, "issue_facts", lambda _root, _issue: ("ui", None))
    assert mod.start(out, issue=62, phase="plan", tier=2, branch="62-inherited", title=None,
                     dry_run=True, track=None) == 0
    assert "`docs/design/components.md`, `docs/design/tokens.md`" in seen[-1]


def test_v2109_tier2_light_plan_skip_and_security_guards(render, tmp_path, monkeypatch, capsys):
    """v2.109 T1: Tier-2-Light `skipped plan-review work=<id>-plan: tier-2-light, ...` in
    the plan clears `_plan_states` and `chain` strictly for Tier 2, refusing Tier 3, bare
    work IDs, non-tier-2-light reasons, journal-only skips, fenced/commented skips,
    standing `-plan` blocks, `REPLAN … rebuild`, and gate code in prose or git diff."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    base = _git(out, "rev-parse", "HEAD").stdout.strip()

    def _make_branch(name: str, plan_body: str, *, extra_files: dict[str, str] | None = None,
                     journal_body: str | None = None) -> str:
        _git(out, "checkout", "-q", "-B", name, "main")
        plan = out / f".process-work/plans/2026-11-29-{name}.md"
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(plan_body, encoding="utf-8")
        if extra_files:
            for rel, content in extra_files.items():
                p = out / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
        if journal_body is not None:
            j = out / f".process-work/journal/issue-{name}/review.md"
            j.parent.mkdir(parents=True, exist_ok=True)
            j.write_text(journal_body, encoding="utf-8")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", f"plan: {name}")
        return _git(out, "rev-parse", "HEAD").stdout.strip()

    # 1. Valid Tier-2-Light skip in plan clears `_plan_states`
    tip_ok = _make_branch(
        "71-light",
        "# Plan 71\n\ntier: 2\nissue: #71\n\n- [ ] task 1\n\n"
        "skipped plan-review work=71-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
    )
    assert mod.plan_review_state_at(out, tip_ok, "71-light") == (2, True)

    # 2. Tier 3 NEVER clears via Tier-2-Light
    tip_t3 = _make_branch(
        "72-t3",
        "# Plan 72\n\ntier: 3\nissue: #72\n\n- [ ] task 1\n\n"
        "skipped plan-review work=72-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
    )
    assert mod.plan_review_state_at(out, tip_t3, "72-t3") == (3, False)

    # 3. Bare work=<id> (missing -plan) does NOT clear
    tip_bare = _make_branch(
        "73-bare",
        "# Plan 73\n\ntier: 2\nissue: #73\n\n- [ ] task 1\n\n"
        "skipped plan-review work=73: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
    )
    assert mod.plan_review_state_at(out, tip_bare, "73-bare") == (2, False)

    # 4. Non-tier-2-light skip reason (e.g. model-class override) does NOT clear
    tip_other_reason = _make_branch(
        "74-reason",
        "# Plan 74\n\ntier: 2\nissue: #74\n\n- [ ] task 1\n\n"
        "skipped plan-review work=74-plan: sonnet session wrote it\n",
    )
    assert mod.plan_review_state_at(out, tip_other_reason, "74-reason") == (2, False)

    # 5. Fenced or HTML-commented skip line does NOT clear
    tip_fenced = _make_branch(
        "75-fenced",
        "# Plan 75\n\ntier: 2\nissue: #75\n\n```text\n"
        "skipped plan-review work=75-plan: tier-2-light, example\n```\n",
    )
    assert mod.plan_review_state_at(out, tip_fenced, "75-fenced") == (2, False)

    # 6. Historical journal-only skip NEVER clears a plan
    tip_journal_only = _make_branch(
        "76-journal",
        "# Plan 76\n\ntier: 2\nissue: #76\n\n- [ ] task 1\n",
        journal_body="skipped plan-review work=76-plan: tier-2-light, old work\n",
    )
    assert mod.plan_review_state_at(out, tip_journal_only, "76-journal") == (2, False)

    # 7. Standing `REVIEW work=<id>-plan verdict=block` prevents Tier-2-Light bypass
    tip_blocked = _make_branch(
        "77-blocked",
        "# Plan 77\n\ntier: 2\nissue: #77\n\n- [ ] task 1\n\n"
        "skipped plan-review work=77-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
        journal_body=(
            f"REVIEW work=77-plan tier=2 reviewer=fresh model=claude-opus-5 "
            f"independence=bundle,non-implementing verdict=block round=1 "
            f"base={base} head={base} diff={'0' * 64}\n"
        ),
    )
    assert mod.plan_review_state_at(out, tip_blocked, "77-blocked") == (2, False)

    # 8. `REPLAN … rebuild` prevents Tier-2-Light bypass
    tip_rebuild = _make_branch(
        "78-rebuild",
        "# Plan 78\n\ntier: 2\nissue: #78\n\n- [ ] task 1\n\n"
        "REPLAN work=78 round=2: rebuild — design changed\n"
        "skipped plan-review work=78-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
    )
    assert mod.plan_review_state_at(out, tip_rebuild, "78-rebuild") == (2, False)

    # 9. Gate code named in plan OR modified in git diff prevents Tier-2-Light bypass
    tip_gate_prose = _make_branch(
        "79-gate-prose",
        "# Plan 79\n\ntier: 2\nissue: #79\n\nUpdate scripts/process/check_ui.py.\n\n"
        "skipped plan-review work=79-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
    )
    assert mod.plan_review_state_at(out, tip_gate_prose, "79-gate-prose") == (2, False)

    tip_gate_diff = _make_branch(
        "80-gate-diff",
        "# Plan 80\n\ntier: 2\nissue: #80\n\nSmall UI tweak.\n\n"
        "skipped plan-review work=80-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
        extra_files={"docs/process/ui-hygiene.local.json": '{"check_raw_sinks": false}\n'},
    )
    assert mod.plan_review_state_at(out, tip_gate_diff, "80-gate-diff") == (2, False)

    # 10. Real `chain()` queues `execute` for the valid Tier-2-Light branch (no stall!)
    _git(out, "checkout", "-q", "71-light")
    queued: list[tuple[int, str, bool]] = []
    monkeypatch.setattr(mod, "stop", lambda *a, **k: 0)
    monkeypatch.setattr(mod, "drain", lambda *a, **k: 0)
    monkeypatch.setattr(mod, "plan_gates", lambda _wt: None)
    monkeypatch.setattr(mod, "queue_add", lambda r, *, issue, phase, plan_review=False, **k:
                        queued.append((issue, phase, plan_review)))
    mod._write_record(out, "71-light", {"branch": "71-light", "issue": 71, "phase": "plan",
                                        "tier": 2, "started": 1, "pid": 999999, "pid_start": "1",
                                        "worktree": str(out)})
    mod._report.write_report(out, "planned", issue=71, note="plan ready", worker="71-light",
                             model="claude-sonnet-5")
    assert mod.chain(out) == 0
    assert queued == [(71, "execute", False)], capsys.readouterr().err

    # 11. Standing block using `#81-plan` still blocks a bare `issue: 81` Tier-2-Light plan,
    # even when a fake `reviewer=self` pass or non-ASCII journal shard (`über.md`) is present!
    tip_hash_block = _make_branch(
        "81-hash-block",
        "# Plan 81\n\ntier: 2\nissue: 81\n\n- [ ] task 1\n\n"
        "skipped plan-review work=81-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n",
        extra_files={
            ".process-work/journal/2026-11-über.md": (
                f"REVIEW work=#81-plan tier=2 reviewer=codex model=gpt-5 "
                f"independence=bundle,non-implementing verdict=block round=1 "
                f"base={base} head={base} diff={'0' * 64}\n"
                f"REVIEW work=81-plan tier=2 reviewer=self model=claude-sonnet-5 "
                f"independence=self verdict=pass round=2 "
                f"base={base} head={base} diff={'0' * 64}\n"
            ),
        },
    )
    assert mod.plan_review_state_at(out, tip_hash_block, "81-hash-block") == (2, False)

    # 12. Padded `track_refs` deduplicates cleanly against CLI `--ref` without false MAX_REFS error,
    # and a symlink loop fails closed instead of raising unhandled RuntimeError
    local_policy = out / "docs/process/model-policy.local.json"
    local_policy.write_text(json.dumps({
        "track_refs": {"ui": [f" docs/r{i}.md " for i in range(10)]},
    }), encoding="utf-8")
    pol = mod.load_policy(out)
    merged, why = mod._merge_track_refs(pol, "ui", ["docs/r0.md"], "execute", out)
    assert why is None and len(merged) == 10 and merged[0] == "docs/r0.md"
    (out / "loop_a.md").symlink_to("loop_b.md")
    (out / "loop_b.md").symlink_to("loop_a.md")
    _refs, why_loop = mod._validate_refs(["loop_a.md"], "execute", out)
    assert why_loop is not None







def _gone_worker(render, tmp_path, monkeypatch, **extra):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    rec = {"branch": "7-work", "issue": 7, "phase": "plan", "tier": 2,
           "tmux_window": "@9", "started": 1, **extra}
    mod._write_record(out, "7-work", rec)
    tmux = []
    monkeypatch.setattr(mod, "_pane_state", lambda w: "gone")
    monkeypatch.setattr(mod, "_tmux", lambda *a: tmux.append(a) or subprocess.CompletedProcess(a, 1, "", "gone"))
    return out, mod, out / ".git/process-dispatch/7-work.json", tmux


def test_start_replaces_the_record_of_a_worker_whose_window_is_gone(render, tmp_path, monkeypatch):
    """Downstream Kenni #2248: a worker whose tmux window is gone blocked its branch until a manual stop."""
    import signal
    out, mod, path, _tmux = _gone_worker(render, tmp_path, monkeypatch)
    _fake_command(out, "sleep 30\n")
    rc = mod.start(out, issue=7, phase="plan", tier=2, branch="7-work", title=None, dry_run=False)
    rec = json.loads(path.read_text()) if path.is_file() else {}
    try:
        assert rc == 0
        assert "tmux_window" not in rec and rec.get("pid"), rec
    finally:
        if rec.get("pid"):
            try:
                os.killpg(os.getpgid(rec["pid"]), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass


def test_stop_removes_a_gone_workers_record_although_its_worktree_is_dirty(render, tmp_path, monkeypatch, capsys):
    """Downstream Kenni #2248: stop refused a gone worker over its dirty worktree — nothing left to stop."""
    wt = tmp_path / "wt"
    out, mod, path, tmux = _gone_worker(render, tmp_path, monkeypatch, worktree=str(wt))
    _git(out, "worktree", "add", "-q", "-b", "7-work", str(wt))
    (wt / "draft.md").write_text("plan in progress\n")
    assert mod.stop(out, "7-work", force=False) == 0
    said = capsys.readouterr()
    assert "7-work is gone — record removed" in said.out, said.out + said.err
    assert not path.exists()
    assert (wt / "draft.md").read_text() == "plan in progress\n"
    assert not [a for a in tmux if a[0] == "kill-window"]


def test_antigravity_harness_policy_pricing_and_dry_run(render, tmp_path, capsys):
    """`dispatch.py --harness antigravity` loads model-policy.antigravity.json (+ .local.json),
    exposes Gemini 4 pricing to load_pricing(), omits Claude's SHELL_FORM block, and builds
    the `agy` CLI argv cleanly."""
    out = render(tmp_path, {"project_name": "d"})
    _repo(out)
    mod = _load_dispatch(out)
    pol = mod.load_policy(out, harness="antigravity")
    assert mod.cell_for(pol, 1, "execute").model == "gemini-4-hydrogen"
    assert mod.cell_for(pol, 2, "plan").model == "gemini-4-neon"
    assert mod.cell_for(pol, 2, "execute").model == "gemini-4-hydrogen"
    c3 = mod.cell_for(pol, 3, "review")
    assert c3.model == "gemini-4-neon" and c3.effort is None  # v2.117: neon, medium from effort_defaults
    assert mod.cell_for(pol, 2, "execute", "mechanical").model == "gemini-3.5-flash-lite"

    (out / "docs/process/model-policy.antigravity.local.json").write_text(
        json.dumps({"default": {"plan": "gemini-4-argon"}}), encoding="utf-8"
    )
    assert mod.cell_for(mod.load_policy(out, harness="antigravity"), None, "plan").model == "gemini-4-argon"

    pricing = mod.load_pricing(out)
    assert pricing["gemini-4-neon"]["input"] == 3.0
    assert pricing["gemini-4-hydrogen"]["output"] == 7.5
    assert pricing["gemini-4-carbon"]["input"] == 4.0

    rc = mod.start(out, issue=9, phase="plan", tier=2, branch="9-ag", title=None,
                   dry_run=True, harness="antigravity")
    said = capsys.readouterr()
    assert rc == 0, said.err + said.out
    assert "'agy'" in said.out and "'gemini-4-neon'" in said.out and "'accept-edits'" in said.out



def test_an_unreadable_journal_never_clears_a_tier2_light_skip(render, tmp_path, monkeypatch):
    """Whether a `-plan` block stands is unknown when git cannot read the journal: the
    Tier-2-Light skip clears nothing then (review of v2.112's batched journal read)."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    mod = _load_dispatch(out)
    _git(out, "checkout", "-q", "-B", "71-light", "main")
    plan = out / ".process-work/plans/2026-11-29-71-light.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan 71\n\ntier: 2\nissue: #71\n\n- [ ] task 1\n\n"
                    "skipped plan-review work=71-plan: tier-2-light, 1 parcel, <=200 LOC, "
                    "no risk triggers\n", encoding="utf-8")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: 71")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert mod.plan_review_state_at(out, tip, "71-light") == (2, True)
    review = sys.modules["check_review"]

    def unreadable(*_a, **_k):
        raise review.GitReadError("journal unreadable")
    monkeypatch.setattr(review, "_journal_blobs", unreadable)
    assert mod.plan_review_state_at(out, tip, "71-light") == (2, False)


def _commit_cap_round(out, rnd, work, *, phase=" phase=plan", head=None, tier=3, verdict="block"):
    base = _git(out, "rev-parse", "main").stdout.strip()
    head = head or _git(out, "rev-parse", "HEAD").stdout.strip()
    journal = out / ".process-work/journal/cap.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("a") as stream:
        stream.write(f"REVIEW work={work} tier={tier} reviewer=fresh model=cross "
                     f"independence=bundle,non-implementing verdict={verdict} "
                     f"round={rnd} base={base} head={head}{phase}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", f"record round {rnd}")


@pytest.mark.parametrize("scenario,expected", [
    ("qualified", "execute"), ("tie", "execute"), ("one", "review"),
    ("lenses", "review"), ("tier", "review"), ("legacy", "review"),
    ("earlier", "review"), ("off-range", "review"), ("missing-head", "review"), ("base", "review"),
    ("malformed", "review"), ("unreadable", "review"), ("mixed", "review"),
    ("rebuild", "review"), ("later-pass", "review"),
])
def test_plan_cap_only_advances_a_revised_planner(render, tmp_path, monkeypatch, scenario, expected):
    """AC-3/5: only an eligible pair of committed plan reviews can advance the chain."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    mod = _load_dispatch(out)
    assert _chain_planned(mod, out, monkeypatch) == [("review", True)]
    first = _git(out, "rev-parse", "HEAD").stdout.strip()
    _commit_cap_round(out, 1, "#7-plan")
    assert _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True, state="blocked") == []
    plan = out / ".process-work/plans/2026-10-09-fetch.md"
    plan.write_text(plan.read_text() + "\nThe planner revised the first finding.\n")
    _git(out, "commit", "-qam", "revise first plan")
    assert _chain_planned(mod, out, monkeypatch) == [("review", True)]
    if scenario == "earlier":
        _git(out, "mv", str(plan), str(plan.with_name("new-fetch.md")))
        _git(out, "commit", "-qm", "replace the plan")
        plan = plan.with_name("new-fetch.md")
    if scenario != "one":
        second_work = "fetch-plan" if scenario == "mixed" else "owner/repo#7-plan"
        alternate = {"missing-head": "f" * 40, "lenses": first,
                     "off-range": _git(out, "rev-parse", "main").stdout.strip()}
        _commit_cap_round(out, 1 if scenario == "lenses" else 2, second_work,
                          phase="" if scenario == "legacy" else " phase=plan",
                          head=alternate.get(scenario), tier=2 if scenario == "tier" else 3)
    assert _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True, state="blocked") == []
    if scenario in {"tie", "later-pass"}:
        _commit_cap_round(out, 2 if scenario == "tie" else 3, "7-plan", phase="", verdict="pass")
    elif scenario == "malformed":
        with (out / ".process-work/journal/cap.md").open("a") as stream:
            stream.write("REVIEW broken\n")
    elif scenario == "unreadable":
        shard = out / ".process-work/journal/cap.md"
        shard.unlink()
        shard.symlink_to("absent.md")
        _git(out, "add", str(shard))
    elif scenario == "base":
        feature = _git(out, "rev-parse", "HEAD").stdout.strip()
        _git(out, "checkout", "-q", "main")
        _commit_cap_round(out, 1, "7-plan", phase="")
        _git(out, "checkout", "-q", "b")
        assert _git(out, "rev-parse", "HEAD").stdout.strip() == feature
        # The older verdict travels in the integration snapshot even though the
        # planner forked before that integration commit.
    if scenario == "rebuild":
        plan.write_text(plan.read_text() + "\nREPLAN work=7 round=2: rebuild — change architecture\n")
    plan.write_text(plan.read_text() + "\nFinal revision after the review.\n")
    _git(out, "commit", "-qam", "revise final plan")
    assert _chain_planned(mod, out, monkeypatch) == [(expected, expected == "review")]
    if scenario == "qualified":
        assert _chain_planned(mod, out, monkeypatch, phase="review", plan_review=True, state="review-pass") == []
        assert "verdict=pass" not in (out / ".process-work/journal/cap.md").read_text()
    if scenario == "rebuild":
        tip = lambda: _git(out, "rev-parse", "HEAD").stdout.strip()  # noqa: E731
        rel = plan.relative_to(out).as_posix()
        assert mod.rebuild_needs_plan_review(out, "b", tip()) == [rel]
        _commit_cap_round(out, 3, "7-plan", phase="", verdict="pass")
        assert mod.rebuild_needs_plan_review(out, "b", tip()) == []
        assert _chain_planned(mod, out, monkeypatch) == [("execute", False)]
        plan.write_text(plan.read_text().replace("change architecture", "replace a different owner"))
        _git(out, "commit", "-qam", "replace the rebuild decision")
        assert mod.rebuild_needs_plan_review(out, "b", tip()) == [rel]
        assert _chain_planned(mod, out, monkeypatch) == [("review", True)]


@pytest.fixture
def risk_start(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    dispatch = _load_dispatch(out)
    seen = _started_prompts(dispatch, monkeypatch)
    monkeypatch.setattr(dispatch, "runnable", lambda _: None)
    risks = ".process-work/plans/archive/risk.md"
    plan = ".process-work/plans/2020-01-01-42.md"
    items = ["- D1 [data] Deleted input `src/old.py`",
             "- P1 [production] Planned input `src/planned.py`"]
    items += [f"- R{i} [data] " + "x" * 250 + " `src/old.py`" for i in range(10, 20)]
    _commit_file(out, risks, "## Residuals\n" + "\n".join(items) + "\n", "base risks")
    _commit_file(out, plan, "# Plan\n\ntier: 2\nissue: #42\n\nEdit `src/planned.py`\n", "active plan")
    _commit_file(out, "src/old.py", "old\n", "old input")
    _git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setattr(dispatch, "_remote_head_or_none", lambda *a: "")
    _git(out, "checkout", "-qb", "42-work")

    def start(phase="execute"):
        rc = dispatch.start(out, issue=42, phase=phase, tier=2, branch="42-work", title=None,
                            dry_run=True, warm=(phase == "execute"))
        assert rc == 0
        return seen[-1]

    return out, dispatch, start, plan, risks


def test_start_brief_lists_open_risks_for_the_branch_files(risk_start):
    out, _dispatch_mod, start, plan, _risks = risk_start
    _git(out, "rm", "-q", "src/old.py")
    _git(out, "commit", "-qm", "remove old input")
    # A changed plan contributes references even if the product file is untouched.
    _commit_file(out, plan, (out / plan).read_text() + "\nTrack input\n", "edit plan")
    note = start().split("\n\nOpen risks matching execute files:", 1)[1].split("\n\n", 1)[0]
    entries = [line for line in note.splitlines() if line.startswith("- risk:")]
    assert len(entries) == 8 and all(len(line) <= 200 for line in entries)
    assert "risk:D1" in note and "4 more matching risks" in note
    assert "risks.py list --files" in note and len(note) < 2000
    # Match the planned path by itself too, outside the deletion's cap.
    _git(out, "reset", "--hard", "main")
    _commit_file(out, plan, (out / plan).read_text() + "\nTrack input\n", "edit plan")
    assert "- risk:P1" in start()


def test_start_prompt_unchanged_without_matching_risks(risk_start, monkeypatch):
    out, dispatch, start, _plan, _risks = risk_start
    empty = start()
    _commit_file(out, "src/unrelated.py", "x\n", "unrelated")
    assert start() == empty and "Open risks" not in empty
    monkeypatch.setattr(dispatch, "reviewed_tip", lambda *a, **k: None)
    assert start() == empty
    _commit_file(out, "src/old.py", "modified\n", "matching file")
    for phase in ("plan", "review"):
        assert "Open risks" not in start(phase)


@pytest.mark.parametrize("fault", ["diff", "plan", "register", "unexpected"])
def test_register_failure_is_visible_and_harmless_at_start(risk_start, monkeypatch, fault):
    import risks
    out, _dispatch_mod, start, plan, _risks = risk_start
    _commit_file(out, plan, (out / plan).read_text() + "\nTrack\n", "edit plan")
    original = risks.GitRead.run

    def fail(reader, *args, **kwargs):
        if fault == "unexpected":
            raise RuntimeError("internal register failure")
        if (fault == "diff" and args[0] == "diff"
                or fault == "plan" and args[0] == "ls-tree" and plan in args
                or fault == "register" and args[0] == "ls-tree" and plan not in args):
            raise risks.ReadError("fixture refused a local read")
        return original(reader, *args, **kwargs)

    monkeypatch.setattr(risks.GitRead, "run", fail)
    prompt = start()
    assert "Open risks unknown" in prompt and "risks.py list" in prompt
    assert "internal register failure" not in prompt


@pytest.mark.parametrize("damage", ["listing", "plan", "utf8", "rename-source", "open", "none"])
def test_origin_completion_in_the_explicit_pushed_chain(offer_session, monkeypatch, capsys, damage):
    """O AC-1 and AC-3: unreadable discovery holds the real execute transition."""
    mod, work, _, record = offer_session
    destination = ".process-work/plans/2026-12-08-new.md"
    source = ".process-work/plans/2026-12-08-old.md"
    if damage == "rename-source":
        _git(work, "checkout", "-q", "main")
        _commit_file(work, source, "# Old\nissue: #8\n" + "Context\n" * 30, "old plan")
        _git(work, "push", "-q", "origin", "main")
        _git(work, "checkout", "-q", "-B", "w", "main")
        _git(work, "mv", source, destination)
        _commit_file(work, destination, "# Old\nissue: #7\n" + "Context\n" * 30, "rename with new issue")
    else:
        _commit_file(work, destination, "# New\nissue: #7\n- [x] done\n", "new plan")
    second = ".process-work/plans/2026-12-08-second.md"
    task = "- [ ] open\n" if damage == "open" else "- [x] done\n"
    _commit_file(work, second, "# Second\n" + task + "\n```md\n- [ ] example\n```\n", "second plan")
    if damage == "utf8":
        (work / second).write_bytes(b"# Invalid\n\xff\n")
        _git(work, "commit", "-qam", "unreadable plan")
    _commit_file(work, "a.py", "a = 1\n", "implement")
    _git(work, "push", "-q", "--force", "origin", "w")
    record(phase="execute", state="pushed")
    if damage in ("listing", "plan", "rename-source"):
        read_bytes = mod._review._git_bytes

        def read(root, *argv):
            if (damage == "listing" and argv[:2] == ("diff", "--name-status")
                    or damage == "plan" and argv[0] == "show" and argv[1].endswith(":" + second)
                    or damage == "rename-source" and argv[0] == "show" and argv[1].endswith(":" + source)):
                return None
            return read_bytes(root, *argv)

        git = mod._git

        def git_read(root, *argv):
            if damage == "plan" and argv[0] == "show" and argv[1].endswith(":" + second):
                return subprocess.CompletedProcess(argv, 1, "", "missing plan blob")
            return git(root, *argv)

        monkeypatch.setattr(mod._review, "_git_bytes", read)
        monkeypatch.setattr(mod, "_git", git_read)

    assert mod.chain(work) == 0
    queue = mod.queue_load(work)
    if damage == "none":
        assert [(row["issue"], row["phase"]) for row in queue] == [(7, "review")]
    else:
        assert queue == []
        said = capsys.readouterr()
        if damage == "open":
            assert "still has open tasks" in said.out
        else:
            assert "cannot read its plan or code on origin" in said.err


@pytest.mark.parametrize("publication", ["same", "moved", "deleted"])
def test_origin_phase_base_follows_bundle_in_chain(render, tmp_path, monkeypatch, capsys, publication):
    """O AC-2: a second host can move origin between chain prefetch and launch."""
    root = render(tmp_path / "controller", {"project_name": "d", "modules": {}})
    policy = root / "docs/process/model-policy.json"
    values = json.loads(policy.read_text())
    values["tiers"]["3"]["review"] = {"model": "gpt-6-astra", "harness": "codex"}
    policy.write_text(json.dumps(values))
    _repo(root)
    origin = tmp_path / "origin.git"
    _git(root, "clone", "-q", "--bare", str(root), str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "checkout", "-qb", "w")
    _commit_file(root, ".process-work/plans/2026-12-08-work.md",
                 "# Work\ntier: 3\nissue: #7\n- [x] done\n", "completed plan")
    _commit_file(root, "src/a.py", "a = 1\n", "code")
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    base = _git(root, "rev-parse", "main").stdout.strip()
    _git(root, "push", "-q", "origin", "w")
    _git(root, "checkout", "-q", "main")
    _git(root, "fetch", "-q", "origin")
    other = tmp_path / "reviewer"
    _git(root, "clone", "-q", "-b", "w", str(origin), str(other))
    _git(other, "config", "user.email", "t@t")
    _git(other, "config", "user.name", "t")

    d = _load_dispatch(root)
    import _dispatch_codex as codex

    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_kw: [])
    monkeypatch.setattr(codex, "executable", lambda *_a, **_kw: sys.executable)
    monkeypatch.setattr(codex, "probe", lambda *_a: None)
    monkeypatch.setattr(codex, "activate", lambda *_: None)
    prepare = codex.prepare_review
    line = (f"REVIEW work=7 tier=3 reviewer=fresh model=cross "
            f"independence=bundle,non-implementing,cross-model verdict=pass round=1 base={base} head={head}\n")

    def build(wt, *args, **kwargs):
        bundle = prepare(wt, *args, **kwargs)
        assert d._remote_head(root, "w") == head
        if publication == "moved":
            _commit_file(other, ".process-work/journal/pass.md", line, "attestation")
            _git(other, "push", "-q", "origin", "w")
        elif publication == "deleted":
            _git(other, "push", "-q", "origin", "--delete", "w")
        return bundle

    launches = []

    def launch(_parent, _argv, _wt, env, rec, **_kwargs):
        launches.append(env["PROCESS_PHASE_BASE"])
        assert d._remote_head(root, "w") == head  # the surrounding cache was restored
        evidence = Path(rec["schema"]).parent
        receipt = {"pid": os.getpid(), "invocation": "fixture"}
        (evidence / "terminal.json").write_text(json.dumps({**receipt, "outcome": "completed", "exit_code": 0}))
        return {**receipt, "evidence": str(evidence)}

    monkeypatch.setattr(codex, "prepare_review", build)
    monkeypatch.setattr(codex, "launch", launch)
    d._write_record(root, "w", {"branch": "w", "issue": 7, "tier": 3, "phase": "execute",
                                "started": int(time.time()), "worktree": str(root)})
    d._report.write_report(root, "pushed", issue=7, note="", worker="w", model="fixture")
    assert d.chain(root) == 0
    said = capsys.readouterr()
    assert len(launches) == 1, said.out + said.err
    rec = d._load_record(root, "w")[1]
    assert rec["binding"]["head"] == head
    if publication == "same":
        assert launches == [head] and rec["phase_base"] == head
        wt = Path(rec["worktree"])
        _commit_file(wt, ".process-work/journal/pass.md", line, "attestation")
        _git(wt, "push", "-q", "origin", "w")
        tip = _git(wt, "rev-parse", "HEAD").stdout.strip()
        d._report.write_report(root, "review-pass", issue=7, note="", worker="w", model="fixture")
        offered = []

        def offer(root, *, branch, tip):
            with d._strict_record_reads():
                current = d._load_record(root, branch)[1]
            offered.append(d.phase_attestation(root, current, tip))
            return {"state": "comparison", "reason": "observed"}

        monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=offer))
        monkeypatch.setattr(d, "stop", lambda *_a, **_kw: 0)
        assert d.chain(root) == 0
        assert offered == [d.PhaseAttestation(tip, "#7", d._review._record_identity(
            d._review.parse_review_lines(line)[0][0][1]))]
    else:
        expected = _git(other, "rev-parse", "HEAD").stdout.strip() if publication == "moved" else ""
        assert launches == [expected] and "phase_base" not in rec


@pytest.mark.parametrize("condition", [
    "pass", "higher-block", "equal-block", "alias-block", "stale-head", "code-changed", "moved-tip",
    "malformed", "plan-lens", "legacy", "unknown-base", "quick", "delta", "alias-pass", "tied",
    "invalid-other-plan", "ambiguous", "issue-only", "full-stem", "bad-issue", "independence", "plan-key",
    "issue-matches-only-alias",
])
def test_phase_attestation_identity_is_bound_to_the_review(offer_session, condition):
    """O AC-2: proof comes from one published attestation shape, independently of authorization."""
    d, work, _, record = offer_session
    _git(work, "reset", "--hard", "main")
    slug = {"plan-key": "2026-12-08-work-plan", "issue-matches-only-alias": "2026-12-08-7"}.get(
        condition, "2026-12-08-work")
    base = _git(work, "rev-parse", "main").stdout.strip()
    if condition != "issue-only":
        issue = 8 if condition == "issue-matches-only-alias" else 7
        _commit_file(work, f".process-work/plans/{slug}.md", f"# Work\nissue: #{issue}\n", "plan")
    if condition == "ambiguous":
        _commit_file(work, ".process-work/plans/other.md", "# Also #7\nissue: #7\n", "other plan")
    if condition == "plan-key":
        _commit_file(work, f".process-work/plans/{slug.removesuffix('-plan')}.md",
                     "# Other work\nissue: #8\n", "plan whose plan-review key collides")
    if condition == "invalid-other-plan":
        rel = work / ".process-work/plans/other.md"
        rel.write_bytes(b"# Unrelated\nissue: #8\n\xff\n")
        _git(work, "add", str(rel))
        _git(work, "commit", "-qm", "unreadable identity")
    journal = ".process-work/journal/review.md"

    def review(work_id, head, *, verdict="pass", round_=1):
        return (f"REVIEW work={work_id} tier=3 reviewer=fresh model=cross independence=bundle,non-implementing,cross-model "
                f"verdict={verdict} round={round_} base={base} head={head}\n")

    if condition in ("higher-block", "equal-block", "alias-block"):
        block = review("work" if condition == "alias-block" else slug, base, verdict="block",
                       round_=2 if condition == "higher-block" else 1)
        _commit_file(work, journal, block, "standing block")
    _commit_file(work, "a.py", "a = 1\n", "code")
    head = _git(work, "rev-parse", "HEAD").stdout.strip()
    work_id = {"alias-pass": "work", "full-stem": slug, "plan-key": slug,
               "issue-matches-only-alias": slug}.get(condition, "#7")
    line = review(work_id, base if condition == "stale-head" else head)
    if condition == "delta":
        line = line.rstrip() + " mode=delta\n"
    if condition == "tied":
        line += review("7", head).replace("reviewer=fresh", "reviewer=second")
    if condition == "malformed":
        line += "REVIEW work=7 verdict=unknown\n"
    if condition == "independence":
        line = line.replace(",cross-model", "")
    if condition == "code-changed":
        (work / "a.py").write_text("a = 2\n")
    _commit_file(work, journal, line, "attest")  # removes any standing block at the base
    if condition == "moved-tip":
        _git(work, "commit", "--allow-empty", "-qm", "bookkeeping after attest")
    tip = _git(work, "rev-parse", "HEAD").stdout.strip()
    session = {"phase_base": head if condition != "unknown-base" else "", "binding": {"head": head},
               "harness": "codex", "invocation": "review-run"}
    if condition == "legacy":
        session.pop("phase_base")
    if condition == "plan-lens":
        session.update(lens={"work": "7"}, plan_review=True)
    if condition in ("full-stem", "alias-pass", "plan-key"):
        session["work"] = work_id
    quick = condition == "quick"
    rec = record(phase="execute" if quick else "review", quick=quick, state=None, **session)
    if condition == "bad-issue":
        rec["issue"] = 7.5
    result = d.phase_attestation(work, rec, tip)
    if condition in ("pass", "issue-only", "full-stem"):
        fields = d._review.parse_review_lines(line)[0][0][1]
        assert result == d.PhaseAttestation(tip, "slug:" + slug if condition == "full-stem" else "#7",
                                            d._review._record_identity(fields))
    else:
        reason = {
            "higher-block": "standing block", "equal-block": "standing block", "alias-block": "standing block",
            "stale-head": "does not attest", "code-changed": "changes reviewed paths",
            "moved-tip": "single attestation commit", "malformed": "journal is unreadable",
            "plan-lens": "local supervised code review", "quick": "local supervised code review",
            "legacy": "no published phase base", "unknown-base": "no published phase base",
            "delta": "does not attest", "alias-pass": "full stem", "tied": "ambiguous winning passes",
            "invalid-other-plan": "identity is unreadable", "ambiguous": "identity is ambiguous",
            "bad-issue": "no readable review work", "independence": "independence", "plan-key": "plan review",
            "issue-matches-only-alias": "only matches a de-dated plan alias",
        }[condition]
        assert isinstance(result, str) and reason in result, result


def test_quick_execute_still_offers_an_explicit_self_check_without_phase_proof(
        render, tmp_path, monkeypatch, capsys):
    """O AC-2: a quick execute takes its established report path after implementing."""
    root = render(tmp_path / "controller", {"project_name": "d", "modules": {}})
    _fake_command(root, "exit 0\n")
    _repo(root)
    origin = tmp_path / "origin.git"
    _git(root, "clone", "-q", "--bare", str(root), str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "fetch", "-q", "origin")
    d = _load_dispatch(root)
    assert d.start(root, issue=7, tier=1, phase="execute", branch="7-work", title=None, dry_run=False) == 0
    rec = d._load_record(root, "7-work")[1]
    assert rec["quick"] is True and "phase_base" not in rec
    wt = Path(rec["worktree"])
    _commit_file(wt, "src/quick.py", "value = 1\n", "quick implementation")
    head = _git(wt, "rev-parse", "HEAD").stdout.strip()
    base = _git(root, "rev-parse", "main").stdout.strip()
    _commit_file(wt, ".process-work/journal/self.md",
                 f"REVIEW work=7 tier=1 reviewer=self model=fixture independence=self "
                 f"verdict=pass round=1 base={base} head={head}\n", "self-check")
    tip = _git(wt, "rev-parse", "HEAD").stdout.strip()
    _git(wt, "push", "-q", "origin", "7-work")
    # the run's own line (v2.142: a current worker stamps its run id; an id-less line of the
    # start second is never lent)
    d._report.write_report(root, "review-pass", issue=7, note="", worker="7-work", model="fixture",
                           run_id=rec.get("run_id"))
    offered = []

    def offer(root, *, branch, tip):
        with d._strict_record_reads():
            current = d._load_record(root, branch)[1]
        offered.append((tip, d.phase_attestation(root, current, tip)))
        return {"state": "comparison", "reason": "observed"}

    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=offer))
    assert d.chain(root) == 0
    assert offered == [(tip, "session is not a local supervised code review")], capsys.readouterr()
    assert d._load_record(root, "7-work") is None


@pytest.mark.parametrize("event", ["worker-veto", "deleted-task", "bookkeeping", "remote-terminal", "damaged"])
def test_origin_evidence_alone_does_not_change_controller_reports_or_rows(
        offer_session, monkeypatch, tmp_path, event):
    """O AC-3: explicit session inputs stay authoritative, including unreadable input."""
    d, work, _, record = offer_session
    if event == "deleted-task":
        plan = ".process-work/plans/work.md"
        _commit_file(work, plan, "# Work\n- [ ] task\n", "task")
        _commit_file(work, "a.py", "a = 1\n", "code")
        _commit_file(work, plan, "# Work\n", "task deleted")
        _git(work, "push", "-q", "origin", "w")
    record(phase="execute" if event == "deleted-task" else "review",
           state="blocked" if event == "worker-veto" else None, remote=event == "remote-terminal")
    path = d._report.reports_path(work)
    if event == "damaged":
        path.write_bytes(b"bad report\n")
    before = path.read_bytes() if path.exists() else None

    def unexpected(*_a, **_kw):
        pytest.fail(f"{event} unexpectedly stopped, queued, published or offered")

    monkeypatch.setattr(d, "stop", unexpected)
    monkeypatch.setattr(d, "queue_add", unexpected)
    monkeypatch.setattr(d, "_publish_remote_review_outcome", unexpected)
    monkeypatch.setitem(sys.modules, "train", SimpleNamespace(offer=unexpected))
    assert d.chain(work) == (1 if event == "damaged" else 0)
    assert d.queue_load(work) == []
    assert (path.read_bytes() if path.exists() else None) == before

    trace = tmp_path / "tower-git.trace"
    monkeypatch.setenv("GIT_TRACE", str(trace))
    result = subprocess.run([sys.executable, str(Path(d.__file__).with_name("tower.py")), str(work),
                             "--remote", "--json", "--section", "controller"],
                            capture_output=True, text=True, check=True)
    controller = json.loads(result.stdout)["controller"]
    assert bool(controller["errors"]) == (event == "damaged")
    assert "ls-remote" not in trace.read_text() and "fetch" not in trace.read_text()


# --- Q: an owner veto returns the work; a reversible owner question proceeds (T5) ----------------

Q_PLAN = ".process-work/plans/2026-12-09-feature.md"
Q_PLAN_TEXT = "# Feature\n\ntier: 1\nissue: #7\n\n## Decisions\n\n- DECISION 2026-12-09 dev-process: start.\n"
Q_BLOCK = """- DECISION NEEDED 2026-12-09 owner: Which list order does the overview use?
  - frame: the overview lists items; the worker stopped at the sort order
  - option A: newest first effect: you see fresh items at once
  - option B: by name effect: you find a known item faster
  - recommendation: A fresh items matter most in daily use
  - reversible: yes — the order is one line of code
"""


def _qgit(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def q_case(render_git, tmp_path, monkeypatch):
    import datetime as dt
    import importlib.util
    out = render_git(tmp_path / "r", {"project_name": "q", "modules": {}})
    d = _load_dispatch(out)
    spec = importlib.util.spec_from_file_location("oq_dispatch_test", out / "scripts/process/owner_questions.py")
    oq = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oq)
    _qgit(out, "checkout", "-q", "-b", "7-feature")
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (out / Q_PLAN).write_text(Q_PLAN_TEXT)
    _qgit(out, "add", "-A")
    _qgit(out, "commit", "-qm", "plan")
    now = int(time.time())
    rec = {"branch": "7-feature", "phase": "plan", "issue": 7, "started": now, "tier": 1,
           "worktree": str(out), "state": "live"}
    rep = {"worker": "7-feature", "state": "planned", "epoch": now}
    records, reports, events = [rec], [rep], []
    monkeypatch.setattr(d, "records", lambda *_a, **_kw: records)
    monkeypatch.setattr(d._report, "read_reports", lambda *_a, **_kw: reports)
    monkeypatch.setattr(d, "_load_record", lambda *_a: (out, dict(rec)))
    monkeypatch.setattr(d, "stop", lambda *_a, **_kw: events.append(("stop",)) or 0)
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: events.append(("queue", kw["phase"], kw.get("brief"))))
    monkeypatch.setattr(d, "drain", lambda *_a: events.append(("drain",)) or 0)
    when = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    ns = SimpleNamespace(d=d, oq=oq, root=out, rec=rec, rep=rep, records=records, reports=reports,
                         events=events, now=when)
    # the dispatch record `ask` reads its phase from (the chain reads the patched one)
    oq._dispatch()._write_record(out, "7-feature", {"branch": "7-feature", "phase": "plan", "issue": 7})
    return ns


def _q_ask_and_veto(q, words="by name, please"):
    assert q.oq.ask(q.root, Q_PLAN, Q_BLOCK.encode(), now=q.now) == 0
    asked = _qgit(q.root, "rev-parse", "HEAD")
    qid = _qgit(q.root, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    assert q.oq.veto(q.root, qid, words.encode(), now=q.now) == 0
    return qid, asked, _qgit(q.root, "rev-parse", "HEAD")


def test_start_records_the_worktree_head_as_start_head(render, tmp_path):
    # review R4 F3: L-Q1's rework session is found from the head the session started on
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    r = _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--tier", "2", "--branch", "7-head")
    assert r.returncode == 0, r.stderr
    try:
        wt = out.parent / "repo-7-head"
        rec = _load_dispatch(out)._load_record(out, "7-head")[1]
        head = _git(wt, "rev-parse", "HEAD").stdout.strip()
        assert len(head) == 40 and rec["start_head"] == head
    finally:
        _dispatch(out, "stop", "7-head", "--force")


def test_owner_veto_returns_an_ended_session_once(q_case, capsys):
    q = q_case
    qid, asked, _vetoed = _q_ask_and_veto(q)
    q.rec["start_head"] = asked  # started before the veto
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or q.records.clear() or 0
    assert q.d._chain(q.root) == 0
    [stop, (kind, phase, brief), drain] = q.events
    assert stop == ("stop",) and kind == "queue" and phase == "plan" and drain == ("drain",)
    assert f"Owner veto q={qid}" in brief and '"by name, please"' in brief and "without option A" in brief
    assert "`rework (answered " in brief  # review R4 F7: the one spelling that reads as answered
    q.events.clear()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]  # queued once


def test_owner_veto_return_enqueue_failure_holds_the_handoff(q_case, monkeypatch):
    """The real owner-veto return through the tick: the session is stopped, then its successor
    cannot be queued. The effect returns the failure; the hold is the handoff's
    (`handoff:<branch>`, with the `queue add` command), survives the tick that removed the
    record, and closes only once the successor is queued."""
    q = q_case
    _qid, asked, _vetoed = _q_ask_and_veto(q)
    q.rec["start_head"] = asked
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or q.records.clear() or 0

    def refuse(*_a, **_kw):
        raise OSError("disk full")

    monkeypatch.setattr(q.d, "queue_add", refuse)
    monkeypatch.setattr(q.d, "auto_reap_worktrees", lambda *_a: [])
    q.d.autopilot(q.root)
    assert q.events[0] == ("stop",)
    q.d.autopilot(q.root)
    [held] = [h for h in q.d.open_holds(q.root) if h["source"] == "handoff"]
    assert (held["scope"], held["reason"]) == ("handoff:7-feature", "successor-not-queued")
    assert held["detail"]["phase"] == "plan" and "queue add --issue 7 --phase plan" in held["detail"]["command"]
    assert not [h for h in q.d.open_holds(q.root) if h["scope"] == "record:7-feature"]  # not the removed record's
    monkeypatch.setattr(q.d, "start", lambda *_a, **_kw: 3)
    payload = {"issue": 7, "phase": "plan", "tier": None, "refs": [], "branch": "7-feature",
               **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
               **{k: None for k in ("title", "harness", "cls", "track", "over_wip", "brief", "umbrella", "part")}}
    assert q.d._enqueue_start(q.root, payload) == 0
    q.d.autopilot(q.root)
    assert not [h for h in q.d.open_holds(q.root) if h["source"] == "handoff"]


@pytest.mark.parametrize("phase, state", [("review", "review-pass"), ("execute", "done")])
def test_owner_veto_returns_a_later_phase_started_on_the_veto(q_case, phase, state):
    q = q_case
    _qid, _asked, vetoed = _q_ask_and_veto(q)
    q.rec.update(phase=phase, start_head=vetoed)
    q.rep["state"] = state
    assert q.d._chain(q.root) == 0
    assert [e[:2] for e in q.events] == [("stop",), ("queue", "plan"), ("drain",)]


def test_owner_veto_rework_session_is_not_returned(q_case, capsys):
    q = q_case
    qid, _asked, vetoed = _q_ask_and_veto(q)
    # the rework session starts on the veto commit; a rebase later does not change what it is
    _qgit(q.root, "checkout", "-q", "main")
    (q.root / "other.txt").write_text("x\n")
    _qgit(q.root, "add", "-A")
    _qgit(q.root, "commit", "-qm", "main moves")
    _qgit(q.root, "checkout", "-q", "7-feature")
    _qgit(q.root, "rebase", "-q", "main")
    q.rec.update(start_head=vetoed)
    q.reports.clear()  # live, no report yet
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    q.reports.append(q.rep)  # ended (planned) with the rework line still open: held, no loop
    q.events.clear()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert f"rework ended without marking q={qid} answered" in capsys.readouterr().err
    plan = q.root / Q_PLAN
    plan.write_text(plan.read_text().replace(" rework: owner veto", " rework (answered 2026-12-09): owner veto"))
    _qgit(q.root, "commit", "-qam", "rework done")
    q.events.clear()
    assert q.d._chain(q.root) == 0
    assert [e[:2] for e in q.events] == [("stop",), ("queue", "execute"), ("drain",)]  # plan.planned again


def test_owner_veto_pushed_execute_rework_holds_without_a_tracking_ref(q_case, tmp_path, capsys):
    """Review R3 A1: an `execute` rework session that reports `pushed` with its rework line
    open is held — a missing `refs/remotes/origin/<branch>` (a single-branch clone, a push
    by URL) never lets it fall through to `execute.pushed` and on to review."""
    q = q_case
    q.oq._dispatch()._write_record(q.root, "7-feature", {"branch": "7-feature", "phase": "execute", "issue": 7})
    q.rec["phase"] = "execute"
    qid, _asked, vetoed = _q_ask_and_veto(q)
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    subprocess.run(["git", "remote", "remove", "origin"], cwd=q.root, capture_output=True)
    _qgit(q.root, "remote", "add", "origin", str(bare))
    _qgit(q.root, "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
    _qgit(q.root, "push", "-q", "origin", "main")
    q.rec.update(start_head=vetoed)
    (q.root / "code.py").write_text("x = 1\n")
    _qgit(q.root, "add", "-A")
    _qgit(q.root, "commit", "-qm", "rework code")
    _qgit(q.root, "push", "-q", "origin", "7-feature")
    assert subprocess.run(["git", "rev-parse", "-q", "--verify", "refs/remotes/origin/7-feature"],
                          cwd=q.root, capture_output=True).returncode != 0  # no tracking ref
    q.rep["state"] = "pushed"
    capsys.readouterr()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert f"rework ended without marking q={qid} answered" in capsys.readouterr().err
    q.oq._dispatch()._write_record(q.root, "7-feature", q.rec)
    [item] = [i for i in q.d.controller_view(q.root)["items"] if i.get("branch") == "7-feature"]
    assert item["row"] == "owner-veto.return", item


def test_owner_veto_live_session_or_refused_stop_holds(q_case, capsys):
    q = q_case
    _qid, asked, _vetoed = _q_ask_and_veto(q)
    q.rec["start_head"] = asked
    q.reports.clear()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert "the session still runs" in capsys.readouterr().err
    q.reports.append(q.rep)
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 1
    assert q.d._chain(q.root) == 0 and q.events[-2:] == [("stop",), ("drain",)]


def test_owner_veto_without_a_record_queues_once(q_case, monkeypatch):
    q = q_case
    d = q.oq._dispatch()
    assert q.oq.ask(q.root, Q_PLAN, Q_BLOCK.encode(), now=q.now) == 0  # asked in the plan phase
    qid = _qgit(q.root, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    (d._records_dir(q.root) / d._record_filename("7-feature")).unlink()  # the session is gone
    d._remember_issue(q.root, 7, "7-feature")
    queued = []
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: queued.append((kw["phase"], kw["issue"], kw["brief"])))
    assert q.oq.veto(q.root, qid, b"no", now=q.now) == 0
    assert len(queued) == 1 and queued[0][:2] == ("plan", 7) and f"q={qid}" in queued[0][2]
    monkeypatch.setattr(d, "queue_load", lambda *_a, **_kw: [{"branch": "7-feature", "phase": "plan"}])
    assert q.oq.veto(q.root, qid, b"no", now=q.now) == 0  # recorded already: nothing queued twice
    assert len(queued) == 1


def test_owner_veto_flags_off_a_tagged_start_does_not_suppress_the_return(q_case, monkeypatch):
    """Flags off is the base: only a top-level queued row for the branch defers the veto's
    return; a tagged start (an intent) for the same branch does not."""
    q = q_case
    d = q.oq._dispatch()
    assert q.oq.ask(q.root, Q_PLAN, Q_BLOCK.encode(), now=q.now) == 0
    qid = _qgit(q.root, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    (d._records_dir(q.root) / d._record_filename("7-feature")).unlink()
    d._remember_issue(q.root, 7, "7-feature")
    queued = []
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: queued.append((kw["phase"], kw["issue"])))
    intent = {"intent": {"start": {"issue": 7, "phase": "execute", "warm": False, "plan_review": False,
                                   "branch": "7-feature"}, "state": "pending"}}
    monkeypatch.setattr(d, "queue_load", lambda *_a, **_kw: [intent])
    assert q.oq.veto(q.root, qid, b"no", now=q.now) == 0
    assert queued == [("plan", 7)]


def test_owner_veto_spec_kit_returns(q_case):
    q = q_case
    spec_plan = "specs/7-feature/plan.md"
    (q.root / "specs/7-feature").mkdir(parents=True)
    (q.root / spec_plan).write_text(Q_PLAN_TEXT)
    _qgit(q.root, "add", "-A")
    _qgit(q.root, "commit", "-qm", "spec")
    assert q.oq.ask(q.root, spec_plan, Q_BLOCK.encode(), now=q.now) == 0
    asked = _qgit(q.root, "rev-parse", "HEAD")
    qid = _qgit(q.root, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    assert q.oq.veto(q.root, qid, b"no", now=q.now) == 0
    q.rec["start_head"] = asked
    assert q.d._chain(q.root) == 0
    assert [e[:2] for e in q.events] == [("stop",), ("queue", "plan"), ("drain",)]


def test_owner_veto_git_error_is_unknown_in_chain_and_view(q_case, monkeypatch, capsys):
    q = q_case
    _q_ask_and_veto(q)
    real = q.d._git
    monkeypatch.setattr(q.d, "_git", lambda r, *a: subprocess.CompletedProcess(a, 128, "", "fatal: broken")
                        if a[:3] == ("rev-parse", "--verify", "--quiet") else real(r, *a))
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert "unknown: git cannot read HEAD" in capsys.readouterr().err
    q.oq._dispatch()._write_record(q.root, "7-feature", q.rec)
    [item] = [i for i in q.d.controller_view(q.root)["items"] if i.get("branch") == "7-feature"]
    assert item["row"] == "unknown" and item["reason"] == "unknown" and "git cannot read HEAD" in item["why"]


def test_owner_veto_view_names_the_row_and_its_reason(q_case):
    q = q_case
    _qid, asked, _vetoed = _q_ask_and_veto(q)
    q.rec["start_head"] = asked
    q.oq._dispatch()._write_record(q.root, "7-feature", q.rec)
    [item] = [i for i in q.d.controller_view(q.root)["items"] if i.get("branch") == "7-feature"]
    assert item["row"] == "owner-veto.return" and item["reason"] == "owner-veto"
    assert q.events == []  # the view has no effects


@pytest.mark.parametrize("case", ["live-before-veto", "rework-ended-open", "rework-gone-no-report"])
def test_owner_veto_view_says_the_steward_holds_as_the_chain_does(q_case, monkeypatch, capsys, case):
    """Audit problem 2: where the controller holds a vetoed branch for the steward, `state`
    and the tower's controller section say so — actor `steward`, reason `owner-veto`, the
    chain's own sentence — never `controller: awaiting worktree_clean` or `no-report (worker)`."""
    q = q_case
    qid, asked, vetoed = _q_ask_and_veto(q)
    live = case == "live-before-veto"
    q.rec.update(start_head=asked if live else vetoed, state="live" if live else "gone")
    if case != "rework-ended-open":
        q.reports.clear()  # no report yet
    monkeypatch.setattr(q.d, "_same_process", lambda _rec: live)
    capsys.readouterr()
    assert q.d._chain(q.root, dry_run=True) == 0
    said = capsys.readouterr().err.strip()
    assert said.startswith("dispatch: 7-feature — ") and q.events == []
    stored = {k: v for k, v in q.rec.items() if k != "state"}  # the file holds no liveness
    q.oq._dispatch()._write_record(q.root, "7-feature", stored)
    [item] = [i for i in q.d.controller_view(q.root)["items"] if i.get("branch") == "7-feature"]
    assert item["row"] == "owner-veto.return", item
    assert item["actor"] == "steward" and item["reason"] == "owner-veto" and item["status"] == "hold", item
    assert item["why"] == said.removeprefix("dispatch: 7-feature — "), item
    assert ("the session still runs" if live else f"rework ended without marking q={qid}") in item["why"]
    assert q.d.main(["--root", str(q.root), "state"]) == 0
    assert f"7-feature — owner-veto.return (steward): {item['why']}" in capsys.readouterr().out
    assert q.events == []  # the view has no effects


def test_report_by_steward_never_touches_the_veto_row(q_case, capsys):
    """Review F5: `report.py --by` gates only the conversion of an owner question — a
    `--by steward` report on a rework session that ended with its line open still holds
    with the veto row's own sentence, and a pre-veto session is still returned."""
    q = q_case
    qid, asked, vetoed = _q_ask_and_veto(q)
    q.rec.update(start_head=vetoed)
    q.rep.update(state="blocked", by="steward", branch="main", phase="")
    capsys.readouterr()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert f"rework ended without marking q={qid} answered" in capsys.readouterr().err
    q.rec.update(start_head=asked)
    assert q.d._chain(q.root) == 0
    assert [e[:2] for e in q.events[1:]] == [("stop",), ("queue", "plan"), ("drain",)]


def _worker_blocked(q):
    """A `blocked` as the dispatched worker writes it: from its own checkout (`branch`) with
    the phase dispatch exported (`PROCESS_PHASE`)."""
    q.rep.update(state="blocked", branch=q.rec["branch"], phase=q.rec["phase"])


@pytest.mark.parametrize("who", ["steward-from-main", "steward-flag", "legacy", "other-phase"])
def test_owner_proceed_never_overrides_a_steward_hold(q_case, capsys, who):
    """Audit problem 5: the steward can always stop the controller. A `blocked` that is not
    positively the session's own worker's — written from another checkout (the steward's
    `report.py blocked --worker <b>`), marked `--by steward`, a legacy line without its
    checkout, or another phase's — never converts the owner question: today's route holds."""
    q = q_case
    _q_blocked(q)
    for key in ("branch", "phase"):
        q.rep.pop(key)
    q.rep.update({"steward-from-main": {"branch": "main", "phase": ""},
                  "steward-flag": {"branch": "7-feature", "phase": "execute", "by": "steward"},
                  "legacy": {},
                  "other-phase": {"branch": "7-feature", "phase": "plan"}}[who])
    head = _qgit(q.root, "rev-parse", "HEAD")
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert _qgit(q.root, "rev-parse", "HEAD") == head  # nothing converted
    assert q.oq.proceed_fact(q.root, q.rec, q.rep, q.d) is False
    q.oq._dispatch()._write_record(q.root, "7-feature", q.rec)
    [item] = [i for i in q.d.controller_view(q.root)["items"] if i.get("branch") == "7-feature"]
    assert item["row"] == "default" and item["actor"] == "steward", item
    _worker_blocked(q)  # the worker's own word converts, as before
    q.rep.pop("by", None)
    assert q.oq.proceed_fact(q.root, q.rec, q.rep, q.d) is True


def _q_blocked(q, block=Q_BLOCK, plan=Q_PLAN):
    path = q.root / plan
    path.write_text(path.read_text() + block)
    _qgit(q.root, "add", "-A")
    _qgit(q.root, "commit", "-qm", "worker: a question for the owner")
    q.rec.update(phase="execute", start_head=_qgit(q.root, "rev-parse", "HEAD~1"))
    _worker_blocked(q)


def test_owner_proceed_fallback(q_case):
    q = q_case
    _q_blocked(q)
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 1  # refused: converted, not queued
    assert q.d._chain(q.root) == 0
    assert q.events == [("stop",), ("drain",)]
    assert _qgit(q.root, "log", "-1", "--format=%s").startswith("decision: controller-proceeded q=")
    text = (q.root / Q_PLAN).read_text()
    assert "owner (resolved → proceeded-on-recommendation): Which list order" in text
    assert "proceeded-on-recommendation (veto until " in text and ", phase execute): option A (newest first)" in text
    assert not q.oq._review.open_questions(text)
    converted = _qgit(q.root, "rev-parse", "HEAD")
    q.events.clear()
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 0  # retried without converting again
    assert q.d._chain(q.root) == 0
    [stop, (kind, phase, brief), drain] = q.events
    assert kind == "queue" and phase == "execute" and "proceeded on recommendation A" in brief
    assert _qgit(q.root, "rev-parse", "HEAD") == converted
    q.rec["start_head"] = converted  # the resumed session: nothing to do
    q.events.clear()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]


def test_owner_proceed_reads_the_policy_from_root_not_the_branch(q_case, tmp_path):
    """Review R3 A2: the project's `owner_veto_words` and `owner_veto_hours` on root rule; a
    stale or edited policy in the branch worktree never converts a question they forbid."""
    q = q_case
    local = "docs/process/model-policy.local.json"
    _qgit(q.root, "checkout", "-q", "main")
    wt = tmp_path / "wt"
    _qgit(q.root, "worktree", "add", "-q", str(wt), "7-feature")
    q.rec["worktree"] = str(wt)
    (q.root / local).write_text('{"owner_veto_words": ["overview"], "owner_veto_hours": 168}\n')
    (wt / local).write_text('{"owner_veto_words": [], "owner_veto_hours": 24}\n')
    _qgit(wt, "add", "-f", local)
    _qgit(wt, "commit", "-qm", "the branch edits its policy copy")
    path = wt / Q_PLAN
    path.write_text(path.read_text() + Q_BLOCK)
    _qgit(wt, "add", Q_PLAN)
    _qgit(wt, "commit", "-qm", "worker: a question for the owner")
    q.rec.update(phase="execute", start_head=_qgit(wt, "rev-parse", "HEAD~1"))
    _worker_blocked(q)
    head = _qgit(wt, "rev-parse", "HEAD")
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]  # the owner's word: not converted
    assert _qgit(wt, "rev-parse", "HEAD") == head
    (q.root / local).write_text('{"owner_veto_hours": 168}\n')  # the root's hours, not the branch's
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 1
    assert q.d._chain(q.root) == 0
    assert "(veto until 2026-12-" in (wt / Q_PLAN).read_text()
    stamp = (wt / Q_PLAN).read_text().split("(veto until ", 1)[1].split(",", 1)[0]
    import datetime as dt
    until = dt.datetime.strptime(stamp, q.oq.STAMP).replace(tzinfo=dt.timezone.utc)
    assert until - dt.datetime.now(dt.timezone.utc) > dt.timedelta(hours=100)


@pytest.mark.parametrize("case", ["two", "irreversible", "worker", "none", "old-ask", "Owner", "styled",
                                  "star", "plus", "no-bullet", "indented", "two-spaces", "owner-space"])
def test_owner_proceed_fallback_leaves_other_blocks_to_the_steward(q_case, case):
    q = q_case
    form = "- DECISION NEEDED 2026-12-09 owner:"
    block = {
        # review R1 F3/A2 (L-Q12): another spelling of the owner form is never converted
        "Owner": Q_BLOCK.replace("2026-12-09 owner:", "2026-12-09 Owner:"),
        "styled": Q_BLOCK.replace("- DECISION NEEDED", "- **DECISION NEEDED**"),
        # review R4 F2: only `- DECISION NEEDED <date> owner:` at column 0, single spaces
        "star": Q_BLOCK.replace(form, "* DECISION NEEDED 2026-12-09 owner:"),
        "plus": Q_BLOCK.replace(form, "+ DECISION NEEDED 2026-12-09 owner:"),
        "no-bullet": Q_BLOCK.replace(form, "DECISION NEEDED 2026-12-09 owner:"),
        "indented": Q_BLOCK.replace(form, "  " + form),
        "two-spaces": Q_BLOCK.replace(form, "- DECISION NEEDED  2026-12-09 owner:"),
        "owner-space": Q_BLOCK.replace(form, "- DECISION NEEDED 2026-12-09 owner :"),
        "two": Q_BLOCK + Q_BLOCK.replace("Which list order", "Which colour"),
        "irreversible": Q_BLOCK.replace("one line of code", "one line; then deploy"),
        "worker": Q_BLOCK.replace("2026-12-09 owner:", "2026-12-09 api:"),
        "none": "- DECISION 2026-12-09 dev-process: nothing open.\n",
        "old-ask": "",
    }[case]
    if case == "old-ask":
        q.rec["phase"] = "execute"
        assert q.oq.ask(q.root, Q_PLAN, Q_BLOCK.encode(), now=q.now) == 0
        q.rec["start_head"] = _qgit(q.root, "rev-parse", "HEAD~1")
        _worker_blocked(q)
    else:
        _q_blocked(q, block)
    head = _qgit(q.root, "rev-parse", "HEAD")
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert _qgit(q.root, "rev-parse", "HEAD") == head


def test_owner_proceed_fallback_after_a_blank_line(q_case):
    """The question's own line is found when a blank line stands above it."""
    q = q_case
    _q_blocked(q, "\n" + Q_BLOCK)
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 1
    assert q.d._chain(q.root) == 0
    assert _qgit(q.root, "log", "-1", "--format=%s").startswith("decision: controller-proceeded q=")


def test_owner_proceed_converts_an_asked_question_and_the_owner_still_vetoes(q_case):
    """Review R1 F2/A1: an `ask`ed question that waited (`— q=<id>`) is converted under its
    id; the owner's veto and answer still reach it."""
    q = q_case
    q.oq._dispatch()._write_record(q.root, "7-feature", {"branch": "7-feature", "phase": "execute", "issue": 7})
    (q.root / "scratch.key").write_text("tmp\n")  # an untracked protected file: the ask waits
    assert q.oq.ask(q.root, Q_PLAN, Q_BLOCK.encode(), now=q.now) == 3
    (q.root / "scratch.key").unlink()
    qid = _qgit(q.root, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    q.rec.update(phase="execute", start_head=_qgit(q.root, "rev-parse", "HEAD~1"))
    _worker_blocked(q)
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 1
    assert q.d._chain(q.root) == 0
    assert _qgit(q.root, "log", "-1", "--format=%s") == f"decision: controller-proceeded q={qid}"
    assert q.oq.veto(q.root, qid, b"by name, please", now=q.now) == 0
    roles = q.oq.find(q.oq.q_lines((q.root / Q_PLAN).read_text()), qid)
    assert roles["owner"].action == "veto" and roles["rework"].open


def test_owner_proceed_fallback_spec_kit(q_case):
    q = q_case
    spec_plan = "specs/7-feature/plan.md"
    (q.root / "specs/7-feature").mkdir(parents=True)
    (q.root / spec_plan).write_text(Q_PLAN_TEXT)
    _qgit(q.root, "add", "-A")
    _qgit(q.root, "commit", "-qm", "spec")
    _q_blocked(q, plan=spec_plan)
    assert q.d._chain(q.root) == 0
    assert [e[:2] for e in q.events] == [("stop",), ("queue", "execute"), ("drain",)]


def test_owner_veto_returns_a_session_started_on_the_integration_branch(q_case):
    """Review R1 F1: a fresh plan session starts at main's tip (0 commits ahead) — its own
    plans there are none, not unknown, so the vetoed session returns."""
    q = q_case
    _qid, _asked, _vetoed = _q_ask_and_veto(q)
    q.rec["start_head"] = _qgit(q.root, "rev-parse", "main")
    assert q.d._chain(q.root) == 0
    assert [e[:2] for e in q.events] == [("stop",), ("queue", "plan"), ("drain",)]


def test_owner_proceed_fresh_branch_on_main_with_an_archived_question_is_default(q_case, capsys):
    """Review R1 F1: a blocked session at main's tip, where main archives an answered owner
    question, keeps today's route (default), never `unknown`."""
    q = q_case
    _qgit(q.root, "checkout", "-q", "main")
    archive = q.root / ".process-work/plans/archive"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / "2026-01-01-old.md").write_text(
        "# Old\n\n## Decisions\n\n- DECISION NEEDED 2026-01-01 owner (answered 2026-01-02): which?\n")
    _qgit(q.root, "add", "-A")
    _qgit(q.root, "commit", "-qm", "archive")
    _qgit(q.root, "checkout", "-q", "-B", "7-feature", "main")
    q.rec.update(phase="plan", start_head=_qgit(q.root, "rev-parse", "HEAD"))
    _worker_blocked(q)
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert "unknown" not in capsys.readouterr().err


@pytest.mark.parametrize("edit", ["Rework", "trailing", "malformed"])
def test_owner_veto_prefilter_misses_no_q_line(q_case, capsys, edit):
    """Review R1 F5/A4: every line `q_lines` reads reaches it — a rework line in another
    spelling (or with trailing whitespace, review R2) still returns the work, a malformed Q
    line is unknown (never "no veto")."""
    q = q_case
    qid, asked, _vetoed = _q_ask_and_veto(q)
    plan = q.root / Q_PLAN
    text = plan.read_text()
    if edit == "Rework":
        text = text.replace(" rework: owner veto", " Rework: owner veto")
    elif edit == "trailing":
        text = text.replace(f"the line above — q={qid}\n", f"the line above — q={qid}  \n")
    else:
        text = text.replace(" rework: owner veto — redo the", " rework: owner-veto — redo the")
    plan.write_text(text)
    _qgit(q.root, "commit", "-qam", "edited")
    q.rec["start_head"] = asked
    assert q.d._chain(q.root) == 0
    if edit != "malformed":
        assert [e[:2] for e in q.events] == [("stop",), ("queue", "plan"), ("drain",)]
    else:
        assert q.events == [("drain",)] and "unknown: a malformed Q line" in capsys.readouterr().err


def test_owner_proceed_without_a_decisions_section_is_unknown(q_case, capsys):
    """Review R2 F4: a reversible owner question in a plan without `## Decisions` can never
    be converted — unknown (the controller holds), never a conversion retried every tick."""
    q = q_case
    plan = q.root / Q_PLAN
    plan.write_text(plan.read_text().replace("## Decisions", "## Notes"))
    _q_blocked(q)
    head = _qgit(q.root, "rev-parse", "HEAD")
    assert "## Decisions" not in plan.read_text()
    assert q.d._chain(q.root) == 0 and q.events == [("drain",)]
    assert _qgit(q.root, "rev-parse", "HEAD") == head
    assert "no `## Decisions` section" in capsys.readouterr().err


def test_owner_proceed_malformed_start_head_after_a_conversion_is_unknown(q_case):
    """Review R2 F3: at a `controller-proceeded` commit a malformed `start_head` is unknown,
    as in `veto_state` — never a resume."""
    q = q_case
    _q_blocked(q)
    q.d.stop = lambda *_a, **_kw: q.events.append(("stop",)) or 1
    assert q.d._chain(q.root) == 0
    assert _qgit(q.root, "log", "-1", "--format=%s").startswith("decision: controller-proceeded q=")
    q.rec["start_head"] = "nonsense"
    got = q.oq.proceed_state(q.root, q.rec, q.rep, q.d)
    assert isinstance(got, str) and "start_head" in got


@pytest.mark.parametrize("rec_phase, plan_review, decided", [
    ("plan", False, "execute"), ("brainstorm", False, "execute"), ("brainstorm", False, "plan"),
    ("review", True, "execute")])
def test_owner_veto_never_moves_a_session_forward(q_case, rec_phase, plan_review, decided):
    """Review R1 A5: a veto of a later phase never advances an earlier session past its own
    row — the plan's review and gates run first; the next session of the vetoed phase starts
    with the rework line open and is the rework session."""
    q = q_case
    q.oq._dispatch()._write_record(q.root, "7-feature", {"branch": "7-feature", "phase": decided, "issue": 7})
    _qid, _asked, vetoed = _q_ask_and_veto(q)
    q.rec.update(phase=rec_phase, plan_review=plan_review, start_head=vetoed)
    q.rep["state"] = "review-pass" if rec_phase == "review" else "planned"
    q.oq._dispatch()._write_record(q.root, "7-feature", q.rec)
    [item] = [i for i in q.d.controller_view(q.root)["items"] if i.get("branch") == "7-feature"]
    assert item["row"] not in ("owner-veto.return", "unknown"), item


@pytest.mark.parametrize("rec", [{"phase": "plan"}, {"phase": "brainstorm"},
                                 {"phase": "review", "plan_review": True}, {"phase": "execute"}])
def test_a_named_effect_never_skips_the_plan_gates(q_case, capsys, rec):
    """Review R1 A5, the tail's own guard: an effect that would carry a plan to execute
    past its review and gates holds instead."""
    q = q_case
    record = {"branch": "7-feature", **rec}
    row = next(r for r in q.d.CHAIN_ROWS if r.name == "owner-veto.return")
    ctx = q.d.ChainContext(q.root, record, None, 7, q.root, False, row=row)
    state = q.d.ChainProgress(row, ctx, q.d.Advance(phase="execute", effect="owner_veto_return"))
    passed = q.d._chain_fork_point(state)
    if rec["phase"] == "execute":
        assert passed is state
    else:
        assert passed is None and "would skip the plan gates" in capsys.readouterr().err


def test_own_plan_texts_unknown_for_a_missing_commit(q_case):
    """An unreadable `start_head` (gone from history) is unknown, never "no plans"."""
    q = q_case
    assert q.oq.own_plan_texts(q.root, "main", "7-feature", q.d) == []
    assert q.oq.own_plan_texts(q.root, "0" * 40, "7-feature", q.d) is None


# --- v2.129 Q: the worker's own question for the owner (T9, L-Q9) ---------------------

_ASK = "a question for the owner goes through `owner_questions.py ask`"


@pytest.mark.parametrize("phase", ["brainstorm", "plan", "execute"])
def test_the_ask_sentence_is_in_the_planning_and_build_prompts(render, tmp_path, phase):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    text = " ".join(mod.prompt_for(phase, 7, 2, "7-work", "m").split())
    assert _ASK in text
    assert "proceeds on your recommendation only when it is reversible" in text
    assert "never decided by yourself (mandatory rule 4)" in text  # the old assertion stays


@pytest.mark.parametrize("phase, kw", [("execute", {"quick": True}), ("review", {}),
                                       ("review", {"plan_review": True})])
def test_the_ask_sentence_is_absent_in_quick_and_review_prompts(render, tmp_path, phase, kw):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    text = " ".join(mod.prompt_for(phase, 7, 2, "7-work", "m", **kw).split())
    assert _ASK not in text and "owner_questions.py" not in text


def test_ask_is_granted_in_three_phases_and_veto_answer_never(render, tmp_path):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    for key, scripts in mod._PHASE_SCRIPTS.items():
        named = [s for s in scripts if s.startswith("owner_questions.py")]
        assert named == (["owner_questions.py ask"] if key in ("brainstorm", "plan", "execute") else []), key
    wt = tmp_path / "wt"
    wt.mkdir()
    for key in mod.GRANT_KEYS:
        grants = mod.agy_grants(wt, "7-w", key)
        oq = [g for g in grants if "owner_questions.py" in g]
        assert all(g.endswith("owner_questions.py ask)") for g in oq), (key, oq)
        assert not any(w in g for g in grants for w in ("owner_questions.py veto", "owner_questions.py answer"))


def test_confirm_in_no_worker_grant(render, tmp_path):
    mod = _load_dispatch(render(tmp_path, {"project_name": "d", "modules": {}}))
    wt = tmp_path / "wt"
    wt.mkdir()
    for key in mod.GRANT_KEYS:
        assert all("owner_questions.py confirm" not in grant for grant in mod.agy_grants(wt, "7-w", key))
    assert all("owner_questions.py confirm" not in scripts for scripts in mod._PHASE_SCRIPTS.values())


@pytest.mark.parametrize("event", ["landed", "moved", "origin-moved", "origin-untracked",
                                   "origin-absent", "origin-absent-local-moved", "origin-unreadable",
                                   "failed", "deleted", "custom"])
def test_wip_fetches_missing_tracking_ref_and_counts_unknown_or_moved(render, tmp_path, event):
    out = _wip_repo(render, tmp_path, **TRACKS)
    _git(out, "checkout", "-qb", "7-work")
    _git(out, "commit", "-qm", "Implement", "--allow-empty")
    report = subprocess.run([sys.executable, str(out / "scripts/process/report.py"),
                             "pushed", "--force", "--issue", "7"],
                            cwd=out, env={**os.environ, "PROCESS_TRACK": "A"},
                            capture_output=True, text=True)
    assert report.returncode == 0, report.stderr
    _git(out, "checkout", "main")
    _git(out, "merge", "--no-ff", "7-work")
    bare = tmp_path / "origin.git"
    _git(out, "init", "--bare", str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "origin", "main")
    _git(out, "push", "origin", "7-work")
    if event in ("origin-moved", "origin-untracked"):
        other = tmp_path / "other"
        _git(out, "clone", "--branch", "7-work", str(bare), str(other))
        _git(other, "-c", "user.name=Worker", "-c", "user.email=worker@example.com",
             "commit", "-qm", "More work with no new report", "--allow-empty")
        _git(other, "push", "origin", "7-work")
        assert _qgit(out, "rev-parse", "refs/remotes/origin/7-work") != _qgit(other, "rev-parse", "HEAD")
    if event == "origin-untracked":
        _git(out, "branch", "-D", "7-work")
        _git(out, "update-ref", "-d", "refs/remotes/origin/7-work")
    if event in ("origin-absent", "origin-absent-local-moved", "origin-unreadable"):
        _git(out, "push", "origin", "--delete", "7-work")
    if event in ("moved", "origin-absent-local-moved"):
        _git(out, "checkout", "7-work")
        _git(out, "commit", "-qm", "Moved since boarding", "--allow-empty")
        _git(out, "checkout", "main")
    if event in ("failed", "origin-unreadable"):
        if event == "failed":
            _git(bare, "update-ref", "refs/heads/main", _qgit(out, "rev-parse", "7-work^"))
        _git(out, "remote", "set-url", "origin", str(tmp_path / "offline.git"))
    elif event == "custom":
        _git(bare, "branch", "-m", "main", "integration")
        _git(bare, "symbolic-ref", "HEAD", "refs/heads/integration")
    elif event == "deleted":
        _git(bare, "update-ref", "-d", "refs/heads/main")
    else:
        _git(out, "update-ref", "-d", "refs/remotes/origin/main")
    args = ("start", "--issue", "8", "--phase", "plan", "--branch", "8-work", "--track", "A")
    if event == "landed":
        try:
            result = _dispatch(out, *args)
            assert result.returncode == 0 and "#7 7-work landed" in result.stdout, result.stderr
            assert _qgit(out, "rev-parse", "refs/remotes/origin/main") == _qgit(out, "rev-parse", "main")
        finally:
            _stop_all(out, "8-work")
    elif event == "origin-absent":
        result = _dispatch(out, *args, "--dry-run")
        assert result.returncode == 0 and "#7 7-work landed" in result.stdout, result.stderr
    else:
        result = _dispatch(out, *args, "--dry-run")
        assert result.returncode == 3 and "at its limit 1" in result.stderr, result.stderr
        if event == "failed":
            assert "refresh failed" in result.stderr
        if event == "origin-unreadable":
            assert "refresh failed" in result.stderr and "git ls-remote" in result.stderr
        if event in ("deleted", "custom"):
            assert "no integration ref" in result.stderr


@pytest.fixture
def answered_session(render_git, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    out = render_git(tmp_path / "repo", {"project_name": "q", "modules": {}})
    _fake_command(out, "exit 0\n")
    d = _load_dispatch(out)
    oq = d._owner_questions()
    (out / Q_PLAN).parent.mkdir(parents=True, exist_ok=True)
    _git(out, "checkout", "-qb", "7-feature")
    base = _qgit(out, "rev-parse", "HEAD")
    (out / Q_PLAN).write_text(Q_PLAN_TEXT)
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "plan")
    now = datetime.now(timezone.utc)
    assert oq.ask(out, Q_PLAN, Q_BLOCK.replace("reversible: yes", "reversible: no").encode(), now=now) == 3
    qid = _qgit(out, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    result = subprocess.run([sys.executable, str(out / "scripts/process/report.py"),
                             "blocked", "--class", "decision", "--issue", "7", "--note", "Owner choice"],
                            cwd=out, env={**os.environ, "PROCESS_PHASE": "plan"},
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    [rep] = d._report.read_reports(out)
    stamp = datetime.fromtimestamp(rep["epoch"], timezone.utc).isoformat()
    result = subprocess.run([sys.executable, str(out / "scripts/process/owner_questions.py"), "answer",
                             qid, "--option", "B", "--text", "Use the names"],
                            cwd=out, env={**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp},
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert int(_qgit(out, "log", "-1", "--format=%ct")) == rep["epoch"]
    _git(out, "init", "--bare", str(tmp_path / "bare"))
    _git(out, "remote", "add", "origin", str(tmp_path / "bare"))
    _git(out, "push", "origin", "main")
    rec = {"branch": "7-feature", "phase": "plan", "issue": 7, "tier": 1,
           "worktree": str(out), "started": rep["epoch"] - 60, "start_head": base}
    d._write_record(out, rec["branch"], rec)

    def never_stop(*_args, **_kwargs):
        pytest.fail("answer resume must not stop")

    monkeypatch.setattr(d, "stop", never_stop)
    return SimpleNamespace(d=d, oq=oq, root=out, rec=rec, rep=rep, qid=qid,
                           answer=_qgit(out, "rev-parse", "HEAD"))


@pytest.mark.parametrize("intervention", ["none", "enqueue", "drain", "queue", "intent", "live", "unknown"])
def test_owner_answer_queues_and_rechecks_before_launch(answered_session, monkeypatch, capsys, intervention):
    q = answered_session
    d, out = q.d, q.root
    drain = d.drain
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    launched = []

    def start(root, **kwargs):
        launched.append(kwargs)
        d._write_record(root, q.rec["branch"], {**q.rec, "start_head": q.answer})
        return 0

    def idle():
        d._report._append_report(d._report.reports_path(out),
                                {**q.rep, "state": "idle", "note": "Stop in the same second"})

    monkeypatch.setattr(d, "start", start)
    if intervention == "enqueue":
        queue_add = d.queue_add

        def intervening_add(*args, **kwargs):
            idle()
            return queue_add(*args, **kwargs)

        monkeypatch.setattr(d, "queue_add", intervening_add)
    if intervention == "queue":
        d.queue_add(out, issue=8, phase="plan", tier=1, branch="7-feature")
    if intervention == "intent":
        assert _dispatch(out, "start", "--issue", "7", "--phase", "plan", "--enqueue").returncode == 0
    if intervention == "live":
        monkeypatch.setattr(d, "_same_process", lambda _rec: True)
        item = d.controller_view(out)["items"][0]
        assert item["row"] == "owner-answer.blocked" and "session still runs" in item["why"]
    if intervention == "unknown":
        git = d._git

        def unreadable(root, *args):
            if args[:2] == ("rev-list", "--parents"):
                return subprocess.CompletedProcess(args, 128, "", "history failed")
            return git(root, *args)

        monkeypatch.setattr(d, "_git", unreadable)
        item = d.controller_view(out)["items"][0]
        assert item["row"] == "unknown" and "owner answer" in item["why"]

    with d._ChainLock(out):
        assert d._chain(out) == 0
    entries = d.queue_load(out)
    if intervention not in ("none", "drain"):
        assert not any("resume" in entry for entry in entries)
        assert not launched
        return
    [entry] = entries
    assert entry["phase"] == "plan" and entry["resume"]["answer"] == q.answer
    assert f"q={q.qid}: option B (by name)" in entry["brief"]
    if intervention == "drain":
        idle()
    assert drain(out) == 0 and d.queue_load(out) == []
    if intervention == "drain":
        assert not launched
        assert "owner-answer resume of 7-feature dropped" in capsys.readouterr().err
        assert _events(out)[-1]["outcome"] == "dropped"
    else:
        [launch] = launched
        assert launch["phase"] == "plan" and launch["brief"] == entry["brief"]
        with d._ChainLock(out):
            assert d._chain(out) == 0
        assert d.queue_load(out) == []


def test_owner_answer_armed_goes_through_the_handoff_step(answered_session, monkeypatch):
    """B2 (`autopilot.repair`): the answer's successor is written by the handoff step, bound to
    its ended source (kept: the resume reads it), once over two ticks, and launches once."""
    q = answered_session
    d, out = q.d, q.root
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: {"repair": True})  # the worktree stays clean
    drain = d.drain
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    launched = []

    def start(root, **kwargs):
        launched.append(kwargs)
        d._write_record(root, q.rec["branch"], {**q.rec, "start_head": q.answer})
        return 0

    monkeypatch.setattr(d, "start", start)
    for _ in range(2):
        with d._ChainLock(out):
            assert d._chain(out) == 0
    [entry] = d.queue_load(out)
    assert entry["resume"]["answer"] == q.answer and len(entry["launch_id"]) == 32
    assert entry["source"]["started"] == q.rec["started"] and d._load_record(out, "7-feature")
    assert drain(out) == 0 and d.queue_load(out) == []
    [launch] = launched
    assert launch["_launch_id"] == entry["launch_id"]


def test_owner_answer_armed_with_a_damaged_queue_is_a_visible_hold(answered_session, monkeypatch):
    """B2 R2-12: the armed resume reaches the handoff with a damaged queue. The tick goes on,
    the owner effect becomes a visible handoff hold, the source and the queue bytes stay."""
    q = answered_session
    d, out = q.d, q.root
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: {"repair": True})
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    path = d._queue_path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{not json")
    with d._ChainLock(out):
        assert d._chain(out) == 0
    assert path.read_bytes() == b"{not json"
    assert d._load_record(out, "7-feature") is not None
    assert [h for h in d.open_holds(out) if h["reason"] == "handoff-held"]


def test_owner_answer_attempt_survives_a_report_fetch_failure(answered_session, monkeypatch):
    """B2 R1-5: the armed resume was attempted (a runner may run) when the controller died; the
    next drain cannot fetch the reports. The `attempt` stays and holds — it is never dropped,
    so a later tick cannot enqueue and spawn the same answer again."""
    q = answered_session
    d, out = q.d, q.root
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: {"repair": True})
    drain = d.drain
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    with d._ChainLock(out):
        assert d._chain(out) == 0
    [entry] = d.queue_load(out)
    entry["attempt"] = int(time.time())  # killed after the attempt mark, before the record
    d._queue_save(out, [entry])
    monkeypatch.setattr(d._report, "fetch_reports", lambda *_a, **_k: False)
    monkeypatch.setattr(d, "start", lambda *_a, **_k: pytest.fail("an attempted resume never starts again"))
    assert drain(out) == 0
    assert d.queue_load(out) == [entry]
    assert [h for h in d.open_holds(out) if h["reason"] == "attempting"]
    assert not [h for h in d.open_holds(out) if h["reason"] == "owner-resume-dropped"]


@pytest.mark.parametrize("change", ["qid", "parent", "red", "class-given", "legacy", "non-plain",
                                   "started-on-answer", "remote", "changed-at-judge"])
def test_owner_answer_refuses_a_mismatched_pin_or_session(answered_session, monkeypatch, capsys, change):
    q = answered_session
    out, d = q.root, q.d
    rep = dict(q.rep)
    if change == "qid":
        rep["question"] = "0123456789"
    if change == "parent":
        rep["head"] = q.rec["start_head"]
    if change == "red":
        rep["blocked_class"] = "red"
    if change == "class-given":
        rep["class_given"] = "wait"
    if change == "legacy":
        rep.pop("head")
    if change == "non-plain":
        q.rec["warm"] = True
    if change == "started-on-answer":
        q.rec["start_head"] = q.answer
    if change == "remote":
        q.rec["remote"] = True
    if change == "changed-at-judge":
        fact = q.oq.answer_state
        monkeypatch.setattr(d, "owner_answered_question", lambda *_args: False)
        # Selection still sees the concrete state. The independent judge does not.
        assert isinstance(fact(out, q.rec, rep, d._this()), q.oq.AnswerState)
    d._report.reports_path(out).write_text(json.dumps(rep) + "\n")
    d._write_record(out, q.rec["branch"], q.rec)
    state = d.controller_view(out)["items"][0]
    assert state["row"] == {"remote": "remote", "changed-at-judge": "owner-answer.blocked"}.get(change, "default")
    with d._ChainLock(out):
        assert d._chain(out) == 0
    assert d.queue_load(out) == []
    if change == "changed-at-judge":
        assert "owner answer changed under the tick" in capsys.readouterr().err


def test_owner_answer_drops_when_origin_would_fast_forward_the_answer(answered_session, monkeypatch, capsys):
    q = answered_session
    out, d = q.root, q.d
    drain = d.drain
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    with d._ChainLock(out):
        assert d._chain(out) == 0
    [entry] = d.queue_load(out)
    assert entry["resume"]["answer"] == q.answer

    tree = _qgit(out, "rev-parse", "HEAD^{tree}")
    next_head = _qgit(out, "commit-tree", tree, "-p", q.answer, "-m", "New work on another host")
    _git(out, "push", "origin", f"{next_head}:refs/heads/7-feature")

    def unexpected(*_args, **_kwargs):
        pytest.fail("the superseded answer launched a session")

    # Retain the real start and its synchronization. Intercept the actual worker spawn.
    monkeypatch.setattr(d, "_write_record", unexpected)
    assert drain(out) == 0
    assert _qgit(out, "rev-parse", "HEAD") == q.answer
    assert d.queue_load(out) == []
    assert "owner-answer resume of 7-feature dropped" in capsys.readouterr().err


@pytest.mark.parametrize("change", ["none", "head", "worktree", "steward"])
def test_owner_answer_checks_the_real_launch_after_the_drain_recheck(
        answered_session, monkeypatch, capsys, change):
    q = answered_session
    out, d = q.root, q.d
    wt = out.with_name("waiting worktree")
    _git(out, "checkout", "main")
    _git(out, "worktree", "add", str(wt), "7-feature")
    q.rec["worktree"] = str(wt)
    d._write_record(out, q.rec["branch"], q.rec)
    _fake_command(out, "exit 0\n")
    check = d._answer_launch_problem

    def intervene_after_check(root, entry):
        assert check(root, entry) is None
        if change == "worktree":
            _git(out, "worktree", "move", str(wt), str(wt.with_name("moved worktree")))
        elif change == "steward":
            result = subprocess.run(
                [sys.executable, str(out / "scripts/process/report.py"), "blocked", "--class", "wait",
                 "--by", "steward", "--note", "Firm hold"],
                cwd=wt, env={**os.environ, "PROCESS_PHASE": "plan"}, capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
            # Move the written line past the blocked second without waiting for the clock.
            ledger = d._report.reports_path(out)
            blocked, firm = map(json.loads, ledger.read_text().splitlines())
            firm["epoch"] = blocked["epoch"] + 1
            ledger.write_text(json.dumps(blocked) + "\n" + json.dumps(firm) + "\n")
        return None

    if change == "head":
        phase_base = d.phase_base

        def intervene_at_launch(root, branch):
            base = phase_base(root, branch)
            _git(wt, "commit", "--allow-empty", "-m", "New work after start synchronized")
            return base

        monkeypatch.setattr(d, "phase_base", intervene_at_launch)
    elif change != "none":
        monkeypatch.setattr(d, "_answer_launch_problem", intervene_after_check)
    with d._ChainLock(out):
        assert d._chain(out) == 0
    assert d.queue_load(out) == []
    [record] = d.records(out)
    captured = capsys.readouterr()
    if change == "none":
        assert record["start_head"] == q.answer and record["pid"] > 0
        assert record["worktree"] == str(wt) and record["phase"] == "plan"
        assert "1 started, 0 waiting" in captured.out
    else:
        assert record["start_head"] == q.rec["start_head"] and "pid" not in record
        assert "owner-answer resume of 7-feature dropped" in captured.err
        assert _events(out)[-1]["outcome"] == "dropped"
        assert _events(out)[-1]["reason"] == {
            "head": "the answer checkout changed before launch",
            "worktree": "the waiting worktree or its answer commit changed",
            "steward": "blocked report changed or tied before launch",
        }[change]


def test_owner_answer_waiting_queue_entry_is_announced_once(answered_session, capsys):
    q = answered_session
    out, d = q.root, q.d
    tree = _qgit(out, "rev-parse", "HEAD^{tree}")
    other = _qgit(out, "commit-tree", tree, "-p", q.rec["start_head"], "-m", "Diverged on origin")
    _git(out, "push", "origin", f"{other}:refs/heads/7-feature")

    with d._ChainLock(out):
        assert d._chain(out) == 0
    [entry] = d.queue_load(out)
    assert entry["resume"]["answer"] == q.answer
    first = capsys.readouterr()
    assert "plan queued again" in first.out and "queued #7 plan waits" in first.err

    with d._ChainLock(out):
        assert d._chain(out) == 0
    assert d.queue_load(out) == [entry]
    second = capsys.readouterr()
    assert "plan queued again" not in second.out
    assert "owner answer not queued" not in second.err
    assert "queued #7 plan waits" not in second.err


def test_owner_answer_respects_concurrent_queue_add(answered_session, monkeypatch, capsys):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    q = answered_session
    out, d = q.root, q.d
    qlock, queue_load = d._QueueLock, d.queue_load
    queue_locked, resume_waiting = threading.Event(), threading.Event()
    chain_thread = threading.current_thread()

    class ObservedQueueLock(qlock):
        def __enter__(self):
            if threading.current_thread() is chain_thread:
                resume_waiting.set()
            return super().__enter__()

    def load_with_competitor_held(root, **kwargs):
        if threading.current_thread() is not chain_thread:
            queue_locked.set()
            assert resume_waiting.wait(timeout=20)
        return queue_load(root, **kwargs)

    monkeypatch.setattr(d, "_QueueLock", ObservedQueueLock)
    monkeypatch.setattr(d, "queue_load", load_with_competitor_held)
    monkeypatch.setattr(d, "drain", lambda *_args: 0)
    with ThreadPoolExecutor(max_workers=1) as pool:
        competing = pool.submit(d.queue_add, out, issue=8, phase="plan", tier=1, branch="7-feature")
        assert queue_locked.wait(timeout=20)
        with d._ChainLock(out):
            assert d._chain(out) == 0
        competing.result(timeout=20)
    [entry] = d.queue_load(out)
    assert entry["issue"] == 8 and "resume" not in entry
    assert "conflicting queued work" in capsys.readouterr().err


@pytest.mark.parametrize("case", ["match", "pass-only", "other-head", "other-base", "two",
                                  "dated", "dedated", "full", "uncommitted", "tied-blocks", "plan-phase"])
def test_fix_round_block_report(render_git, tmp_path, monkeypatch, capsys, case):
    """AC-6. Hand over only one exact match, using capacity after track refs."""
    out = render_git(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    prompts = _started_prompts(mod, monkeypatch)
    branch = "42-widget"
    stem = "2026-12-10-42-widget"
    _git(out, "checkout", "-qb", branch)
    base = _git(out, "rev-parse", "main").stdout.strip()
    _commit_file(out, f".process-work/plans/{stem}.md",
                 "# Widget\n\ntier: 2\nissue: #42\n\n## Decisions\n\n- [ ] Fix widget\n", "docs: plan")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    block_work = stem if case in {"dated", "dedated"} else "42"
    verdict = "pass" if case == "pass-only" else "block"
    artifact_head = base if case == "other-head" else head
    artifact_base = head if case == "other-base" else base
    report_work = branch if case == "dedated" else stem if case == "dated" else "#42"
    body = (f"work: {report_work}\nverdict: {verdict}\nround: 1\n"
            f"artifact: base={artifact_base} head={artifact_head}\n\nFix the edge case.\n")
    if case == "plan-phase":
        body = "phase: plan\n" + body
    rel = ".process-work/reviews/lens.md"
    if case != "uncommitted":
        _commit_file(out, rel, body, "docs: record review")
    if case == "two":
        _commit_file(out, ".process-work/reviews/other.md", body, "docs: record second review")
    block = (f"REVIEW work={block_work} tier=2 reviewer=lens model=claude-opus-5 "
             f"independence=bundle,non-implementing verdict=block round=1 base={base} head={head}\n")
    if case == "tied-blocks":
        _commit_file(out, ".process-work/reviews/alias.md", body.replace("work: #42", f"work: {stem}"),
                     "docs: review the same plan under its full stem")
        block += block.replace("work=42 ", f"work={stem} ")
    _commit_file(out, ".process-work/journal/42/review.md", block, "docs: attest block")
    if case == "uncommitted":
        report = out / rel
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(body)
    if case == "full":
        (out / "docs/process/model-policy.local.json").write_text(json.dumps(
            {"track_refs": {"ui": [f"docs/r{i}.md" for i in range(mod.MAX_REFS)]}}))
    rc = mod.start(out, issue=42, phase="execute", tier=2, branch=branch, title=None,
                   dry_run=True, track="ui" if case == "full" else None)
    stderr = capsys.readouterr().err
    assert rc == 0, stderr
    prompt = prompts[-1]
    if case in {"match", "dated", "full"}:
        assert f"Fix round: `{rel}`. Fix blockers first. Fix majors in scope or justify residuals." in prompt
        # v2.133 Q9: no blanket major command against the MAJOR disposition
        assert "blocker and major there first" not in prompt
        # same red test, different first wrong effect: the repair rule compares effects
        assert "which effect first differs before and after the repair?" in prompt
        refs = next(line for line in prompt.splitlines() if line.startswith("Reference artifacts"))
        assert (f"`{rel}`" in refs) == (case != "full"), refs
        if case == "full":
            assert "refs were full" in stderr
    else:
        assert rel not in prompt and "Fix round:" not in prompt
        assert "no single report of the blocking review" in stderr


@pytest.mark.parametrize("armed", [False, True])
def test_warm_tier2_refused_when_armed(render, tmp_path, monkeypatch, capsys, armed):
    """AC-5 (U1.6): armed (`autopilot.tier2_review`), a warm Tier 2 build is refused with
    "run the plan phase" [R]; a Tier-2-Light plan already on the branch, Tier 1 and the
    flag-off case start as before [P]."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}, "harnesses": {"claude": True}})
    _repo(out)
    mod = _load_dispatch(out)
    with (out / ".git/info/exclude").open("a") as fh:  # the host's policy stays out of every branch
        fh.write("docs/process/model-policy.local.json\n")
    local = out / "docs/process/model-policy.local.json"
    local.write_text(json.dumps({"autopilot": {"tier2_review": armed}}))
    assert mod.start(out, issue=10, phase="build", tier=2, branch="10-w", title=None,
                     dry_run=True) == (3 if armed else 0)
    if armed:
        assert "run the plan phase" in capsys.readouterr().err
    assert mod.start(out, issue=10, phase="build", tier=1, branch="10-w", title=None, dry_run=True) == 0

    # a Tier-2-Light plan on the branch goes on warm, armed or not
    _git(out, "checkout", "-q", "-b", "71-light")
    plan = out / ".process-work/plans/2026-11-29-71-light.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Plan 71\n\ntier: 2\nissue: #71\n\n- [ ] task 1\n\n"
                    "skipped plan-review work=71-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: 71")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")
    monkeypatch.setattr(mod, "_remote_head_or_none", lambda *_a, **_kw: tip)
    monkeypatch.setattr(mod, "reviewed_tip", lambda *_a, **_kw: tip)
    assert mod.start(out, issue=71, phase="build", tier=2, branch="71-light", title=None, dry_run=True) == 0

    # the committed plan's tier decides: `--tier 1` on a branch with an uncleared Tier 2 plan
    _git(out, "checkout", "-q", "-b", "72-full")
    plan = out / ".process-work/plans/2026-11-29-72-full.md"
    plan.write_text("# Plan 72\n\ntier: 2\nissue: #72\n\n- [ ] task 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: 72")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")
    assert mod.start(out, issue=72, phase="build", tier=1, branch="72-full", title=None,
                     dry_run=True) == (3 if armed else 0)
    if armed:
        assert "run the plan phase" in capsys.readouterr().err

    # armed, a reviewed full Tier 2 plan (not Tier-2-Light) still goes no warm build
    _git(out, "checkout", "-q", "-b", "75-full")
    (out / ".process-work/plans/2026-11-29-75-full.md").write_text("# Plan 75\n\ntier: 2\nissue: #75\n\n- [ ] task 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: 75")
    _plan_pass(out, 2, work="75")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert mod.plan_review_state_at(out, tip, "75-full") == (2, True)  # a current review pass
    _git(out, "checkout", "-q", "main")
    assert mod.start(out, issue=75, phase="build", tier=2, branch="75-full", title=None,
                     dry_run=True) == (3 if armed else 0)

    # armed, the planner leaves the plan review to the controller; flag off, its prompt is as before
    prompts = _started_prompts(mod, monkeypatch)
    assert mod.start(out, issue=73, phase="plan", tier=None, branch="73-p", title=None, dry_run=True) == 0
    assert ("the controller dispatches the plan review" in prompts[-1]) is armed
    assert ("do not review the plan yourself" in prompts[-1]) is armed


def _policy_refusal(mod, out) -> str | None:
    """`load_policy`'s refusal as a value (None: accepted), so a key test fails on an assertion."""
    try:
        mod.load_policy(out)
    except SystemExit as exc:
        return str(exc)
    return None


def test_lease_keys_are_known(render, tmp_path):
    """A1: `autopilot.lease` (a flag) and `autopilot.lease_minutes` (a positive integer) are known
    keys of the validator; a wrong value is refused, never read as on."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    local = out / "docs/process/model-policy.local.json"
    for block in ({"lease": False}, {"lease": True}, {"lease": True, "lease_minutes": 45}):
        local.write_text(json.dumps({"autopilot": block}))
        assert _policy_refusal(mod, out) is None, block
    for block, word in (({"lease": "yes"}, "autopilot.lease"), ({"lease_minutes": 0}, "autopilot.lease_minutes"),
                        ({"lease_minutes": True}, "autopilot.lease_minutes"),
                        ({"lease_minutes": "30"}, "autopilot.lease_minutes")):
        local.write_text(json.dumps({"autopilot": block}))
        why = _policy_refusal(mod, out)
        assert why is not None and word in why and "not a known key" not in why, (block, why)


def test_cold_start_keys_are_local_only(render, tmp_path):
    """A2: `autopilot.cold_start` (a flag) and `autopilot.cold_start_command` (an argv list) are
    known keys; the command is accepted from the local overlay only, never the tracked policy."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    tracked = out / "docs/process/model-policy.json"
    base = json.loads(tracked.read_text())
    local = out / "docs/process/model-policy.local.json"
    local.write_text(json.dumps({"autopilot": {"cold_start": True, "lease": True,
                                               "cold_start_command": ["claude", "--name", "tower"]}}))
    assert _policy_refusal(mod, out) is None
    assert mod.load_policy(out)["autopilot"]["cold_start_command"] == ["claude", "--name", "tower"]
    for bad in ("claude --name tower", [], ["claude", 7], [""]):
        local.write_text(json.dumps({"autopilot": {"cold_start_command": bad}}))
        why = _policy_refusal(mod, out)
        assert why is not None and "cold_start_command" in why and "not a known key" not in why, (bad, why)
    local.write_text(json.dumps({"autopilot": {"cold_start": False}}))
    tracked.write_text(json.dumps({**base, "autopilot": {"cold_start_command": ["claude"]}}))
    why = _policy_refusal(mod, out)
    assert why is not None and "cold_start_command" in why and "local" in why and "not a known key" not in why
    tracked.write_text(json.dumps({**base, "autopilot": {"cold_start": True}}))
    assert _policy_refusal(mod, out) is None


def test_repair_row_keys_are_known(render, tmp_path):
    """A3: `autopilot.repair_review` and `autopilot.repair_conflict` are known flags (each needs
    `autopilot.repair` to act); a wrong value is refused."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    local = out / "docs/process/model-policy.local.json"
    for block in ({"repair_review": False}, {"repair": True, "repair_review": True},
                  {"repair_conflict": False}, {"repair": True, "repair_conflict": True}):
        local.write_text(json.dumps({"autopilot": block}))
        assert _policy_refusal(mod, out) is None, block
    for key in ("repair_review", "repair_conflict"):
        local.write_text(json.dumps({"autopilot": {key: "yes"}}))
        why = _policy_refusal(mod, out)
        assert why is not None and f"autopilot.{key}" in why and "not a known key" not in why, why


def test_the_autopilot_policy_block_is_validated(render, tmp_path):
    """A wrong `autopilot` value is refused, never read as on."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    local = out / "docs/process/model-policy.local.json"
    local.write_text(json.dumps({"autopilot": {"tier2_review": "yes"}}))
    with pytest.raises(SystemExit, match="autopilot.tier2_review"):
        mod.load_policy(out)
    local.write_text(json.dumps({"autopilot": {"dwell_hours": {"started": 0}}}))
    with pytest.raises(SystemExit, match="dwell_hours"):
        mod.load_policy(out)
    local.write_text(json.dumps({"autopilot": {"dwel": True}}))
    with pytest.raises(SystemExit, match="not a known key"):
        mod.load_policy(out)
    # every flag of this release is known to the validator before its task lands (a missing one
    # would make `_check_autopilot` raise and every flag go silently off)
    for key in ("dwell", "tier2_review", "harness_parity", "repair", "budget", "execute_publish",
                "next_package"):
        local.write_text(json.dumps({"autopilot": {key: False}}))
        mod.load_policy(out)
    local.write_text(json.dumps({"umbrella": {"cap_roll": False, "authoritative_integration": False}}))
    mod.load_policy(out)
    # B2's settings join the validator with their flags
    local.write_text(json.dumps({"autopilot": {"budget_limits": {"per_start": 10, "issue": 30, "umbrella": 90},
                                               "max_parallel": 2, "ready_label": "ready-for-agent"}}))
    mod.load_policy(out)
    for bad in ({"budget_limits": {"issue": 30}}, {"budget_limits": {"per_start": 0, "issue": 1}},
                {"budget_limits": {"per_start": 1, "cost": 1}}, {"max_parallel": 0}, {"ready_label": " "}):
        local.write_text(json.dumps({"autopilot": bad}))
        with pytest.raises(SystemExit, match="autopilot"):
            mod.load_policy(out)
