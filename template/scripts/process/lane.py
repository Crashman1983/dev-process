#!/usr/bin/env python3
"""Test lanes: one visible, bounded queue per host — instead of agents in
parallel worktrees thrashing one CPU, or one agent sitting blind in an hour's
wait (`docs/process/testing.md`, "Test lanes are a shared resource").

    lane.py run [--lane NAME] [--wait SECONDS] [--label TEXT] [--no-nice] -- CMD...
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
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as _dt
import hashlib
import io
import json
import os
import re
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


class LaneBusy(RuntimeError):
    """The wait budget ran out; nothing ran. `str()` names the holder."""


def _git(root: Path | None, *args: str) -> str:
    try:
        r = subprocess.run(["git", *(["-C", str(root)] if root else []), *args],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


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
    return (f"held by pid {h.get('pid') or '?'} — {h.get('label') or 'unlabelled'} "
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
    for i in range(slots):
        h = holder(where, lane, slot=i)
        tag = f"slot {i}" + (f" ({resources[i]})" if resources and i < len(resources) else "")
        if h is None:
            parts.append(f"{tag}: free")
        else:
            busy += 1
            parts.append(f"{tag}: {_format_holder(h)}")
    if busy == 0:
        return f"{lane}: free ({slots} slots)"
    return f"{lane}: {busy}/{slots} slots busy — " + "; ".join(parts)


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
                  slot: int | None = None, resource: str | None = None) -> None:
    _lock, status = _slot_paths(where, lane, slot)
    record: dict = {"lane": lane, "label": label, "pid": os.getpid(), "started": time.time(),
                    "cwd": os.getcwd(), "branch": _git(None, "rev-parse", "--abbrev-ref", "HEAD")}
    if slot is not None:
        record["slot"] = slot
    if resource is not None:
        record["resource"] = resource
    process_git.atomic_write_json(status, record, indent=None, trailing_newline=False)


@contextlib.contextmanager
def hold(lane: str, *, wait: float | None = None, label: str = "", quiet: bool = False,
         settings: dict | None = None):
    """Hold `lane` (or one free slot of a multi-slot lane) for the body: wait up to
    `wait` seconds (the lane's own budget by default), raise LaneBusy past it — and
    write nothing: a caller that stops then calls `give_up`. A hold of a lane this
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
                    raise LaneBusy(describe(where, lane, settings))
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
                    raise LaneBusy(describe(where, lane, settings))
                if not quiet and now - last_note >= NOTE_EVERY_S:
                    print(f"… lane {describe(where, lane, settings)} — waiting, "
                          f"{int(deadline - now) // 60} min budget left", file=sys.stderr, flush=True)
                    last_note = now
                time.sleep(min(POLL_S, max(0.05, deadline - now)))

        chosen_resource = (resources[chosen_slot]
                           if (resources is not None and chosen_slot is not None and chosen_slot < len(resources))
                           else None)
        _write_status(where, lane, label or "lane hold", slot=chosen_slot, resource=chosen_resource)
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
PROFILE_KEYS = ("require", "tools", "match_local", "setup")


def remote_spec(settings: dict, lane: str) -> dict | None:
    """The lane's spec when `lane.py run` on it goes to a host; None for a local lane and
    on the host itself (`PROCESS_LANE_HERE`, the recursion guard)."""
    spec = settings["lanes"].get(lane) or {}
    return spec if spec.get("host") and not os.environ.get(HERE_ENV) else None


def profile(spec: dict) -> str:
    """sha256 of the lane's host profile texts — `certificate.lane_suffix` computes the
    same from the same `_lanes` output (plan A1)."""
    body = json.dumps({k: list(spec.get(k) or []) for k in PROFILE_KEYS}, sort_keys=True)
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


def _write_cache(root: Path, lane: str, spec: dict, fp: str, outputs: list) -> None:
    path = cache_path(root, lane)
    if path is None:
        return
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        process_git.atomic_write_json(path, {"host": spec["host"], "remote_root": spec["remote_root"],
                                             "profile": profile(spec), "fp": fp, "tools": outputs,
                                             "time": time.time()})


def evidence_suffix(root: Path) -> str | None:
    """What every reuse key appends (certificates, the train's memo, pre-push stamps):
    "" without a remote lane or on a HERE run; else `\\nlanes=` and the sorted
    `<lane>@<host>:<fp>` joined by spaces; None when a remote lane's fingerprint is
    unknown (no cache, or one of another host, root or profile) — nothing is reused or
    written then. `certificate.lane_suffix` must return the identical string (plan A1)."""
    if os.environ.get(HERE_ENV):
        return ""
    try:
        cfg = testing_config.load(root)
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


# The one process a remote run's wrapper is waiting for (a check, a preflight, `setup`,
# the command): its stdin watcher kills that process's group when the caller goes away,
# and only then exits and frees the host's lock. `gone`: no new process starts after.
_LIVE: dict = {"lock": threading.Lock(), "gone": False, "proc": None}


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
    kw: dict = {"start_new_session": True} if os.name != "nt" else {}
    with _LIVE["lock"]:
        if _LIVE["gone"]:
            os._exit(EX_TEMPFAIL)  # the watcher is ending this process; start nothing
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, **kw)
        _LIVE["proc"] = proc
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
        if os.name != "nt" and hasattr(os, "killpg"):
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)  # the group's leftovers, after the leader
        end = time.monotonic() + DRAIN_S
        for t in pumps:
            t.join(max(0.0, end - time.monotonic()))
        for stream in (proc.stdout, proc.stderr):
            if not any(t.is_alive() for t in pumps):
                with contextlib.suppress(OSError):
                    stream.close()
        with _LIVE["lock"]:
            _LIVE["proc"] = None
    if timed_out:
        return 124, f"timed out after {timeout:g} s"
    return proc.returncode, (_text(sinks[0]) + _text(sinks[1])).strip()


