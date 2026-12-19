"""The form writers and staged reader share the production Markdown readers."""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shlex
import subprocess
import sys

import pytest
import yaml

from _helpers import load_script

PLAN = ".process-work/plans/2026-10-14-widget.md"
REPORT = ".process-work/reviews/widget.md"
TITLE = "When opened, the widget shall display the summary."
TRACES = f"- AC-1: {TITLE}\n- AC-1: `web/a.spec.ts::Titel (dark)`\n"
BASE_TEXT = "# Widget\n\nissue: #7\ntier: 2\n"
OWNER_EXAMPLES = ("## Owner examples\n\n- EX-1: Open the widget → The summary appears.\n"
                  "- EX-2: Close the widget → The summary disappears.\n")


def risky_form():
    rows = (f"- AC-1: {TITLE}\n- AC-1: `tests/test_widget.py::test_open`\n"
            "- AC-2: When closed, the widget shall hide the summary.\n"
            "- AC-2: `tests/test_widget.py::test_close`\n")
    return (BASE_TEXT + "risk: elevated\n\n<!-- form:plan v1 required -->\n\n"
            "## Core goal\n\nShow the summary.\n\n## Tasks\n\nBuild the widget.\n\n"
            "## Tests\n\nExercise both actions.\n\n## Acceptance criteria\n\n" + sealed(rows)
            + "\n## Residuals\n\nNone.\n\n" + OWNER_EXAMPLES)


def sealed(rows=TRACES):
    digest = hashlib.sha256(rows.encode()).hexdigest()[:16]
    return f"<!-- form:criteria v1 seal={digest} -->\n{rows}<!-- /form:criteria -->\n"


def git(root, *args, env=None):
    return subprocess.run(["git", *args], cwd=root, env=env, capture_output=True,
                          text=True, check=True).stdout.strip()


@pytest.fixture
def repo(render_git, tmp_path):
    root = render_git(tmp_path, {"project_name": "d", "modules": {"git_hooks": True}})
    git(root, "checkout", "-qb", "7-widget")
    (root / PLAN).parent.mkdir(parents=True, exist_ok=True)
    (root / PLAN).write_text(BASE_TEXT)
    git(root, "add", PLAN)
    git(root, "commit", "-qm", "feat: plan")
    return root


def form(root, *args, env=None):
    return subprocess.run([sys.executable, "scripts/process/form.py", *args], cwd=root, env=env,
                          capture_output=True, text=True)


def ok(root, *args):
    run = form(root, *args)
    assert run.returncode == 0, run.stderr
    return run


def new_report(root, *args, explicit=True):
    rng = ("--base", git(root, "rev-parse", "main"), "--head", git(root, "rev-parse", "HEAD"))
    return ("report", "new", "--work", "widget", "--reviewer", "lens", "--model", "gpt-5.3-codex",
            *(rng if explicit else ()), *args)


def add_ac(root, test="web/a.spec.ts::Titel (dark)"):
    return ok(root, "ac", "add", "--plan", PLAN, "--text", TITLE, "--test", test)


def test_ex_unmapped_finding(repo):
    mod = load_script(repo / "scripts/process/form.py")
    text = (BASE_TEXT + "risk: critical\n\n## Owner examples\n\n"
            "- EX-1: Open the widget → The summary appears.\n"
            "- EX-2: Close the widget → The summary disappears.\n\n"
            "## Acceptance criteria\n\n" + sealed(TRACES +
                "- AC-2: When closed, the widget shall hide the summary.\n"
                "- AC-2: `web/a.spec.ts::Close the widget`\n"))
    work = "widget"
    sidecar = f".process-work/{work}/ac-provenance.json"
    provenance = {"work": work, "plan": PLAN, "rows": {"AC-1": {"source": "EX-1"}}}
    findings = mod.example_findings(PLAN, text.encode(), read={sidecar: json.dumps(provenance)}.get)
    assert len(findings) == 1
    assert "form.ex-unmapped" in findings[0] and "EX-2" in findings[0]
    provenance["rows"]["AC-2"] = {"source": "EX-2"}
    assert mod.example_findings(PLAN, text.encode(), read={sidecar: json.dumps(provenance)}.get) == []


def test_staged_form_checks_the_index_for_example_provenance(repo):
    (repo / PLAN).write_text(risky_form())
    git(repo, "add", PLAN)
    for n in (1, 2):
        ok(repo, "ac", "meta", PLAN, f"AC-{n}", "--source", f"EX-{n}")
    missing = ok(repo, "check", "--staged")
    assert missing.stderr.count("form.ex-unmapped") == 2
    sidecar = ".process-work/widget/ac-provenance.json"
    git(repo, "add", "-f", sidecar)
    (repo / sidecar).unlink()
    assert "form.ex-unmapped" not in ok(repo, "check", "--staged").stderr


