# ruff: noqa: F811
"""Stream R (close-the-chain plan, 2026-12-20): the `review.plan.blocked` row
(`autopilot.repair_plan`, needs `autopilot.repair`).

A supervised Codex plan review of a Tier 3 plan ends `block` in round 1; the real supervised
handoff attests and pushes it and reports `blocked`. Armed, the row queues one `plan` fix pinned
to the attest commit (a fixed brief, the blocking report in its refs), which returns to plan
review through the existing chain. The policy is valid on both revisions: a key is written only
when the revision's validator knows it, so every red is a behavioural assertion."""
import importlib
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_dispatch import _git, _load_dispatch, _policy_refusal
from test_dispatch_codex import MODULES, _variant, _wait, fake_codex
from test_dispatch_handoff_invariants import Kill, _lock_attempt, _paused
from test_dispatch_repair_rows import ReviewBlock, _exclude_local

RB = "7-widget"
PLAN_REL = ".process-work/plans/2026-10-15-widget.md"
SIBLING_REL = ".process-work/plans/2026-10-16-gadget.md"
TIER3_PLAN = ("# Plan\n\nissue: #7\ntier: 3\nplan-session model: claude-opus-5\n\n## Decisions\n\n"
              "## Acceptance criteria\n\n- AC-1: When x, the widget shall answer 42.\n\n"
              "## Acceptance → tests\n\nAC-1: tests/test_widget.py::test_widget\n")
PLAN_BLOCK = {"verdict": "block",
              "findings": [{"sev": "blocker", "action": "fix", "kind": "requirement", "issue": "-",
                            "class": "judgment", "rule": "-", "at": "-", "origin": "draft",
                            "title": "the plan names no failure mode"}],
              "criteria": [], "refute": []}
PLAN_PASS = {"verdict": "pass", "findings": [], "criteria": [], "refute": []}
# the fixed brief of the plan fix round (`dispatch.PLAN_FIX_BRIEF`), spelled out so the base fails
# on the prompt, not on a missing name
BRIEF = "Plan fix round: the plan review blocked."


class PlanBlock(ReviewBlock):
    """The supervised plan-review world: `out` is the branch checkout (the fixture's worktree)."""

    def policy(self, autopilot: dict) -> None:
        fake = self.tmp / "fake-session.sh"
        prompts = self.tmp / "prompts"
        fake.write_text(f'#!/bin/sh\necho "$PROCESS_PHASE $PROCESS_WORKER $$" >> {self.launches}\n'
                        f'printf "%s\\n" "$*" >> {prompts}\nexec sleep 30\n')
        fake.chmod(0o755)
        local = self.out / "docs/process/model-policy.local.json"
        data = json.loads(local.read_text()) if local.exists() else {}
        data.update({"command": f"{fake} --model {{model}} {{prompt}}", "max_workers": 2,
                     "autopilot": {k: v for k, v in autopilot.items() if k in self.known()}})
        local.write_text(json.dumps(data))

    def arm(self, review=True, plan=True, **extra) -> None:  # noqa: D102
        self.policy({"repair": True, **({"repair_review": True} if review else {}),
                     **({"repair_plan": True} if plan else {}), **extra})

    def lines(self):
        return self.launches.read_text().splitlines() if self.launches.exists() else []

    def plans(self) -> int:
        return sum(1 for ln in self.lines() if ln.startswith("plan "))

    def reviews(self) -> int:
        return sum(1 for ln in self.lines() if ln.startswith("review "))

    def executes(self) -> int:
        return sum(1 for ln in self.lines() if ln.startswith("execute "))

    def prompts(self) -> str:
        path = self.tmp / "prompts"
        return path.read_text() if path.exists() else ""

    def attest(self) -> str:
        return json.loads(self.receipt_path().read_text())["attest_commit"]

    def record(self) -> dict:
        found = self.d._load_record(self.out, RB)
        return found[1] if found else {}

    def record_path(self) -> Path:
        return self.d._records_dir(self.out) / f"{RB}.json"

    def report(self, state, **kw):
        time.sleep(1.1)  # a later report than the record's start (second resolution)
        self.d._report.write_report(self.out, state, issue=7, note=kw.pop("note", ""), worker=RB, **kw)

    def phases(self, **phases) -> None:
        local = self.out / "docs/process/model-policy.local.json"
        data = json.loads(local.read_text())
        data["phases"] = phases
        local.write_text(json.dumps(data))

    def commit(self, rel: str, text: str, msg: str) -> str:
        (self.out / rel).write_text(text)
        _git(self.out, "add", "-A")
        _git(self.out, "commit", "-q", "-m", msg)
        _git(self.out, "push", "-q", "origin", RB)
        return _git(self.out, "rev-parse", "HEAD").stdout.strip()


