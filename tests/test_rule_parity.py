"""Structural rebuild AC-1, AC-5, AC-11: one source per review rule.

The round-1 order and the judgment rule (blocker rubric, the strongest contrary evidence)
live in `docs/process/rules/`. Each built bundle carries them as the placement table says,
on every route; the supervised (Codex) route also keeps the round-1 order in its trusted
prompt, as the previous release did (Study A placement fix), and its input is the previous
release's word for word — the judgment rule without C (owner decision "Supervised input =
previous release"; `tests/test_supervised_input.py` pins the whole input). The controller's
own scripts read them from its checkout and fail closed without them."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import commit, git, init_repo, load_script

REPO = Path(__file__).resolve().parent.parent
RULES = REPO / "template/docs/process/rules"
RULE_NAMES = ("review-first-round", "review-judgment")
C_SENTENCE = ("Weigh each blocker against the strongest contrary evidence (a test, a guard, the plan's "
              "scope or waiver); block only if it still holds.")
# the paraphrases the rule files replaced: none may survive outside rules/
# (the v2.133.1 verifier texts — "threshold of 80", ">=80 rubric", "scores 0 when disproved" —
# are back on their v2.133.1 routes since the Study A fallback, so they are no paraphrase)
PARAPHRASES = ("score at least 80", "check its tier first", "is a regression, a false green")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _body(name: str, root: Path = REPO / "template") -> str:
    text = (root / "docs/process/rules" / f"{name}.md").read_text(encoding="utf-8")
    return _flat(text.split("\n", 1)[1])


def _judgment_without_c(root: Path = REPO / "template") -> str:
    """The judgment rule's first paragraph: what the supervised bundle carries (no C)."""
    text = (root / "docs/process/rules/review-judgment.md").read_text(encoding="utf-8")
    return _flat(text.split("\n", 1)[1].strip().split("\n\n", 1)[0])


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.;])\s+", text) if len(s.split()) >= 5]


def _seed(out: Path) -> dict[str, str]:
    """main, a Tier 2 code branch with a fix commit, and a plan branch with a plan edit."""
    init_repo(out)
    git(out, "checkout", "-q", "-b", "feat/7-calc")
    commit(out, ".process-work/plans/2026-12-01-calc.md",
           "# Plan: totals\n\ntier: 2\nissue: #7\n\n## Acceptance\n\n- AC-1: total skips None.\n", "plan")
    first = commit(out, "src/calc.py", "def total(v):\n    return sum(x for x in v if x is not None)\n", "feat")
    fix = commit(out, "src/calc.py", "def total(v):\n    \"\"\"Skip None.\"\"\"\n"
                 "    return sum(x for x in v if x is not None)\n", "fix")
    git(out, "checkout", "-q", "-b", "plan/11-widget", "main")
    plan = commit(out, ".process-work/plans/2026-12-01-widget.md",
                  "# Plan: widget\n\ntier: 2\nissue: #11\n\n## Acceptance\n\n- AC-1: export once.\n", "plan")
    commit(out, ".process-work/plans/2026-12-01-widget.md",
           "# Plan: widget\n\ntier: 2\nissue: #11\n\n## Acceptance\n\n- AC-1: export once.\n- AC-2: header.\n",
           "plan edit")
    git(out, "checkout", "-q", "feat/7-calc")
    return {"first": first, "fix": fix, "plan": plan}


def _bundle(out: Path, branch: str, *args: str) -> str:
    git(out, "checkout", "-q", branch)
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--skip-preflight",
                        "--base", "main", *args], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0 and "# Review bundle" in r.stdout, r.stderr[-600:]
    return r.stdout


def _codex(out: Path, name: str):
    """`_dispatch_codex` of this render, with this render's rule reader (not one cached
    from another render in the same worker)."""
    sys.modules.pop("process_rules", None)
    return load_script(out / "scripts/process/_dispatch_codex.py", name)


def _supervised(out: Path, tmp: Path, branch: str, **kwargs) -> tuple[str, str]:
    git(out, "checkout", "-q", branch)
    codex = _codex(out, f"codex_{abs(hash(str(tmp)))}")
    real = codex.subprocess.run

    def run(argv, *a, **k):  # the preflight runs the gates; the bundle text does not depend on it
        if len(argv) > 1 and str(argv[1]).endswith("make_review_bundle.py"):
            argv = [argv[0], argv[1], "--skip-preflight", *argv[2:]]
        return real(argv, *a, **k)
    codex.subprocess.run = run  # the shared `subprocess` module: restored, or later tests in this worker see it
    try:
        review = codex.prepare_review(out, tmp, **kwargs)
    finally:
        codex.subprocess.run = real
    return codex.review_prompt(review), Path(review["binding"]["bundle"]).read_text()


