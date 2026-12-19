"""Selection across the real nightly, train, exec, and push hook entry points."""
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_train import _branch, _git, _repo

CONFIG = "docs/process/testing.local.json"
RECORD = ".git/process-nightly/full.json"

HARNESS = """\
import json
import os
import runpy
import time
import subprocess
import sys
from pathlib import Path

if len(sys.argv) == 1:
    stages = ("app",) if os.environ.get("TRAIN_SUBSET") else ("app", "web")
    git = lambda *a: subprocess.check_output(["git", *a], text=True).strip()
    folder = Path(git("rev-parse", "--absolute-git-dir")) / "merge-suite"
    folder.mkdir(exist_ok=True)
    (folder / "stages").write_text(" ".join(stages))
    for stack in stages:
        start = time.time()
        rc = subprocess.call([
            sys.executable, "scripts/process/test_select.py", "exec",
            "--stack", stack, "--all", f"tests/{stack}", "--",
            sys.executable, __file__, stack, "{paths}",
        ])
        (folder / f"{stack}.time").write_text(f"{start} {time.time()} {rc}\\n")
        if rc:
            raise SystemExit(rc)
    if os.environ.get("TRAIN_DISARM") and os.environ.get("PROCESS_TEST_SELECT"):
        subprocess.check_call([sys.executable, "scripts/process/test_select.py", "disarm"])
    if os.environ.get("TRAIN_LOSE_HOOK") and os.environ.get("PROCESS_TEST_SELECT"):
        Path(git("rev-parse", "--git-path", "hooks/pre-push")).unlink()
else:
    stack, *targets = sys.argv[1:]
    sys.path.insert(0, "scripts/process")
    import certificate
    tree = certificate.evidence_tree(Path("."))
    with open(os.environ["TRAIN_TEST_RUNS"], "a") as log:
        log.write(json.dumps([tree, stack, targets, bool(os.environ.get("PROCESS_TEST_SELECT"))]) + "\\n")
    for target in map(Path, targets):
        for test in sorted(target.rglob("test_*.py")) if target.is_dir() else [target]:
            runpy.run_path(str(test))
"""


def _world(render, tmp_path, *, opted_in=True, full_paths=(), hook="guard", shadow=False, checks=None):
    repo = render(tmp_path / "repo", {"project_name": "demo", "modules": {"git_hooks": True}})
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PROCESS_", "GIT_"))}
    env.update(TRAIN_TEST_RUNS=str(tmp_path / "runs.jsonl"), PYTHONDONTWRITEBYTECODE="1",
               PROCESS_LANE_DIR=str(tmp_path / "lanes"), PROCESS_LANE_HERE="1")
    (repo / "suite_harness.py").write_text(HARNESS)
    (repo / "scope_harness.py").write_text('print("app web")\n')
    config = {"merge_suite": f"{shlex.quote(sys.executable)} suite_harness.py",
              "merge_scope": [sys.executable, "scope_harness.py"], "stacks": {}, "areas": {"inert": ["docs/notes/**"]}}

    for stack in ("app", "web"):
        config["stacks"][stack] = {
            "paths": [f"{stack}/", f"tests/{stack}/"], "cwd": ".",
            "runner": [sys.executable, "suite_harness.py", stack, "{paths}"],
            "tests": [f"tests/{stack}/**/test_*.py"], "unmapped": "skip",
            "map": [{"from": f"{stack}/{{part}}/**", "to": [f"tests/{stack}/{{part}}"]}],
        }
        part = "pay" if stack == "app" else "ui"
        source = repo / stack / part / ("pricing.py" if stack == "app" else "component.py")
        source.parent.mkdir(parents=True)
        source.write_text("green\n")
        test = repo / "tests" / stack / part / "test_stage.py"
        test.parent.mkdir(parents=True)
        test.write_text(f"from pathlib import Path\nassert Path({str(source.relative_to(repo))!r}).read_text().strip() != 'broken'\n")
    if opted_in:
        config["train_select"] = {
            "full_paths": list(full_paths), "select_stacks": ["app", "web"], "full_stages": ["app", "web"],
        }
    if shadow:
        config["select_shadow"] = {"full_paths": [], "select_stacks": ["app", "web"]}
    if checks:
        config["checks"] = checks

    (repo / CONFIG).write_text(json.dumps(config))
    _repo(repo)
    bare = tmp_path / "origin.git"
    _git(repo, "clone", "-q", "--bare", str(repo), str(bare))
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "branch", "-q", "--set-upstream-to=origin/main", "main")
    if hook == "guard":
        _call(repo, env, "install_hooks")
    elif hook == "custom":
        hook_path = repo / ".git/hooks/pre-push"
        hook_path.write_text("#!/bin/sh\nexit 0\n")
        hook_path.chmod(0o755)
    if opted_in:
        # Seed the opt-in and net independently of the arming/nightly CLI so
        # each train test isolates publication and the actual verdict used.
        code = """
import json, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "scripts/process")
import test_select as ts
root = Path.cwd()
cfg = ts.testing_config.load(root)
head = ts._resolve(root, "HEAD")
bound = {}
if cfg.get("checks", {}).get("receipt_binding"):  # a bound nightly record names its attribution
    import receipts
    ev = ts.merge_certificate_evidence(root, cfg)
    bound = {"attribution": {**receipts.attribution(frozenset()),
                             "env": receipts.env_digest(root, receipts.suite_of("merge", ev))}}
arm = root / ".git/process-train/select-arm.json"
arm.parent.mkdir()
arm.write_text(json.dumps({"v": 1, "mode": "blind", "t": datetime.now(timezone.utc).isoformat(),
                           "digest": ts.policy_digest(cfg), "why": "integration test"}))
record = root / ".git/process-nightly/full.json"
record.parent.mkdir()
record.write_text(json.dumps({"v": 1, "result": "green", "head": head, "green_head": head,
    "ended": time.time(), "tree": ts.certificate.evidence_tree(root), "writer": "test_select nightly",
    "evidence": ts.merge_certificate_evidence(root, cfg), "stages": ["app", "web"],
    "proved_stages": ["app", "web"], **bound}))
"""
        subprocess.run([sys.executable, "-c", code], cwd=repo, env=env, check=True, capture_output=True, text=True)
    return repo, env


