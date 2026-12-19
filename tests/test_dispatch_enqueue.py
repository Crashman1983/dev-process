import copy
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_dispatch import _commit_file, _git, _load_dispatch, _origin_pair, _repo


@pytest.fixture
def local(render, tmp_path):
    root = render(tmp_path / "controller", {"project_name": "enqueue", "modules": {}})
    _repo(root)
    return _load_dispatch(root), root


def _start_cli(d, root, *args, issue=42, phase="plan"):
    return d.main(["--root", str(root), "start", "--issue", str(issue), "--phase", phase, *args])


def _chain_drain(d, root):
    with d._ChainLock(root):
        return d.drain(root, True)


def test_default_start_and_dry_run_unchanged(local, monkeypatch):
    d, root = local
    seen = []
    monkeypatch.setattr(d, "start", lambda *_a, **kw: seen.append(kw) or 3)
    assert _start_cli(d, root, "--harness", "codex") == 3
    assert _start_cli(d, root, "--harness", "antigravity", "--dry-run", "--enqueue") == 3
    assert [(k["harness"], k["dry_run"]) for k in seen] == [("codex", False), ("antigravity", True)]
    assert not (d.common_dir(root) / d.DISPATCH_DIR).exists()


def test_legacy_drain_explains_a_silent_refusal(local, monkeypatch, capsys):
    d, root = local
    d.queue_add(root, issue=42, phase="plan", tier=None, branch=None)
    queued = d.queue_load(root)
    monkeypatch.setattr(d, "start", lambda *_a, **_kw: 3)

    assert d.drain(root) == 0
    assert capsys.readouterr().err == "dispatch: queued #42 plan waits — refused (no reason printed)\n"
    assert d.queue_load(root) == queued


@pytest.mark.parametrize("legacy", [False, True])
def test_enqueue_returns_busy_without_acknowledgement(local, capsys, legacy):
    d, root = local
    path = d._record_path(root, "queue")
    if legacy:
        path.write_text('[{"issue": 43, "phase": "plan"}]')
        lock = d._FileLock(d._records_dir(root) / d.START_LOCK)
    else:
        lock = d._QueueLock(root)
    with lock:
        assert _start_cli(d, root, "--enqueue") == 75
    assert capsys.readouterr().out == ""
    assert not d._queue_path(root).exists()
    if legacy:
        assert path.read_text() == '[{"issue": 43, "phase": "plan"}]'


@pytest.mark.parametrize("phase, extras", [("review", ["--plan-review"]), ("build", [
    "--owner-approved", "--stale-plan-ok", "--brief", "  original  ", "--ref", "README.md",
    "--ref", "docs/foo.md", "--umbrella", "group", "--part", "part", "--over-wip", "approved"])])
def test_deferred_start_matches_foreground_inputs(local, monkeypatch, phase, extras):
    d, root = local
    seen = []
    monkeypatch.setattr(d, "start", lambda *_a, **kw: seen.append(kw) or 0)
    args = ["--tier", "2", "--title", "literal title", "--branch", "feature", "--harness", "codex",
            "--class", "design", *extras]
    assert _start_cli(d, root, *args, phase=phase) == 0
    assert _start_cli(d, root, *args, "--enqueue", phase=phase) == 0
    assert len(seen) == 1
    assert _chain_drain(d, root) == 0
    assert seen[-1].pop("_queued_intent") is True
    assert seen[0] == seen[1]


