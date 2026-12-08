"""v2.117 plan B (#492, #473): the tower's data for "what is working right now,
what waits on whom" — plan cache, prompt resolver, worktree processes,
own-plan candidates, finding hooks and the split of slow sections."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from _helpers import init_repo


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def _load_tower(out: Path):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("tower_live_under_test", out / "scripts/process/tower.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def tower(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "live", "modules": {}})
    mod = _load_tower(out)
    mod._PLAN_FACTS.clear()
    mod._QUESTIONS.clear()
    mod._WORK_IDS.clear()
    mod._SOURCE_STATE.clear()
    return out, mod


PLAN = "# Plan\ntier: 2\nissue: #{n}\n\n## Decisions\n\nDECISION NEEDED 2026-12-01 worker: A or B?\n"


# --- #473: the plan cache ------------------------------------------------------------

def test_plan_facts_parse_once_per_content_and_equal_a_fresh_parse(tower, monkeypatch):
    """#473 AC-1: identical plan files in several worktrees are parsed once; the
    result equals the uncached one; an edit at the same path parses again."""
    out, t = tower
    roots = []
    for i in range(3):
        r = out.parent / f"copy{i}"
        for n in range(4):
            p = r / ".process-work/plans" / f"2026-12-01-p{n}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(PLAN.format(n=n + 1), encoding="utf-8")
        roots.append(r)
    calls = []
    real = t._review.plan_tier
    monkeypatch.setattr(t._review, "plan_tier", lambda text: calls.append(1) or real(text))
    first = [t.plans(r) for r in roots]
    assert len(calls) == 4  # four unique contents, three copies each
    t._PLAN_FACTS.clear()
    calls.clear()
    fresh = t.plans(roots[0])
    assert fresh == first[0] and first[0] == first[1] == first[2]
    (roots[1] / ".process-work/plans/2026-12-01-p0.md").write_text(PLAN.format(n=9), encoding="utf-8")
    calls.clear()
    edited = t.plans(roots[1])
    assert len(calls) == 1 and edited[0]["issue"] == "#9"


def test_question_belongs_to_the_branch_that_changed_the_plan(tower):
    """R2 #8 and code review R2 N1: an inherited copy (the same text as main's)
    asks nothing for its branch; a branch that changed the plan asks on its own
    row, and main keeps its own copy's question."""
    out, t = tower
    wts = []
    for name, extra in (("main", ""), ("feat/7-x", "DECISION NEEDED 2026-12-02 worker: C or D?\n"),
                        ("feat/10-other", "")):
        r = out if name == "main" else out.parent / name.replace("/", "-")
        p = r / ".process-work/plans/2026-12-01-q.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(PLAN.format(n=7) + extra, encoding="utf-8")
        wts.append({"path": str(r), "branch": name})
    qs = t.questions(out, wts)
    assert sorted((q["branch"], q["question"]) for q in qs) == [
        ("feat/7-x", "A or B?"), ("feat/7-x", "C or D?"), ("main", "A or B?")]
    assert all(q["plan"] == ".process-work/plans/2026-12-01-q.md" for q in qs)


def test_codex_work_ids_cache_keys_on_stem_and_full_text(tower, monkeypatch):
    out, t = tower
    calls = []
    real = t._review._plan_work_ids
    monkeypatch.setattr(t._review, "_plan_work_ids",
                        lambda stem, text, **k: calls.append(stem) or real(stem, text, **k))
    big = "issue: #5\n" + "x" * (300 * 1024) + "\nissue: #6\n"
    assert t._work_ids("2026-12-01-a", big) == t._work_ids("2026-12-01-a", big)
    assert t._work_ids("2026-12-01-b", big) == {str(w) for w in real("2026-12-01-b", big, include_dedated=True)}
    assert calls == ["2026-12-01-a", "2026-12-01-b"]  # one parse per (stem, full text)
    assert {"5", "6"} <= t._work_ids("2026-12-01-a", big)  # the full text, not a 256 KiB cap


# --- C hook: the prompt resolver --------------------------------------------------------

NOW = 1_764_590_000


def _rec(**kw):
    return {"branch": "7-w", "alive": True, "state": "live", "started": NOW - 600, **kw}


