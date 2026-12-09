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


def _armed_module(repo, monkeypatch):
    return _module(repo)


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
    train = _armed_module(repo, monkeypatch)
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
    train = _armed_module(repo, monkeypatch)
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
    train = _armed_module(repo, monkeypatch)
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
    train = _armed_module(repo, monkeypatch)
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
    train = _armed_module(repo, monkeypatch)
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
    train = _armed_module(repo, monkeypatch)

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
    train = _armed_module(repo, monkeypatch)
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


def test_arm_writes_a_generation_and_departure_needs_the_standalone_guard(repo, tmp_path, monkeypatch, capsys):
    """With T4 in the build, arming works; a project without the standalone guard stays manual."""
    import sys

    (repo / "docs/process/testing.local.json").write_text(json.dumps({"merge_suite": sys.executable, "stacks": {}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "suite")
    _with_origin(repo, tmp_path)
    path = _write(repo, _evidence(repo, dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)))
    train = _module(repo)
    _owner(monkeypatch)
    assert train.main(["arm", "--root", str(repo), "--why", "week checked"]) == 0
    state = train.arm_state(repo)
    assert state["state"] == "armed" and len(state["generation"]) == 32
    assert train.main(["arm", "--root", str(repo), "--status"]) == 0
    before = path.read_bytes()
    assert train.main(["depart", "--allow-armed", "--root", str(repo)]) == 2
    assert "standalone pre-push guard" in capsys.readouterr().err
    assert path.read_bytes() == before  # refused before any attempt: no row


def _armed(repo, remote):
    """A hand-written armed decision bound to this origin endpoint."""
    import hashlib

    now = dt.datetime.now(dt.timezone.utc)
    path = _record(repo).with_name("train-arm.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "v": 1, "mode": "armed", "timestamp": now.isoformat(), "reason": "week checked",
        "generation": "c" * 32, "endpoint_digest": hashlib.sha256(str(remote).encode()).hexdigest(),
        "evidence": {"first": (now - dt.timedelta(days=8)).isoformat(),
                     "last": (now - dt.timedelta(hours=1)).isoformat(), "dates": 8, "rows": 8},
    }))
    return path


def _review(branch, started=1):
    session = {key: None for key in ("branch", "started", "phase", "issue", "worktree", "pid", "pid_start",
                                     "tmux_window", "evidence", "plan_review", "quick")}
    return {"session": {**session, "branch": branch, "started": started, "phase": "review", "issue": 1},
            "work": branch, "attestation": [["work", branch], ["head", "f" * 40]]}


def _armed_rows(repo):
    path = _record(repo)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_armed_offer_pins_current_review(repo, tmp_path):
    """AC-3: one idempotent boarding at the exact tip; every unproven input refuses without a row."""
    remote = _with_origin(repo, tmp_path)
    tip, alpha = _attested(repo, "alpha", {"src/a": "a"})
    beta_tip, beta = _attested(repo, "beta", {"src/b": "b"})
    _armed(repo, remote)
    train = _module(repo)

    for review in (None, {"session": {}, "work": "alpha", "attestation": []}, beta, _review("alpha")):
        result = train.offer(repo, branch="alpha", tip=tip, review=review)
        assert result["state"] == "refused", result
    assert _armed_rows(repo) == []

    result = train.offer(repo, branch="alpha", tip=tip, review=alpha)
    assert result == {"state": "offered", "outcome": "boarded", "reason": "boarded at its attested tip"}
    assert train.offer(repo, branch="alpha", tip=tip, review=alpha) == result
    (row,) = _armed_rows(repo)
    assert row["kind"] == "boarded" and row["trigger"] == {"kind": "offer", "branch": "alpha", "tip": tip}
    assert row["generation"] == "c" * 32 and row["review"] == alpha

    # A malformed local report refuses the whole decision without a row.
    reports = train._report.reports_path(repo)
    saved = reports.read_bytes() if reports.exists() else None
    with reports.open("a") as stream:
        stream.write("{not json\n")
    assert train.offer(repo, branch="beta", tip=beta_tip, review=beta)["state"] == "refused"
    assert len(_armed_rows(repo)) == 1
    if saved is None:
        reports.unlink()
    else:
        reports.write_bytes(saved)

    # A moved local head, an origin-only branch and a changed endpoint refuse.
    _git(repo, "checkout", "-q", "beta")
    (repo / "src/b2").write_text("b2")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "local only")
    _git(repo, "checkout", "-q", "main")
    assert _sha(repo, "origin/beta") == beta_tip
    assert train.offer(repo, branch="beta", tip=beta_tip, review=beta)["state"] == "refused"
    _git(repo, "branch", "-D", "beta")
    assert train.offer(repo, branch="beta", tip=beta_tip, review=beta)["state"] == "refused"
    moved = tmp_path / "moved.git"
    _git(repo, "clone", "-q", "--bare", str(remote), str(moved))
    _git(repo, "remote", "set-url", "origin", str(moved))
    assert train.offer(repo, branch="alpha", tip=tip, review=alpha)["state"] == "refused"
    assert len(_armed_rows(repo)) == 1

    # A malformed armed row invalidates every later armed decision and keeps the bytes.
    _git(repo, "remote", "set-url", "origin", str(remote))
    path = _record(repo)
    path.write_text(path.read_text() + json.dumps({**row, "review": {"session": {}}}) + "\n")
    previous = path.read_bytes()
    assert train.offer(repo, branch="alpha", tip=tip, review=alpha)["state"] == "refused"
    assert path.read_bytes() == previous


def _history_only(repo, monkeypatch):
    """The train with C/O's review proof stubbed: these cases test the history rules alone
    (the proof itself: `test_armed_offer_proves_review_reports_and_base`)."""
    train = _module(repo)
    monkeypatch.setattr(train, "_armed_review_current", lambda *_args: True)
    monkeypatch.setattr(train, "_armed_clearance", lambda *_args: None)
    return train


