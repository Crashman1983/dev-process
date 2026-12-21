"""Environment for git readers: judge the objects the push actually carries."""
from collections.abc import Callable
from contextlib import contextmanager
import errno
import json
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple

# `Regression-of: #N` (commits.md): a fix names the issue whose merged change
# it repairs. One grammar for both readers — the train must not take #N for
# an issue of the fix's branch, the telemetry flow counts it as an escape of
# #N. Only a well-formed trailer line counts: refs and commas, nothing else.
# One reader of "is this a release": a bare ref (`v1.2.3`, `1.2.3`) or the
# `_commit:` line of `.copier-answers.yml`. A SHA, `vX.Y.Z.postN…` or
# `vX.Y.Z-N-g<sha>` is no release — unknown, never an old version.
_RELEASE = r"v?(\d+)\.(\d+)\.(\d+)"
_RELEASE_REF = re.compile(rf"^{_RELEASE}$")
_RELEASE_LINE = re.compile(rf"^_commit:[ \t]*['\"]?{_RELEASE}['\"]?[ \t]*$", re.MULTILINE)


def release_of(ref: str | None) -> tuple[int, int, int] | None:
    """(major, minor, patch) when `ref` names a release, else None."""
    m = _RELEASE_REF.match((ref or "").strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def answers_release(text: str) -> tuple[int, int, int] | None:
    """The release `.copier-answers.yml` text names in `_commit`, else None."""
    m = _RELEASE_LINE.search(text or "")
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


_REF = r"(?:#\d+|[\w.-]+/[\w.-]+#\d+)"
REGRESSION_TRAILER = re.compile(rf"(?im)^[ \t]*Regression-of:[ \t]*({_REF}(?:[ \t]*,[ \t]*{_REF})*)[ \t]*$")


# any line that opens with the key: the train never takes what it names for an
# issue of the branch, well-formed or not (a near miss must not misfile the merge)
REGRESSION_LINE = re.compile(r"(?im)^[ \t]*Regression-of:.*$")


def regression_refs(body: str) -> list[int]:
    """The issue numbers a commit message's `Regression-of:` trailers name."""
    return [int(n) for m in REGRESSION_TRAILER.finditer(body) for n in re.findall(r"#(\d+)", m.group(1))]


# --- the disk (v2.98 B1): one reader for dispatch's start and the train -------------------
# v2.103 (#446): the percentage only warns; what halts the train and refuses a start is too
# little room — less than the floor free.
DISK_LIMIT_PCT = 90  # a filesystem this full is a warning (dispatch, the train)
DISK_LIMIT_ENV = "PROCESS_DISK_LIMIT_PCT"
DISK_FLOOR_GB = 2  # less free than this refuses a start (dispatch) and halts the train
DISK_FLOOR_ENV = "PROCESS_DISK_FLOOR_GB"
GIB = 2**30  # a GB as `df -h` counts it — one constant for the train, dispatch, tools/release.py
CLEANUP_CMD = "python3 scripts/process/tidy.py --apply"
# the abort-marker line of a full disk (train.md, "Red, undefined, aborted"):
# `disk-full <path> <use>% <free> GiB free`
DISK_FULL = "disk-full"


class DiskUse(NamedTuple):
    """What `disk_use` read: the use in percent (None: not read), and why not (`problem`: a
    misconfigured bound — then `limit` and `floor` are None — or a use that could not be
    read); `free` in bytes, `floor` in GiB. No `.full`: each caller says which bound it
    stops at (`over_pct` warns in the train and dispatch, `low_free` halts them)."""
    use_pct: float | None
    problem: str | None
    limit: float | None = None
    free: int | None = None
    floor: float | None = None

    @property
    def over_pct(self) -> bool:
        """At or over the percentage limit. A problem is never over: a guard that cannot read is a note."""
        return self.use_pct is not None and self.limit is not None and self.use_pct >= self.limit

    @property
    def low_free(self) -> bool:
        """Less than `floor` GiB free. A floor of 0 is off; a use not read is never low."""
        return self.free is not None and self.floor is not None and self.free < self.floor * GIB


def _bound(env: str, default: float, valid, what: str) -> tuple[float, str | None]:
    """The value of `env` (unset or empty: `default`), or NaN and the problem naming it."""
    raw = os.environ.get(env, "").strip()
    try:
        value = float(raw) if raw else float(default)
    except ValueError:
        value = math.nan
    if math.isfinite(value) and valid(value):
        return value, None
    return math.nan, f"{env}={raw!r} is no {what} — fix or unset it (default {default:g})"


def disk_use(path: Path, *, fallback: bool = False) -> DiskUse:
    """The use of the filesystem holding `path` (used / (used + available), as `df` counts
    it), its free bytes, the limit (`PROCESS_DISK_LIMIT_PCT`, default 90) and the floor
    (`PROCESS_DISK_FLOOR_GB`, default 2 GiB). A limit that is no percentage in (0, 100] or
    a floor that is no number >= 0 is a problem, neither silently off nor silently the
    default: without `fallback` (dispatch refuses on it) `limit` and `floor` are None and
    nothing is read; with it (the train, which must not stop checking) the use is read
    against the defaults, the problem still named."""
    limit, bad_limit = _bound(DISK_LIMIT_ENV, DISK_LIMIT_PCT, lambda v: 0 < v <= 100, "percentage in (0, 100]")
    floor, bad_floor = _bound(DISK_FLOOR_ENV, DISK_FLOOR_GB, lambda v: v >= 0, "number of GiB >= 0")
    misconfigured = "; ".join(x for x in (bad_limit, bad_floor) if x) or None
    if misconfigured:
        if not fallback:
            return DiskUse(None, misconfigured)
        limit = float(DISK_LIMIT_PCT) if bad_limit else limit
        floor = float(DISK_FLOOR_GB) if bad_floor else floor
    try:
        u = shutil.disk_usage(path)
    except OSError as exc:
        return DiskUse(None, f"disk use of {path} not checked: {exc}", limit, None, floor)
    if u.used + u.free <= 0:
        return DiskUse(None, misconfigured, limit, u.free, floor)
    return DiskUse(100.0 * u.used / (u.used + u.free), misconfigured, limit, u.free, floor)


def nearest_dir(path: Path) -> Path:
    """`path` or its nearest ancestor that exists: before the first train `<root>-train` is
    not there, and a `TMPDIR` may name a folder nobody made."""
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def temp_root() -> Path:
    """The temp dir a suite's children write to, read as they read it: `TMPDIR`, `TEMP`,
    `TMP` (Python's order), else the platform's default. Never `tempfile.gettempdir()`: it
    test-writes, falls back to another dir (or the cwd) when that disk is full, and caches
    the answer — the full disk would never be checked. One reader for the train and
    `tools/release.py`."""
    for name in ("TMPDIR", "TEMP", "TMP"):
        if value := os.environ.get(name):
            return Path(value)
    if os.name == "nt":
        return Path(os.environ.get("SYSTEMROOT") or r"C:\Windows") / "Temp"
    return Path("/tmp")


def disk_full_line(path: Path, use_pct: float | None, free: int | None = None) -> str:
    """`disk-full <path> <use>% <free> GiB free`: the reason of a train that halts and the
    marker line of a refused start — one grammar, counted by its first two words
    (`train-phases`). Without `free` (tools/release.py's percent check) the line ends at the use."""
    words = [DISK_FULL, str(path)] + ([f"{use_pct:.0f}%"] if use_pct is not None else [])
    return " ".join(words + ([f"{free / GIB:.1f} GiB free"] if free is not None else []))


def is_disk_full_line(line: str) -> bool:
    return line.split(maxsplit=1)[:1] == [DISK_FULL]


# the abort marker of the train's suite run (train.py, `docs/process/train.md`, "Red,
# undefined, aborted"): a writer inside the run marks it aborted, not red
SUITE_ABORT_ENV = "PROCESS_SUITE_ABORT"


def note_suite_abort(line: str) -> None:
    """Append `line` (its line breaks made spaces) to the train's abort marker, when
    `PROCESS_SUITE_ABORT` is set — the one writer, for lane.py (`lane-busy …`) and dispatch
    (`disk-full …`): one `os.write`, append only, never creating the file (a marker the
    train has removed stays gone), never blocking (a FIFO nobody reads). A failure to write
    changes nothing."""
    path = os.environ.get(SUITE_ABORT_ENV)
    if not path:
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except (OSError, ValueError):
        return
    try:
        os.write(fd, f"{' '.join(line.splitlines())}\n".encode("utf-8", "replace"))
    except OSError:
        pass
    finally:
        os.close(fd)


def git_environment(extra=None):
    return {**(os.environ if extra is None else extra), "GIT_NO_REPLACE_OBJECTS": "1"}


# `git rev-parse --local-env-vars` of git 2.43, for a git that cannot answer
LOCAL_ENV_VARS = ('GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_CONFIG', 'GIT_CONFIG_PARAMETERS',
                  'GIT_CONFIG_COUNT', 'GIT_OBJECT_DIRECTORY', 'GIT_DIR', 'GIT_WORK_TREE',
                  'GIT_IMPLICIT_WORK_TREE', 'GIT_GRAFT_FILE', 'GIT_INDEX_FILE', 'GIT_NO_REPLACE_OBJECTS',
                  'GIT_REPLACE_REF_BASE', 'GIT_PREFIX', 'GIT_SHALLOW_FILE', 'GIT_COMMON_DIR')


def local_env_vars() -> tuple[str, ...]:
    """The variables that bind a git process to one repository — git sets them
    for its hooks; a child that builds its own repo must not inherit them."""
    try:
        r = subprocess.run(['git', 'rev-parse', '--local-env-vars'], capture_output=True, text=True,
                           timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return LOCAL_ENV_VARS
    names = tuple(r.stdout.split())
    return names if r.returncode == 0 and names else LOCAL_ENV_VARS


# set by git for any hook (GIT_PREFIX) or by the process itself (no replace objects):
# neither changes which repository or history a reader sees
_NOT_AN_OVERRIDE = ('GIT_NO_REPLACE_OBJECTS', 'GIT_PREFIX')


def repository_overrides(*envs, allow=()) -> list[str]:
    """The repo-local variables (grafts, shallow file, replace base, alternates, repository
    and config overrides) set in any of `envs`: an armed train judges history only
    without them (A, T3), never minus a reader that ignores one."""
    names = (set(LOCAL_ENV_VARS) | set(local_env_vars())) - set(_NOT_AN_OVERRIDE) - set(allow)
    return sorted(name for name in names if any(name in env for env in envs))


# config handed down through the environment (`git -c`, `GIT_CONFIG_COUNT`):
# git keeps it for a child in another repository (prepare_other_repo_env), and
# containers inject credentials, URL rewrites and safe.directory this way
KEPT_CONFIG_VARS = ('GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_COUNT')


def drop_local_env(*envs) -> None:
    """Removes git's repo-local variables from each environment in place: the
    one owner of what a hook's children must not see (#219). A child still
    finds the repo through its cwd. Config passed by environment stays, as
    git itself keeps it."""
    names = [n for n in local_env_vars() if n not in KEPT_CONFIG_VARS]
    for env in envs:
        for name in names:
            env.pop(name, None)


def git_ignored(root: Path, rels: list[str]) -> set[str] | None:
    """The subset of `rels` (paths relative to `root`) git ignores — the one owner of that
    question for the gates and the bundle (#421). None: git cannot tell (no git, no
    repository, an error, 60 s passed); each caller decides what that means for it."""
    if not rels:
        return set()
    try:
        r = subprocess.run(["git", "-C", str(root), "check-ignore", "-z", "--stdin"],
                           input="".join(f"{rel}\0" for rel in rels).encode(errors="surrogateescape"),
                           capture_output=True, timeout=60, check=False, env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode > 1:  # 0: some ignored, 1: none, 128: no repository or an error
        return None
    return {rel for rel in r.stdout.decode(errors="surrogateescape").split("\0") if rel}


class GitReadError(RuntimeError):
    """A git read a gate cannot do without failed. `check_review` re-exports it: every
    gate catches it from there."""


class GitUnavailable(GitReadError, ValueError):
    """git cannot run here at all (#430): no git on PATH, a timeout, a repository git
    refuses (dubious ownership), a stale worktree `.git` file, a `GIT_DIR` that names
    nothing. Never "no base": read as one, every gate went green with a note. A
    ValueError too, as `fork_point` raised one before; a caller that tells ambiguity
    from this catches it first."""


def git_cannot_run(detail: str) -> GitUnavailable:
    """The one wording of #430: `git cannot run (<detail>)`."""
    return GitUnavailable(f"git cannot run ({detail})")


def start_failure(command: str, exc: BaseException) -> GitUnavailable:
    """GitUnavailable for `git <command>` that did not start (OSError) or timed out."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return git_cannot_run(f"git {command} timed out after {exc.timeout:g}s")
    return git_cannot_run(f"git {command}: {type(exc).__name__}: {exc}")


# git's answer when it searched upward from the directory and found no repository: the
# one harmless failure (a rendered tree that is no clone). A path after "not a git
# repository:" (a stale `.git` file, a missing GIT_DIR) is a broken repository.
_SEARCHED_UP = ("not a git repository (or any of the parent directories)",
                "not a git repository (or any parent up to mount point")
_IN_REPO: set[str] = set()


def repo_probe(root: Path) -> bool:
    """Is `root` in a git repository git can read? The one probe of #430, asked by the
    gate runner at its entry and by the base search (`check_review`) before it reads.

    True: a repository — kept per root for the run. False: no repository, only when
    `root/.git` does not exist and git says it searched the parent directories (today's
    path: no range, a note). Anything else raises GitUnavailable, and is never kept: an
    OSError or a timeout, dubious ownership, a stale worktree `.git` file, `GIT_DIR` on
    a missing directory, an empty or broken `.git`."""
    key = os.path.abspath(root)
    if key in _IN_REPO:
        return True
    try:
        r = subprocess.run(["git", "-C", key, "rev-parse", "--git-dir"], capture_output=True,
                           timeout=60, env=git_environment({**os.environ, "LC_ALL": "C"}), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise start_failure("rev-parse --git-dir", exc) from exc
    if r.returncode == 0:
        _IN_REPO.add(key)
        return True
    said = " ".join(r.stderr.decode(errors="replace").split())
    if not os.path.lexists(os.path.join(key, ".git")) and any(s in said for s in _SEARCHED_UP):
        return False
    raise git_cannot_run(said or f"git rev-parse --git-dir exit {r.returncode}")


class NoForkPoint(ValueError):
    """`base` and `tip` share no commit here (shallow clone, unrelated history)."""


def fork_point(root: Path, base: str, tip: str) -> str:
    """The one commit where `tip` forked from `base` — the one owner of that answer.

    Plain `git merge-base` silently picks one of several bases (a criss-cross
    merge); the pick decides the reviewed range and the template baseline, so
    exactly one is demanded. No base at all is named: a shallow clone or
    unrelated history, never an empty answer (ValueError either way). git that cannot
    run is GitUnavailable (#430), no ambiguity: the base search must not skip it."""
    try:
        r = subprocess.run(['git', '-C', str(root), 'merge-base', '--all', base, tip],
                           capture_output=True, timeout=60, env=git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise start_failure(f'merge-base {base} {tip}', exc) from exc
    bases = r.stdout.decode(errors='replace').split()
    if r.returncode == 1 and not bases and not r.stderr.strip():
        raise NoForkPoint(f'no common ancestor of {base} and {tip} (shallow clone or '
                          'unrelated history); fetch the full history')
    if r.returncode:
        raise ValueError(r.stderr.decode(errors='replace').strip()
                         or f'git merge-base {base} {tip} failed ({r.returncode})')
    if len(bases) != 1:
        raise ValueError(f'{len(bases)} merge bases of {base} and {tip} ({", ".join(bases)}); '
                         'the fork point is ambiguous — rebase onto the integration branch')
    return bases[0]


def commit_of(root: Path, ref: str) -> str:
    """The commit `ref` names (`^0` peels a tag), '' when it names none."""
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "-q", ref + "^0"],
                       capture_output=True, text=True, env=git_environment())
    return r.stdout.strip() if r.returncode == 0 else ""


def pushed_commit_problem(root: Path, pushed: str) -> str | None:
    """Why a check of this checkout says nothing about the pushed commit, or
    None. The gates and the tests read the working tree, so the pushed commit
    must be HEAD (observed downstream: a shared checkout stood on another
    agent's branch while main was pushed, and the hook passed a tree it never
    saw). The gate runner and the pre-push frame ask here."""
    commit = commit_of(root, pushed) or pushed
    head = commit_of(root, "HEAD")
    if head and commit != head:
        return (f"the push carries {commit[:10]} but this checkout is at {head[:10]} — the "
                f"checks would read a tree that is not being pushed; push from the checkout "
                f"of that commit (its worktree)")
    return None


def path_captures(pattern: str, path: str) -> dict[str, str] | None:
    """`pattern` against a repo-relative posix `path`, segment by segment — the
    one glob of the process (test maps, pins, gate triggers): `*` and `{name}`
    match within one segment (`{name}` captures it), `**` any number of
    segments (a trailing `**` at least one), a trailing `/` everything below. Case-sensitive on every
    platform (`fnmatch.fnmatch` folds case on Windows). Captures, or None."""
    from fnmatch import fnmatchcase  # noqa: PLC0415

    if pattern.endswith("/"):
        pattern += "**"
    pat, parts = pattern.split("/"), path.split("/")

    def match(i: int, j: int, caps: dict[str, str]) -> dict[str, str] | None:
        if i == len(pat):
            return caps if j == len(parts) else None
        seg = pat[i]
        if seg == "**":
            # a trailing `**` is everything *inside* (gitignore's `dir/**`): at
            # least one segment; inside a pattern it may stand for none
            first = j + 1 if i == len(pat) - 1 else j
            for k in range(first, len(parts) + 1):
                found = match(i + 1, k, caps)
                if found is not None:
                    return found
            return None
        if j == len(parts):
            return None
        if len(seg) > 2 and seg[0] == "{" and seg[-1] == "}" and seg[1:-1].isidentifier():
            name = seg[1:-1]
            if name in caps and caps[name] != parts[j]:
                return None
            return match(i + 1, j + 1, {**caps, name: parts[j]})
        if not fnmatchcase(parts[j], seg):
            return None
        return match(i + 1, j + 1, caps)

    return match(0, 0, {})


def path_matches(pattern: str, path: str) -> bool:
    return path_captures(pattern, path) is not None


def kill_process_group(proc: subprocess.Popen, *, grace_s: float = 2.0) -> None:
    """Terminate `proc` and, on Unix when started with `start_new_session=True`,
    its entire process group (`proc.pid == pgid`), including grandchildren that
    survive an early leader exit or ignore SIGTERM. Safe to call repeatedly."""
    if os.name != "nt" and hasattr(os, "killpg"):
        pg_alive = True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pg_alive = False
        except (PermissionError, OSError):
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=grace_s)
            except subprocess.TimeoutExpired:
                pass
        elif pg_alive:
            # Leader already exited; give grandchildren a brief grace window to exit on SIGTERM
            deadline = time.monotonic() + min(grace_s, 0.3)
            while time.monotonic() < deadline:
                try:
                    os.killpg(proc.pid, 0)
                except ProcessLookupError:
                    pg_alive = False
                    break
                except (PermissionError, OSError):
                    break
                time.sleep(0.05)
        if pg_alive:
            try:
                os.killpg(proc.pid, 0)
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass
    else:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=grace_s)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
                proc.wait(timeout=5.0)
            except (OSError, subprocess.TimeoutExpired):
                pass


def run_isolated(argv: list[str], *, cwd=None, env=None, timeout: float | None = None,
                 capture_output: bool = False, text: bool = False, encoding: str | None = None,
                 errors: str | None = None, input=None,
                 stdin=None, stdout=None, stderr=None) -> subprocess.CompletedProcess:
    """Like `subprocess.run`, but isolates the child in its own process group on Unix
    (`start_new_session=True`) and kills the whole group on timeout or interrupt so
    grandchildren (test runners, browsers, simulators) never survive past the timeout
    or wedge `communicate()` by holding stdout/stderr open."""
    if capture_output:
        stdout = subprocess.PIPE
        stderr = subprocess.PIPE
    if input is not None and stdin is None:
        stdin = subprocess.PIPE
    kwargs: dict = {
        "cwd": cwd,
        "env": env,
        "stdin": stdin,
        "stdout": stdout,
        "stderr": stderr,
        "text": text,
    }
    if encoding is not None:
        kwargs["encoding"] = encoding
    if errors is not None:
        kwargs["errors"] = errors
    if os.name != "nt":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(argv, **kwargs)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        kill_process_group(proc)
        try:
            out2, err2 = proc.communicate(timeout=2.0)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            out2, err2 = exc.output, exc.stderr
        raise subprocess.TimeoutExpired(argv, timeout, output=out2, stderr=err2) from exc
    except BaseException:
        kill_process_group(proc)
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


# --- shared process primitives (v2.112): one owner for git wrappers, locks, atomic writes, worktrees ---

def git_run(root: Path, *args: str, env: dict | None = None, input=None,
            text: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess:
    """Run `git -C root *args` under `git_environment` with capture_output=True."""
    kw: dict = {"capture_output": True, "env": git_environment(env), "check": False}
    if text:
        kw.update(text=True, encoding="utf-8", errors="replace")
    if input is not None:
        kw["input"] = input
    if timeout is not None:
        kw["timeout"] = timeout
    return subprocess.run(["git", "-C", str(root), *args], **kw)


def git_out(root: Path, *args: str, timeout: float | None = None) -> str | None:
    """Stripped stdout of `git -C root *args`, or None on non-zero exit / OSError / timeout."""
    try:
        r = git_run(root, *args, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def git_bytes(root: Path, *args: str, timeout: float | None = None) -> bytes | None:
    """Raw stdout bytes of `git -C root *args`, or None on non-zero exit / OSError / timeout."""
    try:
        r = git_run(root, *args, text=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def is_inside(child: Path, parent: Path) -> bool:
    """True when `child` resolves to `parent` or a path inside `parent`."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Write `text` atomically into `path` via a sibling temp file + `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: object, *, indent: int | None = 2,
                      sort_keys: bool = False, trailing_newline: bool = True) -> None:
    """Serialize `data` as UTF-8 JSON and replace `path` atomically."""
    body = json.dumps(data, indent=indent, sort_keys=sort_keys)
    if trailing_newline:
        body += "\n"
    atomic_write_text(path, body)


_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _path_thread_lock(path: Path) -> threading.Lock:
    key = os.path.abspath(str(path))
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


class FileLock:
    """Cross-platform process + thread lock on `path` (`fcntl.flock` on Unix,
    `msvcrt.locking` on Windows). With `nonblocking=True`, raises `busy_exc`
    (default `BlockingIOError`) immediately when held by another thread or process."""

    def __init__(self, path: Path, *, nonblocking: bool = False,
                 busy_exc: Callable[[str], Exception] | None = None):
        self.path = path
        self.nonblocking = nonblocking
        self.busy_exc = busy_exc
        self.fh = None
        self._tlock: threading.Lock | None = None

    def _busy(self) -> Exception:
        msg = f"{self.path} is held by another process"
        return self.busy_exc(msg) if self.busy_exc is not None else BlockingIOError(msg)

    def __enter__(self):
        tlock = _path_thread_lock(self.path)
        if not tlock.acquire(blocking=not self.nonblocking):
            raise self._busy()
        self._tlock = tlock
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.fh = open(self.path, "a+b")
            if os.name == "nt":
                import msvcrt  # noqa: PLC0415
                while True:
                    self.fh.seek(0)
                    try:
                        msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if self.nonblocking:
                            raise self._busy() from exc
                        if exc.errno not in (errno.EACCES, errno.EDEADLK):
                            raise
                        time.sleep(0.05)
            else:
                import fcntl  # noqa: PLC0415
                mode = fcntl.LOCK_EX | (fcntl.LOCK_NB if self.nonblocking else 0)
                try:
                    fcntl.flock(self.fh.fileno(), mode)
                except OSError as exc:
                    if self.nonblocking:
                        raise self._busy() from exc
                    raise
        except BaseException:
            if self.fh is not None:
                try:
                    self.fh.close()
                finally:
                    self.fh = None
            tlock.release()
            self._tlock = None
            raise
        return self

    def __exit__(self, *_exc):
        try:
            if self.fh is not None:
                try:
                    if os.name == "nt":
                        import msvcrt  # noqa: PLC0415
                        self.fh.seek(0)
                        msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl  # noqa: PLC0415
                        fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                finally:
                    try:
                        self.fh.close()
                    finally:
                        self.fh = None
        finally:
            if self._tlock is not None:
                self._tlock.release()
                self._tlock = None


# v2.142 (run identity): the branch slot lock, one registry per process — dispatch runs as
# `__main__` beside an imported `dispatch` copy, and `report.py` takes the same lock for a
# `blocked` line; every copy and module enters through here, so a nested entry only counts
_SLOTS_HELD = threading.local()


def slots_held() -> dict[str, int]:
    held = getattr(_SLOTS_HELD, "paths", None)
    if held is None:
        held = _SLOTS_HELD.paths = {}
    return held


def slot_lock_path(common: Path, branch: str) -> Path:
    """The branch slot's lock file: beside the branch record in the common Git directory."""
    return Path(common) / "process-dispatch" / (branch.replace("/", "__") + ".review.lock")


def slot_held(path: Path) -> bool:
    return bool(slots_held().get(os.path.realpath(str(path))))


class SlotLock:
    """The branch slot lock (v2.142, C3), reentrant within one thread — `FileLock` is not, and
    the slot's writers run inside sections that already hold it. A nested entry for a held path
    counts and yields; other threads and processes still wait on the file lock. The path is
    resolved, so every caller names one key and one file."""

    def __init__(self, path: Path, *, nonblocking: bool = False):
        self.path, self.nonblocking, self._inner = Path(os.path.realpath(str(path))), nonblocking, None

    def __enter__(self):
        held, key = slots_held(), str(self.path)
        if held.get(key):
            held[key] += 1
            return self
        inner = FileLock(self.path, nonblocking=self.nonblocking)
        inner.__enter__()
        self._inner = inner
        held[key] = 1
        return self

    def __exit__(self, *exc):
        held, key = slots_held(), str(self.path)
        held[key] -= 1
        if held[key]:
            return False
        del held[key]
        inner, self._inner = self._inner, None
        return inner.__exit__(*exc) if inner is not None else False


@contextmanager
def try_file_lock(path: Path, *, exclusive: bool = True):
    """Non-creating non-blocking probe/guard on `path`. Yields True when `path` does
    not exist or the lock was acquired for the `with` block; yields False on contention
    or unreadable lock file (fail closed)."""
    if not path.exists():
        yield True
        return
    tlock = _path_thread_lock(path)
    if not tlock.acquire(blocking=False):
        yield False
        return
    fd: int | None = None
    locked = False
    try:
        flags = os.O_RDWR if os.name == "nt" else os.O_RDONLY
        fd = os.open(str(path), flags)
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                locked = True
            except OSError:
                yield False
                return
        else:
            import fcntl  # noqa: PLC0415
            mode = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
            try:
                fcntl.flock(fd, mode)
                locked = True
            except OSError:
                yield False
                return
        yield True
    except FileNotFoundError:
        yield True
    except OSError:
        yield False
    finally:
        if fd is not None:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt  # noqa: PLC0415
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl  # noqa: PLC0415
                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass
        tlock.release()


def worktree_list(root: Path) -> list[dict]:
    """Single owner of `git worktree list --porcelain` parsing across dispatch, tower,
    train, and tidy. Returns dicts with `path` (Path), `branch` (str | None), `head` (str),
    `locked` (bool), `bare` (bool), `detached` (bool), and `main` (bool)."""
    out = git_out(root, "worktree", "list", "--porcelain")
    if not out:
        return []
    items: list[dict] = []
    cur: dict | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            cur = {"path": Path(line[len("worktree "):]), "branch": None, "head": "",
                   "locked": False, "bare": False, "detached": False, "main": not items}
            items.append(cur)
        elif cur is None or not line:
            continue
        elif line.startswith("branch refs/heads/"):
            cur["branch"] = line[len("branch refs/heads/"):]
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):]
        elif line == "locked" or line.startswith("locked "):
            cur["locked"] = True
        elif line == "bare":
            cur["bare"] = True
        elif line == "detached":
            cur["detached"] = True
    return items


