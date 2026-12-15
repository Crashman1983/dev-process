import time

import pytest

from test_dispatch import _load_dispatch
from test_train import _branch, _load_train, _repo, _report


@pytest.fixture
def review_session(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    _branch(out, "review-work", {})
    train = _load_train(out)
    dispatch = _load_dispatch(out)
    evidence = out / ".git/process-dispatch/codex/evidence"
    evidence.mkdir(parents=True)
    rec = {
        "branch": "review-work",
        "issue": 80,
        "phase": "review",
        "harness": "codex",
        "model": "gpt-6-sol",
        "started": int(time.time()),
        "worktree": str(out),
        "evidence": str(evidence),
        "invocation": "inv-review",
    }
    dispatch._write_record(out, rec["branch"], rec)
    return out, dispatch, train._tower, rec


def _train_drop(out, rec):
    _report(out, rec["branch"], rec["issue"], "blocked",
            note="dropped from train 20261204-1200: red with it aboard")


def test_emit_once_blocked_writes_under_a_train_drop(review_session):
    out, dispatch, tower, rec = review_session
    _train_drop(out, rec)

    dispatch._emit_once_blocked(out, rec, "review failed")

    hold = tower.train_holds(out).get(rec["branch"])
    assert hold and hold["note"] == "review failed" and hold["blocked_class"] == "infra"


@pytest.mark.parametrize(("failure", "note_prefix"), [
    ("unreadable", "Codex handoff receipt unreadable"),
    ("raised", "Codex handoff failed"),
    ("refused", "Codex handoff refused"),
])
def test_autopilot_failure_paths_report_blocked_under_a_train_drop(
    review_session, monkeypatch, failure, note_prefix,
):
    out, dispatch, tower, rec = review_session
    import _dispatch_codex as codex

    _train_drop(out, rec)
    monkeypatch.setattr(codex, "outcome", lambda rec, alive: "completed")

    def fail_handoff(*args, **kwargs):
        if failure == "raised":
            raise RuntimeError("review handoff failed")
        raise ValueError("review handoff refused")

    if failure == "unreadable":
        (out / ".git/process-dispatch/codex/evidence" / codex.HANDOFF).write_text(
            "{invalid", encoding="utf-8",
        )
    else:
        monkeypatch.setattr(codex, "handoff", fail_handoff)

    dispatch._autopilot_review_handoffs(out)

    hold = tower.train_holds(out).get(rec["branch"])
    assert hold and hold["note"].startswith(note_prefix) and hold["blocked_class"] == "infra"


def test_handoff_dedupe_ignores_a_train_drop(review_session, monkeypatch):
    out, dispatch, tower, rec = review_session
    import _dispatch_codex as codex

    _train_drop(out, rec)
    monkeypatch.setattr(codex, "handoff", lambda *args, **kwargs: {
        "state": "attested", "verdict": "block", "report": "review.md", "pushed": True,
    })

    assert dispatch.handoff(out, rec["branch"], suppress_duplicate_block=True) == 0

    hold = tower.train_holds(out).get(rec["branch"])
    assert hold and hold["note"] == "Codex block attested (review.md)" and hold["blocked_class"] == "red"


def test_handoff_dedupes_a_session_blocked_followed_by_a_train_drop(review_session, monkeypatch):
    out, dispatch, _tower, rec = review_session
    import _dispatch_codex as codex

    _report(out, rec["branch"], rec["issue"], "blocked", note="Codex block attested (review.md)")
    _train_drop(out, rec)
    before = dispatch._report.read_reports(out)
    monkeypatch.setattr(codex, "handoff", lambda *args, **kwargs: {
        "state": "attested", "verdict": "block", "report": "review.md", "pushed": True,
    })

    assert dispatch.handoff(out, rec["branch"], suppress_duplicate_block=True) == 0
    assert dispatch._report.read_reports(out) == before


@pytest.mark.parametrize("with_train_drop", [False, True])
def test_a_genuine_session_blocked_still_suppresses_a_duplicate(review_session, with_train_drop):
    out, dispatch, tower, rec = review_session
    _report(out, rec["branch"], rec["issue"], "blocked", note="review already failed")
    if with_train_drop:
        _train_drop(out, rec)
    before = dispatch._report.read_reports(out)

    dispatch._emit_once_blocked(out, rec, "duplicate review failure")

    assert dispatch._report.read_reports(out) == before
    assert tower.train_holds(out)[rec["branch"]]["note"] == "review already failed"


def test_unpushed_pass_is_an_infra_block(review_session, monkeypatch):
    out, dispatch, tower, rec = review_session
    import _dispatch_codex as codex

    monkeypatch.setattr(codex, "handoff", lambda *args, **kwargs: {
        "state": "attested", "verdict": "pass", "report": "review.md", "pushed": False,
    })
    assert dispatch.handoff(out, rec["branch"]) == 1
    assert tower.train_holds(out)[rec["branch"]]["blocked_class"] == "infra"
