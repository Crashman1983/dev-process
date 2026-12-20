#!/usr/bin/env python3
"""owner_questions — a worker's owner decision as a recommendation with a veto window.

    uv run scripts/process/owner_questions.py ask --plan <rel> (--stdin | --file F)
    uv run scripts/process/owner_questions.py veto <id> (--text T | --stdin) [--via WORD]
    uv run scripts/process/owner_questions.py answer <id> (--text T | --stdin) [--option L] [--via WORD]
    uv run scripts/process/owner_questions.py confirm <work> --examples [--risk CLASS] [--digest HEX] [--via WORD]
    uv run scripts/process/owner_questions.py confirm --missing-pin SHA --work WORK [--digest HEX] [--via WORD]
    uv run scripts/process/owner_questions.py digest [--umbrella STEM] [--json]

A worker that needs an owner decision writes the question in the owner's form
(docs/process/tower.md, "A worker's decision partner") and runs `ask`. A reversible
question proceeds on the recommendation: the plan records honestly that the work went
on without the owner, with a veto deadline (`owner_veto_hours`, default 24), and the
worker continues in the same session. Anything else waits for the owner as before.

`veto` and `answer` are the only writers of an owner line for a question id, and only
around the owner's own words. A veto of unmerged work sends it back to the phase that
decided (the controller's `owner-veto.return` row); a veto after the merge opens a
local follow-up branch `owner-veto/<id>`. Nothing reverts on its own.

`confirm` previews the risk and examples from the current branch's committed plan.
Supply the previewed digest to record the confirmation in a separate commit.

Exit codes: 0 done (or already recorded the same way), 2 refused (nothing written; also
`ask` again for a question the owner vetoed), 3 waits for the owner (`ask`, also when asked
again while the question still waits) or lives on another host's branch, 4 dirty or moved
branch tip, 5 the commit failed (previous record restored), 6 the id already carries
another record, 7 the follow-up branch could not be made. Sibling imports; stdlib only."""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import hashlib
import json
import os
import shutil
import stat
import tempfile
import time
import unicodedata
import uuid
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports
import check_review as _review  # noqa: E402
import critical_hold as _hold  # noqa: E402
from markdown_read import fenced_lines  # noqa: E402
from process_git import FileLock, git_environment, worktree_list  # noqa: E402

HOURS_DEFAULT = 24
HOURS_RANGE = (1, 336)
MAX_TEXT = 2000
PLAN_HOMES = (".process-work/plans", "specs")
PLAN_KINDS = ("plan", "plan-archive", "spec-plan")
ID = re.compile(r"[0-9a-f]{10}")
STAMP = "%Y-%m-%dT%H%MZ"
EXIT_REFUSED, EXIT_WAITS, EXIT_DIRTY, EXIT_COMMIT, EXIT_OTHER, EXIT_FOLLOWUP = 2, 3, 4, 5, 6, 7

def _git(root: Path, *args: str, stdin: bytes | None = None,
         index: Path | None = None) -> subprocess.CompletedProcess:
    """git as bytes; a missing binary or a hang reads as a failed call (fail closed)."""
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, input=stdin, timeout=60,
                              env=git_environment({**os.environ, "GIT_INDEX_FILE": str(index),
                                                   "GIT_EDITOR": ":"} if index else None))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 1, b"", str(exc).encode())


def _out(root: Path, *args: str) -> str | None:
    r = _git(root, *args)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else None


# --- T1: the owner form ----------------------------------------------------------------

_HEAD = re.compile(r"^\s*(?:[-*+]\s+)?DECISION NEEDED\s+(\d{4}-\d{2}-\d{2})\s+owner\s*:\s*(\S.*?)\s*$")
# L-Q12: the one spelling the controller converts — `ask` and tower.md write exactly this
_CONVERTIBLE = re.compile(r"^- DECISION NEEDED \d{4}-\d{2}-\d{2} owner: \S")
_ITEM = re.compile(r"^\s+[-*+]\s+([^:]+?)\s*:(.*)$")
_OPTION_KEY = re.compile(r"option\s+([a-z]|[1-9])", re.IGNORECASE)
_REVERSIBLE = re.compile(r"^yes\s+(?:—|–|--|-)\s+\S.*$")
_SINGLE = ("frame", "recommendation", "reversible")


class Option(NamedTuple):
    key: str
    label: str
    effect: str


class Block(NamedTuple):
    question: str
    frame: str
    options: tuple[Option, ...]
    recommendation: str
    why: str
    reversible: bool
    reversible_text: str
    items: tuple[str, ...]  # the block's item lines as written under the head line

    def option(self, key: str) -> Option | None:
        return next((o for o in self.options if o.key == key), None)


def collapse(text: str) -> str:
    return " ".join(text.split())


