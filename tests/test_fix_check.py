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
    armed, report, _why = fix_check.gate(root, {"head": blocked}, armed=True, run=False,
                                         block_report="FINDING: the dialog is missing")
    assert armed and report.findings == []
    joined = " ".join(report.signals)
    assert "fix spread" in joined and "src/other.py" in joined and "Transitions" in joined, report.signals


def test_an_unreadable_blocked_artifact_is_a_finding(tmp_path):
    root, _blocked = _repo(tmp_path)
    assert fix_check.check(root, blocked="0" * 40).findings


# --- the phase-aware lookup and the repair-to-review boundary --------------------------

def _plan_block_branch(out: Path, *, drop: bool, report: str | None = None) -> str:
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
    if report is not None:
        write(out, ".process-work/reviews/42-plan-r1.md",
              f"work: 42\nphase: plan\nverdict: block\nround: 1\nartifact: base={base} head={head}\n\n{report}\n")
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
    write(out, "docs/process/plan-structure.local.json", json.dumps({"plan_quality": {"fix_check": True}}))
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
    _plan_block_branch(out, drop=False, report="FINDING: the dialog is not planned")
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


# --- code review r1 -----------------------------------------------------------------------

OTHER_REL = ".process-work/plans/2026-12-01-43-other.md"
OTHER = "# Other\n\n## Acceptance criteria\n\n- AC-2: When x, y shall z.\n\n## Tasks\n\n- [ ] **T2 · other** z\n"


def test_r1_ids_are_compared_per_artifact_not_against_an_unrelated_plan(tmp_path):
    """Finding 6: another plan that already names AC-2 and T2 is no successor, and its
    REPLAN line excuses nothing in the reviewed plan; a Git rename is one."""
    root, _blocked = _repo(tmp_path)
    _fix(root, None, **{OTHER_REL: OTHER})
    blocked = git_out(root, "rev-parse", "HEAD")
    dropped = (PLAN.replace("- AC-2: When the user quits, the editor shall ask to save.\n", "")
               .replace("- AC-2: `tests/test_editor.py::test_quit_asks`\n", "").replace("- [ ] **T2 · quit** ask\n", ""))
    _fix(root, dropped, **{OTHER_REL: OTHER + "\nREPLAN work=43 round=1: rebuild — AC-2 and T2 go\n"})
    found = fix_check.check(root, blocked=blocked).findings
    assert any("AC-2" in f for f in found) and any("T2" in f for f in found), found
    (tmp_path / "two").mkdir()
    root2, blocked2 = _repo(tmp_path / "two")
    git(root2, "mv", PLAN_REL, ".process-work/plans/2026-12-01-42-feature.md")
    git(root2, "commit", "-q", "-m", "rename")
    assert fix_check.check(root2, blocked=blocked2).findings == []


def test_r1_a_plan_fix_start_reads_the_plan_review_report_and_holds_a_fix_without_a_named_test(render, tmp_path):
    """Finding 7: the plan review's report names a test; an armed plan fix whose
    ROOT-CAUSE lines name none is held at the review start."""
    from test_dispatch import _load_dispatch
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _plan_block_branch(out, drop=False, report="FINDING: tests/test_editor.py::test_quit_asks is not planned")
    _arm(out)
    mod = _load_dispatch(out)
    why = mod._fix_check_refusal(out, "42-feat", 42, plan_review=True, remote=False, run=False)
    assert why and "name none" in why, why


def _maintainer(*args, root):
    return subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "tools/plan_quality.py"),
                           *args, "--root", str(root)], capture_output=True, text=True)


def test_r1_the_maintainer_fix_runs_the_whole_fix_check_on_its_plan(tmp_path):
    """Finding 8: ids kept, but the plan's new ROOT-CAUSE line names a test that does not
    stand, and a report naming a test is answered by none — both fail."""
    root, _ = _repo(tmp_path)
    rel = "docs/analysis/plan.md"
    _fix(root, None, **{rel: PLAN})
    blocked = git_out(root, "rev-parse", "HEAD")
    _fix(root, None, **{rel: PLAN + "\nROOT-CAUSE work=42 round=1: cursor lost — sites: src/editor.py — "
                                    "tests/test_editor.py::test_gone\n"})
    r = _maintainer("fix", str(root / rel), "--blocked", blocked, root=root)
    assert r.returncode == 1 and "test_gone" in r.stdout, r
    _fix(root, None, **{rel: PLAN + "\n"})
    report = tmp_path / "review.md"
    report.write_text("FINDING: tests/test_editor.py::test_quit_asks fails\n")
    r = _maintainer("fix", str(root / rel), "--blocked", blocked, "--report", str(report), root=root)
    assert r.returncode == 1 and "name none" in r.stdout, r


# --- code review r2 -----------------------------------------------------------------------

def test_r2_an_armed_fix_without_a_bound_report_holds_and_only_its_own_root_causes_count(tmp_path):
    """Finding 5: no report bound to the block is a finding; a `sites: none` line of another
    work or round does not answer this block's named test."""
    root, blocked = _repo(tmp_path)
    block = {"head": blocked, "work": "42", "round": "1"}
    _fix(root, PLAN, **{JOURNAL: "ROOT-CAUSE work=99 round=1: other — sites: none — no code defect\n"
                                 "ROOT-CAUSE work=42 round=2: later — sites: none — no code defect\n"})
    _armed, unbound, _ = fix_check.gate(root, block, armed=True, run=False)
    assert any("no single committed review report" in f for f in unbound.findings), unbound
    _armed, bound, _ = fix_check.gate(root, block, armed=True, run=False,
                                      block_report="FINDING: tests/test_editor.py::test_quit_asks fails")
    assert any("name none" in f for f in bound.findings), bound


