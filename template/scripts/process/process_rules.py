"""The process rule files, read from the checkout whose scripts run.

One source per rule: `docs/process/rules/<name>.md` (structural rebuild). Bundles, the
supervised review prompt and the dispatched execute prompt read them here. The path comes from this module's own
location — the controller's installed checkout — never from the working directory or
a reviewed worktree, so a branch under review that edits a rule file changes no outer
prompt (it shows up in the diff, as evidence).

Each file opens with `<!-- rule: <name> v<n> -->`. A file that is missing, unreadable
or carries another name or version than these scripts expect (an update that left
scripts and rules from different releases) fails closed: `RuleFileError`, a
`ValueError`, names the file and the way back.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RULES_REL = "docs/process/rules"
# the version each rule file must carry for these scripts
VERSIONS = {"review-first-round": 1, "review-judgment": 1, "review-return": 1, "review-refuter": 1,
            # the phase questions (structural rebuild T3); dispatch.py reads phase-repair
            "phase-brainstorm": 1, "phase-plan": 1, "phase-implement": 1, "phase-self-check": 1,
            "phase-repair": 1, "phase-quick": 1}


class RuleFileError(ValueError):
    """A rule file these scripts need is missing or from another release."""


def rule(name: str) -> str:
    """The rule's text without its marker line, whitespace as written."""
    rel = f"{RULES_REL}/{name}.md"
    expected = f"<!-- rule: {name} v{VERSIONS[name]} -->"
    try:
        text = (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuleFileError(f"{rel} is unreadable ({type(exc).__name__}) — restore it with "
                            "`copier update` or `git checkout -- docs/process/rules/`") from None
    first, _, body = text.partition("\n")
    if first.strip() != expected or not body.strip():
        raise RuleFileError(f"{rel} does not match these scripts (expected the marker {expected!r}) — "
                            "rules and scripts come from different releases; finish `copier update`")
    return body.strip()


def flat(name: str) -> str:
    """The rule as one paragraph (a single-line prompt)."""
    return " ".join(rule(name).split())
