#!/usr/bin/env python3
"""One retry rule for every certifying run (#490, `docs/process/testing.md`,
"Healing a red run").

A certifying run — the train's merge suite, `finish --tests` with the configured
`merge_suite`, a `test_select` step — that is red in a few named tests may re-run
the red *unit* once (a merge-suite stage through its own `retry` target, a stack
step through its own argv). The re-run heals the run only on positive evidence:
the unit's own fresh, green marker, a fresh JUnit report with at least as many
testcases, and every first-run failed test passing in it. The failed ids (from the
first run's JUnit report) cap the loosening (`RETRY_MAX_IDS`, run-wide), name the
flake in the certificate (`retried`) and feed the ledger: a test healed three
times in 14 days is a `flaky` finding — a flaky test stays a defect.

The environment comes first: a run killed for memory, refused by its lane or
marked aborted is never charged to a test (`decide` in `train.py`).

This module owns the rule's pure parts (ids, budget, evidence, the remote lane
binding, the ledger) and `retry_plan`; the callers own their loops.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
import xml.parsers.expat
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

RETRY_MAX_IDS = 5  # failed testcases across one run that a unit re-run may heal
REPORT_BYTES = 1 << 20  # a JUnit report or `lastfailed` file read at most
LEDGER = "process-flakes.jsonl"  # in the git common dir: never dirties a tree
LEDGER_LOCK = "process-flakes.lock"
LEDGER_LINES = 2000
LEDGER_BYTES = 1 << 20
FLAKY_HITS = 3
FLAKY_DAYS = 14
FLAKY_SAYS = "flaky — a defect: fix or quarantine today (testing.md, Suite discipline)"


# --- the train's rule, extended (#193, #265) ---------------------------------------------

def retry_plan(red_in: str, retry: str | None, *, healable: bool = False) -> tuple[str, str]:
    """How a red combined tree is run once more before anybody is blamed —
    `(how, why)`, the whole rule: "gates" re-runs the process gates on the
    same worktree (minutes; a gate can read the network), "unit" re-runs the red
    units of a suite whose red is healable (#490: few named tests, every red unit
    configured with `junit` and `retry`), "failed" runs the project's `--retry`
    command there (what failed and what did not run), "full" rebuilds the tree
    and runs the whole suite again. Downstream a deterministic red cost a second
    24-minute suite before the drop; a flake under load stays a flake either way (#193)."""
    if red_in == "gates":
        return "gates", "the process gates are red — re-run them on the same tree"
    if healable:
        return "unit", "the suite is red in a few named tests — re-run the red units (testing.md, healing)"
    if retry:
        return "failed", "the suite is red — re-run what failed and what did not run (--retry)"
    return "full", "the suite is red — no --retry: rebuild and run the whole suite again"


# --- reading reports ---------------------------------------------------------------------

class Unread(Exception):
    """A report the rule cannot use — the message is the reason."""


def _read_bounded(path: Path, since: float | None = None) -> bytes:
    """A regular file (no symlink), at most REPORT_BYTES, written at or after `since` —
    checked on the descriptor it is read from (no swap between check and read; a FIFO
    does not block the open)."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        raise Unread("missing") from None
    except OSError as exc:
        if os.path.islink(path):
            raise Unread("not a regular file") from None
        raise Unread(f"unreadable: {exc}") from None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise Unread("not a regular file")
        if st.st_size > REPORT_BYTES:
            raise Unread("larger than 1 MiB")
        if since is not None and st.st_mtime < since:
            raise Unread("not written by this run")
        raw = fh.read(REPORT_BYTES + 1)
    if len(raw) > REPORT_BYTES:
        raise Unread("larger than 1 MiB")
    return raw


def lastfailed_ids(path: Path) -> list[str]:
    """The node ids of a pytest `lastfailed` file: a regular file (no symlink), at most
    1 MiB, a UTF-8 JSON object whose keys are the ids. Measure-only (v2.88)."""
    raw = _read_bounded(path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Unread("not UTF-8") from None
    try:
        data = json.loads(text)
    except ValueError:
        raise Unread("not JSON") from None
    if not isinstance(data, dict):
        raise Unread("not a JSON object")
    return list(data)


class Report(NamedTuple):
    """One JUnit report: `(key, outcome)` per testcase — key `classname::name`,
    outcome "pass", "failure", "error" or "skipped" — and whether a suite counted
    more errors than its testcases carry (a collection error: no ids for it)."""
    cases: tuple[tuple[str, str], ...]
    unmatched_errors: bool

    @property
    def failed(self) -> list[str]:
        return [k for k, o in self.cases if o in ("failure", "error")]


def _int(value: str | None) -> int:
    try:
        return int(value or 0)
    except ValueError:
        return 0


def _no_dtd(raw: bytes) -> None:
    """Refuses a document type declaration or an entity declaration as the XML parser
    sees it — in any encoding (UTF-16 included), never text inside an element (an HTML
    page in a failure message). Expat stops at the declaration: nothing is expanded."""
    parser = xml.parsers.expat.ParserCreate()

    def refuse(*_args) -> None:
        raise Unread("a DTD or entity in the report")
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.UnparsedEntityDeclHandler = refuse
    try:
        parser.Parse(raw, True)
    except xml.parsers.expat.ExpatError as exc:
        raise Unread(f"not XML: {exc}") from None


def read_junit(path: Path, since: float | None = None) -> Report:
    """The JUnit XML report at `path`, written at or after `since`. Entities and
    DTDs are refused (no expansion), the size is bounded. Every `<testsuite>` counts,
    nested ones too: each testcase once (under its own suite), each suite's `errors`
    against the errors of every testcase beneath it. Raises Unread."""
    raw = _read_bounded(path, since)
    _no_dtd(raw)
    try:
        top = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise Unread(f"not XML: {exc}") from None
    cases: list[tuple[str, str]] = []
    unmatched = False
    outcome_of: dict[int, str] = {}
    for case in top.iter("testcase"):
        outcome = "pass"
        for tag in ("error", "failure", "skipped"):
            if case.find(tag) is not None:
                outcome = tag
                break
        outcome_of[id(case)] = outcome
        cases.append((f"{case.get('classname', '')}::{case.get('name', '')}", outcome))
    for suite in top.iter("testsuite"):
        errors = sum(outcome_of[id(c)] == "error" for c in suite.iter("testcase"))
        if _int(suite.get("errors")) > errors:
            unmatched = True
    return Report(tuple(cases), unmatched)


def first_allows(report: Report) -> str | None:
    """Why a unit's first run cannot be healed, or None: it ran tests, every error is
    a named testcase, and it failed in at least one."""
    if not report.cases:
        return "the report holds no testcase"
    if report.unmatched_errors:
        return "an error outside any testcase (collection)"
    if not report.failed:
        return "the report names no failed test"
    return None


def within_budget(failed: int) -> bool:
    """K counts failed testcases across every step of the run."""
    return 1 <= failed <= RETRY_MAX_IDS


def rerun_proves(first: Report, again: Report, failed: list[str]) -> str | None:
    """Why the re-run's report is no positive evidence, or None: at least as many
    testcases as the first, and every first-run failed key present with every row a
    pass — a duplicate key with any non-pass, or a missing key, is red."""
    if len(again.cases) < len(first.cases):
        return f"the re-run ran {len(again.cases)} testcases, the first run {len(first.cases)}"
    for key in failed:
        rows = [o for k, o in again.cases if k == key]
        if not rows:
            return f"{key} did not run again"
        if any(o != "pass" for o in rows):
            return f"{key} is {next(o for o in rows if o != 'pass')} in the re-run"
    return None


# --- a remote lane's summary line (A6) and the binding of a re-run to it (A7) ------------

LANE_LINE = re.compile(r"lane: remote (\S+) lane=([A-Za-z0-9_-]+) fp=(\S+) id=(\S+) busy_window=([01])")


class LaneLine(NamedTuple):
    host: str
    lane: str
    fp: str
    id: str
    busy_window: bool


def lane_lines(text: str) -> tuple[list[LaneLine], int]:
    """The summary lines `lane.py` prints for a remote run, from a run's output:
    `lane: remote <h> lane=<name> fp=<fp> id=<id> busy_window=0|1`. A line that starts
    like one and does not parse exactly is counted as malformed — a missing line."""
    found, malformed = [], 0
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("lane: remote"):
            continue
        m = LANE_LINE.fullmatch(line)
        if m is None:
            malformed += 1
            continue
        found.append(LaneLine(m[1], m[2], m[3], m[4], m[5] == "1"))
    return found, malformed


def lane_binding(lane: str | None, host_lanes, first: str, rerun: str,
                 suffixes: list[str | None]) -> tuple[str | None, bool]:
    """`(why not, busy)`: why a unit's re-run is not bound to the environment of its
    first run — None when it is — and whether a line showed a busy window (the heal
    is then recorded, never counted). `lane` is the unit's lane (its `red_ids`
    entry), `host_lanes` the lanes that run on another host, `first` and `rerun` the
    two outputs, `suffixes` the `certificate.lane_suffix` seen before the first
    attempt, before the re-run and after it.

    A remote unit needs one well-formed line for its lane in each output, with the
    same host and fingerprint; a local unit none. A local/remote mix, a changed
    fingerprint, a missing or malformed line, or a changed or unknown suffix: no heal."""
    if any(s is None for s in suffixes) or len(set(suffixes)) > 1:
        return "the lane host changed or is unknown", False
    a, bad_a = lane_lines(first)
    b, bad_b = lane_lines(rerun)
    if bad_a or bad_b:
        return "a malformed lane summary line", False
    mine_a = [x for x in a if x.lane == lane] if lane else []
    mine_b = [x for x in b if x.lane == lane] if lane else []
    busy = any(x.busy_window for x in mine_a + mine_b)
    remote = lane is not None and lane in host_lanes
    if bool(mine_a) != bool(mine_b):
        return "one run was remote, the other local", busy
    if remote and not mine_a:
        return f"no summary line for the remote lane {lane}", busy
    if not remote and mine_a:
        return f"the lane {lane} is not remote here, yet a run reported a remote host", busy
    envs_a = {(x.host, x.fp) for x in mine_a}
    envs_b = {(x.host, x.fp) for x in mine_b}
    if len(envs_a) > 1 or envs_a != envs_b:
        return "the re-run ran on another host or fingerprint", busy
    return None, busy


# --- the host's memory kills ------------------------------------------------------------

def oom_counter() -> int | None:
    """The host's `oom_kill` counter (`/proc/vmstat`); None where there is none
    (macOS, Windows, an old kernel): the memory-host row then never applies."""
    try:
        for line in Path("/proc/vmstat").read_text(encoding="ascii").splitlines():
            name, _, value = line.partition(" ")
            if name == "oom_kill":
                return int(value)
    except (OSError, ValueError):
        return None
    return None


def oom_delta(before: int | None, after: int | None) -> int:
    return after - before if before is not None and after is not None and after > before else 0


# --- the ledger -------------------------------------------------------------------------

def _common(root: Path) -> Path | None:
    try:
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def ledger_path(root: Path) -> Path | None:
    common = _common(root)
    return None if common is None else common / LEDGER


def record(root: Path, entries: list[dict]) -> bool:
    """Appends ledger lines (`{"t", "event": "healed"|"environment", "id", "unit", "tree",
    "run", ...}`) under the ledger lock, trims to LEDGER_LINES / LEDGER_BYTES and publishes
    atomically. Without `fcntl`: one `O_APPEND` write, no trim. False when it cannot."""
    path = ledger_path(root)
    if path is None or not entries:
        return path is not None
    now = time.time()
    new = [json.dumps({"t": e.get("t", now), **{k: v for k, v in e.items() if k != "t"}},
                      sort_keys=True) for e in entries]
    try:
        import fcntl
    except ImportError:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write("".join(line + "\n" for line in new))
        except OSError:
            return False
        return True
    try:
        lock = os.open(path.with_name(LEDGER_LOCK), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return False
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            old = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            old = []
        lines = [ln for ln in old if ln.strip()] + new
        lines = lines[-LEDGER_LINES:]
        while lines and sum(len(ln.encode()) + 1 for ln in lines) > LEDGER_BYTES:
            lines.pop(0)
        tmp = path.with_name(f".{LEDGER}.{os.getpid()}.tmp")
        tmp.write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, UnicodeDecodeError):
        return False
    finally:
        os.close(lock)
    return True


def ledger(root: Path) -> list[dict]:
    path = ledger_path(root)
    if path is None:
        return []
    out = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            entry = json.loads(line)
            if isinstance(entry, dict):
                out.append(entry)
    return out


def flaky_findings(root: Path, now: float | None = None) -> list[dict]:
    """Tower findings (`flaky`, high): a test id healed FLAKY_HITS times within
    FLAKY_DAYS days. A heal in a lane's busy window is recorded, never counted."""
    now = time.time() if now is None else now
    since = now - FLAKY_DAYS * 86400
    hits: dict[str, int] = {}
    for e in ledger(root):
        tid = e.get("id")
        if e.get("event") != "healed" or not isinstance(tid, str) or e.get("busy_window"):
            continue
        t = e.get("t")
        if isinstance(t, (int, float)) and t >= since:
            hits[tid] = hits.get(tid, 0) + 1
    return [{"kind": "flaky", "severity": "high", "test_id": tid,
             "what": f"{tid} healed {n} times in {FLAKY_DAYS} days",
             "because": "a flaky test is a defect — fix or quarantine it today "
                        "(testing.md, Suite discipline; the ledger is process-flakes.jsonl)"}
            for tid, n in sorted(hits.items()) if n >= FLAKY_HITS]


