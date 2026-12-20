#!/usr/bin/env python3
"""mechanisms — one row per process mechanism: its catch, its cost, or the writer it lacks.

    mechanisms.py [--json] [--decisions] [--days N] [root]

The registry `docs/process/mechanisms.json` names every mechanism (a gate, a check, a
flag, a required record, a review rule, a tier exception, a shadow measure). This report
joins data that already exists into one row per entry:

- facts: n, catches, cost and escapes in scope, each with its source and confidence;
- attribution, apart from the facts: `attributed`, `unattributed` (k, reasons) or `n/a`;
- missing fields, each naming the writer it lacks.

It decides nothing: no verdict, no mode, no cap. The owner reads the table. The two class-3
measures print beside the owner's recorded decisions, and `--decisions` prints a Markdown
list of numbers only. Attribution reads current plans, ignore rules and gate code; historical identity is best-effort and every row is a decision input, never a certificate.

Core and stdlib only. The telemetry readers (`process_kpis.py`) are imported only when that
module is rendered (`check_review.TELEMETRY_MODULE`); without it, gate, review, shadow,
escape and follow-up fields read `missing: telemetry module off`, while flag state and the
refute rows still compute. Read-only: it writes nothing. A missing or malformed registry
and a usage error exit 2; a reader that fails becomes that field's `missing: <exception>`.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import

REGISTRY = "docs/process/mechanisms.json"
KINDS = ("gate", "check", "flag", "required-record", "review-rule", "tier-exception", "shadow-measure")
FIELDS = ("id", "kind", "default_mode", "source", "catch", "cost", "scope")
TELEMETRY_OFF = "telemetry module off"
NOT_IN_REGISTRY = "unattributed — not in registry"
NO_SCOPE = "scope globs in the registry"
DAYS = 30  # the gate-event window, as `process_kpis.py nodes`
CAP_DECIDED = "Decided: cap stays 3, measure keeps running"
RED_TEST_DECIDED = "Decided: required field (test or reason), hard rule next release"
RED_TEST_LABEL = ("blockers whose title or `at=` matches a test-name pattern "
                  "(proxy; not proof of a red test)")
_RAN = ("pass", "fail", "timeout")


class RegistryError(Exception):
    pass


# --- the registry -------------------------------------------------------------------------
def load_registry(root: Path) -> list[dict]:
    """The registry's entries, checked for form; RegistryError says why it cannot be read."""
    path = root / REGISTRY
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise RegistryError(f"{REGISTRY} cannot be read ({exc})") from exc
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise RegistryError(f"{REGISTRY} must be an object with a non-empty `entries` list")
    seen: set[str] = set()
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or set(FIELDS) - set(e):
            raise RegistryError(f"{REGISTRY} entry {i}: needs {', '.join(FIELDS)}")
        eid = e["id"]
        if not isinstance(eid, str) or not eid or eid in seen:
            raise RegistryError(f"{REGISTRY} entry {i}: id {eid!r} is empty or named twice")
        seen.add(eid)
        for key in ("kind", "default_mode", "catch", "cost"):
            if not isinstance(e[key], str) or not e[key]:
                raise RegistryError(f"{eid}: {key} must be a non-empty string")
        if "missing" in e and not isinstance(e["missing"], dict):
            raise RegistryError(f"{eid}: missing must be an object of field → writer")
        problem = _source_problem(e)
        if problem:
            raise RegistryError(f"{eid}: source {problem}")
        if e["kind"] not in KINDS:
            raise RegistryError(f"{eid}: kind {e['kind']!r} is none of {', '.join(KINDS)}")
        if not (isinstance(e["scope"], list) and all(isinstance(g, str) and g for g in e["scope"])):
            raise RegistryError(f"{eid}: scope must be a list of globs")
        for field in ("catch", "cost"):
            name = e[field]
            if name == "none":
                writer = (e.get("missing") or {}).get(field) if isinstance(e.get("missing"), dict) else None
                if not (isinstance(writer, str) and writer.strip()):
                    raise RegistryError(f"{eid}: {field} none needs missing.{field} naming its writer")
            elif name not in READERS:
                raise RegistryError(f"{eid}: {field} {name!r} is no reader ({', '.join(sorted(READERS))})")
        if "attribution" in e and (not isinstance(e["attribution"], str) or e["attribution"] not in ATTRIBUTION):
            raise RegistryError(f"{eid}: attribution {e['attribution']!r} is none of {', '.join(sorted(ATTRIBUTION))}")
    return entries


_FAMILIES = ("autopilot", "umbrella", "checks", "train", "plan_quality")


def _source_problem(e: dict) -> str:
    """Why an entry's `source` cannot feed its readers, or ""."""
    src = e["source"]
    if not isinstance(src, dict) or not src:
        return "must be a non-empty object"
    if e["catch"] in ("gate.triaged", "gate.duration") or e["cost"] in ("gate.triaged", "gate.duration") \
            or e["kind"] == "gate":
        if not isinstance(src.get("gate"), str) or not src["gate"]:
            return "of a gate needs `gate`: its name"
    if "review.blockers" in (e["catch"], e["cost"]) and src.get("phase") not in ("plan", "code"):
        return "of a review row needs `phase`: plan or code"
    if e["kind"] == "flag" and ("family" not in src or "key" not in src):
        return "of a flag needs `family` and `key`"
    if e["kind"] == "required-record":
        rec = src.get("record")
        if not isinstance(rec, dict) or not isinstance(rec.get("kind"), str) or not rec["kind"] \
                or not isinstance(rec.get("when"), dict):
            return "of a required record needs `record`: {kind, when}"
    if e["kind"] == "shadow-measure" and "shadow" not in src:
        return "of a shadow measure needs `shadow`: its name"
    if "family" in src and (src["family"] not in _FAMILIES or not isinstance(src.get("key"), str) or not src["key"]):
        return f"family must be one of {', '.join(_FAMILIES)} with a `key`"
    if "shadow" in src and (not isinstance(src["shadow"], str) or not src["shadow"]):
        return "`shadow` must name a measure"
    if e.get("shares") is not None and not isinstance(e["shares"], str):
        return "`shares` must name a row"
    return ""