def test_written_example_provenance_reaches_attest_and_product_judge(render_git, tmp_path):
    root = render_git(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    git(root, "checkout", "-qb", "7-widget")
    (root / PLAN).write_text(risky_form())
    test = root / "tests/test_widget.py"
    test.parent.mkdir(exist_ok=True)
    test.write_text("def test_open():\n    assert True\n\ndef test_close():\n    assert True\n")
    git(root, "add", PLAN, str(test))
    git(root, "commit", "-qm", "test: exercise the widget examples")

    def attest_notes():
        (root / REPORT).unlink(missing_ok=True)
        ok(root, *new_report(root, "--out", REPORT))
        for n, action in enumerate(("open", "close"), start=1):
            ok(root, "evidence", "set", "--report", REPORT, "--ac", str(n), "--test",
               f"tests/test_widget.py::test_{action}")
        result = subprocess.run(
            [sys.executable, "scripts/process/attest.py", "--work", "widget", "--with", REPORT,
             "--tier", "2", "--reviewer", "lens", "--model", "gpt-5.3-codex", "--verdict", "pass",
             "--independence", "bundle,non-implementing,cross-model", "--dry-run"],
            cwd=root, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        return result.stderr

    assert attest_notes().count("ex-unproven") == 2
    for n in (1, 2):
        ok(root, "ac", "meta", PLAN, f"AC-{n}", "--source", f"EX-{n}",
           "--verified", "present", "--kind", "unit")
    git(root, "add", "-f", ".process-work/widget/ac-provenance.json")
    git(root, "commit", "-qm", "docs: bind owner examples")
    notes = attest_notes()
    assert "ex-unproven" not in notes, notes
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--ff-only", "7-widget")
    now = datetime.now(timezone.utc)
    judge = subprocess.run(
        [sys.executable, "scripts/process/process_kpis.py", "judge", "--json",
         "--since", (now - timedelta(days=1)).isoformat(),
         "--until", (now + timedelta(days=1)).isoformat()],
        cwd=root, capture_output=True, text=True)
    assert judge.returncode == 0, judge.stderr
    assert json.loads(judge.stdout)["ac_provenance"] == {"total": 2, "filled": 2, "rate": 1.0}


@pytest.mark.parametrize("incomplete", ["missing-section", "missing-field", "invalid-outcome",
                                         "duplicate-outcome", "placeholder"])
def test_reality_unset_only_produces_an_observation(repo, incomplete):
    mod = load_script(repo / "scripts/process/form.py")
    reality = ("\n## Reality check\n\n- exists: A summary\n- solved: The contents are present\n"
               "- reuse: Existing summary\n- cut: Duplicate tab\n- systemic: Two paths disagree\n"
               "- outcome: reuse\n")
    incomplete_reality = {
        "missing-section": "",
        "missing-field": reality.replace("- cut: Duplicate tab\n", ""),
        "invalid-outcome": reality.replace("outcome: reuse", "outcome: later"),
        "duplicate-outcome": reality + "- outcome: build\n",
        "placeholder": reality.replace("Two paths disagree", "TODO"),
    }[incomplete]
    assert mod.reality_outcome(BASE_TEXT + reality) == "reuse"
    assert mod.reality_findings(PLAN, (BASE_TEXT + reality).encode()) == []
    data = (BASE_TEXT + incomplete_reality).encode()
    findings = mod.reality_findings(PLAN, data)
    assert len(findings) == 1 and "form.reality-unset" in findings[0]
    assert mod.form_findings(PLAN, data) == []


def test_ac_writers_round_trip_and_preserve_crlf(repo):
    """AC-3/4."""
    path = repo / PLAN
    original = BASE_TEXT.replace("\n", "\r\n").encode()
    path.write_bytes(original)
    path.chmod(0o754)
    add_ac(repo)
    assert path.read_bytes().startswith(original)
    assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")
    assert path.stat().st_mode & 0o777 == 0o754
    ev = load_script(repo / "scripts/process/form.py").ev
    assert ev.claimed_tests(ev._claims([ev.readable(path.read_text())])["1"][1]) == [
        ("web/a.spec.ts", "Titel (dark)")]
    gate = subprocess.run([sys.executable, "scripts/process/check_plan_structure.py", "."],
                          cwd=repo, capture_output=True, text=True)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    ok(repo, "ac", "edit", "--plan", PLAN, "--id", "AC-1", "--text", TITLE.replace("summary", "title"))
    ok(repo, "ac", "test", "--plan", PLAN, "--id", "1", "--test", "tests/test_a.py::test_title[one]")
    edited = path.read_bytes()
    path.write_bytes(edited.replace(b"display the title", b"display the details"))
    assert form(repo, "ac", "strike", "--plan", PLAN, "--id", "1", "--reason", "No longer relevant").returncode
    ok(repo, "ac", "seal", "--plan", PLAN)
    ok(repo, "ac", "strike", "--plan", PLAN, "--id", "1", "--reason", "No longer relevant")
    assert ev.struck(path.read_text()) == {"1"}
    assert "test_title" not in path.read_text()
    ok(repo, "ac", "strike", "--plan", PLAN, "--id", "1", "--move", "#123")
    assert "- AC-1: moved to #123" in path.read_text()
    ok(repo, "ac", "add", "--plan", PLAN, "--text", TITLE, "--test", "tests/a.py::test_a")
    assert "- AC-2:" in path.read_text()


@pytest.mark.parametrize(("extra", "text", "test"), [
    ("", "When x, it shall y.\n- AC-9: extra", "tests/a.py::test_a"),
    ("", "When x, it shall <!-- hide --> y.", "tests/a.py::test_a"),
    ("", "TODO it shall answer.", "tests/a.py::test_a"),
    ("", TITLE, "web/a.spec.ts::Titre `quoted`"),
    ("", TITLE, "web/a.spec.ts::Titel, web/b.spec.ts::other"),
    ("\nAn existing bare AC9.\n", TITLE, "tests/a.py::test_a"),
    ("\n- AC-1: Existing.\n", TITLE, "tests/a.py::test_a"),
])
def test_ac_add_refuses_unsafe_input_or_legacy_adoption(repo, extra, text, test):
    """AC-4."""
    path = repo / PLAN
    path.write_text(BASE_TEXT + extra)
    before = path.read_bytes()
    r = form(repo, "ac", "add", "--plan", PLAN, "--text", text, "--test", test)
    assert r.returncode == 1 and "form:" in r.stderr
    assert path.read_bytes() == before


@pytest.mark.parametrize("rows", [
    "",
    TRACES + f"- AC-1: {TITLE}\n",
    TRACES + "- AC-1: struck — Obsolete.\n",
    "- AC-1: `tests/a.py::test_a`\n",
    "- AC-1: \n",
])
def test_checks_reject_noncanonical_plan_rows(repo, rows):
    """AC-4."""
    (repo / PLAN).write_text(BASE_TEXT + "\n" + sealed(rows))
    r = form(repo, "check", "--plan", PLAN)
    assert r.returncode == 1 and PLAN in r.stderr


def test_seal_refuses_undeclared_legacy_ids(repo):
    """AC-4."""
    path = repo / PLAN
    path.write_text(BASE_TEXT + "\n" + sealed() + "\nDoD-deviation: open AC-9 — reason\n")
    before = path.read_bytes()
    r = form(repo, "ac", "seal", "--plan", PLAN)
    assert r.returncode == 1 and "AC-9" in r.stderr
    assert path.read_bytes() == before


def test_seal_cannot_publish_an_empty_criteria_block(repo):
    """AC-3/4. Resealing checks structure even when the previous digest is stale."""
    path = repo / PLAN
    before = (BASE_TEXT + "\n" + sealed().replace(TRACES, "\n")).encode()
    path.write_bytes(before)
    result = form(repo, "ac", "seal", "--plan", PLAN)
    assert result.returncode == 1 and "at least one" in result.stderr
    assert path.read_bytes() == before


def test_form_rejects_an_underscored_declaration_even_when_the_legacy_reader_cannot_see_it(repo):
    """AC-2. The external form guard also catches underscore emphasis."""
    (repo / PLAN).write_text(BASE_TEXT + "\n" + sealed() + "\n- _AC-9_: The widget shall flush.\n")
    result = form(repo, "check", "--plan", PLAN)
    assert result.returncode == 1 and "outside the sealed block" in result.stderr


def test_289_attest_cannot_hide_a_later_cell_criterion_behind_a_seal(repo):
    """AC-11: a keyless table outside the seal still carries main's evidence obligation."""
    add_ac(repo, "tests/test_widget.py::test_open")
    plan = repo / PLAN
    plan.write_text(plan.read_text() + "\n## Acceptance criteria\n\n"
                    "| # | Criterion |\n| --- | --- |\n"
                    "| 2 | AC-2: When closed, the widget shall stop. |\n")
    test = repo / "tests/test_widget.py"
    test.parent.mkdir(exist_ok=True)
    test.write_text("def test_open():\n    assert True\n")
    git(repo, "add", PLAN, str(test))
    git(repo, "commit", "-qm", "test: name widget coverage")
    ok(repo, *new_report(repo, "--out", REPORT))
    ok(repo, "evidence", "set", "--report", REPORT, "--ac", "1", "--test",
       "tests/test_widget.py::test_open")
    run = subprocess.run(
        [sys.executable, "scripts/process/attest.py", "--work", "widget", "--with", REPORT,
         "--tier", "2", "--reviewer", "lens", "--model", "gpt-5.3-codex", "--verdict", "pass",
         "--independence", "bundle,non-implementing,cross-model", "--dry-run"],
        cwd=repo, capture_output=True, text=True,
    )
    assert run.returncode == 1 and "AC-2 has no line in the report" in run.stderr, run.stderr


@pytest.mark.parametrize("criterion", ["1", "AC-1", "AC1", "AC 1"])
def test_writers_normalize_existing_ac_id_spellings(repo, criterion):
    """AC-4/7. Plan and report writers use the same normalized id."""
    ok(repo, "ac", "add", "--plan", PLAN, "--text", TITLE, "--test", "tests/a.py::test_a",
       "--id", criterion)
    assert f"- AC-1: {TITLE}\n" in (repo / PLAN).read_text()
    ok(repo, *new_report(repo, "--out", REPORT))
    ok(repo, "evidence", "add", "--report", REPORT, "--ac", criterion, "--unproven")
    assert (repo / REPORT).read_text().endswith("- AC-1: unproven\n")


def test_report_writer_has_disjoint_phase_and_round_paths(repo):
    """AC-5/6."""
    ok(repo, *new_report(repo, "--round", "4", "--verdict", "block"))
    bundle = repo / "bundle.md"
    bundle.write_text(f"REVIEW_ARTIFACT base={git(repo, 'rev-parse', 'main')} "
                      f"head={git(repo, 'rev-parse', 'HEAD')}\n\n"
                      '    python scripts/process/form.py report new --bundle "<this file>" '
                      '--work widget --reviewer "<name>" --model "<model>" --plan-review --round 4\n')
    journal = repo / ".process-work/journal/intervening.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("REVIEW work=widget-plan tier=2 reviewer=lens model=gpt-5 "
                       "independence=bundle,non-implementing verdict=block round=5\n")
    ok(repo, *new_report(repo, "--bundle", str(bundle), "--plan-review", explicit=False))
    ok(repo, *new_report(repo))
    paths = {p.name.split("-", 3)[-1]: p for p in (repo / REPORT).parent.glob("*-lens*.md")}
    assert set(paths) == {"widget-lens-r4.md", "widget-plan-lens-r4.md", "widget-lens.md"}
    plan = paths["widget-plan-lens-r4.md"]
    assert "phase: plan\nround: 4\n" in plan.read_text()
    assert "round:" not in paths["widget-lens.md"].read_text()
    code = paths["widget-lens-r4.md"]
    before = code.read_bytes()
    r = form(repo, *new_report(repo, "--round", "4"))
    assert r.returncode and "exists" in r.stderr and code.read_bytes() == before


@pytest.mark.parametrize("diff", [b"\xef\xbf\xbd", b"\xef\xbb\xbf", b"\x00", b"\xff", b"ordinary"])
def test_report_new_reads_crlf_bundle_grammar_independently_of_diff_bytes(repo, diff):
    """AC-6. Bundles can carry arbitrary diff text and a Windows newline style."""
    bundle = repo / "bundle.md"
    header = f"REVIEW_ARTIFACT base={git(repo, 'rev-parse', 'main')} head={git(repo, 'rev-parse', 'HEAD')}"
    command = "    python scripts/process/form.py report new --round"
    bundle.write_bytes((f"{header}\r\n\r\n## Diff under review\r\n".encode() + diff
                        + f"\r\n{command} 99\r\n\r\n## Required output grammar\r\n{command} 4\r\n".encode()))
    ok(repo, *new_report(repo, "--bundle", bundle.name, "--out", REPORT, explicit=False))
    assert "round: 4\n" in (repo / REPORT).read_text()


def test_report_new_can_read_bundle_relative_to_supplied_root(repo, monkeypatch):
    """AC-6. The explicit root can supply a relative bundle outside the caller's cwd."""
    bundle = repo / "bundle.md"
    bundle.write_text(f"REVIEW_ARTIFACT base={git(repo, 'rev-parse', 'main')} "
                      f"head={git(repo, 'rev-parse', 'HEAD')}\n")
    monkeypatch.chdir(repo.parent)
    mod = load_script(repo / "scripts/process/form.py")
    assert mod.main(new_report(repo, "--bundle", bundle.name, "--out", REPORT, explicit=False),
                    root=repo) == 0
    assert (repo / REPORT).is_file()


@pytest.mark.parametrize("other_writer", ["plan", "report", "verdict"])
def test_writers_lock_from_read_through_publish(repo, monkeypatch, other_writer):
    """AC-5. Run the competing writer only when the first reaches publication."""
    ok(repo, *new_report(repo, "--out", REPORT))
    add_ac(repo)
    mod = load_script(repo / "scripts/process/form.py")
    plan_before = (repo / PLAN).read_bytes()
    report_before = (repo / REPORT).read_bytes()
    competing = {
        "plan": ("ac", "edit", "--plan", PLAN, "--id", "1", "--text", TITLE),
        "report": new_report(repo, "--out", REPORT),
        "verdict": ("report", "verdict", "--report", REPORT, "pass"),
    }[other_writer]
    real_replace = mod.os.replace

    def replace(src, dst):
        r = form(repo, *competing)
        assert r.returncode == 2 and "held" in r.stderr
        assert (repo / PLAN).read_bytes() == plan_before
        assert (repo / REPORT).read_bytes() == report_before
        real_replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", replace)
    if other_writer == "plan":
        args = ["ac", "edit", "--plan", PLAN, "--id", "1", "--text", TITLE.replace("summary", "title")]
        assert mod.main(args, root=repo) == 0
        assert b"display the title" in (repo / PLAN).read_bytes()
    else:
        args = ["evidence", "add", "--report", REPORT, "--ac", "1", "--unproven"]
        assert mod.main(args, root=repo) == 0
        assert (repo / REPORT).read_bytes().startswith(report_before)


def test_edit_rechecks_source_before_replace_and_refuses_symlinks(repo, monkeypatch):
    """AC-5."""
    add_ac(repo)
    mod = load_script(repo / "scripts/process/form.py")
    path = repo / PLAN
    before = path.read_bytes()
    edited = before + b"\nEditor's change.\n"
    real_chmod = mod.os.chmod

    def chmod(file, mode):
        real_chmod(file, mode)
        path.write_bytes(edited)

    monkeypatch.setattr(mod.os, "chmod", chmod)
    assert mod.main(["ac", "edit", "--plan", PLAN, "--id", "1", "--text", TITLE],
                    root=repo) != 0
    assert path.read_bytes() == edited
    link = path.with_name("linked.md")
    link.symlink_to(path)
    r = form(repo, "ac", "add", "--plan", str(link), "--text", TITLE, "--test", "a.py::test_a")
    assert r.returncode and "symlink" in r.stderr and path.read_bytes() == edited


def hook(root, env=None):
    cfg = yaml.safe_load((root / ".pre-commit-config.yaml").read_text())
    hooks = {h["id"]: h for source in cfg["repos"] for h in source["hooks"]}
    h = hooks["form-check"]
    assert h["stages"] == ["pre-commit"] and h["always_run"] and not h["pass_filenames"]
    return subprocess.run([sys.executable, *shlex.split(h["entry"])[1:]], cwd=root, env=env,
                          capture_output=True, text=True)


@pytest.mark.parametrize("existing", [False, True])
def test_hook_checks_staged_report_even_with_valid_worktree_and_review_line(repo, existing):
    """AC-7/13."""
    verdict = ("--verdict", "block") if existing else ()
    ok(repo, *new_report(repo, "--out", REPORT, *verdict))
    ok(repo, "evidence", "add", "--report", REPORT, "--ac", "1", "--unproven")
    path = repo / REPORT
    good = path.read_bytes()
    git(repo, "add", REPORT)
    assert hook(repo).returncode == 0
    if existing:
        git(repo, "commit", "-qm", "docs: draft report")
    path.write_bytes(good.replace(b": unproven", b": looks good"))
    journal = repo / ".process-work/journal/review.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("REVIEW work=widget tier=2 reviewer=lens model=gpt-5 "
                       "independence=bundle,non-implementing verdict=block round=1\n")
    git(repo, "add", REPORT, str(journal))
    path.write_bytes(good)
    r = hook(repo)
    assert r.returncode == 1 and REPORT in r.stderr and "Acceptance" in r.stderr


