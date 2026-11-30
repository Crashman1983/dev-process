"""#225: a Tier 2+ pass shows its evidence before attest.py writes it —
cross-model or a reasoned single-family, a refute for gate code, one test per
acceptance criterion, a plan reviewer not below the plan session's class, and
the plan's own lines committed before the attested head."""
import argparse
from collections import Counter
import contextlib
import datetime as dt
import importlib
import inspect
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

sys.dont_write_bytecode = True


@pytest.fixture(scope="module")
def ev_mod(render_ro):
    out = render_ro({"project_name": "d"})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        for name in ("attest_evidence", "check_review", "dispatch", "report", "process_git", "required_records"):
            sys.modules.pop(name, None)
        yield importlib.import_module("attest_evidence"), out
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for name in ("attest_evidence", "check_review", "dispatch", "report", "process_git", "required_records"):
            sys.modules.pop(name, None)


RANKS = {"claude-haiku": 0, "claude-sonnet": 1, "claude-opus": 2, "claude-fable": 3}
OK_CODE = dict(work="7", tier=2, verdict="pass", plan_review=False, model="claude-opus-5",
               cross_model_from=3, ranks=RANKS, families=("gpt-",), plan_acs=frozenset({"1"}),
               has_reports=True, claims={"1": ["tests/t.py::test_a"]},
               test_status={("tests/t.py", "test_a"): None}, plan_rel="p.md")
OK_PLAN = dict(work="7-plan", tier=2, verdict="pass", plan_review=True, model="claude-opus-5",
               cross_model_from=3, ranks=RANKS, families=("gpt-",), plan_session="claude-opus-5",
               plan_session_source="plan-line", plan_rel="p.md")

TS = 'it("adds", () => {})\n'
PY_T = "def test_x():\n    assert True\n"
RESOLVE_CASES = [
    ("exact", "tests/c.ts::adds", ["tests/c.ts"], {"tests/c.ts": TS}, [("tests/c.ts", True)], None),
    ("dot-slash", "./tests/c.ts::adds", ["tests/c.ts"], {"tests/c.ts": TS}, [("tests/c.ts", True)], None),
    ("suffix", "c.ts::adds", ["tests/c.ts"], {"tests/c.ts": TS}, [("tests/c.ts", True)], None),
    ("ambiguous-suffix", "tests/c.ts::adds", ["a/tests/c.ts", "b/tests/c.ts"],
     {"a/tests/c.ts": TS, "b/tests/c.ts": TS}, [(None, False)], "several tracked files"),
    ("missing", "tests/gone.ts::adds", ["tests/c.ts"], {"tests/c.ts": TS}, [(None, False)],
     "is no tracked file"),
    ("namesake", "tests/test_w.py::test_a",
     ["tests/test_w.py", "backend/tests/test_w.py"],
     {"tests/test_w.py": "def test_b():\n    assert True\n",
      "backend/tests/test_w.py": "def test_a():\n    assert True\n"},
     [("backend/tests/test_w.py", True)], None),
    ("no-test", "tests/c.ts::nope", ["tests/c.ts"], {"tests/c.ts": TS}, [("tests/c.ts", False)],
     "declares no test 'nope'"),
    ("title", "tests/c.ts::adds (x)", ["tests/c.ts"], {"tests/c.ts": TS}, [("tests/c.ts", True)], None),
    ("params", "tests/test_p.py::test_x[1]", ["tests/test_p.py"], {"tests/test_p.py": PY_T},
     [("tests/test_p.py", True)], None),
    ("no-file", "a::b::c", ["tests/c.ts"], {"tests/c.ts": TS}, [], None),
    ("no-listing", "tests/c.ts::adds", None, {"tests/c.ts": TS}, [(None, False)],
     "git cannot list the files"),
    ("two", "tests/gone.ts::adds, tests/c.ts::adds", ["tests/c.ts"], {"tests/c.ts": TS},
     [(None, False), ("tests/c.ts", True)], None),
]


@pytest.mark.parametrize("name,tests,files,texts,expected,why", RESOLVE_CASES,
                         ids=[c[0] for c in RESOLVE_CASES])
def test_resolve_tests_reads_a_reference_as_the_gate_does(ev_mod, name, tests, files, texts,
                                                          expected, why):
    """#303: one resolver for the gate and red_evidence — exact path, `./`, suffix,
    namesake fallback, and a missing listing all read as `_class_test_problem` reads."""
    ev, out = ev_mod
    rules = ev.review_policy(out, "HEAD")[0]
    got = ev.resolve_tests(tests, files, lambda rel: texts.get(rel), rules)
    assert [(r.path, r.why is None) for r in got] == expected, got
    if why is not None:
        assert why in got[0].why, got[0].why
    if name == "title":
        assert got[0].name == "adds"
    if name == "params":
        assert got[0].name == "test_x"


def test_reference_resolution_has_one_owner(ev_mod):
    """#303: the gate reads references through `resolve_tests`, never a copy; so does
    red_evidence — no second parser or alias rule on the writing side."""
    ev, out = ev_mod
    src = inspect.getsource(ev._class_test_problem)
    assert "resolve_tests(" in src
    assert "_test_file(" not in src and "_suffix_hits(" not in src
    red = (out / "scripts/process/red_evidence.py").read_text(encoding="utf-8")
    assert "resolve_tests(" in red
    # `_is_test_file` is red_evidence's own carry-along helper, not the gate's `_test_file`
    without_helpers = red.replace("_is_test_file(", "")
    for copy in ("claimed_tests(", "_test_file(", "_suffix_hits(", 'removeprefix("./")'):
        assert copy not in without_helpers, copy

# (name, base, changes, expected substring — None: no refusal)
TABLE = [
    ("block is free", OK_CODE, {"verdict": "block", "has_reports": False}, None),
    ("tier 1 is free", OK_CODE, {"tier": 1, "has_reports": False}, None),
    ("complete code pass", OK_CODE, {}, None),
    ("head unreadable", OK_CODE, {"head_ok": False}, "reviewed range"),
    ("policy unreadable", OK_CODE, {"policy_problem": "bad policy"}, "bad policy"),
    ("E1 plan differs", OK_CODE, {"plan_state": "differs"}, "holds more than records appended"),
    ("plan missing", OK_CODE, {"plan_state": "missing"}, "no plan of work 7"),
    ("plans ambiguous", OK_CODE, {"plan_state": "ambiguous"}, "several plans"),
    ("B1 tier 3 without cross-model", OK_CODE, {"tier": 3}, "without 'cross-model'"),
    ("B1 single-family without reason", OK_CODE, {"tier": 3, "single_family": True}, "without a reason"),
    ("B1 single-family with reason", OK_CODE,
     {"tier": 3, "single_family": True, "skips": frozenset({"cross-model"}), "refute": True}, None),
    ("B1 a skip line without the token", OK_CODE, {"tier": 3, "skips": frozenset({"cross-model"})},
     "without 'cross-model'"),
    ("B1 cross-model", OK_CODE, {"tier": 3, "cross_model": True, "refute": True}, None),
    # #282: the required-records table — refute from Tier 3, root cause after a fix streak
    ("R tier 3 unrefuted", OK_CODE, {"tier": 3, "cross_model": True}, "has no REFUTE line"),
    ("R tier 3 skipped refute", OK_CODE, {"tier": 3, "cross_model": True, "skips": frozenset({"refute"})},
     None),
    ("R fix streak 3 without root cause", OK_CODE, {"fix_streak": 3}, "has no ROOT-CAUSE line"),
    ("R fix streak 2 owes nothing", OK_CODE, {"fix_streak": 2}, None),
    ("R fix streak 3 with root cause", OK_CODE, {"fix_streak": 3, "root_cause": True}, None),
    ("R fix streak 3 skipped", OK_CODE, {"fix_streak": 3, "skips": frozenset({"root-cause"})}, None),
    ("R fix streak unknown", OK_CODE, {"fix_streak": None}, "fix commits"),
    ("R fix streak unknown, root cause there", OK_CODE, {"fix_streak": None, "root_cause": True}, None),
    ("R a project's extra row", OK_CODE,
     {"records": ({"kind": "refute", "when": {"tier_from": 2}},)}, "has no REFUTE line"),
    # v2.77: per blocked code round the branch adds, a class test; from the second, a REPLAN
    ("R one blocked round, class test there", OK_CODE, {"blocked_rounds": 1}, None),
    ("R one blocked round owes no REPLAN", OK_CODE, {"blocked_rounds": 1, "replan_open": (1,)}, None),
    ("R blocked round without class test", OK_CODE,
     {"blocked_rounds": 1, "class_test_open": ("1 (no ROOT-CAUSE line)",)}, "round(s) 1 (no ROOT-CAUSE line)"),
    ("R class test skipped", OK_CODE,
     {"blocked_rounds": 1, "class_test_open": ("1 (x)",), "skips": frozenset({"class-test"})}, None),
    ("R follow-up block without REPLAN", OK_CODE, {"blocked_rounds": 3, "replan_open": (3,)},
     "blocked round(s) 3 without a REPLAN"),
    ("R REPLAN skipped", OK_CODE, {"blocked_rounds": 3, "replan_open": (3,), "skips": frozenset({"replan"})},
     None),
    ("R blocked rounds unknown", OK_CODE, {"blocked_rounds": None}, "blocked code rounds"),
    ("R blocked rounds unknown, both skipped", OK_CODE,
     {"blocked_rounds": None, "skips": frozenset({"replan", "class-test"})}, None),
    ("R a project's row on blocked rounds, unknown", OK_CODE,
     {"records": ({"kind": "refute", "when": {"blocked_rounds": 1}},), "blocked_rounds": None}, "unknown"),
    ("B1 floor 2 reaches tier 2", OK_CODE, {"cross_model_from": 2}, "without 'cross-model'"),
    ("B2 diff unknown", OK_CODE, {"gate_code": None}, "could not list"),
    ("B2 gate code unrefuted", OK_CODE, {"gate_code": True}, "has no REFUTE line"),
    ("B2 refuted at head", OK_CODE, {"gate_code": True, "refute": True}, None),
    ("B2 skipped refute", OK_CODE, {"gate_code": True, "skips": frozenset({"refute"})}, None),
    ("A report refute, cross-model, tier 2", OK_CODE,
     {"gate_code": True, "report_refute": True, "cross_model": True}, None),
    ("A report refute without cross-model", OK_CODE, {"gate_code": True, "report_refute": True},
     "has no REFUTE line"),
    ("A report refute at tier 3", OK_CODE,
     {"tier": 3, "gate_code": True, "report_refute": True, "cross_model": True}, "has no REFUTE line"),
    ("C no report", OK_CODE, {"has_reports": False}, "without its review report"),
    ("C skipped trace", OK_CODE, {"has_reports": False, "skips": frozenset({"ac-trace"})}, None),
    ("C plan names no AC", OK_CODE, {"plan_acs": frozenset()}, "names no acceptance criterion"),
    ("C criterion without line", OK_CODE, {"plan_acs": frozenset({"1", "2"})}, "AC-2 has no line"),
    ("C unproven", OK_CODE, {"claims": {"1": ["unproven"]}}, "AC-1 is unproven"),
    ("C unproven after a test", OK_CODE, {"claims": {"1": ["tests/t.py::test_a (unproven: x)"]}},
     "AC-1 is unproven"),
    ("C no path::test", OK_CODE, {"claims": {"1": ["covered by the suite"]}}, "names no"),
    ("C test off at head", OK_CODE, {"test_status": {("tests/t.py", "test_a"): "is marked skip"}},
     "is marked skip"),
    ("complete plan pass", OK_PLAN, {}, None),
    ("D1 unknown reviewer", OK_PLAN, {"model": "claude"}, "unknown model"),
    ("D1 no session source", OK_PLAN, {"plan_session": None}, "no `planned` report"),
    ("D1 unknown session", OK_PLAN, {"plan_session": "same"}, "is unknown"),
    ("D1 smaller reviewer", OK_PLAN, {"model": "claude-sonnet-5"}, "smaller class"),
    ("D1 lowest class reviews no plan", OK_PLAN, {"model": "claude-haiku-5", "plan_session": "claude-haiku-5"},
     "lowest class"),
    ("D1 unmeasured report", OK_PLAN, {"plan_session": None, "plan_session_source": "unmeasured-report"},
     "measured no model"),
    ("D1 larger reviewer", OK_PLAN, {"model": "claude-fable-5-1"}, None),
    ("D1 top class over an unmeasured report", OK_PLAN,
     {"model": "claude-fable-5-1", "plan_session": None, "plan_session_source": "unmeasured-report"}, None),
    ("D1 other family reviews", OK_PLAN, {"model": "gpt-6.1-sol"}, None),
    ("D1 claude reviews another family's plan", OK_PLAN, {"plan_session": "gpt-6.1-sol"}, None),
    ("D1 other family needs no session", OK_PLAN, {"model": "gpt-6.1-sol", "plan_session": None}, None),
    ("C a test named unproven is a test", OK_CODE,
     {"claims": {"1": ["tests/t.py::test_ac_unproven_blocks"]},
      "test_status": {("tests/t.py", "test_ac_unproven_blocks"): None}}, None),
    ("C a heading plus its test line", OK_CODE,
     {"claims": {"1": ["the widget answers 42", "tests/t.py::test_a"]}}, None),
    ("C ids are text", OK_CODE, {"plan_acs": frozenset({"B1"}), "claims": {"B1": ["tests/t.py::test_a"]}}, None),
    ("D1 skipped", OK_PLAN, {"model": "claude-haiku-5", "skips": frozenset({"plan-review"})}, None),
    ("D2 gate-code plan single model", OK_PLAN, {"plan_gate_code": True}, "without 'cross-model'"),
    ("D2 gate-code plan cross-model", OK_PLAN, {"plan_gate_code": True, "cross_model": True}, None),
    ("D2 gate-code plan reasoned", OK_PLAN,
     {"plan_gate_code": True, "single_family": True, "skips": frozenset({"cross-model"})}, None),
    ("E1 on a plan review", OK_PLAN, {"plan_state": "differs"}, "holds more than records appended"),
]


@pytest.mark.parametrize("name,base,changes,expected", TABLE, ids=[row[0] for row in TABLE])
def test_decide_table(ev_mod, name, base, changes, expected):
    mod, _out = ev_mod
    got = mod.decide(mod.Evidence(**{**base, **changes}))
    if expected is None:
        assert got == [], got
    else:
        assert any(expected in g for g in got), got


def test_every_model_of_the_policy_has_a_class_and_the_defaults_match(ev_mod):
    mod, out = ev_mod
    policy = json.loads((out / "docs/process/model-policy.json").read_text())
    rules = policy["review_evidence"]
    assert {k: rules[k] for k in mod.DEFAULTS} == mod.DEFAULTS

    def cells(row):
        for cell in (row or {}).values():
            yield cell["model"] if isinstance(cell, dict) else cell
    models = {*cells(policy["default"]), *(m for row in policy["tiers"].values() for m in cells(row)),
              *(m for row in policy["classes"].values() for m in cells(row))}
    assert models and all(mod.model_class(m, rules["ranks"], rules["families"]) for m in models), models


def test_gate_code_in_plan_prose_and_criterion_ids(ev_mod):
    mod, _out = ev_mod
    names = mod.plan_names_gate_code
    assert not names("The guard is scripts/process/check_review.py:690; run `uv run scripts/process/gate_runner.py`.")
    assert names("Change ./scripts/process/attest.py.") and names("Edit the Makefile target.")
    assert names("C:\\repo\\.githooks\\pre-push") and not names("src/app/main.py")
    assert [mod.ac_key(m) for m in mod.AC_ID.finditer("AC-1, AC2. AC-B1 AC-2.1. ACCESS")] == ["1", "2", "B1", "2.1"]
    # prose names no criterion (plan review #225 N1): a German compound, a placeholder
    assert not list(mod.AC_ID.finditer("eine AC-Zeile je AC, AC-<id>, AC-N"))
    assert [mod.ac_key(m) for m in mod.AC_ID.finditer("AC 1: x; AC 2026 ok")] == ["1", "2026"]
    assert mod.held_open("DoD-deviation: open AC-3, AC-4 of #12 — next release") == {"3", "4"}


def test_claimed_tests_reads_lists_classes_and_titles(ev_mod):
    mod, _out = ev_mod
    assert mod.claimed_tests("`tests/a.py::test_x` und `::test_y`, tests/b.py::TestK::test_z[1]") == [
        ("tests/a.py", "test_x"), ("tests/a.py", "test_y"), ("tests/b.py", "TestK::test_z")]
    assert mod.claimed_tests("web/a.spec.ts::shows the banner (both states)") == [
        ("web/a.spec.ts", "shows the banner")]


def test_the_pytest_name_has_one_public_owner(ev_mod):
    """#306: a parameter value may hold brackets (`test_x[a[b]]`); the whole suffix goes,
    not the part after its last `[`. Other runners keep their names."""
    mod, _out = ev_mod
    for raw in ("test_x[a[b]]", "test_x[]]", "test_x[]", "test_x[\\xfc]",
                "test_x[a[b], c]", "test_x[a[b,c]]"):
        assert mod.attest_name("tests/test_x.py", raw) == "test_x", raw
    assert mod.attest_name("tests/test_x.py", "TestK::test_z[a[b]]") == "TestK::test_z"
    assert mod.attest_name("web/a.test.ts", "adds[weird]") == "adds[weird]"
    assert mod.claimed_tests("tests/test_x.py::test_x[a[b]]") == [("tests/test_x.py", "test_x")]


PY_CASES = [
    ("plain", "def test_a():\n    assert 1\n", "test_a", None),
    ("helper", "def helper():\n    pass\n", "helper", "no test function"),
    ("missing", "def test_b():\n    pass\n", "test_a", "has no test"),
    ("decorated skip", "import pytest\n@pytest.mark.skip\ndef test_a():\n    pass\n", "test_a", "marked to skip"),
    ("alias", "import pytest\noff = pytest.mark.skip(reason='x')\n@off\ndef test_a():\n    pass\n",
     "test_a", "marked to skip"),
    ("imported mark", "from pytest import mark as m\n@m.xfail\ndef test_a():\n    pass\n", "test_a", "marked to skip"),
    ("annotated pytestmark", "import pytest\npytestmark: list = [pytest.mark.skip]\ndef test_a():\n    pass\n",
     "test_a", "module pytestmark"),
    ("importorskip", "import pytest\nnp = pytest.importorskip('np')\ndef test_a():\n    pass\n",
     "test_a", "module level"),
    ("module skip", "import pytest\npytest.skip('x', allow_module_level=True)\ndef test_a():\n    pass\n",
     "test_a", "module level"),
    ("docstring says skip", '"""We skip nothing here."""\ndef test_a():\n    pass\n', "test_a", None),
    ("body skip", "import pytest\ndef test_a():\n    pytest.skip('x')\n", "test_a", "skips in its body"),
    ("last def wins", "import pytest\ndef test_a():\n    pass\n@pytest.mark.skip\ndef test_a():\n    pass\n",
     "test_a", "marked to skip"),
    ("custom mark is fine", "import pytest\n@pytest.mark.slow\ndef test_a():\n    pass\n", "test_a", None),
    ("class method", "class TestK:\n    def test_a(self):\n        pass\n", "TestK::test_a", None),
    ("skipped class", "import pytest\n@pytest.mark.skip\nclass TestK:\n    def test_a(self):\n        pass\n",
     "TestK::test_a", "marked to skip"),
    ("class pytestmark", "import pytest\nclass TestK:\n    pytestmark = pytest.mark.xfail\n"
     "    def test_a(self):\n        pass\n", "TestK::test_a", "pytestmark that skips"),
    # refute #225 round 1: data is no mark, a call named skip on data is no skip
    ("data says --skip", "import pytest\n@pytest.mark.parametrize('f', ['--skip', '--run'])\n"
     "def test_a(f):\n    pass\n", "test_a", None),
    ("cases named skip", "import pytest\nCASES = [('skip', 1)]\n@pytest.mark.parametrize('n,v', CASES)\n"
     "def test_a(n, v):\n    R().skip(3)\n", "test_a", None),
    ("skipTest", "import unittest\nclass TestK(unittest.TestCase):\n    def test_a(self):\n"
     "        self.skipTest('later')\n", "TestK::test_a", "skips in its body"),
    ("raise SkipTest", "from unittest import SkipTest\ndef test_a():\n    raise SkipTest('x')\n",
     "test_a", "skips in its body"),
    ("unittest.skip", "import unittest\nclass TestK(unittest.TestCase):\n    @unittest.skip('x')\n"
     "    def test_a(self):\n        pass\n", "TestK::test_a", "marked to skip"),
    ("rebound after def", "import pytest\ndef test_a():\n    pass\ntest_a = pytest.mark.skip(reason='x')(test_a)\n",
     "test_a", "rebound after its definition"),
    ("uncollected class", "class Widget:\n    def test_a(self):\n        pass\n", "Widget::test_a",
     "no class pytest collects"),
    ("TestCase of any name", "import unittest\nclass Widget(unittest.TestCase):\n    def test_a(self):\n"
     "        pass\n", "Widget::test_a", None),
    ("__test__ = False", "__test__ = False\ndef test_a():\n    pass\n", "test_a", "__test__ = False"),
    # refute #225 round 2: a setup that skips, every case skipped, an inherited test
    ("autouse fixture skips", "import pytest\n@pytest.fixture(autouse=True)\ndef _off():\n    pytest.skip('x')\n"
     "def test_a():\n    pass\n", "test_a", "autouse fixture skips"),
    ("setUp skips", "import unittest\nclass TestK(unittest.TestCase):\n    def setUp(self):\n"
     "        self.skipTest('x')\n    def test_a(self):\n        pass\n", "TestK::test_a", "setup"),
    ("every case skipped", "import pytest\n@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.skip)])\n"
     "def test_a(x):\n    pass\n", "test_a", "every parametrized case"),
    ("one case skipped", "import pytest\n@pytest.mark.parametrize('x', [1, pytest.param(2, marks=pytest.mark.skip)])\n"
     "def test_a(x):\n    pass\n", "test_a", None),
    ("inherited test", "class BackendTests:\n    def test_insert(self):\n        pass\n"
     "class TestSqlite(BackendTests):\n    pass\n", "TestSqlite::test_insert", None),
    ("non-autouse fixture may skip", "import pytest\n@pytest.fixture\ndef db():\n    pytest.skip('x')\n"
     "def test_a():\n    pass\n", "test_a", None),
]


