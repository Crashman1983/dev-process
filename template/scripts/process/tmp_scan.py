#!/usr/bin/env python3
"""Leftovers in temp space, and temp space that is RAM (#493,
`docs/process/testing.md`, "Temp space").

A checkout, worktree or suite copy left in `/dev/shm` or a tmpfs `/tmp` holds
RAM until somebody removes it — 11 GB on one host, two OOM-killed suites. This
module finds them and says which are RAM; `tidy.py --tmp [--yes]` lists and
removes them; the tower shows them (`findings`: `leftover-tmp`, `tmp-in-ram`).

Reported broadly, removed narrowly. A candidate is the user's own top-level
entry under a scan root, at least MIN_BYTES, untouched for MIN_AGE_S and used by
no visible process (cwd, root, fd, maps, argv). It is removed only when all of
these hold: the walk is complete (no error, cap, budget, other device or mount
point beneath it); its git content is nothing, one registered worktree of this
project (removed through `dispatch.py`, its keep policy whole), or one clone
whose every ref and HEAD the project repository contains, with no stash and no
local change; only the user can reach it (a `0700` top directory older than
MIN_AGE_S, or a host where no other human user runs a process or holds a
session); and no own process uses it after it was renamed into a fresh
quarantine. Anything else is listed, never removed. Root is the host's
administrator and service accounts below UID 1000 do not use a user's checkout:
both named residuals.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

RAM_TYPES = frozenset({"tmpfs", "ramfs"})
MIN_BYTES = 100 * 1000 * 1000
MIN_AGE_S = 6 * 3600
WALK_CAP = 300_000  # entries over one whole scan
BUDGET_S = 4.0  # the walk's time budget: partial results, unfinished entries incomplete
CACHE = "process-tmp-scan.json"  # in the git common dir, shared by the tower and `tidy --tmp`
CACHE_S = 600
RECORD = "process-tidy-tmp.jsonl"  # in the git common dir: every removal
NOBODY = 65534
HUMAN_UID = 1000
_SYSTEM_PREFIXES = ("/proc", "/sys", "/run", "/dev")


def _sessions_default() -> list[tuple[int | None, str]] | None:
    """`(uid, user)` of every login session: `loginctl list-sessions --no-legend`, else
    `who`; None when neither can be read."""
    for argv in (["loginctl", "list-sessions", "--no-legend"], ["who"]):
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode != 0:
            continue
        return _parse_sessions(argv[0], r.stdout)
    return None


def _parse_sessions(tool: str, text: str) -> list[tuple[int | None, str]] | None:
    """The sessions of `loginctl list-sessions --no-legend` or `who` output; None when
    a line does not parse — an unread session may be another user's."""
    out = []
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if tool == "loginctl":
            if len(words) < 3 or not words[1].isdigit():
                return None
            out.append((int(words[1]), words[2]))
        else:
            out.append((None, words[0]))
    return out


def _user_name(uid: int) -> str | None:
    try:
        import pwd  # noqa: PLC0415
        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        return None


@dataclass
class Host:
    """What the scan reads of the host — every part replaceable in a test."""
    proc: Path = Path("/proc")
    mountinfo: Path = Path("/proc/self/mountinfo")
    uid: int = field(default_factory=lambda: os.getuid() if hasattr(os, "getuid") else -1)
    pid: int = field(default_factory=os.getpid)
    sessions: Callable[[], list[tuple[int | None, str]] | None] = _sessions_default
    user: str | None = None
    roots: tuple[Path, ...] | None = None  # None: the default scan roots
    clock: Callable[[], float] = time.time

    def __post_init__(self):
        if self.user is None:
            self.user = _user_name(self.uid)


# --- mounts -------------------------------------------------------------------------------