@pytest.mark.parametrize(("old", "new"), [
    ("model: gpt-5.3-codex\n", ""), ("model: gpt-5.3-codex", "model: "),
    ("model: gpt-5.3-codex", "model: gpt-5.3-codex\n**MODEL**:"),
    ("review: lens\n", ""), ("round: 2", "round: 2\nround: "),
    ("round: 2", "round: "), ("round: 2", "round: 0"), ("round: 2", "round: 2 stray"),
    ("artifact: ", "artifact: stray "), ("verdict: block", "verdict: unsure"),
    ("verdict: block", "verdict: 2026-01-01-block"),
    ("\n\n<!-- form:report", "\n\n<!--\n<!-- form:report"),
    ("## Acceptance\n", "## Acceptance\n\n## Acceptance\n"),
    ("## Acceptance\n", "## Acceptance\n\n```\n- AC-1: unproven\n```\n"),
    ("## Acceptance\n", "## Acceptance\n\n<!--\n- AC-1: unproven\n-->\n"),
    ("## Acceptance\n", "## Acceptance\n\n- AC-1: `web/a.spec.ts::title` (extra)\n"),
    ("## Acceptance\n", "- AC-1: unproven\n\n## Acceptance\n"),
])
def test_marked_report_requires_visible_fields_and_only_acceptance_rows(repo, old, new):
    """AC-7."""
    ok(repo, *new_report(repo, "--out", REPORT, "--round", "2", "--verdict", "block"))
    path = repo / REPORT
    path.write_text(path.read_text().replace(old, new))
    git(repo, "add", REPORT)
    run = hook(repo)
    assert run.returncode == 1 and REPORT in run.stderr, run.stderr