def _plan_project(render, base: Path, result: dict, mp, plans: dict):
    out = render(base / "r", {"project_name": "d", "modules": {"telemetry": True}})
    origin = base / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                 ("remote", "add", "origin", str(origin))):
        _git(out, *args)
    _variant(out, fake_codex(base / "bin", result=result))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-b", RB)
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    for rel, text in plans.items():
        (out / rel).write_text(text)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: widget")
    _git(out, "push", "-q", "origin", RB)
    sys.path.insert(0, str(out / "scripts/process"))
    for name in MODULES:
        sys.modules.pop(name, None)
    d = importlib.import_module("dispatch")
    codex = importlib.import_module("_dispatch_codex")
    mp.setattr(d, "ensure_worktree", lambda *a: out)
    mp.setattr(d, "sync_worktree", lambda *a: None)
    mp.setattr(d, "held_lanes", lambda _: set())
    mp.setattr(d, "disk_refusal", lambda _: None)
    mp.setattr(d, "override_refusal", lambda *a: None)
    mp.setattr(d, "plan_review_due_plans", lambda *a, **k: None)
    mp.setattr(d, "watch_prompts", lambda *_a, **_kw: [])
    mp.setattr(d, "plan_gates", lambda *_a, **_k: None)  # the plan gates are another stream's
    mp.setenv("PROCESS_PHASE", "plan")
    d._report.write_report(out, "planned", issue=7, note="", worker=RB, model="claude-opus-5")
    return out, d, codex


def _run_plan_review(w, tier=3) -> dict:
    assert w.d.start(w.out, issue=7, phase="review", tier=tier, branch=RB, title=None, dry_run=False,
                     plan_review=True, harness="codex") == 0
    rec = w.d._load_record(w.out, RB)[1]
    _wait(w.codex, w.d, rec, "completed")
    return rec


def plan_block_world(render, base: Path, result=PLAN_BLOCK, *, handoff=True, plans=None, tier=3,
                     armed=True, review=True) -> PlanBlock:
    """A Tier 3 plan review of 7-widget by the supervised Codex runner ended `block` in round 1;
    with `handoff` the real `dispatch.handoff` attested and pushed it and reported `blocked`."""
    base.mkdir(parents=True, exist_ok=True)
    mp = pytest.MonkeyPatch()
    out, d, codex = _plan_project(render, base, result, mp, plans or {PLAN_REL: TIER3_PLAN})
    _exclude_local(out)
    w = PlanBlock(out, d, codex, base)
    w.mp = mp
    w.arm(plan=armed)
    if review:
        w.rec = _run_plan_review(w, tier=tier)
        if handoff:
            d.handoff(out, RB)
            assert json.loads(w.receipt_path().read_text())["pushed"] is True
    return w


def _blocking_report(w) -> str:
    [path] = (w.out / ".process-work/reviews").glob("*-7-plan-codex-*.md")
    return str(path.relative_to(w.out))


def _held(w, reason):
    w.tick(drain=False)
    assert w.plans() == 0 and reason in w.reasons(), (reason, w.reasons())
    assert w.queued() == [] and w.repairs() == [], (reason, w.queued(), w.repairs())


# --- AC-1 · the key -------------------------------------------------------------------------

