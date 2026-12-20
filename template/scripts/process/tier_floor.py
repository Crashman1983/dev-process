#!/usr/bin/env python3
"""The tier floor (#275), opt-in: a declared tier is no lower than the paths it carries.

Armed with `review_evidence.tier_floor: true` in the policy at a trusted ref (the
reviewed base, the integration target, the destination's old commit — never the
branch's own diff), the review gate (`check_review.check`, one call) judges every plan
the push carries at the pushed tip against the floor its pushed paths reach:

  - `gate code`: every path `check_review.is_gate_path` accepts → 3, except, inside a
    computed template update, a path whose tree entry at the pushed tip (mode and blob)
    equals the new release's (`template_verify.verify(released=True)`);
  - `floor rules`: `docs/process/risk-paths.local.json` itself → 3;
  - the project's rules in that file, read at the same trusted refs:
    `{"rules": [{"paths": ["db/migrations/**"], "tier": 3, "why": "migrations"}]}`.

A plan below the floor is a presence finding (hard on the merge push, a note
elsewhere); `tier-below-floor: <reason>` lifts it to a note. A push that reaches a
floor of 2 or more and carries no plan is refused. Unarmed, nothing is read beyond
the flag and nothing is said. Armed, every input that cannot be read refuses.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

FLAG = "tier_floor"
RISK_PATHS = "docs/process/risk-paths.local.json"
GATE_RULE, FLOOR_RULE = "gate code", "floor rules"
ESCAPE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?[*_]*tier-below-floor[*_]*[ \t]*:[ \t]*(?P<reason>.*?)[ \t]*$",
                    re.MULTILINE | re.IGNORECASE)
_PLACEHOLDERS = {"", "<reason>", "tbd", "todo", "-"}
_LISTED = 12  # raising paths named per finding; the rest are counted


class Rule(NamedTuple):
    paths: tuple[str, ...]
    tier: int
    why: str


def escape_reason(text: str) -> tuple[bool, str] | None:
    """(lifts, reason) of the plan's first `tier-below-floor:` line as it renders (no fenced
    block, no HTML comment); None:
    no such line. A placeholder (`<reason>`, `tbd`, `todo`, `-`, empty) lifts nothing."""
    from check_review import readable  # noqa: PLC0415 — fences and HTML comments removed
    m = ESCAPE.search(readable(text or ""))
    if m is None:
        return None
    reason = m.group("reason").strip().strip("`*_").strip()
    return reason.lower() not in _PLACEHOLDERS and not re.fullmatch(r"<[^>]*>", reason), reason


# --- the trusted inputs ------------------------------------------------------------------

def trusted_refs(root: Path, base: str | None, extra: tuple[str, ...] = ()) -> list[str]:
    """The refs the floor reads its flag and rules at: the reviewed base, the commits the
    destination's old SHAs start the range at, and the integration target(s)."""
    from attest_evidence import _resolvable, integration_targets  # noqa: PLC0415
    targets, _ambiguous = integration_targets(root)
    picked = [r for r in (base, *extra) if r and _resolvable(root, r)]
    return list(dict.fromkeys([*picked, *targets]))


def arming(root: Path, refs: list[str]) -> tuple[bool, str]:
    """(armed, read problem). Each policy layer is read on its own (`_raw_layer`), so one
    failed read drops no other layer: armed if any readable ref arms it; a read problem
    counts only then. A layer that is no JSON object arms nothing."""
    from attest_evidence import LOCAL_POLICY, POLICY, POLICY_KEY, _raw_layer  # noqa: PLC0415
    from dispatch import _merged  # noqa: PLC0415 — late: dispatch is large
    armed, problems = False, []
    for ref in refs:
        data: dict = {}
        for rel in (POLICY, LOCAL_POLICY):
            layer, problem, _note = _raw_layer(root, ref, rel)
            if problem:
                problems.append(problem)
            elif layer is not None:
                data = _merged(data, layer)
        rules = data.get(POLICY_KEY)
        armed = armed or (isinstance(rules, dict) and rules.get(FLAG) is True)
    return armed, (problems[0] if armed and problems else "")


