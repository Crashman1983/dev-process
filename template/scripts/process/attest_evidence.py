#!/usr/bin/env python3
"""attest_evidence: what a Tier 2+ pass must show before attest.py writes it.

Downstream, six Tier 2 branches passed review in round 1 in one night; an
audit found six major defects the review missed — four of them tests that
could not go red — while the gate-code refute had been skipped on 4 of 4
gate-code branches and the cross-model run without a word. Both rules only
warned (#225). This module turns them into refusals at the one place a pass
is written (`attest.py`), each with a committed, countable way out.

Two steps, one owner:

- `gather()` reads the evidence at the git object `head` of the attested
  line — the work's plan with its REFUTE and skip lines (that plan's own
  lines, bound by its own ids, as the bundle's refute check reads them), the
  tests a review report names, the diff `base..head`. The worktree counts
  only as the review gate counts it: records appended after the plan's last
  line ride the attestation (`check_review.records_only`) and count when the
  plan rides `--with`; anything else must be at head. One exception (v2.77):
  the blocked code rounds a branch adds are read in the worktree, as the
  round counter reads them, less what the fork point already holds; its
  journal ROOT-CAUSE and skip lines are read by the same evidence readers
  from one snapshot — head plus the files the attestation commits — less the
  fork (`_branch_records`); a journal skip lifts only the per-round duties
  (`JOURNAL_SKIPS`).
- `decide()` is a pure decision table over what was gathered.

Grammar and rules stay with their owners: `check_review` (REFUTE and skip
lines, records, gate paths, record homes, work ids), `attest.round_ids`
(which ids are one work), `report.py` (worker reports), `dispatch._merged`
(the policy overlay). The thresholds are project choices, `review_evidence`
in `docs/process/model-policy.json`, read at the reviewed base: a branch
does not loosen them for its own pass.

The ways out are lines `skipped <kind> work=<id>: <reason>` (`check_review.
SKIP_LINE`); a plan review's skips name `<id>-plan`. A line naming
`owner/repo#N` counts for no work here. Named residuals: a REVIEW line typed
by hand bypasses attest (the push gate does not re-check evidence); whether
a named test tests its criterion is the reviewer's judgment; the
`cross-model` token and `plan-session model:` line are declarations.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from itertools import groupby
from typing import NamedTuple
from pathlib import Path

sys.dont_write_bytecode = True
from check_review import (  # noqa: E402  (sibling import; the guard above keeps it clean)
    DATE_PREFIX,
    DESIGN_DOC_PREFIX,
    genuine_owner_line,
    PLACEHOLDER,
    PLAN_KINDS,
    PLANS_ARCHIVE,
    RECORD_KINDS,
    REFUTE_LINE,
    REPLAN_LINE,
    JOURNAL_DIR,
    PLANS_ACTIVE,
    REVIEW_REPORTS,
    ROOT_CAUSE_LINE,
    SKIP_LINE,
    SPEC_PLAN,
    SPECS_DIR,
    BOOKKEEPING,
    GitReadError,
    _cap_journal_readable,
    _named_work,
    _record_identity,
    _verdict_rank,
    _plan_work_ids,
    _unfenced,
    fenced_lines,
    integration_ref,
    integration_refs,
    independence_problems,
    is_gate_path,
    issue_key,
    merge_base,
    REVIEW_EXCEPTION_LINE,
    parse_review_lines,
    plan_stem,
    plan_tier,
    readable,
    record_files,
    record_kind,
    record_texts,
    records_only,
    root_cause_parts,
    work_key,
)
from markdown_read import _comment_spans, ambiguity_problem, headings, visible, visible_lines  # noqa: E402
import required_records  # noqa: E402
from process_git import git_environment  # noqa: E402

POLICY = "docs/process/model-policy.json"
LOCAL_POLICY = "docs/process/model-policy.local.json"
POLICY_KEY = "review_evidence"
# the template's values, also in model-policy.json (a test pins them equal): they
# apply where the policy at the reviewed base predates the key
DEFAULTS = {
    "cross_model_from_tier": 2,
    # from this tier on only a pass of the ranked (own) family clears a plan and proves
    # its code current — check_review; 4: never (#241)
    "own_family_from_tier": 4,
    # #268: armed, a range that touches gate code (or cannot be listed) owes the second
    # family at every tier the duty reads (2+), also below `cross_model_from_tier`
    "gate_code_cross_model": False,
    # #267: armed, a pass's reviewer clears every candidate review cell of its tier
    # (`review_floor_problems`); `accept`: model-id prefixes of other families it takes
    "review_floor": {"armed": False, "accept": []},
    # C6: armed, a blocker finding names its red test or says why there is none
    # (`blocker_field_problems`); read through the trusted lookup
    "blocker_red_field": False,
    # #538: armed at the reviewed base, a branch-own `skipped cross-model` journal line lifts
    # the Tier 2 cross-model duty as the plan's line does (never Tier 3, never gate code)
    "journal_cross_model_skip": False,
    "ranks": {"claude-haiku": 0, "claude-sonnet": 1, "claude-opus": 2, "claude-fable": 3},
    "families": ["gpt-", "gemini-", "deepseek-"],  # gpt-/gemini-/deepseek-: cross-model families
    # pytest's own defaults; a project with other `python_files`/`python_classes` names them
    "python_files": ["test_*.py", "*_test.py"],
    "python_classes": ["Test"],
    # test files of other languages (fnmatch on the repository path, `*` spans folders)
    "test_files": ["*tests/*", "*Tests/*", "*__tests__/*", "spec/*", "*/spec/*", "*Test.*", "*Tests.*",
                   "*Spec.*", "*.test.*", "*.spec.*", "*.vitest.*", "*_test.*", "*_spec.*", "*/test_*",
                   "test_*"],
    # what a work owes as a record (required_records.py, #282); a project appends rows
    # under `required_records_extra`
    "required_records": [
        {"kind": "refute", "when": {"gate_code": True}},
        {"kind": "refute", "when": {"tier_from": 3}},
        {"kind": "root-cause", "when": {"fix_streak": 3, "tier_from": 3}},
        {"kind": "root-cause", "when": {"fix_streak": 3, "gate_code": True}},
        # v2.77: per blocked code round the branch adds, a class test; per follow-up block
        # (each but the lowest), mandatory rule 4's REPLAN call in the plan
        {"kind": "replan", "when": {"blocked_rounds": 2}},
        {"kind": "class-test", "when": {"blocked_rounds": 1, "tier_from": 3}},
        {"kind": "class-test", "when": {"blocked_rounds": 1, "gate_code": True}},
        {"kind": "owner-decision", "when": {"waived": True}},
    ],
}
# an acceptance criterion's id: `AC-1`, `AC-2.1`, `AC-B1`, `AC1` — a digit in it, so
# prose (`AC-Zeile`, `AC-<id>`) names none; a sentence's final dot is no part of it
_AC = r"AC(?:-|[ \t](?=\d))?(?P<id>[A-Za-z]{0,3}\d(?:[\w.]*\w)?)"
# a plan quoting a report line in backticks (`AC-1: <path>::<test>`) gives an example,
# not a criterion; a backticked id alone (`AC-2`: When …) still names one (#225 refute)
_EXAMPLE_SPAN = re.compile(r"`[^`\n]*(?:::|<)[^`\n]*`")
AC_ID = re.compile(r"\b" + _AC + r"(?![\w-])")
# a report's line for one: `AC-1: <path>::<test>`, listed, boxed, bold or as a heading
AC_LINE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?(?:\[[ xX]\][ \t]+)?(?:#{1,6}[ \t]+)?(?:\*\*)?" + _AC
    + r"(?:\*\*)?[ \t]*:(?:\*\*)?[ \t]*(?P<body>.*?)[ \t]*$",
    re.MULTILINE)
PLAN_SESSION = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?[*_]*plan-session[ \t]+model[*_]*:[*_]*[ \t]*`?(?P<model>[^\s`*]+)`?",
    re.MULTILINE | re.IGNORECASE)
# a path-like token in plan prose; one cited as `path:line` or run as a command is
# read, not changed (a plan cites the guard's file:line and runs the gates)
_PATH_TOKEN = re.compile(r"(?<![\w./\\-])(?P<path>[\w.\\/-]*[\\/][\w.\\/-]*\w|Makefile|\.pre-commit-config\.yaml)"
                         r"(?![\w/\\-])(?!\.\w)(?!:\d)")
_RUN_BEFORE = re.compile(r"(?:\brun|\bpython3?|\buv run)[ \t]+`?$")

HEAD_MSG = ("a Tier 2+ pass reads its evidence at the reviewed range — name it (--bundle, or "
            "--base/--head) with both commits present in this clone")


def ac_key(m: re.Match) -> str:
    return m.group("id")


@dataclass(frozen=True)
class Evidence:
    """Everything `decide()` needs; `gather()` fills it."""
    work: str
    tier: int
    verdict: str
    plan_review: bool
    model: str
    head_ok: bool = True
    policy_problem: str = ""
    cross_model_from: int = 2  # DEFAULTS["cross_model_from_tier"] (T8)
    gate_code_cross_model: bool = False  # #268, armed at the reviewed base
    # #538 armed: the branch-own journal `skipped cross-model` line that lifts the Tier 2 duty
    journal_cross_model: str = ""
    ranks: dict = field(default_factory=dict)
    families: tuple = ()
    gate_code: bool | None = False  # None: git could not list base..head
    cross_model: bool = False
    single_family: bool = False
    skips: frozenset = frozenset()  # kinds skipped for this work
    refute: bool = False  # a REFUTE line of the work at head (or appended after it)
    root_cause: bool = False  # a ROOT-CAUSE line of the work at head (or appended after it)
    owner_decision: bool = False  # a `DECISION <date> owner:` line in the plan at head
    fix_streak: int | None = 0  # longest fix streak on one file in base..head; None: unknown
    # the blocked code rounds the branch adds (`_blocked_rounds`); None: unknown (the fork
    # point cannot be read), or a plan review, which asks no code round's records
    blocked_rounds: int | None = 0
    replan_open: tuple = ()  # follow-up blocked rounds without a REPLAN line in the plan
    class_test_open: tuple = ()  # "<round> (<why>)" per blocked round without a class test
    # evidence in the worktree that neither head nor this attestation carries (#308)
    evidence_problems: tuple = ()
    # required_records rows in force at the base (gather reads them; the template's by default)
    records: tuple = tuple(DEFAULTS["required_records"])
    report_refute: bool = False  # a REFUTE line in this attest's review report: read, never counted (T5)
    plan_state: str = "ok"  # ok | missing | ambiguous | differs | unreadable
    plan_rel: str = ""
    plan_gate_code: bool = False
    plan_gate_mentions: tuple = ()  # (line, token) the refusal names (#485)
    # the owed REFUTE's wording when the range's gate code is release-identical (Frage 2a)
    refute_provenance: str = ""
    plan_acs: frozenset = frozenset()
    plan_struck: frozenset = frozenset()  # struck with a reason: the report confirms each
    plan_foreign: frozenset = frozenset()  # named only beside another issue: not required (#287)
    # a bare `AC<n>` the registry resolves to an item of a named story (#423): (id, file,
    # line, stories) — refused until qualified, never demanded as a report line
    plan_unqualified: tuple = ()
    seal_problems: tuple = ()
    plan_session: str | None = None  # None: no source names it
    plan_session_source: str = "none"  # report | plan-line | none
    light_report: bool = False
    light_problem: str = ""
    merge_certificate: bool = False
    has_reports: bool = False
    claims: dict = field(default_factory=dict)  # AC id -> [line bodies]
    test_status: dict = field(default_factory=dict)  # (file, name) -> None (ok) | why not
    # for the refusal readers after `gather` (`evidence_problems`, I5): the plan's text at
    # head, the ids its evidence binds, and the journal evidence keys read at the fork and in E
    plan_text: str = ""
    plan_ids: frozenset = frozenset()
    skip_ids: frozenset = frozenset()
    report_sources: tuple[tuple[str, str], ...] = ()
    journal_keys: frozenset = frozenset()
    # T7 (#478): the reviewer's and the measured authors' families (`family_of`; None:
    # unknown), their relation, and whether a recorded cross-model lens of the same
    # work, round, tier, base and evidence tree stands beside this pass (`panel_lens`)
    reviewer_family: str | None = None
    carry_problems: tuple = ()  # T9: why a `carries:` report's carry is refused
    author_families: tuple = ()
    relation: str = "unknown"  # cross | same | unknown
    panel: bool = False
    tree: str | None = None  # the evidence tree of head, computed once (Neon 8)
    # v2.119 U (#498): why the usability verdict for the plan's judged screenshots does not
    # stand (`ui_evidence.decisive`); () when no pair is judged or it stands
    usability: tuple = ()
    ac_ambiguous: tuple[tuple[str, str], ...] = ()
    example_notes: tuple[str, ...] = ()  # advisory at attest


# --- git -------------------------------------------------------------------------

def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=git_environment(), check=False)


def _resolvable(root: Path, sha: str | None) -> bool:
    return bool(sha) and _git(root, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def _show(root: Path, ref: str, rel: str) -> str | None:
    r = _git(root, "show", f"{ref}:{rel}")
    return r.stdout if r.returncode == 0 else None


def _regular_blob_at(root: Path, ref: str, rel: str) -> str | None:
    listing = _git(root, "--literal-pathspecs", "ls-tree", "-z", ref, "--", rel)
    if listing.returncode:
        return None
    mode, oid = _entries(listing.stdout).get(rel, ("", ""))
    if mode not in ("100644", "100755"):
        return None
    blob = _git(root, "cat-file", "blob", oid)
    return blob.stdout if blob.returncode == 0 and form_encoding_ok(blob.stdout) else None


def _changed(root: Path, base: str, head: str) -> list[str] | None:
    """None when git cannot list the diff — "no gate code" would be a guess."""
    r = _git(root, "diff", "--name-only", "--no-renames", "-z", base, head)
    return [p for p in r.stdout.split("\0") if p] if r.returncode == 0 else None


_CLAUSE_BREAK = re.compile(r"(?:[,;:—–(]|\.(?=\s|$)|\b(?:but|however|except|whereas)\b)", re.IGNORECASE)
_NEGATED_GATE_MENTION = re.compile(
    r"\b(?:does\s+not\s+(?:touch|edit|modify|change|alter)|"
    r"doesn't\s+(?:touch|edit|modify|change|alter)|"
    r"do\s+not\s+(?:touch|edit|modify|change|alter)|"
    r"no\s+(?:changes?|edits?|modifications?)\s+(?:to|in)|"
    r"without\s+(?:touching|editing|modifying|changing)|"
    r"not\s+(?:touching|editing|modifying|changing|in)|"
    r"touching\s+no|outside(?:\s+of)?)\s+(?:the\s+)?(?:[\w`./-]+\s+(?:or|and)\s+)*[`'\"]?$",
    re.IGNORECASE,
)
_LEAVES_BEFORE = re.compile(r"\bleaves?\s+(?:the\s+)?(?:[\w`./-]+\s+(?:or|and)\s+)*[`'\"]?$", re.IGNORECASE)
_UNCHANGED_AFTER = re.compile(
    r"^[`'\"]?(?:\s+(?:or|and)\s+[\w`./-]+)*\s+(?:untouched|unchanged|intact|alone|as[- ]is)\b",
    re.IGNORECASE,
)


def plan_names_gate_code(text: str) -> bool:
    """Does plan prose name a gate path it may change? A token cited as `path:line`,
    run as a command, or explicitly negated in the same clause (`does not touch Makefile`,
    `no changes to Makefile`, `outside Makefile`, `leaves Makefile untouched`) does not count;
    spellings (`./`, `/abs/…`, backslashes) are normalized here, for plan text only — a
    diff's paths go to `is_gate_path` as is."""
    return bool(gate_code_mentions(text))


def gate_code_mentions(text: str) -> list[tuple[int, str]]:
    """(1-based line in `text`, token) of every gate path the plan prose names as one it
    may change — `plan_names_gate_code`'s reading, with the line a refusal can name
    (#485). Lines as rendered (`markdown_read.visible_lines`), so the numbers stay true
    past fenced blocks and HTML comments."""
    from markdown_read import visible_lines  # noqa: PLC0415
    out: list[tuple[int, str]] = []
    for lineno, line in visible_lines(text):
        for m in _PATH_TOKEN.finditer(line):
            prefix = line[:m.start()]
            if _RUN_BEFORE.search(prefix):
                continue
            clause = _CLAUSE_BREAK.split(prefix)[-1]
            if _NEGATED_GATE_MENTION.search(clause):
                continue
            if _LEAVES_BEFORE.search(clause) and _UNCHANGED_AFTER.search(line[m.end():]):
                continue
            norm = re.sub(r"^(?:\./|/)+", "", m.group("path").replace("\\", "/"))
            parts = norm.split("/")
            # an absolute or nested spelling of a repository path: try each suffix
            if any(is_gate_path("/".join(parts[i:])) for i in range(len(parts))):
                out.append((lineno, m.group("path")))
    return out


# --- policy ----------------------------------------------------------------------

def _policy_layers(root: Path, ref: str, merged) -> tuple[dict, str]:
    """The policy files at `ref`, the local one laid over the template's."""
    data: dict = {}
    for rel in (POLICY, LOCAL_POLICY):
        text = _show(root, ref, rel)
        if text is None:
            continue
        try:
            layer = json.loads(text)
        except ValueError as exc:
            return {}, f"{rel} at {ref[:12]} is not valid JSON ({exc}) — the evidence rules cannot be read"
        if not isinstance(layer, dict):
            return {}, f"{rel} at {ref[:12]} is no JSON object — the evidence rules cannot be read"
        if rel == LOCAL_POLICY and isinstance(layer.get(POLICY_KEY), dict) \
                and "required_records" in layer[POLICY_KEY]:
            # the template's rows are the floor: `[]` here would lift every duty (#282 refute)
            return {}, (f"{rel} at {ref[:12]} sets {POLICY_KEY}.required_records — a project adds rows "
                        f"under required_records_extra and cannot replace the template's")
        data = merged(data, layer)
    return data, ""


def review_policy(root: Path, ref: str) -> tuple[dict, str]:
    """(`review_evidence` over the defaults, problem) as the policy reads at `ref` — the
    reviewed base. The overlay is dispatch's (`_merged`), one rule for how the local
    file lays over."""
    from dispatch import _merged  # late: dispatch is large
    data, problem = _policy_layers(root, ref, _merged)
    if problem:
        return {}, problem
    rules = data.get(POLICY_KEY, {})
    if POLICY_KEY not in data and ref != "HEAD":
        # a base older than the evidence rules: its silence is no rule. The tier floors
        # of the checkout's own policy apply where stricter — they can only tighten (#229)
        head, _ = _policy_layers(root, "HEAD", _merged)
        own = head.get(POLICY_KEY)
        if isinstance(own, dict):
            rules = {k: own[k] for k in ("cross_model_from_tier", "own_family_from_tier")
                     if isinstance(own.get(k), int) and not isinstance(own.get(k), bool)
                     and own[k] < DEFAULTS.get(k, 4)}
    if not isinstance(rules, dict):
        return {}, f"{POLICY_KEY} must be an object"
    got = _merged(dict(DEFAULTS), rules)
    ranks, fams = got.get("ranks"), got.get("families")
    for key in ("cross_model_from_tier", "own_family_from_tier"):
        tier = got.get(key)
        if isinstance(tier, bool) or not isinstance(tier, int) or not 0 <= tier <= 4:
            return {}, f"{POLICY_KEY}.{key} must be an integer 0-4 (4: never), got {tier!r}"
    if not (isinstance(ranks, dict) and all(isinstance(k, str) and k and isinstance(v, int)
                                            and not isinstance(v, bool) for k, v in ranks.items())):
        return {}, f"{POLICY_KEY}.ranks must map model-id prefixes to integer ranks"
    if not (isinstance(fams, list) and all(isinstance(f, str) and f for f in fams)):
        return {}, f"{POLICY_KEY}.families must be a list of model-id prefixes"
    # a family the policy names is another family: a built-in rank under its prefix (the
    # Claude ranks of DEFAULTS in an Antigravity policy) would make it the own family
    got["ranks"] = {k: v for k, v in ranks.items()
                    if not any(k.startswith(f) for f in fams)
                    or (isinstance(rules.get("ranks"), dict) and k in rules["ranks"])}
    for key in ("gate_code_cross_model", "journal_cross_model_skip"):
        if not isinstance(got.get(key), bool):
            return {}, f"{POLICY_KEY}.{key} must be true or false"
    for key in ("python_files", "python_classes", "test_files"):
        if not (isinstance(got.get(key), list) and all(isinstance(g, str) and g for g in got[key])):
            return {}, f"{POLICY_KEY}.{key} must be a list of patterns"
    for key in ("required_records", "required_records_extra"):
        problem = required_records.rows_problem(got.get(key, []))
        if problem:
            return {}, f"{POLICY_KEY}.{key}: {problem}"
    return got, ""


def model_class(model: str, ranks: dict, families) -> tuple[str, int | None] | None:
    """(class, rank) of a concrete model id by its longest matching prefix: a ranked
    class, or another family (rank None). None: unknown."""
    best = max((p for p in [*ranks, *families] if model.startswith(p)), key=len, default=None)
    if best is None:
        return None
    return best, ranks.get(best) if best in ranks else None


# --- the trusted policy (C2 #267, C6, C3 #538) -----------------------------------
# A flag a branch must not disarm is read where the branch does not write: the reviewed
# base (when the call names a range) and the integration target the gate takes
# (`check_review.integration_ref`). Either arms it; checkout HEAD is never read. The
# policy is read raw: arming is decided before any of the evidence rules are validated,
# so with every flag off the decision is the base's.

def integration_tip(root: Path, head: str | None = None) -> tuple[str | None, str]:
    """(the integration target of `head`, problem): the gate's ref (`integration_ref`);
    without a fork point the first ref `forkless_refs` names; on a head an integration ref
    already holds, that ref. (None, "") when none resolves; a problem when git cannot tell."""
    from check_review import forkless_refs, integration_candidates  # noqa: PLC0415
    from process_git import GitUnavailable  # noqa: PLC0415
    tip = head or "HEAD"
    try:
        found = integration_ref(root, tip)
        if found:
            return found, ""
        forkless = forkless_refs(root, tip)
        if forkless:
            return forkless[0], ""
        for ref in integration_candidates(root):
            if (_git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").returncode == 0
                    and _git(root, "merge-base", "--is-ancestor", tip, ref).returncode == 0):
                return ref, ""
    except (GitReadError, GitUnavailable) as exc:
        return None, f"the integration target cannot be told ({exc})"
    return None, ""


@dataclass(frozen=True)
class Trusted:
    """The whole policy (both files, no harness variant) at the trusted refs, read raw."""
    refs: tuple[str, ...] = ()  # (ref, …): the reviewed base first, then the integration target
    layers: tuple[dict, ...] = ()  # the merged policy at each ref, in `refs` order
    problem: str = ""  # git failed to read a tracked policy file at a trusted ref
    notes: tuple[str, ...] = ()  # a policy file that is no JSON object: it arms nothing

    @property
    def cells(self) -> dict:
        """The policy the cells come from: the reviewed base, else the integration target."""
        return self.layers[0] if self.layers else {}

    def rules(self, i: int) -> dict:
        rules = self.layers[i].get(POLICY_KEY, {})
        return rules if isinstance(rules, dict) else {}

    def flag(self, key: str):
        """Each ref's value of `review_evidence.<key>` over the template's default."""
        return [self.rules(i).get(key, DEFAULTS.get(key)) for i in range(len(self.layers))]


def _raw_layer(root: Path, ref: str, rel: str) -> tuple[dict | None, str, str]:
    """(layer, read problem, note) of one policy file at `ref`: an absent path is no layer;
    a tracked file git cannot read is a problem; content that is no JSON object a note."""
    listing = _git(root, "--literal-pathspecs", "ls-tree", "-z", ref, "--", rel)
    if listing.returncode:
        return None, f"{rel} at {ref[:12]} cannot be read (git ls-tree failed)", ""
    entry = _entries(listing.stdout).get(rel)
    if entry is None:
        return None, "", ""
    mode, oid = entry
    if mode not in ("100644", "100755"):
        return None, "", f"{rel} at {ref[:12]} is no regular file — it arms nothing"
    blob = _git(root, "cat-file", "blob", oid)
    if blob.returncode:
        return None, f"{rel} at {ref[:12]} cannot be read (git cat-file failed)", ""
    try:
        layer = json.loads(blob.stdout)
    except ValueError:
        return None, "", f"{rel} at {ref[:12]} is not valid JSON — it arms nothing"
    if not isinstance(layer, dict):
        return None, "", f"{rel} at {ref[:12]} is no JSON object — it arms nothing"
    return layer, "", ""


def trusted_policy(root: Path, base: str | None, head: str | None = None) -> Trusted:
    from dispatch import _merged  # late: dispatch is large
    # a target git cannot tell is no read of a tracked file: a note, the base ref alone (the
    # gate reds that repository itself — `_integration_base` raises)
    target, unknown = integration_tip(root, head)
    refs = [r for r in (base if base and _resolvable(root, base) else None, target) if r]
    layers, notes = [], [unknown] if unknown else []
    for ref in refs:
        data: dict = {}
        for rel in (POLICY, LOCAL_POLICY):
            layer, problem, note = _raw_layer(root, ref, rel)
            if problem:
                return Trusted(tuple(refs), (), problem)
            if note:
                notes.append(note)
            if layer is not None:
                data = _merged(data, layer)
        layers.append(data)
    return Trusted(tuple(refs), tuple(layers), "", tuple(notes))


def _floor_value(value) -> tuple[bool, list[str]] | None:
    """(armed, accept) of a `review_floor` value; None: malformed."""
    if not isinstance(value, dict):
        return None
    armed, accept = value.get("armed", False), value.get("accept", [])
    if not isinstance(armed, bool) or not (isinstance(accept, list)
                                           and all(isinstance(a, str) and a for a in accept)):
        return None
    return armed, accept


