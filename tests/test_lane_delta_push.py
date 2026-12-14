"""v2.120 plan L (#505): the push to a remote lane sends only the delta — kept refs per
clone and lane (`refs/lane-keep/`), self-healing after a damaged host repo, eviction by
last use, a bounded geometric repack, and doctor's host-repo lines. Against the fake
host of `test_lane_remote` (`fixtures/fakessh.py`); no real host is contacted."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_lane_remote import PROC, Rig, _git, _lane_mod, _py

sys.path.insert(0, str(PROC))
import flakes  # noqa: E402

REAL_GIT = shutil.which("git")
HOOK = ('#!/bin/sh\n'
        'n=0; for i in "$GIT_QUARANTINE_PATH"/pack/*.idx; do [ -e "$i" ] && '
        'n=$((n + $(git show-index < "$i" | wc -l))); done; '
        'echo $n >> "$GIT_DIR/received.log"; cat >/dev/null\n')


# ------------------------------------------------------------------ helpers

def _repo(rig) -> Path:
    return rig.rroot / "repo.git"


def _no_autogc(repo: Path) -> Path:
    """No `gc --auto` / auto maintenance after a receive: newer git (2.5x) compacts packs
    on its own after a push, which would rewrite the pack sets these tests build."""
    for k, v in (("receive.autogc", "false"), ("gc.auto", "0"), ("gc.autoPackLimit", "0"),
                 ("maintenance.auto", "false")):
        _git(repo, "config", k, v)
    return repo


def _init_bare(tmp_path: Path, repo: Path) -> Path:
    _git(tmp_path, "init", "-q", "--bare", str(repo))
    return _no_autogc(repo)


def _hook(rig) -> None:
    """Every push arrives as one pack; the hook logs how many objects crossed the wire."""
    _no_autogc(_repo(rig))
    _git(_repo(rig), "config", "receive.unpackLimit", "1")
    hook = _repo(rig) / "hooks/pre-receive"
    hook.write_text(HOOK)
    hook.chmod(0o755)


def _received(rig) -> list[int]:
    log = _repo(rig) / "received.log"
    return [int(x) for x in log.read_text().split()] if log.exists() else []


def _keep(rig) -> dict[str, str]:
    out = _git(_repo(rig), "for-each-ref", "--format=%(refname) %(objectname)", "refs/lane-keep/").stdout
    return dict(line.split() for line in out.splitlines())


def _head(cwd) -> str:
    return _git(cwd, "rev-parse", "HEAD").stdout.strip()


def _packs(repo: Path) -> dict[str, int]:
    return {p.name: p.stat().st_mtime_ns for p in sorted((repo / "objects/pack").glob("pack-*.pack"))}


def _count(repo: Path) -> dict[str, int]:
    out = _git(repo, "count-objects", "-v").stdout
    return {k: int(v) for k, v in (ln.split(": ") for ln in out.splitlines())}


def _distinct(repo: Path) -> int:
    return len(_git(repo, "cat-file", "--batch-all-objects", "--batch-check").stdout.splitlines())


def _backoff(rig, age_s: float = 0.0) -> Path:
    p = rig.rroot / "repo.maintain.backoff"
    p.write_text("")
    os.utime(p, (time.time() - age_s, time.time() - age_s))
    return p


def _loose_path(repo: Path, oid: str) -> Path:
    return repo / "objects" / oid[:2] / oid[2:]


def _change(rig, name="b.txt", text="b\n", msg="change"):
    (rig.proj / name).write_text(text)
    rig.commit(msg)
    return _head(rig.proj)


def _shim(tmp_path: Path, body: str) -> Path:
    """A `git` first on PATH: `body` is shell run before the real git (`$1` the first arg)."""
    d = tmp_path / "gitshim"
    d.mkdir(exist_ok=True)
    g = d / "git"
    g.write_text(f"#!/bin/sh\n{body}\nexec {REAL_GIT} \"$@\"\n")
    g.chmod(0o755)
    return d


def _bare(tmp_path: Path, name="h.git") -> Path:
    repo = tmp_path / name
    _init_bare(tmp_path, repo)
    _git(repo, "config", "receive.unpackLimit", "1")
    return repo


class Src:
    """A work repo that pushes commits of N fresh random files to a bare repo, each
    push one pack (`receive.unpackLimit=1`): packs with chosen object counts."""

    def __init__(self, tmp_path: Path, repo: Path):
        self.wd, self.repo, self.n = tmp_path / f"src-{repo.name}", repo, 0
        _git(tmp_path, "init", "-q", str(self.wd))
        for k, v in (("user.name", "T"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            _git(self.wd, "config", k, v)

    def pack(self, files: int, keep_ref=True) -> str:
        for _ in range(files):
            self.n += 1
            (self.wd / f"f{self.n}").write_bytes(os.urandom(64).hex().encode())
        _git(self.wd, "add", "-A")
        _git(self.wd, "commit", "-q", "-m", f"c{self.n}")
        sha = _head(self.wd)
        ref = f"refs/heads/k{self.n}" if keep_ref else f"refs/lane/x{self.n}/head"
        _git(self.wd, "push", "-q", str(self.repo), f"HEAD:{ref}")
        if not keep_ref:
            _git(self.repo, "update-ref", "-d", ref)
        return sha


# ------------------------------------------------------------------ T5: delta push (acceptance)

def test_the_second_push_sends_only_new_objects(tmp_path):
    rig = Rig(tmp_path)
    _hook(rig)
    assert rig.run("true").returncode == 0
    _change(rig)
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    first, second = _received(rig)
    assert first >= 30, first
    assert second <= 6, (first, second)


def test_a_rerun_of_the_same_head_sends_nothing(tmp_path):
    rig = Rig(tmp_path)
    _hook(rig)
    assert rig.run("true").returncode == 0
    assert rig.run("true").returncode == 0
    assert _received(rig)[1:] in ([], [0]), _received(rig)


def test_another_clones_kept_tip_does_not_cost_this_clone_a_full_push(tmp_path):
    rig = Rig(tmp_path)
    _hook(rig)
    assert rig.run("true").returncode == 0
    proj2 = tmp_path / "proj2"
    _git(tmp_path, "clone", "-q", str(rig.proj), str(proj2))
    for k, v in (("user.name", "T"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _git(proj2, "config", k, v)
    (proj2 / "other.txt").write_text("o\n")
    _git(proj2, "add", "-A")
    _git(proj2, "commit", "-q", "-m", "other")
    _git(proj2, "update-ref", "refs/remotes/origin/main", "HEAD")
    r2 = subprocess.run([sys.executable, str(proj2 / "scripts/process/lane.py"), "run", "--lane", "full", "--",
                         "true"], cwd=proj2, env=rig.env(), capture_output=True, text=True, timeout=120)
    assert r2.returncode == 0, r2.stderr
    _change(rig)
    assert rig.run("true").returncode == 0
    assert _received(rig)[-1] <= 6, _received(rig)


# ------------------------------------------------------------------ T1: kept refs

def test_a_run_leaves_a_kept_pair_and_no_run_ref(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("true").returncode == 0
    kept = _keep(rig)
    heads = [r for r in kept if r.endswith("/full/head")]
    bases = [r for r in kept if r.endswith("/full/base")]
    assert len(heads) == 1 and len(bases) == 1, kept
    assert kept[heads[0]] == _head(rig.proj)
    assert kept[bases[0]] == _git(rig.proj, "rev-parse", "origin/main").stdout.strip()
    assert rig.lane_refs() == []


def test_without_origin_only_the_head_is_kept(tmp_path):
    rig = Rig(tmp_path)
    _git(rig.proj, "update-ref", "-d", "refs/remotes/origin/main")
    assert rig.run("true").returncode == 0
    assert [r.rsplit("/", 1)[1] for r in _keep(rig)] == ["head"]


def test_cleanup_prune_and_owed_cleanup_never_touch_kept_refs(tmp_path):
    mod = _lane_mod()
    rroot = tmp_path / "root"
    runs = rroot / "runs"
    runs.mkdir(parents=True)
    repo = rroot / "repo.git"
    _init_bare(tmp_path, repo)
    src = Src(tmp_path, repo)
    sha = src.pack(2)
    old = "0123456789ab-20200101000000-1"
    for ref in ("refs/lane-keep/0123456789ab/full/head", "refs/lane-keep/0123456789ab/full/base",
                f"refs/lane/{old}/head", f"refs/lane/{old}/base", "refs/lane/1123456789ab-20200101000000-2/head"):
        _git(repo, "update-ref", ref, sha)
    mod._prune(runs, "own")
    mod._host_clean_owed(rroot, [old, "keep", "../x"])
    left = _git(repo, "for-each-ref", "--format=%(refname)").stdout.split()
    assert sorted(left) == ["refs/heads/k2", "refs/lane-keep/0123456789ab/full/base",
                            "refs/lane-keep/0123456789ab/full/head"], left


@pytest.mark.parametrize("slots", [1, 2])
def test_concurrent_callers_both_measured_and_kept_head_is_one_of_theirs(tmp_path, slots):
    """Two worktrees of one clone (one pair), distinct heads and distinct bases: with
    `slots: 2` both `_host_keep` calls race on the host; each kept ref is one of theirs."""
    rig = Rig(tmp_path, lane={"slots": slots})
    first = _head(rig.proj)
    base_a = _git(rig.proj, "rev-parse", "origin/main").stdout.strip()
    wt = tmp_path / "wt"
    _git(rig.proj, "worktree", "add", "-q", "-b", "other", str(wt))
    (wt / "w.txt").write_text("w\n")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "w")
    second = _head(wt)
    a = subprocess.Popen(rig.lane_argv(*_py("import time; time.sleep(2)")), cwd=rig.proj, env=rig.env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 60
    while not [r for r in rig.lane_refs() if r.endswith("/base")]:  # a pushed its base: move origin
        assert time.monotonic() < deadline and a.poll() is None, "run a never pushed"
        time.sleep(0.05)
    _git(rig.proj, "update-ref", "refs/remotes/origin/main", second)  # worktrees share it: b's base
    b = subprocess.Popen([sys.executable, str(wt / "scripts/process/lane.py"), "run", "--lane", "full", "--",
                          "true"], cwd=wt, env=rig.env(PROCESS_LANE_DIR=str(tmp_path / "lanes-b")),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    _, err_a = a.communicate(timeout=120)
    _, err_b = b.communicate(timeout=120)
    assert a.returncode == 0, err_a
    assert b.returncode == 0, err_b
    heads = [v for r, v in _keep(rig).items() if r.endswith("/full/head")]
    bases = [v for r, v in _keep(rig).items() if r.endswith("/full/base")]
    assert len(heads) == 1 and heads[0] in (first, second), _keep(rig)
    assert len(bases) == 1 and bases[0] in (base_a, second), _keep(rig)


def test_a_locked_kept_ref_never_changes_the_verdict(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("true").returncode == 0
    head_ref = next(r for r in _keep(rig) if r.endswith("/head"))
    before = _keep(rig)[head_ref]
    lock = _repo(rig) / (head_ref + ".lock")
    lock.write_text("")
    new = _change(rig)
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    assert "lane-keep" not in r.stderr
    assert _keep(rig)[head_ref] == before
    lock.unlink()
    assert rig.run("true").returncode == 0
    assert _keep(rig)[head_ref] == new


def test_a_foreign_run_id_or_lane_keeps_nothing(tmp_path):
    mod = _lane_mod()
    rroot = tmp_path / "root"
    (rroot / "runs").mkdir(parents=True)
    repo = rroot / "repo.git"
    _init_bare(tmp_path, repo)
    sha = Src(tmp_path, repo).pack(1)
    good = "0123456789ab-20260101000000-1"
    other = "0123456789ab-20260101000000-2"
    for rid in (good, other):
        _git(repo, "update-ref", f"refs/lane/{rid}/head", sha)
    cases = [("../../x", rroot / "runs/../../x.lane", "full"),
             ("keep", rroot / "runs/keep.lane", "full"),
             (good, rroot / f"runs/{other}.lane", "full"),
             (good, tmp_path / f"elsewhere/{good}.lane", "full"),
             (good, rroot / f"runs/{good}.lane", "a/b"),
             (good, rroot / f"runs/{good}.lane", "")]
    for rid, rdir, lane in cases:
        assert mod._host_keep(rroot, rdir, rid, lane) is None, (rid, rdir, lane)
    assert _git(repo, "for-each-ref", "refs/lane-keep/").stdout == ""
    assert mod._host_keep(rroot, rroot / f"runs/{good}.lane", good, "full") == "0123456789ab/full"
    assert _git(repo, "for-each-ref", "--format=%(refname)", "refs/lane-keep/").stdout.split() == [
        "refs/lane-keep/0123456789ab/full/head"]


# ------------------------------------------------------------------ T1: self-healing

def _damaged(tmp_path, what: str):
    """Run 1 at A (its objects kept loose: the back-off stops the repack), then lose one
    object of A on the host and commit B on top of A."""
    rig = Rig(tmp_path)
    _no_autogc(_repo(rig))  # run 1's objects stay loose
    _backoff(rig)
    (rig.proj / "sub").mkdir()
    (rig.proj / "sub/s.txt").write_text("s\n")
    rig.commit("sub")
    assert rig.run("true").returncode == 0
    a = _head(rig.proj)
    oid = {"blob": _git(rig.proj, "rev-parse", "HEAD:README.md").stdout.strip(),
           "tree": _git(rig.proj, "rev-parse", "HEAD:sub").stdout.strip(),
           "commit": a}[what]
    _loose_path(_repo(rig), oid).unlink()
    _change(rig)
    return rig


def test_a_lost_host_object_heals_on_the_next_run(tmp_path):
    rig = _damaged(tmp_path, "blob")
    r = rig.run("true")
    assert r.returncode == 75 and "before the run" in r.stderr, r.stderr
    assert _keep(rig) == {}
    r = rig.run("true")
    assert r.returncode == 0, r.stderr


def test_a_lost_tree_heals_through_the_script_path(tmp_path):
    rig = _damaged(tmp_path, "tree")
    r = rig.run("true")
    assert r.returncode == 75, r.stderr
    assert _keep(rig) == {} and rig.lane_refs() == []
    r = rig.run("true")
    assert r.returncode == 0, r.stderr


def test_a_lost_kept_commit_heals_through_the_push_path(tmp_path):
    rig = _damaged(tmp_path, "commit")
    r = rig.run("true")
    assert r.returncode == 75 and "lost at push" in r.stderr, r.stderr
    assert _keep(rig) == {}
    r = rig.run("true")
    assert r.returncode == 0, r.stderr


def _base_damaged(tmp_path, what: str):
    """Code review r1 refute: origin/main holds `old.txt`, the branch removed it; run 1
    keeps the pair (objects loose: the back-off stops the repack), then the host loses an
    object outside the HEAD tree — the old blob, or a history commit — and B follows."""
    rig = Rig(tmp_path)
    _no_autogc(_repo(rig))
    _backoff(rig)
    (rig.proj / "old.txt").write_text("old\n")
    rig.commit("old")
    mid = _head(rig.proj)
    (rig.proj / "mid.txt").write_text("mid\n")
    rig.commit("mid")
    _git(rig.proj, "update-ref", "refs/remotes/origin/main", "HEAD")
    blob = _git(rig.proj, "rev-parse", "HEAD:old.txt").stdout.strip()
    _git(rig.proj, "rm", "-q", "old.txt")
    rig.commit("drop old")
    assert rig.run("true").returncode == 0
    assert [r for r in _keep(rig) if r.endswith("/base")]
    _loose_path(_repo(rig), {"blob": blob, "history": mid}[what]).unlink()
    _change(rig)
    return rig


def test_a_rejected_push_heals_under_a_german_locale(tmp_path):
    """The push runs in the C locale: the rejection markers and the `lost at push` text
    are git's English, whatever the caller's locale (Neon F5)."""
    if "de_DE.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout:
        pytest.skip("no de_DE locale on this machine")
    rig = _damaged(tmp_path, "commit")
    r = rig.run("true", LC_ALL="de_DE.UTF-8", LANGUAGE="de", LANG="de_DE.UTF-8")
    assert r.returncode == 75 and "lost at push" in r.stderr and "failed to push" in r.stderr, r.stderr
    assert _keep(rig) == {}


def test_a_push_failure_without_a_rejection_keeps_the_kept_refs(tmp_path):
    """Decision 3: only an answer of the host's receive-pack drops; a link that fails
    (ssh exit 255) proves nothing about the host repo."""
    rig = Rig(tmp_path)
    assert rig.run("true").returncode == 0
    kept = _keep(rig)
    assert kept
    ssh = tmp_path / "ssh-no-push"
    ssh.write_text(f"#!/bin/sh\ncase \"$*\" in *git-receive-pack*) echo 'Connection closed' >&2; exit 255;; esac\n"
                   f"exec {sys.executable} {Path(__file__).parent / 'fixtures/fakessh.py'} \"$@\"\n")
    ssh.chmod(0o755)
    _change(rig)
    seen = len(rig.calls())
    r = rig.run("true", PROCESS_LANE_SSH=str(ssh))
    assert r.returncode == 75 and "lost at push" in r.stderr, r.stderr
    assert _keep(rig) == kept
    log = rig.calls()[seen:]
    assert not [c for c in log if "update-ref -d" in (c.get("command") or "")], log


@pytest.mark.parametrize("what", ["blob", "history"])
def test_a_lost_object_outside_the_head_tree_heals(tmp_path, what):
    rig = _base_damaged(tmp_path, what)
    r = rig.run("sh", "-c", "git show origin/main:old.txt")
    assert r.returncode == 75 and "misses objects" in r.stderr, r.stderr
    assert _keep(rig) == {}
    r = rig.run("sh", "-c", "git show origin/main:old.txt")
    assert r.returncode == 0 and "old" in r.stdout, r.stderr
    assert [x for x in _keep(rig) if x.endswith("/base")]


def test_completeness_fails_on_a_dangling_base_ref_and_a_foreign_id(tmp_path):
    mod = _lane_mod()
    repo = _bare(tmp_path)
    sha = Src(tmp_path, repo).pack(1)
    rid = "0123456789ab-20260101000000-1"
    _git(repo, "update-ref", f"refs/lane/{rid}/head", sha)
    assert mod._host_complete(repo, rid) is None  # no base pushed: skipped
    _git(repo, "update-ref", f"refs/lane/{rid}/base", sha)
    assert mod._host_complete(repo, rid) is None
    (repo / f"refs/lane/{rid}/base").write_text("1" * 40 + "\n")  # the ref is there, its commit is not
    assert "base" in mod._host_complete(repo, rid)
    for bad in ("../x", "keep", None):
        assert mod._host_complete(repo, bad)


def test_the_script_drop_clears_a_stale_lock_and_this_runs_refs(tmp_path):
    mod = _lane_mod()
    rroot = tmp_path / "root"
    rroot.mkdir()
    repo = rroot / "repo.git"
    _init_bare(tmp_path, repo)
    sha = Src(tmp_path, repo).pack(1)
    rid, other = "0123456789ab-20260101000000-1", "0123456789ab-20260101000000-2"
    keep = [f"refs/lane-keep/{c}/full/head" for c in ("aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc")]
    for ref in [*keep, f"refs/lane/{rid}/head", f"refs/lane/{other}/head"]:
        _git(repo, "update-ref", ref, sha)
    fresh, stale = repo / (keep[0] + ".lock"), repo / (keep[2] + ".lock")
    fresh.write_text("")
    stale.write_text("")
    os.utime(stale, (time.time() - 25 * 3600, time.time() - 25 * 3600))
    r = subprocess.run(["sh", "-c", mod._keep_drop_sh(str(rroot), rid)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    left = sorted(_git(repo, "for-each-ref", "--format=%(refname)").stdout.split())
    assert left == sorted(["refs/heads/k1", keep[0], f"refs/lane/{other}/head"]), left
    assert fresh.exists() and not stale.exists()


def test_the_drop_survives_a_locked_ref_of_another_pair(tmp_path):
    mod = _lane_mod()
    repo = _bare(tmp_path)
    sha = Src(tmp_path, repo).pack(1)
    refs = [f"refs/lane-keep/{c}/full/{h}" for c in ("aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc")
            for h in ("head", "base")]
    for ref in refs:
        _git(repo, "update-ref", ref, sha)
    fresh = repo / (refs[0] + ".lock")
    stale = repo / (refs[2] + ".lock")
    fresh.write_text("")
    stale.write_text("")
    os.utime(stale, (time.time() - 25 * 3600, time.time() - 25 * 3600))
    mod._keep_drop_all(repo)
    assert sorted(_git(repo, "for-each-ref", "--format=%(refname)", "refs/lane-keep/").stdout.split()) == [refs[0]]
    assert fresh.exists() and not stale.exists()


# ------------------------------------------------------------------ T2: eviction

def _pairs(tmp_path, n, keep_dir, *, base=True):
    repo = _bare(tmp_path)
    sha = Src(tmp_path, repo).pack(1)
    keep_dir.mkdir(parents=True, exist_ok=True)
    names = []
    for i in range(n):
        name = f"{i:012x}/full"
        _git(repo, "update-ref", f"refs/lane-keep/{name}/head", sha)
        if base:
            _git(repo, "update-ref", f"refs/lane-keep/{name}/base", sha)
        stamp = keep_dir / name.replace("/", "-")
        stamp.write_text("")
        t = time.time() - (n - i) * 3600  # pair 0 the least recently used
        os.utime(stamp, (t, t))
        names.append(name)
    return repo, sha, names


def test_kept_pairs_are_capped_by_last_use(tmp_path):
    mod = _lane_mod()
    keep_dir = tmp_path / "keep"
    repo, sha, names = _pairs(tmp_path, 34, keep_dir)
    _git(repo, "update-ref", "refs/lane-keep/ffffffffffff/orphan/base", sha)  # base only, no stamp
    mod._keep_evict(repo, keep_dir, None)
    left = {r.rsplit("/", 1)[0].removeprefix("refs/lane-keep/")
            for r in _git(repo, "for-each-ref", "--format=%(refname)", "refs/lane-keep/").stdout.split()}
    assert left == set(names[2:]), sorted(left)
    for gone in names[:2]:
        assert not (keep_dir / gone.replace("/", "-")).exists()


def test_eviction_spares_a_ref_moved_after_the_listing(tmp_path, monkeypatch):
    mod = _lane_mod()
    keep_dir = tmp_path / "keep"
    repo, sha, names = _pairs(tmp_path, 34, keep_dir)
    real = mod._keep_list

    def stale_listing(r):
        return [(ref, "1" * 40 if ref.startswith(f"refs/lane-keep/{names[0]}/") else oid) for ref, oid in real(r)]

    monkeypatch.setattr(mod, "_keep_list", stale_listing)
    mod._keep_evict(repo, keep_dir, None)
    refs = _git(repo, "for-each-ref", "--format=%(refname)", "refs/lane-keep/").stdout.split()
    assert f"refs/lane-keep/{names[0]}/head" in refs  # moved: spared, its stamp kept
    assert (keep_dir / names[0].replace("/", "-")).exists()
    assert not [r for r in refs if r.startswith(f"refs/lane-keep/{names[1]}/")]  # unmoved: evicted


def test_the_running_pair_is_never_evicted(tmp_path):
    mod = _lane_mod()
    keep_dir = tmp_path / "keep"
    repo, _sha, names = _pairs(tmp_path, 33, keep_dir)
    mod._keep_evict(repo, keep_dir, names[0])  # the least recently used is this run's pair
    left = {r.rsplit("/", 1)[0].removeprefix("refs/lane-keep/")
            for r in _git(repo, "for-each-ref", "--format=%(refname)", "refs/lane-keep/").stdout.split()}
    assert names[0] in left and len(left) == 32 and names[1] not in left


def test_a_run_on_an_old_head_keeps_its_own_pair(tmp_path):
    rig = Rig(tmp_path)
    _hook(rig)
    sha = Src(tmp_path, _repo(rig)).pack(1)
    keep_dir = rig.rroot / "keep"
    keep_dir.mkdir(parents=True)
    for i in range(32):
        _git(_repo(rig), "update-ref", f"refs/lane-keep/{i:012x}/full/head", sha)
        stamp = keep_dir / f"{i:012x}-full"
        stamp.write_text("")
        os.utime(stamp, (time.time() + 3600, time.time() + 3600))
    assert rig.run("true").returncode == 0
    assert rig.run("true").returncode == 0
    assert _received(rig)[-1] == 0, _received(rig)


# ------------------------------------------------------------------ T3: maintenance

def test_small_packs_are_merged_and_nothing_is_dropped(tmp_path):
    rig = Rig(tmp_path)
    _hook(rig)
    assert rig.run("true").returncode == 0
    repo = _repo(rig)
    for name in ("b1.txt", "b2.txt"):
        sha = _change(rig, name, name)
        _git(rig.proj, "push", "-q", str(repo), f"{sha}:refs/lane/x/head")
        _git(repo, "update-ref", "-d", "refs/lane/x/head")
    branch = _git(rig.proj, "branch", "--show-current").stdout.strip()  # no init.defaultBranch on CI
    _git(rig.proj, "checkout", "-q", "-b", "c")
    lost = _change(rig, "c.txt", "c")
    _git(rig.proj, "push", "-q", str(repo), f"{lost}:refs/lane/z/head")
    _git(repo, "update-ref", "-d", "refs/lane/z/head")
    _git(rig.proj, "checkout", "-q", branch)
    assert len(_packs(repo)) >= 3
    assert _count(repo)["in-pack"] > _distinct(repo) or len(_packs(repo)) >= 3
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    assert len(_packs(repo)) <= 2, _packs(repo)
    assert _count(repo)["in-pack"] + _count(repo)["count"] == _distinct(repo)
    assert _git(repo, "cat-file", "-e", lost, check=False).returncode == 0


def _inv(entries):
    return [(f"p{i}", c, s) for i, (c, s) in enumerate(entries)]


@pytest.mark.parametrize("packs,loose,plan", [
    ([], (0, 0), "nothing"),
    ([], (55, 20_000), "roll"),
    ([], (55, 200 << 20), "size"),
    ([(900, 10_000)], (0, 0), "nothing"),
    ([(900, 10_000), (12, 300), (20, 900)], (0, 0), "roll"),
    ([(500, 1 << 30), (500, 1 << 30)], (0, 0), "size"),
    ([(1003, 1 << 20), (433, 1 << 19), (123, 1 << 18)], (0, 0), "nothing"),
    ([(1003, 1 << 30), (104, 140 << 20)], (0, 0), "nothing"),
    ([(100, 1 << 20), (43, 1 << 19), (30, 1 << 18)], (0, 0), "roll"),
])
def test_repack_plan(packs, loose, plan):
    mod = _lane_mod()
    assert mod._repack_plan(_inv(packs), *loose) == plan


def test_inventory_refuses_a_malformed_or_orphan_idx_and_sets_apart_cruft(tmp_path):
    mod = _lane_mod()
    repo = _bare(tmp_path)
    src = Src(tmp_path, repo)
    src.pack(2)
    src.pack(2)
    inv = mod._pack_inventory(repo)
    assert len(inv["packs"]) == 2 and inv["apart"] == []
    first = sorted((repo / "objects/pack").glob("pack-*.idx"))[0]
    first.with_suffix(".mtimes").write_bytes(b"")
    inv = mod._pack_inventory(repo)
    assert len(inv["packs"]) == 1 and len(inv["apart"]) == 1
    first.with_suffix(".mtimes").unlink()
    first.with_suffix(".pack").rename(tmp_path / "away.pack")
    assert mod._pack_inventory(repo) is None
    (tmp_path / "away.pack").rename(first.with_suffix(".pack"))
    first.chmod(0o644)
    first.write_bytes(b"\xfftOc\x00\x00\x00\x02")
    assert mod._pack_inventory(repo) is None


@pytest.mark.parametrize("shape", [[98, 41, 10], [98, 41, 28], [20, 20], [3, 6, 14, 30]])
def test_split_matches_installed_git(tmp_path, shape):
    mod = _lane_mod()
    repo = _bare(tmp_path)
    src = Src(tmp_path, repo)
    for files in shape:
        src.pack(files)
    inv = mod._pack_inventory(repo)
    rolled = {name for name, _c, _s in mod._geometric_split(inv["packs"])}
    before = {name for name, _c, _s in inv["packs"]}
    _git(repo, "repack", "-d", "-q", "--geometric=2")
    after = {p.stem for p in (repo / "objects/pack").glob("pack-*.idx")}
    if len(rolled) >= 2:
        assert before - after == rolled, (shape, inv, after)
    else:
        assert before - after <= rolled, (shape, inv, after)


def test_split_ignores_a_cruft_pack_like_git(tmp_path):
    mod = _lane_mod()
    repo = _bare(tmp_path)
    src = Src(tmp_path, repo)
    src.pack(20)
    src.pack(20, keep_ref=False)  # unreachable: goes to the cruft pack
    if _git(repo, "repack", "--cruft", "-d", "-q", check=False).returncode:
        pytest.skip("git without cruft packs")
    assert list((repo / "objects/pack").glob("*.mtimes"))
    src.pack(3)
    src.pack(3)
    inv = mod._pack_inventory(repo)
    assert len(inv["apart"]) == 1
    rolled = {n for n, _c, _s in mod._geometric_split(inv["packs"])}
    before = {n for n, _c, _s in inv["packs"]}
    cruft = inv["apart"][0][0]
    _git(repo, "repack", "-d", "-q", "--geometric=2")
    after = {p.stem for p in (repo / "objects/pack").glob("pack-*.idx")}
    assert cruft in after
    if len(rolled) >= 2:
        assert before - after == rolled


def test_duplicate_full_packs_are_left_for_the_host_step(tmp_path, monkeypatch):
    mod = _lane_mod()
    rroot = tmp_path / "root"
    rroot.mkdir()
    repo = rroot / "repo.git"
    _init_bare(tmp_path, repo)
    _git(repo, "config", "receive.unpackLimit", "1")
    src = Src(tmp_path, repo)
    src.pack(30, keep_ref=False)
    _git(src.wd, "push", "-q", str(repo), "HEAD:refs/lane/y/head")  # the same history again: no ref → full
    _git(repo, "update-ref", "-d", "refs/lane/y/head")
    (src.wd / "one").write_text("1")
    _git(src.wd, "add", "-A")
    _git(src.wd, "commit", "-q", "-m", "one")
    _git(src.wd, "push", "-q", str(repo), "HEAD:refs/lane/w/head")
    _git(repo, "update-ref", "-d", "refs/lane/w/head")
    before = _packs(repo)
    assert len(before) == 2
    monkeypatch.setattr(mod, "MAINTAIN_ROLL_MAX_BYTES", 100)
    assert mod._repack_plan(mod._pack_inventory(repo)["packs"], 0, 0) == "size"
    warning, inventory = mod._host_maintain(rroot, "full", None, None)
    assert warning is None and inventory["plan"] == "size"
    assert inventory["eligible"] == inventory["total"] == len(before)
    assert _packs(repo) == before


def _logging_shim(tmp_path, *, repack="", version=""):
    log = tmp_path / "git.log"
    body = (f'[ "$1" = -C ] && [ "$3" = repack ] && {{ echo repack >> {log}; {repack or ":"}; }}\n'
            + (f'[ "$1" = --version ] || [ "$3" = --version ] && {{ echo "git version {version}"; exit 0; }}\n'
               if version else ""))
    return _shim(tmp_path, body), log


def _maintainable(tmp_path):
    rroot = tmp_path / "root"
    rroot.mkdir()
    repo = rroot / "repo.git"
    _init_bare(tmp_path, repo)
    _git(repo, "config", "receive.unpackLimit", "1")
    src = Src(tmp_path, repo)
    src.pack(20)
    src.pack(2)
    src.pack(2)
    return rroot, repo


def test_a_failed_repack_backs_off_for_a_day(tmp_path, monkeypatch):
    mod = _lane_mod()
    rroot, _repo_ = _maintainable(tmp_path)
    shim, log = _logging_shim(tmp_path, repack="exit 1")
    monkeypatch.setenv("PATH", f"{shim}{os.pathsep}{os.environ['PATH']}")
    evicted = []
    monkeypatch.setattr(mod, "_keep_evict", lambda *a: evicted.append(a))
    warning, inventory = mod._host_maintain(rroot, "full", None, None)
    assert "exited 1" in warning and inventory["plan"] == "roll"
    backoff = rroot / "repo.maintain.backoff"
    assert backoff.exists()
    assert mod._host_maintain(rroot, "full", None, None) == (None, None)
    assert log.read_text().split() == ["repack"]
    old = time.time() - 25 * 3600
    os.utime(backoff, (old, old))
    warning, inventory = mod._host_maintain(rroot, "full", None, None)
    assert "exited 1" in warning and inventory["plan"] == "roll"
    assert log.read_text().split() == ["repack", "repack"]
    assert len(evicted) == 3


def test_a_held_maintenance_lock_skips_maintenance(tmp_path):
    import fcntl
    rig = Rig(tmp_path)
    _hook(rig)
    assert rig.run("true").returncode == 0
    repo = _repo(rig)
    for name in ("b1.txt", "b2.txt"):
        sha = _change(rig, name, name)
        _git(rig.proj, "push", "-q", str(repo), f"{sha}:refs/lane/x/head")
        _git(repo, "update-ref", "-d", "refs/lane/x/head")
    before = _packs(repo)
    assert len(before) >= 3
    with open(rig.rroot / "repo.maintain.lock", "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        assert rig.run("true").returncode == 0  # HEAD already on the host: its push adds no pack
        assert _packs(repo) == before
    assert rig.run("true").returncode == 0
    assert len(_packs(repo)) < len(before)


@pytest.mark.parametrize("case", ["timeout-full", "timeout-short", "no-budget", "no-deadline", "old-git"])
def test_maintenance_problems_are_warnings_not_the_verdict(tmp_path, monkeypatch, case):
    mod = _lane_mod()
    rroot, _repo_ = _maintainable(tmp_path)
    pidfile = tmp_path / "repack.pid"
    shim, log = _logging_shim(tmp_path, repack=f"echo $$ > {pidfile}; sleep 5" if case.startswith("timeout") else "",
                              version="2.31.0" if case == "old-git" else "")
    monkeypatch.setenv("PATH", f"{shim}{os.pathsep}{os.environ['PATH']}")
    evicted = []
    monkeypatch.setattr(mod, "_keep_evict", lambda *a: evicted.append(a))
    backoff = rroot / "repo.maintain.backoff"
    if case == "timeout-full":
        monkeypatch.setattr(mod, "MAINTAIN_TIMEOUT_S", 0.5)
        monkeypatch.setattr(mod, "MAINTAIN_MIN_BUDGET_S", 0.1)
        warning, inventory = mod._host_maintain(rroot, "full", None, None)
        assert "timed out" in warning and inventory["plan"] == "roll"
        assert backoff.exists()
    elif case == "timeout-short":
        monkeypatch.setattr(mod, "MAINTAIN_TIMEOUT_S", 2.0)
        monkeypatch.setattr(mod, "MAINTAIN_MIN_BUDGET_S", 0.1)
        warning, inventory = mod._host_maintain(rroot, "full", None, 30.6)
        assert "timed out" in warning and inventory["plan"] == "roll"
        assert not backoff.exists()
    elif case == "no-budget":
        assert mod._host_maintain(rroot, "full", None, 34.0) == (None, None)
        assert not log.exists() and not backoff.exists()
    elif case == "no-deadline":
        warning, inventory = mod._host_maintain(rroot, "full", None, None)
        assert warning is None and inventory["plan"] == "roll"
        assert log.read_text().split() == ["repack"]
    else:
        warning, inventory = mod._host_maintain(rroot, "full", None, None)
        assert warning is None and inventory["plan"] == "roll"
        assert not log.exists()
    assert len(evicted) == 1
    if case.startswith("timeout"):  # the repack's whole session is dead (a zombie is: Z/X)
        sid = pidfile.read_text().strip()
        deadline = time.monotonic() + 2.0
        while True:
            out = subprocess.run(["ps", "-o", "pid=,stat=", "-s", sid], capture_output=True, text=True).stdout
            alive = [ln for ln in out.splitlines() if ln.split()[1][0] not in "ZX"]
            if not alive or time.monotonic() > deadline:
                break
            time.sleep(0.1)
        assert not alive, out


def test_a_failing_repack_on_the_host_warns_and_measures(tmp_path):
    shim = _shim(tmp_path, '[ "$1" = -C ] && [ "$3" = repack ] && exit 1')
    rig = Rig(tmp_path, lane={"host_env": {"PATH": f"{shim}:/usr/local/bin:/usr/bin:/bin"},
                              "host_paths": [str(tmp_path)]})
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    assert "lane: ⚠ full: host repo maintenance" in r.stderr, r.stderr
    _found, malformed = flakes.lane_lines(r.stderr)
    assert malformed == 0


def test_timing_has_the_maintain_phase(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    argv = rig.lane_argv("true")
    argv[argv.index("--"):argv.index("--")] = ["--out", "out/run"]
    r = subprocess.run(argv, cwd=rig.proj, env=rig.env(), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    line = next(x for x in r.stderr.splitlines() if x.startswith("lane: timing "))
    fields = dict(w.split("=", 1) for w in line.split()[2:])
    assert float(fields["maintain"]) >= 0
    meta = json.loads((rig.proj / "out/run/.lane.json").read_text())
    assert meta["timing"]["maintain"] >= 0, meta


def test_busy_window_defer_does_no_maintenance(tmp_path):
    shim, log = _logging_shim(tmp_path)
    rig = Rig(tmp_path, lane={"busy_window": {"from": "02:30", "to": "05:00", "policy": "defer"},
                              "host_env": {"PATH": f"{shim}:/usr/local/bin:/usr/bin:/bin"},
                              "host_paths": [str(tmp_path)]},
              host_env={"PROCESS_LANE_CLOCK": "03:00"})
    r = rig.run("true")
    assert r.returncode == 75, r.stderr
    assert not log.exists()
    assert [x for x in _keep(rig) if x.endswith("/head")]


# ------------------------------------------------------------------ T4: doctor

def test_doctor_reports_the_host_repo_read_only(tmp_path):
    rig = Rig(tmp_path)
    r = rig.doctor()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "· host repo: 0 pack(s)" in r.stdout and "0 kept pair(s)" in r.stdout, r.stdout
    assert rig.run("true").returncode == 0

    def snapshot():
        return sorted((str(p.relative_to(rig.vm)), p.stat().st_mtime_ns) for p in rig.vm.rglob("*")
                      if "tmp" not in p.parts)

    before = snapshot()
    r = rig.doctor()
    out = r.stdout
    assert r.returncode == 0, out
    assert "1 kept pair(s)" in out, out
    assert "host repo above threshold" not in out and "repack -a" not in out, out
    assert snapshot() == before


def test_doctor_skips_the_repo_lines_without_a_bare_repo(tmp_path):
    rig = Rig(tmp_path)
    shutil.rmtree(_repo(rig))
    r = rig.doctor()
    assert "✗ bare repo" in r.stdout and "host repo:" not in r.stdout


def _doctor_inproc(rig, monkeypatch, capsys, mod):
    for k, v in rig.env().items():
        monkeypatch.setenv(k, v)
    for k in [k for k in os.environ if k.startswith("PROCESS_") and k not in rig.env()]:
        monkeypatch.delenv(k)
    monkeypatch.chdir(rig.proj)
    capsys.readouterr()
    rc = mod.cmd_doctor(argparse.Namespace(lane="full"), mod.config(rig.proj))
    return rc, capsys.readouterr().out


def _dup_packs(rig):
    repo = _no_autogc(_repo(rig))
    _git(repo, "config", "receive.unpackLimit", "1")
    for ref in ("refs/lane/d1/head", "refs/lane/d2/head"):
        _git(rig.proj, "push", "-q", str(repo), f"HEAD:{ref}")
        _git(repo, "update-ref", "-d", ref)
        if ref.endswith("d1/head"):
            _change(rig, "dup.txt", "dup")
    assert len(_packs(repo)) == 2


def test_doctor_hint_follows_the_plan(tmp_path, monkeypatch, capsys):
    mod = _lane_mod("lane_doctor_t")
    rig = Rig(tmp_path)
    _dup_packs(rig)
    monkeypatch.setattr(mod, "MAINTAIN_ROLL_MAX_BYTES", 100)
    rc, out = _doctor_inproc(rig, monkeypatch, capsys, mod)
    assert rc == 0, out
    assert "⚠ host repo above threshold (2 packs," in out and "--keep-unreachable" in out
    assert str(_repo(rig).resolve()) in out
    _git(_repo(rig), "repack", "-d", "-q", "--geometric=2")
    rc, out = _doctor_inproc(rig, monkeypatch, capsys, mod)
    assert "host repo above threshold" not in out and "repack -a" not in out, out


def test_doctor_gives_no_hint_on_a_geometric_progression(tmp_path, monkeypatch, capsys):
    """Plan D2, scaled 1003/433/123: git rolls nothing, so doctor names no step."""
    mod = _lane_mod("lane_doctor_geo_t")
    rig = Rig(tmp_path)
    _git(_no_autogc(_repo(rig)), "config", "receive.unpackLimit", "1")
    src = Src(tmp_path, _repo(rig))
    for files in (100, 41, 10):
        src.pack(files)
    assert len(_packs(_repo(rig))) == 3
    monkeypatch.setattr(mod, "MAINTAIN_ROLL_MAX_BYTES", 100)
    rc, out = _doctor_inproc(rig, monkeypatch, capsys, mod)
    assert "· host repo: 3 pack(s)" in out, out
    assert "host repo above threshold" not in out and "repack -a" not in out, out


@pytest.mark.parametrize("out", [
    '{"inventory": {"packs": [], "apart": []}, "loose": 0, "loose_bytes": 0, "pairs": [], "backoff_age": null}\n'
    "Warning: Permanently added 'h' to the list of known hosts.",
    '{"inventory": {"packs": [["p", "x", 1]], "apart": []}, "loose": 0, "loose_bytes": 0, "pairs": [], '
    '"backoff_age": null}',
    '{"inventory": {}, "loose": 0}',
    '{"loose": "3"}',
    "[1, 2]",
    "not json",
    "",
])
def test_doctor_repo_lines_never_raise(out):
    mod = _lane_mod()
    lines = mod._repo_lines(0, out, "/r/repo.git", "git version 2.47.3")
    assert lines and all(x.startswith("· host repo") for x in lines), lines
    assert ("0 pack(s)" in lines[0]) == out.startswith('{"inventory": {"packs": [], ')


@pytest.mark.parametrize("version", ["2.19.0", "2.20.0"])
def test_doctor_manual_repack_requires_git_2_20(tmp_path, monkeypatch, capsys, version):
    mod = _lane_mod("lane_doctor_old_t")
    shim, _log = _logging_shim(tmp_path, version=version)
    rig = Rig(tmp_path, lane={"host_env": {"PATH": f"{shim}:/usr/local/bin:/usr/bin:/bin"},
                              "host_paths": [str(tmp_path)]})
    _dup_packs(rig)
    monkeypatch.setattr(mod, "MAINTAIN_ROLL_MAX_BYTES", 100)
    _rc, out = _doctor_inproc(rig, monkeypatch, capsys, mod)
    assert "has no repack --geometric" in out, out
    assert "host repo above threshold" in out, out
    if version == "2.19.0":
        assert "manual repack needs git 2.20 or newer" in out, out
        assert "repack -a" not in out, out
    else:
        assert "manual repack needs git 2.20 or newer" not in out, out
        assert f"git -C {_repo(rig).resolve()} repack -a -d --keep-unreachable --write-bitmap-index" in out, out


def test_doctor_reports_an_active_back_off(tmp_path):
    rig = Rig(tmp_path)
    _backoff(rig, 3600)
    assert "maintenance backs off" in rig.doctor().stdout
    _backoff(rig, 25 * 3600)
    assert "maintenance backs off" not in rig.doctor().stdout


def test_doctor_peek_runs_under_the_probe_prefix(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        "import os\nopen(os.path.join(os.environ.get('HOME', '/nonexistent'), 'site-ran'), 'a').write('x')\n")
    rig = Rig(tmp_path, host_env={"PYTHONPATH": str(site)})
    r = rig.doctor()
    assert r.returncode == 0 and "· host repo: 0 pack(s)" in r.stdout, r.stdout
    assert not (rig.home / "site-ran").exists()
