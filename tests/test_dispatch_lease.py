"""A1 active controller lease and A2 cold start (stream A plan, 2026-12-19).

Real entry points only: the `dispatch.py lease` and `hold ack` CLI, a real `start` (dry run), the
autopilot tick and the tower board. The policy is valid on both revisions: a fixture writes a key
only when the revision's validator knows it, so the base fails on an assertion."""
import contextlib
import io
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_dispatch import _load_dispatch, _repo


@pytest.fixture
def lw(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "l", "modules": {}})
    _repo(out)
    d = _load_dispatch(out)
    return SimpleNamespace(d=d, out=out, tmp=tmp_path)


def _known(d) -> set:
    return set(getattr(d, "AUTOPILOT_FLAGS", ())) | set(getattr(d, "AUTOPILOT_SETTINGS", ()))


def _policy(w, autopilot: dict, **top) -> None:
    """The tracked policy with an `autopilot` block of the keys this revision knows."""
    pol = w.out / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["autopilot"] = {k: v for k, v in autopilot.items() if k in _known(w.d)}
    data.update(top)
    pol.write_text(json.dumps(data))


def _cli(w, *args) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        try:
            rc = w.d.main(["--root", str(w.out), *args])
        except SystemExit as exc:  # the base has no such subcommand: argparse exits 2
            rc = exc.code if isinstance(exc.code, int) else 2
    return rc, buf.getvalue()


def _cli_quiet(w, *args) -> int:
    """The CLI from a thread: no stdout capture (redirect_stdout is process-wide)."""
    try:
        return w.d.main(["--root", str(w.out), *args])
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2


def _claim(w, session, *extra) -> tuple[int, str | None]:
    rc, text = _cli(w, "lease", "claim", "--harness", "claude", "--session", session, *extra)
    cred = next((ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.startswith("credential:")), None)
    return rc, cred


def _lease_file(w) -> Path:
    return w.d.common_dir(w.out) / "process-tower" / "controller.json"


def _generation(w):
    try:
        return json.loads(_lease_file(w).read_text()).get("generation")
    except (OSError, ValueError):
        return None


def _rows(w, kind):
    path = w.d.common_dir(w.out) / w.d.DISPATCH_DIR / "queue" / "holds.jsonl"
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()] if path.is_file() else []
    return [r for r in rows if r.get("kind") == kind]


def _ack(w, hid, cred) -> int:
    return _cli(w, "hold", "ack", hid, "--credential", cred or "-")[0]


# --- AC-2: L1 ----------------------------------------------------------------------------------

