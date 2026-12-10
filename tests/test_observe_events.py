"""Observation evidence is shared by worktrees and has bounded, honest coverage."""
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from _helpers import load_script


@pytest.fixture
def capture(render_git, tmp_path):
    root = render_git(tmp_path / "repo", {"project_name": "d", "modules": {"telemetry": True}})
    return root, root / "scripts/process"


def test_concurrent_append_keeps_every_row(capture, tmp_path):
    root, scripts = capture
    linked = tmp_path / "linked"
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-qb", "linked", str(linked)],
                   check=True)
    now = datetime.now(timezone.utc)
    worker = """
import sys
from pathlib import Path
from observe_events import append
for i in range(500):
    assert append(Path(sys.argv[1]), {"at": sys.argv[2], "kind": "test", "id": [int(sys.argv[3]), i]})
"""
    workers = [subprocess.Popen([sys.executable, "-B", "-c", worker, str(tree),
                                now.isoformat(), str(i)], cwd=scripts)
               for i, tree in enumerate((root, linked, root, linked))]
    try:
        for proc in workers:
            assert proc.wait(timeout=45) == 0
    finally:
        for proc in workers:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    rows, coverage = load_script(scripts / "observe_events.py").read(
        linked, now, now + timedelta(seconds=1))
    assert len(rows) == 2000
    assert {tuple(row["id"]) for row in rows} == {(w, i) for w in range(4) for i in range(500)}
    assert all(row["w"] == 1 for row in rows)
    assert coverage == {"status": "observed", "partial_tail": 0, "bad_lines": 0}


def test_partial_tail_counted_month_split(capture):
    root, scripts = capture
    module = load_script(scripts / "observe_events.py")
    boundary = datetime(2026, 2, 1, tzinfo=timezone.utc)
    first = boundary - timedelta(seconds=1)
    assert module.append(root, {"at": first.isoformat(), "kind": "january"})
    assert module.append(root, {"at": boundary.astimezone(timezone(timedelta(hours=-3))).isoformat(),
                                "kind": "february"})
    jan = root / ".git/observations-2026-01.jsonl"
    feb = root / ".git/observations-2026-02.jsonl"
    assert json.loads(feb.read_bytes())["at"] == boundary.isoformat()
    with jan.open("ab") as fh:
        fh.write(b"bad\n{\xff")
    rows, coverage = module.read(root, first, boundary)
    assert [r["kind"] for r in rows] == ["january"]
    assert coverage == {"status": "observed", "partial_tail": 1, "bad_lines": 1}
    rows, coverage = module.read(root, first, boundary + timedelta(seconds=1))
    assert [r["kind"] for r in rows] == ["january", "february"]
    assert coverage["status"] == "observed"
    assert module.append(root, {"at": first.isoformat(), "kind": "after-torn-write"})
    rows, coverage = module.read(root, first, boundary)
    assert [r["kind"] for r in rows] == ["january", "after-torn-write"]
    assert coverage == {"status": "observed", "partial_tail": 0, "bad_lines": 2}
    assert module.read(root, first - timedelta(days=60), first - timedelta(days=59))[1]["status"] == "none"
    feb.unlink()
    feb.mkdir()
    with pytest.raises(OSError, match="observations-2026-02"):
        module.read(root, boundary, boundary + timedelta(seconds=1))


def test_append_error_returns_false(capture):
    root, scripts = capture
    module = load_script(scripts / "observe_events.py")
    now = datetime.now(timezone.utc)
    row = {"at": now.isoformat(), "kind": "test"}
    with module.FileLock(root / ".git/observations.lock"):
        started = time.monotonic()
        assert module.append(root, row) is False
        assert time.monotonic() - started < 5
    month = root / f".git/observations-{now:%Y-%m}.jsonl"
    assert not month.exists()
    month.mkdir()
    assert module.append(root, row) is False