def _sh(cmd: str, *, cwd: Path | None = None, timeout: float = CHECK_TIMEOUT_S) -> tuple[int, str]:
    try:
        return _spawn(["sh", "-c", cmd], cwd=cwd, timeout=timeout, capture=True)
    except OSError as exc:
        return 127, str(exc)


def _probe(cmd: str) -> str:
    rc, out = _sh(cmd)
    return f"{rc}:{out}"


def _dirty(root: Path) -> str | None:
    """Why `root` is no clean image of HEAD (untracked files reported whatever the git
    configuration says), None when clean."""
    try:
        r = subprocess.run(["git", "-C", str(root), "--no-optional-locks", "status", "--porcelain", "-z",
                            "--untracked-files=normal"], capture_output=True, timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"git status failed ({exc})"
    if r.returncode != 0:
        return f"git status failed ({r.stderr.decode(errors='replace').strip()})"
    entries = [e[3:] for e in r.stdout.decode("utf-8", "replace").split("\0") if e]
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


def _remote_abort(lane: str, host: str, reason: str, settings: dict) -> int:
    """Nothing was measured: the train reads it aborted (its own lane directory in the
    line), every caller sees 75 — never a green, never red."""
    text = f"{lane}: remote {host} {reason}"
    give_up(lane, text, settings=settings)
    print(f"✗ lane {text} — nothing measured (not a test result)", file=sys.stderr, flush=True)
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


def _verify(work: Path, run_id: str) -> tuple[dict | None, str | None]:
    """The fetched run, checked before anything is installed or cleaned up: this run's
    report, and exactly the files its manifest names, byte for byte. (report, None),
    or (None, why it is not measured)."""
    try:
        report = json.loads((work / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = None
    if not isinstance(report, dict):
        return None, "lost at run: no report"
    if report.get("id") != run_id:
        return None, "not measured: the report is not this run's"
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
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              timeout=CHECK_TIMEOUT_S).returncode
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


def _install(root: Path, spec: dict, cfg: dict | None, got: Path, heal: str | None = None) -> str | None:
    """Install what the run brought back — all or nothing. Every file is checked first
    (declared; untracked and git-ignored here; no symlink on its way; git-dir files
    only `merge-suite/stages` and `merge-suite/*.time`), then staged next to its
    destination, then put in place with `os.replace` — a failure there rolls back what
    was replaced. The stages file is a union, under a lock. Any OSError: the problem."""
    try:
        return _install_all(root, spec, cfg, got, heal)
    except (OSError, ValueError) as exc:  # ValueError: a stages file that is no text (CR2 N8)
        return f"install failed ({exc})"


def _install_all(root: Path, spec: dict, cfg: dict | None, got: Path, heal: str | None = None) -> str | None:
    declared = _declared(spec, cfg)
    art, gitdir = got / "art", got / "gitdir"
    files = sorted(p for p in art.rglob("*") if p.is_file() or p.is_symlink()) if art.is_dir() else []
    plan: list[tuple[Path, Path]] = []
    for p in files:
        rel = p.relative_to(art).as_posix()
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
    if not plan and not marks:
        return None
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
    return None


def _refuse_abs(root: Path, cmd: list[str]) -> str | None:
    """A word of `cmd` (or the value of a `--flag=value`) that names this checkout by
    absolute path, also through a symlink: the host has another checkout."""
    roots = {str(root), os.path.realpath(root)}
    for a in cmd:
        for v in (a, a.split("=", 1)[1] if "=" in a else ""):
            if not os.path.isabs(v):
                continue
            for cand in (v, os.path.realpath(v)):
                if any(cand == r or cand.startswith(r.rstrip(os.sep) + os.sep) for r in roots):
                    return a
    return None


def _config_state(root: Path) -> tuple[bytes | None, str | None]:
    """(the local `testing.local.json` bytes or None, why the host would not read exactly
    them — or None). CR1 refute 1: an untracked, excluded or skip-worktree copy is not
    what the host's checkout holds; every reader there but `lane.py` would select from
    another policy. A read error is a problem too (fails closed)."""
    path = root / testing_config.CONFIG
    head = _git(root, "rev-parse", "--verify", "-q", f"HEAD:{testing_config.CONFIG}")
    try:
        data = path.read_bytes() if path.exists() else None
    except OSError as exc:
        return None, f"cannot read {testing_config.CONFIG} ({exc})"
    if data is None:
        return None, (f"{testing_config.CONFIG} is missing here but in HEAD" if head else None)
    if not head:
        return data, f"{testing_config.CONFIG} is not committed — the host's checkout would have none"
    try:
        here = subprocess.run(["git", "-C", str(root), "hash-object", f"--path={testing_config.CONFIG}",
                               "--stdin"], input=data, capture_output=True, timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return data, f"git hash-object failed ({exc})"
    if here.returncode != 0 or here.stdout.decode().strip() != head:
        return data, f"{testing_config.CONFIG} differs from HEAD — the host would test another policy"
    return data, None


def _policy_config(root: Path, lane: str, host: str, settings: dict) -> tuple[dict, dict | None] | int:
    """The test configuration the host's checkout will read, raw and parsed — or 75
    (`_config_state`'s problem, or a parse error: fails closed)."""
    data, problem = _config_state(root)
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


def _heal_env(root: Path, heal: dict | None) -> dict:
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
        rest = [p for p in (os.environ.get("PYTHONPATH") or "").split(os.pathsep)
                if p and p != heal.get("plugin_local")]
        env["PYTHONPATH"] = os.pathsep.join([str(plugin), *rest])
        env["PROCESS_HEAL_BASE"] = str(root)  # each run has its own clone: keys relative to it
    return env


def _run_remote(args, settings: dict, cmd: list[str], spec: dict, deadline: float, wait: float) -> int:
    """The caller's side of a remote run, inside its local hold: push, one streaming ssh
    session, a verified fetch, then the host's cleanup. Returns the command's exit when
    measured, else 75 (`_remote_abort`), or 128+N when a signal N cancelled it."""
    lane, host, rroot = args.lane, spec["host"], spec["remote_root"]
    root = _root()
    if root is None:
        print("lane: a remote lane runs from inside a git checkout", file=sys.stderr)
        return 2
    bad = _refuse_abs(root, cmd)
    if bad is not None:
        print(f"lane: {bad} is a local absolute path — the host has another checkout; "
              f"pass it relative to the working directory", file=sys.stderr)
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
    sha = _git(root, "rev-parse", "--verify", "HEAD")
    tree = _git(root, "rev-parse", "--verify", "HEAD^{tree}")
    if not sha or not tree:
        return _remote_abort(lane, host, "refused: git cannot name HEAD", settings)
    got_cfg = _policy_config(root, lane, host, settings)
    if isinstance(got_cfg, int):
        return got_cfg
    raw_cfg, cfg = got_cfg
    if ((cfg or {}).get("lanes") or {}).get(lane) != spec:
        # the spec was read before the local wait; the checkout's configuration moved on
        return _remote_abort(lane, host, f"refused: lane {lane} changed while queued — run it again", settings)
    base = _default_branch(root)
    if base is None:
        print("lane: no local origin/<default> — the host's run has none either", file=sys.stderr)
    probes = {p: _probe(p) for p in spec.get("match_local") or []}
    for p, out in probes.items():
        if not out.startswith("0:"):
            return _remote_abort(lane, host, f"refused: match_local `{p}` fails here ({out[:200]!r}) — "
                                 "a probe that fails proves no match", settings)
    heal = _heal_policy(root)
    if isinstance(heal, str):
        return _remote_abort(lane, host, f"refused: {heal}", settings)
    run_id = _run_id(root)
    policy = {"v": 1, "id": run_id, "lane": lane, "sha": sha, "tree": tree, "config": raw_cfg,
              "match_local": probes,
              "env": {n: os.environ[n] for n in spec.get("env") or [] if n in os.environ}, "heal": heal}
    url = f"{host}:{rroot}/repo.git"
    refs = [f"{sha}:refs/lane/{run_id}/head"] + ([f"{base[1]}:refs/lane/{run_id}/base"] if base else [])
    push_env = {**os.environ, "GIT_SSH_COMMAND": os.environ.get(SSH_ENV) or DEFAULT_SSH}
    push_timeout = PUSH_TIMEOUT_S
    if wait > 0:  # one deadline (R2 #8); an explicit --wait 0 is try-once and keeps the fixed cap
        rem = deadline - time.monotonic()
        if rem <= 0:
            return _remote_abort(lane, host, "busy: the wait budget was spent queueing here", settings)
        push_timeout = min(PUSH_TIMEOUT_S, rem)
    try:
        pushed = subprocess.run(["git", "-C", str(root), "push", "-q", "--no-verify", url, *refs],
                                env=push_env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                errors="replace", timeout=push_timeout)
        push_problem = None if pushed.returncode == 0 else (pushed.stderr.strip().splitlines() or ["?"])[-1]
    except (OSError, subprocess.TimeoutExpired) as exc:
        push_problem = str(exc)
    if push_problem:
        return _remote_abort(lane, host, f"lost at push: {push_problem}", settings)
    remaining = max(0.0, deadline - time.monotonic())
    if wait > 0 and remaining <= 0:
        # the pushed refs go with the host's prune (they carry the run's time)
        return _remote_abort(lane, host, "busy: the wait budget ran out during the push", settings)
    q = shlex.quote
    rdir, clone = f"{rroot}/runs/{run_id}.lane", f"{rroot}/runs/{run_id}"
    blob = base64.b64encode(json.dumps(policy).encode("utf-8")).decode("ascii")
    label = args.label or " ".join(cmd)[:80]
    script = "; ".join([
        "set -e", f"cd {q(rroot)}", f"mkdir -p {q(rdir)}/art {q(rdir)}/gitdir",
        f"printf %s {q(blob)} | base64 -d > {q(rdir)}/policy.json",
        f"git clone -q --shared --no-checkout repo.git {q(clone)} 2>/dev/null",
        f"cd {q(clone)}",
        *([f"git update-ref {q('refs/remotes/origin/' + base[0])} {base[1]}"] if base else []),
        f"git -c advice.detachedHead=false checkout -q --detach {sha}",
        f"cd {q(rel)}",
        "exec env -u PROCESS_SUITE_ABORT -u PROCESS_LANE_HELD "
        f"{HERE_ENV}=1 {DIR_ENV}={q(rroot + '/lanes')} {POLICY_ENV}={q(rdir + '/policy.json')} "
        f"python3 {q(clone + '/scripts/process/lane.py')} run --remote-dir={q(rdir)} --lane={q(lane)} "
        f"--wait={remaining:.3f} --label={q(label)}" + (" --no-nice" if args.no_nice else "")
        + f" -- {' '.join(q(a) for a in cmd)}",
    ])
    try:
        proc = subprocess.Popen([*_ssh_argv(), host, script], stdin=subprocess.PIPE, start_new_session=True)
    except OSError as exc:  # e.g. E2BIG: the policy rides in one argument (128 KiB on Linux)
        return _remote_abort(lane, host, f"lost at run: ssh cannot start ({exc})", settings)
    stopped: list[int] = []

    def _stop(signum, _frame):
        stopped.append(signum)
        with contextlib.suppress(OSError):
            proc.stdin.close()  # the host sees EOF: its wrapper kills the run and frees its lock
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGTERM)

    sigs = [s for s in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None)) if s is not None]
    previous = {s: signal.signal(s, _stop) for s in sigs}
    try:
        proc.wait()
    finally:
        with contextlib.suppress(OSError):
            proc.stdin.close()
        for s, handler in previous.items():
            signal.signal(s, handler)
    if stopped:
        # cancelled: no fetch — the host's wrapper is still stopping; its prune cleans up
        return 128 + stopped[0]
    fetch = (f"cd {q(rdir)} || exit 3; test -f report.json || exit 3; "
             "exec tar -czf - report.json art gitdir")
    try:
        fetched = subprocess.run([*_ssh_argv(), host, fetch], stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=FETCH_TIMEOUT_S)
        fetch_rc, data = fetched.returncode, fetched.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        fetch_rc, data = -1, str(exc).encode()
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
        report, problem = _verify(work, run_id)
        if problem:
            return _remote_abort(lane, host, problem, settings)
        verified = True  # the host's copy goes once this is settled (kept when the install fails)
        state = report.get("state")
        if state == "busy":
            give_up(lane, f"{lane}: remote {host} {report.get('holder') or 'busy'}", settings=settings)
            print(f"✗ lane {lane}: remote {host} {report.get('holder') or 'busy'} — nothing ran",
                  file=sys.stderr, flush=True)
            return EX_TEMPFAIL
        if state == "env":
            return _remote_abort(lane, host, f"env: {report.get('reason')}", settings)
        fp = report.get("fp")
        if isinstance(fp, str) and fp:
            print(f"lane: remote {host} lane={lane} fp={fp} id={run_id} "
                  f"busy_window={1 if report.get('busy_window') else 0}", file=sys.stderr, flush=True)
        if state != "ran" or type(report.get("exit")) is not int or not (isinstance(fp, str) and fp):
            return _remote_abort(lane, host, f"not measured: {report.get('reason') or state}", settings)
        problem = _install(root, spec, cfg, work, (policy.get("heal") or {}).get("dir"))
        if problem:
            verified = False  # nothing installed: the host keeps the run's files for a day
            return _remote_abort(lane, host, f"not measured: {problem}", settings)
        _write_cache(root, lane, spec, fp, report.get("tools") or [])
        return report["exit"]
    except OSError as exc:
        verified = False
        return _remote_abort(lane, host, f"not measured: {exc}", settings)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if verified:
            _cleanup(host, rroot, run_id)


