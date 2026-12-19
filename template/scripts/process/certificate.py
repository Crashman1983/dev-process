#!/usr/bin/env python3
"""Tree certificates: evidence paid once, read by every later check of the
same tree (`docs/process/testing.md`, "Pay once, transfer").

A certificate says: on this tree, this evidence ran green. Two kinds:
`push` (the selected tests of a branch, `test_select.py run --certify`) and
`merge` (the train's full suite, or `finish.py --tests` with the configured
`merge_suite`). A branch push accepts either; a merge push only `merge`.

Key: the evidence tree — HEAD's tree without the bookkeeping paths
(`.process-work/`), so an attest or journal commit on a green tree keeps its
certificate — plus a hash of what ran (the suite command, the stack
configuration). Stored in `<git-common-dir>/process-certificates/<kind>/`:
every worktree of a clone sees it, the train's included; another clone pays
its own.

Written only when the run proves something about the tree: clean before and
after (no tracked change, no untracked file git does not ignore — a stray
`conftest.py` would otherwise steer what ran), the tree unchanged, and no
variable from the environment that changes the command (`MAKEFLAGS` with an
assignment overrides a Makefile's `:=` pins; the project lists its own in
`certificate_env`). Threat model as downstream #2474: accidents, not an
attacker — whoever can write the common dir can push code. Known limit: an
ignored file (also via `.git/info/exclude`) is invisible to `git status`.
Every hit is printed with who wrote the certificate, when, and for what.

A run that healed (#490, `flakes.py`) certifies like any other — the evidence
string is the same, so a retried certificate is found by the same lookup — and
its record carries `retried` (the healed test ids, or `stage:<name>` / `suite`
for a whole re-run) and `first_log` (the tail of the red first run, under
`logs/`); a re-run after host load also carries `reason: "load"` and `load`
(peak, mean, CPUs; #501). With a remote test lane (`lane_suffix`) the
evidence names the lane host and its fingerprint: a run on another host is
other evidence, and a run whose host changed under it certifies nothing.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_review import BOOKKEEPING  # noqa: E402  (one owner of the bookkeeping paths)
from flakes import SELECT_ENV  # noqa: E402
from process_git import git_environment  # noqa: E402

KINDS = ("push", "merge")
KEPT = 200
STORE = "process-certificates"
LOGS = "logs"  # in the store: the first-run logs of retried certificates
LOG_BYTES = 1 << 20  # the tail of a first run that is kept
LOG_GRACE_S = 3600  # an unreferenced log younger than this may still be on its way to a record
LOG_AGE_S = 30 * 86400  # without `fcntl` (no lock, no reference sweep) logs go by age
LANE_CACHE = ("process-lanes", "remote")  # in the common dir: one `<lane>.json` per remote lane
_UNSET = object()


def _git(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(root), "--no-optional-locks", *args],
                              capture_output=True, timeout=120, env=env or git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 127, b"", str(exc).encode())


MERGE_SCOPE_TIMEOUT_S = 60
RUN_STAGES = ("merge-suite", "stages")  # in the git dir: the stages the merge suite ran (testing.md)


def run_stages(root: Path) -> list[str] | None:
    """The stages the last merge-suite run in `root` ran — the `stages` file its
    merge suite wrote — or None when it cannot be read. The one reader: the train's
    stage times and the certificate's scope both ask here, so what ran is one fact."""
    r = _git(root, "rev-parse", "--absolute-git-dir")
    if r.returncode != 0:
        return None
    try:
        return (Path(r.stdout.decode().strip()).joinpath(*RUN_STAGES)).read_text(encoding="utf-8").split()
    except (OSError, ValueError):  # not there, or not text: unknown
        return None


def _run_folder(root: Path) -> Path | None:
    r = _git(root, "rev-parse", "--absolute-git-dir")
    if r.returncode != 0:
        return None
    return Path(r.stdout.decode().strip()).joinpath(*RUN_STAGES[:-1])


FRESH_SLACK_S = 1.0  # a file system stamps mtimes coarser than time.time() (m1)