def _cell_label(policy: dict, tier: int, phase: str, cls: str | None) -> str:
    """Where `dispatch.cell_for`'s cell of (tier, phase, cls) comes from, as a policy path."""
    rows = [(f"classes.{cls}", ((policy.get("classes") or {}).get(cls) or {}) if cls else {}),
            (f"tiers.{tier}", (policy.get("tiers") or {}).get(str(tier)) or {}),
            ("default", policy.get("default") or {})]
    phases = (phase, "review") if phase == "plan_review" else (phase,)  # cell_for's order
    for where, row in rows:
        for p in phases:
            if row.get(p):
                return f"{where}.{p}"
    return f"tiers.{tier}.{phase}"


def _clears(model: str, cell: str, ranks: dict, families, accept: list[str]) -> bool:
    mine, theirs = model_class(model, ranks, families), model_class(cell, ranks, families)
    if mine and theirs and mine[1] is not None and theirs[1] is not None and mine[1] >= theirs[1]:
        return True
    return (bool(cell) and model.startswith(cell)) or any(model.startswith(a) for a in accept)


def review_floor_problems(root: Path, *, tier: int, verdict: str, model: str, base: str | None,
                          plan_review: bool, trusted: Trusted | None = None) -> tuple[list[str], list[str]]:
    """(refusals, notes) — #267: armed at a trusted ref, a pass's reviewer clears the policy's
    review cell of its tier and of every task class (`dispatch.cell_for`; no launch record is
    read: none binds a class to the reviewed work). It clears a cell by a ranked class of at
    least the cell's rank, the cell's model id as prefix, or a prefix in `accept`. Unarmed:
    nothing."""
    if verdict != "pass" or tier < 1:
        return [], []
    trusted = trusted if trusted is not None else trusted_policy(root, base)
    if not trusted.refs:
        return [], ["review_floor: neither a reviewed range nor an integration ref to read the "
                    "policy at — the review floor is not checked"]
    if trusted.problem:
        return [f"review_floor: {trusted.problem} — whether the review floor is armed cannot be told"], []
    values = [_floor_value(v) for v in trusted.flag("review_floor")]
    if any(v is None for v in values):
        return [f"{POLICY_KEY}.review_floor must be {{\"armed\": true|false, \"accept\": [<model-id "
                f"prefix>, …]}}"], []
    if not any(armed for armed, _accept in values):
        return [], list(trusted.notes)  # unarmed: no rule of the policy is validated here (the base's decision)
    from dispatch import cell_for  # late: dispatch is large
    policy = trusted.cells
    classes, problem = review_policy(root, trusted.refs[0])  # validated ranks and families
    if problem:
        return [f"review_floor: {problem}"], []
    ranks, families = classes["ranks"], classes["families"]
    accept = values[0][1]
    phase = "plan_review" if plan_review else "review"
    out: list[str] = []
    for cls in [None, *sorted(policy.get("classes") or {})]:
        label = _cell_label(policy, tier, phase, cls)
        try:
            cell = cell_for(policy, tier, phase, cls).model
        except SystemExit:
            out.append(f"review_floor: the policy names no {phase} cell for tier {tier}"
                       + (f" and class {cls}" if cls else "") + f" ({label}) — no reviewer can be "
                       "compared with it; name the cell in model-policy.json")
            continue
        if not _clears(model, cell, ranks, families, accept):
            out.append(f"review_floor: the reviewer {model!r} does not meet {label} = {cell} — review "
                       f"with a model of at least that class, or list an accepted other-family id "
                       f"under {POLICY_KEY}.review_floor.accept")
    return list(dict.fromkeys(out)), list(trusted.notes)


# --- C6: a blocker names its red test, or says why there is none ----------------
# A blocker is a `sev=blocker` FINDING line or a `**BLOCKER…` item (a maintainer report).
# Its title carries `— red: <path>::<test>` or `— no red test: <one sentence>`: title
# text, so the FINDING grammar and its readers stay as they are.
_BLOCKER_FINDING = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?[*_]*FINDING[ \t]+(?P<body>\S+=.*)$", re.MULTILINE)
_FINDING_KEYS = {"sev", "action", "issue", "gate", "origin", "kind", "by", "class", "rule", "at"}
# an item, not the rubric's prose (`**BLOCKER** is a regression`, `- **BLOCKER** is …`): a
# title in the bold (`**BLOCKER — …**`), or a list item whose bold label stands alone and is
# followed by a separator (`1. **BLOCKER**: …`, `1. **BLOCKER** · …`)
_BLOCKER_ITEM = re.compile(
    r"^[ \t]*(?:(?:(?:[-*+]|\d+[.)])[ \t]+)?\*\*BLOCKER(?!\*)(?P<body>.*)"
    r"|(?:[-*+]|\d+[.)])[ \t]+\*\*BLOCKER\*\*[ \t]*(?::|·|—|–|\||-(?=\s))(?P<label>.*))$", re.MULTILINE)
# the last clause marker of the title; its text runs to the line's end (a dash in a reason stays)
_BLOCKER_CLAUSE = re.compile(r"(?:—|–|--)[ \t]*(?P<kind>red|no red test)[ \t]*:", re.IGNORECASE)
_TEST_PATH = re.compile(r"(?:\btests?/|[\w./-]+\.\w+::\w|\btest_\w+\.\w+)")


def blockers(text: str) -> list[str]:
    """The titles of the blocker findings of a review report, as rendered (fences and
    comments removed)."""
    shown = readable(text)
    out = []
    for m in _BLOCKER_FINDING.finditer(shown):
        tokens = m.group("body").split()
        fields: dict[str, str] = {}
        i = len(tokens)
        for j, token in enumerate(tokens):
            name, eq, value = token.partition("=")
            if not eq or name not in _FINDING_KEYS or not value or name in fields:
                i = j
                break
            fields[name] = value
        if fields.get("sev", "").lower() == "blocker":
            out.append(" ".join(tokens[i:]))
    out += [(m.group("body") if m.group("body") is not None else m.group("label")).strip()
            for m in _BLOCKER_ITEM.finditer(shown)]
    return out


def blocker_clause(title: str) -> tuple[str, str] | None:
    """(`red` | `no red test`, its text) of a blocker title; None: no clause."""
    m = None
    for m in _BLOCKER_CLAUSE.finditer(title):
        pass
    return (m.group("kind").lower(), title[m.end():].strip().rstrip("*").strip()) if m else None


def blocker_field_problems(text: str) -> list[str]:
    """Each blocker of a report without the field: no clause, a `red:` naming no
    `<path>::<test>`, an empty or placeholder reason, or a reason that names a test."""
    out = []
    for title in blockers(text):
        short = title if len(title) <= 80 else title[:77] + "…"
        clause = blocker_clause(title)
        if clause is None:
            out.append(f"blocker `{short}` names no red test — end its title with "
                       f"`— red: <path>::<test>` or `— no red test: <one sentence>`")
        elif clause[0] == "red" and not _NAMES_A_TEST.search(clause[1]):
            out.append(f"blocker `{short}`: its `red:` clause cites no `<path>::<test>`")
        elif clause[0] == "no red test" and not re.match(PLACEHOLDER + r"\S", clause[1]):
            out.append(f"blocker `{short}`: `no red test:` gives no reason — one sentence why "
                       f"no test can go red")
        elif clause[0] == "no red test" and _TEST_PATH.search(clause[1]):
            out.append(f"blocker `{short}`: the `no red test:` reason names a test — use "
                       f"`— red: <path>::<test>`")
    return out


def blocker_counts(text: str) -> tuple[int, int]:
    """(blockers, those whose clause is `red:`) — the maintainer count, exact on `red:`."""
    titles = blockers(text)
    return len(titles), sum(1 for t in titles if (c := blocker_clause(t)) and c[0] == "red")


def blocker_field_armed(trusted: Trusted) -> bool | None:
    """Whether a trusted ref arms C6; None: a trusted policy cannot be read."""
    if trusted.problem:
        return None
    return any(v is True for v in trusted.flag("blocker_red_field"))


def _artifact_line(text: str) -> str | None:
    """The `artifact:` value of a report's header block (to the first blank line)."""
    for line in _unfenced(text).splitlines():
        if not line.strip():
            break
        m = re.match(r"^\s*artifact\s*:\s*(.*)$", line, re.IGNORECASE)
        if m:
            return " ".join(m.group(1).split())
    return None


def standing_block_reports(root: Path, *, keys: set, blocks: list[tuple[int, str]] | None,
                           round_: int | None, head: str | None, base: str | None, jrel: str = "",
                           old: str | None = None) -> tuple[int | None, list[tuple[str, str]], list[str]]:
    """(the standing block's round, its reports as (commit, path), problems) — the block below
    `round_` (None: the last block) and the review reports the commit adding its line adds
    or changes (`_pass_commits(any_review=True)`), else the reports in that commit's tree
    whose header names the work and the round (one committed before it rode). The commits
    are those of the reviewed head and of the checkout (`old`), as `spent_reports` lists
    them, bounded by the gate's integration target. A block outside them is not the
    branch's: none."""
    earlier = [r for r, _line in blocks or [] if round_ is None or r < round_]
    if not earlier or not head:
        return None, [], []
    standing = max(earlier)
    tip, problem = integration_tip(root, head)
    if problem:
        return standing, [], [f"the commits of block round {standing} cannot be listed ({problem}) — the "
                              f"blocker field of its report cannot be checked"]
    commits: list[str] = []
    for at in dict.fromkeys(t for t in (head, old) if t and not t.startswith("-")):
        spec = [at, "--not", tip] if tip else [f"{base}..{at}"] if base else None
        if spec is None:
            continue
        listed = _git(root, "rev-list", *spec)
        if listed.returncode:
            return standing, [], [f"the commits of block round {standing} cannot be listed — the blocker "
                                  f"field of its report cannot be checked"]
        commits += [c for c in listed.stdout.split() if c not in commits]
    found = [(c, touched) for c, f, touched in _pass_commits(root, commits, keys, jrel=jrel, any_review=True,
                                                              all_passes=True)
             if f.get("verdict") == "block" and f.get("round") == str(standing)]
    pairs = sorted({(c, p) for c, touched in found for p in touched if _is_report_path(p)})
    if found and not pairs:
        from check_review import report_header  # noqa: PLC0415
        for c, _touched in found:
            listing = _git(root, "ls-tree", "-r", "-z", "--name-only", c, "--", REVIEW_REPORTS + "/")
            for p in listing.stdout.split("\0") if listing.returncode == 0 else []:
                header = report_header(_show(root, c, p) or "") if _is_report_path(p) else {}
                if ({work_key(w.lstrip("#")) for w in header.get("work", [])} & keys
                        and str(standing) in header.get("round", [])):
                    pairs.append((c, p))
        pairs = sorted(set(pairs))
    if found and not pairs:
        print(f"attest: note — block round {standing} has no review report this attestation can find; "
              f"its blockers' field is not checked", file=sys.stderr)
    return standing, pairs, []


def amendment_rels(root: Path, *, carried, keys: set, blocks, head: str | None, base: str | None,
                   jrel: str = "", old: str | None = None) -> set[str]:
    """C6 armed: the riding reports that amend the standing block's report — its path, its
    `artifact:` header unchanged and no other round in its header. The hold reads them; the
    current round's range, rounds, bundle and evidence do not (they name the block's round)."""
    from check_review import report_header  # noqa: PLC0415
    standing, pairs, _problems = standing_block_reports(root, keys=keys, blocks=blocks, round_=None,
                                                        head=head, base=base, jrel=jrel, old=old)
    out: set[str] = set()
    for rel, data in carried:
        if data is None or standing is None:
            continue
        text = data.decode("utf-8", errors="replace")
        rounds = report_header(text).get("round", [])
        if rounds and rounds != [str(standing)]:
            continue
        for c, p in pairs:
            original = _show(root, c, p) if p == rel else None
            if original is not None and _artifact_line(original) == _artifact_line(text):
                out.add(rel)
    return out


def _bare_title(title: str) -> str:
    """A blocker title without its clause, `*` and spacing: what an amendment keeps."""
    m = None
    for m in _BLOCKER_CLAUSE.finditer(title):
        pass
    kept = title[:m.start()] if m else title
    return " ".join(kept.replace("*", " ").split())


def blocker_hold_problems(root: Path, *, keys: set, blocks: list[tuple[int, str]] | None, round_: int,
                          head: str | None, base: str | None, carried, jrel: str = "",
                          old: str | None = None) -> list[str]:
    """C6 armed: a later round of the work is held while the standing block's report
    (`standing_block_reports`) lacks the field. The report is read at E — as this
    attestation carries it, else at head — and compared with the blockers the blocking
    commit recorded in it: each of them must still be there with a valid clause."""
    standing, pairs, out = standing_block_reports(root, keys=keys, blocks=blocks, round_=round_, head=head,
                                                  base=base, jrel=jrel, old=old)
    if standing is None or out:
        return out
    riding = {rel: data for rel, data in carried if data is not None}
    for rel in sorted({p for _c, p in pairs}):
        text = riding[rel].decode("utf-8", errors="replace") if rel in riding else _show(root, head, rel)
        if text is None:
            out.append(f"{rel}, the report of block round {standing}, is not at head — carry it, "
                       f"amended, with --with")
            continue
        kept = {_bare_title(t) for t in blockers(text)}
        for c, p in pairs:
            if p != rel:
                continue
            for title in blockers(_show(root, c, p) or ""):
                if _bare_title(title) not in kept:
                    short = title if len(title) <= 80 else title[:77] + "…"
                    out.append(f"{rel} (block round {standing}): blocker `{short}`, recorded at the block, "
                               f"is gone from the report — keep its title and end it with `— red: "
                               f"<path>::<test>` or `— no red test: <one sentence>`, then carry it with "
                               f"--with before round {round_} is attested")
        out += [f"{rel} (block round {standing}): {p} — amend the report and carry it with --with "
                f"before round {round_} is attested" for p in blocker_field_problems(text)]
    return list(dict.fromkeys(out))


# --- the measured families (T7, #478) ---------------------------------------------

def family_of(model: str | None, ranks: dict, families) -> str | None:
    """The family of a model id: `own` for every ranked prefix (the policy's own family),
    the `families` prefix without its hyphen for another (`gpt`); None: unknown — the
    rule of `_dispatch_codex.family`, spelled as a token for the FAMILY line."""
    cls = model_class(model or "", ranks, families) if model else None
    if cls is None:
        # a bare family name (`claude`) names no ranked class but is the policy's own family
        return "own" if model and any(p.startswith(model + "-") for p in ranks) else None
    return "own" if cls[1] is not None else (cls[0].rstrip("-") or None)


