"""Q (questions): a reversible owner decision proceeds on the recommendation, the owner keeps a veto."""
import datetime as dt
import importlib.util
from pathlib import Path

import pytest

from _helpers import commit, git, git_out, write

NOW = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
PLAN = ".process-work/plans/2026-12-09-feature.md"
BLOCK = """- DECISION NEEDED 2026-12-01 owner: Which list order does the overview use?
  - frame: the overview lists items; the worker stopped at the sort order; plan phase
  - option A: newest first effect: you see fresh items at once
  - option B: by name effect: you find a known item faster
  - recommendation: A fresh items matter most in daily use
  - reversible: yes — the order is one line of code
"""


def _oq(out: Path):
    spec = importlib.util.spec_from_file_location("owner_questions_under_test",
                                                  out / "scripts/process/owner_questions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def oq(render_ro):
    return _oq(render_ro({"project_name": "oq"}))


# --- T1: the owner form, the id, one parser -------------------------------------------


def test_form_valid_block_parses(oq):
    block = oq.parse_block(BLOCK)
    assert not isinstance(block, str), block
    assert block.question == "Which list order does the overview use?"
    assert [o.key for o in block.options] == ["A", "B"]
    assert block.options[0].label == "newest first"
    assert block.options[0].effect == "you see fresh items at once"
    assert block.recommendation == "A"
    assert block.reversible is True


@pytest.mark.parametrize("change, reason", [
    (("reversible: yes — the order is one line of code", "reversible: Yes! — fine"), None),
    (("reversible: yes — the order is one line of code", "reversible: yes"), None),
    (("reversible: yes — the order is one line of code", "reversible: yes —"), None),
    (("  - option B: by name effect: you find a known item faster\n", ""), "at least two options"),
    (("  - frame:", "  - frame: once\n  - Frame:"), "duplicate"),
    (("option B: by name", "option A: by name"), "duplicate"),
    (("recommendation: A", "recommendation: C"), "recommendation"),
    (("  - frame: the overview lists items; the worker stopped at the sort order; plan phase\n", ""),
     "frame"),
    (("option A: newest first effect:", "option A: newest first:"), "effect"),
    (("  - reversible: yes — the order is one line of code\n", ""), "reversible"),
    (("  - recommendation: A", "  - wish: A"), "unknown"),
])
def test_form_malformed_classes(oq, change, reason):
    old, new = change
    text = BLOCK.replace(old, new)
    assert text != BLOCK
    block = oq.parse_block(text)
    if reason is None:  # well formed, but not reversible by the grammar
        assert not isinstance(block, str), block
        assert block.reversible is False
    else:
        assert isinstance(block, str) and block.startswith("malformed:"), block
        assert reason in block


@pytest.mark.parametrize("spelling", ["yes — why", "YES – why", "yes -- why", "yes - why", "Yes —   why so"])
def test_form_reversible_grammar(oq, spelling):
    block = oq.parse_block(BLOCK.replace("yes — the order is one line of code", spelling))
    assert block.reversible is True


def test_form_keys_case_insensitive_and_options_numbered(oq):
    text = (BLOCK.replace("frame:", "FRAME:").replace("option A:", "Option 1:")
            .replace("option B:", "option 2:").replace("recommendation: A", "Recommendation: 1"))
    block = oq.parse_block(text)
    assert not isinstance(block, str), block
    assert [o.key for o in block.options] == ["1", "2"] and block.recommendation == "1"


def test_form_question_id(oq):
    a = oq.question_id("7-x", PLAN, "2026-12-09", "Which  list\torder?")
    assert a == oq.question_id("7-x", PLAN, "2026-12-09", "Which list order?")
    assert len(a) == 10 and all(c in "0123456789abcdef" for c in a)
    assert a != oq.question_id("8-x", PLAN, "2026-12-09", "Which list order?")
    assert a != oq.question_id("7-x", PLAN, "2026-12-10", "Which list order?")


def test_q_lines_owner_text(oq):
    q = "Which list order: newest or name?"
    words = 'no: by name, "really"): veto — keep q=abc'
    text = "\n".join([
        "## Decisions",
        f"- DECISION 2026-12-09 proceeded-on-recommendation (veto until 2026-12-10T1200Z, phase plan): "
        f"option A (newest first) — {q} — q=0123456789",
        "  - option A: newest first effect: fresh",
        "  - option B: by name effect: known",
        f'- DECISION 2026-12-09 owner ("{words}"): veto — {q} — q=0123456789',
        "- DECISION NEEDED 2026-12-09 rework: owner veto — redo the plan phase without option A; "
        "the owner's words are in the line above — q=0123456789",
        "```",
        f'- DECISION 2026-12-09 owner ("fenced"): veto — {q} — q=0123456789',
        "```",
    ])
    lines = oq.q_lines(text)
    roles = {ln.role: ln for ln in lines}
    assert sorted(roles) == ["owner", "proceeded", "rework"]
    assert roles["owner"].words == words and roles["owner"].action == "veto"
    assert roles["owner"].question == q
    assert roles["proceeded"].until == "2026-12-10T1200Z" and roles["proceeded"].phase == "plan"
    assert roles["proceeded"].option == "A" and roles["proceeded"].label == "newest first"
    assert roles["rework"].open is True and roles["rework"].phase == "plan"
    late = oq.q_lines(text.replace("q=0123456789\n- DECISION NEEDED", "q=0123456789 (late)\n- DECISION NEEDED"))
    assert next(ln for ln in late if ln.role == "owner").late is True


def test_q_lines_option_and_waiting(oq):
    q = "Ship the export: now?"
    text = "\n".join([
        f"- DECISION NEEDED 2026-12-09 owner (answered 2026-12-09): {q} — q=abcdefabcd",
        "  - option A: now effect: early",
        "  - option B: later effect: safe",
        f'- DECISION 2026-12-09 owner ("B, the dashboard"): option B (later) — {q} — q=abcdefabcd',
        "- DECISION 2026-12-09 owner: a plain owner line — q=zzz",
        "- some prose — q=0123456789",
    ])
    lines = oq.q_lines(text)
    waiting = next(ln for ln in lines if ln.role == "waiting")
    owner = next(ln for ln in lines if ln.role == "owner")
    assert waiting.open is False and waiting.question == q
    assert owner.action == "option" and owner.option == "B" and owner.words == "B, the dashboard"
    assert [ln.role for ln in lines if ln.id == "0123456789"] == ["malformed"]


def test_q_lines_two_of_a_role_are_ambiguous(oq):
    line = ("- DECISION 2026-12-09 proceeded-on-recommendation (veto until 2026-12-10T1200Z, phase plan): "
            "option A (x) — Q? — q=0123456789")
    assert oq.find(oq.q_lines(line + "\n" + line), "0123456789") == "ambiguous"


# --- T2: classification -------------------------------------------------------------


def _block(oq, extra: str = "", reversible: str = "yes — the order is one line of code"):
    return oq.parse_block(BLOCK.replace("yes — the order is one line of code", reversible)
                          .replace("plan phase", "plan phase" + extra))


def test_classify_reversible_without_hits(oq):
    assert oq.classify(_block(oq), [], {}) == ("reversible", [])


@pytest.mark.parametrize("extra, word", [
    (" — the round cap is near", "round cap"), (" — needs a waiver", "waiver"),
    (" — over-wip start", "over-wip"), (" — it changes the goal", "goal"),
    (" — das Ziel", "ziel"), (" — a migration", "migration"), (" — Daten löschen", "lösch"),
    (" — rotate the secret", "secret"), (" — api token", "token"), (" — cost rises", "cost"),
    (" — Kosten", "kosten"), (" — deploy now", "deploy"), (" — in Produktion", "produktion"),
    (" — publish the post", "publish"), (" — veröffentlichen", "veröffentlich"),
    (" — per the reference board", "reference board"), (" — the approved draft", "approved draft"),
])
def test_classify_rules(oq, extra, word):
    cls, reasons = oq.classify(_block(oq, extra), [], {})
    assert cls == "irreversible"
    assert any(word in r for r in reasons), reasons


def test_classify_not_reversible_policy_words_and_paths(oq):
    cls, reasons = oq.classify(_block(oq, reversible="no — the data is gone"), [], {})
    assert cls == "irreversible" and any("reversible" in r for r in reasons)
    cls, reasons = oq.classify(_block(oq, " — the banner"), [], {"owner_veto_words": ["banner"]})
    assert cls == "irreversible" and any("banner" in r for r in reasons)
    # words match at word start only: "goalkeeper" starts with goal, "subgoal" does not
    assert oq.classify(_block(oq, " — a subgoal"), [], {})[0] == "reversible"
    cls, reasons = oq.classify(_block(oq, " — see config/prod.pem"), [], {})
    assert cls == "irreversible" and any("config/prod.pem" in r for r in reasons)
    cls, reasons = oq.classify(_block(oq), ["src/app.py", "daten/löschung.sql"], {})
    assert cls == "irreversible" and any("daten/löschung.sql" in r for r in reasons)
    cls, reasons = oq.classify(_block(oq, " — the goal"), ["db/x.key"], {})
    assert len(reasons) == 2  # every hit reported


def test_classify_unreadable(oq):
    cls, reasons = oq.classify(_block(oq), None, {})
    assert cls == "irreversible" and any("git" in r for r in reasons)
    assert oq.classify("malformed: x", [], {})[0] == "irreversible"


def test_changed_paths_reads_committed_and_untracked_files(render_git, tmp_path, oq):
    out = render_git(tmp_path / "r", {"project_name": "oq"})
    git(out, "checkout", "-q", "-b", "7-feature")
    commit(out, "daten/löschung.sql", "x\n", "sql")
    write(out, "new dir/deep/x.key", "k\n")
    fork = git_out(out, "rev-parse", "main")
    paths = oq.changed_paths(out, fork)
    assert "daten/löschung.sql" in paths and "new dir/deep/x.key" in paths
    assert oq.classify(_block(oq), paths, {})[0] == "irreversible"
    assert oq.changed_paths(out, "0" * 40) is None
