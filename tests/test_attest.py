"""SP70: evidence is written, never typed — attest.py writes the REVIEW line
with the reviewed range (base, head); the gate reads what is committed after it."""
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
import sys

from _helpers import git, init_repo

sys.dont_write_bytecode = True


def _git(root, *args, **kw):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          check=True, **kw)


def _repo(render, tmp_path, modules=None):
    out = render(tmp_path, {"project_name": "d", **({"modules": modules} if modules else {})})
    init_repo(out)
    _git(out, "checkout", "-q", "-b", "feature")
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/plans/2026-09-10-widget.md").write_text(PLAN)
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    # the evidence a Tier 2 pass shows (#225): a criterion, the test that goes red for it
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text("from widget import widget\n\n\ndef test_widget():\n"
                                              "    assert widget() == 42\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    base = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    return out, base, head


def _commit_path(out, path):
    """Commit one record alone: the round counter reads T0 — HEAD plus what the
    attestation carries — never a record only in the worktree (#308 D-1/D-2)."""
    rel = str(path.relative_to(out))
    _git(out, "add", "--", rel)
    _git(out, "commit", "-q", "-m", f"docs: record in {rel}", "--", rel)


def _load_gate(root):
    spec = importlib.util.spec_from_file_location("check_review", root / "scripts/process/check_review.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# a criterion the plan names; plan reviews compare against the plan session's model. These
# tests pin the round mechanics: the per-round records a pass after a block owes (v2.77) are
# skipped with a reason here and pinned in tests/test_attest_evidence.py
PLAN = ("# Plan\n\ntier: 2\nplan-session model: claude-opus-5\n\n"
        "AC-1: When asked, the widget answers 42.\n\n## Decisions\n\n"
        "skipped class-test work=widget: round mechanics only, pinned in test_attest_evidence\n\n"
        "skipped replan work=widget: round mechanics only, pinned in test_attest_evidence\n")
EVIDENCE = "AC-1: tests/test_widget.py::test_widget\n"


def _attest(root, *extra):
    """A pass carries its review report (#225) — the mechanics these tests pin are the
    round, range and archive rules; tests/test_attest_evidence.py pins the evidence."""
    verdicts = [extra[i + 1] for i, a in enumerate(extra[:-1]) if a == "--verdict"]
    plan_review = "--plan-review" in extra
    report = []
    if (verdicts or ["pass"])[-1] == "pass" and not plan_review:
        rep = root / ".process-work/reviews/evidence.md"
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text("# Review\n\n" + EVIDENCE)
        report = ["--with", ".process-work/reviews/evidence.md"]
    return subprocess.run([sys.executable, str(root / "scripts/process/attest.py"),
                           "--work", "widget", "--tier", "2", "--reviewer", "fresh",
                           "--model", "claude-opus-5" if plan_review else "cross",
                           "--independence", "bundle,non-implementing,cross-model",
                           "--verdict", "pass", "--round", "1", *report, *extra, "."],
                          cwd=root, capture_output=True, text=True)


def _gate(root):
    return subprocess.run([sys.executable, str(root / "scripts/process/check_review.py"), "."],
                          cwd=root, capture_output=True, text=True)


def test_attest_writes_the_range_and_the_gate_accepts_it(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", head, "--note", "Reviewed from the bundle.")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"base={base} head={head}" in r.stdout and "diff=" not in r.stdout
    shard = next((out / ".process-work/journal").rglob("*.md"))
    assert shard.parent.name == "feature"  # a work branch writes its own shard
    assert "Reviewed from the bundle." in shard.read_text()
    assert _gate(out).returncode == 0, _gate(out).stdout



def test_a_full_round_is_written_only_against_the_fork_point(render, tmp_path):
    """#160: base=head^ reviews a slice and recorded it as the whole branch."""
    out, base, head = _repo(render, tmp_path)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-qam", "fix: widget")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    slice_base = _git(out, "rev-parse", "HEAD^").stdout.strip()
    r = _attest(out, "--base", slice_base, "--head", head)
    assert r.returncode == 1 and "is not the fork point" in r.stderr, r.stderr
    assert not any("REVIEW work=widget" in p.read_text()
                   for p in (out / ".process-work/journal").rglob("*.md"))
    bundle = out / ".process-work/bundle.md"
    bundle.write_text(f"REVIEW_ARTIFACT base={slice_base} head={head}\n")
    r = _attest(out, "--bundle", str(bundle))
    assert r.returncode == 1 and "is not the fork point" in r.stderr, r.stderr
    r = _attest(out, "--base", base, "--head", head)
    assert r.returncode == 0, r.stderr
    assert f"base={base}" in r.stdout



def test_a_full_round_of_an_integrated_head_is_an_audit_and_stands(render, tmp_path):
    """Refute: a head main already contains (an audit of a merged range) has no fork to bind."""
    out, base, head = _repo(render, tmp_path)
    _git(out, "branch", "-f", "main", head)
    r = _attest(out, "--base", base, "--head", head)
    assert r.returncode == 0, r.stderr


def test_a_forged_integration_ref_at_the_head_is_no_audit(render, tmp_path):
    """Refute 2: origin/main forged to the head read as 'merged'; local main still forks it."""
    out, _base, _head = _repo(render, tmp_path)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-qam", "fix: widget")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "update-ref", "refs/remotes/origin/main", head)
    r = _attest(out, "--base", _git(out, "rev-parse", "HEAD^").stdout.strip(), "--head", head)
    assert r.returncode == 1 and "is not the fork point" in r.stderr, r.stderr


def test_a_full_round_without_an_integration_ref_names_set_head(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    _git(out, "branch", "-m", "main", "trunk")  # no main, no origin/HEAD
    r = _attest(out, "--base", base, "--head", head)
    assert r.returncode == 1 and "git remote set-head origin -a" in r.stderr, r.stderr


def test_a_stacked_branch_is_told_to_rebase_onto_the_integration_branch(render, tmp_path):
    out, _base, lower = _repo(render, tmp_path)
    _git(out, "checkout", "-q", "-b", "stacked")
    (out / "more.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: more")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _attest(out, "--base", lower, "--head", head)
    assert r.returncode == 1 and "is not the fork point" in r.stderr, r.stderr
    assert "stacked branch rebases onto" in r.stderr and "Tier 3" in r.stderr, r.stderr


def test_attest_reads_an_older_bundle_line_and_refuses_an_older_delta(render, tmp_path):
    """v2.53: a bundle's line carries base and head; an older line's `diff=` is read
    past. An older delta bundle named the last round's head as its base — a slice."""
    out, base, head = _repo(render, tmp_path)
    bundle = out / ".process-work/bundle.md"
    bundle.write_text(f"# Review bundle\n\nREVIEW_ARTIFACT base={base} head={head} diff={'a' * 64}\n")
    r = _attest(out, "--bundle", str(bundle), "--dry-run")
    assert r.returncode == 0 and f"base={base} head={head}" in r.stdout, r.stderr
    bundle.write_text(f"REVIEW_ARTIFACT base={base} head={head} diff={'a' * 64} mode=delta\n")
    r = _attest(out, "--bundle", str(bundle))
    assert r.returncode == 1 and "older delta bundle" in r.stderr, r.stderr
    missing = "f" * 40
    r = _attest(out, "--base", base, "--head", missing)
    assert r.returncode == 1 and "does not exist in this clone" in r.stderr, r.stderr
    assert not list((out / ".process-work/journal").rglob("*.md"))



def test_attest_takes_base_head_from_a_fresh_bundle(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    b = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"),
                        "--base", "main", "--skip-preflight"], cwd=out, capture_output=True, text=True)
    assert b.returncode == 0, b.stderr
    bundle = out / ".process-work/bundle.md"
    bundle.write_text(b.stdout)
    r = _attest(out, "--bundle", str(bundle))
    assert r.returncode == 0, r.stderr
    assert f"head={head}" in r.stdout
    assert _gate(out).returncode == 0


def test_an_older_record_with_a_digest_stays_valid(render, tmp_path):
    """v2.53: the digest is read and ignored — it was a function of base and head.
    No record written before turns invalid; a wrong one no longer reds the gate."""
    out, base, head = _repo(render, tmp_path)
    (out / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/journal/2026-09-10.md").write_text(
        f"REVIEW work=widget tier=2 reviewer=fresh model=cross "
        f"independence=bundle,non-implementing verdict=pass round=1 "
        f"base={base} head={head} diff={'b' * 64} mode=full\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "FABRICATED" not in r.stdout



def test_code_after_the_reviewed_head_is_stale_on_the_merge_push(render, tmp_path):
    # observed downstream: a fix committed after the attested pass merged green
    import os
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", head, "--note", "Reviewed.")
    assert r.returncode == 0, r.stderr
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    gate = [sys.executable, str(out / "scripts/process/check_review.py"), "."]
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = subprocess.run(gate, cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout  # the attestation commit is bookkeeping
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: after the review")
    r = subprocess.run(gate, cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "code changed after the reviewed head (widget.py)" in r.stdout, r.stdout


def test_a_fellow_passengers_files_are_not_this_works_late_code(render, tmp_path):
    # a merge train with two reviewed passengers: the merge push named
    # the other passenger's files as unreviewed code of the first
    import os
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    _git(out, "checkout", "-q", "-b", "other", "main")
    (out / "other.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: other passenger")
    _git(out, "checkout", "-q", "-b", "train/a", "main")
    _git(out, "merge", "-q", "--no-ff", "--no-edit", "feature")
    _git(out, "merge", "-q", "--no-ff", "--no-edit", "other")
    gate = [sys.executable, str(out / "scripts/process/check_review.py"), "."]
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    r = subprocess.run(gate, cwd=out, capture_output=True, text=True, env=env)
    assert "code changed after the reviewed head" not in r.stdout, r.stdout
    # the work's own fix after the review still counts, merged or not
    _git(out, "checkout", "-q", "feature")
    (out / "widget.py").write_text("def widget():\n    return 45\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: after the review")
    _git(out, "checkout", "-q", "train/a")
    _git(out, "merge", "-q", "--no-ff", "--no-edit", "feature")
    r = subprocess.run(gate, cwd=out, capture_output=True, text=True, env=env)
    assert "code changed after the reviewed head (widget.py)" in r.stdout, r.stdout

def test_finish_blocks_a_stale_review(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    (out / "widget.py").write_text("def widget():\n    return 44\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: after the review")
    r = subprocess.run([sys.executable, str(out / "scripts/process/finish.py")],
                       cwd=out, capture_output=True, text=True)
    assert "code changed after the reviewed head" in r.stdout + r.stderr


def _journal(out):
    return "".join(f.read_text() for f in (out / ".process-work/journal").rglob("*.md"))


def test_a_number_no_plan_names_is_refused_as_a_likely_pr_number(render, tmp_path):
    """Rounds attested as work=<PR number> matched no plan, so no gate counted them."""
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", head, "--work", "26")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "work=26 names no plan or issue — it looks like a PR number" in r.stderr
    assert "Active plans: 2026-09-10-widget, widget" in r.stderr
    assert not (out / ".process-work/journal").exists() or "work=26" not in _journal(out)
    # blocks: a planless pass is refused on its evidence (#225); the id rule is verdict-blind
    r = _attest(out, "--base", base, "--head", head, "--work", "gizmo", "--verdict", "block")  # a slug: a note only
    assert r.returncode == 0 and "work=gizmo names no plan" in r.stderr, r.stderr
    # dispatch placed issue 26 on a branch whose name does not lead with it (a quick
    # run, a package branch): the train's rule, so the self-check attests (v2.87 review)
    _git(out, "checkout", "-q", "-b", "package-b")
    disp = Path(_git(out, "rev-parse", "--absolute-git-dir").stdout.strip()) / "process-dispatch"
    disp.mkdir(parents=True, exist_ok=True)
    (disp / "issues.json").write_text(json.dumps({"26": "package-b"}))
    r = _attest(out, "--base", base, "--head", head, "--work", "26", "--verdict", "block")
    assert r.returncode == 0, r.stderr
    import shutil
    shutil.rmtree(out / ".process-work/journal/package-b")  # the next attestation starts clean
    _git(out, "checkout", "-q", "-b", "26-fix")  # the branch leads with the issue
    r = _attest(out, "--base", base, "--head", head, "--work", "26", "--verdict", "block")
    assert r.returncode == 0, r.stderr
    assert "REVIEW work=26 " in _journal(out)


_BLOCK = ("REVIEW work={w} tier=2 reviewer=r model=m independence=bundle,non-implementing "
          "verdict=block round=1\n")


def test_rounds_of_another_plan_of_the_same_issue_do_not_count(render, tmp_path):
    """Refute: expanding `--work 26` over every plan of issue 26 lent an archived plan's
    blocked round (and its ROOT-CAUSE) to the active plan."""
    out, base, head = _repo(render, tmp_path)
    plans = out / ".process-work/plans"
    (plans / "archive").mkdir(exist_ok=True)
    (plans / "archive/2026-08-01-alpha.md").write_text("# Plan\n\ntier: 2\nissue: #26\n")
    widget = plans / "2026-09-10-widget.md"
    widget.write_text(widget.read_text().replace("tier: 2\n", "tier: 2\nissue: #26\n"))
    (out / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/journal/old.md").write_text(
        _BLOCK.format(w="alpha") + "ROOT-CAUSE work=alpha round=1: x — test_x failed before\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "two plans of #26")
    # a claimed round 2 is written as round 1: no round of THIS work blocked
    r = _attest(out, "--base", base, "--head", head, "--work", "26", "--round", "2", "--verdict", "block", "--dry-run")
    assert r.returncode == 0 and "written as round 1" in r.stderr and "round=1" in r.stdout, r.stdout + r.stderr
    # two ACTIVE plans of #26: the branch's slug picks one, else the literal id alone
    (plans / "2026-09-11-gizmo.md").write_text("# Plan\n\ntier: 2\nissue: #26\n")
    (out / ".process-work/journal/old.md").write_text(_BLOCK.format(w="widget"))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "gizmo")
    r = _attest(out, "--base", base, "--head", head, "--work", "26", "--round", "2", "--verdict", "block", "--dry-run")
    assert r.returncode == 0 and "written as round 1" in r.stderr, r.stderr  # ambiguous: literal
    _git(out, "checkout", "-q", "-b", "26-widget")
    r = _attest(out, "--base", base, "--head", head, "--work", "26", "--round", "2", "--verdict", "block", "--dry-run")
    assert r.returncode == 0 and "written as round" not in r.stderr, r.stderr
    assert "no root cause for the fix of blocking round(s) 1" in r.stderr and "round=2" in r.stdout, r.stderr


def test_an_owner_exception_attests_planless_issue_work(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", head, "--work", "26")
    assert r.returncode == 1 and '--exception "<reason>"' in r.stderr, r.stderr
    r = _attest(out, "--base", base, "--head", head, "--work", "26",
                "--exception", "hotfix issue without a plan")
    assert r.returncode == 0, r.stderr
    journal = _journal(out)
    assert "REVIEW-EXCEPTION work=26 round=1: hotfix issue without a plan (overrides: work=26 " in journal
    assert "REVIEW work=26 " in journal


@pytest.mark.parametrize("decl", ["**#42**", "[#42](https://github.com/o/r/issues/42)", "#42,"])
def test_a_decorated_issue_line_is_a_work_id(render, tmp_path, decl):
    out, base, head = _repo(render, tmp_path)
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text().replace("tier: 2\n", f"tier: 2\nissue: {decl}\n"))
    _git(out, "commit", "-qam", "issue line")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()  # the plan as reviewed (#225 E1)
    r = _attest(out, "--base", base, "--head", head, "--work", "42")
    assert r.returncode == 0, r.stderr
    assert "42" in _load_gate(out)._plan_work_ids("2026-09-10-widget", plan.read_text(), include_dedated=True)


def test_the_round_is_counted_from_recorded_blocks_not_claimed(render, tmp_path):
    # downstream: re-checks after a pass and rebases were counted as rounds,
    # and blocking rounds were skipped in the journal
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    r = _attest(out, *ab, "--round", "3", "--dry-run")
    assert r.returncode == 0 and "written as round 2" in r.stderr and "round=2" in r.stdout, r.stderr
    # the fix of round 1 names no cause yet: a note, never a refusal
    r = _attest(out, *ab, "--round", "2", "--dry-run")
    assert r.returncode == 0 and "no root cause for the fix of blocking round(s) 1" in r.stderr
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text() + "\nROOT-CAUSE work=widget round=1: the cache key ignored the tenant "
                    "— test_widget_per_tenant failed before the fix\n")
    _commit_path(out, plan)  # the counter reads T0: a cause it counts is committed or carried (#308)
    r = _attest(out, *ab, "--round", "2")
    assert r.returncode == 0 and "no root cause" not in r.stderr, r.stderr
    assert "verdict=pass round=2" in _journal(out)
    # a re-check after the pass (a rebase, a short look) keeps the round
    r = _attest(out, *ab, "--round", "3")
    assert r.returncode == 0 and "written as round 2" in r.stderr
    assert "round=3" not in _journal(out)


def test_a_mislabelled_cause_after_a_pass_costs_no_round(render, tmp_path):
    """Downstream (#2396 R6): two families passed, the fix was closed, and attest
    refused the record because the ROOT-CAUSE line said round=6 instead of 5 —
    a fix session and a re-check for a label. The verdict is written; the note
    names what is off."""
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text() + "\nROOT-CAUSE work=widget round=2: the cache key ignored the tenant "
                    "— test_widget_per_tenant failed before the fix\n")
    r = _attest(out, *ab, "--round", "2", "--reviewer", "codex")
    assert r.returncode == 0, r.stderr
    assert "no root cause for the fix of blocking round(s) 1" in r.stderr
    assert "verdict=pass round=2" in _journal(out)
    assert _gate(out).returncode == 0, _gate(out).stdout


def test_a_late_pass_of_an_old_round_is_refused_not_promoted(render, tmp_path):
    """Refutation of the round correction: a second reviewer of round 1 passing after
    round 2 blocked, written as round 3, would outrank every block since and clear
    a head no pass ever saw. A claim below the last blocked round stays refused."""
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text() + "\nROOT-CAUSE work=widget round=1: x — test_x\n")
    assert _attest(out, *ab, "--verdict", "block", "--round", "2").returncode == 0
    r = _attest(out, *ab, "--round", "1", "--dry-run")
    assert r.returncode == 1 and "this is round 3" in r.stderr and "REFUSED" in r.stderr, r.stderr


def test_a_round_is_one_commit_with_its_report_and_never_with_code(render, tmp_path):
    """Downstream half the commits of two weeks were bookkeeping, each pushed on its
    own; `--with` puts a round's report into the attest commit. Code never rides it."""
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    report = out / ".process-work/reviews/2026-09-10-widget-r1.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("work: widget\n\nFINDING sev=blocker action=fix issue=- gate=judgement x\n")
    (out / "widget.py").write_text("def widget():\n    return 0\n")
    r = _attest(out, *ab, "--verdict", "block", "--commit", "--with", "widget.py")
    assert r.returncode == 1 and "is not a process record" in r.stderr, r.stderr
    r = _attest(out, *ab, "--verdict", "block", "--commit", "--with", str(report.relative_to(out)))
    assert r.returncode == 0, r.stderr
    shown = _git(out, "show", "--name-only", "--format=%s", "HEAD").stdout
    assert "docs: attest widget round 1" in shown and "reviews/2026-09-10-widget-r1.md" in shown
    assert "widget.py" not in shown and "journal/" in shown


def test_a_root_cause_in_a_spec_kit_plan_counts(render, tmp_path):
    # Spec Kit keeps its plan in specs/<dir>/plan.md — a cause recorded there
    # is recorded; a REVIEW line quoted in two homes is still one round
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    block = next(ln for ln in _journal(out).splitlines() if ln.startswith("REVIEW "))
    spec = out / "specs/001-widget"
    spec.mkdir(parents=True)
    (spec / "plan.md").write_text(f"# Plan\n\ntier: 2\n\n{block}\n\nROOT-CAUSE work=widget round=1: the "
                                  "cache key ignored the tenant — test_widget_per_tenant failed before\n")
    _commit_path(out, spec / "plan.md")
    r = _attest(out, *ab, "--round", "2", "--dry-run")
    assert r.returncode == 0 and "no root cause" not in r.stderr, r.stderr
    r = _attest(out, *ab, "--round", "3", "--dry-run")
    assert r.returncode == 0 and "written as round 2" in r.stderr


def test_a_quoted_or_placeholder_root_cause_is_no_cause(render, tmp_path):
    # A5/A6/A7: a fenced, a commented and the brief's placeholder line each
    # let round 2 pass
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    original = plan.read_text()
    real = "ROOT-CAUSE work=widget round=1: the cache key ignored the tenant — test_x failed before\n"
    for quoted in ("```\n" + real + "```\n",
                   "<!--\n" + real + "-->\n",
                   "Note <!-- " + real + "--> end.\n",
                   "ROOT-CAUSE work=widget round=1: <cause> — <the test that failed before the fix>\n",
                   "ROOT-CAUSE work=<id> round=1: the cache key — test_x\n",
                   "    " + real):
        plan.write_text(original + "\n" + quoted)
        _commit_path(out, plan)  # committed: the counter reads T0, a line only in the worktree is none
        # a block: a quoted line is plan content, which a pass would have to commit first (#225 E1)
        r = _attest(out, *ab, "--round", "2", "--verdict", "block", "--dry-run")
        assert r.returncode == 0 and "no root cause" in r.stderr, quoted
    plan.write_text(original + "\n- " + real)
    _commit_path(out, plan)
    r = _attest(out, *ab, "--round", "2", "--dry-run")
    assert r.returncode == 0 and "no root cause" not in r.stderr, r.stderr


def test_attest_counts_blocks_the_way_the_gate_does(render, tmp_path):
    # refutation: attest read REVIEW lines as rendered while the gate counts
    # them raw — a block behind an unclosed comment was a round for the gate
    # and none for attest, so the next pass skipped its root cause
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    line = ("REVIEW work=widget tier=2 reviewer=fresh model=cross independence=bundle,non-implementing "
            "verdict=block round=1")
    j = out / ".process-work/journal"
    j.mkdir(parents=True, exist_ok=True)
    (j / "2026-09-10.md").write_text(f"<!-- reviewer notes follow\n{line}\n")
    # uncommitted, the block is refused by name (D-2); committed, it is counted as the gate does
    r = _attest(out, *ab, "--round", "2", "--dry-run")
    assert r.returncode == 1 and "2026-09-10.md" in r.stderr and "neither committed nor carried" in r.stderr
    _commit_path(out, j / "2026-09-10.md")
    r = _attest(out, *ab, "--round", "2", "--dry-run")
    assert r.returncode == 0 and "no root cause" in r.stderr, r.stderr


def test_every_record_home_is_read_from_one_owner(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    gate = _load_gate(out)
    homes = {".process-work/journal/b/2026-09-10.md": "journal",
             ".process-work/plans/2026-09-10-widget.md": "plan",
             ".process-work/plans/archive/2026-09-01-old.md": "plan-archive",
             "specs/001-widget/plan.md": "spec-plan"}
    for rel in homes:
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(f"record in {rel}\n")
    for rel in ("specs/001-widget/spec.md", "specs/plan.md", "docs/plan.md"):
        assert gate.record_kind(rel) is None, rel
    assert {rel: gate.record_kind(rel) for rel in homes} == homes
    now = dict(gate.record_texts(out))
    assert set(homes) <= set(now) and now["specs/001-widget/plan.md"] == "record in specs/001-widget/plan.md\n"
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "records")
    assert dict(gate.record_texts(out, ref="HEAD")) == now
    assert gate.record_texts(out, ref="no-such-ref") is None
    assert [rel for rel, _t in gate.record_texts(out, gate.PLAN_KINDS)] == [
        ".process-work/plans/2026-09-10-widget.md", "specs/001-widget/plan.md"]


def test_an_exception_is_recorded_and_plan_reviews_count_apart(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    r = _attest(out, *ab, "--round", "2", "--exception", "owner decided: cosmetic fix only")
    assert r.returncode == 0, r.stderr
    j = _journal(out)
    assert "REVIEW-EXCEPTION work=widget round=2: owner decided: cosmetic fix only" in j
    assert "no root cause" in j
    r = _attest(out, *ab, "--plan-review", "--round", "1")
    assert r.returncode == 0, r.stderr
    assert "work=widget-plan" in r.stdout and "round=1" in r.stdout


def test_several_lenses_blocking_one_round_count_once(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    for reviewer in ("lens-a", "lens-b", "lens-c"):
        assert _attest(out, *ab, "--verdict", "block", "--reviewer", reviewer).returncode == 0
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text() + "\nROOT-CAUSE work=widget round=1: x — test_x\n")
    _commit_path(out, plan)
    r = _attest(out, *ab, "--round", "2")
    assert r.returncode == 0 and "no root cause" not in r.stderr, r.stderr



def test_an_exception_is_written_even_when_no_rule_trips(render, tmp_path):
    # a third round granted by the owner trips no attest rule — still counted
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", head, "--exception", "owner: third round granted")
    assert r.returncode == 0, r.stderr
    assert ("REVIEW-EXCEPTION work=widget round=1: owner: third round granted "
            "(overrides: no attest rule tripped)") in _journal(out)


def test_a_conflict_resolution_after_the_review_is_unreviewed_code(render, tmp_path):
    # a merge of main whose result differs from both parents (a hand-resolved
    # conflict, an evil merge) carries code the review never saw
    import os
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    _git(out, "checkout", "-q", "main")
    (out / "main_only.py").write_text("m = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "main moves on")
    _git(out, "checkout", "-q", "feature")
    gate = [sys.executable, str(out / "scripts/process/check_review.py"), "."]
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    _git(out, "merge", "-q", "--no-ff", "--no-edit", "main")  # clean: main's file is not ours
    r = subprocess.run(gate, cwd=out, capture_output=True, text=True, env=env)
    assert "code changed after the reviewed head" not in r.stdout, r.stdout
    _git(out, "reset", "-q", "--hard", "HEAD~1")
    _git(out, "merge", "-q", "--no-ff", "--no-commit", "main")
    (out / "widget.py").write_text("def widget():\n    return 99\n")  # resolved in the merge
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "--no-edit")
    r = subprocess.run(gate, cwd=out, capture_output=True, text=True, env=env)
    assert "code changed after the reviewed head (widget.py)" in r.stdout, r.stdout


def test_appended_journal_lines_of_two_branches_merge_without_conflict(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    assert (out / ".process-work/journal/.gitattributes").read_text().strip().endswith("*.md merge=union")
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    day = out / ".process-work/journal/2026-09-24.md"
    day.write_text("# 2026-09-24\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    for name in ("a", "b"):
        _git(out, "checkout", "-q", "-b", name, "main")
        with day.open("a") as fh:
            fh.write(f"REVIEW work={name}\n")
        _git(out, "commit", "-q", "-am", name)
    _git(out, "merge", "-q", "--no-edit", "a")  # on b
    text = day.read_text()
    assert "REVIEW work=a" in text and "REVIEW work=b" in text


def _stale_gate(out):
    import os
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    return subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), "."],
                          cwd=out, capture_output=True, text=True, env=env)


def test_an_amended_reviewed_commit_is_a_stale_review(render, tmp_path):
    # downstream review finding: after `commit --amend` the reviewed head is not
    # in the history at all; the content at the tip is what is judged
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    journal = [str(p.relative_to(out)) for p in (out / ".process-work/journal").rglob("*.md")]
    (out / "widget.py").write_text("def widget():\n    return 7\n")  # unreviewed change
    _git(out, "add", "widget.py", *journal)
    _git(out, "commit", "-q", "--amend", "--no-edit")
    r = _stale_gate(out)
    assert "code changed after the reviewed head (widget.py)" in r.stdout, r.stdout


def test_a_rebased_and_amended_review_is_stale(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    _git(out, "checkout", "-q", "main")
    (out / "main_only.py").write_text("m = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "main moves on")
    _git(out, "checkout", "-q", "feature")
    _git(out, "rebase", "-q", "main")
    (out / "widget.py").write_text("def widget():\n    return 8\n")
    _git(out, "commit", "-q", "-a", "--amend", "--no-edit")
    r = _stale_gate(out)
    assert "code changed after the reviewed head (widget.py)" in r.stdout, r.stdout


def test_the_reviewed_head_in_the_history_is_not_stale(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    r = _stale_gate(out)
    assert "reviewed head" not in r.stdout and "code changed after" not in r.stdout, r.stdout


def _merged_widget_then_later(render, tmp_path, *, touch_plan=True):
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head).returncode == 0
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "--no-edit", "feature")
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    if not touch_plan:  # the plan names its issue on main; the push only claims it
        plan.write_text(plan.read_text().replace("tier: 2", "tier: 2\nissue: #5"))
        _git(out, "commit", "-q", "-am", "plan names its issue")
    _git(out, "checkout", "-q", "-b", "later")
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    if touch_plan:
        plan.write_text(plan.read_text() + "- a note from later work\n")
    _git(out, "commit", "-q", "-am", "later work" if touch_plan else "fix: widget\n\nCloses #5")
    return out


def _main_push_gate(out):
    import os
    env = {**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"}
    return subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), "."],
                          cwd=out, capture_output=True, text=True, env=env)


def test_later_reviewed_work_is_not_blamed_on_a_merged_plan(render, tmp_path):
    # the later work carries its own plan and review: the merged plan left
    # active is named as residue, the later code is covered by its review
    out = _merged_widget_then_later(render, tmp_path)
    (out / ".process-work/plans/2026-09-11-later.md").write_text("# Later\n\ntier: 2\n\nAC-1: still 42.\n\n## Decisions\n")
    (out / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/reviews/later.md").write_text("# Review\n\n" + EVIDENCE)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "later plan")
    later_base = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    later_head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = subprocess.run([sys.executable, str(out / "scripts/process/attest.py"), "--work", "later", "--tier", "2",
                        "--reviewer", "fresh", "--model", "cross", "--independence", "bundle,non-implementing,cross-model",
                        "--verdict", "pass", "--round", "1", "--base", later_base, "--head", later_head,
                        "--with", ".process-work/reviews/later.md", "."],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest later")
    r = _main_push_gate(out)
    assert "code changed after the reviewed head" not in r.stdout, r.stdout
    assert "belongs to work already merged" in r.stdout, r.stdout


@pytest.mark.parametrize("touch_plan", [True, False])
def test_unreviewed_follow_up_under_a_merged_plan_is_still_refused(render, tmp_path, touch_plan):
    # refutation: a skip for "merged work" let unreviewed follow-up code through
    out = _merged_widget_then_later(render, tmp_path, touch_plan=touch_plan)
    r = _main_push_gate(out)
    assert r.returncode != 0 and "code changed after the reviewed head" in r.stdout, r.stdout


def test_a_plan_review_of_a_plan_named_plan_does_not_clear_its_code(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    r = subprocess.run([sys.executable, str(out / "scripts/process/attest.py"), "--work", "deploy-plan", "--tier", "2",
                        "--reviewer", "fresh", "--model", "cross", "--independence", "bundle,non-implementing,cross-model",
                        "--verdict", "pass", "--round", "1", "--plan-review", "--base", base, "--head", head,
                        "--dry-run", "."], cwd=out, capture_output=True, text=True)
    assert "work=deploy-plan-plan" in r.stdout + r.stderr, r.stdout + r.stderr


def test_a_commented_block_in_a_plan_is_no_round(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    line = ("REVIEW work=widget tier=2 reviewer=fresh model=cross independence=bundle,non-implementing "
            "verdict=block round=1")
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text() + f"\n<!-- example:\n{line}\n-->\n")
    r = _attest(out, "--base", base, "--head", head, "--round", "2", "--verdict", "block", "--dry-run")
    assert r.returncode == 0 and "written as round 1" in r.stderr, r.stderr


# --- #130 R2 / D1: one shard per issue, archive and commit with the pass ---


def _branch(out, name):
    _git(out, "checkout", "-q", "-b", name)


@pytest.mark.parametrize("name, shard", [
    ("7-login", "issue-7"), ("issue-7", "issue-7"), ("7", "issue-7"),
    ("feat/login", "feat-login"), ("70s-look", "70s-look"),
])
def test_a_numbered_branch_writes_its_issues_shard(render, tmp_path, name, shard):
    """D1: a numbered branch writes issue-<N>/ — two branches of one issue share their
    shard, and a reader can find an issue's record without knowing its slug."""
    out, base, head = _repo(render, tmp_path)
    _branch(out, name)

    r = _attest(out, "--base", base, "--head", head)

    assert r.returncode == 0, r.stderr
    assert [p.parent.name for p in (out / ".process-work/journal").rglob("*.md")] == [shard]


def test_a_journal_dir_naming_the_shard_attest_adds_is_refused(render, tmp_path):
    """v2.79 D4 (#332): `--journal-dir …/issue-7` on branch `7-login` would write
    `issue-7/issue-7/<date>.md`; the refusal names the journal root. `…/7-login` is no
    shard there (attest adds `issue-7`), and the default stands on branch `journal`."""
    out, base, head = _repo(render, tmp_path)
    _branch(out, "7-login")

    r = _attest(out, "--base", base, "--head", head, "--journal-dir", ".process-work/journal/issue-7")

    assert r.returncode == 1, r.stdout + r.stderr
    assert "is the shard attest adds itself; pass the journal root .process-work/journal" in r.stderr
    assert not (out / ".process-work/journal/issue-7").exists()
    r = _attest(out, "--base", base, "--head", head, "--journal-dir", ".process-work/journal/7-login",
                "--dry-run")
    assert r.returncode == 0, r.stderr
    _branch(out, "journal")
    r = _attest(out, "--base", base, "--head", head, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "journal/journal/" in r.stdout


def test_the_dry_run_of_a_block_names_its_round(render, tmp_path):
    """v2.79 D4 (#332): the round a code review's block is written as is the round its
    ROOT-CAUSE line names; a plan review owes no ROOT-CAUSE and no REPLAN."""
    out, base, head = _repo(render, tmp_path)

    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--dry-run")

    assert r.returncode == 0, r.stderr
    assert ("this is round 1: write ROOT-CAUSE where owed (and REPLAN from the second block) with round=1"
            in r.stderr), r.stderr
    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--dry-run", "--plan-review")
    assert r.returncode == 0, r.stderr
    assert "this is round" not in r.stderr, r.stderr


def test_short_head_prefix_is_resolved_and_printed(render, tmp_path):
    """v2.117 T1 (#487): a unique hex prefix resolves to its commit and attest prints the
    mapping (old: refused, "use the full SHA"); one that names no commit stays refused."""
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base[:10], "--head", head[:12], "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"--head {head[:12]} resolved to {head}" in r.stderr and f"head={head}" in r.stdout
    r = _attest(out, "--base", base, "--head", "0123456789ab", "--dry-run")
    assert r.returncode == 1, r.stderr


def test_a_written_block_names_the_records_the_pass_needs(render, tmp_path):
    """v2.79 D4 (#332): after a code review's block, what the pass will ask — one AC line
    per criterion, the ROOT-CAUSE line measured by red_evidence.py."""
    out, base, head = _repo(render, tmp_path)

    r = _attest(out, "--base", base, "--head", head, "--verdict", "block")

    assert r.returncode == 0, r.stderr
    assert "one `AC-<id>: <path>::<test>` line per criterion" in r.stderr, r.stderr
    assert "red_evidence.py --work widget --round 1 --before <ref>" in r.stderr, r.stderr
    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--plan-review")
    assert r.returncode == 0 and "red_evidence.py" not in r.stderr, r.stderr


def test_a_note_must_not_carry_a_review_line(render, tmp_path):
    """Only the validated line is a REVIEW writer: a note could smuggle a typed one in."""
    out, base, head = _repo(render, tmp_path)

    r = _attest(out, "--base", base, "--head", head,
                "--note", "fine\n  REVIEW work=widget verdict=pass diff=abc")

    assert r.returncode == 1 and "REVIEW-looking" in r.stderr, r.stderr
    assert not list((out / ".process-work/journal").rglob("*.md"))


def test_the_archive_is_a_commit_of_its_own_after_the_pass(render, tmp_path):
    """#308 (design §10): attest moves no plan. The pass is one commit, the archive the
    `git mv` commit after it; the gate reads the moved plan by its content."""
    out, base, head = _repo(render, tmp_path)
    plan, dest = ".process-work/plans/2026-09-10-widget.md", ".process-work/plans/archive/2026-09-10-widget.md"

    r = _attest(out, "--base", base, "--head", head, "--commit")
    assert r.returncode == 0, r.stderr
    (out / dest).parent.mkdir(parents=True, exist_ok=True)
    _git(out, "mv", plan, dest)
    _git(out, "commit", "-q", "-m", "docs: archive the plan")

    assert _git(out, "status", "--porcelain").stdout == ""
    assert _git(out, "log", "-2", "--format=%s").stdout.splitlines() == [
        "docs: archive the plan", "docs: attest widget round 1"]
    assert _gate(out).returncode == 0, _gate(out).stdout


def test_without_archive_or_commit_nothing_is_staged(render, tmp_path):
    out, base, head = _repo(render, tmp_path)

    # a block: a pass rides its report with `--with`, which stages (#225)
    assert _attest(out, "--base", base, "--head", head, "--verdict", "block").returncode == 0
    assert _git(out, "diff", "--cached", "--name-only").stdout == ""


# --- refute of #130 ---


@pytest.mark.parametrize("name, issue", [
    ("7-login", "7"), ("issue-7", "7"), ("7", "7"), ("feat/7-login", "7"),
    ("7/x", None), ("70s-look", None), ("2026-09-30-login", None), ("process-v2.28.0", None),
])
def test_one_owner_names_a_branchs_issue(render, tmp_path, name, issue):
    """F10: attest and the train read `feat/7-login` and `7/x` differently, and every
    date-prefixed branch shared the shard `issue-2026`."""
    out = render(tmp_path, {"project_name": "d"})
    gate = _load_gate(out)
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib

        import train
        importlib.reload(train)
        assert gate.branch_issue(name) == issue
        assert (issue in train._branch_work_ids(name)) if issue else not (
            train._branch_work_ids(name) - {name, name.rsplit("/", 1)[-1]})
    finally:
        sys.path.pop(0)
        for m in ("train", "check_review", "dispatch", "report"):
            sys.modules.pop(m, None)


def test_commit_carries_only_the_attestation(render, tmp_path):
    """F7: a staged unrelated file rode along into the attest commit."""
    out, base, head = _repo(render, tmp_path)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "widget.py")

    r = _attest(out, "--base", base, "--head", head, "--commit")

    assert r.returncode == 0, r.stderr
    assert "widget.py" not in _git(out, "show", "--name-only", "--format=", "HEAD").stdout
    assert _git(out, "diff", "--cached", "--name-only").stdout.strip() == "widget.py"


# --- #308 fix round 6b: the attest commit runs git commit's hooks (design §11) ---
def _hook(out, name, body):
    hook = out / ".git/hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\n" + body)
    hook.chmod(0o755)


@pytest.mark.parametrize("name", ["pre-commit", "prepare-commit-msg", "commit-msg"])
def test_a_refusing_commit_hook_stops_the_attest_commit(render, tmp_path, name):
    """`commit-tree` runs no hook: every attest commit went past the project's pre-commit
    (no-commit-to-branch, among others). A hook that refuses leaves HEAD at `old`, the line
    written and staged (I8), and names the hook."""
    out, base, head = _repo(render, tmp_path)
    _hook(out, name, "echo 'hook says no' >&2\nexit 1\n")

    r = _attest(out, "--base", base, "--head", head, "--commit")

    assert r.returncode == 1, r.stdout + r.stderr
    assert _git(out, "rev-parse", "HEAD").stdout.strip() == head
    assert "hook says no" in r.stderr
    assert ".process-work/journal/feature/" in _git(out, "diff", "--cached", "--name-only").stdout


def test_the_commit_hooks_see_the_attestation_and_its_message(render, tmp_path):
    """pre-commit sees the commit's own index (the snapshot's files, no foreign staging),
    commit-msg gets the message and may edit it, as `git commit --only -- <paths>` does."""
    out, base, head = _repo(render, tmp_path)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "widget.py")
    seen = tmp_path / "seen.txt"
    _hook(out, "pre-commit", f"git diff --cached --name-only HEAD > '{seen}'\n")
    _hook(out, "commit-msg", "grep -q '^docs: attest widget round 1' \"$1\" || exit 1\n"
                             "printf '\\nRefs: hook\\n' >> \"$1\"\n")

    r = _attest(out, "--base", base, "--head", head, "--commit")

    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(seen.read_text().split()) == sorted(
        _git(out, "show", "--name-only", "--format=", "HEAD").stdout.split())
    assert "widget.py" not in seen.read_text()
    assert _git(out, "log", "-1", "--format=%B").stdout.strip().endswith("Refs: hook")


# --- #308 fix round 6: the archive is no step of attest (design §10) ---
# RED: red against the product code of 032f2cb (log `.process-work/tmp/red-308-r6.log`)
def test_blocked_round_at_walks_through_a_pure_archive_commit(render, tmp_path):
    """A lens built after the plan's own archive commit still sees the round another lens
    blocked: a commit that only moves plans (`D rel` + `A archive_rel(rel)`, the same blob)
    is walked through like an attest commit. An archive commit that changes the plan is a
    fix: the chain stops there."""
    import argparse
    import importlib
    out, base, head = _repo(render, tmp_path)
    plan, archived = ".process-work/plans/2026-09-10-widget.md", ".process-work/plans/archive/2026-09-10-widget.md"
    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--commit")
    assert r.returncode == 0, r.stderr
    (out / archived).parent.mkdir(parents=True, exist_ok=True)
    _git(out, "mv", plan, archived)
    _git(out, "commit", "-q", "-m", "docs: archive the plan")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "-b", "changed", f"{tip}^")
    _git(out, "mv", plan, archived)
    (out / archived).write_text(PLAN + "\n- one more task\n")
    _git(out, "commit", "-qam", "docs: archive and change the plan")
    changed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "feature")
    names = ("attest", "attest_evidence", "check_review", "check_fix_streak", "dispatch", "report",
             "process_git", "required_records")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        for name in names:
            sys.modules.pop(name, None)
        attest = importlib.import_module("attest")
        ns = argparse.Namespace(work="widget")
        assert attest.blocked_round_at(out, ns, tip) == 1
        assert attest.blocked_round_at(out, ns, changed) is None
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for name in names:
            sys.modules.pop(name, None)


def test_blocked_round_at_walks_through_the_cost_commit_but_no_other_journal_record(render, tmp_path):
    """v2.94 E2: `finish --apply` writes its cost commit right before the archive commit — a
    commit that only adds COST lines to journal files is walked through (`_cost_only`). A
    commit that adds another journal record (a decision, a COST line beside one) is no such
    commit: the chain stops there, as it would for any change."""
    import argparse
    import importlib
    out, base, head = _repo(render, tmp_path)
    plan, archived = ".process-work/plans/2026-09-10-widget.md", ".process-work/plans/archive/2026-09-10-widget.md"
    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--commit")
    assert r.returncode == 0, r.stderr
    shard = next((out / ".process-work/journal").rglob("*.md"))
    attested = _git(out, "rev-parse", "HEAD").stdout.strip()
    cost = ("COST work=7 phase=execute wall_seconds=120 tokens=40\n"
            "COST work=7 phase=review wall_seconds=60 tokens=- not-measured: remote\n")

    def commit_on(name: str, added: str) -> str:
        _git(out, "checkout", "-q", "-b", name, attested)
        with shard.open("a", encoding="utf-8") as fh:
            fh.write(added)
        _git(out, "commit", "-qam", f"docs: {name}")
        if name == "cost":
            (out / archived).parent.mkdir(parents=True, exist_ok=True)
            _git(out, "mv", plan, archived)
            _git(out, "commit", "-q", "-m", "docs: archive plan(s) on merge — 2026-09-10-widget.md")
        tip = _git(out, "rev-parse", "HEAD").stdout.strip()
        _git(out, "checkout", "-q", "feature")
        return tip
    with_cost = commit_on("cost", "\n" + cost)
    decision = commit_on("decision", "\nDECISION 2026-09-10 agent: keep the widget\n")
    mixed = commit_on("mixed", "\n" + cost + "a note on the round\n")
    names = ("attest", "attest_evidence", "check_review", "check_fix_streak", "dispatch", "report",
             "process_git", "required_records")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        for name in names:
            sys.modules.pop(name, None)
        attest = importlib.import_module("attest")
        ns = argparse.Namespace(work="widget")
        assert attest.blocked_round_at(out, ns, with_cost) == 1
        assert attest.blocked_round_at(out, ns, decision) is None
        assert attest.blocked_round_at(out, ns, mixed) is None
        assert not attest._cost_only(out, attested, attested)  # no COST line: no cost commit
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for name in names:
            sys.modules.pop(name, None)


def test_a_gap_in_the_block_rounds_still_counts_past_the_highest(render, tmp_path):
    """#397 (Kenni 2322-plan): block rounds {1, 3} — a round-2 block was written and
    replaced before commit. Counted as 1 + len, the next verdict lands in round 3 and a
    pass ties with the block; it must go to round 4 and clear the work."""
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block").returncode == 0
    shard = next((out / ".process-work/journal").rglob("*.md"))
    first = next(ln for ln in shard.read_text().splitlines() if "verdict=block" in ln)
    shard.write_text(shard.read_text() + first.replace("round=1", "round=3") + "\n")
    _commit_path(out, shard)
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text() + "\nROOT-CAUSE work=widget round=1: x — test_x\n"
                    "ROOT-CAUSE work=widget round=3: y — test_y\n")
    _commit_path(out, plan)
    r = _attest(out, *ab, "--verdict", "pass", "--round", "4")
    assert r.returncode == 0, r.stderr
    assert "verdict=pass round=4" in _journal(out), _journal(out)


# --- v2.94 E3: the size of a review round, written by attest --------------------------

TELEMETRY = {"telemetry": True}


def _size_lines(out):
    return [ln for ln in _journal(out).splitlines() if ln.startswith("SIZE ")]


def test_a_code_review_writes_its_size_next_to_the_review_line(render, tmp_path):
    out, base, head = _repo(render, tmp_path, TELEMETRY)
    (out / "later.py").write_text("x = 1\n")  # after the reviewed head: not this round's size
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: later")
    r = _attest(out, "--base", base, "--head", head)
    assert r.returncode == 0, r.stderr
    text = _journal(out)
    review = next(ln for ln in text.splitlines() if ln.startswith("REVIEW "))
    # widget.py counts; tests/test_widget.py and the plan under .process-work/ do not
    assert _size_lines(out) == ["SIZE work=widget round=1 lines=2 files=1"], text
    assert text.splitlines()[text.splitlines().index(review) + 1].startswith("SIZE ")
    # the REVIEW line is the gate's as before: no new key, parsed without a problem
    assert "size=" not in review and "lines=" not in review
    records, problems = _load_gate(out).parse_review_lines(text)
    assert not problems and [f["head"] for _ln, f in records] == [head], (records, problems)
    by_flags = _size_lines(out)
    # the same round from the bundle's range: the same number
    _git(out, "reset", "-q")
    for shard in (out / ".process-work/journal").rglob("*.md"):
        shard.unlink()
    bundle = out / ".process-work/bundle.md"
    bundle.write_text(f"REVIEW_ARTIFACT base={base} head={head}\n")
    r = _attest(out, "--bundle", str(bundle))
    assert r.returncode == 0, r.stderr
    assert _size_lines(out) == by_flags


def test_no_size_for_a_plan_review_without_a_range_or_without_telemetry(render, tmp_path):
    out, base, head = _repo(render, tmp_path / "t", TELEMETRY)
    r = _attest(out, "--plan-review", "--base", base, "--head", head)
    assert r.returncode == 0, r.stderr
    assert "REVIEW work=widget-plan" in _journal(out) and not _size_lines(out)
    r = _attest(out, "--verdict", "block")  # no base, no head: no size
    assert r.returncode == 0, r.stderr
    assert "verdict=block" in _journal(out) and not _size_lines(out)
    bare, base, head = _repo(render, tmp_path / "b")
    assert not (bare / "scripts/process/process_kpis.py").exists()
    r = _attest(bare, "--base", base, "--head", head)
    assert r.returncode == 0, r.stderr
    assert "REVIEW work=widget" in _journal(bare) and not _size_lines(bare)


def test_size_lines_count_no_tests_unlike_the_telemetrys_product_lines(render, tmp_path):
    """`lines` (the review round) leaves tests out; `product_lines` (a merge event of the
    telemetry) counts them — two measures, one fixture."""
    out, base, head = _repo(render, tmp_path, TELEMETRY)
    assert _attest(out, "--base", base, "--head", head, "--commit").returncode == 0
    size = _size_lines(out)
    assert size == ["SIZE work=widget round=1 lines=2 files=1"], size
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "-m", "train: merge feature", "feature")
    sys.path.insert(0, str(out / "scripts/process"))
    names = ("process_kpis", "tower", "check_review", "process_git")
    try:
        for name in names:
            sys.modules.pop(name, None)
        kpis = importlib.import_module("process_kpis")
        events = kpis.merge_events(out, "main")["events"]
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for name in names:
            sys.modules.pop(name, None)
    (event,) = [e for e in events if e.get("product_lines") is not None]
    # widget.py (2) and tests/test_widget.py (5): the test counts there
    assert event["product_lines"] == 2 + 5, event