def _call(repo, env, script, *args, rc=0):
    command = [sys.executable, f"scripts/process/{script}.py", *args]
    if script == "train" and "TRAIN_PRIOR_STAMP" in env:
        # A departure removes an existing stage checkout before it builds.
        # Restore the old test stamp into the real checkout after that rebuild.
        shim = """
import os, shutil, sys
from pathlib import Path
sys.path.insert(0, "scripts/process")
import pre_push, train
build, git = train.build_train, train._git

def with_stamp(*args, **kwargs):
    staged = build(*args, **kwargs)
    shutil.copy2(os.environ["TRAIN_PRIOR_STAMP"], pre_push._stamp_path(staged[0]))
    return staged

def observe_push(root, *args, **kwargs):
    result = git(root, *args, **kwargs)
    if args[:2] == ("push", "origin"):
        Path(os.environ["TRAIN_HOOK_LOG"]).write_text(result.stdout + result.stderr)
    return result

train.build_train, train._git = with_stamp, observe_push
raise SystemExit(train.main(sys.argv[1:]))
"""
        command = [sys.executable, "-c", shim, *args]
    result = subprocess.run(command, cwd=repo, env=env, text=True, capture_output=True, check=False)
    assert result.returncode == rc, result.stdout + result.stderr
    train_logs = repo / ".git/process-train"
    log = max(train_logs.glob("*.log"), key=lambda path: path.stat().st_mtime_ns).read_text() if script == "train" else ""
    return result.stdout + result.stderr + log


def _runs(env):
    path = Path(env["TRAIN_TEST_RUNS"])
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    path.unlink(missing_ok=True)
    return rows


def _merge_records(repo):
    store = repo / ".git/process-certificates/merge"
    return {path.name: json.loads(path.read_text()) for path in store.iterdir()}


def _tree(repo, env):
    return subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, 'scripts/process'); import certificate; "
         "from pathlib import Path; print(certificate.evidence_tree(Path('.')))"],
        cwd=repo, env=env, text=True, capture_output=True, check=True,
    ).stdout.strip()


def _heads(repo):
    return tuple(_git(repo, "rev-parse", ref).stdout.strip() for ref in ("main", "origin/main"))


