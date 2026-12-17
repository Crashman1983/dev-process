"""Committed report selection for review and fix-round handover."""
import hashlib
import json

import pytest

from _helpers import commit, git, git_out, load_script


def test_prior_report_unchanged(render_git, tmp_path):
    """AC-6 / L5. Reports still return one tuple, with issues before slug hits."""
    root = render_git(tmp_path, {"project_name": "d"})
    check = load_script(root / "scripts/process/check_review.py")
    issue = ".process-work/reviews/001.md"
    slug = ".process-work/reviews/002.md"
    before = git_out(root, "rev-parse", "HEAD")
    issue_text, slug_text = "work: #42\n\nIssue body.\n", "work: widget\n\nSlug body.\n"
    commit(root, issue, issue_text, "docs: record issue review")
    head = commit(root, slug, slug_text, "docs: record slug review")
    assert check.prior_report(root, ["widget"], [(None, 42)], before, head) == (issue, issue_text)
    assert check.prior_report(root, ["widget"], [], before, head) == (slug, slug_text)


def _pin_receipt(kind):
    work, head = "acme/widget#7", "1" * 40
    name = hashlib.sha256(f"{work}\0{head}".encode()).hexdigest()[:16]
    digest = hashlib.sha256(f"pin\0{work}\0{head}".encode()).hexdigest()
    if kind == "malformed-pin":
        digest = "0" * 64
    return f"docs/process/confirmations/missing-{name}.json", {
        "work": work, "pin_head": head, "digest": digest, "via": "cli",
        "confirmed_at": "2026-12-10T12:01:00+00:00",
    }


@pytest.mark.parametrize("kind", ["record", "invalid", "wrong-work", "executable", "nested", "deleted", "extra", "duplicate",
                                  "pin", "malformed-pin"])
def test_confirmation_commit_keeps_review(render_git, tmp_path, kind):
    root = render_git(tmp_path, {"project_name": "d"})
    check = load_script(root / "scripts/process/check_review.py")
    git(root, "checkout", "-qb", "7-widget")
    work = "2026-12-09-widget"
    rel = f"docs/process/confirmations/{work}.json"
    if kind == "nested":
        rel = rel.replace("confirmations/", "confirmations/nested/")
    record = {"work": work if kind != "wrong-work" else "2026-12-09-other", "issue": 7,
              "risk": "critical", "digest": "a" * 64, "confirmed_at": "2026-12-10T12:01:00+00:00",
              "via": "cli"}
    if kind == "invalid":
        del record["digest"]
    if kind == "extra":
        record["other"] = "extra field"
    if kind.endswith("pin"):
        rel, record = _pin_receipt(kind)
    text = json.dumps(record)
    if kind == "duplicate":
        text = text[:-1] + ', "risk": "critical"}'
    head = commit(root, "widget.py", "print('widget')\n", "reviewed implementation")
    tip = commit(root, rel, text, "confirmation")
    if kind == "executable":
        (root / rel).chmod(0o755)
        tip = commit(root, rel, text, "change confirmation mode")
    if kind == "deleted":
        head = tip
        git(root, "rm", "--", rel)
        git(root, "commit", "-qm", "delete confirmation")
        tip = git_out(root, "rev-parse", "HEAD")
    expected = frozenset() if kind in ("record", "pin") else frozenset({rel})
    assert check._history(root, head, tip).late == expected
    code = commit(root, "widget.py", "print('other')\n", "unreviewed implementation")
    assert check._history(root, head, code).late == expected | {"widget.py"}


@pytest.mark.parametrize("train", [False, True])
@pytest.mark.parametrize("kind", ["record", "invalid", "deleted", "pin", "malformed-pin"])
def test_confirmation_preserves_patch_bound_review_with_missing_head(render_git, tmp_path, train, kind):
    root = render_git(tmp_path, {"project_name": "d"})
    check = load_script(root / "scripts/process/check_review.py")
    base = git_out(root, "rev-parse", "main")
    git(root, "checkout", "-qb", "7-widget")
    work = "2026-12-09-widget"
    rel = f"docs/process/confirmations/{work}.json"
    head = commit(root, "widget.py", "print('widget')\n", "reviewed implementation")
    record = {"work": work, "issue": 7, "risk": "critical", "digest": "a" * 64,
              "confirmed_at": "2026-12-10T12:01:00+00:00", "via": "cli"}
    if kind == "invalid":
        del record["digest"]
    if kind.endswith("pin"):
        rel, record = _pin_receipt(kind)
    recorded = commit(root, rel, json.dumps(record), "confirmation")
    if kind == "deleted":
        head = recorded
        git(root, "rm", "--", rel)
        git(root, "commit", "-qm", "delete confirmation")
    patch = check.canonical_diff_digest(root, base, head)
    if train:
        git(root, "checkout", "-qb", "train/candidate", "main")
        git(root, "merge", "-q", "--no-ff", "-m", "stage widget", "7-widget")
    history = check._history(root, "0" * 40, patch=patch)
    assert history.in_history is (kind in ("record", "pin"))
    assert not history.late


def test_reviewer_unavailable_is_a_kind_of_the_shared_skip_grammar(render_ro):
    """v2.135 U1.8 (#538) [R]: `reviewer-unavailable` parses through the one skip grammar and
    rides an attestation as an appended record, like every skip; what it lifts is attest's
    call, and only with `plan_quality.attest_fixes` armed (tests/test_attest_evidence.py).
    The grammar is the one always-on part: an appended line of this kind is a record."""
    check = load_script(render_ro({"project_name": "d"}) / "scripts/process/check_review.py")
    head = "c" * 40
    line = f"skipped reviewer-unavailable work=7-plan: head={head} — codex out of credits"
    m = check.SKIP_LINE.search(line)
    assert m and (m.group("kind"), m.group("work")) == ("reviewer-unavailable", "7-plan")
    assert m.group("reason").startswith(f"head={head}")
    assert "reviewer-unavailable" in check.SKIP_KINDS and check._record_line(line)
    assert check.records_only("# Plan\n\ntier: 2\n", f"# Plan\n\ntier: 2\n\n{line}\n")
    assert not check.SKIP_LINE.search("skipped reviewer-unavailable work=7: <reason>")