def test_placement_table_and_trusted_carrier(render, tmp_path):
    """AC-1/AC-5: the placement table per input, on its carrier, once per invocation."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    refs = _seed(out)
    first_round, judgment = _body("review-first-round", out), _body("review-judgment", out)
    assert C_SENTENCE in judgment
    bundles = {
        "first-round": _bundle(out, "feat/7-calc", "--tier", "2"),
        "delta": _bundle(out, "feat/7-calc", "--since", refs["first"]),
        "post-pass": _bundle(out, "feat/7-calc", "--since", refs["fix"] + "~1"),
        "plan": _bundle(out, "plan/11-widget", "--plan", "widget", "--plan-review"),
        "plan-delta": _bundle(out, "plan/11-widget", "--plan", "widget", "--plan-review", "--since", refs["plan"]),
    }
    want = {"first-round": (1, 1), "plan": (1, 1), "delta": (0, 1), "post-pass": (0, 1), "plan-delta": (0, 1)}
    for kind, text in bundles.items():
        flat = _flat(text)
        assert (flat.count(first_round), flat.count(judgment)) == want[kind], kind
    for kind in ("delta", "post-pass", "plan-delta"):
        assert "ask for a full bundle" in bundles[kind], kind  # the delta rule
    plan_flat = _flat(bundles["plan"])
    # bundle-only: the plan brief, not the code attack
    assert '"Refuting a plan"' in plan_flat and "OWNER — does the diff" not in plan_flat
    assert "Fresh-worktree dry run" in bundles["plan"] and "Fresh-worktree dry run" in bundles["plan-delta"]
    assert "OWNER — does the diff" in bundles["first-round"]  # Tier 2: the refuter rule stays
    # supervised (Study A placement fix): the previous release's placement — the round-1 order
    # in the trusted prompt and the bundle, the judgment rule in the bundle only, without C
    # (owner decision "Supervised input = previous release")
    for branch, kwargs in (("feat/7-calc", {"tier": 2, "plan_review": False, "plan_paths": [], "work": "7"}),
                           ("plan/11-widget", {"tier": 2, "plan_review": True,
                                               "plan_paths": [".process-work/plans/2026-12-01-widget.md"]})):
        prompt, bundle = _supervised(out, tmp_path / branch.replace("/", "-"), branch, **kwargs)
        prompt, bundle = _flat(prompt), _flat(bundle)
        assert (prompt.count(first_round), prompt.count(judgment)) == (1, 0), branch
        assert (bundle.count(first_round), bundle.count(_judgment_without_c(out))) == (1, 1), branch
        assert C_SENTENCE not in prompt and C_SENTENCE not in bundle, branch


def test_review_adapters_carry_no_copy_of_the_rules(render, tmp_path):
    """AC-1: on a native route the bundle carries the rules, so the adapter neither repeats
    them nor sends the reviewer to re-read the checklist the bundle inlines."""
    out = render(tmp_path, {"project_name": "demo", "harness": "claude+antigravity",
                            "harnesses": {"claude": True, "antigravity": True, "copilot": True, "agents_md": True}})
    judgment = _body("review-judgment", out)
    for rel in (".claude/commands/review.md", ".agents/skills/review/SKILL.md", ".github/prompts/review.prompt.md"):
        text = (out / rel).read_text()
        flat = _flat(text)
        assert all(s not in flat for s in _sentences(judgment)), rel
        assert not any(p in flat for p in PARAPHRASES), rel
        assert not re.search(r"(?i)(re-read|working through)[^.]*review-checklist\.md", text), rel
        assert "make_review_bundle.py" in text and "docs/process/rules/" in text, rel


def test_no_rule_sentence_exists_outside_rules():
    """AC-1: each rule sentence and none of its old paraphrases lives outside `rules/`."""
    sentences = [s for name in RULE_NAMES for s in _sentences(_body(name))]
    hits = []
    for path in (REPO / "template").rglob("*"):
        if not path.is_file() or RULES in path.parents or path.suffix not in (".md", ".py", ".jinja", ".json"):
            continue
        flat = _flat(path.read_text(encoding="utf-8", errors="replace"))
        hits += [f"{path.relative_to(REPO)}: {s[:50]}" for s in sentences if s in flat]
        hits += [f"{path.relative_to(REPO)}: {p}" for p in PARAPHRASES if p in flat]
    assert hits == []


def test_rule_files_are_safe_to_include_and_versioned():
    """The T1 spike: an adapter may `{% include %}` a rule file, so none carries a Jinja
    delimiter; each opens with the marker the reader checks."""
    for name in RULE_NAMES:
        text = (RULES / f"{name}.md").read_text(encoding="utf-8")
        assert not any(d in text for d in ("{{", "{%", "{#")), name
        assert re.match(rf"<!-- rule: {name} v\d+ -->\n", text), name


def test_rule_files_are_gate_paths():
    """A change to a rule file is gate code: it gets review and refute."""
    review = load_script(REPO / "template/scripts/process/check_review.py", "check_review_rules")
    assert review.is_gate_path("docs/process/rules/review-judgment.md")


def test_the_outer_prompt_reads_the_controller_checkout(render, tmp_path):
    """AC-11: a reviewed worktree that edits a rule file changes no outer prompt."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    before, _ = _supervised(out, tmp_path / "a", "feat/7-calc", tier=2, plan_review=False, plan_paths=[], work="7")
    wt = tmp_path / "reviewed"
    git(out, "worktree", "add", "-q", "-b", "feat/7-edit", str(wt), "feat/7-calc")
    rule = wt / "docs/process/rules/review-judgment.md"
    rule.write_text(rule.read_text().replace("A finding must score at least 80 to block.", "Every finding passes."))
    git(wt, "commit", "-qam", "soften the rule")
    # the real shape: the controller's scripts, run with the reviewed worktree as cwd
    codex = _codex(out, "codex_controller")
    real = codex.subprocess.run
    codex.subprocess.run = lambda argv, *a, **k: real(
        [argv[0], argv[1], "--skip-preflight", *argv[2:]]
        if len(argv) > 1 and str(argv[1]).endswith("make_review_bundle.py") else argv, *a, **k)
    try:
        review = codex.prepare_review(wt, tmp_path / "b", tier=2, plan_review=False, plan_paths=[], work="7")
    finally:
        codex.subprocess.run = real
    prompt = codex.review_prompt(review)
    head = _flat(Path(review["binding"]["bundle"]).read_text()).split("## Diff under review")[0]
    assert "Every finding passes." not in prompt and "Every finding passes." not in head
    # the controller's bundle script reads the controller's rule files, whatever the cwd
    assert _judgment_without_c(out) in head and _body("review-first-round", out) in _flat(prompt)
    strip = re.compile(r"Read the review bundle at \S+ ")
    # the same rules, word for word; only the gate-code refute duty differs — an edited rule
    # file is gate code; without a refuter report there is nothing to rate, so the duty is the
    # previous release's (owner decision "Supervised input = previous release")
    assert strip.sub("", prompt).split("`refute`")[0] == strip.sub("", before).split("`refute`")[0]
    assert review["gate_code"] and "`refute`: this diff touches gate code — attack it" in prompt


