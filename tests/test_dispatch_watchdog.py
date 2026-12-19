"""U4.1 dwell limits (`autopilot.dwell`): hold only, never on an owner wait, once per stale
state, and a restart does not reset the clock (AC-8). Synthetic fixtures only."""
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from test_dispatch_chain_table import _chain_setup


def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def dwell_case(render_ro, tmp_path, monkeypatch):
    case = _chain_setup(render_ro, tmp_path, monkeypatch)
    d, root = case[0], case[1]
    # owner_questions commits through plain git: give the repo an identity (CI runners have none)
    _git(root, "config", "user.name", "t")
    _git(root, "config", "user.email", "t@t")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "base")
    _git(root, "checkout", "-q", "-b", "work")
    monkeypatch.setattr(d, "watch_prompts", lambda *_a, **_kw: [])
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_kw: None)
    flags = {"dwell": True}
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: flags, raising=False)
    return (*case, flags)


def _holds(d, root, reason=None):
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
    return [r for r in rows if r.get("kind") == "hold" and (reason is None or r["reason"] == reason)]


def _stale_started(d, rec, rep, reports, root, hours=5):
    """A real `started` report, written by report.py from the worker's checkout (so it carries
    the `head` pin), aged `hours`."""
    then = int(time.time()) - hours * 3600
    rec.update(phase="execute", started=then)
    written = d._report.write_report(root, "started", issue=42, note="", worker="work", model="m")
    assert written["head"] == _git(root, "rev-parse", "work")
    rep.clear()
    rep.update({**written, "epoch": then})
    reports[:] = [dict(rep)]


def _age_clocks(d, root, hours):
    """Time passes: every first-seen clock moves `hours` into the past."""
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / d.DWELL_FILE
    clocks = json.loads(path.read_text())
    path.write_text(json.dumps({k: v - hours * 3600 for k, v in clocks.items()}))


def test_dwell_fires_once_on_a_stale_started_and_a_restart_keeps_the_clock(dwell_case):
    d, root, rec, rep, _records, reports, events, _flags = dwell_case
    _stale_started(d, rec, rep, reports, root)
    d.autopilot(root)
    d.autopilot(root)
    held = _holds(d, root, "dwell")
    assert len(held) == 1 and held[0]["scope"] == "record:work"
    assert held[0]["detail"]["state"] == "started" and held[0]["detail"]["limit_hours"] == 4
    # the session restarts on the same head and reports `started` again: same clock, same hold
    now = int(time.time())
    rec.update(started=now)
    reports.append({**rep, "epoch": now})
    d.autopilot(root)
    assert len(_holds(d, root, "dwell")) == 1
    assert events == [("drain",)] * 3  # hold only: nothing stopped, nothing queued


def test_dwell_a_state_change_at_the_same_head_keeps_the_clock(dwell_case):
    """U4.1: the head ages from its first pinned report, against the current state's limit —
    `started` 3 h ago (under its 4 h), then `blocked` at the same head now (2 h): held."""
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    _stale_started(d, rec, rep, reports, root, hours=3)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    blocked = d._report.write_report(root, "blocked", issue=42, note="red", worker="work", model="m",
                                     blocked_class="red")
    reports.append(blocked)
    d.autopilot(root)
    [held] = _holds(d, root, "dwell")
    assert held["detail"]["state"] == "blocked" and held["detail"]["limit_hours"] == 2


def test_dwell_under_the_limit_and_flag_off_do_nothing(dwell_case):
    d, root, rec, rep, _records, reports, _events, flags = dwell_case
    _stale_started(d, rec, rep, reports, root, hours=9)
    flags["dwell"] = False
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    assert not (d.common_dir(root) / d.DISPATCH_DIR / "queue" / "dwell.json").exists()
    flags["dwell"] = True
    _stale_started(d, rec, rep, reports, root, hours=3)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []


_Q_BLOCK = """- DECISION NEEDED 2026-12-17 owner: Which list order does the overview use?
  - frame: the overview lists items; the worker stopped at the sort order
  - option A: newest first effect: you see fresh items at once
  - option B: by name effect: you find a known item faster
  - recommendation: A fresh items matter most in daily use
  - reversible: yes — the order is one line of code
"""