@pytest.mark.parametrize("phase", ["plan", "build", "review"])
def test_drop_tagged_start_by_effective_phase(local, phase):
    d, root = local
    assert _start_cli(d, root, "--plan-review", "--enqueue", phase=phase) == 0
    payload = json.loads(d._queue_path(root).read_bytes())[0]["intent"]["start"]
    assert payload["phase"] == phase and payload["plan_review"] is True

    selector = ["--plan-review"] if phase == "review" else []
    assert d.main(["--root", str(root), "queue", "drop", "--issue", "42", "--phase", phase, *selector]) == 0
    assert d.queue_load(root) == []


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("damage", ["json", "row", "read", "injected_kw", "track", "over_wip"])
def test_queue_damage_preserves_bytes_and_pending_rows(local, monkeypatch, legacy, damage):
    d, root = local
    assert _start_cli(d, root, "--enqueue") == 0
    live = d._queue_path(root)
    p = d._record_path(root, "queue") if legacy else live
    if legacy:
        live.rename(p)
    data = json.loads(p.read_bytes())
    if damage == "injected_kw":
        data[0]["intent"]["start"]["dry_run"] = True
    if damage in ("track", "over_wip"):
        data[0]["intent"]["start"][damage] = " \t"
    if damage == "row":
        data.append({"issue": [], "phase": "plan"})
    p.write_text("[" if damage == "json" else json.dumps(data))
    original = p.read_bytes()
    if damage == "read":
        read = type(p).read_text

        def denied(self, *a, **kw):
            if self == p:
                raise PermissionError("fixture refused read")
            return read(self, *a, **kw)

        monkeypatch.setattr(type(p), "read_text", denied)
    monkeypatch.setattr(d, "start", lambda *_a, **kw: pytest.fail("launched from damaged queue"))
    assert _start_cli(d, root, "--enqueue", issue=43) != 0
    with pytest.raises(SystemExit):
        d.queue_drop(root, index=1)
    assert _chain_drain(d, root) != 0
    assert p.read_bytes() == original
    assert live.exists() != legacy


@pytest.mark.parametrize("intent_first", [False, True])
def test_collision_preserves_legacy_continuation_in_both_orders(local, intent_first):
    d, root = local
    if intent_first:
        assert _start_cli(d, root, "--enqueue") == 0
    d.queue_add(root, issue=42, phase="plan", tier=None, branch=None)
    assert _start_cli(d, root, "--enqueue") != 0
    data = d.queue_load(root)
    assert data[-1] == {"issue": 42, "phase": "plan", "tier": None, "branch": None}
    if intent_first:
        assert data[0]["intent"]["state"] == "held"
        assert d.queue_drop(root, issue=42, phase="plan") == 2
        assert d.queue_move(root, index=1, to=2) == 0
        assert d.queue_load(root)[1] == data[0]


@pytest.mark.parametrize("failure", ["marker", "settle", "raised", "success"])
def test_one_launch_after_interruption(local, monkeypatch, failure):
    d, root = local
    assert _start_cli(d, root, "--enqueue") == 0
    save = d._queue_save
    calls = []

    def start(*_a, **kw):
        assert d.queue_load(root)[0]["intent"]["state"] == "attempting"
        calls.append(kw)
        if failure == "raised":
            raise KeyboardInterrupt
        return 0

    def save_or_interrupt(root, rows):
        if failure == "marker" or (failure == "settle" and not rows):
            raise OSError("interrupted save")
        return save(root, rows)

    monkeypatch.setattr(d, "start", start)
    if failure == "raised":
        with pytest.raises(KeyboardInterrupt):
            _chain_drain(d, root)
    else:
        monkeypatch.setattr(d, "_queue_save", save_or_interrupt)
        assert _chain_drain(d, root) == (0 if failure == "success" else 1)
    assert len(calls) == (0 if failure == "marker" else 1)
    if failure == "marker":
        assert d.queue_load(root)[0]["intent"]["state"] == "pending"
    else:
        monkeypatch.setattr(d, "_queue_save", save)
        assert _chain_drain(d, root) == 0
        assert len(calls) == 1
        if failure != "success":
            assert d.controller_view(root)["items"][0]["status"] == "unknown"


def test_plain_drain_does_not_consume_intent(local, monkeypatch):
    d, root = local
    assert _start_cli(d, root, "--enqueue") == 0
    d.queue_add(root, issue=43, phase="plan", tier=None, branch=None)
    seen = []
    monkeypatch.setattr(d, "start", lambda *_a, **kw: seen.append(kw["issue"]) or 0)
    assert d.drain(root) == 0
    assert seen == [43]
    assert d.queue_load(root)[0]["intent"]["state"] == "pending"


