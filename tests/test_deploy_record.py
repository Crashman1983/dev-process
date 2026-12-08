import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from _helpers import git, git_out, init_repo, load_script, run_py


@pytest.fixture
def recorder(render, tmp_path):
    root = render(tmp_path / "repo", {"project_name": "Recorder", "modules": {"telemetry": True}})
    init_repo(root)
    return root, root / "scripts/process/deploy_record.py", root / ".git/process-deploy/deploys.jsonl"


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff not on PATH")
def test_rendered_deploy_record_is_ruff_clean(recorder):
    _, script, _ = recorder
    result = subprocess.run(["ruff", "check", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_add_writes_one_full_sha_line(recorder):
    """AC-1."""
    root, script, log = recorder
    before = datetime.now(timezone.utc)
    result = run_py(script, "add", "--commit", "HEAD")
    assert result.returncode == 0, result.stderr
    raw = log.read_bytes()
    record = json.loads(raw)
    assert raw.count(b"\n") == 1 and raw.endswith(b"\n")
    ts = record.pop("ts")
    assert ts.endswith("Z") and before <= datetime.fromisoformat(ts) <= datetime.now(timezone.utc)
    assert record == {"v": 1, "commit": git_out(root, "rev-parse", "HEAD"), "result": "ok"}
    assert json.loads(run_py(script, "last").stdout)["ts"] == ts


@pytest.mark.parametrize("args", [("missing-rev",), ("--not",), ("HEAD", "--result", "maybe")])
def test_bad_rev_or_result_writes_nothing(recorder, args):
    """AC-2."""
    _, script, log = recorder
    assert run_py(script, "add", "--commit", *args).returncode == 2
    assert not log.exists()


def test_last_distinguishes_empty_failed_and_invalid_logs(recorder):
    """AC-3."""
    _, script, log = recorder
    assert run_py(script, "last").returncode == 1
    assert run_py(script, "add", "--commit", "HEAD", "--result", "failed").returncode == 0
    assert run_py(script, "last").returncode == 1
    log.write_text(log.read_text().rstrip("\n"))
    assert run_py(script, "last").returncode == 2
    prior = log.read_bytes()
    assert run_py(script, "add", "--commit", "HEAD").returncode == 2
    assert log.read_bytes() == prior
    log.unlink()
    log.mkdir()
    assert run_py(script, "last").returncode == 2
    if hasattr(os, "mkfifo"):
        log.rmdir()
        os.mkfifo(log)
        result = subprocess.run([sys.executable, script, "last"], capture_output=True, timeout=5)
        assert result.returncode == 2


def test_concurrent_adds_are_ordered_and_readable(recorder, tmp_path):
    """AC-4."""
    root, script, log = recorder
    other = tmp_path / "other"
    git(root, "worktree", "add", "-qb", "other", str(other))
    git(other, "commit", "--allow-empty", "-qm", "other tree")
    barrier = threading.Barrier(2)

    def add_from(path):
        barrier.wait(timeout=5)
        return run_py(path / "scripts/process/deploy_record.py", "add", "--commit", "HEAD")

    with ThreadPoolExecutor(max_workers=2) as pool:
        for result in pool.map(add_from, (root, other)):
            assert result.returncode == 0, result.stderr
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == 2
    assert records[0]["ts"] < records[1]["ts"]
    assert {row["commit"] for row in records} == {git_out(path, "rev-parse", "HEAD") for path in (root, other)}
    assert json.loads(run_py(script, "last").stdout) == records[-1]


def test_short_write_preserves_previous_history(recorder, monkeypatch, capsys):
    """AC-33."""
    root, script, log = recorder
    assert run_py(script, "add", "--commit", "HEAD").returncode == 0
    previous = log.read_bytes()
    module = load_script(script)
    real_fdopen = os.fdopen

    class ShortWrite:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def write(self, text):
            self.stream.write(text[:8])
            raise OSError("injected full disk")

    monkeypatch.setattr(os, "fdopen", lambda fd, *a, **kw: ShortWrite(real_fdopen(fd, *a, **kw)))
    assert module.main(["add", "--commit", "HEAD"], root=root) == 2
    assert "full disk" in capsys.readouterr().err
    assert log.read_bytes() == previous
    assert run_py(script, "last").returncode == 0


@pytest.mark.parametrize("consumer", ["last", "panel"])
def test_last_and_panel_read_a_stable_snapshot_during_add(recorder, monkeypatch, capsys, consumer):
    """AC-34."""
    root, script, log = recorder
    assert run_py(script, "add", "--commit", "HEAD").returncode == 0
    first = json.loads(log.read_text())
    git(root, "commit", "--allow-empty", "-qm", "second tree")
    module = load_script(script)
    panel = load_script(script.with_name("process_kpis.py"))
    opened = threading.Event()
    replaced = threading.Event()
    real_open = os.open

    def open_snapshot(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if path == log:
            opened.set()
            assert replaced.wait(10)
        return fd

    def add():
        try:
            assert opened.wait(10)
            return run_py(script, "add", "--commit", "HEAD")
        finally:
            replaced.set()

    monkeypatch.setattr(os, "open", open_snapshot)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(add)
        if consumer == "last":
            assert module.main(["last"], root=root) == 0
            assert json.loads(capsys.readouterr().out) == first
        else:
            assert panel.flow_panel(root)["deploy"]["ok"] == 1
        assert pending.result().returncode == 0
    assert json.loads(run_py(script, "last").stdout)["commit"] == git_out(root, "rev-parse", "HEAD")


@pytest.mark.parametrize("bad", ["duplicate", "future", "reversed", "ambiguous", "invalid_utf8", "nested"])
def test_invalid_snapshot_preserves_existing_bytes(recorder, bad):
    root, script, log = recorder
    assert run_py(script, "add", "--commit", "HEAD").returncode == 0
    row = json.loads(log.read_bytes())
    if bad == "duplicate":
        tail = json.dumps(row)[:-1] + ', "v": 1}\n'
    elif bad == "invalid_utf8":
        tail = b"\xff\n"
    elif bad == "nested":
        tail = "[" * 20_000 + "0" + "]" * 20_000 + "\n"
    else:
        if bad == "ambiguous":
            row["commit"] = "0" * 40
        else:
            offset = 1 if bad == "future" else -1
            row["ts"] = (datetime.fromisoformat(row["ts"]) + timedelta(days=offset)).isoformat().replace("+00:00", "Z")
        tail = json.dumps(row) + "\n"
    if isinstance(tail, str):
        tail = tail.encode()
    previous = log.read_bytes() + tail
    log.write_bytes(previous)
    assert run_py(script, "last").returncode == 2
    assert run_py(script, "add", "--commit", "HEAD").returncode == 2
    assert log.read_bytes() == previous


def test_invalid_snapshot_keeps_its_open_time_as_the_panel_cutoff(recorder, monkeypatch):
    root, script, log = recorder
    log.parent.mkdir()
    log.write_text("invalid json\n")
    panel = load_script(script.with_name("process_kpis.py"))
    import deploy_record

    cutoff = datetime.now(timezone.utc)

    class AtOpen(datetime):
        @classmethod
        def now(cls, tz):
            return cutoff

    class AfterRead(datetime):
        @classmethod
        def now(cls, tz):
            return cutoff + timedelta(minutes=5)

    monkeypatch.setattr(deploy_record, "datetime", AtOpen)
    monkeypatch.setattr(panel, "datetime", AfterRead)
    result = panel.flow_panel(root)
    assert result["now"] == cutoff.isoformat().replace("+00:00", "Z")
    assert result["deploy"]["why"] == "deploy_invalid"
