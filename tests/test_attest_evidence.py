"""#225: a Tier 2+ pass shows its evidence before attest.py writes it —
cross-model or a reasoned single-family, a refute for gate code, one test per
acceptance criterion, a plan reviewer not below the plan session's class, and
the plan's own lines committed before the attested head."""
import datetime as dt
import hashlib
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
FULL_CODE = {**OK_CODE, "gate_code": True, "refute": True}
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
    ("R fix streak 3 without root cause", FULL_CODE, {"fix_streak": 3}, "has no ROOT-CAUSE line"),
    ("R fix streak 2 owes nothing", FULL_CODE, {"fix_streak": 2}, None),
    ("R fix streak 3 with root cause", FULL_CODE, {"fix_streak": 3, "root_cause": True}, None),
    ("R fix streak 3 skipped", FULL_CODE, {"fix_streak": 3, "skips": frozenset({"root-cause"})}, None),
    ("R fix streak unknown", FULL_CODE, {"fix_streak": None}, "fix commits"),
    ("R fix streak unknown, root cause there", FULL_CODE, {"fix_streak": None, "root_cause": True}, None),
    ("R a project's extra row", OK_CODE,
     {"records": ({"kind": "refute", "when": {"tier_from": 2}},)}, "has no REFUTE line"),
    # v2.77: per blocked code round the branch adds, a class test; from the second, a REPLAN
    ("R one blocked round, class test there", OK_CODE, {"blocked_rounds": 1}, None),
    ("R one blocked round owes no REPLAN", OK_CODE, {"blocked_rounds": 1, "replan_open": (1,)}, None),
    ("R blocked round without class test", FULL_CODE,
     {"blocked_rounds": 1, "class_test_open": ("1 (no ROOT-CAUSE line)",)}, "round(s) 1 (no ROOT-CAUSE line)"),
    ("R class test skipped", FULL_CODE,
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
    # T5 (AC-10): the reviewer's own REFUTE in its report is no separate refute, on every route
    ("A report refute, cross-model, tier 2", OK_CODE,
     {"gate_code": True, "report_refute": True, "cross_model": True}, "has no REFUTE line"),
    ("A report refute beside the plan's rated record", OK_CODE,
     {"gate_code": True, "report_refute": True, "cross_model": True, "refute": True}, None),
    ("A report refute without cross-model", OK_CODE, {"gate_code": True, "report_refute": True},
     "has no REFUTE line"),
    ("A report refute at tier 3", OK_CODE,
     {"tier": 3, "gate_code": True, "report_refute": True, "cross_model": True}, "has no REFUTE line"),
    ("C no report", FULL_CODE, {"has_reports": False}, "without its review report"),
    ("C skipped trace", FULL_CODE, {"has_reports": False, "skips": frozenset({"ac-trace"})}, None),
    ("C plan names no AC", FULL_CODE, {"plan_acs": frozenset()}, "names no acceptance criterion"),
    ("C criterion without line", FULL_CODE, {"plan_acs": frozenset({"1", "2"})}, "AC-2 has no line"),
    ("C unproven", FULL_CODE, {"claims": {"1": ["unproven"]}}, "AC-1 is unproven"),
    ("C unproven after a test", FULL_CODE, {"claims": {"1": ["tests/t.py::test_a (unproven: x)"]}},
     "AC-1 is unproven"),
    ("C no path::test", FULL_CODE, {"claims": {"1": ["covered by the suite"]}}, "names no"),
    ("C test off at head", FULL_CODE, {"test_status": {("tests/t.py", "test_a"): "is marked skip"}},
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
    ("C a test named unproven is a test", FULL_CODE,
     {"claims": {"1": ["tests/t.py::test_ac_unproven_blocks"]},
      "test_status": {("tests/t.py", "test_ac_unproven_blocks"): None}}, None),
    ("C a heading plus its test line", FULL_CODE,
     {"claims": {"1": ["the widget answers 42", "tests/t.py::test_a"]}}, None),
    ("C ids are text", FULL_CODE, {"plan_acs": frozenset({"B1"}), "claims": {"B1": ["tests/t.py::test_a"]}}, None),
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
    ("imported mark", "from pytest import mark as m\n@m.xfail\ndef test_a():\n    pass\n", "test_a", "marked to skip"),
    ("docstring says skip", '"""We skip nothing here."""\ndef test_a():\n    pass\n', "test_a", None),
    ("body skip", "import pytest\ndef test_a():\n    pytest.skip('x')\n", "test_a", "skips in its body"),
    ("last def wins", "import pytest\ndef test_a():\n    pass\n@pytest.mark.skip\ndef test_a():\n    pass\n",
     "test_a", "marked to skip"),
    ("custom mark is fine", "import pytest\n@pytest.mark.slow\ndef test_a():\n    pass\n", "test_a", None),
    ("class method", "class TestK:\n    def test_a(self):\n        pass\n", "TestK::test_a", None),
    ("skipped class", "import pytest\n@pytest.mark.skip\nclass TestK:\n    def test_a(self):\n        pass\n",
     "TestK::test_a", "marked to skip"),
    ("data says --skip", "import pytest\n@pytest.mark.parametrize('f', ['--skip', '--run'])\n"
     "def test_a(f):\n    pass\n", "test_a", None),
    ("skipTest", "import unittest\nclass TestK(unittest.TestCase):\n    def test_a(self):\n"
     "        self.skipTest('later')\n", "TestK::test_a", "skips in its body"),
    ("raise SkipTest", "from unittest import SkipTest\ndef test_a():\n    raise SkipTest('x')\n",
     "test_a", "skips in its body"),
    ("unittest.skip", "import unittest\nclass TestK(unittest.TestCase):\n    @unittest.skip('x')\n"
     "    def test_a(self):\n        pass\n", "TestK::test_a", "marked to skip"),
    ("uncollected class", "class Widget:\n    def test_a(self):\n        pass\n", "Widget::test_a",
     "no class pytest collects"),
    ("TestCase of any name", "import unittest\nclass Widget(unittest.TestCase):\n    def test_a(self):\n"
     "        pass\n", "Widget::test_a", None),
    ("inherited test", "class TestBase:\n    def test_x(self):\n        assert True\n"
     "class TestB(TestBase):\n    pass\n", "TestB::test_x", None),
    ("inherited from a skipped base", "import pytest\n@pytest.mark.skip\nclass TestBase:\n"
     "    def test_x(self):\n        assert True\nclass TestB(TestBase):\n    pass\n",
     "TestB::test_x", "skip"),
    ("class with __init__", "class TestA:\n    def __init__(self):\n        pass\n"
     "    def test_x(self):\n        assert True\n", "TestA::test_x", "no class pytest collects"),
    ("a TestCase by another name with __init__", "import unittest\nclass TestA(unittest.IsolatedAsyncioTestCase):\n"
     "    def __init__(self, *a):\n        super().__init__(*a)\n    async def test_x(self):\n        pass\n",
     "TestA::test_x", None),
    ("resolved in python's order", "import pytest\nclass Base1:\n    @pytest.mark.skip\n    def test_x(self):\n"
     "        pass\nclass A(Base1):\n    pass\nclass B:\n    def test_x(self):\n        pass\n"
     "class TestC(A, B):\n    pass\n", "TestC::test_x", "skip"),
    ("a diamond takes the later override", "class Base:\n    def test_x(self):\n        pass\n"
     "class A(Base):\n    pass\nclass B(Base):\n    @__import__('pytest').mark.skip\n    def test_x(self):\n"
     "        pass\nclass TestC(A, B):\n    pass\n", "TestC::test_x", "skip"),
    ("an inherited __init__", "class TestBase:\n    def __init__(self):\n        pass\n"
     "class TestB(TestBase):\n    def test_x(self):\n        pass\n", "TestB::test_x", "no class pytest collects"),
    ("a local mixin with __init__", "class Mixin:\n    pass\nclass TestA(Mixin):\n    def __init__(self):\n"
     "        pass\n    def test_x(self):\n        pass\n", "TestA::test_x", "no class pytest collects"),
    ("a dataclass", "from dataclasses import dataclass\n@dataclass\nclass TestA:\n    n: int = 1\n"
     "    def test_x(self):\n        pass\n", "TestA::test_x", "no class pytest collects"),
    ("an inherited test switched off", "class TestBase:\n    def test_x(self):\n        pass\n"
     "class TestB(TestBase):\n    test_x = None\n", "TestB::test_x", "has no test"),
    ("a skipped enclosing class", "import pytest\n@pytest.mark.skip\nclass TestOuter:\n    class TestInner:\n"
     "        def test_x(self):\n            pass\n", "TestOuter::TestInner::test_x", "skip"),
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
    ("ts comment", "web/a.spec.ts", "// shows the banner\n", "shows the banner", "declares no test"),
    ("ts substring", "web/w.test.ts", 'it("answers 42", () => {})\n', "answers 4", "declares no test"),
    ("vitest file", "web/a.vitest.ts", 'it("shows the banner", () => {})\n', "shows the banner", None),
    ("each %s", "web/a.test.ts", 'it.each([["ann"], ["bob"]])("logs in as %s", (u) => {})\n',
     "logs in as ann", None),
    ("it.skip.each", "web/a.test.ts", 'it.skip.each([[1]])("case %d", (n) => {})\n', "case 1", "skip"),
    ("rust src", "src/lib.rs", "#[test]\n#[ignore]\nfn parses_x() {}\n", "parses_x", "no test file"),
    ("rust ignored", "tests/parse.rs", "#[test]\n#[ignore]\nfn parses_x() {}\n", "parses_x", "skip"),
    ("rust #[test]", "tests/parse.rs", "#[test]\nfn parses_x() {}\n", "parses_x", None),
    ("xcode target", "ios/KenniTests/ChatTests.swift", "func testSend() {\n  XCTAssert(true)\n}\n",
     "testSend", None),
    ("xctskip in body", "KenniTests/ATests.swift", "func testA() throws {\n  throw XCTSkip(\"x\")\n}\n",
     "testA", "skip"),
    ("go t.Skip in body", "pkg/x_test.go", 'func TestX(t *testing.T) {\n\tt.Skip("later")\n}\n', "TestX", "skip"),
    ("kotlin @Test", "app/src/test/kotlin/WidgetTest.kt", "@Test\nfun answers() {}\n", "answers", None),
    ("rspec it do", "spec/login_spec.rb", 'it "logs in" do\n  expect(1).to eq 1\nend\n', "logs in", None),
    ("a called helper is no test", "web/a.test.ts", "it('other', async () => { await loginWorks(); });\n",
     "loginWorks", "declares no test"),
    ("an assigned call is no test", "app/src/test/java/LoginTest.java",
     "@Test\nvoid other() { var r = loginWorks(); }\n", "loginWorks", "declares no test"),
    ("a template literal outside a title", "web/a.test.ts",
     "it('saves', () => {\n  console.log(`user ${id} saved`);\n});\n", "user 42 saved", "declares no test"),
    ("a template title", "web/a.test.ts", "it(`user ${id} saved`, () => {});\n", "user 42 saved", None),
    ("go receiver", "pkg/x_test.go", "func (s *Suite) TestX() {\n\tx := 1\n}\n", "TestX", None),
    ("c# async Task", "tests/LoginTests.cs", "[Fact]\npublic async Task LoginWorks()\n{\n}\n",
     "LoginWorks", None),
    ("swift test with traits", "KenniTests/MathTests.swift", "@Test(.tags(.critical)) func addsTwo() {}\n",
     "addsTwo", None),
    ("qt test definition", "tests/tst_foo.cpp", "void TestFoo::addsTwo()\n{\n}\n", "addsTwo", None),
    ("a template title on its own line", "web/a.test.ts", "it(\n  `adds ${a}`,\n  () => {},\n);\n",
     "adds 2", None),
    ("a qualified annotation", "app/src/test/java/MathTest.java",
     "@org.junit.jupiter.api.Test void addsTwo() {}\n", "addsTwo", None),
    ("a display name with brackets", "app/src/test/java/MathTest.java",
     '@DisplayName("a (b)") @Test void addsTwo() {}\n', "addsTwo", None),
    ("c# theory with data", "tests/MathTests.cs", "[Theory, InlineData(1)] public void AddsTwo(int n) {}\n",
     "AddsTwo", None),
    ("rust tokio test", "tests/net.rs", "#[tokio::test] async fn connects() {}\n", "connects", None),
    ("a generic return type", "app/src/test/java/MathTest.java",
     "@Test\npublic List<String> addsTwo() { return null; }\n", "addsTwo", None),
    ("a returned call is no test", "tests/net.rs", "#[test]\nfn other() { return connects(); }\n",
     "connects", "declares no test"),
    ("a call in a condition is no test", "pkg/x_test.go",
     "func TestY(t *testing.T) {\n\tif ok := helperX(t); ok {}\n}\n", "helperX", "declares no test"),
    ("an arrow body is no test", "web/a.test.ts", "it('other', async () => loginWorks());\n",
     "loginWorks", "declares no test"),
    ("an expression body is no test", "tests/MathTests.cs", "[Fact] public void Sums() => CheckSum(1, 2);\n",
     "CheckSum", "declares no test"),
    ("a lambda body is no test", "app/src/test/java/MathTest.java",
     "@Test\nvoid sums() { assertAll(() -> checkSum(1)); }\n", "checkSum", "declares no test"),
    ("a try call is no test", "KenniTests/MathTests.swift", "@Test func sums() throws {\n  try addsTwo()\n}\n",
     "addsTwo", "declares no test"),
    ("a ruby variable is no annotation", "spec/calc_spec.rb", "@calc = Calc.new\nadds_two(@calc)\n",
     "adds_two", "declares no test"),
    ("a comment before the template title", "web/a.test.ts", "it(\n  // why\n  `adds ${n}`,\n  () => {},\n);\n",
     "adds 2", None),
    ("an each title", "web/a.test.ts", "test.each(cases)(`adds ${b}`, () => {});\n", "adds 2", None),
    ("a multi-line each table", "web/a.test.ts", "it.each([\n  [1],\n  [2],\n])(`adds ${n}`, () => {});\n",
     "adds 2", None),
    ("a focused test", "web/a.test.ts", "fit(`adds ${n}`, () => {});\n", "adds 2", None),
    ("a describe block is no test", "web/a.spec.ts", "test.describe('checkout', () => {});\n",
     "checkout", "declares no test"),
    ("a step is no test", "web/a.spec.ts", "await test.step(`pay ${n}`, async () => {});\n",
     "pay 2", "declares no test"),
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
    shutil.copytree(_rendered_git(False, {"project_name": "d", "modules": {"git_hooks": True}}, {}), out, symlinks=True)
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


def _attest(out, *extra, tier="2", independence="bundle,non-implementing,cross-model", plan_review=False,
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


def _risky_plan(repo, first, *, archive=False, risk="elevated"):
    work = "2026-10-14-widget"
    active = f".process-work/plans/{work}.md"
    rel = f".process-work/plans/archive/{work}.md" if archive else active
    rows = (first + "- AC-2: When closed, the widget shall stop.\n"
            "- AC-2: `tests/test_widget.py::test_widget`\n")
    seal = hashlib.sha256(rows.encode()).hexdigest()[:16]
    text = (f"# Widget\n\nissue: #7\ntier: 2\nrisk: {risk}\n\n"
            "## Owner examples\n\n- EX-1: Open the widget → The widget starts.\n"
            "- EX-2: Close the widget → The widget stops.\n\n## Acceptance criteria\n\n"
            f"<!-- form:criteria v1 seal={seal} -->\n{rows}<!-- /form:criteria -->\n")
    (repo / rel).parent.mkdir(exist_ok=True)
    if archive:
        (repo / active).unlink()
    (repo / rel).write_text(text)
    meta = repo / ".process-work/widget/ac-provenance.json"
    meta.parent.mkdir()
    meta.write_text(json.dumps({"work": "widget", "plan": active, "rows": {
        "AC-1": {"source": "EX-1", "confirmed": False, "verified": "named", "kind": "unit"},
        "AC-2": {"source": "EX-2", "confirmed": False, "verified": "present", "kind": "unit"},
    }}))
    _git(repo, "add", "-A")
    _git(repo, "add", "-f", str(meta))
    _git(repo, "commit", "-qm", "feat: bind widget requirements to owner examples")


@pytest.mark.parametrize("risk", ["critical", "elevated"])
def test_ex_mapped_to_struck_ac_is_unproven(repo, risk):
    _risky_plan(repo, "- AC-1: struck — The opening check moved.\n", risk=risk)
    report = _report(repo, "- AC-1: struck\n- AC-2: `tests/test_widget.py::test_widget`\n")
    r = _attest(repo, "--with", report)
    assert r.returncode == 0 and "ex-unproven" in r.stderr and "EX-1" in r.stderr, r.stderr
    assert "EX-2" not in r.stderr


def test_ex_mapped_to_test_only_in_worktree_is_unproven(repo):
    _risky_plan(repo, "- AC-1: When opened, the widget shall start.\n"
                "- AC-1: `tests/test_late.py::test_late`\n")
    (repo / "tests/test_late.py").write_text("def test_late():\n    assert True\n")
    report = _report(repo, "- AC-1: `tests/test_widget.py::test_widget`\n"
                     "- AC-2: `tests/test_widget.py::test_widget`\n")
    r = _attest(repo, "--with", report)
    assert r.returncode == 0 and "ex-unproven" in r.stderr and "EX-1" in r.stderr, r.stderr
    assert "EX-2" not in r.stderr


def test_active_ex_provenance_matches_archived_plan(repo):
    _risky_plan(repo, "- AC-1: When opened, the widget shall start.\n"
                "- AC-1: `tests/test_widget.py::test_widget`\n", archive=True)
    report = _report(repo, "- AC-1: `tests/test_widget.py::test_widget`\n"
                     "- AC-2: `tests/test_widget.py::test_widget`\n")
    r = _attest(repo, "--with", report)
    assert r.returncode == 0, r.stderr
    assert "ex-unproven" not in r.stderr


@pytest.mark.parametrize("rel,origin,expected", [
    (".process-work/plans/archive/2026/widget.md", ".process-work/plans/widget.md", []),
    ("specs/widget/plan.md", "specs/widget/plan.md", []),
    ("specs/widget/plan.md", ".process-work/plans/widget.md", ["EX-1"]),
    (".process-work/plans/archive/2026/widget.md", ".process-work/plans/other.md", ["EX-1"]),
])
def test_ex_mapping_respects_plan_locations(ev_mod, rel, origin, expected):
    ev, _ = ev_mod
    rows = ("- AC-1: When opened, the widget shall start.\n"
            "- AC-1: `tests/test_widget.py::test_widget`\n")
    seal = hashlib.sha256(rows.encode()).hexdigest()[:16]
    text = f"<!-- form:criteria v1 seal={seal} -->\n{rows}<!-- /form:criteria -->\n"
    read = {".process-work/widget/ac-provenance.json": json.dumps({
        "work": "widget", "plan": origin, "rows": {"AC-1": {"source": "EX-1"}},
    })}.get
    assert ev.unproven_examples(rel, "widget", text, ["EX-1"], read=read) == expected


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
    """#225: downstream, four of six missed majors in one night were tests that could not go
    red — a Tier 2+ pass names, per criterion, the test that goes red (review-checklist.md,
    "Full acceptance trace", keeps the reviewer's question; this holds the machine half)."""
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


def test_t5_the_reviewers_own_refute_is_no_separate_refute_on_the_form_path(repo):
    """AC-10: a cross-model Tier 2 pass on gate code whose review report carries its own REFUTE
    line still owes the separate refute; the plan's record, counted from the refuter's report
    the reviewer rated (`refute_rated.py`, `refute_line.py`), clears it."""
    (repo / "scripts/process/extra_gate.py").write_text("X = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: gate")
    own = _report(repo, "- AC-1: `tests/test_widget.py::test_widget`\n\n"
                        "REFUTE work=widget round=1: survives: one gate constant\n")
    r = _attest(repo, "--with", own)
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr
    refuter = repo / ".process-work/reviews/widget-refute-r1.md"
    refuter.write_text("SCENARIO 1 OWNER: HELD\nSCENARIO 2 FAIL-OPEN: CONFIRMED — a missing tool reads green\n"
                       "PATTERN: no common cause\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "review: refuter report")
    tools = repo / "scripts/process"
    r = subprocess.run([sys.executable, str(tools / "refute_rated.py"), str(refuter),
                        "--rate", "2 FAIL-OPEN: MAJOR NEW"], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    plan, rated = ".process-work/plans/2026-10-14-widget.md", r.stdout.strip()
    r = subprocess.run([sys.executable, str(tools / "refute_line.py"), rated, "--plan", plan,
                        "--work", "widget", "--summary", "the missing tool fails closed now"],
                       cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    # code review r2 (ruling 3): the record is bound to its rated file, which rides with it
    r = _attest(repo, "--with", own, "--with", plan)
    assert r.returncode == 1 and "has no REFUTE line" in r.stderr, r.stderr
    r = _attest(repo, "--with", own, "--with", plan, "--with", rated)
    assert r.returncode == 0, r.stderr
    # rated, then the gate code changes — its bytes, or only its file mode: attest refuses
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: refute record")
    gate = repo / "scripts/process/extra_gate.py"
    for change in ("mode", "content"):
        if change == "mode":
            gate.chmod(0o755)
        else:
            gate.chmod(0o644)
            gate.write_text("X = 2\n")
        _git(repo, "commit", "-q", "-am", f"fix: gate {change}")
        r = _attest(repo, "--with", own)
        assert r.returncode == 1 and "has no REFUTE line" in r.stderr, (change, r.stderr)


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


def test_a_question_id_owner_line_backs_no_owner_decision(repo):
    """Q (T7): an owner line written by `owner_questions.py veto|answer` (` — q=<id>`) answers that
    question only; it never stands in for the owner's word a project row owes. The genuine line does."""
    _git(repo, "checkout", "-q", "main")
    (repo / "docs/process/model-policy.local.json").write_text(json.dumps({"review_evidence": {
        "required_records_extra": [{"kind": "owner-decision", "when": {"tier_from": 2}}]}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: policy")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "rebase", "-q", "main")
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text() + '\n- DECISION 2026-10-21 owner ("fine"): option A (keep) — keep it? — q=0123456789\n')
    _git(repo, "commit", "-qam", "decision: answer q=0123456789")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "no owner's word" in r.stderr, r.stderr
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
    # a new review of the changed plan writes a new report (v2.117 T9: the passed one,
    # unchanged, supplies no claims)
    r = _attest(repo, "--with", _report(repo, "- AC-1: `tests/test_widget.py::test_widget` (round 2)\n"))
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


def _full_trace(repo):
    gate = repo / "scripts/process/fixture_gate.py"
    gate.write_text("value = 1\n")
    _append(repo, PLAN_FILE, "REFUTE work=widget round=1: audited the fixture gate",
            commit="exercise the full evidence route")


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
    _full_trace(repo)
    _on_main(repo, ".process-work/journal/2026-01-01.md", _review("7", 1))
    _append(repo, SHARD, _review("widget", 2), _review("widget", 3), commit="docs: two blocks")
    r = _pass(repo)
    assert r.returncode == 1, r.stderr
    assert "blocked round(s) 3" + REPLAN in r.stderr, r.stderr
    assert CLASS_TEST + "2 (no ROOT-CAUSE line), 3 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_a_block_of_the_branch_still_counts_after_a_rebase(repo):
    _full_trace(repo)
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _on_main(repo, "README.md", "Moved on.")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_an_uncommitted_block_counts_as_the_round_counter_counts_it(repo):
    _full_trace(repo)
    _append(repo, SHARD, _review("widget", 1))
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_lines_compact_journal_moved_on_the_branch_stay_old(repo):
    """Compared by content, not by path: a folded shard's lines are no new blocks."""
    _full_trace(repo)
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
    _full_trace(repo)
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
    # the blocks' commit holds no report: one in the tree of a review's commit is spent
    (repo / ".process-work/reviews/widget.md").unlink()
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
    _full_trace(repo)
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
    _full_trace(repo)
    for i in range(3):
        (repo / "widget.py").write_text(f"def widget():\n    return 42  # {i}\n")
        _git(repo, "commit", "-qam", f"fix: widget {i}")
    r = _pass(repo)
    assert r.returncode == 1 and "has no ROOT-CAUSE line" in r.stderr, r.stderr
    _append(repo, SHARD, "ROOT-CAUSE work=widget round=1: one owner answered for two layers")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_plan_review_pass_asks_no_code_rounds_records(repo):
    _full_trace(repo)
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
    tier, independence, report = "2", "bundle,non-implementing,cross-model", _report(repo)
    if kind == "ac-trace":
        (repo / "scripts/process/fixture_gate.py").write_text("value = 1\n")
        (repo / PLAN_FILE).write_text(PLAN + "\nREFUTE work=widget round=1: examined the gate\n")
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
    _full_trace(repo)
    _append(repo, SHARD, _review("widget", 1), _review("widget", 2), commit="docs: blocks")
    assert _pass(repo).returncode == 1
    _append(repo, SHARD, "skipped replan work=widget: blocked before v2.77",
            "skipped class-test work=widget: blocked before v2.77")
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_block_quoted_in_a_fence_on_main_does_not_hide_the_branchs_block(repo):
    """Die Fork-Seite liest wie die Arbeitsbaum-Seite: ein auf main im Fence zitierter
    REVIEW-Block ist kein Block des Forks — der echte Block des Branches zählt."""
    _full_trace(repo)
    _on_main(repo, ".process-work/journal/2026-01-01.md", "```\n" + _review("widget", 1) + "\n```")
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


def test_a_skip_quoted_in_a_fence_on_main_does_not_hide_the_branchs_skip(repo):
    _full_trace(repo)
    line = "skipped class-test work=widget: blocked before v2.77"
    _on_main(repo, ".process-work/journal/2026-01-01.md", "```\n" + line + "\n```")
    _append(repo, SHARD, _review("widget", 1), line)
    r = _pass(repo)
    assert r.returncode == 0, r.stderr


def test_a_commented_block_on_main_stays_a_block_of_the_fork(repo):
    """Der Rundenzähler liest einen auskommentierten REVIEW-Block im Journal mit; die
    Fork-Seite liest ihn genauso — er ist keine Runde dieses Branches."""
    _full_trace(repo)
    _on_main(repo, ".process-work/journal/2026-01-01.md", "<!--\n" + _review("7", 1) + "\n-->")
    _append(repo, SHARD, _review("widget", 2), commit="docs: block")
    r = _pass(repo)
    assert r.returncode == 1, r.stderr
    assert CLASS_TEST + "2 (no ROOT-CAUSE line)" in r.stderr and REPLAN not in r.stderr, r.stderr


def test_the_attested_journal_dir_is_read_at_the_fork_too(repo):
    """`--journal-dir docs/journal`: die Skip-Zeile einer früheren Arbeit, schon auf main,
    ist alt — sie hebt die Pflicht dieses Branches nicht auf."""
    _full_trace(repo)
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
    _full_trace(repo)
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
    _full_trace(repo)
    _append(repo, SHARD, _review("widget", 1), commit="docs: block")
    _append(repo, PLAN_FILE, _RC + "sites: none", commit="docs: cause")
    r = _pass(repo)
    assert r.returncode == 1 and "`sites: none` without a reason" in r.stderr, r.stderr


def test_a_lowercase_todo_is_no_reason(repo, ev_mod):
    """`todo` in any case is a placeholder, after `sites: none —` and in a REPLAN line."""
    _full_trace(repo)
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
    _full_trace(repo)
    _on_main(repo, ".process-work/journal/2026-01-01.md", "- skipped class-test work=7: old   ")
    _append(repo, SHARD, _review("widget", 1), "skipped class-test work=7: old")
    r = _pass(repo)
    assert r.returncode == 1 and CLASS_TEST + "1 (no ROOT-CAUSE line)" in r.stderr, r.stderr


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
                              "of the work; if it is the work's own, declare it (`- AC-19: …`)"
                              " — fix: edit p.md:7: write NAV-US-003#AC19, then commit the edit and rebuild the bundle"]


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




def test_an_antigravity_policy_reads_claude_as_another_family(ev_mod, render, tmp_path):
    """The Antigravity policy names `claude-` a family; the built-in Claude ranks must not
    make Claude the own family there (review of v2.114.0: a Claude review of a Gemini plan
    was refused as the smaller class)."""
    ev, _out = ev_mod
    ranked = {}
    for harness, flags in (("antigravity", {"claude": False, "antigravity": True}),
                           ("claude", {"claude": True, "antigravity": False})):
        out = render(tmp_path / harness, {"project_name": "d", "harness": harness, "harnesses": flags})
        for args in (("init", "-q", "-b", "main"), ("add", "-A"),
                     ("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base")):
            subprocess.run(["git", *args], cwd=out, check=True, capture_output=True)
        rules, problem = ev.review_policy(out, "HEAD")
        assert not problem, problem
        ranked[harness] = {m: ev.model_class(m, rules["ranks"], rules["families"])
                           for m in ("claude-opus-5", "gemini-4-carbon")}
    assert ranked["antigravity"] == {"claude-opus-5": ("claude-", None),
                                     "gemini-4-carbon": ("gemini-4-carbon", 3)}
    assert ranked["claude"] == {"claude-opus-5": ("claude-opus", 2),
                                "gemini-4-carbon": ("gemini-", None)}


# --- v2.117 T7/T8 (#478): the measured author against a declared cross-model -------

def _row(repo, model, *, state="pushed", issue="7", epoch=None, branch=None, host=None):
    """One report row of this host (or, with `host`, published under another host's ref)."""
    env = {k: v for k, v in os.environ.items() if k != "PROCESS_MODEL"}
    argv = [sys.executable, "scripts/process/report.py", state, "--issue", issue,
            *(["--force"] if state == "pushed" else [])]
    if model:
        argv += ["--model", model]
    subprocess.run(argv, cwd=repo, capture_output=True, text=True, check=True, env=env)
    path = Path(_git(repo, "rev-parse", "--git-common-dir"))
    path = (path if path.is_absolute() else repo / path) / "process-tower/reports.jsonl"
    lines = path.read_text().splitlines()
    rec = json.loads(lines[-1])
    if epoch is not None:
        rec["epoch"] = epoch
    if branch is not None:
        rec["branch"] = branch
    if host is None:
        path.write_text("\n".join([*lines[:-1], json.dumps(rec)]) + "\n")
        return
    path.write_text("\n".join(lines[:-1]) + ("\n" if lines[:-1] else ""))
    rec["host"] = host
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=json.dumps(rec) + "\n",
                          capture_output=True, text=True, check=True).stdout.strip()
    _git(repo, "update-ref", f"refs/process/reports/{host}", blob)


def _shard(repo):
    return "\n".join(f.read_text() for f in sorted((repo / ".process-work/journal").rglob("*.md")))


def test_declared_cross_model_with_same_family_author_is_refused(repo):
    _row(repo, "claude-opus-5")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "attest the cross-model lens of this head first" in r.stderr, r.stderr


def test_same_family_lens_first_is_refused_naming_the_order(repo):
    _row(repo, "claude-fable-5-1")
    r = _attest(repo, "--with", _report(repo), model="claude-sonnet-5")
    assert r.returncode == 1 and "reviewer's family (own)" in r.stderr, r.stderr
    assert "attest the cross-model lens of this head first" in r.stderr, r.stderr


def test_contradiction_checked_below_project_floor(repo):
    _git(repo, "checkout", "-q", "main")
    (repo / "docs/process/model-policy.local.json").write_text(
        json.dumps({"review_evidence": {"cross_model_from_tier": 4}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "floor 4")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "merge", "-q", "--no-edit", "main")
    _row(repo, "claude-opus-5")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "attest the cross-model lens" in r.stderr, r.stderr


def test_contradiction_checked_on_non_gate_plan_review(repo):
    _row(repo, "claude-opus-5", state="planned")
    r = _attest(repo, plan_review=True)
    assert r.returncode == 1 and "attest the cross-model lens" in r.stderr, r.stderr


def test_sibling_plan_author_is_not_borrowed(repo):
    _row(repo, "claude-opus-5", issue="8")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0 and "is not measured" in r.stderr, r.stderr


def test_earlier_phase_author_is_not_borrowed(repo):
    _row(repo, "claude-opus-5", epoch=1)
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0 and "is not measured" in r.stderr, r.stderr


def test_blank_branch_legacy_row_is_unmeasured(repo):
    _row(repo, "claude-opus-5", branch="")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0 and "is not measured" in r.stderr, r.stderr


def test_remote_author_row_counts(repo):
    _row(repo, "claude-opus-5", host="other-host")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "attest the cross-model lens" in r.stderr, r.stderr


def test_mixed_known_and_unknown_authors_note(repo):
    _row(repo, "gpt-6.1-sol")
    _row(repo, "")
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0 and "is not measured" in r.stderr, r.stderr
    assert "author=gpt,unknown reviewer=own relation=unknown" in _shard(repo)


def test_unmeasured_author_is_noted(repo):
    r = _attest(repo, "--with", _report(repo), "--commit")
    assert r.returncode == 0 and "is not measured" in r.stderr, r.stderr
    assert "author=unknown reviewer=own relation=unknown" in _shard(repo)


def test_family_line_written_by_attest_after_review_and_size(repo):
    _row(repo, "claude-opus-5")
    r = _attest(repo, "--with", _report(repo), "--commit", model="gpt-6.1-sol")
    assert r.returncode == 0, r.stderr
    lines = [ln for ln in _shard(repo).splitlines() if ln.strip()]
    i = next(n for n, ln in enumerate(lines) if ln.startswith("REVIEW work=widget"))
    after = lines[i + 1:i + 3]
    fam = next(ln for ln in after if ln.startswith("FAMILY "))
    assert after[0].startswith(("SIZE ", "FAMILY ")), after
    assert "author=own reviewer=gpt relation=cross" in fam and "tier=2" in fam, fam
    tree = _git(repo, "rev-parse", "HEAD~1^{tree}")  # the reviewed head's tree has no journal yet
    assert "tree=" in fam and len(fam.split("tree=")[1].split()[0]) == len(tree)


def _lens2(repo):
    """The second lens's own report (an earlier pass's report, unchanged, supplies nothing)."""
    rep = repo / ".process-work/reviews/widget-lens2.md"
    rep.write_text("# Review (lens 2)\n\nreview: widget\n\n- AC-1: `tests/test_widget.py::test_widget`\n")
    return ".process-work/reviews/widget-lens2.md"


def _cross_lens(repo):
    _row(repo, "claude-opus-5")
    r = _attest(repo, "--with", _report(repo), "--commit", model="gpt-6.1-sol")
    assert r.returncode == 0, r.stderr


def test_attest_only_commit_between_lenses_keeps_the_pair(repo):
    """R2-2 (lead): the second lens reviews HEAD after the first lens's attest commit; the
    evidence tree, not the head SHA, binds the pair."""
    _cross_lens(repo)
    r = _attest(repo, "--with", _lens2(repo), "--commit")
    assert r.returncode == 0, r.stderr
    assert "written as single-family" in r.stderr, r.stderr
    claude = [ln for ln in _shard(repo).splitlines() if ln.startswith("REVIEW work=widget")][-1]
    assert "model=claude-opus-5" in claude and "single-family" in claude and "cross-model" not in claude


def test_exception_lens_names_no_rewrite(repo):
    """Neon 7: under `--exception` attest writes the line as declared — no rewrite note."""
    _cross_lens(repo)
    r = _attest(repo, "--with", _lens2(repo), "--exception", "owner: second lens as declared")
    assert r.returncode == 0, r.stderr
    assert "written as single-family" not in r.stderr, r.stderr


def test_evidence_tree_writes_no_object(ev_mod, repo):
    """Neon 8: the tree id is computed, not written (`--dry-run` leaves `.git` alone)."""
    mod, _out = ev_mod
    (repo / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (repo / ".process-work/journal/x.md").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "journal")
    tree = mod.evidence_tree_at(repo, "HEAD")
    assert tree and len(tree) == len(_git(repo, "rev-parse", "HEAD^{tree}"))
    assert subprocess.run(["git", "cat-file", "-e", tree], cwd=repo).returncode != 0
    assert mod.evidence_tree_at(repo, "--output=/tmp/x") is None and mod._commit_time(repo, "--all") is None


def test_provenance_not_asked_for_another_head(ev_mod, repo):
    """Neon 10: template_verify reads HEAD and the worktree — for another head it is not asked."""
    mod, _out = ev_mod
    called = []
    mod.release_provenance(repo, "a" * 40, ["scripts/process/a.py"], head=_git(repo, "rev-parse", "HEAD~1"),
                           runner=lambda argv, **kw: called.append(argv))
    assert not called


def test_unknown_reviewer_note_names_the_reviewer(ev_mod):
    """Neon 12: an unknown reviewer model is no unmeasured author."""
    mod, _out = ev_mod
    ev = mod.Evidence(**{**OK_CODE, "cross_model": True, "reviewer_family": None,
                         "author_families": ("own",), "relation": "unknown"})
    notes = mod.family_notes(ev)
    assert notes and "reviewer" in notes[0] and "author's family" not in notes[0], notes
    assert mod.Evidence("w", 2, "pass", False, "m").cross_model_from == 2


def test_bare_family_name_is_the_own_family(repo):
    """Round 3: `--model claude` names no ranked class, but its family is the policy's own."""
    _row(repo, "claude-opus-5")
    r = _attest(repo, "--with", _report(repo), model="claude")
    assert r.returncode == 1 and "attest the cross-model lens of this head first" in r.stderr, r.stderr


def test_compacted_shard_keeps_the_lens_pair(repo):
    """compact_journal keeps FAMILY lines as it keeps REVIEW lines: the pair still counts."""
    _cross_lens(repo)
    jdir = repo / ".process-work/journal"
    shard = next(p for p in jdir.rglob("*.md") if "FAMILY " in p.read_text())
    old = shard.with_name("2020-01-01.md")
    _git(repo, "mv", str(shard.relative_to(repo)), str(old.relative_to(repo)))
    _git(repo, "commit", "-q", "-m", "chore: old shard")
    r = subprocess.run([sys.executable, str(repo / "scripts/process/compact_journal.py"), "--weeks", "1",
                        "--apply", "."], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0 and not old.exists(), r.stdout + r.stderr
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "chore: compact the journal")
    assert "FAMILY " in _shard(repo)
    r = _attest(repo, "--with", _lens2(repo))
    assert r.returncode == 0 and "written as single-family" in r.stderr, r.stderr


def test_plan_edit_between_lenses_breaks_the_pair(repo):
    """Code review round 2, N2: the evidence tree holds the plans — only bookkeeping drops."""
    _cross_lens(repo)
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text() + "- AC-9: When z, the widget shall answer 0.\n")
    _git(repo, "commit", "-qam", "docs: plan rewritten")
    r = _attest(repo, "--with", _lens2(repo))
    assert r.returncode == 1 and "attest the cross-model lens of this head first" in r.stderr, r.stderr


def test_evidence_tree_drops_bookkeeping_only(ev_mod, repo):
    mod, _out = ev_mod
    t0 = mod.evidence_tree_at(repo, "HEAD")
    for rel in (".process-work/journal/x.md", ".process-work/reviews/r.md", ".process-work/state/s.json"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "attest-only")
    assert mod.evidence_tree_at(repo, "HEAD") == t0
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text() + "edit\n")
    _git(repo, "commit", "-qam", "plan edit")
    assert mod.evidence_tree_at(repo, "HEAD") != t0


def test_plan_review_lens_pair_breaks_on_plan_edit(repo):
    """N2 at plan-review tier: an attest-only commit keeps the pair, a plan edit breaks it."""
    _row(repo, "claude-opus-5", state="planned")
    r = _attest(repo, "--commit", model="gpt-6.1-sol", plan_review=True)
    assert r.returncode == 0, r.stderr
    r = _attest(repo, plan_review=True)
    assert r.returncode == 0 and "written as single-family" in r.stderr, r.stderr
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text() + "- AC-9: When z, the widget shall answer 0.\n")
    _git(repo, "commit", "-qam", "docs: plan rewritten")
    r = _attest(repo, plan_review=True)
    assert r.returncode == 1 and "attest the cross-model lens of this head first" in r.stderr, r.stderr


def test_single_family_lens_beside_cross_lens_needs_no_skip(repo):
    _cross_lens(repo)
    r = _attest(repo, "--with", _lens2(repo), independence="bundle,non-implementing,single-family")
    assert r.returncode == 0, r.stderr


def test_content_change_between_lenses_breaks_the_pair(repo):
    _cross_lens(repo)
    (repo / "widget.py").write_text("def widget():\n    return 42  # changed\n")
    _git(repo, "commit", "-qam", "fix: widget")
    r = _attest(repo, "--with", _lens2(repo))
    assert r.returncode == 1 and "attest the cross-model lens of this head first" in r.stderr, r.stderr
    r = _attest(repo, "--with", _lens2(repo), independence="bundle,non-implementing,single-family")
    assert r.returncode == 1 and "without a reason" in r.stderr, r.stderr


B40, H40, T40 = "b" * 40, "c" * 40, "d" * 40
REV = ("REVIEW work=widget tier=2 reviewer=fresh-agent model=gpt-6.1-sol "
       "independence=bundle,non-implementing,cross-model verdict=pass round=1 base={b} head={h}")
FAM = ("FAMILY work=widget round=1 tier={t} base={b} head={h} tree={tree} author=own reviewer=gpt "
       "relation={rel}")


@pytest.mark.parametrize("name,text,ok", [
    ("plain", REV + "\n" + FAM, True),
    ("after SIZE", REV + "\nSIZE work=widget round=1 lines=3 files=1\n" + FAM, True),
    ("clean pass after an overridden attempt",
     "REVIEW-EXCEPTION work=widget round=1: owner (overrides: x)\n\n"
     "REVIEW work=widget tier=2 reviewer=fresh-agent model=gpt-6.1-sol independence=bundle verdict=pass "
     "round=1 base={b} head={h}\n\n" + REV + "\n" + FAM, True),
    ("legacy: no FAMILY line", REV, False),
    ("unmeasured", REV + "\n" + FAM.replace("{rel}", "unknown"), False),
    ("same family", REV + "\n" + FAM.replace("{rel}", "same"), False),
    ("wrong tier", REV + "\n" + FAM.replace("tier={t}", "tier=3"), False),
    ("wrong tree", REV + "\n" + FAM.replace("{tree}", "e" * 40), False),
    ("wrong base", REV + "\n" + FAM.replace("base={b}", "base=" + "f" * 40), False),
    ("wrong round", REV + "\n" + FAM.replace("round=1 tier", "round=2 tier"), False),
    ("not in a block", REV + "\nsome prose\n" + FAM, False),
    ("block verdict", REV.replace("verdict=pass", "verdict=block") + "\n" + FAM, False),
    ("fenced", "```\n" + REV + "\n" + FAM + "\n```", False),
    ("commented", "<!--\n" + REV + "\n" + FAM + "\n-->", False),
    ("other head", REV.replace("head={h}", "head=" + "a" * 40) + "\n" + FAM, False),
], ids=lambda v: v if isinstance(v, str) and len(v) < 40 else None)
def test_family_record_legacy_unknown_exception_wrong_tier_wrong_head_do_not_qualify(ev_mod, name, text, ok):
    mod, _out = ev_mod
    body = text.replace("{t}", "2").replace("{rel}", "cross").replace("{b}", B40).replace(
        "{h}", H40).replace("{tree}", T40)
    got = mod.panel_lens([("j.md", body)], {"widget"}, 1, 2, B40, T40)
    assert got is ok, name


def test_family_block_in_a_plan_is_no_lens(ev_mod):
    """Neon 6: only the journal records a lens; a plan quoting the block does not."""
    mod, _out = ev_mod
    body = (REV + "\n" + FAM).replace("{t}", "2").replace("{rel}", "cross").replace("{b}", B40).replace(
        "{h}", H40).replace("{tree}", T40)
    assert mod.panel_lens([(".process-work/journal/2026-10-14.md", body)], {"widget"}, 1, 2, B40, T40)
    assert not mod.panel_lens([(".process-work/plans/2026-10-14-widget.md", body)], {"widget"}, 1, 2, B40, T40)


def test_rewritten_lens_owes_the_refute_in_the_plan(ev_mod):
    """Neon 7, kept under T5: a lens attest writes as single-family owes the plan's REFUTE line —
    and since T5 so does a cross-model pass whose report alone carries one."""
    mod, _out = ev_mod
    base = {**OK_CODE, "gate_code": True, "report_refute": True, "cross_model": True}
    for ev in (base, {**base, "relation": "same", "panel": True}):
        got = mod._owed_records(mod.Evidence(**ev))
        assert any("refute" in g.lower() for g in got), got


def test_review_readers_ignore_family_line(ev_mod):
    mod, _out = ev_mod
    body = (REV + "\n" + FAM).replace("{t}", "2").replace("{rel}", "cross").replace("{b}", B40).replace(
        "{h}", H40).replace("{tree}", T40)
    recs, errors = mod.parse_review_lines(body)
    assert len(recs) == 1 and errors == []


@pytest.mark.parametrize("reviewer,authors,want", [
    ("own", ["own"], "same"), ("gpt", ["own"], "cross"), ("own", [], "unknown"),
    ("own", ["gpt", None], "unknown"), ("own", ["gpt", "own", None], "same"), (None, ["own"], "unknown")])
def test_relation_table(ev_mod, reviewer, authors, want):
    assert ev_mod[0].relation(reviewer, authors) == want


def test_tier2_single_family_pass_needs_skip_on_new_base(repo):
    r = _attest(repo, "--with", _report(repo), independence="bundle,non-implementing,single-family")
    assert r.returncode == 1 and "without a reason" in r.stderr, r.stderr


@pytest.mark.parametrize("rel", ["docs/process/model-policy.json", "docs/process/model-policy.local.json"])
def test_old_base_keeps_tier3_floor_and_local_override_at_base_wins(repo, rel):
    _git(repo, "checkout", "-q", "main")
    p = repo / rel
    data = json.loads(p.read_text()) if p.is_file() else {}
    data.setdefault("review_evidence", {})["cross_model_from_tier"] = 3
    p.write_text(json.dumps(data))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "floor 3")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "merge", "-q", "--no-edit", "main")
    r = _attest(repo, "--with", _report(repo), independence="bundle,non-implementing,single-family")
    assert r.returncode == 0, r.stderr


# --- v2.117 T5 (#485): the gate-code match is named; provenance only when owed ------

def test_gate_code_refusal_names_token_and_line(ev_mod):
    """3095 shape: the token sits past a fenced block and a multi-line HTML comment — the
    line number the refusal names is the file's own."""
    mod, _out = ev_mod
    text = ("# Plan\n\n```\nMakefile\n```\n\n<!--\nscripts/process/check_review.py\n-->\n\n"
            "We change the Makefile target.\n")
    assert mod.gate_code_mentions(text) == [(11, "Makefile")]
    assert mod.plan_names_gate_code(text) is True
    assert mod.plan_names_gate_code("We leave the Makefile untouched.\n") is False
    got = mod.decide(mod.Evidence(**{**OK_PLAN, "plan_gate_code": True,
                                     "plan_gate_mentions": ((11, "Makefile"),)}))
    assert any("p.md: Makefile line 11" in g and "skipped cross-model work=7-plan" in g for g in got), got


@pytest.mark.parametrize("paths,report,want", [
    (["scripts/process/a.py"], {"update": True, "errors": [], "identical": ["scripts/process/a.py"]}, True),
    (["scripts/process/a.py", "Makefile"], {"update": True, "errors": [], "identical": ["scripts/process/a.py"]},
     False),
    (["scripts/process/a.py"], {"update": True, "errors": ["x"], "identical": ["scripts/process/a.py"]}, False),
    (["scripts/process/a.py"], {"update": False, "errors": [], "identical": ["scripts/process/a.py"]}, False),
    ([], {"update": True, "errors": [], "identical": []}, False)])
def test_release_identical_message_needs_all_gate_paths_identical(ev_mod, paths, report, want):
    assert ev_mod[0].release_identical(paths, report) is want


@pytest.mark.parametrize("outcome", ["no-yaml", "timeout", "error", "mixed", "garbage"])
def test_provenance_failure_keeps_old_refute_text(ev_mod, tmp_path, outcome):
    mod, _out = ev_mod
    seen = {}

    def runner(argv, **kw):
        seen["timeout"] = kw.get("timeout")
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
        body = {"no-yaml": ("", 1), "error": (json.dumps({"update": True, "errors": ["e"], "identical": []}), 1),
                "mixed": (json.dumps({"update": True, "errors": [], "identical": ["scripts/process/a.py"]}), 0),
                "garbage": ("{not json", 0)}[outcome]
        return subprocess.CompletedProcess(argv, body[1], body[0], "")

    got = mod.release_provenance(tmp_path, "a" * 40, ["scripts/process/a.py", "Makefile"], runner=runner)
    assert got == "" and seen["timeout"] <= mod.PROVENANCE_DEADLINE_S < 300


def test_provenance_deadline_keeps_old_text(ev_mod, tmp_path):
    mod, _out = ev_mod

    def runner(argv, **kw):
        assert kw["timeout"] == mod.PROVENANCE_DEADLINE_S
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    assert mod.release_provenance(tmp_path, "a" * 40, ["scripts/process/a.py"], runner=runner) == ""
    ok = mod.release_provenance(tmp_path, "a" * 40, ["scripts/process/a.py"], runner=lambda argv, **kw:
                                subprocess.CompletedProcess(argv, 0, json.dumps(
                                    {"update": True, "errors": [], "identical": ["scripts/process/a.py"]}), ""))
    assert "exactly as released" in ok
    got = mod._owed_records(mod.Evidence(**{**OK_CODE, "gate_code": True, "refute_provenance": ok}))
    assert any("exactly as released" in g for g in got), got


@pytest.mark.parametrize("plan_extra,refute", [("", False), ("template-update: true\n", True)])
def test_no_render_when_refute_present_or_not_owed(ev_mod, plan_extra, refute):
    mod, _out = ev_mod
    base = {**OK_CODE, "gate_code": True, "plan_text": "# Plan\n" + plan_extra, "refute": refute}
    assert mod._provenance_wanted(mod.Evidence(**base)) is False
    # owed, missing, a template update: asked
    assert mod._provenance_wanted(mod.Evidence(**{**base, "plan_text": "# P\ntemplate-update: true\n",
                                                  "refute": False})) is True


# --- v2.117 T9 (#486, owner A): a post-pass report carries the passed report's AC lines ---

PLAN2 = PLAN + "- AC-2: When y, the widget shall answer 43.\n"
TEST2 = TEST + "\n\ndef test_b():\n    assert widget() + 1 == 43\n"
FIX_REPORT = ".process-work/reviews/widget-fix.md"


def _passed(repo, *, plan=PLAN2, extra=""):
    """A passed review of AC-1 and AC-2, committed by attest (the anchor)."""
    (repo / ".process-work/plans/2026-10-14-widget.md").write_text(plan)
    (repo / "tests/test_widget.py").write_text(TEST2)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: AC-2")
    r = _attest(repo, "--with", _report(repo, "- AC-1: `tests/test_widget.py::test_widget`\n"
                                              "- AC-2: `tests/test_widget.py::test_b`\n" + extra), "--commit")
    assert r.returncode == 0, r.stderr


def _fix(repo, rel="widget.py", body="def widget():\n    return 42  # fixed\n"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "fix: post-pass")


def _carrying(repo, body="- AC-2: `tests/test_widget.py::test_b`\n", carries=True,
              target=".process-work/reviews/widget.md", artifact=True, header=""):
    """The fix's own report: its `artifact:` range the attested one (R2-4), `carries:` the pass."""
    base, head = _range(repo)
    p = repo / FIX_REPORT
    p.write_text("review: widget\n" + (f"artifact: base={base} head={head}\n" if artifact else "")
                 + (f"carries: {target}\n" if carries else "") + header + "\n" + body)
    return FIX_REPORT


def test_post_pass_report_carries_previous_ac_lines(repo):
    _passed(repo)
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 0, r.stderr


def test_post_pass_report_without_carries_names_every_line(repo):
    _full_trace(repo)
    _passed(repo, plan=PLAN2 + "\nREFUTE work=widget round=1: audited the fixture gate\n")
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, carries=False))
    assert r.returncode == 1 and "AC-1 has no line in the report" in r.stderr, r.stderr


