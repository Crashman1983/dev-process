"""Report clearance and stacked holds at the train's pinned boarding range."""

import json
import os
import shlex
import time
import subprocess
import sys
from pathlib import Path

import pytest

from test_train import _branch, _git, _head_pass, _repo, _report, _train
from test_train import _train_mod as _train_mod


JOURNAL = ".process-work/journal"
PLANS = ".process-work/plans"


@pytest.fixture
def root(render, tmp_path):
    out = render(tmp_path / "project", {"project_name": "d", "modules": {}})
    _repo(out)
    return out


def _sha(root, rev="HEAD"):
    return _git(root, "rev-parse", rev).stdout.strip()


def _commit(root, message, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if files:
        _git(root, "add", "--", *files)
    else:
        _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)
    return _sha(root)


def _line(root, work, head, *, base=None, tier=2, verdict="pass", round_=1):
    return (_head_pass(root, work, head, base).replace("tier=2", f"tier={tier}")
            .replace("verdict=pass round=1", f"verdict={verdict} round={round_}"))


def _journal(root, name, *lines):
    return _commit(root, f"docs: attest {name}", {f"{JOURNAL}/{name}.md": "".join(lines)})


def _plan_file(work, tier=2):
    return f"# {work}\n\ntier: {tier}\n\n## Decisions\n"


def _headed(root, branch="w", *, start="main", message=None):
    """Fork from start, commit code, then attest the code at its real fork from main."""
    _git(root, "checkout", "-qb", branch, start)
    head = _commit(root, message or f"feat: {branch}", {f"src/{branch}.py": "value = 1\n"})
    _journal(root, f"{branch}-pass", _head_pass(root, branch, head))
    _git(root, "checkout", "-q", "main")
    _report(root, branch)
    return head


def _candidates(root, train=None, base="main"):
    if train is None:
        result = _train(root, "plan", "--json")
        assert result.returncode == 0, result.stderr
        rows = json.loads(result.stdout)["candidates"]
    else:
        rows = train.candidates(root, "main", base)
    return {row["branch"]: row for row in rows}


def _boards(row, arm="worker report review-pass"):
    assert row["eligible"], row["reasons"]
    assert arm in row["by"]


def _refuses(row, base, *parts, no_by=True):
    assert not row["eligible"], row
    if no_by:
        assert row["by"] is None
    assert not row.get("skipped"), row
    assert any(all(part in reason for part in (*parts, base[:12], row["sha"][:12]))
               for reason in row["reasons"]), row["reasons"]


@pytest.mark.parametrize("cleared", [False, True], ids=["AC-1", "AC-1b"])
def test_a_committed_block_after_the_pass_keeps_a_reported_branch_out(root, cleared):
    head = _headed(root)
    _git(root, "checkout", "-q", "w")
    _journal(root, "block", _line(root, "w", head, verdict="block", round_=2))
    if cleared:
        _journal(root, "cleared", _line(root, "w", head, round_=3))
    _git(root, "checkout", "-q", "main")
    row = _candidates(root)["w"]
    if cleared:
        _boards(row)
    else:
        _refuses(row, _sha(root), "latest REVIEW", "verdict=block", "work w")


@pytest.mark.parametrize(("work", "clear", "part"), [
    pytest.param("feat-x", False, "work feat-x", id="AC-1m"),
    pytest.param("feat-x", True, None, id="AC-1n"),
    pytest.param("42", False, "work 42", id="AC-1c"),
    pytest.param("43", False, None, id="AC-1d"),
    pytest.param(None, False, "(base): malformed REVIEW line", id="AC-1p"),
])
def test_review_verdicts_at_the_current_base_are_checked_for_a_lagging_branch(root, work, clear, part):
    # The branch has a fresh pass and claims #42 only in its code commit.
    # The verdicts below are on main after the fork, in a separate journal shard.
    _headed(root, "feat-x", message="fix: widget (#42)")
    if work is None:
        _journal(root, "bad-base", "REVIEW work=99 tier=2 verdict=bogus round=x\n")
    else:
        record = f"REVIEW work={work} tier=2 reviewer=fresh model=cross independence=bundle,non-implementing"
        _journal(root, "base-block", f"{record} verdict=block round=2\n")
        if clear:
            _journal(root, "base-clear", f"{record} verdict=pass round=3\n")
    row = _candidates(root)["feat-x"]
    if part is None:
        _boards(row)
    else:
        _refuses(row, _sha(root), part)


def test_a_pass_already_on_local_main_clears_a_carried_block(root, _train_mod):
    # AC-1q: the clearing pass is on pinned main only. Its reviewed head is
    # above origin/main and its review base was main's tip before that head.
    remote = _sha(root)
    _git(root, "update-ref", "refs/remotes/origin/main", remote)
    review_base = _commit(root, "chore: advance local main", {"independent.txt": "advance\n"})
    shared = _commit(root, "feat: shared", {"src/shared.py": "value = 1\n"})
    block = _journal(root, "base-block", _line(root, "42", shared, base=review_base, verdict="block"))
    _journal(root, "base-clear", _line(root, "42", shared, base=review_base, round_=2))
    _git(root, "checkout", "-qb", "cand", block)
    head = _commit(root, "fix: follow-up (#42)", {"src/cand.py": "value = 2\n"})
    _journal(root, "cand", _head_pass(root, "cand", head, remote))
    _git(root, "checkout", "-q", "main")
    _report(root, "cand")
    _boards(_candidates(root, _train_mod)["cand"])


@pytest.mark.parametrize("merge", [
    pytest.param("no-ff", id="AC-2"), pytest.param("rebase", id="AC-2r"),
    pytest.param("squash", id="AC-2s"), pytest.param("new-pass", id="AC-2c"),
    pytest.param("copied-pass", id="AC-5b"),
])
def test_a_merged_then_amended_branch_does_not_board_on_its_old_pass(root, merge):
    head = _headed(root)
    old_line = _head_pass(root, "w", head)
    if merge == "rebase":
        _commit(root, "chore: advance main", {"independent.txt": "advance\n"})
        _git(root, "rebase", "-q", "main", "w")
        _git(root, "checkout", "-q", "main")
        _git(root, "merge", "-q", "--ff-only", "w")
        assert _sha(root, "w~1") != head
    elif merge == "squash":
        _git(root, "merge", "-q", "--squash", "w")
        _git(root, "commit", "-qm", "feat: squash w")
    else:
        _git(root, "merge", "-q", "--no-ff", "-m", "merge w", "w")
    base = _sha(root)
    _git(root, "checkout", "-q", "w")
    after = _commit(root, "docs: changelog", {"CHANGELOG.md": "note\n"})
    if merge == "new-pass":
        _journal(root, "new-pass", _line(root, "w", after, round_=2))
    elif merge == "copied-pass":
        _journal(root, "copied-pass", old_line.replace("round=1", "round=2"))
    _git(root, "checkout", "-q", "main")
    row = _candidates(root)["w"]
    if merge == "new-pass":
        _boards(row)
    else:
        _refuses(row, base, "already on the base")


def test_a_compacted_copy_revives_no_merged_pass(root, _train_mod):
    # AC-2x: squash a headless pass, fold it on main, then merge main
    # back. The two shard copies at the branch tip have the same identity.
    _branch(root, "w", {"src/w.py": "value = 1\n"}, archive=False)
    _report(root, "w")
    _git(root, "merge", "-q", "--squash", "w")
    _git(root, "commit", "-qm", "feat: squash w")
    subprocess.run([sys.executable, "scripts/process/compact_journal.py", "--apply", "--weeks", "0"],
                   cwd=root, check=True, capture_output=True)
    base = _commit(root, "docs: compact main journal", {})
    _git(root, "checkout", "-q", "w")
    _git(root, "merge", "-q", "--no-edit", "main")
    tip = _commit(root, "docs: changelog", {"CHANGELOG.md": "note\n"})
    compared = _train_mod._review.range_records(root, base, tip)
    assert any(record["work"] == "w" and record in compared.at_base for record in compared.added)
    _git(root, "checkout", "-q", "main")
    _refuses(_candidates(root)["w"], base, "already on the base")