# --- the environment's causes (one owner: train's `abort_cause` reads them here) ----------

_KILLED = re.compile(r"g?make(?:\[\d+\])?: \*\*\* \[.+\] (?:Error 137|Killed)\s*$", re.MULTILINE)
MEMORY_ABORT = "environment: killed (memory) — free memory or use a remote lane"


def environment_cause(rc: int, abort: tuple[str, ...] | list[str], killed: bool, oom: int) -> str | None:
    """The cause that makes a non-green run an environment abort, in `decide`'s order:
    "marker", "tempfail", "memory-exit", "memory-host"; None: the run measured its tests."""
    if rc == 0:
        return None
    if abort:
        return "marker"
    if rc == 75:
        return "tempfail"
    if rc in (137, -9) or killed:
        return "memory-exit"
    if oom > 0:
        return "memory-host"
    return None


# --- one attempt and one unit re-run --------------------------------------------------------

_ATTEMPTS = iter(range(1, 1 << 30))
SUITE_ABORT_ENV = "PROCESS_SUITE_ABORT"
LANE_DIR_ENV = "PROCESS_LANE_DIR"
TAIL_BYTES = 1 << 20
DRAIN_S = 5.0  # after the command exits: how long a child still holding its output may write
ABORT_BYTES = 64 * 1024       # what is read of an abort marker at most
ABORT_LINES = 50
ABORT_LINE_CHARS = 500        # of one line, the rest is cut
# C0 and C1 controls and DEL: a terminal escape in a reason prints nowhere
_ABORT_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def abort_lines(path: Path, lane_dir: Path | None = None) -> tuple[str, ...]:
    """The non-empty lines of a run's abort marker, at most ABORT_LINES of its first
    ABORT_BYTES — a regular file opened without following a link (`_lastfailed_ids`).
    () when it cannot be read: an unreadable marker marks nothing.
    A `lane-busy` line counts only where it names `lane_dir`, the train's own lane
    directory (`lane_dir`), in its `dir=`, or names none (an older template, a
    project's own script): a lane given up in another directory — a test's own — says
    nothing about this host's load (#448). `lane_dir` None counts every line; other
    kinds (`disk-full …`) always count."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except (OSError, ValueError):
        return ()
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ()
        raw = os.read(fd, ABORT_BYTES)
    except OSError:
        return ()
    finally:
        os.close(fd)
    # a line becomes a reason (the log, `aborts`, a stop's message): no control
    # characters, at most ABORT_LINE_CHARS — cut after the filter, which reads the whole `dir=`
    lines = (_ABORT_CONTROL.sub(" ", ln).strip()
             for ln in raw.decode("utf-8", "replace").splitlines())
    return tuple(ln[:ABORT_LINE_CHARS] for ln in lines
                 if ln and _own_lane_line(ln, lane_dir))[:ABORT_LINES]


def _own_lane_line(line: str, lane_dir: Path | None) -> bool:
    """False only for `lane-busy <lane> dir=<path> …` whose percent-encoded path is not
    `lane_dir` (resolved): a give-up in a foreign lane directory."""
    words = line.split(maxsplit=3)
    if lane_dir is None or words[:1] != ["lane-busy"] or len(words) < 3 \
            or not words[2].startswith("dir="):
        return True
    named = urllib.parse.unquote(words[2].removeprefix("dir="))
    try:
        return bool(named) and Path(named).resolve() == lane_dir
    except (OSError, ValueError, RuntimeError):
        return False


def lane_dir(root: Path, env: dict | None = None) -> Path | None:
    """The lane directory whose `lane-busy` lines count for the train (`abort_lines`):
    `PROCESS_LANE_DIR` of the run (`_hold_full` sets it, absolute), else the lane
    configuration of the train's checkout `root` — never the staging worktree's, which a
    passenger could change — resolved. None when it cannot be read: every line counts.
    `_marked_sh` hands it to every suite run as `PROCESS_LANE_DIR`, so a child in a worktree
    names this directory too."""
    named = (env or {}).get(LANE_DIR_ENV)
    if named:
        try:
            return Path(named).expanduser().resolve()
        except (OSError, RuntimeError):
            return None
    try:
        import lane as _lane  # noqa: PLC0415
        import testing_config  # noqa: PLC0415
    except ImportError:
        return None
    try:
        return Path(_lane.config(root)["dir"]).expanduser().resolve()
    except (testing_config.ConfigError, OSError, RuntimeError):
        return None




class Ran(NamedTuple):
    """One command's run: exit, start time, the tail of its output, its lane lines'
    text, the abort marker's lines, the environment cause (None: measured)."""
    rc: int
    start: float
    text: str
    cause: str | None
    abort: tuple[str, ...]


