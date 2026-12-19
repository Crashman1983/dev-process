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
import base64
import binascii
import contextlib
import datetime as dt
import math
from collections import Counter
import hashlib
import json
import os
import posixpath
import re
import shlex
import signal
import stat
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from configparser import ConfigParser, Error as ConfigParserError
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import certificate  # noqa: E402
import flakes  # noqa: E402  (the one retry rule, #490)
import quiet  # noqa: E402
import testing_config  # noqa: E402
from check_review import GitReadError, _git_bytes, integration_refs, merge_base, paths_in_flight  # noqa: E402
from process_git import atomic_write_text, git_environment, path_captures, path_matches, run_isolated  # noqa: E402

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
         tracked: set[str] | None = None,
         owner: dict[str, str] | None = None) -> list[dict]:
    """Per stack: {name, action (run/skip/full/none/owed), targets, fallbacks, unmapped, pins}.
    An `owed` stack is not selected at all — its own selector may not run on this host."""
    tracked = _tracked(root) if tracked is None else tracked
    tracked_dirs = _dir_ancestors(tracked)
    stacks = cfg["stacks"]
    pins = _pinned(stacks, changed)
    by_stack: dict[str, list[str]] = {}
    for p in sorted(changed):
        if owner is None:
            stack = _stack_of(stacks, p)
            name = stack["name"] if stack is not None else None
        else:
            name = owner.get(p)
        if name is not None:
            by_stack.setdefault(name, []).append(p)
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


class Outcome(int):
    """What `run` returns (v2.135 U6.1): the exit code, as before, plus `healed` — this
    run went red and was green only through a heal (the narrowed re-run of named ids).
    A caller that writes a reusable receipt on its green (the push stamps, the publish
    proof) reads it: under `checks.receipt_binding` a healed run leaves none."""

    healed: bool
    repeated: bool  # B4 verify #4: green only on the repeat of an aborted attempt
    # v2.136 Q: with rc 1 only — the red came only from these quarantined ids (the branch
    # push's `quarantine`). The exit stays 1: a caller that does not read it sees a red
    suppressed: tuple

    def __new__(cls, rc: int, healed: bool = False, repeated: bool = False, suppressed=()):
        obj = super().__new__(cls, int(rc))
        obj.healed = bool(healed)
        obj.repeated = bool(repeated)
        obj.suppressed = tuple(suppressed) if int(rc) == 1 else ()
        return obj

    @property
    def rc(self) -> int:
        return int(self)


def run(root: Path, cfg: dict, changed: set[str], klass: str, *, certify: bool,
        owed: list[str] | None = None, tree: str | None = None, hits: list[str] | None = None,
        push_range: tuple[str, str] | None = None, lookup: bool = True,
        certified: list[tuple[str, list[str]]] | None = None, timeout: float | None = None,
        full_head: str | None = None, touched_range: frozenset[str] | set[str] | None = None,
        quarantine: dict | None = None) -> Outcome:
    """`owed`, when given, receives the stacks this branch push left to the gate host;
    `hits`, when given, the kind of the certificate that spared the run (no test ran).
    `touched_range` (v2.135 I4): the touched set of this run's comparison range (None:
    unknown) — what a certificate reader under `checks.receipt_binding`
    compares a healed certificate's range with. Returns an `Outcome` (an int).
    `quarantine` (v2.136 Q, the local branch push's only): `{"entries", "touched"}`; a
    red only from those ids returns 1 with `Outcome.suppressed`, never a green or a
    certificate. Ignored for a merge class or a certifying run."""
    if klass != "branch" or certify or full_head is not None:
        quarantine = None
    seen: dict = {}
    rc = _run(root, cfg, changed, klass, certify=certify, owed=owed, tree=tree, hits=hits,
              push_range=push_range, lookup=lookup, certified=certified, timeout=timeout,
              full_head=full_head, touched_range=touched_range,
              seen=seen, quarantine=quarantine)
    return Outcome(rc, bool(seen.get("healed")) and int(rc) == 0, bool(seen.get("repeated")) and int(rc) == 0,
                   seen.get("suppressed") or ())


def _run(root: Path, cfg: dict, changed: set[str], klass: str, *, certify: bool,
         owed: list[str] | None, tree: str | None, hits: list[str] | None,
         push_range: tuple[str, str] | None, lookup: bool,
         certified: list[tuple[str, list[str]]] | None, timeout: float | None,
         full_head: str | None, touched_range, seen: dict, quarantine: dict | None = None) -> int:
    import lane  # noqa: PLC0415 — fcntl only where tests run
    import receipts  # noqa: PLC0415

    # v2.135 I4: the reader's range for the one predicate (the flag itself is read by
    # `certificate.find`); a bound writer's range; the touched-test rule (U7.2)
    armed = receipts.flags(cfg)
    reader = receipts.reader_of(touched_range) if armed["receipt_binding"] else None
    bind = {"range": touched_range} if armed["receipt_binding"] else None
    touched = touched_range if armed["touched_never_heal"] else flakes.NOT_ARMED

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
            hit = certificate.find(root, ("merge",), {"merge": wanted}, tree=tree, reader=reader)
        if hit is None and not certify and "train_select" in cfg and push_range is not None:
            hit = _selection_hit(root, cfg, tree, push_range)
    else:
        pushed = push_evidence(cfg, root)
        hit = certificate.find(root, ("push",), {"push": pushed}, tree=tree, reader=reader) if pushed else None
        if hit is None and cfg["merge_suite"]:
            wanted = merge_certificate_evidence(root, cfg)
            if wanted:
                hit = certificate.find(root, ("merge",), {"merge": wanted}, tree=tree, reader=reader)
    if hit:
        if hit.get("kind") == "merge-select":
            print(f"test_select: merge-select certificate of tree {hit['tree'][:12]} — "
                  "selected tests only, not a full run")
        else:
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
        return _certify(root, cfg, certify and not deferred, before, bind=bind)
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
            attempt_start = time.time()
            healed = _run_work(root, cfg, work, klass=klass, certify=certify, before=start_tree,
                               nightly=full_head is not None, touched=touched, quarantine=quarantine)
            if isinstance(healed, int):
                return healed
            if healed.state == "suppressed":  # v2.136 Q: a red — never a green, never `_certify`
                seen["suppressed"] = healed.suppressed
                print(f"test_select: red only from quarantined tests: {', '.join(healed.suppressed)}",
                      file=sys.stderr)
                return 1
            seen["healed"] = bool(healed.retried)
            seen["repeated"] = healed.repeated
            if full_head is not None:
                # The current markers belong to this attempt while it still holds the lane.
                return _certify(root, cfg, certify, before, klass=klass, healed=healed,
                                before_suffix=before_suffix, certified=certified,
                                full_head=full_head, since=attempt_start, bind=bind)
    except lane.LaneBusy as busy:
        lane.give_up(name, str(busy), settings=settings)  # this run stops: it gave up the lane
        print(lane.tempfail_message(busy, settings["lanes"][name]["wait"]), file=sys.stderr)
        return EX_TEMPFAIL
    print(f"test_select: green in {int(time.monotonic() - started)} s"
          + (f" — owed on the gate host: {', '.join(deferred)}" if deferred else ""))
    return _certify(root, cfg, certify and not deferred, before, klass=klass, healed=healed,
                    before_suffix=before_suffix, bind=bind)


def _run_work(root: Path, cfg: dict, work: list, *, klass: str, certify: bool,
              before: str | None, nightly: bool = False, touched=flakes.NOT_ARMED,
              quarantine: dict | None = None):
    """The steps under one retry rule (#490, `flakes.py`): every step — the
    `merge_suite`, or each stack step in order — through `flakes.certifying_run`: its
    own abort marker, `test_workers`, a memory kill repeated once (then 75), and for a
    stack opted in with `red_ids` (`"narrow": true`) the narrowed re-run of that step,
    the failed tests counted against one budget for the whole run. `before` is the tree
    read before the first step. Returns an exit code (stop) or the combined `RunResult`
    of a green run — or, with `quarantine` (v2.136 Q), of state "suppressed" when a step
    was red only from quarantined ids and every other step passed; its ledger lines are
    written last, and a ledger that cannot be written is a red."""
    red_ids = cfg.get("red_ids") or []
    host_lanes = frozenset(certificate._remote_lanes(root) or ())
    retried: list[str] = []
    rootkeys: dict = {}
    pending: list[dict] = []
    texts: list[str] = []
    complete = True
    repeated = False
    held: list[tuple[str, flakes.RunResult]] = []  # v2.136 Q: the suppressed steps, until the accept

    def take(label: str, result) -> int | None:
        """A step's non-suppressed verdict: an exit code (stop), or None (it is green)."""
        nonlocal repeated, complete
        if result.state == "aborted":
            print(f"test_select: {result.reason} — nothing certified", file=sys.stderr)
            return EX_TEMPFAIL
        if result.state != "green":
            print(f"test_select: red — {label}", file=sys.stderr)
            return 1
        retried.extend(result.retried)
        repeated = repeated or result.repeated
        for tid, keys in (result.rootkeys or {}).items():  # every session's rootdir (review B4-r1 #6)
            rootkeys[tid] = (*rootkeys.get(tid, ()), *(keys if isinstance(keys, tuple) else (keys,)))
        pending.extend(result.pending)
        complete = complete and result.complete
        if result.retried:
            texts.append(f"# {label}\n{result.first_text}")
        return None
    try:
        for argv, cwd, timeout, label, stack in work:
            print(f"test_select: $ {shlex.join(argv)}   # {label}", flush=True)
            env = git_environment()
            env.pop(flakes.SELECT_ENV, None)
            timed_out = False

            def output(message, **kwargs):
                nonlocal timed_out
                if message == f"flakes: `{' '.join(argv)}` did not finish in {timeout:g} s — killed, red":
                    timed_out = True
                print(message, **kwargs)

            try:
                result = flakes.certifying_run(root, argv, env=env, red_ids=red_ids, run="test_select",
                                               before_tree=before, workers=cfg.get("test_workers"), certify=certify,
                                               host_lanes=host_lanes, timeout=timeout, cwd=root / cwd,
                                               unit=("stack", stack) if stack else None,
                                               budget=flakes.RETRY_MAX_IDS - len(retried), record_heal=False,
                                               touched=touched, quarantine=quarantine,
                                               out=output if nightly else print)
            except RuntimeError as exc:  # the command cannot start
                print(f"test_select: {label} cannot start ({exc}) — red", file=sys.stderr)
                return EX_CANNOT_JUDGE if nightly else 1
            if timed_out:
                return EX_CANNOT_JUDGE
            if result.state == "aborted":
                print(f"test_select: {result.reason} — nothing certified", file=sys.stderr)
                return EX_TEMPFAIL
            if result.state == "suppressed":  # the remaining steps still run (v2.136 Q)
                print(f"test_select: {label} red only from quarantined tests — the next step runs", file=sys.stderr)
                held.append((label, result))
                continue
            if (stop := take(label, result)) is not None:
                return stop
        if held:  # records last: once every other step passed; the ledger is the visibility
            # the matched entries re-read under the store's lock right before the accept (r1 #2)
            why = flakes.quarantine_accept(root, quarantine or {}, [ln for _l, r in held for ln in r.pending], pending)
            if not why:
                for _l, r in held:
                    flakes.release_held(r.held)
                return flakes.RunResult("suppressed", "red only from quarantined tests", complete=complete,
                                        suppressed=tuple(i for _l, r in held for i in r.suppressed))
            # r2 #2: no suppression — each such step takes the base retry ladder on its own
            # first-attempt evidence, exactly as it would have without the quarantine
            print(f"test_select: {why} — the base retry ladder decides", file=sys.stderr)
            for label, result in held:
                if (stop := take(label, result.resume())) is not None:
                    return stop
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
                                complete=complete, rootkeys=rootkeys, repeated=repeated)
    finally:  # r3 sweep: a held first attempt's evidence never outlives the run
        for _l, r in held:
            flakes.release_held(r.held)