# --- the context: one read per source, shared by the rows -----------------------------------
class Ctx:
    def __init__(self, root: Path, entries: list[dict], days: int, now: datetime):
        from check_review import TELEMETRY_MODULE  # noqa: PLC0415 — the one name of the module path

        self.root, self.entries, self.days, self.now = root, entries, days, now
        self.since = now - timedelta(days=days)
        self.telemetry = (root / TELEMETRY_MODULE).is_file()
        self.kpis = None
        self._memo: dict[str, tuple[bool, object]] = {}
        self._heads: dict[str, set[str] | None] = {}
        self.kpis_error = ""
        if self.telemetry:
            try:
                import process_kpis  # noqa: PLC0415 — only when the module is rendered
            except (Exception, SystemExit) as exc:  # noqa: BLE001 — its fields read missing, never a crash
                self.kpis_error = f"process_kpis does not import ({type(exc).__name__}: {exc})"
            else:
                self.kpis = process_kpis

    def once(self, key: str, fn):
        """fn() once per report; its exception is raised again to every caller."""
        if key not in self._memo:
            try:
                self._memo[key] = (True, fn())
            except (Exception, SystemExit) as exc:  # noqa: BLE001 — a reader never crashes the report
                self._memo[key] = (False, exc)
        ok, value = self._memo[key]
        if not ok:
            raise value  # type: ignore[misc]
        return value

    def conf(self, n: int | None, **kw) -> str:
        if self.kpis is None:
            return f"missing: {self.kpis_error or TELEMETRY_OFF}"
        return self.kpis.confidence(n, **kw)

    def num(self, value, source: str, n: int | None = None, **kw) -> dict:
        return {"value": value, "source": source,
                "confidence": self.conf(n if n is not None else (value if isinstance(value, int) else None), **kw)}


class _Off(Exception):
    """A telemetry reader asked for while the module is off."""


def _need_kpis(ctx: Ctx):
    if ctx.kpis is None:
        raise _Off(ctx.kpis_error or TELEMETRY_OFF)
    return ctx.kpis


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)


def _show(root: Path, ref: str, rel: str) -> str | None:
    r = _git(root, "show", f"{ref}:{rel}")
    return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else None


def _unattributed(reasons: Counter) -> dict:
    return {"status": "unattributed", "k": sum(reasons.values()), "reasons": dict(sorted(reasons.items()))}


def _status(attributed: int, reasons: Counter) -> dict:
    if reasons:
        return {**_unattributed(reasons), "attributed": attributed}
    return {"status": "attributed" if attributed else "n/a", "attributed": attributed}


# --- gates: the event log, one event at a time ---------------------------------------------
_IGNORED_OVERLAY = "gate identity unproven: the local overlay path is ignored"
_UNREADABLE_IDENTITY = "gate identity unreadable at its head"


def _local_names(ctx: Ctx, head: str) -> set[str] | str:
    """The gate names the overlay `gates.local.json` defined for a clean run at `head`, or
    why that cannot be proven. Positive evidence only: the file tracked at `head` (a clean
    tree runs that file), or no such file there (`ls-tree` lists none) while git does not
    ignore the path — else an ignored overlay could have run unseen. Cached per head."""
    if head not in ctx._heads:
        from gate_runner import LOCAL_GATES  # noqa: PLC0415

        listed = _git(ctx.root, "ls-tree", "--name-only", f"{head}^{{commit}}", "--", LOCAL_GATES)
        names: set[str] | str
        if listed.returncode != 0:
            names = _UNREADABLE_IDENTITY
        elif listed.stdout.strip():
            text = _show(ctx.root, head, LOCAL_GATES)
            try:
                data = json.loads(text) if text is not None else None
            except ValueError:
                data = None
            names = set(data) if isinstance(data, dict) else _UNREADABLE_IDENTITY
        else:
            ignored = _git(ctx.root, "check-ignore", "-q", "--no-index", "--", LOCAL_GATES).returncode
            names = set() if ignored == 1 else _IGNORED_OVERLAY if ignored == 0 else _UNREADABLE_IDENTITY
        ctx._heads[head] = names
    return ctx._heads[head]


def _gate_data(ctx: Ctx) -> dict:
    pk = _need_kpis(ctx)
    events = pk._gate_events(pk._common_dir(ctx.root), ctx.since)
    triage, problems = pk.gate_triage(ctx.root)
    registered = {e["source"].get("gate") for e in ctx.entries if e["kind"] == "gate" and isinstance(e["source"], dict)}
    per = {g: {"inputs": set(), "catches": set(), "cost": 0.0, "runs": 0, "reasons": Counter()} for g in registered}
    unregistered: Counter = Counter()
    from gate_runner import GATES  # noqa: PLC0415

    core = {g for g, (module, _cmd) in GATES.items() if module is None}
    for ev in events:
        name = ev["gate"]
        if name not in per:
            unregistered[name] += 1
            continue
        outcome = ev.get("outcome")
        if outcome not in _RAN:
            continue  # skipped, off, missing, unsampled: nothing was checked
        cell, head = per[name], ev.get("head")
        if ev.get("dirty") is not False:
            cell["reasons"]["run on a dirty or unknown tree"] += 1
            continue
        if not head:
            cell["reasons"]["run without a head"] += 1
            continue
        local = _local_names(ctx, head)
        if isinstance(local, str):
            if name in core and local == _IGNORED_OVERLAY:  # a core gate cannot be replaced
                local = set()  # (gate_runner.with_local_gates refuses): an ignored overlay changes nothing
            else:
                cell["reasons"][local] += 1
                continue
        if name in local:  # the project's own gate of that name ran: no template row's event
            unregistered[f"{name} (local gate at its head)"] += 1
            continue
        if outcome != "pass":
            cats = {t["category"] for t in triage
                    if t["gate"] == name and len(t["commit"]) >= 7 and head.startswith(t["commit"])}
            if not cats:
                cell["reasons"]["failure without triage"] += 1
                continue
            if cats == {"unknown"}:
                cell["reasons"]["failure triaged unknown"] += 1
                continue
            if "confirmed-defect" in cats:
                cell["catches"].add(head)
            # accepted-risk, infra-or-flake: attributed, no catch
        cell["runs"] += 1
        cell["cost"] += float(ev.get("duration_s") or 0.0)
        cell["inputs"].add(head)
    return {"per": per, "unregistered": unregistered, "triage_problems": problems}


def _gate_name(entry: dict) -> str:
    return entry["source"]["gate"]


