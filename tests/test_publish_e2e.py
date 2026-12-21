"""AC-7 of the publish-step plan (#556, T5): the dispatcher's own entry points, run as a
project runs them (`dispatch.py` on the command line, real worktrees, a bare origin), in
two rendered shapes — the default modules with the git hooks installed, and one without
hooks, UI, device pool, telemetry or any optional module. A scripted Codex CLI is the
worker (one commit, pushed and reported by hand — `land` was cut) and the reviewer (a
pass or a block). Synthetic data only."""
import json
import os
import shutil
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
UNWAIVED = PLAN + "\n## Tasks\n\n- [x] T1 widget\n"  # the speckit gate refuses this plan
TASKED = (PLAN.replace("tier: 2\n", "tier: 2\nspec-waived: a synthetic fixture, no user story\n")
          + "\n## Tasks\n\n- [x] T1 widget\n")


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_", "PRE_COMMIT", "SKIP", "GIT_"))}
    return {**env, "PROCESS_MODEL": "claude-opus-5"}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True,
                          env=_env()).stdout.strip()


def _dispatch(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "scripts/process/dispatch.py", *args], cwd=root, capture_output=True,
                          text=True, env={**_env(), **(env or {})}, timeout=600)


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


def _setup(out: Path, tmp_path: Path, shape: str, result: dict, *, waived: bool = True) -> Path:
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
    (out / ".process-work/plans/2026-10-15-widget.md").write_text(TASKED if waived else UNWAIVED)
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


@pytest.fixture(params=["default-hooks", "bare"])
def project(request, render, tmp_path):
    def build(result: dict, *, waived: bool = True) -> Path:
        shape = request.param
        out = render(tmp_path / "p", {"project_name": "d", "modules": DEFAULT if shape == "default-hooks" else BARE})
        return _setup(out, tmp_path, shape, result, waived=waived)
    build.shape = request.param
    return build


def _execute_and_push_by_hand(out: Path, *, verify: bool = True) -> str:
    """The execute phase's manual route: the steward pushes the worker's branch and reports."""
    r = _dispatch(out, "start", "--issue", "7", "--phase", "execute", "--tier", "2", "--branch", "7-widget",
                  "--harness", "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    row = _wait(out)
    assert row["outcome"] == "completed", row
    wt = Path(_record(out)["worktree"])
    _git(wt, "push", "-q", *(() if verify else ("--no-verify",)), "origin", "HEAD:refs/heads/7-widget")
    # The steward's hand-run report carries no run id (no PROCESS_RUN_ID outside the worker), and
    # an id-less line in the run's start second is never lent (v2.142 C5a): a person reports
    # later than that, so the scripted steward does too.
    started = int(_record(out)["started"])
    while int(time.time()) <= started:
        time.sleep(0.05)
    r = subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "pushed", "--issue", "7",
                        "--model", "claude-opus-5", "--note", "pushed by hand"], cwd=wt, capture_output=True,
                       text=True, env={**_env(), "PROCESS_PHASE": "execute"})
    assert r.returncode == 0, r.stdout + r.stderr
    return row["head_at_exit"]


def _review_via_chain(out: Path) -> subprocess.CompletedProcess:
    r = _dispatch(out, "chain")
    assert r.returncode == 0, r.stdout + r.stderr
    rec = _record(out)
    assert rec["phase"] == "review", (r.stdout, r.stderr, rec)
    _wait(out)
    return _dispatch(out, "handoff", "7-widget")


def test_ac7_execute_chain_and_a_review_pass(project):
    out = project(PASS)
    _execute_and_push_by_hand(out)
    r = _review_via_chain(out)
    assert r.returncode == 0, r.stdout + r.stderr
    wt = Path(_record(out)["worktree"])
    assert _remote(out) == _git(wt, "rev-parse", "HEAD")  # the attest commit is what origin holds
    assert _rows(out)[-1]["state"] == "review-pass"


