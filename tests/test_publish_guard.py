"""publish_guard (#556 plan, §2): the refuse-only checks around the dispatcher's
publication pushes — a stop, a moved or dirty worktree, a detached HEAD and an open
or unreadable owner veto are each seen; origin is read by its exact ref; an inherited
gate skip never reaches the push."""
import importlib
import subprocess
import sys

import pytest

from _helpers import init_repo

MODULES = ("dispatch", "publish_guard", "owner_questions", "process_git", "report", "check_review")


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(render, tmp_path):
    out = render(tmp_path / "p", {"project_name": "pg"})
    init_repo(out)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(out, "remote", "add", "origin", str(origin))
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-b", "7-x")
    (out / "x.txt").write_text("x\n")
    _git(out, "add", "x.txt")
    _git(out, "commit", "-q", "-m", "x")
    path = str(out / "scripts/process")
    sys.path.insert(0, path)
    for name in MODULES:
        sys.modules.pop(name, None)
    d = importlib.import_module("dispatch")
    g = importlib.import_module("publish_guard")
    rec = {"branch": "7-x", "issue": 7, "phase": "execute", "harness": "codex", "invocation": "inv-1",
           "worktree": str(out), "started": 1}
    d._write_record(out, "7-x", rec)
    try:
        yield out, d, g, rec
    finally:
        sys.path.remove(path)
        for name in MODULES:
            sys.modules.pop(name, None)


def test_a_clean_session_on_its_commit_is_not_revoked(repo):
    out, d, g, rec = repo
    assert g.revoked(out, rec, _git(out, "rev-parse", "HEAD")) is None


def test_a_stopped_or_replaced_session_is_revoked(repo):
    out, d, g, rec = repo
    head = _git(out, "rev-parse", "HEAD")
    d._write_record(out, "7-x", {**rec, "invocation": "inv-2"})
    assert "another run" in g.revoked(out, rec, head)
    d._record_path(out, "7-x").unlink()
    assert "stopped" in g.revoked(out, rec, head)


def test_a_moved_dirty_or_detached_worktree_is_revoked(repo):
    out, d, g, rec = repo
    head = _git(out, "rev-parse", "HEAD")
    assert "moved" in g.revoked(out, rec, _git(out, "rev-parse", "HEAD~1"))
    (out / "x.txt").write_text("changed\n")
    assert "uncommitted" in g.revoked(out, rec, head)
    _git(out, "checkout", "-q", "--", "x.txt")
    _git(out, "checkout", "-q", "--detach", head)  # the same commit, but no branch
    assert "not on 7-x" in g.revoked(out, rec, head)


@pytest.mark.parametrize("hide", ["untracked-off", "skip-worktree", "assume-unchanged"])
def test_r3_a_change_the_status_config_or_index_flags_hide_is_revoked(repo, hide):
    """Review r3 #4: `status.showUntrackedFiles=no` hid an untracked file, a skip-worktree or
    assume-unchanged flag hid an edit — the guard's status saw a clean worktree."""
    out, d, g, rec = repo
    head = _git(out, "rev-parse", "HEAD")
    if hide == "untracked-off":
        _git(out, "config", "status.showUntrackedFiles", "no")
        (out / "stray.txt").write_text("x\n")
    else:
        _git(out, "update-index", f"--{hide}", "x.txt")
        (out / "x.txt").write_text("changed\n")
    assert g.revoked(out, rec, head) is not None


@pytest.mark.parametrize("state", ["veto", "unreadable", "raises"])
def test_an_open_or_unreadable_veto_is_revoked(repo, monkeypatch, state):
    out, d, g, rec = repo
    oq = importlib.import_module("owner_questions")

    def fake(root, r, rep, dd):
        if state == "raises":
            raise OSError("boom")
        return "cannot read" if state == "unreadable" else oq.VetoState("execute", (), False, True)

    monkeypatch.setattr(oq, "veto_state", fake)
    reason = g.revoked(out, rec, _git(out, "rev-parse", "HEAD"))
    assert reason and ("veto" in reason)


def test_remote_tip_reads_the_exact_ref(repo, tmp_path):
    out, d, g, rec = repo
    assert g.remote_read(out, "7-x") == ("absent", None)
    _git(out, "push", "-q", "origin", "7-x:refs/heads/feat/7-x")  # a longer name ending the same way
    assert g.remote_tip(out, "7-x") is None
    _git(out, "push", "-q", "origin", "7-x")
    assert g.remote_tip(out, "7-x") == _git(out, "rev-parse", "HEAD")
    _git(out, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    assert g.remote_read(out, "7-x") == ("unreadable", None)


def test_the_push_environment_never_skips_a_gate(repo):
    _out, _d, g, _rec = repo
    env = g.push_environment({"PROCESS_SKIP": "gates", "PROCESS_SKIP_REASON": "x", "SKIP": "process-gates",
                              "KEEP": "1"})
    assert "PROCESS_SKIP" not in env and "PROCESS_SKIP_REASON" not in env and "SKIP" not in env
    assert env["KEEP"] == "1"
    env = g.push_environment({"SKIP": "merge-route, no-commit-to-branch,process-gates"})
    assert env["SKIP"] == "no-commit-to-branch"


def test_the_push_names_one_commit_without_tags_or_force(repo):
    _out, _d, g, _rec = repo
    argv = g.push_argv(_out, "a" * 40, "7-x")
    assert argv[-2:] == ["origin", f"{'a' * 40}:refs/heads/7-x"]
    assert "--no-follow-tags" in argv and "--recurse-submodules=no" in argv
    assert not any(a.startswith(("-f", "--force")) or a.startswith("+") for a in argv[3:])


def test_a_timed_out_push_ends_with_its_hook_children(repo, monkeypatch):
    """Review r1 #7, refute r1 #8: a hook child that outlives git must not hold the wait."""
    import time
    out, _d, g, _rec = repo
    hook = out / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\n(sleep 20) &\nsleep 20\n")
    hook.chmod(0o755)
    monkeypatch.setattr(g, "PUSH_TIMEOUT_S", 1)
    t0 = time.monotonic()
    code, _output = g.wait_push(g.spawn_push(out, _git(out, "rev-parse", "HEAD"), "7-x"))
    assert code != 0 and time.monotonic() - t0 < 8


@pytest.mark.parametrize("interactive", [True, False])
def test_only_a_noninteractive_push_drops_the_terminal_and_session(repo, monkeypatch, interactive):
    """Review r2 #6: a foreground handoff keeps today's stdin and process session (a credential
    prompt reaches the terminal); the autopilot's push gets neither."""
    out, _d, g, _rec = repo
    seen: dict = {}

    class Recorded:
        def __init__(self, argv, **kw):
            seen.update(kw, argv=argv)

    monkeypatch.setattr(g.subprocess, "Popen", Recorded)
    g.spawn_push(out, "a" * 40, "7-x", interactive=interactive)
    if interactive:
        assert "stdin" not in seen and not seen.get("start_new_session")
    else:
        assert seen["stdin"] == subprocess.DEVNULL and seen["start_new_session"] is True

