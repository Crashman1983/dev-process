"""Continue (#558, `autopilot.continue`): the execute after a cleared plan review resumes the
plan author's own session.

Real records, the real queue and chain, real `start` with fake CLIs on PATH (the launch seam's
`lab` and `Spy`: every spawn primitive is observed, the worker is a stand-in). HOME is the test's
own, so the claude transcript a resume needs is a fixture file, never the host's."""
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from test_dispatch_launch_seam import Spy, _local_policy, _record, _start, lab as lab  # noqa: F401

BRANCH = "7-seam"
PLAN = ".process-work/plans/2026-12-19-seam.md"
SPEC_PLAN, SPEC_TASKS = "specs/007-seam/plan.md", "specs/007-seam/tasks.md"
ARMED = {"autopilot": {"repair": True, "continue": True}}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _commit(wt: Path, rel: str, text: str, msg: str, *, append: bool = False, push: bool = True) -> str:
    path = wt / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((path.read_text() if append and path.exists() else "") + text)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", msg)
    if push:
        _git(wt, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    return _git(wt, "rev-parse", "HEAD")


def _plan_pass(wt: Path, model: str, tier: int = 3, work: str = "2026-12-19-seam-plan") -> str:
    base = _git(wt, "merge-base", "origin/main", "HEAD")
    head = _git(wt, "rev-parse", "HEAD")
    line = (f"REVIEW work={work} tier={tier} reviewer=fresh model={model} "
            f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    return _commit(wt, ".process-work/journal/2026-12-19-seam.md", line, "attest the plan", append=True)


def has_continue(d) -> None:
    """At the base there is no continue: an assertion, not an AttributeError further down."""
    assert callable(getattr(d, "continue_carry", None)), "this dispatcher has no continue (#558)"


def _ledger(d, out: Path) -> list[dict]:
    return d.continue_rows(out)


def _session_word(argv: list[str]) -> int:
    return next(i for i, a in enumerate(argv) if Path(a).name == "claude")


def _transcript(d, wt: Path, session: str) -> Path:
    slug = d.worktree_slug(os.path.realpath(str(wt)))
    path = Path(os.environ["HOME"]) / ".claude/projects" / slug / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cwd": str(wt), "sessionId": session}) + "\n")
    return path


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


class Flow:
    """One issue through plan → plan review → execute, armed, on the real chain and drain."""

    def __init__(self, lab, capsys, monkeypatch, *, tier: int = 3):
        self.out, self.d, self.codex, self.spy, _norm = lab(branch=BRANCH)
        self.capsys, self.mp, self.tier = capsys, monkeypatch, tier
        has_continue(self.d)
        _local_policy(self.out, ARMED)
        self.mp.setattr(self.d, "plan_gates", lambda *_a, **_k: None)
        self.mp.setattr(self.d, "route_review", lambda *_a, **_k: None)  # the base (claude) reviews

    def start(self, **kw) -> dict:
        return _start(self.d, self.spy, self.capsys, root=self.out, issue=7, branch=BRANCH, **kw)

    def rec(self) -> dict:
        return _record(self.d, self.out, BRANCH)

    def wt(self) -> Path:
        return Path(self.d._worktrees(self.out)[BRANCH])

    def report(self, state: str) -> None:
        time.sleep(1.1)  # a report counts for the session that started before it
        self.d._report.write_report(self.out, state, issue=7, note="", worker=BRANCH)

    def tick(self) -> int:
        """One chain run with the drain held: what the chain queued stays to be read."""
        real = self.d.drain
        self.mp.setattr(self.d, "drain", lambda *_a, **_k: 0)
        try:
            return self.d.chain(self.out)
        finally:
            self.mp.setattr(self.d, "drain", real)

    def queued(self) -> list[dict]:
        return [e for e in self.d.queue_load(self.out) if e.get("branch") == BRANCH]

    def drain(self) -> dict:
        seen: list = []
        token = self.d._SPAWNED.set(seen)
        try:
            rc = self.d.drain(self.out)
        finally:
            self.d._SPAWNED.reset(token)
        said = self.capsys.readouterr()
        return {"rc": rc, "out": said.out, "err": said.err}

    def plan(self) -> str:
        """The plan session: started (armed, it chooses its id), writes its plan, reports planned."""
        assert self.start(phase="plan", tier=self.tier)["rc"] == 0
        session = self.rec()["session_id"]
        _commit(self.wt(), PLAN, f"# seam\n\ntier: {self.tier}\nissue: #7\n\n## Decisions\n", "plan")
        self.report("planned")
        return session

    def to_plan_review(self) -> dict:
        session = self.plan()
        assert self.tick() == 0, self.capsys.readouterr()
        [entry] = self.queued()
        assert entry["phase"] == "review" and entry.get("plan_review") is True
        assert entry["author_session"]["session"] == session
        return entry

    def to_execute(self, *, second_lens: bool = False) -> dict:
        """plan → plan review (→ a second lens) → pass: the execute entry the chain queued."""
        entry = self.to_plan_review()
        self.session, self.blobs = entry["author_session"]["session"], entry["author_session"]["plan_blobs"]
        self.reviews: list[list[str]] = []
        lens = {"harness": "claude", "plan_blobs": self.blobs, "work": "2026-12-19-seam"}
        self.mp.setattr(self.d, "second_lens", lambda _root, rec, *_a, **_k: (
            (None, None) if rec.get("lens") or not second_lens
            else ({**lens, "tip": _git(self.wt(), "rev-parse", "HEAD")}, "plan_review_also: claude lens queued")))
        for _round in range(2 if second_lens else 1):
            assert self.drain()["rc"] == 0
            rec = self.rec()
            assert rec["phase"] == "review" and rec["author_session"] == entry["author_session"]
            self.reviews.append(self.launched()["argv"])
            _plan_pass(self.wt(), rec["model"], self.tier)
            self.report("review-pass")
            assert self.tick() == 0, self.capsys.readouterr()
        [execute] = self.queued()
        return execute

    def launched(self) -> dict:
        call = self.spy.calls[-1]
        assert call["kind"] == "popen"
        return call


def _strip(argv: list[str], flag: str) -> list[str]:
    at = argv.index(flag)
    return argv[:at] + argv[at + 2:]


# --- AC-1: the plan session chooses its id ------------------------------------------------------

def test_claude_plan_launch_chooses_session_id(lab, capsys, home):
    """AC-1: armed, a claude plan launch has `--session-id <uuid>` right after the binary word,
    and the record and the ledger's `session` row carry it. Unarmed, the argv is the base's and
    no ledger file exists."""
    out, d, _codex, spy, _norm = lab(branch=BRANCH)
    has_continue(d)
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=3, branch=BRANCH)["rc"] == 0
    base_argv, base_rec = spy.calls[-1]["argv"], _record(d, out, BRANCH)
    assert "--session-id" not in base_argv and "session_id" not in base_rec
    assert not (d._records_dir(out) / d.CONTINUE_FILE).exists()
    d._record_path(out, BRANCH).unlink()

    _local_policy(out, ARMED)
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=3, branch=BRANCH)["rc"] == 0
    argv, rec = spy.calls[-1]["argv"], _record(d, out, BRANCH)
    at = _session_word(argv)
    assert argv[at + 1] == "--session-id"
    session = argv[at + 2]
    assert str(uuid.UUID(session)) == session and rec["session_id"] == session
    assert [_strip(argv, "--session-id")[:-1], _strip(argv, "--session-id")[-1:]] == [base_argv[:-1],
                                                                                     base_argv[-1:]]
    wt = Path(rec["worktree"])
    _commit(wt, PLAN, "# seam\n\ntier: 3\nissue: #7\n", "plan")
    carried = d.continue_carry(out, rec, {"phase": "review", "plan_review": True})
    [row] = _ledger(d, out)
    assert row["kind"] == "session" and row["session"] == session == carried["author_session"]["session"]
    assert row["plan_blobs"] == {PLAN: _git(wt, "rev-parse", f"HEAD:{PLAN}")} == carried["author_session"]["plan_blobs"]
    assert (row["issue"], row["branch"], row["worktree"], row["harness"], row["end_head"]) == (
        7, BRANCH, str(wt), "claude", _git(wt, "rev-parse", "HEAD"))
    d.continue_carry(out, rec, {"phase": "review", "plan_review": True})
    assert len(_ledger(d, out)) == 1  # a redone handoff writes no second row


