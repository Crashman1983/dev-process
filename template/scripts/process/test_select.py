#!/usr/bin/env python3
"""Which tests a change needs — from data, the same answer for every caller
(`docs/process/testing.md`, "One test path").

    test_select.py plan  [--base REF] [--class branch|merge] [--json]
    test_select.py run   [--base REF] [--class branch|merge] [--certify]
    test_select.py check
    test_select.py exec --stack NAME [--all WORD]… [--escape regex] -- ARGV-with-{paths}
    test_select.py nightly [--ref REF] [--status]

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

Opted in with `train_select` (v2.120 S, #378), the train runs only the tests
the combined diff reaches (`train_selection`) while a green full run of the
same suite is on record (`nightly`, `record_full_run`); a stage recipe narrows
itself with `exec`. Every doubt runs the full suite.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import math
import os
import posixpath
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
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
    """Each target once, a folder without its trailing slash; a file a selected
    directory holds is dropped."""
    uniq = sorted({t.rstrip("/") for t in targets if t.rstrip("/")})
    dirs = [t + "/" for t in uniq if not Path(t).suffix]
    return [t for t in uniq if not any(t.startswith(d) for d in dirs)]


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
        owed: list[str] | None = None, tree: str | None = None, hits: list[str] | None = None,
        lookup: bool = True, certified: list[str] | None = None, timeout: float | None = None) -> int:
    """`owed`, when given, receives the stacks this branch push left to the gate host;
    `hits`, when given, the kind of the certificate that spared the run (no test ran):
    `merge-select` for the train's selection certificate (v2.120 S). `lookup=False`
    runs although a certificate exists (the nightly); `certified` receives the evidence
    of the merge certificate this run wrote; `timeout` bounds the `merge_suite`."""
    import lane  # noqa: PLC0415 — fcntl only where tests run

    # P4.1 (v2.105 M3): check local certificate before running stack preflights — a merge
    # certificate is only written locally by `train.py`/`finish.py` after every stack's
    # preflight passed (`merge_environment_problem`), so #373 holds without duplicating
    # stack preflights on `train --push`. On `branch`, check the `push` cert lazily before
    # invoking `merge_scope` for a fallback `merge` certificate.
    hit = None
    if not lookup:
        pass
    elif klass == "merge":
        wanted = merge_certificate_evidence(root, cfg) if cfg["merge_suite"] else None
        if wanted:
            hit = certificate.find(root, ("merge",), {"merge": wanted}, tree=tree)
        if hit is None and not certify and "train_select" in cfg and cfg["merge_suite"]:
            # the train's push (v2.120 S): its selection certificate, never the reverse
            hit = _selection_hit(root, cfg, tree)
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
            limit = timeout if timeout is not None else (max(s["timeout"] for s in cfg["stacks"])
                                                         if cfg["stacks"] else 3600.0)
            work.append((["sh", "-c", cfg["merge_suite"]], ".", limit, "merge_suite", None))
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
                    before_suffix=before_suffix, certified=certified)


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
            # a selection reaches a suite only from the train (`extra`), never by a leak
            env = {k: v for k, v in git_environment().items() if k != certificate.SELECT_ENV}
            result = flakes.certifying_run(root, argv, env=env, red_ids=red_ids, run="test_select",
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
             healed=None, before_suffix=certificate._UNSET, certified: list[str] | None = None) -> int:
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
            if ok and certified is not None:
                certified.append(ev)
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


# --- v2.120 S (#378): selection in the train under a fresh green full run ----------------

SELECT_MAX_BYTES = 24 * 1024  # the encoded value; a lane packs it into one ssh argv word
FUTURE_SKEW_S = 300.0
NIGHTLY_DIR = "process-nightly"
NIGHTLY_WRITER = "test_select nightly"
VERDICTS = ("green", "red", "unjudged", "running")


def encode_selection(tree: str, selected: dict) -> str:
    """`v1.` + base64url of the canonical JSON: no `/` in the value, so a remote lane's
    path check never reads a target such as `[id]/+page.test.ts` as a host path."""
    raw = json.dumps({"v": 1, "tree": tree, "stacks": selected}, sort_keys=True, separators=(",", ":"))
    return "v1." + base64.urlsafe_b64encode(raw.encode("utf-8", "surrogateescape")).decode("ascii")


def decode_selection(value: str) -> dict:
    """The selection a train passed, validated; ValueError says why it is not one."""
    if not value.startswith("v1."):
        raise ValueError("not a v1 selection")
    try:
        data = json.loads(base64.urlsafe_b64decode(value[3:].encode("ascii")).decode("utf-8", "surrogateescape"))
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise ValueError(f"cannot decode it ({exc})") from exc
    if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != 1:
        raise ValueError("unknown version")
    tree = data.get("tree")
    if not isinstance(tree, str) or not tree:
        raise ValueError("no tree")
    stacks = data.get("stacks")
    if not isinstance(stacks, dict):
        raise ValueError("no stacks")
    for name, val in stacks.items():
        if val == "full":
            continue
        if not isinstance(val, list) or not all(isinstance(x, str) and x for x in val):
            raise ValueError(f"stack {name}: neither targets nor \"full\"")
        for x in val:
            if x.startswith("/") or ".." in x.split("/"):
                raise ValueError(f"stack {name}: target {x} leaves the checkout")
            if "\x00" in x or "\\" in x:
                raise ValueError(f"stack {name}: target {x!r} is no repository path")
    return data


def _policy(cfg: dict) -> dict:
    return {"stacks": cfg["stacks"], "train_select": cfg.get("train_select")}


def _present(target: str, tracked: set[str], dirs: set[str]) -> bool:
    return target in tracked or target.rstrip("/") in dirs


@dataclass(frozen=True)
class Selection:
    """What a train's combined tree runs: every stack → sorted targets or "full"."""
    selected: dict
    env: dict
    evidence: str | None  # reader form; None: no memo, no lookup, no certificate
    policy: dict
    reason: str
    tree: str = ""

    def certify_evidence(self, run_evidence: str | None) -> str | None:
        """The writer form: the run's own evidence plus the same `select=` line."""
        return certificate.selection_evidence(run_evidence, self.selected, self.policy)

    def rebind(self, wt: Path, cfg: dict) -> Selection:
        """The same targets on another tree (a base check, a bisect probe): a target not
        present there is dropped, "full" stays. A rebound run never certifies."""
        tracked = _tracked(wt)
        dirs = _dir_ancestors(tracked)
        selected = {name: v if v == "full" else [t for t in v if _present(t, tracked, dirs)]
                    for name, v in self.selected.items()}
        tree = certificate.evidence_tree(wt) or ""
        evidence = (certificate.selection_evidence(merge_certificate_evidence(wt, cfg), selected, self.policy)
                    if tree else None)
        return replace(self, selected=selected, tree=tree, evidence=evidence,
                       env={certificate.SELECT_ENV: encode_selection(tree, selected)} if tree else {},
                       reason=f"rebound: {self.reason}")