def test_ac7_a_review_block_is_blocked(project):
    out = project(BLOCK)
    _execute_and_push_by_hand(out)
    r = _review_via_chain(out)
    assert r.returncode == 0, r.stdout + r.stderr
    row = _rows(out)[-1]
    assert row["state"] == "blocked" and "block attested" in row["note"]


def test_ac7_an_in_flight_legacy_receipt_retries_through_the_guard(project):
    """A receipt written before the update (`attested`, `pushed: false`, no `verify`) is
    retried by the updated scripts through the guard: refused while the worktree is dirty,
    published once it is clean."""
    out = project(PASS)
    _execute_and_push_by_hand(out)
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


def test_ac4_the_installed_gate_runs_despite_an_inherited_skip(project):
    """Review r1 #8: the real pre-push frame, not a stand-in hook — with `PROCESS_SKIP=gates`
    and `SKIP=process-gates` in the caller's environment the review push still runs the
    installed gates (their output is teed from the real hook)."""
    if project.shape != "default-hooks":
        pytest.skip("the bare shape has no installed gate")
    out = project(PASS)
    _execute_and_push_by_hand(out)
    r = _dispatch(out, "chain")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _record(out)["phase"] == "review"
    _wait(out)
    hook, seen = out / ".git/hooks/pre-push", out.parent / "gate-output.txt"
    hook.rename(hook.with_name("pre-push.real"))
    hook.write_text(f"#!/bin/sh\n\"$(dirname \"$0\")/pre-push.real\" \"$@\" > '{seen}' 2>&1\n"
                    f"code=$?\ncat '{seen}' >&2\nexit $code\n")
    hook.chmod(0o755)
    skip = {"PROCESS_SKIP": "gates", "PROCESS_SKIP_REASON": "inherited", "SKIP": "process-gates,merge-route"}
    r = _dispatch(out, "handoff", "7-widget", env=skip)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "== running speckit ==" in seen.read_text(), seen.read_text()
    assert _rows(out)[-1]["state"] == "review-pass"


REPO = Path(__file__).resolve().parents[1]
BASE_TAG = "v2.133.0"


def _template_repo(src: Path, root: Path) -> Path:
    """v9.0.0 = the template as released at BASE_TAG, v9.0.1 = this branch's template."""
    repo = root / "tpl"
    repo.mkdir()
    archive = subprocess.run(["git", "-C", str(REPO), "archive", BASE_TAG, "copier.yml", "template"],
                             capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(repo)], input=archive, check=True)
    run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],  # noqa: E731
                                    check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("add", "-A")
    run("commit", "-qm", "base release")
    run("tag", "v9.0.0")
    shutil.rmtree(repo / "template")
    shutil.copytree(src / "template", repo / "template")
    shutil.copy2(src / "copier.yml", repo / "copier.yml")
    run("add", "-A")
    run("commit", "-qm", "this branch")
    run("tag", "v9.0.1")
    return repo


_HAVE_BASE = subprocess.run(["git", "-C", str(REPO), "rev-parse", "-q", "--verify", f"{BASE_TAG}^{{commit}}"],
                            capture_output=True).returncode == 0