def _cleanup(host: str, rroot: str, run_id: str) -> None:
    """Remove a fetched run's clone, control files and refs on the host. Best effort: a
    failure changes no outcome (the host's prune removes what is left after a day)."""
    q = shlex.quote
    script = "; ".join([f"cd {q(rroot)}",
                        f"rm -rf {q(f'runs/{run_id}')} {q(f'runs/{run_id}.lane')} >/dev/null 2>&1 || true",
                        *[f"git -C repo.git update-ref -d refs/lane/{run_id}/{r} >/dev/null 2>&1 || true"
                          for r in ("head", "base")]])
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run([*_ssh_argv(), host, script], stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=CHECK_TIMEOUT_S)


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
                    subprocess.run(["git", "-C", str(runs.parent / "repo.git"), "update-ref", "-d",
                                    f"refs/lane/{run_id}/{r}"], capture_output=True)
    _prune_refs(runs, now)


def _prune_refs(runs: Path, now: float) -> None:
    """Refs of runs that never got a run directory (lost at or right after the push):
    older than a day by the time in their id, and no `<id>.lane` beside them."""
    repo = runs.parent / "repo.git"
    try:
        r = subprocess.run(["git", "-C", str(repo), "for-each-ref", "--format=%(refname)", "refs/lane/"],
                           capture_output=True, text=True, timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return
    for ref in r.stdout.split():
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
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["git", "-C", str(repo), "update-ref", "-d", ref], capture_output=True,
                           timeout=CHECK_TIMEOUT_S)