def test_prompt_resolver_rules(tower):
    """R2 #3, R1 A2: one resolver for the record field and the screen fallback."""
    out, t = tower
    pp = {"target": "git -C /w status", "text": "Requesting permission for: git -C /w status",
          "since": NOW - 300}
    d = types.SimpleNamespace(grant_target=lambda lines: "read_file(/w/x)" if lines else None)
    # the field
    got = t._prompt_of(d, _rec(pending_prompt=pp), None, [], None, None, now=NOW)
    assert got == {"text": pp["text"], "target": pp["target"], "since": pp["since"], "source": "field"}
    # a dead, a remote, an older run's field: none (R1 A2)
    assert t._prompt_of(d, _rec(pending_prompt=pp, alive=False, state="gone"), None, [], None, None, now=NOW) is None
    assert t._prompt_of(d, _rec(pending_prompt=pp, remote=True), None, [], None, None, now=NOW) is None
    assert t._prompt_of(d, _rec(pending_prompt={**pp, "since": NOW - 900}), None, [], None, None, now=NOW) is None
    # a current-run `failed` newer than the prompt wins (both sources)
    assert t._prompt_of(d, _rec(pending_prompt=pp), None, [], None, NOW - 10, now=NOW) is None
    # a malformed field is ignored, the screen still speaks
    got = t._prompt_of(d, _rec(pending_prompt={"target": 3}), "Allow?", ["Allow?"], 4, None, now=NOW)
    assert got == {"text": "Allow?", "target": "read_file(/w/x)", "since": NOW - 240, "source": "screen"}
    # the screen fallback: dialog and target from the same tail, since = now - quiet
    assert t._prompt_of(d, _rec(), "Allow?", ["Allow?"], 2, NOW - 30, now=NOW) is None
    no_hook = types.SimpleNamespace()
    assert t._prompt_of(no_hook, _rec(), "Allow?", ["Allow?"], 2, None, now=NOW)["target"] is None
    assert t._prompt_of(d, _rec(), None, [], 2, None, now=NOW) is None


def test_sessions_project_the_current_run(tower, monkeypatch):
    """R2 #7: started, outcome, the current run's report and its time; the field
    prompt counts its minutes from `since`."""
    out, t = tower
    import dispatch as d
    now = int(time.time())
    rec = {"branch": "7-w", "phase": "execute", "issue": 7, "alive": True, "state": "live",
           "started": now - 600, "pid": 1, "runner": "detached", "outcome": None,
           "pending_prompt": {"target": "t", "text": "Allow?", "since": now - 300}}
    monkeypatch.setattr(d, "records", lambda _r: [dict(rec)])
    monkeypatch.setattr(d, "last_output", lambda _rec, lines=1: ("x", 0))
    monkeypatch.setattr(d, "phase_over", lambda *a, **k: False)
    monkeypatch.setattr(t._report, "read_reports", lambda _r: [
        {"worker": "7-w", "state": "blocked", "epoch": now - 9000},
        {"worker": "7-w", "state": "planned", "epoch": now - 100}])
    s, = t.sessions(out)
    assert s["started"] == now - 600 and s["report_state"] == "planned" and s["report_epoch"] == now - 100
    assert (s["prompt"], s["prompt_target"], s["prompt_since"]) == ("Allow?", "t", now - 300)
    assert s["prompt_minutes"] == 5 and "outcome" in s
    kinds = [f for f in t.findings({**_empty(), "sessions": [s]}, 60, 3) if f["kind"] == "permission-prompt"]
    assert kinds and kinds[0]["branch"] == "7-w"


def _empty():
    return {"questions": [], "overlaps": [], "plans": [], "gates": [], "worktrees": [], "elsewhere": [],
            "reports": [], "sessions": [], "holds": []}


def test_prompt_lines_cover_a_wrapped_agy_dialog(tower):
    _out, t = tower
    assert t.PROMPT_LINES == 30