# CI fetches the tag (ci.yml) and must run these: a missing tag there is a failure, not a skip
@pytest.mark.skipif(not _HAVE_BASE and not os.environ.get("CI"), reason=f"{BASE_TAG} is not in this clone")
@pytest.mark.parametrize("shape", ["default-hooks", "bare"])
def test_ac7_a_copier_update_retries_an_in_flight_receipt_through_the_guard(_template_src, tmp_path, shape):
    """Review r1 #8: a review attested by the released scripts whose push failed is in flight
    across a real `copier update`; the updated dispatcher retries it through the guard."""
    import copier
    repo = _template_repo(_template_src, tmp_path)
    out = tmp_path / "p"
    copier.run_copy(str(repo), str(out), vcs_ref="v9.0.0", defaults=True, unsafe=True, quiet=True,
                    data={"project_name": "d", "modules": DEFAULT if shape == "default-hooks" else BARE})
    _setup(out, tmp_path, shape, PASS)
    hook = out / ".git/hooks/pre-push"
    saved = hook.read_bytes() if hook.exists() else None
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")  # the released version's push fails
    hook.chmod(0o755)
    r = _dispatch(out, "start", "--issue", "7", "--phase", "review", "--tier", "2", "--branch", "7-widget",
                  "--harness", "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    _wait(out)
    r = _dispatch(out, "handoff", "7-widget", "--implementer", "claude-opus-5")
    assert r.returncode == 1, r.stdout + r.stderr
    rec = _record(out)
    receipt = Path(rec["evidence"]) / "handoff.json"
    legacy = json.loads(receipt.read_text())
    assert legacy["state"] == "attested" and legacy["pushed"] is False and "verify" not in legacy, legacy.get("reasons")
    if saved is None:
        hook.unlink()
    else:
        hook.write_bytes(saved)
    copier.run_update(str(out), vcs_ref="v9.0.1", defaults=True, unsafe=True, quiet=True, overwrite=True,
                      conflict="inline")
    assert (out / "scripts/process/publish_guard.py").is_file()
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "process: update the template")
    wt = Path(rec["worktree"])
    (wt / "stray.txt").write_text("x\n")
    r = _dispatch(out, "handoff", "7-widget")
    assert r.returncode == 1 and json.loads(receipt.read_text())["push_error"].startswith("revoked: ")
    (wt / "stray.txt").unlink()
    r = _dispatch(out, "handoff", "7-widget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _remote(out) == legacy["attest_commit"] and _rows(out)[-1]["state"] == "review-pass"


@pytest.mark.skipif(not _HAVE_BASE and not os.environ.get("CI"), reason=f"{BASE_TAG} is not in this clone")
def test_r3_a_copier_update_finishes_a_handoff_killed_after_its_attest_commit(_template_src, tmp_path):
    """Review r3 #6: the released scripts' handoff dies after its attest commit — the plan
    records appended after a refusal rode it, and its intent names no plans. The updated
    dispatcher recovers it: the plan only gained records, so the commit is published."""
    import copier
    repo = _template_repo(_template_src, tmp_path)
    out = tmp_path / "p"
    copier.run_copy(str(repo), str(out), vcs_ref="v9.0.0", defaults=True, unsafe=True, quiet=True,
                    data={"project_name": "d", "modules": BARE})
    _setup(out, tmp_path, "bare", PASS)
    r = _dispatch(out, "start", "--issue", "7", "--phase", "review", "--tier", "2", "--branch", "7-widget",
                  "--harness", "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    _wait(out)
    rec = _record(out)
    receipt, wt = Path(rec["evidence"]) / "handoff.json", Path(rec["worktree"])
    receipt.write_text(json.dumps({"invocation": rec["invocation"], "state": "refused"}))  # an earlier refusal
    plan = wt / ".process-work/plans/2026-10-15-widget.md"
    plan.write_text(plan.read_text() + "\nskipped ac-trace work=7: checked by hand\n")
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    # the released handoff dies at its push: kill the dispatcher that runs `git push`
    hook.write_text("#!/bin/sh\nkill -9 $(ps -o ppid= -p $PPID)\nexit 1\n")
    hook.chmod(0o755)
    r = _dispatch(out, "handoff", "7-widget", "--implementer", "claude-opus-5")
    assert r.returncode == -9, r.stdout + r.stderr
    hook.unlink()
    intent = json.loads((Path(rec["evidence"]) / "intent.json").read_text())
    assert "plans" not in intent and json.loads(receipt.read_text())["state"] == "refused"
    head = _git(wt, "rev-parse", "HEAD")
    assert "skipped ac-trace" in _git(wt, "show", f"{head}:.process-work/plans/2026-10-15-widget.md")
    copier.run_update(str(out), vcs_ref="v9.0.1", defaults=True, unsafe=True, quiet=True, overwrite=True,
                      conflict="inline")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "process: update the template")
    r = _dispatch(out, "handoff", "7-widget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _remote(out) == head and _rows(out)[-1]["state"] == "review-pass"