def test_repair_plan_is_a_known_key(render, tmp_path):
    """AC-1: `autopilot.repair_plan` is a known flag; a boolean is accepted, a wrong value is
    refused by name (never as an unknown key)."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    mod = _load_dispatch(out)
    local = out / "docs/process/model-policy.local.json"
    for block in ({"repair_plan": False}, {"repair": True, "repair_plan": True}):
        local.write_text(json.dumps({"autopilot": block}))
        assert _policy_refusal(mod, out) is None, block
    local.write_text(json.dumps({"autopilot": {"repair_plan": "yes"}}))
    why = _policy_refusal(mod, out)
    assert why is not None and "autopilot.repair_plan" in why and "not a known key" not in why, why


# --- AC-2 · flag off --------------------------------------------------------------------------

def test_disarmed_plan_block_keeps_the_base_hold(render, tmp_path):
    """AC-2 (no-base): `repair` and `repair_review` armed, `repair_plan` off — a proven plan block
    holds `unmatched`: no `consumed` row, no entry, no record field, no launch."""
    w = plan_block_world(render, tmp_path, armed=False)
    try:
        w.tick()
        w.tick()
        assert "unmatched" in w.reasons() and w.repairs() == [] and w.queued() == []
        assert w.lines() == [] and "repair_flag" not in w.record() and "repair_plan_path" not in w.record()
    finally:
        w.close()


# --- AC-3 · one plan fix ------------------------------------------------------------------------

def test_a_proven_plan_block_launches_one_plan_fix(render, tmp_path):
    """AC-3: armed, the round-1 block the real handoff attested and pushed gives one `plan`
    launch through tick and drain: the fixed brief and the blocking report in its prompt, pinned
    to the attest commit, one `consumed` `plan-block` row, the record marked; two more ticks add
    nothing."""
    w = plan_block_world(render, tmp_path)
    try:
        attest = w.attest()
        assert w.origin_tip() == attest
        report = _blocking_report(w)
        w.tick(drain=False)
        assert len(w.queued()) == 1, (w.queued(), w.reasons())
        [entry] = w.queued()
        assert entry["phase"] == "plan" and entry.get("train_fix", {}).get("oid") == attest, entry
        assert entry.get("repair_flag") == "repair_plan" and entry.get("refs") == [report], entry
        assert not entry.get("fix") and entry.get("repair_plan_path") == PLAN_REL, entry
        w.tick()
        assert w.plans() == 1, (w.lines(), w.reasons())
        assert BRIEF in w.prompts() and report in w.prompts()
        rows = w.repairs()
        assert [(r["kind"], r.get("repair"), r["branch"], r["oid"]) for r in rows] == [
            ("consumed", "plan-block", RB, attest)]
        rec = w.record()
        assert rec["phase"] == "plan" and rec.get("launch_id") == rows[0]["launch_id"]
        assert rec.get("repair_flag") == "repair_plan" and rec.get("repair_plan_path") == PLAN_REL
        assert _git(w.out, "rev-parse", "HEAD").stdout.strip() == attest
        w.tick()
        w.tick()
        assert w.plans() == 1 and len(w.repairs()) == 1
    finally:
        w.close()


# --- AC-4 · hold conditions -----------------------------------------------------------------------

def test_plan_block_hold_conditions(render, tmp_path):
    """AC-4: each condition holds its named reason and launches nothing; undone, the next one is
    judged on the same proven block."""
    w = plan_block_world(render, tmp_path / "main")
    d = w.d
    try:
        attest = w.attest()
        receipt = w.receipt_path()
        saved = receipt.read_text()
        path = w.record_path()
        rec_text = path.read_text()
        # a second lens's block: the steward decides
        path.write_text(json.dumps({**json.loads(rec_text), "lens": {"harness": "claude"}}))
        _held(w, "block-unproven")
        path.write_text(rec_text)
        # a remote plan route
        w.phases(plan={"remote": True})
        _held(w, "repair-remote")
        w.phases()
        # no receipt
        receipt.unlink()
        _held(w, "block-unproven")
        receipt.write_text(saved)
        # the local tip differs from origin's
        (w.out / "later.txt").write_text("later\n")
        _git(w.out, "add", "-A")
        _git(w.out, "commit", "-q", "-m", "later, unpublished")
        _held(w, "repair-moved")
        _git(w.out, "reset", "-q", "--hard", attest)
        # origin moved since the block
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", "-b", RB, str(tmp_path / "main/origin.git"), str(other))
        (other / "later.txt").write_text("later\n")
        _git(other, "add", "-A")
        _git(other, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", "later")
        _git(other, "push", "-q", "origin", RB)
        _held(w, "repair-moved")
        _git(w.out, "push", "-q", "-f", "origin", f"{attest}:refs/heads/{RB}")
        # ambiguous: equally ranked blocks disagree
        real = d._standing_review
        w.mp.setattr(d, "_standing_review", lambda *a, **k: (real(*a, **k)[0], True))
        _held(w, "block-ambiguous")
        w.mp.setattr(d, "_standing_review", real)
        # the plan cap: a round-1 block at a cap of 1 is a block at the cap
        w.mp.setattr(d._review, "PLAN_ROUND_CAP", 1)
        _held(w, "round-cap")
        w.mp.setattr(d._review, "PLAN_ROUND_CAP", 2)
        # an open owner question
        step = pytest.MonkeyPatch()
        step.setattr(d, "_unresolved_decision", lambda *_a, **_k: "open question q=0123456789")
        _held(w, "owner-question")
        step.undo()
        # a repeat after the launched fix retired: the same block is never repaired again
        w.tick()
        assert w.plans() == 1 and len(w.repairs()) == 1, w.reasons()
        w.kill_workers()
        assert w.stop() == 0
        path.write_text(rec_text)  # the source stands again (a replay)
        w.tick(drain=False)
        assert w.plans() == 1 and "repair-repeat" in w.reasons() and len(w.repairs()) == 1, w.reasons()
    finally:
        w.close()
    # Tier 2 without `tier2_review`: no route back to plan review
    w = plan_block_world(render, tmp_path / "tier2", plans={PLAN_REL: TIER3_PLAN.replace("tier: 3", "tier: 2")},
                         tier=2)
    try:
        _held(w, "repair-no-route")
    finally:
        w.close()
    # another writer's block on the branch after the review started: the source's own
    # attestation cannot push, and the foreign block proves nothing
    w = plan_block_world(render, tmp_path / "foreign", handoff=False)
    try:
        other = tmp_path / "foreign-clone"
        _git(tmp_path, "clone", "-q", "-b", RB, str(tmp_path / "foreign/origin.git"), str(other))
        journal = other / ".process-work/journal/review.md"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text("REVIEW work=7-plan tier=3 reviewer=fresh model=cross "
                           "independence=bundle,non-implementing verdict=block round=1 phase=plan\n")
        _git(other, "add", "-A")
        _git(other, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", "review: 7-plan")
        _git(other, "push", "-q", "origin", RB)
        w.d.handoff(w.out, RB)
        assert json.loads(w.receipt_path().read_text()).get("pushed") is False
        _held(w, "block-unproven")
    finally:
        w.close()


# --- AC-5 · the branch's attempt limit ----------------------------------------------------------

def _seed_consumed(w, oid, lid):
    path = w.d._queue_dir(w.out) / "repairs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "consumed", "repair": "plan-block", "branch": RB, "oid": oid,
                             "launch_id": lid, "ts": time.time()}) + "\n")


def test_plan_repairs_respect_the_branch_attempt_limit(render, tmp_path):
    """AC-5: with `repair_max_attempts: 1`, a distinct proven round-1 block on a branch whose
    earlier plan block (another attest commit) was repaired holds `repair-limit`; a repair another
    tick consumed between this tick's judgement and its locked recheck stops it too (one repair)."""
    w = plan_block_world(render, tmp_path / "limit")
    try:
        w.arm(repair_max_attempts=1)
        _seed_consumed(w, "c" * 40, "d" * 32)
        w.tick(drain=False)
        assert w.plans() == 0 and "repair-limit" in w.reasons() and w.queued() == [], w.reasons()
        assert len(w.repairs()) == 1
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "race")
    try:
        w.arm(repair_max_attempts=1)
        step = pytest.MonkeyPatch()
        cls = w.d._QueueLock
        real = cls.__enter__
        fired = []

        def enter(self):
            if not fired:  # the first queue lock of the tick is the handoff's: another tick won
                fired.append(1)
                _seed_consumed(w, "c" * 40, "d" * 32)
            return real(self)
        step.setattr(cls, "__enter__", enter)
        w.tick(drain=False)
        step.undo()
        assert fired and w.queued() == [] and len(w.repairs()) == 1, (w.queued(), w.repairs())
        w.tick()
        assert w.plans() == 0 and "repair-limit" in w.reasons() and len(w.repairs()) == 1, w.reasons()
    finally:
        w.close()


