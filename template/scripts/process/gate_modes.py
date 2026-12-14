#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6,<7"]
# ///
"""Gate modes — the check graph's lifecycle, one record at a time.

A gate runs in one of four modes: `block` (the default: a failure stops the
push), `shadow` (runs and records, never blocks), `sampled` (runs on a share
of commits, never blocks) and `off`. The mode comes from one place only: the
append-only record `docs/process/gate-changes.local.jsonl`, read by `fold`.
Nothing else — not `gates.local.json`, not an environment variable — weakens
a gate. The one exception lives in `fold` too: a template gate on the
runner's `OBSERVE_FIRST` list starts as if its first record were
`shadow --observe` (a new gate earns blocking; `restore` arms it), unless the
project defines a gate of that name itself, here or on the integration
branch, or the mandate protects it.

  gate_modes.py status
  gate_modes.py weaken GATE --to shadow|sampled|off [--rate R] --decision "owner …"
                           [--guardrail NAME ...]
  gate_modes.py restore GATE --reason TEXT [--lock]
  gate_modes.py unlock GATE --triage TEXT
  gate_modes.py sentinel [--dry-run]
  gate_modes.py check

Rules (docs/process/optimization.md, "The process as a check graph"):

- Weakening needs an owner decision line (`--decision "owner …"`), every
  time, in this release. The line is text a session can write; what backs it
  is review: the record lives under `docs/process/`, which the review gate
  covers like any process configuration (never `.process-work/`, which it
  treats as bookkeeping). Core gates and the mandate's protected gates
  cannot be weakened at all.
- `--observe` (with `--to shadow`) is for a new gate that never blocked: the
  sentinel restores it neither on a failure nor on a breached guardrail — it
  has nothing to roll back to, and arming an unproven gate would block work —
  so its false alarms can be counted first. A weakened gate that used to block
  is never `--observe`.
- `restore` returns a gate to `block`; with `--lock` the gate cannot be
  weakened again until `unlock` records a triage.
- `sentinel` is deterministic and only ever restores: a `sampled` or `shadow`
  gate that failed on a clean commit goes back to `block` at once (pending
  triage), and a breached guardrail rolls back every still-active weakening
  that touches it, newest first, each locked. Newest first is containment,
  not a claim about the cause.

A record that does not parse, or a weakening that breaks a rule, is ignored
and named: the gate stays `block`. Never a gate itself; it never fails a
push by its own reading.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate_modes_core import (  # noqa: E402
    CHANGES, FORM_GATE, LOCAL_GATES, MANDATE, WEAK, _mandate_guardrails, _when, base_ref,
    effective_records, fold, form_label, hold_date, local_names, protected_gates, read_changes,
)

EVENTS = "process-gate-events.jsonl"

def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")




def guardrails(root: Path) -> tuple[list[dict], list[str]]:
    """The mandate's `guardrails.limits`: [{"name", "metric", "max", "window_days"}]."""
    limits = _mandate_guardrails(root).get("limits")
    if limits is None:
        return [], []
    out, problems = [], []
    for i, g in enumerate(limits if isinstance(limits, list) else [limits]):
        if (isinstance(g, dict) and isinstance(g.get("name"), str) and g.get("metric") in METRICS
                and isinstance(g.get("max"), int) and not isinstance(g.get("max"), bool)
                and isinstance(g.get("window_days", 30), int) and not isinstance(g.get("window_days"), bool)):
            out.append({"window_days": 30, **g})
        else:
            problems.append(f"{MANDATE}: guardrails.limits[{i}] needs name, metric "
                            f"({', '.join(METRICS)}), max and window_days — ignored")
    return out, problems


def effective(root: Path, core: set[str] = frozenset(), *,
              base: str | None = None, protected: set[str] | None = None) -> tuple[dict[str, dict], list[str]]:
    ref = base_ref(root) if base is None else base
    return effective_records(root, core, ref=ref,
                             protected=protected_gates(root, ref) if protected is None else protected,
                             defaults=observe_defaults(root, ref))

