#!/usr/bin/env python3
"""report — a worker's state transition, one line, to the tower.

    uv run scripts/process/report.py <state> [--issue N] [--note TEXT] [--worker NAME]
    uv run scripts/process/report.py blocked --class decision --note "<what blocks>" [--issue N]

States: planned | pushed | review-pass | blocked | done | idle. Five or six
lines per issue, sent only when the state actually changes — never a
running commentary. The tower (`tower.py`) reads them, shows the latest
state per worker, and treats a worker with no report and no commit for an
hour as stale.

Where it lands: `<git common dir>/process-tower/reports.jsonl` — shared by
every worktree of this clone on this machine, never committed, one line
per report: {"ts","host","worker","branch","issue","state","note","cwd"} and,
where the issue has one, its "track" (PROCESS_TRACK).

More than one host (the steward on one machine, a detached worker on
another): `--sync` (or PROCESS_REPORT_SYNC=1) publishes this host's file
as a blob under `refs/process/reports/<host>` on origin — git is the one
channel every host already has; no ssh, nothing committed to a branch.
The tower fetches those refs (`tower.py --remote`) and merges every
host's reports. Host name: PROCESS_HOST or the machine's hostname.

`pushed` is checked, not believed: the branch must be on origin with this
worktree's HEAD, and — when dispatch recorded where the phase began
(PROCESS_PHASE_BASE, the branch's origin commit at phase start) — origin
must have moved past that point. A premature `pushed` let the steward
start the next phase on a branch that held none of this phase's work
(observed downstream three times in one day). `--force` records it anyway,
marked unverified in the note — for an origin that is unreachable.

The worker is checked too: the train, the tower and dispatch find reports
by `worker == branch`, so `--worker`, PROCESS_WORKER and the current-branch
fallback must name a local or remote-tracking branch (a detached `HEAD`
names none) — else exit 2. `done` and `idle` also take a deleted branch
that `phases/branches.json` or a former report knows: the merge may have
removed it before the worker said so.
Stdlib only."""
from __future__ import annotations

import argparse
import json
import math
import os
import socket
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

# `failed`: the run itself broke (crash, timeout, signal) — not `blocked`, which is a
# question or a red gate the worker hands over (#270)
# `started`: dispatch's claim on an issue's first start under a `steering` block, published so the
# other host's WIP count sees it before the worker's first report (never a phase's end)
STATES = ("planned", "pushed", "review-pass", "blocked", "failed", "done", "idle", "started")
# v2.142 (C7): an ended run whose own report is one of these is the steward's — a drained start
# never overwrites it (`dispatch._steward_owned`), so such a line is appended under the branch's
# slot lock (`append_report`)
STEWARD_STATES = ("blocked", "failed")
CLASSES = ("decision", "form", "red", "wait", "infra", "other")
REPORTS_DIR = "process-tower"
REPORTS_FILE = "reports.jsonl"
REPORT_REFS = "refs/process/reports"
REPORT_REFSPEC = f"+{REPORT_REFS}/*:{REPORT_REFS}/*"


def _git(root: Path, *args: str, errors: str = "strict") -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, errors=errors,
                           timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def reports_path(root: Path, *, create: bool = True) -> Path | None:
    common = _git(root, "rev-parse", "--git-common-dir")
    if not common:
        return None
    p = Path(common)
    if not p.is_absolute():
        p = root / p
    d = p / REPORTS_DIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d / REPORTS_FILE


def host_name() -> str:
    raw = os.environ.get("PROCESS_HOST") or socket.gethostname() or "host"
    # the whole name, sanitised — `build.eu` and `build.us` must not share a ref
    return "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in raw)[:64]


def default_worker(root: Path) -> str:
    return (os.environ.get("PROCESS_WORKER") or _git(root, "rev-parse", "--abbrev-ref", "HEAD")
            or root.name)


UNMEASURED = "not measured"


def efforts() -> tuple[str, ...]:
    """The effort levels — dispatch owns them (imported late: dispatch imports this module)."""
    from dispatch import EFFORTS
    return EFFORTS