def _current_branch(root: Path) -> str:
    r = _git(root, "symbolic-ref", "-q", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def _commit_time(root: Path, rev: str | None) -> int | None:
    if not rev or rev.startswith("-"):
        return None
    r = _git(root, "show", "-s", "--format=%ct", rev)
    out = r.stdout.strip()
    return int(out) if r.returncode == 0 and out.isdigit() else None


def attest_fixes_armed(root: Path) -> bool:
    """v2.135 U1.7: `plan_quality.attest_fixes`, read where the plan-quality checks are
    (`check_plan_structure.check_armed`: at the integration target, so a branch cannot arm
    its own relief). Off unless it reads `true`; a read that fails is off."""
    try:
        import check_plan_structure  # noqa: PLC0415
        return check_plan_structure.check_armed(root, "attest_fixes")[0] is True
    except Exception:  # noqa: BLE001 — an unreadable flag is no flag
        return False


# a review session's own rows (#563): it reports `pushed` after its attest push; armed
# (`attest_fixes`), such a row names no author of the reviewed work
REVIEW_PHASES = frozenset({"review", "plan_review", "plan-review"})


def review_row(armed: bool, row: dict) -> bool:
    """U1.7 (#563), the one filter of attest, dispatch routing and the supervised handoff:
    armed, a row whose `phase` is a recognized review phase is a review session's own and
    names no author; a missing or non-string phase is no phase, as on the base."""
    phase = row.get("phase")
    return armed and isinstance(phase, str) and phase in REVIEW_PHASES


def author_models(root: Path, issues: set[int], branch: str, plan_review: bool,
                  since: int | None) -> list[str | None]:
    """The models of what is reviewed, one per qualifying report row (None: the row
    measured none): `planned` rows for a plan review, `pushed` for code, local and
    published (`report.read_reports(remote=True)`). A row qualifies only with one of the
    work's issues, this branch exactly (an empty one is a legacy row: unattributable) and
    an `epoch` at or after `since`, the reviewed base's commit time (an earlier phase's
    rows do not speak). Unknown `since` or branch: no row qualifies — unmeasured (3a).
    The attribution contract C's routing is to share (plan D, R2-6)."""
    if not issues or not branch or since is None:
        return []
    from report import UNMEASURED, read_reports  # late: report imports dispatch lazily
    state = "planned" if plan_review else "pushed"
    reviewers_out = attest_fixes_armed(root)  # U1.7: a row without a phase stays counted
    out: list[str | None] = []
    for r in read_reports(root, remote=True):
        epoch = r.get("epoch")
        if (r.get("issue") in issues and r.get("state") == state and r.get("branch") == branch
                and isinstance(epoch, (int, float)) and not isinstance(epoch, bool) and epoch >= since):
            if review_row(reviewers_out, r):
                continue
            model = str(r.get("model") or "")
            out.append(None if model in ("", UNMEASURED) else model)
    return out


def relation(reviewer: str | None, authors: list[str | None] | tuple) -> str:
    """`same` when one measured author is of the reviewer's family; `cross` only when the
    reviewer's family is known and every qualifying author is measured, known and of
    another; else `unknown` (nothing measured, an unknown model, or a mix)."""
    if reviewer is None or not authors:
        return "unknown"
    if any(a is not None and a == reviewer for a in authors):
        return "same"
    return "cross" if all(a is not None for a in authors) else "unknown"


# what attest and the tools write beside a review — dropped from the evidence tree; the
# plans and everything else under `.process-work/` stay (code review round 2, N2)
BOOKKEEPING_DIRS = ("journal", "reviews", "state", "inbox", "template-delta")


def _tree_id(entries: bytes, oid_len: int, drop: tuple[bytes, ...] = (),
             sub: dict[bytes, bytes | None] | None = None) -> tuple[bytes, int] | None:
    """(raw tree body, oid length) of an `ls-tree -z` listing without the `drop` names,
    with `sub` names' oids replaced (None: left out). Hashed, never written."""
    body, sub = bytearray(), sub or {}
    for rec in entries.split(b"\0"):
        if not rec:
            continue
        meta, sep, name = rec.partition(b"\t")
        parts = meta.split(b" ")
        if not sep or len(parts) != 3:
            return None
        mode, _typ, oid = parts
        oid_len = oid_len or len(oid)
        if name in drop:
            continue
        if name in sub:
            if sub[name] is None:
                continue
            raw = sub[name]
        else:
            try:
                raw = bytes.fromhex(oid.decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                return None
        body += mode.lstrip(b"0") + b" " + name + b"\0" + raw
    return bytes(body), oid_len


def evidence_tree_at(root: Path, rev: str | None, *, suite_tree: bool = False) -> str | None:
    """`rev`'s tree without the bookkeeping folders under `.process-work/`
    (`BOOKKEEPING_DIRS`): an attest-only commit leaves it unchanged, any content change —
    a plan's included — does not. The id is hashed from read-only `ls-tree -z` listings,
    never written (`--dry-run` leaves `.git` alone; Neon 8). With `suite_tree`, use
    the certificate store's projection, which drops the entire `.process-work/`.
    None when git cannot tell."""
    if not rev or rev.startswith("-"):
        return None
    top = BOOKKEEPING.rstrip("/")
    if not top or "/" in top:
        return None

    def ls(spec: str) -> bytes | None:
        r = subprocess.run(["git", "-C", str(root), "ls-tree", "-z", spec], capture_output=True,
                           env=git_environment(), check=False)
        return r.stdout if r.returncode == 0 else None

    full = _git(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}").stdout.strip()
    outer = ls(rev) if full else None
    if outer is None:
        return None
    oid_len = len(full)
    hasher = hashlib.sha256 if oid_len == 64 else hashlib.sha1

    def oid(body: bytes) -> bytes:
        return hasher(f"tree {len(body)}\0".encode("ascii") + body).digest()

    sub: dict[bytes, bytes | None] = {}
    if suite_tree:
        made = _tree_id(outer, oid_len, drop=(top.encode(),))
        return None if made is None else oid(made[0]).hex()
    if f"\t{top}\0".encode() in outer:  # every `-z` record ends in NUL
        inner = ls(f"{full}:{top}")
        if inner is None:
            return None
        kept = _tree_id(inner, oid_len, drop=tuple(d.encode() for d in BOOKKEEPING_DIRS))
        if kept is None:
            return None
        sub[top.encode()] = oid(kept[0]) if kept[0] else None
    made = _tree_id(outer, oid_len, sub=sub)
    return None if made is None else hasher(f"tree {len(made[0])}\0".encode("ascii") + made[0]).hexdigest()


# `FAMILY work=<id> round=<r> tier=<t> base=<sha> head=<sha> tree=<sha> author=<f,..|unknown>
# reviewer=<f|unknown> relation=cross|same|unknown` — written by attest.py after a Tier 2+
# pass (and its SIZE line), never typed: a line of its own, so no REVIEW reader sees it
FAMILY_LINE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?FAMILY[ \t]+(?P<body>\S.*?)[ \t]*$", re.MULTILINE)
FAMILY_KEYS = ("work", "round", "tier", "base", "head", "tree", "author", "reviewer", "relation")


def family_line(*, work: str, round_: int | str, tier: int | str, base: str, head: str, tree: str,
                authors: list[str | None] | tuple, reviewer: str | None, rel: str) -> str:
    fams = sorted({a for a in authors if a is not None}) + (["unknown"] if any(a is None for a in authors) else [])
    return (f"FAMILY work={work} round={round_} tier={tier} base={base} head={head} tree={tree} "
            f"author={','.join(fams) or 'unknown'} reviewer={reviewer or 'unknown'} relation={rel}")


def _family_fields(body: str) -> dict | None:
    fields: dict[str, str] = {}
    for tok in body.split():
        k, sep, v = tok.partition("=")
        if not sep or k in fields:
            return None
        fields[k] = v
    return fields if set(fields) == set(FAMILY_KEYS) else None


def panel_lens(records: list[tuple[str, str]] | None, keys: set[str], round_: int | None, tier: int,
               base: str | None, tree: str | None) -> bool:
    """Whether the records hold a recorded cross-model lens beside this pass: a FAMILY line
    with `relation=cross` of the same work, round, tier, base and evidence tree, inside the
    attest block of a REVIEW `verdict=pass` line with those values (the block: the REVIEW
    line, an optional SIZE line, the FAMILY line — R2-1; attest writes no FAMILY line under
    an owner's exception). Legacy, unmeasured, wrong-tier and wrong-tree records never
    qualify. A hand-typed FAMILY line passes, as a hand-typed REVIEW line does (residual)."""
    if not records or round_ is None or not base or not tree:
        return False
    for rel, text in records:
        if record_kind(rel) not in ("journal", None):
            continue  # a plan quoting the block records no lens (Neon 6)
        text = readable(text)  # neither a fence nor an HTML comment records one
        lines = text.splitlines()
        passes = {ln: f for ln, f in parse_review_lines(text)[0]}
        for i, raw in fenced_lines(text)[0]:
            m = FAMILY_LINE.match(raw)
            f = _family_fields(m.group("body")) if m else None
            if not f or f["relation"] != "cross" or work_key(f["work"]) not in keys \
                    or f["round"] != str(round_) or f["tier"] != str(tier) \
                    or f["base"] != base or f["tree"] != tree:
                continue
            # the block: walk back over one optional SIZE line to the REVIEW line
            j = i - 1
            if j >= 1 and lines[j - 1].lstrip().startswith("SIZE "):
                j -= 1
            rv = passes.get(j)
            if rv and rv.get("verdict") == "pass" and work_key(rv["work"]) in keys \
                    and rv.get("round") == str(round_) and rv.get("tier") == str(tier) \
                    and rv.get("base") == base and rv.get("head") == f["head"] and "cross-model" in rv.get("independence", "").split(","):
                return True
    return False


# --- reading the evidence --------------------------------------------------------

def _binds(claimed: str, ids: set) -> bool:
    """A line binds by one of its plan's own ids, compared as the bundle's refute
    check compares them (`make_review_bundle._unrefuted`: the string itself) —
    never by an `owner/repo#N`, which names another (or an unprovable) repository."""
    return "/" not in claimed and claimed in ids


def skip_ids(plan_ids: set[str], plan_review: bool) -> set[str]:
    return {f"{i}-plan" for i in plan_ids} if plan_review else plan_ids


def _skip_kind(m) -> str:
    """A skip line's kind as the evidence rows name it (`codex-review` is `cross-model`)."""
    return "cross-model" if m.group("kind") == "codex-review" else m.group("kind")


def _bound_skips(line: str, ids: set) -> frozenset:
    """The skip kinds this one line names for the work `ids`."""
    return frozenset(_skip_kind(m) for m in SKIP_LINE.finditer(line)
                     if _binds(m.group("work"), ids))


def _bound_root_cause(line: str, ids: set) -> bool:
    """Whether this one line names a ROOT-CAUSE of the work `ids`."""
    return any(_binds(m.group("work"), ids) for m in ROOT_CAUSE_LINE.finditer(line))


def _skips(texts: list[str], ids: set) -> frozenset:
    return frozenset().union(*(_bound_skips(t, ids) for t in texts))


def _refuted(texts: list[str], ids: set, keep=None) -> bool:
    return any(_binds(m.group("work"), ids) and (keep is None or keep(m.group("text")))
               for t in texts for m in REFUTE_LINE.finditer(t))


_RATED_FROM = re.compile(r"rated from `(?P<path>[^`]+)`")


def _refute_counts(root: Path, text: str, at: str | None, head: str | None) -> bool:
    """Does this plan REFUTE line count for the attestation at hand? A line rated from a
    refuter report is bound to it (code review r2, ruling 3): it counts only with its rated
    file readable at `at`, naming that report as it stands, and a refuted range whose gate
    delta at head is still the one the refuter saw (`refute_rated.bound`)."""
    rated = _RATED_FROM.search(text)
    if rated is None:
        return True
    if not (at and head):
        return False
    import refute_rated  # noqa: PLC0415
    source = rated.group("path")
    return not refute_rated.bound(root, _show(root, at, refute_rated.rated_path(source)), source, at, head)


def _root_caused(texts: list[str], ids: set) -> bool:
    return any(_bound_root_cause(t, ids) for t in texts)


def _fix_streak(root: Path, base: str | None, head: str | None) -> int | None:
    import check_fix_streak  # noqa: PLC0415 — only a code pass needs it
    if not (base and head):
        return None
    return check_fix_streak.max_streak(root, base, head)


# --- what the branch adds: blocked code rounds and journal records (v2.77) ---------
# A blocked round is the branch's when its line's content is absent from every record file
# at the fork point — compared by content, wherever the line went: `compact_journal` folding
# a shard into `archive/` makes no old line new, a rebase keeps a line the branch's, and a
# merge of main moves the fork along (plan review rounds 3–4). Journal evidence is read by
# the evidence readers on both sides of that fork, from the snapshot the attestation writes
# (head plus today's shard/--with), never by a second content normalization. An earlier work
# of the same issue, already on main, lends this one neither its blocks nor its skips and
# causes.

# the skips a branch's journal may carry: the per-round duties (`replan`, `class-test`) whose
# ROOT-CAUSE lines the journal holds too; `ac-trace`, `cross-model`, `refute` and every other
# kind count from the plan alone, as before v2.77
JOURNAL_SKIPS = frozenset({"replan", "class-test"})
_LIST_LEAD = re.compile(r"^\s*(?:(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?")
# a reason after `sites: none —`, not the brief's placeholder
_REASON = re.compile(r"^" + PLACEHOLDER + r"\S")


def _content(line: str) -> str:
    """A record line as compared across files: no list marker, no surrounding blanks."""
    return _LIST_LEAD.sub("", line).strip()


def _fork(root: Path, head: str) -> str | None:
    """The head's fork point from the integration branch (`check_review.merge_base`);
    "" when the head is on an integration ref itself — no round of its own; None when
    git cannot tell (no integration ref, an ambiguous fork): unknown, never "none"."""
    try:
        fork = merge_base(root, head)
    except GitReadError:
        return None
    if fork:
        return fork
    # merged or missing, told apart as `check_review.full_round_base_problem` does
    contained = any(_git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").returncode == 0
                    and _git(root, "merge-base", "--is-ancestor", head, ref).returncode == 0
                    for ref in integration_refs(root))
    return "" if contained else None


def _lexical_rel(root: Path, p: Path) -> tuple[str | None, str]:
    """(repo-relative posix path, why) of `p`, from the strings alone: no lstat, no
    resolve — `root` is the resolved root the caller holds."""
    p = Path(os.path.normpath(p if Path(p).is_absolute() else root / p))
    try:
        rel = p.relative_to(root).as_posix()
    except ValueError:
        return None, f"{p} is outside this repository — refused"
    if rel in ("", ".") or rel.startswith("../"):
        return None, f"{p} is outside this repository — refused"
    return rel, ""


def _link_problem(root: Path, rel: str) -> str:
    """Why `rel` is refused by an lstat walk of its components (a symlink as the path or a
    parent, a parent that is no directory), or "". A missing component ends the walk:
    nothing below it can be a link."""
    parts = rel.split("/")
    cur = os.fspath(root)
    for i, part in enumerate(parts):
        cur = os.path.join(cur, part)
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return ""
        except OSError as exc:
            return f"{rel} cannot be checked ({exc}) — refused"
        if stat.S_ISLNK(st.st_mode):
            if i == len(parts) - 1:
                return f"{rel} is a symlink — refused, not followed"
            return f"{rel} lies under the symlink {'/'.join(parts[:i + 1])} — refused, not followed"
        if i < len(parts) - 1 and not stat.S_ISDIR(st.st_mode):
            return f"{'/'.join(parts[:i + 1])} is no directory — {rel} refused"
    return ""


def _repo_rel(root: Path, p: Path) -> tuple[str | None, str]:
    """(lexical repo-relative path, why) for one path the attestation may write: the
    strings first (`_lexical_rel`), then every component with lstat (`_link_problem`), so
    a symlink (the path or any parent) is refused by name before anything follows it."""
    root = Path(os.path.realpath(root))
    rel, why = _lexical_rel(root, p)
    if rel is None:
        return None, why
    why = _link_problem(root, rel)
    return (None, why) if why else (rel, "")


def _jrel(root: Path, journal_dir: Path | None) -> str:
    """The attested `--journal-dir` as a repository path, from the strings alone (I12: an
    object reader asks no lstat); "" when it lies outside the repository."""
    if journal_dir is None:
        return ""
    rel, _why = _lexical_rel(root, journal_dir)
    return rel or ""


def _at_fork(root: Path, fork: str, journal_dir: Path | None = None, *, jrel: str | None = None
             ) -> tuple[set[str], list[str]] | None:
    """(the contents of every line at the fork point as the round counter reads blocks, the
    journal texts there for the evidence readers). The blocks are read as `attest._texts`
    reads them — a journal less its fences, a plan as rendered; a line quoted in a fence on
    main is no line of the fork: it hides no real line of the branch. None when git cannot
    read them (`_records_at`, I12). `jrel`: the `--journal-dir` as the snapshot placed it."""
    texts = _records_at(root, fork, RECORD_KINDS, _jrel(root, journal_dir) if jrel is None else jrel)
    if texts is None:
        return None
    journal = [text for rel, text in texts if record_kind(rel) in ("journal", None)]
    plans = [text for rel, text in texts if record_kind(rel) not in ("journal", None)]

    def contents(views: list[str]) -> set[str]:
        return {_content(ln) for text in views for ln in text.splitlines() if ln.strip()}
    return (contents([_unfenced(t) for t in journal] + [readable(t) for t in plans]), journal)


# `dir_fd` and `O_NOFOLLOW` as the platform has them, fixed at import: a later patch of
def append_checked(root: Path, rel: str, ident: tuple[int, int] | None, data: bytes,
                   separate: bytes = b"") -> str:
    """Append `data` to `rel` under `root` after verifying no symlink component exists.
    `ident` is checked if provided; `separate` is prepended when appending to a non-empty file.
    Returns "" on success, else an error message."""
    root_p = Path(os.path.realpath(root))
    why = _link_problem(root_p, rel)
    if why:
        return f"{why} — nothing appended"
    path = root_p / rel
    try:
        if path.exists():
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode) or (ident is not None and (st.st_dev, st.st_ino) != ident):
                return f"{rel} is another file than the one checked at the start — nothing appended"
            prefix = separate if st.st_size else b""
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            prefix = b""
        with path.open("ab") as fh:
            fh.write(prefix + data)
        return ""
    except OSError as exc:
        return f"{rel} cannot be written ({exc}) — nothing appended"


def _repo_file(root: Path, p: Path, *, may_be_missing: bool
               ) -> tuple[str, bytes | None, tuple[int, int] | None] | tuple[None, str, None]:
    """(repo-relative path, bytes, (st_dev, st_ino)) of one path the attestation may
    write, or (None, why, None). Checks containment and refuses any symlink component."""
    root = Path(os.path.realpath(root))
    rel, why = _lexical_rel(root, p)
    if rel is None:
        return None, why, None
    why = _link_problem(root, rel)
    if why:
        return None, why, None
    full = root / rel
    try:
        st = os.lstat(full)
    except FileNotFoundError:
        return (rel, None, None) if may_be_missing else (None, f"{rel} is no file in this repository", None)
    except OSError as exc:
        return None, f"{rel} cannot be checked ({exc}) — refused", None
    if not stat.S_ISREG(st.st_mode):
        return None, f"{rel} is not a regular file — refused", None
    try:
        return rel, full.read_bytes(), (st.st_dev, st.st_ino)
    except OSError as exc:
        return None, f"{rel} cannot be read ({exc}) — refused", None


def attestation_files(root: Path, target: Path, with_files: list[Path],
                      journal_dir: Path | None = None
                      ) -> tuple[list[tuple[str, bytes | None]], list[str]]:
    """The one file set this attestation fixes: today's journal shard plus every `--with`
    record, as (repo-relative path, bytes). `attest.py` commits exactly these paths and
    the evidence check reads exactly these bytes — neither derives the set itself.
    None bytes: the journal target does not exist yet (attest writes it). Every path is
    checked by `_repo_file` before it is read; a refusal names it and is returned, never
    swallowed. Only the journal target contributes journal evidence; a report or plan
    rides the commit but is no shard. A path is carried once: named twice with the same
    bytes it is one entry, with different bytes it is refused (#308 R5)."""
    reads, problems, _jrel = _attestation_reads(root, target, with_files, journal_dir)
    return [(rel, data) for rel, data, _ident in reads], problems


def _attestation_reads(root: Path, target: Path, with_files: list[Path],
                       journal_dir: Path | None
                       ) -> tuple[list[tuple[str, bytes | None, tuple[int, int] | None]], list[str], str]:
    """`attestation_files` with each file's (st_dev, st_ino), and `jrel`: the attested
    `--journal-dir` as a repository path ("" for none, or a refused one)."""
    root = Path(os.path.realpath(root))
    files: list[tuple[str, bytes | None, tuple[int, int] | None]] = []
    problems: list[str] = []
    jrel = ""
    if journal_dir is not None:
        jrel, why = _repo_rel(root, journal_dir)
        if jrel is None:
            problems.append(why)  # the override itself is checked before any shard below it
            jrel = ""
    for p, may_be_missing in [(target, True), *((p, False) for p in with_files)]:
        rel, got, ident = _repo_file(root, p, may_be_missing=may_be_missing)
        if rel is None:
            problems.append(got)
            continue
        if may_be_missing and record_kind(rel) != "journal" and not (
                jrel and (rel == jrel or rel.startswith(jrel + "/"))):
            problems.append(f"{rel} is no journal shard — the attestation writes only its journal")
            continue
        seen = {r: d for r, d, _i in files}
        if rel in seen:
            if seen[rel] != got:
                problems.append(f"{rel} is named twice and read with different bytes — refused")
            continue
        files.append((rel, got, ident))
    return files, problems, jrel


# --- the snapshot (#308 round 6, design §4) ----------------------------------------

@dataclass(frozen=True)
class SnapFile:
    """One file of the snapshot: the bytes read through the checked descriptor and what
    the write phase compares against."""
    rel: str
    data: bytes | None  # None: today's shard, not yet written
    ident: tuple[int, int] | None  # (st_dev, st_ino) of the descriptor the bytes came from
    mode: str = "100644"  # 100755 only where `old` holds the path so (I4)
    index: str | None = None  # the index entry's oid at the snapshot; None: no entry
    blob: str | None = None  # the oid of `data`


@dataclass(frozen=True)
class Snapshot:
    """What one attestation fixes before it decides (design §4): `old` (HEAD at the
    snapshot), the files it carries, `E` (head plus them: the evidence) and `T0` (`old`
    plus them: the round counter), and the record sets of both trees, read once (§9)."""
    old: str | None
    head: str | None
    files: tuple[SnapFile, ...]
    jrel: str = ""
    E: str | None = None
    T0: str | None = None
    records_E: list[tuple[str, str]] | None = None
    records_T0: list[tuple[str, str]] | None = None
    problems: tuple[str, ...] = ()

    @property
    def carried(self) -> list[tuple[str, bytes | None]]:
        return [(f.rel, f.data) for f in self.files]


def _rev(root: Path, rev: str) -> str | None:
    r = _git(root, "rev-parse", "--verify", "-q", rev)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _entries(out: str) -> dict[str, tuple[str, str]]:
    """path -> (mode, oid) of `ls-tree -z` (`<mode> <type> <oid>\\t<path>`) or `ls-files
    -s -z` (`<mode> <oid> <stage>\\t<path>`) output; a path in conflict maps to ("", "")."""
    out_map: dict[str, tuple[str, str]] = {}
    for raw in out.split("\0"):
        if not raw:
            continue
        meta, _tab, path = raw.partition("\t")
        fields = meta.split()
        if len(fields) != 3:
            continue
        mode, oid = fields[0], fields[2] if fields[1] in ("blob", "tree", "commit") else fields[1]
        conflict = fields[1] not in ("blob", "tree", "commit") and fields[2] != "0"
        out_map[path] = ("", "") if conflict or path in out_map else (mode, oid)
    return out_map


def _hash_blob(root: Path, data: bytes) -> str | None:
    r = subprocess.run(["git", "-C", str(root), "hash-object", "-w", "--stdin"], input=data,
                       capture_output=True, env=git_environment(), check=False)
    return r.stdout.decode().strip() if r.returncode == 0 else None


def _tree_with(root: Path, base: str | None, files: list[SnapFile]) -> str | None:
    """The tree of `base` (none: empty) with `files`' blobs laid over it, built in a
    private index in a temporary directory outside the worktree (I13′). None on failure."""
    with tempfile.TemporaryDirectory(prefix="attest-index-") as tmp:
        env = {**git_environment(), "GIT_INDEX_FILE": os.path.join(tmp, "index")}

        def run(*args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
            return subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True,
                                  env=env, check=False)
        if run("read-tree", *([base] if base else ["--empty"])).returncode:
            return None
        info = b"".join(f"{f.mode} {f.blob}\t{f.rel}\0".encode("utf-8", "surrogateescape")
                        for f in files if f.blob)
        if info and run("update-index", "--add", "--replace", "-z", "--index-info", data=info).returncode:
            return None
        tree = run("write-tree")
        return tree.stdout.decode().strip() if tree.returncode == 0 else None


def snapshot(root: Path, target: Path, with_files: list[Path], journal_dir: Path | None,
             head: str | None = None) -> Snapshot:
    """The one snapshot of this attestation (design §4, D-6): `old` first, then the file
    set (`_attestation_reads`: the path check, the bytes through the checked descriptor),
    each file's mode from `old` (I4) and its index entry — one that is neither `old`'s
    nor the snapshot's blob is foreign work and refused (I6) — then the blobs and the two
    trees `E` (head + files) and `T0` (`old` + files), and their record sets, each read
    once (`_records_at`, §9). `head` defaults to `old`. No path-level read of the
    worktree below the root: the bytes come from the descriptors alone."""
    root = Path(os.path.realpath(root))
    old = _rev(root, "HEAD^{commit}")
    head = head or old
    reads, problems, jrel = _attestation_reads(root, target, with_files, journal_dir)
    rels = [rel for rel, _data, _ident in reads]
    at_old = _entries(_git(root, "--literal-pathspecs", "ls-tree", "-z", old, "--", *rels).stdout) \
        if old and rels else {}
    index = _entries(_git(root, "--literal-pathspecs", "ls-files", "-s", "-z", "--", *rels).stdout) \
        if rels else {}
    files: list[SnapFile] = []
    for rel, data, ident in reads:
        blob = _hash_blob(root, data) if data is not None else None
        if data is not None and blob is None:
            problems.append(f"{rel}: git hash-object failed — refused")
            continue
        was = at_old.get(rel)
        staged = index.get(rel)
        if staged == ("", ""):
            problems.append(f"{rel} is in conflict in the index — resolve it first")
        elif data is None and was is not None:
            problems.append(f"{rel} is at HEAD but missing in the worktree — restore it, or "
                            f"commit its removal first")
        elif staged is None and was is not None:
            problems.append(f"{rel} is staged as removed — foreign work in the index; commit or "
                            f"unstage it first")
        elif staged is not None and staged[1] not in {blob, was[1] if was else None}:
            problems.append(f"{rel} is staged with other bytes than the worktree and HEAD hold "
                            f"({staged[1][:12]}) — foreign work in the index; commit or unstage it "
                            f"first")
        files.append(SnapFile(rel, data, ident, "100755" if was and was[0] == "100755" else "100644",
                              staged[1] if staged else None, blob))
    t0 = _tree_with(root, old, files)
    e = t0 if head == old else (_tree_with(root, head, files) if head else None)
    if t0 is None or e is None:
        problems.append("git cannot build the snapshot's trees — refused")
    records_t0 = _records_at(root, t0, RECORD_KINDS, jrel) if t0 else None
    records_e = records_t0 if e == t0 else (_records_at(root, e, RECORD_KINDS, jrel) if e else None)
    return Snapshot(old, head, tuple(files), jrel, e, t0, records_e, records_t0, tuple(problems))


def with_head(root: Path, snap: Snapshot, head: str | None) -> Snapshot:
    """`snap` with its evidence tree `E` rebuilt at `head` from the same checked files —
    for a head first known from the snapshot's own report bytes (T1, #487)."""
    if head == snap.head:
        return snap
    root = Path(os.path.realpath(root))
    e = snap.T0 if head == snap.old else (_tree_with(root, head, list(snap.files)) if head else None)
    records_e = snap.records_T0 if e == snap.T0 else (
        _records_at(root, e, RECORD_KINDS, snap.jrel) if e else None)
    problems = snap.problems + (() if e else ("git cannot build the snapshot's trees — refused",))
    return replace(snap, head=head, E=e, records_E=records_e, problems=problems)


_LINK_MODES = ("120000", "160000")


def _homes(kinds: tuple[str, ...], jrel: str) -> list[str]:
    homes = []
    if "journal" in kinds:
        homes += [JOURNAL_DIR, *([jrel] if jrel and jrel != JOURNAL_DIR else [])]
    if "plan" in kinds or "plan-archive" in kinds:
        homes.append(PLANS_ACTIVE)
    if "spec-plan" in kinds:
        homes.append(SPECS_DIR)
    return homes


def _records_at(root: Path, ref: str, kinds: tuple[str, ...], jrel: str, *, ignore_design: bool = False,
                decode_errors: str = "replace"
                ) -> list[tuple[str, str]] | None:
    """(path, text) of every record of `kinds` in the tree `ref` — the journal's shards
    include the `.md` files under `jrel`, the attested `--journal-dir` — or None when the
    tree cannot be read or holds no answer (I12, design §9): every prefix of a home or of
    `jrel` is absent or a directory (040000); a symlink or gitlink that is a record, or on
    the way to one, is unknown — never its link text, never an empty home (§10,
    I12-Minor); any other such entry is no record and passed over. Git objects only: no
    path of the worktree is touched, the pathspecs are literal, a blob is read by oid."""
    homes = _homes(kinds, jrel)
    if not homes:
        return []
    # one non-recursive listing per depth: given `a` and `a/b` at once, ls-tree shows only
    # `a/b`, and an absent `a` would look like an absent `a/b`
    top: dict[str, tuple[str, str]] = {}
    for depth in range(1, max(len(h.split("/")) for h in homes) + 1):
        level = list(dict.fromkeys("/".join(h.split("/")[:depth]) for h in homes
                                   if len(h.split("/")) >= depth))
        r = _git(root, "--literal-pathspecs", "ls-tree", "-z", ref, "--", *level)
        if r.returncode:
            return None
        top |= _entries(r.stdout)
    present = []
    for h in homes:
        parts = h.split("/")
        for i in range(len(parts)):
            entry = top.get("/".join(parts[:i + 1]))
            if entry is None:
                break  # absent: nothing below it
            if entry[0] != "040000":
                return None
        else:
            present.append(h)
    if not present:
        return []
    r = _git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", ref, "--", *present)
    if r.returncode:
        return None

    def journal(rel: str) -> bool:
        return "journal" in kinds and bool(jrel) and rel.startswith(jrel + "/")

    def record(rel: str) -> bool:
        kind = record_kind(rel)
        if ignore_design and kind in ("plan", "plan-archive") and Path(rel).name.startswith(DESIGN_DOC_PREFIX):
            return False
        return kind in kinds or (journal(rel) and rel.endswith(".md"))
    out: list[tuple[str, str]] = []
    for rel, (mode, oid) in _entries(r.stdout).items():
        if mode in _LINK_MODES:
            if record(rel) or journal(rel) or record(rel + "/x.md") or record(f"{rel}/{SPEC_PLAN}"):
                return None
            continue
        if not record(rel):
            continue
        blob = subprocess.run(["git", "-C", str(root), "cat-file", "blob", oid], capture_output=True,
                              env=git_environment(), check=False)
        if blob.returncode:
            return None
        out.append((rel, blob.stdout.decode("utf-8", errors=decode_errors)))
    return out


def _evidence_keys(line: str, plan_ids: set, skip_ids: set) -> frozenset:
    """The evidence one rendered line carries, as the readers count it: this work's
    ROOT-CAUSE lines and the skip kinds the journal may lift (`JOURNAL_SKIPS`). The keys
    are the readers' own parsed fields, so a quotation the reader rejects carries none."""
    keys = set()
    for m in ROOT_CAUSE_LINE.finditer(line):
        if _binds(m.group("work"), plan_ids):
            keys.add(("root-cause", m.group("work"), int(m.group("round")),
                      m.group("text").strip()))
    for m in SKIP_LINE.finditer(line):
        if _binds(m.group("work"), skip_ids):
            kind = _skip_kind(m)
            if kind in JOURNAL_SKIPS:
                keys.add(("skip", kind, m.group("work"), m.group("reason").strip()))
    return frozenset(keys)


def _journal_keys(texts: list[str], plan_ids: set, skip_ids: set) -> set:
    """Every evidence key the readers find in `texts`, as rendered (fences and comments
    removed)."""
    return {key for text in texts for line in readable(text).splitlines()
            for key in _evidence_keys(line, plan_ids, skip_ids)}


def _journal_records(root: Path, head: str, journal_dir: Path | None,
                     snapshot: Snapshot | None) -> list[str] | None:
    """The journal texts the evidence reads: those of `E` (head plus the files this
    attestation carries, `Snapshot.records_E`), or at `head` without a snapshot. The
    shards of a `--journal-dir` carry no record kind of their own. None: unknown."""
    if snapshot is not None:
        records = snapshot.records_E
    else:
        records = _records_at(root, head, ("journal",), _jrel(root, journal_dir))
    if records is None:
        return None
    return [text for rel, text in records if record_kind(rel) in ("journal", None)]


def _branch_records(root: Path, head: str, blocks: list[tuple[int, str]] | None,
                    journal_dir: Path | None, plan_ids: set, skip_ids: set,
                    snapshot: Snapshot | None = None
                    ) -> tuple[list[int] | None, str, frozenset]:
    """(the blocked code rounds the branch adds, its journal records, the evidence keys the
    readers saw at the fork and in `E`). The rounds are those of `blocks` —
    `attest.block_lines` at T0, the set the round counter counts — less the lines present
    at the fork point. None: unknown. The journal records are read by the same evidence
    readers from `E` (`_journal_records`) less what the fork already holds; what that run
    yields counts, nothing else. Objects only (I12): a worktree evidence line outside `E`
    is refused by `_foreign_shard_problems`, never counted here."""
    fork = _fork(root, head)
    if fork == "":
        return [], "", frozenset()
    old = (_at_fork(root, fork, journal_dir, jrel=snapshot.jrel if snapshot is not None else None)
           if fork is not None else None)
    journal = _journal_records(root, head, journal_dir, snapshot)
    if old is None or blocks is None or journal is None:
        return None, "", frozenset()
    old_blocks, old_journal = old
    rounds = sorted({r for r, line in blocks if _content(line) not in old_blocks})
    fork_keys = _journal_keys(old_journal, plan_ids, skip_ids)
    rendered = [line for text in journal for line in readable(text).splitlines()]
    seen = {key for line in rendered for key in _evidence_keys(line, plan_ids, skip_ids)}
    new_keys = seen - fork_keys
    new = [line for line in rendered if _evidence_keys(line, plan_ids, skip_ids) & new_keys]
    return rounds, "\n".join(new), frozenset(fork_keys | seen)


def journal_cross_model_skip(root: Path, head: str, journal_dir: Path | None, skip_ids: set,
                             snapshot: Snapshot | None) -> str:
    """#538 armed (Tier 2 only, `gather`): the first `skipped cross-model work=<id>: …` line
    of the branch's journal at E (committed or carried — never the worktree alone) bound by
    the phase ids, absent at the fork point and absent from the journal at the integration
    ref's tip. "" when none, or when the fork, the integration ref or either journal cannot
    be read: the lift is withheld. `JOURNAL_SKIPS` and `_evidence_keys` stay as they are."""
    def keys(texts: list[str]) -> set:
        return {(m.group("work"), m.group("reason").strip()) for text in texts
                for line in readable(text).splitlines() for m in SKIP_LINE.finditer(line)
                if _skip_kind(m) == "cross-model" and _binds(m.group("work"), skip_ids)}
    fork = _fork(root, head)
    target = integration_ref(root, head) if fork else None
    jrel = snapshot.jrel if snapshot is not None else None
    old = _at_fork(root, fork, journal_dir, jrel=jrel) if fork else None
    there = _at_fork(root, target, journal_dir, jrel=jrel) if target else None
    journal = _journal_records(root, head, journal_dir, snapshot)
    if old is None or there is None or journal is None:
        return ""
    held = keys(old[1]) | keys(there[1])
    for text in journal:
        for line in readable(text).splitlines():
            if keys([line]) - held:
                return line.strip()
    return ""


def _foreign_shard_problems(root: Path, head: str, journal_dir: Path | None, plan_ids: set,
                            skip_ids: set, known: frozenset) -> list[str]:
    """AC-2, a refusal reader (I5): a worktree journal line whose evidence (this work's
    ROOT-CAUSE, the skip kinds the journal counts) is neither at the fork nor in `E`
    (`known`) is refused by name — committed or carried, it would count; only in the
    worktree it must not count in silence. The set read is that of `_root_caused`/`_skips`,
    so foreign work and kinds read only from the plan stay invisible."""
    problems: list[str] = []
    for rel, f in record_files(root, ("journal",), journal_dir=journal_dir):
        safe_rel, data, _ident = _repo_file(root, f, may_be_missing=False)
        if safe_rel is None:
            problems.append(f"{rel}: {data}")
            continue
        for n, line in enumerate(readable(data.decode("utf-8", errors="replace")).splitlines(), 1):
            if _evidence_keys(line, plan_ids, skip_ids) - known:
                problems.append(
                    f"{rel}:{n}: `{line.strip()}` is neither at {head[:12]} nor carried by this "
                    f"attestation — commit it, or pass {rel} with --with")
    return problems


def _tracked(root: Path, head: str) -> list[str] | None:
    r = _git(root, "ls-tree", "-r", "-z", "--name-only", head)
    return [p for p in r.stdout.split("\0") if p] if r.returncode == 0 else None


def _suffix_hits(file: str, tracked: list[str]) -> list[str]:
    """The tracked paths that end in `file` below a directory (never `file` itself)."""
    return [p for p in tracked if p.endswith("/" + file)]


def _test_file(file: str, tracked: list[str] | None) -> tuple[str | None, str]:
    """(the tracked path a reference names, why none): the path itself, or the one tracked
    path ending in it — a pytest id relative to its rootdir (`backend/`), a JUnit
    `classname` path. Several are none: a guess could pick another test (fail closed)."""
    if tracked is None:
        return None, "git cannot list the files at head"
    file = file.removeprefix("./")
    if file in tracked:
        return file, ""
    hits = _suffix_hits(file, tracked)
    if len(hits) == 1:
        return hits[0], ""
    if hits:
        return None, f"{file} names several tracked files at head ({', '.join(hits[:3])}) — name the path"
    return None, f"{file} is no tracked file at head"


class Resolved(NamedTuple):
    file: str
    name: str
    path: str | None
    why: str | None


class Identity(NamedTuple):
    path: str
    name: str


def identity_of(resolved: Resolved) -> Identity | None:
    """The test identity a `Resolved` names, or None: a `why` means the gate reads no test
    there, so the reference has no identity and collides with nothing. Every reader of an
    identity — the `sites:` check, the collision check, the class-test row — goes through
    this one function."""
    if resolved.why is not None or resolved.path is None:
        return None
    return Identity(resolved.path, resolved.name)


def resolve_tests(tests, files: list[str] | None, read, rules: dict) -> list[Resolved]:
    """The one reading of a test reference — the gate's (`_class_test_problem`) and
    red_evidence's (`_reference_problem`). `files` is the tracked listing (None: git
    could not list it); `read(rel)` returns the text at the reviewed side or None."""
    out: list[Resolved] = []
    for file, name in claimed_tests(tests):
        path, why = _test_file(file, files)
        if path is not None:
            why = text_status(read(path), path, name, rules)
        if why is not None and path == file.removeprefix("./"):
            # the exact path refuses: a pytest id relative to its rootdir (`backend/`) names
            # the one deeper namesake that holds the test; several stay a guess
            other = _suffix_hits(path, files or [])
            if len(other) == 1 and text_status(read(other[0]), other[0], name, rules) is None:
                why = None
                path = other[0]
        out.append(Resolved(file, name, path, why))
    return out


def _class_test_problem(root: Path, head: str, text: str, tracked: list[str] | None,
                        rules: dict) -> str | None:
    """Why one ROOT-CAUSE line's text is no class test, or None: `sites: none — <reason>`,
    or sites and a test after them that `test_status` finds at head (through the one
    resolver, `resolve_tests`)."""
    _cause, sites, tests = root_cause_parts(text)
    if sites is None:
        return "its ROOT-CAUSE line names no `sites:`"
    if not sites:
        return "its `sites:` segment is empty"
    if sites.lower() == "none":
        return None if _REASON.match(tests) else "`sites: none` without a reason after it"
    if not claimed_tests(tests):
        return "its ROOT-CAUSE line names no `<path>::<test>` after `sites:`"
    refs = resolve_tests(tests, tracked, lambda rel: _show(root, head, rel), rules)
    if any(identity_of(r) is not None for r in refs):
        return None
    return "; ".join(r.why for r in refs)


def _class_tests_open(root: Path, head: str, rounds: list[int], texts: list[str], ids: set,
                      rules: dict) -> tuple[str, ...]:
    """`<round> (<why>)` per blocked round without a class test among `texts`' ROOT-CAUSE
    lines of the work (`ids`); one line of the round that is one suffices."""
    causes: dict[int, list[str]] = {}
    for t in texts:
        for m in ROOT_CAUSE_LINE.finditer(t):
            if _binds(m.group("work"), ids):
                causes.setdefault(int(m.group("round")), []).append(m.group("text"))
    tracked = _tracked(root, head) if causes else None
    out = []
    for r in rounds:
        whys = [_class_test_problem(root, head, text, tracked, rules) for text in causes.get(r, [])]
        if None not in whys:
            out.append(f"{r} ({whys[0] if whys else 'no ROOT-CAUSE line'})")
    return tuple(out)


def _plan(root: Path, ids: set, head: str, snapshot: Snapshot | None = None, *, work: str | None = None,
          ignore_design: bool = False, strict_identity: bool = False
          ) -> tuple[str, str, str, str]:
    """(state, path, text at head, records appended since) of the work's plan —
    active or Spec Kit, else archived (a late lens attests after the plan's own archive
    commit). Objects only (I12): the plans at head (`_records_at`), the appended records
    from `E` — only when the plan rides this attestation (#308 R5), at its path or its
    archive path. `differs`: the riding plan holds more than records appended after the
    plan's last line (E1, the gate's `records_only`); the worktree and the index are read
    for that refusal apart (`_plan_differs`), never for what counts. Without a snapshot
    (`dispatch`'s preview) nothing rides."""
    try:
        records = _records_at(root, head, PLAN_KINDS + ("plan-archive",), "", ignore_design=ignore_design,
                              decode_errors="strict" if strict_identity else "replace")
    except UnicodeDecodeError:
        return "unreadable", "", "", ""
    if records is None:
        return "unreadable", "", "", ""
    found = [(rel, text) for rel, text in records
             if ids & {work_key(i) for i in _plan_work_ids(plan_stem(rel), _unfenced(text),
                                                            include_dedated=True)}]
    exact = [f for f in found if work in (plan_stem(f[0]), DATE_PREFIX.sub("", plan_stem(f[0])))]
    if strict_identity:
        # A pinned lookup has no checkout context. An issue has to be unique
        # across all plan kinds, including archived siblings.
        if work is not None and not isinstance(work_key(work), tuple):
            found = exact
    elif work is not None and not isinstance(work_key(work), tuple) and len(exact) == 1:
        found = exact
    else:
        active = [f for f in found if record_kind(f[0]) != "plan-archive"]
        found = active or found
        if len(found) > 1:
            found = [f for f in found if work_key(plan_stem(f[0])) in ids] or found
    if not found:
        return "missing", "", "", ""
    if len(found) > 1:
        return "ambiguous", ", ".join(rel for rel, _t in found), "", ""
    rel, text = found[0]
    if snapshot is None:
        return "ok", rel, text, ""
    # a plan archived by its own commit after a first lens rides at its archive path
    moved = _archived_as(root, rel)
    riding_rels = {f.rel for f in snapshot.files if f.data is not None}
    at_e = dict(snapshot.records_E or [])
    now = next((at_e[p] for p in (rel, moved) if p in riding_rels and p in at_e), None)
    if now is None or now == text:
        return "ok", rel, text, ""
    if not records_only(text, now):
        return "differs", rel, text, ""
    added = now[len(text):] if now.startswith(text) else "\n".join(
        ln for ln in now.splitlines() if ln not in set(text.splitlines()))
    return "ok", rel, text, added


def work_plan(root: Path, work: str, head: str) -> tuple[str, str]:
    """Resolve a bundle work by the same plan records and branch leaf as attest."""
    from attest import round_ids  # late: attest imports this module

    records = _records_at(root, head, PLAN_KINDS + ("plan-archive",), "")
    if records is None:
        return "unreadable", ""
    ids = round_ids(argparse.Namespace(work=work), root, records)
    state, rel, _, _ = _plan(root, {work_key(i) for i in ids}, head, work=work)
    return state, rel


def work_plan_scope(root: Path, work: str, head: str) -> tuple[str, str, list[str]]:
    """Check that the resolved plan's report keys are exclusive before narrowing."""
    import ui_evidence

    state, rel = work_plan(root, work, head)
    if state != "ok":
        return state, rel, []
    try:
        plans = ui_evidence.regular_plans(root, head, own_rel=rel)
        if rel not in plans:
            return "unreadable", rel, []
        shared = ui_evidence.shared_plan_keys(rel, plans)
    except ui_evidence.GitFailed:
        return "unreadable", rel, []
    return ("ambiguous" if shared else "ok"), rel, shared


def _archived_as(root: Path, rel: str) -> str:
    """Where the archive takes this plan (`attest.archive_rel`, lexical) — a plan archived
    by its own commit after a first lens is read where it went."""
    from attest import archive_rel  # late: attest imports this module
    return archive_rel(rel)


def _plan_differs(root: Path, rel: str, text: str) -> bool:
    """A refusal reader (I5): does the worktree or the index hold more of the plan `rel`
    than records appended after its text at head (E1)? Read for the refusal only — what
    counts comes from `E` (`_plan`)."""
    moved = _archived_as(root, rel)
    return any(now and now != text and not records_only(text, now)
               for now in (_worktree_text(root, rel) or _worktree_text(root, moved),
                           _index_text(root, rel) or _index_text(root, moved)))


def _worktree_text(root: Path, rel: str) -> str:
    """The file in the worktree; "" when it is not there (deleted or unreadable)."""
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace") if rel else ""
    except OSError:
        return ""


def _index_text(root: Path, rel: str) -> str:
    r = _git(root, "show", f":{rel}") if rel else None
    return r.stdout if r is not None and r.returncode == 0 else ""


UNMEASURED_REPORT = "unmeasured-report"  # plan_session_source: a report exists, without a model


def _planned_model(root: Path, issues: set[int]) -> tuple[str | None, bool]:
    """(the plan session's model from the newest `planned` report of the work's
    issues, whether such a report exists) — report.py. A report that measured no
    model still exists: the plan's own `plan-session model:` line, written by the
    session about itself, does not stand in for it (#230)."""
    if not issues:
        return None, False
    from report import UNMEASURED, read_reports  # late: report imports dispatch lazily
    rows = [r for r in read_reports(root) if r.get("issue") in issues and r.get("state") == "planned"]
    if not rows:
        return None, False
    newest = max(rows, key=lambda r: r.get("epoch") if isinstance(r.get("epoch"), int) else 0)
    model = str(newest.get("model") or "")
    return (None if model in ("", UNMEASURED) else model), True


# a criterion struck on purpose, with its reason (#234): `AC-3: struck — <reason>`
# or `dropped`. A terminal `moved to #N` or `moved: #N` names the follow-up issue.
# Listed, boxed or bold like a criterion line; a bare strike-through
# (`~~AC-3~~`) names no reason and strikes nothing. The mark is lower case and a
# hyphen separates only with spaces around it: `AC-3: Dropped: When the socket
# drops …` and `AC-3: Dropped-connection retry` are criteria (plan review, refute)
_STRUCK_MARK = r"(?:struck|dropped)(?:[ \t]*[—–:]|[ \t]+--?[ \t])"
_MOVED = (r"moved(?:[ \t]+to[ \t]+|[ \t]*:[ \t]*)(?:[\w.-]+/[\w.-]+)?#\d+(?![\w/])"
          r"(?:[ \t]*(?:—|–|--?)[ \t]+[^\s][^\n]*?)?[ \t]*$")
STRUCK_LINE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?(?:\[[ xX]\][ \t]+)?(?:\*\*)?" + _AC
    + r"(?:\*\*)?[ \t]*:(?:\*\*)?[ \t]*(?:" + _STRUCK_MARK + r"[ \t]*"
    + PLACEHOLDER + r"\S*\w|" + _MOVED + ")",
    re.MULTILINE)
