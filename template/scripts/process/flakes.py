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
import time
import xml.etree.ElementTree as ET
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
    """A regular file (no symlink), at most REPORT_BYTES, written at or after `since`."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise Unread("missing") from None
    except OSError as exc:
        raise Unread(f"unreadable: {exc}") from None
    if not stat.S_ISREG(st.st_mode):
        raise Unread("not a regular file")
    if st.st_size > REPORT_BYTES:
        raise Unread("larger than 1 MiB")
    if since is not None and st.st_mtime < since:
        raise Unread("not written by this run")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise Unread(f"unreadable: {exc}") from None
    with os.fdopen(fd, "rb") as fh:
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


def read_junit(path: Path, since: float | None = None) -> Report:
    """The JUnit XML report at `path`, written at or after `since`. Entities and
    DTDs are refused (no expansion), the size is bounded. Raises Unread."""
    raw = _read_bounded(path, since)
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise Unread("a DTD or entity in the report")
    try:
        top = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise Unread(f"not XML: {exc}") from None
    suites = [top] if top.tag == "testsuite" else list(top.iter("testsuite"))
    cases: list[tuple[str, str]] = []
    unmatched = False
    for suite in suites:
        errors = 0
        for case in suite.findall("testcase"):
            outcome = "pass"
            for tag in ("error", "failure", "skipped"):
                if case.find(tag) is not None:
                    outcome = tag
                    break
            errors += outcome == "error"
            cases.append((f"{case.get('classname', '')}::{case.get('name', '')}", outcome))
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
