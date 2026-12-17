#!/usr/bin/env python3
"""plan-structure gate (core): the structure of an active Tier 2+ plan, checked
when the plan is written instead of by a plan-review round (#278).

Seven of twenty findings where a check never took effect (dev-process #277,
step 0 on a downstream history) were rules about a plan's structure that existed
only as prose: required sections, criteria nobody could test, tasks left open
at the merge. A plan reviewer re-found them by reading. This gate reads them:

  HARD (an active Tier 2+ plan this branch adds):
  - a criterion line `AC-<id>: <EARS statement>` with no or several `shall`
    (an EARS requirement has exactly one; `shall_words` adds others, e.g.
    German `soll`), or an id twice;
  - a criterion without its planned test, from the first push on (#327: a
    branch that owed it only at the merge passed branch push and review and
    failed at main): `AC-<id>: <path>::<test>` or `AC-<id>: struck —
    <reason>` — the report line's own grammar (attest knows no other proof),
    so plan and report cannot drift apart;
  - a section the project requires (`sections`) missing;
  - a story id the plan names that the registry does not hold (`story_id`
    and `registry`, both set; without them, the feature registry's own
    pattern and loader from `registry_config` — but only when
    `docs/process/feature-registry.local.json` stands at the integration ref,
    read there; a ref in the loose form its strict `id_pattern` refuses fails
    too);
  - at the merge push, an open `- [ ]` task without `struck: <reason>` or
    `moved: #<issue>`;
  - a `## Transitions` section (`check_review.TRANSITIONS_HEADING`: an ATX heading
    of level 2 or deeper; `# Transitions` is the plan's title level and not read;
    a setext heading ends a section but opens none)
    without a pipe table below it, before the next heading (ATX or setext) of
    the same or a higher level; no table there with a `Test` column (`Tests`,
    `Test(s)`) and two others — a table without one beside it, the writer
    and reader inventory, is no finding; a test table without a row; a row
    with an empty cell; a test cell that is neither `<path>::<test>` nor
    `struck — <reason>` (#293). Rows of one equivalence class may name the
    same test. No `Invariant:` line in the section outside its tables and
    indented code, or one
    that is neither `Invariant: <statement> — owner: <owner> — <test>` (the
    test as in a test cell) nor `Invariant: none — <reason>` (#312). Read as
    rendered: what an HTML comment hides is neither section nor table.
  - a plan whose headings, sections or tables could read two ways
    (`markdown_read.ambiguity_problem`, #443) — the plan's text names the line.
  NOTE: an `[assumption]` left in a DECISION line.
  PLAN FACTS (U8.3; NOTE in shadow, HARD with `plan_quality.plan_facts` armed): each
  `<path>:<line>[–<line>]` anchor in "Current state" (a path with an extension, a
  folder, or a capitalized bare name like `Makefile`) lies inside its file at the
  `Base:` commit, both range ends; each `[assumption]` names a spike task the plan
  declares (its id, on a task line saying "spike") or a `DECISION <date>` the plan
  records. `report.py planned` reads `open_decisions` the same way.

Bound are only plans the branch ADDS — absent at the integration ref, or below
Tier 2 there (a stub raised here) — so a plan merged before this gate is
history, not a new duty. An integration ref without a fork point here (a shallow
clone, the fork not fetched) leaves that unknown: HARD, naming the remedy (#302);
no integration ref at all, or on it, is a NOTE. A Spec Kit plan (`specs/<name>/plan.md`) is bound by
the same rule when it is Tier 2+; it answers for its Transitions
section only. Project data,
`docs/process/plan-structure.local.json`, is read at the integration ref like
every evidence rule (a branch cannot lift its own duty):
  {"sections": ["Anchor Delta"], "shall_words": ["shall"],
   "story_id": "[A-Z]+-US-\\\\d+", "registry": "docs/feature-registry/*/*.json",
   "plan_quality": {"fix_check": false, "ac_base": false, "plan_facts": false,
                    "attest_fixes": false}}
`plan_quality` arms the plan-quality checks (U8) one at a time; unset, each runs in
shadow and only reports. It is read apart from the rest: the gate above never reads
it (a legacy `checks` key stays ignored), and an unreadable or invalid block leaves
every check in shadow with a visible note. Its policy is read at the authoritative
integration target (the remote default branch first, `check_review.integration_refs`),
never at the controller's own HEAD; when none resolves, the local HEAD's block decides,
with a note. `plan_facts` is above; `fix_check` (`fix_check.py`) holds the review start and the bundle when a
fix drops an `AC-<id>` or task id unstruck, or a ROOT-CAUSE test is not green;
`ac_base` (`ac_base.py`) holds the bundle when a criterion's test does not fail
on the base with an assertion (or its `expect=<Exception>`) and pass on the
candidate (`[no-base: <reason>]` exempts it); in shadow it reads the declarations only.
Pytest only: armed, a named fix test of another runner holds ("named test not run:
runner unsupported").
`consumers.py` is evidence only. `attest_fixes` (v2.135 U1.7/U1.8, read the same way)
arms two attest fixes: `author_models` ignores review-phase report rows (#563), and a
journal line `skipped reviewer-unavailable work=<id>: head=<oid> — <reason>` lifts a
single-family pass's cross-model duty only beside a later cross-model pass of that work and
phase at the attested tier or higher on the same artifact (base and head) (#538); unarmed,
attest reads neither, and the line is no skip of the shared grammar (a plan carrying it
changes the plan, as on the base).

Fenced text is quotation and is not read; headings, sections and tables are read as
rendered (`markdown_read`: no code block, no HTML comment). Stdlib only.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from attest_evidence import (  # noqa: E402
    _NAMES_A_TEST, _STRUCK_MARK, CriterionRow, criteria_block, criteria_rows, seal_issue_findings,
    provenance_work, table_test_reference,
)
from check_review import (  # noqa: E402  (one owner for plan grammar and fences)
    DECISION_LINE,
    OPEN_TASK,
    PLACEHOLDER,
    SPEC_PLAN,
    SPECS_DIR,
    TRANSITIONS_HEADING,
    GitReadError,
    fenced_lines,
    forkless_refs,
    integration_push,
    integration_ref,
    is_shallow,
    plan_tier,
)
from markdown_read import _comments_blank, ambiguity_problem, blanked, heading, headings  # noqa: E402,F401
from process_git import git_environment  # noqa: E402  (one owner for how git is read)
import registry_config  # noqa: E402  (one owner of the feature registry's layout and ids)

PLANS_ACTIVE = ".process-work/plans"
DATA = "docs/process/plan-structure.local.json"
_SETTLED = re.compile(r"\b(?:struck:[ \t]*\S|moved:[ \t]*#\d+)", re.IGNORECASE)
_ASSUMPTION = re.compile(r"\[assumption\]", re.IGNORECASE)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=git_environment())


class _Unreadable(Exception):
    """git could not tell whether, or what, a file is at a ref."""


def _at_ref(root: Path, ref: str, rel: str) -> str | None:
    """The file at `ref`; None: not there. A failed read is no absence: it raises."""
    listed = _git(root, "ls-tree", "--name-only", ref, "--", rel)
    if listed.returncode != 0:
        raise _Unreadable(listed.stderr.strip() or f"git ls-tree exit {listed.returncode}")
    if not listed.stdout.strip():
        return None
    shown = _git(root, "show", f"{ref}:{rel}")
    if shown.returncode != 0:
        raise _Unreadable(shown.stderr.strip() or f"git show exit {shown.returncode}")
    return shown.stdout


def _quoted_blank(text: str) -> str:
    """The text with fenced lines blanked, not dropped: a finding's line number is the
    file's own (`_unfenced` compacts the text)."""
    kept = dict(fenced_lines(text)[0])
    return "\n".join(kept.get(i, "") for i in range(1, len(text.splitlines()) + 1))