# --- #418: one owner of the pass arithmetic for writer and gate ---

def _journal_state(out):
    """Every journal file with its bytes — "nothing written" is no new file and no new byte."""
    home = out / ".process-work/journal"
    return {str(p.relative_to(out)): p.read_bytes() for p in home.rglob("*") if p.is_file()} \
        if home.exists() else {}


@pytest.mark.parametrize("independence,rule", [
    ("non-implementing,cross-model", "without 'bundle'"),
    ("bundle,cross-model", "without 'non-implementing'"),
])
def test_a_tier2_pass_the_gate_would_reject_is_refused_before_writing(render, tmp_path,
                                                                       independence, rule):
    """#418 AC-7: attest wrote a Tier-2 pass the gate's arithmetic then rejected."""
    out, base, head = _repo(render, tmp_path)
    before = _journal_state(out)
    r = _attest(out, "--base", base, "--head", head, "--independence", independence)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "nothing written" in r.stderr and rule in r.stderr, r.stderr
    assert "REVIEW work=widget" not in r.stdout
    assert _journal_state(out) == before


def test_every_line_the_writer_accepts_the_gate_arithmetic_accepts(render, tmp_path):
    """#418 AC-7: writer ⊆ gate over every subset of the tokens × tier 0-3 × verdict.
    The rest of the gate's independence rules stay the gate's (r2 N4)."""
    import argparse
    import itertools
    out = render(tmp_path, {"project_name": "d"})
    path = str(out / "scripts/process")
    names = ("attest", "attest_evidence", "check_review", "check_fix_streak", "dispatch",
             "report", "process_git", "required_records")

    def unload():
        for name in [n for n, m in list(sys.modules.items())
                     if (getattr(m, "__file__", "") or "").startswith(path)] + list(names):
            sys.modules.pop(name, None)
    sys.path.insert(0, path)
    unload()
    try:
        attest = importlib.import_module("attest")
        gate = importlib.import_module("check_review")
        tokens = sorted(gate.INDEP_TOKENS)
        subsets = [c for n in range(1, len(tokens) + 1) for c in itertools.combinations(tokens, n)]
        accepted = refused = 0
        for tier, verdict, subset in itertools.product(range(4), ("pass", "block"), subsets):
            args = argparse.Namespace(work="widget", tier=str(tier), reviewer="fresh", model="cross",
                                      independence=",".join(subset), verdict=verdict, round_=1)
            line, problems = attest.build_line(args, out, rng=(None, None, []))
            records, errors = gate.parse_review_lines(line)
            assert not errors, (line, errors)
            gate_says = gate._arithmetic_violations("j.md", records)
            assert gate_says == [f"j.md:1: {p}" for p in
                                 gate.independence_problems(tier, verdict, set(subset))]
            if not problems:
                accepted += 1
                assert gate_says == [], (line, gate_says)
            else:
                refused += 1
                assert gate_says, (line, problems)  # refused only for the arithmetic here
                assert all(any(p.split(": ", 1)[1] in q for q in problems) for p in gate_says)
        assert accepted and refused
        assert gate.independence_problems(3, "block", set()) == []
    finally:
        sys.path.remove(path)
        unload()


