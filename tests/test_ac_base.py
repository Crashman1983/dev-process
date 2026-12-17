"""U8.2 (AC-17): an acceptance test must fail on the base.

`ac_base.py` measures each criterion in two detached worktrees — the merge base with the
candidate's test files copied in from the candidate commit, and the candidate — through
the stack runner and the JUnit case identity `red_evidence.py` reads. Synthetic repos only."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import TEMPLATE_SCRIPTS, git, git_out, write

sys.path.insert(0, str(TEMPLATE_SCRIPTS))
import ac_base  # noqa: E402

STACK = {"name": "py", "paths": ["**"], "tests": ["tests/**"], "cwd": ".",
         "runner": [sys.executable, "-m", "pytest", "-q", "{paths}"], "full": None, "timeout": 300.0}
CFG = {"stacks": [STACK]}

BASE_FILES = {
    "calc.py": "def add(a, b):\n    return a - b\n\n\ndef table():\n    return {}\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "",
    "tests/test_old.py": "import calc\n\n\ndef test_sub_exists():\n    assert calc.add(2, 0) == 2\n",
}
CAND_FILES = {
    "calc.py": "def add(a, b):\n    return a + b\n\n\ndef table():\n    return {'k': 1}\n\n\ndef mul(a, b):\n"
               "    return a * b\n",
    "tests/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef two():\n    return 2\n",
    "tests/test_add.py": "import calc\n\n\ndef test_add():\n    assert calc.add(1, 2) == 3\n",
    "tests/test_key.py": "import calc\n\n\ndef test_key():\n    assert calc.table()['k'] == 1\n",
    "tests/test_key_free.py": "import calc\n\n\ndef test_key_free():\n    assert calc.table()['k'] == 1\n",
    "tests/test_pass.py": "import calc\n\n\ndef test_already():\n    assert calc.add(2, 0) == 2\n",
    "tests/test_import.py": "from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n",
    "tests/test_fixture.py": "import calc\n\n\ndef test_uses_two(two):\n    assert calc.add(two, two) == 4\n",
    "tests/test_skip.py": "import pytest\n\n\ndef test_skipped():\n    pytest.skip('later')\n",
    "tests/test_param.py": "import calc\nimport pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\n"
                           "def test_twice(n):\n    assert calc.add(n, n) == 2 * n\n",
    "tests/test_setup.py": "import pytest\n\n\n@pytest.fixture\ndef broken():\n    raise RuntimeError('x')\n\n\n"
                           "def test_setup(broken):\n    assert True\n",
}
PLAN = """# Plan

tier: 2

## Acceptance criteria

