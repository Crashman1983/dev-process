"""Owner-example holds evaluated against committed trees."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shlex
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from itertools import chain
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


class Hold(NamedTuple):
    work: str
    issue: int | None
    reason: str


class MissingPin(NamedTuple):
    work: str
    head: str
    reason: str
    round: int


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
    missing_heads: tuple[str, ...] = ()


def record_path(work: str) -> str:
    if work in ("", ".", "..") or any(c in work for c in "/\\\0\n\r"):
        raise ValueError(f"invalid work id {work!r}")
    return f"{RECORDS}/{work}.json"


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate confirmation field")
    return row


def missing_pin_record_path(work: str, head: str) -> str:
    if (not isinstance(work, str) or not work or "\0" in work or any(c.isspace() for c in work)
            or not isinstance(head, str) or not review.GIT_SHA.fullmatch(head)):
        raise ValueError("a work id and full pin head are required")
    name = hashlib.sha256(f"{work}\0{head}".encode()).hexdigest()[:16]
    return f"{RECORDS}/missing-{name}.json"


def missing_pin_digest(work: str, head: str) -> str:
    return hashlib.sha256(f"pin\0{work}\0{head}".encode()).hexdigest()


def _read_record(data: bytes) -> dict:
    try:
        row = json.loads(data, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        return {}
    return row if isinstance(row, dict) else {}


def _valid_example_record(row: dict, work: str) -> bool:
    fields = {"work", "issue", "risk", "digest", "confirmed_at", "via"}
    try:
        if row.get("work") != work or set(row) - {"risk_override"} != fields:
            return False
        issue = row["issue"]
        if issue is not None and (type(issue) is not int or issue < 1):
            return False
        when = dt.datetime.fromisoformat(row["confirmed_at"])
        if (row["risk"] not in RISKS[1:] or not re.fullmatch(r"[a-f0-9]{64}", row["digest"])
                or when.utcoffset() is None or not isinstance(row["via"], str) or not row["via"].strip()
                or type(row.get("risk_override", False)) is not bool):
            return False
        return True
    except (ValueError, KeyError, TypeError, RecursionError):
        return False


def valid_record(data: bytes, work: str) -> dict | None:
    row = _read_record(data)
    return row if _valid_example_record(row, work) else None


def _valid_missing_pin_record(row: dict, path: str) -> bool:
    if set(row) != {"work", "pin_head", "digest", "confirmed_at", "via"}:
        return False
    work, head = row["work"], row["pin_head"]
    try:
        when = dt.datetime.fromisoformat(row["confirmed_at"])
        return (missing_pin_record_path(work, head) == path
                and row["digest"] == missing_pin_digest(work, head)
                and when.utcoffset() is not None
                and isinstance(row["via"], str) and bool(row["via"].strip()))
    except (ValueError, TypeError):
        return False


def valid_confirmation(data: bytes, path: str) -> dict | None:
    """Validate either confirmation format against the exact committed path."""
    row = _read_record(data)
    if "pin_head" in row:
        return row if _valid_missing_pin_record(row, path) else None
    work = row.get("work")
    try:
        if isinstance(work, str) and record_path(work) == path and _valid_example_record(row, work):
            return row
    except ValueError:
        pass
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


@lru_cache(maxsize=8192)
def _parse_blob(text: str) -> Plan:
    # Only the stem and location depend on the path. Identical texts can
    # occur under several names, including active and archived copies.
    return parse_plan("", text)


def _parsed_blob(rel: str, text: str) -> Plan:
    return replace(_parse_blob(text), rel=rel, work=review.plan_stem(rel))


def _entries(root: Path, sha: str, *homes: str) -> dict[str, tuple[str, str]]:
    raw = review._git_pure(root, (sha,), "ls-tree", "-r", "-z", sha, "--", *(homes or HOMES))
    if raw is None:
        raise ValueError(f"cannot list plans at {sha}")
    entries = {}
    for item in raw.split(b"\0"):
        meta, tab, path = item.partition(b"\t")
        if tab:
            mode, _, oid = meta.decode().split()
            entries[path.decode("utf-8", errors="surrogateescape")] = (mode, oid)
    return entries


def _plan_files(root: Path, entries: dict[str, tuple[str, str]]
                ) -> tuple[dict[str, Plan], dict[str, frozenset[str]]]:
    plans = {}
    unreadable = {}
    paths = {p: entry for p, entry in entries.items() if _is_plan(p)}
    oids = list(dict.fromkeys(oid for mode, oid in paths.values() if mode in REGULAR))
    try:
        blobs = review._blob_texts(root, oids)
    except review.GitReadError:
        # A missing object can break the batch. Isolate that failure so it
        # cannot hide a readable match or poison an unrelated work.
        blobs = {}
        for oid in oids:
            try:
                blobs.update(review._blob_texts(root, [oid]))
            except review.GitReadError:
                continue
    for rel, (mode, oid) in paths.items():
        raw = blobs.get(oid) if mode in REGULAR else None
        if raw is None or "\ufffd" in raw or "\0" in raw:
            # Recognize an intact issue identifier even when other text is
            # unreadable. Such a blob can hold, but never supplies a plan.
            stem = review.plan_stem(rel)
            ids = review._plan_work_ids(stem, review.readable(raw), include_dedated=True) if raw else {
                stem, review.DATE_PREFIX.sub("", stem),
            }
            unreadable[rel] = frozenset(ids)
        else:
            plans[rel] = _parsed_blob(rel, raw)
    return plans, unreadable


def _plans_by_stem(files: dict[str, Plan], unreadable: dict[str, frozenset[str]]
                   ) -> tuple[dict[str, Plan], list[Observation]]:
    plans = {}
    errors = [Observation(review.plan_stem(rel), None, "critical", "held", "plan-unreadable", True)
              for rel in unreadable]
    for plan in files.values():
        other = plans.get(plan.work)
        if other and other.text != plan.text and any(p.risk != "unset" for p in (plan, other)):
            errors.append(Observation(plan.work, plan.issue, "critical", "held", "plan-unreadable", True))
        plans[plan.work] = plan
    return plans, errors


def _plans(root: Path, entries: dict[str, tuple[str, str]]
           ) -> tuple[dict[str, Plan], list[Observation]]:
    return _plans_by_stem(*_plan_files(root, entries))


def find_plan(root: Path, tip: str, work: str) -> Plan:
    """Resolve an exact stem first and an alias only when it names one plan."""
    sha = review._commit_id(root, tip)
    if not sha:
        raise ValueError(f"cannot read {tip}")
    plans, errors = _plans(root, _entries(root, sha))
    matches = _matching_plans(plans, work)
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


def _range_versions(root: Path, tip: str, base: str, *, pin_history: bool = False
                    ) -> tuple[dict[str, set[tuple[str, str]]], dict[str, set[str]]]:
    # Keep versions introduced by the range, even if a later commit deleted
    # the review that pinned one of them.
    rename_args = ("--find-renames=50%", "-l0") if pin_history else ("--no-renames",)
    homes = (review.PLANS_ACTIVE, review.SPECS_DIR) if pin_history else HOMES
    raw = review._git_pure(root, (tip, base), "log", "--format=", "--raw", "--full-history", "--diff-merges=separate",
                           *rename_args, "--no-abbrev", "--no-color", "-z", f"{base}..{tip}", "--", *homes)
    if raw is None:
        raise ValueError("cannot read the plan-review history")
    versions = {}
    rename_sources: dict[str, set[str]] = {}
    items = iter(raw.split(b"\0"))
    for entry in items:
        if not entry:
            continue
        path = next(items).decode("utf-8", errors="surrogateescape")
        old_mode, mode, old_oid, oid, status = entry.decode().lstrip("\n:").split()
        if status.startswith("R"):
            source = path
            path = next(items).decode("utf-8", errors="surrogateescape")
            if _is_plan(source) and _is_plan(path) and old_mode in REGULAR and mode in REGULAR:
                # The pre-rename blob can be the source stem's only version in the scan.
                versions.setdefault(source, set()).add((old_mode, old_oid))
                rename_sources.setdefault(review.plan_stem(path), set()).add(review.plan_stem(source))
        if review.record_kind(path) not in review.RECORD_KINDS:
            continue
        found = versions.setdefault(path, set())
        if mode in REGULAR:
            found.add((mode, oid))
    return versions, rename_sources


def _history_plans(versions: dict[str, set[tuple[str, str]]], blobs: dict[str, str]) -> tuple[Plan, ...]:
    # NUL and replacement characters make an intermediate version unfit for risk parsing.
    return tuple(_parsed_blob(rel, blobs[oid])
                 for rel, entries in sorted(versions.items()) if _is_plan(rel)
                 for _, oid in sorted(entries) if "\ufffd" not in blobs[oid] and "\0" not in blobs[oid])


@lru_cache(maxsize=32)
def _pin_history(root: Path, head: str, base: str) -> tuple[tuple[Plan, ...], dict[str, set[str]]]:
    """Keep the plan history reachable through a pin after the incoming branch is rewritten."""
    versions, rename_sources = _range_versions(root, head, base, pin_history=True)
    oids = {oid for rel, entries in versions.items() if _is_plan(rel) for _, oid in entries}
    return _history_plans(versions, review._blob_texts(root, sorted(oids))), rename_sources


def _pinned_versions(root: Path, tree: str, base: str, pins: tuple[tuple[str, str, int], ...],
                     readable: dict[str, bool]) -> tuple[Plan, ...]:
    works_by_head: dict[str, set[str]] = {}
    for work, head, _ in pins:
        if readable[head] and head != tree:
            works_by_head.setdefault(head, set()).add(work)
    selected = []
    for head, works in sorted(works_by_head.items()):
        plans, rename_sources = _pin_history(root, head, base)
        keys = {review.work_key(work) for work in works}
        stems = works | {plan.work for plan in plans
                         if not keys.isdisjoint(review.work_key(alias) for alias in plan.ids)}
        # A same-diff delete and add can also be independent stories. Only
        # take sources paired by Git's rename detection with a matching stem.
        sources = {source for stem in stems for source in rename_sources.get(stem, ())}
        selected.extend(plan for plan in plans if plan.work in stems or plan.work in sources)
    return tuple(selected)


@lru_cache(maxsize=256)
def _range_at(root: Path, tree: str, base_sha: str):
    base = fork_point(root, base_sha, tree)
    if base == tree:
        return base, {}, (), {}
    versions, _ = _range_versions(root, tree, base)
    previous = _selected_entries(root, base, versions)
    baseline = {oid for mode, oid in previous.values() if mode in REGULAR}
    incoming = {oid for entries in versions.values() for _, oid in entries} - baseline
    plan_oids = {oid for rel, entries in versions.items() if _is_plan(rel) for _, oid in entries}
    review_oids = baseline | incoming if incoming else set()
    blobs = review._blob_texts(root, sorted(review_oids | plan_oids))

    def records(oids):
        return {review._record_identity(row): (row["work"][:-5], row["head"], int(row["round"]))
                for oid in sorted(oids)
                for _, row in review.parse_review_lines(blobs[oid])[0]
                if row["work"].endswith("-plan") and row.get("head")}

    inherited = records(baseline) if incoming else {}
    fresh = tuple(pin for key, pin in records(incoming).items() if key not in inherited)
    return base, versions, fresh, blobs


def _named_plan_paths(work: str) -> set[str]:
    if work in ("", ".", "..") or any(c in work for c in "/\\\0\n\r"):
        return set()
    return {f"{review.PLANS_ACTIVE}/{work}.md", f"{review.PLANS_ARCHIVE}/{work}.md",
            f"{review.SPECS_DIR}/{work}/{review.SPEC_PLAN}"}


def _matching_plans(plans: dict[str, Plan], work: str) -> list[Plan]:
    if work in plans:
        return [plans[work]]
    key = review.work_key(work)
    return [plan for plan in plans.values() if any(review.work_key(alias) == key for alias in plan.ids)]


@lru_cache(maxsize=32)
def _pinned_tree(root: Path, tree_id: str) -> tuple[dict[str, Plan], dict[str, frozenset[str]]]:
    return _plan_files(root, _entries(root, tree_id))


def _plan_tree_id(root: Path, head: str) -> str:
    raw = review._git_pure(root, (head,), "rev-parse", "--verify", f"{head}^{{tree}}")
    if not raw:
        raise ValueError(f"cannot resolve the plan tree at {head}")
    return raw.decode().strip()


def _pinned_candidates(root: Path, head: str, work: str, paths: set[str]) -> list[Plan]:
    key = review.work_key(work)

    def matches(ids):
        return any(review.work_key(alias) == key for alias in ids)

    def select(files, unreadable, *, exact):
        stems = {plan.work for plan in files.values()
                 if (plan.work == work if exact else matches(plan.ids))}
        stems.update(review.plan_stem(rel) for rel, ids in unreadable.items()
                     if (review.plan_stem(rel) == work if exact else matches(ids)))
        plans, errors = _plans_by_stem(
            {rel: plan for rel, plan in files.items() if plan.work in stems},
            {rel: ids for rel, ids in unreadable.items() if review.plan_stem(rel) in stems},
        )
        if errors:
            raise ValueError(f"unreadable plan for {work!r} at reviewed head {head}")
        return list(plans.values())

    local_paths = _named_plan_paths(work) | {path for path in paths if review.plan_stem(path) == work}
    files, unreadable = _plan_files(root, _selected_entries(root, head, local_paths))
    candidates = select(files, unreadable, exact=True)
    if candidates:
        # Archive subdirectories can also contain this exact stem. List only
        # plan paths here and read only additional copies of the named plan.
        copies = {rel: entry for rel, entry in _entries(root, head, review.PLANS_ACTIVE).items()
                  if rel not in local_paths and review.plan_stem(rel) == work}
        if copies:
            archived, bad_copies = _plan_files(root, copies)
            return select(files | archived, unreadable | bad_copies, exact=True)
        return candidates
    files, unreadable = _pinned_tree(root, _plan_tree_id(root, head))
    return select(files, unreadable, exact=True) or select(files, unreadable, exact=False)


def _reviewed_plans(root: Path, pins: tuple[tuple[str, str, int], ...], readable: dict[str, bool],
                    paths: set[str]) -> tuple[dict[str, Plan], list[MissingPin]]:
    latest: dict[str, tuple[int, Plan]] = {}
    missing: dict[tuple[str, str], MissingPin] = {}
    for work, head, round_number in pins:
        candidates = []
        reason = "review-head-unreadable"
        if readable[head]:
            candidates = _pinned_candidates(root, head, work, paths)
            reason = "review-head-plan-missing"
        if not candidates:
            key = work, head
            if key not in missing or round_number > missing[key].round:
                missing[key] = MissingPin(work, head, reason, round_number)
        for plan in candidates:
            rank = (RISKS.index(plan.risk), round_number)
            old = latest.get(plan.work)
            if old is None or rank > (RISKS.index(old[1].risk), old[0]):
                latest[plan.work] = (round_number, plan)
    return {work: plan for work, (_, plan) in latest.items()}, list(missing.values())


def _filter_missing_plans(root: Path, base: str, readability: tuple[tuple[str, bool], ...],
                          history: tuple[Plan, ...], missing: list[MissingPin]) -> list[MissingPin]:
    works = {pin.work for pin in missing if pin.reason == "review-head-plan-missing"}
    if not works:
        return missing
    keys = {review.work_key(work) for work in works}
    trees = {_plan_tree_id(root, head) for head in {base, *(head for head, readable in readability if readable)}}
    committed = chain.from_iterable(_pinned_tree(root, tree)[0].values() for tree in sorted(trees))
    critical = set()
    aliases = {}
    for plan in chain(history, committed):
        if plan.risk == "critical" or not plan.valid_risk:
            critical.add(plan.work)
        for key in keys.intersection(review.work_key(alias) for alias in plan.ids):
            aliases.setdefault(key, set()).add(plan.work)

    # Carry risk from exact stems and from aliases across versions.
    qualifying = {work for work in works
                  if work in critical or not critical.isdisjoint(aliases.get(review.work_key(work), ()))}
    return [pin for pin in missing if pin.reason != "review-head-plan-missing" or pin.work in qualifying]


def _record(root: Path, entries: dict[str, tuple[str, str]], path: str) -> dict | None:
    mode, oid = entries.get(path, ("", ""))
    if mode != "100644":
        return None
    raw = review._git_bytes(root, "cat-file", "blob", oid)
    return None if raw is None else valid_confirmation(raw, path)


def missing_pin_args(work: str, head: str) -> list[str]:
    work_arg = [f"--work={work}"] if work.startswith("-") else ["--work", work]
    return ["confirm", "--missing-pin", head, *work_arg]


def _missing_record_path(pin: MissingPin) -> str | None:
    try:
        return missing_pin_record_path(pin.work, pin.head)
    except ValueError:
        return None


def _pin_acknowledged(root: Path, entries: dict[str, tuple[str, str]], pin: MissingPin) -> bool:
    path = _missing_record_path(pin)
    if path is None:
        return False
    row = _record(root, entries, path)
    return row is not None and (row["work"], row.get("pin_head")) == (pin.work, pin.head)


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
def _inspect_at(root: Path, tree: str, base_sha: str, readability: tuple[tuple[str, bool], ...]
                ) -> tuple[tuple[Observation, ...], tuple[MissingPin, ...]]:
    base, versions, pins, blobs = _range_at(root, tree, base_sha)
    history = _history_plans(versions, blobs)
    paths = {path for path in versions if _is_plan(path)}
    paths.update(path for plan in history for path in _named_plan_paths(plan.work))
    tree_plans = _selected_entries(root, tree, paths)
    base_plans = _selected_entries(root, base, paths)
    current, errors = _plans(root, tree_plans)
    previous, bad_base = _plans(root, base_plans)
    if errors or bad_base:
        return tuple(dict.fromkeys([*errors, *bad_base])), ()
    readable = dict(readability)
    reviewed, missing = _reviewed_plans(root, pins, readable, paths)
    pinned_history = _pinned_versions(root, tree, base, pins, readable)
    history += pinned_history
    missing = _filter_missing_plans(root, base, readability, history, missing)
    extra = {path for work, past in reviewed.items() for path in {past.rel, *_named_plan_paths(work)}} - paths
    # For stems newly found in pin history, read their actual base and tip plans.
    # Existing stems keep their path resolution and take the additional risk floor.
    known_stems = {review.plan_stem(path) for path in paths | extra}
    extra.update(path for plan in pinned_history if plan.work not in known_stems
                 for path in {plan.rel, *_named_plan_paths(plan.work)})
    if extra:
        tree_extra = _selected_entries(root, tree, extra)
        base_extra = _selected_entries(root, base, extra)
        tree_plans.update(tree_extra)
        base_plans.update(base_extra)
        current, errors = _plans(root, tree_plans)
        previous, bad_base = _plans(root, base_plans)
        if errors or bad_base:
            return tuple(dict.fromkeys([*errors, *bad_base])), ()
    changed = {review.plan_stem(path) for path in paths | extra
               if tree_plans.get(path) != base_plans.get(path)}
    historical: dict[str, Plan] = {}
    for plan in history:
        older = historical.get(plan.work)
        if older is None or RISKS.index(plan.risk) > RISKS.index(older.risk):
            historical[plan.work] = plan
    receipt_paths = {record_path(work) for work in current}
    receipt_paths.update(path for pin in missing if (path := _missing_record_path(pin)) is not None)
    receipts = _selected_entries(root, tree, receipt_paths)
    pins_by_work: dict[str, list[MissingPin]] = {}
    for pin in missing:
        pins_by_work.setdefault(pin.work, []).append(pin)

    result = []
    for work in sorted(current.keys() | previous.keys() | reviewed.keys() | historical.keys() | pins_by_work.keys()):
        plan = current.get(work)
        candidates = [p for p in (plan, previous.get(work), reviewed.get(work), historical.get(work))
                    if p is not None]
        risk = riskiest(*(p.risk for p in candidates))
        shown = candidates[0] if candidates else None
        issue = shown.issue if shown else None
        examples = shown.examples if shown else ()
        unresolved = [pin for pin in pins_by_work.get(work, ()) if not _pin_acknowledged(root, receipts, pin)]
        if unresolved:
            unreadable = any(pin.reason == "review-head-unreadable" for pin in unresolved)
            reason = "review-head-unreadable" if unreadable else "review-head-plan-missing"
            heads = tuple(sorted(pin.head for pin in unresolved))
            commands = (shlex.join(["owner_questions.py", *missing_pin_args(work, head)]) for head in heads)
            result.append(Observation(work, issue, "critical", "held", reason, work in changed,
                                      detail="; ".join(commands), missing_heads=heads))
            continue
        record = _record(root, receipts, record_path(plan.work)) if plan is not None else None
        if record is not None and "pin_head" in record:
            record = None
        risk, reason, confirmed = _reason(root, tree, base, plan, risk, record)
        if plan is None and risk not in ("critical", "elevated"):
            if work in pins_by_work:
                result.append(Observation(work, issue, risk, "clear", "", work in changed, confirmed=True))
            continue
        outcome = ("held" if risk == "critical" else "would-hold") if reason else "clear"
        detail = ""
        if reason == "plan-deleted":
            detail = "restore the plan with a lowered risk: line, then confirm --risk with owner examples"
        elif reason == "downgrade-unconfirmed":
            detail = "run confirm --risk with owner examples"
            if plan.risk == "unset":
                detail = f"commit a risk: line, then {detail}"
        result.append(Observation(work, issue, risk, outcome, reason, work in changed,
                                  examples, confirmed, detail))
    return tuple(result), tuple(missing)


def _evaluate(root: Path, tree_sha: str, base_sha: str) -> tuple[tuple[Observation, ...], tuple[MissingPin, ...]]:
    tree = review._commit_id(root, tree_sha)
    base = review._commit_id(root, base_sha)
    if not tree or not base:
        raise ValueError("cannot establish the hold's committed tree or base")
    _, _, pins, _ = _range_at(root, tree, base)
    # A missing object can be fetched or pruned without either branch ref moving.
    # Bypass the Git memo of successful commit-id lookups for these probes.
    readability = tuple((head, bool(review._git_bytes(root, "rev-parse", "--verify", "-q", f"{head}^{{commit}}")))
                        for head in sorted({head for _, head, _ in pins}))
    return _inspect_at(root, tree, base, readability)


def missing_pin(root: Path, tree: str, base: str, work: str, head: str) -> MissingPin:
    missing_pin_record_path(work, head)
    _, pins = _evaluate(root, tree, base)
    for pin in pins:
        if (pin.work, pin.head) == (work, head):
            return pin
    raise ValueError(f"pin {head} for {work} is no longer missing a reviewed plan")


def inspect(root: Path, tree_sha: str, base_sha: str) -> list[Observation]:
    """Assess changed plans and incoming review pins at a committed tree."""
    try:
        rows, _ = _evaluate(root, tree_sha, base_sha)
        return list(rows)
    except Exception as exc:  # noqa: BLE001 — any failed inspection must hold publication
        detail = f"{type(exc).__name__}: {exc}"
        return [Observation("(tree)", None, "critical", "held", "plan-unreadable", True, detail=detail)]


def status(root: Path, tree_sha: str, base_sha: str) -> list[Hold]:
    return [Hold(row.work, row.issue, row.reason) for row in inspect(root, tree_sha, base_sha)
            if row.outcome == "held"]


def blocker(row: Hold | Observation) -> str:
    detail = f" ({row.detail})" if isinstance(row, Observation) and row.detail else ""
    return f"critical hold: {row.work}: {row.reason}{detail}"