def read_gate_triaged(ctx: Ctx, entry: dict) -> dict:
    cell = ctx.once("gates", lambda: _gate_data(ctx))["per"][_gate_name(entry)]
    src = "process_kpis._gate_events + gate_triage (clean head, identity at head)"
    n = len(cell["inputs"])
    return {"facts": {"n": ctx.num(n, src + ": distinct clean inputs"),
                      "catches": ctx.num(len(cell["catches"]), src + ": confirmed-defect triage", n=n)},
            "attribution": _status(cell["runs"], cell["reasons"])}


def read_gate_duration(ctx: Ctx, entry: dict) -> dict:
    cell = ctx.once("gates", lambda: _gate_data(ctx))["per"][_gate_name(entry)]
    return {"facts": {"cost": {**ctx.num(round(cell["cost"], 1), "process_kpis._gate_events: summed duration_s "
                                         "of the attributed runs", n=cell["runs"]), "unit": "s"}}}


# --- refute: once per bound (work, round) ---------------------------------------------------
def _work_plans(ctx: Ctx) -> "callable":
    """work id → (state, plan rel) through attest's own resolver at HEAD, cached."""
    from attest_evidence import work_plan  # noqa: PLC0415

    cache = ctx._memo.setdefault("_work_plans", (True, {}))[1]

    def resolve(work: str) -> tuple[str, str]:
        if work not in cache:
            try:
                cache[work] = work_plan(ctx.root, work, "HEAD")
            except (Exception, SystemExit):  # noqa: BLE001 — unresolved is unattributed, never credit
                cache[work] = ("unreadable", "")
        return cache[work]
    return resolve


def _refute_data(ctx: Ctx) -> dict:
    import refute_line  # noqa: PLC0415
    import refute_rated  # noqa: PLC0415

    root = ctx.root
    resolve = _work_plans(ctx)

    def plan_of(rel: str) -> tuple[str | None, str]:
        name = Path(rel).name
        work = refute_rated.NAME.match(name).group("work")
        dated = name[:11] if name[:4].isdigit() and name[10:11] == "-" else ""
        got = [resolve(w) for w in dict.fromkeys([work, *([dated + work] if dated else [])])]
        plans = {p for state, p in got if state == "ok" and p}
        if len(plans) == 1:
            return plans.pop(), ""
        if len(plans) > 1:
            return None, "ambiguous work alias"
        return None, "binding unreadable" if any(state == "unreadable" for state, _p in got) else "unbound work"

    def rated_scenarios(rel: str) -> list[dict] | None:
        """The rated file of `rel`, only when the existing binding (`refute_rated.bound`) accepts
        it at HEAD — source, digest and the refuted range — and it parses."""
        rated = _show(root, "HEAD", refute_rated.rated_path(rel))
        if rated is None or refute_rated.bound(root, rated, rel, "HEAD", "HEAD"):
            return None
        got, problems = refute_line.parse_report(rated)
        return None if problems else got

    def raw_scenarios(rel: str) -> list[dict] | None:
        raw = _show(root, "HEAD", rel)
        if raw is None:
            return None
        got, problems = refute_line.parse_report(raw)
        return None if problems else got

    # one (plan, round) is one report, however many names point at it (slug, issue, dated)
    rounds: dict[tuple[str, int], list[str]] = {}
    reasons: Counter = Counter()
    for rnd, rel in refute_rated.reports(root, "HEAD", lambda _w: True):
        plan, why = plan_of(rel)
        if plan is None:
            reasons[why] += 1
        else:
            rounds.setdefault((plan, rnd), []).append(rel)
    n = catches = 0
    for rels in rounds.values():
        # a valid rating anywhere in the group first; only then a raw report in the counted grammar
        scenarios = next((x for x in map(rated_scenarios, rels) if x is not None), None)
        if scenarios is None:
            scenarios = next((x for x in map(raw_scenarios, rels) if x is not None), None)
        if scenarios is None:
            reasons["malformed report"] += 1
            continue
        n += 1
        catches += sum(1 for s in scenarios if not s["held"] and s["severity"] in ("BLOCKER", "MAJOR")
                       and s["origin"] == "NEW")
    return {"n": n, "catches": catches, "reasons": reasons}


def _refute_facts(ctx: Ctx, d: dict) -> dict:
    src = "refute_rated.reports at HEAD (rated file when refute_rated.bound accepts it, else refute_line.parse_report)"
    return {"n": ctx.num(d["n"], src + ": bound (plan, round)"),
            "catches": ctx.num(d["catches"], src + ": CONFIRMED BLOCKER|MAJOR NEW", n=d["n"])}


def read_refute(ctx: Ctx, entry: dict) -> dict:
    d = ctx.once("refute", lambda: _refute_data(ctx))
    return {"facts": _refute_facts(ctx, d), "attribution": _status(d["n"], d["reasons"])}


# --- review reports ---------------------------------------------------------------------------
def _review_data(ctx: Ctx, phase: str) -> dict:
    pk = _need_kpis(ctx)
    reports = pk._shadow_reports(ctx.root, phase)
    if isinstance(reports, str):
        raise LookupError(reports)
    reasons: Counter = Counter()
    bound = []
    resolve = _work_plans(ctx)
    for r in reports:
        if r.unreadable:
            reasons["unreadable report"] += 1
        elif not r.works or r.works[0] == "(no work: header)":
            reasons["no work: header"] += 1
        elif not r.head:
            reasons["no reviewed head (full SHA)"] += 1
        elif _git(ctx.root, "cat-file", "-e", f"{r.head}^{{commit}}").returncode != 0:
            reasons["reviewed head is no commit"] += 1
        elif not any(resolve(w)[0] == "ok" for w in r.works):
            reasons["work binds no plan"] += 1
        else:
            bound.append(r)
    catches = sum(1 for r in bound for f in r.findings if f.get("sev") == "blocker" and f.get("action") == "fix")
    return {"n": len(bound), "catches": catches, "reasons": reasons}


def read_review(ctx: Ctx, entry: dict) -> dict:
    phase = entry["source"]["phase"]
    d = ctx.once(f"review.{phase}", lambda: _review_data(ctx, phase))
    src = f"process_kpis._shadow_reports({phase}): reports whose reviewed head is a commit and work binds a plan"
    return {"facts": {"n": ctx.num(d["n"], src),
                      "catches": ctx.num(d["catches"], src + ": blockers with action=fix", n=d["n"])},
            "attribution": _status(d["n"], d["reasons"])}


