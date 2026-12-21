import json
import subprocess
import time
from itertools import product
from types import SimpleNamespace

import pytest

from test_dispatch import _git, _load_dispatch


def _on_file(d, root, rec) -> None:
    """v2.142 (C6): `judge_plan_gates` writes its memo through `_slot_cas`, which reads the slot
    file itself — the judged record is on file, as the chain's records are."""
    path = d._record_path(root, rec["branch"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec))


@pytest.fixture
def chain_case(render_ro, tmp_path, monkeypatch):
    return _chain_setup(render_ro, tmp_path, monkeypatch)


def _chain_setup(render_ro, tmp_path, monkeypatch, *, real_drain=False):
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
    if not real_drain:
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
    _on_file(d, root, rec)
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
    _on_file(d, root, rec)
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
    names = ("exit_holds", "execute_publish", "review_handoffs", "watch_prompts", "next_package", "budget",
             "chain", "cold_start", "umbrella", "dwell", "lease", "tidy")
    assert tuple(step[0] for step in d.TICK_STEPS) == names
    for name, run, _ in d.TICK_STEPS:
        monkeypatch.setattr(d, run, lambda *_a, name=name, **kw: events.append(name) or 7)
    assert d.autopilot(root, tidy=True) == 7
    assert events == list(names)
    monkeypatch.setattr(d, "_autopilot_prompts", lambda *_a, **kw: pytest.fail("tick step failed"))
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


# --- v2.135 A2: every tick exit has a disposition; holds are visibility only (AC-1, AC-5) ---------

@pytest.fixture
def tick_case(render_ro, tmp_path, monkeypatch):
    """The chain case driven through the real `autopilot` tick and the real drain."""
    case = _chain_setup(render_ro, tmp_path, monkeypatch, real_drain=True)
    d = case[0]
    monkeypatch.setattr(d, "watch_prompts", lambda *_a, **_kw: [])
    monkeypatch.setattr(d, "auto_reap_worktrees", lambda *_a, **_kw: None)
    monkeypatch.setattr(d, "start", lambda *_a, **_kw: 3)
    seen = []
    real = getattr(d, "_record_tick", None)

    def capture(root):
        seen.append(list(d._TICK.dispositions))
        real(root)

    # on the base there is no tick log: nothing is captured and the assertions below fail
    monkeypatch.setattr(d, "_record_tick", capture, raising=False)
    return (*case, seen)


def _hold_lines(d, root):
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def _open(d, root):
    return d.open_holds(root) if hasattr(d, "open_holds") else []


def _intent_payload(**kw):
    payload = {"issue": 43, "phase": "plan", "tier": None, "refs": [],
               **{k: False for k in ("owner_approved", "plan_review", "stale_plan_ok", "warm", "fix")},
               **{k: None for k in ("branch", "title", "harness", "cls", "track", "over_wip", "brief",
                                    "umbrella", "part")}}
    return {**payload, **kw}