- AC-1: When two numbers are added, calc shall return their sum.
- AC-1: `tests/test_add.py::test_add`
- AC-2: When a key is read, the table shall hold it. expect=KeyError
- AC-2: `tests/test_key.py::test_key`
- AC-3: When a key is read, the table shall hold it.
- AC-3: `tests/test_key_free.py::test_key_free`
- AC-4: When nothing changed, calc shall still add.
- AC-4: `tests/test_pass.py::test_already`
- AC-5: When numbers are multiplied, calc shall return the product.
- AC-5: `tests/test_import.py::test_mul`
- AC-6: When the fixture gives two, calc shall add it.
- AC-6: `tests/test_fixture.py::test_uses_two`
- AC-7: When later, the test shall be skipped.
- AC-7: `tests/test_skip.py::test_skipped`
- AC-8: When run twice, calc shall double.
- AC-8: `tests/test_param.py::test_twice`
- AC-9: When a name is wrong, the case shall be missing.
- AC-9: `tests/test_add.py::test_nowhere`
- AC-10: When setup breaks, the result shall be unknown.
- AC-10: `tests/test_setup.py::test_setup`
- AC-11: When the base cannot show it, the review shall judge it. [no-base: a config value only]
- AC-11: `tests/test_add.py::test_add`
- AC-12: When a product file is named, the measure shall refuse it.
- AC-12: `calc.py::add`
"""


def _repo(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    for rel, text in BASE_FILES.items():
        write(root, rel, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    base = git_out(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "feature")
    for rel, text in CAND_FILES.items():
        write(root, rel, text)
    write(root, "plan.md", PLAN)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "candidate")
    return root, base, git_out(root, "rev-parse", "HEAD")


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    root, base, cand = _repo(tmp_path_factory.mktemp("ac-base"))
    results = {r.key: r for r in ac_base.measure(root, PLAN, base="main", cfg=CFG)}
    return root, base, cand, results


def test_a_body_assertion_at_base_and_a_pass_at_the_candidate_is_accepted(measured):
    *_, results = measured
    assert results["1"].verdict == ac_base.ACCEPTED, results["1"]
    assert results["2"].verdict == ac_base.ACCEPTED, results["2"]  # the declared expect=KeyError


def test_another_body_exception_without_its_declaration_is_unknown(measured):
    *_, results = measured
    assert results["3"].verdict == ac_base.UNKNOWN and "KeyError" in results["3"].reason, results["3"]


def test_a_base_pass_is_flagged(measured):
    *_, results = measured
    assert results["4"].verdict == ac_base.BASE_PASS, results["4"]


@pytest.mark.parametrize("key,why", [("5", "collection"), ("7", "skipped"), ("8", "ambiguous"),
                                     ("9", "missing"), ("10", "error")])
def test_collection_import_skip_ambiguous_missing_and_setup_are_unknown(measured, key, why):
    *_, results = measured
    assert results[key].verdict == ac_base.UNKNOWN and why in results[key].reason, results[key]


def test_changed_support_files_are_carried_into_the_base(measured):
    """The candidate's new conftest fixture rides into the base tree: the test runs there
    and fails in its body instead of erroring in setup."""
    *_, results = measured
    assert results["6"].verdict == ac_base.ACCEPTED, results["6"]


def test_no_base_is_listed_and_a_product_file_is_refused(measured):
    *_, results = measured
    assert results["11"] == ac_base.Result("11", ac_base.NO_BASE_V, "a config value only")
    assert results["12"].verdict == ac_base.REFUSED and "calc.py" in results["12"].reason
    assert {r.key for r in ac_base.holds(list(results.values()))} >= {"3", "4", "5", "12"}


def test_dirty_bytes_are_never_measured(measured, tmp_path):
    """A working-tree edit that would make the base pass changes nothing: the copy comes
    from the candidate commit, and the cached result is keyed on the commits and bytes."""
    root, _base, _cand, results = measured
    (root / "tests/test_add.py").write_text("def test_add():\n    assert True\n")
    try:
        again = {r.key: r for r in ac_base.measure(root, PLAN, base="main", cfg=CFG)}
    finally:
        git(root, "checkout", "--", "tests/test_add.py")
    assert again["1"] == results["1"]
    assert not git_out(root, "worktree", "list").count("\n"), "the measure leaves no worktree behind"


def test_a_symlink_in_the_copy_is_refused(tmp_path):
    root, _base, _cand = _repo(tmp_path)
    os.symlink("test_add.py", root / "tests/test_link.py")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "link")
    plan = "## Acceptance criteria\n\n- AC-1: `tests/test_add.py::test_add`\n"
    [result] = ac_base.measure(root, plan, base="main", cfg=CFG)
    assert result.verdict == ac_base.REFUSED and "test_link.py" in result.reason, result


SEALED_ROWS = ("- AC-1: When two numbers are added, calc shall return their sum. expect=KeyError\n"
               "- AC-1: `tests/test_add.py::test_add`\n")


def test_all_three_proof_formats_resolve_alike():
    from attest_evidence import criteria_block, criteria_seal

    listed = "## Acceptance criteria\n\n" + SEALED_ROWS
    table = ("## Acceptance criteria\n\n| ID | Criterion | Test |\n|---|---|---|\n"
             "| AC-1 | When two numbers are added, calc shall return their sum. expect=KeyError "
             "| `tests/test_add.py::test_add` |\n")
    seal = criteria_seal(SEALED_ROWS.splitlines())
    sealed = (f"# Plan\n\n## Acceptance criteria\n\n<!-- form:criteria v1 seal={seal} -->\n"
              f"{SEALED_ROWS}<!-- /form:criteria -->\n")
    assert criteria_block(sealed)[1] == []  # the marks keep the sealed form valid
    want = [("1", ("tests/test_add.py::test_add",), "KeyError")]
    for text in (listed, table, sealed):
        got = [(c.key, tuple(r.strip("`") for r in c.refs), c.expect) for c in ac_base.criteria(text)]
        assert got == want, text


def test_plan_admission_accepts_a_test_that_does_not_exist_yet_and_reads_declarations_only():
    plan = ("## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: `tests/test_new.py::test_later`\n"
            "- AC-2: When x, y shall z. [no-base: ]\n- AC-2: `tests/test_new.py::test_other`\n"
            "- AC-3: When x, y shall z.\n- AC-3: `src/app.py::run`\n")
    found = ac_base.admission_findings("plan.md", plan)
    assert not any("AC-1" in f for f in found), found
    assert any("AC-2" in f and "reason" in f for f in found), found
    assert any("AC-3" in f and "test roots" in f for f in found), found


@pytest.mark.parametrize("message,type_,kind", [
    ("assert 1 == 2", "", "AssertionError"), ("AssertionError: msg", "", "AssertionError"),
    ("KeyError: 'k'", "", "KeyError"), ("expected 1 to be 2", "AssertionError", "AssertionError"),
    ("expected 1 to be 2", "", None)])
def test_the_failure_kind_reads_the_type_then_the_message(message, type_, kind):
    assert ac_base.failure_kind(message, type_) == kind


def test_the_cli_shadow_reports_and_armed_blocks(tmp_path):
    plan = "## Acceptance criteria\n\n- AC-1: When x, y shall z. [no-base: ]\n- AC-1: `tests/test_a.py::test_a`\n"
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q")
    write(root, "plan.md", plan)
    git(root, "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "plan")
    script = str(TEMPLATE_SCRIPTS / "ac_base.py")
    shadow = subprocess.run([sys.executable, script, "admit", "plan.md", str(root)], capture_output=True, text=True)
    armed = subprocess.run([sys.executable, script, "admit", "plan.md", str(root), "--armed"],
                           capture_output=True, text=True)
    assert shadow.returncode == 0 and "note (shadow)" in shadow.stderr, shadow.stderr
    assert armed.returncode == 1 and "FAILED" in armed.stderr, armed.stderr


# --- code review r1 ---------------------------------------------------------------------

def test_r1_a_symlinked_folder_above_a_copied_file_is_refused_and_nothing_is_written_outside(tmp_path):
    """Finding 1: the base has `tests/data` as a symlink out of the tree; the candidate
    makes it a folder of test files. The copy may not follow the link."""
    outside = tmp_path / "outside"
    outside.mkdir()
    root, _base, _cand = _repo(tmp_path)
    git(root, "checkout", "-q", "main")
    os.symlink(str(outside), root / "tests/data")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "data link")
    git(root, "checkout", "-q", "feature")
    git(root, "rebase", "-q", "main")
    git(root, "rm", "-q", "tests/data")
    write(root, "tests/data/test_x.py", "def test_x():\n    assert True\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "data folder")
    plan = "## Acceptance criteria\n\n- AC-1: `tests/test_add.py::test_add`\n"
    [result] = ac_base.measure(root, plan, base="main", cfg=CFG)
    assert result.verdict == ac_base.REFUSED and "tests/data/test_x.py" in result.reason, result
    assert list(outside.iterdir()) == []


def test_r1_measurement_revalidates_declarations_and_a_failed_measure_is_unknown(tmp_path, monkeypatch):
    """Finding 5: an empty `[no-base: ]` and a proof that names no test hold at measurement.
    Finding 2: a measure that cannot run is `unknown` for every criterion, never an exception."""
    root, _base, _cand = _repo(tmp_path)
    plan = ("## Acceptance criteria\n\n- AC-1: When x, y shall z. [no-base: ]\n- AC-1: `tests/test_add.py::test_add`\n"
            "- AC-2: When x, y shall z.\n- AC-2: the reviewer looks at it\n"
            "- AC-3: When x, y shall z.\n- AC-3: `tests/test_add.py::test_add`\n")
    got = {r.key: r for r in ac_base.measure(root, plan, base="main", cfg=CFG, keys={"1", "2"})}
    assert got["1"].verdict == ac_base.REFUSED and "names no reason" in got["1"].reason, got
    assert got["2"].verdict == ac_base.UNKNOWN and "no proof" in got["2"].reason, got
    assert set(got) == {"1", "2"} and all(r in ac_base.holds(list(got.values())) for r in got.values())

    def broken(*_a, **_k):
        raise FileNotFoundError("no temporary folder")
    monkeypatch.setattr(ac_base.tempfile, "mkdtemp", broken)
    [r3] = ac_base.measure(root, plan, base="main", cfg=CFG, keys={"3"})
    assert r3.verdict == ac_base.UNKNOWN and "measurement failed" in r3.reason, r3


def test_r1_the_plan_is_read_at_the_candidate_commit(tmp_path):
    """Finding 5: the exemption is the reviewed revision's — a working-tree edit to the plan
    adds none."""
    root, _base, _cand = _repo(tmp_path)
    (root / "plan.md").write_text(PLAN.replace("When two numbers are added, calc shall return their sum.",
                                               "When added. [no-base: edited later]"))
    [r1] = ac_base.measure(root, "", base="main", cfg=CFG, rel="plan.md", keys={"1"})
    assert r1.verdict == ac_base.ACCEPTED, r1
    git(root, "checkout", "--", "plan.md")


def test_r3_the_measure_cli_reads_the_declarations_of_the_pinned_candidate(tmp_path):
    """Code review r3, finding 6: an uncommitted `[no-base]` in the plan exempts nothing —
    the CLI measures the committed criterion (here: no test stack runs it, so it holds)."""
    root, _base, _cand = _repo(tmp_path)
    (root / "plan.md").write_text("## Acceptance criteria\n\n"
                                  "- AC-1: When added, calc shall sum. [no-base: edited later]\n"
                                  "- AC-1: `tests/test_add.py::test_add`\n")
    r = subprocess.run([sys.executable, str(TEMPLATE_SCRIPTS / "ac_base.py"), "measure", "plan.md", str(root),
                        "--base", "main", "--armed"], capture_output=True, text=True)
    [ac1] = [ln for ln in r.stdout.splitlines() if ln.startswith("ac-base: AC-1:")]
    assert r.returncode == 1 and "FAILED: AC-1:" in r.stderr and "no-base" not in ac1, r.stdout + r.stderr


def _maintainer(*args, root):
    return subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "tools/plan_quality.py"),
                           *args, "--root", str(root)], capture_output=True, text=True)


def test_r1_the_maintainer_ac_base_fails_when_it_finds_no_criterion_and_reads_the_enforcement_table(tmp_path):
    """Finding 4: zero criteria is a failure, and the maintainer plans' table heading is read."""
    root, _base, _cand = _repo(tmp_path)
    (root / "docs").mkdir()
    write(root, "docs/none.md", "# Plan\n\nNo criteria here.\n")
    write(root, "docs/table.md", "# Plan\n\n## Acceptance and independent enforcement\n\n| AC | What | Test |\n"
                                 "|---|---|---|\n| AC-1 | When x, y shall z. | `tests/test_nowhere.py` (new) |\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "docs")
    none = _maintainer("ac-base", str(root / "docs/none.md"), "--base", "main", root=root)
    assert none.returncode == 1 and "no criterion found" in none.stdout, none
    table = _maintainer("ac-base", str(root / "docs/table.md"), "--base", "main", root=root)
    assert table.returncode == 1 and "AC-1: unknown" in table.stdout, table


# --- code review r2 -----------------------------------------------------------------------

def test_r2_a_parametrized_reference_is_unknown_never_matched_to_another_case(tmp_path):
    """Finding 2: `[old]` fails at base, only `[new]` passes at the candidate — a proof
    naming `test_w[old]` is unknown, never accepted."""
    root, _base, _cand = _repo(tmp_path)
    write(root, "tests/test_w.py", "import calc\nimport pytest\n\n\n@pytest.mark.parametrize('k', ['old', 'new'])\n"
                                   "def test_w(k):\n    assert calc.add(1, 2) == 3 or k == 'never'\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "param")
    plan = "## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: `tests/test_w.py::test_w[old]`\n"
    [r] = ac_base.measure(root, plan, base="main", cfg=CFG)
    assert r.verdict == ac_base.UNKNOWN and "parametrized" in r.reason, r


def test_r2_nothing_is_cached_and_an_unresolved_comparison_is_unknown(tmp_path):
    """Finding 3: no receipt is kept. Finding 4: a comparison ref that does not resolve is
    unknown; plan admission needs a proof or a reasoned exemption."""
    root, _base, _cand = _repo(tmp_path)
    plan = "## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: `tests/test_add.py::test_add`\n"
    assert ac_base.measure(root, plan, base="main", cfg=CFG)[0].verdict == ac_base.ACCEPTED
    common = Path(git_out(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    assert not (common / "process-ac-base").exists()
    [r] = ac_base.measure(root, plan, base="no-such-ref", cfg=CFG)
    assert r.verdict == ac_base.UNKNOWN, r
    bare = "## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: the reviewer checks it\n"
    assert any("names no test reference" in f for f in ac_base.admission_findings("p.md", bare))


def test_r3v_a_strike_in_spec_md_leaves_the_live_plan_criterion_measured():
    """Verify r3, new finding b: plan and spec are read apart and merged by id — a struck
    AC-1 row in spec.md strikes only its own row; the plan's live AC-1 stays."""
    plan = "## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: `tests/test_a.py::test_a`\n"
    spec = ("## Acceptance criteria\n\n- AC-1: struck — moved to the plan\n"
            "- AC-2: When q, r shall s.\n- AC-2: `tests/test_b.py::test_b`\n")
    found = {c.key: c for c in ac_base.criteria((plan, spec))}
    assert set(found) == {"1", "2"} and found["1"].refs == ("`tests/test_a.py::test_a`",), found


def test_r3v2_a_live_id_in_plan_and_spec_measures_both_proofs(tmp_path):
    """Verify r3 (b): the plan's AC-1 proof is accepted, the spec's AC-1 proof already
    passes at the base — both are measured, and the criterion is flagged."""
    root, _base, _cand = _repo(tmp_path)
    plan = "## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: `tests/test_add.py::test_add`\n"
    spec = "## Acceptance criteria\n\n- AC-1: When x, y shall z.\n- AC-1: `tests/test_pass.py::test_already`\n"
    [plan_only] = ac_base.measure(root, plan, base="main", cfg=CFG)
    [both] = ac_base.measure(root, (plan, spec), base="main", cfg=CFG)
    assert plan_only.verdict == ac_base.ACCEPTED, plan_only
    assert both.verdict == ac_base.BASE_PASS and both.key == "1", both
