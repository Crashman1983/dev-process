"""Local hold reasons and the issue phase history's plan-gate memo."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple

FULL_HEAD = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# The controller uses these same fields when matching a replacement session.
SESSION_FIELDS = ("branch", "started", "phase", "issue", "worktree", "pid", "pid_start",
                  "tmux_window", "evidence", "plan_review", "quick")
OUTCOMES = ("pending", "green", "red", "git-red", "abort", "unknown")
UNRESOLVED = "a prior plan-gate attempt is unresolved"


def session_identity(record: dict) -> dict:
    return {name: record.get(name) for name in SESSION_FIELDS}


def hold_reason(outcome: str, phase: str | None = None, *, retry_available: bool = False) -> dict:
    if outcome == "abort":
        return {"reason": "infra", "actor": "controller" if retry_available else "steward"}
    if outcome == "red" and phase == "plan":
        return {"reason": "form", "actor": "steward"}
    if outcome in ("unknown", "pending", "legacy-red"):
        return {"reason": "unknown", "actor": "steward"}
    if outcome == "green":
        return {"reason": None, "actor": "controller"}
    return {"reason": "judgement", "actor": "steward"}


def _unique_object(pairs: list[tuple]) -> dict:
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"duplicate phase history field {key!r}")
        data[key] = value
    return data


def _valid_action(branch: str, slot: object) -> bool:
    if not isinstance(slot, dict):
        return False
    identity = slot.get("session")
    head, attempt = slot.get("head"), slot.get("attempt")
    return (isinstance(identity, dict) and identity.keys() == set(SESSION_FIELDS)
            and identity["branch"] == branch and identity["phase"] in ("plan", "review")
            and isinstance(head, str) and FULL_HEAD.fullmatch(head) is not None
            and type(attempt) is int and attempt > 0
            and type(slot.get("retry_spent")) is bool
            and slot.get("outcome") in OUTCOMES and isinstance(slot.get("diagnostic"), str))


def read_history(path: Path, *, allow_missing: bool = False) -> dict:
    """Distinguish a legacy history without actions from an unreadable budget."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except FileNotFoundError:
        if allow_missing and not path.is_symlink() and not path.parent.is_symlink():
            return {}
        raise
    if not isinstance(data, dict):
        raise ValueError("invalid phase history")
    branches = data.get("branches", {})
    if not isinstance(branches, dict) or any(not isinstance(entry, dict) for entry in branches.values()):
        raise ValueError("invalid phase history branches")
    actions = data.get("plan_gate_actions", {})
    if not isinstance(actions, dict) or any(not _valid_action(branch, slot) for branch, slot in actions.items()):
        raise ValueError("invalid plan-gate action history")
    return data


def active_history(path: Path, branch: str) -> dict:
    history = read_history(path)
    if branch != history.get("branch") and branch not in history.get("branches", {}):
        raise ValueError("missing phase history for this branch")
    return history


def _slot(history: dict, branch: str) -> dict | None:
    return history.get("plan_gate_actions", {}).get(branch)


def requires_runner_for_repair(path: Path, branch: str, head: str | None) -> bool:
    """Use the saved attempt itself to guard foreground recovery.

    Only a genuinely absent history (or one without this branch's attempt) needs no runner;
    a damaged, unreadable or dangling one raises, and the caller then requires the runner."""
    slot = _slot(read_history(path, allow_missing=True), branch)
    return slot is not None and (slot["outcome"] == "pending" or (
        slot["head"] == head and slot["outcome"] != "green"
    ))


def _legacy_red(rec: dict, head: str | None) -> dict | None:
    if "plan_gates_red" not in rec:
        return None
    saved_head = rec["plan_gates_red"]
    if not isinstance(saved_head, str) or not FULL_HEAD.fullmatch(saved_head):
        raise ValueError("invalid legacy plan-gate memo")
    if head is not None and head != saved_head:
        return None
    diagnostic = rec.get("plan_gates_reason")
    return {"head": saved_head, "outcome": "legacy-red", "retry_spent": None,
            "diagnostic": diagnostic if isinstance(diagnostic, str) else ""}


def _display(slot: dict, phase: str | None, *, retry_available: bool = False) -> dict:
    return {**hold_reason(slot["outcome"], phase, retry_available=retry_available),
            "outcome": slot["outcome"], "last_observed_head": slot["head"],
            "retry_spent": slot["retry_spent"], "diagnostic": slot["diagnostic"]}


def unknown(diagnostic: str) -> dict:
    return _display({"outcome": "unknown", "head": None, "retry_spent": None,
                     "diagnostic": diagnostic}, None)


def project(history: dict, rec: dict, head: str | None = None) -> dict | None:
    """Display historical evidence, or only evidence matching a supplied head and session."""
    slot = _slot(history, rec["branch"])
    same = slot is not None and slot["session"] == session_identity(rec)
    if slot is not None and head is not None and (slot["head"] != head or not same):
        slot = None
    if slot is not None and slot["outcome"] == "pending":
        return {**_display(slot, slot["session"]["phase"]),
                "diagnostic": slot["diagnostic"] or UNRESOLVED}
    legacy = _legacy_red(rec, head)
    if legacy is not None:
        return _display(legacy, rec.get("phase"))
    if slot is not None:
        return _display(slot, slot["session"]["phase"], retry_available=same and not slot["retry_spent"])
    return None


class Attempt(NamedTuple):
    number: int
    retry: bool = False
    retry_spent: bool = False
    require_runner: bool = False


def choose(history: dict, rec: dict, head: str) -> Attempt | dict:
    slot = _slot(history, rec["branch"])
    if slot is not None and slot["outcome"] == "pending":
        return {**_display(slot, rec.get("phase")), "diagnostic": UNRESOLVED}
    legacy = _legacy_red(rec, head)
    if legacy is not None:
        return _display(legacy, rec.get("phase"))
    if slot is None or slot["head"] != head:
        return Attempt(1)
    same = slot["session"] == session_identity(rec)
    spent, outcome = slot["retry_spent"], slot["outcome"]
    if outcome == "unknown" or (outcome in ("red", "git-red") and same):
        return _display(slot, rec.get("phase"))
    if outcome == "abort" and (spent or not same):
        return _display(slot, rec.get("phase"))
    return Attempt(slot["attempt"] + 1, outcome == "abort", spent, require_runner=True)
