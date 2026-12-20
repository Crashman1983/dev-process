#!/usr/bin/env python3
"""The pre-push frame: the one sequence every push runs (`docs/process/testing.md`,
"One test path").

    pre_push.py [remote url]          # git's pre-push hook: the ref lines on stdin

Every installed guard reaches it (`merge_route.py --stdin` hands the push
over); a project with its own hook calls it the same way
(`exec python3 scripts/process/pre_push.py "$@"`). In order:

  1. the merge guard (`merge_route.guard`): route and phase, the ref update,
     the standing block, the ledger — the whole sequence, never a part;
  2. branch updates only (`refs/heads/*` on the remote side, not a deletion):
     tags, report refs and deletions end here;
  3. each pushed commit is this checkout's HEAD (`process_git.pushed_commit_problem`);
  4. the class — `merge` when a branch update lands on an integration branch.
     A single existing integration ref with a green frontend-lane verdict on
     its advertised range runs the gates and frontend suite fresh and ends here.
     Otherwise determine the scope — `process-only` for bookkeeping and inert
     paths (`quiet.py`);
  5. the stamp: the same commit, class and scope passed before → done; the
     same evidence tree (a bookkeeping commit on a green tree) → gates only;
  6. the process gates (`gate_runner.py`, local gates with path triggers);
  7. the delta rule (a branch push only, #499): the newest stamped ancestor
     with the same `reach` (configuration, lane, code paths since the fork)
     and a quiet change since it → no tests; else the tests
     (`test_select.py run`): one lane hold, certificates honoured;
  8. a stamp, when nothing was skipped and the worktree is clean but for
     notes (prose or media under `.process-work/`, also committed during the
     run). After notes were left aside or HEAD moved, no `sha` line: the gates
     read the working tree, so only routes that run them again may reuse it.
     A `reach` line only after this push's own green selection run.

Skipping is the owner's, never an agent's: `PROCESS_SKIP=gates` is the
guard's bypass (logged, and on a push to main the standing block goes with
it, as with `SKIP=process-gates`); `PROCESS_SKIP=tests` keeps the standing
block, is logged, and is refused from a dispatched session. A skip writes no
stamp and no certificate.

Exit: 0 may push, 1 refused, 2 cannot judge (no base, a broken test
configuration, a selector that cannot answer), 75 a lane stayed busy and no
test ran — not a gate failure. Whatever the
exit, the frame stamps that it ran (pre-commit's hooks ask, `merge_route`).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import certificate  # noqa: E402
from form_strict import NO_BASE, RECEIPT_ENV, comparison_base, mode_report  # noqa: E402
from gate_modes_core import form_mode  # noqa: E402
import merge_route  # noqa: E402
import process_git  # noqa: E402
import testing_config  # noqa: E402
import umbrella  # noqa: E402
from check_review import GitReadError, PUSH_REMOTE_SHAS_ENV, PUSH_TARGETS_ENV, integration_targets  # noqa: E402

import quiet  # noqa: E402
from check_review import BOOKKEEPING, paths_in_flight  # noqa: E402
from process_git import drop_local_env, git_environment, pushed_commit_problem, repository_overrides, run_isolated  # noqa: E402,E501

STAMP = "process-push-ok"
STAMPS_KEPT = 400
STAMP_WALK = 200  # ancestors the delta rule looks back for a stamped head (#499)
FILE_MODES = frozenset({"000000", "100644", "100755"})  # gitlinks, symlinks, trees: never quiet
NOTE_STATUS = frozenset({"??", " M", "M ", "MM", "A ", " D", "D "})
GATES_TIMEOUT_S = 3600
FRONTEND_SUITE_TIMEOUT_S = 3600
SCOPED_GIT_TIMEOUT_S = 60
SCOPED_HERE = "use PROCESS_LANE_HERE=1 for the ordinary push checks here"
SCOPED_LANE_REQUIRED = f"the remote scoped stage needs the template's scripts/process/lane.py; {SCOPED_HERE}"


def _say(message: str) -> None:
    print(f"pre-push: {message}", file=sys.stderr)


def _stamp_path(root: Path) -> Path | None:
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-path", STAMP],
                       capture_output=True, text=True, env=git_environment())
    if r.returncode != 0:
        return None
    p = Path(r.stdout.strip())
    return p if p.is_absolute() else root / p


def _stamps(root: Path) -> set[str]:
    path = _stamp_path(root)
    try:
        return set(path.read_text(encoding="utf-8").splitlines()) if path else set()
    except OSError:
        return set()


def _write_stamps(root: Path, keys: list[str]) -> None:
    path = _stamp_path(root)
    if path is None:
        return
    lines = [k for k in (path.read_text(encoding="utf-8").splitlines() if path.exists() else [])
             if k not in keys] + keys
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text("\n".join(lines[-STAMPS_KEPT:]) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass  # no stamp only costs the next push its checks


def _owner_only(root: Path, env: dict[str, str], skips: set[str], targets: list[str]) -> str | None:
    """A skip is the owner's emergency exit: refused from a dispatched session
    (or one whose phase cannot be told), else logged."""
    phases, problem = merge_route.session_phases(root, env)
    if phases or problem:
        why = f"phase `{sorted(phases)[0]}`" if phases else problem
        return (f"PROCESS_SKIP={','.join(sorted(skips))} comes from a dispatched session ({why}) — "
                f"skipping checks is the owner's emergency exit, not a route for the agent")
    # the label the owner used: pre-commit's `SKIP=process-gates` is its own
    what = (f"PROCESS_SKIP={','.join(sorted(skips))}" if env.get(merge_route.PROCESS_SKIP_ENV, "").strip()
            else merge_route._skipped_gates(env) or f"PROCESS_SKIP={','.join(sorted(skips))}")
    reason = merge_route.skip_reason(env)
    if not reason:
        return merge_route.no_reason_message(what)
    merge_route.append_ledger(root, "skip", f"{what}: {reason}", targets)
    return None


def _git_out(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                       env=git_environment())
    return r.stdout.strip() if r.returncode == 0 else ""


def _changed(root: Path, updates: list) -> set[str]:
    """What the push changes since the fork from the integration branch; with
    no integration ref to fork from, since the remote's side of an update
    (R7). Unjudgeable when neither bounds it."""
    import test_select  # noqa: PLC0415

    try:
        return test_select.changed_paths(root, None)
    except test_select.NoForkPoint:
        # only without any integration ref: an ambiguous fork point stays a refusal
        for ln in updates:
            base = _git_out(root, "merge-base", "HEAD", ln.remote_sha) if ln.remote_sha.strip("0") else ""
            if base:
                return test_select.changed_paths(root, base)
        raise


def _remote_shas(root: Path, lines: list) -> dict[str, str]:
    """The destination's old SHA of every ref line to an integration branch, for the armed
    tier floor (#275), which starts its range there; nothing else reads it."""
    merge_targets = set(integration_targets(root))
    shas = [ln.remote_sha for ln in lines if ln.remote_ref in merge_targets and ln.local_sha.strip("0")]
    return {PUSH_REMOTE_SHAS_ENV: " ".join(dict.fromkeys(shas))} if shas else {}


def _floor_skips_stamps(root: Path, lines: list) -> bool:
    """The armed tier floor with a known destination SHA (#275): this push neither reads
    nor writes a stamp; False — the base — while unarmed or with no SHA known."""
    import tier_floor  # noqa: PLC0415

    return tier_floor.skips_stamps(root, _remote_shas(root, lines).get(PUSH_REMOTE_SHAS_ENV, ""))


def _gates(root: Path, env: dict[str, str], targets: list[str], *,
           lane_pins: tuple[str, str] | None = None, fresh_verdict: bool = False,
           no_cache: bool = False, home: str | None = None) -> int:
    """The process gates, launched as every other caller launches them
    (`gate_invoke`: the runner's PEP-723 dependencies resolved), told where
    the push goes — the merge-only checks are hard only on a merge push.
    `home` (v2.135 U2, a controller publication): the controller checkout's runner
    orchestrates the gates of this checkout (`--root`), without its clean-HEAD cache
    (`--no-cache`), and answers with its verdict code (0 green, red 1, abort 75, anything
    else unknown 2) — the candidate's own runner never decides."""
    from gate_invoke import DISPATCH_ABORT, DISPATCH_GIT_RED, DISPATCH_RED  # noqa: PLC0415
    from gate_invoke import gate_runner_argv, not_runnable_reason  # noqa: PLC0415
    from receipts import STATION_ENV  # noqa: PLC0415

    argv = gate_runner_argv(Path(home) if home else root)
    if argv is not None and home:
        argv = [*argv, "--root", str(root), "--no-cache", "--dispatch-verdict"]  # never a cached green
    if argv is None:
        _say(f"the process gates cannot start — {not_runnable_reason(root)}; the push is refused")
        return 1
    if lane_pins is not None:
        argv = [*argv, "--frontend-lane", *lane_pins]
    if fresh_verdict:
        # the armed push: no clean-HEAD cache, and B's runner verdict, never a lookalike text
        argv = [*argv, "--no-cache", "--dispatch-verdict"]
    elif no_cache and not home:  # a tainted head (r2 #5): the gates run, and leave no stamp
        argv = [*argv, "--no-cache"]
    told = " ".join(dict.fromkeys([*env.get(PUSH_TARGETS_ENV, "").split(), *targets]))
    try:
        r = run_isolated(argv, cwd=root, timeout=GATES_TIMEOUT_S,
                         env={**env, "PYTHONDONTWRITEBYTECODE": "1", PUSH_TARGETS_ENV: told,
                              STATION_ENV: "push"})
    except subprocess.TimeoutExpired:
        _say(f"the process gates did not finish in {GATES_TIMEOUT_S} s — refused")
        return 1
    if r.returncode != 0 and argv[:2] == ["uv", "run"]:
        # the runner streams to the terminal, so its stderr is not ours to
        # read: name the launch route, so a uv error above is not taken for a
        # finding in the branch (#365)
        _say("the gate runner was launched through `uv run` (this interpreter "
             "does not provably carry its declaration: Python >= 3.11 with "
             "PyYAML 6); if the lines above are uv's own error (`×`, `Caused "
             "by:`), uv could not provide it — a launch problem, not a gate "
             "finding (docs/process/testing.md, \"Without the package index\")")
    if home:
        return {0: 0, DISPATCH_RED: 1, DISPATCH_GIT_RED: 1, DISPATCH_ABORT: 75}.get(r.returncode, 2)
    return 0 if r.returncode == 0 else 1


def _frontend_checkout_problem(root: Path, head: str) -> str | None:
    if _git_out(root, "rev-parse", "HEAD") != head:
        return "HEAD changed or is unreadable"
    return certificate.clean_tree_problem(root)


def _run_frontend_lane(root: Path, env: dict[str, str], line: merge_route.RefLine,
                       suite: str, ran: dict) -> int:
    import flakes  # noqa: PLC0415

    pins = (line.remote_sha, line.local_sha)
    if problem := _frontend_checkout_problem(root, line.local_sha):
        _say(f"frontend lane: {problem} before the gates — refused")
        return 1
    ran["gates"] = True
    if _gates(root, {**env, "PRE_COMMIT_TO_REF": line.local_sha, **_remote_shas(root, [line])},
              [line.remote_ref], lane_pins=pins):
        return 1
    if problem := certificate.noop_problem() or _frontend_checkout_problem(root, line.local_sha):
        _say(f"frontend lane: {problem} before the suite — refused")
        return 1
    suite_env = flakes.clean_env(env)
    suite_env.pop(flakes.SUITE_ABORT_ENV, None)
    _say(f"frontend lane {line.remote_sha[:10]}..{line.local_sha[:10]}: $ {suite}")
    try:
        result = run_isolated(["sh", "-c", suite], cwd=root, env=git_environment(suite_env),
                              timeout=FRONTEND_SUITE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _say(f"frontend suite did not finish in {FRONTEND_SUITE_TIMEOUT_S} s — refused")
        return 1
    if result.returncode:
        _say(f"frontend suite failed (exit {result.returncode}) — refused")
        return 1
    if problem := _frontend_checkout_problem(root, line.local_sha):
        _say(f"frontend lane: {problem} after the suite — refused")
        return 1
    return 0


def _fingerprint(root: Path) -> tuple[str, str | None]:
    return _git_out(root, "rev-parse", "HEAD"), certificate.evidence_tree(root)


def _is_note(rel: str) -> bool:
    """Bookkeeping prose or media: no script, no config (#499, owner 2026-12-02). The
    stress-fixture manifest `reviews/<story>/ui-fixture.json` (#498) is a note too: data
    the UI evidence gate reads, never code a test runs."""
    if not rel.startswith(BOOKKEEPING):
        return False
    return bool(quiet.inert_type(rel)) or (
        rel.startswith(BOOKKEEPING + "reviews/") and rel.rsplit("/", 1)[-1] == "ui-fixture.json")


def _stamp_clean(root: Path) -> tuple[str | None, int]:
    """Why the worktree is no clean image of HEAD for a stamp, and how many notes
    were left aside. Only a note in plain form is: untracked, modified or deleted,
    a regular file — never a rename, copy, unmerged entry, symlink or submodule."""
    r = certificate._git(root, "status", "--porcelain", "-z", "--untracked-files=all",
                         "--ignore-submodules=none")
    if r.returncode != 0:
        return f"git status failed: {r.stderr.decode(errors='replace').strip() or r.returncode}", 0
    tokens = r.stdout.decode("utf-8", "surrogateescape").split("\0")
    if tokens and tokens[-1] == "":
        tokens.pop()
    ignored, blocking, i = 0, [], 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if len(tok) < 4 or tok[2] != " ":
            return f"git status cannot be read ({tok!r})", 0
        xy, rel = tok[:2], tok[3:]
        if "R" in xy or "C" in xy:
            i += 1  # the original path
            blocking.append(rel)
            continue
        path = root / rel
        plain = "D" in xy or (not path.is_symlink() and path.is_file())
        if xy in NOTE_STATUS and _is_note(rel) and plain:
            ignored += 1
        else:
            blocking.append(rel)
    if blocking:
        shown = ", ".join(blocking[:3]) + (", …" if len(blocking) > 3 else "")
        return f"the worktree is not clean ({shown})", ignored
    return None, ignored


def _raw_entries(out: bytes) -> list[tuple[str, str, str]] | None:
    """(old mode, new mode, path) of `--raw -z --no-renames` output; None when malformed."""
    tokens = out.decode("utf-8", "surrogateescape").split("\0")
    if tokens and tokens[-1] == "":
        tokens.pop()
    entries, i = [], 0
    while i < len(tokens):
        head = tokens[i]  # only the trailing empty token is dropped: an empty one here is malformed
        parts = head[1:].split(" ") if head.startswith(":") and not head.startswith("::") else []
        if (len(parts) != 5 or not parts[4] or parts[4][:1] in ("R", "C")
                or i + 1 >= len(tokens) or not tokens[i + 1]):
            return None
        entries.append((parts[0], parts[1], tokens[i + 1]))
        i += 2
    return entries


def _plain(old: str, new: str) -> bool:
    return old in FILE_MODES and new in FILE_MODES and not old == new == "000000"


def _moved(root: Path, head: str, tree: str | None) -> tuple[str | None, bool]:
    """Why the run's keys no longer name the checkout, and whether HEAD moved. A
    move is fine only through notes: every entry of every commit since `head`."""
    now = _git_out(root, "rev-parse", "HEAD")
    moved = bool(now) and now != head
    after = certificate.evidence_tree(root)
    what = "HEAD or the tree moved during the run"
    if not head or not now or tree is None or after != tree:
        return what, moved
    if not moved:
        return None, False
    if certificate._git(root, "merge-base", "--is-ancestor", head, now).returncode != 0:
        return f"{what} (to a commit that does not descend from {head[:10]})", True
    for args in (("log", "--diff-merges=separate", "--raw", "--no-abbrev", "--no-renames",
                  "--ignore-submodules=none", "-z", "--format=", f"{head}..{now}"),
                 ("diff-tree", "-r", "--raw", "--no-renames", "--ignore-submodules=none", "-z", head, now)):
        r = certificate._git(root, *args)
        entries = _raw_entries(r.stdout) if r.returncode == 0 else None
        if entries is None:
            return f"{what} (git cannot list it)", True
        bad = next((p for old, new, p in entries if not (_plain(old, new) and _is_note(p))), None)
        if bad:
            return f"{what} ({bad})", True
    return None, True


def _delta_hit(root: Path, head: str, stamps: set[str], scope: str,
               reach: str) -> tuple[str, dict[str, str]] | None:
    """The newest ancestor of `head` stamped with this `reach`, when the change since
    it is quiet (#499): listed here, submodules shown, links and gitlinks never quiet."""
    wanted = {parts[1] for parts in (line.split(" ") for line in stamps)
              if len(parts) == 5 and parts[0] == "reach" and parts[2:] == ["branch", scope, reach]}
    if not wanted:
        return None
    r = certificate._git(root, "rev-list", "--skip=1", f"--max-count={STAMP_WALK}", head)
    if r.returncode != 0:
        return None
    base = next((c for c in r.stdout.decode().split() if c in wanted), None)
    if base is None:
        return None
    r = certificate._git(root, "diff-tree", "-r", "--raw", "--no-renames", "--ignore-submodules=none",
                         "-z", base, head)
    entries = _raw_entries(r.stdout) if r.returncode == 0 else None
    if not entries or not all(_plain(old, new) for old, new, _ in entries):
        return None
    classes = quiet.classify(root, {p for _, _, p in entries}, tip=head)
    return (base, classes) if quiet.is_quiet(classes) else None


def _pushed_oid(updates: list) -> str | None:
    import lane  # noqa: PLC0415

    oid = updates[0].local_sha
    return oid if lane._OID.fullmatch(oid) and all(ln.local_sha == oid for ln in updates) else None


def _pushed_tree(root: Path, sha: str) -> dict[str, str]:
    import lane  # noqa: PLC0415

    out = process_git.git_bytes(root, "ls-tree", "-r", "-z", "--full-tree", sha, timeout=SCOPED_GIT_TIMEOUT_S)
    if out is None or (out and not out.endswith(b"\0")):
        raise process_git.GitReadError("cannot read the pushed tree")
    tracked = {}
    types = {"100644": "blob", "100755": "blob", "120000": "blob", "160000": "commit"}
    for entry in out.decode("utf-8", "surrogateescape").split("\0")[:-1]:
        header, tab, path = entry.partition("\t")
        mode, _, rest = header.partition(" ")
        kind, _, oid = rest.partition(" ")
        if not tab or not path or path in tracked or types.get(mode) != kind or not lane._OID.fullmatch(oid):
            raise process_git.GitReadError("malformed ls-tree entry in the pushed tree")
        if mode == "160000":
            raise process_git.GitReadError(f"the pushed tree contains a gitlink ({path!r})")
        tracked[path] = mode
    return tracked


def _scoped_here(env: dict[str, str]) -> bool:
    try:
        import lane  # noqa: PLC0415
    except ModuleNotFoundError as exc:
        if exc.name != "lane":
            raise
        raise testing_config.ConfigError(SCOPED_LANE_REQUIRED) from exc
    return lane._lane_here(env)


def _remote_scoped(root: Path, updates: list, targets: list[str], env: dict[str, str],
                   skips: set[str], ran: dict) -> int:
    """Select from the pushed commit and send one command, outside all push evidence paths."""
    import lane  # noqa: PLC0415
    import test_select  # noqa: PLC0415

    sha = _pushed_oid(updates)
    if sha is None:
        _say("the remote scoped stage needs one distinct, valid pushed branch OID")
        return 2
    head = process_git.git_out(root, "rev-parse", "--verify", "HEAD^{commit}", timeout=SCOPED_GIT_TIMEOUT_S)
    if not head or not lane._OID.fullmatch(head):
        _say("cannot read checkout HEAD for the remote scoped stage")
        return 2
    base = process_git.git_out(root, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}",
                              timeout=SCOPED_GIT_TIMEOUT_S)
    try:
        if not base or not lane._OID.fullmatch(base) or base == sha or process_git.fork_point(root, base, sha) != base:
            raise process_git.GitReadError("the pushed commit needs the fetched origin/main tip as its proper fork")
        changed = paths_in_flight(root, tip=sha, base=base, strict=True, no_renames=True)
        if changed is None:
            raise process_git.GitReadError("cannot read the pushed paths")
    except (ValueError, process_git.GitReadError) as exc:
        _say(f"{exc}; fetch and rebase onto origin/main, or {SCOPED_HERE}")
        return 2
    if testing_config.CONFIG in changed:
        _say(f"the branch changes {testing_config.CONFIG}; {SCOPED_HERE} and integrate the policy first")
        return 2
    try:
        tracked = _pushed_tree(root, sha)
    except process_git.GitReadError as exc:
        _say(f"{exc}; {SCOPED_HERE}")
        return 2
    if tracked.get(testing_config.CONFIG) not in ("100644", "100755"):
        _say(f"the pushed tree needs a regular {testing_config.CONFIG}; {SCOPED_HERE}")
        return 75
    data, problem = lane._config_state(root, ref=sha)
    try:
        if problem or data is None:
            raise testing_config.ConfigError(problem or "the pushed configuration is missing")
        cfg = testing_config.parse(json.loads(data))
        if cfg.get("scoped_lane") != "full":
            raise testing_config.ConfigError("the verified configuration has no scoped_lane opt-in")
    except ValueError as exc:
        _say(f"cannot verify the pushed test policy: {exc}; {SCOPED_HERE}")
        return 75

    if "gates" not in skips:
        ran["gates"] = True
        if _gates(root, {**env, "PRE_COMMIT_TO_REF": sha, **_remote_shas(root, updates)}, targets):
            return 1
    if all(path.startswith(BOOKKEEPING) for path in changed):
        _say("empty or bookkeeping-only pushed range — gates only")
        return 0
    try:
        [step] = test_select.plan(root, cfg, changed, "branch", tracked=set(tracked))
        [stack] = cfg["stacks"]
        if step["missing_pins"]:
            raise test_select.Unjudgeable(f"missing pinned targets: {', '.join(step['missing_pins'])}")
        action = step["action"]
        if action == "none":
            _say("no scoped tests were selected")
            return 0
        command = test_select._argv(stack, step["targets"]) if action == "run" else stack["full"]
        if action not in ("run", "full") or not command or (action == "run" and not step["targets"]):
            raise test_select.Unjudgeable(f"{action!r} supplies no runnable scoped command")
    except (test_select.Unjudgeable, ValueError, KeyError, TypeError) as exc:
        _say(f"cannot select scoped tests: {exc}")
        return 2

    script = testing_config.lane_script(root)
    if script != root / "scripts/process/lane.py":
        _say(SCOPED_LANE_REQUIRED)
        return 2
    if testing_config.suite_deadline_malformed(env):
        _say(f"{testing_config.SUITE_DEADLINE_ENV} must be epoch seconds")
        return 2
    child_env = testing_config.export_suite_deadline(env, stack["timeout"] + lane.RESERVE_S)
    for key in (process_git.SUITE_ABORT_ENV, lane.HELD_ENV, lane.SLOT_ENV, lane.RESOURCE_ENV,
                lane.POLICY_ENV, lane.REMOTE_RUN_ENV):
        child_env.pop(key, None)
    child_env[lane.DIR_ENV] = cfg["lane_dir"]
    argv = [sys.executable, str(script), "run", "--lane", "full", "--wait", str(cfg["lanes"]["scoped"]["wait"]),
            "--expect-head", sha, "--no-install", "--label", f"push gate {sha[:10]}", "--", *command]
    try:
        rc = run_isolated(argv, cwd=root, env=child_env).returncode
    except OSError as exc:
        _say(f"cannot start the remote scoped lane: {exc}")
        return 1
    if rc == 75:
        _say(f"remote full delivered no acceptable green; check `lane.py status` and "
             f"`lane.py doctor --lane full`, then retry, or {SCOPED_HERE}")
    elif rc == 0:
        _say(f"the selected command passed on full at {sha}")
    return rc if rc in (0, 2, 75) else 1


def _closing_refusal(root: Path, lines: list, env: dict[str, str], url: str | None, *,
                     consume: bool = False) -> str | None:
    """U3.7 / I5 on every route: a push to the integration branch that closes an umbrella
    (its archive move, or the drop of its last open part) under
    `umbrella.authoritative_integration` passes only on the one-shot authorization that
    `finish --apply --tests` wrote for exactly this push (remote URL, ref, old and new SHA)
    after its green run. The flag is read first (off: the base, nothing read). An unreadable
    flag, or a range that touches a policy and cannot be told, refuses. Runs whatever
    `PROCESS_SKIP` says (review r1 #5): it reads nothing while the flag is off. The early call
    checks the authorization; the final one (`consume`, after every other check of the frame)
    takes it, and both demand the live finish invocation as an ancestor (review r2 #2)."""
    if not lines:
        return None
    armed, why = umbrella.integration_state(root)
    if armed is False:
        return None
    for line in lines:
        old = line.remote_sha if line.remote_sha.strip("0") else None
        try:
            stems = umbrella.close_check(root, old, line.local_sha, direct=True) if old else []
        except (GitReadError, umbrella.PolicyError) as exc:
            return f"umbrella: {exc} — refused; land a closing change with `{umbrella.INTEGRATE}`"
        if not stems:
            continue
        if armed is None:
            return (f"umbrella: this push closes {', '.join(stems)} and {why} "
                    f"(`umbrella.authoritative_integration` fails closed) — repair it, then `{umbrella.INTEGRATE}`")
        check = certificate.consume_close_auth if consume else certificate.close_auth_ok
        if not check(root, env.get(certificate.CLOSE_AUTH_ENV), url=url,
                     ref=line.remote_ref, old=line.remote_sha, new=line.local_sha):
            return (f"umbrella: this push closes {', '.join(stems)} outside the closing landing of "
                    f"`{umbrella.INTEGRATE}` (no authorization for exactly this push) — refused")
    return None


def _run(root: Path, lines: list, env: dict[str, str], ran: dict, url: str | None = None) -> int:
    skips = merge_route.process_skips(env)
    rc = merge_route.guard(root, lines, [], env, merge_route._skipped_gates(env))
    if rc:
        return rc
    updates = [ln for ln in lines if ln.remote_ref.startswith("refs/heads/") and ln.local_sha.strip("0")]
    if not updates:
        return 0  # tags, report refs, deletions: the guard was the check
    merge_targets = set(integration_targets(root))
    klass = "merge" if any(ln.remote_ref in merge_targets for ln in updates) else "branch"
    targets = [ln.remote_ref for ln in updates]
    for ln in updates:
        problem = pushed_commit_problem(root, ln.local_sha)
        if problem:
            # A malformed or mixed routed ref line cannot name a bound command.
            if klass == "branch" and "tests" not in skips and _pushed_oid(updates) is None:
                try:
                    config = testing_config.load(root)
                except testing_config.ConfigError:
                    config = None  # the ordinary ref refusal still applies
                if config and config.get("scoped_lane"):
                    try:
                        here = _scoped_here(env)
                    except testing_config.ConfigError as exc:
                        _say(str(exc))
                        return 2
                    if not here:
                        _say("the remote scoped stage needs one distinct, valid pushed branch OID")
                        return 2
            _say(problem)
            return 1
    if skips:
        # on main, a gates skip is already the guard's logged bypass
        if klass == "branch" or "tests" in skips:
            refusal = _owner_only(root, env, skips, targets)
            if refusal:
                _say(refusal)
                return 1
        _say(f"WARNING {', '.join(sorted(skips))} skipped by PROCESS_SKIP — logged, no stamp")
        # the owner's skip is the frame's decision about the gates: pre-commit's
        # entry must not run them behind it
        ran["gates"] = "gates" in skips
    feature_updates = [line for line in updates if line.remote_ref not in merge_targets]
    if "gates" not in skips and feature_updates:
        try:
            ranges = {}
            for line in feature_updates:
                tip = line.local_sha
                if tip not in ranges:
                    snapshot = umbrella.probe(root, tip)
                    ranges[tip] = (snapshot, umbrella.range_fork(root, snapshot)) if snapshot.active else None
                if checked := ranges[tip]:
                    snapshot, fork = checked
                    umbrella.check_range(root, snapshot, line.remote_ref.removeprefix("refs/heads/"), fork)
        except umbrella.PolicyError as exc:
            _say(f"umbrella: {exc}")
            return 1
        except GitReadError as exc:
            _say(f"umbrella unjudgeable: {exc}")
            return 2
    if refusal := _closing_refusal(root, [ln for ln in updates if ln.remote_ref in merge_targets], env, url):
        _say(refusal)
        return 1
    if klass == "merge" and len(lines) == 1 and not skips:
        line = updates[0]
        if line.remote_sha.strip("0") and all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha)
                                             for sha in (line.remote_sha, line.local_sha)):
            # The boarding verdict also accepts an active passenger. Publication
            # requires the staging merge with the advertised old tip as first parent.
            parents = _git_out(root, "rev-list", "--parents", "-n", "1", line.local_sha).split()
            if len(parents) == 3 and parents[:2] == [line.local_sha, line.remote_sha]:
                from frontend_lane import verdict  # noqa: PLC0415

                lane_result = verdict(root, line.remote_sha, line.local_sha)
                if lane_result.ok and lane_result.suite:
                    # Check before quiet classification and ordinary proof lookup.
                    return _run_frontend_lane(root, env, line, lane_result.suite, ran)
    try:
        cfg = testing_config.load(root)
    except testing_config.ConfigError as exc:
        _say(f"{exc} — the push is refused until it parses")
        return 2
    if klass == "branch" and "tests" not in skips and cfg and cfg.get("scoped_lane"):
        try:
            here = _scoped_here(env)
        except testing_config.ConfigError as exc:
            _say(str(exc))
            return 2
        if not here:
            return _remote_scoped(root, updates, [ln.remote_ref for ln in lines], env, skips, ran)
    import test_select  # noqa: PLC0415

    changed = None
    try:
        changed = _changed(root, updates)
    except test_select.Unjudgeable as exc:
        # a merge push runs its whole suite whatever changed; a branch push
        # whose change git cannot list is no "nothing to test"
        if cfg and cfg["stacks"] and "tests" not in skips and klass == "branch":
            _say(f"cannot select tests: {exc}")
            return 2
    # bookkeeping and inert paths run no suite (`quiet.py`, #366); a branch push
    # selects nothing for them anyway — the gain is the merge push
    classes = quiet.classify(root, changed) if changed else {}
    scope = "process-only" if quiet.is_quiet(classes) else "code"
    for line in quiet.report(classes):
        _say(line)
    head, tree = _fingerprint(root)
    if head != updates[0].local_sha:
        _say("the checkout moved while preparing the pushed commit — retry from its worktree")
        return 1
    # the configuration is part of what a stamp proves: an untracked (excluded)
    # testing.local.json changes no tree. So is a remote lane's host fingerprint
    # (`lane.evidence_suffix`, v2.117 #488): "" without one; None when unknown — then
    # no stamp is read or written, and the tests run
    import lane  # noqa: PLC0415

    suffix = lane.evidence_suffix(root) if cfg else ""
    proved = certificate.evidence_hash(json.dumps(cfg, sort_keys=True) + (suffix or "")) if cfg else "none"
    expected_mode, _ = form_mode(root)
    expected_base = comparison_base(root, head)
    cacheable_base = bool(expected_base) or expected_mode == "shadow"
    mode_digest = certificate.evidence_hash(expected_mode)
    form_key = f"modes={mode_digest} base={expected_base or NO_BASE}"
    # v2.135 I4 (`checks.receipt_binding`): every key names the binding (`hp=…`), and a
    # tree hit needs the exact key, its comparison base included. Arming it changes
    # `proved` too, so every older stamp misses once
    import receipts  # noqa: PLC0415
    armed = receipts.flags(cfg)
    binding = armed["receipt_binding"]
    line_suffix: str | None = receipts.line_suffix(binding)
    if binding:
        # the selection's own range, not the form gate's base: two pushes of one tree from
        # different old refs select differently (review B4-r1 #7); no range — no reuse
        line_suffix = None if changed is None else f"{line_suffix} rng={receipts.digest(changed)}"
    # review B4-r2 #5: a head whose gates went red in the pushing train is tainted — its
    # gates run fresh and no reusable gate or push stamp of it is read or written
    tainted = binding and bool(head) and head in env.get(receipts.GATE_TAINT_ENV, "").split()
    if tainted:
        line_suffix = None
    hp = line_suffix or ""
    floor_skip = _floor_skips_stamps(root, lines)  # #275: no stamp read or written
    sha_key = f"sha {head} {klass} {scope} {proved} {form_key}{hp}"
    tree_proof = f"tree {tree} {klass} {scope} {proved}" if tree else ""
    tree_key = f"{tree_proof} {form_key}{hp}" if tree_proof else ""
    # #499: what a green selection run of this push proved — the configuration and
    # lane (`proved`) and the code paths since the fork. Only a branch push writes it
    reach = None
    if klass == "branch" and changed is not None and head:
        code_paths = sorted(p for p, c in classes.items() if c not in (quiet.BOOKKEEPING_CLASS, quiet.INERT_CLASS))
        reach = certificate.evidence_hash(proved + "\0" + "\0".join(code_paths) + hp)
    publish_home = ran.get("publish_home")  # v2.135 U2: a controller publication's pinned frame
    # a publication never reuses evidence: no stamp is read (SHA, tree, delta) and no
    # certificate is looked up below — its tests run fresh
    stamps = (_stamps(root) if not skips and suffix is not None and cacheable_base and line_suffix is not None
              and not publish_home and not floor_skip else set())
    sha_hit = bool(head) and sha_key in stamps
    if sha_hit and not armed["reuse_gates"]:
        _say(f"{head[:10]} passed this push before ({klass}, {scope}) — nothing to run")
        ran["gates"] = True
        ran.update(green="sha-stamp", binding=binding)  # what a publish proof reads (U2, I4)
        return 0
    # v2.135 U6.2 (`checks.reuse_gates`): the exact-SHA hit reuses the tests only; the
    # gates go through the gate runner, whose own receipt decides whether they run
    # A tree hit only reuses tests. Every gate still runs with current inputs.
    # Require the new key format so stamps from before this check rerun once.
    tree_hit = sha_hit or bool(tree_proof) and (tree_key in stamps if binding else any(
        re.fullmatch(r"modes=[0-9a-f]{16} base=(?:[0-9a-f]{40}|[0-9a-f]{64}|none)", key[len(tree_proof) + 1:])
        for key in stamps if key.startswith(tree_proof + " ")
    ))
    gate_report = ""
    if "gates" not in skips:
        ran["gates"] = True
        with tempfile.TemporaryDirectory(prefix="process-form-receipt-") as directory:
            receipt = Path(directory) / "form"
            gate_env = {**env, RECEIPT_ENV: str(receipt), "PRE_COMMIT_TO_REF": updates[0].local_sha,
                        **_remote_shas(root, lines)}
            gated = _gates(root, gate_env, [ln.remote_ref for ln in lines],
                           **({"no_cache": True} if tainted else {}),
                           **({"home": publish_home} if publish_home else {}))  # the base call otherwise
            if gated:
                return gated
            try:
                gate_report = receipt.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                pass  # a missing receipt cannot produce a stamp
    testable = bool(cfg) and bool(cfg["stacks"] or (klass == "merge" and cfg["merge_suite"]))
    owed: list[str] = []
    selected = False  # this push ran its own selection, green, with no certificate hit
    healed = False  # v2.135 I4: that run was green only through a heal
    repeated = False  # B4 verify #4: ... or only on the repeat of an aborted attempt
    hits: list[str] = []
    suppressed: tuple = ()  # v2.136 Q: the run was red only from these quarantined ids
    wants_tests = testable and scope == "code" and "tests" not in skips
    delta = (_delta_hit(root, head, stamps, scope, reach)
             if wants_tests and not tree_hit and stamps and reach and klass == "branch" else None)
    if sha_hit:
        _say(f"{head[:10]} passed this push before ({klass}, {scope}) — tests not run again")
    elif tree_hit:
        _say(f"tree {tree[:12]} passed this push before ({klass}, {scope}) — gates only")
    elif delta:
        base, delta_classes = delta
        for line in quiet.report(delta_classes):
            _say(line)
        _say(f"{head[:10]} differs from {base[:10]} only in bookkeeping and inert paths — "
             "passed before, no tests to run")
    elif wants_tests:
        route = {}
        if (klass == "merge" and len(lines) == 1 and not skips and "train_select" in cfg
                and env.get(merge_route.ROUTE_ENV) == "train" and test_select.selection_guard(root)):
            line = updates[0]
            route["push_range"] = (line.remote_sha, line.local_sha)
        quarantine = _quarantine(root, cfg, klass, updates, changed) \
            if klass == "branch" and not publish_home and not skips else None
        try:
            rc = test_select.run(root, cfg, changed or set(), klass, certify=False, owed=owed, tree=tree,
                                 hits=hits, touched_range=changed, lookup=not publish_home, **route,
                                 **({"quarantine": quarantine} if quarantine is not None else {}))
        except test_select.Unjudgeable as exc:
            _say(f"cannot select tests: {exc}")
            return 2
        suppressed = tuple(getattr(rc, "suppressed", ()) or ()) if quarantine is not None and rc == 1 else ()
        if rc and not suppressed:
            return rc
        selected = not hits
        healed = bool(getattr(rc, "healed", False))
        repeated = bool(getattr(rc, "repeated", False))
    if suppressed:
        # v2.136 Q (I4): the push goes on, nothing reusable stays — no sha, tree or reach
        # stamp, no certificate; `ran["green"]` names no green route, so no publish proof
        _say(f"no stamp — red only from quarantined tests: {', '.join(suppressed)}")
    elif "merge-select" in hits:
        _say("no stamp — a selection certificate is no full pass")
    elif owed:
        # a stack this host could not run passed nothing: no stamp, the next push asks again
        _say(f"no stamp — owed on the gate host: {', '.join(owed)}")
    elif healed and (binding or publish_home):
        # I4: a green only through a heal is no reusable green — the next push tests again
        # (a controller publication: always, whatever the binding)
        _say("no stamp — the tests were green only through a heal"
             + (" (checks.receipt_binding)" if binding else " (a controller publication)"))
    elif repeated and (binding or publish_home):
        _say("no stamp — the tests were green only on a repeated run"
             + (" (checks.receipt_binding)" if binding else " (a controller publication)"))
    elif binding and hits:
        # review B4-r3 #3: the green came from a certificate this push did not revalidate
        # against a stamp — the stamp would outlive it; the next push reads the certificate
        _say("no stamp — the tests' green came from a certificate (checks.receipt_binding)")
    elif not skips:
        after = lane.evidence_suffix(root) if cfg else ""
        unclean, notes = _stamp_clean(root)
        # the keys were made before the run: a stamp names the fingerprint the run used
        moved_problem, moved = _moved(root, head, tree)
        problem = (unclean
                   or certificate.env_problem(cfg["certificate_env"] if cfg else ())
                   or moved_problem
                   or ("form-strict mode or comparison base did not match the push key"
                       if not cacheable_base or gate_report != mode_report(expected_mode, expected_base)
                       or expected_mode != form_mode(root)[0]
                       or expected_base != comparison_base(root, head) else None)
                   or ("the remote lane's fingerprint is unknown" if suffix is None or after is None else None)
                   or ("the remote lane's fingerprint changed during the run" if after != suffix else None))
        problem = problem or ("its gates went red in this train (a gate flake)" if tainted else None) \
            or ("the selection range cannot be told" if line_suffix is None else None)
        ran["refusal"] = problem  # v2.135 U2: an evidence refusal is no publish proof either
        if problem:
            _say(f"no stamp — {problem}")
        else:
            # the gates read the working tree: after notes left aside or a moved HEAD only
            # the routes that run them again (tree, delta) may reuse this run
            keys = [sha_key] if head and not notes and not moved else []
            keys += [tree_key] if tree_key else []
            if selected and not owed and reach and scope == "code" and klass == "branch":
                keys.append(f"reach {head} branch {scope} {reach}")
            if not floor_skip:
                _write_stamps(root, keys)
            if notes:
                _say(f"stamp written — uncommitted notes left aside ({notes} file(s))")
    if suppressed:  # no green route at all: a publish proof reads "unknown", never "green"
        ran.update(green="suppressed", suppressed=list(suppressed), binding=binding, owed=list(owed),
                   healed=healed, hits=list(hits))
        return 0
    # v2.135 U2: how this push went green, for a controller publication's proof (I4)
    ran.update(green=("tree-stamp" if tree_hit else "delta-stamp" if delta else
                      ("certificate" if hits else "run") if wants_tests else "no-tests"),
               binding=binding, owed=list(owed), healed=healed, hits=list(hits))
    return 0