def load_data(root: Path, ref: str) -> tuple[dict, str]:
    """(project data, problem) — read at the integration ref."""
    try:
        text = _at_ref(root, ref, DATA)
    except _Unreadable as exc:
        return {}, f"{DATA} at the integration ref cannot be read ({exc}) — the plan rules are unknown"
    if text is None:
        return {}, ""
    try:
        data = json.loads(text)
    except ValueError as exc:
        return {}, f"{DATA} is not valid JSON ({exc})"
    if not isinstance(data, dict):
        return {}, f"{DATA} must be a JSON object"
    for key in ("sections", "shall_words"):
        if key in data and not (isinstance(data[key], list) and all(isinstance(x, str) and x for x in data[key])):
            return {}, f"{DATA}: {key} must be a list of strings"
    for key in ("story_id", "registry"):
        if key in data and not (isinstance(data[key], str) and data[key]):
            return {}, f"{DATA}: {key} must be a string"
    if "story_id" in data:
        try:
            re.compile(data["story_id"])
        except re.error as exc:
            return {}, f"{DATA}: story_id is no regular expression ({exc})"
    return data, ""


# the plan-quality checks a project arms one at a time (`plan_quality` above); unset or
# false: shadow — they report, never block
CHECKS = ("fix_check", "ac_base", "plan_facts", "attest_fixes")
POLICY_KEY = "plan_quality"


def plan_quality_at(root: Path, ref: str) -> tuple[dict | None, str]:
    """(the `plan_quality` block at `ref`, problem): None when it cannot be read or is no
    object; else its well-formed flags (each of the three checks → true|false) — a
    malformed or unknown flag is left out and named in `problem`, its siblings stand.
    No file or no block: {}."""
    try:
        text = _at_ref(root, ref, DATA)
    except _Unreadable as exc:
        return None, f"{DATA} at {ref} cannot be read ({exc})"
    if text is None:
        return {}, ""
    try:
        data = json.loads(text)
    except ValueError as exc:
        return None, f"{DATA} at {ref} is not valid JSON ({exc})"
    block = data.get(POLICY_KEY, {}) if isinstance(data, dict) else None
    must = f"{DATA}: {POLICY_KEY} must be an object of {', '.join(CHECKS)} → true|false"
    if not isinstance(block, dict):
        return None, must
    bad = sorted(k for k, v in block.items() if k not in CHECKS or not isinstance(v, bool))
    return ({k: v for k, v in block.items() if k not in bad},
            f"{must} — {', '.join(bad)} malformed, in shadow" if bad else "")


def policy_target(root: Path) -> str | None:
    """The authoritative integration target the policy is read at: the first of
    `integration_refs` (remote default branches first) that resolves — never HEAD."""
    from check_review import integration_refs  # noqa: PLC0415
    for ref in integration_refs(root):
        if _git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").stdout.strip():
            return ref
    return None


def check_armed(root: Path, name: str) -> tuple[bool, str]:
    """(armed, note) of one plan-quality check, read at `policy_target`: a branch cannot
    arm or disarm its own check, and a stale local integration branch is not read when
    the remote one resolves. No target: the local HEAD's block decides, with a note. An
    unreadable block, or this check's own malformed flag: shadow, with a note (the legacy
    gate is unaffected)."""
    target = policy_target(root)
    block, problem = plan_quality_at(root, target or "HEAD")
    note = "" if target else "no integration target resolves — the U8 policy of this checkout's HEAD decides"
    if block is None or name not in block and problem:
        return False, "; ".join(x for x in (note, problem, f"{name} stays in shadow") if x)
    return block.get(name) is True, note  # a malformed sibling flag never disarms this one


def _ambiguity(rel: str, raw: str) -> list[str]:
    """A plan whose headings or tables read two ways (`markdown_read.ambiguity_problem`) —
    hard: the sections read here could be ones the rendered plan does not show (#443)."""
    problem = ambiguity_problem(raw)
    return [f"{rel}: {problem}"] if problem else []


