#!/usr/bin/env python3
"""Which tests a change needs — from data, the same answer for every caller
(`docs/process/testing.md`, "One test path").

    test_select.py plan  [--base REF] [--class branch|merge] [--json]
    test_select.py run   [--base REF] [--class branch|merge] [--certify]
    test_select.py check

The data is `docs/process/testing.local.json` (`testing_config`): per stack
its path prefixes, a map from source paths to test targets with a fallback
chain (`{name}` = one segment, `**` = the rest; the first target that exists
and holds a test wins, a fallback is named), the test files that select
themselves, audit pins (subject → tests, deleted subjects included), the
runner (`{paths}` = the targets, relative to the stack's `cwd`), a `full`
command, and the rule for a changed path the map does not reach: `full`
(default) runs the stack's `full` command, `skip` names it and leaves it to
the train's full suite — the same rule for the hook, `--certify` and a manual
run (downstream: a helper no map reached ran the whole backend suite in a
"scoped" certification, then the train ran it again). A path in no stack
counts only for pins (docs, a README).

`run` takes one lane hold for all stacks (`lane.py`) and stops at the first
red stack; a certificate of the tree (`certificate.py`) skips it all — a
branch accepts `push` or `merge`, the merge class only `merge`. The merge
class without a certificate runs the configured `merge_suite`, else each
stack's `full`, on the `full` lane. `--certify` writes the `push`
certificate after green on a clean tree. A configured `preflight` checks the
environment once, under the hold, before the first test: red there runs no
test and is the host's failure, never a red test.

Exit: 0 green or nothing to run, 1 red, 2 cannot judge (no base, a broken
configuration, a selector that failed to answer, a red preflight), 75 the
lane stayed busy.
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import certificate  # noqa: E402
import flakes  # noqa: E402  (the one retry rule, #490)
import testing_config  # noqa: E402
from check_review import GitReadError, _git_bytes, integration_refs, merge_base, paths_in_flight  # noqa: E402
from process_git import git_environment, path_captures, path_matches, run_isolated  # noqa: E402

EX_TEMPFAIL = 75
EX_CANNOT_JUDGE = 2
HOST_UNSUITED = 3  # a stack's own preflight: this host cannot run this stack (#373)
SELECT_TIMEOUT_S = 600


class Unjudgeable(RuntimeError):
    """No answer that could be trusted: say why, run nothing (exit 2)."""


class NoForkPoint(Unjudgeable):
    """No integration ref to fork from at all — the one case a caller may
    bound the change otherwise (an ambiguous fork point is no such case)."""


def repo_root() -> Path:
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        raise Unjudgeable("not inside a git repository")
    return Path(r.stdout.strip())


def _tracked(root: Path) -> set[str]:
    out = _git_bytes(root, "ls-files", "-z")
    if out is None:
        raise Unjudgeable("git cannot list the tracked files")
    return {p for p in out.decode("utf-8", "surrogateescape").split("\0") if p}


def changed_paths(root: Path, base: str | None) -> set[str]:
    """What the branch changes since its fork, renames as both sides. A tip an
    integration ref already contains changes nothing; no fork point
    otherwise is no answer."""
    if base is None:
        try:
            base = merge_base(root, "HEAD")
        except GitReadError as exc:
            raise Unjudgeable(str(exc)) from exc
        if base is None:
            if any(_git_bytes(root, "merge-base", "--is-ancestor", "HEAD", ref) is not None
                   for ref in integration_refs(root)
                   if _git_bytes(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is not None):
                return set()
            raise NoForkPoint("no fork point from the integration branch — fetch it "
                              "(`git fetch origin <default branch>`)")
    paths = paths_in_flight(root, base=base, no_renames=True)
    if paths is None:
        raise Unjudgeable(f"git cannot list the changes since {base[:12]}")
    return paths


PROSE_DOC_SUFFIXES = frozenset({".md", ".rst", ".adoc"})


def _is_prose_doc(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    stem, dot, suffix = name.rpartition(".")
    return bool(stem) and bool(dot) and f".{suffix.lower()}" in PROSE_DOC_SUFFIXES


def _stack_of(stacks: list[dict], path: str) -> dict | None:
    for s in stacks:
        if any(path_matches(p, path) for p in s["paths"]):
            if any(path_matches(ex, path) for ex in s.get("exclude", ())):
                continue
            return s
    return None


def _is_test(stack: dict, path: str) -> bool:
    return any(path_matches(t, path) for t in stack["tests"])


def _dir_ancestors(paths: set[str]) -> set[str]:
    """Every non-empty directory ancestor of `paths` (never `""` or `"."`)."""
    dirs: set[str] = set()
    for p in paths:
        cur = p.rsplit("/", 1)[0] if "/" in p else ""
        while cur and cur not in dirs:
            dirs.add(cur)
            cur = cur.rsplit("/", 1)[0] if "/" in cur else ""
    return dirs


def _holds_test(stack: dict, target: str, tracked: set[str], *,
                test_files: set[str] | None = None,
                test_dirs: set[str] | None = None) -> bool:
    if test_files is not None and test_dirs is not None:
        return target in test_files or target.rstrip("/") in test_dirs
    if target in tracked:
        return _is_test(stack, target)
    prefix = target.rstrip("/") + "/"
    return any(p.startswith(prefix) and _is_test(stack, p) for p in tracked)


def _fill(template: str, caps: dict[str, str]) -> str:
    out = template
    for name, value in caps.items():
        out = out.replace("{" + name + "}", value)
    return out


def _pinned(stacks: list[dict], changed: set[str]) -> dict[str, set[str]]:
    """stack name → pinned targets. A subject ending in `/` is a prefix; any
    other is a path or glob. Deleted subjects count (the paths are both
    sides of every change)."""
    out: dict[str, set[str]] = {}
    for stack in stacks:
        for subject, targets in stack["pins"].items():
            if any(path_matches(subject, p) or p == subject for p in changed):
                out.setdefault(stack["name"], set()).update(targets)
    return out


def _local_select(root: Path, stack: dict, paths: list[str]) -> list[str]:
    """The stack's own selector (dependency-based selection, e.g. `vitest
    related`): the stack's paths NUL-separated on stdin, targets on stdout
    (NUL- or newline-separated). Failing to answer is no "nothing selected"."""
    data = "\0".join(paths).encode("utf-8", "surrogateescape")
    try:
        r = run_isolated(stack["select"], cwd=root, input=data, capture_output=True,
                         timeout=SELECT_TIMEOUT_S, env=git_environment())
    except subprocess.TimeoutExpired as exc:
        raise Unjudgeable(f"stack {stack['name']}: the selector did not answer in "
                          f"{SELECT_TIMEOUT_S} s") from exc
    except OSError as exc:
        raise Unjudgeable(f"stack {stack['name']}: the selector cannot start ({exc})") from exc
    if r.returncode != 0:
        raise Unjudgeable(f"stack {stack['name']}: the selector failed ({r.returncode}): "
                          f"{r.stderr.decode(errors='replace').strip()[:300]}")
    text = r.stdout.decode("utf-8", "surrogateescape")
    return [t for t in text.replace("\0", "\n").splitlines() if t.strip()]


def plan(root: Path, cfg: dict, changed: set[str], klass: str,
         owed: frozenset[str] = frozenset(), *,
         tracked: set[str] | None = None) -> list[dict]:
    """Per stack: {name, action (run/skip/full/none/owed), targets, fallbacks, unmapped, pins}.
    An `owed` stack is not selected at all — its own selector may not run on this host."""
    tracked = _tracked(root) if tracked is None else tracked
    tracked_dirs = _dir_ancestors(tracked)
    stacks = cfg["stacks"]
    pins = _pinned(stacks, changed)
    by_stack: dict[str, list[str]] = {}
    for p in sorted(changed):
        owner = _stack_of(stacks, p)
        if owner is not None:
            by_stack.setdefault(owner["name"], []).append(p)
    result = []
    for stack in stacks:
        if stack["name"] in owed:
            result.append({"name": stack["name"], "action": "owed", "targets": [], "fallbacks": [],
                           "unmapped": [], "pins": [], "missing_pins": []})
            continue
        mine = by_stack.get(stack["name"], [])
        need_test_dirs = bool(mine and (stack["map"] or not stack.get("include_docs")))
        test_files = {p for p in tracked if _is_test(stack, p)} if need_test_dirs else set()
        test_dirs = _dir_ancestors(test_files) if test_files else set()
        stack_roots = {
            g.split("*", 1)[0].rstrip("/")
            for g in stack["paths"]
            if g.split("*", 1)[0].rstrip("/")
        }
        # Direct parent dirs of tracked tests (excluding stack roots like `frontend` so
        # `frontend/README.md` or `frontend/docs/guide.md` is not treated as a test fixture)
        prose_test_dirs = {p.rsplit("/", 1)[0] for p in test_files if "/" in p} - stack_roots
        targets: list[str] = []
        fallbacks: list[str] = []
        unmapped: list[str] = []
        select_paths: list[str] = []
        for path in mine:
            if _is_test(stack, path):
                if path not in tracked:
                    continue  # a deleted test has nothing left to run
                targets.append(path)
                select_paths.append(path)
                continue
            # a deleted source still maps: the tests that imported it must
            # show they no longer need it
            for entry in stack["map"]:
                caps = path_captures(entry["from"], path)
                if caps is None:
                    continue
                chain = [_fill(t, caps) for t in entry["to"]]
                found = next((t for t in chain if _holds_test(
                    stack, t, tracked, test_files=test_files, test_dirs=test_dirs)), None)
                if found:
                    targets.append(found)
                    select_paths.append(path)
                    if found != chain[0]:
                        fallbacks.append(f"{path} → {found} (no tests in {chain[0]})")
                    break
            else:
                # Prose docs inside a stack (`frontend/README.md`, `backend/docs/api.md`)
                # do not escalate `unmapped="full"` unless `include_docs: true`, pinned, or
                # living inside a test/fixture directory.
                parent_dir = path.rsplit("/", 1)[0] if "/" in path else ""
                in_test_dir = bool(parent_dir) and any(
                    parent_dir == d or parent_dir.startswith(d + "/") for d in prose_test_dirs
                )
                if _is_prose_doc(path) and not stack.get("include_docs") and not in_test_dir:
                    continue
                unmapped.append(path)
                select_paths.append(path)
        selected = _local_select(root, stack, select_paths) if (stack["select"] and select_paths) else []
        targets += selected
        pinned = sorted(pins.get(stack["name"], set()))
        targets = _dedupe([*targets, *(t for t in pinned
                                       if t in tracked or t.rstrip("/") in tracked_dirs)])
        missing_pins = [t for t in pinned if t not in targets and not any(
            t.startswith(d.rstrip("/") + "/") for d in targets)]
        if klass == "merge":
            action = "full"
        elif unmapped and not selected and stack["unmapped"] == "full":
            # P4.1 (v2.105 B5): a selector returning targets runs them instead of escalating
            # to `full`, while an empty selector result stays fail-closed under `unmapped="full"`.
            action = "full"
        elif targets:
            action = "run"
        else:
            action = "none"
        result.append({"name": stack["name"], "action": action, "targets": targets,
                       "fallbacks": fallbacks, "unmapped": unmapped, "pins": pinned,
                       "missing_pins": missing_pins, "selector": bool(stack["select"])})
    return result


def _dedupe(targets: list[str]) -> list[str]:
    """Each target once; a file a selected directory holds is dropped."""
    uniq = sorted(set(targets))
    dirs = [t.rstrip("/") + "/" for t in uniq if not Path(t).suffix]
    return [t for t in uniq if not any(t != d.rstrip("/") and t.startswith(d) for d in dirs)]


def _argv(stack: dict, targets: list[str]) -> list[str]:
    cwd = stack["cwd"]
    rel = []
    for t in targets:
        r = t if cwd == "." else (t[len(cwd) + 1:] if t.startswith(cwd + "/") else str(
            Path(*([".."] * len(Path(cwd).parts))) / t))
        rel.append("./" + r if r.startswith("-") else r)
    out: list[str] = []
    for arg in stack["runner"]:
        out += rel if arg == "{paths}" else [arg]
    return out


def push_evidence(cfg: dict, root: Path | None = None) -> str | None:
    """What a `push` certificate certifies: the stack configuration, serialised
    stably — a changed map or runner certifies nothing old. With `root`, plus the
    remote lane host (`certificate.lane_suffix`, #490 A1); None when that host is
    unknown — then nothing is certified and nothing is found."""
    stacks = json.dumps(cfg["stacks"], sort_keys=True)
    if root is None:
        return stacks
    lanes = certificate.lane_suffix(root)
    return None if lanes is None else stacks + lanes


def _preflight_problem(root: Path, cfg: dict) -> str | None:
    """Why the configured environment check failed, or None (green or none)."""
    argv, timeout = cfg["preflight"], cfg["preflight_timeout"]
    if not argv:
        return None
    print(f"test_select: $ {shlex.join(argv)}   # preflight", flush=True)
    try:
        rc = run_isolated(argv, cwd=root, timeout=timeout, env=git_environment()).returncode
    except subprocess.TimeoutExpired:
        return f"the preflight did not finish in {timeout:g} s"
    except OSError as exc:
        return f"the preflight cannot start ({exc})"
    return f"the preflight exited {rc}" if rc else None


def _stack_preflight(root: Path, cfg: dict, stack: dict) -> int | str:
    """The exit of the stack's own preflight, or why it could not run."""
    argv, timeout = stack["preflight"], cfg["preflight_timeout"]
    print(f"test_select: $ {shlex.join(argv)}   # preflight of {stack['name']}", flush=True)
    try:
        return run_isolated(argv, cwd=root, timeout=timeout, env=git_environment()).returncode
    except subprocess.TimeoutExpired:
        return f"the preflight of {stack['name']} did not finish in {timeout:g} s"
    except OSError as exc:
        return f"the preflight of {stack['name']} cannot start ({exc})"


def _not_deferrable(root: Path, stack: dict, changed: set[str]) -> str | None:
    """Why this branch may not defer the stack, or None. Only a host check the
    integration branch already has, unchanged here, may say "not on this host":
    a branch never declares its own stack unsuited (`inert` is read the same way)."""
    try:
        from check_review import integration_ref  # noqa: PLC0415

        ref = integration_ref(root)
    except GitReadError as exc:
        return f"the integration branch cannot be read ({exc})"
    if not ref:
        return "there is no integration branch to read the host check from"
    base = testing_config.config_at(root, ref)
    there = next((s for s in (base or {}).get("stacks", []) if s["name"] == stack["name"]), None)
    if not there or there.get("preflight") != stack["preflight"]:
        return "its preflight is not on the integration branch as it is here"
    top = root.resolve()
    compared = 0
    for arg in stack["preflight"]:
        if arg in changed:  # lexically, before any resolving: a symlink swap is a change
            return f"this branch changes its host check ({arg})"
        here = root / arg
        if Path(arg).is_absolute():
            if top in Path(arg).resolve().parents:
                return f"its host check {arg} is an absolute path into the repository — name it relative"
            continue  # an interpreter or a system tool is no host check of the repository's
        if not (here.is_file() or here.is_symlink()):
            continue
        if here.is_symlink() or top not in here.resolve().parents:
            return f"its host check {arg} leaves the repository (a symlink)"
        shown = _git_bytes(root, "show", f"{ref}:{arg}")
        if shown is None or shown != here.read_bytes():
            return (f"its host check {arg} differs from the integration branch's — rebase onto it "
                    f"if main changed the check")
        compared += 1
    if not compared:
        # `sh -c "…"`, `-m module` or a directory: nothing to compare, so nothing proves
        # the check is the integration branch's
        return ("its preflight names no host-check file of the repository as its own argument "
                "(not inside `sh -c`, not `-m`) — only a compared file may say \"not on this host\"")
    return None


def merge_environment_problem(root: Path, cfg: dict) -> str | None:
    """What stops a merge-class run here: the global preflight, then every stack's
    own — a merge runs every stack, so any non-zero exit (3 included) is the host's."""
    problem = _preflight_problem(root, cfg)
    if problem:
        return problem
    for stack in (s for s in cfg["stacks"] if s.get("preflight")):
        rc = _stack_preflight(root, cfg, stack)
        if rc:
            return rc if isinstance(rc, str) else f"the preflight of {stack['name']} exited {rc}"
    return None


def _stacks_with_work(root: Path, cfg: dict, changed: set[str], *,
                      tracked: set[str] | None = None) -> tuple[list[dict], list[dict], frozenset[str]]:
    """The stacks this change gives work — their host check runs only then (v2.65 D3).
    A stack with its own selector counts when the change touches it: the selector
    itself may need the host, so it never runs before the check. Also returns the
    preview plan and `with_select` so `run()` avoids recomputing `plan()` when nothing
    was deferred or skipped for a selector."""
    with_select = frozenset(s["name"] for s in cfg["stacks"] if s["select"])
    preview_steps = plan(root, cfg, changed, "branch", with_select, tracked=tracked)
    preview = {st["name"]: st["action"] for st in preview_steps}
    pins = _pinned(cfg["stacks"], changed)
    checked = [s for s in cfg["stacks"]
               if (s["name"] in with_select and (s["name"] in pins or any(
                   _stack_of(cfg["stacks"], p) is s for p in changed)))
               or preview.get(s["name"]) in ("run", "full")]
    return checked, preview_steps, with_select


def _report(steps: list[dict]) -> None:
    for s in steps:
        for note in s["fallbacks"]:
            print(f"test_select: {s['name']}: fallback {note}")
        if s["unmapped"]:
            shown = ", ".join(s["unmapped"][:5]) + (" …" if len(s["unmapped"]) > 5 else "")
            if s["action"] == "full":
                what = "the stack's full command runs"
            elif s.get("selector"):
                # a stack that selects through `select` needs no map entry (v2.94: the
                # message read as "skipped" for every source file such a stack has)
                what = "the stack's select command chose its targets"
            else:
                what = "skipped here — the train's full suite runs them"
            print(f"test_select: {s['name']}: no map reaches {shown}; {what}")
        for pin in s["missing_pins"]:
            print(f"test_select: {s['name']}: pinned target {pin} does not exist (`test_select.py check`)")


def merge_certificate_evidence(root: Path, cfg: dict) -> str | None:
    """The evidence a merge certificate of this configuration must carry now."""
    return certificate.merge_evidence(root, cfg["merge_suite"], cfg.get("merge_scope"))


def run(root: Path, cfg: dict, changed: set[str], klass: str, *, certify: bool,
        owed: list[str] | None = None, tree: str | None = None, hits: list[str] | None = None) -> int:
    """`owed`, when given, receives the stacks this branch push left to the gate host;
    `hits`, when given, the kind of the certificate that spared the run (no test ran)."""
    import lane  # noqa: PLC0415 — fcntl only where tests run

    # P4.1 (v2.105 M3): check local certificate before running stack preflights — a merge
    # certificate is only written locally by `train.py`/`finish.py` after every stack's
    # preflight passed (`merge_environment_problem`), so #373 holds without duplicating
    # stack preflights on `train --push`. On `branch`, check the `push` cert lazily before
    # invoking `merge_scope` for a fallback `merge` certificate.
    hit = None
    if klass == "merge":
        wanted = merge_certificate_evidence(root, cfg) if cfg["merge_suite"] else None
        if wanted:
            hit = certificate.find(root, ("merge",), {"merge": wanted}, tree=tree)
    else:
        pushed = push_evidence(cfg, root)
        hit = certificate.find(root, ("push",), {"push": pushed}, tree=tree) if pushed else None
        if hit is None and cfg["merge_suite"]:
            wanted = merge_certificate_evidence(root, cfg)
            if wanted:
                hit = certificate.find(root, ("merge",), {"merge": wanted}, tree=tree)
    if hit:
        print(f"test_select: {certificate.describe(hit)} — no tests run")
        if hits is not None:
            hits.append(hit.get("kind", "certificate"))
        return 0
    if klass == "merge":
        for stack in (s for s in cfg["stacks"] if s.get("preflight")):
            rc = _stack_preflight(root, cfg, stack)
            if rc:
                why = rc if isinstance(rc, str) else f"the preflight of {stack['name']} exited {rc}"
                print(f"test_select: environment — {why}; a merge runs every stack, so this host "
                      f"cannot merge (fix it, or merge on the gate host)", file=sys.stderr)
                return EX_CANNOT_JUDGE
    before = None
    if certify:
        problem = certificate.clean_tree_problem(root) or certificate.env_problem(cfg["certificate_env"])
        before = (tree or certificate.evidence_tree(root)) if not problem else None
        if problem:
            print(f"test_select: no certificate will be written — {problem}")
    # a stack's own host check runs before its selection: its selector may not run here
    deferred: list[str] = []
    tracked: set[str] | None = None
    preview_steps: list[dict] | None = None
    with_select: frozenset[str] = frozenset()
    if klass != "merge" and any(s.get("preflight") for s in cfg["stacks"]):
        tracked = _tracked(root)
        checked, preview_steps, with_select = _stacks_with_work(root, cfg, changed, tracked=tracked)
    else:
        checked = []
    for stack in (s for s in checked if s.get("preflight")):
        rc = _stack_preflight(root, cfg, stack)
        if rc == 0:
            continue
        if isinstance(rc, str):
            print(f"test_select: environment — {rc}; no test ran (fix the host)", file=sys.stderr)
            return EX_CANNOT_JUDGE
        why = _not_deferrable(root, stack, changed) if rc == HOST_UNSUITED else None
        if rc != HOST_UNSUITED or why:
            print(f"test_select: environment — the preflight of {stack['name']} exited {rc}"
                  + (f", and it cannot be deferred: {why}" if why else "")
                  + "; no test ran (fix the host)", file=sys.stderr)
            return EX_CANNOT_JUDGE
        deferred.append(stack["name"])
    if owed is not None:
        owed[:] = deferred
    # a merge push runs its whole suite: no selection, no local selector
    if klass == "merge":
        steps = []
    elif preview_steps is not None and not deferred and not with_select:
        steps = preview_steps
    else:
        steps = plan(root, cfg, changed, klass, frozenset(deferred), tracked=tracked)
    _report(steps)
    work: list[tuple[list[str], str, float, str, str | None]] = []  # argv, cwd, timeout, label, stack
    if klass == "merge":
        if cfg["merge_suite"]:
            work.append((["sh", "-c", cfg["merge_suite"]], ".", max(s["timeout"] for s in cfg["stacks"])
                         if cfg["stacks"] else 3600.0, "merge_suite", None))
        else:
            for stack in cfg["stacks"]:
                if stack["full"] is None:
                    print(f"test_select: stack {stack['name']} has no `full` command and there is no "
                          f"`merge_suite` — a merge push cannot be tested; configure one", file=sys.stderr)
                    return 2
                work.append((stack["full"], stack["cwd"], stack["timeout"], f"{stack['name']} full", stack["name"]))
    else:
        by_name = {s["name"]: s for s in cfg["stacks"]}
        for step in steps:
            stack = by_name[step["name"]]
            if step["action"] == "full":
                work.append((stack["full"], stack["cwd"], stack["timeout"], f"{stack['name']} full", stack["name"]))
            elif step["action"] == "run":
                work.append((_argv(stack, step["targets"]), stack["cwd"], stack["timeout"],
                             f"{stack['name']} selected", stack["name"]))
    for name in deferred:
        # never a silent pass: named here, no certificate, no stamp (pre_push)
        print(f"test_select: owed on the gate host — {name} (this host cannot run it; the train runs it)")
    if not work:
        print("test_select: nothing to test for this change" if not deferred
              else "test_select: nothing else to test here")
        return _certify(root, cfg, certify and not deferred, before)
    # a run under `make -n` proves nothing: make exits 0 having run no recipe, and the
    # push was accepted on it (#265). Other altering flags and variables (a `make X=1`
    # wrapper) still run the tests — they only deny the certificate, as before
    problem = certificate.noop_problem()
    if problem:
        print(f"test_select: environment — {problem}; no test ran — unset it and push again",
              file=sys.stderr)
        return EX_CANNOT_JUDGE
    name = "full" if klass == "merge" else "scoped"
    started = time.monotonic()
    # what the run starts from, read before any step (M1): the tree a heal must end on and
    # the lane host a certificate must still name (A2)
    start_tree = before or certificate.evidence_tree(root)
    before_suffix = certificate.lane_suffix(root)
    try:
        settings = lane.config(root)
        hold = lane.hold(name, label=f"tests {klass}", settings=settings) \
            if testing_config.lane_script(root) == root / "scripts/process/lane.py" else _no_hold()
        with hold:
            problem = _preflight_problem(root, cfg)
            if problem:
                print(f"test_select: environment — {problem}; no test ran, nothing certified "
                      f"(fix the host, not the tests)", file=sys.stderr)
                return EX_CANNOT_JUDGE
            healed = _run_work(root, cfg, work, klass=klass, certify=certify, before=start_tree)
            if isinstance(healed, int):
                return healed
    except lane.LaneBusy as busy:
        lane.give_up(name, str(busy), settings=settings)  # this run stops: it gave up the lane
        print(lane.tempfail_message(busy, settings["lanes"][name]["wait"]), file=sys.stderr)
        return EX_TEMPFAIL
    print(f"test_select: green in {int(time.monotonic() - started)} s"
          + (f" — owed on the gate host: {', '.join(deferred)}" if deferred else ""))
    return _certify(root, cfg, certify and not deferred, before, klass=klass, healed=healed,
                    before_suffix=before_suffix)


def _run_work(root: Path, cfg: dict, work: list, *, klass: str, certify: bool,
              before: str | None):
    """The steps under one retry rule (#490, `flakes.py`): every step — the
    `merge_suite`, or each stack step in order — through `flakes.certifying_run`: its
    own abort marker, `test_workers`, a memory kill repeated once (then 75), and for a
    stack opted in with `red_ids` (`"narrow": true`) the narrowed re-run of that step,
    the failed tests counted against one budget for the whole run. `before` is the tree
    read before the first step. Returns an exit code (stop) or the combined `RunResult`
    of a green run."""
    red_ids = cfg.get("red_ids") or []
    host_lanes = frozenset(certificate._remote_lanes(root) or ())
    retried: list[str] = []
    pending: list[dict] = []
    texts: list[str] = []
    complete = True
    for argv, cwd, timeout, label, stack in work:
        print(f"test_select: $ {shlex.join(argv)}   # {label}", flush=True)
        try:
            result = flakes.certifying_run(root, argv, env=git_environment(), red_ids=red_ids, run="test_select",
                                           before_tree=before, workers=cfg.get("test_workers"), certify=certify,
                                           host_lanes=host_lanes, timeout=timeout, cwd=root / cwd,
                                           unit=("stack", stack) if stack else None,
                                           budget=flakes.RETRY_MAX_IDS - len(retried), record_heal=False)
        except RuntimeError as exc:  # the command cannot start
            print(f"test_select: {label} cannot start ({exc}) — red", file=sys.stderr)
            return 1
        if result.state == "aborted":
            print(f"test_select: {result.reason} — nothing certified", file=sys.stderr)
            return EX_TEMPFAIL
        if result.state != "green":
            print(f"test_select: red — {label}", file=sys.stderr)
            return 1
        retried.extend(result.retried)
        pending.extend(result.pending)
        complete = complete and result.complete
        if result.retried:
            texts.append(f"# {label}\n{result.first_text}")
    first_log = first_log_error = None
    if retried:
        # N-M2: the ledger and the first runs' log only once every step is green ("records last")
        if not flakes.record(root, pending):
            print("test_select: red — healed, but the flake ledger cannot be written", file=sys.stderr)
            return 1
        for tid in retried:
            print(f"flakes: {tid} — {flakes.FLAKY_SAYS}")
        if certify:
            first_log, first_log_error = certificate.store_log(root, f"test_select-{flakes.new_attempt()}", "\n".join(texts))
    return flakes.RunResult("green", "healed" if retried else "exit 0", tuple(retried), first_log, first_log_error,
                            complete=complete)


class _no_hold:
    """A project that still has its own `scripts/lane.py`: its commands hold
    their lanes themselves — the frame must not take the same lock first."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _certify(root: Path, cfg: dict, certify: bool, before: str | None, *, klass: str = "branch",
             healed=None, before_suffix=certificate._UNSET) -> int:
    extra: dict = {} if before_suffix is certificate._UNSET else {"before_suffix": before_suffix}
    if healed is not None and healed.retried:
        extra.update({"retried": list(healed.retried), "first_log": healed.first_log,
                      "first_log_error": healed.first_log_error})
    if healed is not None and not healed.complete:
        print("test_select: no certificate — a marker of an earlier run could not be removed")
        return 0
    if certify and before:
        if klass == "merge":
            if not cfg["merge_suite"]:
                return 0
            ev = certificate.run_evidence(root, cfg["merge_suite"], cfg.get("merge_scope"))
            if ev is None:
                print("test_select: no merge certificate — the scope of the run is unknown")
                return 0
            ok, why = certificate.write(root, "merge", ev, before_tree=before,
                                        writer="test_select --class merge --certify",
                                        env_names=cfg["certificate_env"], **extra)
            print(f"test_select: {'merge certificate written' if ok else 'no merge certificate — ' + why}")
            return 0
        pushed = push_evidence(cfg, root)
        if pushed is None:
            print("test_select: no certificate — the lane host is unknown")
            return 0
        ok, why = certificate.write(root, "push", pushed, before_tree=before,
                                    writer="test_select --certify", env_names=cfg["certificate_env"], **extra)
        print(f"test_select: {'push certificate written' if ok else 'no certificate — ' + why}")
    return 0


def check(root: Path, cfg: dict) -> list[str]:
    """Stale data: a pin target or subject, or a map target's fixed part, that
    no tracked path carries any more."""
    tracked = _tracked(root)
    findings = []

    def exists(path: str) -> bool:
        if path in tracked:
            return True
        prefix = path.rstrip("/") + "/"
        return any(p.startswith(prefix) for p in tracked)

    for stack in cfg["stacks"]:
        for subject, targets in stack["pins"].items():
            if not (exists(subject) or any(path_matches(subject, p) for p in tracked)):
                findings.append(f"{stack['name']}: pin subject {subject} names no tracked path")
            findings += [f"{stack['name']}: pin target {t} (for {subject}) does not exist"
                         for t in targets if not exists(t)]
        for i, entry in enumerate(stack["map"]):
            fixed = [t.split("{", 1)[0] for t in entry["to"]]
            if not any(exists(f.rstrip("/")) for f in fixed if f.strip("/")):
                findings.append(f"{stack['name']}: map[{i}] targets {', '.join(entry['to'])} "
                                f"reach no tracked path")
    return findings


def touched_stacks(root: Path, cfg: dict, changed: set[str]) -> list[str]:
    """Sorted stack names that have work for `changed` — ready to plug into `merge_scope`."""
    steps = plan(root, cfg, changed, "branch")
    return sorted(s["name"] for s in steps if s["action"] in ("run", "full", "owed") or s["unmapped"])


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="test_select.py", description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--base", default=None, help="the fork point (default: from the integration branch)")
        sp.add_argument("--class", dest="klass", choices=("branch", "merge"), default="branch")
        if name == "plan":
            sp.add_argument("--json", action="store_true")
        else:
            sp.add_argument("--certify", action="store_true", help="write the certificate after green")
    sc = sub.add_parser("scope", help="print sorted stack names touched since --base (for merge_scope)")
    sc.add_argument("--base", default=None, help="the fork point (default: from the integration branch)")
    sub.add_parser("check")
    args = p.parse_args(argv)
    try:
        root = repo_root()
        cfg = testing_config.load(root)
        if cfg is None:
            if args.command != "scope":
                print("test_select: no test configuration (docs/process/testing.local.json) — nothing selected")
            return 0
        if args.command == "check":
            findings = check(root, cfg)
            for f in findings:
                print(f"test_select: stale — {f}", file=sys.stderr)
            return 1 if findings else 0
        if args.command == "scope":
            changed = changed_paths(root, args.base)
            names = touched_stacks(root, cfg, changed)
            if names:
                print(" ".join(names))
            return 0
        changed = set() if args.klass == "merge" and args.command == "run" else changed_paths(root, args.base)
        if args.command == "plan":
            steps = plan(root, cfg, changed, args.klass)
            if args.json:
                print(json.dumps({"changed": sorted(changed), "stacks": steps}, indent=2))
            else:
                _report(steps)
                for s in steps:
                    print(f"{s['name']}: {s['action']}" + (f" — {' '.join(s['targets'])}" if s["targets"] else ""))
            return 0
        return run(root, cfg, changed, args.klass, certify=args.certify)
    except (testing_config.ConfigError, Unjudgeable) as exc:
        print(f"test_select: {exc} — nothing run", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
