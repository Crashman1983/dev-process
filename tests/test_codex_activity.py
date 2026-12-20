"""Stream K1 of the one-runner release: a supervised worker that writes only to stderr
shows activity in `list`, `log` and the tower, redacted and bounded, and its stderr
writes count for the tower's staleness and stale-watch episodes. Other runs print as
on the base."""
import importlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from _helpers import init_repo

sys.dont_write_bytecode = True

MODULES = ("dispatch", "_dispatch_codex", "report", "process_git", "tower", "lane", "gate_invoke",
           "merge_route", "check_fix_streak", "plan_drift", "form", "observe_events", "owner_questions")


@pytest.fixture
def mods(render, tmp_path):
    out = render(tmp_path / "t", {"project_name": "d", "modules": {}})
    init_repo(out)
    path = str(out / "scripts/process")
    sys.path.insert(0, path)
    for name in MODULES:
        sys.modules.pop(name, None)
    try:
        yield importlib.import_module("dispatch"), importlib.import_module("tower"), out
    finally:
        sys.path.remove(path)
        for name in MODULES:
            sys.modules.pop(name, None)


def _live(d, root: Path, tmp_path: Path, branch: str = "7-x", *, supervised: bool = True,
          stdout: str | None = "", stderr: str | None = "") -> tuple[dict, Path]:
    """A live record on this process (its pid and start time) — supervised: a Codex run
    whose evidence folder holds the two stream logs; else a plain detached run."""
    ev = tmp_path / "ev" / branch
    ev.mkdir(parents=True)
    for name, text in (("stdout.log", stdout), ("stderr.log", stderr)):
        if text is not None:
            (ev / name).write_text(text)
    pid = os.getpid()
    rec = {"branch": branch, "phase": "execute", "issue": 7, "tier": 2, "model": "gpt-6-sol",
           "pid": pid, "pid_start": d._proc_start(pid), "started": int(time.time()) - 7200,
           "runner": "detached", "log": str(ev / "stdout.log")}
    if supervised:
        rec.update({"harness": "codex", "harness_source": "flag", "invocation": "k1-invocation",
                    "evidence": str(ev)})
    d._write_record(root, branch, rec)
    return rec, ev


def _age(path: Path, minutes: float) -> None:
    then = time.time() - minutes * 60
    os.utime(path, (then, then))


TOKEN = "abcdef0123456789secret"
BEARER = "eyJhbGciOiJIUzI1NiJ9.payloadpart.sig"


def test_stderr_only_run_shows_redacted_bounded_activity(mods, tmp_path, capsys):
    """AC-8"""
    d, _tower, root = mods
    lines = ["codex: starting", f"auth token={TOKEN} ok", f"Authorization: Bearer {BEARER}", "x" * 500,
             "working on the widget"]
    _rec, ev = _live(d, root, tmp_path, stdout="", stderr="\x1b[31m" + "\n".join(lines) + "\x1b[0m\n")
    _age(ev / "stdout.log", 30)
    _age(ev / "stderr.log", 2)

    assert d.list_sessions(root) == 0
    listed = capsys.readouterr().out
    row = next(ln for ln in listed.splitlines() if ln.startswith("- 7-x:"))
    assert "· activity 2 min ago (stderr): working on the widget" in row, row

    assert d.show_log(root, "7-x", 10) == 0
    shown = capsys.readouterr().out
    assert "activity — not the outcome" in shown, shown
    assert "stderr" in shown and "working on the widget" in shown and "codex: starting" in shown
    for text in (listed, shown):
        assert TOKEN not in text and BEARER not in text and "eyJhbG" not in text, text
        assert "\x1b" not in text
    tail = shown.split("activity — not the outcome", 1)[1]
    assert all(len(ln) <= 200 + 2 for ln in tail.splitlines()), tail  # 200 plus the two-space indent
    assert "x" * 200 in tail and "x" * 201 not in tail
    # the session rows keep the base's stdout reading and age (bounded, redacted)
    assert d.last_output(d._load_record(root, "7-x")[1]) == ("", 30)
    assert d.redact_activity(f"token={TOKEN}") != f"token={TOKEN}"
    assert TOKEN not in d.redact_activity(f"GITHUB_TOKEN: {TOKEN}")
    assert "sk-" not in d.redact_activity("key sk-" + "a" * 40)
    assert "ghp_" not in d.redact_activity("use ghp_" + "A" * 36)
    assert "pass1234word" not in d.redact_activity('"password": "pass1234word"')