@pytest.mark.parametrize("carries", [True, False])
def test_second_with_report_carries_no_claims(repo, carries):
    """Attack 1 / R2-4: the old report rides again beside a new one — with `carries:` the
    carrier must ride alone; without, the old report (unchanged, committed by its pass)
    supplies nothing."""
    _passed(repo)
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, carries=carries), "--with", ".process-work/reviews/widget.md")
    assert r.returncode == 1, r.stderr
    assert ("rides alone" in r.stderr) if carries else ("AC-1 has no line in the report" in r.stderr), r.stderr


@pytest.mark.parametrize("rel,body", [("tests/conftest.py", "import pytest\n"),
                                      ("tests/helpers/util.py", "X = 1\n"),
                                      ("pytest.ini", "[pytest]\naddopts = -k nothing\n"),
                                      # code review round 1, refute 1: what decides what a test runs
                                      # beyond pytest — other runners' configs, CI, test helpers, data
                                      (".mocharc.yml", "spec: none\n"),
                                      ("jest.config.js", "module.exports = {}\n"),
                                      ("vitest.config.ts", "export default {}\n"),
                                      ("karma.conf.js", "module.exports = {}\n"),
                                      ("playwright.config.ts", "export default {}\n"),
                                      (".pytest.ini", "[pytest]\n"),
                                      ("noxfile.py", "X = 1\n"),
                                      ("justfile", "test:\n"),
                                      (".github/workflows/ci.yml", "on: push\n"),
                                      ("test/helpers.js", "exports.x = 1\n"),
                                      ("testdata/golden.json", "{}\n"),
                                      ("src/fixtures/a.json", "{}\n"),
                                      # code review round 2, N3: the template's test lanes, setup hooks
                                      ("docs/process/testing.json", '{"lanes": []}\n'),
                                      ("docs/process/testing.local.json", '{"lanes": []}\n'),
                                      ("setup.py", "X = 1\n"),
                                      ("sitecustomize.py", "X = 1\n"),
                                      ("src/mocks/a.py", "X = 1\n")])