def test_every_tick_exit_has_a_disposition(tick_case, monkeypatch):
    """AC-1 (without the transition cases): every report state of every phase, an existing
    launch refusal, a damaged queue, `attempting` with and without a live worker, an
    owner-resume drop and a failed handoff step each advance, idle, complete or hold once;
    a repeated tick adds nothing, a dry run writes nothing."""
    import report
    d, root, rec, rep, records, reports, events, seen = tick_case
    allowed = {"advance", "idle", "completed", "hold"}
    for phase in ("plan", "execute", "review"):
        for state in (*report.STATES, "no-report"):
            rec.update(phase=phase, issue=42)
            rec.pop("launch_refusal", None)
            rep["state"] = state
            reports[:] = [] if state == "no-report" else [rep]
            seen.clear()
            d.autopilot(root)
            mine = [x for x in seen[-1] if x["scope"] == "record:work" and x["source"] == "chain"]
            assert len(mine) == 1 and mine[0]["kind"] in allowed, (phase, state, seen)
            if mine[0]["kind"] == "hold":
                before = _hold_lines(d, root)
                assert any(h["id"] == mine[0]["hold"] for h in _open(d, root))
                d.autopilot(root)  # the same inputs: the same hold, no new row
                assert _hold_lines(d, root) == before, (phase, state)
    # the catch-all names itself: a blocked worker the chain cannot move holds as `unmatched`
    rec.update(phase="execute")
    rep.update(state="blocked", blocked_class="red")
    reports[:] = [rep]
    d.autopilot(root)
    assert [h["reason"] for h in _open(d, root) if h["scope"] == "record:work"] == ["unmatched"]
    # a session that goes on idles, and its hold closes on that evidence
    rep.update(state="started", epoch=rep["epoch"] + 1)
    d.autopilot(root)
    assert not [h for h in _open(d, root) if h["scope"] == "record:work"]

    # an existing launch refusal: one hold each, not advanced
    rec["launch_refusal"] = "the lane is held"
    events.clear()
    d.autopilot(root)
    d.autopilot(root)
    assert [h["reason"] for h in _open(d, root) if h["scope"] == "record:work"] == ["launch-refusal"]
    assert ("stop",) not in events and ("queue", 42, "execute", False) not in events
    del rec["launch_refusal"]

    # a damaged queue: the advance waits (as on the base) and the queue holds at repo scope
    rec.update(phase="plan")
    rep.update(state="planned")
    path = d._queue_path(root)
    path.write_bytes(b"[")
    events.clear()
    d.autopilot(root)
    assert events == [] and path.read_bytes() == b"["
    assert {h["scope"] for h in _open(d, root)} >= {"repo:queue", "record:work"}
    path.unlink()
    d.autopilot(root)
    assert "repo:queue" not in {h["scope"] for h in _open(d, root)}

    # `attempting` left behind: held, also while a worker is live on the branch (that record
    # names no intent: no proof of this launch); never relaunched
    records.clear()
    assert d._enqueue_start(root, _intent_payload(branch="43-x")) == 0
    entries = d.queue_load(root)
    entries[0]["intent"]["state"] = "attempting"
    d._queue_save(root, entries)
    monkeypatch.setattr(d, "start", lambda *_a, **_kw: pytest.fail("an attempting entry was relaunched"))
    monkeypatch.setattr(d, "_load_record", lambda *_a: None)
    d.autopilot(root)
    held = [h for h in _open(d, root) if h["scope"].startswith("queue:")]
    assert [h["reason"] for h in held] == ["attempting"]
    monkeypatch.setattr(d, "_load_record", lambda *_a: (root, {"branch": "43-x"}))
    monkeypatch.setattr(d, "_probe_liveness", lambda r: {**r, "state": "live"})
    d.autopilot(root)
    assert [h["reason"] for h in _open(d, root) if h["scope"].startswith("queue:")] == ["attempting"]
    d._queue_save(root, [])  # the entry is gone: its hold closes
    d.autopilot(root)
    assert not [h for h in _open(d, root) if h["scope"].startswith("queue:")]

    # an owner-resume drop: the entry is gone, the hold stays
    entry = {"issue": 44, "phase": "plan", "branch": "44-x", "resume": {"answer": "a" * 40, "blocked": [], "q": "q1"}}
    d._drop_answer_resume(root, [entry], entry, "answer commit changed")
    d.autopilot(root)
    assert [h["reason"] for h in _open(d, root) if h["scope"] == "record:44-x"] == ["owner-resume-dropped"]

    # a failed review handoff step: one hold, re-derived from its marker each tick
    evidence = root / "ev"
    evidence.mkdir()
    (evidence / "autopilot-failed.marker").write_text("exit 3\n")
    records[:] = [{"branch": "9-r", "phase": "review", "issue": 9, "started": 1, "harness": "codex",
                   "invocation": "inv9", "evidence": str(evidence), "state": "gone"}]
    reports.clear()
    d.autopilot(root)
    before = _hold_lines(d, root)
    d.autopilot(root)
    assert _hold_lines(d, root) == before
    assert [h["reason"] for h in _open(d, root) if h["source"] == "handoff"] == ["handoff-failed"]

    # a dry run writes nothing, not even its tick row
    ticks = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "ticks.jsonl"
    rows = ticks.read_text()
    assert d.autopilot(root, dry_run=True) == 0
    assert _hold_lines(d, root) == before and ticks.read_text() == rows
    tick = json.loads(rows.splitlines()[-1])
    assert set(tick) >= {"rows", "model_calls", "holds"} and tick["model_calls"] == 0


def test_snapshot_failure_holds_at_repo_scope(tick_case, monkeypatch):
    """AC-1: an unreadable report stream holds once at `repo:reports` and decides nothing; the
    hold closes once the stream reads again."""
    d, root, rec, rep, records, reports, events, seen = tick_case

    def broken(*_a, **_kw):
        raise d._report.ReportReadError("line 3 is not JSON")

    monkeypatch.setattr(d._report, "read_reports", broken)
    assert d.autopilot(root) == 1
    assert d.autopilot(root) == 1
    held = [h for h in _hold_lines(d, root) if h.get("kind") == "hold"]
    assert [(h["scope"], h["reason"]) for h in held] == [("repo:reports", "snapshot")]
    assert events == []  # nothing stopped, nothing queued
    monkeypatch.setattr(d._report, "read_reports", lambda *_a, **_kw: reports)
    assert d.autopilot(root) == 0
    assert "repo:reports" not in {h["scope"] for h in _open(d, root)}