def _abort_file(root: Path) -> Path | None:
    common = _common(root)
    if common is None:
        return None
    folder = common / "process-suite-abort"
    try:
        folder.mkdir(exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f"{os.getpid()}-", dir=folder)
        os.close(fd)
    except OSError:
        return None
    return Path(name)


def _tee(argv: list[str], cwd: Path, env: dict, out, timeout: float | None = None) -> tuple[int, str, bool]:
    """Runs argv in its own process group, printing its output as it comes and keeping
    the last TAIL_BYTES: `(exit, tail, timed out)`. Past `timeout` the whole group is
    killed and the run is red. The run ends when the command exits: a child left
    behind holding the output (`./server & pytest; kill %1` with pytest red) gets
    DRAIN_S to finish writing, then its group is killed — never a silent hang."""
    import process_git  # noqa: PLC0415
    kept: list[str] = []
    size = [0]
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", start_new_session=(os.name != "nt"))
    except OSError as exc:
        raise RuntimeError(str(exc)) from exc
    assert proc.stdout is not None
    lock = threading.Lock()

    def _read() -> None:
        with contextlib.suppress(OSError, ValueError):
            for line in proc.stdout:
                with lock:
                    out(line, end="")
                    kept.append(line)
                    size[0] += len(line)
                    while size[0] > TAIL_BYTES and len(kept) > 1:
                        size[0] -= len(kept.pop(0))
    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    timed_out = False
    try:
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process_git.kill_process_group(proc, grace_s=1.0)
            rc = proc.wait()
        reader.join(DRAIN_S)
        if reader.is_alive():  # a child left behind still holds the output
            process_git.kill_process_group(proc, grace_s=1.0)
            reader.join(DRAIN_S)
            if not reader.is_alive():
                out(f"flakes: `{' '.join(argv)}` left a process holding its output — killed it")
    except BaseException:
        process_git.kill_process_group(proc, grace_s=1.0)
        raise
    finally:
        if not reader.is_alive():
            with contextlib.suppress(OSError):
                proc.stdout.close()
    with lock:
        text = "".join(kept)
    if timed_out:
        out(f"flakes: `{' '.join(argv)}` did not finish in {timeout:g} s — killed, red")
        return 1, text, True
    return rc, text, False


