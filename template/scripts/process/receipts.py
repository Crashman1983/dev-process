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
import subprocess
from pathlib import Path

HEAL_POLICY = 1  # the version of the binding; a receipt of another version is a miss
HP_SUFFIX = f" hp={HEAL_POLICY}"  # line-keyed receipts (train memo, push stamps) when armed
STATION_ENV = "PROCESS_GATE_STATION"  # who ran the gates (push, review, finish): provenance only
GATE_STAMP_VERSION = 3  # the affirmative gate stamp (`checks.reuse_gates`, U6.2)
ENV_VERSION = 1  # the version of `env_evidence`; another version's digest differs, so it misses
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
        f = id_path(i, root, (rootkeys or {}).get(i))
        if f is None or paths is None:
            unknown.append(str(i))
        elif f in paths:
            hit.append(str(i))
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


def _venv(root: Path) -> Path | None:
    """The project's virtualenv the tests run in: the checkout's own `.venv`, else the main
    checkout's (a linked worktree shares it); None without one."""
    for base in (root, _main_checkout(root)):
        if base is not None and (base / ".venv" / "pyvenv.cfg").is_file():
            return base / ".venv"
    return None


def _main_checkout(root: Path) -> Path | None:
    try:
        done = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    common = Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None
    return common.parent if common is not None and common.name == ".git" else None


def _project_python(root: Path) -> tuple[str, str] | None:
    """`(interpreter, runner)` of the project's test environment, read without running it:
    the venv's base interpreter (`home`, implementation, version) and its pytest version;
    `("none", "absent")` without a venv; None when a venv exists but cannot be read."""
    venv = _venv(root)
    if venv is None:
        return "none", "absent"
    try:
        lines = (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    cfg = {k.strip(): v.strip() for k, sep, v in (ln.partition("=") for ln in lines) if sep}
    version = cfg.get("version_info") or cfg.get("version")
    if not version or not cfg.get("home"):
        return None
    dists = sorted(d.name for d in venv.glob("lib*/*/site-packages/pytest-*.dist-info")) \
        or sorted(d.name for d in venv.glob("Lib/site-packages/pytest-*.dist-info"))
    runner = dists[0][len("pytest-"):-len(".dist-info")] if dists else "absent"
    return f"{cfg['home']} {cfg.get('implementation', '')} {version}".strip(), runner


def env_evidence(root: Path) -> str | None:
    """The shared evidence constructor (U6.1 `env`): the project's test interpreter (the
    venv's base interpreter path and version) and its pytest version, the tracked lockfiles'
    blobs (the dependency set) and the lane identity (`certificate.lane_suffix`: a remote
    lane's host and fingerprint). It names the test environment, not the interpreter that
    runs these scripts (the hook, `uv run` and a plain `python` differ). None when any part
    cannot be named — unknown `env` is a miss."""
    import certificate  # noqa: PLC0415
    root = Path(root)
    lanes = certificate.lane_suffix(root)
    if lanes is None:
        return None
    project = _project_python(root)
    if project is None:
        return None
    python, runner = project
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
    return "\n".join([f"env v{ENV_VERSION}", f"python={python}", f"runner=pytest {runner}",
                      "locks=" + " ".join(sorted(locks)), "lanes=" + lanes.strip()])


def env_digest(root: Path) -> str | None:
    """16 hex digits of `env_evidence`; None: unknown."""
    ev = env_evidence(root)
    return None if ev is None else hashlib.sha256(ev.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def line_suffix(root: Path, binding: bool) -> str | None:
    """What a line-keyed receipt (train memo, push stamps) appends: "" unbound (the base);
    bound, `hp=… env=…`; None when bound and `env` is unknown — no read, no write."""
    if not binding:
        return ""
    env = env_digest(root)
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
