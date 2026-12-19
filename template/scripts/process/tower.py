#!/usr/bin/env python3
"""tower — the situation table for parallel work on one clone, computed,
never narrated.

    uv run scripts/process/tower.py            # short text: worktrees, findings
    uv run scripts/process/tower.py --json     # the full table for an agent
    uv run scripts/process/tower.py --stale-minutes 60
    uv run scripts/process/tower.py --remote   # other hosts: their branches on origin, their published reports
    uv run scripts/process/tower.py --json --section findings   # only these keys
    uv run scripts/process/tower.py --wait --timeout 1800 --states pushed,blocked,stale,prompt
                                               # block until a report line arrives, or a live
                                               # session goes stale or sits at a permission
                                               # prompt: exit 0, 3 on timeout

What it assembles (all from state the process already keeps):
  worktrees  — every `git worktree` of this clone: branch, ahead/behind the
               integration branch, paths in flight (merge-base…HEAD), dirty
               files, minutes since the last commit
  overlaps   — two worktrees carrying the same file (hard) or files in the
               same directory (soft): the collision nobody sees until merge
  plans      — active plans and spec plans with tier, issue, decisions
               count, design-contract binding
  reviews    — clearing REVIEW passes today, by work id
  gates      — the runner's red ledger with age (a chronic red is wallpaper)
  lanes      — `lane.py status` where the project has lanes (`testing_config.lane_script`)
  reports    — the latest state each worker reported (`report.py`)
  holds      — the branches the train holds (`train_holds`, the train's own
               rule), for live local branches ahead of the integration branch
  board      — the autopilot's open holds (`dispatch.py` `deliver_hold`,
               `holds.jsonl` in the queue folder): what waits on a person, with
               its scope, reason and delivery; showing one acknowledges nothing
  wip        — with the mandate's `steering` block: per track its limit, the
               issues in progress on it (`in_progress`, every host as last
               fetched; dormant ones apart) and dispatch's WIP overrides of 7 days
  findings   — deterministic, each with a because: overlaps, a Tier 2+ plan
               without an issue, a plan without a Decisions ledger, a gate
               red for days, a worker with no report and no commit for an
               hour, a tmux worker at a permission prompt, a branch far
               behind the integration branch, a train hold a later report hides

The tower decides nothing. It is the input an orchestrating agent reads
instead of the sessions themselves — compact, testable, and the same on
every run. Sibling imports; stdlib only."""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports
import check_review as _review  # noqa: E402
import report as _report  # noqa: E402
import blocked as _blocked  # noqa: E402

import process_git  # noqa: E402
import umbrella as _umbrella  # noqa: E402
from process_git import git_environment  # noqa: E402

INTEGRATION = _review.INTEGRATION_REFS
PLANS_ACTIVE = ".process-work/plans"
SPECS_DIR = "specs"
DESIGN_CONTRACT = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*design-contract[*_]*\s*:\s*(\S+)",
                             re.IGNORECASE | re.MULTILINE)
DECISION_LINE = re.compile(r"^\s*(?:[-*+]\s+)?DECISION\s+\d{4}-\d{2}-\d{2}\s", re.MULTILINE)
BEHIND_LIMIT = 50
PLAN_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2}-|design-)")
RED_AGE_DAYS = 2
# a live worker that printed nothing for this long waits for input
WAIT_MINUTES = 30
# a worker with no commit and no report for this long is stale — unless
# --stale-minutes, PROCESS_STALE_MINUTES or the policy's `stale_minutes` say otherwise
STALE_MINUTES = 60
CLOCK_SKEW_SECONDS = 300  # a status stamp this far ahead is a wrong clock (#270)
# a worker reporting these waits, it does not work; `failed` is over and has its own finding (#270)
PARKED = ("review-pass", "done", "idle", "failed")
# a live tmux worker whose screen shows a dialog this long waits on a human,
# not on the steward (#377) — unless --prompt-minutes, PROCESS_PROMPT_MINUTES
# or the policy's `prompt_minutes` say otherwise
PROMPT_MINUTES = 3
HOLD_ALARM_MINUTES = 240
PROMPT_LINES = 30  # the screen tail a dialog is looked for in: an agy dialog with a wrapped command spans many
DONE_REPORT_DAYS = 7  # hide historical `done` reports older than this (unless --all-reports)
MAX_IN_FLIGHT_PATHS = 20  # cap per-worktree `in_flight` paths in JSON output (unless --full-paths)
# `prompt` and `stale` are synthetic: never a report line, written by --wait for a
# live session at a permission prompt or a silent one
WAIT_STATES = tuple(s for s in _report.STATES if s != "started") + ("prompt", "stale")  # a claim wakes nobody
STALE_POLL_S = 60  # how often --wait looks at the live sessions
STALE_SEEN = "stale-announced.json"  # beside the reports: the stale episodes --wait announced
PROMPT_SEEN = "prompt-announced.json"  # likewise, the permission prompts


def _git(root: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(root), "--no-optional-locks", *args],
                           capture_output=True, text=True, timeout=30, env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def integration_ref(root: Path) -> str | None:
    for ref in _review.integration_refs(root):
        if _git(root, "rev-parse", "--verify", "--quiet", ref) is not None:
            return ref
    return None


# --- worktrees -----------------------------------------------------------------

def worktrees(root: Path) -> list[dict]:
    items: list[dict] = []
    for e in process_git.worktree_list(root):
        d: dict = {"path": str(e["path"])}
        if e["branch"]:
            d["branch"] = e["branch"]
        if e["head"]:
            d["head"] = e["head"]
        if e["bare"]:
            d["bare"] = True
        if e["detached"]:
            d["detached"] = True
        items.append(d)
    return items