def _is_proof(body: str) -> bool:
    return bool(_NAMES_A_TEST.search(body))


AC_FORMS = ("accepted AC forms: `AC-<id>: When <trigger>, <system> shall <response>` with "
            "`AC-<id>: <path>::<test>`; `AC-<id>: struck — <reason>`; `AC-<id>: moved to #<issue>`; "
            "cite another issue's criterion as `#<issue>/AC-<id>` without an own AC line; "
            "hold open with a separate `DoD-deviation: open AC-<id> — <reason>` line")


def criteria_findings(rel: str, text: str, shall_words: list[str], *, need_tests: bool) -> list[str]:
    """The criterion and planned-test findings of one plan (unfenced text)."""
    return _criteria_findings(rel, list(criteria_rows(text)), shall_words, need_tests=need_tests)


def _criteria_findings(rel: str, rows: list[CriterionRow], shall_words: list[str],
                       *, need_tests: bool) -> list[str]:
    out: list[str] = []
    shall = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in shall_words) + r")\b", re.IGNORECASE)
    struck = {row.key for row in rows if row.struck}
    criteria: dict[str, int] = {}
    proven: set[str] = set()
    layouts: dict[str, bool] = {}
    for row in rows:
        key, body, line = row.key, row.body.strip(), row.line
        if row.malformed:
            out.append(f"{rel}:{line}: AC-{key} is in an unrecognised table layout — {AC_FORMS}")
            continue
        if (row.requirement or row.struck) and layouts.setdefault(key, row.table) != row.table:
            out.append(f"{rel}:{line}: AC-{key} is named twice as a criterion — one id, one requirement")
            continue
        if row.struck or not key:
            continue
        if row.proof and (_is_proof(row.proof) or table_test_reference(row.proof)):
            proven.add(key)
        if key in struck and not _is_proof(body):
            continue
        if not row.table and _is_proof(body):
            proven.add(key)
            continue
        if not body:
            continue
        if key in criteria:
            out.append(f"{rel}:{line}: AC-{key} is named twice as a criterion — one id, one requirement")
            continue
        criteria[key] = line
        n = len(shall.findall(body))
        if n != 1:
            words = "/".join(shall_words)
            out.append(f"{rel}:{line}: AC-{key} has {n} × `{words}` — an EARS requirement states exactly "
                       f"one (`When <trigger>, <system> shall <response>`); split it or name the response"
                       + (f"; {AC_FORMS}" if n == 0 else ""))
    if need_tests:
        for key, line in sorted(criteria.items(), key=lambda kv: kv[1]):
            if key not in proven and key not in struck:
                out.append(f"{rel}:{line}: AC-{key} names no planned test — add `AC-{key}: <path>::<test>` "
                           f"(it may not exist yet) or `AC-{key}: struck — <reason>`")
    return out


_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
_INDENTED = re.compile(r"^(?: {4}| {0,3}\t)")  # indented code: no heading, no table
_DELIMITER_CELL = re.compile(r"^:?-+:?$")
_PIPE = re.compile(r"(?<!\\)\|")
_TEST_HEADER = re.compile(r"^tests?(?:\(s\))?$", re.IGNORECASE)
_UNFILLED = {"", "…", "..."}
# a row's test cell struck on purpose: the criterion strike's own mark and reason rule
_STRUCK_CELL = re.compile(r"^" + _STRUCK_MARK + r"[ \t]*" + PLACEHOLDER + r"\S*\w")
# the invariant beside the table (#312), read from the right: the test after the owner,
# `owner: <owner>` after the last separator before it, the rest the statement — which may
# hold a separator itself. Separators as for a strike, an owner in backticks or bare.
_SEP = r"(?:[ \t]*[—–][ \t]*|[ \t]+--[ \t]+)"
_INVARIANT = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?Invariant:[ \t]*(?P<body>.*?)[ \t]*$")
_INVARIANT_NONE = re.compile(r"^(?i:none)(?:" + _SEP + r"(?P<reason>.*))?$")
_INVARIANT_OWNED = re.compile(r"^(?P<statement>.*)" + _SEP + r"owner:[ \t]*(?P<owner>`[^`]*`|[^\s`—–]*)"
                              r"(?:" + _SEP + r"(?P<test>.*))?$")
_OWNER = re.compile(r"^[\w./:-]*\w[\w./:-]*$")  # `module.function`, `path/file.py:function`
_FILLED = re.compile(PLACEHOLDER + r"\S*\w")  # the strike's reason rule


def _cells(row: str) -> list[str]:
    """The cells of a pipe-table row: outer pipes dropped, an escaped `\\|` kept."""
    body = row.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [c.strip() for c in _PIPE.split(body)]


def _bare(cell: str) -> str:
    return cell.strip().strip("`*_").strip()


def _is_row(line: str) -> bool:
    """A line a pipe table may hold: an unescaped `|`, not indented code, no heading."""
    return bool(_PIPE.search(line)) and not _INDENTED.match(line) and heading(line) is None


def _is_delimiter(line: str) -> bool:
    return _is_row(line) and all(_DELIMITER_CELL.match(c) for c in _cells(line))


def _tables(lines: list[str]) -> list[list[tuple[int, str]]]:
    """The pipe tables of the text as GFM reads them, outer pipes optional: a header row,
    a delimiter row below it, then every row up to a line without an unescaped `|`."""
    out: list[list[tuple[int, str]]] = []
    k = 0
    while k + 1 < len(lines):
        if not (_is_row(lines[k]) and _is_delimiter(lines[k + 1])):
            k += 1
            continue
        table = [(k + 1, lines[k]), (k + 2, lines[k + 1])]
        k += 2
        while k < len(lines) and _is_row(lines[k]):
            table.append((k + 1, lines[k]))
            k += 1
        out.append(table)
    return out


