#!/usr/bin/env python3
"""receipts — the one "reusable green" predicate (v2.135 U6.1/U7.2, invariant I4).

I4: no reusable green (stamp, memo, certificate, publish proof) unless every failure of
that run is positively attributed, no touched-file failure healed, and reuse sees the
same attribution inputs, including the comparison range.

Writer side, one constructor each:
- `touched(root, base, tip)` — the comparison range's touched set (`base...tip`, both
  sides of a rename; None: git cannot tell);
- `classify(ids, paths, root, rootkeys)` — failed ids as (touched, unknown): an id whose
  file, resolved from its session rootdir, is in the range is touched; an id that cannot
  be named, or any id under an unreadable range, is unknown;
- `attribution(paths, retried, …)` — what a reusable receipt carries in the same atomic
  write as its green (`heal_policy`, the range's touched-set digest, the healed ids), or
  None when the run healed an id that is touched or unknown: no reusable receipt then.

Reader side: `bound(root, reader)` says whether binding applies (the reader reads the
flag itself — a caller that supplies no range is bound, never fail-open), and
`reusable(record, reader)` is the predicate: no or an old `heal_policy` is a miss; a
receipt whose run healed hits only a reader whose touched-set digest is equal; a
first-run-clean receipt had nothing to attribute, so its range is not compared.
Every bound receipt also carries `env` (`env_digest`, the shared evidence constructor:
interpreter, runner, lockfiles, lane identity); an unknown or another `env` is a miss.

Flags (`docs/process/testing.local.json`, all off by default; off = the base's decisions):
`checks.receipt_binding`, `checks.reuse_gates`, `train.touched_never_heal`.
"""
from __future__ import annotations

import hashlib
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path

HEAL_POLICY = 1  # the version of the binding; a receipt of another version is a miss
HP_SUFFIX = f" hp={HEAL_POLICY}"  # line-keyed receipts (train memo, push stamps) when armed
GATE_TAINT_ENV = "PROCESS_GATE_TAINT"  # heads whose gates went red in the pushing train (r2 #5)
STATION_ENV = "PROCESS_GATE_STATION"  # who ran the gates (push, review, finish): provenance only
GATE_STAMP_VERSION = 3  # the affirmative gate stamp (`checks.reuse_gates`, U6.2)
ENV_VERSION = 2  # the version of `env_evidence`; another version's digest differs, so it misses
# the lockfiles whose tracked blobs name the dependency set (basename match, any depth)
LOCKFILES = frozenset({"uv.lock", "poetry.lock", "pdm.lock", "Pipfile.lock", "package-lock.json",
                       "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
                       "Cargo.lock", "Gemfile.lock", "go.sum", "composer.lock", "mix.lock",
                       "Package.resolved", "Podfile.lock", "pubspec.lock"})


def flags(cfg: dict | None) -> dict[str, bool]:
    """The three flags of a parsed testing config (None: none set)."""
    cfg = cfg or {}
    checks, train = cfg.get("checks") or {}, cfg.get("train") or {}
    return {"receipt_binding": checks.get("receipt_binding") is True,
            "reuse_gates": checks.get("reuse_gates") is True,
            "touched_never_heal": train.get("touched_never_heal") is True}


def binding_at(root: Path) -> bool:
    """`checks.receipt_binding` as the configuration at `root` stands. A file that exists
    but cannot be read binds (fail closed): it might arm it."""
    import testing_config  # noqa: PLC0415
    try:
        cfg = testing_config.load(Path(root))
    except testing_config.ConfigError:
        return True
    return flags(cfg)["receipt_binding"]


def bound(root: Path, reader: dict | None) -> bool:
    """Whether a reader at `root` is bound: the root's own flag, or a caller that supplies
    a range (it read its flag — an injected configuration, the train's). A caller can add
    binding, never remove it."""
    return reader is not None or binding_at(root)


