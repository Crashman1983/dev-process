"""Structural rebuild T3: phase questions, one source per phase.

Each phase (brainstorm, plan, implement, self-check, repair, quick) asks a few concrete
questions from one file under `docs/process/rules/`. The phase adapters include them at
render, the dispatched execute and fix-round prompts read the repair rule from the
controller's checkout, and `workflow.md` points to them instead of repeating them."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from _helpers import load_script

REPO = Path(__file__).resolve().parent.parent
RULES = REPO / "template/docs/process/rules"
PHASES = ("phase-brainstorm", "phase-plan", "phase-implement", "phase-self-check", "phase-repair", "phase-quick")
ALL = {"project_name": "demo", "harness": "claude+antigravity",
       "harnesses": {"claude": True, "antigravity": True, "copilot": True, "agents_md": True}}
# how each rendered phase adapter delivers its rules: "inc" = included at render (once,
# without the marker line), "read" = named as a read of the rule file. An adapter
# includes a rule where its delivered words still drop (structural rebuild AC-2), else
# names it; the Copilot prompts read the workflow.md section that names them.
CARRIES = {
    "claude": {"brainstorm": {"phase-brainstorm": "inc"}, "plan": {"phase-plan": "inc"},
               "execute": {"phase-implement": "inc", "phase-self-check": "inc", "phase-repair": "read"},
               "quick": {"phase-quick": "inc", "phase-self-check": "read"}},
    "antigravity": {"brainstorm": {"phase-brainstorm": "read"}, "plan": {"phase-plan": "read"},
                    "execute": {"phase-implement": "read", "phase-self-check": "inc", "phase-repair": "read"},
                    "quick": {"phase-quick": "read", "phase-self-check": "read"}},
}
SECTIONS = {"brainstorm": "Brainstorm", "plan": "Plan", "execute": "Execute", "quick": "Quick"}
ADAPTERS = {"claude": ".claude/commands/{}.md", "antigravity": ".agents/skills/{}/SKILL.md",
            "copilot": ".github/prompts/{}.prompt.md"}
# the old directive wording the questions replaced: none survives in template source
PARAPHRASES = ("compare the first differing effect before and after the repair",
               "per blocker, identify sibling sites and write a class test",
               "write a class test across sibling sites",
               "state the mini-contract — goal, touched files, risk and the change as one observable sentence")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _body(name: str, root: Path = REPO / "template") -> str:
    return _flat((root / "docs/process/rules" / f"{name}.md").read_text(encoding="utf-8").split("\n", 1)[1])


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.;?])\s+", text) if len(s.split()) >= 5]


@pytest.fixture(autouse=True)
def _no_cached_rule_reader():
    """A test here may damage its render's rule files; no later test in this worker may
    find that render's reader cached under the shared name."""
    yield
    sys.modules.pop("process_rules", None)


def _dispatch(out: Path):
    sys.modules.pop("process_rules", None)  # this render's rule reader, not one cached from another
    return load_script(out / "scripts/process/dispatch.py", f"dispatch_t3_{abs(hash(str(out)))}")


def test_phase_rule_files_are_versioned_and_safe_to_include():
    rules = load_script(REPO / "template/scripts/process/process_rules.py", "process_rules_t3")
    for name in PHASES:
        text = (RULES / f"{name}.md").read_text(encoding="utf-8")
        assert re.match(rf"<!-- rule: {name} v\d+ -->\n", text), name
        assert not any(d in text for d in ("{{", "{%", "{#")), name
        assert name in rules.VERSIONS, name


