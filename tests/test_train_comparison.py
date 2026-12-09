"""L-Z3 comparison decisions through the rendered CLI and offer entry."""
import datetime as dt
import errno
import json
import subprocess
import time
from pathlib import Path

import pytest

from _helpers import load_script
from test_train import _branch, _git, _main_commit, _origin_moves, _train, _with_origin
from test_train_boarding_strict import published_origin as published_origin


@pytest.fixture
def repo(render_git, tmp_path, monkeypatch):
    for name in ("PROCESS_TRAIN_HOME", "PROCESS_TRAIN_MIN", "PROCESS_TRAIN_MAX_WAIT_H"):
        monkeypatch.delenv(name, raising=False)
    return render_git(tmp_path / "repo", {"project_name": "comparison", "modules": {}})


def _module(repo):
    return load_script(repo / "scripts/process/train.py")


def _sha(repo, ref="HEAD"):
    return _git(repo, "rev-parse", ref).stdout.strip()


def _record(repo):
    return repo / ".git/process-train/comparison.jsonl"


def _rows(repo):
    return [json.loads(line) for line in _record(repo).read_text().splitlines()]


def _depart(repo, root=None, *, expected=0):
    result = _train(repo, "depart", "--root", str(repo if root is None else root))
    assert result.returncode == expected, result.stdout + result.stderr
    assert "comparison" in (result.stdout + result.stderr).lower()
    return result.stdout + result.stderr


def _home(repo, path, *, lock=True):
    _git(repo, "switch", "--detach")
    _git(repo, "worktree", "add", "-q", *(["--lock"] if lock else []), str(path), "main")
    return path


def test_depart_and_offer_record_comparison_decisions(repo, tmp_path, monkeypatch):
    _depart(repo)
    assert len(_rows(repo)) == 1
    empty = _rows(repo)[0]
    assert empty["kind"] == "comparison" and empty["trigger"] == {"kind": "depart"}
    assert dt.datetime.fromisoformat(empty["timestamp"]).utcoffset() == dt.timedelta(0)
    assert empty["base_sha"] == _sha(repo) and empty["candidates"] == []
    assert empty["would_depart"] is False and "nobody aboard" in empty["reason"]

    _branch(repo, "alpha", {"src/a": "a"})
    _with_origin(repo, tmp_path)
    tip = _sha(repo, "alpha")
    home = _home(repo, tmp_path / "home")
    monkeypatch.setenv("PROCESS_TRAIN_HOME", str(home))
    result = _module(repo).offer(repo, branch="alpha", tip=tip)
    assert result["state"] == "comparison" and "comparison" in result["reason"]
    empty, waiting = _rows(repo)
    assert waiting["trigger"] == {"kind": "offer", "branch": "alpha", "tip": tip}
    assert waiting["would_depart"] is False and "waiting" in waiting["reason"]

    monkeypatch.setenv("PROCESS_TRAIN_MAX_WAIT_H", "0")
    _depart(home, home / "scripts")
    assert len(_rows(repo)) == 3 and _rows(repo)[-1]["would_depart"] is True


def test_comparison_reuses_snapshot_and_eligibility(repo, tmp_path, monkeypatch):
    _branch(repo, "alpha", {"src/a": "a"})
    _branch(repo, "held", {"src/b": "b"})
    _branch(repo, "unfinished", {"src/c": "c"}, tier=2, reviewed=False)
    remote = _with_origin(repo, tmp_path)
    tip = _origin_moves(repo, "alpha", {"src/new": "origin tip"})
    line = json.dumps({"worker": "held", "state": "blocked", "epoch": int(time.time()),
                       "note": "held abroad"})
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=remote, input=line + "\n",
                          capture_output=True, text=True, check=True).stdout.strip()
    _git(remote, "update-ref", "refs/process/reports/comparison-other-host", blob)
    train = _module(repo)
    real = train._snapshot
    snapshots = []

    def snapshot(*args, **kwargs):
        result = real(*args, **kwargs)
        snapshots.append(result)
        return result

    monkeypatch.setattr(train, "_snapshot", snapshot)
    assert train.main(["depart", "--root", str(repo)]) == 0
    row, = _rows(repo)
    assert len(snapshots) == 1 and row["base_sha"] == snapshots[0].base_sha
    board = {c["branch"]: c for c in row["candidates"]}
    assert board["alpha"]["eligible"] and board["alpha"]["sha"] == tip
    assert not board["held"]["eligible"] and "held abroad" in str(board["held"]["reasons"])
    assert not board["unfinished"]["eligible"]