def test_pending_idempotence_and_held_visibility(local, monkeypatch, capsys):
    d, root = local
    assert _start_cli(d, root, "--enqueue") == 0
    first = d.queue_load(root)[0]["intent"]["id"]
    assert _start_cli(d, root, "--enqueue") == 0
    assert capsys.readouterr().out.count(first) == 2
    assert _start_cli(d, root, "--enqueue", "--title", "different") != 0

    def refuse(*_a, **kw):
        raise SystemExit("fixture refused")

    monkeypatch.setattr(d, "start", refuse)
    assert _chain_drain(d, root) == 0
    item = d.controller_view(root)["items"][0]
    assert item["id"] == first and item["status"] == "hold"
    assert "fixture refused" in item["why"]
    assert _start_cli(d, root, "--enqueue") != 0
    assert d.queue_drop(root, index=1) == 0


def test_existing_valid_queue_serialization_unchanged(local):
    d, root = local
    p = d._record_path(root, "queue")
    old = [{"issue": 43, "phase": "plan", "tier": None, "branch": None}]
    p.write_text(json.dumps(old))
    assert _start_cli(d, root, "--enqueue") == 0
    assert not p.exists()
    assert json.loads(d._queue_path(root).read_bytes())[0] == old[0]


def test_queue_branch_advances_without_a_current_queue_file(local, monkeypatch):
    d, root = local
    _git(root, "checkout", "-qb", "queue")
    now = int(time.time())
    d._write_record(root, "queue", {"branch": "queue", "issue": 42, "phase": "plan", "started": now, "tier": 1})
    d._report.write_report(root, "planned", issue=42, note="", worker="queue", model="test")
    assert d.controller_view(root)["items"][0]["row"] == "plan.planned"
    assert not d._queue_path(root).exists()
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a: [])
    monkeypatch.setattr(d, "start", lambda *_a, **kw: 3)
    assert d.chain(root) == 0
    assert d.queue_load(root)[0]["branch"] == "queue"
    assert not d._record_path(root, "queue").exists()


def test_deferred_start_uses_fresh_origin_after_chain_prefetch(local, tmp_path, monkeypatch, capsys):
    d, controller = local
    root = _origin_pair(tmp_path)
    branch = "42-replan"
    _git(root, "branch", "-m", branch)
    path = ".process-work/plans/2026-12-08-42-replan.md"
    plan = "# Plan\n- tier: 2\n- issue: #42\n\n## Decisions\n- [ ] task 1\n"
    _commit_file(root, path, plan, "plan")
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    base = _git(root, "rev-parse", "main").stdout.strip()
    _commit_file(root, ".process-work/journal/review.md",
                 f"REVIEW work=42-plan tier=2 reviewer=fresh model=claude-opus-5 "
                 f"independence=bundle,non-implementing verdict=pass round=1 "
                 f"base={base} head={head} diff={'0' * 64}\n", "plan pass")
    _git(root, "push", "-q", "origin", branch)
    old = _git(root, "rev-parse", "HEAD").stdout.strip()
    monkeypatch.setattr(d, "load_policy", lambda *a, **kw: json.loads(
        (controller / "docs/process/model-policy.json").read_text()))
    monkeypatch.setattr(d, "ensure_worktree", lambda *_a, **kw: pytest.fail("stale tip entered launch"))
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **kw: [])
    assert _start_cli(d, root, "--enqueue", "--branch", branch, "--tier", "2", phase="execute") == 0
    d._write_record(root, branch, {"branch": branch, "issue": 42, "phase": "execute",
                                   "quick": True, "started": int(time.time())})
    d._report.write_report(root, "done", issue=42, note="", worker=branch, model="test")
    stop = d.stop

    def stop_then_move_origin(*args, **kw):
        assert stop(*args, **kw) == 0
        _commit_file(root, path, plan + "\nREPLAN work=42 round=2: rebuild — new design\n", "rebuild")
        _git(root, "push", "-q", "origin", branch)
        return 0

    monkeypatch.setattr(d, "stop", stop_then_move_origin)
    with d._remote_heads_scope(root, (branch,)):
        assert d._remote_head(root, branch) == old
        assert d.chain(root) == 0
        assert d._remote_head(root, branch) == old
    row = d.queue_load(root)[0]["intent"]
    assert row["state"] == "held"
    assert "REPLAN" in row["reason"]
    capsys.readouterr()
    assert _start_cli(d, root, "--branch", branch, "--tier", "2", phase="execute") == 3
    assert row["reason"] in capsys.readouterr().err


