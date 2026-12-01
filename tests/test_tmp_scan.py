"""tmp_scan.py and `tidy.py --tmp` (#493): leftovers in temp space, reported broadly,
removed narrowly. Every host fact is faked: the real /tmp, /dev/shm and /proc are never
scanned or touched here."""
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
OLD = 1_000_000.0  # an mtime far older than six hours
NOW = OLD + 30 * 86400
# another human: a UID ≥ 1000 that is not ours (GitHub's runner user is 1001 itself)
OTHER_UID = 1001 if os.getuid() != 1001 else 1002


def _ts():
    sys.path.insert(0, str(PROC))
    return importlib.import_module("tmp_scan")


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _age(path: Path, t: float = OLD):
    for dirpath, dirs, files in os.walk(path, topdown=False):
        for n in files + dirs:
            os.utime(os.path.join(dirpath, n), (t, t), follow_symlinks=False)
    os.utime(path, (t, t))


def _leftover(base: Path, name: str, size: int = 2048, mode: int = 0o700) -> Path:
    d = base / name
    d.mkdir(parents=True)
    (d / "blob").write_bytes(b"x" * size)
    d.chmod(mode)
    _age(d)
    return d


class FakeProc:
    """A /proc with processes we describe: pid → {cwd, fds, maps, argv, uids}."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.n = 100

    def add(self, *, cwd=None, fds=(), maps=(), argv=(), uid=None):
        self.n += 1
        d = self.root / str(self.n)
        (d / "fd").mkdir(parents=True)
        if cwd:
            os.symlink(cwd, d / "cwd")
        for i, target in enumerate(fds):
            os.symlink(target, d / "fd" / str(i))
        (d / "maps").write_text("".join(f"7f00-7f01 r--p 0 08:01 1 {m}\n" for m in maps))
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv))
        u = os.getuid() if uid is None else uid
        (d / "status").write_text(f"Name:\tx\nUid:\t{u}\t{u}\t{u}\t{u}\n")
        return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    ts = _ts()
    monkeypatch.setattr(ts, "MIN_BYTES", 1000)
    scanroot = tmp_path / "shm"
    scanroot.mkdir()
    proc = FakeProc(tmp_path / "proc")
    mi = tmp_path / "mountinfo"
    mi.write_text(f"1 0 0:1 / / rw - ext4 /dev/sda rw\n"
                  f"2 1 0:2 / {scanroot} rw,nosuid - tmpfs tmpfs rw\n")
    me = os.getuid()

    def host(sessions=lambda: [(me, "me")], **kw):
        return ts.Host(proc=kw.pop("proc", proc.root), mountinfo=mi, uid=me, user="me", sessions=sessions,
                       roots=kw.pop("roots", (scanroot,)), clock=lambda: NOW, **kw)
    from types import SimpleNamespace
    return SimpleNamespace(ts=ts, scan=scanroot, proc=proc, mi=mi, host=host, tmp=tmp_path)


def _paths(result):
    return [Path(c.path).name for c in result["candidates"]]


# --- what counts as a candidate --------------------------------------------------------

def test_thresholds_size_and_age(env):
    _leftover(env.scan, "big-old")
    _leftover(env.scan, "small", size=10)
    young = _leftover(env.scan, "young")
    _age(young, NOW - 60)
    assert _paths(env.ts.scan(None, env.host())) == ["big-old"]


@pytest.mark.parametrize("how", ["cwd", "fd", "maps", "argv"])
def test_an_entry_in_use_is_no_candidate(env, how):
    d = _leftover(env.scan, "busy")
    inner = str(d / "blob")
    env.proc.add(**{"cwd": {"cwd": str(d)}, "fd": {"fds": [inner]}, "maps": {"maps": [inner]},
                    "argv": {"argv": ["python", inner]}}[how])
    assert _paths(env.ts.scan(None, env.host())) == []


def test_tmpfs_is_flagged_and_sorted_first(env, tmp_path):
    disk = tmp_path / "disk"
    disk.mkdir()
    _leftover(disk, "on-disk", size=9000)
    _leftover(env.scan, "in-ram", size=2000)
    result = env.ts.scan(None, env.host(roots=(disk, env.scan)))
    assert [(Path(c.path).name, c.ram) for c in result["candidates"]] == [("in-ram", True), ("on-disk", False)]


def test_ram_is_unknown_without_mountinfo(env):
    _leftover(env.scan, "x")
    env.mi.unlink()
    (c,) = env.ts.scan(None, env.host())["candidates"]
    assert c.ram is None and not c.complete  # mounts unknown: list-only


def test_scan_roots_take_ram_mounts_but_not_the_system_trees(env, tmp_path):
    ts = env.ts
    table = [("/", "ext4", "rw"), ("/dev/shm", "tmpfs", "rw"), ("/run", "tmpfs", "rw"),
             (f"/run/user/{os.getuid()}", "tmpfs", "rw"), ("/sys/fs/cgroup", "tmpfs", "ro"), ("/mnt/r", "tmpfs", "ro")]
    host = ts.Host(uid=os.getuid(), user="me", sessions=lambda: [])
    roots = {str(p) for p in ts.scan_roots(host, table)}
    assert "/run" not in roots and "/sys/fs/cgroup" not in roots and "/mnt/r" not in roots
    assert {"/dev/shm", f"/run/user/{os.getuid()}"} & roots or not os.path.isdir("/dev/shm")


def test_findings_name_ram_leftovers_high_and_disk_ones_low(env, tmp_path, monkeypatch):
    disk = tmp_path / "disk"
    disk.mkdir()
    _leftover(disk, "on-disk")
    _leftover(env.scan, "in-ram")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    got = env.ts.findings(repo, env.host(roots=(disk, env.scan)))
    kinds = {(f["kind"], f["severity"]) for f in got}
    assert ("leftover-tmp", "high") in kinds and ("leftover-tmp", "low") in kinds
    assert all({"kind", "severity", "what", "because"} <= set(f) for f in got)


def test_the_suite_temp_dir_in_ram_is_a_tmp_in_ram_finding(env, tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(env.scan))
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    got = env.ts.findings(repo, env.host())
    assert [f["kind"] for f in got] == ["tmp-in-ram"] and got[0]["severity"] == "medium"


def test_findings_stay_fast_on_many_entries(env, monkeypatch):
    import time
    d = env.scan / "many"
    for i in range(300):
        sub = d / f"d{i}"
        sub.mkdir(parents=True)
        for j in range(100):
            (sub / f"f{j}").write_bytes(b"")
    _age(d)
    t0 = time.monotonic()
    env.ts.scan(None, env.host())
    assert time.monotonic() - t0 < 5.0


# --- what may be removed -----------------------------------------------------------------

def _run(env, root=None, **kw):
    lines = []
    env.ts.run(root, yes=True, host=env.host(**kw), out=lines.append)
    return "\n".join(lines)


def test_a_0700_folder_without_a_repository_is_removed_and_recorded(env, tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    d = _leftover(env.scan, "scratch")
    out = _run(env, repo)
    assert "removed" in out and not d.exists(), out
    (line,) = (repo / ".git/process-tidy-tmp.jsonl").read_text().splitlines()
    assert json.loads(line)["path"] == str(d)
    assert not list(env.scan.glob(".process-tidy-q-*"))


def test_unreadable_proc_lists_only(env):
    d = _leftover(env.scan, "x")
    out = _run(env, proc=env.tmp / "no-proc")
    assert d.exists() and "kept" in out and "cannot be read" in out, out


def test_an_incomplete_walk_lists_only(env, monkeypatch):
    d = _leftover(env.scan, "x")
    d.chmod(0o755)
    (d / "sub").mkdir()
    (d / "sub" / "more").write_bytes(b"y")
    d.chmod(0o700)
    _age(d)
    monkeypatch.setattr(env.ts, "WALK_CAP", 2)  # the top's two entries, then the cap
    out = _run(env)
    assert d.exists() and "incomplete" in out, out


def test_a_bind_mount_beneath_the_entry_lists_only(env):
    d = _leftover(env.scan, "x")
    with env.mi.open("a") as fh:
        fh.write(f"3 2 0:2 /elsewhere {d}/sub rw - tmpfs tmpfs rw\n")
    out = _run(env)
    assert d.exists() and "mount point" in out, out


def test_0755_on_a_host_with_another_human_lists_only(env):
    d = _leftover(env.scan, "x", mode=0o755)
    env.proc.add(uid=OTHER_UID)
    out = _run(env)
    assert d.exists() and "other users" in out, out


def test_0755_on_a_single_user_host_is_removed(env):
    d = _leftover(env.scan, "x", mode=0o755)
    env.proc.add(uid=0)
    env.proc.add(uid=65534)
    out = _run(env)
    assert not d.exists(), out


def test_0755_without_a_readable_session_list_lists_only(env):
    d = _leftover(env.scan, "x", mode=0o755)
    out = _run(env, sessions=lambda: None)
    assert d.exists() and "other users" in out, out


def test_0755_with_another_users_session_but_no_process_lists_only(env):
    d = _leftover(env.scan, "x", mode=0o755)
    out = _run(env, sessions=lambda: [(os.getuid(), "me"), (OTHER_UID, "other")])
    assert d.exists(), out


def test_a_late_opener_found_after_the_move_puts_it_back(env, monkeypatch):
    d = _leftover(env.scan, "x")
    ts = env.ts
    real = ts.used_paths
    calls = []

    def used(host):
        calls.append(1)
        got = real(host)
        # the re-scan after the quarantine rename: a descriptor opened before it
        return got if len(calls) < 3 else (got or set()) | {str(d)}
    monkeypatch.setattr(ts, "used_paths", used)
    out = _run(env)
    assert d.exists() and "in use" in out, out
    assert not list(env.scan.glob(".process-tidy-q-*"))


def test_a_path_replaced_between_scan_and_removal_is_kept(env, monkeypatch):
    d = _leftover(env.scan, "x")
    ts = env.ts
    real = ts.removal_problem

    def swap(root, c, host):
        if (env.scan / "x").exists() and not (env.tmp / "moved").exists():
            os.rename(d, env.tmp / "moved")
            _leftover(env.scan, "x")
        return real(root, c, host)
    monkeypatch.setattr(ts, "removal_problem", swap)
    out = _run(env)
    assert (env.scan / "x").exists() and "changed" in out, out


# --- git content ---------------------------------------------------------------------------

@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "a").write_text("a")
    _git(repo, "add", "a")
    _git(repo, "commit", "-q", "-m", "a")
    return repo


def _clone(env, project, name="clone"):
    dest = env.scan / name
    subprocess.run(["git", "clone", "-q", str(project), str(dest)], check=True)
    _git(dest, "config", "user.email", "t@t")
    _git(dest, "config", "user.name", "t")
    (dest / "pad").write_bytes(b"x" * 2048)
    _git(dest, "add", "pad")
    _git(dest, "commit", "-q", "-m", "pad")
    _git(project, "fetch", "-q", str(dest), "HEAD:refs/heads/from-clone")  # the project has it
    return dest


def _settle(env, d):
    d.chmod(0o700)
    _age(d)


def test_a_contained_clean_unused_clone_is_removed(env, project):
    d = _clone(env, project)
    _settle(env, d)
    out = _run(env, project)
    assert not d.exists(), out


@pytest.mark.parametrize("change", ["branch", "detached", "tag", "remote"])
def test_a_clone_with_a_commit_the_project_lacks_is_kept(env, project, change):
    d = _clone(env, project)
    (d / "new").write_text("n")
    _git(d, "add", "new")
    _git(d, "commit", "-q", "-m", "new")
    sha = _git(d, "rev-parse", "HEAD")
    _git(d, "reset", "-q", "--hard", "HEAD~1")
    if change == "branch":
        _git(d, "branch", "extra", sha)
    elif change == "detached":
        _git(d, "checkout", "-q", "--detach", sha)
    elif change == "tag":
        _git(d, "tag", "t1", sha)
    else:
        _git(d, "update-ref", "refs/remotes/origin/stale", sha)
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "not in the project" in out, out


def test_a_clone_with_a_stash_is_kept(env, project):
    d = _clone(env, project)
    (d / "pad").write_text("changed")
    _git(d, "stash", "-q")
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "stash" in out, out


@pytest.mark.parametrize("change", ["modified", "staged", "untracked"])
def test_a_clone_with_a_local_change_is_kept(env, project, change):
    d = _clone(env, project)
    if change == "untracked":
        (d / "new").write_text("n")
    else:
        (d / "pad").write_text("changed")
        if change == "staged":
            _git(d, "add", "pad")
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "local changes" in out, out


def test_a_clone_in_use_through_the_quarantine_is_kept(env, project, monkeypatch):
    d = _clone(env, project)
    _settle(env, d)
    ts = env.ts
    real = ts.used_paths
    calls = []

    def used(host):
        calls.append(1)
        got = real(host)
        return got if len(calls) < 3 else (got or set()) | {str(d / "pad")}
    monkeypatch.setattr(ts, "used_paths", used)
    out = _run(env, project)
    assert d.exists() and "in use" in out, out


def test_a_clone_with_a_nested_repository_is_kept(env, project):
    d = _clone(env, project)
    subprocess.run(["git", "init", "-q", str(d / "inner")], check=True)
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "more than one" in out, out


def test_a_bare_repository_is_kept(env, project):
    d = env.scan / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(project), str(d)], check=True)
    (d / "pad").write_bytes(b"x" * 2048)
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "bare" in out, out


def _worktree(env, project, name="wt", lock=False, where=None):
    """A clean registered worktree whose branch has its own commit, merged into main."""
    path = (where or env.scan) / name
    _git(project, "worktree", "add", "-q", "-b", f"w-{name}", str(path))
    (path / "pad").write_bytes(b"x" * 2048)
    _git(path, "add", "pad")
    _git(path, "commit", "-q", "-m", "pad")
    _git(project, "merge", "-q", "--ff-only", f"w-{name}")
    if lock:
        _git(project, "worktree", "lock", str(path))
    _settle(env, path)
    return path


def test_a_registered_worktree_takes_the_dispatch_path(env, project, monkeypatch):
    path = _worktree(env, project)
    import dispatch
    seen = {}
    monkeypatch.setattr(dispatch, "worktree_keep_reason",
                        lambda root, wt, base, recs, **kw: seen.setdefault("keep", wt["path"]) and None)
    monkeypatch.setattr(dispatch, "remove_worktree", lambda root, p, base: seen.setdefault("removed", str(p)) and None)
    out = _run(env, project)
    assert Path(seen["removed"]).resolve() == path.resolve(), out


def test_a_clean_but_locked_registered_worktree_is_kept(env, project):
    path = _worktree(env, project, lock=True)
    out = _run(env, project)
    assert path.exists() and "kept" in out and "locked" in out, out


def test_a_clean_merged_registered_worktree_is_removed_through_dispatch(env, project):
    path = _worktree(env, project)
    out = _run(env, project)
    assert not path.exists() and "removed" in out, out
    assert str(path.resolve()) not in _git(project, "worktree", "list", "--porcelain")


def test_the_dry_run_names_why_a_locked_worktree_stays(env, project):
    path = _worktree(env, project, lock=True)
    lines = []
    env.ts.run(project, yes=False, host=env.host(), out=lines.append)
    out = "\n".join(lines)
    assert path.exists() and "locked" in out and "may be removed" not in out, out


def test_a_0755_worktree_on_a_host_with_another_human_lists_only(env, project, monkeypatch):
    import dispatch
    monkeypatch.setattr(dispatch, "remove_worktree", lambda *a: pytest.fail("removed"))
    path = _worktree(env, project)
    path.chmod(0o755)
    env.proc.add(uid=OTHER_UID)
    out = _run(env, project)
    assert path.exists() and "other users" in out, out


def test_a_worktree_nested_in_a_wrapper_directory_lists_only(env, project, monkeypatch):
    import dispatch
    monkeypatch.setattr(dispatch, "remove_worktree", lambda *a: pytest.fail("removed"))
    wrapper = env.scan / "wrapper"
    (wrapper / "sub").mkdir(parents=True)
    _worktree(env, project, where=wrapper / "sub")
    _settle(env, wrapper)
    out = _run(env, project)
    assert wrapper.exists() and "nested" in out, out


def test_a_clone_nested_in_a_wrapper_directory_lists_only(env, project):
    wrapper = env.scan / "wrapper"
    wrapper.mkdir()
    _clone(env, project, name="wrapper/clone")
    (wrapper / "notes").write_text("mine")
    _settle(env, wrapper)
    out = _run(env, project)
    assert (wrapper / "notes").exists() and "nested" in out, out


def test_a_clone_with_a_linked_worktree_elsewhere_is_kept(env, project, tmp_path):
    d = _clone(env, project)
    elsewhere = tmp_path / "elsewhere"
    _git(d, "worktree", "add", "-q", "--detach", str(elsewhere))
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "worktree" in out, out


def test_a_clone_without_a_commit_is_kept(env, project):
    d = env.scan / "unborn"
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    (d / ".git/info/exclude").write_text("*\n")
    (d / "big").write_bytes(b"x" * 4096)
    _settle(env, d)
    out = _run(env, project)
    assert d.exists() and "commit" in out, out


def test_a_clone_that_changes_in_the_quarantine_is_put_back(env, project, monkeypatch):
    d = _clone(env, project)
    _settle(env, d)
    ts = env.ts
    real = ts.clone_problem
    calls = []

    def problem(root, clone):
        calls.append(str(clone))
        return "local changes" if ".process-tidy-q-" in str(clone) else real(root, clone)
    monkeypatch.setattr(ts, "clone_problem", problem)
    out = _run(env, project)
    assert d.exists() and "local changes" in out, out
    assert ".process-tidy-q-" in calls[-1]
    assert not list(env.scan.glob(".process-tidy-q-*"))


def test_a_mode_change_during_the_move_is_kept(env, monkeypatch):
    d = _leftover(env.scan, "x")
    ts = env.ts
    real = ts.used_paths

    def used(host):
        for q in env.scan.glob(".process-tidy-q-*"):  # the re-check after the move
            (q / "x").chmod(0o755)
        return real(host)
    monkeypatch.setattr(ts, "used_paths", used)
    out = _run(env)
    assert d.exists() and "changed" in out, out


def test_tidy_tmp_lists_without_yes(env, tmp_path, monkeypatch):
    sys.path.insert(0, str(PROC))
    tidy = importlib.import_module("tidy")
    d = _leftover(env.scan, "x")
    real_host = env.ts.Host
    monkeypatch.setattr(env.ts, "Host", lambda: real_host(proc=env.proc.root, mountinfo=env.mi, uid=os.getuid(),
                                                         user="me", sessions=lambda: [], roots=(env.scan,),
                                                         clock=lambda: NOW))
    monkeypatch.setattr(sys, "argv", ["tidy.py", "--tmp", str(tmp_path)])
    assert tidy.main() == 0
    assert d.exists()


# --- edge cases of the host reading (M7, m3) -------------------------------------------------

def test_unescape_takes_only_octal_escapes(env):
    assert env.ts._unescape("/a\\040b") == "/a b"
    assert env.ts._unescape("/a\\890") == "/a\\890"
    assert env.ts._unescape("/end\\") == "/end\\"


def test_a_flat_directory_past_the_cap_is_incomplete(env, monkeypatch):
    d = _leftover(env.scan, "flat")
    for i in range(50):
        (d / f"f{i}").write_bytes(b"x")
    _settle(env, d)
    monkeypatch.setattr(env.ts, "WALK_CAP", 10)
    monkeypatch.setattr(env.ts, "MIN_BYTES", 1)
    out = _run(env)
    assert d.exists() and "incomplete" in out, out


def test_an_entry_that_is_itself_a_mount_point_lists_only(env):
    d = _leftover(env.scan, "x")
    with env.mi.open("a") as fh:
        fh.write(f"3 2 0:9 / {d} rw - tmpfs tmpfs rw\n")
    out = _run(env)
    assert d.exists() and "mount point" in out, out


def test_hidepid_on_proc_counts_as_other_users(env):
    d = _leftover(env.scan, "x", mode=0o755)
    with env.mi.open("a") as fh:
        fh.write(f"4 1 0:5 / {env.proc.root} rw,nosuid - proc proc rw,hidepid=invisible\n")
    out = _run(env)
    assert d.exists() and "other users" in out, out


def test_a_status_without_a_uid_line_counts_as_other_users(env):
    d = _leftover(env.scan, "x", mode=0o755)
    p = env.proc.add()
    (p / "status").write_text("Name:\tx\n")
    out = _run(env)
    assert d.exists() and "other users" in out, out


def test_an_unparsed_session_line_fails_closed(env):
    parse = env.ts._parse_sessions
    assert parse("loginctl", "  3 1000 me seat0\n") == [(1000, "me")]
    assert parse("loginctl", "  3 1000\n") is None
    assert parse("who", "me pts/0 2026-12-01\n") == [(None, "me")]


def test_a_deleted_file_held_open_still_counts_as_use(env):
    d = _leftover(env.scan, "busy")
    p = env.proc.add()
    os.symlink(f"{d} (deleted)", p / "fd" / "9")  # a cwd or fd whose target was renamed away
    assert _paths(env.ts.scan(None, env.host())) == []


def test_a_read_only_subtree_is_removed_whole(env, tmp_path):
    d = _leftover(env.scan, "gomod")
    sub = d / "ro"
    sub.mkdir()
    (sub / "f").write_bytes(b"x")
    sub.chmod(0o555)
    _settle(env, d)
    out = _run(env)
    assert not d.exists() and not list(env.scan.glob(".process-tidy-q-*")), out


def test_a_removal_drops_the_cached_findings(env, project):
    cache = project / ".git" / env.ts.CACHE
    cache.write_text(json.dumps({"t": 9e18, "findings": [{"kind": "leftover-tmp"}]}))
    _leftover(env.scan, "x")
    out = _run(env, project)
    assert "removed" in out and not cache.exists(), out