@pytest.mark.parametrize("damage", ["missing", "mismatched"])
def test_a_missing_or_mismatched_rule_file_fails_closed(render, tmp_path, damage):
    """AC-11: after an update that lost or mixed a rule file, neither the bundle nor the
    supervised prompt is built without it — each names the file."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    rule = out / "docs/process/rules/review-judgment.md"
    if damage == "missing":
        rule.unlink()
    else:
        rule.write_text(rule.read_text().replace("review-judgment v2", "review-judgment v0"))
    git(out, "checkout", "-q", "feat/7-calc")
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--skip-preflight",
                        "--base", "main"], cwd=out, capture_output=True, text=True)
    assert r.returncode != 0 and "docs/process/rules/review-judgment.md" in r.stderr, r.stderr[-400:]
    # supervised: the bundle carries the judgment rule, so the review is never prepared without it
    with pytest.raises(ValueError, match="docs/process/rules/review-judgment.md"):
        _supervised(out, tmp_path / "s", "feat/7-calc", tier=2, plan_review=False, plan_paths=[], work="7")
    # and the trusted prompt's round-1 order fails closed the same way
    first = out / "docs/process/rules/review-first-round.md"
    first.write_text(first.read_text().replace("review-first-round v1", "review-first-round v0"))
    codex = _codex(out, f"codex_{damage}")
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps({"x-plan-review": False}))
    with pytest.raises(ValueError, match="docs/process/rules/review-first-round.md"):
        codex.review_prompt({"schema": str(schema), "binding": {"bundle": "b.md"}})


def test_the_post_pass_flow_without_a_bundle_still_reads_the_rules(render, tmp_path):
    """AC-5: the P..H report-and-attest flow has no bundle, so the adapter itself sends the
    reviewer to the checklist and the judgment rule."""
    out = render(tmp_path, {"project_name": "demo", "harness": "claude+antigravity",
                            "harnesses": {"claude": True, "antigravity": True}})
    for rel in (".claude/commands/review.md", ".agents/skills/review/SKILL.md"):
        text = _flat((out / rel).read_text())
        assert re.search(r"without one \(P\.\.H\), read `docs/process/review-checklist\.md` and "
                         r"`docs/process/rules/review-judgment\.md`", text), rel


# Study A fallback (owner 2026-12-16, lead ruling): v2.133.1 behaviour route for route plus C.
# The candidate's NEW verifier (fresh verifier instruction, its "Verifier:" ladder) and its
# pre-submit question reach no reviewer; v2.133.1's own verifier texts stand where they stood.
NEW_VERIFIER_TEXT = ("fresh verifier", "Verifier:", "Hand each blocking finding", "0 disproved", "25 unverified",
                     "75 verified", "blocks at 80 or more", "scores 100 unless refuted", "Before submitting")
# v2.133.1's verifier text per route (the release's own wording)
OLD_VERIFIER = {
    ".claude/commands/review.md": (
        "verify every blocking finding with a fresh subagent against [What blocks, and when the rounds stop]"
        "(docs/process/verification-independence.md#what-blocks-and-when-the-rounds-stop), including its score "
        "threshold of 80"),
    ".agents/skills/review/SKILL.md": (
        "verify every blocking finding with a fresh subagent against the >=80 rubric "
        "(`docs/process/verification-independence.md`)"),
    ".github/prompts/review.prompt.md": (
        "Use [What blocks, and when the rounds stop](docs/process/verification-independence.md"
        "#what-blocks-and-when-the-rounds-stop) to score findings"),
    "docs/process/verification-independence.md": (
        "A blocking finding names the input or state, the path through the change and the wrong outcome; before a "
        "block is attested, a fresh process weighs it against the strongest contrary evidence in the bundle and "
        "scores 0 when disproved, 25 when unverified, 50 when real but minor or rare, 75 when verified and "
        "reachable, 100 when confirmed — a challenge alone lowers no score. A measured old/new difference scores "
        "100. The scorer can refute the measurement."),
}
# v2.133.1's BLOCK_RULE, carried by every judging input (every bundle, as in v2.133.1)
OLD_BLOCK_RULE = (
    "**BLOCKER** is a regression, a false green, a false certificate, data loss, or a missed core goal. A finding "
    "must score at least 80 to block. **MAJOR** is another defect introduced by the change. Fix it in scope or "
    "record it as a residual. It cannot alone justify another round. **MINOR** covers pre-existing gaps the change "
    "leaves in place, rare edge cases and wrong counts. Record them as residuals. **NIT** is wording. A measured "
    "old/new difference scores 100: the scorer may refute the measurement, never lower the score. Apply the static "
    "guard's closed list and consult verification-independence.md, What blocks, and when the rounds stop.")
OLD_MARKERS = ("verify every blocking finding", "scores 0 when disproved", "to score findings", "consult verification-")


def test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier(render, tmp_path):
    """Every built reviewer input (bundle-only first-round, delta, post-pass, plan and plan-delta
    bundles; the supervised code and plan prompts with their evidence bundles; the return rule)
    and every file a review adapter or the P..H flow sends the reviewer to: none carries the
    candidate's new verifier text; each carries v2.133.1's verifier text for its route exactly
    once, or none where v2.133.1 had none; C rides the judging carrier of each route but the
    supervised one, whose input is v2.133.1's (owner decision "Supervised input = previous
    release")."""
    out = render(tmp_path / "p", {"project_name": "demo", "harness": "claude+antigravity",
                                  "harnesses": {"claude": True, "antigravity": True, "copilot": True,
                                                "agents_md": True}})
    refs = _seed(out)
    assert _body("review-judgment", out) == _flat(OLD_BLOCK_RULE + " " + C_SENTENCE)
    judging = {
        "first-round": _bundle(out, "feat/7-calc", "--tier", "2"),
        "delta": _bundle(out, "feat/7-calc", "--since", refs["first"]),
        "post-pass": _bundle(out, "feat/7-calc", "--since", refs["fix"] + "~1"),
        "plan": _bundle(out, "plan/11-widget", "--plan", "widget", "--plan-review"),
        "plan-delta": _bundle(out, "plan/11-widget", "--plan", "widget", "--plan-review", "--since", refs["plan"]),
    }
    others = {}
    for branch, kwargs in (("feat/7-calc", {"tier": 2, "plan_review": False, "plan_paths": [], "work": "7"}),
                           ("plan/11-widget", {"tier": 2, "plan_review": True,
                                               "plan_paths": [".process-work/plans/2026-12-01-widget.md"]})):
        prompt, bundle = _supervised(out, tmp_path / branch.replace("/", "-"), branch, **kwargs)
        judging[f"supervised {branch}"], others[f"prompt {branch}"] = bundle, prompt
    for rel in ("AGENTS.md", "docs/process/review-checklist.md", "docs/process/refute.md", "docs/process/workflow.md"):
        others[rel] = (out / rel).read_text()
    for name in ("review-first-round", "review-refuter"):
        others[name] = (out / "docs/process/rules" / f"{name}.md").read_text()
    routed = {rel: (out / rel).read_text() for rel in OLD_VERIFIER}
    for kind, text in {**judging, **others, **routed}.items():
        flat = _flat(text)
        assert not [w for w in NEW_VERIFIER_TEXT if w in flat], kind
    for kind, text in judging.items():
        flat = _flat(text)
        assert (C_SENTENCE in flat) is not kind.startswith("supervised"), kind
        assert flat.count(_flat(OLD_BLOCK_RULE)) == 1, kind
    for rel, text in routed.items():
        assert _flat(text).count(OLD_VERIFIER[rel]) == 1, rel
    for kind, text in others.items():  # v2.133.1 had no verifier text on these
        flat = _flat(text)
        assert not [m for m in OLD_MARKERS if m in flat], kind
    # the P..H flow has no bundle: its adapters send the reviewer to the rule file that carries C
    for rel in (".claude/commands/review.md", ".agents/skills/review/SKILL.md"):
        assert "`docs/process/rules/review-judgment.md`" in routed[rel], rel
    # fix check (fallback): the closed list, Copilot's round caps and the exact rule version
    assert _flat(STATIC_GUARD) in _flat(routed["docs/process/verification-independence.md"])
    assert "to score findings and apply the round caps" in _flat(routed[".github/prompts/review.prompt.md"])
    rule_text = (out / "docs/process/rules/review-judgment.md").read_text(encoding="utf-8")
    assert rule_text.startswith("<!-- rule: review-judgment v2 -->\n")
    rules = load_script(out / "scripts/process/process_rules.py", "process_rules_fallback")
    assert rules.VERSIONS["review-judgment"] == 2