def digest(paths) -> str | None:
    """The touched set of a comparison range, named; None when the range cannot be read."""
    if paths is None:
        return None
    return hashlib.sha256("\0".join(sorted(paths)).encode("utf-8", "surrogateescape")).hexdigest()[:16]


def touched(root, base: str | None, tip: str = "HEAD") -> frozenset[str] | None:
    """The one range constructor: paths of `base...tip` (both sides of a rename; no
    base: the fork from the integration branch). None = cannot tell."""
    from check_review import paths_in_flight  # noqa: PLC0415
    try:
        paths = paths_in_flight(Path(root), tip, base=base, no_renames=True)
    except Exception:  # noqa: BLE001 — unreadable is unknown, never empty
        return None
    return None if paths is None else frozenset(paths)


def id_path(test_id: str, root=None, rootkey=None) -> str | None:
    """The repository path of a pytest-style id (`path::name`) from its session's rootdir
    (the sidecar's `key[0]`: an absolute path, or a remote lane's `["clone", "", rel]`);
    None when it cannot be named. Without a root and a rootkey the id is read as
    repository-relative."""
    part, sep, _name = str(test_id).partition("::")
    if not sep or not part:
        return None
    prefix = ""
    if isinstance(rootkey, list) and len(rootkey) == 3 and rootkey[:2] == ["clone", ""] \
            and isinstance(rootkey[2], str):
        prefix = rootkey[2]
    elif isinstance(rootkey, str) and os.path.isabs(rootkey) and root is not None:
        prefix = os.path.relpath(os.path.realpath(rootkey), os.path.realpath(root)).replace(os.sep, "/")
    elif rootkey is not None or root is not None:
        return None
    rel = posixpath.normpath(posixpath.join(prefix, part))
    return None if rel.startswith(("/", "../")) or rel in (".", "..") else rel


def classify(ids, paths, root=None, rootkeys: dict | None = None) -> tuple[list[str], list[str]]:
    """`(touched, unknown)` of the failed ids: touched — its file is in `paths`; unknown —
    it cannot be named, or the range itself is unreadable (`paths` None)."""
    hit: list[str] = []
    unknown: list[str] = []
    for i in ids:
        # an id may have failed in several sessions (a tuple of rootkeys): each is resolved,
        # and the id is touched if any resolves into the range, unknown if any cannot be named
        keys = (rootkeys or {}).get(i)
        files = [id_path(i, root, k) for k in (keys if isinstance(keys, tuple) and keys else (keys,))]
        if any(f is not None and paths is not None and f in paths for f in files):
            hit.append(str(i))
        elif paths is None or any(f is None for f in files):
            unknown.append(str(i))
    return hit, unknown


def attribution(paths, retried=(), *, base: str | None = None, root=None,
                rootkeys: dict | None = None) -> dict | None:
    """What a reusable receipt records about its run, written in the same atomic write as
    its green. None: the run healed an id that is touched or unknown (or under an
    unreadable range) — no reusable receipt."""
    retried = [str(i) for i in retried or ()]
    if retried:
        hit, unknown = classify(retried, paths, root, rootkeys)
        if hit or unknown:
            return None
    return {"heal_policy": HEAL_POLICY, "touched": digest(paths), "base": base, "healed": sorted(retried)}


