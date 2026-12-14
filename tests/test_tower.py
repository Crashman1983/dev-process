import json
import pytest
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

from _helpers import init_repo, load_script


def _git(root: Path, *args: str):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True)


def _tower(out: Path, *args: str):
    return subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), *args],
                          cwd=out, capture_output=True, text=True)


def _report(out: Path, *args: str):
    return subprocess.run([sys.executable, str(out / "scripts/process/report.py"), *args],
                          cwd=out, capture_output=True, text=True)


def _repo(out: Path) -> None:
    init_repo(out)


def _worktree(out: Path, name: str, files: dict[str, str], plan: str | None = None) -> Path:
    wt = out.parent / f"wt-{name}"
    _git(out, "worktree", "add", "-q", "-b", name, str(wt), "main")
    for rel, text in files.items():
        p = wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    if plan:
        d = wt / ".process-work/plans"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"2026-09-20-{name}.md").write_text(plan)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", f"feat: {name}")
    return wt


def test_core_tools_present(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    assert (out / "scripts/process/tower.py").is_file()
    assert (out / "scripts/process/report.py").is_file()
    assert (out / ".claude/commands/report.md").is_file()
    assert (out / "docs/process/tower.md").is_file()


def test_tower_owner_examples_show_committed_risky_works_on_their_branches(render, tmp_path):
    out = render(tmp_path / "repo with spaces", {"project_name": "d", "modules": {}})
    _repo(out)
    inherited = ".process-work/plans/2026-09-20-inherited.md"
    examples = "EX-1: expired invitation → access refused\nEX-2: valid invitation → access granted"
    (out / inherited).parent.mkdir(parents=True, exist_ok=True)
    (out / inherited).write_text(f"risk: elevated\n\n## Owner examples\n{examples}\n", encoding="utf-8")
    _git(out, "add", inherited)
    _git(out, "commit", "-qm", "base has an unrelated plan")
    critical = _worktree(
        out, "access-rights", {},
        f"# Invitation rights\n\nissue: #43\nrisk: critical\n\n## Owner examples\n{examples}\n")
    elevated = _worktree(
        out, "send-email", {}, f"# Email\n\nissue: #44\nrisk: elevated\n\n## Owner examples\n{examples}\n")
    _git(out, "worktree", "remove", str(elevated))
    _worktree(out, "small-copy", {}, "# Copy\n\nissue: #45\nrisk: low\n")
    (critical / ".process-work/plans/2026-09-20-access-rights.md").write_text(
        "risk: low\n", encoding="utf-8")

    result = _tower(out, "--json", "--section", "owner_examples")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert set(data) == {"owner_examples"}
    held, shadow = data["owner_examples"]
    assert (held["branch"], held["work"], held["issue"], held["risk"], held["outcome"], held["reason"]) == (
        "access-rights", "2026-09-20-access-rights", 43, "critical", "held", "unconfirmed")
    assert (shadow["branch"], shadow["risk"], shadow["outcome"]) == ("send-email", "elevated", "would-hold")
    assert shadow["worktree"] is None and "--root" not in shlex.split(shadow["preview"])
    assert held["examples"] == examples.splitlines()
    command = shlex.split(held["preview"])
    assert command[:2] == ["uv", "run"]
    assert command[command.index("--root") + 1] == str(critical)
    assert "confirm" in command and "--examples" in command and held["work"] in command
    assert "--digest" not in command
    preview = subprocess.run([sys.executable, *command[2:]], cwd=out, capture_output=True, text=True)
    assert preview.returncode == 0, preview.stderr
    assert examples in preview.stdout and "digest: " in preview.stdout
    assert not (critical / "docs/process/confirmations/2026-09-20-access-rights.json").exists()
    plain = _tower(out)
    assert plain.returncode == 0, plain.stderr
    assert "Owner examples" in plain.stdout and held["preview"] in plain.stdout
    assert all(line in plain.stdout for line in examples.splitlines())
    assert "critical" in plain.stdout and "would-hold" in plain.stdout


def test_tower_owner_examples_report_unreadable_plans(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    broken = _worktree(out, "broken", {}, "# Broken\n")
    path = broken / ".process-work/plans/2026-09-20-broken.md"
    path.write_bytes(b"\xff")
    _git(broken, "add", str(path))
    _git(broken, "commit", "-qm", "unreadable plan")

    result = _tower(out, "--json", "--section", "owner_examples")
    assert result.returncode == 0, result.stderr
    [row] = json.loads(result.stdout)["owner_examples"]
    assert (row["branch"], row["work"], row["reason"]) == ("broken", path.stem, "plan-unreadable")
    assert row["preview"] is None
    assert "plan-unreadable" in _tower(out).stdout


def test_tower_owner_examples_keep_reviewed_critical_work_after_plan_deletion(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    risky = _worktree(out, "risky", {}, "issue: #43\nrisk: critical\n")
    head = _git(risky, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "HEAD").stdout.strip()
    journal = risky / ".process-work/journal/2026-09-20-risky.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(
        "REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
        f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    (risky / ".process-work/plans/2026-09-20-risky.md").unlink()
    _git(risky, "add", "-A")
    _git(risky, "commit", "-qm", "drop plan after review")

    result = _tower(out, "--json", "--section", "owner_examples")
    assert result.returncode == 0, result.stderr
    [row] = json.loads(result.stdout)["owner_examples"]
    assert (row["branch"], row["risk"], row["reason"]) == ("risky", "critical", "plan-deleted")
    assert row["preview"] is None
    assert row["detail"] == "restore the plan with a lowered risk: line, then confirm --risk with owner examples"
    assert row["detail"] in _tower(out).stdout


@pytest.mark.parametrize("worktree", [False, True])
def test_tower_shows_one_owner_preview_per_missing_pin(render, tmp_path, worktree):
    from test_train_hold_check import _write_pin

    out = render(tmp_path / "repo with spaces", {"project_name": "d", "modules": {}})
    _repo(out)
    wt = _worktree(out, "pathless", {"payload.txt": "payload\n"})
    # Two unreadable reviewed heads: one preview each. A readable head without
    # a matching plan adds no hold unless a version of that plan is critical.
    missing_head, other_missing = "1" * 40, "2" * 40
    work = "acme/widget#7"
    _write_pin(wt, work, missing_head)
    _write_pin(wt, work, other_missing, round_number=2)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "retain pathless pins")
    if not worktree:
        _git(out, "worktree", "remove", str(wt))

    result = _tower(out, "--json", "--section", "owner_examples")
    assert result.returncode == 0, result.stderr
    [row] = json.loads(result.stdout)["owner_examples"]
    assert row["reason"] == "review-head-unreadable"
    commands = [shlex.split(line) for line in row["preview"].splitlines()]
    assert len(commands) == 2
    assert {cmd[cmd.index("--missing-pin") + 1] for cmd in commands} == {missing_head, other_missing}
    for cmd in commands:
        assert cmd[-2:] == ["--work", work]
        assert "--examples" not in cmd
        if worktree:
            assert cmd[cmd.index("--root") + 1] == str(wt)
            preview = subprocess.run([sys.executable, *cmd[2:]], cwd=out, capture_output=True, text=True)
            assert preview.returncode == 0 and "digest: " in preview.stdout, preview.stderr
        else:
            assert "--root" not in cmd
    plain = _tower(out)
    label = "Preview:" if worktree else "Preview (in the branch worktree):"
    assert all(f"{label} {line}" in plain.stdout for line in row["preview"].splitlines())


def test_tower_documents_the_pin_and_deleted_plan_exits(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    docs = (out / "docs/process/tower.md").read_text()
    assert "confirm --missing-pin <head> --work <work>" in docs
    assert "needs no owner examples" in docs
    assert "restore the plan with a lowered `risk:` line" in docs


def test_tower_owner_examples_read_divergent_upstream_with_same_branch_name(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    _git(out, "remote", "add", "origin", str(origin))
    _git(out, "push", "--no-verify", "origin", "main")
    _worktree(out, "access", {"README.md": "local work\n"})
    pushed = _worktree(out, "risk-source", {}, "issue: #43\nrisk: critical\n")
    _git(pushed, "push", "--no-verify", "origin", "HEAD:refs/heads/access")
    _git(out, "worktree", "remove", str(pushed))
    _git(out, "branch", "-D", "risk-source")
    _git(out, "fetch", "origin")
    _git(out, "branch", "--set-upstream-to", "origin/access", "access")

    def pending():
        result = _tower(out, "--remote", "--json", "--section", "owner_examples")
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["owner_examples"]

    [remote] = pending()
    assert (remote["branch"], remote["risk"], remote["outcome"]) == ("origin/access", "critical", "held")
    assert remote["worktree"] is None

    _git(out, "branch", "local-copy", "origin/access")
    [local] = pending()
    assert (local["branch"], local["work"]) == ("local-copy", remote["work"])


def test_tower_sees_worktrees_and_overlaps(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _worktree(out, "alpha", {"src/owner.py": "a = 1\n", "src/other.py": "x\n"})
    _worktree(out, "beta", {"src/owner.py": "a = 2\n"})
    _worktree(out, "gamma", {"src/third.py": "y\n"})
    r = _tower(out, "--json")
    assert r.returncode == 0, r.stderr
    t = json.loads(r.stdout)
    branches = {w["branch"] for w in t["worktrees"]}
    assert {"main", "alpha", "beta", "gamma"} <= branches
    alpha = next(w for w in t["worktrees"] if w["branch"] == "alpha")
    assert alpha["ahead"] == 1 and "src/owner.py" in alpha["in_flight"]
    kinds = {(o["a"], o["b"], o["kind"]) for o in t["overlaps"]}
    assert ("alpha", "beta", "file") in kinds
    assert ("alpha", "gamma", "directory") in kinds
    high = [f for f in t["findings"] if f["kind"] == "overlap" and f["severity"] == "high"]
    assert high and "src/owner.py" in high[0]["what"]
    text = _tower(out).stdout
    assert "worktrees (4)" in text and "[high] overlap" in text
    # --min-severity drops the directory overlap
    t2 = json.loads(_tower(out, "--json", "--min-severity", "high").stdout)
    assert all(f["severity"] == "high" for f in t2["findings"])


def test_plan_findings_and_design_papers_exempt(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-20-noissue.md").write_text("# P\n\ntier: 2\n\n## Decisions\n\nDECISION 2026-09-20 me: x — because y\n")
    (plans / "2026-09-20-notier.md").write_text("# P\n\nissue: #4\n")
    (plans / "2026-09-20-nodecisions.md").write_text("# P\n\ntier: 3\nissue: #5\n")
    (plans / "design-2026-09-20-paper.md").write_text("# Design\n\nno tier here\n")
    t = json.loads(_tower(out, "--json").stdout)
    kinds = {(f["kind"], Path(f["what"].split(" ")[0]).stem) for f in t["findings"]}
    assert ("plan-without-issue", "2026-09-20-noissue") in kinds
    assert ("plan-without-tier", "2026-09-20-notier") in kinds
    assert ("plan-without-decisions", "2026-09-20-nodecisions") in kinds
    assert not any("design-2026-09-20-paper" in f["what"] for f in t["findings"])
    paper = next(p for p in t["plans"] if "paper" in p["path"])
    assert paper["kind"] == "design"
    noissue = next(p for p in t["plans"] if "noissue" in p["path"])
    assert noissue["decisions"] == 1 and noissue["has_decisions_section"]


def test_reports_feed_the_tower_and_stale_workers_are_found(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    wt = _worktree(out, "quiet", {"src/q.py": "q\n"})
    r = _report(wt, "planned", "--issue", "7", "--note", "plan committed")
    assert r.returncode == 0 and "quiet@" in r.stdout and "→ planned #7" in r.stdout
    common = _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    ledger = Path(common if Path(common).is_absolute() else out / common) / "process-tower/reports.jsonl"
    assert ledger.is_file() and '"state": "planned"' in ledger.read_text()
    t = json.loads(_tower(out, "--json").stdout)
    rep = next(x for x in t["reports"] if x["worker"] == "quiet")
    assert rep["state"] == "planned" and rep["issue"] == 7 and rep["minutes_ago"] == 0
    assert not any(f["kind"] == "stale-worker" for f in t["findings"])
    # with a zero stale budget the worker (ahead, no fresh commit) is stale
    t2 = json.loads(_tower(out, "--json", "--stale-minutes", "0").stdout)
    stale = [f for f in t2["findings"] if f["kind"] == "stale-worker"]
    assert stale and "quiet" in stale[0]["what"]
    # a worker that reported review-pass is waiting for the train, not stale
    _report(wt, "review-pass", "--issue", "7")
    t2b = json.loads(_tower(out, "--json", "--stale-minutes", "0").stdout)
    assert not any(f["kind"] == "stale-worker" for f in t2b["findings"])
    # a blocked report older than the budget is a high finding
    _report(wt, "blocked", "--class", "wait", "--issue", "7", "--note", "lane held")
    t3 = json.loads(_tower(out, "--json", "--stale-minutes", "0").stdout)
    blocked = [f for f in t3["findings"] if f["kind"] == "blocked"]
    assert blocked and "lane held" in blocked[0]["what"]
    # reports are never in the tree
    assert not [p for p in out.rglob("reports.jsonl") if ".git" not in p.parts]


def _ledger(out: Path) -> Path:
    common = _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    return Path(common if Path(common).is_absolute() else out / common) / "process-tower/reports.jsonl"


def _wait_while_appending(out: Path, state: str, *args: str):
    """Start `--wait`, then append one `state` line per second until it exits —
    robust against a slow start that would miss a single early line."""
    import time
    proc = subprocess.Popen([sys.executable, str(out / "scripts/process/tower.py"), "--wait", *args],
                            cwd=out, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ledger = _ledger(out)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    for n in range(30):
        time.sleep(1)
        if proc.poll() is not None:
            break
        with ledger.open("a") as fh:
            fh.write(json.dumps({"epoch": n, "worker": "w", "issue": 4, "state": state}) + "\n")
    out_, err = proc.communicate(timeout=30)
    return proc.returncode, out_, err


def test_wait_wakes_on_a_matching_report(render, tmp_path):
    """The steward's watch is `tower.py --wait` in the background: a matching
    report line must end it at once (exit 0) with the record as a JSON line."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    code, stdout, err = _wait_while_appending(out, "pushed", "--timeout", "60", "--states", "pushed,blocked")
    assert code == 0, err
    rec = json.loads(stdout.splitlines()[0])
    assert rec["state"] == "pushed" and rec["issue"] == 4


def test_wait_ignores_other_states_and_times_out(render, tmp_path):
    """A state outside --states must not wake the steward; the timeout is exit 3
    so the caller can tell a quiet period from an event."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    code, stdout, _ = _wait_while_appending(out, "planned", "--timeout", "3", "--states", "done")
    assert code == 3 and stdout == ""
    r = _tower(out, "--wait", "--timeout", "1")
    assert r.returncode == 3
    bad = _tower(out, "--wait", "--states", "nonsense")
    assert bad.returncode != 0 and "nonsense" in bad.stderr
    # the table flags make no sense with --wait: refused, not silently ignored
    for extra in (["--json"], ["--json", "--section", "findings"]):
        r = _tower(out, "--wait", *extra, "--timeout", "1")
        assert r.returncode == 2 and "drop --json" in r.stderr


def _silent_session(out: Path, tmp_path: Path, minutes: int):
    """A live dispatched session (a real process, pid + start time as dispatch
    records them) whose worktree's last commit and whose start are `minutes`
    old, with a log whose last line is what it printed last."""
    import time
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    import importlib
    import dispatch as d
    importlib.reload(d)
    then = int(time.time()) - minutes * 60
    wt = out.parent / "wt-7-hung"
    _git(out, "worktree", "add", "-q", "-b", "7-hung", str(wt), "main")
    (wt / "hung.txt").write_text("x\n")
    _git(wt, "add", "-A")
    stamp = f"@{then} +0000"
    subprocess.run(["git", "commit", "-q", "-m", "feat: hung"], cwd=wt, check=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})
    worker = subprocess.Popen(["sleep", "300"])
    log = tmp_path / "7-hung.log"
    log.write_text("starting\nwaiting for my own wait loop to match\n")
    records = _ledger(out).parent.parent / "process-dispatch"
    records.mkdir(parents=True, exist_ok=True)
    (records / "7-hung.json").write_text(json.dumps({
        "branch": "7-hung", "issue": 7, "phase": "execute", "model": "m", "pid": worker.pid,
        "pid_start": d._proc_start(worker.pid), "worktree": str(wt), "log": str(log), "started": then}))
    return wt, worker, then


def test_wait_wakes_on_a_silent_live_session(render, tmp_path):
    """#220: a worker that hangs without a report or a commit must wake the
    steward's watch — a synthetic `stale` record naming the last report, the
    last commit time and the last printed line; once per stale episode, and
    the threshold is the policy's."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    wt, worker, then = _silent_session(out, tmp_path, minutes=120)
    local = out / "docs/process/model-policy.local.json"
    try:
        # two hours quiet under a four-hour budget from the policy: not stale
        local.write_text(json.dumps({"stale_minutes": 240}))
        r = _tower(out, "--wait", "--timeout", "3", "--states", "pushed,stale")
        assert r.returncode == 3 and r.stdout == "", r.stderr
        # the default budget (60 min): stale, at once
        local.unlink()
        r = _tower(out, "--wait", "--timeout", "20", "--states", "pushed,stale")
        assert r.returncode == 0, r.stderr
        rec = json.loads(r.stdout.splitlines()[0])
        assert rec["state"] == "stale" and rec["worker"] == "7-hung" and rec["issue"] == 7
        assert rec["last_report"] is None and rec["minutes_quiet"] >= 119
        assert rec["last_commit"] and rec["minutes_since_commit"] >= 119
        assert rec["last_output"] == "waiting for my own wait loop to match"
        assert "dispatch.py log 7-hung" in rec["note"]
        # the same silence wakes a re-armed watch no second time
        r = _tower(out, "--wait", "--timeout", "3", "--states", "stale")
        assert r.returncode == 3 and r.stdout == "", r.stderr
        # without `stale` in --states no session is looked at
        r = _tower(out, "--wait", "--timeout", "3", "--states", "pushed")
        assert r.returncode == 3
        # an old report of this session is a stir: a new episode, announced again, naming it
        with _ledger(out).open("a") as fh:
            fh.write(json.dumps({"epoch": then + 600, "worker": "7-hung", "issue": 7, "state": "planned",
                                 "note": "lane held"}) + "\n")
        r = _tower(out, "--wait", "--timeout", "20", "--states", "stale")
        assert r.returncode == 0, r.stderr
        rep = json.loads(r.stdout.splitlines()[0])["last_report"]
        assert rep["state"] == "planned" and rep["note"] == "lane held" and rep["this_session"]
        # a fresh commit: no longer stale
        (wt / "hung.txt").write_text("y\n")
        _git(wt, "commit", "-q", "-am", "feat: moving again")
        r = _tower(out, "--wait", "--timeout", "3", "--states", "stale")
        assert r.returncode == 3 and r.stdout == "", r.stderr
    finally:
        worker.kill()
        worker.wait()
    # a session that is gone is no silent worker, however old its commit
    r = _tower(out, "--wait", "--timeout", "3", "--states", "stale")
    assert r.returncode == 3


def test_a_fresh_status_file_keeps_a_silent_session_out_of_the_watch(render, tmp_path):
    """#270 refute: the `--wait` stale check's status-file wiring was untested."""
    import time
    from datetime import datetime, timezone
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _wt, worker, _then = _silent_session(out, tmp_path, minutes=120)
    rec_path = _ledger(out).parent.parent / "process-dispatch/7-hung.json"
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"updated_at": datetime.fromtimestamp(time.time() - 60, timezone.utc).isoformat()}))
    rec_path.write_text(json.dumps({**json.loads(rec_path.read_text()), "status_file": str(status)}))
    try:
        r = _tower(out, "--wait", "--timeout", "3", "--states", "stale")
        assert r.returncode == 3 and r.stdout == "", r.stderr  # alive by its status file
        status.write_text(json.dumps({"updated_at": "2020-01-01T00:00:00+00:00"}))
        r = _tower(out, "--wait", "--timeout", "20", "--states", "stale")
        assert r.returncode == 0 and json.loads(r.stdout.splitlines()[0])["worker"] == "7-hung", r.stderr
    finally:
        worker.kill()
        worker.wait()


def test_quiet_too_long_is_the_one_owner_of_stale(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    assert tower.quiet_too_long(61, None, None, 60)
    assert not tower.quiet_too_long(59, None, None, 60)          # committed recently
    assert not tower.quiet_too_long(61, 10, "planned", 60)      # reported recently
    assert tower.quiet_too_long(61, 70, "planned", 60)
    assert not tower.quiet_too_long(600, 600, "review-pass", 60)  # parked, not stale
    assert tower.WAIT_STATES[-1] == "stale" and "stale" not in tower._report.STATES


def test_wait_outside_a_clone_exits_2(render, tmp_path):
    """No git clone, no reports file: a distinct exit, never an endless wait."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})  # rendered, never `git init`
    r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--wait", "--timeout", "5"],
                       cwd=out, capture_output=True, text=True,
                       env={**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)})
    assert r.returncode == 2, r.stderr


def test_section_narrows_the_json_table(render, tmp_path):
    """`--section` keeps a steward's read small; without --json it is an error,
    not a silently ignored flag."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    r = _tower(out, "--json", "--section", "findings")
    assert r.returncode == 0, r.stderr
    assert list(json.loads(r.stdout)) == ["findings"]
    assert _tower(out, "--section", "findings").returncode != 0
    assert _tower(out, "--json", "--section", "nope").returncode != 0


def test_red_ledger_age_is_a_finding(render, tmp_path):
    import datetime
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    old = (datetime.date.today() - datetime.timedelta(days=4)).isoformat()
    (out / ".git/process-red-ledger").write_text(f"review {old}\n")
    t = json.loads(_tower(out, "--json").stdout)
    assert t["gates"] == [{"gate": "review", "since": old, "age_days": 4, "reason": ""}]
    assert any(f["kind"] == "chronic-red" and "review" in f["what"] for f in t["findings"])


def test_a_report_never_records_an_empty_model(render, tmp_path):
    """Downstream, 21 tower events carried no model name; the KPIs cut by model could not use them."""
    import os
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    env = {k: v for k, v in os.environ.items() if k != "PROCESS_MODEL"}
    run = lambda *a, **e: subprocess.run(  # noqa: E731
        [sys.executable, str(out / "scripts/process/report.py"), *a],
        cwd=out, capture_output=True, text=True, env={**env, **e})
    r = run("idle")
    assert r.returncode == 0 and "model not measured" in r.stderr and "--model" in r.stderr
    assert run("idle", PROCESS_MODEL="env-model").returncode == 0
    assert run("idle", "--model", "flag-model", PROCESS_MODEL="env-model").returncode == 0
    common = _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    ledger = Path(common if Path(common).is_absolute() else out / common) / "process-tower/reports.jsonl"
    models = [json.loads(line)["model"] for line in ledger.read_text().splitlines()]
    assert models == ["not measured", "env-model", "flag-model"]


def test_a_report_records_who_wrote_it_only_when_told(render, tmp_path):
    """Audit problem 5: `--by steward` marks a steward's hold (optional; without it a line
    stays as before, no `by` field), and the branch it ran on is recorded either way."""
    import os
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    env = {k: v for k, v in os.environ.items() if k not in ("PROCESS_MODEL", "PROCESS_PHASE")}
    run = lambda *a: subprocess.run(  # noqa: E731
        [sys.executable, str(out / "scripts/process/report.py"), *a, "--model", "m"],
        cwd=out, capture_output=True, text=True, env=env)
    assert run("blocked", "--class", "wait", "--note", "worker").returncode == 0
    assert run("blocked", "--class", "wait", "--note", "hold", "--by", "steward").returncode == 0
    assert run("blocked", "--by", "someone").returncode == 2
    common = _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    ledger = Path(common if Path(common).is_absolute() else out / common) / "process-tower/reports.jsonl"
    lines = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert [ln.get("by") for ln in lines] == [None, "steward"] and "by" not in lines[0]
    assert all(ln["branch"] == "main" for ln in lines)


def test_report_rejects_unknown_state(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    assert _report(out, "sleeping").returncode != 0


# --- v2.97 B8: the worker is a branch -------------------------------------------------------

def _worker_run(out: Path, *args: str, **env: str):
    base = {k: v for k, v in os.environ.items() if k not in ("PROCESS_WORKER", "PROCESS_REPORT_SYNC")}
    return subprocess.run([sys.executable, str(out / "scripts/process/report.py"), *args, "--model", "m"],
                          cwd=out, capture_output=True, text=True, env={**base, **env})


def _ledger_workers(out: Path) -> list[str]:
    common = _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    ledger = Path(common if Path(common).is_absolute() else out / common) / "process-tower/reports.jsonl"
    return [json.loads(line)["worker"] for line in ledger.read_text().splitlines()] if ledger.is_file() else []


def test_report_refuses_a_worker_that_is_no_branch(render, tmp_path):
    """B8: an invented `--worker` or `PROCESS_WORKER` is refused with exit 2 — the train and
    the tower match reports by branch, a report under another name is never found."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    for args, env in ((("planned", "--worker", "no-such-branch"), {}),
                      (("pushed", "--force"), {"PROCESS_WORKER": "no-such-branch"}),
                      (("done", "--worker", "no-such-branch"), {}),
                      (("idle", "--worker", "no-such-branch"), {})):
        r = _worker_run(out, *args, **env)
        assert r.returncode == 2, (args, r.stdout + r.stderr)
        assert ("worker no-such-branch is no branch — the train and the tower match reports by branch"
                in r.stderr), r.stderr
    assert _ledger_workers(out) == []


def test_report_refuses_a_detached_head(render, tmp_path):
    """B8 (r1 m9): the fallback on a detached HEAD names `HEAD`, no branch — refused, also
    given by hand, although `refs/remotes/origin/HEAD` exists."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(out, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    _git(out, "checkout", "-q", "--detach")
    for args in (("planned",), ("planned", "--worker", "HEAD")):
        r = _worker_run(out, *args)
        assert r.returncode == 2 and "worker HEAD is no branch" in r.stderr, (args, r.stderr)
    assert _ledger_workers(out) == []


def test_report_takes_a_local_or_a_remote_tracking_branch(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "branch", "local-work")
    _git(out, "update-ref", "refs/remotes/origin/remote-work", "HEAD")
    assert _worker_run(out, "planned", "--worker", "local-work").returncode == 0
    assert _worker_run(out, "planned", PROCESS_WORKER="remote-work").returncode == 0
    assert _worker_run(out, "planned").returncode == 0  # the current branch, main
    assert _ledger_workers(out) == ["local-work", "remote-work", "main"]


def test_report_done_and_idle_for_a_deleted_but_known_branch(render, tmp_path):
    """B8 (r2 M4; r3 m5): `done` after the merge, with the branch gone, stays possible for a
    name a former report or `phases/branches.json` knows; a typo is refused all the same."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "branch", "7-merged")
    assert _worker_run(out, "pushed", "--force", "--worker", "7-merged").returncode == 0
    _git(out, "branch", "-D", "7-merged")
    for state in ("done", "idle"):
        r = _worker_run(out, state, "--worker", "7-merged")
        assert r.returncode == 0, (state, r.stderr)
    # known to dispatch's branch index only
    common = _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    phases = Path(common if Path(common).is_absolute() else out / common) / "process-dispatch/phases"
    phases.mkdir(parents=True, exist_ok=True)
    (phases / "branches.json").write_text(json.dumps({"8-indexed": [8]}))
    assert _worker_run(out, "done", "--worker", "8-indexed").returncode == 0
    # a known name is no licence for the other states, and a typo stays refused
    r = _worker_run(out, "planned", "--worker", "7-merged")
    assert r.returncode == 2 and "worker 7-merged is no branch" in r.stderr, r.stderr
    r = _worker_run(out, "done", "--worker", "7-mreged")
    assert r.returncode == 2 and "worker 7-mreged is no branch" in r.stderr, r.stderr
    assert _ledger_workers(out) == ["7-merged", "7-merged", "7-merged", "8-indexed"]


def test_two_hosts_meet_in_the_tower_via_origin(render, tmp_path):
    # the steward on host A, a detached worker on host B: B publishes its
    # reports as a ref on origin and pushes its branch; A's --remote table
    # shows B's branch as `elsewhere`, its report with host, and an overlap
    import os
    src = render(tmp_path / "src", {"project_name": "d", "modules": {}})
    _repo(src)
    bare = tmp_path / "origin.git"
    _git(src, "clone", "-q", "--bare", str(src), str(bare))
    a = tmp_path / "hostA"
    b = tmp_path / "hostB"
    _git(tmp_path, "clone", "-q", str(bare), str(a))
    _git(tmp_path, "clone", "-q", str(bare), str(b))
    for c in (a, b):
        _git(c, "config", "user.email", "t@t")
        _git(c, "config", "user.name", "t")
    env_b = dict(os.environ, PROCESS_HOST="mac", PROCESS_REPORT_SYNC="1")
    env_a = dict(os.environ, PROCESS_HOST="lxc")
    # host B works on a branch, touches src/owner.py, pushes, reports with sync
    _git(b, "checkout", "-q", "-b", "ios-thing")
    (b / "src").mkdir()
    (b / "src/owner.py").write_text("ios\n")
    _git(b, "add", "-A")
    _git(b, "commit", "-q", "-m", "feat: ios")
    _git(b, "push", "-q", "-u", "origin", "ios-thing")
    r = subprocess.run([sys.executable, str(b / "scripts/process/report.py"), "pushed", "--issue", "9"],
                       cwd=b, capture_output=True, text=True, env=env_b)
    assert r.returncode == 0 and "ios-thing@mac → pushed #9" in r.stdout, r.stdout + r.stderr
    assert "published to origin" in r.stderr
    assert "refs/process/reports/mac" in _git(bare, "for-each-ref").stdout
    # host A: a local worktree on the same file, its own report
    _wt = _worktree(a, "web-thing", {"src/owner.py": "web\n"})
    subprocess.run([sys.executable, str(a / "scripts/process/report.py"), "planned", "--worker", "web-thing"],
                   cwd=a, capture_output=True, text=True, env=env_a, check=True)
    r = subprocess.run([sys.executable, str(a / "scripts/process/tower.py"), "--json", "--remote"],
                       cwd=a, capture_output=True, text=True, env=env_a)
    assert r.returncode == 0, r.stderr
    t = json.loads(r.stdout)
    assert t["host"] == "lxc"
    elsewhere = {w["branch"]: w for w in t["elsewhere"]}
    assert "ios-thing" in elsewhere and elsewhere["ios-thing"]["remote"] is True
    assert "src/owner.py" in elsewhere["ios-thing"]["in_flight"]
    assert "web-thing" not in elsewhere  # local worktree, not "elsewhere"
    hosts = {x["worker"]: x["host"] for x in t["reports"]}
    assert hosts == {"ios-thing": "mac", "web-thing": "lxc"}
    pairs = {(o["a"], o["b"], o["kind"]) for o in t["overlaps"]}
    assert ("web-thing", "ios-thing", "file") in pairs
    text = subprocess.run([sys.executable, str(a / "scripts/process/tower.py"), "--remote"],
                          cwd=a, capture_output=True, text=True, env=env_a).stdout
    assert "ios-thing (another host)" in text and "ios-thing@mac pushed #9" in text
    # an old unmerged branch on origin is residue, not "elsewhere"
    _git(b, "checkout", "-q", "-b", "ancient", "main")
    (b / "old.txt").write_text("old\n")
    _git(b, "add", "-A")
    subprocess.run(["git", "commit", "-q", "-m", "feat: ancient"], cwd=b, check=True,
                   env=dict(os.environ, GIT_AUTHOR_DATE="2026-01-01T00:00:00", GIT_COMMITTER_DATE="2026-01-01T00:00:00"))
    _git(b, "push", "-q", "-u", "origin", "ancient")
    t3 = json.loads(subprocess.run([sys.executable, str(a / "scripts/process/tower.py"), "--json", "--remote"],
                                   cwd=a, capture_output=True, text=True, env=env_a).stdout)
    assert "ancient" not in {w["branch"] for w in t3["elsewhere"]}
    assert t3["elsewhere_residue"] == 1
    assert any(f["kind"] == "remote-residue" for f in t3["findings"])
    # without --remote the other host is invisible, honestly
    t2 = json.loads(subprocess.run([sys.executable, str(a / "scripts/process/tower.py"), "--json"],
                                   cwd=a, capture_output=True, text=True, env=env_a).stdout)
    assert t2["elsewhere"] == [] and {x["worker"] for x in t2["reports"]} == {"web-thing"}


def test_main_bookkeeping_and_readme_are_not_findings(render, tmp_path):
    # main's unpushed commit is not an "overlap"; .process-work dirs every
    # branch writes are not a directory overlap; a README is not a plan
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path / "origin.git"
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "fetch", "-q", "origin")
    _worktree(out, "alpha", {"src/a.py": "a\n", ".process-work/journal/2026-09-21.md": "REVIEW work=1 tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=pass round=1\n"})
    _worktree(out, "beta", {"src/sub/b.py": "b\n", ".process-work/journal/2026-09-21-b.md": "x\n"})
    (out / "src").mkdir(exist_ok=True)
    (out / "src/a.py").write_text("main moved\n")  # main ahead of origin on alpha's file
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/plans/README.md").write_text("# how plans look\n\ntier: 3\nissue: #42\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "main local")
    t = json.loads(_tower(out, "--json").stdout)
    assert not any("main" in (o["a"], o["b"]) for o in t["overlaps"])
    assert not any(o["kind"] == "directory" and ".process-work" in " ".join(o["paths"]) for o in t["overlaps"])
    assert not any("README" in p["path"] for p in t["plans"])


def test_remote_branch_carried_locally_under_another_name_is_not_elsewhere(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path / "origin.git"
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "fetch", "-q", "origin")
    wt = _worktree(out, "work-alpha", {"src/a.py": "a\n"})
    _git(wt, "push", "-q", "origin", "work-alpha:alpha")
    _git(wt, "branch", "-q", "--set-upstream-to=origin/alpha")
    t = json.loads(_tower(out, "--json", "--remote").stdout)
    assert [w["branch"] for w in t["elsewhere"]] == []
    assert t["overlaps"] == []
    assert t["remote_fetched"] is True


def test_worker_question_in_the_plan_is_a_high_finding(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-22-1234-thing.md").write_text(
        "# P\n\ntier: 2\nissue: #1234\n\n## Decisions\n\n"
        "DECISION 2026-09-22 owner: variant B — because cheaper\n"
        "DECISION NEEDED 2026-09-22 1234-thing: keep the legacy export? — options: A drop it, B keep behind a flag; recommendation: B\n"
        "```\nDECISION NEEDED 2026-01-01 example: quoted, not real\n```\n")
    t = json.loads(_tower(out, "--json").stdout)
    assert len(t["questions"]) == 1
    q = t["questions"][0]
    assert q["who"] == "1234-thing" and q["issue"] == "#1234" and "legacy export" in q["question"]
    f = [x for x in t["findings"] if x["kind"] == "question"]
    assert f and f[0]["severity"] == "high" and "options: A drop it" in f[0]["what"]
    text = _tower(out).stdout
    assert "questions (1)" in text
    # answered: the line becomes a DECISION — no question left
    p = plans / "2026-09-22-1234-thing.md"
    p.write_text(p.read_text().replace("DECISION NEEDED 2026-09-22 1234-thing: keep",
                                       "DECISION 2026-09-22 owner: keep"))
    assert json.loads(_tower(out, "--json").stdout)["questions"] == []
    # a worker's question lives in ITS worktree, uncommitted — the tower sees it there too
    wt = _worktree(out, "work-beta", {"src/b.py": "b\n"})
    (wt / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (wt / ".process-work/plans/2026-09-22-77-beta.md").write_text(
        "# B\n\ntier: 2\nissue: #77\n\n## Decisions\n\n- **DECISION NEEDED** 2026-09-22: bold, no who — options: A, B\n")
    t = json.loads(_tower(out, "--json").stdout)
    assert [(q["branch"], q["who"], q["issue"]) for q in t["questions"]] == [("work-beta", "worker", "#77")]
    assert "[work-beta]" in _tower(out).stdout
    # and on a branch another host pushed, via origin
    bare = tmp_path / "origin.git"
    _git(out, "clone", "-q", "--bare", str(out), str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "plan with question")
    _git(wt, "push", "-q", "origin", "work-beta:gamma")
    subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=out, check=True, capture_output=True)
    _git(out, "branch", "-q", "-D", "work-beta")
    t = json.loads(_tower(out, "--json", "--remote").stdout)
    assert [(q["branch"], q.get("remote")) for q in t["questions"]] == [("gamma", True)]
    assert "another host" in [f for f in t["findings"] if f["kind"] == "question"][0]["what"]


def test_pushed_is_checked_against_origin_and_the_phase_start(render, tmp_path):
    # a premature `pushed` let the steward start the next phase on a branch
    # without this phase's work: the report is verified, not believed
    import os
    src = render(tmp_path / "src", {"project_name": "d", "modules": {}})
    _repo(src)
    bare = tmp_path / "origin.git"
    _git(src, "clone", "-q", "--bare", str(src), str(bare))
    w = tmp_path / "w"
    _git(tmp_path, "clone", "-q", str(bare), str(w))
    _git(w, "config", "user.email", "t@t")
    _git(w, "config", "user.name", "t")
    _git(w, "checkout", "-q", "-b", "7-thing")

    def rep(*extra, env=None):
        return subprocess.run([sys.executable, str(w / "scripts/process/report.py"), "pushed", *extra],
                              cwd=w, capture_output=True, text=True, env=env)

    r = rep()
    assert r.returncode == 2 and "not on origin" in r.stderr
    _git(w, "push", "-q", "-u", "origin", "7-thing")
    base = _git(w, "rev-parse", "HEAD").stdout.strip()
    phase = dict(os.environ, PROCESS_PHASE_BASE=base)
    r = rep(env=phase)
    assert r.returncode == 2 and "no new commit" in r.stderr
    (w / "x.txt").write_text("work\n")
    _git(w, "add", "x.txt")
    _git(w, "commit", "-q", "-m", "feat: x")
    r = rep(env=phase)
    assert r.returncode == 2 and "not on origin" in r.stderr  # committed, not pushed
    _git(w, "push", "-q")
    r = rep(env=phase)
    assert r.returncode == 0 and "→ pushed" in r.stdout, r.stderr
    # --force records an unverifiable report, marked as such
    _git(w, "checkout", "-q", "-b", "8-offline")
    r = rep("--force")
    assert r.returncode == 0 and "[unverified:" in r.stdout


def test_a_workers_plan_without_issue_is_found_in_its_worktree(render, tmp_path):
    # the worker's plan lives in ITS worktree; the steward's table must see it
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _worktree(out, "w1", {"src/x.py": "x\n"}, plan="# Plan\n\ntier: 2\n\n## Decisions\n")
    t = json.loads(_tower(out, "--json").stdout)
    assert any(p["path"].endswith("2026-09-20-w1.md") and p["branch"] == "w1" for p in t["plans"])
    kinds = [(f["kind"], f["what"]) for f in t["findings"]]
    assert any(k == "plan-without-issue" and "on w1" in w for k, w in kinds), kinds


# --- a worker waiting for input: routed or not ---

def _load_tower(out: Path):
    import importlib.util
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("tower_under_test", out / "scripts/process/tower.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _table(sessions, questions=(), reports=()):
    return {"questions": list(questions), "overlaps": [], "plans": [], "gates": [], "worktrees": [],
            "elsewhere": [], "reports": list(reports), "sessions": sessions}


def _session(branch="7-work", phase="execute", quiet=45, alive=True, phase_over=False, report_state=None,
             last="Which option, A or B?"):
    return {"branch": branch, "phase": phase, "alive": alive, "minutes_since_output": quiet,
            "phase_over": phase_over, "report_state": report_state, "last_output": last}

def _kinds(tower, table):
    return [(f["kind"], f["severity"]) for f in tower.findings(table, 60)
            if f["kind"] in ("question-unrouted", "waiting-for-input")]


def test_a_quiet_worker_with_no_routed_question_is_unrouted(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    f = [x for x in tower.findings(_table([_session()]), 60) if x["kind"] == "question-unrouted"]
    assert len(f) == 1 and f[0]["severity"] == "high" and "Which option, A or B?" in f[0]["what"]
    assert "DECISION NEEDED" in f[0]["because"]


def test_a_rework_line_is_never_offered_for_the_steward_to_decide(render, tmp_path):
    """Audit problem 6: an owner veto's open `rework:` line is closed only by the rework
    session — the tower never invites the steward to decide or mark it; an ordinary
    question keeps the steward's advice."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    q = {"plan": "p.md", "branch": "7-work", "issue": "#7", "date": "2026-12-10"}
    rework = dict(q, who="rework", question="owner veto — redo the plan phase without option A — q=0123456789")
    steward = dict(q, who="steward", question="Which cache?")
    found = {f["who"]: f for f in [dict(f, who=w) for w in ("rework", "steward")
                                   for f in tower.findings(_table([], [rework if w == "rework" else steward]), 60)
                                   if f["kind"] == "question"]}
    assert "DECISION … steward" in found["steward"]["because"]
    because = found["rework"]["because"]
    assert "steward:" not in because and "decide" not in because
    assert "only the rework session" in because
    # review F3: the role word only — an author named `reworker` asks an ordinary question
    other = dict(q, who="reworker", question="Which cache?")
    [f] = [f for f in tower.findings(_table([], [other]), 60) if f["kind"] == "question"]
    assert "DECISION … steward" in f["because"]


def test_a_routed_question_is_waiting_for_the_steward(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    asked = [{"branch": "7-work", "plan": "p.md", "who": "w", "question": "A or B?", "date": "2026-09-29"}]
    assert _kinds(tower, _table([_session()], questions=asked)) == [("waiting-for-input", "medium")]
    # its OWN blocked report routes it (dispatch.session_report: since the session started)
    assert _kinds(tower, _table([_session(report_state="blocked")])) == [("waiting-for-input", "medium")]


def test_a_worker_whose_phase_is_over_or_that_is_busy_is_not_waiting(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    assert _kinds(tower, _table([_session(phase_over=True)])) == []  # dispatch.phase_over decides
    # cannot be told: still said, but not as a certainty
    assert _kinds(tower, _table([_session(phase_over=None)])) == [("question-unrouted", "medium")]
    assert _kinds(tower, _table([_session(quiet=29)])) == []  # still printing
    assert _kinds(tower, _table([_session(quiet=30)])) == [("question-unrouted", "high")]
    assert _kinds(tower, _table([_session(quiet=None)])) == []  # nothing to measure
    assert _kinds(tower, _table([_session(alive=False)])) == []  # gone, or on another host
    # a report of the previous phase is not this session's: report_state stays None
    assert _kinds(tower, _table([_session(report_state=None)])) == [("question-unrouted", "high")]


def test_the_tower_asks_dispatch_whether_a_quiet_workers_phase_is_over(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    import dispatch as d
    rec = {"branch": "7-work", "phase": "execute", "alive": True, "state": "live", "started": 100}
    monkeypatch.setattr(d, "records", lambda _root: [dict(rec)])
    monkeypatch.setattr(d, "last_output", lambda _rec: ("Which option?", 45))
    asked = []
    monkeypatch.setattr(d, "phase_over", lambda _root, r, rep, local=False: asked.append((r["branch"], rep, local)) or True)
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [
        {"worker": "7-work", "state": "planned", "epoch": 50},     # the plan session's word
        {"worker": "7-work", "state": "blocked", "epoch": 150}])  # this session's
    s = tower.sessions(out)[0]
    assert s["phase_over"] is True and s["report_state"] == "blocked"
    assert asked == [("7-work", {"worker": "7-work", "state": "blocked", "epoch": 150}, True)]  # local: no network
    monkeypatch.setattr(d, "last_output", lambda _rec: ("working", 5))  # busy: dispatch is not asked
    assert tower.sessions(out)[0]["phase_over"] is None and len(asked) == 1

def test_a_dead_session_whose_phase_is_over_is_no_dead_worker(render, tmp_path, monkeypatch):
    """#161: every ended session without `done` was flagged, also one whose phase was over."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    import dispatch as d
    rec = {"branch": "7-work", "phase": "plan", "alive": False, "state": "dead", "started": 100}
    monkeypatch.setattr(d, "records", lambda _root: [dict(rec)])
    monkeypatch.setattr(d, "last_output", lambda _rec: ("planned", 2))
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [])
    over = {"value": True}
    monkeypatch.setattr(d, "phase_over", lambda *_a, **_k: over["value"])

    def dead(sessions):
        return [f for f in tower.findings(_table(sessions), 60) if f["kind"] == "dead-worker"]

    s = tower.sessions(out)[0]
    assert s["phase_over"] is True  # asked of an ended session too, however recent its output
    assert dead([s]) == []
    over["value"] = None  # cannot be told: still reported
    assert len(dead([tower.sessions(out)[0]])) == 1
    over["value"] = False
    assert len(dead([tower.sessions(out)[0]])) == 1


# --- names git quotes without -z: local and remote compare, output never crashes ---

def _wt_with(out: Path, name: str, raw: bytes) -> Path:
    import os
    wt = out.parent / f"wt-{name}"
    _git(out, "worktree", "add", "-q", "-b", name, str(wt), "main")
    d = os.fsencode(str(wt / "src"))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, raw), "w") as f:
        f.write(name)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", name)
    return wt


def test_a_non_ascii_file_on_a_local_and_a_remote_branch_is_an_overlap(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(out, "remote", "add", "origin", str(origin))
    _git(out, "push", "-q", "origin", "main")
    _wt_with(out, "alpha", "größe.py".encode())
    wtb = _wt_with(out, "beta", "größe.py".encode())
    _git(wtb, "push", "-q", "origin", "beta")
    _git(out, "worktree", "remove", "--force", str(wtb))
    _git(out, "branch", "-D", "beta")
    r = _tower(out, "--json", "--remote")
    assert r.returncode == 0, r.stderr[-600:]
    t = json.loads(r.stdout)
    assert t["elsewhere"] and any("src/größe.py" in o["paths"] for o in t["overlaps"]), t["overlaps"]


def test_a_name_that_is_not_utf8_is_printed_escaped(render, tmp_path):
    import os
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _wt_with(out, "alpha", b"\xff.py")
    _wt_with(out, "beta", b"\xff.py")
    for args in ((), ("--json",)):
        r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), *args], cwd=out,
                           capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8:strict"})
        assert r.returncode == 0, r.stderr[-600:]
        assert "overlap" in r.stdout


def test_a_criss_cross_worktree_has_unknown_files_not_a_crash(render, tmp_path):
    """An ambiguous fork point raises in the review gate; the tower says 'unknown'."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "feat")
    (out / "a.md").write_text("a\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a")
    _git(out, "checkout", "-q", "main")
    (out / "b.md").write_text("b\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "b")
    _git(out, "merge", "-q", "--no-ff", "-m", "main takes feat", "feat")
    _git(out, "checkout", "-q", "feat")
    _git(out, "merge", "-q", "--no-ff", "-m", "feat takes main", "main~1")
    tower = _load_tower(out)
    d = tower.describe_worktree({"path": str(out), "branch": "feat"}, None)
    assert d["in_flight_unknown"] is True and d["in_flight"] == []



def _commit_files(out: Path, n: int, files: dict[str, str], msg: str) -> None:
    for i in range(n):
        for rel, text in files.items():
            p = out / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"{text}{i}\n")
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", f"{msg} {i}")


def test_balance_shows_how_much_of_what_lands_is_process(render, tmp_path):
    """Downstream, 47 % of two weeks' commits touched only process records and 19 %
    only product code, and nobody saw it until the owner asked. The tower shows
    the balance and names a process-heavy week."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _commit_files(out, 15, {".process-work/journal/2026-10-07.md": "REVIEW line "}, "docs: attest")
    _commit_files(out, 5, {"src/app.py": "x = "}, "feat: app")
    _commit_files(out, 3, {"src/app.py": "y = ", "specs/001-app/plan.md": "- [x] T"}, "feat: app task")
    table = json.loads(_tower(out, "--json").stdout)
    b = table["balance"]
    # the rendered template's base commit carries both kinds: mixed
    assert (b["commits"], b["process"], b["mixed"], b["product"]) == (24, 15, 4, 5), b
    heavy = [f for f in table["findings"] if f["kind"] == "process-heavy"]
    assert heavy and "15 of 24 commits" in heavy[0]["what"], table["findings"]
    assert "balance (7 d on main): 24 commits — 62% process only" in _tower(out).stdout
    # a product-led week raises nothing
    _commit_files(out, 20, {"src/app.py": "z = "}, "feat: more")
    table = json.loads(_tower(out, "--json").stdout)
    assert not [f for f in table["findings"] if f["kind"] == "process-heavy"]


def _mandate(out: Path, steering: dict | None) -> None:
    p = out / "docs/process/optimization.local.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({} if steering is None else {"steering": steering}), encoding="utf-8")


def test_the_process_share_limit_comes_from_the_mandate_and_falls_back_per_key(render, tmp_path):
    """v2.97 B5 (#416): one owner of the limit — `steering.process_share_max` and
    `process_share_window_weeks` from the mandate, else 40 % over four weeks; a wrong
    type is ignored, never guessed."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    assert tower.process_share_limit(out) == (0.4, 4)  # no mandate: as before
    _mandate(out, None)
    assert tower.process_share_limit(out) == (0.4, 4)  # a mandate without the block
    _mandate(out, {"process_share_max": 0.3, "process_share_window_weeks": 6})
    assert tower.process_share_limit(out) == (0.3, 6)
    _mandate(out, {"process_share_max": 0, "process_share_window_weeks": 1})
    assert tower.process_share_limit(out) == (0, 1)  # the bounds hold
    for bad in ("0.3", True, 1.5, -0.1, None):
        _mandate(out, {"process_share_max": bad, "process_share_window_weeks": 2})
        assert tower.process_share_limit(out) == (0.4, 2), bad
    for bad in ("3", True, 0, 2.5, -1):
        _mandate(out, {"process_share_max": 0.5, "process_share_window_weeks": bad})
        assert tower.process_share_limit(out) == (0.5, 4), bad
    _mandate(out, None)
    (out / "docs/process/optimization.local.json").write_text('{"steering": [1]}')
    assert tower.process_share_limit(out) == (0.4, 4)  # a block that is no mapping
    (out / "docs/process/optimization.local.json").write_text("{not json")
    assert tower.process_share_limit(out) == (0.4, 4)  # an unreadable mandate


def test_the_process_heavy_finding_takes_the_mandate_limit_and_keeps_its_week(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _commit_files(out, 15, {".process-work/journal/2026-10-07.md": "REVIEW line "}, "docs: attest")
    _commit_files(out, 5, {"src/app.py": "x = "}, "feat: app")
    _commit_files(out, 3, {"src/app.py": "y = ", "specs/001-app/plan.md": "- [x] T"}, "feat: app task")
    # 15 of 24 commits (62 %) touch only process records
    _mandate(out, {"process_share_max": 0.7, "process_share_window_weeks": 3})
    table = json.loads(_tower(out, "--json").stdout)
    assert table["balance"]["days"] == 7  # the tower's window stays one week
    assert not [f for f in table["findings"] if f["kind"] == "process-heavy"], table["findings"]
    _mandate(out, {"process_share_max": 0.5})
    table = json.loads(_tower(out, "--json").stdout)
    heavy = [f for f in table["findings"] if f["kind"] == "process-heavy"]
    assert heavy and "15 of 24 commits in 7 days" in heavy[0]["what"] and "50 %" in heavy[0]["what"], heavy


def test_a_stale_check_that_breaks_announces_nothing_instead_of_ending_every_watch(render, tmp_path, monkeypatch, capsys):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _load_tower(out)

    def broken(*_a, **_k):
        raise KeyError("pid")

    monkeypatch.setattr(mod, "stale_sessions", broken)
    assert mod.announce_stale(out, tmp_path / "seen.json", 60) == []
    assert "stale check skipped" in capsys.readouterr().err


def test_a_failed_report_is_a_high_finding_apart_from_blocked(render, tmp_path):
    """#270: a crash or timeout is `failed`, not `blocked` — nobody has a question to answer."""
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    spec = importlib.util.spec_from_file_location("tower_failed", out / "scripts/process/tower.py")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        tower = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tower)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    table = {"overlaps": [], "plans": [], "gates": [], "worktrees": [], "sessions": [],
             "reports": [{"worker": "w", "state": "failed", "minutes_ago": 1, "note": "timeout"}]}
    found = tower.findings(table, 60)
    assert [(f["kind"], f["severity"]) for f in found if f["kind"] in ("failed", "blocked")] == [("failed", "high")]


def test_a_fresh_status_file_keeps_a_commitless_worker_alive(render, tmp_path):
    """#270: a harness that writes events but no commits proves liveness by its status file."""
    import importlib.util
    import time as _time
    from datetime import datetime, timezone
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    spec = importlib.util.spec_from_file_location("tower_status", out / "scripts/process/tower.py")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        tower = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tower)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    status = tmp_path / "status.json"
    now = _time.time()
    status.write_text(json.dumps({"updated_at": datetime.fromtimestamp(now - 150, timezone.utc).isoformat()}))
    assert tower.status_age(str(status), now) == 2
    # a naive stamp is local time, not UTC (refute: off by the zone offset)
    status.write_text(json.dumps({"updated_at": datetime.fromtimestamp(now - 150).isoformat()}))
    assert tower.status_age(str(status), now) == 2
    # a stamp from the future is a wrong clock, never a fresh sign of life
    status.write_text(json.dumps({"updated_at": datetime.fromtimestamp(now + 3600, timezone.utc).isoformat()}))
    assert tower.status_age(str(status), now) is None
    assert tower.quiet_too_long(90, None, None, 60, tower.status_age(str(status), now))  # still stale
    status.write_text(json.dumps({"updated_at": datetime.fromtimestamp(now - 150, timezone.utc).isoformat()}))
    assert not tower.quiet_too_long(90, None, None, 60, tower.status_age(str(status), now))
    assert tower.quiet_too_long(90, None, None, 60, tower.status_age(str(tmp_path / "none.json"), now))
    status.write_text("{not json")
    assert tower.status_age(str(status), now) is None  # unreadable: no signal, never a fresh one


def test_the_stale_worker_finding_reads_the_status_file(render, tmp_path):
    """Refute of #270: `--wait` read the status file, the tower's stale-worker finding did not."""
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    spec = importlib.util.spec_from_file_location("tower_stale_status", out / "scripts/process/tower.py")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        tower = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tower)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    wt = {"branch": "w", "minutes_since_commit": 90, "ahead": 1}

    def stale(status_minutes_ago):
        table = {"overlaps": [], "plans": [], "gates": [], "reports": [], "worktrees": [dict(wt)],
                 "sessions": [{"branch": "w", "status_minutes_ago": status_minutes_ago}]}
        return [f for f in tower.findings(table, 60) if f["kind"] == "stale-worker"]
    assert stale(None) and stale(75)
    assert not stale(3)


def test_a_failed_worker_is_no_stale_worker_too(render, tmp_path):
    """Cross-model review (A/B run): a crashed worker got the `failed` finding and a second,
    bogus `stale-worker` one, while `phase_over` treats `failed` as over."""
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    spec = importlib.util.spec_from_file_location("tower_failed_quiet", out / "scripts/process/tower.py")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        tower = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tower)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    table = {"overlaps": [], "plans": [], "gates": [], "sessions": [],
             "worktrees": [{"branch": "w", "minutes_since_commit": 90, "ahead": 1}],
             "reports": [{"worker": "w", "state": "failed", "minutes_ago": 80, "note": "timeout"}]}
    kinds = [f["kind"] for f in tower.findings(table, 60)]
    assert "failed" in kinds and "stale-worker" not in kinds, kinds


# --- #377: a tmux session stuck at a permission prompt ---

# the dialog as a live tmux screen shows it (test_dispatch's say refutation), under its transcript
PROMPT_SCREEN = ("● Bash(gh pr view 12)\n> earlier\nBash command\n  gh pr view 12\n"
                 "Do you want to proceed?\n❯ 1. Yes\n  2. No\n")


def _tmux_session(d, monkeypatch, screen, quiet, tmux=True):
    """One live dispatched session whose screen tail is `screen`, `quiet` minutes
    since it wrote; `tmux=False` is a detached `claude -p` run (a pid, no window)."""
    rec = {"branch": "7-work", "phase": "execute", "issue": 7, "alive": True, "state": "live", "started": 100,
           **({"tmux_window": "@1", "tmux_session": "workers", "tmux_name": "7-work", "runner": "tmux"}
              if tmux else {"pid": 1, "runner": "detached"})}
    monkeypatch.setattr(d, "records", lambda _root: [dict(rec)])
    monkeypatch.setattr(d, "last_output", lambda _rec, lines=1: (
        "\n".join([ln for ln in screen.splitlines() if ln.strip()][-lines:]), quiet))
    monkeypatch.setattr(d, "phase_over", lambda *_a, **_k: False)


def _prompt_kinds(tower, out):
    return [(f["kind"], f["severity"]) for f in tower.findings(_table(tower.sessions(out)), 60)
            if f["kind"] in ("permission-prompt", "question-unrouted", "waiting-for-input")]


def test_a_tmux_session_at_a_permission_prompt_is_a_high_finding(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    import dispatch as d
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [])
    _tmux_session(d, monkeypatch, PROMPT_SCREEN, 11)
    s = tower.sessions(out)[0]
    assert s["prompt"] == "Do you want to proceed?" and s["last_output"] == "  2. No"
    f = [x for x in tower.findings(_table([s]), 60) if x["kind"] == "permission-prompt"]
    assert len(f) == 1 and f[0]["severity"] == "high"
    assert "7-work" in f[0]["what"] and "11 min" in f[0]["what"] and "Do you want to proceed?" in f[0]["what"]
    assert "approve" in f[0]["because"] and "allowlist" in f[0]["because"]
    # a prompt is no question for the steward: quiet long enough for one, still only the prompt
    _tmux_session(d, monkeypatch, PROMPT_SCREEN, 45)
    assert _prompt_kinds(tower, out) == [("permission-prompt", "high")]
    # the other shapes of the one recogniser: `Allow …?` and `(y/n)`
    for screen in ("> earlier\nAllow Bash(gh pr view 12)?\n", "> earlier\nOverwrite the file? (y/n)\n"):
        _tmux_session(d, monkeypatch, screen, 11)
        assert _prompt_kinds(tower, out) == [("permission-prompt", "high")], screen


def test_a_permission_prompt_under_the_current_tuis_input_line(render, tmp_path, monkeypatch):
    """#390 AC-2: the default input line reads `❯`; the dialog's own `❯ 1. Yes`
    stays the dialog's option, not an input line above it."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    import dispatch as d
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [])
    screen = ("❯\u00a0earlier\nBash command\n  gh pr view 12\n"
              "Do you want to proceed?\n❯ 1. Yes\n  2. No\n")
    _tmux_session(d, monkeypatch, screen, 11)
    assert tower.sessions(out)[0]["prompt"] == "Do you want to proceed?"
    assert _prompt_kinds(tower, out) == [("permission-prompt", "high")]
    rule = "─" * 40
    idle = f"● Done. Do you want to keep the old API?\n{rule}\n❯\u00a0\n{rule}\n  ⏵⏵ x\n"
    _tmux_session(d, monkeypatch, idle, 11)
    assert tower.sessions(out)[0]["prompt"] is None  # a question in prose above `❯` is no dialog


def test_no_dialog_a_short_wait_or_a_detached_run_is_no_permission_prompt(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    import dispatch as d
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [])
    idle = "● Done.\nDo you want to proceed? I asked above.\n> \n? for shortcuts\n"  # the words above the input line
    _tmux_session(d, monkeypatch, idle, 11)
    assert _prompt_kinds(tower, out) == [] and tower.sessions(out)[0]["prompt"] is None
    _tmux_session(d, monkeypatch, idle, 45)
    assert _prompt_kinds(tower, out) == [("question-unrouted", "high")]  # unchanged without a dialog
    _tmux_session(d, monkeypatch, PROMPT_SCREEN, 2)
    assert _prompt_kinds(tower, out) == []  # below PROMPT_MINUTES
    # a detached `claude -p` run never shows a prompt, whatever its log says
    _tmux_session(d, monkeypatch, PROMPT_SCREEN, 11, tmux=False)
    assert _prompt_kinds(tower, out) == [] and tower.sessions(out)[0]["prompt"] is None


def test_wait_wakes_on_a_permission_prompt_once(render, tmp_path, monkeypatch, capsys):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    import dispatch as d
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [])
    _tmux_session(d, monkeypatch, PROMPT_SCREEN, 11)
    assert tower.main(["--wait", "--timeout", "5", "--states", "prompt", str(out)]) == 0
    rec = json.loads(capsys.readouterr().out.splitlines()[0])
    assert rec["state"] == "prompt" and rec["worker"] == "7-work" and rec["issue"] == 7
    assert rec["line"] == "Do you want to proceed?" and rec["minutes_quiet"] == 11
    assert "approve" in rec["note"]
    # the same prompt wakes a re-armed watch no second time
    assert tower.main(["--wait", "--timeout", "3", "--states", "prompt", str(out)]) == 3
    # without `prompt` in --states no screen is looked at
    _tmux_session(d, monkeypatch, PROMPT_SCREEN.replace("proceed", "continue"), 11)
    assert tower.main(["--wait", "--timeout", "3", "--states", "pushed", str(out)]) == 3
    # below the threshold: no wake
    _tmux_session(d, monkeypatch, PROMPT_SCREEN.replace("proceed", "go on"), 2)
    assert tower.main(["--wait", "--timeout", "3", "--states", "prompt", str(out)]) == 3


def test_prompt_minutes_resolve_like_the_stale_budget(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    monkeypatch.delenv("PROCESS_PROMPT_MINUTES", raising=False)
    assert tower.resolve_prompt_minutes(out) == tower.PROMPT_MINUTES == 3
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"prompt_minutes": 5}))
    assert tower.resolve_prompt_minutes(out) == 5
    monkeypatch.setenv("PROCESS_PROMPT_MINUTES", "7")
    assert tower.resolve_prompt_minutes(out) == 7
    assert tower.resolve_prompt_minutes(out, 5) == 5
    r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json"], cwd=out,
                       capture_output=True, text=True, env={**os.environ, "PROCESS_PROMPT_MINUTES": "ten"})
    assert r.returncode != 0 and "PROCESS_PROMPT_MINUTES" in r.stderr
    # a negative threshold is no "at once" (refute v2.87); 0 is, on purpose
    for env in ({"PROCESS_PROMPT_MINUTES": "-5"}, {"PROCESS_STALE_MINUTES": "-1"}):
        r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json"], cwd=out,
                           capture_output=True, text=True, env={**os.environ, **env})
        assert r.returncode != 0 and "0 or more" in r.stderr, (env, r.stderr)
    r = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json", "--prompt-minutes", "-1"],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode != 0 and "0 or more" in r.stderr, r.stderr
    monkeypatch.setenv("PROCESS_PROMPT_MINUTES", "0")
    assert tower.resolve_prompt_minutes(out) == 0


def test_the_tower_reads_the_input_line_the_policy_names(render, tmp_path, monkeypatch):
    """Refute v2.87: on a harness whose input line is not `>`, a question in the
    worker's prose above it is no dialog — the tower reads `say_prompt` as `say` does."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load_tower(out)
    import dispatch as d
    monkeypatch.setattr(tower._report, "read_reports", lambda _root: [])
    prose = "● Done.\nDo you want to keep the old API (y/n)?\ncodex> \n"
    _tmux_session(d, monkeypatch, prose, 11)
    assert tower.sessions(out)[0]["prompt"] is not None  # the default input line is not on this screen
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"say_prompt": r"^codex> ?(.*)$"}))
    assert tower.sessions(out)[0]["prompt"] is None
    assert [k for k, _s in _prompt_kinds(tower, out)] == []


# --- v2.90 (#336): one owner of the hold rule — the tower shows the train's holds -------

def _published(out: Path, host: str, *records: dict) -> None:
    """Der Report-Ref eines anderen Hosts, wie `fetch_reports` ihn bringt — ohne Netz."""
    text = "".join(json.dumps(r) + "\n" for r in records)
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=out, input=text,
                          capture_output=True, text=True, check=True).stdout.strip()
    _git(out, "update-ref", f"refs/process/reports/{host}", blob)


def _hold_kinds(table: dict) -> list[tuple[str, str]]:
    return sorted((f["kind"], f["what"].split(":")[0]) for f in table["findings"]
                  if f["kind"] in ("train-hold", "blocked"))


def test_a_hold_behind_a_later_idle_is_a_train_hold_in_tower_and_train(render, tmp_path, monkeypatch):
    """#336: `blocked`, dann `idle` — der Zug hält, der Tower zeigte `idle`. Beide lesen jetzt
    `tower.train_holds`, auch ohne `--remote` (die veröffentlichten Refs liegen lokal)."""
    import importlib.util
    import time
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _worktree(out, "alpha", {"src/a.py": "a\n"})
    _git(out, "branch", "gamma", "alpha")
    _report(out, "blocked", "--class", "wait", "--worker", "alpha", "--note", "wait for #12")
    _report(out, "idle", "--worker", "alpha")
    _published(out, "otherhost", {"worker": "gamma", "epoch": int(time.time()), "state": "blocked",
                                  "note": "steward: hold", "host": "otherhost"})
    r = _tower(out, "--json")
    assert r.returncode == 0, r.stderr
    t = json.loads(r.stdout)
    assert sorted(h["worker"] for h in t["holds"]) == ["alpha", "gamma"], t["holds"]
    assert _hold_kinds(t) == [("train-hold", "alpha"), ("train-hold", "gamma")], t["findings"]
    hold = next(f for f in t["findings"] if f["kind"] == "train-hold" and f["what"].startswith("alpha"))
    assert hold["severity"] == "medium" and "wait for #12" in hold["what"]
    # the train holds the same branches — through the same function
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("train_for_holds", out / "scripts/process/train.py")
    train = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(train)
    by = {c["branch"]: c for c in train.candidates(out, "main", "main")}
    assert all(any("latest report `blocked`" in why for why in by[b]["reasons"]) for b in ("alpha", "gamma")), by
    assert set(train._tower.train_holds(out)) == {"alpha", "gamma"}
    monkeypatch.setattr(train._tower, "train_holds", lambda root, **_: {})
    by = {c["branch"]: c for c in train.candidates(out, "main", "main")}
    assert not any("latest report `blocked`" in why for b in ("alpha", "gamma") for why in by[b]["reasons"])


def test_a_blocked_latest_report_is_the_blocked_finding_only(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _worktree(out, "alpha", {"src/a.py": "a\n"})
    _report(out, "idle", "--worker", "alpha")
    _report(out, "blocked", "--class", "wait", "--worker", "alpha", "--note", "wait for #12")
    t = json.loads(_tower(out, "--json", "--stale-minutes", "0").stdout)
    assert [h["worker"] for h in t["holds"]] == ["alpha"]
    assert _hold_kinds(t) == [("blocked", "alpha blocked for 0 min")], t["findings"]


def test_a_merged_or_deleted_branch_shows_no_train_hold(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "merged", "main")
    (out / "m.txt").write_text("m\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "m")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--ff-only", "merged")
    _git(out, "branch", "gone")  # a worker is a branch when it reports (v2.97 B8)
    for worker in ("merged", "gone"):  # merged: not ahead; gone: no branch at all
        _report(out, "blocked", "--class", "wait", "--worker", worker, "--note", "old")
        _report(out, "idle", "--worker", worker)
    _git(out, "branch", "-D", "gone")
    t = json.loads(_tower(out, "--json").stdout)
    assert t["holds"] == [] and _hold_kinds(t) == [], (t["holds"], t["findings"])


def test_a_record_with_an_unhashable_note_never_crashes_the_hold_read(render, tmp_path):
    """Refute v2.90: another host's ref is data — a list as note must not crash the train."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    rec = {"worker": "alpha", "epoch": 1, "state": "idle", "note": ["x"], "host": "other"}
    assert tower.report_identity(rec)[3] == "['x']"
    assert isinstance(hash(tower.report_identity(rec)), int)


def test_a_host_first_read_during_the_run_brings_no_news(render, tmp_path, monkeypatch):
    """Refute v2.90: boarding could not fetch host `other`; its week-old blocked, released
    since, arrives before the push — it is history, not a hold of this run."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    local = [{"worker": "alpha", "epoch": 10, "state": "pushed", "note": "", "host": "me"}]
    monkeypatch.setattr(tower._report, "read_reports", lambda root, **kw: list(local))
    seen = tower.report_ids(out)
    local += [{"worker": "alpha", "epoch": 1, "state": "blocked", "note": "old", "host": "other"},
              {"worker": "alpha", "epoch": 2, "state": "review-pass", "note": "", "host": "other"}]
    assert tower.held_since(out, seen) == {}
    # the same blocked from a host boarding did read is news of this run
    local.append({"worker": "alpha", "epoch": 3, "state": "blocked", "note": "new", "host": "me"})
    assert tower.held_since(out, seen)["alpha"]["note"] == "new"


def _dated(root: Path, rel: str, text: str, msg: str, day: int) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    _git(root, "add", "-A")
    when = f"2026-03-{day:02d}T09:00:00+00:00"
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=root, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})


def test_issue_branch_commits_counts_a_rebased_copy_once_and_no_integration_commit(render, tmp_path, monkeypatch):
    """#413 (v2.96 A2, v2.97 B4): the commits on an issue's branches, local and remote, each
    `--no-merges <branch> --not <integration>`, authored since the claim; a local branch and
    its remote copy after a rebase count once (`git patch-id --stable`)."""
    from datetime import datetime, timezone
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-b", "12-x")
    _dated(out, "src/a.py", "a\n", "feat: a", 2)
    _dated(out, "src/b.py", "b\n", "feat: b", 3)
    _git(out, "push", "-q", "origin", "12-x")
    _git(out, "checkout", "-q", "main")
    _dated(out, "src/c.py", "c\n", "feat: c on main", 4)
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "12-x")
    _git(out, "rebase", "-q", "main")  # the local copy has new SHAs, origin/12-x the old ones
    _git(out, "checkout", "-q", "-b", "feat/12-more", "main")
    _dated(out, "src/d.py", "d\n", "feat: d", 5)
    _git(out, "checkout", "-q", "main")
    _dated(out, "src/e.py", "e\n", "feat: e on main", 6)
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "feat/12-more")
    _git(out, "merge", "-q", "--no-ff", "-m", "Merge main", "main")  # main's commits stay main's
    _git(out, "checkout", "-q", "-b", "13-y", "main")
    _dated(out, "src/y.py", "y\n", "feat: y", 5)
    _git(out, "checkout", "-q", "main")
    tower = _load_tower(out)
    assert tower.integration_ref(out) == "origin/main"
    assert tower.issue_branch_commits(out, 12, None) == 3  # a, b, d — not c, e, the merge, the copies
    assert tower.issue_branch_commits(out, 12, datetime(2026, 3, 2, 12, tzinfo=timezone.utc)) == 2
    assert tower.issue_branch_commits(out, 13, None) == 1
    assert tower.issue_branch_commits(out, 99, None) == 0
    monkeypatch.setattr(tower, "integration_ref", lambda _root: None)
    assert tower.issue_branch_commits(out, 12, None) is None  # no integration branch: unknown


