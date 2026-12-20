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
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

RETRY_MAX_IDS = 5  # failed testcases across one run that a unit re-run may heal
REPORT_BYTES = 1 << 20  # a `lastfailed` file read at most
LEDGER = "process-flakes.jsonl"  # in the git common dir: never dirties a tree
LEDGER_LOCK = "process-flakes.lock"
LEDGER_LINES = 2000
LEDGER_BYTES = 1 << 20
# v2.136 Q (code review r1 #5): the quarantine's own events (`suppressed`, `quarantine-replay`)
# are kept apart, so they never evict a heal the retry rule still reads
QUARANTINE_EVENTS = ("suppressed", "quarantine-replay")
SUPPRESS_LINES = 500
SUPPRESS_BYTES = 1 << 18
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


def _size(n: int) -> str:
    return f"{n >> 20} MiB" if n and not n % (1 << 20) else f"{n} bytes"


def _read_bounded(path: Path, since: float | None = None, limit: int | None = None) -> bytes:
    """A regular file (no symlink), at most `limit` (REPORT_BYTES), written at or after
    `since` — checked on the descriptor it is read from (no swap between check and
    read; a FIFO does not block the open)."""
    limit = REPORT_BYTES if limit is None else limit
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
        if st.st_size > limit:
            raise Unread(f"larger than {_size(limit)}")
        if since is not None and st.st_mtime < since:
            raise Unread("not written by this run")
        raw = fh.read(limit + 1)
    if len(raw) > limit:
        raise Unread(f"larger than {_size(limit)}")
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


def within_budget(failed: int, budget: int = RETRY_MAX_IDS) -> bool:
    """K counts failed testcases across every step of the run."""
    return 1 <= failed <= budget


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
    remote = lane is not None and lane in host_lanes
    if (bad_a or bad_b) and remote:  # a local unit's tests may print anything (M4)
        return "a malformed lane summary line", False
    mine_a = [x for x in a if x.lane == lane] if lane else []
    mine_b = [x for x in b if x.lane == lane] if lane else []
    busy = any(x.busy_window for x in mine_a + mine_b)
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
        try:  # a broken byte costs its line, never the ledger (m3)
            old = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            old = []
        lines = [ln for ln in old if ln.strip()] + new
        quarantine = [i for i, ln in enumerate(lines) if _quarantine_event(ln)]
        if quarantine:  # each budget trims its own lines; without them, as on the base
            keep = set(_trimmed([i for i in range(len(lines)) if i not in set(quarantine)], lines,
                                LEDGER_LINES, LEDGER_BYTES))
            keep |= set(_trimmed(quarantine, lines, SUPPRESS_LINES, SUPPRESS_BYTES))
            lines = [ln for i, ln in enumerate(lines) if i in keep]
        else:
            lines = [lines[i] for i in _trimmed(list(range(len(lines))), lines, LEDGER_LINES, LEDGER_BYTES)]
        tmp = path.with_name(f".{LEDGER}.{os.getpid()}.tmp")
        tmp.write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, UnicodeDecodeError):
        return False
    finally:
        os.close(lock)
    return True


def _quarantine_event(line: str) -> bool:
    if '"suppressed"' not in line and '"quarantine-replay"' not in line:
        return False
    try:
        e = json.loads(line)
    except ValueError:
        return False
    return isinstance(e, dict) and e.get("event") in QUARANTINE_EVENTS


def _trimmed(index: list[int], lines: list[str], most: int, limit: int) -> list[int]:
    """The newest of `index` within `most` lines and `limit` bytes."""
    index = index[-most:] if most > 0 else []
    size = sum(len(lines[i].encode()) + 1 for i in index)
    drop = 0
    while drop < len(index) and size > limit:
        size -= len(lines[index[drop]].encode()) + 1
        drop += 1
    return index[drop:]


def ledger(root: Path) -> list[dict]:
    path = ledger_path(root)
    if path is None:
        return []
    out = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            entry = json.loads(line)
            if isinstance(entry, dict):
                out.append(entry)
    return out


def flaky_findings(root: Path, now: float | None = None) -> list[dict]:
    """Tower findings (`flaky`, high): a test id healed FLAKY_HITS times within
    FLAKY_DAYS days. A heal in a lane's busy window or after a load wait (v2.119) is
    recorded, never counted. Also `environment-load` (`load_findings`) and, under
    `checks.quarantine`, `quarantined` / `quarantine-invalid` (`quarantine_findings`)."""
    now = time.time() if now is None else now
    since = now - FLAKY_DAYS * 86400
    hits: dict[str, int] = {}
    entries = ledger(root)
    for e in entries:
        tid = e.get("id")
        if e.get("event") != "healed" or not isinstance(tid, str) or e.get("busy_window") or e.get("load"):
            continue
        t = e.get("t")
        if isinstance(t, (int, float)) and t >= since:
            hits[tid] = hits.get(tid, 0) + 1
    return [{"kind": "flaky", "severity": "high", "test_id": tid,
             "what": f"{tid} healed {n} times in {FLAKY_DAYS} days",
             "because": "a flaky test is a defect — fix or quarantine it today "
                        "(testing.md, Suite discipline; the ledger is process-flakes.jsonl)"}
            for tid, n in sorted(hits.items()) if n >= FLAKY_HITS] + load_findings(root, now, entries) \
        + quarantine_findings(root, now)


# --- the quarantine (v2.136 Q, #490; testing.md, "Suite discipline") ----------------------
# Data, never a skip marker: `<git-common-dir>/process-quarantine.json`, outside every tree,
# so no branch carries or inherits an entry. Only the local branch push reads it, and only
# under `checks.quarantine` (flag off: the file is never opened). An entry names the
# repository-relative file and test id, the issue, `added`, `until` (at most 14 days after
# `added`) and `from` (the branch checked out when it was added: the integration branch).
# Validity is offline: complete, not expired, at most 14 days long, not from the pushing
# branch. An invalid entry suppresses nothing, and the push says why.

QUARANTINE = "process-quarantine.json"
QUARANTINE_DAYS = 14
QUARANTINE_FIELDS = ("file", "id", "issue", "added", "until", "from")
QUARANTINE_BYTES = 1 << 20


def quarantine_armed(cfg: dict | None) -> bool:
    return ((cfg or {}).get("checks") or {}).get("quarantine") is True


def quarantine_uv_armed(cfg: dict | None) -> bool:
    """v2.139 E (U1): `checks.quarantine_uv`, which the config allows only beside the quarantine."""
    return quarantine_armed(cfg) and ((cfg or {}).get("checks") or {}).get("quarantine_uv") is True


def quarantine_path(root: Path) -> Path | None:
    common = _common(root)
    return None if common is None else common / QUARANTINE


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _when(value) -> float | None:
    import datetime as dt  # noqa: PLC0415
    if not isinstance(value, str) or not value.endswith("Z"):
        return None
    try:
        t = dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    return t.timestamp()