@pytest.mark.parametrize("name,text,test,expected", PY_CASES, ids=[c[0] for c in PY_CASES])
def test_python_tests_are_read_as_pytest_collects_them(ev_mod, name, text, test, expected):
    mod, _out = ev_mod
    got = mod._python_status(text, "tests/test_t.py", test, mod.DEFAULTS)
    assert (got is None) if expected is None else (got and expected in got), got


OTHER_CASES = [
    ("helper module", "scripts/process/attest_evidence.py", "def test_status():\n    pass\n", "test_status",
     "no test module"),
    ("markdown", "docs/process/refute.md", "refute", "refute", "no test file"),
    ("readme in tests", "tests/README.md", "Run it with make check.", "make check", "no test file"),
    ("ts", "web/a.spec.ts", 'it("shows the banner", () => {})\n', "shows the banner", None),
    ("ts skip", "web/a.spec.ts", 'it.skip("shows the banner", () => {})\n', "shows the banner", "skip"),
    ("ts comment", "web/a.spec.ts", '// shows the banner\n', "shows the banner", "declares no test"),
    ("ts substring", "web/w.test.ts", 'it("answers 42", () => {})\n', "answers 4", "declares no test"),
    ("rust src", "src/lib.rs", "#[test]\n#[ignore]\nfn parses_x() {}\n", "parses_x", "no test file"),
    ("rust ignored", "tests/parse.rs", "#[test]\n#[ignore]\nfn parses_x() {}\n", "parses_x", "skip"),
    ("xcode target", "ios/KenniTests/ChatTests.swift", "func testSend() {\n  XCTAssert(true)\n}\n",
     "testSend", None),
    ("xcode ui sources", "KenniAppUITests/Sources/AppSnapshotTests.swift", "func testShot() {}\n",
     "testShot", None),
    ("xctskip in body", "KenniTests/ATests.swift", "func testA() throws {\n  throw XCTSkip(\"x\")\n}\n",
     "testA", "skip"),
    ("go t.Skip in body", "pkg/x_test.go", 'func TestX(t *testing.T) {\n\tt.Skip("later")\n}\n', "TestX", "skip"),
    ("the next test's skip", "pkg/x_test.go", 'func TestX(t *testing.T) {}\nfunc TestY(t *testing.T) {\n'
     '\tt.Skip("y")\n}\n', "TestX", None),
    # refute #225 round 3
    ("XCTSkipUnless", "KenniTests/PerfTests.swift", 'func testA() throws {\n  try XCTSkipUnless(false, "perf")\n}\n',
     "testA", "skip"),
    ("swift setUp skips", "KenniTests/MTests.swift",
     'override func setUpWithError() throws { throw XCTSkip("phone") }\nfunc testSend() { XCTFail() }\n',
     "testSend", "a setup"),
    ("a comment does not end the body", "pkg/x_test.go",
     'func TestX(t *testing.T) {\n\t// it is flaky on CI\n\tt.Skip("flaky")\n}\n', "TestX", "skip"),
    ("swift helper", "ios/AppTests/Support/Fixture.swift", "func makeWidget() -> Widget { Widget() }\n",
     "makeWidget", "declares no test"),
    ("ts helper", "web/tests/helpers.ts", "export function renderWidget(): void {}\n", "renderWidget",
     "declares no test"),
    ("a todo above is another test", "web/a.test.ts", "it.todo('logs later')\nit('answers 42', () => {})\n",
     "answers 42", None),
    ("kotlin @Test", "app/src/test/kotlin/WidgetTest.kt", "@Test\nfun answers() {}\n", "answers", None),
    ("rust #[test]", "tests/parse.rs", "#[test]\nfn parses_x() {}\n", "parses_x", None),
    # v2.79 D1 (#328): a `.each` title declares the names its template covers whole
    ("each %s", "web/a.test.ts", 'it.each([["ann"], ["bob"]])("logs in as %s", (u) => {})\n',
     "logs in as ann", None),
    ("each %d", "web/a.test.ts", 'test.each([[1, 2, 3]])("adds %d and %d", (a, b, c) => {})\n',
     "adds 1 and 2", None),
    ("each %#", "web/a.test.ts", 'it.each([[1]])("case %#", (n) => {})\n', "case 0", None),
    ("each %%", "web/a.test.ts", 'it.each([[50]])("%d%% done", (n) => {})\n', "50% done", None),
    ("each $name", "web/a.test.ts", 'it.each([{ user: "ann" }])("logs in as $user", ({ user }) => {})\n',
     "logs in as ann", None),
    ("each ${…}", "web/a.test.ts", "it.each([[2]])(`doubles ${n} to %d`, (x) => {})\n", "doubles 1 to 2", None),
    ("each tagged template", "web/a.test.ts",
     "test.each`\n  a    | b    | expected\n  ${1} | ${1} | ${2}\n`('returns $expected when $a is added to $b', "
     "({ a, b, expected }) => {})\n", "returns 2 when 1 is added to 1", None),
    ("each %d is a number", "web/a.test.ts", 'it.each([[1]])("count %d", (n) => {})\n', "count x",
     "declares no test"),
    ("describe.each is no test", "web/a.test.ts",
     'describe.each([["a"]])("suite %s", (s) => {\n  it("runs", () => {})\n})\n', "suite a", "declares no test"),
    ("a multi-line table cell", "web/a.test.ts",
     'it.each([\n  ["should log in"],\n  ["should log out"],\n])("flow %s", (t) => {})\n', "should log in",
     "declares no test"),
    ("title after ])(", "web/a.test.ts", 'it.each([\n  [1, 2],\n  [2, 4],\n])("doubles %i to %i", (a, b) => {})\n',
     "doubles 1 to 2", None),
    ("title on the next line", "web/a.test.ts",
     'it.each([\n  [1, 2],\n])(\n  "doubles %i to %i",\n  (a, b) => {},\n)\n', "doubles 1 to 2", None),
    ("it.skip.each", "web/a.test.ts", 'it.skip.each([[1]])("case %d", (n) => {})\n', "case 1", "skip"),
    ("a one-line table cell", "web/a.test.ts", 'it.each([["login works"]])("%s flow", (t) => {})\n',
     "login works", "declares no test"),
    ("test.skipIf(c)", "web/a.test.ts", 'test.skipIf(process.env.CI)("runs locally", () => {})\n',
     "runs locally", None),
    ("it.runIf(c)", "web/a.test.ts", 'it.runIf(isMac())("opens the dock", () => {})\n', "opens the dock", None),
    ("a template matching a substring", "web/a.test.ts", 'it.each([[2]])("adds %d", (n) => {})\n',
     "it adds 2 twice", "declares no test"),
    # v2.104 P1.8: JS/TS skip scan reads `_code_only(..., keep_interpolations=True)` so string
    # literals containing `.skip`/`.todo` (like test titles or table cells) are not false-positived
    # as skipped, while regex/U+2028/interpolations stay fail-closed (non-JS languages stay raw).
    ("a call in a string", "web/a.test.ts", "const rows = [[\"it('ghost')\"]]\nit.each(rows)(\"row %s\", (r) => {})\n",
     "ghost", None),
    ("a skip word in a title", "web/a.test.ts", 'it("handles .skip flags", () => {})\n', "handles .skip flags",
     None),
    ("a skip word in a cell", "web/a.test.ts", 'it.each([["state.todo"]])("reads %s", (k) => {})\n',
     "reads state.todo", None),
    # #300: vitest's own file name
    ("vitest file", "web/a.vitest.ts", 'it("shows the banner", () => {})\n', "shows the banner", None),
    # v2.79 fix round 1: the title literal directly follows the keyword chain, in call or space form
    ("rspec it do", "spec/login_spec.rb", 'it "logs in" do\n  expect(1).to eq 1\nend\n', "logs in", None),
    ("rails test do", "test/models/user_test.rb", 'test "saves the name" do\n  assert true\nend\n',
     "saves the name", None),
    ("exunit test do", "test/login_test.exs", 'test "logs in", %{conn: conn} do\n  assert conn\nend\n',
     "logs in", None),
    ("a call after the test call", "web/a.test.ts", 'it("waits", () => {}).timeout(1000)\n', "waits", None),
    ("it.only", "web/a.test.ts", 'it.only("focuses", () => {})\n', "focuses", None),
    ("test.concurrent", "web/a.test.ts", "test.concurrent('runs alongside', async () => {})\n",
     "runs alongside", None),
    ("an .each title stops at the next declaration", "web/a.test.ts",
     'it.each(rows)\nit("runs", () => {\n  f()("row %s")\n})\n', "row a", "declares no test"),
    ("test.if(c)", "web/a.test.ts", 'test.if(isLinux())("reads /proc", () => {})\n', "reads /proc", None),
    ("a split call", "web/a.test.ts", 'it(\n  "should log in with a long title",\n  () => {},\n)\n',
     "should log in with a long title", None),
    ("a split skipped call", "web/a.test.ts", 'it.skip(\n  "should log in",\n  () => {},\n)\n',
     "should log in", "skip"),
    ("a literal after a non-call line", "web/a.test.ts", 'const rows = [\n  "should log in",\n]\n',
     "should log in", "declares no test"),
    ("kotlin backtick @Test", "app/src/test/kotlin/LoginTest.kt", "@Test\nfun `should log in`() {}\n",
     "should log in", None),
    ("kotlin backtick @Test one line", "app/src/test/kotlin/LoginTest.kt", "@Test fun `should log in`() {}\n",
     "should log in", None),
    ("kotlin backtick test name", "app/src/test/kotlin/LoginTest.kt", "fun `test logs in`() {}\n",
     "test logs in", None),
    ("an .each call paren on the next line", "src/a.test.ts",
     'it.each(cases)\n("adds %d", (n) => {})\n', "adds 1", None),
    ("a space before the call paren", "src/a.test.ts", 'it ("logs in", () => {})\n', "logs in", None),
    ("kotlin backtick helper below a one-line test", "app/src/test/kotlin/LoginTest.kt",
     "@Test fun `test a`() = check()\nprivate fun `builds a user`() = User()\n", "builds a user",
     "declares no test"),
    ("kotlin @Test, a comment, then the backtick fun", "app/src/test/kotlin/LoginTest.kt",
     "@Test\n// why\n\nfun `logs in`() {}\n", "logs in", None),
    ("kotlin backtick helper below a test", "app/src/test/kotlin/LoginTest.kt",
     "@Test\nfun `test a`() = check()\nprivate fun `builds a user`() = User()\n", "builds a user",
     "declares no test"),
    ("kotlin backtick helper", "app/src/test/kotlin/LoginTest.kt", "fun `builds a user`() = User()\n",
     "builds a user", "declares no test"),
    ("each %$", "web/a.test.ts", 'it.each([[1]])("case %$", (n) => {})\n', "case 1", None),
    ("a regex with quotes in a table", "web/a.test.ts", 'it.each([[/["\']/]])("reads quote", (r) => {})\n',
     "reads quote", None),
    # the skip search reads raw lines: no masking pass to fool
    ("a backtick regex before this.skip()", "web/a.test.ts",
     'it("strips ticks", function () {\n  const s = x.replace(/`/g, "");\n  this.skip();\n})\n',
     "strips ticks", "skip"),
    ("U+2028 above it.skip.each", "web/a.test.ts",
     'const s = "a b";\nit.skip.each([[1]])("case %d", (n) => {})\n', "case 1", "skip"),
    ("a should cell does not cut the .each body", "web/a.test.ts",
     'it.each([\n  ["should add", 1],\n])("adds %s", function (t, n) {\n  this.skip();\n})\n',
     "adds should add", "skip"),
    # #338: a test inside a skipped describe/context is skipped; the block is its call's extent
    ("inside describe.skip", "web/a.test.ts", 'describe.skip("x", () => {\n  it("works", () => {})\n})\n',
     "works", "skipped describe"),
    ("inside describe.skip, one line", "web/a.test.ts", 'describe.skip("x", () => { it("works", () => {}) })\n',
     "works", "skip"),
    ("deep inside describe.skip", "web/a.test.ts",
     'describe.skip("outer", () => {\n  beforeEach(() => {})\n  describe("inner", () => {\n'
     '    it("works", () => {})\n  })\n})\n', "works", "skipped describe"),
    ("a skipped suite nested in an active one", "web/a.test.ts",
     'describe("outer", () => {\n  describe.skip("inner", () => {\n    it("works", () => {})\n  })\n'
     '  it("other", () => {})\n})\n', "works", "skipped describe"),
    ("after a nested skipped suite closed", "web/a.test.ts",
     'describe("outer", () => {\n  describe.skip("inner", () => {\n    it("works", () => {})\n  })\n'
     '  it("other", () => {})\n})\n', "other", None),
    ("the outer skip wins", "web/a.test.ts",
     'xdescribe("outer", () => {\n  describe("inner", () => {\n    it("works", () => {})\n  })\n})\n',
     "works", "skipped describe"),
    ("describe.skip.each", "web/a.test.ts",
     'describe.skip.each([[1], [2]])("suite %d", (n) => {\n  it("works", () => {})\n})\n', "works",
     "skipped describe"),
    ("describe.skip.each tagged", "web/a.test.ts",
     'describe.skip.each`\n  a\n  ${1}\n`("suite $a", ({ a }) => {\n  it("works", () => {})\n})\n', "works",
     "skipped describe"),
    ("context.skip", "test/a.spec.js", 'context.skip("x", function () {\n  it("works", function () {})\n})\n',
     "works", "skipped describe"),
    ("xcontext", "test/a.spec.js", 'xcontext("x", function () {\n  it("works", function () {})\n})\n',
     "works", "skipped describe"),
    ("describe.todo", "web/a.test.ts", 'describe.todo("x", () => {\n  it("works", () => {})\n})\n',
     "works", "skipped describe"),
    ("an active describe", "web/a.test.ts", 'describe("x", () => {\n  it("works", () => {})\n})\n', "works", None),
    ("describe.skipIf(c)", "web/a.test.ts", 'describe.skipIf(isCI)("x", () => {\n  it("works", () => {})\n})\n',
     "works", None),
    ("a skipped suite closed before the test", "web/a.test.ts",
     'describe.skip("old", () => {\n  it("legacy", () => {})\n})\n\nit("works", () => {})\n', "works", None),
    ("braces in strings and comments inside a skipped suite", "web/a.test.ts",
     'describe.skip("x {", () => {\n  // a } here )\n  const s = "}})";\n  const q = \'}\';\n'
     '  const t = `}${"{"}`;\n  /* ) } */\n  it("works", () => {})\n})\n', "works", "skipped describe"),
    ("open braces in strings and comments do not hold a suite open", "web/a.test.ts",
     'describe.skip("x", () => {\n  const s = "{{(";\n  // {\n  /* ( */\n  const t = `{${"("}`;\n'
     '  const r = /[{(]/;\n})\nit("works", () => {})\n', "works", None),
    ("an unclosed skipped suite reads as skipped", "web/a.test.ts",
     'describe.skip("x", () => {\n  it("works", () => {})\n', "works", "skipped describe"),
    ("a test before an unclosed skipped suite stays", "web/a.test.ts",
     'it("works", () => {})\ndescribe.skip("x", () => {\n', "works", None),
    ("describe.skip in a string or comment opens nothing", "web/a.test.ts",
     'const s = "describe.skip(\'x\', () => {";\n// xdescribe("y", () => {\nit("works", () => {})\n', "works", None),
]


@pytest.mark.parametrize("name,file,text,test,expected", OTHER_CASES, ids=[c[0] for c in OTHER_CASES])
def test_a_named_test_must_be_one_the_runner_runs(ev_mod, name, file, text, test, expected):
    mod, _out = ev_mod
    rules = mod.DEFAULTS
    got = (mod._python_status(text, file, test, rules) if file.endswith(".py")
           else mod._other_status(text, file, test, rules))
    assert (got is None) if expected is None else (got and expected in got), got


def test_the_project_declares_its_test_files(ev_mod):
    mod, _out = ev_mod
    rules = {**mod.DEFAULTS, "python_files": ["check_*.py"], "test_files": [*mod.DEFAULTS["test_files"], "src/*.rs"]}
    assert mod._python_status("def test_a():\n    pass\n", "tests/check_x.py", "test_a", rules) is None
    assert mod._other_status("#[test]\nfn parses_x() {}\n", "src/lib.rs", "parses_x", rules) is None


# --- end to end through attest.py ---------------------------------------------------

def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


PLAN = "# Plan\n\nissue: #7\ntier: 2\nplan-session model: claude-opus-5\n\n## Acceptance criteria\n\n- AC-1: When x, the widget shall answer 42.\n"
TEST = "from widget import widget\n\ndef test_widget():\n    assert widget() == 42\n"


@pytest.fixture(scope="module")
def _repo_seed(_rendered_git, tmp_path_factory):
    out = tmp_path_factory.mktemp("attest-repo-seed") / "r"
    shutil.copytree(_rendered_git(False, {"project_name": "d"}, {}), out, symlinks=True)
    _git(out, "checkout", "-q", "-b", "7-widget")
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/plans/2026-10-14-widget.md").write_text(PLAN)
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text(TEST)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    return out


@pytest.fixture
def repo(_repo_seed, tmp_path):
    out = tmp_path / "r"
    shutil.copytree(_repo_seed, out, symlinks=True)
    return out


def _range(out):
    return _git(out, "merge-base", "main", "HEAD"), _git(out, "rev-parse", "HEAD")


def _report(out, body="- AC-1: `tests/test_widget.py::test_widget`\n"):
    rep = out / ".process-work/reviews/widget.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("# Review\n\nreview: widget\n\n" + body)
    return ".process-work/reviews/widget.md"


def _attest(out, *extra, tier="2", independence="bundle,non-implementing", plan_review=False,
            work="widget", model="claude-opus-5"):
    base, head = _range(out)
    cmd = [sys.executable, str(out / "scripts/process/attest.py"), "--work", work, "--tier", tier,
           "--model", model, "--independence", independence, "--verdict", "pass",
           "--base", base, "--head", head, *(["--plan-review"] if plan_review else []), *extra, "."]
    return subprocess.run(cmd, cwd=out, capture_output=True, text=True)


def test_a_complete_pass_is_written(repo):
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stderr
    assert "REVIEW work=widget" in r.stdout


def test_a_pass_without_its_report_is_refused_and_nothing_written(repo):
    r = _attest(repo)
    assert r.returncode == 1 and "without its review report" in r.stderr, r.stderr
    assert not any("REVIEW work=widget" in f.read_text()
                   for f in (repo / ".process-work/journal").rglob("*.md"))


def test_a_test_only_in_the_worktree_proves_nothing(repo):
    (repo / "tests/test_late.py").write_text("def test_late():\n    pass\n")
    r = _attest(repo, "--with", _report(repo, "- AC-1: tests/test_late.py::test_late\n"))
    assert r.returncode == 1 and "does not exist at head" in r.stderr, r.stderr


@pytest.mark.parametrize("staged", [False, True])
def test_e1_a_line_inside_the_plan_after_the_head_is_refused(repo, staged):
    """kenni #2407: the attestation's own plan edit left the pass not covering the head."""
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN.replace("## Acceptance", "DECISION 2026-10-14 me: keep 42\n\n## Acceptance"))
    if staged:
        _git(repo, "add", str(plan))
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "holds more than records appended" in r.stderr, r.stderr