@pytest.mark.parametrize("wait", ["question", "open veto", "closed veto"])
def test_dwell_never_fires_on_an_owner_wait(dwell_case, wait):
    """Real records: a `blocked --class decision` report written by report.py, or a decision
    `owner_questions.py ask` proceeded on the recommendation whose veto window the tower
    reads as open (unanswered, not vetoed) — the record waits on the owner: no clock, one
    `owner-wait` hold. A closed window is no wait: the clock runs."""
    import datetime as dt
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    then = int(time.time()) - 30 * 3600
    rec.update(phase="plan", started=then)
    if wait != "question":
        import owner_questions as oq
        home = Path(d.__file__).parents[2]
        (root / "docs/process").mkdir(parents=True)
        shutil.copy(home / "docs/process/model-policy.json", root / "docs/process/model-policy.json")
        plan = ".process-work/plans/2026-12-17-42-work.md"
        (root / plan).parent.mkdir(parents=True)
        (root / plan).write_text("# Feature\n\ntier: 1\nissue: #42\n\n## Decisions\n\n- DECISION 2026-12-17 x: start.\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "plan")
        asked = dt.datetime.now(dt.timezone.utc) - (dt.timedelta(days=30) if wait == "closed veto" else dt.timedelta())
        assert oq.ask(root, plan, _Q_BLOCK.encode(), now=asked) == 0  # proceeded on the recommendation
    written = d._report.write_report(root, "blocked", issue=42, note="DECISION NEEDED …", worker="work", model="m",
                                     blocked_class="decision" if wait == "question" else "red")
    rep.clear()
    rep.update({**written, "epoch": then})
    reports[:] = [rep]
    d.autopilot(root)
    d.autopilot(root)
    waits = _holds(d, root, "owner-wait")
    if wait == "closed veto":
        assert waits == []
        _age_clocks(d, root, 5)  # the clock runs from the first sight of this head
        d.autopilot(root)
        assert [h["detail"]["state"] for h in _holds(d, root, "dwell")] == ["blocked"]
        return
    assert _holds(d, root, "dwell") == []
    assert len(waits) == 1 and waits[0]["source"] == "dwell"
    assert waits[0]["detail"]["why"] == ("open question" if wait == "question" else "veto window")


def test_dwell_an_open_owner_question_without_a_decision_report_is_an_owner_wait(dwell_case):
    """AC-8: the plan already holds an open owner question (`ask` on an irreversible block left
    a waiting `DECISION NEEDED … owner` line) while the latest report is still `started`: an
    `owner-wait` hold, never a dwell alarm — and work queued for that branch runs no clock."""
    import owner_questions as oq
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    home = Path(d.__file__).parents[2]
    (root / "docs/process").mkdir(parents=True)
    shutil.copy(home / "docs/process/model-policy.json", root / "docs/process/model-policy.json")
    plan = ".process-work/plans/2026-12-17-42-work.md"
    (root / plan).parent.mkdir(parents=True)
    (root / plan).write_text("# Feature\n\ntier: 1\nissue: #42\n\n## Decisions\n\n- DECISION 2026-12-17 x: start.\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "plan")
    irreversible = _Q_BLOCK.replace("reversible: yes — the order is one line of code",
                                    "reversible: no — the order is part of the data")
    assert oq.ask(root, plan, irreversible.encode()) == oq.EXIT_WAITS  # waits for the owner
    _stale_started(d, rec, rep, reports, root, hours=30)
    d._queue_save(root, [{"issue": 42, "phase": "execute", "tier": 1, "branch": "work"}])
    d.autopilot(root)
    _age_clocks(d, root, 30)  # long past every limit, the queued entry's included
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    [held] = _holds(d, root, "owner-wait")
    assert held["scope"] == "record:work" and held["detail"]["why"] == "open question"
    assert held["detail"]["state"] == "started"


def test_dwell_a_bare_decision_needed_line_is_an_owner_wait(dwell_case):
    """AC-8: a committed `DECISION NEEDED … owner` line without ` — q=<id>` still asks the
    owner: an `owner-wait` hold, never a dwell alarm (verify A2 finding 5)."""
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    plan = ".process-work/plans/2026-12-17-42-work.md"
    (root / plan).parent.mkdir(parents=True)
    (root / plan).write_text("# Feature\n\ntier: 1\nissue: #42\n\n## Decisions\n\n"
                             "- DECISION NEEDED 2026-12-17 owner: which order ships first?\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "plan")
    _stale_started(d, rec, rep, reports, root, hours=30)
    d.autopilot(root)
    _age_clocks(d, root, 30)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    [held] = _holds(d, root, "owner-wait")
    assert held["detail"]["why"] == "open question"


def test_dwell_clocks_a_record_without_report_and_a_pending_queue_entry(dwell_case):
    """No report pinned to the head: the clock starts at the first tick that sees the head."""
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    rec.update(phase="plan", started=int(time.time()) - 5 * 3600)
    reports.clear()
    old = int(time.time()) - 3 * 3600
    d._queue_save(root, [{"intent": {"id": "i1", "at": old, "state": "pending", "start": {
        "issue": 43, "phase": "plan", "tier": None, "refs": [],
        **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
        **{k: None for k in ("branch", "title", "harness", "cls", "track", "over_wip", "brief",
                             "umbrella", "part")}}}}])
    d.autopilot(root)
    assert {h["scope"] for h in _holds(d, root, "dwell")} == {"queue:i1"}
    _age_clocks(d, root, 5)
    d.autopilot(root)
    scopes = {h["scope"]: h["detail"] for h in _holds(d, root, "dwell")}
    assert set(scopes) == {"record:work", "queue:i1"}
    assert scopes["record:work"]["state"] == "no-report"


def test_dwell_a_new_head_starts_its_own_clock(dwell_case):
    """A report pinned to an older head never ages a new head: no hold on the new head until
    its own clock (first sight, or its own pinned report) passes the limit."""
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    _stale_started(d, rec, rep, reports, root)  # pinned to the old head
    _git(root, "commit", "-q", "--allow-empty", "-m", "new head")
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    rec.update(started=int(time.time()))
    reports.append({**rep, "epoch": int(time.time())})  # still the old head's report
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    _age_clocks(d, root, 5)
    d.autopilot(root)
    [held] = _holds(d, root, "dwell")
    assert held["detail"]["head"] == _git(root, "rev-parse", "work")


def test_a_failed_channel_stays_on_the_board_and_is_retried(dwell_case, monkeypatch):
    """Delivery: a configured channel without a working transport leaves the hold on the
    board with one delivery row; a retry adds a row only when it succeeds."""
    d, root, *_ = dwell_case
    monkeypatch.setattr(d, "load_policy", lambda *_a, **_kw: {"decision_channel": "SendMessage to 'steward'"})
    sent = []
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: sent.append(hold["id"]) and False)
    hid = d.deliver_hold(root, "repo:test", "probe", "x", stamp=1)
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    rows = path.read_text().splitlines()
    d.deliver_hold(root, "repo:test", "probe", "x", stamp=1)
    assert path.read_text().splitlines() == rows and len(sent) == 2
    [held] = [h for h in d.open_holds(root) if h["id"] == hid]
    assert held["delivery"]["via"] == "board" and held["delivery"]["ok"] is False
    monkeypatch.setattr(d, "HOLD_SENDER", lambda channel, hold: True)
    d.deliver_hold(root, "repo:test", "probe", "x", stamp=1)
    assert len(path.read_text().splitlines()) == len(rows) + 1
    [held] = [h for h in d.open_holds(root) if h["id"] == hid]
    assert held["delivery"]["via"] == "channel" and held["delivery"]["ok"] is True


def _umbrella_commit(root, files: dict, message: str):
    _git(root, "checkout", "-q", "main")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
        _git(root, "add", rel)
    _git(root, "commit", "-q", "-m", message)
    _git(root, "push", "-q", "--no-verify", "origin", "main")
    _git(root, "checkout", "-q", "42-beta")


def test_dwell_never_fires_on_a_waiting_umbrella_part(dwell_case):
    """U3.5: a part whose predecessor has not landed is `waiting` — no clock runs on it; once
    the predecessor lands, its clock starts at the first tick that sees that, not at its old
    report and not at the last tick that saw it waiting (a gap longer than the limit)."""
    d, root, rec, rep, _records, reports, _events, _flags = dwell_case
    origin = root.parent / f"{root.name}-origin.git"
    _git(root.parent, "init", "-q", "--bare", str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "--no-verify", "origin", "main")
    _git(root, "checkout", "-q", "-b", "42-beta", "work")
    _umbrella_commit(root, {".process-work/umbrellas/2026-07-04-package.md": (
        "# Package\n\n"
        "umbrella-part: a issue=#41 branch=41-alpha plan=2026-07-04-alpha owns=app/\n"
        "umbrella-part: b issue=#42 branch=42-beta plan=2026-07-04-beta owns=frontend/ after=a\n")},
        "register umbrella")
    then = int(time.time()) - 5 * 3600  # a `started` report 5 h old, past the 4 h limit
    rec.update(branch="42-beta", phase="execute", started=then)
    written = d._report.write_report(root, "started", issue=42, note="", worker="42-beta", model="m")
    rep.clear()
    rep.update({**written, "epoch": then})
    reports[:] = [dict(rep)]
    assert d._umbrella_waiting(root) == {"42-beta", 42}
    d.autopilot(root)
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []
    _age_clocks(d, root, 10)  # the controller is off overnight, longer than the 4 h limit
    _umbrella_commit(root, {".process-work/plans/archive/2026-07-04-alpha.md":
                            "# Alpha\n\ntier: 1\nissue: #41\n\n- [x] Implement\n"}, "a lands")
    assert d._umbrella_waiting(root) == set()
    d.autopilot(root)
    assert _holds(d, root, "dwell") == []  # the clock starts at the first tick that sees the wait over
    _age_clocks(d, root, 5)
    d.autopilot(root)
    assert len(_holds(d, root, "dwell")) == 1


# --- U4.2 budget (`autopilot.budget`): display only — armed, it decides nothing (AC-9) ---

BUDGET = {"budget": True, "budget_limits": {"per_start": 10, "issue": 10}}


@pytest.fixture
def budget_case(render, tmp_path):
    import os
    import signal
    from types import SimpleNamespace

    from test_dispatch import _fake_command, _load_dispatch, _repo
    out = render(tmp_path / "repo", {"project_name": "b", "modules": {}})
    _repo(out)
    launches = tmp_path / "launches"
    _fake_command(out, f'echo "$PROCESS_PHASE $PROCESS_WORKER $$" >> {launches}\nexec sleep 30\n')
    d = _load_dispatch(out)

    def lines():
        return launches.read_text().splitlines() if launches.exists() else []

    def kill():
        for ln in lines():
            try:
                os.killpg(int(ln.split()[-1]), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, ValueError):
                pass
        time.sleep(0.3)

    def policy(block):
        pol = out / "docs/process/model-policy.json"
        data = json.loads(pol.read_text())
        data["autopilot"] = block
        pol.write_text(json.dumps(data))

    def start(branch, issue=7):
        return d.start(out, issue=issue, phase="plan", tier=1, branch=branch, title=None, dry_run=False)

    def launched():
        time.sleep(1.0)  # a fake worker writes its line asynchronously
        return len(lines())

    case = SimpleNamespace(d=d, out=out, kill=kill, policy=policy, start=start, launched=launched)
    yield case
    kill()


def test_budget_shadow_over_its_limit_refuses_and_reserves_nothing(budget_case):
    """Armed past its limit, issue 7 runs exactly like issue 8 did flags-off: the same starts,
    queue and records; no refusal, no ledger."""
    c = budget_case

    def run(issue):
        before = c.launched()
        rcs = [c.start(f"b{issue}", issue), c.start(f"b{issue}x", issue)]
        c.d.queue_add(c.out, issue=issue, phase="plan", tier=1, branch=f"b{issue}y")
        c.d.drain(c.out)
        queued = [(e["phase"], e["branch"][2:]) for e in c.d.queue_load(c.out) if e["issue"] == issue]
        recs = sorted(r["branch"][2:] for r in c.d.records(c.out) if r["issue"] == issue)
        return rcs, c.launched() - before, queued, recs

    pol = c.out / "docs/process/model-policy.json"
    pol.write_text(json.dumps({**json.loads(pol.read_text()), "max_workers": 8}))  # both issues fit
    c.policy({"budget": False})
    off = run(8)
    c.policy(BUDGET)
    assert run(7) == off and off[0] == [0, 0]
    assert _holds(c.d, c.out, "launch-refused") == []
    assert not (c.d.common_dir(c.out) / "process-budget.json").exists()


def test_budget_shadow_shows_the_estimate_on_the_tick(budget_case, capsys):
    c = budget_case
    c.policy(BUDGET)
    assert c.start("b7") == 0 and c.start("b7x") == 0
    capsys.readouterr()
    c.d.autopilot(c.out)
    out = capsys.readouterr().out
    assert "budget (estimate, per_start x starts; shadow" in out and "#7: 20 of 10" in out


def test_budget_flag_off_shows_nothing(budget_case, capsys):
    c = budget_case
    c.policy({"budget": False, "budget_limits": {"per_start": 10, "issue": 10}})
    assert c.start("b7") == 0
    capsys.readouterr()
    c.d.autopilot(c.out)
    assert "budget" not in capsys.readouterr().out