def parse_block(text: str) -> Block | str:
    """The owner form (tower.md): a `DECISION NEEDED <date> owner: <question>` head and its
    items — `frame`, `option <L>: <label> effect: <effect>` (at least two), `recommendation:
    <L> <why>`, `reversible: yes — <why> | no — <why>`. Keys in any case, each once. A
    string `malformed: <reason>` for anything else."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return "malformed: empty block"
    head = _HEAD.match(lines[0])
    if head is None:
        return "malformed: the first line is not `- DECISION NEEDED <date> owner: <question>`"
    question = collapse(head.group(2))
    if " — q=" in question or "\0" in question:
        return "malformed: the question must not carry ` — q=`"
    seen: dict[str, str] = {}
    options: list[Option] = []
    items: list[str] = []
    for raw in lines[1:]:
        m = _ITEM.match(raw)
        if m is None:
            return f"malformed: not an item of the block: {raw.strip()[:60]}"
        key, value = collapse(m.group(1)).casefold(), collapse(m.group(2))
        if key in seen:
            return f"malformed: duplicate key `{key}`"
        seen[key] = value
        items.append(f"  - {m.group(1).strip()}: {value}")
        opt = _OPTION_KEY.fullmatch(key)
        if opt:
            label, sep, effect = value.partition(" effect:")
            label, effect = label.strip(), effect.strip()
            if not sep or not label or not effect:
                return f"malformed: option {opt.group(1).upper()} needs `<label> effect: <effect>`"
            if ") — " in label:
                return f"malformed: option {opt.group(1).upper()}'s label must not carry `) — `"
            options.append(Option(opt.group(1).upper(), label, effect))
        elif key not in _SINGLE:
            return f"malformed: unknown key `{key}`"
    if len({o.key for o in options}) != len(options):
        return "malformed: duplicate option"
    if len(options) < 2:
        return "malformed: at least two options"
    for key in _SINGLE:
        if not seen.get(key):
            return f"malformed: `{key}` is missing"
    rec, _sep, why = seen["recommendation"].partition(" ")
    rec = rec.rstrip(".,:;").upper()
    if not any(o.key == rec for o in options):
        return "malformed: the recommendation's first word must name an option"
    reversible_text = seen["reversible"]
    return Block(question, seen["frame"], tuple(options), rec, why.strip(),
                 bool(_REVERSIBLE.fullmatch(reversible_text.casefold())), reversible_text, tuple(items))


def question_id(branch: str, plan: str, date: str, question: str) -> str:
    return hashlib.sha256(f"{branch}\0{plan}\0{date}\0{collapse(question)}".encode()).hexdigest()[:10]


# --- T1: Q's lines, one parser -----------------------------------------------------------

_LEAD = r"^ {0,3}(?:[-*+][ \t]+)?"
_TAIL = re.compile(r" — q=([0-9a-f]{10})( \(late\))?$")
_PROCEEDED = re.compile(
    _LEAD + r"DECISION (\d{4}-\d{2}-\d{2}) proceeded-on-recommendation \(veto until (\d{4}-\d{2}-\d{2}T\d{4}Z), "
    r"phase ([a-z]+)\): option (\S+) \((.*?)\) — (.+)$")
_OWNER_LEFT = re.compile(_LEAD + r"DECISION (\d{4}-\d{2}-\d{2}) owner \(\"")
_OWNER_RIGHT = re.compile(r"^(.*)\"\): (?:veto|option (\S+) \((.*?)\)) — (.+)$")
_REWORK = re.compile(r"^owner veto — redo the ([a-z]+) phase without option (\S+); "
                     r"the owner's words are in the line above$")


class QLine(NamedTuple):
    role: str           # proceeded, waiting, owner, rework, followup, malformed
    id: str
    line: int           # 1-based line number in the text read
    raw: str
    date: str = ""
    open: bool | None = None
    phase: str = ""
    option: str = ""
    label: str = ""
    question: str = ""
    until: str = ""
    action: str = ""    # owner lines: veto | option
    words: str = ""
    late: bool = False


def _owner_line(line: str, n: int, known: dict[str, tuple[str, dict[str, str]]]) -> QLine | None:
    left = _OWNER_LEFT.match(line)
    tail = _TAIL.search(line)
    if left is None or tail is None:
        return None
    qid, late = tail.group(1), bool(tail.group(2))
    body = line[left.end():tail.start()]
    base = dict(id=qid, line=n, raw=line, date=left.group(1), late=late)
    if qid in known:  # the question and the labels from the id's block: the owner's text never splits
        question, labels = known[qid]
        if body.endswith(suffix := f'"): veto — {question}'):
            return QLine("owner", words=body[:-len(suffix)], action="veto", question=question, **base)
        for key, label in labels.items():
            if body.endswith(suffix := f'"): option {key} ({label}) — {question}'):
                return QLine("owner", words=body[:-len(suffix)], action="option", option=key, label=label,
                             question=question, **base)
    m = _OWNER_RIGHT.match(body)
    if m is None:
        return QLine("malformed", **base)
    action = "option" if m.group(2) else "veto"
    return QLine("owner", words=m.group(1), action=action, option=m.group(2) or "", label=m.group(3) or "",
                 question=m.group(4), **base)


def q_lines(text: str, known: dict[str, tuple[str, dict[str, str]]] | None = None) -> list[QLine]:
    """Every Q line of a record text, fenced examples left out. A Q line ends in ` — q=<id>`
    (an owner's late veto: ` (late)` after it); ids are read only there. `known` maps an id
    to (question, {option: label}) from elsewhere (an `owner-veto/<id>` plan reads the block
    on the integration ref); the text's own proceeded and waiting lines fill it otherwise."""
    rows = fenced_lines(text)[0]
    known = dict(known or {})
    out: list[QLine] = []
    owners: list[tuple[int, str, str]] = []
    for n, raw in rows:
        # trailing whitespace (a Markdown hard break, an editor's space) is no part of the
        # line, as `DECISION_NEEDED`'s `\s*$` reads it: the line stays a Q line (review R2)
        line = raw.rstrip()
        tail = _TAIL.search(line)
        if tail is None:
            continue
        qid = tail.group(1)
        base = dict(id=qid, line=n, raw=raw)
        if (m := _PROCEEDED.match(line[:tail.start()])) and not tail.group(2):
            labels = _block_labels(rows, n)
            known.setdefault(qid, (m.group(6), labels or {m.group(4): m.group(5)}))
            out.append(QLine("proceeded", date=m.group(1), until=m.group(2), phase=m.group(3),
                             option=m.group(4), label=m.group(5), question=m.group(6), **base))
            continue
        need = _review.DECISION_NEEDED.match(line)
        if need and not tail.group(2):
            who, rest = (need.group(2) or "").strip(), need.group(3)
            is_open = not _review.ANSWERED_MARK.search(who) and not _review.ANSWERED_MARK.match(rest)
            role = who.split()[0].casefold() if who else ""
            body = rest[:len(rest) - len(tail.group(0))] if rest.endswith(tail.group(0)) else None
            if role == "owner" and body:
                known.setdefault(qid, (body, _block_labels(rows, n)))
                out.append(QLine("waiting", date=need.group(1), open=is_open, question=body, **base))
                continue
            if role == "rework" and body and (rw := _REWORK.fullmatch(body)):
                out.append(QLine("rework", date=need.group(1), open=is_open, phase=rw.group(1),
                                 option=rw.group(2), **base))
                continue
            if role == "steward" and body and body.startswith("follow-up for owner veto"):
                out.append(QLine("followup", date=need.group(1), open=is_open, **base))
                continue
        if _OWNER_LEFT.match(line):
            owners.append((n, line, raw))
            out.append(None)  # type: ignore[arg-type]  (filled below, once every block is known)
            continue
        out.append(QLine("malformed", **base))
    filled = iter((_owner_line(line, n, known) or QLine("malformed", "", n, line))._replace(raw=raw)
                  for n, line, raw in owners)
    return [ln if ln is not None else next(filled) for ln in out]


def _block_labels(rows: list[tuple[int, str]], n: int) -> dict[str, str]:
    return {o.key: o.label for o in block_after(rows, n).options}


class BlockItems(NamedTuple):
    frame: str
    options: tuple[Option, ...]
    recommendation: str


def block_after(rows: list[tuple[int, str]], n: int) -> BlockItems:
    """The owner form's items under the head line `n` (indented items, as `ask` writes them)."""
    frame, rec, options = "", "", []
    started = False
    for i, line in rows:
        if i <= n:
            continue
        if not started and i != n + 1:
            break
        started = True
        m = _ITEM.match(line)
        if m is None:
            break
        key, value = collapse(m.group(1)).casefold(), collapse(m.group(2))
        if (opt := _OPTION_KEY.fullmatch(key)):
            label, _sep, effect = value.partition(" effect:")
            options.append(Option(opt.group(1).upper(), label.strip(), effect.strip()))
        elif key == "frame":
            frame = value
        elif key == "recommendation":
            rec = value
    return BlockItems(frame, tuple(options), rec)


def find(lines: list[QLine], qid: str) -> dict[str, QLine] | str:
    """The id's lines by role, or `ambiguous` when one role carries it twice, or
    `malformed` when a line for it reads as none of Q's lines."""
    mine = [ln for ln in lines if ln.id == qid]
    if any(ln.role == "malformed" for ln in mine):
        return "malformed"
    roles: dict[str, QLine] = {}
    for ln in mine:
        if ln.role in roles:
            return "ambiguous"
        roles[ln.role] = ln
    return roles


def own_plan_texts(root: Path, tip: str, branch: str, dispatch=None) -> list[tuple[str, str]] | None:
    """(path, unfenced text) of the plans `tip` changes over its fork that are the branch's own
    — train's rule (`check_review.own_plans`, strict), archive and Spec Kit included. None when
    git cannot tell: the caller reads that as unknown, never as "no plans". A tip on the
    integration ref itself (a fresh branch, 0 commits ahead) has no range and no own plans."""
    if dispatch is None:
        import dispatch  # noqa: PLC0415  (the owner of a branch's issues and its fork)
    base = dispatch._integration_base(root, tip)
    if not base:
        # no range is no plans only for a real commit with no fork problem (`fork_problem`:
        # on the integration ref, or without one); a missing commit or a shallow clone is unknown
        if _git(root, "rev-parse", "--verify", "--quiet", f"{tip}^{{commit}}").returncode != 0:
            return None
        return [] if dispatch.fork_problem(root, tip) is None else None

    def read(rel: str) -> str | None:
        shown = _git(root, "show", f"{tip}:{rel}")
        if shown.returncode != 0:
            return None
        try:
            return shown.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return None

    try:
        own = _review.own_plans(root, base, tip, dispatch.branch_issues(root, branch), read, PLAN_HOMES,
                                lambda rel: _review.record_kind(rel) in PLAN_KINDS, strict=True, fork=base)
    except (_review.GitReadError, OSError, ValueError):
        return None
    return None if own is None else [(rel, plain) for rel, plain, _added in own]


# --- T2: classification -----------------------------------------------------------------

# owner-only steps (tower.md): a question about one of them is the owner's, always
OWNER_STEPS = ("round cap", "round-cap", "waiver", "waive", "exception", "over-wip", "mandate", "floor",
               "budget", "release")
# decisions that cannot be undone by an ordinary code change, English and German, matched
# casefolded at a word's start
CLASS_WORDS = {
    "goal/scope": ("goal", "scope", "ziel", "umfang"),
    "data and migrations": ("migration", "migrat", "migrier", "schema", "delete", "drop table", "data loss",
                            "lösch", "datenverlust"),
    "secrets": ("secret", "token", "credential", "password", "passwort", "geheim", "schlüssel", "api key"),
    "cost": ("cost", "kosten", "price", "preis", "billing", "abrechnung"),
    "deploy": ("deploy", "produktion", "production", "rollout"),
    "publication": ("publish", "veröffentlich", "announce", "ankündig"),
    "owner-approved basis": ("reference board", "approved draft", "referenz-board", "freigegebene"),
}
_PATHLIKE = re.compile(r"[\w.\-]+(?:/[\w.\-]+)+|[\w\-]+(?:\.[\w\-]+)*\.[A-Za-z0-9]{1,8}\b"
                       r"|(?<![\w.])\.[\w\-]+(?:\.[\w\-]+)*")  # a dotfile: `.env`, `.env.local`


def _word_hit(folded: str, word: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(word.casefold()), folded) is not None  # `auth-token` too


def protected(path: str) -> bool:
    import train  # noqa: PLC0415  (the armed train's protected-path rule)
    return train.protected_path(path)


def classify(block: Block | str, paths: list[str] | None, policy: dict) -> tuple[str, list[str]]:
    """(`reversible` | `irreversible`, every reason). Irreversible when any rule hits: the
    block is malformed or not reversible by the grammar, it names an owner-only step or a
    class word (`owner_veto_words` adds words), or a path in it, in the branch's change or
    in the worktree is protected; `paths` None (git could not tell) is irreversible."""
    if isinstance(block, str):
        return "irreversible", [block]
    reasons: list[str] = []
    if not block.reversible:
        reasons.append(f"not reversible by the form (`reversible: {block.reversible_text}`)")
    text = "\n".join([block.question, block.frame, *(f"{o.label} {o.effect}" for o in block.options), block.why,
                      block.reversible_text])
    folded = text.casefold()
    reasons += [f"owner-only step `{w}`" for w in OWNER_STEPS if _word_hit(folded, w)]
    for group, words in CLASS_WORDS.items():
        reasons += [f"class word `{w}` ({group})" for w in words if _word_hit(folded, w)]
    reasons += [f"policy word `{w}`" for w in policy.get("owner_veto_words") or () if _word_hit(folded, w)]
    named = [tok for tok in _PATHLIKE.findall(text)]
    if paths is None:
        reasons.append("git could not list the branch's changed paths")
    for path in dict.fromkeys([*named, *(paths or ())]):
        norm = path.removeprefix("./").replace("\\", "/")
        if norm and protected(norm):
            reasons.append(f"protected path `{norm}`")
    return ("irreversible" if reasons else "reversible"), reasons


def changed_paths(root: Path, fork: str) -> list[str] | None:
    """The branch's changed paths since `fork` and every changed or untracked file in the
    worktree (one per entry, untracked directories opened), or None when git fails."""
    diff = _git(root, "diff", "--name-only", "-z", "--no-renames", f"{fork}...HEAD")
    status = _git(root, "--no-optional-locks", "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    if diff.returncode != 0 or status.returncode != 0:
        return None
    names = _review._names(diff.stdout)
    if names is None:
        return None
    entries = [e for e in status.stdout.decode(errors="surrogateescape").split("\0") if e]
    return sorted(names | {e[3:] for e in entries if len(e) > 3})


# --- shared: the module owners, the plan file ------------------------------------------------

def _dispatch():
    import dispatch  # noqa: PLC0415  (records, queue, worktrees, policy)
    return dispatch


def _say(msg: str) -> None:
    print(f"owner_questions: {msg}", file=sys.stderr)


def _utc(now: _dt.datetime | None) -> _dt.datetime:
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return now.astimezone(_dt.timezone.utc)


def veto_hours(policy: dict) -> int:
    hours = policy.get("owner_veto_hours", HOURS_DEFAULT)
    return hours if isinstance(hours, int) and not isinstance(hours, bool) else HOURS_DEFAULT


_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)")
_DECISIONS = re.compile(r"^ {0,3}(#{2,4})[ \t]+Decisions\b", re.IGNORECASE)


def decisions_end(text: str) -> int | None:
    """The line index after the last line of the plan's `## Decisions` section (trailing
    blank lines left out), or None without one outside a fence — or with a fence left open
    (a line written there would read as a quotation: review R1 A7)."""
    lines = text.splitlines()
    rows, unclosed = fenced_lines(text)
    if unclosed is not None:
        return None
    start = level = None
    for n, line in rows:
        if start is None:
            if (m := _DECISIONS.match(line)):
                start, level = n - 1, len(m.group(1))
            continue
        if (m := _HEADING.match(line)) and len(m.group(1)) <= level:
            end = n - 1
            break
    else:
        end = len(lines)
    if start is None:
        return None
    while end - 1 > start and not lines[end - 1].strip():
        end -= 1
    return end


def insert_lines(text: str, at: int, new: list[str]) -> str:
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    prev = lines[at - 1] if at > 0 else ""
    pad = [] if re.match(r"^\s*(?:[-*+]\s|#)", prev) or (prev[:1].isspace() and prev.strip()) else [""]
    out = [*lines[:at], *pad, *new, *lines[at:]]
    return nl.join(out) + (nl if text.endswith(("\n", "\r")) or not text else "")


def append_lines(text: str, new: list[str]) -> str:
    at = decisions_end(text)
    if at is None:
        raise ValueError("the plan has no `## Decisions` section")
    return insert_lines(text, at, new)


def _reads_back(after: str, qid: str, want) -> bool:
    """Write-then-verify (review R1): the new text, read back by Q's one parser, holds what
    the writer meant — else nothing is written (a fence, a look-alike line, a duplicate)."""
    roles = find(q_lines(after), qid)
    return isinstance(roles, dict) and bool(want(roles))


def _commit_plan(root: Path, rel: str, before: bytes, after: str, subject: str, body: str = "") -> bool:
    """Write and commit only `rel` (repo hooks run). A failed commit puts the bytes back."""
    path = root / rel
    path.write_bytes(after.encode("utf-8"))
    msg = subject + (f"\n\n{body}" if body else "")
    r = _git(root, "commit", "--only", "-q", "-F", "-", "--", rel, stdin=msg.encode("utf-8"))
    if r.returncode != 0:
        path.write_bytes(before)
        _say(f"the commit failed, the plan is restored: {r.stderr.decode(errors='replace').strip()[-300:]}")
        return False
    return True


def _current_branch(root: Path) -> str | None:
    return _out(root, "symbolic-ref", "--quiet", "--short", "HEAD") or None


def _record(root: Path, branch: str) -> dict | None:
    """The branch's dispatch record, None without one; a damaged one raises ValueError."""
    d = _dispatch()
    try:
        with d._strict_record_reads():
            loaded = d._load_record(root, branch)
    except (OSError, ValueError) as exc:
        raise ValueError(f"the dispatch record of {branch} is damaged: {exc}") from exc
    return None if loaded is None else loaded[1]


# --- T3: ask ------------------------------------------------------------------------------

def _plan_problem(root: Path, rel: str, branch: str) -> str | None:
    if rel != rel.strip() or rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
        return f"{rel!r} is not a repo-relative plan path"
    if _review.record_kind(rel) not in ("plan", "spec-plan"):
        return f"{rel} is not an active plan or a Spec Kit plan"
    path = root / rel
    probe = root
    for part in rel.split("/"):
        probe = probe / part
        if probe.is_symlink():
            return f"{rel} is or sits under a symbolic link"
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        return f"{rel} is not a file inside this worktree"
    head = _out(root, "rev-parse", "--verify", "--quiet", "HEAD")
    own = own_plan_texts(root, head, branch) if head else None
    if own is None:
        return "git cannot tell the branch's own plans (no fork point, or an unreadable plan)"
    if rel not in {r for r, _t in own}:
        return f"{rel} is not one of {branch}'s own plans (it must add or change it)"
    status = _git(root, "--no-optional-locks", "status", "--porcelain", "-z", "--", rel)
    if status.returncode != 0 or status.stdout.strip(b"\0"):
        return f"{rel} has uncommitted edits — commit them first"
    return None


def _items_after(text: str, n: int) -> list[str]:
    lines = text.splitlines()
    out = []
    for line in lines[n:]:
        if not _ITEM.match(line):
            break
        out.append(line)
    return out


def project_root(root: Path) -> Path | None:
    """The main checkout of `root`'s repository (where the controller reads the policy), or
    None when git cannot name one (a bare main, no worktree list)."""
    main = next((w for w in worktree_list(root) if w["main"]), None)
    if main is None or main["bare"] or not main["path"].is_dir():
        return None
    return main["path"]


def ask(root: Path, plan: str, data: bytes, *, now: _dt.datetime | None = None) -> int:
    """`ask --plan <rel>`: record the owner question; proceed when it is reversible."""
    now = _utc(now)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        _say("the block is not UTF-8 — nothing written")
        return EXIT_REFUSED
    block = parse_block(text)
    if isinstance(block, str):
        _say(f"{block} — nothing written (docs/process/tower.md, \"A worker's decision partner\")")
        return EXIT_REFUSED
    root = Path(_out(root, "rev-parse", "--show-toplevel") or root)
    branch = _current_branch(root)
    if branch is None:
        _say("detached HEAD — ask from the work's branch; nothing written")
        return EXIT_REFUSED
    if f"refs/heads/{branch}" in _review.integration_targets(root):
        _say(f"on {branch}, an integration branch — ask from the work's branch; nothing written")
        return EXIT_REFUSED
    try:
        rec = _record(root, branch)
    except ValueError as exc:
        _say(f"{exc} — nothing written")
        return EXIT_REFUSED
    if rec and rec.get("quick"):
        _say("a quick run keeps today's route: report `blocked` with the question; nothing written")
        return EXIT_REFUSED
    if (why := _plan_problem(root, plan, branch)):
        _say(f"{why} — nothing written")
        return EXIT_REFUSED
    path = root / plan
    before = path.read_bytes()
    try:
        current = before.decode("utf-8")
    except UnicodeDecodeError:
        _say(f"{plan} is not UTF-8 — nothing written")
        return EXIT_REFUSED
    if decisions_end(current) is None:
        _say(f"{plan} has no `## Decisions` section — nothing written")
        return EXIT_REFUSED
    date = now.strftime("%Y-%m-%d")
    qid = question_id(branch, plan, date, block.question)
    found = find(q_lines(current), qid)
    if isinstance(found, str):
        _say(f"q={qid} is {found} in {plan} — nothing written")
        return EXIT_REFUSED
    if found:
        head = found.get("proceeded") or found.get("waiting")
        same = head is not None and _items_after(current, head.line) == list(block.items)
        if same:
            owner = found.get("owner")
            if (owner is not None and owner.action == "veto") or "rework" in found:
                option = (found.get("proceeded") or owner or found["rework"]).option
                _say(f"q={qid} was vetoed by the owner — redo the work without option {option}; "
                     "do not ask it again")
                return EXIT_REFUSED
            waiting = found.get("waiting")
            if waiting is not None and waiting.open:
                print(f"q={qid} is already recorded in {plan} and still waits for the owner — report `blocked`")
                return EXIT_WAITS
            print(f"q={qid} is already recorded in {plan}")
            return 0
        _say(f"q={qid} already carries another record in {plan} — nothing written")
        return EXIT_OTHER
    d = _dispatch()
    fork = d._integration_base(root, _out(root, "rev-parse", "HEAD") or "HEAD")
    # the project's policy from the main checkout, never the branch's copy (review R4 F4,
    # as `proceed_state`); a policy that cannot be read keeps the question with the owner
    policy, unread = {}, None
    home = project_root(root)
    if home is None:
        unread = "the project's main checkout cannot be found to read the policy"
    else:
        try:
            policy = d.load_policy(home)
        except SystemExit as exc:
            unread = f"the project's policy cannot be read ({exc})"
    cls, reasons = classify(block, changed_paths(root, fork) if fork else None, policy)
    if unread:
        cls, reasons = "irreversible", [*reasons, unread]
    phase = (rec or {}).get("phase") if (rec or {}).get("phase") in ("brainstorm", "plan", "execute") else "unknown"
    if cls == "reversible":
        until = (now + _dt.timedelta(hours=veto_hours(policy))).strftime(STAMP)
        label = block.option(block.recommendation).label
        head_line = (f"- DECISION {date} proceeded-on-recommendation (veto until {until}, phase {phase}): "
                     f"option {block.recommendation} ({label}) — {block.question} — q={qid}")
    else:
        head_line = f"- DECISION NEEDED {date} owner: {block.question} — q={qid}"
    after = append_lines(current, [head_line, *block.items])
    role = "proceeded" if cls == "reversible" else "waiting"
    if not _reads_back(after, qid, lambda r: role in r and (role == "proceeded" or r[role].open)):
        _say(f"q={qid}: the written line does not read back in {plan} — nothing written")
        return EXIT_REFUSED
    if not _commit_plan(root, plan, before, after, f"decision: ask q={qid}"):
        return EXIT_COMMIT
    if cls == "reversible":
        print(f"proceeded on recommendation {block.recommendation}; veto until {until}; continue")
        return 0
    print(f"q={qid} waits for the owner — report `blocked`:")
    for why in reasons:
        print(f"  - {why}")
    return EXIT_WAITS


# --- T4: veto and answer — the owner's words only -----------------------------------------------

DIRTY_WAIT = 30.0  # seconds a veto waits for a plan with uncommitted edits
_VIA = re.compile(r"[a-z][a-z0-9-]{0,30}")
_FORBIDDEN = re.compile(r"round-cap|REVIEW-EXCEPTION", re.IGNORECASE)


def owner_text(data: bytes) -> tuple[str | None, str]:
    """(collapsed words, raw text) or (None, why). Strict UTF-8, not empty, no control or
    line-separator characters but tab, CR and LF, at most 2000 characters; quotes, colons
    and `q=` are kept. A cap or an exception is never granted through a question."""
    try:
        raw = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "the owner's text is not UTF-8"
    if not raw.strip():
        return None, "the owner's text is empty"
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") and c not in "\t\r\n" for c in raw):
        return None, "the owner's text carries a control or line-separator character"
    if len(raw.strip()) > MAX_TEXT:
        return None, f"the owner's text exceeds {MAX_TEXT} characters"
    if _FORBIDDEN.search(raw):
        return None, "a round cap or a review exception is not granted through a question (attest.py, tower.md)"
    return collapse(raw), raw


class Hit(NamedTuple):
    where: str          # merged | local | elsewhere
    ref: str            # the integration ref, the worktree path, or the remote ref
    branch: str
    rel: str
    text: str
    roles: dict


def _scan(texts: list[tuple[str, str]] | None, qid: str, known=None) -> list[tuple[str, str, dict]] | str:
    if texts is None:
        return "unreadable"
    out = []
    for rel, text in texts:
        found = find(q_lines(text, known), qid)
        if isinstance(found, str):
            return found
        if found:
            out.append((rel, text, found))
    return out


def known_of(roles: dict) -> dict[str, tuple[str, dict[str, str]]]:
    head = roles.get("proceeded") or roles.get("waiting")
    return {} if head is None else {head.id: (head.question, roles.get("_labels", {}))}


def _labels(text: str, line: int) -> dict[str, str]:
    return _block_labels(fenced_lines(text)[0], line)


def integration_ref(root: Path) -> str | None:
    import tower  # noqa: PLC0415  (one integration ref, also local-only)
    return tower.integration_ref(root)


def merged(root: Path, qid: str) -> tuple[str, str, str, dict] | str | None:
    """(ref, plan, text, roles) when the id's proceeded line is on the integration ref,
    None when it is not, `unknown`/`ambiguous`/`malformed` when that cannot be told."""
    ref = integration_ref(root)
    if ref is None:
        return None
    hits = _scan(_review.record_texts(root, PLAN_KINDS, ref=ref), qid)
    if isinstance(hits, str):
        return "unknown" if hits == "unreadable" else hits
    hits = [h for h in hits if "proceeded" in h[2]]
    if len(hits) > 1:
        return "ambiguous"
    return (ref, *hits[0]) if hits else None


def _followup_rel(date: str, qid: str) -> str:
    return f".process-work/plans/{date}-owner-veto-{qid}.md"


def ref_owner_line(texts: list[tuple[str, str]] | None, qid: str, known) -> QLine | str | None:
    """The id's owner line in the integration ref's plans — its own plan's, or a follow-up
    plan's once `owner-veto/<id>` merged (archived too): None without one, `unknown` when
    they cannot be read or carry it twice (review R2: a merged follow-up keeps the veto)."""
    hits = _scan(None if texts is None else [(rel, t) for rel, t in texts if f"q={qid}" in t], qid, known)
    if isinstance(hits, str):
        return "unknown"
    owners = [roles["owner"] for _rel, _text, roles in hits if "owner" in roles]
    if len(owners) > 1:
        return "unknown"
    return owners[0] if owners else None


def followup_owner_line(root: Path, qid: str, known) -> QLine | str | None:
    """The owner line on `refs/heads/owner-veto/<id>`, None without the branch."""
    branch = f"refs/heads/owner-veto/{qid}"
    if _git(root, "rev-parse", "--verify", "--quiet", branch).returncode != 0:
        return None
    hits = _scan(_review.record_texts(root, ("plan", "plan-archive"), ref=branch), qid, known)
    if not isinstance(hits, str):
        hits = [h for h in hits if h[0].endswith(f"-owner-veto-{qid}.md")]
    if isinstance(hits, str) or len(hits) != 1 or "owner" not in hits[0][2]:
        return "unknown"
    return hits[0][2]["owner"]


def _owner_line_text(date: str, words: str, action: str, question: str, qid: str, option: str = "",
                     label: str = "", late: bool = False) -> str:
    what = "veto" if action == "veto" else f"option {option} ({label})"
    return f'- DECISION {date} owner ("{words}"): {what} — {question} — q={qid}' + (" (late)" if late else "")


def _same(line: QLine, action: str, option: str, words: str) -> bool:
    return line.action == action and (action == "veto" or line.option == option) and line.words == words


def _late(proceeded: QLine | None, now: _dt.datetime) -> bool:
    if proceeded is None:
        return False
    try:
        until = _dt.datetime.strptime(proceeded.until, STAMP).replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        return True
    return now >= until


def _commit_body(raw: str, via: str | None) -> str:
    return f"{raw.strip()}\n\nanswered-via: {via or 'cli'}"


def _w2(root: Path, qid: str, words: str, raw: str, via: str | None, now: _dt.datetime,
        found: tuple[str, str, str, dict], action: str) -> int:
    ref, plan, text, roles = found
    proceeded = roles["proceeded"]
    labels = _labels(text, proceeded.line)
    known = {qid: (proceeded.question, labels)}
    # the ref's plans first: a merged follow-up keeps the veto (review R2), then the branch
    existing = ref_owner_line(_review.record_texts(root, PLAN_KINDS, ref=ref), qid, known)
    if existing is None:
        existing = followup_owner_line(root, qid, known)
    if existing == "unknown":
        _say(f"the owner record of q={qid} on {ref} or refs/heads/owner-veto/{qid} cannot be read — "
             "the steward looks")
        return EXIT_REFUSED
    if action == "answer":
        _say(f"q={qid} is already merged; the window closes on its own; `veto` still opens a follow-up")
        return EXIT_REFUSED
    if existing is not None:
        if _same(existing, "veto", "", words):
            print(f"q={qid}: this veto is already recorded")
            return 0
        _say(f"q={qid} already carries another owner record — nothing written")
        return EXIT_OTHER
    date = now.strftime("%Y-%m-%d")
    line = _owner_line_text(date, words, "veto", proceeded.question, qid, late=_late(proceeded, now))
    followup = (f"- DECISION NEEDED {date} steward: follow-up for owner veto — options: A a work item that "
                f"changes it as the owner says, B keep it and explain why; recommendation: A — q={qid}")
    rel = _followup_rel(date, qid)
    body = (f"# Owner veto q={qid}\n\ntier: 1\n\nThe owner vetoed the decision `{proceeded.question}` "
            f"(`{plan}`, option {proceeded.option}) after its work merged. Nothing reverts on its own: "
            f"the steward turns this into a work item.\n\n## Decisions\n\n{line}\n{followup}\n")
    branch = f"owner-veto/{qid}"
    d = _dispatch()
    wt = None
    try:
        wt = d.ensure_worktree(root, branch, base=ref)
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text(body, encoding="utf-8")
        if _git(wt, "add", "--", rel).returncode != 0:
            raise OSError("git add failed")
        msg = f"decision: veto q={qid} (after merge)\n\n" + _commit_body(raw, via)
        r = _git(wt, "commit", "-q", "-F", "-", stdin=msg.encode("utf-8"))
        if r.returncode != 0:
            raise OSError(r.stderr.decode(errors="replace").strip()[-300:] or "git commit failed")
    except (OSError, SystemExit) as exc:
        if wt is not None:
            _git(root, "worktree", "remove", "--force", str(wt))
        _git(root, "branch", "-D", branch)
        _say(f"the follow-up branch {branch} could not be made ({exc}) — record the owner's line by hand:")
        print(line)
        return EXIT_FOLLOWUP
    print(f"q={qid} vetoed after its merge: follow-up branch {branch} at {wt} (local, not pushed); "
          "the steward turns it into a work item")
    return 0


def _local(root: Path, qid: str) -> list[Hit] | str:
    d = _dispatch()
    targets = set(_review.integration_targets(root))
    hits: list[Hit] = []
    for branch, wt in d._worktrees(root).items():
        if f"refs/heads/{branch}" in targets or not Path(wt).is_dir():
            continue
        # the branch's own plans at HEAD (L-Q4), never every file of the worktree
        found = _scan(own_plan_texts(Path(wt), "HEAD", branch, d), qid)
        if isinstance(found, str):
            return f"{found} (in {branch})"
        hits += [Hit("local", str(wt), branch, rel, text, roles) for rel, text, roles in found]
    return hits


def _elsewhere(root: Path, qid: str) -> list[str]:
    refs = _out(root, "for-each-ref", "--format=%(refname)", "refs/remotes") or ""
    out = []
    for ref in refs.splitlines():
        if ref.endswith("/HEAD"):
            continue
        found = _scan(_review.record_texts(root, PLAN_KINDS, ref=ref), qid)
        if isinstance(found, list) and found:
            out.append(ref.removeprefix("refs/remotes/"))
    return out


def _path_clean(wt: Path, rel: str) -> bool:
    status = _git(wt, "--no-optional-locks", "--literal-pathspecs", "status", "--porcelain", "-z", "--", rel)
    return status.returncode == 0 and not status.stdout.strip(b"\0")


def _wait_clean(wt: Path, rel: str) -> bool:
    deadline = time.monotonic() + DIRTY_WAIT
    while True:
        if _path_clean(wt, rel):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)