class _no_hold:
    """A project that still has its own `scripts/lane.py`: its commands hold
    their lanes themselves — the frame must not take the same lock first."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _certify(root: Path, cfg: dict, certify: bool, before: str | None, *, klass: str = "branch",
             healed=None, before_suffix=certificate._UNSET, certified: list | None = None,
             full_head: str | None = None, since: float | None = None, bind: dict | None = None) -> int:
    """`bind` (v2.135 I4, `checks.receipt_binding`): `{"range": the touched set}` — every
    certificate carries its attribution, and a heal of a touched or unattributed id
    writes none."""
    extra: dict = {} if before_suffix is certificate._UNSET else {"before_suffix": before_suffix}
    unbound = None
    if bind is not None:
        import receipts  # noqa: PLC0415
        att = receipts.attribution(bind["range"], healed.retried if healed is not None else (), root=root,
                                   rootkeys=healed.rootkeys if healed is not None else None)
        if att is None:
            unbound = "a healed failure is touched or cannot be attributed (I4)"
        elif healed is not None and healed.repeated:
            # B4-r3 #4: the green came on the repeat of an attempt whose failures are not all known
            unbound = "the green came on a repeated run (I4)"
        else:
            extra["attribution"] = att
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
            proved = cfg["train_select"]["full_stages"] if full_head is not None else None
            if proved is not None and (_resolve(root, "HEAD") != full_head or healed.retried
                                       or not certificate.healed_complete(root, since, expected=set(proved))):
                print("test_select: no full certificate — fresh coverage of every declared stage is required")
                return EX_CANNOT_JUDGE
            ev = certificate.run_evidence(root, cfg["merge_suite"], cfg.get("merge_scope"))
            if ev is None:
                print("test_select: no merge certificate — the scope of the run is unknown")
                return 0
            if unbound:
                print(f"test_select: no merge certificate — {unbound}")
                return 0
            ok, why = certificate.write(root, "merge", ev, before_tree=before,
                                        writer=NIGHTLY_CERT_WRITER,
                                        env_names=cfg["certificate_env"], **extra)
            print(f"test_select: {'merge certificate written' if ok else 'no merge certificate — ' + why}")
            if ok and certified is not None and proved is not None:
                certified.append((ev, proved))
            return 0
        pushed = push_evidence(cfg, root)
        if pushed is None:
            print("test_select: no certificate — the lane host is unknown")
            return 0
        if unbound:
            print(f"test_select: no certificate — {unbound}")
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


# --- Selection in shadow mode (#378) ---
# The train also requires a local arm record and a fresh green full-run record.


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
        tree = certificate.evidence_tree(wt)
        if tree is None:
            raise Unjudgeable("git cannot name the tree")
        evidence = certificate.selection_evidence(merge_certificate_evidence(wt, cfg), selected, self.policy)
        return replace(self, selected=selected, tree=tree, evidence=evidence,
                       env={flakes.SELECT_ENV: encode_selection(tree, selected)},
                       reason=f"rebound: {self.reason}")


def _combined_commit(wt: Path) -> str:
    out = _git_bytes(wt, "rev-parse", "--verify", "HEAD^{commit}")
    if not out:
        raise Unjudgeable("git cannot name the combined commit")
    return out.decode("ascii").strip()


def _selection_words(words: list[str] | None, cwd: str) -> set[str]:
    return {posixpath.normpath(posixpath.join(cwd, word)) for word in words or ()
            if word and not word.startswith(("-", "/"))}


def _shadow_inputs(cfg: dict, settings: dict) -> tuple[frozenset[str], tuple[str, ...]]:
    """Literal command words and full-run globs shared by quiet and selection."""
    globs = tuple(settings["full_paths"])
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


def _present(target: str, tracked: set[str], dirs: set[str]) -> bool:
    return target in tracked or target.rstrip("/") in dirs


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


def _bounded_test_pattern(glob: str) -> bool:
    return bool(quiet._fixed_prefix(glob)) and _test_file_pattern(glob)


def _owners(stacks: list[dict], path: str) -> list[str]:
    return [s["name"] for s in stacks
            if any(path_matches(p, path) for p in s["paths"])
            and not any(path_matches(ex, path) for ex in s.get("exclude", ()))]


def _under_pattern(path: str, pattern: str) -> bool:
    return path == pattern or path_matches(pattern, path) or quiet._under(path, quiet._fixed_prefix(pattern))


def _test_area(stack: dict, path: str) -> bool:
    return any(_under_pattern(path, pattern) for pattern in stack["tests"])


def _excluded_by(stack: dict, path: str) -> bool:
    return (any(path_matches(pattern, path) for pattern in stack.get("exclude", ()))
            and any(path == pattern or path_matches(pattern, path) for pattern in stack["paths"]))


def _train_owner_map(stacks: list[dict], paths: set[str]) -> dict[str, list[str]]:
    """Use the declared test inputs as well as each stack's source paths."""
    owners = {}
    for path in paths:
        owners[path] = sorted(
            stack["name"] for stack in stacks
            if (any(path == pattern or path_matches(pattern, path) for pattern in stack["paths"])
                and not _excluded_by(stack, path))
            or _test_area(stack, path)
            or any(path == entry["from"] or path_captures(entry["from"], path) is not None
                   or any(_under_pattern(path, target) for target in entry["to"])
                   for entry in stack["map"])
        )
    return owners


def _argv_files(words: list[str] | None, cwd: str, tracked: set[str]) -> set[str]:
    return _selection_words(words, cwd) & tracked


def _train_triggers(cfg: dict, settings: dict, changed: set[str], nonquiet: set[str], tracked: set[str],
                    owners: dict[str, list[str]]) -> str | None:
    """Why this diff runs the whole suite (D-S point 4, 4b), or None. Rule 4b asks
    the tree (`tracked`); a guarded file is also one the diff deletes (`changed`)."""
    stacks = cfg["stacks"]
    known = tracked | changed
    guarded: dict[str, str] = {}
    for s in stacks:
        if s["select"]:
            guarded.update({f: f"the selector of {s['name']}" for f in _argv_files(s["select"], ".", known)})
        guarded.update({f: f"the runner of {s['name']}" for f in _argv_files(s["runner"], s["cwd"], known)})
    if cfg.get("merge_scope"):
        if not _argv_files(cfg["merge_scope"], ".", tracked):
            return "merge_scope names no repository file as its own word"
        guarded.update({f: "merge_scope" for f in _argv_files(cfg["merge_scope"], ".", known)})
    words, full_paths = _shadow_inputs(cfg, settings)
    for p in sorted(changed):
        if p == testing_config.CONFIG:
            return f"{p} changes the test map"
        if p.startswith("scripts/process/"):
            return f"{p} changes the process gates"
        if p in words:
            return f"{p} is {guarded.get(p, 'a command word of merge_suite')}"
        if any(p == g or path_matches(g, p) for g in full_paths):
            return f"{p} is in select_shadow.full_paths"
    for p in sorted(nonquiet):
        names = owners[p]
        if not names:
            return f"{p} is in no stack"
        if len(names) > 1:
            return f"{p} is in more than one stack ({', '.join(names)})"
    return None


MENTION_CAP = 200
MENTION_CHUNK = 50
MENTION_OUTPUT_BYTES = 32 << 20
INDEX_STEMS = frozenset({"__init__", "index", "main", "mod", "__main__"})
IMPORT_SUFFIXES = frozenset({".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"})
CODE_SUFFIXES = IMPORT_SUFFIXES | {
    ".pyi", ".vue", ".svelte", ".sh", ".bash", ".go", ".rs", ".java", ".kt", ".kts",
    ".swift", ".rb", ".php", ".cs", ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".mm",
    ".scala", ".pl", ".lua", ".sql", ".graphql", ".proto",
}
CONVENTION_GLOBS = (
    "setup.py",
    "package.json", "tsconfig*.json", "jsconfig.json", "*.config.*", "Makefile", "*.mk",
    "Dockerfile*", "docker-compose*", "compose*.y*ml", ".env", ".env.*",
)
PYTEST_CONFIG_FILES = frozenset({
    "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml",
    "pyproject.toml", "tox.ini", "setup.cfg", "conftest.py",
})


def _tree_entries(wt: Path, commit: str) -> dict[str, tuple[bytes, bytes]]:
    out = _git_bytes(wt, "ls-tree", "-r", "-z", commit)
    if out is None:
        raise Unjudgeable("git cannot list the committed tree")
    entries = {}
    for entry in out.split(b"\0")[:-1]:
        meta, path = entry.split(b"\t", 1)
        mode, _, oid = meta.split()
        entries[os.fsdecode(path)] = (mode, oid)
    return entries


def _committed_blobs(wt: Path, objects: dict[str, bytes], *, timeout: float) -> dict[str, bytes]:
    if not objects:
        return {}
    try:
        proc = subprocess.run(
            ["git", "cat-file", "--batch"], cwd=wt, env=git_environment(),
            input=b"\n".join(objects.values()) + b"\n", capture_output=True,
            check=True, timeout=timeout,
        )
        offset = 0
        blobs = {}
        for path, oid in objects.items():
            end = proc.stdout.index(b"\n", offset)
            actual, kind, size = proc.stdout[offset:end].split()
            offset = end + 1
            end = offset + int(size)
            if actual != oid or kind != b"blob" or proc.stdout[end:end + 1] != b"\n":
                raise ValueError("unexpected batch record")
            blobs[path] = proc.stdout[offset:end]
            offset = end + 1
        if offset != len(proc.stdout):
            raise ValueError("trailing batch data")
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise Unjudgeable(f"git cat-file cannot read the committed blobs: {exc}") from exc
    return blobs


def _word_pattern(key: str) -> str:
    return rf"(?<![A-Za-z0-9_]){re.escape(key)}(?![A-Za-z0-9_])"


def _mention_keys(path: str) -> set[str]:
    stem = Path(path).stem
    names = {stem}
    if stem in INDEX_STEMS:
        names.add(posixpath.basename(posixpath.dirname(path)))
    return {key for key in names if key}


def _grep_output(argv: list[str], cwd: Path, deadline: float, limit: int) -> tuple[int, bytearray]:
    import selectors  # noqa: PLC0415

    output = bytearray()
    with subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={**git_environment(), "LC_ALL": "C"}) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise Unjudgeable("git grep exceeded the mention search time limit")
                    block = os.read(proc.stdout.fileno(), min(64 << 10, limit - len(output) + 1))
                    if not block:
                        break
                    if len(output) + len(block) > limit:
                        raise Unjudgeable("mention search too large")
                    output.extend(block)
            return proc.wait(timeout=max(0, deadline - time.monotonic())), output
        finally:
            if proc.poll() is None:
                proc.kill()


def _grep_words(wt: Path, commit: str, keys: set[str]) -> dict[str, set[str]]:
    """Read Git's tree search output, keeping no matches distinct from an error."""
    import io  # noqa: PLC0415

    args = [
        "git", "-c", "grep.threads=1", "-c", "core.quotePath=false", "-c", "color.grep=never", "-c", "color.ui=never",
        "-c", "grep.column=false", "-c", "grep.lineNumber=true", "-c", "grep.fullName=true",
        "-c", "grep.patternType=fixed", "grep", "--no-color", "--no-column",
        "-z", "-n", "-a", "-w", "-F", "--full-name",
    ]
    deadline = time.monotonic() + 60
    words = sorted(keys)
    prefix = commit.encode("ascii") + b":"
    hits: dict[str, set[str]] = {}
    limit = MENTION_OUTPUT_BYTES
    for start in range(0, len(words), MENTION_CHUNK):
        patterns = [arg for word in words[start:start + MENTION_CHUNK] for arg in ("-e", word)]
        if time.monotonic() >= deadline:
            raise Unjudgeable("git grep exceeded the mention search time limit")
        try:
            status, output = _grep_output([*args, *patterns, commit, "--"], wt, deadline, limit)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Unjudgeable(f"git grep failed: {exc}") from exc
        limit -= len(output)
        if status == 1:
            continue
        if status != 0:
            raise Unjudgeable(f"git grep exited {status}")
        if not output.endswith(b"\n"):
            raise Unjudgeable("cannot parse git grep output")
        for record in io.BytesIO(output):
            fields = record[:-1].split(b"\0", 2)
            if len(fields) != 3 or not fields[0].startswith(prefix) or not fields[1].isdigit():
                raise Unjudgeable("cannot parse git grep output")
            path = os.fsdecode(fields[0][len(prefix):])
            hits.setdefault(path, set()).add(fields[2].decode("utf-8", "surrogateescape"))
    return hits


def _symlink_hits(wt: Path, entries: dict, changed: set[str]) -> set[str]:
    links = {path: oid for path, (mode, oid) in entries.items() if mode == b"120000"}
    blobs = _committed_blobs(wt, links, timeout=60)
    targets = {link: posixpath.normpath(posixpath.join(posixpath.dirname(link), os.fsdecode(value)))
               for link, value in blobs.items()}
    ancestors = {link: _dir_ancestors({target}) for link, target in targets.items()}
    ranked = changed | _dir_ancestors(changed) | ({"."} if changed else set())
    # Widen through chains of tracked links as well as direct aliases.
    hits: set[str] = set()
    while fresh := {link for link, target in targets.items()
                    if link not in hits and (target in ranked or ancestors[link] & hits)}:
        hits.update(fresh)
        ranked.update(fresh | _dir_ancestors(fresh))
    return hits


def _convention_file(path: str) -> bool:
    name = posixpath.basename(path)
    if name.startswith(".env.") and name.endswith((".example", ".sample", ".template")):
        return False
    return name in PYTEST_CONFIG_FILES or any(fnmatchcase(name, pattern) for pattern in CONVENTION_GLOBS)


def _qualified_mention(lines: set[str], keys: set[str], suffix: str) -> bool:
    expressions = [rf"[./]{re.escape(key)}(?![A-Za-z0-9_])" for key in keys]
    if suffix:
        expressions.extend(_word_pattern(key + suffix) for key in keys)
    return any(re.search(expr, line) for expr in expressions for line in lines)


def _module_collisions(tracked: Iterable[str]) -> tuple[set[str], set[Path]]:
    # Index importable names and the directories that put them on sys.path.
    names: Counter[str] = Counter()
    by_directory: dict[Path, set[str]] = {}
    for path in tracked:
        file = Path(path)
        suffix = file.suffix.lower()
        directory = file.parent
        if file.name == "__init__.py":
            name, directory = directory.name, directory.parent
        elif suffix in IMPORT_SUFFIXES or suffix in (".pyw", ".pyc"):
            name = file.stem
        elif suffix in (".so", ".pyd"):
            name = file.name.split(".", 1)[0]
        else:
            continue
        names[name] += 1
        by_directory.setdefault(directory, set()).add(name)
    duplicates = {name for name, count in names.items() if count > 1}
    return duplicates, {directory for directory, contents in by_directory.items() if duplicates & contents}