SAME_REL = ".process-work/plans/2026-12-01-42-other.md"  # the same work item (#42)


def test_r2_an_id_moved_into_an_existing_plan_is_moved_and_one_gain_covers_one_loss(tmp_path):
    """Finding 8: AC-2 leaves the reviewed plan and another, already existing plan of the
    same work item gains it — moved, not dropped. Two plans losing the same id against one
    gain: one finding."""
    root, _ = _repo(tmp_path)
    other = "# Other\n\n## Acceptance criteria\n\n- AC-9: When x, y shall z.\n"
    _fix(root, None, **{SAME_REL: other})
    blocked = git_out(root, "rev-parse", "HEAD")
    without = (PLAN.replace("- AC-2: When the user quits, the editor shall ask to save.\n", "")
               .replace("- AC-2: `tests/test_editor.py::test_quit_asks`\n", ""))
    _fix(root, without, **{SAME_REL: other + "- AC-2: When the user quits, the editor shall ask to save.\n"})
    assert fix_check.check(root, blocked=blocked).findings == []
    plans = ".process-work/plans/2026-12-01-7-"
    before = {f"{plans}a.md": "- AC-3: x\n", f"{plans}b.md": "- AC-3: x\n", f"{plans}c.md": "- AC-1: y\n"}
    after = {f"{plans}a.md": "", f"{plans}b.md": "", f"{plans}c.md": "- AC-1: y\n- AC-3: x\n"}
    assert len(fix_check.dropped_ids(before, after, "0" * 40)) == 1


def test_r3_an_unrelated_work_items_plan_gaining_the_id_covers_no_loss(tmp_path):
    """Code review r3, finding 2: a move stays within one work item (or a Git rename);
    work #43's plan gaining AC-2 does not cover #42's loss."""
    root, _ = _repo(tmp_path)
    other = "# Other\n\n## Acceptance criteria\n\n- AC-9: When x, y shall z.\n"
    _fix(root, None, **{OTHER_REL: other})
    blocked = git_out(root, "rev-parse", "HEAD")
    without = (PLAN.replace("- AC-2: When the user quits, the editor shall ask to save.\n", "")
               .replace("- AC-2: `tests/test_editor.py::test_quit_asks`\n", ""))
    _fix(root, without, **{OTHER_REL: other + "- AC-2: When the user quits, the editor shall ask to save.\n"})
    found = fix_check.check(root, blocked=blocked).findings
    assert len(found) == 1 and "AC-2" in found[0], found


def test_r3_an_armed_named_test_of_another_runner_holds(tmp_path):
    """Code review r3, finding 3 (replaces the r2 signal): a non-pytest named test is not
    run, and an armed check holds on it visibly."""
    root, _ = _repo(tmp_path)
    js = {"name": "web", "paths": ["**"], "tests": ["tests/**"], "cwd": ".",
          "runner": ["npx", "vitest", "run", "{paths}"], "full": None, "timeout": 60.0}
    findings, signals = fix_check._run_green(root, "HEAD", [("tests/test_editor.py", "test_cursor_kept")], [js])
    assert signals == [] and len(findings) == 1 and "not run: runner unsupported" in findings[0], findings


def test_r2_the_maintainer_fix_reads_the_enforcement_table(tmp_path):
    """Finding 7: a criterion dropped from the maintainer plans' AC table is found."""
    root, _ = _repo(tmp_path)
    rel = "docs/analysis/plan.md"
    table = ("# Plan\n\n## Acceptance and independent enforcement\n\n| AC | What | Test |\n|---|---|---|\n"
             "| AC-1 | When x, y shall z. | `tests/test_editor.py::test_cursor_kept` |\n"
             "| AC-2 | When q, y shall z. | `tests/test_editor.py::test_quit_asks` |\n")
    _fix(root, None, **{rel: table})
    blocked = git_out(root, "rev-parse", "HEAD")
    _fix(root, None, **{rel: table.rsplit("| AC-2", 1)[0]})
    r = _maintainer("fix", str(root / rel), "--blocked", blocked, root=root)
    assert r.returncode == 1 and "AC-2" in r.stdout, r


def test_r3v_a_move_keys_the_work_item_by_the_declared_issue(tmp_path):
    """Verify r3, finding 2: two plans whose names share #42 but declare different issues
    never cover each other's loss; declaring the same issue does."""
    plans = ".process-work/plans/2026-12-01-42-"
    before = {f"{plans}a.md": "issue: #42\n- AC-2: x\n", f"{plans}b.md": "issue: #43\n- AC-9: y\n"}
    after = {f"{plans}a.md": "issue: #42\n", f"{plans}b.md": "issue: #43\n- AC-9: y\n- AC-2: x\n"}
    assert len(fix_check.dropped_ids(before, after, "0" * 40)) == 1
    same = {k: v.replace("#43", "#42") for k, v in after.items()}
    assert fix_check.dropped_ids({k: v.replace("#43", "#42") for k, v in before.items()}, same, "0" * 40) == []
