"""A refusal's advertised repair is exercised through the Copier CLI."""
import shlex

import pytest

import test_attest_evidence
from test_attest_evidence import PLAN, _attest, _git, _report, _work_repo
from test_form import form, ok

PLAN_PATH = ".process-work/plans/2026-10-14-widget.md"
PROOF = "tests/test_widget.py::test_widget"

repo = test_attest_evidence.repo
_repo_seed = test_attest_evidence._repo_seed


@pytest.mark.parametrize(("shape", "rows", "message"), [
    ("missing", "", "AC-1 has no line"),
    ("unproven", "- AC-1: unproven\n", "AC-1 is unproven"),
    ("no-test", "- AC-1: The requirement was inspected\n", "names no `<path>::<test>`"),
    ("struck", f"- AC-1: `{PROOF}`\n", "is struck, yet"),
    ("test-at-head", "- AC-1: tests/test_gone.py::test_gone\n", "does not exist at head"),
])
def test_printed_fix_clears_refusal(repo, shape, rows, message):
    """AC-1. Read the refusal, run its writer, and attest again."""
    if shape == "struck":
        (repo / PLAN_PATH).write_text(PLAN.replace(
            "- AC-1: When x, the widget shall answer 42.", "- AC-1: struck — Obsolete."))
        _git(repo, "commit", "-qam", "docs: strike criterion")
    base, head = (_git(repo, "rev-parse", rev) for rev in ("main", "HEAD"))
    report = _report(repo)
    (repo / report).unlink()
    ok(repo, "report", "new", "--work", "widget", "--reviewer", "lens", "--model", "claude-opus-5",
       "--out", report, "--base", base, "--head", head)
    with (repo / report).open("a") as out:
        out.write(rows)
    refused = _attest(repo, "--with", report, "--dry-run")
    assert refused.returncode == 1, refused.stderr
    line = next(line for line in refused.stderr.splitlines() if message in line)
    command = shlex.split(line.split(" — fix: ", 1)[1])
    assert command[:4] == ["python", "scripts/process/form.py", "evidence", "set"]
    if shape == "struck":
        assert command[-1] == "--struck"
    else:
        assert command[-2:] == ["--test", "<path>::<test>"]
        command[-1] = PROOF
    ok(repo, *command[2:])
    accepted = _attest(repo, "--with", report, "--commit")
    assert accepted.returncode == 0, accepted.stderr


def test_unmarked_report_gets_file_named_text(repo):
    """AC-1. The opted-in writer cannot repair a legacy report."""
    report = _report(repo, "AC-1: unproven\n")
    refused = _attest(repo, "--with", report, "--dry-run")
    assert refused.returncode == 1, refused.stderr
    assert f"fix: edit {report}:5:" in refused.stderr
    assert "form.py evidence set" not in refused.stderr


def test_printed_skip_repairs_plan_review(repo):
    """AC-1/3. Use the actual suffixed work identity and carry the appended record."""
    (repo / PLAN_PATH).write_text(PLAN.replace("#7", "#42") + "\nChange scripts/process/attest.py.\n")
    _git(repo, "commit", "-qam", "docs: plan gate work")
    flags = {"plan_review": True, "work": "42", "independence": "bundle,non-implementing,single-family",
             "model": "gpt-5.3-codex"}
    refused = _attest(repo, "--dry-run", **flags)
    assert refused.returncode == 1 and "without a reason" in refused.stderr, refused.stderr
    line = next(line for line in refused.stderr.splitlines() if "without a reason" in line)
    fix = line.split(" — fix: ", 1)[1]
    command, with_flag = (shlex.split(part) for part in fix.split("; attest with "))
    assert command[:3] == ["python", "scripts/process/form.py", "skip"]
    assert command[command.index("--work") + 1] == "42-plan"
    command[command.index("<why>")] = "Only one review family is available."
    ok(repo, *command[2:])
    passed = _attest(repo, *with_flag, "--commit", **flags)
    assert passed.returncode == 0, passed.stderr


def test_qualify_spec_is_text(render, tmp_path):
    """AC-1. A spec item names the spec's real line, even after hidden Markdown."""
    repo = _work_repo(render, tmp_path, registry=True, plan=PLAN + "\nSee NAV-US-003#AC18.\n")
    _git(repo, "rm", PLAN_PATH)
    spec = repo / "specs/007-widget/spec.md"
    spec.parent.mkdir(parents=True)
    (spec.parent / "plan.md").write_text(PLAN + "\nSee NAV-US-003#AC18.\n")
    spec.write_text("# Spec\n\n```\nAC19 is an example.\n```\n\nIntro. <!-- hidden --> AC19 applies.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "docs: move to Spec Kit")
    refused = _attest(repo, "--with", _report(repo), "--dry-run", work="7")
    assert refused.returncode == 1, refused.stderr
    assert "fix: edit specs/007-widget/spec.md:7: write NAV-US-003#AC19" in refused.stderr


@pytest.mark.parametrize("reason", ["<why>", "first\u2028second"])
def test_skip_rejects_unsafe_reason(repo, reason):
    before = (repo / PLAN_PATH).read_bytes()
    refused = form(repo, "skip", "--plan", PLAN_PATH, "--kind", "cross-model",
                   "--work", "7-plan", "--reason", reason)
    assert refused.returncode == 1, refused.stderr
    assert (repo / PLAN_PATH).read_bytes() == before


def test_wrong_marker_position_gets_text_repair(repo):
    """AC-1. A marker outside the canonical layout cannot advertise the writer."""
    report = _report(repo, "AC-1: unproven\n\n<!-- form:report v1 -->\n")
    refused = _attest(repo, "--with", report, "--dry-run")
    assert refused.returncode == 1
    assert f"fix: edit {report}:5:" in refused.stderr
    assert "form.py evidence set" not in refused.stderr


def test_report_row_outside_acceptance_gets_text_repair(repo):
    """AC-1. Replacing Acceptance rows cannot repair a claim outside that section."""
    base, head = (_git(repo, "rev-parse", rev) for rev in ("main", "HEAD"))
    report = ".process-work/reviews/lens.md"
    ok(repo, "report", "new", "--work", "widget", "--reviewer", "lens", "--model", "claude-opus-5",
       "--out", report, "--base", base, "--head", head)
    path = repo / report
    path.write_text(path.read_text().replace("## Acceptance", "AC-1: unproven\n\n## Acceptance"))
    line = path.read_text().splitlines().index("AC-1: unproven") + 1
    refused = _attest(repo, "--with", report, "--dry-run")
    assert refused.returncode == 1 and "AC-1 is unproven" in refused.stderr
    assert f"fix: edit {report}:{line}:" in refused.stderr
    assert "form.py evidence set" not in refused.stderr