@pytest.mark.parametrize(("shape", "held"), [
    ("added then removed", ["db/Migrations/0001.sql"]),
    ("rename out of protected", ["Secrets/token"]),
    ("non-ascii case", ["Données/DATA/x"]),
    ("env", [".env.local", "cfg/.env"]),
    ("suffix", ["certs/site.PEM"]),
    ("testing config", ["docs/process/testing.local.json"]),
    ("gate code", ["scripts/process/gate_runner.py"]),
    ("symlink", ["src/link"]),
    ("gitlink", ["vendor/lib"]),
    ("merge", []),
    ("stack", []),
    ("base-side protected", None),
])
def test_protected_history_and_shapes(repo, tmp_path, monkeypatch, shape, held):
    """AC-4: the whole incoming history decides a typed owner hold; a clean range boards."""
    from test_train import _branch

    _main_commit(repo, {"Secrets/token": "t", "db/migrations/keep.sql": "base"}, "base files")
    start = _sha(repo, "main")
    if shape == "added then removed":
        _branch(repo, "alpha", {"db/Migrations/0001.sql": "x"})
        _git(repo, "checkout", "-q", "alpha")
        _git(repo, "rm", "-q", "db/Migrations/0001.sql")
        _git(repo, "commit", "-qm", "drop it again")
    elif shape == "rename out of protected":
        _git(repo, "checkout", "-q", "-b", "alpha")
        (repo / "src").mkdir(exist_ok=True)
        _git(repo, "mv", "Secrets/token", "src/token")
        _git(repo, "commit", "-qm", "rename")
        _git(repo, "checkout", "-q", "main")
        _branch(repo, "tmp", {"src/x": "x"})
        _git(repo, "checkout", "-q", "alpha")
        _git(repo, "checkout", "-q", "tmp", "--", ".process-work")
        _git(repo, "commit", "-qm", "review")
        _git(repo, "branch", "-D", "tmp")
    elif shape == "non-ascii case":
        _branch(repo, "alpha", {"Données/DATA/x": "x"})
    elif shape == "env":
        _branch(repo, "alpha", {".env.local": "x", "cfg/.env": "y"})
    elif shape == "suffix":
        _branch(repo, "alpha", {"certs/site.PEM": "x"})
    elif shape == "testing config":
        _branch(repo, "alpha", {"docs/process/testing.local.json": "{}"})
    elif shape == "gate code":
        _branch(repo, "alpha", {"scripts/process/gate_runner.py": "# changed\n"})
    elif shape == "symlink":
        _branch(repo, "alpha", {"src/a": "a"})
        _git(repo, "checkout", "-q", "alpha")
        (repo / "src/link").symlink_to("a")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "link")
    elif shape == "gitlink":
        _branch(repo, "alpha", {"src/a": "a"})
        _git(repo, "checkout", "-q", "alpha")
        _git(repo, "config", "diff.ignoreSubmodules", "all")
        _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{start},vendor/lib")
        _git(repo, "commit", "-qm", "gitlink")
    elif shape == "merge":
        _branch(repo, "side", {"src/side": "s"})
        _branch(repo, "alpha", {"src/a": "a"})
        _git(repo, "checkout", "-q", "alpha")
        _git(repo, "merge", "-q", "--no-edit", "side")
    elif shape == "stack":
        _branch(repo, "parent", {"src/p": "p"})
        _branch(repo, "alpha", {"src/a": "a"}, start="parent")
    else:
        _branch(repo, "alpha", {"src/a": "a"})
    _git(repo, "checkout", "-q", "main")
    remote = _with_origin(repo, tmp_path)
    _git(repo, "push", "-q", "origin", "--all")
    _armed(repo, remote)
    tip = _sha(repo, "alpha")
    result = _history_only(repo, monkeypatch).offer(repo, branch="alpha", tip=tip, review=_review("alpha"))
    rows = _armed_rows(repo)
    if held is None:
        assert result["outcome"] == "boarded", result
        return
    assert result["state"] == "offered" and result["outcome"] == "held", result
    assert result["paths"] == sorted(held)
    (row,) = rows
    assert row["kind"] == "held" and row["paths"] == sorted(held) and "review" not in row
    if shape in ("merge", "stack"):
        assert "manual train" in result["reason"]


def test_armed_history_parses_by_structure_and_refuses_rewritten_history(repo, tmp_path):
    from test_train import _branch

    base = _sha(repo, "main")
    fake = f"commit {base}"
    raw = f":000000 100644 {'0' * 40} {'1' * 40} A"
    _branch(repo, "alpha", {fake: "x", raw: "y", "src/a": "a"})
    train = _module(repo)
    history = train._armed_history(repo, base, _sha(repo, "alpha"))
    assert list(history.parents) == [_sha(repo, "alpha")]
    assert sorted(path for *_rest, path in history.entries if not path.startswith(".process-work")) == sorted(
        [fake, raw, "src/a"])
    assert train._armed_repository_problem(repo) is None
    _git(repo, "replace", _sha(repo, "alpha"), base)
    assert "replacement" in train._armed_repository_problem(repo)


@pytest.mark.parametrize("name", ["GIT_GRAFT_FILE", "GIT_SHALLOW_FILE", "GIT_REPLACE_REF_BASE",
                                  "GIT_ALTERNATE_OBJECT_DIRECTORIES"])