def _quarantine(root: Path, cfg: dict, klass: str, updates: list, changed) -> dict | None:
    """v2.136 Q (`checks.quarantine`, #490): the local branch push's valid entries and the
    change's touched set, or None (flag off: the store is never opened). An entry from a
    pushing branch, or any other invalid one, suppresses nothing; the push says why."""
    import flakes  # noqa: PLC0415
    if klass != "branch" or not flakes.quarantine_armed(cfg):
        return None
    pushing = {ln.remote_ref.removeprefix("refs/heads/") for ln in updates}
    here = _git_out(root, "symbolic-ref", "--short", "-q", "HEAD")
    if here:
        pushing.add(here)
    valid, invalid, why = flakes.quarantine_split(root, pushing=frozenset(pushing))
    if why:
        _say(f"quarantine: {why} — nothing is suppressed")
        valid = []
    for entry, problem in invalid:
        _say(f"quarantine: {flakes._entry_name(entry)} skips nothing — {problem}")
    return {"entries": valid, "touched": None if changed is None else frozenset(changed),
            "pushing": frozenset(pushing),  # the accept re-checks the entries against it
            **({"uv": True} if flakes.quarantine_uv_armed(cfg) else {})}  # v2.139 E: the uv form


ARMED_CONTEXT_ENV = merge_route.ARMED_CONTEXT_ENV
PUBLISH_CONTEXT_ENV = "PROCESS_PUBLISH_CONTEXT"  # = execute_publish.CONTEXT_ENV
_ARMED_CONFIG_ENV = ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT")
# what git hands a hook itself, besides the push's private config
_ARMED_HOOK_ENV = ("GIT_DIR", "GIT_INDEX_FILE", *_ARMED_CONFIG_ENV)


