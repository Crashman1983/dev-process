"""Single-owner reader for the project's optimization mandate and steering block
(`docs/process/optimization.local.json`).

Separated from the optional `optimize.py` experiment-trial engine so core scripts
(`dispatch.py`, `tower.py`, `plan_drift.py`, `report.py`, `template_update.py`,
`process_kpis.py`) can read steering limits, WIP tracks, and mandate settings
without requiring the optional `optimization` module. Stdlib only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

MANDATE = "docs/process/optimization.local.json"
RIGHTS = ("start", "roll-back", "adopt", "reject")
# stopping is nobody's right to withhold (the safe direction): not in steward_may
MANDATE_DEFAULTS = {"max_pilot_days": 30, "steward_may": ["start", "roll-back"]}

# the mandate's `steering` block (v2.97): key -> (what it must be, its test).
PROCESS_TRACK = "process"  # the fixed track of process work; its limit is process_issues_in_progress


def _count(v: object, low: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= low


def _real(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v != float("inf")


STEERING_KEYS: dict[str, tuple[str, object]] = {
    "wip_per_track": ("a non-negative integer", lambda v: _count(v, 0)),
    "process_issues_in_progress": ("a non-negative integer", lambda v: _count(v, 0)),
    "process_share_max": ("a number from 0 to 1", lambda v: _real(v) and 0 <= v <= 1),
    "process_share_window_weeks": ("a positive integer", lambda v: _count(v, 1)),
    "kit_update_cadence_days": ("a positive integer", lambda v: _count(v, 1)),
    "growth_max_commits": ("a positive integer", lambda v: _count(v, 1)),
    "growth_max_days": ("a positive number", lambda v: _real(v) and v > 0),
}

WIP_KEYS = ("tracks", "wip_per_track", "process_issues_in_progress")


def load_mandate(root: Path) -> tuple[dict | None, str | None]:
    """(mandate with defaults, problem). No file: (None, None) — analysis is
    allowed without a mandate, a pilot is not."""
    f = root / MANDATE
    if not f.is_file():
        return None, None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"{MANDATE}: unreadable ({exc})"
    if not isinstance(data, dict):
        return None, f"{MANDATE}: must be a mapping"
    out = {**MANDATE_DEFAULTS, **data}
    days = out.get("max_pilot_days")
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        return None, f"{MANDATE}: max_pilot_days must be a positive integer"
    may = out.get("steward_may")
    if not isinstance(may, list) or not all(isinstance(x, str) for x in may):
        return None, f"{MANDATE}: steward_may must be a list of strings"
    unknown = sorted(set(may) - set(RIGHTS))
    if unknown:
        return None, f"{MANDATE}: steward_may names unknown right(s) {', '.join(unknown)}"
    return out, None


def holds_wip(settings: dict) -> bool:
    """Does a steering block set a work-in-progress limit — what turns on dispatch's first-start
    check, its network step and the publishing of reports? A block with only a share limit, a
    cadence or growth limits does not."""
    return any(k in settings for k in WIP_KEYS)


def steering(root: Path) -> tuple[dict, list[str]]:
    """(the mandate's steering settings, problems) — the one reader of the block. Only keys that
    are set and valid are in the settings: a missing key is no limit, a wrong one is a problem
    and no limit, never a guess. `tracks` maps a track's name to its description; `process` is
    the fixed name of process work and no entry there."""
    problems: list[str] = []
    mandate, problem = load_mandate(root)
    if problem:
        return {}, [problem]
    raw = (mandate or {}).get("steering")
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, ["steering must be a mapping — no limit applies"]
    out: dict = {}
    if "tracks" in raw:
        tracks = raw["tracks"]
        if not isinstance(tracks, dict):
            problems.append("steering.tracks must map a track's name to its description — no track applies")
        else:
            kept = {}
            for name, text in tracks.items():
                if name == PROCESS_TRACK:
                    problems.append(f"steering.tracks names `{PROCESS_TRACK}`, the fixed track of process "
                                    "work (limit: process_issues_in_progress) — that entry is ignored")
                elif not (isinstance(name, str) and name.strip() and isinstance(text, str)):
                    problems.append(f"steering.tracks: {name!r} must be a name with a text description — ignored")
                else:
                    kept[name] = text
            if kept:
                out["tracks"] = kept
    for key, (what, ok) in STEERING_KEYS.items():
        if key in raw:
            if ok(raw[key]):  # type: ignore[operator]
                out[key] = raw[key]
            else:
                problems.append(f"steering.{key} must be {what} — no limit applies")
    return out, problems