def _env_effort() -> str:
    """PROCESS_EFFORT when it names a level; another value is noted and left out."""
    e = os.environ.get("PROCESS_EFFORT", "").strip()
    if e and e not in efforts():
        print(f"report: PROCESS_EFFORT={e!r} is not one of {', '.join(efforts())} — not recorded", file=sys.stderr)
        return ""
    return e


EXECUTION = ("delegate", "retain-context")  # a packet's mode (`/plan`, `/execute`); process_kpis.py cuts by it


USAGE_KEYS = ("input", "cached", "output", "cost_usd")


_COUNT = re.compile(r"[0-9]+")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def parse_usage(text: str) -> dict:
    """`input=<n>,cached=<n>,output=<n>[,cost_usd=<x>]` → a dict; ValueError names what
    is wrong. A harness without transcripts the dispatch reader knows (a remote host,
    another CLI) states its usage this way (#270)."""
    out: dict = {}
    for part in (p.strip() for p in text.split(",") if p.strip()):
        key, eq, value = part.partition("=")
        if not eq or key not in USAGE_KEYS:
            raise ValueError(f"{part!r} is not one of {', '.join(f'{k}=' for k in USAGE_KEYS)}")
        if key in out:
            raise ValueError(f"{key} twice")
        # plain ASCII digits only: float() takes nan, inf and `1_0`, int() takes `١٢`
        if not (_DECIMAL if key == "cost_usd" else _COUNT).fullmatch(value):
            raise ValueError(f"{key}={value!r} is no non-negative number")
        out[key] = float(value) if key == "cost_usd" else int(value)
    for key in ("input", "output"):
        if key not in out:
            raise ValueError(f"{key}= is missing")
    return out


def blocked_class(rec: dict) -> str:
    value = rec.get("blocked_class")
    return value if value in CLASSES else "unclassified"


def _checkout_identity(root: Path) -> tuple[str, str]:
    return _git(root, "symbolic-ref", "--short", "HEAD"), _git(root, "rev-parse", "HEAD")


def _capture_checkout(root: Path) -> tuple[str, str]:
    try:
        return _checkout_identity(root)
    except Exception:
        return "", ""


def _own_commits(root: Path, head: str) -> bool | None:
    import check_review as review
    names = [ref for ref in review._remote_defaults(root) if ref.startswith("origin/")]
    names.extend(f"origin/{name}" for name in review.INTEGRATION_NAMES)
    baselines = {sha for name in dict.fromkeys(names) if (sha := review.landing_ref(root, name))}
    baselines.update(sha for ref in review.INTEGRATION_TARGET_REFS if (sha := review._commit_sha(root, ref)))
    if not baselines or not review._history_unaltered(root):
        return None
    count = review._git_pure(root, (head, *baselines), "rev-list", "--count", head, "--not",
                             *sorted(baselines), "--")
    return int(count) > 0 if count is not None else None


def _question_class(root: Path, worker: str, checkout: tuple[str, str], cls: str) -> dict:
    branch, head = checkout
    if branch and worker != branch:
        return {"class_check": "not-own-checkout"}
    try:
        import check_review as review
        import owner_questions as oq

        plans = oq.own_plan_texts(root, head, worker) if branch and review.GIT_SHA.fullmatch(head) else None
        if plans is None:
            return {"class_check": "unread"}
        opened = [(rel, text) for rel, text in plans for _ in review.open_questions(text)]
        if not opened:
            return {}
        rel, text = opened[0]
        fields = {"blocked_class": "decision"}
        if cls != "decision":
            fields["class_given"] = cls
        if len(opened) == 1:
            lines = [line for line in oq.q_lines(text) if line.role == "waiting" and line.open]
            if len(lines) == 1:
                fields["question"] = lines[0].id
        if cls != "decision":
            print(f"report: an open DECISION NEEDED in {rel} — recorded as class decision (you said {cls})",
                  file=sys.stderr)
        return fields
    except (Exception, SystemExit):
        return {"class_check": "unread"}