def test_e1_records_appended_after_the_plan_ride_and_count(repo):
    """The gate's `records_only`: an appended REFUTE rides the attestation and is the refute."""
    (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: gate")
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nREFUTE work=widget round=1: survives: one constant, no reader\n")
    r = _attest(repo, "--with", _report(repo), "--with", ".process-work/plans/2026-10-14-widget.md",
                "--commit")
    assert r.returncode == 0, r.stderr


def test_an_appended_refute_not_riding_the_attestation_does_not_count(repo):
    """Plan review #225 N3: without `--with` the plan, the line would never be committed."""
    (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: gate")
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nREFUTE work=widget round=1: survives: one constant, no reader\n")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr


def test_another_plans_refute_lends_nothing(repo):
    """Plan review #225 N2: a second plan of the issue neither lends nor takes a refute."""
    (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    (repo / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    (repo / ".process-work/plans/archive/2026-01-01-older.md").write_text(
        "# Plan\n\nissue: #7\n\nREFUTE work=7 round=1: survives: older work\n"
        "skipped refute work=7: older work\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: gate")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr


def test_a_criterion_held_open_by_a_dod_deviation_needs_no_test(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "- AC-2: When y, the widget shall log.\n\n"
                    "DoD-deviation: open AC-2 — logging lands with #8\n")
    _git(repo, "commit", "-qam", "docs: hold AC-2")
    assert _attest(repo, "--with", _report(repo)).returncode == 0


def test_lines_bind_by_any_id_of_the_work(repo):
    """The plan declares issue #7; its REFUTE line names the slug; the pass names the issue."""
    (repo / "Makefile").write_text("all:\n\ttrue\n")
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nREFUTE work=widget round=1: survives: one target\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "build: target")
    r = _attest(repo, "--with", _report(repo), work="7")
    assert r.returncode == 0, r.stderr


def test_an_archived_plan_still_answers_a_late_lens(repo):
    plan = ".process-work/plans/2026-10-14-widget.md"
    (repo / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    _git(repo, "mv", plan, ".process-work/plans/archive/2026-10-14-widget.md")
    _git(repo, "commit", "-q", "-m", "docs: archive")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0, r.stderr


def test_a_criterion_quoted_in_backticks_is_an_example(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nA report line reads `AC-9: <path>::<test>`.\n")
    _git(repo, "commit", "-qam", "docs: example")
    assert _attest(repo, "--with", _report(repo)).returncode == 0


def test_a_criterion_the_plan_names_anywhere_needs_its_line(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\n## Tasks\n\n1. Deliver AC-2.1 with test_widget.\n")
    _git(repo, "commit", "-qam", "docs: task")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "AC-2.1 has no line" in r.stderr, r.stderr


def test_a_plan_review_by_a_smaller_class_is_refused(repo):
    r = _attest(repo, model="claude-sonnet-5", plan_review=True)
    assert r.returncode == 1 and "smaller class" in r.stderr and "(plan-line)" in r.stderr, r.stderr
    assert _attest(repo, model="claude-opus-5-5", plan_review=True).returncode == 0
    r = _attest(repo, model="opus", plan_review=True)
    assert r.returncode == 1 and "unknown model" in r.stderr, r.stderr


def test_b2_gate_code_needs_a_refute_line_at_head(repo):
    (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: gate")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nREFUTE work=widget round=1: survives: one gate constant\n")
    _git(repo, "commit", "-qam", "docs: refute")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0, r.stderr


def test_b2_a_skip_naming_another_repository_does_not_count(repo):
    (repo / "Makefile").write_text("all:\n\ttrue\n")
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nskipped refute work=other/repo#7: product target only\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "build: target")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr
    # even the plan's own `issue: owner/repo#7` id: a repository-qualified skip binds nothing here
    plan.write_text(PLAN.replace("issue: #7", "issue: o/r#7") + "\nskipped refute work=o/r#7: product target\n")
    _git(repo, "commit", "-qam", "docs: qualified skip")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr
    plan.write_text(PLAN + "\nskipped refute work=widget: product target only, no gate reads it\n")
    _git(repo, "commit", "-qam", "docs: skip")
    assert _attest(repo, "--with", _report(repo)).returncode == 0


def test_b1_the_branch_cannot_lower_the_threshold_for_its_own_pass(repo):
    (repo / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"cross_model_from_tier": 4}}))
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN.replace("tier: 2", "tier: 3")
                    + "\nREFUTE work=widget round=1: survives: policy edit only\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: policy")
    r = _attest(repo, "--with", _report(repo), tier="3",
                independence="bundle,non-implementing")
    assert r.returncode == 1 and "without 'cross-model'" in r.stderr, r.stderr


def test_an_owner_exception_names_the_evidence_it_overrides(repo):
    r = _attest(repo, "--exception", "hotfix without a report")
    assert r.returncode == 0, r.stderr
    shard = next((repo / ".process-work/journal").rglob("*.md")).read_text()
    assert "REVIEW-EXCEPTION" in shard and "without its review report" in shard


def test_d1_the_planned_report_names_the_plan_session(repo):
    """The plan session's own `planned` report outranks the plan's self-declared line."""
    subprocess.run([sys.executable, "scripts/process/report.py", "planned", "--issue", "7",
                    "--model", "claude-fable-5-1"], cwd=repo, capture_output=True, text=True, check=True)
    r = _attest(repo, plan_review=True)
    assert r.returncode == 1 and "smaller class" in r.stderr and "(report)" in r.stderr, r.stderr


def test_a_backticked_criterion_still_counts(repo):
    """Refute #225: only a quoted report line is an example, not every backticked id."""
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "- `AC-2`: When y, the widget shall log.\n")
    _git(repo, "commit", "-qam", "docs: AC-2")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "AC-2 has no line" in r.stderr, r.stderr


def test_a_spec_kit_plan_takes_its_criteria_from_spec_md(repo):
    spec = repo / "specs/007-widget"
    spec.mkdir(parents=True)
    (spec / "plan.md").write_text("# Plan\n\nissue: #9\ntier: 2\n\nDelivers AC-1.\n")
    (spec / "spec.md").write_text("# Spec\n\n- AC-1: answers 42\n- AC-3: logs the answer\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "spec")
    r = _attest(repo, "--with", _report(repo), work="007-widget")
    assert r.returncode == 1 and "AC-3 has no line" in r.stderr, r.stderr


def test_an_unmeasured_planned_report_does_not_hand_the_class_to_the_plan_line(repo):
    """#230: the plan's own line is the session's word about itself — once a `planned`
    report exists, an unmeasured one cannot be replaced by it; the waiver is named."""
    env = {k: v for k, v in __import__("os").environ.items() if k != "PROCESS_MODEL"}
    subprocess.run([sys.executable, "scripts/process/report.py", "planned", "--issue", "7"],
                   cwd=repo, capture_output=True, text=True, check=True, env=env)
    r = _attest(repo, model="claude-opus-5", plan_review=True)
    assert r.returncode == 1 and "measured no model" in r.stderr, r.stderr
    assert "skipped plan-review work=" in r.stderr and "-plan" in r.stderr, r.stderr


def test_without_a_planned_report_the_plan_line_still_counts(repo):
    """#230 AC-2: slug works without a report keep v2.71's plan line."""
    r = _attest(repo, model="claude-sonnet-5", plan_review=True)
    assert r.returncode == 1 and "(plan-line)" in r.stderr, r.stderr
    assert _attest(repo, model="claude-opus-5", plan_review=True).returncode == 0


def test_the_lowest_class_reviews_no_plan_not_even_its_own(repo):
    """#228: haiku reviewing a haiku plan passed — the lowest class reviews no plan."""
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN.replace("claude-opus-5", "claude-haiku-5-5"))
    _git(repo, "commit", "-qam", "plan by haiku")
    r = _attest(repo, model="claude-haiku-5-5", plan_review=True)
    assert r.returncode == 1 and "lowest class" in r.stderr, r.stderr
    assert _attest(repo, model="claude-sonnet-5", plan_review=True).returncode == 0


def test_a_base_older_than_the_evidence_rules_does_not_lower_the_floor(repo):
    """#229: the base's policy predates `review_evidence`; the checkout's own stricter
    floor applies — it can only tighten, while a base that has the key still decides."""
    _git(repo, "checkout", "-q", "main")
    pol = repo / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data.pop("review_evidence")
    pol.write_text(json.dumps(data))
    _git(repo, "commit", "-qam", "an older policy")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "merge", "-q", "--no-edit", "main")
    (repo / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"cross_model_from_tier": 2}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: stricter local floor")
    r = _attest(repo, "--with", _report(repo), independence="bundle,non-implementing")
    assert r.returncode == 1 and "without 'cross-model'" in r.stderr, r.stderr
    # ... and a looser one never lowers the template's (refute v2.75 r2)
    (repo / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"cross_model_from_tier": 4}}))
    _git(repo, "commit", "-qam", "chore: a looser local floor")
    r = _attest(repo, "--with", _report(repo), tier="3", independence="bundle,non-implementing")
    assert r.returncode == 1 and "without 'cross-model'" in r.stderr, r.stderr


