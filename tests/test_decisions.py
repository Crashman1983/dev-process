import subprocess
import sys

ADR = "docs/process/adr"


def _run(root):
    return subprocess.run(
        [sys.executable, str(root / "scripts/process/check_decisions.py"), "."],
        cwd=root, capture_output=True, text=True,
    )


def _write_adr(root, num, *, status="Accepted", type_="architecture",
               intent="keep", body="Some context.\n", list_it=True):
    p = root / ADR / f"adr-{num}-example.md"
    parts = [f"# ADR-{num}: Example", ""]
    if status is not None:
        parts += ["## Status", "", status, ""]
    if type_ is not None:
        parts += ["## Type", "", type_, ""]
    if intent is not None:
        parts += ["## Intent", "", intent, ""]
    parts += ["## Context", "", body]
    p.write_text("\n".join(parts), encoding="utf-8")
    if list_it:
        readme = root / ADR / "README.md"
        readme.write_text(readme.read_text() + f"\n| {int(num):04d} | Example | {status} |\n")
    return p


def test_seed_tree_passes(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "decision-records: OK" in r.stdout


def test_unlisted_file_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", list_it=False)
    r = _run(out)
    assert r.returncode == 1
    assert "not listed" in r.stdout and "ADR-2" in r.stdout


def test_bad_status_enum_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Acepted")  # typo
    r = _run(out)
    assert r.returncode == 1
    assert "not a valid" in r.stdout and "Status" in r.stdout


def test_bad_intent_enum_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", intent="kept")  # typo
    r = _run(out)
    assert r.returncode == 1
    assert "Intent" in r.stdout and "not one of" in r.stdout


def test_bad_type_enum_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", type_="produkt")  # typo
    r = _run(out)
    assert r.returncode == 1
    assert "Type" in r.stdout


def test_superseded_keep_incoherent_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Superseded by ADR-0003", intent="keep")
    r = _run(out)
    assert r.returncode == 1
    assert "Superseded" in r.stdout and "historical" in r.stdout


def test_superseded_changeplanned_incoherent_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Superseded by ADR-0003", intent="change-planned")
    r = _run(out)
    assert r.returncode == 1
    assert "Superseded" in r.stdout


def test_rejected_and_deprecated_are_valid_statuses(render, tmp_path):
    # a dead proposal must not sit on `proposed` forever; a decision that held
    # once and is discouraged now is `deprecated`, not a lie about the past
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Rejected", intent="tolerated")
    _write_adr(out, "0003", status="Deprecated", intent="tolerated")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_rejected_keep_incoherent_hard(render, tmp_path):
    # rejected never held — there is nothing to keep
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Rejected", intent="keep")
    r = _run(out)
    assert r.returncode == 1
    assert "Rejected" in r.stdout and "historical" in r.stdout


def test_superseded_tolerated_is_ok(render, tmp_path):
    # a superseded-but-tolerated record is coherent (historical debt), not hard
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Superseded by ADR-0003", intent="tolerated")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_unfilled_menu_is_soft(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="Proposed | Accepted | Superseded by ADR-MMMM")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "not chosen" in r.stdout


def test_missing_status_is_hard(render, tmp_path):
    # every decision has a lifecycle; a record with no '## Status' section at all
    # is unreadable on that axis and must be hard (audit coverage: only the enum
    # typo and the empty section were tested, not the wholly-absent section).
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status=None)
    r = _run(out)
    assert r.returncode == 1
    assert "no '## Status' section" in r.stdout