def test_prompt_sessions_announce_a_field_prompt_of_a_detached_run(tower, monkeypatch):
    out, t = tower
    import dispatch as d
    now = int(time.time())
    base = {"branch": "7-w", "phase": "execute", "alive": True, "state": "live", "started": now - 900,
            "pid": 1, "runner": "detached"}
    monkeypatch.setattr(d, "last_output", lambda _rec, lines=1: ("x", 0))
    monkeypatch.setattr(d, "phase_over", lambda *a, **k: False)
    monkeypatch.setattr(t._report, "read_reports", lambda _r: [])
    fresh = {**base, "pending_prompt": {"target": "t", "text": "Allow?", "since": now - 60}}
    old = {**base, "pending_prompt": {"target": "t", "text": "Allow?", "since": now - 600}}
    monkeypatch.setattr(d, "records", lambda _r: [dict(fresh)])
    assert t.prompt_sessions(out, 3) == []
    monkeypatch.setattr(d, "records", lambda _r: [dict(old)])
    got, = t.prompt_sessions(out, 3)
    assert got["line"] == "Allow?" and got["minutes_quiet"] == 10
    monkeypatch.setattr(d, "records", lambda _r: [{**old, "alive": False, "state": "gone"}])
    assert t.prompt_sessions(out, 3) == []


# --- #492: own plans of a branch, byte-aware status ----------------------------------------

def _wt(out: Path, branch: str) -> Path:
    init_repo(out) if not (out / ".git").exists() else None
    wt = out.parent / ("wt-" + branch.replace("/", "-"))
    _git(out, "worktree", "add", "-q", "-b", branch, str(wt), "main")
    return wt


def _commit(wt: Path, msg: str = "x") -> None:
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", msg)


def test_plans_changed_reads_committed_dirty_renamed_and_non_ascii(tower):
    out, t = tower
    init_repo(out)
    old = out / ".process-work/plans/2026-11-01-old.md"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("issue: #1\n", encoding="utf-8")
    _commit(out, "old plan")
    wt = _wt(out, "plan/v2.117-x")
    (wt / ".process-work/plans/2026-12-01-own.md").write_text("issue: #2\n", encoding="utf-8")
    _commit(wt, "own plan")
    (wt / ".process-work/plans/2026-12-01-ümlaut.md").write_text("tier: 1\n", encoding="utf-8")
    (wt / "specs/x").mkdir(parents=True)
    (wt / "specs/x/plan.md").write_text("tier: 2\n", encoding="utf-8")
    (wt / "notes.md").write_text("not a plan\n", encoding="utf-8")
    ref = t.integration_ref(out) or "main"
    d = t.describe_worktree({"path": str(wt), "branch": "plan/v2.117-x"}, ref)
    assert d["plans_changed"] == [".process-work/plans/2026-12-01-own.md",
                                  ".process-work/plans/2026-12-01-ümlaut.md", "specs/x/plan.md"]
    assert d["dirty"] == 3  # one per status entry
    # a rename out of a plan path attributes nothing; a rename into one does
    _commit(wt, "all")
    _git(wt, "mv", ".process-work/plans/2026-11-01-old.md", "old-moved.md")
    _git(wt, "mv", "notes.md", ".process-work/plans/2026-12-01-moved-in.md")
    d = t.describe_worktree({"path": str(wt), "branch": "plan/v2.117-x"}, ref)
    assert ".process-work/plans/2026-11-01-old.md" not in d["plans_changed"]
    assert ".process-work/plans/2026-12-01-moved-in.md" in d["plans_changed"]
    assert d["dirty"] == 2  # a rename entry counts once


def test_plans_changed_empty_when_the_committed_range_is_unknown(tower, monkeypatch):
    out, t = tower
    init_repo(out)
    wt = _wt(out, "feat/x")
    (wt / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (wt / ".process-work/plans/2026-12-01-a.md").write_text("tier: 1\n", encoding="utf-8")

    def boom(*a, **k):
        raise t._review.GitReadError("ambiguous")
    monkeypatch.setattr(t._review, "paths_in_flight", boom)
    d = t.describe_worktree({"path": str(wt), "branch": "feat/x"}, "main")
    assert d["in_flight_unknown"] is True and d["plans_changed"] == []


# --- #492 item 4: worktree processes ------------------------------------------------------

def _proc(root: Path, pid: int, ppid: int, comm: str, cwd: Path, *, unit: str = "", start: int = 100) -> None:
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "comm").write_text(comm + "\n")
    (d / "stat").write_text(f"{pid} ({comm}) S {ppid} " + " ".join(["0"] * 17) + f" {start} 0 0\n")
    (d / "cgroup").write_text(f"0::/system.slice/{unit}\n" if unit else "0::/user.slice/user-1000.slice/session-3.scope\n")
    (d / "cmdline").write_bytes(b"secret-token\0--flag\0")
    os.symlink(str(cwd), d / "cwd")