def read_code_round_tokens(ctx: Ctx, entry: dict) -> dict:
    pk = _need_kpis(ctx)
    y = ctx.once("yield", lambda: pk.yield_table(ctx.root))
    known = y["code_round_tokens"]
    if isinstance(known, str):
        raise LookupError(known)
    tokens = sum(int(k["tokens"]) for k in known)
    # an estimate (tokens attributed by recorded run order), never a direct reading: a proxy
    return {"facts": {"cost": {**ctx.num(tokens, "process_kpis.yield_table: code-round tokens", n=len(known),
                                         proxy=True),
                               "unit": "tokens", "quality": y.get("code_round_cost_quality"),
                               "rounds_without_cost": y.get("code_rounds_without_cost")}}}


def read_form(ctx: Ctx, entry: dict) -> dict:
    pk = _need_kpis(ctx)
    # the observation log is read again below; a row appended between the reads must never
    # credit a chain, so the workless count is taken on both sides of the table and must agree
    before = _workless_observations(ctx)
    t = ctx.once("attest", lambda: pk.attest_table(ctx.root, ctx.since, ctx.now))
    by_entry = t.get("by_entry") or {}
    refused = int(by_entry.get("bundle", 0)) + int(by_entry.get("push", 0))
    src = "process_kpis.attest_table: armed eligible form refusals (bundle, push)"
    k = int(t.get("unattributed") or 0)
    # attributed chains come from the chain population: the chains less the chains without an
    # issue. An observation without a work is no chain; it stays in the unattributed count only.
    workless = ctx.once("workless", lambda: _workless_observations(ctx))
    attributed = max(0, int(t["chains"]) - (k - workless)) if workless == before else 0
    if workless != before:  # the log moved under the report: nothing is attributed this run
        k = max(k, 1)
    attribution = ({**_unattributed(Counter({"chain or observation without an issue": k})), "attributed": attributed}
                   if k else _status(attributed, Counter()))
    return {"facts": {"n": ctx.num(t["chains"], "process_kpis.attest_table: attest chains"),
                      "catches": ctx.num(refused, src, n=t["chains"])},
            "attribution": attribution}


def _workless_observations(ctx: Ctx) -> int:
    """Distinct observations without a work, keyed as attest_table keys them: (None, head)."""
    import check_review as review
    import observe_events

    records, _coverage = observe_events.read(ctx.root, ctx.since, ctx.now)
    heads = set()
    for r in records:
        kind, outcome = r.get("kind"), r.get("outcome")
        upstream = (kind == "form" and outcome == "refused" and r.get("mode") == "armed"
                    and r.get("eligible") is True and r.get("entry") in ("bundle", "push"))
        if kind != "attest" and not upstream:
            continue
        work = r.get("work")
        if isinstance(work, str) and work.strip():
            continue
        head = r.get("head") if outcome != "usage" else None
        heads.add(head if isinstance(head, str) and review.GIT_SHA.fullmatch(head) else "unknown")
    return len(heads)


def attribute_cross_launches(ctx: Ctx, entry: dict) -> dict:
    """Cross-model review launches, from the aggregate only: no record binds a report to its
    launch, so none of them earns credit — each is unattributed and names that writer."""
    pk = _need_kpis(ctx)
    t = ctx.once("independence", lambda: pk.independence_table(ctx.root, ctx.since, ctx.now))
    cross = int((t.get("by_relation") or {}).get("cross") or 0)
    if not cross:
        return {"status": "n/a", "attributed": 0}
    return {**_unattributed(Counter({entry["missing"]["catch"]: cross})), "attributed": 0,
            "source": "process_kpis.independence_table: cross launches (aggregate)"}


# --- continue (#558): the cohorts of the continue ledger, numbers only -------------------------
CONTINUE_WRITER = "no ledger rows (writer: dispatch continue ledger, armed only)"
CONTINUE_COHORTS = ("continued", "refused-then-fresh", "fresh", "resume-failed")
CODEX_NO_RECEIPT = "no codex receipt"  # a Codex `continued` launch whose run receipt cannot be read
NO_FINDINGS = "no review report of this work is reachable from the integration checkout"


def _codex_verified(records: Path | None, launch_id: object) -> bool | None:
    """The Codex run of `launch_id`: its receipt's `resume.verified`, None when no receipt says it
    (read-only: `<records>/codex/*/launch.json`, then that run's `terminal.json`)."""
    if records is None or not isinstance(launch_id, str) or not launch_id:
        return None
    for launch in sorted((records / "codex").glob("*/launch.json")):
        try:
            row = json.loads(launch.read_text())
        except (OSError, ValueError):
            continue
        if not (isinstance(row, dict) and isinstance(row.get("record"), dict)
                and row["record"].get("launch_id") == launch_id):
            continue
        try:
            receipt = json.loads((launch.parent / "terminal.json").read_text())
        except (OSError, ValueError):
            return None
        verified = (receipt.get("resume") or {}).get("verified") if isinstance(receipt, dict) else None
        return verified if isinstance(verified, bool) else None
    return None


def _continue_works(rows: list[dict], records: Path | None = None) -> dict[tuple, str]:
    """(issue, branch) → cohort, from the ledger's `launch` rows: a refused or failed resume
    makes the work `refused-then-fresh` (its later fresh launch counts there too); else a
    `continued` launch, else `fresh` (armed, not eligible). A Codex `continued` launch (#558,
    `harness: codex`) counts by its run receipt: verified `continued`, unverified its own
    `resume-failed` (no fresh run follows it), no receipt `missing` (never counted)."""
    seen: dict[tuple, set[str]] = {}
    for r in rows:
        if r.get("kind") == "launch" and r.get("issue") is not None and r.get("branch"):
            cohort = str(r.get("cohort"))
            if cohort == "continued" and r.get("harness") == "codex":
                verified = _codex_verified(records, r.get("launch_id"))
                cohort = "codex-continued" if verified else "codex-unverified" if verified is False else "missing"
            seen.setdefault((r["issue"], r["branch"]), set()).add(cohort)
    out = {}
    for work, cohorts in seen.items():
        out[work] = ("refused-then-fresh" if cohorts & {"refused", "resume-failed"}
                     else "resume-failed" if "codex-unverified" in cohorts
                     else "missing" if "missing" in cohorts
                     else "continued" if cohorts & {"continued", "codex-continued"} else "fresh")
    return out