def test_stderr_activity_counts_for_staleness(mods, tmp_path):
    """AC-9"""
    d, tower, root = mods
    _rec, ev = _live(d, root, tmp_path, stdout="", stderr="thinking\n")
    _age(ev / "stdout.log", 120)
    _age(ev / "stderr.log", 5)
    assert not [s for s in tower.stale_sessions(root, 60) if s["worker"] == "7-x"]
    _age(ev / "stderr.log", 90)
    stale = [s for s in tower.stale_sessions(root, 60) if s["worker"] == "7-x"]
    assert len(stale) == 1 and stale[0]["last_output"] == "thinking"
    # a log time from the future is no signal, never a fresh one
    ahead = time.time() + 3600
    os.utime(ev / "stderr.log", (ahead, ahead))
    assert [s for s in tower.stale_sessions(root, 60) if s["worker"] == "7-x"]
    assert tower.quiet_too_long(61, None, None, 60, None, activity_minutes_ago=61)
    assert not tower.quiet_too_long(61, None, None, 60, None, activity_minutes_ago=10)
    assert tower.quiet_too_long(61, None, None, 60)  # without the signal: the base


def test_stderr_activity_starts_a_new_stale_watch_episode(mods, tmp_path):
    """AC-10"""
    d, tower, root = mods
    _rec, ev = _live(d, root, tmp_path, stdout="", stderr="first\n")
    _age(ev / "stdout.log", 200)
    _age(ev / "stderr.log", 150)
    seen = tmp_path / "stale-seen.json"
    first = tower.announce_stale(root, seen, 60)
    assert [r["worker"] for r in first] == ["7-x"]
    assert tower.announce_stale(root, seen, 60) == []  # same silence: announced once
    with (ev / "stderr.log").open("a") as fh:  # the worker stirs on stderr, no poll in between
        fh.write("second\n")
    _age(ev / "stderr.log", 70)  # ... and falls silent again past the budget
    second = tower.announce_stale(root, seen, 60)
    assert [r["worker"] for r in second] == ["7-x"], second
    assert second[0]["episode"] != first[0]["episode"]
    assert json.loads(seen.read_text())["7-x"] == second[0]["episode"]


def test_unsupervised_and_missing_stderr_unchanged(mods, tmp_path, capsys):
    """AC-15"""
    d, tower, root = mods
    rec, ev = _live(d, root, tmp_path, "8-plain", supervised=False, stdout="one\nlast line token=abc\n",
                    stderr="never read\n")
    _age(ev / "stdout.log", 3)
    assert d.list_sessions(root) == 0
    row = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("- 8-plain:"))
    assert row == (f"- 8-plain: execute #7 gpt-6-sol pid {rec['pid']} LIVE (120 min)"
                   " · 3 min ago: last line token=abc"), row
    assert d.show_log(root, "8-plain", 5) == 0
    assert capsys.readouterr().out == ("8-plain — execute #7 gpt-6-sol — live — last write 3 min ago\n"
                                       "one\nlast line token=abc\n")
    assert d.last_output(d._load_record(root, "8-plain")[1]) == ("last line token=abc", 3)
    stale = [s for s in tower.stale_sessions(root, 1) if s["worker"] == "8-plain"]
    assert stale and stale[0]["episode"] == f"{rec['started']}:{rec['started']}"

    # supervised, nothing on stdout and no stderr.log at all: no activity, no signal
    rec2, ev2 = _live(d, root, tmp_path, "9-quiet", stdout="", stderr=None)
    _age(ev2 / "stdout.log", 90)
    assert d.list_sessions(root) == 0
    row = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("- 9-quiet:"))
    assert "activity" not in row and "min ago" not in row, row
    stale = [s for s in tower.stale_sessions(root, 60) if s["worker"] == "9-quiet"]
    assert stale and stale[0]["episode"] == f"{rec2['started']}:{rec2['started']}"


LEAK = "LEAKME0123456789"


def test_oversized_lines_and_quoted_secrets_never_reach_activity(mods, tmp_path, capsys):
    """AC-8, code review round 1: an oversized line is never shown by an unredacted reader;
    quoted values with spaces and a Basic authorization header are masked."""
    d, tower, root = mods
    _rec, ev = _live(d, root, tmp_path, stdout="a" * 20000 + f" token={LEAK}\n",
                     stderr='password: "my very secret pass"\nAuthorization: Basic dXNlcjpwYXNzd29yZA==\n')
    _age(ev / "stdout.log", 1)
    _age(ev / "stderr.log", 5)
    assert d.list_sessions(root) == 0
    assert d.show_log(root, "7-x", 10) == 0
    rec = d._load_record(root, "7-x")[1]
    seen = capsys.readouterr().out + "\n".join(map(str, d.last_output(rec, 10)))
    seen += json.dumps(tower.sessions(root)) + json.dumps(tower.stale_sessions(root, 0))
    for secret in (LEAK, "very secret", "secret pass", "dXNlcjpwYXNzd29yZA"):
        assert secret not in seen, secret
    assert d.redact_activity("Authorization: Digest username=x") == "Authorization: ***"