@pytest.mark.parametrize("tagged_first", [False, True])
def test_real_starts_share_lock_with_inferred_branch(local, monkeypatch, tagged_first):
    d, root = local
    policy_path = root / d.POLICY
    policy = json.loads(policy_path.read_bytes())
    policy.update(runner="tmux", command="printf %s {prompt}")
    policy_path.write_text(json.dumps(policy))
    monkeypatch.setattr(d, "disk_refusal", lambda *_a: None)
    monkeypatch.setattr(d, "held_lanes", lambda *_a: set())
    monkeypatch.setattr(d, "_pane_state", lambda *_a: "live")
    inside_launch = threading.Event()
    release_launch = threading.Event()
    second_at_lock = threading.Event()
    roles = threading.local()
    launched = []

    def launch(*args):
        launched.append(roles.tagged)
        inside_launch.set()
        assert release_launch.wait(10)
        return "@77", ""

    enter_lock = d._FileLock.__enter__

    def enter(self):
        if self.path.name == d.START_LOCK and roles.tagged != tagged_first:
            second_at_lock.set()
        return enter_lock(self)

    def start(tagged):
        roles.tagged = tagged
        return d.start(root, issue=42, branch=None, title="inferred", phase="plan",
                       tier=1, dry_run=False, **({"_queued_intent": True} if tagged else {}))

    monkeypatch.setattr(d, "_tmux_start", launch)
    monkeypatch.setattr(d._FileLock, "__enter__", enter)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(start, tagged_first)
        assert inside_launch.wait(10)
        second = pool.submit(start, not tagged_first)
        try:
            assert second_at_lock.wait(10)
            assert not second.done()
        finally:
            release_launch.set()
        assert (first.result(10), second.result(10)) == (0, 3)
    assert launched == [tagged_first]
    assert d._load_record(root, "42-inferred")[1]["state"] == "live"


@pytest.mark.parametrize("cell_override", [False, True])
def test_tagged_start_refuses_remote_policy(local, monkeypatch, cell_override):
    d, root = local
    base = d.load_policy(root)
    remote = copy.deepcopy(base)
    remote.setdefault("phases", {})["plan"] = {"remote": True}
    if cell_override:
        base["tiers"]["1"]["plan"] = {"model": "haiku", "harness": "antigravity"}
    monkeypatch.setattr(d, "load_policy",
                        lambda _, harness=None: remote if harness == "antigravity" or not cell_override else base)
    monkeypatch.setattr(d, "_remote_head", lambda *_a: pytest.fail("remote handoff entered"))
    assert _start_cli(d, root, "--enqueue", "--tier", "1") == 0
    assert _chain_drain(d, root) == 0
    assert "remote" in d.queue_load(root)[0]["intent"]["reason"]


@pytest.mark.parametrize("record_branch, requested_branch", [("Feat/a.b", "Feat__a.b"), ("elsewhere", "new")])
def test_tagged_occupancy_uses_the_effective_record_slot(local, monkeypatch, record_branch, requested_branch):
    d, root = local
    same_issue = record_branch == "elsewhere"
    d._write_record(root, record_branch, {"branch": record_branch, "phase": "plan",
                                        "issue": 42 if same_issue else 41, "remote": same_issue})
    monkeypatch.setattr(d, "ensure_worktree", lambda *_a, **kw: pytest.fail("occupied slot reached launch"))
    assert _start_cli(d, root, "--enqueue", "--branch", requested_branch) == 0
    assert _chain_drain(d, root) == 0
    assert "already has a dispatch record" in d.queue_load(root)[0]["intent"]["reason"]


def test_legacy_start_holds_its_damaged_record_slot(local, monkeypatch, capsys):
    d, root = local
    d._record_path(root, "42-work").write_text("{")
    d.queue_add(root, issue=42, phase="plan", tier=1, branch="42-work")
    monkeypatch.setattr(d, "ensure_worktree", lambda *_a, **kw: pytest.fail("damaged slot reached launch"))
    assert _chain_drain(d, root) == 0
    assert "dispatch record unknown" in capsys.readouterr().err
    assert d.queue_load(root)[0]["branch"] == "42-work"