@pytest.mark.parametrize("merged", [True, False], ids=["AC-4", "AC-4c"])
def test_touching_a_merged_journal_file_revives_no_headless_pass(root, merged):
    _branch(root, "w", {"src/w.py": "value = 1\n"}, archive=False)
    _report(root, "w")
    if merged:
        _git(root, "merge", "-q", "--no-ff", "-m", "merge w", "w")
    base = _sha(root)
    _git(root, "checkout", "-q", "w")
    shard = f"{JOURNAL}/2026-09-20-w.md"
    _commit(root, "docs: add a journal note", {
        shard: (root / shard).read_text() + "\nA note.\n",
        "CHANGELOG.md": "note\n",
    })
    _git(root, "checkout", "-q", "main")
    row = _candidates(root)["w"]
    if merged:
        _refuses(row, base, "already on the base")
    else:
        _boards(row)


@pytest.mark.parametrize(("reader", "reason"), [
    pytest.param("record_texts", "cannot read the review records", id="AC-3"),
    pytest.param("range_records", "git could not read the REVIEW records", id="AC-6"),
])
def test_unreadable_review_records_refuse_the_report_arm(root, _train_mod, monkeypatch, reader, reason):
    _headed(root)
    base, tip = _sha(root, "main"), _sha(root, "w")
    read = getattr(_train_mod._review, reader)
    calls = []

    def fail(repo, *args, **kwargs):
        if (reader == "record_texts" and kwargs.get("ref") == tip
                and args == (_train_mod._review.RECORD_KINDS,)):
            calls.append(tip)
            return None
        if reader == "range_records" and args == (base, tip):
            calls.append(tip)
            raise _train_mod._review.GitReadError("injected range read failure")
        return read(repo, *args, **kwargs)

    monkeypatch.setattr(_train_mod._review, reader, fail)
    _refuses(_candidates(root, _train_mod)["w"], base, reason)
    assert calls == [tip]


@pytest.mark.parametrize("reader", [
    pytest.param("range_records", id="AC-3r-range"), pytest.param("plans", id="AC-3r-plans"),
    pytest.param("issue_refs_in_range", id="AC-3r-claims"),
])
def test_a_raising_read_refuses_only_its_candidate(root, _train_mod, monkeypatch, reader):
    import attest_evidence

    _headed(root, "a")
    if reader == "issue_refs_in_range":
        # A separate work stands blocked at the base but b has its own fresh
        # primary pass. Keep the block standing so the hook's claim readers run.
        _journal(root, "base-block", _head_pass(root, "42", _sha(root))
                 .replace("verdict=pass round=1", "verdict=block round=2"))
    b_head = _headed(root, "b", message="fix: widget (#42)")
    base = _sha(root, "main")
    if reader == "plans":
        _git(root, "checkout", "-q", "b")
        _journal(root, "plan-review", _head_pass(root, "foo-plan", b_head))
        _git(root, "checkout", "-q", "main")
        _git(root, "checkout", "-qb", "c")
        c_head = _commit(root, "feat: c", {f"{PLANS}/foo-plan.md": _plan_file("foo-plan"),
                                           "src/c.py": "value = 1\n"})
        c_tip = _journal(root, "c-pass", _head_pass(root, "foo-plan", c_head))
        _git(root, "checkout", "-q", "main")
        _report(root, "c")
        _boards(_candidates(root, _train_mod)["c"])
    tip = _sha(root, "b")
    module, attr = ((attest_evidence, "_records_at") if reader == "plans"
                    else (_train_mod._review, reader))
    read = getattr(module, attr)
    calls = []

    def fail(repo, *args, **kwargs):
        if reader == "plans" and args[1:] == (("plan", "spec-plan", "plan-archive"), ""):
            calls.append(args[0])
            if args[0] in (tip, c_tip):
                raise OSError("injected plan read failure")
        if ((reader == "range_records" and args == (base, tip))
                or (reader == "issue_refs_in_range" and args == (tip,)
                    and kwargs == {"base": base, "strict": True})):
            calls.append(tip)
            raise OSError("injected reader failure")
        return read(repo, *args, **kwargs)

    monkeypatch.setattr(module, attr, fail)
    rows = _candidates(root, _train_mod)
    _boards(rows["a"])
    if reader == "plans":
        _boards(rows["b"])
        _refuses(rows["c"], base, "only REVIEW pass is a plan review")
        assert sorted(calls) == sorted([base, tip, base, c_tip])
    elif reader == "range_records":
        _refuses(rows["b"], base, "git could not read the REVIEW records", "injected reader failure")
    else:
        _refuses(rows["b"], base, "cannot judge the standing blocks", "injected reader failure")
    if reader != "plans":
        assert calls == [tip]


@pytest.mark.parametrize("location", [None, "base", "tip", "symlink", "gitlink"], ids=[
    "AC-15c", "AC-15", "D10-tip", "AC-16-symlink", "AC-16-gitlink",
])
def test_a_plan_review_is_no_code_clearance_on_the_report_arm(root, location):
    if location == "base":
        _commit(root, "docs: plan foo", {f"{PLANS}/foo.md": _plan_file("foo")})
    base = _sha(root)
    _git(root, "checkout", "-qb", "b")
    files = {f"{PLANS}/foo-plan.md": _plan_file("foo-plan"), "src/b.py": "value = 1\n"}
    if location == "tip":
        files[f"{PLANS}/foo.md"] = _plan_file("foo")
    head = _commit(root, "feat: b", files)
    if location == "symlink":
        (root / "specs").mkdir(exist_ok=True)
        (root / "specs/foo").symlink_to("../external-foo", target_is_directory=True)
        _git(root, "add", "--", "specs/foo")
        head = _commit(root, "docs: symlink spec home", {"external-foo/plan.md": _plan_file("foo")})
    elif location == "gitlink":
        _git(root, "update-index", "--add", "--cacheinfo", f"160000,{head},specs/foo")
        _git(root, "commit", "-qm", "docs: gitlink spec home")
        head = _sha(root)
    _journal(root, "foo-plan", _head_pass(root, "foo-plan", head))
    _git(root, "checkout", "-q", "main")
    _report(root, "b")
    row = _candidates(root)["b"]
    if location is None:
        _boards(row)
    else:
        _refuses(row, base, "only REVIEW pass is a plan review")


@pytest.mark.parametrize(("path", "plan", "expected"), [
    pytest.param("scripts/process/x.py", f"{PLANS}/foo-plan.md", "changes the gates' code", id="AC-17"),
    pytest.param("src/b.py", "specs/foo-plan/plan.md", "spec plan without a clearing REVIEW", id="AC-18"),
])
def test_a_plan_review_does_not_clear_mandatory_code_review_on_the_report_route(root, path, plan, expected):
    _commit(root, "docs: plan foo", {f"{PLANS}/foo.md": _plan_file("foo")})
    base = _sha(root)
    _git(root, "checkout", "-qb", "b")
    head = _commit(root, "feat: b", {path: "value = 1\n", plan: _plan_file("foo-plan")})
    _journal(root, "mixed", _head_pass(root, "foo-plan", head), _line(root, "b", head, tier=1))
    _git(root, "checkout", "-q", "main")
    _report(root, "b")
    _refuses(_candidates(root)["b"], base, expected)