def test_worktree_processes_label_busy_nested_and_exclusions(tower, tmp_path):
    _out, t = tower
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "stat").write_text("cpu 0\nbtime 1700000000\n")
    a, nested, b = tmp_path / "a", tmp_path / "a" / "inner", tmp_path / "b"
    for p in (a, nested, b):
        p.mkdir(parents=True, exist_ok=True)
    _proc(proc, 10, 1, "claude", a / "src")
    _proc(proc, 11, 1, "bash", a)
    _proc(proc, 12, 1, "python3", nested, unit="kenni-3068-pilot-auth.service")
    _proc(proc, 20, 1, "tower_ui", b)          # self
    _proc(proc, 21, 20, "git", b)              # the tower's own child
    _proc(proc, 22, 1, "tmux: server", b)
    got = t.worktree_processes([{"path": str(a)}, {"path": str(nested)}, {"path": str(b)}],
                               proc=proc, self_pid=20)
    by = {k: [(p["label"], p["busy"]) for p in v] for k, v in got.items()}
    assert by[str(a)] == [("claude", True), ("bash", False)]
    assert by[str(nested)] == [("kenni-3068-pilot-auth.service", True)]
    assert str(b) not in by or by[str(b)] == [("tmux: server", False)]
    assert "secret-token" not in json.dumps(got)
    assert got[str(a)][0]["started"] == 1700000000 + 100 // os.sysconf("SC_CLK_TCK")
    # no readable /proc: today's behaviour
    assert t.worktree_processes([{"path": str(a)}], proc=tmp_path / "nope") == {}


def test_stale_worker_names_busy_processes_and_keeps_its_severity(tower):
    """R1 A1: a busy process does not narrow `stale-worker` (stays medium)."""
    _out, t = tower
    table = {**_empty(), "worktrees": [{"branch": "fix/3170-x", "ahead": 2, "minutes_since_commit": 180,
                                        "processes": [{"label": "claude", "busy": True},
                                                      {"label": "bash", "busy": False}]}]}
    f, = [x for x in t.findings(table, 60) if x["kind"] == "stale-worker"]
    assert f["severity"] == "medium" and f["branch"] == "fix/3170-x" and "busy: claude" in f["what"]


def test_branch_findings_carry_the_branch_field(tower):
    _out, t = tower
    table = {**_empty(),
             "reports": [{"worker": "a/1", "state": "failed", "minutes_ago": 3},
                         {"worker": "b/2", "state": "blocked", "minutes_ago": 90}],
             "holds": [{"worker": "c/3", "minutes_ago": 5}],
             "sessions": [{"branch": "d/4", "state": "gone", "phase": "execute", "alive": False}],
             "questions": [{"who": "w", "plan": "p.md", "branch": "e/5", "question": "q?"}]}
    got = {f["kind"]: f.get("branch") for f in t.findings(table, 60)}
    assert got == {"failed": "a/1", "blocked": "b/2", "train-hold": "c/3", "dead-worker": "d/4",
                   "question": "e/5"}


# --- A hook: FINDING_SOURCES --------------------------------------------------------------

def _source(monkeypatch, t, name: str, fn) -> None:
    mod = types.ModuleType(name)
    mod.go = fn
    monkeypatch.setitem(sys.modules, name, mod)


def test_source_findings_contain_errors_and_reuse_results(tower, monkeypatch):
    out, t = tower
    calls = []
    good = {"kind": "leftover-tmp", "severity": "high", "what": "/dev/shm/x 5 GB", "because": "b",
            "paths": ["/dev/shm/x"], "ram": True}
    _source(monkeypatch, t, "src_good", lambda root: calls.append(1) or [good])
    _source(monkeypatch, t, "src_raise", lambda root: 1 / 0)
    _source(monkeypatch, t, "src_junk", lambda root: [{"kind": "x"}])
    monkeypatch.setattr(t, "FINDING_SOURCES", (("src_good", "go", 300, 1.0), ("src_raise", "go", 300, 1.0),
                                               ("src_junk", "go", 300, 1.0), ("src_absent", "go", 300, 1.0)))
    got = t.source_findings(out)
    assert got[0] == {**good, "source": "src_good", "age_seconds": 0}
    errs = [f for f in got if f["kind"] == "local-findings-error"]
    assert [e["what"] for e in errs] == ["src_raise", "src_junk", "src_absent"]
    assert all(e["severity"] == "low" for e in errs)
    t.source_findings(out)
    assert len(calls) == 1  # reused within its ttl