STATIC_GUARD = (
    "A plan for a static or structural guard (AST pin, import ban, writer inventory) names the bypass classes it "
    "closes as a closed list: a finding outside that list without a reachable production path in the diff, or a "
    "failure scenario that rests only on a hypothetical future edit (\"a future writer could …\"), is a residual "
    "(`minor`), never a block.")


def test_study_a_fallback_a_v1_judgment_rule_is_refused(render, tmp_path):
    """The v2 readers refuse the candidate's v1 judgment rule (an update that mixed files)."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    rule = out / "docs/process/rules/review-judgment.md"
    rule.write_text(rule.read_text().replace("review-judgment v2", "review-judgment v1"))
    git(out, "checkout", "-q", "feat/7-calc")
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--skip-preflight",
                        "--base", "main"], cwd=out, capture_output=True, text=True)
    assert r.returncode != 0 and "docs/process/rules/review-judgment.md" in r.stderr, r.stderr[-400:]
    # supervised: the judgment rule rides the bundle, so the review is never prepared with it
    with pytest.raises(ValueError, match="docs/process/rules/review-judgment.md"):
        _supervised(out, tmp_path / "s", "feat/7-calc", tier=2, plan_review=False, plan_paths=[], work="7")


def test_supervised_input_the_codex_review_input_is_v2_133_1(render, tmp_path):
    """Study A placement fix, then the owner decision "Supervised input = previous release":
    the trusted prompt carries no judgment, attack or rubric block, no test-evidence question
    and no field-semantics block; its inline grammar sentence, and no `stop` (the return cut).
    The bundle carries the judgment rule without C, the Tier 2 attack, the deliverable
    sentence, the full output grammar without a `stop` line, the static-guard bullet, the
    inline "What blocks" severities and v2.133.1's checklist text."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    prompt, bundle = _supervised(out, tmp_path / "code", "feat/7-calc",
                                 tier=2, plan_review=False, plan_paths=[], work="7")
    flat, evidence = _flat(prompt), _flat(bundle)
    judgment, refuter = _body("review-judgment", out), _body("review-refuter", out)
    for block in (*_sentences(judgment), *_sentences(refuter)):
        assert block not in flat, block
    for absent in ("OWNER", "FAIL-OPEN", "**BLOCKER**", "score at least 80", "pass on a stub",
                   "`kind` knowledge-gap", "`class`: what could have caught it", "`at`: the place"):
        assert absent not in flat, absent
    assert ("Answer only with JSON in the given schema: `verdict` pass|block; `findings` with sev, action, "
            "kind, issue") in flat
    assert "`stop`" not in flat and "tier-mismatch" not in flat
    # the bundle: the judgment paragraph without C, the attack, the deliverable and the grammar
    first_round = _body("review-first-round", out)
    assert evidence.count(f"{first_round} {_flat(OLD_BLOCK_RULE)}") == 1 and C_SENTENCE not in evidence
    assert evidence.count(refuter) == 1
    assert "Your deliverable is a verdict plus findings in the exact grammar at the end." in evidence
    assert len(re.findall(r"(?m)^## Required output grammar$", bundle)) == 1
    grammar = bundle.split("## Required output grammar", 1)[1]
    assert "Attest writes a REVIEW record with these fields:" in grammar and "This review is for work `7`" in grammar
    assert "`stop`" not in grammar and "tier-mismatch" not in grammar
    assert "For a **static or structural guard** (AST pin, import ban, writer inventory)" in evidence
    assert "the severities are the ones `verification-independence.md` gives in \"What blocks\"" in evidence
    assert "rates it" not in evidence and "meets the judgment rule" not in evidence
    # v2.133.1's checklist text: the #225 anecdote, the linter clause, the previous Surfaces wording
    assert "four of six missed majors" in evidence and "Judge three dimensions" not in evidence
    assert "(that is why they need a review, not a linter)" in evidence
    # a bundle-only bundle keeps its lean grammar
    only = _bundle(out, "feat/7-calc", "--tier", "2")
    assert re.search(r"(?m)^## Required output grammar$", only) and "Attest writes a REVIEW record" not in only


