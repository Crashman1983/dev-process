"""Stream C (carry) of the Codex-complete release: the steward's harness, model and effort
survive the hand-overs from a record (`autopilot.carry`, requires `autopilot.repair`), and
`start`/`queue add` take `--model`/`--effort` for one author start.

Real records, a real queue, the real handoff step and drain, and real `start`s with a fake
worker command (each launch appends one line: phase, model, effort, argv). The chain's
judges are pinned to the advance each case names; everything after the judgement runs as
in production. The steward's harness in the end-to-end cases is the Antigravity variant
on the fake command (a Codex start is supervised: its argv is shown by dry runs)."""
import json
import time
from pathlib import Path

import pytest

from test_dispatch import _fake_command, _load_dispatch, _repo
from test_dispatch_codex import review_repo as review_repo  # noqa: F401  (AC-15's fallback)

FAKE_LINE = ('echo "$PROCESS_PHASE|$PROCESS_MODEL|$PROCESS_EFFORT|$(printf \'%s \' "$@" | tr \'\\n\' \' \' | cut -c1-200)"'
             ' >> {launches}\nexit 0\n')
AGY = "antigravity"


class Lab:
    def __init__(self, d, out, launches, mp):
        self.d, self.out, self.launches, self.mp = d, out, launches, mp
        self.real_drain = d.drain

    # --- policy ---------------------------------------------------------------------------
    def policy(self, autopilot: dict | None = None, **extra) -> None:
        body = {**extra, **({"autopilot": autopilot} if autopilot is not None else {})}
        (self.out / self.d.LOCAL_POLICY).write_text(json.dumps(body))

    def arm(self, **flags) -> None:
        self.policy({"repair": True, "carry": True, **flags})

    # --- starts ---------------------------------------------------------------------------
    def start(self, phase: str, **kw):
        """rc, or the exception's repr: an unknown keyword or flag is a red assertion, not an error."""
        tier = kw.pop("tier", 2)
        try:
            return self.d.start(self.out, issue=5, phase=phase, tier=tier, branch="b5", title=None,
                                dry_run=kw.pop("dry_run", False), **kw)
        except (SystemExit, TypeError) as exc:
            return repr(exc)

    def rec(self) -> dict | None:
        found = self.d._load_record(self.out, "b5")
        return found[1] if found else None

    def report(self, state: str) -> None:
        time.sleep(1.1)  # the report is newer than the record's start
        rec = self.rec() or {}
        self.d._report.write_report(self.out, state, issue=5, note="", worker="b5",
                                    **({"model": rec["model"]} if rec.get("model") else {}))

    # --- the chain ------------------------------------------------------------------------
    def tick(self, judge: str | None = None, advance=None):
        """One chain run with the named judge pinned to `advance`; the drain is not run."""
        with pytest.MonkeyPatch.context() as mp:
            if judge is not None:
                mp.setattr(self.d, judge, lambda _ctx: advance)
            mp.setattr(self.d, "drain", lambda *_a, **_k: 0)
            try:
                return self.d.chain(self.out)
            except SystemExit as exc:
                return repr(exc)

    def drain(self):
        try:
            return self.real_drain(self.out)
        except SystemExit as exc:
            return repr(exc)
        finally:
            time.sleep(0.3)  # the fake worker writes its line asynchronously

    def queued(self) -> list[dict]:
        try:
            return [e for e in self.d.queue_load(self.out) if e.get("branch") == "b5"]
        except Exception as exc:  # noqa: BLE001
            return [{"unreadable": repr(exc)}]

    def lines(self) -> list[dict]:
        if not self.launches.exists():
            return []
        out = []
        for ln in self.launches.read_text().splitlines():
            phase, model, effort, argv = ln.split("|", 3)
            out.append({"phase": phase, "model": model, "effort": effort, "argv": argv})
        return out

    def last(self, phase: str) -> dict:
        deadline = time.monotonic() + 15  # the detached fake worker writes its line asynchronously
        while True:
            found = [ln for ln in self.lines() if ln["phase"] == phase]
            if found or time.monotonic() > deadline:
                return found[-1] if found else {}
            time.sleep(0.1)


@pytest.fixture
def lab(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "h", "modules": {}})
    _repo(out)
    launches = tmp_path / "launches"
    _fake_command(out, FAKE_LINE.format(launches=launches))
    fake = out.parent / "fake-session.sh"
    command = f"{fake} --model {{model}} {{prompt}}"
    (out / "docs/process/model-policy.antigravity.local.json").write_text(json.dumps({
        "command": command,
        "phases": {p: {"runner": "detached", "command": command}
                   for p in ("brainstorm", "plan", "execute", "review")}}))
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("\n/docs/process/*.local.json\n")
    d = _load_dispatch(out)
    monkeypatch.setattr(d, "route_review", lambda *_a, **_k: None)  # a review runs the base policy
    monkeypatch.setattr(d, "plan_gates", lambda *_a, **_k: None)
    return Lab(d, out, launches, monkeypatch)


CARRY = {"harness": AGY, "model": None, "effort": None}


def _veto(oq, n: int = 1):
    vetoes = tuple(oq.Veto(f"{i:010x}", "docs/plan.md", "plan", "A", "Which order?", f"not that, take {i}",
                           "2026-12-20") for i in range(1, n + 1))
    return oq.VetoState("plan", vetoes, False, True)


def _vetoing(lab, mp, n: int = 1):
    """The owner vetoes the plan: the controller's row selects it, the drain's check reads it."""
    oq = lab.d._owner_questions()
    mp.setattr(lab.d, "open_owner_veto", lambda *_a, **_k: True)
    mp.setattr(oq, "veto_state", lambda *_a, **_k: _veto(oq, n))
    return oq