def _atx(lines: list[str], j: int, continued: frozenset[int]) -> int | None:
    """The level of an ATX heading at line index `j` (`markdown_read.heading`); a line whose
    start a comment hid continues a paragraph and is none."""
    h = None if j in continued else heading(lines[j])
    return h[0] if h else None


def _heading_level(lines: list[str], j: int, table_rows: set[int],
                   continued: frozenset[int] = frozenset()) -> int | None:
    """The level of a heading at line index `j` of a line view (`markdown_read.blanked`):
    ATX (`## x`, up to three spaces in, `markdown_read.heading`) or a setext underline
    (`===` level 1, `---` level 2) below a paragraph line — below a blank, a heading, a
    list item or a table row `---` is a thematic break."""
    h = _atx(lines, j, continued)
    if h is not None:
        return h
    s = _SETEXT.match(lines[j]) if j not in continued else None
    if not s or j == 0:
        return None
    above = lines[j - 1]
    if (not above.strip() or _INDENTED.match(above) or _atx(lines, j - 1, continued) is not None
            or _LIST_ITEM.match(above) or _SETEXT.match(above) or j - 1 in table_rows):
        return None
    return 1 if s.group(1)[0] == "=" else 2


def _sections(lines: list[str], table_rows: set[int], continued: frozenset[int] = frozenset()
              ) -> list[tuple[int, str, list[tuple[int, str]]]]:
    """(line, heading, body lines) of every Transitions section: from its heading to the
    next heading of the same or a higher level, ATX or setext."""
    out: list[tuple[int, str, list[tuple[int, str]]]] = []
    for i, line in enumerate(lines):
        own = None if i in continued else TRANSITIONS_HEADING.match(line)
        if own is None:
            continue
        level = own[0]
        body: list[tuple[int, str]] = []
        for j in range(i + 1, len(lines)):
            found = _heading_level(lines, j, table_rows, continued)
            if found is not None and found <= level:
                if _atx(lines, j, continued) is None:
                    body.pop()  # the setext heading's own text line
                break
            body.append((j + 1, lines[j]))
        out.append((i + 1, line.strip(), body))
    return out


def _names_test(cell: str) -> bool:
    """A test cell's grammar, the invariant's test too: `<path>::<test>` or `struck — <reason>`."""
    return _is_proof(cell) or bool(_STRUCK_CELL.match(_bare(cell)))


def _invariant_line(rel: str, n: int, body: str) -> list[str]:
    """The findings on one `Invariant:` line, `body` the text after the colon."""
    where = f"{rel}:{n}: the `Invariant:` line"
    none = _INVARIANT_NONE.match(body)
    if none:
        if not _FILLED.match(none.group("reason") or ""):
            return [f"{where} leaves its reason a placeholder — `Invariant: none — <why the section has none>`"]
        return []
    owned = _INVARIANT_OWNED.match(body)
    owner = owned.group("owner").strip("`").strip() if owned else ""
    if not owned or (_FILLED.match(owner) and not _OWNER.match(owner)):
        return [f"{where} follows neither form — `Invariant: <statement> — owner: <owner> — "
                f"<path>::<test>` (the owner `module.function` or `path/file.py:function`) or "
                f"`Invariant: none — <reason>`"]
    out: list[str] = []
    for part, value in (("statement", owned.group("statement")), ("owner", owner)):
        if not _FILLED.match(value.strip()):
            out.append(f"{where} leaves its {part} a placeholder — name the invariant and the one "
                       f"function that keeps it")
    if not _names_test(owned.group("test") or ""):
        out.append(f"{where} names no test — end it with `<path>::<test>` (it may not exist yet) or "
                   f"`struck — <reason>`")
    return out


def invariant_findings(rel: str, line: int, heading: str, body: list[tuple[int, str]],
                       table_rows: set[int]) -> list[str]:
    """The findings on one Transitions section's invariant (#312): at least one `Invariant:`
    line in its body outside its tables and indented code, each read on its own. The plans
    that converged after six code rounds named their invariant; the table alone did not."""
    out: list[str] = []
    found = False
    for n, text in body:
        m = _INVARIANT.match(text)
        if m and n - 1 not in table_rows and not _INDENTED.match(text):
            found = True
            out += _invariant_line(rel, n, m.group("body"))
    if not found:
        out.append(f"{rel}:{line}: `{heading}` has no `Invariant:` line — name the invariant, its owner "
                   f"and its test, or `Invariant: none — <reason>`")
    return out


