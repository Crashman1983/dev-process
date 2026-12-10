"""Owner-example holds evaluated against committed trees."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import NamedTuple

import check_review as review
from process_git import fork_point

PLAN_KINDS = (*review.PLAN_KINDS, "plan-archive")
HOMES = (review.PLANS_ACTIVE, review.SPECS_DIR, review.JOURNAL_DIR)
RISKS = ("unset", "low", "elevated", "critical")
RECORDS = review.CONFIRMATIONS_DIR
_RISK = re.compile(r"^(?:[-*+]\s+)?[*_]*risk[*_]*\s*:[*_]*\s*(.*?)$", re.I)
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_EXAMPLE = re.compile(r"^(?:[-*+]\s+)?(EX-[1-9][0-9]*):\s*(.+?)\s*→\s*(.+)$")
_PLACEHOLDER = re.compile(r"^(?:<[^>]+>|\[[^]]+\]|\.{3}|…|[-—]+|TODO\b.*|TBD\b.*|N/A)$", re.I)


class Plan(NamedTuple):
    work: str
    issue: int | None
    rel: str
    text: str
    risk: str
    risk_line: str
    examples: tuple[str, ...]
    valid_examples: bool

    @property
    def digest(self) -> str:
        # An absent risk line is represented by an empty line.
        return hashlib.sha256("\n".join((self.work, self.risk_line, *self.examples)).encode()).hexdigest()

    @property
    def valid_risk(self) -> bool:
        declared = _RISK.fullmatch(self.risk_line)
        return self.risk == "unset" or (declared is not None and declared[1].lower() == self.risk)

    @property
    def example_ids(self) -> tuple[str, ...]:
        return tuple(_EXAMPLE.fullmatch(line)[1] for line in self.examples) if self.valid_examples else ()

    @property
    def ids(self) -> set[str]:
        return review._plan_work_ids(self.work, review.readable(self.text), include_dedated=True)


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


def parse_plan(rel: str, text: str) -> Plan:
    plain = review.readable(text)
    risk_lines = [line.strip() for line in plain.splitlines() if _RISK.fullmatch(line.strip())]
    value = _RISK.fullmatch(risk_lines[0])[1].lower() if len(risk_lines) == 1 else ""
    risk = "unset" if not risk_lines else value if value in RISKS[1:] else "critical"
    # Preserve the actual visible declaration in the digest, including malformed duplicates.
    risk_line = "\n".join(risk_lines)
    examples = tuple(line for line in section(plain, "Owner examples")
                     if re.match(r"^(?:[-*+]\s+)?EX-", line, re.I))
    parsed = [_EXAMPLE.fullmatch(line) for line in examples]
    valid = (2 <= len(parsed) <= 3 and all(parsed)
             and len({m[1] for m in parsed}) == len(parsed)
             and len({" ".join(m[2].lower().split()) for m in parsed}) == len(parsed)
             and all(not _PLACEHOLDER.fullmatch(m[i].strip()) for m in parsed for i in (2, 3)))
    _slugs, issues = review.plan_report_keys(rel, text)
    return Plan(review.plan_stem(rel), issues[0][1] if len(issues) == 1 else None,
                rel, text, risk, risk_line, examples, valid)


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


def _plans(root: Path, entries: dict[str, tuple[str, str]]) -> tuple[dict[str, Plan], list[Observation]]:
    plans = {}
    errors = []
    regular = {"100644", "100755"}
    paths = {p: (mode, oid) for p, (mode, oid) in entries.items()
             if review.record_kind(p) in PLAN_KINDS and not Path(p).name.startswith(review.DESIGN_DOC_PREFIX)}
    try:
        blobs = review._blob_texts(root, [oid for mode, oid in paths.values() if mode in regular])
    except review.GitReadError:
        blobs = {}
    for rel, (mode, oid) in paths.items():
        raw = blobs.get(oid) if mode in regular else None
        if raw is None or "\ufffd" in raw or "\0" in raw:
            errors.append(Observation(review.plan_stem(rel), None, "critical", "held", "plan-unreadable", True))
            continue
        plan = parse_plan(rel, raw)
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
    plans, errors = _plans(root, _entries(root, sha))
    matches = ([plans[work]] if work in plans else
               [p for p in plans.values() if review.work_key(work) in {review.work_key(i) for i in p.ids}])
    if len(matches) != 1 or errors:
        raise ValueError(f"work {work!r} is missing, ambiguous or unreadable at {sha[:12]}")
    return matches[0]


def _plan_reviews(root: Path, tip: str, base: str,
                  entries: dict[str, tuple[str, str]]) -> tuple[list[dict], list[Plan]]:
    # Read historical record blobs reachable on the branch as well as today's
    # records. Deleting the journal line cannot erase the reviewed risk.
    raw = review._git_pure(root, (tip, base), "log", "--format=", "--raw", "--full-history", "-m",
                           "--no-renames", "--no-abbrev", "-z", f"{base}..{tip}", "--", *HOMES)
    if raw is None:
        raise ValueError("cannot read the plan-review history")
    ids = {oid for rel, (mode, oid) in entries.items()
           if review.record_kind(rel) in review.RECORD_KINDS and mode in ("100644", "100755")}
    historical = set()
    items = iter(raw.split(b"\0"))
    for entry in items:
        if not entry:
            continue
        path = next(items, b"").decode("utf-8", errors="surrogateescape")
        if review.record_kind(path) not in review.RECORD_KINDS:
            continue
        for mode, oid in zip(entry.lstrip(b":").split()[:2], entry.split()[2:4]):
            if mode in (b"100644", b"100755"):
                sha = oid.decode()
                ids.add(sha)
                if (review.record_kind(path) in PLAN_KINDS
                        and not Path(path).name.startswith(review.DESIGN_DOC_PREFIX)):
                    historical.add((path, sha))
    blobs = review._blob_texts(root, sorted(ids))
    records = {}
    for text in blobs.values():
        for _, row in review.parse_review_lines(text)[0]:
            if row["work"].endswith("-plan") and row.get("head"):
                records[review._record_identity(row)] = row
    history = [parse_plan(rel, blobs[oid]) for rel, oid in sorted(historical)
               if "\ufffd" not in blobs[oid] and "\0" not in blobs[oid]]
    return list(records.values()), history


def _reviewed_plans(root: Path, records: list[dict], history: list[Plan],
                    present: list[Plan]) -> dict[str, Plan]:
    # Only current, base, and branch-history work can affect this range.
    # A historical review of a plan retired before the base is not incoming work.
    paths_by_key = {}
    for plan in (*present, *history):
        paths = {plan.rel}
        if review.record_kind(plan.rel) != "spec-plan":
            paths.update(f"{home}/{plan.work}.md" for home in (review.PLANS_ACTIVE, review.PLANS_ARCHIVE))
        for alias in plan.ids:
            paths_by_key.setdefault(review.work_key(alias), set()).update(paths)
    latest: dict[str, tuple[int, Plan]] = {}
    for row in records:
        work = row["work"][:-5]
        key = review.work_key(work)
        paths = paths_by_key.get(key)
        if not paths:
            continue
        head = row["head"]
        if review._commit_id(root, head):
            # The REVIEW line is reachable from the tip. Its referenced object
            # can predate a rebase. Read work identity at that reviewed tree.
            found = review._entries(root, head, paths)
            if found is None:
                raise ValueError(f"unreadable plan paths at reviewed head {head}")
            entries = {path: tuple(entry.split(" ", 1)) for path, entry in found.items()}
            plans, errors = _plans(root, entries)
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
            rank = (int(row["round"]), RISKS.index(plan.risk))
            old = latest.get(plan.work)
            if old is None or rank > (old[0], RISKS.index(old[1].risk)):
                latest[plan.work] = (rank[0], plan)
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


def inspect(root: Path, tree_sha: str, base_sha: str) -> list[Observation]:
    """Assess plans at the pinned tree, including deleted base or reviewed plans."""
    try:
        tree = review._commit_id(root, tree_sha)
        if not tree:
            raise ValueError("cannot establish the hold's committed tree")
        base = fork_point(root, base_sha, tree)
        entries = _entries(root, tree)
        current, errors = _plans(root, entries)
        base_entries = _entries(root, base)
        previous, bad_base = _plans(root, base_entries)
        if errors or bad_base:
            return list(dict.fromkeys([*errors, *bad_base]))
        records, history = _plan_reviews(root, tree, base, entries)
        reviewed = _reviewed_plans(root, records, history, [*current.values(), *previous.values()])
        result = []
        for work in sorted(current.keys() | previous.keys() | reviewed.keys()):
            plan, before, past = current.get(work), previous.get(work), reviewed.get(work)
            risk = riskiest(*(p.risk for p in (plan, before, past) if p is not None))
            record = _record(root, entries, plan) if plan is not None else None
            risk, reason, confirmed = _reason(root, tree, base, plan, risk, record)
            if plan is None and risk not in ("critical", "elevated"):
                continue
            outcome = ("held" if risk == "critical" else "would-hold") if reason else "clear"
            shown = plan or before or past
            sidecar = record_path(work)
            changed = plan != before or entries.get(sidecar) != base_entries.get(sidecar)
            result.append(Observation(work, shown.issue, risk, outcome, reason, changed, shown.examples, confirmed))
        return result
    except (ValueError, OSError, review.GitReadError, subprocess.SubprocessError) as exc:
        return [Observation("(tree)", None, "critical", "held", "plan-unreadable", True, detail=str(exc))]


def status(root: Path, tree_sha: str, base_sha: str) -> list[Hold]:
    return [Hold(row.work, row.issue, row.reason) for row in inspect(root, tree_sha, base_sha)
            if row.outcome == "held"]


def blocker(row: Hold | Observation) -> str:
    detail = f" ({row.detail})" if isinstance(row, Observation) and row.detail else ""
    return f"critical hold: {row.work}: {row.reason}{detail}"