def _open_decision_refusal(root: Path, worker: str, checkout: tuple[str, str]) -> str | None:
    """Plan facts (U8.3 c): `planned` needs no open `DECISION NEEDED` in the branch's own plans,
    owner and non-owner questions alike (`check_review.open_questions`, the classification
    `blocked --class decision` reads). Shadow unless `plan_quality.plan_facts` is armed: then a note
    only. Another checkout's worker (`--worker <branch>`) is read at its branch tip
    (`refs/heads/<worker>`). Plans that cannot be read refuse only when armed (fail closed)."""
    branch, head = checkout
    try:
        import check_plan_structure as cps
        import check_review as review
        import owner_questions as oq

        armed, problem = cps.check_armed(root, "plan_facts")
        if branch != worker:
            head = _git(root, "rev-parse", "--verify", "-q", f"refs/heads/{worker}^{{commit}}") if worker else ""
        plans = oq.own_plan_texts(root, head, worker) if worker and review.GIT_SHA.fullmatch(head or "") else None
    except (Exception, SystemExit) as exc:
        armed, problem, plans = True, f"plan facts unreadable ({type(exc).__name__})", None
    if problem and not armed:
        print(f"report: note — plan-quality policy: {problem}", file=sys.stderr)
    if plans is None:
        return (f"the plans of {worker or 'this worker'} cannot be read for open decisions"
                f"{f' ({problem})' if problem else ''}" if armed else None)
    found = cps.open_decisions(plans)
    if not found:
        return None
    if not armed:
        print(f"report: note (plan facts, shadow) — open decision before `planned`: {found[0]}",
              file=sys.stderr)
        return None
    return (f"an open decision stands: {found[0]} — answer it, or report `blocked --class decision`"
            + (f" (armed: {problem})" if problem else ""))


def write_report(root: Path, state: str, *, slot_lock: bool = True, **kw) -> dict:
    """One report line into this host's file (`make_report`, then appended)."""
    record = make_report(root, state, **kw)
    append_report(root, record, slot_lock=slot_lock)
    return record


def append_report(root: Path, record: dict, *, slot_lock: bool = True) -> None:
    """Append one finished report line (v2.135 U2: the controller re-appends the line its
    journal holds, by invocation, when the stream no longer shows it). v2.142 (C3, C7): a
    line in `STEWARD_STATES` is appended under its branch's slot lock, so a start's final slot
    check sees it or the line lands after the start published (`slot_lock=False`: the train's
    drop lines, which no slot check reads)."""
    p = reports_path(root)
    if p is None:
        raise SystemExit("report: not a git clone — nowhere shared to write")
    worker = record.get("worker")
    if not (slot_lock and record.get("state") in STEWARD_STATES and isinstance(worker, str) and worker) \
            or os.environ.get("PROCESS_SLOT_LOCK_HELD") == worker:  # the parent holds it for this line (CR r3 B2)
        _append_report(p, record)
        return
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import process_git  # noqa: PLC0415 — the slot lock and its per-process registry
    with process_git.SlotLock(process_git.slot_lock_path(p.parent.parent, worker)):
        _append_report(p, record)


_FROM_ENV = object()  # `make_report(run_id=…)` not given: this worker's own PROCESS_RUN_ID, on its own lines