def _plan_to_review(lab, **plan_kw):
    """Armed: the steward's plan, then its plan review queued (not drained)."""
    assert lab.start("plan", **({"harness": AGY} | plan_kw)) == 0
    lab.report("planned")
    lab.tick("judge_planned", lab.d.Advance("review", True))


def _agy_model(lab, phase: str) -> str:
    return lab.d.cell_for(lab.d.load_policy(lab.out, harness=AGY), 2, phase).model


def _base_model(lab, phase: str) -> str:
    return lab.d.cell_for(lab.d.load_policy(lab.out), 2, phase).model


# --- C1: the carry along plan → plan review → execute -----------------------------------------

def test_steward_harness_survives_plan_review_to_execute(lab):
    """AC-1"""
    d = lab.d
    lab.arm()
    assert lab.start("plan", harness=AGY) == 0
    assert lab.rec().get("carry") == CARRY
    lab.report("planned")
    lab.tick("judge_planned", d.Advance("review", True))
    [review] = lab.queued()
    assert review.get("carry") == CARRY
    assert "harness" not in review  # the review keeps its route
    assert lab.drain() == 0
    rev = lab.rec()
    assert rev["phase"] == "review" and rev.get("harness") is None, rev
    assert lab.last("review")["model"] == _base_model(lab, "plan_review")
    assert rev.get("carry") == CARRY and "carried" not in rev  # copied, never applied
    lab.report("review-pass")
    lab.tick("judge_plan_review", d.Advance("execute"))
    [execute] = lab.queued()
    assert execute["phase"] == "execute" and execute.get("carry") == CARRY
    assert "harness" not in execute  # never in the plain fields
    assert lab.drain() == 0
    ex = lab.rec()
    assert ex["phase"] == "execute" and ex.get("harness") == AGY and ex.get("harness_source") == "carry", ex
    assert ex.get("carried") is True and ex.get("carry") == CARRY
    assert lab.last("execute")["model"] == _agy_model(lab, "execute")


def test_lens_harness_never_becomes_the_author_harness(lab, monkeypatch):
    """AC-2: the author chose `claude`; the second lens runs on another harness and passes."""
    d = lab.d
    lab.arm()
    monkeypatch.setattr(d, "lens_changed", lambda *_a, **_k: [])
    monkeypatch.setattr(d, "plan_blobs", lambda _r, _ref, paths: {p: "b" * 40 for p in paths})
    _plan_to_review(lab, harness="claude")
    assert lab.drain() == 0
    lab.report("review-pass")
    lens = {"harness": AGY, "plan_blobs": {"docs/plan.md": "b" * 40}}
    lab.tick("judge_plan_review", d.Advance("review", True, lens))
    [queued_lens] = lab.queued()
    assert queued_lens.get("harness") == AGY and queued_lens.get("carry", {}).get("harness") == "claude"
    assert lab.drain() == 0
    lens_rec = lab.rec()
    assert lens_rec.get("lens") and lens_rec.get("harness") == AGY  # the lens runs on its own harness
    assert lens_rec.get("carry", {}).get("harness") == "claude"  # the author's choice, never the lens's
    lab.report("review-pass")
    lab.tick("judge_plan_review", d.Advance("execute"))
    assert lab.drain() == 0
    ex = lab.rec()
    assert ex["phase"] == "execute" and ex.get("harness") == "claude" and ex.get("harness_source") == "carry"
    assert lab.last("execute")["model"] == _base_model(lab, "execute")


# --- C1: the returns from a record -----------------------------------------------------------

def test_veto_during_plan_review_returns_to_author_harness(lab, monkeypatch):
    """AC-3"""
    lab.arm()
    _plan_to_review(lab)
    assert lab.drain() == 0 and lab.rec()["phase"] == "review"
    _vetoing(lab, monkeypatch)
    lab.tick()  # the controller's owner-veto row: `_requeue_handoff` from the review record
    [rework] = lab.queued()
    assert rework["phase"] == "plan" and "harness" not in rework and rework.get("carry") == CARRY
    assert lab.drain() == 0
    plan = lab.rec()
    assert plan["phase"] == "plan" and plan.get("harness") == AGY and plan.get("harness_source") == "carry", plan
    assert lab.last("plan")["model"] == _agy_model(lab, "plan")


def test_veto_replacing_queued_lens_uses_author_harness(lab, monkeypatch):
    """AC-4: the lens is queued with its own harness; the veto lands before the drain."""
    d = lab.d
    lab.arm()
    monkeypatch.setattr(d, "lens_changed", lambda *_a, **_k: [])
    _plan_to_review(lab)
    assert lab.drain() == 0
    lab.report("review-pass")
    lab.tick("judge_plan_review", d.Advance("review", True, {"harness": "claude",
                                                            "plan_blobs": {"docs/plan.md": "b" * 40}}))
    [lens] = lab.queued()
    assert lens.get("lens") and lens.get("harness") == "claude"
    oq = d._owner_questions()
    monkeypatch.setattr(oq, "veto_state", lambda *_a, **_k: _veto(oq))
    lab.drain()  # the gate replaces the lens by the veto's rework (held this pass)
    [rework] = lab.queued()
    assert rework["phase"] == "plan" and "lens" not in rework and "harness" not in rework
    assert rework.get("carry") == CARRY
    assert lab.drain() == 0
    plan = lab.rec()
    assert plan["phase"] == "plan" and plan.get("harness") == AGY and plan.get("harness_source") == "carry", plan