def test_foreground_start_checks_liveness_of_legacy_records(local, monkeypatch, capsys):
    d, root = local
    now = int(time.time())
    d._write_record(root, "42-work", {"branch": "42-work", "issue": 42, "phase": "plan",
                                     "tier": "2-light", "started": now, "tmux_window": "@9"})
    monkeypatch.setattr(d, "_pane_state", lambda _window: "live")

    assert _start_cli(d, root, "--branch", "42-work", "--tier", "1") == 3
    assert "already has a live session" in capsys.readouterr().err


def test_preexisting_collision_is_held_before_legacy_launch(local, monkeypatch):
    d, root = local
    assert _start_cli(d, root, "--enqueue") == 0
    entries = d.queue_load(root)
    d._queue_save(root, [*entries, {"issue": 42, "phase": "plan", "tier": 1, "branch": None}])

    def start(_root, **kw):
        assert not kw.get("_queued_intent")
        assert d.queue_load(root)[0]["intent"]["state"] == "held"
        return 0

    monkeypatch.setattr(d, "start", start)
    assert d.drain(root) == 0
    assert d.queue_load(root)[0]["intent"]["state"] == "pending"
    assert _chain_drain(d, root) == 0
    assert d.queue_load(root)[0]["intent"]["state"] == "held"


@pytest.mark.parametrize("stderr, exits, code, reason", [
    ("dispatch:", False, 3, "refused (no reason printed)"),
    ("dispatch: not starting —", False, 3, "refused (no reason printed)"),
    ("dispatch: not starting — origin unavailable\ndispatch:", False, 3, "origin unavailable"),
    ("", True, " \t", "refused (no reason printed)"),
    ("dispatch: not starting — origin unavailable", True, 2, "origin unavailable"),
    ("", True, 0, "start exited 0 without confirming a launch"),
    ("", True, "  human diagnostic  ", "human diagnostic"),
])
def test_refused_intent_keeps_the_queue_readable(local, monkeypatch, stderr, exits, code, reason):
    d, root = local
    assert _start_cli(d, root, "--enqueue") == 0
    calls = []

    def start(*_a, **_kw):
        calls.append("start")
        print(stderr, file=sys.stderr)
        if exits:
            raise SystemExit(code)
        return code

    monkeypatch.setattr(d, "start", start)
    assert _chain_drain(d, root) == 0
    intent = d.queue_load(root)[0]["intent"]
    assert (intent["state"], intent["reason"]) == ("held", reason)
    assert _chain_drain(d, root) == 0
    assert calls == ["start"]
    assert d.queue_drop(root, index=1) == 0


def test_deferred_plan_review_uses_its_cell_and_inherits_track(local, monkeypatch):
    d, root = local
    path = root / d.POLICY
    policy = {"runner": "tmux", "command": "printf %s {prompt}",
              "tiers": {"2": {"plan_review": "sonnet"}}, "default": {}}
    path.write_text(json.dumps(policy))
    d._write_record(root, "42-work", {"branch": "42-work", "issue": 42, "phase": "plan",
                                     "track": "product", "started": int(time.time())})
    d._record_path(root, "42-work").unlink()
    seen = []

    def launch(session, window, worktree, argv, env, log):
        seen.append((env["PROCESS_MODEL"], env["PROCESS_TRACK"]))
        return "@77", ""

    monkeypatch.setattr(d, "disk_refusal", lambda *_a: None)
    monkeypatch.setattr(d, "held_lanes", lambda *_a: set())
    monkeypatch.setattr(d, "_tmux_start", launch)
    assert _start_cli(d, root, "--enqueue", "--plan-review", "--harness", "claude",
                      "--branch", "42-work", "--tier", "2", phase="review") == 0
    assert _chain_drain(d, root) == 0
    assert seen == [("sonnet", "product")]
    assert d.queue_load(root) == []


# --- U3.4 next package (`autopilot.next_package`, AC-11) -------------------------------------