def transitions_findings(rel: str, text: str, *, need_tests: bool) -> list[str]:
    """The findings on a plan's Transitions sections (the plan's text, read line for line
    as rendered through `markdown_read.blanked` — a code block and an HTML comment hide a
    heading and a table alike; findings name the file's own line): a
    pipe table below each whose header and delimiter row name the same number of cells,
    with a `Test` column (`Tests`, `Test(s)`) and two others, at
    least one row, every cell of every row filled; once tests are due, each test cell
    `<path>::<test>` or `struck — <reason>`. The section's first table is its transitions
    table: without a `Test` column it is refused, whatever follows — a `Test` column in a
    later table lends it none. A later table without one (the writer and reader inventory) is
    free; a later table with one is read like the first, so a first table with a `Test`
    column answers for itself, not for a state table below it (v2.77 cross-model review,
    rounds 1 and 2)."""
    out: list[str] = []
    lines, continued = blanked(text)
    tables = _tables(lines)
    table_rows = {n - 1 for table in tables for n, _row in table}
    for line, title, body in _sections(lines, table_rows, continued):
        out += invariant_findings(rel, line, title, body, table_rows)
        span = {n for n, _line in body}
        mine = [t for t in tables if t[0][0] in span]
        if not mine:
            out.append(f"{rel}:{line}: `{title}` has no table below it — state × event → result with a "
                       f"`Test` column (docs/process/design-template.md, Transitions)")
            continue
        table = mine[0]
        header = [_bare(c) for c in _cells(table[0][1])]
        tests = [k for k, name in enumerate(header) if _TEST_HEADER.match(name)]
        if not tests:
            out.append(f"{rel}:{table[0][0]}: the transitions table has no `Test` column — one test per "
                       f"row; rows of one equivalence class may name the same test (the section's first "
                       f"table is its transitions table; an inventory table goes after it)")
            continue
        read = [(table, header, tests)]
        for later in mine[1:]:
            names = [_bare(c) for c in _cells(later[0][1])]
            cols = [k for k, name in enumerate(names) if _TEST_HEADER.match(name)]
            if cols:
                read.append((later, names, cols))
        for table, header, tests in read:
            hline = table[0][0]
            delimiter = _cells(table[1][1])
            if len(delimiter) != len(header):
                out.append(f"{rel}:{hline}: the transitions table has {len(header)} header cells and "
                           f"{len(delimiter)} delimiter cells — a GFM table's delimiter row names one "
                           f"cell per column")
                continue
            if len(header) < 3:
                out.append(f"{rel}:{hline}: the transitions table needs a `Test` column and at least two "
                           f"others (state × event → result)")
                continue
            if len(table) == 2:
                out.append(f"{rel}:{hline}: the transitions table has no row — one row per transition, "
                           f"forbidden ones included")
                continue
            for n, row in table[2:]:
                cells = _cells(row)
                if len(cells) != len(header):
                    out.append(f"{rel}:{n}: transitions row has {len(cells)} cells, the header {len(header)}")
                    continue
                empty = [header[k] or f"column {k + 1}" for k, c in enumerate(cells) if _bare(c) in _UNFILLED]
                if empty:
                    out.append(f"{rel}:{n}: transitions row leaves {', '.join(f'`{e}`' for e in empty)} "
                               f"empty — fill every cell")
                    continue
                cell = cells[tests[0]]
                if need_tests and not _names_test(cell):
                    out.append(f"{rel}:{n}: transitions row names no test — `<path>::<test>` (it may not "
                               f"exist yet) or `struck — <reason>`")
    return out


def _bound(root: Path, ref: str, rel: str) -> bool:
    """Is this plan the branch's to answer for? Added on the branch, or below Tier 2 at
    the integration ref (a stub raised to Tier 2 here is written here). An archived plan
    is judged where it lived before `/finish` moved it, too: an old plan archived here is
    history. A spec's plan that `publish_and_prune` copied there (`specs/<slug>/plan.md`,
    #343) is history only as that copy — the same text: new work under an old slug is new.
    Unreadable at the ref: bound (fail closed)."""
    homes = [rel]
    spec_home = None
    if rel.startswith(f"{PLANS_ACTIVE}/archive/"):
        name = rel.rsplit("/", 1)[1]
        homes.append(f"{PLANS_ACTIVE}/{name}")
        spec_home = f"{SPECS_DIR}/{name.removesuffix('.md')}/plan.md"
    try:
        before = next((t for t in (_at_ref(root, ref, h) for h in homes) if t is not None), None)
        if before is None and spec_home:
            spec = _at_ref(root, ref, spec_home)
            if spec is not None and spec == (root / rel).read_text(encoding="utf-8", errors="replace"):
                before = spec
    except (_Unreadable, OSError):
        return True
    return before is None or (plan_tier(_quoted_blank(before)) or 0) < 2


def bound_set(root: Path, ref: str, rels: list[str]) -> set[str]:
    """Batched equivalent of `{rel for rel in rels if _bound(root, ref, rel)}` using
    1× `git ls-tree -r -z` + 1× `git cat-file --batch` instead of ~4×N serial git calls.
    Falls back to `_bound` on any git read error (fail closed)."""
    if not rels:
        return set()
    try:
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "-z", ref, "--", PLANS_ACTIVE, SPECS_DIR],
            capture_output=True, env=git_environment(), timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {rel for rel in rels if _bound(root, ref, rel)}
    if listed.returncode != 0:
        return {rel for rel in rels if _bound(root, ref, rel)}
    ref_blobs: dict[str, str] = {}
    for rec in listed.stdout.split(b"\0"):
        if not rec or b"\t" not in rec:
            continue
        meta, path_b = rec.split(b"\t", 1)
        parts = meta.decode("ascii", errors="replace").split()
        if len(parts) >= 3 and parts[1] == "blob":
            ref_blobs[path_b.decode("utf-8", errors="surrogateescape")] = parts[2]
    needed_shas: set[str] = set()
    plan_homes: dict[str, tuple[list[str], str | None]] = {}
    for rel in rels:
        homes = [rel]
        spec_home = None
        if rel.startswith(f"{PLANS_ACTIVE}/archive/"):
            name = rel.rsplit("/", 1)[1]
            homes.append(f"{PLANS_ACTIVE}/{name}")
            spec_home = f"{SPECS_DIR}/{name.removesuffix('.md')}/plan.md"
        plan_homes[rel] = (homes, spec_home)
        for h in homes:
            if h in ref_blobs:
                needed_shas.add(ref_blobs[h])
                break
        else:
            if spec_home and spec_home in ref_blobs:
                needed_shas.add(ref_blobs[spec_home])
    from check_review import GitReadError, _blob_texts  # noqa: PLC0415
    try:
        texts = _blob_texts(root, sorted(needed_shas)) if needed_shas else {}
    except (GitReadError, OSError, subprocess.TimeoutExpired):
        return {rel for rel in rels if _bound(root, ref, rel)}
    out: set[str] = set()
    for rel in rels:
        homes, spec_home = plan_homes[rel]
        before: str | None = None
        unreadable = False
        for h in homes:
            sha = ref_blobs.get(h)
            if sha is not None:
                if sha not in texts:
                    unreadable = True
                else:
                    before = texts[sha]
                break
        if not unreadable and before is None and spec_home and spec_home in ref_blobs:
            sha = ref_blobs[spec_home]
            if sha not in texts:
                unreadable = True
            else:
                try:
                    if texts[sha] == (root / rel).read_text(encoding="utf-8", errors="replace"):
                        before = texts[sha]
                except OSError:
                    unreadable = True
        if unreadable or before is None or (plan_tier(_quoted_blank(before)) or 0) < 2:
            out.add(rel)
    return out