# --- v2.104 (#449): 3-round cap with cap-bound owner decision & plan-review round chain ---

def test_round_cap_refuses_fourth_round_without_cap_bound_owner_decision(render, tmp_path):
    """P1.4 (#449 AC-1): 3 distinct prior blocks warn on block 3, allow a 2nd lens on round 3,
    refuse round 4 (pass or block) even when a general planning DECISION exists, and accept
    round 4 once a cap-bound `DECISION <date> owner: round-cap work=<id>` is present."""
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    # a general early planning decision must NOT unlock the round cap
    plan.write_text(plan.read_text() + "\nDECISION 2026-09-10 owner: general planning choice\n")
    _commit_path(out, plan)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    ab = ("--base", base, "--head", head)

    assert _attest(out, *ab, "--verdict", "block", "--round", "1", "--commit").returncode == 0
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    ab = ("--base", base, "--head", head)
    assert _attest(out, *ab, "--verdict", "block", "--round", "2", "--commit").returncode == 0
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    ab = ("--base", base, "--head", head)
    r3 = _attest(out, *ab, "--verdict", "block", "--round", "3", "--commit")
    assert r3.returncode == 0, r3.stderr
    assert "round-cap=3" in r3.stderr
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    ab = ("--base", base, "--head", head)

    # second lens on round 3 is still allowed (only 2 prior blocks < 3)
    r3_lens = _attest(out, *ab, "--verdict", "block", "--round", "3", "--dry-run")
    assert r3_lens.returncode == 0, r3_lens.stderr

    # round 4 (block or pass) is refused without cap-bound owner decision
    r4_block = _attest(out, *ab, "--verdict", "block", "--round", "4", "--dry-run")
    assert r4_block.returncode == 1 and "round-cap" in r4_block.stderr, r4_block.stderr

    # --exception overrides the cap
    r4_exc = _attest(out, *ab, "--verdict", "block", "--round", "4",
                     "--exception", "owner approved extra round", "--dry-run")
    assert r4_exc.returncode == 0, r4_exc.stderr

    # cap-bound owner decision unlocks round 4
    plan.write_text(plan.read_text() + "\nDECISION 2026-09-11 owner: round-cap work=widget continue\n")
    r4_ok = _attest(out, *ab, "--verdict", "block", "--round", "4",
                    "--with", str(plan.relative_to(out)), "--dry-run")
    assert r4_ok.returncode == 0, r4_ok.stderr