def test_second_veto_preserves_return_carry(lab, monkeypatch):
    """AC-5: a second veto replaces the first return before the drain; the carry stays."""
    d = lab.d
    lab.arm()
    _plan_to_review(lab)
    assert lab.drain() == 0
    oq = _vetoing(lab, monkeypatch)
    lab.tick()
    [first] = lab.queued()
    assert first.get("carry") == CARRY
    monkeypatch.setattr(oq, "veto_state", lambda *_a, **_k: _veto(oq, 2))
    lab.drain()
    [combined] = lab.queued()
    assert combined["brief"] == oq.return_brief(_veto(oq, 2).vetoes) != first["brief"]
    assert combined.get("carry") == CARRY
    assert lab.drain() == 0
    plan = lab.rec()
    assert plan["phase"] == "plan" and plan.get("harness") == AGY and plan.get("harness_source") == "carry", plan
    assert d.queue_load(lab.out) == []


def test_no_record_veto_is_not_carried(lab, monkeypatch):
    """AC-6 [no-base]: the veto return with no record left is queued fresh, as on the base."""
    d = lab.d
    lab.arm()
    assert lab.start("plan", harness=AGY) == 0
    assert d._stop(lab.out, "b5", force=True, keep_report=True) == 0 and lab.rec() is None
    oq = d._owner_questions()
    monkeypatch.setattr(d, "issues_of", lambda *_a, **_k: {5})
    proceeded = oq.QLine("proceeded", "0000000001", 1, "raw", "2026-12-20", True, "plan", "A", "", "Which order?")
    wt = d._worktrees(lab.out)["b5"]
    oq._enqueue_return_locked(lab.out, "b5", wt, "0000000001", proceeded, "not that", "docs/plan.md",
                              "2026-12-20", locked=True)
    [rework] = lab.queued()
    assert rework["phase"] == "plan" and "carry" not in rework and "harness" not in rework
    monkeypatch.setattr(oq, "veto_state", lambda *_a, **_k: False)
    assert lab.drain() == 0
    plan = lab.rec()
    assert plan.get("harness") is None and plan.get("harness_source") == "base" and "carried" not in plan
    assert lab.last("plan")["model"] == _base_model(lab, "plan")


class Kill(BaseException):
    """A controller death at this point: no handler on the path writes state for it."""


def test_retried_plan_handoff_preserves_author_harness(lab, monkeypatch):
    """AC-7: the controller dies after saving the review entry, before retiring the plan."""
    d = lab.d
    lab.arm()
    assert lab.start("plan", harness=AGY) == 0
    lab.report("planned")
    real_stop = d._stop
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(d, "_stop", lambda *_a, **_k: (_ for _ in ()).throw(Kill("after the entry")))
        with pytest.raises(Kill):
            lab.tick("judge_planned", d.Advance("review", True))
    assert d._stop is real_stop and lab.rec()["phase"] == "plan"  # the source stands
    [saved] = lab.queued()
    lab.tick("judge_planned", d.Advance("review", True))  # the retry reuses the saved entry
    [again] = lab.queued()
    assert again == saved and again.get("carry") == CARRY
    assert lab.drain() == 0
    assert [ln["phase"] for ln in lab.lines()].count("review") == 1
    lab.report("review-pass")
    lab.tick("judge_plan_review", d.Advance("execute"))
    assert lab.drain() == 0
    ex = lab.rec()
    assert ex["phase"] == "execute" and ex.get("harness") == AGY and ex.get("harness_source") == "carry", ex


# --- C1: the fix after a code-review block ---------------------------------------------------

def _blocked_review(lab, monkeypatch):
    """A code review of the carried work, reported blocked, its block proven."""
    d = lab.d
    assert lab.start("review", carry=CARRY) == 0
    attest = d._out(lab.out, "rev-parse", "HEAD")
    proof = {"attest": attest, "reviewed": attest, "line": "REVIEW work=5 verdict=block", "fields": {}}
    monkeypatch.setattr(d, "_review_block_proof", lambda *_a, **_k: ("", "", proof))
    monkeypatch.setattr(d, "review_block_due", lambda *_a, **_k: True)  # a supervised review's own block
    lab.report("blocked")


def test_review_block_fix_carries_only_on_a_local_route(lab, monkeypatch):
    """AC-8"""
    d = lab.d
    lab.arm(repair_review=True)
    _blocked_review(lab, monkeypatch)
    assert lab.rec().get("carry") == CARRY
    lab.tick("judge_review_blocked", d.Advance(phase="execute", effect="review_block_fix"))
    [fix] = lab.queued()
    assert fix.get("fix") is True and fix.get("repair_flag") == "repair_review"
    assert fix.get("carry") == CARRY and "harness" not in fix
    monkeypatch.setattr(d, "_standing_review", lambda *_a, **_k: (None, False))
    monkeypatch.setattr(d, "_train_fix_pin", lambda *_a, **_k: None)  # the pin reads origin, absent here
    monkeypatch.setattr(d, "_the_train_drop", lambda *_a, **_k: True)  # the proven block is the review's own line
    said = []
    real_start = d.start
    monkeypatch.setattr(d, "start", lambda *a, **k: said.append(k) or real_start(*a, **k))
    lab.drain()
    assert said and said[-1].get("carry") == CARRY, said
    ex = lab.rec()
    assert ex["phase"] == "execute" and ex.get("harness") == AGY and ex.get("harness_source") == "carry", ex
    # a remote base route: the judge holds `repair-remote` as on the base
    lab.arm(repair_review=True)
    lab.policy({"repair": True, "carry": True, "repair_review": True},
               phases={"execute": {"remote": True}})
    assert "remote" in (d._review_repair_remote(lab.out, {"tier": 2}) or "")
    # a remote base route, or a carried harness whose route is remote: the carry is not applied
    for local_remote, agy_remote in ((True, False), (False, True)):
        lab.policy({"repair": True, "carry": True, "repair_review": True},
                   **({"phases": {"execute": {"remote": True}}} if local_remote else {}))
        agy = lab.out / "docs/process/model-policy.antigravity.local.json"
        body = json.loads(agy.read_text())
        body["phases"]["execute"]["remote"] = agy_remote
        agy.write_text(json.dumps(body))
        argv = _dry_argv(lab, "execute", carry=CARRY)
        assert _base_model(lab, "execute") in argv and _agy_model(lab, "execute") not in argv, argv