def test_only_the_live_holder_acknowledges_a_delivered_hold(lw):
    w = lw
    _policy(w, {"lease": True})
    early = w.d.deliver_hold(w.out, "repo:early", "probe", "x", stamp=1)  # before any lease
    rc, cred_a = _claim(w, "A", "--channel", "SendMessage to 'A'")
    assert rc == 0 and cred_a and _generation(w) == 1
    assert "credential_sha256" in json.loads(_lease_file(w).read_text())
    assert cred_a not in _lease_file(w).read_text()  # only its hash is stored
    # a hold without a delivery to the holder: refused, nothing written
    assert _ack(w, early, cred_a) == 3 and _rows(w, "ack") == []
    hid = w.d.deliver_hold(w.out, "repo:one", "probe", "x", stamp=1)  # delivered to generation 1
    assert any(r.get("generation") == 1 and r.get("session") == "A" for r in _rows(w, "delivery") if r["id"] == hid)
    assert _ack(w, hid, "0" * 32) == 3 and _rows(w, "ack") == []  # a stale or wrong credential
    assert _ack(w, hid, cred_a) == 0  # the live holder, a hold delivered to it: accepted once
    assert [(r["id"], r["generation"]) for r in _rows(w, "ack")] == [(hid, 1)]
    assert _ack(w, hid, cred_a) == 3 and len(_rows(w, "ack")) == 1  # a second ack
    # the same session renews: the generation stays
    assert _claim(w, "A", "--credential", cred_a)[0] == 0 and _generation(w) == 1
    # another session takes over only with --take-over
    assert _claim(w, "B")[0] == 3 and _generation(w) == 1
    rc, cred_b = _claim(w, "B", "--take-over")
    assert rc == 0 and cred_b and cred_b != cred_a and _generation(w) == 2
    two = w.d.deliver_hold(w.out, "repo:two", "probe", "x", stamp=1)  # delivered to generation 2
    # the former holder, with its former credential, on a hold of the current generation
    assert _ack(w, two, cred_a) == 3 and len(_rows(w, "ack")) == 1

    # a take-over landing in a pause after credential validation: it waits for the append
    paused, go = threading.Event(), threading.Event()
    real = getattr(w.d, "_ack_validated", None)

    def pause(*a, **k):
        paused.set()
        go.wait(10)
        return real(*a, **k) if real else None
    w.d._ack_validated = pause
    acker = threading.Thread(target=lambda: _cli_quiet(w, "hold", "ack", two, "--credential", cred_b))
    acker.start()
    assert paused.wait(10), "the ack never reached its validated point"
    taker = threading.Thread(target=lambda: _cli_quiet(w, "lease", "claim", "--harness", "codex",
                                                       "--session", "C", "--take-over"))
    taker.start()
    time.sleep(0.5)
    assert taker.is_alive() and _generation(w) == 2  # the take-over waits on the lease lock
    go.set()
    acker.join(10)
    taker.join(10)
    w.d._ack_validated = real
    assert _generation(w) == 3
    acks = [(r["id"], r["generation"]) for r in _rows(w, "ack")]
    assert acks == [(hid, 1), (two, 2)]  # the ack landed under generation 2, before the take-over
    held = {h["id"]: h for h in w.d.open_holds(w.out)}
    assert not [a for a in held[two].get("acks", []) if a.get("generation") == 3]  # none for the new holder

    # an ack after expiry
    lease = json.loads(_lease_file(w).read_text())
    rc, cred_d = _claim(w, "D", "--take-over")
    assert rc == 0 and _generation(w) == 4
    three = w.d.deliver_hold(w.out, "repo:three", "probe", "x", stamp=1)
    lease = json.loads(_lease_file(w).read_text())
    lease["expires"] = int(time.time()) - 5
    _lease_file(w).write_text(json.dumps(lease))
    assert _ack(w, three, cred_d) == 3
    # disarmed: the live holder's ack of a delivered hold is refused
    rc, cred_e = _claim(w, "E")
    assert rc == 0 and _generation(w) == 5
    four = w.d.deliver_hold(w.out, "repo:four", "probe", "x", stamp=1)
    _policy(w, {"lease": False})
    assert _ack(w, four, cred_e) == 3
    assert [(r["id"], r["generation"]) for r in _rows(w, "ack")] == [(hid, 1), (two, 2)]

    # two concurrent claims leave exactly one generation
    _policy(w, {"lease": True})
    assert _cli(w, "lease", "release", "--credential", cred_e)[0] == 0
    before = _generation(w)
    barrier = threading.Barrier(2)
    codes = []

    def claim(session):
        barrier.wait(5)
        codes.append(_cli_quiet(w, "lease", "claim", "--harness", "claude", "--session", session))
    threads = [threading.Thread(target=claim, args=(s,)) for s in ("F", "G")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(codes) == [0, 3] and _generation(w) == before + 1


# --- AC-3: the worker prompt names the live lease's channel ------------------------------------

def test_the_worker_prompt_names_the_live_lease_channel(lw, monkeypatch, capsys):
    w = lw
    _policy(w, {"lease": True}, decision_channel="SendMessage to 'steward'")
    seen: list[str] = []
    real = w.d.build_argv
    monkeypatch.setattr(w.d, "build_argv",
                        lambda pol, model, prompt, *a, **k: seen.append(prompt) or real(pol, model, prompt, *a, **k))

    def prompt():
        assert w.d.start(w.out, issue=7, phase="plan", tier=2, branch="7-work", title=None, dry_run=True) == 0
        return seen[-1]
    assert "reach the steward live via SendMessage to 'steward'" in prompt()  # armed, no lease: the policy's
    assert _claim(w, "T", "--channel", "SendMessage to 'tower'")[0] == 0
    text = prompt()
    assert "SendMessage to 'tower'" in text and "SendMessage to 'steward'" not in text
    assert _claim(w, "U", "--take-over")[0] == 0  # a live lease without a channel: none
    text = prompt()
    assert "reach the steward live" not in text and "SendMessage" not in text
    lease = json.loads(_lease_file(w).read_text())
    lease["expires"] = int(time.time()) - 5
    _lease_file(w).write_text(json.dumps(lease))
    assert "reach the steward live via SendMessage to 'steward'" in prompt()  # expired: the policy's
    # a non-Claude local cell names none and keeps the report route
    assert _claim(w, "V", "--channel", "SendMessage to 'tower'")[0] == 0
    pol = json.loads((w.out / "docs/process/model-policy.json").read_text())
    pol["tiers"]["3"]["plan"] = {"model": "gpt-x",
                                 "command": "codex exec --model {model} --sandbox read-only {prompt}"}
    (w.out / "docs/process/model-policy.json").write_text(json.dumps(pol))
    monkeypatch.setattr(w.d, "runnable", lambda _argv: None)
    capsys.readouterr()
    assert w.d.start(w.out, issue=7, phase="plan", tier=3, branch="7-work", title=None, dry_run=True) == 0
    assert "SendMessage" not in seen[-1] and "report.py" in seen[-1]
    out = capsys.readouterr().out
    assert "decision_channel omitted: `" in out and "cell has no live channel" in out


# --- AC-4: the board names the recipient and the ack -------------------------------------------

def _tower(w, *args):
    run = subprocess.run([sys.executable, str(w.out / "scripts/process/tower.py"), *args],
                         cwd=w.out, capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    return run.stdout


def test_the_board_names_the_recipient_and_the_ack(lw):
    w = lw
    _policy(w, {"lease": True})
    old = w.d.deliver_hold(w.out, "repo:old", "probe", "x", stamp=1)  # open before any lease
    rc, cred = _claim(w, "A", "--channel", "SendMessage to 'A'")
    assert rc == 0
    w.d.autopilot(w.out)  # the tick delivers every open hold to the live generation once
    w.d.autopilot(w.out)
    deliveries = [r for r in _rows(w, "delivery") if r["id"] == old and r.get("generation") is not None]
    assert [(r["generation"], r["session"]) for r in deliveries] == [(1, "A")]
    assert _ack(w, old, cred) == 0
    assert _claim(w, "B", "--take-over")[0] == 0
    w.d.autopilot(w.out)
    deliveries = [r for r in _rows(w, "delivery") if r["id"] == old and r.get("generation") is not None]
    assert [(r["generation"], r["session"]) for r in deliveries] == [(1, "A"), (2, "B")]
    table = json.loads(_tower(w, "--json", "--section", "board"))
    lease = table.get("lease") or {}
    assert lease.get("session") == "B" and lease.get("generation") == 2 and lease.get("live") is True
    [row] = [h for h in table["board"] if h["id"] == old]
    assert [d["generation"] for d in row.get("deliveries", [])] == [1, 2]
    assert [a["generation"] for a in row.get("acks", [])] == [1]
    text = _tower(w)
    assert "controller lease: claude/B gen 2" in text
    assert f"{old} [probe]" in text and "delivered gen 1,2" in text and "ack gen 1" in text
    # an unreadable lease file holds `lease-unreadable`, and nothing can be acknowledged
    _lease_file(w).write_text("{torn")
    w.d.autopilot(w.out)
    assert [h["scope"] for h in w.d.open_holds(w.out) if h.get("reason") == "lease-unreadable"] == ["repo:lease"]
    assert "controller lease: unreadable" in _tower(w)