def test_a_source_still_running_is_an_error_on_every_build(tower, monkeypatch):
    """R1 A4: a hung source is never skipped silently."""
    out, t = tower
    gate = threading.Event()
    _source(monkeypatch, t, "src_slow", lambda root: gate.wait(5) and [])
    monkeypatch.setattr(t, "FINDING_SOURCES", (("src_slow", "go", 0, 0.2),))
    try:
        first = t.source_findings(out)
        second = t.source_findings(out)
    finally:
        gate.set()
    assert first[0]["kind"] == second[0]["kind"] == "local-findings-error"
    assert "timed out" in first[0]["because"]
    assert "still running since" in second[0]["because"] and "1 build(s) skipped" in second[0]["because"]


def test_slow_sections_stay_out_of_the_core_build(tower, monkeypatch):
    """The core build leaves findings, lane status and risks to the slow refresh."""
    out, t = tower
    init_repo(out)
    hit = []
    monkeypatch.setattr(t, "local_findings", lambda root: hit.append("local") or [])
    monkeypatch.setattr(t, "codex_findings", lambda root, wts: hit.append("codex") or [])
    monkeypatch.setattr(t, "source_findings", lambda root: hit.append("sources") or [])
    monkeypatch.setattr(t, "lanes", lambda root: hit.append("lanes") or [])
    risks = {"open": 0, "error": None}
    monkeypatch.setattr(t, "_risk_field", lambda root: hit.append("risks") or risks)
    table = t.build(out, slow=False)
    assert hit == [] and "findings" in table and not {"lanes", "risks"} & table.keys()
    assert t.build(out)["risks"] == risks
    assert sorted(hit) == ["codex", "lanes", "local", "risks", "sources"]
    slow = t.slow_sections(out, table)
    assert slow == {"lanes": [], "findings": [], "risks": risks}


def test_remote_plans_are_read_once_per_blob(tower, monkeypatch):
    """#473: other hosts' plans come through one `cat-file --batch`; a blob two
    refs share is read once; each branch that changed the plan keeps its
    question, a branch that did not asks nothing (code review R2 N1, R3 N1)."""
    out, t = tower
    init_repo(out)
    p = out / ".process-work/plans/2026-12-01-r.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(PLAN.format(n=4), encoding="utf-8")
    _commit(out, "plan")
    fork = _git(out, "rev-parse", "HEAD").strip()
    p.write_text(PLAN.format(n=4) + "DECISION NEEDED 2026-12-02 worker: C or D?\n", encoding="utf-8")
    _commit(out, "the branch's own question")
    for b in ("a", "b"):
        _git(out, "update-ref", f"refs/remotes/origin/{b}", "HEAD")
    _git(out, "reset", "-q", "--hard", fork)
    p.write_text(PLAN.format(n=4).replace("DECISION NEEDED", "DECISION"), encoding="utf-8")
    _commit(out, "main answered")
    batches = []
    real = t.subprocess.run
    monkeypatch.setattr(t.subprocess, "run", lambda argv, **k: (
        batches.append(k.get("input")) if argv[:2] == ["git", "cat-file"] else None) or real(argv, **k))
    qs = t.questions(out, [], [{"branch": "a"}, {"branch": "b"}])
    assert sorted((q["branch"], q["question"]) for q in qs) == [
        ("a", "A or B?"), ("a", "C or D?"), ("b", "A or B?"), ("b", "C or D?")] and all(q["remote"] for q in qs)
    assert len(batches) == 1 and batches[0].count(b"\n") == 3  # main's HEAD, the fork point, the shared blob
    t.questions(out, [], [{"branch": "a"}])
    assert len(batches) == 1  # cached by oid
    _git(out, "update-ref", "refs/remotes/origin/c", "HEAD")
    _git(out, "update-ref", "refs/remotes/origin/d", fork)
    # main's text, and the old text of a branch forked before main answered: inherited
    assert t.questions(out, [], [{"branch": "c"}, {"branch": "d"}]) == []