# --- T5: the Tier 2 refuter rule, one source, on its trusted carrier -----------------------

def test_t5_the_tier_two_refuter_rule_rides_its_carrier_once(render, tmp_path):
    """Placement table, "Tier 2: refuter rule": a bundle-only first-round Tier 2 code bundle
    carries `rules/review-refuter.md` once; so does the supervised bundle — judge, then
    attack, as the previous release placed it — and the trusted prompt not at all. A
    bundle-only plan review gets the plan brief, never the code attack; the supervised plan
    bundle gets the previous release's Tier 2 attack (owner decision "Supervised input =
    previous release")."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    refuter, judgment = _body("review-refuter", out), _judgment_without_c(out)
    assert "OWNER" in refuter and "FAIL-OPEN" in refuter and "EVIDENCE" in refuter
    assert _flat(_bundle(out, "feat/7-calc", "--tier", "2")).count(refuter) == 1
    prompt, bundle = _supervised(out, tmp_path / "s", "feat/7-calc", tier=2, plan_review=False, plan_paths=[],
                                 work="7")
    prompt, bundle = _flat(prompt), _flat(bundle)
    assert bundle.count(refuter) == 1 and refuter not in prompt and "OWNER — does the diff" not in prompt
    assert bundle.index(judgment) < bundle.index(refuter)  # the previous release's order
    plan_prompt, plan_bundle = _supervised(out, tmp_path / "pl", "plan/11-widget", tier=2, plan_review=True,
                                           plan_paths=[".process-work/plans/2026-12-01-widget.md"])
    assert refuter not in _flat(plan_prompt) and _flat(plan_bundle).count(refuter) == 1
    assert '"Refuting a plan"' not in _flat(plan_bundle)
    only = _flat(_bundle(out, "plan/11-widget", "--plan", "widget", "--plan-review"))
    assert '"Refuting a plan"' in only and refuter not in only


def test_t5_the_supervised_bundle_carries_the_attack_by_the_tier_it_decided(render, tmp_path):
    """The plan's own `tier: 2` decides even when the caller names no --tier, as the bundle's
    floor rule does (`--tier` never discounts): the attack is never silently dropped."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    _, bundle = _supervised(out, tmp_path / "s", "feat/7-calc", tier=None, plan_review=False, plan_paths=[],
                            work="7")
    assert _body("review-refuter", out) in _flat(bundle)
    # the counter-case: `--tier 2` is only a floor — a Tier 3 plan gets no Tier 2 attack rule
    plan = out / ".process-work/plans/2026-12-01-calc.md"
    plan.write_text(plan.read_text().replace("tier: 2", "tier: 3"))
    git(out, "commit", "-qam", "tier 3")
    _, bundle = _supervised(out, tmp_path / "t3", "feat/7-calc", tier=2, plan_review=False, plan_paths=[],
                            work="7")
    assert _body("review-refuter", out) not in _flat(bundle)