# a test a line names: a file with its extension, then `::` (prose like `std::vector` is none)
_NAMES_A_TEST = re.compile(r"[\w./-]+\.\w+::\w")
# the report's confirmation of a strike: the same mark, the reason optional
_STRUCK_CONFIRMED = re.compile(r"(?:struck|dropped)(?:[ \t]*[—–:]|[ \t]+--?[ \t]|[ \t]*$)|" + _MOVED)


class CriterionRow(NamedTuple):
    line: int
    key: str
    body: str = ""
    proof: str = ""
    struck: bool = False
    table: bool = False
    malformed: bool = False

    @property
    def requirement(self) -> bool:
        return bool(self.body) and (self.table or not _NAMES_A_TEST.search(self.body))


_TABLE_ID = re.compile(_AC)
_TABLE_KEY = re.compile(_AC + r"(?:[ \t]+\([^()\n]+\))?")
_TABLE_STRIKE = re.compile(r"~~" + _AC + r"~~")
_TABLE_TEST_FILE = re.compile(
    r"(?:[\w.-]+/)*(?:(?:tests?|specs?|__tests__)/[\w./-]+|"
    r"(?:test_[\w.-]+|[\w.-]+[._-](?:test|spec|tests)))\.[\w]+",
    re.IGNORECASE,
)


def table_test_reference(cell: str) -> bool:
    value = cell.strip("`*_").strip()
    return bool(_NAMES_A_TEST.match(value) or _TABLE_TEST_FILE.fullmatch(value))


def _table_criterion(n: int, cells: list[str]) -> CriterionRow:
    first = cells[0]
    while len(cells) > 1 and not cells[-1]:
        cells.pop()
    if strike := _TABLE_STRIKE.fullmatch(first):
        key = ac_key(strike)
        valid = len(cells) == 2 and STRUCK_LINE.match(f"AC-{key}: {cells[1]}") is not None
        return CriterionRow(n, key, struck=valid, table=True, malformed=not valid)
    if match := AC_LINE.fullmatch(first):
        if match["body"] and len(cells) <= 2:
            if table_test_reference(match["body"]):
                return CriterionRow(n, ac_key(match), proof=match["body"], table=True)
            return CriterionRow(n, ac_key(match), match["body"], cells[1] if len(cells) == 2 else "",
                                table=True)
    if match := _TABLE_KEY.fullmatch(first.strip("`*_")):
        if len(cells) >= 2 and table_test_reference(cells[1]):
            return CriterionRow(n, ac_key(match), proof=cells[1], table=True)
        if len(cells) in (2, 3) and cells[1]:
            return CriterionRow(n, ac_key(match), cells[1], cells[2] if len(cells) == 3 else "", table=True)
    if match := _TABLE_ID.match(first.lstrip("~`*_")):
        return CriterionRow(n, ac_key(match), table=True, malformed=True)
    return CriterionRow(n, "", table=True)


def criteria_rows(text: str):
    """List criteria everywhere, and pipe rows only in visible Acceptance criteria sections."""
    lines = text.split("\n")
    in_acceptance = False
    if "|" in text:
        from check_plan_structure import _cells, _is_delimiter, _is_row

        boundaries = {h.lineno: h.level == 2 and h.text.casefold() == "acceptance criteria"
                      for h in headings(text) if h.level <= 2}
        shown = dict(visible_lines(text))
    else:
        boundaries, shown = {}, {}
    for n, line in enumerate(lines, 1):
        if n in boundaries:
            in_acceptance = boundaries[n]
        if match := AC_LINE.fullmatch(line):
            yield CriterionRow(n, ac_key(match), match["body"], struck=bool(STRUCK_LINE.match(line)))
        elif in_acceptance and "|" in line and shown.get(n) == line and _is_row(line):
            if _is_delimiter(line) or (n < len(lines) and _is_delimiter(lines[n])):
                yield CriterionRow(n, "", table=True)
            else:
                yield _table_criterion(n, _cells(line))


def struck(text: str, *, include_tables: bool = True) -> set[str]:
    """The criteria a text strikes, each with a reason."""
    if not include_tables:
        return {ac_key(m) for m in STRUCK_LINE.finditer(text)}
    rows = list(criteria_rows(text))
    live_list = {row.key for row in rows if not row.table and row.requirement and not row.struck}
    return {row.key for row in rows if row.struck and (not row.table or row.key not in live_list)}


# another issue's criterion, cited qualified: `#2659/AC-11`, `owner/repo#9/AC-2` (#287).
# Only this form is read as a citation; a bare `AC-<id>` is always the plan's own
_QUALIFIED = re.compile(r"(?<![\w&])(?:[\w.-]+/[\w.-]+)?#(?P<n>\d+)/" + _AC + r"(?![\w])")


def foreign_criteria(plan: str, spec: str) -> frozenset[str]:
    """The criteria the plan cites from another issue, qualified as `#N/AC-<id>` (#287) —
    not required, and named by attest, never dropped in silence. A bare `AC-<id>` stays
    the plan's own: prose cannot tell a citation from an own criterion with its origin."""
    return _criteria(plan, spec)[2]


def required_criteria(plan: str, spec: str, items: dict[str, set[str]] | None = None) -> frozenset[str]:
    """The criteria a code-review pass traces: every id the plan or its spec names,
    less those a `DoD-deviation: open` keeps open and those struck with a reason.
    A plan strikes only its own criteria: one the spec still names stays required
    unless the spec strikes it (#234 plan review: a plan line must not quietly drop
    a spec criterion). With the registry's `items`, a bare item id of a named story is
    no criterion but a mention to qualify (`unqualified_items`, #423)."""
    return _criteria(plan, spec, items)[0]


def struck_criteria(plan: str, spec: str) -> frozenset[str]:
    """The criteria struck with a reason — no test, but the code review's report
    confirms each (`AC-<id>: struck`), so a strike added after the plan review is
    seen by an independent reviewer (plan review)."""
    return _criteria(plan, spec)[1]


def _cited_elsewhere(plan: str, declared_in: str | None = None) -> tuple[str, set[str]]:
    """(the text with its citations of other issues blanked, the ids cited that way). A
    citation naming the number of an issue the plan declares — in any form `check_review`
    reads (`ref_token`), any repository — is no citation: it stays a mention (fail closed).
    `declared_in` is the text whose `issue:` lines say which issues are the work's own —
    the plan's, also when the spec's citations are blanked (a spec citing `#2831/AC-6`
    made AC-6 the work's own criterion, downstream #2840)."""
    from check_review import ISSUE_DECL, parse_issue_ref, ref_token  # noqa: PLC0415
    mine: set[int] = set()
    for m in ISSUE_DECL.finditer(plan if declared_in is None else declared_in + "\n" + plan):
        tok = ref_token(m.group(1))
        ref = parse_issue_ref(tok) or ((None, int(tok)) if tok.isascii() and tok.isdigit() else None)
        if ref:
            mine.add(ref[1])
    cited: set[str] = set()

    def blank(m: re.Match) -> str:
        if int(m.group("n")) in mine:
            return m.group(0)
        cited.add(ac_key(m))
        return " " * len(m.group(0))
    return _QUALIFIED.sub(blank, plan), cited


# any bare mention of an id, hyphen compounds included (`AC-4-Messung`): it keeps a cited id
# the plan's own (#287, fail closed)
_BARE_MENTION = re.compile(r"\b" + _AC + r"(?!\w)")
# a feature-registry item ref, `NAV-US-003#AC19` (v2.93 I4.7): the item of a story, not a
# criterion of the work. The story id is read loosely — the registry's `id_pattern` is the
# project's, and a plan is read without it: a token with a digit or a hyphen (`US12`,
# `nav-us-003`), never after `/` or `.` — a URL anchor (`spec#AC4`, `x.md#AC4`) is no
# story. A list `STORY-1#AC2,AC3` is one ref, and so is the shorthand that continues it
# right after a qualified item (#423, downstream #2918): `` `NAV-US-001#AC4`, `#AC5` ``,
# `NAV-US-001#AC41/AC73`. A free-standing `#AC4` may be a Markdown anchor: it stays
_REGISTRY_ITEM = r"AC[1-9]\d*(?![\w-])"
_REGISTRY_REF = re.compile(r"(?<![\w/.-])(?=[A-Za-z][\w-]*[\d-][\w-]*#)[A-Za-z][\w-]*#" + _REGISTRY_ITEM
                           + r"(?:`?(?:[ \t]*,[ \t]*`?#?|/`?)" + _REGISTRY_ITEM + r")*")
# a bare item id in prose (`AC160`, `AC41/AC73`): no hyphen, no `#` in front — the form a
# registry item has and a plan's own criterion (`AC-160`) does not (#423)
_LOOSE_ITEM = re.compile(r"(?<![\w#-])AC(?P<id>[1-9]\d*)(?![\w-])(?!\.\d)")


def _registry_refs_blanked(text: str) -> str:
    return _REGISTRY_REF.sub(lambda m: " " * len(m.group(0)), text)


def _named_criteria(plan: str, spec: str) -> tuple[str, str, set[str], set[str], set[str]]:
    """The legacy view before strikes, held-open and registry ambiguity exclusions."""
    plan, spec = (_registry_refs_blanked(_EXAMPLE_SPAN.sub(" ", t)) for t in (plan, spec))
    spec, cited_in_spec = _cited_elsewhere(spec, declared_in=plan)
    in_spec, _ = _criteria_mentions(spec)
    plan, cited = _cited_elsewhere(plan)
    cited |= cited_in_spec
    named, bare = _criteria_mentions(plan)
    named |= in_spec | (cited & bare)
    return plan, spec, named, in_spec, cited - named


def _criteria_mentions(text: str) -> tuple[set[str], set[str]]:
    table_keys = {row.key for row in criteria_rows(text) if row.table and row.key}
    return (table_keys | {ac_key(m) for m in AC_ID.finditer(text)},
            table_keys | {ac_key(m) for m in _BARE_MENTION.finditer(text)})


CRITERIA_MARKER = "<!-- form:criteria v1 seal={seal} -->"
CRITERIA_END = "<!-- /form:criteria -->"
_CRITERIA_START = re.compile(CRITERIA_MARKER.format(seal=r"([0-9a-f]{16})"))
_TICKED_DECLARATION = re.compile(r"`" + _AC + r"`[ \t]*:")
_FORM_DECLARATION = re.compile(
    r"^[ \t]*(?:>[ \t]*)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?"
    r"(?:\[[ xX]\][ \t]+)?(?:#{1,6}[ \t]+)?[*_`]*" + _AC + r"[*_`]*[ \t]*:")


def plan_form_path(rel: str) -> bool:
    path = Path(rel)
    return (path.suffix == ".md" and not path.name.startswith(DESIGN_DOC_PREFIX)
            and path.parent.as_posix() in (PLANS_ACTIVE, PLANS_ARCHIVE))


def form_encoding_ok(raw: str) -> bool:
    return not any(char in raw for char in ("\ufeff", "\ufffd", "\x00"))


def marker_lines(lines: list[str], name: str) -> list[int]:
    syntax = rf"<!--[ \t\n]*/?form:{re.escape(name)}(?![\w-])"
    marker = re.compile(syntax, re.IGNORECASE)
    standalone = re.compile(r"^[ \t]*(" + syntax + r")", re.IGNORECASE | re.MULTILINE)
    found = set()
    for content, group in groupby(enumerate(lines, 1), key=lambda row: bool(row[1].strip())):
        if not content:
            continue
        first, line = next(group)
        paragraph = "\n".join([line, *(line for _, line in group)])
        if not marker.search(paragraph):
            continue
        # Standalone markers also count in hidden blocks, where validation
        # rejects them. For inline comments, skip code spans within the paragraph.
        offsets = {m.start(1) for m in standalone.finditer(paragraph)}
        offsets.update(start for start, _ in _comment_spans(paragraph + "-->")
                       if marker.match(paragraph, start))
        found.update(first + paragraph.count("\n", 0, start) for start in offsets)
    return sorted(found)


def marker_visible(lines: list[str], line: int) -> bool:
    # A standalone marker disappears in the normal rendered view. Replace only
    # that line with visible text and ask the same reader what covers its location.
    probe = "form marker"
    view = "\n".join([*lines[:line - 1], probe, *lines[line:]])
    return dict(visible_lines(view)).get(line) == probe


def criteria_seal(lines: list[str]) -> str:
    interior = "".join(line.rstrip(" \t") + "\n" for line in lines)
    return hashlib.sha256(interior.encode("utf-8")).hexdigest()[:16]


def form_test_ref(body: str, *, quoted: bool) -> bool:
    """One complete test reference, with the file and title intact in attest."""
    if body.startswith("`") and body.endswith("`"):
        ref = body[1:-1]
    elif quoted:
        return False
    else:
        ref = body
    file, sep, name = ref.partition("::")
    test = attest_name(file, name.strip())
    return bool(sep and file and test and "`" not in ref and claimed_tests(body) == [(file, test)])


class CriteriaBlock(NamedTuple):
    start: int  # source line, 1-based
    end: int
    ids: frozenset[str]