def _test_import_collision(file: Path, tracked: dict, duplicates: set[str],
                           collision_roots: set[Path], *, new: bool) -> bool:
    if new and file.stem in duplicates:
        return True
    if file.suffix.lower() != ".py":
        return False
    # Pytest prepends the first non-package directory for both new and edited tests.
    # That exposes its immediate helpers even when the test's own name is unique.
    root = file.parent
    while root.parts and (root / "__init__.py").as_posix() in tracked:
        if new and root.name in duplicates:
            return True
        root = root.parent
    return root in collision_roots


def _mention_widen(wt: Path, commit: str, cfg: dict, settings: dict, changed: set[str], base: set[str],
                   owners: dict[str, list[str]], *, entries: dict, nonquiet: set[str]
                   ) -> tuple[str | None, set[str], dict[str, set[str]]]:
    stacks = cfg["stacks"]
    by_name = {stack["name"]: stack for stack in stacks}
    inputs = {path for path in changed if not path.startswith(quiet.BOOKKEEPING)}
    keys_by_path = {path: _mention_keys(path) for path in inputs}
    all_keys = set().union(*keys_by_path.values())
    hits = {path: lines for path, lines in _grep_words(wt, commit, all_keys).items()
            if not path.startswith(quiet.BOOKKEEPING)}
    if hits.keys() - entries.keys():
        return "cannot parse git grep output (untracked path)", set(), {}
    aliases = _symlink_hits(wt, entries, changed)
    owners = {**owners, **_train_owner_map(stacks, set(hits) | aliases)}
    guarded, _ = _shadow_inputs(cfg, settings)
    duplicates, collision_roots = _module_collisions(entries)
    full: set[str] = set()
    added: dict[str, set[str]] = {}
    by_key: dict[str, dict[str, set[str]]] = {}
    for mentioner, lines in hits.items():
        for line in lines:
            for word in set(re.findall(r"[A-Za-z0-9_]+", line)) & all_keys:
                by_key.setdefault(word, {}).setdefault(mentioner, set()).add(line)
    for word in all_keys:
        if not re.fullmatch(r"[A-Za-z0-9_]+", word):
            pattern = re.compile(_word_pattern(word))
            by_key[word] = {path: {line for line in lines if pattern.search(line)}
                            for path, lines in hits.items() if any(pattern.search(line) for line in lines)}
    for alias in aliases:
        names = owners[alias]
        if not names or alias in guarded:
            return f"symlink {alias} reaches a changed path", full, added
        full.update(names)
    for path in sorted(inputs):
        names = owners.get(path, [])
        source = names[0] if len(names) == 1 else None
        test = bool(source and _is_test(by_name[source], path) and not _helper(path))
        suffix = Path(path).suffix.lower()
        if test and (aliases or suffix not in IMPORT_SUFFIXES or _test_import_collision(
                Path(path), entries, duplicates, collision_roots, new=path not in base)):
            full.add(source)
        mentions: dict[str, set[str]] = {}
        keys = keys_by_path[path]
        for key in keys:
            for mentioner, lines in by_key.get(key, {}).items():
                mentions.setdefault(mentioner, set()).update(lines)
        counted = 0
        for mentioner, lines in sorted(mentions.items()):
            if mentioner == path or mentioner == testing_config.CONFIG:
                continue
            if mentioner in guarded:
                return f"{path} is named by a selection input ({mentioner})", full, added
            owned = owners[mentioner]
            area = any(_test_area(stack, mentioner) for stack in stacks)
            convention = _convention_file(mentioner) or any(_runner_config(stack, mentioner) for stack in stacks)
            code = Path(mentioner).suffix.lower() in CODE_SUFFIXES
            if convention and not code and not area and not test and not _qualified_mention(lines, keys, suffix):
                continue
            if not area and not convention and (quiet.inert_type(mentioner) or (not code and not test)):
                continue
            counted += 1
            if counted > MENTION_CAP:
                return f"{path} is mentioned by more than {MENTION_CAP} files", full, added
            if not owned and (convention or test or path not in nonquiet):
                return f"{path} is named by {mentioner}, which is in no stack", full, added
            if test:
                full.add(source)
                full.update(owned)
                continue
            for name in owned:
                stack = by_name[name]
                if name != source or convention or path not in nonquiet:
                    full.add(name)
                elif _is_test(stack, mentioner) and not _helper(mentioner):
                    added.setdefault(name, set()).add(mentioner)
                elif _test_area(stack, mentioner) or suffix not in CODE_SUFFIXES:
                    full.add(name)
    return None, full, added


def _test_inventory(stack: dict, tracked: set[str]) -> tuple[set[str], set[str]]:
    files = {path for path in tracked if not _helper(path) and _is_test(stack, path)}
    return files, _dir_ancestors(files)


def _train_map_targets(stack: dict, path: str, base_tracked: set[str], tracked: set[str], *,
                       inventories: tuple | None = None, tracked_dirs: set[str] | None = None
                       ) -> list[str] | None:
    if not stack["map"]:
        return None

    def first(inventory: tuple[set[str], set[str]]) -> str | None:
        files, dirs = inventory
        for entry in stack["map"]:
            captures = path_captures(entry["from"], path)
            if captures is None:
                continue
            for template in entry["to"]:
                target = _fill(template, captures)
                if _holds_test(stack, target, tracked, test_files=files, test_dirs=dirs):
                    return target
        return None

    inventories = inventories or (_test_inventory(stack, base_tracked), _test_inventory(stack, tracked))
    before, after = map(first, inventories)
    dirs = tracked_dirs if tracked_dirs is not None else _dir_ancestors(tracked)
    if not before or not _present(before, tracked, dirs):
        return None
    targets = [target for target in (before, after) if target and _present(target, tracked, dirs)]
    return _shadow_dedupe(targets) or None


PYTEST_SIMPLE_FLAGS = frozenset({
    "-q", "-qq", "-v", "-vv", "-x", "--disable-warnings", "--strict-config", "--strict-markers",
})
# Unknown config keys can be supplied by plugins and can enforce session-wide
# thresholds. Only options with known behavior qualify for the proof.
PYTEST_SELECTION_INI = frozenset({
    "testpaths", "python_files", "python_classes", "python_functions", "pythonpath",
    "norecursedirs", "minversion", "markers", "usefixtures", "filterwarnings",
    "strict", "strict_config", "strict_markers", "strict_parametrization_ids", "strict_xfail", "xfail_strict",
    "empty_parameter_set_mark", "faulthandler_timeout", "faulthandler_exit_on_timeout",
    "cache_dir", "console_output_style", "doctest_encoding", "doctest_optionflags",
    "assertion_text_diff_style", "truncation_limit_lines", "truncation_limit_chars",
    "log_level", "log_format", "log_date_format", "log_auto_indent",
    "timeout", "timeout_method", "timeout_func_only",
    "asyncio_mode", "asyncio_default_fixture_loop_scope", "asyncio_default_test_loop_scope",
})