def _phase(repo):
    return json.loads((repo / ".git/process-train/phases.jsonl").read_text().splitlines()[-1])


def _change(repo, name="alpha"):
    _branch(repo, name, {"app/pay/pricing.py": f"{name} still green\n"})


def _red_net(repo):
    path = repo / RECORD
    row = json.loads(path.read_text())
    row.update(result="red", ended=time.time())
    path.write_text(json.dumps(row))
    return row["green_head"]


def _full_stages(env):
    return [row[1:] for row in _runs(env)]


FULL = [["app", ["tests/app"], False], ["web", ["tests/web"], False]]
SELECTED = ["app", ["tests/app/pay"], True]


def test_an_armed_train_pushes_on_a_selection_certificate(render, tmp_path):
    repo, env = _world(render, tmp_path)
    before, _ = _heads(repo)
    _change(repo)
    log = _call(repo, env, "train", "run", "--force", "--push")
    rows = _runs(env)
    assert [row[1:] for row in rows] == [SELECTED], log
    head, origin = _heads(repo)
    assert head == origin and head != before
    assert "merge-select certificate of tree" in log
    assert "a selection certificate is no full pass" in log
    assert not (repo / ".git/process-push-ok").exists()
    assert any(item["tree"] == rows[0][0] and "\nselect=" in item["evidence"]
               for item in _merge_records(repo).values())


def test_a_selected_landing_is_labelled_everywhere(render, tmp_path):
    repo, env = _world(render, tmp_path)
    _change(repo)
    log = _call(repo, env, "train", "run", "--force", "--push")
    assert "(pushed, train judged selected tests only)" in log
    assert _phase(repo)["selected"] is True
    reports = (repo / ".git/process-tower/reports.jsonl").read_text().splitlines()
    assert any("train judged selected tests only" in row for row in reports)


def test_a_disarm_before_the_push_makes_the_hook_run_full(render, tmp_path):
    repo, env = _world(render, tmp_path)
    _change(repo)
    log = _call(repo, {**env, "TRAIN_DISARM": "1"}, "train", "run", "--force", "--push")
    assert _full_stages(env) == [SELECTED, *FULL], log
    assert _phase(repo)["selected"] is True
    assert "merge-select certificate of tree" not in log


@pytest.mark.parametrize(("hook", "push"), [("guard", False), ("missing", True), ("custom", True)])
def test_only_the_guarded_push_route_can_narrow(render, tmp_path, hook, push):
    repo, env = _world(render, tmp_path, hook=hook)
    _change(repo)
    log = _call(repo, env, "train", "run", "--force", *(["--push"] if push else []))
    assert _full_stages(env) == FULL, log
    assert "selected" not in _phase(repo)


def test_losing_the_guard_refuses_a_selected_landing(render, tmp_path):
    repo, env = _world(render, tmp_path)
    _change(repo)
    before = _heads(repo)
    log = _call(repo, {**env, "TRAIN_LOSE_HOOK": "1"}, "train", "run", "--force", "--push", rc=1)
    assert _full_stages(env) == [SELECTED], log
    assert _heads(repo) == before
    assert "standalone" in log


def test_a_quiet_landing_says_no_tests(render, tmp_path):
    repo, env = _world(render, tmp_path)
    _branch(repo, "alpha", {"docs/notes/note.md": "Quiet prose\n"})
    log = _call(repo, env, "train", "run", "--force", "--push")
    assert not _runs(env)
    assert "(no tests: quiet range)" in log
    assert _phase(repo)["quiet"] is True
    reports = (repo / ".git/process-tower/reports.jsonl").read_text().splitlines()
    assert any("no tests: quiet range" in row for row in reports)


def test_inert_full_path_change_requires_suite_evidence_on_train_and_push(render, tmp_path):
    repo, env = _world(render, tmp_path, full_paths=["docs/notes/inputs.md"])
    _call(repo, env, "test_select", "nightly")
    assert _full_stages(env) == FULL
    _branch(repo, "alpha", {"docs/notes/inputs.md": "suite input\n"})
    log = _call(repo, env, "train", "run", "--force", "--push")
    assert _full_stages(env) == FULL, log
    assert "suite required by docs/notes/inputs.md" in log
    assert any(row["head"] == _heads(repo)[0] for row in _merge_records(repo).values())