def test_armed_train_refuses_inherited_history_overrides(repo, tmp_path, monkeypatch, name):
    """T3: a graft handed in by the environment hides the protected commit from every
    armed read (`--no-replace-objects` does not undo it); the armed train refuses it."""
    from test_train import _branch

    _branch(repo, "alpha", {"db/Migrations/0001.sql": "x"})
    _git(repo, "checkout", "-q", "alpha")
    _git(repo, "rm", "-q", "db/Migrations/0001.sql")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/a").write_text("a")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "drop it again")
    _git(repo, "checkout", "-q", "main")
    remote = _with_origin(repo, tmp_path)
    _git(repo, "push", "-q", "origin", "--all")
    _armed(repo, remote)
    tip = _sha(repo, "alpha")
    train = _history_only(repo, monkeypatch)
    value = str(tmp_path / "override")
    if name == "GIT_GRAFT_FILE":
        (tmp_path / "override").write_text(f"{tip} {_sha(repo, 'main')}\n")
    monkeypatch.setenv(name, value)
    monkeypatch.setitem(train._GIT_ENV, name, value)
    result = train.offer(repo, branch="alpha", tip=tip, review=_review("alpha"))
    assert result["state"] == "refused" and name in result["reason"], result
    assert _armed_rows(repo) == []
    assert name in train._armed_repository_problem(repo)
    assert name in train._armed_authorize({"home": str(repo)})


def test_armed_push_frame_refuses_inherited_history_overrides(repo, monkeypatch, capsys):
    """The frame refuses a graft the armed push inherits before it drops git's hook variables."""
    from _helpers import load_script

    pre_push = load_script(repo / "scripts/process/pre_push.py")
    calls = []
    monkeypatch.setattr(pre_push, "_run_armed", lambda *args: calls.append(args) or 0)
    monkeypatch.setattr(pre_push.merge_route, "stamp_guard_run", lambda *_a, **_kw: None)
    env = {pre_push.ARMED_CONTEXT_ENV: "{}", "GIT_GRAFT_FILE": "/elsewhere/grafts", "GIT_DIR": ".git",
           "GIT_PREFIX": ""}
    monkeypatch.delenv("GIT_GRAFT_FILE", raising=False)
    assert pre_push.run(repo, [], env) == 1
    assert calls == [] and "GIT_GRAFT_FILE" in capsys.readouterr().err
    assert pre_push.run(repo, [], {pre_push.ARMED_CONTEXT_ENV: "{}", "GIT_DIR": ".git", "GIT_PREFIX": ""}) == 0
    assert len(calls) == 1


@pytest.mark.parametrize("setup", ["rewrite", "scoped redirect"])
def test_armed_offer_rechecks_origin_wiring_at_offer_time(repo, tmp_path, setup):
    """Config seen while arming can differ from the service: each offer re-resolves the endpoint."""
    from test_train import _branch

    _branch(repo, "alpha", {"src/a": "a"})
    remote = _with_origin(repo, tmp_path)
    _git(repo, "push", "-q", "origin", "alpha")
    _armed(repo, remote)
    if setup == "rewrite":
        _git(repo, "config", f"url.{remote}.insteadOf", "elsewhere:")
    else:
        _git(repo, "config", "http.https://example.test/.followRedirects", "true")
    result = _module(repo).offer(repo, branch="alpha", tip=_sha(repo, "alpha"), review=_review("alpha"))
    assert result["state"] == "refused"
    assert _armed_rows(repo) == []


def test_armed_offer_holds_a_child_of_origins_newer_parent(repo, tmp_path, monkeypatch):
    """AC-4: the stack check reads origin heads too, not only the local copy."""
    from test_train import _branch, _origin_moves

    _branch(repo, "parent", {"src/p": "p"})
    remote = _with_origin(repo, tmp_path)
    _git(repo, "push", "-q", "origin", "parent")
    moved = _origin_moves(repo, "parent", {"src/p2": "p2"})
    # The local copy diverges with work of its own; only origin's head is in alpha's history.
    _git(repo, "checkout", "-q", "parent")
    (repo / "src/local").write_text("local")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "local work")
    _git(repo, "checkout", "-q", "main")
    _branch(repo, "alpha", {"src/a": "a"}, start=moved)
    _git(repo, "push", "-q", "origin", "alpha")
    assert _sha(repo, "parent") != moved
    _armed(repo, remote)
    result = _history_only(repo, monkeypatch).offer(repo, branch="alpha", tip=_sha(repo, "alpha"),
                                                    review=_review("alpha"))
    assert result["outcome"] == "held" and "parent" in result["reason"], result


def _publish_report(remote, host, text):
    import subprocess

    blob = subprocess.run(["git", "-C", str(remote), "hash-object", "-w", "--stdin"], input=text,
                          capture_output=True, text=True, check=True).stdout.strip()
    _git(remote, "update-ref", f"refs/process/reports/{host}", blob)


@pytest.mark.parametrize("fault", [None, "fabricated", "replaced-session", "self-pass", "remote-report",
                                   "same-epoch-hold", "colliding-base", "missing-base"])