@pytest.mark.parametrize("revert", [False, True], ids=["AC-19", "AC-23"])
def test_a_stale_supporting_review_adds_no_coverage(root, revert):
    # The unchanged x plan at the fork makes x a known supporting work, not
    # w's own work. Its full pass covers commit B but also lives on main.
    fork = _commit(root, "docs: plan x", {f"{PLANS}/x.md": _plan_file("x")})
    _git(root, "checkout", "-qb", "w")
    a = _commit(root, "feat: A", {"src/work.py": "value = 1\n"})
    _journal(root, "w-pass", _head_pass(root, "w", a, fork))
    b = _commit(root, "feat: B", {"src/work.py": "value = 2\n"})
    supporting = _head_pass(root, "x", b, fork)
    _journal(root, "x-branch", supporting)
    if revert:
        _commit(root, "revert: B", {"src/work.py": "value = 1\n"})
    _git(root, "checkout", "-q", "main")
    _journal(root, "x-base", supporting)
    base = _commit(root, "chore: advance main", {"independent.txt": "advance\n"})
    _report(root, "w")
    row = _candidates(root)["w"]
    if revert:
        assert not row["eligible"] and row["by"] is None, row
        assert any("no REVIEW pass for its own work" in reason for reason in row["reasons"])
    else:
        _refuses(row, base, "already on the base")


def test_a_stale_supporting_pass_cannot_clear_code_in_the_attest_commit(root):
    # AC-19 control for a direct reviewed parent. Commit B both records A's
    # primary pass and changes its code. Only a separate, base-side pass saw B.
    fork = _commit(root, "docs: plan x", {f"{PLANS}/x.md": _plan_file("x")})
    _git(root, "checkout", "-qb", "w")
    head = _commit(root, "feat: A", {"src/work.py": "value = 1\n"})
    tip = _commit(root, "feat: B", {
        "src/work.py": "value = 2\n",
        f"{JOURNAL}/w-pass.md": _head_pass(root, "w", head, fork),
    })
    _git(root, "checkout", "-q", "main")
    base = _journal(root, "x-base", _head_pass(root, "x", tip, fork))
    _report(root, "w")
    _refuses(_candidates(root)["w"], base, "already on the base")


@pytest.mark.parametrize("base_moves", [False, True], ids=["AC-24", "AC-24-legacy-finding"])
def test_a_plan_review_does_not_meet_the_template_update_duty(root, _train_mod, monkeypatch, base_moves):
    # AC-24: the verifier returns an acknowledged migration. Keep the
    # real update coverage judge and give it a Tier 3 plan pass plus a Tier 2 code pass.
    import template_verify

    base = _commit(root, "docs: plan foo", {f"{PLANS}/foo.md": _plan_file("foo")})
    _git(root, "checkout", "-qb", "b")
    head = _commit(root, "chore: update template", {
        ".copier-answers.yml": "_commit: update-fixture\n",
        "docs/process/example.md": "migrated example\n",
        f"{PLANS}/foo-plan.md": _plan_file("foo-plan"),
    })
    _journal(root, "mixed", _line(root, "foo-plan", head, tier=3), _head_pass(root, "b", head))
    tip = _sha(root)
    _git(root, "checkout", "-q", "main")
    if base_moves:
        # The plan review saw the update, but main changed an update path since its fork.
        base = _commit(root, "docs: advance the update path on main",
                       {"docs/process/example.md": "main's example\n"})
    _report(root, "b")

    def verify(repo, pinned_base, pinned_tip):
        assert (repo, pinned_base, pinned_tip) == (root, base, tip)
        return dict(base=base, head=head, update=True, identical=[".copier-answers.yml"],
                    project_delta=["docs/process/example.md"], migration=True, errors=[], acknowledged=True)

    monkeypatch.setattr(template_verify, "verify", verify)
    row = _candidates(root, _train_mod)["b"]
    if base_moves:
        assert not row["eligible"], row
        findings = [reason for reason in row["reasons"] if reason.startswith("template update: tier ")]
        assert len(findings) == 1, findings
        assert "the REVIEW of foo-plan" in findings[0]
        assert "main changed docs/process/example.md" in findings[0]
    else:
        _refuses(row, base, "tier 3 REVIEW", no_by=False)
    assert "worker report review-pass" in row["by"]


def test_a_rebase_without_the_old_head_is_refused_and_named(root, tmp_path, _train_mod):
    # AC-20: a file-transport clone gets the rebased branch and main only.
    # The original reviewed commit survives in the journal solely as a SHA and digest.
    base = _sha(root)
    _git(root, "checkout", "-qb", "w")
    head = _commit(root, "feat: w", {"src/w.py": "value = 1\n"})
    digest = _train_mod._review.canonical_diff_digest(root, base, head)
    assert digest
    _journal(root, "pass", _head_pass(root, "w", head).rstrip() + f" patch={digest}\n")
    _git(root, "checkout", "-q", "main")
    _commit(root, "chore: advance main", {"independent.txt": "advance\n"})
    _git(root, "rebase", "-q", "main", "w")
    _git(root, "checkout", "-q", "main")
    clone = tmp_path / "fresh"
    _git(tmp_path, "clone", "-q", root.as_uri(), str(clone))
    _git(clone, "branch", "w", "origin/w")
    missing = subprocess.run(["git", "cat-file", "-e", f"{head}^{{commit}}"], cwd=clone,
                             capture_output=True, check=False)
    assert missing.returncode != 0
    _report(clone, "w")
    _refuses(_candidates(clone)["w"], _sha(clone), "not in this clone", head[:12])


@pytest.mark.parametrize("off_fork", [True, False], ids=["AC-29-off-fork", "AC-29-at-fork"])
def test_a_carried_block_requires_a_pass_at_its_fork(root, _train_mod, off_fork):
    fork = _sha(root)
    _git(root, "checkout", "-qb", "w")
    intermediate = _commit(root, "feat: begin carried work (#42)", {"src/carried.py": "value = 1\n"})
    _journal(root, "block", _line(root, "42", intermediate, base=fork, verdict="block"))
    head = _commit(root, "feat: finish carried work", {"src/carried.py": "value = 2\n"})
    tip = _journal(root, "passes", _line(root, "w", head, base=fork),
                   _line(root, "42", head, base=intermediate if off_fork else fork, round_=2))
    _git(root, "checkout", "-q", "main")
    base = _commit(root, "chore: advance main", {"independent.txt": "advance\n"})
    _report(root, "w")
    row = _candidates(root, _train_mod)["w"]
    assert row["sha"] == tip
    if off_fork:
        _refuses(row, base, "report review-pass, but the latest REVIEW", "work 42", "verdict=block")
    else:
        _boards(row)


@pytest.mark.parametrize("query", ["base", "tip", "range", "fork", "no-fork", "two-forks"],
                         ids=lambda query: f"AC-29-{query}")
def test_an_unvalidated_pass_clears_no_block(root, _train_mod, monkeypatch, query):
    fork = _sha(root)
    a = _headed(root)
    _git(root, "checkout", "-q", "w")
    _journal(root, "block", _line(root, "w", a, verdict="block", round_=2))
    b = _commit(root, "feat: B", {"src/b.py": "value = 2\n"})
    tip = _journal(root, "later", _line(root, "w", b, round_=3))
    _git(root, "checkout", "-q", "main")
    _boards(_candidates(root, _train_mod)["w"])
    target = {
        "base": ("rev-parse", "--verify", "--end-of-options", f"{fork}^{{commit}}"),
        "tip": ("rev-parse", "--verify", "--end-of-options", f"{tip}^{{commit}}"),
        "range": ("rev-list", tip, "--not", fork, "--"),
    }.get(query, ("merge-base", "--all", "--", fork, b))
    git = _train_mod._git
    calls = []

    def fail(repo, *args, **kwargs):
        if repo == root and args == target:
            calls.append(args)
            if query in ("no-fork", "two-forks"):
                stdout = "" if query == "no-fork" else f"{fork}\n{a}\n"
                return subprocess.CompletedProcess(args, 0, stdout, "")
            return subprocess.CompletedProcess(args, 128, "", "injected validation failure")
        return git(repo, *args, **kwargs)

    monkeypatch.setattr(_train_mod, "_git", fail)
    reason = "expected one fork point" if query in ("no-fork", "two-forks") else "injected validation failure"
    _refuses(_candidates(root, _train_mod)["w"], fork, "cannot judge the standing blocks", reason)
    assert calls == [target]