def _unescape(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        chunk = text[i + 1:i + 4]
        if text[i] == "\\" and len(chunk) == 3 and all(c in "01234567" for c in chunk):
            out.append(chr(int(text[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def mounts(host: Host) -> list[tuple[str, str, str]] | None:
    """`(mount point, fs type, options)` from mountinfo — the mount's options, then the
    superblock's; None when it cannot be read."""
    try:
        text = host.mountinfo.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    out = []
    for line in text.splitlines():
        left, sep, right = line.partition(" - ")
        f, r = left.split(), right.split()
        if not sep or len(f) < 6 or not r:
            continue
        out.append((_unescape(f[4]), r[0], f[5] + ("," + r[2] if len(r) > 2 else "")))
    return out


def _mount_of(path: str, table: list[tuple[str, str, str]]) -> tuple[str, str, str] | None:
    best = None
    for m in table:
        mp = m[0]
        if path == mp or path.startswith(mp.rstrip("/") + "/"):
            if best is None or len(mp) > len(best[0]):
                best = m
    return best


def is_ram(path: Path | str, table: list[tuple[str, str, str]] | None) -> bool | None:
    """Whether `path` lies on a tmpfs or ramfs; None when the mounts are unknown."""
    if table is None:
        return None
    m = _mount_of(str(path), table)
    return None if m is None else m[1] in RAM_TYPES


def scan_roots(host: Host, table: list[tuple[str, str, str]] | None) -> list[Path]:
    """`/tmp`, `/var/tmp`, the suite temp dir, and every writable RAM mount outside the
    system trees (`/run/user/<uid>` and `/dev/shm` included)."""
    if host.roots is not None:
        return list(host.roots)
    found = [Path("/tmp"), Path("/var/tmp"), Path(tempfile.gettempdir())]
    for mp, fstype, opts in table or []:
        if fstype not in RAM_TYPES or "rw" not in opts.split(","):
            continue
        own_run = mp == f"/run/user/{host.uid}" or mp.startswith(f"/run/user/{host.uid}/")
        if any(mp == p or mp.startswith(p + "/") for p in _SYSTEM_PREFIXES) and not own_run and mp != "/dev/shm":
            continue
        found.append(Path(mp))
    out, seen = [], set()
    for p in found:
        try:
            key = str(p.resolve())
        except (OSError, RuntimeError):
            continue
        if key not in seen and os.path.isdir(key):
            seen.add(key)
            out.append(Path(key))
    return out


# --- the walk -----------------------------------------------------------------------------

@dataclass
class Walk:
    bytes: int = 0
    newest: float = 0.0
    complete: bool = True
    why: str = ""
    gits: list[tuple[str, str]] = field(default_factory=list)  # (path, "dotgit-dir"|"dotgit-file"|"bare")


def walk(entry: Path, table: list[tuple[str, str, str]] | None, deadline: float, budget: list[int]) -> Walk:
    """Size, newest mtime and git content of `entry`, symlinks not followed. Incomplete on
    any error, the shared entry cap (`budget[0]`), the deadline, another device, or a
    mount point beneath it (also a same-device bind mount)."""
    w = Walk()
    try:
        top = os.lstat(entry)
    except OSError as exc:
        return Walk(complete=False, why=f"unreadable: {exc}")
    w.newest = top.st_mtime
    if not stat.S_ISDIR(top.st_mode):
        w.bytes = top.st_size
        return w
    exact = str(entry).rstrip("/")
    prefix = exact + "/"
    if table is None or any(mp == exact or mp.startswith(prefix) for mp, _t, _o in table):
        w.complete, w.why = False, "a mount point beneath it" if table is not None else "mounts unknown"
    stack = [str(entry)]
    while stack:
        if time.monotonic() > deadline or budget[0] <= 0:
            w.complete, w.why = False, "the walk's budget ran out"
            break
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError as exc:
            w.complete, w.why = False, f"unreadable: {exc}"
            continue
        with it:
            names, dirs = [], set()
            for e in it:
                budget[0] -= 1
                if budget[0] < 0 or (budget[0] % 1024 == 0 and time.monotonic() > deadline):
                    w.complete, w.why = False, "the walk's budget ran out"
                    stack.clear()
                    break
                names.append(e.name)
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError as exc:
                    w.complete, w.why = False, f"unreadable: {exc}"
                    continue
                w.newest = max(w.newest, st.st_mtime)
                if e.name == ".git":
                    w.gits.append((d, "dotgit-dir" if stat.S_ISDIR(st.st_mode) else "dotgit-file"))
                if stat.S_ISDIR(st.st_mode):
                    dirs.add(e.name)
                    if st.st_dev != top.st_dev:
                        w.complete, w.why = False, "another device beneath it"
                        continue
                    stack.append(e.path)
                else:
                    w.bytes += st.st_size
            if os.path.basename(d) != ".git" and "HEAD" in names and {"objects", "refs"} <= dirs:
                w.gits.append((d, "bare"))
    return w


# --- who uses what ------------------------------------------------------------------------

def _pids(host: Host) -> list[str] | None:
    try:
        return [n for n in os.listdir(host.proc) if n.isdigit()]
    except OSError:
        return None


def used_paths(host: Host) -> set[str] | None:
    """Every path a visible process of the user holds: cwd, root, open fds, mapped files,
    argv words that are paths. None when `/proc` cannot be read — nothing is unused then."""
    pids = _pids(host)
    if pids is None:
        return None
    out: set[str] = set()
    for pid in pids:
        base = host.proc / pid
        for link in ("cwd", "root"):
            try:
                out.add(os.readlink(base / link).removesuffix(" (deleted)"))
            except OSError:
                pass
        try:
            for fd in os.listdir(base / "fd"):
                try:
                    out.add(os.readlink(base / "fd" / fd).removesuffix(" (deleted)"))
                except OSError:
                    pass
        except OSError:
            pass
        try:
            for line in (base / "maps").read_text(errors="replace").splitlines():
                parts = line.split(None, 5)
                if len(parts) == 6 and parts[5].startswith("/"):
                    out.add(parts[5].removesuffix(" (deleted)"))
        except OSError:
            pass
        try:
            for word in (base / "cmdline").read_bytes().split(b"\0"):
                text = word.decode(errors="replace")
                if text.startswith("/"):
                    out.add(text)
                elif "=/" in text:
                    out.add(text.split("=", 1)[1])
        except OSError:
            pass
    out.discard("/")
    return out


def in_use(path: Path | str, used: set[str] | None) -> bool:
    if used is None:
        return True
    p = str(path).rstrip("/")
    return any(u == p or u.startswith(p + "/") for u in used)


def _hidepid(host: Host) -> bool:
    """Whether the proc mount hides other users' processes (`hidepid=1|2|invisible|
    noaccess`, or a mount we cannot find)."""
    table = mounts(host)
    if table is None:
        return True
    proc = str(host.proc).rstrip("/") or "/"
    for mp, fstype, opts in table:
        if mp == proc and fstype == "proc":
            return any(o.startswith("hidepid=") and o not in ("hidepid=0", "hidepid=off")
                       for o in opts.split(","))
    return False  # not a proc mount (a test's fake): nothing hidden by the kernel


def other_users(host: Host) -> bool:
    """Whether another human user may use the host: a process under a UID ≥ 1000 other
    than ours and `nobody`, or another user's login session. Unreadable, a status
    without its `Uid:` line, or a `/proc` that hides other users' processes: True."""
    if _hidepid(host):
        return True
    pids = _pids(host)
    if pids is None:
        return True
    for pid in pids:
        try:
            text = (host.proc / pid / "status").read_text(errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            return True
        uids = [line.split()[1:] for line in text.splitlines() if line.startswith("Uid:")]
        if len(uids) != 1 or not uids[0] or not all(v.isdigit() for v in uids[0]):
            return True
        if any(int(v) >= HUMAN_UID and int(v) not in (host.uid, NOBODY) for v in uids[0]):
            return True
    sessions = host.sessions()
    if sessions is None:
        return True
    return any((uid is not None and uid != host.uid) or (uid is None and name != host.user)
               for uid, name in sessions)


def exclusive_problem(st: os.stat_result, host: Host) -> str | None:
    """Why only the user cannot be shown to reach the entry, or None."""
    if st.st_uid != host.uid:
        return "not owned by the user"
    if stat.S_IMODE(st.st_mode) & 0o077 == 0 and host.clock() - st.st_ctime > MIN_AGE_S:
        return None
    if not other_users(host):
        return None
    return "other users may reach it (mode not 0700 and another user on the host)"


# --- git content --------------------------------------------------------------------------

def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        from process_git import git_environment  # noqa: PLC0415
        env = git_environment()
    except ImportError:
        env = None
    try:
        return subprocess.run(["git", "-C", str(cwd), "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
                              capture_output=True, text=True, timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None


def clone_problem(root: Path, clone: Path) -> str | None:
    """Why the clone at `clone` may hold work the project lacks, or None: (b) every
    ref's and HEAD's commit is in the project and contained in a project ref, (c) no
    stash, (d) no local change, and (e) no linked worktree (its HEAD and changes
    live elsewhere and die with the clone). Any git failure is a problem, and so is a
    clone without a commit."""
    refs = _git(clone, "for-each-ref", "--format=%(objectname) %(*objectname) %(refname)")
    if refs is None or refs.returncode != 0:
        return "git cannot list its refs"
    tips = []
    for line in refs.stdout.splitlines():
        words = line.split()
        if words and words[-1] == "refs/stash":
            return "a stash"
        if len(words) >= 2:
            tips.append(words[1] if len(words) == 3 else words[0])  # a tag: its commit
    head = _git(clone, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head is None or head.returncode != 0 or not head.stdout.strip():
        return "no commit at HEAD (git cannot read it)"
    tips.append(head.stdout.strip())
    linked = _git(clone, "worktree", "list", "--porcelain")
    if linked is None or linked.returncode != 0:
        return "git cannot list its worktrees"
    if sum(line.startswith("worktree ") for line in linked.stdout.splitlines()) != 1:
        return "a linked worktree of the clone"
    for sha in sorted(set(tips)):
        has = _git(root, "cat-file", "-e", f"{sha}^{{commit}}")
        if has is None or has.returncode != 0:
            return f"commit {sha[:12]} is not in the project repository"
        within = _git(root, "for-each-ref", "--count=1", f"--contains={sha}", "refs/heads", "refs/remotes",
                      "refs/tags")
        if within is None or within.returncode != 0 or not within.stdout.strip():
            return f"commit {sha[:12]} is on no project branch or tag"
    status = _git(clone, "status", "--porcelain", "--ignored=no")
    if status is None or status.returncode != 0:
        return "git cannot read its status"
    if status.stdout.strip():
        return "local changes"
    return None


def _worktrees(root: Path) -> dict[str, dict]:
    try:
        import dispatch  # noqa: PLC0415
        return {str(Path(e["path"]).resolve()): e for e in dispatch.worktree_entries(root)}
    except Exception:  # noqa: BLE001 — unknown worktrees: every git entry is list-only
        return {}


def classify(root: Path | None, entry: Path, w: Walk, worktrees: dict[str, dict]) -> tuple[str, object]:
    """`("none", None)`, `("worktree", entry)`, `("clone", path)` or `("list", why)`. A
    worktree or clone qualifies only as the scanned entry itself, never nested inside a
    folder (the folder's other content would go with it, or stay behind as "removed")."""
    if not w.gits:
        return "none", None
    if root is None:
        return "list", "a repository, and no project to compare it with"
    if len(w.gits) > 1:
        return "list", "more than one repository inside"
    (path, kind), = w.gits
    resolved = str(Path(path).resolve())
    if kind != "bare" and resolved != str(entry.resolve()):
        return "list", "a repository nested inside a directory"
    if kind == "dotgit-file":
        wt = worktrees.get(resolved)
        if wt is None or wt.get("main"):
            return "list", "a worktree of another repository, or one git does not know"
        return "worktree", wt
    if kind == "dotgit-dir":
        if resolved in worktrees:
            return "list", "the project's own checkout"
        return "clone", Path(path)
    return "list", "a bare repository"


# --- the scan -----------------------------------------------------------------------------

@dataclass
class Candidate:
    path: str
    bytes: int
    ram: bool | None
    newest: float
    complete: bool
    why: str
    kind: str  # none, worktree, clone, list
    detail: object
    dev: int
    ino: int
    uid: int
    mode: int


def scan(root: Path | None = None, host: Host | None = None, *, budget_s: float = BUDGET_S) -> dict:
    """The candidates under every scan root, RAM first, then by size; plus whether the
    suite temp dir is RAM. Partial when the budget runs out."""
    host = host or Host()
    table = mounts(host)
    used = used_paths(host)
    deadline = time.monotonic() + budget_s
    budget = [WALK_CAP]
    worktrees = _worktrees(root) if root is not None else {}
    found: list[Candidate] = []
    now = host.clock()
    for base in scan_roots(host, table):
        try:
            children = sorted(os.scandir(base), key=lambda e: e.name)
        except OSError:
            continue
        for e in children:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or st.st_uid != host.uid:
                continue
            path = Path(e.path)
            w = walk(path, table, deadline, budget)
            if w.bytes < MIN_BYTES or now - w.newest < MIN_AGE_S or (used is not None and in_use(path, used)):
                continue
            kind, detail = classify(root, path, w, worktrees)
            found.append(Candidate(str(path), w.bytes, is_ram(path, table), w.newest, w.complete, w.why,
                                   kind, detail, st.st_dev, st.st_ino, st.st_uid, st.st_mode))
    found.sort(key=lambda c: (c.ram is not True, -c.bytes))
    temp = tempfile.gettempdir()
    ram_checkouts = sorted(p for p in worktrees if is_ram(p, table))
    return {"candidates": found, "temp_ram": is_ram(temp, table), "temp": temp,
            "ram_checkouts": ram_checkouts, "used_known": used is not None}


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def _common(root: Path) -> Path | None:
    r = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(r.stdout.strip()) if r is not None and r.returncode == 0 and r.stdout.strip() else None


def findings(root: Path, host: Host | None = None) -> list[dict]:
    """Tower findings: `leftover-tmp` (high on RAM, low on disk) and `tmp-in-ram`
    (medium: the suite temp dir or a checkout of this project on a RAM mount). Cached
    CACHE_S in the common dir, shared with `tidy --tmp`."""
    common = _common(root)
    cache = common / CACHE if common else None
    if cache is not None and host is None:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if time.time() - data["t"] < CACHE_S and isinstance(data["findings"], list):
                return data["findings"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    result = scan(root, host)
    out = []
    for ram in (True, False):
        group = [c for c in result["candidates"] if (c.ram is True) == ram]
        if not group:
            continue
        total = sum(c.bytes for c in group)
        out.append({"kind": "leftover-tmp", "severity": "high" if ram else "low", "ram": ram,
                    "bytes": total, "paths": [c.path for c in group[:20]],
                    "what": f"{len(group)} leftover(s) in {'RAM' if ram else 'temp space'}, {_human(total)}: "
                            + ", ".join(c.path for c in group[:5]),
                    "because": "unused temp copies hold " + ("RAM until removed" if ram else "disk")
                               + " — `tidy.py --tmp` lists them, `--tmp --yes` removes what is provably "
                                 "unused (testing.md, Temp space)"})
    ram_paths = ([result["temp"]] if result["temp_ram"] else []) + result["ram_checkouts"]
    if ram_paths:
        out.append({"kind": "tmp-in-ram", "severity": "medium", "ram": True, "paths": ram_paths,
                    "what": "temp space or a checkout is in RAM: " + ", ".join(ram_paths[:5]),
                    "because": "a tmpfs counts against memory: never put checkouts, worktrees or build output "
                               "there; use a disk TMPDIR or the scratchpad (testing.md, Temp space)"})
    if cache is not None and host is None:
        try:
            fd, tmp = tempfile.mkstemp(prefix=f".{CACHE}.", suffix=".tmp", dir=cache.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({"t": time.time(), "findings": out}))
                os.replace(tmp, cache)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        except OSError:
            pass
    return out


def forget_cache(root: Path | None) -> None:
    """Drops the cached findings: after a removal the tower must not show it CACHE_S on."""
    common = _common(root) if root is not None else None
    if common is not None:
        with contextlib.suppress(OSError):
            (common / CACHE).unlink()


# --- removal ------------------------------------------------------------------------------

def removal_problem(root: Path | None, c: Candidate, host: Host) -> str | None:
    """Why `c` stays (list-only), checked before the quarantine; None: it may go."""
    if not c.complete:
        return f"the walk is incomplete ({c.why})"
    if used_paths(host) is None:
        return "the processes cannot be read — nothing counts as unused"
    if c.kind == "list":
        return str(c.detail)
    if c.kind == "clone":
        problem = clone_problem(root, c.detail)  # type: ignore[arg-type]
        if problem:
            return problem
    try:
        st = os.lstat(c.path)
    except OSError:
        return "gone"
    if (st.st_dev, st.st_ino, st.st_uid, st.st_mode) != (c.dev, c.ino, c.uid, c.mode):
        return "it changed since the scan"
    problem = exclusive_problem(st, host)
    if problem or c.kind != "worktree":
        return problem
    return _worktree_keep_reason(root, c.detail)  # dispatch owns the keep policy


def _worktree_keep_reason(root: Path | None, wt) -> str | None:
    import dispatch  # noqa: PLC0415
    import tidy  # noqa: PLC0415
    return dispatch.worktree_keep_reason(root, wt, tidy.worktree_base(root), dispatch.records(root))


def remove(root: Path | None, c: Candidate, host: Host) -> str | None:
    """Removes `c` when it may go: None, or why it stayed. A worktree goes through
    `dispatch.remove_worktree`; anything else is renamed into a fresh quarantine on
    the same filesystem, re-checked for users, and removed there."""
    problem = removal_problem(root, c, host)
    if problem:
        return problem
    if c.kind == "worktree":
        import dispatch  # noqa: PLC0415
        import tidy  # noqa: PLC0415
        return dispatch.remove_worktree(root, Path(c.detail["path"]), tidy.worktree_base(root))
    src = Path(c.path)
    try:
        quarantine = Path(tempfile.mkdtemp(prefix=".process-tidy-q-", dir=src.parent))
    except OSError as exc:
        return f"no quarantine: {exc}"
    moved = quarantine / src.name
    try:
        os.rename(src, moved)
    except OSError as exc:
        os.rmdir(quarantine)
        return f"cannot move it aside: {exc}"
    used = used_paths(host)
    try:
        st = os.lstat(moved)
        same = (st.st_dev, st.st_ino, st.st_uid, st.st_mode) == (c.dev, c.ino, c.uid, c.mode)
    except OSError:
        same = False
    why = None if same else "it changed during the move"
    if why is None and (in_use(moved, used) or in_use(src, used)):
        why = "in use"
    if why is None and c.kind == "clone":
        # what a short-lived process committed or changed before the move: checked
        # where nobody can reach it by the old path any more
        why = clone_problem(root, moved)  # type: ignore[arg-type]
    if why is not None:
        try:
            os.rename(moved, src)
            os.rmdir(quarantine)
        except OSError as exc:
            return f"{why} after the move, and it could not be put back: {exc} (it is in {quarantine})"
        return why
    _rmtree(quarantine)
    if quarantine.exists():
        return f"partly removed: {quarantine} is left"
    return None


def _rmtree(path: Path) -> None:
    """Removes the quarantine whole: a read-only directory inside (a Go module cache)
    is made writable first — never through a symlink."""
    def fix(func, p, _exc):
        parent = os.path.dirname(p)
        with contextlib.suppress(OSError):
            if not os.path.islink(parent):
                os.chmod(parent, 0o700)
            if os.path.isdir(p) and not os.path.islink(p):
                os.chmod(p, 0o700)
        with contextlib.suppress(OSError):
            func(p)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=fix)
    else:  # pragma: no cover
        shutil.rmtree(path, onerror=fix)


def record_removal(root: Path | None, c: Candidate) -> None:
    common = _common(root) if root is not None else None
    if common is None:
        return
    line = json.dumps({"t": time.time(), "path": c.path, "bytes": c.bytes, "ram": c.ram, "kind": c.kind})
    try:
        with (common / RECORD).open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def run(root: Path | None, *, yes: bool, host: Host | None = None, out=print) -> int:
    """`tidy.py --tmp [--yes]`: lists every candidate, RAM first; with `yes` removes
    those that may go and records each removal."""
    host = host or Host()
    result = scan(root, host, budget_s=30.0)
    if not result["used_known"]:
        out("tidy --tmp: /proc cannot be read — nothing counts as unused, nothing is removed")
    if result["temp_ram"]:
        out(f"tidy --tmp: the temp dir {result['temp']} is in RAM — use a disk TMPDIR (testing.md, Temp space)")
    for c in result["candidates"]:
        where = {True: "RAM", False: "disk", None: "?"}[c.ram]
        verdict = removal_problem(root, c, host)
        if yes and verdict is None:
            verdict = remove(root, c, host)
            if verdict is None:
                record_removal(root, c)
                forget_cache(root)
                out(f"removed  {_human(c.bytes):>8}  {where:4}  {c.path}")
                continue
        out(f"{'kept' if yes else 'listed':7}  {_human(c.bytes):>8}  {where:4}  {c.path}"
            f"  — {verdict or 'may be removed (--yes)'}")
    if not result["candidates"]:
        out("tidy --tmp: no leftovers in temp space")
    return 0