# --- AC-2, AC-3: the carry across the plan review, the resume -----------------------------------

def _no_resume(argv: list[str]) -> bool:
    return not {"--resume", "--session-id"} & set(argv)


def test_plan_review_pass_carries_author_session(lab, capsys, monkeypatch, home):
    """AC-2: armed, plan → plan review → second lens → pass queues execute with `continue_of` =
    the plan session, its plan blobs and the reviewer worktree's tip; no review argv resumes."""
    f = Flow(lab, capsys, monkeypatch)
    execute = f.to_execute(second_lens=True)
    assert execute["phase"] == "execute"
    assert execute["continue_of"] == {"session": f.session, "plan_blobs": f.blobs,
                                      "tip": _git(f.wt(), "rev-parse", "HEAD")}
    assert len(f.reviews) == 2 and all(_no_resume(argv) for argv in f.reviews)


def test_claude_execute_resumes_author(lab, capsys, monkeypatch, home):
    """AC-3: armed, a valid `continue_of` spawns `claude … --resume <id> --model <execute model>`
    and writes a `continued` launch row."""
    f = Flow(lab, capsys, monkeypatch)
    f.to_execute()
    _transcript(f.d, f.wt(), f.session)
    got = f.drain()
    assert got["rc"] == 0 and "resuming the plan author's session" in got["out"], got
    argv, rec = f.launched()["argv"], f.rec()
    at = _session_word(argv)
    assert argv[at + 1:at + 3] == ["--resume", f.session] and "--session-id" not in argv
    assert argv[argv.index("--model") + 1] == rec["model"] and rec["phase"] == "execute"
    assert rec["continue_of"]["session"] == f.session
    [row] = [r for r in _ledger(f.d, f.out) if r["kind"] == "launch"]
    assert (row["cohort"], row["session"], row["launch_id"]) == ("continued", f.session, rec["launch_id"])
    f.spy.reap()  # the stand-in worker exited at once, without a report: the resume failed
    f.tick()
    f.tick()  # judged again: one row per launch, nothing retried
    failed = [r for r in _ledger(f.d, f.out) if r["kind"] == "launch" and r["cohort"] == "resume-failed"]
    assert [r["launch_id"] for r in failed] == [rec["launch_id"]] and f.queued() == []
    assert [c["kind"] for c in f.spy.calls].count("popen") == 3  # plan, review, the one resumed execute


