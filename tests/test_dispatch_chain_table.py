import subprocess
import time
from itertools import product
from types import SimpleNamespace

import pytest

from test_dispatch import _git, _load_dispatch


@pytest.fixture
def chain_case(render_ro, tmp_path, monkeypatch):
    d = _load_dispatch(render_ro({"project_name": "chain-table", "modules": {}}))
    _git(tmp_path, "init", "-q")
    now = int(time.time())
    rec = {"branch": "work", "phase": "plan", "issue": 42, "started": now, "tier": 1}
    rep = {"worker": "work", "state": "planned", "epoch": now}
    records, reports, events = [rec], [rep], []
    monkeypatch.setattr(d, "records", lambda *_a, **_kw: records)
    monkeypatch.setattr(d._report, "read_reports", lambda *_a, **_kw: reports)
    monkeypatch.setattr(d, "_load_record", lambda *_a: (tmp_path, dict(rec)))
    monkeypatch.setattr(d, "stop", lambda *_a, **_kw: events.append(("stop",)) or 0)
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: events.append(
        ("queue", kw["issue"], kw["phase"], kw["plan_review"])))
    monkeypatch.setattr(d, "drain", lambda *_a: events.append(("drain",)) or 0)
    monkeypatch.setattr(d, "_attested_origin_tip", lambda *_a: events.append(("tip",)) or "tip")
    monkeypatch.setattr(d, "_train_offer_hold", lambda *_a: events.append(("offer",)))
    monkeypatch.setattr(d, "work_complete_on_origin", lambda *_a: events.append(("tasks",)) or True)
    monkeypatch.setattr(d, "new_code_on_origin", lambda *_a: events.append(("code",)) or True)
    monkeypatch.setattr(d, "_tip_on_origin", lambda *_a, **_kw: "tip")
    monkeypatch.setattr(d, "rebuild_needs_plan_review", lambda *_a: [])
    monkeypatch.setattr(d, "review_conflict", lambda *_a: None)
    return d, tmp_path, rec, rep, records, reports, events


# Frozen against the pre-table chain. The first matching entry owns the cell.
GRID = (
    (("remote", None, None, None, None, None), "remote", (), "", ""),
    (("unknown", None, None, None, None, None), "unknown", (), "", ""),
    ((None, None, "no-report", None, None, None), "no-report", (), "", ""),
    ((None, None, None, None, None, False), "no-issue", (), "",
     "dispatch: work — record without an issue, chain skips it\n"),
    ((None, "plan", "planned", None, None, None), "plan.planned",
     (("stop",), ("queue", 42, "execute", False)), "", ""),
    ((None, "execute", "pushed", True, None, None), "execute.quick.pushed", (), "", ""),
    ((None, "execute", "review-pass", True, None, None), "execute.quick.review-pass",
     (("tip",), ("offer",), ("stop",)),
     "dispatch: work finished its quick run (review-pass), attestation on origin — a train candidate\n", ""),
    ((None, "execute", "done", True, None, None), "execute.quick.done", (("stop",),),
     "dispatch: work finished its quick run (done)\n", ""),
    ((None, "execute", "pushed", None, None, None), "execute.pushed",
     (("tasks",), ("code",), ("stop",), ("queue", 42, "review", False)), "", ""),
    ((None, "review", "review-pass", None, True, None), "review.plan.review-pass", (),
     "dispatch: work passed its plan review — waiting for the `-plan` pass on its worktree\n", ""),
    ((None, "review", "review-pass", None, None, None), "review.review-pass",
     (("tip",), ("offer",), ("stop",)), "dispatch: work passed review, attestation on origin — a train candidate\n", ""),
    ((None, None, None, None, None, None), "default", (), "", ""),
)


def grid():
    return product(
        ("local", "remote", "unknown"), ("plan", "execute", "review", "other"),
        ("planned", "pushed", "review-pass", "done", "blocked", "other", "no-report"),
        (False, True), (False, True), (False, True),
    )


def baseline(key):
    return next(row[1:] for row in GRID if all(
        wanted is None or value == wanted for value, wanted in zip(key, row[0], strict=True)))


def test_chain_characterisation_grid(chain_case, capsys):
    d, root, rec, rep, _, reports, events = chain_case
    for kind, phase, state, quick, plan_review, has_issue in grid():
        rec.update(remote=kind == "remote", state=kind, phase=phase, quick=quick,
                   plan_review=plan_review, issue="42" if has_issue else "missing")
        rep["state"] = state
        reports[:] = [] if state == "no-report" else [rep]
        _, expected, stdout, stderr = baseline((kind, phase, state, quick, plan_review, has_issue))
        events.clear()
        assert d._chain(root) == 0
        assert events == [*expected, ("drain",)]
        assert capsys.readouterr() == (stdout, stderr)