# --- in progress: one rule over reports and dispatch records (v2.97 B2) -------------------

NOW = 1_794_000_000.0  # a fixed clock; DAY below
DAY = 86400


def _common(out: Path) -> Path:
    common = Path(_git(out, "rev-parse", "--git-common-dir").stdout.strip())
    return common if common.is_absolute() else out / common


def _put_reports(out: Path, *rows: dict) -> None:
    ledger = _ledger(out)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps({"host": "here", "note": "", **row}) + "\n")


def _put_record(out: Path, branch: str, **fields) -> None:
    d = _common(out) / "process-dispatch"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{branch}.json").write_text(json.dumps({"branch": branch, "phase": "plan", **fields}))


def _put_history(out: Path, issue: int, history: dict) -> None:
    d = _common(out) / "process-dispatch" / "phases"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{issue}.json").write_text(json.dumps(history))


@pytest.fixture
def hold_alarm(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {"tower_ui": True}})
    _repo(out)
    wt = _worktree(out, "b", {"work.md": "work"})
    tower = _load_tower(out)
    import dispatch as d
    now = int(time.time())
    monkeypatch.setattr(tower.time, "time", lambda: now)
    monkeypatch.setattr(d, "_pane_state", lambda _pane: "live")
    monkeypatch.setattr(d, "last_output", lambda *_a, **_kw: ("working", 0))
    monkeypatch.delenv("PROCESS_HOLD_ALARM_MINUTES", raising=False)
    rec = {"branch": "b", "issue": 7, "phase": "plan", "started": now - 60 * 1000,
           "worktree": str(wt), "tmux_window": "@7",
           "pending_prompt": {"since": now - 600, "text": "Allow edit?", "target": "edit"}}
    d._write_record(out, "b", rec)
    return out, tower, d, now, rec