def test_offer_checks_origin_pin_without_adding_passengers(repo, tmp_path, monkeypatch):
    _branch(repo, "remote-only", {"src/a": "a"})
    _with_origin(repo, tmp_path)
    old = _sha(repo, "remote-only")
    tip = _origin_moves(repo, "remote-only", {"src/new": "new"})
    _git(repo, "branch", "-D", "remote-only")
    train = _module(repo)
    for branch, invalid in (("remote-only", old), ("remote-only", tip[:12]),
                            ("remote-only", None), ("", tip), ("unknown", tip)):
        result = train.offer(repo, branch=branch, tip=invalid)
        assert result["state"] == "refused" and "comparison" in result["reason"]
        assert not _record(repo).exists()

    assert train.offer(repo, branch="remote-only", tip=tip)["state"] == "comparison"
    assert _rows(repo)[0]["candidates"] == []
    assert _rows(repo)[0]["trigger"]["tip"] == tip

    # No configured origin: stale tracking refs alone cannot verify the pin.
    _git(repo, "config", "--remove-section", "remote.origin")
    assert train.offer(repo, branch="remote-only", tip=tip)["state"] == "refused"
    assert len(_rows(repo)) == 1


def test_offer_accepts_a_string_checkout(repo, tmp_path):
    _branch(repo, "alpha", {"src/a": "a"})
    _with_origin(repo, tmp_path)
    tip = _sha(repo, "alpha")
    assert _module(repo).offer(str(repo), branch="alpha", tip=tip)["state"] == "comparison"
    assert [row["trigger"] for row in _rows(repo)] == [{"kind": "offer", "branch": "alpha", "tip": tip}]


@pytest.mark.parametrize("root", ["", "  "])
def test_depart_refuses_a_blank_explicit_root(repo, root):
    (repo / root).mkdir(exist_ok=True)
    assert "empty" in _depart(repo, root, expected=2)
    assert not _record(repo).exists()


@pytest.mark.parametrize("root", [None, "", "  "])
def test_offer_refuses_an_invalid_caller_root(repo, monkeypatch, root):
    monkeypatch.chdir(repo)
    result = _module(repo).offer(root, branch="alpha", tip="a" * 40)
    assert result["state"] == "refused" and "checkout" in result["reason"]
    assert not _record(repo).exists()


def test_path_holds_change_only_the_comparison_board(repo, monkeypatch):
    _main_commit(repo, {"Migration/old": "renamed", "src/other": "renamed too"}, "base files")
    _branch(repo, "held", {"src/old": "renamed", "Secrets/other": "renamed too",
                           "pkg/sEcReT/key": "key", "MiGrAtIoNs/new": "sql"},
            delete=("Migration/old", "src/other"))
    # Gitlinks can be present without a local submodule checkout.
    _git(repo, "switch", "held")
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{_sha(repo, 'main')},pkg/DATA/vendor")
    _git(repo, "commit", "-qm", "add gitlink")
    _git(repo, "switch", "main")
    _branch(repo, "safe", {"src/metadata/file": "ok", "src/migration.txt": "ok"})
    monkeypatch.setenv("PROCESS_TRAIN_MIN", "2")
    train = _module(repo)
    _depart(repo)
    row, = _rows(repo)
    board = {c["branch"]: c for c in row["candidates"]}
    assert board["safe"]["eligible"]
    assert board["held"]["eligible"] is False
    assert set(board["held"]["would_hold"]) == {
        "Migration/old", "Secrets/other", "pkg/sEcReT/key", "MiGrAtIoNs/new", "pkg/DATA/vendor",
    }
    assert "would hold" in str(board["held"]["reasons"])
    assert not row["would_depart"] and "1 aboard" in row["reason"]
    ordinary = train.plan(repo, min_candidates=2, max_wait_hours=4)
    assert ordinary["ready"] and all(c["eligible"] for c in ordinary["candidates"])