@pytest.mark.parametrize("case", ["old-stamp", "old-certs", "quiet"])
def test_red_nightly_forces_a_fresh_full_departure(render, tmp_path, case):
    repo, env = _world(render, tmp_path)
    quiet = case == "quiet"
    if quiet:
        _branch(repo, "alpha", {"docs/notes/quiet.md": "Quiet\n"})
    else:
        _change(repo)
        _seed_board_proof(repo, env, tmp_path, stamp=case == "old-stamp")
    _red_net(repo)
    log = _call(repo, env, "train", "run", "--force", "--push")
    assert _full_stages(env) == ([] if quiet else FULL), log
    assert ("must run fresh" in log) is not quiet
    if case == "old-stamp":
        assert "passed this push before (merge, code) — gates only" in Path(env["TRAIN_HOOK_LOG"]).read_text()
    if not quiet:
        assert any(row["head"] == _heads(repo)[0] and row["writer"] == "train"
                   for row in _merge_records(repo).values())


def test_a_full_green_train_restores_selection(render, tmp_path):
    repo, env = _world(render, tmp_path)
    green = _red_net(repo)
    _change(repo)
    _call(repo, env, "train", "run", "--force", "--push")
    assert _full_stages(env) == FULL
    record = json.loads((repo / RECORD).read_text())
    assert record["head"] == record["green_head"] == _heads(repo)[0] != green
    assert record["writer"] == "train" and record["proved_stages"] == ["app", "web"]
    _change(repo, "beta")
    _call(repo, env, "train", "run", "--force", "--push")
    assert _full_stages(env) == [SELECTED]


def test_a_subset_cannot_restore_the_full_run_record(render, tmp_path):
    repo, env = _world(render, tmp_path)
    _change(repo)
    _seed_board_proof(repo, env, tmp_path, stamp=True)
    _red_net(repo)
    path = repo / RECORD
    before, heads = path.read_bytes(), _heads(repo)
    log = _call(repo, {**env, "TRAIN_SUBSET": "1"}, "train", "run", "--force", "--push", rc=1)
    assert "fresh coverage of every declared stage" in log
    assert path.read_bytes() == before and _heads(repo) == heads


def _seed_board_proof(repo, env, tmp_path, *, stamp=False, full=True, selected=True):
    # The passenger checkout has the combined evidence tree for a
    # one-passenger departure. Seed it before the later adverse record.
    wt = tmp_path / "proof"
    _git(repo, "worktree", "add", "-q", "--detach", str(wt), "alpha")
    code = """
import json, sys
from pathlib import Path
sys.path.insert(0, "scripts/process")
import certificate, lane, pre_push, test_select, testing_config
from form_strict import comparison_base
from gate_modes_core import form_mode
from process_git import git_out
root, wt = Path(sys.argv[1]), Path.cwd()
cfg = testing_config.load(wt)
tree = certificate.evidence_tree(wt)
base = test_select._resolve(root, "HEAD")
full = test_select.merge_certificate_evidence(wt, cfg)
sel = test_select.train_selection(root, wt, base, cfg)
assert sel and sel.evidence
for flag, evidence in zip(sys.argv[2:4], (full, sel.evidence)):
    if flag == "True":
        assert certificate.write(wt, "merge", evidence, before_tree=tree, writer="earlier train")[0]
if sys.argv[4] == "True":
    proved = certificate.evidence_hash(json.dumps(cfg, sort_keys=True) + lane.evidence_suffix(wt))
    mode = certificate.evidence_hash(form_mode(wt)[0])
    form_base = comparison_base(wt, git_out(wt, "rev-parse", "HEAD")) or "none"
    pre_push._write_stamps(wt, [f"tree {tree} merge code {proved} modes={mode} base={form_base}"])
"""
    subprocess.run([sys.executable, "-c", code, str(repo), str(full), str(selected), str(stamp)],
                   cwd=wt, env=env, check=True, capture_output=True, text=True)
    if stamp:
        import shutil

        path = _git(wt, "rev-parse", "--git-path", "process-push-ok").stdout.strip()
        source = tmp_path / "prior-push-stamp"
        shutil.copy2(wt / path, source)
        env.update(TRAIN_PRIOR_STAMP=str(source), TRAIN_HOOK_LOG=str(tmp_path / "hook.log"))
    _git(repo, "worktree", "remove", str(wt))