def make_report(root: Path, state: str, *, issue: int | None, note: str, worker: str | None,
                model: str | None = None, effort: str | None = None, execution: str | None = None,
                usage: dict | None = None, track: str | None = None, by: str | None = None,
                blocked_class: str | None = None, class_given: str | None = None,
                class_check: str | None = None, question: str | None = None,
                _checkout: tuple[str, str] | None = None, extra: dict | None = None,
                run_id: str | None | object = _FROM_ENV) -> dict:
    """One report line, not yet written. `track` (or PROCESS_TRACK, which dispatch sets from the
    issue's phase history) names the issue's track of the mandate's `steering` block; absent when
    neither says one (v2.97). `extra` (v2.135 U2): the controller's `pushed` carries its
    invocation, nonce, phase and publisher; these keys win over the defaults. `run_id`
    (v2.142): the run this line belongs to — an explicit value wins (None: no field); by
    default PROCESS_RUN_ID, but only on a line of PROCESS_WORKER's own branch, so a
    `--worker <other>` line never names this run."""
    checkout = _capture_checkout(root) if _checkout is None else _checkout
    branch, head = checkout
    worker = worker or os.environ.get("PROCESS_WORKER") or branch or default_worker(root)
    if run_id is _FROM_ENV:
        own = os.environ.get("PROCESS_WORKER")
        run_id = (os.environ.get("PROCESS_RUN_ID") or None) if own and worker == own else None
    pins = {}
    try:
        from check_review import GIT_SHA
        if branch and branch == worker and GIT_SHA.fullmatch(head):
            own = _own_commits(root, head)
            pins = {"head": head}
            if own is not None:
                pins["own"] = own
            if question:
                pins["question"] = question
    except Exception:
        pins = {}
    # never empty: an empty model was indistinguishable from a lost field downstream
    model = (model or os.environ.get("PROCESS_MODEL") or "").strip()
    if not model:
        model = UNMEASURED
        print(f"report: model {UNMEASURED} — pass --model <id> (or set PROCESS_MODEL)", file=sys.stderr)
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "epoch": int(time.time()),
        "host": host_name(),
        "worker": worker,
        "branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD"),
        "issue": issue,
        "state": state,
        "model": model,
        # the cell's reasoning effort when dispatch set one; absent: the harness default
        **({"effort": e} if (e := effort or _env_effort()) else {}),
        "phase": os.environ.get("PROCESS_PHASE") or "",
        "note": note.strip()[:1000],
        "cwd": str(root),
        **({"execution": execution} if execution else {}),
        **({"usage": usage} if usage else {}),
        **({"track": tr} if (tr := (track or os.environ.get("PROCESS_TRACK") or "").strip()) else {}),
        # who wrote it, only when told: `steward` marks a steward's hold — the controller never
        # converts an owner question against it (owner_questions.worker_wrote)
        **({"by": by} if by else {}),
        **({"blocked_class": blocked_class} if blocked_class is not None else {}),
        **({"class_given": class_given} if class_given is not None else {}),
        **({"class_check": class_check} if class_check is not None else {}),
        **({"run_id": run_id} if isinstance(run_id, str) and run_id else {}),
        **(extra or {}),
    }
    if pins and record["branch"] == branch and _capture_checkout(root) == checkout:
        record.update(pins)
    return record


MAX_REPORT_LINES = 500
MAX_REPORT_BYTES = 512 * 1024


def _report_lines(text: str) -> list[str]:
    return text.removesuffix("\n").split("\n") if text else []


def _trim_reports(path: Path) -> None:
    """Keep `reports.jsonl` bounded in lines and bytes so sync blobs never grow unboundedly."""
    try:
        size = path.stat().st_size
    except OSError:
        return
    if size == 0:
        return
    try:
        with path.open(encoding="utf-8", errors="replace", newline="") as stream:
            lines = [line.removesuffix("\r") for line in _report_lines(stream.read())]
    except OSError:
        return
    if len(lines) <= MAX_REPORT_LINES and size <= MAX_REPORT_BYTES:
        return
    kept = lines[-MAX_REPORT_LINES:]
    while len(kept) > 1 and sum(len(ln.encode("utf-8")) + 1 for ln in kept) > MAX_REPORT_BYTES:
        kept.pop(0)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def _append_report(p: Path, record: dict) -> None:
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    _trim_reports(p)


class ReportReadError(ValueError):
    """A report snapshot cannot be used for a decision."""


def _parse(text: str, host: str | None, *, strict: bool = False) -> list[dict]:
    """Parse physical JSONL records, keeping legacy rows without an epoch."""
    out: list[dict] = []
    for index, line in enumerate(_report_lines(text), 1):
        try:
            rec = json.loads(line)
            if not isinstance(rec, dict):
                raise ValueError("expected an object")
            worker, epoch = rec.get("worker"), rec.get("epoch", 0)
            if not isinstance(worker, str) or not worker:
                raise ValueError("invalid worker")
            if (not isinstance(epoch, (int, float)) or isinstance(epoch, bool)
                    or (isinstance(epoch, float) and not math.isfinite(epoch))):
                raise ValueError("invalid epoch")
            if rec.get("state") not in STATES:
                raise ValueError("invalid state")
        except ValueError as exc:
            if strict:
                raise ReportReadError(f"line {index}: {exc}") from exc
            continue
        rec.setdefault("host", host or "?")
        out.append(rec)
    return out