@pytest.mark.parametrize("as_error", [True, False])
def test_unreadable_paths_refuse_without_a_row(repo, monkeypatch, capsys, as_error):
    _branch(repo, "alpha", {"src/a": "a"})
    train = _module(repo)

    def fail_paths(root, tip, *, base, strict, no_renames):
        assert (root, tip, base, strict, no_renames) == (repo, _sha(repo, "alpha"), _sha(repo), True, True)
        if as_error:
            raise train._review.GitReadError("cannot read comparison paths")
        return None

    monkeypatch.setattr(train._review, "paths_in_flight", fail_paths)
    assert train.main(["depart", "--root", str(repo)]) == 2
    assert "paths" in capsys.readouterr().err
    assert not _record(repo).exists()


@pytest.mark.parametrize("status,busy", [
    ("scoped: held by pid 12 — pre-push\nfull: free", None),
    ("full: 1/2 slots busy — slot 0: free; slot 1: held by pid ? — unknown holder", "slot 1"),
    ("gpu: held by pid 12 — render", "gpu"),
    ("scoped: free\nprüfung: held by pid 12 — render", "prüfung"),
])
def test_comparison_reuses_lane_busy_diagnosis(repo, monkeypatch, status, busy):
    _branch(repo, "alpha", {"src/a": "a"})
    (repo / "scripts/lane.py").write_text(f"print({status!r})\n")
    monkeypatch.setenv("PROCESS_TRAIN_MIN", "1")
    monkeypatch.setenv("PROCESS_LANE_HELD", '["full"]')
    _depart(repo)
    row, = _rows(repo)
    assert row["would_depart"] is (busy is None)
    if busy:
        assert row["reason"] == "lane busy: " + status.splitlines()[-1] and busy in row["reason"]