def test_characterisation_report_age_and_tie(chain_case, capsys):
    d, root, rec, rep, _, reports, events = chain_case
    del rec["issue"]
    reports[:] = [{**rep, "epoch": rec["started"] - 1}]
    assert d._chain(root) == 0
    assert events == [("drain",)]
    reports[:] = [rep]
    assert d._chain(root) == 0
    assert "record without an issue" in capsys.readouterr().err
    rec["issue"] = 42
    reports[:] = [{**rep, "state": "blocked"}, rep]
    assert d._chain(root) == 0
    assert events[-3:] == [("stop",), ("queue", 42, "execute", False), ("drain",)]


def test_rows_select_and_are_reachable(chain_case):
    d, *_ = chain_case
    seen = set()
    for key in grid():
        row = d._chain_select(*key)
        expected = baseline(key)[0]
        if key[0:2] == ("remote", "review") and not key[4]:
            expected = "remote.review"
        assert row.name == expected
        seen.add(row.name)
    # Q's `when` rows never select without their fact (AC-11): the grid above is unchanged
    assert seen == {row.name for row in d.CHAIN_ROWS if row.when is None}
    assert d.CHAIN_ROWS[-1].actor == "steward"
    d._chain_rows_check()
    asked = []
    for verdict, name in ((True, "owner-veto.return"), ("git failed", "unknown")):
        row = d._chain_select("local", "plan", "planned", False, False, True,
                              lambda r, v=verdict: asked.append(r.name) or v)
        assert row.name == name
    proceed = d._chain_select("local", "plan", "blocked", False, False, True,
                              lambda r: r.name == "owner-proceed.blocked")
    assert proceed.name == "owner-proceed.blocked" and proceed.reason == "owner-proceed"
    order = [row.name for row in d.CHAIN_ROWS]
    assert order[order.index("owner-proceed.blocked") + 1] == "owner-answer.blocked"
    answer = d._chain_select("local", "plan", "blocked", False, False, True,
                             lambda r: r.name == "owner-answer.blocked")
    assert answer.name == "owner-answer.blocked" and answer.reason == "owner-answer"
    # a fact is asked only after its row's other fields match: quick and remote records never ask
    asked.clear()
    assert d._chain_select("local", "execute", "blocked", True, False, True, lambda r: asked.append(r) or True).name \
        == "default"
    assert d._chain_select("remote", "plan", "blocked", False, False, True, lambda r: asked.append(r) or True).name \
        == "remote"
    assert asked == []


def test_protected_cells_keep_their_rows(chain_case):
    d, *_ = chain_case
    assert d._chain_select("remote", "review", "no-report", False, False, False).facts == (
        "_remote_review_outcome",)
    assert d._chain_select("remote", "review", "review-pass", False, True, True).name == "remote"
    assert d._chain_select("other", "plan", "planned", False, False, True).name == "unknown"


@pytest.mark.parametrize("done, code, tail", [(None, True, []), (True, None, []),
                                               (False, True, []), (True, False, []),
                                               (True, True, [("stop",), ("queue", 42, "review", False)])])
def test_reader_result_contracts(chain_case, monkeypatch, done, code, tail):
    d, root, rec, rep, *_, events = chain_case
    rec["phase"], rep["state"] = "execute", "pushed"
    monkeypatch.setattr(d, "work_complete_on_origin", lambda *_a: events.append(("tasks",)) or done)
    monkeypatch.setattr(d, "new_code_on_origin", lambda *_a: events.append(("code",)) or code)
    assert d._chain(root) == 0
    assert events == [("tasks",), ("code",), *tail, ("drain",)]


@pytest.mark.parametrize("result, queued", [(None, True), ("FAILED gates: form", False),
                                              ("runner failed", False)])
def test_tier3_redirect_requires_green_gates(chain_case, monkeypatch, result, queued):
    d, root, rec, *_, events = chain_case
    rec["worktree"] = str(root)
    real_git = d._git
    real_out = d._out
    monkeypatch.setattr(d, "_out", lambda r, *a: "head" if a == ("rev-parse", "HEAD") else real_out(r, *a))
    monkeypatch.setattr(d, "_git", lambda _root, *a: real_git(_root, *a) if "--git-common-dir" in a
                        else subprocess.CompletedProcess(a, 0, ""))
    monkeypatch.setattr(d, "fork_problem", lambda *_a: None)
    monkeypatch.setattr(d, "plan_review_state", lambda *_a, **kw: (3, False))
    monkeypatch.setattr(d, "plan_gates", lambda *_a: events.append(("gates",)) or result)
    monkeypatch.setattr(d, "_write_record", lambda *_a: events.append(("memo",)))
    assert d._chain(root) == 0
    expected = [("gates",)]
    if queued:
        expected += [("stop",), ("queue", 42, "review", True)]
    elif result.startswith("FAILED gates:"):
        expected.append(("memo",))
    assert events == [*expected, ("drain",)]