def clear_run(root: Path, keep: str | None = None) -> bool:
    """Removes what an earlier merge-suite run in `root` left — the `stages` file, the
    `<stage>.time` markers and the `<stage>.retry` records — before a writer starts the
    suite, so the `stages` file `run_evidence` trusts is this run's: a leftover wider one
    would otherwise certify a narrower run (plan review). Called before every attempt
    (#490): True when nothing of an earlier attempt is left, False when a file stayed —
    the caller then certifies nothing, since a stale green marker could pass for fresh.
    Also every `heal-<attempt>/` folder of the narrowed re-run (#490) except `keep`: a
    sidecar of another attempt never counts for this one."""
    folder = _run_folder(root)
    if folder is None:
        return False
    complete = True
    for f in [folder / RUN_STAGES[-1], *folder.glob("*.time"), *folder.glob("*.retry")]:
        try:
            f.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            complete = False
    for d in folder.glob("heal-*"):
        if d.name == keep:
            continue
        try:
            if d.is_symlink() or not d.is_dir():
                d.unlink()
            else:
                shutil.rmtree(d)
        except FileNotFoundError:
            pass
        except OSError:
            complete = False
    return complete


def stage_markers(root: Path) -> dict[str, tuple[float, float, int, float]] | None:
    """The `<stage>.time` markers of the last merge-suite run: stage → (start, end,
    exit, marker mtime). None when the `stages` file cannot be read; a stage without a
    readable marker is missing from the map."""
    folder = _run_folder(root)
    stages = run_stages(root)
    if folder is None or stages is None:
        return None
    out = {}
    for stage in stages:
        marker = folder / f"{stage}.time"
        try:
            start, end, code = marker.read_text(encoding="utf-8").split()[:3]
            out[stage] = (float(start), float(end), int(code), marker.stat().st_mtime)
        except (OSError, ValueError):
            continue
    return out


def healed_complete(root: Path, since: float, *, expected: set[str] | None = None) -> bool:
    """Every stage the run named has a marker written at or after `since` (this
    attempt's start) with exit 0: the positive evidence a healed run certifies on."""
    stages = run_stages(root)
    marks = stage_markers(root)
    if not stages or marks is None:
        return False
    if expected is not None and (len(stages) != len(expected) or set(stages) != expected):
        return False
    return all(s in marks and marks[s][2] == 0 and marks[s][3] >= since - FRESH_SLACK_S for s in stages)


def merge_evidence(root: Path, suite: str, scope_argv: list[str] | None, *,
                   ran_stages: list[str] | None = None) -> str | None:
    """What a `merge` certificate must have run: the suite command, plus — when the
    project configures `merge_scope` — the stages that were selected for it. A narrower
    run is thereby a different evidence string and never satisfies a fuller one.

    The one owner: the writers (`train.py`, `finish.py`) pass `ran_stages`, read from the
    run itself; a reader (the hook) passes none and gets the scope its own selector
    would choose now. None means "scope unknown" — no certificate is written and none
    is looked up, so two sides that both failed to find out can never agree on it."""
    suite = suite.strip()
    lanes = lane_suffix(root)
    if lanes is None:  # a remote lane whose host cannot be named: unknown evidence
        return None
    if not scope_argv:
        return suite + lanes
    if ran_stages is None:
        try:
            done = subprocess.run(scope_argv, cwd=str(root), capture_output=True, text=True,
                                  timeout=MERGE_SCOPE_TIMEOUT_S, env=git_environment())
        except (OSError, ValueError, subprocess.TimeoutExpired):  # ValueError: output not UTF-8
            return None
        if done.returncode != 0:
            return None
        ran_stages = done.stdout.split()
    scope = " ".join(sorted(set(ran_stages)))
    return f"{suite}\nscope={scope}{lanes}" if scope else None


def run_evidence(root: Path, suite: str, scope_argv: list[str] | None) -> str | None:
    """The evidence a writer certifies: the suite plus the scope the run itself wrote
    (`run_stages`). With `merge_scope` configured and no `stages` file the scope is
    unknown — None, never recomputed (downstream: a recomputed scope
    certified a run the selector had narrowed after it ran). Readers keep `merge_evidence`."""
    ran = run_stages(root)
    if scope_argv and ran is None:
        return None
    return merge_evidence(root, suite, scope_argv, ran_stages=ran)