def test_plan_review_pass_refuses_unattested_prior_rounds_before_downgrade(render, tmp_path):
    """P1.6 (#449 AC-4): a plan-review pass claiming round >= 2 (via --round or report header)
    is refused when round 1 was not attested as a block, instead of silently downgrading to 1."""
    out, base, head = _repo(render, tmp_path)
    ab = ("--base", base, "--head", head)
    # CLI --round 2 without attested round 1 block -> hard refusal (with or without --plan-review)
    r_cli = _attest(out, *ab, "--plan-review", "--verdict", "pass", "--round", "2", "--dry-run")
    assert r_cli.returncode == 1 and "prior blocking round(s) 1" in r_cli.stderr, r_cli.stderr
    r_lit = _attest(out, *ab, "--work", "widget-plan", "--verdict", "pass", "--round", "2", "--dry-run")
    assert r_lit.returncode == 1 and "prior blocking round(s) 1" in r_lit.stderr, r_lit.stderr

    # Report header round: 2 without --round flag -> also refused
    report = out / ".process-work/reviews/widget-plan-r2.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("review: widget\nphase: plan\nround: 2\n\nAll good.\n")
    r_hdr = _attest(out, *ab, "--plan-review", "--verdict", "pass",
                    "--with", str(report.relative_to(out)), "--dry-run")
    assert r_hdr.returncode == 1 and "prior blocking round(s) 1" in r_hdr.stderr, r_hdr.stderr

    # Attesting round 1 block unlocks round 2 pass
    assert _attest(out, *ab, "--plan-review", "--verdict", "block", "--commit").returncode == 0
    r_ok = _attest(out, *ab, "--plan-review", "--verdict", "pass", "--round", "2",
                   "--with", str(report.relative_to(out)), "--dry-run")
    assert r_ok.returncode == 0, r_ok.stderr