def test_rerouted_lens_drops_superseded_author_session(lab, capsys, monkeypatch, home):
    """AC-7: a stale second lens the drain replaces carries no `author_session` (and the review it
    becomes records none); a pass on the replacement plan queues execute without `continue_of`."""
    f = Flow(lab, capsys, monkeypatch)
    entry = f.to_plan_review()
    author = entry["author_session"]
    f.d._queue_save(f.out, [e for e in f.d.queue_load(f.out) if e.get("branch") != BRANCH])
    lens = {"harness": "claude", "plan_blobs": author["plan_blobs"], "work": "2026-12-19-seam",
            "tip": _git(f.wt(), "rev-parse", "HEAD")}
    f.d.queue_add(f.out, issue=7, phase="review", tier=3, branch=BRANCH, plan_review=True, lens=lens,
                  author_session=author)
    [queued] = f.queued()
    assert queued["author_session"] == author
    _commit(f.wt(), PLAN, "- [ ] a task the author never wrote\n", "edit the plan", append=True)
    got = f.drain()
    assert "is stale" in got["err"], got
    [fresh] = f.queued()
    assert "lens" not in fresh and "author_session" not in fresh
    assert f.drain()["rc"] == 0
    rec = f.rec()
    assert rec["phase"] == "review" and "author_session" not in rec
    _plan_pass(f.wt(), rec["model"])
    f.report("review-pass")
    assert f.tick() == 0, f.capsys.readouterr()
    [execute] = f.queued()
    assert execute["phase"] == "execute" and "continue_of" not in execute


# --- AC-4 to AC-6, AC-11, AC-15 to AC-18: admission, on a ready author --------------------------