# files a runner loads beside the tests and never collects as tests: whatever
# `tests` glob matches them, a change to one runs its stack full
HELPER_NAMES = frozenset({"conftest.py", "__init__.py"})


def _helper(path: str) -> bool:
    return posixpath.basename(path) in HELPER_NAMES


def _test_file_pattern(glob: str) -> bool:
    """A `tests` pattern that names test files the runner collects (`test_*.py`,
    `*.test.ts`), not a folder of tests and helpers (`tests/app/`, `tests/**/*.py`).
    Conservative: a literal extension, and one wildcard end with a word boundary to
    the literal; anything else is no test-file pattern and its stack runs full."""
    if glob.endswith("/"):
        return False
    last = glob.rsplit("/", 1)[-1]
    if "." not in last.lstrip("."):
        return False  # `test_*` names data files too: a test file has a literal extension
    stem, ext = last.rsplit(".", 1)
    if any(c in ext for c in "*?["):
        return False  # `*.test.*` matches `b.test.ts.snap`
    core = re.sub(r"\{[^}]*\}|\[[^\]]*\]", "", stem)
    lit = core.strip("*?")
    if not lit or "*" in lit or "?" in lit:
        return False  # `[!_]*`, `{name}`, `*`: nothing literal left; a wildcard inside: no judgement
    lead, trail = core[:1] in ("*", "?"), core[-1:] in ("*", "?")
    if lead and trail:
        return False  # `*test*` matches testutils.py
    # a word boundary between the literal and the wildcard: `test_*`, `*_test`,
    # `*.test`, `*-test`, `*Test`; never `test*` or `*test` (testutils.py, contest.py)
    if lead and not (lit[0] in "_.-" or lit[0].isupper()):
        return False
    if trail and lit[-1] not in "_.-":
        return False
    return True


def _owners(stacks: list[dict], path: str) -> list[str]:
    return [s["name"] for s in stacks
            if any(path_matches(p, path) for p in s["paths"])
            and not any(path_matches(ex, path) for ex in s.get("exclude", ()))]


def _argv_files(words: list[str] | None, cwd: str, tracked: set[str]) -> set[str]:
    out = set()
    for w in words or ():
        if w.startswith("-") or w.startswith("/"):
            continue
        rel = posixpath.normpath(posixpath.join(cwd, w)) if cwd not in ("", ".") else posixpath.normpath(w)
        if rel in tracked:
            out.add(rel)
    return out