def _owner_record_lock(root: Path) -> FileLock:
    common = _out(root, "rev-parse", "--git-common-dir")
    if common is None:
        raise OSError("cannot locate the shared Git directory")
    return FileLock((root / common).resolve() / "process-owner-record.lock")


def veto_brief(qid: str, question: str, words: str, phase: str, option: str, plan: str, date: str) -> str:
    brief = (f'Owner veto q={qid} on "{question}": "{words}". Redo the {phase} phase without option {option}; '
             f"mark the rework line answered as `rework (answered {date}):` when done.")
    if len(brief) > MAX_TEXT:
        brief = (f'Owner veto q={qid} on "{question[:200]}": the owner\'s words are in {plan}, line q={qid}. '
                 f"Redo the {phase} phase without option {option}; mark the rework line answered as `rework (answered {date}):` when done.")
    return brief


def _return_snapshot(root: Path, branch: str) -> str | None:
    """U1.2 (`autopilot.repair`): what the veto's own return is authorized against — the
    branch's record and its queued work, read before the veto commits. None: disarmed."""
    d = _dispatch()
    try:
        if not d.autopilot_flag(root, "repair"):
            return None
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — authorization unknown: the return holds
        return f"unknown: the policy cannot be read ({exc})"
    try:
        rec = _record(root, branch)
        mine = [e for e in d.queue_load(root, read_only=True) if d._effective_branch(root, e) in (branch, None)]
        offers = d._offer_snapshot(root, branch)
    except (OSError, ValueError, SystemExit, d._QueueReadError) as exc:
        return f"unknown: {exc}"
    if offers:  # U1.4: a train offer (open, stopped, consumed) — the return is never queued blind over it
        return f"unknown: {branch} has a train offer ({', '.join(s for _o, s in offers)})"
    return json.dumps([None if rec is None else [rec.get("started"), rec.get("phase")], mine], sort_keys=True)


def _enqueue_return(root: Path, branch: str, wt: Path, qid: str, proceeded: QLine, words: str, plan: str,
                    date: str, snapshot: str | None = None) -> None:
    """A veto of work without a dispatch record queues the return itself (once). Armed
    (`snapshot`), under the queue lock and only while the branch's record and queued work are
    as they were before the veto committed: a stop that cancelled them since wins."""
    d = _dispatch()
    if snapshot is None:
        return _enqueue_return_locked(root, branch, wt, qid, proceeded, words, plan, date, locked=False)
    if snapshot.startswith("unknown"):
        try:
            recorded = _record(root, branch) is not None
        except ValueError:
            recorded = False
        if not recorded:  # with a record, the controller's veto row returns it
            why = f"the automatic return's authorization is unknown ({snapshot.removeprefix('unknown: ')})"
            print(f"q={qid}: the veto is committed; {why} — nothing queued, held for the steward")
            d.deliver_hold(root, f"record:{branch}", "owner-veto-held",
                           {"branch": branch, "q": qid, "phase": proceeded.phase, "why": why},
                           stamp=[qid, why], source="owner-veto")
        return None
    try:
        with d._QueueLock(root):
            if _return_snapshot(root, branch) != snapshot:
                print(f"q={qid}: the veto is committed; {branch}'s session or queued work changed since (a stop "
                      "or a successor) — nothing queued here, the controller or the steward returns it")
                return None
            return _enqueue_return_locked(root, branch, wt, qid, proceeded, words, plan, date, locked=True)
    except (OSError, d._QueueReadError) as exc:
        print(f"q={qid}: the veto is committed, but the rework could not be queued ({exc}) — "
              "the steward queues it (the tower shows owner-veto-held)")
        return None