def quarantine_entries(root: Path) -> tuple[list, str | None]:
    """The store's entries, or why it cannot be read (then nothing is suppressed). No file:
    no entries."""
    path = quarantine_path(root)
    if path is None:
        return [], "the git common dir cannot be read"
    try:
        raw = _read_bounded(path, limit=QUARANTINE_BYTES)
    except Unread as exc:
        return ([], None) if str(exc) == "missing" else ([], f"{QUARANTINE}: {exc}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [], f"{QUARANTINE} is not JSON"
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return [], f"{QUARANTINE} has no `entries` list"
    return data["entries"], None


def quarantine_problem(entry, now: float, pushing=frozenset()) -> str | None:
    """Why an entry suppresses nothing, or None (valid)."""
    if not isinstance(entry, dict):
        return "not an object"
    for field in QUARANTINE_FIELDS:
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            return f"no {field}"
    path, sep, name = entry["id"].partition("::")
    if not sep or not path or not name:
        return "the id names no file (path::name)"
    if path != entry["file"]:
        return "the id is not in its file"
    import posixpath  # noqa: PLC0415
    if posixpath.normpath(path) != path or path.startswith(("/", "../")):
        return "the file is not repository-relative"
    added, until = _when(entry["added"]), _when(entry["until"])
    if added is None or until is None:
        return "a date is not YYYY-MM-DDTHH:MM:SSZ"
    if added > now + 60:
        return f"added in the future ({entry['added']})"
    if until <= now:
        return f"expired {entry['until']}"
    if until - added > QUARANTINE_DAYS * 86400:
        return f"longer than {QUARANTINE_DAYS} days"
    if entry["from"] in pushing:
        return f"added from the pushing branch {entry['from']}"
    return None


def quarantine_split(root: Path, now: float | None = None, pushing=frozenset()) \
        -> tuple[list[dict], list[tuple[object, str]], str | None]:
    """`(valid, [(invalid entry, why)], why the store is unreadable)`."""
    now = time.time() if now is None else now
    entries, why = quarantine_entries(root)
    valid, invalid = [], []
    for e in entries:
        problem = quarantine_problem(e, now, pushing)
        if problem is None:
            valid.append(e)
        else:
            invalid.append((e, problem))
    return valid, invalid, why


def _entry_name(entry) -> str:
    return entry.get("id") if isinstance(entry, dict) and isinstance(entry.get("id"), str) else "an entry"


def quarantine_findings(root: Path, now: float | None = None) -> list[dict]:
    """Tower findings while `checks.quarantine` is armed: `quarantined` per valid entry and
    `quarantine-invalid` per invalid one (or an unreadable store). Flag off: the store is
    never opened."""
    import testing_config  # noqa: PLC0415
    try:
        cfg = testing_config.load(Path(root))
    except testing_config.ConfigError:
        return []
    if not quarantine_armed(cfg):
        return []
    valid, invalid, why = quarantine_split(root, now)
    out = [{"kind": "quarantined", "severity": "medium", "test_id": e["id"],
            "what": f"{e['id']} quarantined until {e['until']} ({e['issue']})",
            "because": "a quarantined red passes the branch push only — fix it before the entry expires "
                       "(testing.md, Suite discipline)"} for e in valid]
    out += [{"kind": "quarantine-invalid", "severity": "medium",
             "what": f"{_entry_name(e)}: {problem} — it suppresses nothing",
             "because": f"fix or drop the entry (flakes.py quarantine list; {QUARANTINE})"} for e, problem in invalid]
    if why:
        out.append({"kind": "quarantine-invalid", "severity": "medium", "what": f"{why} — nothing is suppressed",
                    "because": f"fix or remove {QUARANTINE} (flakes.py quarantine list)"})
    return out


def _git_line(root: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


QUARANTINE_LOCK = "process-quarantine.lock"


def quarantine_lock(path: Path):
    """The store's lock (code review r1 #3): held across each read, change and replace, and
    by the hook's last re-check before it accepts a suppression."""
    import process_git  # noqa: PLC0415
    return process_git.FileLock(path.with_name(QUARANTINE_LOCK))


def _one_tracked_file(root: Path, file: str) -> bool:
    """Exactly one tracked regular file of that literal path (code review r1 #7): no
    directory prefix, pathspec glob or link."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "-s", "--", f":(literal){file}"],
                           capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    rows = [row for row in r.stdout.split(b"\0") if row] if r.returncode == 0 else []
    if len(rows) != 1 or not rows[0].startswith(b"100") \
            or rows[0].split(b"\t", 1)[-1] != file.encode("utf-8", "surrogateescape"):
        return False
    try:  # r2 #4: and present in the checkout as a regular file (an unstaged deletion is none)
        return stat.S_ISREG(os.lstat(root / file).st_mode)
    except OSError:
        return False


def _write_quarantine(path: Path, entries: list) -> None:
    tmp = path.with_name(f".{QUARANTINE}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"entries": entries}, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def quarantine_main(root: Path, a) -> int:
    """`flakes.py quarantine add|drop|list` (the CLI writes the store; testing.md)."""
    path = quarantine_path(root)
    if path is None:
        print("quarantine: not a git checkout", file=sys.stderr)
        return 1
    if a.action != "list":
        try:
            with quarantine_lock(path):
                return _quarantine_edit(root, path, a)
        except OSError as exc:
            print(f"quarantine: the store's lock cannot be taken ({exc})", file=sys.stderr)
            return 1
    entries, why = quarantine_entries(root)
    if a.action == "list":
        if why:
            print(f"quarantine: {why} — nothing is suppressed")
        now = time.time()
        for e in entries:
            problem = quarantine_problem(e, now)
            if isinstance(e, dict):
                print(f"{_entry_name(e)}  {e.get('issue')}  until {e.get('until')}  from {e.get('from')}  "
                      + ("valid" if problem is None else f"invalid — {problem}"))
            else:
                print(f"an entry: invalid — {problem}")
        return 0
    return 1


def _quarantine_edit(root: Path, path: Path, a) -> int:
    """`add` / `drop` under the store's lock: read, change, replace."""
    entries, why = quarantine_entries(root)
    if why:
        print(f"quarantine: {why} — fix or remove it first", file=sys.stderr)
        return 1
    if a.action == "drop":
        kept = [e for e in entries if _entry_name(e) != a.id]
        if len(kept) == len(entries):
            print(f"quarantine: no entry for {a.id}", file=sys.stderr)
            return 1
        _write_quarantine(path, kept)
        print(f"quarantine: dropped {a.id}")
        return 0
    refuse = None
    file, sep, name = a.id.partition("::")
    branch = _git_line(root, "symbolic-ref", "--short", "-q", "HEAD")
    import check_review  # noqa: PLC0415
    integration = [t.removeprefix("refs/heads/") for t in check_review.integration_targets(root)]
    if not a.issue or not a.issue.strip():
        refuse = "an entry needs an issue (--issue)"
    elif not 1 <= a.days <= QUARANTINE_DAYS:
        refuse = f"the expiry is at most {QUARANTINE_DAYS} days out (--days 1..{QUARANTINE_DAYS})"
    elif not sep or not file or not name:
        refuse = "the id names no file (path::name, repository-relative)"
    elif (shape := quarantine_problem({"file": file, "id": a.id, "issue": "-", "added": _iso(time.time()),
                                        "until": _iso(time.time() + 60), "from": "-"}, time.time())):
        refuse = shape
    elif not _one_tracked_file(root, file):
        refuse = f"{file} is not a tracked file"
    elif branch is None or branch not in integration:
        refuse = (f"an entry is added only from the integration branch checkout "
                  f"({', '.join(integration)}; here: {branch or 'a detached HEAD'}) — never from the branch it would unblock")
    if refuse:
        print(f"quarantine: {refuse} — not added", file=sys.stderr)
        return 1
    now = time.time()
    entry = {"file": file, "id": a.id, "issue": a.issue.strip(), "added": _iso(now),
             "until": _iso(now + a.days * 86400), "from": branch}
    _write_quarantine(path, [e for e in entries if _entry_name(e) != a.id] + [entry])
    print(f"quarantine: {a.id} until {entry['until']} ({entry['issue']}) — honoured by the branch push "
          "under checks.quarantine only")
    return 0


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
    """One command's run: exit, start time, the tail of its output, the abort marker's
    lines, the environment cause (None: measured), and the lines kept whole however
    long the output: every `lane: remote` summary (A6, M4) and the plugin's import
    failure (S1)."""
    rc: int
    start: float
    text: str
    cause: str | None
    abort: tuple[str, ...]
    lanes: str = ""
    plugin_failed: bool = False
    make_failed: tuple[str, ...] = ()  # the targets of make's `*** [<target>] Error` lines (R-A2)


_KEEP_LINE = re.compile(r"^\s*lane: remote")
# pytest's own line when PYTEST_PLUGINS names a module it cannot import (S1): at line start
_PLUGIN_LINE = re.compile(r'^(?:\S+Error: )?Error importing plugin "pytest_heal"')
# make's failure line at any level: 4.x `make[2]: *** [Makefile:5: unit] Error 1`, 3.81
# `make: *** [unit] Error 1`; an ignored error (`-` recipe) is no failure
_MAKE_FAILED = re.compile(r"g?make(?:\[\d+\])?: \*\*\* \[(?:[^\]]*?:\d+: )?([^\]]+)\] Error \d+(?! \(ignored\))")


def make_failed_targets(text: str) -> list[str]:
    """The targets make reports as failed in `text`, in order, each once — the one
    parser of make's `*** [...] Error` lines (the train keeps them the same way)."""
    out: list[str] = []
    for m in _MAKE_FAILED.finditer(text):
        if m[1] not in out:
            out.append(m[1])
    return out


def _kept(line: str) -> bool:
    return bool(_KEEP_LINE.match(line) or _PLUGIN_LINE.match(line) or _MAKE_FAILED.search(line))
KEEP_LINES = 2000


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


def _tee(argv: list[str], cwd: Path, env: dict, out, timeout: float | None = None,
         keep: list[str] | None = None) -> tuple[int, str, bool]:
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
                    if keep is not None and len(keep) < KEEP_LINES \
                            and _kept(line):
                        keep.append(line.rstrip("\n"))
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


def _pass_on(outer: str | None, lines: tuple[str, ...]) -> None:
    """v2.121 G: hand the counted `lane-busy` lines of a nested run's own marker to the
    caller's marker (a gate's, the train's), which `run_once` replaced for the child — else
    a lane given up two levels down ends as a bare 75 the gate runner reads as failed.
    Append only, never creating the file, never following a link; a failure changes nothing."""
    busy = [ln for ln in lines if ln.startswith("lane-busy ")]
    if not outer or not busy:
        return
    try:
        fd = os.open(outer, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except (OSError, ValueError):
        return
    try:
        os.write(fd, "".join(f"{ln}\n" for ln in busy).encode("utf-8", "replace"))
    except OSError:
        pass
    finally:
        os.close(fd)


def run_once(root: Path, argv: list[str], *, env: dict, out=print, timeout: float | None = None,
             cwd: Path | None = None) -> Ran:
    """One run of `argv` with its own fresh abort marker (A5: read like the train reads
    it — bounded, no link, only `lane-busy` lines of the run's own lane directory — and
    always removed) and the host's oom counter read around it. A timed-out run is red
    for its tests, never an environment abort: the kill is ours."""
    marker = _abort_file(root)
    import testing_config  # noqa: PLC0415
    # v2.118 #497: a remote lane inside caps its run before this timeout kills it
    child = testing_config.export_suite_deadline({**env}, timeout)
    child.pop(SUITE_ABORT_ENV, None)
    if marker is not None:
        child[SUITE_ABORT_ENV] = str(marker)
    lanes = lane_dir(root, env)
    if lanes is not None:
        child[LANE_DIR_ENV] = str(lanes)
    before = oom_counter()
    start = time.time()
    lines: tuple[str, ...] = ()
    keep: list[str] = []
    try:
        rc, text, timed_out = _tee(argv, root if cwd is None else cwd, child, out, timeout, keep)
    finally:
        if marker is not None:
            try:
                lines = abort_lines(marker, lanes)
            except OSError:
                lines = ()
            with contextlib.suppress(OSError):
                marker.unlink()
    _pass_on(env.get(SUITE_ABORT_ENV), lines)
    lanes = "\n".join(k for k in keep if _KEEP_LINE.match(k))
    failed = rc != 0 and any(_PLUGIN_LINE.match(k) for k in keep)
    made = tuple(make_failed_targets("\n".join(keep)))
    if timed_out:
        return Ran(rc, start, text, None, lines, lanes, failed, made)
    cause = environment_cause(rc, lines, bool(_KILLED.search(text)), oom_delta(before, oom_counter()))
    return Ran(rc, start, text, cause, lines, lanes, failed, made)


class RunResult(NamedTuple):
    """The verdict of a certifying run: "green", "red", "aborted" (exit 75) or, on the
    local branch push under `checks.quarantine` only, "suppressed" (a red, never a green), why,
    and on a healed green the ids it re-ran and the first run's log. `again`: a red
    whose retried tests failed once more — a deterministic red, no further retry."""
    state: str
    reason: str
    retried: tuple[str, ...] = ()
    first_log: str | None = None
    first_log_error: str | None = None
    complete: bool = True  # every attempt started clean (`clear_run`): may certify
    busy: bool = False
    before_suffix: str | None = ""
    again: bool = False
    pending: tuple = ()  # with `record=False`: the ledger lines the caller writes once all is green
    first_text: str = ""  # with `record=False`: the first run's tail, for the caller's log
    rootkeys: dict = {}  # v2.135 I4: each retried id's session rootdir (the sidecar's `key[0]`)
    repeated: bool = False  # v2.135 I4 (B4-r3 #4): an earlier attempt was repeated — its failures not all known
    suppressed: tuple = ()  # v2.136 Q: state "suppressed" — red only from these quarantined ids (never green)
    resume: object = None  # with "suppressed": the base retry ladder on the first attempt's evidence (r2 #2)
    held: object = None  # with "suppressed": where that evidence is kept until the accept (r3 #2)


def _workers_env(workers: int | None, halved: bool) -> dict:
    if not workers:
        return {}
    return {"PROCESS_TEST_WORKERS": str(max(1, workers // 2) if halved else workers)}


# --- the narrowed re-run (#490, REPLAN v2) --------------------------------------------------
# One mechanism for every certifying command: the first run carries the `pytest_heal`
# plugin, which writes one sidecar per top-level pytest session; a red run whose every
# failed session may narrow runs the WHOLE command once more, each such session kept to
# its failed ids (a green one to nothing) and everything else whole. See testing.md,
# "Healing a red run", and the plan's REPLAN v2.

PLUGIN_DIR = Path(__file__).resolve().parent / "heal_plugin"
PLUGIN = "pytest_heal"
PLUGIN_FAILED = 'Error importing plugin "pytest_heal"'
UNLOADABLE = "process-heal-unloadable"  # in the git common dir: the plugin cannot load here
UNLOADABLE_S = 30 * 86400
HEAL_ENV = ("PROCESS_HEAL_DIR", "PROCESS_HEAL_IDS", "PROCESS_HEAL_TOP", "PROCESS_HEAL_NARROW",
            "PROCESS_HEAL_ATTEMPT", "PROCESS_HEAL_STAGE", "PROCESS_HEAL_BASE")
SIDECAR_BYTES = 4 << 20
ALLOWED_HOOKS = ("_pytest", "xdist", "pytest_cov", "pytest_heal", "pluggy")


def narrow_units(red_ids: list[dict]) -> dict[tuple[str, str], dict]:
    """`(kind, name)` → entry of every unit opted into the narrowed re-run."""
    out = {}
    for e in red_ids or []:
        if e.get("narrow") is True:
            kind = "stage" if e.get("stage") else "stack"
            out[(kind, e.get("stage") or e.get("stack"))] = e
    return out


def new_attempt() -> str:
    return f"{time.time_ns()}-{os.getpid()}"


def heal_folder(root: Path, attempt: str) -> Path | None:
    import certificate  # noqa: PLC0415
    folder = certificate._run_folder(root)
    return None if folder is None else folder / f"heal-{attempt}"


def unloadable(root: Path) -> bool:
    """The plugin failed to load in this repository within UNLOADABLE_S: not injected."""
    common = _common(root)
    if common is None:
        return False
    try:
        return time.time() - (common / UNLOADABLE).stat().st_mtime < UNLOADABLE_S
    except OSError:
        return False


def mark_unloadable(root: Path) -> None:
    common = _common(root)
    if common is not None:
        with contextlib.suppress(OSError):
            (common / UNLOADABLE).write_text(f"{time.time()}\n", encoding="utf-8")


def heal_env(base: dict, folder: Path, phase: str, attempt: str, *, ids: Path | None = None) -> dict:
    """What a run of an attempt adds to its environment: the plugin appended to the
    project's `PYTEST_PLUGINS` (never replacing it), its folder first on `PYTHONPATH`,
    the sidecar folder of this phase, and on the re-run the ids file and
    `PROCESS_HEAL_NARROW=1` — a recipe may skip what only makes sense on a full run."""
    plugins = [p for p in (base.get("PYTEST_PLUGINS") or "").split(",") if p.strip()]
    if PLUGIN not in plugins:
        plugins.append(PLUGIN)
    path = [str(PLUGIN_DIR)] + [p for p in (base.get("PYTHONPATH") or "").split(os.pathsep) if p]
    env = {"PYTEST_PLUGINS": ",".join(plugins), "PYTHONPATH": os.pathsep.join(path),
           "PROCESS_HEAL_DIR": str(folder / phase), "PROCESS_HEAL_ATTEMPT": attempt}
    if ids is not None:
        env.update({"PROCESS_HEAL_IDS": str(ids), "PROCESS_HEAL_NARROW": "1"})
    return env


# the train's selection (S, v2.120 I-4): a suite sees it only as the train passes it for
# that run — never inherited (a nested run, an outer train, a shell that exported it)
SELECT_ENV = "PROCESS_TEST_SELECT"


def clean_env(env: dict) -> dict:
    """`env` without any heal variable or selection it inherited (a nested run, an outer
    attempt)."""
    return {k: v for k, v in env.items() if k not in HEAL_ENV and k != SELECT_ENV}


def plugin_unloaded(ran_failed: bool, folder: Path | None) -> bool:
    """S1 (R-A3): the plugin failed to load — the run is red, pytest's own line starts a
    line, and no pytest session of the first run claimed a place (`first/` has no claim).
    A test that merely prints the message never counts."""
    if not ran_failed or folder is None:
        return False
    try:
        return not any(n.endswith(".claim") for n in os.listdir(folder / "first"))
    except FileNotFoundError:
        return True
    except OSError:
        return False


def read_sidecars(folder: Path, attempt: str, since: float) -> tuple[list[dict | None], str | None]:
    """The sidecars of one phase, by place: `(sessions, why unusable)`. A place that
    was claimed and never written is None (the session did not end: incomplete)."""
    import certificate  # noqa: PLC0415
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return [], None
    except OSError as exc:
        return [], f"the sidecars cannot be listed ({exc})"
    claims = sorted(int(n[:-6]) for n in names if n.endswith(".claim") and n[:-6].isdigit())
    if claims != list(range(len(claims))):
        return [], "the sessions' places are not contiguous"
    out: list[dict | None] = []
    for n in claims:
        path = folder / f"{n:04d}.json"
        try:
            raw = _read_bounded(path, since - certificate.FRESH_SLACK_S, limit=SIDECAR_BYTES)
        except Unread as exc:
            if str(exc) == "missing":
                out.append(None)
                continue
            return [], f"sidecar {n}: {exc}"
        try:
            rec = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return [], f"sidecar {n} is not JSON"
        if not isinstance(rec, dict) or rec.get("n") != n or rec.get("attempt") != attempt:
            return [], f"sidecar {n} belongs to another attempt"
        out.append(rec)
    return out, None


def _fresh(mark, start: float) -> bool:
    import certificate  # noqa: PLC0415
    return mark is not None and mark[3] >= start - certificate.FRESH_SLACK_S


def attribute(rec: dict, markers: dict) -> str | None:
    """The stage a session ran in: its `PROCESS_HEAL_STAGE`, else the one stage window
    `[start, end + 1 s)` holding it while no other window overlaps that one; None
    (it runs whole) when that is not one stage."""
    named = rec.get("stage")
    if isinstance(named, str) and named in markers:
        return named
    s, e = rec.get("start"), rec.get("end")
    if not isinstance(s, (int, float)) or not isinstance(e, (int, float)):
        return None
    holding = [st for st, m in markers.items() if m[0] <= s and e < m[1] + 1.0]
    if len(holding) != 1:
        return None
    m = markers[holding[0]]
    overlap = [st for st, o in markers.items() if st != holding[0] and o[0] < m[1] + 1.0 and m[0] < o[1] + 1.0]
    return None if overlap else holding[0]


def _unstable(params: list) -> bool:
    return len(params) != 1 or not isinstance(params[0], str) or " at 0x" in params[0]


def session_problem(rec: dict | None, recent: set[str]) -> str | None:
    """Why a first-run session cannot narrow (it then runs whole), or None. The tool's
    proof, no project assertion: complete, counts that agree, call failures only, no
    hook that may change the exit, stable parameters, no repeat heal."""
    if rec is None:
        return "it did not end"
    items, phases, failed = rec.get("items") or [], rec.get("phases") or {}, rec.get("failed") or []
    if not items:
        return "it collected nothing"
    if rec.get("interrupted") or rec.get("nodes_down") or rec.get("shouldfail") or rec.get("shouldstop"):
        return "it stopped early"
    if rec.get("collect_errors"):
        return "a collection error"
    unreported = [i for i in items if "call" not in phases.get(i, {})
                  and phases.get(i, {}).get("setup") not in ("failed", "skipped")]
    if unreported:
        return f"{len(unreported)} item(s) without a report"
    if not (rec.get("testsfailed") == rec.get("testsfailed_reports") == len(failed)):
        return "the failure count is not its failed tests (a session-level verdict: coverage, a plugin)"
    if any(v == "failed" for i in failed for w, v in phases.get(i, {}).items() if w != "call"):
        return "a setup or teardown error"
    if rec.get("foreign_hooks"):
        return f"a hook may change its exit ({', '.join(rec['foreign_hooks'][:3])})"
    if rec.get("exit") not in ((1,) if failed else (0,)):
        return f"exit {rec.get('exit')} with {len(failed)} failed test(s)"
    params = rec.get("params") or {}
    if any(i in params and _unstable(params[i]) for i in failed):
        return "a failed test's parameters are not stable"
    if any(i in recent for i in failed):
        return "a failed test was healed within the last days — its session runs whole"
    return None


NOT_ARMED = object()  # `touched` default: the touched-test rule is off (the base's heal)


class NarrowPlan(NamedTuple):
    """Whether the narrowed re-run may run (`no` None), and how: per first-run place
    the ids to keep (None: whole), the retried ids, the red units, their lanes."""
    no: str | None
    first: list
    keep: list
    retried: list[str]
    red: list[str]
    lanes: dict
    unit_of: dict = {}
    stages: tuple = ()  # the first run's stages: the re-run must run each again (N-B1)
    rootkeys: dict = {}  # v2.135 I4: each retried id's session rootdir (the sidecar's `key[0]`)


def receipts_add_rootkeys(rootkeys: dict, failed, key) -> None:
    """v2.135 I4 (review B4-r1 #6): every session rootdir an id failed under — two sessions
    with different rootdirs may fail the same bare id, and each is classified."""
    root0 = key[0] if isinstance(key, list) and key else None
    for i in failed:  # a tuple of rootkeys (a remote rootkey is itself a list)
        rootkeys[str(i)] = (*rootkeys.get(str(i), ()), root0)


def failed_ids(folder: Path, attempt: str, since: float) -> tuple[list[str], dict] | None:
    """v2.135 U7.2: the failed ids the first run's sidecars name, with each id's session
    rootdir (the sidecar's `key[0]`) — read where the narrowed re-run was refused, so a
    known touched id still ends the ladder. None: unknown (unread, an unfinished session,
    no pytest failure named)."""
    first, why = read_sidecars(folder / "first", attempt, since)
    if why or not first:
        return None
    ids: list[str] = []
    rootkeys: dict = {}
    for rec in first:
        if rec is None:  # an unfinished session names nothing; the finished ones still do (r2 #1)
            continue
        failed = [str(i) for i in rec.get("failed") or []]
        key = rec.get("key")
        ids.extend(failed)
        receipts_add_rootkeys(rootkeys, failed, key)
    return (ids, rootkeys) if ids else None


def recent_heals(root: Path, now: float | None = None) -> set[str]:
    now = time.time() if now is None else now
    since = now - FLAKY_DAYS * 86400
    return {e["id"] for e in ledger(root) if e.get("event") == "healed" and isinstance(e.get("id"), str)
            and isinstance(e.get("t"), (int, float)) and e["t"] >= since}


def plan_narrow(root: Path, red_ids: list[dict], *, folder: Path, attempt: str, start: float,
                before_tree: str | None, complete: bool, unit: tuple[str, str] | None = None,
                budget: int = RETRY_MAX_IDS, make_failed: tuple[str, ...] | list[str] = (),
                touched=NOT_ARMED) -> NarrowPlan:
    """Rule of the heal for a run that was red in `root` from `start`: the attempt
    started clean on the tree it ends on; every red unit is opted in (`narrow`); every
    first-run session with a failure may narrow; 1..`budget` failed ids run-wide.
    `unit` is a test_select stack step `("stack", name)` (all its sessions are its);
    None is the merge suite, whose sessions find their stage by its markers.
    `touched` (v2.135 U7.2, `train.touched_never_heal`): the touched set of the change's
    comparison range (None: unreadable). A failed id whose file is in it never heals —
    decided here, before any re-run. An id that cannot be named, or any id under an
    unreadable range, follows the base (heals); a bound writer keeps no receipt of it."""
    import certificate  # noqa: PLC0415
    opted = narrow_units(red_ids)

    def no(why: str) -> NarrowPlan:
        return NarrowPlan(why, [], [], [], [], {}, {})
    if not complete:
        return no("a marker of an earlier run could not be removed")
    if before_tree is None or certificate.evidence_tree(root) != before_tree or certificate.clean_tree_problem(root):
        return no("the tree changed during the run")
    if certificate.noop_problem():
        return no(certificate.noop_problem())
    first, why = read_sidecars(folder / "first", attempt, start)
    if why:
        return no(why)
    if not first:
        return no("no pytest session wrote a sidecar (no pytest, or the plugin did not load)")
    if unit is None:
        markers = certificate.stage_markers(root)
        stages = certificate.run_stages(root)
        if markers is None or not stages:
            return no("the run wrote no stages")
        fresh = {s: m for s, m in markers.items() if _fresh(m, start)}
        red = [s for s in stages if s in fresh and fresh[s][2] != 0]
        if not red:
            return no("no stage marker is red")
        closed = [s for s in red if ("stage", s) not in opted]
        if closed:
            return no(f"the red stage {closed[0]} is not opted in (red_ids: narrow)")
        # R-A2: make names every target that failed; one that is no red opted-in stage (a
        # file target, a check outside the stages, a sub-make parent) may hide a red the
        # whole re-run cannot see again (a stale file target)
        foreign = [t for t in make_failed if t not in red]
        if foreign:
            return no(f"make reports the target {foreign[0]} failed, which is no red opted-in stage")
        units = [attribute(r, fresh) if r else None for r in first]
        stages = tuple(stages)
        lanes = {}
    else:
        if unit not in opted:
            return no(f"the {unit[0]} {unit[1]} is not opted in (red_ids: narrow)")
        red = [unit[1]]
        units = [unit[1]] * len(first)
        lanes = {}
        stages = ()
    keys = [json.dumps(r.get("key")) if r else None for r in first]
    recent = recent_heals(root)
    keep: list = []
    retried: list[str] = []
    unit_of: dict[str, str] = {}
    rootkeys: dict[str, object] = {}
    for n, rec in enumerate(first):
        failed = list((rec or {}).get("failed") or [])
        problem = session_problem(rec, recent)
        if problem is None and keys.count(keys[n]) > 1:
            problem = "its key is not unique in the run"
        if problem is None and (unit is None and ("stage", units[n]) not in opted):
            problem = "it belongs to no opted-in stage"
        if problem is not None:
            if failed or rec is None or (rec.get("exit") not in (0, None)):
                return no(f"pytest session {n}: {problem}")
            keep.append(None)  # a green session that cannot narrow: whole
            continue
        if failed and unit is None and units[n] not in red:
            return no(f"pytest session {n} failed outside a red stage")
        keep.append(failed)
        retried.extend(failed)
        unit_of.update({i: units[n] for i in failed})
        key = (rec or {}).get("key")
        receipts_add_rootkeys(rootkeys, failed, key)
        # N-M1: every unit that narrows — red, or green and asked for nothing — binds its lane
        kind = "stack" if unit is not None else "stage"
        lanes[units[n]] = opted[(kind, units[n])].get("lane")
    if not retried:
        return no("the sidecars name no failed test (the red is not pytest's)")
    if not within_budget(len(retried), budget):
        return no(f"{len(retried)} failed tests — over the budget of {budget}")
    if touched is not NOT_ARMED:  # v2.135 U7.2: before any heal
        import receipts  # noqa: PLC0415
        hit, _unknown = receipts.classify(retried, touched, root, rootkeys)
        if hit:
            return no(f"{hit[0]} is in a file the change touches — a touched test never heals")
    if unit is None:  # integration review A1: a red stage whose failure no sidecar names
        silent = [s for s in red if not any(units[n] == s and keep[n] for n in range(len(first)))]
        if silent:
            return no(f"no pytest session of the red stage {silent[0]} names a failed test")
    for s in red:  # a red unit binds its lane even where its sessions narrowed elsewhere
        lanes.setdefault(s, opted[("stack" if unit is not None else "stage", s)].get("lane"))
    return NarrowPlan(None, first, keep, retried, red, lanes, unit_of, stages, rootkeys)


def write_ids(folder: Path, plan: NarrowPlan) -> Path:
    ids = folder / "ids.json"
    data = {"sessions": [{"key": (r or {}).get("key"), "ids": k} for r, k in zip(plan.first, plan.keep)]}
    ids.write_text(json.dumps(data), encoding="utf-8")
    return ids


def rerun_proves(plan: NarrowPlan, again: list) -> tuple[str | None, bool]:
    """`(why the re-run is no positive evidence, a retried test failed again)`. Every
    first-run place reappears with its key and exactly the asked items, every phase of
    every kept item passed with the same parameters, no failure, no collection error,
    exit 0; a session beyond the first run's ran whole and green."""
    if len(again) < len(plan.first):
        return f"the re-run had {len(again)} pytest session(s), the first run {len(plan.first)}", False
    failed_again = False
    for n, rec in enumerate(again):
        if rec is None:
            return f"re-run session {n} did not end", False
        if any(i in plan.retried for i in rec.get("failed") or []):
            failed_again = True
    if failed_again:
        return "a retried test failed again", True
    # integration refute r2: the environment is no part of the key. A session the first
    # run never reached (an && chain stopped) can share a later session's command and
    # read its place; it shows as one key more often than in the first run, or as
    # another stage at that place
    first_keys = [json.dumps(r.get("key")) for r in plan.first]
    again_keys = [json.dumps(r.get("key")) for r in again]
    for n, k in enumerate(again_keys):
        if again_keys.count(k) != first_keys.count(k) and (again_keys.count(k) > 1 or n < len(plan.first)):
            return f"re-run session {n}'s command ran {again_keys.count(k)} time(s), " \
                   f"in the first run {first_keys.count(k)}", False
    for n, rec in enumerate(again):
        want = plan.keep[n] if n < len(plan.first) else None
        if n < len(plan.first) and rec.get("key") != plan.first[n].get("key"):
            return f"re-run session {n} is another pytest command", False
        if n < len(plan.first) and rec.get("stage") != plan.first[n].get("stage"):
            return f"re-run session {n} ran in stage {rec.get('stage')}, the first run's in {plan.first[n].get('stage')}", False
        if n < len(plan.first) and not rec.get("known"):
            return f"re-run session {n} did not find its selection", False
        if rec.get("select") != want:
            return f"re-run session {n} kept another selection", False
        if want is not None and sorted(rec.get("items") or []) != sorted(want):
            return f"re-run session {n} ran other items than asked", False
        if rec.get("exit") != 0 or rec.get("failed") or rec.get("testsfailed") or rec.get("collect_errors") \
                or rec.get("interrupted") or rec.get("nodes_down"):
            return f"re-run session {n} is not green", False
        phases = rec.get("phases") or {}
        for i in (want or []):
            ph = phases.get(i, {})
            if [ph.get(w) for w in ("setup", "call", "teardown")] != ["passed"] * 3:
                return f"{i} did not pass in the re-run ({ph or 'no report'})", False
            first_params = (plan.first[n].get("params") or {}).get(i)
            if first_params is not None and (rec.get("params") or {}).get(i) != first_params:
                return f"{i} ran with other parameters", False
        if want is None and n < len(plan.first):
            items = rec.get("items") or []
            missing = [i for i in items if "call" not in phases.get(i, {})
                       and phases.get(i, {}).get("setup") != "skipped"]
            if missing:
                return f"re-run session {n} left {len(missing)} item(s) without a report", False
    return None, False


def red_again(plan: NarrowPlan, again: list) -> list[str]:
    """#378 rule 1 (v2.120): the retried ids that failed again in the narrowed re-run —
    the round's confirmed red. Counted only from a session at a first-run place with that
    place's key and stage, `known`, and exactly the asked selection; a failure anywhere
    else (another command, a whole session, an id not asked, a session that did not end)
    gives `[]`: `rerun_proves` says "failed again" before it checks any of that."""
    ids: set[str] = set()
    for n, rec in enumerate(again):
        if rec is None:
            return []
        failed = rec.get("failed") or []
        if not failed:
            continue
        if n >= len(plan.first):
            return []
        place, want = plan.first[n], plan.keep[n]
        if want is None or rec.get("key") != place.get("key") or rec.get("stage") != place.get("stage") \
                or not rec.get("known") or rec.get("select") != want:
            return []
        if any(i not in want for i in failed):
            return []
        ids.update(i for i in failed if i in plan.retried)
    return sorted(ids)


def save_markers(root: Path, dest: Path) -> bool:
    """The first run's `stages` and `*.time`, kept to put back after a rejection."""
    import certificate  # noqa: PLC0415
    folder = certificate._run_folder(root)
    if folder is None:
        return False
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for f in [folder / "stages", *folder.glob("*.time")]:
            if f.is_file() and not f.is_symlink():
                shutil.copy2(f, dest / f.name)
    except OSError:
        return False
    return True


def restore_markers(root: Path, src: Path, keep: str) -> bool:
    """After a rejected re-run (Neon B2): the re-run's markers go, the first run's come
    back — a later `--retry` reads the first run, never a rejected green."""
    import certificate  # noqa: PLC0415
    folder = certificate._run_folder(root)
    ok = certificate.clear_run(root, keep=keep)
    if folder is None:
        return False
    try:
        for f in src.iterdir():
            shutil.copy2(f, folder / f.name)
    except OSError:
        return False
    return ok


# --- the quarantine replay (v2.136 Q, #490) -------------------------------------------------
# Decided before the base ladder, for a test_select stack step only. All four must hold:
# one direct pytest invocation whose one session's exit is the command's; that session
# names every failure completely; every failed (file, id) has a valid entry and no
# matched file is touched; the command run once more with exactly those ids deselected
# is clean. Anything else falls through to the base ladder unchanged.

_PYTHON = re.compile(r"python(?:\d+(?:\.\d+)*)?")


_BINARY = (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"MZ")
_ENTRY = {"console_main", "_console_main", "main"}


def direct_pytest(argv) -> bool:
    """`pytest …` or `python -m pytest …` by its name: no shell, make or wrapper. The
    launcher's identity is `launcher_problem`'s."""
    if not argv:
        return False
    head = os.path.basename(str(argv[0]))
    words = [str(w) for w in argv[1:3]]
    return head == "pytest" or (bool(_PYTHON.fullmatch(head)) and words == ["-m", "pytest"])


def _resolve(word: str, env: dict, cwd: Path) -> tuple[Path | None, str | None]:
    """The launcher as the child finds it from `cwd` (its own working directory), or why the
    lookup is ambiguous: a relative (or empty) `PATH` entry names another file from another
    directory (code review r2 #1)."""
    if os.sep in word or (os.altsep and os.altsep in word):
        p = Path(word) if os.path.isabs(word) else cwd / word
        return (p if p.is_file() else None), None
    entries = env.get("PATH", os.defpath).split(os.pathsep)
    if any(not os.path.isabs(e) for e in entries):
        return None, f"the launcher {word} is looked up through a relative PATH entry"
    found = shutil.which(word, path=os.pathsep.join(entries))
    return (Path(found) if found else None), None


def _is_binary(path: Path) -> bool:
    real = os.path.realpath(path)
    try:
        if not stat.S_ISREG(os.stat(real).st_mode):  # a FIFO never blocks the hook (code review r3)
            return False
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as fh:
            head = fh.read(4)
    except OSError:
        return False
    return any(head.startswith(m) for m in _BINARY)


def _entry_script_problem(path: Path) -> str | None:
    """None when `path` is a console script that only calls pytest's own entry point."""
    import ast  # noqa: PLC0415
    try:
        raw = Path(os.path.realpath(path)).read_bytes()
    except OSError:
        return "cannot be read"
    if len(raw) > 4096:
        return "is too long for an entry point"
    first, _, _rest = raw.partition(b"\n")
    if not first.startswith(b"#!"):
        return "has no interpreter line"
    words = first[2:].decode("utf-8", "replace").split()
    if len(words) != 1 or not os.path.isabs(words[0]) or not _is_binary(Path(words[0])):
        return "names no interpreter binary by an absolute path"  # a relative one is the child's cwd's
    try:
        tree = ast.parse(raw.decode("utf-8"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return "is not Python"
    entry: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import) and {a.name for a in node.names} <= {"sys", "re"} \
                and all(a.asname is None for a in node.names):
            continue
        if isinstance(node, ast.ImportFrom) and node.module in ("pytest", "_pytest.config") and node.level == 0 \
                and all(a.name in _ENTRY and a.asname is None for a in node.names):
            entry |= {a.name for a in node.names}
            continue
        if isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'":
            continue
        return "does more than call pytest"
    calls = {"sys.exit", "re.sub"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if name not in calls and name not in entry and not name.endswith(".endswith"):
                return f"calls {name}"
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(ast.unparse(t) != "sys.argv[0]" for t in targets):
                return "assigns more than sys.argv[0]"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.With,
                             ast.For, ast.While, ast.Try, ast.Global, ast.Delete, ast.NamedExpr)):
            return "does more than call pytest"
    exits = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "sys.exit"]
    if not entry or len(exits) != 1 or len(exits[0].args) != 1 \
            or ast.unparse(exits[0].args[0]) not in {f"{e}()" for e in entry}:
        return "does not exit with pytest's own exit"
    return None


def launcher_problem(argv, env: dict, cwd: Path) -> str | None:
    """Why the command's launcher is not pytest itself (code review r1 #1), or None: a
    `pytest` console script that only calls pytest's entry point, or an interpreter binary
    with `-m pytest` and no `pytest` module beside it. Anything else is ambiguous."""
    word = str(argv[0])
    if env.get("PYTHONPATH"):  # r2 sweep: an import path ahead of site-packages may shadow pytest
        return "PYTHONPATH is set — pytest's own modules are not certain"
    path, ambiguous = _resolve(word, env, cwd)
    if ambiguous:
        return ambiguous
    if path is None:
        return f"the launcher {word} cannot be found"
    if os.path.basename(word) == "pytest":
        why = _entry_script_problem(path)
        return None if why is None else f"the launcher {word} is no pytest entry point ({why})"
    if not _is_binary(path):
        return f"the launcher {word} is no interpreter binary"
    if any((cwd / name).exists() for name in ("pytest.py", "pytest", "_pytest")):
        return f"a pytest module in {cwd} would shadow pytest"
    return None


# v2.139 E (U1, `checks.quarantine_uv`): `uv run [--frozen|--locked] python -m pytest …`.
# uv is trusted by name and binary magic, as the base trusts `python`; the project and its
# environment are read from files; the interpreter uv will start passes the base's checks;
# after the run the session's recorded interpreter must lie in that environment.
_UV_SYNC = ("--frozen", "--locked")
# what uv exports to its own child (U-S4) and what cannot move the environment or the sync
_UV_ALLOWED = frozenset({"UV", "UV_RUN_RECURSION_DEPTH", "UV_CACHE_DIR", "UV_NO_PROGRESS", "UV_FROZEN",
                         "UV_LOCKED"})
UV_OUTSIDE = "the session ran outside the project environment"


def uv_pytest(argv) -> list | None:
    """The inner `<python> -m pytest …` of the one accepted uv form, or None: exactly
    `uv run`, at most one of `--frozen` or `--locked`, then a bare python name with
    `-m pytest`. Any other option, `--`, or an option after `run` is no form."""
    words = [str(w) for w in argv or ()]
    if len(words) < 5 or os.path.basename(words[0]) != "uv" or words[1] != "run":
        return None
    at = 3 if words[2] in _UV_SYNC else 2
    rest = words[at:]
    if len(rest) < 3 or not _PYTHON.fullmatch(rest[0]) or rest[1:3] != ["-m", "pytest"]:
        return None
    return list(argv[at:])


def _venv_bin(cwd: Path) -> Path:
    return Path(cwd) / ".venv" / "bin"


def uv_launcher_problem(argv, env: dict, cwd: Path, *, root: Path) -> str | None:
    """Why uv may not start `<cwd>/.venv`'s own interpreter with `-m pytest`, or None.
    No subprocess: the variables, uv's binary, the project from files, the interpreter."""
    inner = uv_pytest(argv)
    if inner is None:
        return "the step is no uv run python -m pytest invocation"
    if os.name != "posix":
        return "the uv form is POSIX only"
    for name in sorted(env):
        if name.startswith("UV_") and name not in _UV_ALLOWED:
            return f"{name} is set — uv may run another environment"
    cwd = Path(cwd)
    venv = cwd / ".venv"
    if env.get("VIRTUAL_ENV") and not os.path.isabs(env["VIRTUAL_ENV"]):  # code review r1 #3
        return "VIRTUAL_ENV is relative — its environment is not certain"
    if env.get("VIRTUAL_ENV") and os.path.realpath(env["VIRTUAL_ENV"]) != os.path.realpath(venv):
        return "VIRTUAL_ENV names another environment than the project's .venv"
    if env.get("PYTHONPATH"):
        return "PYTHONPATH is set — pytest's own modules are not certain"
    word = str(argv[0])
    path, ambiguous = _resolve(word, env, cwd)
    if ambiguous:
        return ambiguous
    if path is None:
        return f"the launcher {word} cannot be found"
    if not _is_binary(path):
        return f"the launcher {word} is no uv binary"
    top, here = Path(os.path.realpath(root)), Path(os.path.realpath(cwd))
    if here != top and top not in here.parents:
        return f"{cwd} is outside the repository"
    if not (cwd / "pyproject.toml").is_file():
        return f"no pyproject.toml in {cwd} — uv's project is not certain"
    for parent in here.parents:  # up to and including the repository root
        if top != parent and top not in parent.parents:
            break
        if (parent / "pyproject.toml").exists():
            return f"a pyproject.toml in {parent} may make {cwd} a workspace member"
    py = _venv_bin(cwd) / inner[0]
    if not py.is_file():
        return f"the project interpreter {py} does not exist"
    if not os.access(py, os.X_OK):
        return f"the project interpreter {py} is not executable"
    if not _is_binary(py):
        return f"the project interpreter {py} is no interpreter binary"
    if any((cwd / name).exists() for name in ("pytest.py", "pytest", "_pytest")):
        return f"a pytest module in {cwd} would shadow pytest"
    return None


def uv_state(argv, cwd: Path, *, root: Path):
    """The pre-run and post-run fingerprint (code review r1 #1, #4): the interpreter entry
    uv will start and the file it resolves to (path, inode, mtime, size), and the bytes'
    digest of every `uv.lock` from `cwd` up to the repository root, ignored ones included.
    None when the interpreter is missing."""
    import hashlib  # noqa: PLC0415
    inner = uv_pytest(argv)
    if inner is None:
        return None
    py = _venv_bin(cwd) / inner[0]
    try:
        entry, real = os.lstat(py), os.stat(py)
    except OSError:
        return None
    top, here = Path(os.path.realpath(root)), Path(os.path.realpath(cwd))
    locks = []
    for d in (here, *here.parents):
        if d != top and top not in d.parents:
            break
        lock = d / "uv.lock"
        try:
            if not stat.S_ISREG(os.lstat(lock).st_mode):  # a FIFO or link never blocks the hook (r2)
                return None
            fd = os.open(lock, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as fh:
                locks.append((str(d), hashlib.sha256(fh.read()).hexdigest()))
        except FileNotFoundError:
            locks.append((str(d), None))
        except OSError:
            return None
    return (os.path.realpath(py), (entry.st_ino, entry.st_mtime_ns, entry.st_mode),
            (real.st_dev, real.st_ino, real.st_mtime_ns, real.st_size), tuple(locks))


def uv_before(argv, env: dict, cwd: Path, *, root: Path, quarantine: dict | None):
    """`(why not, fingerprint)` taken before uv starts, or None when the uv form is not in
    play (no `uv` context, or a base form)."""
    if (quarantine or {}).get("uv") is not True or direct_pytest(argv) or uv_pytest(argv) is None:
        return None
    return uv_launcher_problem(argv, env, cwd, root=root), uv_state(argv, cwd, root=root)


def uv_session_problem(rec: dict | None, argv, cwd: Path, *, root: Path) -> str | None:
    """Why the session's recorded interpreter is not the project environment's, or None.
    The plain key (a local run: an absolute `sys.executable`) or the clone key
    `["clone", "", <repository path>]`. Its folder must resolve to `<cwd>/.venv/bin`, its
    name be a python name, and the file be the one the argv's name resolves to: uv starts
    the environment's interpreter under another of its names (`python3` for `python`)."""
    inner = uv_pytest(argv)
    key = (rec or {}).get("key")
    exe = key[3] if isinstance(key, list) and len(key) == 4 else None
    if isinstance(exe, list):
        if len(exe) != 3 or exe[:2] != ["clone", ""] or not isinstance(exe[2], str) or os.path.isabs(exe[2]):
            return UV_OUTSIDE
        exe = os.path.join(os.path.realpath(root), *exe[2].split("/"))
    if inner is None or not isinstance(exe, str) or not os.path.isabs(exe):
        return UV_OUTSIDE
    bin_ = _venv_bin(cwd)
    if os.path.realpath(os.path.dirname(exe)) != os.path.realpath(bin_) \
            or not _PYTHON.fullmatch(os.path.basename(exe)) \
            or os.path.realpath(exe) != os.path.realpath(bin_ / inner[0]):
        return UV_OUTSIDE
    return None


def replay_problem(first: dict, replay: list, skip: list[str]) -> str | None:
    """Why the quarantine replay is no clean run of the first run's other items, or None."""
    if len(replay) != 1 or replay[0] is None:
        return f"the replay had {len(replay)} pytest session(s), or one did not end"
    rec = replay[0]
    if rec.get("key") != first.get("key"):
        return "the replay is another pytest command"
    if not rec.get("known") or rec.get("skip") != skip or rec.get("select") is not None:
        return "the replay did not deselect exactly the quarantined ids"
    want = sorted(set(first.get("items") or []) - set(skip))
    if sorted(rec.get("items") or []) != want:
        return "the replay ran other items than the first run's rest"
    if rec.get("exit") != 0 or rec.get("failed") or rec.get("testsfailed") or rec.get("testsfailed_reports") \
            or rec.get("collect_errors") or rec.get("interrupted") or rec.get("nodes_down") \
            or rec.get("shouldfail") or rec.get("shouldstop"):
        return "the replay session is not green"
    if rec.get("foreign_hooks"):
        return f"a hook may change the replay's exit ({', '.join(rec['foreign_hooks'][:3])})"
    phases = rec.get("phases") or {}
    if any(i in phases for i in skip):
        return "a quarantined id ran in the replay"
    for i in want:
        ph = phases.get(i, {})
        if ph.get("setup") == "skipped" and "failed" not in ph.values():
            continue
        if [ph.get(w) for w in ("setup", "call", "teardown")] != ["passed"] * 3:
            return f"{i} did not pass in the replay ({ph or 'no report'})"
    return None


def _quarantine_attempt(root: Path, argv: list[str], *, first: Ran, folder: Path, attempt: str, unit,
                        red_ids: list[dict], host_lanes, quarantine: dict, before_tree: str | None,
                        complete: bool, repeated: bool, env: dict, workers, memory_repeat: bool,
                        timeout, cwd, out, uv_pre=None) -> tuple[tuple, tuple, str | None]:
    """`(suppressed repository ids, their ledger lines, why not)`."""
    import certificate  # noqa: PLC0415
    import receipts  # noqa: PLC0415

    def tree_problem() -> str | None:
        if before_tree is None or certificate.evidence_tree(root) != before_tree \
                or certificate.clean_tree_problem(root):
            return "the tree changed during the run"
        return None
    opted = narrow_units(red_ids)
    if not complete:
        return (), (), "a marker of an earlier run could not be removed"
    if repeated:
        return (), (), "the attempt was repeated — its failures are not all known"
    if unit is None or unit[0] != "stack":
        return (), (), "only a stack step of the branch push"
    if unit not in opted:
        return (), (), f"the stack {unit[1]} is not opted in (red_ids: narrow)"
    lane = opted[unit].get("lane")
    if (lane and lane in host_lanes) or first.lanes:
        return (), (), "a remote lane stays red"
    # v2.139 E (U1): the uv form only when the context says so and the step is no base form
    uv = quarantine.get("uv") is True and not direct_pytest(argv) and uv_pytest(argv) is not None
    if not direct_pytest(argv) and not uv:
        return (), (), "the step is no direct pytest invocation (pytest, python -m pytest)"
    here = Path(cwd) if cwd else root

    def launcher() -> str | None:
        if not uv:
            return launcher_problem(argv, env, here)
        # code review r1 #1/#4: the launcher as it stood before uv started, and unchanged since
        if uv_pre is None:
            return "the project environment was not read before the run"
        if uv_pre[0] or uv_pre[1] is None:
            return uv_pre[0] or "the project environment was not read before the run"
        if (why := uv_launcher_problem(argv, env, here, root=root)):
            return why
        if uv_state(argv, here, root=root) != uv_pre[1]:
            return "uv.lock or the project environment changed during the run"
        return None
    if (why := launcher()):
        return (), (), why
    if (why := tree_problem()):
        return (), (), why
    sessions, why = read_sidecars(folder / "first", attempt, first.start)
    if why:
        return (), (), why
    if len(sessions) != 1 or sessions[0] is None:
        return (), (), f"{len(sessions)} pytest session(s) — not exactly one that ended"
    rec = sessions[0]
    if rec.get("exit") != first.rc:
        return (), (), f"the session exited {rec.get('exit')}, the command {first.rc}"
    if uv and (why := uv_session_problem(rec, argv, here, root=root)):
        return (), (), why
    problem = session_problem(rec, set())
    if problem:
        return (), (), f"the pytest session: {problem}"
    failed = sorted(str(i) for i in rec.get("failed") or [])
    if not failed:
        return (), (), "the session names no failed test"
    key = rec.get("key")
    rootkey = key[0] if isinstance(key, list) and key else None
    entries = {e["id"]: e for e in quarantine.get("entries") or []}
    named: list[tuple[str, dict]] = []
    for i in failed:
        path = receipts.id_path(i, root, rootkey)
        entry = entries.get(f"{path}::{i.partition('::')[2]}") if path is not None else None
        if entry is None or entry.get("file") != path:
            return (), (), f"{i} has no valid quarantine entry for its file"
        if os.path.realpath(root / path) != os.path.join(os.path.realpath(root), *path.split("/")):
            return (), (), f"{i} is reached through a link"  # its target may be what the change touches
        named.append((i, entry))
    hit, unknown = receipts.classify(failed, quarantine.get("touched"), root, {i: (rootkey,) for i in failed})
    if hit:
        return (), (), f"{hit[0]} is in a file the change touches"
    if unknown:
        return (), (), "the change's range cannot be read"
    token = f"{attempt}-q"
    ids = folder / "quarantine-ids.json"
    try:
        ids.write_text(json.dumps({"mode": "quarantine", "attempt": token,
                                   "sessions": [{"key": key, "skip": failed}]}), encoding="utf-8")
    except OSError as exc:
        return (), (), f"the replay's ids file cannot be written ({exc})"
    out(f"flakes: quarantine — {', '.join(e['id'] for _i, e in named)}: the command once more without them")
    extra = {**heal_env(env, folder, "quarantine", token), "PROCESS_HEAL_IDS": str(ids)}  # no NARROW
    t0 = time.monotonic()
    again = run_once(root, argv, env={**env, **_workers_env(workers, memory_repeat), **extra}, out=out,
                     timeout=timeout, cwd=cwd)
    # its cost (code review r1 #8): one event per replay, whatever it decides
    cost = {"event": "quarantine-replay", "unit": unit[1], "run": "test_select",
            "seconds": round(time.monotonic() - t0, 3), "ids": len(named)}

    def refused(why: str):
        record(root, [{**cost, "tree": certificate.evidence_tree(root), "outcome": "refused", "why": why}])
        return (), (), why
    if again.cause:
        return refused(f"the replay aborted ({again.cause})")
    if again.rc != 0:
        return refused(f"the replay is red (exit {again.rc})")
    replay, why = read_sidecars(folder / "quarantine", token, again.start)
    if why:
        return refused(why)
    problem = replay_problem(rec, replay, failed)
    if problem:
        return refused(problem)
    if (why := tree_problem() or launcher()):
        return refused(why)  # re-checked at the decision: the tree and the launcher as they are now
    tree = certificate.evidence_tree(root)
    record(root, [{**cost, "tree": tree, "outcome": "clean"}])  # r2 #5: its cost, whatever follows
    lines = tuple({"event": "suppressed", "id": e["id"], "unit": unit[1], "tree": tree, "run": "test_select",
                   "issue": e["issue"], "until": e["until"], "entry": e} for _i, e in named)
    return tuple(e["id"] for _i, e in named), lines, None


QUARANTINE_HELD = "process-quarantine-held"  # in the git common dir, outside the run folder


def hold_evidence(root: Path, folder: Path) -> Path | None:
    """Moves a suppressed step's heal folder (its first attempt's sidecars) out of the run
    folder, where a later step's `clear_run` would delete it, until the accept has either
    taken the suppression or run that step's base ladder (code review r3 #2). None: it
    cannot be held — the step takes its base ladder at once."""
    common = _common(root)
    if common is None:
        return None
    dest = common / QUARANTINE_HELD / folder.name
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(folder, dest)
    except OSError:
        return None
    return dest


def release_held(held) -> None:
    if held is not None:
        shutil.rmtree(held, ignore_errors=True)


def quarantine_accept(root: Path, quarantine: dict, lines: list, pending: list = ()) -> str | None:
    """Records the suppression's `lines` (and the heals `pending` beside them) under the
    store's lock once the exact entry each line matched is still in the store, once, and
    still valid now (code review r1 #2, r2 #6); why not, or None. Nothing is recorded on a
    why. A malformed neighbour entry is no match and no error."""
    path = quarantine_path(root)
    if path is None:
        return "the git common dir cannot be read"
    pushing = quarantine.get("pushing") or frozenset()
    try:
        with quarantine_lock(path):
            entries, why = quarantine_entries(root)
            if why:
                return f"{why} — nothing is suppressed"
            for line in lines:
                matched = line.get("entry")
                same = [e for e in entries if isinstance(e, dict) and e == matched]
                if not isinstance(matched, dict) or len(same) != 1 \
                        or sum(1 for e in entries if isinstance(e, dict) and e.get("id") == matched.get("id")) != 1 \
                        or quarantine_problem(same[0], time.time(), pushing):
                    return f"the quarantine entry for {line.get('id')} changed during the run"
            kept = [{k: v for k, v in ln.items() if k != "entry"} for ln in lines]
            if not record(root, kept + list(pending)):
                return "the quarantine's ledger cannot be written"
    except OSError as exc:
        return f"the store's lock cannot be taken ({exc})"
    return None


def certifying_run(root: Path, argv: list[str], *, env: dict, red_ids: list[dict], run: str,
                   before_tree: str | None, workers: int | None = None, heal: bool = True,
                   host_lanes=frozenset(), certify: bool = True, out=print,
                   timeout: float | None = None, cwd: Path | None = None,
                   unit: tuple[str, str] | None = None, budget: int = RETRY_MAX_IDS,
                   record_heal: bool = True, touched=NOT_ARMED, quarantine: dict | None = None) -> RunResult:
    """A certifying run with the one retry rule (#490): attempts bound to their start
    (`clear_run` first, A3), an environment abort repeated once on memory (workers
    halved) and otherwise 75, and — when the narrowed re-run may run — the whole
    command once more with the failed pytest sessions narrowed. Green only on positive
    evidence; the ledger and `retried` only after a green verdict.
    `quarantine` (v2.136 Q: `{"entries": valid entries, "touched": the range}`, the local
    branch push only, never with `certify` or `record_heal`): before the base ladder, a red
    only from quarantined ids may end "suppressed" — a red that pushes, never a green."""
    import certificate  # noqa: PLC0415
    env = clean_env(env)
    if certify or record_heal:
        quarantine = None  # a certifying or self-recording caller never suppresses
    narrowing = heal and bool(narrow_units(red_ids)) and not unloadable(root)
    memory_repeat = False
    repeated = False  # B4-r3 #4: any attempt run again (memory, the unloadable plugin)
    attempt, folder = "", None
    while True:
        attempt = new_attempt()
        folder = heal_folder(root, attempt) if narrowing else None
        complete = certificate.clear_run(root, keep=folder.name if folder else None)
        suffix0 = certificate.lane_suffix(root)
        extra = heal_env(env, folder, "first", attempt) if folder else {}
        # v2.139 E (code review r1 #1): the uv launcher as it stands before uv starts
        uv_pre = uv_before(argv, env, Path(cwd) if cwd else root, root=root, quarantine=quarantine)
        first = run_once(root, argv, env={**env, **_workers_env(workers, memory_repeat), **extra}, out=out,
                         timeout=timeout, cwd=cwd)
        if plugin_unloaded(first.plugin_failed, folder):
            out("flakes: the pytest_heal plugin cannot load here (the recipe sets its own PYTHONPATH?) — "
                "the run once more without it; no narrowed re-run in this repository for 30 days")
            mark_unloadable(root)
            narrowing = False
            repeated = True
            continue
        if first.rc == 0:
            return RunResult("green", "exit 0", complete=complete, before_suffix=suffix0, repeated=repeated)
        if first.cause in ("memory-exit", "memory-host") and not memory_repeat:
            # U7.2 (B4-r3 #4): the finished sessions of the killed attempt may already name a
            # touched failure — classified before the repeat, which must not replace that red
            known = failed_ids(folder, attempt, first.start) \
                if folder is not None and touched is not NOT_ARMED else None
            if known:
                import receipts  # noqa: PLC0415
                hit, _unknown = receipts.classify(known[0], touched, root, known[1])
                if hit:
                    out(f"flakes: {hit[0]} is in a file the change touches — a touched test never heals; "
                        "no repeat of the killed run")
                    return RunResult("red", f"touched test {hit[0]} failed", complete=complete)
            out(f"flakes: the run was killed for memory ({first.cause}) — once more"
                + (" with half the workers" if workers else ""))
            memory_repeat = True
            repeated = True
            continue
        if first.cause:
            why = MEMORY_ABORT if first.cause.startswith("memory") else \
                f"environment: the run aborted ({(first.abort or ('exit 75',))[0]})"
            return RunResult("aborted", why, complete=False)
        break
    box = [folder]  # where the first attempt's evidence lives: held outside the run folder once suppressed

    def ladder() -> RunResult:
        """The base retry ladder on the first attempt's evidence (`folder`, `first`)."""
        folder = box[0]
        if folder is None:
            return RunResult("red", f"exit {first.rc}", complete=complete)
        plan = plan_narrow(root, red_ids, folder=folder, attempt=attempt, start=first.start, before_tree=before_tree,
                           complete=complete, unit=unit, budget=budget, make_failed=first.make_failed,
                           touched=touched)
        if plan.no:
            out(f"flakes: no narrowed re-run — {plan.no}")
            return RunResult("red", f"exit {first.rc}; {plan.no}", complete=complete)
        out(f"flakes: {len(plan.retried)} failed test(s) in {', '.join(plan.red)}: {', '.join(plan.retried)} — "
            "the run once more, those tests only where pytest may narrow")
        saved = save_markers(root, folder / "markers")
        try:
            ids = write_ids(folder, plan)
        except OSError as exc:
            return RunResult("red", f"exit {first.rc}; the ids file cannot be written ({exc})", complete=complete)
        if not saved:  # N-M4: the first run's markers are still in place — never cleared for a backup
            return RunResult("red", f"exit {first.rc}; the first run's markers cannot be set aside", complete=complete)
        if not certificate.clear_run(root, keep=folder.name):
            restore_markers(root, folder / "markers", folder.name)
            return RunResult("red", f"exit {first.rc}; the first run's markers cannot be set aside", complete=complete)
        suffix1 = certificate.lane_suffix(root)
        again = run_once(root, argv, env={**env, **_workers_env(workers, memory_repeat),
                                          **heal_env(env, folder, "rerun", attempt, ids=ids)},
                         out=out, timeout=timeout, cwd=cwd)
        rejected = None
        failed_again = False
        if again.cause:
            restore_markers(root, folder / "markers", folder.name)
            return RunResult("aborted", MEMORY_ABORT if again.cause.startswith("memory") else
                             f"environment: the re-run aborted ({again.cause})", complete=False)
        if again.rc != 0:
            rejected = f"the re-run is red (exit {again.rc})"
        sidecars, why = read_sidecars(folder / "rerun", attempt, again.start)
        if why:
            rejected = rejected or why
        else:
            proof, failed_again = rerun_proves(plan, sidecars)
            rejected = proof if failed_again else (rejected or proof)
        if rejected is None and (certificate.evidence_tree(root) != before_tree or certificate.clean_tree_problem(root)):
            rejected = "the tree changed during the re-run"
        if rejected is None and unit is None and not certificate.healed_complete(root, again.start):
            rejected = "not every stage has a fresh green marker"
        if rejected is None and unit is None:
            dropped = [st for st in plan.stages if st not in (certificate.run_stages(root) or [])]
            if dropped:
                rejected = f"the re-run dropped the stage {dropped[0]} of the first run"
        busy: dict[str, bool] = {}
        if rejected is None:
            for name, lane in plan.lanes.items():
                why, busy[name] = lane_binding(lane, host_lanes, first.lanes, again.lanes,
                                               [suffix0, suffix1, certificate.lane_suffix(root)])
                if why:
                    rejected = f"{name}: {why}"
                    break
        if rejected:
            restore_markers(root, folder / "markers", folder.name)
            out(f"flakes: the narrowed re-run does not heal — {rejected}")
            return RunResult("red", f"exit {first.rc}; {rejected}", complete=complete, again=failed_again)
        tree = certificate.evidence_tree(root)
        entries = [{"event": "healed", "id": tid, "unit": plan.unit_of.get(tid), "tree": tree, "run": run,
                    "certify": certify, "narrowed": True,
                    **({"busy_window": True} if busy.get(plan.unit_of.get(tid)) else {})} for tid in plan.retried]
        if not record_heal:  # the caller records once every step is green (N-M2)
            return RunResult("green", "healed", tuple(plan.retried), complete=complete, busy=any(busy.values()),
                             before_suffix=suffix0, pending=tuple(entries), first_text=first.text,
                             rootkeys=dict(plan.rootkeys), repeated=repeated)
        if not record(root, entries):  # a heal nobody can count is no heal (refute hardening)
            restore_markers(root, folder / "markers", folder.name)
            out("flakes: the narrowed re-run is green, but the flake ledger cannot be written — red")
            return RunResult("red", f"exit {first.rc}; the flake ledger cannot be written", complete=complete)
        for tid in plan.retried:
            out(f"flakes: {tid} — {FLAKY_SAYS}")
        log, log_error = certificate.store_log(root, attempt, first.text) if certify else (None, None)
        return RunResult("green", "healed", tuple(plan.retried), log, log_error, complete=complete,
                         busy=any(busy.values()), before_suffix=suffix0, rootkeys=dict(plan.rootkeys),
                         repeated=repeated)

    if quarantine is not None and quarantine.get("entries"):
        why = "no sidecars (the stack is not opted in with red_ids narrow, or the plugin cannot load)"
        if folder is not None:
            ids, lines, why = _quarantine_attempt(
                root, argv, first=first, folder=folder, attempt=attempt, unit=unit, red_ids=red_ids,
                host_lanes=host_lanes, quarantine=quarantine, before_tree=before_tree, complete=complete,
                repeated=repeated, env=env, workers=workers, memory_repeat=memory_repeat, timeout=timeout,
                cwd=cwd, out=out, uv_pre=uv_pre)
            held = hold_evidence(root, folder) if ids else None
            if ids and held is None:
                why = "the first attempt's evidence cannot be held for the base ladder"
            elif ids:
                box[0] = held

                def resume() -> RunResult:
                    try:
                        return ladder()
                    finally:
                        release_held(held)
                out(f"flakes: red only from quarantined tests: {', '.join(ids)} — suppressed, never green")
                return RunResult("suppressed", f"exit {first.rc}; red only from quarantined tests",
                                 complete=complete, pending=lines, suppressed=ids, resume=resume, held=held)
        out(f"flakes: the quarantine suppresses nothing — {why}")
    return ladder()


# --- a timeout under host load is the environment (v2.119 T, #501) -----------------------
# The scan reads the runner's own failure sections; noise outside them never counts. It
# decides only that the train waits and spends one quiet re-run: every green still needs
# a real green run (docs/process/train.md, "Load").

LOAD_LOADED = 1.0    # peak load per CPU over a red stage: the host was loaded
LOAD_AGAIN = 2.0     # a quiet re-run at or above this measured nothing (another job ran beside it)
LOAD_SAMPLE_S = 10.0
LOAD_STOPS = 2       # consecutive load-stops per passenger SHA before the backstop measures anyway
RECORD_LINES = 2000  # a record longer than this is cut short: the scan is unparsed
SCAN_RECORDS = 5000
SCAN_LINE_CHARS = 2000
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
# the runners' own texts: the train's fixed regexes (a project adds literal text only, A4)
DEFAULT_TIMEOUT_SIGNATURES = tuple(re.compile(p) for p in (
    r"Failed: Timeout \(?>",              # pytest-timeout, signal method
    r"Test timed out in \d+ms",           # vitest
    r"Hook timed out in \d+ms",           # vitest
    r"Exceeded timeout of \d+ ms",        # jest (hypothesis, R4)
    r"Test timeout of \d+ms exceeded",    # Playwright (hypothesis, R4)
    r"Timeout \d+ms exceeded",            # Playwright (hypothesis, R4)
))
THREAD_BANNER = re.compile(r"^\+{5,} Timeout \+{5,}$")  # pytest-timeout, thread method: os._exit


class Runner(NamedTuple):
    name: str
    start: re.Pattern
    end: re.Pattern
    header: re.Pattern
    count: re.Pattern | None   # a count line anywhere in the stream; its numbers add up
    section_count: bool = False  # the section header's own number is the count (vitest)


RUNNERS = (
    Runner("pytest", re.compile(r"^=+ (?:FAILURES|ERRORS) =+$"), re.compile(r"^={3,} .+ ={3,}$"),
           re.compile(r"^_+ (.+?) _+$"), re.compile(r"^=+ (?=.*\d+ (?:failed|errors?)\b)(?=.* in [\d.]+s).* =+$")),
    Runner("vitest", re.compile(r"^⎯+ Failed (?:Tests|Suites) (\d+) ⎯+$"), re.compile(r"^ Test Files "),
           re.compile(r"^ FAIL  (?:\|\S+\| )?\S"), None, section_count=True),
    Runner("jest", re.compile(r"^Summary of all failing tests"), re.compile(r"^Test Suites:"),
           re.compile(r"^  ● "), re.compile(r"^Tests:\s+(\d+) failed")),
    Runner("playwright", re.compile(r"^\s+1\) \["), re.compile(r"^\s+\d+ failed$"),
           re.compile(r"^\s+\d+\) \[.+\] › "), re.compile(r"^\s+(\d+) failed$")),
)
_PYTEST_COUNTS = re.compile(r"(\d+) (?:failed|errors?)\b")


class ScanResult(NamedTuple):
    records: int        # failures: one per header, a group of headers sharing a body counts each
    timeouts: int       # failures whose record carries a timeout signature
    mix: int            # failures of complete records without a signature
    signatures: int     # signature lines inside the sections
    parsed: bool        # records read whole, their count is the runner's count
    banner: bool        # the thread method's banner: the process ended, no failure list
    first_other: str | None  # the first header of a complete non-timeout record
    why: str            # why not parsed ("" when parsed)


class TimeoutScan:
    """Fed line by line (`feed`), the failure records of a red run: `result()`.
    `signatures`: the project's literal texts, added to DEFAULT_TIMEOUT_SIGNATURES."""

    def __init__(self, signatures=()) -> None:
        self.literal = tuple(s for s in signatures if isinstance(s, str) and s)
        self.runner: Runner | None = None   # the section being read
        self.headers: list[str] = []        # the open record's header group
        self.body = 0                        # its body lines
        self.timeout = False
        self.records = self.timeouts = self.mix = self.signatures = 0
        self.groups = 0
        self.headers_in: dict[str, int] = {}
        self.counts: dict[str, int] = {}
        self.cut = ""
        self.banner = False
        self.first_other: str | None = None

    def _signature(self, line: str) -> bool:
        return any(p.search(line) for p in DEFAULT_TIMEOUT_SIGNATURES) or any(s in line for s in self.literal)

    def _close(self) -> None:
        if not self.headers:
            return
        n = len(self.headers)
        self.records += n
        self.groups += 1
        if self.timeout:
            self.timeouts += n
        else:
            self.mix += n
            if self.first_other is None:
                self.first_other = self.headers[0].strip()
        self.headers, self.body, self.timeout = [], 0, False

    def _open(self, runner: Runner, line: str) -> None:
        self.runner = runner
        if runner.section_count:
            m = runner.start.match(line)
            self.counts[runner.name] = self.counts.get(runner.name, 0) + int(m.group(1))
        if runner.header.match(line):  # Playwright: the first record's header opens the section
            self.headers.append(line)
            self.headers_in[runner.name] = self.headers_in.get(runner.name, 0) + 1

    def feed(self, line: str) -> None:
        line = _ANSI.sub("", line.rstrip("\r\n"))[:SCAN_LINE_CHARS]
        if THREAD_BANNER.match(line):
            self.banner = True
        for r in RUNNERS:
            if r.count is not None and r.count.search(line):
                nums = _PYTEST_COUNTS.findall(line) if r.name == "pytest" else [r.count.search(line).group(1)]
                self.counts[r.name] = self.counts.get(r.name, 0) + sum(int(x) for x in nums)
        runner = self.runner
        if runner is not None:
            other = next((r for r in RUNNERS if r.start.match(line)), None)
            if runner.end.match(line) or other is not None:
                self._close()
                self.runner = None
                if other is not None:
                    self._open(other, line)
                return
            if runner.header.match(line):
                if self.body:
                    self._close()
                self.headers.append(line)
                self.headers_in[runner.name] = self.headers_in.get(runner.name, 0) + 1
                return
            if not self.headers:
                return
            self.body += 1
            if self.body > RECORD_LINES:
                self.cut = self.cut or f"a record of more than {RECORD_LINES} lines"
            if self._signature(line):
                self.signatures += 1
                self.timeout = True
            return
        r = next((r for r in RUNNERS if r.start.match(line)), None)
        if r is not None:
            self._open(r, line)

    def result(self) -> ScanResult:
        why = self.cut
        if self.runner is not None:
            why = why or "the output ended inside a failure section"
            if self.headers:  # the open record is cut short: never a mix
                n = len(self.headers)
                self.records += n
                if self.timeout:
                    self.timeouts += n
        if self.banner:
            why = why or "the thread method's banner: the process ended without a failure list"
        if not why and self.records == 0:
            why = "no failure record"
        if not why and self.groups > SCAN_RECORDS:
            why = f"more than {SCAN_RECORDS} records"
        if not why:
            for name, n in self.headers_in.items():
                if name in self.counts and self.counts[name] != n:
                    why = f"{n} {name} failure records, the runner counts {self.counts[name]}"
                    break
        mix = self.mix if not self.cut else 0  # a cut-short scan is unparsed, never a mix
        return ScanResult(self.records, self.timeouts, mix, self.signatures, not why, self.banner,
                          self.first_other if mix else None, why)


class LoadVerdict(NamedTuple):
    load: bool
    known: bool          # row 6: every failure parsed and a timeout
    why: str
    peak: float | None   # per CPU, the highest red stage's peak
    mean: float | None   # per CPU, over the run's samples
    cpus: int | None
    stages: tuple = ()


def _peak(samples: list, t0: float, t1: float) -> float | None:
    inside = [v for t, v in samples if t0 - LOAD_SAMPLE_S <= t <= t1 + LOAD_SAMPLE_S]
    if not inside:
        before = [(t, v) for t, v in samples if t < t0]
        after = [(t, v) for t, v in samples if t > t1]
        inside = [v for _t, v in ([max(before)] if before else []) + ([min(after)] if after else [])]
    return max(inside) if inside else None


def classify_load(scan: ScanResult, samples: list, cpus: int | None, red_windows: list, remote_times: list,
                  killed_by_timeout: bool, *, loaded: float, marked: bool = True) -> LoadVerdict:
    """Is a suite-red run the host's load (the plan's rows 1–7, first that applies)?
    `samples`: `(time, one-minute load)`; `red_windows`: `(stage, start, end)` of every red
    stage (the whole run as one window without fresh markers, `marked` False);
    `remote_times`: when a `lane: remote` line arrived; `loaded`: LOAD_LOADED, or
    LOAD_AGAIN for a quiet re-run."""
    samples = [(float(t), float(v)) for t, v in samples]
    if not samples or not cpus:
        return LoadVerdict(False, False, "load unknown", None, None, cpus)
    mean = sum(v for _t, v in samples) / len(samples) / cpus
    whole = max(v for _t, v in samples) / cpus

    def no(why: str, peak: float | None = whole) -> LoadVerdict:
        return LoadVerdict(False, False, why, peak, mean, cpus)
    if scan.mix:
        return no(f"{scan.mix} of {scan.records} failures are not timeouts (first: {scan.first_other})")
    if not scan.signatures and not scan.banner and not killed_by_timeout:
        return no("no timeout in the failures")
    if remote_times and not marked:
        return no("a stage ran on a remote lane — its host's load is not measured")
    for name, t0, t1 in red_windows:
        if any(t0 <= t < t1 + 1.0 for t in remote_times):
            return no(f"stage {name} ran on a remote lane — its host's load is not measured")
    peaks = []
    for name, t0, t1 in red_windows:
        p = _peak(samples, t0, t1)
        if p is None or p / cpus < loaded:
            return no(f"stage {name} peak {(p or 0) / cpus:.1f}/CPU (under {loaded:g})", (p or 0) / cpus)
        peaks.append(p / cpus)
    peak = max(peaks) if peaks else whole
    stages = tuple(name for name, _a, _b in red_windows)
    if scan.parsed and scan.records == scan.timeouts and not killed_by_timeout:
        return LoadVerdict(True, True, f"{scan.timeouts} of {scan.records} failures are timeouts",
                           peak, mean, cpus, stages)
    why = ("killed at the suite timeout" if killed_by_timeout else
           "the thread method's banner" if scan.banner else scan.why or "the failures are not all read")
    return LoadVerdict(True, False, f"red set unknown: {why}", peak, mean, cpus, stages)


def load_line(v: LoadVerdict) -> str:
    if not v.load:
        return f"load: not the environment — {v.why}"
    return f"environment: load (peak {v.peak:.1f}/CPU, mean {v.mean:.1f}/CPU; {v.why})"


def load_stops(root: Path, sha: str) -> int:
    """The `load-stop`s in a row for a passenger SHA: the train's load lines naming it,
    newest first, counted until one with another outcome. A train counts once, by its
    last line: its own `measured-red` before a stop never resets the count."""
    n = 0
    trains: set = set()
    for e in reversed(ledger(root)):
        if e.get("event") != "environment" or e.get("cause") != "load" or e.get("run") != "train":
            continue
        shas = e.get("shas")
        if not isinstance(shas, list) or sha not in shas:
            continue
        stamp = e.get("stamp")
        if isinstance(stamp, str) and stamp:
            if stamp in trains:
                continue
            trains.add(stamp)
        if e.get("outcome") != "stopped":
            break
        n += 1
    return n


LOAD_FINDING_S = 86400


def load_findings(root: Path, now: float | None = None, entries: list[dict] | None = None) -> list[dict]:
    """`environment-load`: the newest train load line within 24 h — medium when the train
    stopped, low when it merged or measured a real red."""
    now = time.time() if now is None else now
    lines = [e for e in (ledger(root) if entries is None else entries)
             if e.get("event") == "environment" and e.get("cause") == "load"
             and isinstance(e.get("t"), (int, float)) and now - LOAD_FINDING_S <= e["t"] <= now + 60]
    if not lines:
        return []
    e = max(lines, key=lambda x: x["t"])
    peak, mean = e.get("peak"), e.get("mean")
    load = (f"peak {peak:.1f}/CPU, mean {mean:.1f}/CPU" if isinstance(peak, (int, float))
            and isinstance(mean, (int, float)) else "load unknown")
    return [{"kind": "environment-load", "severity": "medium" if e.get("outcome") == "stopped" else "low",
             "what": f"train {e.get('stamp') or '?'}: {e.get('outcome') or '?'} under host load ({load}); "
                     f"{len(lines)} load line(s) in 24 h",
             "because": "timeouts under host load are the environment — free the host, or route the heavy "
                        "stages to a remote lane (train.md, Load)"}]


def scan_text(text: str, signatures=()) -> ScanResult:
    scan = TimeoutScan(signatures)
    for line in text.splitlines():
        scan.feed(line)
    return scan.result()


def main(argv: list[str]) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="flakes.py")
    sub = ap.add_subparsers(dest="command", required=True)
    t = sub.add_parser("timeouts", help="what the train reads from a red run's output")
    t.add_argument("file", help="the captured output, or - for stdin")
    t.add_argument("--signature", action="append", default=[], help="a literal timeout text (as timeout_signatures)")
    q = sub.add_parser("quarantine", help="the branch push's quarantine (checks.quarantine; testing.md)",
                       description=f"Entries live in <git-common-dir>/{QUARANTINE}. `add` works only on the "
                                   f"integration branch checkout, needs an issue, expires at most "
                                   f"{QUARANTINE_DAYS} days out. Only the local branch push honours an entry, "
                                   "and only for a direct pytest step opted in with red_ids narrow.")
    qs = q.add_subparsers(dest="action", required=True)
    qa = qs.add_parser("add", help="quarantine one test id (path::name, repository-relative)")
    qa.add_argument("id")
    qa.add_argument("--issue", default=None)
    qa.add_argument("--days", type=int, default=QUARANTINE_DAYS)
    qd = qs.add_parser("drop", help="remove an entry")
    qd.add_argument("id")
    qs.add_parser("list", help="every entry and whether it is valid")
    a = ap.parse_args(argv)
    if a.command == "quarantine":
        top = _git_line(Path.cwd(), "rev-parse", "--show-toplevel")
        return quarantine_main(Path(top) if top else Path.cwd(), a)
    text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8", errors="replace")
    r = scan_text(text, a.signature)
    print(f"records: {r.records}")
    print(f"timeouts: {r.timeouts} of {r.records}")
    print(f"signatures: {r.signatures}" + (" (+ the thread banner)" if r.banner else ""))
    print(f"parsed: {'yes' if r.parsed else 'no — ' + r.why}")
    if r.first_other:
        print(f"first non-timeout: {r.first_other}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