def _host_checks(root: Path, spec: dict, cfg: dict | None, policy: dict) -> str | None:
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
                rc, _ = _spawn(argv, cwd=root, timeout=cfg.get("preflight_timeout", 600.0))
            except OSError as exc:
                return f"{what} {shlex.join(argv)} cannot run ({exc})"
            if rc:
                return f"{what} {shlex.join(argv)} exited {rc}"
    if spec.get("setup"):
        try:
            rc, _ = _spawn(spec["setup"], cwd=root, timeout=SETUP_TIMEOUT_S)
        except OSError as exc:
            return f"setup {shlex.join(spec['setup'])} cannot run ({exc})"
        if rc:
            return f"setup {shlex.join(spec['setup'])} exited {rc}"
    return None


def _tools(spec: dict) -> tuple[str, list]:
    outputs = [[p, _probe(p)] for p in (*IMPLICIT_TOOLS, *(spec.get("tools") or []))]
    return fingerprint(profile(spec), outputs), outputs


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
    window that sweeps in the checkout's own files)."""
    for p, name in _candidates(root, spec, cfg, heal).items():
        if p in before and before[p] == _stat_key(p):
            continue
        dest = rdir / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)


def _here_remote(args, settings: dict, cmd: list[str]) -> int:
    """The host's side (`--remote-dir`): watch the caller's connection, take this host's
    lock, check the profile and the environment, run, measure again, report."""
    rdir = Path(args.remote_dir)
    policy = json.loads((rdir / "policy.json").read_text(encoding="utf-8"))
    run_id = policy["id"]

    def report(**fields) -> None:
        process_git.atomic_write_json(rdir / "report.json", {"id": run_id, **fields})

    def _watch():
        with contextlib.suppress(OSError):
            while os.read(0, 65536):
                pass
        # the caller is gone (cut off, killed, interrupted): kill whatever runs (a check,
        # setup, the command) with its group, then exit — only then is the lock free
        with _LIVE["lock"]:
            _LIVE["gone"] = True
            if _LIVE["proc"] is not None:
                process_git.kill_process_group(_LIVE["proc"], grace_s=2.0)
            os._exit(EX_TEMPFAIL)

    threading.Thread(target=_watch, daemon=True).start()
    fcntl = _fcntl()
    alive = open(rdir / "alive", "a+")  # noqa: SIM115 — held for the process's life
    if fcntl is not None:
        fcntl.flock(alive.fileno(), fcntl.LOCK_EX)
    _prune(rdir.parent, run_id)
    lane = args.lane
    spec = settings["lanes"][lane]
    try:
        cfg = testing_config.parse(policy.get("config") or {})
    except testing_config.ConfigError as exc:
        report(state="env", reason=f"the caller's test policy: {exc}")
        return EX_TEMPFAIL
    root = _root()
    try:
        with hold(lane, wait=args.wait, label=args.label or " ".join(cmd)[:80], settings=settings):
            if root is None:
                report(state="notmeasured", reason="no checkout")
                return EX_TEMPFAIL
            problem = _measure(root, policy["sha"], policy["tree"])
            if problem:
                report(state="notmeasured", reason=f"before the run: {problem}")
                return EX_TEMPFAIL
            window = in_busy_window(spec)
            if window and spec["busy_window"]["policy"] == "defer":
                report(state="busy", holder=f"busy window until {spec['busy_window']['to']}")
                return EX_TEMPFAIL
            if window:
                print(f"lane: {lane} runs in the host's busy window "
                      f"({spec['busy_window']['from']}–{spec['busy_window']['to']}) — slower, not wrong",
                      file=sys.stderr, flush=True)
            os.environ.update(policy.get("env") or {})
            problem = _host_checks(root, spec, cfg, policy)
            if problem:
                report(state="env", reason=problem)
                return EX_TEMPFAIL
            fp, outputs = _tools(spec)
            import certificate  # noqa: PLC0415 — the one owner of the environment rules; host side only
            problem = certificate.noop_problem() or certificate.env_problem(cfg["certificate_env"])
            if problem:
                report(state="env", reason=f"the host's environment: {problem}")
                return EX_TEMPFAIL
            heal = policy.get("heal") or None
            heal_dir = (heal or {}).get("dir")
            try:
                heal_env = _heal_env(root, heal)
            except OSError as exc:
                report(state="env", reason=f"the heal folder: {exc}")
                return EX_TEMPFAIL
            before = _snapshot(root, spec, cfg, heal_dir)
            # the command's own lane calls read their checkout's configuration (it equals the
            # policy: the caller refuses any other), never this run's policy file
            env = {**{k: v for k, v in os.environ.items() if k != POLICY_ENV}, **heal_env}
            try:
                rc, _ = _spawn(cmd if args.no_nice else niced(settings, lane, cmd), env=env)
            except OSError as exc:
                report(state="env", reason=f"cannot start {shlex.join(cmd)} ({exc})")
                return EX_TEMPFAIL
            problem = _measure(root, policy["sha"], policy["tree"])
            fp_after, _ = _tools(spec)
            if not problem and fp_after != fp:
                problem = f"the host's tools changed during the run ({fp} → {fp_after})"
            if problem:
                report(state="notmeasured", reason=f"after the run: {problem}", fp=fp, busy_window=window)
                return EX_TEMPFAIL
            _collect(root, spec, cfg, rdir, before, heal_dir)
            report(state="ran", exit=rc, fp=fp, tools=outputs, busy_window=window, manifest=_manifest(rdir))
            return rc
    except LaneBusy as busy:
        report(state="busy", holder=str(busy).removeprefix(f"{lane}: "))
        return EX_TEMPFAIL