def test_armed_offer_proves_review_reports_and_base(repo, tmp_path, fault):
    """AC-3: an offer boards only on O's current independent attestation, one strict report
    snapshot (local and published) and origin's exact base ref; anything unproven refuses
    without a row, a held one included."""
    import time

    remote = _with_origin(repo, tmp_path)
    tip, review = _attested(repo, **({"tier": 1, "independence": "single-family"} if fault == "self-pass" else {}))
    _armed(repo, remote)
    train = _module(repo)
    if fault == "fabricated":
        review = _review("alpha")
    if fault == "replaced-session":
        from _helpers import load_script

        dispatch = load_script(repo / "scripts/process/dispatch.py")
        record = json.loads(dispatch._record_path(repo, "alpha").read_text())
        dispatch._write_record(repo, "alpha", {**record, "started": record["started"] + 1})
    if fault == "remote-report":
        _publish_report(remote, "elsewhere", "{not json\n")
    if fault == "same-epoch-hold":
        row = {"ts": "2026-12-09T00:00:00+0000", "epoch": int(time.time()), "worker": "alpha", "issue": 7,
               "state": "blocked", "model": "m", "phase": "review", "note": "owner hold"}
        reports = train._report.reports_path(repo)
        reports.parent.mkdir(parents=True, exist_ok=True)
        reports.write_text(json.dumps(row) + "\n")
        _publish_report(remote, "elsewhere", json.dumps({**row, "state": "review-pass", "host": "elsewhere"}) + "\n")
    if fault == "colliding-base":
        _git(repo, "branch", "origin/main", "main")
    if fault == "missing-base":
        _git(remote, "update-ref", "-d", "refs/heads/main")
    result = train.offer(repo, branch="alpha", tip=tip, review=review)
    if fault is None:
        assert result["outcome"] == "boarded", result
        return
    assert result["state"] == "refused", result
    expected = {"fabricated": "current completed session", "replaced-session": "current completed session",
                "self-pass": "no armed clearance", "remote-report": "refs/process/reports/elsewhere",
                "same-epoch-hold": "alpha is held", "colliding-base": "ambiguous",
                "missing-base": "origin has no main"}
    assert expected[fault] in result["reason"], result
    assert _armed_rows(repo) == []


def test_armed_offer_refuses_a_review_before_a_held_decision(repo, tmp_path):
    """AC-3/AC-4: a protected history with an unproven review refuses; it is no owner hold."""
    remote = _with_origin(repo, tmp_path)
    tip, _review_id = _attested(repo, files={"db/migrations/0001.sql": "x"})
    _armed(repo, remote)
    result = _module(repo).offer(repo, branch="alpha", tip=tip, review=_review("alpha"))
    assert result["state"] == "refused", result
    assert _armed_rows(repo) == []


def test_armed_report_digest_ignores_other_workers_sources(repo):
    """A new host publishing only another worker's rows does not change the passenger's digest."""
    train = _module(repo)
    one = {"local": [{"worker": "alpha", "state": "review-pass", "epoch": 1}]}
    two = {**one, "refs/process/reports/other": [{"worker": "beta", "state": "blocked", "epoch": 2}]}
    assert train._armed_report_digest(one, "alpha") == train._armed_report_digest(two, "alpha")
    three = {**two, "refs/process/reports/third": [{"worker": "alpha", "state": "blocked", "epoch": 3}]}
    assert train._armed_report_digest(three, "alpha") != train._armed_report_digest(one, "alpha")


def test_push_timeout_survives_leading_git_options(repo, monkeypatch):
    """The push keeps its long timeout behind the armed global options."""
    train = _module(repo)
    seen = []

    def run(argv, **kwargs):
        seen.append(kwargs["timeout"])
        return train.subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(train.subprocess, "run", run)
    monkeypatch.delenv("PROCESS_TRAIN_PUSH_TIMEOUT_SECONDS", raising=False)
    train._git(repo, *train._ARMED_GIT, "-c", "core.hooksPath=/x", "push", "origin", "x")
    train._git(repo, "-c", "a=b", "push", "origin", "x")
    train._git(repo, *train._ARMED_GIT, "fetch", "origin")
    assert seen == [1800, 1800, 300]


def test_comparison_retention_keeps_the_newest_observations(repo, monkeypatch):
    train = _module(repo)
    now = dt.datetime.now(dt.timezone.utc)
    rows = _evidence(repo, now - dt.timedelta(days=20))  # all anchors fall outside the window
    old = {**rows[-1], "timestamp": (now - dt.timedelta(days=12)).isoformat(), "trigger": {
        "kind": "offer", "branch": "a", "tip": _sha(repo)}}
    big = {**old, "timestamp": (now - dt.timedelta(days=11)).isoformat(), "reason": "x" * 400}
    small = {**old, "timestamp": (now - dt.timedelta(days=10)).isoformat()}
    path = _write(repo, [old, big, small])
    new_row = {**small, "timestamp": now.isoformat(), "reason": "y" * 200}
    monkeypatch.setattr(train, "COMPARISON_MAX_BYTES", path.stat().st_size)
    train._append_comparison(path, new_row)
    kept = [json.loads(line)["timestamp"] for line in path.read_text().splitlines()]
    # The older small row may not slip in behind the newer row that did not fit.
    assert kept == [small["timestamp"], new_row["timestamp"]]


# --- T4: staged departure and guarded push through the real frame ------------------------------

PUBLISH_SUITE = """\
import json, os, subprocess, sys
from pathlib import Path
git = lambda *a: subprocess.check_output(["git", *a], text=True).strip()
with open(os.environ["ARMED_SUITE_LOG"], "a") as log:
    log.write(git("rev-parse", "HEAD") + "\\n")
home = Path(os.environ["ARMED_HOME"])
mode = os.environ.get("ARMED_SUITE_MODE", "")
clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
if mode in ("advance", "rewind"):
    other = Path(os.environ["ARMED_TMP"]) / "elsewhere"
    subprocess.check_call(["git", "clone", "-q", os.environ["ARMED_ORIGIN"], str(other)], env=clean)
    if mode == "advance":
        (other / "elsewhere.txt").write_text("x")
        subprocess.check_call(["git", "-C", str(other), "add", "-A"], env=clean)
        subprocess.check_call(["git", "-C", str(other), "-c", "user.name=t", "-c", "user.email=t@t",
                               "commit", "-qm", "elsewhere"], env=clean)
        subprocess.check_call(["git", "-C", str(other), "push", "-q", "--no-verify", "origin", "main"], env=clean)
    else:
        subprocess.check_call(["git", "-C", str(other), "push", "-q", "--no-verify", "--force", "origin",
                               "HEAD~1:main"], env=clean)
if mode == "late-hold":
    sys.path.insert(0, str(home / "scripts/process"))
    import report
    report.write_report(home, "blocked", issue=1, note="late hold", worker=os.environ["ARMED_PASSENGER"])
if mode == "lose-hook":
    (home / ".git/hooks/pre-push").write_text("#!/bin/sh\\nexit 0\\n")
if mode == "hooks-path":
    subprocess.check_call(["git", "-C", str(home), "config", "core.hooksPath", str(home / "nowhere")], env=clean)
sys.exit(1 if mode == "red" else 0)
"""