def evidence_hash(evidence: str) -> str:
    """16 hex digits naming what ran — the train's suite memo uses the same."""
    return hashlib.sha256(evidence.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _evidence_tree_legacy(root: Path) -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        env = {**git_environment(), "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        if _git(root, "read-tree", "HEAD", env=env).returncode != 0:
            return None
        if _git(root, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", BOOKKEEPING,
                env=env).returncode != 0:
            return None
        r = _git(root, "write-tree", env=env)
    out = r.stdout.decode().strip()
    return out if r.returncode == 0 and out else None


def evidence_tree(root: Path) -> str | None:
    """HEAD's tree without the bookkeeping paths; None when git cannot tell.
    Computes the bit-identical git tree OID from one read-only `git ls-tree -z HEAD`
    (no temp index, no loose tree objects in `.git/objects/` — v2.105 P3.3)."""
    top = BOOKKEEPING.rstrip("/")
    if "/" in top or not top:
        return _evidence_tree_legacy(root)
    r = _git(root, "ls-tree", "-z", "HEAD")
    if r.returncode != 0:
        return None
    top_b = top.encode("utf-8")
    body = bytearray()
    oid_len = 0
    for rec in r.stdout.split(b"\0"):
        if not rec:
            continue
        meta, sep, name = rec.partition(b"\t")
        if not sep:
            return None
        parts = meta.split(b" ")
        if len(parts) != 3:
            return None
        mode, _typ, oid = parts
        if not oid_len:
            oid_len = len(oid)
        if name == top_b:
            continue
        try:
            raw_oid = bytes.fromhex(oid.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            return None
        body += mode.lstrip(b"0") + b" " + name + b"\0" + raw_oid
    if not oid_len:
        # empty commit (0 entries): check HEAD OID length to pick sha1 vs sha256
        head = _git(root, "rev-parse", "--verify", "HEAD")
        if head.returncode != 0:
            return None
        oid_len = len(head.stdout.strip())
    hasher = hashlib.sha256 if oid_len == 64 else hashlib.sha1
    return hasher(f"tree {len(body)}\0".encode("ascii") + bytes(body)).hexdigest()


def clean_tree_problem(root: Path) -> str | None:
    """Why the worktree is no clean image of HEAD, or None. `git status`
    failing is a problem too — an unread status is no clean one."""
    r = _git(root, "status", "--porcelain", "-z", "--untracked-files=normal")
    if r.returncode != 0:
        return f"git status failed: {r.stderr.decode(errors='replace').strip() or r.returncode}"
    entries = [e for e in r.stdout.decode("utf-8", "surrogateescape").split("\0") if e]
    if entries:
        shown = ", ".join(e[3:] for e in entries[:3]) + (", …" if len(entries) > 3 else "")
        return f"the worktree is not clean ({shown})"
    return None


# make flags that change which recipes run, or override the Makefile's pins: a run
# under them proves nothing about the suite (downstream #2149). One letter each in
# the dashless cluster make exports first (`make -i -s` → `MAKEFLAGS=is`) or as `-x`.
# `-k` is not among them: keep-going runs the remaining targets after a failure and
# still exits non-zero, so it hides nothing — `make -k test-merge` runs every stage
# once, and a suite run that way is the suite (downstream #2631)
_MAKE_ALTERING = set("inqteoE")
# short flags whose value follows in the same word (`-j4`, `-Otarget`): the rest is no flag
_MAKE_VALUED = set("jlIWCOf")
# long options a run may carry and still be the suite: they shape output, jobs or
# the directory, never which recipes run. Anything else is refused — make accepts
# any unambiguous abbreviation (`--keep-go`, `--env`), so a deny list cannot hold;
# only the exact names below pass
_MAKE_SHAPING_LONG = {"--no-print-directory", "--print-directory", "--jobserver-auth", "--jobserver-fds",
                      "--jobs", "--load-average", "--max-load", "--output-sync", "--debug", "--trace",
                      "--include-dir", "--directory", "--silent", "--quiet", "--no-silent",
                      "--warn-undefined-variables", "--no-builtin-rules", "--no-builtin-variables",
                      "--keep-going", "--no-keep-going", "--stop"}


def _makeflags_problem(flags: str) -> str | None:
    words = flags.split()
    for i, word in enumerate(words):
        if word == "--":  # what follows are variable assignments
            return "MAKEFLAGS carries a variable assignment — it overrides the Makefile's pins"
        if "=" in word and not word.startswith("-"):
            return "MAKEFLAGS carries a variable assignment — it overrides the Makefile's pins"
        if word.startswith("--"):
            if word.split("=", 1)[0] not in _MAKE_SHAPING_LONG:
                return (f"MAKEFLAGS carries `{word.split('=', 1)[0]}` — not an option known to leave "
                        f"the suite's run unchanged")
            continue
        if not (word.startswith("-") or i == 0):
            continue  # a value of the flag before it
        for letter in word.lstrip("-"):
            if letter in _MAKE_ALTERING:
                return f"MAKEFLAGS carries `-{letter}` — it changes what the suite runs"
            if letter in _MAKE_VALUED:
                break
    return None


# the flags under which make runs no recipe and still exits 0: a run under them
# proves nothing at all (#265) — stricter than "may have changed what ran"
_MAKE_NOOP = set("nqt")
_MAKE_NOOP_LONG = {"--just-print", "--dry-run", "--recon", "--question", "--touch"}


def _make_env() -> list[tuple[str, str]]:
    """Both variables GNU make reads its flags from (GNUMAKEFLAGS first, then MAKEFLAGS)."""
    return [(name, os.environ.get(name, "")) for name in ("GNUMAKEFLAGS", "MAKEFLAGS")]


def noop_problem() -> str | None:
    """Why a make run under this environment cannot have run its recipes, or None —
    `make -n` exits 0 having run nothing; a test run under it is no run (#265). Other
    altering flags and variables are `env_problem`'s: they deny a certificate, but the
    run happened."""
    for name, flags in _make_env():
        words = flags.split()
        for i, word in enumerate(words):
            if word == "--":
                break  # variable assignments follow
            if word.startswith("--"):
                if any(word.split("=", 1)[0] == o or (len(word) > 3 and o.startswith(word.split("=", 1)[0]))
                       for o in _MAKE_NOOP_LONG):
                    return f"{name} carries `{word}` — make runs no recipe under it"
                continue
            if not (word.startswith("-") or i == 0) or "=" in word:
                continue
            for letter in word.lstrip("-"):
                if letter in _MAKE_NOOP:
                    return f"{name} carries `-{letter}` — make runs no recipe under it"
                if letter in _MAKE_VALUED or letter in "oW":  # `-ofile`, `-Wfile`: the rest is a file name
                    break
    return None


def env_problem(names: list[str] | tuple[str, ...] = ()) -> str | None:
    """Why the environment may have changed what ran, or None."""
    for name, flags in _make_env():
        problem = _makeflags_problem(flags)
        if problem:
            return problem.replace("MAKEFLAGS", name, 1)
    for name in names:
        if os.environ.get(name):
            return f"{name} is set — it changes what the tests run"
    return None


def _common(root: Path) -> Path | None:
    r = _git(root, "rev-parse", "--git-common-dir")
    if r.returncode != 0:
        return None
    common = Path(r.stdout.decode().strip())
    common = common if common.is_absolute() else root / common
    try:
        return common.resolve()  # one spelling for every caller: logs are named by it
    except (OSError, RuntimeError):
        return common.absolute()


def _store(root: Path, kind: str) -> Path | None:
    if kind not in KINDS:
        raise ValueError(f"no certificate kind {kind!r}")
    common = _common(root)
    return None if common is None else common / STORE / kind


def _remote_lanes(root: Path) -> dict[str, dict] | None:
    """The configured lanes that run on another host (`host` set); None when the
    configuration cannot be read — it might name one."""
    import testing_config  # noqa: PLC0415
    try:
        cfg = testing_config.load(root) or {}
    except testing_config.ConfigError:
        return None
    return {name: spec for name, spec in (cfg.get("lanes") or {}).items()
            if isinstance(spec, dict) and spec.get("host")}


def lane_profile(spec: dict) -> str:
    """What a remote lane's cached fingerprint was taken for: a changed requirement,
    tool list or setup makes the cache stale. One owner: `lane.profile`, which
    writes the cache this reads (a second hash here drifted at the v2.117 merge)."""
    import lane  # noqa: PLC0415
    return lane.profile(spec)


def lane_suffix(root: Path) -> str | None:
    """The evidence part a remote test lane adds (A1): "" with no host lane or with
    `PROCESS_LANE_HERE` set to 1/true/yes (None for any other non-empty value); else `\nlanes=` and the sorted `<lane>@<host>:<fp>` read
    from the lane's cache (`<common>/process-lanes/remote/<lane>.json`), valid only when
    its host, remote root and profile match the configuration. None when any is missing
    or stale: the host is unknown, and unknown evidence certifies nothing."""
    lanes = _remote_lanes(root)
    if lanes is None:
        return None
    here = os.environ.get("PROCESS_LANE_HERE")
    if here:  # G3: only an explicit truthy value means "ran here"; anything else is unknown
        return "" if here in ("1", "true", "yes") else None
    if not lanes:
        return ""
    common = _common(root)
    if common is None:
        return None
    parts = []
    for name, spec in sorted(lanes.items()):
        try:
            cache = json.loads(common.joinpath(*LANE_CACHE, f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        fp = cache.get("fp") if isinstance(cache, dict) else None
        if not isinstance(fp, str) or not fp.strip() or " " in fp or cache.get("host") != spec.get("host") \
                or cache.get("remote_root") != spec.get("remote_root") or cache.get("profile") != lane_profile(spec):
            return None
        parts.append(f"{name}@{spec['host']}:{cache['fp']}")
    return "\nlanes=" + " ".join(parts)


@contextlib.contextmanager
def _locked(root: Path):
    """The store lock: log creation, publishing, rotation and the log sweep run under
    it, so a sweep never removes a log a concurrent writer is about to reference.
    Without `fcntl` (Windows) there is no lock — certificates are a Unix host's."""
    common = _common(root)
    try:
        import fcntl
    except ImportError:
        fcntl = None
    if common is None or fcntl is None:
        yield
        return
    lock = common / STORE / ".lock"
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _logs_dir(root: Path) -> Path | None:
    common = _common(root)
    return None if common is None else common / STORE / LOGS


def store_log(root: Path, attempt: str, text: str) -> tuple[str | None, str | None]:
    """Keeps the last LOG_BYTES of a red first run as `logs/<attempt>-<ns>-<pid>.log`:
    (path, None), or (None, why) when it cannot be written — the run still
    certifies, its record then says the log is unavailable."""
    logs = _logs_dir(root)
    if logs is None:
        return None, "git cannot name the common dir"
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in attempt) or "attempt"
    # unique per call: a recycled pid or two heals under one train stamp must not
    # overwrite a log an older certificate names
    safe = f"{safe[:80]}-{time.time_ns()}-{os.getpid()}"
    data = text.encode("utf-8", "replace")[-LOG_BYTES:]
    path = logs / f"{safe}.log"
    try:
        with _locked(root):
            logs.mkdir(parents=True, exist_ok=True)
            tmp = logs / f".{path.name}.{os.getpid()}.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, path)
    except OSError as exc:
        return None, f"cannot write the first-run log: {exc}"
    return str(path), None


def find(root: Path, kinds: tuple[str, ...], evidence: dict[str, str], tree: str | None = None,
         reader: dict | None = None) -> dict | None:
    """The first certificate of `kinds` for the evidence tree, as its record
    (kind, writer, time, evidence); None when there is none or git cannot tell.
    `evidence` maps each kind to what it must have run. Under `checks.receipt_binding`
    (v2.135 I4) every hit passes the one predicate (`receipts.reusable`); the flag is read
    here, and `reader` only supplies the reader's comparison range (`receipts.reader_of`),
    so a caller that passes none is bound, not fail-open."""
    tree = tree or evidence_tree(root)
    if not tree:
        return None
    import receipts  # noqa: PLC0415
    bound = receipts.bound(root, reader)
    for kind in kinds:
        store = _store(root, kind)
        if store is None or kind not in evidence:
            continue
        path = store / f"{tree}-{evidence_hash(evidence[kind])}"
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("tree") == tree:
            if bound:
                ok, why = receipts.reusable(record, reader or {})
                if not ok:
                    print(f"certificate: {kind} certificate of tree {tree[:12]} — {why}", file=sys.stderr)
                    continue
            return {**record, "kind": kind}
    return None


def describe(record: dict) -> str:
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(record.get("time") or 0)))
    selected = " (selected tests only — not a full run)" if is_selected(record.get("evidence")) else ""
    text = (f"{record.get('kind')} certificate{selected} of tree {str(record.get('tree'))[:12]} "
            f"(by {record.get('writer') or '?'}, {when}: {record.get('evidence') or '?'})")
    retried = record.get("retried")
    if retried:
        ids = ", ".join(str(i) for i in retried)
        log = record.get("first_log")
        first = (f"first run: {log}" if log else
                 f"first run log unavailable: {record.get('first_log_error') or 'not written'}")
        load = record.get("load") if record.get("reason") == "load" else None
        why = ""
        if record.get("reason") == "load":
            why = (f" (load: peak {load['peak']:.1f}/CPU, mean {load['mean']:.1f}/CPU)" if isinstance(load, dict)
                   and isinstance(load.get("peak"), (int, float)) and isinstance(load.get("mean"), (int, float))
                   else " (load)")
        text += f" — retried{why}: {ids} ({first})"
    hosts = record.get("hosts")
    if hosts:
        text += " on " + ", ".join(str(h) for h in hosts)
    return text


def write(root: Path, kind: str, evidence: str, *, before_tree: str | None, writer: str,
          env_names: list[str] | tuple[str, ...] = (), retried: list[str] | None = None,
          first_log: str | None = None, first_log_error: str | None = None,
          before_suffix=_UNSET, hosts: list[str] | None = None, reason: str | None = None,
          load: dict | None = None, attribution: dict | None = None) -> tuple[bool, str]:
    """Certify the evidence tree for `evidence` when the run proved it:
    (True, path) or (False, why not). `before_tree` is the evidence tree the
    caller saw before its run, with a clean worktree.

    `retried` and `first_log` (#490) are record fields, never evidence: a healed run
    names the ids it re-ran and where its first run's tail is kept. `before_suffix`
    (A2) is the `lane_suffix` the caller saw before its run: None, or a different
    suffix now, certifies nothing. `hosts` names where the run ran. `reason` "load" and
    `load` (`{peak, mean, cpus}`, v2.119 T): the green came from a quiet re-run after a red
    under host load — refused without `retried` (fails closed: never a plain-looking green)."""
    if SELECT_ENV in os.environ:
        return False, "a selected run certifies only through the train's selection evidence"
    if (reason or load) and not retried:
        return False, "a load reason needs the retried ids or stages"
    tree = evidence_tree(root)
    if not tree or not before_tree:
        return False, "git cannot name the tree"
    if tree != before_tree:
        return False, f"the tree changed during the run ({before_tree[:12]} → {tree[:12]})"
    if before_suffix is not _UNSET:
        now = lane_suffix(root)
        if before_suffix is None or now is None:
            return False, "the lane host is unknown — no certificate"
        if now != before_suffix:
            return False, "the lane host changed during the run"
    problem = clean_tree_problem(root) or env_problem(env_names)
    if problem:
        return False, problem
    store = _store(root, kind)
    if store is None:
        return False, "git cannot name the common dir"
    record = {"tree": tree, "writer": writer, "time": time.time(), "evidence": evidence,
              "head": _git(root, "rev-parse", "HEAD").stdout.decode().strip()}
    if retried:
        record["retried"] = list(retried)
        record["first_log"] = first_log
        if first_log is None:
            record["first_log_error"] = first_log_error or "not written"
    if reason:
        record["reason"] = reason
    if load:
        record["load"] = dict(load)
    if hosts:
        record["hosts"] = list(hosts)
    if attribution is not None:  # v2.135 I4: in the same atomic write as the green it binds
        record["attribution"] = dict(attribution)
    try:
        with _locked(root):
            store.mkdir(parents=True, exist_ok=True)
            path = store / f"{tree}-{evidence_hash(evidence)}"
            dropped = [_log_of(path)]  # a replaced record's log goes with it
            tmp = store / f".{path.name}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(tmp, path)
            dropped += _rotate(store)
            _sweep_logs(root, dropped)
    except OSError as exc:
        return False, f"cannot write the certificate: {exc}"
    return True, str(path)


def _log_of(path: Path) -> str | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record.get("first_log") if isinstance(record, dict) else None


def _sweep_logs(root: Path, dropped: list[str | None]) -> None:
    """Under the store lock: removes the logs of records that were replaced or rotated
    out, and orphans older than LOG_GRACE_S — never a log a remaining record names."""
    logs = _logs_dir(root)
    common = _common(root)
    if logs is None or common is None or not logs.is_dir():
        return
    try:
        import fcntl  # noqa: F401 — only its presence: without the lock no reference sweep
    except ImportError:
        now = time.time()
        for p in logs.iterdir():
            with contextlib.suppress(OSError):
                if now - p.stat().st_mtime > LOG_AGE_S:
                    p.unlink()
        return
    kept = set()
    for kind in KINDS:
        store = common / STORE / kind
        if not store.is_dir():
            continue
        for p in store.iterdir():
            if not p.name.startswith("."):
                log = _log_of(p)
                if log:
                    kept.add(Path(log).name)
    # by file name: the folder holds only these logs, and a record written through
    # another spelling of the root (relative, a symlink) names the same file
    gone = {Path(d).name for d in dropped if d}
    now = time.time()
    for p in logs.iterdir():
        if p.name in kept or p.name.startswith("."):
            continue
        with contextlib.suppress(OSError):
            if p.name in gone or now - p.stat().st_mtime > LOG_GRACE_S:
                p.unlink()


def _rotate(store: Path) -> list[str | None]:
    """The newest KEPT stay; a concurrent rotation removing the same file is fine.
    Returns the first-run logs the removed records named."""
    files = []
    for p in store.iterdir():
        if p.name.startswith("."):
            continue
        with contextlib.suppress(OSError):
            files.append((p.stat().st_mtime, p))
    dropped = []
    for _mtime, p in sorted(files, reverse=True)[KEPT:]:
        log = _log_of(p)
        with contextlib.suppress(OSError):
            p.unlink()
            dropped.append(log)
    return dropped


def selection_evidence(base: str | None, selected, policy) -> str | None:
    """The evidence of a run that ran only `selected` (stack → sorted targets, or "full"):
    the full evidence `base` (`merge_evidence` for a reader, `run_evidence` for a writer)
    plus one `select=` line, so a selected run is never a full one (#226) and the train
    and the hook build the same string (#506). None when `base` is unknown."""
    if base is None:
        return None
    stacks: dict = {}
    for name, value in selected.items():
        if isinstance(value, str):
            if value != "full":
                raise ValueError(f"stack {name}: a selection is a list of targets or \"full\", not {value!r}")
            stacks[name] = "full"
        else:
            stacks[name] = sorted(set(value))
    canonical = json.dumps({"stacks": stacks, "policy": policy}, sort_keys=True, separators=(",", ":"))
    return f"{base}\nselect={hashlib.sha256(canonical.encode('utf-8', 'surrogateescape')).hexdigest()}"


def split_scope(evidence: str) -> tuple[str, frozenset[str] | None]:
    """The evidence without its `scope=` line, and the stages that line names (None
    without one) — the one place outside `merge_evidence` that reads the line."""
    lines = evidence.split("\n")
    stages = None
    rest = []
    for line in lines:
        if line.startswith("scope=") and stages is None and rest:
            stages = frozenset(line[len("scope="):].split())
            continue
        rest.append(line)
    return "\n".join(rest), stages

def is_selected(evidence: str | None) -> bool:
    return isinstance(evidence, str) and any(line.startswith("select=") for line in evidence.splitlines())


# --- v2.135 U3.7: the closing receipt of an umbrella (flag `umbrella.authoritative_integration`) ---
# Not a certificate kind: `find` never returns it, and nothing reuses it in place of a run
# (plan review B1 finding 7 — a suite may read `.process-work/`, which the evidence tree
# omits). It records that `finish --apply --tests` ran the configured suite green on exactly
# this commit (its whole tree, the policy included). Only the tower reads it, for which
# closing landing reached the target; the hook lets a closing push through only on the
# one-shot push authorization below (review r1 #1).
CLOSE = "close"


def write_close(root: Path, commit: str, *, stems: list[str], evidence: str, tree: str,
                before_suffix: str | None) -> tuple[bool, str]:
    """Record the green closing run of `commit` (whose full tree, `tree`, ran) — only when
    the lane fingerprint after the run is the one before it (`before_suffix`), as `write`."""
    common = _common(root)
    head = _git(root, "rev-parse", "HEAD").stdout.decode().strip()
    now_tree = _git(root, "rev-parse", "HEAD^{tree}").stdout.decode().strip()
    if common is None:
        return False, "git cannot name the common dir"
    if head != commit or now_tree != tree:
        return False, "the checkout moved during the run"
    now = lane_suffix(root)
    if before_suffix is None or now is None:
        return False, "the lane host is unknown — no closing receipt"
    if now != before_suffix:
        return False, "the lane host changed during the run"
    if problem := clean_tree_problem(root):
        return False, problem
    store = common / STORE / CLOSE
    record = {"commit": commit, "tree": tree, "stems": sorted(stems), "evidence": evidence,
              "writer": "finish --apply --tests", "time": time.time()}
    try:
        with _locked(root):
            store.mkdir(parents=True, exist_ok=True)
            tmp = store / f".{commit}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(tmp, store / commit)
            _rotate(store)
    except OSError as exc:
        return False, f"cannot write the closing receipt: {exc}"
    return True, str(store / commit)


def closes(root: Path) -> list[dict]:
    """Every closing receipt of this clone (newest first); unreadable ones are skipped."""
    common = _common(root)
    store = None if common is None else common / STORE / CLOSE
    out = []
    with contextlib.suppress(OSError):
        for path in sorted(store.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True) if store else ():
            with contextlib.suppress(OSError, ValueError):
                record = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(record, dict) and record.get("commit") == path.name:
                    out.append(record)
    return out


def closed(root: Path, commit: str) -> dict | None:
    """The closing receipt of exactly `commit`, or None."""
    return next((r for r in closes(root) if r["commit"] == commit), None)


# The push authorization of one closing landing: `finish` writes it right before its leased
# push and hands the nonce to that push alone (`CLOSE_AUTH_ENV`). It names the exact push URL,
# ref, old and new SHA and the live finish invocation (pid and start time). The hook checks it
# early (`close_auth_ok`) and consumes it at its final check (`consume_close_auth`, an atomic
# rename): both demand that the finish invocation is alive and an ancestor of the hook — a
# killed finish leaves no authorization a surviving `git push`, or any later push, can use.
CLOSE_AUTH = "close-auth"
CLOSE_AUTH_ENV = "PROCESS_UMBRELLA_CLOSE_AUTH"


def _auth_path(root: Path, nonce: str) -> Path | None:
    common = _common(root)
    if common is None or not nonce or not all(c in "0123456789abcdef" for c in nonce) or len(nonce) != 32:
        return None
    return common / STORE / CLOSE_AUTH / nonce


def _proc(pid: int) -> tuple[int, str] | None:
    """(parent pid, start time) of a live process; None when it is gone or cannot be read."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        rest = raw[raw.rindex(")") + 2:].split()
        if rest[0] == "Z":
            return None
        return int(rest[1]), rest[19]
    except (OSError, ValueError, IndexError):
        pass
    try:  # no procfs (macOS): ps names the parent and the start
        out = subprocess.run(["ps", "-o", "ppid=", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=10)
        ppid, _, start = out.stdout.strip().partition(" ")
        return (int(ppid), " ".join(start.split())) if out.returncode == 0 and ppid else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _invocation_live(record: dict) -> bool:
    """The authorizing finish (`pid`, `start`) is alive and an ancestor of this process."""
    pid, start = record.get("pid"), record.get("start")
    if not isinstance(pid, int) or not isinstance(start, str) or not start:
        return False
    here = os.getpid()
    for _ in range(64):
        info = _proc(here)
        if info is None:
            return False
        if here == pid:
            return info[1] == start
        here = info[0]
        if here <= 1:
            return False
    return False


def suite_fingerprint(root: Path) -> str | None:
    """The suite configuration a closing run used: the bytes of `testing.local.json` (the
    `merge_suite` command and everything that shapes its run). None when unreadable."""
    import testing_config  # noqa: PLC0415

    try:
        path = root / testing_config.CONFIG
        raw = path.read_bytes() if path.exists() else b"\0none"
    except OSError:
        return None
    return hashlib.sha256(raw).hexdigest()


def authorize_close(root: Path, *, url: str, ref: str, old: str, new: str, suite: str) -> str | None:
    """A fresh nonce bound to (url, ref, old, new), the suite configuration fingerprint of the
    run (review r3 #5) and this live invocation, or None."""
    import secrets  # noqa: PLC0415

    nonce = secrets.token_hex(16)
    path = _auth_path(root, nonce)
    me = _proc(os.getpid())
    if path is None or me is None or not suite:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{nonce}.tmp")
        tmp.write_text(json.dumps({"url": url, "ref": ref, "old": old, "new": new, "suite": suite, "pid": os.getpid(),
                                   "start": me[1], "time": time.time()}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return None
    return nonce


def _auth_matches(root: Path, record: object, *, url: str | None, ref: str, old: str, new: str) -> bool:
    """The push, the live invocation, and the suite configuration still the one that ran."""
    return (isinstance(record, dict) and url is not None
            and (record.get("url"), record.get("ref"), record.get("old"), record.get("new")) == (url, ref, old, new)
            and isinstance(record.get("suite"), str) and record["suite"] == suite_fingerprint(root)
            and _invocation_live(record))


def close_auth_ok(root: Path, nonce: str | None, *, url: str | None, ref: str, old: str, new: str) -> bool:
    """The hook's early check: the authorization exists, matches, and its finish is live."""
    path = _auth_path(root, nonce or "")
    try:
        record = json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return False
    return _auth_matches(root, record, url=url, ref=ref, old=old, new=new)


def consume_close_auth(root: Path, nonce: str | None, *, url: str | None, ref: str, old: str, new: str) -> bool:
    """The hook's final check: take the authorization atomically (one taker wins the rename),
    then match it against the push and the live invocation. Gone after every take."""
    path = _auth_path(root, nonce or "")
    if path is None:
        return False
    taken = path.with_name(f".{path.name}.taken.{os.getpid()}")
    try:
        os.rename(path, taken)
    except OSError:
        return False
    try:
        record = json.loads(taken.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    finally:
        with contextlib.suppress(OSError):
            taken.unlink()
    return _auth_matches(root, record, url=url, ref=ref, old=old, new=new)


def drop_close_auth(root: Path, nonce: str | None) -> None:
    path = _auth_path(root, nonce or "")
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink()
