"""refute_line: the plan's REFUTE line counted from the refuter's report (#124 AC-3)."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

PLAN = ".process-work/plans/2026-10-19-widget.md"
REPORT = """# Refute

Long prose about each attack.

- SCENARIO 1 OWNER: HELD — one parser
- SCENARIO 2 FAIL-OPEN: CONFIRMED MAJOR NEW — a timeout reads as green
- **SCENARIO 3 EDGE CASES: CONFIRMED MINOR NEW** — CRLF
- SCENARIO 4 EVIDENCE: CONFIRMED BLOCKER PRE-EXISTING — no test goes red

```
SCENARIO 9 QUOTED: CONFIRMED BLOCKER NEW — an example, not a scenario
```

PATTERN: every finding reads a failed call as an empty answer — `_git` owns it
"""


def _setup(render, tmp_path, plan="# Plan\n\ntier: 3\nissue: #77\n") -> Path:
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    (out / PLAN).parent.mkdir(parents=True, exist_ok=True)
    (out / PLAN).write_text(plan, encoding="utf-8")
    (out / "report.md").write_text(REPORT, encoding="utf-8")
    return out


def _tool(out: Path, *args: str, report: str = "report.md") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(out / "scripts/process/refute_line.py"), report,
                           "--plan", PLAN, *args], cwd=out, capture_output=True, text=True)


def test_counts_the_report_and_appends_the_line(render, tmp_path):
    out = _setup(render, tmp_path)
    r = _tool(out, "--summary", "MAJOR and MINOR fixed with tests; the BLOCKER is #80")
    assert r.returncode == 0, r.stdout + r.stderr
    line = ("REFUTE work=2026-10-19-widget round=1: 4 scenarios, 3 findings (1 blocker, 1 major, "
            "1 minor; 1 pre-existing) — MAJOR and MINOR fixed with tests; the BLOCKER is #80")
    assert (out / PLAN).read_text(encoding="utf-8") == f"# Plan\n\ntier: 3\nissue: #77\n\n{line}\n"


def test_the_line_is_one_the_review_bundle_counts(render, tmp_path):
    out = _setup(render, tmp_path)
    assert _tool(out, "--work", "77", "--summary", "all fixed").returncode == 0
    sys.path.insert(0, str(out / "scripts/process"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("bundle_rl", out / "scripts/process/make_review_bundle.py")
    bundle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bundle)
    assert bundle._unrefuted(out, {out / PLAN: (out / PLAN).read_text(encoding="utf-8")}) == []


def test_the_next_round_follows_the_last_and_a_taken_round_is_refused(render, tmp_path):
    out = _setup(render, tmp_path)
    assert _tool(out, "--summary", "fixed").returncode == 0
    r = _tool(out, "--summary", "the fix round's attack found nothing new")
    assert r.returncode == 0, r.stderr
    assert "REFUTE work=2026-10-19-widget round=2: 4 scenarios" in r.stdout
    r = _tool(out, "--round", "2", "--summary", "again")
    assert r.returncode == 1 and "round 2 is already recorded" in r.stderr


def test_a_report_without_findings_says_zero(render, tmp_path):
    out = _setup(render, tmp_path)
    (out / "report.md").write_text("SCENARIO OWNER: HELD\nPATTERN: no common cause\n", encoding="utf-8")
    r = _tool(out, "--summary", "nothing to fix", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "round=1: 1 scenarios, 0 findings — nothing to fix" in r.stdout
    assert "REFUTE" not in (out / PLAN).read_text(encoding="utf-8")  # dry run


def test_refuses_what_it_cannot_count(render, tmp_path):
    out = _setup(render, tmp_path)
    (out / "report.md").write_text(
        "SCENARIO A: CONFIRMED NEW — no severity\nSCENARIO B: HELD\nSCENARIO b: HELD\n", encoding="utf-8")
    r = _tool(out, "--work", "someone-else", "--summary", "<fixed / DECISION …>")
    assert r.returncode == 1
    for part in ("line 1: not `SCENARIO", "scenario 'b' reported twice", "no `PATTERN: …` line",
                 "work 'someone-else' binds no line to this plan", "does not read as a REFUTE record"):
        assert part in r.stderr, r.stderr
    assert "REFUTE" not in (out / PLAN).read_text(encoding="utf-8")


def test_a_report_of_prose_only_is_refused(render, tmp_path):
    out = _setup(render, tmp_path)
    (out / "report.md").write_text("All held, nothing found.\n", encoding="utf-8")
    r = _tool(out, "--summary", "fixed")
    assert r.returncode == 1 and "no SCENARIO line" in r.stderr


def test_markup_never_drops_a_scenario_out_of_the_count(render, tmp_path):
    # refute v2.75 r2: a numbered, checkbox, heading or quoted line was skipped silently
    out = _setup(render, tmp_path)
    (out / "report.md").write_text(
        "1. SCENARIO A: CONFIRMED BLOCKER NEW — x\n- [x] SCENARIO B: HELD\n### SCENARIO C: HELD\n"
        "> SCENARIO D: CONFIRMED MINOR NEW — y\n\n```\nSCENARIO E: HELD (a fenced template)\n```\n\n"
        "PATTERN: no common cause\n", encoding="utf-8")
    r = _tool(out, "--summary", "fixed", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "4 scenarios, 2 findings (1 blocker, 1 minor)" in r.stdout


def test_refuses_what_the_line_could_not_count_under(render, tmp_path):
    out = _setup(render, tmp_path, plan="# Plan\n\ntier: 3\nissue: acme/app#77\n")
    (out / "report.md").write_text("SCENARIO A: HELD for x; CONFIRMED MAJOR NEW for y\nPATTERN: none\n",
                                   encoding="utf-8")
    r = _tool(out, "--work", "acme/app#77", "--round", "-1", "--summary", "fixed")
    assert r.returncode == 1
    for part in ("line 1: not `SCENARIO", "binds no line to this plan", "rounds count from 1"):
        assert part in r.stderr, r.stderr
    (out / PLAN).write_text("# Plan\n\ntier: 3\n\n```md\nexample\n", encoding="utf-8")
    (out / "report.md").write_text("SCENARIO A: HELD\nPATTERN: none\n", encoding="utf-8")
    r = _tool(out, "--summary", "fixed")
    assert r.returncode == 1 and "open code fence" in r.stderr, r.stderr


# --- structural rebuild T5 (AC-10): the refuter reports, the reviewer rates ---------------
# The refuter writes scenarios without severity; the reviewer rates each CONFIRMED one by its
# unchanged label; `refute_rated.py` renders the rated file (the original stays as it is), and
# the unchanged `refute_line.py` counts that file into the plan's REFUTE line.
UNRATED = """# Refute of the widget