def test_pinned_validation_rejects_a_negated_base_revision(root, _train_mod):
    # AC-29-base-revision: rev-parse can preserve the negation on the peeled SHA.
    with pytest.raises(_train_mod._review.GitReadError):
        _train_mod._pinned_invalid(root, "^HEAD", _sha(root), [])


@pytest.mark.parametrize("revision", ["", "--help"], ids=["empty", "option"])
def test_pinned_validation_rejects_bad_revisions_before_git(root, _train_mod, monkeypatch, revision):
    # AC-29-revision: neither pinned bound may be passed to git as an option.
    sha = _sha(root)

    def unexpected_git(*args):
        pytest.fail(f"unexpected git call: {args}")

    monkeypatch.setattr(_train_mod, "_git", unexpected_git)
    for base, tip in ((revision, sha), (sha, revision)):
        with pytest.raises(_train_mod._review.GitReadError, match="invalid boarding revision"):
            _train_mod._pinned_invalid(root, base, tip, [])


@pytest.mark.parametrize("tip", ["", "--help"], ids=["empty", "option"])
def test_report_coverage_skips_parent_lookup_for_bad_revisions(root, _train_mod, monkeypatch, tip):
    # AC-19-revision: isolate the extra parent lookup from the existing coverage judge.
    base = _sha(root)
    record = {"work": "w", "tier": "2", "head": base, "verdict": "pass"}
    monkeypatch.setattr(_train_mod._review, "_unreviewed_paths", lambda *args: set())
    out = _train_mod._out

    def read(repo, *args):
        assert args[0] != "rev-list", args
        return out(repo, *args)

    monkeypatch.setattr(_train_mod, "_out", read)
    assert _train_mod._covers(root, [record], {"w"}, 2, tip, base=base, fresh=lambda _r: True)


@pytest.mark.parametrize("location", ["base", "tip", "renamed"], ids=["AC-30-base", "AC-30-tip", "AC-30-control"])
def test_a_later_plan_review_clears_its_block_in_s1(root, location):
    if location != "tip":
        _commit(root, "docs: plan foo", {f"{PLANS}/foo.md": _plan_file("foo")})
    head = _headed(root, "87-work")
    _git(root, "checkout", "-q", "87-work")
    if location == "tip":
        head = _commit(root, "docs: plan foo", {f"{PLANS}/foo.md": _plan_file("foo")})
        _journal(root, "code", _line(root, "87-work", head, round_=2))
    else:
        # Leave foo only on the base. The control renames it on main as well.
        _git(root, "mv", f"{PLANS}/foo.md", f"{PLANS}/bar.md")
        head = _commit(root, "docs: rename foo on the branch", {})
        _journal(root, "code", _line(root, "87-work", head, round_=2))
    _journal(root, "verdicts", _line(root, "foo-plan", head, verdict="block"),
             _line(root, "foo-plan", head, round_=2))
    _git(root, "checkout", "-q", "main")
    if location == "renamed":
        _git(root, "mv", f"{PLANS}/foo.md", f"{PLANS}/bar.md")
        _commit(root, "docs: rename foo on main", {})
    _boards(_candidates(root)["87-work"])


def test_tier_three_boards_after_plan_rework_and_code_review(root):
    # AC-30-tier3: the plan remains active until the branch is merged.
    fork = _sha(root)
    _git(root, "checkout", "-qb", "87-work")
    path = f"{PLANS}/87-work.md"
    plan = _commit(root, "docs: plan the change", {path: _plan_file("87-work", 3)})
    _journal(root, "plan-r1", _line(root, "87-work-plan", plan, base=fork, tier=3, verdict="block"))
    revised = _commit(root, "docs: address plan review", {path: _plan_file("87-work", 3) + "\nRevise the scope.\n"})
    _journal(root, "plan-r2", _line(root, "87-work-plan", revised, base=fork, tier=3, round_=2))
    code = _commit(root, "feat: implement plan", {"src/work.py": "value = 1\n"})
    _journal(root, "code-pass", _line(root, "87-work", code, base=fork, tier=3))
    _git(root, "checkout", "-q", "main")
    _report(root, "87-work")
    _boards(_candidates(root)["87-work"])


def _hold(root, branch):
    _report(root, branch, None, "blocked", note="hold for the steward")


def _add_branch(root, branch, *, start="main", archive=False):
    if archive:
        _branch(root, branch, {f"src/{branch}.py": "value = 1\n"}, start=start, reviewed=False)
        _git(root, "checkout", "-q", branch)
        _journal(root, f"{branch}-pass", _head_pass(root, f"2026-09-20-{branch}", _sha(root)))
        _git(root, "checkout", "-q", "main")
    else:
        _headed(root, branch, start=start)


@pytest.mark.parametrize("arm", ["report", "archived"], ids=["AC-8-report", "AC-8-archived"])
def test_a_child_of_a_held_parent_does_not_board(root, arm):
    _add_branch(root, "parent", archive=arm == "archived")
    _add_branch(root, "child", start="parent", archive=arm == "archived")
    boards_by = "archived plan + REVIEW pass" if arm == "archived" else "worker report review-pass"
    _boards(_candidates(root)["child"], boards_by)
    _hold(root, "parent")
    row = _candidates(root)["child"]
    _refuses(row, _sha(root), "carries parent's commits", _sha(root, "parent")[:12], no_by=False)
    assert boards_by in row["by"]


@pytest.mark.parametrize("topology", ["grandchild", "origin-only", "diverged", "rebase-merged", "same-head"],
                         ids=["AC-8b", "AC-9", "AC-10d", "L-B1-stale-origin", "R8"])
def test_each_held_head_in_a_candidate_range_holds_it(root, topology):
    _headed(root, "parent")
    parent = _sha(root, "parent")
    _headed(root, "child", start="parent")
    children = {"child": parent}
    if topology == "grandchild":
        _headed(root, "grandchild", start="child")
        children["grandchild"] = parent
    elif topology == "origin-only":
        _git(root, "update-ref", "refs/remotes/origin/parent", parent)
        _git(root, "branch", "-D", "parent")
    elif topology == "diverged":
        _branch(root, "other-parent", {"src/other.py": "value = 2\n"}, archive=False, reviewed=False)
        other = _sha(root, "other-parent")
        _git(root, "update-ref", "refs/remotes/origin/parent", other)
        _headed(root, "other-child", start="other-parent")
        children["other-child"] = other
    elif topology == "rebase-merged":
        _git(root, "update-ref", "refs/remotes/origin/parent", parent)
        _commit(root, "chore: advance main", {"independent.txt": "advance\n"})
        _git(root, "rebase", "-q", "main", "parent")
        _git(root, "checkout", "-q", "main")
        _git(root, "merge", "-q", "--ff-only", "parent")
        # Give the old stack its own reviewed code and leave the old parent
        # on origin. The stale origin head is still an ancestor of child.
        assert _sha(root, "parent") != parent
        assert _sha(root, "origin/parent") == parent
        _git(root, "checkout", "-q", "child")
        fresh_head = _commit(root, "feat: amend child", {"src/child.py": "value = 2\n"})
        _journal(root, "child-new", _line(root, "child", fresh_head, round_=2))
        _git(root, "checkout", "-q", "main")
    elif topology == "same-head":
        _git(root, "branch", "-D", "parent")
        _git(root, "branch", "parent", "child")
        children["child"] = _sha(root, "child")
    _hold(root, "parent")
    rows = _candidates(root)
    for branch, held_head in children.items():
        _refuses(rows[branch], _sha(root), "carries parent's commits", held_head[:12],
                 "report.py pushed --worker parent", no_by=False)