def _arm(root, block):
    pol = root / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["autopilot"] = block
    pol.write_text(json.dumps(data))


def _intents(d, root):
    return [e["intent"] for e in d.queue_load(root) if "intent" in e]


def _holds_of(d, root, reason):
    return [h for h in d.open_holds(root) if h["reason"] == reason]


def _snapshot(d, root):
    q = d._queue_path(root)
    return (q.read_bytes() if q.exists() else None, sorted(r["branch"] for r in d.records(root)))


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    """A `gh` on PATH: `issue list` prints issues.json; `api …/issues/<n>/dependencies/blocked_by`
    prints blockers-<n>-p<page>.json, else blockers-<n>.json on page 1 ([] otherwise), or fails
    when blockers-<n>.err exists."""
    import os
    state = tmp_path / "gh-state"
    state.mkdir()
    bindir = tmp_path / "gh-bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(f"""#!/bin/sh
S={state}
case "$1" in
  issue) [ -f "$S/issue.err" ] && exit 1; cat "$S/issues.json" ;;
  api) n=$(echo "$2" | sed 's#.*/issues/\\([0-9]*\\)/.*#\\1#')
       p=$(echo "$2" | sed -n 's#.*[?&]page=\\([0-9]*\\).*#\\1#p'); p=${{p:-1}}
       [ -f "$S/blockers-$n.err" ] && exit 1
       if [ -f "$S/blockers-$n-p$p.json" ]; then cat "$S/blockers-$n-p$p.json"
       elif [ "$p" = 1 ] && [ -f "$S/blockers-$n.json" ]; then cat "$S/blockers-$n.json"; else echo '[]'; fi ;;
  *) exit 1 ;;
esac
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    def issues(*numbers, label="ready-for-agent", blocked=()):
        rows = [{"number": n, "labels": [{"name": label}] + ([{"name": "blocked"}] if n in blocked else [])}
                for n in numbers]
        (state / "issues.json").write_text(json.dumps(rows))
    issues.state = state
    return issues


def _tick_line(d, root, capsys):
    d.autopilot(root)
    return next((ln for ln in capsys.readouterr().out.splitlines() if "next package would be" in ln), None)


def test_next_package_shadow_claims_queues_and_starts_nothing(local, monkeypatch, capsys, fake_gh):
    """AC-11 through a fake `gh` on PATH: armed, it only shows the candidate — queue bytes,
    records and starts equal flags-off."""
    d, root = local
    fake_gh(9, 8, 3, blocked=(3,))
    launched = []
    monkeypatch.setattr(d, "start", lambda *_a, **kw: launched.append(kw["issue"]) or 0)
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    _arm(root, {"next_package": False})
    assert _tick_line(d, root, capsys) is None
    off = _snapshot(d, root)
    _arm(root, {"next_package": True})
    line = _tick_line(d, root, capsys)
    assert _snapshot(d, root) == off and launched == []
    assert line is not None and "next package would be: #8 (lowest ready issue" in line


def test_next_package_shadow_skips_an_issue_with_an_open_blocker(local, monkeypatch, capsys, fake_gh):
    d, root = local
    fake_gh(8, 9)
    (fake_gh.state / "blockers-8.json").write_text(json.dumps([{"number": 2, "state": "open"}]))
    (fake_gh.state / "blockers-9.json").write_text(json.dumps([{"number": 3, "state": "closed"}]))
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    _arm(root, {"next_package": True})
    assert "next package would be: #9 (" in _tick_line(d, root, capsys)


def test_next_package_shadow_reads_every_dependency_page(local, monkeypatch, capsys, fake_gh):
    """R3-7 verify: an open blocker on a later page still skips the issue; a list longer than
    the page cap is unknown, never a candidate."""
    d, root = local
    fake_gh(8, 9)
    closed = [{"number": 100 + i, "state": "closed"} for i in range(100)]
    (fake_gh.state / "blockers-8-p1.json").write_text(json.dumps(closed))
    (fake_gh.state / "blockers-8-p2.json").write_text(json.dumps([{"number": 2, "state": "open"}]))
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    _arm(root, {"next_package": True})
    assert "next package would be: #9 (" in _tick_line(d, root, capsys)
    monkeypatch.setattr(d, "DEPENDENCY_PAGES", 1)
    line = _tick_line(d, root, capsys)
    assert "next package would be: unknown (the dependencies of #8 cannot be read)" in line