- SCENARIO 1 OWNER: HELD — one parser
- SCENARIO 2 FAIL-OPEN: CONFIRMED — `fetch()` timing out reads as an empty, green answer

PATTERN: a failed call reads as an empty answer — `_git` owns it
"""
REFUTER = ".process-work/reviews/2026-10-19-widget-refute-r1.md"


def _rated(out: Path, *args: str, report: str = REFUTER) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(out / "scripts/process/refute_rated.py"), report, *args],
                          cwd=out, capture_output=True, text=True)


def _refuted(render, tmp_path, report: str = UNRATED) -> Path:
    out = _setup(render, tmp_path)
    (out / REFUTER).parent.mkdir(parents=True, exist_ok=True)
    (out / REFUTER).write_text(report, encoding="utf-8")
    return out


def test_t5_the_unchanged_writer_refuses_the_refuters_unrated_report(render, tmp_path):
    """The refuter names no severity, so its own report counts nothing until a reviewer rates it."""
    out = _refuted(render, tmp_path)
    r = _tool(out, "--summary", "fixed", report=REFUTER)
    assert r.returncode == 1 and "CONFIRMED <BLOCKER|MAJOR|MINOR>" in r.stderr
    assert "REFUTE" not in (out / PLAN).read_text(encoding="utf-8")


def test_t5_one_confirmed_finding_goes_through_the_rated_file_into_the_plan_record(render, tmp_path):
    out = _refuted(render, tmp_path)
    r = _rated(out, "--rate", "2 FAIL-OPEN: MAJOR NEW")
    assert r.returncode == 0, r.stderr
    rated = ".process-work/reviews/2026-10-19-widget-refute-r1.rated.md"
    assert r.stdout.strip() == rated
    text = (out / rated).read_text(encoding="utf-8")
    assert f"refute-rated: from `{REFUTER}` sha256=" in text
    assert "SCENARIO 2 FAIL-OPEN: CONFIRMED MAJOR NEW — `fetch()` timing out reads as an empty" in text
    assert "SCENARIO 1 OWNER: HELD" in text and "PATTERN: a failed call reads as an empty answer" in text
    assert (out / REFUTER).read_text(encoding="utf-8") == UNRATED  # the original is kept as it was
    r = _tool(out, "--summary", "the timeout fixed with a test", report=rated)
    assert r.returncode == 0, r.stderr
    assert ("REFUTE work=2026-10-19-widget round=1: 2 scenarios, 1 findings (1 major) — the timeout fixed "
            "with a test") in (out / PLAN).read_text(encoding="utf-8")


def test_t5_the_rated_file_counts_for_the_review_bundle(render, tmp_path):
    out = _refuted(render, tmp_path)
    assert _rated(out, "--rate", "2 fail-open: BLOCKER PRE-EXISTING").returncode == 0
    r = _tool(out, "--work", "77", "--summary", "issue filed",
              report=".process-work/reviews/2026-10-19-widget-refute-r1.rated.md")
    assert r.returncode == 0, r.stderr
    assert "1 findings (1 blocker; 1 pre-existing)" in (out / PLAN).read_text(encoding="utf-8")


@pytest.mark.parametrize("report,rates,why", [
    (UNRATED, [], "2 FAIL-OPEN is CONFIRMED and has no rating"),
    (UNRATED, ["2 FAIL-OPEN: MAJOR NEW", "7 GHOST: MINOR NEW"], "7 GHOST names no CONFIRMED scenario"),
    (UNRATED, ["2 FAIL-OPEN: MAJOR NEW", "1 OWNER: MINOR NEW"], "1 OWNER names no CONFIRMED scenario"),
    (UNRATED, ["2 FAIL-OPEN: MAJOR NEW", "2 fail-open: MINOR NEW"], "rated twice"),
    (UNRATED, ["2 FAIL-OPEN: SEVERE NEW"], "not `<label>: <BLOCKER|MAJOR|MINOR> <NEW|PRE-EXISTING>`"),
    (UNRATED.replace("CONFIRMED —", "CONFIRMED MAJOR NEW —"), ["2 FAIL-OPEN: MAJOR NEW"],
     "the refuter writes no severity"),
    (UNRATED.replace("PATTERN:", "Pattern-less:"), ["2 FAIL-OPEN: MAJOR NEW"], "no `PATTERN: …` line"),
    ("no scenarios at all\n\nPATTERN: none\n", [], "no SCENARIO line"),
])
def test_t5_the_rated_file_is_refused_where_a_rating_is_missing_or_foreign(render, tmp_path, report, rates, why):
    out = _refuted(render, tmp_path, report)
    r = _rated(out, *(x for rate in rates for x in ("--rate", rate)))
    assert r.returncode == 1 and why in r.stderr, r.stderr
    assert not (out / ".process-work/reviews/2026-10-19-widget-refute-r1.rated.md").exists()


def test_r1_the_cli_rated_file_records_its_range_and_refuses_a_later_gate_change(render, tmp_path):
    """Code review r1, ruling 6 on the form route: a committed report's rated file names the
    range the refuter saw (base, the commit that wrote the report, the gate digest); a gate
    change committed after the report is a revision it never saw — no rated file."""
    from _helpers import commit, git, init_repo

    out = _refuted(render, tmp_path)
    (out / REFUTER).unlink()
    init_repo(out)
    git(out, "checkout", "-q", "-b", "7-widget")
    commit(out, "scripts/process/extra_gate.py", "X = 1\n", "feat: gate")
    commit(out, REFUTER, UNRATED, "refute")
    r = _rated(out, "--rate", "2 FAIL-OPEN: MAJOR NEW", "--base", "main")
    assert r.returncode == 0, r.stderr
    rated = out / ".process-work/reviews/2026-10-19-widget-refute-r1.rated.md"
    assert re.search(r"^refuted: base=\S+ head=\S+ gate_sha256=[0-9a-f]{64}$", rated.read_text(), re.M)
    rated.unlink()
    commit(out, "scripts/process/extra_gate.py", "X = 2\n", "fix: gate")
    r = _rated(out, "--rate", "2 FAIL-OPEN: MAJOR NEW", "--base", "main")
    assert r.returncode == 1 and "never saw" in r.stderr, r.stderr
    assert not rated.exists()


# --- code review round 2 (rulings 3, 4): the form path binds its record like the CLI path --
RATED = ".process-work/reviews/2026-10-19-widget-refute-r1.rated.md"
COUNTS = """
import sys
sys.path.insert(0, "scripts/process")
from attest_evidence import _refute_counts
from check_review import REFUTE_LINE, readable
plan = open(sys.argv[1], encoding="utf-8").read()
lines = [m.group("text") for m in REFUTE_LINE.finditer(readable(plan))]
assert len(lines) == 1, lines
print("counts" if _refute_counts(".", lines[0], "HEAD", "HEAD") else "no credit")
"""


def _counts(out: Path) -> str:
    r = subprocess.run([sys.executable, "-c", COUNTS, PLAN], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _form_route(render, tmp_path) -> Path:
    """A gate change refuted on branch `7-widget`: the report committed, rated with `--base
    main`, counted by `refute_line.py`, both riding a commit — the documented form route."""
    from _helpers import commit, git, init_repo

    out = _refuted(render, tmp_path)
    (out / REFUTER).unlink()
    init_repo(out)
    git(out, "checkout", "-q", "-b", "7-widget")
    commit(out, "scripts/process/extra_gate.py", "X = 1\n", "feat: gate")
    commit(out, REFUTER, UNRATED, "refute")
    r = _rated(out, "--rate", "2 FAIL-OPEN: MAJOR NEW", "--base", "main")
    assert r.returncode == 0, r.stderr
    r = _tool(out, "--summary", "the timeout fixed with a test", report=RATED)
    assert r.returncode == 0, r.stderr
    git(out, "add", "-A")
    git(out, "commit", "-qm", "refute record")
    return out


def test_r2_the_form_route_binds_its_record_to_the_rated_file(render, tmp_path):
    """Ruling 3: `refute_line.py` over a rated file names the report it was rated from, as
    the supervised handoff's line does — so attest checks its freshness."""
    out = _form_route(render, tmp_path)
    assert f"rated from `{REFUTER}`" in (out / PLAN).read_text(encoding="utf-8")
    assert _counts(out) == "counts"