def _checked_git(root: Path, *args: str) -> str:
    try:
        env = {k: v for k, v in os.environ.items()
               if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")}
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=10,
                           env={**env, "GIT_TERMINAL_PROMPT": "0"})
        if r.returncode or r.stderr:
            raise ReportReadError(f"git {args[0]}: {r.stderr.decode('utf-8', 'replace').strip() or r.returncode}")
        return r.stdout.decode("utf-8")
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError) as exc:
        raise ReportReadError(f"git {args[0]}: {exc}") from exc


def strict_report_sources(root: Path, *, remote: bool = False) -> dict[str, list[dict]]:
    """Read ordered rows per source, with the local file taking precedence for this host."""
    common = _checked_git(root, "rev-parse", "--git-common-dir").removesuffix("\n")
    if not common or "\0" in common:
        raise ReportReadError("cannot resolve the Git common directory for reports")
    p = root / common / REPORTS_DIR / REPORTS_FILE
    local_host = host_name()
    sources: dict[str, list[dict]] = {str(p): []}
    try:
        if not stat.S_ISREG(p.stat().st_mode):
            raise ReportReadError("expected a regular file")
        with p.open(encoding="utf-8", newline="") as stream:
            sources[str(p)] = _parse(stream.read(), local_host, strict=True)
    except FileNotFoundError as exc:
        if p.is_symlink() or (p.parent.is_symlink() and not p.parent.exists()):
            raise ReportReadError(f"{p}: {exc}") from exc
    except (OSError, ValueError) as exc:
        raise ReportReadError(f"{p}: {exc}") from exc
    if not remote:
        return sources

    refs = _checked_git(root, "for-each-ref", "--format=%(refname) %(objectname)", REPORT_REFS + "/")
    for line in _report_lines(refs):
        ref, sep, oid = line.partition(" ")
        host = ref.removeprefix(REPORT_REFS + "/")
        if (not sep or host == ref or not host or "/" in host or ref in sources
                or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid)):
            raise ReportReadError("invalid published report ref listing")
        if host == local_host:
            continue
        try:
            sources[ref] = _parse(_checked_git(root, "cat-file", "blob", oid), host, strict=True)
        except ReportReadError as exc:
            raise ReportReadError(f"{ref}: {exc}") from exc
    return sources


def read_reports(root: Path, *, remote: bool = False, strict: bool = False) -> list[dict]:
    """Read local and optionally published reports, in their usual precedence order."""
    if strict:
        return [r for source in strict_report_sources(root, remote=remote).values() for r in source]
    p = reports_path(root)
    out: list[dict] = []
    if p is not None and p.is_file():
        with p.open(encoding="utf-8", errors="replace", newline="") as stream:
            out = _parse(stream.read(), host_name())
    if remote:
        try:
            refs = _git(root, "for-each-ref", "--format=%(refname)", REPORT_REFS + "/")
        except UnicodeDecodeError:
            return out
        for ref in refs.splitlines():
            host = ref.rsplit("/", 1)[-1]
            if host == host_name():
                continue
            out += _parse(_git(root, "cat-file", "-p", ref, errors="replace"), host)
    return out


_GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0")


def _run(argv: list[str], timeout: float = 60) -> bool:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              env=_GIT_ENV).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def fetch_reports(root: Path, remote: str = "origin", timeout: float = 60) -> bool:
    """Fetch every host's published reports; `timeout` bounds the call in seconds (dispatch asks
    with 15 before it counts the work in progress). `--prune` removes stale host refs deleted
    on the remote."""
    return _run(["git", "-C", str(root), "fetch", "--quiet", "--prune", remote,
                 REPORT_REFSPEC], timeout)


