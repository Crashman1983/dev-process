#!/usr/bin/env python3
"""The project's test configuration — `docs/process/testing.local.json`, the one
owner of what the selector, the lanes, the certificates and the train read
(`docs/process/testing.md`, "One test path"). Project data: the template never
writes it. Absent, there is no test configuration — the hook runs its gates and
no tests, nothing is guessed. Present but malformed is an error, never a
silent default (a typo in a map would otherwise skip tests unnoticed).
"""
from __future__ import annotations

import json
import math
import posixpath
import re
import shlex
import sys
from pathlib import Path

sys.dont_write_bytecode = True

CONFIG = "docs/process/testing.local.json"
DEFAULT_LANES = {"scoped": {"wait": 300.0}, "full": {"wait": 3600.0, "nice": 10}}
UNMAPPED = ("full", "skip")
DEFAULT_TIMEOUT = 3600.0
DEFAULT_PREFLIGHT_TIMEOUT = 600.0
DEFAULT_PREBOARD_TIMEOUT = 120.0
DEFAULT_MERGE_SUITE_TIMEOUT = 3600.0
DEFAULT_DEPLOY_TIMEOUT = 1800.0
DEFAULT_INERT = (
    "README.md", "README-*.md", "CHANGELOG.md", "CHANGELOG-*.md",
    "NEWS.md", "NEWS-*.md", "docs/**", "specs/**",
)


def _finite(value) -> bool:
    """A finite number — a huge JSON integer is not one (math.isfinite overflows on it)."""
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


class ConfigError(ValueError):
    """`testing.local.json` is unreadable or malformed — say where, run nothing."""


def _argv(value, where: str, *, required: bool = True) -> list[str] | None:
    if value is None and not required:
        return None
    if not (isinstance(value, list) and value and all(isinstance(a, str) and a for a in value)):
        raise ConfigError(f"{where} must be a non-empty list of strings (an argv, no shell)")
    return list(value)


def _strings(value, where: str) -> list[str]:
    if not (isinstance(value, list) and all(isinstance(a, str) and a for a in value)):
        raise ConfigError(f"{where} must be a list of non-empty strings")
    return list(value)


def _lanes(raw) -> dict[str, dict]:
    if raw is None:
        return {k: dict(v) for k, v in DEFAULT_LANES.items()}
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("lanes must be an object of lane name → {wait, nice}")
    lanes: dict[str, dict] = {}
    for name, spec in raw.items():
        if not (isinstance(name, str) and name.replace("-", "").replace("_", "").isalnum()):
            raise ConfigError(f"lanes: {name!r} is no lane name (letters, digits, - and _)")
        if not isinstance(spec, dict):
            raise ConfigError(f"lanes.{name} must be an object")
        wait = spec.get("wait", DEFAULT_LANES.get(name, {}).get("wait", 300.0))
        nice = spec.get("nice", 0)
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) \
                or not _finite(wait) or wait < 0:
            raise ConfigError(f"lanes.{name}.wait must be finite seconds ≥ 0")
        if isinstance(nice, bool) or not isinstance(nice, int) or not 0 <= nice <= 19:
            raise ConfigError(f"lanes.{name}.nice must be an integer 0-19")
        entry: dict = {"wait": float(wait), "nice": nice}
        slots_raw = spec.get("slots")
        resources_raw = spec.get("resources")
        if slots_raw is not None:
            if isinstance(slots_raw, bool) or not isinstance(slots_raw, int) or slots_raw < 1:
                raise ConfigError(f"lanes.{name}.slots must be an integer ≥ 1")
            entry["slots"] = slots_raw
        if resources_raw is not None:
            res = _strings(resources_raw, f"lanes.{name}.resources")
            if not res:
                raise ConfigError(f"lanes.{name}.resources must be a non-empty list of unique strings")
            if len(set(res)) != len(res):
                raise ConfigError(f"lanes.{name}.resources contains duplicate entries")
            if slots_raw is not None and slots_raw != len(res):
                raise ConfigError(f"lanes.{name}.slots ({slots_raw}) must equal len(resources) ({len(res)})")
            entry["slots"] = len(res)
            entry["resources"] = res
        entry.update(_remote_lane(name, spec))
        lanes[name] = entry
    return lanes


# a remote lane (v2.117, #488, `lane.py`): `lane.py run` on it runs on `host` over ssh
REMOTE_KEYS = ("host", "remote_root", "require", "tools", "match_local", "setup", "env",
               "artifacts", "busy_window",
               # v2.118 #497: the command's argv prefix (a pid namespace), the host's own fixed
               # environment, host-provisioned path prefixes, the run's own deadline, and
               # cache names the `stray` report skips
               "runner", "host_env", "host_paths", "run_timeout", "scratch")
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]*\Z")
_REMOTE_ROOT = re.compile(r"/[A-Za-z0-9._/-]+\Z")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]\Z")
# set by the wrapper itself, or local only: never sent from the caller's environment
RESERVED_ENV = ("PROCESS_LANE_HERE", "PROCESS_LANE_DIR", "PROCESS_LANE_POLICY", "PROCESS_SUITE_ABORT",
                "PROCESS_LANE_HELD", "PROCESS_LANE_SLOT", "PROCESS_LANE_RESOURCE", "PROCESS_LANE_CLOCK",
                "PROCESS_LANE_REMOTE_RUN",
                "MAKEFLAGS", "GNUMAKEFLAGS", "MAKELEVEL", "MFLAGS",
                # v2.118 #497: set by `lane.py run --out` and by the suite's caller
                "PROCESS_LANE_OUT", "PROCESS_LANE_ROOT", "PROCESS_SUITE_DEADLINE")
SUITE_DEADLINE_ENV = "PROCESS_SUITE_DEADLINE"