class Ready:
    """A plan session that chose its id, its Tier `tier` plan committed and pushed (passed by a
    plan review unless `cleared=False`), its ledger row written as the chain's handoff writes it,
    and the transcript on this host: a `continue_of` as the chain would queue it."""

    def __init__(self, lab, capsys, *, tier: int = 3, cleared: bool = True, spec_kit: bool = False):
        self.out, self.d, self.codex, self.spy, _norm = lab(branch=BRANCH)
        self.capsys = capsys
        has_continue(self.d)
        _local_policy(self.out, ARMED)
        assert self.start(phase="plan", tier=tier)["rc"] == 0
        rec = _record(self.d, self.out, BRANCH)
        self.wt = Path(rec["worktree"])
        self.session = rec["session_id"]
        self.plan = SPEC_PLAN if spec_kit else PLAN
        if spec_kit:  # a Spec Kit plan: its tasks live beside it in `tasks.md`
            _commit(self.wt, SPEC_TASKS, "- [ ] T1 the seam\n", "tasks", push=False)
        _commit(self.wt, self.plan, f"# seam\n\ntier: {tier}\nissue: #7\n\n## Decisions\n", "plan")
        author = self.d.continue_carry(self.out, rec, {"phase": "review", "plan_review": True})["author_session"]
        if cleared:
            _plan_pass(self.wt, "cross", tier, work="007-seam-plan" if spec_kit else "2026-12-19-seam-plan")
        self.cont = {**author, "tip": _git(self.wt, "rev-parse", "HEAD")}
        self.transcript = _transcript(self.d, self.wt, self.session)
        self.d._record_path(self.out, BRANCH).unlink()  # the plan record was replaced long ago
        self.spy.calls.clear()

    def start(self, **kw) -> dict:
        return _start(self.d, self.spy, self.capsys, root=self.out, issue=7, branch=BRANCH, **kw)

    def execute(self, **kw) -> dict:
        return self.start(phase="execute", tier=3, **{"continue_of": self.cont, **kw})

    def launches(self) -> list[dict]:
        return [r for r in _ledger(self.d, self.out) if r["kind"] == "launch"]

    def session_row(self, **changes) -> None:
        path = self.d._records_dir(self.out) / self.d.CONTINUE_FILE
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        for r in rows:
            if r["kind"] == "session":
                r.update(changes)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def spawned(self) -> list[dict]:
        return [c for c in self.spy.calls if c["kind"] in ("popen", "tmux_start", "supervisor")]


@pytest.fixture
def ready(lab, capsys, home):
    return lambda **kw: Ready(lab, capsys, **kw)


@pytest.mark.parametrize("case", ["tier2", "tier3", "no-plan", "raises"])
def test_continue_refused_on_uncleared_plan(ready, monkeypatch, case):
    """AC-4 (extends I1): armed, a `continue_of` execute on an uncleared Tier 2 or Tier 3 plan,
    with no plan, or with a raising plan-state read returns rc 3 and spawns nothing; a fresh
    execute on the same branch starts as on the base."""
    r = ready(tier=2 if case == "tier2" else 3, cleared=case in ("no-plan", "raises"))
    if case == "no-plan":
        r.cont["tip"] = _git(r.out, "rev-parse", "main")
    with monkeypatch.context() as m:
        if case == "raises":
            def broken(*_a, **_k):
                raise OSError("the plan cannot be read")
            m.setattr(r.d, "plan_review_state_at", broken)
        got = r.execute()
    assert got["rc"] == 3 and r.spawned() == [] and _record(r.d, r.out, BRANCH) is None, got
    assert any("continue:" in line for line in got["err"])
    assert [(x["cohort"], x["reason"]) for x in r.launches()] == [("refused", "plan-not-cleared")]
    fresh = r.start(phase="execute", tier=3)
    assert fresh["rc"] == 0 and _no_resume(r.spawned()[-1]["argv"]), fresh
    assert r.launches()[-1]["cohort"] == "fresh-ineligible"


def test_sync_cannot_resume_on_an_uncleared_tip(ready):
    """AC-5 (extends I1): admission reads the cleared tip; then the sync fast-forwards the
    worktree to a newer plan on origin that no review cleared — rc 3, nothing spawned."""
    r = ready()
    _commit(r.wt, PLAN, "- [ ] a task added after the review\n", "edit the plan", append=True)
    _git(r.wt, "reset", "-q", "--hard", "HEAD~1")  # origin is ahead; the worktree holds the cleared tip
    got = r.execute()
    assert got["rc"] == 3 and r.spawned() == [], got
    assert any("is not the admitted tip" in line for line in got["err"])
    assert [(x["cohort"], x["reason"]) for x in r.launches()] == [("refused", "tip-not-cleared")]