def test_a_branch_forked_before_main_answered_asks_nothing(tower):
    """Code review R3 N1: main answered after the fork; the worktree still
    carries the old open line, unchanged since its fork point — inherited, as
    is a plan origin/main gained that HEAD has not pulled yet."""
    out, t = tower
    init_repo(out)
    p = out / ".process-work/plans/2026-12-01-r.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(PLAN.format(n=4), encoding="utf-8")
    _commit(out, "plan")
    _git(out, "branch", "feat/4-x")
    wt = out.parent / "wt-4"
    _git(out, "worktree", "add", "-q", str(wt), "feat/4-x")
    p.write_text(PLAN.format(n=4).replace("DECISION NEEDED", "DECISION"), encoding="utf-8")
    _commit(out, "main answered")
    wts = [{"path": str(out), "branch": "main"}, {"path": str(wt), "branch": "feat/4-x"}]
    assert t.questions(out, wts) == []
    (wt / ".process-work/plans/2026-12-01-r.md").write_text(
        PLAN.format(n=4) + "more\n", encoding="utf-8")  # the branch changed it: its own question again
    assert [q["branch"] for q in t.questions(out, wts)] == ["feat/4-x"]
    # origin/main gained a plan local main has not pulled; a worktree forked from it
    q = out / ".process-work/plans/2026-12-02-o.md"
    q.write_text(PLAN.format(n=5), encoding="utf-8")
    _commit(out, "upstream plan")
    _git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(out, "branch", "feat/5-y")
    _git(out, "reset", "-q", "--hard", "HEAD~1")
    wt5 = out.parent / "wt-5"
    _git(out, "worktree", "add", "-q", str(wt5), "feat/5-y")
    got = t.questions(out, wts + [{"path": str(wt5), "branch": "feat/5-y"}])
    assert [q["branch"] for q in got] == ["feat/4-x"]


# --- code review round 1 -----------------------------------------------------------------

def test_a_stale_or_future_field_leaves_the_screen_to_decide(tower):
    """Code review R1, refute A1/A2 and Neon 7: a field from a replaced run, from
    the future (milliseconds, a clock ahead) or with empty text is treated as
    absent — a real dialog on the screen still counts, and nothing is negative."""
    _out, t = tower
    d = types.SimpleNamespace(grant_target=lambda lines: "x" * 900)
    base = {"target": "git status", "text": "Requesting permission", "since": NOW - 300}
    for field in ({**base, "since": NOW - 900}, {**base, "since": NOW * 1000}, {**base, "since": NOW + 3600},
                  {**base, "text": "  "}):
        got = t._prompt_of(d, _rec(pending_prompt=field), "Allow?", ["Allow?"], 4, None, now=NOW)
        assert got == {"text": "Allow?", "target": "x" * 400, "since": NOW - 240, "source": "screen"}, field
        assert t._prompt_of(d, _rec(pending_prompt=field), None, [], 4, None, now=NOW) is None
    # code review R2 N3: inside the clock slack it is now; a record without a start and since 0 is no field
    got = t._prompt_of(d, _rec(pending_prompt={**base, "since": NOW + 60}), None, [], 4, None, now=NOW)
    assert got["since"] == NOW and got["source"] == "field"
    assert t._prompt_of(d, _rec(started=0, pending_prompt={**base, "since": 0}), None, [], 4, None, now=NOW) is None