@pytest.mark.parametrize("minutes", [239, 240])
def test_held_alarm_threshold_reaches_json_cli_and_fast_ui(hold_alarm, minutes, capsys, monkeypatch):
    """AC-B4: a recent screen and an old permission prompt can coexist with held."""
    out, tower, _, now, _ = hold_alarm
    _put_reports(out, {"worker": "b", "state": "planned", "epoch": now - minutes * 60})
    assert tower.main(["--json", "--section", "findings", str(out)]) == 0
    cli = json.loads(capsys.readouterr().out)
    ui = load_script(out / "scripts/process/tower_ui.py")
    monkeypatch.setattr(ui, "_tower", tower)
    fast = ui.build_table(out, slow=False)
    for data in (cli, fast):
        found = {f["kind"]: f for f in data["findings"] if f.get("branch") == "b"}
        assert found["permission-prompt"]["severity"] == "high"
        assert ("held" in found) == (minutes == 240)
        if minutes == 240:
            assert found["held"]["severity"] == "high" and found["held"]["actor"] == "steward"
    assert fast["sessions"][0].get("hold_phase_over") is (True if minutes == 240 else None)
    assert fast["sessions"][0]["phase_over"] is None


def test_hold_alarm_policy_cli_and_environment_precedence(hold_alarm, monkeypatch, capsys):
    """AC-B4: absent policy is unchanged and CLI/env zero means immediate."""
    out, tower, d, now, _ = hold_alarm
    _put_reports(out, {"worker": "b", "state": "planned", "epoch": now})
    assert "hold_alarm_minutes" not in d.load_policy(out)

    def held(*args):
        tower.main(["--json", "--section", "findings", *args, str(out)])
        return any(f["kind"] == "held" for f in json.loads(capsys.readouterr().out)["findings"])

    assert not held()
    policy = out / d.LOCAL_POLICY
    policy.write_text(json.dumps({"hold_alarm_minutes": 0}))
    with pytest.raises(SystemExit, match="hold_alarm_minutes.*positive integer"):
        d.load_policy(out)
    assert tower.resolve_hold_alarm_minutes(out) == 240
    assert "hold_alarm_minutes" in capsys.readouterr().err
    policy.write_text(json.dumps({"hold_alarm_minutes": 5}))
    assert d.load_policy(out)["hold_alarm_minutes"] == 5
    assert tower.resolve_hold_alarm_minutes(out) == 5
    monkeypatch.setenv("PROCESS_HOLD_ALARM_MINUTES", "0")
    assert held() and not held("--hold-alarm-minutes", "1")
    monkeypatch.setenv("PROCESS_HOLD_ALARM_MINUTES", "-1")
    assert held("--hold-alarm-minutes", "0")
    with pytest.raises(SystemExit, match="PROCESS_HOLD_ALARM_MINUTES.*0 or more"):
        tower.main(["--json", "--section", "worktrees", str(out)])