def describe_worktree(wt: dict, ref: str | None) -> dict:
    path = Path(wt["path"])
    d = {"path": str(path), "branch": wt.get("branch") or ("detached" if wt.get("detached") else "?"),
         "head": (wt.get("head") or "")[:12]}
    if wt.get("bare") or not path.is_dir():
        d["missing"] = True
        return d
    if ref:
        counts = _git(path, "rev-list", "--left-right", "--count", f"{ref}...HEAD")
        if counts:
            behind, ahead = (counts.split() + ["0", "0"])[:2]
            d["ahead"], d["behind"] = int(ahead), int(behind)
    read_failed = False
    try:
        in_flight = _review.paths_in_flight(path)
    except _review.GitReadError:
        in_flight = None  # an ambiguous fork point: an overlap cannot be ruled out
        read_failed = True
    if in_flight is None and not read_failed and d.get("ahead") == 0:
        in_flight = set()  # 0 ahead: no commit to carry — the base refuses a ref holding the tip, not "unknown"
    d["in_flight"] = sorted(in_flight or ())
    if in_flight is None:
        d["in_flight_unknown"] = True  # git failed: an overlap here cannot be ruled out
    entries = _status_entries(path)
    d["dirty"] = len(entries)
    # the plans this branch itself carries (#492): committed range and working tree;
    # read before the in-flight cap. An unknown committed range gives none — but a
    # branch 0 ahead (a dirty `main`, a branch before its first commit) has no
    # committed range at all, and its uncommitted plans still count (code review R1 #1)
    range_unknown = read_failed or (in_flight is None and d.get("ahead") != 0)
    candidates = set(in_flight or ())
    for names in entries:
        candidates.update(names)
    d["plans_changed"] = [] if range_unknown else _own_plan_paths(path, candidates)
    last = _git(path, "log", "-1", "--format=%ct")
    if last and last.strip().isdigit():
        d["minutes_since_commit"] = int((time.time() - int(last.strip())) // 60)
    return d


def _status_entries(path: Path) -> list[tuple[str, ...]]:
    """`git status` entries as path tuples: NUL-separated and byte-aware (a
    non-ASCII name arrives unquoted, a name that is not UTF-8 survives through
    surrogateescape), untracked files one by one. A rename or copy entry holds
    both paths, and counts once."""
    raw = _review._git_bytes(path, "--no-optional-locks", "status", "--porcelain=v1", "-z",
                             "--untracked-files=all")
    fields = (raw or b"").decode(errors="surrogateescape").split("\0")
    out: list[tuple[str, ...]] = []
    i = 0
    while i < len(fields):
        f = fields[i]
        i += 1
        if len(f) < 4:
            continue
        xy, name = f[:2], f[3:]
        if "R" in xy or "C" in xy:
            out.append((name, fields[i] if i < len(fields) else ""))
            i += 1
        else:
            out.append((name,))
    return out


def _own_plan_paths(path: Path, candidates: set[str]) -> list[str]:
    """Candidates that name a plan by `plans()`'s rule and exist, contained, in
    the worktree — a rename out of a plan path attributes nothing."""
    root_resolved = path.resolve()
    out = []
    for rel in sorted(c for c in candidates if c):
        p = Path(rel)
        plan_named = ((p.parent.as_posix() == PLANS_ACTIVE and p.suffix == ".md" and PLAN_NAME.match(p.name))
                      or (len(p.parts) == 3 and p.parts[0] == SPECS_DIR and p.name == "plan.md"))
        if plan_named and _read_contained_plan(path / rel, root_resolved) is not None:
            out.append(rel)
    return out


# --- processes in worktrees (#492 item 4) ----------------------------------------------

SHELLS = frozenset({"bash", "sh", "zsh", "fish", "dash"})  # named, never "busy": an idle pane


def worktree_processes(wts: list[dict], *, proc: Path = Path("/proc"),
                       self_pid: int | None = None) -> dict[str, list[dict]]:
    """Processes whose cwd lies in a worktree, by worktree path (the deepest
    path wins, so a nested worktree counts apart): `{label, unit, busy, pid,
    started}`. The label is the systemd unit (`*.service`) or `comm` — never
    argv, which can carry secrets. The tower's own process tree is left out
    (its git children run in worktrees). Shells and tmux are named, not busy.
    Without a readable `/proc`: {} — today's behaviour (#473 AC-4)."""
    self_pid = os.getpid() if self_pid is None else self_pid
    try:
        pids = [int(n) for n in os.listdir(proc) if n.isdigit()]
        btime = next((int(ln.split()[1]) for ln in (proc / "stat").read_text().splitlines()
                      if ln.startswith("btime ")), 0)
    except (OSError, ValueError, IndexError):
        return {}
    tick = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
    roots = sorted({str(Path(w["path"])) for w in wts if w.get("path") and not w.get("missing")},
                   key=len, reverse=True)
    info: dict[int, dict] = {}
    for pid in pids:
        d = proc / str(pid)
        try:
            fields = (d / "stat").read_text(errors="replace").rsplit(")", 1)[-1].split()
            ppid, start = int(fields[1]), int(fields[19])
            cwd = os.readlink(d / "cwd")
        except (OSError, ValueError, IndexError):
            continue
        info[pid] = {"ppid": ppid, "start": start, "cwd": cwd, "dir": d}
    own = {self_pid}
    grew = True
    while grew:
        grew = False
        for pid, i in info.items():
            if pid not in own and i["ppid"] in own:
                own.add(pid)
                grew = True
    out: dict[str, list[dict]] = {}
    for pid in sorted(info):
        i = info[pid]
        if pid in own:
            continue
        where = next((r for r in roots if i["cwd"] == r or i["cwd"].startswith(r.rstrip("/") + "/")), None)
        if where is None:
            continue
        try:
            comm = (i["dir"] / "comm").read_text(errors="replace").strip()
        except OSError:
            continue  # it exited between the reads: no phantom busy process
        unit = ""
        try:
            last = (i["dir"] / "cgroup").read_text(errors="replace").strip().splitlines()[-1].rsplit("/", 1)[-1]
            if last.endswith(".service") and not last.startswith("user@"):
                unit = last
        except (OSError, IndexError):
            pass
        busy = comm not in SHELLS and not comm.startswith("tmux")
        out.setdefault(where, []).append({"label": unit or comm, "unit": unit or None, "busy": busy,
                                          "pid": pid, "started": btime + i["start"] // tick})
    return out


BOOKKEEPING = (".process-work/",)  # every branch writes here; sharing it is not a collision
INTEGRATION_NAMES = _review.INTEGRATION_NAMES


def _in_flight_count(wt: dict) -> str:
    """"3 file(s)", or "files unknown" when git could not list them."""
    count = wt.get("in_flight_count", len(wt.get("in_flight", [])))
    return "files unknown" if wt.get("in_flight_unknown") else f"{count} file(s)"


def overlaps(wts: list[dict], integration_names: tuple[str, ...] = INTEGRATION_NAMES) -> list[dict]:
    out: list[dict] = []
    wts = [w for w in wts if w.get("branch") not in integration_names and not w.get("missing")]
    for i, a in enumerate(wts):
        for b in wts[i + 1:]:
            fa, fb = set(a.get("in_flight", [])), set(b.get("in_flight", []))
            if not fa or not fb:
                continue
            same = sorted(fa & fb)
            if same:
                out.append({"a": a["branch"], "b": b["branch"], "kind": "file", "paths": same[:20]})
                continue
            da = {str(Path(p).parent) for p in fa if not p.startswith(BOOKKEEPING)}
            db = {str(Path(p).parent) for p in fb if not p.startswith(BOOKKEEPING)}
            shared = sorted(x for x in da & db if x not in (".", ""))
            if shared:
                out.append({"a": a["branch"], "b": b["branch"], "kind": "directory", "paths": shared[:20]})
    return out


# --- plans, reviews, gates, lanes ----------------------------------------------

MAX_PLAN_BYTES = 256 * 1024


def _read_contained_plan(path: Path, root_resolved: Path) -> str | None:
    """Read a plan file only if its resolved target is a regular file inside `root_resolved`."""
    got = _read_contained(path, root_resolved)
    return None if got is None else got[0]


def _read_contained(path: Path, root_resolved: Path) -> tuple[str, float] | None:
    """`_read_contained_plan` with the file's mtime. String paths, not pathlib:
    the tower reads every plan of every worktree on each build, and
    `Path.resolve`/`relative_to` were most of its time (#473, bench)."""
    import stat as _stat
    try:
        resolved = os.path.realpath(path)
        base = str(root_resolved)
        if resolved != base and not resolved.startswith(base.rstrip(os.sep) + os.sep):
            return None
        st = os.stat(resolved)
    except (OSError, ValueError):
        return None
    if not _stat.S_ISREG(st.st_mode):
        return None
    try:
        with open(resolved, "rb") as fh:
            raw = fh.read(MAX_PLAN_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_PLAN_BYTES:
        raw = raw[:MAX_PLAN_BYTES]
    return raw.decode("utf-8", errors="replace"), st.st_mtime


# --- the content cache (#473) -----------------------------------------------------------
# Plan facts are text-only facts: every function behind them reads the text and
# nothing else (no path, no clock), so a hit equals a fresh parse. Keyed by the
# SHA-256 of exactly the text the reader read — the bounded plan reader and the
# full record reader keep separate caches, a capped read never answers for a
# full one. A fact that starts to depend on more than the text breaks this rule:
# the equality tests in tests/test_tower_live.py fail then.
CACHE_ENTRIES = 4096


class _LRU(dict):
    """A dict with least-recently-used eviction; one lock, since finding sources
    and the UI's builder threads may share the module (code review R1 #11)."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()

    def get_or(self, key, make):
        with self._lock:
            if key in self:
                val = self.pop(key)
                self[key] = val
                return val
        val = make()  # outside the lock: a parse may be slow; a double parse is harmless
        self.put(key, val)
        return val

    def put(self, key, val) -> None:
        with self._lock:
            self.pop(key, None)
            while len(self) >= CACHE_ENTRIES:
                self.pop(next(iter(self)))
            self[key] = val

    def lookup(self, key):
        with self._lock:
            return self.get(key)


_PLAN_FACTS: _LRU = _LRU()  # sha256(bounded plan text) -> facts
_QUESTIONS: _LRU = _LRU()   # sha256(bounded plan text) -> open questions (date, who, question)
_WORK_IDS: _LRU = _LRU()    # (stem, sha256(full record text)) -> work ids


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogateescape")).hexdigest()


def _plan_facts(raw: str) -> dict:
    def make() -> dict:
        text = _review._unfenced(raw)
        issues = sorted(_review._plan_issue_numbers(text))
        dc = DESIGN_CONTRACT.search(text)
        return {"tier": _review.plan_tier(text),
                "issue": f"#{issues[0]}" if issues else None,
                "decisions": len(DECISION_LINE.findall(text)),
                "has_decisions_section": bool(_review.DECISIONS_HEADING.search(raw)),
                "design_contract": dc.group(1).strip("`'\"") if dc else None,
                "waived": _review.review_waived(text)}
    return dict(_PLAN_FACTS.get_or(_digest(raw), make))


def _open_questions(text: str) -> list[tuple[str, str, str]]:
    return list(_QUESTIONS.get_or(_digest(text), lambda: [
        (m.group(1), (m.group(2) or "worker").strip(), m.group(3).strip()[:600])
        for m in _review.open_questions(text)]))


def _work_ids(stem: str, text: str) -> set[str]:
    return set(_WORK_IDS.get_or((stem, _digest(text)), lambda: {
        str(w) for w in _review._plan_work_ids(stem, text, include_dedated=True)}))


def plans(root: Path) -> list[dict]:
    files: list[Path] = []
    d = root / PLANS_ACTIVE
    if d.is_dir():
        files += sorted(p for p in d.glob("*.md"))
    s = root / SPECS_DIR
    if s.is_dir():
        files += sorted(s.glob("*/plan.md"))
    root_resolved = root.resolve()
    prefix = str(root).rstrip(os.sep) + os.sep
    now = time.time()
    out: list[dict] = []
    for p in files:
        if p.name != "plan.md" and not PLAN_NAME.match(p.name):
            continue  # a README or a note in the plans folder is not a plan
        got = _read_contained(p, root_resolved)
        if got is None:
            continue
        raw, mtime = got
        facts = _plan_facts(raw)
        sp = str(p)
        out.append({
            "path": sp[len(prefix):] if sp.startswith(prefix) else str(p.relative_to(root)),
            "kind": "design" if p.stem.startswith("design-") else "plan",
            "tier": facts["tier"],
            "issue": facts["issue"],
            "decisions": facts["decisions"],
            "has_decisions_section": facts["has_decisions_section"],
            "design_contract": facts["design_contract"],
            "waived": facts["waived"],
            "age_days": int((now - mtime) // 86400),
        })
    return out


def plans_everywhere(root: Path, wts: list[dict]) -> list[dict]:
    """Active plans of every worktree of this clone — a worker's plan lives in
    ITS worktree, not in the steward's, and a plan there without an issue or a
    tier is exactly what the table must show. Same plan path on several
    worktrees: the first (the root comes first) wins; each entry names its
    worktree's branch."""
    out: list[dict] = []
    seen: set[str] = set()
    for wt in wts or [{"path": str(root)}]:
        wroot = Path(wt["path"])
        if wt.get("missing") or not wroot.is_dir():
            continue
        for p in plans(wroot):
            key = p["path"]
            if key in seen:
                continue
            seen.add(key)
            out.append({**p, "branch": wt.get("branch")})
    return out


def _questions_in(text: str, plan: str, branch: str | None, issue: str | None) -> list[dict]:
    return [{"plan": plan, "branch": branch, "issue": issue, "date": date, "who": who, "question": q}
            for date, who, q in _open_questions(text)]


def _plan_paths_in_ref(root: Path, ref: str) -> list[str]:
    # -z: a non-ASCII plan name comes back quoted otherwise, and the plan
    # stays unseen (downstream refutation)
    names = sorted(_review._names(_review._git_bytes(
        root, "ls-tree", "-r", "-z", "--name-only", ref, "--", PLANS_ACTIVE, SPECS_DIR)) or ())
    return [n for n in names if (n.startswith(PLANS_ACTIVE + "/") and PLAN_NAME.match(Path(n).name))
            or (n.startswith(SPECS_DIR + "/") and Path(n).name == "plan.md")]


_BLOBS: _LRU = _LRU()  # blob oid -> text: a blob is its content, never stale


def _plan_blobs_in_ref(root: Path, ref: str) -> list[tuple[str, str]]:
    """(path, blob oid) of the plans at `ref` — `_plan_paths_in_ref`'s rule, with
    the oid that lets one `cat-file --batch` read each content once (#473)."""
    raw = _review._git_bytes(root, "ls-tree", "-r", "-z", ref, "--", PLANS_ACTIVE, SPECS_DIR)
    out: list[tuple[str, str]] = []
    for entry in (raw or b"").split(b"\0"):
        meta, _, name = entry.partition(b"\t")
        parts = meta.split()
        if len(parts) != 3 or parts[1] != b"blob":
            continue
        n = name.decode(errors="surrogateescape")
        if (n.startswith(PLANS_ACTIVE + "/") and PLAN_NAME.match(Path(n).name)) \
                or (n.startswith(SPECS_DIR + "/") and Path(n).name == "plan.md"):
            out.append((n, parts[2].decode("ascii", "replace")))
    return sorted(out)


def _read_blobs(root: Path, oids: list[str]) -> dict[str, str]:
    """Blob texts by oid, read in one `git cat-file --batch` for those not cached."""
    found = {o: t for o in dict.fromkeys(oids) if (t := _BLOBS.lookup(o)) is not None}
    missing = [o for o in dict.fromkeys(oids) if o not in found]
    if missing:
        try:
            r = subprocess.run(["git", "cat-file", "--batch"], cwd=root, capture_output=True, timeout=60,
                               input=("\n".join(missing) + "\n").encode(), env=git_environment())
            data = r.stdout if r.returncode == 0 else b""
        except (OSError, subprocess.TimeoutExpired):
            data = b""
        pos = 0
        while pos < len(data):
            nl = data.find(b"\n", pos)
            if nl < 0:
                break
            head = data[pos:nl].split()
            pos = nl + 1
            if len(head) != 3 or head[1] != b"blob":
                continue  # `<oid> missing`: no text
            size = int(head[2])
            # the bound `_read_contained_plan` puts on a local plan
            text = data[pos:pos + min(size, MAX_PLAN_BYTES)].decode("utf-8", errors="replace")
            found[head[0].decode()] = text
            _BLOBS.put(head[0].decode(), text)
            pos += size + 1
    return {o: found[o] for o in oids if o in found}


def vetoable(root: Path, now=None) -> list[dict]:
    """Decisions a worker took on the recommendation, with the veto window — the rows and
    their findings come from `owner_questions.vetoable` (Q's one parser of its lines)."""
    import owner_questions  # noqa: PLC0415

    try:
        return owner_questions.vetoable(root, now)
    except Exception as exc:  # noqa: BLE001 — an unreadable source costs a row, never the table
        return [{"id": "", "plan": "", "branch": "", "question": "", "frame": "", "options": [],
                 "recommendation": "", "chosen": "", "until": "", "merged": None, "state": "unknown",
                 "commands": [], "flags": [{"kind": "vetoable-error", "severity": "medium",
                                            "what": "the decisions taken on the recommendation cannot be read",
                                            "because": str(exc)[:300]}]}]


def owner_examples(root: Path, ref: str | None, inventory: list[dict], *, remote: bool) -> list[dict]:
    """Pending owner examples on committed branch tips and failures to read them."""
    from critical_hold import inspect, missing_pin_args  # noqa: PLC0415

    def unreadable(branch: str, reason: str) -> dict:
        return {"branch": branch, "work": "(tree)", "issue": None, "risk": None, "outcome": "unknown",
                "reason": reason, "examples": [], "worktree": None, "preview": None}

    base = _review._commit_id(root, ref or "")
    if not ref or not base:
        return [unreadable(ref or "(integration)", "integration ref unavailable")]
    homes = ("refs/heads", "refs/remotes/origin") if remote else ("refs/heads",)
    refs = _review._git_bytes(root, "for-each-ref", f"--no-merged={base}", "--sort=refname",
                             "--format=%(refname) %(objectname)", *homes)
    if refs is None:
        return [unreadable("(branches)", "branch tips unavailable")]
    integration = set(INTEGRATION_NAMES) | {ref.removeprefix("origin/")}
    paths = {wt["branch"]: wt["path"] for wt in inventory
             if wt.get("branch") and wt.get("path") and Path(wt["path"]).is_dir()}
    tips = []
    seen = set()
    for line in refs.splitlines():
        name, _, sha = line.decode(errors="surrogateescape").partition(" ")
        on_origin = name.startswith("refs/remotes/origin/")
        branch = name.removeprefix("refs/remotes/origin/" if on_origin else "refs/heads/")
        if branch in integration or branch == "HEAD" or branch.startswith("train/"):
            continue
        # Local heads sort first. Distinct upstream tips can carry a different hold.
        if on_origin and sha in seen:
            continue
        seen.add(sha)
        tips.append((f"origin/{branch}", sha, None) if on_origin else (branch, sha, paths.get(branch)))
    script = str(Path(__file__).resolve().with_name("owner_questions.py"))
    out = []
    integrated = None
    for branch, tip, path in sorted(tips, key=lambda source: source[0]):
        if not tip:
            out.append(unreadable(branch, "branch tip unavailable"))
            continue
        for row in inspect(root, tip, base):
            if row.outcome not in ("held", "would-hold"):
                continue
            if row.outcome == "would-hold" and not row.changed:
                # Omit an inherited shadow row when its status is identical to integration.
                if integrated is None:
                    integrated = {item.work: item for item in inspect(root, base, base)}
                if integrated.get(row.work) == row:
                    continue
            preview = None
            command = [script, "--root", path] if path else ["scripts/process/owner_questions.py"]
            if row.missing_heads:
                preview = "\n".join(shlex.join(["uv", "run", *command, *missing_pin_args(row.work, head)])
                                    for head in row.missing_heads)
            elif row.reason != "plan-deleted" and not row.reason.startswith("plan-unreadable"):
                preview = shlex.join(["uv", "run", *command, "confirm", "--examples", "--", row.work])
            finding = {"branch": branch, "work": row.work, "issue": row.issue, "risk": row.risk,
                       "outcome": row.outcome, "reason": row.reason, "examples": list(row.examples),
                       "worktree": path, "preview": preview}
            if row.reason == "plan-deleted":
                finding["detail"] = row.detail
            out.append(finding)
    return out


def questions(root: Path, wts: list[dict], elsewhere: list[dict] | None = None) -> list[dict]:
    """Open `DECISION NEEDED <date> <who>: <question — options … recommendation …>`
    lines in active plans — in every worktree of this clone (a worker's plan
    lives in ITS worktree, not the steward's) and in the branches other hosts
    pushed. Answered = the line was rewritten to DECISION or marked answered
    (`check_review.open_questions`). Uncommitted text
    counts on this host: the question is asked the moment it is written.

    A question belongs to the worktree whose branch changed the plan. A copy
    with main's text (written, at HEAD or at the integration ref) or with the
    text at the branch's fork point from main is inherited and asks nothing for
    its branch — every branch forked from main carries main's tracked plans, and
    one forked before main answered still carries the old line (code review R2
    N1, R3 N1). Main's own copy still asks, on main."""
    out: list[dict] = []
    seen: set[tuple] = set()
    root_resolved = root.resolve()
    ref = integration_ref(root)
    tips = list(dict.fromkeys((_git(root, "rev-parse", "HEAD", *([ref] if ref else [])) or "").split()))

    def is_main(wt: dict) -> bool:
        return Path(wt["path"]).resolve() == root_resolved

    def fork_points(cwd: Path, tip: str) -> list[str]:
        return list(dict.fromkeys(b.strip() for t in tips if (b := _git(cwd, "merge-base", tip, t)) and b.strip()))

    local = [wt for wt in sorted(wts, key=lambda w: not is_main(w))  # main first: its written copies join the base
             if not wt.get("missing") and Path(wt["path"]).is_dir()]
    forks = {id(wt): [e for c in fork_points(Path(wt["path"]), "HEAD") for e in _plan_blobs_in_ref(root, c)]
             for wt in local if not is_main(wt)}
    listed = [(b, _plan_blobs_in_ref(root, f"origin/{b['branch']}")) for b in elsewhere or []]
    remote_forks = [[e for c in fork_points(root, f"origin/{b['branch']}") for e in _plan_blobs_in_ref(root, c)]
                    for b, _e in listed]
    heads = [e for t in tips for e in _plan_blobs_in_ref(root, t)]
    texts = _read_blobs(root, [oid for _rel, oid in heads] + [oid for es in forks.values() for _rel, oid in es]
                        + [oid for _b, es in listed for _rel, oid in es] + [oid for es in remote_forks for _rel, oid in es])

    def copies(entries: list[tuple[str, str]]) -> set[tuple[str, str]]:
        return {(rel, _digest(texts.get(oid, ""))) for rel, oid in entries}
    base = copies(heads)  # main's copies: inherited elsewhere
    for wt in local:
        wroot = Path(wt["path"])
        wroot_resolved = wroot.resolve()
        main_copy = is_main(wt)
        inherited = base if main_copy else base | copies(forks[id(wt)])
        for p in plans(wroot):
            text = _read_contained_plan(wroot / p["path"], wroot_resolved)
            if text is None:
                continue
            if main_copy:
                base.add((p["path"], _digest(text)))
            elif (p["path"], _digest(text)) in inherited:
                continue  # unchanged on this branch: main's copy asks
            for q in _questions_in(text, p["path"], wt.get("branch"), p.get("issue")):
                # the branch is part of the key: a copy of the plan in the integration
                # checkout must not take the owning worker's question away (R2 #8)
                key = (q["plan"], q["date"], q["question"], q["branch"])
                if key not in seen:
                    seen.add(key)
                    out.append(q)
    for (b, entries), fork in zip(listed, remote_forks):
        inherited = base | copies(fork)
        for rel, oid in entries:
            text = texts.get(oid, "")
            if (rel, _digest(text)) in inherited:
                continue  # the same text as main's copy: inherited, not this branch's question
            issues = sorted(_review._plan_issue_numbers(_review._unfenced(text)))
            for q in _questions_in(text, rel, b["branch"], f"#{issues[0]}" if issues else None):
                key = (q["plan"], q["date"], q["question"], q["branch"])
                if key not in seen:
                    seen.add(key)
                    q["remote"] = True
                    out.append(q)
    return out


def _hold_age(epoch: object, now: float) -> int | None:
    if type(epoch) not in (int, float) or not 0 < epoch <= now:
        return None
    return int((now - epoch) // 60)


def _hold_evidence(root: Path, dispatch, rec: dict, inventory: list[dict]) -> dict | None:
    if rec.get("state") == "unknown":
        return _blocked.unknown(str(rec.get("defect") or "the dispatch record could not be verified"))
    try:
        path = rec.get("worktree")
        if not isinstance(path, str) or not path:
            return _blocked.unknown("the session's worktree path is missing or invalid")
        resolved = os.path.realpath(path, strict=True)
        matches = [wt for wt in inventory if wt.get("branch") == rec["branch"]
                   and not wt.get("bare") and isinstance(wt.get("path"), str) and wt["path"]
                   and os.path.realpath(wt["path"], strict=True) == resolved]
        if len(matches) != 1 or not os.path.isdir(resolved):
            return _blocked.unknown("the session's worktree is unavailable in the local inventory")
        head = matches[0].get("head")
        if not isinstance(head, str) or not _blocked.FULL_HEAD.fullmatch(head):
            return _blocked.unknown("the session's worktree HEAD is unreadable")
        return dispatch.plan_gate_projection(root, rec, head=head)
    except (OSError, ValueError, TypeError) as exc:
        return _blocked.unknown(str(exc))


def sessions(root: Path, *, hold_alarm_minutes: int | None = None, now: float | None = None,
             inventory: list[dict] | None = None) -> list[dict]:
    """Dispatched worker sessions with their last printed line — the look at
    the workers the steward otherwise lacks."""
    try:
        import dispatch as _dispatch
    except ImportError:
        return []
    out = []
    reports = _report.read_reports(root)
    # model drift is read only where the policy names the harness's transcripts
    pattern = _dispatch.transcripts_pattern(root) if hasattr(_dispatch, "model_drift") else None
    input_line = _dispatch.prompt_pattern(root) if hasattr(_dispatch, "prompt_pattern") else None
    now = time.time() if now is None else now
    for rec in _dispatch.records(root):
        last, since, dialog, tail = _screen_tail(_dispatch, rec, input_line)
        rep = _dispatch.session_report(rec, reports) if hasattr(_dispatch, "session_report") else None
        report_state = (rep or {}).get("state")
        report_epoch = (rep or {}).get("epoch")
        age = _hold_age(report_epoch, now)
        aged = (hold_alarm_minutes is not None and age is not None and age >= hold_alarm_minutes
                and not rec.get("remote") and report_state not in ("done", "blocked", "failed"))
        legacy_check = not rec["alive"] or (since is not None and since >= WAIT_MINUTES)
        phase_over = None
        held = {}
        try:
            if (legacy_check or aged) and hasattr(_dispatch, "phase_over"):
                phase_over = _dispatch.phase_over(root, rec, rep, local=True)
        except (OSError, ValueError, TypeError) as exc:
            if not aged:
                raise
            held["hold_evidence"] = _blocked.unknown(str(exc))
        if aged:
            held["hold_phase_over"] = phase_over
            if phase_over is not False and "hold_evidence" not in held:
                held["hold_evidence"] = _hold_evidence(root, _dispatch, rec, inventory or [])
        asked = _prompt_of(_dispatch, rec, dialog, tail, since, _failed_epoch(rep), now=now)
        sid = _dispatch.handover_session(rec) if hasattr(_dispatch, "handover_session") else ""
        where = (f"another host (reports via origin{', session ' + sid if sid else ''})" if rec.get("remote") else
                 f"tmux {rec.get('tmux_session')}:{rec.get('tmux_name')}" if rec.get("tmux_window")
                 else f"pid {rec.get('pid')}")
        out.append({"branch": rec["branch"], "phase": rec.get("phase"), "issue": rec.get("issue"),
                    "model": rec.get("model"), "effort": rec.get("effort"),
                    "model_drift": _dispatch.model_drift(root, rec, pattern) if pattern else [],
                    "model_alias": bool(pattern) and _dispatch.is_alias(str(rec.get("model") or "")),
                    "defect": rec.get("defect"), "alive": rec["alive"], "state": rec["state"], "where": where,
                    "minutes_since_start": int((time.time() - int(rec.get("started") or time.time())) // 60),
                    "started": int(rec.get("started") or 0) or None,
                    # a Codex run's receipt outcome (`dispatch._codex_state`): `unknown` is
                    # a run that vanished without one — ended, not idle (R2 #7)
                    "outcome": rec.get("outcome"),
                    "last_output": last[-200:], "minutes_since_output": since,
                    **_activity_row(_dispatch, rec, now),
                    "prompt": asked["text"] if asked else None,
                    "prompt_target": asked["target"] if asked else None,
                    "prompt_since": asked["since"] if asked else None,
                    "prompt_minutes": int((now - asked["since"]) // 60) if asked else None,
                    # the session's own word and whether its phase is over — dispatch's
                    # answer, the one chain acts on; asked of a quiet live worker and
                    # of one that ended (a finished phase is no dead worker)
                    "report_state": report_state,
                    "report_epoch": report_epoch or None,
                    "report_note": str((rep or {}).get("note") or "")[:400],
                    "status_minutes_ago": status_age(rec.get("status_file"), time.time()),
                    "phase_over": phase_over if legacy_check else None, **held})
    return out


def _activity_row(_dispatch, rec: dict, now: float) -> dict:
    """K1: a supervised run's newer stream (redacted) for the row — shown only; the waiting
    checks keep reading `minutes_since_output`, stdout's age as on the base."""
    act = _dispatch.last_activity(rec, now=now) if hasattr(_dispatch, "last_activity") else None
    if act is None:
        return {}
    ago = None if act[2] is None else max(0, int((now - act[2]) // 60))
    return {"activity": (act[1][-1] if act[1] else "")[-200:], "activity_stream": act[0],
            "minutes_since_activity": ago}


PROMPT_CLOCK_SLACK = 120  # seconds a prompt's `since` may lie ahead of this host's clock


def _failed_epoch(rep: dict | None) -> int | None:
    """The time of the current run's `failed` report, None without one."""
    return int(rep.get("epoch") or 0) or None if rep and rep.get("state") == "failed" else None


def _prompt_of(_dispatch, rec: dict, dialog: str | None, tail: list[str], quiet: int | None,
               failed_at: int | None, *, now: float) -> dict | None:
    """The one prompt resolver (C hook, v2.117): `{text, target, since}` of a
    permission prompt this run waits at, or None. Two sources, in this order:
    the record field `pending_prompt` C's watcher writes, else a dialog on the
    screen (`screen`) with its target read from the same captured tail
    (`dispatch.grant_target`); its `since` is now − the screen's quiet. Both
    hold only for a live, local run, and a `failed` report of the current run
    written after the prompt ends it: a dead run's field must not hide its end
    or C's fail-closed stop (R1 A2)."""
    if not rec.get("alive") or rec.get("remote"):
        return None
    found = None
    field = rec.get("pending_prompt")
    started = int(rec.get("started") or 0)
    # a field counts only when well-formed, of this run (`since` not before its
    # start) and not from the future (a clock ahead, milliseconds); otherwise it
    # is treated as absent and the screen decides (code review R1: refute A1, A2)
    if isinstance(field, dict) and isinstance(field.get("text"), str) and field["text"].strip() \
            and isinstance(field.get("since"), int) and not isinstance(field.get("since"), bool) \
            and isinstance(field.get("target"), (str, type(None))) \
            and 0 < field["since"] and started <= field["since"] <= now + PROMPT_CLOCK_SLACK:
        # within the clock slack it is "now": no negative minutes (code review R2 N3)
        found = {"text": field["text"][:400], "target": (field.get("target") or None) and field["target"][:400],
                 "since": min(field["since"], int(now)), "source": "field"}
    elif dialog:
        target = _dispatch.grant_target(tail) if hasattr(_dispatch, "grant_target") else None
        found = {"text": dialog, "target": target[:400] if isinstance(target, str) and target else None,
                 "since": int(now - 60 * (quiet or 0)), "source": "screen"}
    if found and failed_at is not None and failed_at >= found["since"]:
        return None
    return found


def _screen_tail(_dispatch, rec: dict, pattern=None) -> tuple[str, int | None, str | None, list[str]]:
    """`screen`, plus the captured tail the dialog was read from — the target of
    a prompt is read from the same lines (`_prompt_of`)."""
    if not (rec.get("tmux_window") and rec.get("alive") and rec.get("runner") != "detached"
            and hasattr(_dispatch, "dialog_line")):
        last, since = _dispatch.last_output(rec)
        return last, since, None, []
    tail, since = _dispatch.last_output(rec, PROMPT_LINES)
    lines = tail.splitlines()
    found = _dispatch.dialog_line(lines, pattern) if pattern is not None else _dispatch.dialog_line(lines)
    return (lines[-1] if lines else ""), since, found, lines


def screen(_dispatch, rec: dict, pattern=None) -> tuple[str, int | None, str | None]:
    """A session's last printed line, the minutes since it wrote, and the line
    of a dialog open on its screen (`dispatch.dialog_line`, the one
    recogniser, below the input line `pattern` — `dispatch.prompt_pattern`,
    what `say` reads) — looked for only on a live tmux window: a detached
    `claude -p` run never shows one, a tool it may not use is refused there (#377)."""
    if not (rec.get("tmux_window") and rec.get("alive") and rec.get("runner") != "detached"
            and hasattr(_dispatch, "dialog_line")):
        last, since = _dispatch.last_output(rec)
        return last, since, None
    tail, since = _dispatch.last_output(rec, PROMPT_LINES)
    lines = tail.splitlines()
    found = _dispatch.dialog_line(lines, pattern) if pattern is not None else _dispatch.dialog_line(lines)
    return (lines[-1] if lines else ""), since, found


def reviews_today(root: Path) -> dict:
    today = _dt.date.today().isoformat()
    jdir = root / _review.JOURNAL_DIR
    passes: dict[str, int] = {}
    blocks: dict[str, int] = {}
    if jdir.is_dir():
        for f in jdir.glob("**/*.md"):
            if today not in f.name:
                continue
            records, _errors = _review.parse_review_lines(f.read_text(encoding="utf-8", errors="replace"))
            for _ln, rec in records:
                target = passes if rec.get("verdict") == "pass" else blocks
                target[rec["work"]] = target.get(rec["work"], 0) + 1
    return {"date": today, "pass": passes, "block": blocks}


def red_gates(root: Path) -> list[dict]:
    """The runner's red ledger: one `<gate> <first red day> [<reason>]` line per
    red gate. The one reader of that file besides the runner; the reason is
    there when the runner knew it (a gate killed by its timeout names the slow
    phase)."""
    gitdir = _git(root, "rev-parse", "--git-dir")
    if not gitdir:
        return []
    g = Path(gitdir.strip())
    if not g.is_absolute():
        g = root / g
    ledger = g / "process-red-ledger"
    if not ledger.is_file():
        return []
    out: list[dict] = []
    today = _dt.date.today()
    for ln in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        if " " not in ln:
            continue
        gate, rest = ln.split(" ", 1)
        day, _sep, reason = rest.strip().partition(" ")
        try:
            age = (today - _dt.date.fromisoformat(day)).days
        except ValueError:
            age = 0
        out.append({"gate": gate, "since": day, "age_days": age, "reason": reason.strip()})
    return out


# --- balance: how much of what lands is process ---------------------------------

# process records and the process itself — what a change to the product does not touch
PROCESS_PATHS = (".process-work/", "docs/process/", "scripts/process/", ".githooks/", ".claude/",
                 ".github/prompts/", ".github/instructions/", ".specify/", "specs/")
PROCESS_FILES = (".copier-answers.yml", ".process-owned", ".pre-commit-config.yaml",
                 "CLAUDE.md", "AGENTS.md")
BALANCE_DAYS = 7
# above this share of process-only commits, with enough of them to judge, the
# process outweighs the product (downstream: 47 % process-only against 19 %
# product in two weeks, and the steward's time over 90 % process)
PROCESS_HEAVY_SHARE = 0.4
PROCESS_SHARE_WEEKS = 4  # the weeks `process_kpis.py share` judges the share over
BALANCE_MIN_COMMITS = 20


def process_share_limit(root: Path) -> tuple[float, int]:
    """(max, weeks): the process-only share of commits above which the process outweighs
    the product, and the weeks `share` judges it over — `steering.process_share_max` (0–1)
    and `steering.process_share_window_weeks` from the mandate, each falling back on its
    own to PROCESS_HEAVY_SHARE and PROCESS_SHARE_WEEKS. A wrong type is ignored, never
    guessed. The one owner of the limit: the tower's finding takes the max, `share` both."""
    from mandate import steering  # noqa: PLC0415 — the block's one reader
    conf, _problems = steering(root)
    return conf.get("process_share_max", PROCESS_HEAVY_SHARE), conf.get("process_share_window_weeks", PROCESS_SHARE_WEEKS)


def is_process_path(rel: str) -> bool:
    return rel.startswith(PROCESS_PATHS) or rel in PROCESS_FILES


def classify_commit(files: set[str]) -> str:
    """`process` (only process paths), `product` (none) or `mixed`; no files: `empty`."""
    if not files:
        return "empty"
    proc = sum(is_process_path(f) for f in files)
    return "process" if proc == len(files) else "product" if proc == 0 else "mixed"


def _commits_since(root: Path, ref: str, since: str, until: str | None, *extra: str) -> list[set[str]] | None:
    window = [f"--since={since}"] + ([f"--until={until}"] if until else [])
    out = _git(root, "log", ref, *window, "-z", "--name-only", "--format=%x01%H", *extra)
    if out is None:
        return None
    commits: list[set[str]] = []
    for field in out.split("\0"):
        if field.startswith("\x01"):  # `\x01<sha>`, then its names, the first after a newline
            commits.append(set())
            continue
        field = field.lstrip("\n")
        if field and commits:
            commits[-1].add(field)
    return commits


def balance(root: Path, ref: str | None, days: int = BALANCE_DAYS, offset: int = 0) -> dict | None:
    """What landed on the integration branch in `days` ending `offset` days ago:
    commits by process-only / mixed / product, and the first-parent changes
    (merges included, as their diff to main) that carried product code."""
    if not ref:
        return None
    since, until = f"{days + offset} days ago", (f"{offset} days ago" if offset else None)
    commits = _commits_since(root, ref, since, until, "--no-merges")
    landed = _commits_since(root, ref, since, until, "--first-parent", "-m")
    if commits is None or landed is None:
        return None
    kinds = {"process": 0, "mixed": 0, "product": 0}
    for files in commits:
        kind = classify_commit(files)
        if kind in kinds:
            kinds[kind] += 1
    return {"days": days, "commits": sum(kinds.values()), **kinds,
            "landed": len(landed), "landed_product": sum(classify_commit(f) in ("product", "mixed")
                                                         for f in landed)}


def issue_branch_commits(root: Path, issue: int, since: datetime | None) -> int | None:
    """The commits on the branches that carry `issue` in their name (`check_review.branch_issue`),
    local and remote: per branch `--no-merges <branch> --not <integration>`, authored at or after
    `since` (every one without it). A local branch and its remote copy after a rebase are one
    commit each, told by `git patch-id --stable`; a commit without a diff counts by its SHA.
    None when there is no integration branch or git cannot read a branch. The one count for
    `process_kpis.py intake` (v2.96) and the growth note of dispatch (v2.97)."""
    ref = integration_ref(root)
    if not ref:
        return None
    names = (_git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/", "refs/remotes/") or "").split()
    shas: set[str] = set()
    for name in names:
        if name == ref or _review.branch_issue(name) != str(issue):
            continue
        out = _git(root, "log", "--no-merges", "--format=%H %at", name, "--not", ref)
        if out is None:
            return None
        for line in out.splitlines():
            sha, _, at = line.partition(" ")
            if at.isdigit() and (since is None or int(at) >= since.timestamp()):
                shas.add(sha)
    if not shas:
        return 0
    try:
        show = subprocess.run(["git", "-C", str(root), "--no-optional-locks", "show", "--no-color", "--no-ext-diff",
                               "--no-textconv", "-p", "--format=commit %H", *sorted(shas)],
                              capture_output=True, timeout=60, env=git_environment())
        ids = subprocess.run(["git", "-C", str(root), "patch-id", "--stable"], input=show.stdout,
                             capture_output=True, timeout=60, env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if show.returncode != 0 or ids.returncode != 0:
        return None
    patches: dict[str, str] = {}
    for line in ids.stdout.decode(errors="replace").splitlines():
        patch, _, sha = line.partition(" ")
        patches[sha.strip()] = patch
    return len(set(patches.values())) + sum(1 for s in shas if s not in patches)


def lanes(root: Path) -> list[str]:
    """The lane status lines (`testing_config.lane_status` owns where they come from)."""
    import testing_config  # noqa: PLC0415

    return testing_config.lane_status(root, env=git_environment())


def latest_reports(root: Path, *, remote: bool = False, states: tuple[str, ...] | None = None,
                   skip=None, rows: list[dict] | None = None) -> list[dict]:
    """The latest report per worker, newest first. With `states`, the latest
    among those states only — the train's hold reads `blocked` past a later
    `idle` or `planned` (#326). `skip(rec)` true leaves a record out as if it
    were never written — the hold reads past the train's own `blocked`."""
    latest: dict[str, dict] = {}
    if rows is None:
        rows = _report.read_reports(root, remote=remote)
    for rec in sorted(rows, key=lambda r: r.get("epoch", 0)):
        if (states is None or rec.get("state") in states) and not (skip and skip(rec)):
            latest[rec["worker"]] = rec
    now = time.time()
    out = []
    for rec in sorted(latest.values(), key=lambda r: r.get("epoch", 0), reverse=True):
        rec = dict(rec)
        rec["minutes_ago"] = int((now - rec.get("epoch", now)) // 60)
        out.append(rec)
    return out


# --- in progress (v2.97 B2): one rule, for the WIP limit of dispatch and `process_kpis.py intake` ---

# a worker whose last report says this holds no issue; `review-pass` holds one (the work waits for
# the train) — `PARKED` is the rule of a live session's silence, not of this
REPORT_OVER = ("done", "idle", "failed")
# no report and no dispatch record of an issue for this long: dormant — shown, never counted.
# "stale" stays the rule of a silent live session (`quiet_too_long`, STALE_MINUTES)
DORMANT_DAYS = 14
FETCH_TIMEOUT_S = 15  # the deadline of the fetch before the count (dispatch: also of its sync)
UNDERCOUNT_NOTE = "other hosts not read — may undercount"
MERGE_WALK_CAP = 2000
MERGE_READ_ERRORS = (process_git.GitReadError, OSError, subprocess.TimeoutExpired, UnicodeError)


class VerifiedMerge(NamedTuple):
    label: str
    sha: str
    origin_heads: dict[str, str] | None  # successful advertisement, or None without origin


MergeSnapshot = VerifiedMerge | str


class Landing(NamedTuple):
    fact: str


def _landing_candidates(root: Path) -> tuple[str, ...]:
    defaults = [name for name in _review._remote_defaults(root) if name.startswith("origin/")]
    return tuple(dict.fromkeys([*defaults, *(f"origin/{n}" for n in _review.INTEGRATION_NAMES)]))


def _has_origin(root: Path) -> bool:
    return "origin" in _merge_git(root, "remote").splitlines()


def _merge_git(root: Path, *args: str, timeout: float = FETCH_TIMEOUT_S) -> str:
    result = process_git.git_run(root, *args, timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if result.returncode or result.stderr:
        raise process_git.GitReadError(f"git {args[0]}: {result.stderr.strip()[:200] or result.returncode}")
    return result.stdout


def merge_snapshot(root: Path, *, refreshed: bool) -> MergeSnapshot:
    """Pin one verified integration commit or describe why the count stays conservative."""
    try:
        return _merge_snapshot(root, refreshed=refreshed)
    except MERGE_READ_ERRORS as exc:
        return f"integration snapshot unreadable ({exc}) — check git refs and fetch origin"


def _merge_snapshot(root: Path, *, refreshed: bool,
                    advertised: dict[str, str] | None = None) -> MergeSnapshot:
    origin = _has_origin(root)
    if advertised is not None and not origin:
        return "origin changed during refresh — counted; check git remote -v"
    if origin and not refreshed:
        return "refresh failed — counted; check git fetch origin"
    if not _review._history_unaltered(root):
        return "shallow or grafted history — git fetch --unshallow; check info/grafts"
    for label in _landing_candidates(root):
        if origin:
            branch = label.removeprefix("origin/")
            if advertised is not None and branch not in advertised:
                continue
            sha = _review.landing_ref(root, label)
            if sha and advertised is not None and sha != advertised[branch]:
                return f"refresh failed — {label} changed during refresh; check git fetch origin"
        else:
            label = label.removeprefix("origin/")
            sha = _review._commit_sha(root, f"refs/heads/{label}")
        if sha and _review.GIT_SHA.fullmatch(sha):
            if origin and advertised is None:
                return "origin advertisement unreadable — counted; check git ls-remote origin"
            return VerifiedMerge(label, sha, advertised)
    return "no integration ref landing_ref accepts — counted (custom default: R1); check git remote set-head origin -a"


def refresh_merge_snapshot(root: Path) -> MergeSnapshot:
    """Pin origin's integration and worker tips from the same advertisement."""
    try:
        if not _has_origin(root):
            return merge_snapshot(root, refreshed=False)
        names = _landing_candidates(root)
        advertised = {}
        for line in _merge_git(root, "ls-remote", "--refs", "origin", "refs/heads/*").splitlines():
            sha, _, ref = line.partition("\t")
            branch = ref.removeprefix("refs/heads/")
            if not _review.GIT_SHA.fullmatch(sha) or branch == ref or not branch or branch in advertised:
                raise process_git.GitReadError("invalid origin branch advertisement")
            advertised[branch] = sha
        # An explicit refspec for an absent main/master makes the whole fetch fail.
        refspecs = [f"+refs/heads/{branch}:refs/remotes/{label}" for label in names
                    if (branch := label.removeprefix("origin/")) in advertised]
        if refspecs:
            _merge_git(root, "fetch", "--quiet", "--atomic", "origin", *refspecs)
        return _merge_snapshot(root, refreshed=True, advertised=advertised)
    except MERGE_READ_ERRORS as exc:
        return f"refresh failed — counted ({exc}); check git fetch origin"


def _branch_tip_refs(root: Path, worker: str) -> list[str]:
    refs = {f"refs/heads/{worker}", f"refs/remotes/origin/{worker}"}
    listed = _merge_git(root, "for-each-ref", "--format=%(refname)", *sorted(refs))
    tips = refs.intersection(listed.splitlines())
    # for-each-ref silently hides a symbolic ref whose target has disappeared.
    for ref in sorted(refs - tips):
        symbolic = process_git.git_run(root, "symbolic-ref", "--quiet", "--no-recurse", ref,
                                      timeout=FETCH_TIMEOUT_S)
        if symbolic.returncode != 1 or symbolic.stderr:
            raise process_git.GitReadError(f"current tip {ref} unreadable; check git show-ref {ref}")
    return sorted(tips)


def landed(root: Path, word: dict, snap: VerifiedMerge) -> Landing | None | str:
    """Positive ancestry of both the reported and current tips, with keep-open checks."""
    head = word.get("head")
    if not isinstance(head, str) or not _review.GIT_SHA.fullmatch(head) or word.get("own") is not True:
        return None
    label, sha, origin_heads = snap
    worker = word["worker"]
    try:
        ancestry = _review._ancestry(root, head, sha)
        if ancestry is False:
            return None
        if ancestry is None:
            return "reported head ancestry unreadable; check git fetch origin"
        refs = _branch_tip_refs(root, worker)
        tips = [(ref, _review._commit_sha(root, ref)) for ref in refs]
        if origin_heads is not None:
            tip = origin_heads.get(worker)
            if tip is not None:
                tips.append((f"origin/{worker}", tip))
        elif f"refs/heads/{worker}" not in refs:
            return f"current tip {worker} absent; check git show-ref"
        for ref, tip in tips:
            ancestry = _review._ancestry(root, tip, sha) if tip else None
            if ancestry is False:
                return None
            if ancestry is None:
                return f"current tip {ref} unreadable; check git show-ref {ref}"
        plans = _review.record_texts(root, ("plan", "spec-plan"), ref=sha)
        if plans is None:
            return "integration plans unreadable; check git fetch origin"
        issue = _issue_number(word.get("issue"))
        if any(issue in _review.local_issue_numbers(text) for _, text in plans):
            return None
        subjects = _merge_git(root, "log", "--ancestry-path", f"--max-count={MERGE_WALK_CAP + 1}",
                              "--format=%x1e%B", f"{head}..{sha}", "--")
        if subjects.count("\x1e") > MERGE_WALK_CAP:
            return "ancestry walk over 2000 commits; check git log --ancestry-path"
        for line in subjects.splitlines():
            if re.match(r"^\s*Refs\s", line, re.IGNORECASE) and re.search(rf"(?<![\w/])#{issue}\b", line):
                return None
    except MERGE_READ_ERRORS as exc:
        return f"landing unreadable ({exc}); check git fetch origin"
    return Landing(f"head {head[:10]} and branch tip on {label} {sha[:10]}")


def _issue_number(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else None


def _epoch_of(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _track_of(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def issue_facts(root: Path, issue: int, *, reports: list[dict] | None = None,
                recs: list[dict] | None = None) -> tuple[str | None, float | None]:
    """(track, claim) of one issue, the one rule for `in_progress` and dispatch. The track: the phase
    history `phases/<issue>.json`, else the newest report or dispatch record of the issue that names
    one, else None (untracked). The claim: the earliest phase start of any branch in the history,
    else the issue's earliest report (every host's, as last fetched), else None; no `gh`.
    `reports` and `recs` are the issue's own, when the caller has read them."""
    import dispatch as _dispatch  # noqa: PLC0415 — the phase histories' owner
    if reports is None:
        reports = [r for r in _report.read_reports(root, remote=True) if _issue_number(r.get("issue")) == issue]
    if recs is None:
        recs = [r for r in _dispatch._record_files(root) if _issue_number(r.get("issue")) == issue]
    history = _dispatch.issue_history(root, issue)
    named = [(_epoch_of(r.get("epoch")), t) for r in reports if (t := _track_of(r.get("track")))] + [
        (_epoch_of(r.get("started")), t) for r in recs if (t := _track_of(r.get("track")))]
    track = _dispatch.history_track(history) or (max(named, key=lambda x: x[0])[1] if named else None)
    starts = _dispatch.history_starts(history)
    claimed = min(starts) if starts else (min(_epoch_of(r.get("epoch")) for r in reports) if reports else None)
    return track, claimed


def in_progress(root: Path, *, fetch: bool = True, now: float | None = None,
                timeout: float = FETCH_TIMEOUT_S, snapshot: MergeSnapshot | None = None) -> dict:
    """The issues in progress over every host, the one rule (v2.97; it replaces the reading of
    v2.96 `intake`): the issue of each worker's last report whose state is not `done`, `idle` or
    `failed`, and the issue of a dispatch record no report of its branch followed since its start
    (a hand-over to another host, `state: remote`, among them). An issue with neither a report nor
    a record for DORMANT_DAYS is `dormant`: listed apart, not counted.

    Per issue: its `track` (the phase history `phases/<issue>.json`, else the newest report or
    record of the issue that names one; None is untracked and counts against no track), its claim
    (`claimed`: the earliest phase start of any branch in the history, else its earliest report),
    the newest word (`state`, `worker`, `host`, `source` report|record, `remote`) and `last`, the
    epoch of its newest report or record. `fetch` first fetches the other hosts' published reports
    (`report.fetch_reports`, `timeout` s); without it they are read as last fetched. `hosts` gives
    the age in minutes of each other host's newest report, `notes` what the count may miss.
    Reads `dispatch.records` and `report.read_reports` directly — never `sessions` — and no `gh`."""
    import dispatch as _dispatch  # noqa: PLC0415 — the records' and phase histories' owner
    now = time.time() if now is None else now
    fetched = _report.fetch_reports(root, timeout=timeout) if fetch else None
    own = _report.host_name()
    reports = sorted(_report.read_reports(root, remote=True), key=lambda r: _epoch_of(r.get("epoch")))
    recs = [r for r in _dispatch.records(root) if _issue_number(r.get("issue")) is not None]
    by_branch = {r["branch"]: r for r in recs}
    latest: dict[str, dict] = {}
    for rec in reports:
        latest[rec["worker"]] = rec
    word: dict[int, dict] = {}
    overtaken: list[dict] = []
    landing_notes: list[str] = []
    notes = [UNDERCOUNT_NOTE] if fetched is False else []
    if snapshot is None:
        notes.append("landing not checked (no fresh fetch)")
    elif isinstance(snapshot, str):
        notes.append(f"merge facts not read: {snapshot}")

    def take(n: int, seen: dict) -> None:
        if n not in word or seen["last"] >= word[n]["last"]:
            word[n] = seen

    for worker, rec in latest.items():
        n = _issue_number(rec.get("issue"))
        if n is None and worker in by_branch:  # a report without --issue: the session's issue
            n = _issue_number(by_branch[worker].get("issue"))
        if n is None or rec.get("state") in REPORT_OVER:
            continue
        host = str(rec.get("host") or "")
        if isinstance(snapshot, VerifiedMerge):
            fact = landed(root, {**rec, "issue": n}, snapshot)
            if isinstance(fact, Landing):
                overtaken.append({"issue": n, "worker": worker, "host": host, "state": rec["state"],
                                   "epoch": _epoch_of(rec.get("epoch")), "fact": fact.fact})
                continue
            if isinstance(fact, str):
                landing_notes.append(f"merge fact unknown for #{n} {worker} ({fact})")
        elif (isinstance(snapshot, str) and rec.get("own") is True
              and isinstance(rec.get("head"), str) and _review.GIT_SHA.fullmatch(rec["head"])):
            landing_notes.append(f"merge fact unknown for #{n} {worker} ({snapshot})")
        take(n, {"state": rec.get("state"), "worker": worker, "host": host, "source": "report",
                 "remote": host != own, "last": _epoch_of(rec.get("epoch"))})
    for rec in recs:
        if _dispatch.session_report(rec, reports) is not None:
            continue  # its branch reported since: that word decides
        take(int(_issue_number(rec["issue"]) or 0), {
            "state": rec.get("state"), "worker": rec["branch"], "host": None if rec.get("remote") else own,
            "source": "record", "remote": rec.get("remote") is True, "last": _epoch_of(rec.get("started"))})
    counted: list[dict] = []
    dormant: list[dict] = []
    for n in sorted(word):
        mine = [r for r in reports if _issue_number(r.get("issue")) == n]
        theirs = [r for r in recs if _issue_number(r.get("issue")) == n]
        last = max([_epoch_of(r.get("epoch")) for r in mine] + [_epoch_of(r.get("started")) for r in theirs]
                   + [word[n]["last"]])
        track, claimed = issue_facts(root, n, reports=mine, recs=theirs)
        entry = {"issue": n, "track": track, **word[n], "claimed": claimed, "last": last}
        (dormant if now - last > DORMANT_DAYS * 86400 else counted).append(entry)
    hosts: dict[str, int] = {}
    for rec in reports:
        host = str(rec.get("host") or "")
        if host and host != own:
            hosts[host] = max(0, int((now - _epoch_of(rec.get("epoch"))) // 60))
    notes += landing_notes + [f"host {h} as of {m} min ago" for h, m in sorted(hosts.items())]
    return {"in_progress": counted, "dormant": dormant, "fetched": fetched, "hosts": hosts, "notes": notes,
            "landed": overtaken, "landing_notes": landing_notes,
            "merge_ref": snapshot.label if isinstance(snapshot, VerifiedMerge) else None}


WIP_OVERRIDE_DAYS = 7


def _wip_overrides(root: Path, days: int = WIP_OVERRIDE_DAYS) -> Counter:
    """The WIP overrides dispatch logged (`gate_events`, `gate="wip"`) in the last `days`, per track."""
    import gate_events  # noqa: PLC0415
    path = gate_events.events_path(root)
    since = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=days)
    out: Counter = Counter()
    for name in ((path.name + ".1", path.name) if path else ()):
        try:
            lines = (path.parent / name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
                when = _dt.datetime.fromisoformat(str(row.get("ts")))
            except (ValueError, AttributeError):
                continue
            if (row.get("gate") == "wip" and row.get("outcome") == "override" and when.tzinfo
                    and when >= since and isinstance(row.get("track"), str)):
                out[row["track"]] += 1
    return out


def wip(root: Path, *, snapshot: MergeSnapshot | None = None, notes: list[str] | None = None) -> list[dict]:
    """One row per track of the mandate's `steering` block — its limit, the issues in progress on it
    (`in_progress`, as last fetched) and the WIP overrides of the last 7 days — plus `untracked`
    when work carries no track. [] without the block. The tower decides nothing: dispatch refuses."""
    import mandate as optimize  # noqa: PLC0415 — the steering block's one reader
    settings, _problems = optimize.steering(root)
    if not optimize.holds_wip(settings):  # no WIP limit: nothing is published, nothing to count
        return []
    seen = in_progress(root, fetch=False, snapshot=snapshot)
    if notes is not None:
        notes.extend(seen["landing_notes"])
    work = seen["in_progress"]
    overrides = _wip_overrides(root)
    by_track: dict[str, list[dict]] = {}
    for row in seen["landed"]:
        track, _claimed = issue_facts(root, row["issue"])
        by_track.setdefault(track or "untracked", []).append(row)
    names = list(dict.fromkeys([*(settings.get("tracks") or {}), optimize.PROCESS_TRACK,
                                *sorted(e["track"] for e in work if e["track"]),
                                *(track for track in by_track if track != "untracked")]))
    rows = []
    for name in names:
        key = "process_issues_in_progress" if name == optimize.PROCESS_TRACK else "wip_per_track"
        rows.append({"track": name, "limit": settings.get(key),
                     "in_progress": sorted(e["issue"] for e in work if e["track"] == name),
                     "overrides_7d": overrides.get(name, 0)})
    loose = sorted(e["issue"] for e in work if not e["track"])
    if loose or "untracked" in by_track:
        rows.append({"track": "untracked", "limit": None, "in_progress": loose, "overrides_7d": 0})
    dormant = sorted(e["issue"] for e in seen.get("dormant") or [])
    if dormant:  # shown apart, never counted: silent for DORMANT_DAYS
        rows.append({"track": "dormant", "limit": None, "in_progress": dormant, "overrides_7d": 0})
    for row in rows:
        if facts := by_track.get(row["track"]):
            row["landed"] = facts
    return rows


# --- the train's hold (#326): one owner, read by the train and shown here (#336) -----------

# the report states that hold a branch (`blocked`) or release it (#326)
HOLD_STATES = ("blocked", "pushed", "review-pass")
# the note the train's own `blocked` starts with (a conflict, red with it aboard):
# it describes a run, not the branch — a conflict with a passenger that never
# landed would hold for nothing — so the hold reads past it. Writer and reader.
TRAIN_DROP_NOTE = "dropped from train"


def _train_written(rec: dict) -> bool:
    return rec.get("state") == "blocked" and str(rec.get("note") or "").startswith(TRAIN_DROP_NOTE)


def train_holds(root: Path, *, rows: list[dict] | None = None) -> dict[str, dict]:
    """The branches the train holds, as {worker: its `blocked` record}: the latest
    word among `blocked`, `pushed` and `review-pass` is `blocked` — this host's
    reports and the ones other hosts published (`refs/process/reports/*`, local
    refs: no network; `fetch_reports` brings them). `idle` (what `dispatch stop`
    writes) and `planned` neither hold nor release, nor does the train's own
    `blocked` (TRAIN_DROP_NOTE). Always with the published refs: a tower without
    `--remote` showed `idle` where the train held (#336)."""
    return {r["worker"]: r for r in latest_reports(root, remote=True, states=HOLD_STATES, skip=_train_written,
                                                   rows=rows)
            if r["state"] == "blocked"}


def report_identity(rec: dict) -> tuple:
    """A report as the train remembers it at boarding: who, when (as written, never
    compared with a clock), what, why."""
    # strings only: another host's ref is data, and an unhashable field must not crash the
    # train (refute v2.90)
    return (str(rec.get("worker")), str(rec.get("epoch")), str(rec.get("state")), str(rec.get("note") or ""),
            str(rec.get("host") or ""))


STALE_BLOCKED_HOURS = 24


def blocked_view(root: Path, rec: dict, *, now: float, reports: list[dict] | None,
                 recs: list[dict] | None, ref: MergeSnapshot | None, worktrees: list[dict]) -> dict:
    """Display newer facts without changing the report or the train's hold rules."""
    import dispatch
    import owner_questions as oq

    cls = _report.blocked_class(rec)
    worker = rec["worker"]
    epoch = _epoch_of(rec.get("epoch"))
    age = int(max(0.0, now - epoch) // 3600) if epoch else None
    superseded, unread = [], []
    line = f"{worker}@{rec.get('host') or '?'} {rec.get('ts') or epoch}: {str(rec.get('note') or '')[:120]}"
    view = {"class": cls, "age_hours": age, "firm": rec.get("by") == "steward",
            "superseded": superseded, "unread": unread, "line": line}
    if reports is None:
        unread.append("later reports: unreadable")
    else:
        later = [row for row in reports if row.get("worker") == worker
                 and _epoch_of(row.get("epoch")) > epoch
                 and row.get("state") in ("planned", "idle", "done", "failed", "started")]
        if later:
            latest = max(later, key=lambda row: row["epoch"])
            superseded.append(f"later {latest['state']} from {latest.get('host') or '?'}")
    question_place = None
    wt = next((w for w in worktrees if w.get("branch") == worker and w.get("path")), None)
    if wt is not None:
        try:
            path = Path(wt["path"])
            head = _review._commit_sha(path, f"refs/heads/{worker}")
            hit = oq._grep(dispatch, path, head, oq.NEED_MARK) if head else None
            if hit is True:
                plans = oq.own_plan_texts(path, head, worker, dispatch)
                if plans is None:
                    unread.append("own plans: unreadable")
                else:
                    for rel, content in plans:
                        if opened := _review.open_questions(content):
                            line_number = content.count("\n", 0, opened[0].start(1)) + 1
                            question_place = f"{rel}:{line_number}"
                            view["class_read"] = "decision"
                            break
            elif hit is not False:
                unread.append("own plans: unreadable")
        except (Exception, SystemExit):
            unread.append("own plans: unreadable")
    head = rec.get("head")
    if isinstance(head, str) and _review.GIT_SHA.fullmatch(head):
        try:
            if not _review._history_unaltered(root):
                raise process_git.GitReadError("unaltered history required")
            for tip in _branch_tip_refs(root, worker):
                tip_sha = _review._commit_sha(root, tip)
                if not tip_sha:
                    raise process_git.GitReadError("unreadable branch tip")
                if int(_merge_git(root, "rev-list", "--count", f"{head}..{tip_sha}", "--")) > 0:
                    superseded.append(f"commits after reported head on {tip}")
        except (*MERGE_READ_ERRORS, ValueError):
            unread.append("branch commits: unreadable")
    if isinstance(ref, VerifiedMerge):
        fact = landed(root, rec, ref)
        if isinstance(fact, Landing):
            superseded.append(fact.fact)
        elif isinstance(fact, str):
            unread.append(f"landing: unreadable ({fact})")
    elif isinstance(ref, str):
        unread.append(f"landing: unreadable ({ref})")
    if recs is None:
        unread.append("newer dispatch session: unreadable")
    elif any(row.get("branch") == worker and _epoch_of(row.get("started")) > epoch for row in recs):
        superseded.append("newer dispatch session")
    stale = not view["firm"] and (bool(superseded) or (age is not None and age >= STALE_BLOCKED_HOURS))
    view["stale"], view["who"] = stale, ""
    if stale:
        if cls == "decision" and isinstance(qid := rec.get("question"), str) and oq.ID.fullmatch(qid):
            view["who"] = (f"the owner answers q={qid} (owner_questions.py answer); "
                           "the controller resumes eligible work once its session ended")
        elif cls == "decision" or view.get("class_read") == "decision":
            where = f" in {question_place}" if question_place else ""
            view["who"] = f"the steward routes the question{where} to the owner"
        else:
            view["who"] = "the steward decides: the worker reports again after the fix, or the hold stays"
    return view


def blocked_display(view: dict) -> str:
    facts = "; ".join(view["superseded"]) or "no newer fact"
    age = f"{view['age_hours']} h" if view["age_hours"] is not None else "age unknown"
    return f"{age} [class {view['class']}]; {facts}; {view['line']}; {view['who']}"


def blocked_views(root: Path, rows: list[dict], *, now: float,
                  ref: MergeSnapshot | None = None, inventory: list[dict] | None = None) -> dict:
    """One read of report, worktree and record evidence for all display rows."""
    if not rows:
        return {}
    import dispatch

    try:
        reports = _report.read_reports(root, remote=True, strict=True)
    except _report.ReportReadError:
        reports = None
    records = dispatch._record_files(root, strict=True)
    recs = None if records.scan_error else records
    inventory = worktrees(root) if inventory is None else inventory
    unique = {report_identity(row): row for row in rows}
    return {identity: blocked_view(root, row, now=now, reports=reports, recs=recs, ref=ref, worktrees=inventory)
            for identity, row in unique.items()}


def report_ids(root: Path, *, rows: list[dict] | None = None) -> frozenset:
    """The identities of every report the hold reads (`train_holds`'s sources), plus a
    marker per host whose reports were read — a host first seen later brings its whole
    history, which is no news of this run (refute v2.90)."""
    recs = _report.read_reports(root, remote=True) if rows is None else rows
    return frozenset([report_identity(r) for r in recs] + [("@host", str(r.get("host") or "")) for r in recs])


def held_since(root: Path, seen: frozenset, *, rows: list[dict] | None = None) -> dict[str, dict]:
    """Who must leave a train before its push (#335), as {worker: the record that
    holds it}: an effective hold now (`train_holds`), or a `blocked` that was not
    among `seen` (`report_ids` at boarding), from a host whose reports boarding read —
    even when a release followed: that release is for the worker's new tip, not for
    the one the train boarded; a host first read now counts by its effective holds
    only. The
    sets are compared, never another host's clock. The train's own `blocked`
    holds nothing."""
    held = dict(train_holds(root, rows=rows))
    if rows is None:
        rows = _report.read_reports(root, remote=True)
    for rec in sorted(rows, key=lambda r: r.get("epoch", 0)):
        host = str(rec.get("host") or "")
        # this host's own file is always read: its records are never "first seen"
        known_host = host == _report.host_name() or ("@host", host) in seen
        if (rec.get("state") == "blocked" and not _train_written(rec) and known_host
                and report_identity(rec) not in seen):
            held.setdefault(rec["worker"], rec)
    return held


def live_holds(root: Path, ref: str | None) -> list[dict]:
    """`train_holds` for the branches the train would consider — local, not the
    integration branch, not a train's own, ahead of `ref`. A merged or deleted
    branch's hold is history."""
    if not ref:
        return []
    names = set((_git(root, "for-each-ref", "--format=%(refname)", "refs/heads/") or "").split())
    integration = set(INTEGRATION_NAMES) | {ref.removeprefix("origin/")}
    out = []
    for worker, rec in sorted(train_holds(root).items()):
        if f"refs/heads/{worker}" not in names or worker in integration or worker.startswith("train/"):
            continue
        counts = (_git(root, "rev-list", "--left-right", "--count", f"{ref}...refs/heads/{worker}") or "").split()
        if len(counts) == 2 and counts[1].isdigit() and int(counts[1]) > 0:
            out.append(rec)
    return out


ELSEWHERE_DAYS = 14


def remote_branches(root: Path, ref: str | None, local_branches: set[str],
                    max_age_days: int = ELSEWHERE_DAYS) -> tuple[list[dict], int]:
    """Branches on origin that no local worktree carries: work in flight on
    another host. Same shape as a worktree entry, so overlaps and the stale
    finding treat them alike. A branch whose last commit is older than
    `max_age_days` is not in flight, it is residue (observed downstream:
    July branches thousands of commits behind) — counted, not listed."""
    if not ref or not ref.startswith("origin/"):
        return [], 0
    out: list[dict] = []
    old = 0
    local_heads = set()
    for line in (_git(root, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("HEAD "):
            local_heads.add(line.split(" ", 1)[1].strip())
    upstreams = set((_git(root, "for-each-ref", "--format=%(upstream:short)", "refs/heads/") or "").split())
    names = (_git(root, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/remotes/origin/") or "").splitlines()
    for entry in names:
        full, _, sha = entry.partition(" ")
        b = full.replace("origin/", "", 1)
        if not b or b == "HEAD" or full in _review.integration_refs(root) or b.startswith("train/") or b in local_branches:
            continue
        if sha in local_heads or full in upstreams:
            continue  # a local worktree carries this tip under another name, or tracks it
        counts = _git(root, "rev-list", "--left-right", "--count", f"{ref}...{full}")
        if not counts:
            continue
        behind, ahead = (counts.split() + ["0", "0"])[:2]
        if int(ahead) == 0:
            continue
        last = _git(root, "log", "-1", "--format=%ct", full)
        minutes = int((time.time() - int(last.strip())) // 60) if last and last.strip().isdigit() else 0
        if minutes > max_age_days * 24 * 60:
            old += 1
            continue
        # -z, as paths_in_flight reads the local worktrees: a quoted remote
        # name never meets its local twin (refutation: the overlap vanished)
        files = _review._names(_review._git_bytes(root, "diff", "--name-only", "-z", f"{ref}...{full}"))
        out.append({"branch": b, "remote": True, "ahead": int(ahead), "behind": int(behind),
                    "in_flight": sorted(files or ()), "dirty": 0,
                    "minutes_since_commit": minutes, **({"in_flight_unknown": True} if files is None else {})})
    return out, old


# --- stale: no commit, no report ------------------------------------------------------

def quiet_too_long(minutes_since_commit: int | None, report_minutes_ago: int | None,
                   report_state: str | None, stale_minutes: int,
                   status_minutes_ago: int | None = None, *,
                   activity_minutes_ago: int | None = None) -> bool:
    """The one owner of "stale": no commit, no report and no status-file update
    (a cell's `status_file`, #270) for `stale_minutes`, and not parked on a
    waiting state (`PARKED`). No report or status file at all is quiet; an
    unknown commit age is not. The `stale-worker` finding asks it of a
    worktree, `--wait` of a live session (`stale_sessions`), which also passes
    a supervised run's newest stream-log write (`activity_minutes_ago`; None:
    no signal)."""
    if report_state in PARKED:
        return False
    return ((minutes_since_commit or 0) >= stale_minutes
            and (report_minutes_ago is None or report_minutes_ago >= stale_minutes)
            and (status_minutes_ago is None or status_minutes_ago >= stale_minutes)
            and (activity_minutes_ago is None or activity_minutes_ago >= stale_minutes))


def status_age(path: str | None, now: float) -> int | None:
    """Minutes since a worker's status file says it was `updated_at` — a harness
    that writes events but no commits proves it is alive this way (#270). None
    where there is no file or no readable time: no signal, never a fresh one."""
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(str(data["updated_at"]).replace("Z", "+00:00"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    # a naive stamp is local time (`timestamp()` reads it so); a stamp from the future
    # beyond clock skew is a wrong clock, not a fresh sign of life
    ago = now - stamp.timestamp()
    if ago < -CLOCK_SKEW_SECONDS:
        return None
    return max(0, int(ago // 60))


def resolve_stale_minutes(root: Path, given: int | None = None) -> int:
    """The quiet budget: `--stale-minutes`, else PROCESS_STALE_MINUTES, else
    the policy's `stale_minutes` (dispatch owns the policy), else 60."""
    return _resolve_minutes(root, given, "PROCESS_STALE_MINUTES", "stale_minutes", STALE_MINUTES)


def resolve_prompt_minutes(root: Path, given: int | None = None) -> int:
    """How long a permission prompt may stand: `--prompt-minutes`, else
    PROCESS_PROMPT_MINUTES, else the policy's `prompt_minutes`, else 3."""
    return _resolve_minutes(root, given, "PROCESS_PROMPT_MINUTES", "prompt_minutes", PROMPT_MINUTES)


def resolve_hold_alarm_minutes(root: Path, given: int | None = None) -> int:
    return _resolve_minutes(root, given, "PROCESS_HOLD_ALARM_MINUTES", "hold_alarm_minutes", HOLD_ALARM_MINUTES)


def _resolve_minutes(root: Path, given: int | None, env_name: str, policy_key: str, default: int) -> int:
    """A threshold in minutes from whichever source sets it. A negative one is
    refused (refute v2.87: it read as "at once"); 0 is "at once" on purpose, a
    look at every quiet worker now."""
    if given is not None:
        if given < 0:
            raise SystemExit(f"tower: --{policy_key.replace('_', '-')} must be 0 or more, got {given}")
        return given
    env = os.environ.get(env_name, "").strip()
    if env:
        try:
            value = int(env)
        except ValueError:
            raise SystemExit(f"tower: {env_name} must be an integer, got {env!r}")
        if value < 0:
            raise SystemExit(f"tower: {env_name} must be 0 or more, got {value}")
        return value
    try:
        import dispatch as _dispatch
    except ImportError:
        return default
    return (getattr(_dispatch, policy_key)(root) if hasattr(_dispatch, policy_key) else None) or default


def _epoch_iso(epoch: int | None) -> str | None:
    return _dt.datetime.fromtimestamp(epoch).isoformat(timespec="seconds") if epoch else None


def stale_sessions(root: Path, stale_minutes: int) -> list[dict]:
    """Live dispatched sessions on this host that wrote no report of their own
    and made no commit in their worktree for `stale_minutes`
    (`quiet_too_long`) while their phase is not over (`dispatch.phase_over`)
    — each as a synthetic `stale` record naming the last report, the last
    commit and the last printed line. A session's quiet starts no earlier
    than the session: the previous phase's commit is not its silence.
    `episode` changes with every commit or report (and a supervised run's
    stream-log write), so a session that stirs and falls silent again is a
    new stale episode."""
    try:
        import dispatch as _dispatch
    except ImportError:
        return []
    now = time.time()
    reports = _report.read_reports(root)
    out: list[dict] = []
    for rec in _dispatch.records(root):
        if not rec.get("alive") or rec.get("remote"):
            continue  # gone, or on another host: its reports speak for it
        started = int(rec.get("started") or 0)
        wt = Path(rec["worktree"]) if rec.get("worktree") else None  # Path("") would be the cwd
        last = _git(wt, "log", "-1", "--format=%ct") if wt and wt.is_dir() else None
        commit = int(last.strip()) if last and last.strip().isdigit() else None
        own = _dispatch.session_report(rec, reports)
        own_epoch = int(own.get("epoch") or 0) if own else None
        quiet_commit = int((now - max(commit or 0, started)) // 60)
        quiet_report = None if own_epoch is None else int((now - own_epoch) // 60)
        # K1: a supervised run's stream logs are a sign of life too (stderr-only workers);
        # the activity time also keys the episode, so a new silence after it is announced again
        active = _dispatch.activity_epoch(rec, now) if hasattr(_dispatch, "activity_epoch") else None
        if not quiet_too_long(quiet_commit, quiet_report, (own or {}).get("state"), stale_minutes,
                              status_age(rec.get("status_file"), now),
                              activity_minutes_ago=None if active is None else max(0, int((now - active) // 60))):
            continue
        if _dispatch.phase_over(root, rec, own, local=True) is True:
            continue  # done with its phase, waiting to be stopped — not silent work
        latest = None  # the branch's last word, of this session or of the phase before
        for r in reports:
            if r.get("worker") == rec["branch"] and (
                    latest is None or int(r.get("epoch") or 0) >= int(latest.get("epoch") or 0)):
                latest = r
        line, _since = _dispatch.last_output(rec)
        act = _dispatch.last_activity(rec, now=now) if active is not None else None
        if act is not None and act[1]:
            line = act[1][-1]  # a supervised run's newer stream, redacted (K1)
        quiet = quiet_commit if quiet_report is None else min(quiet_commit, quiet_report)
        out.append({
            "state": "stale", "worker": rec["branch"], "issue": rec.get("issue"), "phase": rec.get("phase"),
            "host": _report.host_name(), "epoch": int(now), "minutes_quiet": quiet,
            "last_report": None if latest is None else {
                "state": latest.get("state"), "at": _epoch_iso(int(latest.get("epoch") or 0)),
                "minutes_ago": int((now - int(latest.get("epoch") or 0)) // 60),
                "note": latest.get("note") or "", "this_session": latest is own},
            "last_commit": _epoch_iso(commit),
            "minutes_since_commit": None if commit is None else int((now - commit) // 60),
            "last_output": line[-200:],
            "episode": f"{started}:{max(commit or 0, own_epoch or 0, started)}"
                       + ("" if active is None else f":{int(active)}"),
            "note": f"no report and no commit for {quiet} min — read `dispatch.py log {rec['branch']}`, "
                    f"then nudge it (`dispatch.py say`) or stop it",
        })
    return out


# no allowlist entry for a wait loop: the worker runs one simple command per
# Bash call (dispatch.SHELL_FORM), and that command is what the list names
PROMPT_REMEDY = ("approve it in the session (attach to its tmux window), or put that one simple command on "
                 "the permission allowlist so the next run is not stopped")


def prompt_sessions(root: Path, prompt_minutes: int) -> list[dict]:
    """Live tmux sessions on this host whose screen shows a dialog (`screen`)
    and printed nothing for `prompt_minutes`, while their phase is not over —
    each as a synthetic `prompt` record naming the dialog line. The episode is
    the session, its quiet start (the log's mtime) and the line: a prompt
    answered and raised again after new output is a new one."""
    try:
        import dispatch as _dispatch
    except ImportError:
        return []
    now = time.time()
    reports = _report.read_reports(root)
    out: list[dict] = []
    input_line = _dispatch.prompt_pattern(root) if hasattr(_dispatch, "prompt_pattern") else None
    for rec in _dispatch.records(root):
        if not rec.get("alive") or rec.get("remote"):
            continue
        _last, since, dialog, tail = _screen_tail(_dispatch, rec, input_line)
        own = _dispatch.session_report(rec, reports)
        asked = _prompt_of(_dispatch, rec, dialog, tail, since, _failed_epoch(own), now=now)
        if asked is None:
            continue
        line = asked["text"]
        since = int((now - asked["since"]) // 60)
        if since < prompt_minutes:
            continue
        if _dispatch.phase_over(root, rec, own, local=True) is True:
            continue  # done with its phase, waiting to be stopped
        log = Path(rec.get("log") or "")
        quiet_since = (asked["since"] if asked.get("source") == "field"
                       else int(log.stat().st_mtime) if rec.get("log") and log.is_file() else "")
        out.append({
            "state": "prompt", "worker": rec["branch"], "issue": rec.get("issue"), "phase": rec.get("phase"),
            "host": _report.host_name(), "epoch": int(now), "minutes_quiet": since, "line": line[-200:],
            "episode": f"{rec.get('started')}:{quiet_since}:{line}",
            "note": f"at a permission prompt for {since} min — {PROMPT_REMEDY}",
        })
    return out


def announce_stale(root: Path, seen_path: Path, stale_minutes: int) -> list[dict]:
    """The stale sessions not yet announced in their current episode. The
    file keeps exactly the episodes stale now: a session that commits or
    reports drops out, and its next silence is announced again — once."""
    return _announce(seen_path, "stale", lambda: stale_sessions(root, stale_minutes))


def announce_prompts(root: Path, seen_path: Path, prompt_minutes: int) -> list[dict]:
    """The permission prompts not yet announced in their episode, as `announce_stale`."""
    return _announce(seen_path, "prompt", lambda: prompt_sessions(root, prompt_minutes))


def _announce(seen_path: Path, what: str, collect) -> list[dict]:
    try:
        seen = json.loads(seen_path.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}
    try:
        stale = collect()
    except Exception as exc:  # noqa: BLE001 — one odd record must not end every watch at once
        print(f"tower: {what} check skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
        return []
    now_seen = {r["worker"]: r["episode"] for r in stale}
    if now_seen != seen:
        try:
            process_git.atomic_write_json(seen_path, now_seen, indent=None, trailing_newline=False)
        except OSError:
            pass
    return [r for r in stale if seen.get(r["worker"]) != r["episode"]]


# --- findings -----------------------------------------------------------------------

def findings(table: dict, stale_minutes: int, prompt_minutes: int = PROMPT_MINUTES, *,
             share_max: float = PROCESS_HEAVY_SHARE, hold_alarm_minutes: int = HOLD_ALARM_MINUTES,
             now: float | None = None) -> list[dict]:
    out: list[dict] = []
    now = time.time() if now is None else now
    b = table.get("balance")
    if b and b["commits"] >= BALANCE_MIN_COMMITS and b["process"] / b["commits"] > share_max:
        out.append({"kind": "process-heavy", "severity": "low",
                    "what": f"{b['process']} of {b['commits']} commits in {b['days']} days touch only process "
                            f"records; {b['product']} only product code — above the limit of "
                            f"{100 * share_max:g} %",
                    "because": "the process is outweighing the work it guards — look where the rounds go "
                               "(process_kpis.py rounds) and whether bookkeeping is batched one commit per "
                               "round (testing.md, bookkeeping-only push)"})
    for q in table.get("questions", []):
        # audit problem 6: an owner veto's rework line is no question for the steward — a
        # steward mark would close the veto with no rework done (the controller reads the mark)
        rework = str(q.get("who") or "").strip().lower() == "rework"  # the role word, never a prefix (review F3)
        because = ("the owner vetoed a decision taken on the recommendation — only the rework session "
                   "marks this line answered, after it redid the phase; the steward never marks or "
                   "rewrites it (dispatch.py state and the vetoable section show who acts next)"
                   if rework else
                   "a worker is waiting for a decision — sort it as tower.md says (\"A worker's "
                   "decision partner\"): decide a technical one as a DECISION … steward: line and "
                   "tell the owner in two plain sentences, or ask the owner the rest in the owner's "
                   "terms; write the answer back as a DECISION line")
        out.append({"kind": "question", "severity": "high", "branch": q.get("branch"), "plan": q.get("plan"),
                    "what": f"{q['who']} asks on {q['plan']}"
                            f"{' [' + q['branch'] + (', another host' if q.get('remote') else '') + ']' if q.get('branch') else ''}"
                            f"{' (' + q['issue'] + ')' if q.get('issue') else ''}: {q['question']}",
                    "because": because})
    for row in table.get("vetoable", []):
        for flag in row.get("flags") or []:
            out.append({"plan": row.get("plan"), "branch": row.get("branch"), **flag})
    for o in table["overlaps"]:
        out.append({"kind": "overlap", "severity": "high" if o["kind"] == "file" else "low",
                    "what": f"{o['a']} and {o['b']} both carry {o['kind']}(s): {', '.join(o['paths'][:5])}",
                    "because": "two branches changing the same owner merge last-wins; decide phase-of "
                               "or supersede before both push (mandatory rule 4)"})
    for p in table["plans"]:
        if p.get("kind") == "design" or p["waived"]:
            continue  # brainstorm papers and waived stale plans are not work in flight
        if (p["tier"] or 0) >= 2 and not p["issue"]:
            out.append({"kind": "plan-without-issue", "severity": "high",
                        "what": f"{p['path']}{' on ' + p['branch'] if p.get('branch') else ''} "
                                f"declares tier {p['tier']} but no issue:",
                        "because": "a Tier 2+ item is not Ready without an issue (DoR); the issue gate reds the push"})
        if (p["tier"] or 0) >= 2 and not p["has_decisions_section"]:
            out.append({"kind": "plan-without-decisions", "severity": "medium",
                        "what": f"{p['path']} has no `## Decisions` section",
                        "because": "decisions made in dialogue are lost at compaction unless the plan carries them"})
        if p["tier"] is None:
            out.append({"kind": "plan-without-tier", "severity": "medium",
                        "what": f"{p['path']} declares no tier",
                        "because": "a plan without a tier is invisible to every gate (v2.13.0: hard for active plans)"})
    for g in table["gates"]:
        if g["age_days"] >= RED_AGE_DAYS:
            out.append({"kind": "chronic-red", "severity": "high",
                        "what": f"gate {g['gate']} red since {g['since']} ({g['age_days']} days)"
                                + (f" — {g['reason']}" if g.get("reason") else ""),
                        "because": "a gate red for days is read by nobody; fix it or waive it with a named owner"})
    integration_names = set(INTEGRATION_NAMES)
    ref = table.get("integration_ref") or table.get("integration") or ""
    integration_names.add(ref.removeprefix("origin/"))
    reported = {r["worker"]: r for r in table["reports"]}
    status = {s["branch"]: s.get("status_minutes_ago") for s in table.get("sessions", [])}
    for wt in table["worktrees"] + table.get("elsewhere", []):
        if wt.get("missing") or wt["branch"] in integration_names | {"detached"}:
            continue
        rep = reported.get(wt["branch"])
        if quiet_too_long(wt.get("minutes_since_commit", 0), None if rep is None else rep["minutes_ago"],
                          None if rep is None else rep["state"], stale_minutes, status.get(wt["branch"])) \
                and (wt.get("ahead", 0) or wt.get("dirty", 0)):
            busy = [p["label"] for p in wt.get("processes") or [] if p.get("busy")]
            # a busy process does not narrow the finding (R1 refute A1): a working agent
            # and one hung at its own screen look the same; it only names what runs there
            out.append({"kind": "stale-worker", "severity": "medium", "branch": wt["branch"],
                        "what": f"{wt['branch']}{' (another host)' if wt.get('remote') else ''}: no commit for {wt.get('minutes_since_commit', '?')} min and "
                                f"{'no report' if rep is None else 'last report ' + str(rep['minutes_ago']) + ' min ago (' + rep['state'] + ')'}"
                                f"{'; busy: ' + ', '.join(dict.fromkeys(busy)) if busy else ''}",
                        "because": "a worker that neither commits nor reports is idle, waiting on a lane, "
                                   "or looping — ask, reassign, or stop it"})
        if wt.get("in_flight_unknown"):
            out.append({"kind": "paths-unknown", "severity": "medium",
                        "what": f"{wt['branch']}{' (another host)' if wt.get('remote') else ''}: git could not "
                                f"list the files it carries",
                        "because": "an overlap with this branch cannot be ruled out — repair the clone "
                                   "(`git fsck`, fetch) before it rides a train"})
        if wt.get("behind", 0) >= BEHIND_LIMIT:
            out.append({"kind": "far-behind", "severity": "low",
                        "what": f"{wt['branch']} is {wt['behind']} commits behind the integration branch",
                        "because": "the merge grows harder every day; rebase before it becomes a conflict session"})
    if table.get("elsewhere_residue"):
        out.append({"kind": "remote-residue", "severity": "low",
                    "what": f"{table['elsewhere_residue']} unmerged branch(es) on origin older than "
                            f"{ELSEWHERE_DAYS} days, not shown as in flight",
                    "because": "a branch nobody has touched for weeks is residue, not work — tidy.py "
                               "prunes merged ones; unmerged ones need an owner or a delete"})
    # a live worker quiet for WAIT_MINUTES waits for input — unless its phase
    # is over (`dispatch.phase_over`, on the session's own report). Waiting on
    # a question it routed (DECISION NEEDED, its own blocked report) is the
    # steward's turn; waiting on one it only asked on its screen reaches
    # nobody (downstream: two questions sat six hours unanswered). A worker
    # on another host shows no screen here: its reports speak for it
    asked = {q.get("branch") for q in table.get("questions", [])}
    for s in table.get("sessions", []):
        if "hold_phase_over" in s and s["hold_phase_over"] is not False:
            age = _hold_age(s.get("report_epoch"), now)
            if age is not None and age >= hold_alarm_minutes:
                ended = s["hold_phase_over"] is True
                evidence = s.get("hold_evidence") or {}
                reason = evidence.get("reason") or "judgement"
                actor = evidence.get("actor", "steward") if evidence.get("reason") else "steward"
                out.append({"kind": "held", "severity": "high" if ended else "medium",
                            "branch": s["branch"], "reason": reason if ended else "unknown",
                            "actor": actor if ended else "steward",
                            "what": f"{s['branch']} ({s.get('phase')}): report is {age} min old; "
                                    + ("phase ended" if ended else "phase end could not be checked"),
                            "because": evidence.get("diagnostic") or "inspect the held phase and its next guard"})
        # a session that ended after its phase was over is done with it, not
        # dead (#161); cannot be told (None) still reports
        if (s.get("state") in ("dead", "gone") and s.get("report_state") != "done"
                and s.get("phase_over") is not True):
            out.append({"kind": "dead-worker", "severity": "high", "branch": s["branch"],
                        "what": f"{s['branch']} ({s.get('phase')}): session {s['state']}, work not done",
                        "because": "the worker cannot report or progress — inspect its work and resume or reassign it"})
        if s.get("model_drift"):
            # an unversioned alias dispatched: the harness resolved the family itself — worth a look, no alarm
            out.append({"kind": "model-drift", "severity": "low" if s.get("model_alias") else "high",
                        "what": f"{s['branch']} ({s.get('phase')}): dispatched {s.get('model')}, its transcript "
                                f"shows {', '.join(s['model_drift'])}",
                        "because": "something overrode the policy (a command file's `model:` frontmatter, a "
                                   "harness default) — one owner for the model: remove the override, "
                                   "model-policy*.json decides"})
        if s.get("defect"):
            out.append({"kind": "session-defect", "severity": "high", "what": s["branch"],
                        "because": s["defect"]})
        quiet = s.get("minutes_since_output")
        if s.get("prompt") and s.get("alive") and s.get("phase_over") is not True:
            if s.get("prompt_minutes") is not None:
                quiet = s["prompt_minutes"]  # counted from the prompt, not from the screen
            # a permission dialog waits on a human at the screen, not on the
            # steward's answer: no question-unrouted beside it (#377)
            if quiet is not None and quiet >= prompt_minutes:
                out.append({"kind": "permission-prompt", "severity": "high", "branch": s["branch"],
                            **_blocked.hold_reason("permission-prompt"),
                            "what": f"{s['branch']} ({s.get('phase')}) sits at a permission prompt for "
                                    f"{quiet} min: {s['prompt'][:160]}",
                            "because": f"a tmux worker stops at a tool it may not use until someone answers — "
                                       f"{PROMPT_REMEDY}"})
            continue
        if not s.get("alive") or quiet is None or quiet < WAIT_MINUTES or s.get("phase_over") is True:
            continue
        # its phase end cannot be read (no plan of its own, origin not
        # fetched): still said — a missed waiting worker is the failure this
        # finding exists for — but not as a certainty (refutation both ways)
        unsure = s.get("phase_over") is None
        state = s.get("report_state")
        shown = f": {s['last_output'][-120:]}" if s.get("last_output") else ""
        if s["branch"] in asked or state == "blocked":
            out.append({"kind": "waiting-for-input", "severity": "medium", "branch": s["branch"],
                        "what": f"{s['branch']} ({s.get('phase')}) waits for input for {quiet} min on its "
                                f"{'open question' if s['branch'] in asked else 'blocked report'}",
                        "because": "the question is routed — the steward decides and writes the answer back as a "
                                   "DECISION line, or asks the owner in the owner's terms (tower.md)"})
        else:
            out.append({"kind": "question-unrouted", "severity": "medium" if unsure else "high",
                        "branch": s["branch"],
                        "what": f"{s['branch']} ({s.get('phase')}) waits for input for {quiet} min, and its plan "
                                f"carries no DECISION NEEDED"
                                f"{' (whether its phase is over cannot be read)' if unsure else ''}{shown}",
                        "because": "a question on a worker's screen reaches nobody — have it write the question "
                                   "into the plan as DECISION NEEDED and report blocked; the steward decides"})
    for rep in table["reports"]:
        if rep["state"] == "failed":
            # a broken run waits for nobody's answer — every minute is lost (#270)
            out.append({"kind": "failed", "severity": "high", "branch": rep["worker"],
                        **_blocked.hold_reason("failed"),
                        "what": f"{rep['worker']} failed {rep['minutes_ago']} min ago: "
                                f"{rep.get('note') or 'no reason given'}",
                        "because": "the run crashed, timed out or was killed — restart it or hand the work on; "
                                   "a failure is no question to answer"})
        if rep["state"] == "blocked" and rep["minutes_ago"] >= stale_minutes:
            out.append({"kind": "blocked", "severity": "high", "branch": rep["worker"],
                        **_blocked.hold_reason("blocked"),
                        "what": f"{rep['worker']} blocked for {rep['minutes_ago']} min: "
                                f"{rep.get('note') or 'no reason given'} [class {_report.blocked_class(rep)}]",
                        "because": "a blocked worker burns nothing but delivers nothing — unblock or reassign"})
    # a hold the reports above hide (#336): an `idle` or `planned` after the `blocked`, or
    # another host's `blocked` a table without --remote does not list — the train holds the
    # branch all the same. A `blocked` latest report is the finding above, not this one
    shown = {r["worker"]: r["state"] for r in table["reports"]}
    for rec in table.get("holds", []):
        latest = shown.get(rec["worker"])
        if latest == "blocked":
            continue
        out.append({"kind": "train-hold", "severity": "medium", "branch": rec["worker"],
                    **_blocked.hold_reason("train-hold"),
                    "what": f"{rec['worker']}: the train holds it — `blocked` {rec['minutes_ago']} min ago"
                            f"{' on ' + rec['host'] if rec.get('host') else ''} "
                            f"({rec.get('note') or 'no reason given'}); latest report here: {latest or 'none'} "
                            f"[class {_report.blocked_class(rec)}]",
                    "because": "`idle` and `planned` release nothing: the branch boards again on a newer "
                               "`pushed` (after the fix) or `review-pass`"})
    stale_seen = set()
    for rec in [*table["reports"], *table.get("holds", [])]:
        view = rec.get("stale")
        if rec.get("state") != "blocked" or not view or not view["stale"]:
            continue
        ident = report_identity(rec)
        if ident in stale_seen:
            continue
        stale_seen.add(ident)
        age = f"{view['age_hours']} h" if view["age_hours"] is not None else "age unknown"
        out.append({"kind": "stale-blocked", "severity": "medium", "branch": rec["worker"],
                    **_blocked.hold_reason("train-hold"),
                    "what": f"{rec['worker']}: stale blocked, {age} [class {view['class']}]",
                    "because": blocked_display(view)})
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda f: order[f["severity"]])


def codex_findings(root: Path, wts: list[dict]) -> list[dict]:
    """Two traces of the Codex way out (`tower.md`, "Codex workers"): a `codex
    unavailable <row-id>` skip in an active plan whose row this host never recorded,
    and a block by one model family passed on the same head by another family.
    Two-pass over worktrees: Pass 1 gathers all active plan work ids and skips;
    Pass 2 scans journals once per unique `(rel_path, sha256(bytes))`, skipping
    `journal/archive/` and foreign `journal/issue-<N>/` folders while keeping flat
    `journal/*.md` shards (no age cutoff)."""
    import _dispatch_codex as codex_run  # noqa: PLC0415
    from attest_evidence import review_policy  # noqa: PLC0415
    import dispatch as _dispatch  # noqa: PLC0415
    out: list[dict] = []
    records_dir = _dispatch.common_dir(root) / _dispatch.DISPATCH_DIR
    rows = codex_run.unavailable_rows(records_dir)
    known = {(r.get("harness", "codex"), r["id"]) for r in rows
             if r.get("harness", "codex") in ("codex", "antigravity")}
    rules, _problem = review_policy(root, "HEAD")
    ranks, fams = rules.get("ranks") or {}, rules.get("families") or []
    seen_skips: set[tuple[str, str, str]] = set()
    lines: dict[tuple[str, str], list[tuple[str, str]]] = {}
    active: set[str] = set()  # work ids of active plans: a block answered and merged is history
    valid_roots = [Path(wt["path"]) for wt in (wts or [{"path": str(root)}])
                   if not wt.get("missing") and Path(wt["path"]).is_dir()]
    # Pass 1: collect active plan ids and skips across all worktrees
    for wroot in valid_roots:
        for rel, text in _review.record_texts(wroot, _review.PLAN_KINDS) or []:
            active |= _work_ids(_review.plan_stem(rel), text)
            for m in _review.SKIP_LINE.finditer(text):
                reason = m.group("reason").split()
                if (len(reason) > 2 and reason[0] in ("codex", "antigravity")
                        and reason[1] == "unavailable" and (reason[0], reason[2]) not in known):
                    seen_skips.add((rel, reason[0], reason[2]))
    active_issues = {w for w in active if w.isascii() and w.isdigit()}
    # Pass 2: read journal shards deduplicated by (rel_path, sha256(bytes))
    seen_blobs: set[tuple[str, str]] = set()
    if active:
        for wroot in valid_roots:
            jroot = wroot / _review.JOURNAL_DIR
            if not jroot.is_dir():
                continue
            for f in jroot.rglob("*.md"):
                if not f.is_file():
                    continue
                rel = f.relative_to(jroot).as_posix()
                if rel.startswith("archive/"):
                    continue
                if rel.startswith("issue-"):
                    top = rel.split("/", 1)[0]
                    num = top[len("issue-"):]
                    if num.isdigit() and num not in active_issues:
                        continue
                try:
                    raw = f.read_bytes()
                except OSError:
                    continue
                blob_key = (rel, hashlib.sha256(raw).hexdigest())
                if blob_key in seen_blobs:
                    continue
                seen_blobs.add(blob_key)
                text = raw.decode("utf-8", errors="replace")
                for _ln, r in _review.parse_review_lines(text)[0]:
                    if r.get("head") and r.get("verdict") in ("pass", "block"):
                        entry = (r.get("model") or "", r["verdict"])
                        bucket = lines.setdefault((r["work"], r["head"]), [])
                        if entry not in bucket:
                            bucket.append(entry)
    for rel, harness, row in sorted(seen_skips):
        out.append({"kind": "codex-skip-unmatched" if harness == "codex" else "skip-unmatched",
                    "severity": "low",
                    "what": f"{rel}: `{harness} unavailable {row}` names no attempt recorded on this host",
                    "because": "a cross-model skip should point at a refusal of the named harness "
                               "(dispatch records/codex/unavailable.jsonl) — another host may hold it; if none "
                               "does, the skip was never tried"})
    if any(row.get("cause") in ("auth", "missing", "failed") for row in rows):
        sessions = _dispatch._record_files(root, strict=True)
        if sessions.scan_error or sessions.invalid:
            out.append({"kind": "local-findings-error", "severity": "low",
                        "what": "review fallback session inventory", "because": "unreadable dispatch records"})
        else:
            for rec in sessions:
                if rec.get("work") not in active:
                    continue
                try:
                    row, _, _ = _dispatch._fallback_offer(root, rec, rows)
                except (ValueError, OSError, _review.GitReadError):
                    continue
                choice = " --plan-review" if row["plan_review"] else ""
                command = f"dispatch.py fallback --work {shlex.quote(row['work'])}{choice}"
                out.append({"kind": "review-fallback-available", "severity": "low", "branch": row["branch"],
                            "what": f"work={row['work']}: {row['harness']} unavailable {row['id']} "
                                    f"— {row['reason']}",
                            "because": f"The steward or owner can run {command}"})
    for (work, head), entries in sorted(lines.items()):
        if work.removesuffix("-plan") not in active:
            continue
        fam = {m: codex_run.family(m, ranks, fams) for m, _v in entries}
        blocks = {fam[m] for m, v in entries if v == "block" and fam[m] not in (None, "ranked")}
        passes = [m for m, v in entries if v == "pass" and fam[m] not in blocks]
        if blocks and passes:
            out.append({"kind": "codex-block-overridden", "severity": "high",
                        "what": f"work={work} head {head[:12]}: blocked by {', '.join(sorted(blocks))}, "
                                f"passed by {', '.join(passes)} on the same head",
                        "because": "a second family's block was answered by another family's pass instead of "
                                   "a fix — read the block's findings before the merge"})
    return out


def _valid_finding(f: object) -> bool:
    """The one finding schema an outside producer must meet (`local_findings`,
    `FINDING_SOURCES`): kind/what/because nonempty strings, a known severity."""
    return (isinstance(f, dict) and f.get("severity") in ("high", "medium", "low")
            and all(isinstance(f.get(key), str) and f[key].strip() for key in ("kind", "what", "because")))


# --- findings other plans produce; the tower only shows them (v2.117) -------------------
# One row per source: (module, function, ttl_seconds, timeout_seconds). The function is
# `fn(root) -> list[dict]` in `_valid_finding`'s schema, optional fields `branch` (the
# row it belongs to), `paths`, `bytes`, `ram`, `test_id`, `age_seconds`, `complete`.
# A source that is registered but absent, raises, returns junk, or overruns its timeout
# costs a `local-findings-error` naming it — never the table, never silence.
FINDING_SOURCES: tuple[tuple[str, str, int, float], ...] = (
    # plan A #493: leftover-tmp, tmp-in-ram. No cache here (ttl 0): tmp_scan keeps its own
    # 600 s cache on disk, which `tidy --tmp --yes` drops in its own process after a
    # removal (Neon 4); the timeout covers its 4 s walk budget twice over (Neon 5)
    ("tmp_scan", "findings", 0, 10.0),
    ("flakes", "flaky_findings", 300, 2.0),  # plan A #490: flaky
    # v2.118 #497: lane-cleanup. No cache (ttl 0): a few local bytes, and a cleared ledger
    # clears the finding at once
    ("lane", "cleanup_findings", 0, 2.0),
    ("test_select", "selection_findings", 60, 3.0),
    ("train", "arm_findings", 0, 3.0),
)

_SOURCE_STATE: dict[tuple[str, str, str, datetime | None], dict] = {}
_SOURCE_LOCK = threading.Lock()


def form_armed_at(root: Path) -> datetime | None:
    """Read explicit form-strict arming records without loading the gate runner."""
    import gate_modes

    gate = "form-strict"
    base = gate_modes.base_ref(root)
    protected = gate_modes.protected_gates(root, base)

    def form_record(ref: str | None) -> dict:
        rows, problems = gate_modes.read_changes(root, ref)
        # A bad line for another gate is independent. If the file itself
        # cannot be read, there is no trustworthy absence of an arming record.
        state, fold_problems = gate_modes.fold([row for row in rows if row["gate"] == gate],
                                               frozenset(), protected)
        # This warning accompanies an applied shadow record.
        applied_warning = "--observe is for a gate that never blocked — "
        problems = [why for why in problems if ": unreadable (" in why]
        problems.extend(why for why in fold_problems
                        if not why.partition(f": {gate}: ")[2].startswith(applied_warning))
        if problems:
            raise ValueError(f"{gate}: " + "; ".join(problems))
        return state.get(gate, {})

    local = form_record(None)
    integrated = form_record(base) if base else {}
    form = local if local.get("mode") == "block" else integrated
    if form.get("mode") != "block" or not form.get("armed"):
        return None
    try:
        when = datetime.fromisoformat(form.get("since"))
        if when.utcoffset() is not None:
            return when.astimezone(_dt.timezone.utc)
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{gate}: arming time unavailable")


def source_findings(root: Path, *, include_owner_touch: bool = True) -> list[dict]:
    import importlib  # noqa: PLC0415

    def error(name: str, why: str) -> dict:
        return {"kind": "local-findings-error", "severity": "low", "what": name, "because": why}

    out: list[dict] = []
    now = time.time()
    sources = FINDING_SOURCES
    armed = None
    if include_owner_touch and (root / "scripts/process/process_kpis.py").is_file():
        try:
            armed = form_armed_at(root)
        except Exception as exc:  # an unreadable advisory source costs a finding
            out.append(error("owner_touch", f"{type(exc).__name__}: {exc}"))
        if armed is not None and armed.timestamp() < now:
            sources += (("owner_touch", "owner_touch_findings", 300, 30.0),)
    for name, fn_name, ttl, timeout in sources:
        kwargs = {"armed": armed} if name == "owner_touch" else {}
        key = (str(root), name, fn_name, kwargs.get("armed"))
        with _SOURCE_LOCK:  # the state a timed-out call's thread also writes
            st = _SOURCE_STATE.setdefault(key, {"at": None, "result": None, "running_since": None, "skipped": 0})
            since = st["running_since"]
            if since is not None:
                st["skipped"] += 1
                skipped = st["skipped"]
            else:
                cached = (st["result"], st["at"]) if (
                    st["at"] is not None and now - st["at"] < ttl and st["result"] is not None) else None
                if cached is None:
                    st["running_since"] = now
        if since is not None:
            out.append(error(name, f"still running since {_epoch_iso(int(since))}, {skipped} build(s) skipped"))
            continue
        if cached is not None:
            result, at = cached
        else:
            box: dict = {}

            def run(box=box, st=st, name=name, fn_name=fn_name, kwargs=kwargs) -> None:
                # the import runs here too: a module that fails or hangs on import
                # is contained by the same timeout as the call (R1 refute A3)
                try:
                    try:
                        fn = getattr(importlib.import_module(name), fn_name)
                    except Exception as exc:  # noqa: BLE001 — SyntaxError, NameError … at import
                        box["error"] = f"registered source cannot be loaded: {type(exc).__name__}: {exc}"
                        return
                    box["result"] = fn(root, **kwargs)
                except Exception as exc:  # noqa: BLE001 — a broken source costs a finding
                    box["error"] = f"{type(exc).__name__}: {exc}"
                finally:
                    with _SOURCE_LOCK:
                        st["running_since"] = None
                        st["skipped"] = 0
            worker = threading.Thread(target=run, daemon=True, name=f"tower-source-{name}")
            worker.start()
            worker.join(timeout)
            if worker.is_alive():
                out.append(error(name, f"timed out after {timeout:g} s"))
                continue
            if "error" in box:
                out.append(error(name, box["error"]))
                continue
            result, at = box.get("result"), now
            if not isinstance(result, list) or not all(_valid_finding(f) for f in result):
                out.append(error(name, "output must be a list of kind/severity/what/because findings"))
                continue
            with _SOURCE_LOCK:
                st["result"], st["at"] = result, at
        for f in result:
            age = f.get("age_seconds")
            out.append({**f, "source": name,
                        "age_seconds": int(age) if isinstance(age, int) and not isinstance(age, bool)
                        else int(now - at)})
    return out


def local_findings(root: Path) -> list[dict]:
    """Additive project checks. Like local gates, these commands are reviewed code."""
    path = root / "docs/process/tower.local.json"
    if not path.exists():
        return []
    out = []
    def error(name, why):
        return {"kind": "local-findings-error", "severity": "high", "what": name,
                "because": why}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("expected an object mapping names to commands")
    except (OSError, ValueError) as exc:
        return [error(str(path.relative_to(root)), str(exc))]
    for name, item in config.items():
        try:
            command = item.get("command") if isinstance(item, dict) else None
            argv = shlex.split(command) if isinstance(command, str) else command
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
                raise ValueError("command must be a nonempty argv list or quoted command string")
            result = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=30,
                                    env=git_environment())
            if result.returncode != 0:
                raise ValueError(f"exit {result.returncode}: {result.stderr[-1000:]}")
            found = json.loads(result.stdout)
            if not isinstance(found, list) or not all(_valid_finding(f) for f in found):
                raise ValueError("output must be a JSON list of kind/severity/what/because findings")
            out.extend({**f, "source": name} for f in found)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            out.append(error(name, str(exc)))
    return out


# --- assembly -------------------------------------------------------------------------

_UNREAD = object()


def _umbrella_integration(root: Path, snapshot, stem: str, armed: bool | None, unread: str = "") -> dict:
    """U3.7: a closed umbrella under authoritative integration. `umbrella-closed` only once a
    closing landing with a green run is on the target; until then `umbrella-integration-due`
    with the command. The archive move is a closing landing too: it runs the suite again."""
    command = (f"commit the exact archive move on a lead branch from {snapshot.target_ref} and land it "
               f"with `{_umbrella.INTEGRATE}` — it runs the configured suite fresh, then lands")
    if armed and _umbrella.closed_on_target(root, snapshot, stem):
        return {"kind": "umbrella-closed", "severity": "low", "what": stem,
                "because": f"all parts are closed and the closing landing ran green; {command}"}
    why = (f"{unread} (`umbrella.authoritative_integration` fails closed)"
           if armed is None else "no closing landing with a green run of the configured suite is on the target")
    return {"kind": "umbrella-integration-due", "severity": "medium", "what": stem,
            "because": f"all parts are closed, but {why}; {command}"}


def _umbrella_sections(root: Path) -> tuple[list[dict], list[dict]]:
    import dispatch  # noqa: PLC0415

    def unreadable(what: str, reason: str) -> dict:
        return {"kind": "umbrella-unreadable", "severity": "high", "what": what, "because": reason}

    state_errors: dict[str, str] = {}
    try:
        if not process_git.repo_probe(root):
            return [], []
        snapshot = _umbrella.probe(root, tip=None)
        policies = _umbrella.authority(root, snapshot, errors=state_errors)
    except (_review.GitReadError, _umbrella.PolicyError) as exc:
        return [], [unreadable("umbrella policy", str(exc))]

    groups, findings = [], []
    armed, unread = _UNREAD, ""
    for stem, policy in policies.items():
        rows = []
        for part in policy.parts.values():
            what = f"{stem}/{part.id} ({part.branch})"
            if part.branch in state_errors:
                findings.append(unreadable(what, state_errors[part.branch]))
            tip = rounds = None
            try:
                tip = (_umbrella.commit_at(root, f"refs/heads/{part.branch}")
                       or _umbrella.commit_at(root, f"refs/remotes/origin/{part.branch}"))
                rounds = _umbrella.round_state(root, tip, part) if tip else None
                review_state = "recorded" if tip else "not started"
            except _review.GitReadError as exc:
                review_state = "unknown"
                findings.append(unreadable(what, str(exc)))
            try:
                costs = dispatch.phase_costs(root, part.issue, part.branch)
            except (OSError, ValueError, OverflowError):
                costs = None
            row = {"id": part.id, "issue": part.issue, "branch": part.branch, "plan": part.plan,
                   "state": part.state, "source_sha": tip, "review_state": review_state,
                   "plan_review": rounds.plan if rounds else None,
                   "code_review": rounds.code if rounds else None,
                   "blocking_rounds": rounds.blocking if rounds else None,
                   "runtime_seconds": sum(cost.wall_seconds for cost in costs) if costs else None}
            if part.rounds is not None:
                row["rounds"] = part.rounds
            if part.after:  # U3.5: declared order — `waiting` while a predecessor has not landed
                row["after"] = list(part.after)
                if part.waiting:
                    row["waiting"] = list(part.waiting)
            rows.append(row)
        groups.append({"stem": stem, "parts": rows})
        if all(p.state in ("landed", "dropped") for p in policy.parts.values()):
            if armed is _UNREAD:
                armed, unread = _umbrella.integration_state(root)  # read once, only for a closed umbrella
            if armed is not False:  # U3.7 / I5 (`umbrella.authoritative_integration`; unreadable: armed)
                findings.append(_umbrella_integration(root, snapshot, stem, armed, unread))
                continue
            findings.append({"kind": "umbrella-closed", "severity": "low", "what": stem,
                             "because": "all parts are closed; commit the exact archive move on a lead "
                                        "branch and land it with finish.py --apply"})
    return groups, findings


DEFAULT_SECTIONS = (
    "generated", "root", "host", "integration_ref",
    "worktrees", "elsewhere", "elsewhere_residue",
    "overlaps", "plans", "questions", "sessions", "reviews",
    "gates", "lanes", "balance", "reports", "historical_done_count",
    "holds", "wip", "remote_fetched", "findings", "umbrellas", "risks", "vetoable", "owner_examples",
    "board",
)
SECTIONS = (*DEFAULT_SECTIONS, "controller")
_SECTION_DEPS: dict[str, tuple[str, ...]] = {
    "elsewhere": ("worktrees",),
    "elsewhere_residue": ("elsewhere",),
    "overlaps": ("worktrees", "elsewhere"),
    "plans": ("worktrees",),
    "questions": ("worktrees", "elsewhere"),
    "vetoable": ("worktrees", "elsewhere"),
    "reports": ("worktrees",),
    "historical_done_count": ("reports",),
    "findings": ("worktrees", "elsewhere", "elsewhere_residue", "overlaps",
                 "plans", "questions", "sessions", "gates", "reports",
                 "holds", "balance", "vetoable"),
}


def _expand_sections(sections: list[str] | tuple[str, ...] | None) -> set[str]:
    """Transitive closure of sections needed to compute `sections` (or all when None)."""
    if not sections:
        return set(DEFAULT_SECTIONS)
    need: set[str] = set()
    stack = list(sections)
    while stack:
        key = stack.pop()
        if key in need:
            continue
        need.add(key)
        stack.extend(_SECTION_DEPS.get(key, ()))
    return need


def _filter_done_reports(reports: list[dict], wts: list[dict]) -> tuple[list[dict], int]:
    """Filter out `done` reports older than `DONE_REPORT_DAYS` (unless their branch or
    worker still has an active worktree). Returns (kept, historical_done_count)."""
    active_branches = {w.get("branch") for w in wts if not w.get("missing") and w.get("branch")}
    active_names = {Path(w["path"]).name for w in wts if not w.get("missing") and w.get("path")}
    active_ids = active_branches | active_names
    max_minutes = DONE_REPORT_DAYS * 24 * 60
    kept = [r for r in reports
            if r.get("state") != "done"
            or r.get("minutes_ago", 0) <= max_minutes
            or r.get("branch") in active_branches
            or r.get("worker") in active_ids]
    return kept, len(reports) - len(kept)


def _cap_in_flight(items: list[dict], *, full_paths: bool) -> None:
    """Attach `in_flight_count` to every worktree/remote entry and cap `in_flight` to
    `MAX_IN_FLIGHT_PATHS` unless `full_paths` is set (applied AFTER overlaps & findings)."""
    for wt in items:
        if "in_flight" in wt:
            wt["in_flight_count"] = len(wt["in_flight"])
            if not full_paths and len(wt["in_flight"]) > MAX_IN_FLIGHT_PATHS:
                wt["in_flight"] = wt["in_flight"][:MAX_IN_FLIGHT_PATHS]


def _risk_field(root: Path) -> dict:
    try:
        import risks  # noqa: PLC0415

        snapshot = risks.collect(root)
        if not snapshot.error:
            return {"open": risks.open_count(snapshot), "error": None}
    except Exception:  # noqa: BLE001 — keep unrelated tower fields available
        pass
    return {"open": None, "error": "Risk register unavailable"}


def slow_sections(root: Path, table: dict) -> dict:
    """What `build(..., slow=False)` leaves out: the lane status and the findings
    that run commands or scan widely (local findings, Codex traces, finding
    sources) — the UI refreshes them on their own clock (#473, R2 #10)."""
    found: list[dict] = list(local_findings(root))
    try:
        found += codex_findings(root, table.get("worktrees") or [])
    except Exception as exc:  # noqa: BLE001 — a trace that cannot be read costs a finding, never the table
        found.append({"kind": "local-findings-error", "severity": "low", "what": "codex traces",
                      "because": str(exc)})
    found += source_findings(root)
    return {"lanes": lanes(root), "findings": found, "risks": _risk_field(root)}


def board(root: Path) -> list[dict]:
    """The board: every open autopilot hold (`dispatch.open_holds`, its one reader), plus each
    open controller publication of `publish.jsonl` that no open `publish` hold names yet (v2.135
    U2): one in flight, or one whose session was stopped. No journal: the holds alone."""
    import dispatch  # noqa: PLC0415
    import execute_publish  # noqa: PLC0415
    held = dispatch.open_holds(root)
    try:
        pending = execute_publish.open_publications(root, dispatch)
    except (OSError, ValueError) as exc:
        return [*held, {"id": "publish:journal", "reason": "journal-unreadable", "scope": "publish:journal",
                        "source": "publish", "detail": {"why": str(exc)}}]
    named = {(h.get("detail") or {}).get("invocation") for h in held
             if h.get("source") == "publish" and isinstance(h.get("detail"), dict)}
    return [*held, *({"id": f"publish:{o['invocation'][:12]}", "reason": "publication-open",
                      "scope": f"publish:{o['branch']}", "source": "publish",
                      "detail": {"invocation": o["invocation"], "why": f"last row {o['last']}"}}
                     for o in pending if o["invocation"] not in named)]


def build(root: Path, stale_minutes: int = 60, *, remote: bool = False,
          prompt_minutes: int = PROMPT_MINUTES, all_reports: bool = False,
          full_paths: bool = False, sections: list[str] | tuple[str, ...] | None = None,
          slow: bool = True, hold_alarm_minutes: int | None = None) -> dict:
    need = _expand_sections(sections)
    controller = None
    if "controller" in need:
        from dispatch import controller_view  # noqa: PLC0415
        controller = controller_view(root)
        if need == {"controller"}:
            return {"controller": controller}
    hold_alarm_minutes = resolve_hold_alarm_minutes(root, hold_alarm_minutes)
    fetch_ok = True
    if remote:
        fetch_ok = _git(root, "fetch", "--quiet", "origin") is not None and _report.fetch_reports(root)
    ref = integration_ref(root)
    # Keep branch-history reads on the CLI's full or focused path.
    show_examples = "owner_examples" in need and (slow or bool(sections))
    inventory = worktrees(root) if show_examples or need & {"worktrees", "sessions", "holds"} else []
    wts = [describe_worktree(w, ref) for w in inventory] if "worktrees" in need else []
    now = time.time()
    if wts:
        procs = worktree_processes(wts)
        for w in wts:
            w["processes"] = procs.get(str(Path(w["path"])), [])
    elsewhere, old_remote = (
        remote_branches(root, ref, {w["branch"] for w in wts})
        if remote and ("elsewhere" in need or "elsewhere_residue" in need)
        else ([], 0)
    )
    table: dict = {
        "generated": _dt.datetime.now().isoformat(timespec="seconds"),
        "root": str(root),
        "host": _report.host_name(),
        "integration_ref": ref,
        "remote_fetched": fetch_ok if remote else None,
    }
    if "worktrees" in need:
        table["worktrees"] = wts
    if "elsewhere" in need:
        table["elsewhere"] = elsewhere
    if "elsewhere_residue" in need:
        table["elsewhere_residue"] = old_remote
    if "overlaps" in need:
        table["overlaps"] = overlaps(wts + elsewhere, tuple(t.removeprefix("refs/heads/")
                                                            for t in _review.integration_targets(root)))
    if "plans" in need:
        table["plans"] = plans_everywhere(root, wts)
    if "questions" in need:
        table["questions"] = questions(root, wts, elsewhere)
    if "vetoable" in need:
        table["vetoable"] = vetoable(root)
    if "board" in need:
        table["board"] = board(root)
        from dispatch import lease_view  # noqa: PLC0415
        if (lease := lease_view(root)) is not None:  # A1: no lease file, the board is the base's
            table["lease"] = lease
    if show_examples:
        table["owner_examples"] = owner_examples(root, ref, inventory, remote=remote)
    if "sessions" in need:
        table["sessions"] = sessions(root, hold_alarm_minutes=hold_alarm_minutes, now=now, inventory=inventory)
    if "reviews" in need:
        table["reviews"] = reviews_today(root)
    if "gates" in need:
        table["gates"] = red_gates(root)
    if "lanes" in need and slow:
        table["lanes"] = lanes(root)
    if "risks" in need and slow:
        table["risks"] = _risk_field(root)
    if "balance" in need:
        table["balance"] = balance(root, ref)
    if "reports" in need:
        table["reports"] = latest_reports(root, remote=remote)
    if "holds" in need:
        table["holds"] = live_holds(root, ref)
    snapshot = refresh_merge_snapshot(root) if remote and need & {"wip", "holds", "reports"} else None
    display_rows = [rec for rec in [*table.get("reports", []), *table.get("holds", [])]
                    if rec.get("state") == "blocked"]
    if display_rows:
        views = blocked_views(root, display_rows, now=now, ref=snapshot, inventory=inventory)
        for rec in display_rows:
            rec["stale"] = views[report_identity(rec)]
    if "wip" in need:
        notes = []
        table["wip"] = wip(root, snapshot=snapshot, notes=notes)
        if notes:
            table["wip_notes"] = notes
    umbrella_findings = []
    if "umbrellas" in need or "findings" in need:
        groups, umbrella_findings = _umbrella_sections(root)
        if groups and "umbrellas" in need:
            table["umbrellas"] = groups
    if "findings" in need:
        table["findings"] = findings(table, stale_minutes, prompt_minutes,
                                     hold_alarm_minutes=hold_alarm_minutes, now=now,
                                     share_max=process_share_limit(root)[0])
        table["findings"] += umbrella_findings
        if slow:
            table["findings"] += local_findings(root)
            try:
                table["findings"] += codex_findings(root, wts)
            except Exception as exc:  # noqa: BLE001 — a trace that cannot be read costs a finding, never the table
                table["findings"].append({"kind": "local-findings-error", "severity": "low",
                                          "what": "codex traces", "because": str(exc)})
            source_options = {"include_owner_touch": False} if remote else {}
            table["findings"] += source_findings(root, **source_options)
        if remote and not fetch_ok:
            table["findings"].insert(0, {"kind": "remote-unreachable", "severity": "high",
                                         "what": "fetch from origin failed or timed out — `elsewhere` and "
                                                 "other hosts' reports may be stale",
                                         "because": "a table built on an old fetch is confidently wrong; "
                                                    "check the network or credentials before acting on it"})
    # Layer-clean presentation caps (applied AFTER overlaps() and findings() read the full sets)
    if "reports" in table:
        if all_reports:
            table["historical_done_count"] = 0
        else:
            table["reports"], table["historical_done_count"] = _filter_done_reports(table["reports"], wts)
    if "worktrees" in table:
        _cap_in_flight(table["worktrees"], full_paths=full_paths)
    if "elsewhere" in table:
        _cap_in_flight(table["elsewhere"], full_paths=full_paths)
    if controller is not None:
        table["controller"] = controller
    if sections:
        return {k: table[k] for k in (*sections, *(("lease",) if "board" in sections else ())) if k in table}
    return table


def render(table: dict) -> str:
    lines = [f"tower — {table['generated']} (integration: {table['integration_ref'] or 'none'})"]
    if (risks := table.get("risks")) is not None:
        count = risks["open"]
        lines.append("risks unknown" if count is None else f"open risks: {count}")
    lines.append(f"worktrees ({len(table['worktrees'])}):")
    for wt in table["worktrees"]:
        if wt.get("missing"):
            lines.append(f"  - {wt['branch']}: (missing)")
            continue
        lines.append(f"  - {wt['branch']}: +{wt.get('ahead', 0)}/-{wt.get('behind', 0)}, "
                     f"{_in_flight_count(wt)} in flight, {wt.get('dirty', 0)} dirty, "
                     f"last commit {wt.get('minutes_since_commit', '?')} min ago")
    for wt in table.get("elsewhere", []):
        lines.append(f"  - {wt['branch']} (another host): +{wt['ahead']}/-{wt['behind']}, "
                     f"{_in_flight_count(wt)} in flight, last commit {wt['minutes_since_commit']} min ago")
    active = [p for p in table["plans"]]
    lines.append(f"plans ({len(active)}): " + ", ".join(
        f"{Path(p['path']).stem}[t{p['tier'] if p['tier'] is not None else '?'}"
        f"{' ' + p['issue'] if p['issue'] else ''}{' d' + str(p['decisions']) if p['decisions'] else ''}]"
        for p in active) if active else "plans: none")
    rv = table["reviews"]
    lines.append(f"reviews today: {sum(rv['pass'].values())} pass, {sum(rv['block'].values())} block")
    if table.get("sessions"):
        lines.append(f"sessions ({len(table['sessions'])}):")
        for s in table["sessions"]:
            lines.append(f"  - {s['branch']}: {s['phase']} #{s['issue']} {s['model']} {s['where']} "
                         f"{s['state'].upper()}"
                         + (f" · {s['minutes_since_output']} min ago: {s['last_output'][-100:]}" if s['last_output'] else "")
                         + (f" · activity {'' if s.get('minutes_since_activity') is None else str(s['minutes_since_activity']) + ' min ago '}"
                            f"({s['activity_stream']})" + (f": {s['activity'][-100:]}" if s.get("activity") else "")
                            if s.get("activity_stream") == "stderr" else ""))
    if lease := table.get("lease"):
        lines.append("controller lease: unreadable — " + lease["unreadable"] if "unreadable" in lease else
                     f"controller lease: {lease.get('harness')}/{lease.get('session')} gen {lease.get('generation')}"
                     + (f" via {lease['channel']}" if lease.get("channel") else " (no channel)")
                     + (" live" if lease.get("live") else " (not live: nobody holds it)"))
    if held := table.get("board"):
        lines.append(f"board — open holds ({len(held)}):")
        for h in held:
            detail = h.get("detail")
            why = (detail.get("why") or detail.get("state") or "") if isinstance(detail, dict) else (detail or "")
            gens = ",".join(str(x.get("generation")) for x in h.get("deliveries") or [])
            acks = ",".join(str(x.get("generation")) for x in h.get("acks") or [])
            lines.append(f"  - {h['id']} [{h.get('reason')}] {h.get('scope')}" + (f": {str(why)[:160]}" if why else "")
                         + ("" if (h.get("delivery") or {}).get("ok") else " (board only)")
                         + (f" · delivered gen {gens}" if gens else "") + (f" · ack gen {acks}" if acks else ""))
            if isinstance(detail, dict) and detail.get("command"):  # the action, as the JSON names it
                lines.append(f"      run: {detail['command']}")
    live = [v for v in table.get("vetoable") or [] if v.get("state") in ("open", "unknown")]
    if live:
        lines.append(f"decided on the recommendation, veto open ({len(live)}):")
        for v in live:
            lines.append(f"  - q={v['id']} {v['state']} until {v['until']} on {v['branch']}: option "
                         f"{v['chosen']} — {v['question'][:140]}")
    if pending := table.get("owner_examples"):
        lines.append(f"Owner examples ({len(pending)}):")
        for row in pending:
            issue = f" #{row['issue']}" if row["issue"] is not None else ""
            risk = f"{row['risk']}, " if row["risk"] else ""
            lines.append(f"  - {row['work']}{issue} on {row['branch']} — {risk}{row['outcome']} ({row['reason']})")
            lines.extend(f"      {example}" for example in row["examples"])
            if detail := row.get("detail"):
                lines.append(f"      {detail}")
            if row["preview"]:
                where = "" if row["worktree"] else " (in the branch worktree)"
                lines.extend(f"      Preview{where}: {command}" for command in row["preview"].splitlines())
    if table.get("questions"):
        lines.append(f"questions ({len(table['questions'])}):")
        for q in table["questions"]:
            lines.append(f"  - {q['who']} on {Path(q['plan']).stem}"
                         f"{' [' + q['branch'] + ']' if q.get('branch') else ''}: {q['question'][:160]}")
    if table["lanes"]:
        lines.append("lanes: " + "; ".join(table["lanes"]))
    b = table.get("balance")
    if b and b["commits"]:
        pct = lambda n: f"{100 * n // b['commits']}%"  # noqa: E731
        lines.append(f"balance ({b['days']} d on {table['integration_ref']}): {b['commits']} commits — "
                     f"{pct(b['process'])} process only, {pct(b['mixed'])} mixed, {pct(b['product'])} "
                     f"product; {b['landed_product']} of {b['landed']} landed changes carry product code")
    if table["reports"]:
        lines.append("reports: " + "; ".join(
            f"{r['worker']}@{r.get('host', '?')} {r['state']}{' #' + str(r['issue']) if r.get('issue') else ''} ({r['minutes_ago']} min)"
            for r in table["reports"][:12]))
    if table.get("wip"):
        def _wip_row(w: dict) -> str:
            n = len(w["in_progress"])
            said = [", ".join(f"#{i}" for i in w["in_progress"])] if n else []
            if w["overrides_7d"]:
                said.append(f"{w['overrides_7d']} override{'s' if w['overrides_7d'] > 1 else ''} in 7 d")
            said.extend(f"#{row['issue']} {row['worker']} landed ({row['fact']})" for row in w.get("landed", []))
            return (f"{w['track']} {n}" + (f"/{w['limit']}" if w["limit"] is not None else "")
                    + (f" ({', '.join(said)})" if said else ""))
        lines.append("wip: " + "; ".join(_wip_row(w) for w in table["wip"]))
        lines.extend(f"  {note}" for note in table.get("wip_notes", []))
    if table.get("holds"):
        lines.append("train holds: " + "; ".join(f"{r['worker']} ({r['minutes_ago']} min)" for r in table["holds"]))
    for group in table.get("umbrellas", []):
        lines.append(f"umbrella {group['stem']}:")
        for part in group["parts"]:
            history = part["runtime_seconds"]
            duration = "unknown" if history is None else f"{history}s"
            cap = f"/{part['rounds']}" if "rounds" in part else ""
            blocked = part["blocking_rounds"]
            count = "unknown" if blocked is None else str(blocked)
            observed = ", ".join(
                f"{phase} round {record['round']} {record['verdict']}"
                for phase in ("plan", "code") if (record := part[f"{phase}_review"])
            )
            rounds = observed or (part["review_state"] if part["review_state"] != "recorded" else "none")
            state = part["state"] + (f" (waiting for {', '.join(part['waiting'])})" if part.get("waiting") else "")
            lines.append(f"  - {part['id']} #{part['issue']} {part['branch']} {part['plan']} — {state}; "
                         f"recorded reviews: {rounds} at {part['source_sha'] or 'unknown'}; "
                         f"blocking rounds {count}{cap}; local history {duration}")
    if table["findings"]:
        lines.append(f"findings ({len(table['findings'])}):")
        for f in table["findings"]:
            lines.append(f"  [{f['severity']}] {f['kind']}: {f['what']} — because {f['because']}")
    else:
        lines.append("findings: none")
    return "\n".join(lines)


def wait(root: Path, timeout: float, states: tuple[str, ...], stale_minutes: int = STALE_MINUTES,
         prompt_minutes: int = PROMPT_MINUTES) -> int:
    """Block until this host's reports file gains a line in `states`; print the
    matching records as JSON lines. With `stale` in `states`, a live
    dispatched session silent for `stale_minutes` (`stale_sessions`) ends the
    wait too, as a synthetic `stale` record — once per stale episode, so a
    re-armed watch does not wake on the same silence again; with `prompt`, a
    live tmux session at a permission prompt for `prompt_minutes`
    (`prompt_sessions`), as a synthetic `prompt` record, likewise. Exit 0 on a
    match, 3 on timeout, 2 when `root` is not a git clone. A harness-neutral
    wake: the caller runs it in the background and treats its exit as the
    event. This host only."""
    path = _report.reports_path(root)
    if path is None:
        print("tower: not a git clone — no reports file to wait on", file=sys.stderr)
        return 2
    offset = path.stat().st_size if path.is_file() else 0
    deadline = time.monotonic() + timeout
    # the first look at once
    next_stale = time.monotonic() if "stale" in states or "prompt" in states else None
    while time.monotonic() < deadline:
        time.sleep(1)
        size = path.stat().st_size if path.is_file() else 0
        if size < offset:  # truncated or replaced: start over
            offset = 0
        hits: list[dict] = []
        if size > offset:
            with path.open("rb") as fh:
                fh.seek(offset)
                chunk = fh.read(size - offset)
            complete = chunk.rfind(b"\n") + 1  # a half-written line waits for its newline
            offset += complete
            text = chunk[:complete].decode("utf-8", errors="replace")
            hits = [r for r in _report._parse(text, _report.host_name()) if r["state"] in states]
        if not hits and next_stale is not None and time.monotonic() >= next_stale:
            next_stale = time.monotonic() + STALE_POLL_S
            if "prompt" in states:
                hits += announce_prompts(root, path.parent / PROMPT_SEEN, prompt_minutes)
            if "stale" in states:
                hits += announce_stale(root, path.parent / STALE_SEEN, stale_minutes)
        if hits:
            for rec in hits:
                print(json.dumps(rec, ensure_ascii=False))
            return 0
    return 3


def _states(value: str) -> tuple[str, ...]:
    picked = tuple(s.strip() for s in value.split(",") if s.strip())
    bad = [s for s in picked if s not in WAIT_STATES]
    if bad or not picked:
        raise argparse.ArgumentTypeError(f"unknown state(s) {', '.join(bad) or '(none)'}; "
                                         f"known: {', '.join(WAIT_STATES)}")
    return picked


# The local panel is outside the routine tower build.
FLOW_DEFAULT_DAYS = 28
FLOW_TIMEOUT = 120
_FLOW_MAX_BYTES = 16 * 1024
_FLOW_MAX_NUMBER = 2**53 - 1
_FLOW_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
_FLOW_PANEL_REASONS = (
    "history_unavailable", "shallow_history", "module_unavailable", "execution_unavailable",
    "timeout", "child_failed", "invalid_payload",
)
_FLOW_DEPLOY_REASONS = (
    "no_deploy_record", "deploy_unreadable", "deploy_invalid", "off_history", "range_unreadable",
    "no_deploy_configured",
)
_FLOW_GUARD_REASONS = (
    "empty_subset", "source_unreadable", "evidence_missing", "evidence_invalid", "partial_coverage",
    "followup_open", "no_deploy_configured",
)
FLOW_REASONS = {
    "history_unavailable": "Integration history unavailable",
    "shallow_history": "Integration history is shallow",
    "module_unavailable": "Telemetry module unavailable",
    "execution_unavailable": "Local telemetry execution unavailable",
    "timeout": "Telemetry calculation timed out",
    "child_failed": "Telemetry calculation failed",
    "invalid_payload": "Invalid telemetry payload",
    "no_deploy_record": "No successful deploy recorded",
    "deploy_unreadable": "Local deploy log unreadable",
    "deploy_invalid": "Local deploy log invalid",
    "off_history": "Deploy outside the pinned integration history",
    "range_unreadable": "Deploy ancestry unreadable",
    "no_deploy_configured": "No production deploy configured",
    "in_baseline": "Already present at the first recorded deploy",
    "no_matching_deploy": "No matching production deploy",
    "missing_start": "Work start unavailable",
    "reversed_time": "Timestamps out of order",
    "stage_evidence_missing": "Unique local handoff evidence unavailable",
    "git_time_estimate": "Git author or merge commit time estimate",
    "stage_gap_estimate": "Local report to dispatch start estimate",
    "empty_subset": "No samples in this subset",
    "source_unreadable": "Source unreadable",
    "evidence_missing": "Evidence missing or ambiguous",
    "evidence_invalid": "Evidence invalid",
    "partial_coverage": "Partial coverage",
    "followup_open": "Follow-up still open",
}
FLOW_ROWS = {
    "start_main": "Start → main",
    "start_prod": "Start → production",
    "main_prod": "Main → production",
    "plan_wait": "Plan handoff",
    "review_wait": "Review handoff",
}
FLOW_GUARDS = {
    "rework": "Recorded production rework",
    "revert": "Revert proxy",
    "owner": "Owner decisions",
    "cost": "Recorded output tokens",
    "sc_b": "SC-b · Tier 2 plan reviews",
    "sc_c": "SC-c · Code reviews of shipped heads",
}
FLOW_PROVENANCE = (
    "Work start uses the earliest bounded Git author time. Main uses merge commit time. The estimate "
    "from main to production can include pre-push suite time and publication delay. "
    "Production uses the first attributable recorded deploy. "
    "Handoffs use local report and dispatch timestamps."
)
_FLOW_COHORT_FIELDS = (
    "identified", "eligible", "multi_or_side", "closure_unknown", "other", "unclaimed_events", "mixed_events",
)


def flow_days(value: str) -> int:
    days = int(value)
    if not 1 <= days <= 365:
        raise argparse.ArgumentTypeError("days must be in 1–365")
    return days


def _flow_require(condition: bool) -> None:
    if not condition:
        raise ValueError("invalid flow panel shape or values")


def _flow_shape(data: object, *fields: str) -> None:
    _flow_require(isinstance(data, dict) and data.keys() == set(fields))


def _flow_number(value: object, *, count: bool = False) -> bool:
    return type(value) in ((int,) if count else (int, float)) and 0 <= value <= _FLOW_MAX_NUMBER


def _flow_counts(data: dict, *keys: str) -> list[int]:
    counts = [data[k] for k in keys]
    _flow_require(all(_flow_number(n, count=True) for n in counts))
    return counts


def _flow_stats(first, second, n: int) -> None:
    if n:
        _flow_require(_flow_number(first) and _flow_number(second) and first <= second)
    else:
        _flow_require(first is None and second is None)


def _flow_rate(value, numerator: int, denominator: int) -> None:
    if denominator:
        expected = numerator / denominator
        _flow_require(_flow_number(value) and abs(value - expected) <= math.ulp(expected))
    else:
        _flow_require(value is None)


def _flow_guard_reason(data: dict, known: int) -> None:
    _flow_require(data["why"] in _FLOW_GUARD_REASONS or (known > 0 and data["why"] is None))


def _validate_flow_rows(rows: dict, eligible: int, deploy: dict) -> None:
    _flow_shape(rows, *FLOW_ROWS)
    for name, row in rows.items():
        _flow_shape(row, "median_h", "p90_h", "measured", "estimated", "unknown", "na", "reasons")
        measured, estimated, unknown, na = _flow_counts(row, "measured", "estimated", "unknown", "na")
        _flow_require(measured == 0 and estimated + unknown + na == eligible)
        _flow_stats(row["median_h"], row["p90_h"], estimated)
        if name in ("plan_wait", "review_wait"):
            valued_reason, unknown_reasons = "stage_gap_estimate", {"stage_evidence_missing"}
        else:
            valued_reason, unknown_reasons = "git_time_estimate", {"reversed_time"}
            if name in ("start_main", "start_prod"):
                unknown_reasons.add("missing_start")
            if name in ("start_prod", "main_prod"):
                unknown_reasons.add("in_baseline")
                unknown_reasons.add(deploy["why"] or "no_matching_deploy")
        reasons = row["reasons"]
        _flow_require(isinstance(reasons, dict))
        allowed = {valued_reason, "no_deploy_configured", *unknown_reasons}
        _flow_require(all(k in allowed and _flow_number(v, count=True) and v > 0 for k, v in reasons.items()))
        _flow_require(sum(reasons.values()) == estimated + unknown + na
                      and reasons.get(valued_reason, 0) == estimated
                      and reasons.get("no_deploy_configured", 0) == na)
        inapplicable = name in ("start_prod", "main_prod") and deploy["why"] == "no_deploy_configured"
        _flow_require(na == (eligible if inapplicable else 0))
    _flow_require(rows["main_prod"]["estimated"] == deploy["matched"]
                  and rows["start_prod"]["estimated"] <= deploy["matched"])


def _validate_flow_guards(guards: dict, shadow: dict, eligible: int, identified: int, matched: int) -> None:
    _flow_shape(guards, "rework", "revert", "owner", "cost")
    rework = guards["rework"]
    _flow_shape(rework, "affected", "closed", "open", "unknown", "rate", "why")
    affected, closed, opened, unknown = _flow_counts(rework, "affected", "closed", "open", "unknown")
    _flow_require(affected <= closed and closed + opened <= matched and closed + opened + unknown == eligible)
    _flow_rate(rework["rate"], affected, closed)
    _flow_guard_reason(rework, closed)

    revert = guards["revert"]
    _flow_shape(revert, "commits", "works", "per_work", "why")
    commits, works = _flow_counts(revert, "commits", "works")
    _flow_require(works == identified)
    _flow_rate(revert["per_work"], commits, works)
    _flow_guard_reason(revert, works)

    owner = guards["owner"]
    _flow_shape(owner, "total", "known", "unknown", "median", "why")
    known, unknown = _flow_counts(owner, "known", "unknown")
    _flow_require(known + unknown == eligible)
    if known:
        _flow_counts(owner, "total")
        _flow_require(_flow_number(owner["median"]) and owner["median"] <= owner["total"])
    else:
        _flow_require(owner["total"] is None and owner["median"] is None)
    _flow_guard_reason(owner, known)

    cost = guards["cost"]
    _flow_shape(cost, "known", "partial", "unknown", "median_tokens", "p90_tokens", "why")
    known, partial, unknown = _flow_counts(cost, "known", "partial", "unknown")
    _flow_require(known + partial + unknown == eligible)
    _flow_stats(cost["median_tokens"], cost["p90_tokens"], known)
    _flow_guard_reason(cost, known)

    _flow_shape(shadow, "sc_b", "sc_c")
    for key, item in shadow.items():
        _flow_shape(item, "observed", "blocked", "unknown", "na", "why")
        observed, blocked, unknown, na = _flow_counts(item, "observed", "blocked", "unknown", "na")
        _flow_require(blocked <= observed and observed + unknown + na == eligible)
        _flow_require(key == "sc_b" or na == 0)
        _flow_guard_reason(item, observed)


def _validate_flow(raw: bytes, days: int) -> dict:
    def unique_keys(pairs):
        data = dict(pairs)
        _flow_require(len(data) == len(pairs))
        return data

    _flow_require(len(raw) <= _FLOW_MAX_BYTES)
    panel = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    _flow_require(isinstance(panel, dict) and type(panel.get("v")) is int and panel["v"] == 1
                  and type(panel.get("days")) is int and panel["days"] == days and 1 <= days <= 365)
    if "why" in panel:
        _flow_shape(panel, "v", "days", "why")
        _flow_require(panel["why"] in _FLOW_PANEL_REASONS)
        return panel
    _flow_shape(panel, "v", "days", "now", "integration", "cohort", "deploy", "rows", "guards", "shadow")
    _flow_require(isinstance(panel["now"], str) and bool(_FLOW_TIMESTAMP.fullmatch(panel["now"])))
    datetime.fromisoformat(panel["now"])
    _flow_require(isinstance(panel["integration"], str) and bool(_review.GIT_SHA.fullmatch(panel["integration"])))

    cohort = panel["cohort"]
    _flow_shape(cohort, *_FLOW_COHORT_FIELDS)
    identified, eligible, multi, closure, other, _, _ = _flow_counts(cohort, *_FLOW_COHORT_FIELDS)
    _flow_require(eligible + multi + closure + other == identified)
    deploy = panel["deploy"]
    _flow_shape(deploy, "ok", "failed", "matched", "why")
    matched, = _flow_counts(deploy, "matched")
    _flow_require(matched <= eligible)
    why = deploy["why"]
    _flow_require(why is None or why in _FLOW_DEPLOY_REASONS)
    if why in ("deploy_unreadable", "deploy_invalid", "no_deploy_configured"):
        _flow_require(deploy["ok"] is None and deploy["failed"] is None and matched == 0)
    else:
        ok, _ = _flow_counts(deploy, "ok", "failed")
        _flow_require((ok == 0) == (why == "no_deploy_record"))
        if matched:
            _flow_require(ok >= (2 if why is None else 3))
    _validate_flow_rows(panel["rows"], eligible, deploy)
    _validate_flow_guards(panel["guards"], panel["shadow"], eligible, identified, matched)
    return panel


def _flow_diagnostics(stderr: bytes | None) -> None:
    if stderr:
        print(stderr[:4096].decode("utf-8", "backslashreplace").rstrip(), file=sys.stderr)


def flow_panel(root: Path, days: int = FLOW_DEFAULT_DAYS) -> dict:
    """Run and validate the on-demand read-only panel for both tower entry points."""
    failure = {"v": 1, "days": days}
    script = root / "scripts/process/process_kpis.py"
    try:
        if not script.is_file():
            return {**failure, "why": "module_unavailable"}
        if os.name != "posix" or not hasattr(os, "killpg"):
            return {**failure, "why": "execution_unavailable"}
        argv = [sys.executable, str(script), "flow-panel", "--json", "--days", str(days)]
        # Spool stdout before the size check. The diagnostic pipe keeps the
        # supervisor waiting if a descendant outlives the interpreter.
        with tempfile.TemporaryFile() as out:
            result = process_git.run_isolated(argv, cwd=root, timeout=FLOW_TIMEOUT, stdout=out,
                                              stderr=subprocess.PIPE)
            _flow_diagnostics(result.stderr)
            if result.returncode:
                return {**failure, "why": "child_failed"}
            out.seek(0)
            raw = out.read(_FLOW_MAX_BYTES + 1)
    except subprocess.TimeoutExpired as exc:
        _flow_diagnostics(exc.stderr)
        return {**failure, "why": "timeout"}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"tower flow: {exc}", file=sys.stderr)
        return {**failure, "why": "execution_unavailable"}
    try:
        return _validate_flow(raw, days)
    except (ValueError, RecursionError):
        return {**failure, "why": "invalid_payload"}


def render_flow(panel: dict) -> str:
    lines = [f"Flow · {panel['days']} days"]
    if "why" in panel:
        return "\n".join([*lines, FLOW_REASONS[panel["why"]]])
    lines.extend([f"Snapshot {panel['now']} · integration {panel['integration']}", FLOW_PROVENANCE])

    def value(number, unit=""):
        if number is None:
            return "—"
        return f"{number}{unit}" if type(number) is int else f"{number:.8g}{unit}"

    def metrics(record):
        return " · ".join(f"{key.replace('_', ' ')} {value(number)}" for key, number in record.items()
                          if key != "why")

    def reason(record):
        return f" · {FLOW_REASONS[record['why']]}" if record["why"] else ""

    lines.extend(["Cohort — " + metrics(panel["cohort"]), "Deploy — " + metrics(panel["deploy"]) + reason(panel["deploy"])])
    for key, row in panel["rows"].items():
        n = row["estimated"] + row["measured"]
        low = f" · confidence: low (n={n}<5)" if 0 < n < 5 else ""
        empty = " · No eligible works" if not panel["cohort"]["eligible"] else ""
        coverage = f"measured {row['measured']} · estimated {row['estimated']} · unknown {row['unknown']} · inapplicable {row['na']}"
        details = "; ".join(f"{FLOW_REASONS[code]} ({count})" for code, count in row["reasons"].items())
        lines.append(f"{FLOW_ROWS[key]} — median {value(row['median_h'], ' h')} · p90 {value(row['p90_h'], ' h')}"
                     f" · {coverage}{low}{empty}" + (f" · {details}" if details else ""))
    for key, record in {**panel["guards"], **panel["shadow"]}.items():
        lines.append(f"{FLOW_GUARDS[key]} — {metrics(record)}{reason(record)}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    # a path that is not UTF-8 reaches the output as its own bytes
    # (surrogateescape): escaped, never a crash (refutation)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    p = argparse.ArgumentParser(prog="tower.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--json", action="store_true")
    p.add_argument("--flow", action="store_true", help="compute the local work-to-production panel")
    p.add_argument("--days", type=flow_days, help="--flow: cohort window in days (default 28)")
    p.add_argument("--stale-minutes", type=int, default=None,
                   help="quiet budget for a worker (default: PROCESS_STALE_MINUTES, else the policy's "
                        "`stale_minutes`, else 60)")
    p.add_argument("--prompt-minutes", type=int, default=None,
                   help="how long a tmux worker may sit at a permission prompt (default: "
                        "PROCESS_PROMPT_MINUTES, else the policy's `prompt_minutes`, else 3)")
    p.add_argument("--hold-alarm-minutes", type=int, default=None,
                   help="age of an ended local phase (default: PROCESS_HOLD_ALARM_MINUTES, else the "
                        "policy's `hold_alarm_minutes`, else 240)")
    p.add_argument("--min-severity", choices=("high", "medium", "low"), default="low",
                   help="drop findings below this severity")
    p.add_argument("--remote", action="store_true",
                   help="fetch origin: branches and reports of other hosts join the table")
    p.add_argument("--all-reports", action="store_true",
                   help="include historical `done` reports older than 7 days")
    p.add_argument("--full-paths", action="store_true",
                   help="include all `in_flight` paths without the 20-path JSON cap")
    p.add_argument("--section", action="append", default=[], metavar="NAME",
                   help="with --json: print only these top-level keys (repeatable)")
    p.add_argument("--wait", action="store_true",
                   help="block until a report line arrives (or, with `stale` in --states, a live "
                        "session goes stale; with `prompt`, a tmux session sits at a permission "
                        "prompt); exit 0 on a match, 3 on timeout")
    p.add_argument("--timeout", type=float, default=1800, help="--wait: seconds before exit 3")
    p.add_argument("--states", type=_states, default=WAIT_STATES,
                   help="--wait: comma-separated report states that end the wait; `stale` adds "
                        "silent live sessions, `prompt` tmux sessions at a permission prompt")
    p.add_argument("root", nargs="?", default=".")
    a = p.parse_args(argv)
    if a.flow and (a.section or a.wait or a.remote):
        p.error("--flow cannot be combined with --section, --wait or --remote")
    if a.days is not None and not a.flow:
        p.error("--days needs --flow")
    if a.section and not a.json:
        p.error("--section needs --json")
    if a.wait and (a.json or a.section):
        p.error("--wait prints report lines, never the table: drop --json/--section")
    if a.section:
        unknown = [k for k in a.section if k not in SECTIONS]
        if unknown:
            p.error(f"unknown section(s) {', '.join(unknown)}; known: {', '.join(SECTIONS)}")
    root = Path(a.root).resolve()
    top = _git(root, "rev-parse", "--show-toplevel")
    if top:
        root = Path(top.strip())
    if a.flow:
        panel = flow_panel(root, a.days or FLOW_DEFAULT_DAYS)
        print(json.dumps(panel) if a.json else render_flow(panel))
        return 0
    if set(a.section) == {"controller"}:
        print(json.dumps(build(root, sections=a.section), indent=2, ensure_ascii=False))
        return 0
    stale_minutes = resolve_stale_minutes(root, a.stale_minutes)
    prompt_minutes = resolve_prompt_minutes(root, a.prompt_minutes)
    if a.wait:
        return wait(root, a.timeout, a.states, stale_minutes, prompt_minutes)
    remote = a.remote or os.environ.get("PROCESS_TOWER_REMOTE") == "1"
    table = build(root, stale_minutes, remote=remote, prompt_minutes=prompt_minutes,
                  all_reports=a.all_reports, full_paths=a.full_paths,
                  sections=a.section or None, hold_alarm_minutes=a.hold_alarm_minutes)
    keep = {"high": ("high",), "medium": ("high", "medium"), "low": ("high", "medium", "low")}[a.min_severity]
    if "findings" in table:
        table["findings"] = [f for f in table["findings"] if f["severity"] in keep]
    print(json.dumps(table, indent=2, ensure_ascii=False) if a.json else render(table))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