@pytest.mark.parametrize("cert_kind", ["full", "selected"])
def test_a_preexisting_certificate_labels_only_the_accepted_proof(render, tmp_path, cert_kind):
    repo, env = _world(render, tmp_path)
    _change(repo)
    selected = cert_kind == "selected"
    _seed_board_proof(repo, env, tmp_path, full=not selected, selected=selected)
    log = _call(repo, env, "train", "run", "--force", "--push")
    assert not _runs(env)
    assert ("train judged selected tests only" in log) == selected
    phase = _phase(repo)
    assert ("selected" in phase) == selected


def test_the_frontend_lane_never_selects(render, tmp_path):
    from test_frontend_lane_train import board, project

    root, marker, policy = project(render, tmp_path)
    policy["stacks"] = {
        "app": {"paths": ["frontend/"], "runner": ["true", "{paths}"],
                "tests": ["tests/test_*.py"], "unmapped": "skip"},
    }
    policy["merge_scope"] = ["printf", "unit"]
    policy["train_select"] = {"select_stacks": ["app"], "full_paths": [], "full_stages": ["unit"]}
    (root / CONFIG).write_text(json.dumps(policy))
    _git(root, "commit", "-qam", "commit selection config")
    board(root)
    code = """
import sys
sys.path.insert(0, "scripts/process")
import test_select, train
def refuse(*args, **kwargs):
    raise AssertionError("frontend lane queried selection")
test_select.selection_decision = refuse
raise SystemExit(train.main(["run", "--frontend-lane"]))
"""
    run = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert marker.read_text().splitlines() == [_git(root, "rev-parse", "HEAD").stdout.strip()]
    assert "selected" not in _phase(root)


# --- review B4-r2 #6: the selected-certificate reader names its pinned range -----------------

_HEALED_SHIM = """
import os, sys
sys.path.insert(0, "scripts/process")
import receipts, train
attribution = receipts.attribution

def healed(*args, **kwargs):
    # the train's selection run healed one attributed, untouched id (synthetic)
    att = attribution(*args, **kwargs)
    if att is not None:
        att = {**att, "healed": ["tests/web/ui/test_stage.py::test_ui"]}
        if os.environ.get("TRAIN_OTHER_RANGE"):
            att["touched"] = "0" * 16
    return att

receipts.attribution = healed
raise SystemExit(train.main(sys.argv[1:]))
"""


@pytest.mark.parametrize("other", [
    pytest.param(False, id="same-range"),
    pytest.param(True, id="other-range")])
def test_a_healed_selection_certificate_is_read_by_the_hook_under_its_pinned_range(render, tmp_path, other):
    """Bound: the train's selection green healed an untouched id, so its certificate names
    the range it was judged under. The push hook pins `old..new` and reads it under that
    range — a hit on the same range; another range misses and the hook runs full."""
    repo, env = _world(render, tmp_path, checks={"receipt_binding": True})
    _change(repo)
    run_env = {**env, **({"TRAIN_OTHER_RANGE": "1"} if other else {})}
    r = subprocess.run([sys.executable, "-c", _HEALED_SHIM, "run", "--force", "--push"], cwd=repo, env=run_env,
                       text=True, capture_output=True, check=False)
    logs = sorted((repo / ".git/process-train").glob("*.log"), key=lambda p: p.stat().st_mtime_ns)
    log = r.stdout + r.stderr + (logs[-1].read_text() if logs else "")
    assert r.returncode == 0, log
    certs = [c for c in _merge_records(repo).values() if "\nselect=" in c.get("evidence", "")]
    assert certs and all((c.get("attribution") or {}).get("healed") for c in certs), certs
    assert all((c.get("attribution") or {}).get("env") for c in certs), certs
    rows = _runs(env)
    if other:
        assert "merge-select certificate of tree" not in log, log
        assert [row[1:] for row in rows] == [SELECTED, *FULL], log  # the hook ran the full stages
    else:
        assert "merge-select certificate of tree" in log, log
        assert [row[1:] for row in rows] == [SELECTED], log