def armed_here(root: Path) -> bool:
    """Is the floor armed for this checkout (its fork point and integration target)? Never
    raises: what cannot be read arms nothing here (the `shadow` count only)."""
    try:
        from check_review import merge_base  # noqa: PLC0415
        try:
            base = merge_base(root)
        except Exception:  # noqa: BLE001 — an ambiguous fork: the targets alone
            base = None
        return arming(root, trusted_refs(root, base))[0]
    except Exception:  # noqa: BLE001
        return False


def _worktree_arms(root: Path) -> bool:
    """Does the checkout's own policy (both files, on disk) arm the floor?"""
    from attest_evidence import LOCAL_POLICY, POLICY, POLICY_KEY  # noqa: PLC0415
    from dispatch import _merged  # noqa: PLC0415
    data: dict = {}
    for rel in (POLICY, LOCAL_POLICY):
        try:
            layer = json.loads((root / rel).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            continue  # no JSON: it arms nothing, as the review gate reads it
        if isinstance(layer, dict):
            data = _merged(data, layer)
    rules = data.get(POLICY_KEY)
    return isinstance(rules, dict) and rules.get(FLAG) is True


def skips_stamps(root: Path, shas: str) -> bool:
    """Does this push bypass the reusable green stamps (#275, code review round 2)? Yes
    while the floor is armed at any readable layer (the checkout, the trusted refs, the
    destination commit) and the destination's old SHA is known: a green of one head says
    nothing about another range or other trusted rules. No otherwise — the base's stamps.
    What cannot be read here arms nothing, as in the review gate."""
    known = shas.split()
    if not known:
        return False
    # each layer on its own, and an unexpected failure (e.g. a RecursionError in a parser)
    # skips the stamps: the stricter side, which costs a rerun, never a verdict (code review r3)
    try:
        if _worktree_arms(root):
            return True
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return True
    try:
        from check_review import merge_base  # noqa: PLC0415
        try:
            base = merge_base(root)
        except Exception:  # noqa: BLE001 — an ambiguous fork: the other refs
            base = None
        return arming(root, trusted_refs(root, base, tuple(s for s in known if s.strip("0"))))[0]
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return True


def project_rules(root: Path, refs: list[str]) -> tuple[list[Rule], str]:
    """The rules of `risk-paths.local.json` at every trusted ref, together (the stricter
    reading); a problem names what cannot be read or is malformed."""
    from attest_evidence import _raw_layer  # noqa: PLC0415
    rules: list[Rule] = []
    for ref in refs:
        layer, problem, note = _raw_layer(root, ref, RISK_PATHS)
        if problem or note:
            return [], f"tier floor: {problem or note.split(' — ')[0]} — the armed floor cannot read its rules"
        if layer is None:
            continue
        rows = layer.get("rules")
        bad = f"tier floor: {RISK_PATHS} at {ref[:12]} must be {{\"rules\": [{{\"paths\": [<glob>, …], " \
              f"\"tier\": 0-3, \"why\": <text>}}, …]}}"
        if not isinstance(rows, list):
            return [], bad
        for row in rows:
            if not (isinstance(row, dict) and isinstance(row.get("paths"), list) and row["paths"]
                    and all(isinstance(p, str) and p for p in row["paths"])
                    and type(row.get("tier")) is int and 0 <= row["tier"] <= 3
                    and isinstance(row.get("why"), str) and row["why"].strip()):
                return [], bad
            rules.append(Rule(tuple(row["paths"]), row["tier"], row["why"].strip()))
    return rules, ""


# --- the checked range and the floor -----------------------------------------------------

def checked_range(root: Path, shas: list[str]) -> tuple[set[str] | None, str, list[str]]:
    """(paths, problem, the range starts) of this push. With the destination's old SHAs
    the union of `push_base(HEAD, sha)...HEAD` (a new ref: `paths_in_flight`'s range);
    else `paths_in_flight`. Both sides of a rename are listed."""
    from check_review import paths_in_flight, push_base  # noqa: PLC0415
    if not shas:
        paths = paths_in_flight(root, no_renames=True)
        return paths, "" if paths is not None else "tier floor: the pushed range cannot be listed", []
    union: set[str] = set()
    starts: list[str] = []
    for sha in shas:
        if not sha.strip("0"):
            names = paths_in_flight(root, no_renames=True)  # the push creates the ref
        else:
            start = push_base(root, "HEAD", sha)
            if start is None:
                return None, (f"tier floor: the destination's old SHA {sha[:12]} does not bound the "
                              f"pushed range — fetch the remote, then push again"), starts
            starts.append(start)
            names = paths_in_flight(root, base=start, no_renames=True)
        if names is None:
            return None, "tier floor: the pushed range cannot be listed", starts
        union |= names
    return union, "", starts


def _tip_entries(root: Path, paths: list[str]) -> dict[str, tuple[str, str]] | None:
    """{path: (mode, object id)} at HEAD for those of `paths` it has; None: git failed."""
    from check_review import _git_bytes  # noqa: PLC0415
    if not paths:
        return {}
    out = _git_bytes(root, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", "HEAD", "--", *paths)
    if out is None:
        return None
    entries: dict[str, tuple[str, str]] = {}
    for record in out.decode(errors="surrogateescape").split("\0"):
        meta, _, path = record.partition("\t")
        parts = meta.split()
        if path and len(parts) == 3:
            entries[path] = (parts[0], parts[2])
    return entries


def released_exempt(root: Path, gate_paths: list[str]) -> Callable[[str], bool]:
    """path → is it released code at the pushed tip? Only inside a computed template update
    without errors, and only where HEAD's entry equals the new release's (mode and blob).
    A failed or missing verification exempts nothing."""
    none: Callable[[str], bool] = lambda _p: False  # noqa: E731
    if not gate_paths:
        return none
    try:
        from check_review import _update_carrier, integration_ref, verify  # noqa: PLC0415
        ref = integration_ref(root)
        if ref is None:
            return none
        update = verify(root, ref, _update_carrier(root, ref), released=True)
    except Exception:  # noqa: BLE001 — no verification, no exemption
        return none
    if not update.get("update") or update.get("errors") or not isinstance(update.get("released"), dict):
        return none
    released = {p: tuple(e) for p, e in update["released"].items()}
    at_tip = _tip_entries(root, [p for p in gate_paths if p in released]) or {}
    return lambda p: p in released and at_tip.get(p) == released[p]


def path_floor(path: str, rules: list[Rule], *, gate: bool) -> tuple[int, str] | None:
    """(tier, why) of the highest rule `path` meets; `gate`: the gate-code rule applies."""
    best: tuple[int, str] | None = (3, GATE_RULE) if gate else None
    if path == RISK_PATHS:
        best = (3, FLOOR_RULE)
    for rule in rules:
        if any(fnmatch.fnmatchcase(path, glob) for glob in rule.paths) and (best is None or rule.tier > best[0]):
            best = (rule.tier, rule.why)
    return best if best and best[0] > 0 else None


def _listed(raising: list[tuple[str, str]]) -> str:
    shown = "; ".join(f"{p} ({why})" for p, why in raising[:_LISTED])
    return shown + (f"; and {len(raising) - _LISTED} more" if len(raising) > _LISTED else "")


# --- the arm -------------------------------------------------------------------------------

def findings(root: Path, scope_base: str | None, *, base_error: object = None,
             phase: Callable[[], None] | None = None,
             env: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(presence findings, notes) of the armed floor; ([], []) unarmed."""
    from check_review import (PUSH_REMOTE_SHAS_ENV, _git_bytes, _judged_plan_path,  # noqa: PLC0415
                              is_gate_path, plan_tier, record_kind)
    env = dict(os.environ) if env is None else env
    shas = env.get(PUSH_REMOTE_SHAS_ENV, "").split()
    try:  # the destination's old commits are trusted refs before anything else is decided
        refs = trusted_refs(root, scope_base, tuple(sha for sha in shas if sha.strip("0")))
        armed, problem = arming(root, refs)
    except Exception:  # noqa: BLE001 — nothing readable arms it: the base's decision
        return [], []
    if not armed:
        return [], []
    if phase is not None:
        phase()
    if problem:
        return [f"tier_floor: {problem} — the armed tier floor cannot read its policy"], []
    if base_error is not None:
        return ["tier floor: the pushed range cannot be listed (no single fork point) — refused "
                "while the floor is armed"], []
    paths, problem, starts = checked_range(root, shas)
    if problem or paths is None:
        return [problem or "tier floor: the pushed range cannot be listed"], []
    if starts:  # the commits the range starts at are trusted refs too: armed more, never less
        refs = trusted_refs(root, scope_base, tuple(dict.fromkeys(
            [*(sha for sha in shas if sha.strip("0")), *starts])))
        _armed, problem = arming(root, refs)
        if problem:
            return [f"tier_floor: {problem} — the armed tier floor cannot read its policy"], []
    rules, problem = project_rules(root, refs)
    if problem:
        return [problem], []

    hard: list[str] = []
    notes: list[str] = []
    # the plans this push carries, read at the pushed tip: deleted ones and rename
    # sources are not at HEAD; a nested archive path and a design file are no plan here
    candidates = sorted(p for p in paths if _judged_plan_path(p))
    present = _tip_entries(root, candidates)
    if present is None:
        return ["tier floor: git cannot list the plans this push carries at the pushed tip"], []
    plans: list[tuple[str, str]] = []
    for rel in candidates:
        if rel not in present:
            continue
        mode, oid = present[rel]
        blob = _git_bytes(root, "cat-file", "blob", oid) if mode in ("100644", "100755") else None
        if blob is None:
            hard.append(f"tier floor: {rel} cannot be read at the pushed tip — its tier cannot be judged")
            continue
        plans.append((rel, blob.decode("utf-8", errors="replace")))

    gate_paths = sorted(p for p in paths if is_gate_path(p))
    exempt = released_exempt(root, gate_paths)
    matched = {p: f for p in sorted(paths)
               if (f := path_floor(p, rules, gate=is_gate_path(p) and not exempt(p))) is not None}
    floor = max((t for t, _why in matched.values()), default=0)

    for rel, text in plans:  # the plan's own floor, from the paths its prose names
        if record_kind(rel) == "plan":
            notes += _named_floor(rel, text, rules, is_gate_path)
    if floor and not plans and not hard and floor >= 2:
        hard.append(f"tier floor {floor} from the paths this push carries — "
                    f"{_listed([(p, why) for p, (_t, why) in matched.items()])} — and the push carries no "
                    f"plan: add a plan at tier {floor} (or one with 'tier-below-floor: <reason>')")
    for rel, text in plans:
        tier = plan_tier(text) or 0
        if tier >= floor:
            continue
        raising = [(p, why) for p, (t, why) in matched.items() if t > tier]
        finding = f"{rel}: tier {tier} is below the floor {floor} — {_listed(raising)}"
        escape = escape_reason(text)
        if escape is not None and escape[0]:
            notes.append(f"{finding} — lifted by 'tier-below-floor: {escape[1]}'")
        else:
            hard.append(finding + "; raise the tier or write 'tier-below-floor: <reason>'"
                        + (" (a placeholder reason lifts nothing)" if escape is not None else ""))
    return hard, notes


def _named_floor(rel: str, text: str, rules: list[Rule], is_gate_path) -> list[str]:
    """`<plan>: tier floor N from the paths it names — …` (advisory; the diff decides)."""
    from attest_evidence import path_mentions  # noqa: PLC0415
    from check_review import _unfenced  # noqa: PLC0415
    named: dict[str, tuple[int, str]] = {}
    for _lineno, token, suffixes in path_mentions(_unfenced(text)):
        found = [f for s in suffixes if (f := path_floor(s, rules, gate=is_gate_path(s))) is not None]
        if found and token not in named:
            named[token] = max(found, key=lambda f: f[0])
    if not named:
        return []
    top = max(t for t, _why in named.values())
    return [f"{rel}: tier floor {top} from the paths it names — "
            f"{_listed([(p, why) for p, (_t, why) in named.items()])}"]


def escape_lines(plans: list[tuple[str, str]]) -> list[dict]:
    """Every plan with a lifting `tier-below-floor:` line, for the `shadow` count."""
    out = []
    for rel, text in plans:
        escape = escape_reason(text)
        if escape is not None and escape[0]:
            out.append({"plan": rel, "reason": escape[1]})
    return out