def test_staged_plan_checks_active_alternate_index_rename_and_deletion(repo):
    """AC-10."""
    path = repo / PLAN
    good = BASE_TEXT + "\n" + sealed()
    path.write_text(good)
    git(repo, "add", PLAN)
    git(repo, "commit", "-qm", "feat: sealed plan")
    env = {**os.environ, "GIT_INDEX_FILE": str(repo / ".git/form-test-index")}
    git(repo, "read-tree", "HEAD", env=env)
    moved = path.with_name("renamed.md")
    git(repo, "mv", PLAN, str(moved), env=env)
    moved.write_text(good + "\n- `AC-9`: An external requirement.\n")
    git(repo, "add", str(moved), env=env)
    moved.write_text(good)
    assert hook(repo).returncode == 0
    r = hook(repo, env)
    assert r.returncode == 1 and "renamed.md" in r.stderr and "AC-9" in r.stderr
    git(repo, "rm", "-f", str(moved), env=env)
    assert hook(repo, env).returncode == 0


def test_staged_nonregular_blob_and_unresolved_stage_are_refused(repo):
    """AC-10."""
    path = repo / PLAN
    path.unlink()
    path.symlink_to(repo / "README.md")
    git(repo, "add", PLAN)
    r = hook(repo)
    assert r.returncode == 2 and "stage-zero" in r.stderr
    git(repo, "reset", "--", PLAN)
    oid = git(repo, "rev-parse", f"HEAD:{PLAN}")
    subprocess.run(["git", "update-index", "--index-info"], input=(
        f"0 {'0' * len(oid)}\t{PLAN}\n100644 {oid} 1\t{PLAN}\n100644 {oid} 2\t{PLAN}\n"),
        cwd=repo, check=True, text=True)
    assert hook(repo).returncode == 2


def test_validate_work_uses_pinned_objects_and_literal_identity(repo):
    """AC-11/12."""
    path = repo / PLAN
    path.write_text(BASE_TEXT + "\n" + sealed())
    git(repo, "add", PLAN)
    git(repo, "commit", "-qm", "feat: marked plan")
    valid_tip = git(repo, "rev-parse", "HEAD")
    sibling = path.with_name("2026-10-15-sibling.md")
    sibling.write_text(BASE_TEXT)
    path.write_text(BASE_TEXT + "\n" + sealed().replace(TITLE, "edited without resealing"))
    git(repo, "add", PLAN, str(sibling))
    git(repo, "commit", "-qm", "feat: sibling plan")
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-qb", "7-sibling")
    path.write_text(BASE_TEXT + "\n" + sealed())
    mod = load_script(repo / "scripts/process/form.py")
    with pytest.raises(ValueError, match="ambiguous.*exact.*slug"):
        mod.validate_work(repo, work="7", tip=tip)
    assert mod.validate_work(repo, work="widget", tip=valid_tip) == []
    assert any("seal" in p for p in mod.validate_work(repo, work=path.stem, tip=tip))
    assert mod.validate_work(repo, work="sibling", tip=tip) == []
    with pytest.raises(ValueError, match="missing"):
        mod.validate_work(repo, work="missing", tip=tip)
    with pytest.raises(ValueError, match="unreadable"):
        mod.validate_work(repo, work="widget", tip="f" * 40)


def test_tool_event_is_observational(repo):
    """AC-13."""
    add_ac(repo)
    log = repo / ".git/process-gate-events.jsonl"
    row, = [json.loads(line) for line in log.read_text().splitlines()]
    assert row["gate"] == "form:ac" and row["outcome"] == "pass" and row["duration_s"] >= 0
    log.unlink()
    log.mkdir()
    ok(repo, "check", "--plan", PLAN)


def test_literal_form_name_in_a_legacy_report_does_not_opt_in(repo):
    """AC-8. A prose mention of the command's marker name is legacy."""
    path = repo / REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Review\n\nThe `form:report` marker distinguishes generated reports.\n")
    git(repo, "add", REPORT)
    assert hook(repo).returncode == 0


@pytest.mark.parametrize(("rel", "marker"), [(PLAN, "criteria"), (REPORT, "report")])
@pytest.mark.parametrize("mention", [
    "Finding: `<!-- form:{marker} v1 -->` is documented.",
    "Finding: `the literal\nmarker <!-- form:{marker} v1 -->` is documented.",
    "The hook validates\nform:{marker} headers on generated files.",
    "<!-- minor --> mentions form:{marker} in prose.",
])
def test_legacy_marker_examples_and_prose_do_not_opt_in(repo, rel, marker, mention):
    """AC-8/10. Opt-in comes from marker syntax, not the marker's name."""
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = BASE_TEXT if rel == PLAN else "# Review\n"
    path.write_text(prefix + "\n" + mention.format(marker=marker) + "\n")
    git(repo, "add", rel)
    result = hook(repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("rel", "marker"), [(PLAN, "criteria"), (REPORT, "report")])
def test_wrapped_marker_comment_is_recognized_as_malformed(repo, rel, marker):
    """AC-3/7. A broken marker comment still opts in, even after a hard wrap."""
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Record\n\n<!--\nform:{marker} v1 -->\n")
    git(repo, "add", rel)
    result = hook(repo)
    assert result.returncode == 1 and "form" in result.stderr, result.stderr