def suite_deadline(environ) -> float | None:
    """The suite's absolute deadline (Unix epoch seconds) the caller handed down in
    `PROCESS_SUITE_DEADLINE` (v2.118 #497), or None: unset, empty, no number, or not
    finite all count as absent — one parser for `train`, `flakes` and `lane.py`."""
    raw = (environ.get(SUITE_DEADLINE_ENV) or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def suite_deadline_malformed(environ) -> bool:
    """True when `PROCESS_SUITE_DEADLINE` is set, non-empty, and no finite number —
    `lane.py` fails closed on it (exit 2), the writers replace it."""
    return bool((environ.get(SUITE_DEADLINE_ENV) or "").strip()) and suite_deadline(environ) is None


def export_suite_deadline(env: dict, timeout: float | None, now: float | None = None) -> dict:
    """`env` with `PROCESS_SUITE_DEADLINE` = the earlier of an inherited valid value and
    now + `timeout` (nested runs keep the earlier one). Without a timeout: `env` as is."""
    if timeout is None:
        return env
    import time as _time  # noqa: PLC0415
    mine = (_time.time() if now is None else now) + float(timeout)
    inherited = suite_deadline(env)
    out = dict(env)
    out[SUITE_DEADLINE_ENV] = repr(min(inherited, mine) if inherited is not None else mine)
    return out


def _remote_lane(name: str, spec: dict) -> dict:
    """The remote keys of lane `name`, validated; {} for a local lane. Every remote
    command is built from these with `shlex.quote`, but the host and the root are
    checked here too: a leading `-` would be an ssh option (`-oProxyCommand=…`)."""
    given = [k for k in REMOTE_KEYS if k in spec]
    if not given:
        return {}
    where = f"lanes.{name}"
    if "host" not in spec:
        raise ConfigError(f"{where}: {', '.join(given)} need a `host` (a remote lane)")
    host, root = spec.get("host"), spec.get("remote_root")
    if not (isinstance(host, str) and _HOST.match(host)):
        raise ConfigError(f"{where}.host must be an ssh host or alias (letters, digits, . _ @ -; "
                          f"no leading -)")
    if not (isinstance(root, str) and _REMOTE_ROOT.match(root) and ".." not in root.split("/")
            and "//" not in root and "." not in root.split("/") and root.rstrip("/")):
        raise ConfigError(f"{where}.remote_root must be an absolute path on the host below / "
                          f"(letters, digits, . _ / -; no . or .. parts, no //)")
    out: dict = {"host": host, "remote_root": root.rstrip("/") or "/"}
    for key in ("require", "tools", "match_local"):
        if key in spec:
            out[key] = _strings(spec[key], f"{where}.{key}")
    if "setup" in spec:
        out["setup"] = _argv(spec["setup"], f"{where}.setup")
    if "env" in spec:
        names = _strings(spec["env"], f"{where}.env")
        for n in names:
            if not _ENV_NAME.match(n) or n in RESERVED_ENV:
                raise ConfigError(f"{where}.env: {n!r} is no variable name the lane may send "
                                  f"(reserved: {', '.join(RESERVED_ENV)})")
        out["env"] = names
    if "artifacts" in spec:
        raw = spec["artifacts"]
        if not isinstance(raw, list):
            raise ConfigError(f"{where}.artifacts must be a list of paths inside the repository")
        out["artifacts"] = [_inside(p, f"{where}.artifacts[{i}]") for i, p in enumerate(raw)]
        for i, p in enumerate(out["artifacts"]):
            if ".git" in (part.lower() for part in Path(p).parts):
                raise ConfigError(f"{where}.artifacts[{i}]: nothing comes back into a `.git` directory")
        if "." in out["artifacts"]:
            raise ConfigError(f"{where}.artifacts: `.` is the whole checkout (git internals included) "
                              "— name the directories the run writes")
    if "runner" in spec:
        out["runner"] = _argv(spec["runner"], f"{where}.runner")
    if "host_env" in spec:
        raw_env = spec["host_env"]
        if not isinstance(raw_env, dict):
            raise ConfigError(f"{where}.host_env must be an object of variable name → string")
        for n, v in raw_env.items():
            if not (isinstance(n, str) and _ENV_NAME.match(n)) or n in RESERVED_ENV or not isinstance(v, str):
                raise ConfigError(f"{where}.host_env: {n!r} must be a variable name the lane may set, with "
                                  f"a string value (reserved: {', '.join(RESERVED_ENV)})")
        out["host_env"] = dict(raw_env)
    if "host_paths" in spec:
        raw_paths = spec["host_paths"]
        if not isinstance(raw_paths, list):
            raise ConfigError(f"{where}.host_paths must be a list of absolute path prefixes on the host")
        paths = []
        for i, p in enumerate(raw_paths):
            if not (isinstance(p, str) and p.startswith("/") and p.rstrip("/")
                    and ".." not in p.split("/") and "." not in p.split("/")[1:]):
                raise ConfigError(f"{where}.host_paths[{i}] must be an absolute prefix below / (no . or ..)")
            paths.append(p.rstrip("/"))
        out["host_paths"] = paths
    if "run_timeout" in spec:
        val = spec["run_timeout"]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not _finite(val) or val <= 0:
            raise ConfigError(f"{where}.run_timeout must be finite seconds > 0")
        out["run_timeout"] = float(val)
    if "scratch" in spec:
        out["scratch"] = _strings(spec["scratch"], f"{where}.scratch")
    if "busy_window" in spec:
        bw = spec["busy_window"]
        if not (isinstance(bw, dict) and set(bw) <= {"from", "to", "policy"}
                and all(isinstance(bw.get(k), str) and _HHMM.match(bw[k]) for k in ("from", "to"))
                and bw.get("policy", "warn") in ("warn", "defer")):
            raise ConfigError(f"{where}.busy_window must be {{from: HH:MM, to: HH:MM, "
                              f"policy: warn|defer}}")
        out["busy_window"] = {"from": bw["from"], "to": bw["to"], "policy": bw.get("policy", "warn")}
    return out


def _map(raw, where: str) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError(f"{where} must be a list of {{from, to}} entries")
    out = []
    for i, entry in enumerate(raw):
        here = f"{where}[{i}]"
        if not (isinstance(entry, dict) and isinstance(entry.get("from"), str) and entry["from"]):
            raise ConfigError(f"{here} needs `from`: a path pattern")
        out.append({"from": entry["from"], "to": _strings(entry.get("to"), f"{here}.to")})
        if not out[-1]["to"]:
            raise ConfigError(f"{here}.to names no target")
    return out


def _pins(raw, where: str) -> dict[str, list[str]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be an object of subject → [test targets]")
    if not all(raw):
        raise ConfigError(f"{where}: an empty subject")
    return {subject: _strings(targets, f"{where}.{subject}") for subject, targets in raw.items()}


def _stack(name: str, raw) -> dict:
    where = f"stacks.{name}"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be an object")
    unmapped = raw.get("unmapped", "full")
    if unmapped not in UNMAPPED:
        raise ConfigError(f"{where}.unmapped must be one of {', '.join(UNMAPPED)}")
    timeout = raw.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not _finite(timeout) or timeout <= 0:
        raise ConfigError(f"{where}.timeout must be finite seconds > 0")
    cwd = raw.get("cwd", ".")
    if not isinstance(cwd, str) or Path(cwd).is_absolute() or ".." in Path(cwd).parts:
        raise ConfigError(f"{where}.cwd must be a path inside the repository")
    runner = _argv(raw.get("runner"), f"{where}.runner")
    if "{paths}" not in runner:
        raise ConfigError(f"{where}.runner needs the `{{paths}}` placeholder")
    stack = {
        "name": name,
        "paths": _strings(raw.get("paths"), f"{where}.paths"),
        "cwd": cwd.rstrip("/") or ".",
        "runner": runner,
        "full": _argv(raw.get("full"), f"{where}.full", required=False),
        "tests": _strings(raw.get("tests", []), f"{where}.tests"),
        "map": _map(raw.get("map"), f"{where}.map"),
        "pins": _pins(raw.get("pins"), f"{where}.pins"),
        "unmapped": unmapped,
        "select": _argv(raw.get("select"), f"{where}.select", required=False),
        "timeout": float(timeout),
    }
    # the stack's own environment check (#373): exit 3 = this host cannot run the stack.
    # Present only when set, so the evidence of a project without one stays the same
    preflight = _argv(raw.get("preflight"), f"{where}.preflight", required=False)
    if preflight:
        stack["preflight"] = preflight
    if "exclude" in raw:
        excl = _strings(raw["exclude"], f"{where}.exclude")
        if excl:
            stack["exclude"] = excl
    if "include_docs" in raw:
        if not isinstance(raw["include_docs"], bool):
            raise ConfigError(f"{where}.include_docs must be a boolean")
        if raw["include_docs"]:
            stack["include_docs"] = True
    if not stack["paths"]:
        raise ConfigError(f"{where}.paths names no path prefix")
    if unmapped == "full" and stack["full"] is None:
        raise ConfigError(f"{where}: unmapped=full needs a `full` command")
    return stack


def _areas(raw) -> dict[str, list[str]]:
    """{area name: globs} — what a change contains (`testing.md`, "Areas"). An
    empty list is a statement: this repository has no such content. Only `inert`
    accepts `"default"` or `"@default"` in its list to opt into `DEFAULT_INERT`."""
    if not isinstance(raw, dict):
        raise ConfigError("areas must be an object of area name → list of globs")
    out: dict[str, list[str]] = {}
    for name, globs in raw.items():
        if not (isinstance(name, str) and name):
            raise ConfigError("areas: an area needs a name")
        if name == "inert" and globs == "default":
            out[name] = list(DEFAULT_INERT)
            continue
        items = _strings(globs, f"areas.{name}")
        if name == "inert" and "@default" in items:
            expanded: list[str] = []
            for item in items:
                for cand in (DEFAULT_INERT if item == "@default" else (item,)):
                    if cand not in expanded:
                        expanded.append(cand)
            out[name] = expanded
        else:
            out[name] = items
    return out


_FORBIDDEN_DISPOSABLE = frozenset({"*", "**", ".*", ".env", ".env*"})
_DISPOSABLE_CANARIES = (".env", ".env.local", ".env.production", ".git", "secrets.json", "notes.txt")


def _worktree_disposable(raw) -> list[str]:
    """Single basename patterns for project-specific disposable ignored dirs/files
    in worktrees (no path separators, no `..`, no character classes, no catch-all or
    `.env`/secret-matching wildcards)."""
    import fnmatch  # noqa: PLC0415
    items = _strings(raw, "worktree_disposable_ignored")
    cleaned: list[str] = []
    for item in items:
        s = item.strip()
        if not s or "/" in s or "\\" in s or ".." in s or "[" in s or "]" in s:
            raise ConfigError(f"worktree_disposable_ignored: {item!r} must be a single basename pattern")
        low = s.lower()
        if (low in _FORBIDDEN_DISPOSABLE or low.startswith(".env") or s.strip("*?") == ""
                or any(fnmatch.fnmatchcase(probe, s) or fnmatch.fnmatchcase(probe, low)
                       for probe in _DISPOSABLE_CANARIES)):
            raise ConfigError(f"worktree_disposable_ignored: {item!r} is too broad or secret-bearing")
        cleaned.append(s)
    return cleaned


def _parcels(raw) -> dict[str, list[str]]:
    """{parcel name: [globs]} — logical code/UI parcels for scope/split guidance."""
    if not isinstance(raw, dict):
        raise ConfigError("parcels must be an object of parcel name → list of globs")
    out: dict[str, list[str]] = {}
    for name, globs in raw.items():
        if not (isinstance(name, str) and name.strip()):
            raise ConfigError("parcels: a parcel needs a non-empty name")
        items = _strings(globs, f"parcels.{name}")
        if not items:
            raise ConfigError(f"parcels.{name} must list at least one glob")
        out[name] = items
    return out


RED_IDS_KEYS = ("lastfailed", "rootdir", "stage")
# v2.117 (#490): `"narrow": true` opts one unit into the narrowed re-run — a stage of the
# merge suite or a test_select stack step — with the lane it runs on
RED_IDS_HEAL_KEYS = ("narrow", "stack", "lane")
_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _inside(value, where: str) -> str:
    """A relative path inside the repository, `/`-separated, without `..`."""
    if not (isinstance(value, str) and value) or Path(value).is_absolute() \
            or value.startswith(("/", "\\")) or ".." in Path(value.replace("\\", "/")).parts:
        raise ConfigError(f"{where} must be a relative path inside the repository (no `..`)")
    return Path(value).as_posix()


def _red_ids(raw, stacks: frozenset[str] = frozenset(), lanes: frozenset[str] = frozenset()) -> list[dict]:
    """Where the red tests of a suite-red run are read, and which units may narrow:

    - measure-only (v2.88): `{lastfailed, rootdir?, stage?}` — pytest's own `lastfailed`,
      read by the train's measure; returned exactly as before (three keys);
    - narrowed re-run (v2.117, #490): `{"stage": "<name>", "narrow": true}` or
      `{"stack": "<name>", "narrow": true}`, optional `lane` (the lane the unit runs on),
      `lastfailed`, `rootdir`. With it the project asserts that the unit's post-steps do
      not depend on what its tests produced (testing.md, "Healing a red run").

    A unit name is one path-safe token; a unit is opted in once; every `lastfailed` file
    belongs to one entry. A malformed entry is a ConfigError like any other key."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError("red_ids must be a list of {lastfailed, rootdir, stage} entries")
    out: list[dict] = []
    seen: dict[str, int] = {}
    units: dict[tuple[str, str], int] = {}

    def claim(path: str, here: str, key: str, i: int) -> None:
        if path in seen:
            # two units writing one file: it would name the tests of the other one
            raise ConfigError(f"{here}.{key} names the file of red_ids[{seen[path]}] — each stage needs its own")
        seen[path] = i

    for i, entry in enumerate(raw):
        here = f"red_ids[{i}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{here} must be an object {{lastfailed, rootdir, stage}}")
        known = RED_IDS_KEYS + RED_IDS_HEAL_KEYS
        unknown = sorted(set(entry) - set(known))
        if unknown:
            raise ConfigError(f"{here}: unknown key(s) {', '.join(unknown)} (known: {', '.join(known)})")
        rootdir = _inside(entry.get("rootdir", "."), f"{here}.rootdir")
        stage = entry.get("stage")
        if stage is not None and not (isinstance(stage, str) and stage.strip()):
            raise ConfigError(f"{here}.stage must be a stage name")
        if not any(k in entry for k in RED_IDS_HEAL_KEYS):
            lastfailed = _inside(entry.get("lastfailed"), f"{here}.lastfailed")
            claim(lastfailed, here, "lastfailed", i)
            out.append({"lastfailed": lastfailed, "rootdir": rootdir, "stage": stage})
            continue
        if entry.get("narrow") is not True:
            raise ConfigError(f"{here}: stack and lane belong to a narrowed unit — it needs \"narrow\": true")
        stack = entry.get("stack")
        if stack is not None and not (isinstance(stack, str) and stack.strip()):
            raise ConfigError(f"{here}.stack must be a stack name")
        if (stage is None) == (stack is None):
            raise ConfigError(f"{here} names exactly one unit: stage or stack")
        kind, name = ("stage", stage) if stage is not None else ("stack", stack)
        if not _UNIT_NAME.fullmatch(name):
            raise ConfigError(f"{here}.{kind} must be one name of letters, digits, `.`, `_`, `-`")
        if (kind, name) in units:
            raise ConfigError(f"{here}: the {kind} {name!r} is opted in by red_ids[{units[(kind, name)]}] already")
        units[(kind, name)] = i
        if stack is not None and stack not in stacks:
            raise ConfigError(f"{here}.stack {stack!r} is no configured stack")
        lastfailed = None
        if entry.get("lastfailed") is not None:
            lastfailed = _inside(entry["lastfailed"], f"{here}.lastfailed")
            claim(lastfailed, here, "lastfailed", i)
        lane = entry.get("lane")
        if lane is not None and lane not in lanes:
            raise ConfigError(f"{here}.lane {lane!r} is no configured lane")
        out.append({"lastfailed": lastfailed, "rootdir": rootdir, "stage": stage, "stack": stack,
                    "lane": lane, "narrow": True})
    return out


def _frontend_lane(raw) -> dict:
    required = {"paths", "contract", "excluded", "suite", "screens"}
    if not isinstance(raw, dict) or not required <= raw.keys() or raw.keys() - (required | {"dependencies"}):
        raise ConfigError("frontend_lane needs paths, contract, excluded, suite and screens "
                          "(optionally dependencies)")
    result = {}
    for key in ("paths", "contract", "excluded", "dependencies"):
        if key not in raw:
            continue
        where = f"frontend_lane.{key}"
        globs = _strings(raw[key], where)
        if (not globs and key != "dependencies") or len(globs) != len(set(globs)):
            raise ConfigError(f"{where} needs unique globs and cannot be empty when required")
        for glob in globs:
            parts = glob.removesuffix("/").split("/")
            if (not glob.strip() or glob.startswith(("/", "./")) or "\\" in glob or "\0" in glob
                    or re.match(r"^[A-Za-z]:", glob) or any(p in ("", ".", "..") for p in parts)):
                raise ConfigError(f"{where}: {glob!r} must be a relative glob")
            if key == "paths":
                first = parts[0]
                capture = first.startswith("{") and first.endswith("}") and first[1:-1].isidentifier()
                if capture or any(char in first for char in "*?["):
                    raise ConfigError(f"{where}: {glob!r} must start with a literal path segment")
        result[key] = globs
    suite = raw["suite"]
    if not isinstance(suite, str) or not suite.strip() or "\0" in suite:
        raise ConfigError("frontend_lane.suite must be a nonblank shell command")
    screens = _strings(raw["screens"], "frontend_lane.screens")
    if (not screens or len(screens) != len(set(screens))
            or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", screen) for screen in screens)):
        raise ConfigError("frontend_lane.screens needs unique literal screenshot IDs")
    return {**result, "suite": suite.strip(), "screens": screens}


def _validate_scoped_lane(value, config: dict) -> None:
    full = config["lanes"].get("full", {})
    scoped = config["lanes"].get("scoped")
    stacks = config["stacks"]
    stack = stacks[0] if len(stacks) == 1 else {}
    requirements = (
        (value == "full", 'scoped_lane must be "full"'),
        (full.get("host"), "lanes.full must be remote"),
        ("run_timeout" in full, "lanes.full needs run_timeout"),
        (full.get("slots", 1) == 1 and "resources" not in full,
         "lanes.full needs one lock (slots=1, no resources)"),
        (config["lane_dir"] and Path(config["lane_dir"]).is_absolute(), "lane_dir must be absolute"),
        (scoped is not None and not scoped.get("host"), "lanes.scoped must be local"),
        (len(stacks) == 1, "stacks must contain exactly one stack"),
        (stack.get("cwd") == ".", "the stack's cwd must be the repository root"),
        (not stack.get("select"), "the stack cannot use select"),
        (config["test_workers"] is None, "test_workers must be unset"),
        (not full.get("env") and not full.get("host_env"), "lanes.full cannot use env or host_env"),
    )
    for met, message in requirements:
        if not met:
            raise ConfigError(f"{message}; remove scoped_lane for this profile")


def parse(data) -> dict:
    """The validated configuration from the decoded JSON."""
    if not isinstance(data, dict):
        raise ConfigError("the configuration must be a JSON object")
    known = {"lane_dir", "lanes", "certificate_env", "merge_suite", "merge_scope", "preflight",
             "preflight_timeout", "preboard", "preboard_timeout", "stacks", "areas", "red_ids",
             "worktree_disposable_ignored", "parcels", "merge_suite_timeout", "deploy_timeout",
             "test_workers", "timeout_signatures", "ui_fixture", "ui_live_acceptance",
             "select_shadow", "train_select", "train_worktree", "frontend_lane", "scoped_lane",
             "docs_conflict_review", "train", "checks"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ConfigError(f"unknown key(s): {', '.join(unknown)} (known: {', '.join(sorted(known))})")
    if "train_worktree" in data and not isinstance(data["train_worktree"], bool):
        raise ConfigError("train_worktree must be true or false")
    lane_dir = data.get("lane_dir")
    if lane_dir is not None and not (isinstance(lane_dir, str) and lane_dir):
        raise ConfigError("lane_dir must be a path")
    suite = data.get("merge_suite")
    if suite is not None and not (isinstance(suite, str) and suite.strip()):
        raise ConfigError("merge_suite must be the train's suite command (a string, as --suite)")
    preflight_timeout = data.get("preflight_timeout", DEFAULT_PREFLIGHT_TIMEOUT)
    if isinstance(preflight_timeout, bool) or not isinstance(preflight_timeout, (int, float)) \
            or not _finite(preflight_timeout) or preflight_timeout <= 0:
        raise ConfigError("preflight_timeout must be finite seconds > 0")
    stacks_raw = data.get("stacks", {})
    if not isinstance(stacks_raw, dict):
        raise ConfigError("stacks must be an object of stack name → stack")
    if "preflight_timeout" in data and data.get("preflight") is None and not any(
            isinstance(s, dict) and s.get("preflight") is not None for s in stacks_raw.values()):
        raise ConfigError("preflight_timeout without a preflight times nothing")
    preboard_timeout = data.get("preboard_timeout", DEFAULT_PREBOARD_TIMEOUT)
    if isinstance(preboard_timeout, bool) or not isinstance(preboard_timeout, (int, float)) \
            or not _finite(preboard_timeout) or preboard_timeout <= 0:
        raise ConfigError("preboard_timeout must be finite seconds > 0")
    if "preboard_timeout" in data and data.get("preboard") is None:
        raise ConfigError("preboard_timeout without a preboard times nothing")
    parsed: dict = {
        "lane_dir": lane_dir,  # a relative one is the project root's (`lane.config`)
        "lanes": _lanes(data.get("lanes")),
        "certificate_env": _strings(data.get("certificate_env", []), "certificate_env"),
        "merge_suite": suite.strip() if suite else None,
        # argv whose stdout names the stages the merge suite will run; it joins the merge
        # certificate's evidence (`certificate.merge_evidence`, #226)
        "merge_scope": _argv(data.get("merge_scope"), "merge_scope", required=False),
        # the environment check before any test runs: red is the host's, never a test's
        "preflight": _argv(data.get("preflight"), "preflight", required=False),
        "preflight_timeout": float(preflight_timeout),
        # the train's check of seconds per candidate on base+candidate before it boards (#386)
        "preboard": _argv(data.get("preboard"), "preboard", required=False),
        "preboard_timeout": float(preboard_timeout),
        "stacks": [_stack(name, raw) for name, raw in stacks_raw.items()],
        "areas": _areas(data.get("areas", {})),
    }
    # where the red tests of a suite-red run are read (v2.88, #378), and which units may
    # heal by one re-run (v2.117, #490)
    parsed["red_ids"] = _red_ids(data.get("red_ids"), frozenset(s["name"] for s in parsed["stacks"]),
                                 frozenset(parsed["lanes"]))
    # the worker count a certifying run exports as PROCESS_TEST_WORKERS; a memory repeat
    # halves it (#490). None: nothing exported, nothing halved
    workers = data.get("test_workers")
    if workers is not None and (isinstance(workers, bool) or not isinstance(workers, int) or workers < 1):
        raise ConfigError("test_workers must be an integer ≥ 1")
    parsed["test_workers"] = workers
    # literal texts the train also reads as a timeout in a red run's failures (v2.119 T, #501);
    # only when present, so an unchanged config keeps the push stamp's `proved` hash
    if "timeout_signatures" in data:
        parsed["timeout_signatures"] = _timeout_signatures(data["timeout_signatures"])
    if "worktree_disposable_ignored" in data:
        parsed["worktree_disposable_ignored"] = _worktree_disposable(data["worktree_disposable_ignored"])
    if "parcels" in data:
        parsed["parcels"] = _parcels(data["parcels"])
    for key in ("merge_suite_timeout", "deploy_timeout"):
        if key in data:
            val = data[key]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not _finite(val) or val <= 0:
                raise ConfigError(f"{key} must be finite seconds > 0")
            parsed[key] = float(val)
    if "ui_fixture" in data:
        parsed["ui_fixture"] = _ui_fixture(data["ui_fixture"])
    if "ui_live_acceptance" in data:
        if type(data["ui_live_acceptance"]) is not bool:
            raise ConfigError("ui_live_acceptance must be true or false")
        parsed["ui_live_acceptance"] = data["ui_live_acceptance"]
    if "frontend_lane" in data:
        parsed["frontend_lane"] = _frontend_lane(data["frontend_lane"])
    if "scoped_lane" in data:
        _validate_scoped_lane(data["scoped_lane"], parsed)
        parsed["scoped_lane"] = "full"
    if "train_select" in data:
        parsed["train_select"] = _train_select(data["train_select"], parsed)
    # #539: true keeps the code review's rule for a conflict resolved under `docs/`
    # (docs that are built or tested). Only when present: an unchanged config keeps
    # the push stamp's hash
    if "docs_conflict_review" in data:
        if type(data["docs_conflict_review"]) is not bool:
            raise ConfigError("docs_conflict_review must be true or false")
        parsed["docs_conflict_review"] = data["docs_conflict_review"]
    # v2.135 U7.1: the adaptive train (`train.adaptive`, off) and its ceiling; only when
    # present, so an unchanged config keeps the push stamp's hash
    if "train" in data:
        block = _train_block(data["train"])
        # review B4-r3 #8: a block of only U7.2 flags, all false, is the absent block —
        # no adaptive defaults inserted (the push stamp's hash stays the base's)
        if data["train"] and set(data["train"]) <= set(TRAIN_FLAGS) and not any(data["train"].values()):
            block = None
        if block is not None:
            parsed["train"] = block
    # v2.135 U6 (I4): the receipt flags `checks.receipt_binding` and `checks.reuse_gates`,
    # off by default; only when present, so an unchanged config keeps the push stamp's hash
    if "checks" in data:
        raw = data["checks"]
        if not isinstance(raw, dict) or set(raw) - set(CHECK_FLAGS):
            raise ConfigError(f"checks must be an object with only {', '.join(f'`{f}`' for f in CHECK_FLAGS)}")
        for flag, value in raw.items():
            if type(value) is not bool:
                raise ConfigError(f"checks.{flag} must be true or false")
        # a flag set false is the default: parsed like an absent one, so writing the
        # defaults out keeps the push stamp's hash (review B4-r1 #8)
        armed = {flag: True for flag, value in raw.items() if value is True}
        # v2.139 E (U1): the uv form widens the quarantine, so it needs the quarantine armed
        if armed.get("quarantine_uv") and not armed.get("quarantine"):
            raise ConfigError("checks.quarantine_uv needs checks.quarantine: true")
        if armed:
            parsed["checks"] = armed
    return parsed


CHECK_FLAGS = ("receipt_binding", "reuse_gates", "quarantine",  # v2.135 U6.1/U6.2; v2.136 Q (#490)
               "quarantine_uv",  # v2.139 E (U1): `uv run python -m pytest` for the quarantine
               "finish_merge",  # v2.139 M1: finish merge fallback + first-parent rule (#536)
               "d8_clean_merge")  # v2.139 M2: D8 keeps an n/a across a clean merge of main (#537)
TRAIN_FLAGS = ("touched_never_heal",)  # v2.135 U7.2
TRAIN_MAX_ABOARD = 4


def _train_block(raw) -> dict:
    if not isinstance(raw, dict) or set(raw) - {"adaptive", "max_aboard", *TRAIN_FLAGS}:
        raise ConfigError("train must be an object with only `adaptive`, `max_aboard` and `touched_never_heal`")
    for flag in ("adaptive", *TRAIN_FLAGS):
        if flag in raw and type(raw[flag]) is not bool:
            raise ConfigError(f"train.{flag} must be true or false")
    ceiling = raw.get("max_aboard", TRAIN_MAX_ABOARD)
    if type(ceiling) is not int or not 1 <= ceiling <= 20:
        raise ConfigError(f"train.max_aboard must be an integer from 1 to 20, got {ceiling!r}")
    # U7.2's flag only when set: an unchanged block keeps its parsed form (and the stamp hash)
    return {"adaptive": raw.get("adaptive", False), "max_aboard": ceiling,
            **{f: True for f in TRAIN_FLAGS if raw.get(f) is True}}


def config_at(root: Path, ref: str | None) -> dict | None:
    """The configuration as the file stands at `ref` (None: the working tree).
    No file there is the empty configuration; None when it cannot be read
    there — the caller decides what that means."""
    if ref is None:
        try:
            cfg = load(root)
        except ConfigError:
            return None
        return cfg if cfg else parse({})
    import subprocess  # noqa: PLC0415

    try:
        r = subprocess.run(["git", "show", f"{ref}:{CONFIG}"], cwd=root,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        return None
    if r.returncode != 0:
        exists = subprocess.run(["git", "cat-file", "-e", f"{ref}^{{commit}}"], cwd=root,
                                capture_output=True)
        return parse({}) if exists.returncode == 0 else None  # no file at a real ref
    try:
        return parse(json.loads(r.stdout))
    except (ValueError, ConfigError):
        return None


def config_at_strict(root: Path, ref: str | None) -> dict | None:
    """`config_at` for a gate that grants coverage (#539): the file as it stands
    at `ref`, read past replace refs and with a deadline. No file there — proven
    by `ls-tree` — is the empty configuration; anything git, UTF-8, JSON or
    `parse` cannot read is None, never an empty one, and so is a file that is no
    regular 100644 blob (a symlink, say) or a `ref` that is no commit (an option,
    an index stage such as `:0`). `ref=None`: the working tree."""
    if ref is None:
        try:
            cfg = load(root)
        except ConfigError:
            return None
        return cfg if cfg else parse({})
    if not isinstance(ref, str) or not ref or ref.startswith("-") or ":" in ref:
        return None
    import subprocess  # noqa: PLC0415

    from process_git import git_environment  # noqa: PLC0415

    def git(*args):
        return subprocess.run(["git", *args], cwd=root, env=git_environment(),
                              capture_output=True, timeout=30)
    try:
        tree = git("ls-tree", "-z", f"{ref}^{{commit}}", "--", CONFIG)
        if tree.returncode:
            return None
        if not tree.stdout:
            return parse({})  # proven absence at a real commit
        entry, _tab, path = tree.stdout.rstrip(b"\0").decode("utf-8").partition("\t")
        mode, kind, oid = (entry.split(" ") + ["", "", ""])[:3]
        if (path != CONFIG or mode != "100644" or kind != "blob"
                or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid)):
            return None
        blob = git("cat-file", "blob", oid)
        if blob.returncode:
            return None
        return parse(json.loads(blob.stdout.decode("utf-8")))
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError, ValueError, ConfigError):
        return None


def areas_at(root: Path, ref: str | None) -> dict[str, list[str]] | None:
    """The areas as the file stands at `ref` (None: the working tree); None
    when they cannot be read there — the caller decides what that means."""
    cfg = config_at(root, ref)
    return None if cfg is None else cfg["areas"]


def load(root: Path) -> dict | None:
    """The configuration of the repository at `root`; None when it has none.
    Raises ConfigError when the file exists but cannot be used."""
    path = root / CONFIG
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ConfigError(f"{CONFIG}: {exc}") from exc
    try:
        return parse(data)
    except ConfigError as exc:
        raise ConfigError(f"{CONFIG}: {exc}") from exc


def lane_script(root: Path) -> Path | None:
    """The lane script whose `status` the tower, the train and dispatch read: a
    project's own `scripts/lane.py` while it still has one (its hooks use it),
    else the template's — once the project configures its tests."""
    own = root / "scripts" / "lane.py"
    if own.is_file():
        return own
    shipped = root / "scripts" / "process" / "lane.py"
    return shipped if shipped.is_file() and (root / CONFIG).is_file() else None


_LANE_STATUS = re.compile(
    r"[\w-]+: (?:free(?: \(\d+ slots\))?|held by \S.*|"
    r"\d+/\d+ slots busy.*held by \S.*)"
)


def lane_status(root: Path, env: dict | None = None, *, checked: bool = False) -> list[str]:
    """`lane.py status`, one line per lane (`<lane>: free` / `<lane>: held by …`);
    empty when the project has no lanes. Checked reads raise ConfigError when
    a configured script cannot give a usable status in 20 s."""
    import subprocess  # noqa: PLC0415

    script = lane_script(root)
    if script is None:
        return []
    try:
        r = subprocess.run([sys.executable, str(script), "status"], cwd=root,
                           capture_output=True, text=True, timeout=20, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if checked:
            raise ConfigError(f"cannot read lane status: {exc}") from exc
        return []
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    if checked and (r.returncode or not lines or not all(_LANE_STATUS.fullmatch(ln) for ln in lines)):
        detail = f"exit {r.returncode}" if r.returncode else "empty or malformed status"
        raise ConfigError(f"cannot read lane status: {detail}")
    return lines


TIMEOUT_SIGNATURES_MAX = 20
TIMEOUT_SIGNATURE_CHARS = 200


def _timeout_signatures(raw) -> list[str]:
    """`timeout_signatures` (v2.119 T, #501): literal substrings, never regexes (a regex
    could backtrack and freeze the train) — added to the train's own, never replacing one."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > TIMEOUT_SIGNATURES_MAX or not all(
            isinstance(s, str) and s and len(s) <= TIMEOUT_SIGNATURE_CHARS for s in raw):
        raise ConfigError(f"timeout_signatures must be a list of at most {TIMEOUT_SIGNATURES_MAX} non-empty "
                          f"texts of at most {TIMEOUT_SIGNATURE_CHARS} characters (literal, not regexes)")
    return list(raw)


# --- v2.119 U (#498): the stress fixture of the UI screenshots ----------------------------

# a reason that is a template, not a call — pinned to `check_review.PLACEHOLDER` by a parity
# test: this module stays stdlib-only and imports no sibling
_PLACEHOLDER = r"(?!<|TODO\b|(?i:todo)(?![\w-])|…|\.\.\.)"
_NONE_FIXTURE = re.compile(r"^\s*none\s*(?:—|–|-|:)\s*(?P<reason>" + _PLACEHOLDER + r"\S.*?)\s*$",
                           re.IGNORECASE | re.DOTALL)
UI_FIXTURE_KEYS = ("generator", "min_longest", "min_entries", "timeout")
DEFAULT_FIXTURE_ENTRIES = 20
DEFAULT_FIXTURE_TIMEOUT = 300.0


def reasoned(text: str) -> bool:
    """A reason as the UI rules read one: at least three word characters, not a template."""
    return len(re.findall(r"\w", text or "")) >= 3 and re.match(_PLACEHOLDER, text.strip()) is not None


def _ui_fixture(raw) -> dict:
    """`ui_fixture`: the project's stress-data generator for UI screenshots, or the
    statement `"none — <reason>"` (a UI without names or lists). Returns
    `{"generator", "min_longest", "min_entries", "timeout"}` or `{"none": reason}`."""
    where = "ui_fixture"
    if isinstance(raw, str):
        m = _NONE_FIXTURE.match(raw)
        if m is None or not reasoned(m.group("reason")):
            if not re.match(r"^\s*none\b", raw, re.IGNORECASE):
                raise ConfigError(f'{where} as a string must be "none — <reason>"')
            raise ConfigError(f'{where}: "none" needs a reason ("none — <why this UI needs no stress data>")')
        return {"none": m.group("reason").strip()}
    if not isinstance(raw, dict):
        raise ConfigError(f'{where} must be an object (generator, min_longest, …) or "none — <reason>"')
    unknown = sorted(set(raw) - set(UI_FIXTURE_KEYS))
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(unknown)} (known: {', '.join(UI_FIXTURE_KEYS)})")
    generator = _argv(raw.get("generator"), f"{where}.generator")
    out: dict = {"generator": generator}
    if "min_longest" not in raw:
        raise ConfigError(f"{where}.min_longest is required: the longest realistic name, in characters")
    for key, default in (("min_longest", None), ("min_entries", DEFAULT_FIXTURE_ENTRIES)):
        val = raw.get(key, default)
        if type(val) is not int or val < 1:
            raise ConfigError(f"{where}.{key} must be an integer ≥ 1")
        out[key] = val
    timeout = raw.get("timeout", DEFAULT_FIXTURE_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not _finite(timeout) or timeout <= 0:
        raise ConfigError(f"{where}.timeout must be finite seconds > 0")
    out["timeout"] = float(timeout)
    return out


SELECT_SHADOW_KEYS = ("select_stacks", "full_paths", "config_files")


SELECTION_KEYS = ("train_select",)
DEFAULT_MAX_AGE_HOURS = 26.0
STAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def _selection_settings(raw: dict, cfg: dict, where: str) -> dict:
    names = {stack["name"] for stack in cfg["stacks"]}
    selected = _strings(raw.get("select_stacks"), f"{where}.select_stacks")
    if not selected or len(set(selected)) != len(selected) or set(selected) - names:
        raise ConfigError(f"{where}.select_stacks must name distinct configured stacks")
    full_paths = _strings(raw.get("full_paths"), f"{where}.full_paths")
    files = raw.get("config_files", {})
    if not isinstance(files, dict) or files.keys() - names:
        raise ConfigError(f"{where}.config_files must map configured stacks to basenames")
    config_files = {}
    special = "/\\*?[]\0" + ("{}" if where == "train_select" else "")
    for name, value in files.items():
        field = f"{where}.config_files.{name}"
        basenames = _strings(value, field)
        if any(s in (".", "..") or any(c in s for c in special) for s in basenames):
            raise ConfigError(f"{field} needs literal basenames")
        config_files[name] = basenames
    return {"select_stacks": selected, "full_paths": full_paths, "config_files": config_files}


def _train_select(raw, cfg: dict) -> dict:
    where = "train_select"
    known = {*SELECT_SHADOW_KEYS, "full_stages", "max_age_hours"}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be an object")
    if unknown := raw.keys() - known:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    for key in ("merge_suite", "merge_scope"):
        if not cfg.get(key):
            raise ConfigError(f"{where} needs {key}")
    settings = _selection_settings(raw, cfg, where)
    for glob in settings["full_paths"]:
        parts = glob.removesuffix("/").split("/")
        # Keep this stdlib-only; tests lock the root to check_review.BOOKKEEPING.
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[0]) or parts[0] == ".process-work"
                or any(p in ("", ".", "..") for p in parts) or any(c in glob for c in "\\\0")):
            raise ConfigError(f"{where}.full_paths: {glob!r} needs a literal, non-bookkeeping root")
    stage_field = f"{where}.full_stages"
    stages = _strings(raw.get("full_stages"), stage_field)
    if not stages or len(stages) != len(set(stages)) or any(not STAGE_NAME.fullmatch(s) for s in stages):
        raise ConfigError(f"{stage_field} must list distinct stage names")
    age = raw.get("max_age_hours", DEFAULT_MAX_AGE_HOURS)
    if isinstance(age, bool) or not isinstance(age, (int, float)) or not _finite(age) or not 1 <= age <= 168:
        raise ConfigError(f"{where}.max_age_hours must be finite hours, 1 to 168")
    return {**settings, "full_stages": sorted(stages), "max_age_hours": float(age)}


def train_select_settings(cfg: dict) -> dict:
    return {key: cfg["train_select"][key] for key in SELECT_SHADOW_KEYS}


def _selection_words(words: list[str] | None, cwd: str) -> set[str]:
    return {posixpath.normpath(posixpath.join(cwd, word)) for word in words or ()
            if word and not word.startswith(("-", "/"))}


def selection_inputs(cfg: dict) -> tuple[frozenset[str], tuple[str, ...]]:
    """Literal command words and full-run globs shared by quiet and selection."""
    if "train_select" not in cfg:
        return frozenset(), ()
    globs = tuple(cfg["train_select"]["full_paths"])
    try:
        lexer = shlex.shlex(cfg.get("merge_suite") or "", posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        suite = list(lexer)
    except ValueError:
        # Without a known shell command, a selection input cannot be ruled out.
        return frozenset(), ("**",)
    words = _selection_words(suite, ".") | _selection_words(cfg.get("merge_scope"), ".")
    for stack in cfg["stacks"]:
        words |= _selection_words(stack["select"], ".")
        words |= _selection_words(stack["runner"], stack["cwd"])
    return frozenset(words), globs


def shadow_settings(data) -> dict | None:
    """Validate the observation policy separately from the gate configuration."""
    try:
        if not isinstance(data, dict) or "select_shadow" not in data:
            return None
        raw = data["select_shadow"]
        if not isinstance(raw, dict) or raw.keys() - set(SELECT_SHADOW_KEYS):
            raise ConfigError("select_shadow must be an object with only known keys")
        cfg = parse(data)
        if not cfg["merge_suite"] or not cfg["stacks"]:
            raise ConfigError("select_shadow needs a merge suite and at least one stack")
        return _selection_settings(raw, cfg, "select_shadow")
    except Exception as exc:
        return {"error": str(exc)}


def shadow_settings_at(root: Path, ref: str | None) -> dict | None:
    """Read policy from a commit or from the local configuration file."""
    import subprocess  # noqa: PLC0415

    try:
        if ref is None:
            try:
                content = (root / CONFIG).read_bytes()
            except FileNotFoundError:
                return None
        else:
            if not isinstance(ref, str) or not ref or ref.startswith("-"):
                return {"error": f"invalid ref {ref!r}"}

            from process_git import git_environment  # noqa: PLC0415

            def git(*args):
                return subprocess.run(["git", *args], cwd=root, env=git_environment(),
                                      capture_output=True, timeout=10)
            result = git("show", f"{ref}:{CONFIG}")
            if result.returncode:
                tree = git("ls-tree", "-z", ref, "--", CONFIG)
                if tree.returncode == 0 and not tree.stdout:
                    return None
                return {"error": f"cannot read {CONFIG} at {ref}"}
            content = result.stdout
        return shadow_settings(json.loads(content))
    except Exception as exc:
        return {"error": str(exc)}