@pytest.mark.parametrize("problem, diagnostic", [
    ("wrong-branch", "on main"), ("unlocked", "locked"), ("declared", "train_worktree"),
    ("detached-main", "on main"), ("invalid-root", "checkout"), ("wrong-project", "same project"),
    ("bad-home", "PROCESS_TRAIN_HOME"), ("empty-home", "PROCESS_TRAIN_HOME"),
    ("live-override", "GIT_WORK_TREE"), ("train-override", "GIT_DIR"),
    ("report-override", "GIT_COMMON_DIR"), ("bad-min", "PROCESS_TRAIN_MIN"),
    ("bad-wait", "PROCESS_TRAIN_MAX_WAIT_H"), ("nonfinite-wait", "PROCESS_TRAIN_MAX_WAIT_H"),
    ("origin-list", "remotes"), ("branch-fetch", "branches from origin"),
    ("report-fetch", "published reports"), ("ref-list", "for-each-ref"),
    ("invalid-base", "base"), ("common-dir", "common dir"),
    ("lane-exit", "lane status"), ("lane-timeout", "lane status"),
    ("lane-garbage", "lane status"), ("lane-mixed", "lane status"), ("red-read", "red ledger"),
    ("lock-open", "train.lock"), ("lock-io", "lock I/O"),
])
def test_unverified_inputs_refuse_without_a_row(repo, tmp_path, monkeypatch, capsys, problem, diagnostic):
    train = _module(repo)
    root = repo
    if problem == "wrong-branch":
        _git(repo, "switch", "-c", "different")
    elif problem == "detached-main":
        _git(repo, "switch", "--detach")
    elif problem == "unlocked":
        root = _home(repo, tmp_path / "home", lock=False)
    elif problem == "invalid-root":
        root = tmp_path / "missing"
    elif problem == "declared":
        _main_commit(repo, {"docs/process/testing.local.json": '{"train_worktree":true}'}, "declare home")
    elif problem == "wrong-project":
        _git(repo, "clone", "-q", str(repo), str(tmp_path / "other"))
        monkeypatch.setenv("PROCESS_TRAIN_HOME", str(tmp_path / "other"))
    elif problem in {"bad-home", "empty-home"}:
        monkeypatch.setenv("PROCESS_TRAIN_HOME", str(tmp_path / "missing") if problem == "bad-home" else "")
    elif problem == "live-override":
        monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    elif problem in {"train-override", "report-override"}:
        env = train._GIT_ENV if problem == "train-override" else train._report._GIT_ENV
        key = "GIT_DIR" if problem == "train-override" else "GIT_COMMON_DIR"
        monkeypatch.setitem(env, key, str(repo / ".git"))
    elif problem in {"bad-min", "bad-wait", "nonfinite-wait"}:
        key = "PROCESS_TRAIN_MIN" if problem == "bad-min" else "PROCESS_TRAIN_MAX_WAIT_H"
        monkeypatch.setenv(key, {"bad-min": "0", "bad-wait": "-1", "nonfinite-wait": "nan"}[problem])
    elif problem == "branch-fetch":
        _with_origin(repo, tmp_path).rename(tmp_path / "gone")
    elif problem == "report-fetch":
        _with_origin(repo, tmp_path)
        monkeypatch.setattr(train._report, "fetch_reports", lambda _: False)
    elif problem in {"origin-list", "ref-list", "invalid-base", "common-dir"}:
        git = train._git
        git_bytes = train._git_bytes
        base = _sha(repo)

        def failing_git(root, *args, **kwargs):
            if ((problem == "origin-list" and args == ("remote",))
                    or (problem == "ref-list" and args[0] == "for-each-ref")
                    or (problem == "invalid-base" and args[-1] == f"{base}^{{commit}}")):
                return subprocess.CompletedProcess(args, 128, "", "")
            return git(root, *args, **kwargs)

        monkeypatch.setattr(train, "_git", failing_git)
        if problem == "common-dir":
            monkeypatch.setattr(train, "_git_bytes", lambda root, *args:
                                None if "--git-common-dir" in args else git_bytes(root, *args))
    elif problem.startswith("lane-"):
        _branch(repo, "alpha", {"src/a": "a"})
        script = repo / "scripts/lane.py"
        output = {"lane-garbage": "full: freedom unknown",
                  "lane-mixed": "scoped: free\nfull: error probing lock"}
        script.write_text(f"print({output.get(problem, 'full: free')!r})\n")
        monkeypatch.setenv("PROCESS_TRAIN_MIN", "1")
        if problem == "lane-exit":
            with script.open("a") as out:
                out.write("raise SystemExit(2)\n")
        elif problem == "lane-timeout":
            run = subprocess.run

            def time_out_lane(argv, **kwargs):
                if str(script) in argv:
                    raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
                return run(argv, **kwargs)

            monkeypatch.setattr(subprocess, "run", time_out_lane)
    elif problem == "red-read":
        _branch(repo, "alpha", {"src/a": "a"})
        def unreadable(_):
            raise PermissionError("cannot read red ledger")
        monkeypatch.setattr(train._tower, "red_gates", unreadable)
    elif problem == "lock-open":
        _record(repo).parent.mkdir()
        (_record(repo).parent / "train.lock").mkdir()
    elif problem == "lock-io":
        fcntl = pytest.importorskip("fcntl")
        def broken_lock(*_):
            raise OSError(errno.EIO, "lock I/O error")
        monkeypatch.setattr(fcntl, "flock", broken_lock)

    if problem in {"wrong-project", "bad-home", "empty-home"}:
        result = train.offer(root, branch="alpha", tip="a" * 40)
        assert result["state"] == "refused" and diagnostic in result["reason"]
    else:
        assert train.main(["depart", "--root", str(root)]) == 2
        assert diagnostic in capsys.readouterr().err
    assert not _record(repo).exists()


def test_depart_and_offer_share_the_train_lock_and_record(repo, tmp_path, monkeypatch):
    _branch(repo, "alpha", {"src/a": "a"})
    _with_origin(repo, tmp_path)
    train = _module(repo)
    tip = _sha(repo, "alpha")
    home = _home(repo, tmp_path / "home")
    monkeypatch.setenv("PROCESS_TRAIN_HOME", str(home))
    with train._TrainLock(repo):
        assert "lock" in _depart(home, expected=75)
        answer = train.offer(repo, branch="alpha", tip=tip)
        assert answer["state"] == "refused" and "lock" in answer["reason"]
        assert not _record(repo).exists()
    _depart(home)
    assert train.offer(repo, branch="alpha", tip=tip)["state"] == "comparison"
    assert [r["trigger"]["kind"] for r in _rows(repo)] == ["depart", "offer"]