def _dry_argv(lab, phase: str, capsys=None, **kw) -> str:
    """The `would start` lines of a dry run ('' and the refusal when it did not start)."""
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = lab.start(phase, dry_run=True, **kw)
    text = out.getvalue()
    if rc != 0:
        return f"rc={rc} {err.getvalue()}"
    at = text.find("dispatch: would start")
    return text[at:] if at >= 0 else f"no argv: {text}"


# --- C1: the flag and the veto gate ----------------------------------------------------------

def test_carry_requires_repair(lab):
    """AC-9"""
    d = lab.d
    lab.policy({"carry": True})
    try:
        d.load_policy(lab.out)
        said = "loaded"
    except SystemExit as exc:
        said = str(exc)
    assert "`autopilot.carry` requires `autopilot.repair`" in said
    lab.arm()
    try:
        armed = d.load_policy(lab.out)["autopilot"]
    except SystemExit as exc:
        armed = str(exc)
    assert armed == {"repair": True, "carry": True}
    assert "carry" in d.AUTOPILOT_FLAGS


def test_carry_never_picks_a_reviewer(lab, monkeypatch):
    """AC-10 [no-base]: plan review, second lens and code review pick the same harness, class
    and argv, armed with a carry or unarmed without one."""
    d = lab.d
    monkeypatch.setattr(d, "lens_changed", lambda *_a, **_k: [])
    lens = {"harness": AGY, "plan_blobs": {"docs/plan.md": "b" * 40}}
    cases = ({"plan_review": True}, {"plan_review": True, "lens": lens, "harness": AGY}, {})
    lab.policy({"repair": True})
    base = [_dry_argv(lab, "review", **kw) for kw in cases]
    lab.arm()
    carried = [_dry_argv(lab, "review", carry={"harness": "claude", "model": "claude-haiku-5", "effort": "low"},
                         **kw) for kw in cases]
    assert carried == base and all(a.startswith("dispatch: would start") for a in base), (base, carried)


# --- C2: the overrides -----------------------------------------------------------------------

def _effort_command(lab, extra: str = "") -> None:
    fake = lab.out.parent / "fake-session.sh"
    lab.policy(None, command=f"{fake} --model {{model}} --effort {{effort}}{extra} {{prompt}}")


def test_override_on_an_author_phase(lab, capsys):
    """AC-11: shown in the argv, named `override` on the record."""
    d = lab.d
    _effort_command(lab)
    try:
        rc = d.main(["--root", str(lab.out), "start", "--issue", "5", "--phase", "execute", "--tier", "2",
                     "--branch", "b5", "--dry-run", "--model", "claude-opus-5", "--effort", "high"])
    except SystemExit as exc:
        rc = exc.code
    said = capsys.readouterr()
    assert rc == 0, said.err
    assert "'--model', 'claude-opus-5', '--effort', 'high'" in said.out
    assert "model override" in said.out and "effort override" in said.out
    assert lab.start("execute", model="claude-opus-5", effort="high") == 0
    rec = lab.rec()
    assert rec["model"] == "claude-opus-5" and rec["effort"] == "high"
    assert rec.get("model_source") == "override" and rec.get("effort_source") == "override"
    assert lab.last("execute")["model"] == "claude-opus-5" and lab.last("execute")["effort"] == "high"


def test_override_refusals(lab, capsys):
    """AC-11: rc 2 and nothing spawned."""
    _effort_command(lab)
    cases = (("review", {"model": "claude-opus-5"}, "never reaches a review"),
             ("review", {"plan_review": True, "effort": "high"}, "never reaches a review"),
             ("execute", {"model": "gpt-unknown"}, "claude-opus-5"),  # the refusal lists the allowed models
             ("execute", {"effort": "turbo"}, "minimal"))
    for phase, kw, words in cases:
        assert lab.start(phase, **kw) == 2, (phase, kw)
        assert words in capsys.readouterr().err, (phase, kw)
    fake = lab.out.parent / "fake-session.sh"
    lab.policy(None, command=f"{fake} --model {{model}} {{prompt}}")
    assert lab.start("execute", effort="high") == 2
    assert "{effort}" in capsys.readouterr().err
    assert lab.rec() is None and lab.lines() == []


def test_overrides_travel_to_execute_not_review(lab):
    """AC-12: armed, the plan's overrides reach the execute after the pass, never the review."""
    d = lab.d
    fake = lab.out.parent / "fake-session.sh"
    lab.policy({"repair": True, "carry": True}, command=f"{fake} --model {{model}} --effort {{effort}} {{prompt}}")
    assert lab.start("plan", model="claude-opus-5", effort="high") == 0
    assert lab.rec().get("carry") == {"harness": None, "model": "claude-opus-5", "effort": "high"}
    lab.report("planned")
    lab.tick("judge_planned", d.Advance("review", True))
    assert lab.drain() == 0
    review = lab.last("review")
    assert review["model"] == _base_model(lab, "plan_review") and "claude-opus-5 --effort high" not in review["argv"]
    assert "--effort high" not in review["argv"]
    lab.report("review-pass")
    lab.tick("judge_plan_review", d.Advance("execute"))
    assert lab.drain() == 0
    ex = lab.rec()
    assert ex["model"] == "claude-opus-5" and ex["effort"] == "high", ex
    assert ex.get("model_source") == "carry" and ex.get("effort_source") == "carry"
    assert "--model claude-opus-5 --effort high" in lab.last("execute")["argv"]


