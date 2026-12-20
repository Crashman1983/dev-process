#!/usr/bin/env python3
"""review gate (core, always-on): make the review-independence attestation a
gated artifact instead of prose.

Review-before-merge is mandatory rule 7 — core, not an optional module — so this
gate always runs. It reads `REVIEW` attestation lines from the journal and
enforces what a language-agnostic CI gate honestly can:

  - HARD: a malformed `REVIEW ` line (grammar, enums, numeric fields) — a
    malformed attestation is silent loss.
  - HARD (independence arithmetic on a `verdict=pass`): a self-review
    (`non-implementing` absent) or a warm review (`bundle` absent) cannot clear
    Tier 2+; a Tier 3 pass must carry `cross-model` or the explicit
    `single-family` honesty flag.
  - HARD (presence, post-merge, opt-in by tier declaration): an archived plan
    declaring `tier: N` with N >= 2 that carries neither a clearing
    `verdict=pass` REVIEW nor an explicit `review-waived:` line.
  - HARD on the merge push only (presence, push-anchored): an ACTIVE plan
    declaring `tier: 3` that this push carries (its file is in the pushed
    range, or a pushed commit claims its issue via a closing trailer or a
    `(#N)` subject) without a clearing pass or waiver. Waiting for the
    archive step means the proof arrives after the merge it was meant to
    gate. "Merge push" is read from the environment (`PROCESS_PUSH_TARGETS`,
    or the pre-commit framework's `PRE_COMMIT_REMOTE_BRANCH`): hard when a
    target ref is main/master, the same findings as notes anywhere else —
    a gate that reds the wrong push gets bypassed, and a bypassed gate
    proves nothing.
  - HARD on the merge push only (standing block, any tier): the latest
    REVIEW of a work this push carries (highest round; an equal round goes
    to the block) is `verdict=block` — read from the commits of the pushed
    range, never the worktree. `--standing-block <sha>[:<remote_sha>]` runs
    this arm alone for a pre-push hook.
  - The reviewed range: a REVIEW names `base` and `head` (the bundle prints
    them in its `REVIEW_ARTIFACT` line, `attest.py` writes them). A full
    round's `base` is the fork point of its `head`; code after the reviewed
    head is unreviewed. Two SHAs name the reviewed change exactly — the
    diff digest older records carry (`diff=`) is read and ignored (template
    v2.53: it was a function of base and head, and its verification
    machinery was a source of defects of its own).

Lean pass: the former artifact-v1 mode (tree-empty certificate commits,
candidate-target binding, two attestation modes) is retired. A plan's
`review-binding:` line is reported as retired, never silently ignored.

It does NOT verify that the reviewer was truthfully a different agent or model —
the gate never sees the review runtime. That claim stays *attested*; the gate
only makes a weak, absent, or over-claiming attestation *block the merge* rather
than be weighed by a human. Presence is checked against archived plans (a plan is
archived on merge), so the gate never reds CI mid-development and offers a
named-exception escape (`review-waived:`) so it enforces without a footgun.

Pure stdlib. Owns the `REVIEW` grammar.
"""
from __future__ import annotations

import functools
import hashlib
import os
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from typing import NamedTuple
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
# GitReadError/GitUnavailable are re-exported: every gate catches them from here;
# process_git owns them so `fork_point` raises GitUnavailable without an import cycle (#430)
from process_git import (  # noqa: E402
    GitReadError,
    GitUnavailable,
    NoForkPoint,
    fork_point,
    git_environment,
    git_ignored,
    repo_probe,
    start_failure,
)
# how Markdown is read — fences, comments, headings (#443); re-exported: every record
# reader and gate imports these names from here
from markdown_read import (  # noqa: E402,F401
    _ASCII_PUNCT,
    _BLOCK_COMMENT,
    ODD_LINE_ENDS,
    HeadingRule,
    _closing_run,
    _inline_uncommented,
    _legacy_scan,
    _strict_scan,
    ambiguity_problem,
    fence_drift_problem,
    fenced_lines,
    headings,
    uncommented,
)
from template_update import ANSWERS  # noqa: E402
from template_verify import carried_base, update_paths, update_seen, verify  # noqa: E402

JOURNAL_DIR = ".process-work/journal"
PLANS_ACTIVE = ".process-work/plans"
PLANS_ARCHIVE = ".process-work/plans/archive"
SPECS_DIR = "specs"
SPEC_PLAN = "plan.md"
CONFIRMATIONS_DIR = "docs/process/confirmations"

# --- where the process records live: ONE owner ------------------------------
# REVIEW, ROOT-CAUSE and REFUTE lines are written into journal shards, into
# plans and into Spec Kit plans (`specs/<dir>/plan.md`, which never archive).
# Every tool that reads those records — this gate, attest.py (rounds, root
# causes), make_review_bundle.py (the REFUTE check and its delta pre-state) —
# asks here, so no tool can forget a home (observed downstream: the delta
# pre-state read only the plan folder, and an old REFUTE line in a Spec Kit
# plan passed as new).
RECORD_KINDS = ("journal", "plan", "plan-archive", "spec-plan")
PLAN_KINDS = ("plan", "spec-plan")  # plans under work: not archived


def record_kind(rel: str) -> str | None:
    """The record kind of a repo-relative posix path, None for any other file:
    `journal` (any shard under the journal), `plan` (an active plan, directly
    in the plan folder), `plan-archive` (a plan in a subfolder of it — the
    archive), `spec-plan` (`specs/<dir>/plan.md`)."""
    if not rel.endswith(".md"):
        return None
    if rel.startswith(JOURNAL_DIR + "/"):
        return "journal"
    if rel.startswith(PLANS_ACTIVE + "/"):
        return "plan" if "/" not in rel[len(PLANS_ACTIVE) + 1:] else "plan-archive"
    parts = rel.split("/")
    if len(parts) == 3 and parts[0] == SPECS_DIR and parts[2] == SPEC_PLAN:
        return "spec-plan"
    return None


# a branch named after its issue: `7`, `7-login`, `issue-7`, `feat/7-login` (the last
# segment decides) — never a date (`2026-09-30-login` is no issue 2026)
_BRANCH_ISSUE = re.compile(r"^(?:issue-)?([0-9]+)(?:-|$)")
_DATED_BRANCH = re.compile(r"^\d{4}-\d{2}-\d{2}(?:-|$)")


def branch_issue(branch: str) -> str | None:
    """The issue number a branch name leads with, or None — the one owner; the train,
    attest's journal shard and the merge guard ask it (refutation: two rules read
    `feat/7-login` and `7/x` differently)."""
    leaf = branch.rsplit("/", 1)[-1]
    if _DATED_BRANCH.match(leaf):
        return None
    m = _BRANCH_ISSUE.match(leaf)
    return m.group(1) if m else None


def plan_stem(rel: str) -> str:
    """A plan's name for work ids: the file stem, or the spec directory's name
    for a Spec Kit plan (every one of them is called plan.md)."""
    parts = rel.split("/")
    if record_kind(rel) == "spec-plan":
        return parts[1]
    return parts[-1][:-3] if parts[-1].endswith(".md") else parts[-1]


def record_files(root: Path, kinds: tuple[str, ...] = RECORD_KINDS, *,
                 journal_dir: Path | None = None) -> list[tuple[str, Path]]:
    """(repo-relative path, file) of every record file of `kinds` in the
    worktree, sorted per home. `journal_dir` overrides the journal's place
    (attest --journal-dir); its files keep their path relative to the root
    where they sit under it, else their absolute path."""
    out: list[tuple[str, Path]] = []

    def rel_of(f: Path) -> str:
        try:
            return f.relative_to(root).as_posix()
        except ValueError:
            return f.as_posix()

    if "journal" in kinds:
        jdir = journal_dir if journal_dir is not None else root / JOURNAL_DIR
        if jdir.is_dir():
            out += [(rel_of(f), f) for f in sorted(jdir.glob("**/*.md"))]
    pdir = root / PLANS_ACTIVE
    if pdir.is_dir() and ("plan" in kinds or "plan-archive" in kinds):
        for f in sorted(pdir.glob("**/*.md")):
            rel = f"{PLANS_ACTIVE}/{f.relative_to(pdir).as_posix()}"
            if record_kind(rel) in kinds:
                out.append((rel, f))
    sdir = root / SPECS_DIR
    if "spec-plan" in kinds and sdir.is_dir():
        out += [(f"{SPECS_DIR}/{f.parent.name}/{SPEC_PLAN}", f)
                for f in sorted(sdir.glob(f"*/{SPEC_PLAN}")) if f.is_file()]
    return out