def _report_issue(ctx: Ctx, work: str, issue: int) -> bool:
    work = work[:-len("-plan")] if work.endswith("-plan") else work
    if work == str(issue):
        return True
    state, rel = _work_plans(ctx)(work)
    text = _show(ctx.root, "HEAD", rel) if state == "ok" and rel else None
    return bool(text) and any(line.strip() == f"issue: #{issue}" for line in text.splitlines())


def _on_branch(ctx: Ctx, head: str | None, branch: str) -> bool:
    """The reviewed commit is on `branch` (its local or origin ref)."""
    import dispatch  # noqa: PLC0415

    if not head:
        return False
    return any(dispatch._git(ctx.root, "merge-base", "--is-ancestor", head, ref).returncode == 0
               for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}")
               if dispatch._git(ctx.root, "rev-parse", "--verify", "-q", ref).returncode == 0)


def _code_rounds(ctx: Ctx, issue: int, branch: str) -> int | None:
    """The code-review starts of `issue` on `branch` after its first execute (the phase history);
    None when that history has no execute."""
    import dispatch  # noqa: PLC0415

    starts = dispatch.phase_starts(ctx.root, int(issue), str(branch))
    first = next((at for phase, at in starts or () if phase == "execute"), None)
    if first is None:
        return None
    return sum(1 for phase, at in starts if phase == "review" and at > first)


