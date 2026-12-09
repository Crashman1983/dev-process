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

import argparse
import datetime as _dt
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
    blank lines left out), or None without one outside a fence."""
    lines = text.splitlines()
    rows = fenced_lines(text)[0]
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
            print(f"q={qid} is already recorded in {plan}")
            return 0
        _say(f"q={qid} already carries another record in {plan} — nothing written")
        return EXIT_OTHER
    d = _dispatch()
    policy = d.load_policy(root)
    fork = d._integration_base(root, _out(root, "rev-parse", "HEAD") or "HEAD")
    cls, reasons = classify(block, changed_paths(root, fork) if fork else None, policy)
    phase = (rec or {}).get("phase") if (rec or {}).get("phase") in ("brainstorm", "plan", "execute") else "unknown"
    if cls == "reversible":
        until = (now + _dt.timedelta(hours=veto_hours(policy))).strftime(STAMP)
        label = block.option(block.recommendation).label
        head_line = (f"- DECISION {date} proceeded-on-recommendation (veto until {until}, phase {phase}): "
                     f"option {block.recommendation} ({label}) — {block.question} — q={qid}")
    else:
        head_line = f"- DECISION NEEDED {date} owner: {block.question} — q={qid}"
    after = append_lines(current, [head_line, *block.items])
    if not _commit_plan(root, plan, before, after, f"decision: ask q={qid}"):
        return EXIT_COMMIT
    if cls == "reversible":
        print(f"proceeded on recommendation {block.recommendation}; veto until {until}; continue")
        return 0
    print(f"q={qid} waits for the owner — report `blocked`:")
    for why in reasons:
        print(f"  - {why}")
    return EXIT_WAITS


# --- CLI --------------------------------------------------------------------------------------

def _input(args) -> bytes | None:
    if getattr(args, "stdin", False):
        return sys.stdin.buffer.read()
    if getattr(args, "file", None):
        return Path(args.file).read_bytes()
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
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "ask":
        return ask(root, args.plan, _input(args) or b"")
    return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