def cmd_run(args, settings: dict) -> int:
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        print("lane: nothing to run (give the command after --)", file=sys.stderr)
        return 2
    wait = settings["lanes"][args.lane]["wait"] if args.wait is None else args.wait
    if getattr(args, "remote_dir", None):
        return _here_remote(args, settings, cmd)
    spec = remote_spec(settings, args.lane)
    deadline = time.monotonic() + wait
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
        with hold(args.lane, wait=wait, label=args.label or " ".join(cmd)[:80], settings=settings):
            if spec is not None:
                # remote even under a pass-through hold: the host's lock is the heavy run's queue
                return _run_remote(args, settings, cmd, spec, deadline, wait)
            for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None)):
                if sig is not None:
                    signal.signal(sig, _forward)
            popen_kw = {"start_new_session": True} if os.name != "nt" else {}
            proc = subprocess.Popen(argv, **popen_kw)
            try:
                return proc.wait()
            except BaseException:
                process_git.kill_process_group(proc, grace_s=1.0)
                raise
    except LaneBusy as busy:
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


def cmd_status(_args, settings: dict) -> int:
    for lane in settings["lanes"]:
        print(describe(settings["dir"], lane, settings))
    return 0


def _retry_on_lane(retry: list[str], lane: str) -> bool:
    """Whether a `red_ids` retry argv runs `lane.py run --lane <lane> …` — parsed, not
    any argv that mentions lane.py."""
    for i, word in enumerate(retry):
        if Path(word).name != "lane.py" or retry[i + 1:i + 2] != ["run"]:
            continue
        rest = retry[i + 2:]
        for j, opt in enumerate(rest):
            if opt == "--":
                break
            if opt == "--lane":
                return rest[j + 1:j + 2] == [lane]
            if opt.startswith("--lane="):
                return opt.removeprefix("--lane=") == lane
        return False
    return False