def test_plans_changed_on_dirty_main_and_a_branch_before_its_first_commit(tower):
    """Code review R1 #1: no committed range is not an unknown one."""
    out, t = tower
    init_repo(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-12-01-steward.md").write_text("issue: #5\n", encoding="utf-8")
    d = t.describe_worktree({"path": str(out), "branch": "main"}, "main")
    assert d["plans_changed"] == [".process-work/plans/2026-12-01-steward.md"]
    wt = _wt(out, "plan/new")
    (wt / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (wt / ".process-work/plans/2026-12-01-new.md").write_text("tier: 1\n", encoding="utf-8")
    d = t.describe_worktree({"path": str(wt), "branch": "plan/new"}, "main")
    assert d.get("ahead") == 0 and d["plans_changed"] == [".process-work/plans/2026-12-01-new.md"]


def _source_file(tmp_path: Path, monkeypatch, name: str, body: str) -> None:
    d = tmp_path / "srcmods"
    d.mkdir(exist_ok=True)
    (d / f"{name}.py").write_text(body, encoding="utf-8")
    monkeypatch.syspath_prepend(str(d))
    monkeypatch.delitem(sys.modules, name, raising=False)


def test_a_source_that_breaks_or_hangs_on_import_is_contained(tower, monkeypatch, tmp_path):
    """Code review R1, refute A3: the import runs under the same timeout."""
    out, t = tower
    _source_file(tmp_path, monkeypatch, "src_syntax_r1", "def go(root:\n")
    _source_file(tmp_path, monkeypatch, "src_name_r1", "undefined_name\n")
    _source_file(tmp_path, monkeypatch, "src_hang_r1", "import time\ntime.sleep(3)\ndef go(root):\n    return []\n")
    monkeypatch.setattr(t, "FINDING_SOURCES", (("src_syntax_r1", "go", 0, 1.0), ("src_name_r1", "go", 0, 1.0),
                                               ("src_hang_r1", "go", 0, 0.3)))
    got = t.source_findings(out)
    assert [(f["kind"], f["what"]) for f in got] == [("local-findings-error", "src_syntax_r1"),
                                                      ("local-findings-error", "src_name_r1"),
                                                      ("local-findings-error", "src_hang_r1")]
    assert "SyntaxError" in got[0]["because"] and "NameError" in got[1]["because"]
    assert "timed out" in got[2]["because"]


def test_source_state_is_per_root_and_a_bool_age_is_no_age(tower, monkeypatch, tmp_path):
    """Code review R1 #2: one source state per (root, module, function)."""
    out, t = tower
    gate = threading.Event()
    seen = []
    _source(monkeypatch, t, "src_roots_r1",
            lambda root: (seen.append(root), gate.wait(5) if root == out else None,
                          [{"kind": "k", "severity": "low", "what": "w", "because": "b", "age_seconds": True}])[2])
    monkeypatch.setattr(t, "FINDING_SOURCES", (("src_roots_r1", "go", 300, 0.2),))
    try:
        assert "timed out" in t.source_findings(out)[0]["because"]
        other = t.source_findings(tmp_path)  # another root is not "still running"
    finally:
        gate.set()
    assert other[0]["kind"] == "k" and other[0]["age_seconds"] == 0


def test_a_vanished_process_is_no_phantom_busy_one(tower, tmp_path):
    """Code review R1 #10."""
    _out, t = tower
    proc, wt = tmp_path / "proc", tmp_path / "wt"
    wt.mkdir()
    proc.mkdir()
    (proc / "stat").write_text("btime 1000\n")
    _proc(proc, 50, 2, "gone", wt)
    _proc(proc, 51, 2, "pytest", wt)
    (proc / "50" / "comm").unlink()
    got = t.worktree_processes([{"path": str(wt)}], proc=proc, self_pid=1)
    assert [p["label"] for p in got[str(wt)]] == ["pytest"]


def test_stale_sessions_still_wake_with_a_busy_process(tower, monkeypatch):
    """(guard) #220: a live dispatched worker with a busy process in its worktree
    and no commit for stale_minutes is still announced by --wait --states stale."""
    out, t = tower
    init_repo(out)
    import dispatch as real  # noqa: PLC0415 — the rendered sibling tower imports
    rec = {"branch": "feat/busy", "alive": True, "state": "live", "started": int(time.time()) - 7200,
           "worktree": str(out), "phase": "execute"}
    monkeypatch.setattr(real, "records", lambda root: [rec])
    monkeypatch.setattr(real, "session_report", lambda r, reps: None)
    monkeypatch.setattr(real, "phase_over", lambda *a, **k: None)
    monkeypatch.setattr(real, "last_output", lambda r, *a: ("working…", 1))
    monkeypatch.setattr(t, "worktree_processes", lambda wts, **k: {str(out): [
        {"label": "claude", "unit": None, "busy": True, "pid": 9, "started": 1}]})
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00")
    _git(out, "commit", "-q", "--amend", "--no-edit", "--date=2020-01-01T00:00:00")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    got = t.stale_sessions(out, 60)
    assert [g["worker"] for g in got] == ["feat/busy"]


def test_remote_blobs_are_bounded_like_local_plans(tower, monkeypatch):
    """Code review R1 #11: a remote plan blob is read to MAX_PLAN_BYTES, and a
    batch larger than the cache still returns every text it read."""
    out, t = tower
    init_repo(out)
    t._BLOBS.clear()
    big = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=out, input=b"y" * (600 * 1024),
                         capture_output=True, check=True).stdout.decode().strip()
    small = [subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=out, input=f"p{i}".encode(),
                            capture_output=True, check=True).stdout.decode().strip() for i in range(3)]
    monkeypatch.setattr(t, "CACHE_ENTRIES", 2)
    got = t._read_blobs(out, [big, *small])
    assert len(got[big]) == t.MAX_PLAN_BYTES
    assert [got[o] for o in small] == ["p0", "p1", "p2"]