def _other_commit(r: Ready) -> str:
    _git(r.out, "checkout", "-q", "-b", "side", "main")
    (r.out / "side.txt").write_text("x\n")
    _git(r.out, "add", "side.txt")
    _git(r.out, "commit", "-q", "-m", "side")
    head = _git(r.out, "rev-parse", "HEAD")
    _git(r.out, "checkout", "-q", "main")
    return head


MISSES = ["no-ledger-row", "issue-or-branch", "worktree", "plan-changed", "head-moved", "harness-changed",
          "not-local-headless", "session-live", "harness-unsupported", "transcript-missing"]


@pytest.mark.parametrize("reason", MISSES)
def test_revalidation_miss_starts_fresh(ready, monkeypatch, reason):
    """AC-6: each re-validation miss spawns a fresh session (the base's start) and writes a
    `fresh-ineligible` launch row with that reason."""
    r = ready()
    if reason == "no-ledger-row":
        r.cont["session"] = str(uuid.uuid4())
    elif reason == "issue-or-branch":
        r.session_row(issue=8)
    elif reason == "worktree":
        r.session_row(worktree=str(r.out))
    elif reason == "plan-changed":
        r.session_row(plan_blobs={PLAN: "0" * 40})
    elif reason == "head-moved":
        r.session_row(end_head=_other_commit(r))
    elif reason == "harness-changed":
        r.session_row(launcher="mylauncher")  # the author ran another launcher
    elif reason == "not-local-headless":
        _local_policy(r.out, {"phases": {"execute": {"runner": "tmux"}}})
    elif reason == "session-live":
        real = r.d.records
        live = {"branch": "9-other", "issue": 9, "phase": "plan", "alive": True, "state": "live",
                "session_id": r.session}
        monkeypatch.setattr(r.d, "records", lambda *a, **k: [*real(*a, **k), live])
    elif reason == "harness-unsupported":
        r.session_row(harness="antigravity")
    elif reason == "transcript-missing":
        r.transcript.unlink()
    got = r.execute()
    assert got["rc"] == 0, got
    assert f"dispatch: continue → fresh ({reason})" in got["out"]
    [spawn] = r.spawned()
    assert _no_resume(spawn["argv"])
    assert [(x["cohort"], x["reason"]) for x in r.launches()] == [("fresh-ineligible", reason)]
    assert "continue_of" not in _record(r.d, r.out, BRANCH)


def test_fix_and_agy_start_fresh(ready):
    """AC-11: a forged `continue_of` on a fix round, and one naming an agy author, start fresh
    (`not-local-headless`, `harness-unsupported`): the fix arm and agy continue are cut."""
    r = ready()
    got = r.execute(fix=True)
    assert got["rc"] == 0 and "dispatch: continue → fresh (not-local-headless)" in got["out"], got
    assert _no_resume(r.spawned()[-1]["argv"])
    r.d._record_path(r.out, BRANCH).unlink()
    r.session_row(harness="antigravity")
    got = r.execute()
    assert got["rc"] == 0 and "dispatch: continue → fresh (harness-unsupported)" in got["out"], got
    assert _no_resume(r.spawned()[-1]["argv"])
    assert [x["reason"] for x in r.launches()] == ["not-local-headless", "harness-unsupported"]


def test_continue_without_repair_keeps_late_veto(ready, lab, monkeypatch):
    """AC-15 (extends I1): `autopilot.continue` without `autopilot.repair` is refused at policy
    load; armed with both, a veto committed after the post-sync check holds the resumed launch
    before the spawn."""
    r = ready()
    real = r.d.continue_recheck
    token = []

    def recheck_then_veto(*a, **k):
        why = real(*a, **k)
        token.append(r.d._LAUNCH_CHECK.set(lambda rec: "owner veto (test)"))  # lands after the recheck
        return why
    monkeypatch.setattr(r.d, "continue_recheck", recheck_then_veto)
    try:
        with pytest.raises(r.d._LaunchVetoed):
            r.execute()
    finally:
        for t in token:
            r.d._LAUNCH_CHECK.reset(t)
    assert token and r.spawned() == [] and _record(r.d, r.out, BRANCH) is None
    _local_policy(r.out, {"autopilot": {"continue": True, "repair": False}})
    with pytest.raises(SystemExit, match="requires `autopilot.repair`"):
        r.d.load_policy(r.out)
    assert r.d.continue_armed(r.out) is False