@pytest.mark.parametrize("change", ["content", "mode", "missing-rated-file"])
def test_r2_a_bound_record_gives_no_credit_after_a_gate_change_or_without_its_rated_file(
        render, tmp_path, change):
    """Ruling 3: rate, then change the gate code (its bytes, or only its file mode), or drop
    the rated file — the plan's record no longer counts at attest."""
    from _helpers import git

    out = _form_route(render, tmp_path)
    gate = out / "scripts/process/extra_gate.py"
    if change == "content":
        gate.write_text("X = 2\n")
    elif change == "mode":
        gate.chmod(0o755)
    else:
        (out / RATED).unlink()
    git(out, "add", "-A")
    git(out, "commit", "-qm", change)
    assert _counts(out) == "no credit"


def test_r2_a_rated_file_away_from_its_report_is_refused(render, tmp_path):
    """Ruling 3: attest reads the rated file beside its report; a copy elsewhere is refused."""
    out = _refuted(render, tmp_path)
    assert _rated(out, "--rate", "2 FAIL-OPEN: MAJOR NEW", "-o", "elsewhere.md").returncode == 0
    r = _tool(out, "--summary", "fixed", report="elsewhere.md")
    assert r.returncode == 1 and "beside its report" in r.stderr, r.stderr


def test_r2_the_rated_base_is_a_commit_and_main_moving_on_keeps_the_reviewed_head_valid(render, tmp_path):
    """Ruling 4: `--base main` is stored as its commit; main later taking the same gate change
    leaves the reviewed head's record valid."""
    from _helpers import commit, git, git_out

    out = _form_route(render, tmp_path)
    main = git_out(out, "rev-parse", "main")
    assert f"refuted: base={main} " in (out / RATED).read_text(encoding="utf-8")
    git(out, "checkout", "-q", "main")
    commit(out, "scripts/process/extra_gate.py", "X = 1\n", "main takes the gate change")
    git(out, "checkout", "-q", "7-widget")
    assert _counts(out) == "counts"
