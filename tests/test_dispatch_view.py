import json
import os
import subprocess
import sys
import time

import pytest

from test_dispatch import _commit_file, _git, _load_dispatch, _origin_pair
from test_dispatch import answered_session as answered_session


@pytest.fixture
def local(render_ro, tmp_path):
    out = render_ro({"project_name": "view", "modules": {}})
    root = _origin_pair(tmp_path)
    return _load_dispatch(out), root, out


def _session(d, root, *, branch="w", phase="plan", state="planned"):
    now = int(time.time())
    d._write_record(root, branch, {"branch": branch, "phase": phase, "issue": "42", "started": now,
                                   "tier": 1})
    return d._report.write_report(root, state, issue=42, note="", worker=branch, model="test")


def _bytes(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_view_selects_actor_row_and_pending_guard(local):
    d, root, _ = local
    _session(d, root)
    _session(d, root, branch="other", phase="execute", state="pushed")
    items = {item["branch"]: item for item in d.controller_view(root)["items"]}
    assert items["w"]["row"] == "plan.planned"
    assert items["w"]["issue"] == 42
    assert items["w"]["status"] == "hold"
    assert items["w"]["next_guard"] == "worktree_clean"
    assert items["w"]["row_action"] == "queue execute"
    assert items["other"]["next_guard"] == "work_complete_on_origin"


def test_view_has_no_effects(local, monkeypatch):
    d, root, _ = local
    original = d._git
    calls = []
    monkeypatch.setattr(d, "_git", lambda r, *args: calls.append(args) or original(r, *args))
    before = _bytes(root)
    assert d.controller_view(root)["items"] == []
    assert _bytes(root) == before
    _commit_file(root, "a.py", "on origin\n", "origin")
    _git(root, "push", "-q", "origin", "w")
    _git(root, "reset", "--hard", "HEAD^")
    _commit_file(root, "a.py", "local only\n", "local")
    _session(d, root, phase="execute", state="pushed")
    before = _bytes(root)
    assert d.controller_view(root)["items"][0]["row"] == "execute.pushed"
    assert _bytes(root) == before
    assert calls and set(calls) == {("rev-parse", "--git-common-dir")}


@pytest.mark.parametrize("damage", ["report", "encoding", "epoch", "record", "pid", "scan"])
def test_view_and_chain_hold_damaged_input(local, monkeypatch, damage):
    d, root, _ = local
    _session(d, root)
    path = d._report.reports_path(root)
    if damage in ("report", "encoding"):
        with path.open("ab") as f:
            f.write(b'{"truncated":' if damage == "report" else b'\xff\n')
    elif damage == "epoch":
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"worker": "w", "state": "planned", "epoch": float("inf")}) + "\n")
    elif damage == "record":
        d._record_path(root, "w").write_text("{")
    elif damage == "pid":
        record_path = d._record_path(root, "w")
        data = json.loads(record_path.read_bytes())
        record_path.write_text(json.dumps({**data, "pid": ["broken"]}))
    else:
        directory = d._records_dir(root)
        directory.rename(directory.with_name("old"))
        directory.touch()
    monkeypatch.setattr(d, "stop", lambda *_a, **kw: pytest.fail("stopped damaged session"))
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: pytest.fail("queued damaged session"))
    damaged_record = damage in ("record", "pid")
    if damaged_record:
        monkeypatch.setattr(d, "drain", lambda *_a: 0)
    else:
        monkeypatch.setattr(d, "drain", lambda *_a: pytest.fail("drained damaged snapshot"))
    assert d.controller_view(root)["errors"]
    assert d._chain(root) == (0 if damaged_record else 1)


@pytest.mark.parametrize("command", ["watch-prompts", "autopilot", "stop"])
def test_legacy_record_stays_operable(local, monkeypatch, command):
    d, root, _ = local
    now = int(time.time())
    rec = {"branch": "w", "phase": "execute", "issue": 42, "started": now,
           "tier": "2-light", "tmux_window": "@9"}
    d._write_record(root, "w", rec)
    path = d._record_path(root, "w")
    monkeypatch.setattr(d, "_pane_state", lambda _window: "live")
    monkeypatch.setattr(d, "_screen", lambda _window: [
        "Do you trust the contents of this project?", "> Yes, I trust this folder",
        "No, exit", "↑/↓ Navigate · Enter select",
    ])
    if command == "stop":
        killed = []
        monkeypatch.setattr(d, "_tmux", lambda *args: killed.append(args))
        assert d.stop(root, "w", force=True, keep_report=True) == 0
        assert killed == [("kill-window", "-t", "@9")]
        assert not path.exists()
        return

    if command == "autopilot":
        monkeypatch.setattr(d, "_run_chain_unlocked", lambda *_a, **_kw: 7)
        assert d.autopilot(root) == 7
    else:
        assert [row["target"] for row in d.watch_prompts(root)] == ["trust"]
    assert json.loads(path.read_bytes())["pending_prompt"]["target"] == "trust"