# --- AC-6 · back to plan review, and the slide hold ----------------------------------------------

def _fix_reports_planned(w, plan_text, rel=PLAN_REL):
    """The launched fix session commits its plan and reports `planned`, then ends."""
    w.kill_workers()
    w.commit(rel, plan_text, "plan: fix the blockers")
    w.report("planned")


def test_a_plan_fix_returns_to_plan_review_and_stops_at_the_cap(render, tmp_path):
    """AC-6: the plan fix reports `planned`; the chain queues the round-2 plan review (not
    execute), bound to the blocked plan; a round-2 block then holds `round-cap` and launches no
    second fix. A fix that lowers the tier to 1, or records a Tier-2-Light skip, holds
    `plan-fix-unreviewed` and queues no execute — also after `repair_plan` is disarmed."""
    w = plan_block_world(render, tmp_path / "loop")
    try:
        w.tick()
        assert w.plans() == 1
        _fix_reports_planned(w, TIER3_PLAN + "\n## Failure modes\n\n- none found\n")
        w.tick(drain=False)
        [entry] = w.queued()
        assert entry["phase"] == "review" and entry.get("plan_review") is True, entry
        assert entry.get("repair_plan_path") == PLAN_REL, entry
        # the round-2 review, supervised (its own route): it blocks again
        w.d._queue_save(w.out, [e for e in w.d.queue_load(w.out) if e.get("branch") != RB])
        assert w.stop() in (0, 2)
        w.rec = _run_plan_review(w)
        w.d.handoff(w.out, RB)
        assert "round=2" in _git(w.out, "show", "--format=", w.attest()).stdout
        w.tick()
        assert w.plans() == 1 and "round-cap" in w.reasons() and len(w.repairs()) == 1, w.reasons()
        assert w.executes() == 0
    finally:
        w.close()
    for name, text in (("tier1", TIER3_PLAN.replace("tier: 3", "tier: 1")),
                       ("light", TIER3_PLAN.replace("tier: 3", "tier: 2")
                        + "\nskipped plan-review work=7-plan: tier-2-light, a one-line widget\n")):
        w = plan_block_world(render, tmp_path / name)
        try:
            w.tick()
            assert w.plans() == 1
            _fix_reports_planned(w, text)
            w.tick()
            assert "plan-fix-unreviewed" in w.reasons() and w.executes() == 0, (name, w.reasons())
            assert not [e for e in w.queued() if e["phase"] == "execute"], (name, w.queued())
            w.arm(plan=False)
            w.tick()
            assert "plan-fix-unreviewed" in w.reasons() and w.executes() == 0, (name, w.reasons())
            assert not [e for e in w.queued() if e["phase"] == "execute"], (name, w.queued())
        finally:
            w.close()


# --- AC-7 · ordinary planning with a torn repair log ----------------------------------------------