def test_two_plans_of_one_issue_narrow_to_the_attested_slug(repo):
    (repo / ".process-work/plans/2026-10-14-gizmo.md").write_text("# Gizmo\n\nissue: #7\ntier: 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "second plan of #7")
    assert _attest(repo, "--with", _report(repo)).returncode == 0
    # by issue: the branch's slug picks the plan (`attest.round_ids`) ...
    assert _attest(repo, "--with", _report(repo), work="7").returncode == 0
    # ... and a branch naming neither leaves it open — named, not guessed
    _git(repo, "checkout", "-q", "-b", "7-other")
    r = _attest(repo, "--with", _report(repo), work="7")
    assert r.returncode == 1 and "several plans of work 7" in r.stderr, r.stderr


# --- code review #225: rules no test turned red -------------------------------------

def _gate_change(repo):
    (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: gate")


def test_a_placeholder_reason_is_no_skip(repo):
    _gate_change(repo)
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nskipped refute work=widget: <reason>\n")
    _git(repo, "commit", "-qam", "docs: placeholder")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr


def test_codex_review_is_the_older_spelling_of_cross_model(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN.replace("tier: 2", "tier: 3") + "\nREFUTE work=widget round=1: survives: none\n"
                    "skipped codex-review work=widget: no second family on this host\n")
    _git(repo, "commit", "-qam", "docs: reason")
    r = _attest(repo, "--with", _report(repo), tier="3", independence="bundle,non-implementing,single-family")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("layer, says", [("{not json", "not valid JSON"),
                                         ('{"review_evidence": {"cross_model_from_tier": "2"}}', "integer 0-4"),
                                         ('{"review_evidence": {"ranks": ["claude"]}}', "ranks must map"),
                                         ('{"review_evidence": {"test_files": "*"}}', "test_files must be"),
                                         # #282 refute: `[]` would lift every duty; a malformed row is no pass
                                         ('{"review_evidence": {"required_records": []}}',
                                          "cannot replace the template's"),
                                         ('{"review_evidence": {"required_records_extra": '
                                          '[{"kind": "nope", "when": {"tier_from": 1}}]}}', "kind must be one of")])
def test_an_unreadable_policy_at_the_base_refuses(repo, layer, says):
    _git(repo, "checkout", "-q", "main")
    (repo / "docs/process/model-policy.local.json").write_text(layer)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: policy")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "rebase", "-q", "main")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and says in r.stderr, r.stderr


def test_an_owner_decision_row_of_the_project_is_met_by_the_owners_line(repo):
    """Refute of #282: attest never saw an owner's DECISION, so a project row owing one
    refused every attest whatever the plan said."""
    _git(repo, "checkout", "-q", "main")
    (repo / "docs/process/model-policy.local.json").write_text(json.dumps({"review_evidence": {
        "required_records_extra": [{"kind": "owner-decision", "when": {"tier_from": 2}}]}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: policy")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "rebase", "-q", "main")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "no owner's word" in r.stderr, r.stderr
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text() + "\n- DECISION 2026-10-21 owner: ship the widget as planned\n")
    _git(repo, "commit", "-qam", "docs: owner decides")
    r = _attest(repo, "--with", _report(repo))
    assert "no owner's word" not in r.stderr, r.stderr


def test_a_plan_review_skip_names_the_plan_work(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nskipped plan-review work=widget: the sonnet session wrote it\n")
    _git(repo, "commit", "-qam", "docs: code-review id")
    assert _attest(repo, model="claude-haiku-5", plan_review=True).returncode == 1
    plan.write_text(PLAN + "\nskipped plan-review work=widget-plan: the sonnet session wrote it\n")
    _git(repo, "commit", "-qam", "docs: plan-review id")
    r = _attest(repo, model="claude-haiku-5", plan_review=True)
    assert r.returncode == 0, r.stderr


def test_only_a_review_report_carries_the_trace(repo):
    notes = repo / ".process-work/notes.md"
    notes.write_text("- AC-1: `tests/test_widget.py::test_widget`\n")
    r = _attest(repo, "--with", ".process-work/notes.md")
    assert r.returncode == 1 and "without its review report" in r.stderr, r.stderr


def test_e1_a_plan_changed_only_in_the_index_is_refused(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN.replace("## Acceptance", "Later prose.\n\n## Acceptance"))
    _git(repo, "add", str(plan))
    plan.write_text(PLAN)  # the worktree is the head again; the index is not
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "holds more than records appended" in r.stderr, r.stderr


def test_a_pass_without_a_range_is_refused(repo):
    r = subprocess.run([sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget",
                        "--tier", "2", "--model", "claude-opus-5", "--independence", "bundle,non-implementing",
                        "--verdict", "pass", "--with", _report(repo), "."], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 1 and "reads its evidence at the reviewed range" in r.stderr, r.stderr


def test_a_parametrized_id_may_hold_commas(ev_mod):
    mod, _out = ev_mod
    assert mod.claimed_tests("tests/a.py::test_x[1, 2], tests/a.py::test_y") == [
        ("tests/a.py", "test_x"), ("tests/a.py", "test_y")]


def test_a_test_title_may_hold_commas_and_semicolons(ev_mod):
    """#237 (Kenni #2607): a vitest title written as a sentence was cut at its comma."""
    mod, _out = ev_mod
    title = "markiert den Lauf als unvollständig und siegelt nicht, wenn eine Aufzeichnung scheitert"
    assert mod.claimed_tests(f"web/run.test.ts::{title}") == [("web/run.test.ts", title)]
    assert mod.claimed_tests("`web/a.test.ts::a; b`, web/b.test.ts::c; ::d") == [
        ("web/a.test.ts", "a; b"), ("web/b.test.ts", "c"), ("web/b.test.ts", "d")]


def test_a_criterion_struck_with_a_reason_needs_no_test(ev_mod):
    """#234 (Kenni #2606): a struck or prose-only criterion still demanded a test."""
    mod, _out = ev_mod
    req = mod.required_criteria
    assert req("AC-1 AC-2\nAC-2: struck — merged into AC-1\n", "") == {"1"}
    assert req("AC-1 AC-3\n- AC-3: dropped: the owner cut it\n", "") == {"1"}
    # no reason, a placeholder reason, a bare strike-through: still required
    assert req("AC-1\nAC-1: struck\n", "") == {"1"}
    assert req("AC-1\nAC-1: struck — <reason>\n", "") == {"1"}
    assert req("~~AC-1~~ dropped\n", "") == {"1"}
    # a plan line cannot quietly drop a criterion its spec still names; the spec can
    assert req("AC-4: struck — not needed\n", "- AC-4: answers\n") == {"4"}
    assert req("", "- AC-5: logs\nAC-5: struck — owner decided on 2026-10-15\n") == set()
    # a hyphen glued to the word is prose, not a strike (plan review)
    assert req("- AC-3: Dropped-connection retry: When the socket drops, retry.\n", "") == {"3"}
    assert req("- AC-4: Struck-through text renders as deleted.\n", "") == {"4"}
    assert req("AC-1 AC-6\nAC-6: dropped - the owner cut it\n", "") == {"1"}
    assert mod.struck_criteria("AC-1 AC-2\nAC-2: struck — merged into AC-1\n", "") == {"2"}
    # a capitalised title is a criterion, `--` separates like `-` (refute)
    assert req("- AC-3: Dropped: When the socket drops, the client shall retry.\n", "") == {"3"}
    assert req("- AC-3: Struck — When text is struck, it renders as deleted.\n", "") == {"3"}
    assert req("AC-1 AC-7\nAC-7: struck -- the owner cut it\n", "") == {"1"}
    assert req("AC-1 AC-8\nAC-8: struck — todo\n", "") == {"1", "8"}


def test_a_struck_criterion_end_to_end(repo):
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "- AC-2: When y, the widget shall log.\n\nAC-2: struck — logging moved to #8\n")
    _git(repo, "commit", "-qam", "docs: strike AC-2")
    # the strike leaves a trace: the code review's report confirms it (plan review)
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "AC-2 is struck" in r.stderr and "`AC-2: struck`" in r.stderr
    confirmed = "- AC-1: `tests/test_widget.py::test_widget`\n- AC-2: struck — seen, logging is #8\n"
    assert _attest(repo, "--with", _report(repo, confirmed)).returncode == 0
    # that pass staged its report; a report rewritten after it is staged unlike the worktree,
    # which the snapshot refuses (I6) — unstage it, as the owner would before a rerun
    _git(repo, "reset", "-q")
    # a confirming line that names a test anyway: the test must stand (refute)
    claimed = confirmed.replace("seen, logging is #8", "`tests/test_widget.py::test_missing`")
    r = _attest(repo, "--with", _report(repo, claimed))
    assert r.returncode == 1 and "AC-2 is struck, yet its report line names a test" in r.stderr
    # a capitalised or glued mark confirms nothing; prose with `::` names no test (code review)
    for line in ("- AC-2: Struck-through text\n", "- AC-2: Struck\n"):
        r = _attest(repo, "--with", _report(repo, confirmed.splitlines(True)[0] + line))
        assert r.returncode == 1 and "the report confirms the strike" in r.stderr, line
    prose = confirmed.replace("seen, logging is #8", "replaced by std::vector use")
    assert _attest(repo, "--with", _report(repo, prose)).returncode == 0


@pytest.mark.parametrize(("rows", "problem"), [
    ([{"kind": "refute", "when": {"tier_from": 3}}], None),
    ({"kind": "refute"}, "list of rows"),
    ([{"kind": "nope", "when": {"tier_from": 3}}], "kind must be one of"),
    ([{"kind": "refute", "when": {}}], "when must name"),
    ([{"kind": "refute", "when": {"tier": 3}}], "when must name"),
    ([{"kind": "refute", "when": {"tier_from": True}}], "when.tier_from must be int"),
    ([{"kind": "owner-decision", "when": {"waived": True}, "skippable": True}], "cannot be skipped"),
    # cross-model review: a refute on `waived` was owed by no reader — refused, not dead
    ([{"kind": "refute", "when": {"waived": True}}], "owner-decision only"),
])
def test_required_records_rows_are_validated(ev_mod, rows, problem):
    """#282: a malformed table is a policy problem, never a silent pass."""
    import required_records
    got = required_records.rows_problem(rows)
    assert (got is None) if problem is None else (problem in got), got


def test_the_owner_decision_cannot_be_skipped(ev_mod):
    import required_records
    rows = [{"kind": "owner-decision", "when": {"waived": True}}]
    owed, _ = required_records.owed(rows, {"waived": True}, set(), {"owner-decision"})
    assert [o.kind for o in owed] == ["owner-decision"]


def test_every_int_fact_is_a_threshold_and_a_bool_stays_equality(ev_mod):
    """v2.77 B1: `blocked_rounds` 3 at a row's 2 is owed — the type comes from FACTS, so a
    new int fact cannot fall back to equality; a bool fact is no number (True >= False)."""
    import required_records
    holds = required_records._holds
    assert required_records.FACTS["blocked_rounds"] is int
    assert {"replan", "class-test"} <= set(required_records.KINDS)
    assert holds({"blocked_rounds": 2}, {"blocked_rounds": 3}) is True
    assert holds({"blocked_rounds": 2}, {"blocked_rounds": 2}) is True
    assert holds({"blocked_rounds": 2}, {"blocked_rounds": 1}) is False
    assert holds({"blocked_rounds": 1}, {"blocked_rounds": None}) is None
    assert holds({"gate_code": False}, {"gate_code": True}) is False
    assert holds({"gate_code": True}, {"gate_code": True}) is True
    assert required_records.rows_problem([{"kind": "replan", "when": {"blocked_rounds": 2}},
                                          {"kind": "class-test", "when": {"blocked_rounds": 1}}]) is None


def test_replan_and_root_cause_grammar(ev_mod):
    """v2.77 B4: `REPLAN work=<id> round=<r>: increment|rebuild — <why>` is a record; a
    ROOT-CAUSE line splits into cause, sites and the tests after them."""
    import check_review as cr
    line = "REPLAN work=v2.77 round=2: rebuild — fix passes over git ranges did not hold"
    m = cr.REPLAN_LINE.search(line)
    assert m and (m.group("work"), m.group("round"), m.group("mode")) == ("v2.77", "2", "rebuild")
    assert cr.REPLAN_LINE.search("- REPLAN work=7 round=3: increment — one owner, one more case")
    for bad in ("REPLAN work=<id> round=2: rebuild — x", "REPLAN work=7 round=2: increment|rebuild — x",
                "REPLAN work=7 round=2: rewrite — x", "REPLAN work=7 round=2: rebuild — <reason>",
                "REPLAN work=7 round=2: rebuild", "    REPLAN work=7 round=2: rebuild — code block"):
        assert not cr.REPLAN_LINE.search(bad), bad
    assert cr._record_line(line)
    assert cr.records_only("# Plan\n\ntier: 2\n", f"# Plan\n\ntier: 2\n\n{line}\n")
    for kind in ("replan", "class-test"):
        m = cr.SKIP_LINE.search(f"skipped {kind} work=7: blocked before v2.77")
        assert m and m.group("kind") == kind
    parts = cr.root_cause_parts
    assert parts("the guard read a stale flag — sites: guard.py:12, sync.py:40 — tests/t.py::test_a") == (
        "the guard read a stale flag", "guard.py:12, sync.py:40", "tests/t.py::test_a")
    assert parts("x — sites: a.ts — web/a.test.ts::adds — and carries") == (
        "x", "a.ts", "web/a.test.ts::adds — and carries")
    assert parts("refuted block — sites: none — the finding misread the guard") == (
        "refuted block", "none", "the finding misread the guard")
    assert parts("add subtracted — test_calc.py::test_add") == ("add subtracted", None, "")
    m = cr.ROOT_CAUSE_LINE.search("ROOT-CAUSE work=7 round=1: cause — sites: a.py — t.py::test_a\n")
    assert m.group("text") == "cause — sites: a.py — t.py::test_a"


def test_another_issues_criterion_is_cited_qualified_and_not_required(ev_mod):
    """#287 (Kenni #2687): a plan citing another issue's criterion made attest ask for it.
    Only the qualified form `#N/AC-<id>` is a citation; prose cannot tell "another issue's
    AC-11" from an own criterion with its origin, so a bare id stays the plan's own."""
    mod, _out = ev_mod
    req, foreign = mod.required_criteria, mod.foreign_criteria
    own = "issue: #7\n\n- AC-1: When x, the widget shall answer 42.\n"
    for line in ("Die Ablehnungsmenge des iOS-Prädikats aus #1918/AC-4.",
                 "dsh läuft nur bis zur #2659/AC-4-Messung.", "As in owner/repo#9/AC-4."):
        assert req(own + line + "\n", "") == {"1"} and foreign(own + line + "\n", "") == {"4"}, line
    # a bare mention keeps the id the plan's own, whatever issue stands beside it (fail closed)
    assert req(own + "dsh runs only up to the AC-4 measurement (#2659).\n", "") == {"1", "4"}
    assert req(own + "#1918/AC-4 and AC-4 here too.\n", "") == {"1", "4"}
    assert foreign(own + "#1918/AC-4 and AC-4 here too.\n", "") == set()  # no note for a required id
    # delta round 5: a bare hyphen compound keeps the id too
    assert req(own + "#2659/AC-4 cited. Die AC-4-Messung bleibt.\n", "") == {"1", "4"}
    # the own issue by its number, in every form check_review reads: any repository, any
    # decoration — the plan's own (fail closed; delta rounds 5–6)
    for decl in ("#7", "me/repo#7", "[#7](https://github.com/me/repo/issues/7)", "<#7>", "**#7**", "#7,"):
        for cite in ("#7/AC-4", "me/repo#7/AC-4", "other/repo#7/AC-4"):
            assert req(f"issue: {decl}\nSee {cite}.\n", "") == {"4"}, (decl, cite)
    # the plan's own issue is no other one; a spec's criterion is the work's own
    assert req(own + "See #7/AC-4.\n", "") == {"1", "4"}
    assert req("issue: #7\nSee #9/AC-2.\n", "- AC-2: When a, b shall c.\n") == {"2"}


def test_a_spec_citing_another_issues_criterion_does_not_make_it_the_works_own(ev_mod):
    """Downstream #2840: plan and spec both cited `#2831/AC-6`; the spec's citation was
    read as a bare id, so attest asked for AC-6 and recommended the very form it ignored."""
    mod, _out = ev_mod
    req, foreign = mod.required_criteria, mod.foreign_criteria
    plan = "issue: #2840\ntier: 2\n\nLandkarte freigegeben (#2831/AC-6)\n\n- AC-1: x\n"
    spec = "# Spec\n(#2831/AC-6 freigegeben)\n- AC-1: When x, y shall z.\n"
    assert req(plan, spec) == {"1"} and foreign(plan, spec) == {"6"}
    # the plan's own issue cited in the spec stays the work's own (fail closed)
    assert req(plan, "# Spec\nSee #2840/AC-6.\n") == {"1", "6"}
    # a bare id in the spec still makes it required
    assert req(plan, spec + "AC-6 matters here too.\n") == {"1", "6"}


def test_attest_names_the_id_it_left_out(repo):
    """#287 AC-3: an id left out as foreign is named, never dropped in silence."""
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\ndsh runs only up to the #2659/AC-11 measurement.\n")
    _git(repo, "commit", "-qam", "docs: cite another issue")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0, r.stderr
    assert "AC-11 not required" in r.stderr and "#<issue>/AC-11" in r.stderr, r.stderr
    # a bare mention stays required, and the refusal names the way out
    plan.write_text(PLAN + "\ndsh runs only up to the AC-11 measurement (#2659).\n")
    _git(repo, "commit", "-qam", "docs: bare mention")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "write it `#<issue>/AC-11`" in r.stderr, r.stderr


# --- v2.77: per blocked code round the branch adds, a class test; per follow-up block, a REPLAN

SHARD = f".process-work/journal/issue-7/{dt.date.today().isoformat()}.md"
OLDER_SHARD = f".process-work/journal/issue-7/{(dt.date.today() - dt.timedelta(days=1)).isoformat()}.md"
PLAN_FILE = ".process-work/plans/2026-10-14-widget.md"
CLASS_TEST = "has no class test for blocked round(s) "
REPLAN = " without a REPLAN line"


def _review(work, round_, verdict="block"):
    return (f"REVIEW work={work} tier=2 reviewer=lens model=claude-opus-5 "
            f"independence=bundle,non-implementing verdict={verdict} round={round_}")


def _append(repo, rel, *lines, commit=None):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    old = p.read_text() if p.is_file() else "# 2026-10-14\n"
    p.write_text(old.rstrip("\n") + "\n\n" + "\n\n".join(lines) + "\n")
    if commit:
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", commit)


def _on_main(repo, rel, *lines):
    """Lines main gained (an earlier work of the issue, or anything); the branch rebases."""
    _git(repo, "checkout", "-q", "main")
    _append(repo, rel, *lines, commit="docs: on main")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "rebase", "-q", "main")


def _pass(repo, *extra, **kw):
    return _attest(repo, "--with", _report(repo), "--dry-run", *extra, **kw)


def test_an_uncommitted_older_shard_is_no_evidence(repo):
    """#308: a record in another day's shard counts only when it is committed — the
    attestation commits today's shard, not every shard the worktree happens to hold."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    cause = _RC + "sites: none — refuted, the finding misread the guard"
    _append(repo, OLDER_SHARD, cause)
    r = _pass(repo)
    assert r.returncode == 1 and OLDER_SHARD in r.stderr, r.stderr
    assert "neither at" in r.stderr and "carried by this attestation" in r.stderr, r.stderr
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: the cause")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


JOURNAL_ORIGIN_CASES = [
    # (name, shard, line, committed, refused) — the refusal follows the work-bound readers:
    # this work's ROOT-CAUSE or a skip of a kind the journal counts (class-test, replan)
    ("today's shard, own skip", SHARD,
     "skipped class-test work=widget: blocked before v2.77", "uncommitted", False),
    ("older shard, own skip, committed", OLDER_SHARD,
     "skipped class-test work=widget: blocked before v2.77", "commit", False),
    ("older shard, own skip, uncommitted", OLDER_SHARD,
     "skipped class-test work=widget: blocked before v2.77", "uncommitted", True),
    ("older shard, foreign skip, uncommitted", OLDER_SHARD,
     "skipped class-test work=unrelated: older work", "uncommitted", False),
    ("older shard, foreign root cause, uncommitted", OLDER_SHARD,
     "ROOT-CAUSE work=unrelated round=1: another work — sites: none — refuted", "uncommitted", False),
    ("older shard, own uncounted skip, uncommitted", OLDER_SHARD,
     "skipped ac-trace work=widget: not a journal kind", "uncommitted", False),
]


@pytest.mark.parametrize("name,shard,line,committed,refused", JOURNAL_ORIGIN_CASES,
                         ids=[c[0] for c in JOURNAL_ORIGIN_CASES])
def test_a_journal_refusal_covers_only_this_works_counted_evidence(repo, name, shard, line,
                                                                  committed, refused):
    """#308 review R1: the guard reads the same set as `_root_caused`/`_skips` — this
    work's ROOT-CAUSE and the skips the journal may count. Foreign work and kinds read
    only from the plan stay invisible, at any origin."""
    _append(repo, shard, line, commit="docs: evidence" if committed == "commit" else None)
    r = _pass(repo)
    if refused:
        assert r.returncode == 1 and shard in r.stderr and "neither at" in r.stderr, r.stderr
    else:
        assert r.returncode == 0, r.stderr


def test_todays_journal_evidence_is_committed_with_the_attestation(repo):
    """#308: the one shard the attestation writes is part of its commit — evidence
    appended there before the pass must land in the repository with the REVIEW line."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, SHARD, _RC + "sites: none — refuted, the finding misread the guard")
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stderr
    assert "ROOT-CAUSE work=widget round=1" in _git(repo, "show", f"HEAD:{SHARD}")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_daily_symlink_does_not_carry_its_target(repo):
    """#308 R3: the snapshot dereferenced today's shard while the commit wrote its link
    path. The one file-set owner now refuses the symlink by name, before any read."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, OLDER_SHARD, _RC + "sites: none — refuted, the finding misread the guard")
    target = repo / OLDER_SHARD
    (repo / SHARD).unlink()
    (repo / SHARD).symlink_to(Path(OLDER_SHARD).name)  # same issue shard directory
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 1, r.stderr
    assert SHARD in r.stderr and "symlink" in r.stderr, r.stderr
    assert not _git(repo, "diff", "--cached", "--name-only")
    assert target.is_file() and not target.is_symlink()
    assert OLDER_SHARD not in _git(repo, "ls-files")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_daily_shard_symlinked_to_a_tracked_file_is_refused(repo):
    """A link to a tracked shard is still a link: the evidence is in that path, not
    behind today's name — refused, never followed."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    tracked = ".process-work/journal/issue-7/2026-01-01.md"
    _append(repo, tracked, "skipped class-test work=widget: an old shard",
            commit="docs: tracked evidence")
    (repo / SHARD).unlink()
    (repo / SHARD).symlink_to(Path(tracked).name)
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 1, r.stderr
    assert SHARD in r.stderr and "symlink" in r.stderr, r.stderr
    assert _git(repo, "show", f"HEAD:{tracked}").strip() != ""


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_symlinked_journal_parent_is_refused(repo, tmp_path):
    """No parent of the path may be a symlink: it could lead outside the shard home."""
    outside = tmp_path / "outside-journal"
    outside.mkdir()
    (outside / f"{dt.date.today().isoformat()}.md").write_text(
        _review("widget", 1) + "\n" + _RC + "sites: none — outside\n")
    (repo / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (repo / ".process-work/journal/issue-7").symlink_to(outside, target_is_directory=True)
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 1, r.stderr
    assert SHARD in r.stderr and "symlink" in r.stderr, r.stderr
    assert not _git(repo, "diff", "--cached", "--name-only")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_symlinked_with_report_is_refused(repo):
    """`--with` carries a record path the commit names; a symlink there is refused, not
    silently replaced by the file it points at."""
    real = _report(repo)
    linked = ".process-work/reviews/widget-linked.md"
    (repo / linked).symlink_to(Path(real).name)
    r = _attest(repo, "--with", linked, "--commit")
    assert r.returncode == 1, r.stderr
    assert linked in r.stderr and "symlink" in r.stderr, r.stderr
    assert not _git(repo, "diff", "--cached", "--name-only")


def test_a_hardlinked_report_is_carried_by_its_own_path(repo):
    """A hardlink is a plain file at its own path; the bytes at that path are committed
    with the attestation, so the evidence and the commit agree."""
    real = _report(repo)
    linked = ".process-work/reviews/widget-linked.md"
    os.link(repo / real, repo / linked)
    r = _attest(repo, "--with", linked, "--commit")
    assert r.returncode == 0, r.stderr
    assert linked in _git(repo, "show", "--name-only", "--format=", "HEAD")


_AFTER_SNAPSHOT = '''\
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import attest
mutations = json.loads(sys.argv[2])
# the seam S1 (#308 fix round 6): the one snapshot; before it existed, the file set
seam = "snapshot" if hasattr(attest, "snapshot") else "attestation_files"
taken = getattr(attest, seam)


def taken_then_mutated(*args, **kwargs):
    out = taken(*args, **kwargs)
    for rel, op, text in mutations:
        p = Path(rel)
        old = p.read_text(encoding="utf-8") if p.is_file() else ""
        new = {"add": old + text,
               "remove": "".join(ln for ln in old.splitlines(True) if text not in ln),
               "replace": text}[op]
        fresh = p.with_name(p.name + ".new")
        fresh.write_text(new, encoding="utf-8")
        os.replace(fresh, p)  # "replace" is a new file at the path, not an edit
    return out


setattr(attest, seam, taken_then_mutated)
sys.argv = ["attest.py", *sys.argv[3:]]
raise SystemExit(attest.main())
'''


def _attest_after_snapshot(repo, tmp_path, mutations, *extra):
    """attest.py with the files changed right after `attestation_files` took the snapshot:
    the TOCTOU window between the check and the commit (R4/R5). A hook cannot show it:
    `commit-tree` runs none."""
    runner = tmp_path / "after_snapshot.py"
    runner.write_text(_AFTER_SNAPSHOT, encoding="utf-8")
    base, head = _range(repo)
    cmd = [sys.executable, str(runner), str(repo / "scripts/process"), json.dumps(mutations),
           "--work", "widget", "--tier", "2", "--model", "claude-opus-5",
           "--independence", "bundle,non-implementing", "--verdict", "pass",
           "--base", base, "--head", head, *extra, "."]
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True)


def test_evidence_removed_after_the_check_is_still_committed(repo, tmp_path):
    """#308 R4: validation read today's shard, then `git add`/`git commit` read the
    worktree again. A line removed after the check made the commit a pass without its
    evidence. Today's shard is the file attest appends to: W2 compares its bytes through
    the descriptor with the snapshot (design §8) — refused, the edit kept, HEAD unmoved;
    never a pass without the evidence. (The name stays: ROOT-CAUSE round=4 names it.)"""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, SHARD, _RC + "sites: none — refuted, the finding misread the guard")
    old = _head(repo)
    r = _attest_after_snapshot(repo, tmp_path, [(SHARD, "remove", "ROOT-CAUSE work=widget")],
                               "--with", _report(repo), "--commit")
    assert r.returncode == 1 and SHARD in r.stderr, r.stdout + r.stderr
    assert _head(repo) == old
    assert _RC not in (repo / SHARD).read_text() and "verdict=pass" not in (repo / SHARD).read_text()


def test_with_shard_changed_after_the_check_is_still_committed(repo, tmp_path):
    """#308 R4, the same window for an older `--with` shard: what the evidence check saw
    is what the attestation commits."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, OLDER_SHARD, _RC + "sites: none — refuted, the finding misread the guard",
            commit="docs: the cause")
    r = _attest_after_snapshot(repo, tmp_path, [(OLDER_SHARD, "remove", "ROOT-CAUSE work=widget")],
                               "--with", _report(repo), "--with", OLDER_SHARD, "--commit")
    assert r.returncode == 0, r.stderr
    assert _RC in _git(repo, "show", f"HEAD:{OLDER_SHARD}")


AC_TRACE_SKIP = "skipped ac-trace work=widget: the widget has no criterion left to trace"


def test_a_plan_record_appended_after_the_snapshot_does_not_count(repo, tmp_path):
    """#308 R5: `_plan` read the plan riding `--with` from the worktree and index again.
    A skip appended after the snapshot authorized a committed pass whose commit held
    neither the skip nor a report. Only the checked bytes count."""
    r = _attest_after_snapshot(repo, tmp_path, [(PLAN_FILE, "add", "\n" + AC_TRACE_SKIP + "\n")],
                               "--with", PLAN_FILE, "--commit")
    assert r.returncode == 1 and "without its review report" in r.stderr, r.stderr
    assert "verdict=pass" not in _git(repo, "log", "-p", "-1")


# (reader, path, the evidence it reads, the extra args) — each reader of the snapshot
_CAUSE = ("ROOT-CAUSE work=widget round=1: the guard read a stale flag — sites: none — "
          "refuted, the finding misread the guard")
SNAPSHOT_READERS = {
    "journal today": (SHARD, _CAUSE, ()),
    "journal older --with": (OLDER_SHARD, _CAUSE, ("--with", OLDER_SHARD)),
    "plan --with": (PLAN_FILE, AC_TRACE_SKIP, ("--with", PLAN_FILE)),
    "report": (".process-work/reviews/widget.md", "- AC-1: `tests/test_widget.py::test_widget`", ()),
}


@pytest.mark.parametrize("mutation", ["add", "remove", "replace"])
@pytest.mark.parametrize("reader", list(SNAPSHOT_READERS))
def test_a_change_after_the_snapshot_never_reaches_the_pass(repo, tmp_path, reader, mutation):
    """#308 R5: one snapshot (path -> bytes) is taken once; every reader reads it and the
    commit writes it. A change after it — a line added, a line removed, the file replaced —
    is either not seen (the commit holds the checked bytes) or refused; it never counts.
    "add": the evidence appears only after the snapshot, so the pass is refused.
    "remove"/"replace": the evidence was checked, so the commit carries it."""
    rel, evidence, extra = SNAPSHOT_READERS[reader]
    reader_is_journal = rel in (SHARD, OLDER_SHARD)
    if reader_is_journal:
        _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    reader_is_report = rel == ".process-work/reviews/widget.md"
    report = _report(repo, "" if reader_is_report and mutation == "add" else
                     "- AC-1: `tests/test_widget.py::test_widget`\n")
    with_report = () if rel == PLAN_FILE else ("--with", report)
    if mutation != "add" and not reader_is_report:
        _append(repo, rel, evidence)
    elif rel == OLDER_SHARD:
        _append(repo, rel, "skipped class-test work=unrelated: another work's shard")
    snapshot = (repo / rel).read_text(encoding="utf-8")
    change = {"add": "\n" + evidence + "\n", "remove": evidence.split(" —")[0].split(": ")[0],
              "replace": "# replaced after the check\n"}[mutation]
    r = _attest_after_snapshot(repo, tmp_path, [(rel, mutation, change)],
                               *with_report, *extra, "--commit")
    if mutation == "add":
        assert r.returncode == 1, r.stdout + r.stderr
        assert "verdict=pass" not in _git(repo, "log", "-p", "-1")
        return
    if rel == PLAN_FILE and mutation == "replace":
        # the plan's own lines changed in the worktree: E1 refuses (`differs`) — a refusal
        # reader only; nothing of the replaced file is counted or committed
        assert r.returncode == 1 and "holds more than records appended" in r.stderr, r.stderr
        assert "verdict=pass" not in _git(repo, "log", "-p", "-1")
        return
    if rel == SHARD:
        # today's shard is the file attest appends to: W2 finds other bytes than the
        # snapshot's behind its descriptor (design §8) — refused, the change kept
        assert r.returncode == 1 and SHARD in r.stderr, r.stdout + r.stderr
        assert "verdict=pass" not in _git(repo, "log", "-p", "-1")
        assert "verdict=pass" not in (repo / SHARD).read_text()
        return
    assert r.returncode == 0, r.stderr
    committed = _git(repo, "show", f"HEAD:{rel}")
    if rel == SHARD:
        assert committed.startswith(snapshot.rstrip("\n")) and "verdict=pass" in committed
    else:
        assert committed == snapshot.rstrip("\n")
    assert "replaced after the check" not in committed


@pytest.mark.parametrize("committed", [True, False], ids=["block committed", "block uncommitted"])
def test_a_block_removed_after_the_snapshot_still_owes_its_root_cause(repo, tmp_path, committed):
    """#308 R5, the round counter as a reader: `block_lines` read the worktree after the
    snapshot, so a block removed in that window owed no ROOT-CAUSE while the commit still
    carried it. The blocks of the snapshot (and of head) count too; a later worktree read
    can only add duties."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block" if committed else None)
    r = _attest_after_snapshot(repo, tmp_path, [(SHARD, "remove", "verdict=block")],
                               "--with", _report(repo), "--commit")
    assert r.returncode == 1 and "ROOT-CAUSE" in r.stderr, r.stdout + r.stderr
    assert "verdict=pass" not in _git(repo, "log", "-p", "-1")


@pytest.mark.parametrize("duplicate", ["today's shard", "today's shard as ./path", "report twice"])
def test_a_path_named_twice_is_carried_once(repo, duplicate):
    """#308 R5: `--with <today's shard>` put the path twice in the file set; the second,
    old bytes won and the commit held no new REVIEW line. A path is carried once. (The
    case "plan with --with and --archive" left with the archive, fix round 6.)"""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, SHARD, _RC + "sites: none — refuted, the finding misread the guard")
    report = _report(repo)
    extra = {"today's shard": ("--with", SHARD),
             "today's shard as ./path": ("--with", "./" + SHARD),
             "report twice": ("--with", report),
             }[duplicate]
    r = _attest(repo, "--with", report, *extra, "--commit")
    assert r.returncode == 0, r.stderr
    shard = _git(repo, "show", f"HEAD:{SHARD}")
    assert "verdict=pass" in shard and _RC in shard
    assert report in _git(repo, "show", "--name-only", "--format=", "HEAD")


def test_todays_shard_not_yet_written_cannot_ride_with(repo):
    """`--with` names an existing record; today's shard before its first line is refused
    there, and nothing is written."""
    r = _attest(repo, "--with", _report(repo), "--with", SHARD, "--commit")
    assert r.returncode == 1 and SHARD in r.stderr, r.stderr
    assert not (repo / SHARD).exists()


def test_a_riding_plans_records_come_from_the_snapshot(repo, tmp_path):
    """#308 R5: `--archive` read the plan from the worktree after the check and committed
    those bytes. The archive left attest (fix round 6); the plan that rides `--with` is
    part of the snapshot, and a line added after it is not committed."""
    _append(repo, PLAN_FILE, "DECISION 2026-10-24 agent: checked before the commit")
    snapshot = (repo / PLAN_FILE).read_text(encoding="utf-8")
    r = _attest_after_snapshot(repo, tmp_path,
                               [(PLAN_FILE, "add", "\nDECISION 2026-10-24 agent: added after\n")],
                               "--with", _report(repo), "--with", PLAN_FILE, "--commit")
    if r.returncode:
        assert "verdict=pass" not in _git(repo, "log", "-p", "-1")
        return
    assert _git(repo, "show", f"HEAD:{PLAN_FILE}") == snapshot.rstrip("\n")


def test_a_path_with_two_byte_sets_is_refused(ev_mod, monkeypatch):
    """Two reads of one path that disagree cannot both be the snapshot: refused by name."""
    mod, out = ev_mod
    reads = iter([b"one\n", b"two\n"])
    monkeypatch.setattr(mod, "_repo_file", lambda root, p, may_be_missing: (
        Path(os.path.normpath(p)).relative_to(root.resolve()).as_posix(), next(reads), None))
    out = out.resolve()
    files, problems = mod.attestation_files(out, out / SHARD, [out / SHARD])
    assert files == [(SHARD, b"one\n")]
    assert any(SHARD in p and "twice" in p for p in problems), problems


def _git_dir(repo):
    return repo / _git(repo, "rev-parse", "--git-dir")


@pytest.mark.parametrize("lock", ["index.lock", "refs/heads/7-widget.lock"])
def test_a_failed_index_or_ref_update_fails_and_loses_nothing(repo, lock):
    """#308 R5: the index was reset after the ref moved and its failure ignored — exit 0,
    then the journal and report showed as staged deletions. Now a failing step exits
    non-zero, HEAD names a commit only when the index matches it, and nothing is lost.
    A held `index.lock` is met by W1 before any write (design §8): nothing written. A held
    ref lock fails `update-ref` after the index rename: the line written and staged (R5)."""
    report = _report(repo)
    before = _git(repo, "rev-parse", "HEAD")
    shard_before = (repo / SHARD).read_text() if (repo / SHARD).exists() else ""
    held = _git_dir(repo) / lock
    held.write_text("")
    try:
        r = _attest(repo, "--with", report, "--commit")
    finally:
        held.unlink()
    assert r.returncode != 0, r.stdout + r.stderr
    assert _git(repo, "rev-parse", "HEAD") == before
    assert (repo / report).is_file()
    if lock == "index.lock":
        assert "index.lock" in r.stderr, r.stderr
        shard_now = (repo / SHARD).read_text() if (repo / SHARD).exists() else ""
        assert shard_now == shard_before, shard_now
    else:
        assert "verdict=pass" in (repo / SHARD).read_text()
        assert SHARD in _git(repo, "diff", "--cached", "--name-only")
    staged = _git(repo, "diff", "--cached", "--name-status")
    assert not any(ln.startswith("D") for ln in staged.splitlines()), staged


def test_a_whole_index_beside_a_leftover_sharedindex_is_attested(repo):
    """#308 R7: Nach `--split-index`, `core.splitIndex false` und `--no-split-index` ist der
    Index wieder vollständig, die alte `sharedindex.*` bleibt im Git-Verzeichnis liegen.
    Ob der Index geteilt ist, sagt der Index selbst (`git rev-parse --shared-index-path`),
    nicht eine Nachbardatei: attestiert, nichts bleibt gestaged."""
    _git(repo, "update-index", "--split-index")
    _git(repo, "config", "core.splitIndex", "false")
    _git(repo, "update-index", "--no-split-index")
    assert _git(repo, "rev-parse", "--shared-index-path") == ""
    assert any(p.name.startswith("sharedindex.") for p in _git_dir(repo).iterdir())
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _git(repo, "diff", "--cached", "--name-status") == ""


@pytest.mark.parametrize("split", ["update-index", "core.splitIndex"])
def test_a_split_index_is_refused_and_the_offered_repair_works(repo, split):
    """R-7 bleibt: Ein echt geteilter Index — per `--split-index` oder per `core.splitIndex`
    beim nächsten `git add` — wird vor jedem Schreiben verweigert, HEAD und Shard
    unverändert. Der Reparaturbefehl wird aus der Meldung gelesen und ausgeführt; danach
    attestiert derselbe Aufruf."""
    if split == "update-index":
        _git(repo, "update-index", "--split-index")
    else:
        _git(repo, "config", "core.splitIndex", "true")
        (repo / "other.txt").write_text("x\n")
        _git(repo, "add", "other.txt")
    assert _git(repo, "rev-parse", "--shared-index-path") != ""
    report = _report(repo)
    before = _git(repo, "rev-parse", "HEAD")
    shard_before = (repo / SHARD).read_text() if (repo / SHARD).exists() else ""
    r = _attest(repo, "--with", report, "--commit")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "R-7" in r.stderr, r.stderr
    assert _git(repo, "rev-parse", "HEAD") == before
    assert ((repo / SHARD).read_text() if (repo / SHARD).exists() else "") == shard_before
    hint = r.stderr.split("(R-7); ", 1)[1].split(", then rerun", 1)[0]
    subprocess.run(hint, shell=True, cwd=repo, check=True, capture_output=True)
    assert _git(repo, "rev-parse", "--shared-index-path") == ""
    r = _attest(repo, "--with", report, "--commit")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _git(repo, "rev-parse", "HEAD^") == before


def test_after_a_commit_the_index_matches_head(repo):
    """The attestation's paths are staged as committed; nothing shows as a staged change."""
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stderr
    assert _git(repo, "diff", "--cached", "--name-status") == ""


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_symlinked_override_journal_dir_is_refused(repo):
    """#308 R4: `journal_dir.resolve()` removed a symlink parent before the path owner
    saw it. The lexical path is checked first, so the alias is refused by name."""
    actual = repo / "docs/journal"
    actual.mkdir(parents=True)
    (repo / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (repo / ".process-work/journal/alias").symlink_to(actual, target_is_directory=True)
    r = _attest(repo, "--with", _report(repo), "--journal-dir",
                ".process-work/journal/alias", "--commit")
    assert r.returncode == 1, r.stderr
    assert "alias" in r.stderr and "symlink" in r.stderr, r.stderr
    assert not _git(repo, "diff", "--cached", "--name-only")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_symlinked_default_journal_dir_is_refused(repo):
    """#308 R4: the default journal directory is no exception — a link there is
    checked as a path, not silently replaced by its target."""
    shard_dir = repo / ".process-work/journal"
    actual = repo / "docs/journal"
    actual.parent.mkdir(parents=True, exist_ok=True)
    if shard_dir.exists():
        shard_dir.rename(actual)
    else:
        actual.mkdir(parents=True)
    shard_dir.symlink_to(actual, target_is_directory=True)
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 1, r.stderr
    assert ".process-work/journal" in r.stderr and "symlink" in r.stderr, r.stderr
    assert not _git(repo, "diff", "--cached", "--name-only")


EVIDENCE_QUOTATIONS = [
    ("four spaces", lambda line: "    " + line),
    ("a tab", lambda line: "\t" + line),
    ("a fence", lambda line: "```\n" + line + "\n```"),
    ("an HTML comment", lambda line: "<!--\n" + line + "\n-->"),
]


@pytest.mark.parametrize("form,quote", EVIDENCE_QUOTATIONS, ids=[c[0] for c in EVIDENCE_QUOTATIONS])
@pytest.mark.parametrize("kind,line", [
    ("a ROOT-CAUSE line",
     "ROOT-CAUSE work=widget round=1: the guard read a stale flag — sites: none — "
     "refuted, the finding misread the guard"),
    ("a class-test skip", "skipped class-test work=widget: blocked before v2.77"),
], ids=["root-cause", "skip"])
def test_a_committed_quotation_is_no_origin_for_an_uncommitted_evidence_line(
        repo, kind, line, form, quote):
    """#308 R2: the origin reader validated nothing — it normalized the committed
    quotation away and matched the real, uncommitted line against it. Both sides now
    run the same evidence reader, so a quotation at head grants no origin."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, OLDER_SHARD, quote(line), commit="docs: the quoted example")
    _append(repo, OLDER_SHARD, line)  # the real line, never committed
    r = _pass(repo)
    assert r.returncode == 1, r.stderr
    assert OLDER_SHARD in r.stderr and "neither at" in r.stderr, r.stderr


@pytest.mark.parametrize("prefix", ["", "   ", "- ", "* "], ids=["raw", "three-spaces", "bullet", "star"])
def test_a_committed_evidence_line_still_counts_in_the_forms_the_reader_accepts(repo, prefix):
    """The same reader on the attestation's snapshot accepts a real record however it
    is written in the journal (a list marker or up to three spaces); four spaces or a
    tab are a quotation, not a record."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, SHARD, prefix + "skipped class-test work=widget: annotated in the journal",
            commit="docs: the journal skip")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_block_already_at_the_fork_point_is_no_round_of_this_branch(repo):
    """An earlier work of the same issue blocked round 1 on main: this branch's rounds are 2
    and 3 — round 2 is its first (no REPLAN), and round 1 owes it no class test."""
    _on_main(repo, ".process-work/journal/2026-01-01.md", _review("7", 1))
    _append(repo, SHARD, _review("widget", 2), _review("widget", 3), commit="docs: two blocks")
    r = _pass(repo)
    assert r.returncode == 1, r.stderr
    assert "blocked round(s) 3" + REPLAN in r.stderr, r.stderr
    assert CLASS_TEST + "2 (no ROOT-CAUSE line), 3 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_a_block_of_the_branch_still_counts_after_a_rebase(repo):
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _on_main(repo, "README.md", "Moved on.")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_an_uncommitted_block_counts_as_the_round_counter_counts_it(repo):
    _append(repo, SHARD, _review("widget", 1))
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_lines_compact_journal_moved_on_the_branch_stay_old(repo):
    """Compared by content, not by path: a folded shard's lines are no new blocks."""
    _on_main(repo, ".process-work/journal/2026-01-01.md", _review("7", 1))
    subprocess.run([sys.executable, "scripts/process/compact_journal.py", ".", "--weeks", "1", "--apply"],
                   cwd=repo, capture_output=True, text=True, check=True)
    assert _review("7", 1) in (repo / ".process-work/journal/archive/2026-01.md").read_text()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: compact the journal")
    _append(repo, SHARD, _review("widget", 2))
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "2 (no ROOT-CAUSE line)" in r.stderr, r.stderr
    assert REPLAN not in r.stderr, r.stderr


def test_an_unreadable_fork_point_refuses(repo):
    """No integration ref at all: the rounds the branch adds are unknown — refused, not 0."""
    base, head = _range(repo)
    _append(repo, SHARD, _review("widget", 1))
    _git(repo, "branch", "-D", "main")
    r = subprocess.run([sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget", "--tier", "2",
                        "--model", "claude-opus-5", "--independence", "bundle,non-implementing",
                        "--verdict", "pass", "--base", base, "--head", head, "--with", _report(repo),
                        "--dry-run", "."], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 1 and "fork point of the head cannot be read" in r.stderr, r.stderr


def test_the_fork_point_decides_in_gather(repo, monkeypatch):
    """An ambiguous fork (`GitReadError`) is unknown; a head on the integration ref itself
    adds no round of its own."""
    base, head = _range(repo)
    sys.path.insert(0, str(repo / "scripts/process"))
    names = ("attest_evidence", "check_review", "dispatch", "report", "process_git", "required_records")
    try:
        for name in names:
            sys.modules.pop(name, None)
        mod = importlib.import_module("attest_evidence")
        kw = dict(work="widget", ids={"widget"}, tier=2, verdict="pass", independence="bundle,non-implementing",
                  plan_review=False, model="claude-opus-5", reports=[], blocks=[(1, _review("widget", 1))])
        assert mod.gather(repo, base=base, head=head, **kw).blocked_rounds == 1
        assert mod.gather(repo, base=base, head=base, **kw).blocked_rounds == 0  # main's own head

        def ambiguous(*_a, **_k):
            raise mod.GitReadError("criss-cross")
        monkeypatch.setattr(mod, "merge_base", ambiguous)
        ev = mod.gather(repo, base=base, head=head, **kw)
        assert ev.blocked_rounds is None
        assert any("fork point of the head cannot be read" in p for p in mod.decide(ev)), mod.decide(ev)
    finally:
        sys.path.remove(str(repo / "scripts/process"))
        for name in names:
            sys.modules.pop(name, None)


@pytest.mark.parametrize("earlier", ["skipped class-test work=7: an earlier work, blocked before v2.77",
                                     "ROOT-CAUSE work=7 round=1: an earlier cause — sites: none — refuted"])
def test_an_earlier_works_journal_record_on_main_relieves_nothing(repo, earlier):
    _on_main(repo, ".process-work/journal/issue-7/2026-01-01.md", earlier)
    _append(repo, SHARD, _review("widget", 1))
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr
    # the same kind of line, new on this branch, is this work's record
    _append(repo, SHARD, earlier.replace("earlier", "this"))
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_replan_is_owed_per_follow_up_block_in_the_plan(repo):
    _append(repo, PLAN_FILE,
            "skipped class-test work=widget: this test pins the REPLAN row",
            "DECISION 2026-09-10 owner: round-cap work=widget this test pins the REPLAN row",
            commit="docs: skip")
    _append(repo, SHARD, _review("widget", 1))
    r = _pass(repo)
    assert r.returncode == 0, r.stderr  # one block: no follow-up yet
    _append(repo, SHARD, _review("widget", 2), _review("widget", 3))
    _append(repo, PLAN_FILE, "REPLAN work=widget round=2: increment — one owner, one more case",
            commit="docs: replan round 2")
    r = _pass(repo)
    assert r.returncode == 1 and "blocked round(s) 3" + REPLAN in r.stderr, r.stderr
    # in the journal it is no call of the plan
    _append(repo, SHARD, "REPLAN work=widget round=3: rebuild — the guard is the wrong owner")
    r = _pass(repo)
    assert r.returncode == 1 and "blocked round(s) 3" + REPLAN in r.stderr, r.stderr
    # appended after the plan's last line, riding the attestation
    _append(repo, PLAN_FILE, "REPLAN work=widget round=3: rebuild — the guard is the wrong owner")
    r = _pass(repo, "--with", PLAN_FILE)
    assert r.returncode == 0, r.stderr
    # a reasoned skip instead
    _git(repo, "checkout", "-q", "--", PLAN_FILE)
    _append(repo, PLAN_FILE, "skipped replan work=widget: blocked before v2.77", commit="docs: skip replan")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


_T = "def test_a():\n    assert True\n"
_RC = "ROOT-CAUSE work=widget round=1: the guard read a stale flag — "
CLASS_CASES = [
    ("only round 1 has one", [2], ("plan", _RC + "sites: none — refuted"), {},
     CLASS_TEST + "2 (no ROOT-CAUSE line)"),
    ("no sites", [], ("plan", _RC + "tests/test_widget.py::test_widget"), {},
     "1 (its ROOT-CAUSE line names no `sites:`"),
    ("no such test file", [], ("plan", _RC + "sites: widget.py:2 — tests/test_gone.py::test_widget"), {},
     "tests/test_gone.py"),
    ("sites none", [], ("plan", _RC + "sites: none — refuted, the finding misread the guard"), {}, None),
    ("the named test", [], ("plan", _RC + "sites: widget.py:2 — tests/test_widget.py::test_widget"), {}, None),
    ("a pytest id relative to backend/", [],
     ("plan", _RC + "sites: backend/calc.py:2 — tests/test_calc.py::test_a"), {"backend/tests/test_calc.py": _T},
     None),
    ("a JUnit reference", [], ("plan", _RC + "sites: web/calc.ts:3 — tests/calc.test.ts::adds two numbers"),
     {"tests/calc.test.ts": 'it("adds two numbers", () => {})\n'}, None),
    ("a title holding a dash", [],
     ("plan", _RC + "sites: web/calc.ts:3 — tests/calc.test.ts::adds — and carries"),
     {"tests/calc.test.ts": 'it("adds — and carries", () => {})\n'}, None),
    ("an ambiguous suffix", [], ("plan", _RC + "sites: a.py:1 — tests/test_x.py::test_a"),
     {"a/tests/test_x.py": _T, "b/tests/test_x.py": _T}, "several tracked files"),
    ("a line in the journal", [], ("journal", _RC + "sites: none — refuted, the finding misread the guard"), {},
     None),
    ("a skip in the journal", [], ("journal", "skipped class-test work=widget: blocked before v2.77"), {}, None),
]


@pytest.mark.parametrize("name,blocks,record,files,expected", CLASS_CASES, ids=[c[0] for c in CLASS_CASES])
def test_a_class_test_per_blocked_round(repo, name, blocks, record, files, expected):
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    _append(repo, SHARD, *(_review("widget", r) for r in [1, *blocks]), commit="feat: tests and blocks")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr
    where, line = record
    _append(repo, PLAN_FILE if where == "plan" else SHARD, line, commit="docs: record" if where == "plan" else None)
    r = _pass(repo)
    if expected is None:
        assert r.returncode == 0, r.stderr
    else:
        assert r.returncode == 1 and expected in r.stderr, r.stderr


def test_the_root_cause_row_reads_the_works_journal(repo):
    for i in range(3):
        (repo / "widget.py").write_text(f"def widget():\n    return 42  # {i}\n")
        _git(repo, "commit", "-qam", f"fix: widget {i}")
    r = _pass(repo)
    assert r.returncode == 1 and "has no ROOT-CAUSE line" in r.stderr, r.stderr
    _append(repo, SHARD, "ROOT-CAUSE work=widget round=1: one owner answered for two layers")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_plan_review_pass_asks_no_code_rounds_records(repo):
    _append(repo, SHARD, _review("widget", 1), _review("widget", 2), commit="docs: blocks")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST in r.stderr, r.stderr  # the code pass owes them
    r = _attest(repo, "--dry-run", plan_review=True)
    assert r.returncode == 0, r.stderr


# --- v2.77 refute round 1 ---------------------------------------------------------------

@pytest.mark.parametrize("kind", ["ac-trace", "cross-model", "refute"])
def test_a_journal_skip_lifts_only_the_round_duties(repo, kind):
    """Eine Skip-Zeile im Journal hebt nur `replan` und `class-test` auf — jede andere Art
    zählt wie vor v2.77 nur aus dem Plan (im Journal auch kommittiert nicht)."""
    tier, independence, report = "2", "bundle,non-implementing", _report(repo)
    if kind == "ac-trace":
        report = _report(repo, body="nothing\n")
    elif kind == "cross-model":
        (repo / PLAN_FILE).write_text(PLAN.replace("tier: 2", "tier: 3") + "\nREFUTE work=widget round=1: survives: x\n")
        tier, independence = "3", "bundle,non-implementing,single-family"
    else:
        (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: the case")
    line = f"skipped {kind} work=widget: a reason of the journal"
    _append(repo, SHARD, line)
    r = _attest(repo, "--with", report, "--dry-run", tier=tier, independence=independence)
    assert r.returncode == 1, r.stderr
    _append(repo, SHARD, line, commit="docs: the journal's skip, committed")
    r = _attest(repo, "--with", report, "--dry-run", tier=tier, independence=independence)
    assert r.returncode == 1, r.stderr
    # the plan's skip still lifts it
    _append(repo, PLAN_FILE, line.replace("journal", "plan"), commit="docs: the plan's skip")
    r = _attest(repo, "--with", report, "--dry-run", tier=tier, independence=independence)
    assert r.returncode == 0, r.stderr


def test_journal_skips_still_lift_replan_and_class_test(repo):
    _append(repo, SHARD, _review("widget", 1), _review("widget", 2), commit="docs: blocks")
    assert _pass(repo).returncode == 1
    _append(repo, SHARD, "skipped replan work=widget: blocked before v2.77",
            "skipped class-test work=widget: blocked before v2.77")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_block_quoted_in_a_fence_on_main_does_not_hide_the_branchs_block(repo):
    """Die Fork-Seite liest wie die Arbeitsbaum-Seite: ein auf main im Fence zitierter
    REVIEW-Block ist kein Block des Forks — der echte Block des Branches zählt."""
    _on_main(repo, ".process-work/journal/2026-01-01.md", "```\n" + _review("widget", 1) + "\n```")
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_a_skip_quoted_in_a_fence_on_main_does_not_hide_the_branchs_skip(repo):
    line = "skipped class-test work=widget: blocked before v2.77"
    _on_main(repo, ".process-work/journal/2026-01-01.md", "```\n" + line + "\n```")
    _append(repo, SHARD, _review("widget", 1), line)
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_commented_block_on_main_stays_a_block_of_the_fork(repo):
    """Der Rundenzähler liest einen auskommentierten REVIEW-Block im Journal mit; die
    Fork-Seite liest ihn genauso — er ist keine Runde dieses Branches."""
    _on_main(repo, ".process-work/journal/2026-01-01.md", "<!--\n" + _review("7", 1) + "\n-->")
    _append(repo, SHARD, _review("widget", 2), commit="docs: block")
    r = _pass(repo)
    assert r.returncode == 1, r.stderr
    assert CLASS_TEST + "2 (no ROOT-CAUSE line)" in r.stderr and REPLAN not in r.stderr, r.stderr


def test_the_attested_journal_dir_is_read_at_the_fork_too(repo):
    """`--journal-dir docs/journal`: die Skip-Zeile einer früheren Arbeit, schon auf main,
    ist alt — sie hebt die Pflicht dieses Branches nicht auf."""
    _on_main(repo, "docs/journal/2026-01-01.md", "skipped class-test work=7: an earlier work")
    _append(repo, "docs/journal/2026-10-14.md", _review("widget", 1), commit="docs: block")
    r = _pass(repo, "--journal-dir", "docs/journal")
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_sites_is_read_in_any_case(repo):
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, PLAN_FILE, _RC + "Sites: none — refuted, the finding misread the guard", commit="docs: cause")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_an_exact_path_that_refuses_falls_back_to_the_unique_suffix(repo):
    """pytest lief in backend/ (`tests/test_widget.py` dort); das Wurzelverzeichnis hat einen
    Namensvetter ohne diesen Test: der eindeutige Suffix-Treffer zählt."""
    (repo / "backend/tests").mkdir(parents=True)
    (repo / "backend/tests/test_widget.py").write_text("def test_other():\n    assert True\n")
    _append(repo, SHARD, _review("widget", 1), commit="feat: backend test and block")
    _append(repo, PLAN_FILE, _RC + "sites: backend/x.py:1 — tests/test_widget.py::test_other", commit="d")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr
    # a test of that name nowhere: still refused, with the exact path's reason
    _append(repo, SHARD, _review("widget", 2), commit="d")
    _append(repo, PLAN_FILE, "REPLAN work=widget round=2: increment — one more case",
            "ROOT-CAUSE work=widget round=2: y — sites: a:1 — tests/test_widget.py::test_nope", commit="d")
    r = _pass(repo)
    assert r.returncode == 1 and "tests/test_widget.py has no test test_nope" in r.stderr, r.stderr


def test_sites_none_needs_a_reason(repo):
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, PLAN_FILE, _RC + "sites: none", commit="docs: cause")
    r = _pass(repo)
    assert r.returncode == 1 and "`sites: none` without a reason" in r.stderr, r.stderr


def test_a_lowercase_todo_is_no_reason(repo, ev_mod):
    """`todo` in any case is a placeholder, after `sites: none —` and in a REPLAN line."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, PLAN_FILE, _RC + "sites: none — todo", commit="docs: cause")
    r = _pass(repo)
    assert r.returncode == 1 and "`sites: none` without a reason" in r.stderr, r.stderr
    import check_review
    assert not check_review.REPLAN_LINE.search("REPLAN work=7 round=2: rebuild — todo")
    assert check_review.REPLAN_LINE.search("REPLAN work=7 round=2: rebuild — todos left over")
    # the skip, refute and root-cause readers share the guard (v2.77 cross-model review, round 2)
    assert not check_review.SKIP_LINE.search("skipped class-test work=7: todo")
    assert not check_review.SKIP_LINE.search("skipped class-test work=7: Todo")
    assert check_review.SKIP_LINE.search("skipped class-test work=7: todos left over")
    assert not check_review.REFUTE_LINE.search("REFUTE work=7 round=1: todo")
    assert not check_review.ROOT_CAUSE_LINE.search("ROOT-CAUSE work=7 round=1: todo")
    # a word that starts with todo is prose, as before; an uppercase TODO stays a placeholder
    assert check_review.REFUTE_LINE.search("REFUTE work=7 round=1: Todo-list order is lost")
    assert check_review.SKIP_LINE.search("skipped class-test work=7: todo-list only")
    assert not check_review.SKIP_LINE.search("skipped class-test work=7: TODO-later")
    assert not check_review.SKIP_LINE.search("skipped class-test work=7: todo: later")


def test_a_fork_line_with_list_marker_and_trailing_blanks_is_the_same_line(repo):
    """Verglichen wird der Inhalt: `- <Zeile>   ` auf main ist dieselbe Zeile wie die nackte
    Zeile auf dem Branch — die Skip-Zeile einer früheren Arbeit bleibt alt."""
    _on_main(repo, ".process-work/journal/2026-01-01.md", "- skipped class-test work=7: old   ")
    _append(repo, SHARD, _review("widget", 1), "skipped class-test work=7: old")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


# --- #308 fix round 6: the snapshot as objects, a locked write phase (design §5–§10) ------------
#
# One generic runner for both seams: S1 wraps the one snapshot (`attest.snapshot`; before it
# existed, `attest.attestation_files`), S2 is `attest._write_seam(stage)`. Each test asserts its
# seam fired (`SEAM-FIRED <stage>`), so a missing seam is red, never a silent pass.
#
# All #308 fix-round-6 cases are green; keep the invariant checks active.

_SEAM_RUNNER = r'''
import json, os, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import attest
import attest_evidence
import check_review
spec = json.loads(sys.argv[2])
ROOT = os.path.realpath(".")
GIT_DIR = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], capture_output=True,
                         text=True).stdout.strip()
real = {"open": os.open, "replace": os.replace, "rename": os.rename, "unlink": os.unlink,
        "read_text": Path.read_text, "read_bytes": Path.read_bytes}


def say(*words):
    print(*words, file=sys.stderr, flush=True)


def full(p, dir_fd=None):
    try:
        p = os.fsdecode(os.fspath(p))
    except TypeError:
        return None
    if dir_fd is not None and not os.path.isabs(p):
        p = os.path.join(os.readlink(f"/proc/self/fd/{dir_fd}"), p)
    return os.path.abspath(p)


def rel_of(p, dir_fd=None):
    p = full(p, dir_fd)
    if p is None:
        return None
    if p == ROOT:
        return "."
    return os.path.relpath(p, ROOT).replace(os.sep, "/") if p.startswith(ROOT + os.sep) else None


def act(actions):
    for op, rel, *arg in actions:
        p = Path(rel)
        if op in ("add", "remove", "replace"):
            if op == "remove" and not os.path.isfile(rel):
                continue
            old = real["read_text"](p, encoding="utf-8") if os.path.isfile(rel) else ""
            new = {"add": old + (arg[0] if arg else ""),
                   "remove": "".join(ln for ln in old.splitlines(True) if arg[0] not in ln),
                   "replace": arg[0] if arg else ""}[op]
            p.parent.mkdir(parents=True, exist_ok=True)
            fresh = p.with_name(p.name + ".new")
            fresh.write_text(new, encoding="utf-8")
            real["replace"](fresh, p)  # a new file at the path, not an edit
        elif op == "append":  # in place: the same inode
            with open(rel, "a", encoding="utf-8") as fh:
                fh.write(arg[0])
        elif op == "new":
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(arg[0], encoding="utf-8")
        elif op == "delete":
            if os.path.lexists(rel):
                real["unlink"](rel)
        elif op == "symlink":
            os.symlink(arg[0], rel + ".lnk")
            real["replace"](rel + ".lnk", rel)
        elif op == "dir-symlink":
            moved = rel.rstrip("/") + "-moved"
            real["rename"](rel, moved)
            os.symlink(os.path.basename(moved), rel, target_is_directory=True)
        elif op == "swap-inode":  # the same bytes under a new inode (rename-over)
            Path(rel + ".swap").write_bytes(real["read_bytes"](p))
            real["replace"](rel + ".swap", rel)
        elif op == "stage":  # another process stages other bytes, then restores the worktree
            orig = real["read_bytes"](p)
            with open(rel, "r+b") as fh:
                fh.write(orig + arg[0].encode())
                fh.truncate()
            say("SEAM-GIT", subprocess.run(["git", "add", "--", rel], capture_output=True).returncode)
            with open(rel, "r+b") as fh:
                fh.write(orig)
                fh.truncate()
        elif op == "git":
            say("SEAM-GIT", subprocess.run(["git", rel, *arg], capture_output=True).returncode)


def caller():
    f, names = sys._getframe(2), []
    while f is not None and len(names) < 5:
        names.append(f.f_code.co_name)
        f = f.f_back
    return "<-".join(names)


ALLOWED = set(spec.get("allowed_readers", []))


def allowed():
    f = sys._getframe(2)
    while f is not None:
        if f.f_code.co_name in ALLOWED:
            return True
        f = f.f_back
    return False


def forbid_reads():
    """I1: after the snapshot no decision reader reads a record home of the worktree."""
    for meth in ("read_text", "read_bytes"):
        def checked(self, *a, _orig=getattr(Path, meth), _meth=meth, **k):
            rel = rel_of(self)
            if rel and rel.split("/")[0] in (".process-work", "specs") and not allowed():
                say("WORKTREE-READ", _meth, rel, caller())
            return _orig(self, *a, **k)
        setattr(Path, meth, checked)
    for fn in ("record_texts", "record_files"):
        orig = getattr(check_review, fn)

        def checked(*a, _orig=orig, _fn=fn, **k):
            if k.get("ref") is None and not allowed():
                say("WORKTREE-READ", _fn, caller())
            return _orig(*a, **k)
        for mod in list(sys.modules.values()):
            if getattr(mod, fn, None) is orig:
                setattr(mod, fn, checked)


PATH_CALLS = ("read_bytes", "resolve", "exists", "is_file", "is_symlink")
path_real = {m: getattr(Path, m) for m in PATH_CALLS}


def path_calls(on):
    """I4: inside the snapshot no path-level read below the root (the bytes come from the fd)."""
    for meth in PATH_CALLS:
        def checked(self, *a, _orig=path_real[meth], _meth=meth, **k):
            if rel_of(self) is not None:
                say("PATH-CALL", _meth, rel_of(self))
            return _orig(self, *a, **k)
        setattr(Path, meth, checked if on else path_real[meth])


fired = []


def fire(stage):
    if stage == spec.get("seam") and stage not in fired:
        fired.append(stage)
        act(spec.get("actions", []))
        say("SEAM-FIRED", stage)
        if spec.get("forbid_worktree_reads"):
            forbid_reads()


name = "snapshot" if hasattr(attest, "snapshot") else "attestation_files"
taken = getattr(attest, name)


def taken_then_seam(*a, **k):
    path_calls(bool(spec.get("forbid_path_calls_in_snapshot")))
    try:
        out = taken(*a, **k)
    finally:
        path_calls(False)
    fire("S1")
    return out


setattr(attest, name, taken_then_seam)
if hasattr(attest, "_write_seam"):
    inner = attest._write_seam

    def write_seam(stage):
        inner(stage)
        fire(stage)
    attest._write_seam = write_seam

if spec.get("swap_on_open"):
    swapped = []

    def opening(path, flags, mode=0o777, *, dir_fd=None):
        if not swapped and rel_of(path, dir_fd) == spec["swap_on_open"]:
            swapped.append(path)
            act([["swap-inode", spec["swap_on_open"]]])
            say("SWAPPED-ON-OPEN", spec["swap_on_open"])
        return real["open"](path, flags, mode, dir_fd=dir_fd)
    os.open = opening

if spec.get("count_records_at") and hasattr(attest_evidence, "_records_at"):
    reader = attest_evidence._records_at

    def counted(root, ref, *a, **k):
        say("RECORDS-AT", ref)
        return reader(root, ref, *a, **k)
    for mod in list(sys.modules.values()):
        if getattr(mod, "_records_at", None) is reader:
            setattr(mod, "_records_at", counted)

if spec.get("forbid_unlink"):
    LOCK, INDEX = os.path.join(GIT_DIR, "index.lock"), os.path.join(GIT_DIR, "index")

    def inside(p):
        return p is not None and (p == ROOT or p.startswith(ROOT + os.sep))

    def removing(fn, orig):
        def guarded(path, *a, dir_fd=None, **k):
            p = full(path, dir_fd)
            if inside(p) and p != LOCK:
                say("REMOVES", fn, rel_of(p))
            return orig(path, *a, dir_fd=dir_fd, **k) if dir_fd is not None else orig(path, *a, **k)
        return guarded

    def moving(fn, orig):
        def guarded(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
            s, d = full(src, src_dir_fd), full(dst, dst_dir_fd)
            if (inside(s) or inside(d)) and (s, d) != (LOCK, INDEX):
                say("REMOVES", fn, rel_of(s), "->", rel_of(d))
            return orig(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        return guarded

    tree = shutil.rmtree

    def rmtree(path, *a, **k):
        if inside(full(path)):
            say("REMOVES", "rmtree", rel_of(path))
        return tree(path, *a, **k)
    for fn in ("unlink", "remove", "rmdir"):
        setattr(os, fn, removing(fn, getattr(os, fn)))
    for fn in ("rename", "replace"):
        setattr(os, fn, moving(fn, getattr(os, fn)))
    shutil.rmtree = rmtree

if spec.get("no_pread") and hasattr(os, "pread"):
    del os.pread

sys.argv = ["attest.py", *sys.argv[3:]]
raise SystemExit(attest.main())
'''


def _seam(repo, tmp_path, spec, *extra, base=None, head=None, work="widget"):
    """attest.py with `spec` at one seam: S1 right after the snapshot, or a stage of the write
    phase. Prints `SEAM-FIRED <stage>` when the seam ran."""
    runner = tmp_path / "seam_runner.py"
    runner.write_text(_SEAM_RUNNER, encoding="utf-8")
    b, h = _range(repo)
    cmd = [sys.executable, str(runner), str(repo / "scripts/process"), json.dumps(spec),
           "--work", work, "--tier", "2", "--model", "claude-opus-5",
           "--independence", "bundle,non-implementing", "--verdict", "pass",
           "--base", base or b, "--head", head or h, *extra, "."]
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})


def _fired(r, stage):
    assert f"SEAM-FIRED {stage}" in r.stderr, f"seam {stage} never ran:\n" + r.stdout + r.stderr


def _head(repo):
    return _git(repo, "rev-parse", "HEAD")


def _hash(repo, data: bytes) -> str:
    return subprocess.run(["git", "hash-object", "--stdin"], cwd=repo, input=data,
                          capture_output=True, check=True).stdout.decode().strip()


def _mode(repo, rel, ref="HEAD"):
    return _git(repo, "ls-tree", ref, "--", rel).split()[0]


_CAUSED = _RC + "sites: none — refuted, the finding misread the guard"


def _blocked_and_caused(repo):
    """Round 1 blocked and committed; its ROOT-CAUSE uncommitted in today's shard (carried)."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, SHARD, _CAUSED)


@contextlib.contextmanager
def _scripts(repo):
    """attest and attest_evidence imported from the rendered repo, unloaded afterwards."""
    path = str(repo / "scripts/process")

    def unload():
        for name in [n for n, m in list(sys.modules.items())
                     if (getattr(m, "__file__", "") or "").startswith(path)]:
            sys.modules.pop(name)
        for name in ("attest", "attest_evidence", "check_review", "check_fix_streak", "dispatch",
                     "report", "process_git", "required_records"):
            sys.modules.pop(name, None)
    sys.path.insert(0, path)
    unload()
    try:
        yield importlib.import_module("attest"), importlib.import_module("attest_evidence")
    finally:
        sys.path.remove(path)
        unload()


# I1 — the refusal readers of design §5 I5 may read the worktree; no other reader may
I1_REFUSAL_READERS = ["_foreign_shard_problems", "_worktree_text", "_index_text", "uncommitted_blocks",
                      "with_problems", "_fix_streak_notes"]


def test_no_decision_reader_reads_the_worktree_after_the_snapshot(repo, tmp_path):
    """I1: every value that decides a pass, a duty or the round comes from head, base, E or
    T0. After the snapshot only a refusal reader may read a record in the worktree."""
    _blocked_and_caused(repo)
    _append(repo, OLDER_SHARD, "skipped class-test work=unrelated: another work", commit="docs: older")
    _append(repo, PLAN_FILE, "DECISION 2026-10-24 agent: rides with the pass")
    r = _seam(repo, tmp_path, {"seam": "S1", "forbid_worktree_reads": True,
                               "allowed_readers": I1_REFUSAL_READERS},
              "--with", _report(repo), "--with", PLAN_FILE, "--commit")
    _fired(r, "S1")
    assert "WORKTREE-READ" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stderr


def test_the_published_tree_is_the_checked_tree_plus_the_line(repo):
    """I2: the commit's parent is `old`, and it differs from `old` only by the snapshot's
    records — the `--with` ones byte for byte, today's shard by the appended line."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, SHARD, "skipped replan work=widget: one block, no follow-up yet")
    _append(repo, OLDER_SHARD, _CAUSED)
    report = _report(repo)
    old = _head(repo)
    before = {rel: (repo / rel).read_bytes() for rel in (SHARD, OLDER_SHARD, report)}
    r = _attest(repo, "--with", report, "--with", OLDER_SHARD, "--commit")
    assert r.returncode == 0, r.stderr
    assert _git(repo, "rev-parse", "HEAD^") == old
    changed = _git(repo, "diff-tree", "-r", "--no-renames", "--name-only", old, "HEAD").splitlines()
    assert sorted(changed) == sorted([SHARD, OLDER_SHARD, report]), changed
    for rel in (OLDER_SHARD, report):
        assert _git(repo, "rev-parse", f"HEAD:{rel}") == _hash(repo, before[rel]), rel
    shard = subprocess.run(["git", "show", f"HEAD:{SHARD}"], cwd=repo, capture_output=True,
                           check=True).stdout
    assert shard.startswith(before[SHARD])
    added = [ln for ln in shard[len(before[SHARD]):].decode().splitlines() if ln.strip()]
    assert added == [r.stdout.splitlines()[0]], added


def test_commit_between_validation_and_commit(repo, tmp_path):
    """I3, R6 repro: a commit of another process after the snapshot. `_commit_bytes` read
    `old` only then and wrote the older shard over the foreign record. The CAS starts at
    the snapshot: refused, and the foreign commit stays HEAD with its line."""
    _blocked_and_caused(repo)
    old = _head(repo)
    actions = [["append", SHARD, "\nFOREIGN-COMMITTED-RECORD\n"], ["git", "add", "--", SHARD],
               ["git", "commit", "-qm", "docs: a foreign record"]]
    r = _seam(repo, tmp_path, {"seam": "S1", "actions": actions}, "--with", _report(repo), "--commit")
    _fired(r, "S1")
    assert r.stderr.count("SEAM-GIT 0") == 2, r.stderr
    assert r.returncode == 1, r.stdout + r.stderr
    assert _git(repo, "rev-parse", "HEAD^") == old
    assert _git(repo, "log", "-1", "--format=%s") == "docs: a foreign record"
    assert "FOREIGN-COMMITTED-RECORD" in _git(repo, "show", f"HEAD:{SHARD}")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_regular_shard_replacing_tracked_symlink(repo):
    """I4, R6 repro: the mode came from `ls-tree HEAD`, so a regular shard replacing a
    tracked symlink was committed as 120000 — the journal text as a link target."""
    _append(repo, OLDER_SHARD, _review("widget", 1), commit="docs: block")
    (repo / SHARD).symlink_to(Path(OLDER_SHARD).name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: a linked shard")
    (repo / SHARD).unlink()
    (repo / SHARD).write_text("# today\n\n" + _CAUSED + "\n")
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stderr
    assert _mode(repo, SHARD) == "100644"
    assert _git(repo, "status", "--porcelain", "--", SHARD) == ""


def test_a_tracked_executable_record_keeps_100755(repo):
    """I4: the mode is 100644 unless `old` holds the path as 100755 — never the worktree's
    bit (an untracked executable report stays 100644), never 120000 or 160000."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, OLDER_SHARD, "skipped class-test work=unrelated: another work")
    os.chmod(repo / OLDER_SHARD, 0o755)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: an executable shard")
    assert _mode(repo, OLDER_SHARD) == "100755"
    _append(repo, OLDER_SHARD, _CAUSED)
    report = _report(repo)
    os.chmod(repo / report, 0o755)
    r = _attest(repo, "--with", report, "--with", OLDER_SHARD, "--commit")
    assert r.returncode == 0, r.stderr
    assert _mode(repo, OLDER_SHARD) == "100755"
    assert _mode(repo, report) == "100644"


def test_a_shard_swapped_between_lstat_and_open_is_refused(repo, tmp_path):
    """I4: lstat, then open, then fstat — a new inode at the path between the check and the
    open (patched into `os.open`) is refused by name, not read."""
    _blocked_and_caused(repo)
    old = _head(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "swap_on_open": SHARD}, "--with", _report(repo), "--commit")
    assert "SWAPPED-ON-OPEN" in r.stderr, "the snapshot never opened the shard with os.open:\n" + r.stderr
    assert r.returncode == 1 and SHARD in r.stderr, r.stdout + r.stderr
    assert _head(repo) == old