def test_carry_refused_when_test_support_file_changed(repo, rel, body):
    """Attack 3 / R2-5: a conftest, a test-tree helper or a runner file moves what runs."""
    _passed(repo)
    _fix(repo, rel, body)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 1 and "changes what a test runs" in r.stderr, r.stderr


def test_carry_refused_when_criterion_text_changed(repo):
    _passed(repo)
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text().replace("answer 42", "answer 41"))
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 1 and "changed since the pass" in r.stderr, r.stderr


def test_carry_refused_after_in_place_answer(repo):
    _passed(repo, plan=PLAN2 + "\n## Open questions\n\n- Q1: which answer? — \n")
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text().replace("which answer? — ", "which answer? — 41 (owner)"))
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 1 and "changed since the pass" in r.stderr, r.stderr


@pytest.mark.parametrize("riding", [False, True])
def test_carry_refused_after_appended_record(repo, riding):
    """Code review round 1, Neon 1 (R2-5): any change of the plan since the pass refuses the
    carry, an appended record too — committed or riding `--with` the plan."""
    _passed(repo)
    _fix(repo)
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(plan.read_text() + "\nskipped refute work=widget: product code only\n")
    if not riding:
        _git(repo, "commit", "-qam", "docs: record")
    extra = ("--with", ".process-work/plans/2026-10-14-widget.md") if riding else ()
    r = _attest(repo, "--with", _carrying(repo), *extra)
    assert r.returncode == 1 and "changed since the pass" in r.stderr, r.stderr


@pytest.mark.parametrize("target", [".process-work/plans/2026-10-14-widget.md",
                                    ".process-work/reviews/../plans/2026-10-14-widget.md",
                                    ".process-work/reviews\\widget.md"])
def test_carries_names_a_review_report_only(repo, target):
    """Neon 2: `carries:` names a report under the reviews' home, never a plan or a shard."""
    _passed(repo)
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, target=target))
    assert r.returncode == 1 and "names no review report" in r.stderr, r.stderr


def test_two_carries_lines_are_refused(repo):
    _passed(repo)
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, header="carries: .process-work/reviews/other.md\n"))
    assert r.returncode == 1 and "2 `carries:` lines" in r.stderr, r.stderr


def test_carrying_report_without_artifact_is_refused(repo):
    """Neon 4 (R2-4): the carrying report binds the range it reviewed."""
    _passed(repo)
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, artifact=False))
    assert r.returncode == 1 and "no `artifact:` line" in r.stderr, r.stderr


REVIEW_BODY = "- AC-1: `tests/test_widget.py::test_widget`\n- AC-2: `tests/test_widget.py::test_b`\n"


@pytest.mark.parametrize("where", ["restored", "copied"])
def test_a_passed_report_replayed_supplies_no_claims(repo, where):
    """Neon 3: a report whose bytes a pass committed is spent — restored after a later
    commit changed it, or copied to another path."""
    _passed(repo)
    rep = repo / ".process-work/reviews/widget.md"
    passed = rep.read_bytes()
    if where == "restored":
        _report(repo, "- AC-1: `tests/test_widget.py::test_gone`\n")
        _fix(repo)
        rep.write_bytes(passed)
        rel = ".process-work/reviews/widget.md"
    else:
        _fix(repo)
        rel = ".process-work/reviews/widget-copy.md"
        (repo / rel).write_bytes(passed)
    r = _attest(repo, "--with", rel)
    assert r.returncode == 1 and "earlier pass's report" in r.stderr, r.stderr


def test_an_updated_committed_report_is_not_spent(repo):
    """Neon 3: a new report committed at the passed report's path speaks."""
    _passed(repo)
    _report(repo, REVIEW_BODY + "- the fix keeps both answers\n")
    _fix(repo)
    r = _attest(repo, "--with", ".process-work/reviews/widget.md")
    assert r.returncode == 0, r.stderr


def test_overridden_pass_anchors_no_carry(repo):
    """Neon 5: a pass the owner's exception wrote is no anchor for a carry."""
    (repo / ".process-work/plans/2026-10-14-widget.md").write_text(PLAN2)
    (repo / "tests/test_widget.py").write_text(TEST2)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: AC-2")
    r = _attest(repo, "--with", _report(repo, REVIEW_BODY), "--exception", "owner: hotfix", "--commit")
    assert r.returncode == 0, r.stderr
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 1 and "no attest commit" in r.stderr, r.stderr


def test_carry_reads_the_attested_journal_dir(repo):
    """Neon 5: a pass under `--journal-dir` anchors a carry under the same."""
    (repo / ".process-work/plans/2026-10-14-widget.md").write_text(PLAN2)
    (repo / "tests/test_widget.py").write_text(TEST2)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: AC-2")
    r = _attest(repo, "--with", _report(repo, REVIEW_BODY), "--journal-dir", "docs/journal", "--commit")
    assert r.returncode == 0, r.stderr
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo), "--journal-dir", "docs/journal")
    assert r.returncode == 0, r.stderr


def test_carry_from_a_non_ascii_report_path(repo):
    """Neon 5: git quotes such a path unless `-z`; the anchor still matches."""
    (repo / ".process-work/plans/2026-10-14-widget.md").write_text(PLAN2)
    (repo / "tests/test_widget.py").write_text(TEST2)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: AC-2")
    rel = ".process-work/reviews/prüfung.md"
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text("# Review\n\nreview: widget\n\n" + REVIEW_BODY)
    r = _attest(repo, "--with", rel, "--commit")
    assert r.returncode == 0, r.stderr
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, target=rel))
    assert r.returncode == 0, r.stderr


def test_pass_line_added_inside_a_fence_is_no_pass(ev_mod, repo):
    """Neon 5: the shard is read whole, so a fence opened by an earlier commit holds."""
    mod, _out = ev_mod
    shard = repo / ".process-work/journal/2026-10-14.md"
    shard.parent.mkdir(parents=True, exist_ok=True)
    line = ("REVIEW work=widget tier=2 reviewer=fresh-agent model=gpt-6.1-sol independence=bundle "
            f"verdict=pass round=1 base={B40} head={H40}\n")
    shard.write_text("# Journal\n\n```\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: fence")
    shard.write_text("# Journal\n\n```\n" + line)
    _git(repo, "commit", "-qam", "docs: quoted")
    fenced = _git(repo, "rev-parse", "HEAD")
    shard.write_text("# Journal\n\n```\n" + line + "```\n\n" + line.replace("round=1", "round=2"))
    _git(repo, "commit", "-qam", "docs: pass")
    plain = _git(repo, "rev-parse", "HEAD")
    got = [c for c, *_rest in mod._pass_commits(repo, [fenced, plain], {"widget"})]
    assert got == [plain], got


def test_carry_bound_to_report_blob_at_attest_commit(repo):
    """The passed report replaced later: the carry reads its blob at the attest commit."""
    _passed(repo)
    _report(repo, "- AC-1: `tests/test_widget.py::test_gone`\n")
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("case", ["unattested report", "pass of another tier"])
def test_carry_from_unrelated_pass_is_refused(repo, case):
    _passed(repo)
    other = repo / ".process-work/reviews/other.md"
    other.write_text("review: widget\n\n- AC-1: `tests/test_widget.py::test_widget`\n")
    _fix(repo)
    if case == "unattested report":
        r = _attest(repo, "--with", _carrying(repo, target=".process-work/reviews/other.md"))
    else:  # the report a tier-2 pass committed, carried into a tier-3 pass
        r = _attest(repo, "--with", _carrying(repo), tier="3")
    assert r.returncode == 1 and "no attest commit" in r.stderr, r.stderr


def _feat(repo):
    (repo / ".process-work/plans/2026-10-14-widget.md").write_text(PLAN2)
    (repo / "tests/test_widget.py").write_text(TEST2)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: AC-2")


@pytest.mark.parametrize("how", ["pre-committed", "exception pass", "blocking report", "control"])
def test_a_reviewed_report_replayed_supplies_no_claims(repo, how):
    """Code review round 2 (N1, R1-R3): every report in the tree of a commit that adds a
    REVIEW line of the work is spent — any verdict, an exception's too, however committed."""
    _feat(repo)
    rel = _report(repo, REVIEW_BODY)
    if how == "pre-committed":
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "docs: review report")
    if how == "blocking report":
        base, head = _range(repo)
        r = subprocess.run([sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget",
                            "--tier", "2", "--model", "claude-opus-5", "--independence",
                            "bundle,non-implementing,cross-model", "--verdict", "block", "--base", base,
                            "--head", head, "--with", rel, "--commit", "."], cwd=repo, capture_output=True,
                           text=True)
    else:
        r = _attest(repo, "--with", rel, "--commit",
                    *(("--exception", "owner: hotfix") if how == "exception pass" else ()))
    assert r.returncode == 0, r.stderr
    _fix(repo)
    if how == "blocking report":
        plan = repo / ".process-work/plans/2026-10-14-widget.md"
        plan.write_text(plan.read_text() + "\nskipped class-test work=widget: config-only defect\n")
        _git(repo, "commit", "-qam", "docs: skip")
    r = _attest(repo, "--with", rel)
    assert r.returncode == 1 and "earlier pass's report" in r.stderr, r.stderr


def test_carry_from_a_test_named_report(repo):
    """N3: the attest commit's own paths (a `test_*.md` report, the shard) move no test."""
    _feat(repo)
    rel = ".process-work/reviews/test_widget.md"
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text("# Review\n\nreview: widget\n\n" + REVIEW_BODY)
    assert _attest(repo, "--with", rel, "--commit").returncode == 0
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo, target=rel))
    assert r.returncode == 0, r.stderr


def test_carry_from_off_fork_or_off_branch_anchor_is_refused(repo):
    """N6 (plan T9): main merged after the pass moves the base — the anchor reviewed another range."""
    _passed(repo)
    _git(repo, "checkout", "-q", "main")
    (repo / "NOTES.md").write_text("main moved\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: main moves")
    _git(repo, "checkout", "-q", "7-widget")
    _git(repo, "merge", "-q", "--no-edit", "main")
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 1 and "reviewed another range" in r.stderr, r.stderr


def test_carry_refused_when_a_carried_tests_folder_changes(repo):
    """N6: a helper beside a carried test, in a folder no pattern names, moves what it runs."""
    _feat(repo)
    (repo / "checks").mkdir()
    (repo / "checks/test_widget.py").write_text(TEST2)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "test: checks")
    body = "- AC-1: `checks/test_widget.py::test_widget`\n- AC-2: `checks/test_widget.py::test_b`\n"
    assert _attest(repo, "--with", _report(repo, body), "--commit").returncode == 0
    _fix(repo, "checks/helper.py", "X = 1\n")
    r = _attest(repo, "--with", _carrying(repo, body="- AC-2: `checks/test_widget.py::test_b`\n"))
    assert r.returncode == 1 and "changes what a test runs" in r.stderr, r.stderr


def test_carry_ignores_no_test_under_a_journal_dir_named_tests(repo):
    """Round 3: `--journal-dir tests` exempts its shards (`.md`), never a test file there."""
    _feat(repo)
    assert _attest(repo, "--with", _report(repo, REVIEW_BODY), "--journal-dir", "tests",
                   "--commit").returncode == 0
    _fix(repo, "tests/test_widget.py", TEST2 + "\n\ndef test_c():\n    assert True\n")
    r = _attest(repo, "--with", _carrying(repo), "--journal-dir", "tests")
    assert r.returncode == 1 and "changes what a test runs" in r.stderr, r.stderr


def _attest_head(repo, head, *extra, work="widget"):
    """A pass of `head` while HEAD has moved on (a commit between the reviewed head and the anchor)."""
    base = _git(repo, "merge-base", "main", "HEAD")
    return subprocess.run([sys.executable, str(repo / "scripts/process/attest.py"), "--work", work, "--tier",
                           "2", "--model", "claude-opus-5", "--independence",
                           "bundle,non-implementing,cross-model", "--verdict", "pass", "--base", base,
                           "--head", head, *extra, "."], cwd=repo, capture_output=True, text=True)


@pytest.mark.parametrize("what", ["plan", "spec"])
def test_carry_refused_when_plan_or_spec_moved_before_the_anchor(repo, what):
    """Round 3: the spec is compared at the reviewed head; the plan may change between the
    reviewed head and the anchor only by the anchor itself."""
    work = "widget"
    if what == "spec":
        work = "007-widget"
        spec = repo / "specs/007-widget"
        spec.mkdir(parents=True)
        (spec / "plan.md").write_text("# Plan\n\nissue: #7\ntier: 2\n\nDelivers AC-1 and AC-2.\n")
        (spec / "spec.md").write_text("# Spec\n\n- AC-1: answers 42\n- AC-2: answers 43\n")
        (repo / "tests/test_widget.py").write_text(TEST2)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "spec")
        moved = spec / "spec.md"
    else:
        _feat(repo)
        moved = repo / ".process-work/plans/2026-10-14-widget.md"
    was = _git(repo, "rev-parse", "HEAD")
    # the spec changes in substance; the plan only gains a record (attest itself allows that)
    moved.write_text(moved.read_text() + ("- AC-9: added after the review\n" if what == "spec"
                                          else "\nskipped refute work=widget: product code only\n"))
    _git(repo, "commit", "-qam", "docs: after the review")
    r = _attest_head(repo, was, "--with", _report(repo, REVIEW_BODY), "--commit", work=work)
    assert r.returncode == 0, r.stderr
    _fix(repo)
    base, head = _range(repo)
    rep = repo / FIX_REPORT
    rep.write_text(f"review: {work}\nartifact: base={base} head={head}\n"
                   "carries: .process-work/reviews/widget.md\n\n- AC-2: `tests/test_widget.py::test_b`\n")
    r = _attest(repo, "--with", FIX_REPORT, work=work)
    assert r.returncode == 1 and "changed since the pass" in r.stderr, r.stderr


def test_struck_criterion_is_not_carried(repo):
    _passed(repo, plan=PLAN2 + "- AC-3: struck — out of scope\n", extra="- AC-3: struck\n")
    _fix(repo)
    r = _attest(repo, "--with", _carrying(repo))
    assert r.returncode == 1 and "AC-3 is struck" in r.stderr, r.stderr


# --- v2.119 U (#498): the usability verdict at attest ---------------------------------------

UX_KEYS = ("purpose", "primary", "controls", "volume", "states", "tasks")
UI_REASON = "long names fit and the search sits above the list"
AC_LINE = "- AC-1: `tests/test_widget.py::test_widget`\n"


def _ui_commit(out, after=b"after-image-1", msg="feat: widget screen"):
    d = out / ".process-work/reviews/widget"
    d.mkdir(parents=True, exist_ok=True)
    (d / "before-list-375-light.png").write_bytes(b"before-image")
    (d / "after-list-375-light.png").write_bytes(after)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", msg)
    return _git(out, "rev-parse", "HEAD:.process-work/reviews/widget/after-list-375-light.png")


def _ui_block(blob, verdict="usable", ux=None, skip=()):
    keys = {k: "ok" for k in UX_KEYS} | (ux or {})
    lines = [f"UX {k}: {v} — the {k} reads clearly here" for k, v in keys.items() if k not in skip]
    lines += [f"SCREEN list-375-light @{blob[:7]}: the whole list screen, search on top, {UI_REASON}",
              f"DELTA list-375-light @{blob[:7]}: the column is wider"]
    return "\n".join(lines) + (f"\nUsability: {verdict} — {UI_REASON}\n" if verdict else "\n")