def _enqueue_return_locked(root: Path, branch: str, wt: Path, qid: str, proceeded: QLine, words: str, plan: str,
                           date: str, *, locked: bool) -> None:
    d = _dispatch()
    try:
        if _record(root, branch) is not None:
            return  # the controller's row returns it
        if proceeded.phase not in ("brainstorm", "plan", "execute"):
            print(f"q={qid}: the deciding phase is unknown — the steward queues the rework")
            return
        issues = d.issues_of(root, branch)
        if len(issues) != 1:
            print(f"q={qid}: {branch} maps to {len(issues)} issues — the steward queues the rework")
            return
        # flags off: the base match (top-level rows only); armed: a tagged start counts too —
        # the drain's veto check holds it
        queued = d.queue_load(root)
        if (any(d._queue_entry(e).get("branch") == branch or d._effective_branch(root, e) == branch
                for e in queued) if locked else any(e.get("branch") == branch for e in queued)):
            return  # a queued phase returns when it ends
        tier = highest_tier(own_plan_texts(wt, "HEAD", branch) or [])
        # armed (`locked`): the return is marked like every handoff successor — the drain's launch
        # gate and pre-spawn recheck read the veto again, so a later veto replaces it
        mark = ({"launch_id": uuid.uuid4().hex, "_locked": True,
                 "source": {"started": int(time.time()), "phase": proceeded.phase, "worktree": str(wt)}}
                if locked else {})
        d.queue_add(root, issue=next(iter(issues)), phase=proceeded.phase, tier=tier, branch=branch,
                    brief=veto_brief(qid, proceeded.question, words, proceeded.phase, proceeded.option, plan, date),
                    **mark)
        print(f"q={qid}: {proceeded.phase} of {branch} queued again")
    except (OSError, ValueError, SystemExit) as exc:
        print(f"q={qid}: the veto is committed, but the rework could not be queued ({exc}) — "
              "the steward queues it (the tower shows owner-veto-held)")


def highest_tier(texts: list[tuple[str, str]]) -> int | None:
    tiers = [int(m.group(1)) for _rel, text in texts
             for m in re.finditer(r"^tier:\s*([0-3])\b", text, re.MULTILINE)]
    return max(tiers) if tiers else None


def _record_owner(root: Path, qid: str, data: bytes, *, action: str, option: str | None, via: str | None,
                  now: _dt.datetime | None) -> int:
    now = _utc(now)
    if not ID.fullmatch(qid):
        _say(f"{qid!r} is not a question id (10 hex characters)")
        return EXIT_REFUSED
    if via is not None and not _VIA.fullmatch(via):
        _say(f"--via {via!r} must be one lowercase word")
        return EXIT_REFUSED
    words, raw = owner_text(data)
    if words is None:
        _say(f"{raw} — nothing written")
        return EXIT_REFUSED
    try:
        with _owner_record_lock(root):
            return _record_owner_locked(root, qid, words, raw, action, option, via, now)
    except OSError as exc:
        _say(f"the {action} of q={qid} failed: {exc}")
        return EXIT_COMMIT


def _record_owner_locked(root: Path, qid: str, words: str, raw: str, action: str, option: str | None,
                         via: str | None, now: _dt.datetime) -> int:
    found = merged(root, qid)
    if isinstance(found, str):
        _say(f"q={qid} on the integration ref is {found} — nothing written")
        return EXIT_REFUSED
    if found is not None:
        return _w2(root, qid, words, raw, via, now, found, action)
    hits = _local(root, qid)
    if isinstance(hits, str):
        _say(f"q={qid} is {hits} in a local worktree — nothing written")
        return EXIT_REFUSED
    if not hits:
        refs = _elsewhere(root, qid)
        if refs:
            _say(f"q={qid} lives on {', '.join(refs)}, another host's branch — the {action} goes there")
            return EXIT_WAITS
        _say(f"q={qid} not found in any plan here — nothing written")
        return EXIT_REFUSED
    if len(hits) > 1:
        _say(f"q={qid} is ambiguous ({', '.join(f'{h.branch}:{h.rel}' for h in hits)}) — nothing written")
        return EXIT_REFUSED
    return _w1(root, hits[0], qid, words, raw, action, option, via, now)


def _w1(root: Path, hit: Hit, qid: str, words: str, raw: str, action: str, option: str | None, via: str | None,
        now: _dt.datetime) -> int:
    wt, rel = Path(hit.ref), hit.rel
    # the plan is read, parsed and judged only once it is clean: a worker's commit during
    # the wait never leaves a stale line number or a missed owner line (review R1 F6)
    if not _wait_clean(wt, rel):
        # audit problem 4: nothing is kept for later — the owner (or whoever relayed his words)
        # must see that the words did not land and run the same command again
        again = f'owner_questions.py {action} {qid} --text "<the owner\'s words>"' + (
            f" --option {option}" if action == "answer" and option else "") + (f" --via {via}" if via else "")
        _say(f"the {action} of q={qid} was NOT recorded: {rel} in {wt} still had uncommitted edits after "
             f"{DIRTY_WAIT:g} s (the worker commits first). Nothing was written and nothing is kept — "
             f"retry once the worker has committed: {again}")
        return EXIT_DIRTY
    path = wt / rel
    try:
        before = path.read_bytes()
        text = before.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        _say(f"{rel} cannot be read as UTF-8 — nothing written")
        return EXIT_REFUSED
    roles = find(q_lines(text), qid)
    if isinstance(roles, str):
        _say(f"q={qid} is {roles} in {rel} — nothing written")
        return EXIT_REFUSED
    proceeded = roles.get("proceeded")
    # a converted question keeps its id on the resolved line: the proceeded line decides
    waiting = roles.get("waiting") if proceeded is None else None
    head = proceeded or waiting
    if head is None:
        _say(f"q={qid} has no question line in {rel} — nothing written")
        return EXIT_REFUSED
    labels = _labels(text, head.line)
    want = "veto" if action == "veto" else "option"
    if action == "answer":
        option = (option or (proceeded.option if proceeded else "")).upper()
        if proceeded is not None and option != proceeded.option:
            _say(f"q={qid} proceeded on option {proceeded.option}; another option is a veto — use `veto`")
            return EXIT_REFUSED
        if waiting is not None and option not in labels:
            _say(f"q={qid} waits for the owner: `--option` must name one of {', '.join(labels) or 'its options'}")
            return EXIT_REFUSED
    if (existing := roles.get("owner")) is not None:
        if _same(existing, want, option or "", words):
            print(f"q={qid}: this {action} is already recorded")
            return 0
        _say(f"q={qid} already carries another owner record — nothing written")
        return EXIT_OTHER
    if action == "veto" and proceeded is None:
        _say(f"q={qid} waits for the owner: nothing proceeded to veto — answer it with `answer --option`")
        return EXIT_REFUSED
    if waiting is not None and not waiting.open:
        _say(f"q={qid} is already answered in {rel} — nothing written")
        return EXIT_REFUSED
    date = now.strftime("%Y-%m-%d")
    if action == "veto":
        new = [_owner_line_text(date, words, "veto", proceeded.question, qid, late=_late(proceeded, now)),
               f"- DECISION NEEDED {date} rework: owner veto — redo the {proceeded.phase} phase without option "
               f"{proceeded.option}; the owner's words are in the line above — q={qid}"]
    else:
        # the block's items may be gone: the proceeded line still names the label (review R2 F6)
        label = labels.get(option) or (proceeded.label if proceeded is not None and option == proceeded.option
                                       else "")
        new = [_owner_line_text(date, words, "option", head.question, qid, option, label)]
    if waiting is not None:
        lines = text.splitlines(keepends=True)
        idx = waiting.line - 1
        marked = re.sub(r"(DECISION NEEDED\s+\d{4}-\d{2}-\d{2}\s+owner)(\s*:)", rf"\1 (answered {date})\2",
                        lines[idx], count=1)
        if marked == lines[idx]:
            _say(f"q={qid}: the question line in {rel} cannot be marked — nothing written")
            return EXIT_REFUSED
        lines[idx] = marked
        text = "".join(lines)
    try:
        after = append_lines(text, new)
    except ValueError as exc:
        _say(f"{exc} — nothing written")
        return EXIT_REFUSED

    def written(r: dict) -> bool:
        owner = r.get("owner")
        if owner is None or not _same(owner, want, option or "", words):
            return False
        if action == "veto":
            return "rework" in r and bool(r["rework"].open)
        return "waiting" not in r or proceeded is not None or not r["waiting"].open

    if not _reads_back(after, qid, written):
        _say(f"q={qid}: the owner's line does not read back in {rel} (an open fence, a look-alike line?) — "
             "nothing written")
        print("\n".join(new))
        return EXIT_REFUSED
    snapshot = _return_snapshot(root, hit.branch) if action == "veto" else None
    with _veto_lock(root, hit.branch, action):
        # the last word is read under the lock: a plan, branch or worktree that moved while the
        # owner's line was prepared is never overwritten with the stale copy
        if moved := _plan_moved(wt, rel, before, hit.branch):
            _say(f"the {action} of q={qid} was NOT recorded: {moved} while it was prepared — nothing written; "
                 "run it again")
            return EXIT_REFUSED
        committed = _commit_plan(wt, rel, before, after, f"decision: {action} q={qid}", _commit_body(raw, via))
    if not committed:
        print("\n".join(new))
        return EXIT_COMMIT
    print(f"q={qid}: {action} recorded in {hit.branch}:{rel}")
    if action == "veto":
        _enqueue_return(root, hit.branch, wt, qid, proceeded, words, rel, date, snapshot)
    return 0


def _plan_moved(wt: Path, rel: str, before: bytes, branch: str) -> str | None:
    """What changed since the plan was read: the worktree's branch, uncommitted edits to the
    plan, or its bytes. None: unchanged."""
    if _current_branch(wt) != branch:
        return f"{wt} is no longer on {branch}"
    status = _git(wt, "--no-optional-locks", "status", "--porcelain", "-z", "--", rel)
    if status.returncode != 0 or status.stdout.strip(b"\0"):
        return f"{rel} has uncommitted edits"
    try:
        if (wt / rel).read_bytes() != before:
            return f"{rel} changed"
    except OSError as exc:
        return f"{rel} cannot be read ({exc})"
    return None


def _veto_lock(root: Path, branch: str, action: str):
    """U1.3: a veto commits under the branch lock whenever `autopilot.repair` or
    `autopilot.execute_publish` is armed — the lock a launch's last veto recheck and a
    publication's final authorization take. Only around the commit: the return it queues
    afterwards takes the queue lock, which is never taken inside the branch lock."""
    if action != "veto":
        return contextlib.nullcontext()
    d = _dispatch()
    try:
        armed = d.autopilot_flag(root, "repair") or d.autopilot_flag(root, "execute_publish")
    except (Exception, SystemExit):  # noqa: BLE001 — the policy cannot be read: lock anyway (harmless)
        armed = True
    return d._review_slot_lock(root, branch) if armed else contextlib.nullcontext()


def veto(root: Path, qid: str, data: bytes, *, via: str | None = None, now: _dt.datetime | None = None) -> int:
    """The owner vetoes a question that proceeded on the recommendation."""
    return _record_owner(root, qid, data, action="veto", option=None, via=via, now=now)


def answer(root: Path, qid: str, data: bytes, *, option: str | None = None, via: str | None = None,
           now: _dt.datetime | None = None) -> int:
    """The owner confirms a proceeded question or answers a waiting one with `option`."""
    return _record_owner(root, qid, data, action="answer", option=option, via=via, now=now)