@pytest.mark.parametrize("changed_at", ["plan-gates", "same-session", "stop", "common-dir-at-stop"])
def test_chain_reloads_records_strictly(local, monkeypatch, changed_at):
    d, root, _ = local
    _session(d, root)
    path, rec = d._load_record(root, "w")
    rec.update(worktree=str(root), tmux_window="@9")
    original = json.dumps(rec)
    path.write_text(original)
    damaged = json.dumps({**rec, "tier": "2-light"})

    def gate(_worktree):
        if changed_at in ("plan-gates", "same-session"):
            path.write_text(damaged)
        return "FAILED gates: form" if changed_at == "plan-gates" else None

    if changed_at in ("stop", "common-dir-at-stop"):
        stop = d.stop

        def stop_after_change(*args, **kwargs):
            if changed_at == "stop":
                path.write_text(damaged)
                return stop(*args, **kwargs)
            # Make Git discovery fail while the record is still reachable at the fallback path.
            head = root / ".git" / "HEAD"
            hidden = head.rename(head.with_name("HEAD.hidden"))
            try:
                return stop(*args, **kwargs)
            finally:
                hidden.rename(head)

        monkeypatch.setattr(d, "stop", stop_after_change)
    monkeypatch.setattr(d, "_pane_state", lambda _window: "live")
    monkeypatch.setattr(d, "fork_problem", lambda *_a: None)
    monkeypatch.setattr(d, "plan_gates", gate)
    monkeypatch.setattr(d, "_tmux", lambda *_a: pytest.fail("stopped a damaged record"))
    monkeypatch.setattr(d, "queue_add", lambda *_a, **_kw: pytest.fail("queued a damaged record"))
    assert d._chain(root) == 0
    assert path.read_text() == (original if changed_at == "common-dir-at-stop" else damaged)


def test_writer_report_with_unicode_separator_preserves_transitions(local, monkeypatch):
    d, root, _ = local
    monkeypatch.setattr(d._report, "MAX_REPORT_LINES", 2)
    _session(d, root)
    d._report.write_report(root, "blocked", issue=43, note="one\u2028two", worker="other", model="test")
    _session(d, root)
    seen = []
    monkeypatch.setattr(d, "stop", lambda *_a, **kw: 0)
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: seen.append(kw["phase"]))
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    reports = d._report.read_reports(root, strict=True)
    assert [r["note"] for r in reports] == ["one\u2028two", ""]
    assert d._chain(root) == 0
    assert seen == ["execute"]


@pytest.mark.parametrize("rc, output, removed", [(1, "", False), (0, " M a.py", False), (0, "", True)])
def test_failed_git_status_holds(local, monkeypatch, capsys, rc, output, removed):
    d, root, _ = local
    _session(d, root, phase="execute", state="done")
    path, rec = d._load_record(root, "w")
    rec.update(worktree=str(root), quick=True)
    path.write_text(json.dumps(rec))
    original = d._git
    monkeypatch.setattr(d, "_git", lambda r, *a: subprocess.CompletedProcess(a, rc, output, "failed")
                        if "status" in a else original(r, *a))
    seen = []
    monkeypatch.setattr(d, "stop", lambda *_a, **kw: seen.append("stop") or 0)
    monkeypatch.setattr(d, "drain", lambda *_a: 0)
    assert d._chain(root) == 0
    assert bool(seen) == removed
    if rc:
        assert "status" in capsys.readouterr().err


def test_view_queue_unreadable_is_unknown(local, monkeypatch):
    d, root, _ = local
    p = d._queue_path(root)
    p.write_text("[]")
    read = type(p).read_text

    def denied(self, *args, **kw):
        if self == p:
            raise PermissionError("denied")
        return read(self, *args, **kw)

    monkeypatch.setattr(type(p), "read_text", denied)
    view = d.controller_view(root)
    assert any("denied" in error for error in view["errors"])


@pytest.mark.parametrize("remote", ["flag", "env"])
def test_state_cli_and_tower_section(local, monkeypatch, capsys, remote):
    d, root, out = local
    _session(d, root)
    monkeypatch.setenv("PROCESS_TOWER_REMOTE", "1" if remote == "env" else "0")
    assert d.main(["--root", str(root), "state", "--json"]) == 0
    expected = json.loads(capsys.readouterr().out)
    before = _bytes(root)
    trace = root.parent / "tower-git.trace"
    monkeypatch.setenv("GIT_TRACE", str(trace))
    got = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), str(root),
                          "--json", "--section", "controller", *(["--remote"] if remote == "flag" else [])],
                         check=True, capture_output=True, text=True)
    assert json.loads(got.stdout)["controller"]["items"] == expected["items"]
    assert _bytes(root) == before
    git_calls = [line.partition("built-in: git ")[2] for line in trace.read_text().splitlines()]
    assert git_calls and all(call.startswith("rev-parse ") for call in git_calls)