def _ui_report(out, body, name="widget-r1", rnd="1"):
    rel = f".process-work/reviews/{name}.md"
    head = "review: widget\nwork: widget\n" + (f"round: {rnd}\n" if rnd is not None else "")
    (out / rel).write_text(head + "\n" + AC_LINE + "\n" + body)
    return rel


def _usab(r):
    return "usability verdict" in r.stderr


def test_pass_without_usability_refused_when_judged_pairs(repo):
    _ui_commit(repo)
    r = _attest(repo, "--with", _ui_report(repo, ""))
    assert r.returncode == 1 and _usab(r), r.stderr


def test_pass_with_usable_block_accepted(repo):
    blob = _ui_commit(repo)
    r = _attest(repo, "--with", _ui_report(repo, _ui_block(blob)), "--commit")
    assert r.returncode == 0, r.stderr
    assert "REVIEW work=widget" in r.stdout


def test_ac_trace_skip_does_not_waive_usability(repo):
    _ui_commit(repo)
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + "\nskipped ac-trace work=widget: the criteria are traced by hand here\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "plan: skip")
    r = _attest(repo, "--with", _ui_report(repo, ""))
    assert r.returncode == 1 and _usab(r), r.stderr


def test_attest_refuses_limited_without_steward_line(repo):
    blob = _ui_commit(repo)
    r = _attest(repo, "--with", _ui_report(repo, _ui_block(blob, "limited", {"volume": "issue"})))
    assert r.returncode == 1 and "limited" in r.stderr, r.stderr


def test_attest_accepts_limited_with_steward_line(repo):
    blob = _ui_commit(repo)
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    plan.write_text(PLAN + f"\nDECISION 2026-12-02 steward: usability-limited work=widget after={blob[:7]} — "
                           f"the owner accepts cut names until the column work lands\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "plan: steward decision")
    r = _attest(repo, "--with", _ui_report(repo, _ui_block(blob, "limited", {"volume": "issue"})))
    assert r.returncode == 0, r.stderr


def test_steward_line_in_shard_accepted_at_attest(repo):
    blob = _ui_commit(repo)
    shard = repo / ".process-work/journal/2026-12-01.md"
    shard.parent.mkdir(parents=True, exist_ok=True)
    shard.write_text(f"DECISION 2026-12-02 steward: usability-limited work=widget after={blob[:7]} — "
                     f"the owner accepts cut names for now\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "journal: steward decision")
    r = _attest(repo, "--with", _ui_report(repo, _ui_block(blob, "limited", {"volume": "issue"})))
    assert r.returncode == 0, r.stderr


def test_reviewer_steward_line_in_report_refused_at_attest(repo):
    blob = _ui_commit(repo)
    forged = (f"DECISION 2026-12-02 steward: usability-limited work=widget after={blob[:7]} — "
              f"the reviewer waives its own limit\n")
    r = _attest(repo, "--with", _ui_report(repo, _ui_block(blob, "limited", {"volume": "issue"}) + forged))
    assert r.returncode == 1 and "limited" in r.stderr, r.stderr


@pytest.mark.parametrize("case", ["wrong-blob", "no-round"])
def test_attest_refuses_wrong_blob_and_missing_round(repo, case):
    blob = _ui_commit(repo)
    if case == "wrong-blob":
        rel = _ui_report(repo, _ui_block("deadbee" + blob[7:]))
    else:
        rel = _ui_report(repo, _ui_block(blob), name="widget-review", rnd=None)
    r = _attest(repo, "--with", rel)
    assert r.returncode == 1 and _usab(r), r.stderr
    assert ("round:" in r.stderr) is (case == "no-round"), r.stderr


def test_refute_route_report_of_round_counts(repo):
    blob = _ui_commit(repo)
    # VISUAL_ROUTE = "refute": the refuter's committed report of the round carries the block
    (repo / ".process-work/reviews/widget-refute-r1.md").write_text(
        "review: widget\nwork: widget\nround: 1\n\n" + _ui_block(blob))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "review: refute report")
    r = _attest(repo, "--with", _ui_report(repo, ""))
    assert r.returncode == 0, r.stderr


def test_lens_report_above_head_counts_at_attest(repo):
    blob = _ui_commit(repo)
    head = _git(repo, "rev-parse", "HEAD")
    base = _git(repo, "merge-base", "main", "HEAD")
    (repo / ".process-work/reviews/widget-lens-r1.md").write_text(
        "review: widget\nwork: widget\nround: 1\n\n" + _ui_block(blob))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "review: lens report")
    cmd = [sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget", "--tier", "2",
           "--model", "claude-opus-5", "--independence", "bundle,non-implementing,cross-model",
           "--verdict", "pass", "--base", base, "--head", head, "--with", _ui_report(repo, ""), "."]
    r = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0 and not _usab(r), r.stderr


def test_attest_merge_base_none_refuses(repo):
    _ui_commit(repo)
    base, head = _range(repo)
    blob = _git(repo, "rev-parse", "HEAD:.process-work/reviews/widget/after-list-375-light.png")
    _git(repo, "branch", "-q", "-D", "main")  # no integration ref: no fork point
    cmd = [sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget", "--tier", "2",
           "--model", "claude-opus-5", "--independence", "bundle,non-implementing,cross-model",
           "--verdict", "pass", "--base", base, "--head", head, "--with", _ui_report(repo, _ui_block(blob)), "."]
    r = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
    assert r.returncode == 1 and "no fork point" in r.stderr, r.stderr


def test_attest_explicit_base_judged_against_fork(repo):
    _ui_commit(repo)
    (repo / "widget.py").write_text("def widget():\n    return 42  # tidy\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "refactor: tidy")
    base = _git(repo, "rev-parse", "HEAD^")  # past the screenshot commit: the fork point still judges it
    head = _git(repo, "rev-parse", "HEAD")
    cmd = [sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget", "--tier", "2",
           "--model", "claude-opus-5", "--independence", "bundle,non-implementing,cross-model",
           "--verdict", "pass", "--base", base, "--head", head, "--with", _ui_report(repo, ""), "."]
    r = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
    assert r.returncode == 1 and _usab(r), r.stderr


def test_non_ui_tier2_pass_unaffected(repo):
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0 and not _usab(r), r.stderr


def test_block_owes_no_usability(repo):
    _ui_commit(repo)
    base, head = _range(repo)
    cmd = [sys.executable, str(repo / "scripts/process/attest.py"), "--work", "widget", "--tier", "2",
           "--model", "claude-opus-5", "--independence", "bundle,non-implementing,cross-model",
           "--verdict", "block", "--base", base, "--head", head, "--with", _ui_report(repo, ""), "."]
    r = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0 and not _usab(r), r.stderr


def test_no_judged_pairs_owes_nothing(repo):
    _ui_commit(repo)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "7-widget")  # the screenshots are on main: none is fresh
    _git(repo, "checkout", "-q", "-b", "7-more")
    (repo / "widget.py").write_text("def widget():\n    return 42  # more\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: more")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0 and not _usab(r), r.stderr


def test_fix_round_records_unaffected(ev_mod, repo):
    mod, _out = ev_mod
    _ui_commit(repo)
    base, head = _range(repo)
    got = mod.fix_round_record_problems(repo, work="widget", ids={"widget", "7"}, tier=2, base=base, head=head)
    assert not any("usability" in g for g in got), got


def test_git_failure_is_refusal_not_crash(ev_mod, tmp_path):
    from types import SimpleNamespace
    mod, _out = ev_mod
    got, _ = mod.usability_problems(tmp_path, ".process-work/plans/2026-10-14-widget.md", "HEAD",
                                    SimpleNamespace(T0=None), PLAN, [], own_acs=set())
    assert got and "unknown is no pass" in got[0], got


@pytest.mark.parametrize("change", ["none", "record", "content"])
def test_slug_selects_archived_plan_before_snapshot_checks(ev_mod, repo, change):
    mod, _ = ev_mod
    rel = ".process-work/plans/archive/2026-10-15-beta.md"
    _fix(repo, rel, PLAN)
    head = _git(repo, "rev-parse", "HEAD")
    record = "\nREFUTE work=beta round=1: survives: checked both branches\n"
    if change != "none":
        (repo / rel).write_text(PLAN + (record if change == "record" else "\nNew requirement.\n"))
    snap = mod.snapshot(repo, repo, [repo / rel] if change != "none" else [], None, head)
    state, selected, _, appended = mod._plan(repo, {mod.work_key("7"), "beta"}, head, snap, work="beta")
    assert selected == rel
    assert state == ("differs" if change == "content" else "ok")
    if change == "record":
        assert appended == record
    assert mod.work_plan(repo, "beta", head) == ("ok", rel)
    assert mod.work_plan(repo, "7", head) == ("ok", ".process-work/plans/2026-10-14-widget.md")


def test_numeric_work_keeps_issue_rule(ev_mod, repo):
    mod, _ = ev_mod
    _fix(repo, ".process-work/plans/archive/7.md", PLAN)
    assert mod.work_plan(repo, "7", "HEAD") == ("ok", ".process-work/plans/2026-10-14-widget.md")


def test_work_plan_unreadable_tree(ev_mod, repo):
    mod, _ = ev_mod
    plans = repo / ".process-work/plans"
    plans.rename(repo / "elsewhere")
    plans.symlink_to("../elsewhere")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "test: symlink plan home")
    assert mod.work_plan(repo, "widget", "HEAD") == ("unreadable", "")


def _mixed_ui_report(project, scenario, *, beta_rest="beta-375-light"):
    from test_ui_evidence import UI_BLOCK, _block, _commit, _pair, _write, img

    same_issue = scenario == "shared-issue"
    same_slug = scenario == "same-slug"
    slug = "alpha" if same_slug else ("design-beta" if scenario == "design-doc" else "beta")
    stem = slug if scenario == "design-doc" else f"2026-12-02-{slug}"
    alpha = _pair("2026-12-01-alpha" if same_slug else "alpha", rest="alpha-375-light")
    beta = _pair(stem if same_slug else slug, rest=beta_rest, after=img(block=(1, 1, 6, (0, 0, 255, 255))))
    fields = {"app/ui/button.tsx": "new\n", **alpha, **beta, "tests/test_alpha.py": PY_T,
              "tests/test_beta.py": PY_T, "tests/test_gamma.py": PY_T}
    for name, issue, ac in (("2026-12-01-alpha", 7, 1), (stem, 7 if same_issue else 8, 2)):
        fields[f".process-work/plans/{name}.md"] = (
            f"# Plan\n\ntier: 2\nissue: #{issue}\n\n- AC-{ac}: When opened, this view shall answer.\n\n{UI_BLOCK}")
    beta_rel = f".process-work/plans/{stem}.md"
    if scenario in {"symlink", "planless"}:
        fields.pop(beta_rel)
    if scenario == "symlink":
        (project / beta_rel).symlink_to("2026-12-01-alpha.md")
    if scenario in {"shared-ac", "held-open", "narrow"}:
        fields[beta_rel] += "\n- AC-1: When opened, beta shall respond.\n"
    if scenario == "held-open":
        fields[beta_rel] += "\nDoD-deviation: open AC-1 — the rest follows\n"
    if scenario == "third-plan":
        fields[".process-work/plans/2026-12-03-gamma.md"] = (
            "# Plan\n\ntier: 2\nissue: #9\n\n- AC-1: When opened, gamma shall respond.\n")
    _git(project, "branch", "-m", "7-beta" if same_issue else "7-feature")
    _commit(project, "feat: two UI works", **fields)

    work = "7" if same_issue else ("2026-12-01-alpha" if same_slug else "alpha")
    ac1 = {"shared-issue": "unproven", "third-plan": "tests/test_gamma.py::test_x",
           "shared-ac": "tests/test_beta.py::test_x", "held-open": "tests/test_beta.py::test_x"
           }.get(scenario, "tests/test_alpha.py::test_x")
    files = alpha if scenario == "narrow" else {**alpha, **beta}
    report = f".process-work/reviews/{work}-r1.md"
    _write(project, report, f"review: {work}\nwork: {work}\nround: 1\n\nAC-1: {ac1}\n"
           f"AC-2: tests/test_beta.py::test_x\n\n{_block(files)}\n")
    return work, report


# Reuse the UI-enabled repository and its real D8 gate.
from test_ui_evidence import project as ui_project  # noqa: E402, F401


@pytest.mark.parametrize("scenario", ["distinct", "narrow", "shared-ac", "third-plan", "held-open",
                                      "shared-issue", "same-slug", "symlink", "planless", "design-doc"])
def test_old_mixed_report(ui_project, scenario):  # noqa: F811
    from test_ui_evidence import _review_gate

    project = ui_project

    work, report = _mixed_ui_report(project, scenario)
    head = _git(project, "rev-parse", "HEAD")
    r = _attest(project, "--with", report, "--commit", work=work)
    if scenario in {"distinct", "narrow"}:
        assert r.returncode == 0, r.stderr
        # The migration check reads the committed journal addition, bound to this review head.
        patch = _git(project, "show", "HEAD", "--format=", "--", ".process-work/journal")
        assert any(line.startswith(f"+REVIEW work={work} ") and f" head={head} " in line
                   and " verdict=pass" in line for line in patch.splitlines()), patch
        gate = _review_gate(project, merge=True)
        assert not any("D8" in line and "alpha.md" in line for line in gate.stdout.splitlines()), gate.stdout
    elif scenario in {"shared-issue", "same-slug"}:
        assert r.returncode != 0 and "--work <full stem>" in r.stderr, r.stderr
        assert _git(project, "rev-parse", "HEAD") == head
        if scenario == "shared-issue":
            _git(project, "add", report)
            _git(project, "commit", "-qm", "test: mixed report on a shared issue")
            gate = _review_gate(project, merge=True)
            assert gate.returncode != 0 and any(
                "D8" in line and "names no judged pair" in line for line in gate.stdout.splitlines()
            ), gate.stdout
    elif scenario in {"symlink", "planless", "design-doc"}:
        assert r.returncode != 0, r.stdout
        _git(project, "add", report)
        _git(project, "commit", "-qm", "test: mixed report")
        gate = _review_gate(project, merge=True)
        assert gate.returncode != 0 and "names no judged pair" in gate.stdout, gate.stdout
    else:
        assert r.returncode != 0 and "AC-1" in r.stderr and "cannot be told apart" in r.stderr, r.stderr


@pytest.mark.parametrize(("historical_issue", "changed"), [(7, False), (100, False), (7, True)])
def test_mixed_report_scopes_archives_to_branch(ui_project, historical_issue, changed):  # noqa: F811
    from test_ui_evidence import _commit, _review_gate

    _git(ui_project, "checkout", "-q", "main")
    rel = ".process-work/plans/archive/2026-01-01-ancient.md"
    _commit(ui_project, "docs: historical plan", **{
        rel: f"# Historical\n\ntier: 2\nissue: #{historical_issue}\n\n- AC-1: Ancient criterion.\n"})
    _git(ui_project, "push", "-q", "origin", "main")
    _git(ui_project, "checkout", "-q", "-B", "feature", "main")
    if changed:
        _commit(ui_project, "docs: revise archived plan", **{rel: (ui_project / rel).read_text() + "\nRevised.\n"})
    work, report = _mixed_ui_report(ui_project, "distinct")
    r = _attest(ui_project, "--with", report, "--commit", work=work)
    if changed:
        assert r.returncode != 0 and "several plans share a report key" in r.stderr, r.stderr
        return
    assert r.returncode == 0, r.stderr
    gate = _review_gate(ui_project, merge=True)
    assert not any("D8" in line and "alpha.md" in line for line in gate.stdout.splitlines()), gate.stdout


@pytest.mark.parametrize("mode", ["symlink", "directory"])
def test_mixed_report_refuses_nonregular_foreign_spec(ui_project, mode):  # noqa: F811
    from test_ui_evidence import _commit

    spec = ui_project / "specs/009-gamma/spec.md"
    spec.parent.mkdir(parents=True)
    if mode == "symlink":
        spec.symlink_to("../../external-spec.md")
    else:
        spec.mkdir()
        (spec / "child.md").write_text("- AC-1: Gamma responds.\n")
    _commit(ui_project, "feat: add foreign Spec Kit plan", **{
        "specs/009-gamma/plan.md": "# Gamma\n\ntier: 2\nissue: #9\n",
        "external-spec.md": "- AC-1: Gamma responds.\n"})
    work, report = _mixed_ui_report(ui_project, "distinct")
    r = _attest(ui_project, "--with", report, "--commit", work=work)
    assert r.returncode != 0 and "unknown is no pass" in r.stderr and "not a regular file" in r.stderr, r.stderr


