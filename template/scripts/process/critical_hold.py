"""Owner-example holds evaluated against committed trees."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from pathlib import Path
from typing import NamedTuple

import check_review as review
from process_git import fork_point

PLAN_KINDS = (*review.PLAN_KINDS, "plan-archive")
HOMES = (review.PLANS_ACTIVE, review.SPECS_DIR, review.JOURNAL_DIR)
RISKS = ("unset", "low", "elevated", "critical")
RECORDS = review.CONFIRMATIONS_DIR
REGULAR = ("100644", "100755")
_RISK = re.compile(r"^\s*[-*]??\s*(\**)risk(\**)\s*:", re.IGNORECASE)
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_EXAMPLE = re.compile(r"^(?:[-*+]\s+)?(EX-[1-9][0-9]*):\s*(.+?)\s*→\s*(.+)$")
_PLACEHOLDER = re.compile(r"^(?:<[^>]+>|\[[^]]+\]|\.{3}|…|[-—]+|TODO\b.*|TBD\b.*|N/A)$", re.I)


@dataclass(frozen=True)
class Plan:
    work: str
    issue: int | None
    rel: str
    text: str
    risk: str
    risk_line: str
    examples: tuple[str, ...]
    valid_examples: bool
    valid_risk: bool
    issue_ids: frozenset[str]

    @property
    def digest(self) -> str:
        # An absent risk line is represented by an empty line.
        return hashlib.sha256("\n".join((self.work, self.risk_line, *self.examples)).encode()).hexdigest()

    @property
    def example_ids(self) -> tuple[str, ...]:
        return tuple(_EXAMPLE.fullmatch(line)[1] for line in self.examples) if self.valid_examples else ()

    @cached_property
    def ids(self) -> frozenset[str]:
        return self.issue_ids | {self.work, review.DATE_PREFIX.sub("", self.work)}


_PlanCache = dict[str, dict[str, Plan]]


class Hold(NamedTuple):
    work: str
    issue: int | None
    reason: str


class Observation(NamedTuple):
    work: str
    issue: int | None
    risk: str
    outcome: str
    reason: str
    changed: bool
    examples: tuple[str, ...] = ()
    confirmed: bool = False
    detail: str = ""


def record_path(work: str) -> str:
    if work in ("", ".", "..") or any(c in work for c in "/\\\0\n\r"):
        raise ValueError(f"invalid work id {work!r}")
    return f"{RECORDS}/{work}.json"


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate confirmation field")
    return row


def valid_record(data: bytes, work: str) -> dict | None:
    fields = {"work", "issue", "risk", "digest", "confirmed_at", "via"}
    try:
        row = json.loads(data, object_pairs_hook=_unique_keys)
        if (not isinstance(row, dict) or row.get("work") != work
                or set(row) - {"risk_override"} != fields):
            return None
        issue = row["issue"]
        if issue is not None and (type(issue) is not int or issue < 1):
            return None
        when = dt.datetime.fromisoformat(row["confirmed_at"])
        if (row["risk"] not in RISKS[1:] or not re.fullmatch(r"[a-f0-9]{64}", row["digest"])
                or when.utcoffset() is None or not isinstance(row["via"], str) or not row["via"].strip()
                or type(row.get("risk_override", False)) is not bool):
            return None
        return row
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def section(text: str, heading: str) -> tuple[str, ...]:
    """Visible lines inside exactly one level-two heading."""
    found = []
    current = None
    for line in text.splitlines():
        match = _HEADING.fullmatch(line)
        if match and len(match[1]) <= 2:
            current = [] if match[1] == "##" and match[2] == heading else None
            if current is not None:
                found.append(current)
        elif current is not None and line.strip():
            current.append(line.strip())
    return tuple(found[0]) if len(found) == 1 else ()


def _risk_header(text: str) -> tuple[str | None, str, bool]:
    lines = []
    values = set()
    for line in text.splitlines():
        if line.startswith("## "):
            break
        match = _RISK.match(line)
        if match:
            lines.append(line.rstrip())
            # Asterisks can close the key after its colon, as in **Risk:**.
            closing = "*" * (len(match[1]) - len(match[2]))
            values.add(line[match.end():].removeprefix(closing).strip())
    if not values:
        return None, "", True
    value = next(iter(values)) if len(values) == 1 else ""
    valid = value in RISKS[1:]
    return value if valid else "critical", "\n".join(lines), valid


def header_risk(text: str) -> str | None:
    """Return the risk from exactly one valid header declaration."""
    risk, declaration, valid = _risk_header(text)
    return risk if valid and "\n" not in declaration else None


def parse_plan(rel: str, text: str) -> Plan:
    risk, risk_line, valid_risk = _risk_header(text)
    plain = review.readable(text)
    examples = tuple(line for line in section(plain, "Owner examples")
                     if re.match(r"^(?:[-*+]\s+)?EX-", line, re.I))
    parsed = [_EXAMPLE.fullmatch(line) for line in examples]
    valid = (2 <= len(parsed) <= 3 and all(parsed)
             and len({m[1] for m in parsed}) == len(parsed)
             and len({" ".join(m[2].lower().split()) for m in parsed}) == len(parsed)
             and all(not _PLACEHOLDER.fullmatch(m[i].strip()) for m in parsed for i in (2, 3)))
    _slugs, issues = review.plan_report_keys(rel, text)
    issue_ids = review._plan_work_ids("", plain, include_dedated=False) - {""}
    return Plan(review.plan_stem(rel), issues[0][1] if len(issues) == 1 else None,
                rel, text, risk or "unset", risk_line, examples, valid, valid_risk, frozenset(issue_ids))


def _parsed_blob(rel: str, oid: str, text: str, cache: _PlanCache) -> Plan:
    copies = cache.setdefault(oid, {})
    if rel not in copies:
        if copies:
            # Identical blobs may be renamed or copied to work with a different stem.
            copies[rel] = replace(next(iter(copies.values())), rel=rel, work=review.plan_stem(rel))
        else:
            copies[rel] = parse_plan(rel, text)
    return copies[rel]


def _entries(root: Path, sha: str) -> dict[str, tuple[str, str]]:
    raw = review._git_pure(root, (sha,), "ls-tree", "-r", "-z", sha, "--", *HOMES, RECORDS)
    if raw is None:
        raise ValueError(f"cannot list plans at {sha}")
    entries = {}
    for item in raw.split(b"\0"):
        meta, tab, path = item.partition(b"\t")
        if tab:
            mode, _, oid = meta.decode().split()
            entries[path.decode("utf-8", errors="surrogateescape")] = (mode, oid)
    return entries


def _plans(root: Path, entries: dict[str, tuple[str, str]],
           cache: _PlanCache) -> tuple[dict[str, Plan], list[Observation]]:
    plans = {}
    errors = []
    paths = {p: entry for p, entry in entries.items() if _is_plan(p)}
    try:
        blobs = review._blob_texts(root, [oid for mode, oid in paths.values() if mode in REGULAR])
    except review.GitReadError:
        blobs = {}
    for rel, (mode, oid) in paths.items():
        raw = blobs.get(oid) if mode in REGULAR else None
        if raw is None or "\ufffd" in raw or "\0" in raw:
            errors.append(Observation(review.plan_stem(rel), None, "critical", "held", "plan-unreadable", True))
            continue
        plan = _parsed_blob(rel, oid, raw, cache)
        if plan.work in plans and plans[plan.work].text != plan.text:
            other = plans[plan.work]
            if any(p.risk != "unset" for p in (plan, other)):
                errors.append(Observation(plan.work, plan.issue, "critical", "held", "plan-unreadable", True))
        plans[plan.work] = plan
    return plans, errors


def find_plan(root: Path, tip: str, work: str) -> Plan:
    """Resolve an exact stem first and an alias only when it names one plan."""
    sha = review._commit_id(root, tip)
    if not sha:
        raise ValueError(f"cannot read {tip}")
    plans, errors = _plans(root, _entries(root, sha), {})
    matches = ([plans[work]] if work in plans else
               [p for p in plans.values() if review.work_key(work) in {review.work_key(i) for i in p.ids}])
    if len(matches) != 1 or errors:
        raise ValueError(f"work {work!r} is missing, ambiguous or unreadable at {sha[:12]}")
    return matches[0]


def _is_plan(path: str) -> bool:
    return (review.record_kind(path) in PLAN_KINDS
            and not Path(path).name.startswith(review.DESIGN_DOC_PREFIX))


def _selected_entries(root: Path, tree: str, paths) -> dict[str, tuple[str, str]]:
    entries = review._entries(root, tree, paths)
    if entries is None:
        raise ValueError(f"cannot read incoming paths at {tree}")
    return {path: tuple(entry.split(" ", 1)) for path, entry in entries.items()}


def _range_versions(root: Path, tip: str, base: str) -> dict[str, set[tuple[str, str]]]:
    # Keep versions introduced by the range, even if a later commit deleted
    # the review that pinned one of them.
    raw = review._git_pure(root, (tip, base), "log", "--format=", "--raw", "--full-history", "-m",
                           "--no-renames", "--no-abbrev", "--no-color", "-z",
                           f"{base}..{tip}", "--", *HOMES)
    if raw is None:
        raise ValueError("cannot read the plan-review history")
    versions = {}
    items = iter(raw.split(b"\0"))
    for entry in items:
        if not entry:
            continue
        path = next(items).decode("utf-8", errors="surrogateescape")
        if review.record_kind(path) not in review.RECORD_KINDS:
            continue
        _, mode, _, oid, _ = entry.decode().lstrip("\n:").split()
        found = versions.setdefault(path, set())
        if mode in REGULAR:
            found.add((mode, oid))
    return versions


def _plan_reviews(root: Path, versions: dict[str, set[tuple[str, str]]],
                  previous: dict[str, tuple[str, str]], cache: _PlanCache) -> tuple[list[dict], list[Plan]]:
    baseline = {oid for mode, oid in previous.values() if mode in REGULAR}
    incoming = {oid for entries in versions.values() for _, oid in entries} - baseline
    if not incoming:
        return [], []
    blobs = review._blob_texts(root, sorted(baseline | incoming))

    def records(oids):
        return {review._record_identity(row): row for oid in sorted(oids)
                for _, row in review.parse_review_lines(blobs[oid])[0]
                if row["work"].endswith("-plan") and row.get("head")}

    inherited = records(baseline)
    fresh = [row for key, row in records(incoming).items() if key not in inherited]
    history = [_parsed_blob(rel, oid, blobs[oid], cache)
               for rel, entries in sorted(versions.items()) if fresh and _is_plan(rel)
               for _, oid in sorted(entries) if "\ufffd" not in blobs[oid] and "\0" not in blobs[oid]]
    return fresh, history


def _named_plan_paths(work: str) -> set[str]:
    if work in ("", ".", "..") or any(c in work for c in "/\\\0\n\r"):
        return set()
    return {f"{review.PLANS_ACTIVE}/{work}.md", f"{review.PLANS_ARCHIVE}/{work}.md",
            f"{review.SPECS_DIR}/{work}/{review.SPEC_PLAN}"}


def _reviewed_plans(root: Path, tip: str, base: str, records: list[dict],
                    history: list[Plan], present: list[Plan], cache: _PlanCache) -> dict[str, Plan]:
    if not records:
        return {}
    raw = review._git_pure(root, (tip, base), "rev-list", f"{base}..{tip}")
    if raw is None:
        raise ValueError("cannot read commits in the hold range")
    incoming = set(raw.decode().split())
    paths_by_key = {}
    for plan in (*present, *history):
        paths = {plan.rel, *_named_plan_paths(plan.work)}
        for alias in plan.ids:
            paths_by_key.setdefault(review.work_key(alias), set()).update(paths)
    latest: dict[str, tuple[int, Plan]] = {}
    for row in records:
        work = row["work"][:-5]
        key = review.work_key(work)
        head = row["head"]
        paths = paths_by_key.get(key, set())
        if head in incoming:
            paths = paths | _named_plan_paths(work)
        if not paths:
            continue
        if review._commit_id(root, head):
            # The REVIEW line is reachable from the tip. Its referenced object
            # can predate a rebase. Read work identity at that reviewed tree.
            plans, errors = _plans(root, _selected_entries(root, head, paths), cache)
            if errors:
                raise ValueError(f"unreadable plan at reviewed head {head}")
            versions = list(plans.values())
        else:
            # When the old object is absent, keep the risk still visible in
            # the replayed versions of that work.
            versions = history
        exact = [plan for plan in versions if plan.work == work]
        candidates = exact or [plan for plan in versions if key in {review.work_key(i) for i in plan.ids}]
        for plan in candidates:
            # The highest risk any reviewed round saw wins, not the latest round:
            # a later round that reads a lower risk is a downgrade and needs the
            # owner's `confirm --risk` (downstream #3312 plan review).
            rank = (RISKS.index(plan.risk), int(row["round"]))
            old = latest.get(plan.work)
            if old is None or rank > (RISKS.index(old[1].risk), old[0]):
                latest[plan.work] = (rank[1], plan)
    return {work: plan for work, (_, plan) in latest.items()}


def _record(root: Path, entries: dict[str, tuple[str, str]], plan: Plan) -> dict | None:
    mode, oid = entries.get(record_path(plan.work), ("", ""))
    if mode != "100644":
        return None
    raw = review._git_bytes(root, "cat-file", "blob", oid)
    return None if raw is None else valid_record(raw, plan.work)


def _reason(root: Path, tree: str, base: str, plan: Plan | None,
            risk: str, row: dict | None) -> tuple[str, str, bool]:
    if plan is None:
        return risk, "plan-deleted", False
    current = plan.risk
    digest_matches = row is not None and row["digest"] == plan.digest and row["issue"] == plan.issue
    if digest_matches and row.get("risk_override") and plan.valid_risk and row["risk"] == current:
        risk = current
    bound = digest_matches and plan.valid_risk and row["risk"] == risk
    if risk not in ("elevated", "critical"):
        return risk, "", bound
    if RISKS.index(current) < RISKS.index(risk):
        return risk, "downgrade-unconfirmed", False
    if row is None:
        return risk, "unconfirmed", False
    if not bound:
        return risk, "digest-changed", False
    if not plan.valid_examples:
        return risk, "ex-unmapped", False
    # The evidence and provenance readers share the seal and strike rules.
    from attest_evidence import _regular_blob_at, review_policy, unproven_examples

    policy, problem = review_policy(root, base)
    if problem or unproven_examples(plan.rel, plan.work, plan.text, plan.example_ids,
                                    read=lambda rel: _regular_blob_at(root, tree, rel), rules=policy):
        return risk, "ex-unmapped", False
    return risk, "", True


def riskiest(*values: str) -> str:
    return max(values, key=RISKS.index, default="unset")


@lru_cache(maxsize=256)
def _inspect_at(root: Path, tree: str, base_sha: str) -> tuple[Observation, ...]:
    base = fork_point(root, base_sha, tree)
    if base == tree:
        return ()
    versions = _range_versions(root, tree, base)
    base_entries = _selected_entries(root, base, versions)
    paths = {path for path in versions if _is_plan(path)}
    tree_entries = _selected_entries(root, tree, paths)
    changed = {path for path in paths if tree_entries.get(path) != base_entries.get(path)}
    cache: _PlanCache = {}
    current, errors = _plans(root, {path: tree_entries[path] for path in changed & tree_entries.keys()}, cache)
    previous, bad_base = _plans(root, {path: base_entries[path] for path in changed & base_entries.keys()}, cache)
    if errors or bad_base:
        return tuple(dict.fromkeys([*errors, *bad_base]))
    records, history = _plan_reviews(root, versions, base_entries, cache)
    reviewed = _reviewed_plans(root, tree, base, records, history, [*current.values(), *previous.values()], cache)
    extra = {path for work, past in reviewed.items() if work not in current
             for path in {past.rel, *_named_plan_paths(work)}} - changed
    still_present, errors = _plans(root, _selected_entries(root, tree, extra), cache)
    if errors:
        return tuple(errors)
    current.update({work: plan for work, plan in still_present.items() if work in reviewed})
    receipts = _selected_entries(root, tree, {record_path(work) for work in current})

    result = []
    for work in sorted(current.keys() | previous.keys() | reviewed.keys()):
        plan, before, past = current.get(work), previous.get(work), reviewed.get(work)
        risk = riskiest(*(p.risk for p in (plan, before, past) if p is not None))
        record = _record(root, receipts, plan) if plan is not None else None
        risk, reason, confirmed = _reason(root, tree, base, plan, risk, record)
        if plan is None and risk not in ("critical", "elevated"):
            continue
        outcome = ("held" if risk == "critical" else "would-hold") if reason else "clear"
        shown = plan or before or past
        result.append(Observation(work, shown.issue, risk, outcome, reason, True, shown.examples, confirmed))
    return tuple(result)


def inspect(root: Path, tree_sha: str, base_sha: str) -> list[Observation]:
    """Assess changed plans and incoming review pins at a committed tree."""
    try:
        tree = review._commit_id(root, tree_sha)
        base = review._commit_id(root, base_sha)
        if not tree or not base:
            raise ValueError("cannot establish the hold's committed tree or base")
        return list(_inspect_at(root, tree, base))
    except Exception as exc:  # noqa: BLE001 — any failed inspection must hold publication
        detail = f"{type(exc).__name__}: {exc}"
        return [Observation("(tree)", None, "critical", "held", "plan-unreadable", True, detail=detail)]


def status(root: Path, tree_sha: str, base_sha: str) -> list[Hold]:
    return [Hold(row.work, row.issue, row.reason) for row in inspect(root, tree_sha, base_sha)
            if row.outcome == "held"]


def blocker(row: Hold | Observation) -> str:
    detail = f" ({row.detail})" if isinstance(row, Observation) and row.detail else ""
    return f"critical hold: {row.work}: {row.reason}{detail}"
