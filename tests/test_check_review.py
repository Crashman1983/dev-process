"""Committed report selection for review and fix-round handover."""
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


@pytest.mark.parametrize("kind", ["record", "invalid", "wrong-work", "executable", "nested", "deleted", "extra", "duplicate"])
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
    expected = frozenset() if kind == "record" else frozenset({rel})
    assert check._history(root, head, tip).late == expected
    code = commit(root, "widget.py", "print('other')\n", "unreviewed implementation")
    assert check._history(root, head, code).late == expected | {"widget.py"}


@pytest.mark.parametrize("train", [False, True])
@pytest.mark.parametrize("kind", ["record", "invalid", "deleted"])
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
    assert history.in_history is (kind == "record")
    assert not history.late