def test_hold_alarm_isolates_unknown_phase_and_filters_other_reports(hold_alarm, monkeypatch):
    """AC-B4: ask locally, isolate unreadable phase ends, preserve legacy finding filters."""
    out, tower, d, now, rec = hold_alarm
    epoch = now - 240 * 60
    states = {"b": "planned", "remote": "planned", "missing-epoch": "planned",
              "malformed-epoch": "planned", "blocked": "blocked", "failed": "failed",
              "done": "done", "running": "started"}
    for issue, (branch, state) in enumerate(states.items(), 8):
        if branch != "failed" and branch != "b":
            d._write_record(out, branch, {**rec, "branch": branch, "issue": issue, "started": 0,
                                          "remote": branch == "remote"})
        facts = ({} if branch == "missing-epoch" else
                 {"epoch": float("inf") if branch == "malformed-epoch" else epoch})
        _put_reports(out, {"worker": branch, "state": state, **facts})

    calls = []

    def phase(_root, record, _report, *, local):
        calls.append((record["branch"], local))
        if record["branch"] == "b":
            raise OSError("phase unreadable")
        return False

    monkeypatch.setattr(d, "phase_over", phase)
    table = tower.build(out, sections=["findings", "reports", "sessions"], slow=False)
    assert sorted(calls) == [("b", True), ("remote", True), ("running", True)]
    alarms = {(f["kind"], f.get("branch")): f for f in table["findings"]}
    assert {key for key in alarms if key[0] == "held"} == {("held", "b")}
    assert alarms["held", "b"]["severity"] == "medium"
    assert alarms["held", "b"]["reason"] == "unknown"
    assert alarms["failed", "failed"]["severity"] == "high"
    assert alarms["blocked", "blocked"]["severity"] == "high"
    assert "malformed-epoch" not in {r["worker"] for r in table["reports"]}
    rows = {r["branch"]: r for r in table["sessions"]}
    assert "hold_phase_over" not in rows["missing-epoch"]
    assert rows["running"]["hold_phase_over"] is False


