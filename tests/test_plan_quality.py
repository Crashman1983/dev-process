"""C6 on the maintainer route: `tools/plan_quality.py fix --report` asks each blocker of
the blocking report for its red test, or a reason why there is none, and counts them."""
from __future__ import annotations

import subprocess
from pathlib import Path

from _helpers import git, git_out, write

PLAN = """# Plan

tier: 2
issue: #42

## Acceptance criteria

- AC-1: When the user saves, the editor shall keep the cursor.
"""
TITLE = "FINDING sev=blocker action=fix issue=- gate=judgement at=src/editor.py:1 the cursor is lost"


def _repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    write(root, "src/editor.py", "def save():\n    return 1\n")
    write(root, "docs/analysis/plan.md", PLAN)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "plan")
    blocked = git_out(root, "rev-parse", "HEAD")
    write(root, "docs/analysis/plan.md", PLAN + "\n")
    git(root, "commit", "-qam", "fix")
    return root, blocked


def _fix(root: Path, blocked: str, report: Path):
    return subprocess.run(["uv", "run", str(Path(__file__).resolve().parents[1] / "tools/plan_quality.py"),
                           "fix", str(root / "docs/analysis/plan.md"), "--blocked", blocked,
                           "--report", str(report), "--root", str(root)],
                          capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])


def test_fix_requires_the_blocker_field(tmp_path):
    root, blocked = _repo(tmp_path)
    report = tmp_path / "review.md"
    for body in (TITLE + "\n", "1. **BLOCKER — the cursor is lost.** Save drops it.\n",
                 "1. **BLOCKER**: Cursor position is lost.\n",
                 "1. **BLOCKER** · [src/editor.py:1](src/editor.py) the cursor is lost.\n",
                 "1. **BLOCKER** [src/editor.py:1](src/editor.py) Cursor position is lost.\n"):
        report.write_text("# Review\n\n" + body)
        r = _fix(root, blocked, report)
        assert r.returncode == 1 and "names no red test" in r.stdout, r.stdout + r.stderr
        assert "blockers 1, naming a test 0" in r.stderr, r.stderr
    report.write_text("# Review\n\n" + TITLE + " — no red test: only a reader sees the lost cursor\n")
    r = _fix(root, blocked, report)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "blockers 1, naming a test 0" in r.stderr, r.stderr
    # the rubric's prose, an item or not, is no blocker
    report.write_text("# Review\n\n**BLOCKER** is a regression, a false green or data loss.\n\n"
                      "- **BLOCKER** is a regression, a false green or data loss.\n")
    r = _fix(root, blocked, report)
    assert "blockers 0, naming a test 0" in r.stderr, r.stderr