def _train_triggers(cfg: dict, changed: set[str], tracked: set[str]) -> str | None:
    """Why this diff runs the whole suite (D-S point 4, 4b), or None. Rule 4b asks
    the tree (`tracked`); a guarded file is also one the diff deletes (`changed`)."""
    stacks = cfg["stacks"]
    known = tracked | changed
    guarded: dict[str, str] = {}
    for s in stacks:
        if s["select"]:
            if not _argv_files(s["select"], ".", tracked):
                return f"stack {s['name']}: its select command names no repository file as its own word"
            guarded.update({f: f"the selector of {s['name']}" for f in _argv_files(s["select"], ".", known)})
        guarded.update({f: f"the runner of {s['name']}" for f in _argv_files(s["runner"], s["cwd"], known)})
    if cfg.get("merge_scope"):
        if not _argv_files(cfg["merge_scope"], ".", tracked):
            return "merge_scope names no repository file as its own word"
        guarded.update({f: "merge_scope" for f in _argv_files(cfg["merge_scope"], ".", known)})
    full_paths = cfg["train_select"]["full_paths"]
    for p in sorted(changed):
        if p == testing_config.CONFIG:
            return f"{p} changes the test map"
        if p.startswith("scripts/process/"):
            return f"{p} changes the process gates"
        if p in guarded:
            return f"{p} is {guarded[p]}"
        if any(p == g or path_matches(g, p) for g in full_paths):
            return f"{p} is in train_select.full_paths"
        owners = _owners(stacks, p)
        if not owners:
            return f"{p} is in no stack"
        if len(owners) > 1:
            return f"{p} is in more than one stack ({', '.join(owners)})"
    return None


def _train_plan(wt: Path, cfg: dict, changed: set[str], nonquiet: set[str], tracked: set[str],
                say: Callable[[str], None]) -> dict:
    """stack → sorted targets or "full". Any path the map cannot assign makes its stack
    full whatever a selector says; only a collected test file is a target; a selector
    is asked only for a stack that is not full already (two passes, `plan()` unchanged)."""
    stacks = cfg["stacks"]
    dirs = _dir_ancestors(tracked)
    full: set[str] = set()
    if any(posixpath.basename(p) == "conftest.py" for p in changed):
        # a fixture reaches tests in any stack below it, and `tests` is optional:
        # no per-directory reach, no "has tests" filter — every stack runs full
        full.update(s["name"] for s in stacks)
    for p in nonquiet:
        for s in stacks:
            if _owners([s], p) and _is_test(s, p):
                if p not in tracked or _helper(p) or not any(
                        path_matches(g, p) for g in s["tests"] if _test_file_pattern(g)):
                    full.add(s["name"])  # a deleted test path, or a helper beside the tests
    copies = [{**s, "unmapped": "full", "include_docs": True, "select": None,
               "tests": [g for g in s["tests"] if _test_file_pattern(g)]} for s in stacks]
    # a folder holding only helpers holds no test: plan() never sees them as test files
    collected = {p for p in tracked if not _helper(p)}
    steps = {st["name"]: st for st in plan(wt, {**cfg, "stacks": copies}, nonquiet, "branch", tracked=collected)}
    pins = _pinned(stacks, changed)
    out: dict = {}
    for s in stacks:
        name = s["name"]
        st = steps[name]
        pinned = sorted(pins.get(name, set()))
        if name in full or st["unmapped"] or any(not _present(t, tracked, dirs) for t in pinned):
            out[name] = "full"
            continue
        targets = [*st["targets"], *pinned]
        mine = sorted(p for p in nonquiet if _owners([s], p))
        if s["select"] and mine:
            say(f"selection: asking the selector of {name} (timeout {SELECT_TIMEOUT_S} s)")
            answer = _local_select(wt, s, mine)
            if any(not _present(t, tracked, dirs) or _helper(t) for t in answer):
                out[name] = "full"
                continue
            targets += answer
        picked = _dedupe(targets)
        # a stack with changes and nothing to run there is no selection, it is a gap
        out[name] = "full" if mine and not picked else picked
    return out


def _config_problem(wt: Path, cfg: dict) -> str | None:
    """Rule 5a: the launching checkout's test map against the combined tree's."""
    if _git_bytes(wt, "cat-file", "-e", f"HEAD:{testing_config.CONFIG}") is None:
        return "the test map is not committed — commit testing.local.json"
    there = testing_config.config_at(wt, "HEAD")
    if there is None:
        return "cannot read testing.local.json on HEAD"
    if there.get("stacks") != cfg["stacks"] or any(there.get(k) != cfg.get(k)
                                                   for k in testing_config.SELECTION_KEYS):
        return "the train checkout is behind in its test map — fast-forward it"
    return None


