"""Owner arming and its comparison evidence through the rendered train."""
import datetime as dt
import json
from types import SimpleNamespace

import pytest

from test_train import _git, _main_commit, _with_origin
from test_train_comparison import _module, _record, _sha, repo as repo  # noqa: F401


def _evidence(repo, now, *, span=7, latest=None):
    base = _sha(repo)
    rows = [
        {"kind": "comparison", "timestamp": (now - dt.timedelta(days=day)).isoformat(),
         "base_sha": base, "trigger": {"kind": "depart"}, "reason": "waiting",
         "would_depart": False, "candidates": []}
        for day in range(span, 0, -1)
    ]
    rows.append({**rows[-1], "timestamp": (latest or now).isoformat()})
    return rows


def _write(repo, rows):
    path = _record(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def _owner(monkeypatch, callback=lambda _: "arm"):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", callback)


@pytest.mark.parametrize("problem", [
    "short", "few-dates", "bad-row", "future", "stale-offer", "expired-after-prompt",
    "rewired-after-prompt", "preboard", "split-origin", "multiple-push", "rewrite", "truncated",
])
def test_arm_requires_current_departure_week(repo, tmp_path, monkeypatch, capsys, problem):
    if problem == "preboard":
        _main_commit(repo, {"docs/process/testing.local.json":
                           '{"merge_suite":"make test","preboard":["true"]}'}, "configure preboard")
    remote = _with_origin(repo, tmp_path)
    now = dt.datetime.now(dt.timezone.utc)
    rows = _evidence(repo, now - dt.timedelta(minutes=1))
    moved = tmp_path / "another.git"
    if problem == "short":
        rows = _evidence(repo, now, span=6)
    elif problem == "few-dates":
        rows = rows[::7]
    elif problem == "bad-row":
        rows[0]["candidates"] = [{}]
    elif problem == "future":
        rows[-1]["timestamp"] = (now + dt.timedelta(hours=1)).isoformat()
    elif problem == "stale-offer":
        rows = rows[:-1]  # the previous dates remain, but the latest is over a day old
        rows.append({**rows[-1], "timestamp": now.isoformat(),
                     "trigger": {"kind": "offer", "branch": "alpha", "tip": _sha(repo)}})
    elif problem == "rewired-after-prompt":
        _git(tmp_path, "init", "--bare", str(moved))
    elif problem == "split-origin":
        _git(repo, "remote", "set-url", "--push", "origin", "https://example.test/other")
    elif problem == "multiple-push":
        _git(repo, "remote", "set-url", "--add", "--push", "origin", str(remote))
        _git(repo, "remote", "set-url", "--add", "--push", "origin", str(remote))
    elif problem == "rewrite":
        _git(repo, "config", f"url.{remote}.insteadOf", "alias:")
        _git(repo, "remote", "set-url", "origin", "alias:")
    path = _write(repo, rows)
    if problem == "truncated":
        path.write_bytes(path.read_bytes().rstrip(b"\n"))
    previous = path.read_bytes()
    train = _module(repo)
    prompted = []

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now + (dt.timedelta(days=1) if prompted and problem == "expired-after-prompt"
                          else dt.timedelta())

    monkeypatch.setattr(train, "_dt", SimpleNamespace(datetime=Clock, timedelta=dt.timedelta,
                                                       timezone=dt.timezone))

    def confirm(_):
        prompted.append(True)
        if problem == "rewired-after-prompt":
            _git(repo, "remote", "set-url", "origin", str(moved))
        return "arm"

    _owner(monkeypatch, confirm)
    assert train.main(["arm", "--root", str(repo), "--why", "week checked"]) == 2
    assert bool(prompted) == (problem in {"expired-after-prompt", "rewired-after-prompt"})
    assert "refused" in capsys.readouterr().err
    assert path.read_bytes() == previous
    assert not path.with_name("train-arm.json").exists()


def test_arm_state_and_disarm(repo, tmp_path, monkeypatch, capsys):
    _with_origin(repo, tmp_path)
    now = dt.datetime.now(dt.timezone.utc)
    path = _write(repo, _evidence(repo, now - dt.timedelta(minutes=1))).with_name("train-arm.json")
    train = _module(repo)
    arm = ["arm", "--root", str(repo)]
    assert train.main([*arm, "--status"]) == 1
    assert train.main([*arm, "--why", "week checked"]) == 2
    _owner(monkeypatch)
    assert train.main([*arm, "--why", "  "]) == 2
    assert train.main([*arm, "--why", "week checked"]) == 0
    first = json.loads(path.read_text())
    assert train.main([*arm, "--why", "confirmed again"]) == 0
    second = json.loads(path.read_text())
    assert second["generation"] != first["generation"]
    assert train.main([*arm, "--status"]) == 0
    assert "confirmed again" in capsys.readouterr().out

    linked, clone = tmp_path / "linked", tmp_path / "clone"
    _git(repo, "worktree", "add", "--detach", str(linked))
    _git(repo, "clone", "-q", str(repo), str(clone))
    assert train.arm_state(linked)["state"] == "armed" and train.arm_hold(linked)
    assert train.arm_state(clone)["state"] == "off" and not train.arm_hold(clone)
    for payload in [
        b"{", b"x" * (64 * 1024 + 1),
        json.dumps({**second, "timestamp": (now + dt.timedelta(hours=1)).isoformat()}).encode(),
    ]:
        path.write_bytes(payload)
        assert train.arm_state(repo)["state"] == "unknown" and train.arm_hold(repo)

    path.unlink()
    path.symlink_to(tmp_path / "missing")
    assert train.arm_state(repo)["state"] == "unknown"
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with train._TrainLock(repo):
        assert train.main(["disarm", "--root", str(linked), "--why", "owner pause"]) == 0
    assert train.main([*arm, "--status"]) == 1
    assert train.arm_state(linked)["reason"] == "owner pause"
    assert train.main(["depart", "--root", str(repo), "--allow-armed"]) == 0
    _owner(monkeypatch)
    assert train.main([*arm, "--why", "resume"]) == 0
    assert train.arm_state(repo)["generation"] != second["generation"]
    path.write_text(json.dumps(second))

    def reject_replace(_source, _destination):
        raise PermissionError("write blocked")

    monkeypatch.setattr(train.os, "replace", reject_replace)
    assert train.main(["disarm", "--root", str(repo)]) == 0
    assert train.arm_state(repo)["state"] == "off"


def test_arm_status_refuses_out_of_range_evidence(repo, capsys):
    path = _record(repo).with_name("train-arm.json")
    path.parent.mkdir()
    now = dt.datetime.now(dt.timezone.utc)
    path.write_text(json.dumps({
        "v": 1, "mode": "armed", "timestamp": "0001-01-01T00:00:00+00:00",
        "reason": "week checked", "generation": "a" * 32, "endpoint_digest": "b" * 64,
        "evidence": {"first": (now - dt.timedelta(days=7)).isoformat(),
                     "last": now.isoformat(), "dates": 8, "rows": 8},
    }))
    train = _module(repo)
    assert train.main(["arm", "--root", str(repo), "--status"]) == 1
    assert "unknown" in capsys.readouterr().out


def test_comparison_rollover_preserves_week_and_refuses_oversized_input(repo, monkeypatch):
    train = _module(repo)
    now = dt.datetime.now(dt.timezone.utc)
    rows = _evidence(repo, now - dt.timedelta(minutes=20))
    rows.extend({**rows[-1], "timestamp": (now - dt.timedelta(minutes=minute)).isoformat()}
                for minute in range(18, 0, -2))
    path = _write(repo, rows)
    # Force turnover without a giant test fixture, and retain today's first row and new latest row.
    monkeypatch.setattr(train, "COMPARISON_MAX_BYTES", path.stat().st_size + 100)
    assert train.main(["depart", "--root", str(repo)]) == 0
    retained = [json.loads(line) for line in path.read_text().splitlines()]
    assert retained[:8] == rows[:8]
    assert len(retained) <= len(rows)
    previous = path.read_bytes()
    monkeypatch.setattr(train, "COMPARISON_MAX_BYTES", len(previous) - 1)
    assert train.main(["depart", "--root", str(repo)]) == 2
    assert path.read_bytes() == previous


def test_comparison_refusal_preserves_mandatory_anchors_and_symlink(repo, tmp_path, monkeypatch):
    train = _module(repo)
    now = dt.datetime.now(dt.timezone.utc)
    path = _write(repo, _evidence(repo, now - dt.timedelta(minutes=1)))
    previous = path.read_bytes()
    monkeypatch.setattr(train, "COMPARISON_MAX_BYTES", len(previous))
    assert train.main(["depart", "--root", str(repo)]) == 2
    assert path.read_bytes() == previous

    target = tmp_path / "other.jsonl"
    path.rename(target)
    path.symlink_to(target)
    assert train.main(["depart", "--root", str(repo)]) == 2
    assert path.is_symlink() and target.read_bytes() == previous


def test_arm_lock_errors_and_double_disarm_failure_refuse(repo, tmp_path, monkeypatch, capsys):
    import errno

    _with_origin(repo, tmp_path)
    now = dt.datetime.now(dt.timezone.utc)
    path = _write(repo, _evidence(repo, now - dt.timedelta(minutes=1))).with_name("train-arm.json")
    train = _module(repo)
    _owner(monkeypatch)

    def broken_lock(self):
        try:
            raise OSError(errno.ENOSYS, "locking unsupported")
        except OSError as cause:
            raise train._TrainBusy("lock failed") from cause

    monkeypatch.setattr(train._TrainLock, "__enter__", broken_lock)
    assert train.main(["arm", "--root", str(repo), "--why", "week checked"]) == 2
    assert "locking unsupported" in capsys.readouterr().err
    assert not path.exists()
    monkeypatch.undo()

    _owner(monkeypatch)
    assert train.main(["arm", "--root", str(repo), "--why", "week checked"]) == 0

    def reject(*_args, **_kwargs):
        raise PermissionError("write blocked")

    monkeypatch.setattr(train.os, "replace", reject)
    monkeypatch.setattr(type(path), "unlink", reject)
    assert train.main(["disarm", "--root", str(repo)]) == 2
    assert "refused" in capsys.readouterr().err


def test_arm_unknown_reason_is_never_blank(repo, monkeypatch):
    train = _module(repo)

    def silent(_path):
        raise ValueError("")

    import sys

    monkeypatch.setattr(sys.modules["test_select"], "_read_state", silent)
    state = train.arm_state(repo)
    assert state == {"state": "unknown", "reason": "ValueError"}
    (finding,) = train.arm_findings(repo)
    assert finding["kind"] == "train-arm-unknown" and finding["severity"] == "high" and finding["because"]


@pytest.mark.parametrize(("url", "accepted"), [
    ("https://example.test/repo.git", True),
    ("ssh://git@example.test/repo.git", True),
    ("ssh://example.test:2222/repo.git", True),
    ("https://user@example.test/repo.git", False),
    ("https://user:secret@example.test/repo.git", False),
    ("ssh://git:secret@example.test/repo.git", False),
    ("https://example.test/repo.git?x=1", False),
    ("https://example.test/repo.git#frag", False),
    ("ssh://-oProxyCommand=evil/repo", False),
    ("ssh://-evil@example.test/repo", False),
    ("ssh://@example.test/repo", False),
    ("git@example.test:repo.git", False),
    ("relative/path", False),
])
def test_armed_origin_accepts_only_direct_endpoints(repo, url, accepted):
    _git(repo, "remote", "add", "origin", url)
    train = _module(repo)
    if accepted:
        assert train._armed_origin(repo) == url
    else:
        with pytest.raises(ValueError):
            train._armed_origin(repo)


@pytest.mark.parametrize("setup", ["helper", "symlinked local", "integration name"])
def test_armed_origin_refuses_helpers_links_and_other_integration_names(repo, tmp_path, monkeypatch, setup):
    remote = _with_origin(repo, tmp_path)
    train = _module(repo)
    if setup == "helper":
        _git(repo, "config", "remote.origin.vcs", "customhelper")
        with pytest.raises(ValueError, match="helper"):
            train._armed_origin(repo)
        return
    if setup == "symlinked local":
        link = tmp_path / "link.git"
        link.symlink_to(remote)
        _git(repo, "remote", "set-url", "origin", str(link))
        with pytest.raises(ValueError):
            train._armed_origin(repo)
        return
    _write(repo, _evidence(repo, dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)))
    _git(repo, "branch", "-m", "main", "develop")
    _git(repo, "push", "-q", "origin", "develop")
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "remote", "set-head", "origin", "develop")
    _git(repo, "branch", "-q", "--set-upstream-to=origin/develop", "develop")
    _owner(monkeypatch)
    assert train.main(["arm", "--root", str(repo), "--why", "week checked"]) == 2
    assert not _record(repo).with_name("train-arm.json").exists()
