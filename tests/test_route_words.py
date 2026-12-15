"""Structural rebuild T0/AC-2: the route manifest and the delivered words per route.

`tools/route_words.py` renders this working tree, seeds `tests/fixtures/route-words/`
and builds every bundle, prompt and adapter input with the render's own scripts. The
previous release (v2.133.1) is pinned in `tests/fixtures/route-words/previous.json` (measured by the
same tool from a `git archive` of its tag), so a shallow clone without the tag can run it."""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PIN = REPO / "tests/fixtures/route-words/previous.json"
# the groups whose rows must drop (T1: the review rows; T4: every group — every row strict)
ENFORCED = {"review", "phase", "refute"}
# T3: the phase rows whose adapters and prompts carry the phase questions
PHASE_ROWS = re.compile(r"/(adapter:(claude|antigravity|copilot):(brainstorm|plan|execute|quick)"
                        r"|prompt/(brainstorm|plan|execute|execute-fix|execute-quick|execute-warm-t1|execute-warm-t2))$")


def _tool():
    spec = importlib.util.spec_from_file_location("route_words", REPO / "tools/route_words.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    values, rows, found = _tool().run(None, tmp_path_factory.mktemp("route-words"))
    return values, rows, found


def test_the_manifest_covers_every_entry_point_both_ways(measured):
    """Every entry point found in the renders has a row, and every row has an entry point."""
    _values, rows, found = measured
    assert rows - found == set(), "rows without an entry point"
    assert found - rows == set(), "entry points without a row"


def test_the_pin_measures_the_same_rows_and_nothing_failed(measured):
    values, _rows, _found = measured
    old = json.loads(PIN.read_text())["rows"]
    assert {_tool().pinned(rid) for rid in values} == set(old)
    assert [rid for rid, v in {**old, **values}.items() if v.get("failed")] == []


def test_every_row_drops_strictly_against_the_previous_release(measured):
    """AC-2: per row, summed per call, delivered words and reads are strictly lower where
    non-zero; equality only at zero reads; no row offsets another."""
    values, _rows, _found = measured
    old = json.loads(PIN.read_text())["rows"]
    assert {v["group"] for v in values.values()} == ENFORCED
    worse = []
    for rid, new in sorted(values.items()):
        was = old[_tool().pinned(rid)]
        if not new["words"] < was["words"] and not new.get("words_pending"):
            worse.append(f"{rid}: words {was['words']} -> {new['words']}")
        if not (new["reads"] < was["reads"] or new["reads"] == was["reads"] == 0):
            worse.append(f"{rid}: reads {was['reads']} -> {new['reads']}")
    assert worse == []


def test_the_return_turn_is_counted_per_model_call(measured):
    """B (T2): the complete invocation of a MAJOR-only first answer — the first call, its
    schema retry where there is one, and the slim return call (the return rule, the majors,
    the first answer; no replayed prompt, no bundle, no required read) — counted per call
    against the previous release, which ended after the block."""
    values, _rows, _found = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = {rid: v for rid, v in values.items() if v["entry"].startswith("return:")}
    assert rows and all(v["group"] == "review" for v in rows.values())
    for rid, new in rows.items():
        first = values[rid.rsplit("/", 1)[0]]
        retry = rid.endswith("-retry")
        assert new["calls"] == old[rid]["calls"] + 1 == (3 if retry else 2), rid
        assert new["reads"] == first["reads"] * (2 if retry else 1), f"{rid}: the return call requires no read"
        assert 0 < new["words"] - first["words"] * (2 if retry else 1) < 400, rid


def test_no_row_waits_any_more(measured):
    """T4 flipped `RETURN_WORDS_PENDING`: no row is exempt from the word drop."""
    values, _rows, _found = measured
    pending = {rid for rid, v in values.items() if v.get("words_pending")}
    flag = _tool().RETURN_WORDS_PENDING
    assert pending == ({rid for rid, v in values.items() if v["entry"].startswith("return:")} if flag else set())
    assert flag is None


def test_reads_follow_obligations_once_per_call(tmp_path):
    """The counting convention: a read obligation counts its file or named section once;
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
    assert tool.reads(tmp_path, "See docs/process/a.md for more.") == 0
    rules = docs / "rules"
    rules.mkdir()
    (rules / "r.md").write_text("<!-- rule: r v1 -->\nBlock at eighty.\n")
    assert tool.reads(tmp_path, "Block at eighty. Read `docs/process/rules/r.md`.") == 0


def test_phase_rows_drop_strictly_against_the_previous_release(measured):
    """AC-2 for T3: every brainstorm, plan, execute and quick adapter and every non-review
    start prompt delivers strictly fewer words and reads than the previous release (T4:
    strict; equality only at zero reads)."""
    values, _rows, _found = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = sorted(rid for rid in values if PHASE_ROWS.search(rid))
    assert len(rows) == 3 * 4 + 4 + 4 + 3 * 7  # claude in 3 projects, agy and copilot in `all`, 7 prompts in 3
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
    values, _rows, _found = measured
    old = json.loads(PIN.read_text())["rows"]
    rows = [rid for rid in values if rid.endswith(":gate-refuted")]
    assert len(rows) == 2 * 3
    for rid in rows:
        was, new = old[_tool().pinned(rid)], values[rid]
        assert new["words"] < was["words"] and new["reads"] < was["reads"], (rid, was, new)
        assert new["words"] > values[rid.replace(":gate-refuted", ":gate")]["words"], rid  # the rating duty