def train_selection(root: Path, wt: Path, base: str, cfg: dict, *,
                    log: Callable[[str], None] | None = None) -> Selection | None:
    """The selection of the combined tree `wt` against `base`, or None: the full suite
    (the reason goes to `log`). Never raises for git or a selector: every doubt is full."""
    if "train_select" not in cfg:
        return None
    say = log or (lambda _m: None)
    try:
        sel, why = _train_selection(root, wt, base, cfg, say)
    except (Unjudgeable, GitReadError, OSError) as exc:
        sel, why = None, str(exc)
    if sel is None:
        say(f"selection: off — {why}; the full suite runs")
    else:
        say(f"selection: {sel.reason}")
    return sel


def _train_selection(root: Path, wt: Path, base: str, cfg: dict, say) -> tuple[Selection | None, str]:
    problem, rec = _record_health(root, cfg, wt=wt, base=base)
    if problem:
        return None, problem
    problem = _config_problem(wt, cfg)
    if problem:
        return None, problem
    changed = paths_in_flight(wt, base=base, no_renames=True)
    if changed is None:
        return None, f"git cannot list the changes since {base[:12]}"
    if not changed:
        return None, "the combined diff is empty"
    import quiet  # noqa: PLC0415 — only where a train selects

    classes = quiet.classify(wt, changed)
    nonquiet = {p for p in changed if classes.get(p) not in (quiet.BOOKKEEPING_CLASS, quiet.INERT_CLASS)}
    tracked = _tracked(wt)
    problem = _train_triggers(cfg, nonquiet, tracked)
    if problem:
        return None, problem
    now_ev = merge_certificate_evidence(wt, cfg)  # the one merge_scope run, after 5a and the triggers
    problem = _evidence_problem(cfg, rec, now_ev)
    if problem:
        return None, problem
    selected = _train_plan(wt, cfg, changed, nonquiet, tracked, say)
    values = list(selected.values())
    if all(v == "full" for v in values):
        return None, "every stack needs its full run"
    if all(v == [] for v in values):
        return None, "nothing is selected for a change that is not quiet"
    tree = certificate.evidence_tree(wt)
    if not tree:
        return None, "git cannot name the tree"
    value = encode_selection(tree, selected)
    if len(value) > SELECT_MAX_BYTES:
        return None, f"the selection is {len(value)} bytes encoded (over {SELECT_MAX_BYTES})"
    policy = _policy(cfg)
    evidence = certificate.selection_evidence(now_ev, selected, policy)
    shown = ", ".join(f"{k}: {'full' if v == 'full' else len(v)}" for k, v in sorted(selected.items()))
    return Selection(selected, {certificate.SELECT_ENV: value}, evidence, policy,
                     f"{shown} (targets per stack)", tree), ""


def _selection_hit(root: Path, cfg: dict, tree: str | None) -> dict | None:
    """The hook's lookup of the train's selection certificate, with the same selector
    and evidence function the train wrote it with; it never runs a selection itself."""
    try:
        base = merge_base(root, "HEAD")
    except GitReadError:
        return None
    if not base:
        return None
    sel = train_selection(root, root, base, cfg,
                          log=lambda m: print(f"test_select: {m}", file=sys.stderr, flush=True))
    if sel is None or not sel.evidence:
        return None
    hit = certificate.find(root, ("merge",), {"merge": sel.evidence}, tree=tree)
    return {**hit, "kind": "merge-select"} if hit else None


# --- the full-run record ------------------------------------------------------------------

def _record_dir(root: Path) -> Path | None:
    common = certificate._common(root)
    return None if common is None else common / NIGHTLY_DIR