PUBLISH_GATE = """\
import os, subprocess, sys
from pathlib import Path
count = Path(os.environ["ARMED_TMP"]) / "gate-count"
n = int(count.read_text()) + 1 if count.exists() else 1
count.write_text(str(n))
mode = os.environ.get("ARMED_GATE_MODE", "")
home = os.environ["ARMED_HOME"]
clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
if n == 2 and mode == "disarm":
    # The frame's own gate run: the owner disarms while the push is in flight.
    subprocess.check_call([sys.executable, f"{home}/scripts/process/train.py", "disarm", "--root", home], env=clean)
    lock = ("import sys; sys.path.insert(0, %r); import train\\n"
            "try:\\n    train._TrainLock(train.Path(%r)).__enter__()\\nexcept train._TrainBusy:\\n    sys.exit(75)\\n"
            "sys.exit(0)") % (f"{home}/scripts/process", home)
    assert subprocess.run([sys.executable, "-c", lock], env=clean).returncode == 75
if n == 2 and mode == "regenerate":
    import json
    path = Path(home) / ".git/process-train/train-arm.json"
    row = json.loads(path.read_text())
    path.write_text(json.dumps({**row, "generation": "d" * 32}))
if n == 2 and mode == "drop-cert":
    import shutil
    shutil.rmtree(Path(home) / ".git/process-certificates/merge")
sys.exit(75 if mode == "abort" else 1 if mode == "red" or (mode == "frame-red" and n == 2) else 0)
"""


def _publish_world(render, tmp_path, monkeypatch, *, config=None, gate=True):
    import os
    import sys

    from test_select_armed_train import _call

    for name in ("PROCESS_TRAIN_HOME", "PROCESS_TRAIN_MIN", "PROCESS_TRAIN_MAX_WAIT_H"):
        monkeypatch.delenv(name, raising=False)
    repo = render(tmp_path / "repo", {"project_name": "armed", "modules": {"git_hooks": True}})
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PROCESS_", "GIT_"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", PROCESS_LANE_DIR=str(tmp_path / "lanes"), PROCESS_LANE_HERE="1",
               ARMED_SUITE_LOG=str(tmp_path / "suite.log"), ARMED_HOME=str(repo), ARMED_TMP=str(tmp_path),
               ARMED_PASSENGER="alpha")
    (repo / "suite_check.py").write_text(PUBLISH_SUITE)
    (repo / "docs/process/testing.local.json").write_text(json.dumps(
        {"merge_suite": f"{sys.executable} suite_check.py", "stacks": {}, **(config or {})}))
    if gate:
        (repo / "probe_gate.py").write_text(PUBLISH_GATE)
        (repo / "docs/process/gates.local.json").write_text(json.dumps(
            {"armed-probe": {"module": None, "exec": [sys.executable, "probe_gate.py"]}}))
    from test_train import _repo

    _repo(repo)
    remote = _with_origin(repo, tmp_path)
    env["ARMED_ORIGIN"] = str(remote)
    _call(repo, env, "install_hooks")
    return repo, env, remote


