"""Committed report selection for review and fix-round handover."""
from _helpers import commit, git_out, load_script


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