def test_unreadable_repair_log_leaves_ordinary_plan_routing_unchanged(render, tmp_path):
    """AC-7 (no-base): `repairs.jsonl` is torn. An ordinary Tier 3 plan session with a chain
    launch id reports `planned`: the chain redirects it to plan review exactly as the base; an
    ordinary Tier 1 `planned` queues execute."""
    for name, text, phase in (("tier3", TIER3_PLAN, "review"),
                              ("tier1", TIER3_PLAN.replace("tier: 3", "tier: 1"), "execute")):
        w = plan_block_world(render, tmp_path / name, plans={PLAN_REL: text}, review=False)
        try:
            path = w.d._queue_dir(w.out) / "repairs.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"kind": "consumed", "repair": \n')
            assert w.d.start(w.out, issue=7, phase="plan", tier=int(text.split("tier: ")[1][0]), branch=RB,
                             title=None, dry_run=False, _launch_id="a" * 32) == 0
            assert w.record().get("launch_id") == "a" * 32 and "repair_flag" not in w.record()
            w.kill_workers()
            w.report("planned")
            w.tick(drain=False)
            [entry] = w.queued()
            assert entry["phase"] == phase and "repair_flag" not in entry and "repair_plan_path" not in entry, entry
            assert bool(entry.get("plan_review")) is (phase == "review"), entry
        finally:
            w.close()


# --- AC-8 · I1/I2 -------------------------------------------------------------------------------

def test_crash_sweep_plan_block_source(render, tmp_path):
    """AC-8 (I2): a kill at each write of the plan-block handoff — never two fix launches, and
    never a silent end: an unknown outcome or a consumed block without its entry is held."""
    points = {
        "entry-saved": ("_queue_save", lambda rv, _root, entries: any(
            e.get("source") and e.get("branch") == RB and "attempt" not in e for e in entries) and "kill", 1, None),
        "source-retired": ("_stop", lambda rv, *_a, **_k: "kill", 1, None),
        "attempt-saved": ("_queue_save", lambda rv, _root, entries: any("attempt" in e for e in entries) and "kill",
                          0, "attempting"),
        "record-written": ("_remember_issue", lambda rv, *_a, **_k: "kill", 1, None),
        "consumed-written": ("_repairs_append", lambda rv, *_a, **_k: "kill", 0, "repair-repeat"),
    }
    for point, (name, after, launches, hold) in points.items():
        w = plan_block_world(render, tmp_path / point)
        try:
            step = pytest.MonkeyPatch()
            fired = w.wrap(name, after=after, mp=step)
            killed = False
            try:
                w.tick()
            except Kill:
                killed = True
            step.undo()
            assert killed and fired, point
            w.kill_workers()
            w.tick()
            w.tick()
            assert w.plans() == launches, (point, w.plans(), w.reasons())
            assert len(w.repairs()) == 1, point
            if hold:
                assert w.holds(hold), (point, w.reasons())
            else:
                assert w.queued() == [], point
        finally:
            w.close()


def _veto(w, target="plan"):
    """A real `VetoState` over the branch (its reader patched to say so)."""
    oq = w.d._owner_questions()
    w.mp.setattr(oq, "veto_state", lambda *_a, **_k: oq.VetoState(target, (), False, True))


def test_i1_stop_or_veto_at_each_pause_of_a_plan_repair(render, tmp_path):
    """AC-8 (I1): the real `dispatch stop`, and a veto, at each pause launch nothing — before the
    tick; between the judgement and the handoff; inside the locked handoff; between the handoff
    and the drain; between the drain gate and the spawn."""
    # before the tick
    w = plan_block_world(render, tmp_path / "before")
    try:
        assert w.stop() == 0
        w.tick()
        w.tick()
        assert w.plans() == 0 and w.queued() == [] and w.repairs() == []
    finally:
        w.close()
    # between the judgement and the handoff: the stop wins, the handoff finds no source
    w = plan_block_world(render, tmp_path / "judged")
    try:
        step, rcs = pytest.MonkeyPatch(), []
        real = w.d.handoff_step

        def stop_first(root, rec, successor, **kw):
            if successor and successor.get("repair_flag") == "repair_plan":
                rcs.append(w.stop())
            return real(root, rec, successor, **kw)
        step.setattr(w.d, "handoff_step", stop_first)
        w.tick()
        step.undo()
        w.tick()
        assert rcs == [0] and w.plans() == 0 and w.queued() == [] and w.repairs() == []
    finally:
        w.close()
    # inside the locked handoff: a stop started after `consumed` waits for the queue lock, then
    # cancels the queued fix
    w = plan_block_world(render, tmp_path / "locked")
    try:
        step, rcs, threads = pytest.MonkeyPatch(), [], []
        who, seen = _lock_attempt(w, step, "queue.lock")

        def race():
            t = threading.Thread(target=lambda: rcs.append(w.stop()))
            who.add(t)
            t.start()
            threads.append(t)
            assert seen.wait(60), "the stop never tried the queue lock"
            assert t.is_alive() and rcs == []
        fired = _paused(w, "_repairs_append", race, step)
        w.tick(drain=False)
        threads[0].join(60)
        step.undo()
        assert fired and rcs == [0] and len(w.repairs()) == 1
        w.tick()
        w.tick()
        assert w.plans() == 0 and w.queued() == []
    finally:
        w.close()
    # between the handoff and the drain: a stop cancels the staged fix; a veto holds it
    w = plan_block_world(render, tmp_path / "staged")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        assert w.stop() == 0
        w.tick()
        assert w.plans() == 0 and w.queued() == []
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "staged-veto")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        _veto(w)
        w.tick()
        assert w.plans() == 0 and w.holds("owner-veto-held"), w.reasons()
    finally:
        w.close()
    # between the drain gate and the spawn: the veto lands while the drain is past its gate
    w = plan_block_world(render, tmp_path / "gate-veto")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        step = pytest.MonkeyPatch()
        fired = _paused(w, "sync_worktree", lambda: _veto(w), step)
        w.tick()
        step.undo()
        assert fired and w.plans() == 0 and w.holds("owner-veto-held"), w.reasons()
    finally:
        w.close()