def run_once(root: Path, argv: list[str], *, env: dict, out=print, timeout: float | None = None) -> Ran:
    """One run of `argv` with its own fresh abort marker (A5: read like the train reads
    it — bounded, no link, only `lane-busy` lines of the run's own lane directory — and
    always removed) and the host's oom counter read around it. A timed-out run is red
    for its tests, never an environment abort: the kill is ours."""
    marker = _abort_file(root)
    child = {**env}
    child.pop(SUITE_ABORT_ENV, None)
    if marker is not None:
        child[SUITE_ABORT_ENV] = str(marker)
    lanes = lane_dir(root, env)
    if lanes is not None:
        child[LANE_DIR_ENV] = str(lanes)
    before = oom_counter()
    start = time.time()
    lines: tuple[str, ...] = ()
    try:
        rc, text, timed_out = _tee(argv, root, child, out, timeout)
    finally:
        if marker is not None:
            try:
                lines = abort_lines(marker, lanes)
            except OSError:
                lines = ()
            with contextlib.suppress(OSError):
                marker.unlink()
    if timed_out:
        return Ran(rc, start, text, None, lines)
    cause = environment_cause(rc, lines, bool(_KILLED.search(text)), oom_delta(before, oom_counter()))
    return Ran(rc, start, text, cause, lines)


