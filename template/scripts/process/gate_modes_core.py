"""Shared standard-library reader and fold for the gate-change record."""
from __future__ import annotations

import datetime as _dt
import json
import subprocess
from pathlib import Path

CHANGES = "docs/process/gate-changes.local.jsonl"
MODES = ("block", "shadow", "sampled", "off")
WEAK = ("shadow", "sampled", "off")
MANDATE = "docs/process/optimization.local.json"
LOCAL_GATES = "docs/process/gates.local.json"
DEFAULT_RECORD = "template-default"

FORM_GATE = "form-strict"


def _when(value: object) -> _dt.datetime | None:
    """An aware timestamp, or None: a naive or unparseable one is no timestamp."""
    try:
        when = _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else None


def base_ref(root: Path) -> str | None:
    """The integration branch a weakening must already be on — a remote's
    default branch, never a local one: at pre-push time a local `main` may be
    the very commit being pushed. None: no weakening is honoured."""
    for ref in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master"):
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", ref],
                           capture_output=True, text=True)
        if r.returncode == 0:
            return ref
    r = subprocess.run(["git", "-C", str(root), "for-each-ref", "--format=%(refname)", "refs/remotes/*/HEAD"],
                       capture_output=True, text=True)
    heads = sorted(r.stdout.split()) if r.returncode == 0 else []
    return heads[0] if heads else None


def read_changes(root: Path, ref: str | None = None) -> tuple[list[dict], list[str]]:
    """(records in file order, problems) from the working tree, or as committed
    at `ref`. A line that is not a JSON object is a problem."""
    rows: list[dict] = []
    problems: list[str] = []
    if ref is None:
        try:
            text = (root / CHANGES).read_text(encoding="utf-8")
        except FileNotFoundError:
            return rows, problems
        except (OSError, ValueError) as exc:  # unreadable is not empty: say so
            return rows, [f"{CHANGES}: unreadable ({exc}) — ignored"]
    else:
        r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{CHANGES}"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return rows, problems
        text = r.stdout
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            problems.append(f"{CHANGES}:{n}: not JSON — ignored")
            continue
        if not isinstance(row, dict) or not isinstance(row.get("gate"), str):
            problems.append(f"{CHANGES}:{n}: needs a 'gate' — ignored")
            continue
        row["_line"] = n
        rows.append(row)
    return rows, problems


def _mandate_guardrails(root: Path, ref: str | None = None) -> dict:
    """The mandate's `guardrails` mapping, from the working tree or as committed at `ref`."""
    try:
        if ref is None:
            text = (root / MANDATE).read_text(encoding="utf-8")
        else:
            r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{MANDATE}"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            text = r.stdout if r.returncode == 0 else ""
        data = json.loads(text) if text else {}
    except (OSError, ValueError):
        return {}
    g = data.get("guardrails") if isinstance(data, dict) else None
    return g if isinstance(g, dict) else {}


def protected_gates(root: Path, ref: str | None = None) -> set[str]:
    """`guardrails.protected` — gates no record may weaken. The union of the
    working tree's mandate and the integration branch's: a branch cannot
    un-protect a gate by editing its own copy."""
    names: set[str] = set()
    for where in (None, ref) if ref else (None,):
        listed = _mandate_guardrails(root, where).get("protected")
        if isinstance(listed, list):
            names |= {n for n in listed if isinstance(n, str)}
    return names



def effective_records(root: Path, core: set[str], *, ref: str | None,
                      protected: set[str], defaults: set[str]) -> tuple[dict[str, dict], list[str]]:
    """{gate: {"mode", "rate", "since", "record", "guardrails", "locked"}} for every gate a
    record names, and the problems. Gates without records are `block`.

    A weakening counts only once it is on the integration branch: a branch
    cannot record its own "owner" line and push past a gate with it. A
    restore counts at once, from the working tree — stricter never waits."""
    tree_rows, problems = read_changes(root)
    tree, more = fold(tree_rows, core, protected, defaults)
    problems += more
    base_rows, base_problems = read_changes(root, ref) if ref else ([], [])
    base_state, more = fold(base_rows, core, protected, defaults)
    problems += [f"{ref}: {p}" for p in base_problems + more if p not in problems]
    state = {}
    for gate in sorted(set(base_state) | set(tree)):
        b, t = base_state.get(gate), tree.get(gate)
        if t is not None and t["mode"] == "block":
            state[gate] = t  # restored here: blocks now, whatever the base says
        elif b is not None:
            state[gate] = b
        elif t is not None:
            state[gate] = {**t, "mode": "block", "rate": None}
            problems.append(f"{gate}: weakened on this branch only — takes effect once "
                            f"{CHANGES} is merged to {ref or 'an integration branch'}")
    return state, problems


def _default_row(gate: str) -> dict:
    return {"gate": gate, "action": "weaken", "to": "shadow", "observe": True,
            "decision": "owner — template default: a new gate starts observing",
            "ts": "1970-01-01T00:00:00+00:00", "id": DEFAULT_RECORD, "_line": 0}