def test_codex_override_passes_the_argv_owner(render, tmp_path, monkeypatch, capsys):
    """AC-13"""
    import sys as _sys

    from test_dispatch_codex import MODULES, _start_env, fake_codex
    from test_dispatch_codex_carry import _argv, _variant
    out = render(tmp_path / "t", {"project_name": "d", "modules": {"telemetry": True}})
    _repo(out)
    path = str(out / "scripts/process")
    _sys.path.insert(0, path)
    for name in MODULES:
        _sys.modules.pop(name, None)
    try:
        import importlib
        d, codex = importlib.import_module("dispatch"), importlib.import_module("_dispatch_codex")
        binary = fake_codex(tmp_path / "bin", models=("gpt-6-sol", "gpt-6-neon"))
        _start_env(d, out, monkeypatch, tmp_path)
        for placeholder, isolation in ((True, False), (False, True), (True, True)):
            _variant(out, binary, placeholder=placeholder)
            v = json.loads((out / "docs/process/model-policy.codex.json").read_text())
            v["tiers"]["2"]["review"] = "gpt-6-neon"  # another model the variant names
            (out / "docs/process/model-policy.codex.json").write_text(json.dumps(v))
            (out / d.LOCAL_POLICY).write_text(json.dumps({"autopilot": {"codex_isolation": isolation}}))
            (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"effort_defaults": {"execute": "low"}}))
            try:
                rc = d.start(out, issue=7, phase="execute", tier=2, branch="7-x", title=None, dry_run=True,
                             harness="codex", model="gpt-6-neon", effort="high")
            except (SystemExit, TypeError) as exc:
                rc = repr(exc)
            said = capsys.readouterr()
            assert rc == 0, (placeholder, isolation, rc, said.err)
            argv = _argv(said.out)
            assert ["--model", "gpt-6-neon"] == argv[argv.index("--model"):argv.index("--model") + 2]
            assert [a for a in argv if "model_reasoning_effort" in a] == ["model_reasoning_effort=high"], argv
            codex.executable([*argv[:-1], "PROMPT"], "gpt-6-neon", "execute", "high", preview=True,
                             isolated=isolation)
    finally:
        _sys.path.remove(path)
        for name in MODULES:
            _sys.modules.pop(name, None)


def _claude_bin(lab) -> Path:
    cli = lab.out.parent / "bin" / "claude"
    cli.parent.mkdir(exist_ok=True)
    cli.write_text("#!/bin/sh\n" + FAKE_LINE.format(launches=lab.launches))
    cli.chmod(0o755)
    return cli


def test_model_override_refuses_hardcoded_claude_model(lab, capsys):
    """AC-17"""
    cli = _claude_bin(lab)
    lab.policy(None, command=f"{cli} --model claude-opus-5 -p {{prompt}}")
    assert lab.start("execute", model="claude-haiku-5") == 2
    assert "--model" in capsys.readouterr().err and lab.lines() == [] and lab.rec() is None
    lab.policy(None, command=f"{cli} --model {{model}} --effort {{effort}} -p {{prompt}}")
    assert lab.start("execute", model="claude-haiku-5", effort="max") == 0
    line = lab.last("execute")
    assert (line["model"], line["effort"]) == ("claude-haiku-5", "max")
    assert "--model claude-haiku-5 --effort max -p" in line["argv"]


def test_effort_override_refuses_placeholder_outside_claude_effort_flag(lab, capsys):
    """AC-18"""
    cli = _claude_bin(lab)
    lab.policy(None, command=f"{cli} --model {{model}} --effort=low -p '{{prompt}} {{effort}}'")
    assert lab.start("execute", effort="high") == 2
    assert "{effort}" in capsys.readouterr().err
    lab.policy(None, command=f"{cli} --model {{model}} --effort {{effort}} --effort=low -p {{prompt}}")
    assert lab.start("execute", effort="high") == 2
    capsys.readouterr()
    assert lab.lines() == [] and lab.rec() is None


def test_model_override_refuses_a_second_model_literal(lab, capsys):
    """AC-18, the model part"""
    cli = _claude_bin(lab)
    for command in (f"{cli} --model {{model}} --model=claude-opus-5 -p {{prompt}}",
                    f"{cli} --model {{model}} -p '{{prompt}} {{model}}'",
                    f"{cli} --model={{model}} -p {{prompt}}"):
        lab.policy(None, command=command)
        assert lab.start("execute", model="claude-haiku-5") == 2, command
        assert "{model}" in capsys.readouterr().err, command
    assert lab.lines() == [] and lab.rec() is None


def test_enqueue_refuses_overrides_and_reads_legacy_intents(lab, capsys):
    """AC-19"""
    d = lab.d
    _effort_command(lab)
    for extra in (["--model", "claude-opus-5"], ["--effort", "high"],
                  ["--model", "claude-opus-5", "--dry-run"], ["--effort", "high", "--dry-run"]):
        try:
            rc = d.main(["--root", str(lab.out), "start", "--issue", "5", "--phase", "execute", "--tier", "2",
                         "--branch", "b5", "--enqueue", *extra])
        except SystemExit as exc:
            rc = exc.code
        err = capsys.readouterr().err
        assert rc == 2 and "--enqueue" in err and "not deferred" in err, err
        assert d.queue_load(lab.out) == []
    # an intent the base queued (its payload is `_START_INPUTS`, unchanged) still drains
    payload = {name: None for name in d._START_INPUTS}
    payload.update({k: False for k in d._INTENT_BOOLS})
    payload.update(issue=5, phase="execute", tier=2, branch="b5", refs=[])
    assert d._enqueue_start(lab.out, payload) == 0
    assert d.drain(lab.out, queued_starts=True) == 0
    time.sleep(0.3)
    assert lab.rec()["phase"] == "execute" and "model_source" not in lab.rec()