@pytest.mark.parametrize("rel", ["widget.MD", "widget.markdown", r"sub\widget.md"])
def test_staged_marked_reports_are_checked_on_every_attest_report_path(repo, rel):
    """AC-7/8. Report intake and the index check share the report directory scope."""
    if "\\" in rel and os.name == "nt":
        pytest.skip("Windows uses backslashes as path separators")
    ok(repo, *new_report(repo, "--out", REPORT))
    path = (repo / REPORT).with_name(rel)
    rel = path.relative_to(repo).as_posix()
    path.write_bytes((repo / REPORT).read_bytes() + b"not an evidence row\n")
    git(repo, "add", rel)
    result = hook(repo)
    assert result.returncode == 1 and "visible AC row" in result.stderr, result.stderr
    result = form(repo, "check", "--report", rel)
    assert result.returncode == 1 and "visible AC row" in result.stderr, result.stderr
    path.write_text("# A legacy report\n")
    git(repo, "add", rel)
    assert hook(repo).returncode == 0


def test_marked_report_requires_review_key_even_with_legacy_audit_alias(repo):
    """AC-7."""
    ok(repo, *new_report(repo, "--out", REPORT))
    path = repo / REPORT
    path.write_text(path.read_text().replace("review: lens", "audit: lens"))
    git(repo, "add", REPORT)
    assert hook(repo).returncode == 1


def test_requirement_writer_rejects_embedded_template_placeholder(repo):
    """AC-4."""
    before = (repo / PLAN).read_bytes()
    result = form(repo, "ac", "add", "--plan", PLAN,
                  "--text", "When saved, the widget shall <response>.", "--test", "tests/a.py::test_a")
    assert result.returncode == 1 and (repo / PLAN).read_bytes() == before


def test_validate_work_refuses_unreadable_committed_plan_bytes(repo):
    """AC-11. The staged legacy compatibility path does not govern the pinned API."""
    (repo / PLAN).write_bytes(BASE_TEXT.encode() + b"\xff\n")
    git(repo, "add", PLAN)
    git(repo, "commit", "-qm", "docs: unreadable plan")
    mod = load_script(repo / "scripts/process/form.py")
    with pytest.raises(ValueError, match="unreadable"):
        mod.validate_work(repo, work="widget", tip=git(repo, "rev-parse", "HEAD"))


def test_report_publication_refuses_a_file_created_after_the_path_check(repo, monkeypatch):
    """AC-5. A creator outside the worktree lock still gets no overwrite."""
    mod = load_script(repo / "scripts/process/form.py")
    target = repo / REPORT
    real_link = mod.os.link
    other = b"independently created report\n"

    def link(src, dst):
        assert src.read_bytes().startswith(b"work: widget\n")
        target.write_bytes(other)
        real_link(src, dst)

    monkeypatch.setattr(mod.os, "link", link)
    assert mod.main(list(new_report(repo, "--out", REPORT)), root=repo) == 2
    assert target.read_bytes() == other
    assert not list(target.parent.glob(".form-*"))


@pytest.mark.parametrize("marked", [True, False])
def test_evidence_set_keeps_other_rows(repo, marked):
    """AC-2. Replace the first occurrence and remove all duplicates in one write."""
    ok(repo, *new_report(repo, "--out", REPORT))
    path = repo / REPORT
    header = path.read_bytes().replace(b"\n", b"\r\n")
    if not marked:
        header = header.replace(b"<!-- form:report v1 required -->\r\n", b"")
    other = b"  - AC-2: unproven\t\n"
    before = header + b"- AC-1: unproven\r\n" + other + b"- AC-1: struck\r\n"
    path.write_bytes(before)
    result = form(repo, "evidence", "set", "--report", REPORT, "--ac", "1", "--struck")
    assert result.returncode == (0 if marked else 1), result.stderr
    assert path.read_bytes() == (header + b"- AC-1: struck\r\n" + other if marked else before)


@pytest.mark.parametrize("action", ["set", "add"])
def test_evidence_test_is_checked_at_artifact_head(repo, action):
    """AC-2. The current checkout cannot lend a test to an older artifact."""
    ok(repo, *new_report(repo, "--out", REPORT))
    path = repo / REPORT
    before = path.read_bytes()
    test = "tests/test_widget.py"
    (repo / test).parent.mkdir(exist_ok=True)
    (repo / test).write_text("def test_widget():\n    assert True\n")
    git(repo, "add", test)
    git(repo, "commit", "-qm", "test: add a later test")
    args = ("evidence", action, "--report", REPORT, "--ac", "1", "--test", f"{test}::test_widget")
    rejected = form(repo, *args)
    assert rejected.returncode == 1 and "form.report.test-at-head" in rejected.stderr, rejected.stderr
    assert "does not exist at head" in rejected.stderr
    assert path.read_bytes() == before
    path.unlink()
    ok(repo, *new_report(repo, "--out", REPORT))
    ok(repo, *args)


def test_evidence_test_uses_reviewed_base_policy(repo):
    """AC-2. A change to the policy at head cannot lend a test to its own review."""
    policy = repo / "docs/process/model-policy.local.json"
    git(repo, "checkout", "-q", "main")
    policy.write_text(json.dumps({"review_evidence": {"python_files": ["check_*.py"]}}))
    git(repo, "add", str(policy))
    git(repo, "commit", "-qm", "test: set the base's collection pattern")
    git(repo, "checkout", "-q", "7-widget")
    git(repo, "merge", "-q", "--no-edit", "main")
    policy.write_text(json.dumps({"review_evidence": {"python_files": ["test_*.py"]}}))
    (repo / "tests").mkdir(exist_ok=True)
    for path in ("tests/check_widget.py", "tests/test_widget.py"):
        (repo / path).write_text("def test_widget():\n    assert True\n")
    git(repo, "add", str(policy), "tests")
    git(repo, "commit", "-qm", "test: provide tests with conflicting collection rules")
    ok(repo, *new_report(repo, "--out", REPORT))
    args = ("evidence", "set", "--report", REPORT, "--ac", "1", "--test")
    refused = form(repo, *args, "tests/test_widget.py::test_widget")
    assert refused.returncode == 1 and "form.report.test-at-head" in refused.stderr
    ok(repo, *args, "tests/check_widget.py::test_widget")


@pytest.mark.parametrize("action", ["add", "set"])
def test_evidence_test_uses_base_when_fork_is_ambiguous(repo, action):
    """AC-2. An unreadable fork leaves the policy at the report's artifact base."""
    main = git(repo, "rev-parse", "main")
    test = "tests/test_widget.py"
    (repo / test).parent.mkdir(exist_ok=True)
    (repo / test).write_text("def test_widget():\n    assert True\n")
    git(repo, "add", test)
    git(repo, "commit", "-qm", "test: provide evidence")
    branch = git(repo, "rev-parse", "HEAD")
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    other = git(repo, "commit-tree", tree, "-p", main, "-m", "parallel change")
    head = git(repo, "commit-tree", tree, "-p", branch, "-p", other, "-m", "branch merge")
    git(repo, "reset", "--hard", head)
    ok(repo, *new_report(repo, "--out", REPORT))
    remote = git(repo, "commit-tree", tree, "-p", other, "-p", branch, "-m", "remote merge")
    git(repo, "update-ref", "refs/remotes/origin/main", remote)
    assert set(git(repo, "merge-base", "--all", head, remote).splitlines()) == {branch, other}

    ok(repo, "evidence", action, "--report", REPORT, "--ac", "1", "--test", f"{test}::test_widget")


