"""AC-7 of the publish-step plan (#556, T5): the dispatcher's own entry points, run as a
project runs them (`dispatch.py` on the command line, real worktrees, a bare origin), in
two rendered shapes — the default modules with the git hooks installed, and one without
hooks, UI, device pool, telemetry or any optional module. A scripted Codex CLI is the
worker (one commit) and the reviewer (a pass or a block). Synthetic data only."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_dispatch_codex import PASS, PLAN, TEST, _variant, fake_codex

BARE = {"speckit": False, "doc_drift_gate": False, "arch_onboarding": False, "feature_registry": False,
        "github_issues": False, "git_hooks": False, "sbom": False, "telemetry": False,
        "design_contracts": False, "sim_pool": False, "tower_ui": False, "optimization": False,
        "inventories": False, "live_preview": False}
BLOCK = {"verdict": "block", "findings": [{"sev": "major", "action": "fix", "kind": "implementation",
                                           "issue": "-", "class": "testable", "rule": "mutation",
                                           "at": "widget.py:2", "origin": "draft", "title": "wrong"}],
         "criteria": [], "refute": []}
# copier.yml's default module set (git hooks on)
DEFAULT = {**{k: True for k in BARE}, "sim_pool": False, "tower_ui": False, "optimization": False,
           "inventories": False, "live_preview": False}
TASKED = (PLAN.replace("tier: 2\n", "tier: 2\nspec-waived: a synthetic fixture, no user story\n")
          + "\n## Tasks\n\n- [x] T1 widget\n")


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_", "PRE_COMMIT", "SKIP", "GIT_"))}
    return {**env, "PROCESS_MODEL": "claude-opus-5"}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True,
                          env=_env()).stdout.strip()


def _dispatch(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "scripts/process/dispatch.py", *args], cwd=root, capture_output=True,
                          text=True, env=_env(), timeout=600)


def _record(root: Path, branch: str = "7-widget") -> dict:
    common = Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return json.loads((common / "process-dispatch" / (branch + ".json")).read_text())


def _wait(root: Path) -> dict:
    rec = _record(root)
    until = time.monotonic() + 90
    terminal = Path(rec["evidence"]) / "terminal.json"
    while time.monotonic() < until:
        if terminal.exists():
            pid = int(rec["pid"])
            try:
                os.kill(pid, 0)
            except OSError:
                return json.loads(terminal.read_text())
        time.sleep(0.05)
    pytest.fail("the scripted worker never ended")


def _remote(root: Path) -> str:
    line = _git(root, "ls-remote", "origin", "refs/heads/7-widget")
    return line.split()[0] if line else ""


def _rows(root: Path) -> list[dict]:
    common = Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    path = common / "process-tower" / "reports.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


@pytest.fixture(params=["default-hooks", "bare"])
def project(request, render, tmp_path):
    def build(result: dict) -> Path:
        shape = request.param
        data = {"project_name": "d", "modules": DEFAULT if shape == "default-hooks" else BARE}
        out = render(tmp_path / "p", data)
        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        _git(out, "init", "-q", "-b", "main")
        _git(out, "config", "user.email", "t@t")
        _git(out, "config", "user.name", "t")
        _git(out, "remote", "add", "origin", str(origin))
        _variant(out, fake_codex(tmp_path / "bin", mode="commit", result=result,
                                 models=("gpt-6-sol", "claude-opus-5")))
        # the scripted worker writes as another family than the scripted reviewer, so the
        # chain routes the review to it (review routing: never the author's family)
        policy = out / "docs/process/model-policy.codex.json"
        v = json.loads(policy.read_text())
        for row in [v["default"], *v["tiers"].values(), *v["classes"].values()]:
            for ph in ("execute", "fix", "build"):
                if ph in row:
                    row[ph] = "claude-opus-5"
        policy.write_text(json.dumps(v))
        (out / "docs/process/model-policy.local.json").write_text(json.dumps(
            {"review_routing": {"review": ["codex", "claude"], "plan_review": ["codex", "claude"]}}))
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "base")
        _git(out, "push", "-q", "origin", "main")
        _git(out, "checkout", "-q", "-b", "7-widget")
        (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
        (out / ".process-work/plans/2026-10-15-widget.md").write_text(TASKED)
        (out / "widget.py").write_text("def widget():\n    return 42\n")
        (out / "tests").mkdir(exist_ok=True)
        (out / "tests/test_widget.py").write_text(TEST)
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "feat: widget plan and code")
        _git(out, "push", "-q", "origin", "7-widget")
        _git(out, "checkout", "-q", "main")
        if shape == "default-hooks":
            r = subprocess.run([sys.executable, "scripts/process/install_hooks.py"], cwd=out, capture_output=True,
                               text=True, env=_env())
            assert r.returncode == 0, r.stderr
            assert (out / ".git/hooks/pre-push").is_file()
        return out
    return build


def _execute_and_land(out: Path) -> str:
    r = _dispatch(out, "start", "--issue", "7", "--phase", "execute", "--tier", "2", "--branch", "7-widget",
                  "--harness", "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    row = _wait(out)
    assert row["outcome"] == "completed", row
    oid = row["head_at_exit"]
    r = _dispatch(out, "land", "7-widget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _remote(out) == oid
    pushed = [x for x in _rows(out) if x.get("state") == "pushed" and x.get("worker") == "7-widget"]
    assert len(pushed) == 1 and pushed[0]["head"] == oid
    r = _dispatch(out, "land", "7-widget")
    assert r.returncode == 0 and "already pushed" in r.stdout
    return oid


def _review_via_chain(out: Path) -> subprocess.CompletedProcess:
    r = _dispatch(out, "chain")
    assert r.returncode == 0, r.stdout + r.stderr
    rec = _record(out)
    assert rec["phase"] == "review", (r.stdout, r.stderr, rec)
    _wait(out)
    return _dispatch(out, "handoff", "7-widget")


def test_ac7_execute_land_chain_and_a_review_pass(project):
    out = project(PASS)
    _execute_and_land(out)
    r = _review_via_chain(out)
    assert r.returncode == 0, r.stdout + r.stderr
    wt = Path(_record(out)["worktree"])
    assert _remote(out) == _git(wt, "rev-parse", "HEAD")  # the attest commit is what origin holds
    assert _rows(out)[-1]["state"] == "review-pass"


def test_ac7_a_review_block_is_blocked(project):
    out = project(BLOCK)
    _execute_and_land(out)
    r = _review_via_chain(out)
    assert r.returncode == 0, r.stdout + r.stderr
    row = _rows(out)[-1]
    assert row["state"] == "blocked" and "block attested" in row["note"]


def test_ac7_an_in_flight_legacy_receipt_retries_through_the_guard(project):
    """A receipt written before the update (`attested`, `pushed: false`, no `verify`) is
    retried by the updated scripts through the guard: refused while the worktree is dirty,
    published once it is clean."""
    out = project(PASS)
    _execute_and_land(out)
    hookless = out / ".git/hooks/pre-push"
    saved = hookless.read_bytes() if hookless.exists() else None
    hookless.parent.mkdir(exist_ok=True)
    hookless.write_text("#!/bin/sh\nexit 1\n")  # the push of the old version failed
    hookless.chmod(0o755)
    r = _review_via_chain(out)
    assert r.returncode == 1, r.stdout + r.stderr
    rec = _record(out)
    receipt = Path(rec["evidence"]) / "handoff.json"
    legacy = {k: v for k, v in json.loads(receipt.read_text()).items() if k != "verify"}
    assert legacy["state"] == "attested" and legacy["pushed"] is False
    receipt.write_text(json.dumps(legacy))
    if saved is None:
        hookless.unlink()
    else:
        hookless.write_bytes(saved)
    wt = Path(rec["worktree"])
    (wt / "stray.txt").write_text("x\n")
    r = _dispatch(out, "handoff", "7-widget")
    assert r.returncode == 1 and json.loads(receipt.read_text())["push_error"].startswith("revoked: ")
    (wt / "stray.txt").unlink()
    r = _dispatch(out, "handoff", "7-widget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _remote(out) == legacy["attest_commit"] and _rows(out)[-1]["state"] == "review-pass"