def test_next_package_shadow_unknown_dependencies_are_no_candidate(local, monkeypatch, capsys, fake_gh):
    d, root = local
    fake_gh(8, 9)
    (fake_gh.state / "blockers-8.err").write_text("")
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    _arm(root, {"next_package": True})
    line = _tick_line(d, root, capsys)
    assert "next package would be: unknown (the dependencies of #8 cannot be read)" in line


def test_next_package_shadow_an_unreadable_queue_is_unknown(local, monkeypatch, capsys, fake_gh):
    d, root = local
    fake_gh(8)
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    monkeypatch.setattr(d, "_run_chain_unlocked", lambda *_a, **_k: 0)  # the shadow alone reads the queue
    _arm(root, {"next_package": True})
    path = d._queue_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    line = _tick_line(d, root, capsys)
    assert "next package would be: unknown (" in line and "#8" not in line
    assert path.read_text() == "{not json"


def test_next_package_shadow_unreadable_issues_say_so(local, monkeypatch, capsys, fake_gh):
    d, root = local
    fake_gh(8)
    (fake_gh.state / "issue.err").write_text("")
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    _arm(root, {"next_package": True})
    line = _tick_line(d, root, capsys)
    assert "next package would be: unknown (no issue reader, or the issues cannot be read)" in line
    assert _intents(d, root) == [] and _holds_of(d, root, "next-package-unknown") == []


def test_next_package_default_reader_reads_gh(local, monkeypatch, tmp_path):
    """The template's reader is `gh issue list`; a `blocked` label is an open blocker."""
    d, root = local
    bindir = tmp_path / "bin"
    bindir.mkdir()
    rows = [{"number": 8, "labels": [{"name": "ready-for-agent"}]},
            {"number": 9, "labels": [{"name": "ready-for-agent"}, {"name": "blocked"}]}]
    gh = bindir / "gh"
    gh.write_text(f"#!/bin/sh\necho '{json.dumps(rows)}'\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{__import__('os').environ['PATH']}")
    assert d.ISSUE_READER is d._gh_issue_reader
    assert d._gh_issue_reader(root, "ready-for-agent") == [
        {"number": 8, "labels": ["ready-for-agent"], "blocked": False},
        {"number": 9, "labels": ["ready-for-agent", "blocked"], "blocked": True}]
    gh.write_text("#!/bin/sh\nexit 1\n")
    assert d._gh_issue_reader(root, "ready-for-agent") is None


def test_next_package_shadow_follows_the_umbrella_order(local, monkeypatch, capsys, fake_gh):
    """U3.4 order, shown: inside an umbrella a part waits for its `after=` predecessor; parts go in
    declaration order ahead of the issue number."""
    d, root = local
    pol = root / ".process-work/umbrellas/2026-07-04-package.md"
    pol.parent.mkdir(parents=True, exist_ok=True)
    pol.write_text("# Package\n\n"
                   "umbrella-part: a issue=#41 branch=41-alpha plan=2026-07-04-alpha owns=app/\n"
                   "umbrella-part: b issue=#42 branch=42-beta plan=2026-07-04-beta owns=frontend/ after=a\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "umbrella")
    origin = root.parent / "origin.git"  # the umbrella policy is read on origin's integration branch
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", "remote", "remove", "origin"], cwd=root, capture_output=True)
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "--no-verify", "origin", "main")
    _arm(root, {"next_package": True, "max_parallel": 3})
    fake_gh(40, 41, 42)
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_k: [])
    monkeypatch.setattr(d, "_run_chain_unlocked", lambda *_a, **_k: 0)
    d.autopilot(root)
    assert "next package would be: #41 (next umbrella part" in capsys.readouterr().out
    assert _intents(d, root) == []
    fake_gh(40, 42)  # 41 is gone; 42 still waits for a
    d.autopilot(root)
    assert "next package would be: #40 (lowest ready issue" in capsys.readouterr().out
