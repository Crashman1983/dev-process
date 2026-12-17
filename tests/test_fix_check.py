"""U8.1 (AC-16): a fix may not create the next round's blocker.

`fix_check.py` compares the plans at the standing block's reviewed commit with the fix
head: a dropped `AC-<id>` or task id is a finding unless a strike or a `REPLAN … rebuild`
names it; the tests the round's ROOT-CAUSE lines name must stand; spread, a changed
Transitions section and possible truncation are signals that never block. The plan fix
finds its block through the phase-aware lookup (`_standing_review(phase="plan")`)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import TEMPLATE_SCRIPTS, git, git_out, write

sys.path.insert(0, str(TEMPLATE_SCRIPTS))
import fix_check  # noqa: E402

PLAN_REL = ".process-work/plans/2026-12-01-42-feat.md"
PLAN = """# Plan

tier: 2
issue: #42

## Acceptance criteria

- AC-1: When the user saves, the editor shall keep the cursor.
- AC-1: `tests/test_editor.py::test_cursor_kept`
- AC-2: When the user quits, the editor shall ask to save.
- AC-2: `tests/test_editor.py::test_quit_asks`

## Transitions

| State | Event | Result | Test |
|---|---|---|---|
| open | save | open | tests/test_editor.py::test_cursor_kept |

## Tasks