def test_the_snapshot_reads_its_bytes_through_the_checked_descriptor(repo, tmp_path):
    """I4: inside `snapshot()` no `read_bytes`/`resolve`/`exists`/`is_file`/`is_symlink` on a
    path below the root — the bytes come from the descriptor the lstat walk checked."""
    _blocked_and_caused(repo)
    _append(repo, PLAN_FILE, "DECISION 2026-10-24 agent: rides with the pass")
    r = _seam(repo, tmp_path, {"seam": "S1", "forbid_path_calls_in_snapshot": True},
              "--with", _report(repo), "--with", PLAN_FILE, "--dry-run")
    _fired(r, "S1")
    assert "PATH-CALL" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stderr


SECOND_PLAN = ".process-work/plans/2026-10-15-widget.md"


def _issue_block_owes_its_cause(repo):
    """R6 repro: the issue's block is committed; without a cause the pass is refused."""
    _append(repo, SHARD, _review("7", 1), commit="docs: the issue's block")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_uncommitted_plan_alias_ambiguity(repo):
    """I5/D-3, R6 repro: an uncommitted second plan of the issue made `round_ids` ambiguous,
    the alias `7` fell away and the block owed nothing. A plan only in the worktree is
    invisible to the counter: the duty stays."""
    _issue_block_owes_its_cause(repo)
    (repo / SECOND_PLAN).write_text(PLAN)
    old = _head(repo)
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stdout + r.stderr
    assert _head(repo) == old