def test_disarming_carry_before_drain_uses_base_argv(lab):
    """AC-20"""
    d = lab.d
    lab.arm()
    assert lab.start("review", plan_review=True, carry=CARRY) == 0
    lab.report("review-pass")
    lab.tick("judge_plan_review", d.Advance("execute"))
    [execute] = lab.queued()
    assert execute.get("carry") == CARRY
    lab.policy({"repair": True})  # the steward disarms the carry; repair stays armed
    assert lab.drain() == 0
    ex = lab.rec()
    assert ex["phase"] == "execute" and ex.get("harness") is None and ex.get("harness_source") == "base"
    assert "carried" not in ex and "carry" not in ex
    assert lab.last("execute")["model"] == _base_model(lab, "execute")


def test_disarming_after_carried_execute_restores_base_veto_argv(lab, monkeypatch):
    """AC-21"""
    d = lab.d
    lab.arm()
    assert lab.start("plan", carry=CARRY) == 0  # a carried plan: its successor's plain harness is the base's
    lab.report("planned")
    lab.tick("judge_planned", d.Advance("execute"))
    assert "harness" not in lab.queued()[0]
    assert lab.drain() == 0
    ex = lab.rec()
    assert ex.get("harness") == AGY and ex.get("harness_source") == "carry"
    lab.policy({"repair": True})
    _vetoing(lab, monkeypatch)
    lab.tick()
    [rework] = lab.queued()
    assert rework["phase"] == "plan" and "harness" not in rework  # `carried_harness` ignores source `carry`
    assert d.carried_harness(ex, "plan") is None
    assert lab.drain() == 0
    plan = lab.rec()
    assert plan.get("harness") is None and plan.get("harness_source") == "base"
    assert lab.last("plan")["model"] == _base_model(lab, "plan")


def test_stale_lens_with_queued_plain_review_preserves_carry(lab, monkeypatch):
    """AC-22: the same branch, the kept row has no carry: it gets the lens's."""
    lab.arm()
    started = _stale_lens_queue(lab, monkeypatch, kept={"branch": "b5"})
    assert [k.get("carry") for k in started] == [CARRY], started


def test_stale_lens_does_not_transfer_carry_to_another_branch(lab, monkeypatch, capsys):
    """AC-22: another branch, or a different carry: both rows stay, the kept row unchanged."""
    lab.arm()
    other = {"harness": "claude", "model": None, "effort": None}
    for kept in ({"branch": "b6"}, {"branch": "b5", "carry": other}):
        started = _stale_lens_queue(lab, monkeypatch, kept=kept)
        err = capsys.readouterr().err
        # the kept row starts unchanged; the lens's replacement stays queued with its carry
        assert [(k["branch"], k.get("carry")) for k in started] == [(kept["branch"], kept.get("carry"))], started
        left = [(e["branch"], e.get("carry"), bool(e.get("lens"))) for e in lab.d.queue_load(lab.out)]
        assert left == [("b5", CARRY, False)], (kept, left)
        assert "carry" in err and "both rows stay" in err, err


def _stale_lens_queue(lab, monkeypatch, *, kept: dict) -> list[dict]:
    """A stale lens with the carry, then a matching plain plan review; the starts the drain makes."""
    d = lab.d
    lens = {"issue": 5, "phase": "review", "tier": 2, "branch": "b5", "plan_review": True, "harness": AGY,
            "lens": {"harness": AGY, "plan_blobs": {"docs/plan.md": "b" * 40}}, "carry": CARRY}
    plain = {"issue": 5, "phase": "review", "tier": 2, "plan_review": True, **kept}
    d._queue_save(lab.out, [lens, plain])
    monkeypatch.setattr(d, "lens_changed", lambda *_a, **_k: ["docs/plan.md"])
    monkeypatch.setattr(d, "_unbound_veto", lambda *_a, **_k: None)
    started: list[dict] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(d, "start", lambda *_a, **k: started.append(k) or 0)
        lab.drain()
    return started


def test_train_drop_fix_is_not_carried(lab, monkeypatch):
    """AC-23 [no-base]: the fix a train drop queues from its offer starts as on the base."""
    import inspect
    d = lab.d
    lab.arm()
    source = inspect.getsource(d)
    at = source.index('ok = queue_add(root, issue=off["issue"], phase="execute"')
    call = source[at:source.index(")", source.index("drop_report=", at))]
    assert "carry" not in call  # the drop's fix is queued from the offer, never from a record
    d.queue_add(lab.out, issue=5, phase="execute", tier=2, branch="b5", fix=True, launch_id="c" * 32,
                source={"started": 1, "phase": "review"}, train_fix={"offer_id": "c" * 32, "oid": "d" * 40})
    [fix] = lab.queued()
    assert "carry" not in fix


def test_class_is_not_carried(lab):
    """AC-24"""
    d = lab.d
    lab.arm()
    assert lab.start("plan", harness=AGY, cls="mechanical") == 0
    rec = lab.rec()
    assert rec.get("carry") == CARRY and set(rec["carry"]) == {"harness", "model", "effort"}
    lab.report("planned")
    lab.tick("judge_planned", d.Advance("execute"))
    [execute] = lab.queued()
    assert execute.get("cls") == "mechanical" and execute.get("carry") == CARRY
    base = {"issue": 5, "phase": "execute", "tier": 2, "branch": "b5"}
    assert d._valid_entry({**base, "carry": {**CARRY, "cls": "design"}}) is None
    assert d._valid_entry({**base, "carry": CARRY}) == {**base, "carry": CARRY}
    for bad in ({"harness": "nope", "model": None, "effort": None}, {"harness": None, "model": "", "effort": None},
                {"harness": None, "model": None, "effort": "turbo"}, {"harness": AGY}, "codex"):
        assert d._valid_entry({**base, "carry": bad}) is None, bad


