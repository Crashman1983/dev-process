"""Remote test lanes and the session-start rule."""
import ast
import json
import os
import subprocess
import sys

import pytest

from test_dispatch import _dispatch, _fake_command, _fake_lane, _load_dispatch, _repo
from test_lane_remote import PROC, _wait_for


@pytest.mark.parametrize("phase", ["plan", "execute", "review", "brainstorm"])
@pytest.mark.parametrize("held,blocked", [
    (set(), set()),
    ({"full", "scoped", "vm"}, set()),
    ({"vm"}, set()),
    ({"gpu"}, {"gpu"}),
    ({"vm", "gpu", "scoped"}, {"gpu"}),
])
def test_lane_verdict_with_remote_lanes(render_ro, phase, held, blocked):
    dispatch = _load_dispatch(render_ro({"project_name": "d", "modules": {}}))
    verdict = dispatch.lane_verdict(held, phase, frozenset({"vm"}))
    if blocked:
        assert verdict and verdict.startswith("lane gpu is held")
        assert phase in verdict
    else:
        assert verdict is None


def _config(out, lanes):
    (out / "docs/process/testing.local.json").write_text(json.dumps({"lanes": lanes}))


def test_remote_lanes_reads_host_from_config(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    dispatch = _load_dispatch(out)
    _config(out, {"vm": {"host": "vm", "remote_root": "/srv/lane"}, "gpu": {}})
    assert dispatch.remote_lanes(out) == {"vm"}
    config = out / "docs/process/testing.local.json"
    config.write_text("{")
    assert dispatch.remote_lanes(out) == set()
    config.unlink()
    assert dispatch.remote_lanes(out) == set()


def _start(out, phase="plan", *, dry=False):
    return _dispatch(out, "start", "--issue", "8", "--phase", phase, "--branch", "b8",
                     *(["--dry-run"] if dry else []))


def _with_held_lane(render, tmp_path, monkeypatch, lane, spec):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    lanes = tmp_path / "locks"
    _config(out, {lane: spec})
    monkeypatch.setenv("PROCESS_LANE_DIR", str(lanes))
    child = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, pathlib, sys, time\n"
         "lock = pathlib.Path(sys.argv[1])\n"
         "lock.parent.mkdir()\n"
         "with lock.open('w') as f:\n"
         "    fcntl.flock(f, fcntl.LOCK_EX)\n"
         "    lock.with_suffix('.ready').touch()\n"
         "    time.sleep(60)\n", str(lanes / f"test-lane-{lane}.lock")],
        cwd=out,
    )
    return out, child, lanes / f"test-lane-{lane}.ready"


def test_a_held_remote_lane_refuses_no_start(render, tmp_path, monkeypatch):
    out, child, ready = _with_held_lane(
        render, tmp_path, monkeypatch, "vm", {"host": "vm", "remote_root": "/srv/lane"})
    try:
        assert _wait_for(ready.exists)
        preview = _start(out, dry=True)
        assert preview.returncode == 0, preview.stderr
        assert "(remote: vm)" in preview.stdout
        for phase in ("plan", "execute"):
            r = _start(out, phase)
            assert r.returncode == 0, r.stderr
            _dispatch(out, "stop", "b8", "--force")
    finally:
        child.kill()
        child.wait()


def test_a_held_unknown_lane_still_refuses(render, tmp_path, monkeypatch):
    out, child, ready = _with_held_lane(render, tmp_path, monkeypatch, "gpu", {})
    try:
        assert _wait_for(ready.exists)
        r = _start(out, dry=True)
        assert r.returncode == 3 and "lane rule refused" in r.stderr and "gpu" in r.stderr
    finally:
        child.kill()
        child.wait()


def test_a_project_lane_script_lane_not_in_config_refuses(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _config(out, {"full": {}})
    _fake_lane(out, "custom: held by pid 123 — a project lock")
    r = _start(out, dry=True)
    assert r.returncode == 3 and "lane rule refused" in r.stderr and "custom" in r.stderr


def test_start_respects_held_lanes_override(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "exit 0\n")
    dispatch = _load_dispatch(out)
    _fake_lane(out, "custom: held by pid 123 — an ambient lock")
    monkeypatch.setattr(dispatch, "held_lanes", lambda _: set())
    assert dispatch.start(out, issue=8, phase="plan", tier=2, branch="b8", title=None, dry_run=True) == 0


def test_lane_policy_module_docstring_names_remote_holds():
    doc = ast.get_docstring(ast.parse((PROC / "dispatch.py").read_text()))
    assert "remote-host lane" in doc
    assert "local fallback" in doc


@pytest.mark.parametrize("slots", [1, 2])
def test_here_holder_of_custom_remote_lane_refuses_start(render, tmp_path, monkeypatch, slots):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _fake_command(out, "sleep 30\n")
    lanes = tmp_path / "locks"
    _config(out, {"vm": {"host": "vm", "remote_root": "/srv/lane", "slots": slots}})
    monkeypatch.setenv("PROCESS_LANE_DIR", str(lanes))
    child = subprocess.Popen(
        [sys.executable, "scripts/process/lane.py", "run", "--lane", "vm", "--", "sleep", "60"],
        cwd=out, env={**os.environ, "PROCESS_LANE_HERE": "1"},
    )
    status = lanes / ("test-lane-vm.status" if slots == 1 else "test-lane-vm-slot-0.status")
    try:
        assert _wait_for(status.exists)
        r = _start(out, dry=True)
        assert r.returncode == 3 and "lane rule refused" in r.stderr and "vm" in r.stderr
    finally:
        child.terminate()
        child.wait(timeout=10)