@pytest.mark.parametrize(("tier", "verdict", "collection"), [
    (2, "pass", "test_fork.py"),
    (2, None, "test_fork.py"),
    (2, "block", "test_base.py"),
    (3, "pass", "test_base.py"),
])
def test_evidence_test_selects_fork_only_for_tier_two_code_pass(repo, tier, verdict, collection):
    """AC-2. A draft can prepare a delta pass, while a block uses its own base."""
    policy = "docs/process/model-policy.local.json"
    git(repo, "checkout", "-q", "main")
    (repo / policy).write_text(json.dumps({"review_evidence": {"python_files": ["test_fork.py"]}}))
    git(repo, "add", policy)
    git(repo, "commit", "-qm", "test: pin fork policy")
    fork = git(repo, "rev-parse", "main")
    git(repo, "checkout", "-q", "7-widget")
    git(repo, "merge", "-q", "--no-edit", "main")
    (repo / PLAN).write_text(BASE_TEXT.replace("tier: 2", f"tier: {tier}"))
    (repo / policy).write_text(json.dumps({"review_evidence": {"python_files": ["test_base.py"]}}))
    git(repo, "commit", "-qam", "test: pin a different policy at the artifact base")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "tests").mkdir(exist_ok=True)
    for candidate in ("test_fork.py", "test_base.py"):
        (repo / "tests" / candidate).write_text("def test_widget():\n    assert True\n")
    git(repo, "add", "tests")
    git(repo, "commit", "-qm", "test: provide candidates at head")
    flags = ("--verdict", verdict) if verdict else ()
    ok(repo, *new_report(repo, "--out", REPORT, *flags))
    path = repo / REPORT
    path.write_text(path.read_text().replace(f"base={fork}", f"base={base}"))

    ok(repo, "evidence", "set", "--report", REPORT, "--ac", "1", "--test",
       f"tests/{collection}::test_widget")


def test_skip_plan_review_id(repo):
    """AC-3. Refuse foreign ids and a duplicate even through the historical alias."""
    (repo / PLAN).write_text(BASE_TEXT.replace("#7", "#42"))
    git(repo, "commit", "-qam", "docs: name issue 42")
    args = ("skip", "--plan", PLAN, "--kind", "cross-model", "--reason", "No second family.")
    assert form(repo, *args, "--work", "9-plan").returncode == 1
    result = ok(repo, *args, "--work", "42-plan")
    assert f"attest with --with {PLAN}" in result.stdout
    before = (repo / PLAN).read_bytes()
    assert before.endswith(b"\n\nskipped cross-model work=42-plan: No second family.\n")
    duplicate = form(repo, "skip", "--plan", PLAN, "--kind", "codex-review", "--work", "42-plan",
                     "--reason", "Repeat the same record.")
    assert duplicate.returncode == 1 and "already" in duplicate.stderr
    assert (repo / PLAN).read_bytes() == before


def test_form_fail_event_records_rule_and_paths(repo):
    """AC-5. A form failure is visible both to the caller and in the event."""
    ok(repo, *new_report(repo, "--out", REPORT))
    result = form(repo, "evidence", "set", "--report", REPORT, "--ac", "1",
                  "--test", "tests/test_missing.py::test_missing")
    assert result.returncode == 1 and "form.report.test-at-head" in result.stderr
    event = json.loads((repo / ".git/process-gate-events.jsonl").read_text().splitlines()[-1])
    assert event["paths"] == [REPORT]
    assert event["outcome"] == "fail" and "form.report.test-at-head" in event["reason"]


def test_plan_qualify_preserves_code_comments_and_existing_citations(repo):
    """AC-1. Qualify prose while keeping the rest of the plan byte-identical."""
    path = repo / PLAN
    tail = ("AC19 and AC19 apply.\n"
            "Compare <!-- AC19 is hidden --> AC19 to NAV-US-003#AC18,AC19.\n"
            "The existing citations are `NAV-US-003#AC18`, AC19.\n"
            "The example command is `echo AC19`.\n"
            "```\nAC19 is an example.\n```\n"
            "\n    echo AC19\n")
    before = (BASE_TEXT + "\n" + tail).replace("\n", "\r\n").encode()
    path.write_bytes(before)
    args = ("plan", "qualify", "--plan", PLAN, "--ac", "19")
    result = form(repo, *args, "--story", "unqualified")
    assert result.returncode == 1 and path.read_bytes() == before
    ok(repo, *args, "--story", "NAV-US-003")
    after = before.replace(b"AC19 and AC19 apply", b"NAV-US-003#AC19 and NAV-US-003#AC19 apply").replace(
        b"hidden --> AC19 to", b"hidden --> NAV-US-003#AC19 to")
    assert path.read_bytes() == after
    assert form(repo, *args, "--story", "NAV-US-003").returncode == 1
    assert path.read_bytes() == after