_PEEK = ("import fcntl,os,sys\n"
         "p=sys.argv[1]\n"
         "try: fd=os.open(p,os.O_RDONLY)\n"
         "except FileNotFoundError: print('free'); sys.exit(0)\n"
         "try: fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB); print('free')\n"
         "except BlockingIOError: print('held')\n")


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
    rc, out = ssh("true")
    line(rc == 0, f"ssh {host}" + ("" if rc == 0 else f" — {out[-200:]}"))
    if rc:
        return 1
    rc, out = ssh(f"git -C {q(rroot + '/repo.git')} rev-parse --is-bare-repository")
    bare = rc == 0 and out.strip() == "true"
    line(bare, f"bare repo {rroot}/repo.git" + ("" if bare else
         f" — missing or not bare: on the host, `git init --bare {rroot}/repo.git`"))
    for label, check in GENERIC_REQUIRE:
        rc, out = ssh(check)
        line(rc == 0, label + ("" if rc == 0 else f" — {out[-200:] or rc}"))
    for check in spec.get("require") or []:
        rc, _ = ssh(check)
        line(rc == 0, f"require `{check}`" + ("" if rc == 0 else f" — exited {rc}"))
    outputs = []
    for probe in (*IMPLICIT_TOOLS, *(spec.get("tools") or [])):
        rc, out = ssh(probe)
        outputs.append([probe, f"{rc}:{out}"])
        if rc == 255:  # ssh itself failed: no output of the host's tool, nothing to cache
            line(False, f"tool `{probe}` — ssh failed: {out[-200:]}")
        else:
            print(f"· tool `{probe}`: {out.splitlines()[0] if out else rc}")
    for probe in spec.get("match_local") or []:
        rc, out = ssh(probe)
        here = _probe(probe)
        ok = rc == 0 and here.startswith("0:") and f"{rc}:{out}" == here
        line(ok, f"match_local `{probe}`" + ("" if ok else f" — host {rc}:{out!r}, gate host {here!r} "
                                             "(both must exit 0 with equal output)"))
    slots, resources = _slot_spec(settings, lane)
    for slot in [None] if slots == 1 and resources is None else range(slots):  # as `hold` names them
        name = f"test-lane-{lane}.lock" if slot is None else f"test-lane-{lane}-slot-{slot}.lock"
        rc, out = ssh(f"python3 -c {q(_PEEK)} {q(rroot + '/lanes/' + name)}")
        line(rc == 0, f"host lock of {lane}{'' if slot is None else f' slot {slot}'}: {out or rc}")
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
        if cfg and cfg.get("merge_suite") and "lane.py run" not in cfg["merge_suite"]:
            print("· hint: merge_suite does not mention `lane.py run` — only commands that run "
                  "through it go to the host")
        for entry in (cfg or {}).get("red_ids") or []:
            retry = entry.get("retry")
            if retry and not _retry_on_lane(retry, lane):
                print(f"· hint: red_ids retry {shlex.join(retry)} does not run through `lane.py run --lane {lane}` — "
                      f"a heal would run on another host than the first run")
        if "PROCESS_TEST_WORKERS" not in (spec.get("env") or []):
            print("· hint: PROCESS_TEST_WORKERS is not in `env` — a repeat's halved worker count stays here")
        if failed == 0:
            fp = fingerprint(profile(spec), outputs)
            _write_cache(root, lane, spec, fp, outputs)
            print(f"· fingerprint {fp} cached")
    print("· preflights and setup need a checkout: checked at the first run")
    return 1 if failed else 0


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
    run.add_argument("--label", default="")
    run.add_argument("--no-nice", action="store_true", help="do not nice the command")
    run.add_argument("cmd", nargs=argparse.REMAINDER)
    run.set_defaults(func=cmd_run)
    wait = sub.add_parser("wait", help="block until the lane is free, run nothing")
    wait.add_argument("--lane", choices=names, default=names[0])
    wait.add_argument("--wait", type=float, default=None)
    wait.add_argument("--quiet", action="store_true")
    wait.set_defaults(func=cmd_wait)
    run.add_argument("--remote-dir", default=None, help=argparse.SUPPRESS)  # the host's side
    status = sub.add_parser("status", help="who holds which lane")
    status.set_defaults(func=cmd_status)
    doctor = sub.add_parser("doctor", help="check a remote lane's host (read-only there)")
    doctor.add_argument("--lane", choices=names, default=names[0])
    doctor.set_defaults(func=cmd_doctor)
    args = p.parse_args(argv)
    return args.func(args, settings)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