def test_an_oversized_stderr_write_counts_and_keys_the_episode(mods, tmp_path):
    """AC-9/AC-10, code review round 1: the write time counts even when no whole line shows."""
    d, tower, root = mods
    _rec, ev = _live(d, root, tmp_path, stdout="", stderr="b" * 20000)
    _age(ev / "stdout.log", 200)
    _age(ev / "stderr.log", 2)
    assert not [s for s in tower.stale_sessions(root, 60) if s["worker"] == "7-x"]
    _age(ev / "stderr.log", 150)
    seen = tmp_path / "seen.json"
    first = tower.announce_stale(root, seen, 60)
    assert [r["worker"] for r in first] == ["7-x"]
    with (ev / "stderr.log").open("a") as fh:
        fh.write("c" * 20000)
    _age(ev / "stderr.log", 70)
    second = tower.announce_stale(root, seen, 60)
    assert [r["worker"] for r in second] == ["7-x"] and second[0]["episode"] != first[0]["episode"]


def test_tower_waiting_checks_keep_the_output_age_of_the_base(mods, tmp_path):
    """Code review round 1: stderr activity feeds only `stale_sessions` and its episode key;
    the session rows (`question-unrouted`, `waiting-for-input`) keep the base's stdout age."""
    d, tower, root = mods
    _rec, ev = _live(d, root, tmp_path, stdout="asked a question\n", stderr="diagnostics\n")
    _age(ev / "stdout.log", 30)
    _age(ev / "stderr.log", 1)
    row = next(s for s in tower.sessions(root) if s["branch"] == "7-x")
    assert row["minutes_since_output"] == 30, row
    assert d.last_output(d._load_record(root, "7-x")[1]) == ("asked a question", 30)


def test_redaction_masks_escaped_quotes_and_suffixed_auth_names(mods):
    """Code review round 2: a field whose name holds a secret word, with any prefix or
    suffix, is masked whole; a quoted value is masked to its closing unescaped quote."""
    d, _tower, _root = mods
    cases = {
        '{"password": "ab\\"cd efgh", "next": "kept"}': ("cd efgh", "ab"),
        '"proxyAuthorizationValue": "Zm9vOmJhcg=="': ("Zm9vOmJhcg",),
        "proxyAuthorizationValue=Zm9vOmJhcg== next=kept": ("Zm9vOmJhcg",),
        "awsCredentialFile=/home/u/.aws/creds": ("/home/u/.aws",),
        "X_API_KEY_VALUE: 'q\\'w e r'": ("w e r",),
        "MyClientSecretKey=s3cr3tv4lue": ("s3cr3tv4lue",),
        "refreshTokenOld = abc123def": ("abc123def",),
    }
    for line, secrets in cases.items():
        out = d.redact_activity(line)
        for secret in secrets:
            assert secret not in out, (line, out)
    assert '"next": "kept"' in d.redact_activity('{"password": "ab\\"cd efgh", "next": "kept"}')
    assert "next=kept" in d.redact_activity("proxyAuthorizationValue=Zm9vOmJhcg== next=kept")


def test_tower_row_shows_stderr_activity_keeps_waiting_age(mods, tmp_path):
    """Code review round 2: the rendered tower session row of a supervised run shows its
    newer stderr activity, redacted; the waiting-for-input age stays stdout's."""
    d, tower, root = mods
    _rec, ev = _live(d, root, tmp_path, stdout="asked a question\n",
                     stderr=f"step 3 of 5 token={LEAK}\n")
    _age(ev / "stdout.log", 30)
    _age(ev / "stderr.log", 1)
    row = next(s for s in tower.sessions(root) if s["branch"] == "7-x")
    assert row["minutes_since_output"] == 30 and row["last_output"] == "asked a question"
    shown = tower.render({**tower.build(root), "sessions": [row]})
    line = next(ln for ln in shown.splitlines() if ln.strip().startswith("- 7-x:"))
    assert "activity 1 min ago (stderr): step 3 of 5" in line, line
    assert "30 min ago: asked a question" in line and LEAK not in shown, line


def test_redaction_masks_a_whole_multi_parameter_authorization_header(mods):
    """Code review round 3: an unquoted authorization value with several parameters (Digest)
    is masked to the end of its line, not only its scheme and first parameter."""
    d, _tower, _root = mods
    line = 'Authorization: Digest username="u", realm="r", nonce="n1", response="6629fae49393a053"'
    out = d.redact_activity(line)
    assert "6629fae49393a053" not in out and "nonce" not in out and out.startswith("Authorization: ")
    assert d.redact_activity('{"proxyAuthorization": "Basic abc==", "phase": "plan"}').endswith('"phase": "plan"}')