def _replace_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
        if mode is not None:
            temporary.chmod(mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _git_failure(result: subprocess.CompletedProcess) -> str:
    detail = (result.stderr or result.stdout).decode(errors="replace").strip()
    return detail[-300:] or f"git exited {result.returncode}"


def _confirmation_git(root: Path, *args: str, index: Path) -> bytes:
    result = _git(root, "--literal-pathspecs", *args, index=index)
    if result.returncode:
        raise OSError(f"git {args[0]} failed: {_git_failure(result)}")
    return result.stdout


def _confirmation_candidate(root: Path, directory: Path, rel: str, record: dict,
                            tip: str, subject: str) -> tuple[str, str]:
    """Build a single-path commit with commit hooks and an explicit parent."""
    index = directory / "candidate-index"
    _confirmation_git(root, "read-tree", tip, index=index)
    _confirmation_git(root, "add", "--", rel, index=index)
    _confirmation_git(root, "update-index", "--chmod=-x", "--", rel, index=index)
    _confirmation_git(root, "hook", "run", "--ignore-missing", "pre-commit", index=index)
    message = directory / "COMMIT_EDITMSG"
    message.write_text(subject + "\n", encoding="utf-8")
    _confirmation_git(root, "hook", "run", "--ignore-missing", "prepare-commit-msg", "--",
                      str(message), "message", index=index)
    _confirmation_git(root, "hook", "run", "--ignore-missing", "commit-msg", "--", str(message), index=index)
    tree = _confirmation_git(root, "write-tree", index=index).decode("ascii").strip()
    changed = _confirmation_git(root, "diff-tree", "--name-only", "--no-renames", "--ignore-submodules=none",
                                "-r", "-z", tip, tree, index=index)
    if changed != os.fsencode(rel) + b"\0":
        raise OSError("the candidate commit does not change just the confirmation record")
    meta = _confirmation_git(root, "ls-tree", "-z", tree, "--", rel, index=index).partition(b"\t")[0].split()
    if len(meta) != 3 or meta[:2] != [b"100644", b"blob"]:
        raise OSError("the candidate confirmation is not a regular file")
    oid = meta[2].decode("ascii")
    content = _confirmation_git(root, "cat-file", "blob", oid, index=index)
    if _hold.valid_confirmation(content, rel) != record:
        raise OSError("the candidate confirmation contents changed while preparing the commit")
    _confirmation_git(root, "diff-files", "--quiet", "--", rel, index=index)
    signing = _git(root, "config", "--bool", "--get", "commit.gpgSign")
    if signing.returncode not in (0, 1):
        raise OSError(f"cannot read commit signing configuration: {_git_failure(signing)}")
    sign = ("-S",) if signing.stdout.strip() == b"true" else ()
    commit = _confirmation_git(root, "commit-tree", tree, "-p", tip, *sign, "-F", str(message), index=index)
    return commit.decode("ascii").strip(), oid


def _confirmation_commit(root: Path, rel: str, record: dict, plan_rel: str, branch: str, tip: str) -> int:
    """Prepare the next index under its Git lock and publish by old-SHA compare-and-swap."""
    path = root / rel
    git_paths = _out(root, "rev-parse", "--git-path", "index", "--git-path", "MERGE_HEAD",
                     "--git-path", "CHERRY_PICK_HEAD", "--git-path", "REVERT_HEAD",
                     "--git-path", "rebase-merge", "--git-path", "rebase-apply", "--git-path", "sequencer")
    if not git_paths:
        raise OSError("cannot locate the worktree index")
    index_name, *operations = git_paths.splitlines()
    index = root / index_name
    index_lock = index.with_name(index.name + ".lock")
    try:
        lock_fd = os.open(index_lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        _say("the Git index is busy. Retry once the worker has committed")
        return EXIT_DIRTY
    os.close(lock_fd)

    def tip_matches() -> bool:
        return _current_branch(root) == branch and _out(root, "rev-parse", "HEAD") == tip

    keep_lock = False
    installed = False
    try:
        if not tip_matches():
            _say("the branch tip moved. Preview and try again")
            return EXIT_DIRTY
        if any((root / p).exists() for p in operations):
            _say("a Git operation is in progress. Retry when it is finished")
            return EXIT_DIRTY
        if not _path_clean(root, plan_rel) or (plan_rel != rel and not _path_clean(root, rel)):
            _say("the plan or confirmation changed. Retry once it is clean")
            return EXIT_DIRTY
        if path.resolve() != path:
            raise ValueError(f"{rel} traverses a symbolic link")
        old_entry = _out(root, "--literal-pathspecs", "ls-tree", tip, "--", rel)
        if old_entry is None:
            raise OSError(f"cannot read the previous confirmation entry at {tip[:12]}")
        previous = path.read_bytes() if path.exists() else None
        previous_mode = stat.S_IMODE(path.stat().st_mode) if previous is not None else None
        if (previous is not None) != bool(old_entry):
            _say(f"{rel} changed in the worktree. Retry once it is clean")
            return EXIT_DIRTY
        old = _hold.valid_confirmation(previous, rel) if previous is not None else None
        if (old is not None and old_entry.startswith("100644 blob ")
                and {k: v for k, v in old.items() if k != "confirmed_at"}
                == {k: v for k, v in record.items() if k != "confirmed_at"}):
            print(f"{record['work']}: this confirmation is already recorded")
            return 0
        kind = "missing plan review pin" if "pin_head" in record else "owner examples"
        subject = f"decision: confirm {kind} for {record['work']}"
        with tempfile.TemporaryDirectory(dir=index.parent, prefix="owner-confirm-") as temporary:
            directory = Path(temporary)
            isolated = directory / "next-index"
            shutil.copyfile(index, isolated)
            _replace_bytes(path, (json.dumps(record, indent=2) + "\n").encode("utf-8"))
            published = False
            try:
                candidate, oid = _confirmation_candidate(root, directory, rel, record, tip, subject)
                _confirmation_git(root, "update-index", "--add", "--cacheinfo", "100644", oid, rel, index=isolated)
                os.replace(isolated, index_lock)
                if not tip_matches():
                    _say("the branch tip moved. Preview and try again")
                    return EXIT_DIRTY
                if "pin_head" in record:
                    _missing_pin_at(root, tip, record["work"], record["pin_head"])
                ref = f"refs/heads/{branch}"
                result = _git(root, "update-ref", "-m", subject, ref, candidate, tip)
                if result.returncode and _out(root, "rev-parse", "--verify", ref) != candidate:
                    raise OSError(f"cannot publish confirmation: {_git_failure(result)}")
                published = True
                try:
                    os.replace(index_lock, index)
                except OSError as exc:
                    keep_lock = True
                    _say(f"confirmation {candidate} was committed, but Git could not install its index ({exc}). "
                         f"The original index is unchanged and the prepared index is at {index_lock}")
                    return EXIT_COMMIT
                installed = True
            except OSError:
                if not tip_matches():
                    _say("the branch tip moved. Preview and try again")
                    return EXIT_DIRTY
                raise
            finally:
                if not published:
                    if previous is None:
                        path.unlink(missing_ok=True)
                    else:
                        _replace_bytes(path, previous, mode=previous_mode)
    finally:
        if not (installed or keep_lock):
            index_lock.unlink()
    _git(root, "hook", "run", "--ignore-missing", "post-commit")
    print(f"{record['work']}: confirmation committed in {rel}")
    return 0


def _confirm_at_tip(root: Path, work: str, risk: str | None, digest: str | None,
                    via: str | None) -> int:
    branch = _current_branch(root)
    tip = _out(root, "rev-parse", "--verify", "HEAD^{commit}")
    if tip is None or (digest is not None and branch is None):
        raise ValueError("a branch with a committed plan is required")
    plan = _hold.find_plan(root, tip, work)
    rel = _hold.record_path(plan.work)
    if digest is not None:
        if not _wait_clean(root, plan.rel) or not _wait_clean(root, rel):
            _say(f"the confirmation of {plan.work} was NOT recorded. Retry once the plan and record are clean")
            return EXIT_DIRTY
        latest = _out(root, "rev-parse", "--verify", "HEAD^{commit}")
        if latest is None or _current_branch(root) != branch:
            _say("the branch tip moved. Preview and try again")
            return EXIT_DIRTY
        if latest != tip:
            try:
                current = _hold.find_plan(root, latest, work)
            except ValueError as exc:
                _say(f"the branch tip moved: {exc}. Preview and try again")
                return EXIT_DIRTY
            if (current.rel, current.work) != (plan.rel, plan.work):
                _say("the plan moved. Preview and try again")
                return EXIT_DIRTY
            plan, tip = current, latest
    if not plan.valid_examples:
        raise ValueError(f"{plan.rel} needs two or three distinct, well-formed owner examples")
    if not plan.valid_risk or plan.risk == "unset":
        raise ValueError(f"{plan.rel} needs one valid risk declaration")
    if risk is not None and risk != plan.risk:
        raise ValueError(f"the plan declares {plan.risk} risk. Change the plan risk before confirming {risk}")
    if digest is None:
        print(f"work: {plan.work}\nrisk: {plan.risk}")
        print(*plan.examples, f"digest: {plan.digest}", sep="\n")
        return 0
    if digest != plan.digest:
        raise ValueError(f"the digest has changed for {plan.work}. Preview and try again")
    record = {"work": plan.work, "issue": plan.issue, "risk": plan.risk, "digest": plan.digest,
              "confirmed_at": _utc(None).isoformat(timespec="seconds"), "via": via or "cli"}
    if risk is not None:
        record["risk_override"] = True
    return _confirmation_commit(root, rel, record, plan.rel, branch, tip)


def _missing_pin_at(root: Path, tip: str, work: str, head: str) -> _hold.MissingPin:
    base = integration_ref(root)
    if base is None:
        raise ValueError("the integration ref is unavailable")
    return _hold.missing_pin(root, tip, base, work, head)


def _confirm_missing_pin_at_tip(root: Path, work: str, head: str, digest: str | None,
                                via: str | None) -> int:
    branch = _current_branch(root)
    tip = _out(root, "rev-parse", "--verify", "HEAD^{commit}")
    if tip is None or (digest is not None and branch is None):
        raise ValueError("a committed branch is required")
    pin = _missing_pin_at(root, tip, work, head)
    expected = _hold.missing_pin_digest(work, head)
    if digest is None:
        print(f"work: {work}\nhead: {head}\nround: {pin.round}\ndigest: {expected}")
        return 0
    if digest != expected:
        raise ValueError(f"the missing-pin digest does not match {work} at {head}. Preview and try again")
    rel = _hold.missing_pin_record_path(work, head)
    if not _wait_clean(root, rel):
        _say("the missing-pin confirmation was NOT recorded. Retry once its record is clean")
        return EXIT_DIRTY
    record = {"work": work, "pin_head": head, "digest": digest,
              "confirmed_at": _utc(None).isoformat(timespec="seconds"), "via": via or "cli"}
    return _confirmation_commit(root, rel, record, rel, branch, tip)


def confirm(root: Path, work: str, *, risk: str | None = None, digest: str | None = None,
            via: str | None = None, missing_pin: str | None = None) -> int:
    """Preview or record an owner confirmation at the committed branch tip."""
    try:
        root = root.resolve()
        if via is not None and not _VIA.fullmatch(via):
            raise ValueError(f"--via {via!r} must be one lowercase word")
        if missing_pin is not None and risk is not None:
            raise ValueError("--missing-pin cannot be combined with --risk")

        def at_tip():
            if missing_pin is not None:
                return _confirm_missing_pin_at_tip(root, work, missing_pin, digest, via)
            return _confirm_at_tip(root, work, risk, digest, via)

        if digest is None:
            return at_tip()
        with _owner_record_lock(root):
            return at_tip()
    except ValueError as exc:
        _say(f"confirmation refused: {exc}")
        return EXIT_REFUSED
    except (OSError, _review.GitReadError) as exc:
        _say(f"confirmation failed: {exc}")
        return EXIT_COMMIT


# --- T5: the controller's facts and effects (dispatch's rows call these with itself) -------------

PHASES = ("brainstorm", "plan", "execute")
_STAGE = {"brainstorm": 0, "plan": 1, "execute": 3, "review": 4}  # a plan review: 2
_CONTROLLER_SUBJECT = re.compile(r"^decision: controller-proceeded q=([0-9a-f]{10})$")


class Veto(NamedTuple):
    id: str
    plan: str
    phase: str
    option: str
    question: str
    words: str
    date: str


class VetoState(NamedTuple):
    target: str
    vetoes: tuple[Veto, ...]
    rework: bool    # this session is the rework session of the target phase
    ended: bool


class ProceedState(NamedTuple):
    kind: str       # convert | resume
    id: str
    plan: str = ""
    line: str = ""
    block: Block | None = None
    date: str = ""


class AnswerState(NamedTuple):
    id: str
    plan: str
    option: str
    label: str
    answer_sha: str
    blocked_id: tuple


def _worktree_head(rec: dict, d) -> tuple[Path, str] | bool | str:
    """(worktree, HEAD) of a record, False without a worktree directory (no git call), an
    unborn or empty HEAD; a string (unknown) when git fails."""
    wt = rec.get("worktree")
    if not isinstance(wt, str) or not wt or not Path(wt).is_dir():
        return False
    r = d._git(Path(wt), "rev-parse", "--verify", "--quiet", "HEAD")
    head = (r.stdout or "").strip()
    if not head and r.returncode in (0, 1):
        return False
    if r.returncode != 0 or not _review.GIT_SHA.fullmatch(head):
        return f"git cannot read HEAD of {wt} ({(r.stderr or '').strip()[:200] or r.returncode})"
    return Path(wt), head


# Exhaustive prefilters (review R1, deviation 3): a fixed string that every line the parser
# reads must contain, searched in every file under the plan homes at the same tree — a
# superset of `own_plan_texts`' files, read as raw bytes. A miss proves the parser would find
# nothing; a hit always goes on to the parser. Every Q line ends in ` — q=<id>` (`_TAIL`, once
# trailing whitespace is stripped), so it contains Q_MARK; every `DECISION_NEEDED` match
# contains NEED_MARK. Without a Q line, a project that never asks keeps today's rows even
# where git cannot tell its own plans.
Q_MARK = " q="
NEED_MARK = "DECISION NEEDED"


def _grep(d, wt: Path, head: str, fixed: str) -> bool | str:
    r = d._git(wt, "grep", "-q", "-F", "-e", fixed, head, "--", *PLAN_HOMES)
    if r.returncode in (0, 1):
        return r.returncode == 0
    return f"git grep failed in {wt} ({(r.stderr or '').strip()[:200] or r.returncode})"


def ended(root: Path, rec: dict, rep: dict | None, d) -> bool:
    """The session is over: its phase ended, its process is gone, or it parked `blocked`."""
    return (d.phase_over(root, rec, rep, local=True) is True or rec.get("state") in ("gone", "dead")
            or (rep or {}).get("state") == "blocked")


def rework_ended(root: Path, rec: dict, rep: dict | None, d) -> bool:
    """A rework session is over once it ended, and also once an `execute` rework reports
    `pushed` (review R3 A1): its own report is enough, git-local, no network — a missing or
    stale tracking ref must never send it on to `execute.pushed` past the open rework line."""
    return ended(root, rec, rep, d) or (rec.get("phase") == "execute" and (rep or {}).get("state") == "pushed")


def rework_session(wt: Path, rec: dict, branch: str, ids, d) -> bool | str:
    """L-Q1's tree check: is `rec` the rework session of these vetoes — did the branch's own
    plans at its `start_head` already hold each open rework line? A record without a
    start is none; a malformed or unreadable start is unknown (a string)."""
    start = rec.get("start_head")
    if start is None:
        return False
    if not isinstance(start, str) or not _review.GIT_SHA.fullmatch(start):
        return f"the record's start_head {start!r} is malformed"
    then = own_plan_texts(wt, start, branch, d)
    if then is None:
        return f"the own plans of {branch} at its start {start[:12]} cannot be read"
    opened = {ln.id for _rel, t in then for ln in q_lines(t) if ln.role == "rework" and ln.open}
    return all(i in opened for i in ids)


def veto_state(root: Path, rec: dict, rep: dict | None, d) -> VetoState | bool | str:
    """The open owner vetoes of a record's own plans at its worktree's HEAD (False: none)."""
    got = _worktree_head(rec, d)
    if not isinstance(got, tuple):
        return got
    wt, head = got
    hit = _grep(d, wt, head, Q_MARK)
    if hit is not True:
        return hit
    branch = rec["branch"]
    texts = own_plan_texts(wt, head, branch, d)
    if texts is None:
        return f"the own plans of {branch} at {head[:12]} cannot be read"
    vetoes: list[Veto] = []
    for rel, text in texts:
        lines = q_lines(text)
        if any(ln.role == "malformed" for ln in lines):
            return f"a malformed Q line in {rel}"
        for rw in (ln for ln in lines if ln.role == "rework" and ln.open):
            roles = find(lines, rw.id)
            if isinstance(roles, str):
                return f"q={rw.id} is {roles} in {rel}"
            owner, proceeded = roles.get("owner"), roles.get("proceeded")
            if owner is None or owner.action != "veto" or proceeded is None:
                return f"q={rw.id}: a rework line without its owner veto and proceeded line in {rel}"
            if rw.phase not in PHASES:
                return f"q={rw.id}: the deciding phase `{rw.phase}` is not brainstorm, plan or execute"
            vetoes.append(Veto(rw.id, rel, rw.phase, rw.option, proceeded.question, owner.words, rw.date))
    if not vetoes:
        return False
    if d._chain_issue(rec) is None:
        return "an open owner veto on a record without an issue"
    live = []
    for v in vetoes:
        state = merged(root, v.id)
        if isinstance(state, str):
            return f"q={v.id}: the integration ref is {state}"
        if state is None:
            live.append(v)  # merged: the steward reruns `veto` (the tower's owner-veto-raced)
    if not live:
        return False
    target = min((v.phase for v in live), key=PHASES.index)
    mine = tuple(v for v in live if v.phase == target)
    # a return never moves a session forward (review R1 A5): a session before the vetoed
    # phase (a plan review sits between plan and execute) runs its own row, gates included;
    # the next session of that phase starts with the rework line open — the rework session
    stage = 2 if rec.get("phase") == "review" and rec.get("plan_review") else _STAGE.get(rec.get("phase"))
    if stage is None:
        return f"the record's phase {rec.get('phase')!r} is not one a veto can return from"
    if stage < _STAGE[target]:
        return False
    start = rec.get("start_head")
    if start is not None and (not isinstance(start, str) or not _review.GIT_SHA.fullmatch(start)):
        return f"the record's start_head {start!r} is malformed"
    rework = rework_session(wt, rec, branch, [v.id for v in mine], d) if rec.get("phase") == target else False
    if isinstance(rework, str):
        return rework
    return VetoState(target, mine, rework, rework_ended(root, rec, rep, d) if rework else ended(root, rec, rep, d))


def veto_fact(root: Path, rec: dict, rep: dict | None, d) -> bool | str:
    state = veto_state(root, rec, rep, d)
    if isinstance(state, VetoState):
        return not state.rework or state.ended
    return state


def return_brief(vetoes: tuple[Veto, ...]) -> str:
    briefs = [veto_brief(v.id, v.question, v.words, v.phase, v.option, v.plan, v.date) for v in vetoes]
    brief = " ".join(briefs)
    if len(brief) > MAX_TEXT:
        brief = " ".join(f"Owner veto q={v.id}: the owner's words are in {v.plan}, line q={v.id}." for v in vetoes)
        brief += f" Redo the {vetoes[0].phase} phase without the vetoed options; mark each rework line answered."
    return brief[:MAX_TEXT]


def _requeue(ctx, d, phase: str, brief: str, bind: dict | None = None) -> dict | None:
    """Stop the session and queue `phase`. A queue failure after the stop returns
    {phase, why, command}: the controller holds the handoff until the successor exists."""
    rec, branch = ctx.record, ctx.record["branch"]
    if d.autopilot_flag(ctx.root, "repair"):
        return _requeue_handoff(ctx, d, phase, brief, bind)
    with d._strict_record_reads():
        rc = d.stop(ctx.root, branch, force=False, keep_report=True)
    if rc != 0:
        print(f"dispatch: {branch} — the session could not be stopped (exit {rc}); nothing queued, "
              "retried next tick", file=sys.stderr)
        return
    tier = rec.get("tier")
    if tier is None and ctx.worktree is not None:
        tier = highest_tier(own_plan_texts(ctx.worktree, "HEAD", branch, d) or [])
    try:
        d.queue_add(ctx.root, issue=ctx.issue, phase=phase, tier=tier, branch=branch, plan_review=False,
                    brief=brief, cls=rec.get("cls"), harness=d.carried_harness(rec, phase),
                    **d.carry_successor(rec, {}))  # stream C: the record's carry (the handoff step adds it too)
    except (OSError, SystemExit) as exc:
        command = (f"dispatch.py queue add --issue {ctx.issue} --phase {phase}"
                   + (f" --tier {tier}" if tier is not None else "") + f" --branch {branch} --brief "
                   f"{json.dumps(brief, ensure_ascii=False)}")
        print(f"dispatch: {branch} stopped, but {phase} could not be queued ({exc}) — queue it by hand: "
              f"{command}", file=sys.stderr)
        return {"phase": phase, "why": str(exc), "command": command}
    print(f"dispatch: {branch} — {phase} queued again ({brief[:120]})")
    return None


def _requeue_handoff(ctx, d, phase: str, brief: str, bind: dict | None = None) -> None:
    """U1.2 (`autopilot.repair`): the same successor through dispatch's one handoff step —
    queued and the session retired in one critical section, or nothing changes."""
    rec, branch = ctx.record, ctx.record["branch"]
    tier = rec.get("tier")
    if tier is None and ctx.worktree is not None:
        tier = highest_tier(own_plan_texts(ctx.worktree, "HEAD", branch, d) or [])
    try:
        d.handoff_step(ctx.root, rec, {"issue": ctx.issue, "phase": phase, "tier": tier, "branch": branch,
                                  "plan_review": False, "brief": brief, "cls": rec.get("cls"),
                                  "harness": d.carried_harness(rec, phase)}, bind=bind)
    except d.HandoffRefused as exc:
        print(f"dispatch: {branch} — {exc}; retried next tick", file=sys.stderr)
        return None
    print(f"dispatch: {branch} — {phase} queued again ({brief[:120]})")
    return None


def veto_return(ctx, d) -> dict | None:
    """`owner-veto.return`: stop the ended session, queue the deciding phase with the owner's words."""
    state = veto_state(ctx.root, ctx.record, ctx.report, d)
    if not isinstance(state, VetoState) or state.rework or not state.ended:
        print(f"dispatch: {ctx.record['branch']} — the owner veto changed under the tick; retried next tick",
              file=sys.stderr)
        return
    return _requeue(ctx, d, state.target, return_brief(state.vetoes))


def worker_wrote(rec: dict, rep: dict | None) -> bool:
    """Audit problem 5: is this `blocked` positively the session's own worker's? A dispatched
    worker reports from its own checkout (`report.py` records the `branch` it ran on) in the
    phase dispatch exported (`PROCESS_PHASE`). A steward's hold — `report.py blocked --class other --worker
    <b>` from its own checkout, or `--by steward` anywhere — and a line that cannot say (legacy,
    another phase) are not: the controller never converts against the steward."""
    return (isinstance(rep, dict) and rep.get("by") != "steward"
            and isinstance(rep.get("branch"), str) and rep.get("branch") == rec.get("branch")
            and isinstance(rep.get("phase"), str) and rep.get("phase") == rec.get("phase"))


def newest_block(root: Path, branch: str, identity: tuple, d) -> dict | bool | str:
    """A positive unique newest line, over the ordered local and fetched reports."""
    import tower

    try:
        rows = [r for r in d._report.read_reports(root, remote=True, strict=True) if r["worker"] == branch]
    except d._report.ReportReadError as exc:
        return f"reports unreadable ({exc})"
    if not rows:
        return False
    # Legacy rows without epoch cannot prove the ordering of a firm intervention.
    if any(not r.get("epoch") for r in rows):
        return "a branch report has no epoch"
    newest = max(int(r["epoch"]) for r in rows)
    tied = [r for r in rows if int(r["epoch"]) == newest]
    if len(tied) != 1:
        return False
    [line] = tied
    return line if (line["state"] == "blocked" and line.get("by") != "steward"
                    and tower.report_identity(line) == identity) else False


def answer_state(root: Path, rec: dict, rep: dict | None, d, *, checked_report: bool = False
                 ) -> AnswerState | bool | str:
    """The pinned waiting question became an owner option in HEAD's sole parent step."""
    import tower

    if (not worker_wrote(rec, rep) or rep.get("state") != "blocked"
            or d._report.blocked_class(rep) != "decision" or rep.get("class_given") is not None):
        return False
    if d.session_report(rec, [rep]) is None:
        return False
    qid, pinned = rep.get("question"), rep.get("head")
    if (not isinstance(qid, str) or not ID.fullmatch(qid)
            or not isinstance(pinned, str) or not _review.GIT_SHA.fullmatch(pinned)):
        return False
    if rec.get("phase") not in PHASES or any(rec.get(k) for k in ("quick", "warm", "fix_round", "plan_review", "lens")):
        return False
    try:
        return _answer_state(root, rec, rep, d, qid, pinned, tower.report_identity(rep), checked_report)
    except (_review.GitReadError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return str(exc)


def _answer_state(root, rec, rep, d, qid, pinned, identity, checked_report) -> AnswerState | bool | str:
    got = _worktree_head(rec, d)
    if not isinstance(got, tuple):
        return got
    wt, head = got
    branch = rec["branch"]
    if d._out(wt, "symbolic-ref", "HEAD") != f"refs/heads/{branch}":
        return "the waiting session's checkout branch cannot be verified"
    subject = d._git(wt, "log", "-1", "--format=%s", head)
    if subject.returncode != 0 or subject.stderr:
        return f"the subject at {head[:12]} cannot be read"
    if subject.stdout.strip() != f"decision: answer q={qid}":
        return False
    if not _review._history_unaltered(wt):
        return "shallow or altered history"
    parents = d._git(wt, "rev-list", "--parents", "-n", "1", head)
    if parents.returncode != 0 or parents.stderr:
        return f"the parents of {head[:12]} cannot be read"
    if parents.stdout.split() != [head, pinned]:
        return False
    start = rec.get("start_head")
    if not isinstance(start, str) or not _review.GIT_SHA.fullmatch(start):
        return f"the record's start_head {start!r} is malformed"
    if head == start:
        return False
    before = own_plan_texts(wt, pinned, branch, d)
    after = own_plan_texts(wt, head, branch, d)
    if before is None or after is None:
        return f"the own plans of {branch} cannot be read"

    matched = []
    for plans in (before, after):
        hits = []
        for rel, text in plans:
            lines = q_lines(text)
            if any(line.role == "malformed" for line in lines):
                return f"a malformed Q line in {rel}"
            roles = find(lines, qid)
            if isinstance(roles, str):
                return f"q={qid} is {roles} in {rel}"
            if roles:
                hits.append((rel, roles))
        if len(hits) != 1:
            return False
        matched.append(hits[0])
    (old_rel, old), (rel, new) = matched
    waiting, answered, owner = old.get("waiting"), new.get("waiting"), new.get("owner")
    if (old_rel != rel or waiting is None or waiting.open is not True or "owner" in old or "proceeded" in old
            or answered is None or answered.open is not False or owner is None or owner.action != "option"
            or "proceeded" in new or waiting.question != answered.question or owner.question != answered.question):
        return False
    if any(_review.open_questions(text) for _, text in after):
        return False
    if d._chain_issue(rec) is None:
        return "an answered question on a record without an issue"
    if not checked_report:
        newest = newest_block(root, branch, identity, d)
        if not isinstance(newest, dict):
            return newest
        if newest != rep:
            return False
    return AnswerState(qid, rel, owner.option, owner.label, head, identity)


def answer_brief(state: AnswerState, phase: str) -> str:
    return (f"Owner answered q={state.id}: option {state.option} ({state.label}); the owner's words are "
            f"in {state.plan}, line q={state.id}. Continue the {phase} phase with it.")[:MAX_TEXT]


def answer_resume(ctx, d) -> None:
    """Queue an ended local session's phase through the locked, conflict-checked queue path."""
    rec = ctx.record
    branch, phase = rec["branch"], rec["phase"]
    state = ctx.answer
    if not isinstance(state, AnswerState):
        print(f"dispatch: {branch} — owner answer changed under the tick — retried next tick", file=sys.stderr)
        return
    resume = {"answer": state.answer_sha, "blocked": list(state.blocked_id), "q": state.id}

    def recheck() -> str | None:
        with d._strict_record_reads():
            loaded = d._load_record(ctx.root, branch)
        if not loaded or not d._chain_identity_matches(rec, loaded[1], remote=False):
            return "waiting session changed"
        current = d._probe_liveness(dict(loaded[1]))
        if current.get("state") not in ("gone", "dead"):
            return "waiting session has not positively ended"
        if answer_state(ctx.root, current, ctx.report, d) != state:
            return "owner answer or blocked report changed"
        return None

    if d.autopilot_flag(ctx.root, "repair"):
        # U1.2: through the handoff step, which keeps the ended source (the resume reads it)
        try:
            d.handoff_step(ctx.root, rec, {"issue": ctx.issue, "phase": phase, "tier": rec.get("tier"),
                                      "branch": branch, "brief": answer_brief(state, phase),
                                      "cls": rec.get("cls"), "track": rec.get("track"),
                                      "harness": d.carried_harness(rec, phase), "resume": resume,
                                      "resume_check": recheck}, retire=False)
        except d.HandoffRefused as exc:
            print(f"dispatch: {branch} — owner answer not queued: {exc} (the steward decides)", file=sys.stderr)
            return
        print(f"dispatch: {branch} — owner answer q={state.id}; {phase} queued again")
        return
    try:
        added = d.queue_add(ctx.root, issue=ctx.issue, phase=phase, tier=rec.get("tier"), branch=branch,
                            brief=answer_brief(state, phase), cls=rec.get("cls"), track=rec.get("track"),
                            harness=d.carried_harness(rec, phase), resume=resume, resume_check=recheck,
                            **d.carry_successor(rec, {}))
        if not added:
            return  # the same answer is already queued; the drain still verifies it
        if not any(row.get("resume") == resume and row.get("branch") == branch for row in d.queue_load(ctx.root)):
            raise ValueError("the resume entry could not be verified")
    except (OSError, ValueError, SystemExit) as exc:
        print(f"dispatch: {branch} — owner answer not queued: {exc} (the steward decides)", file=sys.stderr)
        return
    print(f"dispatch: {branch} — owner answer q={state.id}; {phase} queued again")


def proceed_state(root: Path, rec: dict, rep: dict | None, d) -> ProceedState | bool | str:
    """A parked worker whose only open question is one reversible owner question in the
    owner's form (or a conversion already committed and not yet resumed). Only the worker's
    own `blocked` is taken (`worker_wrote`): a steward's hold keeps today's route."""
    if not worker_wrote(rec, rep):
        return False
    got = _worktree_head(rec, d)
    if not isinstance(got, tuple):
        return got
    wt, head = got
    if rec.get("phase") not in PHASES:
        return False
    branch = rec["branch"]
    subject = _CONTROLLER_SUBJECT.match(d._out(wt, "log", "-1", "--format=%s", head) or "")
    start = rec.get("start_head")
    if subject is not None and start is not None and (not isinstance(start, str)
                                                      or not _review.GIT_SHA.fullmatch(start)):
        return f"the record's start_head {start!r} is malformed"  # review R2 F3, as `veto_state`
    resumed = subject is not None and head != start
    if not resumed:
        hit = _grep(d, wt, head, NEED_MARK)
        if hit is not True:
            return hit
    texts = own_plan_texts(wt, head, branch, d)
    if texts is None:
        return f"the own plans of {branch} at {head[:12]} cannot be read"
    opened = [(rel, text, m) for rel, text in texts for m in _review.open_questions(text)]
    if not opened:
        if resumed and d._chain_issue(rec) is None:
            return "a converted owner question on a record without an issue"
        return ProceedState("resume", subject.group(1)) if resumed else False
    if len(opened) != 1:
        return False
    rel, text, m = opened[0]
    # the question's own line (the pattern's `^\s*` may start on a blank line above it)
    lines = text.splitlines()
    at = text.count("\n", 0, m.start(1))
    line = lines[at] if at < len(lines) else ""
    # fail closed (L-Q12): only the owner form exactly as `ask` and tower.md write it is
    # converted — another spelling (`Owner:`, `**DECISION NEEDED**`) keeps today's route
    if (m.group(2) or "").strip() != "owner" or _CONVERTIBLE.match(line) is None:
        return False
    rest = m.group(3)
    tail = _TAIL.search(rest)
    question = rest[:tail.start()] if tail else rest
    block = parse_block("\n".join([f"- DECISION NEEDED {m.group(1)} owner: {question}",
                                   *_items_after(text, at + 1)]))
    if isinstance(block, str):
        return False
    fork = d._integration_base(wt, head)
    try:
        policy = d.load_policy(root)  # the project's policy, never the branch's copy (review R3 A2)
    except SystemExit as exc:
        return f"the policy cannot be read ({exc})"
    if classify(block, changed_paths(wt, fork) if fork else None, policy)[0] != "reversible":
        return False
    if d._chain_issue(rec) is None:
        return "a reversible owner question on a record without an issue"
    qid = tail.group(1) if tail else question_id(branch, rel, m.group(1), question)
    # the proceeded line needs a `## Decisions` section outside a fence (review R2 F4): without
    # one the conversion could never be written — unknown, the controller holds, never a retry loop
    shown = d._git(wt, "show", f"{head}:{rel}")
    if shown.returncode != 0 or decisions_end(shown.stdout or "") is None:
        return f"q={qid}: {rel} has no `## Decisions` section outside a fence for the proceeded line"
    return ProceedState("convert", qid, rel, line, block, m.group(1))


def proceed_fact(root: Path, rec: dict, rep: dict | None, d) -> bool | str:
    state = proceed_state(root, rec, rep, d)
    return True if isinstance(state, ProceedState) else state


def proceed_brief(qid: str, option: str, phase: str) -> str:
    return f"Owner question q={qid} proceeded on recommendation {option}; continue the {phase} phase with it."


def proceed_resume(ctx, d, *, now: _dt.datetime | None = None) -> dict | None:
    """`owner-proceed.blocked`: convert the question, stop the parked session, queue the same phase."""
    rec, branch = ctx.record, ctx.record["branch"]
    state = proceed_state(ctx.root, rec, ctx.report, d)
    if not isinstance(state, ProceedState):
        print(f"dispatch: {branch} — the owner question changed under the tick; retried next tick", file=sys.stderr)
        return
    phase = rec["phase"]
    if state.kind == "convert":
        option = convert(ctx.worktree, state, phase, d, now=now, root=ctx.root)
        if option is None:
            print(f"dispatch: {branch} — owner-proceed [steward]: the conversion of q={state.id} could not be "
                  "committed; the plan is restored", file=sys.stderr)
            return
    else:
        option = _proceeded_option(ctx.worktree, state.id, branch, d)
    # U1.2: the successor is bound to the exact block it resolves — that report's identity and
    # the conversion commit (the worktree's HEAD now); the launch gate holds on any other report
    head = d._out(ctx.worktree, "rev-parse", "HEAD") if ctx.worktree is not None else ""
    bind = {"report": d.report_identity(ctx.report), "commit": head} if head and ctx.report else None
    return _requeue(ctx, d, phase, proceed_brief(state.id, option, phase), bind)


def _proceeded_option(wt: Path, qid: str, branch: str, d) -> str:
    for _rel, text in own_plan_texts(wt, "HEAD", branch, d) or []:
        found = find(q_lines(text), qid)
        if isinstance(found, dict) and "proceeded" in found:
            return found["proceeded"].option
    return "?"


def convert(wt: Path, state: ProceedState, phase: str, d, *, root: Path,
            now: _dt.datetime | None = None) -> str | None:
    """Write the proceeded line, mark the question resolved, commit only the plan."""
    now = _utc(now)
    path = wt / state.plan
    before = path.read_bytes()
    text = before.decode("utf-8", "strict")
    lines = text.splitlines(keepends=True)
    rows = {n for n, _ln in fenced_lines(text)[0]}
    idx = [i for i, ln in enumerate(lines) if i + 1 in rows and ln.rstrip("\r\n") == state.line]
    if len(idx) != 1:
        return None
    marked = re.sub(r"(DECISION NEEDED\s+\d{4}-\d{2}-\d{2}\s+owner)(\s*:)",
                    r"\1 (resolved → proceeded-on-recommendation)\2", lines[idx[0]], count=1)
    if marked == lines[idx[0]]:
        return None
    opened = len(_review.open_questions(text))
    lines[idx[0]] = marked
    block = state.block
    until = (now + _dt.timedelta(hours=veto_hours(d.load_policy(root)))).strftime(STAMP)
    date = now.strftime("%Y-%m-%d")
    head = (f"- DECISION {date} proceeded-on-recommendation (veto until {until}, phase {phase}): option "
            f"{block.recommendation} ({block.option(block.recommendation).label}) — {block.question} — q={state.id}")
    try:
        after = append_lines("".join(lines), [head, *block.items])
    except ValueError:
        return None
    # read back: one proceeded line for the id, and the question no longer open
    if (not _reads_back(after, state.id, lambda r: "proceeded" in r)
            or len(_review.open_questions(after)) != opened - 1):
        return None
    if not _commit_plan(wt, state.plan, before, after, f"decision: controller-proceeded q={state.id}"):
        return None
    return block.recommendation


# --- T6: the tower's `vetoable` section -------------------------------------------------------------

def _row_state(roles: dict | str, now: _dt.datetime, *, owner: QLine | None = None) -> str:
    if isinstance(roles, str):
        return "unknown"
    owner = owner if owner is not None else roles.get("owner")
    if owner is not None:
        return "vetoed" if owner.action == "veto" else "confirmed"
    try:
        until = _dt.datetime.strptime(roles["proceeded"].until, STAMP).replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        return "unknown"
    return "open" if now < until else "closed"


def _row(qid: str, rel: str, branch: str, text: str, roles: dict | str, merged_: bool | None, state: str) -> dict:
    proceeded = roles.get("proceeded") if isinstance(roles, dict) else None
    items = block_after(fenced_lines(text)[0], proceeded.line) if proceeded else BlockItems("", (), "")
    commands = [f'veto {qid} --text "<the owner\'s words>"']
    if merged_ is False:
        commands.append(f'answer {qid} --text "<the owner\'s words>"')
    return {"id": qid, "plan": rel, "branch": branch, "question": proceeded.question if proceeded else "",
            "frame": items.frame, "options": [o._asdict() for o in items.options],
            "recommendation": items.recommendation, "chosen": proceeded.option if proceeded else "",
            "until": proceeded.until if proceeded else "", "merged": merged_, "state": state,
            "commands": commands, "flags": []}


def _unknown_row(branch: str, why: str) -> dict:
    """A source that cannot be read is a row in `unknown`, never a silent gap."""
    return {"id": "", "plan": "", "branch": branch, "question": "", "frame": "", "options": [],
            "recommendation": "", "chosen": "", "until": "", "merged": None, "state": "unknown",
            "commands": [], "flags": [{"kind": "vetoable-error", "severity": "medium", "branch": branch,
                                       "what": why, "because": "a decision there may still be open"}]}


def _proceeded_ids(texts: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    return [(ln.id, rel, text) for rel, text in texts for ln in q_lines(text) if ln.role == "proceeded"]


REWORK_ENDED = "the rework session ended with the line open"


def held_why(root: Path, rec: dict | None, rework: QLine, d, reports: list[dict]) -> str:
    """Why nothing returns a vetoed phase — "" when the controller acts on its own (audit
    problem 3): a live rework session takes it, any other session of a known local record is
    returned by `owner-veto.return` once it ended, and a session before the vetoed phase runs
    its own row (the next session of that phase is the rework session)."""
    if rec is None:
        return "no dispatch record"
    if rec.get("state") not in ("live", "gone", "dead"):
        return f"its record is {rec.get('state') or 'unknown'}"
    state = veto_state(root, rec, d.session_report(rec, reports), d)
    if isinstance(state, VetoState):
        return REWORK_ENDED if state.rework and state.ended else ""
    if state is False:
        stage = 2 if rec.get("phase") == "review" and rec.get("plan_review") else _STAGE.get(rec.get("phase"))
        if stage is not None and rework.phase in _STAGE and stage < _STAGE[rework.phase]:
            return ""
        return "the controller does not see the veto on this record"
    return f"unknown: {state}"


def held_command(root: Path, branch: str, wt: Path, texts: list[tuple[str, str]], phase: str,
                 rec: dict | None, d, *, ended: bool) -> tuple[str, str]:
    """(command, instruction) that returns a held veto as the controller would (`_requeue`):
    the issue, phase, tier, class and harness, and the controller's brief with the owner's
    words of every open veto of that phase on the branch (review F2). `dispatch.py stop` is
    chained in only for a local session that positively ended (`ended`); a remote, unknown or
    possibly live session gets the queue line alone with an instruction first (review F1) —
    its record is what keeps a second session from starting on the branch."""
    import shlex  # noqa: PLC0415
    vetoes, text = [], ""
    for rel, body in texts:
        lines = q_lines(body)
        for rw in (ln for ln in lines if ln.role == "rework" and ln.open and ln.phase == phase):
            roles = find(lines, rw.id)
            if not isinstance(roles, dict):
                continue
            owner, proceeded = roles.get("owner"), roles.get("proceeded")
            vetoes.append(Veto(rw.id, rel, rw.phase, rw.option, proceeded.question if proceeded else "",
                               owner.words if owner else "", rw.date))
            text = text or body
    brief = return_brief(tuple(vetoes))
    issue = d._chain_issue(rec) if rec is not None else None
    if issue is None:
        placed = d.issues_of(root, branch)
        found = re.search(r"^issue:\s*#?(\d+)\b", text, re.MULTILINE)
        issue = next(iter(placed)) if len(placed) == 1 else int(found.group(1)) if found else None
    tier = (rec or {}).get("tier")
    if not isinstance(tier, int) or isinstance(tier, bool):
        tier = highest_tier(own_plan_texts(wt, "HEAD", branch, d) or [])
    args = ["dispatch.py", "queue", "add", "--issue", str(issue) if issue is not None else "<issue>",
            "--phase", phase if phase in PHASES else "<brainstorm|plan|execute>",
            *(("--tier", str(tier)) if tier is not None else ()), "--branch", branch]
    if rec is not None and rec.get("cls"):
        args += ["--class", rec["cls"]]
    harness = d.carried_harness(rec, phase) if rec is not None else None
    if harness:
        args += ["--harness", harness]
    carry = d._valid_carry((rec or {}).get("carry")) if d.autopilot_flag(root, "carry") else None
    if carry:  # stream C, armed: the author's choices the record carries, as the steward's own options
        args += [*(("--harness", carry["harness"]) if carry["harness"] and not harness else ()),
                 *(("--model", carry["model"]) if carry["model"] else ()),
                 *(("--effort", carry["effort"]) if carry["effort"] else ())]
    cmd = shlex.join([*args, "--brief", brief])
    if rec is None:
        return cmd, ""
    if ended:
        return f"dispatch.py stop {shlex.quote(branch)} && {cmd}", ""
    if rec.get("remote") or rec.get("state") == "remote":
        return cmd, f"stop the session first, on its host (then `dispatch.py stop {branch}` here removes its record); then "
    return cmd, (f"check the session first (`dispatch.py state`, `dispatch.py log {branch}`); once it has ended, "
                 f"`dispatch.py stop {branch}`; then ")


def vetoable(root: Path, now: _dt.datetime | None = None) -> list[dict]:
    """Every decision taken on the recommendation that this clone can see: the worktrees'
    plans, the integration ref's active, archived and Spec Kit plans, and every local
    `owner-veto/<id>` branch. A merged id closes only by an owner line on the integration
    ref or its follow-up branch; an unreadable source makes a row `unknown`, never `closed`."""
    now = _utc(now)
    d = _dispatch()
    ref = integration_ref(root)
    on_ref = _review.record_texts(root, PLAN_KINDS, ref=ref) if ref else []
    ref_unknown = on_ref is None  # merged or not cannot be told: every local row is unknown
    rows: dict[str, dict] = {}
    for qid, rel, text in _proceeded_ids(on_ref or []):
        roles = find(q_lines(text), qid)
        if qid in rows:  # the same id in two plans on the integration ref
            rows[qid]["state"] = "unknown"
            continue
        known = {}
        if isinstance(roles, dict) and (p := roles.get("proceeded")) is not None:
            # the question and labels from the ref: the owner's line never splits (review R1 A9)
            known = {qid: (p.question, _labels(text, p.line))}
        # an owner line on the ref (its own plan or a merged follow-up) closes it for good;
        # else the local follow-up branch's (review R2: a merged follow-up never reopens it)
        owner = ref_owner_line(on_ref, qid, known)
        followed = False
        if owner is None:
            owner = followup_owner_line(root, qid, known)
            followed = isinstance(owner, QLine)
        if owner == "unknown":
            state = "unknown"
        else:
            state = _row_state(roles, now, owner=owner if isinstance(owner, QLine) else None)
        row = rows[qid] = _row(qid, rel, ref or "", text, roles, True, state)
        if followed:
            row["flags"].append({"kind": "owner-veto-followup", "severity": "medium",
                                 "what": f"owner veto q={qid} after the merge: branch owner-veto/{qid} (local)",
                                 "because": "nothing reverts on its own — the steward turns the follow-up plan "
                                            "into a work item (tower.md, \"A worker's decision partner\")"})
    targets = set(_review.integration_targets(root))
    try:
        queued = {e.get("branch") for e in d.queue_load(root, read_only=True)}
    except Exception:  # noqa: BLE001 — an unreadable queue holds nothing: every veto shows as held
        queued = set()
    reports: list[dict] | None = None  # read once, only for a rework session that may take a veto
    unread = False
    advised: set[tuple[str, str]] = set()
    for branch, wt in sorted(d._worktrees(root).items()):
        if f"refs/heads/{branch}" in targets or branch.startswith("owner-veto/") or not Path(wt).is_dir():
            continue
        texts = _review.record_texts(Path(wt), PLAN_KINDS) or []
        for qid, rel, text in _proceeded_ids(texts):
            roles = find(q_lines(text), qid)
            if qid in rows and rows[qid]["merged"]:
                local_owner = isinstance(roles, dict) and roles.get("owner") is not None
                row = rows[qid]
                if local_owner and row["state"] in ("open", "closed"):
                    row["flags"].append({"kind": "owner-veto-raced", "severity": "high", "branch": branch,
                                         "what": f"q={qid}: the owner's line on {branch} did not merge with the work",
                                         "because": f"rerun `owner_questions.py veto {qid}` with the owner's words — "
                                                    "it opens the follow-up branch from the integration ref"})
                continue
            if qid in rows:
                rows[qid]["state"] = "unknown"  # the same id on two branches
                continue
            row = rows[qid] = _row(qid, rel, branch, text, roles, None if ref_unknown else False,
                                   "unknown" if ref_unknown else _row_state(roles, now))
            if not isinstance(roles, dict):
                continue
            rework = roles.get("rework")
            if row["state"] == "vetoed" and rework is not None and rework.open and branch not in queued:
                rec = None
                try:
                    rec = _record(root, branch)
                except ValueError:
                    pass
                # held unless the controller acts (audit problem 3): a live rework session takes
                # it (L-Q1's tree check, review R1 F4), and the controller returns any other
                # session of a known local record itself; `unknown`, `remote`, no record, an
                # ended rework and unreadable reports are the steward's (review R2 F1)
                if rec is not None and rec.get("state") in ("live", "gone", "dead"):
                    if reports is None:
                        try:
                            reports = d._report.read_reports(root, strict=True)
                        except (OSError, ValueError):  # ReportReadError is a ValueError
                            reports = []
                            unread = True
                why = ("the reports cannot be read" if unread and rec is not None
                       and rec.get("state") in ("live", "gone", "dead")
                       else held_why(root, rec, rework, d, reports or []))
                if why and (branch, rework.phase) not in advised:  # one advice per branch and phase (F2)
                    advised.add((branch, rework.phase))
                    ended = rec is not None and not unread and (
                        rec.get("state") in ("gone", "dead") or why == REWORK_ENDED)
                    cmd, first = held_command(root, branch, Path(wt), texts, rework.phase, rec, d, ended=ended)
                    row["flags"].append({"kind": "owner-veto-held", "severity": "high", "branch": branch,
                                         "plan": rel, "command": cmd,
                                         "what": f"owner veto q={qid} on {branch}: the {rework.phase} phase is not "
                                                 f"queued and the controller will not return it ({why})",
                                         "because": f"{first}queue it with the owner's words: {cmd}"})
            if row["state"] == "open":
                fork = d._integration_base(Path(wt), "HEAD")
                paths = changed_paths(Path(wt), fork) if fork else None
                hit = [p for p in paths or () if protected(p)]
                if hit:
                    row["flags"].append({"kind": "proceeded-touches-protected", "severity": "low", "branch": branch,
                                         "plan": rel, "paths": hit[:20],
                                         "what": f"q={qid} proceeded on {branch}, and the branch changes protected "
                                                 "paths",
                                         "because": "the armed train holds such a branch for the manual train; the "
                                                    "owner sees it before the window closes"})
    if ref is not None and on_ref is None:
        rows["?ref"] = _unknown_row(ref, f"the plans on {ref} cannot be read: merged decisions are not shown")
    order = {"open": 0, "unknown": 1, "vetoed": 2, "closed": 3, "confirmed": 4}
    return sorted(rows.values(), key=lambda r: (order.get(r["state"], 9), r["until"], r["id"]))


# --- U3.3: the open owner questions as one message (rendering only) --------------------------

def _options(options) -> list[dict]:
    return [o._asdict() if isinstance(o, Option) else dict(o) for o in options or ()]


def digest(root: Path, *, umbrella: str | None = None, now: _dt.datetime | None = None) -> dict:
    """Every open owner question this clone can see, as one list: decisions taken on the
    recommendation inside their veto window (`vetoable`), questions that wait for the owner
    (an open `DECISION NEEDED … owner: … — q=` line in a worktree's plans), and holds that
    carry an owner question. `umbrella` keeps those of one umbrella's parts. Reads only:
    nothing is answered, nothing is written."""
    d = _dispatch()
    items: list[dict] = []
    unknown: list[str] = []  # a source that cannot be read: the digest never says "none open" then
    for row in vetoable(root, now):
        if not row["id"] and row["state"] == "unknown":
            why = next((f["what"] for f in row["flags"] if f.get("what")), "a source cannot be read")
            unknown.append(f"unknown — {why}")
        if row["id"] and row["state"] in ("open", "unknown"):
            items.append({"kind": "veto-window", "id": row["id"], "branch": row["branch"], "plan": row["plan"],
                          "question": row["question"], "options": row["options"],
                          "recommendation": row["recommendation"], "proceeded_on": row["chosen"],
                          "veto_until": row["until"], "state": row["state"], "commands": row["commands"]})
    seen = {item["id"] for item in items}
    for branch, wt in sorted(d._worktrees(root).items()):
        if branch.startswith("owner-veto/") or not Path(wt).is_dir():
            continue
        for rel, text in _review.record_texts(Path(wt), PLAN_KINDS) or []:
            for line in q_lines(text):
                if line.role != "waiting" or not line.open or line.id in seen:
                    continue
                seen.add(line.id)
                block = block_after(fenced_lines(text)[0], line.line)
                options = _options(block.options)
                labels = [o.key for o in block.options]
                pick = next((x for x in labels if x and block.recommendation.upper().startswith(x.upper())),
                            labels[0] if labels else "<L>")  # a waiting question needs `--option`
                items.append({"kind": "waiting", "id": line.id, "branch": branch, "plan": rel,
                              "question": line.question, "options": options,
                              "recommendation": block.recommendation, "veto_until": "", "state": "waits",
                              "commands": [f'answer {line.id} --option {pick} --text "<the owner\'s words>"']})
    for hold in d.open_holds(root):
        detail = hold.get("detail")
        if isinstance(detail, dict) and isinstance(detail.get("question"), str):
            items.append({"kind": "hold", "id": hold["id"], "scope": hold.get("scope"), "umbrella": detail.get("umbrella"),
                          "question": detail["question"], "options": _options(detail.get("options")),
                          "recommendation": str(detail.get("recommendation") or ""), "veto_until": "",
                          "state": "held", "commands": [detail["command"]] if detail.get("command") else []})
    if umbrella is not None:
        policies = d._umbrella_policies(root) or {}
        if umbrella not in policies:
            return {"umbrella": umbrella, "items": [], "problem": f"no readable umbrella {umbrella!r}",
                    **({"unknown": unknown} if unknown else {})}
        parts = policies[umbrella].parts.values()
        branches = {part.branch for part in parts}
        plans = {path for part in parts for path in part.plans}  # a landed part's question: its archived plan
        items = [i for i in items if i.get("branch") in branches or i.get("plan") in plans
                 or i.get("umbrella") == umbrella]
    return {"umbrella": umbrella, "items": items, **({"unknown": unknown} if unknown else {})}


def render_digest(result: dict) -> str:
    items = result["items"]
    scope = f"umbrella {result['umbrella']}" if result.get("umbrella") else "all open"
    unknown = result.get("unknown") or []
    if result.get("problem"):
        return "\n".join([f"owner questions — {scope}: {result['problem']}", *unknown])
    if not items:
        return "\n".join([f"owner questions — {scope}: {unknown[0]}", *unknown[1:]]) if unknown \
            else f"owner questions — {scope}: none open"
    lines = [f"owner questions — {scope} ({len(items)}), one message; nothing here answers them:", *unknown]
    for n, item in enumerate(items, 1):
        where = item.get("branch") or item.get("scope") or ""
        window = (f"proceeded on {item['proceeded_on']}, veto until {item['veto_until']}" if item["kind"] == "veto-window"
                  else "waits for the owner")
        lines.append(f"{n}. {item['question']} [{window}] ({where}{', ' + item['plan'] if item.get('plan') else ''})")
        for option in item["options"]:
            lines.append(f"   - option {option.get('key') or option.get('label')}: "
                         f"{option.get('label') if option.get('key') else option.get('text', '')}"
                         + (f" — {option['effect']}" if option.get("effect") else ""))
        if item["recommendation"]:
            lines.append(f"   recommendation: {item['recommendation']}")
        for command in item["commands"]:
            lines.append(f"   action: {command}" if item["kind"] == "hold" else f"   owner_questions.py {command}")
    return "\n".join(lines)


# --- CLI --------------------------------------------------------------------------------------

def _input(args) -> bytes | None:
    if getattr(args, "stdin", False):
        return sys.stdin.buffer.read()
    if getattr(args, "file", None):
        try:
            return Path(args.file).read_bytes()
        except OSError as exc:
            _say(f"--file {args.file} cannot be read ({exc.strerror or exc}) — nothing written")
            return None
    if getattr(args, "text", None) is not None:
        return args.text.encode("utf-8", "surrogateescape")
    return None


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="owner_questions.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--root", default=".")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("ask", help="record an owner question; proceed when it is reversible")
    a.add_argument("--plan", required=True)
    src = a.add_mutually_exclusive_group(required=True)
    src.add_argument("--stdin", action="store_true")
    src.add_argument("--file")
    for name in ("veto", "answer"):
        v = sub.add_parser(name, help=f"the owner's {name} of a question id, in his own words")
        v.add_argument("id")
        src = v.add_mutually_exclusive_group(required=True)
        src.add_argument("--text")
        src.add_argument("--stdin", action="store_true")
        if name == "answer":
            v.add_argument("--option")
        v.add_argument("--via", help="how the words reached the tool: session, bridge, steward, …")
    c = sub.add_parser("confirm", help="preview or confirm owner examples or a missing plan-review pin")
    c.add_argument("work", nargs="?")
    c.add_argument("--work", dest="pin_work")
    mode = c.add_mutually_exclusive_group(required=True)
    mode.add_argument("--examples", action="store_true")
    mode.add_argument("--missing-pin", metavar="SHA")
    c.add_argument("--risk", choices=_hold.RISKS[1:])
    c.add_argument("--digest", help="digest printed by the preview")
    c.add_argument("--via", help="how the confirmation reached the tool: session, bridge, steward, …")
    g = sub.add_parser("digest", help="the open owner questions of one umbrella, or all, as one message")
    g.add_argument("--umbrella", metavar="STEM")
    g.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    root = Path(_out(root, "rev-parse", "--show-toplevel") or root)  # from a subdirectory too
    if args.command == "digest":
        result = digest(root, umbrella=args.umbrella)
        print(json.dumps(result, indent=2) if args.json else render_digest(result))
        return EXIT_REFUSED if result.get("problem") else 0
    if args.command == "confirm":
        work = args.work or args.pin_work
        if not work or (args.work and args.pin_work) or (args.examples and args.pin_work):
            c.error("supply one work id (as a positional argument, or with --work for --missing-pin)")
        return confirm(root, work, risk=args.risk, digest=args.digest, via=args.via,
                       missing_pin=args.missing_pin)
    data = _input(args)
    if data is None:
        return EXIT_REFUSED
    if args.command == "ask":
        return ask(root, args.plan, data)
    if args.command == "veto":
        return veto(root, args.id, data, via=args.via)
    return answer(root, args.id, data, option=args.option, via=args.via)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