def test_continue_refuses_plan_edited_after_queueing(ready):
    """AC-16: a plan file edited in the worktree after the execute was queued, HEAD unchanged,
    refuses the resume (rc 3)."""
    r = ready()
    (r.wt / PLAN).write_text((r.wt / PLAN).read_text() + "- [ ] an uncommitted edit\n")
    got = r.execute()
    assert got["rc"] == 3 and r.spawned() == [], got
    assert any("a plan file differs from HEAD in the worktree" in line for line in got["err"]), got
    assert [(x["cohort"], x["reason"]) for x in r.launches()] == [("refused", "tip-not-cleared")]


def test_continue_drops_author_after_reviewed_scope_decision(ready):
    """AC-17: an appended DECISION (or REPLAN) record after the author's run drops the author:
    the carry queues no `continue_of`, and a forged one starts fresh (`plan-changed`)."""
    r = ready()
    _commit(r.wt, PLAN, "\nDECISION 2026-12-19 owner: task 2 also rewrites the gate\n", "decision", append=True)
    _plan_pass(r.wt, "cross")  # the reviewed scope is cleared again — but it is not the author's text
    review = {"phase": "review", "plan_review": True, "branch": BRANCH, "worktree": str(r.wt),
              "author_session": {"session": r.session, "plan_blobs": r.cont["plan_blobs"]}}
    assert r.d.continue_carry(r.out, review, {"phase": "execute", "plan_review": False}) == {}
    r.cont["tip"] = _git(r.wt, "rev-parse", "HEAD")
    got = r.execute()
    assert got["rc"] == 0 and "dispatch: continue → fresh (plan-changed)" in got["out"], got


def test_failed_codex_resume_cannot_advance_from_pushed_report(ready, monkeypatch, capsys):
    """AC-18 (extends I2): armed, a `pushed` report from a run whose continue ledger row says
    `resume-failed` holds the chain instead of queuing a code review."""
    r = ready()
    for name, value in (("work_complete_on_origin", True), ("new_code_on_origin", True),
                        ("_tip_on_origin", "a" * 40), ("rebuild_needs_plan_review", []),
                        ("review_conflict", None)):
        monkeypatch.setattr(r.d, name, lambda *_a, _v=value, **_k: _v)
    assert r.execute()["rc"] == 0
    rec = _record(r.d, r.out, BRANCH)
    r.d._continue_append(r.out, {"kind": "launch", "cohort": "resume-failed", "reason": "resume-failed",
                                 "session": r.session, "issue": 7, "branch": BRANCH,
                                 "launch_id": rec["launch_id"]})
    time.sleep(1.1)
    r.d._report.write_report(r.out, "pushed", issue=7, note="", worker=BRANCH)
    monkeypatch.setattr(r.d, "drain", lambda *_a, **_k: 0)
    r.d.chain(r.out)
    assert [e for e in r.d.queue_load(r.out) if e.get("branch") == BRANCH] == [], capsys.readouterr()
    assert [h for h in r.d.open_holds(r.out) if h.get("reason") == "resume-failed"], capsys.readouterr()


# --- code review round 1 ---------------------------------------------------------------------------

def test_post_sync_check_refuses_when_git_status_fails(ready, monkeypatch):
    """Review r1 finding 2a: a `git status` that fails in the worktree refuses (rc 3), never
    reads as a clean worktree."""
    r = ready()
    real = r.d._git

    def failing(root, *args):
        if args[:1] == ("status",) and str(root) == str(r.wt):
            return subprocess.CompletedProcess(args, 128, "", "fatal: index file corrupt")
        return real(root, *args)
    monkeypatch.setattr(r.d, "_git", failing)
    got = r.execute()
    assert got["rc"] == 3 and r.spawned() == [], got
    assert [(x["cohort"], x["reason"]) for x in r.launches()] == [("refused", "tip-not-cleared")]