def sampled_in(gate: str, head: str | None, rate: float) -> bool:
    """Whether a `sampled` gate runs on this commit: a stable share by commit, so
    every host and every retry agrees. Without a commit it runs."""
    if not head:
        return True
    digest = hashlib.sha256(f"{gate}\0{head}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2 ** 64 < rate


# --- metrics a guardrail can watch ---------------------------------------------

def _regressions(root: Path, window_days: int) -> int | None:
    """Commits on the integration branch within the window that repair a
    regression (`Regression-of:` trailer, process_git owns the grammar).
    None when the branch cannot be read — unknown, never "no breach"."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from process_git import regression_refs  # noqa: PLC0415

    ref = base_ref(root)
    if ref is None:
        return None
    r = subprocess.run(["git", "-C", str(root), "log", ref,
                        f"--since={window_days}.days", "-z", "--format=%B"], capture_output=True)
    if r.returncode != 0:
        return None
    return sum(1 for body in r.stdout.decode("utf-8", "surrogateescape").split("\0")
               if regression_refs(body))


METRICS = {"regressions": _regressions}


def _common_dir(root: Path) -> Path | None:
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"],
                       capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    p = Path(r.stdout.strip())
    return p if p.is_absolute() else root / p


def _weak_failures(root: Path, gate: str, since: str | None) -> list[str]:
    """Commits a shadow or sampled run of `gate` failed on, on a clean tree, since `since`."""
    common = _common_dir(root)
    if common is None:
        return []
    start = _when(since)
    heads = []
    # Read current first so a rotation between reads preserves a copy of it.
    for name in (EVENTS, EVENTS + ".1"):
        try:
            lines = (common / name).read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            continue
        generation_heads = []
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            when = _when(ev.get("ts")) if isinstance(ev, dict) else None
            if when is None:
                continue
            if (ev.get("gate") == gate and ev.get("mode") in ("shadow", "sampled")
                    and ev.get("outcome") in ("fail", "timeout") and ev.get("dirty") is False
                    and (start is None or when >= start)):
                generation_heads.append(str(ev.get("head")))
        heads[:0] = generation_heads  # oldest generation first in the result
    return heads


# --- writing --------------------------------------------------------------------

def _id_number(record: object) -> int:
    text = str(record or "")
    return int(text[3:]) if text.startswith("GC-") and text[3:].isdigit() else -1


def _next_id(rows: list[dict]) -> str:
    nums = [int(r["id"][3:]) for r in rows
            if isinstance(r.get("id"), str) and r["id"].startswith("GC-") and r["id"][3:].isdigit()]
    return f"GC-{max(nums, default=0) + 1:04d}"


def append(root: Path, row: dict) -> dict:
    rows, _problems = read_changes(root)
    row = {"id": _next_id(rows), "ts": _now(), **row}
    path = root / CHANGES
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row




def _observe_first() -> tuple[str, ...]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_runner  # noqa: PLC0415 — the one owner of the template's gates

    return tuple(getattr(gate_runner, "OBSERVE_FIRST", ()))


def observe_defaults(root: Path, ref: str | None) -> set[str]:
    """The template gates that start as `shadow --observe`: on `OBSERVE_FIRST`,
    and defined by no `gates.local.json` — not here, not on the integration
    branch (the union: a branch never drops a local gate into observing). A file
    that cannot be read defines everything: no default, the gate blocks."""
    names = set(_observe_first())
    if not names:
        return set()
    here = local_names(root)
    there = local_names(root, ref) if ref else set()
    if here is None or there is None:
        return set()
    return names - here - there


def handover_problems(root: Path, *, base: str | None = None,
                      protected: set[str] | None = None) -> list[str]:
    """A local gate of an `OBSERVE_FIRST` name that the integration branch has
    and this checkout dropped, with no record for the name: the template's gate
    would start observing where the project's one blocked. A record decides it."""
    ref = base_ref(root) if base is None else base
    names = set(_observe_first())
    if not ref or not names:
        return []
    # where this branch forked: a local gate main added later is not this branch's to drop
    fork = subprocess.run(["git", "-C", str(root), "merge-base", "HEAD", ref],
                          capture_output=True, text=True).stdout.strip()
    if not fork:
        return []
    there, here = local_names(root, fork), local_names(root)
    if not there or here is None:
        return []
    rows, _problems = read_changes(root)
    # a record that decides the handover is one `fold` honours — not any line naming the gate
    prot = protected_gates(root, ref) if protected is None else protected
    state, _more = fold(rows, _core(root), prot)
    recorded = {gate for gate, st in state.items() if st.get("record")}
    return [f"{name}: {LOCAL_GATES} drops the project's own `{name}` gate, so the template's "
            f"starts observing instead of blocking — record the handover: "
            f"`gate_modes.py restore {name} --reason …` keeps it blocking; an owner "
            f"`weaken {name} --to shadow --observe` lets it observe once that record is on "
            f"the integration branch (until then it blocks)"
            for name in sorted(names & there - here - recorded)]


def _template_gates() -> set[str]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_runner  # noqa: PLC0415

    return set(gate_runner.GATES)


def _core(root: Path) -> set[str]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_runner  # noqa: PLC0415 — the one owner of which gates are core

    return {name for name, (key, _cmd) in gate_runner.GATES.items() if key is None}


def sentinel(root: Path, *, dry_run: bool = False) -> list[dict]:
    """Restore what the evidence says must block again. Returns the restores
    (written unless `dry_run`)."""
    state, _problems = effective(root, _core(root))
    restores: list[dict] = []
    today = _dt.datetime.now(_dt.timezone.utc).date()
    weak = {g: st for g, st in state.items()
            if st["mode"] in WEAK and (hold_date(st.get("hold_until")) or today) <= today}
    for gate, st in sorted(weak.items()):
        if st["mode"] in ("shadow", "sampled") and not st.get("observe"):
            try:
                heads = _weak_failures(root, gate, st["since"])
                if not heads:
                    continue
                reason = f"a {st['mode']} run failed on {heads[-1][:12]}"
            except Exception as exc:  # noqa: BLE001 — the sentinel restores when it cannot see
                reason = f"gate events unreadable: {exc}"
            restores.append({"gate": gate, "action": "restore", "lock": True, "by": "sentinel",
                             "of": st["record"],
                             "reason": f"{reason} — blocking again until triaged"})
    limits, _gproblems = guardrails(root)
    known = {g["name"] for g in limits}
    for g in limits:
        value = METRICS[g["metric"]](root, g["window_days"])
        if value is None:
            print(f"gate-modes: guardrail {g['name']}: {g['metric']} unknown (no integration branch "
                  f"readable) — nothing restored on it", file=sys.stderr)
            continue
        if value <= g["max"]:
            continue
        # newest first by record number: containment, not attribution. A weakening that
        # names no known guardrail touches them all — a typo must not opt out
        # an observed gate never blocked: there is nothing to roll back to
        touched = sorted(((_id_number(st["record"]), gate) for gate, st in weak.items()
                          if not st.get("observe")
                          and (not set(st["guardrails"]) & known or g["name"] in st["guardrails"])),
                         reverse=True)
        for _record, gate in touched:
            if any(r["gate"] == gate for r in restores):
                continue
            restores.append({"gate": gate, "action": "restore", "lock": True, "by": "sentinel",
                             "of": weak[gate]["record"],
                             "reason": f"guardrail {g['name']}: {g['metric']} {value} > {g['max']} "
                                       f"in {g['window_days']} d"})
    if not dry_run:
        restores = [append(root, r) for r in restores]
    return restores


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="gate modes: the check graph's lifecycle")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").add_argument("gate", nargs="?")
    w = sub.add_parser("weaken")
    w.add_argument("gate")
    w.add_argument("--to", choices=WEAK, required=True)
    w.add_argument("--rate", type=float)
    w.add_argument("--decision", required=True)
    w.add_argument("--guardrail", action="append", default=[])
    w.add_argument("--hold-until", metavar="YYYY-MM-DD")
    w.add_argument("--observe", action="store_true",
                   help="a new gate that never blocked: the sentinel lets its failures stand")
    r = sub.add_parser("restore")
    r.add_argument("gate")
    r.add_argument("--reason", required=True)
    r.add_argument("--lock", action="store_true")
    u = sub.add_parser("unlock")
    u.add_argument("gate")
    u.add_argument("--triage", required=True)
    s = sub.add_parser("sentinel")
    s.add_argument("--dry-run", action="store_true")
    sub.add_parser("check")
    args = p.parse_args(argv)
    root = Path.cwd()

    if args.cmd == "weaken":
        ts = _now()
        hold = args.hold_until
        if args.gate == FORM_GATE and args.to == "shadow" and hold is None:
            hold = (_dt.datetime.fromisoformat(ts).date() + _dt.timedelta(days=30)).isoformat()
        hold_fields = {"hold_until": hold} if hold is not None else {}
        proposal = {"gate": args.gate, "action": "weaken", "to": args.to, "rate": args.rate,
                    "decision": args.decision, "ts": ts, "guardrails": args.guardrail, **hold_fields,
                    **({"observe": True} if args.observe else {}),
                    "_line": 0}  # line 0: not yet written
        if args.observe and args.to == "shadow" and args.gate in _template_gates() \
                and args.gate not in _observe_first():
            print(f"gate-modes: refused — {args.gate} is a template gate that blocked from its "
                  f"first run: --observe is for a gate that never blocked", file=sys.stderr)
            return 1
        _state, problems = fold(read_changes(root)[0] + [proposal], _core(root),
                                protected_gates(root, base_ref(root)))
        mine = [pr for pr in problems if pr.startswith(f"{CHANGES}:0:")]
        if mine:
            print(f"gate-modes: refused — {mine[0].split(': ', 2)[2]}", file=sys.stderr)
            return 1
        unknown = sorted(set(args.guardrail) - {g["name"] for g in guardrails(root)[0]})
        if unknown:
            print(f"gate-modes: refused — no guardrail named {', '.join(unknown)} in the mandate",
                  file=sys.stderr)
            return 1
        row = append(root, {"gate": args.gate, "action": "weaken", "to": args.to,
                            **({"rate": args.rate} if args.to == "sampled" else {}),
                            "ts": ts, **hold_fields,
                            "decision": args.decision, "guardrails": args.guardrail,
                            **({"observe": True} if args.observe else {})})
        if args.observe and args.to != "shadow":
            print("gate-modes: note: --observe only applies to --to shadow — ignored", file=sys.stderr)
        print(f"gate-modes: {row['id']} {args.gate} -> {args.to}"
              + (f" ({args.rate:.0%} of commits)" if args.to == "sampled" else "")
              + f" — commit {CHANGES}; "
              + (f"observing: the sentinel leaves it alone, `restore {args.gate}` arms it"
                 if args.observe and args.to == "shadow" else
                 f"sentinel restore on hold until {hold} (UTC)" if hold is not None else
                 "`sentinel` restores it on a failure or a breached guardrail"))
        return 0
    if args.cmd == "restore":
        row = append(root, {"gate": args.gate, "action": "restore", "reason": args.reason,
                            "lock": args.lock, "by": "manual"})
        print(f"gate-modes: {row['id']} {args.gate} -> block" + (" (locked until unlock)" if args.lock else ""))
        return 0
    if args.cmd == "unlock":
        row = append(root, {"gate": args.gate, "action": "unlock", "triage": args.triage})
        print(f"gate-modes: {row['id']} {args.gate} unlocked")
        return 0
    if args.cmd == "sentinel":
        done = sentinel(root, dry_run=args.dry_run)
        for r in done:
            print(f"gate-modes: {'would restore' if args.dry_run else 'restored'} {r['gate']} — {r['reason']}")
        if not done:
            print("gate-modes: sentinel — nothing to restore")
        return 0
    state, problems = effective(root, _core(root))
    problems += handover_problems(root)
    for pr in problems:
        print(f"gate-modes: {pr}")
    if args.cmd == "check":
        return 1 if problems else 0
    if args.gate:
        state = {args.gate: state.get(args.gate, {"mode": "block", "rate": None, "locked": False,
                                                 "since": None, "record": None})}
    if not state:
        print("gate-modes: every gate blocks (no change recorded)")
    for gate, st in sorted(state.items()):
        extra = (f" {st['rate']:.0%}" if st["rate"] else "") + (" locked" if st["locked"] else "")
        mode = form_label(st["mode"]) if gate == FORM_GATE else st["mode"]
        hold = f"; hold_until={st['hold_until']}" if "hold_until" in st else ""
        print(f"  {gate:<20} {mode}{extra} since {st['since'] or '—'} ({st['record'] or '—'}){hold}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