def test_shipped_sources_are_plan_a_producers_and_load(tower):
    """v2.117 merge (A→B): the registry ships A's two producers, and each loads
    and answers on a fresh project without a `local-findings-error`."""
    out, t = tower
    assert ("tmp_scan", "findings", 0, 10.0) in t.FINDING_SOURCES
    assert ("flakes", "flaky_findings", 300, 2.0) in t.FINDING_SOURCES
    got = t.source_findings(out)
    assert not [f for f in got if f["kind"] == "local-findings-error"], got


def test_tower_shows_lane_cleanup(tower):
    """v2.118 #497: the lane's clean-up ledger is a finding source; a cleared ledger
    clears the finding at the next build (ttl 0)."""
    out, t = tower
    assert ("lane", "cleanup_findings", 0, 2.0) in t.FINDING_SOURCES
    subprocess.run(["git", "init", "-q", str(out)], check=True)
    ledger = out / ".git/process-lanes/remote/vm.cleanup.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({"host": "h", "remote_root": "/r", "owed": ["a"], "leftovers": [],
                                  "leftovers_alive": [{"pid": 7}]}))
    every = t.source_findings(out)
    got = [f for f in every if f["kind"] == "lane-cleanup"]
    # integration review (neon 5): the LAN page shows `what`, never `because`
    assert [(f["severity"], f["what"]) for f in got] == [
        ("high", "lane vm on h: 1 leftover process(es) still alive after a later run's kill")], every
    assert got[0]["because"] == "see `scripts/process/lane.py doctor --lane vm`", got
    assert not [f for f in t.source_findings(out) if f["kind"] == "local-findings-error"]
    ledger.unlink()
    assert not [f for f in t.source_findings(out) if f["kind"] == "lane-cleanup"]


def test_a_tidied_leftover_leaves_the_tower_at_once(tower, monkeypatch):
    """Neon 4: after `tidy --tmp --yes` (it calls `tmp_scan.forget_cache`) the tower
    shows the removed leftover no longer — tidy is another process, so the tower keeps
    no cache of its own over tmp_scan's shared one. Neon 5: the timeout covers the
    walk's budget."""
    from types import SimpleNamespace
    out, t = tower
    ts = importlib.import_module("tmp_scan")
    left = [SimpleNamespace(ram=False, bytes=1 << 20, path="/tmp/left-1")]
    monkeypatch.setattr(ts, "scan", lambda root, host=None: {"candidates": list(left), "temp": "/tmp",
                                                             "temp_ram": False, "ram_checkouts": []})
    ts.forget_cache(out)
    assert any(f["kind"] == "leftover-tmp" for f in t.source_findings(out))
    left.clear()
    ts.forget_cache(out)  # what tidy --tmp --yes does after a removal, in its own process
    assert not any(f["kind"] == "leftover-tmp" for f in t.source_findings(out))
    (row,) = [r for r in t.FINDING_SOURCES if r[0] == "tmp_scan"]
    assert row[3] >= 2 * ts.BUDGET_S