def sync_reports(root: Path, remote: str = "origin", timeout: float = 60) -> bool:
    """Publish this host's reports file as a blob ref on the remote — the whole file, which only
    grows, so a later sync carries every earlier line. `timeout` bounds each git call."""
    p = reports_path(root)
    if p is None or not p.is_file():
        return False
    blob = _git(root, "hash-object", "-w", str(p))
    if not blob:
        return False
    ref = f"{REPORT_REFS}/{host_name()}"
    if not _run(["git", "-C", str(root), "update-ref", ref, blob], timeout):
        return False
    return _run(["git", "-C", str(root), "push", "--quiet", "--force", remote, f"{ref}:{ref}"], timeout)


def publish_if_steered(root: Path, timeout: float = 15) -> bool | None:
    """Publish this host's reports when the mandate sets `steering`: the WIP count of the
    other host (`tower.in_progress`) sees a `done` only once it is published. None when
    there is no steering block (nothing to publish for); else whether the sync went through."""
    try:
        from mandate import holds_wip, steering  # noqa: PLC0415 — the block's one reader
        conf, _problems = steering(root)
    except Exception:  # noqa: BLE001 — bookkeeping: an unreadable mandate publishes nothing
        return None
    if not holds_wip(conf):
        return None
    return sync_reports(root, timeout=timeout)


def pushed_refusal(root: Path, remote: str = "origin") -> str | None:
    """Why a `pushed` report would be false right now — None when it is true."""
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if not branch or branch == "HEAD":
        return "HEAD is detached — `pushed` names a branch"
    head = _git(root, "rev-parse", "HEAD")
    line = _git(root, "ls-remote", "--heads", remote, branch)
    on_origin = line.split()[0] if line else ""
    if not on_origin:
        return f"{branch} is not on {remote} (or {remote} is unreachable) — push first"
    if on_origin != head and subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", head, on_origin],
            capture_output=True).returncode != 0:
        return f"{branch} has commits that are not on {remote} — push first"
    base = os.environ.get("PROCESS_PHASE_BASE", "").strip()
    if base and on_origin == base:
        return (f"no new commit on {remote}/{branch} since this phase started ({base[:10]}) — "
                f"commit and push the phase's work first")
    return None


# `done` and `idle` may name a branch that is gone: the merge deleted it before the worker
# said so (`finish`, `commands/report.md`) — for a name dispatch or a former report knows
_AFTER_THE_BRANCH = ("done", "idle")


def _is_branch(root: Path, name: str) -> bool:
    """A local branch `name`, or a remote-tracking `<remote>/name`. `HEAD` is none:
    a detached checkout names no branch, and `<remote>/HEAD` is a pointer."""
    if not name or name == "HEAD":
        return False
    if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}^{{commit}}"):
        return True
    tracking = _git(root, "for-each-ref", "--format=%(refname)", "refs/remotes/")
    return any(ref.removeprefix("refs/remotes/").partition("/")[2] == name for ref in tracking.splitlines())