@pytest.mark.parametrize("raised", [False, True], ids=["AC-10", "AC-3r-held"])
def test_an_unreadable_ancestry_with_a_hold_refuses(root, _train_mod, monkeypatch, raised):
    _headed(root, "parent")
    held = _sha(root, "parent")
    _headed(root, "a")
    _headed(root, "b", start="parent" if raised else "main")
    base, tip = _sha(root, "main"), _sha(root, "b")
    _boards(_candidates(root, _train_mod)["b"])
    _hold(root, "parent")
    if not raised:
        _boards(_candidates(root, _train_mod)["b"])
    git = _train_mod._git
    calls = []

    def fail(repo, *args, **kwargs):
        if repo == root and args == ("merge-base", "--is-ancestor", "--", held, tip):
            calls.append(args)
            if raised:
                raise OSError("injected ancestry read failure")
            return subprocess.CompletedProcess(args, 128, "", "injected ancestry read failure")
        return git(repo, *args, **kwargs)

    monkeypatch.setattr(_train_mod, "_git", fail)
    rows = _candidates(root, _train_mod)
    _boards(rows["a"])
    _refuses(rows["b"], base, "git could not tell whether b contains a held branch's head", no_by=False)
    assert calls == [("merge-base", "--is-ancestor", "--", held, tip)]


def test_tip_contains_answers_three_ways(root, _train_mod, monkeypatch):
    # AC-10b: real ancestor, non-ancestor, unknown object, and failed spawn.
    _headed(root, "left")
    _headed(root, "right")
    main, left, right = (_sha(root, ref) for ref in ("main", "left", "right"))
    assert _train_mod.tip_contains(root, left, main) is True
    assert _train_mod.tip_contains(root, left, right) is False
    assert _train_mod.tip_contains(root, left, "0" * len(left)) is None
    calls = []

    def fail(repo, *args):
        calls.append((repo, args))
        raise OSError("injected spawn failure")

    monkeypatch.setattr(_train_mod, "_git", fail)
    assert _train_mod.tip_contains(root, left, main) is None
    assert calls == [(root, ("merge-base", "--is-ancestor", "--", main, left))]


@pytest.mark.parametrize("revision", ["", "--help"], ids=["empty", "option"])
def test_tip_contains_rejects_bad_revisions_before_git(root, _train_mod, monkeypatch, revision):
    # AC-10b-revision: the ancestry helper treats unsafe arguments as unreadable.
    sha = _sha(root)

    def unexpected_git(*args):
        pytest.fail(f"unexpected git call: {args}")

    monkeypatch.setattr(_train_mod, "_git", unexpected_git)
    assert _train_mod.tip_contains(root, sha, revision) is None
    assert _train_mod.tip_contains(root, revision, sha) is None


@pytest.mark.parametrize("topology", ["missing", "child", "sibling", "moved", "merged"],
                         ids=["AC-11", "AC-12", "AC-13", "R1", "D4-merged-head"])
def test_a_hold_outside_the_candidate_range_does_not_keep_it_out(root, topology):
    if topology in ("sibling", "moved", "merged"):
        _headed(root, "parent")
    if topology == "merged":
        _git(root, "merge", "-q", "--no-ff", "-m", "merge parent", "parent")
    _headed(root, "free", start="parent" if topology in ("sibling", "moved") else "main")
    held = "parent"
    if topology == "missing":
        held = "no-such-branch"
        _git(root, "branch", held)
    elif topology in ("child", "sibling"):
        held = "other"
        _headed(root, held, start="free" if topology == "child" else "parent")
    elif topology == "moved":
        _git(root, "checkout", "-q", "parent")
        _commit(root, "feat: parent advances after free forks", {"src/later.py": "value = 2\n"})
        _git(root, "checkout", "-q", "main")
    _hold(root, held)
    if topology == "missing":
        _git(root, "branch", "-D", held)
    _boards(_candidates(root)["free"])


@pytest.mark.parametrize("worker", ["main", "origin/main"], ids=["AC-28-local", "AC-28-base"])
def test_a_hold_on_the_integration_branch_holds_no_parent(root, _train_mod, tmp_path, worker):
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "origin", "main")
    _commit(root, "chore: local main is ahead", {"independent.txt": "advance\n"})
    _git(root, "checkout", "-qb", "cand")
    head = _commit(root, "feat: cand", {"src/cand.py": "value = 1\n"})
    _journal(root, "cand", _head_pass(root, "cand", head, _sha(root, "origin/main")))
    _git(root, "checkout", "-q", "main")
    _report(root, "cand")
    if worker == "origin/main":
        # A tracking ref for the literal branch name origin/main is inside
        # cand's range without shadowing the pinned base ref origin/main.
        _git(root, "update-ref", "refs/remotes/origin/origin/main", _sha(root, "main"))
    _hold(root, worker)
    _boards(_candidates(root, _train_mod, "origin/main")["cand"])


def test_snapshot_excludes_the_origin_default_pointer(root, _train_mod):
    # AC-28-head: the default pointer also appears in the remote ref listing.
    base = _sha(root)
    _git(root, "update-ref", "refs/remotes/origin/main", base)
    parent = _commit(root, "chore: local main is ahead", {"independent.txt": "advance\n"})
    _git(root, "update-ref", "refs/remotes/origin/parent", parent)
    _git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/parent")
    snap = _train_mod._snapshot(root, "origin/main", "main")
    assert snap.origin == {"main": base, "parent": parent}


def test_held_parent_writes_no_report(root):
    # AC-21: plan and dry run may explain a refusal without ever blaming anyone.
    _headed(root, "parent")
    _headed(root, "child", start="parent")
    _hold(root, "parent")
    reports = Path(_git(root, "rev-parse", "--absolute-git-dir").stdout.strip()) / "process-tower/reports.jsonl"
    before = reports.read_bytes()
    _candidates(root)
    assert reports.read_bytes() == before
    result = _train(root, "run", "--dry-run", "--force")
    assert result.returncode == 0, result.stdout + result.stderr
    assert reports.read_bytes() == before


@pytest.mark.parametrize("case", ["boards", "no-code-pass", "rebuild", "later-code-block"])
def test_train_plan_cap_only_filters_the_pinned_plan_block(root, _train_mod, case):
    """AC-4/5: boarding needs its own code pass and preserves rebuild and code holds."""
    from test_dispatch import _commit_cap_round

    _git(root, "checkout", "-qb", "b")
    plan = f"{PLANS}/2026-10-09-fetch.md"
    body = _plan_file("fetch", 3) + "\nissue: #7\n"
    _commit(root, "plan", {plan: body})
    _commit_cap_round(root, 1, "7-plan")
    _commit_cap_round(root, 2, "#7-plan")
    head = _commit(root, "feat: fetch (#7)", {"src/fetch.py": "value = 1\n"})
    if case != "no-code-pass":
        _journal(root, "code-pass", _line(root, "7", head, tier=3))
    if case == "rebuild":
        _commit(root, "rebuild", {plan: body + "\nREPLAN work=7 round=2: rebuild — new approach\n"})
    elif case == "later-code-block":
        _journal(root, "code-block", _line(root, "7", head, tier=3, verdict="block", round_=2))
    _report(root, "b")
    _git(root, "checkout", "-q", "main")
    base = _commit(root, "unrelated integration advance", {"other.txt": "new\n"})
    row = _candidates(root, _train_mod, base)["b"]
    assert row["eligible"] is (case == "boards"), row["reasons"]
    if case in {"rebuild", "later-code-block"}:
        assert any("verdict=block" in reason for reason in row["reasons"]), row


