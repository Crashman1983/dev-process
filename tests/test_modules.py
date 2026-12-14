import subprocess
import sys


def test_module_off_absent(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    assert not (out / "scripts/process/check_doc_drift.py").exists()
    assert not (out / "docs/process/modules/doc-drift-gate.md").exists()


def test_module_on_present(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    assert (out / "scripts/process/check_doc_drift.py").is_file()
    assert (out / "docs/process/modules/doc-drift-gate.md").is_file()


def test_gate_detects_broken_reference(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"
    # clean tree: gate passes
    assert subprocess.run([sys.executable, str(script), str(out)]).returncode == 0
    # inject a doc that references a non-existent file -> gate fails
    (out / "docs/process/broken.md").write_text("See [x](does/not/exist.py).")
    assert subprocess.run([sys.executable, str(script), str(out)]).returncode != 0


def test_gate_passes_with_every_module_on(render, tmp_path):
    """A fresh project with all modules on has no broken reference: a doc never names an
    optional project file as a repo path (downstream v2.131 product-evidence.json)."""
    modules = {"speckit": True, "doc_drift_gate": True, "arch_onboarding": True, "feature_registry": True,
               "github_issues": True, "git_hooks": True, "sbom": True, "telemetry": True,
               "design_contracts": True, "sim_pool": True, "tower_ui": True, "optimization": True,
               "inventories": True, "live_preview": True}
    out = render(tmp_path, {"project_name": "d", "modules": modules})
    script = out / "scripts/process/check_doc_drift.py"
    result = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_gate_skips_runtime_process_work_paths(render, tmp_path):
    # .process-work/ files are runtime working memory, never shipped — a doc
    # referencing one literally (e.g. .process-work/inbox.md) must not be flagged
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"
    (out / "docs/process/conv.md").write_text("Capture in `.process-work/inbox.md`.")
    assert subprocess.run([sys.executable, str(script), str(out)]).returncode == 0


def test_gate_skips_absent_local_files_but_checks_present_ones(render, tmp_path):
    """a `*.local.*` file is a checkout's own: a fresh clone without it is not drift"""
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"

    def gate():
        return subprocess.run([sys.executable, str(script), str(out)],
                              capture_output=True, text=True)
    doc = out / "docs/process/local.md"
    doc.write_text("Override in `docs/process/gates.local.json` and `.claude/settings.local.json`;\n"
                   "see `scripts/process/hook.local.py::absent_fn`.\n")
    assert gate().returncode == 0, gate().stdout
    # present, a local file is checked like any other: its missing symbol is red
    (out / "scripts/process/hook.local.py").write_text("def other():\n    pass\n")
    assert "missing symbol 'absent_fn'" in gate().stdout
    # and a non-local missing file is still red
    doc.write_text("See `docs/process/gates.json.bak/missing.md`.\n")
    assert gate().returncode == 1


def test_gate_skips_decision_records(render, tmp_path):
    # ADRs are point-in-time records owned by the decision-records gate; their
    # historical code refs must not read as drift
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"
    (out / "docs/process/adr/adr-0002-old.md").write_text(
        "# ADR-0002: Old\n\nSee `code/that/was/deleted.py`.\n")
    assert subprocess.run([sys.executable, str(script), str(out)]).returncode == 0


def test_gate_notes_anchor_over_budget_without_failing(render, tmp_path):
    # anchors regrow silently — over the line budget the gate notes it for a
    # human but never fails (accretion is a judgment call, not a broken ref)
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"
    claude = out / "CLAUDE.md"
    claude.write_text(claude.read_text() + "filler\n" * 300)
    r = subprocess.run([sys.executable, str(script), str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0
    assert "note:" in r.stdout and "budget" in r.stdout
    # and a raised budget silences the note
    import os
    env = dict(os.environ, ANCHOR_LINE_BUDGET="10000")
    r2 = subprocess.run([sys.executable, str(script), str(out)],
                        capture_output=True, text=True, env=env)
    assert r2.returncode == 0 and "note:" not in r2.stdout


def test_gate_runner_leaves_no_pycache(render, tmp_path):
    # the gates' sibling imports must not litter the adopter repo with
    # untracked __pycache__ (gate_runner sets PYTHONDONTWRITEBYTECODE)
    import subprocess
    import sys
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    r = subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py")],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (out / "scripts/process/__pycache__").exists()


def test_gate_runner_note_ledger_prints_a_note_once(render, tmp_path):
    # v2.8.1: a note unchanged since the last run is not repeated (it would
    # cost tokens in every agent context) — the count is shown, --all-notes
    # restores everything; a NEW note prints immediately
    import subprocess
    import sys
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    runner = [sys.executable, str(out / "scripts/process/gate_runner.py")]
    first = subprocess.run(runner, cwd=out, capture_output=True, text=True)
    assert first.returncode == 0, first.stdout + first.stderr
    assert "review: note: no REVIEW attestations yet" in first.stdout
    second = subprocess.run(runner, cwd=out, capture_output=True, text=True)
    assert second.returncode == 0
    assert "no REVIEW attestations yet" not in second.stdout
    assert "known note(s) unchanged since the last run" in second.stdout
    third = subprocess.run(runner + ["--all-notes"], cwd=out,
                           capture_output=True, text=True)
    assert "no REVIEW attestations yet" in third.stdout
    # a new note appears at once
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-09-07-wip.md").write_text("# WIP\n\ntier: 2\n")
    fourth = subprocess.run(runner, cwd=out, capture_output=True, text=True)
    assert "active Tier 2 plan(s)" in fourth.stdout
    assert not (out / "process-notes-ledger").exists()  # lives in .git/


def test_gate_runner_names_hand_edited_manifest_cause(render, tmp_path):
    # SP52: module enabled but script missing (the hand-edited-answers trap)
    # must name the likely cause, not just "can't open file"
    import subprocess
    import sys
    out = render(tmp_path, {"project_name": "d",
                            "modules": {"sbom": True}})
    (out / "scripts/process/check_sbom.py").unlink()
    r = subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py")],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 1
    assert "hand" in r.stderr and "copier update" in r.stderr


def test_gate_runner_dates_a_chronic_red(render, tmp_path):
    # SP70: a gate red for days is wallpaper — the runner prints the age
    import datetime
    import subprocess
    import sys
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    (out / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/journal/x.md").write_text("REVIEW work=1 tier=9\n")  # malformed: red
    runner = [sys.executable, str(out / "scripts/process/gate_runner.py")]
    r1 = subprocess.run(runner, cwd=out, capture_output=True, text=True)
    assert r1.returncode == 1 and "red since" not in r1.stdout  # first day: no age yet
    ledger = out / ".git/process-red-ledger"
    old = (datetime.date.today() - datetime.timedelta(days=12)).isoformat()
    ledger.write_text(f"review {old}\n")
    r2 = subprocess.run(runner, cwd=out, capture_output=True, text=True)
    assert "review (red since" in r2.stdout and "12 day(s)" in r2.stdout
    assert "wallpaper" in r2.stdout
    (out / ".process-work/journal/x.md").unlink()
    r3 = subprocess.run(runner, cwd=out, capture_output=True, text=True)
    assert r3.returncode == 0 and ledger.read_text() == ""  # green: the clock stops


def test_gate_checks_the_path_of_a_symbol_pointer(render, tmp_path):
    """`path/file.py::symbol` names a file the same way `path/file.py` does: the path
    was never checked (the extension is not at the backtick), so a stale pointer
    passed — adopted from a downstream project."""
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"
    (out / "docs/process/pointers.md").write_text(
        "Owner: `scripts/process/check_kernel.py::main`.\n", encoding="utf-8")
    assert subprocess.run([sys.executable, str(script), str(out)]).returncode == 0
    (out / "docs/process/pointers.md").write_text(
        "Owner: `scripts/process/gone.py::main`.\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True)
    assert r.returncode != 0 and "scripts/process/gone.py" in r.stdout + r.stderr, r.stdout


def test_fenced_paths_ignored_and_relative_links_resolved(render, tmp_path):
    """P10.3 (AC-17): check_doc_drift ignores paths in fenced blocks/HTML comments, resolves
    bare relative Markdown links doc.parent-first, recognizes module constants and parametrized
    pytest IDs, and refuses paths escaping the repo root."""
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    script = out / "scripts/process/check_doc_drift.py"
    (out / "docs/process/sub").mkdir(parents=True, exist_ok=True)
    (out / "docs/process/sub/sibling.md").write_text("# Sibling\n", encoding="utf-8")
    (out / "mod.py").write_text("MAX_ITEMS = 10\nTYPED: int = 5\ndef test_calc():\n    pass\n",
                                encoding="utf-8")
    (out / "docs/process/sub/guide.md").write_text(
        "# Guide\n\n"
        "See [sibling](sibling.md), [local](../testing.local.json), `mod.py::MAX_ITEMS`, "
        "`mod.py::TYPED`, and `mod.py::test_calc[param1]`.\n\n"
        "```bash\n"
        "See `does/not/exist.py` and [fake](nope/missing.md).\n"
        "```\n\n"
        "<!-- hidden: `also/not/real.py` -->\n",
        encoding="utf-8",
    )
    r = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr

    # Broken bare sibling link must fail (non-vacuous check)
    (out / "docs/process/sub/broken_sibling.md").write_text("Bad: [x](nonexistent.md)\n", encoding="utf-8")
    r_sib = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True)
    assert r_sib.returncode == 1 and "missing 'nonexistent.md'" in r_sib.stdout, r_sib.stdout
    (out / "docs/process/sub/broken_sibling.md").unlink()

    # Absent in-repo ../ link reports missing, NOT escapes repo root
    (out / "docs/process/sub/missing_up.md").write_text("Bad: [x](../nonexistent.md)\n", encoding="utf-8")
    r_up = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True)
    assert r_up.returncode == 1 and "missing '../nonexistent.md'" in r_up.stdout
    assert "escapes repo root" not in r_up.stdout, r_up.stdout
    (out / "docs/process/sub/missing_up.md").unlink()

    # Path escaping the repo root must be rejected
    (out / "docs/process/sub/escape.md").write_text("Bad: [out](../../../../etc/hosts)\n",
                                                    encoding="utf-8")
    r_esc = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True)
    assert r_esc.returncode == 1 and "escapes repo root" in r_esc.stdout, r_esc.stdout + r_esc.stderr



def test_doc_drift_reports_non_utf8_instead_of_crashing(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    (out / "docs/process/latin1.md").write_bytes("gr\xfc\xdfe".encode("latin-1"))
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_doc_drift.py"), "."],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 1
    assert "Traceback" not in r.stderr
    assert "not valid UTF-8" in r.stdout


def test_telemetry_off_attest_unchanged(render_git, tmp_path):
    import subprocess
    import sys

    out = render_git(tmp_path / "off", {"project_name": "d"})
    scripts = out / "scripts/process"
    assert not (scripts / "observe_events.py").exists()
    assert not (scripts / "attest_codes.py").exists()
    assert not (scripts / "owner_touch.py").exists()
    done = subprocess.run([sys.executable, str(scripts / "attest.py"), "--work", "widget"],
                          cwd=out, capture_output=True, text=True)
    assert done.returncode == 2
    assert done.stdout == "" and "the following arguments are required" in done.stderr
    assert not list((out / ".git").glob("observations*"))


def test_telemetry_off_nightly_unchanged(render_git, tmp_path):
    out = render_git(tmp_path / "off", {"project_name": "library"})
    scripts = out / "scripts/process"
    assert not (scripts / "observe_events.py").exists()
    cli = [sys.executable, str(scripts / "test_select.py"), "nightly"]
    status = subprocess.run([*cli, "--status"], cwd=out, capture_output=True, text=True)
    assert status.returncode == 1
    assert status.stdout == ("test_select: nightly record — missing, head ?; "
                             "no committed train_select at the origin integration tip\n")
    assert status.stderr == ""
    refused = subprocess.run(cli, cwd=out, capture_output=True, text=True)
    assert refused.returncode == 2 and refused.stdout == ""
    assert refused.stderr.startswith("test_select: nightly — ")
    assert refused.stderr.endswith("; nothing ran, nothing recorded\n")
    assert not list((out / ".git").glob("observations-*.jsonl"))
    assert not (out / ".git/process-nightly/full.json").exists()