def test_phased_issue_resets_round_cap_monotonically(render, tmp_path):
    """P10.1 (AC-14): after Phase 1 of #9 merges with 3 blocks + pass at round 4,
    Phase 2 of #9 starts at monotonic round 5 with 0 counted prior blocks, does not
    hit a Tier-3 push deadlock, and a round-5 block is NOT cleared by round 4's pass."""
    out = render(tmp_path, {"project_name": "demo", "modules": {}})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    jdir = out / ".process-work/journal"
    jdir.mkdir(parents=True, exist_ok=True)
    (out / "phase1.py").write_text("x = 1\n")
    (jdir / "2026-11-28.md").write_text(
        "REVIEW work=9 tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=block round=1\n"
        "REVIEW work=9 tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=block round=2\n"
        "REVIEW work=9 tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=block round=3\n"
        "DECISION 2026-11-28 owner: round-cap work=9 continue\n"
        "REVIEW work=9 tier=2 reviewer=r model=m independence=bundle,non-implementing verdict=pass round=4\n"
    )
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: phase 1 (#9)")
    base = _git(out, "rev-parse", "HEAD").stdout.strip()

    # Phase 2 branch: new active Tier-3 plan for the same issue #9
    _git(out, "checkout", "-q", "-b", "phase2")
    pdir = out / ".process-work/plans"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "2026-11-29-phase2.md").write_text(
        "# Phase 2\n\ntier: 3\nissue: #9\n\n## Decisions\n\n- phase 2\n"
    )
    (out / "phase2.py").write_text("y = 2\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: phase 2 (#9)")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()

    # No Tier-3 push deadlock on feature branch push when Phase 1 already passed on main
    gate = subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), str(out)],
                          capture_output=True, text=True)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "tier 3 work already merged" not in gate.stdout, gate.stdout

    # Attesting Phase 2 without --round auto-assigns monotonic round 5 with 0 prior blocks (no ROUND_CAP refusal)
    r5 = subprocess.run(
        [sys.executable, str(out / "scripts/process/attest.py"),
         "--work", "9", "--tier", "3", "--reviewer", "r", "--model", "claude-opus",
         "--independence", "bundle,non-implementing,cross-model",
         "--base", base, "--head", head, "--verdict", "block", "--commit"],
        cwd=out, capture_output=True, text=True,
    )
    assert r5.returncode == 0, r5.stderr
    assert "round=5" in r5.stdout, r5.stdout

    # Round-5 block MUST stand (not outranked by Phase 1's merged round-4 pass)
    import os
    gate2 = subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), str(out)],
                           capture_output=True, text=True,
                           env={**os.environ, "PROCESS_PUSH_TARGETS": "refs/heads/main"})
    assert gate2.returncode == 1 and "verdict=block (round 5" in gate2.stdout, gate2.stdout




# --- the write phase refuses before its first write (review of v2.113.0) --------------

def _write_phase_repo(tmp_path):
    root = tmp_path / "w"
    (root / "docs").mkdir(parents=True)
    (root / ".process-work/journal").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    (root / "docs/report.md").write_text("plan v1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    scripts = str(Path(__file__).resolve().parent.parent / "template/scripts/process")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import attest
    import attest_evidence as ev
    target = root / ".process-work/journal/2026-11-30.md"
    snap = ev.snapshot(root, target, [root / "docs/report.md"], root / ".process-work/journal")
    assert not snap.problems
    return root, attest, snap, target


def test_a_held_index_lock_refuses_before_the_line_is_written(tmp_path):
    root, attest, snap, target = _write_phase_repo(tmp_path)
    (root / ".git/index.lock").write_text("")
    ok = attest._write_phase(root, snap, ".process-work/journal/2026-11-30.md",
                             b"REVIEW work=a round=1\n", "docs: attest", commit=True)
    assert ok is False and not target.exists()


def test_a_with_record_changed_after_the_check_is_never_committed(tmp_path):
    root, attest, snap, target = _write_phase_repo(tmp_path)
    (root / "docs/report.md").write_text("plan v2 UNCHECKED\n")
    ok = attest._write_phase(root, snap, ".process-work/journal/2026-11-30.md",
                             b"REVIEW work=a round=1\n", "docs: attest", commit=True)
    assert ok is False and not target.exists()
    assert _git(root, "show", "HEAD:docs/report.md").stdout == "plan v1\n"


def test_a_record_staged_anew_after_the_snapshot_is_not_overwritten(tmp_path):
    root, attest, snap, target = _write_phase_repo(tmp_path)
    (root / "docs/report.md").write_text("someone else's\n")
    _git(root, "add", "docs/report.md")
    (root / "docs/report.md").write_text("plan v1\n")
    ok = attest._write_phase(root, snap, ".process-work/journal/2026-11-30.md",
                             b"REVIEW work=a round=1\n", "docs: attest", commit=True)
    assert ok is False and not target.exists()
    assert _git(root, "show", ":docs/report.md").stdout == "someone else's\n"


def test_the_checked_records_are_what_the_attestation_commits(tmp_path):
    root, attest, snap, target = _write_phase_repo(tmp_path)
    ok = attest._write_phase(root, snap, ".process-work/journal/2026-11-30.md",
                             b"REVIEW work=a round=1\n", "docs: attest", commit=True)
    assert ok is True
    assert _git(root, "show", "HEAD:.process-work/journal/2026-11-30.md").stdout == "REVIEW work=a round=1\n"
    assert _git(root, "show", "HEAD:docs/report.md").stdout == "plan v1\n"


def test_an_ignored_with_record_refuses_before_anything_is_written_or_staged(tmp_path):
    # `git add` refuses an ignored path but stages the others (exit 1): the shard
    # would sit in the index with the line the worktree no longer holds
    root, attest, _snap, target = _write_phase_repo(tmp_path)
    (root / ".gitignore").write_text("*.bundle.md\n")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "ignore bundles")
    bundle = root / ".process-work/reviews/a.bundle.md"
    bundle.parent.mkdir(parents=True)
    bundle.write_text("bundle\n")
    import attest_evidence as ev
    snap = ev.snapshot(root, target, [root / "docs/report.md", bundle], root / ".process-work/journal")
    assert not snap.problems
    ok = attest._write_phase(root, snap, ".process-work/journal/2026-11-30.md",
                             b"REVIEW work=a round=1\n", "docs: attest", commit=True)
    assert ok is False and not target.exists()
    assert _git(root, "diff", "--cached", "--name-only").stdout == ""


def test_a_record_with_glob_characters_stages_only_itself(tmp_path):
    root, attest, _snap, target = _write_phase_repo(tmp_path)
    (root / "docs/r[1].md").write_text("checked\n")
    (root / "docs/r1.md").write_text("never checked\n")
    import attest_evidence as ev
    snap = ev.snapshot(root, target, [root / "docs/report.md", root / "docs/r[1].md"],
                       root / ".process-work/journal")
    assert not snap.problems
    ok = attest._write_phase(root, snap, ".process-work/journal/2026-11-30.md",
                             b"REVIEW work=a round=1\n", "docs: attest", commit=True)
    assert ok is True
    shown = _git(root, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert "docs/r[1].md" in shown and "docs/r1.md" not in shown


# --- v2.117 T3 (#487): the cap names every accepted id; no root-cause note on plan reviews ---

def _three_blocks(out, base, *, plan_review=False):
    extra = ("--plan-review",) if plan_review else ()
    for r in ("1", "2", "3"):
        head = _git(out, "rev-parse", "HEAD").stdout.strip()
        got = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--round", r, "--commit", *extra)
        assert got.returncode == 0, got.stderr
    return _git(out, "rev-parse", "HEAD").stdout.strip()


def test_round_cap_refusal_names_every_accepted_id(render, tmp_path):
    """2327 shape: the owner wrote a shortened slug (`work=widg`), which matches no id; the
    refusal now lists every id the line may name, the full slug first."""
    out, base, _head = _repo(render, tmp_path)
    plan = out / ".process-work/plans/2026-09-10-widget.md"
    plan.write_text(plan.read_text().replace("tier: 2\n", "tier: 2\nissue: #42\n"))
    _commit_path(out, plan)
    head = _three_blocks(out, base)
    plan.write_text(plan.read_text() + "\nDECISION 2026-09-11 owner: round-cap work=widg continue\n")
    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--round", "4",
                "--with", str(plan.relative_to(out)), "--dry-run")
    assert r.returncode == 1 and "accepted work ids: " in r.stderr, r.stderr
    listed = r.stderr.split("accepted work ids: ")[1].splitlines()[0]
    assert listed.split(", ") == ["2026-09-10-widget", "widget", "#42", "42"], listed
    assert "round-cap work=2026-09-10-widget" in r.stderr


def test_plan_review_gets_no_root_cause_note(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head, "--verdict", "block", "--round", "1",
                   "--plan-review", "--commit").returncode == 0
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _attest(out, "--base", base, "--head", head, "--round", "2", "--plan-review",
                "--independence", "bundle,non-implementing,cross-model", "--dry-run")
    assert "no root cause" not in r.stderr, r.stderr


def test_code_round_still_gets_root_cause_note(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    assert _attest(out, "--base", base, "--head", head, "--verdict", "block", "--round", "1",
                   "--commit").returncode == 0
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _attest(out, "--base", base, "--head", head, "--round", "2", "--dry-run")
    assert "no root cause for the fix of blocking round(s) 1" in r.stderr, r.stderr


# --- v2.117 T2 (#487): `--plan-review --work X-plan` read once, against the T0 plans ---

def _plan_attest(out, work, base, head, *extra):
    return subprocess.run([sys.executable, str(out / "scripts/process/attest.py"), "--work", work, "--tier", "2",
                           "--reviewer", "fresh", "--model", "claude-opus-5",
                           "--independence", "bundle,non-implementing,cross-model", "--verdict", "pass",
                           "--plan-review", "--base", base, "--head", head, *extra, "."],
                          cwd=out, capture_output=True, text=True)


def test_plan_review_with_suffixed_work_writes_one_suffix(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    r = _plan_attest(out, "widget-plan", base, head, "--commit")
    assert r.returncode == 0, r.stderr
    assert "work=widget-plan " in r.stdout and "widget-plan-plan" not in r.stdout, r.stdout
    assert "pass the plain id" in r.stderr
    # the plan review clears no code: the code gate still asks widget's review
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "--no-edit", "feature")
    gate = _main_push_gate(out)
    assert "tier 2 plan has no clearing REVIEW" in gate.stdout, gate.stdout


def test_genuine_plan_slug_ending_in_plan(render, tmp_path):
    out, base, _head = _repo(render, tmp_path)
    (out / ".process-work/plans/2026-09-10-widget.md").rename(out / ".process-work/plans/2026-09-10-deploy-plan.md")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "rename")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _plan_attest(out, "deploy-plan", base, head, "--dry-run")
    assert "work=deploy-plan-plan" in r.stdout, r.stdout + r.stderr


def test_both_candidates_resolve_is_refused(render, tmp_path):
    out, base, _head = _repo(render, tmp_path)
    (out / ".process-work/plans/2026-09-11-widget-plan.md").write_text(PLAN)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a second plan named widget-plan")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _plan_attest(out, "widget-plan", base, head, "--dry-run")
    assert r.returncode == 1 and "names two plans" in r.stderr, r.stderr