def test_train_boards_a_tier2_branch_with_a_certified_delta(root):
    """AC-14–16: normal train boarding recognizes a delta written by attest."""
    from test_attest_evidence import (MERGE_CONFIG, PLAN, PLAN_FILE, TEST, _attest,
                                      _bound_report, _certify_merge, _fix, _passed, _row)

    _commit(root, "configure merge suite", {"docs/process/testing.local.json": json.dumps(MERGE_CONFIG)})
    branch = "7-widget"
    _git(root, "checkout", "-qb", branch)
    _commit(root, "feat: widget (#7)", {PLAN_FILE: PLAN, "tests/test_widget.py": TEST,
                                       "widget.py": "def widget():\n    return 42\n"})
    _row(root, "gpt-5.3-codex")
    _passed(root)
    passed = _sha(root, "HEAD^1")
    _fix(root)
    head = _sha(root)
    _certify_merge(root)
    result = _attest(root, "--with", _bound_report(root, base=passed),
                     "--base", passed, "--head", head, "--commit")
    assert result.returncode == 0, result.stdout + result.stderr
    _report(root, branch, issue=7)
    _git(root, "checkout", "-q", "main")
    _boards(_candidates(root)[branch])


def test_real_suffixed_code_blocks_cannot_cap_a_plan(root, _train_mod):
    """AC-4: a riding plan-marked report cannot turn a code block into a plan block."""
    from test_attest import _attest

    _git(root, "checkout", "-qb", "b")
    base = _sha(root, "main")
    _commit(root, "plan", {f"{PLANS}/x.md": _plan_file("x") + "\nissue: #7\n"})
    path = root / ".process-work/reviews/lens.md"
    path.parent.mkdir(exist_ok=True)
    for rnd in (1, 2):
        head = _sha(root)
        path.write_text(f"work: x-plan\nphase: plan\nround: {rnd}\n\nThe requested change still fails.\n")
        result = _attest(root, "--work", "x-plan", "--verdict", "block", "--round", str(rnd),
                         "--base", base, "--head", head, "--with",
                         str(path.relative_to(root)), "--commit")
        assert result.returncode == 0, result.stderr
        assert "phase=plan" not in result.stdout
        _commit(root, "revise code", {"src/x.py": f"value = {rnd}\n"})
    head = _sha(root)
    tip = _journal(root, "code-pass", _line(root, "7", head))
    _report(root, "b")
    _git(root, "checkout", "-q", "main")
    row = _candidates(root, _train_mod, base)["b"]
    assert row["eligible"] is False
    assert any("verdict=block" in reason for reason in row["reasons"]), row
    assert _train_mod._review.standing_block_findings(root, tip, remote_sha=base,
                                                      allow_non_fast_forward=False)


@pytest.fixture
def published_origin(render_git, tmp_path, monkeypatch):
    """The train has a local branch at the input; another host publishes the review."""
    root = render_git(tmp_path / "project", {"project_name": "d", "modules": {}})
    monkeypatch.setenv("PROCESS_HOST", "train-host")
    origin = tmp_path / "origin.git"
    _git(root, "clone", "-q", "--bare", str(root), str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "fetch", "-q", "origin")
    other = tmp_path / "reviewer"
    branch = "7-work"

    def publish(*, tier=3, review_tier=None, variant="pass"):
        path = f"{PLANS}/2026-12-08-work.md"
        issue = 8 if variant == "foreign" else 7
        plan = f"# Work\n\ntier: {tier}\nissue: #{issue}\n\n- [x] done\n"
        if variant == "foreign":
            _commit(root, "another work on main", {path: plan})
            _git(root, "push", "-q", "origin", "main")
        base = _sha(root, "main")
        _git(root, "checkout", "-qb", branch)
        files = {path: plan + "\n## Notes\n", "src/work.py": "value = 1\n"}
        if variant == "mixed":
            files["specs/work/tasks.md"] = "# Another plan\n"
        if variant == "multi":
            files[f"{PLANS}/other.md"] = plan
        if variant == "stays-active":
            files[path] += "plan-stays-active: more to do later\n"
        if variant == "waived":
            files[path] += "review-waived: owner waived the review\n"
        if variant == "gate-code":
            files["scripts/process/work_helper.py"] = "value = 1\n"
        head = _commit(root, "feat: work (#7)", files)
        _git(root, "push", "-q", "origin", branch)
        _git(root, "checkout", "-q", "main")
        _git(root, "clone", "-q", "-b", branch, str(origin), str(other))
        _git(other, "config", "user.email", "reviewer@fixture")
        _git(other, "config", "user.name", "Reviewer fixture")
        work_id = {"unrelated": "9", "plan": "7-plan"}.get(variant, "7")
        line = _line(other, work_id, head, base=base, tier=review_tier if review_tier is not None else tier)
        if (review_tier if review_tier is not None else tier) == 3:
            line = line.replace("independence=bundle,", "independence=bundle,cross-model,")
        if variant == "malformed":
            line += "REVIEW work=7 verdict=unknown\n"
        elif variant == "delta":
            line = line.rstrip() + " mode=delta\n"
        elif variant == "independence":
            line = line.replace("cross-model,", "")
        tip = _sha(other) if variant == "waived" else _journal(other, "published-pass", line)
        if variant == "reopened":
            tip = _commit(other, "reopen task", {path: plan.replace("[x]", "[ ]")})
        if variant == "stale":
            tip = _commit(other, "unreviewed code", {"src/work.py": "value = 2\n"})
        if variant == "invalid-plan":
            (other / path).write_bytes(plan.encode() + b"\xff\n")
            _git(other, "commit", "-qam", "unreadable plan")
            tip = _sha(other)
        if variant != "local-only":
            _git(other, "push", "-q", "origin", branch)
        if variant in ("local-only", "local-ahead"):
            _git(root, "fetch", "-q", str(other), branch)
            _git(root, "branch", "-f", branch, tip)
            if variant == "local-ahead":
                _git(root, "checkout", "-q", branch)
                _git(root, "commit", "--allow-empty", "-qm", "only local")
                _git(root, "checkout", "-q", "main")
        return base, head, tip

    return root, origin, other, branch, publish


def _published_report(other, worker, state, *, host="review-host"):
    extra = ["--class", "wait", "--note", "Waiting for a fresh pass"] if state == "blocked" else []
    subprocess.run([sys.executable, str(other / "scripts/process/report.py"), state,
                    "--worker", worker, "--model", "fixture", "--sync", *extra], cwd=other,
                   env={**os.environ, "PROCESS_HOST": host}, check=True, capture_output=True)


def _report_blob(root, host, data):
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=root, input=data,
                          capture_output=True, check=True).stdout.decode().strip()
    _git(root, "update-ref", f"refs/process/reports/{host}", blob)


@pytest.mark.parametrize("tier", [1, 3])
def test_published_pass_boards_and_lands_without_worker_report(published_origin, tier):
    """O AC-4: a pinned published pass is a pointer for an ordinary departure."""
    root, origin, _, branch, publish = published_origin
    _, _, tip = publish(tier=tier)
    row = _candidates(root)[branch]
    _boards(row, f"origin pass at {tip[:12]}")
    assert row["sha"] == tip
    result = _train(root, "run", "--push", "--force", "--suite", "true")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _sha(root, "main") == _sha(origin, "main")
    _git(root, "merge-base", "--is-ancestor", tip, "main")
    assert (root / f"{PLANS}/archive/2026-12-08-work.md").exists()