def test_missing_type_is_soft(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", type_=None)
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "no '## Type'" in r.stdout


def test_changeplanned_without_link_is_soft(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", intent="change-planned", body="No follow-up here.\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "no follow-up linked" in r.stdout


def test_changeplanned_with_link_is_clean(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", intent="change-planned",
               body="Migration tracked in ADR-0003.\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "no follow-up linked" not in r.stdout


def test_prose_reference_does_not_satisfy_index_hard(render, tmp_path):
    # regression: a bare ADR-NNNN mention in README prose (e.g. another record's
    # "Superseded by ADR-0002" status) must NOT count the file as listed —
    # only a real index table row does. Otherwise unindexed files pass green.
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", list_it=False)  # no index row of its own
    readme = out / ADR / "README.md"
    # 0002 appears only in prose / a supersession mention, not as its own row
    readme.write_text(readme.read_text() + "\nSee also: superseded by ADR-0002 someday.\n")
    r = _run(out)
    assert r.returncode == 1
    assert "not listed" in r.stdout and "ADR-2" in r.stdout


def test_annotated_and_list_values_are_not_false_red(render, tmp_path):
    # cosmetic formatting must not hard-fail a genuine value: trailing
    # annotation, trailing period, list marker, deeper heading level.
    out = render(tmp_path, {"project_name": "demo"})
    p = out / ADR / "adr-0002-example.md"
    p.write_text(
        "# ADR-0002: Example\n\n"
        "### Status\n\n- Accepted (2026-01).\n\n"
        "## Type\n\nproduct\n\n"
        "## Intent\n\nkeep\n\n"
        "## Context\n\nBody.\n",
        encoding="utf-8",
    )
    readme = out / ADR / "README.md"
    readme.write_text(readme.read_text() + "\n| 0002 | Example | Accepted |\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "not a valid" not in r.stdout and "no '## Status'" not in r.stdout


def test_non_utf8_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    p = out / ADR / "adr-0002-binary.md"
    p.write_bytes(b"# ADR-0002\n\xff\xfe not utf-8\n")
    readme = out / ADR / "README.md"
    readme.write_text(readme.read_text() + "\n| 0002 | Binary | Accepted |\n")
    r = _run(out)
    assert r.returncode == 1
    assert "not valid UTF-8" in r.stdout


def test_empty_section_before_next_heading_is_soft(render, tmp_path):
    # audit: an empty ## Type before ## Intent returned the next heading as the
    # value, hard-failing with nonsense; the documented soft path was unreachable
    out = render(tmp_path, {"project_name": "demo"})
    p = out / ADR / "adr-0002-example.md"
    p.write_text(
        "# ADR-0002: Example\n\n## Status\n\nAccepted\n\n## Type\n\n## Intent\n\nkeep\n\n"
        "## Context\n\nBody.\n", encoding="utf-8")
    readme = out / ADR / "README.md"
    readme.write_text(readme.read_text() + "\n| 0002 | Example | Accepted |\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout  # missing Type is soft, not a false-red
    assert "not one of" not in r.stdout and "not a valid" not in r.stdout


# --- SP62: invariant records need their enforcement twin -------------------

def _write_invariant(root, num, *, status="Accepted", test_section=None,
                     list_it=True):
    p = root / ADR / f"adr-{num}-scope-inheritance.md"
    parts = [f"# ADR-{num}: Scope inheritance", "",
             "## Status", "", status, "",
             "## Type", "", "invariant", "",
             "## Intent", "", "keep", ""]
    if test_section is not None:
        parts += ["## Test", "", test_section, ""]
    parts += ["## Context", "", "A turn inherits its conversation's scope.\n"]
    p.write_text("\n".join(parts), encoding="utf-8")
    if list_it:
        readme = root / ADR / "README.md"
        readme.write_text(readme.read_text()
                          + f"\n| {int(num):04d} | Scope | {status} |\n")
    return p


def test_accepted_invariant_without_test_hard(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_invariant(out, "0002", status="Accepted", test_section=None)
    r = _run(out)
    assert r.returncode == 1
    assert "invariant" in r.stdout and "'## Test'" in r.stdout


def test_proposed_invariant_without_test_soft(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_invariant(out, "0002", status="Proposed", test_section=None)
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert "invariant without a '## Test'" in r.stdout


def test_accepted_invariant_with_test_ok(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_invariant(out, "0002", status="Accepted",
                     test_section="tests/test_scope_matrix.py::test_inheritance_table")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_invariant_is_a_valid_type(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0003", type_="invariant")
    r = _run(out)
    # valid type; missing Test on an accepted invariant is the only new hard
    assert "is not one of" not in r.stdout
    # v2.133 I: the template names the observable result and the case that separates it
    tpl = " ".join((out / ADR / "template.md").read_text().split())
    assert "An invariant names its result, owner and distinguishing case" in tpl
    assert ("the delivery writer leaves one write after a same-ID retry, two after two IDs with "
            "identical bytes") in tpl
    assert "criteria and transitions that touch the rule cite this record and reuse that test" in tpl
    assert "## Test" in tpl and "Record an invariant on the third fix of the same behaviour" in tpl


# --- v2.102 (#443): an axis heading is one a reader sees --------------------------------

def test_a_status_heading_in_code_or_a_comment_is_no_section(render, tmp_path):
    """v2.102 named change: a quoted or commented `## Status` states no lifecycle."""
    out = render(tmp_path, {"project_name": "demo"})
    for n, hidden in enumerate(("```\n## Status\n\nAccepted\n```\n", "<!--\n## Status\n\nAccepted\n-->\n")):
        _write_adr(out, "0002", status=None, body=hidden, list_it=n == 0)
        r = _run(out)
        assert r.returncode == 1 and "no '## Status' section" in r.stdout, (hidden, r.stdout)


def test_a_bare_heading_ends_an_axis_and_is_no_value(render, tmp_path):
    """#443 AC-2: `##` alone is an empty heading — it ends the section, it is not its value."""
    out = render(tmp_path, {"project_name": "demo"})
    _write_adr(out, "0002", status="##\nAccepted")
    r = _run(out)
    assert "not a valid" not in r.stdout and "'## Status' section is empty" in r.stdout, r.stdout


def test_an_indented_axis_heading_counts(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    p = _write_adr(out, "0002")
    p.write_text(p.read_text().replace("## Status", "   ## Status ##"), encoding="utf-8")
    r = _run(out)
    assert r.returncode == 0 and "no '## Status'" not in r.stdout, r.stdout


def test_a_record_that_reads_two_ways_is_hard(render, tmp_path):
    """#443 AC-3..AC-5: the axis headings could be ones the render does not show."""
    out = render(tmp_path, {"project_name": "demo"})
    for n, (tail, needle) in enumerate((("```md\n```suffix\n## Status\n```\n", "reads as text, but as quoted"),
                                        ("<!--\n```\n-->\n\n## Test\n", "a code fence stands inside"),
                                        ("## Test None\n", "U+2028")), start=2):
        _write_adr(out, f"000{n}", body=tail)
        r = _run(out)
        assert r.returncode == 1 and f"adr-000{n}-example.md: line" in r.stdout and needle in r.stdout, r.stdout