def test_post_sync_check_covers_spec_kit_tasks(ready):
    """Review r1 finding 2b: the bound plan files are every file of the reviewed plan, Spec Kit's
    `tasks.md` too — a tasks edit after queueing refuses the resume (rc 3)."""
    r = ready(spec_kit=True)
    assert SPEC_TASKS in r.cont["plan_blobs"] and SPEC_PLAN in r.cont["plan_blobs"], r.cont
    (r.wt / SPEC_TASKS).write_text((r.wt / SPEC_TASKS).read_text() + "- [ ] T2 an uncommitted task\n")
    got = r.execute()
    assert got["rc"] == 3 and r.spawned() == [], got
    assert any("a plan file differs from HEAD in the worktree" in line for line in got["err"]), got


def test_dead_resume_record_update_keeps_a_replacement_start(ready):
    """Review r1 finding 3: the launch-id check and the record rewrite run under the start lock:
    a replacement start that publishes its record meanwhile is never overwritten."""
    import threading

    r = ready()
    assert r.execute()["rc"] == 0
    rec = {**_record(r.d, r.out, BRANCH), "alive": False}
    path = r.d._record_path(r.out, BRANCH)
    newer = {**rec, "launch_id": "f" * 32, "started": rec["started"] + 5, "continue_of": None}
    newer.pop("alive")
    real = r.d._read_optional_json
    starter: list[threading.Thread] = []

    def replacement() -> None:
        with r.d._FileLock(r.d._records_dir(r.out) / r.d.START_LOCK):
            r.d._write_record(r.out, BRANCH, newer)

    def read(p):
        got = real(p)
        if Path(p) == path and not starter:  # a start publishes its record right after this read
            starter.append(threading.Thread(target=replacement))
            starter[0].start()
            starter[0].join(timeout=0.5)
        return got
    r.d._read_optional_json = read
    try:
        r.d.continue_dead_resume(r.out, rec)
    finally:
        r.d._read_optional_json = real
        for t in starter:
            t.join(timeout=10)
    assert starter, "the record was never read"
    assert json.loads(path.read_text())["launch_id"] == "f" * 32


def test_armed_codex_execute_starts_fresh(ready):
    """The codex arm is cut (lead, code review r2): armed, a codex-launched execute with a
    `continue_of` starts fresh — the base's argv, no `continue_of` on its record."""
    from test_dispatch_codex import _variant

    r = ready()
    _variant(r.out, Path(os.environ["PATH"].split(os.pathsep)[0]) / "codex")
    got = r.execute(harness="codex")
    assert got["rc"] == 0 and "dispatch: continue → fresh (harness-changed)" in got["out"], got
    rec = _record(r.d, r.out, BRANCH)
    argv = json.loads((Path(rec["evidence"]) / "launch.json").read_text())["argv"]
    assert argv[1:3] == ["exec", "--model"] and "resume" not in argv and "--json" not in argv, argv
    assert "continue_of" not in rec


def test_dead_resume_record_update_never_restores_a_stopped_record(ready, monkeypatch):
    """Review r2 finding 3: the failure writer also excludes `dispatch stop` (the branch's review
    slot lock): a stop that removes the record meanwhile is never undone."""
    import threading

    r = ready()
    assert r.execute()["rc"] == 0
    rec = {**_record(r.d, r.out, BRANCH), "alive": False}
    path = r.d._record_path(r.out, BRANCH)
    real = r.d._read_optional_json
    stopper: list[threading.Thread] = []

    def stop_now() -> None:
        with r.d._review_slot_lock(r.out, BRANCH):
            path.unlink()  # what `_stop` does under this lock for a run that ended

    def read(p):
        got = real(p)
        if Path(p) == path and not stopper:  # a stop removes the record right after this read
            stopper.append(threading.Thread(target=stop_now))
            stopper[0].start()
            stopper[0].join(timeout=0.5)
        return got
    monkeypatch.setattr(r.d, "_read_optional_json", read)
    r.d.continue_dead_resume(r.out, rec)
    for t in stopper:
        t.join(timeout=10)
    assert stopper, "the record was never read"
    assert not path.exists(), "the failure writer restored a stopped record"