@pytest.mark.parametrize("variant", [
    "foreign", "below-tier", "reopened", "mixed", "multi", "stays-active", "invalid-plan",
    "local-only", "local-ahead", "unrelated", "plan", "malformed", "stale", "delta", "independence",
    "blocked", "done", "failed", "malformed-report", "invalid-report", "same-epoch-veto",
    "reports-fetch-failed", "branches-fetch-failed", "waived", "gate-code",
])
def test_published_pass_refuses_unqualified_plan_or_snapshot(published_origin, _train_mod, monkeypatch, variant):
    """O AC-4: wrong work, incomplete plans or unproved inputs supply no pointer."""
    root, origin, other, branch, publish = published_origin
    base, _, _ = publish(tier=1 if variant in ("reopened", "gate-code") else 3,
                         review_tier=1 if variant == "below-tier" else None, variant=variant)
    if variant in ("blocked", "done", "failed"):
        _published_report(other, branch, variant)
    if variant in ("malformed-report", "invalid-report"):
        _report_blob(origin, "review-host", b"broken json\n" if variant == "malformed-report" else b"\xff\n")
    if variant == "same-epoch-veto":
        now = int(time.time())
        for host, state in (("alpha-host", "blocked"), ("omega-host", "pushed")):
            _report_blob(origin, host, json.dumps({"worker": branch, "state": state, "epoch": now}).encode() + b"\n")
    if variant == "reports-fetch-failed":
        monkeypatch.setattr(_train_mod._report, "fetch_reports", lambda *_a, **_kw: False)
    if variant == "branches-fetch-failed":
        git = _train_mod._git

        def fail_fetch(root, *args, **kwargs):
            if args[0] == "fetch" and _train_mod.ORIGIN_REFSPEC in args:
                return subprocess.CompletedProcess(args, 1, "", "broken branch refresh")
            return git(root, *args, **kwargs)

        monkeypatch.setattr(_train_mod, "_git", fail_fetch)
        _git(root, "fetch", "-q", "origin")  # the stale refs would otherwise qualify
    planned = _train_mod.plan(root, min_candidates=1, max_wait_hours=0)
    row, = [c for c in planned["candidates"] if c["branch"] == branch]
    assert not row["eligible"] and row["by"] is None, row
    if variant == "gate-code":
        assert any("at tier 2" in reason for reason in row["reasons"]), row
    if variant == "same-epoch-veto":  # the ambiguous block is said, not only "not finished"
        assert any("blocked" in reason for reason in row["reasons"]), row
    if variant == "reopened":
        result = _train(root, "run", "--push", "--force", "--suite", "true")
        assert result.returncode == 0 and "nothing to do" in result.stdout, result.stdout + result.stderr
        assert _sha(root, "main") == _sha(origin, "main") == base


@pytest.mark.parametrize("change", [
    "block", "delete", "late-report", "fetch-failed", "listing-failed", "no-legacy-seen",
])
def test_origin_passenger_is_revalidated_after_the_suite(
        published_origin, _train_mod, monkeypatch, tmp_path, capsys, change):
    """O AC-6: the actual suite moves a published input after boarding."""
    root, origin, other, branch, publish = published_origin
    base, head, tip = publish(tier=1)
    ran = tmp_path / "suite-ran"
    suite_file = tmp_path / "suite.sh"
    commands = []
    if change in ("block", "no-legacy-seen"):
        journal = other / f"{JOURNAL}/late-block.md"
        journal.write_text(_line(other, "7", head, base=base, tier=1, verdict="block", round_=2))
        commands += [["git", "-C", str(other), "add", str(journal)],
                     ["git", "-C", str(other), "commit", "-qm", "block"],
                     ["git", "-C", str(other), "push", "-q", "origin", branch]]
    if change == "delete":
        commands.append(["git", "-C", str(other), "push", "-q", "origin", "--delete", branch])
    if change == "late-report":
        commands.append(["env", "PROCESS_HOST=review-host", sys.executable,
                         str(other / "scripts/process/report.py"), "blocked", "--worker", branch,
                         "--class", "wait", "--note", "late hold", "--model", "fixture", "--root", str(other), "--sync"])
    suite_file.write_text("set -eu\n" + "\n".join(shlex.join(args) for args in commands + [["touch", str(ran)]]) + "\n")
    before = _git(origin, "for-each-ref", "refs/process/reports/").stdout
    git = _train_mod._git

    def final_git(root, *args, **kwargs):
        if ran.exists() and (change == "fetch-failed" and args[0] == "fetch"
                             or change == "listing-failed" and args[0] == "for-each-ref"
                             and _train_mod.ORIGIN_REFS in args):
            return subprocess.CompletedProcess(args, 1, "", "unreadable final input")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(_train_mod, "_git", final_git)
    if change == "no-legacy-seen":
        plan = _train_mod.plan

        def without_legacy_seen(*args, **kwargs):
            return {**plan(*args, **kwargs), "reports_seen": None}

        monkeypatch.setattr(_train_mod, "plan", without_legacy_seen)
    result = _train_mod.main(["run", "--root", str(root), "--push", "--force",
                             "--suite", shlex.join(["sh", str(suite_file)])])
    said = capsys.readouterr()
    assert ran.exists(), said.out + said.err
    assert result == 1 and "nobody is blamed" in said.err, said.out + said.err
    assert _sha(root, "main") == _sha(origin, "main") == base
    after = _git(origin, "for-each-ref", "refs/process/reports/").stdout
    assert (after != before) == (change == "late-report")
    if change in ("block", "no-legacy-seen"):
        assert _sha(origin, branch) != tip