def criteria_block(raw: str, rel: str = "plan", *, reseal: bool = False
                   ) -> tuple[CriteriaBlock | None, list[str]]:
    """Read the sealed plan form, or return findings that keep the legacy AC view."""
    lines = raw.splitlines()
    markers = marker_lines(lines, "criteria")
    if not markers:
        return None, []
    from check_plan_structure import criteria_findings, _is_proof

    start = markers[0]
    prefix = f"{rel}:{start}: form criteria"
    if not form_encoding_ok(raw):
        return None, [f"{prefix} needs UTF-8 without BOM or replacement characters"]
    opening = _CRITERIA_START.fullmatch(lines[start - 1])
    if len(markers) != 2 or not opening or lines[markers[-1] - 1] != CRITERIA_END:
        return None, [f"{prefix} needs one canonical opening seal and closing marker"]
    end = markers[-1]
    unfenced = dict(fenced_lines(raw)[0])
    if any(n not in unfenced or not marker_visible(lines, n) for n in markers):
        return None, [f"{prefix} markers must be outside fences and comments"]
    if problem := ambiguity_problem(raw):
        return None, [f"{prefix}: {problem}"]
    interior = lines[start:end - 1]
    if not reseal and opening[1] != criteria_seal(interior):
        return None, [f"{prefix} seal does not match the rows — use `form.py ac seal` after resolving edits"]
    rendered = visible(raw)
    shown = {n: line for n, line, _ in rendered}
    findings: list[str] = []
    requirements, proofs, strikes = {}, {}, {}
    for n, line in enumerate(interior, start + 1):
        if not line.strip():
            continue
        match = AC_LINE.fullmatch(line)
        if not match or not match["id"].isascii() or not match["body"] or shown.get(n) != line \
                or line.rstrip(" \t") != f"- AC-{ac_key(match)}: {match['body']}" \
                or "<!--" in line or "-->" in line:
            findings.append(f"{rel}:{n}: form criteria need a visible `- AC-<id>: <body>` row")
            continue
        key, body = ac_key(match), match["body"]
        if STRUCK_LINE.match(line):
            if key in strikes:
                findings.append(f"{rel}:{n}: form criteria repeat the strike for AC-{key}")
            strikes[key] = n
        elif _is_proof(body):
            proofs[key] = n
            if not form_test_ref(body, quoted=True):
                findings.append(f"{rel}:{n}: form criteria need one complete backticked PATH::TEST")
        else:
            requirements[key] = n
    for key in sorted(strikes.keys() & (requirements.keys() | proofs.keys())):
        findings.append(f"{rel}:{strikes[key]}: form criteria mix a strike with other rows for AC-{key}")
    for key in sorted(proofs.keys() - requirements.keys() - strikes.keys()):
        findings.append(f"{rel}:{proofs[key]}: form criteria have a test without a requirement for AC-{key}")
    findings += criteria_findings(rel, "\n" * start + "\n".join(interior), ["shall"], need_tests=True)
    ids = frozenset(requirements.keys() | strikes.keys())
    if not ids:
        findings.append(f"{prefix} needs at least one requirement or strike row")
    # Attest joins pieces separated by an inline comment. Rejoin them while
    # retaining the source line where the rendered declaration starts.
    outside: list[tuple[int, str]] = []
    for n, line, continued in rendered:
        if not start <= n <= end:
            if continued and outside:
                previous, text = outside[-1]
                outside[-1] = previous, text + line
            else:
                outside.append((n, line))
    table = {row.line: row.key for row in criteria_rows(raw) if row.table and row.key}
    for n, line in outside:
        if key := table.get(n):
            findings.append(f"{rel}:{n}: form criteria declare AC-{key} outside the sealed block")
            continue
        match = (AC_LINE.fullmatch(line) or _FORM_DECLARATION.match(_EXAMPLE_SPAN.sub(" ", line))
                 or _TICKED_DECLARATION.search(line)
                 or ("|" in line and AC_ID.search(line)))
        if match:
            findings.append(f"{rel}:{n}: form criteria declare AC-{ac_key(match)} outside the sealed block")
    return (None, findings) if findings else (CriteriaBlock(start, end, ids), [])


def _example_plan_stem(rel: object) -> str | None:
    if not isinstance(rel, str) or any(c in rel for c in "\\\0\n\r"):
        return None
    if any(part in ("", ".", "..") for part in rel.split("/")):
        return None
    kind = record_kind(rel)
    if kind == "spec-plan" or (kind in ("plan", "plan-archive")
                              and not Path(rel).name.startswith(DESIGN_DOC_PREFIX)):
        return plan_stem(rel)
    return None


def provenance_work(plan_rel: str) -> str:
    """The existing de-dated work slug used for AC metadata."""
    return DATE_PREFIX.sub("", plan_stem(plan_rel))


def provenance_path(work: str) -> str:
    """Repository-relative AC metadata for one work slug."""
    if work in ("", ".", "..") or any(c in work for c in "/\\\0\n\r"):
        raise ValueError(f"invalid provenance work id {work!r}")
    return f".process-work/{work}/ac-provenance.json"


def unproven_examples(plan_rel: str, work: str, text: str, examples: Iterable[str], *,
                      read: Callable[[str], str | None], rules: dict | None = None) -> list[str]:
    """Examples missing a live sealed criterion with a test reference.

    `read` reads regular repo-relative files from the same snapshot. Plan review
    omits `rules` to accept a planned test, while code and merge checks supply
    the evidence policy and verify the referenced test in that snapshot.
    """
    ids = list(examples)
    if not ids:
        return []
    if _example_plan_stem(plan_rel) != work or work in ("", ".", ".."):
        return ids
    block, _ = criteria_block(text, plan_rel)
    if block is None:
        return ids
    slug = provenance_work(plan_rel)
    if slug in ("", ".", ".."):
        return ids
    raw = read(provenance_path(slug))
    try:
        provenance = json.loads(raw) if raw is not None else None
    except (ValueError, RecursionError):
        return ids
    if (not isinstance(provenance, dict) or provenance.get("work") != slug
            or not isinstance(rows := provenance.get("rows"), dict)):
        return ids
    origin = provenance.get("plan")
    if _example_plan_stem(origin) != work:
        return ids
    if origin != plan_rel and "spec-plan" in (record_kind(plan_rel), record_kind(origin)):
        return ids
    proven = set()
    for line in text.splitlines()[block.start:block.end - 1]:
        match = AC_LINE.fullmatch(line)
        # A valid seal prevents a strike and a proof from sharing an ID.
        if not match or STRUCK_LINE.match(line) or not form_test_ref(match["body"], quoted=True):
            continue
        row = rows.get(f"AC-{ac_key(match)}")
        source = row.get("source") if isinstance(row, dict) else None
        if source not in ids or source in proven:
            continue
        file, name = claimed_tests(match["body"])[0]
        if rules is None or text_status(read(file), file, name, rules) is None:
            proven.add(source)
    return [example for example in ids if example not in proven]


def _example_notes(root: Path, head: str, rel: str, text: str, policy: dict) -> tuple[str, ...]:
    from critical_hold import parse_plan

    plan = parse_plan(rel, text)
    if plan.risk not in {"critical", "elevated"}:
        return ()
    if not plan.valid_examples:
        return (f"ex-unproven: {rel} needs 2–3 distinct, well-formed owner examples",)
    missing = unproven_examples(rel, plan.work, text, plan.example_ids,
                                read=lambda path: _regular_blob_at(root, head, path), rules=policy)
    return tuple(f"ex-unproven: {rel} {example} needs a live sealed AC with a test at head — "
                 "bind it using form.py ac meta and commit the provenance and test" for example in missing)


def seal_issue_findings(rel: str, plan: str, block: CriteriaBlock) -> list[str]:
    local, _ = _cited_elsewhere(readable(plan))
    missing = {ac_key(m) for m in _QUALIFIED.finditer(local)} - block.ids
    return [f"{rel}:{block.start}: form criteria: AC-{key} is missing from the seal — "
            "declare it with form.py ac add" for key in sorted(missing)]


class Unqualified(NamedTuple):
    """A bare `AC<n>` the feature registry resolves to an item of a story the work names
    (#423): `where` is "plan" or "spec", `line` its line in the text read, `stories` the
    named stories holding `AC<n>` (as an item or a retired id)."""
    key: str
    line: int
    where: str
    stories: tuple[str, ...]


def registry_items(stories: list) -> dict[str, set[str]]:
    """{story id: its item ids and retired ids} of the registry's parsed stories
    (`registry_config.Story`); a story without a string `id` is left out."""
    from registry_config import item_ids  # noqa: PLC0415

    out: dict[str, set[str]] = {}
    for story in stories:
        data = story.data
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            active, retired = item_ids(data)
            out.setdefault(data["id"], set()).update(active | retired)
    return out


def _registry_at(root: Path, rev: str | None) -> dict[str, set[str]] | None:
    """The feature registry's items at `rev` (E: what the evidence reads), or None — the
    module is off, or there is no registry there (`load_registry_at` says why; that is
    the registry gate's to report, here it only means: nothing to resolve against)."""
    import registry_config  # noqa: PLC0415

    if not rev or not registry_config.module_active(root):
        return None
    reg, _notes = registry_config.load_registry_at(root, rev)
    return None if reg is None else registry_items(reg.stories)


def _unqualified(text: str, where: str, declared: set[str],
                 items: dict[str, set[str]], named: list[str]) -> list[Unqualified]:
    out: list[Unqualified] = []
    for m in _LOOSE_ITEM.finditer(text):
        key = m.group("id")
        if key in declared:
            continue
        holders = tuple(s for s in named if f"AC{key}" in items[s])
        if holders:
            out.append(Unqualified(key, text.count("\n", 0, m.start()) + 1, where, holders))
    return out


def _criteria(plan: str, spec: str, items: dict[str, set[str]] | None = None, *,
              block_ids: frozenset[str] | None = None
              ) -> tuple[frozenset[str], frozenset[str], frozenset[str], list[Unqualified]]:
    # the stories the work names, read before any blanking: a qualified ref names its story
    named_stories = sorted(s for s in items or {} if re.search(
        r"(?<![\w-])" + re.escape(s) + r"(?![\w-])", plan + "\n" + spec)) if items else []
    plan, spec, named, in_spec, foreign = _named_criteria(plan, spec)
    open_ = held_open(plan)
    # Table recognition only adds obligations at attest. A strike recorded
    # solely in a table cannot waive an obligation from the full-text scan.
    gone = (struck(spec, include_tables=False) | (struck(plan, include_tables=False) - in_spec)) - open_
    # #423: a bare `AC<n>` the registry resolves to an item of a named story is ambiguous —
    # refused with its line (fail closed), not demanded as a report line. A declaration line
    # (`AC_LINE`) is never resolved away, and an id the work declares itself binds every
    # mention to its own criterion (#287; plan review r2 B1, r3 M4)
    unqualified: list[Unqualified] = []
    if named_stories:
        declared = {row.key for text in (plan, spec) for row in criteria_rows(text) if row.key}
        unqualified = (_unqualified(plan, "plan", declared, items, named_stories)
                       + _unqualified(spec, "spec", declared, items, named_stories))
    ambiguous = {u.key for u in unqualified}
    required = named if block_ids is None else block_ids | in_spec
    return (frozenset(required - open_ - gone - ambiguous), frozenset(gone & named), frozenset(foreign),
            unqualified)


def _source_line(text: str, line: int) -> int:
    """The line of `text` that line `line` of `readable(text)` is: the reader drops fences
    and HTML comments, the refusal names the file's own line. Match visible text in order."""
    src = [(n, content if content.strip() else "") for n, content in visible_lines(text)]
    at = 0
    for n, shown in enumerate(readable(text).split("\n"), start=1):
        k = next((k for k in range(at, len(src)) if src[k][1] == shown), None)
        if n == line:
            return line if k is None else src[k][0]
        if k is not None:
            at = k + 1
    return line


def unqualified_items(plan: str, spec: str, items: dict[str, set[str]] | None) -> list[Unqualified]:
    """The bare `AC<n>` mentions of plan and spec that `items` (`registry_items`) resolves
    to an item of a story the work names — each to be qualified as `<story>#AC<n>`."""
    return _criteria(plan, spec, items)[3]


def held_open(plan: str) -> set[str]:
    """Criteria a `DoD-deviation: open AC-<id>` line keeps open on purpose — the
    train's grammar (`train.DOD_DEVIATION`, `_HOLDS`); they have no test to name."""
    from train import _HOLDS, DOD_DEVIATION  # late: the train is large
    out: set[str] = set()
    for m in DOD_DEVIATION.finditer(plan):
        held = _HOLDS.match(m.group(1))
        if held:
            out |= {ac_key(a) for a in AC_ID.finditer(held.group(0))}
    return out


# --- T9 (#486, owner A): a post-pass report carries the passed report's AC lines ---------

_CARRIES = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*carries[*_]*\s*:\s*`?(?P<path>[^\s`]+)`?\s*$", re.IGNORECASE)
_FULL_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ARTIFACT = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*artifact[*_]*\s*:\s*(.*)$", re.IGNORECASE)
# files whose change moves what a test runs, beside the declared tests (fnmatch on the
# repository path, `*` spans folders): runners' configs of any language, CI, and any path
# with a test-tree segment — helpers, data and fixtures (code review round 1, refute 1)
RUNNER_FILES = ("pyproject.toml", "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml",
                "setup.cfg", "setup.py", "tox.ini", "noxfile.py",
                "sitecustomize.py", "usercustomize.py",
                "conftest.py", "Makefile", "makefile", "GNUmakefile", "justfile", "Justfile",
                "package.json", "jest.config.*", "vite.config.*", "vitest.config.*", "vitest.workspace.*", ".mocharc*",
                "karma.conf.*", "playwright.config.*", "cypress.config.*", "babel.config.*",
                ".babelrc*", "tsconfig*.json")
RUNNER_PATHS = ("docs/process/testing.json", "docs/process/testing.local.json", ".github/*", ".gitlab-ci.yml", ".circleci/*", "Jenkinsfile", "azure-pipelines.yml",
                ".pre-commit-config.yaml")
TEST_SEGMENTS = ("test", "tests", "testdata", "test_data", "testing", "fixtures", "__fixtures__",
                 "__mocks__", "mocks", "spec", "specs", "e2e")


def report_carries(data: bytes | None) -> list[str]:
    """Every `carries: <report path>` of a report's header block (one is the only valid count)."""
    if data is None:
        return []
    out = []
    for line in _unfenced(data.decode("utf-8", errors="replace")).splitlines():
        if not line.strip():
            break
        m = _CARRIES.match(line)
        if m:
            out.append(m.group("path").removeprefix("./"))
    return out


def report_artifact(data: bytes | None) -> list[str]:
    """Every `artifact:` value of a report's header block."""
    out = []
    for line in _unfenced((data or b"").decode("utf-8", errors="replace")).splitlines():
        if not line.strip():
            break
        m = _ARTIFACT.match(line)
        if m:
            out.append(m.group(1).strip())
    return out


def riding_report_path(rel: str) -> bool:
    """The lexical report scope for a snapshot or staged form check."""
    return rel.startswith(REVIEW_REPORTS + "/")


def _is_report_path(rel: str) -> bool:
    parts = rel.split("/")
    return (riding_report_path(rel) and "\\" not in rel and rel.endswith(".md")
            and not any(p in ("", ".", "..") for p in parts))


def _is_runner(path: str) -> bool:
    return (any(fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], g) for g in RUNNER_FILES)
            or any(fnmatch.fnmatchcase(path, g) for g in RUNNER_PATHS))


def moves_tests(path: str, policy: dict, test_dirs: set[str] = frozenset()) -> bool:
    """Whether a change of `path` may move what a test runs or what it checks (fail closed)."""
    name = path.rsplit("/", 1)[-1]
    parts = path.split("/")[:-1]
    return (_is_runner(path) or any(fnmatch.fnmatchcase(name, g) for g in policy.get("python_files", ()))
            or any(fnmatch.fnmatchcase(path, g) for g in policy.get("test_files", ()))
            or any(p.lower() in TEST_SEGMENTS for p in parts)
            or any(path.startswith(d + "/") for d in test_dirs if d))


def _first_parent(root: Path, base: str, head: str) -> list[str]:
    if not base or not head or base.startswith("-") or head.startswith("-"):
        return []
    r = _git(root, "rev-list", "--first-parent", f"{base}..{head}")
    return r.stdout.split() if r.returncode == 0 else []


def _commit_blobs(root: Path, c: str) -> dict[str, str] | None:
    """{path: new blob} of what commit `c` adds or changes against its first parent (a merge
    too) — `-z`, so no path is quoted or split (None: git cannot tell)."""
    if c.startswith("-"):
        return None
    parent = _git(root, "rev-parse", "-q", "--verify", f"{c}^1").stdout.strip()
    r = _git(root, "diff", "--raw", "-z", "--no-renames", parent, c) if parent else \
        _git(root, "diff-tree", "--no-commit-id", "-r", "-z", "--root", "--no-renames", c)
    if r.returncode != 0:
        return None
    items = r.stdout.split("\0")
    out: dict[str, str] = {}
    for meta, path in zip(items[0::2], items[1::2]):
        fields = meta.lstrip(":").split()
        if len(fields) >= 4 and path:
            out[path] = fields[3]
    return out


def _pass_commits(root: Path, commits: list[str], keys: set, *, tier: int | None = None,
                  round_: int | None = None, rel: str | None = None, jrel: str = "",
                  any_review: bool = False, all_passes: bool = False) -> list[tuple[str, dict, dict[str, str]]]:
    """(commit, pass line fields, {path: blob} it touched) of each commit that adds a REVIEW
    `verdict=pass` line of the work (`keys`) — of that tier and round when given — and,
    with `rel`, touches `rel`. The journal's shards (the default home and `jrel`) are read
    whole at the commit and its parent, so a fence or comment opened earlier holds; a pass
    beside a REVIEW-EXCEPTION of its work and round is the owner's, no pass (Neon 5).
    `any_review`: every REVIEW line of the work counts — any verdict, an exception's too
    (what reviewed a report, for `spent_reports`; the filters choose a carry anchor only).
    `all_passes` yields each matching line instead of just the first match per commit."""
    homes = [h for h in (JOURNAL_DIR, jrel) if h]
    out = []
    for c in commits:
        touched = _commit_blobs(root, c)
        if touched is None or (rel is not None and rel not in touched):
            continue
        shards = [p for p in touched if p.endswith(".md") and any(p.startswith(h + "/") for h in homes)]
        for shard in shards:
            now = readable(_show(root, c, shard) or "")
            before = readable(_show(root, f"{c}^", shard) or "")
            had = [tuple(sorted(f.items())) for _ln, f in parse_review_lines(before)[0]]
            excepted = {(work_key(m.group("work")), m.group("round"))
                        for m in REVIEW_EXCEPTION_LINE.finditer(now)}
            for _ln, f in parse_review_lines(now)[0]:
                t = tuple(sorted(f.items()))
                if t in had:
                    had.remove(t)
                    continue
                if work_key(f.get("work", "")) in keys and (any_review or (
                        f.get("verdict") == "pass"
                        and (tier is None or f.get("tier") == str(tier))
                        and (round_ is None or f.get("round") == str(round_))
                        and (work_key(f["work"]), f.get("round")) not in excepted)):
                    out.append((c, f, touched))
                    if not all_passes:
                        break
            else:
                continue
            break
    return out


def spent_reports(root: Path, files, base: str | None, old: str | None, keys: set,
                  jrel: str = "", head: str | None = None) -> set[str]:
    """Riding reports an earlier review already read, unchanged: their bytes are a review
    report's blob in the tree of a commit that adds a REVIEW line of the work — any verdict,
    an owner's exception too, every commit of base..HEAD and base..head (merges included),
    at any path, however the report got there (pre-committed, renamed, restored, copied).
    The root cause of code review round 2: spent was derived from passes, not from reviews.
    Only new reports speak — an old report riding again supplies no claims (R1 attack 1)."""
    rides = [f for f in files if f.data is not None and riding_report_path(f.rel)]
    if not (base and rides) or base.startswith("-"):
        return set()
    commits: list[str] = []
    for tip in dict.fromkeys(t for t in (old, head) if t and not t.startswith("-")):
        r = _git(root, "rev-list", f"{base}..{tip}")
        commits += [c for c in r.stdout.split() if c not in commits] if r.returncode == 0 else []
    reviewed: set[str] = set()
    for c, _f, _touched in _pass_commits(root, commits, keys, jrel=jrel, any_review=True):
        r = _git(root, "ls-tree", "-r", "-z", c, "--", REVIEW_REPORTS + "/")
        for rec in r.stdout.split("\0") if r.returncode == 0 else []:
            meta, _sep, _path = rec.partition("\t")
            parts = meta.split()
            if len(parts) == 3 and parts[1] == "blob":
                reviewed.add(parts[2])
    return {f.rel for f in rides if f.blob in reviewed}


def carry_claims(root: Path, *, carrier: str, carried: str, keys: set, tier: int, round_: int | None,
                 base: str, head: str, plan_rel: str, policy: dict, artifact: list[str] | None = None,
                 plan_riding: str = "", jrel: str = "") -> tuple[dict, list[str]]:
    """(the carried AC lines, problems) — the passed report's claims, read from its blob at
    the one attest commit that added the work's pass of this tier and round and touched it
    (the anchor), never from the worktree. Refused whole (fresh claims) when `carried` is no
    review report, the carrier names no `artifact:` range equal to this one (R2-4), the
    anchor's reviewed head is no ancestor of this head or forks elsewhere, anchor head..head
    changes what a test runs (`moves_tests`, the carried tests' folders included), or the
    plan or `spec.md` differs at all from the anchor commit's (R2-5: records and in-place
    answers included, riding ones too). Struck criteria are never carried."""
    where = f"{carrier} carries {carried}"
    fresh = " — name every AC line in the new report"
    if not _is_report_path(carried):
        return {}, [f"{where}, but that names no review report (a `.md` under {REVIEW_REPORTS}/){fresh}"]
    rng = dict(tok.split("=", 1) for tok in (artifact or [""])[0].split() if "=" in tok)
    if len(artifact or []) != 1 or rng.get("base") != base or rng.get("head") != head:
        return {}, [f"{where}, but it has no `artifact:` line naming base={base} head={head} — the "
                    f"range it reviewed (R2-4){fresh}"]
    anchors = _pass_commits(root, _first_parent(root, base, head), keys, tier=tier, round_=round_,
                            rel=carried, jrel=jrel)
    if len(anchors) != 1:
        return {}, [f"{where}, but {'no' if not anchors else 'more than one'} attest commit on this "
                    f"branch adds a tier-{tier} round-{round_} pass of the work and that report{fresh}"]
    commit, line, _touched = anchors[0]
    was = line.get("head")
    if not was or line.get("base") != base or not _FULL_SHA.fullmatch(was) \
            or _git(root, "merge-base", "--is-ancestor", was, head).returncode:
        return {}, [f"{where}, but its pass ({commit[:12]}) reviewed another range than this branch "
                    f"from {base[:12]}{fresh}"]
    text = _show(root, commit, carried)
    if text is None:
        return {}, [f"{where}, but {carried} is not in its attest commit {commit[:12]}"]
    claims = {n: [b for b in bodies if not _STRUCK_CONFIRMED.match(b.strip())]
              for n, bodies in _claims([readable(text)]).items()}
    claims = {n: b for n, b in claims.items() if b}
    test_dirs = {f.rsplit("/", 1)[0] for bodies in claims.values() for b in bodies
                 for f, _t in claimed_tests(b) if "/" in f}
    changed = _changed(root, was, head)
    if changed is None:
        return {}, [f"{where}, but git cannot list {was[:12]}..{head[:12]}{fresh}"]
    spec = plan_rel.rsplit("/", 1)[0] + "/spec.md" if record_kind(plan_rel) == "spec-plan" else None
    # what attest itself writes (shards, reports, state) and the plan and spec — compared
    # whole below — are no test input: a `test` branch's shard or a `test_*.md` report
    # moves nothing (code review round 2, N3)
    kept = {plan_rel, spec}
    homes = [f"{BOOKKEEPING}{d}" for d in BOOKKEEPING_DIRS]
    shards = [h for h in (JOURNAL_DIR, jrel) if h]  # a journal home exempts its shards only

    def written_by_attest(p: str) -> bool:
        return any(p.startswith(h.rstrip("/") + "/") for h in homes) or (
            p.endswith(".md") and any(p.startswith(h.rstrip("/") + "/") for h in shards))
    moved = [p for p in changed if p not in kept and not written_by_attest(p) and moves_tests(p, policy, test_dirs)]
    if moved:
        return {}, [f"{where}, but the fix changes what a test runs ({', '.join(sorted(moved)[:3])}){fresh}"]
    # the plan against the anchor commit (what the pass read, its riding records included);
    # the spec, which never rides, against the reviewed head
    for rel, at in ((plan_rel, commit), (spec, was)):
        if rel is None:
            continue
        # between the reviewed head and the anchor only the anchor itself may touch the plan
        drift = rel == plan_rel and _show(root, was, rel) != _show(root, f"{commit}^", rel)
        if drift or _show(root, at, rel) != _show(root, head, rel) or (rel == plan_rel and plan_riding):
            return {}, [f"{where}, but {rel} changed since the pass (a criterion, an answer or a "
                        f"record may differ){fresh}"]
    return claims, []


def _claims(texts: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for t in texts:
        for m in AC_LINE.finditer(t):
            out.setdefault(ac_key(m), []).append(m.group("body"))
    return out


# --- does the named test exist and run? -------------------------------------------
# Lightweight check (v2.113.0): declared test file, named test present at head, and not
# directly marked skipped — a skip marker on the test itself or a skip call in its own
# body. A skip that reaches the test from elsewhere (a module `pytestmark`, `__test__ =
# False`, an autouse fixture, an enclosing `describe.skip`) is not detected: nothing at
# attest runs the test, and `red_evidence.py` proves a run only for a class test.

_PYTEST_OFF = {"skip", "skipif", "xfail"}
_PYTEST_CALLS = {"skip", "xfail", "importorskip"}
_UNITTEST_OFF = {"skip", "skipIf", "skipUnless", "expectedFailure"}


