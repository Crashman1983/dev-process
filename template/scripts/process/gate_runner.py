#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6,<7"]
# ///
"""Manifest-aware gate runner. Reads .copier-answers.yml and runs only the
gates whose module is active. Language-agnostic; each gate is a subprocess.

The manifest is load-bearing: a missing or malformed .copier-answers.yml is a
hard failure, never an empty gate list — otherwise enforcement can disappear
silently while reporting green."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GATE_TIMEOUT_S = 600  # a wedged gate (e.g. pathological regex) must fail, not hang CI
GATE_DEADLINE_RESERVE_S = 5.0  # time for a lane to write its marker and the wrapper to exit
STAMP_STORE = "process-gates-ok"
STAMP_TTL_S = 1800
STAMP_MAX = 64

try:
    import yaml
except ImportError:
    print("gate-runner: PyYAML is required — pip install 'PyYAML>=6'", file=sys.stderr)
    raise SystemExit(1)

# gate_invoke owns "how is a declaring script launched" and "can the
# registered hooks run at all" — one owner instead of a copy per caller.
# The sibling import must not drop a __pycache__ into the tree it judges.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
try:  # the one owner of a gate's mode (block, shadow, sampled, off); without it every gate blocks
    import gate_modes  # noqa: E402
except Exception as _exc:  # noqa: BLE001
    gate_modes = None
    _GATE_MODES_ERROR = f"gate_modes unavailable ({_exc}) — every gate blocks"
try:  # the event log's one writer; without it nothing is recorded, every verdict stands
    import gate_events  # noqa: E402
except Exception:  # noqa: BLE001
    gate_events = None
import flakes  # noqa: E402
from gate_invoke import (  # noqa: E402
    DISPATCH_ABORT, DISPATCH_GIT_RED, DISPATCH_RED, child_argv, hook_wiring_findings, uv_launch_failure,
)
from process_git import (  # noqa: E402
    SUITE_ABORT_ENV,
    GitUnavailable,
    git_environment,
    path_matches,
    pushed_commit_problem,
    repo_probe,
)
from testing_config import export_suite_deadline  # noqa: E402
from gate_modes_core import FORM_GATE, form_label  # noqa: E402

# gate-name -> (module answer key, command relative to repo root).
# A module key of None marks a *core* gate: it ships in core and always runs,
# regardless of the manifest. Core gates guard artifacts that are themselves
# core (e.g. docs/process/adr/), so their enforcement must not hinge on an
# optional module being enabled.
# ALWAYS marks a template gate that runs in every project but is no core gate:
# it decides by content (silent without it), and a record may weaken it.
ALWAYS = "always"
# template gates that start as `shadow --observe` (gate_modes.observe_defaults):
# a new gate earns blocking — `gate_modes.py restore NAME` arms it
OBSERVE_FIRST = ("ui-check", FORM_GATE)
GATES = {
    "kernel": (None, [sys.executable, "scripts/process/check_kernel.py", "."]),
    "decision-records": (None, [sys.executable, "scripts/process/check_decisions.py", "."]),
    "review": (None, [sys.executable, "scripts/process/check_review.py", "."]),
    "clarification": (None, [sys.executable, "scripts/process/check_clarification.py", "."]),
    "plan-structure": (None, [sys.executable, "scripts/process/check_plan_structure.py", "."]),
    "product-frame": (None, [sys.executable, "scripts/process/check_product_frame.py", "."]),
    "overlays": (None, [sys.executable, "scripts/process/check_overlays.py", "."]),
    "speckit": ("speckit", [sys.executable, "scripts/process/check_speckit.py", "."]),
    "doc-drift-gate": ("doc_drift_gate", [sys.executable, "scripts/process/check_doc_drift.py", "."]),
    "arch-onboarding": ("arch_onboarding", [sys.executable, "scripts/process/check_architecture.py", "."]),
    "feature-registry": ("feature_registry", [sys.executable, "scripts/process/check_feature_registry.py", "."]),
    "github-issues": ("github_issues", [sys.executable, "scripts/process/check_issues.py", "."]),
    "sbom": ("sbom", [sys.executable, "scripts/process/check_sbom.py", "."]),
    "design-contracts": ("design_contracts", [sys.executable, "scripts/process/check_design_contracts.py", "."]),
    "ui-check": (ALWAYS, [sys.executable, "scripts/process/check_ui.py", "."]),
    FORM_GATE: (ALWAYS, [sys.executable, "scripts/process/form_strict.py"]),
}
# modules without a gate of their own: git_hooks installs hooks, telemetry
# ships the read-only KPI cockpit (its GRADE gate is retired)
KNOWN_MODULES = ({key for key, _command in GATES.values() if key not in (None, ALWAYS)}
                 | {"git_hooks", "telemetry", "sim_pool", "tower_ui", "optimization", "inventories",
                    "live_preview"})
# modules the template no longer ships (v2.27.0 KISS pass): an older manifest
# may still name them — accepted, never run
RETIRED_MODULES = {"contracts", "security_floor", "arch_docs", "github_master"}
KNOWN_HARNESSES = {"claude", "antigravity", "copilot", "agents_md"}
# a project's own gates, without owning this runner: {name: {"module": key or null,
# "command": ["path/in/repo.py", args...]} or "exec": [argv as given, e.g. "make",
# "lint"], optional "paths": [globs], optional "areas": [names]}} — added to GATES,
# or replacing one by name. With `paths` or `areas` the gate runs only when a path
# in flight matches (`process_git`'s glob); when git cannot tell which paths are
# in flight, it runs. `areas` name the project's areas in testing.local.json
# (`testing.md`, "Areas").
LOCAL_GATES = "docs/process/gates.local.json"


def _local_refused(why: str) -> SystemExit:
    print(f"gate-runner: {LOCAL_GATES}: {why} — fix the file; a broken list must not "
          f"read as 'no local gates'", file=sys.stderr)
    return SystemExit(1)


def with_local_gates(root: Path) -> tuple[dict, dict]:
    """(GATES with the project's gates merged in, the local entries as
    {name: {"exec": bool, "paths": [globs] or None, "areas": [names] or None}}).
    Load-bearing like the manifest: anything malformed is a hard failure."""
    import json

    f = root / LOCAL_GATES
    if not f.is_file():
        return dict(GATES), {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise _local_refused(f"unparseable ({exc})")
    if not isinstance(data, dict):
        raise _local_refused("must be a mapping {name: {module, command or exec}}")
    gates, local = {}, {}
    for name, entry in data.items():
        if name == FORM_GATE:
            raise _local_refused("form-strict is reserved for the template's form gate — "
                                 "rename the project's gate")
        if name == "feature-registry":
            raise _local_refused("feature-registry is reserved for the template — add the project's "
                                 "check under its own name and configure template rules in "
                                 "feature-registry.local.json")
        if (not isinstance(entry, dict) or "module" not in entry
                or ("command" in entry) == ("exec" in entry)):
            raise _local_refused(f"{name}: needs 'module' (a module key or null) and one of "
                                 f"'command' or 'exec'")
        unknown = sorted(set(entry) - {"module", "command", "exec", "paths", "areas"})
        if unknown:
            raise _local_refused(f"{name}: unknown key(s) {', '.join(unknown)}")
        key, field = entry["module"], "exec" if "exec" in entry else "command"
        cmd = entry[field]
        if key is not None and key not in KNOWN_MODULES:
            raise _local_refused(f"{name}: unknown module {key!r}")
        if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) and a for a in cmd):
            raise _local_refused(f"{name}: '{field}' must be a non-empty list of strings")
        if field == "command":
            script = Path(cmd[0])
            if script.is_absolute() or ".." in script.parts:
                raise _local_refused(f"{name}: {cmd[0]} must be a path inside the repository")
        paths = entry.get("paths")
        if paths is not None and not (isinstance(paths, list) and paths
                                      and all(isinstance(g, str) and g for g in paths)):
            raise _local_refused(f"{name}: 'paths' must be a non-empty list of globs")
        areas = entry.get("areas")
        if areas is not None and not (isinstance(areas, list) and areas
                                      and all(isinstance(a, str) and a for a in areas)):
            raise _local_refused(f"{name}: 'areas' must be a non-empty list of area names")
        if name in GATES and GATES[name][0] is None:
            # a core gate guards what every project has (the review record, the
            # kernel); a branch's own file replaced `review` with a script that
            # exits 0 and pushed past a standing block (refutation)
            raise _local_refused(f"{name} is a core gate — it cannot be replaced or moved "
                                 f"into a module; add the project's check under its own name")
        gates[name] = (key, list(cmd) if field == "exec" else [sys.executable, *cmd])
        local[name] = {"exec": field == "exec", "paths": paths, "areas": areas}
    return {**GATES, **gates}, local


def _area_globs(root: Path, areas: list[str], memo: dict) -> tuple[list[str] | None, str | None]:
    """(the globs a local gate's areas stand for, a problem). The union of the areas
    at the integration ref and in the working tree, so a branch can widen an area but
    never narrow it to skip its own gate — and can introduce an area and the gate
    that names it in one change. Globs None means "run the gate": an area named only
    in the working tree (a note says so). A problem — an area named nowhere, or a
    testing.local.json this checkout cannot read — fails the gate with its cause."""
    import testing_config  # noqa: PLC0415

    if "areas" not in memo:
        try:
            from check_review import integration_ref  # noqa: PLC0415

            ref = integration_ref(root)
        except GitUnavailable:
            raise  # git that cannot run is no "no base" (#430): `main` probed it already
        except Exception:  # noqa: BLE001 — no readable base: the working tree alone
            ref = None
        try:
            cfg = testing_config.load(root)
            tree, broken = (cfg["areas"] if cfg else {}), None
        except testing_config.ConfigError as exc:
            tree, broken = {}, str(exc)
        memo["areas"] = (tree, broken, (testing_config.areas_at(root, ref) if ref else None) or {})
    tree, broken, base = memo["areas"]
    if broken and all(a in base for a in areas):
        # the branch's own areas cannot be read, so a widening it made is unknown:
        # run the gate rather than trust the integration branch's narrower globs
        memo.setdefault("fresh", {})[tuple(areas)] = [f"(this checkout's {testing_config.CONFIG} "
                                                      f"cannot be read: {broken})"]
        return None, None
    globs: list[str] = []
    fresh: list[str] = []
    for area in areas:
        if area not in tree and area not in base:
            why = (f"{testing_config.CONFIG} cannot be read here ({broken})" if broken else
                   f"area {area!r} is in no {testing_config.CONFIG} `areas` (neither here "
                   f"nor on the integration branch)")
            return None, why
        if area not in base:
            fresh.append(area)
        globs += base.get(area, []) + tree.get(area, [])
    if fresh:
        memo.setdefault("fresh", {})[tuple(areas)] = fresh
        return None, None
    return globs, None


def _untouched(root: Path, globs: list[str], memo: dict) -> bool:
    """True when git names the paths in flight and none matches `globs`; a
    path set git cannot tell runs the gate (fail closed)."""
    if "paths" not in memo:
        from check_review import paths_in_flight  # noqa: PLC0415

        try:
            # both sides of a rename: a file moved out of `backend/` changed `backend/`
            memo["paths"] = paths_in_flight(root, no_renames=True)
        except Exception:  # noqa: BLE001 — an unreadable diff runs the gate
            memo["paths"] = None
    changed = memo["paths"]
    return changed is not None and not any(path_matches(g, p) for g in globs for p in changed)


def _validate_boolean_mapping(
    answers: dict, field: str, known_keys: set[str], label: str, *, required: bool = False
) -> dict:
    if required and field not in answers:
        print(f"gate-runner: manifest has no '{field}' mapping", file=sys.stderr)
        raise SystemExit(1)
    values = answers.get(field, {})
    if not isinstance(values, dict):
        print(f"gate-runner: '{field}' must be a mapping", file=sys.stderr)
        raise SystemExit(1)
    unknown = sorted(set(values) - known_keys)
    if unknown:
        print(f"gate-runner: unknown {label} key(s): {', '.join(unknown)}", file=sys.stderr)
        raise SystemExit(1)
    invalid = sorted(key for key, value in values.items() if not isinstance(value, bool))
    if invalid:
        print(
            f"gate-runner: {label} values must be booleans: {', '.join(invalid)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return values


def load_modules(root: Path) -> dict:
    """The manifest's modules mapping; raises SystemExit with a diagnostic
    on anything that would otherwise silently disable enforcement."""
    f = root / ".copier-answers.yml"
    try:
        answers = yaml.safe_load(f.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        print(f"gate-runner: unparseable {f}: {exc}", file=sys.stderr)
        raise SystemExit(1)
    if not isinstance(answers, dict):
        print(
            f"gate-runner: {f} must contain a top-level mapping — manifest corrupt",
            file=sys.stderr,
        )
        raise SystemExit(1)
    mods = _validate_boolean_mapping(
        answers, "modules", KNOWN_MODULES | RETIRED_MODULES, "module", required=True
    )
    mods = {k: v for k, v in mods.items() if k not in RETIRED_MODULES}
    _validate_boolean_mapping(answers, "harnesses", KNOWN_HARNESSES, "harness")
    return mods


# --- note ledger: a note is printed when it is NEW, not on every run -------
# Every gate run's stdout lands in an agent's context. The notes are stable
# across runs by design (pre-adoption states, placeholder sections, known
# freshness caveats), so re-printing them costs tokens on every push and
# buries the one note that changed. The ledger remembers the notes of the
# last run in .git/ (never in the tree) and prints only what is new; the
# count of suppressed known notes is always shown, `--all-notes` shows them.
# A fresh checkout (CI) has no ledger and prints everything — CI is the
# authority and must not inherit a local silence.
_NOTE_LINE = re.compile(r"^\S+: note: ")
LEDGER_NAME = "process-notes-ledger"
# A gate that stays red becomes wallpaper: observed downstream, a hard
# integrity failure was reported on every run for months and nobody read it
# any more — the evidence behind it turned out fabricated. The runner remembers
# the first day each gate went red (in .git/, never the tree) and prints the
# age with every failure; the owner digest shows the same numbers.
RED_LEDGER_NAME = "process-red-ledger"


def _red_ledger_path(root: Path) -> Path | None:
    p = _ledger_path(root)
    return p.with_name(RED_LEDGER_NAME) if p else None


def _read_red_entries(path: Path | None) -> dict[str, tuple[str, str]]:
    """gate -> (first red day, reason). A line is `<gate> <day>` or
    `<gate> <day> <reason>`; the older form reads with an empty reason."""
    if path is None or not path.is_file():
        return {}
    out: dict[str, tuple[str, str]] = {}
    try:
        for ln in path.read_text(encoding="utf-8").splitlines():
            if " " in ln:
                gate, rest = ln.split(" ", 1)
                day, _sep, reason = rest.strip().partition(" ")
                out[gate] = (day, reason.strip())
    except OSError:
        pass
    return out


def _read_red(path: Path | None) -> dict[str, str]:
    return {gate: day for gate, (day, _reason) in _read_red_entries(path).items()}


def _write_red(path: Path | None, red: dict[str, str],
               reasons: dict[str, str] | None = None) -> None:
    if path is None:
        return
    reasons = reasons or {}

    def line(gate: str, day: str) -> str:
        reason = " ".join(reasons.get(gate, "").split())  # one line, single spaces
        return f"{gate} {day}{' ' + reason if reason else ''}\n"

    try:
        path.write_text("".join(line(g, d) for g, d in sorted(red.items())),
                        encoding="utf-8")
    except OSError:
        pass


def _red_age(red: dict[str, str], gate: str, today: str) -> str:
    since = red.get(gate)
    if not since or since == today:
        return ""
    try:
        import datetime as _dt
        days = (_dt.date.fromisoformat(today) - _dt.date.fromisoformat(since)).days
    except ValueError:
        return ""
    return f" (red since {since}, {days} day(s))"


PHASE_MARK = "gate-phase:"  # `<name> start|done <monotonic seconds>` on a gate's stderr


def _phase_marks(stderr: str | bytes | None) -> list[tuple[str, str, float]]:
    """The phase lines a gate wrote. `TimeoutExpired.stderr` is bytes even
    when the run was in text mode, so both are read."""
    if stderr is None:
        return []
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr
    marks: list[tuple[str, str, float]] = []
    for ln in text.splitlines():
        fields = ln.split()
        if len(fields) == 4 and fields[0] == PHASE_MARK and fields[2] in ("start", "done"):
            try:
                marks.append((fields[1], fields[2], float(fields[3])))
            except ValueError:
                continue
    return marks


def timeout_reason(stderr: str | bytes | None, now: float) -> str:
    """Why a killed gate was slow: the phase running at the kill and the
    longest one that finished. A killed gate reached no verdict either way.
    `now` is the runner's `time.monotonic()`, the clock the child shares.
    Empty when the gate reported no phases."""
    started: dict[str, float] = {}
    finished: dict[str, float] = {}
    running: str | None = None
    for name, kind, at in _phase_marks(stderr):
        if kind == "start":
            started[name], running = at, name
        elif name in started:
            finished[name] = max(finished.get(name, 0.0), at - started[name])
            running = None if running == name else running
    if running is None and not finished:
        return ""
    parts = []
    if running is not None:
        parts.append(f"killed during phase `{running}` ({max(now - started[running], 0):.0f} s in)")
    if finished:
        slow, took = max(finished.items(), key=lambda kv: kv[1])
        parts.append(f"longest finished phase `{slow}` {took:.0f} s")
    return "; ".join(parts) + " — the gate reached no verdict"


def _ledger_path(root: Path) -> Path | None:
    try:
        proc = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    gitdir = Path(proc.stdout.strip())
    if not gitdir.is_absolute():
        gitdir = root / gitdir
    return gitdir / LEDGER_NAME


def _read_ledger(path: Path | None) -> set[str]:
    if path is None or not path.is_file():
        return set()
    try:
        return {ln for ln in path.read_text(encoding="utf-8").splitlines() if ln}
    except OSError:
        return set()


def _write_ledger(path: Path | None, notes: set[str]) -> None:
    if path is None:
        return
    try:
        path.write_text("\n".join(sorted(notes)) + ("\n" if notes else ""),
                        encoding="utf-8")
    except OSError:
        pass  # a ledger that cannot be written just means notes print again


# Every gate run leaves one line in the common git dir (shared by all
# worktrees, never the tree): what it cost and what it found. `process_kpis.py
# nodes` reads it to weigh each gate's cost against its catches
# (docs/process/optimization.md, "The process as a check graph"). An
# observation, not a duty: a log that cannot be written changes no verdict.
def _git_out(root: Path, *args: str) -> str | None:
    return gate_events.git_out(root, *args) if gate_events else None


def _events_path(root: Path) -> Path | None:
    return gate_events.events_path(root) if gate_events else None


def _run_context(root: Path, pushed: str) -> dict:
    """What this run checked: the commit, whether the tree held more than it
    (the gates read the working tree), the branch, and where it ran."""
    head = _git_out(root, "rev-parse", "HEAD")
    # untracked files count: a gate scans them, and no commit names them
    status = _git_out(root, "status", "--porcelain", "--untracked-files=normal") if head else None
    dirty = None if status is None else bool(status)
    branch = _git_out(root, "rev-parse", "--abbrev-ref", "HEAD")
    return {"head": head, "dirty": dirty, "pushed": pushed or None,
            "branch": None if branch in (None, "HEAD") else branch,
            "ci": bool(os.environ.get("CI"))}


def _record_event(path: Path | None, context: dict, gate: str, *, mode: str,
                  outcome: str, rc: int | None, duration_s: float,
                  reason: str | None = None) -> None:
    if gate_events is None:
        return
    gate_events.append(path, {"gate": gate, "mode": mode, "outcome": outcome, "rc": rc,
                              "duration_s": round(duration_s, 3), "reason": reason, **context})


_FORM_FINDING = re.compile(r"(?:form: )?(.+?): (form\.[a-z0-9.-]+): (\S.*)")
# plan-structure prints the shared criteria reader's legacy text. Recognize it
# here so plan-structure can keep printing the same output.
_PLAN_FORM_FINDING = re.compile(r"(.+:\d+): (form criteria\b.*)")
_GATE_FRAME = re.compile(
    r"(?:.*[ :])?FAILED:|(?:\S+: )?REFUSED(?: — [^:]+)?:|"
    r"(?:\S+: )?OK(?: \(.+\))?|(?:FAILED|ABORTED) gates: .*|"
    r"[-=]{2,}.*[-=]{2,}|_{3,}.*_{3,}|[-=_]{3,}")
_PYTEST_FRAME = ("platform ", "rootdir:", "configfile:", "plugins:", "collected ", "cachedir:")
_FAILURE_LINE = re.compile(
    r"^(?:(?:FAILED|ERROR)\s+|E {3,})\S|\b(?:error:|Error\b|\w+Error:|refused\b)")


def _diagnostic_lines(output: str):
    traceback = False
    for raw in output.splitlines():
        line = raw.strip()
        if (not line or line.startswith(PHASE_MARK) or line.startswith(_PYTEST_FRAME)
                or _NOTE_LINE.match(line) or _GATE_FRAME.fullmatch(line)):
            continue
        if line == "Traceback (most recent call last):" or raw.startswith('  File "'):
            traceback = True
            continue
        if traceback and raw[0].isspace():
            continue  # source excerpt and carets, before the exception itself
        traceback = False
        if finding := line.removeprefix("- ").strip():
            yield finding


def fail_reason(stdout: str, stderr: str, rc: int) -> str:
    """Keep the first actionable gate finding in a bounded event field."""
    failure = None
    fallback = None
    for output in (stdout, stderr):
        first_line = None
        for line in _diagnostic_lines(output):
            if match := _FORM_FINDING.fullmatch(line):
                rel, rule, message = match.groups()
                return f"{rule} {rel}: {message}"[:240]
            if match := _PLAN_FORM_FINDING.fullmatch(line):
                rel, message = match.groups()
                return f"form.plan.criteria {rel}: {message}"[:240]
            if failure is None and _FAILURE_LINE.search(line):
                failure = line
            first_line = first_line or line
        fallback = first_line or fallback  # stderr takes precedence for unclassified lines
    return (failure or fallback or f"exit {rc}")[:240]


def _emit(output: str, known: set[str], seen: set[str], show_all: bool) -> int:
    """Print a gate's output, holding back notes already in the ledger.
    Returns the number of suppressed notes."""
    suppressed = 0
    for line in output.splitlines():
        if _NOTE_LINE.match(line):
            seen.add(line)
            if line in known and not show_all:
                suppressed += 1
                continue
        print(line)
    return suppressed


def _git_run(root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, timeout=30,
                              env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _git_dir(root: Path) -> Path | None:
    raw = _git_run(root, "rev-parse", "--git-dir")
    if not raw:
        return None
    gitdir = Path(raw)
    return gitdir if gitdir.is_absolute() else root / gitdir


def _git_common_dir(root: Path) -> Path | None:
    raw = _git_run(root, "rev-parse", "--git-common-dir")
    if not raw:
        return None
    common = Path(raw)
    return common if common.is_absolute() else root / common


def _parse_jobs(argv: list[str]) -> tuple[int, str | None]:
    default = min(4, os.cpu_count() or 2)
    i = 1
    jobs = default
    while i < len(argv):
        arg = argv[i]
        raw: str | None = None
        if arg == "--jobs":
            if i + 1 >= len(argv):
                return 0, "--jobs requires a positive integer"
            raw = argv[i + 1]
            i += 2
        elif arg.startswith("--jobs="):
            raw = arg.split("=", 1)[1]
            i += 1
        else:
            i += 1
            continue
        try:
            parsed = int(raw)
        except ValueError:
            return 0, f"--jobs={raw!r} is not a positive integer"
        if parsed < 1:
            return 0, f"--jobs={raw!r} must be >= 1"
        jobs = parsed
    return jobs, None


def _head_and_branch(root: Path) -> tuple[str, str] | None:
    head = _git_run(root, "rev-parse", "--verify", "HEAD")
    if not head:
        return None
    branch = _git_run(root, "symbolic-ref", "--short", "-q", "HEAD")
    return head, (branch if branch is not None else "<detached>")


def _local_config_hashes(root: Path) -> list[tuple[str, str]] | None:
    """Hash `.copier-answers.yml` plus every `docs/process/**/*.local.*` file
    (including gitignored/excluded local configs — v2.105 P3.2 B2)."""
    paths: list[Path] = []
    answers = root / ".copier-answers.yml"
    if answers.is_file():
        paths.append(answers)
    proc_dir = root / "docs/process"
    if proc_dir.is_dir():
        try:
            for p in proc_dir.rglob("*.local.*"):
                if p.is_file():
                    paths.append(p)
        except OSError:
            return None
    out: list[tuple[str, str]] = []
    for p in sorted(set(paths), key=lambda x: x.relative_to(root).as_posix()):
        try:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            return None
        out.append((p.relative_to(root).as_posix(), digest))
    return out


def _modes_cacheable(active: list[str], modes: dict[str, dict]) -> bool:
    """Allow caching for normal blocking gates and standard `OBSERVE_FIRST`
    (`shadow --observe`) defaults; never cache other weakened modes (v2.105 B3)."""
    for name in active:
        node = modes.get(name, {})
        mode = node.get("mode", "block")
        if mode == "block":
            continue
        if mode == "shadow" and node.get("observe"):
            continue
        return False
    return True


def _stamp_context(root: Path, active: list[str], gates: dict, local: dict,
                   modes: dict[str, dict], env: dict[str, str],
                   base_name: str | None) -> tuple[Path, str, str, str, str, dict | None] | None:
    """Compute `(store, key, head, branch, mode_label, bound)` for the clean-HEAD gate
    stamp, or None whenever the run is ineligible for caching (fail-closed).

    `bound` (v2.135 U6.2, `checks.reuse_gates`; None when off — the base): the key is
    versioned and names the route, the stamp is an affirmative receipt (`result: green`,
    its attribution) read through `receipts.reusable`; the station is provenance only."""
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        return None
    if env.get("SKIP_SBOM") == "1":
        return None
    if not _modes_cacheable(active, modes):
        return None
    import tier_floor  # noqa: PLC0415 — #275: armed with a known destination, no stamp at all
    from check_review import PUSH_REMOTE_SHAS_ENV  # noqa: PLC0415

    if tier_floor.skips_stamps(root, env.get(PUSH_REMOTE_SHAS_ENV, "")):
        return None
    try:
        import certificate  # noqa: PLC0415
        import check_review  # noqa: PLC0415
        import testing_config  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    if certificate.clean_tree_problem(root) is not None:
        return None
    try:
        cfg = testing_config.load(root)
    except Exception:  # noqa: BLE001
        return None
    cert_env = cfg.get("certificate_env", ()) if cfg else ()
    if certificate.env_problem(cert_env) is not None:
        return None
    try:
        import receipts  # noqa: PLC0415
        armed = receipts.flags(cfg)
        reuse = armed["reuse_gates"]
    except Exception:  # noqa: BLE001
        return None
    hb = _head_and_branch(root)
    if hb is None:
        return None
    head, branch = hb
    common = _git_common_dir(root)
    if common is None:
        return None
    local_hashes = _local_config_hashes(root)
    if local_hashes is None:
        return None
    # Hash active local `command` gate scripts (catches edits to gitignored local gate
    # scripts — v2.105 refute BUG 2) and fail closed on active `exec` local gates.
    local_scripts: list[tuple[str, str]] = []
    for name in active:
        meta = local.get(name)
        if not meta:
            continue
        if meta.get("exec"):
            return None
        cmd = gates[name][1]
        if len(cmd) < 2:
            return None
        try:
            digest = hashlib.sha256((root / cmd[1]).read_bytes()).hexdigest()
        except OSError:
            return None
        local_scripts.append((name, digest))
    is_integration, _ = check_review.integration_push(env, root)
    integ_set = set(check_review.integration_targets(root))
    matched_targets = sorted(t for t in check_review.push_targets(env) if t in integ_set)
    ref_names = set(check_review.integration_refs(root))
    if base_name:
        ref_names.add(base_name)
    refs = {r: (_git_run(root, "rev-parse", "--verify", "--quiet", r + "^{commit}") or "")
            for r in sorted(ref_names)}
    shallow_path = common / "shallow"
    shallow = None
    if shallow_path.is_file():
        try:
            st = shallow_path.stat()
            shallow = [st.st_mtime_ns, st.st_size]
        except OSError:
            return None
    arch_bins = None
    if "arch-onboarding" in active:
        arch_bins = {b: shutil.which(b) or "" for b in ("lint-imports", "depcruise")}
    payload = {
        "v": 2,
        "head": head,
        "branch": branch,
        "integration_push": bool(is_integration),
        "push_targets": matched_targets,
        "refs": refs,
        "shallow": shallow,
        "local_configs": local_hashes,
        "local_scripts": local_scripts,
        "active": [(n, gates[n][1], local.get(n)) for n in active],
        "modes": {n: modes.get(n, {}) for n in active},
        "anchor_budget": env.get("ANCHOR_LINE_BUDGET", ""),
        "arch_bins": arch_bins,
    }
    mode_label = "merge" if is_integration else "branch"
    bound = None
    if reuse or armed["receipt_binding"]:
        # bound: the versioned, affirmative receipt. `checks.receipt_binding` governs every
        # gate stamp (no legacy stamp is read or written); `checks.reuse_gates` governs
        # only cross-station reuse: without it the station is in the key, so each station
        # reuses only its own runs
        route = {"mode": mode_label, "merge_route": env.get("PROCESS_MERGE_ROUTE", "")}
        station = env.get(receipts.STATION_ENV, "")
        # the push targets exactly as the gates receive them (review B4-r3 #2, verify): the
        # literal values, so a targetless run keys apart from an explicit same-branch push
        destinations = {name: env.get(name, "") for name in (check_review.PUSH_TARGETS_ENV,
                                                               check_review.PRE_COMMIT_TARGET_ENV)}
        # the runner's own interpreter by identity, not by its path's spelling (verify #1):
        # the real binary, the environment (`sys.prefix`) and the full version — `…/bin/python`
        # and `…/bin/python3` of one venv share a key; a venv and its base, or two venvs over
        # one binary, never do
        me = f"python:{os.path.realpath(sys.executable)}|{sys.prefix}|{sys.version}"
        active_env = [(n, [me if i == 0 and w == sys.executable else w for i, w in enumerate(cmd)], meta)
                      for n, cmd, meta in payload["active"]]
        payload = {**payload, "v": receipts.GATE_STAMP_VERSION, "route": route, "active": active_env,
                   "destinations": destinations, **({} if reuse else {"station": station})}
        bound = {"route": route, "station": station, "destinations": destinations, "head": head,
                 "branch": branch}
    key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return common / STAMP_STORE, key, head, branch, mode_label, bound




def _stamp_hit(store: Path, key: str, bound: dict | None = None) -> tuple[bool, list[str]]:
    path = store / key
    try:
        st = path.stat()
        if (time.time() - st.st_mtime) > STAMP_TTL_S:
            return False, []
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False, []
    shadow: list[str] = []
    if bound is not None:
        # U6.2: only an affirmative receipt of this version, through the one predicate
        import receipts  # noqa: PLC0415
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        # the complete bound schema, its context checked against this lookup (B4-r3 #6)
        att = data.get("attribution") if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get("v") != receipts.GATE_STAMP_VERSION \
                or data.get("result") != "green" or not isinstance(data.get("shadow_failed"), list) \
                or data.get("head") != bound["head"] or data.get("branch") != bound["branch"] \
                or data.get("route") != bound["route"] or data.get("destinations") != bound["destinations"] \
                or not isinstance(data.get("station"), str) or not isinstance(att, dict) \
                or att.get("healed") != []:
            print("gate-runner: the gate stamp is no complete green receipt of this version and "
                  "context — gates run", file=sys.stderr)
            return False, []
        ok, why = receipts.reusable(data, {})
        if not ok:
            print(f"gate-runner: gate stamp {why}", file=sys.stderr)
            return False, []
        return True, [str(x) for x in data.get("shadow_failed", []) if isinstance(x, str)]
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("shadow_failed"), list):
                shadow = [str(x) for x in data["shadow_failed"] if isinstance(x, str)]
        except ValueError:
            pass
    return True, shadow


def _stamp_write(store: Path, key: str, head: str, branch: str, mode_label: str,
                 shadow_failed: list[str] | None = None, bound: dict | None = None) -> None:
    record = {
        "head": head,
        "branch": branch,
        "mode": mode_label,
        "shadow_failed": list(shadow_failed or []),
    }
    if bound is not None:
        # U6.2: the affirmative receipt — its version, an explicit green, the route and
        # destinations it was keyed by, the station as provenance and the attribution
        # (nothing healed)
        import receipts  # noqa: PLC0415
        record.update({"v": receipts.GATE_STAMP_VERSION, "result": "green", "route": bound["route"],
                       "destinations": bound["destinations"], "station": bound["station"],
                       "attribution": receipts.attribution(None)})
    try:
        store.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".stamp-", dir=str(store))
        try:
            body = json.dumps(record) + "\n"
            os.write(fd, body.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, store / key)
        def _mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0
        entries = sorted(
            (p for p in store.iterdir() if p.is_file() and not p.name.startswith(".")),
            key=_mtime,
            reverse=True,
        )
        for old in entries[STAMP_MAX:]:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _run_gate_process(argv: list[str], root: Path,
                      env: dict[str, str]) -> tuple[str, object, float, float, str | None]:
    """Run one gate subprocess in a worker thread; reads module-global
    `GATE_TIMEOUT_S` dynamically and captures exact start/end monotonic times.
    Isolates the child in its own process group so timeouts never leave orphans
    holding stdout/stderr open."""
    import process_git  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="process-gate-") as directory:
        marker = Path(directory).resolve() / "abort"
        marker.touch()
        child = {**env, SUITE_ABORT_ENV: str(marker)}
        lanes = flakes.lane_dir(root, env)
        if env.get(flakes.LANE_DIR_ENV) and lanes is not None:
            # one absolute lane dir for the gate and this reader: a relative one resolved
            # against another cwd would drop the project's own `lane-busy` line
            child[flakes.LANE_DIR_ENV] = str(lanes)
        reserve = min(GATE_DEADLINE_RESERVE_S, GATE_TIMEOUT_S / 2)
        child = export_suite_deadline(child, GATE_TIMEOUT_S - reserve)
        started = time.monotonic()
        try:
            result = process_git.run_isolated(argv, cwd=root, env=child,
                                              timeout=GATE_TIMEOUT_S, capture_output=True,
                                              text=True, encoding="utf-8", errors="replace")
            status, payload = "ok", result
        except subprocess.TimeoutExpired as exc:
            status, payload = "timeout", exc
        finished = time.monotonic()
        lines = flakes.abort_lines(marker, lanes)
        reason = next((line for line in lines if line.startswith("lane-busy ")), None)
        return status, payload, started, finished, reason


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    if "--root" in sys.argv:
        # v2.135 U2: a controller publication's frame runs THIS runner (the controller
        # checkout's orchestration) against the candidate checkout it names
        index = sys.argv.index("--root")
        if sys.argv.count("--root") != 1 or index + 1 >= len(sys.argv):
            print("gate-runner: --root needs one checkout path", file=sys.stderr)
            return 2
        root = Path(sys.argv[index + 1]).resolve()
    dispatch_verdict = "--dispatch-verdict" in sys.argv
    lane_pins = []
    if "--frontend-lane" in sys.argv:
        index = sys.argv.index("--frontend-lane")
        lane_pins = sys.argv[index + 1:index + 3]
        if (sys.argv.count("--frontend-lane") != 1 or len(lane_pins) != 2
                or not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha) for sha in lane_pins)):
            print("gate-runner: --frontend-lane needs the pinned base and staged commit", file=sys.stderr)
            return 2
    jobs, jobs_err = _parse_jobs(sys.argv)
    if jobs_err:
        print(f"gate-runner: {jobs_err}", file=sys.stderr)
        return 2
    if not (root / ".copier-answers.yml").is_file():
        print(
            f"gate-runner: no .copier-answers.yml found at rendered repo root {root}; "
            "enforcement cannot be verified",
            file=sys.stderr,
        )
        return 1
    if "--unless-frame-ran" in sys.argv:
        # pre-commit's own pre-push entry: the frame (`pre_push.py`, reached
        # through the installed guard) already ran these gates for this ref
        import merge_route  # noqa: PLC0415

        if merge_route.frame_ran_gates(root, dict(os.environ)):
            print("gate-runner: the pre-push frame ran the gates for this push — not again",
                  file=sys.stderr)
            return 0
    mods = load_modules(root)
    gates, local = with_local_gates(root)
    # core and ALWAYS gates run in every project; module gates run when their key is on
    active = [name for name, (key, _cmd) in gates.items()
              if key is None or key == ALWAYS or mods.get(key)]
    if "--list" in sys.argv:
        for g in active:
            print(g)
        return 0
    try:
        # one probe for the run (#430): without it every gate found "no base" and passed
        # with a note; a plain tree that is no clone goes on as before
        repo_probe(root)
    except GitUnavailable as exc:
        print(f"gate-runner: {exc} — no gate can judge this checkout; fix git, then rerun",
              file=sys.stderr)
        if "--warn" in sys.argv:
            print("gate warnings (not blocking): git")
            return 0
        print("FAILED gates: git")
        return DISPATCH_GIT_RED if dispatch_verdict else 1
    warn = "--warn" in sys.argv
    show_all = "--all-notes" in sys.argv
    no_cache = "--no-cache" in sys.argv or bool(lane_pins)
    failed = []
    reasons: dict[str, str] = {}  # why a gate failed, where this run knows
    gitdir = _git_dir(root)
    ledger = gitdir / LEDGER_NAME if gitdir is not None else None
    red_path = gitdir / RED_LEDGER_NAME if gitdir is not None else None
    known = _read_ledger(ledger)
    seen: set[str] = set()
    suppressed = 0
    # a registered hook that cannot run is a missing check reported as passed
    # — the loudest thing here, before any gate result
    hook_hard, hook_soft = hook_wiring_findings(root)
    suppressed += _emit("".join(f"gate-runner: note: {n}\n" for n in hook_soft),
                        known, seen, show_all)
    if hook_hard:
        for finding in hook_hard:
            print(f"gate-runner: hook-wiring: {finding}", file=sys.stderr)
        failed.append("hook-wiring")
    # the gates check the WORKING TREE. In a pre-push run the pushed commit must
    # be that tree, or the verdict describes something nobody pushes (observed
    # downstream: a shared checkout stood on another agent's branch while main
    # was pushed, and the hook passed a tree it never saw). pre-commit names the
    # pushed commit in PRE_COMMIT_TO_REF; a manual run has no such variable.
    pushed = os.environ.get("PRE_COMMIT_TO_REF", "").strip()
    problem = pushed_commit_problem(root, pushed) if pushed else None
    if problem:
        print(f"gate-runner: {problem}", file=sys.stderr)
        failed.append("pushed-tree")
    # Child output is decoded as UTF-8 below, including on Windows. Keep
    # that protocol independent of the runner's own console encoding.
    # Don't litter the repo with __pycache__ from the gates' sibling imports.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    for name in sorted(set(local) & set(GATES)):
        # stderr: pre-commit shows a passing hook's stdout to nobody
        print(f"gate-runner: {LOCAL_GATES} replaces the template's {name} gate", file=sys.stderr)
    in_flight: dict = {}
    try:  # the log observes; nothing in it may stop a gate from running
        events = _events_path(root)
        context = _run_context(root, pushed) if events is not None else {}
    except Exception:  # noqa: BLE001
        events, context = None, {}
    # a gate's mode comes from the change record alone; core gates always block,
    # and anything unreadable leaves every gate blocking (gate_modes.py)
    gm_base: str | None = None
    gm_protected: set[str] | None = None
    try:
        if gate_modes is None:
            raise RuntimeError(_GATE_MODES_ERROR)
        gm_base = gate_modes.base_ref(root)
        gm_protected = gate_modes.protected_gates(root, gm_base)
        modes, mode_problems = gate_modes.effective(
            root, {n for n, (key, _cmd) in GATES.items() if key is None},
            base=gm_base, protected=gm_protected)
    except Exception as exc:  # noqa: BLE001
        modes, mode_problems = {}, [f"gate modes unreadable ({exc}) — every gate blocks"]
    suppressed += _emit("".join(f"gate-runner: note: {p}\n" for p in mode_problems), known, seen, show_all)
    try:  # a dropped local gate never hands its name to an observing template gate silently
        handover = (gate_modes.handover_problems(root, base=gm_base, protected=gm_protected)
                    if gate_modes is not None else [])
    except Exception as exc:  # noqa: BLE001
        handover = [f"the gate handover cannot be judged ({exc})"]
    for problem in handover:
        print(f"gate-runner: gate-handover: {problem}", file=sys.stderr)
    if handover:
        failed.append("gate-handover")

    form_base = ""
    form_missing_in_shadow = False
    if FORM_GATE in active:
        from form_strict import NO_BASE, RECEIPT_ENV, comparison_base, mode_report

        form_head = pushed or (_git_run(root, "rev-parse", "--verify", "-q", "HEAD") or "")
        form_base = comparison_base(root, form_head, gm_base)
        form_mode = form_label(modes.get(FORM_GATE, {}).get("mode", "block"))
        form_missing_in_shadow = not form_base and form_mode == "shadow"
        report = mode_report(form_mode, form_base)
        print(report, flush=True)
        receipt = env.pop(RECEIPT_ENV, None)
        if receipt:
            try:
                Path(receipt).write_text(report + "\n", encoding="utf-8")
            except OSError as exc:
                print(f"gate-runner: form-strict receipt unavailable: {exc}", file=sys.stderr)
        key, command = gates[FORM_GATE]
        gates[FORM_GATE] = (key, [*command, "--mode", form_mode,
                                 "--base", form_base or NO_BASE, "--head", form_head])

    weakened: list[str] = []
    for name in active:
        node_mode = modes.get(name, {}).get("mode", "block")
        if node_mode != "block":
            weakened.append(f"{name} {node_mode}")

    skipped: list[str] = []
    shadow_failed: list[str] = []
    not_run: list[str] = []  # off, or not sampled this commit
    aborted: list[str] = []
    blocking_abort = False

    # P3.1: perform all pre-checks and shared-state mutations (`in_flight`) on the
    # main thread in `active` order, then evaluate clean-HEAD stamp over `runnable_names`
    # (P8.3) before running eligible gate subprocesses in parallel.
    plan: list[tuple] = []
    runnable_indices: list[int] = []
    plan_problem = False
    for name in active:
        _key, cmd = gates[name]
        spec = local.get(name, {})
        node = modes.get(name, {})
        node_mode = node.get("mode", "block")
        mode = node_mode if node_mode != "block" else ("warn" if warn else "block")
        if node_mode == "off":
            plan.append(("off", name, node, mode))
            continue
        if node_mode == "sampled" and not gate_modes.sampled_in(name, context.get("head"), node["rate"]):
            plan.append(("unsampled", name, node, mode))
            continue
        if spec.get("paths") or spec.get("areas"):
            globs = list(spec.get("paths") or [])
            area_globs, area_problem = (_area_globs(root, spec["areas"], in_flight)
                                        if spec.get("areas") else ([], None))
            if area_problem:
                plan_problem = True
                plan.append(("area_problem", name, node, mode, area_problem))
                continue
            fresh = in_flight.get("fresh", {}).get(tuple(spec.get("areas") or ()))
            scope = ", ".join([*(f"areas {a}" for a in spec.get("areas") or []), *globs])
            if area_globs is not None and _untouched(root, globs + area_globs, in_flight):
                plan.append(("skipped", name, node, mode, fresh, scope))
                continue
        else:
            fresh = None
        # an `exec` argv runs as given: the project owns what it names
        script = None if spec.get("exec") else root / cmd[1]
        if script is not None and name in local and not script.is_file():
            plan_problem = True
            plan.append(("missing_local", name, node, mode, cmd[1], fresh))
            continue
        if script is not None and not script.is_file():
            plan_problem = True
            plan.append(("missing_module", name, node, mode, cmd[1], fresh))
            continue
        argv = cmd if spec.get("exec") else child_argv(root, cmd)
        if lane_pins and name == "ui-check" and name not in local and mode == "block":
            argv = [*argv, "--frontend-lane", *lane_pins]
        runnable_indices.append(len(plan))
        plan.append(("run", name, node, mode, argv, fresh))

    runnable_names = [plan[i][1] for i in runnable_indices]
    stamp_ctx = (None if (warn or show_all or no_cache or failed or plan_problem
                          or (FORM_GATE in active and not form_base and not form_missing_in_shadow))
                 else _stamp_context(root, runnable_names, gates, local, modes, env, gm_base))
    if stamp_ctx is not None:
        hit, cached_shadow = _stamp_hit(stamp_ctx[0], stamp_ctx[1], stamp_ctx[5])
        if hit:
            _store, _key, s_head, _s_branch, s_mode, _bound = stamp_ctx
            if _read_red(red_path):
                _write_red(red_path, {}, {})
            print(f"gate-runner: {s_head[:10]} passed gates on this clean tree ({s_mode}) "
                  f"— cached (--no-cache reruns)")
            if cached_shadow:
                print(f"gate-runner: shadow gate(s) failed without blocking (cached): "
                      f"{', '.join(cached_shadow)}", file=sys.stderr)
            if weakened:
                print(f"gate-runner: {len(weakened)} gate(s) not blocking by record: {', '.join(weakened)}",
                      file=sys.stderr)
            return 0

    results: dict[int, tuple[str, object, float, float, str | None]] = {}
    if jobs > 1 and len(runnable_indices) > 1:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(jobs, len(runnable_indices))
        ) as pool:
            futs = {
                idx: pool.submit(_run_gate_process, plan[idx][4], root, env)
                for idx in runnable_indices
            }
            for idx in runnable_indices:
                results[idx] = futs[idx].result()
    else:
        for idx in runnable_indices:
            results[idx] = _run_gate_process(plan[idx][4], root, env)

    for idx, entry in enumerate(plan):
        kind = entry[0]
        if kind == "off":
            _, name, node, mode = entry
            not_run.append(name)
            # stderr: pre-commit shows a passing hook's stdout to nobody
            print(f"== {name}: off ({node.get('record')}) — not run ==", file=sys.stderr)
            _record_event(events, context, name, mode=mode, outcome="off", rc=None, duration_s=0.0)
            continue
        if kind == "unsampled":
            _, name, node, mode = entry
            not_run.append(name)
            print(f"== {name}: sampled at {node['rate']:.0%} — not this commit ==", file=sys.stderr)
            _record_event(events, context, name, mode=mode, outcome="unsampled", rc=None, duration_s=0.0)
            continue
        if kind == "area_problem":
            _, name, _node, mode, area_problem = entry
            # the gate cannot be scoped: it fails with the cause, the run goes on
            print(f"gate-runner: {name}: {area_problem} — fix it; an unscopable gate "
                  f"is red, never skipped", file=sys.stderr)
            failed.append(name)
            reasons[name] = "its areas cannot be resolved"
            _record_event(events, context, name, mode=mode, outcome="missing", rc=None,
                          duration_s=0.0, reason=area_problem)
            continue
        if kind == "skipped":
            _, name, _node, mode, fresh, scope = entry
            if fresh:
                print(f"gate-runner: note: {name}: area(s) {', '.join(fresh)} not on the "
                      f"integration branch yet, or unreadable here — the gate runs")
            print(f"== {name}: no path in flight matches {scope} — not run ==")
            _record_event(events, context, name, mode=mode, outcome="skipped", rc=None,
                          duration_s=0.0, reason=f"no path in flight matches {scope}")
            skipped.append(name)
            continue
        if kind == "missing_local":
            _, name, _node, mode, rel_script, fresh = entry
            if fresh:
                print(f"gate-runner: note: {name}: area(s) {', '.join(fresh)} not on the "
                      f"integration branch yet, or unreadable here — the gate runs")
            print(f"gate-runner: {name} is named in {LOCAL_GATES} but {rel_script} is missing",
                  file=sys.stderr)
            failed.append(name)
            _record_event(events, context, name, mode=mode, outcome="missing", rc=None, duration_s=0.0)
            continue
        if kind == "missing_module":
            _, name, _node, mode, rel_script, fresh = entry
            if fresh:
                print(f"gate-runner: note: {name}: area(s) {', '.join(fresh)} not on the "
                      f"integration branch yet, or unreadable here — the gate runs")
            # a module enabled in the manifest whose gate script is missing is
            # almost always a hand-edited .copier-answers.yml (copier then never
            # renders the module) — name the cause, not just the missing file
            print(f"gate-runner: {name} is enabled in the manifest but "
                  f"{rel_script} is missing — if .copier-answers.yml was edited by "
                  f"hand, revert it and enable the module via `copier update "
                  f"--data` instead (see BOOTSTRAP 'Later')", file=sys.stderr)
            failed.append(name)
            _record_event(events, context, name, mode=mode, outcome="missing", rc=None, duration_s=0.0)
            continue

        _, name, node, mode, argv, fresh = entry
        node_mode = node.get("mode", "block")
        if fresh:
            print(f"gate-runner: note: {name}: area(s) {', '.join(fresh)} not on the "
                  f"integration branch yet, or unreadable here — the gate runs")
        print(f"== running {name} ==")
        status, payload, started, finished, abort = results[idx]
        if status == "ok":
            proc = payload
            rc = proc.returncode
            suppressed += _emit(proc.stdout, known, seen, show_all)
            # phase marks are for a timeout (`timeout_reason`), not for the reader
            err = "".join(ln for ln in proc.stderr.splitlines(keepends=True)
                          if not ln.startswith(PHASE_MARK))
            if err:
                print(err, end="" if err.endswith("\n") else "\n", file=sys.stderr)
            launch = uv_launch_failure(argv, rc, proc.stdout, proc.stderr)
            if launch:
                # in the gate's own section: the summary alone said only "FAILED"
                print(f"gate-runner: {name}: {launch}")
                reasons[name] = "likely a launch problem (see its section)"
        else:
            print(f"gate-runner: {name} exceeded {GATE_TIMEOUT_S}s and was killed", file=sys.stderr)
            rc = None
            if not abort:
                why = timeout_reason(payload.stderr, finished)
                if why:
                    print(f"gate-runner: {name}: {why}", file=sys.stderr)
                    reasons[name] = f"exceeded {GATE_TIMEOUT_S}s: {why}"
        if abort:
            aborted.append(name)
            blocking_abort |= mode == "block"
            print(f"gate-runner: {name} aborted: {abort}", file=sys.stderr)
            _record_event(events, context, name, mode=mode, outcome="aborted", rc=rc,
                          duration_s=finished - started, reason=abort)
            continue
        outcome = "timeout" if rc is None else "pass" if rc == 0 else "fail"
        event_reason = (reasons.get(name) if rc is None else
                        fail_reason(proc.stdout, proc.stderr, rc) if rc else None)
        _record_event(events, context, name, mode=mode, outcome=outcome, rc=rc,
                      duration_s=finished - started, reason=event_reason)
        if rc != 0 and node_mode in ("shadow", "sampled"):
            shadow_failed.append(name)
            arm = (f"observing a new gate — `gate_modes.py restore {name}` arms it" if node.get("observe")
                   else "`gate_modes.py sentinel` returns it to block")
            print(f"gate-runner: {name} failed in {node_mode} mode ({node.get('record')}) — recorded, "
                  f"not blocking; {arm}", file=sys.stderr)
        elif rc != 0:
            failed.append(name)
    _write_ledger(ledger, seen)
    if suppressed:
        print(f"gate-runner: {suppressed} known note(s) unchanged since the last "
              f"run — not repeated (--all-notes shows them)")
    import datetime as _dt
    today = _dt.date.today().isoformat()
    red = {}
    for name, (day, reason) in _read_red_entries(red_path).items():
        if name in failed or name in aborted:
            red[name] = day
        if name in aborted:
            reasons[name] = reason  # an abort does not clear an earlier red gate
    for name in failed:
        red.setdefault(name, today)
    _write_red(red_path, red, reasons)
    if failed:
        if warn:
            print(f"gate warnings (not blocking): {', '.join(failed)}")
            return 0
        aged = [f"{n}{_red_age(red, n, today)}{' — ' + reasons[n] if n in reasons else ''}"
                for n in failed]
        print(f"FAILED gates: {', '.join(aged)}")
        if any(_red_age(red, n, today) for n in failed):
            print("gate-runner: a gate red for days is wallpaper — nobody reads it, "
                  "and the finding behind it stops being true or false. Fix it, or "
                  "waive it with a named owner, today.")
        return DISPATCH_RED if dispatch_verdict else 1
    if blocking_abort:
        print(f"ABORTED gates: {', '.join(aborted)}")
        return DISPATCH_ABORT if dispatch_verdict else 75
    # Write clean-HEAD stamp after verifying the worktree and HEAD stayed unchanged
    # throughout the run; shadow_failed names are stored and replayed on cache hit.
    if stamp_ctx is not None and not aborted and (FORM_GATE not in shadow_failed or form_missing_in_shadow):
        try:
            import certificate  # noqa: PLC0415
            store, key, s_head, s_branch, s_mode, s_bound = stamp_ctx
            if (certificate.clean_tree_problem(root) is None
                    and _head_and_branch(root) == (s_head, s_branch)):
                _stamp_write(store, key, s_head, s_branch, s_mode, shadow_failed=shadow_failed, bound=s_bound)
        except Exception:  # noqa: BLE001
            pass
    # never claim a check that did not run, or did not pass, as passed
    if skipped or shadow_failed or not_run or aborted:
        passed = len(active) - len(skipped) - len(shadow_failed) - len(not_run) - len(aborted)
        parts = [f"{passed} passed"]
        if skipped:
            parts.append(f"{len(skipped)} skipped (not in this change: {', '.join(skipped)})")
        if not_run:
            parts.append(f"{len(not_run)} not run by mode ({', '.join(not_run)})")
        if shadow_failed:
            parts.append(f"{len(shadow_failed)} failed without blocking ({', '.join(shadow_failed)})")
        if aborted:
            parts.append(f"{len(aborted)} aborted without blocking ({', '.join(aborted)})")
        summary = f"{len(active)} active gate(s): " + ", ".join(parts)
    else:
        summary = f"all {len(active)} active gate(s) passed"
    print(summary + (f" — {len(weakened)} not blocking: {', '.join(weakened)}" if weakened else ""))
    if weakened:
        print(f"gate-runner: {len(weakened)} gate(s) not blocking by record: {', '.join(weakened)}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