@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("tier, cleared", [(2, False), (2, True), (3, False)])
def test_tier2_plan_review_dispatched(chain_case, monkeypatch, capsys, armed, tier, cleared):
    """AC-5: armed (`autopilot.tier2_review`), an uncleared Tier 2 plan goes to a dispatched plan
    review as Tier 3 does [R]; Tier-2-Light (cleared), Tier 3 and the flag-off case are
    unchanged [P]."""
    d, root, rec, rep, *_, events = chain_case
    rec.update(worktree=str(root))
    monkeypatch.setattr(d, "plan_review_state", lambda *_a, **kw: (tier, cleared))
    monkeypatch.setattr(d, "plan_gates", lambda *_a: None)
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: {"tier2_review": armed}, raising=False)
    assert d._chain(root) == 0
    if cleared:
        expected = [("stop",), ("queue", 42, "execute", False)]
    elif tier == 3 or armed:
        expected = [("stop",), ("queue", 42, "review", True)]
    else:
        expected = []
        assert "reported planned without a plan review" in capsys.readouterr().err
    assert events == [*expected, ("drain",)]


def test_flags_off_chain_decisions_unchanged(chain_case, monkeypatch, capsys):
    """With every `autopilot.*` flag off the chain decides as the base: the characterisation
    grid holds unchanged while holds are written beside it (visibility only)."""
    d = chain_case[0]
    assert d.autopilot_settings(chain_case[1]) == {}
    test_chain_characterisation_grid(chain_case, capsys)
    assert d.open_holds(chain_case[1])  # the grid's holds are on the board, not in its decisions


def test_a_torn_journal_row_changes_no_decision(chain_case, capsys):
    """A tick interrupted mid-character leaves invalid UTF-8 in `holds.jsonl`: with every flag
    off the chain still decides as the base (the grid), the torn row costs only itself, and
    the next hold is readable after it."""
    d, root = chain_case[0], chain_case[1]
    path = d.common_dir(root) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    torn = json.dumps({"kind": "hold", "id": "torn", "scope": "repo:x", "reason": "ä", "source": "x"},
                      ensure_ascii=False).encode()
    path.write_bytes(torn[:torn.index("ä".encode()) + 1])  # cut inside the two-byte character
    assert d.autopilot_settings(root) == {}
    test_chain_characterisation_grid(chain_case, capsys)
    assert d.open_holds(root) and "torn" not in {h["id"] for h in d.open_holds(root)}


def test_a_failed_successor_enqueue_holds_until_the_successor_exists(tick_case, monkeypatch):
    """The chain stopped the worker, then could not queue its successor: the hold is the failed
    handoff's (not the removed record's), survives the tick that removed the record, names the
    manual `queue add` command, and closes only once the successor is queued."""
    d, root, rec, rep, records, reports, events, seen = tick_case
    rec.update(phase="plan")
    rep.update(state="planned")

    def stop(*_a, **_kw):
        records.clear()  # the worker is gone
        return 0

    def refuse(*_a, **_kw):
        raise OSError("disk full")

    monkeypatch.setattr(d, "stop", stop)
    monkeypatch.setattr(d, "queue_add", refuse)
    d.autopilot(root)
    [held] = [h for h in _open(d, root) if h["source"] == "handoff"]
    assert held["scope"] == "handoff:work" and held["reason"] == "successor-not-queued"
    assert held["detail"]["command"].startswith("dispatch.py queue add --issue 42 --phase execute")
    d.autopilot(root)  # no record, nothing queued: still held
    assert [h["id"] for h in _open(d, root) if h["source"] == "handoff"] == [held["id"]]
    monkeypatch.setattr(d, "start", lambda *_a, **_kw: 3)
    # another phase on the branch is not the expected successor: a plan session leaves it held
    assert d._enqueue_start(root, _intent_payload(issue=42, phase="plan", branch="work")) == 0
    d.autopilot(root)
    assert [h["id"] for h in _open(d, root) if h["source"] == "handoff"] == [held["id"]]
    d._queue_save(root, [])  # one queued item per issue: the plan entry makes way
    assert d._enqueue_start(root, _intent_payload(issue=42, phase="execute", branch="work")) == 0
    d.autopilot(root)
    assert not [h for h in _open(d, root) if h["source"] == "handoff"]