def _spec_plan_findings(root: Path, ref: str, plans: list[Path]) -> list[str]:
    """Spec Kit plans (`specs/<name>/plan.md`) answer for their Transitions section only,
    its test cells from the first push like a plan folder's (#327) — the plan folder's
    other rules stay with the plan folder. Bound by the plan folder's rule (`_bound`):
    Tier 2+ and absent at the integration ref or below Tier 2 there (unreadable there:
    bound)."""
    out: list[str] = []
    tiered: list[tuple[str, str]] = []
    for p in plans:
        rel = p.relative_to(root).as_posix()
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            out.append(f"{rel}: could not read: {exc}")
            continue
        if (plan_tier(_quoted_blank(raw)) or 0) >= 2:
            tiered.append((rel, raw))
    bound = bound_set(root, ref, [rel for rel, _ in tiered])
    for rel, raw in tiered:
        if rel not in bound:
            continue  # stood at the ref at Tier 2+: history, not a new duty
        out += _ambiguity(rel, raw)
        out += transitions_findings(rel, raw, need_tests=True)
    return out


def _registry_ids(root: Path, pattern: str, glob: str) -> set[str]:
    rx = re.compile(pattern)
    ids: set[str] = set()
    head = glob.split("*", 1)[0]  # the folder the pattern starts in: `a/b.json` walks `a`
    for dirpath, _dirs, files in os.walk(root / head.rsplit("/", 1)[0] if "/" in head else root):
        for name in files:
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")
            if fnmatch.fnmatch(rel, glob):
                try:
                    ids |= set(rx.findall(Path(dirpath, name).read_text(encoding="utf-8", errors="replace")))
                except OSError:
                    continue
    return ids


class _ProjectRegistry:
    """Story ids from the feature registry's own configuration (`registry_config`), for
    a project that names no `story_id`/`registry` here. Bound only when the project's
    `feature-registry.local.json` stands at the integration ref, and that configuration
    is read there too — a branch cannot set the pattern its own plan is checked against.
    The stories themselves are the working tree's, like `_registry_ids`."""

    def __init__(self, cfg: dict, ids: set[str]) -> None:
        self.cfg = cfg
        self.ids = ids
        self.loose = registry_config.story_ref_pattern(cfg)
        self.strict = registry_config.strict_id_pattern(cfg)

    @classmethod
    def at(cls, root: Path, ref: str) -> tuple[_ProjectRegistry | None, str]:
        """(the rule or None, a note when it cannot be read)."""
        if not registry_config.module_active(root):
            return None, ""

        def read(rel: str) -> str | None:
            return _at_ref(root, ref, rel)

        try:
            if read(registry_config.LOCAL) is None:
                return None, ""  # a template project: story ids stay unchecked, as before
            cfg = registry_config.config(root, read)
            stories = registry_config.load_stories(root, cfg) or []
            return cls(cfg, registry_config.story_ids(stories)), ""
        except _Unreadable as exc:
            return None, (f"{registry_config.LOCAL} at the integration ref cannot be read ({exc}) "
                          f"— story ids are not checked")
        except (registry_config.ConfigError, KeyError, TypeError, AttributeError, re.error) as exc:
            return None, (f"the feature-registry configuration at the integration ref is unusable "
                          f"({exc}) — story ids are not checked")

    def findings(self, rel: str, text: str) -> list[str]:
        out = []
        for sid in sorted({m.group(0) for m in self.loose.finditer(text)} - self.ids):
            if not self.strict.match(sid):
                out.append(f"{rel}: story {sid} does not match the registry's id pattern "
                           f"{self.cfg['id_pattern']}")
            else:
                out.append(f"{rel}: story {sid} is not in the registry ({self.cfg['root']})")
        return out


# --- plan facts (U8.3): anchors, assumptions, open decisions --------------------------
# An anchor is a backticked `<repo-relative path>:<line>[–<line>]` in the plan's "Current
# state" section, read against the commit the plan's `Base:` line names in backticks. The
# checker started as the maintainer tool `tools/map_anchors.py`; here both range ends are
# read against the committed blob.
_ANCHOR = re.compile(r"`(?P<path>[\w./-]*\w\.[A-Za-z0-9]+|[\w.-]*/[\w./-]*\w|[A-Z][\w.-]*):"
                     r"(?P<a>\d+)(?:[–-](?P<b>\d+))?`")
_BASE_LINE = re.compile(r"\bBase:[^\n`]*`(?P<sha>[0-9a-f]{7,40})`")
_CURRENT = re.compile(r"current state\b", re.IGNORECASE)
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_DECISION_DATE = re.compile(r"\bDECISION\b[*_]*[ \t]+(?P<date>\d{4}-\d{2}-\d{2})")
_ID_TOKEN = re.compile(r"(?<![\w-])(?P<id>[A-Z]{1,3}\d+(?:\.\d+)?)(?![\w.])")


class Facts(NamedTuple):
    verdict: str  # checked | unchecked | failed
    findings: list[str]
    signals: list[str]


def _current_state(raw: str) -> tuple[int, int] | None:
    """(first, last) line of the "Current state" section as rendered, or None."""
    marks = headings(raw)
    for i, h in enumerate(marks):
        if _CURRENT.match(h.text):
            end = next((n.lineno - 1 for n in marks[i + 1:] if n.level <= h.level), len(raw.splitlines()))
            return h.lineno, end
    return None