def read_record(root: Path) -> dict | None:
    d = _record_dir(root)
    if d is None:
        return None
    try:
        rec = json.loads((d / "full.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("result") not in VERDICTS:
        return None
    base = rec.get("baseline")
    if not _fields_ok(rec) or (base is not None and not _fields_ok(base)):
        return None
    return rec


def _finite(x: object) -> bool:
    """A usable time: a finite int or float, never a bool, NaN or infinity."""
    return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)


def _fields_ok(rec: object) -> bool:
    """`head` a commit name or None, `stages` None or names: a hand-edited or torn
    record is no record, never a crash and never a green."""
    if not isinstance(rec, dict):
        return False
    head, stages, ended = rec.get("head"), rec.get("stages"), rec.get("ended")
    return (head is None or isinstance(head, str)) and (ended is None or _finite(ended)) and (
        stages is None or (isinstance(stages, list) and all(isinstance(x, str) for x in stages)))


def _rev(name: object) -> bool:
    return isinstance(name, str) and bool(name) and not name.startswith("-")


def _is_ancestor(root: Path, old: str | None, new: str | None) -> bool:
    return _rev(old) and _rev(new) and _git_bytes(root, "merge-base", "--is-ancestor", old, new) is not None


def _reachable(root: Path, head: str | None) -> bool:
    """Whether an integration ref still contains `head` (False after a reset)."""
    for ref in integration_refs(root):
        if _git_bytes(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is not None \
                and _is_ancestor(root, head, ref):
            return True
    return False


def _baseline(old: dict | None) -> dict | None:
    """The last finished run: a `running` record carries it, a finished one is it."""
    if not old:
        return None
    if old.get("result") == "running":
        base = old.get("baseline")
        return base if isinstance(base, dict) else None
    return {"result": old.get("result"), "head": old.get("head"), "stages": old.get("stages"),
            "ended": old.get("ended")}


def _green_refusal(root: Path, base: dict | None, head: str, stages: list[str] | None,
                   writer: str, cert_time: float) -> str | None:
    if base is None:
        return None
    bhead = base.get("head")
    if not (head == bhead or _is_ancestor(root, bhead, head) or not _reachable(root, bhead)):
        return f"an older run never overwrites a newer record ({str(bhead)[:12]})"
    bended = base.get("ended")
    if base.get("result") != "green" and _finite(bended) and cert_time <= bended:
        return "a certificate older than the last failed full run does not clear it"
    if writer == NIGHTLY_WRITER:
        return None  # it ran the whole suite on the tip; the train's subset check guards
    bstages = base.get("stages")
    if bstages is not None:
        if stages is not None and not set(stages) >= set(bstages):
            return f"a narrower green does not clear stages {' '.join(sorted(set(bstages) - set(stages)))}"
    elif base.get("result") != "green" and stages is not None:
        return "the last full run's stages are unknown — only a nightly clears it"
    return None


def record_full_run(root: Path, tree: str, evidence: str | None, verdict: str, *,
                    head: str | None = None, ref: str | None = None, started: float | None = None,
                    writer: str = NIGHTLY_WRITER, if_running: float | None = None) -> bool:
    """The one writer of the full-run record (D-S6). A non-green verdict is always
    written (it only switches selection off); a green needs its merge certificate, whose
    time becomes `ended`, and passes the baseline of the last finished run: the head
    does not go back, and a train's green covers the stages the baseline names.
    `if_running`: write only over this run's own `running` record (started then), so
    an unjudged end never replaces what another writer recorded meanwhile.
    False (and why on stderr) when refused; OSError when it cannot be written."""
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    import fcntl  # noqa: PLC0415 — POSIX only, like the lanes

    def no(why: str) -> bool:
        print(f"test_select: full-run record not written — {why}", file=sys.stderr)
        return False

    d = _record_dir(root)
    if d is None:
        raise OSError("git cannot name the common dir")
    if head is None:
        out = _git_bytes(root, "rev-parse", "HEAD")
        head = out.decode().strip() if out else None
    if not head:
        raise OSError("git cannot name HEAD")
    stages = None
    if evidence is not None:
        found = certificate.split_scope(evidence)[1]
        stages = sorted(found) if found is not None else None
    d.mkdir(parents=True, exist_ok=True)
    with open(d / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = read_record(root)
        base = _baseline(old)
        if old is None and (d / "full.json").exists():
            base = {"result": "unjudged", "head": None, "stages": None, "ended": None}  # unreadable
        if if_running is not None and not (old and old["result"] == "running" and old.get("started") == if_running):
            return no("another writer recorded since this run started")
        now = time.time()
        rec = {"v": 1, "result": verdict, "ref": ref, "head": head, "tree": tree, "started": started,
               "ended": now, "writer": writer, "evidence": evidence, "stages": stages}
        if verdict == "running":
            rec.update(ended=None, evidence=None, stages=base.get("stages") if base else None, baseline=base)
        elif verdict != "green":
            bhead = base.get("head") if base else None
            if bhead and bhead != head and _is_ancestor(root, head, bhead) and _reachable(root, bhead):
                rec["head"] = bhead  # a red on an older head never lowers the baseline
            old_stages = base.get("stages") if base else None
            if base and base.get("result") != "green" and old_stages is None:
                rec["stages"] = None  # a failed run of unknown stages stays unknown: a partial red never narrows it
            elif stages is not None or old_stages is not None:
                rec["stages"] = sorted(set(stages or ()) | set(old_stages or ()))
            rec["baseline"] = {"result": verdict, "head": rec["head"], "stages": rec["stages"], "ended": now}
        else:
            if evidence is None:
                return no("a green needs the evidence it certified")
            if "\nselect=" in evidence:
                return no("a selected run is no full run")
            cert = certificate.find(root, ("merge",), {"merge": evidence}, tree=tree)
            if cert is None or not _finite(cert.get("time")):
                return no("no merge certificate of this tree under this evidence")
            why = _green_refusal(root, base, head, stages, writer, float(cert["time"]))
            if why:
                return no(why)
            rec["ended"] = float(cert["time"])
            rec["baseline"] = {"result": "green", "head": head, "stages": stages, "ended": rec["ended"]}
        tmp = d / f".full.json.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(rec, sort_keys=True), encoding="utf-8")
        os.replace(tmp, d / "full.json")
    return True


def _max_age_s(cfg: dict) -> float:
    ts = cfg.get("train_select") or {}
    return float(ts.get("max_age_hours", testing_config.DEFAULT_MAX_AGE_HOURS)) * 3600


def _resolve(root: Path, name: str) -> str | None:
    out = _git_bytes(root, "rev-parse", "--verify", "-q", f"{name}^{{commit}}")
    return out.decode().strip() if out else None


def _overtaken_by(root: Path, tip: str) -> str | None:
    """A remote integration ref (`integration_refs`) that holds `tip` as a strict
    ancestor: a stale local branch, a lagging mirror or a frozen legacy branch is no
    tip. Residual: a release merge of `develop` into `origin/main` refuses until
    develop moves on (the trains run full meanwhile)."""
    for name in integration_refs(root):
        there = _resolve(root, f"refs/remotes/{name}")
        if there and there != tip and _is_ancestor(root, tip, there):
            return name
    return None


def _integration_tip(root: Path, ref: str | None = None) -> tuple[str | None, str | None]:
    """(ref, commit) of `ref`, or of the first integration ref that resolves and that
    no remote integration ref has overtaken (a second remote that lags is skipped)."""
    if ref:
        return ref, _resolve(root, ref)
    first: tuple[str | None, str | None] = (None, None)
    for name in integration_refs(root):
        commit = _resolve(root, name)
        if commit is None:
            continue
        if first[1] is None:
            first = (name, commit)
        if _overtaken_by(root, commit) is None:
            return name, commit
    return first


def nightly_problem(root: Path, cfg: dict, *, wt: Path | None = None, base: str | None = None,
                    now: float | None = None) -> str | None:
    """Why the record does not let a train select now, or None. With `wt` (a train's
    combined tree) its suite and stages are compared; without, the record's health
    against today's suite and the integration tip (`nightly --status`)."""
    problem, rec = _record_health(root, cfg, wt=wt, base=base, now=now)
    if problem:
        return problem
    if wt is not None:
        return _evidence_problem(cfg, rec, merge_certificate_evidence(wt, cfg))
    now_suite = certificate.merge_evidence(root, cfg["merge_suite"], None)
    if now_suite is None:
        return "the lane host is unknown (`lane.py doctor`)"
    return _evidence_problem(cfg, rec, now_suite, compare_stages=False)


def _record_health(root: Path, cfg: dict, *, wt: Path | None, base: str | None,
                   now: float | None = None) -> tuple[str | None, dict]:
    """The record alone: green, fresh, an ancestor of `base`, with evidence. It runs
    no merge_scope (the train asks that once, after its cheaper refusals)."""
    if not cfg.get("merge_suite"):
        return "there is no merge_suite", {}
    rec = read_record(root)
    if rec is None:
        return "no full run on record (`test_select.py nightly`)", {}
    if rec["result"] != "green":
        return f"the last full run is {rec['result']}", rec
    now = time.time() if now is None else now
    ended = rec.get("ended")
    if not _finite(ended):
        return "the record has no end time", rec
    if ended > now + FUTURE_SKEW_S:
        return "the record is dated in the future", rec
    if now - ended > _max_age_s(cfg):
        return f"the last green full run is {(now - ended) / 3600:.1f} h old", rec
    if base is None:
        base = _integration_tip(root)[1]
    if not base or not _is_ancestor(wt or root, rec.get("head"), base):
        return "the recorded head is not an ancestor of the integration branch here", rec
    if not isinstance(rec.get("evidence"), str):
        return "the record has no evidence", rec
    return None, rec


def _evidence_problem(cfg: dict, rec: dict, now_ev: str | None, *, compare_stages: bool = True) -> str | None:
    """The record's suite against this tree's: the same suite and lane host, and its
    stages — none for a suite without merge_scope, a superset of this tree's with it."""
    if now_ev is None:
        return "the evidence of this tree is unknown (a lane host, or merge_scope)"
    rec_suite, rec_stages = certificate.split_scope(rec["evidence"])
    now_suite, now_stages = certificate.split_scope(now_ev)
    if rec_suite != now_suite:
        return "the recorded run is of another suite or lane host"
    if not cfg.get("merge_scope"):
        if rec_stages is not None:
            return "the recorded run was scoped to stages, not the full suite"
        return None
    if not rec_stages:
        return "the record names no stage"
    if compare_stages and not (now_stages or set()) <= rec_stages:
        return f"the record lacks stages {' '.join(sorted(set(now_stages or ()) - rec_stages))}"
    return None


def nightly(root: Path, cfg: dict | None, *, ref: str | None, status: bool) -> int:
    """`test_select.py nightly`: the full `merge_suite` on the integration tip, recorded.
    Once the suite has started, only a certified green records green; every other end
    records red or unjudged, which switches selection off."""
    if status:
        if cfg is None:
            print("test_select: nightly — no test configuration", file=sys.stderr)
            return 1
        problem = nightly_problem(root, cfg)
        rec = read_record(root) or {}
        print(f"test_select: nightly record — {rec.get('result', 'none')}, head "
              f"{str(rec.get('head'))[:12]}, writer {rec.get('writer')}")
        if problem:
            print(f"test_select: nightly — {problem}", file=sys.stderr)
            return 1
        print("test_select: nightly — healthy")
        return 0

    def refuse(why: str) -> int:
        print(f"test_select: nightly — {why}; nothing ran, nothing recorded", file=sys.stderr)
        return EX_CANNOT_JUDGE

    if cfg is None:
        return refuse("no test configuration (docs/process/testing.local.json)")
    if not cfg["merge_suite"]:
        return refuse("there is no merge_suite")
    refs = integration_refs(root)
    if ref is not None and ref not in refs:
        return refuse(f"{ref} is no integration ref ({', '.join(refs)})")
    ref, tip = _integration_tip(root, ref)
    head = _git_bytes(root, "rev-parse", "HEAD")
    if tip is None or head is None or head.decode().strip() != tip:
        return refuse(f"HEAD is not the commit of {ref} — run it in a clean checkout of the tip")
    ahead = _overtaken_by(root, tip)
    if ahead:
        # a stale branch is no tip: a green on it would stand for commits it never ran
        return refuse(f"{ahead} is ahead of {ref} — fetch and fast-forward first")
    problem = (certificate.clean_tree_problem(root) or certificate.noop_problem()
               or certificate.env_problem(cfg["certificate_env"]))
    if problem:
        return refuse(problem)
    if certificate.lane_suffix(root) is None:
        return refuse("the remote lane host is unknown (`lane.py doctor`)")
    if cfg.get("merge_scope") and merge_certificate_evidence(root, cfg) is None:
        return refuse("merge_scope names no stage on the integration tip — it must name every stage there")
    tree = certificate.evidence_tree(root)
    if not tree:
        return refuse("git cannot name the tree")
    os.environ.pop(certificate.SELECT_ENV, None)
    started = time.time()
    try:
        if not record_full_run(root, tree, None, "running", head=tip, ref=ref, started=started):
            return refuse("the running record cannot be written")
    except OSError as exc:
        return refuse(f"the running record cannot be written ({exc})")
    verdict, evidence, rc, wrote = "unjudged", None, EX_CANNOT_JUDGE, False
    try:
        out: list[str] = []
        rc = run(root, cfg, set(), "merge", certify=True, lookup=False, certified=out,
                 timeout=cfg.get("merge_suite_timeout"))
        if rc == 0 and out and (certificate.run_stages(root) is None or certificate.healed_complete(root, started)):
            verdict, evidence = "green", out[-1]
        elif rc == 1:
            verdict = "red"
            evidence = certificate.run_evidence(root, cfg["merge_suite"], cfg.get("merge_scope"))
    finally:
        if verdict != "green":  # red always records; unjudged only over this run's own `running`
            wrote = record_full_run(root, tree, evidence, verdict, head=tip, ref=ref, started=started,
                                    if_running=started if verdict == "unjudged" else None)
    if verdict != "green":
        said = ("recorded: trains run the full suite" if wrote
                else "not recorded: another writer recorded since this run started")
        print(f"test_select: nightly — {verdict}, {said}", file=sys.stderr)
        return 1 if verdict == "red" else (rc if rc == EX_TEMPFAIL else EX_CANNOT_JUDGE)
    if not record_full_run(root, tree, evidence, "green", head=tip, ref=ref, started=started):
        record_full_run(root, tree, None, "unjudged", head=tip, ref=ref, started=started, if_running=started)
        return EX_CANNOT_JUDGE
    print("test_select: nightly — green, recorded")
    return 0


# --- exec: a stage recipe narrows itself to the train's selection ---------------------------

_REGEX_CHARS = re.compile(r"([\\^$.|?*+()\[\]{}])")


def exec_main(argv: list[str]) -> int:
    """`exec --stack NAME [--all WORD]… [--escape regex] -- ARGV`: `{paths}` (once) becomes
    the stack's selected targets (relative to the cwd), or the `--all` words when there is
    no valid selection for this tree. Never retries, never certifies."""
    if "--" not in argv:
        print("test_select exec: the command follows `--`", file=sys.stderr)
        return EX_CANNOT_JUDGE
    cut = argv.index("--")
    opts, cmd = argv[:cut], argv[cut + 1:]
    stack, all_words, escape = None, [], None
    i = 0
    while i < len(opts):
        if opts[i] in ("--stack", "--all", "--escape") and i + 1 < len(opts):
            if opts[i] == "--stack":
                stack = opts[i + 1]
            elif opts[i] == "--all":
                all_words.append(opts[i + 1])
            else:
                escape = opts[i + 1]
            i += 2
            continue
        print(f"test_select exec: unknown option {opts[i]}", file=sys.stderr)
        return EX_CANNOT_JUDGE
    if not stack or escape not in (None, "regex"):
        print("test_select exec: needs --stack NAME (and --escape only as `regex`)", file=sys.stderr)
        return EX_CANNOT_JUDGE
    if cmd.count("{paths}") != 1:
        print("test_select exec: the command must hold the word {paths} exactly once", file=sys.stderr)
        return EX_CANNOT_JUDGE
    words = all_words
    value = os.environ.get(certificate.SELECT_ENV, "")
    if value:
        words = _selected_words(stack, value, all_words)
        if words is None:
            print(f"test_select: {stack}: no test selected for this tree — skipped")
            return 0
    if escape == "regex" and words is not all_words:
        words = [_REGEX_CHARS.sub(r"\\\1", w) for w in words]
    at = cmd.index("{paths}")
    final = [*cmd[:at], *words, *cmd[at + 1:]]
    if not final:
        print("test_select exec: nothing to run", file=sys.stderr)
        return EX_CANNOT_JUDGE
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execvp(final[0], final)
    except OSError as exc:
        print(f"test_select exec: cannot start {final[0]} ({exc})", file=sys.stderr)
        return 127
    return 0  # not reached


def _selected_words(stack: str, value: str, all_words: list[str]) -> list[str] | None:
    """The targets for `stack`; `all_words` for anything but a valid selection of this
    tree (wider, never narrower); None for an empty selection (the stage is skipped)."""
    try:
        data = decode_selection(value)
        root = repo_root()
    except (ValueError, Unjudgeable) as exc:
        print(f"test_select: warning — {certificate.SELECT_ENV} ignored ({exc}); {stack} runs in full",
              file=sys.stderr)
        return all_words
    if data["tree"] != certificate.evidence_tree(root):
        print(f"test_select: warning — the selection is of another tree; {stack} runs in full", file=sys.stderr)
        return all_words
    val = data["stacks"].get(stack, "full")
    if val == "full":
        print(f"test_select: {stack}: the train runs this stack in full")
        return all_words
    if not val:
        return None
    here = Path.cwd().resolve()
    top = root.resolve()
    out = []
    for t in val:
        rel = os.path.relpath(top / t, here)
        out.append("./" + rel if rel.startswith("-") else rel)
    return out


def check_selection(root: Path, cfg: dict) -> tuple[list[str], list[str]]:
    """(findings, hints) for `train_select`: a stale `full_paths` glob is a finding; a
    remote lane that does not carry the selection is a hint (its stage then runs full)."""
    if "train_select" not in cfg:
        return [], []
    tracked = _tracked(root)
    findings = [f"train_select.full_paths: {g} matches no tracked path"
                for g in cfg["train_select"]["full_paths"]
                if not any(path_matches(g, p) or p == g for p in tracked)]
    hints = [f"lane {name} does not list {certificate.SELECT_ENV} in its env — its stages run in full"
             for name, spec in sorted(cfg["lanes"].items())
             if spec.get("host") and certificate.SELECT_ENV not in (spec.get("env") or [])]
    return findings, hints


def main(argv: list[str]) -> int:
    if argv[:1] == ["exec"]:
        return exec_main(argv[1:])  # before the config: a stage runs without one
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
    ng = sub.add_parser("nightly", help="run merge_suite on the integration tip and record it")
    ng.add_argument("--ref", default=None, help="the integration ref (default: the first that resolves)")
    ng.add_argument("--status", action="store_true", help="the record's health only")
    args = p.parse_args(argv)
    try:
        root = repo_root()
        cfg = testing_config.load(root)
        if args.command == "nightly":
            return nightly(root, cfg, ref=args.ref, status=args.status)
        if cfg is None:
            if args.command != "scope":
                print("test_select: no test configuration (docs/process/testing.local.json) — nothing selected")
            return 0
        if args.command == "check":
            more, hints = check_selection(root, cfg)
            findings = check(root, cfg) + more
            for f in findings:
                print(f"test_select: stale — {f}", file=sys.stderr)
            for h in hints:
                print(f"test_select: hint — {h}")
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