@pytest.mark.parametrize("match", ["full", "alias", "prefix", "session", "worktree", "record"])
def test_hold_alarm_binds_saved_reason_to_full_worktree_head_and_session(hold_alarm, monkeypatch, tmp_path, match):
    """AC-B4: a saved reason for a different head or session is historical."""
    out, tower, d, now, rec = hold_alarm
    _put_reports(out, {"worker": "b", "state": "planned", "epoch": now - 240 * 60})
    head = _git(Path(rec["worktree"]), "rev-parse", "HEAD").stdout.strip()
    if match == "alias":
        alias = tmp_path / "worktree-alias"
        alias.symlink_to(rec["worktree"], target_is_directory=True)
        rec = {**rec, "worktree": str(alias)}
        d._write_record(out, "b", rec)
    memo_head = head if match != "prefix" else head[:-1] + ("0" if head[-1] != "0" else "1")
    session = d._blocked.session_identity(rec)
    if match == "session":
        session["tmux_window"] = "@8"
    if match == "worktree":
        inventory = tower.worktrees(out)
        monkeypatch.setattr(tower, "worktrees", lambda _root: [w for w in inventory if w.get("branch") != "b"])
    if match == "record":
        monkeypatch.setattr(d, "_pane_state", lambda _pane: "unknown")
    history = d.issue_history(out, 7)
    history["plan_gate_actions"] = {"b": {"head": memo_head, "session": session, "attempt": 1,
                                          "outcome": "red", "retry_spent": False, "diagnostic": "form verdict"}}
    _put_history(out, 7, history)
    table = tower.build(out, sections=["findings"], slow=False)
    alarm = next(f for f in table["findings"] if f["kind"] == "held")
    reason = {"full": "form", "alias": "form", "prefix": "judgement", "session": "judgement",
              "worktree": "unknown", "record": "unknown"}
    assert alarm["severity"] == "high" and alarm["reason"] == reason[match]
    assert (alarm["because"] == "form verdict") == (match in ("full", "alias"))


