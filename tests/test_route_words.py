"""Structural rebuild T0/AC-2: the route manifest and the delivered words per route.

`tools/route_words.py` renders this working tree, seeds `tests/fixtures/route-words/`
and builds every bundle, prompt and adapter input with the render's own scripts. The
previous release (v2.133.1) is pinned in `tests/fixtures/route-words/previous.json` (measured by the
same tool from a `git archive` of its tag), so a shallow clone without the tag can run it."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PIN = REPO / "tests/fixtures/route-words/previous.json"
# the groups whose rows must drop (T1: the review rows; T4: every group — every row strict)
ENFORCED = {"review", "phase", "refute"}
# T3: the phase rows whose adapters and prompts carry the phase questions
PHASE_ROWS = re.compile(r"/(adapter:(claude|antigravity|copilot|agents_md):(brainstorm|plan|execute|quick)"
                        r"|prompt/(claude|antigravity)/(brainstorm|plan|execute|execute-fix|execute-quick"
                        r"|execute-warm-t1|execute-warm-t2))$")


def _tool():
    spec = importlib.util.spec_from_file_location("route_words", REPO / "tools/route_words.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["route_words"] = mod  # the render pool pickles its worker function by module name
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    values, rows, found, missed = _tool().run(None, tmp_path_factory.mktemp("route-words"))
    return values, rows, found, missed


def test_the_manifest_covers_every_entry_point_both_ways(measured):
    """Code review r1 (ruling 1): coverage by the full route ID — harness, phase, variant —
    both ways; and every `prompt_for` branch the renders reach has a row."""
    _values, rows, found, missed = measured
    assert rows - found == set(), "rows without an entry point"
    assert found - rows == set(), "entry points without a row"
    assert missed == set(), "prompt_for branches without a row"


def test_each_standalone_harness_selection_is_rendered(measured):
    """Ruling 1: each harness selection is its own render — `agents_md` alone measures the
    document-only AGENTS.md phase entries, one row per entry."""
    values, _rows, _found, _missed = measured
    agents = {rid for rid in values if rid.startswith("agents-md/adapter:agents_md:")}
    assert {"agents-md/adapter:agents_md:" + p for p in ("brainstorm", "plan", "execute", "quick")} <= agents
    assert any(rid.startswith("agents-md/adapter:agents_md:review/") for rid in agents)
    for project, harness in (("antigravity", "antigravity"), ("copilot", "copilot")):
        assert any(rid.startswith(f"{project}/adapter:{harness}:") for rid in values), project
    # a dispatched prompt is measured once per worker harness that loads its command
    assert {"defaults/prompt/claude/execute", "antigravity/prompt/antigravity/execute"} <= set(values)


def test_the_pin_measures_the_same_rows_and_nothing_failed(measured):
    """Every row has its pinned row; the pin's rows this render lacks are exactly the return
    rows of the route the controller never returns (code review r3: a bound refuter report)."""
    tool = _tool()
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    assert {tool.pinned(rid) for rid in values} <= set(old)
    declined = {f"{project}/supervised:{harness}:gate-refuted/{variant}" for project in tool.PROJECTS
                for harness in tool.SUPERVISED_HARNESSES for variant in tool.RETURN_VARIANTS}
    assert set(old) - set(values) == declined
    assert [rid for rid, v in {**old, **values}.items() if v.get("failed")] == []


def test_every_row_drops_strictly_against_the_previous_release(measured):
    """AC-2: per row, summed per call, delivered words and reads are strictly lower where
    non-zero; equality only at zero reads; no row offsets another."""
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    assert {v["group"] for v in values.values()} == ENFORCED
    worse = []
    for rid, new in sorted(values.items()):
        was = old[_tool().pinned(rid)]
        if not new["words"] < was["words"]:
            worse.append(f"{rid}: words {was['words']} -> {new['words']}")
        if not (new["reads"] < was["reads"] or new["reads"] == was["reads"] == 0):
            worse.append(f"{rid}: reads {was['reads']} -> {new['reads']}")
    assert worse == []


def test_the_return_turn_is_counted_per_model_call(measured):
    """B (T2), code review r1 rulings 1-2: the complete invocation of a MAJOR-only first
    answer — each first-turn attempt with the schema, and each return attempt (the bounded
    continuation and the schema; no replayed prompt, no bundle, no required read) — against
    the previous release, which ended after the block. The `major-cap` rows carry the
    largest first answer the cap admits."""
    tool = _tool()
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = {rid: v for rid, v in values.items() if v["entry"].startswith("return:")}
    # every supervised kind but the bound-report gate route, which the controller never returns
    assert len(rows) == len(tool.PROJECTS) * len(tool.SUPERVISED_HARNESSES) * (len(tool.SUPERVISED_KINDS) - 1) * len(
        tool.RETURN_VARIANTS)
    for rid, new in rows.items():
        _which, firsts, backs = tool.RETURN_VARIANTS[rid.rsplit("/", 1)[1]]
        first = values[rid.rsplit("/", 1)[0]]
        assert old[rid]["calls"] == firsts and new["calls"] == firsts + backs, rid
        assert new["reads"] == first["reads"] * firsts, f"{rid}: the return call requires no read"
        assert old[rid]["words"] == old[rid.rsplit("/", 1)[0]]["words"] * firsts, rid  # the schema each attempt
        assert 0 < new["words"] - first["words"] * firsts, rid


def test_the_bounded_return_answer_stays_under_its_cap(measured):
    """Ruling 2, code review r2 (ruling 2): the cap rows' bounded answer reaches the cap
    exactly (the worst case the cap admits), and their continuation (rule, bounded
    answer, schema) is within the cap's reach above the small return's continuation."""
    tool = _tool()
    values, _rows, _found, _missed = measured
    codex = REPO / "template/scripts/process/_dispatch_codex.py"
    cap = int(re.search(r"^RETURN_ANSWER_WORDS = (\d+)", codex.read_text(), re.M).group(1))
    assert cap <= 400
    caps = {rid: v.get("answer") for rid, v in values.items() if "/major-cap" in rid}
    assert caps and set(caps.values()) == {cap}, caps
    for rid, v in values.items():
        if rid.endswith("/major-cap"):
            first = values[rid.rsplit("/", 1)[0]]["words"]
            small = values[rid.replace("/major-cap", "/major-only")]["words"] - first
            assert small < v["words"] - first <= small + cap, rid
    assert tool.RETURN_VARIANTS["major-cap-both-retry"] == ("return_cap", 2, 2)


def test_reads_follow_obligations_once_per_call(tmp_path):
    """The counting convention: a path pointer counts its file or named section once;
    a pointer to what the call already carries counts nothing; an absent overlay nothing."""
    tool = _tool()
    docs = tmp_path / "docs/process"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text("# A\n\none two three\n\n## Part\n\nfour five\n")
    (docs / "b.md").write_text("six seven. Read `docs/process/a.md` first.\n")
    assert tool.reads(tmp_path, "Re-read `docs/process/b.md`.") == 5 + 9
    assert tool.reads(tmp_path, 'Follow docs/process/a.md ("Part").') == 4
    assert tool.reads(tmp_path, "Read `docs/process/a.md`. Read `docs/process/a.md` again.") == 9
    assert tool.reads(tmp_path, "# A\n\none two three\n\n## Part\n\nfour five\n\nRead docs/process/a.md.") == 0
    assert tool.reads(tmp_path, "Read `docs/process/review.local.md` first if present.") == 0
    assert tool.reads(tmp_path, "See docs/process/a.md for more.") == 9
    rules = docs / "rules"
    rules.mkdir()
    (rules / "r.md").write_text("<!-- rule: r v1 -->\nBlock at eighty.\n")
    assert tool.reads(tmp_path, "Block at eighty. Read `docs/process/rules/r.md`.") == 0


def test_r2_every_path_pointer_counts_negated_or_not_with_or_without_a_verb(tmp_path):
    """Code review r2 (lead ruling 1): no negation heuristic — every path pointer is a read,
    on both renders alike. The two reproduced misses (a negated pointer in a parenthesis,
    a negation beside a positive pointer) count both paths; a direct form ("Answer <path>",
    the Antigravity execute skill) counts; parenthesised references keep their section."""
    tool = _tool()
    docs = tmp_path / "docs/process"
    (docs / "rules").mkdir(parents=True)
    (docs / "a.md").write_text("# A\n\none two three\n\n## Part\n\nfour five\n")
    (docs / "b.md").write_text("six seven\n")
    (docs / "review-checklist.md").write_text("check one two\n")
    (docs / "rules/phase-implement.md").write_text("build it, test it, commit\n")
    assert tool.reads(tmp_path, "Do not re-read the checklist (docs/process/review-checklist.md).") == 3
    assert tool.reads(tmp_path, "Do not read (docs/process/a.md).") == 9
    assert tool.reads(tmp_path, "Read docs/process/a.md and do not read docs/process/b.md.") == 9 + 2
    for negated in ("You need not read `docs/process/a.md`.", "Do not re-read docs/process/a.md.",
                    "Never consult `docs/process/a.md` here."):
        assert tool.reads(tmp_path, negated) == 9, negated
    assert tool.reads(tmp_path, "Answer docs/process/rules/phase-implement.md before you edit.") == 5
    assert tool.reads(tmp_path, "Plan the change (`docs/process/a.md`).") == 9
    assert tool.reads(tmp_path, "Plan the change (docs/process/a.md, Part).") == 4
    assert tool.reads(tmp_path, "Plan the change (/speckit-plan, docs/process/a.md).") == 9


def test_r2_the_antigravity_execute_skill_counts_its_rule_read(measured):
    """Lead ruling 1: the rendered Antigravity execute skill's `Answer docs/process/rules/
    phase-implement.md` line is a read of that rule (its words are in the row's reads)."""
    tool = _tool()
    src = next(REPO.glob("template/*.agents*/skills/execute/SKILL.md.jinja")).read_text()
    clause = "Answer `docs/process/rules/phase-implement.md`."
    assert clause in src
    assert [p for p, _s, _a in tool.pointers(clause)] == ["docs/process/rules/phase-implement.md"]
    values, _rows, _found, _missed = measured
    assert values["antigravity/adapter:antigravity:execute"]["reads"] > 0


def test_phase_rows_drop_strictly_against_the_previous_release(measured):
    """AC-2 for T3: every brainstorm, plan, execute and quick adapter and every non-review
    start prompt delivers strictly fewer words and reads than the previous release (T4:
    strict; equality only at zero reads)."""
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = sorted(rid for rid in values if PHASE_ROWS.search(rid))
    # claude in 3 projects, agy in `all` and alone, copilot in `all` and alone, agents_md alone;
    # 7 prompts per worker harness: claude in 3 projects, agy in `all` and alone
    assert len(rows) == 3 * 4 + 2 * 4 + 2 * 4 + 4 + 5 * 7
    worse = []
    for rid in rows:
        was, new = old[rid], values[rid]
        if not new["words"] < was["words"]:
            worse.append(f"{rid}: words {was['words']} -> {new['words']}")
        if not (new["reads"] < was["reads"] or new["reads"] == was["reads"] == 0):
            worse.append(f"{rid}: reads {was['reads']} -> {new['reads']}")
    assert worse == []


def test_t5_the_supervised_gate_review_with_its_refuter_report_drops_too(measured):
    """Lead ruling (T5): the real supervised gate route — a separate refuter's report bound, the
    reviewer told to rate it — counted per call, strictly below the previous release's gate row."""
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = [rid for rid in values if rid.endswith(":gate-refuted")]
    assert len(rows) == 2 * len(_tool().PROJECTS)
    for rid in rows:
        was, new = old[_tool().pinned(rid)], values[rid]
        assert new["words"] < was["words"] and new["reads"] < was["reads"], (rid, was, new)
        assert new["words"] > values[rid.replace(":gate-refuted", ":gate")]["words"], rid  # the rating duty


def test_r1_an_agents_md_phase_follows_only_its_own_bullet(tmp_path):
    """Ruling 1 (S6): a document-only AGENTS.md phase entry follows the shared text and its
    own bullet — another phase's pointer is no obligation of this entry."""
    tool = _tool()
    docs = tmp_path / "docs/process"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text("one two three\n")
    (docs / "b.md").write_text("four five six seven\n")
    text = ("# Agents\n\nThis harness has no native commands: invoke a phase by reading the named process "
            "file.\n\n- **plan** — read `docs/process/a.md`.\n- **review** — read `docs/process/b.md`.\n")
    phases = tool.agents_phases(text)
    assert set(phases) == {"plan", "review"}
    assert tool.reads(tmp_path, text, scope=phases["plan"]) == 3
    assert tool.reads(tmp_path, text, scope=phases["review"]) == 4
    assert tool.reads(tmp_path, text) == 7


def test_r3_return_rows_follow_the_controllers_eligibility(measured):
    """Code review r3 (lead ruling 4): return rows only where the controller's `returnable()`
    allows a return — the bound-report gate route has none, in the rows and in the discovered
    routes alike, and instead its first turn's schema retry (two first-turn calls) on both
    providers, strictly below the previous release's same two calls."""
    tool = _tool()
    values, rows, found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    for project in tool.PROJECTS:
        for harness in tool.SUPERVISED_HARNESSES:
            base = f"{project}/supervised:{harness}:gate-refuted"
            impossible = {f"{base}/{v}" for v in tool.RETURN_VARIANTS}
            assert not impossible & rows and not impossible & found, base
            retry = values[f"{base}/{tool.SCHEMA_RETRY}"]
            assert retry["calls"] == 2 and retry["words"] == 2 * values[base]["words"], base
            was = old[tool.pinned(f"{base}/{tool.SCHEMA_RETRY}")]
            assert was["calls"] == 2 and retry["words"] < was["words"], base
            assert f"{project}/supervised:{harness}:gate/major-only" in rows, project