# --- AC-9 · the gate ----------------------------------------------------------------------------

def test_a_staged_plan_fix_holds_at_the_gate(render, tmp_path):
    """AC-9: a staged plan fix holds at the gate — a later same-phase red `blocked`; a steward
    `blocked` then `idle`; only `repair_plan` disarmed (at the gate and at the pre-spawn check;
    armed again, it launches once); a remote plan route set between the gate and the runner."""
    w = plan_block_world(render, tmp_path / "later")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        w.report("blocked", note="the plan review blocks again", blocked_class="red", extra={"phase": "review"})
        w.tick()
        assert w.plans() == 0 and w.holds("launch-held"), w.reasons()
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "steward")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        w.report("blocked", note="the steward holds it", by="steward")
        w.report("idle", note="later")
        w.tick()
        assert w.plans() == 0 and w.holds("launch-held"), w.reasons()
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "flag")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        w.arm(plan=False)
        w.tick()
        assert w.plans() == 0 and w.holds("repair-disarmed") and len(w.queued()) == 1, w.reasons()
        w.arm()
        step = pytest.MonkeyPatch()
        w.wrap("sync_worktree", mp=step, after=lambda rv, *_a, **_k: w.arm(plan=False) or True)
        w.tick()
        step.undo()
        assert w.plans() == 0 and w.holds("repair-disarmed") and len(w.queued()) == 1, w.reasons()
        w.arm()
        w.tick()
        assert w.plans() == 1 and w.queued() == []
        w.tick()
        assert w.plans() == 1
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "remote")
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1
        step = pytest.MonkeyPatch()
        w.wrap("sync_worktree", mp=step, after=lambda rv, *_a, **_k: w.phases(plan={"remote": True}) or True)
        w.tick()
        step.undo()
        assert w.plans() == 0 and w.holds("repair-remote") and len(w.queued()) == 1, w.reasons()
    finally:
        w.close()


# --- AC-10 · an umbrella part at its own cap -----------------------------------------------------

def _part(w, rounds):
    """The branch is an open umbrella part with `rounds` (the umbrella reader patched to say so)."""
    um = w.d._umbrella
    part = um.Part(umbrella="u", id="a", issue=7, branch=RB, plan=PLAN_REL, owns=("app/",), rounds=rounds)
    real = {name: getattr(um, name) for name in ("probe", "authority", "all_parts")}
    fake = {"probe": lambda *_a, **_k: SimpleNamespace(active=True),
            "authority": lambda *_a, **_k: {"u": SimpleNamespace(parts={"a": part})},
            "all_parts": lambda _p: [part]}

    def only_for_the_plan_cap(name):
        # the part is read as the plan-cap reader reads it; `start`'s own umbrella binding (a
        # policy file this world does not have) keeps the real reader
        def read(*a, **k):
            caller = sys._getframe(1).f_code.co_name
            return (fake if caller == "_plan_part_cap" else real)[name](*a, **k)
        return read
    for name in fake:
        w.mp.setattr(um, name, only_for_the_plan_cap(name))
    return part


def test_first_plan_block_at_umbrella_cap_does_not_launch(render, tmp_path):
    """AC-10: a part with `rounds=1` gets its first plan block — `round-cap`, no `consumed` row,
    no launch, through tick and drain; a part cap reached between the judgement and the locked
    recheck consumes nothing either."""
    w = plan_block_world(render, tmp_path / "cap")
    try:
        _part(w, 1)
        w.tick()
        w.tick()
        assert w.plans() == 0 and "round-cap" in w.reasons() and w.repairs() == [] and w.queued() == [], w.reasons()
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "between")
    try:
        part = _part(w, 2)
        step = pytest.MonkeyPatch()
        real = w.d.handoff_step

        def capped(root, rec, successor, **kw):
            if successor and successor.get("repair_flag") == "repair_plan":
                part.__dict__["rounds"] = 1  # the integration lowered the part's cap
            return real(root, rec, successor, **kw)
        step.setattr(w.d, "handoff_step", capped)
        w.tick(drain=False)
        step.undo()
        assert w.repairs() == [] and w.queued() == [], (w.repairs(), w.queued())
        w.tick()
        assert w.plans() == 0 and "round-cap" in w.reasons() and w.repairs() == [], w.reasons()
    finally:
        w.close()