def record_texts(root: Path, kinds: tuple[str, ...] = RECORD_KINDS, *,
                 ref: str | None = None,
                 journal_dir: Path | None = None) -> list[tuple[str, str]] | None:
    """(repo-relative path, text) of every record file of `kinds` — in the
    worktree, or at the git `ref`. None when git cannot tell (a missing ref,
    an unreadable blob): the caller must not read "no records" into that.
    Unreadable worktree files are skipped (the gate diagnoses them)."""
    if ref is None:
        out: list[tuple[str, str]] = []
        for rel, f in record_files(root, kinds, journal_dir=journal_dir):
            try:
                out.append((rel, f.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
        return out
    blobs = _record_blobs(root, kinds, ref)
    return None if blobs is None else [(rel, text) for rel, _sha, text in blobs]


def _record_blobs(root: Path, kinds: tuple[str, ...], ref: str) -> list[tuple[str, str, str]] | None:
    """(path, blob id, text) of every record file of `kinds` at `ref`: one `ls-tree`,
    the texts by blob id (`_blob_texts`, once per run — #398: every branch and every
    clearing pass read all plans anew). One object that is missing or no blob (a
    gitlink) makes the whole answer None, as one path left out would hide a record."""
    listing = _git_pure(root, (ref,), "ls-tree", "-r", "-z", ref, "--", JOURNAL_DIR, PLANS_ACTIVE, SPECS_DIR)
    if listing is None:
        return None
    entries: list[tuple[str, str]] = []
    for raw in listing.split(b"\0"):
        meta, tab, name = raw.partition(b"\t")
        rel = name.decode("utf-8", errors="surrogateescape")
        if not tab or record_kind(rel) not in kinds:
            continue
        parts = meta.split()
        if len(parts) != 3 or parts[1] != b"blob":
            return None
        entries.append((rel, parts[2].decode()))
    try:
        texts = _blob_texts(root, [sha for _rel, sha in entries])
    except GitReadError:
        return None
    return [(rel, sha, texts[sha]) for rel, sha in entries]

REQUIRED = {"work", "tier", "reviewer", "model", "independence", "verdict", "round"}
# the reviewed range — both or none (a partial claim is malformed)
ARTIFACT_FIELDS = {"base", "head"}
# legacy fields older records carry next to base/head: read, never required,
# never written (v2.52: a diff digest is a function of base and head — the
# SHAs already name the reviewed change; `mode=delta` marked a delta bundle)
LEGACY_FIELDS = {"diff", "mode"}
# optional artifact fields written by attest.py next to base/head (v2.106 P10.2:
# strict canonical diff digest surviving clean rebase + force-push)
OPTIONAL_ARTIFACT_FIELDS = {"patch", "phase"}
INDEP_TOKENS = {"bundle", "non-implementing", "cross-model", "single-family"}
VERDICTS = {"pass", "block"}
# tolerant of a leading list bullet and **bold**/_emphasis_ on the key, and of
# a trailing annotation — a bulleted `- tier: 3` must not escape the presence
# check (a false-green). This gate OWNS the plan-field grammar; the issue gate
# imports these matchers instead of keeping a copy in sync.
_LEAD = r"^\s*(?:[-*+]\s+)?[*_]*"
TIER_DECL = re.compile(_LEAD + r"tier[*_]*\s*:\s*[*_]*\s*(\d+)\b", re.IGNORECASE | re.MULTILINE)
ISSUE_DECL = re.compile(_LEAD + r"issue[*_]*\s*:\s*[*_]*\s*(\S+)", re.IGNORECASE | re.MULTILINE)
WAIVED = re.compile(_LEAD + r"review-waived[*_]*\s*:\s*\S", re.IGNORECASE | re.MULTILINE)
RETIRED_BINDING = re.compile(_LEAD + r"review-binding[*_]*\s*:", re.IGNORECASE | re.MULTILINE)
DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-")
# a waiver is an honest degradation — but a degradation without an owner
# becomes the new normal. The debt marker is an issue ref (#N) or a URL on
# the waiver line itself. Soft everywhere: the waiver stays valid, the
# missing owner is named. One owner for the notion; the speckit and issues
# gates import this instead of keeping copies.
_WAIVER_DEBT = re.compile(r"#\d+|https?://")


def waiver_debt_notes(rel: str, text: str, pattern: re.Pattern[str],
                      label: str) -> list[str]:
    """One note per waiver line that names no issue/URL owner. A plan that
    declares its tracking issue (`issue: #N`) already has an owner — the
    waiver is recorded where the work is tracked — so only waivers in
    plans without ANY issue anchor are flagged."""
    if any(parse_issue_ref(m.group(1)) or m.group(1).isdigit()
           for m in ISSUE_DECL.finditer(text)):
        return []
    notes = []
    for line in text.splitlines():
        if pattern.search(line) and not _WAIVER_DEBT.search(line):
            notes.append(f"{rel}: '{label}:' without an issue ref — a "
                         f"degradation is a debt with an owner; link #N (or a "
                         f"URL) on the waiver line, or declare the plan's "
                         f"'issue:' link")
    return notes
GIT_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
PATCH_DIGEST = re.compile(r"^[0-9a-f]{32}$")

# issue-ref grammar — owned here (core) so both this gate and the issue gate
# read the same shapes; only these count as issue declarations
_BARE = re.compile(r"^#(\d+)$")
_CROSS = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
_URL = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)$")


def parse_issue_ref(ref: str) -> tuple[str | None, int] | None:
    """(repo_or_None, number) for a well-formed ref, else None. repo is None
    only for the bare `#N` form, which resolves against the configured repo."""
    for pat, has_repo in ((_BARE, False), (_CROSS, True), (_URL, True)):
        m = pat.match(ref)
        if m:
            return (m.group(1), int(m.group(2))) if has_repo else (None, int(m.group(1)))
    return None


# a REVIEW record may be written as a Markdown bullet — `- REVIEW ...` must
# not silently vanish (audit: the natural journal form was invisible to both
# the parse and the malformed check)
_REVIEW_LINE = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*REVIEW(\s+.*|)$")


def _unfenced(text: str) -> str:
    """Text with fenced blocks (``` and ~~~, each closed by its own,
    length-aware marker) removed. A `tier:`/`issue:`/`review-waived:` line
    inside a fenced example is a quotation, not a declaration — the same
    discipline the journal parser applies to REVIEW lines."""
    return "\n".join(line for _i, line in fenced_lines(text)[0])


def _reads(line: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    """Does a gate read `line` through one of `patterns`? An `issue:` naming no issue
    (`issue: int` in quoted code) is none."""
    issue = ISSUE_DECL.search(line) if ISSUE_DECL in patterns else None
    if issue and not any(p.search(line) for p in patterns if p is not ISSUE_DECL):
        tok = ref_token(issue.group(1))
        return parse_issue_ref(tok) is not None or tok.isdigit()
    return any(p.search(line) for p in patterns)


def unclosed_fence_problem(text: str, patterns: tuple[re.Pattern[str], ...] | None = None
                           ) -> str | None:
    """A fence still open at end of file that swallows a line a gate reads — by default
    a blocking (`tier:`, `issue:`, `DECISION NEEDED`) or clearing (REVIEW, `review-waived:`,
    REFUTE) line; `patterns` names others — or None. The rest of the file would read as
    quoted and turn the gate off for it (#250)."""
    lines = text.splitlines()
    opened = _legacy_scan(lines)[1]
    if opened is None:
        return None
    gated = BLOCKING_LINES + CLEARING_LINES if patterns is None else patterns
    for i, line in enumerate(lines[opened + 1:], start=opened + 2):
        if _reads(line, gated):
            return (f"fence opened on line {opened + 1} never closes — line {i} and "
                    f"everything after it read as quoted; close the fence")
    return None


# A worker's open question to the owner: `DECISION NEEDED <date> <who>: …`
# (bold markers and a missing `who` are still a question). Answered is the line
# rewritten to `DECISION`, struck through, or marked `(answered …)` anywhere
# before its colon — downstream, workers marked answered questions in place,
# and a marker after the date read as still open: three finished branches
# would have dropped out of the train over its position.
DECISION_NEEDED = re.compile(
    r"^\s*(?:[-*+]\s+)?[*_]*DECISION NEEDED[*_]*\s+(\d{4}-\d{2}-\d{2})(?:\s+([^:\n]+?))?\s*:\s*(.+?)\s*$",
    re.MULTILINE)
# the marker is a status, not a phrase: `(decided by owner)` still asks (refutation)
ANSWERED_MARK = re.compile(
    r"\((?:answered|resolved|decided|beantwortet|entschieden|erledigt)"
    r"(?=\s*[),;]|\s+(?:below|above|unten|oben|see|siehe|s\.\s*u\.|→|->|\d{4}-\d{2}-\d{2}))",
    re.IGNORECASE)


# The record lines a plan carries — one owner, read through `readable`:
# at most three spaces of indent (four is a code block), any list marker, a
# work id that is not the brief's placeholder, a round and what was found. A
# bare `REFUTE work=x` or a line in backticks is a mention, not a record
# (downstream review: both switched the refute warning off); the brief's
# `<cause>` placeholder, a TODO or an ellipsis is a template, not a cause
# (downstream refute: a fenced, a commented and a placeholder line each
# passed). make_review_bundle reads REFUTE lines and attest ROOT-CAUSE lines
# through these.
_RECORD_LEAD = r"^ {0,3}(?:(?:[-*+]|\d+[.)])[ \t]+(?:\[[xX]\][ \t]+)?)?"
# a record's text or reason that is a template, not a call: a bare `todo` in any case, an
# uppercase `TODO` as before — a word like `Todo-list` is prose (v2.77)
PLACEHOLDER = r"(?!<|TODO\b|(?i:todo)(?![\w-])|…|\.\.\.)"
REFUTE_LINE = re.compile(
    _RECORD_LEAD + r"REFUTE[ \t]+work=(?P<work>(?!<)(?!TODO\b)[\w#./-]+)"
    r"[ \t]+round=(?P<round>\d+):[ \t]*(?P<text>" + PLACEHOLDER + r"\S.*)$",
    re.MULTILINE)
# the lines an unclosed fence must not swallow unreported (`unclosed_fence_problem`)
BLOCKING_LINES = (TIER_DECL, ISSUE_DECL, DECISION_NEEDED)
CLEARING_LINES = (WAIVED, _REVIEW_LINE, REFUTE_LINE)
ROOT_CAUSE_LINE = re.compile(
    _RECORD_LEAD + r"ROOT-CAUSE[ \t]+"
    r"work=(?P<work>(?!<)(?!TODO\b)\S+)[ \t]+round=(?P<round>\d+):[ \t]*(?P<text>" + PLACEHOLDER + r"\S.*)$",
    re.MULTILINE)
# mandatory rule 4 per blocked round after the first (v2.77, required_records `replan`):
# `REPLAN work=<id> round=<r>: increment|rebuild — <why>` in the plan. The brief's
# `increment|rebuild` is a template, not a call, and so is a placeholder reason
REPLAN_LINE = re.compile(
    _RECORD_LEAD + r"REPLAN[ \t]+work=(?P<work>(?!<)(?!TODO\b)[\w#./-]+)[ \t]+round=(?P<round>\d+):"
    r"[ \t]*(?P<mode>increment|rebuild)(?![\w|/-])[ \t]*(?:—|–|--?|:)[ \t]*"
    r"(?P<text>" + PLACEHOLDER + r"\S.*)$",
    re.MULTILINE)
# the separator of a ROOT-CAUSE line's segments: `<cause> — sites: <sites> — <tests>`
_SEGMENT = " — "


def root_cause_parts(text: str) -> tuple[str, str | None, str]:
    """(cause, sites, tests) of a ROOT-CAUSE line's text (`ROOT_CAUSE_LINE`'s `text`).
    `sites` is the first segment that starts with `sites:` in any case — None without one
    (an older line: `<cause> — <tests>`), `none` for a round without a code defect. ` — `
    is the only separator (`red_evidence --sites` writes none inside the sites). `tests`
    is every segment after it joined again, read by `attest_evidence.claimed_tests` — a
    test title may hold ` — ` itself; after `sites: none` it is the reason."""
    segments = text.strip().split(_SEGMENT)
    at = next((i for i, s in enumerate(segments) if s.strip().lower().startswith("sites:")), None)
    if at is None or at == 0:
        return segments[0].strip(), None, ""
    sites = segments[at].strip()[len("sites:"):].strip()
    return _SEGMENT.join(segments[:at]).strip(), sites, _SEGMENT.join(segments[at + 1:]).strip()
# a dated answer to the owner's question (an open `DECISION NEEDED` is none)
DECISION_LINE = re.compile(_RECORD_LEAD + r"[*_]*DECISION[*_]*[ \t]+\d{4}-\d{2}-\d{2}\b\S*[ \t]*\S")
# the owner's own word, as the decisions ledger records it (`DECISION <date> owner: …`)
# — what a `review-waived:` line stands on (required_records, #282)
OWNER_DECISION = re.compile(_RECORD_LEAD + r"[*_]*DECISION[*_]*[ \t]+\d{4}-\d{2}-\d{2}[ \t]+owner\b",
                            re.MULTILINE)
# an owner line that answers one question (`owner_questions.py veto|answer`, ` — q=<id>`): it
# answers that question only and backs no cap, waiver or owner decision (read anywhere: fail closed)
OWNER_Q = re.compile(r"\sq=[0-9a-f]{10}\b")


def genuine_owner_line(line: str) -> bool:
    """Is `line` the owner's own word — an owner DECISION that is no question-id line?"""
    return bool(OWNER_DECISION.match(line)) and not OWNER_Q.search(line)


# an owner's override written by `attest.py --exception`: `REVIEW-EXCEPTION work=<id> round=<r>: …`
REVIEW_EXCEPTION_LINE = re.compile(
    _RECORD_LEAD + r"REVIEW-EXCEPTION[ \t]+work=(?P<work>(?!<)(?!TODO\b)[^\s:]+)[ \t]+round=(?P<round>\d+):",
    re.MULTILINE)
_CAP_TAG = re.compile(r"\bround-cap\b", re.IGNORECASE)
_CAP_EXPLICIT_WORK = re.compile(r"\bwork=(?P<work>[^\s,;()]+)")
_CAP_ISSUE_REF = re.compile(r"(?<![\w/])#(?P<num>\d+)\b")


def review_exceptions(texts: list[str]) -> set[tuple[str, int]]:
    """(_verdict_key(work), round) of every REVIEW-EXCEPTION line in `texts` (readable)."""
    out: set[tuple[str, int]] = set()
    for text in texts:
        for m in REVIEW_EXCEPTION_LINE.finditer(readable(text)):
            out.add((_verdict_key(m.group("work")), int(m.group("round"))))
    return out


def has_cap_owner_decision(texts: list[str], work_ids: set[str]) -> bool:
    """True when `texts` carries a dated `DECISION <date> owner:` line bound to the round cap
    and to one of `work_ids` (`round-cap` + `work=<id>`, or bare `#<N>` when no explicit
    `work=` appears on the line, readable). General planning decisions (`D0`–`D3`) and a
    stray `#<N>` in the rationale of another work's `work=other` line do not match (#449)."""
    want = {work_key(w) for w in work_ids if w}
    if not want:
        return False
    for text in texts:
        for line in readable(text).splitlines():
            if not (genuine_owner_line(line) and _CAP_TAG.search(line)):
                continue
            explicit = [m.group("work").rstrip(".,;:)`'\"") for m in _CAP_EXPLICIT_WORK.finditer(line)]
            tokens = explicit if explicit else [m.group("num") for m in _CAP_ISSUE_REF.finditer(line)]
            for token in tokens:
                if token and work_key(token) in want:
                    return True
    return False


# a reasoned way past one evidence rule of attest.py (#225, attest_evidence.py):
# `skipped <kind> work=<id>: <reason>` — a record like REFUTE, so one appended
# after the plan rides the attestation as REFUTE lines do (`records_only`);
# `codex-review` is the older spelling of `cross-model`
SKIP_KINDS = ("cross-model", "codex-review", "refute", "plan-review", "ac-trace", "root-cause",
              "replan", "class-test")
SKIP_LINE = re.compile(
    _RECORD_LEAD + r"skipped[ \t]+(?P<kind>" + "|".join(SKIP_KINDS) + r")[ \t]+"
    r"work=(?P<work>(?!<)(?!TODO\b)[^\s:]+):[ \t]*(?P<reason>" + PLACEHOLDER + r"\S.*?)[ \t]*$",
    re.MULTILINE)


def _record_line(line: str) -> bool:
    """Is this one line a record — REFUTE, ROOT-CAUSE, REPLAN, a well-formed REVIEW
    line, a dated DECISION or an evidence skip — at most three spaces in (more, or a tab, is a
    code block, refute #199)?"""
    if REFUTE_LINE.match(line) or ROOT_CAUSE_LINE.match(line) or REPLAN_LINE.match(line) \
            or DECISION_LINE.match(line) or SKIP_LINE.match(line):
        return True
    if not re.match(r" {0,3}\S", line):
        return False
    records, errors = parse_review_lines(line)
    return bool(records) and not errors


# what `splitlines` reads as a line end and Markdown does not — markdown_read owns it
_ODD_LINE_ENDS = ODD_LINE_ENDS
_QUESTION = re.compile(r"[*_]*DECISION NEEDED\b")


def _answer_in_place(question: str, answer: str) -> bool:
    """Is `answer` the open `question` line answered where it stands: the same
    prefix (indent, list marker) up to the question, then a dated DECISION?
    The line stays the block it was — a list item stays that item."""
    m = _QUESTION.search(question) if DECISION_NEEDED.match(question) else None
    if m is None:
        return False
    prefix = question[:m.start()]
    # no inline HTML and no table cell (refute: `<details>` folded the rest of
    # the plan away, a `|` made a reviewed table row drop a cell), no code
    # span reaching into the next line
    return answer.startswith(prefix) and bool(DECISION_LINE.match(answer)) \
        and bool(re.match(r"[*_]*DECISION[*_]*[ \t]+\d{4}-\d{2}-\d{2}", answer[len(prefix):])) \
        and not set(answer) & {"<", "|"} and answer.count("`") % 2 == 0


def records_only(before: str, after: str) -> bool:
    """Is `after` the plan `before` plus records, and nothing else? Two shapes
    count (#199): record lines — REFUTE, ROOT-CAUSE, REPLAN, REVIEW, a dated
    DECISION, an evidence skip (#225) —
    appended after the plan's last line, blank lines between them; and an open
    `DECISION NEEDED` line answered in place (`_answer_in_place`). Such lines
    ride the attestation commit after the reviewed head (`attest --with`,
    `--archive`); a Spec Kit plan is no bookkeeping, and they made its own
    pass stale. Anything else — prose, an edited, deleted or moved line, a
    record inserted inside the plan — is plan content: a decision added in the
    middle of a plan changes it, and a reviewer reads it.

    Rebuilt after four refute rounds (DECISION in #199): rules that judged an
    inserted record by the lines next to it kept letting a record regroup the
    Markdown around it (a setext underline, a lazy continuation, a paragraph
    split into a list whose item then opened a comment). At the end of the
    plan nothing follows that a record could regroup; in place, the answered
    line keeps its block. What renders must still match: an appended record a
    reader does not see as one (inside an unclosed fence or comment, indented
    as code) is content, and so is an answer with inline HTML, a table cell or
    an open code span; an appended record starts its own paragraph (a blank
    line before it). Known limit:
    emphasis an answer closes across lines is not rendered here."""
    import difflib
    if _ODD_LINE_ENDS.findall(before) != _ODD_LINE_ENDS.findall(after):
        return False
    a, b = before.splitlines(), after.splitlines()

    def blank(line: str) -> bool:
        return not line.strip(" \t")  # U+00A0 is text to a renderer

    added: list[str] = []
    answered: list[str] = []
    # the plan ends at its last line that is not blank: records go after it
    end = max((i + 1 for i, line in enumerate(a) if not blank(line)), default=0)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        tail, t0 = b[j1:j2], j1
        if i1 >= end and all(blank(line) for line in a[i1:i2]):
            if not tail:
                continue  # blank lines after the plan's end dropped
        elif tag == "replace":
            # questions answered in place — when the last one ends the plan,
            # the records appended in the same commit come in the same block
            n = i2 - i1
            if len(tail) < n or not all(_answer_in_place(q, r) for q, r in zip(a[i1:i2], tail)):
                return False
            if len(tail) > n and i2 < end:
                return False  # lines added inside the plan
            answered += a[i1:i2]
            added += tail[:n]
            tail, t0 = tail[n:], j1 + n
            if not tail:
                continue
        else:
            return False  # a change inside the plan, not records after it
        records = [line for line in tail if not blank(line)]
        if not records and i1 >= end:
            continue  # blank lines after the plan's end
        if not records or not all(_record_line(line) for line in records):
            return False
        # a paragraph of its own, always: no table row, no lazy continuation,
        # no code span, emphasis or HTML attribute closing what the line above
        # opened — a record line above is no exception (refute: a record table
        # row and an open `title="` above swallowed the appended record)
        last = b[t0 - 1] if t0 > 0 else ""
        if not (blank(tail[0]) or blank(last)):
            return False
        added += records

    def content(text: str, drop: list[str]) -> tuple[list[str], Counter]:
        lines = [line for line in readable(text).splitlines() if not blank(line)]
        records = Counter(line for line in lines if _record_line(line))
        rest = Counter(lines) - records - Counter(drop)
        return sorted(rest.elements()), records
    rest_before, records_before = content(before, answered)
    rest_after, records_after = content(after, [])
    # every added record visible as written, nothing else read differently
    return rest_before == rest_after and records_after - records_before == Counter(added)


def open_questions(text: str) -> list[re.Match]:
    """The still-open `DECISION NEEDED` lines of a plan, fenced examples left out."""
    return [m for m in DECISION_NEEDED.finditer(_unfenced(text))
            if not ANSWERED_MARK.search(m.group(2) or "")
            and not ANSWERED_MARK.match(m.group(3))]


# a plan's transition table (design-template.md, Transitions): an ATX heading of level 2 or
# deeper (`## Transitions`, `### Transitions (…)`) — one rule for the bundle's note and the
# plan-structure gate. `# Transitions` is the plan's title level, not read; a setext heading
# ends a section but opens none. Up to three spaces in is still an ATX heading; four is code.
# Read by `markdown_read` (#443): `.search(text)` sees what renders — no heading in a code
# block or an HTML comment — and `.match(line)` reads one line.
TRANSITIONS_HEADING = HeadingRule(r"Transitions\b", range(2, 7))


# a design doc next to the plans (`design-<x>.md`) is not a plan: no tier, no review
DESIGN_DOC_PREFIX = "design-"


def plan_tier(text: str) -> int | None:
    """The tier a plan declares, as the tier-keyed gates read it: the first
    `tier:` line a reader sees — not one in a fenced block (an example), not
    a second one further down (a note on a tier considered)."""
    m = TIER_DECL.search(_unfenced(text or ""))
    return int(m.group(1)) if m else None


def review_waived(text: str) -> bool:
    """Does the plan waive its review (`review-waived: <reason>`) — read as
    the presence gate reads it."""
    return WAIVED.search(_unfenced(text or "")) is not None

def readable(text: str) -> str:
    """What a reader of the rendered Markdown sees of a record file: fenced
    blocks and HTML comments removed — REFUTE and ROOT-CAUSE lines (and a
    tool's view of REVIEW lines in plans) are read through this."""
    return uncommented(_unfenced(text))


def parse_review_lines(text: str) -> tuple[list[tuple[int, dict]], list[tuple[int, str]]]:
    """Return (records, errors). A record is (lineno, field-dict) for a
    well-formed REVIEW line (optionally bulleted); an error is (lineno,
    message) for a malformed one. Lines inside fenced blocks (``` or ~~~) are
    quotations and are ignored."""
    records: list[tuple[int, dict]] = []
    errors: list[tuple[int, str]] = []
    for i, raw in fenced_lines(text)[0]:
        rm = _REVIEW_LINE.match(raw)
        if not rm:
            continue
        toks = rm.group(1).split()
        fields: dict[str, str] = {}
        malformed = None
        for t in toks:
            if "=" not in t:
                malformed = f"token {t!r} is not key=value"
                break
            k, v = t.split("=", 1)
            if not v:
                malformed = f"empty value for {k!r}"
                break
            if k in fields:
                malformed = f"duplicate key {k!r}"
                break
            fields[k] = v
        if malformed:
            errors.append((i, malformed))
            continue
        shape = set(fields)
        artifact = shape & ARTIFACT_FIELDS
        expected = REQUIRED | (ARTIFACT_FIELDS if artifact else set())
        if artifact:
            expected |= shape & (LEGACY_FIELDS | OPTIONAL_ARTIFACT_FIELDS)
        if "mode" in shape and fields["mode"] not in ("full", "delta"):
            errors.append((i, "mode must be full or delta"))
            continue
        if shape != expected:
            missing = expected - shape
            extra = shape - expected
            bits = []
            if missing:
                bits.append("missing " + ",".join(sorted(missing)))
            if extra:
                bits.append("unexpected " + ",".join(sorted(extra)))
            errors.append((i, "; ".join(bits)))
            continue
        if artifact:
            bad = None
            for key in ("base", "head"):
                if not GIT_SHA.fullmatch(fields[key]):
                    errors.append((i, f"{key} must be a 40- or 64-character lowercase Git SHA"))
                    bad = key
                    break
            if bad:
                continue
            if "patch" in shape and not PATCH_DIGEST.fullmatch(fields["patch"]):
                errors.append((i, "patch must be a 32-character lowercase hex digest"))
                continue
        # isascii guards unicode digits ("²"): isdigit() is True but int() raises
        if not (fields["tier"].isascii() and fields["tier"].isdigit()) or \
                not (fields["round"].isascii() and fields["round"].isdigit()):
            errors.append((i, "tier and round must be integers"))
            continue
        # audit: an out-of-range tier (e.g. tier=4 on the 0-3 scale) both
        # skipped the cross-model check and still cleared a lower plan via
        # `>= tier` — over-declaring must be malformed, not a bypass
        if not 0 <= int(fields["tier"]) <= 3:
            errors.append((i, f"tier {fields['tier']} outside the 0-3 scale"))
            continue
        if fields["verdict"] not in VERDICTS:
            errors.append((i, f"verdict {fields['verdict']!r} not in {sorted(VERDICTS)}"))
            continue
        if "phase" in fields and (fields["phase"] != "plan" or fields["verdict"] != "block"
                                  or int(fields["tier"]) < 2):
            errors.append((i, "phase=plan is only valid on a full-range Tier 2+ block"))
            continue
        indep = set(fields["independence"].split(","))
        if not indep <= INDEP_TOKENS:
            bad_tok = ",".join(sorted(indep - INDEP_TOKENS))
            errors.append((i, f"independence has unknown token(s): {bad_tok}"))
            continue
        records.append((i, fields))
    return records, errors


def independence_problems(tier: int, verdict: str, tokens: Iterable[str]) -> list[str]:
    """The independence arithmetic, its one owner for the writer (attest) and the gate
    (#418): a pass verdict may not claim to clear a tier its flags do not support. A
    block clears nothing, so it owes nothing."""
    if verdict != "pass":
        return []
    indep = set(tokens)
    problems: list[str] = []
    # bundle/non-implementing is the Tier-2 floor: Tier 0-1 is a self-check
    # (Quick flow reviews itself), Tier 2 is the first tier with a fresh
    # read-only-bundle review — verification-independence.md
    if tier >= 2 and "non-implementing" not in indep:
        problems.append(f"pass at tier {tier} without 'non-implementing' "
                        f"— the implementer cannot certify its own work at Tier 2+")
    if tier >= 2 and "bundle" not in indep:
        problems.append(f"pass at tier {tier} without 'bundle' "
                        f"— Tier 2+ is reviewed from a read-only bundle, not the warm context")
    if tier >= 3 and not (indep & {"cross-model", "single-family"}):
        problems.append("pass at tier 3 without 'cross-model' or 'single-family' "
                        "— Tier 3 must cross the model family or declare it could not")
    return problems


def _arithmetic_violations(rel: str, records: list[tuple[int, dict]]) -> list[str]:
    """`independence_problems` over the parsed records, each placed at its line."""
    return [f"{rel}:{lineno}: {problem}" for lineno, f in records
            for problem in independence_problems(int(f["tier"]), f["verdict"],
                                                 f["independence"].split(","))]


# gate code as `docs/process/refute.md` defines it, approximated by path: the
# gates, the hooks, and what starts them (make targets, CI, pre-commit) —
# the process rule files the review prompts carry (docs/process/rules/) —
# and the local gate configuration: which gates run, which models review, how the
# feature registry is checked
GATE_PATHS = ("scripts/process/", ".githooks/", ".github/workflows/", "docs/process/rules/")
GATE_FILES = ("Makefile", ".pre-commit-config.yaml", ".copier-answers.yml",
              "docs/process/model-policy.json", "docs/process/testing.local.json",
              "docs/process/gate-changes.local.jsonl", "docs/process/optimization.local.json",
              "docs/process/gates.local.json", "docs/process/model-policy.local.json",
              "docs/process/model-policy.codex.json", "docs/process/model-policy.codex.local.json",
              "docs/process/model-policy.antigravity.json", "docs/process/model-policy.antigravity.local.json",
              "docs/process/feature-registry.json", "docs/process/feature-registry.local.json",
              "docs/process/ui-hygiene.local.json")
REVIEW_REPORTS = ".process-work/reviews"
_REPORT_FIELD = r"^\s*(?:[-*+]\s+)?[*_]*({keys})[*_]*\s*:\s*(.*)$"
_REPORT_KEY = re.compile(_REPORT_FIELD.format(keys="review|audit|work|phase|round|verdict"),
                         re.IGNORECASE)


def is_gate_path(rel: str) -> bool:
    return rel.startswith(GATE_PATHS) or rel in GATE_FILES


def _show(root: Path, ref: str, rel: str) -> str | None:
    out = _git_bytes(root, "show", f"{ref}:{rel}")
    return None if out is None else out.decode("utf-8", errors="replace")


IssueKey = tuple  # (owner/repo lowercased, or None for this repo's `#N`; number)
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def issue_key(ref: str) -> IssueKey | None:
    """An issue ref as a comparable key: `#9` and `9` are this repository's
    issue 9; `owner/repo#9` and the issue URL name that repository's."""
    parsed = parse_issue_ref(ref)
    if parsed is not None:
        return (parsed[0].lower() if parsed[0] else None, parsed[1])
    return (None, int(ref)) if ref.isascii() and ref.isdigit() else None


def work_keys(works) -> tuple[tuple[str, ...], tuple[IssueKey, ...]]:
    """(slugs, issues) of REVIEW work ids, for `report_of`."""
    slugs, issues = [], []
    for w in sorted(works):
        k = issue_key(w)
        if k is not None:
            issues.append(k)
        else:
            slugs.append(DATE_PREFIX.sub("", w))
    return tuple(slugs), tuple(issues)


def work_key(work: str):
    """A REVIEW work id as compared across records: an issue ref by its number
    (`#26`, `26`, `owner/repo#26` and the issue URL are one — as `_plan_work_ids`
    lets `work=26` match `issue: owner/repo#26`), any other id as itself."""
    k = issue_key(work)
    return ("#", k[1]) if k is not None else work


def _plans_at_ref(root_s: str, ref: str) -> tuple[tuple[str, str], ...] | None:
    texts = record_texts(Path(root_s), PLAN_KINDS + ("plan-archive",), ref=ref)
    return None if texts is None else tuple(texts)


def expand_work(root: Path, works, ref: str | None = None
                ) -> tuple[set[str], tuple[tuple[str, ...], tuple[IssueKey, ...]]]:
    """(ids, (slugs, issues)) of the work the REVIEW ids `works` name — the one
    owner of "which records are this work's" for a Tier 3 delta: every plan
    (active, archived, Spec Kit; at `ref`, else the worktree) one of whose ids
    (`_plan_work_ids`) is one of `works` lends all its ids and its report keys
    (`plan_report_keys`); `work_keys(works)` always counts. A plan's slug and
    its `issue:` name one work: the bundle, attest and the gate read a round
    attested as `work=widget` and one as `work=26` of the plan `widget` with
    `issue: #26` alike (refutation: they disagreed, so a delta the bundle built
    could not be attested). When git cannot list the plans, `works` alone."""
    works = {w for w in works if w}
    want = {work_key(w) for w in works}
    ids = set(works)
    slugs, issues = (list(k) for k in work_keys(works))
    plans = (record_texts(root, PLAN_KINDS + ("plan-archive",)) if ref is None
             else _plans_at_ref(str(root), ref)) or ()
    for rel, text in plans:
        pids = _plan_work_ids(plan_stem(rel), _unfenced(text), include_dedated=True)
        if want & {work_key(p) for p in pids}:
            ids |= pids
            s, i = plan_report_keys(rel, text)
            slugs += s
            issues += i
    return ids, (tuple(dict.fromkeys(s for s in slugs if s)), tuple(dict.fromkeys(issues)))


def ref_token(value: str) -> str:
    """A header or `issue:` value as the ref it names: `[#9](url)` is `#9`, and
    so are `#9,`, `#9.`, `**#9**` and `<#9>` (refutation) — the one owner;
    report headers and plan keys read through it."""
    value = _MD_LINK.sub(r"\1", value)
    prev = None
    while prev != value:
        prev = value
        value = value.strip().strip("*_<>").rstrip(".,;:")
    return value


def plan_report_keys(rel: str, text: str) -> tuple[tuple[str, ...], tuple[IssueKey, ...]]:
    """(slugs, issues) by which a plan reaches its review reports through
    `report_of`: the plan's stem without its date, and the issues it declares
    — the one owner; the review bundle and tidy ask it."""
    issues = [issue_key(ref_token(m.group(1))) for m in ISSUE_DECL.finditer(_unfenced(text or ""))]
    slug = DATE_PREFIX.sub("", plan_stem(rel))
    return ((slug,) if slug else ()), tuple(dict.fromkeys(k for k in issues if k is not None))


def _slug_in_name(slug: str, stem: str) -> bool:
    """`slug` is the file stem or a whole dash-separated part run of it —
    `api` names `api-round-2`, not `rapid-fix`."""
    return stem == slug or re.search(rf"(?:^|-){re.escape(slug)}(?:-|$)", stem) is not None


def _shared_lead(name: str, slug: str, numbers: set[int]) -> int:
    """How many leading dash-separated parts `name` shares with `slug`, after
    a leading issue number of this work (`2257-`) is dropped from both — the
    number is what phases of one issue share, not what tells them apart."""
    def parts(s: str) -> list[str]:
        p = s.split("-")
        return p[1:] if p and p[0].isascii() and p[0].isdigit() and int(p[0]) in numbers else p
    n = 0
    for a, b in zip(parts(name), parts(slug)):
        if a != b:
            break
        n += 1
    return n


def _names_sibling(rel: str, head: dict[str, list[str]], slugs: list[str],
                   siblings: list[str], numbers: set[int]) -> bool:
    """The report's file name or a `review:`/`work:` value is closer to a
    sibling work's slug (another plan of the same issue) than to any of this
    work's — `2257-b-plan-r1` is phase `2257-b-…`'s, not `2257-c-…`'s (#345).
    A name only the issue ties to both (`2257-plan-r1`) names no sibling."""
    names = [DATE_PREFIX.sub("", Path(rel).stem), *head.get("review", []),
             *(w for w in head.get("work", []) if issue_key(w) is None)]

    def best(keys: list[str]) -> int:
        return max((_shared_lead(n, k, numbers) for n in names for k in keys), default=0)
    return best(siblings) > best(slugs)


def report_header(text: str, *, strict: bool = False,
                  literal_work: bool = False) -> dict[str, list[str]]:
    """The `review:`/`audit:`/`work:`/`phase:`/`round:`/`verdict:` values of a report's header
    block — the lines from the top to the first blank one
    (journal-state-plans.md). The report names its work there, not necessarily
    in its file name; `phase: plan` marks a plan review (the one reader of it);
    `round:` is the round the review bundle and the Codex handoff number as
    attest does (#293 — `process_kpis.py baseline` counts findings by it)."""
    out: dict[str, list[str]] = {}
    for line in _unfenced(text).splitlines():
        if not line.strip():
            break
        m = _REPORT_KEY.match(line)
        if m:
            key = "review" if m.group(1).lower() == "audit" else m.group(1).lower()
            words = m.group(2).split()
            if strict and key in ("work", "phase", "verdict", "review"):
                # Strict binding counts even an empty or malformed duplicate.
                if key != "review" and len(words) != 1:
                    words = []
                if key == "review" and len(words) > 1 and ref_token(words[0]).lower() in ("pass", "block"):
                    words = []
                token = words[0] if words else ""
                if key != "work" or not literal_work:
                    token = DATE_PREFIX.sub("", ref_token(token))
                out.setdefault(key, []).append(token)
            elif words:
                out.setdefault(key, []).append(DATE_PREFIX.sub("", ref_token(words[0])))
    return out


_ARTIFACT_KEY = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*artifact[*_]*\s*:\s*(.*)$", re.IGNORECASE)


def report_artifact(text: str, *, strict: bool = False) -> dict[str, str]:
    """The `key=value` pairs (`base=`, `head=`, `diff_sha256=`, …) of a report's `artifact:`
    line in its header block — the block `report_header` reads; an `artifact:` quoted in
    the body is no header. The first such line counts; none gives {}. The values are as
    written: a reader that needs a commit checks the shape itself (`GIT_SHA`, v2.78)."""
    artifacts = []
    for line in _unfenced(text).splitlines():
        if not line.strip():
            break
        m = _ARTIFACT_KEY.match(line)
        if not m:
            continue
        tokens = m.group(1).split()
        pairs = [tok.split("=", 1) for tok in tokens if "=" in tok]
        fields = dict(pairs)
        if not strict:
            return fields
        if len(tokens) != len(pairs) or len(pairs) != len(fields) or not all(
                key and value for key, value in pairs):
            return {}
        artifacts.append(fields)
    return artifacts[0] if len(artifacts) == 1 else {}


def report_matches_work(rel: str, text: str, slugs, issues,
                        siblings=()) -> str | None:
    """Whether the report at `rel` with `text` is THIS work item's: `"issue"`
    when one of its issues reaches it, `"slug"` when only a plan slug does,
    None when it is another one's — the one owner of that rule.

    A report whose header names its `work:` belongs to that work alone: it is
    this item's when a value is one of this item's issues (the same
    repository: `other/repo#9` is not this repo's #9) or plan slugs, exactly.
    Without a `work:` header the file name decides: `<N>-…`, `issue-<N>` or a
    whole slug part; or the `review:` value equals a plan slug. Issues are
    tried before slugs. Taking simply the newest report put an unrelated
    item's findings into a delta bundle (observed downstream), and so did a
    slug matched inside another word. An empty `text` leaves the file name
    alone to decide.

    `siblings`: the slugs of other plans that share one of these issues (stacked
    phases of one issue). A report whose name or header is closer to one of
    them than to `slugs` is that phase's, whatever issue it names — the shared
    number took phase b's report for phase c's round (#345).

    The arguments are as `report_of` takes them; the predicate normalises them
    itself, so a direct caller (`tidy.py`) needs no preparation."""
    slugs = [s for s in dict.fromkeys(slugs) if s]
    siblings = [s for s in dict.fromkeys(siblings) if s and s not in slugs]
    issues = list(issues)
    bare = {n for repo, n in issues if repo is None}
    numbers = {n for _repo, n in issues}
    head = report_header(text)
    if siblings and _names_sibling(rel, head, slugs, siblings, numbers):
        return None  # another phase's report of the same issue
    works = head.get("work", [])
    if works:
        if any(issue_key(w) in issues for w in works):
            return "issue"
        if any(w in slugs for w in works):
            return "slug"
        return None  # another work's report, whatever its file name says
    s = DATE_PREFIX.sub("", Path(rel).stem)
    if any(s == str(n) or s.startswith(f"{n}-") or _slug_in_name(f"issue-{n}", s) for n in bare):
        return "issue"
    if any(_slug_in_name(slug, s) for slug in slugs) or \
            any(v in slugs for v in head.get("review", [])):
        return "slug"
    return None


def report_of(candidates: list[tuple[str, str]], slugs, issues,
              siblings=()) -> tuple[str, str] | None:
    """The previous round's report of THIS work item among (path, text)
    candidates — never another one's. `report_matches_work` decides which
    are this item's; issues before slugs, the newest by name wins."""
    slugs, issues, siblings = list(slugs), list(issues), list(siblings)  # iterables once
    by_issue: list[tuple[str, str]] = []
    by_slug: list[tuple[str, str]] = []
    for rel, text in sorted(candidates):
        match = report_matches_work(rel, text, slugs, issues, siblings)
        if match == "issue":
            by_issue.append((rel, text))
        elif match == "slug":
            by_slug.append((rel, text))
    hits = by_issue or by_slug
    return hits[-1] if hits else None


def prior_report(root: Path, slugs, issues, since: str, head: str,
                 siblings=()) -> tuple[str, str] | None:
    """(path, text) of the previous round's report of this work, as committed.

    Candidates: the reports present at `since` (that version), and a report
    the delta adds only while everything from `since` up to the commit
    adding it touches `.process-work/` alone — the report lands before any
    fix code, so a fix cannot bring its own report. `report_of` picks among
    them; None when none is this work's (callers treat that as doubt)."""
    listed = _git_bytes(root, "ls-tree", "-r", "-z", "--name-only", head, "--", REVIEW_REPORTS)
    if listed is None:
        return None
    candidates: list[tuple[str, str]] = []
    for rel in sorted(p for p in listed.decode(errors="surrogateescape").split("\0") if p.endswith(".md")):
        text = _show(root, since, rel)
        if text is None:  # added by the delta: only ahead of any fix code
            added = _git_bytes(root, "log", "--reverse", "--format=%H", "--diff-filter=A",
                               f"{since}..{head}", "--", rel)
            first = (added or b"").decode().split()
            before = _git_bytes(root, "diff", "--name-only", "-z", "--no-renames",
                                since, first[0]) if first else None
            if before is None or any(not p.startswith(BOOKKEEPING)
                                     for p in before.decode(errors="surrogateescape").split("\0") if p):
                continue
            text = _show(root, first[0], rel)
        if text is not None:
            candidates.append((rel, text))
    return report_of(candidates, slugs, issues, siblings)


def _blocking_work(work: str) -> str:
    """Review handover preserves a work's spelling except for a local number's #."""
    return re.sub(r"^#(?=[0-9]+$)", "", work)


def blocking_report(root: Path, *, tip: str, block: dict, plan: bool = False) -> tuple[str, str] | None:
    """Return the sole committed code report for this review block; with `plan`, the plan
    review's report (`phase: plan`) for a `<work>-plan` block."""
    head, base, work = (block.get(key, "") for key in ("head", "base", "work"))
    if block.get("verdict") != "block" or not head or not work or plan and not work.endswith("-plan"):
        return None
    work = _blocking_work(work.removesuffix("-plan") if plan else work)
    phases = ([["plan"]] if plan else [[], ["code"]])
    # Keep the modes as well as the NUL-delimited names. A symlink under the
    # reports directory cannot stand in for the committed Markdown it names.
    listed = _git_bytes(root, "ls-tree", "-r", "-z", tip, "--", REVIEW_REPORTS)
    if listed is None:
        return None
    match = None
    for entry in listed.split(b"\0"):
        meta, _, name = entry.partition(b"\t")
        if not name.endswith(b".md") or not meta.startswith((b"100644 blob ", b"100755 blob ")):
            continue
        rel = os.fsdecode(name)
        raw = _git_bytes(root, "cat-file", "blob", meta.split()[-1].decode("ascii"))
        if raw is None:
            return None
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        shown = readable(text)
        header = report_header(shown, strict=True, literal_work=True)
        artifact = report_artifact(shown, strict=True)
        works = header.get("work", [])
        if (header.get("verdict") != ["block"] or header.get("phase", []) not in phases
                or len(works) != 1 or _blocking_work(works[0]) != work
                or artifact.get("head") != head or (base and artifact.get("base") not in (None, base))
                or header != report_header(text, strict=True, literal_work=True)
                or artifact != report_artifact(text, strict=True)):
            continue
        if match is not None:
            return None
        match = rel, text
    return match


def _commit_sha(root: Path, ref: str) -> str | None:
    out = _git_bytes(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    return out.decode().strip() if out else None


@functools.lru_cache(maxsize=64)
def _unmerged_history(root_s: str, tip_sha: str, merged: tuple[str, ...]) -> frozenset[str] | None:
    """The commits of tip's history no integration ref holds (`merged`: their
    SHAs) — the range a push vouches for. None: git cannot list them."""
    out = _git_bytes(Path(root_s), "rev-list", tip_sha, "--not", *merged, "--")
    return None if out is None else frozenset(out.decode().split())


def _base_problem(root_s: str, base: str, head: str, merged: tuple[str, ...]) -> str | None:
    """Why the gate refuses this full round, None when it stands: the strict fork
    rule (`_fork_split`), except a base that landed rewritten as the same change
    (`_landed_base`, #540). Not cached across calls (the callers ask once per
    (base, head) within one call): the fork answer, the landing ref and unaltered
    history all follow ref, graft and shallow changes at the same SHAs; only the
    pure E1 answer is memoized by SHA (`_PURE`). `merged` stays in the signature
    for the callers; no merge-push switch: that answer skips no lagging ref (#429)."""
    root = Path(root_s)
    why, ref, _fork, kind = _fork_split(root, base, head)
    if kind != "mismatch":
        return why
    ref_sha = landing_ref(root, ref)
    base_sha, head_sha = _commit_sha(root, base), _commit_sha(root, head)
    if ref_sha and base_sha and head_sha and _landed_base(root, base_sha, head_sha, ref_sha):
        return None
    return why


NO_INTEGRATION_REF = (
    "full-round REVIEW records not checked against the fork point: no integration ref "
    "resolves — fetch origin/main (or the remote default branch; `git remote set-head "
    "origin -a` names it)")


def _integration_bounds(root: Path, tip_sha: str) -> tuple[str, ...] | None:
    """The SHAs that bound what a push of `tip_sha` vouches for: the
    remote-tracking integration refs that do not contain it; only when no
    remote-tracking integration ref resolves at all, the local names that do
    not. A ref containing the tip bounds nothing (`_integration_base`'s
    principle): a local main fast-forwarded to the tip (finish.py) or a
    forged `master` at HEAD would otherwise hide the whole range. () when
    the deciding refs all contain the tip — it is integrated, nothing is
    vouched for (a stale local main behind origin/main does not reopen
    main's history); None when no integration ref resolves."""
    listed = _git_bytes(root, "for-each-ref", "--format=%(refname:short)",
                        "refs/remotes/*/main", "refs/remotes/*/master")
    remote_names = {*_remote_defaults(root), *(f"origin/{n}" for n in INTEGRATION_NAMES),
                    *(listed or b"").decode(errors="replace").split()}
    refs = [*integration_refs(root), *sorted(remote_names)]
    resolved = {ref: sha for ref in dict.fromkeys(refs) for sha in [_commit_sha(root, ref)] if sha}
    if not resolved:
        return None
    outside = {ref: sha for ref, sha in resolved.items()
               if _git_bytes(root, "merge-base", "--is-ancestor", tip_sha, sha) is None}
    if any(ref in remote_names for ref in resolved):
        # a remote ref decides alone: all of them containing the tip means it is
        # integrated — a stale local main behind it bounds nothing
        return tuple(sorted({sha for ref, sha in outside.items() if ref in remote_names}))
    return tuple(sorted(set(outside.values())))


def _full_rounds_split(root: Path, records: list[dict], tip: str
                       ) -> tuple[dict[int, str], list[dict], tuple[str, ...], bool]:
    """(invalid, outside, merged, unbounded): the full rounds whose head the
    push of `tip` carries unmerged, judged against the fork point; the full
    rounds whose head it does not carry, unjudged; the bounding integration
    SHAs; whether full rounds went unjudged because no integration ref resolves.
    Every record with a range is a full round since v2.53, `mode=delta` or not:
    a REVIEW binds the whole branch, and a delta line the push carries would
    otherwise clear a plan on a slice (refutation). Merged ones stand as main
    judged them."""
    full = [r for r in records if r.get("base") and r.get("head")]
    tip_sha = _commit_sha(root, tip) if full else None
    if tip_sha is None:
        return {}, [], (), False
    merged = _integration_bounds(root, tip_sha)
    if merged is None:
        return {}, [], (), True  # one finding (`check`), never one per record
    pushed = (_unmerged_history(str(root), tip_sha, merged) if merged else frozenset())
    invalid: dict[int, str] = {}
    outside: list[dict] = []
    seen: dict[tuple[str, str], str | None] = {}  # one answer per (base, head) in this call
    for r in full:
        if pushed is not None and r["head"] not in pushed:
            outside.append(r)  # merged, missing or another branch's: not this push's range
            continue
        pair = (r["base"], r["head"])
        if pair not in seen:
            seen[pair] = _base_problem(str(root), r["base"], r["head"], merged)
        why = seen[pair]
        if why and not _judged_delta_review(root, r, tip_sha):
            invalid[id(r)] = why
    return invalid, outside, merged, False


def _judged_delta_review(root: Path, record: dict, tip: str) -> bool:
    if record["tier"] != "2" or record["verdict"] != "pass":
        return False
    from attest_evidence import committed_delta_review

    try:
        found = _integration_base(root, record["head"], lagging=False)
        return bool(found and committed_delta_review(root, found[1], record, tip))
    except (GitReadError, OSError, subprocess.TimeoutExpired, RecursionError):
        return False


def invalid_full_rounds(root: Path, records: list[dict], tip: str = "HEAD") -> dict[int, str]:
    """id(record) → why, for every full-round REVIEW whose base is not the
    fork point of its head (`full_round_base_problem`, #160) — it clears
    nothing and anchors no delta. Judged are the records that vouch for the
    pushed range: head in `tip`'s history and in no integration ref (git
    unable to list that range: every record). A merged record stands as main
    judged it; a missing head or another branch's is not this push's
    (`unchecked_full_rounds` counts the latter). Without any integration ref
    nothing is judged (`unbounded_full_rounds`)."""
    return _full_rounds_split(root, records, tip)[0]


def unbounded_full_rounds(root: Path, records: list[dict], tip: str = "HEAD") -> bool:
    """Did full rounds go unjudged because no integration ref resolves?"""
    return _full_rounds_split(root, records, tip)[3]


def unchecked_full_rounds(root: Path, records: list[dict], tip: str = "HEAD") -> int:
    """How many full rounds off their fork point stay unjudged: head present
    and unmerged, but outside `tip`'s history (a stale branch's record)."""
    _invalid, outside, merged, _unbounded = _full_rounds_split(root, records, tip)
    if not outside or not merged:  # no bound: the tip is integrated, nothing is this push's
        return 0
    listed = _git_bytes(root, "rev-list", "--all", "--not", *merged, "--")
    unmerged = set((listed or b"").decode().split())
    seen: dict[tuple[str, str], str | None] = {}  # one answer per (base, head) in this call
    for r in outside:
        if r["head"] in unmerged and (r["base"], r["head"]) not in seen:
            seen[(r["base"], r["head"])] = _base_problem(str(root), r["base"], r["head"], merged)
    return sum(1 for r in outside if r["head"] in unmerged and seen[(r["base"], r["head"])])


def invalid_records(root: Path, records: list[dict], tip: str = "HEAD") -> dict[int, str]:
    """id(record) → why, for every REVIEW record that clears nothing: full
    rounds off their fork point (`invalid_full_rounds`) — the gate, the
    standing-block arm and the train read passes through here."""
    return invalid_full_rounds(root, records, tip)


def superseded_records(root: Path, records: list[dict], invalid: dict[int, str]) -> dict[int, str]:
    """id(record) → the later round that supersedes it, for invalid records a
    valid full round of the same work covers: its base is the fork point of
    its head (`full_round_base_problem`), its head descends from the invalid
    record's head, and its round is higher — or the same with verdict pass:
    attest counts round = the highest blocking round + 1, so the round after a pass
    carries the pass's number (downstream #2396: a valid round 6 left the old
    round-6 delta line refusing every push). Such a round reviewed everything
    from the fork point on, the off-fork line included, so the line hides no
    unreviewed code — it stays invalid and clears nothing (a block stays a
    block), but no longer stops every push (downstream: a pre-v2.53 delta
    line held two branches after their merge of main)."""
    later = [r for r in records if id(r) not in invalid and r.get("base") and r.get("head")]
    out: dict[int, str] = {}
    for r in records:
        if id(r) not in invalid or not r.get("head"):
            continue
        for v in sorted(later, key=lambda v: -int(v["round"])):
            later_round = int(v["round"]) > int(r["round"]) or (
                int(v["round"]) == int(r["round"]) and v["verdict"] == "pass")
            if (work_key(v["work"]) == work_key(r["work"]) and later_round
                    and _git_bytes(root, "merge-base", "--is-ancestor", r["head"], v["head"]) is not None
                    and full_round_base_problem(root, v["base"], v["head"]) is None):
                out[id(r)] = f"round={v['round']} head={v['head'][:12]}"
                break
    return out


def valid_passes(root: Path, records: list[dict], tip: str = "HEAD") -> list[dict]:
    """The passes among these records, invalid ones (`invalid_records`) left out."""
    bad = invalid_records(root, records, tip)
    return [r for r in records if r.get("verdict") == "pass" and id(r) not in bad]


def review_passes(root: Path, texts, tip: str = "HEAD") -> list[dict]:
    """The valid passes of these journal texts, judged for the push of `tip`."""
    return valid_passes(root, [f for text in texts for _ln, f in parse_review_lines(text)[0]], tip)


def _git_bytes(root: Path, *args: str) -> bytes | None:
    try:
        return _git_base(root, *args)
    except GitUnavailable:
        return None


def _git_base(root: Path, *args: str) -> bytes | None:
    """git's stdout, None on an exit other than 0 — the strict reader of the base search
    (`_integration_base`, `forkless_refs`, `_integration_ref`, `integration_refs`): git
    that cannot start or runs past 60 s raises GitUnavailable, never "no such ref" (#430)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            timeout=60,
            env=git_environment(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise start_failure(args[0], exc) from exc
    return result.stdout if result.returncode == 0 else None


# --- per-run memo of git facts fixed by object ids (#182) -------------------
# `_history` asks the same questions again for every clearing pass and every
# plan: the parents of a merge, what git merges on its own, a blob at a path.
# A fact addressed by full object ids cannot change, so git answers it once
# per run. A failed read (None) is never kept: "git could not tell" stays
# "stale, fail closed" on the next ask.
_PURE: dict[tuple, object] = {}


def clear_memo() -> None:
    """Forget every memoized git fact (a long-lived caller after a fetch)."""
    _PURE.clear()
    _OWN_FAMILY_RULES.clear()


def _addressed(root: Path, revs: tuple[str, ...]) -> tuple | None:
    """The memo key part for a question about `revs`; None when one of them is
    not a full object id (a ref can move, so its answer is never kept)."""
    if all(GIT_SHA.fullmatch(r) for r in revs):
        return (str(root), revs)
    return None


def _git_pure(root: Path, revs: tuple[str, ...], *args: str) -> bytes | None:
    """`_git_bytes(root, *args)` for a question fully determined by the object
    ids in `revs` (every id the arguments name): answered once per run."""
    where = _addressed(root, revs)
    if where is None:
        return _git_bytes(root, *args)
    key = ("git", where, args)
    if key in _PURE:
        return _PURE[key]  # type: ignore[return-value]
    out = _git_bytes(root, *args)
    if out is not None:
        _PURE[key] = out
    return out


def _is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    """Is `ancestor` reachable from `descendant`? A git failure reads as no,
    as `_git_bytes(... --is-ancestor ...) is not None` always did; only a
    definite answer about full ids is kept."""
    where = _addressed(root, (ancestor, descendant))
    if where is not None and ("anc", where) in _PURE:
        return _PURE[("anc", where)]  # type: ignore[return-value]
    try:
        result = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", ancestor, descendant],
                                capture_output=True, timeout=60, env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode not in (0, 1):
        return False
    if where is not None:
        _PURE[("anc", where)] = result.returncode == 0
    return result.returncode == 0


def _commit_id(root: Path, rev: str) -> str:
    """The full commit id `rev` names; "" when it names none (or an option)."""
    if not rev or rev.startswith("-"):
        return ""
    return (_git_pure(root, (rev,), "rev-parse", "--verify", "-q", f"{rev}^{{commit}}") or b"").decode().strip()


def _git_read(root: Path, *args: str, strict: bool) -> bytes | None:
    """`_git_bytes`, but a strict caller gets an error instead of None. The
    anchor readers answer "which work does this push carry?"; None read as
    "none" turned a failing `git log` into a push that carries nothing — and
    a block passed (downstream refutation)."""
    out = _git_bytes(root, *args)
    if out is None and strict:
        raise GitReadError(f"git {args[0]} failed")
    return out


# --- the review artifact digest: ONE formula, pinned against git config -----
# Producer (make_review_bundle), writer (attest.py) and verifier (this gate)
# must compute the same bytes on every clone. `git diff` output depends on
# user/repo config — diff.algorithm, diff.renames, diff.noprefix,
# diff.mnemonicPrefix, core.abbrev (index lines), external diff drivers,
# textconv — so a digest computed on one machine can honestly fail on another
# (observed downstream: an attest at core.abbrev=9 red-ed a fresh clone at 7).
# The canonical form pins every knob on the command line. Legacy digests
# (plain `git diff --binary`, the `--full-index` form, and the index lines at
# every core.abbrev from 4 to 16 — produced before the pin) stay verifiable.
CANONICAL_DIFF = (
    "-c", "diff.algorithm=myers", "-c", "diff.renames=false",
    "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.context=3", "-c", "diff.suppressBlankEmpty=false",
    "-c", "core.quotePath=true",
    "diff", "--binary", "--full-index", "--no-color", "--no-ext-diff",
    "--no-textconv", "--no-renames",
)


def delta_commands(root: Path, base: str, head: str, *, binary: bool = True,
                   names: bool = False, stat: bool = False) -> list[tuple[str, ...]] | None:
    """Own first-parent commits plus merge resolutions, never the imported side."""
    ancestors = _git_bytes(root, "rev-list", "--first-parent", head)
    if ancestors is None or base.encode() not in ancestors.splitlines():
        return None
    commits = _git_bytes(root, "rev-list", "--first-parent", "--reverse", f"{base}..{head}")
    if commits is None:
        return None
    flags = [a for a in CANONICAL_DIFF if binary or a not in ("--binary", "--full-index")]
    index = flags.index("diff")
    config, options = flags[:index], flags[index + 1:]
    if stat:
        options = ["--stat=200", "--no-renames", "--no-ext-diff", "--no-textconv"]
    elif names:
        options = ["--name-status", "-z", "--no-renames", "--no-ext-diff", "--no-textconv"]
    commands = []
    for commit in commits.decode().splitlines():
        parents = _git_bytes(root, "rev-list", "--parents", "-n", "1", commit)
        if parents is None:
            return None
        parents = parents.decode().split()[1:]
        if len(parents) == 1:
            commands.append(tuple([*config, "diff", *options, parents[0], commit]))
        elif len(parents) == 2:
            # Only integration-side changes may be omitted. A feature-side
            # merge could otherwise hide entirely unreviewed implementation.
            if not any(_git_bytes(root, "merge-base", "--is-ancestor", parents[1], ref) is not None
                       for ref in integration_refs(root)):
                return None
            commands.append(tuple([*config, "-c", "merge.conflictStyle=merge", "show", "--format=",
                                   "--remerge-diff", *options, commit]))
        else:
            return None  # octopus/rewrite shapes need a full review
    return commands


def delta_diff(root: Path, base: str, head: str, *, binary: bool = True,
               names: bool = False, stat: bool = False) -> bytes | None:
    commands = delta_commands(root, base, head, binary=binary, names=names, stat=stat)
    if commands is None:
        return None
    parts = []
    for command in commands:
        out = _git_bytes(root, *command)
        if out is None:
            return None
        parts.append(out)
    return b"".join(parts)


def _pushed_pass_works(root: Path, located: list[tuple[str, int, dict]], pass_ids: set[int],
                       carried: set[str] | None, base: str | None) -> dict[str, int]:
    """{work id: highest tier} of the passing REVIEW lines this push adds: in a journal shard
    it carries, and not among that shard's records at `base`."""
    if not carried or not base:
        return {}
    before: dict[str, list[dict]] = {}
    out: dict[str, int] = {}
    for rel, _ln, f in located:
        if id(f) not in pass_ids or rel not in carried:
            continue
        if rel not in before:
            raw = _git_bytes(root, "show", f"{base}:{rel}")
            text = raw.decode("utf-8", "replace") if raw is not None else ""
            before[rel] = [old for _l, old in parse_review_lines(text)[0]]
        if f not in before[rel]:
            out[f["work"]] = max(int(f["tier"]), out.get(f["work"], 0))
    return out


def _cleared(passes: list[dict], ids: set[str], tier: int) -> bool:
    """Does any pass clear a plan of this tier? The REVIEW grammar caps tier
    at 3 — a plan on an extended downstream scale (tier 4/5) clears at the
    gated ceiling, not an unmeetable bar."""
    req = min(tier, 3)
    return any(r["work"] in ids and int(r["tier"]) >= req for r in passes)


# --- push anchoring: what THIS push carries ---------------------------------
INTEGRATION_NAMES = ("main", "master")
INTEGRATION_REFS = tuple(f"origin/{name}" for name in INTEGRATION_NAMES) + INTEGRATION_NAMES
INTEGRATION_TARGET_REFS = tuple(f"refs/heads/{name}" for name in INTEGRATION_NAMES)


def _remote_defaults(root: Path) -> list[str]:
    heads = (_git_base(root, "for-each-ref", "--format=%(symref)", "refs/remotes") or b"").decode().splitlines()
    return [ref.removeprefix("refs/remotes/") for ref in heads if ref.startswith("refs/remotes/")]


def integration_refs(root: Path) -> tuple[str, ...]:
    """Configured remote default branches first, with the legacy names as fallbacks."""
    defaults = _remote_defaults(root)
    names = [ref.split("/", 1)[1] for ref in defaults if "/" in ref]
    return tuple(dict.fromkeys([*defaults, *names, *INTEGRATION_REFS]))


def integration_targets(root: Path) -> tuple[str, ...]:
    names = [ref.split("/", 1)[1] for ref in _remote_defaults(root) if "/" in ref]
    return tuple(dict.fromkeys(f"refs/heads/{name}" for name in [*names, *INTEGRATION_NAMES]))

# the remote refs a push lands on. A hook exports PROCESS_PUSH_TARGETS from
# what git hands it on stdin (`<local_ref> <local_sha> <remote_ref>
# <remote_sha>`); the pre-commit framework sets PRE_COMMIT_REMOTE_BRANCH for
# its pre-push stage without any wiring — both are read, the explicit one first
PUSH_TARGETS_ENV = "PROCESS_PUSH_TARGETS"
PRE_COMMIT_TARGET_ENV = "PRE_COMMIT_REMOTE_BRANCH"
# the destination's old SHA per ref line to an integration branch (`<remote_sha>` of git's
# ref lines, space-separated), exported by the pre-push hook; only the armed tier floor
# (`tier_floor.py`, #275) reads it, to start its range where the remote stands
PUSH_REMOTE_SHAS_ENV = "PROCESS_PUSH_REMOTE_SHAS"
# The issue numbers a push CLAIMS, not every `#N` it mentions. A cross-reference
# ("see #12", "Merge pull request #34") claims nothing — read as a claim it
# makes a foreign Tier 3 plan this push's proof to produce and reds a branch that
# has nothing to do with it. Two forms count: a GitHub closing trailer anywhere
# in the message, and the `… (#N)` subject convention.
_ISSUE_CLOSING = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)\b", re.IGNORECASE)
_ISSUE_SUBJECT = re.compile(r"\(#(\d+)\)\s*$")
_TRAIN_MERGE = re.compile(r"^train: merge (\S+)\s*$")  # train.py writes it, `Closes #N` below


class Claim(NamedTuple):
    """One commit's claim on an issue. `kind`: `subject` (`… (#N)` ending the
    subject) or `closing` (a closing word anywhere in the message)."""
    number: int
    sha: str
    subject: str
    kind: str


def _claims_in_message(body: str) -> list[tuple[int, str]]:
    """The claim grammar of one commit message, the one owner: (number, kind)
    in message order, the subject first, each pair once."""
    body = body.strip()
    if not body:
        return []
    found = [(int(n), "subject") for n in _ISSUE_SUBJECT.findall(body.splitlines()[0])]
    found += [(int(n), "closing") for n in _ISSUE_CLOSING.findall(body)]
    return list(dict.fromkeys(found))


def push_targets(env: dict[str, str], *sources: list[str]) -> list[str]:
    """Every remote ref any source names: the arguments, git's ref lines and BOTH
    environment variables — the one owner of "where does this push go". A union, so a
    forged `PROCESS_PUSH_TARGETS` can add a target but never hide main, and pre-commit's
    `PRE_COMMIT_REMOTE_BRANCH` (the first ref line with something to push, nothing
    else) can never be all there is (refutation: the gate read the first one set)."""
    seen: list[str] = []
    for target in [*(t for source in sources for t in source),
                   *env.get(PUSH_TARGETS_ENV, "").split(),
                   *env.get(PRE_COMMIT_TARGET_ENV, "").split()]:
        if target not in seen:
            seen.append(target)
    return seen


def integration_push(env: dict[str, str] | None = None, root: Path | None = None) -> tuple[bool, str]:
    """(is this push a merge?, why not) — the switch between hard and note.

    The push-anchored arms promise something that hangs on the MERGE, not on
    every push: a worker pushes its feature branch while the review is still
    ahead of it (the attestation is written later, from the bundle). Blocking
    that push is a chicken-and-egg. So: hard only when a target ref is an
    integration branch, otherwise the same findings as notes.

    No variable at all (a manual run, CI) is deliberately the soft side: the
    gate cannot know where the work would land, and guessing "merge" would
    red every local run. The known limitation: a PR merged server-side never
    pushes main from a clone, so this switch never fires for that route —
    there, finish.py (run before the PR) is the stop, and the archive arm
    above catches the residue on main."""
    targets = push_targets(dict(os.environ) if env is None else env)
    if not targets:
        return False, (f"no push target known ({PUSH_TARGETS_ENV} unset) — hard "
                       f"only on a push to main/master")
    if any(t in integration_targets(root or Path.cwd()) for t in targets):
        return True, ""
    return False, (f"push targets {' '.join(targets)}, no integration branch — "
                   f"the proof is due on the merge push")


def _merge_push(root: Path) -> bool:
    """Is this run the merge push (`integration_push` on the process environment)?"""
    return integration_push(dict(os.environ), root)[0]


def _holds_tip(root: Path, tip: str) -> Callable[[str], bool | None]:
    """ref → does it contain `tip`? None when it resolves to no commit. Each ref is
    asked once per base search; git that cannot run raises GitUnavailable."""
    known: dict[str, bool | None] = {}

    def holds(ref: str) -> bool | None:
        if ref not in known:
            if _git_base(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is None:
                known[ref] = None
            else:
                known[ref] = _git_base(root, "merge-base", "--is-ancestor", tip, ref) is not None
        return known[ref]
    return holds


def _lagging(root: Path, holding: Callable[[], list[str]]) -> Callable[..., bool]:
    """The one rule of #429, for both owners of the base (`_integration_base`,
    `_integration_ref`): does a ref only lag behind an integrated tip?

    `holding()` names the remote integration refs that contain the tip. A local ref
    lags when it is an ancestor of one of them with its own branch name (`main`
    behind `origin/main`), a remote ref (`remote=True`, a non-primary remote) when it
    is an ancestor of any of them. Such a ref bounds nothing: the tip is integrated,
    and the stale ref would reopen main's history as the branch's range (downstream #3042).
    A ref ahead of the remote or diverged from it still decides — it may carry what
    is not integrated (`forged-master`, `ff-main`).

    Not on the merge push (D1): there the lagging local ref decides word for word as
    before — pre_push always names its own target, so a merge push cannot pass as a
    branch push, and a branch without a commit of its own has nothing to merge."""
    merge: list[bool] = []

    def lags(ref: str, *, remote: bool) -> bool:
        ahead = [c for c in holding() if c != ref and (remote or c.split("/", 1)[-1] == ref)]
        if not ahead:
            return False
        if not merge:
            merge.append(_merge_push(root))
        if merge[0]:
            return False
        return any(_git_base(root, "merge-base", "--is-ancestor", ref, c) is not None for c in ahead)
    return lags


def merge_base(root: Path, tip: str = "HEAD", *, strict: bool = False) -> str | None:
    """A proper integration ancestor of tip, resolved offline: the fork point's SHA.

    Refuse a missing base or a ref already containing tip: neither bounds
    the incoming range. Never guess tip~1. An ambiguous fork point (a
    criss-cross merge) raises GitReadError instead of answering None or one
    silently picked base (`_integration_base`). `strict` remains accepted for
    compatibility with existing integrations.
    """
    found = _integration_base(root, tip)
    return found[1] if found else None


def integration_ref(root: Path, tip: str = "HEAD") -> str | None:
    """The integration ref whose fork point `merge_base` reports.

    Template verification takes this ref, not the fork SHA: a SHA already in
    tip's history has exactly one merge base with it, so a criss-cross would
    stay invisible to `git merge-base --all`."""
    found = _integration_base(root, tip)
    return found[0] if found else None


def _integration_base(root: Path, tip: str, *, lagging: bool = True) -> tuple[str, str] | None:
    """(integration ref, fork point SHA) of tip — `process_git.fork_point`
    owns the fork. Every candidate is scanned in order (primary remotes,
    other remotes, local names); a ref that already contains tip is skipped,
    never terminal: a forged or stale `origin/main` at HEAD must not switch
    the base-scoped arms off. None only when no other ref yields a fork.

    An ambiguous fork point is no None either: read as "no base" it turned
    the gate's arms off (downstream #2381). On a primary ref that does not
    contain tip it raises GitReadError (the gate, finish and the train name
    it). On a fallback it is skipped when another ref answers — a later
    unique fork, or a ref containing tip (on main, a criss-crossed upstream
    must not red main) — and raises when nothing does.

    A local ref or another remote that merely lags behind a remote ref
    containing tip is skipped too (`_lagging`, #429), except on the merge push
    and without `lagging` (`full_round_base_problem`).

    git that cannot run raises GitUnavailable (`repo_probe`, `_git_base`):
    a gate without git found no base and went green (#430)."""
    if not repo_probe(root):
        return None
    tip_sha = (_git_base(root, "rev-parse", "--verify", "-q", f"{tip}^{{commit}}") or b"").strip()
    if not tip_sha:
        return None
    tip_hex = tip_sha.decode()
    listed = _git_base(root, "for-each-ref", "--format=%(refname:short)",
                       "refs/remotes/*/main", "refs/remotes/*/master")
    refs = integration_refs(root)
    others = sorted(r for r in (listed or b"").decode(errors="replace").split() if r not in refs)
    remote_names = set(_remote_defaults(root)) | {f"origin/{n}" for n in INTEGRATION_NAMES}
    remotes = [r for r in refs if r in remote_names]
    local = [r for r in refs if r not in remote_names]
    holds = _holds_tip(root, tip_hex)
    lags = _lagging(root, lambda: [r for r in [*remotes, *others] if holds(r)])
    contained = False
    ambiguous: GitReadError | None = None
    for ref in [*remotes, *others, *local]:
        held = holds(ref)
        if held is None:
            continue
        if held:
            contained = True  # integrated here: bounds nothing, decides nothing
            continue
        if lagging and ref not in remotes and lags(ref, remote=ref in others):
            continue  # only behind the integrated tip: it decides nothing either (#429)
        try:
            return ref, fork_point(root, ref, tip_hex)
        except NoForkPoint:
            continue
        except GitUnavailable:
            raise  # no ambiguity: skipped as one, it hid the base (r4 M3)
        except ValueError as exc:
            error = GitReadError(f"integration base of {tip} on {ref}: {exc}")
            if ref in remotes:
                raise error from None  # the primary ref is the one chosen
            ambiguous = ambiguous or error
    if ambiguous is not None and not contained:
        raise ambiguous
    return None


def integration_candidates(root: Path) -> list[str]:
    """Every integration ref the gate scans, in `forkless_refs` order: the configured and
    legacy names, then each remote's `main`/`master`. Resolving is the caller's."""
    listed = _git_base(root, "for-each-ref", "--format=%(refname:short)",
                       "refs/remotes/*/main", "refs/remotes/*/master")
    return list(dict.fromkeys([*integration_refs(root), *(listed or b"").decode(errors="replace").split()]))


def forkless_refs(root: Path, tip: str = "HEAD") -> list[str]:
    """The integration refs that resolve when no fork point was found — empty when none
    does or one contains tip (on the integration ref: no range, a note). Otherwise each
    of them shares no commit with tip here: a shallow clone, or the fork not in history.
    The gates that bound a branch range ask here before they note "no range" (#297, #302).
    git that cannot run raises GitUnavailable (#430)."""
    if not repo_probe(root):
        return []
    resolved = [ref for ref in integration_candidates(root)
                if _git_base(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is not None]
    if any(_git_base(root, "merge-base", "--is-ancestor", tip, ref) is not None for ref in resolved):
        return []
    return resolved


def is_shallow(root: Path) -> bool:
    """Is this clone shallow? A failed read answers False: the caller's remedy then names
    the missing history, not `--unshallow`."""
    return (_git_bytes(root, "rev-parse", "--is-shallow-repository") or b"").strip() == b"true"


def full_round_base_problem(root: Path, base: str, head: str) -> str | None:
    """Why `base` cannot carry a FULL review round of `head` — None when it can.

    A full round reviews the whole branch: its base is the fork point of
    `head` from the integration branch (`_integration_base`). Any other base
    reviews a slice and records it as the whole (#160). The writers (attest,
    the review bundle) refuse it; a fork that cannot be told is refused with
    the reason. A head no integration ref forks and one contains is an audit
    of a merged range: no fork bounds it, and any base stands (a forged ref
    at the head does not count while another ref still forks it). The gate
    judges existing records through `invalid_full_rounds`.

    The lagging rule of #429 does not apply here: it bounds a run's range, but a
    full round's base is the writer's question, and an `origin/main` forged onto
    the head must not turn the branch into an audit with any base (refute 2,
    test_attest). On the gate side nothing changes: a head an integration ref
    contains is outside the pushed range (`_integration_bounds`)."""
    return _fork_split(root, base, head)[0]


def _fork_split(root: Path, base: str, head: str
                ) -> tuple[str | None, str | None, str | None, str | None]:
    """`full_round_base_problem` as (why, ref, fork, kind): kind "ambiguous" (no one
    fork point), "unresolved" (no integration ref), "mismatch" (base is not the
    fork `fork` of head from `ref`), None when the base stands. The writers keep
    the text; only the gate's reading of a "mismatch" asks `_landed_base` (#540)."""
    try:
        found = _integration_base(root, head, lagging=False)
    except GitReadError as exc:
        return (f"a full round's base must be the one fork point of the head: {exc}",
                None, None, "ambiguous")
    if found is None and any(
            _git_bytes(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is not None
            and _git_bytes(root, "merge-base", "--is-ancestor", head, ref) is not None
            for ref in integration_refs(root)):
        return None, None, None, None  # no ref forks it, one contains it: an audit of a merged range
    if found is None:
        return ((f"a full round's base must be the fork point of {head[:12]} from the "
                 f"integration branch, and no integration ref resolves — fetch it; if the "
                 f"remote's default branch is not main/master, run `git remote set-head "
                 f"origin -a` so origin/HEAD names it"), None, None, "unresolved")
    ref, fork = found
    resolved = (_git_bytes(root, "rev-parse", "--verify", "-q", f"{base}^{{commit}}") or b"").strip()
    if resolved.decode(errors="replace") != fork:
        return ((f"base {base[:12]} is not the fork point {fork[:12]} of {head[:12]} from {ref} "
                 f"— a full round reviews the whole branch from the integration branch (Tier 3 "
                 f"needs one); a stacked branch rebases onto {ref} first — a review always "
                 f"covers the whole branch from its fork point"), ref, fork, "mismatch")
    return None, ref, fork, None


# --- a stacked base that landed rewritten (#540, E1) ------------------------------
# A stacked branch B reviewed from its base branch A's tip keeps that REVIEW line
# once A has landed — also when A was rebased or squashed before it landed, as long
# as the landed change is provably the same: an equal canonical patch digest of a
# landed first-parent span. Read only by the gate's and the train's reading of
# existing records; the writers stay strict (`full_round_base_problem`).
_LANDED_WALK_CAP = 2000  # first-parent commits walked on the integration ref
_LANDED_DIGEST_BUDGET = 256  # span name reads and span digests per record
_LANDED_SPAN_SLACK = 8  # a span may be this many commits longer than the base's range
_EMPTY_DIGEST = hashlib.sha256(b"").hexdigest()[:32]


def landing_ref(root: Path, ref: str | None) -> str | None:
    """The SHA of `ref` when it is a remote-tracking integration ref the base search
    trusts (a remote's default, `origin/main`, `origin/master`), read strictly as
    `refs/remotes/<ref>` — a local `refs/heads/origin/main` shadows the short name
    and never decides. None for any other ref, or when it does not resolve."""
    if not ref or ref not in {*_remote_defaults(root), *(f"origin/{n}" for n in INTEGRATION_NAMES)}:
        return None
    return _commit_sha(root, f"refs/remotes/{ref}")


def _history_unaltered(root: Path) -> bool:
    """Is the history git shows here the stored one? Not shallow (an explicit
    `false`), no graft or shallow file named in the environment, no `info/grafts`
    in the (common) git dir. Read fresh on every call; any failed read: no."""
    if any(name in os.environ for name in ("GIT_GRAFT_FILE", "GIT_SHALLOW_FILE")):
        return False
    if (_git_base(root, "rev-parse", "--is-shallow-repository") or b"").strip() != b"false":
        return False
    grafts = (_git_base(root, "rev-parse", "--git-path", "info/grafts") or b"").decode(
        errors="surrogateescape").rstrip("\r\n")
    return bool(grafts) and not os.path.lexists(os.path.join(str(root), grafts))


def _ancestry(root: Path, ancestor: str, descendant: str) -> bool | None:
    """`merge-base --is-ancestor`, unmemoized: True, False, or None when git did
    not answer (exit other than 0 or 1). git that cannot run raises."""
    try:
        r = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", ancestor, descendant],
                           capture_output=True, timeout=60, env=git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise start_failure("merge-base --is-ancestor", exc) from exc
    return {0: True, 1: False}.get(r.returncode)


def _landed_base(root: Path, base_sha: str, head_sha: str, ref_sha: str) -> bool:
    """Does a full round `base_sha..head_sha` stand although its base is not the
    head's fork point from the integration ref pinned at `ref_sha` — the base
    branch landed there rewritten, as the same change (#540, E1)? The caller pins
    `ref_sha` (`landing_ref`; the train: its boarding base).

    The preconditions are read fresh on every call: unaltered history
    (`_history_unaltered`), base != head, base an ancestor of head, and base NOT
    an ancestor of the ref (an exact-tip landing is valid already; a merge-landed
    base stays refused). Then the pure check `_landed_change`, memoized in `_PURE`
    by the three SHAs. git that cannot run raises GitUnavailable; every other
    failure refuses."""
    if not all(GIT_SHA.fullmatch(s or "") for s in (base_sha, head_sha, ref_sha)) or base_sha == head_sha:
        return False
    if not _history_unaltered(root):
        return False
    if _ancestry(root, base_sha, head_sha) is not True or _ancestry(root, base_sha, ref_sha) is not False:
        return False
    key = ("landed", _addressed(root, (base_sha, head_sha, ref_sha)))
    if key in _PURE:
        return _PURE[key]  # type: ignore[return-value]
    try:
        answer = _landed_change(root, base_sha, head_sha, ref_sha)
    except GitUnavailable:
        raise
    except (NoForkPoint, ValueError, GitReadError):
        answer = False  # an ambiguous or missing fork: refused, and definite
    if answer is not None:
        _PURE[key] = answer
    return bool(answer)


def _bookkeeping_only(names: set[str] | None) -> bool:
    return names is not None and all(_is_post_review_bookkeeping(n) for n in names)


def _landed_change(root: Path, base: str, head: str, ref: str) -> bool | None:
    """E1 on full SHAs: True — the change `fork_of_base..base` landed on `ref` as one
    first-parent span with the same non-empty canonical digest and is still there;
    False — it did not; None — a git read failed (refused, never memoized)."""
    fork_of_base = fork_point(root, ref, base)
    if fork_point(root, ref, head) != fork_of_base:
        return False  # the head carries an integration commit newer than the base's fork
    base_digest = canonical_diff_digest(root, fork_of_base, base)
    if base_digest is None:
        return None
    if base_digest == _EMPTY_DIGEST:
        return False  # a bookkeeping-only base proves nothing
    names = _names(_git_pure(root, (fork_of_base, base), "diff", "--name-only", "--no-renames",
                             "--ignore-submodules=none", "-z", fork_of_base, base, "--"))
    if names is None:
        return None
    base_names = {n for n in names if not _is_post_review_bookkeeping(n)}
    # the change is still on the ref: git merges the base into it with nothing to add
    auto = _auto_merge(root, ref, base)
    if auto is None:
        return None
    if not _bookkeeping_only(auto[1]):
        return False
    left = _names(_git_bytes(root, "diff", "--name-only", "--no-renames", "--ignore-submodules=none",
                             "-z", auto[0], ref, "--"))
    if left is None:
        return None
    if not _bookkeeping_only(left):
        return False  # reverted or edited again on the ref
    count = (_git_pure(root, (fork_of_base, base), "rev-list", "--count", f"{fork_of_base}..{base}")
             or b"").strip()
    if not count.isdigit():
        return None
    cap = _LANDED_WALK_CAP
    steps = min(int(count) + _LANDED_SPAN_SLACK, cap)
    walked = _git_pure(root, (ref, fork_of_base), "rev-list", "--first-parent", "--parents",
                       f"--max-count={cap + 1}", ref, f"^{fork_of_base}", "--")
    if walked is None:
        return None
    rows = [line.split() for line in walked.decode().splitlines() if line.strip()]
    if not rows or len(rows) > cap or len(rows[-1]) < 2:
        return False  # nothing landed, past the cap, or a root commit on the chain
    chain = [rows[-1][1], *(row[0] for row in reversed(rows))]  # oldest span start first
    touched: list[set[str]] = []
    for at in range(1, len(chain)):
        got = _names(_git_pure(root, (chain[at - 1], chain[at]), "diff", "--name-only", "--no-renames",
                               "--ignore-submodules=none", "-z", chain[at - 1], chain[at], "--"))
        if got is None:
            return None
        touched.append(got)
    # every span name read and every span digest spends the budget; spent: refused.
    # A path outside the base's touched by one step of the span cannot cancel out,
    # so such a span is skipped without asking git. Newest landing first.
    budget = _LANDED_DIGEST_BUDGET
    for end in range(len(chain) - 1, 0, -1):
        union: set[str] = set()
        counts: dict[str, int] = {}
        singles = 0  # paths outside the base's touched exactly once in the span
        for start in range(end - 1, max(-1, end - 1 - steps), -1):
            union |= touched[start]
            for n in touched[start]:
                if n in base_names or _is_post_review_bookkeeping(n):
                    continue
                counts[n] = counts.get(n, 0) + 1
                singles += 1 if counts[n] == 1 else -1 if counts[n] == 2 else 0
            if singles or not base_names <= union:
                continue
            if budget <= 0:
                return False
            budget -= 1
            span = _names(_git_pure(root, (chain[start], chain[end]), "diff", "--name-only", "--no-renames",
                                    "--ignore-submodules=none", "-z", chain[start], chain[end], "--"))
            if span is None:
                return None
            if {n for n in span if not _is_post_review_bookkeeping(n)} != base_names:
                continue
            if budget <= 0:
                return False
            budget -= 1
            digest = canonical_diff_digest(root, chain[start], chain[end])
            if digest is None:
                return None
            if digest == base_digest:
                return True
    return False


def push_base(root: Path, tip: str, remote_sha: str) -> str | None:
    """The commit a push of `tip` starts at, from what the push itself knows.

    A pre-push hook gets the remote's current SHA per ref line; the
    merge-base with it is the range the remote does not have yet. Nothing
    else stands in for it: not the LOCAL `main`, which a session can advance
    onto `tip`, and not `origin/main` either — a remote-tracking ref equal to
    `tip` empties the range just as the local one does, and a block rides
    through (downstream refutation, reproduced with a shallow clone). So a
    new ref (all-zero SHA), a value that is no git SHA, a SHA this clone
    lacks and a history without a common ancestor all answer None = cannot
    tell; the caller refuses, and the way out is to fetch first — the train
    and `finish.py` do."""
    if not GIT_SHA.fullmatch(remote_sha) or not remote_sha.strip("0"):
        return None
    if _git_bytes(root, "merge-base", "--is-ancestor", remote_sha, tip) is None:
        return None
    out = _git_bytes(root, "merge-base", tip, remote_sha)
    return out.decode(errors="replace").strip() if out is not None and out.strip() else None


def issue_claims_in_range(root: Path, tip: str = "HEAD", *, base: str | None = None,
                          strict: bool = False) -> list[Claim]:
    """Every claim the commits since the merge-base make (`_claims_in_message`),
    with the commit that makes it — the one reader of claims in a range, read
    from the local repo only, so the gate stays offline like its neighbours.
    A plan is this push's business when the push carries its file
    (`paths_in_flight`) or claims its issue here; both arms mean the same
    thing by "this push's proof". `strict`: a failing `git log` raises
    GitReadError instead of reading as "claims nothing"."""
    base = base or merge_base(root, tip)
    if base is None:
        return []
    out = _git_read(root, "log", "--reverse", "--format=%H%n%B%x00", f"{base}..{tip}", strict=strict)
    if out is None:
        return []
    claims: list[Claim] = []
    for record in out.decode(errors="replace").split("\0"):
        sha, _, body = record.strip().partition("\n")
        if not sha:
            continue
        subject = body.strip().splitlines()[0].strip() if body.strip() else ""
        claims += [Claim(number, sha, subject, kind) for number, kind in _claims_in_message(body)]
    return claims


def issue_refs_in_range(root: Path, tip: str = "HEAD", *, base: str | None = None,
                        strict: bool = False) -> set[int]:
    """The issue numbers the commits since the merge-base CLAIM as their own
    (`issue_claims_in_range`, without the commits)."""
    return {c.number for c in issue_claims_in_range(root, tip, base=base, strict=strict)}


def paths_in_flight(root: Path, tip: str = "HEAD", *, base: str | None = None,
                    strict: bool = False, no_renames: bool = False) -> set[str] | None:
    """Repo-relative paths this push carries: the committed range
    `{base}...HEAD`, nothing else. An unscoped "every active Tier 3 plan"
    reds every push in the repo for a plan the pusher does not own (measured
    downstream: a committed decision paper, tier 3, deliberately unimplemented,
    blocked an unrelated branch). Untracked, staged and modified files are
    deliberately NOT in flight: a push transports commits, and an uncommitted
    plan draft travels with nothing. `--no-optional-locks`: a gate must never
    take `index.lock` out from under a concurrent commit. `-z`, read by
    `_names`: git quotes a non-ASCII name without it, the quoted name matches
    no plan, and the plan read as somebody else's — a Tier 2 plan finished
    without a review (downstream refutation).

    No base is "nothing in flight" (the plan-anchored arms still run); a base
    whose diff git cannot list is None = cannot tell. Read as empty, a failing
    `git diff` (a missing tree object) made every plan somebody else's: finish
    called a Tier 2 plan without review ready, and a Tier 3 merge push went
    through without proof (downstream refutation). Callers treat None as
    "every active plan is in flight" and say so (a `strict` caller gets
    GitReadError instead)."""
    base = base or merge_base(root, tip)
    if base is None:
        if _git_bytes(root, "rev-parse", "--verify", f"{tip}^{{commit}}") is not None:
            if strict:
                raise GitReadError("no proper integration base; fetch the remote default branch")
            return None
        return set()  # unborn repositories carry no pushed commits
    # `no_renames`: both sides of a rename, as a deletion and an addition — a
    # pin on the old path still fires (the test selector asks for it)
    return _names(_git_read(root, "--no-optional-locks", "diff", "--no-ext-diff",
                            "--no-textconv", "--no-color", "--ignore-submodules=none",
                            "--name-only", "-z",
                            *(["--no-renames"] if no_renames else []),
                            f"{base}...{tip}", strict=strict))


IN_FLIGHT_UNKNOWN = ("git could not list the paths this push carries (`git diff "
                     "<base>...HEAD` failed)")


# --- the standing block: the latest verdict of a pushed work is `block` -----
# Observed downstream: round 2 of a Tier 1 work stood at `verdict=block`, and
# the push to main went through — the gate collected passes only, and every
# tier-keyed arm says "skip" below Tier 2. This arm is tier-blind: the
# latest verdict per work id counts (highest round; an equal round goes to
# the block), read from the commits of the pushed range, never the worktree.

def _verdict_key(work):
    """Canonical string key for a REVIEW work id: `#<n>` for issue refs (`42`, `#42`,
    `owner/repo#42`), `slug:<work>` for slugs; pre-normalized non-string keys (e.g.
    `tidy.py`'s tuples) pass through unchanged so sorting/equality never crashes."""
    if not isinstance(work, str):
        return work
    k = work_key(work)
    return f"#{k[1]}" if isinstance(k, tuple) else f"slug:{k}"


def latest_verdicts(records: list[dict], *, canonical: bool = False) -> dict:
    """The REVIEW record that stands per work id: the highest round; on
    equal rounds a block wins. `round` is the only order a line carries
    (shards have no global sequence), and an equal-round pair only exists
    where two reviews ran in parallel — there failing closed is right.
    With `canonical=True`, string keys are normalized via `_verdict_key` so
    `42` and `#42` merge into one work (P1.8)."""
    standing: dict = {}
    for fields in records:
        key = _verdict_key(fields["work"]) if canonical else fields["work"]
        current = standing.get(key)
        if current is None or _verdict_rank(fields) > _verdict_rank(current):
            standing[key] = fields
    return standing


def _verdict_rank(fields: dict) -> tuple[int, bool]:
    return int(fields["round"]), fields["verdict"] == "block"


# a journal folder `issue-<W>/` belongs to work W — it travels with a rebase,
# where a `head=` SHA does not
_ISSUE_SHARD = re.compile(re.escape(JOURNAL_DIR) + r"/issue-([^/]+)/")


def _record_identity(fields: dict) -> tuple[tuple[str, str], ...]:
    """What makes a REVIEW record the same record wherever it stands: all its fields."""
    return tuple(sorted(fields.items()))


class RangeRecords(NamedTuple):
    """The REVIEW records of a pushed range, read from `base` and `tip`."""

    seen: list[tuple[str, dict]]
    """(location, fields) of every record that stands at `base` or at `tip`."""
    at_base: list[dict]
    """The records at `base` — what the remote already holds."""
    added: list[dict]
    """The records `tip` holds more often than `base` does."""
    cap_readable: bool = True
    """Both snapshots could be parsed without hidden or malformed REVIEW lines."""


def _journal_blobs(root: Path, commit: str, *, strict: bool) -> list[tuple[str, str]]:
    """(path, blob SHA) of the journal shards at `commit` — `ls-tree -z`, no diff involved."""
    out = _git_read(root, "ls-tree", "-r", "-z", commit, "--", JOURNAL_DIR, strict=strict)
    if out is None:
        raise GitReadError(f"git ls-tree {commit} failed")
    blobs = []
    for raw in out.split(b"\0"):
        meta, tab, name = raw.partition(b"\t")
        parts = meta.split()
        rel = name.decode("utf-8", errors="surrogateescape")
        if not tab or len(parts) != 3:
            continue
        # a symlink's blob is the link text, a submodule is no blob: the records
        # they point at would not be read, and a block there would ride along.
        # Checked for EVERY entry under the journal, before the `.md` filter — a
        # symlinked folder, or the journal itself as a symlink, has no `.md` name
        if parts[0] != b"100644" and parts[0] != b"100755":
            raise GitReadError(f"{rel} at {commit[:12]} is a symlink or submodule in the journal "
                               f"(mode {parts[0].decode()}) — a shard must be a plain file")
        if record_kind(rel) == "journal":
            blobs.append((rel, parts[2].decode()))
    return blobs


def _blob_texts(root: Path, shas: list[str], *, strict: bool = False) -> dict[str, str]:
    """The text of each blob, read in ONE `cat-file --batch` (a base holds hundreds of shards)
    — once per run: a blob id names its content (`_PURE`, #398).

    Lenient by default: bytes that are no UTF-8 are replaced. `strict` raises GitReadError
    on such a blob instead — a reader for whom a broken file is unreadable, never silently
    readable (the feature registry at a base, v2.93). Each mode has its own cache key, so a
    lenient read never answers a strict one."""
    kind = "blob-strict" if strict else "blob"
    todo = [sha for sha in dict.fromkeys(shas) if (kind, str(root), sha) not in _PURE]
    if todo:
        try:
            result = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
                                    input="".join(f"{sha}\n" for sha in todo).encode(),
                                    capture_output=True, timeout=60, check=False, env=git_environment())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitReadError(f"git cat-file failed ({type(exc).__name__})") from exc
        if result.returncode != 0:
            raise GitReadError("git cat-file failed")
        data = result.stdout
        for sha in todo:
            header, _nl, data = data.partition(b"\n")
            parts = header.split()
            if len(parts) != 3 or parts[1] != b"blob" or not parts[2].isdigit() or len(data) <= int(parts[2]):
                raise GitReadError(f"git cat-file cannot read the blob {sha}")
            size = int(parts[2])
            try:
                text = data[:size].decode("utf-8", errors="strict" if strict else "replace")
            except UnicodeDecodeError as exc:
                raise GitReadError(f"the blob {sha} is no UTF-8 text ({exc.reason})") from None
            _PURE[(kind, str(root), sha)] = text
            data = data[size + 1:]
    return {sha: _PURE[(kind, str(root), sha)] for sha in shas}  # type: ignore[misc]


def range_records(root: Path, base: str, tip: str) -> RangeRecords:
    """ONE comparison of `base` and `tip` — the owner of "which REVIEW
    records does this push add, and which did it hold at all?".

    `added`: an identity (all fields) `tip` holds more often than `base` — a
    record that only moved to another shard keeps its count and adds nothing
    (a set difference lost a second identical `block` line downstream).
    `seen`: every record that stands at `base` or `tip`; a block among them
    stands until a pass AT `tip` clears it (`standing_block_findings`).

    Until v2.53 every commit of the range was read as well, so that a block
    the range deleted, or brought in and dropped again, still stood. Deleting
    a journal line is a visible diff, not a gap an agent slips through
    unnoticed; reading the whole range cost a walk per push and its own
    defects. Every git failure is a GitReadError, never an empty answer."""
    tip_sha = (_git_read(root, "rev-parse", "--verify", f"{tip}^{{commit}}", strict=True)
               or b"").decode().strip()
    order = [base, *([tip_sha] if tip_sha != base else [])]
    trees = {commit: _journal_blobs(root, commit, strict=True) for commit in order}
    texts = _blob_texts(root, sorted({sha for blobs in trees.values() for _rel, sha in blobs}))
    parsed = {sha: parse_review_lines(text) for sha, text in texts.items()}
    cap_readable = all(_cap_journal_readable(text, *parsed[sha]) for sha, text in texts.items())
    counts: dict[str, Counter] = {}
    seen: dict[tuple[tuple[str, str], ...], tuple[str, dict]] = {}
    for commit in order:
        count: Counter = Counter()
        for rel, sha in trees[commit]:
            for lineno, fields in parsed[sha][0]:
                identity = _record_identity(fields)
                count[identity] += 1
                seen.setdefault(identity, (f"{commit[:12]}:{rel}:{lineno}", fields))
        counts[commit] = count
    peak: Counter = Counter()
    for commit in order[1:]:
        peak |= counts[commit]
    added = [dict(identity) for identity, n in peak.items() if n > counts[base][identity]]
    at_base = [fields for _rel, sha in trees[base] for _lineno, fields in parsed[sha][0]]
    return RangeRecords(seen=list(seen.values()), added=added, at_base=at_base,
                        cap_readable=cap_readable)


def pushed_work_ids(root: Path, records: list[dict], in_flight: set[str] | None, *,
                    tip: str = "HEAD", base: str | None = None, strict: bool = False,
                    added: list[dict] | None = None) -> set[str]:
    """The work ids this push carries, from three anchors that survive each
    other's failure: a commit of the range claims the issue, the range adds
    a REVIEW record for the work (or a shard of the range sits in the work's
    own `issue-<W>/` folder), or a REVIEW line's `head=` lies in the range.

    A rebase breaks the third (the SHA changes) and the record anchor
    carries on — in the downstream incident the attest commit sat in the
    range. Only ADDED records anchor (`range_records`): a daily shard holds
    the lines of many works, and a touched shard must not pull every block
    in it into an unrelated push. `added` is `range_records(...).added` when
    the caller already compared the range."""
    base = base or merge_base(root, tip)
    carried = {str(number) for number in issue_refs_in_range(root, tip, base=base, strict=strict)}
    if base is None:
        return carried
    # only a shard the tip still holds travels with the work: a deletion (a
    # compact_journal fold, a prune) carries no record, and the blocks it held
    # stand through `range_records` anyway
    at_tip = {rel for rel, _sha in _journal_blobs(root, tip, strict=strict)}
    for rel in sorted((in_flight or set()) & at_tip):
        folder = _ISSUE_SHARD.match(rel) if record_kind(rel) == "journal" else None
        if folder:
            carried.add(folder.group(1))
    if added is None:
        try:
            added = range_records(root, base, tip).added
        except GitReadError:
            if strict:
                raise
            added = []
    carried |= {f["work"] for f in added}
    range_commits = _git_read(root, "rev-list", f"{base}..{tip}", strict=strict)
    if range_commits is not None:
        in_range = set(range_commits.decode(errors="replace").split())
        carried |= {f["work"] for f in records if f.get("head") in in_range}
    return carried


def _blocks(located: list[tuple[str, dict]], *, canonical: bool = False,
            capped: frozenset = frozenset()) -> dict[str, tuple[str, dict]]:
    """(location, record) of the block that stands per work — `latest_verdicts` over the list."""
    where = {id(fields): loc for loc, fields in located}
    return {work: (where[id(rec)], rec)
            for work, rec in latest_verdicts([fields for _loc, fields in located], canonical=canonical).items()
            if rec["verdict"] == "block" and _record_identity(rec) not in capped}


def _history_blocks(compared: RangeRecords, root: Path, tip: str = "HEAD") -> list[tuple[str, dict]]:
    """The records the history adds to the verdict at `tip`: the blocks it
    held, and the passes the remote already holds.

    Blocks count wherever they stood, passes only where they are pushed or
    already merged: a pass only the history holds (reverted, lost in a
    conflict, deleted from main) would otherwise clear a block. The passes
    at `base` join as they are: main already judged them, and a journal
    pruned after the merge does not reopen the work. The order is
    `latest_verdicts`' own, so a block of the range is cleared only by a
    LATER round. Changing a verdict in place (block → pass, same round) is
    refused: by its lines it cannot be told from two parallel reviews of one
    round whose block a merge dropped; whoever changes a verdict counts the
    round up."""
    blocks = [(loc, f) for loc, f in compared.seen if f["verdict"] == "block"]
    merged = [("base", f) for f in valid_passes(root, compared.at_base, tip)]
    return blocks + merged


def standing_block_findings(root: Path, tip: str = "HEAD", *, remote_sha: str | None = None,
                            refuse_unreadable: bool = True, allow_non_fast_forward: bool | None = None) -> list[str]:
    """The findings of a standing block: the latest verdict of a work the
    push of `tip` carries is `block`.

    Tier-blind and plan-blind on purpose — the tier-keyed arms of `check` all
    say "skip" below Tier 2. Four rules keep it honest about WHAT is pushed:

    - the records are read from commits, not the worktree: a `pass` that no
      commit carries clears nothing, an uncommitted `block` blocks nothing;
    - `tip` is the pushed commit, not whatever HEAD says;
    - the base comes first. With `remote_sha` (a hook's ref line) it is what
      the remote lacks (`push_base`), and a push whose base cannot be told
      is refused whether or not a block is in sight — the block may be
      exactly what the missing range would show. Without it, the
      integration-ref ladder of `merge_base` (strict); there a missing base
      only matters when `tip` shows a block;
    - the verdicts are those of `base` and of `tip` (`range_records`): a
      block that stands at either is cleared only by a pass at `tip` or at
      `base` (`_history_blocks`).

    Plans join issue and work id at every tier (`issue: #42` in a Tier 1
    plan lets `work=my-feature` follow a commit that says `(#42)`)."""
    texts = record_texts(root, RECORD_KINDS, ref=tip)
    if texts is None:
        return [f"cannot read the review records at {tip} — a push whose records cannot "
                f"be read is refused"] if refuse_unreadable else []
    at_tip: list[tuple[str, dict]] = []
    malformed: list[str] = []
    for rel, text in texts:
        if record_kind(rel) == "journal":
            parsed, errors = parse_review_lines(text)
            at_tip += [(f"{rel}:{lineno}", fields) for lineno, fields in parsed]
            # a line the parser cannot read is no `pass` and no `block`
            malformed += [f"{rel}:{lineno}: malformed REVIEW line — {message} — a push whose "
                          f"review records cannot be read is refused" for lineno, message in errors]
    if malformed:
        return malformed
    # an invalid pass clears no block (`invalid_records`)
    bad = invalid_records(root, [f for _loc, f in at_tip], tip)
    at_tip = [(loc, f) for loc, f in at_tip if id(f) not in bad or f["verdict"] != "pass"]
    if remote_sha is not None and GIT_SHA.fullmatch(remote_sha) and not remote_sha.strip("0"):
        # the remote has no such ref: this push creates main and carries its
        # whole history, so every work standing blocked at the tip is carried
        return [f"work {rec['work']}: the latest REVIEW is verdict=block (round {rec['round']}, "
                f"{loc}) and this push creates the integration branch with that work — a "
                f"later round with verdict=pass has to clear it before the merge"
                for _key, (loc, rec) in sorted(_blocks(at_tip, canonical=True).items())]
    if remote_sha is None:
        try:
            base, bases = merge_base(root, tip, strict=True), integration_refs(root)
        except GitReadError as exc:
            # an ambiguous fork point bounds no range: refused, blocks or not
            return [f"cannot determine the pushed range of {tip}: {exc}"]
    else:
        base = push_base(root, tip, remote_sha)
        if base is None and allow_non_fast_forward:
            common = _git_bytes(root, "merge-base", tip, remote_sha)
            base = common.decode().strip() if common else None
        bases = (f"the remote SHA {remote_sha or '(empty)'}",)
    if base is None:
        if remote_sha is None and not _blocks(at_tip, canonical=True):
            return []
        return [f"cannot determine the pushed range of {tip}: none of {', '.join(bases)} "
                f"resolves, and without the range neither the blocks it held nor the commit "
                f"that claims a work can be read — fetch the remote, then push again"]
    try:
        compared = range_records(root, base, tip)
        capped = frozenset()
        if allow_non_fast_forward is False:
            if remote_sha is not None:
                capped = plan_cap_identities(root, base, tip, compared, at_tip)
            else:
                try:
                    tip_sha = _commit_sha(root, tip)
                    found = _integration_base(root, tip_sha) if tip_sha else None
                    pinned = _commit_sha(root, found[0]) if found else None
                    if pinned and tip_sha:
                        snapshots = compared if pinned == base else range_records(root, pinned, tip_sha)
                        capped = plan_cap_identities(root, pinned, tip_sha, snapshots, at_tip)
                except GitReadError:
                    pass  # the ordinary standing verdict still applies
        standing = _blocks(at_tip + _history_blocks(compared, root, tip), canonical=True,
                           capped=capped)
        if not standing:
            return []
        in_flight = paths_in_flight(root, tip, base=base, strict=True)
        carried = pushed_work_ids(root, [f for _loc, f in at_tip + compared.seen], in_flight,
                                  tip=tip, base=base, strict=True, added=compared.added)
        claimed = issue_refs_in_range(root, tip, base=base, strict=True)
    except GitReadError as exc:
        return [f"cannot read the pushed range of {tip}: {exc} — a push whose range cannot be "
                f"read is refused (a standing block could ride along)"]
    plans = [(rel, text) for rel, text in texts
             if record_kind(rel) in ("plan", "plan-archive", "spec-plan")]
    dedated: dict[str, int] = {}
    for rel, _text in plans:
        key = DATE_PREFIX.sub("", plan_stem(rel))
        dedated[key] = dedated.get(key, 0) + 1
    for rel, text in plans:
        text = _unfenced(text)
        if claimed & _plan_issue_numbers(text):
            unique = dedated[DATE_PREFIX.sub("", plan_stem(rel))] == 1
            carried |= _plan_work_ids(plan_stem(rel), text, include_dedated=unique)
    carried_keys = {_verdict_key(w) for w in carried}
    return [f"work {rec['work']}: the latest REVIEW is verdict=block (round {rec['round']}, "
            f"{loc}) and this push carries that work — a later round with "
            f"verdict=pass has to clear it before the merge"
            for key, (loc, rec) in sorted(standing.items()) if key in carried_keys]


# #449: after three distinct blocking rounds on a work, starting a further round
# requires a cap-bound owner decision (`DECISION <YYYY-MM-DD> owner: round-cap
# work=<id> …`) or an explicit `REVIEW-EXCEPTION`.
ROUND_CAP = 3
PLAN_ROUND_CAP = 2


def _plan_cap_key(work: str):
    return work_key(work[:-5]) if work.endswith("-plan") else None


def _cap_journal_readable(text: str, records: list[tuple[int, dict]], errors: list) -> bool:
    if errors or "\ufffd" in text:
        return False
    if "<!--" not in text:
        return True
    visible, _ = parse_review_lines(readable(text))
    return [r for _, r in records] == [r for _, r in visible]


def _cap_groups(records: list[dict]) -> dict:
    groups: dict = {}
    for r in records:
        key = _plan_cap_key(r["work"])
        if key is not None:
            groups.setdefault(key, []).append(r)
    return groups


def _has_cap_rounds(records: list[dict]) -> bool:
    return {int(r["round"]) for r in records if r.get("phase") == "plan"} >= {1, PLAN_ROUND_CAP}


def _cap_plans_at(root: Path, ref: str) -> list[tuple[str, str, set]]:
    from attest_evidence import _records_at

    texts = _records_at(root, ref, PLAN_KINDS + ("plan-archive",), JOURNAL_DIR, ignore_design=True)
    if texts is None or any("\ufffd" in text for _, text in texts):
        raise GitReadError(f"cannot read the plan inventory at {ref[:12]}")
    return [(rel, text, {work_key(i) for i in _named_work(rel, text)}) for rel, text in texts]


def _plan_caps(root: Path, base: str, tip: str, base_records: list[dict], tip_records: list[dict],
               *, fork: str | None = None, invalid: dict[int, str] | None = None,
               work: str | None = None, tip_plans: list[tuple[str, str, set]] | None = None) -> dict[str, frozenset]:
    """Qualifying plan paths and exact block identities in a committed, pinned range."""
    groups = _cap_groups(tip_records)
    old = _cap_groups(base_records)
    cached = {} if tip_plans is None else {tip: tip_plans}

    def plans_at(ref: str):
        if ref not in cached:
            cached[ref] = _cap_plans_at(root, ref)
        return cached[ref]

    def owner(ref: str, key, records: list[dict], *, active: bool):
        plans = plans_at(ref)
        full_keys = {work_key(r["work"]) for r in records}
        if work is not None:
            full_keys.add(work_key(work))
        matches = [(rel, text, ids) for rel, text, ids in plans if key in ids]
        if len(matches) != 1 or any(full_keys & ids for _, _, ids in plans):
            return None
        rel, text, aliases = matches[0]
        if record_kind(rel) not in (("plan",) if active else ("plan", "plan-archive")):
            return None
        tier = plan_tier(text)
        if tier not in (2, 3) or any(int(r["tier"]) < tier for r in records):
            return None
        if any(m.group("mode") == "rebuild" for m in REPLAN_LINE.finditer(readable(text))):
            return None
        return rel, aliases

    result = {}
    for key, records in groups.items():
        if not _has_cap_rounds(records) or (
                work is not None and key not in _cap_work_keys(work, plans_at(tip))):
            continue
        rounds: dict[int, list[dict]] = {}
        for r in records:
            rounds.setdefault(int(r["round"]), []).append(r)
        if set(rounds) != {1, PLAN_ROUND_CAP}:
            continue
        blocks = [r for r in records if r["verdict"] == "block"]
        if any(r.get("phase") != "plan" or not {"bundle", "non-implementing"} <=
               set(r["independence"].split(",")) for r in blocks):
            continue
        winners = [max(rounds[rnd], key=_verdict_rank) for rnd in (1, PLAN_ROUND_CAP)]
        heads = [r["head"] for r in winners]
        if len(set(heads)) != PLAN_ROUND_CAP or any(
                r["head"] != heads[int(r["round"]) - 1] for r in blocks):
            continue
        review_base = winners[0]["base"]
        if any(r["base"] != review_base for r in blocks) or (fork is not None and fork != review_base):
            continue
        in_range = _unmerged_history(str(root), tip, (base,))
        if in_range is None:
            raise GitReadError("cannot read the incoming plan review range")
        if not set(heads) <= in_range:
            # Missing objects are unknown to the writer, known off-range objects are unsupported.
            if any(_commit_sha(root, head) is None for head in heads):
                raise GitReadError("cannot read a reviewed plan head")
            continue
        if invalid is not None:
            if any(id(r) in invalid for r in blocks):
                continue
        elif fork is not None:
            found = [_integration_base(root, head, lagging=False) for head in heads]
            if any(bounds is None or bounds[1] != review_base for bounds in found):
                continue
        else:
            try:
                if any(fork_point(root, base, head) != review_base for head in heads):
                    continue
            except ValueError as exc:
                raise GitReadError(str(exc)) from exc

        judged = owner(tip, key, blocks, active=False)
        if judged is None:
            continue
        reviewed = [owner(head, key, [r for r in blocks if r["head"] == head], active=True)
                    for head in heads]
        if any(plan is None for plan in reviewed):
            continue
        rel, tip_aliases = judged
        (path, first_aliases), (second_path, second_aliases) = reviewed
        if second_path != path or rel not in (path, f"{PLANS_ARCHIVE}/{Path(path).name}"):
            continue
        aliases = tip_aliases | first_aliases | second_aliases
        if aliases & (old.keys() | (groups.keys() - {key})):
            continue
        result[rel] = frozenset(_record_identity(r) for r in blocks)
    return result


def _cap_work_keys(work: str, plans: list) -> set:
    """Round keys associated with a requested plan, including equivalent issue spellings."""
    key = _plan_cap_key(work)
    return {key} | {alias for _, _, ids in plans if key in ids for alias in ids}


def _cap_identities(caps: dict[str, frozenset]) -> frozenset:
    return frozenset().union(*caps.values())


def plan_cap_identities(root: Path, base: str, tip: str, compared: RangeRecords,
                        at_tip: list[tuple[str, dict]], *, invalid: dict[int, str] | None = None) -> frozenset:
    if not compared.cap_readable:
        return frozenset()
    try:
        tip_sha = _commit_sha(root, tip)
        if tip_sha is None:
            return frozenset()
        # Keep train's pinned record ids. Include raw committed verdicts even when
        # an ordinary reader excluded an invalid pass from latest-verdict selection.
        records = [r for _, r in at_tip]
        already = {_record_identity(r) for r in (*records, *compared.at_base)}
        records.extend(r for _, r in compared.seen if _record_identity(r) not in already)
        return _cap_identities(_plan_caps(root, base, tip_sha, compared.at_base, records, invalid=invalid))
    except GitReadError:
        return frozenset()


def committed_plan_caps(root: Path, tip: str, *, texts: list[str] | None = None,
                        work: str | None = None,
                        jrel: str = JOURNAL_DIR) -> dict[str, frozenset]:
    """Use the ordinary branch fork for attest, dispatch and plan bundles."""
    from attest_evidence import _records_at

    def journal_at(ref: str) -> list[str]:
        shards = _records_at(root, ref, ("journal",), jrel)
        if shards is None:
            raise GitReadError(f"cannot read committed journals at {ref[:12]}")
        return [text for _, text in shards]

    tip_sha = _commit_sha(root, tip)
    if tip_sha is None:
        raise GitReadError(f"cannot read the plan cap tip {tip}")
    tip = tip_sha
    if texts is None:
        texts = journal_at(tip)
    parsed = [parse_review_lines(text) for text in texts]
    tip_records = [r for lines, _ in parsed for _, r in lines]
    candidates = {key for key, group in _cap_groups(tip_records).items() if _has_cap_rounds(group)}
    if not candidates:
        return {}
    tip_plans = None
    if work is not None and _plan_cap_key(work) not in candidates:
        tip_plans = _cap_plans_at(root, tip)
        if not candidates & _cap_work_keys(work, tip_plans):
            return {}
    if not all(_cap_journal_readable(text, *parsed_text) for text, parsed_text in zip(texts, parsed)):
        raise GitReadError("cannot use a malformed or unreadable committed plan review journal")
    found = _integration_base(root, tip)
    if found is None:
        if _integration_bounds(root, tip) != ():
            raise GitReadError("cannot establish the integration fork for the plan cap")
        return {}
    ref, fork = found
    base = _commit_sha(root, ref)
    if base is None or not GIT_SHA.fullmatch(base):
        raise GitReadError("cannot pin the integration snapshot")
    # The ref could have advanced between finding the fork and pinning the snapshot.
    try:
        if fork_point(root, base, tip) != fork:
            raise GitReadError("the integration fork changed while checking the plan cap")
    except ValueError as exc:
        raise GitReadError(str(exc)) from exc
    base_records = []
    for text in journal_at(base):
        lines, errors = parse_review_lines(text)
        if not _cap_journal_readable(text, lines, errors):
            raise GitReadError("cannot use a malformed or unreadable integration journal")
        base_records.extend(r for _, r in lines)
    # A caller's filtered passes must not hide a later committed verdict from the cap.
    return _plan_caps(root, base, tip, base_records, tip_records, fork=fork, work=work, tip_plans=tip_plans)


def round_work_ids(root: Path, work: str) -> set[str]:
    """Work ids belonging to the ONE plan `work` names for round counting — mirrors
    `attest.round_ids` so an archived phase-1 plan sharing an issue number does not
    lend its blocks to an active phase-2 plan."""
    if work.endswith("-plan"):
        return {work}
    key = work_key(work)
    plans = [(rel, _plan_work_ids(plan_stem(rel), _unfenced(text), include_dedated=True))
             for rel, text in (record_texts(root, PLAN_KINDS + ("plan-archive",)) or ())]
    hits = [(rel, ids) for rel, ids in plans if key in {work_key(i) for i in ids}]
    active = [(rel, ids) for rel, ids in hits if record_kind(rel) != "plan-archive"]
    cands = active if (isinstance(key, tuple) or active) else hits
    if len(cands) > 1:
        raw_leaf = _git_bytes(root, "symbolic-ref", "--short", "HEAD") or b""
        leaf = raw_leaf.decode("utf-8", errors="replace").strip().rsplit("/", 1)[-1]
        cands = [(rel, ids) for rel, ids in cands
                 if _slug_in_name(DATE_PREFIX.sub("", plan_stem(rel)), leaf)]
    return {work} | cands[0][1] if len(cands) == 1 else {work}


def round_gate_findings(root: Path, scope_base: str | None,
                        all_records: list[tuple[int, dict]],
                        all_texts: list[str]) -> tuple[list[str], list[str]]:
    """(#449 P1.4, P1.6) Check newly added REVIEW records in `scope_base..HEAD` for:
    1. Round-cap: a record whose round follows `ROUND_CAP` (3) or more distinct prior
       blocking rounds for that work requires a cap-bound owner decision or REVIEW-EXCEPTION.
    2. Plan-review chain: a `work=<id>-plan` pass claiming `round >= 2` requires every
       prior round `1 .. round-1` to be attested as `verdict=block` (or REVIEW-EXCEPTION).
    Scoped strictly to `range_records(root, scope_base, "HEAD").added` so historical
    records already on the integration branch never break (`migration: false`)."""
    if scope_base is None:
        if any(int(f["round"]) >= 2 for _ln, f in all_records):
            return [], ["round-cap and plan-review round chain not checked: no integration base "
                        "to bound added REVIEW records"]
        return [], []
    try:
        compared = range_records(root, scope_base, "HEAD")
    except GitReadError as exc:
        return [f"cannot check pushed REVIEW rounds: {exc}"], []
    if not compared.added:
        return [], []
    exceptions = review_exceptions(all_texts)
    parsed_all = [f for _ln, f in all_records]
    hard: list[str] = []
    for rec in compared.added:
        work = rec["work"]
        rnd = int(rec["round"])
        wkey = _verdict_key(work)
        if work.endswith("-plan"):
            base_work = work[:-len("-plan")]
            round_work_keys = {work_key(work)}
            cap_work_ids = {work} | (round_work_ids(root, base_work) if base_work else set())
            exc_keys = {wkey}
        else:
            expanded_ids = round_work_ids(root, work)
            round_work_keys = {work_key(i) for i in expanded_ids}
            cap_work_ids = expanded_ids
            exc_keys = {_verdict_key(i) for i in expanded_ids}
        if any((ek, rnd) in exceptions for ek in exc_keys):
            continue
        blocks = sorted({int(f["round"]) for f in parsed_all
                         if f["verdict"] == "block" and work_key(f["work"]) in round_work_keys})
        merged_pass = last_merged_pass_round(compared.at_base, round_work_keys)
        prior_blocks = [b for b in blocks if merged_pass < b < rnd]
        if len(prior_blocks) >= ROUND_CAP and not has_cap_owner_decision(all_texts, cap_work_ids):
            hard.append(
                f"work {work} round {rnd}: {len(prior_blocks)} prior blocking round(s) "
                f"({', '.join(map(str, prior_blocks))}) reached the {ROUND_CAP}-round cap "
                f"without a cap-bound owner decision — record "
                f"`DECISION <YYYY-MM-DD> owner: round-cap work={work} …` in the plan or "
                f"journal (or attest with --exception)")
        if work.endswith("-plan") and rec["verdict"] == "pass" and rnd >= 2:
            block_set = set(blocks)
            min_round = merged_pass + 1
            missing = [k for k in range(min_round, rnd) if k not in block_set]
            if missing:
                hard.append(
                    f"work {work} round {rnd}: plan-review pass claims round {rnd} without "
                    f"attested blocking round(s) {', '.join(map(str, missing))} — attest every "
                    f"prior plan-review block first (or record a REVIEW-EXCEPTION)")
    return hard, []


def last_merged_pass_round(base_records: Iterable[dict], work_keys: set) -> int:
    """Highest `round` of a `verdict=pass` record in `base_records` (which MUST come
    exclusively from the integration ref) whose `work_key` is in `work_keys`, else 0.
    Used to isolate phased-issue `ROUND_CAP` counts while keeping `round` strictly
    monotonic across phases."""
    rounds = [int(f["round"]) for f in base_records
              if f.get("verdict") == "pass" and work_key(f["work"]) in work_keys]
    return max(rounds) if rounds else 0


def merged_pass_round(root: Path, work_keys: set) -> int:
    """Read `last_merged_pass_round` exclusively from the integration ref's journal.
    Fails closed to 0 when no integration ref exists or the journal cannot be read."""
    try:
        ref = integration_ref(root)
    except GitReadError:
        return 0
    if not ref:
        return 0
    texts = record_texts(root, ("journal",), ref=ref)
    if texts is None:
        return 0
    base_records = [f for _rel, text in texts for _ln, f in parse_review_lines(text)[0]]
    return last_merged_pass_round(base_records, work_keys)


BOOKKEEPING = ".process-work/"


def _is_post_review_bookkeeping(rel: str) -> bool:
    """Paths whose edits after a REVIEW do not invalidate the reviewed code diff:
    `.process-work/`, `specs/<feature>/tasks.md`, top-level `NEWS*.md`/`CHANGELOG*.md`,
    and `changelog.d/*`. Shared by `_unreviewed_at()` and `canonical_diff_digest()`."""
    if rel.startswith(BOOKKEEPING):
        return True
    parts = rel.split("/")
    if len(parts) == 3 and parts[0] == SPECS_DIR and parts[1] and parts[2] == "tasks.md":
        return True
    if len(parts) == 2 and parts[0] == "changelog.d" and bool(parts[1]):
        return True
    if len(parts) == 1:
        if rel in ("NEWS.md", "CHANGELOG.md"):
            return True
        if (rel.startswith("NEWS-") or rel.startswith("CHANGELOG-")) and rel.endswith(".md"):
            return True
    return False


_DIFF_INDEX_LINE = re.compile(rb"^index [0-9a-f]+\.\.[0-9a-f]+(?P<mode> [0-7]+)?(?P<eol>\r?\n)?$")
_DIFF_HUNK_LINE = re.compile(rb"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@(?P<ctx> .*)?(?P<eol>\r?\n)?$")


def _split_lf_lines(data: bytes) -> list[bytes]:
    """Split raw git diff bytes strictly on LF (`\\n`), NEVER bare CR (`\\r`), so a
    source line containing `\\r@@ -1,1 +1,1 @@ payload` cannot masquerade as a diff
    hunk header."""
    if not data:
        return []
    parts = data.split(b"\n")
    out = [p + b"\n" for p in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def canonical_diff_digest(root: Path, base: str, tip: str, *, ignore_confirmations: bool = False) -> str | None:
    """Strict 32-hex SHA-256 digest of the non-bookkeeping diff `base..tip` that survives
    clean rebases without losing precision: pins canonical git diff settings across hosts,
    splits strictly on LF (no CR smuggling), preserves exact whitespace/indentation, file
    modes, symlinks, new/delete headers, hunk function context and binary hunks, normalizing
    ONLY header blob-hash pairs (`index <old>..<new>`) while keeping the mode suffix and
    hunk line numbers (`@@ -a,b +c,d @@`). An optional second comparison can leave out
    valid confirmation records added or edited after the review. Returns None if git
    cannot read the range."""
    base_id = _commit_id(root, base)
    tip_id = _commit_id(root, tip)
    if not base_id or not tip_id:
        return None
    raw_names = _git_pure(root, (base_id, tip_id), "diff", "--name-only", "--no-renames",
                          "--ignore-submodules=none", "-z", base_id, tip_id)
    changed = _names(raw_names)
    if changed is None:
        return None
    changed = {p for p in changed if not _is_post_review_bookkeeping(p)}
    if ignore_confirmations:
        changed -= _confirmation_paths(root, changed, tree=tip_id)
    paths = sorted(changed)
    if not paths:
        return hashlib.sha256(b"").hexdigest()[:32]
    diff = _git_pure(
        root, (base_id, tip_id),
        "-c", "diff.algorithm=myers",
        "-c", "diff.mnemonicPrefix=false",
        "-c", "diff.noprefix=false",
        "-c", "diff.renames=false",
        "-c", "core.quotePath=true",
        "diff", "--binary", "--no-renames", "--no-ext-diff", "--no-textconv",
        "--ignore-submodules=none", "-U3", base_id, tip_id, "--",
        *(f":(literal){p}" for p in paths),
    )
    if diff is None:
        return None
    h = hashlib.sha256()
    in_header = False
    in_binary = False
    for line in _split_lf_lines(diff):
        if line.startswith(b"diff --git "):
            in_header = True
            in_binary = False
            h.update(line)
            continue
        if in_header:
            if line.startswith(b"GIT binary patch"):
                in_header = False
                in_binary = True
                h.update(line)
                continue
            m_idx = _DIFF_INDEX_LINE.match(line)
            if m_idx:
                h.update(b"index" + (m_idx.group("mode") or b"") + (m_idx.group("eol") or b"\n"))
                continue
            m_hunk = _DIFF_HUNK_LINE.match(line)
            if m_hunk:
                in_header = False
                h.update(b"@@" + (m_hunk.group("ctx") or b"") + (m_hunk.group("eol") or b"\n"))
                continue
            h.update(line)
            continue
        if not in_binary:
            m_hunk = _DIFF_HUNK_LINE.match(line)
            if m_hunk:
                h.update(b"@@" + (m_hunk.group("ctx") or b"") + (m_hunk.group("eol") or b"\n"))
                continue
        h.update(line)
    return h.hexdigest()[:32]


# --- the size of a review (v2.94 E3) ------------------------------------------------
# One owner for what a size leaves out: the bundle's SIZE WARNING leaves out bookkeeping
# and lock files (SIZE_IGNORED); a fix pass and the journal's SIZE line leave out tests
# and changelogs too (`_fix_pass_counted`). Not the telemetry's `product_lines`, which
# counts a merge event's tests (process_kpis `_event`): a different measure.
SIZE_IGNORED = re.compile(r"^\.process-work/|(^|/)(package-lock\.json|uv\.lock|poetry\.lock|yarn\.lock|"
                          r"pnpm-lock\.yaml|Cargo\.lock|go\.sum)$")
_CHANGELOG_FRAGMENTS = re.compile(r"(^|/)changelog\.d/", re.IGNORECASE)
_TEST_DIRS = frozenset({"test", "tests", "spec", "specs", "__tests__"})
_TEST_NAME = re.compile(r"^(?:test_.+\..+|.+_test\..+|.+\.spec\..+|.+\.(?:vi)?test\..+|conftest\.py)$")


def _is_test_path(rel: str) -> bool:
    """A test file by path: a test directory segment or a test file name."""
    *dirs, name = rel.split("/")
    return any(d in _TEST_DIRS for d in dirs) or bool(_TEST_NAME.match(name))


def _fix_pass_counted(rel: str) -> bool:
    """A line a fix pass writes into the product: not a test, not what the SIZE WARNING
    leaves out (bookkeeping, lock files), no changelog or changelog fragment."""
    return not (_is_test_path(rel) or rel.startswith(BOOKKEEPING)
                or SIZE_IGNORED.search(rel) or _CHANGELOG_FRAGMENTS.search(rel)
                or rel.rsplit("/", 1)[-1].upper().startswith("CHANGELOG"))


def _numstat(out: bytes) -> list[tuple[str, int]]:
    """(path, changed lines) of `git diff --numstat -z` output; a binary counts 0.
    -z: a quoted non-ASCII name escaped a path filter. Each entry is
    "added\\tdeleted\\tpath"; a rename leaves the path empty and names the old
    and the new path in the next two fields."""
    entries = []
    fields = iter(out.decode(errors="surrogateescape").split("\0"))
    for field in fields:
        parts = field.lstrip("\n").split("\t", 2)
        if len(parts) < 3:
            continue
        path = parts[2]
        if not path:
            next(fields, None)
            path = next(fields, "")
        changed = int(parts[0]) + int(parts[1]) if parts[0].isdigit() and parts[1].isdigit() else 0
        entries.append((path, changed))
    return entries


class ReviewSize(NamedTuple):
    lines: int  # changed lines (added + deleted) outside `_fix_pass_counted`'s exclusions
    files: int  # the files they lie in, a binary or a pure move included


def review_lines(root: Path, base: str, head: str) -> ReviewSize | None:
    """The size of the reviewed change `base...head` (the REVIEW line's range: the whole
    branch at that round, not the round's delta) — `git diff --numstat -M`, without
    tests, bookkeeping, lock files and changelogs (`_fix_pass_counted`). A rename counts
    its edits, not twice its size. None when git cannot tell: no number is guessed."""
    out = _git_bytes(root, "diff", "--numstat", "-z", "-M", f"{base}...{head}")
    if out is None:
        return None
    kept = [changed for path, changed in _numstat(out) if _fix_pass_counted(path)]
    return ReviewSize(sum(kept), len(kept))


# --- the cost of a work per phase (v2.94 E2) ------------------------------------------
# `finish --apply` writes one COST line per phase into the journal, in a commit of its own
# right before the archive commit; attest walks through that commit (`_cost_only`), the
# telemetry reads the lines (`process_kpis cost`). No gate refuses or requires them. The
# reason comes last: it may carry `:` (`no-files:<glob>`, `partial: remote`).
# The telemetry module, rendered or not ("optional stays optional"): its readers count the
# SIZE and COST lines, so a project without it gets none.
TELEMETRY_MODULE = "scripts/process/process_kpis.py"
SIZE_LINE = re.compile(
    r"^SIZE work=(?P<work>(?!<)(?!TODO\b)\S+) round=(?P<round>\d+) "
    r"lines=(?P<lines>\d+) files=(?P<files>\d+)\s*$"
)
COST_LINE = re.compile(
    r"^COST work=(?P<work>\d+) phase=(?P<phase>[a-z]+) wall_seconds=(?P<wall>\d+) "
    r"tokens=(?P<tokens>\d+|-)"
    r"(?: in=(?P<input>\d+))?"
    r"(?: cr=(?P<cache_read>\d+))?"
    r"(?: cw=(?P<cache_write>\d+))?"
    r"(?: compactions=(?P<compactions>\d+))?"
    r"(?: not-measured: (?P<reason>\S.*?))?\s*$"
)


def cost_line(work: int, phase: str, wall_seconds: int, tokens: int | None, reason: str | None, *,
              input_tokens: int | None = None, cache_read: int | None = None,
              cache_write: int | None = None, compactions: int | None = None) -> str:
    """`COST work=<issue> phase=<p> wall_seconds=<n> tokens=<n>|- [in=<n>] [cr=<n>] [cw=<n>] [compactions=<n>] [not-measured: <reason>]` —
    `-` and the reason where the tokens are not (or only partly) measured, never a 0;
    optional breakdown fields are omitted whenever `tokens is None` (v2.105 P5.1)."""
    line = f"COST work={work} phase={phase} wall_seconds={wall_seconds} tokens={'-' if tokens is None else tokens}"
    if tokens is not None:
        if input_tokens is not None:
            line += f" in={input_tokens}"
        if cache_read is not None:
            line += f" cr={cache_read}"
        if cache_write is not None:
            line += f" cw={cache_write}"
        if compactions is not None:
            line += f" compactions={compactions}"
    return f"{line} not-measured: {reason or 'unknown'}" if reason or tokens is None else line


REMOTE_INTEGRATION_REFS = tuple(ref for ref in INTEGRATION_REFS if "/" in ref)


def _integration_ref(root: Path, tip: str = "HEAD") -> str | None:
    """The integration branch as it stands BEFORE this push. A ref that already
    contains HEAD cannot be that — pushing local `main` without an
    `origin/main` would otherwise exclude everything (downstream refutation);
    then there is no base, and the check stays conservative.

    The remote ref is the authority. A local main ahead of it counts only
    when all it adds are merges on its first-parent chain — a train that
    merged but has not pushed yet; measured against the stale origin, those
    passengers would read as unreviewed. Anything else a local main carries
    (a commit made on main by mistake, a `master` pointed at unreviewed work)
    is not integrated, and does not hide code (downstream refutation).

    A local main that merely lags behind a remote ref containing HEAD is no
    base either (`_lagging`, #429), except on the merge push.

    git that cannot run raises GitUnavailable (#430)."""
    if not repo_probe(root):
        return None
    holds = _holds_tip(root, tip)

    def usable(ref: str) -> bool:
        return holds(ref) is False
    remote_names = set(_remote_defaults(root)) | {f"origin/{n}" for n in INTEGRATION_NAMES}
    refs = integration_refs(root)
    lags = _lagging(root, lambda: [r for r in refs if r in remote_names and holds(r)])
    remote = next((r for r in refs if r in remote_names and usable(r)), None)
    for local in (r for r in refs if r not in remote_names and usable(r)):
        if lags(local, remote=False):
            continue
        if remote is None:
            return local
        if _git_base(root, "merge-base", "--is-ancestor", remote, local) is None:
            continue
        extra = _git_base(root, "rev-list", "--first-parent", "--no-merges", local, f"^{remote}")
        if extra is not None and not extra.strip():
            return local
    return remote


def _names(out: bytes | None) -> set[str] | None:
    """NUL-separated path names (`-z`): non-ASCII names arrive unquoted."""
    if out is None:
        return None
    # surrogateescape: a name that is not UTF-8 goes back to git byte for
    # byte; nothing but the empty field is dropped (a name of whitespace is a
    # name) — downstream refutation
    return {n for n in out.decode(errors="surrogateescape").split("\0") if n}


class History(NamedTuple):
    """What git says about one reviewed head and what is pushed — the facts
    `decide` judges. Gathered by `_history`, one field per case the review
    gate has met downstream (each one a patch before this table existed)."""
    git_error: bool = False           # git could not answer: fail closed
    shallow_missing: bool = False     # the head is not in a shallow clone
    in_history: bool = True           # False: the head is in no history here
    late: frozenset = frozenset()     # content at the tip that is no reviewed state
    fellow: tuple = ()                # (merge, paths): a train merge of another
    #                                   passenger that adds code of its own
    resolved: frozenset = frozenset()  # conflict resolutions in non-code paths the
    #                                    review keeps (#539, `_conflict_resolved`)


def decide(h: History, head: str) -> tuple[str, str]:
    """`("fresh", "")` or `("stale", reason)` — the whole staleness rule."""
    if h.git_error:
        return "stale", (f"cannot determine what changed after the reviewed head {head[:9]} "
                         f"(git did not answer) — not taken as reviewed")
    if h.shallow_missing:
        return "stale", (f"the reviewed head {head[:9]} is not in this shallow clone — cannot check "
                         f"the review; fetch the history (`git fetch --unshallow`)")
    if not h.in_history:
        return "stale", (f"the reviewed head {head[:9]} is not in this repository — the review "
                         f"covers nothing here; review again and attest the new head")
    if h.late:
        shown = sorted(h.late)
        return "stale", (f"code changed after the reviewed head ({', '.join(shown[:4])}"
                         f"{', …' if len(shown) > 4 else ''}) — the review does not cover it; "
                         f"re-review (`make_review_bundle.py --since <head>` shows the reviewer "
                         f"the delta) and attest the new head")
    if h.fellow:
        merge, paths = h.fellow[0]
        shown = sorted(paths)
        return "stale", (f"{'train merge ' + merge[:9] if merge else 'a train merge'} of another passenger adds code of its own "
                         f"({', '.join(shown[:4])}{', …' if len(shown) > 4 else ''}) — not this "
                         f"work's code, but no merge may carry code outside every review; rebuild the train")
    return "fresh", ""


def _entries(root: Path, tree: str, paths) -> dict[str, str] | None:
    """`path -> "<mode> <object>"` for each of `paths` present in `tree` (a
    commit or tree id); a path absent there is absent here. None when git
    cannot tell."""
    out: dict[str, str] = {}
    names = sorted(paths)
    for i in range(0, len(names), 200):
        raw = _git_pure(root, (tree,), "--literal-pathspecs", "ls-tree", "-z", tree, "--", *names[i:i + 200])
        if raw is None:
            return None
        for entry in raw.split(b"\0"):
            meta, _tab, name = entry.partition(b"\t")
            fields = meta.split()
            if len(fields) == 3:
                out[name.decode(errors="surrogateescape")] = f"{fields[0].decode()} {fields[2].decode()}"
    return out


def _confirmation_paths(root: Path, paths: set[str], entries: dict[str, str] | None = None,
                        *, tree: str = "") -> set[str]:
    """The regular files whose committed contents are owner confirmation records."""
    prefix = CONFIRMATIONS_DIR + "/"
    candidates = {path for path in paths if path.startswith(prefix) and path.endswith(".json")}
    if not candidates:
        return set()
    import critical_hold  # noqa: PLC0415 — uses the plan readers in this module

    if entries is None:
        entries = _entries(root, tree, candidates)
        if entries is None:
            return set()
    valid = set()
    for path in candidates:
        mode, _, oid = entries.get(path, "").partition(" ")
        if mode != "100644" or not GIT_SHA.fullmatch(oid):
            continue
        raw = _git_pure(root, (oid,), "cat-file", "blob", oid)
        if raw is not None and critical_hold.valid_confirmation(raw, path) is not None:
            valid.add(path)
    return valid


def _reviewed_merge(root: Path, base: str, heads: list[str]) -> tuple[str, frozenset[str]] | None:
    """(tree, conflicted paths) git makes of `base` merged with each of
    `heads` in turn — the state these reviews saw their change land in. A
    path that conflicted in any step is no reviewed state at all: git writes
    markers there, or one side's file where no marker fits (modify/delete,
    rename/delete, a file turned symlink — refutation of step B). A head
    that already contains the state fast-forwards, without `merge-tree`.
    Intermediate merges are written as unreferenced commits (`merge-tree`
    needs commits); gc takes them. None when git cannot tell."""
    key = ("merged", _addressed(root, (base, *heads)))
    if key[1] is not None and key in _PURE:
        return _PURE[key]  # type: ignore[return-value]
    current, conflicted = base, set()
    steps: list[tuple[str, str]] = []
    heads = list(dict.fromkeys(heads))
    # a head another reviewed head contains adds nothing — merging it first
    # would fix its conflicts with main in place before the later review
    # that resolved them (downstream shadow run: a later round reviewed the merge
    # of main, the first round's head conflicted with main)
    latest = [h for h in heads if not any(o != h and _is_ancestor(root, h, o) for o in heads)]
    for head in latest:
        if _is_ancestor(root, head, current):
            continue
        if _is_ancestor(root, current, head):
            current = head  # the head already carries this state: nothing to merge
            continue
        auto = _auto_merge(root, current, head)
        if auto is None:
            return None
        conflicted |= auto[1]
        if auto[1]:
            steps.append((current, head))
        made = _git_bytes(root, "-c", "user.name=review-gate", "-c", "user.email=review-gate@localhost",
                          "commit-tree", "--no-gpg-sign", auto[0], "-p", current, "-p", head,
                          "-m", "review gate: reviewed state")
        if made is None:
            return None
        current = made.decode().strip()
    out = _git_pure(root, (current,), "rev-parse", f"{current}^{{tree}}")
    if out is None:
        return None
    result = (out.decode().strip(), frozenset(conflicted))
    if key[1] is not None:
        _PURE[key] = result
        _PURE[("merged-steps", key[1])] = tuple(steps)
    return result


def _reviewed_merge_steps(root: Path, base: str, heads: list[str]) -> tuple[tuple[str, str], ...] | None:
    """The (ours, other) pair of every `_auto_merge` step that conflicted in the
    last `_reviewed_merge(root, base, heads)`; None when it is not known (a
    question by ref names is never kept)."""
    where = _addressed(root, (base, *heads))
    return _PURE.get(("merged-steps", where)) if where is not None else None  # type: ignore[return-value]


def _unreviewed_at(root: Path, head: str, head_base: str, judged: str, integ: str | None,
                   reviewed: tuple[tuple[str, str], ...], *,
                   resolved: set[str] | None = None) -> set[str] | None:
    """The paths of `judged` whose content is no reviewed state (see
    `_history`), bookkeeping aside; None when git cannot tell. With
    `resolved`, a conflict resolution in a non-code path moves from the answer
    into that set (#539, `_conflict_resolved`)."""
    met: list[str] = []
    whole_state: tuple | None = None  # (base, whole heads, state) where this head counts whole
    if integ:
        bases_out = _git_bytes(root, "merge-base", "--all", judged, integ)
        if bases_out is None:
            return None
        met = bases_out.decode(errors="replace").split()
    states: list[tuple[str, frozenset[str]]] = []
    partial: set[tuple[str, str]] = set()  # reviews that vouch for their own range only
    for base in met:
        # the commits the judged tip adds over this base: one walk, not one
        # question per review (downstream: hundreds of reviews per run)
        above = _git_pure(root, (judged, base), "rev-list", judged, f"^{base}")
        if above is None:
            return None
        above_ids = set(above.decode(errors="replace").split())
        whole: list[str] = []
        # this work's head counts whole where the tip carries it, or where its
        # review saw everything it adds over main; a head rebased away with a
        # base above main saw a slice only (refutation of step B)
        if head in above_ids or _is_ancestor(root, head, base) or \
                (head_base and _is_ancestor(root, head_base, base)):
            whole.append(head)
        elif head_base:
            partial.add((head_base, head))
        for other_base, other_head in reviewed:
            other = other_head if GIT_SHA.fullmatch(other_head or "") else _commit_id(root, other_head)
            if not other or other == head or other not in above_ids:
                continue  # not in what the tip adds: on main already, or elsewhere
            other_base = other_base if GIT_SHA.fullmatch(other_base or "") else _commit_id(root, other_base)
            if other_base and _is_ancestor(root, other_base, base):
                whole.append(other)  # it saw everything it adds over main
            else:
                partial.add((other_base, other))
        # a review whose base lies above main counts whole when that base is
        # itself reviewed content: what the whole reviews below it merge to,
        # bookkeeping aside (downstream shadow run: a work that reviewed its merge
        # of main recorded the previous work's attest commit as its base)
        promoted = True
        while promoted:
            promoted = False
            for other_base, other in sorted(partial):
                if not other_base:
                    continue  # a range nobody can name is no reviewed base
                inside = [w for w in whole if _is_ancestor(root, w, other_base)]
                # main as that base knew it: the tip may have met a newer one
                known = (_git_pure(root, (other_base, base), "merge-base", other_base, base) or b"").decode().strip()
                if not known:
                    continue  # no common history with main: it proves nothing
                below = _reviewed_merge(root, known, inside)
                if below is None:
                    return None
                differs = _names(_git_pure(root, (below[0], other_base), "diff", "--name-only", "--no-renames",
                                           "--ignore-submodules=none", "-z", below[0], other_base))
                if differs is None:
                    return None
                if not {p for p in differs | below[1] if not p.startswith(BOOKKEEPING)}:
                    partial.discard((other_base, other))
                    whole.append(other)
                    promoted = True
        merged = _reviewed_merge(root, base, whole)
        if merged is None:
            return None
        if head in whole:
            # git's own conflicts only: the synthetic `own` paths below are none
            whole_state = (base, tuple(whole), merged)
        if head not in whole:
            # without this head the state is main's for the paths it
            # changed: those must not pass as main's version (a revert)
            own = _names(_git_pure(root, (head_base, head), "diff", "--name-only", "--no-renames",
                                   "--ignore-submodules=none", "-z", head_base, head)) if head_base else set()
            if own is None:
                return None
            merged = (merged[0], merged[1] | frozenset(own))
        states.append(merged)
    if not met:
        states = [(head, frozenset())]  # no integration branch to meet: the head is all there is
    first, first_conflicted = states[0]
    changed = _names(_git_pure(root, (first, judged), "diff", "--name-only", "--no-renames",
                               "--ignore-submodules=none", "-z", first, judged))
    if changed is None:
        return None
    left = {p for p in changed | first_conflicted if not _is_post_review_bookkeeping(p)}
    if not left:
        return left
    at_tip = _entries(root, judged, left)
    if at_tip is None:
        return None

    def matched(paths: set[str], state: tuple[str, frozenset[str]]) -> set[str] | None:
        here = _entries(root, state[0], paths)
        if here is None:
            return None
        return {p for p in paths if p not in state[1] and at_tip.get(p) == here.get(p)}

    for state in states:
        hit = matched(left, state)
        if hit is None:
            return None
        left -= hit
        if not left:
            return left
    # a review that saw a range above main vouches for the paths that range
    # changed, merged with main as git merges it
    for other_base, other in sorted(partial):
        if not left:
            break
        saw = _names(_git_pure(root, (other_base, other), "diff", "--name-only", "--no-renames",
                               "--ignore-submodules=none", "-z", other_base, other))
        mine = left & saw if saw is not None else set()
        for base in met if mine else []:
            merged = _reviewed_merge(root, base, [other])
            hit = matched(mine, merged) if merged is not None else None
            if hit:
                left -= hit
    for p in sorted(p for p in left if record_kind(p) == "spec-plan"):
        if _records_since_review(root, p, judged, states):
            left.discard(p)
    left -= _confirmation_paths(root, left, at_tip)
    if resolved is not None and left and integ and len(met) == 1 and whole_state is not None:
        moved = _conflict_resolved(root, judged, integ, whole_state, left, at_tip)
        left -= moved
        resolved |= moved
    return left


CONFLICT_MARKER = re.compile(rb"^(?:<{7,}|>{7,})(?: |$)")
DOCS_DIR = "docs/"


def _conflict_resolved(root: Path, judged: str, integ: str, whole_state: tuple,
                       left: set[str], at_tip: dict[str, str]) -> set[str]:
    """The paths of `left` whose conflict resolution keeps the review (#539):
    git reported an in-place content conflict there when it merged the reviewed
    heads with main, and the path is no code for this check. Prose and media
    under `docs/` count as declared inert unless either side's configuration
    sets `docs_conflict_review: true`; other paths need `areas.inert` as the
    integration branch has it. Never `docs/process/` (ADRs included), a record,
    a Spec Kit plan or spec. Every doubt, and any error, keeps the path."""
    try:
        return _conflict_resolved_unguarded(root, judged, integ, whole_state, left, at_tip)
    except Exception:  # noqa: BLE001 — the rule only grants; it never decides on an error
        return set()


def _conflict_resolved_unguarded(root: Path, judged: str, integ: str, whole_state: tuple,
                                 left: set[str], at_tip: dict[str, str]) -> set[str]:
    import quiet  # noqa: PLC0415 — quiet imports this module at its top
    import testing_config  # noqa: PLC0415

    base, whole, state = whole_state
    candidates = set()
    for p in left & state[1]:
        parts = p.split("/")
        if p.startswith(quiet.PROTECTED_PATHS) or record_kind(p) is not None:
            continue
        if len(parts) == 3 and parts[0] == SPECS_DIR and parts[2] in (SPEC_PLAN, "spec.md"):
            continue
        candidates.add(p)
    if not candidates:
        return set()
    ref = _commit_id(root, integ)  # one ref for both configurations and `classify`
    if not ref:
        return set()
    configs = [testing_config.config_at_strict(root, ref), testing_config.config_at_strict(root, judged)]
    if any(cfg is None for cfg in configs):
        return set()
    if any(cfg.get("docs_conflict_review") is True for cfg in configs):
        candidates = {p for p in candidates if not p.startswith(DOCS_DIR)}
        implied: tuple[str, ...] = ()
    else:
        implied = ("docs/**",)
    if not candidates:
        return set()
    classes = quiet.classify(root, candidates, tip=judged, config_tree=judged, ref=ref,
                             implied_inert=implied, strict_config=True)
    candidates = {p for p in candidates if classes.get(p) == quiet.INERT_CLASS}
    if not candidates:
        return set()
    # an in-place content conflict: a regular file everywhere git merged it, no rename or copy
    steps = _reviewed_merge_steps(root, base, list(whole))
    if not steps:
        return set()
    trees = [base, state[0], *whole]
    for ours, other in steps:
        bases = _git_pure(root, (ours, other), "merge-base", "--all", ours, other)
        found = bases.decode(errors="replace").split() if bases is not None else []
        if len(found) != 1:
            return set()
        trees += [ours, other, found[0]]
        for side in (ours, other):
            moved = _copied_or_renamed(root, found[0], side)
            if moved is None:
                return set()
            candidates -= moved
    for tree in dict.fromkeys(trees):
        entries = _entries(root, tree, candidates)
        if entries is None:
            return set()
        candidates = {p for p in candidates if entries.get(p, "").startswith("100644 ")}
    kept = set()
    for p in candidates:
        mode, _sp, oid = at_tip.get(p, "").partition(" ")
        if mode != "100644" or not GIT_SHA.fullmatch(oid):
            continue
        raw = _git_pure(root, (oid,), "cat-file", "blob", oid)
        if raw is None or any(CONFLICT_MARKER.match(line) for line in raw.splitlines()):
            continue
        kept.add(p)
    return kept


def _copied_or_renamed(root: Path, old: str, new: str) -> set[str] | None:
    """Every source and destination of a rename or copy git finds from `old` to `new`."""
    out = _git_pure(root, (old, new), "diff-tree", "-r", "-z", "-M", "-C", "--name-status", old, new)
    if out is None:
        return None
    fields = out.decode(errors="surrogateescape").split("\0")
    named: set[str] = set()
    i = 0
    while i < len(fields):
        status = fields[i]
        if not status:
            i += 1
            continue
        if status[0] in "RC":
            named.update(fields[i + 1:i + 3])
            i += 3
        else:
            i += 2
    return named


def _records_since_review(root: Path, rel: str, judged: str,
                          states: list[tuple[str, frozenset[str]]]) -> bool:
    """Is the Spec Kit plan `rel` at `judged` — or, gone from there, its
    archived copy (`attest --archive`) — a reviewed state's version plus
    records only (`records_only`)? Unreadable is no."""
    def text(rev: str, path: str) -> str | None:
        raw = _git_bytes(root, "show", f"{rev}:{path}")
        # surrogateescape: a changed byte that is no UTF-8 stays a change
        return raw.decode("utf-8", errors="surrogateescape") if raw is not None else None
    after = text(judged, rel)
    if after is None:
        after = text(judged, f"{PLANS_ARCHIVE}/{rel.split('/')[1]}.md")
    if after is None:
        return False
    for commit, conflicted in states:
        before = text(commit, rel) if rel not in conflicted else None
        if before is not None and records_only(before, after):
            return True
    return False


def _matches_review_patch(root: Path, base: str, tip: str, patch: str) -> bool:
    return (canonical_diff_digest(root, base, tip) == patch
            or canonical_diff_digest(root, base, tip, ignore_confirmations=True) == patch)


def _history(root: Path, head: str, tip: str = "HEAD",
             reviewed: tuple[tuple[str, str], ...] = (), base: str = "",
             patch: str = "") -> History:
    """Step B of the review-gate teardown: what is pushed counts as reviewed
    where its content is a reviewed state, not where its history reads right.

    A path is reviewed when its content at the tip (mode and object) equals
    git's own merge of the integration branch where the tip last met it
    (every merge base of tip and integration ref) with the reviewed head and
    with every other clearing review's head the tip adds over it — a path
    that conflicted in that merge matches nothing, so every resolution is
    unreviewed. A review counts whole when the tip carries its head or its
    base lies on main; one whose base lies above main vouches only for the
    paths its range changed. Without an integration branch the head is the
    one reviewed state.

    So a rebase or a merge of main that applies cleanly keeps the review
    (#158), and several reviewed works git merges cleanly are reviewed
    together (downstream: three works on one branch, each editing the feature
    registry). Everything else is unreviewed: later commits — also one that
    sets a file back to main's version (refutation of step B: a partial
    revert of the reviewed change), any conflict resolution, a merge that
    keeps the branch's file where main had changed it or that throws the
    reviewed change away, evil merges.

    When a reviewed branch was cleanly rebased and force-pushed so the old
    pre-rebase `head` commit is absent on another clone, an optional `patch=`
    strict canonical diff digest (`canonical_diff_digest`) proves equivalence
    without relaxing whitespace, indentation, mode, symlink or binary fidelity
    (and preserving the `_auto_merge` anti-evil-merge check on `train/*`).

    On the merge train's staging branch every carrier of this work is judged
    at its own branch tip, and every train merge must be git's own merge:
    what a train merge adds is the carrier's code (`late`) or another
    passenger's (`fellow`). Any git failure is stale (fail closed), never a
    weaker answer (downstream #2439)."""
    error = History(git_error=True)
    head_id = _commit_id(root, head)
    if not head_id:
        if patch and PATCH_DIGEST.fullmatch(patch):
            tip_id = _commit_id(root, tip)
            if not tip_id:
                return error
            try:
                integ = _integration_ref(root, tip_id)
            except GitReadError:
                return error
            if integ:
                staging = tip == "HEAD" and (_git_bytes(root, "symbolic-ref", "--short", "-q", "HEAD") or b"") \
                    .decode(errors="replace").strip().startswith("train/")
                if staging:
                    walk = _git_bytes(root, "rev-list", "--first-parent", "--parents", tip_id, f"^{integ}")
                    if walk is None:
                        return error
                    chain = [ln.split() for ln in walk.decode(errors="replace").splitlines() if ln.strip()]
                    if chain and all(len(c) == 3 for c in chain):
                        carriers = []
                        for c in chain:
                            mb = _git_bytes(root, "merge-base", "--all", c[2], integ)
                            met_c = mb.decode(errors="replace").split() if mb is not None else []
                            if len(met_c) == 1 and _matches_review_patch(root, met_c[0], c[2], patch):
                                carriers.append(c)
                        if carriers:
                            fellow_p, carrier_own_p = [], set()
                            for merge, first, second in chain:
                                auto = _auto_merge(root, first, second)
                                if auto is None:
                                    return error
                                added = _names(_git_pure(root, (auto[0], merge), "diff", "--name-only", "--no-renames",
                                                         "--ignore-submodules=none", "-z", auto[0], merge))
                                if added is None:
                                    return error
                                added = {p for p in added | auto[1] if not p.startswith(BOOKKEEPING)}
                                if any(c[0] == merge for c in carriers):
                                    carrier_own_p |= added
                                elif added:
                                    fellow_p.append((merge, frozenset(added)))
                            return History(late=frozenset(carrier_own_p), fellow=tuple(fellow_p))
                else:
                    mb = _git_bytes(root, "merge-base", "--all", tip_id, integ)
                    met = mb.decode(errors="replace").split() if mb is not None else []
                    if len(met) == 1 and _matches_review_patch(root, met[0], tip_id, patch):
                        return History()
        return History(shallow_missing=True) if is_shallow(root) else History(in_history=False)
    tip_id = _commit_id(root, tip)
    if not tip_id:
        return error
    head_base = base if GIT_SHA.fullmatch(base or "") else _commit_id(root, base) if base else ""
    try:
        integ = _integration_ref(root, tip_id)
    except GitReadError:
        return error  # git cannot run: no integration branch is no "the head alone" (#430)
    judged, fellow, carrier_own = [tip_id], [], set()
    staging = tip == "HEAD" and (_git_bytes(root, "symbolic-ref", "--short", "-q", "HEAD") or b"") \
        .decode(errors="replace").strip().startswith("train/")
    if staging and integ:
        walk = _git_bytes(root, "rev-list", "--first-parent", "--parents", tip_id, f"^{integ}")
        if walk is None:
            return error
        chain = [ln.split() for ln in walk.decode(errors="replace").splitlines() if ln.strip()]
        if chain and all(len(c) == 3 for c in chain):  # the train's chain: two-parent merges only
            carriers = [c for c in chain if _is_ancestor(root, head_id, c[2])]
            if carriers:
                # every passenger tip that carries this work, as it boarded
                # (refutation: judging only the newest hid an older carrier's code)
                judged = [c[2] for c in carriers]
                for merge, first, second in chain:
                    auto = _auto_merge(root, first, second)
                    if auto is None:
                        return error
                    added = _names(_git_pure(root, (auto[0], merge), "diff", "--name-only", "--no-renames",
                                             "--ignore-submodules=none", "-z", auto[0], merge))
                    if added is None:
                        return error
                    added = {p for p in added | auto[1] if not p.startswith(BOOKKEEPING)}
                    if any(c[0] == merge for c in carriers):
                        carrier_own |= added
                    elif added:
                        fellow.append((merge, frozenset(added)))
    left: set[str] = set()
    resolved: set[str] = set()
    for one in judged:
        found = _unreviewed_at(root, head_id, head_base, one, integ, reviewed, resolved=resolved)
        if found is None:
            return error
        left |= found
    left |= carrier_own
    try:
        ref = integration_ref(root, tip)
        if ref and left:
            update = verify(root, ref, tip)
            if update['update'] and not update['errors'] and not update['migration']:
                left -= set(update['identical'])
    except (GitReadError, ValueError, OSError, subprocess.TimeoutExpired):
        pass  # unverifiable provenance never grants coverage
    # a path one carrier resolved and another left unreviewed is unreviewed
    return History(late=frozenset(left), fellow=tuple(fellow), resolved=frozenset(resolved - left))


def _unreviewed_paths(root: Path, head: str, tip: str = "HEAD",
                      reviewed: tuple[tuple[str, str], ...] = (), base: str = "",
                      patch: str = "") -> set[str] | None:
    """Paths of code in `tip` that no review covers — None when git cannot
    tell (the merge train's boarding judges a branch by this)."""
    h = _history(root, head, tip, reviewed=reviewed, base=base, patch=patch)
    if h.git_error or h.shallow_missing or not h.in_history:
        return None  # not "nothing unreviewed": the review covers none of it
    return set(h.late).union(*(paths for _m, paths in h.fellow))


def _auto_merge(root: Path, ours: str, other: str) -> tuple[str, set[str]] | None:
    """What git would have merged on its own: (tree, conflicted paths) — None
    when git cannot tell (an old git without `merge-tree --write-tree`). Once
    per pair and run."""
    where = _addressed(root, (ours, other))
    if where is not None and ("auto", where) in _PURE:
        tree, conflicted = _PURE[("auto", where)]  # type: ignore[misc]
        return tree, set(conflicted)
    merged = _auto_merge_uncached(root, ours, other)
    if merged is not None and where is not None:
        _PURE[("auto", where)] = (merged[0], frozenset(merged[1]))
    return merged


def _auto_merges(root: Path, pairs: list[tuple[str, str]]) -> None:
    """Fill `_auto_merge`'s memo for many pairs from ONE `merge-tree --stdin` (git
    2.40+; #398: a process per pair was 12 % of `train plan`). Only a clean exit with
    one answer per pair counts: in batch mode git stops at a line it cannot merge
    (exit 1, the answers before it on stdout). Anything else fills nothing, and
    `_auto_merge` asks per pair as before. A pair without full ids is never kept."""
    todo = list(dict.fromkeys((ours, other) for ours, other in pairs
                              if (where := _addressed(root, (ours, other))) is not None
                              and ("auto", where) not in _PURE))
    if not todo:
        return
    try:
        r = subprocess.run(["git", "-C", str(root), "merge-tree", "--write-tree", "--stdin", "--allow-unrelated-histories",
                            "--name-only", "-z", "--no-messages"],
                           input="".join(f"{ours} {other}\n" for ours, other in todo).encode(),
                           capture_output=True, timeout=60 * len(todo), check=False, env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return
    out = r.stdout.decode(errors="surrogateescape")
    # per pair `<status>\0<tree>\0<path>\0…\0`, each answer closed by one more `\0`
    records = out[:-2].split("\0\0") if out.endswith("\0\0") else []
    if r.returncode != 0 or len(records) != len(todo):
        return
    answers = []
    for record in records:
        status, *fields = record.split("\0")
        # the status (1 clean, 0 conflicts) only cross-checks the conflicted paths
        if not fields or status != ("0" if fields[1:] else "1"):
            return
        answers.append((fields[0].strip(), frozenset(fields[1:])))
    for pair, answer in zip(todo, answers):
        _PURE[("auto", _addressed(root, pair))] = answer


def _auto_merge_uncached(root: Path, ours: str, other: str) -> tuple[str, set[str]] | None:
    try:
        r = subprocess.run(["git", "-C", str(root), "merge-tree", "--write-tree", "--allow-unrelated-histories", "--name-only", "-z",
                            "--no-messages", ours, other], capture_output=True, timeout=60, env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode not in (0, 1):
        return None
    fields = [f for f in r.stdout.decode(errors="surrogateescape").split("\0") if f]
    if not fields:
        return None
    return fields[0].strip(), set(fields[1:])


def integration_conflict(root: Path, tip: str = "HEAD", branch: str = "",
                         parent: str | None = None) -> tuple[str | None, str | None]:
    """Does `tip` merge cleanly into the integration ref? (refusal, note) — the
    one owner of the conflict pre-check before a code review (#379): the bundle,
    `dispatch start --phase review` and the chain's pushed → review step ask
    here. A refusal names the conflicted paths and the remedy; a note says the
    merge could not be checked, against which base — never read as clean.
    Both None: it merges. Checked against the first resolving integration ref,
    never against an explicit review base: `parent` (a stacked branch's base)
    is only a suspect for the cause, as is any other branch `tip` forked from
    after main when none is named; `branch` is the reviewed branch's own name,
    whose older copies are no parent."""
    def commit(rev: str) -> str:
        return (_git_bytes(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}") or b"").decode().strip()

    ref = next((r for r in integration_refs(root) if commit(r)), None)
    if ref is None:
        return None, "conflict pre-check: could not check (no integration ref resolves) — not judged clean"
    base = commit(ref)
    head = commit(tip)
    merged = _auto_merge(root, base, head) if head else None
    if merged is None:
        why = f"{tip} names no commit here" if not head else _merge_tree_problem(root)
        return None, (f"conflict pre-check: could not check ({why}); base checked: {ref} at {base} "
                      f"— not judged clean")
    conflicted = sorted(merged[1])
    if not conflicted:
        return None, None
    shown = ", ".join(conflicted[:20]) + (f" and {len(conflicted) - 20} more" if len(conflicted) > 20 else "")
    found = _conflicting_parent(root, ref, base, head, set(conflicted), branch, parent)
    who = f"{branch} ({head[:12]})" if branch else f"{tip} ({head[:12]})"
    if found:
        cause, fork = found
        tip_merges = _auto_merge(root, base, commit(cause))
        if tip_merges is not None and not tip_merges[1] & set(conflicted):
            # the parent already merged main and resolved these paths (refute v2.87 r2):
            # rebasing onto it is the whole remedy — no rebase of the parent
            lead = (f"they come from its parent branch {cause}" if cause == parent else
                    f"the commits up to {fork[:12]}, which {cause} carries too, conflict")
            return (f"{who} does not merge into {ref} ({base[:12]}): conflicts in {shown} — {lead}; "
                    f"{cause} already resolves them: "
                    + (f"rebase this branch onto {cause}, then review" if cause == parent else
                       f"if this branch is stacked on {cause}, rebase it onto {cause}; otherwise merge "
                       f"{ref} into the branch and resolve them; then review")), None
        if cause == parent:
            return (f"{who} does not merge into {ref} ({base[:12]}): conflicts in {shown} — they come from "
                    f"its parent branch {cause}, which conflicts with {ref} itself; rebase {cause} onto "
                    f"{ref}, then this branch onto {cause}, then review"), None
        # a branch found by the graph alone: a parent, a child or a backup copy look the
        # same there (refute v2.87) — named as a suspect, with both remedies
        return (f"{who} does not merge into {ref} ({base[:12]}): conflicts in {shown} — the commits up to "
                f"{fork[:12]}, which {cause} carries too, already conflict; if this branch is stacked on "
                f"{cause}, rebase {cause} onto {ref}, then this branch onto it; otherwise merge {ref} into "
                f"the branch and resolve them; then review"), None
    return (f"{who} does not merge into {ref} ({base[:12]}): conflicts in {shown} — merge {ref} into "
            f"the branch and resolve them, then review"), None


def _merge_tree_problem(root: Path) -> str:
    """Why `_auto_merge` had no answer, as far as git's version tells."""
    found = re.search(rb"(\d+)\.(\d+)", _git_bytes(root, "version") or b"")
    if found and (int(found[1]), int(found[2])) < (2, 38):
        return f"git {found[1].decode()}.{found[2].decode()} has no `merge-tree --write-tree` (2.38+)"
    return "`git merge-tree --write-tree` gave no answer: an error or a timeout"


def _conflicting_parent(root: Path, ref: str, base: str, head: str, conflicted: set[str],
                        branch: str, parent: str | None) -> tuple[str, str] | None:
    """(ref, fork) of the branch `head` may be stacked on, whose shared commits
    with `head` already conflict with `ref` on these paths, or None. A suspect
    is a ref that `head` forked from later than from `ref` (the fork points
    differ, `process_git.fork_point`); the conflict must lie in the shared
    commits up to that fork, not in the suspect's own later work. Of several,
    the nearest fork wins. The graph cannot tell a parent from a child or a
    backup copy: only a named `parent` is asserted (refute v2.87)."""
    try:
        main_fork = fork_point(root, base, head)
    except ValueError:
        return None
    integration = set(integration_refs(root))
    if parent and parent not in integration:
        names = [parent]
    else:
        listed = (_git_bytes(root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes") or b"")
        names = []
        for full in listed.decode(errors="replace").split():
            name = full.removeprefix("refs/heads/").removeprefix("refs/remotes/")
            plain = name if full.startswith("refs/heads/") else name.split("/", 1)[-1]
            if name not in integration and plain not in ("HEAD", branch):
                names.append(name)

    def ancestor(a: str, b: str) -> bool:
        return _git_bytes(root, "merge-base", "--is-ancestor", a, b) is not None

    best: tuple[str, str] | None = None
    for name in names:
        sha = (_git_bytes(root, "rev-parse", "--verify", "-q", f"{name}^{{commit}}") or b"").decode().strip()
        if not sha or ancestor(head, sha) or ancestor(sha, base):
            continue  # the branch itself or one built on it; or already integrated
        try:
            fork = fork_point(root, sha, head)
        except ValueError:
            continue
        if fork == main_fork or not ancestor(main_fork, fork):
            continue  # forked from main where `head` did: no parent of it
        theirs = _auto_merge(root, base, fork)
        if theirs is None or not theirs[1] & conflicted:
            continue
        if best is None or ancestor(best[1], fork):
            best = (name, fork)
    return best


def name_status(out: bytes | None) -> list[tuple[str, str, str]] | None:
    """`--name-status -z` read as (status letter, source, path): the source is
    the old name of a rename or copy, else "". The one reader of that format —
    every tool that needs the status of a path asks here, with `-z`, decoded as
    `_names` decodes (without `-z` git quotes a non-ASCII name, and the quoted
    name matches no plan; downstream refutation). None when git failed."""
    if out is None:
        return None
    fields, i = out.decode(errors="surrogateescape").split("\0"), 0
    entries: list[tuple[str, str, str]] = []
    while i + 1 < len(fields) and fields[i]:
        letter = fields[i][:1]
        if letter in ("R", "C") and i + 2 < len(fields):
            entries.append((letter, fields[i + 1], fields[i + 2]))
            i += 3
        else:
            entries.append((letter, "", fields[i + 1]))
            i += 2
    return entries


def merged_work(root: Path, rel: str, passes: list[dict], ids: set[str], tier: int) -> bool:
    """Does this plan belong to work the integration branch already carries?
    The plan file is on the integration ref and every clearing review's head
    is in it. Only a note: its stale check still runs — later code no review
    has seen is unreviewed whatever plan it lands under (a refutation showed
    a skip let unreviewed follow-up work through); later code another review
    saw is covered by that review (`reviewed` in `_history`). git that cannot
    run answers no (#430): the plan stays under the gate's full duty."""
    try:
        integ = _integration_ref(root)
    except GitReadError:
        return False
    if integ is None or _git_bytes(root, "cat-file", "-e", f"{integ}:{rel}") is None:
        return False
    heads = [r["head"] for r in passes if r["work"] in ids and int(r["tier"]) >= min(tier, 3) and r.get("head")]
    return bool(heads) and all(
        _git_bytes(root, "merge-base", "--is-ancestor", h, integ) is not None for h in heads)


def _reviewed_heads(passes: list[dict], tier: int, known: set[str]) -> tuple[tuple[str, str], ...]:
    """(base, head) of every clearing CODE review at this plan's tier or
    above that records both, for work a plan names (`known`) — the commits of
    each range count as reviewed for any plan's stale check. A plan review
    (`work=<id>-plan`) saw no code, and a pass for work no plan names is
    nobody's review (refutation: both whitewashed unreviewed code)."""
    return tuple(dict.fromkeys((r["base"], r["head"]) for r in passes
                               if r.get("head") and r.get("base") and int(r["tier"]) >= min(tier, 3)
                               and r["work"] in known and not r["work"].endswith("-plan")
                               and r.get("mode", "full") == "full"))


def _known_work(root: Path, *, ref: str | None = None) -> set[str]:
    """Every work id any plan names — active, archived or Spec Kit. At a `ref`, a
    plan's ids are kept per path and blob (#398): the stem comes from the path."""
    kinds = PLAN_KINDS + ("plan-archive",)
    if ref is None:
        return set().union(*(_named_work(rel, text) for rel, text in record_texts(root, kinds) or []))
    known: set[str] = set()
    for rel, sha, text in _record_blobs(root, kinds, ref) or []:
        key = ("ids", str(root), rel, sha)
        if key not in _PURE:
            _PURE[key] = _named_work(rel, text)
        known |= _PURE[key]  # type: ignore[operator]
    return known


def _named_work(rel: str, text: str) -> frozenset[str]:
    """The work ids the plan at `rel` names."""
    stem = Path(rel).parent.name if rel.startswith(SPECS_DIR + "/") else Path(rel).stem
    return frozenset(_plan_work_ids(stem, _unfenced(text), include_dedated=True))  # an example is no id


_OWN_FAMILY_RULES: dict[tuple[str, str], tuple[int, dict, str]] = {}


def own_family_rule(root: Path, ref: str | None = None) -> tuple[int, dict, str]:
    """(tier from which only the project's own family clears, the evidence rules,
    problem) — `review_evidence.own_family_from_tier`, read where attest reads it: at
    the base (`ref`, else the integration ref), so a branch cannot lift the rule for
    itself (#241). 4: never. Kept per commit: a ref that moves is read anew."""
    from attest_evidence import review_policy  # noqa: PLC0415  (it imports this module)
    try:
        ref = ref or integration_ref(root) or "HEAD"
    except GitReadError as exc:  # an ambiguous fork point: the gate reports it as such
        return 4, {}, str(exc)
    key = (str(root), _commit_id(root, ref) or ref)
    if key not in _OWN_FAMILY_RULES:
        rules, problem = review_policy(root, ref)
        _OWN_FAMILY_RULES[key] = (4, {}, problem) if problem else (int(rules["own_family_from_tier"]), rules, "")
    return _OWN_FAMILY_RULES[key]


def own_family(passes: list[dict], rules: dict) -> list[dict]:
    """The passes by the project's own family (`review_evidence.ranks`): a ranked model,
    or the bare family name `/review` records (`--model <family>`: `claude` for
    `claude-opus`). Another family's (`families`) and an unknown model's are left out.
    A bare name stays classless — a plan review still needs the concrete id (attest)."""
    from attest_evidence import model_class  # noqa: PLC0415
    ranks = rules["ranks"]

    def own(model: str) -> bool:
        cls = model_class(model, ranks, rules["families"])
        if cls is not None:
            return cls[1] is not None
        return bool(model) and any(prefix.startswith(model + "-") for prefix in ranks)

    return [r for r in passes if own(r.get("model") or "")]


def clearing_passes(root: Path, passes: list[dict], tier: int, ref: str | None = None) -> list[dict]:
    """The passes that may clear a plan of this tier and prove its code current — the one
    answer for the gate, finish.py and the train (#241): from `own_family_from_tier` on
    only the own family's; below it, all. An unreadable policy applies no rule (attest,
    which reads the same policy, refuses every pass then)."""
    own_from, rules, _problem = own_family_rule(root, ref)
    return own_family(passes, rules) if applies_own_family(tier, own_from) else passes


def applies_own_family(tier: int, own_from: int) -> bool:
    """4 means never — also for a plan on an extended downstream scale (tier 4/5),
    which clears at the gated ceiling of 3 like everywhere else (`_cleared`)."""
    return own_from < 4 and min(tier, 3) >= own_from


def plan_moves(root: Path, base: str, tip: str = "HEAD") -> dict[str, tuple[str, str | None]]:
    """The plan files `base..tip` brings to their path — `{path: (status, source)}` from
    `git diff --raw -M` (plans and specs, Markdown only): `A` added (no source), `M`/`T`
    changed in place (source: itself), `R`/`C` renamed or copied (source: where it stood,
    content changed or not), `R=` a rename with the same blob."""
    out = _git_bytes(root, "diff", "--raw", "-M", "-z", base, tip, "--", PLANS_ACTIVE, SPECS_DIR)
    moved: dict[str, tuple[str, str | None]] = {}
    if out is None:
        return moved
    parts = out.decode("utf-8", "surrogateescape").split("\0")
    i = 0
    while i < len(parts) - 1:
        meta = parts[i].split()  # ':<mode> <mode> <blob> <blob> <status>'
        if len(meta) < 5:
            break
        old_blob, new_blob, status = meta[2], meta[3], meta[4]
        if status[:1] in ("R", "C"):
            src, dst = parts[i + 1], parts[i + 2]
            i += 3
            if dst.endswith(".md"):
                kind = "R=" if status[:1] == "R" and old_blob == new_blob else status[:1]
                moved[dst] = (kind, src)
        else:
            path = parts[i + 1]
            i += 2
            if path.endswith(".md") and status[:1] in ("A", "M", "T"):
                moved[path] = ("A", None) if status[:1] == "A" else (status[:1], path)
    return moved


def plans_moved_in(root: Path, base: str) -> dict[str, str | None]:
    """The plan files this push brings to their path — `{path: where it stood at the
    fork point}` (`plan_moves`). Only a rename with the same blob keeps its base path; a
    file added, or renamed with any change to its content, is new (None); one changed
    in place stays itself. A known limit: a plan rewritten in place keeps its path, and
    with it its age."""
    return {path: (src if kind in ("R=", "M", "T") else None)
            for path, (kind, src) in plan_moves(root, base).items()}


def _judged_plan_path(rel: str) -> bool:
    """A path where an arm of this gate judges a plan: an active plan, a plan
    directly in the archive, or a Spec Kit plan — never a design document."""
    if Path(rel).name.startswith("design-"):
        return False
    kind = record_kind(rel)
    if kind == "plan-archive":  # the archive arm reads archive/*.md, nothing deeper
        return rel.startswith(PLANS_ARCHIVE + "/") and "/" not in rel[len(PLANS_ARCHIVE) + 1:]
    return kind in PLAN_KINDS


def plans_deleted(root: Path, base: str) -> list[str] | None:
    """The plans under work (`PLAN_KINDS`, design documents aside) the fork point has
    and this push takes out of every arm's sight — `git diff --raw -M` over the plan
    homes: deleted, or moved where no arm judges a plan (`notes.txt`, `plans/old/`,
    `archive/2026/`, a `design-` name). A move into the archive or a rename within the
    plans is judged where it went; a plan deleted while the archive gains its name
    is such a move, edited past rename detection (#251, refute v2.75 r1). None when
    git cannot tell."""
    out = _git_bytes(root, "diff", "--raw", "-M", "-z", base, "HEAD", "--", PLANS_ACTIVE, SPECS_DIR)
    if out is None:
        return None
    parts = out.decode("utf-8", "surrogateescape").split("\0")
    gone: list[str] = []
    i = 0
    while i < len(parts) - 1:
        meta = parts[i].split()
        if len(meta) < 5:
            break
        status, path = meta[4], parts[i + 1]
        if status[:1] in ("R", "C"):
            target = parts[i + 2]
            i += 3
            if status[:1] == "R" and _judged_plan_path(path) and not _judged_plan_path(target):
                gone.append(path)
            continue
        i += 2
        if status[:1] == "D" and _judged_plan_path(path) and record_kind(path) in PLAN_KINDS \
                and not (root / PLANS_ARCHIVE / Path(path).name).is_file():
            gone.append(path)
    return sorted(gone)


def plan_changed_meaning(root: Path, base: str, rel: str) -> bool:
    """Did an edit change what a plan is — its tier or the work it names — against
    the fork point? A typo fix or a link sweep does not."""
    before = _show(root, base, rel)
    path = root / rel
    if before is None or not path.is_file():
        return True
    now = path.read_text(encoding="utf-8", errors="replace")
    stem = plan_stem(rel)
    return (plan_tier(_unfenced(before)) != plan_tier(_unfenced(now))
            or _plan_work_ids(stem, _unfenced(before), include_dedated=True)
            != _plan_work_ids(stem, _unfenced(now), include_dedated=True))


def own_family_missing(rel: str, tier: int, own_from: int) -> str:
    return (f"{rel}: tier {tier} plan is cleared only by passes outside this project's own model "
            f"family — from tier {own_from} a pass by a model `review_evidence.ranks` places must clear "
            f"it and cover the current code (`review_evidence.own_family_from_tier`, model-policy.json)")


def no_clearing_review(rel: str, tier: int, ids) -> str:
    """The one wording of "this plan's review is missing" — with both ways out,
    so no site names only one (the gate and finish.py ask here)."""
    work = sorted(ids)
    pick = min(work, key=lambda i: (len(i), i)) if work else "<id>"
    return (f"{rel}: tier {tier} plan has no clearing REVIEW (verdict=pass, work in {work}, "
            f"tier>={min(tier, 3)}). Two ways out: review it and attest (attest.py --work {pick} "
            f"--tier {min(tier, 3)} … --verdict pass), or record the exception in the plan: "
            f"'review-waived: <reason> #<issue>' (journal-state-plans.md)")


def _claim_origin(claim: Claim) -> str:
    """The claiming commit and how it claims (`Claim.kind`)."""
    who, n = f"`{claim.sha[:9]} {claim.subject}`", claim.number
    if claim.kind == "subject":
        return f"{who} claims #{n} with `(#{n})` at the end of its subject (commits.md)"
    return f"{who} closes #{n}"


def claim_note(claim: Claim, passenger_plans: list[str] | None = None) -> str:
    """The claiming commit and the way out by kind (#424 Fall 2): a reference
    written as a claim pulls a foreign plan into this push. A `Closes #N` of a
    `train: merge <b>` the train wrote from passenger `b`'s plan
    (`passenger_plans`, when the merge archives it): the review is `b`'s."""
    n = claim.number
    if claim.kind == "subject":
        return (f"{_claim_origin(claim)}; if it only refers to #{n}, reword it to `see #{n}` "
                f"— otherwise review #{n}'s plan for it")
    train = _TRAIN_MERGE.match(claim.subject)
    if train:
        plan = f" {', '.join(passenger_plans)}" if passenger_plans else ""
        return (f"{_claim_origin(claim)}: the train wrote it from passenger `{train.group(1)}`'s "
                f"plan{plan}, so the review is `{train.group(1)}`'s to clear")
    return f"{_claim_origin(claim)}; if it does not, drop the closing word"


def _plans_archived_by(root: Path, sha: str) -> set[str]:
    """The archived plans a merge adds against its first parent — a train merge
    settles its passenger's plans there. Unreadable: none, the note then names
    the passenger alone."""
    return _names(_git_bytes(root, "diff", "--name-only", "--no-renames", "--diff-filter=A", "-z",
                             f"{sha}^1", sha, "--", PLANS_ARCHIVE)) or set()


def _residue(rel: str) -> str:
    return (f"{rel}: belongs to work already merged (its reviewed head is on the integration "
            f"branch) — later changes are not its code; archive the plan (a merge that "
            f"carries a cleared plan archives it)")


def stale_review(root: Path, passes: list[dict], ids: set[str], tier: int,
                 in_flight: set[str] | None = None,
                 reviewed: tuple[tuple[str, str], ...] = (), *,
                 resolved: set[str] | None = None) -> str | None:
    """Why the clearing reviews of a plan no longer cover the code — None when
    one of them still does.

    A pass records the `head` it reviewed; `_history` compares what is
    pushed with the states that head makes reviewed, and `decide` words the
    verdict. Bookkeeping
    (journal, plans) is exempt: the attestation commit itself lands after the
    reviewed head. Fails closed: git errors and a head missing from a shallow
    clone are stale, not current.

    A pass without `head` (older records) counts as current only when no
    pass for the work has one. `in_flight` is kept for callers and no longer
    narrows the check: the range above is the push's own code, and an empty
    set must never mean "nothing to check".

    `resolved` collects the conflict resolutions in non-code paths the pass
    that keeps the review covered (#539) — none when the review is stale."""
    req = min(tier, 3)
    clearing = [r for r in passes if r["work"] in ids and int(r["tier"]) >= req]
    if not clearing:
        return None
    with_head = [r for r in clearing if r.get("head")]
    if not with_head:
        # a headless (older) pass counts only while no pass for the work —
        # of any tier — records a head
        if any(r.get("head") for r in passes if r["work"] in ids):
            return "no clearing REVIEW pass records the reviewed head, and a pass that does exists — attest the current head"
        return None
    reason = None
    for r in with_head:
        h = _history(root, r["head"], reviewed=reviewed, base=r.get("base") or "", patch=r.get("patch") or "")
        verdict, why = decide(h, r["head"])
        if verdict == "fresh":
            if resolved is not None:
                resolved |= h.resolved
            return None
        reason = why
    return reason


def conflict_kept_note(paths: set[str]) -> str:
    """The one soft note of a push whose review a docs conflict resolution kept (#539)."""
    shown = sorted(paths)
    return (f"conflict resolution in non-code paths kept the review: {', '.join(shown[:6])}"
            f"{', …' if len(shown) > 6 else ''}; the gates ran on this push")


def issues_on_integration(root: Path, limit: int = 2000) -> set[int]:
    """Issue numbers claimed (closing trailer or `(#N)` subject) by commits
    already on the integration branch — the record of what was merged."""
    for ref in integration_refs(root):
        out = _git_bytes(root, "log", "--format=%B%x00", f"-{limit}", ref)
        if out is not None:
            return {number for message in out.decode(errors="replace").split("\0")
                    for number, _kind in _claims_in_message(message)}
    return set()


def passed_issues_on_integration(root: Path) -> set[int]:
    """Issue numbers whose standing verdict (`latest_verdicts`) in the journal at the
    integration ref is `verdict=pass` with `tier >= 2` (fail-closed empty set when
    unreadable). Distinguishes phased-issue follow-ups from unreviewed or blocked merges."""
    try:
        ref = integration_ref(root)
    except GitReadError:
        return set()
    if not ref:
        return set()
    texts = record_texts(root, ("journal",), ref=ref)
    if texts is None:
        return set()
    base_records = [f for _rel, text in texts for _ln, f in parse_review_lines(text)[0]]
    standing = latest_verdicts(base_records, canonical=True)
    out: set[int] = set()
    for f in standing.values():
        if f.get("verdict") == "pass" and int(f["tier"]) >= 2:
            k = work_key(f["work"])
            if isinstance(k, tuple):
                out.add(k[1])
    return out


def declared_issue_numbers(text: str) -> list[int]:
    """The issue numbers a plan or spec declares, in file order — bare `7`,
    `#7`, `owner/repo#7` or an issue URL; `issue: none` declares nothing."""
    numbers: list[int] = []
    for m in ISSUE_DECL.finditer(text):
        tok = m.group(1)
        if tok.isascii() and tok.isdigit():
            numbers.append(int(tok))
            continue
        parsed = parse_issue_ref(tok)
        if parsed is not None:
            numbers.append(parsed[1])
    return numbers


def _plan_issue_numbers(text: str) -> set[int]:
    """The issue numbers a plan declares — the join between a pushed commit
    and the tier only the plan knows."""
    return set(declared_issue_numbers(text))


def spec_dir_issue(fdir: Path) -> int | None:
    """A spec directory's issue: spec.md's `issue:` first (issue-before-spec),
    plan.md's as fallback — the one owner (publish_and_prune --stage and
    process_context ask it). A file's FIRST `issue:` line decides: unparseable
    there (`GH-12`, `none`) is None, never a later line or plan.md — refute: a
    spec snapshot went to the plan's issue instead of being refused."""
    for name in ("spec.md", "plan.md"):
        p = fdir / name
        m = ISSUE_DECL.search(p.read_text(encoding="utf-8", errors="replace")) \
            if p.is_file() else None
        if m:
            numbers = declared_issue_numbers(m.group(0))
            return numbers[0] if numbers else None
    return None


_LOCAL_ISSUE = re.compile(r"^#?(\d+)[.,;:]?$")


def local_issue_numbers(text: str) -> set[int]:
    """The issues of THIS repository a plan declares (`issue: #7`, `issue: 7`).
    `issue: other/repo#7` is another repository's #7 — a `Closes #7` in this
    repository would close the wrong issue (refutation)."""
    return {int(m.group(1)) for d in ISSUE_DECL.finditer(text)
            for m in [_LOCAL_ISSUE.match(d.group(1))] if m}


def own_plans(root: Path, base: str, tip: str, issues: set[str], read, pathspec: tuple[str, ...],
              is_plan, *, strict: bool = False, fork: str | None = None) -> list[tuple[str, str, bool]] | None:
    """The plans `tip` changes over `base` that are the branch's own, as
    (path, unfenced text, added) — the one rule dispatch and the train ask
    (#204). Own is a plan the branch adds (git's rename detection: one it only
    renamed is new only when its issues changed), or one already on the base
    that declares one of the branch's `issues` (`added` False); a deleted plan
    never. `read(rel)` gives the text at the tip, None when there is none (the
    caller records an unreadable plan); None when git cannot list the plans.
    Strict discovery refuses unreadable candidates and rename sources. A
    caller that already resolved the fork can supply it."""
    entries = name_status(_git_bytes(root, "diff", "--name-status", "-M", "-z", f"{base}...{tip}",
                                     "--", *pathspec))
    if entries is None:
        return None
    own: list[tuple[str, str, bool]] = []
    for letter, source, rel in entries:
        if letter == "D" or not is_plan(rel):
            continue
        text = read(rel)
        if text is None:
            if strict:
                return None
            continue
        plain = _unfenced(text)
        added = letter == "A"
        if letter == "R" and source:
            # git pairs a deleted old plan with a new, similar one as a rename:
            # a plan for other issues is a new plan, not the old one moved
            if fork is None:
                if strict:
                    bases = (_git_bytes(root, "merge-base", "--all", "--", base, tip) or b"").split()
                    fork = bases[0].decode("ascii", "replace") if len(bases) == 1 else ""
                    if not GIT_SHA.fullmatch(fork):
                        return None
                else:
                    fork = (_git_bytes(root, "merge-base", base, tip) or b"").decode().strip() or base
            data = _git_bytes(root, "show", f"{fork}:{source}")
            if strict and data is None:
                return None
            try:
                old = _unfenced((data or b"").decode("utf-8", "strict" if strict else "replace"))
            except UnicodeDecodeError:
                return None
            added = local_issue_numbers(old) != local_issue_numbers(plain)
        if added or {str(n) for n in local_issue_numbers(plain)} & issues:
            own.append((rel, plain, added))
    return own


def slug_counts(stems) -> Counter:
    """How many of these plan stems share each de-dated slug — an active
    plan's slug is its work id only where it is unique among the active plans
    (the gate's rule; the train asks the same of a branch's active plans)."""
    return Counter(DATE_PREFIX.sub("", stem) for stem in stems)


def _plan_work_ids(stem: str, text: str, *, include_dedated: bool) -> set[str]:
    """The identifiers a REVIEW's `work=` may use to match this plan: the file
    stem, any `issue:` it declares, and — only when it is unique across the
    archive — the stem without its leading date. A de-dated slug shared by two
    archived plans (a feature re-planned on another day) is dropped, so one
    review cannot silently clear both."""
    ids = {stem}
    if include_dedated:
        ids.add(DATE_PREFIX.sub("", stem))
    for m in ISSUE_DECL.finditer(text):
        # only a real issue ref may act as a clearing work-id — `issue: v2.0`
        # or `issue: none` must not let an unrelated REVIEW clear this plan
        # (and `none` twice would let ONE review clear two plans). Read through
        # `ref_token`, as report headers and plan keys are: `**#42**`, `[#42](url)`
        # and `#42,` name issue 42
        tok = ref_token(m.group(1))
        if tok.isascii() and tok.isdigit():
            ids.add(tok)  # bare number, the historical form
            continue
        parsed = parse_issue_ref(tok)
        if parsed is not None:
            ids.add(tok)
            ids.add(str(parsed[1]))  # `work=42` matches `issue: owner/repo#42`
    return ids


# an open task: `- [ ]`, `* [ ]` or `+ [ ]` (one grammar for the gates and plan-structure)
OPEN_TASK = re.compile(r"^[ \t]*[-*+][ \t]+\[ \](?:[ \t]+|(?=$))(?P<task>.*)$", re.MULTILINE)  # an empty task too
UNCHECKED = OPEN_TASK
# a plan's decisions ledger: `## Decisions` (levels 2–4), read as rendered (`markdown_read`)
DECISIONS_HEADING = HeadingRule(r"Decisions\b", range(2, 5), re.IGNORECASE)


def waiver_owner_findings(rel: str, text: str, tier: int, rules: dict) -> list[str]:
    """A `review-waived:` line stands on the owner's word: `DECISION <date> owner: …` in
    the plan, when the required-records table asks for it (#282). Any text used to do —
    a waiver the agent wrote for itself was a review nobody decided to skip."""
    import required_records  # noqa: PLC0415 — only a waived plan needs it
    from attest_evidence import DEFAULTS  # noqa: PLC0415
    # an unreadable policy ({}) is no lifted duty: the template's rows apply (fail closed)
    rows = [r for r in required_records.table(rules or DEFAULTS) if r["kind"] == "owner-decision"]
    present = {"owner-decision"} if any(genuine_owner_line(ln) for ln in text.splitlines()) else set()
    owed, undecided = required_records.owed(rows, {"tier_from": tier, "waived": True}, present, set())
    # a row a fact left undecided is owed too: no pass on what could not be told
    return [f"{rel}: `review-waived:` without the owner's word — record it in the plan as "
            f"`DECISION <date> owner: <why the review is skipped>` (owed: {why})"
            for why in [o.why for o in owed] + undecided]


def own_spec(spec_dir: str, in_flight: set[str] | None) -> bool:
    """Is the spec dir `spec_dir` (repo-relative, `specs/<name>`) this push's: its range
    carries a path inside it — the plan lies in the dir. An unknown range (None) hides
    nothing: every spec dir counts (fail closed). One owner for `spec_plan_findings` and
    finish.py's tail."""
    prefix = spec_dir.rstrip("/") + "/"
    return in_flight is None or any(p.startswith(prefix) for p in in_flight)


def spec_plan_findings(root: Path, passes: list[dict], in_flight: set[str] | None,
                       ref: str | None = None) -> list[str]:
    """The presence and own-family duty of a Spec Kit plan this push carries —
    the same as an active plan's. A spec plan cleared by another family alone,
    or by nothing, passed whenever no commit claimed its issue (#266). One
    owner for the gate and finish.py; the train asks `clearing_passes` too.
    `in_flight` None (unknown range) carries every spec plan (fail closed)."""
    out: list[str] = []
    own_from, rules, _problem = own_family_rule(root, ref)
    for rel, plan in record_files(root, ("spec-plan",)):
        try:
            text = _unfenced(plan.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:  # finish.py reads no other scan: unreadable is a finding here
            out.append(f"{rel}: could not read ({exc}) — its review duty cannot be judged")
            continue
        tier = plan_tier(text)
        if tier is None or tier < 2:
            continue
        if not own_spec(rel.rsplit("/", 1)[0], in_flight):
            continue  # somebody else's spec, untouched by this push
        if review_waived(text):
            out += waiver_owner_findings(rel, text, tier, rules)  # the owner's word, as for any plan
            continue
        ids = _plan_work_ids(plan_stem(rel), text, include_dedated=False)
        if not _cleared(passes, ids, tier):
            out.append(no_clearing_review(rel, min(tier, 3), ids)
                       + " — from Tier 2 on the proof is due before the merge")
        elif not _cleared(clearing_passes(root, passes, tier, ref), ids, tier):
            out.append(own_family_missing(rel, tier, own_from))
    return out


def speckit_unreviewed(root: Path, passes: list[dict]) -> list[tuple[str, int, set[str]]]:
    """Spec-dir plans past the review-presence gate's blind spot: the speckit
    path keeps its plan in specs/<dir>/plan.md and never archives it, so the
    archived-plan scan cannot see it. The completion signal there is the
    fully-ticked tasks.md. Returns (dir name, tier, matching work ids) for
    every spec dir whose tasks are all ticked, whose plan declares tier >= 2
    without a review-waived line, and which no clearing pass covers. One
    owner: finish.py blocks on this at the merge ritual; the review gate
    reports it as a note (a hard gate would red every push between the last
    tick and the review that must follow it)."""
    out: list[tuple[str, int, set[str]]] = []
    for _rel, plan in record_files(root, ("spec-plan",)):
        d = plan.parent
        tasks = d / "tasks.md"
        if not tasks.is_file():
            continue
        ttext = tasks.read_text(encoding="utf-8", errors="replace")
        if UNCHECKED.search(ttext) or not re.search(r"^\s*- \[[xX]\] ", ttext,
                                                    re.MULTILINE):
            continue  # in flight, or no checkbox grammar at all
        praw = plan.read_text(encoding="utf-8", errors="replace")
        ptext = _unfenced(praw)
        tier = plan_tier(ptext)
        if tier is None or tier < 2 or review_waived(ptext):
            continue
        # the REVIEW grammar caps tier at 3 — a plan on an extended downstream
        # scale (tier 4/5) clears at the gated ceiling, not an unmeetable bar
        req = min(tier, 3)
        ids = _plan_work_ids(d.name, ptext, include_dedated=False)
        if not any(r["work"] in ids and int(r["tier"]) >= req for r in passes):
            out.append((d.name, tier, ids))
    return out


def verified_template_plan(root: Path, rel: str, text: str, *, tip: str = "HEAD",
                           update: dict | None = None) -> bool:
    """Shared exemption for a marked plan of a computed, acknowledged pure update."""
    if not re.search(r'^template-update:\s*true\s*$', text, re.M):
        return False
    try:
        found = _integration_base(root, tip)
    except GitReadError:
        return False  # an ambiguous fork point exempts nothing; the gate names it
    if not found:
        return False
    ref, base = found
    if update is None:
        try:
            update = verify(root, ref, tip)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            return False
    pure = (update['update'] and not update['errors'] and not update['project_delta']
            and not update['migration'] and update.get('acknowledged'))
    return bool(pure and rel in (paths_in_flight(root, tip, base=base) or set()))


def _update_carrier(root: Path, ref: str) -> str:
    """The passenger tip that carries a template update on a train staging
    branch; "HEAD" everywhere else.

    The gate judges a staging branch whole, but an update's project delta is
    the update's own: computed over the whole train, the other passengers'
    files counted as the update's unreviewed delta and the batch was refused
    at push (#271). The train itself verifies per passenger (`train.py`);
    this gives the gate the same tip. Exactly one passenger may change the
    answers file — none, several, or an unreadable chain keep the whole range
    (fail closed: the stricter reading)."""
    branch = (_git_bytes(root, "symbolic-ref", "--short", "-q", "HEAD") or b"").decode(errors="replace").strip()
    tip_id = _commit_id(root, "HEAD")
    if not branch.startswith("train/") or not tip_id:
        return "HEAD"
    walk = _git_bytes(root, "rev-list", "--first-parent", "--parents", tip_id, f"^{ref}")
    if walk is None:
        return "HEAD"
    chain = [ln.split() for ln in walk.decode(errors="replace").splitlines() if ln.strip()]
    if not chain or any(len(c) != 3 for c in chain):
        return "HEAD"  # not the train's chain of two-parent merges
    def answers_blob(rev: str) -> bytes | None:
        return _git_bytes(root, "rev-parse", "-q", "--verify", f"{rev}:{ANSWERS}")

    base_answers = answers_blob(ref)
    blobs = {c[2]: answers_blob(c[2]) for c in chain}
    if base_answers is not None and None in blobs.values():
        return "HEAD"  # a passenger without a readable answers file: no carrier is certain
    carriers = [tip for tip, blob in blobs.items() if blob != base_answers]
    return carriers[0] if len(carriers) == 1 else "HEAD"


def template_review_findings(root: Path, update: dict, passes: list[dict],
                             *, tip: str = "HEAD") -> list[str]:
    """One owner for the update's review duty, used by gate, finish and train."""
    findings = [f'template verification failed: {e}' for e in update['errors']]
    # a failure withdraws everything: the errors are the finding, and an
    # unverified update has nothing to acknowledge or review yet (#170)
    if findings or not update['update']:
        return findings
    if not update.get('acknowledged'):
        why = update.get('ack_expired')
        findings.append('template update: owner/steward must acknowledge the behavior notes '
                        '(template_update.py --verify --base <integration-base> --ack <owner>)'
                        + (f' — {why}' if why else ''))
    if update['project_delta'] or update['migration']:
        tier = 3 if update['migration'] else 2
        known = _known_work(root, ref=tip)
        paths = update_paths(update)
        # a review taken before main moved still covers the update while main left
        # the update's paths alone; the content check below stays the hurdle
        # and only a review that saw the update itself: its head carries the answers
        # and every update path as the tip does (refute v2.75-N: a merged review of
        # other work cleared an update whose delta dropped a template fix)
        covering, dropped = [], []
        for r in passes:
            if not (int(r['tier']) >= tier and r.get('head') and r.get('mode', 'full') == 'full'
                    and r['work'] in known):
                continue
            if not update_seen(root, r['head'], tip, update):
                continue  # a review of other work, or of another state of the update
            why = carried_base(root, r.get('base') or '', update['base'], paths)
            if why is None:
                covering.append(r)
            else:  # AC-N2: a review of this update names why it stopped covering (review v2.75 r1/r2)
                dropped.append(f"the REVIEW of {r['work']} at {r['head'][:12]} no longer covers it: {why}")
        if not any(_unreviewed_paths(root, r['head'], tip, _reviewed_heads(passes, tier, known),
                                     r.get('base') or '', r.get('patch') or '') == set()
                   for r in covering):
            findings.append(f'template update: tier {tier} REVIEW of the update range required for '
                            + ('the enforcement migration' if update['migration'] else
                               'project delta: ' + ', '.join(update['project_delta']))
                            + (f' — {dropped[-1]}' if dropped else ''))
    return findings


class _Phases:
    """Marks which phase of `check` is running: one `gate-phase: <name>
    start|done <monotonic seconds>` line each on stderr. `gate_runner` reads
    them when it kills a gate that ran too long, so the red ledger names a slow
    phase instead of a review finding (#182). Silent unless the CLI turned it on."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.current: str | None = None

    def _mark(self, name: str, kind: str) -> None:
        if self.enabled:
            print(f"gate-phase: {name} {kind} {time.monotonic():.3f}", file=sys.stderr, flush=True)

    def enter(self, name: str) -> None:
        self.leave()
        self.current = name
        self._mark(name, "start")

    def leave(self) -> None:
        if self.current is not None:
            self._mark(self.current, "done")
            self.current = None


REPORT_PHASES = False  # `main` turns the phase lines on; library callers stay quiet


def check(root: Path) -> tuple[list[str], list[str]]:
    hard: list[str] = []
    soft: list[str] = []
    phases = _Phases(REPORT_PHASES)
    try:
        repo_probe(root)  # a plain tree goes on: no range, the notes say so
    except GitUnavailable as exc:
        # no arm below can judge a checkout git cannot read: one finding, not a
        # green run of notes (#430)
        return [f"{exc} — the review gate cannot read this checkout"], []

    # the push-anchored arms below are the merge's condition, not every
    # push's — see integration_push()
    to_integration, not_a_merge = integration_push(root=root)

    def presence(finding: str) -> None:
        """A push-anchored presence finding: hard on the merge push, a
        visible note anywhere else."""
        if to_integration:
            hard.append(finding)
        else:
            soft.append(f"{finding} [note only: {not_a_merge}]")

    conflict_kept: set[str] = set()  # #539: resolutions a kept review covers, one note

    # --- parse all REVIEW attestations from the (recursive) journal ---
    phases.enter("records")
    all_records: list[tuple[int, dict]] = []
    located: list[tuple[str, int, dict]] = []
    # an ambiguous fork point is a finding, never "no base": every arm keyed
    # on the pushed range would otherwise read nothing (downstream #2381)
    base_error = None
    try:
        scope_base = merge_base(root)
    except GitReadError as exc:
        base_error = exc
        scope_base = None
        hard.append(f"cannot bound the pushed range: {exc}")
    # no ref bounds HEAD at all (not: its shards could not be listed below)
    no_base = scope_base is None and base_error is None
    # the journal's shards — record_files owns where records live
    for rel, f in record_files(root, ("journal",)):
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            hard.append(f"{rel}: not valid UTF-8")
            continue
        except OSError as exc:  # broken symlink, directory named *.md, …
            hard.append(f"{rel}: could not read: {exc}")
            continue
        records, errors = parse_review_lines(text)
        for lineno, msg in errors:
            hard.append(f"{rel}:{lineno}: malformed REVIEW line — {msg}")
        hard.extend(_arithmetic_violations(rel, records))
        all_records.extend(records)
        located += [(rel, lineno, f) for lineno, f in records]
    # a fence open at end of file reads every later declaration as quoted —
    # hard where a gate reads it now, a note on archived history (#250)
    all_record_texts = record_texts(root) or []
    for rel, text in all_record_texts:
        if Path(rel).name.startswith("design-"):
            continue  # a design document declares nothing the gates read
        problem = unclosed_fence_problem(text)
        if problem and record_kind(rel) == "plan-archive":
            soft.append(f"{rel}: {problem}")
        elif problem:
            hard.append(f"{rel}: {problem}")
        # hard in the archive too: the readings must agree everywhere (review v2.75 r5/r6);
        # a plan's headings (Decisions, Transitions) are read too: any reading two ways (#443)
        drift = (ambiguity_problem(text) if record_kind(rel) in ("plan", "spec-plan")
                 else fence_drift_problem(text))
        if drift:
            hard.append(f"{rel}: {drift}")
    # a spec's other documents feed attest (`spec.md`'s criteria) and dispatch (`tasks.md`)
    for spec_doc in sorted((root / SPECS_DIR).glob("*/*.md")) if (root / SPECS_DIR).is_dir() else []:
        if spec_doc.name == SPEC_PLAN or not spec_doc.is_file():
            continue
        try:
            drift = fence_drift_problem(spec_doc.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if drift:
            hard.append(f"{spec_doc.relative_to(root).as_posix()}: {drift}")
    invalid = invalid_records(root, [f for _ln, f in all_records])
    superseded = superseded_records(root, [f for _ln, f in all_records], invalid) if invalid else {}
    for rel, lineno, f in located:
        if id(f) in superseded:
            soft.append(f"{rel}:{lineno}: REVIEW line clears nothing — {invalid[id(f)]}; "
                        f"superseded by the valid {superseded[id(f)]}")
        elif id(f) in invalid:
            hard.append(f"{rel}:{lineno}: malformed REVIEW line — {invalid[id(f)]}")
    unchecked = unchecked_full_rounds(root, [f for _ln, f in all_records])
    if unbounded_full_rounds(root, [f for _ln, f in all_records]):
        presence(NO_INTEGRATION_REF)
    if unchecked:
        soft.append(f"{unchecked} legacy full-round record(s) not checked against the fork "
                    f"point: head not in this push's history")
    # a full round off its fork point clears nothing; its block still stands
    all_records = [(ln, f) for ln, f in all_records
                   if id(f) not in invalid or f["verdict"] != "pass"]

    passes = [f for _ln, f in all_records if f["verdict"] == "pass"]
    known_work = _known_work(root)
    # from `own_family_from_tier` on, the push-anchored arms below clear and judge
    # coverage with the own family's passes alone (#241)
    own_from, evidence_rules, rules_problem = own_family_rule(root, scope_base) if base_error is None \
        else (4, {}, "")
    if rules_problem:
        soft.append(f"review_evidence not read ({rules_problem}) — own_family_from_tier not applied")

    # A report is presentation, never authority. Recompute from the trusted
    # integration baseline and release renders; template loss is project delta.
    update, update_tip = None, "HEAD"
    if scope_base:
        try:
            # the ref, not scope_base: verify demands one fork point itself
            ref = integration_ref(root)
            if ref is None:
                raise ValueError('the integration ref behind the merge base disappeared')
            # the gate judges what is pushed: the committed tip, never the
            # worktree (template_update refuses a dirty tree before updating)
            update_tip = _update_carrier(root, ref)
            update = verify(root, ref, update_tip)
        except (GitReadError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
            hard.append(f'template verification failed: {exc}')
    if update and (update['update'] or update['errors']):
        for finding in template_review_findings(root, update, passes, tip=update_tip):
            if finding.startswith('template verification failed:'):
                hard.append(finding)
            else:
                presence(finding)
        soft.append('template verification: ' + str(len(update['identical']))
                    + ' release-identical path(s), ' + str(len(update['project_delta']))
                    + ' project delta path(s)')

    # --- presence: archived (merged) plans that declare Tier 2+ ---
    phases.enter("plans-archive")
    adir = root / PLANS_ARCHIVE
    # the paths this push carries; None: the range is unknown (each arm says what that costs)
    carried = paths_in_flight(root) if base_error is None else None
    enforced_any = False
    # a de-dated slug shared by two archived plans is ambiguous — one review
    # must not clear both, so such slugs are excluded from matching
    dedated_counts: dict[str, int] = {}
    # (rel, text, tier, work ids) of every tiered plan — the join the
    # commit-anchored arm below needs
    tiered_plans: list[tuple[str, str, int, set[str]]] = []
    # archived by this push (from the active folder, or onto another plan's file):
    # its merge is now, so the own-family rule holds for it (#241)
    # (added there, moved in from outside, renamed with a changed content, or edited
    # so that its tier or work changed — a typo fix in an old plan reopens nothing)
    archived_now = ({rel for rel, src in plans_moved_in(root, scope_base).items()
                     if rel.startswith(PLANS_ARCHIVE + "/")
                     and (src is None or not src.startswith(PLANS_ARCHIVE + "/")
                          or (src == rel and plan_changed_meaning(root, scope_base, rel)))}
                    if scope_base and own_from < 4 else set())
    if adir.is_dir():
        plans = [p for p in sorted(adir.glob("*.md")) if not p.name.startswith("design-")]
        for p in plans:
            key = DATE_PREFIX.sub("", p.stem)
            dedated_counts[key] = dedated_counts.get(key, 0) + 1
        for p in plans:
            try:
                text = _unfenced(p.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:  # broken symlink, directory named *.md, …
                hard.append(f"{PLANS_ARCHIVE}/{p.name}: could not read: {exc}")
                continue
            if RETIRED_BINDING.search(text):
                soft.append(f"{PLANS_ARCHIVE}/{p.name}: 'review-binding:' is retired "
                            f"(lean pass) — a single attestation mode remains; "
                            f"digest binding is opt-in per REVIEW line")
            tier = plan_tier(text)
            if tier is None:
                soft.append(f"{PLANS_ARCHIVE}/{p.name}: no 'tier:' declaration "
                            f"— review presence not enforced for this plan")
                continue
            if tier < 2:
                continue
            if verified_template_plan(root, f'{PLANS_ARCHIVE}/{p.name}', text, update=update):
                soft.append(f'{PLANS_ARCHIVE}/{p.name}: pure template update verified by re-render')
                continue
            enforced_any = True
            if review_waived(text):
                soft += waiver_debt_notes(f"{PLANS_ARCHIVE}/{p.name}", text,
                                          WAIVED, "review-waived")
                if carried is None or f"{PLANS_ARCHIVE}/{p.name}" in carried:  # unknown: carried
                    # a waiver written straight into the archive owes the owner's word too
                    for finding in waiver_owner_findings(f"{PLANS_ARCHIVE}/{p.name}", text, tier,
                                                         evidence_rules):
                        presence(finding)
                continue
            unique = dedated_counts[DATE_PREFIX.sub("", p.stem)] == 1
            ids = _plan_work_ids(p.stem, text, include_dedated=unique)
            tiered_plans.append((f"{PLANS_ARCHIVE}/{p.name}", text, tier, ids))
            if not _cleared(passes, ids, tier):
                hard.append(no_clearing_review(f"{PLANS_ARCHIVE}/{p.name}", tier, ids))
            elif (scope_base and applies_own_family(tier, own_from)
                  and f"{PLANS_ARCHIVE}/{p.name}" in archived_now
                  and not _cleared(clearing_passes(root, passes, tier, scope_base), ids, tier)):
                # archived in this push: its merge is now — the own-family rule holds (#241)
                hard.append(own_family_missing(f"{PLANS_ARCHIVE}/{p.name}", tier, own_from))

    # the speckit path's plans: the decisions ledger is a note there too
    for rel, plan in record_files(root, ("spec-plan",)):
        praw = plan.read_text(encoding="utf-8", errors="replace")
        ptext = _unfenced(praw)
        tier = plan_tier(ptext)
        if tier is None:
            hard.append(f"{rel}: no 'tier: N' declaration — "
                        f"the review, speckit and issue gates all key on it; a "
                        f"plan without a tier is off by omission (add the line, "
                        f"`/plan` puts it there)")
            continue
        if tier >= 2 and not DECISIONS_HEADING.search(praw):
            soft.append(f"{rel}: no '## Decisions' section "
                        f"— decisions made in dialogue have no home here and do "
                        f"not survive a compaction (journal-state-plans.md, Plans)")
        if tier >= 2:  # the commit-anchored arm below joins on it too
            tiered_plans.append((rel, ptext, tier,
                                 _plan_work_ids(plan_stem(rel), ptext, include_dedated=False)))

    # the speckit path's plans never enter the archive — surface the same
    # presence question there as a note (finish.py is the hard stop)
    for name, tier, ids in speckit_unreviewed(root, passes):
        soft.append(no_clearing_review(f"{SPECS_DIR}/{name}", tier, ids)
                    + " — its tasks are all ticked; finish.py blocks on this")

    # ACTIVE plans this push carries. Waiting for the archive step means the
    # proof arrives after the merge it was supposed to gate — so Tier 3 is
    # enforced here, at the push, scoped to the plans this push actually
    # touches (paths_in_flight). Tier 2 keeps the archive-time threshold:
    # "forgot to archive on merge" and that design are indistinguishable and
    # silent, so the gap is at least made visible.
    active = [p for _rel, p in record_files(root, ("plan",))]
    in_flight = carried
    if in_flight is None:
        review_required = any(
            not rel.startswith(f"{PLANS_ACTIVE}/design-")
            and (plan_tier(text) or 0) >= 2 and not review_waived(text)
            for rel, text in record_texts(root, PLAN_KINDS) or [])
        if no_base and review_required:
            # a presence finding like the arms it disarms: hard on the merge
            # push, a note on a branch push (verification-independence.md)
            presence("no proper integration base — fetch origin/main (or the remote default branch); cannot bound the pushed range")
        soft.append(f"{IN_FLIGHT_UNKNOWN} — every active plan is treated as in flight")
        in_flight = {f"{PLANS_ACTIVE}/{p.name}" for p in active}
    phases.enter("stale_review")
    merged_issues = issues_on_integration(root)
    merged_pass_issues = passed_issues_on_integration(root)
    try:
        active_integ_ref = integration_ref(root) if merged_pass_issues else None
    except GitReadError:
        active_integ_ref = None
    if (root / PLANS_ACTIVE).is_dir():
        active_tier2 = 0
        active_dedated = slug_counts(p.stem for p in active)
        for p in active:
            if p.name.startswith("design-"):
                continue
            try:
                raw = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue  # unreadable active plan; the archive path diagnoses
            text = _unfenced(raw)
            tier = plan_tier(text)
            # a plan that TALKS about its tier but never declares it sits outside
            # every tier-keyed gate (presence, spec-before-plan, issue-before-code)
            # — the third-party-plan-writer failure mode: the engine knows tiers,
            # not this grammar. Loud note, not hard: prose mentions are heuristic.
            if tier is None:
                # Off by omission was the escape: every tier-keyed duty (review
                # presence, spec-before-plan, issue-before-code) is silent for a
                # plan that declares no tier — observed downstream, two plans
                # without the line were invisible to every gate until someone
                # added it and two duties armed at once. An ACTIVE plan is a
                # plan by location; declaring its tier is not optional. Archived
                # plans stay a note (history is not re-litigated).
                hard.append(f"{PLANS_ACTIVE}/{p.name}: no 'tier: N' declaration — "
                            f"every tier-keyed gate (review presence, spec-before-"
                            f"plan, issue-before-code) is unarmed for this plan; a "
                            f"plan without a tier is off by omission. Declare it "
                            f"(risk-tiers.md), or move a non-plan out of the plan home")
                continue
            if tier < 2:
                continue
            if verified_template_plan(root, f'{PLANS_ACTIVE}/{p.name}', text, update=update):
                soft.append(f'{PLANS_ACTIVE}/{p.name}: pure template update verified by re-render')
                continue
            if tier == 2:
                active_tier2 += 1
            rel = f"{PLANS_ACTIVE}/{p.name}"
            if not DECISIONS_HEADING.search(raw):
                soft.append(f"{rel}: no '## Decisions' section — decisions made in "
                            f"dialogue have no home in this plan and do not survive a "
                            f"compaction (journal-state-plans.md, Plans); add the "
                            f"ledger, even if it is empty for now")
            # the slug without its date names the plan too, when unambiguous —
            # as for archived plans (attest's `--work <slug>`)
            ids = _plan_work_ids(p.stem, text,
                                 include_dedated=active_dedated.get(DATE_PREFIX.sub("", p.stem), 0) == 1)
            tiered_plans.append((rel, text, tier, ids))
            if review_waived(text):
                soft += waiver_debt_notes(rel, text, WAIVED, "review-waived")
                if rel in in_flight:
                    for finding in waiver_owner_findings(rel, text, tier, evidence_rules):
                        presence(finding)
                continue
            # after the fact: a Tier 3 plan still active while commits claiming
            # its issue already sit on the integration branch was merged past
            # the process (a bypassed hook, a platform merge button) — hard,
            # whatever this push carries: nothing else would ever see it.
            # P10.1: if the integration branch already holds a standing tier>=2
            # `verdict=pass` REVIEW for that issue AND this plan is new on the
            # branch (not already sitting unreviewed on the integration ref),
            # earlier commits were a completed phase — let normal presence/stale
            # checks run.
            plan_on_integ = bool(active_integ_ref and _show(root, active_integ_ref, rel) is not None)
            exempt = set() if plan_on_integ else merged_pass_issues
            unreviewed_merged = (_plan_issue_numbers(text) & merged_issues) - exempt
            if tier >= 3 and not _cleared(passes, ids, tier) and unreviewed_merged:
                hard.append(f"{rel}: tier {tier} work already merged — commits on the "
                            f"integration branch claim #{sorted(unreviewed_merged)[0]}"
                            f" — without a clearing REVIEW; review it now and attest, or record "
                            f"the exception with a 'review-waived:' line")
                continue
            if rel not in in_flight:
                # somebody else's plan, sitting in the tree untouched by this
                # push — not this push's proof to produce
                continue
            if not _cleared(passes, ids, tier):
                presence(no_clearing_review(rel, min(tier, 3), ids)
                         + " — from Tier 2 on the proof is due before the merge")
                continue
            own = clearing_passes(root, passes, tier, scope_base)
            if not _cleared(own, ids, tier):
                presence(own_family_missing(rel, tier, own_from))
                continue
            if merged_work(root, rel, passes, ids, tier):
                soft.append(_residue(rel))
            stale = stale_review(root, own, ids, tier, in_flight, _reviewed_heads(own, tier, known_work),
                                 resolved=conflict_kept)
            if stale:
                presence(f"{rel}: {stale}")
        if active_tier2:
            soft.append(f"{active_tier2} active Tier 2 plan(s) in {PLANS_ACTIVE} — "
                        f"their review is due at the merge push; archive on merge")

    # --- Spec Kit plans this push carries: the active plan's duty (#266)
    for finding in spec_plan_findings(root, passes, carried, scope_base):  # unknown stays None
        presence(finding)

    # --- a plan under work this push deletes (#251): its work would leave the gate
    # with its file — no arm above sees a plan that is not there. Judged by its text
    # at the fork point, like an active plan without its review.
    phases.enter("plans-deleted")
    deleted = plans_deleted(root, scope_base) if scope_base else []
    if deleted is None:
        presence("git cannot list the plans this push deletes — a deleted Tier 2+ plan "
                 "would escape its review")
        deleted = []
    for rel in deleted:
        shown = _show(root, scope_base, rel)
        if shown is None:  # an unreadable plan is no plan without a tier (refute v2.75 r1)
            presence(f"{rel}: deleted by this push, and git cannot read it at the fork point — "
                     "its review duty cannot be judged")
            continue
        text = _unfenced(shown)
        tier = plan_tier(text)
        if tier is None or tier < 2 or review_waived(text):
            continue
        ids = _plan_work_ids(plan_stem(rel), text, include_dedated=False)
        tiered_plans.append((rel, text, tier, ids))
        if not _cleared(passes, ids, tier):
            presence(f"{rel}: deleted by this push — "
                     + no_clearing_review(rel, min(tier, 3), ids)
                     + " — a deleted plan's work still owes its review; archive it with its review "
                     "or a 'review-waived:' line instead of deleting it")
        elif applies_own_family(tier, own_from) and not _cleared(
                clearing_passes(root, passes, tier, scope_base), ids, tier):
            # its merge is now, as for a plan archived by this push (#241)
            presence(own_family_missing(rel, tier, own_from))

    # #275: the tier floor, opt-in (`review_evidence.tier_floor`); unarmed it reads its
    # flag and answers nothing — not even a phase line
    import tier_floor  # noqa: PLC0415 — sibling; it imports this module lazily
    floor_hard, floor_notes = tier_floor.findings(root, scope_base, base_error=base_error,
                                                  phase=lambda: phases.enter("tier_floor"))
    for finding in floor_hard:
        presence(finding)
    soft.extend(floor_notes)

    # one bare-issue REVIEW line clears every plan declaring that issue (`_plan_work_ids`):
    # say so where this push carries one of them or adds the line (downstream #3282 AC-2; a
    # note, no block) — only for the plans that line's tier actually clears
    fresh = _pushed_pass_works(root, located, {id(r) for r in passes}, carried, scope_base)
    for work in sorted({r["work"] for r in passes if issue_key(r["work"]) is not None}):
        top = max(int(r["tier"]) for r in passes if r["work"] == work)
        shared = sorted({rel for rel, text, tier, ids in tiered_plans
                         if work in ids and tier >= 2 and not review_waived(text) and top >= min(tier, 3)})
        # a pushed line counts only where its own tier clears more than one of them
        pushed = sum(1 for rel, _text, tier, _ids in tiered_plans
                     if rel in shared and fresh.get(work, 0) >= min(tier, 3))
        if len(shared) > 1 and (carried is None or pushed > 1 or any(rel in carried for rel in shared)):
            soft.append(f"`REVIEW work={work}` names an issue that {len(shared)} plans declare "
                        f"({', '.join(shared)}) — the one line clears each of them; write "
                        f"`work=<plan slug>` to name the plan it reviews")

    # the commit-anchored arm: what exists at every merge is the issue plus
    # the commits that CLAIM it (a closing trailer or the `… (#N)` subject —
    # a bare mention is somebody else's business, see issue_claims_in_range).
    # The tier still comes from the plan — a gate that invents its own tier
    # would be worse than the gap it closes — so a claimed issue without a
    # findable plan is a note, not a failure.
    # Every finding names the claiming commits and the way out by kind (#424):
    # a mere reference worded as a claim is reworded, not a foreign plan re-reviewed.
    phases.enter("stale_review-by-issue")
    claims_of: dict[int, list[Claim]] = {}
    for claim in (issue_claims_in_range(root) if base_error is None else ()):
        claims_of.setdefault(claim.number, []).append(claim)
    archived_by: dict[str, set[str]] = {}

    def owed_because(number: int, rel: str) -> str:
        notes = []
        for claim in claims_of[number]:
            plans: list[str] = []
            if claim.kind == "closing" and _TRAIN_MERGE.match(claim.subject):
                if claim.sha not in archived_by:
                    archived_by[claim.sha] = _plans_archived_by(root, claim.sha)
                plans = [rel] if rel in archived_by[claim.sha] else []
            notes.append(claim_note(claim, plans))
        return " — why this push owes it: " + "; ".join(notes)

    for number in sorted(claims_of):
        matching = [(rel, text, tier, ids) for rel, text, tier, ids in tiered_plans
                    if number in _plan_issue_numbers(text)]
        if not matching:
            if number not in _declared_anywhere(root):
                soft.append(f"{', '.join(_claim_origin(c) for c in claims_of[number])}, but no "
                            f"plan declares that issue (neither in {PLANS_ACTIVE} nor in "
                            f"{SPECS_DIR}/*/{SPEC_PLAN}) — no tier to key on, so review "
                            f"presence is not enforced for it")
            # a plan below Tier 2 or a waived one declares it: nothing to enforce
            continue
        for rel, text, tier, ids in matching:
            if tier < 2 or review_waived(text) or rel in deleted:
                continue  # a deleted plan has its finding above, once
            if not _cleared(passes, ids, tier):
                presence(no_clearing_review(rel, min(tier, 3), ids) + owed_because(number, rel))
                continue
            own = clearing_passes(root, passes, tier, scope_base)
            if not _cleared(own, ids, tier):
                presence(own_family_missing(rel, tier, own_from) + owed_because(number, rel))
                continue
            stale = stale_review(root, own, ids, tier, in_flight, _reviewed_heads(own, tier, known_work),
                                 resolved=conflict_kept)
            if stale:
                presence(f"#{number} ({rel}): {stale}" + owed_because(number, rel))

    if conflict_kept:
        soft.append(conflict_kept_note(conflict_kept))

    # a standing block: the committed records of the pushed range, whatever
    # the tier (see standing_block_findings). `check` may read a directory
    # that is no repository at all — no records, no finding; the hook-side
    # `--standing-block` call is the one that refuses unreadable ones
    phases.enter("standing_block")
    for finding in standing_block_findings(root, refuse_unreadable=False, allow_non_fast_forward=False):
        presence(finding)

    if base_error is None:
        phases.enter("round_gates")
        rg_hard, rg_soft = round_gate_findings(
            root, scope_base, all_records, [text for _rel, text in all_record_texts])
        hard.extend(rg_hard)
        soft.extend(rg_soft)

    # DoD D8 (#495): a push that changes UI carries a fresh before/after pair, or says
    # `ui-check: n/a — <reason>`; ui_evidence owns the rule and reads git trees, except
    # `areas.ui`, which also comes from this checkout's work-tree config
    phases.enter("ui_evidence")
    if base_error is None:
        try:
            import ui_evidence  # noqa: PLC0415 — sibling; it imports this module lazily
            d8, d8_notes = ui_evidence.gate(root)
        except Exception as exc:  # noqa: BLE001 — a failing check is a finding, never a pass
            d8, d8_notes = [f"D8: the UI evidence check failed: {type(exc).__name__}: {exc}"], []
        for finding in d8:
            presence(finding)
        soft.extend(d8_notes)

    phases.enter("unhomed")
    hard.extend(_unhomed_plans(root))
    phases.leave()

    if not all_records and not enforced_any and not hard:
        soft.append("no REVIEW attestations yet — expected pre-adoption")
    return hard, soft


# The presence check above keys on .process-work/plans — a plan written
# anywhere else (a topic-triggered third-party skill with its own conventions,
# a stray docs/plans/) silently escapes it, and everything downstream (review
# attestation, archive ritual) never fires. This detector makes that bypass
# loud: a Tier 2+ declaration is the very opt-in the presence gate keys on, so
# one living outside the plan home is hard. Tier 0/1 documents are not plans
# in the gated sense and stay out of scope.
_UNHOMED_PRUNE = {".git", "node_modules", ".venv", "venv", "archive",
                  "__pycache__"}
_UNHOMED_SANCTIONED = (".process-work", "specs", "docs/process", ".github",
                       ".specify", ".claude", ".agents")


def _declared_anywhere(root: Path) -> set[int]:
    """Issue numbers any plan declares — active, archived or a spec dir's,
    whatever its tier."""
    found: set[int] = set()
    for _rel, text in record_texts(root, ("plan", "plan-archive", "spec-plan")) or []:
        found |= _plan_issue_numbers(_unfenced(text))
    return found


def _gitignored(root: Path, rels: list[str]) -> set[str]:
    """The subset of `rels` git ignores. An ignored path is not part of the
    repository — most often another agent's worktree nested under the
    checkout, whose plans are in no commit yet failed the push of whoever
    pushed next (observed downstream). `.gitignore` stays the one owner of
    what belongs to the repo; an untracked plan that is NOT ignored stays in
    scope on purpose — a plan just written to the wrong place is what the
    scan exists for. Fails open: git absent or erroring ignores nothing
    (`process_git.git_ignored` asks; None is "git cannot tell")."""
    return git_ignored(root, rels) or set()


def _unhomed_plans(root: Path) -> list[str]:
    candidates: list[tuple[Path, str]] = []
    root_s = str(root)
    for dirpath, dirnames, filenames in os.walk(root_s, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root_s).replace("\\", "/")
        # Prune ignored/vendored and sanctioned directories in-place before descending
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in _UNHOMED_PRUNE:
                continue
            sub_rel = d if rel_dir == "." else f"{rel_dir}/{d}"
            if any(sub_rel == s or sub_rel.startswith(s + "/") for s in _UNHOMED_SANCTIONED):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            if not fname.endswith(".md"):
                continue
            rel_s = fname if rel_dir == "." else f"{rel_dir}/{fname}"
            if any(rel_s == s or rel_s.startswith(s + "/") for s in _UNHOMED_SANCTIONED):
                continue
            candidates.append((Path(dirpath) / fname, rel_s))
    candidates.sort(key=lambda item: item[1])
    ignored = _gitignored(root, [rel_s for _, rel_s in candidates])
    hard: list[str] = []
    for p, rel_s in candidates:
        if rel_s in ignored:
            continue
        try:
            text = _unfenced(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        tier = plan_tier(text)
        if tier is not None and tier >= 2:
            hard.append(
                f"{rel_s}: declares 'tier: {tier}' outside the plan home "
                f"— the review-presence gate only sees {PLANS_ACTIVE}; move the "
                f"plan there (or the spec to specs/), or fence the line if it "
                f"is a quotation")
    return hard


def standing_block_main(tips: list[str]) -> int:
    """`--standing-block <sha>[:<remote_sha>]…`: a pre-push hook's own check of
    the commits it sends to main, for a hook that reads git's ref lines
    (`<local_ref> <local_sha> <remote_ref> <remote_sha>`) and may end before
    the gate runner. exit 1 = a pushed commit carries a standing block."""
    root = Path(".").resolve()
    findings: list[str] = []
    for token in tips:
        tip, has_remote, remote_sha = token.partition(":")
        findings += standing_block_findings(root, tip, remote_sha=remote_sha if has_remote else None,
                                            allow_non_fast_forward=False if has_remote else None)
    for finding in sorted(set(findings)):
        print(f"review: {finding}", file=sys.stderr)
    return 1 if findings else 0


def main() -> int:
    if sys.argv[1:2] == ["--standing-block"]:
        return standing_block_main(sys.argv[2:])
    args = [a for a in sys.argv[1:] if a != "--full"]
    root = Path(args[0] if args else ".").resolve()
    if not root.is_dir():
        print(f"review: FAILED:\n  - root {root} is not a directory")
        return 1
    global REPORT_PHASES
    REPORT_PHASES = True
    hard, soft = check(root)
    for note in soft:
        print(f"review: note: {note}")
    if hard:
        print("review: FAILED:")
        for h in sorted(set(hard)):
            print(f"  - {h}")
        return 1
    print("review: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