@pytest.mark.parametrize("speckit", [True, False])
def test_every_phase_adapter_delivers_its_questions_once(render, tmp_path, speckit):
    """Each phase adapter on each harness delivers each of its rules exactly once: the
    text included at render, or the rule file named as a read; the Copilot prompts read
    the phase's section of workflow.md, which names the rule files."""
    out = render(tmp_path, {**ALL, "modules": {"speckit": speckit}})
    for harness, phases in CARRIES.items():
        for phase, rules in phases.items():
            rel = ADAPTERS[harness].format(phase)
            text = (out / rel).read_text(encoding="utf-8")
            assert "<!-- rule:" not in text and "{%" not in text, rel
            flat = _flat(text)
            for name, how in rules.items():
                body, pointer = _body(name, out), f"`docs/process/rules/{name}.md`"
                if how == "inc":
                    assert flat.count(body) == 1 and pointer not in text, (rel, name)
                else:
                    assert text.count(pointer) == 1 and body not in flat, (rel, name)
    for phase, section in SECTIONS.items():
        rel = ADAPTERS["copilot"].format(phase)
        text = _flat((out / rel).read_text(encoding="utf-8"))
        assert re.search(rf"`docs/process/workflow\.md`[^.`]{{0,20}}{section}", text), rel


def test_workflow_phase_sections_point_to_their_questions(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    text = (out / "docs/process/workflow.md").read_text(encoding="utf-8")
    sections = dict(re.findall(r"^## (\w+)\n(.*?)(?=^## |\Z)", text, re.S | re.M))
    for section, names in {"Brainstorm": ("phase-brainstorm",), "Plan": ("phase-plan",),
                           "Execute": ("phase-implement", "phase-repair", "phase-self-check"),
                           "Quick": ("phase-quick", "phase-self-check")}.items():
        for name in names:
            assert f"`docs/process/rules/{name}.md`" in sections[section], (section, name)
            assert _body(name, out) not in _flat(sections[section]), (section, name)


def test_no_phase_question_exists_outside_rules():
    """One source: no question or directive of a phase rule, and none of the old
    paraphrases, is copied into template source outside `rules/`."""
    sentences = [s for name in PHASES for s in _sentences(_body(name))]
    hits = []
    for path in (REPO / "template").rglob("*"):
        if not path.is_file() or RULES in path.parents or path.suffix not in (".md", ".py", ".jinja", ".json"):
            continue
        flat = _flat(path.read_text(encoding="utf-8", errors="replace"))
        hits += [f"{path.relative_to(REPO)}: {s[:50]}" for s in sentences if s in flat]
        hits += [f"{path.relative_to(REPO)}: {p[:50]}" for p in PARAPHRASES if p in flat]
    assert hits == []


def test_the_first_render_question_sits_under_the_ui_condition():
    """Only a change that touches what counts as UI (DoD D8) asks about its first render;
    a headless change meets no render question, render duty or waiver."""
    check = _body("phase-self-check")
    condition = "If the change touches what counts as UI (`areas.ui` or a design contract's `paths`, DoD D8):"
    assert condition in check
    before, after = check.split(condition)
    assert "render" not in before and "first render" in after
    assert not any(w in check for w in ("n/a", "waive", "waiver"))
    for name in PHASES:
        if name != "phase-self-check":
            assert "render" not in _body(name), name


def test_the_execute_and_fix_prompts_read_the_repair_rule_from_the_controller(render, tmp_path):
    """The repair questions ride the execute and the fix-round prompt, read from the
    checkout whose dispatch.py runs; an edit there changes the prompt (no Python copy)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    mod = _dispatch(out)
    repair = _body("phase-repair", out)
    for kwargs in ({}, {"fix_report": ".process-work/reviews/r1.md"}):
        text = _flat(mod.prompt_for("execute", 7, 2, "7-work", "m", **kwargs))
        assert text.count(repair) == 1, kwargs
    rule = out / "docs/process/rules/phase-repair.md"
    rule.write_text(rule.read_text().replace("Per blocker:", "For each blocker, now:"))
    assert "For each blocker, now:" in mod.prompt_for("execute", 7, 2, "7-work", "m")


@pytest.mark.parametrize("damage", ["missing", "mismatched"])
def test_a_missing_repair_rule_stops_the_start_with_a_message(render, tmp_path, monkeypatch, capsys, damage):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    rule = out / "docs/process/rules/phase-repair.md"
    if damage == "missing":
        rule.unlink()
    else:
        rule.write_text(rule.read_text().replace("phase-repair v1", "phase-repair v0"))
    mod = _dispatch(out)
    with pytest.raises(ValueError, match="docs/process/rules/phase-repair.md"):
        mod.prompt_for("execute", 7, 2, "7-work", "m")
    # the start refuses with that message instead of a traceback
    from test_dispatch import _code_branch, _git, _with_origin
    _code_branch(out)
    _with_origin(out, tmp_path)
    _git(out, "checkout", "-q", "main")
    real = mod.prompt_for
    monkeypatch.setattr(mod, "prompt_for", lambda *a, **k: real("execute", 7, 2, "7-work", "m"))
    rc = mod.start(out, issue=7, phase="execute", tier=1, branch="b", title=None, dry_run=True)
    assert rc == 3 and "docs/process/rules/phase-repair.md" in capsys.readouterr().err


def test_t6_the_implementer_meets_the_first_render_question_only_behind_the_ui_condition(render, tmp_path):
    """T6 (design §5, §8): before review, a change that touches what counts as UI is asked what
    its first render shows against the intent and what was improved; a headless change meets
    the question only behind that existing condition, so it owes no render and no waiver."""
    out = render(tmp_path, ALL)
    condition = "If the change touches what counts as UI (`areas.ui` or a design contract's `paths`, DoD D8):"
    for harness in ("claude", "antigravity"):
        text = _flat((out / ADAPTERS[harness].format("execute")).read_text(encoding="utf-8"))
        assert text.count(condition) == 1, harness
        before, after = text.split(condition)
        assert "first render" not in before, harness
        assert "what does your first render show against the intent, and what did you improve?" in after, harness
    dod = _flat((out / "docs/process/definition-of-ready-and-done.md").read_text(encoding="utf-8"))
    d8 = dod.split("| D8 | A UI story carries", 1)[1].split("| D9 |", 1)[0]
    assert "Inspect the most revealing required AFTER early; correct in scope" in d8
    assert "The reviewer judges the AFTER's design quality **against the intent**" in d8


# --- T5: the fix hierarchy, one source in the repair rule ---------------------------------
HIERARCHY = ("product", "test", "machine check", "instruction", "new rule last")


def test_t5_the_repair_rule_asks_the_fix_hierarchy_in_order():
    """Design §6: product → test → machine check → replace an instruction → a new rule last,
    asked by the repair rule (which the execute and fix-round prompts and adapters carry)."""
    asked = [s for s in _sentences(_body("phase-repair")) if "fix hierarchy" in s]
    assert len(asked) == 1, asked
    at = [asked[0].find(word) for word in HIERARCHY]
    assert -1 not in at and at == sorted(at), at


def test_t5_debug_and_maintaining_use_the_one_fix_hierarchy(render, tmp_path):
    """The Debug section and MAINTAINING.md name the repair rule's hierarchy instead of a copy;
    the third-fix trigger (invariant record with its table test) stays in Debug."""
    out = render(tmp_path, {"project_name": "demo"})
    text = (out / "docs/process/workflow.md").read_text(encoding="utf-8")
    debug = dict(re.findall(r"^## (\w+)\n(.*?)(?=^## |\Z)", text, re.S | re.M))["Debug"]
    assert "fix hierarchy" in debug and "`docs/process/rules/phase-repair.md`" in debug
    assert "Type: invariant" in debug and "table/property test" in debug
    maintaining = (REPO / "MAINTAINING.md").read_text(encoding="utf-8")
    assert "template/docs/process/rules/phase-repair.md" in maintaining
    assert "Stufen 1–4" in maintaining  # a plan that adds a rule sentence says why the others fail


# --- code review r1, rulings 9 and 10: the repair duties and quick's final check ------------

REPAIR_DUTIES = ("A changed shared function, or a rebuild of what another consumer reads, gets a differential "
                 "test: old and new reader, one input.",
                 "fix in steps by failure class, each step tested before the next.",
                 # code review r3 (lead ruling 5): the reader takes the first level that applies
                 "Take the first applicable fix hierarchy level, in order: product, test, machine check, "
                 "replaced instruction, new rule last.")
QUICK_FINAL = ("Before the first edit and again on the finished diff: can untrusted input reach a sink? Does it "
               "copy a behaviour instead of changing its owner?")


def _delivered(out: Path, harness: str, phase: str, rule: str) -> str:
    """What the adapter delivers of `rule`: its text when included, the rule file when named."""
    text = _flat((out / ADAPTERS[harness].format(phase)).read_text(encoding="utf-8"))
    return text if CARRIES[harness][phase][rule] == "inc" else _body(rule, out)


def test_r1_the_repair_duties_ride_every_repair_carrier(render, tmp_path):
    """Ruling 9: the differential-test duty for a rebuild another consumer reads, and the
    step-by-step failure-class fix with each step tested before the next, stand in the
    repair rule — in the dispatched execute and fix prompts and in each execute adapter."""
    out = render(tmp_path, ALL)
    mod = _dispatch(out)
    for kwargs in ({}, {"fix_report": ".process-work/reviews/r1.md"}):
        text = _flat(mod.prompt_for("execute", 7, 2, "7-work", "m", **kwargs))
        assert all(duty in text for duty in REPAIR_DUTIES), kwargs
    for harness in CARRIES:
        delivered = _delivered(out, harness, "execute", "phase-repair")
        assert all(duty in delivered for duty in REPAIR_DUTIES), harness


# code review r2 (lead ruling 7): the blocker without a code defect keeps its short record form
NON_CODE = "no code defect: `sites: none — <reason>`."


def test_r2_a_blocker_without_a_code_defect_keeps_its_record_form_on_every_repair_carrier(render, tmp_path):
    """A Tier 2 repair reader without a class-test duty still learns the `sites: none —
    <reason>` path: the repair rule says it, in the dispatched execute and fix prompts and
    in each execute adapter's delivery of the rule."""
    assert NON_CODE in _body("phase-repair")
    out = render(tmp_path, ALL)
    mod = _dispatch(out)
    for kwargs in ({}, {"fix_report": ".process-work/reviews/r1.md"}):
        assert NON_CODE in _flat(mod.prompt_for("execute", 7, 2, "7-work", "m", **kwargs)), kwargs
    for harness in CARRIES:
        assert NON_CODE in _delivered(out, harness, "execute", "phase-repair"), harness


def test_r1_quick_asks_ownership_and_untrusted_input_on_the_finished_diff(render, tmp_path):
    """Ruling 10: the duplicate-ownership and untrusted-input questions apply to quick's
    finished diff too, on each quick adapter."""
    out = render(tmp_path, ALL)
    for harness in CARRIES:
        assert QUICK_FINAL in _delivered(out, harness, "quick", "phase-quick"), harness


# --- U8 (AC-16/18): the plan-quality questions ride the rules without more words -------------
# the bodies' word counts before U8; the questions replaced words, they did not add any
U8_WORDS = {"phase-repair": 139, "phase-plan": 46}
U8_QUESTIONS = {
    "phase-repair": ("Which test reproduces it red first?", "Its other sites (search: command, hits)?",
                     "ACs and tasks intact?"),
    "phase-plan": ("which test fails on the base?", "`[assumption]` naming a spike/DECISION?",
                   "Which `DECISION`/`DECISION NEEDED` does it rest on?"),
}


@pytest.mark.parametrize("rule", sorted(U8_WORDS))
def test_u8_the_plan_quality_questions_stand_and_the_rule_does_not_grow(rule):
    body = _body(rule)
    assert all(q in body for q in U8_QUESTIONS[rule]), body
    assert len(body.split()) <= U8_WORDS[rule], len(body.split())