def test_in_progress_is_the_last_report_per_worker_or_a_record_without_one(render, tmp_path, monkeypatch):
    """A worker that moved on holds its old issue no longer; `review-pass` counts (the work waits
    for the train), `failed`, `done` and `idle` do not; a dispatch record without a report counts,
    a hand-over to another host too; an issue silent for 15 days is dormant — shown, not counted."""
    monkeypatch.setenv("PROCESS_HOST", "here")
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _put_reports(out,
                 {"worker": "w1", "issue": 5, "state": "planned", "epoch": NOW - 5 * DAY},
                 {"worker": "w9", "issue": 7, "state": "planned", "epoch": NOW - 3 * DAY},
                 {"worker": "w1", "issue": 6, "state": "planned", "epoch": NOW - 4 * DAY},
                 {"worker": "w9", "issue": 21, "state": "done", "epoch": NOW - 2 * DAY},
                 {"worker": "w2", "issue": 7, "state": "review-pass", "epoch": NOW - DAY, "track": "B"},
                 {"worker": "w3", "issue": 8, "state": "failed", "epoch": NOW - DAY},
                 {"worker": "w4", "issue": 9, "state": "done", "epoch": NOW - DAY},
                 {"worker": "w5", "issue": 10, "state": "idle", "epoch": NOW - DAY},
                 {"worker": "w6", "issue": 11, "state": "planned", "epoch": NOW - 15 * DAY})
    _put_record(out, "b12", issue=12, started=NOW - 3600, track="process")
    _put_record(out, "b13", issue=13, started=NOW - 2 * DAY, remote=True)
    _put_record(out, "w4", issue=9, started=NOW - 3 * DAY)  # its `done` came after the start
    _put_history(out, 6, {"phase": "plan", "branch": "w1", "track": "A", "branches": {
        "w1": {"starts": [["plan", NOW - 4 * DAY - 100]]}, "x": {"starts": [["brainstorm", NOW - 6 * DAY]]}}})
    tower = _load_tower(out)
    t = tower.in_progress(out, fetch=False, now=NOW)
    got = {e["issue"]: e for e in t["in_progress"]}
    assert set(got) == {6, 7, 12, 13}, got
    assert [e["issue"] for e in t["dormant"]] == [11] and tower.DORMANT_DAYS == 14
    assert got[6]["track"] == "A" and got[6]["claimed"] == NOW - 6 * DAY  # the earliest start of any branch
    assert got[7]["track"] == "B" and got[7]["claimed"] == NOW - 3 * DAY  # else the earliest report
    assert got[7]["state"] == "review-pass" and got[7]["worker"] == "w2"
    assert got[12]["track"] == "process" and got[12]["source"] == "record"
    assert got[13]["track"] is None and got[13]["remote"] is True and got[13]["state"] == "remote"
    assert t["fetched"] is None and t["notes"] == ["landing not checked (no fresh fetch)"]
    # with the fetch and no origin: the other hosts are not read, and it says so
    t = tower.in_progress(out, now=NOW)
    assert t["fetched"] is False and "other hosts not read — may undercount" in t["notes"]


def test_in_progress_reads_the_other_hosts_published_reports_and_names_their_age(render, tmp_path, monkeypatch):
    monkeypatch.setenv("PROCESS_HOST", "here")
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    line = json.dumps({"worker": "ios-9", "issue": 9, "state": "pushed", "epoch": NOW - 14 * 60, "host": "mac",
                       "track": "A"}) + "\n"
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=out, input=line, capture_output=True,
                          text=True, check=True).stdout.strip()
    _git(out, "update-ref", "refs/process/reports/mac", blob)
    tower = _load_tower(out)
    t = tower.in_progress(out, fetch=False, now=NOW)
    [e] = t["in_progress"]
    assert e["issue"] == 9 and e["host"] == "mac" and e["track"] == "A"
    assert t["hosts"] == {"mac": 14} and "host mac as of 14 min ago" in t["notes"]


def test_the_tower_shows_one_wip_line_per_track_with_its_overrides(render, tmp_path, monkeypatch):
    """v2.97 B3: the tower reads the work in progress per track against the mandate's limits and
    the WIP overrides dispatch logged in the last 7 days; without a steering block, nothing."""
    import time
    from datetime import datetime, timedelta, timezone
    monkeypatch.setenv("PROCESS_HOST", "here")
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    assert tower.wip(out) == []
    (out / "docs/process/optimization.local.json").write_text(json.dumps({"steering": {
        "tracks": {"A": "a", "B": "b"}, "wip_per_track": 2, "process_issues_in_progress": 1}}))
    now = time.time()
    _put_reports(out, {"worker": "w1", "issue": 5, "state": "planned", "epoch": now - 60, "track": "A"},
                 {"worker": "w2", "issue": 6, "state": "pushed", "epoch": now - 60})
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    new = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    (_common(out) / "process-gate-events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (
        {"ts": old, "gate": "wip", "outcome": "override", "track": "A"},
        {"ts": new, "gate": "wip", "outcome": "override", "track": "A"},
        {"ts": new, "gate": "wip", "outcome": "refused", "track": "A"})))
    rows = {r["track"]: r for r in tower.wip(out)}
    assert rows["A"] == {"track": "A", "limit": 2, "in_progress": [5], "overrides_7d": 1}
    assert rows["B"]["in_progress"] == [] and rows["process"]["limit"] == 1
    assert rows["untracked"] == {"track": "untracked", "limit": None, "in_progress": [6], "overrides_7d": 0}
    text = _tower(out).stdout
    assert "wip: A 1/2 (#5, 1 override in 7 d)" in text and "untracked 1 (#6)" in text


def test_a_report_carries_its_track_and_the_network_calls_take_a_deadline(render, tmp_path, monkeypatch):
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("report_under_test", out / "scripts/process/report.py")
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)
    monkeypatch.setenv("PROCESS_TRACK", "A")
    assert report.write_report(out, "planned", issue=3, note="", worker="w", model="m")["track"] == "A"
    assert report.write_report(out, "planned", issue=3, note="", worker="w", model="m", track="B")["track"] == "B"
    monkeypatch.delenv("PROCESS_TRACK")
    assert "track" not in report.write_report(out, "planned", issue=3, note="", worker="w", model="m")
    seen = []
    monkeypatch.setattr(report, "_run", lambda argv, timeout=60: seen.append((argv[3], timeout)) or True)
    report.fetch_reports(out, timeout=15)
    report.sync_reports(out, timeout=15)
    report.fetch_reports(out)
    assert seen == [("fetch", 15), ("update-ref", 15), ("push", 15), ("fetch", 60)]


def test_reports_are_published_only_under_a_steering_block(render, tmp_path, monkeypatch):
    """`done` from the train or `finish` reaches the other host's WIP count only once published:
    with `steering` in the mandate the reports are synced, without it nothing is pushed."""
    import importlib.util
    import json
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    spec = importlib.util.spec_from_file_location("report_pub", out / "scripts/process/report.py")
    rep = importlib.util.module_from_spec(spec)
    import sys
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        spec.loader.exec_module(rep)
        calls = []
        monkeypatch.setattr(rep, "sync_reports", lambda root, timeout=60: calls.append(timeout) or True)
        assert rep.publish_if_steered(out) is None and calls == []
        (out / "docs/process/optimization.local.json").write_text(
            json.dumps({"steering": {"wip_per_track": 2}}), encoding="utf-8")
        assert rep.publish_if_steered(out) is True and calls == [15]
        monkeypatch.setattr(rep, "sync_reports", lambda root, timeout=60: False)
        assert rep.publish_if_steered(out) is False
    finally:
        sys.path.remove(str(out / "scripts/process"))


# --- v2.104 P2.3: done-report filter, in_flight cap, lazy --section, 2-pass codex_findings ---

def test_p23_done_report_filter_and_all_reports_flag(render, tmp_path, monkeypatch):
    """P2.3: `done` reports older than 7 days are hidden from `table["reports"]` and counted
    in `historical_done_count`, while active worktrees, recent `done`, non-`done` reports and
    `--all-reports` stay visible; `latest_reports()` itself stays unfiltered."""
    import time as _time
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    now = _time.time()
    old = now - 10 * 24 * 3600
    recent = now - 2 * 24 * 3600
    sample = [
        {"worker": "old-done", "branch": "old-done", "state": "done", "epoch": old},
        {"worker": "recent-done", "branch": "recent-done", "state": "done", "epoch": recent},
        {"worker": "old-blocked", "branch": "old-blocked", "state": "blocked", "epoch": old},
        {"worker": "main", "branch": "main", "state": "done", "epoch": old},  # active worktree
    ]
    monkeypatch.setattr(tower._report, "read_reports", lambda _root, remote=False, strict=False: sample)
    assert len(tower.latest_reports(out)) == 4  # layer untouched

    t = tower.build(out)
    workers = {r["worker"] for r in t["reports"]}
    assert workers == {"recent-done", "old-blocked", "main"}
    assert t["historical_done_count"] == 1
    assert tower.build(out, sections=["reports"])["reports"] == t["reports"]

    t_all = tower.build(out, all_reports=True)
    assert len(t_all["reports"]) == 4 and t_all["historical_done_count"] == 0


def test_p23_in_flight_cap_preserves_overlaps_and_render_count(render, tmp_path, monkeypatch):
    """P2.3: `in_flight` is capped to 20 paths after `overlaps()` and `findings()`, so an
    overlap on file #25 is still caught, `in_flight_count` & `render()` report 25, and
    `full_paths=True` returns all 25 paths."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    files_a = [f"src/f{i:02d}.py" for i in range(25)]
    files_b = ["src/f24.py"]  # overlaps only past index 20!
    fake_wts = [
        {"path": str(out), "branch": "feat-a", "head": "aaa", "ahead": 1, "behind": 0,
         "in_flight": list(files_a), "dirty": 0, "minutes_since_commit": 5},
        {"path": str(out), "branch": "feat-b", "head": "bbb", "ahead": 1, "behind": 0,
         "in_flight": list(files_b), "dirty": 0, "minutes_since_commit": 5},
    ]
    monkeypatch.setattr(tower, "worktrees", lambda _root: [{"i": 0}, {"i": 1}])
    monkeypatch.setattr(tower, "describe_worktree", lambda w, _ref: dict(fake_wts[w["i"]],
                                                                         in_flight=list(fake_wts[w["i"]]["in_flight"])))
    t = tower.build(out)
    assert t["overlaps"] and any("src/f24.py" in o.get("paths", []) for o in t["overlaps"]), t["overlaps"]
    wt_a = next(w for w in t["worktrees"] if w["branch"] == "feat-a")
    assert len(wt_a["in_flight"]) == 20 and wt_a["in_flight_count"] == 25
    assert "25 file(s) in flight" in tower.render(t)
    t_full = tower.build(out, full_paths=True)
    wt_a_full = next(w for w in t_full["worktrees"] if w["branch"] == "feat-a")
    assert len(wt_a_full["in_flight"]) == 25 and wt_a_full["in_flight_count"] == 25


def test_p23_lazy_section_equivalence_and_skips_unrelated_sections(render, tmp_path, monkeypatch, capsys):
    """P2.3: `build(sections=["findings"])["findings"] == build()["findings"]` while skipping
    `lanes`, `reviews_today`, `wip`; `--section wip` does not KeyError on findings filter."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    tower = _load_tower(out)
    full = tower.build(out)

    called = []
    for fn in ("lanes", "reviews_today", "wip"):
        monkeypatch.setattr(tower, fn, lambda *a, _n=fn, **kw: called.append(_n) or [])
    sliced = tower.build(out, sections=["findings"])
    assert list(sliced) == ["findings"]
    assert sliced["findings"] == full["findings"]
    assert called == [], f"unused sections ran: {called}"

    # CLI --json --section wip must not KeyError on findings filtering
    assert tower.main(["--json", "--section", "wip", str(out)]) == 0
    got = json.loads(capsys.readouterr().out)
    assert list(got) == ["wip"]




@pytest.mark.parametrize("count", [0, 1])
def test_tower_counts_open_risks(render, tmp_path, count):
    out = render(tmp_path, {"project_name": "risk"})
    _repo(out)
    if count:
        _commit_files(out, 1, {".process-work/plans/archive/risk.md": "## Residuals\n- R1 Left open\n"}, "risk")
    response = _tower(out, "--json", "--section", "risks")
    assert response.returncode == 0, response.stderr
    assert json.loads(response.stdout)["risks"] == {"open": count, "error": None}
    tower = _load_tower(out)
    assert f"open risks: {count}" in tower.render(tower.build(out))
    assert "risks" not in tower.build(out, sections=["risks"], slow=False)


def test_unreadable_register_is_unknown_not_zero(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "risk"})
    _repo(out)
    tower = _load_tower(out)
    import risks

    def fail(*args):
        raise OSError("private fault path")

    monkeypatch.setattr(risks, "collect", fail)
    table = tower.build(out, sections=["risks", "worktrees"])
    assert table["risks"]["open"] is None and table["risks"]["error"]
    assert table["worktrees"]
    assert "risks unknown" in tower.render(tower.build(out))
    slow = tower.slow_sections(out, table)
    assert "findings" in slow and "lanes" in slow and slow["risks"] == table["risks"]


def test_the_selection_source_is_silent_without_the_key(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "demo"})
    _repo(out)
    result = _tower(out, "--json", "--section", "findings")
    assert result.returncode == 0, result.stderr
    assert not any(f["kind"].startswith("selection-") for f in json.loads(result.stdout)["findings"])


def test_tower_entry_point_sees_the_train_homes_red_record(render, tmp_path):
    from test_select_armed_train import _red_net, _world

    home, env = _world(render, tmp_path)
    green = _red_net(home)
    _git(home, "commit", "--allow-empty", "-qm", "landed since green")
    _git(home, "push", "--no-verify", "origin", "main")
    tip = _git(home, "rev-parse", "HEAD").stdout.strip()
    other = tmp_path / "other"
    origin = _git(home, "remote", "get-url", "origin").stdout.strip()
    _git(home, "clone", "-q", origin, str(other))

    def findings(root):
        cmd = [sys.executable, "scripts/process/tower.py", "--json", "--section", "findings", str(root)]
        result = subprocess.run(cmd, cwd=other, env=env, text=True, capture_output=True)
        assert result.returncode == 0, result.stderr
        return {f["kind"]: f for f in json.loads(result.stdout)["findings"]}

    finding = findings(home)["selection-suspect"]
    assert finding["severity"] == "high" and green in finding["because"] and tip in finding["because"]
    there = findings(other)
    assert "selection-suspect" not in there and "selection-not-armed-here" in there


@pytest.fixture
def flow_repo(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "Flow", "modules": {"telemetry": True}})
    _repo(out)
    return out