def _pytest_args(argv: list[str] | None) -> list[str] | None:
    if argv and Path(argv[0]).name in ("pytest", "py.test"):
        return argv[1:]
    if (argv and argv[1:3] == ["-m", "pytest"]
            and re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?(?:\.exe)?", Path(argv[0]).name)):
        return argv[3:]
    return None


def _uses_pytest(stack: dict) -> bool:
    return any("pytest" in word or "py.test" in word
               for argv in (stack["runner"], stack["full"]) for word in argv or ())


def _dir_contains(parent: str, child: str) -> bool:
    return parent == "." or quiet._under(child, parent)


def _in_scope_conftest(path: str, roots: list[str]) -> bool:
    if posixpath.basename(path) != "conftest.py":
        return False
    directory = posixpath.dirname(path) or "."
    return any(_dir_contains(root, directory) or _dir_contains(directory, root) for root in roots)


def _pytest_collection_problem(wt: Path, commit: str, stack: dict, entries: dict) -> str | None:
    """Prove the simple pytest invocation's collection against the committed tree."""
    if not _uses_pytest(stack):
        return None
    runner = _pytest_args(stack["runner"])
    full = _pytest_args(stack["full"])
    doubt = "pytest collection is not bounded by the stack's tests globs"
    if runner is None or full is None or os.environ.get("PYTEST_ADDOPTS") or os.environ.get("PYTEST_PLUGINS"):
        return doubt
    cwd = posixpath.normpath(stack["cwd"])
    config = posixpath.join(cwd, "pytest.ini").removeprefix("./")
    if config not in entries or entries[config][0] not in (b"100644", b"100755"):
        return doubt
    if any(posixpath.join(cwd, name).removeprefix("./") in entries for name in PYTEST_CONFIG_FILES - {"pytest.ini"}):
        return doubt

    def positionals(args: list[str]) -> list[str]:
        rest = iter(args)
        result = []
        for word in rest:
            if word == "-c" and next(rest, None) == "pytest.ini":
                continue
            if word not in PYTEST_SIMPLE_FLAGS:
                result.append(word)
        return result

    if positionals(runner) != ["{paths}"]:
        return doubt
    parser = ConfigParser(interpolation=None)
    try:
        blobs = _committed_blobs(wt, {config: entries[config][1]}, timeout=60)
        parser.read_string(blobs[config].decode("utf-8"))
        options = parser["pytest"]
        paths = shlex.split(options.get("testpaths", ""))
        patterns = shlex.split(options.get("python_files", "test_*.py *_test.py"))
    except (ConfigParserError, KeyError, ValueError):
        return doubt
    if unsupported := options.keys() - PYTEST_SELECTION_INI:
        return f"pytest.ini has options outside the selection proof: {', '.join(sorted(unsupported))}"
    if not paths:
        return doubt
    if positionals(full) not in ([], paths):
        return doubt
    if any(path.startswith(("/", "-")) or any(part in path for part in ("..", "*", "?", "[", ":"))
           for path in paths):
        return doubt
    roots = [posixpath.normpath(posixpath.join(cwd, path)) for path in paths]

    def in_collection(path: str) -> bool:
        return any(_dir_contains(root, path) for root in roots)

    if set(patterns) != {posixpath.basename(glob) for glob in stack["tests"]}:
        return doubt
    if any(not in_collection(quiet._fixed_prefix(glob)) for glob in stack["tests"]):
        return doubt
    collected_patterns = [*patterns, "test*.txt"]
    for path, (mode, _) in entries.items():
        name = posixpath.basename(path)
        # A collection hook can add tests even when its own name matches no
        # test glob. Include the conftest chain above the collection roots.
        if _in_scope_conftest(path, roots):
            return doubt
        if in_collection(path) and (mode == b"120000" or (
                any(fnmatchcase(name, pattern) for pattern in collected_patterns) and not _is_test(stack, path))):
            return doubt
    if any(in_collection(path) and Path(path).suffix.lower() in (".py", ".pyw")
           for path in _grep_words(wt, commit, {"pytest_plugins"})):
        return doubt
    return None


def _runner_config(stack: dict, path: str) -> bool:
    name = posixpath.basename(path)
    if name in PYTEST_CONFIG_FILES and ("config_files" not in stack or _uses_pytest(stack)):
        return True
    if "config_files" in stack:
        return name in stack["config_files"]
    return any(fnmatchcase(name, pattern) for pattern in ("*.config.*", ".*rc*", "package.json"))


def _opaque_runner(stack: dict) -> bool:
    return "config_files" not in stack and not _uses_pytest(stack)


def _nested_runner_config(stack: dict, targets: list[str], paths: set[str], tracked: set[str]) -> str | None:
    if not targets:
        return None
    root = posixpath.normpath(stack["cwd"])
    opaque = _opaque_runner(stack)
    directories = [posixpath.dirname(target) or "." if target in tracked else target for target in targets]
    inside_cwd = all(_dir_contains(root, target) for target in targets)
    for path in sorted(paths):
        folder = posixpath.dirname(path) or "."
        if not _runner_config(stack, path):
            continue
        if folder == root:
            # A simple pytest command has already proved its cwd configuration.
            if opaque and posixpath.basename(path) in PYTEST_CONFIG_FILES:
                return path
            continue
        if inside_cwd and _dir_contains(folder, root):
            continue
        if any(_dir_contains(folder, directory) or _dir_contains(directory, folder) for directory in directories):
            return path
    return None


def _train_plan(wt: Path, cfg: dict, settings: dict, changed: set[str], nonquiet: set[str], tracked: set[str],
                owners: dict[str, list[str]], say: Callable[[str], None], *,
                commit: str, entries: dict, base_tracked: set[str]) -> tuple[dict, dict]:
    """Place paths on committed test targets, with selector stacks always full."""
    stacks = cfg["stacks"]
    dirs = _dir_ancestors(tracked)
    listed = set(settings["select_stacks"])
    notes = {s["name"]: "selector-not-run" for s in stacks if s["select"]}
    full = set(notes) | {stack["name"] for stack in stacks if stack["name"] not in listed}
    if any(posixpath.basename(p) == "conftest.py" for p in changed):
        # a fixture reaches tests in any stack below it, and `tests` is optional:
        # no per-directory reach, no "has tests" filter — every stack runs full
        full.update(s["name"] for s in stacks)
    for stack in stacks:
        if stack["name"] in full:
            continue
        if problem := _pytest_collection_problem(wt, commit, stack, entries):
            say(f"selection: {stack['name']} full — {problem}")
            full.add(stack["name"])
            continue
        if _opaque_runner(stack):
            roots = [quiet._fixed_prefix(pattern) for pattern in stack["tests"]]
            if any(_in_scope_conftest(path, roots) for path in tracked):
                say(f"selection: {stack['name']} full — opaque runner with an in-scope conftest.py")
                full.add(stack["name"])
                continue
        for pattern in stack["tests"]:
            if not _bounded_test_pattern(pattern):
                reason = "is no test-file pattern" if quiet._fixed_prefix(pattern) else "has no fixed prefix"
                say(f"selection: {stack['name']} full — tests glob {pattern} {reason}")
                full.add(stack["name"])
                break
    owner = {p: owners[p][0] for p in nonquiet}
    for path, name in owner.items():
        for stack in stacks:
            if _excluded_by(stack, path):
                full.add(stack["name"])
            if stack["name"] == name and (_convention_file(path) or _runner_config(stack, path)):
                full.add(name)
            if stack["name"] == name and _test_area(stack, path):
                if path not in tracked or _helper(path) or not any(
                        path_matches(g, path) for g in stack["tests"] if _test_file_pattern(g)):
                    full.add(name)
    copies = [{**s, "unmapped": "full", "include_docs": True, "select": None,
               "tests": [g for g in s["tests"] if _test_file_pattern(g)]} for s in stacks]
    # a folder holding only helpers holds no test: plan() never sees them as test files
    collected = {p for p in tracked if not _helper(p)}
    steps = {st["name"]: st for st in plan(
        wt, {**cfg, "stacks": copies}, nonquiet, "branch", tracked=collected, owner=owner,
    )}
    reason, widened, added = _mention_widen(
        wt, commit, cfg, settings, changed, base_tracked, owners, entries=entries, nonquiet=nonquiet,
    )
    if reason:
        raise Unjudgeable(reason)
    full.update(widened)
    pins = _pinned(stacks, changed)
    out: dict = {}
    for s, filtered in zip(stacks, copies, strict=True):
        name = s["name"]
        st = steps[name]
        pinned = sorted(pins.get(name, set()))
        targets = [*st["targets"], *pinned, *added.get(name, ())]
        mine = sorted(p for p, stack_name in owner.items() if stack_name == name)
        if mine and filtered["map"] and not s["select"]:
            inventories = _test_inventory(filtered, base_tracked), _test_inventory(filtered, collected)
            for path in mine:
                if not any(path_captures(entry["from"], path) is not None for entry in filtered["map"]):
                    continue
                mapped = _train_map_targets(filtered, path, base_tracked, collected,
                                            inventories=inventories, tracked_dirs=dirs)
                if mapped is None:
                    notes[name] = "no-base-target"
                    say(f"selection: {name} full — {path} has no test target on the base tree")
                    full.add(name)
                    break
                targets.extend(mapped)
        if name in full or st["unmapped"] or any(not _present(t, tracked, dirs) for t in pinned):
            out[name] = "full"
            continue
        picked = _shadow_dedupe(targets)
        if nested := _nested_runner_config(s, picked, tracked | changed, tracked):
            say(f"selection: {name} full — runner configuration can affect narrowed targets: {nested}")
            out[name] = "full"
            continue
        # a stack with changes and nothing to run there is no selection, it is a gap
        out[name] = "full" if mine and not picked else picked
    return out, notes


def _config_problem(wt: Path, cfg: dict, settings: dict, commit: str, *, armed: bool) -> str | None:
    """Rule 5a: the launching checkout's test map against the combined tree's."""
    if _git_bytes(wt, "cat-file", "-e", f"{commit}:{testing_config.CONFIG}") is None:
        return "the test map is not committed — commit testing.local.json"
    there = testing_config.config_at(wt, commit)
    if there is None:
        return "cannot read testing.local.json on HEAD"
    same_settings = (there.get("train_select") == cfg["train_select"] if armed
                     else testing_config.shadow_settings_at(wt, commit) == settings)
    if there.get("stacks") != cfg["stacks"] or not same_settings:
        return "the train checkout is behind in its test map — fast-forward it"
    return None


def _shadow_dedupe(targets: list[str]) -> list[str]:
    """Each target once, a folder without its trailing slash; a file a selected
    directory holds is dropped."""
    uniq = sorted({t.rstrip("/") for t in targets if t.rstrip("/")})
    dirs = [t + "/" for t in uniq if not Path(t).suffix]
    return [t for t in uniq if not any(t.startswith(d) for d in dirs)]


def _shadow_valid_refs(commit, base) -> bool:
    return all(isinstance(ref, str) and re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", ref)
               for ref in (commit, base))


def shadow_selection(root: Path, commit: str, base: str, cfg: dict,
                     settings: dict, *, say=lambda m: None) -> tuple[dict | None, str, dict]:
    """Compute an observation from the two captured commits."""
    return _select_core(root, commit, base, cfg, settings, say=say, config_tree=commit, armed=False)


def _select_core(root: Path, commit: str, base: str, cfg: dict, settings: dict, *,
                 say: Callable[[str], None], config_tree: str, armed: bool) -> tuple[dict | None, str, dict]:
    if not _shadow_valid_refs(commit, base):
        return None, "invalid commit/base ref", {}
    try:
        changed = paths_in_flight(root, commit, base=base, no_renames=True)
        if changed is None:
            return None, f"git cannot list the changes since {base[:12]}", {}
        if not changed:
            return None, "the combined diff is empty", {}
        if testing_config.CONFIG in changed:
            return None, f"{testing_config.CONFIG} changes the test map", {}
        if problem := _config_problem(root, cfg, settings, commit, armed=armed):
            return None, problem, {}
        cfg = {**cfg, "stacks": [
            {**stack, "config_files": settings["config_files"][stack["name"]]}
            if stack["name"] in settings["config_files"] else stack for stack in cfg["stacks"]
        ]}
        classes = quiet.classify(root, changed, commit, config_tree=config_tree)
        nonquiet = {p for p in changed if classes.get(p) not in (quiet.BOOKKEEPING_CLASS, quiet.INERT_CLASS)}
        entries = _tree_entries(root, commit)
        tracked = set(entries)
        owners = _train_owner_map(cfg["stacks"], nonquiet)
        if problem := _train_triggers(cfg, settings, changed, nonquiet, tracked, owners):
            return None, problem, {}
        base_files = _git_bytes(root, "ls-tree", "-r", "-z", "--name-only", base)
        if base_files is None:
            return None, "git cannot list the base tree", {}
        base_tracked = {os.fsdecode(p) for p in base_files.split(b"\0") if p and not _helper(os.fsdecode(p))}
        selected, notes = _train_plan(root, cfg, settings, changed, nonquiet, tracked, owners, say,
                                      commit=commit, entries=entries, base_tracked=base_tracked)
        if all(value == "full" for value in selected.values()):
            return None, "every stack needs its full run", notes
        if all(value == [] for value in selected.values()):
            return None, "nothing is selected for a change that is not quiet", notes
        return selected, "", notes
    except (Unjudgeable, GitReadError, OSError) as exc:
        return None, str(exc), {}


# The local opt-in and full-run record are shared by all linked worktrees.
ARM_FILE = "process-train/select-arm.json"
RECORD_FILE = f"{NIGHTLY_DIR}/full.json"
STATE_MAX_BYTES = 64 * 1024
NIGHTLY_CERT_WRITER = "test_select --class merge --certify"


def selection_guard(wt: Path) -> bool:
    """Verify the effective hook in the push checkout against the standalone installer."""
    return standalone_guard(wt) is not None


def standalone_guard(wt: Path) -> bytes | None:
    """The exact standalone installer bytes when the effective hook in the push checkout
    is that installer, else None (missing, wrapped, unreadable or another hook)."""
    try:
        from install_hooks import GUARD  # noqa: PLC0415

        raw = _git_bytes(wt, "rev-parse", "--git-path", "hooks/pre-push")
        if not raw:
            return None
        path = (wt / os.fsdecode(raw.removesuffix(b"\n"))).resolve(strict=True)
        if not path.is_file() or not os.access(path, os.X_OK):
            return None
        expected = GUARD.encode("utf-8")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and stream.read(len(expected) + 1) == expected:
                return expected
            return None
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def _selection_hit(root: Path, cfg: dict, tree: str | None, push_range: tuple[str, str]) -> dict | None:
    try:
        old, new = push_range
        if not tree or not _is_ancestor(root, old, new) or old == new or _combined_commit(root) != new:
            return None
        sel = train_selection(root, root, old, cfg, log=lambda line: print(f"test_select: {line}", file=sys.stderr))
        if not sel or not sel.evidence or sel.tree != tree:
            return None
        import receipts  # noqa: PLC0415
        # the pinned range old..new (review B4-r2 #6): a healed, attributed certificate of
        # this selection is read under its own range
        reader = (receipts.reader_of(receipts.touched(root, old, new))
                  if receipts.flags(cfg)["receipt_binding"] else None)
        hit = certificate.find(root, ("merge",), {"merge": sel.evidence}, tree=tree, reader=reader)
        return {**hit, "kind": "merge-select"} if hit and hit.get("evidence") == sel.evidence else None
    except Exception:
        return None


def _state_path(root: Path, name: str) -> Path:
    common = certificate._common(root)
    if common is None:
        raise OSError("git cannot name the common dir")
    return common / name


def _read_state(path: Path) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > STATE_MAX_BYTES:
            raise ValueError("not a bounded regular file")
        data = stream.read(STATE_MAX_BYTES + 1)
    if len(data) > STATE_MAX_BYTES:
        raise ValueError("record exceeds 64 KiB")
    row = json.loads(data)
    if not isinstance(row, dict) or type(row.get("v")) is not int or row["v"] != 1:
        raise ValueError("unknown record version")
    return row


def policy_digest(cfg: dict) -> str:
    fields = {**_policy(cfg), "merge_suite": cfg["merge_suite"], "merge_scope": cfg["merge_scope"]}
    data = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8", "surrogateescape")).hexdigest()


def _read_arm(root: Path) -> dict:
    row = _read_state(_state_path(root, ARM_FILE))
    mode, digest = row.get("mode"), row.get("digest")
    if mode not in ("blind", "off") or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("unknown mode or digest")
    why = row.get("why")
    if not isinstance(why, str) or len(why) > 300 or _shadow_time(row.get("t")) is None:
        raise ValueError("invalid reason or timestamp")
    return row


def arm_state(root: Path, cfg: dict) -> tuple[bool, str, str]:
    try:
        row = _read_arm(root)
        if row["mode"] == "off":
            return False, "off", row["why"] or "disarmed"
        if row["digest"] != policy_digest(cfg):
            return False, "off", "train_select changed since arming — re-arm"
        return True, "blind", row["why"]
    except FileNotFoundError:
        return False, "off", "not armed — `test_select.py arm`"
    except Exception as exc:
        return False, "off", f"unreadable arm record ({exc})"


def _arm_row(mode: str, why: str, digest: str) -> str:
    row = {"v": 1, "mode": mode, "t": _shadow_now().isoformat(), "digest": digest, "why": why[:300]}
    return json.dumps(row, sort_keys=True)


def arm_main(root: Path, args) -> int:
    cfg = testing_config.config_at(root, "HEAD")
    if args.status:
        configured = cfg is not None and "train_select" in cfg
        armed, mode, why = arm_state(root, cfg or {}) if configured else (False, "off", "no committed opt-in")
        problem, rec = _status_record(root)
        age = (time.time() - rec["ended"]) / 3600 if _finite(rec.get("ended")) else None
        print(f"armed: {mode} ({why})")
        print(f"record: {rec.get('result', 'missing')} head {str(rec.get('head') or '?')[:12]}"
              f" age {f'{age:.1f}' if age is not None else '?'} h" + (f" — {problem}" if problem else ""))
        print(f"train_select: {'present' if configured else 'absent'} at HEAD")
        return 0 if armed and problem is None else 1
    try:
        if cfg is None or "train_select" not in cfg:
            raise ValueError("train_select must be configured at HEAD")
        if (root / testing_config.CONFIG).read_bytes() != _git_bytes(root, "show", f"HEAD:{testing_config.CONFIG}"):
            raise ValueError("the working testing.local.json differs from HEAD")
        if not args.without_evidence:
            print("test_select: the shadow cannot prove provenance for this policy; "
                  "use arm --without-evidence --why TEXT", file=sys.stderr)
            return 1
        why = (args.why or "").strip()
        if not why:
            raise ValueError("--without-evidence requires a nonblank --why")
        path = _state_path(root, ARM_FILE)
        atomic_write_text(path, _arm_row("blind", why, policy_digest(cfg)))
    except (OSError, ValueError, GitReadError) as exc:
        print(f"test_select: cannot arm — {exc}", file=sys.stderr)
        return EX_CANNOT_JUDGE
    print("A missed test may fail at the nightly after the merge.")
    print("Intervening integration commits can be suspect.")
    print("Deploy only heads a green full run covers.")
    problem, _ = _status_record(root)
    if problem:
        print(f"test_select: {problem}; non-quiet trains need a fresh full suite", file=sys.stderr)
    return 0


def disarm_main(root: Path, why: str | None) -> int:
    path: Path | str = ARM_FILE
    try:
        path = _state_path(root, ARM_FILE)
        try:
            atomic_write_text(path, _arm_row("off", (why or "").strip(), "0" * 64))
        except OSError:
            path.unlink(missing_ok=True)
    except OSError as exc:
        print(f"test_select: disarm failed for {path} — {exc}", file=sys.stderr)
        return 1
    print("selection disarmed: every train runs the full suite")
    return 0


@dataclass(frozen=True)
class SelectionDecision:
    selection: Selection | None = None
    needs_full: bool = False


def selection_decision(root: Path, wt: Path, base: str, cfg: dict, *,
                       log=None, route=True) -> SelectionDecision:
    """One decision for the train and hook. An unhealthy net owes fresh full proof."""
    if "train_select" not in cfg:
        return SelectionDecision()
    say = log or print

    def off(why: str, *, fresh: bool = False) -> SelectionDecision:
        say(f"selection: off — {why}" + ("; the full suite must run fresh" if fresh else "; the full suite runs"))
        return SelectionDecision(needs_full=fresh)

    armed, _, why = arm_state(root, cfg)
    if not armed:
        return off(why)
    try:
        problem, rec = _record_health(root, cfg, wt=wt, base=base)
        if not problem:
            # The lane is part of the record's health even before policy or scope lookup.
            suffix = certificate.lane_suffix(wt)
            if suffix is None or certificate.split_scope(rec["evidence"])[0] != cfg["merge_suite"] + suffix:
                problem = "the recorded run is of another suite or lane host"
    except Exception as exc:
        return off(f"cannot read full-run health ({exc})", fresh=True)
    if problem:
        return off(problem, fresh=True)
    import receipts  # noqa: PLC0415
    if receipts.flags(cfg)["receipt_binding"] or receipts.binding_at(root):
        # v2.135 I4: a bound reader takes the full-run record only through the one predicate
        # (its attribution, `heal_policy`); a miss owes a fresh full run
        ok, why = receipts.reusable(rec, {})
        if not ok:
            return off(f"the full-run record is {why}", fresh=True)
    if not (route() if callable(route) else route):
        return off("this departure has no supported standalone push guard")
    try:
        commit = _combined_commit(wt)
        selected, why, _ = _select_core(wt, commit, base, cfg, testing_config.train_select_settings(cfg),
                                       say=say, config_tree=commit, armed=True)
        if selected is None:
            return off(why)
        run_evidence = merge_certificate_evidence(wt, cfg)
        if problem := _evidence_problem(cfg, rec, run_evidence):
            return off(problem, fresh=True)
        tree = certificate.evidence_tree(wt)
        if not tree:
            return off("git cannot name the combined tree")
        value = encode_selection(tree, selected)
        if len(value) > SELECT_MAX_BYTES:
            return off("selection exceeds the lane size limit")
        if _combined_commit(wt) != commit:
            return off("the combined commit changed during selection")
        policy = _policy(cfg)
        evidence = certificate.selection_evidence(run_evidence, selected, policy)
        reason = ", ".join(f"{name}: {'full' if targets == 'full' else str(len(targets)) + ' target(s)'}"
                           for name, targets in selected.items())
        say(f"selection: {reason}")
        return SelectionDecision(Selection(selected, {flakes.SELECT_ENV: value}, evidence, policy, reason, tree))
    except (Unjudgeable, GitReadError, OSError, ValueError) as exc:
        return off(str(exc))


def train_selection(root: Path, wt: Path, base: str, cfg: dict, *, log=None) -> Selection | None:
    return selection_decision(root, wt, base, cfg, log=log).selection


def _sha(value: object) -> bool:
    return isinstance(value, str) and _shadow_valid_refs(value, value)


def _resolve(root: Path, name: str) -> str | None:
    out = _git_bytes(root, "rev-parse", "--verify", "-q", f"{name}^{{commit}}")
    return out.decode("ascii").strip() if out else None


def _is_ancestor(root: Path, old: str | None, new: str | None) -> bool:
    return _sha(old) and _sha(new) and _git_bytes(root, "merge-base", "--is-ancestor", old, new) is not None


def _integration_tip(root: Path) -> tuple[str | None, str | None]:
    import train  # noqa: PLC0415

    local = train.local_integration(root)
    if not local:
        return None, None
    ref = f"refs/remotes/origin/{local}"
    return ref, _resolve(root, ref)


def read_record(root: Path) -> dict | None:
    try:
        row = _read_state(_state_path(root, RECORD_FILE))
    except (OSError, ValueError, RecursionError):
        return None
    if row.get("result") not in VERDICTS:
        return None
    if row.get("result") == "green" and (not _sha(row.get("head")) or not _finite(row.get("ended"))):
        return None
    return row


def _finite(value: object) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _known_stages(value) -> set[str] | None:
    if isinstance(value, list) and value and all(isinstance(s, str) and testing_config.STAGE_NAME.fullmatch(s)
                                                  for s in value) and len(set(value)) == len(value):
        return set(value)
    return None


def _baseline(record: dict | None) -> dict:
    if not record:
        return {}
    if record.get("result") == "running":
        base = record.get("baseline")
        return base if isinstance(base, dict) else {}
    return {k: record.get(k) for k in ("head", "ended", "result")}


def _green_refusal(root: Path, base: dict, head: str, started: float, cert_time: float) -> str | None:
    bhead = base.get("head")
    if _sha(bhead) and bhead != head and not _is_ancestor(root, bhead, head):
        _, integration = _integration_tip(root)
        if integration is None or _is_ancestor(root, bhead, integration):
            return f"an older run never overwrites a newer record ({bhead[:12]})"
    ended = base.get("ended")
    if _finite(ended) and (cert_time < ended or (base.get("result") != "green" and started <= ended)):
        return "a run older than the last full verdict does not clear it"
    return None


def record_full_run(root: Path, tree: str, evidence: str | None, verdict: str, *,
                    head: str | None = None, ref: str | None = None, started: float | None = None,
                    writer: str = NIGHTLY_WRITER, if_running: float | None = None,
                    proved_stages: list[str] | None = None) -> bool:
    """Serialize full-run verdicts. Only current all-stage proof can move the green boundary."""
    from process_git import FileLock  # noqa: PLC0415

    def refuse(why: str) -> bool:
        print(f"test_select: full-run record not written — {why}", file=sys.stderr)
        return False

    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    head = head or _resolve(root, "HEAD")
    if not _sha(head):
        return refuse("git cannot name the attempted commit")
    path = _state_path(root, RECORD_FILE)
    with FileLock(path.parent / ".lock"):
        old = read_record(root) or {}
        if if_running is not None and not (
            old.get("result") == "running" and old.get("started") == if_running
            and old.get("head") == head and old.get("tree") == tree and old.get("writer") == writer
            and old.get("ref") == ref
        ):
            return refuse("another writer recorded since this run started")
        baseline = _baseline(old)
        previous = old.get("green_head")
        ended = time.time()
        stages = certificate.split_scope(evidence)[1] if evidence is not None else None
        row = {"v": 1, "result": verdict, "ref": ref, "head": head, "tree": tree, "started": started,
               "ended": ended, "writer": writer, "evidence": evidence, "stages": sorted(stages) if stages else None,
               "green_head": previous if _sha(previous) else None}
        if verdict == "running":
            row.update(ended=None, baseline=baseline)
        elif verdict == "green":
            if evidence is None or certificate.is_selected(evidence):
                return refuse("a green record requires unselected evidence")
            cfg = testing_config.config_at(root, head)
            declared = (cfg or {}).get("train_select", {}).get("full_stages")
            if stages is None or _known_stages(proved_stages) != stages or _known_stages(declared) != stages:
                return refuse("fresh coverage of every declared stage is required")
            cert = certificate.find(root, ("merge",), {"merge": evidence}, tree=tree)
            cert_writer = NIGHTLY_CERT_WRITER if writer == NIGHTLY_WRITER else writer
            if (not cert or not _finite(started) or not _finite(cert.get("time")) or cert["time"] < started
                    or cert.get("head") != head or cert.get("evidence") != evidence or cert.get("writer") != cert_writer
                    or (cert.get("retried") and not (cert.get("reason") == "load" and cert["retried"] == ["suite"]))):
                return refuse("no fresh full merge certificate of this attempt")
            if why := _green_refusal(root, baseline, head, started, cert["time"]):
                return refuse(why)
            row.update(ended=cert["time"], green_head=head, proved_stages=sorted(stages))
            if isinstance(cert.get("attribution"), dict):
                # v2.135 I4: the certificate's attribution, in this same atomic write
                row["attribution"] = cert["attribution"]
        else:
            bhead = baseline.get("head")
            if bhead != head and _is_ancestor(root, head, bhead) and _is_ancestor(root, bhead, _integration_tip(root)[1]):
                row["head"] = bhead  # an adverse attempt on an older base keeps the newer boundary
        atomic_write_text(path, json.dumps(row, sort_keys=True))
    return True


def _record_health(root: Path, cfg: dict, *, wt: Path | None = None, base: str | None = None,
                   now: float | None = None, record: dict | None = None) -> tuple[str | None, dict]:
    rec = (read_record(root) if record is None else record) or {}
    if not rec:
        return "no readable full run on record (`test_select.py nightly`)", rec
    if rec["result"] != "green":
        return f"the last full run is {rec['result']}", rec
    now = time.time() if now is None else now
    ended = rec["ended"]
    if ended > now + FUTURE_SKEW_S:
        return "the record is dated in the future", rec
    if now - ended > cfg["train_select"]["max_age_hours"] * 3600:
        return f"the last green full run is {(now - ended) / 3600:.1f} h old", rec
    if not _is_ancestor(wt or root, rec["head"], base or _integration_tip(root)[1]):
        return "the recorded head is not an ancestor of the integration branch here", rec
    evidence = rec.get("evidence")
    if not isinstance(evidence, str) or certificate.is_selected(evidence):
        return "the record has no full evidence", rec
    suite, stages = certificate.split_scope(evidence)
    declared = set(cfg["train_select"]["full_stages"])
    if rec.get("green_head") != rec["head"] or stages != declared or _known_stages(rec.get("proved_stages")) != declared:
        return "the record does not prove every declared stage", rec
    command = cfg["merge_suite"]
    if suite != command and not suite.startswith(command + "\nlanes="):
        return "the recorded run is of another suite", rec
    return None, rec


def _evidence_problem(cfg: dict, rec: dict, now_ev: str | None) -> str | None:
    if now_ev is None:
        return "the evidence of this tree is unknown (a lane host, or merge_scope)"
    rec_suite, _ = certificate.split_scope(rec["evidence"])
    now_suite, now_stages = certificate.split_scope(now_ev)
    if rec_suite != now_suite:
        return "the recorded run is of another suite or lane host"
    if not now_stages or not now_stages <= set(cfg["train_select"]["full_stages"]):
        return "the record lacks stages required on this tree"
    return None


def _status_record(root: Path) -> tuple[str | None, dict]:
    _, tip = _integration_tip(root)
    cfg = testing_config.config_at(root, tip) if tip else None
    if not cfg or "train_select" not in cfg:
        return "no committed train_select at the origin integration tip", read_record(root) or {}
    return _record_health(root, cfg, base=tip)


def _nightly_timeout(cfg: dict | None) -> float:
    from train import DEFAULT_SUITE_TIMEOUT  # noqa: PLC0415

    return (cfg or {}).get("merge_suite_timeout", DEFAULT_SUITE_TIMEOUT)


def _nightly_observation(job: str) -> dict:
    epoch, nanos = divmod(time.time_ns(), 1_000_000_000)
    started = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).astimezone().replace(microsecond=nanos // 1_000)
    at = started.isoformat()
    return {"kind": "nightly", "job": job, "attempt": f"nightly:{job}:{epoch}.{nanos:09d}:{os.getpid()}",
            "at": at, "started_at": at, "local_date": started.date().isoformat(),
            "head": None, "result": "error"}


def _record_nightly(root: Path, row: dict) -> None:
    try:
        try:
            from observe_events import record_row  # noqa: PLC0415
        except ImportError:
            return  # the optional telemetry module (or its newer record API) is absent
        record_row(root, "nightly", row)
    except Exception as exc:  # an observation must not change the nightly verdict or exit
        print(f"test_select: nightly observation {row['attempt']} could not be recorded — {exc}",
              file=sys.stderr)


def _nightly_job(root: Path, job: str, cmd: list[str]) -> int:
    row = _nightly_observation(job)
    try:
        try:
            cfg = testing_config.load(root)
            rc = run_isolated(cmd, cwd=root, timeout=_nightly_timeout(cfg)).returncode
        except OSError as exc:
            row["result"] = "launch-failed"
            print(f"test_select: nightly {job} — cannot launch: {exc}", file=sys.stderr)
            return 127
        except subprocess.TimeoutExpired as exc:
            row["result"] = "aborted"
            print(f"test_select: nightly {job} — timed out after {exc.timeout:g} s", file=sys.stderr)
            return EX_TEMPFAIL
        except KeyboardInterrupt:
            row["result"] = "aborted"
            raise
        row["result"] = "green" if rc == 0 else "aborted" if rc == EX_TEMPFAIL or rc < 0 else "red"
        return 128 - rc if rc < 0 else rc
    finally:
        _record_nightly(root, row)


def nightly(root: Path, *, status: bool) -> int:
    import train  # noqa: PLC0415

    if status:
        problem, rec = _status_record(root)
        print(f"test_select: nightly record — {rec.get('result', 'missing')}, "
              f"head {str(rec.get('head') or '?')[:12]}"
              + (f"; {problem}" if problem else "; healthy"))
        return 1 if problem else 0
    observation = _nightly_observation("full")
    try:
        if train._refuse_git_overrides():
            observation["result"] = "refused"
            return EX_CANNOT_JUDGE
        try:
            with train._TrainLock(root):
                return _nightly_locked(root, train, observation)
        except train._TrainBusy as exc:
            observation["result"] = "busy"
            print(f"test_select: nightly — {exc}", file=sys.stderr)
            return EX_TEMPFAIL
        except (OSError, RuntimeError, GitReadError, ValueError) as exc:
            observation["result"] = "error"
            print(f"test_select: nightly — {exc}", file=sys.stderr)
            return EX_CANNOT_JUDGE
    finally:
        _record_nightly(root, observation)


def _nightly_locked(root: Path, train, observation: dict) -> int:
    def refuse(why: str) -> int:
        observation["result"] = "refused"
        print(f"test_select: nightly — {why}; nothing ran, nothing recorded", file=sys.stderr)
        return EX_CANNOT_JUDGE

    local = train.local_integration(root)
    if not local or train._out(root, "symbolic-ref", "--short", "HEAD") != local:
        return refuse("run from the integration branch in the train checkout")
    if problem := train._train_location(root) or certificate.clean_tree_problem(root):
        return refuse(problem)
    ref = f"refs/remotes/origin/{local}"
    fetched = train._git(root, "fetch", "--no-tags", "origin", f"+refs/heads/{local}:{ref}")
    if fetched.returncode:
        return refuse(f"cannot fetch origin/{local}: {fetched.stderr.strip()}")
    pinned_ref, tip = _integration_tip(root)
    cfg = testing_config.config_at(root, tip) if tip and pinned_ref == ref else None
    if not cfg or "train_select" not in cfg:
        return refuse(f"no readable committed train_select at {ref}")
    merged = train._git(root, "merge", "--ff-only", "--no-overwrite-ignore", tip)
    if merged.returncode or _resolve(root, "HEAD") != tip:
        return refuse(f"cannot safely fast-forward to {tip}: {merged.stderr.strip()}")
    if problem := certificate.clean_tree_problem(root) or certificate.env_problem(cfg["certificate_env"]):
        return refuse(problem)
    tree = certificate.evidence_tree(root)
    if not tree:
        return refuse("git cannot name the tree")
    timeout = _nightly_timeout(cfg)
    started = time.time()
    keys = {"head": tip, "ref": ref, "started": started}
    if not record_full_run(root, tree, None, "running", **keys):
        return refuse("cannot publish the running record")

    observation["head"] = tip
    verdict, evidence, proof, rc = "unjudged", None, None, EX_CANNOT_JUDGE
    suite_error = False
    try:
        out: list[tuple[str, list[str]]] = []
        os.environ.pop(flakes.SELECT_ENV, None)
        rc = run(root, {**cfg, "red_ids": []}, set(), "merge", certify=True, lookup=False, certified=out,
                 timeout=timeout, full_head=tip)
        if rc == 0 and out:
            verdict = "green"
            evidence, proof = out[-1]
        elif rc == 1:
            verdict = "red"
            evidence = certificate.run_evidence(root, cfg["merge_suite"], cfg["merge_scope"])
    except Exception as exc:
        suite_error = True
        print(f"test_select: nightly — suite could not be judged ({exc})", file=sys.stderr)
    finally:
        if not record_full_run(root, tree, evidence, verdict, **keys, if_running=started, proved_stages=proof):
            rc = EX_CANNOT_JUDGE
            if verdict == "green":
                record_full_run(root, tree, None, "unjudged", **keys, if_running=started)
            verdict = "unjudged"
    observation["result"] = "error" if suite_error else verdict
    print(f"test_select: nightly — {verdict}" + (", recorded" if verdict in ("green", "red") else ""))
    return (0 if verdict == "green" else 1 if verdict == "red"
            else EX_TEMPFAIL if rc == EX_TEMPFAIL else EX_CANNOT_JUDGE)


def _selection_finding(kind: str, severity: str, because: str) -> dict:
    return {"kind": f"selection-{kind}", "severity": severity, "what": "Armed test selection", "because": because}


def _suspect_range(root: Path, green: str | None, tip: str | None) -> tuple[int | None, str]:
    if _is_ancestor(root, green, tip):
        count = _git_bytes(root, "rev-list", "--first-parent", "--count", f"{green}..{tip}")
        if count is not None and count.strip().isdigit():
            return int(count), f"{green}..{tip}"
    return None, "suspect range unknown" + (f" at {tip}" if tip else "")


def selection_findings(root: Path) -> list[dict]:
    """Read the train home's records and one pinned origin tip. Never run the scope command."""
    try:
        arm_path, record_path = (_state_path(root, name) for name in (ARM_FILE, RECORD_FILE))
    except OSError:
        return []
    has_arm, has_record = os.path.lexists(arm_path), os.path.lexists(record_path)
    _, tip = _integration_tip(root)
    cfg = testing_config.config_at(root, tip) if tip else None
    rec = read_record(root) if has_record else None
    out = []
    finding = _selection_finding
    verdict = (rec or {}).get("result")
    started = (rec or {}).get("started")
    now = time.time()
    running_late = verdict == "running" and (not _finite(started) or now - started > _nightly_timeout(cfg) + 3600)
    if verdict in ("red", "unjudged") or running_late:
        count, span = _suspect_range(root, rec.get("green_head"), tip)
        why = span if count is None else f"{count} first-parent commits are suspect ({span})"
        out.append(finding("suspect", "high", f"{why}; last full verdict {verdict}"))
    armed = False
    if has_arm:
        if cfg and "train_select" in cfg:
            armed, _, arm_why = arm_state(root, cfg)
            if arm_why.startswith("unreadable arm record"):
                out.append(finding("arm-unreadable", "medium", arm_why))
        else:
            try:
                _read_arm(root)
            except (OSError, ValueError, RecursionError) as exc:
                out.append(finding("arm-unreadable", "medium", f"unreadable arm record ({exc})"))
    if cfg is None:
        if has_arm or has_record:
            out.append(finding("config-unreadable", "medium", "Cannot read committed config at the origin integration tip"))
        return out
    if "train_select" not in cfg:
        return out
    if not has_arm:
        out.append(finding("not-armed-here", "medium", "No arm record in this git common directory"))
    problem, _ = _record_health(root, cfg, base=tip, now=now, record=rec or {})
    if armed and not rec:
        out.append(finding("net-missing", "medium", problem))
    elif armed and problem and verdict == "green":
        expired = now - rec["ended"] > cfg["train_select"]["max_age_hours"] * 3600
        out.append(finding("net-stale" if expired else "net-incompatible", "medium", problem))
    elif not problem:
        count, span = _suspect_range(root, rec["green_head"], tip)
        if count:
            out.append(finding("unverified", "low", f"{count} first-parent commits since the last full green ({span})"))
    return out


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
    value = os.environ.get(flakes.SELECT_ENV, "")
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
        print(f"test_select: warning — {flakes.SELECT_ENV} ignored ({exc}); {stack} runs in full",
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



SHADOW_WORKER_CAP_S = 120
SHADOW_WORKER_AS_BYTES = 1 << 30
SHADOW_KEEP_DAYS = 90
SHADOW_CODE_DAYS = 1
SHADOW_STORE_BYTES = 16 << 20
SHADOW_STORE = "select-shadow.jsonl"
SHADOW_JOBS = "shadow-jobs"
SHADOW_STATE = "shadow-state"
SHADOW_LEASE = "shadow-worker.lock"
SHADOW_JOB_STEM = re.compile(r"[A-Za-z0-9_-]+")
SHADOW_MISSES = ("confirmed", "flake", "load", "unconfirmed")
SHADOW_ENVIRONMENT_PATHS = ("environment", "disk-full", "suite-aborted", "load")


def _shadow_class(red_path: str | None) -> str:
    if red_path == "none-survived" or (red_path or "").startswith("dropped:"):
        return "confirmed"
    if red_path in {"flaky", "gate-flaky", "green"}:
        return "flake"
    if red_path in {"load", "load-stop"}:
        return "load"
    return "unconfirmed"


def _shadow_red_path(node: str, rootdir: str) -> str | None:
    # Parametrization belongs to the test name after ::. Brackets in the file
    # path can be literal directory names.
    file, sep, _ = node.partition("::")
    path = posixpath.normpath(posixpath.join(rootdir, file))
    return path if sep and file and path not in {".", ".."} and not path.startswith(("/", "../")) else None


def _shadow_coverage(red_tests, sources: list[dict], ids_cut: bool) -> str | None:
    if isinstance(red_tests, str):
        return red_tests
    if not isinstance(red_tests, dict):
        return "no red ids"
    if reason := red_tests.get("reason"):
        return reason
    stages = red_tests.get("stages") or []
    for stage in stages:
        expected = [s for s in sources if s.get("stage") == stage]
        if not expected:
            return f"red stage {stage} has no id source"
        for source in expected:
            if source.get("reason"):
                return f"red stage {stage}: {source['reason']}"
            if not isinstance(source.get("ids"), list) or not source["ids"]:
                return f"red stage {stage} has no ids"
    if ids_cut:
        return "ids cut"
    return None if stages else "no red ids"


def shadow_compare(selected, stacks, tracked, red_tests, red_path, ids_cut) -> dict:
    """Compare every available red id, even when the observation is incomplete."""
    sources = [s for s in red_tests.get("sources", []) if isinstance(s, dict)] if isinstance(red_tests, dict) else []
    reason = _shadow_coverage(red_tests, sources, ids_cut)
    tests = [(node, source.get("rootdir") or ".") for source in sources
             if isinstance(source.get("ids"), list) for node in source["ids"] if isinstance(node, str)]
    if not tests and reason is None:
        reason = "no red ids"
    classification = _shadow_class(red_path)
    held = narrowed = unowned = missed_n = 0
    missed = []
    selected_stacks = selected or {}
    targets = [target for value in selected_stacks.values() if isinstance(value, list) for target in value]
    for node, rootdir in tests:
        path = _shadow_red_path(node, rootdir)
        owners = _train_owner_map(stacks, {path})[path] if path else []
        test_owners = [s["name"] for s in stacks if path and _is_test(s, path)]
        names = set(owners)
        names.update(test_owners)
        full_owners = test_owners or [
            s["name"] for s in stacks
            if path and any(path == p or path_matches(p, path) for p in s["paths"])
            and not _excluded_by(s, path)
        ]
        if any(isinstance(selected_stacks.get(name), list) for name in names):
            narrowed += 1
        held_by_full = full_owners and all(selected_stacks.get(name) == "full" for name in full_owners)
        if selected is None or held_by_full or (names and any(_dir_contains(target, path) for target in targets)):
            held += 1
            continue
        if not names:
            unowned += 1
        missed_n += 1
        if len(missed) < 50:
            missed.append({"id": node, "path": path, "class": classification, "unowned": not names})
    return {"red": {"known": reason is None, "reason": reason, "n": len(tests), "n_narrowed": narrowed},
            "held": held, "missed_n": missed_n, "missed_by_class": {classification: missed_n} if missed_n else {},
            "unowned_n": unowned, "missed": missed}


def _shadow_dir(root: Path) -> Path:
    result = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=root, env=git_environment(),
                            capture_output=True, check=True, timeout=10)
    return root / os.fsdecode(result.stdout.rstrip(b"\n")) / "process-train"


def _shadow_lock(path: Path, *, nonblocking=False):
    import fcntl  # noqa: PLC0415

    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path.name} is not a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        return os.fdopen(fd, "r+b")
    except BaseException:
        os.close(fd)
        raise


