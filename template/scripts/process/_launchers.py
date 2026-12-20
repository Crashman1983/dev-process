"""Launchers: the named entry that starts one phase (#382).

Every start resolves one launcher and records its name. A launcher is a shipped entry
(`claude`, `codex`, `agy`) or a project's `command` entry from the policy's `launchers` map.
`other` is a record label (an unrecognised command word, an unsupervised `codex` word), never
an entry, and cannot be named in the policy.

Resolution order (`resolve`, the one owner):
1. an explicit `launcher` on the cell, then a command launcher on `phases.<p>`;
2. else a supervised run: `codex` for the Codex harness, `agy` for an agy review;
3. else the command word: `claude` -> `claude`, `agy` -> `agy`, anything else -> `other`.

A `command` entry runs `[<path>, <input file>]`: one JSON input file (the prompt included,
never the environment), written 0600, its path also in `PROCESS_LAUNCH_INPUT`. The file must
be a regular executable inside the main checkout and committed in its `HEAD` tree.

Stateless by design: `_dispatch_codex` is imported at call time, so a test that patches
`codex.probe` or `codex.executable` reaches the call, and nothing here imports `dispatch`.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path, PurePosixPath

BUILTINS = ("claude", "codex", "agy")
OTHER = "other"
COMMAND_KEYS = ("kind", "path", "env_keys")
INPUT_ENV = "PROCESS_LAUNCH_INPUT"
INPUT_DIR = "launchers"  # under the records folder: outside the flat `*.json` records the reader scans
INPUT_FIELDS = ("issue", "branch", "worktree", "plans", "phase", "cell", "tier", "cls", "model", "effort",
                "prompt", "started")
# a tmux window inherits its server's environment: the declared names missing from dispatch's
# own environment are unset in the window command (names only, never values)
UNSET_ENV = "PROCESS_LAUNCH_UNSET"


def codex_isolated(root: Path) -> bool:
    """K3: armed `autopilot.codex_isolation` (`dispatch.autopilot_flag`, imported at call time
    as `_dispatch_codex` imports it) — the codex entry then adds `--ignore-user-config`."""
    import dispatch  # noqa: PLC0415

    return dispatch.autopilot_flag(root, "codex_isolation")


class Launcher:
    """One registry entry. `check` verifies the strict argv shape and returns the binary,
    `probe` asks the provider before a spawn, `shape` adds the entry's own argv flags.
    `resume` is stream W's hook point: None means this entry cannot continue a session; W
    sets a callable `(record, argv) -> argv | None` for `claude` and `codex` (`_RESUME`)."""

    def __init__(self, name: str, kind: str, *, supervised: bool = False, path: str | None = None,
                 env_keys: tuple[str, ...] = ()):
        self.name, self.kind, self.supervised = name, kind, supervised
        self.path, self.env_keys = path, env_keys
        self.resume = _RESUME.get(name) if kind == "builtin" else None  # W (#558)

    # --- the builtin entries' checks: `_dispatch_codex`'s functions, unchanged -------------
    def shape(self, root: Path, argv: list[str]) -> list[str]:
        """K3: armed isolation puts `--ignore-user-config` right after `exec` — a place the
        review schema and publication rewrites (they touch the last argument) never move."""
        if self.name == "codex" and codex_isolated(root) and len(argv) > 2 and argv[1] == "exec":
            import _dispatch_codex as codex_run  # noqa: PLC0415

            return [argv[0], argv[1], codex_run.ISOLATION_FLAG, *argv[2:]]
        return argv

    def check(self, root: Path, argv: list[str], model: str, phase: str, effort: str | None,
              *, preview: bool = False) -> str:
        import _dispatch_codex as codex_run  # noqa: PLC0415

        if self.name == "codex":
            if codex_isolated(root):
                return codex_run.executable(argv, model, phase, effort, preview=preview, isolated=True)
            return codex_run.executable(argv, model, phase, effort, preview=preview)
        if self.name == "agy":
            return codex_run.agy_executable(argv, model, effort, preview=preview)
        raise ValueError(f"launcher `{self.name}` has no supervised shape")

    def probe(self, binary: str, cwd: Path, env: dict[str, str], model: str, effort: str | None):
        # `codex app-server` refuses `--ignore-user-config`: the probe never carries it (K3 narrowing)
        import _dispatch_codex as codex_run  # noqa: PLC0415

        return codex_run.probe(binary, cwd, env, model, effort)

    # --- a command entry -----------------------------------------------------------------
    def resolved(self, main: Path) -> Path:
        return Path(os.path.realpath(main / self.path))

    def admission(self, main: Path):
        """The admission callable (L's Needs (d)) of a command entry: None when the file can
        start, else why not — never asks for the displaced base command's binary."""
        def check(argv: list[str]) -> str | None:
            # exactly the file selected for spawn (`argv[0]`, resolved once) — never a second resolve
            return command_refusal(self, main, Path(argv[0]))
        return check


# --- the `resume` slot (stream W, #558, armed `autopilot.continue` only) ----------------------
# Called twice by `_start`: at the argv build with `{"capture": True, ...}` (a plan session: claude
# chooses its id, codex streams `--json` so its thread id can be read), and after L's `sync` hook
# with the admitted session (the execute resumes it). None: this argv cannot do that.

def _claude_resume(record: dict, argv: list[str]) -> list[str] | None:
    import dispatch  # noqa: PLC0415

    flag = "--session-id" if record.get("capture") else "--resume"
    return dispatch.continue_session_argv(argv, flag, record["session"])


def _codex_resume(record: dict, argv: list[str]) -> list[str] | None:
    import _dispatch_codex as codex_run  # noqa: PLC0415

    if record.get("capture"):
        return codex_run.capture_argv(argv)
    try:
        return codex_run.resume_argv(argv, session=record["session"], model=record["model"],
                                     author_model=record.get("author_model"), effort=record.get("effort"),
                                     isolated=codex_isolated(Path(record["root"])))
    except ValueError:
        return None


_RESUME = {"claude": _claude_resume, "codex": _codex_resume}


def command_refusal(entry: Launcher, main: Path, target: Path | None = None) -> str | None:
    """Why a command entry's file cannot start, None when it can; `target` is the resolved
    file a start spawns (default: resolve the entry now)."""
    where = f"launcher `{entry.name}` ({entry.path})"
    base = Path(os.path.realpath(main))
    target = entry.resolved(main) if target is None else target
    if target != base and base not in target.parents:
        return f"{where} resolves outside the main checkout"
    if not (main / entry.path).exists():
        return f"{where} is missing"
    if not target.is_file():
        return f"{where} is not a regular file"
    if not os.access(target, os.X_OK):
        return f"{where} is not executable"
    # the named path and, through a symlink, the file it resolves to: both committed in HEAD
    for rel in dict.fromkeys((PurePosixPath(*Path(entry.path).parts).as_posix(),
                              target.relative_to(base).as_posix())):
        tracked = subprocess.run(["git", "-C", str(main), "cat-file", "-t", f"HEAD:{rel}"],
                                 capture_output=True, text=True)
        if tracked.returncode != 0 or tracked.stdout.strip() != "blob":  # a tree is no committed file
            return (f"{where} is not committed in HEAD of the main checkout"
                    f"{'' if rel == entry.path else f' (its target {rel})'} — staged or untracked files do not count")
    return None


def entry(policy: dict, name: str) -> Launcher:
    """The registry entry `name`: a builtin or the policy's `launchers.<name>`."""
    if name == "codex":
        return Launcher("codex", "builtin", supervised=True)
    if name in ("claude", "agy", OTHER):
        return Launcher(name, "builtin")
    row = (policy.get("launchers") or {}).get(name)
    if not isinstance(row, dict):
        raise ValueError(f"no launcher `{name}`")
    return Launcher(name, "command", path=str(row["path"]), env_keys=tuple(row.get("env_keys") or ()))


def explicit(policy: dict, phase: str, cell) -> tuple[str | None, str]:
    """(the launcher the policy names for this cell, its source `cell`|`phase`) — (None, "")
    when neither names one. `phase` is the cell's base phase (`phases.<phase>`)."""
    if getattr(cell, "launcher", None):
        return cell.launcher, "cell"
    row = (policy.get("phases") or {}).get(phase) or {}
    if isinstance(row, dict) and row.get("launcher"):
        return str(row["launcher"]), "phase"
    return None, ""


def is_command(policy: dict, name: str | None) -> bool:
    return bool(name) and name not in (*BUILTINS, OTHER) and name in (policy.get("launchers") or {})


def resolve(policy: dict, phase: str, cell, *, harness: str | None, supervised: bool, remote: bool,
            word: str) -> tuple[str, str]:
    """(launcher name, source) for one start — `cell`/`phase` (the policy names it),
    `supervised` (the supervisor owns the run) or `word` (the command word decides).
    `harness` is the supervised run's harness (`codex`|`antigravity`), `word` the command word."""
    named, source = explicit(policy, phase, cell)
    if named and not remote and (named != "codex" or supervised):  # codex counts only when it supervises
        return named, source
    if supervised:
        return ("codex" if harness == "codex" else "agy"), "supervised"
    return (word if word in ("claude", "agy") else OTHER), "word"


def codex_warning(cell_key: str) -> str:
    """R4: the one always-on line for a `codex` command word that runs unsupervised."""
    fix = ("set `autopilot.harness_parity` to supervise it" if cell_key in ("review", "plan_review")
           else 'set "launcher": "codex" on the cell to supervise it')
    return f"WARNING: {cell_key} runs the codex command word without the supervisor — {fix}"