def test_chain_twice_changes_nothing(chain_case, monkeypatch):
    d, root, rec, rep, records, _, events = chain_case
    rec["phase"], rep["state"] = "review", "review-pass"
    monkeypatch.setattr(d, "stop", lambda *_a, **kw: events.append(("stop",)) or records.clear() or 0)
    assert d._chain(root) == d._chain(root) == 0
    assert events == [("tip",), ("offer",), ("stop",), ("drain",), ("drain",)]


@pytest.mark.parametrize("memo, result, verdict", [(None, None, "green"), ("head", None, "red"),
    (None, "FAILED gates: form", "red"), (None, "runner failed", "unjudged"), (None, [], "unknown")])
def test_plan_gate_handler_contract(chain_case, monkeypatch, memo, result, verdict):
    d, root, rec, rep, *_, events = chain_case
    rec["plan_gates_red"] = memo
    ctx = d.ChainContext(root, rec, rep, 42, root, False, head="head")
    monkeypatch.setattr(d, "_out", lambda *_a: "head")
    monkeypatch.setattr(d, "_write_record", lambda *_a: events.append(("memo",)))
    assert d.judge_plan_gates(ctx, lambda *_: events.append(("gate",)) or result).status == verdict
    assert events == ([] if memo else [("gate",)] + ([("memo",)] if verdict == "red" else []))


def test_only_failed_gates_verdict_is_memoised(chain_case, monkeypatch):
    d, root, rec, rep, *_ = chain_case
    ctx = d.ChainContext(root, rec, rep, 42, root, False, head="head")
    monkeypatch.setattr(d, "_load_record", lambda *_: (root, {**rec, "started": rec["started"] + 1}))
    monkeypatch.setattr(d, "_write_record", lambda *_: pytest.fail("replacement memoised"))
    assert d.judge_plan_gates(ctx, lambda *_: "FAILED gates: form").status == "red"


def test_dry_run_stops_before_gate_handler(chain_case, monkeypatch):
    d, root, rec, *_, events = chain_case
    rec["worktree"] = str(root)
    monkeypatch.setattr(d, "judge_plan_gates", lambda *_a: pytest.fail("dry-run reached the gate"))
    assert d._chain(root, dry_run=True) == 0
    assert events == []


@pytest.mark.parametrize("reason", [None, "lens does not bind this plan"])
def test_plan_review_lens_result_contract(chain_case, monkeypatch, reason):
    d, root, rec, rep, *_, events = chain_case
    rec.update(phase="review", plan_review=True, worktree=str(root), lens={"harness": "codex"})
    rep["state"] = "review-pass"
    monkeypatch.setattr(d, "plan_review_state", lambda *_a, **kw: (2, True))
    monkeypatch.setattr(d, "lens_passed", lambda *_a: events.append(("lens",)) or reason)
    monkeypatch.setattr(d, "second_lens", lambda *_a: (None, None))
    monkeypatch.setattr(d, "plan_gates", lambda *_a: None)
    assert d._chain(root) == 0
    advance = [("stop",), ("queue", 42, "execute", False)] if reason is None else []
    assert events == [("lens",), *advance, ("drain",)]


@pytest.mark.parametrize("outcome, changed, dry", [
    ("pass", False, False), ("block", False, False), (None, False, False),
    ("unknown", False, False), ("pass", True, False), ("pass", False, True),
])
def test_remote_review_outcome_contract(chain_case, monkeypatch, outcome, changed, dry):
    d, root, rec, *_, events = chain_case
    rec.update(remote=True, phase="review")
    proof = d.RemoteReviewOutcome(outcome, {"tip": "fixture"}) if outcome else None
    monkeypatch.setattr(d, "_remote_review_outcome", lambda *_: events.append(("remote",)) or proof)
    monkeypatch.setattr(d, "_publish_remote_review_outcome", lambda *_: events.append(("published",)))
    if changed:
        monkeypatch.setattr(d, "_load_record", lambda *_: (root, {**rec, "pid": 7}))
    assert d._chain(root, dry_run=dry) == 0
    expected = [("remote",)]
    if not dry and not changed and outcome in ("pass", "block"):
        expected.append(("published",))
    if not dry:
        expected.append(("drain",))
    assert events == expected