- [ ] **T1 · cursor** keep it
- [ ] **T2 · quit** ask
- [ ] tidy the docs
"""
JOURNAL = ".process-work/journal/2026-W49.md"


def _repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    write(root, "src/editor.py", "def save():\n    return 1\n")
    write(root, "tests/test_editor.py", "def test_cursor_kept():\n    assert True\n\n\n"
                                        "def test_quit_asks():\n    assert True\n")
    write(root, PLAN_REL, PLAN)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "plan")
    return root, git_out(root, "rev-parse", "HEAD")


def _fix(root: Path, plan: str | None = None, **files: str) -> None:
    if plan is not None:
        write(root, PLAN_REL, plan)
    for rel, text in files.items():
        write(root, rel, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "fix")


def test_a_dropped_criterion_in_a_plan_fix_is_a_finding(tmp_path):
    root, blocked = _repo(tmp_path)
    _fix(root, PLAN.replace("- AC-2: When the user quits, the editor shall ask to save.\n", "")
         .replace("- AC-2: `tests/test_editor.py::test_quit_asks`\n", ""))
    report = fix_check.check(root, blocked=blocked)
    assert len(report.findings) == 1 and "AC-2" in report.findings[0], report


def test_a_dropped_task_id_is_a_finding_and_an_id_less_task_is_not_tracked(tmp_path):
    root, blocked = _repo(tmp_path)
    _fix(root, PLAN.replace("- [ ] **T2 · quit** ask\n", "").replace("- [ ] tidy the docs\n", ""))
    report = fix_check.check(root, blocked=blocked)
    assert [f for f in report.findings if "T2" in f] and len(report.findings) == 1, report


@pytest.mark.parametrize("edit", [
    # a moved id: into another plan file
    lambda p: (p.replace("- [ ] **T2 · quit** ask\n", ""),
               {".process-work/plans/2026-12-02-42-more.md": "# More\n\n- [ ] **T2 · quit** ask\n"}),
    # struck with a reason
    lambda p: (p.replace("- AC-2: When the user quits, the editor shall ask to save.\n",
                         "- AC-2: struck — the quit dialog moved to the next release\n")
               .replace("- AC-2: `tests/test_editor.py::test_quit_asks`\n", ""), {}),
    # an ordinary Markdown list edit: another bullet, another order, a reworded id-less task
    lambda p: (p.replace("- AC-1", "* AC-1").replace("- [ ] **T1 · cursor** keep it\n- [ ] **T2 · quit** ask\n",
                                                     "* [x] **T2 · quit** ask\n* [ ] **T1 · cursor** keep it\n")
               .replace("tidy the docs", "tidy the README"), {}),
    # a REPLAN rebuild naming the id
    lambda p: (p.replace("- [ ] **T2 · quit** ask\n", "")
               + "\nREPLAN work=42 round=1: rebuild — T2 folds into T1\n", {}),
])
def test_moved_struck_listed_and_replanned_ids_are_accepted(tmp_path, edit):
    root, blocked = _repo(tmp_path)
    plan, files = edit(PLAN)
    _fix(root, plan, **files)
    assert fix_check.check(root, blocked=blocked).findings == []


def test_a_removal_exception_covers_only_the_ids_it_names(tmp_path):
    root, blocked = _repo(tmp_path)
    plan = (PLAN.replace("- [ ] **T2 · quit** ask\n", "").replace("- [ ] **T1 · cursor** keep it\n", "")
            + "\nREPLAN work=42 round=1: rebuild — T2 folds into the next release\n")
    _fix(root, plan)
    findings = fix_check.check(root, blocked=blocked).findings
    assert len(findings) == 1 and "T1" in findings[0], findings


def test_sites_none_is_accepted_and_excuses_no_missing_id(tmp_path):
    """`sites: none` keeps its no-code-defect meaning: no named test is owed even where the
    blocking report names one — and a dropped id stays a finding."""
    root, blocked = _repo(tmp_path)
    root_cause = "ROOT-CAUSE work=42 round=1: the plan misread the dialog — sites: none — no code defect\n"
    _fix(root, PLAN, **{JOURNAL: root_cause})
    report_text = "FINDING: tests/test_editor.py::test_quit_asks is not planned"
    assert fix_check.check(root, blocked=blocked, block_report=report_text).findings == []
    _fix(root, PLAN.replace("- [ ] **T2 · quit** ask\n", ""))
    findings = fix_check.check(root, blocked=blocked, block_report=report_text).findings
    assert len(findings) == 1 and "T2" in findings[0], findings


def test_named_tests_must_stand_and_a_named_review_test_must_be_answered(tmp_path):
    root, blocked = _repo(tmp_path)
    report_text = "FINDING: tests/test_editor.py::test_quit_asks fails"
    _fix(root, PLAN, **{"src/editor.py": "def save():\n    return 2\n"})
    assert any("name none" in f for f in fix_check.check(root, blocked=blocked, block_report=report_text).findings)
    _fix(root, PLAN, **{JOURNAL:
                        "ROOT-CAUSE work=42 round=1: save lost the cursor — sites: src/editor.py — "
                        "tests/test_editor.py::test_gone\n"})
    findings = fix_check.check(root, blocked=blocked, block_report=report_text).findings
    assert len(findings) == 1 and "test_gone" in findings[0], findings


def test_signals_never_block(tmp_path):
    root, blocked = _repo(tmp_path)
    truncated = PLAN.split("## Transitions")[0] + "## Transitions\n\n| State | Event | Result | Test |\n" \
        "|---|---|---|---|\n| open | quit | asks | tests/test_editor.py::test_quit_asks |\n\n## Tasks\n\n" \
        "- [ ] **T1 · cursor** keep it\n- [ ] **T2 · quit** ask\n"
    _fix(root, truncated, **{"src/other.py": "x = 1\n"})
    armed, report, _why = fix_check.gate(root, {"head": blocked}, armed=True, run=False)
    assert armed and report.findings == []
    joined = " ".join(report.signals)
    assert "fix spread" in joined and "src/other.py" in joined and "Transitions" in joined, report.signals


def test_an_unreadable_blocked_artifact_is_a_finding(tmp_path):
    root, _blocked = _repo(tmp_path)
    assert fix_check.check(root, blocked="0" * 40).findings


# --- the phase-aware lookup and the repair-to-review boundary --------------------------

def _plan_block_branch(out: Path, *, drop: bool) -> str:
    from _helpers import init_repo
    init_repo(out)
    bare = out.parent / "origin.git"
    git(out.parent, "init", "-q", "--bare", str(bare))
    git(out, "remote", "add", "origin", str(bare))
    git(out, "push", "-q", "origin", "main")
    git(out, "checkout", "-q", "-b", "42-feat")
    write(out, PLAN_REL, PLAN)
    git(out, "add", "-A")
    git(out, "commit", "-q", "-m", "plan: 42")
    base, head = git_out(out, "rev-parse", "main"), git_out(out, "rev-parse", "HEAD")
    write(out, JOURNAL, f"REVIEW work=42-plan tier=2 reviewer=fresh model=gpt-5 independence=bundle,"
                        f"non-implementing verdict=block round=1 base={base} head={head} diff={'0' * 64}\n")
    git(out, "add", "-A")
    git(out, "commit", "-q", "-m", "review: plan block 42")
    fixed = (PLAN.replace("- AC-2: When the user quits, the editor shall ask to save.\n", "")
             .replace("- AC-2: `tests/test_editor.py::test_quit_asks`\n", "") if drop else PLAN + "\n")
    write(out, PLAN_REL, fixed)
    git(out, "add", "-A")
    git(out, "commit", "-q", "-m", "plan fix")
    git(out, "push", "-q", "origin", "42-feat")
    git(out, "checkout", "-q", "main")
    return git_out(out, "rev-parse", "42-feat")


def _arm(out: Path) -> None:
    write(out, "docs/process/plan-structure.local.json", json.dumps({"checks": {"fix_check": True}}))
    git(out, "add", "-A")
    git(out, "commit", "-q", "-m", "arm fix_check")
    git(out, "push", "-q", "origin", "main")


def test_a_plan_fix_resolves_the_plan_block_and_the_code_lookup_is_unchanged(render, tmp_path):
    from test_dispatch import _load_dispatch
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    tip = _plan_block_branch(out, drop=True)
    mod = _load_dispatch(out)
    block = mod.standing_review_block(out, "42-feat", 42, tip=tip, phase="plan")
    assert block is not None and block["work"] == "42-plan"
    assert mod.standing_review_block(out, "42-feat", 42, tip=tip) is None  # code fix: no code block stands


def test_the_review_start_holds_an_armed_plan_fix_that_drops_a_criterion(render, tmp_path, capsys):
    from test_dispatch import _load_dispatch
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _plan_block_branch(out, drop=True)
    mod = _load_dispatch(out)
    assert mod._fix_check_refusal(out, "42-feat", 42, plan_review=True, remote=False, run=False) is None
    assert "fix-check (shadow)" in capsys.readouterr().err  # shadow: a note, the start goes on
    _arm(out)
    why = mod._fix_check_refusal(out, "42-feat", 42, plan_review=True, remote=False, run=False)
    assert why and "AC-2" in why, why
    assert mod.start(out, issue=42, phase="review", tier=2, branch="42-feat", title=None, dry_run=True,
                     plan_review=True) == 3
    assert "fix-check (armed)" in capsys.readouterr().err


def test_an_armed_plan_fix_that_keeps_its_ids_passes_the_boundary(render, tmp_path):
    from test_dispatch import _load_dispatch
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _plan_block_branch(out, drop=False)
    _arm(out)
    mod = _load_dispatch(out)
    assert mod._fix_check_refusal(out, "42-feat", 42, plan_review=True, remote=False, run=False) is None


def test_the_cli_is_shadow_unless_armed(tmp_path):
    root, blocked = _repo(tmp_path)
    _fix(root, PLAN.replace("- [ ] **T2 · quit** ask\n", ""))
    script = str(TEMPLATE_SCRIPTS / "fix_check.py")
    shadow = subprocess.run([sys.executable, script, str(root), "--blocked", blocked], capture_output=True, text=True)
    armed = subprocess.run([sys.executable, script, str(root), "--blocked", blocked, "--armed"],
                           capture_output=True, text=True)
    assert shadow.returncode == 0 and "note (shadow)" in shadow.stderr, shadow.stderr
    assert armed.returncode == 1 and "T2" in armed.stderr, armed.stderr