# --- AC-11 · an owner question inside a plan fix ---------------------------------------------------

def test_owner_answer_preserves_the_plan_fix_review_requirement(render, tmp_path):
    """AC-11: the plan-fix session reports `blocked` with an owner question and the owner answers:
    the chain holds `plan-fix-owner` — no `answer_resume` or owner-proceed successor, nothing
    launched."""
    w = plan_block_world(render, tmp_path)
    try:
        w.tick()
        assert w.plans() == 1
        w.kill_workers()
        w.report("blocked", note="which failure mode?", blocked_class="decision")
        oq = w.d._owner_questions()
        w.mp.setattr(oq, "answer_state", lambda *_a, **_k: oq.AnswerState("0123456789", PLAN_REL, "A", "a",
                                                                           "e" * 40, ()))
        w.mp.setattr(w.d, "reversible_owner_questions_only", lambda *_a, **_k: True)
        w.mp.setattr(oq, "proceed_state", lambda *_a, **_k: oq.ProceedState("resume", "0123456789"))
        w.tick()
        w.tick()
        assert "plan-fix-owner" in w.reasons() and w.plans() == 1 and w.queued() == [], (w.reasons(), w.queued())
    finally:
        w.close()


# --- AC-12 · a sibling's pass cannot clear the repaired plan --------------------------------------

SIBLING = TIER3_PLAN.replace("widget", "gadget").replace("Plan\n", "Gadget plan\n")


def test_review_of_a_sibling_cannot_clear_the_repaired_plan(render, tmp_path):
    """AC-12: the fix lowers the blocked plan to Tier 1 and edits a Tier 3 sibling: the sibling's
    plan review passes, and the chain holds `plan-fix-unreviewed` and queues no execute; a pass
    that attests the blocked plan's own path advances."""
    w = plan_block_world(render, tmp_path / "sibling")
    try:
        w.tick()
        assert w.plans() == 1
        w.kill_workers()
        (w.out / SIBLING_REL).write_text(SIBLING)
        _fix_reports_planned(w, TIER3_PLAN.replace("tier: 3", "tier: 1"))
        w.tick(drain=False)
        reviews = [e for e in w.queued() if e["phase"] == "review"]
        assert reviews and reviews[0].get("repair_plan_path") == PLAN_REL, (w.queued(), w.reasons())
        # the queued plan review runs (supervised), reviews the sibling only, and passes
        w.d._queue_save(w.out, [e for e in w.d.queue_load(w.out) if e.get("branch") != RB])
        _pass_bound_review(w, reviews[0])
        assert w.record().get("plan_paths") == [SIBLING_REL], w.record().get("plan_paths")
        w.tick()
        assert "plan-fix-unreviewed" in w.reasons() and w.executes() == 0, w.reasons()
        assert not [e for e in w.queued() if e["phase"] == "execute"], w.queued()
    finally:
        w.close()
    w = plan_block_world(render, tmp_path / "own")
    try:
        w.tick()
        _fix_reports_planned(w, TIER3_PLAN + "\n## Failure modes\n\n- none found\n")
        w.tick(drain=False)
        [entry] = w.queued()
        w.d._queue_save(w.out, [e for e in w.d.queue_load(w.out) if e.get("branch") != RB])
        _pass_bound_review(w, entry)
        assert w.record().get("plan_paths") == [PLAN_REL]
        w.tick(drain=False)
        assert [e["phase"] for e in w.queued()] == ["execute"], (w.queued(), w.reasons())
    finally:
        w.close()


def _pass_bound_review(w, entry):
    """The queued plan review, run supervised with a passing Codex answer, carrying the entry's
    binding as the drain gives it (`start` with the entry's repair fields)."""
    assert w.stop() in (0, 2)
    fake_codex(w.tmp / "bin", result=PLAN_PASS)  # the same binary the variant names, outside the repo
    kw = {}
    if entry.get("repair_flag"):
        kw = {"_repair_flag": entry["repair_flag"], "_repair_plan_path": entry.get("repair_plan_path")}
    assert w.d.start(w.out, issue=7, phase="review", tier=3, branch=RB, title=None, dry_run=False,
                     plan_review=True, harness="codex", **kw) == 0
    rec = w.d._load_record(w.out, RB)[1]
    _wait(w.codex, w.d, rec, "completed")
    w.rec = rec
    assert w.d.handoff(w.out, RB) == 0


# --- code review r1 -------------------------------------------------------------------------------

def test_a_waiver_after_the_pass_does_not_clear_the_repaired_plan(render, tmp_path):
    """r1 finding 1: only a passing attestation of the repaired plan as it stands clears it — a
    `review-waived:` line committed after the bound review's pass never does."""
    w = plan_block_world(render, tmp_path)
    try:
        w.tick()
        _fix_reports_planned(w, TIER3_PLAN + "\n## Failure modes\n\n- none found\n")
        w.tick(drain=False)
        [entry] = w.queued()
        w.d._queue_save(w.out, [e for e in w.d.queue_load(w.out) if e.get("branch") != RB])
        _pass_bound_review(w, entry)
        waived = (w.out / PLAN_REL).read_text() + "\nreview-waived: the owner waived it later\n"
        w.commit(PLAN_REL, waived, "plan: waive")
        w.tick(drain=False)
        assert not [e for e in w.queued() if e["phase"] == "execute"], (w.queued(), w.reasons())
        assert "plan-fix-unreviewed" in w.reasons(), w.reasons()
    finally:
        w.close()