def test_tower_full_build_keys_unchanged(local):
    _, root, out = local
    got = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), str(root),
                          "--json"], check=True, capture_output=True, text=True)
    keys = json.loads(got.stdout).keys()
    assert {"findings", "sessions", "reports", "remote_fetched"} <= keys
    assert "controller" not in keys


@pytest.mark.parametrize("branch", ["Feat/a.b", "queue"])
def test_view_uses_the_dispatch_record_slot(local, branch):
    d, root, _ = local
    _session(d, root, branch=branch)
    # The legacy-named slot still belongs to the branch when a new queue exists.
    d._queue_path(root).write_text("[]")
    view = d.controller_view(root)
    assert view["errors"] == []
    assert view["items"][0]["branch"] == branch
    assert view["items"][0]["row"] == "plan.planned"


def test_view_without_git_common_dir_stays_unknown(local, tmp_path):
    d, _, _ = local
    root = tmp_path / "not-git"
    root.mkdir()
    view = d.controller_view(root)
    assert view["errors"] and "common directory" in view["errors"][0]
    assert not list(root.iterdir())


@pytest.mark.parametrize("legacy_layout", ["filename", "hidden-filename", "metadata", "common-dir"])
def test_merge_route_keeps_live_legacy_records(local, monkeypatch, legacy_layout):
    d, root, _ = local
    import merge_route

    monkeypatch.setitem(sys.modules, "dispatch", d)
    rec = {"branch": "w", "phase": "review", "pid": os.getpid(),
           "pid_start": d._proc_start(os.getpid()), "worktree": str(root)}
    name = "w"
    if legacy_layout == "filename":
        name = "legacy-review"
    elif legacy_layout == "metadata":
        rec["tier"] = "2-light"
    if legacy_layout == "hidden-filename":
        (d._records_dir(root) / ".json").write_text(json.dumps(rec))
    else:
        d._write_record(root, name, rec)
    if legacy_layout == "common-dir":
        run_git = d._git

        def git(root, *args):
            if args == ("rev-parse", "--git-common-dir"):
                return subprocess.CompletedProcess(args, 128, "", "common dir unavailable")
            return run_git(root, *args)

        monkeypatch.setattr(d, "_git", git)

    assert merge_route.recorded_phases(root) == ({"review"}, "")
    view = d.controller_view(root)
    assert view["errors"]
    assert all(item["status"] == "unknown" for item in view["items"])


def test_record_removed_after_listing_is_absent(local, monkeypatch):
    d, root, _ = local
    _session(d, root)
    path = d._record_path(root, "w")
    read = type(path).read_text

    def remove_on_read(self, *args, **kwargs):
        if self == path:
            self.unlink()
        return read(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", remove_on_read)
    view = d.controller_view(root)
    assert view["errors"] == []
    assert view["items"] == []


@pytest.mark.parametrize("metadata", ["queue", "reports"])
@pytest.mark.parametrize("link", ["directory", "broken-directory", "broken-file"])
def test_view_distinguishes_empty_symlinked_directory_from_damage(local, tmp_path, metadata, link):
    d, root, _ = local
    if metadata == "queue":
        path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / d.QUEUE_FILE
    else:
        path = d._report.reports_path(root, create=False)
    path.parent.parent.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "metadata"
    if link == "directory":
        target.mkdir()
    if link == "broken-file":
        path.parent.mkdir()
        path.symlink_to(target)
    else:
        path.parent.symlink_to(target, target_is_directory=True)

    view = d.controller_view(root)
    assert bool(view["errors"]) == (link != "directory")


@pytest.mark.parametrize("event", ["ended", "live", "remote", "changed"])
def test_owner_answer_view_reports_the_hold_without_effects(answered_session, monkeypatch, event):
    q = answered_session
    out, d = q.root, q.d
    if event == "live":
        monkeypatch.setattr(d, "_same_process", lambda _rec: True)
    elif event == "remote":
        d._write_record(out, q.rec["branch"], {**q.rec, "remote": True})
    elif event == "changed":
        monkeypatch.setattr(d, "owner_answered_question", lambda *_args: False)

    def unexpected(*_args, **_kwargs):
        pytest.fail("the controller view tried to fetch or queue")

    monkeypatch.setattr(d._report, "fetch_reports", unexpected)
    monkeypatch.setattr(d, "queue_add", unexpected)
    before = _bytes(out)
    [item] = d.controller_view(out)["items"]
    assert item["row"] == ("remote" if event == "remote" else "owner-answer.blocked")
    assert item["actor"] == {"ended": "controller", "live": "steward",
                             "remote": "elsewhere", "changed": "steward"}[event]
    if event != "remote":
        assert item["reason"] == "owner-answer" and item["blocked"]["class"] == "decision"
        assert {"ended": "queue re-check", "live": "session still runs",
                "changed": "answer changed under the tick"}[event] in item["why"]
    assert _bytes(out) == before