@pytest.mark.parametrize("riding_report", ["older-round", "foreign-work", "superseded"])
def test_mixed_report_cannot_lend_ac_alongside_decisive_report(ui_project, riding_report):  # noqa: F811
    from test_ui_evidence import _block, _pair, _write, img

    work, report = _mixed_ui_report(ui_project, "shared-ac")
    alpha = _pair("alpha", rest="alpha-375-light")
    beta = _pair("beta", rest="beta-375-light", after=img(block=(1, 1, 6, (0, 0, 255, 255))))
    if riding_report == "foreign-work":
        mixed = (ui_project / report).read_text().replace("review: alpha\nwork: alpha", "review: beta\nwork: beta")
        (ui_project / report).unlink()
        report = ".process-work/reviews/beta-r1.md"
        _write(ui_project, report, mixed)
    elif riding_report == "superseded":
        _write(ui_project, report, "review: alpha\nwork: alpha\nround: 1\n\n"
               f"AC-1: tests/test_beta.py::test_x\n\n{_block(beta)}\n")
    rnd = 2 if riding_report == "older-round" else 1
    own = f".process-work/reviews/alpha-own-r{rnd}.md"
    _write(ui_project, own, f"review: alpha\nwork: alpha\nround: {rnd}\n\n{_block(alpha)}\n")
    head = _git(ui_project, "rev-parse", "HEAD")
    r = _attest(ui_project, "--with", report, "--with", own, "--commit", work=work)
    assert r.returncode != 0 and "AC-1" in r.stderr and "cannot be told apart" in r.stderr, r.stderr
    assert _git(ui_project, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("change", ["rerender", "rename", "remove", "shared-rest", "integrated",
                                   "no-claims"])
def test_stale_mixed_report_cannot_lend_ac(ui_project, change):  # noqa: F811
    from test_ui_evidence import _block, _commit, _pair, _write, img

    rest = "alpha-375-light" if change == "shared-rest" else "beta-375-light"
    work, report = _mixed_ui_report(ui_project, "shared-ac", beta_rest=rest)
    mixed = (ui_project / report).read_text()
    (ui_project / report).unlink()
    _git(ui_project, "rm", "-q", "tests/test_alpha.py")
    blue = img(block=(1, 1, 6, (0, 0, 255, 255)))
    beta = _pair("beta", rest=rest, after=blue)
    if change == "integrated":
        active = ".process-work/plans/2026-12-02-beta.md"
        archive = ".process-work/plans/archive/2026-12-02-beta.md"
        plan = (ui_project / active).read_text()
        test = (ui_project / "tests/test_beta.py").read_text()
        _git(ui_project, "rm", "-q", active)
        _git(ui_project, "commit", "-qm", "test: drop integrated beta plan")
        branch = _git(ui_project, "branch", "--show-current").strip()
        _git(ui_project, "checkout", "-q", "main")
        _commit(ui_project, "feat: integrate beta", **{archive: plan, "tests/test_beta.py": test, **beta})
        _git(ui_project, "push", "-q", "origin", "main")
        _git(ui_project, "checkout", "-q", branch)
        _git(ui_project, "merge", "--no-edit", "main")
    else:
        if change in {"rename", "remove"}:
            _git(ui_project, "rm", "-q", *beta)
        if change == "remove":
            files = {}
        elif change == "rename":
            files = _pair("beta", rest="beta-new-375-light", after=blue)
        else:
            files = _pair("beta", rest=rest, after=img(block=(1, 1, 6, (0, 255, 0, 255))))
        _commit(ui_project, f"feat: change beta screens ({change})", **files)

    alpha = _pair("alpha", rest="alpha-375-light")
    own = ".process-work/reviews/alpha-own-r2.md"
    claim = ""
    if change == "no-claims":
        _commit(ui_project, "test: restore alpha evidence", **{"tests/test_alpha.py": PY_T})
        claim = "AC-1: tests/test_alpha.py::test_x\n\n"
        mixed = "\n".join(line for line in mixed.splitlines() if not line.startswith("AC-")) + "\n"
    _write(ui_project, report, mixed)
    _write(ui_project, own, f"review: alpha\nwork: alpha\nround: 2\n\n{claim}{_block(alpha)}\n")
    head = _git(ui_project, "rev-parse", "HEAD")
    if change != "no-claims":
        without_mixed = _attest(ui_project, "--with", own, "--commit", work=work)
        assert without_mixed.returncode != 0 and "AC-1 has no line" in without_mixed.stderr, without_mixed.stderr
    r = _attest(ui_project, "--with", report, "--with", own, "--commit", work=work)
    if change == "no-claims":
        assert r.returncode == 0, r.stderr
    else:
        assert r.returncode != 0 and f"`{report}` lends AC lines" in r.stderr, r.stderr
        assert "names screens not judged at this head" in r.stderr, r.stderr
        assert _git(ui_project, "rev-parse", "HEAD") == head


def test_sibling_rerender_between_head_and_T0(ui_project):  # noqa: F811
    from test_ui_evidence import _commit, _pair, _review_gate, img

    work, report = _mixed_ui_report(ui_project, "distinct")
    head = _git(ui_project, "rev-parse", "HEAD")
    rerender = _pair("beta", rest="beta-375-light", after=img(block=(1, 1, 6, (0, 255, 0, 255))))
    _commit(ui_project, "feat: re-render sibling", **rerender)
    r = _attest_head(ui_project, head, "--with", report, "--commit", work=work)
    assert r.returncode == 0, r.stderr
    gate = _review_gate(ui_project, merge=True)
    assert gate.returncode != 0 and "another work re-rendered" in gate.stdout, gate.stdout


def test_dated_report_collision_refuses_at_attest_and_d8(ui_project):  # noqa: F811
    from test_ui_evidence import _block, _commit, _pair, _review_gate, _usable_report, _write, img

    work, report = _mixed_ui_report(ui_project, "same-slug")
    alpha = _pair(work, rest="alpha-375-light")
    beta = _pair("2026-12-02-alpha", rest="beta-375-light", after=img(block=(1, 1, 6, (0, 0, 255, 255))))
    _write(ui_project, report, f"review: {work}\nwork: {work}\nround: 1\n\n"
           f"AC-1: tests/test_alpha.py::test_x\n\n{_block(alpha)}\n")
    _commit(ui_project, "review: sibling round two", **_usable_report("2026-12-02-alpha", beta, rnd=2))
    r = _attest(ui_project, "--with", report, "--commit", work=work)
    assert r.returncode != 0 and "no report of round 2" in r.stderr and "--work <full stem>" in r.stderr, r.stderr
    gate = _review_gate(ui_project, merge=True)
    assert gate.returncode != 0
    assert "no report of round 2" in gate.stdout and "--work <full stem>" in gate.stdout, gate.stdout


@pytest.mark.parametrize(("work", "layout", "state"), [
    ("7", "default", "ok"), ("widget", "default", "ok"), ("7", "named-branch", "ok"),
    ("7", "unnamed-branch", "ambiguous"), ("beta", "archived", "ok"),
    ("007-beta", "spec-kit", "ok"), ("absent", "default", "missing"),
    ("widget", "retry", "ok"),
])
def test_work_plan_matches_attest(ev_mod, repo, work, layout, state):
    from argparse import Namespace

    mod, _ = ev_mod
    from attest import round_ids

    widget = ".process-work/plans/2026-10-14-widget.md"
    beta = ".process-work/plans/2026-10-15-beta.md"
    riding = []
    expected = widget
    if layout in {"named-branch", "unnamed-branch", "archived", "spec-kit"}:
        if layout == "unnamed-branch":
            _git(repo, "branch", "-m", "7-feature")
        if layout == "archived":
            beta = ".process-work/plans/archive/2026-10-15-beta.md"
        if layout == "spec-kit":
            beta = "specs/007-beta/plan.md"
        _fix(repo, beta, PLAN)
        if layout in {"archived", "spec-kit"}:
            expected = beta
    elif layout == "retry":
        (repo / widget).write_text(PLAN + "\nREFUTE work=widget round=1: survives: checked both branches\n")
        riding = [repo / widget]
    base, head = _range(repo)
    snap = mod.snapshot(repo, repo, riding, None, head)
    ids = round_ids(Namespace(work=work), repo, snap.records_T0)
    ev = mod.gather(repo, work=work, ids=ids, tier=2, verdict="block",
                    independence="bundle,non-implementing,cross-model", base=base, head=head,
                    plan_review=False, model="gpt-6-sol", reports=[], snapshot=snap)
    resolved = mod.work_plan(repo, work, head)
    assert resolved == (ev.plan_state, ev.plan_rel)
    assert resolved[0] == state
    if state == "ok":
        assert resolved[1] == expected


def test_attest_work_beta_judges_beta_screens(repo):
    widget_blob = _ui_commit(repo)
    _fix(repo, ".process-work/plans/archive/2026-10-15-beta.md", PLAN)
    _fix(repo, ".process-work/reviews/beta/after-beta-375-light.png", "beta screen")
    r = _attest(repo, "--with", _ui_report(repo, _ui_block(widget_blob)), work="beta")
    assert r.returncode != 0 and "usability verdict" in r.stderr and "2026-10-15-beta.md" in r.stderr, r.stderr


@pytest.mark.parametrize("move", ["moved to #12", "moved: org/repo#12 — owner approved", "moved to #12 - deferred"])
def test_moved_criterion_is_struck(ev_mod, move):
    mod, _ = ev_mod
    assert mod.struck_criteria(f"- AC-7: {move}\n", "") == {"7"}
    assert not mod.required_criteria(f"- AC-7: {move}\n", "")


@pytest.mark.parametrize("move", ["moved to #12 later", "moved to #12/AC-7", "moved to #12.", "moved to #", "Moved to #12"])
def test_moved_near_misses_stay_required(ev_mod, move):
    mod, _ = ev_mod
    assert mod.required_criteria(f"- AC-7: {move}\n", "") == {"7"}


def test_moved_criterion_report_confirmation(repo):
    _passed(repo, plan=PLAN2 + "- AC-3: moved to #12\n", extra="- AC-3: moved: #12\n")


def test_ac_ambiguity_ignores_unrelated_plan(ui_project):  # noqa: F811
    from test_ui_evidence import _commit

    _git(ui_project, "checkout", "-q", "main")
    _commit(ui_project, "docs: unrelated plan", **{
        ".process-work/plans/2026-01-01-other.md": "tier: 2\nissue: #99\nAC-1: Other work.\n"})
    _git(ui_project, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(ui_project, "checkout", "-q", "-B", "feature", "main")
    work, report = _mixed_ui_report(ui_project, "distinct")
    result = _attest(ui_project, "--with", report, work=work)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("home", ["plans", "plans/archive"])
def test_ac_ambiguity_counts_claimed_plan_and_archive(ui_project, home):  # noqa: F811
    from test_ui_evidence import _commit

    _git(ui_project, "checkout", "-q", "main")
    rel = f".process-work/{home}/2026-01-01-other.md"
    _commit(ui_project, "docs: historical plan", **{rel: "tier: 2\nissue: #99\nAC-1: Other work.\n"})
    _git(ui_project, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(ui_project, "checkout", "-q", "-B", "feature", "main")
    work, report = _mixed_ui_report(ui_project, "distinct")
    _git(ui_project, "commit", "-q", "--allow-empty", "-m", "docs: follow up (#99)")
    result = _attest(ui_project, "--with", report, work=work)
    assert result.returncode == 1 and rel in result.stderr and "cannot be told apart" in result.stderr, result.stderr


def test_ac_ambiguity_range_unreadable_refuses(ui_project, ev_mod, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    import check_review

    mod, _ = ev_mod
    _, report = _mixed_ui_report(ui_project, "distinct")
    rel = ".process-work/plans/2026-12-01-alpha.md"

    def unreadable(*args, **kwargs):
        raise check_review.GitReadError("comparison claims unavailable")

    monkeypatch.setattr(check_review, "issue_refs_in_range", unreadable)
    problems, _ = mod.usability_problems(ui_project, rel, "HEAD", SimpleNamespace(T0="HEAD", old=None),
                                         (ui_project / rel).read_text(),
                                         [(report, (ui_project / report).read_text())], own_acs={"1"})
    assert any("comparison claims unavailable" in p and "unknown is no pass" in p for p in problems), problems


@pytest.mark.parametrize(("scenario", "reason"), [
    ("valid", None),
    ("backend", None),
    ("integration-backend", None),
    ("integration-opt-out", "ui_live_acceptance is not on at the fork point"),
    ("gitlink-unchanged", None),
    ("gitlink-changed", "stale because `app/ui/module`"),
    ("key-on-branch", "ui_live_acceptance is not on at the fork point"),
    ("after", "stale"),
    ("ui", "stale"),
    ("rename", "stale"),
    ("missing-shot", "shots"),
    ("unknown-shot", "shots"),
    ("ambiguous-shot", "shots"),
    ("other-file", "own commit"),
    ("plan-edit", "own commit"),
    ("merge-record", "own commit"),
    ("older-head", "parent"),
    ("unknown-head", "parent"),
    ("rebase", "parent"),
    ("cherry-pick", "parent"),
    ("unquoted", "quoted"),
    ("fence", "no report of round"),
    ("comment", "no report of round"),
    ("journal", "no report of round"),
    ("above-reviewed", "no report of round"),
    ("riding-plan", "no report of round"),
    ("pixels-absent", "at head="),
])
def test_live_acceptance_attest_binding(ui_project, scenario, reason):  # noqa: F811
    from test_ui_evidence import (_commit, _enable_live, _live_accept, _pair, _stage_live_gitlink,
                                 _tier2, _write, img)

    project = ui_project
    day = dt.date.today().isoformat()
    if scenario != "key-on-branch":
        _enable_live(project)
    if scenario.startswith("gitlink-"):
        _git(project, "config", "diff.ignoreSubmodules", "all")
        _stage_live_gitlink(project, "app/ui/module", "main^")
        _git(project, "commit", "-qm", "feat: track module")
    files = _pair("widget")
    if scenario == "missing-shot":
        files.update(_pair("widget", rest="second-375-light", after=img(block=(2, 2, 8, (0, 0, 255, 255)))))
    if scenario == "ambiguous-shot":
        files.update(_pair("widget", rest="second-375-light"))
    rel = ".process-work/plans/2026-12-01-widget.md"
    _tier2(project, files if scenario != "pixels-absent" else {}, report=False, slug="widget",
           **{rel: PLAN, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    if scenario == "key-on-branch":
        _commit(project, "docs: try to opt in on branch", **{
            "docs/process/testing.local.json": '{"ui_live_acceptance": true, "areas": {"ui": ["app/ui/**"]}}'})
    before = _git(project, "rev-parse", "HEAD")
    ids = [_git(project, "rev-parse", f"HEAD:{p}")[:7] for p in files if "/after-" in p
           and scenario != "pixels-absent"]
    kwargs = {"files": files, "day": day}
    if scenario == "missing-shot":
        kwargs["ids"] = ids[:1]
    if scenario == "unknown-shot":
        kwargs["ids"] = ["0" * 7]
    if scenario == "ambiguous-shot":
        kwargs["ids"] = ids[:1]
    if scenario == "other-file":
        kwargs["changes"] = {"server/api.py": "changed along with the record"}
    if scenario == "plan-edit":
        kwargs["wrapper"] = "{}\nExtra edits in the record commit."
    if scenario in {"older-head", "unknown-head"}:
        kwargs["head"] = _git(project, "rev-parse", "HEAD^") if scenario == "older-head" else "0" * 40
    if scenario == "unquoted":
        kwargs["words"] = "owner accepts here"
    if scenario == "fence":
        kwargs["wrapper"] = "```\n{}\n```"
    if scenario == "comment":
        kwargs["wrapper"] = "<!--\n{}\n-->"
    if scenario == "journal":
        rel = ".process-work/journal/2026-12-04.md"
    if scenario == "pixels-absent":
        kwargs["ids"] = [__import__("hashlib").sha1(b"blob %d\0" % len(data) + data).hexdigest()[:7]
                         for p, data in files.items() if "/after-" in p]
    if scenario == "merge-record":
        _git(project, "checkout", "-qb", "parallel-work")
        _commit(project, "docs: parallel work", **{"docs/side.md": "side work"})
        _git(project, "checkout", "-q", "feature")
        _commit(project, "fix: backend before merge", **{"server/api.py": "backend fix"})
        _git(project, "merge", "--no-ff", "--no-commit", "parallel-work")
    acceptance, _ = _live_accept(project, rel=rel, **kwargs)
    if scenario == "riding-plan":
        _git(project, "reset", "--mixed", before)
    if scenario in {"rebase", "cherry-pick"}:
        _git(project, "checkout", "-qb", "reordered", before)
        path = "server/api.py" if scenario == "rebase" else "app/ui/button.tsx"
        _commit(project, "fix: new parent", **{path: "changed under record"})
        if scenario == "rebase":
            _git(project, "rebase", "reordered", "feature")
        else:
            _git(project, "cherry-pick", acceptance)
    if scenario == "backend":
        _commit(project, "fix: backend only", **{"server/api.py": "backend fix"})
    if scenario.startswith("integration-"):
        _git(project, "checkout", "-q", "main")
        files_on_main = {"server/api.py": "integration fix"}
        if scenario == "integration-opt-out":
            files_on_main["docs/process/testing.local.json"] = (
                '{"ui_live_acceptance": false, "areas": {"ui": ["app/ui/**"]}}'
            )
        _commit(project, "fix: advance main", **files_on_main)
        _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
        _git(project, "checkout", "-q", "feature")
        _git(project, "merge", "--no-ff", "-qm", "merge: catch up with integration", "origin/main")
    if scenario == "gitlink-changed":
        _stage_live_gitlink(project, "app/ui/module", "main")
        _git(project, "commit", "-qm", "fix: update module")
    if scenario == "ui":
        _commit(project, "fix: UI change", **{"app/ui/button.tsx": "changed after acceptance"})
    if scenario == "rename":
        _git(project, "mv", "app/ui/button.tsx", "server/button.tsx")
        _git(project, "commit", "-qm", "refactor: move UI path")
    if scenario == "after":
        _commit(project, "docs: replace image", **{p: img(block=(3, 3, 8, (0, 0, 255, 255)))
                                                  for p in files if "/after-" in p})
    if scenario == "pixels-absent":
        _commit(project, "docs: add images after record", **files)
    report = ".process-work/reviews/widget-r1.md"
    _write(project, report, "work: widget\nround: 1\n" + AC_LINE)
    reviewed = ("--head", before) if scenario == "above-reviewed" else ()
    if scenario == "riding-plan":
        reviewed = ("--with", rel)
    result = _attest(project, "--with", report, *reviewed, work="widget")
    if reason is None:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 1 and reason in result.stderr, result.stderr


@pytest.mark.parametrize(("verdict", "veto"), [
    ("Usability: not usable — confirmed defect", True),
    ("Usability: usable — owner checked\nUsability: not usable — confirmed defect", True),
    ("Usability: not-usable — confirmed defect", True),
    ("Usability: unusable", True),
    ("Usability: usable", True),
    ("Usability: usable — TODO", True),
    ("1. **Usability:** not usable — confirmed defect", True),
    ("### Usability: not usable — confirmed defect", True),
    ("> > - **Usability:** not usable — confirmed defect", True),
    ("```markdown\nUsability: not usable — confirmed defect\n```", True),
    ("- [x] > **Usability:** not usable — confirmed defect", True),
    ("Usability: limited — long names overflow", True),
    ("Usability notes: later", False),
    ("Usability: usable — owner checked", False),
])
@pytest.mark.parametrize("history", ["deleted", "replaced-work", "riding", "merge-result"])
def test_live_acceptance_does_not_override_not_usable(ui_project, verdict, veto, history):  # noqa: F811
    from test_ui_evidence import _commit, _enable_live, _live_accept, _pair, _tier2, _write

    project = ui_project
    _enable_live(project)
    files = _pair("widget")
    rel = ".process-work/plans/2026-12-01-widget.md"
    _tier2(project, files, report=False, slug="widget",
           **{rel: PLAN, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    bad = ".process-work/reviews/widget-r1.md"
    body = f"work: widget\n\n{verdict}\n"
    if history == "deleted":
        _commit(project, "docs: review", **{bad: body})
        _git(project, "rm", "-q", bad)
        _git(project, "commit", "-qm", "docs: delete review")
    if history == "replaced-work":
        _commit(project, "docs: review", **{bad: body})
        _commit(project, "docs: replace review", **{bad: "work: someone-else\nround: 1\n"})
    if history == "merge-result":
        _git(project, "branch", "other")
        _commit(project, "fix: backend", **{"server/api.py": "fixed"})
        _git(project, "checkout", "-q", "other")
        _commit(project, "fix: docs", **{"docs/other.txt": "changed"})
        _git(project, "checkout", "-q", "feature")
        _git(project, "merge", "--no-ff", "--no-commit", "other")
        _commit(project, "merge: write review in merge result", **{bad: body})
    _live_accept(project, rel=rel, files=files)
    report = ".process-work/reviews/widget-r2.md"
    if history == "riding":
        _write(project, report, body + f"\n{AC_LINE}")
    else:
        _write(project, report, "work: widget\nround: 2\n\n" + AC_LINE)
    result = _attest(project, "--with", report, work="widget")
    if veto:
        assert result.returncode == 1 and "veto" in result.stderr, result.stderr
    else:
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("scenario", "should_pass"), [
    ("higher-full", True), ("higher-bare", False), ("same-full", False),
    ("limited-steward", True), ("higher-hidden-veto", False),
])
def test_live_acceptance_veto_clearing(ui_project, scenario, should_pass):  # noqa: F811
    from test_ui_evidence import _block, _commit, _enable_live, _live_accept, _pair, _steward, _tier2, _write

    project = ui_project
    _enable_live(project)
    files = _pair("widget")
    rel = ".process-work/plans/2026-12-01-widget.md"
    _tier2(project, files, report=False, slug="widget",
           **{rel: PLAN, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    _live_accept(project, rel=rel, files=files)
    value = "limited" if scenario == "limited-steward" else "not usable"
    _commit(project, "docs: initial review", **{
        ".process-work/reviews/widget-r1.md": f"work: widget\nround: 1\nUsability: {value} — overflow observed\n"})
    if scenario == "limited-steward":
        _commit(project, "docs: steward accepts limitation", **{
            rel: (project / rel).read_text() + "\n" + _steward(files, work="widget") + "\n"})
        body = ""
    elif scenario == "higher-bare":
        body = "Usability: usable — accepted pixels\n"
    else:
        body = _block(files)
        if scenario == "higher-hidden-veto":
            body += "\n> Usability: not usable — confirmed defect\n"
    report = ".process-work/reviews/widget-r2.md"
    rnd = 1 if scenario == "same-full" else 2
    _write(project, report, f"work: widget\nround: {rnd}\n\n{AC_LINE}\n{body}")
    result = _attest(project, "--with", report, work="widget")
    assert (result.returncode == 0) == should_pass, result.stderr
    if not should_pass:
        assert "veto" in result.stderr, result.stderr


@pytest.mark.parametrize(("issue", "work"), [("acme/shop#42", "42"), ("42", "acme/shop#42")])
def test_live_veto_matches_review_work_key(ui_project, issue, work):  # noqa: F811
    from test_ui_evidence import _block, _commit, _enable_live, _live_accept, _pair, _tier2, _write

    project = ui_project
    _enable_live(project)
    files = _pair("widget")
    rel = ".process-work/plans/2026-12-01-widget.md"
    _tier2(project, files, report=False, slug="widget",
           **{rel: PLAN.replace("#7", issue), "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    bad = ".process-work/reviews/widget-r1.md"
    _commit(project, "docs: veto usability", **{
        bad: f"work: {work}\nround: 1\nUsability: not usable — confirmed defect\n"})
    _live_accept(project, rel=rel, files=files)
    _commit(project, "docs: review under alternate issue form", **{
        ".process-work/reviews/widget-r2.md": f"work: {work}\nround: 2\n\n" + _block(files)})
    report = ".process-work/reviews/widget-r3.md"
    _write(project, report, "work: widget\nround: 3\n\n" + AC_LINE)
    result = _attest(project, "--with", report, work="widget")
    assert result.returncode == 1 and f"`{bad}` has a usability veto" in result.stderr, result.stderr


def test_live_acceptance_stale_mixed_report_cannot_lend_ac(ui_project):  # noqa: F811
    from test_ui_evidence import _commit, _enable_live, _live_accept, _pair, _write, img

    _enable_live(ui_project)
    work, report = _mixed_ui_report(ui_project, "shared-ac")
    mixed = (ui_project / report).read_text().replace("round: 1", "round: 2")
    (ui_project / report).unlink()
    _commit(ui_project, "feat: replace foreign after image", **_pair(
        "beta", rest="beta-375-light", after=img(block=(1, 1, 6, (0, 255, 0, 255)))))
    _live_accept(ui_project, rel=".process-work/plans/2026-12-01-alpha.md",
                 files=_pair("alpha", rest="alpha-375-light"))
    _write(ui_project, report, mixed)
    result = _attest(ui_project, "--with", report, work=work)
    assert result.returncode == 1 and f"`{report}` lends AC lines" in result.stderr, result.stderr
    assert "names screens not judged at this head" in result.stderr, result.stderr


@pytest.mark.parametrize("history", ["above-reviewed", "outside-checkout", "deleted-clearing", "replaced-clearing"])
def test_live_acceptance_veto_survives_report_history(ui_project, history):  # noqa: F811
    from test_ui_evidence import _block, _commit, _enable_live, _live_accept, _pair, _tier2, _write

    _enable_live(ui_project)
    files = _pair("widget")
    rel = ".process-work/plans/2026-12-01-widget.md"
    _tier2(ui_project, files, report=False, slug="widget",
           **{rel: PLAN, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    reviewed, _ = _live_accept(ui_project, rel=rel, files=files)
    _commit(ui_project, "docs: veto usability", **{
        ".process-work/reviews/widget-r1.md": "work: widget\nround: 1\nUsability: not usable — confirmed defect\n"})
    head_arg = ()
    if history == "above-reviewed":
        head_arg = ("--head", reviewed)
    if history == "outside-checkout":
        head_arg = ("--head", _git(ui_project, "rev-parse", "HEAD"))
        _git(ui_project, "checkout", "--detach", reviewed)
    if history in {"deleted-clearing", "replaced-clearing"}:
        clearing = ".process-work/reviews/widget-r2.md"
        _commit(ui_project, "docs: clear usability veto", **{
            clearing: "work: widget\nround: 2\n\n" + _block(files)})
        if history == "deleted-clearing":
            _git(ui_project, "rm", "-q", clearing)
            _git(ui_project, "commit", "-qm", "docs: remove clearing report")
        else:
            _commit(ui_project, "docs: replace clearing report", **{clearing: "work: widget\nround: 2\n"})
    report = ".process-work/reviews/widget-r3.md"
    _write(ui_project, report, "work: widget\nround: 3\n\n" + AC_LINE)
    result = _attest(ui_project, "--with", report, *head_arg, "--commit")
    assert result.returncode == 1 and "usability veto" in result.stderr, result.stderr


@pytest.mark.parametrize(("header", "extra", "reason"), [
    ("beta", "", "does not belong to the attested work"),
    ("alpha", "AC-2: tests/test_beta.py::test_x\n", "cannot be told apart"),
    ("alpha", "", None),
])
def test_live_acceptance_scopes_ac_reports_without_screens(ui_project, header, extra, reason):  # noqa: F811
    from test_ui_evidence import _enable_live, _live_accept, _pair, _write

    _enable_live(ui_project)
    work, mixed = _mixed_ui_report(ui_project, "shared-ac")
    (ui_project / mixed).unlink()
    _live_accept(ui_project, rel=".process-work/plans/2026-12-01-alpha.md",
                 files=_pair("alpha", rest="alpha-375-light"))
    report = ".process-work/reviews/beta-r1.md" if reason else mixed
    test = "beta" if reason else "alpha"
    _write(ui_project, report, f"work: {header}\nround: 1\n\nAC-1: tests/test_{test}.py::test_x\n{extra}")
    result = _attest(ui_project, "--with", report, "--commit", work=work)
    if reason:
        assert result.returncode == 1 and reason in result.stderr, result.stderr
    else:
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("old_key", "clearing_key", "veto"), [
    ("widget", None, True),
    ("#7", None, True),
    ("widget", "widget", True),
    ("widget", "gadget", False),
])
def test_live_veto_follows_plan_names_and_issue_versions(ui_project, old_key, clearing_key, veto):  # noqa: F811
    from test_ui_evidence import _block, _commit, _enable_live, _live_accept, _pair, _tier2, _write

    _enable_live(ui_project)
    old = ".process-work/plans/2026-12-01-widget.md"
    middle = old.replace("widget", "intermediate")
    current = old.replace("widget", "gadget")
    files = _pair("gadget")
    _tier2(ui_project, files, report=False, slug="widget",
           **{old: PLAN, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    bad = ".process-work/reviews/widget-r1.md"
    _commit(ui_project, "docs: veto usability", **{
        bad: f"work: {old_key}\nround: 1\nUsability: not usable — confirmed defect\n"})
    _git(ui_project, "mv", old, middle)
    _commit(ui_project, "docs: rename and change the plan issue", **{middle: PLAN.replace("#7", "#8")})
    _git(ui_project, "mv", middle, current)
    _commit(ui_project, "docs: rename the plan again", **{current: PLAN.replace("#7", "#9")})
    _live_accept(ui_project, rel=current, files=files)
    if clearing_key:
        _commit(ui_project, "docs: review repaired usability", **{
            f".process-work/reviews/{clearing_key}-r2.md": f"work: {clearing_key}\nround: 2\n\n" + _block(files)})
    report = ".process-work/reviews/gadget-r3.md"
    _write(ui_project, report, "work: gadget\nround: 3\n\n" + AC_LINE)
    result = _attest(ui_project, "--with", report, "--commit", work="gadget")
    if veto:
        assert result.returncode == 1 and f"`{bad}` has a usability veto" in result.stderr, result.stderr
    else:
        assert result.returncode == 0, result.stderr


def test_live_veto_follows_checkout_rename_above_reviewed_head(ui_project):  # noqa: F811
    from test_ui_evidence import _commit, _enable_live, _live_accept, _pair, _tier2, _write

    _enable_live(ui_project)
    rel = ".process-work/plans/2026-12-01-widget.md"
    files = _pair("widget")
    _tier2(ui_project, files, report=False, slug="widget",
           **{rel: PLAN, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})
    reviewed, _ = _live_accept(ui_project, rel=rel, files=files)
    bad = ".process-work/reviews/gadget-r1.md"
    _git(ui_project, "mv", rel, rel.replace("widget", "gadget"))
    _commit(ui_project, "docs: rename and veto usability", **{
        bad: "work: gadget\nround: 1\nUsability: not usable — confirmed defect\n"})
    report = ".process-work/reviews/widget-r2.md"
    _write(ui_project, report, "work: widget\nround: 2\n\n" + AC_LINE)
    result = _attest(ui_project, "--with", report, "--head", reviewed)
    assert result.returncode == 1 and f"`{bad}` has a usability veto" in result.stderr, result.stderr


@pytest.mark.parametrize(("headers", "body", "reason"), [
    ("work: alpha\nphase: plan\n", "Usability: not usable — confirmed defect\n"
     "AC-1: tests/test_beta.py::test_x\n", "phase: plan"),
    ("work: alpha\nwork: beta\n", "AC-1: tests/test_beta.py::test_x\n", "does not belong"),
    ("work: #10\n", "AC-1: tests/test_beta.py::test_x\n", "does not belong"),
    ("review: alpha\n", "AC-1: tests/test_beta.py::test_x\n", "does not belong"),
    ("work: beta\n", "Usability: usable — verified\n", "does not belong"),
])
def test_live_acceptance_requires_own_code_reports(ui_project, headers, body, reason):  # noqa: F811
    from test_ui_evidence import _enable_live, _live_accept, _pair, _tier2, _write

    _enable_live(ui_project)
    files = _pair("alpha")
    rel = ".process-work/plans/2026-12-01-alpha.md"
    plan = PLAN.replace("#7", "#10")
    _tier2(ui_project, files, report=False, slug="alpha", **{
        rel: plan, ".process-work/plans/2026-12-02-beta.md": plan,
        "tests/test_alpha.py": PY_T, "tests/test_beta.py": PY_T,
    })
    _live_accept(ui_project, rel=rel, files=files)
    report = ".process-work/reviews/alpha-r1.md"
    paths = ["--with", report]
    if "AC-1:" not in body:
        clean = ".process-work/reviews/alpha-code-r1.md"
        _write(ui_project, clean, "work: alpha\nround: 1\n\nAC-1: tests/test_alpha.py::test_x\n")
        paths += ["--with", clean]
    _write(ui_project, report, f"{headers}round: 1\n\n{body}")
    result = _attest(ui_project, *paths, "--commit", work="alpha")
    assert result.returncode == 1 and f"`{report}`" in result.stderr and reason in result.stderr, result.stderr
    if reason == "phase: plan":
        assert f"`{report}` has a usability veto" in result.stderr, result.stderr


MERGE_CONFIG = {"merge_suite": "python -B -m pytest -q tests/test_widget.py"}
CONTROL_INPUTS = (
    "docs/process/model-policy.json", ".copier-answers.yml", "docs/process/testing.local.json",
    "docs/process/gate-changes.local.jsonl", "docs/process/optimization.local.json",
)


def _merge_config(repo, config, *, files=None):
    """Put the suite at the fork so configuring it does not turn product work into gate code."""
    branch = _git(repo, "branch", "--show-current")
    _git(repo, "checkout", "-q", "main")
    cfg = repo / "docs/process/testing.local.json"
    cfg.write_text(json.dumps(config))
    for rel, body in (files or {}).items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    _git(repo, "add", str(cfg), *(files or {}))
    _git(repo, "commit", "-qm", "configure the fixture suite")
    _git(repo, "checkout", "-q", branch)
    _git(repo, "merge", "-qm", "bring in suite config", "main")


def _certify_merge(repo, result="merge certificate written"):
    run = subprocess.run([sys.executable, "scripts/process/test_select.py", "run", "--class", "merge",
                          "--certify"], cwd=repo, capture_output=True, text=True)
    if result:
        assert run.returncode == 0 and result in run.stdout, run.stdout + run.stderr
    else:
        assert run.returncode != 0 and "merge certificate written" not in run.stdout
    return run


def _bound_report(repo, *, base=None, head=None, work="widget", verdict="verdict: pass",
                  body="The widget returns the expected value from its public function.", header="",
                  claim="", hidden=False):
    fork, tip = _range(repo)
    rel = _report(repo)
    bindings = f"work: {work}\n{verdict}\nartifact: base={base or fork} head={head or tip}{header}\n"
    if hidden:
        bindings = f"<!--\n{bindings}-->\n"
    (repo / rel).write_text(f"# Review\n{bindings}\n{body}\n{claim}\n")
    return rel


def _supervised_report(repo, work="widget", criteria=()):
    from _helpers import load_script

    codex = load_script(repo / "scripts/process/_dispatch_codex.py")
    base, head = _range(repo)
    rel = _report(repo)
    record = {"branch": "7-widget", "issue": 7, "model": "gpt-5.3-codex",
              "binding": {"base": base, "head": head, "diff_sha256": "1" * 64},
              "invocation": "fixture", "result_sha256": "2" * 64}
    result = {"verdict": "pass", "findings": [], "criteria": list(criteria)}
    (repo / rel).write_text(codex._report_text(record, result, work=work, plan_review=False))
    return rel


@pytest.mark.parametrize("case", ["supervised", "phased-issue", "verdict-only", "multiple", "carry"])
def test_light_report_ineligibility_preserves_complete_trace(repo, case):
    """AC-11/14: existing review reports can still prove every criterion without a suite."""
    claim = "AC-1: tests/test_widget.py::test_widget"
    if case == "carry":
        _passed(repo)
        _fix(repo)
        rel = _carrying(repo, body="", header="work: widget\nverdict: pass\n")
    elif case in {"supervised", "phased-issue"}:
        _fix(repo, "test_widget.py", TEST)
        claim = "AC-1: test_widget.py::test_widget"
        if case == "phased-issue":
            _fix(repo, ".process-work/plans/archive/2026-01-01-older.md", PLAN)
        rel = _supervised_report(repo, "7", [claim])
    elif case == "verdict-only":
        rel = _report(repo)
        (repo / rel).write_text(f"verdict: pass\n\n{claim}\n")
    else:
        rel = _bound_report(repo, claim=claim)
    flags = ["--with", rel]
    if case == "multiple":
        other = ".process-work/reviews/other.md"
        (repo / other).write_text("Review confirms the result independently.\n")
        flags += ["--with", other]
    result = _attest(repo, *flags, "--commit")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("fields", [
    {"verdict": "verdict: block"}, {"work": "other"}, {"hidden": True},
    {"header": " bad-token"}, {"header": "\nphase: plan"},
    {"verdict": "review: **pass** extra"},
    {"verdict": "review: pass, actually block"},
    {"verdict": "review: PASS extra"},
    {"verdict": "review: BLOCK\nverdict: pass"},
])
def test_explicit_report_conflict_cannot_fallback_to_a_complete_trace(repo, fields):
    """AC-11: a complete trace cannot override conflicting binding metadata."""
    rel = _bound_report(repo, claim="AC-1: tests/test_widget.py::test_widget", **fields)
    result = _attest(repo, "--with", rel, "--commit")
    assert result.returncode == 1, result.stdout + result.stderr


@pytest.mark.parametrize("case", [
    "bound", "supervised", "review-pass", "no-suite", "wrong-tree", "wrong-plan-tree", "wrong-suite", "red", "legacy", "header-only",
    "empty", "no-report", "spent", "foreign", "ambiguous-work", "repeated", "contradictory", "hidden", "plan-phase",
    "off-range", "placeholder", "fenced", "missing-test", "skipped-test", "unproven", "struck",
    "light-skip", "full-skip", "invalid-env", "scoped", "remote", "stack-only",
])
def test_light_tier2_requires_visible_report_and_exact_merge_certificate(repo, monkeypatch, case):
    """AC-11: light proof is a matching run and a fresh, substantive report for this range."""
    cfg = dict(MERGE_CONFIG)
    if case in {"no-suite", "legacy"}:
        cfg = {}
    elif case == "scoped":
        cfg["merge_scope"] = ["echo", "unit"]
    elif case == "remote":
        cfg["lanes"] = {"full": {"host": "buildbox", "remote_root": "/remote/widget"}}
    elif case == "stack-only":
        cfg = {"stacks": {"app": {"paths": ["widget.py"], "runner": ["echo", "{paths}"],
                                  "tests": ["tests/test_widget.py"]}}}
    elif case == "invalid-env":
        cfg["certificate_env"] = ["WIDGET_TEST_FILTER"]
    _merge_config(repo, cfg)
    if case == "bound":
        planned_test = PLAN.replace("answer 42.", "answer 42. `tests/test_widget.py::test_widget`")
        _fix(repo, ".process-work/plans/2026-10-14-widget.md", planned_test)
    if case == "ambiguous-work":
        _fix(repo, ".process-work/plans/2026-10-14-other.md", PLAN)
    if case == "supervised":
        _fix(repo, "test_widget.py", TEST)
    if case == "red":
        _fix(repo, body="def widget():\n    return 41\n")
    if case == "skipped-test":
        _fix(repo, "tests/test_widget.py", TEST + "\nimport pytest\n\n"
             "@pytest.mark.skip\ndef test_skipped():\n    assert False\n")
    if case in {"struck", "light-skip", "full-skip"}:
        name = ".process-work/plans/2026-10-14-widget.md"
        text = (repo / name).read_text()
        if case == "struck":
            text += "\nAC-2: struck — moved to another route\n"
        else:
            text += "\nskipped ac-trace work=widget: accepted evidence waiver\n"
            if case == "full-skip":
                text = text.replace("tier: 2", "tier: 3") + "\nREFUTE work=widget round=1: checked\n"
        _fix(repo, name, text)
    if case not in {"no-suite", "legacy", "remote", "scoped", "stack-only"}:
        _certify_merge(repo, None if case == "red" else "merge certificate written")
    if case == "wrong-tree":
        _fix(repo)
    if case == "wrong-plan-tree":
        _fix(repo, ".process-work/plans/2026-10-14-widget.md", PLAN + "\nA changed plan.\n")
    if case == "wrong-suite":
        # The reviewed head owns the command. A worktree suite cannot supply its proof.
        import hashlib

        cert, = (repo / ".git/process-certificates/merge").iterdir()
        other_suite = MERGE_CONFIG["merge_suite"] + " --disable-warnings"
        other_hash = hashlib.sha256(other_suite.encode()).hexdigest()[:16]
        alternate = cert.with_name(f"{cert.name.split('-')[0]}-{other_hash}")
        alternate.write_text(json.dumps(json.loads(cert.read_text()) | {"evidence": other_suite}))
        cert.unlink()
    if case == "invalid-env":
        monkeypatch.setenv("WIDGET_TEST_FILTER", "unit")
    claim = {
        "missing-test": "AC-39: tests/test_widget.py::test_does_not_exist",
        "skipped-test": "AC-39: tests/test_widget.py::test_skipped",
        "unproven": "AC-39: unproven",
        "struck": "AC-2: tests/test_widget.py::test_widget",
    }.get(case, "")
    fields = {
        "review-pass": {"verdict": "review: pass"},
        "header-only": {"body": ""},
        "placeholder": {"body": "TBD"},
        "fenced": {"body": "```\nThe code looks correct.\n```"},
        "foreign": {"work": "other"},
        "ambiguous-work": {"work": "#7"},
        "repeated": {"header": "\nartifact: base=" + "1" * 40 + " head=" + "2" * 40},
        "contradictory": {"verdict": "verdict: block"},
        "plan-phase": {"header": "\nphase: plan"},
        "hidden": {"hidden": True},
        "off-range": {"head": _git(repo, "rev-parse", "HEAD^1")},
    }.get(case, {})
    if case in {"light-skip", "full-skip", "no-report"}:
        flags = ()
    elif case == "legacy":
        flags = ("--with", _report(repo))
    elif case == "supervised":
        # A structured claim for another ID supplies the body, while the missing
        # required AC-1 distinguishes light evidence from the legacy route.
        flags = ("--with", _supervised_report(repo, criteria=["AC-2: test_widget.py::test_widget"]))
    else:
        rel = _bound_report(repo, claim=claim, **fields)
        if case == "empty":
            (repo / rel).write_text("")
        if case == "spent":
            first = _attest(repo, "--with", rel, "--commit")
            assert first.returncode == 0, first.stderr
            # Reuse the report and its reviewed range; the attestation commit alone changes HEAD.
            base, head = _range(repo)
            result = _attest(repo, "--with", rel, "--base", base, "--head",
                             _git(repo, "rev-parse", f"{head}^"))
            assert result.returncode == 1, result.stdout
            return
        flags = ("--with", rel)
    r = _attest(repo, *flags, "--commit", tier="3" if case == "full-skip" else "2")
    good = case in {"bound", "supervised", "review-pass", "legacy", "full-skip"}
    assert (r.returncode == 0) is good, r.stdout + r.stderr
    if case == "bound":
        remote = repo.parent / "origin.git"
        _git(repo, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(repo, "remote", "add", "origin", str(remote))
        _git(repo, "push", "--no-verify", "-q", "origin", "main")
        hook = subprocess.run([sys.executable, "-B", "scripts/process/install_hooks.py"],
                              cwd=repo, capture_output=True, text=True)
        assert hook.returncode == 0, hook.stderr
        _git(repo, "mv", ".process-work/plans/2026-10-14-widget.md",
             ".process-work/plans/archive/2026-10-14-widget.md")
        _git(repo, "commit", "-qm", "archive the reviewed plan")
        from test_pre_push import _git as push_git

        rr = push_git(repo, repo.parent, "push", "origin", "HEAD:main",
                      env={"PROCESS_MERGE_ROUTE": "train"}, check=False)
        assert rr.returncode == 0, rr.stdout + rr.stderr


@pytest.mark.parametrize("path", [*CONTROL_INPUTS, "renamed-control", "tier3"])
def test_control_inputs_and_tier_three_keep_full_trace(repo, path):
    """AC-12: classify the old side of a rename and each policy/runner control input."""
    _merge_config(repo, MERGE_CONFIG)
    plan = ".process-work/plans/2026-10-14-widget.md"
    text = (repo / plan).read_text() + "\nREFUTE work=widget round=1: examined the whole change\n"
    tier = "3" if path == "tier3" else "2"
    _fix(repo, plan, text.replace("tier: 2", f"tier: {tier}"))
    if path == "renamed-control":
        _git(repo, "mv", ".copier-answers.yml", "docs/old-module-manifest.yml")
        _git(repo, "commit", "-qm", "move the control input")
    elif path != "tier3":
        p = repo / path
        _fix(repo, path, (p.read_text() if p.exists() else "") + "\n")
    _certify_merge(repo)
    r = _attest(repo, "--with", _bound_report(repo), tier=tier)
    assert r.returncode == 1 and "AC-1 has no line" in r.stderr, r.stderr
    assert "has no REFUTE" not in r.stderr, r.stderr


def test_tier2_policy_rows_only_owe_class_test_and_root_cause_for_gate_code(ev_mod, render, tmp_path):
    """AC-13: both primary policy variants and the built-in defaults share the obligation."""
    ev, default = ev_mod
    custom = render(tmp_path, {"project_name": "d", "harness": "antigravity"})
    wanted = {"root-cause": ({"fix_streak": 3, "tier_from": 3}, {"fix_streak": 3, "gate_code": True}),
              "class-test": ({"blocked_rounds": 1, "tier_from": 3}, {"blocked_rounds": 1, "gate_code": True})}
    for path in (default, custom):
        rows = json.loads((path / "docs/process/model-policy.json").read_text())["review_evidence"]["required_records"]
        assert rows == ev.DEFAULTS["required_records"]
        for kind, choices in wanted.items():
            assert [r["when"] for r in rows if r["kind"] == kind] == list(choices)
    facts = {**OK_CODE, "fix_streak": 3, "blocked_rounds": 1, "class_test_open": ("1 (missing)",),
             "refute": True, "cross_model": True}
    assert ev._owed_records(ev.Evidence(**facts)) == []
    for changes in ({"tier": 3}, {"gate_code": True}, {"gate_code": None}):
        result = ev._owed_records(ev.Evidence(**(facts | changes)))
        if changes.get("gate_code", False) is None:
            assert any("could not list" in line for line in result)
        else:
            assert any("ROOT-CAUSE" in line for line in result)
            assert any("class test" in line for line in result)


@pytest.mark.parametrize("case", [
    "50-lines", "51-lines", "cumulative", "plan-budget", "latest-block", "older-pass", "no-anchor",
    "tier3", "gate", "runner", "ci", "manifest", "suite", "binary", "review-binary", "gitlink",
    "same-family", "unknown-family", "two-reports", "hidden-base", "old-certificate", "wrong-branch",
])
def test_tier2_post_pass_delta_requires_a_valid_anchor_and_exact_proof(repo, ev_mod, case):
    """L-C1 and AC-14–16: an ordinary REVIEW of P..H requires the exact trusted anchor."""
    _merge_config(repo, MERGE_CONFIG)
    now = dt.datetime.now(dt.timezone.utc)
    if case != "unknown-family":
        _row(repo, "gpt-5.3-codex", epoch=now.timestamp())
    if case == "no-anchor":
        passed = _range(repo)[1]
    else:
        _passed(repo, extra="Review covered the upstream fixture.\n" * 60
                if case in {"50-lines", "51-lines", "cumulative"} else "")
        passed = _git(repo, "rev-parse", "HEAD^")
        if case == "50-lines":
            screenshot = ".process-work/reviews/widget.png"
            (repo / screenshot).write_bytes(b"\x00fixture screenshot")
            _git(repo, "add", screenshot)
            _git(repo, "commit", "--amend", "--no-edit", "-q")
    if case == "wrong-branch":
        _git(repo, "checkout", "-qb", "sibling", "main")
        _fix(repo, ".process-work/plans/2026-10-14-widget.md", PLAN)
        _fix(repo, "widget.py", "def widget():\n    return 42\n")
        _row(repo, "gpt-5.3-codex", epoch=now.timestamp())
    if case == "old-certificate":
        _certify_merge(repo)
    if case in {"50-lines", "51-lines", "cumulative"}:
        count = {"51-lines": 51, "cumulative": 30, "50-lines": 50}[case]
        payload = "".join(f"value_{i} = {i}\n" for i in range(count))
        _fix(repo, "more.py", payload)
        if case == "cumulative":
            _fix(repo, "more.py", payload + "".join(f"other_{i} = {i}\n" for i in range(21)))
    elif case == "plan-budget":
        _fix(repo, PLAN_FILE, PLAN2 + "Further plan context.\n" * 51)
    elif case in {"binary", "review-binary"}:
        binary = "data.bin" if case == "binary" else ".process-work/reviews/new.png"
        (repo / binary).write_bytes(b"\x00fixture")
        _git(repo, "add", binary)
        _git(repo, "commit", "-qm", "fix binary data")
    elif case == "gitlink":
        _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{passed},dependency")
        _git(repo, "commit", "-qm", "fix dependency")
    else:
        paths = {"gate": "scripts/process/local-gate.py", "runner": "pytest.ini",
                 "ci": ".github/workflows/local.yml", "manifest": ".copier-answers.yml",
                 "suite": "docs/process/testing.local.json"}
        if case in paths:
            p = repo / paths[case]
            _fix(repo, paths[case], (p.read_text() if p.exists() else "") + "\n")
        else:
            _fix(repo)
    head = _range(repo)[1]
    if case == "gitlink":
        ev, _ = ev_mod
        assert ev._delta_paths_problem(repo, passed, head) == "the fix changes the gitlink dependency"
    if case == "latest-block":
        result = _attest(repo, "--verdict", "block", "--round", "1", "--commit")
        assert result.returncode == 0, result.stderr
    if case == "older-pass":
        result = _attest(repo, "--with", _carrying(repo, carries=False,
                         body="AC-1: tests/test_widget.py::test_widget\nAC-2: tests/test_widget.py::test_b\n"),
                         "--commit")
        assert result.returncode == 0, result.stderr
        _fix(repo, "other.py", "value = 1\n")
        head = _range(repo)[1]
    if case not in {"old-certificate", "gitlink", "wrong-branch"}:
        _certify_merge(repo)
    report = _bound_report(repo, base=passed, head=head, hidden=case == "hidden-base")
    flags = ["--with", report]
    if case == "two-reports":
        another = ".process-work/reviews/other.md"
        (repo / another).write_text((repo / report).read_text() + "\nOne more observation.\n")
        flags += ["--with", another]
    before = _git(repo, "rev-parse", "HEAD")
    rr = _attest(repo, *flags, "--base", passed, "--head", head, "--commit",
                 tier="3" if case == "tier3" else "2",
                 model="gpt-5.3-codex" if case == "same-family" else "claude-opus-5")
    if case != "50-lines":
        assert rr.returncode != 0, rr.stdout + rr.stderr
        assert _git(repo, "rev-parse", "HEAD") == before
        if case in {"51-lines", "cumulative", "plan-budget"}:
            assert "changes 51 lines (limit 50)" in rr.stderr, rr.stderr
        if case == "review-binary":
            assert "includes a binary" in rr.stderr, rr.stderr
        return
    assert rr.returncode == 0, rr.stdout + rr.stderr
    assert f"base={passed} head={head}" in rr.stdout and "verdict=pass" in rr.stdout
    gate = subprocess.run([sys.executable, "scripts/process/check_review.py"],
                          cwd=repo, capture_output=True, text=True)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "is not the fork point" not in gate.stdout


def _gate_result(repo):
    return subprocess.run([sys.executable, "scripts/process/check_review.py"],
                          cwd=repo, capture_output=True, text=True)


def _commit_delta_proof(repo, ev, base, head, *, tier="2", family="cross", report="visible",
                        author="own", reviewer="gpt"):
    """Feed the gate a committed candidate independently of writer validation."""
    path = repo / _bound_report(repo, base=base, head=head, hidden=report == "hidden")
    if report == "missing":
        path.unlink()
    verdict = REV.format(b=base, h=head).replace("tier=2", f"tier={tier}")
    measured = FAM.format(t=tier, b=base, h=head, tree=ev.evidence_tree_at(repo, head), rel=family)
    measured = measured.replace("author=own reviewer=gpt",
                                f"author={reviewer if family == 'same' else author} reviewer={reviewer}")
    _append(repo, ".process-work/journal/delta-fixture.md", verdict,
            *([measured] if family is not None else []), commit="review: candidate delta proof")


@pytest.mark.parametrize("case", ["too-large", "no-family", "same-family", "empty-author",
                                  "empty-author-item", "empty-reviewer", "no-report", "hidden-report", "tier3"])
def test_review_gate_refuses_unqualified_tier2_delta_records(repo, ev_mod, case):
    """L-C1 and AC-14–16: slicing a REVIEW record keeps the fork guard in force."""
    ev, _ = ev_mod
    _passed(repo)
    passed = _git(repo, "rev-parse", "HEAD^1")
    _fix(repo, "more.py", "value = 1\n" * (51 if case == "too-large" else 1))
    head = _range(repo)[1]
    _commit_delta_proof(repo, ev, passed, head, tier="3" if case == "tier3" else "2",
                        report={"no-report": "missing", "hidden-report": "hidden"}.get(case, "visible"),
                        family={"no-family": None, "same-family": "same"}.get(case, "cross"),
                        author={"empty-author": "", "empty-author-item": "own,"}.get(case, "own"),
                        reviewer="" if case == "empty-reviewer" else "gpt")
    gate = _gate_result(repo)
    assert gate.returncode == 1 and "is not the fork point" in gate.stdout, gate.stdout + gate.stderr


@pytest.mark.parametrize("case", ["chained", "gate-anchor", "tier3-anchor", "tier3-plan", "removed-exception"])
def test_delta_requires_a_full_product_tier2_anchor_at_writer_and_gate(repo, ev_mod, case):
    """L-C1 and AC-14–16: the latest pass must cover the Tier 2 work from its fork."""
    ev, _ = ev_mod
    _merge_config(repo, MERGE_CONFIG)
    _row(repo, "gpt-5.3-codex")
    if case == "gate-anchor":
        _full_trace(repo)
    if case in {"tier3-anchor", "tier3-plan"}:
        plan = PLAN if case == "tier3-anchor" else PLAN.replace("tier: 2", "tier: 3")
        plan += "\nREFUTE work=widget round=1: audited\n"
        _fix(repo, PLAN_FILE, plan)
        passed = _range(repo)[1]
        result = _attest(repo, "--with", _report(repo), "--commit", tier="3" if case == "tier3-anchor" else "2")
        assert result.returncode == 0, result.stdout + result.stderr
        _fix(repo, PLAN_FILE, PLAN)
    else:
        _passed(repo, plan=PLAN2 + ("\nREFUTE work=widget round=1: audited\n" if case == "gate-anchor" else ""))
        passed = _git(repo, "rev-parse", "HEAD^1")
    if case == "chained":
        _fix(repo, "first.py", "first = 1\n" * 30)
        first = _range(repo)[1]
        _certify_merge(repo)
        result = _attest(repo, "--with", _bound_report(repo, base=passed), "--base", passed, "--head", first, "--commit")
        assert result.returncode == 0, result.stdout + result.stderr
        passed = first
        _fix(repo, "second.py", "second = 2\n" * 30)
    elif case == "gate-anchor":
        skipped = "\nimport pytest\n\n@pytest.mark.skip\ndef test_b():\n    assert False\n"
        _fix(repo, "tests/test_widget.py", TEST + skipped)
        _fix(repo, PLAN_FILE, PLAN2)
    elif case == "removed-exception":
        exception = ".process-work/journal/exception-fixture.md"
        _append(repo, exception, "REVIEW-EXCEPTION work=widget round=1: deliberate override",
                commit="review: log exception")
    else:
        _fix(repo)
    head = _range(repo)[1]
    _certify_merge(repo)
    if case == "removed-exception":
        _git(repo, "rm", exception)
        _git(repo, "commit", "-qm", "remove the journal shard")
    result = _attest(repo, "--with", _bound_report(repo, base=passed, head=head),
                     "--base", passed, "--head", head, "--commit")
    assert result.returncode == 1 and "review the full range" in result.stderr, result.stdout + result.stderr
    if case == "gate-anchor":
        assert "has no REFUTE" in result.stderr and "AC-2 has no line" in result.stderr, result.stderr
    _commit_delta_proof(repo, ev, passed, head)
    gate = _gate_result(repo)
    assert gate.returncode == 1 and "is not the fork point" in gate.stdout, gate.stdout + gate.stderr


def test_delta_filters_a_spent_report_from_before_its_passed_head(repo):
    """AC-11/14: a report removed before P remains spent when it rides a delta."""
    _merge_config(repo, MERGE_CONFIG)
    _row(repo, "gpt-5.3-codex")
    old = _report(repo)
    old_body = (repo / old).read_text()
    result = _attest(repo, "--with", old, "--commit")
    assert result.returncode == 0, result.stderr
    _git(repo, "rm", old)
    _git(repo, "commit", "-qm", "remove old report")
    _passed(repo)
    passed = _git(repo, "rev-parse", "HEAD^1")
    _git(repo, "rm", old)
    _git(repo, "commit", "-qm", "remove the current report")
    _fix(repo)
    _certify_merge(repo)
    head = _range(repo)[1]
    _row(repo, "gpt-5.3-codex")
    fresh = _bound_report(repo, base=passed)
    (repo / FIX_REPORT).write_text((repo / fresh).read_text())
    (repo / old).write_text(old_body)
    result = _attest(repo, "--with", old, "--with", FIX_REPORT, "--base", passed, "--head", head, "--commit")
    assert result.returncode == 0 and "earlier pass's report" in result.stderr, result.stdout + result.stderr


def _move_latest_journal_shard(repo):
    paths = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").splitlines()
    shard, = (p for p in paths if p.startswith(".process-work/journal/"))
    _git(repo, "mv", shard, str(Path(shard).with_name("compacted.md")))
    _git(repo, "commit", "-qm", "move journal records to the compacted shard")


def test_review_gate_accepts_a_delta_after_journal_shard_move(repo):
    """AC-14–16: find the original attestation when its records moved to another shard."""
    _merge_config(repo, MERGE_CONFIG)
    _row(repo, "gpt-5.3-codex")
    _passed(repo)
    passed = _git(repo, "rev-parse", "HEAD^1")
    _fix(repo)
    _certify_merge(repo)
    head = _range(repo)[1]
    result = _attest(repo, "--with", _bound_report(repo, base=passed),
                     "--base", passed, "--head", head, "--commit")
    assert result.returncode == 0, result.stdout + result.stderr
    gate = _gate_result(repo)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    _move_latest_journal_shard(repo)
    gate = _gate_result(repo)
    assert gate.returncode == 0, gate.stdout + gate.stderr


def test_delta_anchor_after_a_journal_move_uses_the_latest_verdict(repo, ev_mod):
    """AC-14–16: round ties survive compaction in their original attestation order."""
    ev, _ = ev_mod
    _passed(repo)
    fork, attestation = _range(repo)
    passed = _git(repo, "rev-parse", f"{attestation}^1")
    _fix(repo)
    first = _range(repo)[1]
    _commit_delta_proof(repo, ev, passed, first)
    # Consolidate both passes into one shard, with the older pass first.
    shards = sorted((repo / ".process-work/journal").rglob("*.md"))
    delta = repo / ".process-work/journal/delta-fixture.md"
    compacted = repo / ".process-work/journal/compacted.md"
    compacted.write_text("\n".join(p.read_text() for p in shards if p != delta) + "\n" + delta.read_text())
    _git(repo, "rm", "--", *(str(p.relative_to(repo)) for p in shards))
    _git(repo, "add", "--", str(compacted.relative_to(repo)))
    _git(repo, "commit", "-qm", "compact the review journal")
    _fix(repo, "other.py", "value = 1\n")
    head = _range(repo)[1]
    assert ev.delta_review_problem(repo, fork, passed, head, head, "widget") == (
        "the latest pass does not bind this passed head")


@pytest.mark.parametrize("case", ["binary", "over-budget"])
def test_journal_move_keeps_later_bookkeeping_in_the_delta(repo, ev_mod, case):
    """AC-14–16: the first attestation fixes the baseline for later bookkeeping."""
    ev, _ = ev_mod
    _passed(repo)
    fork, attestation = _range(repo)
    passed = _git(repo, "rev-parse", f"{attestation}^1")
    report = repo / ".process-work/reviews/later-artifact.md"
    report.write_bytes(b"\0fixture\n" if case == "binary" else b"Additional context\n" * 51)
    _git(repo, "add", "--", str(report.relative_to(repo)))
    _git(repo, "commit", "-qm", "record the later review artifact")
    shard, = (repo / ".process-work/journal").rglob("*.md")
    _git(repo, "mv", str(shard), str(shard.with_name("compacted.md")))
    _git(repo, "commit", "-qm", "move the anchor journal entries")
    _fix(repo)
    head = _range(repo)[1]
    problem = ev.delta_review_problem(repo, fork, passed, head, head, "widget")
    assert ("includes a binary" if case == "binary" else "limit 50") in problem


def test_delta_anchor_keeps_the_exception_from_its_original_attestation(repo, ev_mod):
    """AC-14–16: the anchor itself must have been an independent pass."""
    ev, _ = ev_mod
    fork, passed = _range(repo)
    shard = ".process-work/journal/widget.md"
    verdict = REV.format(b=fork, h=passed)
    _append(repo, shard, verdict, "REVIEW-EXCEPTION work=widget round=1: deliberate override",
            commit="review: record a pass with an owner exception")
    _fix(repo, shard, verdict + "\n")
    _fix(repo)
    head = _range(repo)[1]
    assert ev.delta_review_problem(repo, fork, passed, head, head, "widget") == "the latest pass has an owner exception"


@pytest.mark.parametrize("route", ["light", "delta"])
def test_design_notes_do_not_claim_an_issue_for_review_evidence(repo, route):
    """AC-11 and AC-14–16: design docs are outside the plan inventory."""
    _merge_config(repo, MERGE_CONFIG)
    _row(repo, "gpt-5.3-codex")
    _fix(repo, ".process-work/plans/design-widget.md", "# Widget design notes\n\nissue: #7\n")
    if route == "delta":
        _passed(repo)
        base = _git(repo, "rev-parse", "HEAD^1")
        _fix(repo)
    else:
        base = _range(repo)[0]
    _certify_merge(repo)
    head = _range(repo)[1]
    result = _attest(repo, "--with", _bound_report(repo, base=base, head=head, work="7"),
                     "--base", base, "--head", head, "--commit", work="7")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("other", ["block", "delta-pass", "ambiguous-anchor", "none"])
def test_delta_anchor_accounts_for_aliases_removed_since_the_pass(repo, ev_mod, other):
    """AC-14–16: dropping an alias cannot change which verdict anchors a delta."""
    ev, _ = ev_mod
    plan = PLAN2.replace("issue: #7", "issue: #7\nissue: #8")
    if other == "ambiguous-anchor":
        _fix(repo, ".process-work/plans/2026-10-15-other.md", PLAN)
    _passed(repo, plan=plan)
    fork, _ = _range(repo)
    passed = _git(repo, "rev-parse", "HEAD^1")
    if other == "block":
        record = REV.format(b=fork, h=passed).replace("verdict=pass round=1", "verdict=block round=2")
    elif other == "delta-pass":
        _fix(repo)
        record = REV.format(b=passed, h=_range(repo)[1]).replace("round=1", "round=2")
    if other in {"block", "delta-pass"}:
        _append(repo, ".process-work/journal/alias.md", record.replace("work=widget", "work=7"),
                commit="review: record another verdict")
    if other == "ambiguous-anchor":
        _git(repo, "rm", ".process-work/plans/2026-10-15-other.md")
    _fix(repo, PLAN_FILE, plan.replace("issue: #7\n", ""))
    head = _range(repo)[1]
    assert ev.delta_review_problem(repo, fork, passed, head, head, "widget") == {
        "block": "the latest verdict is a block",
        "delta-pass": "the latest pass does not bind this passed head",
        "ambiguous-anchor": "the plan's work aliases are ambiguous",
        "none": "",
    }[other]


def test_delta_checks_immutable_commit_ids(repo, ev_mod):
    ev, _ = ev_mod
    fork, head = _range(repo)
    assert ev.delta_review_problem(repo, fork, "HEAD", head, head, "widget") == "the fix range needs full commit ids"
    assert ev._delta_paths_problem(repo, "main", "HEAD") == "the fix range needs full commit ids"


@pytest.mark.parametrize("claim,reason", [
    ("tests/test_widget.py::test_widget", "AC-2 is struck, yet its report line names a test"),
    ("unproven", "AC-2 is unproven"),
])
def test_legacy_struck_claim_refuses_once(repo, claim, reason):
    """AC-11: report one contradiction for a legacy claim against a struck criterion."""
    _fix(repo, PLAN_FILE, PLAN + "\nAC-2: struck — moved to another route\n")
    report = _report(repo, f"AC-1: tests/test_widget.py::test_widget\nAC-2: struck\nAC-2: {claim}\n")
    result = _attest(repo, "--with", report)
    assert result.returncode == 1 and result.stderr.count(reason) == 1, result.stderr


@pytest.mark.parametrize("gate,expected", [(True, True), (None, True), (False, False)])
def test_full_trace_duty_for_gate_and_unknown_fact(ev_mod, gate, expected):
    mod, _ = ev_mod
    assert mod.full_duty(mod.Evidence(**(OK_CODE | {"gate_code": gate}))) is expected
    assert all(mod.is_gate_path(path) for path in CONTROL_INPUTS)


@pytest.mark.parametrize("gate_code", [False, True])
def test_missing_acceptance_criteria_advice_matches_the_evidence_duty(ev_mod, gate_code):
    """AC-11–13: suggest an AC-trace skip only where the writer honors one."""
    ev, _ = ev_mod
    evidence = ev.Evidence(**(OK_CODE | {"gate_code": gate_code, "plan_acs": frozenset(), "claims": {}}))
    advice, = (p for p in ev._decide_code(evidence) if "names no acceptance criterion" in p)
    assert "name them in the plan" in advice
    if gate_code:
        assert "commit `skipped ac-trace" in advice
    else:
        assert "skipped ac-trace" not in advice and "matching merge certificate" in advice


@pytest.mark.parametrize("field,path", [
    ("runner", "backend/run-widget.sh"), ("full", "backend/full-widget.sh"),
    ("select", "tools/select-widget.py"), ("stack-preflight", "tools/check-stack.sh"),
    ("merge_scope", "tools/merge-stages.py"), ("frontend", "web/check-browser.sh"),
    ("generator", "tools/generate-widget.py"), ("cd-suite", "backend/check-merge.sh"),
    ("shell-wrapper", "backend/check-merge.sh"), ("compound-suite", "backend/check-merge.sh"),
    ("cd-suite-product", "widget.py"),
])
def test_delta_path_guard_resolves_configured_commands(repo, ev_mod, field, path):
    """AC-14–16: the delta path check follows configured runner locations."""
    ev, _ = ev_mod
    stack = {"paths": ["backend/"], "cwd": "backend", "runner": ["sh", "run-widget.sh", "{paths}"],
             "full": ["sh", "full-widget.sh"], "select": ["python3", "tools/select-widget.py"]}
    config = dict(MERGE_CONFIG, stacks={"backend": stack})
    if field == "stack-preflight":
        stack["preflight"] = ["sh", path]
    elif field == "merge_scope":
        config["merge_scope"] = ["python3", path]
    elif field == "frontend":
        config["frontend_lane"] = {"paths": ["web/"], "contract": ["web/contract/"],
                                   "excluded": ["web/private/"], "screens": ["start"], "suite": f"sh {path}"}
    elif field == "generator":
        config["ui_fixture"] = {"generator": ["python3", path], "min_longest": 40}
    elif field in {"cd-suite", "cd-suite-product"}:
        config["merge_suite"] = "cd backend && sh ./check-merge.sh"
    elif field == "shell-wrapper":
        config["merge_suite"] = "sh -c 'sh backend/check-merge.sh'"
    elif field == "compound-suite":
        config["merge_suite"] = "cd backend; sh ./check-merge.sh"
    _merge_config(repo, config)
    _, passed = _range(repo)
    _fix(repo, path, "# updated fixture\n")
    _, head = _range(repo)
    problem = ev._delta_paths_problem(repo, passed, head)
    if field == "cd-suite-product":
        assert problem == ""
    elif field in {"shell-wrapper", "compound-suite"}:
        assert problem == "cannot read the configured test runners"
    else:
        assert problem == f"the fix changes gate, runner or test configuration at {path}"


def test_delta_path_guard_resolves_runner_under_unnormalized_root(repo, ev_mod):
    """AC-14–16: the configured runner is guarded when the root contains `..`."""
    ev, _ = ev_mod
    path = "tools/check-widget.sh"
    _merge_config(repo, {"merge_suite": f"sh {path}"})
    _, passed = _range(repo)
    _fix(repo, path, "# updated runner\n")
    _, head = _range(repo)

    problem = ev._delta_paths_problem(repo / ".." / repo.name, passed, head)

    assert problem == f"the fix changes gate, runner or test configuration at {path}"


@pytest.mark.parametrize(("suite", "path"), [
    ("pytest --config-file=config/widget.ini", "config/widget.ini"),
    ("python3 -B -m pytest -c=config/widget.ini", "config/widget.ini"),
    ("cd backend && vitest run --config=config/browser.mts", "backend/config/browser.mts"),
    ("python3.14 -m tools.widget_suite", "tools/widget_suite.py"),
    ("python3 -m tools.widget_suite", "tools/widget_suite/__main__.py"),
    ("cd backend && python3 -Bm tools.widget_suite", "backend/tools/__init__.py"),
    ("pytest", ".pytest.toml"),
    ("pytest", "backend/pytest.toml"),
    ("vitest run", "web/vite.config.mts"),
])
def test_delta_path_guard_recognizes_module_and_config_paths(repo, ev_mod, suite, path):
    """AC-14–16: attached, module and auto-discovered inputs are review controls."""
    ev, _ = ev_mod
    _merge_config(repo, {"merge_suite": suite})
    _, passed = _range(repo)
    _fix(repo, path, "# updated review fixture\n")
    _, head = _range(repo)
    problem = ev._delta_paths_problem(repo, passed, head)
    assert problem == f"the fix changes gate, runner or test configuration at {path}"


@pytest.mark.parametrize("suite", ["python3.14 -Bc 'pass'", "node --eval '1'",
                                  "ruby -e '1'", "perl -e '1'"])
def test_delta_path_guard_refuses_inline_interpreter_commands(repo, ev_mod, suite):
    """AC-14–16: inline program text cannot declare the runner paths."""
    ev, _ = ev_mod
    _merge_config(repo, {"merge_suite": suite})
    _, passed = _range(repo)
    _fix(repo)
    _, head = _range(repo)
    assert ev._delta_paths_problem(repo, passed, head) == "cannot read the configured test runners"


@pytest.mark.parametrize("kind", ["configured-runner", "prior-bookkeeping-runner", "binary-with-text-attribute"])
def test_tier2_delta_refuses_effective_test_runners_and_binary_blobs(repo, kind):
    """L-C1: Git attributes and a custom runner name cannot change eligibility."""
    runner = (".process-work/reviews/check-widget.sh" if kind == "prior-bookkeeping-runner"
              else "scripts/check-widget.sh")
    shell = MERGE_CONFIG["merge_suite"] + "\n"
    if kind != "binary-with-text-attribute":
        _merge_config(repo, {"merge_suite": f"sh {runner}"}, files={runner: shell})
    else:
        _merge_config(repo, MERGE_CONFIG, files={".gitattributes": "*.blob diff\n"})
    _row(repo, "gpt-5.3-codex", epoch=dt.datetime.now(dt.timezone.utc).timestamp())
    _passed(repo)
    passed = _git(repo, "rev-parse", "HEAD^")
    if kind == "configured-runner":
        _fix(repo, runner, shell + "\n")
    elif kind == "prior-bookkeeping-runner":
        (repo / runner).write_text(shell + "# runner changed with the prior report\n")
        _git(repo, "add", runner)
        _git(repo, "commit", "--amend", "--no-edit", "-q")
        _fix(repo)
    else:
        (repo / "data.blob").write_bytes(b"\x00image")
        _git(repo, "add", "data.blob")
        _git(repo, "commit", "-qm", "fix binary data")
    _certify_merge(repo)
    head = _range(repo)[1]
    result = _attest(repo, "--with", _bound_report(repo, base=passed), "--base", passed, "--head", head)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "review the full range" in result.stderr, result.stderr


@pytest.mark.parametrize("kind", ["valid", "legacy", "table", "prose", "spec", "archive"])
def test_form_narrows_only_eligible_plan_mentions(repo, kind):
    """AC-1. Compare actual attest refusals at the committed plan."""
    from test_form import BASE_TEXT, PLAN as REL, sealed

    raw = BASE_TEXT + "\nBare prose cites AC9.\n\n"
    if kind in {"valid", "archive"}:
        raw += sealed("- AC-1: When active, the widget shall answer.\n"
                      "- AC-1: `tests/test_widget.py::test_widget`\n")
    elif kind == "table":
        raw += ("| Criterion | Requirement |\n| --- | --- |\n"
                "| AC-1 | The widget shall answer. |\n| AC-9 | The widget shall stay active. |\n")
    elif kind != "prose":
        raw += "- AC-1: When active, the widget shall answer.\n"
    _fix(repo, REL, raw)
    if kind in {"archive", "spec"}:
        old = repo / REL
        new = (old.parent / "archive" / old.name if kind == "archive"
               else repo / "specs/widget/plan.md")
        new.parent.mkdir(parents=True, exist_ok=True)
        _git(repo, "mv", str(old), str(new))
        if kind == "spec":
            new.write_text(BASE_TEXT + "\n" + sealed() + "\nBare AC9.\n")
            new.with_name("spec.md").write_text("## Acceptance\n\n- AC-10: The spec owns this.\n")
            _git(repo, "add", str(new.parent))
        _git(repo, "commit", "-qm", "move plan")
    result = _attest(repo, "--with", _report(repo), "--dry-run")
    if kind in {"valid", "archive"}:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 1 and "AC-9" in result.stderr, result.stderr
        if kind == "spec":
            assert "AC-10" in result.stderr


@pytest.mark.parametrize("external", [
    "- AC-9: When it closes, the widget shall flush.",
    "- `AC-9`: When it closes, the widget shall flush.",
    "| AC-9 | When it closes, the widget shall flush. |",
    "AC-9 | When it closes, the widget shall flush.",
    "- AC-9<!-- note\n-->: When it closes, the widget shall flush.",
    "- `AC-9`<!-- note\n-->: When it closes, the widget shall flush.",
    "AC-9<!-- note\n--> | When it closes, the widget shall flush.",
    "1. AC-9: When it closes, the widget shall flush.",
    "- **`AC-9`**: When it closes, the widget shall flush.",
    "- `AC-9:` When it closes, the widget shall flush.",
    "- *AC-9*: When it closes, the widget shall flush.",
    "> - AC-9: When it closes, the widget shall flush.",
])
def test_external_ac_disables_narrowing_and_fails_bound_gate(repo, external):
    """AC-2. Both readers judge the same bound plan."""
    from test_form import BASE_TEXT, PLAN as REL, sealed
    from test_plan_structure import _run

    raw = BASE_TEXT + "\n" + sealed("- AC-1: When active, the widget shall answer.\n"
                                    "- AC-1: `tests/test_widget.py::test_widget`\n")
    raw += "\n" + external + "\n"
    _fix(repo, REL, raw)
    result = _attest(repo, "--with", _report(repo), "--dry-run")
    assert result.returncode == 1 and "AC-9" in result.stderr, result.stderr
    gate = _run(repo)
    line = raw.splitlines().index(external.splitlines()[0]) + 1
    assert gate.returncode == 1 and f"{REL}:{line}: form" in gate.stdout, gate.stdout


@pytest.mark.parametrize("case", ["malformed", "duplicate", "reordered", "indented", "hidden",
                                  "hidden-line", "bad-seal", "bom", "replacement", "fenced", "empty"])
def test_invalid_criteria_block_preserves_old_reading_and_fails_bound_gate(repo, case):
    """AC-3."""
    from test_form import BASE_TEXT, PLAN as REL, TRACES, sealed
    from test_plan_structure import _run

    block = sealed()
    cases = {
        "malformed": block.replace("v1", "v2"),
        "duplicate": block + "\n" + block,
        "reordered": "<!-- /form:criteria -->\n" + block.split("<!-- /form:criteria -->")[0],
        "indented": "    " + block,
        "hidden": "<!--\n" + block,
        "hidden-line": sealed(TRACES.replace("- AC-1:", "<!-- - AC-1:", 1)),
        "bad-seal": block.replace("summary", "different"),
        "bom": block,
        "replacement": block + "\n�\n",
        "fenced": "```md\n" + block + "```\n",
        "empty": sealed(""),
    }
    raw = ("\ufeff" if case == "bom" else "") + BASE_TEXT + "\nBare AC9 is cited.\n\n" + cases[case]
    _fix(repo, REL, raw)
    result = _attest(repo, "--with", _report(repo), "--dry-run")
    assert result.returncode == 1 and "AC-9" in result.stderr, result.stderr
    gate = _run(repo)
    assert gate.returncode == 1 and "form" in gate.stdout, gate.stdout


def _install_form_hook(repo):
    import shlex
    import yaml

    cfg = yaml.safe_load((repo / ".pre-commit-config.yaml").read_text())
    entry = next((h["entry"] for r in cfg["repos"] for h in r["hooks"]
                  if h["id"] == "form-check"), "python scripts/process/form.py check --staged")
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {entry.split(' ', 1)[1]}\n")
    hook.chmod(0o755)
    return hook


@pytest.mark.parametrize(("name", "flags"), [
    ("widget.md", ("--commit",)),
    ("widget.md", ("--dry-run",)),
    ("widget.md", ("--commit", "--exception", "Owner accepts review exception")),
    ("widget.MD", ("--commit",)),
    ("widget.markdown", ("--commit",)),
    (r"sub\widget.md", ("--commit",)),
])
def test_attest_form_refuses_outside_evidence_before_journal_and_index_writes(repo, name, flags):
    """AC-14. The native hook would be too late to preserve the journal."""
    if "\\" in name and sys.platform == "win32":
        pytest.skip("Windows uses backslashes as path separators")
    _fix(repo, ".process-work/plans/2026-10-14-widget.md",
         PLAN.replace("tier: 2", "tier: 3") + "\nREFUTE work=widget round=1: survives: checked proof\n")
    hook = _install_form_hook(repo)
    base, head = _range(repo)
    path = (repo / _report(repo)).with_name(name)
    rel = path.relative_to(repo).as_posix()
    raw_header = (f"work: widget\nreview: lens\nmodel: claude-opus-5\n"
                  f"artifact: base={base} head={head}\nverdict: pass\n\n"
                  "<!-- form:report v1 -->\n# Review\n\nThe observed widget returns 42.\n\n")
    proof = "- AC-1: `tests/test_widget.py::test_widget`\n"
    path.write_text(raw_header + proof + "\n## Acceptance\n")
    (repo / "unrelated.txt").write_text("unrelated staged work")
    _git(repo, "add", "unrelated.txt")
    staged = _git(repo, "ls-files", "-s")
    journal = repo / ".process-work/journal"
    before = {p: p.read_bytes() for p in journal.rglob("*.md")}
    result = _attest(repo, "--with", rel, *flags, tier="3")
    assert result.returncode == 1 and "form" in result.stderr and "Acceptance" in result.stderr, result.stderr
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "ls-files", "-s") == staged
    assert {p: p.read_bytes() for p in journal.rglob("*.md")} == before
    assert hook.is_file()
    if flags == ("--commit",):
        path.write_text(raw_header + "## Acceptance\n\n" + proof)
        result = _attest(repo, "--with", rel, "--commit", tier="3")
        assert result.returncode == 0, result.stdout + result.stderr
        assert _git(repo, "diff", "--cached", "--name-only") == "unrelated.txt"


def test_legacy_bound_and_supervised_reports_still_commit(repo):
    """AC-8."""
    _install_form_hook(repo)
    base, head = _range(repo)
    legacy = _bound_report(repo, claim="AC-1: tests/test_widget.py::test_widget")
    path = repo / legacy
    path.write_text(path.read_text() + "\nFinding: `<!-- form:report v1 -->` is documented.\n")
    _git(repo, "add", legacy)
    _git(repo, "commit", "-qm", "docs: legacy report")
    result = _attest(repo, "--base", base, "--head", head, "--with", legacy, "--commit")
    assert result.returncode == 0, result.stderr
    for round_ in ("", "round: 2\n"):
        rel = _supervised_report(repo, criteria=["AC-1: tests/test_widget.py::test_widget"])
        path = repo / rel
        path.write_text(round_ + path.read_text())
        _git(repo, "add", rel)
        _git(repo, "commit", "-qm", "docs: supervised report")


@pytest.mark.parametrize("case", ["light", "optional", "plan", "strike"])
def test_form_verdict_exact_output_is_read_by_attest(repo, case):
    """AC-4/9."""
    from test_form import REPORT, new_report, ok, sealed

    if case in {"light", "optional"}:
        _merge_config(repo, MERGE_CONFIG)
        _certify_merge(repo, "merge certificate written")
    elif case == "strike":
        _fix(repo, ".process-work/plans/2026-10-14-widget.md",
             PLAN.split("- AC-1:")[0] + sealed("- AC-1: struck — Obsolete.\n"))
    phase = ("--plan-review",) if case == "plan" else ()
    verdict = () if case == "light" else ("--verdict", "block")
    ok(repo, *new_report(repo, "--out", REPORT, *verdict, *phase))
    path = repo / REPORT
    draft = path.read_text()
    assert [line for line in draft.splitlines() if line.startswith("verdict:")] == (
        ["verdict: block"] if verdict else [])
    path.write_text(draft.replace("## Acceptance", "Reviewed the widget's behaviour.\n\n## Acceptance"))
    if case == "optional":
        ok(repo, "evidence", "add", "--report", REPORT, "--ac", "39", "--unproven")
    ok(repo, "report", "verdict", "--report", REPORT, "pass")
    ok(repo, "check", "--report", REPORT)
    flags = ("--with", REPORT, "--dry-run")
    result = _attest(repo, *flags, plan_review=bool(phase))
    if case in {"light", "plan"}:
        assert result.returncode == 0, result.stdout + result.stderr
    elif case == "optional":
        assert result.returncode == 1 and "AC-39" in result.stderr, result.stderr
    else:
        assert result.returncode == 1 and "struck" in result.stderr, result.stderr
        ok(repo, "evidence", "add", "--report", REPORT, "--ac", "1", "--struck")
        result = _attest(repo, *flags)
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("case", ["eligible", "no-anchor", "plan"])
def test_report_new_uses_the_existing_tier2_post_pass_delta_rules(repo, case):
    """AC-6/9. A marked delta report can ride real attest on the supported route."""
    from test_form import form

    _merge_config(repo, MERGE_CONFIG)
    _row(repo, "gpt-5.3-codex", epoch=dt.datetime.now(dt.timezone.utc).timestamp())
    if case == "no-anchor":
        passed = _range(repo)[1]
    else:
        _passed(repo)
        passed = _git(repo, "rev-parse", "HEAD^")
    _fix(repo)
    head = _range(repo)[1]
    phase = ("--plan-review",) if case == "plan" else ()
    if case == "eligible":
        _certify_merge(repo)
    result = form(repo, "report", "new", "--work", "widget", "--reviewer", "lens",
                  "--model", "claude-opus-5", "--base", passed, "--head", head,
                  "--out", FIX_REPORT, "--verdict", "pass", *phase)
    if case != "eligible":
        assert result.returncode == 1 and not (repo / FIX_REPORT).exists(), result.stderr
        return
    assert result.returncode == 0, result.stderr
    path = repo / FIX_REPORT
    path.write_text(path.read_text().replace("## Acceptance", "Observed the widget.\n\n## Acceptance"))
    result = _attest(repo, "--base", passed, "--head", head, "--with", FIX_REPORT, "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr


# --- v2.135 U1.7/U1.8 (#563, #538): attest fixes behind plan_quality.attest_fixes -------------

def _arm_attest_fixes(repo):
    """Arm the flag where it is read: at the integration target (main), never on the branch."""
    _git(repo, "checkout", "-q", "main")
    (repo / "docs/process/plan-structure.local.json").write_text(
        json.dumps({"plan_quality": {"attest_fixes": True}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "arm attest_fixes")
    _git(repo, "checkout", "-q", "7-widget")


def _review_row(repo, model, phase="review", **fields):
    """A review session's own `pushed` row after its attest push (#563)."""
    _row(repo, model)
    path = Path(_git(repo, "rev-parse", "--git-common-dir"))
    path = (path if path.is_absolute() else repo / path) / "process-tower/reports.jsonl"
    lines = path.read_text().splitlines()
    rec = {**json.loads(lines[-1]), "phase": phase, **fields}
    path.write_text("\n".join([*lines[:-1], json.dumps(rec)]) + "\n")


def test_author_models_ignores_review_rows_when_armed(repo):
    """AC-20 [R]: a review-phase `pushed` row is no author once `attest_fixes` is armed — the
    same-family reviewer's earlier attest push no longer refuses the cross-model pass."""
    _review_row(repo, "claude-opus-5")
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "attest the cross-model lens" in r.stderr, r.stderr  # flag off: the base
    _arm_attest_fixes(repo)
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 0 and "is not measured" in r.stderr, r.stderr


def test_author_models_reads_a_non_string_phase_as_none_when_armed(repo):
    """Code review r2-6: armed, a row whose `phase` is no string (`[]`, `{}`) counts as no
    phase, as on the base — an unrelated one never crashes attribution, a related one is an
    author."""
    _arm_attest_fixes(repo)
    _review_row(repo, "claude-opus-5", phase={}, issue=99)  # unrelated
    _review_row(repo, "claude-opus-5", phase=[])  # this work's: an author
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "attest the cross-model lens" in r.stderr, r.stderr
    assert "Traceback" not in r.stderr


def test_author_models_keeps_implementing_rows_when_armed(repo):
    _arm_attest_fixes(repo)
    _row(repo, "claude-opus-5")  # an execute row (no review phase) still counts
    r = _attest(repo, "--with", _report(repo))
    assert r.returncode == 1 and "attest the cross-model lens" in r.stderr, r.stderr


def _unavailable_records(ev, shard_lines, rel=".process-work/journal/issue-7/2026-12-17.md"):
    return [(rel, "\n".join(shard_lines) + "\n")]


def _pass_line(head, base, *, tier="2", work="7", independence="bundle,non-implementing,cross-model",
               relation="cross", family=True):
    """A cross-model attest block: the REVIEW pass and its FAMILY line (`unavailable_cleared`)."""
    review = (f"REVIEW work={work} round=1 tier={tier} verdict=pass reviewer=lens model=gpt-6.1-sol "
              f"independence={independence} base={base} head={head}")
    fam = (f"FAMILY work={work} round=1 tier={tier} base={base} head={head} tree={'e' * 40} "
           f"author=claude reviewer=gpt relation={relation}")
    return f"{review}\n{fam}" if family else review


def test_unavailable_skip_binds_work_phase_artifact_and_order(ev_mod):
    """AC-20 [R], code review r1-2: the skip binds work, phase and head; only a later
    cross-model pass at the attested tier or higher on the same base and head clears it."""
    ev = ev_mod[0]
    head, other, base = "a" * 40, "b" * 40, "d" * 40
    skip = f"skipped reviewer-unavailable work=7: head={head} — codex out of credits"
    ok = _pass_line(head, base)
    cleared = ev.unavailable_cleared
    K7 = {ev.work_key("7")}
    assert cleared(_unavailable_records(ev, [skip, ok]), {"7"}, K7, 2, base, head) == (True, True)
    assert cleared(_unavailable_records(ev, [ok, skip]), {"7"}, K7, 2, base, head) == (True, False)
    assert cleared(_unavailable_records(ev, [skip, _pass_line(head, base, tier="1")]),
                   {"7"}, K7, 2, base, head) == (True, False)  # a Tier 1 self-check
    # below the shared independence floor, no FAMILY line (an owner's exception), or not cross
    for bad in (_pass_line(head, base, independence="cross-model"), _pass_line(head, base, family=False),
                _pass_line(head, base, relation="same")):
        assert cleared(_unavailable_records(ev, [skip, bad]), {"7"}, K7, 2, base, head) == (True, False), bad
    assert cleared(_unavailable_records(ev, [skip, _pass_line(head, base, tier="3")]),
                   {"7"}, K7, 2, base, head) == (True, True)
    assert cleared(_unavailable_records(ev, [skip, _pass_line(other, base)]),
                   {"7"}, K7, 2, base, head) == (True, False)  # another artifact
    assert cleared(_unavailable_records(ev, [skip, ok]), {"8"}, {ev.work_key("8")}, 2, base, head) == (False, False)
    assert cleared(_unavailable_records(ev, [skip, ok]), ev.skip_ids({"7"}, True), {"7-plan"},
                   2, base, head) == (False, False)  # the plan phase
    assert cleared(_unavailable_records(ev, [skip.replace(f"head={head} — ", ""), ok]),
                   {"7"}, K7, 2, base, head) == (False, False)  # no head: binds nothing
    plan_skip = f"skipped reviewer-unavailable work=7-plan: head={head} — out"
    assert cleared(_unavailable_records(ev, [plan_skip, _pass_line(head, base, work="7-plan")]),
                   ev.skip_ids({"7"}, True), {"7-plan"}, 2, base, head) == (True, True)
    assert cleared(_unavailable_records(ev, [plan_skip, ok]), ev.skip_ids({"7"}, True), {"7-plan"},
                   2, base, head) == (True, False)  # a code pass never clears the plan phase
    # a plan quoting both records nothing; a later day's shard is later, a same-day other file is not
    assert cleared([(".process-work/plans/2026-12-17-x.md", f"{skip}\n{ok}\n")], {"7"}, K7, 2, base,
                   head) == (False, False)
    split = [(".process-work/journal/issue-7/2026-12-16.md", skip + "\n"),
             (".process-work/journal/issue-7/2026-12-17.md", ok + "\n")]
    assert cleared(split, {"7"}, K7, 2, base, head) == (True, True)
    same_day = [(".process-work/journal/issue-7/2026-12-17.md", skip + "\n"),
                (".process-work/journal/7-widget/2026-12-17.md", ok + "\n")]
    assert cleared(same_day, {"7"}, K7, 2, base, head) == (True, False)


def _single_family(repo, *extra):
    return _attest(repo, *extra, independence="bundle,non-implementing,single-family")


def _today_shard(repo):
    code = ("import sys, pathlib; sys.path.insert(0, 'scripts/process'); import attest; "
            "print(attest._journal_target(pathlib.Path('.'), pathlib.Path('.process-work/journal')))")
    return subprocess.run([sys.executable, "-c", code], cwd=repo, capture_output=True, text=True,
                          check=True).stdout.strip()


def _shard_append(repo, *lines):
    shard = _today_shard(repo)
    path = repo / shard
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write("".join(f"\n{line}\n" for line in lines))
    return shard


def _journal_skip(repo, head, work="widget"):
    """The `reviewer-unavailable` line in today's journal shard (code review r1-5)."""
    return _shard_append(repo, f"skipped reviewer-unavailable work={work}: head={head} — codex out of credits")


def _companion(repo, **kw):
    """A recorded cross-model attest block of this artifact in the journal; its tree is not
    the evidence tree, so the base's panel rule (`panel_lens`) never clears the pass itself."""
    base, head = _range(repo)
    return _pass_line(head, base, work=kw.pop("work", "widget"), **kw)


_REFUSED = "only beside a later cross-model pass"


def test_reviewer_unavailable_passes_tier2_only_after_a_later_cross_model_pass(repo):
    """AC-20 [R]: armed, a journal `reviewer-unavailable` skip clears a Tier 2 single-family
    pass only beside a later measured cross-model pass of the work on the same base and head."""
    _arm_attest_fixes(repo)
    shard = _journal_skip(repo, _git(repo, "rev-parse", "HEAD"))
    r = _single_family(repo, "--with", _report(repo), "--with", shard)
    assert r.returncode == 1 and _REFUSED in r.stderr, r.stderr
    _shard_append(repo, _companion(repo, tier="3"))
    r = _single_family(repo, "--with", _report(repo), "--with", shard)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("case", ["before-skip", "tier-1", "below-floor", "owner-exception", "not-cross"])
def test_reviewer_unavailable_refuses_an_invalid_companion(repo, case):
    """Code review r1-2/r2-1: a companion recorded before the skip, below the attested tier,
    below the shared independence floor, without its FAMILY line (an owner's exception) or
    not measured cross lifts nothing."""
    _arm_attest_fixes(repo)
    block = _companion(repo, **{"before-skip": {}, "tier-1": {"tier": "1"},
                                "below-floor": {"independence": "cross-model"},
                                "owner-exception": {"family": False},
                                "not-cross": {"relation": "unknown"}}[case])
    if case == "before-skip":
        _shard_append(repo, block)
    shard = _journal_skip(repo, _git(repo, "rev-parse", "HEAD"))
    if case != "before-skip":
        _shard_append(repo, block)
    r = _single_family(repo, "--with", _report(repo), "--with", shard)
    assert r.returncode == 1 and _REFUSED in r.stderr, r.stderr


def test_reviewer_unavailable_unarmed_lifts_nothing(repo):
    shard = _journal_skip(repo, _git(repo, "rev-parse", "HEAD"))
    assert _attest(repo, "--with", _report(repo), model="gpt-6.1-sol").returncode == 0
    r = _single_family(repo, "--with", _report(repo), "--with", shard)
    assert r.returncode == 1 and "single-family without a reason" in r.stderr, r.stderr


def test_reviewer_unavailable_for_another_head_lifts_nothing(repo):
    _arm_attest_fixes(repo)
    shard = _journal_skip(repo, _git(repo, "rev-parse", "main"))  # armed, bound to another artifact
    assert _attest(repo, "--with", _report(repo), model="gpt-6.1-sol").returncode == 0
    r = _single_family(repo, "--with", _report(repo), "--with", shard)
    assert r.returncode == 1 and "single-family without a reason" in r.stderr, r.stderr



def _form_unavailable(repo, head, work="widget"):
    return subprocess.run([sys.executable, "scripts/process/form.py", "skip", "--plan",
                           ".process-work/plans/2026-10-14-widget.md", "--kind", "reviewer-unavailable",
                           "--work", work, "--head", head, "--reason", "codex out of credits"],
                          cwd=repo, capture_output=True, text=True)


def test_reviewer_unavailable_writer_then_attest(repo):
    """Code review r2-3: `form.py skip --kind reviewer-unavailable` refuses unarmed; armed it
    appends the bound line to today's journal shard (the plan untouched), and attest reads it."""
    plan = repo / ".process-work/plans/2026-10-14-widget.md"
    before = plan.read_bytes()
    head = _git(repo, "rev-parse", "HEAD")
    r = _form_unavailable(repo, head)
    assert r.returncode == 1 and "attest_fixes armed" in r.stderr, r.stderr
    _arm_attest_fixes(repo)
    for bad in ("main", "0" * 40):  # no full id of a commit here
        r = _form_unavailable(repo, bad)
        assert r.returncode == 1 and "binds the reviewed head" in r.stderr, r.stderr
    r = _form_unavailable(repo, head, work="other")
    assert r.returncode == 1 and "does not bind" in r.stderr, r.stderr
    r = _form_unavailable(repo, head)
    shard = _today_shard(repo)
    assert r.returncode == 0 and f"--with {shard}" in r.stdout, r.stderr
    assert f"skipped reviewer-unavailable work=widget: head={head} — codex out of credits" \
        in (repo / shard).read_text()
    assert plan.read_bytes() == before
    assert _form_unavailable(repo, head).returncode == 1  # once per work and head
    _shard_append(repo, _companion(repo, tier="3"))
    r = _single_family(repo, "--with", _report(repo), "--with", shard)
    assert r.returncode == 0, r.stderr


def test_reviewer_unavailable_keys_a_code_slug_ending_in_plan(repo):
    """Code review r2-4: the companion keys come from the resolved work — a code slug
    `release-plan` keeps its key (its plan review is `release-plan-plan`)."""
    _git(repo, "mv", ".process-work/plans/2026-10-14-widget.md", ".process-work/plans/2026-10-14-release-plan.md")
    _git(repo, "commit", "-qm", "rename the plan")
    _arm_attest_fixes(repo)
    shard = _journal_skip(repo, _git(repo, "rev-parse", "HEAD"), work="release-plan")
    report = _report(repo)
    r = _attest(repo, "--with", report, "--with", shard, work="release-plan",
                independence="bundle,non-implementing,single-family")
    assert r.returncode == 1 and _REFUSED in r.stderr, r.stderr
    _shard_append(repo, _companion(repo, tier="3", work="release-plan"))
    r = _attest(repo, "--with", report, "--with", shard, work="release-plan",
                independence="bundle,non-implementing,single-family")
    assert r.returncode == 0, r.stderr


def test_compact_journal_keeps_the_unavailable_skip_and_its_order(ev_mod, tmp_path):
    """Code review r2-2: `compact_journal.py --apply` keeps a `reviewer-unavailable` line like
    a REVIEW record, in its shard's section; the order the companion check reads survives —
    a pass before the skip stays before it even when its shard's path folds after the skip's."""
    ev, out = ev_mod
    head, base = "a" * 40, "d" * 40
    skip = f"skipped reviewer-unavailable work=7: head={head} — codex out of credits"
    root = tmp_path / "j"
    jdir = root / ".process-work/journal"

    def shard(rel, *lines):
        (jdir / rel).parent.mkdir(parents=True, exist_ok=True)
        (jdir / rel).write_text("# Journal\n\nsome prose\n\n" + "\n\n".join(lines) + "\n")
    shard("issue-7/2020-01-10.md", skip, "more prose", _pass_line(head, base))  # cleared
    # an earlier pass of work 8 before its skip, though its shard sorts (and folds) after it
    shard("widget-8/2020-01-12.md", _pass_line(head, base, work="8"))
    shard("issue-8/2020-01-14.md", skip.replace("work=7", "work=8"))
    r = subprocess.run([sys.executable, str(out / "scripts/process/compact_journal.py"), str(root),
                        "--weeks", "1", "--apply"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    archive = jdir / "archive/2020-01.md"
    text = archive.read_text()
    assert text.count("skipped reviewer-unavailable") == 2 and "some prose" not in text
    assert not list(jdir.glob("issue-7/*.md"))
    records = [(archive.relative_to(root).as_posix(), text)]
    K7, K8 = {ev.work_key("7")}, {ev.work_key("8")}
    assert ev.unavailable_cleared(records, {"7"}, K7, 2, base, head) == (True, True)
    assert ev.unavailable_cleared(records, {"8"}, K8, 2, base, head) == (True, False)