def test_ambiguous_candidate_does_not_strip_suffix(render, tmp_path):
    """R2-8: `X` matching several plans is no absent `X` — the suffix is not stripped."""
    out, base, _head = _repo(render, tmp_path)
    plans = out / ".process-work/plans"
    (plans / "2026-09-10-widget.md").write_text(PLAN.replace("tier: 2\n", "tier: 2\nissue: #5\n"))
    (plans / "2026-09-11-gizmo.md").write_text(PLAN.replace("tier: 2\n", "tier: 2\nissue: #5\n"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "two plans of #5")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    r = _plan_attest(out, "5-plan", base, head, "--dry-run")
    assert "work=5-plan-plan" in r.stdout + r.stderr, r.stdout + r.stderr


# --- v2.117 T1/T4 (#487): the range bound to what the reviewer saw; refusals unmasked ---

def _artifact_report(out, base, head, name="evidence.md", extra=""):
    rep = out / ".process-work/reviews" / name
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(f"review: widget\nartifact: base={base} head={head}{extra}\n\n" + EVIDENCE)
    return str(rep.relative_to(out))


def _attest_raw(out, *extra):
    return subprocess.run([sys.executable, str(out / "scripts/process/attest.py"), "--work", "widget",
                           "--tier", "2", "--reviewer", "fresh", "--model", "cross",
                           "--independence", "bundle,non-implementing,cross-model", "--verdict", "pass",
                           *extra, "."], cwd=out, capture_output=True, text=True)


def test_head_ref_without_artifact_or_bundle_is_refused(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", "HEAD", "--dry-run")
    assert r.returncode == 1 and f"--head HEAD names {head}" in r.stderr, r.stderr


def test_head_ref_confirmed_by_report_artifact_is_accepted(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    rep = _artifact_report(out, base, head)
    r = _attest_raw(out, "--base", base, "--head", "HEAD", "--with", rep, "--dry-run")
    assert r.returncode == 0 and f"head={head}" in r.stdout, r.stderr


def test_report_artifact_same_head_other_base_is_refused(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    rep = _artifact_report(out, head, head)
    r = _attest_raw(out, "--base", base, "--head", head, "--with", rep, "--dry-run")
    assert r.returncode == 1 and "attest the range the reviewer saw" in r.stderr, r.stderr


def test_conflicting_artifacts_across_riding_reports_are_refused(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    one = _artifact_report(out, base, head)
    two = _artifact_report(out, head, head, name="other.md")
    r = _attest_raw(out, "--with", one, "--with", two, "--dry-run")
    assert r.returncode == 1 and "name different ranges" in r.stderr, r.stderr


def test_duplicate_artifact_line_is_refused(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    rep = out / ".process-work/reviews/evidence.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(f"artifact: base={base} head={head}\nartifact: base={base} head={head}\n\n" + EVIDENCE)
    r = _attest_raw(out, "--base", base, "--head", head, "--with", str(rep.relative_to(out)), "--dry-run")
    assert r.returncode == 1 and "2 `artifact:` lines" in r.stderr, r.stderr
    rep.write_text(f"artifact: base={base} head={head} head={head}\n\n" + EVIDENCE)
    r = _attest_raw(out, "--base", base, "--head", head, "--with", str(rep.relative_to(out)), "--dry-run")
    assert r.returncode == 1 and "repeats a key" in r.stderr, r.stderr


def test_range_from_checked_report_bytes(render, tmp_path):
    """No flags, no bundle: the range is the report's own header, read from the snapshot."""
    out, base, head = _repo(render, tmp_path)
    rep = _artifact_report(out, base, head)
    r = _attest_raw(out, "--with", rep, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert f"base={base} head={head}" in r.stdout and "range from" in r.stderr


def test_bundle_without_artifact_beside_a_report_names_no_empty_range(render, tmp_path):
    """Neon 9: a bundle with no REVIEW_ARTIFACT is refused for that, not as a `?..?` range."""
    out, base, head = _repo(render, tmp_path)
    bundle = out / "bundle.md"
    bundle.write_text("# bundle without its artifact line\n")
    r = _attest_raw(out, "--bundle", str(bundle), "--with", _artifact_report(out, base, head), "--dry-run")
    assert r.returncode == 1 and "no REVIEW_ARTIFACT line" in r.stderr, r.stderr
    assert "?..?" not in r.stderr, r.stderr


def _attest_module(out):
    import importlib
    names = ("attest", "attest_evidence", "check_review", "check_fix_streak", "dispatch", "report",
             "process_git", "required_records")
    for name in names:
        sys.modules.pop(name, None)
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        return importlib.import_module("attest")
    finally:
        sys.path.remove(str(out / "scripts/process"))


def test_resolve_range_unreadable_fork_point_is_named(render, tmp_path, monkeypatch):
    """Neon 9: an ambiguous fork point (`GitReadError`) is a refusal with `<fork point>`."""
    import argparse
    out, _base, _head = _repo(render, tmp_path)
    attest = _attest_module(out)

    def boom(*_a, **_k):
        raise attest.GitReadError("criss-cross")
    monkeypatch.setattr(attest, "_integration_base", boom)
    ns = argparse.Namespace(bundle=None, base=None, head=None, verdict="pass", tier="2")
    _b, _h, problems, _notes = attest.resolve_range(out, ns, (None, None, []), None)
    assert any("<fork point>" in p for p in problems), problems


def test_resolve_range_reads_the_bundle_once(render, tmp_path):
    """Neon 9: the bundle's range is the one `artifact_range` read — no second read."""
    import argparse
    out, base, head = _repo(render, tmp_path)
    attest = _attest_module(out)
    bundle = out / "bundle.md"
    bundle.write_text(f"REVIEW_ARTIFACT base={base} head={head}\n")
    ns = argparse.Namespace(bundle=str(bundle), base=None, head=None, verdict="pass", tier="2")
    rng = attest.artifact_range(ns)
    bundle.unlink()
    b, h, problems, _notes = attest.resolve_range(out, ns, rng, None)
    assert (b, h, problems) == (base, head, []), problems


def test_no_range_refusal_names_the_resolved_command(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    r = _attest_raw(out, "--dry-run")
    assert r.returncode == 1 and f"--base {base} --head {head}" in r.stderr, r.stderr


def test_one_run_names_line_round_and_evidence_refusals(render, tmp_path):
    """T4: a malformed field (a reviewer with a space) beside a missing report — both
    refusals in one run; the evidence row is not replaced by "range unreadable"."""
    out, base, head = _repo(render, tmp_path)
    r = subprocess.run([sys.executable, str(out / "scripts/process/attest.py"), "--work", "widget",
                        "--tier", "2", "--reviewer", "fresh agent", "--model", "cross",
                        "--independence", "bundle,non-implementing,cross-model", "--verdict", "pass",
                        "--base", base, "--head", head, "--dry-run", "."], cwd=out, capture_output=True, text=True)
    assert r.returncode == 1 and "malformed" in r.stderr, r.stderr
    assert "without its review report" in r.stderr, r.stderr


def test_unresolvable_range_keeps_diff_facts_unknown(render, tmp_path):
    out, base, _head = _repo(render, tmp_path)
    r = _attest(out, "--base", base, "--head", "f" * 40, "--dry-run")
    assert r.returncode == 1 and "does not exist in this clone" in r.stderr, r.stderr
    assert "REFUTE" not in r.stderr and "gate code" not in r.stderr, r.stderr


@pytest.mark.parametrize("claimed_round,verdict,override,malformed", [
    ("2", "block", False, False), ("3", "block", False, False),
    ("3", "pass", False, False), ("3", "block", True, False),
    ("3", "block", False, True),
])
def test_two_committed_plan_blocks_cap_the_writer(render, tmp_path, claimed_round, verdict, override, malformed):
    """AC-2: a later attempt cannot evade the committed cap by claiming round 2."""
    out, base, head = _repo(render, tmp_path)
    for rnd in (1, 2):
        result = _attest(out, "--plan-review", "--verdict", "block", "--round", str(rnd),
                         "--base", base, "--head", head, "--commit")
        assert result.returncode == 0, result.stderr
        assert "phase=plan" in result.stdout
        plan = out / ".process-work/plans/2026-09-10-widget.md"
        with plan.open("a") as stream:
            stream.write(f"\nRevision following round {rnd}.\n")
        _commit_path(out, plan)
        head = _git(out, "rev-parse", "HEAD").stdout.strip()
    if malformed:
        shard = out / ".process-work/journal/malformed.md"
        shard.write_text("REVIEW broken\n")
        _commit_path(out, shard)
        head = _git(out, "rev-parse", "HEAD").stdout.strip()
    extra = ["--exception", "Owner requests an audit lens."] if override else []
    result = _attest(out, "--plan-review", "--verdict", verdict, "--round", claimed_round,
                     "--base", base, "--head", head, "--commit", *extra)
    if override:
        assert result.returncode == 0, result.stderr
        assert "phase=plan" not in result.stdout
        assert any("REVIEW-EXCEPTION" in p.read_text()
                   for p in (out / ".process-work/journal").rglob("*.md"))
    else:
        reason = "cannot determine whether another plan round is allowed" if malformed else "plan review capped"
        assert result.returncode == 1 and reason in result.stderr, result.stdout + result.stderr
        assert _git(out, "rev-parse", "HEAD").stdout.strip() == head


def test_plan_review_writer_scopes_cap_candidates_before_validating_journal(render, tmp_path):
    """AC-2: a malformed shard with another plan's rounds does not stop a first round."""
    out, base, _ = _repo(render, tmp_path)
    other = out / ".process-work/plans/2026-09-11-other.md"
    other.write_text(PLAN.replace("work=widget", "work=other"))
    _commit_path(out, other)
    shard = out / ".process-work/journal/other.md"
    shard.parent.mkdir(parents=True, exist_ok=True)
    verdicts = []
    for rnd in (1, 2):
        head = _git(out, "rev-parse", "HEAD").stdout.strip()
        verdicts.append(f"REVIEW work=other-plan tier=2 reviewer=fresh model=cross "
                        f"independence=bundle,non-implementing verdict=block round={rnd} "
                        f"base={base} head={head} phase=plan\n")
        shard.write_text("".join(verdicts))
        _commit_path(out, shard)
    shard.write_text(shard.read_text() + "REVIEW broken\n")
    _commit_path(out, shard)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    result = _attest(out, "--plan-review", "--verdict", "block", "--round", "1",
                     "--base", base, "--head", head, "--commit")
    assert result.returncode == 0 and "work=widget-plan" in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize("tier,verdict,phase,range_,valid", [
    (2, "block", "", True, True),
    (2, "block", " phase=plan", True, True),
    (3, "block", " phase=plan", True, True),
    (1, "block", " phase=plan", True, False),
    (2, "pass", " phase=plan", True, False),
    (2, "block", " phase=plan", False, False),
    (2, "block", " phase=code", True, False),
])
def test_plan_phase_record_grammar(render, tmp_path, tier, verdict, phase, range_, valid):
    gate = _load_gate(render(tmp_path, {"project_name": "d"}))
    bounds = f" base={'1' * 40} head={'2' * 40}" if range_ else ""
    records, errors = gate.parse_review_lines(
        f"REVIEW work=widget-plan tier={tier} reviewer=fresh model=cross "
        f"independence=bundle,non-implementing verdict={verdict} round=1{bounds}{phase}")
    assert bool(records) is valid
    assert bool(errors) is not valid


@pytest.mark.parametrize("route", ["trace", "unproven", "light"])
def test_dry_run_matches_final(render, tmp_path, route):
    """AC-4. Use the same report bytes, including a verdict written after a probe."""
    from test_attest_evidence import MERGE_CONFIG, _certify_merge, _merge_config

    root, base, head = _repo(render, tmp_path)
    if route == "light":
        _merge_config(root, MERGE_CONFIG)
        base = _git(root, "merge-base", "main", "HEAD").stdout.strip()
        head = _git(root, "rev-parse", "HEAD").stdout.strip()
        _certify_merge(root)
    rel = ".process-work/reviews/widget.md"
    script = [sys.executable, "scripts/process/form.py"]
    binding = ["--base", base, "--head", head]

    def form(*args):
        return subprocess.run([*script, *args], cwd=root, capture_output=True, text=True, check=True)

    form("report", "new", "--work", "widget", "--reviewer", "lens", "--model", "gpt-5.3-codex",
         "--out", rel, *binding)
    report = root / rel
    if route == "light":
        text = report.read_text().replace("# Review\n", "# Review\n\nThe widget answers through its public function.\n")
        report.write_text(text)
    else:
        body = EVIDENCE if route == "trace" else "AC-1: unproven\n"
        with report.open("a") as out:
            out.write(body)
    args = [sys.executable, "scripts/process/attest.py", "--work", "widget", "--tier", "2",
            "--reviewer", "lens", "--model", "gpt-5.3-codex", "--verdict", "pass",
            "--independence", "bundle,non-implementing,cross-model", *binding, "--with", rel]

    def attest(mode):
        return subprocess.run([*args, mode, "."], cwd=root, capture_output=True, text=True)

    if route == "light":
        assert attest("--dry-run").returncode == 1  # no full trace and no pass verdict yet
    form("report", "verdict", "--report", rel, "pass")
    expected = 1 if route == "unproven" else 0
    before = report.read_bytes()
    preview = attest("--dry-run")
    assert preview.returncode == expected, preview.stderr
    assert _git(root, "rev-parse", "HEAD").stdout.strip() == head
    assert report.read_bytes() == before
    final = attest("--commit")
    assert final.returncode == expected, final.stderr
    if expected:
        assert "AC-1 is unproven" in preview.stderr and "AC-1 is unproven" in final.stderr
    else:
        assert report.read_bytes() == before == subprocess.check_output(
            ["git", "show", f"HEAD:{rel}"], cwd=root)


@pytest.mark.parametrize(("scenario", "exit_code", "outcome", "code"), [
    ("help", 0, None, None),
    ("usage", 2, "usage", ["usage", "mechanical"]),
    ("journal", 1, "refused", None),
    ("no-range", 1, "refused", ["range", "mechanical"]),
    ("unproven", 1, "refused", ["ac-unproven", "substantive"]),
    ("locked-index", 1, "refused", ["write-failed", "substantive"]),
    ("failed-commit", 1, "written-uncommitted", None),
    ("commit", 0, "written", None),
    ("stage", 0, "written", None),
    ("dry-pass", 0, "would-write", None),
    ("exception", 1, "error", ["unclassified", "substantive"]),
])
def test_one_observation_per_exit_path(render, tmp_path, scenario, exit_code, outcome, code):
    out, base, head = _repo(render, tmp_path, {"telemetry": True})
    script = out / "scripts/process/attest.py"
    args = ["--base", base, "--head", head]
    if scenario == "help":
        result = subprocess.run([sys.executable, str(script), "--help"],
                                cwd=out, capture_output=True, text=True)
    elif scenario == "usage":
        result = subprocess.run([sys.executable, str(script), "--work=widget", "--dry-run"],
                                cwd=out, capture_output=True, text=True)
    elif scenario == "journal":
        result = _attest(out, *args, "--journal-dir", ".process-work/journal/feature")
    elif scenario == "no-range":
        result = _attest(out, "--dry-run")
    elif scenario == "unproven":
        report = out / ".process-work/reviews/unproven.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("AC-1: unproven\n", encoding="utf-8")
        result = _attest(out, *args, "--verdict", "block", "--verdict", "pass",
                         "--with", str(report), "--dry-run")
    elif scenario == "exception":
        result = _attest(out, "--bundle", "missing.md")
    else:
        if scenario == "locked-index":
            (out / ".git/index.lock").touch()
        if scenario == "failed-commit":
            hook = out / ".git/hooks/pre-commit"
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            hook.chmod(0o755)
        extra = (["--dry-run"] if scenario == "dry-pass" else
                 [] if scenario == "stage" else ["--commit"])
        result = _attest(out, *args, *extra)
    assert result.returncode == exit_code, result.stdout + result.stderr
    rows = [json.loads(line) for path in (out / ".git").glob("observations-*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()]
    if outcome is None:
        assert rows == []
        return
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "attest" and row["work"] == "widget"
    assert row["outcome"] == outcome
    if scenario in {"unproven", "locked-index", "failed-commit", "commit", "stage", "dry-pass"}:
        assert row["head"] == head
    if scenario in {"usage", "no-range", "unproven", "dry-pass"}:
        assert row["mode"] == "dry-run"
    if code:
        assert code in row["codes"]
    if scenario == "exception":
        assert row["exception"] == "FileNotFoundError"


@pytest.mark.parametrize("scenario", ["dry-pass", "refused", "exception"])
def test_output_identical_with_and_without_writer(render, tmp_path, scenario):
    out, base, head = _repo(render, tmp_path, {"telemetry": True})
    path = out / "scripts/process/observe_events.py"
    def result():
        flags = {"dry-pass": ("--base", base, "--head", head, "--dry-run"),
                 "refused": ("--dry-run",),
                 "exception": ("--bundle", "missing.md")}
        done = _attest(out, *flags[scenario])
        return done.returncode, done.stdout, done.stderr

    with_writer = result()
    assert with_writer[0] == (0 if scenario == "dry-pass" else 1)
    assert list((out / ".git").glob("observations-*.jsonl"))
    path.write_text("def append(*args):\n    raise OSError('disk error')\n", encoding="utf-8")
    assert result() == with_writer
    path.unlink()
    assert result() == with_writer
    classifier = path.with_name("attest_codes.py")
    good_classifier = classifier.read_bytes()
    for broken in ("def broken(:\n", "raise RuntimeError('broken import')\n"):
        for module in (path, classifier):
            path.write_text("def append(*args): pass\n", encoding="utf-8")
            classifier.write_bytes(good_classifier)
            module.write_text(broken, encoding="utf-8")
            assert result() == with_writer


@pytest.mark.parametrize("scenario", ["dry-pass", "refused"])
def test_observed_attest_matches_pre_capture_output(render, tmp_path, scenario):
    """AC-2: replay the full CLI result captured with the pre-capture attest.py."""
    out, base, head = _repo(render, tmp_path, {"telemetry": True})
    flags = ("--base", base, "--head", head, "--dry-run") if scenario == "dry-pass" else ("--dry-run",)
    observed = _attest(out, *flags)
    # Captured by running attest.py from 1e6265cb on this fixture. Keep the
    # output inline so shallow CI checkouts can check it without fetching.
    if scenario == "dry-pass":
        expected = (
            0,
            "REVIEW work=widget tier=2 reviewer=fresh model=cross "
            "independence=bundle,non-implementing,cross-model verdict=pass round=1 "
            f"base={base} head={head} patch=b0ed80e9bc06bd5e9d079d856ef12596\n"
            "attest: dry run — would append to .process-work/journal/feature/<date>.md\n",
            "attest: note — the reviewer's model cross is of no known family (model-policy.json) "
            "— 'cross-model' stands as declared\n",
        )
    else:
        expected = (
            1, "",
            "attest: REFUSED — nothing written:\n"
            "  - no reviewed range — pass --bundle, --base/--head, or a review report with its "
            "`artifact: base=… head=…` header; check that this is the reviewed range, then: "
            f"attest.py … --base {base} --head {head}\n"
            "  - a Tier 2+ pass reads its evidence at the reviewed range — name it (--bundle, "
            "or --base/--head) with both commits present in this clone\n",
        )
    stdout = re.sub(r"(?<=/feature/)\d{4}-\d{2}-\d{2}(?=\.md\n)", "<date>", observed.stdout)
    assert (observed.returncode, stdout, observed.stderr) == expected

    baseline = git(Path(__file__).resolve().parents[1], "show",
                   "1e6265cbbe329ea8087668e1dcb50e73675fb8ad:template/scripts/process/attest.py",
                   check=False)
    if baseline.returncode == 0:
        (out / "scripts/process/attest.py").write_text(baseline.stdout, encoding="utf-8")
        previous = _attest(out, *flags)
        previous_stdout = re.sub(r"(?<=/feature/)\d{4}-\d{2}-\d{2}(?=\.md\n)", "<date>", previous.stdout)
        assert (previous.returncode, previous_stdout, previous.stderr) == expected


def test_mode_lookup_without_site_packages(render, tmp_path):
    """AC-7, R2-5: the bundled mode reader and attest require only the stdlib."""
    out, base, head = _repo(render, tmp_path)
    result = subprocess.run(
        [sys.executable, "-S", "-c",
         "import sys; from pathlib import Path; sys.path.insert(0, 'scripts/process'); "
         "from gate_modes_core import form_mode; print(form_mode(Path.cwd())[0])"],
        cwd=out, capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == "shadow", result.stderr
    report = _artifact_report(out, base, head)
    result = subprocess.run(
        [sys.executable, "-S", "scripts/process/attest.py", "--work", "widget", "--tier", "2",
         "--model", "cross", "--independence", "bundle,non-implementing,cross-model",
         "--verdict", "pass", "--with", report, "--dry-run"],
        cwd=out, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr + result.stdout


@pytest.mark.parametrize("shape", ["digest", "unmarked", "no-bundle"])
@pytest.mark.parametrize("armed", [False, True])
def test_bundle_digest_mismatch_by_mode(render, tmp_path, shape, armed):
    """AC-4/7: new origin checks are shadowed unless explicitly armed."""
    import hashlib

    out, base, head = _repo(render, tmp_path, {"telemetry": True})
    bundle = out / "bundle.md"
    data = f"# Review bundle — read-only\nform: required\n\nREVIEW_ARTIFACT base={base} head={head}\n".encode()
    bundle.write_bytes(data)
    report = out / _artifact_report(out, base, head)
    if shape != "unmarked":
        digest = hashlib.sha256(data).hexdigest()
        report.write_text(f"work: widget\nreview: fresh\nmodel: cross\nartifact: base={base} head={head}\n"
                          f"bundle: sha256={digest}\n\n<!-- form:report v1 required -->\n"
                          f"# Review\n\n## Acceptance\n{EVIDENCE}")
    if shape == "digest":
        bundle.write_bytes(data + b"Different raw bytes\r\n")
    if armed:
        restored = subprocess.run([sys.executable, "scripts/process/gate_modes.py",
                                   "restore", "form-strict", "--reason", "pilot"], cwd=out,
                                  capture_output=True, text=True)
        assert restored.returncode == 0, restored.stderr
    source = ("--bundle", str(bundle)) if shape != "no-bundle" else ()
    result = _attest_raw(out, "--with", str(report), "--dry-run", *source)
    rules = {"digest": "form.bundle-mismatch", "unmarked": "form.report-unmarked",
             "no-bundle": "form.bundle-unchecked"}
    assert result.returncode == (1 if armed and shape != "no-bundle" else 0), result.stderr
    assert rules[shape] in result.stderr
    rows = [json.loads(line) for path in (out / ".git").glob("observations-*.jsonl")
            for line in path.read_text().splitlines()]
    [row] = [row for row in rows if row["kind"] == "attest"]
    assert [rules[shape], "mechanical"] in row["codes"]
    if not armed and shape != "no-bundle":
        [form_row] = [row for row in rows if row["kind"] == "form"]
        assert form_row["entry"] == "attest" and form_row["mode"] == "shadow"
        assert form_row["eligible"] and form_row["outcome"] == "would-refuse"
        assert (form_row["work"], form_row["head"], form_row["rules"]) == ("widget", head, [rules[shape]])


@pytest.mark.parametrize("current_matches", [True, False])
def test_carried_report_digest_is_not_compared_with_the_new_bundle(render, tmp_path, current_matches):
    """AC-4: only the new report binds to the new bundle. A carrier still rides alone."""
    import hashlib

    out, base, head = _repo(render, tmp_path)
    restored = subprocess.run([sys.executable, "scripts/process/gate_modes.py",
                               "restore", "form-strict", "--reason", "pilot"], cwd=out,
                              capture_output=True, text=True)
    assert restored.returncode == 0, restored.stderr
    header = f"# Review bundle — read-only\nform: required\n\nREVIEW_ARTIFACT base={base} head={head}\n"
    previous_bytes = (header + "Previous review.\n").encode()
    current_bytes = (header + "Current review.\n").encode()
    bundle = out / "bundle.md"
    bundle.write_bytes(current_bytes)
    previous = _artifact_report(out, base, head, name="previous.md")
    current = _artifact_report(out, base, head, name="current.md")
    for path, data, carry in ((previous, previous_bytes, ""),
                              (current, current_bytes if current_matches else previous_bytes,
                               f"carries: {previous}\n")):
        digest = hashlib.sha256(data).hexdigest()
        (out / path).write_text(f"work: widget\nreview: fresh\nmodel: cross\nartifact: base={base} head={head}\n"
                                f"bundle: sha256={digest}\n{carry}\n<!-- form:report v1 required -->\n"
                                f"# Review\n\n## Acceptance\n{EVIDENCE}")
    result = _attest_raw(out, "--with", current, "--with", previous, "--bundle", str(bundle), "--dry-run")
    assert result.returncode == 1 and "rides alone" in result.stderr, result.stderr
    assert f"{previous}: form.bundle-mismatch" not in result.stderr
    assert (f"{current}: form.bundle-mismatch" in result.stderr) is (not current_matches)


@pytest.mark.parametrize("shape", ["preserved-full", "preserved-short", "normalised-case",
                                  "normalised-whitespace", "residual-ref"])
def test_487_corpus_shapes(render, tmp_path, shape):
    out, base, head = _repo(render, tmp_path)
    work = "widget"
    if shape == "preserved-short":
        base, head = base[:10], head[:10]
    if shape == "normalised-case":
        base, head = base.upper(), head.upper()
    if shape == "normalised-whitespace":
        base, head, work = f" {base} ", f"\t{head} ", " widget "
    if shape == "residual-ref":
        head = "HEAD"
    run = _attest(out, "--work", work, "--base", base, "--head", head, "--dry-run")
    assert run.returncode == (1 if shape == "residual-ref" else 0), run.stderr


def test_487_case_and_whitespace_normalised(render, tmp_path):
    out, base, head = _repo(render, tmp_path)
    result = _attest(out, "--base", f" {base.upper()} ", "--head", f" {head[:10].upper()} ",
                     "--work", " widget ", "--dry-run")
    assert result.returncode == 0 and f"base={base} head={head}" in result.stdout, result.stderr


def test_289_table_strike_needs_confirmation(render, tmp_path):
    """AC-11: a table strike alone cannot waive a legacy evidence requirement."""
    out, base, _ = _repo(render, tmp_path)
    plan = next((out / ".process-work/plans").glob("*.md"))
    plan.write_text("# Plan\n\ntier: 2\n\n## Acceptance criteria\n\n| Id | Requirement |\n"
                    "| -- | -- |\n| ~~AC-1~~ | struck — no longer needed |\n")
    _commit_path(out, plan)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    report = out / _artifact_report(out, base, head)
    run = _attest_raw(out, "--with", str(report), "--dry-run")
    assert run.returncode == 0, run.stderr
    (out / report).write_text((out / report).read_text().replace(EVIDENCE, "AC-1: struck\n"))
    run = _attest_raw(out, "--with", str(report), "--dry-run")
    assert run.returncode == 1 and "AC-1" in run.stderr, run.stderr

    plan.write_text(plan.read_text() + "\n- AC-1: struck — no longer needed\n")
    _commit_path(out, plan)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    report = out / _artifact_report(out, base, head)
    run = _attest_raw(out, "--with", str(report), "--dry-run")
    assert run.returncode == 1 and "AC-1 is struck" in run.stderr, run.stderr
    report.write_text(report.read_text().replace(EVIDENCE, "AC-1: struck\n"))
    run = _attest_raw(out, "--with", str(report), "--dry-run")
    assert run.returncode == 0, run.stderr


def test_289_code_attest_requires_evidence_for_numbered_table_row(render, tmp_path):
    """AC-11: a report for only the list criterion cannot certify the plan."""
    out, base, _ = _repo(render, tmp_path)
    plan = next((out / ".process-work/plans").glob("*.md"))
    plan.write_text(PLAN + "\n## Acceptance criteria\n\n| # | Criterion | Proof |\n"
                    "| --- | --- | --- |\n"
                    "| 2 | AC-2: When closed, the widget shall stop | tests/test_widget.py::test_widget |\n")
    _commit_path(out, plan)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    report = _artifact_report(out, base, head)
    result = _attest_raw(out, "--with", report, "--dry-run")
    assert result.returncode == 1 and "AC-2 has no line in the report" in result.stderr, result.stderr


@pytest.mark.parametrize(("row", "missing"), [
    ("| AC-1, AC-2 | When asked, the widget shall answer |", 2),
    ("| AC-1–AC-3 | When asked, the widget shall answer |", 3),
    ("| AC-1 | When asked, the widget shall answer | AC-2: When closed, the widget shall stop |", 2),
    ("| AC-1 | When asked, the widget shall answer (see AC-2) |", 2),
], ids=["comma-keys", "range-key", "later-declaration", "later-citation"])
def test_289_code_attest_requires_evidence_for_later_ids_in_keyed_rows(render, tmp_path, row, missing):
    """AC-11: a report for the first key alone cannot certify the plan."""
    out, base, _ = _repo(render, tmp_path)
    plan = next((out / ".process-work/plans").glob("*.md"))
    plan.write_text(PLAN + "\n## Acceptance criteria\n\n" + row + "\n")
    _commit_path(out, plan)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    report = _artifact_report(out, base, head)
    run = _attest_raw(out, "--with", report, "--dry-run")
    assert run.returncode == 1 and f"AC-{missing} has no line in the report" in run.stderr, run.stderr


@pytest.mark.parametrize("sealed_plan", [False, True])
def test_291_bold_issue_header_at_attest(render, tmp_path, sealed_plan):
    """AC-12, R2-6: own qualified ids bind, while foreign ones remain citations."""
    import hashlib

    out, base, _ = _repo(render, tmp_path)
    plan = next((out / ".process-work/plans").glob("*.md"))
    content = "# Plan\n\ntier: 2\n**Issue:** #2696\n\nSee #2696/AC-2 and #2697/AC-9.\n"
    if sealed_plan:
        rows = ("- AC-1: When asked, the widget shall answer 42.\n"
                "- AC-1: `tests/test_widget.py::test_widget`\n")
        digest = hashlib.sha256(rows.encode()).hexdigest()[:16]
        content += f"\n## Acceptance criteria\n\n<!-- form:criteria v1 seal={digest} -->\n{rows}<!-- /form:criteria -->\n"
    plan.write_text(content)
    _commit_path(out, plan)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    report = out / _artifact_report(out, base, head)
    run = _attest_raw(out, "--with", str(report), "--dry-run")
    expected = "AC-2 is missing from the seal" if sealed_plan else "AC-2 has no line in the report"
    assert run.returncode == 1 and expected in run.stderr, run.stderr
    if not sealed_plan:
        report.write_text(report.read_text() + EVIDENCE.replace("AC-1", "AC-2"))
        run = _attest_raw(out, "--with", str(report), "--dry-run")
        assert run.returncode == 0 and "AC-9" in run.stderr + run.stdout, run.stderr


@pytest.mark.parametrize(("sevs", "named"), [(("major", "minor"), True), (("minor",), True), ((), True),
                                             (("blocker", "major"), False)],
                         ids=["major-only", "minor-only", "no-finding", "with-a-blocker"])
def test_the_dry_run_names_a_verdict_severity_mismatch_and_allows_the_block(render, tmp_path, sevs, named):
    """Structural rebuild AC-6 (pre-submit check): a block whose highest finding is below
    blocker is named — a block is never refused for it."""
    out, base, head = _repo(render, tmp_path)
    rep = out / ".process-work/reviews/round-1.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("# Review\n\n" + "".join(f"FINDING sev={s} action=fix by=fresh title {s}\n" for s in sevs))
    r = _attest(out, "--base", base, "--head", head, "--verdict", "block", "--dry-run",
                "--with", str(rep.relative_to(out)))
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("verdict block but the highest finding is" in r.stderr) is named, r.stderr


# --- C2 (#267): the reviewer meets the policy's review cell, armed -------------------

FLOOR = {"review_evidence": {"review_floor": {"armed": True}}}


def _floor_repo(render, tmp_path, policy=FLOOR):
    """The floor armed on the integration ref (main) before the fork."""
    out, _base, _head = _repo(render, tmp_path)
    if policy is not None:
        _git(out, "checkout", "-q", "main")
        (out / "docs/process/model-policy.local.json").write_text(json.dumps(policy))
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "chore: policy")
        _git(out, "checkout", "-q", "feature")
        _git(out, "rebase", "-q", "main")
    base = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    return out, base, head


def _floor_attest(root, *extra, tier="1", model="claude-sonnet-5", rng=None,
                  independence="bundle,non-implementing", env=None):
    report = []
    if tier != "1":
        rep = root / ".process-work/reviews/evidence.md"
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text("# Review\n\n" + EVIDENCE)
        report = ["--with", ".process-work/reviews/evidence.md"]
    return subprocess.run([sys.executable, str(root / "scripts/process/attest.py"), "--work", "widget",
                           "--tier", tier, "--model", model, "--independence", independence,
                           "--verdict", "pass", *(["--base", rng[0], "--head", rng[1]] if rng else []),
                           *report, "--dry-run", *extra, "."], cwd=root, capture_output=True, text=True,
                          env=env)


def test_review_floor_refuses_a_lower_class_at_tier1(render, tmp_path):
    out, base, head = _floor_repo(render, tmp_path)
    r = _floor_attest(out, model="claude-haiku-5", rng=(base, head))
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr
    r = _floor_attest(out, model="claude-sonnet-5", rng=(base, head))
    assert r.returncode == 0, r.stderr


def test_review_floor_omitted_range_does_not_bypass(render, tmp_path):
    out, _base, _head = _floor_repo(render, tmp_path)
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def test_review_floor_no_fork_branch_disarm_is_refused(render, tmp_path):
    """Unrelated history: no fork point, and the branch's own policy disarms the floor —
    the integration tip arms it, read without a fork."""
    out, _base, _head = _floor_repo(render, tmp_path)
    _git(out, "checkout", "-q", "--orphan", "lonely")
    (out / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"review_floor": {"armed": False}}}))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "root: disarmed")
    root = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "widget.py").write_text("def widget():\n    return 42  # unrelated\n")
    _git(out, "commit", "-qam", "feat: unrelated")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert subprocess.run(["git", "merge-base", "main", "HEAD"], cwd=out, capture_output=True).returncode != 0
    for rng in ((root, head), None):
        r = _floor_attest(out, model="claude-haiku-5", rng=rng)
        assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def test_review_floor_accepts_only_listed_other_family_ids(render, tmp_path):
    out, base, head = _floor_repo(render, tmp_path, {"review_evidence": {
        "review_floor": {"armed": True, "accept": ["gpt-6.1-sol"]}}})
    cross = "bundle,non-implementing,cross-model"
    r = _floor_attest(out, tier="2", model="gpt-6-sol", rng=(base, head), independence=cross)
    assert r.returncode == 1 and "tiers.2.review" in r.stderr, r.stdout + r.stderr
    r = _floor_attest(out, tier="2", model="gpt-6.1-sol-high", rng=(base, head), independence=cross)
    assert r.returncode == 0, r.stderr
    r = _floor_attest(out, tier="2", model="claude-opus-5", rng=(base, head), independence=cross)
    assert r.returncode == 0, r.stderr


def test_review_floor_takes_every_candidate_cell(render, tmp_path):
    out, base, head = _floor_repo(render, tmp_path, {
        **FLOOR, "classes": {"design": {"review": "claude-fable-5"}}})
    r = _floor_attest(out, model="claude-sonnet-5", rng=(base, head))  # clears tiers.1.review
    assert r.returncode == 1 and "classes.design.review" in r.stderr, r.stdout + r.stderr
    assert "tiers.1.review" not in r.stderr, r.stderr
    r = _floor_attest(out, model="claude-fable-5", rng=(base, head))
    assert r.returncode == 0, r.stderr


def _launch_record(out, **rec):
    d = out / ".git/process-dispatch"
    d.mkdir(parents=True, exist_ok=True)
    (d / "feature.json").write_text(json.dumps({"branch": "feature", "tier": 1, "model": "claude-haiku-5",
                                                "started": 1, **rec}))


MECHANICAL_REVIEW = {**FLOOR, "classes": {"mechanical": {"review": "claude-haiku-5"}}}


def test_review_floor_ignores_a_stale_launch_record(render, tmp_path):
    """A weaker class's execute record on the branch does not lower the cell."""
    out, base, head = _floor_repo(render, tmp_path, MECHANICAL_REVIEW)
    _launch_record(out, phase="execute", cls="mechanical", issue=None)
    r = _floor_attest(out, model="claude-haiku-5", rng=(base, head))
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def test_review_floor_ignores_an_overwritten_slot(render, tmp_path):
    """The branch's launch slot, overwritten by another work's mechanical review."""
    out, base, head = _floor_repo(render, tmp_path, MECHANICAL_REVIEW)
    _launch_record(out, phase="review", cls="mechanical", issue=99)
    r = _floor_attest(out, model="claude-haiku-5", rng=(base, head))
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def test_review_floor_without_a_cell_fails_closed(render, tmp_path):
    out, base, head = _floor_repo(render, tmp_path, {
        **FLOOR, "tiers": {"1": {"review": None}}, "default": {"review": None}})
    r = _floor_attest(out, model="claude-fable-5", rng=(base, head))
    assert r.returncode == 1 and "names no review cell" in r.stderr and "tiers.1.review" in r.stderr, \
        r.stdout + r.stderr


def test_review_floor_unarmed_is_the_base(render, tmp_path):
    out, base, head = _floor_repo(render, tmp_path, None)
    r = _floor_attest(out, model="claude-haiku-5", rng=(base, head))
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stderr
    r = _floor_attest(out, tier="2", model="gpt-6-sol", rng=(base, head),
                      independence="bundle,non-implementing,cross-model")
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stderr


def test_review_floor_unarmed_legacy_tier1_without_range_passes(render, tmp_path):
    out, _base, _head = _floor_repo(render, tmp_path, None)
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stderr



def _main_commit(out, rel, text, msg="chore: main policy"):
    """A commit on main after the fork: the integration tip only, never the branch."""
    _git(out, "checkout", "-q", "main")
    (out / rel).write_text(text)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", msg)
    _git(out, "checkout", "-q", "feature")


def test_unarmed_tier1_ignores_legacy_evidence_validation(render, tmp_path):
    """All four flags off: a legacy `required_records` override or a policy that is no JSON
    at the integration tip refuses no range-less Tier 1 pass — the base accepted it."""
    out, _base, _head = _floor_repo(render, tmp_path, {"review_evidence": {"required_records": []}})
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stdout + r.stderr
    _main_commit(out, "docs/process/model-policy.local.json", "{ not json")
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stdout + r.stderr


def test_unarmed_tier1_ignores_dormant_accept_list(render, tmp_path):
    """`armed: false` with an `accept` that is no list: nothing of the value is validated."""
    out, _base, _head = _floor_repo(render, tmp_path, {"review_evidence": {
        "review_floor": {"armed": False, "accept": None}}})
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stdout + r.stderr


def test_review_floor_reads_integration_tip_with_ambiguous_fork(render, tmp_path):
    """A criss-cross history (two merge bases): `integration_ref` cannot pick the fork, the
    target is still main — its tip arms the floor."""
    out, _base, _head = _floor_repo(render, tmp_path, None)
    _git(out, "checkout", "-q", "main")
    (out / "main.txt").write_text("x1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "x1")
    x1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "feature")
    (out / "feature.txt").write_text("y1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "y1")
    y1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "merge", "-q", "--no-edit", x1)
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-edit", y1)
    _git(out, "checkout", "-q", "feature")
    _main_commit(out, "docs/process/model-policy.local.json", json.dumps(FLOOR))
    bases = _git(out, "merge-base", "--all", "main", "feature").stdout.split()
    assert len(bases) == 2, bases
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def _criss_cross(out):
    """main and feature each merge the other's commit: two merge bases."""
    _git(out, "checkout", "-q", "main")
    (out / "main.txt").write_text("x1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "x1")
    x1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "feature")
    (out / "feature.txt").write_text("y1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "y1")
    y1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "merge", "-q", "--no-edit", x1)
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-edit", y1)
    _git(out, "checkout", "-q", "feature")


def _skipped_and_intended(out, policy):
    """`origin/main` holds HEAD (the gate skips it); `origin/master` is the intended target,
    criss-crossed with the branch, `policy` at its tip."""
    _criss_cross(out)
    if policy is not None:
        _main_commit(out, "docs/process/model-policy.local.json", json.dumps(policy))
    _git(out, "update-ref", "refs/remotes/origin/master", "main")
    _git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(out, "branch", "-q", "-D", "main")
    assert len(_git(out, "merge-base", "--all", "origin/master", "feature").stdout.split()) == 2


def test_review_floor_uses_the_ambiguous_target_after_skipping_a_containing_ref(render, tmp_path):
    """The gate skips `origin/main` (it holds HEAD) and cannot fork `origin/master`: every
    candidate is read, and `origin/master` arms the floor."""
    out, _base, _head = _floor_repo(render, tmp_path, None)
    _skipped_and_intended(out, FLOOR)
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def test_criss_cross_preserves_flags_off_at_the_integration_target(render, tmp_path):
    """The same ambiguous target with no candidate armed: the base's decision."""
    out, _base, _head = _floor_repo(render, tmp_path, None)
    _skipped_and_intended(out, None)
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 0 and "review_floor" not in r.stderr, r.stdout + r.stderr


def _git_failing_fork(tmp_path):
    """A `git` on PATH whose `merge-base --all` (the fork lookup) fails."""
    import os
    import shutil
    real = shutil.which("git")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    wrapper = bindir / "git"
    wrapper.write_text("#!/bin/sh\n"
                       "for x in \"$@\"; do [ \"$x\" = --all ] && seen=1; done\n"
                       "for x in \"$@\"; do if [ \"$x\" = merge-base ] && [ -n \"$seen\" ]; then "
                       "echo 'fatal: injected' >&2; exit 128; fi; done\n"
                       f"exec {real} \"$@\"\n")
    wrapper.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}


def test_range_less_tier1_refuses_when_integration_lookup_fails(render, tmp_path):
    """The fork lookup errors: no target is "no target". A candidate that arms the floor
    refuses; with none armed, the base's decision."""
    env = _git_failing_fork(tmp_path)
    for policy, refused in ((FLOOR, True), (None, False)):
        out, _base, _head = _floor_repo(render, tmp_path / ("armed" if refused else "unarmed"), None)
        if policy is not None:
            _main_commit(out, "docs/process/model-policy.local.json", json.dumps(policy))
        _git(out, "update-ref", "refs/remotes/origin/master", "main")
        _git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
        r = _floor_attest(out, model="claude-haiku-5", env=env)
        if refused:
            assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr
        else:
            assert r.returncode == 0 and "review_floor" not in r.stderr, r.stdout + r.stderr


def test_review_floor_reads_upstream_main_without_remote_head(render, tmp_path):
    """The gate's target (`check_review.integration_ref`): `upstream/main`, no remote
    default symref and no local main."""
    out, _base, _head = _floor_repo(render, tmp_path)
    _git(out, "update-ref", "refs/remotes/upstream/main", "main")
    _git(out, "branch", "-q", "-D", "main")
    assert not _git(out, "for-each-ref", "refs/remotes/origin", "refs/heads/main", "refs/heads/master").stdout
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 1 and "tiers.1.review" in r.stderr, r.stdout + r.stderr


def test_review_floor_refuses_unreadable_tracked_policy(render, tmp_path):
    """The integration commit resolves, its tracked local policy's blob cannot be read: a
    failed read, never an absent file."""
    out, _base, _head = _floor_repo(render, tmp_path, None)
    _main_commit(out, "docs/process/model-policy.local.json",
                 json.dumps({"review_evidence": {"review_floor": {"armed": True, "accept": ["only-here"]}}}))
    oid = _git(out, "rev-parse", "main:docs/process/model-policy.local.json").stdout.strip()
    (out / ".git/objects" / oid[:2] / oid[2:]).unlink()
    r = _floor_attest(out, model="claude-haiku-5")
    assert r.returncode == 1 and "review_floor" in r.stderr and "cannot be read" in r.stderr, \
        r.stdout + r.stderr


# --- C6: a blocker names its red test or says why there is none, armed -------------

C6 = {"review_evidence": {"blocker_red_field": True}}
BARE = "FINDING sev=blocker action=fix issue=- gate=judgement at=widget.py:2 the widget answers 41\n"


def _c6_report(root, name, body):
    rep = root / ".process-work/reviews" / name
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("# Review\n\n" + body)
    return str(rep.relative_to(root))


def _c6_attest(root, verdict, *extra, round_="1"):
    base = _git(root, "merge-base", "main", "HEAD").stdout.strip()
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    return subprocess.run([sys.executable, str(root / "scripts/process/attest.py"), "--work", "widget",
                           "--tier", "2", "--model", "claude-opus-5", "--reviewer", "fresh",
                           "--independence", "bundle,non-implementing,cross-model", "--verdict", verdict,
                           "--round", round_, "--base", base, "--head", head, *extra, "."],
                          cwd=root, capture_output=True, text=True)


def _block_then_change(root, body=BARE):
    rel = _c6_report(root, "round-1.md", body)
    r = _c6_attest(root, "block", "--with", rel, "--commit")
    assert r.returncode == 0, r.stdout + r.stderr
    (root / "widget.py").write_text("def widget():\n    return 42  # fixed\n")
    _git(root, "commit", "-qam", "fix: the answer")
    return rel, r



def test_blocker_field_keeps_the_block_and_never_holds(render, tmp_path):
    """C6 is enforced where the report is written: armed, attest writes the block, names the
    blocker without the field in a note, and the next round is not held over it."""
    out, _base, _head = _floor_repo(render, tmp_path, C6)
    rel, r = _block_then_change(out)
    assert "names no red test" in r.stderr and "the widget answers 41" in r.stderr, r.stderr
    shard = next((out / ".process-work/journal").rglob("*.md"))
    committed = _git(out, "show", f"HEAD~1:{shard.relative_to(out).as_posix()}").stdout
    assert "verdict=block" in committed, committed
    ev = _c6_report(out, "round-2.md", EVIDENCE)
    r = _c6_attest(out, "pass", "--with", ev, "--dry-run", round_="2")
    assert r.returncode == 0 and "block round" not in r.stderr, r.stdout + r.stderr


def test_blocker_field_notes_a_pass_when_armed(render, tmp_path):
    out, _base, _head = _floor_repo(render, tmp_path, C6)
    rel = _c6_report(out, "evidence.md", EVIDENCE + BARE)
    r = _c6_attest(out, "pass", "--with", rel, "--dry-run")
    assert r.returncode == 0 and "note" in r.stderr and "names no red test" in r.stderr, r.stdout + r.stderr
    assert "blocker_red_field" in r.stderr, r.stderr
    rel = _c6_report(out, "evidence.md", EVIDENCE + BARE.rstrip("\n") + " — red: tests/test_widget.py::test_widget\n")
    r = _c6_attest(out, "pass", "--with", rel, "--dry-run")
    assert r.returncode == 0 and "red test" not in r.stderr, r.stderr


def test_blocker_field_unarmed_is_the_base(render, tmp_path):
    out, _base, _head = _floor_repo(render, tmp_path, None)
    rel = _c6_report(out, "evidence.md", EVIDENCE + BARE)
    r = _c6_attest(out, "pass", "--with", rel, "--dry-run")
    assert r.returncode == 0 and "red test" not in r.stderr, r.stderr
    _block_then_change(out)
    ev = _c6_report(out, "round-2.md", EVIDENCE)
    r = _c6_attest(out, "pass", "--with", ev, "--dry-run", round_="2")
    assert r.returncode == 0 and "red test" not in r.stderr, r.stdout + r.stderr