def _known_worker(root: Path, name: str) -> bool:
    """A name dispatch placed issues on (`phases/branches.json`) or a former report carries
    — this host's or a fetched one."""
    if any(rec.get("worker") == name for rec in read_reports(root, remote=True)):
        return True
    from dispatch import BRANCH_INDEX, DISPATCH_DIR, common_dir  # late: dispatch imports this module
    try:
        index = json.loads((common_dir(root) / DISPATCH_DIR / "phases" / BRANCH_INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(index, dict) and name in index


def worker_refusal(root: Path, state: str, worker: str) -> str | None:
    """Why `worker` cannot carry this report — None when it may. The train, the tower and
    dispatch find a worker's reports by `worker == branch`; a report under another name is
    never read."""
    if _is_branch(root, worker) or (state in _AFTER_THE_BRANCH and worker != "HEAD"
                                    and _known_worker(root, worker)):
        return None
    return f"worker {worker} is no branch — the train and the tower match reports by branch"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="report.py", description=__doc__.split("\n\n")[0])
    p.add_argument("state", choices=STATES)
    p.add_argument("--issue", type=int)
    p.add_argument("--note", default="")
    p.add_argument("--class", dest="cls", choices=CLASSES,
                   help="blocked only: decision (owner choice), form (invalid form), red (gate or review), "
                        "wait (dependency), infra (infrastructure), other")
    p.add_argument("--worker", help="the branch (default: PROCESS_WORKER or the current branch); it must "
                                     "be a local or remote-tracking branch — `done` and `idle` also take a "
                                     "deleted one that dispatch or a former report knows")
    p.add_argument("--model", help="the model doing this phase (default: PROCESS_MODEL) — what the KPIs cut by")
    p.add_argument("--effort", help="the reasoning effort of this phase's cell (default: PROCESS_EFFORT)")
    p.add_argument("--execution", choices=EXECUTION,
                   help="the packet's mode — delegated to a subagent or kept in this session (`/execute`)")
    p.add_argument("--usage", help="this phase's tokens where no transcript records them: "
                                    "input=<n>,cached=<n>,output=<n>[,cost_usd=<x>]")
    p.add_argument("--by", choices=("worker", "steward"),
                   help="who writes this line (optional): `steward` marks a steward's hold on a worker's "
                        "branch — the controller never converts an owner question against it")
    p.add_argument("--root", default=".")
    p.add_argument("--force", action="store_true",
                   help="record `pushed` without the origin check (marked unverified)")
    p.add_argument("--sync", action="store_true",
                   help="publish this host's reports to origin (refs/process/reports/<host>)")
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    checkout = _capture_checkout(root)
    if (a.state == "blocked" and (a.cls is None or not a.note.strip())
            or a.state != "blocked" and a.cls is not None):
        why = ("a `blocked` without its class and why" if a.state == "blocked"
               else "`--class` outside a `blocked`")
        print(f"report: refusing {why} — run: uv run scripts/process/report.py blocked "
              f"--class <{'|'.join(CLASSES)}> --note \"<what blocks, what would unblock it>\""
              + (f" --issue {a.issue}" if a.issue is not None else ""), file=sys.stderr)
        return 2
    if a.effort is not None and a.effort not in efforts():
        print(f"report: --effort {a.effort!r} is not one of {', '.join(efforts())}", file=sys.stderr)
        return 2
    usage = None
    if a.usage:
        try:
            usage = parse_usage(a.usage)
        except ValueError as exc:
            print(f"report: --usage {exc}", file=sys.stderr)
            return 2
    worker = a.worker or os.environ.get("PROCESS_WORKER") or checkout[0] or default_worker(root)
    if _git(root, "rev-parse", "--git-dir"):  # outside a clone, write_report names that
        refused = worker_refusal(root, a.state, worker)
        if refused:
            print(f"report: {refused}", file=sys.stderr)
            return 2
    note = a.note
    if a.state == "pushed":
        why = pushed_refusal(root)
        if why and not a.force:
            print(f"report: refusing `pushed` — {why}", file=sys.stderr)
            return 2
        if why:
            note = f"[unverified: {why}] {note}".strip()
    if a.state == "planned":
        why = _open_decision_refusal(root, worker, checkout)
        if why:
            print(f"report: refusing `planned` — {why}", file=sys.stderr)
            return 2
    fields = {"blocked_class": a.cls}
    if a.state == "blocked":
        fields.update(_question_class(root, worker, checkout, a.cls))
    rec = write_report(root, a.state, issue=a.issue, note=note, worker=worker, model=a.model, effort=a.effort,
                       execution=a.execution, usage=usage, by=a.by, _checkout=checkout, **fields)
    print(f"report: {rec['worker']}@{rec['host']} → {rec['state']}"
          + (f" #{rec['issue']}" if rec["issue"] else "") + (f" — {rec['note']}" if rec["note"] else ""))
    if a.sync or os.environ.get("PROCESS_REPORT_SYNC") == "1":
        print("report: published to origin" if sync_reports(root)
              else "report: publish to origin failed (kept locally; the tower reads it on this host)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