_PY_NAME = re.compile(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?")
_PROBE = ("import os, sys\n"
          "try:\n    from importlib import metadata\n    v = metadata.version('pytest')\n"
          "except Exception:\n    v = 'absent'\n"
          "print(os.path.realpath(sys.executable), sys.version.split()[0], sys.implementation.cache_tag, v)")


_UV_INERT = frozenset({"--frozen", "--locked", "--no-sync", "--offline", "-q", "--quiet"})


def _command_interpreter(root: Path, argv: list[str], cwd: str) -> Path | None:
    """The interpreter a configured test command runs its tests under, from its own words
    (review B4-r1 #2): an explicit `python…` (a path, else from PATH), `uv run …` (uv's project
    environment: `UV_PROJECT_ENVIRONMENT`, else `.venv` of the command's directory), or a
    `pytest` script (its shebang). Anything else — `make`, a shell line, npm — cannot be told:
    None. A `.venv` the command does not name is never used. An inline assignment
    (`VAR=value cmd`, `env …`) runs under another environment than the one probed, and a
    `uv run` option may pick another interpreter: None (review B4-r2 #2)."""
    words = list(argv)
    if not words or words[0] == "env" or "=" in words[0]:
        return None
    here = (root / cwd).resolve()
    w0 = words[0]
    name = posixpath.basename(w0)

    def located(word: str) -> Path | None:
        if "/" in word:
            path = (here / word) if not os.path.isabs(word) else Path(word)
            return path if path.is_file() else None
        found = shutil.which(word)
        return Path(found) if found else None
    if name == "uv" and len(words) > 1 and words[1] == "run":
        rest = words[2:]
        while rest and rest[0].startswith("-"):
            if rest[0] not in _UV_INERT:
                return None
            rest = rest[1:]
        # what uv runs must itself be the interpreter or pytest, not a wrapper around it
        if not rest or not (_PY_NAME.fullmatch(rest[0]) or rest[0] in ("pytest", "py.test")):
            return None
        env_dir = os.environ.get("UV_PROJECT_ENVIRONMENT")
        venv = Path(env_dir) if env_dir and os.path.isabs(env_dir) else here / (env_dir or ".venv")
        py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        return py if py.exists() else None
    if _PY_NAME.fullmatch(name):
        return located(w0)
    if name in ("pytest", "py.test"):
        script = located(w0)
        if script is None:
            return None
        try:
            first = script.read_bytes()[:256].split(b"\n", 1)[0].decode("utf-8")
        except (OSError, UnicodeError):
            return None
        if not first.startswith("#!"):
            return None
        shebang = first[2:].split()
        if shebang[:1] == ["/usr/bin/env"] and len(shebang) > 1:
            shebang = shebang[1:]
        return located(shebang[0]) if shebang and _PY_NAME.fullmatch(posixpath.basename(shebang[0])) else None
    return None


def _interpreter_identity(python: Path) -> str | None:
    """`<realpath> <version> <cache tag> pytest=<version>` as that interpreter reports it."""
    try:
        done = subprocess.run([str(python), "-c", _PROBE], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    out = done.stdout.strip()
    return out if done.returncode == 0 and out and "\n" not in out else None


def _test_commands(cfg: dict, suite: str | None = None) -> list[tuple[list[str], str]] | None:
    """Every test command as `(argv, cwd)`: the suite that ran (`suite`; default the
    configured merge suite — one plain command; a shell line with operators cannot be told:
    None) and each stack's runner."""
    import shlex  # noqa: PLC0415
    commands: list[tuple[list[str], str]] = []
    suite = cfg.get("merge_suite") if suite is None else suite  # "": no suite (a branch push)
    if suite:
        try:
            argv = shlex.split(suite)
        except ValueError:
            return None
        if any(w in ("&&", "||", ";", "|", "&") or w.endswith(";") for w in argv):
            return None
        commands.append((argv, "."))
    stacks = cfg.get("stacks") or []
    for stack in (stacks.values() if isinstance(stacks, dict) else stacks):
        # the runner and, when set, the `full` command: each one that may run is probed
        # itself (review B4-r2 #2)
        for key in ("runner", "full"):
            if isinstance(stack, dict) and stack.get(key):
                commands.append(([str(w) for w in stack[key]], str(stack.get("cwd") or ".")))
    return commands


def env_evidence(root: Path, suite: str | None = None) -> str | None:
    """The shared evidence constructor (U6.1 `env`): for every configured test command the
    interpreter it actually runs (`_command_interpreter`: real path, version, cache tag)
    and the pytest version that interpreter imports, the tracked lockfiles' blobs (the
    dependency set) and the lane identity (`certificate.lane_suffix`: a remote lane's host
    and fingerprint). None when any part cannot be told — a command whose interpreter its
    own words do not name, among them — and unknown `env` is a miss."""
    import certificate  # noqa: PLC0415
    import testing_config  # noqa: PLC0415
    root = Path(root)
    lanes = certificate.lane_suffix(root)
    if lanes is None:
        return None
    try:
        cfg = testing_config.load(root) or {}
    except testing_config.ConfigError:
        return None
    commands = _test_commands(cfg, suite)
    if commands is None:
        return None
    pythons = []
    for argv, cwd in commands:
        python = _command_interpreter(root, argv, cwd)
        ident = _interpreter_identity(python) if python is not None else None
        if ident is None:
            return None
        pythons.append(ident)
    try:
        done = subprocess.run(["git", "-C", str(root), "--no-optional-locks", "ls-files", "-s", "-z"],
                              capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    locks = []
    for rec in done.stdout.decode("utf-8", "surrogateescape").split("\0"):
        meta, sep, name = rec.partition("\t")
        if sep and posixpath.basename(name) in LOCKFILES:
            locks.append(f"{name}@{meta.split()[1] if len(meta.split()) > 1 else '?'}")
    return "\n".join([f"env v{ENV_VERSION}", *(f"python={p}" for p in sorted(set(pythons))),
                      "locks=" + " ".join(sorted(locks)), "lanes=" + lanes.strip()])


def suite_of(kind: str, evidence: str | None) -> str | None:
    """The suite command a `merge` evidence names (its first line); "" for other kinds —
    a push certificate ran the stacks' runners only. None: the merge evidence is unknown."""
    if kind != "merge":
        return ""
    return evidence.split("\n", 1)[0] if evidence else None


def env_digest(root: Path, suite: str | None = None) -> str | None:
    """16 hex digits of `env_evidence`; None: unknown."""
    ev = env_evidence(root, suite)
    return None if ev is None else hashlib.sha256(ev.encode("utf-8", "surrogateescape")).hexdigest()[:16]


sample_env = env_digest  # the before-run sample a writer puts in its attribution


def line_suffix(root: Path, binding: bool, suite: str | None = None) -> str | None:
    """What a line-keyed receipt (train memo, push stamps) appends: "" unbound (the base);
    bound, `hp=… env=…`; None when bound and `env` is unknown — no read, no write."""
    if not binding:
        return ""
    env = env_digest(root, suite)
    return None if env is None else f"{HP_SUFFIX} env={env}"


def reader_of(paths) -> dict:
    """A reader's attribution inputs: the touched set of its comparison range (None: unknown)."""
    return {"touched": digest(paths)}


def healed(record: dict) -> bool:
    att = record.get("attribution") if isinstance(record.get("attribution"), dict) else {}
    return bool(record.get("retried")) or bool(att.get("healed"))


def reusable(record: dict, reader: dict | None) -> tuple[bool, str]:
    """The predicate, for a bound reader (`bound`). `reader` supplies the reader's range
    (`touched`) and, under `checks.receipt_binding`, its `env` (`certificate.find` and the
    gate runner add their own). No range: still bound, so a healed receipt misses."""
    att = record.get("attribution") if isinstance(record, dict) else None
    if not isinstance(att, dict) or att.get("heal_policy") != HEAL_POLICY:
        return False, "written without the current receipt binding (heal_policy) — not reused"
    if "env" in att or "env" in (reader or {}):
        # `env` binds with `checks.receipt_binding`: a bound reader names its own, and a
        # receipt written bound hits only an equal, known one
        env = att.get("env")
        if not env or env != (reader or {}).get("env"):
            return False, "written under another or an unknown environment (env) — not reused"
    if healed(record):
        mine = (reader or {}).get("touched")
        if not att.get("touched") or not mine or mine != att.get("touched"):
            return False, "a healed run under another comparison range — not reused"
    return True, ""