def _attr_tail(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        return _attr_tail(node.func)
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _is_skip_decorator(dec: ast.AST) -> bool:
    tail = _attr_tail(dec)
    return tail in _PYTEST_OFF or tail in _UNITTEST_OFF


def _body_skips(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            tail = _attr_tail(node.func)
            if tail in _PYTEST_CALLS or tail == "skipTest":
                return True
        elif isinstance(node, ast.Raise) and node.exc is not None:
            if _attr_tail(node.exc) == "SkipTest":
                return True
    return False


def _class_line(scope: list[ast.stmt], cls: ast.ClassDef) -> tuple[list[ast.ClassDef], bool]:
    """`cls` and its base classes from `scope` in method-resolution order (depth first,
    left to right, a class shared by two bases after the later one — Python's order
    for any hierarchy it accepts), and whether a base lies outside `scope`."""
    classes = {n.name: n for n in scope if isinstance(n, ast.ClassDef)}
    order: list[ast.ClassDef] = []
    opaque = False

    def walk(c: ast.ClassDef, path: frozenset[str]) -> None:
        nonlocal opaque
        order.append(c)
        for b in c.bases:
            base = classes.get(b.id) if isinstance(b, ast.Name) else None
            if base is None or base is c or base.name in path:
                opaque = opaque or _attr_tail(b) != "object"
                continue
            walk(base, path | {c.name})

    walk(cls, frozenset())
    line = [c for i, c in enumerate(order) if all(c is not later for later in order[i + 1:])]
    return line, opaque


def _builds_itself(c: ast.ClassDef) -> bool:
    """The class has a constructor of its own: `__init__`, or one `@dataclass` writes."""
    return (any(isinstance(n, ast.FunctionDef) and n.name == "__init__" for n in c.body)
            or any(_attr_tail(d) == "dataclass" for d in c.decorator_list))


def _method_on_line(line: list[ast.ClassDef], fn_name: str
                    ) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, list[ast.expr]]:
    """The method `fn_name` resolves to along the class line, and the decorators of the
    classes up to the one that defines it (a skip mark on a base reaches what it passes
    on). A name the class assigns (`test_x = None`) hides the base's method."""
    decorators: list[ast.expr] = []
    for c in line:
        decorators.extend(c.decorator_list)
        for n in reversed(c.body):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn_name:
                return n, decorators
            if (isinstance(n, ast.Assign) and any(isinstance(tg, ast.Name) and tg.id == fn_name
                                                  for tg in n.targets)) or (
                    isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                    and n.target.id == fn_name):
                return None, decorators
    return None, decorators


def _python_status(text: str, file: str, name: str, rules: dict) -> str | None:
    base = file.rsplit("/", 1)[-1]
    if not any(fnmatch.fnmatchcase(base, g) for g in rules["python_files"]):
        return (f"{file} is no test module pytest collects (python_files: "
                f"{', '.join(rules['python_files'])} — review_evidence in model-policy.json)")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return f"{file} does not parse at head"
    parts = name.split("::")
    scope: list[ast.stmt] = tree.body
    decorators: list[ast.expr] = []
    line: list[ast.ClassDef] = []
    for cls in parts[:-1]:
        if line:  # an enclosing class's skip mark reaches its nested classes
            decorators.extend(line[0].decorator_list)
        hit = next((n for n in reversed(scope) if isinstance(n, ast.ClassDef) and n.name == cls), None)
        if hit is None:
            return f"{file} has no class {cls} at head"
        line, opaque = _class_line(scope, hit)
        is_tc = any(_attr_tail(b) == "TestCase" for c in line for b in c.bases)
        if not is_tc and not any(cls.startswith(g) or fnmatch.fnmatchcase(cls, g) for g in rules["python_classes"]):
            return f"{file}::{cls} is no class pytest collects (python_classes)"
        # a base from elsewhere may be a unittest.TestCase by another name
        # (IsolatedAsyncioTestCase, Django's SimpleTestCase): only a line read whole is sure
        if not is_tc and not opaque and any(_builds_itself(c) for c in line):
            return f"{file}::{cls} is no class pytest collects (it has an __init__)"
        scope = hit.body
    fn_name = parts[-1]
    if not fn_name.startswith("test"):
        return f"{file}::{name} is no test function (a helper proves no criterion)"
    if line:
        target, passed = _method_on_line(line, fn_name)
        decorators.extend(passed)
    else:
        target = next((n for n in reversed(scope)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn_name), None)
    if target is None:
        return f"{file} has no test {name} at head"
    if any(_is_skip_decorator(d) for d in decorators + target.decorator_list):
        return f"{file}::{name} is marked to skip or to fail"
    if _body_skips(target):
        return f"{file}::{name} skips in its body"
    return None


_NOT_CODE = (".md", ".markdown", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".xml", ".html")
_COMMENT = re.compile(r"^[ \t]*(?://|#(?!\[)|/\*|\*)")
_DECLARES = re.compile(r"(?<!\w)(?:func|fn|def|void|fun|public|private|internal|async|override|static|@Test|#\[test\]|\[Fact\]|\[Theory\]|\[Test\]|TEST(?:_[FP])?)\b")
# an annotation is capitalised (`@Test`, `@org.junit.jupiter.api.Test`) — `@calc = …` is a Ruby variable
_ATTRIBUTE = re.compile(r"^[ \t]*(?:@(?:[a-z_]\w*\.)*[A-Z]|#\[|\[[A-Za-z_])")
_OTHER_SKIP = re.compile(
    r"(?<!\w)(?:(?:test|it|describe|context|suite|specify|scenario)\.(?:skip|todo|fixme)\b"
    r"|x(?:it|test|describe|context)\s*\("
    r"|#\[\s*ignore\b|@(?:Ignore|Disabled)\b|\bt\.Skip(?:f|Now)?\s*\(|\bXCTSkip(?:If|Unless)?\b)"
)
_TEMPLATE_LIT = re.compile(r"`([^`]*\$\{[^}]+\}[^`]*)`")
# a runner's test call — `test.describe`/`test.step` (Playwright) and hooks name no test
_TEST_CALL = (r"(?<!\w)(?:(?:it|test|specify|scenario)"
              r"(?:\.(?!(?:describe|step|before\w*|after\w*|use|extend)\b)\w+)*|x(?:it|test)|fit)")
# a template literal names a test only as the title of such a call (`it(`, `test.each(rows)(`)
_TITLE_CALL_END = re.compile(_TEST_CALL + r"(?:\s*\([^()]*\))?\s*\(\s*$")
_EACH_OPEN = re.compile(_TEST_CALL + r"\s*\(")
# a declared test function's name follows a modifier, a type, an attribute or a
# qualifier (`void TestFoo::addsTwo(`) — a call site follows an operator, a dot, an
# opening bracket or a keyword like `await`/`return` (`x = name(`, `.name(`, `f(name(`)
_CALL_BEFORE = re.compile(r"(?:[.=(,!?+\-/%|^~{;]|=>|->|<<|&&|(?<!\w)[*&]\s+|(?<!:):)\s*$")
_NOT_DECL = re.compile(r"(?<!\w)(?:await|return|yield|new|throw|if|else|case|do|go|defer|assert|try|in|of"
                       r"|and|or|not)\s*$")


def _declares_here(ln: str, start: int) -> bool:
    """The name starting at `start` is declared on this line, not called."""
    prefix = ln[:start]
    return not _CALL_BEFORE.search(prefix) and not _NOT_DECL.search(prefix)


_TPL_PLACEHOLDER = re.compile(r"\$\{[^}]+\}")
_EACH_PLACEHOLDER = re.compile(r"%%|%[sdifjop#]|\$\{[^}]+\}|\$[A-Za-z_][\w.]*")


def _template_matches(tpl: str, name: str, *, each: bool = False) -> bool:
    splitter = _EACH_PLACEHOLDER if each else _TPL_PLACEHOLDER
    parts = splitter.split(tpl)
    if not "".join(parts).strip():
        return False
    pat = "^" + ".+".join(re.escape(p) for p in parts) + "$"
    return bool(re.match(pat, name))


def _titles_a_test(lines: list[str], i: int, col: int) -> bool:
    """The template literal at line `i`, column `col` is the title of a test call — the
    call may close the line before it (`it(\n  // why\n  `adds ${a}`, …`), or a
    multi-line `.each([…])(` table may."""
    j, before = i, lines[i][:col]
    while not before.strip() and j > 0:
        j -= 1
        if lines[j].strip() and not _COMMENT.match(lines[j]):
            before = lines[j].rstrip()
    if _TITLE_CALL_END.search(before):
        return True
    if not re.search(r"[)\]]\s*\)\s*\(\s*$", before):
        return False
    return any(".each" in lines[k] and _EACH_OPEN.search(lines[k]) for k in range(j, max(-1, j - 40), -1))


def _other_status(text: str, file: str, name: str, rules: dict) -> str | None:
    """Lightweight non-Python check: declared test file, named test present in code
    (quoted title, template/.each literal, or declared test function), and not directly marked skipped."""
    if file.lower().endswith(_NOT_CODE) or not any(fnmatch.fnmatchcase(file, g) for g in rules["test_files"]):
        return (f"{file} is no test file this project declares (test_files: review_evidence in "
                f"model-policy.json)")
    lines = text.splitlines()
    code_idx = [i for i, ln in enumerate(lines) if ln.strip() and not _COMMENT.match(ln)]
    escaped = re.escape(name)
    fn_call = re.compile(rf"(?<!\w){escaped}\s*\(")
    title_pat = re.compile(_TEST_CALL + rf"""\s*(?:\(\s*|[ \t]+)['"`]{escaped}['"`]""")
    hits: list[int] = []
    for i in code_idx:
        ln = lines[i]
        if title_pat.search(ln):
            hits.append(i)
        elif ((m := fn_call.search(ln)) and _declares_here(ln, m.start())
              and (_DECLARES.search(ln) or (i > 0 and _ATTRIBUTE.match(lines[i - 1])))):
            hits.append(i)
        elif "." in name and re.search(rf"(?<!\w)TEST(?:_[FP])?\s*\(\s*{re.escape(name.rsplit('.', 1)[0])}\s*,\s*{re.escape(name.rsplit('.', 1)[1])}\s*\)", ln):
            hits.append(i)
        elif any(_titles_a_test(lines, i, m.start()) and _template_matches(m.group(1), name)
                 for m in _TEMPLATE_LIT.finditer(ln)):
            hits.append(i)
        elif ".each" in ln and any(_template_matches(m.group(2), name, each=True)
                                   for m in re.finditer(r"""(['"`])((?:\\.|(?!\1).)+)\1""", ln)):
            hits.append(i)
    if not hits:
        return f"{file} declares no test {name!r} at head"
    for i in hits:
        window = lines[max(0, i - 2):min(len(lines), i + 2)]
        if not any(_OTHER_SKIP.search(ln) for ln in window if not _COMMENT.match(ln)):
            return None
    return f"{file}: {name!r} is marked or made to skip at head"


# a named test anywhere in a line — what is left is the line's own words (`unproven`)
# (`path::test`, `` `path::test` ``, `` path::`a title` `` — #423)
_ITEM_ANY = re.compile(r"[\w./-]*::`[^`]*`|`[^`]*::[^`]*`|[\w./-]*::[\w:\[\].-]+")
# a title in backticks of its own (`` path::`Titel (dark)` ``) runs to its closing backtick:
# its parentheses are the title's, not a trailing remark
_ITEM = re.compile(r"^`?(?P<file>[\w./-]+\.\w+)?::(?:`(?P<quoted>[^`]+)`|(?P<name>[^`]+?)`?)"
                   r"(?:[ \t]+\(.*\))?$")
# a separator starts a new reference only where one follows (`<path.ext>::` or `::`): a
# test title may hold commas and semicolons of its own (downstream #2607)
_SPLIT = re.compile(r"[ \t]*[,;][ \t]*(?=`?(?:[\w./-]+\.\w+)?::)|[ \t]+(?:und|and)[ \t]+(?=`?[\w./-]*::)")


_PYTEST_PARAM = re.compile(r"\[.*\]$")


def attest_name(file: str, name: str) -> str:
    """The test name attest reads for a runner's case: a pytest parameter suffix
    (`test_x[a[b]]`) names the function `test_x`, so it is dropped whole; any other
    runner's name stands. One owner for the name `red_evidence` compares against the
    resolved test."""
    return _PYTEST_PARAM.sub("", name) if file.endswith(".py") else name


def claimed_tests(body: str) -> list[tuple[str, str]]:
    """(file, test) pairs an AC line names: `a.py::test_x`, `a.py::Cls::test_x`,
    `a.spec.ts::shows the banner`, ``a.spec.ts::`Titel (dark)` ``; an item `::test_y`
    takes the file before it.
    A parametrized id (`test_x[case]`) names its function (`attest_name`)."""
    out: list[tuple[str, str]] = []
    last = ""
    # a parametrized id may hold commas (`test_x[1, 2]`): split outside brackets only
    masked = re.sub(r"\[[^\]]*\]", lambda m: m.group(0).replace(",", "\0").replace(";", "\1"), body.strip())
    for item in (i.replace("\0", ",").replace("\1", ";") for i in _SPLIT.split(masked)):
        m = _ITEM.match(item.strip())
        if not m:
            continue
        file = m.group("file") or last
        if not file:
            continue
        last = file
        name = attest_name(file, (m.group("quoted") or m.group("name")).strip())
        out.append((file, name))
    return out




def text_status(text: str | None, file: str, name: str, rules: dict) -> str | None:
    """None: the named test stands in `text` where the runner collects it and is not
    switched off; else why not. `None` text is a file that does not exist there."""
    if text is None:
        return f"{file} does not exist at head"
    if file.endswith(".py"):
        return _python_status(text, file, name, rules)
    return _other_status(text, file, name, rules)


def test_status(root: Path, head: str, file: str, name: str, rules: dict) -> str | None:
    """None: the named test stands at head where the runner collects it and is not
    switched off; else why not. Which files are tests is the project's declaration
    (`review_evidence`: `python_files`, `python_classes`, `test_files`) — never a
    guess from names (#225 refute: Xcode's `FooTests/…Tests.swift` read as no test).
    Python as pytest collects it; any other language by the declaring line and its
    body (a named residual: a runner's own rules beyond these are not modelled)."""
    return text_status(_show(root, head, file), file, name, rules)


def full_duty(ev: Evidence) -> bool:
    return ev.plan_review or ev.tier >= 3 or ev.gate_code is not False


def _merge_certificate(root: Path, head: str, tree: str | None) -> bool:
    import certificate
    import testing_config

    config = testing_config.config_at(root, head) if tree else None
    if not config or not config["merge_suite"] or config["merge_scope"] or any(
            lane.get("host") for lane in config["lanes"].values()):
        return False
    if certificate.env_problem(config["certificate_env"]):
        return False
    suite = config["merge_suite"]
    proof = certificate.merge_evidence(root, suite, None)
    if proof != suite:
        return False
    # The certificate store omits all .process-work paths. Its recorded head
    # lets attest also compare the stricter evidence tree, which keeps plans.
    stored_tree = evidence_tree_at(root, head, suite_tree=True)
    if stored_tree is None:
        return False
    record = certificate.find(root, ("merge",), {"merge": proof}, tree=stored_tree)
    logged_head = record.get("head") if record and record.get("evidence") == proof else None
    return (isinstance(logged_head, str) and bool(_FULL_SHA.fullmatch(logged_head))
            and (logged_head == head or evidence_tree_at(root, logged_head) == tree))


def _records_name_work(rel: str, text: str, ids: set) -> bool:
    return bool(ids & {work_key(i) for i in _named_work(rel, text)})


def _review_observation(text: str) -> bool:
    lines = text.split("\n")
    start = next((i + 1 for i, line in enumerate(lines) if not line.strip()), len(lines))
    for i, line in enumerate(lines[start:], start):
        line = re.sub(r"^\s*[-*+]\s+", "", line.strip()).strip()
        if claim := AC_LINE.fullmatch(line):
            body = claim.group("body")
            if claimed_tests(body) or _STRUCK_CONFIRMED.match(body):
                return True
            continue
        if REFUTE_LINE.fullmatch(line):
            return True
        if not line or line.startswith("#") or (i + 1 < len(lines) and
                re.fullmatch(r"[=-]+", lines[i + 1].strip())):
            continue
        if re.match(r"^(?:<|TODO\b|TBD\b|PLACEHOLDER\b|HUMAN TODO\b|\.\.\.|…)", line, re.I):
            continue
        if re.fullmatch(r"(?:no findings|looks good|all good|review complete)[.!]?", line, re.I):
            continue
        if len(re.findall(r"\b[^\W\d_]+\b", line)) >= 3:
            return True
    return False


def _light_binding(root: Path, rel: str, raw: bytes, text: str, plan_rel: str, plan_text: str,
                   base: str, head: str) -> tuple[bool, str]:
    """Qualify visible light evidence, or give a conflict that bars legacy fallback."""
    from check_review import plan_report_keys, report_artifact as artifact_fields, report_header, report_matches_work

    original = raw.decode("utf-8", errors="replace")
    # Inspect comment-wrapped header lines for conflicts. Only the readable
    # header below may supply evidence.
    original = re.sub(r"^([ \t]*)<!--[ \t]*([^\n]*?)-->([ \t]*)$", r"\1\2\3", original, flags=re.M)
    old = report_header(original, strict=True)
    loose = report_header(original)
    old_artifacts = report_artifact(original.encode())
    if not ("verdict" in old or {"pass", "block"} & set(loose.get("review", []))
            or "plan" in old.get("phase", []) or ("work" in old and old_artifacts)):
        return False, ""
    header = report_header(text, strict=True)
    artifacts = report_artifact(text.encode())
    if (any(old.get(k) != header.get(k) for k in ("work", "verdict", "review", "phase"))
            or old_artifacts != artifacts):
        return False, "the report's binding fields must be visible"
    work = header.get("work", [])
    review = header.get("review", [])
    verdict = header.get("verdict", [v for v in review if v in ("pass", "block")])
    if (len(work) > 1 or work == [""] or ("verdict" in header and verdict != ["pass"])
            or len(review) > 1 or any(v.lower() in ("", "block") for v in review)
            or header.get("phase", []) not in ([], ["code"])):
        return False, "expected one visible work and pass verdict for a code review"
    artifact = artifact_fields(text, strict=True)
    if artifacts and not (_FULL_SHA.fullmatch(base) and _FULL_SHA.fullmatch(head)
                          and (artifact.get("base"), artifact.get("head")) == (base, head)):
        return False, "expected one visible artifact header with the exact base and head"
    if not work:
        return False, ""
    slugs, issues = plan_report_keys(plan_rel, plan_text)
    if not report_matches_work(rel, text, (*slugs, plan_stem(plan_rel)), issues):
        return False, "the report names a different work"
    if not artifacts or verdict != ["pass"] or report_carries(raw):
        return False, ""
    if issue_key(work[0]) is not None:
        plans = _records_at(root, head, PLAN_KINDS + ("plan-archive",), JOURNAL_DIR, ignore_design=True)
        key = {work_key(work[0])}
        if plans is None or [path for path, body in plans if _records_name_work(path, body, key)] != [plan_rel]:
            return False, ""
    return _review_observation(text), ""


def _light_report(root: Path, files: list, texts: list[str], plan_rel: str, plan_text: str,
                  base: str, head: str) -> tuple[bool, str]:
    for f, text in zip(files, texts):
        bound, problem = _light_binding(root, f.rel, f.data, text, plan_rel, plan_text, base, head)
        if problem:
            return False, f"{f.rel}: {problem}"
        if len(files) == 1:
            return bound, ""
    return False, ""


DELTA_MAX_LINES = 50


def _literal_suite(command: str) -> tuple[str, list[str]] | None:
    """Resolve a simple suite or a single literal `cd dir && command`."""
    if any(char in command for char in "\0\n\r$`*?[]{}~\\"):
        return None
    shell = shlex.shlex(command, posix=True, punctuation_chars=True)
    shell.whitespace_split = True
    try:
        words = list(shell)
    except ValueError:
        return None
    cwd = "."
    if words and words[0] == "cd":
        if len(words) < 4 or words[2] != "&&" or not words[1] or words[1].startswith("-"):
            return None
        cwd, words = words[1], words[3:]
    if not words or any(any(char in word for char in "();<>|&") for word in [cwd, *words]):
        return None
    if words[0] in {"eval", "exec", "command"}:
        return None
    return cwd, words


def _python_runner_modules(args: list[str]) -> list[Path] | None:
    """Python's interpreter options end at the script, module or inline command."""
    options = iter(args)
    for arg in options:
        if arg in {"-", "--"} or not arg.startswith("-"):
            break
        if arg == "--check-hash-based-pycs":
            next(options, None)
            continue
        option = re.fullmatch(r"-[bBdEiIOPqRsSuvx]*([cmWX])(.*)", arg)
        if not option:
            continue
        flag, value = option.groups()
        if flag == "c":
            return None
        value = value or next(options, "")
        if flag == "m":
            names = value.split(".")
            if not all(name.isidentifier() for name in names):
                return None
            prefixes = [Path(*names[:end]) for end in range(1, len(names) + 1)]
            return [prefixes[-1] / "__main__.py", *(p / "__init__.py" for p in prefixes),
                    *(p.with_suffix(".py") for p in prefixes)]
    return []


def _runner_arguments(root: Path, head: str) -> set[str] | None:
    from testing_config import config_at

    config = config_at(root, head)
    if config is None:
        return None
    commands = [(".", config[key]) for key in ("preflight", "preboard", "merge_scope")]
    commands.append((".", config.get("ui_fixture", {}).get("generator")))
    for stack in config["stacks"]:
        commands.extend((stack["cwd"], stack[key]) for key in ("runner", "full"))
        # Selectors and preflights run from the project root even for a nested stack.
        commands.extend((".", stack.get(key)) for key in ("select", "preflight"))
    for suite in (config["merge_suite"], config.get("frontend_lane", {}).get("suite")):
        if suite:
            parsed = _literal_suite(suite)
            if parsed is None:
                return None
            commands.append(parsed)
    norm_root = Path(os.path.normpath(root))
    paths = set()
    inline_flags = dict.fromkeys(("sh", "bash", "dash", "ash", "ksh", "zsh", "fish"),
                                 r"-[a-zA-Z]*c[a-zA-Z]*|--command(?:=.*)?")
    inline_flags.update(dict.fromkeys(("node", "nodejs"), r"-[ep].*|--(?:eval|print)(?:=.*)?"))
    inline_flags.update(ruby=r"-[a-zA-Z]*e.*|--eval(?:=.*)?", perl=r"-[a-zA-Z]*[eE].*|--eval(?:=.*)?")
    for cwd, words in commands:
        if not words:
            continue
        # Inline commands do not expose their paths as argv words. Look through
        # launcher prefixes such as `uv run` before interpreting Python flags.
        modules = []
        for i, word in enumerate(words):
            executable = Path(word).name
            flags = inline_flags.get(executable)
            if flags and any(re.fullmatch(flags, arg) for arg in words[i + 1:]):
                return None
            if re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", executable):
                resolved = _python_runner_modules(words[i + 1:])
                if resolved is None:
                    return None
                modules.extend(resolved)
        arguments = [*words, *(value for word in words if (value := word.partition("=")[2]))]
        directory = norm_root / cwd
        candidates = [directory, *(directory / word for word in arguments)]
        candidates.extend(parent / module for parent in (directory, directory / "src") for module in modules)
        for candidate in candidates:
            path = Path(os.path.normpath(candidate))
            if path.is_relative_to(norm_root):
                paths.add(path.relative_to(norm_root).as_posix())
    return paths


def _text_blob(root: Path, oid: str) -> bool:
    # Git's default binary check samples the first 8 KiB. Read that sample
    # directly so a diff attribute forcing text does not hide a binary blob.
    with subprocess.Popen(["git", "-C", str(root), "cat-file", "blob", oid],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=git_environment()) as git:
        prefix = git.stdout.read(8000)
        git.stdout.close()
        if len(prefix) < 8000 and git.wait() != 0:
            return False
    return b"\0" not in prefix


def _delta_paths_problem(root: Path, base: str, head: str, *, attestation: str | None = None) -> str:
    if not all(_FULL_SHA.fullmatch(sha) for sha in (base, head, attestation or base)):
        return "the fix range needs full commit ids"
    diff = ("diff", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")
    ranges = [(base, head, (), True)]
    if attestation:
        # The prior pass's report and journal are already part of its evidence.
        # Count later bookkeeping edits, and always measure plans and product files from P.
        # A runner or gitlink in the prior bookkeeping is still forbidden.
        homes = tuple(BOOKKEEPING + directory + "/" for directory in BOOKKEEPING_DIRS)
        ranges = [(base, head, tuple(f":(exclude,top){path}" for path in homes), True),
                  (attestation, head, homes, True), (base, attestation, homes, False)]
    entries, pairs = [], []
    for start, end, paths, count_lines in ranges:
        args = (start, end, "--", *paths)
        modes = _git(root, *diff, "--raw", "--no-abbrev", *args)
        if modes.returncode:
            return "git cannot read the fix diff"
        changed = modes.stdout.split("\0")[:-1]
        if len(changed) % 2:
            return "git cannot read the fix diff's modes"
        pairs.extend((meta, path, count_lines) for meta, path in zip(changed[::2], changed[1::2]))
        if count_lines:
            stats = _git(root, *diff, "--numstat", *args)
            if stats.returncode:
                return "git cannot read the fix diff"
            entries.extend(stats.stdout.split("\0")[:-1])
    total = 0
    for entry in entries:
        fields = entry.split("\t", 2)
        if len(fields) != 3 or not all(n.isascii() and n.isdigit() for n in fields[:2]):
            return "the fix diff includes a binary or unreadable file"
        total += int(fields[0]) + int(fields[1])
    if total > DELTA_MAX_LINES:
        return f"the fix from the passed head changes {total} lines (limit {DELTA_MAX_LINES})"
    runners = _runner_arguments(root, head)
    if runners is None:
        return "cannot read the configured test runners"
    blobs = set()
    for meta, path, count_lines in pairs:
        fields = meta.removeprefix(":").split()
        if len(fields) != 5 or not path or "\ufffd" in path:
            return "git cannot read a fix diff path"
        if "160000" in fields[:2]:
            return f"the fix changes the gitlink {path}"
        if is_gate_path(path) or _is_runner(path) or path in runners:
            return f"the fix changes gate, runner or test configuration at {path}"
        if not count_lines:
            continue
        for mode, oid in zip(fields[:2], fields[2:4]):
            if mode.startswith("100"):
                if not _FULL_SHA.fullmatch(oid):
                    return "git cannot read a fix diff blob"
                blobs.add(oid)
    if not all(_text_blob(root, oid) for oid in blobs):
        return "the fix diff includes a binary or unreadable file"
    return ""


def _delta_journal(root: Path, at: str, keys: set, jrel: str) -> tuple[list[dict], list[str]] | None:
    journal = _records_at(root, at, ("journal",), jrel)
    if journal is None:
        return None
    records, texts = [], []
    for _, text in journal:
        parsed, errors = parse_review_lines(text)
        if not _cap_journal_readable(text, parsed, errors):
            return None
        records.extend(r for _, r in parsed if work_key(r["work"]) in keys)
        texts.append(readable(text))
    return records, texts


def _delta_owner_exception(texts: list[str], keys: set, round_: int) -> bool:
    return any(work_key(match.group("work")) in keys and int(match.group("round")) == round_
               for text in texts for match in REVIEW_EXCEPTION_LINE.finditer(text))


def _delta_pass_origins(root: Path, fork: str, at: str, keys: set, jrel: str, round_: int,
                        pending: set) -> dict[tuple, tuple[str, bool]] | None:
    """Map the candidate identities to their first journal occurrence, in history order."""
    homes = _homes(("journal",), jrel)
    history = _git(root, "--literal-pathspecs", "rev-list", "--first-parent", "--reverse", "--full-history",
                   f"{fork}..{at}", "--", *homes)
    if history.returncode:
        return None
    origins = {}
    for commit in history.stdout.split():
        snapshot = _delta_journal(root, commit, keys, jrel)
        if snapshot is None:
            return None
        introduced = pending & {_record_identity(line) for line in snapshot[0]}
        if introduced:
            origin = (commit, _delta_owner_exception(snapshot[1], keys, round_))
            origins.update(dict.fromkeys(introduced, origin))
            pending -= introduced
            if not pending:
                return origins
    return None


def delta_review_problem(root: Path, fork: str, base: str, head: str, at: str, work: str,
                         jrel: str = JOURNAL_DIR) -> str:
    """Check P..H against a real latest pass before approving a sliced Tier 2 round."""
    if not all(_FULL_SHA.fullmatch(sha) for sha in (fork, base, head, at)):
        return "the fix range needs full commit ids"
    if base in (head, fork) or any(_git(root, "merge-base", "--is-ancestor", a, b).returncode
                                   for a, b in ((fork, base), (base, head), (head, at))):
        return "the passed head is outside the reviewed branch range"
    state, rel, text, _ = _plan(root, {work_key(work)}, head, work=work, ignore_design=True)
    if state != "ok" or plan_tier(text) != 2:
        return "the reviewed head needs one Tier 2 plan for this work"
    anchor_state, anchor_rel, anchor_text, _ = _plan(root, {work_key(work)}, base, work=work, ignore_design=True)
    if anchor_state != "ok" or anchor_rel != rel or plan_tier(anchor_text) != 2:
        return "the passed head needs the same Tier 2 plan"
    changed = _changed(root, fork, head)
    if changed is None or any(is_gate_path(path) for path in changed):
        return "the full range changes gate code or cannot be read"

    keys = {work_key(i) for i in _named_work(rel, text) | _named_work(anchor_rel, anchor_text)}
    for sha in (base, head):
        plans = _records_at(root, sha, PLAN_KINDS + ("plan-archive",), jrel, ignore_design=True)
        if plans is None or any(keys & {work_key(i) for i in _named_work(other, body)}
                                for other, body in plans if other != rel):
            return "the plan's work aliases are ambiguous"
    before = _delta_journal(root, head, keys, jrel)
    current = before if at == head else _delta_journal(root, at, keys, jrel)
    if current is None or before is None:
        return "cannot read the committed verdicts for the fix"
    records, texts = current
    records_at_tip = {_record_identity(r) for r in records}
    records = [*records, *before[0]]
    if not records:
        return "no committed pass anchors the fix"
    rank = max(map(_verdict_rank, records))
    if rank[1]:
        return "the latest verdict is a block"
    latest = {_record_identity(r): r for r in records if _verdict_rank(r) == rank}
    recorded_at_head = {_record_identity(r) for r in before[0]}
    if _delta_owner_exception(texts + before[1], keys, rank[0]):
        return "the latest pass has an owner exception"
    origins = _delta_pass_origins(root, fork, at, keys, jrel, rank[0], set(latest))
    if not origins:
        return "no committed pass anchors the fix"

    def binds_passed_head(line: dict) -> bool:
        return (line.get("head") == base and line["tier"] == "2"
                and not independence_problems(2, "pass", line["independence"].split(",")))

    # Equal review rounds use their original commit order. At a single commit
    # all tied entries must agree, regardless of the ordering within shards.
    newest, excepted = next(reversed(origins.values()))
    if excepted:
        return "the latest pass has an owner exception"
    winning = {identity for identity, (commit, _) in origins.items() if commit == newest}
    if not (winning <= recorded_at_head & records_at_tip
            and all(binds_passed_head(latest[identity]) for identity in winning)):
        return "the latest pass does not bind this passed head"
    if any(latest[identity].get("base") != fork for identity in winning):
        return "the preceding pass does not cover the branch from its fork"
    # A second lens for the same range cannot move its bookkeeping baseline.
    attestation = next(commit for identity, (commit, excepted) in origins.items()
                       if not excepted and latest[identity].get("base") == fork
                       and binds_passed_head(latest[identity]))
    if any(_git(root, "merge-base", "--is-ancestor", a, b).returncode
           for a, b in ((base, attestation), (newest, head))):
        return "the latest pass does not bind this passed head"
    return _delta_paths_problem(root, base, head, attestation=attestation)


def _committed_delta_report(root: Path, commit: str, work: str, base: str, head: str) -> bool:
    """Require the visible report on the commit that records the delta verdict."""
    state, rel, text, _ = _plan(root, {work_key(work)}, head, work=work, ignore_design=True)
    if state != "ok":
        return False
    listed = _git(root, "ls-tree", "-r", "-z", commit, "--", REVIEW_REPORTS + "/")
    if listed.returncode:
        return False
    matching = []
    from check_review import report_artifact

    for path, (mode, _oid) in _entries(listed.stdout).items():
        if mode not in ("100644", "100755") or not _is_report_path(path):
            continue
        raw = _show(root, commit, path)
        if raw is None:
            return False
        view = readable(raw)
        artifact = report_artifact(view, strict=True)
        if (artifact.get("base"), artifact.get("head")) == (base, head):
            matching.append(_light_binding(root, path, raw.encode(), view, rel, text, base, head))
    return matching == [(True, "")]


def committed_delta_review(root: Path, fork: str, record: dict, tip: str,
                           *, jrel: str = JOURNAL_DIR) -> bool:
    """Verify an ordinary P..H pass against the proof committed with its attestation.

    The local merge certificate is checked at the writer. Integration still
    runs its existing tests. The committed range, report, FAMILY and anchor
    preserve the fork rule on every clone reading the journal.
    """
    base, head, work = record.get("base"), record.get("head"), record["work"]
    tokens = set(record["independence"].split(","))
    if (record["tier"] != "2" or record["verdict"] != "pass" or record.get("mode") == "delta"
            or not {"bundle", "non-implementing", "cross-model"} <= tokens or "single-family" in tokens
            or not base or not head or base in (head, fork)
            or not all(_FULL_SHA.fullmatch(sha) for sha in (fork, base, head, tip))):
        return False
    listed = _git(root, "rev-list", "--ancestry-path", f"{head}..{tip}")
    if listed.returncode:
        return False
    identity = _record_identity(record)
    for commit, line, _ in _pass_commits(root, listed.stdout.split(), {work_key(work)}, jrel=jrel,
                                         all_passes=True):
        if _record_identity(line) != identity:
            continue
        parent = _rev(root, f"{commit}^1")
        if parent is None or _git(root, "merge-base", "--is-ancestor", head, parent).returncode:
            continue
        journal = _delta_journal(root, commit, {work_key(work)}, jrel)
        if journal is None:
            return False
        tree = evidence_tree_at(root, head)
        expected = {"work": work, "round": line["round"], "tier": "2",
                    "base": base, "head": head, "tree": tree, "relation": "cross"}
        measured = any(
            fields and all(fields.get(k) == v for k, v in expected.items())
            and fields["reviewer"] and all(fields["author"].split(","))
            and fields["reviewer"] not in fields["author"].split(",")
            and "unknown" not in {*fields["author"].split(","), fields["reviewer"]}
            for text in journal[1] for match in FAMILY_LINE.finditer(text)
            if (fields := _family_fields(match.group("body"))))
        if (tree and measured and _committed_delta_report(root, commit, work, base, head)
                and not delta_review_problem(root, fork, base, head, parent, work, jrel)):
            return True
    return False


def gather(root: Path, *, work: str, ids: set[str], tier: int, verdict: str, independence: str,
           base: str | None, head: str | None, plan_review: bool, model: str,
           reports: list[Path], blocks: list[tuple[int, str]] | None = None,
           journal_dir: Path | None = None, snapshot: Snapshot | None = None,
           round_: int | None = None, delta_fork: str | None = None) -> Evidence:
    """`ids`: the work's ids (`attest.round_ids` of the plain work, no `-plan`); `blocks`:
    the work's blocking REVIEW lines the round counter counts (`attest.block_lines`) —
    None on a code pass is unknown, and refused where a row asks for it. `snapshot`: what
    this attestation fixes (`snapshot()`); the evidence is read at `E` — head plus today's
    shard and `--with` — and nowhere else, git objects only (I1, I12). Without one (a
    preview), at head, and no report is read. `reports` is kept for those callers; with a
    snapshot the reports are its files under the reports' home, chosen by path alone."""
    if not (_resolvable(root, head) and _resolvable(root, base)):
        return Evidence(work, tier, verdict, plan_review, model, head_ok=False)
    review_base = delta_fork or base
    policy, problem = review_policy(root, review_base)
    if problem:
        return Evidence(work, tier, verdict, plan_review, model, policy_problem=problem)
    keys = {work_key(i) for i in ids}
    plain = work.removesuffix("-plan") if plan_review else work
    state, rel, plan_text, appended = _plan(root, keys, head, snapshot, work=plain)
    # the plan's own lines, as the bundle's refute check reads them; records appended
    # after it count only when they ride this attestation (`--with` the plan)
    own = readable(plan_text) + ("\n" + readable(appended) if appended else "")
    plan_ids = _plan_work_ids(plan_stem(rel), _unfenced(plan_text), include_dedated=True) if rel else set()
    plan_read = readable(plan_text)
    spec_rel = rel.rsplit("/", 1)[0] + "/spec.md"
    spec = (_show(root, head, spec_rel) or "") if record_kind(rel) == "spec-plan" else ""
    # the criteria; on a code pass a bare item id is read against the registry at E (#423)
    items = None if plan_review or not rel else _registry_at(
        root, snapshot.E if snapshot is not None else head)
    marked, _ = criteria_block(plan_text, rel) if plan_form_path(rel) else (None, [])
    crit = _criteria(plan_read, readable(spec), items, block_ids=marked.ids if marked else None)
    # the review reports among the round's records, chosen lexically on the snapshot's paths
    # (a plan riding `--with` is no report; no resolve, the sweep of design §9), their text
    # the checked bytes — E's blobs — so the evidence and the commit read one snapshot (R4)
    if snapshot is not None:
        report_files = [f for f in snapshot.files
                        if riding_report_path(f.rel) and f.data is not None]
        reports = [root / f.rel for f in report_files]
        report_texts = [readable(f.data.decode("utf-8", errors="replace")) for f in report_files]
    else:
        report_files = []
        reports = [p for p in reports
                   if riding_report_path(_lexical_rel(root, p)[0] or "")]
        report_texts = ["" for _p in reports]
    issues = {int(i) for i in plan_ids | set(ids) if i.isascii() and i.isdigit()}
    session, reported = _planned_model(root, issues) if plan_review else (None, False)
    source = "report" if session is not None else (UNMEASURED_REPORT if reported else "none")
    if plan_review and not reported and (m := PLAN_SESSION.search(plan_read)):
        session, source = m.group("model"), "plan-line"
    changed = _changed(root, review_base, head)
    gate_code = None if changed is None else any(is_gate_path(p) for p in changed)
    # T9: only new reports speak; one carrying report takes the passed report's AC lines
    carry_problems: list[str] = []
    carried_claims: dict = {}
    if snapshot is not None and not plan_review:
        lens = {work_key(work)} | {work_key(i) for i in ids}
        spent = spent_reports(root, report_files, review_base, snapshot.old, lens, snapshot.jrel, head)
        riding = len(report_files)  # counted before the spent ones drop: a carrier rides alone
        if any(report_carries(f.data) for f in report_files if f.rel in spent):
            carry_problems.append("an earlier pass's carrying report rides again — a carry is one new "
                                  "report, written for this range")
        if spent:
            keep = [i for i, f in enumerate(report_files) if f.rel not in spent]
            for f in report_files:
                if f.rel in spent:
                    print(f"attest: note — {f.rel} is an earlier pass's report, unchanged: it supplies "
                          f"no claims (only new reports speak; carry its lines with `carries:`)",
                          file=sys.stderr)
            report_files = [report_files[i] for i in keep]
            report_texts = [report_texts[i] for i in keep]
            reports = [root / f.rel for f in report_files]
        carriers = [(f, c) for f in report_files if (c := report_carries(f.data))]
        if carry_problems:
            carriers = []
        if any(len(c) > 1 for _f, c in carriers):
            f, c = next((f, c) for f, c in carriers if len(c) > 1)
            carry_problems.append(f"{f.rel} has {len(c)} `carries:` lines — one names the passed report")
        elif carriers and (len(carriers) > 1 or riding > 1):
            carry_problems.append("a carrying report rides alone — one new review report with "
                                  "`carries:` per pass, no other review report beside it (R2-4)")
        elif carriers:
            f, target = carriers[0]
            carried_claims, carry_problems = carry_claims(
                root, carrier=f.rel, carried=target[0], keys=lens, tier=tier, round_=round_,
                base=base, head=head, plan_rel=rel, policy=policy, artifact=report_artifact(f.data),
                plan_riding=appended, jrel=snapshot.jrel)
    usability: list[str] = []
    ac_ambiguous: tuple[tuple[str, str], ...] = ()
    if not plan_review and verdict == "pass" and tier >= 2 and snapshot is not None and state in {"ok", "differs"}:
        own_acs = crit[0] | crit[1] | held_open(plan_read) | held_open(readable(spec))
        usability, other_plans = usability_problems(
            root, rel, head, snapshot, plan_text,
            [(f.rel, f.data.decode("utf-8", errors="replace")) for f in snapshot.files
             if riding_report_path(f.rel) and f.data is not None], own_acs=own_acs,
            spent=spent)
        ac_ambiguous = tuple((n, other) for other, declared in sorted(other_plans.items())
                             for n in sorted(own_acs & declared))
    claims = _claims(report_texts) if not plan_review else {}
    for n, bodies in carried_claims.items():
        claims.setdefault(n, bodies)  # the new report's own line wins
    status: dict = {}
    for bodies in claims.values():
        for body in bodies:
            for key in claimed_tests(body):
                if key not in status:
                    status[key] = test_status(root, head, *key, policy)
    tokens = set(independence.split(","))
    phase_ids = skip_ids(plan_ids, plan_review)
    # a code pass: the blocked code rounds the branch adds, and its journal records (ROOT-CAUSE,
    # skips) beside the plan's; a plan review asks no code round's records (facts None)
    rounds, journal, journal_keys = (None, "", frozenset()) if plan_review else _branch_records(
        root, head, blocks, journal_dir, plan_ids, phase_ids, snapshot)
    mine = [own, journal]
    # a journal skip lifts only the per-round duties; every other kind counts from the plan
    skips = _skips([own], phase_ids) | (_skips([journal], phase_ids) & JOURNAL_SKIPS)
    replanned = {int(m.group("round")) for m in REPLAN_LINE.finditer(own) if _binds(m.group("work"), plan_ids)}
    # T7: the measured families, at the base's policy; the panel from the snapshot's T0
    # records (committed shards, today's shard, the riding files) — never E alone
    ranks, fams = dict(policy["ranks"]), tuple(policy["families"])
    reviewer = family_of(model, ranks, fams)
    authors = [family_of(m, ranks, fams) if m else None for m in author_models(
        root, issues, _current_branch(root), plan_review, _commit_time(root, review_base))] \
        if verdict == "pass" and tier >= 2 else []
    lens_keys = {work_key(work)} | {work_key(f"{i}-plan" if plan_review else i) for i in ids}
    mentions = tuple(gate_code_mentions(plan_text))  # read once (Neon 11)
    tree = evidence_tree_at(root, head) if verdict == "pass" and tier >= 2 else None
    panel = verdict == "pass" and tier >= 2 and snapshot is not None and panel_lens(
        snapshot.records_T0, lens_keys, round_, tier, base, tree)
    light_report = proved = False
    light_problem = ""
    if not plan_review and tier == 2 and verdict == "pass" and gate_code is False and state == "ok":
        light_report, light_problem = _light_report(root, report_files, report_texts, rel, plan_text, base, head)
        proved = light_report and _merge_certificate(root, head, tree)
    examples = (_example_notes(root, head, rel, plan_text, policy)
                if not plan_review and verdict == "pass" and tier >= 2 and state == "ok" else ())
    # #538: read only where it could lift — armed, a Tier 2 code pass, a listed diff without gate code
    journal_skip = (journal_cross_model_skip(root, head, journal_dir, phase_ids, snapshot)
                    if policy["journal_cross_model_skip"] and tier == 2 and not plan_review
                    and verdict == "pass" and gate_code is False else "")
    return Evidence(
        work=work, tier=tier, verdict=verdict, plan_review=plan_review, model=model,
        cross_model_from=policy["cross_model_from_tier"], ranks=dict(policy["ranks"]),
        gate_code_cross_model=policy["gate_code_cross_model"], journal_cross_model=journal_skip,
        families=tuple(policy["families"]),
        gate_code=gate_code,
        cross_model="cross-model" in tokens, single_family="single-family" in tokens,
        skips=skips, refute=_refuted([own], plan_ids, keep=lambda text: _refute_counts(
            root, text, snapshot.E if snapshot is not None else head, head)),
        report_refute=_refuted(report_texts, plan_ids),
        root_cause=_root_caused(mine, plan_ids),
        owner_decision=any(genuine_owner_line(ln) for ln in _unfenced(own).splitlines()),
        fix_streak=None if plan_review else _fix_streak(root, review_base, head),
        blocked_rounds=None if rounds is None else len(rounds),
        # the follow-up blocks: every blocked round but the lowest
        replan_open=tuple(r for r in (rounds or [])[1:] if r not in replanned),
        class_test_open=_class_tests_open(root, head, rounds, mine, plan_ids, policy) if rounds else (),
        records=tuple(required_records.table(policy)),
        plan_state=state, plan_rel=rel, plan_gate_code=bool(mentions), plan_gate_mentions=mentions,
        plan_acs=crit[0], plan_struck=crit[1], plan_foreign=crit[2],
        seal_problems=tuple(seal_issue_findings(rel, plan_text, marked)) if marked else (),
        plan_unqualified=tuple(
            (u.key, rel if u.where == "plan" else spec_rel,
             _source_line(plan_text if u.where == "plan" else spec, u.line), u.stories) for u in crit[3]),
        plan_session=session, plan_session_source=source,
        has_reports=bool(reports), claims=claims, test_status=status,
        light_report=light_report, light_problem=light_problem, merge_certificate=proved,
        plan_text=plan_text, plan_ids=frozenset(plan_ids), skip_ids=frozenset(phase_ids),
        report_sources=tuple((f.rel, f.data.decode("utf-8", errors="replace")) for f in report_files),
        journal_keys=journal_keys, reviewer_family=reviewer, author_families=tuple(authors),
        relation=relation(reviewer, authors), panel=panel, tree=tree, carry_problems=tuple(carry_problems),
        usability=tuple(usability), ac_ambiguous=ac_ambiguous, example_notes=examples)


def usability_problems(root: Path, rel: str, head: str, snapshot, plan_text: str,
                       riding: list[tuple[str, str]], *,
                       own_acs: set[str], spent: set[str] | frozenset[str] = frozenset()
                       ) -> tuple[list[str], dict[str, set[str]]]:
    """v2.119 U (#498): the usability verdict a Tier 2+ code pass owes for its plan's judged
    screenshots — the pairs at the reviewed head, fresh against the fork point
    (`check_review.merge_base`, whatever `--base` says). The usual verdict reads reports
    at the snapshot's `T0`; live acceptance is bound to the reviewed commit and scans
    for vetoes in both its history and the snapshot's original commit history.
    Riding reports count in both (`ui_evidence.decisive`, also used by D8). A fork point git cannot
    name, or any read that fails, is a refusal — never "no judged pair"."""
    import ui_evidence  # noqa: PLC0415 — sibling; it imports check_review lazily
    from check_review import GitReadError, merge_base, plan_report_keys, report_header  # noqa: PLC0415

    try:
        dirs = [f"{ui_evidence.EVIDENCE_DIR}/{s}" for s in ui_evidence.plan_slugs(rel)]
        entries = ui_evidence.tree_entries(root, head)
        if not any(p.rpartition("/")[0] in dirs and ui_evidence.pair_key(p.rpartition("/")[2])
                   for _m, _s, p in entries):
            return [], {}  # no screenshot of the plan at the head: nothing can be judged
        fork = merge_base(root, head)
        if fork is None:
            return [f"the usability verdict for {rel}'s screenshots cannot be bound: no fork point with "
                    f"the integration ref — unknown is no pass"], {}
        fresh_against = {sha for _m, sha, _p in ui_evidence.tree_entries(root, fork, None)}
        void = ui_evidence._void_blobs(root, [fork, head])
        pairs = ui_evidence.judged_pairs(root, head, dirs, fresh_against, void, entries)
        if not pairs:
            return [], {}
        try:
            plans = ui_evidence.regular_plans(root, head, fork=fork, own_rel=rel)
        except ui_evidence.GitFailed:
            plans = {}  # no foreign line can confer a pass without a complete listing
        elsewhere = ui_evidence.foreign_pairs(root, head, dirs, fresh_against, void, entries,
                                              own_rel=rel, plans=plans)
        live = ui_evidence.live_acceptance(root, rel, head, base=fork)
        active = [(path, body) for path, body in riding if path not in spent]
        texts, problems = ui_evidence.decisive(root, rel, fork, snapshot.T0 or head,
                                               riding if live.counts else active, pairs=pairs,
                                               fresh_against=fresh_against, plan_text=plan_text,
                                               elsewhere=elsewhere, live=live, history_tip=head,
                                               checkout_tip=snapshot.old)
        if problems and rel in plans and ui_evidence.shared_plan_keys(rel, plans):
            problems.insert(0, ui_evidence.SHARED_REPORT_KEY)
        judged = [*pairs, *elsewhere]
        extra_claims = False
        slugs = set(plan_report_keys(rel, plan_text)[0]) if live.counts else set()
        for path, text in riding if live.counts else active:
            claims = _claims([readable(text)])
            if live.counts and (claims or ui_evidence.carries_block(text)
                                or any(ui_evidence._verdict_lines(text))):
                header = report_header(text)
                if set(header.get("work", [])) != slugs:
                    problems.append(f"`{path}` does not belong to the attested work "
                                    f"(every `work:` header must name {', '.join(sorted(slugs))})")
                if any(phase.lower() == "plan" for phase in header.get("phase", [])):
                    problems.append(f"`{path}` carries `phase: plan` in a code review")
            if not claims or path in spent:
                continue
            if live.counts:
                extra_claims |= bool(claims.keys() - own_acs)
            if text not in texts and ui_evidence.has_unbound_shots(text, judged):
                problems.append(f"`{path}` lends AC lines but names screens not judged at this head — "
                                "leave it out and write the AC lines in the new report")
        # All riding reports can supply AC claims, including those outside the
        # deciding UI round. A plan without judged screenshots can also share an AC.
        other_acs = {}
        named = set().union(*(ui_evidence.foreign_named(text, pairs, elsewhere)
                              for text in [*texts, *(text for _, text in active)])) if elsewhere else set()
        if named or extra_claims:
            candidates = {p: plans[p] for p in ui_evidence.plans_naming(plans, named)}
            candidates.update(ui_evidence.plans_in_range(root, fork, head))
            for other, raw in candidates.items():
                if other == rel:
                    continue
                spec = ""
                if record_kind(other) == "spec-plan":
                    path = other.rsplit("/", 1)[0] + "/spec.md"
                    entries_at_spec = ui_evidence.tree_entries(root, head, path, recursive=False)
                    if entries_at_spec:
                        if (len(entries_at_spec) != 1 or entries_at_spec[0][0] not in ui_evidence.REGULAR_MODES
                                or entries_at_spec[0][2] != path):
                            raise ui_evidence.GitFailed(f"{path} at {head} is not a regular file")
                        spec = _show(root, head, path)
                        if spec is None:
                            raise ui_evidence.GitFailed(f"{path} at {head}")
                plan, spec = readable(raw), readable(spec)
                ids, gone, _, _ = _criteria(plan, spec)
                other_acs[other] = set(ids | gone | held_open(plan) | held_open(spec))
    except (GitReadError, ui_evidence.GitFailed, OSError, ValueError) as exc:
        return [f"the usability verdict for {rel}'s screenshots cannot be read ({exc}) — unknown is no pass"], {}
    return [f"usability verdict ({rel}): {p} — the review report carries the `UX`/`SCREEN`/`DELTA`/"
            f"`Usability:` block the bundle asks for" for p in problems], other_acs


# --- the decision table ----------------------------------------------------------

def _skip(kind: str, ev: Evidence) -> str:
    return f"`skipped {kind} work={ev.work}: <reason>`"


def _plan_problem(ev: Evidence) -> str | None:
    plain = ev.work.removesuffix("-plan") if ev.plan_review else ev.work
    if ev.plan_state == "ok":
        return None
    if ev.plan_state == "unreadable":
        return HEAD_MSG
    if ev.plan_state == "missing":
        return (f"no plan of work {plain} at head — commit the plan, or attest a work "
                f"without one with --exception")
    if ev.plan_state == "ambiguous":
        return f"several plans of work {plain} at head ({ev.plan_rel}) — attest with --work <full stem>"
    return (f"{ev.plan_rel} holds more than records appended after its last line, compared with "
            f"the attested head — commit the plan first, then rebuild the bundle and attest at the "
            f"new head (record lines — REFUTE, ROOT-CAUSE, REPLAN, DECISION, skips — may ride the "
            f"attestation only appended at the plan's end)")


def _cross_model(ev: Evidence, what: str) -> list[str]:
    # beside a recorded cross-model lens of this tree, a same-family lens owes no skip (T7)
    if ev.cross_model or ev.panel or (ev.single_family and "cross-model" in ev.skips):
        return []
    if ev.single_family:
        msg = f"{what} declares single-family without a reason — commit {_skip('cross-model', ev)}"
        if record_kind(ev.plan_rel) == "plan" and _binds(ev.work, ev.skip_ids):
            cmd = shlex.join(("python", "scripts/process/form.py", "skip", "--plan", ev.plan_rel,
                              "--kind", "cross-model", "--work", ev.work, "--reason", "<why>"))
            msg += f" — fix: {cmd}; attest with --with {shlex.quote(ev.plan_rel)}"
        elif ev.plan_rel:
            ids = ", ".join(sorted(i for i in ev.skip_ids if "/" not in i))
            msg += f" — fix: append a reasoned cross-model skip to {ev.plan_rel} for one of {ids}"
        return [msg]
    return [f"{what} without 'cross-model' — run the second family, or declare 'single-family' "
            f"and commit {_skip('cross-model', ev)}"]


def _decide_plan_review(ev: Evidence) -> list[str]:
    out: list[str] = []
    mine = model_class(ev.model, ev.ranks, ev.families)
    if "plan-review" in ev.skips:
        pass
    elif mine is None:
        out.append(f"plan-review pass by an unknown model {ev.model!r} — name the concrete model id "
                   f"(`--model claude-opus-…`; classes: review_evidence in model-policy.json), or "
                   f"commit {_skip('plan-review', ev)}")
    elif mine[1] is not None and ev.ranks and mine[1] == min(ev.ranks.values()):
        # the lowest class reviews no plan, not even one of its own class (#228)
        out.append(f"plan-review pass by {ev.model}, the lowest class — a plan review runs on a "
                   f"larger model, or commit {_skip('plan-review', ev)}")
    elif mine[1] is not None and mine[1] == max(ev.ranks.values()):
        pass  # the top class: no plan session ranks above it (refute v2.75 r2)
    elif mine[1] is not None:  # another family is never smaller — nothing to compare
        theirs = model_class(ev.plan_session, ev.ranks, ev.families) if ev.plan_session else None
        if ev.plan_session is None and ev.plan_session_source == UNMEASURED_REPORT:
            out.append("the newest `planned` report of the work measured no model — the plan "
                       "session's class cannot be compared, and the plan's own `plan-session model:` "
                       f"line does not stand in for a report; commit {_skip('plan-review', ev)}")
        elif ev.plan_session is None:
            out.append("no `planned` report with a measured model and no `plan-session model: <id>` "
                       "line in the plan — the plan session's class cannot be compared; add the "
                       f"line, or commit {_skip('plan-review', ev)}")
        elif theirs is None:
            out.append(f"plan session model {ev.plan_session!r} ({ev.plan_session_source}) is unknown "
                       f"— name its concrete id, or commit {_skip('plan-review', ev)}")
        elif theirs[1] is not None and mine[1] < theirs[1]:
            out.append(f"plan-review pass by {ev.model}, a smaller class than the plan session's "
                       f"{ev.plan_session} ({ev.plan_session_source}) — review with a model of at "
                       f"least its class, or commit {_skip('plan-review', ev)}")
    if ev.plan_gate_code:
        named = ", ".join(f"{tok} line {n}" for n, tok in ev.plan_gate_mentions[:5]) \
            + (", …" if len(ev.plan_gate_mentions) > 5 else "")
        what = f"a plan naming gate code ({ev.plan_rel}: {named})" if named else "a plan naming gate code"
        out += _cross_model(ev, f"{what}, reviewed")
    return out


# what each owed kind asks for, by the record that satisfies it
_RECORD_ASK = {
    "refute": ("work {w} has no REFUTE line at head — a separate refuter's report, rated by the reviewer "
               "(`refute_rated.py`), counted into the plan by `refute_line.py` (`docs/process/refute.md`)"),
    "root-cause": ("work {w} has no ROOT-CAUSE line (its plan at head, or new in its journal) — "
                   "find the cause the fix commits share "
                   "(mandatory rule 6) and commit `ROOT-CAUSE work={w} round=<r>: <the cause>`"),
    "owner-decision": ("work {w} has no owner's word in its plan — the owner decides, recorded as "
                       "`DECISION <date> owner: <what and why>`"),
    "replan": ("work {w} blocked round(s) {replan} without a REPLAN line in its plan — before each "
               "follow-up block's fix, record mandatory rule 4's call there: `REPLAN work={w} "
               "round=<r>: increment|rebuild — <why>` (a rebuild takes a new plan review)"),
    "class-test": ("work {w} has no class test for blocked round(s) {class_test} — per round "
                   "`ROOT-CAUSE work={w} round=<r>: <cause> — sites: <sibling sites> — <path>::<test>` "
                   "(`red_evidence.py --cause … --sites …`) with a test that stands at head, or "
                   "`… — sites: none — <reason>` for a round without a code defect"),
}
# why a fact is unknown, by the fact
_UNKNOWN = {"gate_code": ("git could not list the reviewed diff — whether it touches gate code is unknown; "
                          "rebuild the bundle here"),
            "fix_streak": "git could not read the fix commits of base..head; rebuild the bundle here",
            "blocked_rounds": ("the fork point of the head cannot be read (no integration ref, or an "
                               "ambiguous fork) — the blocked code rounds this branch adds are unknown; "
                               "fetch the integration branch, or commit `skipped replan|class-test "
                               "work=<id>: <reason>` in the plan (a journal line is read against the "
                               "fork point, which is the unknown)")}


def _owed_records(ev: Evidence, *, kinds: set[str] | None = None) -> list[str]:
    """The records the table says this work owes and does not carry (#282). A fact git
    cannot tell (the diff, the fix streak, the fork point) is no exemption: every row it
    leaves undecided is refused as unknown — any fact, not a listed few (v2.77: a row on a
    new fact fell away in silence)."""
    facts = {"tier_from": ev.tier, "gate_code": ev.gate_code, "fix_streak": ev.fix_streak,
             "blocked_rounds": ev.blocked_rounds,
             "waived": False}  # a waived plan has no pass to attest; the gate asks its owner
    # only the plan's record counts: a REFUTE in the review report is the reviewer's own
    # attack, never the separate refute (structural rebuild T5, AC-10; refute.md)
    refuted = ev.refute
    # per round: present only when every blocked round has its record, and the rounds are known
    rounds_known = ev.blocked_rounds is not None
    present = {k for k, have in (("refute", refuted), ("root-cause", ev.root_cause),
                                 ("replan", rounds_known and not ev.replan_open),
                                 ("class-test", rounds_known and not ev.class_test_open),
                                 ("owner-decision", ev.owner_decision)) if have}
    rows = [r for r in ev.records if kinds is None or r["kind"] in kinds]
    owed, undecided = required_records.owed(rows, facts, present, set(ev.skips))
    out: list[str] = []
    for u in undecided:
        why = [_UNKNOWN.get(k, f"the fact {k} is unknown") for k, v in facts.items()
               if v is None and f"{k}=" in u] or [f"{u} — a fact it needs is unknown"]
        out += [w for w in why if w not in out]
    for o in owed:
        ask = _RECORD_ASK.get(o.kind, "work {w} has no `{kind}` record at head").format(
            w=ev.work, kind=o.kind, replan=", ".join(map(str, ev.replan_open)),
            class_test=", ".join(ev.class_test_open))
        skip = f", or commit {_skip(o.kind, ev)}" if o.skippable else ""
        why = f"; {ev.refute_provenance}" if o.kind == "refute" and ev.refute_provenance else ""
        out.append(f"{ask}{skip} (owed: {o.why}{why})")
    return out


def _evidence_fix(ev: Evidence, n: str, *, struck: bool = False) -> str:
    sources = ev.report_sources
    if not sources:
        return ""
    if len(sources) == 1:
        rel, raw = sources[0]
        if _is_report_path(rel) and marker_lines(raw.splitlines(), "report"):
            from form import can_set_evidence  # the writer owns its publishable form

            if can_set_evidence(rel, raw, n):
                proof = ("--struck",) if struck else ("--test", "<path>::<test>")
                cmd = shlex.join(("python", "scripts/process/form.py", "evidence", "set",
                                  "--report", rel, "--ac", n, *proof))
                return f" — fix: {cmd}"
    locations = []
    for rel, raw in sources:
        rows = [i for i, line in visible_lines(raw)
                if (m := AC_LINE.fullmatch(line)) and ac_key(m) == n]
        if rows:
            locations.extend(f"{rel}:{i}" for i in rows)
    body = "struck" if struck else "<path>::<test>"
    if locations:
        section = (" in the final Acceptance section of a marked report"
                   if any(marker_lines(raw.splitlines(), "report") for _, raw in sources) else "")
        return (f" — fix: edit {', '.join(locations)}: replace these AC rows with one"
                f" AC-{n}: {body}{section}")
    ends = ", ".join(f"{rel}:{max(1, len(raw.splitlines()))}" for rel, raw in sources)
    return f" — fix: write one line AC-{n}: {body} at the end of a riding report ({ends})"


def _optional_claim_problems(ev: Evidence, *, check_strikes: bool = True) -> list[str]:
    problems = []
    for n, bodies in ev.claims.items():
        if _unproven(bodies):
            problems.append(f"AC-{n} is unproven — no test goes red when it breaks"
                            + _evidence_fix(ev, n, struck=n in ev.plan_struck))
        for file, test in sorted({key for body in bodies for key in claimed_tests(body)}):
            why = ev.test_status.get((file, test), "not checked at head")
            if why:
                problems.append(f"AC-{n}: {why}" + _evidence_fix(ev, n, struck=n in ev.plan_struck))
        if check_strikes and n in ev.plan_struck and any(_NAMES_A_TEST.search(b) for b in bodies):
            problems.append(f"AC-{n} is struck, yet its report line names a test"
                            + _evidence_fix(ev, n, struck=True))
    return problems


def _unproven(bodies: list[str]) -> bool:
    return any(re.search(r"\bunproven\b", _ITEM_ANY.sub(" ", b), re.IGNORECASE) for b in bodies)


def journal_lift(ev: Evidence) -> bool:
    """#538: a single-family Tier 2 pass without gate code whose cross-model duty the
    branch's own journal line lifts (`journal_cross_model_skip`, read armed only)."""
    return bool(ev.tier == 2 and ev.gate_code is False and ev.journal_cross_model and ev.single_family
                and not ev.plan_review)


def _decide_code(ev: Evidence) -> list[str]:
    out: list[str] = list(ev.evidence_problems) + list(ev.carry_problems)
    if ev.tier >= ev.cross_model_from:
        out += [] if journal_lift(ev) else _cross_model(ev, f"a pass at tier {ev.tier}")
    elif ev.gate_code_cross_model and ev.gate_code is not False:
        # #268: the fact the REFUTE row reads; an unlisted diff is no exemption
        why = "touches gate code" if ev.gate_code else "cannot be listed (gate code unknown)"
        out += [f"{p} — the reviewed diff {why}, below cross_model_from_tier {ev.cross_model_from} "
                f"(review_evidence.gate_code_cross_model)"
                for p in _cross_model(ev, f"a pass at tier {ev.tier}")]
    out += _owed_records(ev)
    out += list(ev.usability)  # before the ac-trace return: that skip waives no verdict (v2.119)
    out += [f"AC-{n}: the report includes another plan's screens and `{other}` also declares AC-{n} — "
            "its AC lines cannot be told apart; write a new report from a `make_review_bundle.py --work <id>` bundle"
            for n, other in ev.ac_ambiguous]
    if not full_duty(ev):
        if ev.light_problem:
            out.append(ev.light_problem)
        claim_problems = _optional_claim_problems(ev)
        if ev.light_report and ev.merge_certificate:
            return out + claim_problems
        # A legacy report may still show the complete trace. Validate optional
        # claims outside that trace as well, even when it lacks a certificate.
        out += _optional_claim_problems(replace(
            ev, claims={n: b for n, b in ev.claims.items() if n not in ev.plan_acs}), check_strikes=False)
    elif "ac-trace" in ev.skips:
        return out
    if not ev.has_reports:
        out.append("a pass without its review report — `--with .process-work/reviews/<report>.md` "
                   "with one line `AC-<id>: <path>::<test>` per acceptance criterion")
        return out
    if ev.plan_state != "ok":
        return out
    for n in sorted(ev.plan_struck):
        bodies = ev.claims.get(n, [])
        if not any(_STRUCK_CONFIRMED.match(b.strip()) for b in bodies):
            out.append(f"AC-{n} is struck in {ev.plan_rel} or its spec — the report confirms the "
                       f"strike with a line `AC-{n}: struck`" + _evidence_fix(ev, n, struck=True))
        # struck and proven at once is one claim too many: a criterion misread as
        # struck must not ride on a test nobody checks (refute)
        if any(_NAMES_A_TEST.search(b) for b in bodies):
            out.append(f"AC-{n} is struck, yet its report line names a test — strike it "
                       f"(`AC-{n}: struck`) or prove it (unstrike it in the plan)"
                       + _evidence_fix(ev, n, struck=True))
    for n, where, line, stories in ev.plan_unqualified:
        qualified = " or ".join(f"`{s}#AC{n}`" for s in stories)
        out.append(f"{where}: qualify `AC{n}` as {qualified} (line {line}) — the feature registry "
                   f"holds AC{n} in {', '.join(stories)}, so a bare `AC{n}` is no criterion of the "
                   f"work; if it is the work's own, declare it (`- AC-{n}: …`)"
                   f" — fix: edit {where}:{line}: write "
                   + " or ".join(f"{story}#AC{n}" for story in stories)
                   + ", then commit the edit and rebuild the bundle")
    if not ev.plan_acs and not ev.plan_struck and not ev.plan_unqualified:
        alternative = (f"commit {_skip('ac-trace', ev)}" if full_duty(ev) else
                       "supply a bound light report with a matching merge certificate")
        out.append(f"{ev.plan_rel} names no acceptance criterion (`AC-<id>`) — nothing to trace a "
                   f"test to; name them in the plan, or {alternative}")
    for n in sorted(ev.plan_acs):
        bodies = ev.claims.get(n, [])
        cited = f"; if the plan only cites another issue's AC-{n}, write it `#<issue>/AC-{n}` (#287)"
        if not bodies:
            out.append(f"AC-{n} has no line in the report — name the test that goes red when it "
                       f"breaks (`AC-{n}: <path>::<test>`) or `AC-{n}: unproven`{cited}"
                       + _evidence_fix(ev, n))
        # a heading or a prose line of the criterion is no claim; one naming a test is
        if _unproven(bodies):
            out.append(f"AC-{n} is unproven — no test goes red when it breaks{cited}"
                       + _evidence_fix(ev, n))
            continue
        named = [key for b in bodies for key in claimed_tests(b)]
        if bodies and not named:
            out.append(f"AC-{n}: `{bodies[0]}` names no `<path>::<test>`{cited}"
                       + _evidence_fix(ev, n))
        for key in named:
            why = ev.test_status.get(key, "not checked at head")
            if why:
                out.append(f"AC-{n}: {why}" + _evidence_fix(ev, n))
    return out


def _family_problem(ev: Evidence) -> list[str]:
    """T7 (#478): a declared `cross-model` the measurement contradicts — a measured author
    of the reviewer's own family. Beside a recorded cross-model lens of this tree attest
    writes the pass as `single-family` instead (`family_rewrite`). Every Tier 2+ pass,
    whatever the floor or the gate-code trigger (R1-6)."""
    if not ev.cross_model or ev.relation != "same" or ev.panel:
        return []
    return [f"the pass declares 'cross-model', but a measured author of work {ev.work} is of the "
            f"reviewer's family ({ev.reviewer_family}) — attest the cross-model lens of this head "
            f"first (this lens is then written as single-family), or declare 'single-family' and "
            f"commit {_skip('cross-model', ev)}"]


def family_rewrite(ev: Evidence) -> bool:
    """Whether attest writes this declared `cross-model` pass as `single-family`: the
    measured author is of the reviewer's family and a cross-model lens stands beside it."""
    return ev.cross_model and ev.relation == "same" and ev.panel


def family_notes(ev: Evidence) -> list[str]:
    """What T7 says without refusing (owner 3a): an unmeasured author, a rewritten lens."""
    if ev.verdict != "pass" or ev.tier < 2 or not ev.cross_model:
        return []
    if family_rewrite(ev):
        return [f"the author of work {ev.work} is of the reviewer's family; a cross-model lens of "
                f"this tree is recorded — this lens is written as single-family"]
    if ev.relation == "unknown" and ev.reviewer_family is None:
        return [f"the reviewer's model {ev.model} is of no known family (model-policy.json) — "
                f"'cross-model' stands as declared"]
    if ev.relation == "unknown":
        return [f"the author's family of work {ev.work} is not measured (no report of the work with "
                f"a known model on this branch since the base) — 'cross-model' stands as declared"]
    return []


def decide(ev: Evidence) -> list[str]:
    """The refusals for a verdict (empty: the evidence is there). Pure: `ev` decides."""
    if ev.verdict != "pass" or ev.tier < 2:
        return []
    if not ev.head_ok:
        return [HEAD_MSG]
    if ev.policy_problem:
        return [ev.policy_problem]
    plan = _plan_problem(ev)
    rest = _decide_plan_review(ev) if ev.plan_review else _decide_code(ev)
    return ([plan] if plan else []) + list(ev.seal_problems) + _family_problem(ev) + rest


TEMPLATE_UPDATE = re.compile(r"^template-update:\s*true\s*$", re.MULTILINE)
PROVENANCE_DEADLINE_S = 60  # one total deadline, below the 300 s attest handoff budget (R2-9)


def _provenance_wanted(ev: Evidence) -> bool:
    """Only a template update's pass that owes a REFUTE and has none asks the
    diagnostic (Frage 2a, R1-9): an ordinary or already-satisfied attest runs no render."""
    if ev.plan_review or not ev.head_ok or ev.policy_problem or not ev.gate_code:
        return False
    if not TEMPLATE_UPDATE.search(_unfenced(ev.plan_text or "")):
        return False
    return any("REFUTE" in p for p in _owed_records(ev, kinds={"refute"}))


def release_identical(gate_paths: list[str], report: dict) -> bool:
    """Every gate path of the reviewed diff exactly as released, by a verification
    without errors; anything less (mixed, an error, no gate path) is not."""
    if not gate_paths or report.get("errors") or not report.get("update"):
        return False
    return set(gate_paths) <= set(report.get("identical") or ())


def release_provenance(root: Path, base: str | None, gate_paths: list[str], *,
                       head: str | None = None, runner=subprocess.run) -> str:
    """The owed REFUTE's added wording when the range's gate code is release-identical,
    else "" — the old text stands. `template_verify.py` runs once, under one total
    deadline (`PROVENANCE_DEADLINE_S`); missing PyYAML, a timeout, an error, a mixed
    result or anything unreadable keeps the old text (R1-9, R2-9)."""
    if not base or not gate_paths:
        return ""
    if head is not None and head != _rev(root, "HEAD^{commit}"):
        return ""  # template_verify reads HEAD and the worktree, not this head (Neon 10)
    script = Path(__file__).resolve().parent / "template_verify.py"
    try:
        done = runner([sys.executable, str(script), "--base", base, str(root)], capture_output=True,
                      text=True, timeout=PROVENANCE_DEADLINE_S, env=git_environment())
        report = json.loads(done.stdout) if done.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""
    if not isinstance(report, dict) or not release_identical(gate_paths, report):
        return ""
    return ("the gate code of this range is exactly as released (template_verify: identical) — the "
            "refute duty stays for template updates: refute what the release changes for this project "
            "(refute.md), or skip it with the reason")


def fix_round_record_problems(root: Path, *, work: str, ids: set[str], tier: int,
                              base: str | None, head: str | None,
                              blocks: list[tuple[int, str]] | None = None) -> list[str]:
    """(P1.7 D1) Early warning for `make_review_bundle.py --since` on Tier 2+ code
    fix rounds: delegates directly to `gather()` and `_owed_records()` restricted to
    fix-round duties (`replan`, `class-test`), so skips (`skipped replan|class-test`)
    and `sites: none` are honored by the one owner, and an unreadable fork point
    surfaces as an explicit warning rather than silent OK."""
    if tier < 2 or not head:
        return []
    if blocks is None:
        shards = record_texts(root, ("journal",), ref=head)
        if shards is not None:
            mine = {work_key(i) for i in ids}
            blocks = []
            for _rel, text in shards:
                lines = text.splitlines()
                blocks += [(int(f["round"]), lines[ln - 1])
                           for ln, f in parse_review_lines(text)[0]
                           if work_key(f["work"]) in mine and f["verdict"] == "block"]
    ev = gather(root, work=work, ids=ids, tier=tier, verdict="pass",
                independence="fresh", base=base, head=head, plan_review=False,
                model="", reports=[], blocks=blocks)
    if not ev.head_ok:
        return [HEAD_MSG]
    if ev.policy_problem:
        return [ev.policy_problem]
    return _owed_records(ev, kinds={"replan", "class-test"})


def evidence_problems(root: Path, *, work: str, ids: set[str], tier: int, verdict: str,
                      independence: str, base: str | None, head: str | None, plan_review: bool,
                      model: str, reports: list[Path], blocks: list[tuple[int, str]] | None = None,
                      journal_dir: Path | None = None, snapshot: Snapshot | None = None,
                      round_: int | None = None, family: dict | None = None,
                      exception: bool = False, delta_fork: str | None = None) -> list[str]:
    """attest.py's one entry: gather at E (objects only), then the refusal readers (I5) —
    a plan the worktree or index holds more of (`_plan_differs`), a journal line only in
    the worktree (`_foreign_shard_problems`) — then decide; only for a Tier 2+ pass."""
    if verdict != "pass" or tier < 2:
        return []
    ev = gather(root, work=work, ids=ids, tier=tier, verdict=verdict, independence=independence,
                base=base, head=head, plan_review=plan_review, model=model, reports=reports,
                blocks=blocks, journal_dir=journal_dir, snapshot=snapshot, round_=round_,
                delta_fork=delta_fork)
    if family is not None and ev.head_ok and not ev.policy_problem:
        # what attest writes on the FAMILY line, and whether it writes single-family (T7)
        family.update(reviewer=ev.reviewer_family, authors=ev.author_families,
                      relation=ev.relation, rewrite=family_rewrite(ev),
                      tree=ev.tree)
    # under an owner's exception attest writes the line as declared: no rewrite to name (Neon 7)
    for note in family_notes(ev) if ev.head_ok and not ev.policy_problem and not (
            exception and family_rewrite(ev)) else []:
        print(f"attest: note — {note}", file=sys.stderr)
    for note in ev.example_notes:
        print(f"attest: note — {note}", file=sys.stderr)
    if ev.head_ok and not ev.policy_problem and journal_lift(ev) and "cross-model" not in ev.skips:
        print(f"attest: note — the cross-model duty is lifted by the branch's journal line "
              f"`{ev.journal_cross_model}` (review_evidence.journal_cross_model_skip)", file=sys.stderr)
    if ev.plan_state == "ok" and ev.plan_rel and _plan_differs(root, ev.plan_rel, ev.plan_text):
        ev = replace(ev, plan_state="differs")
    if _provenance_wanted(ev):
        review_base = delta_fork or base
        changed = _changed(root, review_base, head) or []
        ev = replace(ev, refute_provenance=release_provenance(
            root, review_base, [p for p in changed if is_gate_path(p)], head=head))
    if ev.head_ok and not ev.policy_problem and not plan_review and ev.blocked_rounds is not None:
        ev = replace(ev, evidence_problems=tuple(_foreign_shard_problems(
            root, head, journal_dir, ev.plan_ids, ev.skip_ids, ev.journal_keys)))
    for n in sorted(ev.plan_foreign):
        # never dropped in silence (#287): the reader sees which id was left out and why
        print(f"attest: note — AC-{n} not required: {ev.plan_rel} cites it as another issue's "
              f"(`#<issue>/AC-{n}`)", file=sys.stderr)
    problems = decide(ev)
    if delta_fork:
        if not (snapshot and base and head and ev.light_report and ev.merge_certificate
                and ev.cross_model and not ev.single_family and ev.relation == "cross"
                and {"bundle", "non-implementing"} <= set(independence.split(","))):
            why = "the fix needs one bound report, a measured independent cross-family reviewer and the head's merge certificate"
        else:
            try:
                why = delta_review_problem(root, delta_fork, base, head, snapshot.old, work, snapshot.jrel)
            except (GitReadError, OSError, subprocess.TimeoutExpired, RecursionError):
                why = "cannot read the fix range or its committed pass"
        if why:
            problems.append(f"base {base} is not the fork point {delta_fork}: {why} — review the full range")
    return problems