def hold_date(value: object) -> _dt.date | None:
    if not isinstance(value, str):
        return None
    try:
        day = _dt.date.fromisoformat(value)
    except ValueError:
        return None
    return day if day.isoformat() == value else None


def fold(rows: list[dict], core: set[str], protected: set[str],
         defaults: set[str] = frozenset()) -> tuple[dict[str, dict], list[str]]:
    """Replay the records in order; a record that breaks a rule is named and skipped.
    `defaults` (`observe_defaults`) start before the first record as `shadow --observe`."""
    problems: list[str] = []
    state: dict[str, dict] = {}
    rows = [_default_row(g) for g in sorted(defaults - core - protected)] + list(rows)
    for row in rows:
        gate, action, where = row["gate"], row.get("action"), f"{CHANGES}:{row['_line']}"
        st = state.setdefault(gate, {"mode": "block", "rate": None, "since": None, "record": None,
                                     "guardrails": [], "locked": False, "armed": False})
        if action == "weaken":
            to, rate = row.get("to"), row.get("rate")
            decision = str(row.get("decision") or "")
            marks = row.get("guardrails", [])
            hold = row.get("hold_until")
            why = ("a core gate cannot be weakened" if gate in core else
                   "a protected gate (mandate) cannot be weakened" if gate in protected else
                   "locked since its last restore — unlock with a triage first" if st["locked"] else
                   f"'to' must be one of {', '.join(WEAK)}" if to not in WEAK else
                   "form-strict only weakens to shadow" if gate == FORM_GATE and to != "shadow" else
                   "'hold_until' needs YYYY-MM-DD on a form-strict shadow record"
                   if "hold_until" in row and (gate != FORM_GATE or hold_date(hold) is None) else
                   "a sampled gate needs a rate in (0, 1]" if to == "sampled" and not (
                       isinstance(rate, (int, float)) and not isinstance(rate, bool) and 0 < rate <= 1) else
                   "weakening needs an owner decision ('decision': 'owner …')"
                   if not decision.strip().lower().startswith("owner") else
                   "a weakening needs a timezone-aware 'ts'" if _when(row.get("ts")) is None else
                   "'guardrails' must be a list of names" if not (
                       isinstance(marks, list) and all(isinstance(m, str) for m in marks)) else None)
            if why:
                problems.append(f"{where}: {gate}: {why} — the gate stays {st['mode']}")
                continue
            wants = to == "shadow" and row.get("observe") is True
            # observing is for a gate that never blocked: no earlier record but the
            # template default, never restored — else the sentinel must keep its rollback
            fresh = st["record"] in (None, DEFAULT_RECORD) and not st.get("armed")
            if wants and not fresh:
                problems.append(f"{where}: {gate}: --observe is for a gate that never blocked — "
                                f"it counts as plain shadow, the sentinel may restore it")
            st.update(mode=to, rate=rate if to == "sampled" else None, since=row.get("ts"),
                      record=row.get("id"), guardrails=list(marks), observe=wants and fresh)
            if hold is not None:
                st["hold_until"] = hold
            else:
                st.pop("hold_until", None)
        elif action == "restore":
            st.update(mode="block", rate=None, since=row.get("ts"), record=row.get("id"),
                      guardrails=[], locked=bool(row.get("lock")), observe=False, armed=True)
            st.pop("hold_until", None)
        elif action == "unlock":
            if not str(row.get("triage") or "").strip():
                problems.append(f"{where}: {gate}: an unlock needs a triage — the gate stays locked")
                continue
            st["locked"] = False
        else:
            problems.append(f"{where}: {gate}: unknown action {action!r} — ignored")
    return state, problems



def local_names(root: Path, ref: str | None = None) -> set[str] | None:
    """The gate names `gates.local.json` defines, in the working tree or at
    `ref`; an absent file defines none, an unreadable one is None."""
    if ref is None:
        path = root / LOCAL_GATES
        if not path.is_file():
            return set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None
    else:
        r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{LOCAL_GATES}"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            exists = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{ref}^{{commit}}"],
                                    capture_output=True)
            return set() if exists.returncode == 0 else None
        try:
            data = json.loads(r.stdout)
        except ValueError:
            return None
    return set(data) if isinstance(data, dict) else None


def form_label(mode: str) -> str:
    return "shadow" if mode == "shadow" else "armed"


def form_mode(root: Path) -> tuple[str, list[str]]:
    """Resolve the reserved gate for readers outside the runner's config check."""
    ref = base_ref(root)
    here = local_names(root)
    there = local_names(root, ref) if ref else set()
    unreadable = [label for label, names in ((LOCAL_GATES, here), (f"{ref}:{LOCAL_GATES}", there))
                  if names is None]
    defaults = {FORM_GATE} if FORM_GATE not in (here or set()) | (there or set()) else set()
    state, problems = effective_records(root, set(), ref=ref, protected=protected_gates(root, ref),
                                        defaults=defaults)
    problems.extend(f"{label}: unreadable — {FORM_GATE} uses its template default and gate-change records"
                    for label in unreadable)
    return form_label(state.get(FORM_GATE, {}).get("mode", "block")), problems