def test_remote_review_hold_names_the_rows_actor(chain_case):
    """The remote-review hold carries its row's actor, like every other hold."""
    d = chain_case[0]
    row = next(r for r in d.CHAIN_ROWS if r.name == "remote.review")
    ctx = SimpleNamespace(row=row, dry_run=True)
    assert d.judge_remote_review(ctx).actor == row.actor == "elsewhere"


def test_tick_steps_order_and_exit_code(chain_case, monkeypatch):
    d, root, *_, events = chain_case
    names = ("review_handoffs", "watch_prompts", "chain", "tidy")
    assert tuple(step[0] for step in d.TICK_STEPS) == names
    for name, run, _ in d.TICK_STEPS:
        monkeypatch.setattr(d, run, lambda *_a, name=name, **kw: events.append(name) or 7)
    assert d.autopilot(root, tidy=True) == 7
    assert events == list(names)
    monkeypatch.setattr(d, "watch_prompts", lambda *_a, **kw: pytest.fail("tick step failed"))
    with pytest.raises(pytest.fail.Exception, match="tick step failed"):
        d.autopilot(root, tidy=True)


@pytest.mark.parametrize("phase, state, plan_review, harness", [
    ("review", "review-pass", True, None), ("execute", "pushed", False, None),
    ("plan", "planned", False, "codex"),
])
def test_review_boundary_harness_on_git_snapshot(chain_case, monkeypatch, phase, state, plan_review, harness):
    d, root, rec, rep, *_, events = chain_case
    rec.update(phase=phase, harness="codex", plan_review=plan_review, worktree=str(root))
    rep["state"] = state
    monkeypatch.setattr(d, "plan_review_state", lambda *_a, **kw: (2, True))
    monkeypatch.setattr(d, "plan_gates", lambda *_a: None)
    monkeypatch.setattr(d, "second_lens", lambda *_a: (None, None))
    monkeypatch.setattr(d, "queue_add", lambda *_a, **kw: events.append(("harness", kw["harness"])))
    assert d._chain(root) == 0
    assert ("harness", harness) in events


@pytest.mark.parametrize("phase, quick", [("review", False), ("execute", True)])
@pytest.mark.parametrize("armed", [False, True])
def test_refused_offer_holds_only_when_armed(chain_case, monkeypatch, phase, quick, armed):
    d, root, rec, rep, *_, events = chain_case
    rec.update(phase=phase, quick=quick)
    rep["state"] = "review-pass"
    monkeypatch.setattr(d, "HOLD_REFUSED_OFFERS", armed)

    def refuse(*_args):
        events.append(("offer",))
        return "train unavailable"

    monkeypatch.setattr(d, "_train_offer_hold", refuse)
    assert d._chain(root) == 0
    assert events == [("tip",), ("offer",), *([] if armed else [("stop",)]), ("drain",)]


@pytest.mark.parametrize("guard", ["clear", "dirty", "dry-run", "replaced"])
def test_named_resume_effect_runs_only_after_its_guards(chain_case, monkeypatch, guard):
    d, root, rec, rep, *_, events = chain_case
    rec["worktree"] = str(root)
    rep["state"] = "blocked"
    resume = d.Row("plan.blocked", "local", "plan", ("blocked",), None, None,
                   (), "resume", "controller", "judge_resume")
    monkeypatch.setattr(d, "CHAIN_ROWS", (*d.CHAIN_ROWS[:-1], resume, d.CHAIN_ROWS[-1]))
    monkeypatch.setattr(d, "judge_resume", lambda _ctx: d.Advance(effect="resume"), raising=False)
    monkeypatch.setattr(d, "resume", lambda ctx: events.append(("resume", ctx.record["branch"])), raising=False)
    if guard == "dirty":
        (root / "dirty.txt").touch()
    if guard == "replaced":
        monkeypatch.setattr(d, "_load_record", lambda *_a: (root, {**rec, "started": rec["started"] + 1}))

    assert d._chain(root, dry_run=(guard == "dry-run")) == 0
    expected = [("resume", rec["branch"])] if guard == "clear" else []
    if guard != "dry-run":
        expected.append(("drain",))
    assert events == expected


def test_damaged_queue_holds_before_stopping_session(chain_case, capsys):
    d, root, *_, events = chain_case
    path = d._queue_path(root)
    path.write_bytes(b"[")
    assert d._chain(root) == 0
    assert events == [("drain",)]
    assert "queue unknown" in capsys.readouterr().err
    assert path.read_bytes() == b"["
