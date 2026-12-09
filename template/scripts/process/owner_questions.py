#!/usr/bin/env python3
"""owner_questions — a worker's owner decision as a recommendation with a veto window.

    uv run scripts/process/owner_questions.py ask --plan <rel> (--stdin | --file F)
    uv run scripts/process/owner_questions.py veto <id> (--text T | --stdin) [--via WORD]
    uv run scripts/process/owner_questions.py answer <id> (--text T | --stdin) [--option L] [--via WORD]

A worker that needs an owner decision writes the question in the owner's form
(docs/process/tower.md, "A worker's decision partner") and runs `ask`. A reversible
question proceeds on the recommendation: the plan records honestly that the work went
on without the owner, with a veto deadline (`owner_veto_hours`, default 24), and the
worker continues in the same session. Anything else waits for the owner as before.

`veto` and `answer` are the only writers of an owner line for a question id, and only
around the owner's own words. A veto of unmerged work sends it back to the phase that
decided (the controller's `owner-veto.return` row); a veto after the merge opens a
local follow-up branch `owner-veto/<id>`. Nothing reverts on its own.

Exit codes: 0 done (or already recorded the same way), 2 refused (nothing written),
3 waits for the owner (`ask`) or lives on another host's branch, 4 the plan has
uncommitted edits, 5 the commit failed (the plan restored), 6 the id already carries
another record, 7 the follow-up branch could not be made. Sibling imports; stdlib only."""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports
import check_review as _review  # noqa: E402
from markdown_read import fenced_lines  # noqa: E402
from process_git import git_environment  # noqa: E402

HOURS_DEFAULT = 24
HOURS_RANGE = (1, 336)
MAX_TEXT = 2000
PLAN_HOMES = (".process-work/plans", "specs")
PLAN_KINDS = ("plan", "plan-archive", "spec-plan")
ID = re.compile(r"[0-9a-f]{10}")
STAMP = "%Y-%m-%dT%H%MZ"
EXIT_REFUSED, EXIT_WAITS, EXIT_DIRTY, EXIT_COMMIT, EXIT_OTHER, EXIT_FOLLOWUP = 2, 3, 4, 5, 6, 7

def _git(root: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """git as bytes; a missing binary or a hang reads as a failed call (fail closed)."""
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, input=stdin, timeout=60,
                              env=git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 1, b"", str(exc).encode())


def _out(root: Path, *args: str) -> str | None:
    r = _git(root, *args)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else None


# --- T1: the owner form ----------------------------------------------------------------

_HEAD = re.compile(r"^\s*(?:[-*+]\s+)?DECISION NEEDED\s+(\d{4}-\d{2}-\d{2})\s+owner\s*:\s*(\S.*?)\s*$")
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
    owners: list[tuple[int, str]] = []
    for n, line in rows:
        tail = _TAIL.search(line)
        if tail is None:
            continue
        qid = tail.group(1)
        base = dict(id=qid, line=n, raw=line)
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
            owners.append((n, line))
            out.append(None)  # type: ignore[arg-type]  (filled below, once every block is known)
            continue
        out.append(QLine("malformed", **base))
    filled = iter(_owner_line(line, n, known) or QLine("malformed", "", n, line) for n, line in owners)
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
    git cannot tell: the caller reads that as unknown, never as "no plans"."""
    if dispatch is None:
        import dispatch  # noqa: PLC0415  (the owner of a branch's issues and its fork)
    base = dispatch._integration_base(root, tip)
    if not base:
        return None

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
_PATHLIKE = re.compile(r"[\w.\-]+(?:/[\w.\-]+)+|[\w\-]+(?:\.[\w\-]+)*\.[A-Za-z0-9]{1,8}\b")


def _word_hit(folded: str, word: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(word.casefold()), folded) is not None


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
    text = "\n".join([block.question, block.frame, *(f"{o.label} {o.effect}" for o in block.options), block.why])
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