def test_carried_successor_keeps_veto_recheck(lab, monkeypatch):
    """AC-14: the veto lands after the drain's gate; the pre-spawn recheck refuses the carried start."""
    d = lab.d
    lab.arm()
    assert lab.start("plan", carry=CARRY) == 0
    lab.report("planned")
    lab.tick("judge_planned", d.Advance("execute"))
    [execute] = lab.queued()
    assert execute.get("carry") == CARRY and "harness" not in execute
    before = len(lab.lines())
    real_verdict = d._launch_verdict
    calls = []

    def verdict(root, e):
        calls.append(e["phase"])
        return real_verdict(root, e) if len(calls) == 1 else ("owner-veto", "a veto landed after the gate", None)
    raised = []
    real_launch = d.launch

    def launch(root, spec):
        try:
            return real_launch(root, spec)
        except d._LaunchVetoed:
            raised.append(spec.rec.get("carried"))
            raise
    monkeypatch.setattr(d, "_launch_verdict", verdict)
    monkeypatch.setattr(d, "launch", launch)
    lab.drain()
    assert raised == [True]  # the carried start reached the recheck inside `launch()`
    assert len(lab.lines()) == before and lab.rec() is None
    assert [e["phase"] for e in lab.queued()] == ["execute"]  # held, not dropped


def test_rerouted_and_fallback_reviews_keep_the_carry(lab, monkeypatch, capsys):
    """AC-15, the re-route: the routed provider refuses at launch; the re-routed review keeps
    the author's carry, and a veto from it returns to the author's harness."""
    d = lab.d
    lab.arm()
    routes = []

    def route(*_a, exclude=(), **_k):
        routes.append(tuple(exclude))
        if "codex" in exclude:
            return None
        return {"preferred": "codex", "chosen": "codex", "reason": "first", "author_models": [], "skips": []}
    monkeypatch.setattr(d, "route_review", route)
    (lab.out / d.CODEX_LOCAL_POLICY).write_text(json.dumps(
        {"command": "/nonexistent/codex exec --model {model} --sandbox workspace-write {prompt}",
         "phases": {"review": {"command": "/nonexistent/codex exec --model {model} --sandbox read-only {prompt}"}}}))
    assert lab.start("review", carry=CARRY) == 0
    err = capsys.readouterr()
    assert "routing on" in err.out, err
    rev = lab.rec()
    assert rev.get("harness") is None and rev.get("carry") == CARRY, rev
    _vetoing(lab, monkeypatch)
    lab.tick()
    [rework] = lab.queued()
    assert rework.get("carry") == CARRY
    assert lab.drain() == 0
    assert lab.rec().get("harness") == AGY and lab.rec().get("harness_source") == "carry"


def test_fallback_review_keeps_the_carry(review_repo, tmp_path, monkeypatch, capsys):
    """AC-15, the family fallback: the review re-run through `fallback` keeps the failed review's carry."""
    import shutil
    import sys as _sys
    out, d, codex = review_repo(None)
    bin_dir = tmp_path / "bin"
    (bin_dir / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(bin_dir))
    (out / ".git/info/exclude").write_text(d.LOCAL_POLICY + "\n")
    (out / d.LOCAL_POLICY).write_text(json.dumps({"autopilot": {"repair": True, "carry": True}}))
    carry = {"harness": "claude", "model": None, "effort": None}
    try:
        rc = d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=False,
                     harness="codex", carry=carry)
    except TypeError as exc:
        rc = repr(exc)
    assert rc == 0, rc
    from test_dispatch_codex import _wait
    rec = d._load_record(out, "7-widget")[1]
    assert rec.get("carry") == carry
    _wait(codex, d, rec, "failed")
    assert d.handoff(out, "7-widget") == 3
    cli = bin_dir / "claude"
    cli.write_text(f"#!{_sys.executable}\n")
    cli.chmod(0o755)
    (out / d.LOCAL_POLICY).write_text(json.dumps({"command": f"{cli} --model {{model}} {{prompt}}",
                                                  "runner": "detached", "nice": 0,
                                                  "autopilot": {"repair": True, "carry": True}}))
    assert d.main(["--root", str(out), "fallback", "--work", "7"]) == 0, capsys.readouterr().err
    result = d._load_record(out, "7-widget")[1]
    assert result["harness_source"] == "family-fallback" and result.get("carry") == carry


def test_flag_off_equals_base(lab, monkeypatch):
    """AC-16 [no-base]: unarmed, successors, returns and records carry nothing; the phase
    history and the argv are the base's."""
    d = lab.d
    for autopilot in ({}, {"repair": True}):
        lab.policy(autopilot)
        d._stop(lab.out, "b5", force=True, keep_report=True)
        d._queue_save(lab.out, [])
        assert lab.start("plan", harness=AGY) == 0
        rec = lab.rec()
        assert not {"carry", "carried", "model_source", "effort_source"} & set(rec)
        assert rec.get("harness_source") == "flag"
        lab.report("planned")
        lab.tick("judge_planned", d.Advance("review", True))
        assert all("carry" not in e for e in lab.queued())
        lab.drain()
        rev = lab.rec()
        assert rev and rev["phase"] == "review" and "carry" not in rev
        history = json.loads((d.common_dir(lab.out) / d.DISPATCH_DIR / "phases" / "5.json").read_text())
        assert "carry" not in json.dumps(history)
        with pytest.MonkeyPatch.context() as mp:
            _vetoing(lab, mp)
            lab.tick()
            assert [e.get("carry") for e in lab.queued()] == [None]
    lab.policy({})
    base = _dry_argv(lab, "execute")
    assert base.startswith("dispatch: would start") and _dry_argv(lab, "execute", carry=CARRY) == base