def test_alias_added_after_snapshot(repo, tmp_path):
    """I5, R6 repro: the same second plan added right after the snapshot."""
    _issue_block_owes_its_cause(repo)
    old = _head(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "actions": [["new", SECOND_PLAN, PLAN]]},
              "--with", _report(repo), "--commit")
    _fired(r, "S1")
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stdout + r.stderr
    assert _head(repo) == old


def test_an_uncommitted_block_line_outside_the_snapshot_is_refused(repo):
    """D-2: a block of the work in the worktree but not in T0 (another day's shard, neither
    committed nor carried) is refused by name instead of silently counted."""
    _append(repo, PLAN_FILE, _CAUSED, commit="docs: the cause")
    _append(repo, OLDER_SHARD, _review("widget", 1))
    r = _pass(repo)
    assert r.returncode == 1 and OLDER_SHARD in r.stderr, r.stdout + r.stderr
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: the block")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_line_appended_to_todays_shard_after_the_snapshot_is_not_lost(repo, tmp_path):
    """I6: a line another process appends to today's shard after the snapshot was
    overwritten by `write_bytes(snapshot + line)`. Now refused before any write."""
    _blocked_and_caused(repo)
    old = _head(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "actions": [["append", SHARD, "FOREIGN-LINE\n"]]},
              "--with", _report(repo), "--commit")
    _fired(r, "S1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FOREIGN-LINE" in (repo / SHARD).read_text()
    assert _head(repo) == old


def test_a_shard_staged_unlike_the_worktree_before_the_snapshot_is_refused(repo):
    """I6: an index entry that is neither `old`'s nor the snapshot's blob is foreign work —
    refused at the snapshot, the index untouched."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    committed = (repo / SHARD).read_text()
    (repo / SHARD).write_text(committed + "\nFOREIGN-STAGED\n")
    _git(repo, "add", "--", SHARD)
    (repo / SHARD).write_text(committed + "\n" + _CAUSED + "\n")
    staged = _git(repo, "ls-files", "-s", "--", SHARD)
    old = _head(repo)
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 1 and SHARD in r.stderr, r.stdout + r.stderr
    assert _git(repo, "ls-files", "-s", "--", SHARD) == staged
    assert _head(repo) == old


@pytest.mark.parametrize("seam", ["S1", "before-lock", "index-checked"])
def test_foreign_staging_of_the_target_shard_after_the_snapshot_is_not_overwritten(repo, tmp_path, seam):
    """I11, Codex repro (plan review R1): a second process stages other bytes of today's shard
    and restores the worktree. Before the lock: refused, the foreign blob stays staged. After
    the index check: attest holds `index.lock`, the foreign `git add` fails, nothing is lost."""
    _blocked_and_caused(repo)
    snapshot = (repo / SHARD).read_bytes()
    old = _head(repo)
    r = _seam(repo, tmp_path, {"seam": seam, "actions": [["stage", SHARD, "FOREIGN-STAGED\n"]]},
              "--with", _report(repo), "--commit")
    _fired(r, seam)
    if seam == "index-checked":
        assert "SEAM-GIT 0" not in r.stderr, r.stderr  # the foreign add met attest's own lock
        assert r.returncode == 0, r.stdout + r.stderr
        committed = subprocess.run(["git", "show", f"HEAD:{SHARD}"], cwd=repo, capture_output=True,
                                   check=True).stdout
        assert committed.startswith(snapshot) and b"verdict=pass" in committed
        assert b"FOREIGN-STAGED" not in committed
        return
    assert "SEAM-GIT 0" in r.stderr, r.stderr
    assert r.returncode == 1, r.stdout + r.stderr
    assert _hash(repo, snapshot + b"FOREIGN-STAGED\n") in _git(repo, "ls-files", "-s", "--", SHARD)
    assert _head(repo) == old


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
@pytest.mark.parametrize("seam", ["S1", "worktree-checked"])
def test_a_symlink_swapped_in_before_the_write_is_refused(repo, tmp_path, seam):
    """I11, Codex repro (plan review R1): today's shard replaced by a symlink to a file
    outside the repository. `write_bytes` followed it; the fd-bound append does not. At S1
    the foreign-shard refusal (I5) already names the link at 032f2cb: a guard there."""
    _blocked_and_caused(repo)
    outside = tmp_path / "outside.md"
    outside.write_bytes(b"OUTSIDE\n")
    old, index = _head(repo), _git(repo, "ls-files", "-s")
    r = _seam(repo, tmp_path, {"seam": seam, "actions": [["symlink", SHARD, str(outside)]]},
              "--with", _report(repo), "--commit")
    _fired(r, seam)
    assert r.returncode == 1, r.stdout + r.stderr
    assert outside.read_bytes() == b"OUTSIDE\n"
    assert _head(repo) == old and _git(repo, "ls-files", "-s") == index


# I7 — every record home × every worktree mutation after the snapshot: the same tree as the
# run without it, or exit 1 with HEAD unchanged; never another published commit
_ARCHIVED_PLAN = ".process-work/plans/archive/2026-09-01-widget.md"
_NEW_SHARD = ".process-work/journal/issue-7/2026-01-02.md"
_REPORT = ".process-work/reviews/widget.md"
MUTATION_RECORDS = {
    "journal today": (SHARD, ()),
    "journal older": (OLDER_SHARD, ()),
    "journal older --with": (OLDER_SHARD, ("--with", OLDER_SHARD)),
    "--journal-dir": (SHARD, ("--journal-dir", ".process-work/journal")),
    "active plan": (PLAN_FILE, ()),
    "archived plan": (_ARCHIVED_PLAN, ()),
    "second plan of the issue": (SECOND_PLAN, ()),
    "report": (_REPORT, ()),
}
MUTATIONS = ["line added", "line removed", "file replaced", "file deleted", "file new",
             "parent replaced by a symlink"]
# Orthogonal coverage: every record home x both outcomes + every mutation x both outcomes
# on representative journal and plan homes (30 cases instead of 96x Cartesian product).
MUTATION_CASES = sorted({
    *((outcome, record, "file replaced")
      for outcome in ("passes", "refused") for record in MUTATION_RECORDS),
    *((outcome, "journal today", mutation)
      for outcome in ("passes", "refused") for mutation in MUTATIONS),
    *((outcome, "active plan", mutation)
      for outcome in ("passes", "refused")
      for mutation in ("line added", "line removed", "parent replaced by a symlink")),
})


def _matrix_setup(repo, record, outcome):
    # the issue's block: it binds only through the plan alias `7`, so a mutation of the alias
    # set changes the duty and the round — the R6 class. Without its cause the run is refused,
    # and no mutation may turn that refusal into a pass.
    _append(repo, SHARD, _review("7", 1), commit="docs: block")
    if outcome == "passes":
        _append(repo, PLAN_FILE, _CAUSED, commit="docs: the cause")
    if record == "journal older":
        _append(repo, OLDER_SHARD, "skipped class-test work=unrelated: another work", commit="docs: older")
    elif record == "journal older --with":
        _append(repo, OLDER_SHARD, "skipped class-test work=unrelated: another work")
    elif record == "archived plan":
        (repo / _ARCHIVED_PLAN).parent.mkdir(parents=True, exist_ok=True)
        (repo / _ARCHIVED_PLAN).write_text(PLAN)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "docs: an archived plan of the issue")


def _mutation(rel, mutation):
    # "line removed" drops what carries a duty: the block in a shard, the alias in a plan
    line, mark = "\n" + _review("widget", 2) + "\n", "work=7"
    if rel == _REPORT:
        line, mark = "- AC-2: `tests/test_widget.py::test_widget`\n", "AC-1"
        new = (".process-work/reviews/other.md", "# Review\n\nreview: widget\n\n- AC-1: nothing\n")
    elif rel.startswith(".process-work/plans"):
        mark = "issue: #7"
        new = (SECOND_PLAN if rel != SECOND_PLAN else ".process-work/plans/2026-10-16-widget.md", PLAN)
        if rel == SECOND_PLAN:
            line = PLAN + line  # the file is new: a whole plan of the issue
    else:
        new = (_NEW_SHARD, "# 2026-01-02\n\n" + _review("widget", 2) + "\n")
    return {"line added": [["add", rel, line]],
            "line removed": [["remove", rel, mark]],
            "file replaced": [["replace", rel, "# replaced after the snapshot\n"]],
            "file deleted": [["delete", rel]],
            "file new": [["new", *new]],
            "parent replaced by a symlink": [["dir-symlink", rel.rsplit("/", 1)[0]]]}[mutation]


@pytest.fixture(scope="module")
def _ref_trees():
    return {}


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
@pytest.mark.parametrize("outcome,record,mutation", MUTATION_CASES,
                         ids=[f"{o}-{r}-{m}" for o, r, m in MUTATION_CASES])
def test_a_worktree_mutation_after_the_snapshot_changes_nothing_or_refuses(_repo_seed, tmp_path,
                                                                          tmp_path_factory, _ref_trees,
                                                                          outcome, record, mutation):
    """I7 (class test): a record changed after the snapshot — a line added or removed, the
    file replaced, deleted or new beside it, its directory swapped for a symlink — yields
    the tree of the run without the change, or exit 1 with HEAD unchanged. A run refused
    without the change stays refused."""
    rel, extra = MUTATION_RECORDS[record]
    ref_key = (outcome, record)
    if ref_key not in _ref_trees:
        seed = tmp_path_factory.mktemp("matrix-seed") / "r"
        shutil.copytree(_repo_seed, seed, symlinks=True, ignore=shutil.ignore_patterns("*.lock"))
        _matrix_setup(seed, record, outcome)
        reference = tmp_path / "reference"
        shutil.copytree(seed, reference, symlinks=True, ignore=shutil.ignore_patterns("*.lock"))
        args_ref = ("--with", _report(reference), *extra, "--commit")
        r = _seam(reference, tmp_path, {"seam": "S1"}, *args_ref)
        assert r.returncode == (0 if outcome == "passes" else 1), r.stdout + r.stderr
        tree = _git(reference, "rev-parse", "HEAD^{tree}") if outcome == "passes" else None
        _ref_trees[ref_key] = (seed, tree)
    seed, tree = _ref_trees[ref_key]
    repo = tmp_path / "r"
    shutil.copytree(seed, repo, symlinks=True, ignore=shutil.ignore_patterns("*.lock"))
    args = ("--with", _report(repo), *extra, "--commit")
    old = _head(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "actions": _mutation(rel, mutation)}, *args)
    _fired(r, "S1")
    if r.returncode == 0:
        assert tree is not None, "a refused run became a pass:\n" + r.stdout + r.stderr
        assert _git(repo, "rev-parse", "HEAD^{tree}") == tree, (
            "another tree published:\n" + _git(repo, "diff", "--stat", tree, "HEAD^{tree}") + r.stderr)
    else:
        assert r.returncode == 1, r.stdout + r.stderr
        assert _head(repo) == old


# I12 — object readers read objects only: one answer per tree, no path of the worktree

def test_the_journal_dir_reader_gives_one_answer_per_tree(repo):
    """I12, R2 repro (plan review R2): `_journal_dir_at` asked `_repo_rel` about the live
    worktree, so one fixed tree gave 1 → 0 → 1 records while the directory was swapped for
    a symlink and back."""
    jdir = repo / "docs/journal"
    jdir.mkdir(parents=True)
    (jdir / "2026-10-01.md").write_text("# 2026-10-01\n\n" + _review("widget", 1) + "\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: a journal of its own")
    head = _head(repo)
    with _scripts(repo) as (_at, ev):
        def read():
            if hasattr(ev, "_records_at"):
                return ev._records_at(repo, head, ("journal",), "docs/journal")
            return ev._journal_dir_at(repo, head, jdir)
        first = read()
        jdir.rename(repo / "docs/journal-moved")
        jdir.symlink_to("journal-moved", target_is_directory=True)
        second = read()
        jdir.unlink()
        (repo / "docs/journal-moved").rename(jdir)
        third = read()
    assert first == second == third and len(first) == 1, (first, second, third)


def test_object_readers_touch_no_worktree_path(repo, monkeypatch):
    """I12: while `_records_at`, `_plan(snapshot=)`, `round_ids`/`_texts(records=)` and
    `gather(snapshot=)` run, no lstat/stat/realpath and no Path query or read below the root."""
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, PLAN_FILE, _CAUSED, commit="docs: the cause")
    report = _report(repo)
    base, head = _range(repo)
    root = repo.resolve()
    with _scripts(repo) as (at, ev):
        jdir = root / ".process-work/journal"
        snap = ev.snapshot(root, root / SHARD, [root / report], jdir)
        touched = []
        code = str(root / "scripts") + os.sep  # late imports load code there — no record

        def guard(name, orig):
            def checked(p, *a, **k):
                try:
                    at_p = os.path.abspath(os.fspath(p))
                    inside = (at_p.startswith(str(root) + os.sep)
                              and not (at_p + os.sep).startswith(code))
                except TypeError:
                    inside = False
                if inside:
                    touched.append((name, str(p)))
                return orig(p, *a, **k)
            return checked
        for name in ("lstat", "stat"):
            monkeypatch.setattr(os, name, guard("os." + name, getattr(os, name)))
        monkeypatch.setattr(os.path, "realpath", guard("os.path.realpath", os.path.realpath))
        for meth in ("exists", "is_file", "is_symlink", "resolve", "read_text", "read_bytes"):
            monkeypatch.setattr(Path, meth, guard("Path." + meth, getattr(Path, meth)))
        ids = {"widget", "7"}
        assert ev._records_at(root, snap.E, ev.RECORD_KINDS, snap.jrel) is not None
        ev._plan(root, ids, head, snapshot=snap)
        assert at.round_ids(argparse.Namespace(work="widget"), root, records=snap.records_T0) >= ids
        at._texts(root, jdir, records=snap.records_T0)
        ev.gather(root, work="widget", ids=ids, tier=2, verdict="pass",
                  independence="bundle,non-implementing", plan_review=False, model="claude-opus-5",
                  base=base, head=head, reports=[root / report], blocks=[(1, _review("widget", 1))],
                  snapshot=snap)
        monkeypatch.undo()
    assert touched == [], touched


TREE_LINKS = {
    # (the path committed as a symlink, the kinds asked, the journal directory)
    "spec plan": ("specs/widget/plan.md", ("spec-plan",), ".process-work/journal"),
    "active plan": (".process-work/plans/x.md", ("plan",), ".process-work/journal"),
    "journal shard": (".process-work/journal/x.md", ("journal",), ".process-work/journal"),
    "journal dir": ("docs/journal", ("journal",), "docs/journal"),
}


def _commit_link(repo, rel):
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).symlink_to(os.path.relpath(repo / "widget.py", (repo / rel).parent))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"a symlink at {rel}")
    assert _mode(repo, rel) == "120000"


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
@pytest.mark.parametrize("case", list(TREE_LINKS))
def test_a_symlink_entry_in_the_tree_is_refused(repo, case):
    """I12/§10: a 120000 entry as a record, or as the journal directory itself, is no record
    and no empty home — the reader answers None (unknown), and attest refuses."""
    rel, kinds, jrel = TREE_LINKS[case]
    _commit_link(repo, rel)
    head = _head(repo)
    r = _pass(repo, *(("--journal-dir", jrel) if jrel != ".process-work/journal" else ()))
    assert r.returncode == 1, r.stdout + r.stderr
    with _scripts(repo) as (_at, ev):
        assert ev._records_at(repo, head, kinds, jrel) is None


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_symlink_beside_a_plan_is_no_refusal(repo):
    """I12-Minor (§10): a committed symlink beside a plan (`specs/other/assets`) or among the
    reports is neither a record nor on the way to one — the same outcome as without it."""
    (repo / "specs/other").mkdir(parents=True)
    (repo / "specs/other/plan.md").write_text("# Other\n\ntier: 2\n")
    (repo / "specs/other/assets").symlink_to("../../widget.py")
    (repo / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    (repo / ".process-work/reviews/link.md").symlink_to("../../widget.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: links beside the records")
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stdout + r.stderr


def test_counter_and_evidence_read_one_record_set(repo, tmp_path):
    """I12/§9: the round counter and the evidence read one record set per tree — `_records_at`
    runs once per tree, never once per reader."""
    _blocked_and_caused(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "count_records_at": True}, "--with", _report(repo),
              "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    reads = Counter(ln.split()[1] for ln in r.stderr.splitlines() if ln.startswith("RECORDS-AT "))
    assert reads and set(reads.values()) == {1}, reads


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="reads dir_fd paths from /proc")
def test_attest_removes_no_name_in_the_worktree(repo, tmp_path):
    """I13′: attest removes no name in the worktree but its own `index.lock` (or renames it
    onto the index). The private index lived in `.process-work/tmp/` and was removed there."""
    _blocked_and_caused(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "forbid_unlink": True}, "--with", _report(repo), "--commit")
    _fired(r, "S1")
    assert "REMOVES" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stdout + r.stderr


# Leser nach Archiv-Commit (§10): the archive is a commit of its own after the attestation

def test_a_second_lens_after_a_separate_archive_commit(repo):
    """Lens 1 attests with `--with <plan>`, the plan is moved by its own `git mv` commit,
    lens 2 attests the same head: the archive changes no reader's decision."""
    _append(repo, PLAN_FILE, "DECISION 2026-10-24 agent: rides with the first lens")
    base, head = _range(repo)
    r = _attest(repo, "--with", _report(repo), "--with", PLAN_FILE, "--commit")
    assert r.returncode == 0, r.stderr
    dest = ".process-work/plans/archive/2026-10-14-widget.md"
    (repo / dest).parent.mkdir(parents=True, exist_ok=True)
    _git(repo, "mv", PLAN_FILE, dest)
    _git(repo, "commit", "-q", "-m", "docs: archive the plan")
    cmd = [sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget", "--tier", "2",
           "--reviewer", "second-lens", "--model", "claude-opus-5",
           "--independence", "bundle,non-implementing", "--verdict", "pass", "--base", base,
           "--head", head, "--with", _report(repo), "--commit", "."]
    r = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# Sweep (§9): the same class at the remaining path reads

@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_with_path_swapped_for_a_symlink_after_the_snapshot_is_still_checked(repo, tmp_path):
    """`with_problems` skipped a symlink (`continue`), so a source file swapped for one after
    the snapshot rode the commit unchecked. The check is lexical on the snapshot's paths."""
    (repo / "src").mkdir()
    (repo / "src/x.py").write_text("X = 1\n")
    old = _head(repo)
    r = _seam(repo, tmp_path, {"seam": "S1", "actions": [["symlink", "src/x.py", "../widget.py"]]},
              "--with", _report(repo), "--with", "src/x.py", "--commit")
    _fired(r, "S1")
    assert r.returncode == 1 and "src/x.py" in r.stderr, r.stdout + r.stderr
    assert _head(repo) == old
    assert "src/x.py" not in _git(repo, "ls-tree", "-r", "--name-only", "HEAD")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_the_private_index_never_lies_in_the_worktree(repo, tmp_path):
    """The private index was made under `.process-work/tmp/` — through a symlink there, in a
    directory outside the repository. It lives in `tempfile.mkdtemp()`."""
    outside = tmp_path / "outside-tmp"
    outside.mkdir()
    tmp = repo / ".process-work/tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.symlink_to(outside, target_is_directory=True)
    mtime = outside.stat().st_mtime_ns
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0, r.stdout + r.stderr
    assert list(outside.iterdir()) == [] and outside.stat().st_mtime_ns == mtime


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
@pytest.mark.parametrize("swap", ["reports dir", "report file"])
def test_reports_are_chosen_by_their_snapshot_path(repo, tmp_path, swap):
    """`gather` chose reports by `p.resolve()`: the reports directory or the report swapped
    for a symlink after the snapshot changed the report set (a report resolving out of the
    reports' home was no report). The choice is lexical on the snapshot."""
    report = _report(repo)
    action = (["dir-symlink", ".process-work/reviews"] if swap == "reports dir"
              else ["symlink", report, "../../widget.py"])
    r = _seam(repo, tmp_path, {"seam": "S1", "actions": [action]}, "--with", report, "--commit")
    _fired(r, "S1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert report in _git(repo, "show", "--name-only", "--format=", "HEAD")


# --- refute v2.86: JSX and Playwright --------------------------------------------------

JSX_SKIPPED = """import { render } from "x";
describe.skip("list", () => {
  it("first", () => {
    render(<><A x={1} />{list.map((i) => <B k={i} />)}</>);
    render(<p>Don't <span>stop</span></p>);
  });
  it("later", () => {
    expect(1).toBe(1);
  });
});
describe("aktiv", () => {
  it("läuft wirklich", () => {
    render(<Item key={1} />);
  });
});
"""


def test_jsx_inside_a_skipped_suite_keeps_its_tests_skipped_and_later_ones_active(ev_mod):
    mod, _out = ev_mod
    assert mod._other_status(JSX_SKIPPED, "web/a.test.tsx", "later", mod.DEFAULTS)  # inside: skipped
    assert mod._other_status(JSX_SKIPPED, "web/a.test.tsx", "läuft wirklich", mod.DEFAULTS) is None


def test_a_playwright_skipped_suite_is_skipped(ev_mod):
    mod, _out = ev_mod
    text = 'import { test } from "@playwright/test";\ntest.describe.skip("x", () => {\n  test("works", async () => {});\n});\n'
    for form in (text, text.replace(".skip(", ".fixme(")):
        got = mod._other_status(form, "e2e/a.spec.ts", "works", mod.DEFAULTS)
        assert got and "skip" in got, (form, got)


# --- v2.93 I4.7: a registry ref `<Story-ID>#AC<n>` is no criterion of the work ---

def test_a_registry_item_ref_is_no_criterion_of_the_plan(ev_mod):
    """Kenni #2922 AC-5: `NAV-US-003#AC19` matched `AC_ID` behind its `#` and became a
    criterion of the work; `ac_key` made it collide with an own `AC-19` as well."""
    mod, _out = ev_mod
    req, foreign = mod.required_criteria, mod.foreign_criteria
    plan = "issue: #7\n\nSiehe NAV-US-003#AC19.\n\n- AC-1: When x, y shall z.\n- AC-2: When a, b shall c.\n"
    assert req(plan, "") == {"1", "2"} and foreign(plan, "") == set()
    # the spec's ref is no criterion either
    assert req(plan, "# Spec\nAus NAV-US-003#AC19 und CLI-US-12#AC3.\n") == {"1", "2"}
    # Wächter: an own AC-19 beside the ref stays required, so does a bare AC19
    assert req(plan + "- AC-19: When p, q shall r.\n", "") == {"1", "2", "19"}
    assert req(plan + "AC19 matters here.\n", "") == {"1", "2", "19"}
    assert req("issue: #7\n", "- AC19: When x, y shall z.\nSee NAV-US-003#AC19.\n") == {"19"}
    # Wächter: a URL anchor without a story id in front is no registry ref
    assert req("issue: #7\nSee https://example.com/spec#AC4.\n", "") == {"4"}
    # refute v2.93: ids without a hyphen or in lower case, and a list form, are refs too
    for ref in ("US12#AC3", "nav-us-003#AC3", "STORY-0001#AC2,AC3", "STORY-0001#AC2, AC3"):
        assert req(f"issue: #7\nSiehe {ref}.\n- AC-1: When x, y shall z.\n", "") == {"1"}, ref
    assert req("issue: #7\nSee docs/x.md#AC4.\n", "") == {"4"}  # Wächter: a file anchor


# --- #423: registry shorthand, loop titles, backticked titles (Kenni #2917, #2918) ---

def test_423_shorthand_after_a_qualified_item_is_a_registry_ref(ev_mod):
    """Kenni #2918: `` `NAV-US-001#AC4`, `#AC5` `` and `NAV-US-001#AC41/AC73` made AC5 and AC73
    criteria of the work. A free-standing `#AC4` may be a Markdown anchor: it stays."""
    mod, _out = ev_mod
    req = mod.required_criteria
    own = "\n- AC-1: When x, y shall z.\n"
    for prose in ("Der Fokus bleibt (`NAV-US-001#AC4`, `#AC5`).",
                  "Siehe NAV-US-001#AC4, #AC5.",
                  "Die Leiste (NAV-US-001#AC41/AC73) bleibt.",
                  "Siehe `NAV-US-001#AC41`/AC73 und NAV-US-001#AC2, AC3."):
        assert req(f"issue: #7\n{prose}{own}", "") == {"1"}, prose
    # a free-standing `#AC4` is read as before
    assert req(f"issue: #7\nSiehe `#AC4`.{own}", "") == {"1", "4"}
    # a slash after a file anchor is no continuation of a story ref
    assert req(f"issue: #7\nSee docs/x.md#AC4/AC5.{own}", "") == {"1", "4", "5"}


KENNI_2917 = """issue: #2917

## Kontext

Die Serifen-Titel gehören zu DOC-US-003#AC159; der Editor ist
nicht durch AC160 allein beschrieben, und die Leiste bleibt AC41/AC73.

- AC-1: When a document opens, the title shall use the serif face.
"""


def test_423_a_bare_item_id_of_a_named_story_asks_to_be_qualified(ev_mod):
    """Kenni #2917: "nicht durch AC160 allein beschrieben" and "AC41/AC73" demanded report lines
    for criteria the issue does not have. Read against the registry, such an id is an item of
    a story the plan names: attest asks to qualify it, naming the line, and no longer asks for a
    report line."""
    mod, _out = ev_mod
    items = {"DOC-US-003": {"AC41", "AC159", "AC160"}, "NAV-US-001": {"AC73"}}
    got = mod.unqualified_items(KENNI_2917, "", items)
    assert [(u.key, u.line, u.where, u.stories) for u in got] == [
        ("160", 6, "plan", ("DOC-US-003",)), ("41", 6, "plan", ("DOC-US-003",))]
    # AC73 belongs to a story the plan does not name: it stays a criterion, as before
    assert mod.required_criteria(KENNI_2917, "", items) == {"1", "73"}
    # without a registry, or without an item of a named story: unchanged
    assert mod.unqualified_items(KENNI_2917, "", None) == []
    assert mod.required_criteria(KENNI_2917, "") == {"1", "41", "73", "160"}
    assert mod.unqualified_items(KENNI_2917, "", {"DOC-US-003": {"AC159"}}) == []
    # a plan that declares the id itself binds the mention to its own criterion (r3 M4)
    own = KENNI_2917 + "- AC-160: When the editor closes, it shall save.\n"
    assert mod.unqualified_items(own, "", items) == [u for u in got if u.key == "41"]
    assert "160" in mod.required_criteria(own, "", items)
    # a declaration line `- AC19: …` is never resolved away (r2 B1)
    decl = "issue: #7\nSiehe NAV-US-003#AC18.\n\n- AC19: When x, y shall z.\n"
    assert mod.unqualified_items(decl, "", {"NAV-US-003": {"AC19"}}) == []
    assert mod.required_criteria(decl, "", {"NAV-US-003": {"AC19"}}) == {"19"}
    # the spec: its declaration counts, its bare mention asks too, with the spec's line
    assert mod.unqualified_items("issue: #7\n", "- AC19: When x, y shall z.\nSee NAV-US-003#AC19.\n",
                                 {"NAV-US-003": {"AC19"}}) == []
    spec = [(u.key, u.line, u.where) for u in mod.unqualified_items(
        "issue: #7\nSee NAV-US-003#AC18.\n- AC-1: When x, y shall z.\n", "# Spec\n\nAC19 too.\n",
        {"NAV-US-003": {"AC18", "AC19"}})]
    assert spec == [("19", 3, "spec")]


def test_423_the_refusal_names_the_files_own_line(ev_mod):
    """The criteria are read from `readable(plan)` — fences and HTML comments dropped; the
    refusal names the line in the file."""
    mod, _out = ev_mod
    text = "issue: #7\n```\nAC19 quoted\n```\n<!--\nhidden\n-->\nSiehe NAV-US-003#AC18.\nAC19 hier.\n"
    got = mod.unqualified_items(mod.readable(text), "", {"NAV-US-003": {"AC19"}})
    assert [u.key for u in got] == ["19"] and mod._source_line(text, got[0].line) == 9


def test_423_a_story_resolves_its_items_and_its_retired_ids(ev_mod):
    mod, _out = ev_mod
    from types import SimpleNamespace
    stories = [SimpleNamespace(data={"id": "DOC-US-003", "acceptance": [{"id": "AC159", "text": "a"}],
                                     "retired": [{"id": "AC160"}]}),
               SimpleNamespace(data=None), SimpleNamespace(data={"acceptance": []})]
    assert mod.registry_items(stories) == {"DOC-US-003": {"AC159", "AC160"}}


def test_423_the_registry_guard_twin_refuses_a_bare_item_with_its_line(ev_mod):
    """Twin of the guard in `test_a_registry_item_ref_is_no_criterion_of_the_plan`: there, without a
    registry, a bare AC19 beside `NAV-US-003#AC19` stays required (fail closed). With a registry
    holding NAV-US-003's AC19 it is a mention to qualify — still fail closed, now with its line."""
    mod, _out = ev_mod
    plan = "issue: #7\n\nSiehe NAV-US-003#AC19.\n\n- AC-1: When x, y shall z.\n- AC-2: When a, b shall c.\n"
    bare = plan + "AC19 matters here.\n"
    items = {"NAV-US-003": {"AC19"}}
    assert mod.required_criteria(bare, "") == {"1", "2", "19"}
    assert [(u.key, u.line) for u in mod.unqualified_items(bare, "", items)] == [("19", 7)]
    assert mod.required_criteria(bare, "", items) == {"1", "2"}
    # an own AC-19 beside it: no refusal, the criterion stays
    own = bare + "- AC-19: When p, q shall r.\n"
    assert mod.unqualified_items(own, "", items) == []
    assert mod.required_criteria(own, "", items) == {"1", "2", "19"}
    ev = mod.Evidence(**{**OK_CODE, "plan_unqualified": (("19", "p.md", 7, ("NAV-US-003",)),)})
    assert mod.decide(ev) == ["p.md: qualify `AC19` as `NAV-US-003#AC19` (line 7) — the feature "
                              "registry holds AC19 in NAV-US-003, so a bare `AC19` is no criterion "
                              "of the work; if it is the work's own, declare it (`- AC-19: …`)"]


KENNI_THEMES = """import { test, expect } from "@playwright/test";

const THEMES = ["light", "dark"] as const;

for (const theme of THEMES) test(`Titel (${theme})`, async ({ page }) => {
  await expect(page.locator("h1")).toBeVisible();
});
"""


@pytest.mark.parametrize("text,name,expected", [
    (KENNI_THEMES, "Titel (dark)", None),
    (KENNI_THEMES, "Titel ()", "declares no test"),
    (KENNI_THEMES, "Titel (dark) extra", "declares no test"),
    (KENNI_THEMES.replace("test(`", "test.skip(`"), "Titel (dark)", "skip"),
    # only `${…}` is a placeholder outside `.each`: `%d`/`%s` stay literal
    ("test(`count %d of ${n}`, () => {})\n", "count %d of 2", None),
    ("test(`count %d of ${n}`, () => {})\n", "count 1 of 2", "declares no test"),
    ("test(`row %s`, () => {})\n", "row a", "declares no test"),
    # a quoted string's `${…}` is literal text, not a placeholder
    ('test("Titel (${theme})", () => {})\n', "Titel (dark)", "declares no test"),
    ('test("Titel (${theme})", () => {})\n', "Titel (${theme})", None),
], ids=["loop", "empty piece", "substring", "skipped loop", "%d literal", "%d no placeholder",
        "%s no placeholder", "quoted ${}", "quoted ${} literal"])
def test_423_a_template_literal_title_matches_like_an_each_title(ev_mod, text, name, expected):
    """Kenni #2917: `for (const theme of THEMES) test(`Titel (${theme})`, …)` was "declares no test"."""
    mod, _out = ev_mod
    got = mod._other_status(text, "e2e/theme.spec.ts", name, mod.DEFAULTS)
    assert (got is None) if expected is None else (got and expected in got), got


def test_423_a_backticked_title_names_a_test(ev_mod):
    """Kenni #2917: ``AC-2: path::`Titel` `` was "names no `<path>::<test>`"; a title's own
    parentheses are its own, and an `unproven` inside it is no verdict."""
    mod, _out = ev_mod
    assert mod.claimed_tests("e2e/theme.spec.ts::`Titel`") == [("e2e/theme.spec.ts", "Titel")]
    assert mod.claimed_tests("e2e/theme.spec.ts::`Titel (dark)` (beide Themes)") == [
        ("e2e/theme.spec.ts", "Titel (dark)")]
    assert mod.claimed_tests("e2e/a.spec.ts::`x, y`, e2e/b.spec.ts::`z`") == [
        ("e2e/a.spec.ts", "x, y"), ("e2e/b.spec.ts", "z")]
    assert mod.claimed_tests("`tests/a.py::test_x`") == [("tests/a.py", "test_x")]
    key = ("e2e/a.spec.ts", "marks unproven rows")
    ev = mod.Evidence(**{**OK_CODE, "claims": {"1": ["e2e/a.spec.ts::`marks unproven rows`"]},
                         "test_status": {key: None}})
    assert mod.decide(ev) == []


def test_423_the_two_item_patterns_have_their_own_names(ev_mod):
    """`_ITEM` named both the registry item id and a report's test reference."""
    mod, _out = ev_mod
    src = Path(mod.__file__).read_text(encoding="utf-8")
    assert src.count("\n_ITEM = ") == 1 and isinstance(mod._ITEM, type(mod._ITEM_ANY))


def _work_repo(render, path, *, registry: bool, plan: str):
    out = render(path, {"project_name": "d", "modules": {"feature_registry": registry}})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "config", "commit.gpgsign", "false")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "7-widget")
    reg = out / "docs/process/feature-registry"
    reg.mkdir(parents=True, exist_ok=True)
    (reg / "NAV-US-003.json").write_text(json.dumps(
        {"id": "NAV-US-003", "title": "t", "story": "s",
         "acceptance": [{"id": "AC18", "text": "a"}, {"id": "AC19", "text": "b"}],
         "tests": ["tests/test_widget.py::test_widget"]}) + "\n")
    (out / ".process-work/plans").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/plans/2026-10-14-widget.md").write_text(plan)
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text(TEST)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    return out