def test_form_armed_at_accepts_applied_observe_warning(flow_repo):
    """AC-6: a local shadow warning does not hide the integrated arming record."""
    from datetime import datetime, timedelta, timezone

    armed = datetime.now(timezone.utc) - timedelta(days=2)
    gate = "form-strict"
    path = flow_repo / "docs/process/gate-changes.local.jsonl"
    restore = {"gate": gate, "action": "restore", "ts": armed.isoformat()}
    path.write_text(json.dumps(restore) + "\n", encoding="utf-8")
    _git(flow_repo, "add", str(path))
    _git(flow_repo, "commit", "-qm", "Record integrated restore")
    _git(flow_repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    weaken = {"gate": gate, "action": "weaken", "to": "shadow", "observe": True,
              "decision": "owner — rollback", "ts": (armed + timedelta(days=1)).isoformat()}
    with path.open("a", encoding="utf-8") as changes:
        changes.write(json.dumps(weaken) + "\n")

    tower = load_script(flow_repo / "scripts/process/tower.py")
    assert tower.form_armed_at(flow_repo) == armed


def test_flow_panel_without_telemetry_says_so(flow_repo):
    """AC-20."""
    (flow_repo / "scripts/process/process_kpis.py").unlink()
    proc = _tower(flow_repo, "--flow", "--json")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"v": 1, "days": 28, "why": "module_unavailable"}


@pytest.mark.skipif(sys.platform != "linux", reason="process-state check uses Linux procfs")
def test_flow_timeout_stops_descendant_and_returns_fixed_reason(flow_repo, monkeypatch):
    """AC-21."""
    import time

    from _helpers import load_script

    module = load_script(flow_repo / "scripts/process/tower.py")
    marker = flow_repo / "ready"
    script = flow_repo / "scripts/process/process_kpis.py"
    descendant = (
        "import os,time; from pathlib import Path; "
        f"ready = Path({str(marker)!r}); pending = ready.with_suffix('.tmp'); "
        "pending.write_text(str(os.getpid())); pending.replace(ready); time.sleep(120)"
    )
    script.write_text(
        f"import subprocess,sys\nsubprocess.Popen([sys.executable, '-c', {descendant!r}])\n"
    )
    real_popen = subprocess.Popen

    class AfterDescendantStarts(real_popen):
        def communicate(self, input=None, timeout=None):
            if timeout == 120:
                deadline = time.monotonic() + 15
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert marker.exists()
                # Expire the real deadline while the ready descendant holds stderr.
                timeout = 0
            return super().communicate(input=input, timeout=timeout)

    monkeypatch.setattr(module.process_git.subprocess, "Popen", AfterDescendantStarts)
    assert module.flow_panel(flow_repo) == {"v": 1, "days": 28, "why": "timeout"}
    pid = int(marker.read_text())
    status = Path(f"/proc/{pid}/stat")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            if status.read_text().split(") ", 1)[1][0] == "Z":
                return
        except FileNotFoundError:
            return  # already reaped
        time.sleep(0.01)
    pytest.fail("the descendant survived process-group teardown")


def test_flow_is_absent_from_default_and_remote_builds(flow_repo):
    """AC-22."""
    marker = flow_repo / "ran-flow"
    (flow_repo / "scripts/process/process_kpis.py").write_text(
        "from pathlib import Path\n"
        "def owner_touch_findings(root):\n"
        "    return []\n"
        "if __name__ == '__main__':\n"
        f"    Path({str(marker)!r}).touch()\n"
    )
    for flags in ([], ["--remote"]):
        proc = _tower(flow_repo, "--json", *flags)
        assert proc.returncode == 0
        assert "flow" not in json.loads(proc.stdout)
        assert not marker.exists()


@pytest.mark.parametrize("flag", ["--remote", "--wait", "--section=worktrees"])
def test_flow_remote_combination_is_rejected(flow_repo, flag):
    """AC-26."""
    proc = _tower(flow_repo, "--flow", flag)
    assert proc.returncode == 2 and "--flow" in proc.stderr


def test_flow_is_local_even_with_remote_environment_default(flow_repo, monkeypatch):
    """AC-22/26. The remote default applies to the ordinary tower only."""
    (flow_repo / "scripts/process/process_kpis.py").unlink()
    monkeypatch.setenv("PROCESS_TOWER_REMOTE", "1")
    proc = _tower(flow_repo, "--flow", "--json")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"v": 1, "days": 28, "why": "module_unavailable"}


@pytest.mark.parametrize(("days", "status"), [("0", 2), ("1", 0), ("365", 0), ("366", 2), ("4.5", 2)])
def test_flow_cli_day_range_is_shared_with_telemetry(flow_repo, days, status, monkeypatch):
    """AC-41."""
    from _helpers import run_py

    monkeypatch.setenv("PROCESS_TOWER_REMOTE", "1")
    direct = run_py(flow_repo / "scripts/process/process_kpis.py", "flow-panel", "--json", "--days", days)
    tower = _tower(flow_repo, "--flow", "--json", "--days", days)
    assert direct.returncode == tower.returncode == status
    if status == 0:
        actual = json.loads(tower.stdout)
        expected = json.loads(direct.stdout)
        assert actual.pop("now") and expected.pop("now")
        assert actual == expected and actual["days"] == int(days)


@pytest.mark.parametrize("mode,kind,severity", [("armed", "train-armed", "low"),
                                               ("unknown", "train-arm-unknown", "high")])
def test_tower_train_arm_findings(render_git, tmp_path, mode, kind, severity):
    from datetime import datetime, timedelta, timezone

    out = render_git(tmp_path / "repo", {"project_name": "t", "modules": {}})
    path = out / ".git/process-train/train-arm.json"
    last = datetime.now(timezone.utc) - timedelta(minutes=10)
    path.parent.mkdir()
    path.write_text(json.dumps({
        "v": 1, "mode": mode, "timestamp": (last + timedelta(minutes=1)).isoformat(),
        "reason": "week checked", "generation": "a" * 32, "endpoint_digest": "b" * 64,
        "evidence": {"first": (last - timedelta(days=7)).isoformat(),
                     "last": last.isoformat(), "dates": 8, "rows": 8},
    }))
    result = _tower(out, "--json", "--section", "findings")
    assert result.returncode == 0, result.stderr
    findings = json.loads(result.stdout)["findings"]
    found, = [f for f in findings if f["kind"] == kind]
    assert found["severity"] == severity


# --- Q (T6): decisions taken on the recommendation, with their veto window -------------------------

_Q_BLOCK = """- DECISION NEEDED 2026-12-09 owner: Which list order does the overview use?
  - frame: the overview lists items; the worker stopped at the sort order
  - option A: newest first effect: you see fresh items at once
  - option B: by name effect: you find a known item faster
  - recommendation: A fresh items matter most in daily use
  - reversible: yes — the order is one line of code
"""
_Q_PLAN = "# Feature\n\ntier: 1\nissue: #7\n\n## Decisions\n\n- DECISION 2026-12-09 dev-process: start.\n"


def test_vetoable(render, tmp_path):
    import datetime as dt
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    assert oq.ask(wt, rel, _Q_BLOCK.encode(), now=now) == 0
    qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    second = _Q_BLOCK.replace("Which list order", "Which colour")
    assert oq.ask(wt, rel, second.encode(), now=now) == 0
    q2 = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    rows = {r["id"]: r for r in tower.vetoable(out, now + dt.timedelta(hours=1))}
    row = rows[qid]
    assert row["state"] == "open" and not row["merged"] and row["branch"] == "7-feature" and row["plan"] == rel
    assert row["recommendation"].startswith("A") and row["chosen"] == "A" and row["until"] == "2026-12-10T1200Z"
    assert [o["key"] for o in row["options"]] == ["A", "B"] and row["options"][1]["effect"]
    assert row["frame"].startswith("the overview") and [c.split()[0] for c in row["commands"]] == ["veto", "answer"]
    assert tower.vetoable(out, now + dt.timedelta(hours=30))[0]["state"] == "closed"
    # a bad stamp is unknown, never closed
    path = wt / rel
    good = path.read_text()
    path.write_text(good.replace("veto until 2026-12-10T1200Z", "veto until 2026-12-99T1200Z", 1))
    rows = {r["id"]: r for r in tower.vetoable(out, now + dt.timedelta(days=30))}
    assert rows[qid]["state"] == "unknown" and rows[q2]["state"] == "closed"
    path.write_text(good)
    # vetoed and confirmed; the veto is held until a session or a queue entry takes it
    assert oq.veto(wt, qid, b"by name", now=now) == 0
    assert oq.answer(wt, q2, b"fine", now=now) == 0
    rows = {r["id"]: r for r in tower.vetoable(out, now)}
    assert rows[qid]["state"] == "vetoed" and rows[q2]["state"] == "confirmed"
    table = tower.build(out, sections=["vetoable", "findings"])
    kinds = [f["kind"] for f in table["findings"]]
    assert "owner-veto-held" in kinds and table["vetoable"]


def test_vetoable_merged_rows_close_only_from_the_integration_ref(render, tmp_path):
    import datetime as dt
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    assert oq.ask(wt, rel, _Q_BLOCK.encode(), now=now) == 0
    qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    asked = _git(wt, "rev-parse", "HEAD").stdout.strip()
    assert oq.veto(wt, qid, b"no", now=now) == 0  # a local W1 veto, then the branch departs without it
    _git(out, "merge", "-q", "--no-ff", asked, "-m", "train merge")
    [row] = [r for r in tower.vetoable(out, now) if r["id"] == qid]
    assert row["merged"] and row["state"] == "open" and [c.split()[0] for c in row["commands"]] == ["veto"]
    kinds = [f["kind"] for f in tower.build(out, sections=["findings"])["findings"]]
    assert "owner-veto-raced" in kinds
    assert oq.veto(out, qid, b"no", now=now) == 0  # the rerun takes W2: a follow-up branch
    rows = [r for r in tower.vetoable(out, now) if r["id"] == qid]
    assert rows and all(r["state"] == "vetoed" for r in rows if r["merged"])
    kinds = [f["kind"] for f in tower.build(out, sections=["findings"])["findings"]]
    assert "owner-veto-followup" in kinds and "owner-veto-raced" not in kinds


def test_vetoable_held_unless_the_rework_session_takes_it(render, tmp_path, monkeypatch):
    """Review R1 F4/A3 (L-Q1): a veto is held until the rework session — the one whose own
    plans at its start already held the open rework line — takes it; a pre-veto session of
    the same phase, or an ended one, does not."""
    import datetime as dt
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    d = oq._dispatch()
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    rec = {"branch": "7-feature", "phase": "plan", "issue": 7, "worktree": str(wt), "state": "live"}
    d._write_record(out, "7-feature", rec)
    assert oq.ask(wt, rel, _Q_BLOCK.encode(), now=now) == 0
    qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    asked = _git(wt, "rev-parse", "HEAD").stdout.strip()
    assert oq.veto(wt, qid, b"by name", now=now) == 0
    vetoed = _git(wt, "rev-parse", "HEAD").stdout.strip()

    def held(live=True, **change):
        monkeypatch.setattr(d, "_same_process", lambda _rec: live)
        d._write_record(out, "7-feature", {**rec, **change})
        [row] = [r for r in tower.vetoable(out, now) if r["id"] == qid]
        return "owner-veto-held" in [f["kind"] for f in row["flags"]]

    # audit problem 3: the session that decided (started before the veto) is the controller's
    # to return — live it waits for the end, ended it is returned: no manual advice either way
    assert not held(start_head=asked)
    assert not held(start_head=asked, live=False)
    assert not held(start_head=vetoed)  # the rework session
    assert held(start_head=vetoed, live=False)  # it ended: nothing takes the veto now
    assert held(start_head="nonsense")
    # review R2 F1: a remote or unknown record takes nothing; nor does a live session that
    # ended its phase (a tmux window parked at its prompt) or whose reports cannot be read
    assert held(start_head=vetoed, remote=True)
    load = d._load_record
    monkeypatch.setattr(d, "_load_record", lambda *a: (lambda got: got and (got[0], {**got[1], "state": "unknown"}))(
        load(*a)))
    assert held(start_head=vetoed)
    monkeypatch.setattr(d, "_load_record", load)
    for state in ("planned", "blocked"):
        monkeypatch.setattr(d._report, "read_reports",
                            lambda *_a, state=state, **_kw: [{"worker": "7-feature", "state": state, "epoch": 1}])
        assert held(start_head=vetoed)
    monkeypatch.setattr(d._report, "read_reports", lambda *_a, **_kw: [])
    assert not held(start_head=vetoed)

    def unreadable(*_a, **_kw):
        raise d._report.ReportReadError("bad report")

    monkeypatch.setattr(d._report, "read_reports", unreadable)
    assert held(start_head=vetoed)


def test_owner_veto_held_advice_is_a_working_command_with_the_owners_words(render, tmp_path, monkeypatch):
    """Audit problem 3: where nothing returns a veto, the tower's advice is one complete command
    (issue, tier, branch, the controller's own brief) that queues the rework with the owner's
    words; where the controller returns the work itself, there is no manual advice."""
    import datetime as dt
    import shlex
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    d = oq._dispatch()
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    d._write_record(out, "7-feature", {"branch": "7-feature", "phase": "plan", "issue": 7})  # `ask` reads the phase
    assert oq.ask(wt, rel, _Q_BLOCK.encode(), now=now) == 0
    qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    assert oq.veto(wt, qid, b"B please, by name", now=now) == 0
    d._record_path(out, "7-feature").unlink()  # the session is gone and nothing queued the rework
    vetoed = _git(wt, "rev-parse", "HEAD").stdout.strip()

    def flags():
        [row] = [r for r in tower.vetoable(out, now) if r["id"] == qid]
        return [f for f in row["flags"] if f["kind"] == "owner-veto-held"]

    [flag] = flags()
    cmd = flag["command"]
    assert flag["because"].endswith(cmd) and not cmd.startswith("dispatch.py stop")
    argv = shlex.split(cmd)
    assert argv[:3] == ["dispatch.py", "queue", "add"]
    r = subprocess.run([sys.executable, str(out / "scripts/process/dispatch.py"), *argv[1:]],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    [entry] = d.queue_load(out)
    assert (entry["issue"], entry["phase"], entry["tier"], entry["branch"]) == (7, "plan", 1, "7-feature")
    assert '"B please, by name"' in entry["brief"] and f"Owner veto q={qid}" in entry["brief"]
    assert flags() == []  # queued: held no more
    # the rework session ended with the line open: the controller holds for the steward, who
    # returns it to a new rework session — stop first, then the same queue line
    d.queue_drop(out, issue=7, phase="plan")
    rec = {"branch": "7-feature", "phase": "plan", "issue": 7, "tier": 1, "worktree": str(wt), "start_head": vetoed}
    d._write_record(out, "7-feature", rec)
    monkeypatch.setattr(d, "_same_process", lambda _rec: False)
    def run(line):
        argv = shlex.split(line)
        assert argv[0] == "dispatch.py"
        return subprocess.run([sys.executable, str(out / "scripts/process/dispatch.py"), *argv[1:]],
                              cwd=out, capture_output=True, text=True)

    # review F1: a remote session gets no runnable stop — its record keeps a second session out
    d._write_record(out, "7-feature", {**rec, "remote": True})
    [flag] = flags()
    assert " && " not in flag["command"] and "stop" not in shlex.split(flag["command"])[:2]
    assert flag["because"].startswith("stop the session first, on its host")
    assert run(flag["command"]).returncode == 0
    assert d._record_path(out, "7-feature").is_file()  # the record stays: no local start
    d.queue_drop(out, issue=7, phase="plan")
    # a gone rework session that ended with the line open: stop, then queue — end to end
    d._write_record(out, "7-feature", rec)
    [flag] = flags()
    stop, _, queue = flag["command"].partition(" && ")
    assert stop == "dispatch.py stop 7-feature" and shlex.split(queue)[:3] == ["dispatch.py", "queue", "add"]
    assert run(stop).returncode == 0 and not d._record_path(out, "7-feature").exists()
    assert run(queue).returncode == 0
    [entry] = d.queue_load(out)
    assert entry["branch"] == "7-feature" and '"B please, by name"' in entry["brief"]
    d.queue_drop(out, issue=7, phase="plan")
    d._write_record(out, "7-feature", rec)
    # a session that started before the veto: the controller returns it — no advice, live or ended
    d._write_record(out, "7-feature", {**rec, "start_head": _git(wt, "rev-parse", "HEAD~1").stdout.strip()})
    assert flags() == []
    monkeypatch.setattr(d, "_same_process", lambda _rec: True)
    assert flags() == []


def test_owner_veto_held_advice_carries_every_veto_of_the_phase(render, tmp_path):
    """Review F2: two vetoes of one branch and phase give one advice whose brief carries both
    owners' words, as the controller's own return would."""
    import datetime as dt
    import shlex
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    d = oq._dispatch()
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    d._write_record(out, "7-feature", {"branch": "7-feature", "phase": "plan", "issue": 7})
    ids = []
    for block, words in ((_Q_BLOCK, b"by name"), (_Q_BLOCK.replace("Which list order", "Which colour"), b"blue")):
        assert oq.ask(wt, rel, block.encode(), now=now) == 0
        ids.append(_git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1])
        assert oq.veto(wt, ids[-1], words, now=now) == 0
    d._record_path(out, "7-feature").unlink()
    flags = [f for r in tower.vetoable(out, now) if r["id"] in ids for f in r["flags"]
             if f["kind"] == "owner-veto-held"]
    assert len(flags) == 1
    brief = shlex.split(flags[0]["command"])[-1]
    assert '"by name"' in brief and '"blue"' in brief and all(f"q={i}" in brief for i in ids)