# --- code review round 1 ---------------------------------------------------------------------

def _cli(lab, *argv) -> int:
    try:
        return lab.d.main(["--root", str(lab.out), *argv])
    except SystemExit as exc:
        return exc.code


def test_disarmed_stale_lens_dedupe_equals_base(lab, monkeypatch):
    """R1-1: a lens left by an armed run, drained after disarming: the base dedupe (the stale
    lens is dropped for the matching plain review, whatever its carry or branch)."""
    lab.policy({})
    started = _stale_lens_queue(lab, monkeypatch, kept={"branch": "b6"})
    assert [k["branch"] for k in started] == ["b6"], started
    assert lab.d.queue_load(lab.out) == [], lab.d.queue_load(lab.out)


def test_veto_return_command_after_disarming_runs_the_base(lab, capsys, monkeypatch):
    """R1-2: the steward's veto-return command, executed after disarming, starts as on the base."""
    import shlex
    d = lab.d
    oq = d._owner_questions()
    monkeypatch.setattr(oq, "return_brief", lambda _v: "the owner's words")  # no veto text in this lab
    lab.arm()
    assert lab.start("plan", carry={"harness": AGY, "model": _agy_model(lab, "plan"), "effort": None}) == 0
    rec = lab.rec()
    assert rec.get("harness_source") == "carry"
    cmd, _ = oq.held_command(lab.out, "b5", lab.out, [], "plan", rec, d, ended=True)
    assert "--model" not in cmd and "--effort" not in cmd and AGY not in cmd, cmd
    lab.policy({})
    for part in cmd.split(" && "):
        words = shlex.split(part)
        assert words[0] == "dispatch.py"
        assert _cli(lab, *words[1:]) == 0, capsys.readouterr().err
    [entry] = lab.queued()
    assert not {"harness", "model", "effort", "carry"} & set(entry), entry
    assert lab.drain() == 0
    plan = lab.rec()
    assert plan["phase"] == "plan" and plan.get("harness") is None and "carried" not in plan, plan
    assert lab.last("plan")["model"] == _base_model(lab, "plan")


def test_a_remote_fix_cell_keeps_the_carry_of_an_ordinary_execute(lab):
    """R1-3: the route of the cell that runs decides; a remote pin on the unused fix cell does not."""
    lab.arm()
    pol = json.loads((lab.out / "docs/process/model-policy.json").read_text())
    fix = {"model": "gpt-6-sol", "harness": "codex"}
    lab.policy({"repair": True, "carry": True}, tiers={"2": {**pol["tiers"]["2"], "fix": fix}})
    (lab.out / "docs/process/model-policy.codex.local.json").write_text(
        json.dumps({"phases": {"execute": {"remote": True}}}))
    argv = _dry_argv(lab, "execute", carry=CARRY)
    assert _agy_model(lab, "execute") in argv, argv


def test_queue_add_refuses_a_conflicting_override(lab, capsys):
    """R1-4: an already queued phase with other overrides: rc 2 and a line, never a silent duplicate."""
    base = ("queue", "add", "--issue", "5", "--phase", "execute", "--tier", "2", "--branch", "b5")
    assert _cli(lab, *base) == 0
    capsys.readouterr()
    assert _cli(lab, *base, "--effort", "high") == 2
    err = capsys.readouterr().err
    assert "already queued" in err, err
    [row] = lab.queued()
    assert "effort" not in row
    assert _cli(lab, *base) == 0  # the base duplicate stays as on the base
    assert len(lab.queued()) == 1


def test_override_slot_after_the_option_terminator_is_refused(lab, capsys):
    """R1-5: a `{model}`/`{effort}` slot after `--` is a positional argument, never the option."""
    fake = lab.out.parent / "fake-session.sh"
    for command, kw in ((f"{fake} -- --model {{model}} {{prompt}}", {"model": "claude-opus-5"}),
                        (f"{fake} --model {{model}} -- --effort {{effort}} {{prompt}}", {"effort": "high"})):
        lab.policy(None, command=command)
        assert lab.start("execute", **kw) == 2, (command, capsys.readouterr())
        assert "slot" in capsys.readouterr().err
    assert lab.rec() is None and lab.lines() == []


def test_start_e_still_enqueues(lab, capsys):
    """R1-6: the base resolves `start --e` to `--enqueue`; flags off it parses exactly the same."""
    lab.policy({})
    start = ("start", "--issue", "5", "--phase", "execute", "--tier", "2", "--branch", "b5")
    outcomes = []
    for flag in ("--enqueue", "--e"):
        lab.d._queue_save(lab.out, [])
        rc = _cli(lab, *start, flag)
        err = capsys.readouterr().err
        outcomes.append((rc, [sorted(e) for e in lab.d.queue_load(lab.out)], "ambiguous" in err))
    assert outcomes[0] == outcomes[1] and outcomes[0][1], outcomes


def test_codex_effort_form_is_refused_on_a_claude_command(lab):
    """Code review round 3: `-c model_reasoning_effort={effort}` is the Codex form; on a Claude
    command `-c` is another option, so an effort override there is refused, not accepted."""
    d = lab.d
    cmd = "claude -p --model {model} -c model_reasoning_effort={effort} {prompt}"
    assert d._override_slot_refusal(cmd, model=False, effort=True, codex_form=False) is not None
    assert d._override_slot_refusal(cmd.replace("claude -p", "codex exec"), model=False, effort=True,
                                    codex_form=True) is None