def test_423_attest_refuses_a_bare_item_of_a_named_story_end_to_end(render, tmp_path):
    """The twin through attest.py: the registry at E holds NAV-US-003's AC19; the plan names
    the story and writes a bare AC19 — attest asks to qualify it (line 13 of the plan), not
    for a report line. Without the module the old refusal stands."""
    plan = PLAN + "\nSiehe NAV-US-003#AC18.\n\nAC19 bleibt.\n"
    on = _work_repo(render, tmp_path / "on", registry=True, plan=plan)
    off = _work_repo(render, tmp_path / "off", registry=False, plan=plan)
    r_on, r_off = _attest(on, "--with", _report(on)), _attest(off, "--with", _report(off))
    assert r_on.returncode == 1, r_on.stderr
    assert "qualify `AC19` as `NAV-US-003#AC19` (line 13)" in r_on.stderr, r_on.stderr
    assert "AC-19 has no line" not in r_on.stderr
    assert r_off.returncode == 1 and "AC-19 has no line in the report" in r_off.stderr, r_off.stderr
    assert "qualify" not in r_off.stderr
    # qualified, the pass goes through
    (on / ".process-work/plans/2026-10-14-widget.md").write_text(plan.replace("AC19 bleibt", "NAV-US-003#AC19 bleibt"))
    _git(on, "commit", "-qam", "docs: qualify")
    assert _attest(on, "--with", _report(on)).returncode == 0


