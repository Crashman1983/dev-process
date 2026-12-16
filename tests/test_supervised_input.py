"""Owner decision "Supervised input = previous release" (structural rebuild plan).

The supervised review (Codex and Antigravity share it) hands the reviewer exactly the previous
release's input: `review_prompt` of `_dispatch_codex.py` plus the bundle of
`make_review_bundle.py --supervised`. `tests/fixtures/route-words/supervised-input/` holds
that input as the previous release rendered it on the route-word fixtures (a Tier 2 code
review, a gate-code review, the same gate change with its separate refuter's report bound,
a plan review, and the code review as another lens of a round that already blocked its head),
masked (`tools/route_words.py --ref <previous tag> --supervised-input`).
This tree, rendered and masked the same way, must match it line for line — apart from the
allowed lines below, each enforced by the current controller and identical whenever there
is nothing to rate."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests/fixtures/route-words/supervised-input"
KINDS = ("code", "gate", "gate-refuted", "plan", "code-lens")
LENS = "This head already carries a block of this round. For another lens of that round, pass `attest.py --round 1`."

# T5 (AC-10): with a separate refuter's report bound that has a CONFIRMED scenario
# (`refute_rated.bind` and `to_rate`, the one decision of prompt and bundle), the reviewer
# rates those scenarios — the controller validates one rating per scenario (`_validated`) and
# writes the rated record; the reviewer's own attack counts as none. With nothing to rate (no
# report, a stale one, or every scenario HELD), both lines are the previous release's (the
# `gate` kind pins that).
ALLOWED = {
    "gate-refuted.prompt": [(
        "`refute`: this diff touches gate code — attack it per docs/process/refute.md and give each attempt as "
        "one line (`survives: <attack>` or the defect it found).",
        "`refute`: rate each CONFIRMED scenario of the refuter's report .process-work/reviews/10-refute-r1.md as "
        "`<label>: <BLOCKER|MAJOR|MINOR> <NEW|PRE-EXISTING>`.")],
    "gate-refuted.bundle": [(
        "**REFUTE WARNING:** this diff changes gate code (scripts/process/route_probe.py) and <DATE>-probe.md "
        "carries no `REFUTE work=<its id> round=<r>: …` line — gate code is attacked by a fresh agent before its "
        "first review round, and a fix round's gate code again (`docs/process/refute.md`). Say in the verdict "
        "that it was not.",
        "**REFUTE TO RATE:** `.process-work/reviews/10-refute-r1.md` (<DATE>-probe.md) — rate each CONFIRMED "
        "scenario of the separate refuter's report (`refute.md`, \"What happens with the findings\").")],
}

# the v2.134 wording differences this decision reverted: each stands in the previous release's
# input, so a regenerated fixture cannot silently take them back
C_SENTENCE = "Weigh each blocker against the strongest contrary evidence"
PREVIOUS_ONLY = {
    "code.bundle": ("a review, not a linter)", "four of six missed majors in one\n  night", "(#225)",
                    "For any change with a UI surface. These are the defects that ship when nobody",
                    "- Does the **AFTER picture match the intent**?"),
    "plan.bundle": ("a review, not a linter)", "**Tier 2: the review is also the attack.**"),
}
V2134_ONLY = ("say so in one line and skip", "Judge three\ndimensions", "**Design quality:**",
              "Attack the plan with the plan brief")


def _tool():
    spec = importlib.util.spec_from_file_location("route_words", REPO / "tools/route_words.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["route_words"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    return _tool().supervised_inputs(None, tmp_path_factory.mktemp("supervised-input"))


def _pinned(name: str) -> str:
    return (FIXTURE / f"{name}.txt").read_text(encoding="utf-8")


def test_the_fixture_is_the_previous_releases_input():
    """The committed input carries what the previous release said and none of the reverted
    v2.134 wording, C included."""
    for kind in KINDS:
        for part in ("prompt", "bundle"):
            text = _pinned(f"{kind}.{part}")
            assert C_SENTENCE not in " ".join(text.split()), (kind, part)
            assert not [w for w in V2134_ONLY if w in text], (kind, part)
    for name, phrases in PREVIOUS_ONLY.items():
        text = _pinned(name)
        assert [p for p in phrases if p not in text] == [], name
    assert "touches gate code — attack it" in _pinned("gate.prompt")
    # the second-lens render reached the grammar's lens branch, not the first-lens wording
    assert LENS in _pinned("code-lens.bundle") and LENS not in _pinned("code.bundle")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("part", ("prompt", "bundle"))
def test_the_supervised_input_equals_the_previous_release(rendered, kind, part):
    """Line for line, after masking SHAs, dates, temp paths and the plan slug; only the
    allowed lines differ."""
    name = f"{kind}.{part}"
    want = _pinned(name)
    for old, new in ALLOWED.get(name, []):
        assert want.count(old) == 1, (name, old)
        want = want.replace(old, new)
    got = rendered[name]
    if got != want:
        import difflib  # noqa: PLC0415
        diff = "".join(difflib.unified_diff(want.splitlines(True), got.splitlines(True), "previous", "now", n=0))
        pytest.fail(f"{name} differs from the previous release's input:\n{diff[:4000]}")
