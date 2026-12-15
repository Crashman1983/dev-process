"""Structural rebuild AC-8: every protection-map row's anchor exists.

`tools/map_anchors.py` checks anchors only: each row's named test is defined, each named
file exists (a `:line` inside it), and no row is without a location. Adequacy is the
reviews' and the refute's job."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLAN = REPO / "docs/analysis/2026-12-15-structural-rebuild.md"


def _tool():
    spec = importlib.util.spec_from_file_location("map_anchors", REPO / "tools/map_anchors.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_a.py").write_text("def test_kept():\n    pass\n")
    rules = tmp_path / "template/docs/process/rules"
    rules.mkdir(parents=True)
    (rules / "r.md").write_text("one\ntwo\n")
    cmd = tmp_path / "template/{% if harnesses.claude %}.claude{% endif %}/commands"
    cmd.mkdir(parents=True)
    (cmd / "review.md.jinja").write_text("x\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def _plan(*where: str) -> str:
    rows = "\n".join(f"| `x.py:{i}` | \"old\" | a failure | {w} |" for i, w in enumerate(where, 1))
    return ("# Plan\n\n## Protection map\n\n| Old `file:line` | Opening words | Protected failure | Where it lives now |\n"
            f"|---|---|---|---|\n{rows}\n\n## Acceptance\n\n| `gone.md` | x | y | `nope.py::test_gone` |\n")


def test_the_release_plan_s_protection_map_anchors_all_exist():
    assert _tool().problems(PLAN.read_text(encoding="utf-8")) == []


def test_resolving_anchors_pass(tmp_path):
    root = _repo(tmp_path)
    text = _plan("`rules/r.md`; `test_a.py::test_kept`",
                 "`tests/test_a.py`, `::test_kept`",
                 "`cc/review.md:1` and `::test_kept` (any test file)",
                 "`rules/r.md:2`")
    assert _tool().problems(text, root) == []


def test_a_missing_test_file_or_line_is_named_and_only_inside_the_map(tmp_path):
    root = _repo(tmp_path)
    text = _plan("`test_a.py::test_gone`", "`rules/gone.md`", "`rules/r.md:9`", "`test_b.py::test_kept`", "")
    assert _tool().problems(text, root) == [
        "line 7: test_a.py::test_gone is not defined",
        "line 8: rules/gone.md does not exist",
        "line 9: rules/r.md:9 lies past the end of the file",
        "line 10: test_b.py does not exist",
        "line 11: no location",
    ]


def test_it_checks_anchors_not_adequacy(tmp_path):
    """Prose without a named anchor passes: whether a location protects is for review."""
    root = _repo(tmp_path)
    assert _tool().problems(_plan("the next sentence of the same paragraph"), root) == []