def test_423_a_loop_title_proves_its_criterion_end_to_end(repo):
    """Kenni #2917 through attest.py: the loop's title, named with backticks, proves AC-1."""
    (repo / "tests/theme.spec.ts").write_text(KENNI_THEMES)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "test: themes")
    r = _attest(repo, "--with", _report(repo, "- AC-1: tests/theme.spec.ts::`Titel (dark)`\n"))
    assert r.returncode == 0, r.stderr


def test_p18_js_skip_in_string_literal_allowed_while_real_skip_and_rust_lifetime_refused(ev_mod):
    """P1.8: `_other_status` applies `_code_only()` to JS/TS only (preserving linebreaks and
    executable `${...}` interpolations), so a string literal naming `it.skip` does not
    false-positive, a real JS `it.skip` or `${this.skip()}` still refuses, lone `\\r`/`\\x0c`
    never crashes, and a Rust test with lifetime `'a` followed by `todo!()` stays fail-closed."""
    mod, _out = ev_mod
    js_string = 'it("detects skip marker", () => {\n  expect(sample).toContain("it.skip");\n});\n'
    js_real = 'it.skip("skipped test", () => {\n  expect(1).toBe(1);\n});\n'
    js_tmpl_exec = 'it("tmpl exec", () => {\n  const x = `${this.skip()}`;\n  expect(x).toBeDefined();\n});\n'
    js_cr = 'it("cr test", () => {\n  const s = "a\rb\x0cc";\n  expect(s).toBeTruthy();\n});\n'
    rust_lifetime = "#[test]\nfn parses_ref() {\n    let _s: &'a str = x;\n    todo!();\n}\n"
    assert mod._other_status(js_string, "web/a.test.ts", "detects skip marker", mod.DEFAULTS) is None
    assert mod._other_status(js_real, "web/a.test.ts", "skipped test", mod.DEFAULTS) is not None
    assert mod._other_status(js_tmpl_exec, "web/a.test.ts", "tmpl exec", mod.DEFAULTS) is not None
    assert mod._other_status(js_cr, "web/a.test.ts", "cr test", mod.DEFAULTS) is None
    assert mod._other_status(rust_lifetime, "src/lib.rs", "parses_ref", mod.DEFAULTS) is not None


def test_plan_names_gate_code_ignores_explicit_negations(ev_mod):
    """P10.3: explicit negations in the same clause (`does not touch Makefile`,
    `no changes to Makefile`, `outside Makefile`, `leaves Makefile untouched`) do not
    false-trigger gate-code detection, while affirmative mentions and follow-up
    affirmative clauses still trigger."""
    mod, _out = ev_mod
    names = mod.plan_names_gate_code
    assert not names("This plan does not touch Makefile or `scripts/process/check_review.py`.")
    assert not names("This plan does not touch `scripts/process/check_review.py` or `Makefile`.")
    assert not names("Scope: frontend only (no changes to `Makefile`).")
    assert not names("All work stays outside `Makefile` and `.githooks/pre-push`.")
    assert not names("We leave Makefile untouched.")
    assert names("This change leaves Makefile with a new target.")
    assert names("Does not touch tests, but edits Makefile.")
    assert names("No changes to docs; update scripts/process/attest.py.")
    assert names("Edit the Makefile target.")