@pytest.mark.parametrize("peer", ["local-only", "local-ahead"])
def test_a_local_legacy_peer_lands_beside_an_origin_passenger(published_origin, peer):
    """O code review: the final origin check covers the pointer's passengers only — a
    legacy peer boards at a local SHA origin never had and must not wedge the batch."""
    root, origin, _, branch, publish = published_origin
    _, _, tip = publish(tier=1)
    if peer == "local-ahead":
        _branch(root, "legacy-local", {"src/legacy.py": "pushed\n"}, tier=1, archive=False, reviewed=False)
        _git(root, "push", "-q", "origin", "legacy-local")
        _git(root, "checkout", "-q", "legacy-local")
        (root / "src/legacy.py").write_text("local\n")
        a = root / ".process-work/plans/archive"
        a.mkdir(parents=True, exist_ok=True)
        (a / "2026-09-20-legacy-local.md").write_text("# legacy-local\n\ntier: 1\nissue: #1\n\n## Decisions\n")
        j = root / JOURNAL
        j.mkdir(parents=True, exist_ok=True)
        (j / "2026-09-20-legacy-local.md").write_text(
            "REVIEW work=legacy-local tier=1 reviewer=fresh model=cross "
            "independence=bundle,non-implementing verdict=pass round=1\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "finish locally")
        _git(root, "checkout", "-q", "main")
    else:
        _branch(root, "legacy-local", {"src/legacy.py": "local\n"}, tier=1)
    rows = _candidates(root)
    _boards(rows[branch], f"origin pass at {tip[:12]}")
    assert rows["legacy-local"]["eligible"], rows["legacy-local"]
    legacy = _sha(root, "legacy-local")
    result = _train(root, "run", "--push", "--force", "--suite", "true")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _sha(root, "main") == _sha(origin, "main")
    assert _git(root, "merge-base", "--is-ancestor", tip, "main").returncode == 0
    assert _git(root, "merge-base", "--is-ancestor", legacy, "main").returncode == 0


def test_a_preboard_drop_does_not_abort_an_origin_passengers_recheck(published_origin):
    """O code review r2 (refute 1): the train's own preboard drop note is no report change —
    it is written after the final origin recheck, and the origin passenger lands."""
    root, origin, _, branch, publish = published_origin
    _, _, tip = publish(tier=1)
    _branch(root, "bad", {"src/BROKEN": "x\n"}, tier=1)
    rows = _candidates(root)
    _boards(rows[branch], f"origin pass at {tip[:12]}")
    assert rows["bad"]["eligible"], rows["bad"]
    result = _train(root, "run", "--push", "--force", "--suite", "true", "--preboard", "test ! -e src/BROKEN")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "report snapshot changed" not in result.stderr, result.stderr
    assert _sha(root, "main") == _sha(origin, "main")
    assert _git(root, "merge-base", "--is-ancestor", tip, "main").returncode == 0
    reports = root / ".git/process-tower/reports.jsonl"
    rows = [json.loads(line) for line in reports.read_text().splitlines()]
    assert any(r["worker"] == "bad" and r["state"] == "blocked" and "preboard red" in (r.get("note") or "")
               for r in rows), rows


def test_strict_report_sources_read_the_given_root_under_an_ambient_git_dir(
        published_origin, _train_mod, monkeypatch, tmp_path):
    """O code review: a hook's GIT_DIR must not redirect the strict report reader."""
    root = published_origin[0]
    elsewhere = tmp_path / "elsewhere"
    _git(tmp_path, "init", "-q", str(elsewhere))
    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    local = next(iter(_train_mod._report.strict_report_sources(root)))
    assert Path(local).resolve().is_relative_to((root / ".git").resolve()), local


def test_strict_plan_discovery_treats_an_unnamed_fork_as_unknown(_train_mod, tmp_path, monkeypatch):
    """O code review: a rename's fork that is no commit name is unknown, not a crash."""
    root = tmp_path / "renamed"
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    old, new = f"{PLANS}/2026-12-08-old.md", f"{PLANS}/2026-12-08-new.md"
    _commit(root, "old plan", {old: "# Old\nissue: #8\n" + "Context\n" * 30})
    _git(root, "checkout", "-qb", "w")
    _git(root, "mv", old, new)
    _commit(root, "renamed with a new issue", {new: "# Old\nissue: #7\n" + "Context\n" * 30})
    review = _train_mod._review
    real = review._git_bytes
    monkeypatch.setattr(review, "_git_bytes", lambda r, *a: b"\xff\n" if a[:2] == ("merge-base", "--all")
                        else real(r, *a))
    found = review.own_plans(root, "main", "w", set(), lambda rel: (root / rel).read_text(), (PLANS,),
                             lambda rel: True, strict=True)
    assert found is None
    monkeypatch.setattr(review, "_git_bytes", real)
    assert [rel for rel, _plain, added in review.own_plans(
        root, "main", "w", set(), lambda rel: (root / rel).read_text(), (PLANS,), lambda rel: True,
        strict=True)] == [new]


def test_the_local_report_arm_reads_only_the_local_source(published_origin, _train_mod):
    """O code review: another host's `review-pass` never feeds the local report arm,
    whatever order the strict sources come in."""
    root, origin, _, _, publish = published_origin
    publish(tier=1)
    _branch(root, "remote-only", {"src/remote.py": "r\n"}, tier=1, archive=False)
    _report_blob(origin, "review-host", json.dumps(
        {"worker": "remote-only", "state": "review-pass", "epoch": int(time.time())}).encode() + b"\n")
    _git(root, "fetch", "-q", "origin", _train_mod._report.REPORT_REFSPEC)
    sources = _train_mod._report.strict_report_sources(root, remote=True)
    assert len(sources) == 2
    pinned = _train_mod._snapshot(root, "main", "main", require_listing=True)
    rows = {c["branch"]: c for c in _train_mod.candidates(
        root, "main", "main", pinned=pinned, origin_reports=dict(reversed(list(sources.items()))))}
    assert not rows["remote-only"]["eligible"], rows["remote-only"]
    _report(root, "remote-only")  # the same report on this host boards it
    sources = _train_mod._report.strict_report_sources(root, remote=True)
    rows = {c["branch"]: c for c in _train_mod.candidates(
        root, "main", "main", pinned=pinned, origin_reports=dict(reversed(list(sources.items()))))}
    _boards(rows["remote-only"])


@pytest.mark.parametrize("resolved", ["docs/guide.md", "src/shared.py"])
def test_boarding_and_finish_docs_resolution(root, resolved):
    """#539 (AC-14): a merge of main whose conflict was resolved in a doc boards on
    the review; the same resolution in code does not."""
    fork = _commit(root, "base files", {"docs/guide.md": "intro\nline\nend\n",
                                        "src/shared.py": "intro = 1\nline = 1\nend = 1\n"})
    _git(root, "checkout", "-qb", "w")
    head = _commit(root, "feat: w", {"src/w.py": "value = 1\n", resolved: "intro\nfeat line\nend\n"})
    _journal(root, "w-pass", _head_pass(root, "w", head, fork))
    _git(root, "checkout", "-q", "main")
    base = _commit(root, "main edits the same line", {resolved: "intro\nmain line\nend\n"})
    _git(root, "checkout", "-q", "w")
    merged = subprocess.run(["git", "merge", "--no-edit", "main"], cwd=root, capture_output=True, text=True)
    assert merged.returncode != 0, merged.stdout
    (root / resolved).write_text("intro\nfeat line\nmain line\nend\n")
    _git(root, "add", "--", resolved)
    _git(root, "commit", "-q", "--no-edit")
    _git(root, "checkout", "-q", "main")
    _report(root, "w")
    row = _candidates(root)["w"]
    if resolved.startswith("docs/"):
        _boards(row)
    else:
        assert not row["eligible"] and row["by"] is None, row
        assert any("code after the reviewed head" in reason for reason in row["reasons"]), row["reasons"]
        assert base


def test_boarding_reads_config_at_judged_tip_and_integ(root, _train_mod):
    """#539 (AC-12): coverage reads the configuration at the judged tip and at the
    integration ref, never this checkout's working tree."""
    fork = _commit(root, "base files", {"docs/guide.md": "intro\nline\nend\n"})
    _git(root, "checkout", "-qb", "w")
    head = _commit(root, "feat: w", {"src/w.py": "value = 1\n", "docs/guide.md": "intro\nfeat line\nend\n"})
    _git(root, "checkout", "-q", "main")
    _commit(root, "main edits the same line", {"docs/guide.md": "intro\nmain line\nend\n"})
    _git(root, "checkout", "-q", "w")
    merged = subprocess.run(["git", "merge", "--no-edit", "main"], cwd=root, capture_output=True, text=True)
    assert merged.returncode != 0, merged.stdout
    (root / "docs/guide.md").write_text("intro\nfeat line\nmain line\nend\n")
    _git(root, "add", "--", "docs/guide.md")
    _git(root, "commit", "-q", "--no-edit")
    tip = _sha(root)
    # a train checkout elsewhere: its working tree opts out, the tip does not
    _git(root, "checkout", "-q", "main")
    cfg = root / "docs/process/testing.local.json"
    cfg.write_text(json.dumps({"docs_conflict_review": True}))
    cr = _train_mod._review
    cr.clear_memo()
    assert cr._unreviewed_paths(root, head, tip, base=fork) == set()
    # the opt-out on the integration ref counts
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "main opts out")
    cr.clear_memo()
    assert cr._unreviewed_paths(root, head, tip, base=fork) == {"docs/guide.md"}
