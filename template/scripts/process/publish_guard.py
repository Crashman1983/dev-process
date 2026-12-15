"""publish_guard — refuse-only checks around the dispatcher's publication push: the
attested review handoff (`_dispatch_codex._finish`, `dispatch.py handoff`).

- `revoked(root, rec, oid)`: has a stop or an owner veto revoked the session's right to
  publish `oid`? Local reads only — every network read happens before it. The callers run
  the final check and the action it authorizes (spawning the push, appending the success
  row) under the session's review slot lock, which `stop` holds while it removes the record.
- `remote_read` / `remote_tip`: origin's exact `refs/heads/<branch>`.
- `push_environment` and `spawn_push`: a normal, non-force push of one commit through the
  project's hooks, with no inherited gate skip (`docs/process/tower.md`, "Codex workers").

Not claimed: a push in flight cannot be recalled, the owner's veto writer takes no lock,
and a hook that is not installed does not run — the same as a manual push.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_git import git_environment  # noqa: E402

# the template's gate hooks (`.pre-commit-config.yaml`): an inherited SKIP never skips them here
GATE_HOOK_IDS = ("merge-route", "process-gates")
PUSH_TIMEOUT_S = 600


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="surrogateescape", timeout=120, env=git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def remote_read(root: Path, branch: str) -> tuple[str, str | None]:
    """("ref", oid) | ("absent", None) | ("unreadable", None) from one exact
    `git ls-remote origin refs/heads/<branch>` — never `feat/<branch>`."""
    ref = f"refs/heads/{branch}"
    r = _git(root, "ls-remote", "origin", ref)
    if r.returncode != 0:
        return "unreadable", None
    for line in r.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name.strip() == ref:
            return "ref", sha.strip()
    return "absent", None


def remote_tip(root: Path, branch: str) -> str | None:
    """origin's commit of exactly this branch; None when absent or unreadable."""
    return remote_read(root, branch)[1]


def push_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """The push's environment: no `PROCESS_SKIP*`, and the gate hooks out of `SKIP`."""
    env = {k: v for k, v in (os.environ if base is None else base).items() if not k.startswith("PROCESS_SKIP")}
    if "SKIP" in env:
        kept = [p.strip() for p in env["SKIP"].split(",") if p.strip() and p.strip() not in GATE_HOOK_IDS]
        if kept:
            env["SKIP"] = ",".join(kept)
        else:
            del env["SKIP"]
    return git_environment(env)


def push_argv(worktree: Path, oid: str, branch: str) -> list[str]:
    """Exactly `oid` to exactly the branch: no tags, no submodules, no force."""
    return ["git", "-C", str(worktree), "push", "--no-follow-tags", "--recurse-submodules=no", "origin",
            f"{oid}:refs/heads/{branch}"]


def spawn_push(worktree: Path, oid: str, branch: str, *, interactive: bool = False) -> subprocess.Popen:
    """Start the review push (the caller holds the slot lock only for the start). A foreground
    (`interactive`) handoff keeps the caller's stdin and process session, as a manual push
    does — a credential prompt still reaches the terminal; the autopilot's push gets no stdin
    and its own process group."""
    extra = {} if interactive else {"stdin": subprocess.DEVNULL, "start_new_session": os.name == "posix"}
    return subprocess.Popen(push_argv(worktree, oid, branch), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=push_environment(), **extra)


def _kill(proc: subprocess.Popen) -> None:
    """The process group when the push leads its own (hook children too), else git alone."""
    try:
        if os.name == "posix" and os.getpgid(proc.pid) == proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
            return
    except OSError:
        pass
    proc.kill()


def wait_push(proc: subprocess.Popen) -> tuple[int, str]:
    """(exit code, its output) — a push past the timeout is killed and failed; the output
    drain after the kill is bounded."""
    try:
        out, err = proc.communicate(timeout=PUSH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _kill(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            for pipe in (proc.stdout, proc.stderr):
                if pipe:
                    pipe.close()
            out = err = ""
        return 124, f"push timed out after {PUSH_TIMEOUT_S} s\n{out or ''}{err or ''}"
    return proc.returncode, f"{out or ''}{err or ''}"


SESSION_GONE = ("the session was stopped", "the session record names another run")


def session_gone(reason: str | None) -> bool:
    """A stop or a replacement: the diagnostic belongs to that run's receipt, never to the
    branch's report stream (where the replacing session would read it as its own)."""
    return bool(reason) and str(reason).removeprefix("revoked: ").startswith(SESSION_GONE)


def unclean(worktree: Path) -> list[str] | None:
    """Every path the worktree differs in — tracked changes, untracked files one by one and
    submodules, whatever `status.showUntrackedFiles` or `diff.ignoreSubmodules` say — plus each
    path an assume-unchanged or skip-worktree flag could hide an edit behind (`tidy`'s rule).
    None when git cannot tell."""
    st = _git(worktree, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=none")
    lv = _git(worktree, "ls-files", "-v", "-z")
    if st.returncode or lv.returncode:
        return None
    changed = [e[3:] or e for e in st.stdout.split("\0") if e]  # a rename's source entry counts too
    hidden = [e[2:] for e in lv.stdout.split("\0") if e[:1].islower() or e[:1] == "S"]
    return changed + hidden


def revoked(root: Path, rec: dict, oid: str | None, d=None) -> str | None:
    """None when no revocation is seen, else the reason: the session record is gone or names
    another run (a stop), the worktree is not on the branch at `oid` and clean, or an owner
    veto is open — an unreadable veto state counts as one."""
    if d is None:
        import dispatch as d  # noqa: PLC0415  (the controller's records and Q's helpers)
    branch = rec.get("branch")
    try:
        found = d._load_record(root, branch)
    except (OSError, ValueError) as exc:
        return f"the session record cannot be read ({exc})"
    if found is None:
        return "the session was stopped (no record)"
    if not rec.get("invocation") or found[1].get("invocation") != rec.get("invocation"):
        return "the session record names another run"
    wt = rec.get("worktree")
    if not isinstance(wt, str) or not wt or not Path(wt).is_dir():
        return "the session's worktree is gone"
    wt = Path(wt)
    if not isinstance(oid, str) or not oid:
        return "no commit to publish"
    sym = _git(wt, "symbolic-ref", "-q", "HEAD")
    if sym.returncode != 0 or sym.stdout.strip() != f"refs/heads/{branch}":
        return f"the worktree is not on {branch} (detached or switched)"
    head = _git(wt, "rev-parse", "--verify", "-q", "HEAD")
    tip = _git(wt, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")
    if head.returncode or tip.returncode or head.stdout.strip() != oid or tip.stdout.strip() != oid:
        return f"the worktree or the branch moved off {oid[:12]}"
    status = unclean(wt)
    if status is None:
        return "the worktree's status cannot be read"
    if status:
        return f"the worktree has uncommitted changes or hidden edits ({status[0]})"
    import owner_questions as oq  # noqa: PLC0415
    try:
        veto = oq.veto_state(root, rec, None, d._this() if hasattr(d, "_this") else d)
    except Exception as exc:  # noqa: BLE001  (unreadable is a veto)
        return f"the owner veto state cannot be read ({type(exc).__name__}: {exc})"
    if veto is False:
        return None
    if isinstance(veto, str):
        return f"the owner veto state cannot be read ({veto})"
    return "an owner veto is open"