def _blob_lines(root: Path, commit: str, rel: str) -> int | None:
    shown = _git(root, "cat-file", "-p", f"{commit}:{rel}")
    if shown.returncode != 0:
        return None
    return len(shown.stdout.splitlines())


def anchor_facts(root: Path, rel: str, raw: str, *, admission: str | None = None,
                 prefixes: tuple[str, ...] = ("",)) -> Facts:
    """The anchors of one plan against its `Base:` commit. `admission`: the commit plan
    admission compares against — a `Base:` that names another is a finding. `prefixes`:
    folders a path is also tried under (the maintainer route's short paths)."""
    text = _quoted_blank(raw)
    base_m = _BASE_LINE.search(text)
    if not base_m:
        return Facts("unchecked", [], [f"{rel}: no `Base:` line with a commit in backticks — anchors unchecked"])
    sha = _git(root, "rev-parse", "--verify", "-q", f"{base_m['sha']}^{{commit}}").stdout.strip()
    line = text.count("\n", 0, base_m.start()) + 1
    if not sha:
        return Facts("failed", [f"{rel}:{line}: `Base:` names `{base_m['sha']}`, no commit in this clone"], [])
    findings: list[str] = []
    if admission:
        adm = _git(root, "rev-parse", "--verify", "-q", f"{admission}^{{commit}}").stdout.strip()
        if adm != sha:
            findings.append(f"{rel}:{line}: `Base:` names {sha[:12]}, plan admission compares against "
                            f"{(adm or admission)[:12]} — read the anchors again on that commit")
    span = _current_state(raw)
    if span is None:
        return Facts("failed" if findings else "unchecked", findings,
                     [f"{rel}: no \"Current state\" section — anchors unchecked"])
    lines = text.splitlines()
    for n in range(span[0], span[1] + 1):
        for m in _ANCHOR.finditer(lines[n - 1] if n - 1 < len(lines) else ""):
            size = next((k for k in (_blob_lines(root, sha, p + m["path"]) for p in prefixes)
                         if k is not None), None)
            a, b = int(m["a"]), int(m["b"] or m["a"])
            where = f"{rel}:{n}: `{m.group(0).strip('`')}`"
            if size is None:
                findings.append(f"{where} — {m['path']} does not exist at {sha[:12]}")
            elif not 1 <= a <= b <= size:
                findings.append(f"{where} — the range lies outside the {size} lines of {m['path']} "
                                f"at {sha[:12]}")
    return Facts("failed" if findings else "checked", findings, [])


def assumption_findings(rel: str, raw: str) -> list[str]:
    """Each `[assumption]` names, on its line, a spike task the plan declares (the id of
    a task line that says "spike") or a `DECISION <date>` the plan records (fenced and
    backticked text is quotation)."""
    plain = _quoted_blank(raw)
    spikes = {found["id"] for m in TASK_LINE.finditer(plain) if re.search(r"\bspike\b", m["task"], re.I)
              if (found := _TASK_ID.match(m["task"]))}
    dates = {m["date"] for row in plain.splitlines() if DECISION_LINE.match(row)
             for m in [_DECISION_DATE.search(row)] if m}
    out = []
    for n, row in enumerate(plain.splitlines(), 1):
        bare = _CODE_SPAN.sub("", row)
        if not _ASSUMPTION.search(bare):
            continue
        named = ({t["id"] for t in _ID_TOKEN.finditer(bare)} & spikes
                 or {d["date"] for d in _DECISION_DATE.finditer(bare)} & dates)
        if not named:
            out.append(f"{rel}:{n}: an `[assumption]` names no declared spike task or recorded DECISION "
                       f"that settles it")
    return out


def plan_facts(root: Path, rel: str, raw: str, *, admission: str | None = None,
               prefixes: tuple[str, ...] = ("",)) -> Facts:
    """Anchors and assumptions of one plan; the verdict is the anchors'."""
    facts = anchor_facts(root, rel, raw, admission=admission, prefixes=prefixes)
    found = assumption_findings(rel, raw)
    verdict = "failed" if found and facts.verdict == "checked" else facts.verdict
    return Facts(verdict, facts.findings + found, facts.signals)


def open_decisions(texts: list[tuple[str, str]]) -> list[str]:
    """The open `DECISION NEEDED` lines of the plans, owner and non-owner alike — the
    classification the owner-question route and `report.py blocked` read
    (`check_review.open_questions`)."""
    from check_review import open_questions  # noqa: PLC0415
    return [f"{rel}: {m.group(0).strip()}" for rel, text in texts for m in open_questions(text)]


# a task line, open or done (`OPEN_TASK`'s grammar, either box), and the stable id a task
# may lead with (`**A1 · …**`, `T001 …`, `T3:`); a task without one is not tracked by id
TASK_LINE = re.compile(r"^[ \t]*[-*+][ \t]+\[[ xX]\](?:[ \t]+|(?=$))(?P<task>.*)$", re.MULTILINE)
_TASK_ID = re.compile(r"^(?:\*\*|__)?(?P<id>[A-Z]{1,3}\d+(?:\.\d+)?)(?![\w.])")


def task_ids(text: str) -> dict[str, tuple[int, bool]]:
    """id → (line, settled) of every task line that leads with an id (unfenced text);
    settled: `struck: <reason>` or `moved: #<issue>` on it."""
    out: dict[str, tuple[int, bool]] = {}
    plain = _quoted_blank(text)
    for m in TASK_LINE.finditer(plain):
        if found := _TASK_ID.match(m.group("task")):
            out.setdefault(found["id"], (plain.count("\n", 0, m.start()) + 1,
                                         bool(_SETTLED.search(m.group("task")))))
    return out