def _shadow_time(value) -> dt.datetime | None:
    try:
        stamp = dt.datetime.fromisoformat(value)
        return stamp.astimezone(dt.timezone.utc) if stamp.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def _shadow_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _shadow_reader(path: Path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path.name} is not a regular file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _shadow_lines(path: Path, *, strict=False, with_bytes=False) -> list:
    """Keep unreadable or malformed rows visible to the summary."""
    try:
        try:
            stream = _shadow_reader(path)
        except FileNotFoundError:
            return []
        with stream:
            rows = []
            for line in stream:
                try:
                    row = json.loads(line) if line.endswith(b"\n") else None
                except (ValueError, RecursionError):
                    row = None
                parsed = row if isinstance(row, dict) else None
                rows.append((line, parsed) if with_bytes else parsed)
            return rows
    except OSError:
        if strict:
            raise
        return [None]


def _shadow_job(path: Path) -> dict:
    with _shadow_reader(path) as stream:
        raw = json.loads(stream.read(SHADOW_STORE_BYTES))
    if (not isinstance(raw, dict) or raw.get("id") != path.stem or raw.get("kind") != "job"
            or raw.get("v") != 1 or _shadow_time(raw.get("t")) is None
            or not isinstance(raw.get("departure_id"), str) or type(raw.get("round")) is not int
            or not isinstance(raw.get("settings"), dict)
            or ("selected" in raw and raw["selected"] is not True)):
        raise ValueError("unreadable shadow job")
    return raw


