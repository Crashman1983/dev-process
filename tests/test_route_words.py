"""Structural rebuild T0/AC-2: the route manifest and the delivered words per route.

`tools/route_words.py` renders this working tree, seeds `tests/fixtures/route-words/`
and builds every bundle, prompt and adapter input with the render's own scripts. The
previous release (v2.134.0) is pinned in `tests/fixtures/route-words/previous.json` (measured by the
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
# the groups whose rows must not grow (lead decision T9: every group, with every flag off)
ENFORCED = {"review", "phase", "refute"}
# owner decision "Supervised input = previous release": these rows deliver exactly the pin's words
SUPERVISED_AT_PIN = ("*/supervised:*",)
# lead decision T9: the one always-on growth, the review bundle's plan-quality shadow section on
# the non-supervised review and refuter rows (words only, at most this many per call)
PLAN_QUALITY_WORDS = 32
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
    """Every row has its pinned row of the same ID and the pin has no row this render lacks
    (the pin is the previous release, v2.134.0, which already measured the schema retry and
    the gate route with its refuter's report under these IDs)."""
    tool = _tool()
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    assert tool.PINNED_AS == {}
    assert set(values) == set(old)
    assert [rid for rid, v in {**old, **values}.items() if v.get("failed")] == []


def test_no_row_grows_against_the_previous_release(measured):
    """AC-2 (lead decision T9): with every flag off, per row, summed per call, delivered words
    and reads are at most the previous release's; no row offsets another. The supervised rows
    (owner decision "Supervised input = previous release") deliver exactly the pin's words (their
    reads may only fall, as a shared rule file shrinks); the only
    growth is the plan-quality shadow section on a non-supervised review or refuter row
    (words only, `PLAN_QUALITY_WORDS` per call)."""
    tool = _tool()
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    assert {v["group"] for v in values.values()} == ENFORCED
    assert tool.SUPERVISED_AT_PIN == SUPERVISED_AT_PIN
    assert tool.PLAN_QUALITY_WORDS == PLAN_QUALITY_WORDS
    worse = []
    for rid, new in sorted(values.items()):
        was = old[tool.pinned(rid)]
        if not tool.no_growth(rid, was, new):
            worse.append(f"{rid}: {was['words']}/{was['reads']} -> {new['words']}/{new['reads']}")
        # spelled out: reads never grow; words grow only by the plan-quality section of a review row
        assert new["reads"] <= was["reads"], rid
        if "/supervised:" in rid:
            assert (new["words"], new["calls"]) == (was["words"], was["calls"]), rid  # reads: at most, above
        elif new["group"] == "phase":
            assert new["words"] <= was["words"], rid
    assert worse == []


def test_the_allowances_are_narrow():
    """At the pin every row passes; above the pin's reads every row fails; above its words a
    supervised or phase row fails, a review or refuter row only beyond the plan-quality
    section's words per call."""
    tool = _tool()
    pin = {"words": 100, "reads": 50, "calls": 1}
    for rid, group in (("module-off/supervised:codex:code", "review"),
                       ("all/supervised:antigravity:plan/schema-retry", "review"),
                       ("module-off/prompt/claude/execute", "phase"),
                       ("module-off/adapter:claude:plan", "phase")):
        row = {**pin, "group": group}
        assert tool.no_growth(rid, pin, row), rid
        assert tool.no_growth(rid, pin, {**row, "words": 99, "reads": 49}), rid
        assert not tool.no_growth(rid, pin, {**row, "reads": 51}), rid
        assert not tool.no_growth(rid, pin, {**row, "words": 101}), rid
    for rid, group in (("module-off/bundle-only:codex-exec/code-non-ui", "review"),
                       ("module-off/adapter:claude:review/plan", "review"),
                       ("module-off/refuter/code", "refute")):
        row = {**pin, "group": group}
        assert tool.no_growth(rid, pin, row), rid
        assert tool.no_growth(rid, pin, {**row, "words": 100 + PLAN_QUALITY_WORDS}), rid
        assert not tool.no_growth(rid, pin, {**row, "words": 100 + PLAN_QUALITY_WORDS + 1}), rid
        assert not tool.no_growth(rid, pin, {**row, "reads": 51}), rid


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


def test_phase_rows_do_not_grow_against_the_previous_release(measured):
    """AC-2 (lead decision T9): every brainstorm, plan, execute and quick adapter and every
    non-review start prompt delivers at most the previous release's words and reads — the
    controller publication's worker duty is the dispatcher's prompt suffix, appended only when
    the controller publishes (`execute_publish.PROMPT`), not an adapter line."""
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = sorted(rid for rid in values if PHASE_ROWS.search(rid))
    # claude in 3 projects, agy in `all` and alone, copilot in `all` and alone, agents_md alone;
    # 7 prompts per worker harness: claude in 3 projects, agy in `all` and alone
    assert len(rows) == 3 * 4 + 2 * 4 + 2 * 4 + 4 + 5 * 7
    worse = []
    for rid in rows:
        was, new = old[rid], values[rid]
        if not new["words"] <= was["words"]:
            worse.append(f"{rid}: words {was['words']} -> {new['words']}")
        if not new["reads"] <= was["reads"]:
            worse.append(f"{rid}: reads {was['reads']} -> {new['reads']}")
    assert worse == []


def test_t5_the_supervised_gate_review_with_its_refuter_report_stays_at_the_pin(measured):
    """Lead ruling (T5): the real supervised gate route — a separate refuter's report bound, the
    reviewer told to rate it — counted per call, the previous release's words of the same
    fixture (supervised input = previous release: its own `gate-refuted` row)."""
    values, _rows, _found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = [rid for rid in values if rid.endswith(":gate-refuted")]
    assert len(rows) == 2 * len(_tool().PROJECTS)
    for rid in rows:
        assert _tool().pinned(rid) == rid
        was, new = old[rid], values[rid]
        assert new["words"] == was["words"] and new["reads"] <= was["reads"], (rid, was, new)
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


def test_every_supervised_route_has_its_schema_retry_and_no_return(measured):
    """Return cut (owner 2026-12-16): no supervised route gets a return turn, in the rows and in
    the discovered routes alike; each gets its first turn's schema retry (two first-turn calls)
    on both providers, the previous release's words for the same two calls (its `schema-retry` row;
    supervised input = previous release)."""
    tool = _tool()
    values, rows, found, _missed = measured
    old = json.loads(PIN.read_text())["rows"]
    assert not hasattr(tool, "RETURN_VARIANTS")
    assert not [rid for rid in rows | found | set(old) if "/major-" in rid]
    for project in tool.PROJECTS:
        for harness in tool.SUPERVISED_HARNESSES:
            for kind in tool.SUPERVISED_KINDS:
                base = f"{project}/supervised:{harness}:{kind}"
                retry = values[f"{base}/{tool.SCHEMA_RETRY}"]
                assert retry["calls"] == 2 and retry["words"] == 2 * values[base]["words"], base
                was = old[f"{base}/{tool.SCHEMA_RETRY}"]
                assert was["calls"] == 2 and tool.no_growth(f"{base}/{tool.SCHEMA_RETRY}", was, retry), base
                assert retry["words"] == was["words"] and retry["reads"] <= was["reads"], base