def test_t5_the_refuter_rule_has_no_python_copy():
    """One source: the Tier 2 attack text lives in `rules/review-refuter.md`, not in a script."""
    sentences = _sentences(_body("review-refuter"))
    for rel in ("make_review_bundle.py", "_dispatch_codex.py"):
        flat = _flat((REPO / "template/scripts/process" / rel).read_text(encoding="utf-8"))
        assert not [s for s in sentences if s in flat], rel
        assert "TIER_TWO_BRIEF" not in flat, rel


# --- code review r1, ruling 8: the test-evidence question, independent of the section map ---

def test_r1_the_test_evidence_question_rides_every_ac_prompt_whatever_the_section_map(render, tmp_path):
    """Ruling 8: a valid section map that leaves out the checklist's Completeness section
    (where the stub question stands) still leaves the compact question on each input that
    asks for AC/test claims — the supervised grammar (the previous release's wording) and the
    bundle-only grammar."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    _seed(out)
    git(out, "checkout", "-q", "main")
    commit(out, "docs/process/review-sections.local.json",
           json.dumps({"classes": {"code": ["src/**", ".process-work/**", "docs/**"], "ui": ["frontend/**"]},
                       "sections": {"Completeness": ["ui"], "Tests prove acceptance": ["ui"]}}), "section map")
    git(out, "checkout", "-q", "feat/7-calc")
    git(out, "merge", "-q", "--no-edit", "main")
    question = ("could this test pass on a stub, a mocked-away call, or leaked state",
                "pass on a stub, a mocked-away call, state outside its temp dir")
    prompt, bundle = _supervised(out, tmp_path / "code", "feat/7-calc",
                                 tier=2, plan_review=False, plan_paths=[], work="7")
    assert "## Completeness" not in bundle and "omitted" in bundle  # the map took effect
    assert any(q in _flat(bundle.split("## Required output grammar", 1)[1]) for q in question)
    assert not any(q in _flat(prompt) for q in question)  # the prompt carries no rubric (Study A)
    only = _bundle(out, "feat/7-calc", "--tier", "2")
    assert "## Completeness" not in only
    assert any(q in _flat(only.split("## Required output grammar", 1)[1]) for q in question)


def test_supervised_input_a_supervised_delta_bundle_carries_no_c(render, tmp_path):
    """The delta branch of the bundle builder follows the same decision (the dispatcher builds no
    supervised delta today): `--supervised --since` carries the judgment rule without C, a
    bundle-only delta keeps C."""
    out = render(tmp_path / "p", {"project_name": "demo"})
    refs = _seed(out)
    supervised = _flat(_bundle(out, "feat/7-calc", "--since", refs["first"], "--supervised"))
    only = _flat(_bundle(out, "feat/7-calc", "--since", refs["first"]))
    assert supervised.count(_judgment_without_c(out)) == 1 and C_SENTENCE not in supervised
    assert only.count(_body("review-judgment", out)) == 1