def _shadow_state(folder: Path, ident: str) -> str:
    try:
        with _shadow_reader(folder / SHADOW_STATE / ident) as stream:
            return stream.read(80).decode()
    except (OSError, UnicodeError):
        return ""


def _shadow_write_state(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "wb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular shadow marker")
        os.ftruncate(fd, 0)
        stream.write(value.encode("ascii"))


def _shadow_result_row(row) -> bool:
    return (isinstance(row, dict) and isinstance(row.get("id"), str)
            and row.get("kind") in ("result", "error") and _shadow_time(row.get("t")) is not None
            and (row.get("red_path") is None or isinstance(row.get("red_path"), str)))


def _shadow_results(rows) -> dict:
    results = {}
    for row in rows:
        if _shadow_result_row(row):
            results.setdefault(row["id"], row)
    return results


def _shadow_encode(row: dict) -> bytes:
    return (json.dumps(row, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def _shadow_real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def _shadow_retire_job(folder: Path, path: Path) -> None:
    if not _shadow_real_dir(folder / SHADOW_JOBS):
        return
    state_dir = folder / SHADOW_STATE
    slots = state_dir / "slots"
    if _shadow_real_dir(state_dir) and _shadow_real_dir(slots):
        with contextlib.suppress(FileNotFoundError):
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                for slot in slots.iterdir():
                    with contextlib.suppress(FileNotFoundError):
                        if os.path.samestat(info, slot.lstat()):
                            # Release the slot first so an interruption leaves the job available for cleanup.
                            slot.unlink()
                            break
    path.unlink(missing_ok=True)
    if SHADOW_JOB_STEM.fullmatch(path.stem) and _shadow_real_dir(state_dir):
        (state_dir / path.stem).unlink(missing_ok=True)


def _shadow_append(folder: Path, row: dict, *, job_path: Path | None = None) -> None:
    with _shadow_lock(folder / "select-shadow.lock"):
        path = folder / SHADOW_STORE
        payload = _shadow_encode(row)
        try:
            existing = _shadow_reader(path)
        except FileNotFoundError:
            pass
        else:
            with existing:
                end = existing.seek(0, os.SEEK_END)
                separator = end > 0 and os.pread(existing.fileno(), 1, end - 1) != b"\n"
            limit = SHADOW_STORE_BYTES - len(payload) - separator
            if end > limit:
                _shadow_trim_rows(path, _shadow_now(), limit=limit)
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("not a regular shadow store")
            end = os.lseek(fd, 0, os.SEEK_END)
            if end and os.pread(fd, 1, end - 1) != b"\n":
                # Preserve a torn line as reportable evidence and frame the new row.
                payload = b"\n" + payload
            if os.write(fd, payload) != len(payload):
                os.ftruncate(fd, end)
                raise OSError("short shadow result write")
        finally:
            os.close(fd)
        if job_path is not None:
            with contextlib.suppress(OSError):
                _shadow_retire_job(folder, job_path)


def _shadow_trim_rows(path: Path, now: dt.datetime, *, limit: int | None = None) -> None:
    if limit is None:
        limit = SHADOW_STORE_BYTES
    cutoff = now - dt.timedelta(days=SHADOW_KEEP_DAYS)
    lines = _shadow_lines(path, strict=True, with_bytes=True)
    retained = [(raw, row) for raw, row in lines if (_shadow_time((row or {}).get("t")) or cutoff) >= cutoff]
    total = sum(len(raw) for raw, _ in retained)
    if total <= limit and len(retained) == len(lines):
        return
    keep = 0
    while total > limit and keep < len(retained):
        total -= len(retained[keep][0])
        keep += 1
    temp = path.with_suffix(".tmp")
    temp.unlink(missing_ok=True)
    try:
        with temp.open("xb") as stream:
            stream.writelines(raw for raw, _ in retained[keep:])
        # Retire jobs before publishing the byte eviction so an interrupted
        # rewrite cannot leave an evicted job available for recomputation.
        for _, row in retained[:keep]:
            ident = (row or {}).get("id")
            if isinstance(ident, str) and SHADOW_JOB_STEM.fullmatch(ident):
                _shadow_retire_job(path.parent, path.parent / SHADOW_JOBS / f"{ident}.json")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _shadow_trim(folder: Path, now: dt.datetime) -> None:
    cutoff = now - dt.timedelta(days=SHADOW_KEEP_DAYS)
    stranded_before = (now - dt.timedelta(hours=1)).timestamp()
    with _shadow_lock(folder / "select-shadow.lock"):
        _shadow_trim_rows(folder / SHADOW_STORE, now)
        jobs = folder / SHADOW_JOBS
        if not _shadow_real_dir(jobs):
            return
        for path in jobs.glob("*.json"):
            with contextlib.suppress(FileNotFoundError):
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                try:
                    stamp = _shadow_time(_shadow_job(path)["t"])
                except (OSError, ValueError, RecursionError):
                    stamp = dt.datetime.fromtimestamp(info.st_mtime, dt.timezone.utc)
                if stamp < cutoff:
                    _shadow_retire_job(folder, path)
        # A slot is a hard link to its job. Expire stranded temporaries before
        # freeing the corresponding slots, and never free a slot with a live job.
        for temp in jobs.glob(".*.json.tmp"):
            with contextlib.suppress(FileNotFoundError):
                info = temp.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_mtime < stranded_before:
                    temp.unlink(missing_ok=True)
        state_dir = folder / SHADOW_STATE
        slots = state_dir / "slots"
        if not _shadow_real_dir(state_dir) or not _shadow_real_dir(slots):
            return
        for slot in slots.glob("*"):
            with contextlib.suppress(FileNotFoundError):
                info = slot.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_mtime < stranded_before:
                    slot.unlink(missing_ok=True)


def _shadow_observe(root: Path, job: dict, row: dict) -> dict:
    start = time.monotonic()
    commit, base = job.get("commit"), job.get("base")
    if not _shadow_valid_refs(commit, base):
        raise ValueError("invalid commit/base ref")
    if "selected" in job:
        if job["selected"] is not True:
            raise ValueError("invalid selected flag in the shadow job")
        return {**row, "selection": "skipped", "off_reason": "the round ran under an armed selection"}
    settings = job["settings"]
    if "error" in settings:
        return {**row, "selection": "config-error", "off_reason": str(settings["error"])[:300]}
    if not job.get("suite_ran"):
        return {**row, "selection": "skipped"}
    cfg = job["cfg"]
    selected, reason, notes = shadow_selection(root, commit, base, cfg, settings)
    tracked = set(_tree_entries(root, commit))
    stats = {}
    test_files = selected_files = 0
    for stack in cfg["stacks"]:
        name = stack["name"]
        files, _ = _test_inventory(stack, tracked)
        value = selected[name] if selected is not None else "full"
        if value == "full":
            detail = {"value": "full", "why": notes.get(name, "policy-full" if selected else reason)}
            count = len(files)
        else:
            count = sum(any(_dir_contains(target, file) for target in value) for file in files)
            detail = {"value": "targets", "targets": len(value), "files": count}
        stats[name] = {**detail, "test_files": len(files)}
        selected_files += count
        test_files += len(files)
    suite_s = job.get("suite_s") or 0
    return {**row, "selection": "on" if selected is not None else "off", "off_reason": reason or None,
            "stacks": stats, "selected_files": selected_files, "test_files": test_files, "suite_s": suite_s,
            "saved_s_est": round(suite_s * (1 - selected_files / test_files), 1) if selected is not None and test_files else 0,
            "compute_s": round(time.monotonic() - start, 3),
            **shadow_compare(selected, cfg["stacks"], tracked, job.get("red_tests"), job.get("red_path"),
                             job.get("ids_cut", False))}


def _shadow_work(root: Path, folder: Path) -> int:
    jobs = folder / SHADOW_JOBS
    if not _shadow_real_dir(jobs):
        return 0
    state_dir = folder / SHADOW_STATE
    with contextlib.suppress(FileExistsError):
        state_dir.mkdir()
    if not _shadow_real_dir(state_dir):
        return 0
    with _shadow_lock(folder / "select-shadow.lock"):
        results = _shadow_results(_shadow_lines(folder / SHADOW_STORE, strict=True))
        # A kill after append can leave a completed job and its slot on disk.
        for path in jobs.glob("*.json"):
            if _shadow_round_key(results.get(path.stem, {})) is not None:
                _shadow_retire_job(folder, path)
    seen = set(results)
    _shadow_trim(folder, _shadow_now())
    active_name = os.environ.get("_PROCESS_SHADOW_ACTIVE")
    active = Path(active_name) if active_name else None
    while path := next((p for p in sorted(jobs.glob("*.json")) if p.stem not in seen), None):
        ident = path.stem
        seen.add(ident)
        now = _shadow_now()
        row = {"v": 1, "kind": "result", "id": ident, "t": now.isoformat(), "departure_id": None, "round": None}
        started = None
        job = None
        try:
            if not SHADOW_JOB_STEM.fullmatch(ident):
                raise ValueError("invalid job stem")
            state = state_dir / ident
            previous = _shadow_state(folder, ident)
            if previous.startswith("unfinished:") or previous == "unfinished, not retried":
                continue
            if previous == "started":
                _shadow_write_state(state, "unfinished, not retried")
                continue
            job = _shadow_job(path)
            row.update(t=job["t"], red_path=job.get("red_path"), departure_id=job["departure_id"],
                       round=job["round"], run=job.get("run"))
            # The boot can put its interrupted job back in pending on a load cut.
            if active is not None:
                active.write_text(ident, encoding="ascii")
            _shadow_write_state(state, "started")
            started = state
            result = _shadow_observe(root, job, row)
        except Exception as exc:
            result = {**row, "kind": "error", "why": (str(exc) or type(exc).__name__)[:300]}
        try:
            _shadow_append(folder, result, job_path=path if job is not None else None)
        except OSError:
            if started is not None:
                with contextlib.suppress(OSError):
                    _shadow_write_state(started, "unfinished, not retried")
        if active is not None:
            active.unlink(missing_ok=True)
    _shadow_trim(folder, _shadow_now())
    return 0


def _shadow_alarm(_signum, _frame):
    os.killpg(os.getpgrp(), signal.SIGKILL)


def _shadow_leased(root: Path, fd: int) -> int:
    import fcntl  # noqa: PLC0415
    import resource  # noqa: PLC0415

    deadline = float(os.environ["_PROCESS_SHADOW_DEADLINE"])
    remaining = min(SHADOW_WORKER_CAP_S, deadline - time.monotonic())
    if not math.isfinite(remaining) or remaining <= 0 or os.getsid(0) != os.getpid():
        return 0
    signal.signal(signal.SIGALRM, _shadow_alarm)
    signal.setitimer(signal.ITIMER_REAL, remaining)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
    try:
        with os.fdopen(fd, "r+b") as lease:
            soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            limit = min(SHADOW_WORKER_AS_BYTES, hard) if hard != resource.RLIM_INFINITY else SHADOW_WORKER_AS_BYTES
            soft = min(soft, limit) if soft != resource.RLIM_INFINITY else limit
            resource.setrlimit(resource.RLIMIT_AS, (soft, limit))
            # Keep Git's pack mappings and delta cache within the worker's address space.
            limits = (("core.packedGitWindowSize", "32m"), ("core.packedGitLimit", "256m"),
                      ("core.deltaBaseCacheLimit", "64m"))
            count = int(os.environ.get("GIT_CONFIG_COUNT") or "0")
            for index, (key, value) in enumerate(limits, start=count):
                os.environ[f"GIT_CONFIG_KEY_{index}"] = key
                os.environ[f"GIT_CONFIG_VALUE_{index}"] = value
            os.environ["GIT_CONFIG_COUNT"] = str(count + len(limits))
            if parameters := os.environ.get("GIT_CONFIG_PARAMETERS"):
                # Git gives inherited -c arguments precedence over GIT_CONFIG_COUNT.
                overrides = " ".join(f"'{key}'='{value}'" for key, value in limits)
                os.environ["GIT_CONFIG_PARAMETERS"] = f"{parameters} {overrides}"
            folder = _shadow_dir(root)
            if not os.path.samestat(os.fstat(lease.fileno()), (folder / SHADOW_LEASE).lstat()):
                return 0
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _shadow_work(root, folder)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def shadow_compute(root: Path) -> int:
    """Use the inherited lease, or run a direct invocation in its own session."""
    try:
        if inherited := os.environ.get("_PROCESS_SHADOW_LEASE_FD"):
            return _shadow_leased(root, int(inherited))
        folder = _shadow_dir(root)
        folder.mkdir(exist_ok=True)
        with _shadow_lock(folder / SHADOW_LEASE, nonblocking=True) as lease:
            fd = lease.fileno()
            env = git_environment()
            env.update(_PROCESS_SHADOW_LEASE_FD=str(fd),
                       _PROCESS_SHADOW_DEADLINE=str(time.monotonic() + SHADOW_WORKER_CAP_S))
            env.pop("_PROCESS_SHADOW_ACTIVE", None)
            with subprocess.Popen([sys.executable, "-I", __file__, "shadow-compute", "--root", str(root)],
                                  env=env, pass_fds=(fd,), start_new_session=True) as child:
                try:
                    child.wait(timeout=SHADOW_WORKER_CAP_S)
                finally:
                    if child.poll() is None:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(child.pid, signal.SIGKILL)
        return 0
    except (ImportError, OSError, ValueError, KeyError, subprocess.SubprocessError):
        return 0


def _shadow_compute_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="test_select.py shadow-compute")
    parser.add_argument("--root", type=Path, required=True)
    return shadow_compute(parser.parse_args(argv).root.resolve())


def _shadow_round_key(row: dict) -> tuple[str, int] | None:
    departure, number = row.get("departure_id"), row.get("round")
    if isinstance(departure, str) and type(number) is int:
        return departure, number
    return None


def shadow_summary(jobs, rows, phases, now, days) -> dict:
    """Summarize the observation window and the coverage gaps visible in it."""
    cutoff = now - dt.timedelta(days=days)
    stale = now - dt.timedelta(hours=1)
    job_times = [stamp for j in jobs if isinstance(j, dict) and (stamp := _shadow_time(j.get("t")))]
    row_times = [stamp for r in rows if isinstance(r, dict) and (stamp := _shadow_time(r.get("t")))]
    oldest = min(job_times + row_times, default=None)
    departures = sorted(
        ((stamp, p) for p in phases if isinstance(p, dict) and p.get("shadow") is True
         and (stamp := _shadow_time(p.get("ended")))),
        key=lambda pair: pair[0],
    )
    opted_in = departures[0][0] if departures else None
    window = {j["id"]: j for j in jobs if isinstance(j, dict) and isinstance(j.get("id"), str)
              and (_shadow_time(j.get("t")) or dt.datetime.min.replace(tzinfo=dt.timezone.utc)) >= cutoff}
    results = _shadow_results(rows)
    completed = {ident: row for ident, row in results.items() if _shadow_round_key(row) is not None}
    all_pairs = {key for j in (*jobs, *completed.values())
                 if isinstance(j, dict) and (key := _shadow_round_key(j)) is not None}
    departures = [(stamp, p) for stamp, p in departures if stamp >= cutoff]
    phase_rounds = {(p["departure_id"], i): r for _, p in departures
                    if isinstance(p.get("departure_id"), str) and isinstance(p.get("rounds"), list)
                    for i, r in enumerate(p["rounds"], 1) if isinstance(r, dict)}
    environment = {key for key, r in phase_rounds.items() if r.get("red_path") in SHADOW_ENVIRONMENT_PATHS}
    expected = {key for key, r in phase_rounds.items()
                if isinstance(r.get("runs"), dict) and "first" in r["runs"]} - environment
    missing = expected - all_pairs
    pending = set()
    stale_pending = set()
    unfinished = set()
    unfinished_reasons = Counter()
    for ident, job in window.items():
        state = job.get("state") or ""
        if ident in results:
            continue
        if state.startswith("unfinished") or (state == "started" and
                                               (_shadow_time(job.get("state_t")) or _shadow_time(job["t"])) < stale):
            unfinished.add(ident)
            unfinished_reasons[state if state != "started" else "started without a result"] += 1
        else:
            pending.add(ident)
            if state != "started" and _shadow_time(job["t"]) < stale:
                stale_pending.add(ident)

    recent_rows = [r for r in results.values()
                   if (_shadow_time(r.get("t")) or _shadow_time(window.get(r["id"], {}).get("t")) or cutoff) >= cutoff]
    valid = [r for r in recent_rows if r["kind"] == "result"]
    measured = [r for r in valid if r.get("selection") == "on"]
    skipped = [r for r in valid if r.get("selection") == "skipped"]
    skipped_red = sum(_shadow_class(r.get("red_path")) == "confirmed" for r in skipped)
    red = [r for r in valid if r.get("selection") != "skipped" and isinstance(r.get("red"), dict)
           and (r["red"].get("n") or r.get("red_path") not in {"green", None})]
    known = sum(bool(r["red"].get("known")) for r in red)
    unknown_reasons = Counter(str(r["red"].get("reason") or "unknown") for r in red if not r["red"].get("known"))
    if skipped_red:
        unknown_reasons["confirmed red in a skipped round"] += skipped_red
    misses = Counter(dict.fromkeys(SHADOW_MISSES, 0))
    missed_ids = []
    for r in sorted(valid, key=lambda row: str(row.get("t"))):
        counters = r.get("missed_by_class")
        if isinstance(counters, dict):
            misses.update({k: counters[k] for k in SHADOW_MISSES if type(counters.get(k)) is int})
        if isinstance(r.get("missed"), list):
            missed_ids.extend(r["missed"])
    unowned = sum(r["unowned_n"] for r in valid if type(r.get("unowned_n")) is int)
    held = sum(r["held"] for r in valid if type(r.get("held")) is int)
    evidence = sum(
        1 for r in measured if isinstance(r.get("red"), dict) and r["red"].get("known")
        and type(r["red"].get("n_narrowed")) is int and r["red"]["n_narrowed"] >= 1
        and _shadow_class(r.get("red_path")) == "confirmed"
    )
    errors = len(recent_rows) - len(valid)
    unreadable_jobs = sum(
        not isinstance(j, dict) or _shadow_time(j.get("t")) is None for j in jobs
    )
    unreadable_phases = sum(
        not isinstance(p, dict)
        or ("shadow" in p and (_shadow_time(p.get("ended")) is None
                               or not isinstance(p.get("rounds"), list)
                               or not isinstance(p.get("departure_id"), str) or not p["departure_id"]))
        for p in phases
    )
    malformed_rows = sum(not _shadow_result_row(r) for r in rows)
    partial = bool(oldest is None or oldest > cutoff or missing or pending or unfinished
                   or unreadable_jobs or unreadable_phases or malformed_rows)
    last_departures = {p["departure_id"] for _, p in departures[-50:] if isinstance(p.get("departure_id"), str)}
    bad_departures = {d for d, _ in missing} | {window[j].get("departure_id") for j in unfinished}
    bad_rate = len(bad_departures & last_departures) / max(1, len(last_departures))
    observed = {**{ident: row for ident, row in completed.items() if _shadow_time(row["t"]) >= cutoff}, **window}
    runs = {j.get("departure_id") or j.get("run") for j in observed.values()}
    observed_days = (now - max(cutoff, oldest)).total_seconds() / 86400 if oldest else 0
    compute_times = [r["compute_s"] for r in valid if type(r.get("compute_s")) in (int, float)]
    green = [r for r in measured if r.get("red_path") == "green"]
    saved = [r["saved_s_est"] for r in green if type(r.get("saved_s_est")) in (int, float)]
    suites = [r["suite_s"] for r in green if type(r.get("suite_s")) in (int, float)]
    saved_median = statistics.median(saved) if saved else None
    required_savings = 0.2 * statistics.median(suites) if suites else None

    def item(index, met, have, need):
        return {"item": index, "met": met, "have": have, "need": need, "partial": partial and index != 7}

    other_misses = sum(misses[k] for k in SHADOW_MISSES if k != "confirmed")
    arming = [
        item(1, evidence >= 20, evidence, 20),
        item(2, not misses["confirmed"] and not unowned, {"confirmed": misses["confirmed"], "unowned": unowned}, 0),
        item(3, None if other_misses else True, other_misses, "each explained"),
        item(4, observed_days >= 14 and len(runs) >= 50, {"days": round(observed_days, 2), "trains": len(runs)},
             {"days": 14, "trains": 50}),
        item(5, not partial and not errors and len(last_departures) == 50 and bad_rate < 0.05,
             {"errors": errors, "bad_rate": bad_rate, "departures": len(last_departures)}, "0 errors, <5% of 50"),
        item(6, saved_median is not None and required_savings is not None and saved_median >= required_savings,
             saved_median, required_savings),
        item(7, None, None, "owner-approved fix"),
    ]
    return {"days": days, "window_start": cutoff.isoformat(), "window_end": now.isoformat(),
            "oldest": oldest.isoformat() if oldest else None,
            "opted_in": opted_in.isoformat() if opted_in else None,
            "jobs": len(observed), "results": len(valid), "pending": len(pending), "pending_stale": len(stale_pending),
            "unfinished": len(unfinished), "unrecorded_rounds": len(missing), "errors": errors,
            "environment_rounds": len(environment),
            "unfinished_reasons": dict(unfinished_reasons),
            "config_errors": sum(r.get("selection") == "config-error" for r in valid),
            "unreadable_jobs": unreadable_jobs, "unreadable_phases": unreadable_phases, "malformed_rows": malformed_rows,
            "selection_on": len(measured), "skipped": len(skipped), "red_known": known,
            "red_unknown": len(red) - known + skipped_red,
            "red_unknown_reasons": dict(unknown_reasons), "held": held, "missed_by_class": dict(misses),
            "unowned": unowned, "last_missed": missed_ids[-20:],
            "compute_s_median": statistics.median(compute_times) if compute_times else None,
            "compute_s_max": max(compute_times, default=None), "saved_s_est_median": saved_median,
            "arming": arming}


def shadow_report(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="test_select.py shadow-report")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.days <= 365:
        parser.error("--days must be between 1 and 365")
    jobs, rows, phases = [], [], []
    try:
        root = repo_root()
        settings = testing_config.shadow_settings_at(root, "HEAD")
        folder = _shadow_dir(root)
        phases = _shadow_lines(folder / "phases.jsonl")
        for path in sorted((folder / SHADOW_JOBS).glob("*.json")):
            try:
                job = _shadow_job(path)
                status = folder / SHADOW_STATE / path.stem
                job["state"] = _shadow_state(folder, path.stem)
                if job["state"]:
                    with contextlib.suppress(OSError):
                        info = status.lstat()
                        if stat.S_ISREG(info.st_mode):
                            job["state_t"] = dt.datetime.fromtimestamp(info.st_mtime, dt.timezone.utc).isoformat()
                jobs.append(job)
            except FileNotFoundError:
                # The worker may have retired the job before the store read below.
                continue
            except (OSError, ValueError, RecursionError):
                jobs.append(None)
        rows = _shadow_lines(folder / SHADOW_STORE)
    except (OSError, Unjudgeable, subprocess.SubprocessError) as exc:
        settings = {"error": str(exc)}
    summary = shadow_summary(jobs, rows, phases, _shadow_now(), args.days)
    status = "off" if settings is None else ("config error" if "error" in settings else "on")
    summary.update(config=status, settings=settings)
    if args.json:
        print(json.dumps(summary, sort_keys=True))
    else:
        print(f"config: {status}")
        print(f"window: {summary['window_start']} to {summary['window_end']} | oldest: {summary['oldest']}")
        for key in ("jobs", "results", "pending", "pending_stale", "unfinished", "unfinished_reasons", "unrecorded_rounds",
                    "errors", "config_errors", "malformed_rows", "unreadable_phases", "unreadable_jobs",
                    "environment_rounds", "selection_on", "skipped", "red_known", "red_unknown", "red_unknown_reasons", "held",
                    "missed_by_class", "unowned", "last_missed", "compute_s_median", "compute_s_max",
                    "saved_s_est_median"):
            print(f"{'pending (stale)' if key == 'pending_stale' else key}: {summary[key]}")
        for item in summary["arming"]:
            state = ("partial window" if item["partial"] else "manual" if item["met"] is None
                     else "met" if item["met"] else "not met")
            print(f"arming item {item['item']}: {state} ({item['have']} / {item['need']})")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["exec"]: return exec_main(argv[1:])  # noqa: E701
    if argv[:1] == ["shadow-compute"]: return _shadow_compute_main(argv[1:])  # noqa: E701
    if argv[:1] == ["shadow-report"]: return shadow_report(argv[1:])  # noqa: E701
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
    arm = sub.add_parser("arm")
    arm.add_argument("--without-evidence", action="store_true")
    arm.add_argument("--why")
    arm.add_argument("--status", action="store_true")
    disarm = sub.add_parser("disarm")
    disarm.add_argument("--why")
    night = sub.add_parser("nightly")
    mode = night.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--job", metavar="NAME", help="observe a project command after --")
    cmd = None
    if argv[:1] == ["nightly"] and "--" in argv:
        split = argv.index("--")
        argv, cmd = argv[:split], argv[split + 1:]
    args = p.parse_args(argv)
    if args.command == "nightly" and cmd is not None and args.job is None:
        if not cmd:
            p.error("unrecognized arguments: --")
        night.error("a command requires --job")
    if args.command == "nightly" and args.job is not None:
        if args.job == "full" or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", args.job):
            night.error("--job requires a lowercase job name other than full")
        if not cmd:
            night.error("--job requires a command after --")
    try:
        root = repo_root()
        if args.command == "arm":
            return arm_main(root, args)
        if args.command == "disarm":
            return disarm_main(root, args.why)
        if args.command == "nightly":
            return _nightly_job(root, args.job, cmd) if args.job is not None else nightly(root, status=args.status)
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
        touched_range = changed
        if args.klass == "merge":
            # the full suite is selected regardless of the range; the range only binds
            # (I4) and stops touched heals (U7.2): built from `--base` when a flag needs it,
            # None (unknown — no receipt, the base decision) when it cannot be read
            import receipts  # noqa: PLC0415
            armed = receipts.flags(cfg)
            touched_range = (receipts.touched(root, args.base)
                             if armed["receipt_binding"] or armed["touched_never_heal"] else None)
        return run(root, cfg, changed, args.klass, certify=args.certify, touched_range=touched_range)
    except (testing_config.ConfigError, Unjudgeable) as exc:
        print(f"test_select: {exc} — nothing run", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