class RunResult(NamedTuple):
    """The verdict of a certifying run: "green", "red" or "aborted" (exit 75), why,
    and on a healed green the ids it re-ran and the first run's log."""
    state: str
    reason: str
    retried: tuple[str, ...] = ()
    first_log: str | None = None
    first_log_error: str | None = None
    complete: bool = True  # every attempt started clean (`clear_run`): may certify
    busy: bool = False
    before_suffix: str | None = ""


def _workers_env(workers: int | None, halved: bool) -> dict:
    if not workers:
        return {}
    return {"PROCESS_TEST_WORKERS": str(max(1, workers // 2) if halved else workers)}


def rerun_unit(root: Path, entry: dict, attempt_start: float, *, env: dict, out=print,
               timeout: float | None = None) -> tuple[Ran, str | None]:
    """Re-runs one red stage through its own `retry` target: removes its marker, its
    `.retry` record and its report first, then runs it; `(ran, why not green)`. The
    stage writes its own marker and makes its own lane call, as in the full run."""
    import certificate  # noqa: PLC0415
    stage = entry["stage"]
    folder = certificate._run_folder(root)
    report = root / entry["junit"]
    for stale in ([folder / f"{stage}.time", folder / f"{stage}.retry"] if folder else []) + [report]:
        with contextlib.suppress(FileNotFoundError):
            stale.unlink()
    out(f"flakes: $ {' '.join(entry['retry'])}   # re-run of the red unit {stage}")
    ran = run_once(root, list(entry["retry"]), env=env, out=out, timeout=timeout)
    if folder is not None:
        with contextlib.suppress(OSError):
            (folder / f"{stage}.retry").write_text(f"{attempt_start} {ran.rc} {time.time()}\n", encoding="utf-8")
    if ran.cause:
        return ran, f"the re-run aborted ({ran.cause})"
    if ran.rc != 0:
        return ran, f"the re-run is red (exit {ran.rc})"
    marks = certificate.stage_markers(root) or {}
    mark = marks.get(stage)
    if mark is None or mark[2] != 0 or mark[3] < ran.start:
        return ran, f"the stage {stage} wrote no fresh green marker"
    return ran, None


class HealPlan(NamedTuple):
    """Whether the red stages of a run may re-run (`no` None), and what for."""
    no: str | None
    red: list[str]
    reports: dict
    failed: dict
    entries: dict


def plan_heal(root: Path, red_ids: list[dict], start: float, before_tree: str | None,
              complete: bool = True) -> HealPlan:
    """Rule 2 of the heal for a staged suite that ran red in `root` from `start`: every
    red stage (a fresh marker with a non-zero exit) has a healable `red_ids` entry with
    a fresh report naming 1..K failed tests run-wide; the attempt started clean; the
    tree is the one the run started on; no `make -n`."""
    import certificate  # noqa: PLC0415
    entries = {e["stage"]: e for e in red_ids if e.get("junit") and e.get("stage") and e.get("retry")}
    marks = certificate.stage_markers(root)
    stages = certificate.run_stages(root)
    no = None
    if not complete:
        no = "a marker of an earlier run could not be removed"
    elif marks is None or not stages:
        no = "the run wrote no stages"
    elif before_tree is None or certificate.evidence_tree(root) != before_tree \
            or certificate.clean_tree_problem(root):
        no = "the tree changed during the run"
    elif certificate.noop_problem():
        no = certificate.noop_problem()
    red = [s for s in (stages or []) if s in (marks or {}) and marks[s][2] != 0 and marks[s][3] >= start]
    if no is None and not red:
        no = "no stage marker is red"
    failed: dict[str, list[str]] = {}
    reports = {}
    for stage in red if no is None else ():
        entry = entries.get(stage)
        if entry is None:
            no = f"the red stage {stage} is not healable (no red_ids entry with junit and retry)"
            break
        try:
            report = read_junit(root / entry["junit"], since=start)
        except Unread as exc:
            no = f"the report of {stage} is unusable ({exc})"
            break
        problem = first_allows(report)
        if problem:
            no = f"{stage}: {problem}"
            break
        reports[stage], failed[stage] = report, report.failed
    total = sum(len(v) for v in failed.values())
    if no is None and not within_budget(total):
        no = f"{total} failed tests — over the budget of {RETRY_MAX_IDS}"
    return HealPlan(no, red, reports, failed, entries)


def certifying_run(root: Path, argv: list[str], *, env: dict, red_ids: list[dict], run: str,
                   before_tree: str | None, workers: int | None = None, heal: bool = True,
                   host_lanes=frozenset(), certify: bool = True, out=print,
                   timeout: float | None = None) -> RunResult:
    """A certifying merge-suite run with the one retry rule (#490): attempts bound to
    their start (`clear_run` first, A3), an environment abort repeated once on memory
    (workers halved) and otherwise 75, and — when every red stage is healable, the
    budget holds, the tree and the lane are unchanged — each red stage re-run once.
    Green only on positive evidence; the ledger and `retried` only after a green verdict."""
    import certificate  # noqa: PLC0415
    memory_repeat = False
    while True:
        complete = certificate.clear_run(root)
        suffix0 = certificate.lane_suffix(root)
        first = run_once(root, argv, env={**env, **_workers_env(workers, memory_repeat)}, out=out, timeout=timeout)
        if first.rc == 0:
            return RunResult("green", "exit 0", complete=complete, before_suffix=suffix0)
        if first.cause in ("memory-exit", "memory-host") and not memory_repeat:
            out(f"flakes: the run was killed for memory ({first.cause}) — once more"
                + (" with half the workers" if workers else ""))
            memory_repeat = True
            continue
        if first.cause:
            why = MEMORY_ABORT if first.cause.startswith("memory") else \
                f"environment: the run aborted ({(first.abort or ('exit 75',))[0]})"
            return RunResult("aborted", why, complete=False)
        break
    if not heal:
        return RunResult("red", f"exit {first.rc}", complete=complete)
    attempt = f"{run}-{os.getpid()}-{next(_ATTEMPTS)}"
    plan = plan_heal(root, red_ids, first.start, before_tree, complete)
    if plan.no:
        out(f"flakes: no re-run — {plan.no}")
        return RunResult("red", f"exit {first.rc}; {plan.no}", complete=complete)
    red, reports, failed, entries = plan.red, plan.reports, plan.failed, plan.entries
    total = sum(len(v) for v in failed.values())
    ids = [k for s in red for k in failed[s]]
    out(f"flakes: {total} failed test(s) in {', '.join(red)}: {', '.join(ids)} — re-running the red unit(s) once")
    busy = False
    for stage in red:
        entry = entries[stage]
        suffix1 = certificate.lane_suffix(root)
        ran, why = rerun_unit(root, entry, first.start, env={**env, **_workers_env(workers, False)}, out=out,
                              timeout=timeout)
        if ran.cause:
            return RunResult("aborted", MEMORY_ABORT if ran.cause.startswith("memory") else
                             f"environment: the re-run aborted ({ran.cause})", complete=False)
        if why is None:
            try:
                why = rerun_proves(reports[stage], read_junit(root / entry["junit"], since=ran.start), failed[stage])
            except Unread as exc:
                why = f"the re-run's report is unusable ({exc})"
        if why is None:
            why, b = lane_binding(entry.get("lane"), host_lanes, first.text, ran.text,
                                  [suffix0, suffix1, certificate.lane_suffix(root)])
            busy = busy or b
        if why:
            out(f"flakes: {stage} stays red — {why}")
            return RunResult("red", f"{stage}: {why}", complete=complete)
    if not certificate.healed_complete(root, first.start):
        return RunResult("red", "not every stage has a fresh green marker", complete=complete)
    for tid in ids:
        out(f"flakes: {tid} — {FLAKY_SAYS}")
    log, log_error = certificate.store_log(root, attempt, first.text) if certify else (None, None)
    tree = certificate.evidence_tree(root)
    record(root, [{"event": "healed", "id": tid, "unit": s, "tree": tree, "run": run, "certify": certify,
                   **({"busy_window": True} if busy else {})} for s in red for tid in failed[s]])
    return RunResult("green", "healed", tuple(ids), log, log_error, complete=complete, busy=busy,
                     before_suffix=suffix0)


def heal_steps(root: Path, reds: list[tuple], *, before_tree: str | None, runner, run: str,
               certify: bool, host_lanes=frozenset(), out=print) -> RunResult:
    """The heal for `test_select` stack steps: `reds` holds `(argv, cwd, timeout, label,
    entry, start)` of every red step whose stack has a healable `red_ids` entry; the
    caller ran the whole first pass. `runner(argv, cwd, timeout, label) -> exit` re-runs
    a step inside the caller's lane hold. Same evidence rule as `certifying_run`, the
    step's exit standing in for a stage marker."""
    import certificate  # noqa: PLC0415
    no = None
    if before_tree is None or certificate.evidence_tree(root) != before_tree or certificate.clean_tree_problem(root):
        no = "the tree changed during the run"
    elif certificate.noop_problem():
        no = certificate.noop_problem()
    reports, failed = {}, {}
    for _argv, _cwd, _t, label, entry, start in reds if no is None else ():
        if entry.get("lane") in host_lanes:
            no = f"{label} runs on a remote lane and test_select keeps no lane summary line"
            break
        try:
            report = read_junit(root / entry["junit"], since=start)
        except Unread as exc:
            no = f"the report of {label} is unusable ({exc})"
            break
        problem = first_allows(report)
        if problem:
            no = f"{label}: {problem}"
            break
        reports[label], failed[label] = report, report.failed
    total = sum(len(v) for v in failed.values())
    if no is None and not within_budget(total):
        no = f"{total} failed tests — over the budget of {RETRY_MAX_IDS}"
    if no:
        out(f"flakes: no re-run — {no}")
        return RunResult("red", no)
    ids = [k for *_x, label, _e, _s in reds for k in failed[label]]
    out(f"flakes: {total} failed test(s) in {', '.join(r[3] for r in reds)}: {', '.join(ids)} — re-running once")
    for argv, cwd, timeout, label, entry, _start in reds:
        with contextlib.suppress(FileNotFoundError):
            (root / entry["junit"]).unlink()
        t1 = time.time()
        rc = runner(argv, cwd, timeout, f"{label} (re-run)")
        if rc in (137, -9, 75):
            return RunResult("aborted", MEMORY_ABORT if rc != 75 else "environment: the re-run aborted (exit 75)",
                             complete=False)
        why = f"the re-run is red (exit {rc})" if rc else None
        if why is None:
            try:
                why = rerun_proves(reports[label], read_junit(root / entry["junit"], since=t1), failed[label])
            except Unread as exc:
                why = f"the re-run's report is unusable ({exc})"
        if why:
            out(f"flakes: {label} stays red — {why}")
            return RunResult("red", f"{label}: {why}")
    for tid in ids:
        out(f"flakes: {tid} — {FLAKY_SAYS}")
    tree = certificate.evidence_tree(root)
    record(root, [{"event": "healed", "id": tid, "unit": label, "tree": tree, "run": run, "certify": certify}
                  for *_x, label, _e, _s in reds for tid in failed[label]])
    return RunResult("green", "healed", tuple(ids), None,
                     "test_select keeps no step output" if certify else None)