def test_vetoable_held_when_an_execute_rework_reports_pushed(render, tmp_path, monkeypatch):
    """Review R3 A1: an `execute` rework session that reports `pushed` has ended, as the
    chain reads it — with no `refs/remotes/origin/<branch>` the veto is still held."""
    import datetime as dt
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    d = oq._dispatch()
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    rec = {"branch": "7-feature", "phase": "execute", "issue": 7, "worktree": str(wt), "state": "live"}
    d._write_record(out, "7-feature", rec)
    assert oq.ask(wt, rel, _Q_BLOCK.encode(), now=now) == 0
    qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    assert oq.veto(wt, qid, b"by name", now=now) == 0
    d._write_record(out, "7-feature", {**rec, "start_head": _git(wt, "rev-parse", "HEAD").stdout.strip()})
    monkeypatch.setattr(d, "_same_process", lambda _rec: True)

    def held(state):
        monkeypatch.setattr(d._report, "read_reports",
                            lambda *_a, **_kw: [{"worker": "7-feature", "state": state, "epoch": 1}])
        [row] = [r for r in tower.vetoable(out, now) if r["id"] == qid]
        return "owner-veto-held" in [f["kind"] for f in row["flags"]]

    assert not held("started")
    assert held("pushed")


def test_vetoable_follow_up_veto_reads_as_vetoed(render, tmp_path):
    """Review R1 A9: the follow-up branch's owner line is read with the question from the
    integration ref — a question carrying `"): option …` still reads as a veto."""
    import datetime as dt
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    tower = load_script(out / "scripts/process/tower.py")
    oq = load_script(out / "scripts/process/owner_questions.py")
    now = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
    wt = _worktree(out, "7-feature", {}, plan=_Q_PLAN)
    rel = ".process-work/plans/2026-09-20-7-feature.md"
    block = _Q_BLOCK.replace("Which list order does the overview use?", 'Keep "): option B (fast) — old?')
    assert oq.ask(wt, rel, block.encode(), now=now) == 0
    qid = _git(wt, "log", "-1", "--format=%s").stdout.strip().rsplit("=", 1)[1]
    _git(out, "merge", "-q", "--no-ff", "7-feature", "-m", "train merge")
    assert oq.veto(out, qid, b"no", now=now) == 0
    rows = [r for r in tower.vetoable(out, now) if r["id"] == qid and r["merged"]]
    assert [r["state"] for r in rows] == ["vetoed"]


@pytest.mark.parametrize("moved,sibling", [(False, False), (True, False), (False, True)])
def test_in_progress_drops_words_whose_tips_landed_from_real_writer(
        render, tmp_path, monkeypatch, moved, sibling):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    worker = _worktree(out, "7-work", {"work": "first"})
    monkeypatch.setenv("PROCESS_HOST", "worker-host")
    result = _report(worker, "pushed", "--force", "--issue", "7")
    assert result.returncode == 0, result.stderr
    [rec] = map(json.loads, _ledger(out).read_text().splitlines())
    assert rec["head"] == _git(worker, "rev-parse", "HEAD").stdout.strip()
    assert rec["own"] is True
    _published(out, "worker-host", rec)
    _ledger(out).unlink()
    monkeypatch.setenv("PROCESS_HOST", "steward-host")
    _git(out, "merge", "--no-ff", "7-work")
    if moved:
        _git(worker, "commit", "--allow-empty", "-m", "New work after boarding")
    if sibling:
        _published(out, "sibling-host", {**rec, "worker": "7-other", "host": "sibling-host", "own": False})
    tower = _load_tower(out)
    snapshot = tower.merge_snapshot(out, refreshed=False)
    seen = tower.in_progress(out, fetch=False, snapshot=snapshot, now=time.time())
    assert [entry["issue"] for entry in seen["in_progress"]] == ([7] if moved or sibling else [])
    assert [entry["worker"] for entry in seen["landed"]] == ([] if moved else ["7-work"])


@pytest.mark.parametrize("kind", ["active", "refs", "clear"])
def test_landed_keeps_open_even_with_closing_message(render, tmp_path, kind):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    worker = _worktree(out, "7-work", {"work": "change"},
                       "# Plan\n\nissue: #7\n" if kind == "active" else None)
    head = _git(worker, "rev-parse", "HEAD").stdout.strip()
    note = "Closes #7\n\nRefs #7" if kind == "refs" else "Closes #7"
    _git(out, "merge", "--no-ff", "-m", note, "7-work")
    tower = _load_tower(out)
    snapshot = tower.merge_snapshot(out, refreshed=False)
    assert isinstance(snapshot, tuple)
    _git(out, "commit", "--allow-empty", "-m", "Refs #7")
    landed = tower.landed(out, {"worker": "7-work", "issue": 7, "head": head, "own": True}, snapshot)
    if kind == "clear":
        assert landed.fact.endswith(snapshot[1][:10])
    else:
        assert landed is None


def test_merge_snapshot_requires_refresh_and_ignores_local_origin_main(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "remote", "add", "origin", str(tmp_path / "absent"))
    _git(out, "branch", "origin/main")
    tower = _load_tower(out)
    assert "refresh failed" in tower.merge_snapshot(out, refreshed=False)
    assert "no integration ref" in tower.merge_snapshot(out, refreshed=True)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "update-ref", "refs/remotes/origin/main", head)
    assert "origin advertisement unreadable" in tower.merge_snapshot(out, refreshed=True)


@pytest.mark.parametrize("event", ["label-moved", "origin-absent", "origin-absent-local-moved",
                                   "origin-unreadable"])
def test_merge_snapshot_uses_pinned_facts_and_names_unreadable_words(render, tmp_path, event):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    base = _git(out, "rev-parse", "main").stdout.strip()
    worker = _worktree(out, "7-work", {"work": "change"})
    assert _report(worker, "pushed", "--force", "--issue", "7").returncode == 0
    _git(out, "merge", "--no-ff", "7-work")
    bare = tmp_path / "bare"
    _git(out, "init", "--bare", str(bare))
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "origin", "main")
    _git(out, "push", "origin", "7-work")
    if event != "label-moved":
        _git(out, "push", "origin", "--delete", "7-work")
        if event == "origin-absent-local-moved":
            _git(worker, "commit", "--allow-empty", "-m", "Unmerged work after origin deletion")
        if event == "origin-unreadable":
            _git(out, "remote", "set-url", "origin", str(tmp_path / "offline.git"))
        _mandate(out, {"wip_per_track": 1})
        result = _tower(out, "--remote", "--json")
        assert result.returncode == 0, result.stderr
        table = json.loads(result.stdout)
        counted = [issue for row in table["wip"] for issue in row["in_progress"]]
        landed = [word["worker"] for row in table["wip"] for word in row.get("landed", [])]
        assert counted == ([] if event == "origin-absent" else [7])
        assert landed == (["7-work"] if event == "origin-absent" else [])
        if event == "origin-unreadable":
            assert any("git ls-remote" in note for note in table["wip_notes"])
        return
    tower = _load_tower(out)
    snapshot = tower.refresh_merge_snapshot(out)
    _git(out, "update-ref", "refs/remotes/origin/main", base)

    seen = tower.in_progress(out, fetch=False, snapshot=snapshot, now=time.time())
    assert seen["in_progress"] == []
    [landed] = seen["landed"]
    integrated = _git(out, "rev-parse", "main").stdout.strip()
    assert landed["fact"].endswith(integrated[:10])


def test_plain_tower_wip_has_no_merge_notes_without_a_snapshot(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _mandate(out, {"wip_per_track": 1})
    _published(out, "other-host", {"worker": "7-work", "state": "pushed",
                                  "epoch": int(time.time()), "issue": 7, "track": "product"})

    result = _tower(out)
    assert result.returncode == 0, result.stderr
    assert "product 1/1 (#7)" in result.stdout
    assert "landing not checked" not in result.stdout
    assert "host other-host as of" not in result.stdout


def test_report_head_capture_without_baseline_or_across_checkout_move(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "branch", "-m", "custom")
    tower = _load_tower(out)
    report = tower._report
    rec = report.write_report(out, "planned", issue=7, note="", worker="custom")
    assert rec["head"] == _git(out, "rev-parse", "HEAD").stdout.strip()
    assert "own" not in rec
    _git(out, "branch", "main")
    identity = report._checkout_identity

    def move_after_capture(root):
        captured = identity(root)
        if captured[1] == rec["head"]:
            _git(root, "commit", "--allow-empty", "-m", "Move HEAD")
        return captured

    monkeypatch.setattr(report, "_checkout_identity", move_after_capture)
    moved = report.write_report(out, "blocked", issue=7, note="Wait", worker="custom",
                                blocked_class="decision", question="0123456789")
    assert not {"head", "own", "question"} & moved.keys()


@pytest.mark.parametrize("args", [
    ("blocked", "--note", "Hold"),
    ("blocked", "--class", "wait", "--note", "\u2003"),
    ("planned", "--class", "wait"),
])
def test_report_blocked_class_refuses_incomplete_or_wrong_state(render, tmp_path, args):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    result = _report(out, *args, "--issue", "7")
    assert result.returncode == 2
    assert "report.py blocked --class" in result.stderr and "--issue 7" in result.stderr
    assert not _ledger(out).exists()


def test_report_blocked_class_pins_committed_owner_question(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    worker = _worktree(out, "7-work", {"work": "change"},
                       "# Plan\n\nissue: #7\n\n"
                       "- DECISION NEEDED 2026-12-10 owner: Which option? — q=0123456789\n")
    result = _report(worker, "blocked", "--class", "wait", "--note", "Which option?")
    assert result.returncode == 0, result.stderr
    [rec] = map(json.loads, _ledger(out).read_text().splitlines())
    assert (rec["blocked_class"], rec["class_given"], rec["question"]) == (
        "decision", "wait", "0123456789")
    report = _load_tower(out)._report
    [legacy] = report._parse('{"state":"blocked","worker":"7-work"}', "other", strict=True)
    assert report.blocked_class(legacy) == "unclassified"


@pytest.mark.parametrize("event", ["idle", "duplicate", "unread", "steward"])
def test_blocked_view_in_build_keeps_the_hold(render, tmp_path, monkeypatch, event):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _worktree(out, "7-work", {"work": "change"})
    now = int(time.time())
    rec = {"worker": "7-work", "host": "worker", "state": "blocked", "epoch": now - 60,
           "ts": "the blocked line timestamp", "note": "Wait", "blocked_class": "wait"}
    if event == "steward":
        rec.update(by="steward", epoch=now - 48 * 3600)
    if event == "duplicate":
        rec["epoch"] = now - 48 * 3600
    if event == "unread":
        rec.update(head="a" * 40, own=True)
    _put_reports(out, rec)
    if event in ("idle", "steward"):
        _published(out, "other", {**rec, "host": "other", "state": "idle", "epoch": now})
    tower = _load_tower(out)
    view = tower.build(out, sections=["findings", "holds"], slow=False)
    [hold] = view["holds"]
    assert hold["state"] == "blocked"
    stale = [f for f in view["findings"] if f["kind"] == "stale-blocked"]
    assert len(stale) == int(event in ("idle", "duplicate"))
    if stale:
        assert "the blocked line timestamp" in stale[0]["because"]
        assert "the steward decides" in stale[0]["because"]
        assert "report.py pushed" not in stale[0]["because"]
    if event == "idle":
        assert "idle" in stale[0]["because"]
    if event == "unread":
        assert hold["stale"]["unread"] and not hold["stale"]["superseded"]
    if event == "steward":
        assert hold["stale"]["firm"]


@pytest.mark.parametrize("event", ["shallow", "cap", "dangling"])
def test_merge_snapshot_or_landed_counts_unreadable_history(render, tmp_path, monkeypatch, event):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    worker = _worktree(out, "7-work", {"work": "change"})
    head = _git(worker, "rev-parse", "HEAD").stdout.strip()
    _git(out, "merge", "--no-ff", "7-work")
    tower = _load_tower(out)
    if event == "shallow":
        clone = tmp_path / "shallow"
        _git(out, "clone", "--depth=1", out.as_uri(), str(clone))
        assert "shallow or grafted" in tower.merge_snapshot(clone, refreshed=True)
        return
    if event == "cap":
        monkeypatch.setattr(tower, "MERGE_WALK_CAP", 1)
        _git(out, "commit", "--allow-empty", "-m", "Follow-up")
    else:
        _git(out, "symbolic-ref", "refs/remotes/origin/7-work", "refs/heads/missing")
    fact = tower.landed(out, {"worker": "7-work", "issue": 7, "head": head, "own": True},
                        tower.merge_snapshot(out, refreshed=False))
    assert isinstance(fact, str)
    assert ("walk over" if event == "cap" else "current tip") in fact


def test_in_progress_keeps_zero_commit_and_legacy_words(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-qb", "7-empty")
    result = _report(out, "planned", "--issue", "7", "--note", "Placed")
    assert result.returncode == 0, result.stderr
    [line] = map(json.loads, _ledger(out).read_text().splitlines())
    assert line["own"] is False
    now = time.time()
    _published(out, "legacy", {"worker": "8-old", "issue": 8, "epoch": int(now), "state": "pushed"})
    tower = _load_tower(out)
    got = tower.in_progress(out, fetch=False, now=now, snapshot=tower.merge_snapshot(out, refreshed=False))
    assert {row["issue"] for row in got["in_progress"]} == {7, 8}
    assert got["landed"] == []


def test_f_unmatched_skip_uses_the_named_harness(render, tmp_path):
    """F-R2-2: a row from one harness cannot certify a skip for another."""
    out = render(tmp_path / "pipeline", {"project_name": "pipeline", "modules": {"telemetry": False}})
    _repo(out)
    plan = out / ".process-work/plans/2026-09-20-pipeline.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Pipeline\n\nissue: #7\n\nskipped cross-model work=7: antigravity unavailable aaaa — CLI\n"
                    "skipped cross-model work=7-plan: codex unavailable aaaa — CLI\n"
                    "skipped cross-model work=7: antigravity unavailable bbbb — CLI\n")
    folder = out / ".git" / load_script(out / "scripts/process/dispatch.py").DISPATCH_DIR / "codex"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "unavailable.jsonl").write_text(json.dumps({"id": "aaaa", "harness": "antigravity"}) + "\n")
    result = _tower(out, "--json", "--section", "findings")
    assert result.returncode == 0, result.stderr
    findings = json.loads(result.stdout)["findings"]
    messages = [row["what"] for row in findings if "skip-unmatched" in row["kind"]]
    assert any("codex unavailable aaaa" in msg for msg in messages)
    assert any("antigravity unavailable bbbb" in msg for msg in messages)
    assert all("antigravity unavailable aaaa" not in msg for msg in messages)