@pytest.mark.parametrize("legacy", [False, True])
def test_both_report_markers_full_chain(repo, legacy):
    """AC-1/2, R2-1: both markers survive writers, staged checks and attest."""
    bundle = repo / "bundle.md"
    built = subprocess.run(
        [sys.executable, "scripts/process/make_review_bundle.py", "--base", "main",
         "--skip-preflight", "-o", str(bundle)], cwd=repo, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    assert "form: required" in bundle.read_text().split("\n\n", 1)[0]
    ok(repo, *new_report(repo, "--bundle", str(bundle), "--out", REPORT, explicit=False))
    path = repo / REPORT
    required = "<!-- form:report v1 required -->"
    assert required in path.read_text()
    assert f"bundle: sha256={hashlib.sha256(bundle.read_bytes()).hexdigest()}" in path.read_text()
    if legacy:
        path.write_text(path.read_text().replace(required, "<!-- form:report v1 -->"))
    path.write_text(path.read_text().replace("## Acceptance",
                                            "FINDING sev=minor action=accept by=codex State question\n\n## Acceptance"))
    ok(repo, "finding", "effect", REPORT, "--n", "1", "--property", "State", "--effect", "Named a boundary")
    ok(repo, "evidence", "set", "--report", REPORT, "--ac", "1", "--unproven")
    ok(repo, "report", "verdict", "--report", REPORT, "block")
    git(repo, "add", REPORT)
    ok(repo, "check", "--staged")
    run = subprocess.run(
        [sys.executable, "scripts/process/attest.py", "--work", "widget", "--with", REPORT,
         "--bundle", str(bundle), "--tier", "2", "--reviewer", "lens", "--model", "gpt-5.3-codex",
         "--independence", "bundle,non-implementing", "--verdict", "block"],
        cwd=repo, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr + run.stdout
    assert path.read_text().rsplit("\n## ", 1)[1] == "Acceptance\n- AC-1: unproven\n"


def test_plan_new_sealed_passes_contract(repo):
    """AC-1/9, R2-12: a new plan is sealed and can graduate from placeholders."""
    rel = ".process-work/plans/2026-10-14-new-widget.md"
    path = repo / rel
    command = ("plan", "new", "--path", rel, "--title", "New widget", "--issue", "#8",
               "--tier", "2", "--risk", "elevated")
    missing = form(repo, *command)
    assert missing.returncode == 2 and "--ac" in missing.stderr
    assert not path.exists()
    ok(repo, *command, "--ac", TITLE, "--test", "AC-1=tests/widget.py::test_open",
       "--ac", "When closed, the widget shall hide the summary.",
       "--test", "AC-2=tests/widget.py::test_close")
    original = path.read_bytes()
    assert b"<!-- form:plan v1 required -->" in original
    assert b"## Owner examples" in original and b"## Reality check" in original
    assert b"AC-1: `tests/widget.py::test_open`" in original
    assert form(repo, *command, "--ac", TITLE).returncode == 2
    assert path.read_bytes() == original
    mod = load_script(repo / "scripts/process/form.py")
    findings = mod.contract_findings(rel, original)
    assert findings and all("form.placeholder" in f or "form.owner-examples" in f for f in findings), findings
    draft, _ = original.decode().split("## Owner examples", 1)
    path.write_text(draft.replace("TODO", "Filled") + OWNER_EXAMPLES)
    for n in (1, 2):
        ok(repo, "ac", "meta", rel, f"AC-{n}", "--source", f"EX-{n}")
    ok(repo, "check", "--plan", rel)
    assert not mod.contract_findings(rel, path.read_bytes())
    git(repo, "add", rel)
    git(repo, "commit", "-qm", "docs: fill plan")
    bundle = subprocess.run(
        [sys.executable, "scripts/process/make_review_bundle.py", "--base", "main",
         "--plan-review", "--plan", "new-widget"], cwd=repo, capture_output=True, text=True)
    assert bundle.returncode == 0 and "form." not in bundle.stderr, bundle.stderr


def test_plan_new_without_tests_returns_editable_sealed_draft(repo):
    rel = ".process-work/plans/draft.md"
    ok(repo, "plan", "new", "--path", rel, "--title", "Draft", "--issue", "#8", "--tier", "2",
       "--risk", "low", "--ac", TITLE)
    mod = load_script(repo / "scripts/process/form.py")
    data = (repo / rel).read_bytes()
    findings = mod.contract_findings(rel, data)
    assert all("form.placeholder" in f for f in findings)
    assert any("AC-1" in f and "ac test" in f for f in findings)
    ok(repo, "ac", "test", "--plan", rel, "--id", "AC-1", "--test", "tests/widget.py::test_open")
    assert not any("AC-1" in f for f in mod.contract_findings(rel, (repo / rel).read_bytes()))


def test_missing_section_and_seal_are_findings(repo):
    mod = load_script(repo / "scripts/process/form.py")
    data = b"# Widget\n\n<!-- form:plan v1 required -->\n\nissue: #7\ntier: 2\nrisk: low\n"
    findings = mod.contract_findings(PLAN, data)
    assert any("form.section-missing" in f and "## Acceptance criteria" in f for f in findings)
    assert any("form.seal-missing" in f and "form.py ac" in f for f in findings)


@pytest.mark.parametrize(("line", "placeholder"), [
    ("<details>More details</details>", False),
    ("<details>\nMore details\n</details>", False),
    ("<https://example.test/>", False),
    ("...the remainder follows.", False),
    ("TODO is the name of the imported field.", False),
    ("<replace this>", True),
    ("...", True),
    ("TODO", True),
])
def test_contract_placeholders_are_whole_values(repo, line, placeholder):
    ok(repo, "plan", "new", "--path", PLAN.replace("widget", "sample"), "--title", "Sample",
       "--issue", "#7", "--tier", "1", "--risk", "low", "--ac", TITLE,
       "--test", "AC-1=tests/test_app.py::test_open")
    sample = PLAN.replace("widget", "sample")
    data = (repo / sample).read_text().replace("TODO: describe the outcome.", line, 1).encode()
    findings = load_script(repo / "scripts/process/form.py").contract_findings(sample, data)
    assert any("form.placeholder" in f and "## Core goal" in f for f in findings) is placeholder


@pytest.mark.parametrize("legacy", [False, True])
def test_finding_ids_differ_by_phase(repo, legacy):
    """R2-11: matching work, ordinal, family and round remain distinct by phase."""
    reports = Path(REPORT).parent
    original_finding = "FINDING sev=minor action=follow-up by=codex A finding about state"
    ids = []
    for phase in ("plan", "code"):
        report = (reports / f"{phase}.md").as_posix()
        flags = ("--plan-review",) if phase == "plan" else ()
        ok(repo, *new_report(repo, "--round", "1", "--out", report, *flags))
        path = repo / report
        raw = path.read_text().replace("## Acceptance", f"{original_finding}\n\n## Acceptance")
        if legacy:
            raw = raw.replace("form:report v1 required", "form:report v1")
        path.write_text(raw)
        fix = ("finding", "effect", report, "--n", "1", "--property", "Form state",
               "--effect", "Named a missing transition")
        ok(repo, *fix)
        expected = f"widget-{phase}-r1-codex-1"
        ids.append(expected)
        assert f"| {expected} | - | Form state | Named a missing transition |" in path.read_text()
        ok(repo, *fix, "--repeat-of", "earlier-code-r1-codex-1")
        assert path.read_text().count(f"| {expected} |") == 1
        assert path.read_text().count(original_finding + "\n") == 1
        assert path.read_text().rsplit("\n## ", 1)[1] == "Acceptance\n"
        ok(repo, "check", "--report", report)
    assert ids[0] != ids[1]


def test_ac_meta_sidecar_leaves_seal_valid(repo):
    """AC-13, R2-2: provenance has its own bytes and requires a sealed criterion."""
    add_ac(repo, "tests/test_widget.py::test_open")
    path = repo / PLAN
    original = path.read_bytes()
    test = repo / "tests/test_widget.py"
    test.parent.mkdir(exist_ok=True)
    test.write_text("def test_open():\n    assert True\n")
    git(repo, "add", PLAN, str(test))
    git(repo, "commit", "-qm", "test: name widget coverage")
    ok(repo, *new_report(repo, "--out", REPORT))
    ok(repo, "evidence", "set", "--report", REPORT, "--ac", "1", "--test",
       "tests/test_widget.py::test_open")
    attest = [sys.executable, "scripts/process/attest.py", "--work", "widget", "--with", REPORT,
              "--tier", "2", "--reviewer", "lens", "--model", "gpt-5.3-codex", "--verdict", "pass",
              "--independence", "bundle,non-implementing,cross-model", "--dry-run"]
    before = subprocess.run(attest, cwd=repo, capture_output=True, text=True)
    assert before.returncode == 0, before.stderr
    rel = ".process-work/widget/ac-provenance.json"
    sidecar = repo / rel
    ok(repo, "ac", "meta", PLAN, "AC-1", "--source", "EX-1", "--confirmed", "yes",
       "--verified", "red-green", "--kind", "integration")
    assert json.loads(sidecar.read_bytes()) == {
        "work": "widget", "plan": PLAN, "rows": {
            "AC-1": {"source": "EX-1", "confirmed": True, "verified": "red-green", "kind": "integration"},
        },
    }
    assert path.read_bytes() == original
    git(repo, "add", PLAN)
    ok(repo, "check", "--staged")
    after = subprocess.run(attest, cwd=repo, capture_output=True, text=True)
    assert (after.returncode, after.stdout, after.stderr) == (before.returncode, before.stdout, before.stderr)
    ok(repo, "ac", "meta", PLAN, "AC-1", "--kind", "unit")
    prior = sidecar.read_bytes()
    assert json.loads(prior)["rows"]["AC-1"]["source"] == "EX-1"
    denied = form(repo, "ac", "meta", PLAN, "AC-2", "--source", "EX-2")
    assert denied.returncode != 0 and "seal" in denied.stderr
    ok(repo, "ac", "strike", "--plan", PLAN, "--id", "AC-1", "--reason", "superseded")
    denied = form(repo, "ac", "meta", PLAN, "AC-1", "--source", "EX-2")
    assert denied.returncode != 0 and "struck" in denied.stderr
    assert sidecar.read_bytes() == prior


@pytest.mark.parametrize("work", [
    "improvement", "journal", "live", "optimizations", "plans", "reports", "reviews",
    "state", "template-delta", "tmp", "umbrellas", "Reviews",
])
def test_ac_meta_refuses_reserved_process_work_slugs(repo, work):
    """AC-13, R2-2: metadata cannot occupy a reserved work directory."""
    add_ac(repo)
    plan = PLAN.replace("widget", work)
    (repo / PLAN).rename(repo / plan)
    result = form(repo, "ac", "meta", plan, "AC-1", "--kind", "integration")
    assert result.returncode != 0
    assert "reserved .process-work directory" in result.stderr and work in result.stderr
    assert f"mv -i -- {plan} {plan.removesuffix('.md')}-work.md" in result.stderr
    assert not (repo / ".process-work" / work / "ac-provenance.json").exists()


def test_ac_meta_device_provenance_round_trips_to_kpis(render_git, tmp_path):
    """AC-13, R2-2: the reader sees the real sidecar in the closure snapshot."""
    root = render_git(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    (root / PLAN).write_text(BASE_TEXT)
    add_ac(root)
    ok(root, "ac", "meta", PLAN, "AC-1", "--kind", "device")
    now = datetime.now(timezone.utc)
    recorded = now - timedelta(days=2)
    closed = now - timedelta(days=1)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "docs: record device evidence",
        env=dict(os.environ, GIT_AUTHOR_DATE=recorded.isoformat(), GIT_COMMITTER_DATE=recorded.isoformat()))
    kpis = load_script(root / "scripts/process/process_kpis.py")
    issue = {"number": 7, "state": "CLOSED", "closedAt": closed.isoformat()}
    block = kpis._device_waiver(root, "HEAD", {7: {"first": recorded}}, [issue], recorded, now)
    assert block == {"closures": 1, "with_device": 1, "waived": 0,
                     "unknown_provenance": 0, "rate": 0.0}


@pytest.mark.parametrize("tier", ["0", "4"])
def test_plan_new_preserves_supported_plan_tiers(repo, tier):
    rel = ".process-work/plans/another.md"
    ok(repo, "plan", "new", "--path", rel, "--title", "Another", "--issue", "#8", "--tier", tier,
       "--risk", "low", "--ac", TITLE, "--test", "AC-1=tests/widget.py::test_open")
    data = (repo / rel).read_bytes()
    assert f"tier: {tier}\n".encode() in data
    mod = load_script(repo / "scripts/process/form.py")
    assert all("form.placeholder" in f for f in mod.contract_findings(rel, data))


@pytest.mark.parametrize(("sev", "verdict", "named"), [("major", "block", True), ("minor", "block", True),
                                                       ("blocker", "block", False), ("blocker", "pass", True),
                                                       ("major", "pass", False)])
def test_report_verdict_names_a_severity_mismatch_and_allows_the_block(repo, sev, verdict, named):
    """Structural rebuild AC-6 (pre-submit check): `report verdict` names a verdict that
    does not match the severities; it writes the verdict all the same."""
    ok(repo, *new_report(repo, "--out", REPORT))
    path = repo / REPORT
    path.write_text(path.read_text().replace(
        "## Acceptance", f"FINDING sev={sev} action=fix by=codex Something\n\n## Acceptance"))
    run = ok(repo, "report", "verdict", "--report", REPORT, verdict)
    assert ("mismatch" in run.stderr) is named, run.stderr
    assert f"verdict: {verdict}" in path.read_text()


def test_report_verdict_notes_a_blocker_without_the_field(repo):
    """C6: `report verdict` notes a blocker that names no red test and gives no reason —
    always, as a note only; the verdict is written all the same."""
    ok(repo, *new_report(repo, "--out", REPORT))
    path = repo / REPORT
    raw = path.read_text()
    path.write_text(raw.replace(
        "## Acceptance", "FINDING sev=blocker action=fix by=codex the summary is lost\n\n## Acceptance"))
    run = ok(repo, "report", "verdict", "--report", REPORT, "block")
    assert "names no red test" in run.stderr and "the summary is lost" in run.stderr, run.stderr
    assert "verdict: block" in path.read_text()
    path.write_text(raw.replace("## Acceptance", "FINDING sev=blocker action=fix by=codex the summary is lost "
                                "— no red test: only a reader sees it\n\n## Acceptance"))
    run = ok(repo, "report", "verdict", "--report", REPORT, "block")
    assert "red test" not in run.stderr, run.stderr


def test_report_verdict_refuses_a_blocker_without_the_field_when_armed(repo):
    """C6 is enforced where the report is written: armed at the integration target, `report
    verdict` refuses a blocker without the field, an empty or placeholder reason, and a
    `no red test:` reason that names a test; it writes no verdict then."""
    git(repo, "checkout", "-q", "main")
    (repo / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"blocker_red_field": True}}))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "chore: arm the blocker field")
    git(repo, "checkout", "-q", "7-widget")
    git(repo, "rebase", "-q", "main")
    ok(repo, *new_report(repo, "--out", REPORT))
    path = repo / REPORT
    raw = path.read_text()
    title = "FINDING sev=blocker action=fix by=codex the summary is lost"
    for clause, says in (("", "names no red test"), (" — no red test:", "gives no reason"),
                         (" — no red test: <reason>", "gives no reason"),
                         (" — no red test: see tests/test_widget.py", "names a test"),
                         (" — red: the widget test", "cites no `<path>::<test>`")):
        path.write_text(raw.replace("## Acceptance", title + clause + "\n\n## Acceptance"))
        run = form(repo, "report", "verdict", "--report", REPORT, "block")
        assert run.returncode != 0 and says in run.stderr, (clause, run.stderr)
        assert "verdict:" not in path.read_text(), clause
    path.write_text(raw.replace("## Acceptance", title + " — no red test: only a reader sees it\n\n## Acceptance"))
    ok(repo, "report", "verdict", "--report", REPORT, "block")
    assert "verdict: block" in path.read_text()


def test_skip_to_journal_armed_only(repo):
    """#538: `skip --journal` writes the bound cross-model line to today's shard only where
    the integration ref arms `review_evidence.journal_cross_model_skip`; `--plan` stays."""
    args = ("skip", "--journal", "--kind", "cross-model", "--work", "widget", "--reason",
            "the second family is unavailable on this host")
    shard = repo / f".process-work/journal/issue-7/{datetime.now().date().isoformat()}.md"
    run = form(repo, *args)
    assert run.returncode == 1 and "not armed" in run.stderr, run.stderr
    assert not shard.exists()
    git(repo, "checkout", "-q", "main")
    (repo / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"journal_cross_model_skip": True}}))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "chore: arm the journal skip")
    git(repo, "checkout", "-q", "7-widget")
    run = form(repo, "skip", "--journal", "--kind", "refute", "--work", "widget", "--reason", "no gate")
    assert run.returncode == 1 and "goes to the plan" in run.stderr, run.stderr
    run = ok(repo, *args)
    assert "skipped cross-model work=widget: the second family is unavailable on this host" in shard.read_text()
    assert shard.relative_to(repo).as_posix() in run.stdout