def test_repair_disarmed_inside_the_handoff_window_keeps_the_binding(render, tmp_path):
    """r1 finding 2: `autopilot.repair` turns off after the marked fix is redirected to plan
    review and before the stop: no plan review is queued without the binding; it holds."""
    w = plan_block_world(render, tmp_path)
    try:
        w.tick()
        _fix_reports_planned(w, TIER3_PLAN + "\n## Failure modes\n\n- none found\n")
        step = pytest.MonkeyPatch()
        real = w.d._chain_plan_gates

        def disarm_after(state):
            got = real(state)
            w.policy({})  # every autopilot flag off, `repair` too
            return got
        step.setattr(w.d, "_chain_plan_gates", disarm_after)
        w.tick(drain=False)
        step.undo()
        assert not [e for e in w.queued() if "repair_plan_path" not in e], w.queued()
        assert "plan-fix-unreviewed" in w.reasons(), w.reasons()
    finally:
        w.close()


def test_the_drain_reads_the_plan_review_cell_of_the_bound_review(render, tmp_path):
    """r1 finding 3: the queued plan review of a plan fix is judged on the `plan_review` cell
    `start` uses; a remote code-review cell does not hold it `repair-remote`."""
    w = plan_block_world(render, tmp_path)
    try:
        w.tick()
        _fix_reports_planned(w, TIER3_PLAN + "\n## Failure modes\n\n- none found\n")
        w.tick(drain=False)
        [entry] = w.queued()
        assert entry["phase"] == "review" and entry.get("plan_review") is True
        local = w.out / "docs/process/model-policy.local.json"
        data = json.loads(local.read_text())
        codex_cell = {"model": "gpt-6-sol", "harness": "codex"}
        plan_cell = {"model": "claude-opus-5"}  # the plan review stays on the local Claude route
        data["default"] = {"review": codex_cell, "plan_review": plan_cell}
        data["tiers"] = {t: {"review": codex_cell, "plan_review": plan_cell} for t in ("0", "1", "2", "3")}
        local.write_text(json.dumps(data))
        (w.out / w.d.CODEX_LOCAL_POLICY).write_text(json.dumps({"phases": {"review": {"remote": True}}}))
        exclude = Path(_git(w.out, "rev-parse", "--git-common-dir").stdout.strip())
        exclude = (exclude if exclude.is_absolute() else w.out / exclude) / "info" / "exclude"
        with open(exclude, "a", encoding="utf-8") as fh:
            fh.write(w.d.CODEX_LOCAL_POLICY + "\n")
        assert w.d._review_repair_remote(w.out, {"phase": "review", "tier": 3}) is not None  # the code cell
        w.tick()
        assert "repair-remote" not in w.reasons() and w.reviews() == 1, (w.reasons(), w.lines())
    finally:
        w.close()


def test_a_staged_plan_fix_holds_at_the_umbrella_cap(render, tmp_path):
    """r1 finding 4: the part's `rounds=` drops to 1 after the round-1 fix is staged: the drain
    holds `round-cap`, launches nothing and consumes nothing more."""
    w = plan_block_world(render, tmp_path)
    try:
        w.tick(drain=False)
        assert len(w.queued()) == 1 and len(w.repairs()) == 1
        _part(w, 1)
        w.tick()
        assert w.plans() == 0 and w.holds("round-cap") and len(w.repairs()) == 1, w.reasons()
    finally:
        w.close()


# --- code review r2 -------------------------------------------------------------------------------

def test_bound_plan_review_with_rated_refute_queues_execute(render, tmp_path):
    """r2 finding 1: the bound review's pass stands when the plan only gained an evidence record
    after its reviewed head (a rated REFUTE line riding the attestation) — the base's own
    records-only rule, so the chain queues execute."""
    w = plan_block_world(render, tmp_path)
    try:
        w.tick()
        _fix_reports_planned(w, TIER3_PLAN + "\n## Failure modes\n\n- none found\n")
        w.tick(drain=False)
        [entry] = w.queued()
        w.d._queue_save(w.out, [e for e in w.d.queue_load(w.out) if e.get("branch") != RB])
        _pass_bound_review(w, entry)
        refuted = (w.out / PLAN_REL).read_text() + "\nREFUTE work=7 round=1: survives: one constant, no reader\n"
        w.commit(PLAN_REL, refuted, "docs: refute record")
        assert w.d.plan_review_state(w.out, w.out, RB)[1] is True  # the base still counts the pass
        w.tick(drain=False)
        assert [e["phase"] for e in w.queued()] == ["execute"], (w.queued(), w.reasons())
    finally:
        w.close()