def _armed_child_env(env: dict[str, str], *, route: bool = False) -> dict[str, str]:
    """A child of the armed push sees no command-scope Git config (the push's private
    `core.hooksPath` is the push's alone); the authorization also no route marker."""
    out = {k: v for k, v in env.items()
           if k not in _ARMED_CONFIG_ENV and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    if not route:
        out.pop(merge_route.ROUTE_ENV, None)
    out.pop(ARMED_CONTEXT_ENV, None)
    return out


def _run_armed(root: Path, lines: list, env: dict[str, str], ran: dict, raw: str, url: str | None) -> int:
    """The armed train's one push (A, T4.5/T4.6). Only refusals are added to the ordinary
    frame: no skip, no stamp or tree reuse, no frontend or selected route, fresh gates,
    a matching full merge certificate from the staging run, then the train's last
    authorization — the generation re-read is the cancellation boundary."""
    import hashlib  # noqa: PLC0415

    try:
        ctx = json.loads(raw)
        if not isinstance(ctx, dict):
            raise ValueError("not an object")
        ref, old, new, home = ctx["ref"], ctx["old"], ctx["new"], ctx["home"]
        endpoint_digest, evidence = ctx["endpoint_digest"], ctx["evidence"]
        same_checkout = Path(ctx["worktree"]).resolve() == root.resolve()
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        _say(f"armed push: unreadable context ({exc}) — refused")
        return 1
    if not same_checkout:
        _say("armed push: this is not the attempt's staging checkout — refused")
        return 1
    if merge_route.process_skips(env):
        _say("armed push: PROCESS_SKIP is set — refused")
        return 1
    env = _armed_child_env(env, route=True)
    for name in [*_ARMED_CONFIG_ENV, *(k for k in os.environ if k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")))]:
        os.environ.pop(name, None)
    rc = merge_route.guard(root, lines, [], env, "")
    if rc:
        return rc
    if [(ln.remote_ref, ln.remote_sha, ln.local_sha) for ln in lines] != [(ref, old, new)]:
        _say("armed push: the ref lines are not the attempt's one exact update — refused")
        return 1
    if not url or hashlib.sha256(os.fsencode(url)).hexdigest() != endpoint_digest:
        _say("armed push: the hook's remote URL is not the armed endpoint — refused")
        return 1
    if ref not in set(integration_targets(root)):
        _say("armed push: the target is not the integration branch — refused")
        return 1
    if refusal := _closing_refusal(root, lines, env, url):  # the flag from `umbrella.policy_root`
        _say(f"armed push: {refusal}")
        return 1
    if problem := pushed_commit_problem(root, new) or _frontend_checkout_problem(root, new):
        _say(f"armed push: {problem} — refused")
        return 1
    try:
        cfg = testing_config.load(root)
    except testing_config.ConfigError as exc:
        _say(f"armed push: {exc} — refused")
        return 2
    if not cfg or not cfg.get("merge_suite"):
        _say("armed push: no merge_suite configured — refused")
        return 1
    ran["gates"] = True
    if _gates(root, {**env, "PRE_COMMIT_TO_REF": new, **_remote_shas(root, lines)}, [ref], fresh_verdict=True):
        return 1
    import test_select  # noqa: PLC0415

    if problem := certificate.env_problem(cfg["certificate_env"]) or _frontend_checkout_problem(root, new):
        _say(f"armed push: {problem} — refused")
        return 1
    tree = certificate.evidence_tree(root)
    wanted = test_select.merge_certificate_evidence(root, cfg)
    import receipts  # noqa: PLC0415
    # v2.135 I4: bound by the root's flag inside `find`; the range is the train's (old...new)
    reader = receipts.reader_of(receipts.touched(root, old, new)) if receipts.flags(cfg)["receipt_binding"] else None
    hit = certificate.find(root, ("merge",), {"merge": wanted}, tree=tree, reader=reader) if tree and wanted else None
    if hit is None or wanted != evidence or hit.get("head") != new or hit.get("writer") != "train":
        _say("armed push: no full merge certificate from this staging run — use the manual train")
        return 1
    _say(f"armed push: {certificate.describe(hit)}")
    # The frame's own train (the staged tree's, whose process code no armed passenger
    # may change), never a path the context names.
    train = Path(__file__).resolve().parent / "train.py"
    try:
        done = subprocess.run([sys.executable, str(train), "armed-authorize"], input=raw, text=True,
                              capture_output=True, cwd=home, env=_armed_child_env(env), timeout=GATES_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        _say(f"armed push: the final authorization could not run ({exc}) — refused")
        return 1
    if done.returncode != 0:
        _say((done.stderr.strip() or done.stdout.strip() or "the final authorization refused") + " — refused")
        return 1
    return 0


VERDICTS = {0: "ok", 2: "unjudgeable", 75: "busy"}


def run(root: Path, lines: list, env: dict[str, str], url: str | None = None) -> int:
    """The frame for git's ref lines. Stamps that it ran, and its verdict, whatever the exit."""
    ran = {"gates": False}
    rc = 1
    armed = env.pop(ARMED_CONTEXT_ENV, None)
    os.environ.pop(ARMED_CONTEXT_ENV, None)  # never inherited by a gate, a suite or a test
    publish = env.pop(PUBLISH_CONTEXT_ENV, None)  # v2.135 U2: a controller publication's pinned hook
    os.environ.pop(PUBLISH_CONTEXT_ENV, None)
    try:
        # git hands the hook GIT_DIR, GIT_INDEX_FILE, …: a gate or test that
        # builds its own repo would write into this one. Ordinary suites inherit
        # this process's environment. Gates and the frontend suite use `env`.
        # The armed push's own history-shaping variables, beyond the ones git hands every
        # hook and the push's private config (`_armed_child_env`), refuse before the drop.
        overrides = [] if armed is None else repository_overrides(env, os.environ, allow=_ARMED_HOOK_ENV)
        drop_local_env(env, os.environ)
        if publish is not None:  # the pinned hooksPath is the push's alone, as the armed train's
            try:
                ran["publish_home"] = str(json.loads(publish)["home"])
            except (ValueError, KeyError, TypeError):
                ran["publish_home"] = "\0unreadable"  # hook_verdict refuses the context
            env = _armed_child_env(env, route=True)
            for name in [*_ARMED_CONFIG_ENV, *(k for k in os.environ if k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")))]:
                os.environ.pop(name, None)
        if overrides:
            _say(f"armed push: inherited Git repository environment {', '.join(overrides)} — refused")
            return rc
        rc = _run(root, lines, env, ran, url) if armed is None else _run_armed(root, lines, env, ran, armed, url)
        if rc == 0:  # U3.7: the final check takes a closing push's authorization, last
            targets = set(integration_targets(root))
            if refusal := _closing_refusal(root, [ln for ln in lines if ln.remote_ref in targets
                                                  and ln.local_sha.strip("0")], env, url, consume=True):
                _say(refusal)
                rc = 1
        if publish is not None:  # the proof writer: final authorization, then the proof (I3)
            import execute_publish  # noqa: PLC0415
            rc = 1 if armed is not None else execute_publish.hook_verdict(
                publish, root, lines, rc, merge_route.process_skips(env), ran, url)
        return rc
    except Exception as exc:  # noqa: BLE001 — a crash is a refusal, never a pass
        _say(f"the frame failed ({type(exc).__name__}: {exc}) — the push is refused")
        return 1
    finally:
        verdict = VERDICTS.get(rc, "red")
        if verdict == "ok" and merge_route.process_skips(env):
            verdict = "skipped"
        merge_route.stamp_guard_run(root, lines, verdict=verdict)
        if ran["gates"]:
            merge_route.stamp_guard_run(root, lines, merge_route.GATES_STAMP_DIR)


def main(argv: list[str]) -> int:
    root_out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    root = Path(root_out.stdout.strip() or ".")
    try:
        lines = merge_route.parse_ref_lines(sys.stdin.read())
    except ValueError as exc:
        _say(f"{exc} — the push is refused")
        return 1
    return run(root, lines, dict(os.environ), url=argv[1] if len(argv) > 1 else None)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