@pytest.mark.parametrize("problem", ["json", "shape", "nan", "infinity", "offer-extra", "unreadable", "replace"])
def test_record_failures_preserve_existing_bytes(repo, monkeypatch, capsys, problem):
    _depart(repo)
    path = _record(repo)
    if problem in {"json", "shape"}:
        with path.open("ab") as out:
            out.write(b'{"kind":\n' if problem == "json" else b'{"kind":"comparison"}\n')
    elif problem in {"nan", "infinity", "offer-extra"}:
        row, = _rows(repo)
        if problem == "offer-extra":
            row["trigger"] = {"kind": "offer", "branch": "alpha", "tip": _sha(repo), "extra": "unexpected"}
        else:
            row["extra"] = float(problem)
        path.write_text(json.dumps(row) + "\n")
    previous = path.read_bytes()
    train = _module(repo)
    with monkeypatch.context() as patch:
        if problem == "unreadable":
            read = train.os.open
            def reject_read(file, *args, **kwargs):
                if file == path:
                    raise PermissionError("record is unreadable")
                return read(file, *args, **kwargs)
            patch.setattr(train.os, "open", reject_read)
        elif problem == "replace":
            def reject_replace(src, dest):
                assert Path(dest) == path and Path(src).parent == path.parent
                raise OSError("replacement failed")
            patch.setattr(train.os, "replace", reject_replace)
        assert train.main(["depart", "--root", str(repo)]) == 2
        assert "comparison" in capsys.readouterr().err
    assert path.read_bytes() == previous
    assert set(f.name for f in path.parent.iterdir()) == {"comparison.jsonl", "train.lock"}


def test_comparison_has_no_execution_or_gate_side_effects(repo, tmp_path, monkeypatch):
    _branch(repo, "alpha", {"src/a": "a"})
    remote = _with_origin(repo, tmp_path)
    _git(repo, "config", "--add", "remote.origin.fetch", "+refs/heads/alpha:refs/heads/local-copy")
    monkeypatch.setenv("PROCESS_TRAIN_MIN", "1")
    git = repo / ".git"
    files = [git / "index", git / "process-train/phases.jsonl", git / "process-train/last-hold.txt",
             git / "process-red-ledger", git / "process-certificates/evidence"]
    for path in files[1:]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"old {path.name}\n" if path.name != "process-red-ledger" else "")
    before = [path.read_bytes() for path in files]
    refs = _git(repo, "show-ref", "--heads").stdout
    origin_refs = _git(remote, "show-ref").stdout
    worktrees = _git(repo, "worktree", "list", "--porcelain").stdout
    train = _module(repo)

    def forbidden(*args, **kwargs):
        pytest.fail("comparison called a manual train entry point")

    for name in ("plan", "run", "build_train", "_run_batch", "_cleanup", "_load_train_config"):
        monkeypatch.setattr(train, name, forbidden)
    assert train.main(["depart", "--root", str(repo)]) == 0
    tip = _sha(repo, "alpha")
    assert train.offer(repo, branch="alpha", tip=tip)["state"] == "comparison"
    assert before == [path.read_bytes() for path in files]
    assert _git(repo, "show-ref", "--heads").stdout == refs
    assert _git(remote, "show-ref").stdout == origin_refs
    assert _git(repo, "worktree", "list", "--porcelain").stdout == worktrees
    assert all(row["would_depart"] for row in _rows(repo))


def test_published_origin_pointer_records_the_exact_comparison_tip(published_origin):
    """O AC-4: comparison keeps the pinned SHA and the origin pointer's reason."""
    root, _, _, branch, publish = published_origin
    _, _, tip = publish()
    _depart(root)
    row, = _rows(root)[0]["candidates"]
    assert row["branch"] == branch and row["sha"] == tip
    assert row["eligible"] and f"origin pass at {tip[:12]}" in row["reasons"]
