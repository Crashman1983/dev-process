#!/usr/bin/env python3
"""Test lanes: one visible, bounded queue per host — instead of agents in
parallel worktrees thrashing one CPU, or one agent sitting blind in an hour's
wait (`docs/process/testing.md`, "Test lanes are a shared resource").

    lane.py run [--lane NAME] [--wait SECONDS] [--label TEXT] [--no-nice] [--out REL] -- CMD...
    lane.py wait [--lane NAME] [--wait SECONDS] [--quiet]   # until free, run nothing
    lane.py status                                          # who holds which lane

Lanes come from `docs/process/testing.local.json` (`lanes`; default `scoped`
for short runs, `full` for the train's suite, which yields CPU with `nice`).
Runs within one lane are serialised by an exclusive `fcntl.flock` on
`<dir>/test-lane-<lane>.lock`; the holder is named in `<lane>.status` next to
it. The lock is the truth — a killed holder frees the lane with its process.
The directory is `PROCESS_LANE_DIR`, else the config's `lane_dir` (a relative
one at the project root), else
`$XDG_STATE_HOME/process-lanes` (`~/.local/state/process-lanes`): one queue per
host, across clones. A project that kept its own lane script uses the same
file names and status record, so both share one lock on a host.

The wait is bounded: past it, nothing runs and the exit is 75 (EX_TEMPFAIL)
with the holder named — a hook inside an agent's tool call must not sit out
its own timeout (downstream: a hook queued 40 minutes behind a full run, the
tool call died at 96 %, the retry started from zero, five times). `hold`
raises LaneBusy and writes nothing; whoever then really gives up — `run` and
`wait` here, `test_select.py run`, `finish --tests`, a library caller that
stops — calls `give_up`, which, inside the train's suite run
(`PROCESS_SUITE_ABORT` set), appends `lane-busy <lane> dir=<lane directory>
<holder>` to that marker: the train reads the run as aborted, not red
(`docs/process/train.md`). A caller that catches LaneBusy and takes another
lane gave nothing up and writes nothing (#448). A hold
inside a hold of the same lane is a pass-through (`PROCESS_LANE_HELD`): a
hook run from a lane-held command would otherwise wait for itself.

Without `fcntl` (Windows) there is no lock: the run goes ahead unqueued and
says so once — lanes are a Unix host's queue.

A lane with `host` and `remote_root` is a remote lane (v2.117, #488): `run` on it
pushes HEAD to the host and runs the command there, under the host's lock and
after the host profile's checks; exit 0 only when that run was a measurement,
75 with an abort line otherwise (`docs/process/testing.md`, "Remote lanes").

    lane.py doctor [--lane NAME]                            # check a remote lane's host

v2.118 (#497): a remote run has a deadline (`run_timeout`, and
`PROCESS_SUITE_DEADLINE` − `RESERVE_S` from the caller's suite), the host kills every
descendant as a subreaper, the run sees only `LOGIN_KEEP` + `host_env` (never the
login profile), foreign paths in the command are refused (`host_paths` opens a
prefix), and `run --out REL` gives the command a cleared output directory that comes
back with `REL/.lane.json`. A failed clean-up or a leftover process is a warning and a
ledger entry (`cleanup_findings`, the tower's `lane-cleanup`), never the verdict.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as _dt
import fnmatch
import hashlib
import hmac
import io
import json
import math
import os
import posixpath
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import process_git  # noqa: E402
import testing_config  # noqa: E402

EX_TEMPFAIL = 75
HELD_ENV = "PROCESS_LANE_HELD"
DIR_ENV = "PROCESS_LANE_DIR"
POLL_S = 2.0
NOTE_EVERY_S = 60.0
QUEUE_RESERVE_S = 1.0  # time to report a busy lane before the caller's suite deadline


class LaneBusy(RuntimeError):
    """The wait budget ran out; nothing ran. `str()` names the holder."""

    def __init__(self, message: str, *, wait: float | None = None):
        super().__init__(message)
        self.wait = wait


def _git(root: Path | None, *args: str) -> str:
    try:
        rc, out, _err = _registered(["git", *(["-C", str(root)] if root else []), *args], timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.decode("utf-8", "replace").strip() if rc == 0 else ""


def _root() -> Path | None:
    top = _git(None, "rev-parse", "--show-toplevel")
    return Path(top) if top else None


def config(root: Path | None = None) -> dict:
    """The lane settings: {"dir": Path, "lanes": {name: {wait, nice}}}.
    ConfigError propagates — a malformed configuration queues nothing."""
    root = root if root is not None else _root()
    if os.environ.get(POLICY_ENV):
        # the wrapper on the host of a remote run: the caller's test policy (it equals the
        # clone's file — the caller refuses any other; the command's env lacks this variable)
        try:
            raw = json.loads(Path(os.environ[POLICY_ENV]).read_text(encoding="utf-8")).get("config") or {}
        except (OSError, ValueError, AttributeError) as exc:
            raise testing_config.ConfigError(f"{POLICY_ENV}: {exc}") from exc
        cfg = testing_config.parse(raw)
    else:
        cfg = testing_config.load(root) if root else None
    lanes = cfg["lanes"] if cfg else testing_config._lanes(None)
    if os.environ.get(DIR_ENV):
        where = Path(os.environ[DIR_ENV]).expanduser()
    elif cfg and cfg.get("lane_dir"):
        # relative to the project root, as testing_config reads it — never to the
        # cwd: a worktree's give-up would name another directory than the train's
        where = root / Path(cfg["lane_dir"]).expanduser()
    else:
        state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
        where = Path(state).expanduser() / "process-lanes"
    return {"dir": where, "lanes": lanes}


def _fcntl():
    try:
        import fcntl  # noqa: PLC0415 — absent on Windows; only a lock needs it
    except ImportError:
        return None
    return fcntl


def _paths(where: Path, lane: str) -> tuple[Path, Path]:
    return where / f"test-lane-{lane}.lock", where / f"test-lane-{lane}.status"


SLOT_ENV = "PROCESS_LANE_SLOT"
RESOURCE_ENV = "PROCESS_LANE_RESOURCE"


def _slot_paths(where: Path, lane: str, slot: int | None = None) -> tuple[Path, Path]:
    if slot is None:
        return _paths(where, lane)
    return where / f"test-lane-{lane}-slot-{slot}.lock", where / f"test-lane-{lane}-slot-{slot}.status"


def _slot_spec(settings: dict | None, lane: str) -> tuple[int, list[str] | None]:
    if not settings or lane not in settings.get("lanes", {}):
        return 1, None
    spec = settings["lanes"][lane]
    resources = spec.get("resources")
    slots = int(spec.get("slots", len(resources) if resources else 1))
    return max(1, slots), list(resources) if resources else None


def _slot_lock_free(lock: Path) -> bool | None:
    fcntl = _fcntl()
    if fcntl is None or not lock.exists():
        return None if fcntl is None else True
    try:
        with open(lock, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return True
    except BlockingIOError:
        return False
    except OSError:
        return None


def _lock_free(where: Path, lane: str) -> bool | None:
    """True when nobody holds the lane (the kernel's lock says so), None when
    it cannot be told (no fcntl, unreadable lock file)."""
    lock, _status = _paths(where, lane)
    return _slot_lock_free(lock)


def _holder_at(lock: Path, status: Path, lane: str) -> dict | None:
    free = _slot_lock_free(lock)
    if free:
        with contextlib.suppress(OSError):
            status.unlink()  # a crashed holder's leftover; the lock says free
        return None
    try:
        return json.loads(status.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if free is None:
            return None
        return {"lane": lane, "label": "unknown holder (status file unreadable)", "pid": 0, "started": 0}


def holder(where: Path, lane: str, slot: int | None = None) -> dict | None:
    """The holder's status record, None when the lane (or slot) is free."""
    lock, status = _slot_paths(where, lane, slot)
    return _holder_at(lock, status, lane)


def _format_holder(h: dict) -> str:
    started = float(h.get("started") or 0)
    mins = int((time.time() - started) // 60) if started else 0
    since = _dt.datetime.fromtimestamp(started).strftime("%H:%M") if started else "?"
    mode = " [local fallback]" if h.get("local_fallback") else ""
    return (f"held by pid {h.get('pid') or '?'}{mode} — {h.get('label') or 'unlabelled'} "
            f"({h.get('branch') or h.get('cwd') or '?'}) since {since} ({mins} min)")


def describe(where: Path, lane: str, settings: dict | None = None) -> str:
    """`<lane>: free` or `<lane>: held by pid <p> — <label> (<branch>) since HH:MM (<n> min)`
    — the line the train, the tower and dispatch read. Multi-slot lanes report busy/total slots."""
    slots, resources = _slot_spec(settings, lane)
    if slots == 1 and resources is None:
        h = holder(where, lane)
        if h is None:
            return f"{lane}: free"
        return f"{lane}: {_format_holder(h)}"
    parts: list[str] = []
    busy = 0
    local_fallback = False
    for i in range(slots):
        h = holder(where, lane, slot=i)
        tag = f"slot {i}" + (f" ({resources[i]})" if resources and i < len(resources) else "")
        if h is None:
            parts.append(f"{tag}: free")
        else:
            busy += 1
            local_fallback |= bool(h.get("local_fallback"))
            parts.append(f"{tag}: {_format_holder(h)}")
    if busy == 0:
        return f"{lane}: free ({slots} slots)"
    mode = " [local fallback]" if local_fallback else ""
    return f"{lane}: {busy}/{slots} slots busy{mode} — " + "; ".join(parts)


def _held_marks() -> list[str]:
    try:
        marks = json.loads(os.environ.get(HELD_ENV, "[]"))
    except ValueError:
        return []
    return [m for m in marks if isinstance(m, str)] if isinstance(marks, list) else []


def _mark(where: Path, lane: str) -> str:
    return f"{where.resolve()}\n{lane}"


def give_up(lane: str, holder: str, *, settings: dict | None = None,
            where: Path | None = None) -> None:
    """Say that a hold of `lane` was given up for good: append `lane-busy <lane>
    dir=<lane directory> <holder>` to the train's abort marker (train.py,
    `docs/process/train.md`) — the run then reads aborted, not red, also under `make -k`,
    which turns the exit 75 into its own 2. Only the caller that stops after LaneBusy
    calls it; one that takes another lane gave nothing up (#448). `holder` is the
    LaneBusy's text (its `<lane>: ` is dropped) or the holder's description. The directory
    is `where`, else `settings["dir"]`, else `config()`'s, resolved and percent-encoded
    (a space would split the line); the train counts only lines of its own lane
    directory and lines without `dir=`. Only when the variable is set — through the one
    writer, `process_git.note_suite_abort` (append only, never creating, never blocking).
    A failure to write changes nothing."""
    if not os.environ.get(process_git.SUITE_ABORT_ENV):
        return
    if where is None:
        where = (settings or config())["dir"]
    named = urllib.parse.quote(str(Path(where).expanduser().resolve()), safe="/")
    who = holder.removeprefix(f"{lane}: ")
    process_git.note_suite_abort(f"lane-busy {lane} dir={named} {who}")


def _write_status(where: Path, lane: str, label: str, *,
                  slot: int | None = None, resource: str | None = None, local_fallback: bool = False,
                  branch: str | None = None) -> None:
    _lock, status = _slot_paths(where, lane, slot)
    if branch is None:
        branch = _git(None, "rev-parse", "--abbrev-ref", "HEAD")
    record: dict = {"lane": lane, "label": label, "pid": os.getpid(), "started": time.time(),
                    "cwd": os.getcwd(), "branch": branch}
    if slot is not None:
        record["slot"] = slot
    if resource is not None:
        record["resource"] = resource
    if local_fallback:
        record["local_fallback"] = True
    process_git.atomic_write_json(status, record, indent=None, trailing_newline=False)


@contextlib.contextmanager
def hold(lane: str, *, wait: float | None = None, label: str = "", quiet: bool = False,
         settings: dict | None = None, local_fallback: bool = False, branch: str | None = None):
    """Hold `lane` (or one free slot of a multi-slot lane) for the body: wait up to
    `wait` seconds (the lane's own budget by default), capped by the caller's suite
    deadline. Raise LaneBusy past it and write nothing: a caller that stops then
    calls `give_up`. A hold of a lane this
    process tree already holds passes through. Children inherit the mark (and for
    multi-slot lanes, `PROCESS_LANE_SLOT` / `PROCESS_LANE_RESOURCE`)."""
    settings = settings or config()
    if lane not in settings["lanes"]:
        raise ValueError(f"no lane {lane!r} (configured: {', '.join(settings['lanes'])})")
    where = settings["dir"]
    budget = settings["lanes"][lane]["wait"] if wait is None else wait
    slots, resources = _slot_spec(settings, lane)
    multi = slots > 1 or resources is not None
    mark = _mark(where, lane) if where.exists() else f"{where}\n{lane}"
    if mark in _held_marks():
        yield
        return
    fcntl = _fcntl()
    if fcntl is None:
        if not quiet:
            print(f"lane: no fcntl on this platform — {lane} runs unqueued", file=sys.stderr)
        prev_slot = os.environ.get(SLOT_ENV)
        prev_res = os.environ.get(RESOURCE_ENV)
        if multi:
            os.environ[SLOT_ENV] = "0"
            if resources:
                os.environ[RESOURCE_ENV] = resources[0]
        try:
            yield
        finally:
            if multi:
                if prev_slot is None:
                    os.environ.pop(SLOT_ENV, None)
                else:
                    os.environ[SLOT_ENV] = prev_slot
                if prev_res is None:
                    os.environ.pop(RESOURCE_ENV, None)
                else:
                    os.environ[RESOURCE_ENV] = prev_res
        return
    where.mkdir(parents=True, exist_ok=True)
    mark = _mark(where, lane)
    suite_left = _suite_left(QUEUE_RESERVE_S)
    if suite_left is not None:
        budget = min(budget, max(0.0, suite_left))
    deadline = time.monotonic() + budget
    last_note = time.monotonic() - NOTE_EVERY_S
    fh = None
    chosen_slot: int | None = None
    chosen_status: Path | None = None
    try:
        if not multi:
            lock, status = _paths(where, lane)
            fh = open(lock, "a+")
            chosen_status = status
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    pass
                now = time.monotonic()
                if now >= deadline:
                    raise LaneBusy(describe(where, lane, settings), wait=budget)
                if not quiet and now - last_note >= NOTE_EVERY_S:
                    print(f"… lane {describe(where, lane, settings)} — waiting, "
                          f"{int(deadline - now) // 60} min budget left", file=sys.stderr, flush=True)
                    last_note = now
                time.sleep(min(POLL_S, max(0.05, deadline - now)))
        else:
            while True:
                for i in range(slots):
                    lock_i, status_i = _slot_paths(where, lane, i)
                    cand = open(lock_i, "a+")
                    try:
                        fcntl.flock(cand.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fh = cand
                        chosen_slot = i
                        chosen_status = status_i
                        break
                    except BlockingIOError:
                        cand.close()
                    except BaseException:
                        cand.close()
                        raise
                if fh is not None:
                    break
                now = time.monotonic()
                if now >= deadline:
                    raise LaneBusy(describe(where, lane, settings), wait=budget)
                if not quiet and now - last_note >= NOTE_EVERY_S:
                    print(f"… lane {describe(where, lane, settings)} — waiting, "
                          f"{int(deadline - now) // 60} min budget left", file=sys.stderr, flush=True)
                    last_note = now
                time.sleep(min(POLL_S, max(0.05, deadline - now)))

        chosen_resource = (resources[chosen_slot]
                           if (resources is not None and chosen_slot is not None and chosen_slot < len(resources))
                           else None)
        _write_status(where, lane, label or "lane hold", slot=chosen_slot, resource=chosen_resource,
                      local_fallback=local_fallback, branch=branch)
        previous = os.environ.get(HELD_ENV)
        prev_slot = os.environ.get(SLOT_ENV)
        prev_res = os.environ.get(RESOURCE_ENV)
        os.environ[HELD_ENV] = json.dumps([*_held_marks(), mark])
        if multi and chosen_slot is not None:
            os.environ[SLOT_ENV] = str(chosen_slot)
            if chosen_resource is not None:
                os.environ[RESOURCE_ENV] = chosen_resource
            else:
                os.environ.pop(RESOURCE_ENV, None)
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop(HELD_ENV, None)
            else:
                os.environ[HELD_ENV] = previous
            if multi:
                if prev_slot is None:
                    os.environ.pop(SLOT_ENV, None)
                else:
                    os.environ[SLOT_ENV] = prev_slot
                if prev_res is None:
                    os.environ.pop(RESOURCE_ENV, None)
                else:
                    os.environ[RESOURCE_ENV] = prev_res
            if chosen_status is not None:
                with contextlib.suppress(OSError):
                    chosen_status.unlink()
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        if fh is not None:
            fh.close()


def niced(settings: dict, lane: str, argv: list[str]) -> list[str]:
    """`argv` under the lane's `nice`, where the lane asks for one and `nice` exists."""
    level = settings["lanes"].get(lane, {}).get("nice", 0)
    if level and os.name == "posix":
        return ["nice", "-n", str(level), *argv]
    return argv


def tempfail_message(busy: LaneBusy, wait: float) -> str:
    wait = wait if busy.wait is None else busy.wait
    return (f"✗ lane {busy} — wait budget of {int(wait) // 60} min exhausted; nothing ran.\n"
            f"  Not a gate failure: `scripts/process/lane.py status` names the holder; push again "
            f"once it is free, or let a certificate carry the evidence (`test_select.py run --certify`).")


# ---------------------------------------------------------------- remote lanes (v2.117, #488)
#
# A lane with `host` (`testing.local.json`) runs `lane.py run` on that host over ssh: the
# exact HEAD is pushed to `<remote_root>/repo.git` as `refs/lane/<id>/head` (with the local
# `origin/<default>` as `refs/lane/<id>/base`), a run clone `runs/<id>` is made there, and
# the clone's own `lane.py run` runs the command in HERE mode — under the host's lock, after
# the host profile's checks, with the caller's test policy (`runs/<id>.lane/policy.json`).
# Exit 0 means measured: the host ran the pushed tree, clean before and after, under one
# tool fingerprint; anything else is exit 75 with a `lane-busy … remote <host> <reason>`
# abort line — never a green, never red (`docs/process/testing.md`, "Remote lanes").

HERE_ENV = "PROCESS_LANE_HERE"          # set on the host (and the owner's "run here anyway")
REMOTE_RUN_ENV = "PROCESS_LANE_REMOTE_RUN"
POLICY_ENV = "PROCESS_LANE_POLICY"      # the caller's test policy, on the host
SSH_ENV = "PROCESS_LANE_SSH"            # the ssh command (tests: a local shim); also the push's
CLOCK_ENV = "PROCESS_LANE_CLOCK"        # HH:MM — the host clock for the busy window (tests)
DEFAULT_SSH = "ssh -o BatchMode=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
IMPLICIT_TOOLS = ("git --version", "python3 --version")
# the template's own host checks, before the project's `require` (probe 2026-12-01)
GENERIC_REQUIRE = (
    ("git identity", "git config user.name >/dev/null && git config user.email >/dev/null"),
    ("tmp not in RAM", 't=$(stat -f -c %T "${TMPDIR:-/tmp}") && [ "$t" != tmpfs ] && [ "$t" != ramfs ]'),
    ("fs.protected_hardlinks readable", "test -r /proc/sys/fs/protected_hardlinks"),
)
PUSH_TIMEOUT_S = 300.0
FETCH_TIMEOUT_S = 300.0
CHECK_TIMEOUT_S = 120.0
SETUP_TIMEOUT_S = 1800.0
PRUNE_AGE_S = 24 * 3600.0
PROFILE_KEYS = ("require", "tools", "match_local", "setup", "runner", "host_env")
PROFILE_CONTRACT = 2  # v2.118 #497: `runner`, `host_env`, probes under the allowlist

# v2.118 #497 — the run deadline and its budget (plan L, "Deadline"). Host side: the kill
# walk and the report fit in the link grace; local side: link grace, fetch, clean-up and
# the recipe's post-steps fit in the reserve kept below the caller's own deadline.
KILL_GRACE_S = 5.0        # SIGTERM → SIGKILL in the kill walk
KILL_TOTAL_S = 15.0       # the kill walk gives up after this (survivors are a clean-up failure)
REPORT_S = 5.0            # writing the deadline report
LINK_GRACE_S = 45.0       # the local watchdog: a host that never answers past the run deadline
FETCH_SHARE_S = 45.0      # what the reserve guarantees the fetch after a run that used its deadline
CLEANUP_SHARE_S = 15.0
POST_STEPS_S = 15.0       # the recipe's own local steps after the lane call
RESERVE_S = 120.0         # the run deadline sits this far below PROCESS_SUITE_DEADLINE
FETCH_MARGIN_S = 15.0     # fetch and clean-up end this far before PROCESS_SUITE_DEADLINE
CLEANUP_TIMEOUT_S = 30.0
OWED_SEND_MAX = 20        # owed clean-ups one run sends (one ssh argument: E2BIG, round 1 A5)
OWED_KEEP_MAX = 200
LOGIN_KEEP = ("HOME", "USER", "LOGNAME", "SHELL", "TMPDIR")
DEFAULT_HOST_PATH = "/usr/local/bin:/usr/bin:/bin"
OUT_ENV = "PROCESS_LANE_OUT"            # `run --out REL`: the absolute REL where the command runs
LANE_ROOT_ENV = "PROCESS_LANE_ROOT"     # … and that checkout's root
_RUN_ID = re.compile(r"[0-9a-f]{12}-[0-9]{14}-[0-9]+\Z")
_OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
# v2.120 #505 — the delta push: kept refs per caller clone and lane, and the host repo's
# bounded growth (plan L, Decisions 3–5). Module constants, no config key (Decision 7).
KEEP_NS = "refs/lane-keep/"
KEEP_MAX = 32                           # kept pairs per host repo, evicted by last use
MAINTAIN_ROLL_MAX_BYTES = 128 << 20     # a run's repack rolls at most this much
MAINTAIN_TIMEOUT_S = 60.0               # the repack's cap without a run deadline
MAINTAIN_MIN_BUDGET_S = 5.0             # below this budget no repack is tried
MAINTAIN_DEADLINE_MARGIN_S = 30.0       # the repack ends this far before the run deadline
GEOMETRIC_GIT = (2, 32)                 # `repack --geometric` exists since git 2.32


def _lane_here(env=None) -> bool:
    value = (os.environ if env is None else env).get(HERE_ENV)
    if not value:
        return False
    if value in ("1", "true", "yes"):
        return True
    raise testing_config.ConfigError(f"{HERE_ENV}={value!r} is invalid; use 1, true, yes or unset it")


def remote_spec(settings: dict, lane: str) -> dict | None:
    """The lane's spec when `lane.py run` on it goes to a host; None for a local lane and
    on the host itself (`PROCESS_LANE_HERE`, the recursion guard)."""
    if _lane_here():
        return None
    spec = settings["lanes"].get(lane) or {}
    return spec if spec.get("host") else None


def profile(spec: dict) -> str:
    """sha256 of the lane's host profile texts — `certificate.lane_suffix` computes the
    same from the same `_lanes` output (plan A1)."""
    # by type (v2.118 round 1 B4): `host_env` is a mapping — its values name the host's tools
    keys = {k: (dict(spec.get(k) or {}) if k == "host_env" else list(spec.get(k) or [])) for k in PROFILE_KEYS}
    body = json.dumps({**keys, "contract": PROFILE_CONTRACT}, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def fingerprint(profile_hex: str, outputs: list) -> str:
    """16 hex naming the host's tools (the `tools` probes' outputs) under one profile."""
    body = json.dumps({"profile": profile_hex, "tools": outputs}, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _common_dir(root: Path) -> Path | None:
    out = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(out) if out else None


def cache_path(root: Path, lane: str) -> Path | None:
    """`<git-common-dir>/process-lanes/remote/<lane>.json`: the fingerprint of the last
    measured run (or doctor) — what readers key on, without ssh."""
    common = _common_dir(root)
    return common / "process-lanes" / "remote" / f"{lane}.json" if common else None


@contextlib.contextmanager
def _locked_cache(root: Path, lane: str):
    """Serialize a result's cache update and rollback with other runs and doctor."""
    path = cache_path(root, lane)
    if path is None:
        raise OSError("Git cannot name the common directory")
    with process_git.FileLock(path.with_suffix(".lock")):
        yield path


def _write_cache(root: Path, lane: str, spec: dict, fp: str, outputs: list) -> bool:
    """Record the fingerprint. False if Git cannot name the cache, or raise on I/O failure."""
    path = cache_path(root, lane)
    if path is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    process_git.atomic_write_json(path, {"host": spec["host"], "remote_root": spec["remote_root"],
                                         "profile": profile(spec), "fp": fp, "tools": outputs,
                                         "time": time.time()})
    return True


def evidence_suffix(root: Path) -> str | None:
    """What every reuse key appends (certificates, the train's memo, pre-push stamps):
    "" without a remote lane or on a HERE run; else `\\nlanes=` and the sorted
    `<lane>@<host>:<fp>` joined by spaces; None when a remote lane's fingerprint is
    unknown (no cache, or one of another host, root or profile) — nothing is reused or
    written then. `certificate.lane_suffix` must return the identical string (plan A1)."""
    try:  # the config first, as `certificate.lane_suffix` reads it (A1 parity)
        cfg = testing_config.load(root)
        if _lane_here():
            return ""
    except testing_config.ConfigError:
        return None
    remote = {n: s for n, s in (cfg["lanes"] if cfg else {}).items() if s.get("host")}
    if not remote:
        return ""
    parts = []
    for name, spec in sorted(remote.items()):
        path = cache_path(root, name)
        try:
            rec = json.loads(path.read_text(encoding="utf-8")) if path else None
        except (OSError, ValueError):
            rec = None
        if not (isinstance(rec, dict) and rec.get("host") == spec["host"]
                and rec.get("remote_root") == spec["remote_root"] and rec.get("profile") == profile(spec)
                and isinstance(rec.get("fp"), str) and rec["fp"]):
            return None
        parts.append(f"{name}@{spec['host']}:{rec['fp']}")
    return "\nlanes=" + " ".join(parts)


def peek(lock: Path) -> bool | None:
    """Read-only: True when nobody holds `lock`, False when held, None when it cannot be
    told. Never creates or unlinks a file (doctor; `holder` cleans up, this does not)."""
    fcntl = _fcntl()
    if fcntl is None:
        return None
    try:
        fd = os.open(lock, os.O_RDONLY)
    except FileNotFoundError:
        return True
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    except OSError:
        return None
    finally:
        os.close(fd)


def _ssh_argv() -> list[str]:
    return shlex.split(os.environ.get(SSH_ENV) or DEFAULT_SSH)


# The processes a remote run's wrapper is waiting for (a check, a preflight, `setup`, the
# command, every git call): `procs` are their pids, never reaped behind their Popen's back.
# One thread ends the process (v2.118 round 1 B1/A3, round 2 R1): the deadline timer or
# the stdin watcher takes the latch `ending`, kills the whole tree, writes the one report
# (the deadline only) and exits 75 — whatever happens on the way. Any other thread that
# finds the latch taken waits for that exit and never reaches a report of its own.
_LIVE: dict = {"lock": threading.Lock(), "proc": None, "procs": set(), "ending": None, "ender": None,
               "here": False, "phase": "start", "phase_t": None, "phases": {}, "leftovers": []}
_REAP_LOCK = threading.Lock()
_SUBREAPER = {"on": False}
_ENVS: dict = {"probe": None}           # on the host: the environment of every probe (`_sh`)


def _phase(name: str) -> None:
    """Enter the wrapper's phase `name`; the time of the one it leaves is added to
    `phases` (G2: what each step costs — `report.json`'s `phases`)."""
    now = time.monotonic()
    prev, since = _LIVE["phase"], _LIVE["phase_t"]
    if since is not None:
        _LIVE["phases"][prev] = _LIVE["phases"].get(prev, 0.0) + now - since
    _LIVE["phase"], _LIVE["phase_t"] = name, now


def _phases() -> dict:
    """The phase times so far, the running phase included, in seconds."""
    out = dict(_LIVE["phases"])
    if _LIVE["phase_t"] is not None:
        out[_LIVE["phase"]] = out.get(_LIVE["phase"], 0.0) + time.monotonic() - _LIVE["phase_t"]
    return {k: round(v, 1) for k, v in out.items()}


def _take_latch(kind: str) -> bool:
    """Take the right to end this process; True when this thread holds it."""
    with _LIVE["lock"]:
        if _LIVE["ending"] is not None:
            return _LIVE["ender"] == threading.get_ident()
        _LIVE["ending"], _LIVE["ender"] = kind, threading.get_ident()
        return True


def _await_end() -> None:
    """Another thread is ending this process: wait for its exit, bounded (round 2 R1)."""
    threading.Event().wait(KILL_TOTAL_S + 10.0)
    os._exit(EX_TEMPFAIL)


def _check_end() -> None:
    if _LIVE["ending"] is not None and _LIVE["ender"] != threading.get_ident():
        _await_end()


def _end(kind: str, write=None) -> None:
    """End the run from this thread: kill the tree, `write(leftovers)` (the deadline's
    report), exit 75. The exit happens even when the kill walk or the write raises."""
    if not _take_latch(kind):
        return
    try:
        left = _reap_tree()
        if left is None:  # no /proc: the registered processes' groups, as v2.117
            with _LIVE["lock"]:
                pids = list(_LIVE["procs"])
            for pid in pids:
                with contextlib.suppress(OSError):
                    os.killpg(pid, signal.SIGKILL)
            left = []
        if write is not None:
            write(left)
    finally:
        os._exit(EX_TEMPFAIL)


def _registered(argv: list[str], *, timeout: float, cwd: Path | None = None, env: dict | None = None,
                data: bytes | None = None) -> tuple[int, bytes, bytes]:
    """`subprocess.run` for the host's wrapper: the child is registered (the kill walk
    never reaps it behind its Popen; a deadline kills it) and, when a deadline or cancel
    ended the run meanwhile, its result is never read. Raises OSError / TimeoutExpired."""
    _check_end()
    kw: dict = {"start_new_session": True} if os.name != "nt" else {}
    with _LIVE["lock"]:
        proc = subprocess.Popen(argv, cwd=cwd, env=env,
                                stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
        _LIVE["procs"].add(proc.pid)
    try:
        try:
            out, err = proc.communicate(data, timeout=timeout)
        except BaseException:
            process_git.kill_process_group(proc, grace_s=1.0)
            with contextlib.suppress(Exception):
                proc.communicate(timeout=5)
            raise
    finally:
        with _LIVE["lock"]:
            _LIVE["procs"].discard(proc.pid)
    _check_end()
    return proc.returncode, out, err


def _set_subreaper() -> bool:
    """`PR_SET_CHILD_SUBREAPER`: orphans of the run reparent to this process, so the kill
    walk finds a `setsid`/`nohup`/double-forked leftover too (#497 point 2)."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes  # noqa: PLC0415
        libc = ctypes.CDLL(None, use_errno=True)
        _SUBREAPER["on"] = libc.prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        _SUBREAPER["on"] = False
    return _SUBREAPER["on"]


def _proc_stat(pid: int) -> dict | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    head, _, rest = raw.rpartition(")")
    fields = rest.split()
    try:
        return {"state": fields[0], "ppid": int(fields[1]), "starttime": fields[19],
                "comm": head.partition("(")[2]}
    except (IndexError, ValueError):
        return None


def _proc_table() -> dict[int, dict] | None:
    """{pid: stat} of every process, None without a Linux `/proc`."""
    if not os.path.isfile("/proc/self/stat"):
        return None
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    out = {}
    for n in names:
        if n.isdigit():
            st = _proc_stat(int(n))
            if st is not None:
                out[int(n)] = st
    return out


def _descendants(table: dict[int, dict], top: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for pid, st in table.items():
        children.setdefault(st["ppid"], []).append(pid)
    out, stack = [], list(children.get(top, []))
    while stack:
        pid = stack.pop()
        out.append(pid)
        stack.extend(children.get(pid, []))
    return out


def _uid_of(pid: int) -> int | None:
    with contextlib.suppress(OSError, ValueError, IndexError):
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Uid:"):
                return int(line.split()[1])
    return None


def _reap_zombies(table: dict[int, dict]) -> None:
    """Reap this process's dead children that no Popen waits for (orphans that came to
    the subreaper) — never `waitpid(-1)`, never a registered pid (round 2 B1)."""
    me = os.getpid()
    with _LIVE["lock"]:
        for pid, st in table.items():
            if st["ppid"] == me and st["state"] == "Z" and pid not in _LIVE["procs"]:
                with contextlib.suppress(OSError):
                    os.waitpid(pid, os.WNOHANG)


def _reap_walk() -> list[dict] | None:
    table = _proc_table()
    if table is None:
        return None
    start = time.monotonic()
    live: list[int] = []
    while True:
        _reap_zombies(table)
        table = _proc_table() or {}
        live = [p for p in _descendants(table, os.getpid()) if table[p]["state"] not in ("Z", "X")]
        if not live:
            return []
        took = time.monotonic() - start
        if took >= KILL_TOTAL_S:
            break
        sig = signal.SIGKILL if took >= KILL_GRACE_S else signal.SIGTERM
        refused = set()
        for pid in live:
            try:
                os.kill(pid, sig)
            except PermissionError:
                refused.add(pid)
            except OSError:
                pass
        if sig == signal.SIGKILL and refused and refused >= set(live):
            break  # nothing left this process may kill
        time.sleep(0.1)
    return [{"pid": p, "starttime": table[p]["starttime"], "uid": _uid_of(p), "comm": table[p]["comm"]}
            for p in live if p in table]


def _reap_tree() -> list[dict] | None:
    """The kill walk (#497 point 2): every descendant of this process, whatever its group
    or session, gets SIGTERM, then SIGKILL after `KILL_GRACE_S`, until none is left or
    `KILL_TOTAL_S` passed. A zombie is dead, never a survivor. Returns the survivors
    (EPERM, or alive at the end), None without `/proc`. One walk at a time."""
    with _REAP_LOCK:
        return _reap_walk()


def _tilde(value: str, home: str) -> str:
    if not home:
        return value
    return ":".join(home + e[1:] if e.startswith("~/") else home if e == "~" else e for e in value.split(":"))


def host_env(login: dict, spec: dict, sent: dict | None = None) -> dict:
    """The host's run environment, built from an allowlist (#497 point 3): from the login
    only `LOGIN_KEEP`; `PATH` the default unless `host_env` sets it; the lane's
    `host_env` (`~/` → the host's HOME); then the caller's `env` values (`sent`)."""
    env = {k: login[k] for k in LOGIN_KEEP if login.get(k)}
    env["PATH"] = DEFAULT_HOST_PATH
    for k, v in (spec.get("host_env") or {}).items():
        env[k] = _tilde(v, login.get("HOME") or "")
    env.update(sent or {})
    return env


def _shell_value(value: str) -> str:
    """`value` as one shell word, its `~/` elements expanded by the host's shell."""
    q = shlex.quote
    return ":".join('"$HOME"' + (q(e[1:]) if e[1:] else "") if e.startswith("~/") else
                    '"$HOME"' if e == "~" else q(e) for e in value.split(":"))


def _login_words() -> str:
    return " ".join(f'${{{n}:+"{n}=${n}"}}' for n in LOGIN_KEEP)


def _exec_env_words() -> str:
    """The `env -i` that starts the host's wrapper (round 1 A2): the login's `LOGIN_KEEP`,
    its `PATH` (to find `python3`), the test clock — nothing else of the login."""
    return f'env -i {_login_words()} "PATH=$PATH" ${{{CLOCK_ENV}:+"{CLOCK_ENV}=${CLOCK_ENV}"}}'


def _here_python() -> str:
    return "python3 -E -s"  # no PYTHON* variables, no user site; not -I (it drops the script dir)


def _probe_prefix(spec: dict) -> str:
    """Doctor's form of `host_env(login, spec)` for one ssh command: the same names."""
    pairs = {"PATH": DEFAULT_HOST_PATH, **(spec.get("host_env") or {})}
    return f"env -i {_login_words()} " + " ".join(f"{k}={_shell_value(v)}" for k, v in pairs.items())


@contextlib.contextmanager
def _environ(env: dict):
    """`os.environ` is `env` for the body (the certificate's checks read it)."""
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


DRAIN_S = 2.0  # after a process ends: how long its pipes may still deliver output


def _pump(fd: int, sink: list[bytes] | None, out_fd: int | None) -> None:
    """Read `fd` to its end: into `sink`, or on to `out_fd` (this process's own stdout or
    stderr — the only holder of the ssh channel, CR2 refute R1)."""
    with contextlib.suppress(OSError):
        while chunk := os.read(fd, 65536):
            if sink is not None:
                sink.append(chunk)
            elif out_fd is not None:
                with contextlib.suppress(OSError):
                    os.write(out_fd, chunk)


def _text(chunks: list[bytes]) -> str:
    return b"".join(chunks).decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def _spawn(argv: list[str], *, cwd: Path | None = None, timeout: float | None = None,
           capture: bool = False, env: dict | None = None) -> tuple[int, str]:
    """Run `argv` in its own session, registered in `_LIVE`; on a timeout its whole group
    is killed (exit 124). Its output goes through pipes this process reads — passed on,
    or with `capture` returned (stdout, then stderr, as text: the form doctor reads over
    ssh, one fingerprint). When it ends, what is left of its group is killed and the
    pipes get `DRAIN_S` more: a leftover background process (a `cmd &`, a detached
    server) never holds the caller's ssh session open (CR2 refute R1)."""
    _check_end()  # the deadline or the watcher is ending this process: start nothing
    kw: dict = {"start_new_session": True} if os.name != "nt" else {}
    with _LIVE["lock"]:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, **kw)
        _LIVE["proc"] = proc
        _LIVE["procs"].add(proc.pid)
    sinks: tuple[list[bytes], list[bytes]] = ([], [])
    pumps = [threading.Thread(target=_pump, daemon=True,
                              args=(stream.fileno(), sinks[i] if capture else None, None if capture else i + 1))
             for i, stream in enumerate((proc.stdout, proc.stderr))]
    for t in pumps:
        t.start()
    timed_out = False
    try:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process_git.kill_process_group(proc, grace_s=1.0)
    except BaseException:
        process_git.kill_process_group(proc, grace_s=1.0)
        raise
    finally:
        _check_end()  # its result belongs to a run that is ending: never read it
        left = _reap_tree() if _LIVE["here"] and _SUBREAPER["on"] else None
        if left is None and os.name != "nt" and hasattr(os, "killpg"):
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)  # the group's leftovers, after the leader
        elif left:
            _LIVE["leftovers"].extend(left)
        end = time.monotonic() + DRAIN_S
        for t in pumps:
            t.join(max(0.0, end - time.monotonic()))
        for stream in (proc.stdout, proc.stderr):
            if not any(t.is_alive() for t in pumps):
                with contextlib.suppress(OSError):
                    stream.close()
        with _LIVE["lock"]:
            _LIVE["proc"] = None
            _LIVE["procs"].discard(proc.pid)
    if timed_out:
        return 124, f"timed out after {timeout:g} s"
    return proc.returncode, (_text(sinks[0]) + _text(sinks[1])).strip()


def _sh(cmd: str, *, cwd: Path | None = None, timeout: float = CHECK_TIMEOUT_S,
        env: dict | None = None) -> tuple[int, str]:
    try:
        return _spawn(["sh", "-c", cmd], cwd=cwd, timeout=timeout, capture=True,
                      env=env if env is not None else _ENVS["probe"])
    except OSError as exc:
        return 127, str(exc)


def _probe(cmd: str, timeout: float = CHECK_TIMEOUT_S) -> str:
    rc, out = _sh(cmd, timeout=timeout)
    return f"{rc}:{out}"


def _dirty(root: Path) -> str | None:
    """Why `root` is no clean image of HEAD (untracked files reported whatever the git
    configuration says), None when clean."""
    try:
        rc, out, err = _registered(["git", "-C", str(root), "--no-optional-locks", "status", "--porcelain", "-z",
                                    "--untracked-files=normal"], timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"git status failed ({exc})"
    if rc != 0:
        return f"git status failed ({err.decode(errors='replace').strip()})"
    entries = [e[3:] for e in out.decode("utf-8", "replace").split("\0") if e]
    if entries:
        return "dirty (" + ", ".join(entries[:3]) + (", …" if len(entries) > 3 else "") + ")"
    return None


def _measure(root: Path, sha: str, tree: str) -> str | None:
    """Why the checkout at `root` is not the pushed commit, clean — None when it is."""
    head = _git(root, "rev-parse", "--verify", "HEAD")
    got = _git(root, "rev-parse", "--verify", "HEAD^{tree}")
    if not head or not got:
        return "git cannot name HEAD"
    if head != sha:
        return f"HEAD is {head[:12]}, not the pushed {sha[:12]}"
    if got != tree:
        return f"the tree is {got[:12]}, not {tree[:12]}"
    problem = _dirty(root)
    return f"the checkout is {problem}" if problem else None


def _hhmm() -> str:
    return os.environ.get(CLOCK_ENV) or time.strftime("%H:%M")


def in_busy_window(spec: dict, now: str | None = None) -> bool:
    bw = spec.get("busy_window")
    if not bw:
        return False
    now = now or _hhmm()
    start, end = bw["from"], bw["to"]
    return start <= now < end if start <= end else (now >= start or now < end)


def _declared(spec: dict, cfg: dict | None) -> list[str]:
    """The worktree paths a remote run may bring back: the lane's `artifacts` and every
    `red_ids` report (`lastfailed`, and plan A's `junit`)."""
    paths = list(spec.get("artifacts") or [])
    for entry in (cfg or {}).get("red_ids") or []:
        for key in ("lastfailed", "junit"):
            if isinstance(entry.get(key), str) and entry[key]:
                paths.append(entry[key])
    return paths


def _covered(rel: str, declared: list[str]) -> bool:
    return any(rel == d or rel.startswith(d.rstrip("/") + "/") for d in declared)


LANE_JSON = ".lane.json"
_OUTCOME: dict = {}  # the last remote run's measured outcome (`--out`'s `.lane.json`)
# G2: the last remote run's phase times, seconds — the `lane: timing` line and `.lane.json`'s
# `timing`; the host's phases arrive in its report (`_HOST_PHASES`: report name → ours)
_TIMING: dict = {}
_HOST_PHASES = {"clone": "clone", "queue": "host_queue", "checks": "checks", "maintain": "maintain",
                "setup": "setup", "command": "command", "re-probe": "reprobe", "collect": "collect"}
TIMING_ORDER = ("queue", "push", "clone", "host_queue", "checks", "maintain", "setup", "command", "reprobe",
                "collect", "ssh", "fetch", "cleanup")


def _is_lane_json(rel: str) -> bool:
    """`<out>/.lane.json` and anything under it: written by the caller only, never brought
    back from the host (round 1 M5.3)."""
    return LANE_JSON in rel.split("/")


def _out_problem(root: Path, spec: dict, rel: str) -> str | None:
    """Why `--out REL` cannot be this run's output directory, or None (#497 point 5)."""
    norm = posixpath.normpath(rel) if rel else ""
    if not rel or os.path.isabs(rel) or norm in (".", "") or ".." in rel.split("/") or norm != rel.rstrip("/"):
        return f"--out {rel!r} must be a plain path relative to the checkout root (no `..`, not `.`)"
    if ".git" in (part.lower() for part in norm.split("/")):
        return f"--out {rel} lies in a .git directory"
    if spec.get("host"):
        arts = [a.rstrip("/") for a in spec.get("artifacts") or []]
        if not any(norm != a and norm.startswith(a + "/") for a in arts):
            return (f"--out {rel} must lie strictly inside a declared `artifacts` path of the lane "
                    f"({', '.join(arts) or 'none declared'}) — only those come back")
    target = root / norm
    link = _link_below(root, target)
    if link is not None:
        return f"--out {rel} is reached through the symlink {link.relative_to(root).as_posix()}"
    if os.path.lexists(target) and not target.is_dir():
        return f"--out {rel} exists and is no directory"
    if _git_rc(root, "check-ignore", "-q", "--no-index", "--", f"{norm}/{LANE_JSON}") != 0:
        return f"--out {rel}/{LANE_JSON} is not git-ignored — writing it would dirty the worktree"
    if _git_rc(root, "check-ignore", "-q", "--no-index", "--", norm + "/") != 0:
        return f"--out {rel} is not git-ignored"
    try:
        rc, listed, _err = _registered(["git", "-C", str(root), "ls-files", "-z", "--", norm],
                                       timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"--out {rel}: git cannot list its tracked files ({exc}) — not cleared"
    if rc != 0:
        return f"--out {rel}: git cannot list its tracked files (exit {rc}) — not cleared"
    if listed:
        return f"--out {rel} holds tracked files — clearing it would delete them"
    return None


def _out_clear(root: Path, rel: str) -> Path:
    target = root / rel
    if target.is_dir():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _out_record(root: Path, rel: str, record: dict) -> None:
    """`REL/.lane.json`, last: this run's outputs are complete; `root` is the checkout the
    command ran in (the host's resolved root for a remote lane)."""
    target = root / rel / LANE_JSON
    if os.path.lexists(target) and (target.is_dir() and not target.is_symlink()):
        shutil.rmtree(target)
    elif os.path.lexists(target):
        target.unlink()
    process_git.atomic_write_json(target, record)


def _out_env(env: dict, out: Path | None, root: Path | None) -> dict:
    """The command's environment: inherited `PROCESS_LANE_OUT`/`_ROOT` never pass on; this
    run's are set only with `--out`."""
    env = {k: v for k, v in env.items() if k not in (OUT_ENV, LANE_ROOT_ENV)}
    if out is not None and root is not None:
        env.update({OUT_ENV: str(out), LANE_ROOT_ENV: str(root)})
    return env


def _remote_abort(lane: str, host: str, reason: str, settings: dict, *, hint: str | None = None) -> int:
    """Nothing was measured: the train reads it aborted (its own lane directory in the
    line), every caller sees 75 — never a green, never red."""
    text = f"{lane}: remote {host} {reason}"
    give_up(lane, text, settings=settings)
    print(f"✗ lane {text} — nothing measured (not a test result)", file=sys.stderr, flush=True)
    if hint:
        print(f"  → {hint}", file=sys.stderr, flush=True)
    return EX_TEMPFAIL


def _default_branch(root: Path) -> tuple[str, str] | None:
    """(name, sha) of the local `origin/<default>` (from `origin/HEAD`, else `main`)."""
    ref = _git(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    name = ref.removeprefix("refs/remotes/origin/") if ref.startswith("refs/remotes/origin/") else "main"
    sha = _git(root, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{name}^{{commit}}")
    return (name, sha) if sha else None


def _run_id(root: Path) -> str:
    common = _common_dir(root) or root
    who = hashlib.sha256(f"{os.uname().nodename if hasattr(os, 'uname') else ''}\n{common}".encode()).hexdigest()
    return f"{who[:12]}-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}-{os.getpid()}"


def _extract(data: bytes, dest: Path) -> str | None:
    """Unpack the fetched archive (gzip) into `dest`: regular files and directories with
    plain relative names only (a link or an escaping name refuses the whole archive).
    A stream cut short mostly fails here; what does not (tarfile may stop cleanly at a
    member boundary) `_verify`'s manifest catches — that check is the guarantee."""
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            members = tar.getmembers()
            for m in members:
                name = m.name.removeprefix("./")
                if not name or name == ".":
                    continue
                parts = Path(name).parts
                if Path(name).is_absolute() or ".." in parts or not (m.isfile() or m.isdir()):
                    return f"the archive holds {m.name!r} (not a plain file)"
            for m in members:
                name = m.name.removeprefix("./")
                if not name or name == "." or m.isdir():
                    continue
                target = dest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(m)
                if src is None:
                    return f"cannot read {m.name!r}"
                target.write_bytes(src.read())
    except (tarfile.TarError, OSError, EOFError, ValueError) as exc:
        return f"the archive cannot be read ({exc})"
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _manifest(rdir: Path) -> dict[str, str]:
    """{archive path: sha256} of every file the run brings back (`art/`, `gitdir/`)."""
    out = {}
    for top in ("art", "gitdir"):
        base = rdir / top
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    out[p.relative_to(rdir).as_posix()] = _sha256(p)
    return out


def _verify(work: Path, run_id: str, nonce: str | None = None) -> tuple[dict | None, str | None]:
    """The fetched run, checked before anything is installed or cleaned up: this run's
    report — its id and the nonce only the wrapper was told (over the ssh stdin, G4) —
    and exactly the files its manifest names, byte for byte. (report, None), or (None,
    why it is not measured). A report nested past the parser's depth is none (G1)."""
    try:
        report = json.loads((work / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        report = None
    if not isinstance(report, dict):
        return None, "lost at run: no report"
    if report.get("id") != run_id:
        return None, "not measured: the report is not this run's"
    if nonce is not None and not (isinstance(report.get("nonce"), str)
                                  and hmac.compare_digest(report["nonce"].encode(), nonce.encode())):
        return None, "not measured: the report does not carry this run's nonce (not the wrapper's)"
    manifest = report.get("manifest", None if report.get("state") == "ran" else {})
    if not (isinstance(manifest, dict) and all(isinstance(k, str) and isinstance(v, str)
                                               for k, v in manifest.items())):
        return None, "lost at fetch: the report has no manifest"
    got = _manifest(work)
    if got != manifest:
        missing = sorted(set(manifest) - set(got))
        extra = sorted(set(got) - set(manifest))
        changed = sorted(k for k in set(got) & set(manifest) if got[k] != manifest[k])
        what = "; ".join(f"{label} {', '.join(names[:3])}" for label, names in
                         (("missing", missing), ("not in the manifest", extra), ("changed", changed)) if names)
        return None, f"lost at fetch: the archive does not match the run's manifest ({what})"
    return report, None


def _git_rc(root: Path, *args: str) -> int:
    try:
        return _registered(["git", "-C", str(root), *args], timeout=CHECK_TIMEOUT_S)[0]
    except (OSError, subprocess.TimeoutExpired):
        return -1


def _link_below(root: Path, dest: Path) -> Path | None:
    """The first symlink among `dest` and its parents below `root` (lstat; `root` itself
    may well be reached through a link), or None."""
    cur = root
    for part in dest.relative_to(root).parts:
        cur = cur / part
        if cur.is_symlink():
            return cur
    return None


def _install(root: Path, spec: dict, cfg: dict | None, got: Path, heal: str | None = None,
             *, publish: Callable[[Callable[[], None]], str | None] | None = None) -> str | None:
    """Validate every artifact before staging and publishing the set."""
    try:
        return _install_all(root, spec, cfg, got, heal, publish=publish)
    except (OSError, ValueError) as exc:
        return f"install failed ({exc})"


def _install_remote_result(root: Path, lane: str, spec: dict, cfg: dict | None, got: Path,
                           heal: str | None, fp: str, outputs: list) -> str | None:
    """Record the fingerprint after validation and before staging any artifacts."""
    def record_and_publish(publish_artifacts: Callable[[], None]) -> str | None:
        try:
            with tempfile.TemporaryDirectory(prefix=f".{cache.name}-", dir=cache.parent) as backup:
                previous = Path(backup) / "previous"
                with contextlib.suppress(FileNotFoundError):
                    shutil.copy2(cache, previous)
                if not _write_cache(root, lane, spec, fp, outputs):
                    raise OSError("Git cannot name the common directory")
                installed = False
                try:
                    publish_artifacts()
                    installed = True
                except (OSError, ValueError) as exc:
                    return f"install failed ({exc})"
                finally:
                    if not installed:
                        if previous.exists():
                            os.replace(previous, cache)
                        else:
                            cache.unlink(missing_ok=True)
        except OSError as exc:
            return f"the fingerprint cache cannot be written ({exc})"
        return None

    try:
        with _locked_cache(root, lane) as cache:
            return _install(root, spec, cfg, got, heal, publish=record_and_publish)
    except OSError as exc:
        return f"the fingerprint cache cannot be written ({exc})"


def _install_all(root: Path, spec: dict, cfg: dict | None, got: Path, heal: str | None = None,
                 *, publish: Callable[[Callable[[], None]], str | None] | None = None) -> str | None:
    declared = _declared(spec, cfg)
    art, gitdir = got / "art", got / "gitdir"
    files = sorted(p for p in art.rglob("*") if p.is_file() or p.is_symlink()) if art.is_dir() else []
    plan: list[tuple[Path, Path]] = []
    for p in files:
        rel = p.relative_to(art).as_posix()
        if _is_lane_json(rel):
            continue  # the caller writes it (round 1 M5.3)
        if p.is_symlink() or not _covered(rel, declared):
            return f"{rel} is no declared artifact"
        if ".git" in (part.lower() for part in Path(rel).parts):
            return f"{rel} would land in a .git directory"
        dest = root / rel
        link = _link_below(root, dest)
        if link is not None:
            return f"{rel} would land behind the symlink {link.relative_to(root).as_posix()}"
        tracked = _git_rc(root, "ls-files", "--error-unmatch", "--", rel)
        ignored = _git_rc(root, "check-ignore", "-q", "--no-index", "--", rel)
        if tracked not in (0, 1) or ignored not in (0, 1):
            return f"git cannot tell whether {rel} is tracked and ignored here"
        if tracked == 0 or ignored == 1:
            return f"{rel} would land on a {'tracked' if tracked == 0 else 'not ignored'} path"
        if dest.is_dir():
            return f"{rel} would land on a directory"
        plan.append((p, dest))
    found = sorted(p for p in gitdir.rglob("*") if p.is_file() or p.is_symlink()) if gitdir.is_dir() else []
    marks, sidecars = [], []
    for p in found:
        rel = p.relative_to(gitdir).as_posix()
        if p.is_symlink():
            return f"git-dir file {rel} is not allowed"
        if rel == "merge-suite/stages" or (rel.startswith("merge-suite/") and rel.endswith(".time")
                                           and rel.count("/") == 1):
            marks.append(p)
        elif heal and rel.startswith(heal + "/") and _HEAL_FILE.match(rel.removeprefix(heal + "/")):
            sidecars.append((p, rel))  # plan A's heal sidecars: only this run's folder, flat
        else:
            return f"git-dir file {rel} is not allowed"
    local, fresh = None, set()
    if found:
        git_dir = _git(root, "rev-parse", "--absolute-git-dir")
        if not git_dir:
            return "git cannot name this checkout's git dir"
        local = Path(git_dir) / "merge-suite"
        if local.is_symlink():
            return f"{local} is a symlink"
        for p, rel in sidecars:
            dest = Path(git_dir) / rel
            link = _link_below(Path(git_dir), dest)
            if link is not None or dest.is_dir():
                return f"git-dir file {rel} would land behind a symlink or on a directory"
            if os.path.lexists(dest):  # integration review A1: never another session's record
                return f"heal sidecar {rel} would overwrite another session's"
            plan.append((p, dest))
            fresh.add(dest)
    if publish is not None:
        return publish(lambda: _publish_install(plan, marks, local, fresh))
    _publish_install(plan, marks, local, fresh)
    return None


def _publish_install(plan: list[tuple[Path, Path]], marks: list[Path], local: Path | None,
                     fresh: set[Path]) -> None:
    """Stage next to each destination and roll back replacements on a publishing error."""
    if not plan and not marks:
        return
    lock = None
    tag = f".lane-{os.getpid()}-{threading.get_ident()}"
    staged: list[tuple[Path, Path]] = []
    try:
        if local is not None:
            local.mkdir(parents=True, exist_ok=True)
            lock = open(local / ".lane-lock", "a+")  # noqa: SIM115 — held over the whole install
            fcntl = _fcntl()
            if fcntl is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        for src, dest in plan:
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.parent / f".{dest.name}{tag}.tmp"
            staged.append((tmp, dest))
            shutil.copyfile(src, tmp)  # a fresh mtime by this host's clock (plan A's freshness check)
        for p in marks:
            dest = local / p.name
            tmp = local / f".{p.name}{tag}.tmp"
            staged.append((tmp, dest))
            if p.name == "stages":
                old = dest.read_text(encoding="utf-8").split() if dest.exists() else []
                new = [s for s in p.read_text(encoding="utf-8").split() if s not in old]
                tmp.write_text("".join(f"{s}\n" for s in [*old, *new]), encoding="utf-8")
            else:
                shutil.copyfile(p, tmp)
        done: list[tuple[Path, Path | None]] = []
        try:
            for tmp, dest in staged:
                backup = None
                if dest in fresh:  # a heal sidecar: placed only where none is (a local claim races)
                    os.link(tmp, dest)
                    done.append((dest, None))
                    continue
                if dest.exists():
                    backup = dest.parent / f".{dest.name}{tag}.bak"
                    os.replace(dest, backup)
                try:
                    os.replace(tmp, dest)
                except OSError:
                    if backup is not None:
                        os.replace(backup, dest)
                    raise
                done.append((dest, backup))
        except OSError:
            for dest, backup in reversed(done):
                with contextlib.suppress(OSError):
                    if backup is not None:
                        os.replace(backup, dest)
                    else:
                        dest.unlink()
            raise
        for _dest, backup in done:
            if backup is not None:
                with contextlib.suppress(OSError):
                    backup.unlink()
    finally:
        for tmp, _dest in staged:
            with contextlib.suppress(OSError):
                tmp.unlink()
        if lock is not None:
            lock.close()


_BOUND = r"""\s'"<>;|&,(){}`"""  # what ends a path token inside a word (round 1 A4)
# a token starts at a `/` not glued to a word (`$HOME/x`, `s/a/b/`, `${OUT}/x` are host
# expansions or no paths), or right after a glued short option (`-I/x`, also inside a
# `sh -c` text); `//x` is a path too, `scheme://` is not; `:` and `=` end it, so a list
# (`/usr/bin:/x`, `/a=/b`) is scanned item by item (code review round 1)
_ABS_TOKEN = re.compile(r"(?:(?<=^-[A-Za-z])|(?<=[\s'\"=]-[A-Za-z])|(?<![A-Za-z0-9_.~/})]))"
                        r"(?<!:)/(?!(?<=:/)/)[^" + _BOUND + ":=]*|(?<=:)/(?!/)[^" + _BOUND + ":=]*")
_REL_TOKEN = re.compile("(?<![^" + _BOUND + "=:@])[^" + _BOUND + "=:@/$~][^" + _BOUND + "=:@]*")
SYSTEM_PREFIXES = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/proc", "/sys")
SYSTEM_FILES = ("/", "/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr")
# a glued option of one or more letters (`-isystem/x`, `-kC/x`, `;-C/x`): `re` has no
# variable-width lookbehind, so the path is its group (code review round 2)
_GLUED_OPT = re.compile(r"(?:^|[\s'\"=;(&|])-[A-Za-z]+(/[^" + _BOUND + ":=]*)")


def _under(path: str, prefix: str) -> bool:
    """`path` is `prefix` or below it, on a segment boundary (`/usrlocal` is not `/usr`)."""
    prefix = prefix.rstrip("/") or "/"
    return path == prefix or path.startswith(prefix + "/") or prefix == "/"


def _foreign_paths(root: Path, cmd: list[str], spec: dict, env_values: dict[str, str],
                   cwd: Path | None = None) -> str | None:
    """The refusal (exit 2) for a path the host cannot honour, or None (#497 point 4): an
    absolute path into this checkout (the host has another one), an absolute path outside
    the system prefixes and the lane's `host_paths` (the host has its own; nothing written
    there comes back), or a relative `../` path that leaves the checkout. Scans every
    argv word, the paths inside it (`json:/x`, `${A:-/x}`, `-I/x`, a quoted `"/x"` in a
    `sh -c` text) and the values of the caller's `env` names."""
    roots = [str(root), os.path.realpath(root)]
    cwd = Path.cwd() if cwd is None else cwd
    allowed = [*SYSTEM_PREFIXES, *(spec.get("host_paths") or [])]
    words = [(a, a) for a in cmd] + [(f"env {n}={v}", v) for n, v in env_values.items()]
    local = ("lane: {label} names {raw}, a local absolute path — the host has another checkout; "
             "pass it relative to the working directory")
    for label, word in words:
        for raw in (word, word.split("=", 1)[1] if "=" in word else ""):
            # the floor (v2.117): a whole word or `=` value that resolves into the checkout
            if os.path.isabs(raw) and any(_under(os.path.realpath(raw), r) for r in roots if r != "/"):
                return local.format(label=label, raw=raw)
        tokens = [m.group(0) for m in _ABS_TOKEN.finditer(word)]
        tokens += [m.group(1) for m in _GLUED_OPT.finditer(word)]
        for raw in tokens:
            path = posixpath.normpath(raw)
            if path.startswith("//"):
                path = "/" + path.lstrip("/")
            if any(_under(c, r) for r in roots for c in (path, os.path.realpath(path)) if r != "/"):
                return local.format(label=label, raw=raw)
            if path in SYSTEM_FILES or path.startswith("/dev/fd/") or any(_under(path, a) for a in allowed):
                continue
            return (f"lane: `{label}` names {raw}, a local path outside the checkout: the host has its own, and "
                    f"nothing written there comes back. Write it under ${OUT_ENV} (`--out`), pass it relative, "
                    f"or list a host-provisioned prefix in `lanes.<lane>.host_paths`")
        for m in _REL_TOKEN.finditer(word):
            raw = m.group(0)
            if ".." not in raw.split("/"):
                continue
            path = posixpath.normpath(posixpath.join(cwd.as_posix(), raw))
            if not any(_under(path, r) for r in roots):
                return (f"lane: `{label}` names {raw}, a relative path that leaves the checkout: the host's "
                        f"checkout has nothing there. Keep it inside the checkout")
    return None


def _config_state(root: Path, *, ref: str | None = None) -> tuple[bytes | None, str | None]:
    """(the local `testing.local.json` bytes or None, why the host would not read exactly
    them — or None). CR1 refute 1: an untracked, excluded or skip-worktree copy is not
    what the host's checkout holds; every reader there but `lane.py` would select from
    another policy. A read error is a problem too (fails closed)."""
    path = root / testing_config.CONFIG
    blob = f"{ref or 'HEAD'}:{testing_config.CONFIG}"
    if ref is None:
        head = _git(root, "rev-parse", "--verify", "-q", blob)
    else:
        head = process_git.git_out(root, "rev-parse", "--verify", "-q", blob, timeout=5)
    try:
        data = path.read_bytes() if path.exists() else None
    except OSError as exc:
        return None, f"cannot read {testing_config.CONFIG} ({exc})"
    if data is None:
        if ref is not None:
            return None, f"{testing_config.CONFIG} is missing here"
        return None, (f"{testing_config.CONFIG} is missing here but in HEAD" if head else None)
    if not head:
        return data, f"{testing_config.CONFIG} is not committed — the host's checkout would have none"
    try:
        filters = f"--path={testing_config.CONFIG}" if ref is None else "--no-filters"
        here = subprocess.run(["git", "-C", str(root), "hash-object", filters, "--stdin"],
                              input=data, capture_output=True, timeout=CHECK_TIMEOUT_S,
                              env=None if ref is None else process_git.git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return data, f"git hash-object failed ({exc})"
    if here.returncode != 0 or here.stdout.decode().strip() != head:
        return data, f"{testing_config.CONFIG} differs from HEAD — the host would test another policy"
    return data, None


def _policy_config(root: Path, lane: str, host: str, settings: dict, *,
                   ref: str | None = None) -> tuple[dict, dict | None] | int:
    """The test configuration the host's checkout will read, raw and parsed — or 75
    (`_config_state`'s problem, or a parse error: fails closed)."""
    data, problem = _config_state(root, ref=ref)
    if problem:
        return _remote_abort(lane, host, f"refused: {problem}; commit it, or run here with {HERE_ENV}=1",
                             settings)
    try:
        raw = json.loads(data) if data is not None else {}
        return raw, testing_config.parse(raw)
    except (ValueError, testing_config.ConfigError) as exc:
        return _remote_abort(lane, host, f"refused: {testing_config.CONFIG}: {exc}", settings)


# Plan A's narrowed re-test (#490): its pytest plugin writes sidecars into
# `<git-dir>/merge-suite/heal-<attempt>/{first,rerun}/` and reads the ids to re-run from
# `heal-<attempt>/ids.json`. On a remote lane they map to the run clone's git dir.
HEAL_PASS = ("PROCESS_HEAL_ATTEMPT", "PROCESS_HEAL_NARROW", "PROCESS_HEAL_STAGE", "PYTEST_PLUGINS")
HEAL_IDS_BYTES = 4 << 20
_HEAL_DIR = re.compile(r"merge-suite/heal-[A-Za-z0-9_-]+/(first|rerun)\Z")
_HEAL_IDS = re.compile(r"merge-suite/heal-[A-Za-z0-9_-]+/ids\.json\Z")
_HEAL_FILE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*\Z")
_HEAL_PLACE = re.compile(r"(\d{4,})\.(?:claim|json)\Z")
HEAL_PLACE_MAX = 10000


def _heal_policy(root: Path) -> dict | str | None:
    """What a heal attempt sends along (None when there is none): the sidecar folder and
    the ids file relative to the git dir, the ids' text, and the variables that reach
    the command unchanged. A heal path elsewhere is refused (the reason, a str)."""
    passed = {n: os.environ[n] for n in HEAL_PASS if os.environ.get(n) is not None}
    folder, ids = os.environ.get("PROCESS_HEAL_DIR"), os.environ.get("PROCESS_HEAL_IDS")
    if not folder and not ids and not passed:
        return None
    git_dir = _git(root, "rev-parse", "--absolute-git-dir")
    if not git_dir:
        return "git cannot name this checkout's git dir"
    base = os.path.realpath(git_dir)

    def rel_of(value: str, pattern) -> str | None:
        rel = os.path.relpath(os.path.realpath(value), base).replace(os.sep, "/")
        return rel if pattern.match(rel) else None

    out = {"env": passed, "dir": None, "ids": None, "ids_text": None,
           "plugin_local": str(Path(__file__).resolve().parent / "heal_plugin")}
    if folder:
        out["dir"] = rel_of(folder, _HEAL_DIR)
        if out["dir"] is None:
            return f"PROCESS_HEAL_DIR {folder} is no heal folder of this checkout's git dir"
        # integration review A1: every lane run starts claiming behind the places this
        # attempt already holds here (earlier stages, local or remote), never at 0
        try:
            taken = [int(m.group(1)) for n in os.listdir(folder) if (m := _HEAL_PLACE.match(n))]
        except FileNotFoundError:
            taken = []
        except OSError as exc:
            return f"cannot read PROCESS_HEAL_DIR {folder} ({exc})"
        out["place_base"] = max(taken) + 1 if taken else 0
    if ids:
        out["ids"] = rel_of(ids, _HEAL_IDS)
        if out["ids"] is None:
            return f"PROCESS_HEAL_IDS {ids} is no heal ids file of this checkout's git dir"
        try:
            with open(ids, "rb") as fh:
                data = fh.read(HEAL_IDS_BYTES + 1)
            if len(data) > HEAL_IDS_BYTES:
                return f"PROCESS_HEAL_IDS {ids} is larger than {HEAL_IDS_BYTES} bytes"
            out["ids_text"] = data.decode("utf-8")
        except (OSError, ValueError) as exc:
            return f"cannot read PROCESS_HEAL_IDS {ids} ({exc})"
    return out


def _heal_env(root: Path, heal: dict | None, pythonpath: str | None = None) -> dict:
    """On the host: the command's heal variables, mapped to the run clone (its git dir,
    its `heal_plugin` first on PYTHONPATH); the ids file written where the plugin reads it."""
    if not heal:
        return {}
    env = dict(heal.get("env") or {})
    git_dir = Path(_git(root, "rev-parse", "--absolute-git-dir") or root / ".git")
    if heal.get("dir"):
        folder = git_dir / heal["dir"]
        folder.mkdir(parents=True, exist_ok=True)
        base = heal.get("place_base") or 0
        if not isinstance(base, int) or not 0 <= base <= HEAL_PLACE_MAX:
            raise OSError(f"heal place base {base!r} is out of range")
        for n in range(base):  # the caller's places: this run's sessions claim the ones after
            (folder / f"{n:04d}.claim").touch()
        env["PROCESS_HEAL_DIR"] = str(folder)
    if heal.get("ids"):
        target = git_dir / heal["ids"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(heal.get("ids_text") or "", encoding="utf-8")
        env["PROCESS_HEAL_IDS"] = str(target)
    if heal.get("dir") or heal.get("ids"):
        plugin = Path(__file__).resolve().parent / "heal_plugin"  # this run clone's copy
        # the run's own PYTHONPATH (`host_env`), never the wrapper's (code review round 1, Neon 6)
        rest = [p for p in (pythonpath or "").split(os.pathsep)
                if p and p != heal.get("plugin_local")]
        env["PYTHONPATH"] = os.pathsep.join([str(plugin), *rest])
        env["PROCESS_HEAL_BASE"] = str(root)  # each run has its own clone: keys relative to it
    return env


def _run_deadline(run_timeout: float | None, now: float | None = None) -> tuple[float | None, str]:
    """(the run deadline as epoch seconds or None, what a spent one is called): the
    earlier of `start + run_timeout` and `PROCESS_SUITE_DEADLINE − RESERVE_S` (#497 point 1)."""
    now = time.time() if now is None else now
    bounds = []
    if run_timeout is not None:
        bounds.append((now + run_timeout, "deadline: spent before the push"))
    suite = testing_config.suite_deadline(os.environ)
    if suite is not None:
        bounds.append((suite - RESERVE_S, f"deadline: the caller's budget ({max(0.0, suite - now):.0f} s left) is "
                                          f"below the lane's reserve of {RESERVE_S:g} s"))
    if not bounds:
        return None, ""
    return min(bounds)


def _left(run_deadline: float | None) -> float | None:
    return None if run_deadline is None else run_deadline - time.time()


def _suite_left(margin: float) -> float | None:
    suite = testing_config.suite_deadline(os.environ)
    return None if suite is None else suite - time.time() - margin


def _remote_rejected(stderr: str) -> bool:
    """The push reached the host and its receive-pack refused (not a cut link or a
    timeout: those prove nothing about the host repo)."""
    return "[remote rejected]" in stderr or "remote unpack failed" in stderr


def _push_drop(host: str, rroot: str, run_id: str, left: float | None) -> None:
    """One bounded ssh call with the kept-ref drop; every failure is swallowed."""
    timeout = CLEANUP_TIMEOUT_S if left is None else min(CLEANUP_TIMEOUT_S, left)
    if timeout <= 0:
        return
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run([*_ssh_argv(), host, _keep_drop_sh(rroot, run_id)], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=timeout)


def _run_remote(args, settings: dict, cmd: list[str], spec: dict, deadline: float, wait: float,
                run_deadline: float | None = None) -> int:
    """The caller's side of a remote run, inside its local hold: push, one streaming ssh
    session, a verified fetch, then the host's cleanup. Returns the command's exit when
    measured, else 75 (`_remote_abort`), or 128+N when a signal N cancelled it. The run
    deadline (epoch, or None) caps every step, `--wait 0` included (round 1 M4.3)."""
    lane, host, rroot = args.lane, spec["host"], spec["remote_root"]
    root = _root()
    if root is None:
        print("lane: a remote lane runs from inside a git checkout", file=sys.stderr)
        return 2
    bad = _foreign_paths(root, cmd, spec, {n: os.environ[n] for n in spec.get("env") or [] if n in os.environ})
    if bad is not None:
        print(bad, file=sys.stderr)
        return 2
    try:
        rel = Path.cwd().resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        print("lane: run a remote lane from inside the checkout", file=sys.stderr)
        return 2
    dirty = _dirty(root)
    if dirty:
        return _remote_abort(lane, host, f"refused: worktree {dirty} — the host tests committed "
                             f"state only; commit, or run here with {HERE_ENV}=1", settings)
    if args.expect_head is None:
        sha = _git(root, "rev-parse", "--verify", "HEAD")
        tree = _git(root, "rev-parse", "--verify", "HEAD^{tree}")
    else:
        sha = process_git.git_out(root, "rev-parse", "--verify", "HEAD", timeout=5)
        if sha != args.expect_head:
            return _remote_abort(lane, host, f"refused: expected HEAD {args.expect_head}, got {sha or 'unknown'}",
                                 settings)
        tree = process_git.git_out(root, "rev-parse", "--verify", f"{sha}^{{tree}}", timeout=5)
        if not tree or not _OID.fullmatch(tree):
            return _remote_abort(lane, host, "refused: git cannot name the expected HEAD's tree", settings)
    if not sha or not tree:
        return _remote_abort(lane, host, "refused: git cannot name HEAD", settings)
    got_cfg = _policy_config(root, lane, host, settings, ref=args.expect_head)
    if isinstance(got_cfg, int):
        return got_cfg
    raw_cfg, cfg = got_cfg
    if ((cfg or {}).get("lanes") or {}).get(lane) != spec:
        # the spec was read before the local wait; the checkout's configuration moved on
        return _remote_abort(lane, host, f"refused: lane {lane} changed while queued — run it again", settings)
    base = _default_branch(root)
    if base is None:
        print("lane: no local origin/<default> — the host's run has none either", file=sys.stderr)
    left = _left(run_deadline)
    if left is not None and left <= 0:
        return _remote_abort(lane, host, "deadline: spent before the push", settings)
    probes = {p: _probe(p, timeout=CHECK_TIMEOUT_S if left is None else max(1.0, min(CHECK_TIMEOUT_S, left)))
              for p in spec.get("match_local") or []}
    for p, out in probes.items():
        if not out.startswith("0:"):
            return _remote_abort(lane, host, f"refused: match_local `{p}` fails here ({out[:200]!r}) — "
                                 "a probe that fails proves no match", settings)
    heal = None if args.no_install else _heal_policy(root)
    if isinstance(heal, str):
        return _remote_abort(lane, host, f"refused: {heal}", settings)
    run_id = _run_id(root)
    policy = {"v": 1, "id": run_id, "lane": lane, "sha": sha, "tree": tree, "config": raw_cfg,
              "match_local": probes,
              "env": {n: os.environ[n] for n in spec.get("env") or [] if n in os.environ}, "heal": heal,
              "owed": _owed_to_send(root, lane, spec)}
    url = f"{host}:{rroot}/repo.git"
    refs = [f"{sha}:refs/lane/{run_id}/head"] + ([f"{base[1]}:refs/lane/{run_id}/base"] if base else [])
    # the C locale: the rejection markers `_remote_rejected` reads are git's English text
    push_env = {**{k: v for k, v in os.environ.items() if k != "LANGUAGE"},
                "GIT_SSH_COMMAND": os.environ.get(SSH_ENV) or DEFAULT_SSH, "LC_ALL": "C"}
    push_timeout = PUSH_TIMEOUT_S
    if wait > 0:  # one deadline (R2 #8); an explicit --wait 0 is try-once and keeps the fixed cap
        rem = deadline - time.monotonic()
        if rem <= 0:
            return _remote_abort(lane, host, "busy: the wait budget was spent queueing here", settings)
        push_timeout = min(PUSH_TIMEOUT_S, rem)
    left = _left(run_deadline)
    if left is not None:
        if left <= 0:
            return _remote_abort(lane, host, "deadline: spent before the push", settings)
        push_timeout = min(push_timeout, left)
    started = time.monotonic()
    try:
        pushed = subprocess.run(["git", "-C", str(root), "push", "-q", "--no-verify", url, *refs],
                                env=push_env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                errors="replace", timeout=push_timeout)
        push_problem = None if pushed.returncode == 0 else (pushed.stderr.strip().splitlines() or ["?"])[-1]
        pushed_err = pushed.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        push_problem, pushed_err = str(exc), ""
    _TIMING["push"] = round(time.monotonic() - started, 1)
    if push_problem:
        left = _left(run_deadline)
        if left is not None and left <= 0:
            return _remote_abort(lane, host, "deadline: push", settings)
        if _remote_rejected(pushed_err):
            # the host answered and refused (a lost commit behind a kept ref: `missing
            # necessary objects`): drop the kept refs there, so the next push is full (r2
            # refute 2); the verdict stays `lost at push`, whatever the drop costs
            _push_drop(host, rroot, run_id, left)
        return _remote_abort(lane, host, f"lost at push: {push_problem}", settings,
                             hint=f"check the host with `lane.py doctor --lane {lane}`, then run again; "
                                  "the next push is full when the kept refs were dropped")
    remaining = max(0.0, deadline - time.monotonic())
    if wait > 0 and remaining <= 0:
        # the pushed refs go with the host's prune (they carry the run's time)
        return _remote_abort(lane, host, "busy: the wait budget ran out during the push", settings)
    left = _left(run_deadline)
    if left is not None:
        if left <= 0:
            return _remote_abort(lane, host, "deadline: push", settings)
        remaining = min(remaining, left)
    q = shlex.quote
    rdir, clone = f"{rroot}/runs/{run_id}.lane", f"{rroot}/runs/{run_id}"
    blob = base64.b64encode(json.dumps(policy).encode("utf-8")).decode("ascii")
    drop = _keep_drop_sh(rroot, run_id)
    label = args.label or " ".join(cmd)[:80]
    # the host's clock starts at the script's first line: clone, checkout and the wrapper's
    # start count against the run deadline, not against the link grace (round 1 B2.2)
    clock = "t0=$(date +%s)"
    timing = " --t0=$t0"
    link_deadline = run_deadline
    if args.timeout is not None:
        host_budget = args.timeout if left is None else min(args.timeout, left)
        # Python is already required on the host. Use its clock for fractional budgets.
        clock = f"t0=$({_here_python()} -c 'import time; print(time.time())') || exit 1"
        timing += f" --timeout={host_budget!r}"
        link_deadline = time.time() + host_budget
    elif left is not None:
        timing += f" --deadline-epoch=$((t0 + {int(left)}))"
    script = "; ".join([
        clock, "set -e", f"cd {q(rroot)}", f"mkdir -p {q(rdir)}/art {q(rdir)}/gitdir",
        f"printf %s {q(blob)} | base64 -d > {q(rdir)}/policy.json",
        # stdin is the caller's: its first line is the nonce, for the wrapper only (G4)
        # a clone, base or checkout failure may be a lost host object behind a kept ref:
        # drop the kept refs and this run's own (v2.120 Decision 3), then fail as before
        f"git clone -q --shared --no-checkout repo.git {q(clone)} 2>/dev/null </dev/null || {{ {drop}; exit 1; }}",
        f"cd {q(clone)}",
        *([f"git update-ref {q('refs/remotes/origin/' + base[0])} {base[1]} </dev/null || {{ {drop}; exit 1; }}"]
          if base else []),
        f"git -c advice.detachedHead=false checkout -q --detach {sha} </dev/null || {{ {drop}; exit 1; }}",
        f"cd {q(rel)}",
        f"exec {_exec_env_words()} "
        f"{HERE_ENV}=1 {DIR_ENV}={q(rroot + '/lanes')} {POLICY_ENV}={q(rdir + '/policy.json')} "
        f"{_here_python()} {q(clone + '/scripts/process/lane.py')} run --remote-dir={q(rdir)} --lane={q(lane)} "
        f"--wait={remaining:.3f} --label={q(label)}" + (" --no-nice" if args.no_nice else "") + timing
        + (f" --out={q(args.out)}" if args.out else "")
        + f" -- {' '.join(q(a) for a in cmd)}",
    ])
    try:
        proc = subprocess.Popen([*_ssh_argv(), host, script], stdin=subprocess.PIPE, start_new_session=True)
    except OSError as exc:  # e.g. E2BIG: the policy rides in one argument (128 KiB on Linux)
        return _remote_abort(lane, host, f"lost at run: ssh cannot start ({exc})", settings)
    # G4: a nonce per run, only on the ssh stdin (never argv or env): the wrapper puts it
    # into its report; the command never sees it, so a report it plants does not count
    nonce = secrets.token_hex(16)
    with contextlib.suppress(OSError):
        proc.stdin.write(f"{nonce}\n".encode("ascii"))
        proc.stdin.flush()
    started = time.monotonic()
    stopped: list[int] = []

    def _stop(signum, _frame):
        stopped.append(signum)
        with contextlib.suppress(OSError):
            proc.stdin.close()  # the host sees EOF: its wrapper kills the run and frees its lock
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGTERM)

    sigs = [s for s in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None)) if s is not None]
    previous = {s: signal.signal(s, _stop) for s in sigs}
    fired: list[bool] = []
    dog = None
    if link_deadline is not None:
        def _dog():  # a host that never answers past the run deadline (a hung link)
            fired.append(True)
            with contextlib.suppress(OSError):
                proc.stdin.close()
            for sig in (signal.SIGTERM, signal.SIGKILL):
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, sig)
                if sig == signal.SIGTERM:
                    time.sleep(KILL_GRACE_S)
        dog = threading.Timer(min(threading.TIMEOUT_MAX,
                                  max(0.0, link_deadline + LINK_GRACE_S - time.time())), _dog)
        dog.daemon = True
        dog.start()
    try:
        proc.wait()
    finally:
        if dog is not None:
            dog.cancel()
        with contextlib.suppress(OSError):
            proc.stdin.close()
        for s, handler in previous.items():
            signal.signal(s, handler)
    _TIMING["ssh"] = round(time.monotonic() - started, 1)
    ssh_rc = proc.returncode
    if stopped:
        # cancelled: no fetch — the host's wrapper is still stopping; the run is owed, so
        # the next run removes its clone once the wrapper let go of it (G3)
        try:
            _ledger_update(root, lane, spec, lambda rec: rec["owed"].append(run_id))
        except Exception as exc:  # noqa: BLE001 — clean-up news never replaces the exit
            print(f"⚠ lane {lane}: the clean-up ledger could not be updated ({exc!r})", file=sys.stderr, flush=True)
        return 128 + stopped[0]
    if fired:
        return _remote_abort(lane, host, f"deadline: link — no answer {LINK_GRACE_S:g} s past the run deadline",
                             settings)
    fetch = (f"cd {q(rdir)} || exit 3; test -f report.json || exit 3; "
             "exec tar -czf - report.json art gitdir")
    fetch_timeout, capped = FETCH_TIMEOUT_S, False
    suite_left = _suite_left(FETCH_MARGIN_S)
    if suite_left is not None and suite_left < fetch_timeout:
        fetch_timeout, capped = suite_left, True
    if fetch_timeout <= 0:
        return _remote_abort(lane, host, "lost at fetch: deadline", settings)
    started = time.monotonic()
    try:
        fetched = subprocess.run([*_ssh_argv(), host, fetch], stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=fetch_timeout)
        fetch_rc, data = fetched.returncode, fetched.stdout
    except subprocess.TimeoutExpired as exc:
        if capped:
            return _remote_abort(lane, host, "lost at fetch: deadline", settings)
        fetch_rc, data = -1, str(exc).encode()
    except OSError as exc:
        fetch_rc, data = -1, str(exc).encode()
    _TIMING["fetch"] = round(time.monotonic() - started, 1)
    if fetch_rc == 3:
        return _remote_abort(lane, host, "lost at run: no report", settings)
    if fetch_rc != 0:
        why = data.decode("utf-8", "replace")[-200:] if fetch_rc == -1 else f"exit {fetch_rc}"
        return _remote_abort(lane, host, f"lost at fetch ({why}) — the host keeps the run", settings)
    try:
        common = _common_dir(root) or root
        work = Path(tempfile.mkdtemp(prefix=f"fetch-{run_id}-", dir=_ensure(common / "process-lanes")))
    except OSError as exc:
        return _remote_abort(lane, host, f"not measured: {exc}", settings)
    verified = False
    try:
        problem = _extract(data, work)
        if problem:
            return _remote_abort(lane, host, f"lost at fetch: {problem}", settings)
        report, problem = _verify(work, run_id, nonce)
        if problem:
            return _remote_abort(lane, host, problem, settings)
        # G4: the wrapper's own end — the command's exit for `ran`, else 75; a session that
        # ended otherwise (the wrapper killed, the link cut) did not end with this report
        state = report.get("state")
        want = report["exit"] % 256 if state == "ran" and type(report.get("exit")) is int else EX_TEMPFAIL
        if ssh_rc != want:
            return _remote_abort(lane, host, f"not measured: the session ended with exit {ssh_rc}, "
                                 f"not the report's {want}", settings)
        phases = report.get("phases")
        if isinstance(phases, dict):
            for key, name in _HOST_PHASES.items():
                if isinstance(phases.get(key), (int, float)) and not isinstance(phases[key], bool):
                    _TIMING[name] = max(0.0, round(float(phases[key]), 1))
        verified = True  # the host's copy goes once this is settled (kept when the install fails)
        state = report.get("state")
        try:
            _note_host_findings(root, lane, spec, report)
        except Exception as exc:  # noqa: BLE001 — clean-up news never replaces the verdict (owner)
            print(f"⚠ lane {lane}: the clean-up ledger could not be updated ({exc!r})", file=sys.stderr, flush=True)
        if state == "deadline":
            return _remote_abort(lane, host, f"deadline: {report.get('phase') or '?'} after "
                                 f"{report.get('after', '?')} s", settings)
        if state == "busy":
            return _remote_abort(lane, host, report.get("holder") or "busy", settings,
                                 hint="the host's own queue is held; `lane.py status` here shows only this gate "
                                      f"host — run again later, or {HERE_ENV}=1 to run here on this CPU")
        if state == "env":
            return _remote_abort(lane, host, f"env: {report.get('reason')}", settings)
        fp = report.get("fp")
        if isinstance(fp, str) and fp:
            print(f"lane: remote {host} lane={lane} fp={fp} id={run_id} "
                  f"busy_window={1 if report.get('busy_window') else 0}", file=sys.stderr, flush=True)
        if state != "ran" or type(report.get("exit")) is not int or not (isinstance(fp, str) and fp):
            return _remote_abort(lane, host, f"not measured: {report.get('reason') or state}", settings)
        if not args.no_install:
            problem = _install_remote_result(root, lane, spec, cfg, work, (heal or {}).get("dir"),
                                             fp, report.get("tools") or [])
            if problem:
                verified = False  # nothing installed: the host keeps the run's files for a day
                return _remote_abort(lane, host, f"not measured: {problem}", settings)
        _OUTCOME.update(root=report.get("root"), id=run_id, fp=fp, exit=report["exit"])
        return report["exit"]
    except OSError as exc:
        verified = False
        return _remote_abort(lane, host, f"not measured: {exc}", settings)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if verified:
            started = time.monotonic()
            try:
                _settle_cleanup(root, lane, spec, run_id)
            except Exception as exc:  # noqa: BLE001 — a failed clean-up never voids the verdict (owner)
                print(f"⚠ lane {lane}: remote {host} clean-up failed ({exc!r}) — not the verdict",
                      file=sys.stderr, flush=True)
            _TIMING["cleanup"] = round(time.monotonic() - started, 1)


def _repo_report_ok(repo: object) -> bool:
    return (isinstance(repo, dict) and "plan" in repo and repo["plan"] in ("nothing", "roll", "size", None)
            and all(_peek_size(repo.get(key)) for key in ("eligible", "total", "bytes"))
            and repo["eligible"] <= repo["total"])


def _note_host_findings(root: Path, lane: str, spec: dict, report: dict) -> None:
    """The report's clean-up news: warnings here, the ledger for the tower. Never the
    verdict (owner): leftovers and owed clean-ups change no exit code."""
    host = spec["host"]
    if report.get("kill") == "group":
        print(f"⚠ lane {lane}: remote {host} has no subreaper or /proc — only the process group was killed",
              file=sys.stderr, flush=True)
    stray = [p for p in report.get("stray") or [] if isinstance(p, str)]
    if stray:
        count = report.get("stray_count") if isinstance(report.get("stray_count"), int) else len(stray)
        print(f"⚠ lane {lane}: the command wrote {count} ignored file(s) that stay on the host: "
              f"{', '.join(stray[:5])}{' …' if count > 5 else ''} — declare them in `artifacts`/`--out`, "
              f"or list a cache in `lanes.{lane}.scratch`", file=sys.stderr, flush=True)
    fresh = [e for e in report.get("leftovers") or [] if isinstance(e, dict)]
    alive = [e for e in report.get("leftovers_alive") or [] if isinstance(e, dict)]
    if fresh:
        print(f"⚠ lane {lane}: remote {host} {len(fresh)} leftover process(es) of run {report.get('id')} survived "
              f"the kill walk ({', '.join(str(e.get('pid')) for e in fresh[:5])}) — a clean-up failure, "
              f"not the verdict", file=sys.stderr, flush=True)
    if alive:
        print(f"⚠ lane {lane}: remote {host} leftover of run {', '.join(str(e.get('id')) for e in alive)} still alive "
              f"after this run's kill — see `lane.py doctor --lane {lane}`", file=sys.stderr, flush=True)
    swept = "leftovers_alive" in report  # only a report whose run swept the host's leftovers
    cleaned = [i for i in report.get("cleaned") or [] if isinstance(i, str)]
    repo = report.get("repo")
    if repo is not None and not _repo_report_ok(repo):
        print(f"⚠ lane {lane}: remote {host} sent an invalid host repo inventory", file=sys.stderr, flush=True)
        repo = None
    if not (swept or fresh or cleaned or repo is not None):
        return

    def change(rec: dict) -> None:
        if repo is not None:
            rec["repo"] = {key: repo[key] for key in ("plan", "eligible", "total", "bytes")}
            rec["repo"]["time"] = time.time()
        rec["owed"] = [i for i in rec["owed"] if i not in cleaned]
        if swept:
            rec["leftovers_alive"] = alive
            rec["leftovers"] = fresh
        elif fresh:
            rec["leftovers"] = fresh

    if not _ledger_update(root, lane, spec, change) and repo is not None:
        print(f"⚠ lane {lane}: host repo inventory could not be recorded", file=sys.stderr, flush=True)


def _settle_cleanup(root: Path, lane: str, spec: dict, run_id: str) -> None:
    """Clean the host up after a verified fetch, within the suite deadline (round 1 B2.1);
    an owed clean-up is a warning and a ledger entry, never the verdict (owner)."""
    budget, suite_left = CLEANUP_TIMEOUT_S, _suite_left(FETCH_MARGIN_S)
    if suite_left is not None:
        budget = min(budget, suite_left)
    ok = budget >= 5.0 and _cleanup(spec["host"], spec["remote_root"], run_id, timeout=budget)
    if ok:
        return
    print(f"⚠ lane {lane}: remote {spec['host']} clean-up owed for {run_id} — the next run retries it "
          f"(a clean-up failure, not the verdict)", file=sys.stderr, flush=True)
    _ledger_update(root, lane, spec, lambda rec: rec["owed"].append(run_id))


def _cleanup(host: str, rroot: str, run_id: str, timeout: float = CLEANUP_TIMEOUT_S) -> bool:
    """Remove a fetched run's clone, control files and refs on the host, then check that
    all are gone (every ref of the run, round 1 M2.2). False on any failure or timeout:
    the caller owes the clean-up (ledger, warning) — it never changes the verdict."""
    q = shlex.quote
    script = "; ".join([f"cd {q(rroot)} || exit 1",
                        f"rm -rf {q(f'runs/{run_id}')} {q(f'runs/{run_id}.lane')} >/dev/null 2>&1 || true",
                        *[f"git -C repo.git update-ref -d refs/lane/{run_id}/{r} >/dev/null 2>&1 || true"
                          for r in ("head", "base")],
                        f"test ! -e {q(f'runs/{run_id}')} && test ! -e {q(f'runs/{run_id}.lane')} && "
                        f"test -z \"$(git -C repo.git for-each-ref refs/lane/{run_id}/)\""])
    try:
        return subprocess.run([*_ssh_argv(), host, script], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------- clean-up ledger (v2.118 #497)
#
# A clean-up that failed is owed, never the verdict (owner): `<common>/process-lanes/remote/
# <lane>.cleanup.json` keeps the owed run ids and the leftover processes the host reported;
# the next run sends some owed ids along, and the tower shows the rest (`cleanup_findings`).

def ledger_path(root: Path, lane: str) -> Path | None:
    common = _common_dir(root)
    return common / "process-lanes" / "remote" / f"{lane}.cleanup.json" if common else None


def _ledger_read(path: Path) -> dict:
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) else {}


def _ledger_update(root: Path, lane: str, spec: dict, change) -> dict:
    """Read-modify-write of the lane's ledger under its own lock (two worktrees share it,
    round 1 M2.3). `change(record)` edits the record in place. Never raises."""
    path = ledger_path(root, lane)
    if path is None:
        return {}
    rec: dict = {}
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_suffix(".lock"), "a+") as lock:
            fcntl = _fcntl()
            if fcntl is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            rec = _ledger_read(path)
            if rec.get("host") != spec["host"] or rec.get("remote_root") != spec["remote_root"]:
                rec = {}  # another host: its debts are not this one's
            rec.update({"host": spec["host"], "remote_root": spec["remote_root"]})
            for key in ("owed", "leftovers", "leftovers_alive"):
                rec[key] = [x for x in rec.get(key) or [] if isinstance(x, (str, dict))]
            change(rec)
            rec["owed"] = list(dict.fromkeys(rec["owed"]))[-OWED_KEEP_MAX:]
            rec["time"] = time.time()
            if rec["owed"] or rec["leftovers"] or rec["leftovers_alive"] or rec.get("repo"):
                process_git.atomic_write_json(path, rec)
            else:
                path.unlink(missing_ok=True)
            return rec
    return {}


def _owed_to_send(root: Path, lane: str, spec: dict) -> list[str]:
    path = ledger_path(root, lane)
    rec = _ledger_read(path) if path else {}
    if rec.get("host") != spec["host"] or rec.get("remote_root") != spec["remote_root"]:
        return []
    return [i for i in rec.get("owed") or [] if isinstance(i, str) and _RUN_ID.match(i)][-OWED_SEND_MAX:]


def cleanup_findings(root: Path) -> list[dict]:
    """Tower findings from local ledgers, with repo inventories separate from cleanup debt."""
    common = _common_dir(root)
    folder = common / "process-lanes" / "remote" if common else None
    out: list[dict] = []
    if folder is None or not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.cleanup.json")):
        rec = _ledger_read(path)
        lane = path.name.removesuffix(".cleanup.json")
        host = rec.get("host") or "?"
        because = f"see `scripts/process/lane.py doctor --lane {lane}`"
        repo = rec.get("repo")
        if _repo_report_ok(repo) and (repo["plan"] == "size" or repo["eligible"] > DOCTOR_PACK_THRESHOLD):
            out.append({"kind": "lane-repo", "severity": "low",
                        "what": f"lane {lane} on {host}: host repo {repo['eligible']} eligible / {repo['total']} "
                                f"packs, {_size(repo['bytes'])} — compaction due",
                        "because": because})
        alive, fresh, owed = rec.get("leftovers_alive") or [], rec.get("leftovers") or [], rec.get("owed") or []
        if alive:
            sev, what = "high", f"{len(alive)} leftover process(es) still alive after a later run's kill"
        elif fresh:
            sev, what = "medium", f"{len(fresh)} leftover process(es) of a run survived its kill walk"
        elif owed:
            sev, what = "low", f"{len(owed)} run clean-up(s) owed"
        else:
            continue
        # `what` carries the problem: the LAN page (tower_ui.py) shows `what`, not `because`
        out.append({"kind": "lane-cleanup", "severity": sev, "what": f"lane {lane} on {host}: {what}",
                    "because": because})
    return out


def _host_clean_owed(rroot: Path, ids: list) -> list[str]:
    """On the host, under its lock: remove owed runs whose wrapper is gone. Only ids of
    `_run_id`'s shape, only below `runs/` and `refs/lane/<id>/` (round 1 A5). Returns the
    ids that are gone now — already-gone ones too, so the caller's ledger drains."""
    fcntl = _fcntl()
    runs, repo, cleaned = rroot / "runs", rroot / "repo.git", []
    for run_id in ids[:OWED_SEND_MAX] if isinstance(ids, list) else []:
        if not (isinstance(run_id, str) and _RUN_ID.match(run_id)):
            continue
        ctl = runs / f"{run_id}.lane"
        with contextlib.suppress(OSError):
            alive = ctl / "alive"
            if alive.exists() and fcntl is not None:
                with open(alive) as fh:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        continue
        shutil.rmtree(runs / run_id, ignore_errors=True)
        shutil.rmtree(ctl, ignore_errors=True)
        try:
            _rc, listed, _err = _registered(["git", "-C", str(repo), "for-each-ref", "--format=%(refname)",
                                             f"refs/lane/{run_id}/"], timeout=CHECK_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if _rc != 0:
            continue  # git cannot list the run's refs: it stays owed
        for ref in listed.decode("utf-8", "replace").split():
            _git_rc(repo, "update-ref", "-d", ref)
        if not (runs / run_id).exists() and not ctl.exists() and not _git_out(repo, "for-each-ref",
                                                                                f"refs/lane/{run_id}/"):
            cleaned.append(run_id)
    return cleaned


def _git_out(root: Path, *args: str) -> str:
    return _git(root, *args)


def _host_sweep_leftovers(rroot: Path) -> list[dict]:
    """On the host, under its lock, before the checks: kill what earlier runs left alive
    (only pids whose start time still matches the record — never a reused pid). Returns
    what is still alive: a loud warning and a high finding, never an abort (owner)."""
    folder = rroot / "leftovers"
    alive_out: list[dict] = []
    if not folder.is_dir():
        return alive_out
    for path in sorted(folder.glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            entries = [e for e in rec.get("pids") or [] if isinstance(e, dict) and isinstance(e.get("pid"), int)
                       and e["pid"] > 1 and e["pid"] != os.getpid()]  # never init, never ourselves
        except (OSError, ValueError, AttributeError):
            continue
        targets = []
        for e in entries:
            st = _proc_stat(e["pid"])
            if st is not None and st["state"] not in ("Z", "X") and st["starttime"] == str(e.get("starttime")):
                targets.append(e)
        end = time.monotonic() + KILL_GRACE_S
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for e in targets:
                with contextlib.suppress(OSError):
                    os.kill(e["pid"], sig)
            while time.monotonic() < end and any(_alive_as(e) for e in targets):
                time.sleep(0.1)
            end = time.monotonic() + 1.0
        still = [e for e in targets if _alive_as(e)]
        with contextlib.suppress(OSError):
            if still:
                process_git.atomic_write_json(path, {**rec, "pids": still})
                alive_out.append({"id": rec.get("id"), "pids": still})
            else:
                path.unlink()
    return alive_out


def _record_leftovers(rroot: Path, run_id: str, left: list[dict]) -> None:
    """`<remote_root>/leftovers/<id>.json`: what this run's kill walk could not end — the
    next run's sweep kills it (`_host_sweep_leftovers`)."""
    if not left:
        return
    with contextlib.suppress(OSError):
        _ensure(rroot / "leftovers")
        process_git.atomic_write_json(rroot / "leftovers" / f"{run_id}.json",
                                      {"id": run_id, "pids": left, "time": time.time()})


def _left_writer(rroot: Path, run_id: str, then=None):
    """`_end`'s write for a deadline or a cancel: record the survivors first (code review
    round 1, Neon 4), then the report (`then`)."""
    def write(left: list[dict]) -> None:
        _record_leftovers(rroot, run_id, left)
        if then is not None:
            then(left)
    return write


def _alive_as(entry: dict) -> bool:
    st = _proc_stat(entry["pid"])
    return st is not None and st["state"] not in ("Z", "X") and st["starttime"] == str(entry.get("starttime"))


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _prune(runs: Path, own: str) -> None:
    """Runs older than a day whose wrapper is gone (its `alive` lock free): a crashed or
    cut-off caller's leftovers. A live run holds `alive` and is never touched."""
    fcntl = _fcntl()
    now = time.time()
    with contextlib.suppress(OSError):
        for d in runs.iterdir():
            if not d.name.endswith(".lane") or d.name == f"{own}.lane":
                continue
            with contextlib.suppress(OSError):
                if now - d.stat().st_mtime < PRUNE_AGE_S:
                    continue
                alive = d / "alive"
                if alive.exists() and fcntl is not None:
                    with open(alive) as fh:
                        try:
                            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            continue
                run_id = d.name.removesuffix(".lane")
                shutil.rmtree(runs / run_id, ignore_errors=True)
                shutil.rmtree(d, ignore_errors=True)
                for r in ("head", "base"):
                    _git_rc(runs.parent / "repo.git", "update-ref", "-d", f"refs/lane/{run_id}/{r}")
    _prune_refs(runs, now)


def _prune_refs(runs: Path, now: float) -> None:
    """Refs of runs that never got a run directory (lost at or right after the push):
    older than a day by the time in their id, and no `<id>.lane` beside them."""
    repo = runs.parent / "repo.git"
    try:
        _rc, listed, _err = _registered(["git", "-C", str(repo), "for-each-ref", "--format=%(refname)",
                                         "refs/lane/"], timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return
    for ref in listed.decode("utf-8", "replace").split():
        parts = ref.split("/")
        if len(parts) != 4:
            continue
        run_id = parts[2]
        try:
            stamp = _dt.datetime.strptime(run_id.split("-")[1], "%Y%m%d%H%M%S").replace(tzinfo=_dt.timezone.utc)
        except (IndexError, ValueError):
            continue
        if now - stamp.timestamp() < PRUNE_AGE_S or (runs / f"{run_id}.lane").exists():
            continue
        _git_rc(repo, "update-ref", "-d", ref)


# ---------------------------------------------------------------- kept refs, host repo maintenance (v2.120 #505)
#
# The push sends only objects the host lacks when the host advertises a commit the
# caller has: `refs/lane-keep/<clone>/<lane>/{head,base}`, the last measured run's refs
# of that caller clone (the run id's 12-hex prefix). Outside `refs/lane/`, so the run
# clean-up and both prunes never see them; `clone --shared` never copies them. Every
# kept ref is a hint: a failed update or delete never changes a verdict.


def _hgit(repo: Path | None, *args: str, timeout: float = CHECK_TIMEOUT_S) -> tuple[int, str]:
    """A host git call under the probes' environment (the git doctor probes): (rc,
    stdout); (-1, "") when it cannot run."""
    argv = ["git", *(["-C", str(repo)] if repo is not None else []), *args]
    try:
        rc, out, _err = _registered(argv, timeout=timeout, env=_ENVS["probe"])
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return rc, out.decode("utf-8", "replace").strip()


def _lane_name_ok(lane) -> bool:
    """`testing_config`'s lane name rule: letters, digits, - and _ (ASCII)."""
    return (isinstance(lane, str) and lane.isascii()
            and lane.replace("-", "").replace("_", "").isalnum())


def _host_keep(rroot: Path, rdir: Path, run_id, lane) -> str | None:
    """Copy this run's refs to its kept pair and stamp the pair's last use; the pair
    (`<clone>/<lane>`), or None when the run is not one of this root's own or has no head.
    Called under the lane hold, after the first `_measure` passed (Decision 3)."""
    if not (isinstance(run_id, str) and _RUN_ID.fullmatch(run_id) and _lane_name_ok(lane)
            and rdir.name == f"{run_id}.lane" and rdir.parent == rroot / "runs"):
        return None
    repo = rroot / "repo.git"
    pair = f"{run_id[:12]}/{lane}"
    for part in ("head", "base"):
        rc, oid = _hgit(repo, "rev-parse", "--verify", "--quiet", f"refs/lane/{run_id}/{part}^{{commit}}")
        if rc != 0 or not _OID.fullmatch(oid):
            if part == "head":
                return None
            continue
        _hgit(repo, "update-ref", f"{KEEP_NS}{pair}/{part}", oid)  # git's ref lock: one writer wins
    with contextlib.suppress(OSError):
        stamp = _ensure(rroot / "keep") / f"{run_id[:12]}-{lane}"
        stamp.touch()
        os.utime(stamp)
    return pair


def _host_complete(repo: Path, run_id: str) -> str | None:
    """Why the host repo cannot hold this run's whole history, or None (code review r1
    refute). `_measure` sees only HEAD's tree; a lost object of the base, of the merge
    base or of an older history commit is advertised by the kept refs and never sent
    again. Checks: every object of head, base and merge base, and the commit walk of
    head and base. Blobs of older intermediate states are not covered (residual R13).
    Only a base ref that does not exist is skipped; one that names no commit fails."""
    if not (isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)):
        return "not a run id"
    tips = []
    for part in ("head", "base"):
        ref = f"refs/lane/{run_id}/{part}"
        rc, oid = _hgit(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if rc == 0 and _OID.fullmatch(oid):
            tips.append(oid)
            continue
        if part == "base" and _hgit(repo, "show-ref", "--verify", "--quiet", ref)[0] == 1:
            continue  # no base pushed (no origin/<default>)
        return f"the {part} ref names no commit here"
    if len(tips) == 2:
        rc, mb = _hgit(repo, "merge-base", *tips)
        if rc == 0 and _OID.fullmatch(mb):
            tips.append(mb)
        elif rc != 1:
            return f"merge-base exited {rc}"
    rc, _ = _hgit(repo, "rev-list", "--objects", "--no-walk", "--quiet", *tips)
    if rc != 0:
        return f"rev-list --objects exited {rc}"
    rc, _ = _hgit(repo, "rev-list", "--count", *tips[:2])
    if rc != 0:
        return f"rev-list --count exited {rc}"
    return None


def _keep_list(repo: Path) -> list[tuple[str, str]]:
    """Every kept ref with its object id (also one whose object is lost)."""
    rc, out = _hgit(repo, "for-each-ref", "--format=%(refname) %(objectname)", KEEP_NS)
    if rc != 0:
        return []
    return [(ref, oid) for ref, _, oid in (ln.partition(" ") for ln in out.splitlines()) if oid]


def _keep_drop_all(repo: Path) -> None:
    """Drop every kept ref, one compare-and-delete each (one locked or moved ref keeps
    only itself); a kept-ref `.lock` older than a day (a crash) goes first."""
    now = time.time()
    with contextlib.suppress(OSError):
        for lock in (repo / KEEP_NS).rglob("*.lock"):
            with contextlib.suppress(OSError):
                if now - lock.stat().st_mtime >= PRUNE_AGE_S:
                    lock.unlink()
    for ref, oid in _keep_list(repo):
        _hgit(repo, "update-ref", "-d", ref, oid)


def _keep_drop_sh(rroot: str, run_id: str) -> str:
    """The same drop as shell, for the ssh script and the caller: every kept ref and this
    run's own refs (no report, so no caller clean-up), the repo by its absolute path."""
    q = shlex.quote
    repo = rroot.rstrip("/") + "/repo.git"
    return (f"find {q(repo + '/' + KEEP_NS)} -name '*.lock' -mmin +{int(PRUNE_AGE_S // 60)} -type f "
            f"-exec rm -f {{}} + </dev/null >/dev/null 2>&1; "  # a crash's lock older than a day
            f"git -C {q(repo)} for-each-ref '--format=%(refname) %(objectname)' {q(KEEP_NS)} "
            f"{q(f'refs/lane/{run_id}/')} </dev/null 2>/dev/null | while read -r r o; do "
            f"git -C {q(repo)} update-ref -d \"$r\" \"$o\" </dev/null >/dev/null 2>&1 || true; done")


def _keep_evict(repo: Path, keep_dir: Path, protect: str | None) -> None:
    """Keep at most `KEEP_MAX` pairs, the most recently used (the stamp's mtime; none: 0);
    `protect`, the running pair, is never evicted and counts inside the cap. Per ref
    compare-and-delete; a pair's stamp goes only when all its refs went (Decision 4)."""
    pairs: dict[str, list[tuple[str, str]]] = {}
    for ref, oid in _keep_list(repo):
        pair = ref[len(KEEP_NS):].rpartition("/")[0]
        if pair:
            pairs.setdefault(pair, []).append((ref, oid))

    def used(pair: str) -> float:
        try:
            return (keep_dir / pair.replace("/", "-")).stat().st_mtime
        except OSError:
            return 0.0

    room = KEEP_MAX - (1 if protect in pairs else 0)
    others = sorted((p for p in pairs if p != protect), key=used, reverse=True)
    for pair in others[max(0, room):]:
        rcs = [_hgit(repo, "update-ref", "-d", ref, oid)[0] for ref, oid in pairs[pair]]
        if not any(rcs):
            with contextlib.suppress(OSError):
                (keep_dir / pair.replace("/", "-")).unlink()


def _pack_inventory(repo):
    """The packs of `repo` as {"packs": [[name, objects, bytes], ...], "apart": [...]}
    (`apart`: packs with a .keep or .mtimes file, which a geometric repack never rolls);
    None when an .idx lacks its .pack or the reverse, or an .idx is not version 2. No git
    call; doctor's read-only peek runs this very source on the host (`_REPO_PEEK`), so it
    stays self-contained and plain."""
    import os  # noqa: PLC0415 — self-contained for the peek
    d = os.path.join(str(repo), "objects", "pack")
    try:
        names = set(os.listdir(d))
    except FileNotFoundError:
        return {"packs": [], "apart": []}
    except OSError:
        return None
    idx = {n[:-4] for n in names if n.startswith("pack-") and n.endswith(".idx")}
    if idx != {n[:-5] for n in names if n.startswith("pack-") and n.endswith(".pack")}:
        return None
    out = {"packs": [], "apart": []}
    for stem in sorted(idx):
        try:
            with open(os.path.join(d, stem + ".idx"), "rb") as fh:
                head = fh.read(1032)
            size = os.stat(os.path.join(d, stem + ".pack")).st_size
        except OSError:
            return None
        if len(head) < 1032 or head[:8] != b"\xfftOc\x00\x00\x00\x02":
            return None
        entry = [stem, int.from_bytes(head[1028:1032], "big"), size]
        apart = stem + ".keep" in names or stem + ".mtimes" in names
        out["apart" if apart else "packs"].append(entry)
    return out


def _geometric_split(packs: list, factor: int = 2) -> list:
    """The packs `git repack --geometric=<factor>` rolls into one: git's own
    `split_pack_geometry` (packs by object count; pass 1 from the largest down to the
    first pair that breaks the factor, pass 2 back up while the next pack is lighter
    than factor × the rolled total)."""
    w = sorted(packs, key=lambda p: p[1])
    i = len(w) - 1
    while i > 0 and not w[i][1] < factor * w[i - 1][1]:
        i -= 1
    split = i + 1 if i > 0 else 0
    total = sum(p[1] for p in w[:split])
    while split < len(w) and w[split][1] < factor * total:
        total += w[split][1]
        split += 1
    return w[:split]


def _repack_plan(packs: list, loose_count: int, loose_bytes: int) -> str:
    """`nothing` (no loose object, at most one pack rolled), `roll` (within
    `MAINTAIN_ROLL_MAX_BYTES`, counted over the rolled packs and the loose objects) or
    `size` (above it: doctor warns and prints the manual repack command)."""
    rolled = _geometric_split(packs)
    if not loose_count and len(rolled) < 2:
        return "nothing"
    return "roll" if sum(p[2] for p in rolled) + loose_bytes <= MAINTAIN_ROLL_MAX_BYTES else "size"


def _git_version(text: str) -> tuple[int, int] | None:
    m = re.search(r"git version (\d+)\.(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _loose(text: str) -> tuple[int, int] | None:
    """`git count-objects -v` → (loose objects, their bytes)."""
    vals = dict(ln.split(": ", 1) for ln in (text or "").splitlines() if ": " in ln)
    try:
        return int(vals["count"]), int(vals["size"]) * 1024
    except (KeyError, ValueError):
        return None


def _host_maintain(rroot: Path, lane: str, protect: str | None, left: float | None) -> tuple[str | None, dict | None]:
    """Under a non-blocking `<remote_root>/repo.maintain.lock`: evict kept pairs, then
    one geometric repack when its plan is `roll`, the host git has it, no back-off is
    running and the budget allows (Decision 5). Never prunes. Return any maintenance
    warning and the inventory read before the roll, with its plan when known."""
    fcntl = _fcntl()
    if fcntl is None:
        return None, None
    repo = rroot / "repo.git"
    try:
        fh = open(rroot / "repo.maintain.lock", "a+")  # noqa: SIM115 — closed below
    except OSError:
        return None, None
    with fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None, None  # another lane maintains this repo now
        _keep_evict(repo, rroot / "keep", protect)
        backoff = rroot / "repo.maintain.backoff"
        with contextlib.suppress(OSError):
            if time.time() - backoff.stat().st_mtime < PRUNE_AGE_S:
                return None, None
        budget = MAINTAIN_TIMEOUT_S if left is None else min(MAINTAIN_TIMEOUT_S, left - MAINTAIN_DEADLINE_MARGIN_S)
        if budget < MAINTAIN_MIN_BUDGET_S:
            return None, None
        inventory = _pack_inventory(repo)
        rc, out = _hgit(repo, "count-objects", "-v")
        loose = _loose(out) if rc == 0 else None
        if inventory is None:
            return None, None
        packs = [*inventory["packs"], *inventory["apart"]]
        plan = _repack_plan(inventory["packs"], *loose) if loose is not None else None
        repo_state = {"plan": plan, "eligible": len(inventory["packs"]), "total": len(packs),
                      "bytes": sum(pack[2] for pack in packs)}
        if plan != "roll":
            return None, repo_state
        version = _git_version(_hgit(None, "--version")[1])
        if version is None or version < GEOMETRIC_GIT:
            return None, repo_state

        def back_off() -> None:
            with contextlib.suppress(OSError):
                backoff.touch()
                os.utime(backoff)

        try:
            rc, _out, err = _registered(["git", "-C", str(repo), "repack", "-d", "-q", "--geometric=2"],
                                        timeout=budget, env=_ENVS["probe"])
        except subprocess.TimeoutExpired:
            if budget >= MAINTAIN_TIMEOUT_S:  # a deadline-shortened budget proves no slow host
                back_off()
            return f"timed out after {budget:g} s", repo_state
        except OSError as exc:
            back_off()
            return f"cannot start ({exc})", repo_state
        if rc != 0:
            back_off()
            last = (err.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:200]
            return f"exited {rc}" + (f" ({last})" if last else ""), repo_state
    return None, repo_state


def _host_checks(root: Path, spec: dict, cfg: dict | None, policy: dict, run_env: dict | None = None) -> str | None:
    """The host profile, on the host, in the run clone: the template's checks, `require`,
    `match_local` against the gate host's outputs, the project's preflights (they come
    from the pushed tree), `setup`. The first failure, or None."""
    for label, check in GENERIC_REQUIRE:
        rc, out = _sh(check, cwd=root)
        if rc:
            return f"{label} failed ({out[-200:] or rc})"
    for check in spec.get("require") or []:
        rc, out = _sh(check, cwd=root)
        if rc:
            return f"require `{check}` exited {rc}"
    expected = policy.get("match_local") or {}
    for probe in spec.get("match_local") or []:
        got, want = _probe(probe), expected.get(probe)
        if not (isinstance(want, str) and want.startswith("0:")) or not got.startswith("0:"):
            return f"match_local `{probe}` failed (host {got[:200]!r}, gate host {str(want)[:200]!r})"
        if got != want:
            return f"match_local `{probe}`: host {got!r} ≠ gate host {want!r}"
    if cfg:
        pre = [(cfg.get("preflight"), "preflight")] + [(s.get("preflight"), f"preflight of {s['name']}")
                                                         for s in cfg.get("stacks") or []]
        for argv, what in pre:
            if not argv:
                continue
            try:
                rc, _ = _spawn(argv, cwd=root, timeout=cfg.get("preflight_timeout", 600.0), env=run_env)
            except OSError as exc:
                return f"{what} {shlex.join(argv)} cannot run ({exc})"
            if rc:
                return f"{what} {shlex.join(argv)} exited {rc}"
    if spec.get("setup"):
        _phase("setup")
        try:
            rc, _ = _spawn(spec["setup"], cwd=root, timeout=SETUP_TIMEOUT_S, env=run_env)
        except OSError as exc:
            return f"setup {shlex.join(spec['setup'])} cannot run ({exc})"
        if rc:
            return f"setup {shlex.join(spec['setup'])} exited {rc}"
    return None


def _tool_probes(spec: dict) -> list[str]:
    """The fingerprint's probes: the implicit ones, `tools`, and the runner's uid."""
    probes = [*IMPLICIT_TOOLS, *(spec.get("tools") or [])]
    if spec.get("runner"):
        probes.append(shlex.join([*spec["runner"], "id", "-u"]))
    return probes


def _tools(spec: dict) -> tuple[str, list]:
    outputs = [[p, _probe(p)] for p in _tool_probes(spec)]
    return fingerprint(profile(spec), outputs), outputs


def _runner_uid_problem(spec: dict, outputs: list, want: int) -> str | None:
    """The runner must run the command as the wrapper's user (round 1 A1): a root
    namespace makes the tests that skip under root pass unseen."""
    if not spec.get("runner"):
        return None
    probe = shlex.join([*spec["runner"], "id", "-u"])
    got = dict((p, o) for p, o in outputs).get(probe, "")
    rc, _, text = got.partition(":")
    if rc == "0" and text.strip() == str(want):
        return None
    return (f"runner `{shlex.join(spec['runner'])}` runs as uid {text.strip() or '?'}, not {want}: "
            f"tests that skip as root would pass unseen")


def _below(root: Path, rel: str) -> list[Path]:
    """The regular files at or under `root/rel`, never through a symlink (none on the
    way from `root`, none followed below it)."""
    top = root / rel
    if _link_below(root, top) is not None:
        return []
    if top.is_file():
        return [top]
    found = []
    if top.is_dir():
        for d, dirs, names in os.walk(top, followlinks=False):
            dirs[:] = [n for n in dirs if not os.path.islink(os.path.join(d, n))]
            found += [Path(d) / n for n in names if not os.path.islink(os.path.join(d, n))
                      and os.path.isfile(os.path.join(d, n))]
    return sorted(found)


def _candidates(root: Path, spec: dict, cfg: dict | None, heal: str | None = None) -> dict[Path, str]:
    """{file: archive path} of everything a run may bring back: the declared
    artifacts, and the merge suite's stage records in the git dir."""
    out = {}
    for rel in _declared(spec, cfg):
        for p in _below(root, rel):
            out[p] = "art/" + p.relative_to(root).as_posix()
    gitdir = _git(root, "rev-parse", "--absolute-git-dir")
    suite = Path(gitdir) / "merge-suite" if gitdir else None
    if suite is not None and suite.is_dir() and not suite.is_symlink():
        for p in suite.iterdir():
            if (p.name == "stages" or p.name.endswith(".time")) and p.is_file() and not p.is_symlink():
                out[p] = f"gitdir/merge-suite/{p.name}"
        folder = Path(gitdir) / heal if heal else None
        if folder is not None and _link_below(Path(gitdir), folder) is None and folder.is_dir():
            for p in folder.iterdir():
                if _HEAL_FILE.match(p.name) and p.is_file() and not p.is_symlink():
                    out[p] = f"gitdir/{heal}/{p.name}"
    return out


def _stat_key(p: Path) -> tuple | None:
    try:
        st = os.lstat(p)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns


def _snapshot(root: Path, spec: dict, cfg: dict | None, heal: str | None = None) -> dict[Path, tuple | None]:
    """Right before the command starts: what is already there, by stat."""
    return {p: _stat_key(p) for p in _candidates(root, spec, cfg, heal)}


def _collect(root: Path, spec: dict, cfg: dict | None, rdir: Path, before: dict, heal: str | None = None) -> None:
    """Copy what this run wrote — new, or changed since `before` (CR1 Neon 4: no clock
    window that sweeps in the checkout's own files). The run's output area is emptied
    first: what the command planted there itself is never manifested (G4)."""
    for top in ("art", "gitdir"):
        area = rdir / top
        if area.is_symlink() or (os.path.lexists(area) and not area.is_dir()):
            area.unlink()
        elif area.is_dir():
            shutil.rmtree(area)
        area.mkdir()
    for p, name in _candidates(root, spec, cfg, heal).items():
        if p in before and before[p] == _stat_key(p):
            continue
        if name.startswith("art/") and _is_lane_json(name.removeprefix("art/")):
            continue
        dest = rdir / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)


STRAY_MAX = 20
STRAY_SKIP = ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv")


def _stray(root: Path, spec: dict, cfg: dict | None, marker: Path) -> list[str]:
    """Ignored files the command wrote outside what comes back (round 1 A4): they stay on
    the host, a warning — never the verdict. New files that are not ignored are dirty."""
    try:
        since = marker.stat().st_mtime
    except OSError:
        return []
    declared = [d.rstrip("/") for d in _declared(spec, cfg)]
    skip = [*STRAY_SKIP, *(spec.get("scratch") or [])]

    def skipped(rel: str) -> bool:
        if any(rel == d or rel.startswith(d + "/") for d in declared):
            return True
        parts = rel.split("/")
        return any(fnmatch.fnmatch(rel, g) if "/" in g else any(fnmatch.fnmatch(p, g) for p in parts)
                   for g in skip)

    new: list[str] = []
    for d, dirs, names in os.walk(root, followlinks=False):
        here = Path(d).relative_to(root).as_posix()
        dirs[:] = [n for n in dirs if not (here == "." and n == ".git")
                   and not skipped(n if here == "." else f"{here}/{n}")]
        for n in names:
            rel = n if here == "." else f"{here}/{n}"
            if skipped(rel):
                continue
            with contextlib.suppress(OSError):
                if os.lstat(os.path.join(d, n)).st_mtime > since:
                    new.append(rel)
            if len(new) > 2000:
                break
    if not new:
        return []
    try:
        rc, out, _ = _registered(["git", "-C", str(root), "check-ignore", "--stdin", "-z"],
                                 timeout=CHECK_TIMEOUT_S, data="\0".join(new).encode() + b"\0")
    except (OSError, subprocess.TimeoutExpired):
        return []
    return sorted(p for p in out.decode("utf-8", "replace").split("\0") if p) if rc in (0, 1) else []


_NONCE = re.compile(r"[0-9a-f]{32,128}")


def _read_nonce() -> str | None:
    """The caller's first stdin line (G4): read byte by byte, so nothing after it is
    taken from the stdin watcher; None at an early EOF or a malformed line."""
    buf = b""
    while not buf.endswith(b"\n") and len(buf) <= 130:
        try:
            chunk = os.read(0, 1)
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
    text = buf.decode("ascii", "replace").strip()
    return text if _NONCE.fullmatch(text) else None


def _here_remote(args, settings: dict, cmd: list[str]) -> int:
    """The host's side (`--remote-dir`): a subreaper, watch the caller's connection and the
    run deadline, take this host's lock, check the profile under the allowlisted
    environment, run, kill what the run left, measure again, report."""
    subreaper = _set_subreaper() and _proc_table() is not None
    _LIVE["here"] = True
    nonce = _read_nonce()
    if nonce is None:  # the caller is gone (or is not a lane caller): nothing ran, nothing to report
        return EX_TEMPFAIL
    rdir = Path(args.remote_dir)
    policy = json.loads((rdir / "policy.json").read_text(encoding="utf-8"))
    run_id = policy["id"]
    rroot = rdir.parent.parent
    t0 = args.t0 if args.t0 is not None else time.time()
    deadline_epoch = t0 + args.timeout if args.timeout is not None else args.deadline_epoch
    if args.t0 is not None:  # the session's script started at t0: clone and checkout
        _LIVE["phases"]["clone"] = max(0.0, time.time() - t0)
    where: dict = {"root": None}
    repo_state = None

    def _write(fields: dict) -> None:
        if repo_state is not None:
            fields["repo"] = repo_state
        process_git.atomic_write_json(rdir / "report.json", {"id": run_id, "root": where["root"], "nonce": nonce,
                                                             "phases": _phases(), **fields})

    def report(**fields) -> None:
        if not _take_latch("report"):
            _await_end()  # the deadline is ending this run: its report is the one
        _write(fields)

    def _watch():
        with contextlib.suppress(OSError):
            while os.read(0, 65536):
                pass
        # the caller is gone (cut off, killed, interrupted): kill the whole tree, then exit
        # without a report — only then is the lock free (round 2 B2.1)
        _end("cancel", _left_writer(rroot, run_id))

    threading.Thread(target=_watch, daemon=True).start()
    if deadline_epoch is not None:
        def _fire():
            _end("deadline", _left_writer(rroot, run_id, lambda left: _write(
                {"state": "deadline", "phase": _LIVE["phase"], "after": round(time.time() - t0), "leftovers": left})))
        timer = threading.Timer(min(threading.TIMEOUT_MAX, max(0.0, deadline_epoch - time.time())), _fire)
        timer.daemon = True
        timer.start()
    lane = args.lane
    if not subreaper:
        print(f"lane: {lane}: no subreaper or /proc on this host — only the process group is killed",
              file=sys.stderr, flush=True)
    fcntl = _fcntl()
    alive = open(rdir / "alive", "a+")  # noqa: SIM115 — held for the process's life
    if fcntl is not None:
        fcntl.flock(alive.fileno(), fcntl.LOCK_EX)
    _prune(rdir.parent, run_id)
    spec = settings["lanes"][lane]
    clock = os.environ.get(CLOCK_ENV)  # the test clock: read here, never passed on (round 1 B6)
    login = {k: v for k, v in os.environ.items() if k in LOGIN_KEEP}
    _ENVS["probe"] = host_env(login, spec)
    run_env = {**host_env(login, spec, policy.get("env") or {}), HERE_ENV: "1",
               DIR_ENV: os.environ.get(DIR_ENV) or str(rroot / "lanes")}
    try:
        cfg = testing_config.parse(policy.get("config") or {})
    except testing_config.ConfigError as exc:
        report(state="env", reason=f"the caller's test policy: {exc}")
        return EX_TEMPFAIL
    root = _root()
    where["root"] = os.path.realpath(root) if root else None  # round 1 M5.4: resolved, for `.lane.json`
    extra: dict = {} if subreaper else {"kill": "group"}
    try:
        _phase("queue")
        with hold(lane, wait=args.wait, label=args.label or " ".join(cmd)[:80], settings=settings):
            run_env[REMOTE_RUN_ENV] = lane
            run_env[HELD_ENV] = json.dumps(_held_marks())
            slots, resources = _slot_spec(settings, lane)
            for name in (SLOT_ENV, RESOURCE_ENV):
                run_env.pop(name, None)
                if (slots > 1 or resources is not None) and name in os.environ:
                    run_env[name] = os.environ[name]
            _phase("checks")
            leftovers_alive = _host_sweep_leftovers(rroot) if subreaper else []
            for rec in leftovers_alive:
                print(f"lane: ⚠ {lane}: leftover of run {rec.get('id')} still alive on this host "
                      f"(pids {', '.join(str(e['pid']) for e in rec['pids'])}) — a clean-up failure, "
                      f"not this run's result", file=sys.stderr, flush=True)
            extra["leftovers_alive"] = leftovers_alive
            extra["cleaned"] = _host_clean_owed(rroot, policy.get("owed") or [])
            if root is None:
                report(state="notmeasured", reason="no checkout", **extra)
                return EX_TEMPFAIL
            problem = _measure(root, policy["sha"], policy["tree"])
            if problem:
                # a lost host object behind a kept ref is never sent again: drop them all,
                # so the next push is full and heals the repo (v2.120 Decision 3)
                _keep_drop_all(rroot / "repo.git")
                report(state="notmeasured", reason=f"before the run: {problem}", **extra)
                return EX_TEMPFAIL
            missing = _host_complete(rroot / "repo.git", run_id)
            if missing:  # the kept refs hide the loss from the push: drop them, the next push is full
                _keep_drop_all(rroot / "repo.git")
                report(state="notmeasured", reason=f"before the run: the host repo misses objects of the "
                                                   f"pushed history ({missing}) — the next push is full",
                       **extra)
                return EX_TEMPFAIL
            pair = _host_keep(rroot, rdir, run_id, lane)
            window = in_busy_window(spec, clock)
            if window and spec["busy_window"]["policy"] == "defer":
                report(state="busy", holder=f"busy window until {spec['busy_window']['to']}", **extra)
                return EX_TEMPFAIL
            _phase("maintain")
            try:
                trouble, repo_state = _host_maintain(rroot, lane, pair, _left(deadline_epoch))
            except Exception as exc:  # noqa: BLE001 — maintenance never decides the verdict
                trouble = f"failed ({exc!r})"
            if trouble:
                print(f"lane: ⚠ {lane}: host repo maintenance {trouble} — not the verdict; "
                      f"lane.py doctor shows the repo", file=sys.stderr, flush=True)
            _phase("checks")
            if window:
                print(f"lane: {lane} runs in the host's busy window "
                      f"({spec['busy_window']['from']}–{spec['busy_window']['to']}) — slower, not wrong",
                      file=sys.stderr, flush=True)
            problem = _host_checks(root, spec, cfg, policy, run_env)
            if problem:
                report(state="env", reason=problem, **extra)
                return EX_TEMPFAIL
            _phase("checks")
            fp, outputs = _tools(spec)
            problem = _runner_uid_problem(spec, outputs, os.getuid())
            if problem:
                report(state="env", reason=problem, **extra)
                return EX_TEMPFAIL
            heal = policy.get("heal") or None
            heal_dir = (heal or {}).get("dir")
            try:
                heal_env = _heal_env(root, heal, run_env.get("PYTHONPATH"))
            except OSError as exc:
                report(state="env", reason=f"the heal folder: {exc}", **extra)
                return EX_TEMPFAIL
            out = None
            if args.out:
                problem = _out_problem(root, spec, args.out)
                if problem:
                    report(state="env", reason=problem, **extra)
                    return EX_TEMPFAIL
                out = _out_clear(root, args.out)
            cmd_env = _out_env({**run_env, **heal_env}, out, root)
            import certificate  # noqa: PLC0415 — the one owner of the environment rules; host side only
            with _environ(cmd_env):  # round 2 M3: the command's environment, not the wrapper's
                problem = certificate.noop_problem() or certificate.env_problem(cfg["certificate_env"])
            if problem:
                report(state="env", reason=f"the host's environment: {problem}", **extra)
                return EX_TEMPFAIL
            before = _snapshot(root, spec, cfg, heal_dir)
            marker = rdir / "started"
            with contextlib.suppress(OSError):
                marker.write_text("")
                past = time.time() - 2.0  # round 2 M1: `-newer` misses writes in the marker's second
                os.utime(marker, (past, past))
            full = [*(spec.get("runner") or []), *cmd]
            _phase("command")
            try:
                rc, _ = _spawn(full if args.no_nice else niced(settings, lane, full), env=cmd_env)
            except OSError as exc:
                report(state="env", reason=f"cannot start {shlex.join(cmd)} ({exc})", **extra)
                return EX_TEMPFAIL
            _phase("re-probe")
            leftovers = list(_LIVE["leftovers"])
            _record_leftovers(rroot, run_id, leftovers)
            extra["leftovers"] = leftovers
            problem = _measure(root, policy["sha"], policy["tree"])
            fp_after, _ = _tools(spec)
            if not problem and fp_after != fp:
                problem = f"the host's tools changed during the run ({fp} → {fp_after})"
            if problem:
                report(state="notmeasured", reason=f"after the run: {problem}", fp=fp, busy_window=window, **extra)
                return EX_TEMPFAIL
            _phase("collect")
            stray = _stray(root, spec, cfg, marker)
            if stray:
                extra.update(stray=stray[:STRAY_MAX], stray_count=len(stray))
            _collect(root, spec, cfg, rdir, before, heal_dir)
            report(state="ran", exit=rc, fp=fp, tools=outputs, busy_window=window, manifest=_manifest(rdir),
                   **extra)
            return rc
    except LaneBusy as busy:
        report(state="busy", holder=str(busy).removeprefix(f"{lane}: "), **extra)
        return EX_TEMPFAIL


def _drop_lane_json(out_root: Path | None, rel: str | None) -> None:
    """A 75 before the hold (busy, a spent deadline) must not leave a `.lane.json` that
    reads as this run's — the last run's, or one the lane's holder wrote while this run
    queued (code review rounds 1 and 2). A symlink goes too; a directory stays."""
    if out_root is None or not rel:
        return
    path = out_root / rel / LANE_JSON
    if path.is_symlink() or not path.is_dir():
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def cmd_run(args, settings: dict) -> int:
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        print("lane: nothing to run (give the command after --)", file=sys.stderr)
        return 2
    try:
        spec = remote_spec(settings, args.lane)
    except testing_config.ConfigError as exc:
        print(f"lane: {exc}", file=sys.stderr)
        return 2
    wait = settings["lanes"][args.lane]["wait"] if args.wait is None else args.wait
    flags = "--expect-head/--no-install"
    if args.expect_head is not None and not _OID.fullmatch(args.expect_head):
        print("lane: --expect-head needs a full Git OID", file=sys.stderr)
        return 2
    if args.expect_head is not None or args.no_install:
        if args.remote_dir is not None or spec is None:
            print(f"lane: {flags} require a caller-side remote lane without --remote-dir", file=sys.stderr)
            return 2
        if args.no_install and args.out is not None:
            print("lane: --no-install cannot be used with --out", file=sys.stderr)
            return 2
    if getattr(args, "remote_dir", None):
        return _here_remote(args, settings, cmd)
    host = settings["lanes"][args.lane].get("host")
    remote_run = os.environ.get(REMOTE_RUN_ENV)
    if host and remote_run and remote_run != args.lane:
        print(f"lane: {args.lane} is a remote lane, and this command already runs on remote lane "
              f"{remote_run} — route the recipe through one lane", file=sys.stderr)
        return 2
    out_root = None
    if args.out:
        out_root = _root()
        if out_root is None:
            print("lane: --out needs a git checkout", file=sys.stderr)
            return 2
        problem = _out_problem(out_root, settings["lanes"][args.lane], args.out)
        if problem:
            print(f"lane: {problem}", file=sys.stderr)
            return 2
    local_fallback = bool(host and spec is None and not remote_run)
    if local_fallback:
        print(f"lane: {HERE_ENV}={os.environ.get(HERE_ENV)} — remote lane {args.lane} ({host}) runs here, on this host's CPU; "
              "evidence is keyed as local", file=sys.stderr, flush=True)
    if spec is None and args.timeout is not None:
        note = ("--timeout is ignored on a nested run (the outer remote run controls the deadline)"
                if remote_run else "--timeout only applies to remote execution")
        print(f"lane: {note}", file=sys.stderr)
    run_deadline = None
    if spec is not None:
        if testing_config.suite_deadline_malformed(os.environ):
            print(f"lane: {testing_config.SUITE_DEADLINE_ENV}="
                  f"{os.environ.get(testing_config.SUITE_DEADLINE_ENV)!r} is not epoch seconds", file=sys.stderr)
            return 2
        run_deadline, spent = _run_deadline(spec.get("run_timeout") if args.timeout is None else None)
        if run_deadline is not None:
            left = run_deadline - time.time()
            if left <= 0:  # before the hold and the probes: nothing is pushed (round 1 M4.3/M4.4)
                _drop_lane_json(out_root, args.out)
                return _remote_abort(args.lane, spec["host"], spent, settings)
            wait = min(wait, left)
    deadline = time.monotonic() + wait
    queued = time.monotonic()
    _TIMING.clear()
    argv = cmd if args.no_nice else niced(settings, args.lane, cmd)
    proc = None

    def _forward(signum, _frame):
        if proc is not None and proc.poll() is None:
            if os.name != "nt" and hasattr(os, "killpg"):
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signum)
            else:
                with contextlib.suppress(OSError):
                    proc.send_signal(signum)

    try:
        with hold(args.lane, wait=wait, label=args.label or " ".join(cmd)[:80], settings=settings,
                  local_fallback=local_fallback):
            out = _out_clear(out_root, args.out) if out_root is not None else None
            if spec is not None:
                # remote even under a pass-through hold: the host's lock is the heavy run's queue
                _OUTCOME.clear()
                _TIMING["queue"] = round(time.monotonic() - queued, 1)
                try:
                    rc = _run_remote(args, settings, cmd, spec, deadline, wait, run_deadline)
                    timing = {k: _TIMING[k] for k in TIMING_ORDER if k in _TIMING}
                    if _OUTCOME:
                        # G2: its own line — `lane: remote …` stays as flakes.LANE_LINE reads it
                        print(f"lane: timing lane={args.lane} id={_OUTCOME['id']} "
                              + " ".join(f"{k}={v:g}" for k, v in timing.items()), file=sys.stderr, flush=True)
                    if out is not None:
                        if _OUTCOME:
                            _out_record(out_root, args.out, {"root": _OUTCOME["root"], "lane": args.lane,
                                                             "host": spec["host"], "id": _OUTCOME["id"],
                                                             "fp": _OUTCOME["fp"], "exit": _OUTCOME["exit"],
                                                             "timing": timing})
                        else:  # 75: nothing measured — the directory stays empty
                            _out_clear(out_root, args.out)
                    return rc
                except Exception as exc:  # noqa: BLE001 — G1: uncertain is 75 (aborted), never a red traceback
                    if out is not None:
                        with contextlib.suppress(Exception):
                            _out_clear(out_root, args.out)
                    _drop_lane_json(out_root, args.out)
                    return _remote_abort(args.lane, spec["host"], f"not measured: {exc!r}", settings)
            for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None)):
                if sig is not None:
                    signal.signal(sig, _forward)
            popen_kw = {"start_new_session": True} if os.name != "nt" else {}
            env = _out_env(dict(os.environ), out, os.path.realpath(out_root) if out_root else None)
            proc = subprocess.Popen(argv, env=env, **popen_kw)
            try:
                rc = proc.wait()
                if out is not None:
                    _out_record(out_root, args.out, {"root": os.path.realpath(out_root), "lane": args.lane,
                                                     "host": None, "id": None, "fp": None, "exit": rc})
                return rc
            except BaseException:
                process_git.kill_process_group(proc, grace_s=1.0)
                raise
    except LaneBusy as busy:
        _drop_lane_json(out_root, args.out)
        if spec is not None and run_deadline is not None and time.time() >= run_deadline - 0.5:
            return _remote_abort(args.lane, spec["host"], f"deadline: queue — {busy}", settings)
        give_up(args.lane, str(busy), settings=settings)
        print(tempfail_message(busy, wait), file=sys.stderr)
        return EX_TEMPFAIL


def cmd_wait(args, settings: dict) -> int:
    wait = settings["lanes"][args.lane]["wait"] if args.wait is None else args.wait
    try:
        with hold(args.lane, wait=wait, label="lane wait", quiet=args.quiet, settings=settings):
            return 0
    except LaneBusy as busy:
        give_up(args.lane, str(busy), settings=settings)
        print(tempfail_message(busy, wait), file=sys.stderr)
        return EX_TEMPFAIL


_PEEK = ("import fcntl,os,sys\n"
         "p=sys.argv[1]\n"
         "try: fd=os.open(p,os.O_RDONLY)\n"
         "except FileNotFoundError: print('free'); sys.exit(0)\n"
         "try: fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB); print('free')\n"
         "except BlockingIOError: print('held')\n")


# doctor, read-only: the leftover records whose processes still run (start time matched)
_LEFTOVER_PEEK = ("import glob,json,os,sys\n"
                  "for p in sorted(glob.glob(os.path.join(sys.argv[1],'leftovers','*.json'))):\n"
                  "  try: rec=json.load(open(p))\n"
                  "  except Exception: continue\n"
                  "  for e in rec.get('pids') or []:\n"
                  "    try: st=open('/proc/%d/stat'%e['pid']).read().rsplit(')',1)[1].split()\n"
                  "    except Exception: continue\n"
                  "    if st[0] not in 'ZX' and st[19]==str(e.get('starttime')): print(rec.get('id'),e['pid'])\n")
# Read-only host repo facts. Each Git probe can fail without hiding filesystem facts.
DOCTOR_PACK_THRESHOLD = 16
MANUAL_REPACK_GIT = (2, 20)
_REPO_PEEK_MAIN = """
import json, os, stat, subprocess, sys, time
r = sys.argv[1]
repo = os.path.join(r, "repo.git")
pack_dir = os.path.join(repo, "objects", "pack")
# The maintenance lock stays under remote_root even when repo.git is a symlink.
peek = {"repo": os.path.realpath(repo),
        "lock": os.path.realpath(os.path.join(r, "repo.maintain.lock"))}

def git(*args):
    try:
        p = subprocess.run(["git", "--no-optional-locks", "-C", repo, *args], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None

def read_record(name):
    try:
        fd = os.open(os.path.join(r, name), os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return json.loads(f.read(8192))
    except (OSError, ValueError, RecursionError):
        pass
    return None

try:
    fs = os.statvfs(pack_dir)
    peek.update(free=fs.f_bavail * fs.f_frsize, fs_bytes=fs.f_blocks * fs.f_frsize)
except OSError:
    pass
peek.update(record=read_record("repo.compact.json"), skip=read_record("repo.compact.skip"))
try:
    peek["backoff_age"] = time.time() - os.stat(os.path.join(r, "repo.maintain.backoff")).st_mtime
except OSError:
    pass

try:
    names = set(os.listdir(pack_dir))
except OSError:
    names = set()
peek["unpaired"] = sorted(n for n in names if n.startswith("pack-") and (
    (n.endswith(".idx") and n[:-4] + ".pack" not in names)
    or (n.endswith(".pack") and n[:-5] + ".idx" not in names)))
leftover_sizes = []
for n in names:
    if n.startswith((".tmp-", "tmp_pack_")):
        try:
            entry = os.stat(os.path.join(pack_dir, n), follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISREG(entry.st_mode):
            leftover_sizes.append(entry.st_size)
peek["leftover"] = {"count": len(leftover_sizes), "bytes": sum(leftover_sizes)}
peek["inventory"] = _pack_inventory(repo)

out = git("count-objects", "-v")
if out is not None:
    loose = dict(ln.split(": ", 1) for ln in out.splitlines() if ": " in ln)
    try:
        peek.update(loose=int(loose["count"]), loose_bytes=int(loose["size"]) * 1024)
    except (KeyError, ValueError):
        pass
out = git("for-each-ref", "--format=%(refname)", "refs/lane-keep/")
if out is not None:
    peek["pairs"] = sorted({x[len("refs/lane-keep/"):].rpartition("/")[0] for x in out.split()} - {""})
print(json.dumps(peek))
"""


def _repo_peek() -> str:
    import inspect  # noqa: PLC0415 — doctor only
    return inspect.getsource(_pack_inventory) + _REPO_PEEK_MAIN


def _size(n: int) -> str:
    for unit in ("B", "KiB", "MiB"):
        if n < 1024:
            return f"{n:g} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GiB"


def _peek_size(value) -> bool:
    """Non-negative filesystem and Git counters from the host."""
    return type(value) is int and 0 <= value < 1 << 64


def _peek_inventory_ok(inv) -> bool:
    def entries(v):
        return isinstance(v, list) and all(isinstance(e, list) and len(e) == 3 and isinstance(e[0], str)
                                           and _peek_size(e[1]) and _peek_size(e[2]) for e in v)
    return isinstance(inv, dict) and entries(inv.get("packs")) and entries(inv.get("apart"))


def _peek_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _peek_time(value) -> str | None:
    if type(value) in (int, float) and 0 <= value < 1 << 53:
        with contextlib.suppress(ValueError, OSError, OverflowError):
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(value))
    return None


def _repo_record_lines(record, skip) -> list[str]:
    lines = []
    start = None
    if isinstance(record, dict):
        shown = _peek_time(record.get("start"))
        result, packs, size = (record.get(k) for k in ("result", "packs", "bytes"))
        duration = record.get("duration")
        if (shown and _peek_text(result) and _peek_size(packs) and _peek_size(size)
                and (duration is None or (type(duration) in (int, float) and 0 <= duration < 1 << 53))):
            start = record["start"]
            elapsed = "?" if duration is None else f"{duration:g} s"
            lines.append(f"· host repo compacted: {shown} {elapsed} {result} {packs} packs {_size(size)}")
        died = record.get("died_in_row")
        if result == "died" and _peek_size(died) and died >= 2:
            lines.append("⚠ compaction died twice in a row: a session manager may kill detached processes "
                         "(KillUserProcesses); run loginctl enable-linger <user>, or start lane runs under "
                         "systemd-run --user")
    if isinstance(skip, dict):
        shown = _peek_time(skip.get("time"))
        why = skip.get("why")
        if shown and _peek_text(why) and (start is None or skip["time"] > start):
            lines.append(f"· host repo skipped: {shown} {why}")
    return lines


def _repo_lines(peek_rc: int, peek_out: str, repo: str, git_out: str | None) -> list[str]:
    """Informational host repo lines. A warning does not change doctor's exit."""
    peek = None
    for ln in reversed(peek_out.splitlines() if peek_rc == 0 else []):  # ssh may add stderr lines after it
        if ln.startswith("{"):
            with contextlib.suppress(ValueError, RecursionError):
                peek = json.loads(ln)
            break
    if not isinstance(peek, dict):
        return [f"· host repo: not readable ({peek_out[-200:].strip() or f'exit {peek_rc}'})"]

    inv, loose, loose_bytes, pairs = (peek.get(k) for k in ("inventory", "loose", "loose_bytes", "pairs"))
    names = peek.get("unpaired")
    unpaired = []
    if isinstance(names, list):
        unpaired = [n for n in names if isinstance(n, str) and n.endswith((".pack", ".idx"))]
    inventory_known = _peek_inventory_ok(inv) and not unpaired
    if inventory_known:
        packs = [*inv["packs"], *inv["apart"]]
        size = _size(sum(p[2] for p in packs))
        loose_shown = loose if _peek_size(loose) else "unknown"
        pairs_shown = len(pairs) if isinstance(pairs, list) else "unknown"
        lines = [f"· host repo: {len(packs)} pack(s), {size}, {loose_shown} loose, {pairs_shown} kept pair(s)"]
    else:
        lines = ["· host repo: not readable (pack inventory unavailable)"]
    free, fs_bytes = peek.get("free"), peek.get("fs_bytes")
    if _peek_size(free) and _peek_size(fs_bytes):
        lines.append(f"· host repo disk: free {_size(free)} of {_size(fs_bytes)} at objects/pack")
    lines.extend(_repo_record_lines(peek.get("record"), peek.get("skip")))

    version = _git_version(git_out or "")
    if not inventory_known or not (_peek_size(loose) and _peek_size(loose_bytes)):
        lines.append("· host repo threshold: unknown (pack inventory or loose object count unavailable)")
    else:
        reasons = []
        if len(inv["packs"]) > DOCTOR_PACK_THRESHOLD:
            reasons.append(f"more than {DOCTOR_PACK_THRESHOLD} packs eligible for a geometric roll")
        if _repack_plan(inv["packs"], loose, loose_bytes) == "size":
            reasons.append(f"geometric roll would exceed {_size(MAINTAIN_ROLL_MAX_BYTES)}")
        if reasons:
            lines.append(f"⚠ host repo above threshold ({len(packs)} packs, {size}): " + ", ".join(reasons))
            resolved_repo, lock = peek.get("repo"), peek.get("lock")
            if version is not None and version < MANUAL_REPACK_GIT:
                minimum = ".".join(map(str, MANUAL_REPACK_GIT))
                lines.append(f"· host repo manual repack needs git {minimum} or newer")
            elif all(_peek_text(p) and p.startswith("/") for p in (resolved_repo, lock)):
                command = shlex.join(["flock", lock, "git", "-C", resolved_repo, "repack", "-a", "-d",
                                      "--keep-unreachable", "--write-bitmap-index"])
                lines.append("· host repo manual repack (quiet window on the host as the lane user "
                             f"who owns the remote root): `{command}`")
            else:
                lines.append(f"· host repo manual repack needs resolved host paths for {repo!r}")

    for name in unpaired:
        tool = "git index-pack" if name.endswith(".pack") else "git fsck"
        lines.append(f"⚠ unpaired {name!r}: keep the file, run `{tool}` in a quiet window, "
                     "and ask before any removal")
    leftover = peek.get("leftover")
    if isinstance(leftover, dict):
        count, size_bytes = leftover.get("count"), leftover.get("bytes")
        if _peek_size(count) and count and _peek_size(size_bytes):
            lines.append(f"⚠ {count} leftover temp files ({_size(size_bytes)})")
    if version is not None and version < GEOMETRIC_GIT:
        shown = (git_out or "").split("git version", 1)[-1].strip().split()[0]
        lines.append(f"· host git {shown} has no repack --geometric: runs do not compact the host repo")
    age = peek.get("backoff_age")
    if type(age) in (int, float) and -(1 << 53) < age < PRUNE_AGE_S:
        until = _peek_time(time.time() - age + PRUNE_AGE_S)
        if until:
            lines.append(f"· host repo maintenance backs off until {until} (last attempt failed)")
    return lines


DEFAULT_MERGE_SUITE_TIMEOUT_S = 3600.0  # train.DEFAULT_SUITE_TIMEOUT: an omitted merge_suite_timeout (M4.2)


def _budget_lines(spec: dict, cfg: dict | None) -> list[tuple[bool | None, str]]:
    """Doctor's budget check (#497 point 1): the lane's own cap must fire before the
    caller's kill, and a suite budget must leave room for the reserve."""
    lines: list[tuple[bool | None, str]] = []
    suite = float((cfg or {}).get("merge_suite_timeout") or DEFAULT_MERGE_SUITE_TIMEOUT_S)
    timeout = spec.get("run_timeout")
    if timeout is None:
        lines.append((None, "hint: no `run_timeout` — a manual run outside a suite has no deadline"))
    elif float(timeout) >= suite - RESERVE_S:
        lines.append((False, f"run_timeout {float(timeout):g} s ≥ merge_suite_timeout {suite:g} s − the "
                             f"reserve {RESERVE_S:g} s: the lane's cap never fires before the suite's kill"))
    if suite <= RESERVE_S + 60:
        lines.append((None, f"hint: merge_suite_timeout {suite:g} s leaves no room after the lane's reserve "
                            f"({RESERVE_S:g} s) — every remote run of the suite ends 75 deadline"))
    return lines


def cmd_status(_args, settings: dict) -> int:
    for lane in settings["lanes"]:
        print(describe(settings["dir"], lane, settings))
    return 0


def cmd_doctor(args, settings: dict) -> int:
    """Check a remote lane's host before (and after) provisioning: read-only there. The
    project's preflights and `setup` need a checkout — the first real run checks them."""
    lane = args.lane
    spec = settings["lanes"][lane]
    if not spec.get("host"):
        print(f"{lane}: a local lane — nothing to check on a host")
        return 0
    host, rroot = spec["host"], spec["remote_root"]
    root = _root()
    failed = 0

    def line(ok: bool | None, text: str) -> None:
        nonlocal failed
        mark = {True: "✓", False: "✗", None: "·"}[ok]
        failed += ok is False
        print(f"{mark} {text}")

    def ssh(script: str) -> tuple[int, str]:
        try:
            r = subprocess.run([*_ssh_argv(), host, script], stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, errors="replace", timeout=CHECK_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 255, str(exc)
        return r.returncode, (r.stdout + r.stderr).strip()

    q = shlex.quote
    prefix = _probe_prefix(spec)

    def run(script: str) -> tuple[int, str]:  # as the run sees it: `host_env`, not the login (round 1 A2)
        return ssh(f"{prefix} sh -c {q(script)}")

    rc, out = ssh("true")
    line(rc == 0, f"ssh {host}" + ("" if rc == 0 else f" — {out[-200:]}"))
    if rc:
        return 1
    rc, out = ssh(f"git -C {q(rroot + '/repo.git')} rev-parse --is-bare-repository")
    bare = rc == 0 and out.strip() == "true"
    line(bare, f"bare repo {rroot}/repo.git" + ("" if bare else
         f" — missing or not bare: on the host, `git init --bare {rroot}/repo.git`"))
    for label, check in GENERIC_REQUIRE:
        rc, out = run(check)
        line(rc == 0, label + ("" if rc == 0 else f" — {out[-200:] or rc}"))
    for check in spec.get("require") or []:
        rc, _ = run(check)
        line(rc == 0, f"require `{check}`" + ("" if rc == 0 else f" — exited {rc}"))
    outputs = []
    for probe in _tool_probes(spec):
        rc, out = run(probe)
        outputs.append([probe, f"{rc}:{out}"])
        if rc == 255:  # ssh itself failed: no output of the host's tool, nothing to cache
            line(False, f"tool `{probe}` — ssh failed: {out[-200:]}")
        else:
            print(f"· tool `{probe}`: {out.splitlines()[0] if out else rc}")
    if bare:
        git_out = next((o.split(":", 1)[1] for p, o in outputs if p == "git --version" and o.startswith("0:")), None)
        rc, out = ssh(f"{prefix} {_here_python()} -c {q(_repo_peek())} {q(rroot)}")
        for text in _repo_lines(rc, out, f"{rroot}/repo.git", git_out):
            print(text)
    if spec.get("runner"):
        rc, me = ssh("id -u")
        want = int(me.strip()) if rc == 0 and me.strip().isdigit() else -1
        problem = _runner_uid_problem(spec, outputs, want)
        line(problem is None, f"runner `{shlex.join(spec['runner'])}`" + (f" — {problem}" if problem else
                                                                          " runs as the wrapper's uid"))
    for probe in spec.get("match_local") or []:
        rc, out = run(probe)
        here = _probe(probe)
        ok = rc == 0 and here.startswith("0:") and f"{rc}:{out}" == here
        line(ok, f"match_local `{probe}`" + ("" if ok else f" — host {rc}:{out!r}, gate host {here!r} "
                                             "(both must exit 0 with equal output)"))
    slots, resources = _slot_spec(settings, lane)
    line(None, f"holders: {slots} (default 1) — change slots or resources only after draining the lane")
    for slot in [None] if slots == 1 and resources is None else range(slots):  # as `hold` names them
        name = f"test-lane-{lane}.lock" if slot is None else f"test-lane-{lane}-slot-{slot}.lock"
        rc, out = ssh(f"{prefix} {_here_python()} -c {q(_PEEK)} {q(rroot + '/lanes/' + name)}")
        line(rc == 0, f"host lock of {lane}{'' if slot is None else f' slot {slot}'}: {out or rc}")
    rc, out = ssh(f"{prefix} {_here_python()} -c {q(_LEFTOVER_PEEK)} {q(rroot)}")
    live = [ln.split() for ln in out.splitlines() if len(ln.split()) == 2] if rc == 0 else []
    if live:
        line(False, f"{len(live)} leftover process(es) of earlier runs still alive on the host: "
                    + ", ".join(f"run {i} pid {p}" for i, p in live[:5]) + " — the next run kills them")
    rc, out = ssh(f"find {q(rroot + '/runs')} -mindepth 1 -maxdepth 1 -mmin +1440 2>/dev/null | wc -l")
    if rc == 0 and out.strip().isdigit() and int(out.strip()):
        print(f"· {out.strip()} run folder(s) older than 24 h on the host — the next run's prune removes "
              f"those whose wrapper is gone")
    if spec.get("busy_window"):
        rc, now = ssh("date +%H:%M")
        bw = spec["busy_window"]
        inside = rc == 0 and in_busy_window(spec, now.strip())
        print(f"· busy window {bw['from']}–{bw['to']} ({bw['policy']}), host clock {now.strip() or '?'}"
              + (" — inside now" if inside else ""))
    if root is not None:
        _data, problem = _config_state(root)
        line(problem is None, f"{testing_config.CONFIG} is HEAD's" + (f" — {problem}; commit it" if problem
                                                                      else ""))
        base = _default_branch(root)
        print(f"· origin/{base[0]} is sent with every run" if base else
              "· no local origin/<default>: runs have none either")
        try:
            cfg = testing_config.load(root)
        except testing_config.ConfigError:
            cfg = None
        if cfg and cfg.get("lane_dir") and not Path(cfg["lane_dir"]).expanduser().is_absolute():
            line(None, "lane_dir is relative — a train and a push in other checkouts queue in different directories")
        for rel in spec.get("artifacts") or []:
            try:
                listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", rel], capture_output=True,
                                        timeout=CHECK_TIMEOUT_S)
                # the path itself tracked (a tracked placeholder inside a directory is no
                # conflict: `run` brings back only what the run wrote, and refuses a tracked file)
                tracked = listed.returncode != 0 or rel.rstrip("/").encode() in listed.stdout.split(b"\0")
            except (OSError, subprocess.TimeoutExpired):
                tracked = True
            # `out/` in .gitignore matches the directory only (a fresh checkout has none yet);
            # `out/*` matches what lands inside it
            base = rel.rstrip("/")
            ignored = any(_git_rc(root, "check-ignore", "-q", "--no-index", "--", r) == 0
                          for r in (base, base + "/", base + "/.lane-doctor-probe"))
            line(not tracked and ignored, f"artifact {rel}" + ("" if not tracked and ignored else
                 " — must be untracked and git-ignored here"))
        if cfg and cfg.get("merge_suite") and "lane.py run" in cfg["merge_suite"]:
            print(f"⚠ merge_suite wraps `lane.py run` itself: state the suite writes outside the clone "
                  f"(markers, stores under $HOME) stays on the host — route each stage's heavy command "
                  f"(`lane.py run --lane {lane}` inside the stage's recipe)")
        for ok, text in _budget_lines(spec, cfg):
            if ok is False:
                line(ok, text)
            else:
                print(f"· {text}")
        rec = _ledger_read(ledger_path(root, lane) or Path("/nonexistent"))
        owed = rec.get("owed") or [] if rec.get("host") == host else []
        if owed:
            print(f"· {len(owed)} owed clean-up(s) on the host — the next run retries {OWED_SEND_MAX} at a time"
                  + (f"; {len(owed) - OWED_SEND_MAX} wait their turn or the 24-hour prune"
                     if len(owed) > OWED_SEND_MAX else ""))
        narrowed = [e for e in (cfg or {}).get("red_ids") or [] if e.get("narrow")]
        if narrowed and not any(e.get("lane") == lane for e in narrowed):
            units = ", ".join(e.get("stage") or e.get("stack") or "?" for e in narrowed if not e.get("lane"))
            print(f"· hint: no narrowed red_ids entry names `\"lane\": \"{lane}\"` — set it on the entry of each "
                  f"stage that runs on this host ({units or 'none without a lane'}), or its heal is not bound "
                  f"to this host")
        if "PROCESS_TEST_WORKERS" not in (spec.get("env") or []):
            print("· hint: PROCESS_TEST_WORKERS is not in `env` — a repeat's halved worker count stays here")
        if failed == 0:
            fp = fingerprint(profile(spec), outputs)
            try:
                with _locked_cache(root, lane):
                    if not _write_cache(root, lane, spec, fp, outputs):
                        raise OSError("Git cannot name the common directory")
            except OSError as exc:
                line(False, f"fingerprint not cached: {exc}")
            else:
                line(None, f"fingerprint {fp} cached")
    print("· preflights and setup need a checkout: checked at the first run")
    return 1 if failed else 0


def _positive_timeout(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        seconds = 0.0
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("expected positive finite seconds")
    return seconds


def main(argv: list[str]) -> int:
    try:
        settings = config()
    except testing_config.ConfigError as exc:
        print(f"lane: {exc}", file=sys.stderr)
        return 2
    names = list(settings["lanes"])
    p = argparse.ArgumentParser(prog="lane.py", description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="hold a lane while CMD runs")
    run.add_argument("--lane", choices=names, default=names[0])
    run.add_argument("--wait", type=float, default=None, help="seconds to queue (default: the lane's)")
    run.add_argument("--timeout", type=_positive_timeout, metavar="SECONDS",
                     help="run budget from remote host start (overrides the lane's run_timeout)")
    run.add_argument("--label", default="")
    run.add_argument("--no-nice", action="store_true", help="do not nice the command")
    run.add_argument("--expect-head", metavar="OID", help="require the caller's checkout to match this commit")
    run.add_argument("--no-install", action="store_true", help="verify the remote result without installing it")
    run.add_argument("cmd", nargs=argparse.REMAINDER)
    run.set_defaults(func=cmd_run)
    wait = sub.add_parser("wait", help="block until the lane is free, run nothing")
    wait.add_argument("--lane", choices=names, default=names[0])
    wait.add_argument("--wait", type=float, default=None)
    wait.add_argument("--quiet", action="store_true")
    wait.set_defaults(func=cmd_wait)
    run.add_argument("--remote-dir", default=None, help=argparse.SUPPRESS)  # the host's side
    run.add_argument("--out", default=None, metavar="REL",
                     help="a per-run output directory, relative to the checkout root: cleared first, "
                          "$PROCESS_LANE_OUT for the command, REL/.lane.json after a measured run")
    run.add_argument("--t0", type=float, default=None, help=argparse.SUPPRESS)
    run.add_argument("--deadline-epoch", type=float, default=None, help=argparse.SUPPRESS)
    status = sub.add_parser("status", help="who holds which lane")
    status.set_defaults(func=cmd_status)
    doctor = sub.add_parser("doctor", help="check a remote lane's host (read-only there)")
    doctor.add_argument("--lane", choices=names, default=names[0])
    doctor.set_defaults(func=cmd_doctor)
    args = p.parse_args(argv)
    return args.func(args, settings)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