def _continue_data(ctx: Ctx) -> dict:
    import dispatch  # noqa: PLC0415

    rows = dispatch.continue_rows(ctx.root)
    every = _continue_works(rows, dispatch._records_dir(ctx.root))
    unread = sorted(f"#{i} {b}" for (i, b), c in every.items() if c == "missing")
    works = {w: c for w, c in every.items() if c != "missing"}
    if not works:
        raise LookupError(CONTINUE_WRITER)
    reports = pk._shadow_reports(ctx.root) if (pk := ctx.kpis) is not None else (ctx.kpis_error or TELEMETRY_OFF)
    cohorts = {c: {"n": 0, "rounds": 0, "blockers": 0, "findings": 0, "tokens": 0, "output_tokens": 0,
                   "wall_seconds": 0,
                   "missing": []} for c in CONTINUE_COHORTS}
    shared = {i for i in {w[0] for w in works} if sum(1 for w in works if w[0] == i) > 1}
    for (issue, branch), cohort in sorted(works.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        c = cohorts[cohort]
        c["n"] += 1
        work = f"#{issue} {branch}"
        if isinstance(reports, str):
            c["missing"].append({"work": work, "field": "findings", "reason": reports})
        else:
            own = [r for r in reports if not r.unreadable and any(_report_issue(ctx, w, issue) for w in r.works)]
            if issue in shared:  # one issue, several branches: a report counts for the branch it reviewed
                own = [r for r in own if _on_branch(ctx, r.head, str(branch))]
            if not own:  # never zero: a work whose reports are elsewhere (a branch) is not counted
                c["missing"].append({"work": work, "field": "findings", "reason": NO_FINDINGS})
            else:
                c["blockers"] += sum(1 for r in own for f in r.findings if f.get("sev") == "blocker")
                c["findings"] += sum(len(r.findings) for r in own)
        rounds = _code_rounds(ctx, issue, branch)
        if rounds is None:
            c["missing"].append({"work": work, "field": "rounds", "reason": "no execute in the phase history"})
        else:
            c["rounds"] += rounds
        try:
            usage = dispatch.phase_usage_details(ctx.root, int(issue), str(branch))
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — missing, never zero
            usage, why = None, f"{type(exc).__name__}: {exc}"
        else:
            why = "no phase record"
        if not usage:
            c["missing"].append({"work": work, "field": "usage", "reason": why})
            continue
        lost = [u for u in usage if u.tokens is None or u.reason is not None]  # None: found, complete
        if lost:
            c["missing"].append({"work": work, "field": "usage",
                                 "reason": ", ".join(sorted({str(u.reason) for u in lost}))})
            continue
        # every token class: a continued session's gain (or a lost cache) shows in input and cache
        c["output_tokens"] += sum(int(u.tokens) for u in usage)
        c["tokens"] += sum(int(u.tokens) + sum(int(x or 0) for x in (u.input_tokens, u.cache_read, u.cache_write))
                           for u in usage)
        c["wall_seconds"] += sum(int(u.wall_seconds) for u in usage)
    sums = {"findings": ("blockers", "findings"), "usage": ("tokens", "output_tokens", "wall_seconds"), "rounds": ("rounds",)}
    for c in cohorts.values():
        for field, keys in sums.items():
            c[f"excluded_{field}"] = sum(1 for m in c["missing"] if m["field"] == field)
            if c["n"] == 0 or c[f"excluded_{field}"] >= c["n"]:
                c.update(dict.fromkeys(keys))  # nothing counted: no number, never a 0
    if not cohorts["resume-failed"]["n"]:  # the Codex arm's cohort, shown once it has a work
        del cohorts["resume-failed"]
    if unread:  # named, with n, never counted as `continued`
        cohorts["missing"] = {"n": len(unread), "reason": CODEX_NO_RECEIPT, "works": unread}
    return {"cohorts": cohorts, "n": len(works)}


def read_continue(ctx: Ctx, entry: dict) -> dict:
    """`continue.compare`: per cohort n, rounds, review blockers and findings, tokens and wall
    time; a work whose numbers cannot be found is listed `missing` with its reason and left out
    of the sums (the excluded n beside them). It decides nothing."""
    d = ctx.once("continue", lambda: _continue_data(ctx))
    src = "dispatch.continue_rows (launch rows) + process_kpis._shadow_reports + dispatch.phase_usage_details"
    cohorts = {**d["cohorts"], "flag-off": {"missing": CONTINUE_WRITER}}
    return {"facts": {"n": ctx.num(d["n"], src + ": works with an armed execute launch"),
                      "cost": {"value": cohorts, "source": src, "confidence": ctx.conf(d["n"]),
                               "unit": "per cohort"}}}


# attribution without a catch: the entry's `attribution` names one of these
ATTRIBUTION = {"review.cross_launches": attribute_cross_launches}

READERS = {
    "gate.triaged": read_gate_triaged,
    "gate.duration": read_gate_duration,
    "refute.confirmed": read_refute,
    "review.blockers": read_review,
    "review.code_round_tokens": read_code_round_tokens,
    "form.refusals": read_form,
    "continue.compare": read_continue,
}


# --- flags: configured and effective, at each family's own revision ---------------------------
def _flag_state(ctx: Ctx, source: dict) -> dict:
    family, key = source["family"], source["key"]
    root = ctx.root
    if family in ("autopilot", "umbrella"):
        import dispatch  # noqa: PLC0415

        try:
            block = dispatch.load_policy(root).get(family)
        except SystemExit as exc:
            block, note = None, f"policy unreadable ({exc}): off"
        else:
            note = ""
        configured = block.get(key) if isinstance(block, dict) else None
        if family == "umbrella":
            effective, reader = dispatch.umbrella_flag(root, key), "dispatch.umbrella_flag"
        elif key in dispatch.AUTOPILOT_FLAGS:
            effective, reader = dispatch.autopilot_flag(root, key), "dispatch.autopilot_settings"
        else:
            settings = dispatch.autopilot_settings(root)
            effective, reader = settings.get(key, "default"), "dispatch.autopilot_settings"
        out = {"family": family, "reader": reader, "revision": "working-tree policy",
               "configured": configured, "effective": effective}
        return {**out, **({"note": note} if note else {})}
    if family in ("checks", "train"):
        import receipts  # noqa: PLC0415
        import testing_config  # noqa: PLC0415

        try:
            raw = json.loads((root / testing_config.CONFIG).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            raw = None
        block = raw.get(family) if isinstance(raw, dict) else None
        configured = block.get(key) if isinstance(block, dict) else None
        cfg = testing_config.config_at(root, None)
        if cfg is None:
            effective = "unreadable"
        elif key in receipts.flags(cfg):
            effective = receipts.flags(cfg)[key]
        else:
            parsed = cfg.get("train") or {}
            effective = (parsed.get("max_aboard", testing_config.TRAIN_MAX_ABOARD) if key == "max_aboard"
                         else parsed.get(key) is True)
        return {"family": family, "reader": "testing_config.config_at(root, None)", "revision": "working tree",
                "configured": configured, "effective": effective}
    if family == "plan_quality":
        import check_plan_structure as cps  # noqa: PLC0415

        block, problem = cps.plan_quality_at(root, "HEAD")
        armed, note = cps.check_armed(root, key)
        target = cps.policy_target(root)
        out = {"family": family, "reader": "check_plan_structure.plan_quality_at / check_armed",
               "revision": {"configured": "HEAD", "effective": target or "HEAD (no integration target resolves)"},
               "configured": (block or {}).get(key) if block is not None else "unreadable",
               "effective": armed}
        notes = "; ".join(x for x in (problem, note) if x)
        return {**out, **({"note": notes} if notes else {})}
    raise LookupError(f"unknown flag family {family!r}")


# --- escapes, shadow and class 3 ----------------------------------------------------------------
def _escapes(ctx: Ctx, entry: dict) -> tuple[dict | None, str | None]:
    if not entry["scope"]:
        return None, NO_SCOPE
    pk = _need_kpis(ctx)
    s = ctx.once("suspicion", lambda: pk.regression_suspicion(ctx.root, ctx.since, ctx.now))
    src = "process_kpis.regression_suspicion (git blame at each fix's parent)"
    if s.get("why"):
        return {"value": f"unknown ({s['why']})", "source": src, "confidence": ctx.conf(None, proxy=True)}, None

    def files(sha: str) -> list[str]:
        def _read() -> list[str]:
            # NUL-delimited: plain output quotes non-ASCII paths, which then miss every scope glob
            r = _git(ctx.root, "diff-tree", "-z", "--no-commit-id", "--name-only", "-r", "--root", sha)
            if r.returncode:
                raise LookupError(f"git diff-tree {sha[:12]} failed")
            return [f for f in r.stdout.decode("utf-8", errors="replace").split("\0") if f]
        return ctx.once(f"files.{sha}", _read)

    def in_scope(sha: str) -> bool:
        return any(fnmatch.fnmatch(f, g) for f in files(sha) for g in entry["scope"])

    # a fix whose diff or blame git could not read may be an escape here: unknown, never zero
    unread = []
    for o in s.get("open") or []:
        if o.get("why") == "git":
            try:
                touches = in_scope(o["fix"])
            except LookupError:
                touches = True
            if touches:
                unread.append(o["fix"][:12])
    if unread:
        return {"value": f"unknown (git could not read the fix history of {', '.join(unread)})", "source": src,
                "confidence": ctx.conf(None, proxy=True)}, None
    hits = [p for p in s["suspected"] if in_scope(p["fix"])]
    return {"value": len(hits), "source": src, "confidence": ctx.conf(s["evaluated"], proxy=True)}, None


def _shadow(ctx: Ctx) -> dict:
    pk = _need_kpis(ctx)
    return ctx.once("shadow", lambda: pk.shadow_table(ctx.root, now=ctx.now))


def _measure_n(value: object) -> int | None:
    if isinstance(value, dict):
        for key in ("n", "works", "blockers", "items", "reports", "plans"):
            if isinstance(value.get(key), int) and not isinstance(value.get(key), bool):
                return value[key]
    return None


def class3(ctx: Ctx) -> dict:
    """The two class-3 measures, with their original numbers, under the recorded decisions."""
    try:
        table = _shadow(ctx)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        why = str(exc) if isinstance(exc, _Off) else f"{type(exc).__name__}: {exc}"
        return {"code_cap": {"decided": CAP_DECIDED, "missing": why},
                "red_test": {"decided": RED_TEST_DECIDED, "label": RED_TEST_LABEL, "missing": why}}
    out: dict = {}
    cap = table.get("cap2_would_stop")
    if isinstance(cap, dict) and "unavailable" not in cap:
        n, s = cap["works"], cap["would_stop"]
        src = "process_kpis._shadow_cap2"
        out["code_cap"] = {"decided": CAP_DECIDED, "measure": cap, "numbers": {
            "works": ctx.num(n, src + ": code works"), "would_stop": ctx.num(s, src + ": would_stop"),
            "passed_later": ctx.num(cap["passed_later"], src + ": passed_later", n=s)}}
    else:
        out["code_cap"] = {"decided": CAP_DECIDED, "missing": (cap or {}).get("unavailable", "not read")}
    red = table.get("blocker_red_test")
    if isinstance(red, dict) and "unavailable" not in red:
        n = red["blockers"]
        src = "process_kpis._shadow_blocker_red_test"
        out["red_test"] = {"decided": RED_TEST_DECIDED, "label": RED_TEST_LABEL, "measure": red, "numbers": {
            "blockers": ctx.num(n, src + ": blockers", n=n, proxy=True),
            "with_test": ctx.num(red["with_test"], src + ": with_test", n=n, proxy=True),
            "share": ctx.num(red["share"], src + ": share", n=n, proxy=True)}}
    else:
        out["red_test"] = {"decided": RED_TEST_DECIDED, "label": RED_TEST_LABEL,
                           "missing": (red or {}).get("unavailable", "not read")}
    return out


# --- one row per entry ----------------------------------------------------------------------------
def _why(exc: BaseException) -> str:
    return str(exc) if isinstance(exc, (_Off, LookupError)) and str(exc) else f"{type(exc).__name__}: {exc}"


def row(ctx: Ctx, entry: dict) -> dict:
    out = {"id": entry["id"], "kind": entry["kind"], "default_mode": entry["default_mode"],
           "source": entry["source"], "scope": entry["scope"],
           "facts": {}, "attribution": {"status": "n/a"}, "missing": []}
    for field in ("catch", "cost"):
        name = entry[field]
        if name == "none":
            out["missing"].append({"field": field, "writer": entry["missing"][field]})
            continue
        try:
            part = READERS[name](ctx, entry)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — a reader error is that field's missing
            out["missing"].append({"field": field, "writer": _why(exc)})
            continue
        out["facts"].update(part.get("facts", {}))
        if "attribution" in part:
            out["attribution"] = part["attribution"]
    if entry.get("attribution"):
        try:
            out["attribution"] = ATTRIBUTION[entry["attribution"]](ctx, entry)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            out["missing"].append({"field": "attribution", "writer": _why(exc)})
    try:
        escapes, why = _escapes(ctx, entry)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        escapes, why = None, _why(exc)
    if escapes is not None:
        out["facts"]["escapes"] = escapes
    else:
        out["missing"].append({"field": "escapes", "writer": why})
    source = entry["source"] if isinstance(entry["source"], dict) else {}
    if "family" in source:
        try:
            out["flag"] = _flag_state(ctx, source)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            out["missing"].append({"field": "flag", "writer": _why(exc)})
    if entry.get("shares"):
        shared = entry["shares"]
        try:
            d = ctx.once("refute", lambda: _refute_data(ctx))
            out["evidence"] = {"shared_with": shared, **_refute_facts(ctx, d)}
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            out["missing"].append({"field": "evidence", "writer": _why(exc)})
    if "shadow" in source:
        try:
            value = _shadow(ctx).get(source["shadow"])
            if not isinstance(value, dict) or "unavailable" in value:
                raise LookupError((value or {}).get("unavailable", "not in shadow_table")
                                  if isinstance(value, dict) or value is None else "not a measure")
            n = _measure_n(value)
            out["inputs"] = {"value": value, "source": f"process_kpis.shadow_table[{source['shadow']}]",
                             "confidence": ctx.conf(n, proxy=n is None)}
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            out["missing"].append({"field": "inputs", "writer": _why(exc)})
    return out


def unregistered(ctx: Ctx) -> list[dict] | dict:
    try:
        gates = ctx.once("gates", lambda: _gate_data(ctx))
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        return {"missing": _why(exc)}
    return [{"name": name, "events": k, "attribution": NOT_IN_REGISTRY}
            for name, k in sorted(gates["unregistered"].items())]


def followups(ctx: Ctx) -> dict:
    """Follow-ups per merged work: the distinct `issue=` refs of its `action=follow-up`
    findings (#354 AC-4) — three findings naming one issue are one follow-up issue."""
    try:
        pk = _need_kpis(ctx)
        works = pk.merged_works(ctx.root)
        reports = pk._shadow_reports(ctx.root)
        if isinstance(reports, str):
            raise LookupError(reports)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        return {"missing": _why(exc)}
    if works.get("why"):
        return {"missing": f"merged works not read ({works['why']})"}
    merged = works["works"]
    refs: dict[int, set[str]] = {n: set() for n in merged}
    import check_review  # noqa: PLC0415 — the one plan/issue matcher (`expand_work`)

    aliases: dict[tuple[str, ...], int | str] = {}

    def issues_of(names: tuple[str, ...]) -> int | str:
        """The one merged issue a report's work names — its number, or a plan slug whose plan
        declares the issue — or why not: none, or an ambiguous alias (two issues)."""
        if names not in aliases:
            try:
                _ids, (_slugs, keys) = check_review.expand_work(ctx.root, set(names))
            except (Exception, SystemExit):  # noqa: BLE001
                aliases[names] = "work alias unreadable"
                return aliases[names]
            local = {n for repo, n in keys if repo is None}
            hit = local & set(merged)
            aliases[names] = (hit.pop() if len(hit) == 1 and len(local) == 1 else
                              "ambiguous work alias" if len(local) > 1 else "work is no merged work")
        return aliases[names]
    reasons: Counter = Counter()
    for r in reports:
        for f in r.findings:
            if f.get("action") != "follow-up":
                continue
            ref = (f.get("issue") or "").lstrip("#")
            if not ref or ref == "-":
                reasons["follow-up without an issue= ref"] += 1
                continue
            own = issues_of(tuple(r.works))
            if isinstance(own, str):
                reasons[own] += 1
                continue
            refs[own].add(ref)
    src = "process_kpis.merged_works + _shadow_reports: distinct issue= of action=follow-up"
    return {"works": [{"issue": n, "follow_up_issues": ctx.num(len(refs[n]), src, n=len(merged)),
                       "refs": sorted(refs[n])} for n in sorted(merged)],
            "attribution": _status(sum(len(v) for v in refs.values()), reasons)}


def report(root: Path, *, days: int = DAYS, now: datetime | None = None) -> dict:
    entries = load_registry(root)
    ctx = Ctx(root, entries, days, now or datetime.now(timezone.utc))
    return {"registry": REGISTRY, "days": days, "telemetry": ctx.telemetry,
            "rows": [row(ctx, e) for e in entries], "unregistered": unregistered(ctx), "class3": class3(ctx),
            "followups": followups(ctx)}


# --- output -----------------------------------------------------------------------------------------
def _plain(value: object) -> object:
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _cell(fact: dict | None) -> str:
    """One number with its own confidence (an estimated cost or a proxy escape keeps its own)."""
    if fact is None:
        return "–"
    unit = f" {fact['unit']}" if fact.get("unit") else ""
    return f"{fact['value']}{unit} ({fact['confidence']}{_coverage(fact)})"


def _coverage(fact: dict) -> str:
    """An estimate's quality and the rounds it could not price, for both views."""
    parts = []
    if fact.get("quality"):
        parts.append(f"quality: {fact['quality']}")
    if fact.get("rounds_without_cost") is not None:
        parts.append(f"{fact['rounds_without_cost']} rounds without cost")
    return "; " + "; ".join(parts) if parts else ""


def _fact_line(name: str, fact: dict) -> str:
    unit = f" {fact['unit']}" if fact.get("unit") else ""
    return f"    {name} {fact['value']}{unit} — source: {fact['source']} — {fact['confidence']}{_coverage(fact)}"


def _class3_lines(c3: dict) -> list[str]:
    lines = []
    for key, title in (("code_cap", "Code cap"), ("red_test", "Blocker with red test")):
        block = c3[key]
        lines += [f"### {title}", "", block["decided"], ""]
        if "label" in block:
            lines += [f"Label: {block['label']}", ""]
        if "missing" in block:
            lines += [f"- missing: {block['missing']}", ""]
            continue
        lines += [f"- {name}: {fact['value']} ({fact['confidence']})" for name, fact in block["numbers"].items()]
        lines.append("")
    return lines


def decisions(rep: dict) -> str:
    rows = rep["rows"]
    lines = ["# Mechanism decision list (numbers only)", "",
             "## 1 · Rows with attributed data", "",
             "| id | kind | n | catches | cost | escapes |", "|---|---|---|---|---|---|"]
    data = [r for r in rows if isinstance(r["attribution"].get("attributed"), int)
            and r["attribution"]["attributed"] > 0]
    data.sort(key=lambda r: ((r["facts"].get("catches") or {}).get("value") != 0, r["id"]))
    for r in data:
        f = r["facts"]
        lines.append(f"| {r['id']} | {r['kind']} | {_cell(f.get('n'))} | {_cell(f.get('catches'))} | "
                     f"{_cell(f.get('cost'))} | {_cell(f.get('escapes'))} |")
    lines += ["", "## 2 · Class 3", "", *_class3_lines(rep["class3"]),
              "## 3 · Unattributed and missing fields, by missing writer", ""]
    by_writer: dict[str, list[str]] = {}
    for r in rows:
        for m in r["missing"]:
            by_writer.setdefault(m["writer"], []).append(f"{r['id']} ({m['field']})")
    for writer in sorted(by_writer):
        lines += [f"### {writer}", "", *[f"- {x}" for x in by_writer[writer]], ""]
    loose = [r for r in rows if r["attribution"].get("status") == "unattributed"]
    unreg = rep["unregistered"] if isinstance(rep["unregistered"], list) else []
    if loose or unreg:
        lines += ["### unattributed", ""]
        lines += [f"- {r['id']}: {r['attribution']['k']} "
                  f"({', '.join(f'{k} {v}' for k, v in r['attribution']['reasons'].items())})" for r in loose]
        lines += [f"- {u['name']}: {u['events']} events, {u['attribution']}" for u in unreg]
        lines.append("")
    return "\n".join(lines)


def text(rep: dict) -> str:
    lines = [f"[mechanisms] {len(rep['rows'])} rows from {rep['registry']} · gate window {rep['days']} days"
             + ("" if rep["telemetry"] else f" · {TELEMETRY_OFF}")]
    for r in rep["rows"]:
        a = r["attribution"]
        state = a["status"] + (f" ({a['k']}: {', '.join(f'{k} {v}' for k, v in a['reasons'].items())})"
                               if a["status"] == "unattributed" else "")
        lines.append(f"  {r['id']} [{r['kind']}] · {state}")
        lines += [_fact_line(name, fact) for name, fact in r["facts"].items()]
        if "evidence" in r:
            ev = r["evidence"]
            lines.append(f"    evidence shared with {ev['shared_with']} (no catch credit of its own):")
            lines += ["  " + _fact_line(name, ev[name]) for name in ("n", "catches") if name in ev]
        if "inputs" in r:
            inp = r["inputs"]
            lines.append(f"    inputs: {json.dumps(inp['value'], default=_plain, ensure_ascii=False)} — "
                         f"source: {inp['source']} — {inp['confidence']}")
        if "flag" in r:
            fl = r["flag"]
            lines.append(f"    configured {fl['configured']!r} · effective {fl['effective']!r} · {fl['reader']} "
                         f"@ {fl['revision']}")
        for m in r["missing"]:
            lines.append(f"    missing {m['field']}: {m['writer']}")
    unreg = rep["unregistered"]
    lines += ["", "[unregistered]" + (f" missing: {unreg['missing']}" if isinstance(unreg, dict) else "")]
    if isinstance(unreg, list):
        lines += [f"[unregistered] {u['name']}: {u['events']} events — {u['attribution']}" for u in unreg]
    fu = rep["followups"]
    lines.append("[follow-ups]" + (f" missing: {fu['missing']}" if "missing" in fu else ""))
    for w in fu.get("works", []):
        lines.append(f"  #{w['issue']}: " + _fact_line("follow-up issues", w["follow_up_issues"]).strip()
                     + (f" ({', '.join('#' + x for x in w['refs'])})" if w["refs"] else ""))
    lines += ["", *_class3_lines(rep["class3"])]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="one row per process mechanism: catch, cost, or the writer it lacks "
                                             "(read-only; it decides nothing)",
                                 epilog='Attribution reads current plans, ignore rules and gate code; historical identity is best-effort and every row is a decision input, never a certificate.')
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--decisions", action="store_true", help="the Markdown decision list, numbers only")
    ap.add_argument("--days", type=int, default=DAYS, help=f"the gate-event and refusal window (default {DAYS})")
    ap.add_argument("root", nargs="?", default=str(ROOT))
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("--days must be at least 1")
    try:
        rep = report(Path(args.root).resolve(), days=args.days)
    except RegistryError as exc:
        print(f"mechanisms: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep, indent=2, default=_plain, ensure_ascii=False))
    elif args.decisions:
        print(decisions(rep))
    else:
        print(text(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
