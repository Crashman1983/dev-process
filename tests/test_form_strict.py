"""Form gate uses the pushed and integration blobs and observes in shadow."""
import json
import os
import subprocess
import sys
from pathlib import Path

from _helpers import git, git_out

PLAN = ".process-work/plans/2026-12-10-widget.md"
MARKER = "<!-- form:plan v1 required -->"


def _run(root, script, *args, env=None):
    return subprocess.run([sys.executable, f"scripts/process/{script}.py", *args],
                          cwd=root, env=env, capture_output=True, text=True)


def _setup(render_git, tmp_path):
    root = render_git(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(root, "checkout", "-qb", "widget")
    result = _run(root, "form", "plan", "new", "--path", PLAN, "--title", "Widget",
                  "--issue", "#7", "--tier", "1", "--risk", "low",
                  "--ac", "When opened, the widget shall display the summary.",
                  "--test", "AC-1=tests/widget.py::test_open")
    assert result.returncode == 0, result.stderr
    return root


def _commit(root, path):
    git(root, "add", "--", path)
    git(root, "commit", "-qm", "docs: form")
    return git_out(root, "rev-parse", "HEAD")


def _runner(root, head):
    env = {**os.environ, "PRE_COMMIT_TO_REF": head}
    return _run(root, "gate_runner", "--no-cache", env=env)


def _observations(root):
    common = root / Path(git_out(root, "rev-parse", "--git-common-dir"))
    return [json.loads(line) for path in common.glob("observations-*.jsonl")
            for line in path.read_text().splitlines()]


def test_shadow_records_would_refuse(render_git, tmp_path):
    root = _setup(render_git, tmp_path)
    head = _commit(root, PLAN)
    path = root / PLAN
    path.write_text(path.read_text().replace("TODO", "Provided"))
    result = _runner(root, head)
    base = git_out(root, "rev-parse", "origin/main")
    assert f"form-strict: mode=shadow base={base}" in result.stdout
    assert "form.placeholder" in result.stdout + result.stderr
    assert "form-strict" not in result.stdout.partition("FAILED gates:")[2]
    [row] = _observations(root)
    assert (row["kind"], row["entry"], row["mode"], row["outcome"], row["eligible"], row["head"]) == (
        "form", "push", "shadow", "would-refuse", True, head)
    assert row["work"] == "widget-plan"
    assert row["rules"] == ["form.placeholder"]


def test_restore_arms_gate(render_git, tmp_path):
    root = _setup(render_git, tmp_path)
    assert _run(root, "gate_modes", "restore", "form-strict", "--reason", "pilot").returncode == 0
    status = _run(root, "gate_modes", "status", "form-strict")
    assert status.returncode == 0 and "armed" in status.stdout


def test_block_refuses_with_fix(render_git, tmp_path):
    root = _setup(render_git, tmp_path)
    head = _commit(root, PLAN)
    assert _run(root, "gate_modes", "restore", "form-strict", "--reason", "pilot").returncode == 0
    result = _runner(root, head)
    assert result.returncode == 1
    assert "mode=armed" in result.stdout and "form.placeholder" in result.stdout + result.stderr
    assert "fix: fill ## Core goal" in result.stdout + result.stderr
    assert _observations(root)[0]["outcome"] == "refused"


def test_armed_push_uses_example_provenance_from_the_pushed_head(render_git, tmp_path):
    from test_form import risky_form

    root = _setup(render_git, tmp_path)
    (root / PLAN).write_text(risky_form())
    without_sidecar = _commit(root, PLAN)
    base = git_out(root, "rev-parse", "origin/main")
    for n in (1, 2):
        written = _run(root, "form", "ac", "meta", PLAN, f"AC-{n}", "--source", f"EX-{n}")
        assert written.returncode == 0, written.stderr
    missing = _run(root, "form_strict", "--base", base, "--head", without_sidecar, "--mode", "armed")
    assert missing.returncode == 1 and missing.stdout.count("form.ex-unmapped") == 2
    sidecar = ".process-work/widget/ac-provenance.json"
    git(root, "add", "-f", sidecar)
    git(root, "commit", "-qm", "docs: bind owner examples")
    (root / sidecar).unlink()
    checked = _run(root, "form_strict", "--base", base, "--head", git_out(root, "rev-parse", "HEAD"),
                   "--mode", "armed")
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_marker_removed_and_archive_move(render_git, tmp_path):
    root = _setup(render_git, tmp_path)
    path = root / PLAN
    path.write_text(path.read_text().replace("TODO", "Provided"))
    main = _commit(root, PLAN)
    git(root, "update-ref", "refs/remotes/origin/main", main)
    assert _run(root, "gate_modes", "restore", "form-strict", "--reason", "pilot").returncode == 0
    archive = root / ".process-work/plans/archive" / path.name
    archive.parent.mkdir(parents=True, exist_ok=True)
    git(root, "mv", PLAN, str(archive))
    git(root, "commit", "-qm", "docs: archive")
    head = git_out(root, "rev-parse", "HEAD")
    result = _runner(root, head)
    assert "form.marker-removed" not in result.stdout + result.stderr
    assert _observations(root) == []
    archive.write_text(archive.read_text().replace(MARKER, f"```\n{MARKER}\n```"))
    head = _commit(root, str(archive))
    result = _runner(root, head)
    assert result.returncode == 1 and "form.marker-removed" in result.stdout + result.stderr


def test_deleting_a_marked_file_is_not_marker_removal(render_git, tmp_path):
    root = _setup(render_git, tmp_path)
    main = _commit(root, PLAN)
    git(root, "update-ref", "refs/remotes/origin/main", main)
    assert _run(root, "gate_modes", "restore", "form-strict", "--reason", "pilot").returncode == 0
    git(root, "rm", "--", PLAN)
    git(root, "commit", "-qm", "docs: delete plan")
    result = _runner(root, git_out(root, "rev-parse", "HEAD"))
    assert result.returncode == 0 and "form.marker-removed" not in result.stdout + result.stderr
    assert _observations(root) == []


def test_missing_base_shadow_observation_is_once_per_head(render_git, tmp_path):
    root = _setup(render_git, tmp_path)
    head = _commit(root, PLAN)

    for mode in ("shadow", "shadow", "armed"):
        result = _run(root, "form_strict", "--base", "", "--head", head, "--mode", mode)
        assert "no unique comparison base" in result.stdout + result.stderr
        if mode == "armed":
            assert result.returncode == 1
    git(root, "commit", "--allow-empty", "-qm", "chore: new tip")
    other = git_out(root, "rev-parse", "HEAD")
    _run(root, "form_strict", "--base", "", "--head", other, "--mode", "shadow")
    assert [(row["head"], row["outcome"]) for row in _observations(root)] == [
        (head, "would-refuse"), (head, "refused"), (other, "would-refuse"),
    ]