@pytest.mark.parametrize("flags", [{}, {"dwell": True, "tier2_review": True}], ids=["off", "on"])
def test_a_dry_run_on_a_fresh_checkout_creates_nothing(render_ro, tmp_path, monkeypatch, flags):
    """AC-1: `autopilot --dry-run` before any dispatch state exists is a read-only preview —
    no dispatch folder, no queue folder, no `chain.lock` — with the flags off and on."""
    d = _load_dispatch(render_ro({"project_name": "chain-table", "modules": {}}))
    monkeypatch.setattr(d, "autopilot_settings", lambda *_a: flags)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base")
    assert d.autopilot(tmp_path, dry_run=True) == 0
    assert not (tmp_path / ".git" / d.DISPATCH_DIR).exists()
    assert sorted(p.name for p in (tmp_path / ".git").iterdir() if "process" in p.name or p.suffix == ".lock") == []


def test_a_push_retry_without_its_marker_holds(tick_case, monkeypatch):
    """AC-1: an attested review whose push failed gets one retry, guarded by a marker; when the
    marker cannot be written the retry is not run and the review holds (not only a stderr line)."""
    d, root, rec, rep, records, reports, events, seen = tick_case
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "attest")
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    evidence = root / "ev"
    evidence.mkdir()
    import _dispatch_codex as codex_run
    (evidence / codex_run.HANDOFF).write_text(json.dumps({"state": "attested", "pushed": False,
                                                          "attest_commit": head}))
    records[:] = [{"branch": "9-r", "phase": "review", "issue": 9, "started": 1, "harness": "codex",
                   "invocation": "inv9", "evidence": str(evidence), "worktree": str(root), "state": "gone"}]
    reports.clear()
    monkeypatch.setattr(d, "handoff", lambda *_a, **_kw: pytest.fail("the retry ran without its marker"))
    evidence.chmod(0o500)
    try:
        d.autopilot(root)
        d.autopilot(root)
    finally:
        evidence.chmod(0o700)
    held = [h for h in _open(d, root) if h["source"] == "handoff"]
    assert [(h["reason"], h["detail"]["step"]) for h in held] == [("handoff-failed", "push")]
    assert "cannot write its marker" in held[0]["detail"]["why"]


def test_a_malformed_exit_receipt_never_stops_the_chain(tick_case):
    """The exit scan runs before the chain: a receipt it cannot read holds (`exit-unknown`) and
    the chain still decides as the base, flags off."""
    d, root, rec, rep, records, reports, events, seen = tick_case
    evidence = root / "ev8"
    evidence.mkdir()
    run = {"branch": "8-x", "phase": "execute", "issue": 8, "started": 1, "harness": "codex",
           "invocation": "inv8", "pid": 1, "pid_start": "1", "evidence": str(evidence), "state": "gone"}
    (evidence / "terminal.json").write_text(json.dumps({"invocation": "inv8", "pid": 1, "pid_start": "1",
                                                        "outcome": "completed", "exit_code": 0,
                                                        "dirty_at_exit": 5}))
    records.append(run)
    d.autopilot(root)
    assert ("stop",) in events and ("queue", 42, "execute", False) in events  # plan.planned, as the base
    assert [(h["scope"], h["reason"]) for h in _open(d, root) if h["source"] == "exit"] == [
        ("exit:8-x", "exit-unknown")]


def test_a_torn_handoff_marker_never_stops_the_tick(tick_case):
    """Flags off: an `autopilot-failed.marker` cut mid-character holds that invocation's
    handoff, and the chain still decides as the base for the other work."""
    d, root, rec, rep, records, reports, events, seen = tick_case
    evidence = root / "ev"
    evidence.mkdir()
    (evidence / "autopilot-failed.marker").write_bytes("exit 3 — ä".encode()[:-1])
    records.append({"branch": "9-r", "phase": "review", "issue": 9, "started": 1, "harness": "codex",
                    "invocation": "inv9", "evidence": str(evidence), "state": "gone"})
    assert d.autopilot_settings(root) == {}
    d.autopilot(root)
    assert ("stop",) in events and ("queue", 42, "execute", False) in events  # plan.planned, as the base
    [held] = [h for h in _open(d, root) if h["source"] == "handoff"]
    assert held["scope"] == "record:9-r" and held["subject"] == {"record": "9-r", "invocation": "inv9"}


def test_git_text_with_surrogates_holds_like_any_other(tick_case):
    """Dispatch decodes Git text with `surrogateescape`: such a stamp and detail hash, store and
    read back; a repeated hold adds nothing and the tick goes on."""
    d, root, *_ = tick_case
    odd = b"branch-\xff".decode("utf-8", "surrogateescape")
    hid = d.deliver_hold(root, f"record:{odd}", "probe", {"why": odd}, stamp=[odd])
    lines = _hold_lines(d, root)
    assert d.deliver_hold(root, f"record:{odd}", "probe", {"why": odd}, stamp=[odd]) == hid
    assert _hold_lines(d, root) == lines
    [held] = [h for h in _open(d, root) if h["id"] == hid]
    assert held["detail"]["why"] == odd
    assert d.autopilot(root) == 0