def check(root: Path, env: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    hard: list[str] = []
    soft: list[str] = []
    pdir = root / PLANS_ACTIVE
    sdir = root / SPECS_DIR
    spec_plans = sorted(sdir.glob(f"*/{SPEC_PLAN}")) if sdir.is_dir() else []
    if not pdir.is_dir() and not spec_plans:
        return hard, soft
    try:
        ref = integration_ref(root)
    except GitReadError as exc:
        return [f"cannot read the integration ref: {exc}"], soft
    if ref is None:
        # #302: an integration ref without a fork point (a shallow clone, the fork not
        # fetched) is no "no range" — which plans the branch adds is unknown: fail closed
        try:
            forkless = forkless_refs(root)
        except GitReadError as exc:  # git that cannot run (#430)
            return [f"cannot read the integration ref: {exc}"], soft
        if forkless:
            remedy = ("this clone is shallow: `git fetch --unshallow`" if is_shallow(root)
                      else f"fetch the history of {forkless[0]} the branch forked from")
            return [f"no fork point with {', '.join(forkless)} in this history — which plans this "
                    f"branch adds is unknown, so none is checked; {remedy}"], soft
        # on the integration branch itself, or no integration ref at all: there is no
        # branch range, so no plan is new here — old plans are history, not a new duty
        return hard, ["no branch range against an integration ref — no plan is checked"]
    data, problem = load_data(root, ref)
    if problem:
        return [problem], soft
    merge, _why = integration_push(env if env is not None else dict(os.environ), root)
    shall_words = ["shall", *data.get("shall_words", [])]  # a project's words add to `shall`
    sections = data.get("sections", [])
    registry: set[str] | None = None
    project_registry = None
    if not (data.get("story_id") or data.get("registry")):  # either own key: the project's own rule wins
        project_registry, note = _ProjectRegistry.at(root, ref)
        soft += [note] if note else []
    hard += _spec_plan_findings(root, ref, spec_plans)
    # an archived plan the branch adds is its plan too: /finish archives before the merge push
    archive = pdir / "archive"
    plans = [*sorted(pdir.glob("*.md")), *(sorted(archive.glob("*.md")) if archive.is_dir() else [])] \
        if pdir.is_dir() else []
    tiered_plans: list[tuple[str, str, str]] = []
    for p in plans:
        rel = p.relative_to(root).as_posix()
        if p.name.startswith("design-"):
            continue
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            hard.append(f"{rel}: could not read: {exc}")
            continue
        text = _quoted_blank(raw)
        tier = plan_tier(text)
        if tier is None or tier < 2:
            continue  # untiered plans are the review gate's finding
        tiered_plans.append((rel, raw, text))
    bound_rels = bound_set(root, ref, [rel for rel, _, _ in tiered_plans])
    from form import example_findings, observe_reality, required_marker

    head = (_git(root, "rev-parse", "--verify", "HEAD").stdout.strip() or None) if bound_rels else None
    facts_armed: bool | None = None
    for rel, raw, text in tiered_plans:
        if rel not in bound_rels:
            continue  # old plans are history
        # #327: owed from the first push, not from the first tick or the merge — a branch
        # whose plan owed them only at the merge passed branch push and review and failed at main
        need_tests = True
        plan_data = raw.encode("utf-8")
        soft += example_findings(rel, plan_data)
        observe_reality(root, rel, plan_data, entry="plan-structure",
                        work=f"{provenance_work(rel)}-plan", head=head)
        hard += _ambiguity(rel, raw)
        seal, form_findings = criteria_block(raw, rel)
        hard += form_findings
        if seal:
            hard += seal_issue_findings(rel, raw, seal)
        rows = list(criteria_rows(text))
        findings = _criteria_findings(rel, rows, shall_words, need_tests=need_tests)
        if any(row.table and row.key for row in rows):
            if not required_marker(rel, plan_data):
                # Table diagnostics are advisory for legacy plans. List evidence
                # still has to meet the same requirements it had before tables.
                legacy = _criteria_findings(rel, [row for row in rows if not row.table],
                                            shall_words, need_tests=need_tests)
                soft.extend(finding for finding in findings if finding not in legacy)
                findings = legacy
        hard += findings
        hard += transitions_findings(rel, raw, need_tests=need_tests)
        seen = [h.text for h in headings(raw) if h.level in (2, 3)]  # as rendered (#443)
        for name in sections:
            own = re.compile(re.escape(name) + r"\b", re.IGNORECASE)
            if not any(own.match(title) for title in seen):
                hard.append(f"{rel}: no `## {name}` section — {DATA} requires it in every Tier 2+ plan")
        if data.get("story_id") and data.get("registry"):
            if registry is None:
                registry = _registry_ids(root, data["story_id"], data["registry"])
            for sid in sorted(set(re.findall(data["story_id"], text)) - registry):
                hard.append(f"{rel}: story {sid} is not in the registry ({data['registry']})")
        elif project_registry is not None:
            hard += project_registry.findings(rel, text)
        if merge:
            for m in OPEN_TASK.finditer(text):
                if not _SETTLED.search(m.group("task")):
                    line = text.count("\n", 0, m.start()) + 1
                    hard.append(f"{rel}:{line}: open task at the merge — finish it, or mark it "
                                f"`struck: <reason>` or `moved: #<issue>`")
        for line, row in enumerate(text.splitlines(), 1):
            if DECISION_LINE.match(row) and _ASSUMPTION.search(row):
                soft.append(f"{rel}:{line}: a DECISION still rests on an `[assumption]` — verify it or say so")
        if facts_armed is None:
            facts_armed, why = check_armed(root, "plan_facts")
            soft += [f"plan-quality policy: {why}"] if why else []
        facts = plan_facts(root, rel, raw)
        soft += facts.signals
        if facts_armed:
            hard += facts.findings
        else:
            soft += [f"plan-facts (shadow): {f}" for f in facts.findings]
    return hard, soft


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    hard, soft = check(root)
    for note in soft:
        print(f"plan-structure: note: {note}")
    if hard:
        print("plan-structure: FAILED:")
        for h in hard:
            print(f"  - {h}")
        return 1
    print("plan-structure: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