def _attested(repo, name="alpha", files=None, *, tier=3, independence="bundle,non-implementing,cross-model",
              session_work=None, attest_work="#7"):
    """A passenger whose tip is a real O attestation of a completed local C review session."""
    import time

    from _helpers import load_script
    from test_train import _branch

    _branch(repo, name, files or {f"src/{name}.py": f"{name}\n"})
    head = _sha(repo, name)
    base = _sha(repo, "main")
    _git(repo, "checkout", "-q", name)
    journal = repo / f".process-work/journal/attest-{name}.md"
    journal.write_text(f"REVIEW work={attest_work} tier={tier} reviewer=fresh model=cross "
                       f"independence={independence} verdict=pass round=1 "
                       f"base={base} head={head}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"attest {name}")
    _git(repo, "checkout", "-q", "main")
    tip = _sha(repo, name)
    _git(repo, "push", "-q", "--no-verify", "origin", name)
    dispatch = load_script(repo / "scripts/process/dispatch.py")
    evidence = repo / f".git/fixture-evidence-{name}"
    evidence.mkdir()
    (evidence / "terminal.json").write_text(json.dumps(
        {"invocation": f"fixture-{name}", "pid": 1, "pid_start": "fixture-start", "outcome": "completed",
         "exit_code": 0}))
    dispatch._write_record(repo, name, {
        "branch": name, "issue": 7, "tier": 3, "phase": "review", "started": int(time.time()),
        "worktree": str(repo), "harness": "codex", "invocation": f"fixture-{name}", "evidence": str(evidence),
        "pid": 1, "pid_start": "fixture-start",
        "phase_base": head, "binding": {"head": head},
        **({"work": session_work} if session_work is not None else {})})
    with dispatch._strict_record_reads():
        current = dispatch._load_record(repo, name)[1]
    review = dispatch._offer_review(repo, current, tip)
    assert review is not None, dispatch.phase_attestation(repo, current, tip)
    return tip, review


_PLAN_STEM = "2026-12-09-feat"
_PLAN_FILES = {"src/feat.py": "feat\n", f".process-work/plans/{_PLAN_STEM}.md": "# feat\n\nissue: #7\n",
               ".process-work/plans/2026-12-09-other.md": "# other\n\nissue: #9\n"}


@pytest.mark.parametrize("session_work, attest_work", [(_PLAN_STEM, _PLAN_STEM), (None, _PLAN_STEM), (_PLAN_STEM, "#7")],
                         ids=["plan-stem-session", "issue-session-stem-attested", "stem-session-issue-attested"])
def test_armed_offer_boards_a_plan_stem_attestation(repo, tmp_path, session_work, attest_work):
    """O's plan/issue equivalence holds at armed clearance: a plan-stem session, and an
    issue-started one attested with the plan's full stem, board (Neon round 3)."""
    remote = _with_origin(repo, tmp_path)
    tip, review = _attested(repo, files=_PLAN_FILES, session_work=session_work, attest_work=attest_work)
    _armed(repo, remote)
    train = _module(repo)
    result = train.offer(repo, branch="alpha", tip=tip, review=review)
    assert result["outcome"] == "boarded", result
    # the stored row carries the canonical slug work and reads back as the same decision
    assert train.offer(repo, branch="alpha", tip=tip, review=review)["outcome"] == "boarded"
    assert [row["review"]["work"] for row in _armed_rows(repo)] == [review["work"]]


@pytest.mark.parametrize("other", ["#8", "slug:2026-12-09-other", "slug:feat"])
def test_armed_clearance_refuses_an_attestation_for_other_work(repo, tmp_path, other):
    """The equivalence does not widen: a pass for one plan clears neither another plan,
    an unrelated issue nor the plan's de-dated alias."""
    _with_origin(repo, tmp_path)
    tip, review = _attested(repo, files=_PLAN_FILES, attest_work=_PLAN_STEM)
    train = _module(repo)
    base = _sha(repo, "main")
    assert train._armed_clearance(repo, base, tip, {**review, "work": other}, {"plans": []}) == \
        "the identified attestation is not a pass for the reviewed work"


def _boarded(repo, remote, name="alpha"):
    tip, review = _attested(repo, name)
    _armed(repo, remote)
    result = _module(repo).offer(repo, branch=name, tip=tip, review=review)
    assert result["outcome"] == "boarded", result
    return tip, review


def _depart_armed(repo, env, rc):
    import subprocess
    import sys

    result = subprocess.run([sys.executable, "scripts/process/train.py", "depart", "--allow-armed",
                             "--root", str(repo)], cwd=repo, env=env, text=True, capture_output=True)
    assert result.returncode == rc, result.stdout + result.stderr
    return result.stdout + result.stderr


def _remote_main(remote):
    return _git(remote, "rev-parse", "refs/heads/main").stdout.strip()


def _suite_runs(tmp_path):
    path = tmp_path / "suite.log"
    return path.read_text().split() if path.exists() else []


def _staging_refs(repo):
    return _git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/train/").stdout.split()


@pytest.mark.parametrize("move", [None, "advance", "rewind"])
def test_armed_push_uses_one_judged_sha(render, tmp_path, monkeypatch, move):
    """AC-5: one passenger, one fresh full suite on the staged SHA, pushed under a base lease."""
    repo, env, remote = _publish_world(render, tmp_path, monkeypatch)
    base = _sha(repo, "main")
    if move == "rewind":
        from test_train import _main_commit

        _main_commit(repo, {"README.md": "second\n"}, "second")
        _git(repo, "push", "-q", "--no-verify", "origin", "main")
        base = _sha(repo, "main")
    tip, review = _boarded(repo, remote)
    _git(repo, "tag", "incidental", tip)
    if move:
        env["ARMED_SUITE_MODE"] = move
        said = _depart_armed(repo, env, 1)
        assert _remote_main(remote) != base and _sha(repo, "main") == base, said
        (staged,) = _suite_runs(tmp_path)
        assert _staging_refs(repo)[1::2] == [staged]  # the judged stage stays for the owner
        assert "lease" in said or "rejected" in said or "stale" in said, said
        return
    said = _depart_armed(repo, env, 0)
    (staged,) = _suite_runs(tmp_path)
    assert _remote_main(remote) == staged == _sha(repo, "main"), said
    assert _git(repo, "rev-list", "--parents", "-n", "1", staged).stdout.split() == [staged, base, tip]
    assert _git(remote, "tag", "--list").stdout.strip() == ""
    assert (tmp_path / "gate-count").read_text() == "2"  # staging gates, then the frame's own
    assert not (repo.parent / f"{repo.name}-train").exists() and _staging_refs(repo) == []
    rows = _armed_rows(repo)
    (depart,) = [row for row in rows if row["kind"] == "depart"]
    assert depart["passenger"]["branch"] == "alpha" and depart["passenger"]["tip"] == tip
    assert depart["passenger"]["review"] == review and depart["base_sha"] == base
    # The consumed attempt never reruns: the next tick waits.
    assert "waiting" in _depart_armed(repo, env, 0)
    assert _suite_runs(tmp_path) == [staged] and _armed_rows(repo)[-1]["kind"] == "wait"


def _runner(code):
    return f'import sys\nprint("FAILED gates: lookalike")\nsys.exit({code})\n'


@pytest.mark.parametrize(("fault", "rc", "stage"), [
    ("red-suite", 1, "suite"), ("red-gate", 1, "gates"), ("abort-runner", 1, "gates"), ("git-runner", 1, "gates"),
    ("unknown-runner", 1, "gates"), ("frame-red", 1, "push"), ("drop-cert", 1, "push"),
    ("late-hold", 1, "push"), ("preflight-edit", 1, "preflight"), ("dirty-run", 1, "suite"),
    ("preboard", 2, None), ("makeflags", 2, None), ("malformed-report", 2, None), ("missing-guard", 2, None),
    ("skip", 2, None), ("dirty-staging", 2, None), ("red-ledger", 0, None), ("unreadable-config", 2, None),
    ("replaced-session", 0, None),
])
def test_armed_publication_refuses_unknowns(render, tmp_path, monkeypatch, fault, rc, stage):
    """AC-6: every unknown or red input stops the attempt; nothing is published or retried."""
    import sys

    config = {}
    if fault == "preboard":
        config["preboard"] = [sys.executable, "-c", "pass"]
    if fault == "preflight-edit":
        config["preflight"] = [sys.executable, "-c", "open('suite_check.py', 'a').write('# edited')"]
    if fault == "dirty-run":
        config["merge_suite"] = f"{sys.executable} suite_check.py && touch left-behind.txt"
    repo, env, remote = _publish_world(render, tmp_path, monkeypatch, config=config)
    runners = {"abort-runner": 22, "git-runner": 21, "unknown-runner": 3}
    if fault in runners:
        (repo / "scripts/process/gate_runner.py").write_text(_runner(runners[fault]))
        _git(repo, "commit", "-qam", "a runner that answers no verdict")
        _git(repo, "push", "-q", "--no-verify", "origin", "main")
    base = _sha(repo, "main")
    tip, _review_id = _boarded(repo, remote)
    if fault == "red-suite":
        env["ARMED_SUITE_MODE"] = "red"
    if fault == "late-hold":
        env["ARMED_SUITE_MODE"] = "late-hold"
    if fault in ("red-gate", "frame-red", "drop-cert"):
        env["ARMED_GATE_MODE"] = {"red-gate": "red"}.get(fault, fault)
    if fault == "makeflags":
        env["MAKEFLAGS"] = "-i"
    if fault == "skip":
        env["PROCESS_SKIP"] = "gates"
    if fault == "malformed-report":
        reports = _module(repo)._report.reports_path(repo)
        reports.parent.mkdir(parents=True, exist_ok=True)
        with reports.open("a") as stream:
            stream.write("{not json\n")
    if fault == "missing-guard":
        (repo / ".git/hooks/pre-push").unlink()
    if fault == "dirty-staging":
        staging = repo.parent / f"{repo.name}-train"
        staging.mkdir()
        (staging / "work.txt").write_text("owner's")
    if fault == "red-ledger":
        (repo / ".git/process-red-ledger").write_text("armed-probe 2026-12-01 red\n")
    if fault == "unreadable-config":
        (repo / "docs/process/testing.local.json").write_text("{")
    if fault == "replaced-session":
        from _helpers import load_script

        dispatch = load_script(repo / "scripts/process/dispatch.py")
        record = json.loads(dispatch._record_path(repo, "alpha").read_text())
        dispatch._write_record(repo, "alpha", {**record, "started": record["started"] + 1})
    before = _armed_rows(repo)
    said = _depart_armed(repo, env, rc)
    assert _remote_main(remote) == base and _sha(repo, "main") == base, said
    rows = _armed_rows(repo)
    if stage is None:
        assert not any(row["kind"] == "depart" for row in rows), said
        assert _suite_runs(tmp_path) == [] and _staging_refs(repo) == []
        if fault in ("red-ledger", "replaced-session"):
            reason = "gate red" if fault == "red-ledger" else "review decision is no longer current"
            assert rows[-1]["kind"] == "wait" and reason in rows[-1]["reason"], rows[-1]
        else:
            assert rows == before
        if fault == "dirty-staging":
            assert (repo.parent / f"{repo.name}-train/work.txt").read_text() == "owner's"
        return
    assert [row["kind"] for row in rows].count("depart") == 1, said
    staging_refs = _staging_refs(repo)
    assert len(staging_refs) == 2, said  # the judged stage stays for the owner
    runs = _suite_runs(tmp_path)
    assert runs == ([] if stage in ("gates", "preflight") else [staging_refs[1]]), said
    verdicts = {"red-gate": "red", "abort-runner": "abort", "git-runner": "git", "unknown-runner": "unknown"}
    if fault in verdicts:
        assert f"the process gates are {verdicts[fault]}" in said, said
    expected = {"frame-red": "FAILED gates", "drop-cert": "no full merge certificate from this staging run",
                "late-hold": "alpha is held", "dirty-run": "no full merge certificate for the staged tree",
                "preflight-edit": "after the preflight", "red-suite": "the merge suite is red"}
    assert expected.get(fault, "") in said, said
    # The stage blocks the next tick until the owner clears it (R23) ...
    env.pop("ARMED_SUITE_MODE", None)
    env.pop("ARMED_GATE_MODE", None)
    (tmp_path / "gate-count").unlink(missing_ok=True)
    (tmp_path / "suite.log").unlink(missing_ok=True)
    assert "exists" in _depart_armed(repo, env, 2)
    # ... and once cleared, the consumed attempt is never retried: the tick waits.
    _git(repo, "worktree", "remove", "--force", str(repo.parent / f"{repo.name}-train"))
    _git(repo, "branch", "-D", staging_refs[0])
    _git(repo, "checkout", "-q", "--", ".")
    assert "waiting" in _depart_armed(repo, env, 0)
    assert _suite_runs(tmp_path) == [] and _remote_main(remote) == base


@pytest.mark.parametrize("change", ["disarm", "regenerate", "lose-hook", "hooks-path"])
def test_disarm_during_pre_push(render, tmp_path, monkeypatch, change):
    """AC-7: the generation re-read after the frame's gates is the cancellation boundary, and
    the push runs the verified guard copy whatever happens to the installed hook later."""
    repo, env, remote = _publish_world(render, tmp_path, monkeypatch)
    base = _sha(repo, "main")
    _boarded(repo, remote)
    if change == "lose-hook":
        env["ARMED_SUITE_MODE"] = "lose-hook"
        said = _depart_armed(repo, env, 0)
        (staged,) = _suite_runs(tmp_path)
        # The real frame still ran from the private copy: its own gate run is the second.
        assert (tmp_path / "gate-count").read_text() == "2" and _remote_main(remote) == staged, said
        return
    if change == "hooks-path":
        env["ARMED_SUITE_MODE"] = "hooks-path"
        said = _depart_armed(repo, env, 1)
        # Git ran the private copy, and the real frame's own gates refused the rewired checkout.
        assert (tmp_path / "gate-count").read_text() == "2" and "hook-wiring" in said, said
        assert _remote_main(remote) == base and _sha(repo, "main") == base
        return
    env["ARMED_GATE_MODE"] = change
    said = _depart_armed(repo, env, 1)
    assert (tmp_path / "gate-count").read_text() == "2", said  # the frame's gate passed first
    assert "no longer armed for this attempt" in said, said
    assert _remote_main(remote) == base and _sha(repo, "main") == base
    (staged,) = _suite_runs(tmp_path)
    assert _staging_refs(repo)[1::2] == [staged]
    if change == "disarm":
        assert _module(repo).arm_state(repo)["state"] == "off"


def test_consumed_attempt_survives_rearm_and_retention(render, tmp_path, monkeypatch):
    """AC-1: a recorded attempt consumes its session and tip across disarm and re-arm, its rows
    survive retention, and a departure without its boarded offer invalidates the record."""
    import hashlib

    repo, env, remote = _publish_world(render, tmp_path, monkeypatch)
    base = _sha(repo, "main")
    tip, review = _boarded(repo, remote)
    env["ARMED_SUITE_MODE"] = "red"
    _depart_armed(repo, env, 1)
    env.pop("ARMED_SUITE_MODE")
    (tmp_path / "suite.log").unlink()
    _git(repo, "worktree", "remove", "--force", str(repo.parent / f"{repo.name}-train"))
    _git(repo, "branch", "-D", _staging_refs(repo)[0])
    train = _module(repo)
    assert train.main(["disarm", "--root", str(repo)]) == 0
    arm = _armed(repo, remote)
    arm.write_text(arm.read_text().replace("c" * 32, "d" * 32))  # a new owner decision
    assert train.offer(repo, branch="alpha", tip=tip, review=review)["outcome"] == "boarded"
    assert "no unconsumed boarded offer" in _depart_armed(repo, env, 0)
    assert _suite_runs(tmp_path) == [] and _remote_main(remote) == base

    # Retention keeps every attempt with the offer it references, whatever the generation.
    path = _record(repo)
    rows = _armed_rows(repo)
    kinds = [(row["kind"], row["generation"]) for row in rows if row["kind"] in ("boarded", "depart")]
    assert kinds == [("boarded", "c" * 32), ("depart", "c" * 32), ("boarded", "d" * 32)]
    now = dt.datetime.now(dt.timezone.utc)
    filler = [{**row, "timestamp": now.isoformat(), "reason": "w" * 300} for row in rows if row["kind"] == "wait"]
    path.write_text(path.read_text() + "".join(json.dumps(row) + "\n" for row in filler * 20))
    monkeypatch.setattr(train, "COMPARISON_MAX_BYTES", path.stat().st_size + 100)
    train._append_comparison(path, {**filler[0], "timestamp": now.isoformat()}, train.arm_state(repo))
    after = _armed_rows(repo)
    assert len(after) < len(rows) + len(filler) * 20  # observations were pruned ...
    kept = [(row["kind"], row["generation"]) for row in after if row["kind"] in ("boarded", "depart")]
    assert kept == kinds  # ... the attempt and both offers were not

    # A departure that references no boarded offer refuses the whole record and keeps its bytes.
    depart = next(row for row in rows if row["kind"] == "depart")
    orphan = {**depart, "passenger": {**depart["passenger"], "tip": hashlib.sha1(b"x").hexdigest()}}
    path.write_text(path.read_text() + json.dumps(orphan) + "\n")
    previous = path.read_bytes()
    assert "without its preceding boarded offer" in _depart_armed(repo, env, 2)
    assert path.read_bytes() == previous


def test_armed_departure_refuses_split_or_multiple_push_endpoints(render, tmp_path, monkeypatch):
    """AC-5: two bare origins at the same base; split fetch/push or two push URLs never depart."""
    repo, env, remote = _publish_world(render, tmp_path, monkeypatch)
    base = _sha(repo, "main")
    _boarded(repo, remote)
    other = tmp_path / "other.git"
    _git(repo, "clone", "-q", "--bare", str(remote), str(other))
    for setup in (("set-url", "--push", "origin", str(other)), ("set-url", "--add", "--push", "origin", str(remote))):
        _git(repo, "remote", *setup)
        assert "endpoint" in _depart_armed(repo, env, 2)
        assert _remote_main(remote) == base == _remote_main(other) and _sha(repo, "main") == base
        assert _suite_runs(tmp_path) == []


def test_armed_push_rechecks_the_staging_checkouts_git_config(render, tmp_path, monkeypatch):
    """T3: config active only in the staging checkout (an include on the train branch) cannot
    rewrite where the armed push goes."""
    repo, env, remote = _publish_world(render, tmp_path, monkeypatch)
    base = _sha(repo, "main")
    _boarded(repo, remote)
    other = tmp_path / "other.git"
    _git(repo, "clone", "-q", "--bare", str(remote), str(other))
    include = tmp_path / "train-only.gitconfig"
    include.write_text(f'[url "{other}"]\n\tpushInsteadOf = {remote}\n')
    _git(repo, "config", "includeIf.onbranch:train/**.path", str(include))
    said = _depart_armed(repo, env, 1)
    assert "rewrite" in said, said
    assert _remote_main(remote) == base == _remote_main(other) and _sha(repo, "main") == base
