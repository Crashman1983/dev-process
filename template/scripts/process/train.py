#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6,<7"]
# ///
"""train — collect finished branches and merge them as one batch behind ONE
full suite, at a good moment, instead of every branch paying its own
full run and deploy.

    uv run scripts/process/train.py plan [--json]        # who may board, why not, ready to depart?
    uv run scripts/process/train.py depart [--root PATH] # record a comparison decision
    uv run scripts/process/train.py run [--suite "<full suite cmd>" [--suite-differs-ok]] [--retry "<cmd>"]
                                       [--deploy "<cmd>"] [--push] [--preflight "<cmd>"]
                                       [--min-candidates N] [--max-wait-hours H]
                                       [--force] [--keep-branches] [--dry-run]

`--suite` defaults to `merge_suite` of `docs/process/testing.local.json` —
with `merge_suite` set, another command (after `strip`) is refused before
boarding, as the push would never match its certificate; `--suite-differs-ok`
runs it anyway and logs it. `plan` also names pairwise conflicts among the
candidates that may board (`run` does not compute them).
`--preflight` defaults to its `preflight`; every stack's own `preflight` follows either
way — a merge runs every stack, so any of them red is the host's.
`--preflight` checks the environment (tools, logins, disk) on the first
combined tree before any gate: red there is the host's, not a passenger's —
the run stops, nobody is blamed, nothing is retried or bisected.

Boarding (all computed): a local branch that is not the integration
branch, is ahead of it, and
  * carries an archived plan of its OWN (added on the branch — `/finish`
    did its archive step) whose Tier 2+ plan is cleared by a REVIEW pass on
    the branch's journal that COVERS the branch head (or is waived), OR whose
    worker reported `review-pass` and a REVIEW pass for its own work covers
    the head — the pass is the record, the report only the pointer. The report
    needs a new, unmerged code pass and no standing block. A `done`
    report (what a train writes after merging) boards nothing: new commits
    after a merge need their own review. Own = the plan names the branch (its issue
    number or slug is in the branch name) or did not exist on the base; a
    plan of other work the branch merely archives is housekeeping and
    clears nothing;
  * changes the gates' code (`scripts/process/`, `.githooks/`) only with a
    REVIEW pass for its own work, whatever the tier;
  * its own Spec Kit plans (`specs/<slug>/plan.md`) name its work (slug and
    issues), and each one at Tier 2+ is cleared by a REVIEW pass for that
    plan's work covering the head — one plan's pass never clears another
    plan of the same issue (#218);
  * its latest report among `blocked`, `pushed` and `review-pass` — this
    host's and the ones other hosts published — is not `blocked`: a newer
    `pushed` or `review-pass` releases it, `idle` and `planned` do not (#326);
    the train's own `blocked` (a conflict, red with it aboard) describes a
    run and holds nothing — the tower's rule (`tower.train_holds`), the one
    the tower shows (#336);

Departure: at least `--min-candidates` aboard, or the oldest candidate
has waited longer than `--max-wait-hours`; no lane but `scoped` is held
where the project has lanes (the suite runs on `full`, beside the short
runs); and the runner's red ledger names no red gate on
this clone. `--force` departs with whatever boarded.

The run: a staging branch `train/<stamp>` from the integration branch in
its own worktree; candidates merged in order (a conflict drops that
candidate and continues); the process gates and then the full suite run
ONCE on the combined tree. If they fail, the base itself is checked once
(a red main blames nobody; the suite is skipped on a tree an earlier train
saw green), then a bisection over boarding-order prefixes
names the first offender, drops it, and the rest is rebuilt.
A suite run that marks itself aborted (a line in `$PROCESS_SUITE_ABORT`, or
exit 75 of the command) measured nothing: it is repeated once after the load
falls, and an abort alone never blames a passenger (v2.95, train.md).
The train holds the lane `full` once, from after the preboard check to
before the push (v2.97 B7), where the template's lane script is the
project's: another heavy run of the host waits for the whole loop, the
suite's own `lane.py run --lane full` passes through, and the push's hook
takes the lane itself. A lane still held after at most 60 s ends the run
in a round `lane-held`: nothing ran, nobody is blamed.
A disk the train writes to with less than `PROCESS_DISK_FLOOR_GB` (2 GiB) free
before a build, a judge or a suite run halts it in a round `disk-full`, nobody
blamed; over `PROCESS_DISK_LIMIT_PCT` (90) with room it warns once per disk and
run (#446); a red run whose disk was under the floor after it or at its lowest
during it is an abort, repeated at once (v2.98 B1).
Every tree of a run — first, retry, base, probe, rebuild, preboard — is
the SHAs boarding judged on the base's SHA, from one snapshot (#391): a
commit after boarding rides a later train, a fetch moves no run. After
the last green verdict and before the push the holds are read again
(#335): a passenger held now, or reported `blocked` since boarding, leaves
with everyone stacked on it, and the smaller board runs as a new round.
On green: a suite run that left the tree as it found it writes the
`merge` certificate of that tree (`certificate.py`) — the push to main then
runs no suite again; the integration branch fast-forwards to the train, `--push`
pushes it, merged branches are deleted (unless `--keep-branches`), each
worker gets a `done` report, and `--deploy` runs once. A branch that moved
since boarding merged at its boarded SHA and stays: no delete, no `done`,
its dispatch records kept — its new commits need their own review. The combination
is new — that is why the batch, not the branch, earns the full run
(`docs/process/testing.md`). Each run logs its phase times (plan, preflight,
gates, suite, retry, bisect, push, deploy, abort_wait) and appends them, with the
branches that landed, whether the deploy ran green and when the run ended,
to `<git-common-dir>/process-train/phases.jsonl` (`process_kpis.py
train-phases`, `flow`). Every run names who stays behind and why, as `plan`
does (#399); the departing one in its log, a holding one or one with nothing
to do over `<git-common-dir>/process-train/last-hold.txt`.

See docs/process/train.md, "Where the train runs", for the checkout setup.
The train never reviews, never certifies by itself: it merges what the
process already cleared. Sibling imports; stdlib only."""
from __future__ import annotations

import argparse
from collections import Counter, deque
import contextlib
import datetime as _dt
import errno
from functools import cache
import hashlib
import itertools
import json
import math
import os
import posixpath
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, NamedTuple
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports
import certificate  # noqa: E402
import critical_hold  # noqa: E402
import flakes  # noqa: E402  (the retry rule and the id readers, #490)
import check_review as _review  # noqa: E402
from gate_invoke import gate_runner_argv, not_runnable_reason  # noqa: E402
import report as _report  # noqa: E402
import tower as _tower  # noqa: E402
import umbrella as _umbrella  # noqa: E402

import process_git  # noqa: E402
from process_git import REGRESSION_LINE, git_environment  # noqa: E402

ARCHIVE = ".process-work/plans/archive"
PLANS = ".process-work/plans"
# the gates' own code: a branch that changes it boards only on a REVIEW pass
# for its own work — never on a Tier 0-1 plan, a waiver or a worker report
PROCESS_PATHS = ("scripts/process/", ".githooks/")
JOURNAL = ".process-work/journal"
TRAIN_DIR = "process-train"
# the hold rule (#326) has one owner, the tower (#336): `HOLD_STATES`, the train's own
# `blocked` it reads past (`_train_written`) and the note that marks it
# (`TRAIN_DROP_NOTE`, which the train writes) live there


# The route marker the pre-push guard reads to tell the train's push to main
# from any other (owner of the name: merge_route.py). Set for that one push
# only, never in _GIT_ENV — and never inherited: the train's own push runs the
# gates under this marker, so a train started there would otherwise carry it
# into every git call.
MERGE_ROUTE_ENV = "PROCESS_MERGE_ROUTE"
MERGE_ROUTE = "train"
# The abort marker of one suite run (v2.95, `docs/process/train.md`): the path of a fresh,
# empty file the train makes for that run alone. A project's tool that stops the run for a
# reason outside the tree (a held lane, a watchdog under load) appends one line to it. Set
# for suite runs only (`_sh`), never inherited — not by git, the push or its hook either.
SUITE_ABORT_ENV = "PROCESS_SUITE_ABORT"
# The armed departure's internal context for its one guarded push (A, T4.5). It rides on
# that push alone: stripped on train entry, never in _GIT_ENV, never inherited.
ARMED_CONTEXT_ENV = "PROCESS_TRAIN_ARMED_CONTEXT"
_GIT_ENV = {**{k: v for k, v in os.environ.items()
               if k not in (MERGE_ROUTE_ENV, SUITE_ABORT_ENV, flakes.SELECT_ENV, ARMED_CONTEXT_ENV)},
            "GIT_TERMINAL_PROMPT": "0"}
_RUN_GIT_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")


def _git_override_problem(*cached: dict) -> str | None:
    # Every reader must address the same repository.
    inherited = [name for name in _RUN_GIT_OVERRIDES
                 if any(name in env for env in (os.environ, _GIT_ENV, *cached))]
    if not inherited:
        return None
    return (f"inherited Git environment: {', '.join(inherited)}. "
            "Unset these variables before starting the train.")


def _refuse_git_overrides() -> bool:
    if problem := _git_override_problem():
        print(f"train: {problem}", file=sys.stderr)
        return True
    return False


def _git_subcommand(args: tuple[str, ...]) -> str | None:
    """The Git subcommand behind leading global options (`-c k=v`, `--no-replace-objects`)."""
    index = 0
    while index < len(args):
        if args[index] == "-c":
            index += 2
        elif args[index].startswith("--") and "=" not in args[index] and args[index] != "--":
            index += 1
        else:
            return args[index]
    return None


def _git(root: Path, *args: str, check: bool = False,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    timeout = 300
    if _git_subcommand(args) == "push":
        try:
            timeout = int(os.environ.get("PROCESS_TRAIN_PUSH_TIMEOUT_SECONDS", "1800"))
            if timeout <= 0:
                raise ValueError
        except ValueError:
            return subprocess.CompletedProcess(args, 2, "", "PROCESS_TRAIN_PUSH_TIMEOUT_SECONDS must be a positive integer")
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                           timeout=timeout, env=git_environment(_GIT_ENV if env is None else {**_GIT_ENV, **env}))
    except subprocess.TimeoutExpired:
        r = subprocess.CompletedProcess(args, 124, "", f"git {' '.join(args)}: timed out after {timeout} s")
    if check and r.returncode != 0:
        raise SystemExit(f"train: git {' '.join(args)} failed:\n{r.stderr.strip()}")
    return r


def _out(root: Path, *args: str) -> str:
    r = _git(root, *args)
    return r.stdout.strip() if r.returncode == 0 else ""


def _git_bytes(root: Path, *args: str) -> bytes | None:
    """git's raw stdout (for `-z` output), None when git failed."""
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=300, env=git_environment(_GIT_ENV))
    except subprocess.TimeoutExpired:
        return None
    return r.stdout if r.returncode == 0 else None


def _paths(root: Path, *args: str) -> list[str] | None:
    """The path names a git command lists, read NUL-separated through the
    owner (`check_review._names`); every caller passes `-z`. Without it git
    quotes a non-ASCII name, `_show` reads nothing under the quoted name, the
    tier reads 0 and a Tier 2 branch boards unreviewed (downstream
    refutation). None when git failed — the caller refuses, it does not read
    "no files"."""
    names = _review._names(_git_bytes(root, *args))
    return sorted(names) if names is not None else None


def local_integration(root: Path) -> str | None:
    for target in _review.integration_targets(root):
        name = target.removeprefix("refs/heads/")
        if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}").returncode == 0:
            return name
    return None


def base_ref(root: Path, local: str) -> str:
    """origin/<main> when it exists (after a fetch), else the local branch."""
    remote = f"origin/{local}"
    if _git(root, "rev-parse", "--verify", "--quiet", remote).returncode == 0:
        return remote
    return local


def _show(root: Path, branch: str, path: str) -> str:
    return _out(root, "show", f"{branch}:{path}")


# --- boarding ---------------------------------------------------------------------

def _branch_work_ids(branch: str) -> set[str]:
    """The work ids a branch name carries: the name, its last segment and the
    issue number dispatch puts in front (`42-fix-login`, `issue-42`) — not
    every number in it (`process-v2.28.0` names no issue 28)."""
    leaf = branch.rsplit("/", 1)[-1]
    issue = _review.branch_issue(branch)
    return {branch, leaf} | ({issue} if issue else set())


def _branch_issues(root: Path, branch: str, placed: dict[int, str] | None = None) -> set[str]:
    """`dispatch.branch_issues` — the one owner (#204). `placed`: `_placed_issues`,
    read once per planning (#398); without it, dispatch reads its records."""
    import dispatch as _dispatch  # lazily, as tower does
    return _dispatch.branch_issues(root, branch, placed)


def _placed_issues(root: Path) -> dict[int, str]:
    """Where dispatch placed each issue (`dispatch._placed`), for one planning."""
    import dispatch as _dispatch
    return _dispatch._placed(root)


def _names_branch(branch: str, ids: set[str], issues: set[str]) -> bool:
    """Does a plan with these work ids belong to this branch? Its issue number
    is one of the branch's (`_branch_issues`), or its slug is in the branch
    name (or, long enough to mean something, the other way round)."""
    leaf = branch.rsplit("/", 1)[-1]
    for i in ids:
        tail = i.rsplit("#", 1)[-1]
        if tail.isdigit():
            if tail in issues:
                return True
        elif len(i) >= 3 and (i in leaf or (len(leaf) >= 8 and leaf in i)):
            return True
    return False


def _stacked_renames(root: Path, base: str, branches: list[str], new_by: dict[str, set[str]],
                     unreadable: list[str], tips: dict[str, str] | None = None) -> dict[str, str]:
    """One plan under two names (#201): a candidate stacked on another renames a
    plan the other adds — measured from their own fork, as git's merge of the
    two pairs them. As {path: representative}; only renames (R) from a path
    one candidate brings to a path another brings, each measured against the
    base. Two candidates that share no commit beyond the base are no stack
    and cost no diff. A rewrite git no longer calls a rename stays two plans
    (fail closed). `tips` names each branch's SHA as boarded (#391); without
    one, the branch's name."""
    parent: dict[str, str] = {}
    tip = (tips or {}).get

    def find(p: str) -> str:
        while parent.get(p, p) != p:
            p = parent[p]
        return p

    forks = {b: _out(root, "merge-base", base, tip(b, b)) for b in branches if new_by.get(b)}
    # their commits beyond the base (#398: a `merge-base` per ordered pair was 16 % of a plan);
    # None where git could not list them — unknown is no "disjoint"
    beyond = {b: _commits_beyond(root, base, tip(b, b)) for b in forks}
    shared_forks: dict[tuple[str, str], str] = {}

    def stack_fork(o: str, b: str) -> str:
        """Their own fork, "" for none. Disjoint commits share no commit beyond the base:
        no stack, no `merge-base`. Shared ones ask git once per pair, in one order
        (`merge-base` is not symmetric on criss-cross histories)."""
        if beyond[o] is None or beyond[b] is None:
            return _out(root, "merge-base", tip(o, o), tip(b, b))
        if beyond[o].isdisjoint(beyond[b]):
            return ""
        pair = tuple(sorted((tip(o, o), tip(b, b))))
        if pair not in shared_forks:
            shared_forks[pair] = _out(root, "merge-base", *pair)
        return shared_forks[pair]

    for o in branches:
        for b in branches:
            if o == b or not new_by.get(o) or not new_by.get(b):
                continue
            fork = stack_fork(o, b)
            if not fork or fork in (forks.get(o), forks.get(b)):
                continue  # no commit of o's below b (or the other way round): no stack
            pairs = _review.name_status(_git_bytes(root, "diff", "--name-status", "-M", "-z",
                                                   f"{fork}..{tip(b, b)}", "--", PLANS))
            if pairs is None:
                unreadable.append(f"the plan renames between {o} and {b}")
                continue
            for letter, source, rel in pairs:
                if letter == "R" and source in new_by[o] and rel in new_by[b]:
                    parent[find(source)] = find(rel)
    return {p: find(p) for p in parent}


def _commits_beyond(root: Path, base: str, tip: str) -> set[str] | None:
    """The commits `tip` has beyond `base` (`rev-list base..tip`); None when git failed."""
    listed = _git_bytes(root, "rev-list", f"{base}..{tip}")
    return None if listed is None else set(listed.decode().split())


REPORT_PASSES_UNREAD = "git could not read the REVIEW records of {bounds} — {error}"
REPORT_STALE_PASS = (
    "report review-pass, but the REVIEW pass that covers the head is already on the base "
    "(merged, or its reviewed head is in the base) — commits after a merge need their own "
    "REVIEW pass (review the new commits, then attest)"
)
REPORT_HEAD_UNKNOWN = (
    "report review-pass, but the reviewed head {heads} of its REVIEW pass is not in this clone "
    "(a rebase dropped it) — the train cannot tell whether the base already holds it; "
    "fetch that commit, or review the rebased branch and attest"
)
REPORT_PLAN_REVIEW = (
    "report review-pass, but its only REVIEW pass is a plan review "
    "(`work=<X>-plan` of the plan `<X>`, or a plan location git cannot read) — "
    "a plan review clears no code (review the code, then attest)"
)
REPORT_STANDING_BLOCK = (
    "report review-pass, but the latest REVIEW of its work is verdict=block "
    "on the base or the branch, or cannot be judged — {finding}"
)
HELD_RANGE_UNREAD = (
    "git could not tell whether {branch} contains a held branch's head ({bounds}) — "
    "a range that cannot be read may carry a held branch's commits; repair the clone (`git fsck`, fetch)"
)
HELD_PARENT = (
    "carries {branch}'s commits (its head {head} is in {bounds}) and {branch} is held — "
    "{reason}; it boards once {branch} is released or this branch no longer contains it "
    "(rebase it off {branch}); if {branch} has no commits of its own or is already merged, "
    "`report.py pushed --worker {branch}` or delete {branch}"
)


def tip_contains(root: Path, tip: str, parent_tip: str) -> bool | None:
    """Whether tip contains parent_tip, with a third answer for an unreadable range."""
    if not tip or not parent_tip or tip.startswith("-") or parent_tip.startswith("-"):
        return None
    try:
        result = _git(root, "merge-base", "--is-ancestor", "--", parent_tip, tip)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(result.returncode)


def _carried_holds(root: Path, base_sha: str, tip: str, branch: str, holds: dict[str, dict],
                   heads: Callable[[str], set[str]], never: set[str]) -> list[tuple[str, str]] | None:
    """Held heads in the pinned range, or None when git cannot place one."""
    carried = []
    try:
        for held in holds.keys() - never - {branch}:
            for head in heads(held):
                merged = tip_contains(root, base_sha, head)
                inside = tip_contains(root, tip, head)
                if merged is None or inside is None:
                    return None
                if inside and not merged:
                    carried.append((held, head))
    except Exception:
        return None
    return sorted(carried)


class Freshness(NamedTuple):
    fresh: Callable[[dict], bool]
    plan_review: Callable[[dict], bool]
    unknown_heads: set[str]
    compared: _review.RangeRecords


def _fresh_pass(root: Path, base_sha: str, tip: str) -> Freshness | str:
    """The report arm's pass filter and the range that the standing-block check reuses."""
    try:
        compared = _review.range_records(root, base_sha, tip)
        added = {_review._record_identity(r) for r in compared.added}
        at_base = {_review._record_identity(r) for r in compared.at_base}
    except Exception as exc:
        return REPORT_PASSES_UNREAD.format(bounds=f"{base_sha[:12]}..{tip[:12]}", error=exc)

    @cache
    def planned():
        known = set()
        try:
            from attest_evidence import _records_at

            for ref in (base_sha, tip):
                records = _records_at(root, ref, _review.PLAN_KINDS + ("plan-archive",), "")
                if records is None:
                    return None
                known.update(_review.work_key(work) for rel, text in records
                             for work in _review._named_work(rel, text))
        except Exception:
            return None
        return known

    def plan_review(record: dict) -> bool:
        work = record["work"]
        if not work.endswith("-plan"):
            return False
        known = planned()
        return known is None or _review.work_key(work[:-5]) in known

    unknown_heads: set[str] = set()

    @cache
    def head_is_fresh(head: str) -> bool:
        try:
            contained = tip_contains(root, base_sha, head) if _review.GIT_SHA.fullmatch(head) else None
        except Exception:
            contained = None
        if contained is None:
            unknown_heads.add(head)
        return contained is False

    def fresh(record: dict) -> bool:
        identity = _review._record_identity(record)
        if identity not in added or identity in at_base or plan_review(record):
            return False
        head = record.get("head")
        return not head or head_is_fresh(head)

    return Freshness(fresh, plan_review, unknown_heads, compared)


def _pinned_invalid(root: Path, base_sha: str, tip: str,
                    records: list[dict]) -> tuple[dict[int, str], dict[int, str]]:
    """Validate full rounds carried by tip against boarding's pinned base:
    (relaxed, strict). Strict: every base off the fork point. Relaxed, for pass
    filtering and coverage: minus a stacked base that landed rewritten as the same
    change (`_review._landed_base`, #540) — only when the pinned base is, right now,
    a remote-tracking integration ref (`_review.landing_ref`); a local boarding
    base stays strict. Plan caps keep the strict dict."""
    if not base_sha or not tip or base_sha.startswith("-") or tip.startswith("-"):
        raise _review.GitReadError("invalid boarding revision")

    def read(*args: str) -> str:
        result = _git(root, *args)
        if result.returncode:
            raise _review.GitReadError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result.stdout.strip()

    resolved_base = read("rev-parse", "--verify", "--end-of-options", f"{base_sha}^{{commit}}")
    resolved_tip = read("rev-parse", "--verify", "--end-of-options", f"{tip}^{{commit}}")
    if not (_review.GIT_SHA.fullmatch(resolved_base) and _review.GIT_SHA.fullmatch(resolved_tip)):
        raise _review.GitReadError("boarding revisions did not resolve to commit IDs")
    in_range = set(read("rev-list", resolved_tip, "--not", resolved_base, "--").split())
    forks: dict[str, str] = {}
    invalid = {}
    relaxed = {}
    landing: list[bool] = []  # is the pinned base a remote integration ref? asked once, on need
    for record in records:
        base, head = record.get("base"), record.get("head")
        if not base or head not in in_range:
            continue
        if head not in forks:
            bases = read("merge-base", "--all", "--", resolved_base, head).split()
            if len(bases) != 1:
                raise _review.GitReadError(f"expected one fork point for {head[:12]} from {base_sha[:12]}")
            forks[head] = bases[0]
        if base != forks[head]:
            invalid[id(record)] = f"base {base[:12]} is not the fork point {forks[head][:12]}"
            if not landing:
                landing.append(any(_review.landing_ref(root, ref) == resolved_base
                                   for ref in _review.integration_refs(root)))
            if not (landing[0] and _review._landed_base(root, base, head, resolved_base)):
                relaxed[id(record)] = invalid[id(record)]
    return relaxed, invalid


def _standing_blocks(root: Path, base_sha: str, tip: str, fr: Freshness, *,
                     work_ids: set[str] | None = None) -> list[str]:
    """Apply the push hook's carried-work rule to the pinned boarding range."""
    bounds = f"{base_sha[:12]}..{tip[:12]}"
    try:
        texts = _review.record_texts(root, _review.RECORD_KINDS, ref=tip)
        base_texts = _review.record_texts(root, ("journal",), ref=base_sha)
        if texts is None or base_texts is None:
            return [f"cannot read the review records at {base_sha[:12]} or {tip[:12]}"]
        at_tip = []
        malformed = []
        for side, records in (("base", base_texts), ("tip", texts)):
            for rel, text in records:
                if _review.record_kind(rel) != "journal":
                    continue
                parsed, errors = _review.parse_review_lines(text)
                malformed.extend(f"{rel}:{lineno} ({side}): malformed REVIEW line — {message} ({bounds})"
                                 for lineno, message in errors)
                if side == "tip":
                    at_tip.extend((f"{rel}:{lineno}", fields) for lineno, fields in parsed)
        if malformed:
            return malformed
        compared = fr.compared
        # A base-side pass can name a head that is still in the boarding range.
        bad, strict_bad = _pinned_invalid(root, base_sha, tip, [r for _loc, r in at_tip] + compared.at_base)
        at_tip = [(loc, r) for loc, r in at_tip if r["verdict"] != "pass" or id(r) not in bad]
        blocked_keys = {_review._verdict_key(r["work"]) for _loc, r in at_tip + compared.seen
                        if r["verdict"] == "block"}
        if not blocked_keys:
            return []
        # Use the pinned validation for base passes. The history helper's
        # pass validation would consult integration refs again.
        history_blocks = _review._history_blocks(compared._replace(at_base=[]), root, tip)
        base_passes = [("base", r) for r in compared.at_base
                       if r["verdict"] == "pass" and _review._verdict_key(r["work"]) in blocked_keys
                       and id(r) not in bad]
        standing = _review._blocks(
            at_tip + history_blocks + base_passes, canonical=True,
            capped=_review.plan_cap_identities(root, base_sha, tip, compared, at_tip, invalid=strict_bad))
        if not standing:
            return []
        in_flight = _review.paths_in_flight(root, tip, base=base_sha, strict=True)
        carried = _review.pushed_work_ids(root, [r for _loc, r in at_tip + compared.seen], in_flight,
                                          tip=tip, base=base_sha, strict=True, added=compared.added)
        if work_ids is not None:
            carried |= work_ids
        claimed = _review.issue_refs_in_range(root, tip, base=base_sha, strict=True)
        plans = [(rel, text) for rel, text in texts
                 if _review.record_kind(rel) in ("plan", "plan-archive", "spec-plan")]
        dedated = _review.slug_counts(_review.plan_stem(rel) for rel, _text in plans)
        for rel, text in plans:
            plain = _review._unfenced(text)
            if claimed & _review._plan_issue_numbers(plain):
                stem = _review.plan_stem(rel)
                unique = dedated[_review.DATE_PREFIX.sub("", stem)] == 1
                carried |= _review._plan_work_ids(stem, plain, include_dedated=unique)
        carried_keys = {_review._verdict_key(work) for work in carried}
        return [f"work {r['work']}: the latest REVIEW is verdict=block (round {r['round']}, {loc}) ({bounds})"
                for key, (loc, r) in sorted(standing.items()) if key in carried_keys]
    except Exception as exc:
        return [f"cannot judge the standing blocks of {bounds}: {exc}"]


def _identity_slugs(paths: set[str], same_plan: dict[str, str]) -> Counter:
    """`check_review.slug_counts` over plans, not paths: the names of one
    plan (`_stacked_renames`) count each of their slugs once."""
    groups: dict[str, set[str]] = {}
    for p in paths:
        if p.endswith(".md"):
            groups.setdefault(same_plan.get(p, p), set()).add(p)
    counts: Counter = Counter()
    for members in groups.values():
        counts.update(_review.slug_counts(Path(m).stem for m in members).keys())
    return counts


ORIGIN_REFS = "refs/remotes/origin/"
# every branch of origin into its tracking ref, named explicitly: a mirror refspec
# (`+refs/*:refs/*`) under `--prune` would delete local branches (#445)
ORIGIN_REFSPEC = f"+refs/heads/*:{ORIGIN_REFS}*"
ORIGIN_FETCH_OPTIONS = ("--refmap=", "--no-tags", "--no-prune-tags", "--no-recurse-submodules",
                        "--no-write-fetch-head", "--no-auto-maintenance")


class Snapshot(NamedTuple):
    """What boarding reads (#391, #445). `tips`: the SHA each local branch merges at;
    `seen`: its local head; `behind`: the branches whose `tips` is origin's tip,
    the local head an ancestor of it; `diverged`: {branch: origin's SHA} where
    neither contains the other and both carry patches of their own — held;
    `rebased`: {branch: note} where one side is a rebase of the other's commits —
    the side with the rebase boards, the note says which and why; `origin_seen`:
    {branch: origin's SHA} where the local rebase boards — the pre-rebase copy the
    train deletes after the merge under a lease on this SHA; `origin`: every
    origin branch head, including branches with no local copy."""
    tips: dict[str, str]
    base_sha: str
    seen: dict[str, str]
    behind: set[str]
    diverged: dict[str, str]
    rebased: dict[str, str]
    origin_seen: dict[str, str]
    origin: dict[str, str]


def _is_ancestor(root: Path, older: str, newer: str) -> bool:
    """git said yes; "no" and an unreadable answer are both no."""
    return _git(root, "merge-base", "--is-ancestor", older, newer).returncode == 0


def _patches_in(root: Path, upstream: str, head: str) -> bool:
    """Has every commit of `head` beyond their merge-base an equivalent patch in `upstream`
    (`git cherry upstream head` lists no `+`)? An unreadable answer is no."""
    r = _git(root, "cherry", upstream, head)
    return r.returncode == 0 and not any(line.startswith("+") for line in r.stdout.splitlines())


REBASED_LOCAL = "boards local: local is a rebase of origin's commits"
REBASED_ORIGIN = "boards origin's tip: origin is a rebase of local's commits"


def _snapshot(root: Path, base: str, local: str | None = None, *,
              require_listing: bool = False, local_only: bool = False, substitute: bool = True) -> Snapshot:
    """Every local branch's SHA, and the base's, from ONE `for-each-ref` (#391): what
    boarding judges is what the train merges — a commit after it, a fetch that moves
    the base, rides no run of this train. The base by `rev-parse` only where the
    listing does not name it. A local branch that only lags behind its copy on
    origin merges at origin's tip (#445): a worker pushed from another host, and this
    clone's branch never followed. Origin an ancestor of it, or no copy: the local
    head as before. Neither contains the other: by patch content (`git cherry`) — every
    commit of origin's side has an equivalent locally, the local head boards (a rebase on
    this host over an older push); else every local one has one on origin, origin's tip
    boards (another host's force-pushed rebase, a stale local copy); only where both
    carry patches of their own is the branch held. The integration branch `local` is
    never swapped (its tip feeds the archive and the base's passes). The armed train
    (`substitute=False`) boards only exact matching heads and swaps nothing."""
    namespaces = ("refs/heads/",) if local_only else ("refs/heads/", "refs/remotes/")
    refs = _listed_refs(root, *namespaces, checked=require_listing)
    seen = {name.removeprefix("refs/heads/"): sha for name, sha in refs.items() if name.startswith("refs/heads/")}
    origin = {name.removeprefix(ORIGIN_REFS): sha for name, sha in refs.items()
              if name.startswith(ORIGIN_REFS) and name != f"{ORIGIN_REFS}HEAD"}
    base_sha = (refs.get(f"refs/heads/{base}") or refs.get(f"refs/remotes/{base}")
                or _out(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}") or base)
    tips = dict(seen)
    behind: set[str] = set()
    diverged: dict[str, str] = {}
    rebased: dict[str, str] = {}
    origin_seen: dict[str, str] = {}
    for b, head in seen.items() if substitute else ():
        theirs = origin.get(b)
        if not theirs or theirs == head or b == local or b.startswith("train/"):
            continue
        if _is_ancestor(root, head, theirs):
            tips[b] = theirs
            behind.add(b)
        elif _is_ancestor(root, theirs, head):
            continue
        elif _patches_in(root, head, theirs):
            rebased[b] = REBASED_LOCAL
            origin_seen[b] = theirs
        elif _patches_in(root, theirs, head):
            tips[b] = theirs
            rebased[b] = REBASED_ORIGIN
        else:
            diverged[b] = theirs
    return Snapshot(tips, base_sha, seen, behind, diverged, rebased, origin_seen, origin)


def _diverged_reason(b: str, theirs: str, head: str) -> str:
    """Held, not blamed (#445): neither copy contains the other, and each carries patches
    the other lacks — the train cannot tell which is the work. The command per direction,
    run on the train's host."""
    return (f"local {b} ({head[:12]}) and origin/{b} ({theirs[:12]}) have diverged — neither contains "
            f"the other and each carries commits of its own, so the train merges neither. "
            f"On this host: `git branch -f {b} origin/{b}` "
            f"when origin's is the work, or `git push --force-with-lease origin {b}` when the local one is")


BEHIND_NOTE = "boards origin's tip: local is behind"


class BranchRefresh(NamedTuple):
    refreshed: bool
    problem: str | None = None


def _fetch_branches(root: Path, *, origin_configured: bool = False) -> BranchRefresh:
    """Every branch of origin into its tracking ref before the snapshot (#445), best
    effort: `--prune` keeps a branch deleted on origin from boarding on an old
    tracking ref; a fetch of named branches would fail whole on one that is gone.
    Distinguish a successful refresh from a missing origin and a failed fetch."""
    if not origin_configured and _git(root, "remote", "get-url", "origin").returncode != 0:
        return BranchRefresh(False)
    # Comparison has confirmed origin and must refresh only its branch tracking refs.
    # An empty refmap disables the configured opportunistic destinations.
    options = ORIGIN_FETCH_OPTIONS if origin_configured else ()
    r = _git(root, "fetch", "--quiet", "--prune", *options, "origin", ORIGIN_REFSPEC)
    if r.returncode == 0:
        return BranchRefresh(True)
    said = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"exit {r.returncode}"
    problem = f"could not fetch the branches from origin ({said})"
    if origin_configured:
        return BranchRefresh(False, problem)
    return BranchRefresh(False, f"{problem} — boarding reads the tracking refs this "
                         "clone has; a branch pushed from another host since is judged at its last fetched tip")


def _listed_refs(root: Path, *args: str, checked: bool = False) -> dict[str, str]:
    """{full refname: sha} of one `for-each-ref`; lenient readers get {} on failure."""
    try:
        result = _git(root, "for-each-ref", "--format=%(refname) %(objectname)", *args)
    except UnicodeDecodeError as exc:
        if checked:
            raise _review.GitReadError("cannot decode train branch refs") from exc
        return {}
    if result.returncode or (checked and result.stderr):
        if checked:
            raise _review.GitReadError("git for-each-ref failed while reading train branches")
        return {}
    refs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        name, _, sha = line.rpartition(" ")
        if checked and (not name.startswith("refs/") or any(c.isspace() for c in name)
                        or name in refs or not _review.GIT_SHA.fullmatch(sha)):
            raise _review.GitReadError("invalid train branch ref listing")
        if name and sha:
            refs[name] = sha
    return refs


def _without_lead(root: Path, base_sha: str, tips: dict[str, str]) -> set[str]:
    """The local branches the base already contains, from ONE `for-each-ref --merged`
    (#398: two diffs and a `rev-list` each, for hundreds of merged branches) — only
    where the listed SHA is the snapshot's: a branch moved since is read the normal
    way. Origin's tracking refs are listed too and read as their branch: a branch
    that boards at origin's tip (#445) is found under `refs/remotes/origin/<b>`. An
    unreadable listing sorts nothing out."""
    merged: set[tuple[str, str]] = set()
    for name, sha in _listed_refs(root, f"--merged={base_sha}", "refs/heads/", ORIGIN_REFS).items():
        for prefix in ("refs/heads/", ORIGIN_REFS):
            if name.startswith(prefix):
                merged.add((name.removeprefix(prefix), sha))
    return {branch for branch, sha in merged if tips.get(branch) == sha}


PROFILE_ENV = "PROCESS_TRAIN_PLAN_PROFILE"  # set: `candidates()` prints its section times on stderr
NOT_FINISHED = "no archived plan on the branch and no review-pass report (run /finish first)"
# `done` is what a train writes after merging: it clears nothing the branch committed since
# (downstream: a merged branch got new commits and showed as boardable on the old report)
DONE_BOARDS_NOTHING = ("report `done` boards nothing — commits after a merge need their own "
                       "REVIEW pass (review the new commits, then attest)")


def _cannot_board(added: list[str] | None, report: dict | None) -> bool:
    """A branch no rule of `candidates()` can board (#426): it archives no plan
    (`added` read, without a `.md`) and its latest report is not `review-pass` —
    every kind of `eligible` needs one of the two (an archived own plan, or the
    report). Unread (`None`) is no "none": that branch is read, and refused as
    unreadable."""
    return added is not None and not any(p.endswith(".md") for p in added) \
        and not (report and report["state"] == "review-pass")


def _unread_reason(unread: list[str]) -> str:
    return (f"git could not read {', '.join(unread)} — an unread name or plan is no Tier 0 plan; "
            "repair the clone (`git fsck`, fetch) and run the train again")


def _hold_reason(hold: dict, stale: dict | None = None) -> str:
    note = f": {hold['note']}" if hold.get("note") else ""
    if stale and stale["stale"]:
        return (f"latest report `blocked` ({hold['minutes_ago']} min ago{note}) — "
                f"stale: {_tower.blocked_display(stale)}")
    return (f"latest report `blocked` ({hold['minutes_ago']} min ago{note}) — "
            f"`report.py pushed` after the fix, or `review-pass`, releases it")


ORIGIN_PASS = "origin pass at "


def _origin_report_sources(root: Path) -> dict[str, list[dict]] | None:
    try:
        return _report.strict_report_sources(root, remote=True)
    except _report.ReportReadError as exc:
        print(f"train: published review pointer unavailable — {exc}", file=sys.stderr)
        return None


def _recheck_origin_passengers(root: Path, shas: dict[str, str],
                               sources: dict[str, list[dict]]) -> list[dict]:
    try:
        refreshed = _git(root, "fetch", "--quiet", "--prune", *ORIGIN_FETCH_OPTIONS, "origin",
                         ORIGIN_REFSPEC, _report.REPORT_REFSPEC)
        if refreshed.returncode:
            raise EnvironmentRed("origin pass recheck could not refresh the published branches and reports")
        refs = _listed_refs(root, ORIGIN_REFS, checked=True)
        for branch, sha in shas.items():
            if not _comparison_sha(sha) or refs.get(ORIGIN_REFS + branch) != sha:
                raise EnvironmentRed(f"origin pass recheck: origin/{branch} moved or disappeared")
        current = _report.strict_report_sources(root, remote=True)
    except (_report.ReportReadError, _review.GitReadError, OSError) as exc:
        raise EnvironmentRed(f"origin pass recheck: {exc}") from exc
    if json.dumps(current, sort_keys=True) != json.dumps(sources, sort_keys=True):
        raise EnvironmentRed("origin pass recheck: the report snapshot changed")
    return [r for source in current.values() for r in source]


def _origin_report_vetoes(root: Path, sources: dict[str, list[dict]], rows: list[dict],
                          effective_holds: dict[str, dict]) -> tuple[dict[str, dict], set[str]]:
    holds = dict(effective_holds)
    terminal = ("done", "failed")
    refused = set(holds)
    for states, veto in ((None, terminal), (_tower.HOLD_STATES, ("blocked",))):
        latest = {r["worker"]: r for r in _tower.latest_reports(root, states=states, skip=_tower._train_written,
                                                               rows=rows)}
        # A later line in one source can release its veto at the same epoch.
        # Across sources, the iteration order proves no such release.
        for source in sources.values():
            for r in _tower.latest_reports(root, states=states, skip=_tower._train_written, rows=source):
                if r["state"] in veto and r.get("epoch", 0) == latest[r["worker"]].get("epoch", 0):
                    refused.add(r["worker"])
                    if r["state"] == "blocked":
                        holds.setdefault(r["worker"], r)
    return holds, refused


def _origin_plan_path(snap: Snapshot, branch: str, new: set[str], gone: set[str],
                      refused: set[str]) -> str | None:
    if branch in refused or len(new) != 1 or gone:
        return None
    tip = snap.origin.get(branch, "")
    if tip != snap.tips[branch] or not _review.GIT_SHA.fullmatch(tip):
        return None
    rel, = new
    if _review.record_kind(rel) == "plan" and not Path(rel).name.startswith(_review.DESIGN_DOC_PREFIX):
        return rel
    return None


def _hold_observations(root: Path, sha: str, route: str,
                       rows: list[critical_hold.Observation], *, landed: bool = False) -> None:
    try:
        import observe_events
    except ImportError:
        return
    now = _dt.datetime.now(_dt.timezone.utc)
    events = {}
    for row in rows:
        if not (row.changed if landed else row.changed or row.outcome == "held"):
            continue
        event = {"w": 1, "at": now.isoformat(),
                 "kind": "hold.landed" if landed else "hold", "work": row.work,
                 "issue": row.issue, "sha": sha, "route": route, "risk": row.risk}
        if landed:
            event["confirmed"] = row.confirmed
        else:
            event.update(outcome=row.outcome, reason=row.reason)
        events.setdefault((row.work, sha, route if landed else row.outcome), event)
    if not events:
        return
    try:
        if landed:
            for event in events.values():
                observe_events.append(root, event)
            return
        common = _git_directory(root, "--git-common-dir")
        if common is None:
            raise OSError("the clone's Git directory is unavailable")
        # Serialize hold readers and writers across board runs. A's append
        # uses its own lock, also shared by the other observation kinds.
        with process_git.FileLock(common / "hold-observations.lock", nonblocking=True):
            first = min((p.stem.removeprefix("observations-") for p in common.glob("observations-????-??.jsonl")
                         if re.fullmatch(r"observations-[0-9]{4}-(0[1-9]|1[0-2])", p.stem)), default=None)
            seen = set()
            if first is not None:
                since = _dt.date.fromisoformat(f"{first}-01")
                start = _dt.datetime.combine(since, _dt.time(), tzinfo=_dt.timezone.utc)
                until = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(microseconds=1)
                if start < until:
                    prior, _coverage = observe_events.read(root, start, until)
                    seen = {(row.get("work"), row.get("sha"), row.get("outcome"))
                            for row in prior if row.get("kind") == "hold" and row.get("sha") == sha}
            for key, event in events.items():
                if key not in seen and not observe_events.append(root, event):
                    print(f"critical hold: observation unavailable for {event['work']} at {sha}", file=sys.stderr)
    except (OSError, ValueError, TypeError) as exc:
        # Observation loss cannot change the gate's decision.
        print(f"critical hold: observations unavailable at {sha}: {exc}", file=sys.stderr)


def _record_hold_landing(root: Path, sha: str, route: str,
                         rows: list[critical_hold.Observation], branches: list[str]) -> None:
    if not rows:
        # A legacy, planless work still advanced integration. Retain the
        # branch identity and its issue when the branch names one.
        rows = [critical_hold.Observation(
            branch, int(issue) if (issue := _review.branch_issue(branch)) else None,
            "unset", "clear", "", True,
        ) for branch in branches]
    _hold_observations(root, sha, route, rows, landed=True)


def _check_critical_hold(root: Path, sha: str, base: str,
                         route: str) -> tuple[list[critical_hold.Observation], list[str]]:
    rows = critical_hold.inspect(root, sha, base)
    _hold_observations(root, sha, route, rows)
    return rows, [critical_hold.blocker(row) for row in rows if row.outcome == "held"]


def candidates(root: Path, local: str, base: str, snapshot: dict | None = None, *,
               frontend_lane: bool = False, pinned: Snapshot | None = None,
               origin_reports: dict[str, list[dict]] | None = None) -> list[dict]:
    """Who may board, and why not. Content is read at each branch's SHA of one
    snapshot and the base at its SHA (#391) — each candidate carries its `sha`;
    identity (the branch's issues, its work ids, its reports) is read by name.
    `snapshot`, when given, receives `base_sha` and `reports_seen` — the report
    identities at boarding, which the run compares before its push (#335) — and
    `no_lead`, how many branches the base already contains (no candidates).
    `origin_reports` enables the published pass route on a `pinned` snapshot
    taken after successful branch and report refreshes.
    With `PROFILE_ENV` set, one JSON line on stderr gives the seconds of each
    section (`tools/bench_train_plan.py` reads it)."""
    clock = [time.perf_counter()]
    profile: dict[str, float | int] = {}

    def lap(section: str) -> None:
        now = time.perf_counter()
        profile[section] = round(now - clock[0], 3)
        clock[0] = now

    if pinned is None or frontend_lane:
        origin_reports = None
    rows = [r for source in origin_reports.values() for r in source] if origin_reports is not None else None
    local_rows = ([r for key, source in origin_reports.items()
                   if not key.startswith(_report.REPORT_REFS + "/") for r in source]
                  if origin_reports is not None else None)
    snap = _snapshot(root, base, local) if pinned is None else pinned
    tips, base_sha = snap.tips, snap.base_sha  # origin's tip where the local head lags (#445)
    # the reports first: a hold written after this read is new to the run's check,
    # one written before it is in the hold read below
    seen = _tower.report_ids(root, rows=rows)
    if snapshot is not None:
        snapshot.update(base_sha=base_sha, reports_seen=seen)
    branches = [b for b in tips if b and b not in (local,) and not b.startswith("train/")]
    # already merged (or empty) — residue for tidy.py, not a candidate: read no further.
    # A held diverged branch is no residue (its origin copy may carry new work): it is said
    merged = _without_lead(root, base_sha, tips) - set(snap.diverged)
    no_lead = len([b for b in branches if b in merged])
    branches = [b for b in branches if b not in merged]
    # the train's own `blocked` (TRAIN_DROP_NOTE) describes a run: it neither holds nor hides
    # the report before it from the arms (review round 2: it shadowed a `review-pass`)
    reports = {r["worker"]: r for r in _tower.latest_reports(root, skip=_tower._train_written, rows=local_rows)}
    # the hold (#326): the tower's rule, the one the tower shows (#336)
    holds = _tower.train_holds(root, rows=rows)
    origin_holds, origin_refused = (_origin_report_vetoes(root, origin_reports, rows, holds)
                                    if origin_reports is not None else ({}, set()))
    stale_of = {}
    if holds or origin_holds:
        try:
            landing = _tower.merge_snapshot(root, refreshed=False)
            if pinned is not None and origin_reports is not None:
                # The origin boarding snapshot was already read and pinned for this run.
                landing = _tower.VerifiedMerge(base, base_sha, pinned.origin)
            stale_of = _tower.blocked_views(root, [*holds.values(), *origin_holds.values()],
                                            now=time.time(), ref=landing)
        except Exception:
            pass
    never_held_parent = {local, base, base.removeprefix("origin/")}
    placed = _placed_issues(root)  # dispatch's records, once for every branch (#398)
    local_sha = tips.get(local, local)
    passes_root = _journal_passes_tree(root, local_sha)
    # the review gate's rule: a de-dated slug may act as a work id only when it
    # is unique across the archive — count them over main's archive and every
    # candidate's additions, so one old pass cannot clear a same-named new plan
    dedated: dict[str, int] = {}
    # a name list git could not produce is no empty list: without it the
    # uniqueness count and the base's plans are unknown, and nothing boards
    unreadable: list[str] = []
    listed = _paths(root, "ls-tree", "-r", "-z", "--name-only", local_sha, "--", ARCHIVE)
    if listed is None:
        unreadable.append(f"the archive on {local}")
    archived_stems = [Path(r).stem for r in listed or ()]
    lap("setup")
    added_by: dict[str, list[str] | None] = {}
    for b in branches:
        added_by[b] = _paths(root, "diff", "--name-only", "-z", "--diff-filter=A", f"{base_sha}...{tips[b]}",
                             "--", ARCHIVE)
        archived_stems += [Path(r).stem for r in added_by[b] or ()]
    for st in archived_stems:
        key = _review.DATE_PREFIX.sub("", st)
        dedated[key] = dedated.get(key, 0) + 1
    # a plan the base already carries (active or archived) is another work's —
    # archiving it on a branch is housekeeping, not this branch's clearance
    listed = _paths(root, "ls-tree", "-r", "-z", "--name-only", base_sha, "--", PLANS)
    if listed is None:
        unreadable.append(f"the plans on {base}")
    base_plan_stems = {Path(r).stem for r in listed or ()}
    # an active plan's slug is its work id where the gate takes it now and
    # after the merge archives it: unique over what the merged tree may hold —
    # the base's plans, active and archived, and every candidate's new ones
    # (refute and review #199: a namesake on the base or on another car
    # boarded the branch, then the gate refused its plan after the merge)
    # By path (refute: the same plan on stacked branches counted twice): the
    # base's plans and every candidate's new names — and only the branch's own
    # deletions and renames taken out (a plan it only renamed counts once); a
    # car that deletes a namesake may not board, so its deletion counts for
    # nobody else (review: that read a slug as unique the gate then refused)
    gone_by: dict[str, set[str]] = {}
    new_by: dict[str, set[str]] = {}
    merged_paths = set(listed or ())
    for b in branches:
        changes = _review.name_status(_git_bytes(root, "diff", "--name-status", "-M", "-z",
                                                 f"{base_sha}...{tips[b]}", "--", PLANS))
        if changes is None:
            unreadable.append(f"the plan changes of {b}")
        gone_by[b] = {source or rel for letter, source, rel in changes or () if letter in ("D", "R")}
        new_by[b] = {rel for letter, _source, rel in changes or () if letter != "D"}
        merged_paths |= new_by[b]
    lap("pre_loops")
    same_plan = _stacked_renames(root, base_sha, branches, new_by, unreadable, tips)
    lap("pair_loop")
    out: list[dict] = []
    read_in_full = 0
    for b in sorted(branches):
        tip = tips[b]  # its content, as boarded; `b` stays its identity
        counts = _out(root, "rev-list", "--left-right", "--count", f"{base_sha}...{tip}")
        behind, ahead = (counts.split() + ["0", "0"])[:2] if counts else ("0", "0")
        c: dict = {"branch": b, "sha": tip, "seen_sha": snap.seen.get(b, tip), "ahead": int(ahead),
                   "behind": int(behind), "eligible": False, "reasons": [], "plans": [], "by": None}
        if b in snap.diverged:
            # held, read no further (#445): no `blocked`, nobody blamed — the host's two copies
            # disagree. Before the lead check: a local head the base contains says nothing of
            # origin's copy
            c["diverged"] = snap.diverged[b]
            c["reasons"].append(_diverged_reason(b, snap.diverged[b], c["seen_sha"]))
            out.append(c)
            continue
        if int(ahead) == 0:
            if counts:  # git read it: contained after all (an unreadable listing, a branch moved since the snapshot)
                no_lead += 1
            continue  # an unreadable count stays unboarded as before, but is no "merged or empty"
        if b in snap.behind or b in snap.rebased:
            c["board_note"] = snap.rebased.get(b, BEHIND_NOTE)
        if b in snap.origin_seen:
            c["origin_sha"] = snap.origin_seen[b]  # the pre-rebase copy on origin, as boarding saw it
        hold, rep = holds.get(b), reports.get(b)
        skip_legacy = not frontend_lane and _cannot_board(added_by[b], rep)
        origin_path = (_origin_plan_path(snap, b, new_by[b], gone_by[b], origin_refused)
                       if skip_legacy and origin_reports is not None else None)
        if skip_legacy and origin_path is None:
            # nothing below could board it (#426): say why from what is read, read no further
            c["skipped"] = True
            hold = origin_holds.get(b) or hold  # a same-epoch veto across hosts is said too
            c["reasons"] += ([_hold_reason(hold, stale_of.get(_tower.report_identity(hold)))] if hold else []) + [
                DONE_BOARDS_NOTHING if rep and rep["state"] == "done" else NOT_FINISHED]
            if unreadable:  # what git could not read for every branch (the base's archive): said here too
                c["reasons"].append(_unread_reason(unreadable))
            out.append(c)
            continue
        _, critical_blocked = _check_critical_hold(root, tip, base_sha, "train.eligibility")
        c["reasons"].extend(critical_blocked)
        read_in_full += 1
        listed = _paths(root, "diff", "--name-only", "-z", *(("--no-renames",) if origin_path else ()),
                        f"{base_sha}...{tip}")
        files = set(listed or ())
        c["files"] = len(files)
        last = _out(root, "log", "-1", "--format=%ct", tip)
        c["hours_waiting"] = round((time.time() - int(last)) / 3600, 1) if last.isdigit() else None
        archived = [p for p in added_by[b] or () if p.endswith(".md")]
        branch_unreadable = unreadable + [what for what, names in (
            (f"the files of {b}", listed), (f"the plans {b} archives", added_by[b])) if names is None]
        branch_passes = _journal_passes_branch(root, base_sha, tip)
        passes = passes_root + branch_passes
        touches_process = sorted(f for f in files if f.startswith(PROCESS_PATHS))
        # the branch's name and its issues: a REVIEW line of any other work
        # is not this branch's
        issues = _branch_issues(root, b, placed)
        own_ids = _branch_work_ids(b) | issues
        housekeeping: list[str] = []
        own_archived: list[str] = []
        for rel in archived:
            shown = _git(root, "show", f"{tip}:{rel}")
            if shown.returncode != 0:
                branch_unreadable.append(f"{rel} on {b}")  # an unread plan is no Tier 0 plan
                continue
            text = _review._unfenced(shown.stdout)  # a fenced example is not a declaration
            stem = Path(rel).stem
            tier = _review.plan_tier(text) or 0
            unique = dedated.get(_review.DATE_PREFIX.sub("", stem), 0) <= 1
            ids = _review._plan_work_ids(stem, text, include_dedated=unique)
            if not (_names_branch(b, ids, issues) or stem not in base_plan_stems):
                housekeeping.append(rel)  # another work's plan, only moved to the archive here
                continue
            own_archived.append(rel)
            own_ids |= ids
            waived = _review.review_waived(text)
            pure_template = _review.verified_template_plan(root, rel, text, tip=tip)
            ok = tier < 2 or waived or pure_template or _covers(root, passes, ids, tier, tip, branch_passes, base_sha)
            if touches_process and not _covers(root, passes, ids, 2, tip, branch_passes, base_sha):
                ok = False
            c["plans"].append({"path": rel, "tier": tier, "cleared": ok, "waived": waived,
                               **({"verified_template": True} if pure_template else {})})
        archived = own_archived
        cleared_all = bool(archived) and all(p["cleared"] for p in c["plans"])
        report_route = bool(not frontend_lane and rep and rep["state"] == "review-pass" and not cleared_all)
        fr = _fresh_pass(root, base_sha, tip) if report_route or origin_path else None
        strict = {}
        if isinstance(fr, Freshness):
            strict["fresh"] = fr.fresh
        elif isinstance(fr, str):
            strict["fresh"] = lambda _r: False
        bounds = f"{base_sha[:12]}..{tip[:12]}"
        # its own active plans name its work too: the merge archives them
        # (`_settle_plans`), and their REVIEW says `work=<stem>` or `<slug>`
        def read(rel: str, b: str = b, tip: str = tip) -> str | None:
            if origin_path is not None:
                data = _git_bytes(root, "show", f"{tip}:{rel}")
                if data is not None:
                    try:
                        return data.decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                branch_unreadable.append(f"{rel} on {b}")
                return None
            shown = _git(root, "show", f"{tip}:{rel}")
            if shown.returncode != 0:
                branch_unreadable.append(f"{rel} on {b}")
                return None
            return shown.stdout
        own_active = _own_plans(root, base_sha, b, read, specs=True, tip=tip, placed=placed,
                               strict=origin_path is not None)
        if own_active is None:
            branch_unreadable.append(f"the plans of {b}")
        merged_slugs = _identity_slugs(merged_paths - gone_by.get(b, set()), same_plan)
        # a Spec Kit plan's slug and issues are its work too (#218), and each
        # one at Tier 2+ needs a clearing REVIEW of its own: one issue split
        # into two spec plans on one branch is two works — a pass for the one
        # does not clear the other, even where its range saw both
        spec_uncleared: list[tuple[str, set[str]]] = []
        for rel, plain in own_active or ():
            kind = _review.record_kind(rel)
            if kind == "plan":
                stem = Path(rel).stem
                unique = merged_slugs[_review.DATE_PREFIX.sub("", stem)] == 1
                own_ids |= _review._plan_work_ids(stem, plain, include_dedated=unique)
            elif kind == "spec-plan":
                ids = _review._plan_work_ids(_review.plan_stem(rel), plain, include_dedated=False)
                own_ids |= ids
                tier = _review.plan_tier(plain) or 0
                if tier >= 2 and not _review.review_waived(plain) \
                        and not _covers(root, passes, ids, tier, tip, branch_passes, base_sha, **strict):
                    spec_uncleared.append((rel, ids))
        found = _deviations(root, base_sha, b, tip=tip, placed=placed,
                            pinned_read=read if origin_path else None)  # what rides into its merge commit
        if found is None:
            branch_unreadable.append(f"the DoD deviations of {b}")  # an unread hold would close the issue
        deviations, held = found or ([], set())
        c["deviations"] = len(deviations)
        c["keeps_open"] = sorted(held)
        if housekeeping:
            c["housekeeping"] = housekeeping
        # a question the owner never answered rides no train: the branch
        # was built on an assumption — answer it (DECISION line) first
        # a plan the branch deletes holds no question and cannot be read at its
        # tip (#201: it refused the branch as unreadable)
        active = _paths(root, "diff", "--name-only", "-z", "--diff-filter=d", f"{base_sha}...{tip}", "--",
                        _tower.PLANS_ACTIVE, _tower.SPECS_DIR)
        if active is None:
            branch_unreadable.append(f"the active plans of {b}")
        open_q = []
        for rel in (r for r in active or () if r.endswith(".md")):
            text = read(rel)
            if text is not None and (questions := _review.open_questions(text)):
                open_q.append((rel, " ".join(questions[0].group(0).split())[:160]))
        if open_q:
            # the line and the answer forms (downstream: questions answered in content but
            # left unmarked held branches for a day, ten marking commits after the fact)
            rel, line = open_q[0]
            c["reasons"].append(
                f"open DECISION NEEDED in {rel}: `{line}` — answer it before merging: a dated "
                f"`DECISION <date> <who>: …` line in place of it, or mark the question "
                f"`(answered <date>)` before its colon")
        if branch_unreadable:
            c["reasons"].append(_unread_reason(branch_unreadable))
        from template_verify import verify
        template_blocked = False
        try:
            update = verify(root, base_sha, tip)
            template_findings = _review.template_review_findings(root, update, passes, tip=tip)
            if (isinstance(fr, Freshness) and update["update"] and not update["errors"]
                    and (update["project_delta"] or update["migration"])
                    and not any(finding.startswith("template update: tier ") for finding in template_findings)):
                fresh_passes = [r for r in passes if fr.fresh(r)]
                extra_findings = _review.template_review_findings(root, update, fresh_passes, tip=tip)
                template_findings += [f"{finding} ({bounds})" for finding in extra_findings
                                      if finding not in template_findings]
            template_blocked = bool(template_findings)
            c["reasons"].extend(template_findings)
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            template_blocked = True
            c["reasons"].append(f'template verification failed: {exc}')
        if origin_path is not None:
            hold = origin_holds.get(b)
        report_blocked = bool(hold)
        if report_blocked:
            c["reasons"].append(_hold_reason(hold, stale_of.get(_tower.report_identity(hold))))
        stacked_blocked = False
        origin_cleared = False
        process_unreviewed = origin_path is None and bool(touches_process) and not _covers(
            root, passes, own_ids, 2, tip, branch_passes, base_sha, **strict)
        review_bounds = f" ({bounds})" if report_route else ""
        if isinstance(fr, str):
            c["reasons"].append(fr)
        elif origin_path is not None:
            plain = dict(own_active or ()).get(origin_path)
            if plain is None or any(f.startswith(_review.SPECS_DIR + "/") for f in files):
                c["reasons"].append("origin pass needs one changed own active plan and no Spec Kit changes")
            elif (tier := _completed_plan_tier(plain)) is None:
                c["reasons"].append("origin pass needs an active plan with a tier and completed tasks")
            elif isinstance(fr, Freshness):
                stem = _review.plan_stem(origin_path)
                unique = merged_slugs[_review.DATE_PREFIX.sub("", stem)] == 1
                ids = _review._plan_work_ids(stem, plain, include_dedated=unique)
                problem = _origin_pass_problem(root, base_sha, tip, fr, branch_passes, passes, ids,
                                               max(2, tier) if touches_process else tier)
                origin_cleared = problem is None
                if problem:
                    c["reasons"].append(problem)
        elif process_unreviewed:
            more = f" and {len(touches_process) - 1} more" if len(touches_process) > 1 else ""
            c["reasons"].append(f"changes the gates' code ({touches_process[0]}{more}) without a REVIEW pass "
                                f"at tier 2 or higher for its own work (work= one of {', '.join(sorted(own_ids))}) "
                                f"— gate code needs it whatever the plan's tier{review_bounds}")
        elif spec_uncleared:
            rel, ids = spec_uncleared[0]
            more = f" (and {len(spec_uncleared) - 1} more spec plan(s))" if len(spec_uncleared) > 1 else ""
            c["reasons"].append(f"{rel}{more}: Tier 2+ spec plan without a clearing REVIEW pass of its own "
                                f"covering the branch head (work= one of {', '.join(sorted(ids))}) — "
                                f"another plan's review does not clear it (review it, then attest){review_bounds}")
        elif frontend_lane:
            from frontend_lane import verdict  # noqa: PLC0415

            if rep and rep["state"] == "done":
                c["reasons"].append(DONE_BOARDS_NOTHING)
            elif not last.isdigit():
                c["reasons"].append("cannot read the candidate's commit date")
            elif int(behind):
                c["reasons"].append("the frontend lane needs a fresh attempt on the pinned base")
            elif added_by[b]:
                c["reasons"].append("the frontend lane boards an active stub; staging archives it")
            else:
                lane = verdict(root, base_sha, tip)
                c["reasons"].extend(lane.reasons)
                if lane.ok:
                    c.update(by="frontend lane verdict", frontend_suite=lane.suite, committed_at=int(last))
        elif archived and cleared_all:
            needs_review = [p for p in c["plans"] if p["tier"] is not None and p["tier"] >= 2 and not p["waived"]]
            c["by"] = ("archived plan + verified template render"
                       if any(p.get("verified_template") for p in c["plans"])
                       else "archived plan + REVIEW pass" if needs_review
                       else "archived plan (Tier 0-1 or waived: no review required)")
        elif isinstance(fr, Freshness):
            if archived and not cleared_all:
                c["reasons"].append("archived Tier 2+ plan without a REVIEW pass covering the branch head "
                                    "— the report is not the record")
            elif (_covers(root, passes, own_ids, 0, tip, branch_passes, base_sha, fresh=fr.fresh)
                  and any(r["work"] in own_ids for r in passes)):
                if blocks := _standing_blocks(root, base_sha, tip, fr):
                    finding = blocks[0][:300]
                    if bounds not in finding:
                        finding += review_bounds
                    c["reasons"].append(REPORT_STANDING_BLOCK.format(finding=finding))
                else:
                    c["by"] = f"worker report review-pass ({rep['minutes_ago']} min ago) + REVIEW pass covering the head"
            elif (_covers(root, passes, own_ids, 0, tip, branch_passes, base_sha)
                  and any(r["work"] in own_ids for r in passes)):
                own = [r for r in passes if r["work"] in own_ids]
                if all(fr.plan_review(r) for r in own):
                    reason = REPORT_PLAN_REVIEW
                elif fr.unknown_heads:
                    heads = ", ".join(sorted(head[:12] for head in fr.unknown_heads))
                    reason = REPORT_HEAD_UNKNOWN.format(heads=heads)
                else:
                    reason = REPORT_STALE_PASS
                c["reasons"].append(reason + review_bounds)
            else:
                c["reasons"].append("report review-pass, but no REVIEW pass for its own work covers the branch "
                                    "head — code after the reviewed head, or no attestation")
        elif archived:
            c["reasons"].append("archived Tier 2+ plan without a REVIEW pass covering the branch head "
                                "(run /review, then attest)")
        elif rep and rep["state"] == "done":
            c["reasons"].append(DONE_BOARDS_NOTHING)
        elif housekeeping:
            c["reasons"].append(f"archives {len(housekeeping)} plan(s) of other work only — none is this "
                                "branch's own, and another work's clearance does not clear this branch")
        else:
            c["reasons"].append(NOT_FINISHED)
        # a file shared with a branch aboard is no reason to wait: git merges
        # the batch, a conflict drops the later candidate (`build_train`), and
        # the gates read reviewed content as git's merge of the reviewed works
        # (v2.55) — downstream three reviewed branches waited a train for a
        # shared test, contract doc or registry file
        can_board = (c["by"] or origin_cleared) and not (open_q or branch_unreadable or template_blocked
                                                       or report_blocked or critical_blocked)
        carried_holds = origin_holds if origin_path is not None else holds
        if can_board and carried_holds.keys() - never_held_parent - {b}:
            carried = _carried_holds(root, base_sha, tip, b, carried_holds,
                                     lambda h: {snap.seen.get(h), snap.origin.get(h)} - {None},
                                     never_held_parent)
            if carried is None:
                c["reasons"].append(HELD_RANGE_UNREAD.format(branch=b, bounds=bounds))
                stacked_blocked = True
            elif carried:
                held_branch, head = carried[0]
                c["reasons"].append(HELD_PARENT.format(branch=held_branch, head=head[:12], bounds=bounds,
                                                       reason=_hold_reason(carried_holds[held_branch])))
                stacked_blocked = True
        if can_board and not stacked_blocked:
            c["eligible"] = True
            if origin_cleared:
                c["by"] = ORIGIN_PASS + tip[:12]
        out.append(c)
    lap("main_loop")
    refused = _umbrella_order(root, base_sha, [c["branch"] for c in out if c["eligible"]])
    refused.update(_umbrella_closing(root, base_sha, {c["branch"]: c["sha"] for c in out
                                                      if c["eligible"] and c["branch"] not in refused}))
    for c in out:
        if c["branch"] in refused:
            c["eligible"] = False
            c["reasons"].append(refused[c["branch"]])
    if os.environ.get(PROFILE_ENV):
        print(json.dumps({"train_plan_profile": {**profile, "branches": len(branches), "read": read_in_full,
                                                 "skipped": sum(1 for c in out if c.get("skipped"))}}),
              file=sys.stderr)
    if snapshot is not None:
        snapshot["no_lead"] = no_lead
        if origin_reports is not None and any((c["by"] or "").startswith(ORIGIN_PASS) for c in out):
            snapshot["origin_reports_seen"] = origin_reports
    return out


def _umbrella_order(root: Path, target: str, branches: list[str]) -> dict[str, str]:
    """U3.5 (AC-12): the passengers that are umbrella parts and may not land on the pinned
    `target` yet, with the reason. An unreadable policy refuses every one of them."""
    if not branches:
        return {}
    try:
        return _umbrella.order_refusals(root, target, branches)
    except (_review.GitReadError, _umbrella.PolicyError, OSError, ValueError) as exc:
        return {b: f"umbrella order unknown — {exc}" for b in branches}


def _umbrella_closing(root: Path, target: str, tips: dict[str, str]) -> dict[str, str]:
    """U3.7 (`umbrella.authoritative_integration`): the passengers whose range would close an
    umbrella on the pinned `target` — its archive move or the drop of its last open part, a
    quiet range the train would merge without a run — with the reason: the closing landing runs
    through `finish --apply --tests`. Flag off: nothing is read (the base). An unreadable flag
    refuses a closing passenger; a range that touches a policy and cannot be told refuses."""
    if not tips:
        return {}
    armed, unread = _umbrella.integration_state(root)
    if armed is False:
        return {}
    out: dict[str, str] = {}
    for branch, tip in tips.items():
        try:
            stems = _umbrella.close_check(root, target, tip)
        except (_review.GitReadError, _umbrella.PolicyError, OSError, ValueError) as exc:
            out[branch] = f"umbrella close unknown — {exc}"
            continue
        if stems:
            why = f" ({unread}: the flag fails closed)" if armed is None else ""
            out[branch] = (f"closes umbrella {', '.join(stems)}{why} — the closing landing runs the configured "
                           f"suite through `{_umbrella.INTEGRATE}`, not the train (authoritative integration)")
    return out


def _journal_passes_tree(root: Path, ref: str) -> list[dict]:
    """Read all journal `.md` blobs at `ref` in one `git cat-file --batch` call
    via `check_review._blob_texts()` (fail-closed on unreadable/non-plain modes — P4.2)."""
    raw = _git_bytes(root, "ls-tree", "-r", "-z", ref, "--", JOURNAL)
    if raw is None:
        return []
    shas: list[str] = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        meta, sep, path_b = entry.partition(b"\t")
        if not sep:
            return []
        parts = meta.split(b" ")
        if len(parts) != 3:
            return []
        mode, typ, sha_b = parts
        rel = path_b.decode("utf-8", "surrogateescape")
        if not rel.endswith(".md"):
            continue
        if mode not in (b"100644", b"100755") or typ != b"blob":
            return []
        shas.append(sha_b.decode("ascii", "replace"))
    if not shas:
        return []
    try:
        texts = _review._blob_texts(root, shas)
    except _review.GitReadError:
        return []
    return _review.review_passes(root, [texts[s] for s in shas], ref)


def _covers(root: Path, passes: list[dict], ids: set[str], tier: int, tip: str,
            own: list[dict] | None = None, base: str | None = None, *,
            fresh: Callable[[dict], bool] | None = None) -> bool:
    """Does a clearing REVIEW pass cover the branch as it stands NOW? A pass
    whose reviewed content the branch no longer is — code nobody reviewed
    came after it, or a merge changed it — clears the plan but not these commits —
    downstream, a branch merged by one train got new commits and boarded the
    next on its old clearance. The same rule as the review gate's stale check
    (`check_review._unreviewed_paths`), judged at the branch tip. Passes
    without a head (older records) count only when no pass for the work has
    one, and only from the branch's OWN journal (`own`): a headless pass on
    main was written for earlier work and cannot vouch for new commits
    (downstream refutation). The own-family rule is read at `base` — boarding's
    base SHA (#391) — else at the checkout's integration ref. The report
    route also requires coverage using only fresh code passes."""
    if fresh is not None and not _covers(root, passes, ids, tier, tip, own, base):
        return False
    req = min(tier, 3)
    deciding = _review.clearing_passes(root, passes, tier, base)  # the gate's answer which passes count (#241)
    clearing = [r for r in deciding if r["work"] in ids and int(r["tier"]) >= req]
    with_head = [r for r in clearing if r.get("head")]
    if fresh is not None:
        with_head = [r for r in with_head if fresh(r)]
    if not with_head:
        if any(r.get("head") for r in passes if r["work"] in ids):
            return False
        own_ids = {id(r) for r in (own or [])}
        return any(id(r) in own_ids and (fresh is None or fresh(r)) for r in clearing)
    if fresh is not None:
        deciding = [r for r in deciding if fresh(r)]
    reviewed = _review._reviewed_heads(deciding, tier, _review._known_work(root, ref=tip))
    if fresh is not None and not reviewed and tip and not tip.startswith("-"):
        # For a single-parent attestation commit, every possible integration
        # fork is at or below the reviewed parent. With no supporting heads the
        # expected tree is that parent's tree, regardless of the integration ref.
        try:
            parent = _out(root, "rev-list", "--parents", "-n", "1", tip, "--").split()
        except (OSError, subprocess.TimeoutExpired):
            parent = []  # the general coverage check can still establish the answer
        if len(parent) == 2:
            for record in with_head:
                head = record["head"]
                if parent == [tip, head] and _review._unreviewed_at(root, head, "", tip, None, ()) == set():
                    return True
    for r in with_head:
        late = _review._unreviewed_paths(root, r["head"], tip, reviewed, r.get("base") or "",
                                         r.get("patch") or "")
        if late is not None and not late:
            return True
    return False


def _origin_pass_problem(root: Path, base: str, tip: str, fr: Freshness, branch_passes: list[dict],
                         passes: list[dict], ids: set[str], tier: int) -> str | None:
    if not fr.compared.cap_readable:
        return "origin pass journal is unreadable"
    records = [r for r in branch_passes if r["work"] in ids and r.get("mode") != "delta"
               and _review.GIT_SHA.fullmatch(r.get("base", "")) and _review.GIT_SHA.fullmatch(r.get("head", ""))
               and not _review.independence_problems(int(r["tier"]), "pass", r["independence"].split(","))
               and fr.fresh(r)]
    try:
        invalid = _pinned_invalid(root, base, tip, records)[0] if records else {}
        proof = {_review._record_identity(r) for r in records if id(r) not in invalid}
        if not proof or not _covers(root, passes, ids, tier, tip, branch_passes, base,
                                    fresh=lambda r: _review._record_identity(r) in proof):
            return f"origin pass needs a fresh full code review at tier {tier} covering the branch head"
    except (_review.GitReadError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return f"cannot read origin pass coverage: {exc}"
    if blocks := _standing_blocks(root, base, tip, fr, work_ids=ids):
        return "origin pass held: " + blocks[0][:300]
    return None


def _journal_passes_branch(root: Path, base: str, branch: str) -> list[dict]:
    """Read journal `.md` blobs touched by `base...branch` in one `cat-file --batch`
    call via `--raw --no-abbrev --no-renames -z --diff-filter=d` (preserves three-dot
    fork semantics and full OIDs even with short `core.abbrev` — P4.2 / refute BUG 1)."""
    raw = _git_bytes(root, "diff", "--raw", "--no-abbrev", "--no-renames", "-z",
                     "--diff-filter=d", f"{base}...{branch}", "--", JOURNAL)
    if raw is None:
        return []
    tokens = raw.split(b"\0")
    shas: list[str] = []
    i = 0
    while i + 1 < len(tokens):
        header, path_b = tokens[i], tokens[i + 1]
        i += 2
        if not header:
            continue
        if not header.startswith(b":"):
            return []
        parts = header[1:].split(b" ")
        if len(parts) < 5:
            return []
        _oldmode, newmode, _oldsha, newsha, _status = parts[:5]
        rel = path_b.decode("utf-8", "surrogateescape")
        if not rel.endswith(".md"):
            continue
        if newmode not in (b"100644", b"100755"):
            return []
        shas.append(newsha.decode("ascii", "replace"))
    if not shas:
        return []
    try:
        texts = _review._blob_texts(root, shas)
    except _review.GitReadError:
        return []
    return _review.review_passes(root, [texts[s] for s in shas], branch)


def departure(cands: list[dict], root: Path, *, min_candidates: int, max_wait_hours: float,
              lane_lines: list[str] | None = None) -> tuple[bool, str]:
    aboard = [c for c in cands if c["eligible"]]
    if not aboard:
        return False, "nobody aboard"
    # a held `scoped` lane does not hold the train: the suite runs on `full`,
    # niced beside the short runs (downstream: serial pre-pushes held `scoped`
    # all morning and one train left in a day, five reviewed candidates
    # waiting). A held `full` or unknown lane does: the suite would queue
    # behind it and a lane timeout reads red.
    lanes = _tower.lanes(root) if lane_lines is None else lane_lines
    busy = [ln for ln in lanes if "held by" in ln and not ln.startswith("scoped:")]
    if busy:
        return False, f"lane busy: {busy[0]}"
    reds = [g for g in _tower.red_gates(root) if g["age_days"] >= 0]
    if reds:
        return False, "gate red on this clone: " + ", ".join(
            g["gate"] + (f" ({g['reason']})" if g.get("reason") else "") for g in reds)
    if len(aboard) >= min_candidates:
        return True, f"{len(aboard)} aboard (min {min_candidates})"
    oldest = max((c.get("hours_waiting") or 0) for c in aboard)
    if oldest >= max_wait_hours:
        return True, f"oldest candidate waited {oldest} h (max {max_wait_hours})"
    return False, f"{len(aboard)} aboard, oldest {oldest} h — waiting for {min_candidates} or {max_wait_hours} h"


# --- U7.1: the adaptive train (`train.adaptive` in the testing config, off) ---------------------
# Additive increase, multiplicative decrease over the batched boarding selection: k starts at
# `train.max_aboard`; a first-run green round with k aboard raises it by one, a first-run red
# the batch is blamed for (not the environment, lane, load, disk or base) halves it, anything
# else keeps it. k and why are kept in the phases row (`adaptive`); who did not fit boards
# first next time, by first offer time. The armed single-passenger route is not touched.
_NOT_BATCH = {"lane-held": "lane", "load": "load", "load-stop": "load", "disk-full": "disk",
              "environment": "environment", "suite-aborted": "environment", "base-red": "base"}


def adaptive_settings(root: Path) -> dict | None:
    """{"max_aboard"} when `train.adaptive` is on in the checkout's testing config, else None.
    Only the `train` block is read here: without it (or without a readable file) the train is
    the base's, whatever else the file holds — the base's readers judge the rest. An invalid
    `train` block raises `testing_config.ConfigError` (the caller refuses)."""
    import testing_config  # noqa: PLC0415

    try:
        data = json.loads((root / testing_config.CONFIG).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or "train" not in data:
        return None
    block = testing_config._train_block(data["train"])
    return {"max_aboard": block["max_aboard"]} if block["adaptive"] else None


def _last_adaptive(root: Path) -> dict | None:
    """The newest phases row's `adaptive` block; None when there is none or the rows cannot be
    read (k then starts at the ceiling)."""
    try:
        lines = (_train_dir(root) / PHASES_FILE).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("adaptive"), dict):
            return row["adaptive"]
    return None


def adaptive_state(root: Path, settings: dict) -> dict:
    """{k, max_aboard, overflow}: k from the newest row's `next_k` within the ceiling."""
    ceiling = settings["max_aboard"]
    last = _last_adaptive(root) or {}
    k = last.get("next_k")
    k = min(k, ceiling) if type(k) is int and k >= 1 else ceiling
    overflow = [o for o in last.get("overflow") or [] if isinstance(o, dict) and isinstance(o.get("branch"), str)]
    return {"k": k, "max_aboard": ceiling, "overflow": overflow}


def _adaptive_history(root: Path) -> dict | None:
    """What a plan's boarding read ({k, overflow}), read again; None when adaptive is off now or
    its config cannot be read (never equal to a plan's)."""
    try:
        settings = adaptive_settings(root)
    except Exception:  # noqa: BLE001 — unreadable: the plan's boarding is not confirmed
        return None
    if settings is None:
        return None
    state = adaptive_state(root, settings)
    return {"k": state["k"], "overflow": state["overflow"]}


def _adaptive_board(cands: list[dict], state: dict, now: float | None = None) -> None:
    """Seat at most k: last train's overflow first (by first offer time), then the oldest.
    Who does not fit stays behind with a reason and its first offer time."""
    now = time.time() if now is None else now
    offered = {o["branch"]: o.get("first_offered") or now for o in state["overflow"]}
    eligible = sorted((c for c in cands if c["eligible"]),
                      key=lambda c: (c["branch"] not in offered, offered.get(c["branch"], 0),
                                     -(c.get("hours_waiting") or 0), c["branch"]))
    state["overflow"] = []
    for rank, c in enumerate(eligible[:state["k"]]):
        c["board_rank"] = rank  # staging and the conflict preview merge in this order
    for c in eligible[state["k"]:]:
        c["eligible"] = False
        c["reasons"].append(f"the adaptive train takes {state['k']} this time — boards first on the next one")
        state["overflow"].append({"branch": c["branch"], "first_offered": offered.get(c["branch"], now)})


def _adaptive_row(state: dict, stamp: str, first: dict | None, rounds: list[dict]) -> dict:
    """The phases row's `adaptive` block: k this round, the first attempt's verdict (recorded at
    its boundary, with the passengers that rode it) and the cause of a red, and the k the next
    train starts from. Only a clean green first attempt that rode at least k raises k; only a
    red the train attributed to a passenger (an offender rule other than `unattributed`)
    halves it; everything else — an aborted or conflicted first attempt, an unattributed
    drop, an environment stop, a rebuild after a passenger hold, no attempt — keeps it."""
    first = first or {}
    head = rounds[0] if rounds else {}
    path = str(head.get("red_path") or "")
    offender = head.get("offender") if isinstance(head.get("offender"), dict) else {}
    rule = offender.get("rule")
    verdict = first.get("verdict") or "none"
    passengers = int(first.get("passengers") or 0)
    k = state["k"]
    nxt, cause = k, None
    if verdict in ("green", "red") and passengers < int(first.get("boarded", passengers)):
        cause = "conflicts"  # who rode is not who boarded: no signal on the size
    elif verdict not in ("green", "red", "none"):
        cause = verdict  # aborted (or another run state): no signal on the size
    elif verdict == "green":
        if path == "green" and len(rounds) == 1:
            nxt = min(k + 1, state["max_aboard"]) if passengers >= k else k
        else:
            cause = "rebuilt"  # green, then rebuilt (a passenger held during the run): no signal
    elif verdict != "none":
        if rule and rule != "unattributed":
            nxt, cause = max(1, k // 2), "batch"
        else:
            cause = "unattributed" if rule == "unattributed" else _NOT_BATCH.get(path, "unknown")
    return {"round": stamp, "k": k, "next_k": nxt, "max_aboard": state["max_aboard"], "passengers": passengers,
            "first_run": verdict, "red_cause": cause, "overflow": state["overflow"]}


def plan(root: Path, *, min_candidates: int, max_wait_hours: float, frontend_lane: bool = False) -> dict:
    local = local_integration(root)
    if local is None:
        raise SystemExit("train: no local main/master branch")
    # every branch of origin, before the base is chosen and the snapshot taken (#445)
    refreshed, fetch_problem = _fetch_branches(root)
    if fetch_problem:
        print(f"train: {fetch_problem}", file=sys.stderr)
    # other hosts' published reports: a steward's `blocked --sync` holds a branch
    # here too (#326). Best effort like the fetch above — a note, never a hold
    reports_refreshed = _report.fetch_reports(root)
    if not reports_refreshed:
        print("train: could not fetch the published reports from origin (offline, or no origin) — "
              "boarding reads the reports this clone has; another host's unfetched `blocked` holds nothing",
              file=sys.stderr)
    base = base_ref(root, local)
    # what boarding saw (#391, #335): the base's SHA and every report's identity —
    # each candidate carries its own `sha`
    snapshot: dict = {}
    if frontend_lane:
        cands = candidates(root, local, base, snapshot, frontend_lane=True)
        ordered = sorted((c for c in cands if c["eligible"]), key=lambda c: (c["committed_at"], c["branch"]))
        for later in ordered[1:]:
            later["eligible"] = False
            later["reasons"].append("the frontend lane takes one passenger; an older candidate boarded")
        min_candidates = 1
    else:
        origin_reports = _origin_report_sources(root) if refreshed and reports_refreshed else None
        pinned = None
        if origin_reports is not None:
            try:
                pinned = _snapshot(root, base, local, require_listing=True)
            except _review.GitReadError as exc:
                print(f"train: published review pointer unavailable — {exc}", file=sys.stderr)
                origin_reports = None
        cands = candidates(root, local, base, snapshot, pinned=pinned, origin_reports=origin_reports)
    adaptive = None
    if not frontend_lane and (settings := adaptive_settings(root)) is not None:
        adaptive = adaptive_state(root, settings)
        adaptive["history"] = {"k": adaptive["k"], "overflow": list(adaptive["overflow"])}  # rechecked under the lock
        _adaptive_board(cands, adaptive)
        min_candidates = min(min_candidates, adaptive["k"])
    ready, why = departure(cands, root, min_candidates=min_candidates, max_wait_hours=max_wait_hours)
    return {"integration": local, "base": base, **snapshot, "candidates": cands, "ready": ready, "why": why,
            "fetch_problem": fetch_problem, **({"adaptive": adaptive} if adaptive else {})}


# --- the run -------------------------------------------------------------------------------

# A suite run is judged by ONE rule, `decide`, over facts `read_facts` takes
# from the command, the run's output and the tree. "undefined" — the suite
# does not exist on this tree (a passenger introduces the make target or the
# script) — makes the tree *not comparable*: never red, nobody blamed. Every
# other failure is red. The rule was patched once per case downstream; each
# case is now a row of `decide` and a row of its table test
# (tests/test_train.py). Only the suite's own signals count: the stop lines of
# the suite's OWN make — the level right below the one the train runs at
# (`make train` puts the train at MAKELEVEL 1, so the suite's make prints
# `make[1]:`; run bare, `make:`) —, the train's own `sh` saying a command of
# the suite is not found, and the suite's own entry file missing from the
# tree. A deeper make, or a "not found" printed by a test that shells out, is
# red. `_run_batch` checks the base when a combined tree reads undefined: a
# base that HAS the suite makes that undefined a passenger's removal — red.
# Known limits, each read red (fail closed) unless said otherwise: a
# translated make (run the train with LC_ALL=C if a passenger introduces the
# suite); output redirected away from the train (`make test > log`); a
# target spelled through the shell (`make test-${X}`); a suite behind `;` or
# `||` (only the start of the command and what follows `&&` is the suite's
# own command); `python -m pytest tests/new` (a missing path is a tool's
# argument, not the suite's file). `make nope test` stops before `test` runs:
# undefined, as the suite as written does not exist. A pipe masks the exit
# code (`make test | tee log` is green if tee is) — the command's business.
# This reads text: a test printing make's exact stop line, or a nested make
# with MAKELEVEL cleared, can read undefined; the train then aborts or excuses
# a prefix, it never merges on it.
# "aborted" (v2.95) — the run said itself it measured nothing: a line in its
# abort marker (`SUITE_ABORT_ENV`) with a non-zero exit, or exit 75 (EX_TEMPFAIL)
# of the command itself. It is no verdict on the tree: the train's rule
# (`run_judged`) turns it into green, red or a stop that blames nobody, and the
# preboard check boards it unchecked. It is not "undefined", which can blame (a
# passenger removed the suite).
EXIT_75_REASON = "exit 75 (EX_TEMPFAIL), the suite refused to run"
MEMORY_EXIT_REASON = "killed (memory) — free memory or use a remote lane"

# make options that take their value as the next word
_MAKE_VALUE_OPTS = {"-C", "-f", "-I", "-o", "-W", "--directory", "--file", "--makefile", "--include-dir",
                    "--old-file", "--assume-old", "--what-if", "--new-file", "--assume-new",
                    "-l", "--load-average", "-E", "--eval"}
_SHELL_PUNCT = set("();<>|&")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# a line that can carry a fact: make's `***` lines, make's include line, "not found"
_FACT_LINE = re.compile(r"\*\*\* |: No such file or directory$|: (?:command )?not found$")
# a line that makes a run red whatever follows: kept without a cap
_RED_LINE = re.compile(r"\*\*\* \[|\*\*\* Waiting for unfinished jobs|, needed by ")
_INTERPRETERS = re.compile(r"^(?:sh|bash|dash|zsh|ksh|python[0-9.]*|node|ruby|perl)$")


class SuiteFacts(NamedTuple):
    """What one suite run says about itself — the inputs of `decide`, gathered
    by `read_facts`. The make facts are read at the suite's own make level,
    over every make call of the command."""
    rc: int                                    # the command's exit code
    targets: frozenset = frozenset()           # what the command asks make for (empty: no make call it can read)
    words: frozenset = frozenset()             # first words of the suite's own commands, not files in the tree
    recipe_failed: bool = False                # `make: *** [file:N: target] Error n`: a defined target failed
    needed_by: bool = False                    # `No rule to make target 'x', needed by 'y'`: a missing prerequisite
    no_rule: frozenset = frozenset()           # `No rule to make target 'T'.`: names make has no rule for
    missing_includes: frozenset = frozenset()  # `Makefile:N: x: No such file or directory`: make's include line
    not_found: frozenset = frozenset()         # the train's `sh: 1: w: not found`: words the shell did not find
    absent: frozenset = frozenset()            # the suite's entry file or directory, missing from the tree
    abort: tuple[str, ...] = ()                # the lines of the run's abort marker, first line first
    killed: bool = False                       # a make line `Error 137` or `Killed`: a process killed (#490)
    oom_delta: int = 0                         # the rise of the host's `oom_kill` counter during the run


def decide(f: SuiteFacts) -> tuple[str, str]:
    """`(state, reason)`, state "green", "red", "undefined" or "aborted" — the
    whole rule; the first row that applies decides. `abort_cause` names the row
    of an "aborted" verdict."""
    if f.rc == 0:
        return "green", "exit 0"
    # the run marked itself aborted (a held lane, a watchdog): no finding about the tree,
    # whatever make made of the exit (`make -k` turns a recipe's 75 into 2)
    if f.abort:
        return "aborted", f"a run aborted: {f.abort[0]}"
    # the suite itself refused to run (a lane called without make): not measured
    if f.rc == 75:
        return "aborted", f"a run aborted: {EXIT_75_REASON}"
    # a process was killed (#490): memory, the environment — never a red test
    if f.rc in (137, -9) or f.killed:
        return "aborted", f"a run aborted: {MEMORY_EXIT_REASON}"
    # the host killed a process for memory while the run ran: nothing was measured
    if f.oom_delta > 0:
        return "aborted", f"a run aborted: the host killed a process for memory ({f.oom_delta} oom_kill)"
    # any make call failing on a defined target makes the tree red, even when
    # a later call finds no rule (`make test; make -C examples test`)
    if f.recipe_failed:
        return "red", "a make call failed on a defined target"
    if f.needed_by:
        return "red", "a missing prerequisite (a rule needs a file that is gone)"
    # make names the include it cannot find first — also one named like the target
    if f.no_rule & f.missing_includes:
        return "red", "a missing include"
    # the script, makefile or directory the suite starts with is not on this tree
    if f.absent:
        return "undefined", "the suite's own file is not on this tree"
    # every stop is for a target the suite command names: its make target is not here
    if f.rc == 2 and f.no_rule and f.no_rule <= f.targets:
        return "undefined", "no rule for a target the suite command names"
    # the suite's own command is not found (and is no file in the tree: that one is broken)
    if f.rc == 127 and f.not_found & f.words:
        return "undefined", "the suite command itself is not found"
    if f.rc == 127:
        return "red", "exit 127 from a command inside the suite"
    return "red", f"exit {f.rc}"


def _strip_substitutions(cmd: str) -> str:
    """`cmd` with each `$(...)`, `$((...))` and backtick substitution replaced by one
    word — nested parentheses included (`make -j$((N+1)) test` keeps its target)."""
    out: list[str] = []
    i = 0
    while i < len(cmd):
        if cmd.startswith("$(", i):
            depth, j = 0, i + 1
            while j < len(cmd):
                depth += {"(": 1, ")": -1}.get(cmd[j], 0)
                if depth == 0:
                    break
                j += 1
            out.append("0")
            i = j + 1
        elif cmd[i] == "`":
            j = cmd.find("`", i + 1)
            out.append("0")
            i = len(cmd) if j < 0 else j + 1
        else:
            out.append(cmd[i])
            i += 1
    return "".join(out)


def _simple_commands(cmd: str) -> list[tuple[str, list[str]]]:
    """Split `cmd` into simple commands `(preceding_op, words)` via `shlex`,
    stripping `$(...)` / backtick substitutions and redirection targets."""
    cleaned = _strip_substitutions(cmd)
    try:
        lex = shlex.shlex(cleaned, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return []
    out: list[tuple[str, list[str]]] = []
    cur: list[str] = []
    sep = pending = ""
    redirect = False
    for w in tokens:
        if set(w) <= _SHELL_PUNCT:
            op = w.replace("(", "").replace(")", "")
            is_redir = "<" in op or ">" in op
            if cur and ((op and not is_redir) or op != w):
                out.append((sep, cur))
                cur = []
            if is_redir:
                redirect = True
            elif op:
                pending = op
            continue
        if redirect:
            redirect = False
            continue
        if not cur:
            sep, pending = pending, ""
        cur.append(w)
    if cur:
        out.append((sep, cur))
    return out


def _make_targets(words: list[str]) -> set[str]:
    """Targets a simple `make`/`gmake` invocation asks for (empty if not a make call)."""
    targets: set[str] = set()
    in_make = skip = False
    for w in words:
        if skip:
            skip = False
            continue
        if not in_make:
            in_make = Path(w).name in ("make", "gmake")
            continue
        if w in _MAKE_VALUE_OPTS:
            skip = True
            continue
        if w.startswith("-") or "=" in w or w.replace(".", "").isdigit():
            continue
        targets.add(w)
    return targets


_WRAPPER_VALUED = {
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "nice": {"-n", "--adjustment"},
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
}
_UV_VALUED = {"--with", "--python", "-p", "--project", "--directory", "--package",
              "--extra", "--group", "--env-file", "--with-requirements"}
# per interpreter: the letters of a short option that take the next word (or the rest
# of their cluster: `-Ilib`), the letters that take only the rest of their cluster
# (`-MTest::More`, `-W:no-deprecated`, `-i.bak`; `-l`/`-0` take digits only), the letters whose value is program text or a
# module (no entry file), and the long options that take the next word
_INTERPRETER_OPTS = {
    "shell": ("oO", "", "c", {"--rcfile", "--init-file"}),
    "python": ("WX", "", "cm", {"--check-hash-based-pycs"}),
    "node": ("rC", "", "ep", {"--require", "--import", "--loader", "--experimental-loader",
                              "--conditions", "--env-file", "--test-reporter",
                              "--test-reporter-destination", "--test-name-pattern",
                              "--test-skip-pattern", "--test-concurrency", "--input-type",
                              "--stack-size", "--max-old-space-size", "--inspect-port"}),
    "ruby": ("IrCE", "WTKxFi", "e", {"--encoding"}),
    "perl": ("I", "MmdDixFCV", "eE", set()),
}


def _interpreter_entry(name: str, words: list[str], j: int) -> list[str]:
    """The entry file of an interpreter call whose options start at `words[j]`."""
    family = ("shell" if name in ("sh", "bash", "dash", "zsh", "ksh")
              else "python" if name.startswith("python") else name)
    valued, attached, text, long_valued = _INTERPRETER_OPTS[family]
    chdir = ""  # `ruby -C dir x.rb` runs dir/x.rb
    while j < len(words) and words[j][:1] in "-+" and words[j] not in ("-", "--", "+"):
        opt = words[j]
        if opt.startswith("--"):
            if opt in ("--command", "--eval", "--print"):
                return []
            j += 2 if opt in long_valued else 1
            continue
        if opt[0] == "+" and family != "shell":
            break
        step = 1
        for k, letter in enumerate(opt[1:], start=1):
            if letter in attached:
                break
            if letter in text:
                return []
            if letter in valued:
                step = 2 if k == len(opt) - 1 else 1  # the value is the next word or the rest
                if family == "ruby" and letter == "C":
                    value = opt[k + 1:] if k < len(opt) - 1 else (words[j + 1] if j + 1 < len(words) else "")
                    chdir = posixpath.join(chdir, value)
                break
        j += step
    if j < len(words) and words[j] == "--":
        j += 1
    return [posixpath.join(chdir, w) for w in words[j:j + 1]]


def _entry_files(words: list[str]) -> list[str]:
    """Repo-relative entry files a simple command starts from (`./scripts/x.sh`,
    `python3 x.py`, `bash x.sh`, or `make -C dir -f file`). Empty for bare commands."""
    i = 0
    while i < len(words) and _ASSIGNMENT.match(words[i]):
        i += 1

    def skip_opts(idx: int, valued: set[str]) -> int:
        while idx < len(words) and words[idx].startswith("-") and words[idx] != "-":
            idx += 2 if words[idx] in valued else 1
        return idx

    while i < len(words):
        w, name = words[i], Path(words[i]).name
        if name in _WRAPPER_VALUED:
            i = skip_opts(i + 1, _WRAPPER_VALUED[name]) + (1 if name == "timeout" else 0)
            while name == "env" and i < len(words) and _ASSIGNMENT.match(words[i]):
                i += 1
        elif name in ("exec", "command", "time", "nohup"):
            i = skip_opts(i + 1, set())
        elif name == "uv" and words[i + 1:i + 2] == ["run"]:
            i = skip_opts(i + 2, _UV_VALUED)
        elif name in ("make", "gmake"):
            files, d, j = [], "", i + 1
            while j < len(words):
                opt, nxt = words[j], (words[j + 1] if j + 1 < len(words) else "")
                if opt in ("-C", "--directory"):
                    d = posixpath.join(d, nxt)
                    files.append(d)
                    j += 2
                elif opt in ("-f", "--file", "--makefile"):
                    files.append(posixpath.join(d, nxt))
                    j += 2
                elif opt.startswith("-C") and len(opt) > 2:
                    d = posixpath.join(d, opt[2:])
                    files.append(d)
                    j += 1
                elif opt.startswith("-f") and len(opt) > 2 and not opt.startswith("--"):
                    files.append(posixpath.join(d, opt[2:]))
                    j += 1
                else:
                    j += 1
            return files
        elif _INTERPRETERS.match(name):
            return _interpreter_entry(name, words, i + 1)
        else:
            return [w] if "/" in w else []
    return []


def _in_tree(base: str, path: str) -> str | None:
    """`path` relative to the tree, or None when it is none of the tree's
    (absolute, `~`, `$VAR`, outside)."""
    if not path or path[0] in "/~$":
        return None
    p = posixpath.normpath(posixpath.join(base, path))
    return None if p == ".." or p.startswith("../") else p


def abort_cause(f: SuiteFacts) -> str | None:
    """The cause of an "aborted" verdict, by `decide`'s row: "marker", "tempfail",
    "memory-exit" or "memory-host"; None for any other verdict. The train's abort rule
    keeps it per attempt: only "memory-host" never blames (#490)."""
    if decide(f)[0] != "aborted":
        return None
    return flakes.environment_cause(f.rc, f.abort, f.killed, f.oom_delta)  # one owner of the causes


def read_facts(cmd: str, rc: int, lines: list[str], makelevel: str = "0",
               exists: Callable[[str], bool] | None = None, abort: tuple[str, ...] = (),
               oom_delta: int = 0) -> SuiteFacts:
    """The facts of one run from the command, its exit code, its output lines,
    the MAKELEVEL the train runs at, the tree (`exists` answers for a path
    relative to it; None: the tree is not asked) and the lines of its abort
    marker (`_abort_lines`)."""
    commands = _simple_commands(cmd)
    targets: set[str] = set().union(*(_make_targets(c) for _sep, c in commands))
    # the suite's own commands: the start and whatever follows `&&` — behind
    # `;` or `||` an earlier failure is hidden, a missing fallback proves nothing
    own: list[tuple[str, list[str]]] = []
    for sep, c in commands:
        if sep not in ("", "&&"):
            break
        own.append((sep, c))
    is_file = exists or (lambda _p: False)
    words, absent, base = set(), set(), ""
    for _sep, c in own:
        first = next((w for w in c if not _ASSIGNMENT.match(w)), "")
        rel = _in_tree(base, first) if "/" in first else None
        if first and not (rel and is_file(rel)):
            words.add(first)
        if first == "cd" and len(c) > 1:
            d = _in_tree(base, c[c.index("cd") + 1])
            if d is None:
                break
            base = d
    # the file the suite starts from: only where nothing else could have run —
    # a single chain of `&&` (an absent first file stops it)
    if exists is not None and own == commands:
        base = ""
        for _sep, c in own:
            first = next((w for w in c if not _ASSIGNMENT.match(w)), "")
            if first == "cd":
                d = _in_tree(base, c[c.index("cd") + 1]) if len(c) > c.index("cd") + 1 else None
                if d is None:
                    break
                if not exists(d):
                    absent.add(d)
                    break
                base = d
                continue
            for f in _entry_files(c):
                p = _in_tree(base, f)
                if p is not None and not exists(p):
                    absent.add(p)
            break
    level = makelevel if makelevel.isascii() and makelevel.isdigit() else "0"
    # make's marker is found anywhere in a line: a recipe's output without a
    # final newline, or -j progress dots, run into it (`FAILEDmake: *** [...]`)
    mark = "g?make" + ("" if int(level) == 0 else rf"\[{int(level)}\]") + r": \*\*\* "
    text = "\n".join(lines)
    # GNU make 3.81 quotes `x', make under -k omits "Stop."
    no_rule = re.compile(mark + r"No rule to make target [`'](.+)'\.(?:\s+Stop\.)?$", re.MULTILINE)
    needed = re.compile(mark + r"No rule to make target [`'].*', needed by [`'].*'\.(?:\s+Stop\.)?$", re.MULTILINE)
    return SuiteFacts(
        rc=rc,
        targets=frozenset(targets),
        words=frozenset(words),
        # 4.x `[Makefile:2: test] Error 1`, 3.81 `[test] Error 1`, a signal `[…] Killed`;
        # -j prints "Waiting for unfinished jobs" once a job failed
        recipe_failed=bool(re.search(mark + r"(?:\[.+\] \S|Waiting for unfinished jobs)", text)),
        needed_by=bool(needed.search(text)),
        no_rule=frozenset(m.group(1) for m in no_rule.finditer(text) if not needed.match(m.group(0))),
        missing_includes=frozenset(re.findall(r"(?m)^[^\s:]+:\d+: (.+): No such file or directory$", text)),
        not_found=frozenset(re.findall(
            r"(?m)^sh: (?:line )?\d+: (.+): (?:not found|command not found|No such file or directory)$", text)),
        absent=frozenset(absent),
        abort=tuple(abort),
        # any make level (m3): a sub-make's `make[2]: *** [...] Killed` is the same kill
        killed=bool(flakes._KILLED.search(text)),
        oom_delta=oom_delta,
    )


def _one_minute_load() -> float | None:
    """The host's one-minute load average; None where it cannot be read (no
    `os.getloadavg`, as on Windows, or an OSError)."""
    getloadavg = getattr(os, "getloadavg", None)
    if getloadavg is None:
        return None
    try:
        return float(getloadavg()[0])
    except (OSError, TypeError, ValueError, IndexError):
        return None


def _cpus() -> int | None:
    """The CPUs this process may run on (`sched_getaffinity`, else `cpu_count`); None
    when neither says."""
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        try:
            n = len(affinity(0))
            if n > 0:
                return n
        except OSError:
            pass
    n = os.cpu_count()
    return n if n else None


def _load() -> str:
    one = _one_minute_load()
    if one is None:
        return "load unknown"
    return f"load {one:.1f} on {_cpus() or '?'} CPUs"


# --- a suite run that aborted (v2.95) ------------------------------------------------
# The train repeats a run that aborted once, after the host's load fell below its CPUs
# or ABORT_WAIT_S passed (constants, no configuration: nobody asked to tune them).
ABORT_RETRIES = 1
ABORT_WAIT_S = 600.0
ABORT_POLL_S = 10.0
ABORT_DIR = "suite-abort"     # under the train's directory: `<stamp>-<pid>.<n>`, one file per run
ABORT_BYTES = flakes.ABORT_BYTES
ABORT_LINES = flakes.ABORT_LINES
ABORT_LINE_CHARS = flakes.ABORT_LINE_CHARS
ABORT_STALE_S = 86400.0       # a marker this old is a killed train's: any cleanup removes it
_ABORT_CONTROL = flakes._ABORT_CONTROL
# what `wait_for_load` waits with; the tests replace them
_abort_clock = time.monotonic
_abort_sleep = time.sleep
# `n` of the marker path: every suite run of this process counts, the preboard probes too
_ABORT_RUNS = itertools.count(1)


def wait_for_load(log, *, budget: float | None = None, clock: Callable[[], float] | None = None,
                  sleep: Callable[[float], None] | None = None,
                  progress: Callable[[float, float, int], None] | None = None) -> tuple[float, str]:
    """Wait until the one-minute load is below the CPUs, at most `budget` seconds
    (ABORT_WAIT_S) — `(seconds waited, how it ended)`: "load", "budget", or "unread"
    when the load or the CPU count cannot be read (then nothing waits; the log says so).
    `progress(waited, load, cpus)` is called every LOAD_PROGRESS_S of the wait (v2.119 T:
    a wait of up to 30 min stays visible)."""
    budget = ABORT_WAIT_S if budget is None else budget
    clock = clock or _abort_clock
    sleep = sleep or _abort_sleep
    cpus = _cpus()
    if cpus is None:
        log("abort: no CPU count on this host — no wait for the load before the repeat")
        return 0.0, "unread"
    started = clock()
    mark = LOAD_PROGRESS_S
    while True:
        load = _one_minute_load()
        waited = clock() - started
        if load is None:
            log("abort: no load average on this host — no wait for the load before the repeat")
            return waited, "unread"
        if load < cpus:
            return waited, "load"
        if waited >= budget:
            return waited, "budget"
        if progress is not None and waited >= mark:
            with contextlib.suppress(Exception):  # a progress line costs nothing of the wait
                progress(waited, load, cpus)
            mark += LOAD_PROGRESS_S
        sleep(min(ABORT_POLL_S, budget - waited))


# --- a timeout under host load is the environment (v2.119 T, #501) -------------------------
# A suite run samples the host's load while it runs (`_LoadWatch`, like `_DiskWatch`) and
# scans its own failure sections (`flakes.TimeoutScan`). A red run whose failures are
# timeouts on a loaded host waits for the load and runs once more, quietly; nobody is
# blamed under load (docs/process/train.md, "Load").
LOAD_SAMPLE_S = flakes.LOAD_SAMPLE_S
LOAD_WAIT_S = 1800.0       # every load wait of one train together (owner, 2026-12-02)
LOAD_PROGRESS_S = 60.0     # one line per minute of a load wait
LOAD_WATCH_THREAD = "train-load-watch"
_load_wall = time.time     # the samples' clock; the tests replace it


def _load_sample() -> float | None:
    return _one_minute_load()


class _LoadWatch:
    """The one-minute load of a suite run: one sample at its start and one at its end,
    both synchronous, and one every LOAD_SAMPLE_S between them by a daemon thread. A
    sample that fails costs a sample, never the run."""

    def __init__(self) -> None:
        self.samples: list[tuple[float, float]] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stopped = False

    def _take(self) -> None:
        with contextlib.suppress(Exception):
            value = _load_sample()
            if value is not None:
                with self._lock:
                    self.samples.append((_load_wall(), float(value)))

    def _loop(self) -> None:
        while not self._stop.wait(LOAD_SAMPLE_S):
            self._take()

    def start(self) -> None:
        self._take()
        thread = threading.Thread(target=self._loop, name=LOAD_WATCH_THREAD, daemon=True)
        try:
            thread.start()
        except RuntimeError:
            return
        self._thread = thread

    def stop(self) -> None:
        """Idempotent: the last sample is taken once, after the thread has ended."""
        if self._stopped:
            return
        self._stopped = True
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=LOAD_SAMPLE_S)
        self._take()

    def read(self) -> list[tuple[float, float]]:
        with self._lock:
            return list(self.samples)


# one owner for reading a marker (flakes, A5): `finish --tests` and `test_select` read
# it the same way the train does
_abort_lines = flakes.abort_lines
_own_lane_line = flakes._own_lane_line
_train_lane_dir = flakes.lane_dir


def _abort_marker(root: Path, stamp: str) -> Path | None:
    """A fresh, empty marker for the next suite run of this train: its own path, so a
    late writer of an earlier run marks nothing here. None when it cannot be made."""
    try:
        folder = _train_dir(root) / ABORT_DIR
        folder.mkdir(exist_ok=True)
        path = folder / f"{stamp}-{os.getpid()}.{next(_ABORT_RUNS)}"
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600))
    except OSError:
        return None
    return path


def _clear_aborts(root: Path, stamp: str) -> None:
    """Remove this train's markers (`<stamp>-<pid>.*`): what a run left behind — and
    every marker older than ABORT_STALE_S, whoever made it: a killed train cleans up
    nothing, and a live run's marker is as young as the run."""
    try:
        folder = _train_dir(root) / ABORT_DIR
        own = set(folder.glob(f"{stamp}-{os.getpid()}.*"))
        stale = time.time() - ABORT_STALE_S
        for f in folder.iterdir() if folder.is_dir() else ():
            with contextlib.suppress(OSError):
                if f in own or f.lstat().st_mtime < stale:
                    f.unlink()
    except OSError:
        pass


# --- a full disk (v2.98 B1) -----------------------------------------------------------------
# The train checks the disks it writes to — the one under its worktrees, the temp dir's —
# before every build (after the old tree is gone), before every judge and around every suite
# run. Under the floor (`process_git.disk_use`, `low_free`: less than PROCESS_DISK_FLOOR_GB
# free) nobody of this run filled it: `DiskFull`. Over the percentage limit with room it only
# warns, once per disk and run (#446).
# What is said once per run: a misconfigured bound (its problem) and a disk over the limit
# (`warn <disk>`); `_run_batch` empties it as a run starts, the log still gets every note.
_DISK_NOTES: set[str] = set()
# a suite run's free space is sampled this often (r3 P2-1), by a thread of this name
DISK_SAMPLE_S = 10.0
DISK_WATCH_THREAD = "train-disk-watch"


# the readers live in process_git (v2.102 M5: tools/release.py checks the same disks)
_nearest_dir = process_git.nearest_dir
_temp_root = process_git.temp_root


def _disk_paths(where: Path) -> tuple[Path, ...]:
    """The disks the train writes to from `where`: its own (the nearest directory that
    exists), then the temp dir's — once each."""
    return tuple(dict.fromkeys((_nearest_dir(Path(where)), _nearest_dir(_temp_root()))))


def _disk_full(where: Path, log) -> str | None:
    """`disk-full <path> <use>% <free> GiB free` for the first disk under the floor — the one
    holding `where` (measured at the nearest directory that exists), then the temp dir's — or
    None. A use that cannot be read is a note, never full; a misconfigured bound is a note,
    and its default holds (dispatch refuses on it; a train that stopped checking would read
    a full disk as red passengers again). A disk over the limit with room is a warning."""
    over = _disk_over(where, log)
    return over[1] if over else None


def _disk_key(path: Path) -> str:
    """One disk, however many of the train's paths lie on it: its device, else the path."""
    try:
        return f"warn dev:{os.stat(path).st_dev}"
    except OSError:
        return f"warn {path}"


def _disk_over(where: Path, log) -> tuple[Path, str] | None:
    """`_disk_full` with the directory it measured: `(path, line)`, or None."""
    for path in _disk_paths(where):
        use = process_git.disk_use(path, fallback=True)
        if use.problem:
            log(f"disk: note — {use.problem}")
            if use.problem not in _DISK_NOTES:
                _DISK_NOTES.add(use.problem)
                checked = "not checked" if use.use_pct is None else \
                    f"checked against the default {process_git.DISK_LIMIT_PCT}% and {process_git.DISK_FLOOR_GB} GiB free"
                print(f"train: note — {use.problem}; the disk is {checked}", file=sys.stderr)
        if use.low_free:
            return path, process_git.disk_full_line(path, use.use_pct, use.free)
        if use.over_pct and use.use_pct is not None and _disk_key(path) not in _DISK_NOTES:
            _DISK_NOTES.add(_disk_key(path))
            warning = (f"warning — {path} is {use.use_pct:.0f}% full (limit {use.limit:g}%, "
                       f"{process_git.DISK_LIMIT_ENV}), {(use.free or 0) / process_git.GIB:.1f} GiB free; "
                       f"the train goes on and halts below {use.floor:g} GiB free "
                       f"({process_git.DISK_FLOOR_ENV}) — {_clear_hint(path, Path(where))}")
            log(f"disk: {warning}")
            print(f"train: {warning}", file=sys.stderr)
    return None


def _on_disk(path: Path, disk: Path) -> bool:
    """Is `path` (its nearest directory that exists) on the filesystem of `disk`? Unreadable: yes."""
    try:
        return os.stat(_nearest_dir(path)).st_dev == os.stat(disk).st_dev
    except OSError:
        return True


def _clear_hint(disk: Path, where: Path) -> str:
    """What the steward clears on the full disk: which of the train's tree and the temp dir
    are on it, and what lies there — old test basetemps in the temp dir, merged worktrees
    with their environments beside the train's (v2.98: `tidy.py` alone frees no basetemp)."""
    tmp = _temp_root()
    tree = "the checkout" if (where / ".git").exists() else "the train's tree"
    on = [what for what, path in ((f"{tree} {where}", where), (f"the temp dir {tmp}", tmp))
          if _on_disk(path, disk)]
    clear = ([f"old test basetemps under {tmp} (pytest-of-*, other runs' leftovers)"]
             if _on_disk(tmp, disk) else []) + [f"merged worktrees and their environments (`{process_git.CLEANUP_CMD}`)"]
    return (f"on it: {', '.join(on) or f'{disk}'}; clear there: " + "; ".join(clear))


def _halt_if_disk_full(where: Path, log) -> None:
    """A check point: `DiskFull` when a disk the train writes to is under the floor."""
    over = _disk_over(where, log)
    if over:
        disk, why = over
        hint = _clear_hint(disk, Path(where))
        log(f"{why} — the train halts: no passenger of this run filled it ({hint})")
        raise DiskFull(why, hint)


class _DiskWatch:
    """The free space of a suite run's disks, sampled every DISK_SAMPLE_S seconds by a daemon
    thread while the run lasts (r3 P2-1): the lowest reading per disk. It reads
    `process_git.disk_use` itself — never `_disk_over`, which logs and fills `_DISK_NOTES` —
    and stops nothing: a suite that fills the disk and cleans up before it ends is seen
    here, not after the run. `_sh` starts and stops it; `_marked_sh` asks it."""

    def __init__(self, paths: tuple[Path, ...]) -> None:
        self.paths = paths
        self.lowest: dict[Path, process_git.DiskUse] = {}
        # the thread may still write after `stop()`: a `disk_usage` that hangs past the join
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _sample(self) -> None:
        for path in self.paths:
            use = process_git.disk_use(path, fallback=True)
            with self._lock:
                seen = self.lowest.get(path)
                if use.free is not None and (seen is None or seen.free is None or use.free < seen.free):
                    self.lowest[path] = use

    def _loop(self) -> None:
        while True:
            with contextlib.suppress(Exception):  # a sample that fails costs a sample, never the run
                self._sample()
            if self._stop.wait(DISK_SAMPLE_S):
                return

    def start(self) -> None:
        """A thread that cannot start costs the watch, never the run: the readings before
        and after it still decide."""
        thread = threading.Thread(target=self._loop, name=DISK_WATCH_THREAD, daemon=True)
        try:
            thread.start()
        except RuntimeError:
            return
        self._thread = thread

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=DISK_SAMPLE_S)

    def low_line(self) -> str | None:
        """`disk-full …` for the first disk whose lowest sample was under the floor, or None."""
        with self._lock:
            lowest = dict(self.lowest)
        for path, use in lowest.items():
            if use.low_free:
                return process_git.disk_full_line(path, use.use_pct, use.free)
        return None


def _as_verdict(got) -> tuple[str, str, str | None]:
    """A `_sh` answer as `(state, reason, cause)`: a stand-in that answers the state
    alone reads as the exit-75 abort it always meant."""
    if isinstance(got, tuple):
        return got
    return got, "", "tempfail" if got == "aborted" else None


def _marked_sh(root: Path, stamp: str, cwd: Path, cmd: str, log, *args, **kw) -> tuple[str, str]:
    """`_marked_verdict` without the cause."""
    return _marked_verdict(root, stamp, cwd, cmd, log, *args, **kw)[:2]


def _marked_verdict(root: Path, stamp: str, cwd: Path, cmd: str, log, *args,
                    **kw) -> tuple[str, str, str | None]:
    """One suite run with its own abort marker: `_sh` with the marker, then
    `(state, reason)` — the reason of an "aborted" run is the marker's first line
    (or exit 75), "" otherwise. The marker is removed afterwards: a writer that keeps
    the contract (append, never create) cannot bring it back. A marker that cannot be
    made runs the suite without one, and says so.
    The disk (v2.98 B1, #446): under the floor before the run, `DiskFull`; a run that is
    not green (red or undefined) whose disk was under the floor after it, or at its lowest
    during it (`_DiskWatch`, with and without a marker), measured nothing — "aborted", the
    reason `disk-full <path> <use>% <free> GiB free` (read here, not from the marker: on a
    full disk it cannot be made). Never a match on the output: a suite that prints
    `No space left on device` (a test's source line) is no measurement (r2 M3).
    The third value is the abort's cause (`abort_cause`; "disk-full" for the disk rule,
    None when not aborted)."""
    _halt_if_disk_full(cwd, log)
    watch = _DiskWatch(_disk_paths(cwd))
    path = _abort_marker(root, stamp)
    lines: tuple[str, ...] = ()
    # the train's lane directory, absolute, for every suite run (the preboard too, and a
    # configuration without `full`): a relative `lane_dir` would resolve per worktree, and a
    # real give-up in a probe would name a foreign `dir=` (`_abort_lines`)
    lane_dir = _train_lane_dir(root)
    if lane_dir is not None:
        import lane as _lane  # noqa: PLC0415 — `_train_lane_dir` imported it already
        kw["env"] = {**(kw.get("env") or {}), _lane.DIR_ENV: str(lane_dir)}
    if path is None:
        log(f"abort marker not made in {TRAIN_DIR}/{ABORT_DIR} — `{cmd}` runs without {SUITE_ABORT_ENV}")
        state, _why, cause = _as_verdict(_sh(cwd, cmd, log, *args, verdict=True, disk_watch=watch, **kw))
    else:
        try:
            state, _why, cause = _as_verdict(_sh(cwd, cmd, log, *args, verdict=True, abort=path,
                                                 abort_lane_dir=lane_dir, disk_watch=watch, **kw))
            lines = _abort_lines(path, lane_dir) if state == "aborted" else ()
            if lines and state == "aborted":
                cause = "marker"
        finally:
            with contextlib.suppress(OSError):
                path.unlink()
    if state in ("red", "undefined"):
        full = _disk_full(cwd, log)
        if full:
            log(f"$ {cmd} → {state}, and {full} after it — the run measured nothing: aborted")
            return "aborted", full, "disk-full"
        low = watch.low_line()
        if low:
            log(f"$ {cmd} → {state}, and {low} at its lowest during the run — the run measured nothing: aborted")
            return "aborted", low, "disk-full"
    if state != "aborted":
        return state, "", None
    if lines:
        return state, lines[0], cause
    # no marker line: exit 75 or a memory kill aborted the run
    return state, _why.removeprefix("a run aborted: ") if cause in ("memory-exit", "memory-host") \
        else EXIT_75_REASON, cause


def _echo(text: str, end: str = "\n") -> None:
    """Print what the suite prints, also where stdout cannot encode it (an
    ASCII terminal and a `€` in a test name): replaced, never a traceback."""
    try:
        print(text, end=end, flush=True)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(text.encode(enc, "replace").decode(enc), end=end, flush=True)


# #535 T1: the failure text of a run that is not green, in the run log. Whole escape
# sequences go first — CSI; OSC, DCS, SOS, PM and APC strings up to their ST or BEL, an
# unterminated one to the end of the line; then any other two-byte ESC sequence — then
# single C0 controls (tab kept), C1 and DEL, and the Unicode line and paragraph separators
_ESC_SEQ = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]?"
                      r"|\x1b[\]PX^_](?:[^\x07\x1b]|\x1b(?!\\))*(?:\x07|\x1b\\|$)"
                      r"|\x1b[ -/]*[0-~]?")
_CONTROL = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")
FAILURE_LINE_CHARS = 500
FAILURE_LINES = 200
FAILURE_BYTES = 32 * 1024
FAILURE_CMD_CHARS = 200


def _clean_output(line: str) -> str:
    """One output line as the log may hold it: no escape sequence, no control character,
    at most FAILURE_LINE_CHARS characters."""
    return _CONTROL.sub("", _ESC_SEQ.sub("", line))[:FAILURE_LINE_CHARS]


class _FailureTail:
    """The last lines of a run's output, cleaned, bounded to FAILURE_LINES lines and
    FAILURE_BYTES bytes of UTF-8 — whichever is smaller; `seen` counts every line fed."""

    def __init__(self) -> None:
        self.lines: deque[str] = deque()
        self.seen = 0
        self._bytes = 0

    def feed(self, line: str) -> None:
        self.seen += 1
        line = _clean_output(line)
        self.lines.append(line)
        self._bytes += len(line.encode("utf-8", "replace"))
        while len(self.lines) > FAILURE_LINES or (self._bytes > FAILURE_BYTES and self.lines):
            self._bytes -= len(self.lines.popleft().encode("utf-8", "replace"))


def _failure_block(lines, cmd: str, *, seen: int | None = None) -> list[str]:
    """The log lines of a failure text: a header, then each kept line after `| ` — no
    output line can read as a train line. `seen`: how many lines the run printed (default:
    `lines`). Nothing when the run printed nothing."""
    tail = _FailureTail()
    for line in lines:
        tail.feed(line)
    total = tail.seen if seen is None else seen
    if not total:
        return []
    head = _clean_output(cmd)[:FAILURE_CMD_CHARS]
    return [f"failure text of {head}: last {len(tail.lines)} of {total} lines", *(f"| {x}" for x in tail.lines)]


def _sh(cwd: Path, cmd: str, log, timeout: float | None = None, *, verdict: bool = False, **kw):
    """`_sh_verdict`'s state alone; with `verdict` the whole `(state, reason, cause)` —
    `_marked_verdict` asks here, so one seam runs every suite command."""
    got = _sh_verdict(cwd, cmd, log, timeout, **kw)
    return got if verdict else got[0]


def _sh_verdict(cwd: Path, cmd: str, log, timeout: float | None = None, *, timeout_state: str = "red",
                env: dict[str, str] | None = None, abort: Path | None = None,
                disk_watch: _DiskWatch | None = None,
                abort_lane_dir: Path | None = None,
                keep: list[str] | None = None, observe: dict | None = None,
                signatures: list[str] | tuple[str, ...] = ()) -> tuple[str, str, str | None]:
    """Run cmd, streaming its output; "green", "red", "undefined" (the
    command or make target does not exist on this tree) or "aborted" (only
    with `abort`, or on exit 75) — `decide`'s verdict.
    Past `timeout` seconds its whole process group is killed: `timeout_state` —
    red for the preflight, the suite and the deploy; the preboard check asks
    for "undefined" (a slow check says nothing about the candidate, #386).
    `env` extends the inherited environment, never replaces it — except for
    SUITE_ABORT_ENV, which no command inherits: it is `abort`, the marker of a
    suite run (`_marked_sh`), and only there; `abort_lane_dir` is its lane directory
    (`_abort_lines`). `disk_watch` (only `_marked_sh` passes it: a suite run) samples the
    free space while the command runs, until it returns — also when the timeout kills it.
    `keep` collects, however long the output, the lines the narrowed re-run binds to
    (#490): every `lane: remote` summary and the heal plugin's import failure.
    Returns `(state, reason, cause)` — the cause of an "aborted" run (`abort_cause`), else
    None; the host's `oom_kill` counter is read around the run (#490).
    `observe` (a suite run, v2.119 T): filled with what the load rule reads — the scan of
    the failure sections (`signatures`: the project's literal texts), the load samples
    (the watch is stopped before they are read), the CPUs, when each `lane: remote` line
    arrived, whether the timeout killed it, and the run's start and end."""
    _echo(f"train: $ {cmd}")
    oom_before = flakes.oom_counter()
    # the lines that can carry a fact, over the whole run: those that make a
    # run red whatever follows without a cap, the others the last 400
    red: dict[str, None] = {}
    kept: list[str] = []
    # no heal variable is inherited (Neon 2: as `flakes.certifying_run`); the caller's own pass
    child = {**flakes.clean_env({k: v for k, v in os.environ.items() if k != SUITE_ABORT_ENV}), **(env or {})}
    if abort is not None:
        child[SUITE_ABORT_ENV] = str(abort)
    import testing_config  # noqa: PLC0415
    # v2.118 #497: a remote lane inside caps its run before this timeout kills it
    child = testing_config.export_suite_deadline(child, timeout)
    load_watch = _LoadWatch() if observe is not None else None
    scan = flakes.TimeoutScan(signatures) if observe is not None else None
    remote: list[float] = []
    began = _load_wall()
    tail = _FailureTail()  # #535 T1: what a run that is not green said last

    def _observed(killed: bool) -> None:
        if observe is None or load_watch is None or scan is None:
            return
        load_watch.stop()  # before the samples are read: the last one is the run's end (F8b)
        observe.update(scan=scan.result(), samples=load_watch.read(), cpus=_cpus(), remote=list(remote),
                       killed=killed, start=began, end=_load_wall(), wt=cwd)
    try:
        if disk_watch is not None:
            disk_watch.start()
        if load_watch is not None:
            load_watch.start()
        proc = subprocess.Popen(["sh", "-c", cmd], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", env=git_environment(child),
                                start_new_session=(os.name != "nt"))
        assert proc.stdout is not None
        expired = threading.Event()

        def _expire() -> None:
            # the group: a child of `sh` holding stdout open would outlive `sh` alone
            expired.set()
            process_git.kill_process_group(proc, grace_s=1.0)

        timer = threading.Timer(timeout, _expire) if timeout is not None else None
        if timer:
            timer.daemon = True
            timer.start()
        try:
            for line in proc.stdout:
                _echo(line, end="")
                line = line.rstrip("\n")
                tail.feed(line)
                if keep is not None and len(keep) < flakes.KEEP_LINES \
                        and flakes._kept(line):
                    keep.append(line)
                if scan is not None:
                    scan.feed(line)
                    if flakes._KEEP_LINE.match(line):
                        remote.append(_load_wall())
                if _RED_LINE.search(line):
                    red[line] = None
                elif _FACT_LINE.search(line):
                    kept = (kept + [line])[-400:]
            rc = proc.wait()
        except BaseException:
            process_git.kill_process_group(proc, grace_s=1.0)
            raise
        finally:
            if timer:
                timer.cancel()
        if expired.is_set():
            _observed(True)
            log(f"$ {cmd} → killed after {timeout:g} s ({timeout_state})")
            for said in _failure_block(tail.lines, cmd, seen=tail.seen):
                log(said)
            _echo(f"train: `{cmd}` did not finish in {timeout:g} s — killed")
            return timeout_state, "timeout", None
        facts = read_facts(cmd, rc, [*red, *kept], os.environ.get("MAKELEVEL", "0"),
                           lambda p: (cwd / p).exists(),
                           abort=_abort_lines(abort, abort_lane_dir) if abort is not None else (),
                           oom_delta=flakes.oom_delta(oom_before, flakes.oom_counter()))
        state, why = decide(facts)
        _observed(False)
        log(f"$ {cmd} → exit {rc} ({state}{'' if rc == 0 else ' — ' + why + ', ' + _load()})")
        if state != "green":
            for said in _failure_block(tail.lines, cmd, seen=tail.seen):
                log(said)
        return state, why, abort_cause(facts)
    finally:
        if disk_watch is not None:
            disk_watch.stop()
        if load_watch is not None:
            load_watch.stop()


GATE_RUNNER_REL = "scripts/process/gate_runner.py"


def _run_gates(wt: Path, log, target: str | None = None, *,
               lane_pins: tuple[str, str] | None = None, no_cache: bool = False) -> bool:
    """Process gates on the tree in `wt`. No runner in the checkout means no
    gates; the start path is gate_invoke's decision, as in finish.py — a bare
    `sys.executable` cannot resolve the runner's PEP-723 dependencies, and the
    crash read as a red main (observed downstream). `target` (a full ref name)
    tells the gates where the merge goes, as the push hook does: the merge-only
    checks are hard here, before the push (v2.94). An aborted gate run stops
    the train through the suite-aborted path before it can assign blame."""
    if not (wt / GATE_RUNNER_REL).is_file():
        return lane_pins is None
    argv = gate_runner_argv(wt)
    env = {_review.PUSH_TARGETS_ENV: target} if target else None
    if argv is None:
        return False
    if lane_pins is not None:
        argv = [*argv, "--frontend-lane", *lane_pins]
    if no_cache:  # v2.135 I4: a head whose gates went red in this train writes no gate stamp
        argv = [*argv, "--no-cache"]
    state = _sh(wt, shlex.join(argv), log, env=env)
    if state == "aborted":
        raise SuiteAborted("the process gates aborted")
    return state == "green"



# trees whose suite this train saw green: the base it checks after a red batch
# is the tree an earlier train fast-forwarded to, so the suite need not run on
# it again (downstream a full suite took ~26 min). The gates still run: some
# read state beyond the tree (the issue tracker, the red ledger).
GREEN_SUITES = "green-suites"
GREEN_SUITES_KEPT = 200


def _suite_key(wt: Path, suite: str, scope_argv: list[str] | None = None) -> str:
    """`<evidence_tree> <evidence digest>`, or "" when the tree or the scope cannot be
    read (no memo). Uses `certificate.evidence_tree()` (excluding `.process-work/`) so
    bookkeeping-only commits on `main` never invalidate the base suite memo."""
    tree = certificate.evidence_tree(wt) or _out(wt, "rev-parse", "HEAD^{tree}")
    evidence = certificate.merge_evidence(wt, suite, scope_argv)
    # the digest is certificate's: memo and merge certificate name a suite alike (S6)
    return f"{tree} {certificate.evidence_hash(evidence)}" if tree and evidence else ""


def _suite_seen_green(root: Path, key: str) -> bool:
    if not key:
        return False
    try:
        lines = (_train_dir(root) / GREEN_SUITES).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return key in lines


def _remember_green_suite(root: Path, key: str) -> None:
    f = _train_dir(root) / GREEN_SUITES
    try:
        lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
        lines = [ln for ln in lines if ln != key][-(GREEN_SUITES_KEPT - 1):] + [key]
        process_git.atomic_write_text(f, "\n".join(lines) + "\n")
    except OSError:
        pass  # a memo that cannot be written only costs a later run

_LOGS_LOST: set[str] = set()  # logs a line could not be appended to: said once each on stderr


def _append_log(logfile: Path, *lines: str) -> None:
    """Append `lines` to the run's log, each with the time — best effort (v2.98): the log
    sits on a disk the train checks, and at 100 % its own line must not crash the run before
    it reaches `DiskFull`. A line that cannot be written is lost, said once per log on stderr."""
    now = _dt.datetime.now().isoformat(timespec="seconds")
    try:
        with logfile.open("a", encoding="utf-8") as fh:
            fh.writelines(f"{now} {line}\n" for line in lines)
    except OSError as exc:
        if str(logfile) not in _LOGS_LOST:
            _LOGS_LOST.add(str(logfile))
            print(f"train: note — the log {logfile} cannot be written ({exc}); the train goes on "
                  "without it", file=sys.stderr)


def _train_dir(root: Path) -> Path:
    """Logs and bookkeeping: inside the git common dir, never committed."""
    common = Path(_out(root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = root / common
    d = common / TRAIN_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _train_worktree(root: Path) -> Path:
    """The staging worktree is a sibling of the root (`<root>-train`), like
    dispatch's worktrees — NOT under `.git/`: a suite run there met tools
    that skip every path with a `.git` segment and saw an empty tree
    (observed downstream: a file lister that filters `.git`, a gate red
    for a reason nobody could reproduce in the root)."""
    return root.parent / f"{root.name}-train"


class _TrainBusy(Exception):
    """Another `train run` already holds `train.lock` (v2.105 P4.3 M4)."""


def _lock_contention(exc: _TrainBusy) -> bool:
    """FileLock's nonblocking path also wraps OS locking errors in _TrainBusy."""
    cause = exc.__cause__
    return not isinstance(cause, OSError) or cause.errno in (errno.EAGAIN, errno.EACCES, errno.EDEADLK)


class _TrainPathRefusal(SystemExit):
    """A reserved worktree path cannot be safely used."""


TRAIN_LOCK = "train.lock"


class _TrainLock(process_git.FileLock):
    """Exclusive non-blocking lock on `<git-common-dir>/process-train/train.lock`
    around writing `train run` invocations (exit 75 on contention, no history row,
    worktrees untouched)."""
    def __init__(self, root: Path, *, common: Path | None = None):
        directory = _train_dir(root) if common is None else common / TRAIN_DIR
        super().__init__(directory / TRAIN_LOCK, nonblocking=True,
                         busy_exc=lambda _msg: _TrainBusy(f"another train run holds {directory / TRAIN_LOCK}"))


def _has_submodules(root: Path, wt: Path, base: str) -> bool:
    """True if either `wt` or target `base` contains submodules/gitlinks (`.gitmodules`
    or mode `160000`), in which case in-place checkout falls back to full recreate."""
    if (wt / ".gitmodules").exists():
        return True
    for repo, ref in ((wt, "HEAD"), (root, base)):
        raw = _git_bytes(repo, "ls-tree", "-r", "-z", ref)
        if raw is None:
            return True  # unreadable tree: fall back safely
        for entry in raw.split(b"\0"):
            if entry.startswith(b"160000 "):
                return True
    return False


def _try_reuse_worktree(root: Path, wt: Path, branch: str, base: str, log) -> bool:
    """Attempt safe in-place reset of an existing train worktree (`owner.startswith(
    'refs/heads/train/')` ONLY — never detached `""` or foreign branches, v2.105 B4).
    Returns True if `wt` is cleanly reset to `branch` at `base`, else False."""
    if not (wt.is_dir() and (wt / ".git").is_file()):
        return False
    owner = _worktree_branch(root, wt)
    if owner is None or not owner.startswith("refs/heads/train/"):
        return False
    if _has_submodules(root, wt, base):
        return False
    _git(wt, "merge", "--abort")
    _halt_if_disk_full(wt, log)
    if _git(wt, "checkout", "--force", "-B", branch, base).returncode != 0:
        _halt_if_disk_full(wt, log)
        return False
    if _git(wt, "clean", "-ffdx").returncode != 0:
        _halt_if_disk_full(wt, log)
        return False
    certificate.clear_run(wt)
    if owner != f"refs/heads/{branch}":
        _git(root, "branch", "-D", owner.removeprefix("refs/heads/"))
    return True


def build_train(root: Path, base: str, aboard: list[str], stamp: str, log, *,
                worktree: Path | None = None,
                shas: dict[str, str] | None = None,
                fresh_tree: bool = False, armed: bool = False) -> tuple[Path, str, list[str], list[str]]:
    """Merge candidates onto a fresh staging branch in its own worktree
    (`worktree`, default the staging worktree `<root>-train`; the preboard
    check builds its probe trees here too — one owner of the merge, #386).
    `shas` names the SHA each candidate boarded with: that is what merges, on
    `base` as the caller pinned it (#391) — a branch that moves after boarding
    changes no run; without one, its name. Names stay the identity (messages,
    issues, the merged list). Returns (worktree, branch, merged,
    dropped_for_conflict).
    Reuses an existing `refs/heads/train/*` worktree in place via `checkout --force -B`
    + `clean -ffdx` unless `fresh_tree=True` or reuse fails (v2.105 P4.3 B4).
    A full disk (v2.98 B1) is checked once the old tree is gone, before `worktree add`
    and the merges, and again where git fails: `DiskFull`, never a conflict or a crash."""
    wt = worktree if worktree is not None else _train_worktree(root)
    branch = f"train/{stamp}"
    if armed:
        # A's unattended departure (R23): an unused path and an unused ref only. Nothing
        # earlier is reused, removed or deleted; Git's own creation refuses a collision.
        if os.path.lexists(wt):
            raise _TrainPathRefusal(2)
        r = _git(root, "worktree", "add", "-q", "-b", branch, str(wt), base)
        if r.returncode != 0:
            raise _TrainPathRefusal(2)
    elif not _own_train_path(root, wt):
        _foreign_train_path(wt)
        raise _TrainPathRefusal(2)
    reused = armed or ((not fresh_tree) and _try_reuse_worktree(root, wt, branch, base, log))
    if not reused:
        if not _clear_worktree(root, wt):
            raise _TrainPathRefusal(2)
        _git(root, "branch", "-D", branch)
        _halt_if_disk_full(wt, log)
        r = _git(root, "worktree", "add", "-q", "-b", branch, str(wt), base)
        if r.returncode != 0:
            _halt_if_disk_full(wt, log)
            raise SystemExit(f"train: git worktree add -q -b {branch} {wt} {base} failed:\n{r.stderr.strip()}")
    merged: list[str] = []
    dropped: list[str] = []
    for b in aboard:
        issues: set[int] = set()
        archived: list[str] = []
        tip = (shas or {}).get(b) or b
        r = _git(wt, "merge", "--no-ff", "--no-commit", tip)
        if r.returncode == 0 and _git(wt, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode != 0:
            merged.append(b)  # already contained (a stacked passenger merged before it)
            log(f"merged {b} — already contained")
            continue
        if r.returncode == 0:
            # read before settling: settling moves plans the deviations live in
            found = _deviations(wt, base, b, tip=tip)
            if found is None:
                # an unread hold would close an issue the plan keeps open
                _git(wt, "merge", "--abort")
                dropped.append(b)
                log(f"{b} dropped (git could not read its plans' DoD deviations)")
                continue
            deviations, held = found
            archived, issues = _settle_plans(wt, base, b, log, tip=tip)
            kept = issues & held
            issues -= held
            message = f"train: merge {b}"
            if deviations:
                message += "\n\n" + "\n".join(deviations)
            refs = [f"Closes #{n}" for n in sorted(issues)] + [f"Refs #{n}" for n in sorted(kept)]
            if refs:
                message += "\n\n" + "\n".join(refs)
            for n in sorted(kept):
                log(f"{b}: issue #{n} stays open — a DoD-deviation leaves an AC open or the work continuing")
            # --no-verify: the old auto-commit of `git merge` ran no pre-commit
            # hook; a broken hook install must not empty the train (refutation)
            r = _git(wt, "commit", "-q", "--no-verify", "-m", message)
        if r.returncode == 0:
            merged.append(b)
            log(f"merged {b}" + (f" — archived {', '.join(archived)}" if archived else "")
                + (f" — closes {', '.join(f'#{n}' for n in sorted(issues))}" if issues else ""))
        else:
            _git(wt, "merge", "--abort")
            _halt_if_disk_full(wt, log)  # ENOSPC in the merge or its commit: no conflict of b's
            dropped.append(b)
            log(f"conflict: {b} dropped ({r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'merge failed'})")
    return wt, branch, merged, dropped


_local_issues = _review.local_issue_numbers  # one owner (#204)


STAYS_ACTIVE = re.compile(_review._LEAD + r"plan-stays-active[*_]*\s*:\s*[*_]*\s*\S",
                          re.IGNORECASE | re.MULTILINE)
_OPEN_TASK = _review.OPEN_TASK  # the one open-task grammar


def _completed_plan_tier(plain: str) -> int | None:
    if STAYS_ACTIVE.search(plain) or _OPEN_TASK.search(plain):
        return None
    return _review.plan_tier(plain)


def _own_plans(root: Path, base: str, branch: str, read, *, specs: bool = False, tip: str | None = None,
               placed: dict[int, str] | None = None, strict: bool = False) -> list[tuple[str, str]] | None:
    """The plans under PLANS — with `specs`, also the Spec Kit plans
    (`specs/<slug>/plan.md`, #218) — that are `branch`'s own, as (path, unfenced text):
    added by the branch (git's rename detection: a plan the branch only
    renamed or moved is not new), or already on the base with one of the
    branch's issues among its issues — another work's plan the branch
    touched, renamed or archived is never its own (a refutation closed issues
    through a slug in a branch name). Boarding and the merge's settling ask
    this one rule (#199: an active plan's ids counted only once archived, and
    a `work=<slug>` pass did not board). `read(rel)` gives the text, None when
    there is none; None when git cannot list the plans. `tip` is the content to
    read (the SHA the branch boarded with, #391), `branch` the identity — its
    issues decide what is its own; without `tip`, the branch's name. `placed`: as
    `_branch_issues`."""
    pathspec = (PLANS, _review.SPECS_DIR) if specs else (PLANS,)
    own = _review.own_plans(root, base, tip or branch, _branch_issues(root, branch, placed), read, pathspec,
                            lambda rel: rel.endswith(".md") and (rel.startswith(PLANS + "/")
                                                                 or _review.record_kind(rel) == "spec-plan"),
                            strict=strict)
    return None if own is None else [(rel, plain) for rel, plain, _added in own]


# Mandatory rule 7: a DoD deviation belongs in the merge-commit body. The train
# writes that body, so it carries the branch's own deviation lines
# (`definition-of-ready-and-done.md`, Bindingness, owns the grammar).
DOD_DEVIATION = re.compile(_review._LEAD + r"DoD-deviation[*_]*\s*:(.*)$", re.IGNORECASE | re.MULTILINE)
# `open AC-3 [of #N]` or `continues [#N]` right after the marker: the issue stays open
# a closing keyword in a copied line would let GitHub close what `Refs` keeps open
_CLOSING = re.compile(r"\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(\s*:?\s+)([\w.-]+/[\w.-]+)?#(\d+)",
                      re.IGNORECASE)
_HOLDS = re.compile(r"\s*[*_]*\s*(?:open\s+AC-[\w.]+(?:\s*,\s*AC-[\w.]+)*(?:\s+of)?|continues)"
                    r"(?P<refs>(?:[\s,]*#\d+)*)(?![\w-])", re.IGNORECASE)


def _deviations(root: Path, base: str, branch: str, *, tip: str | None = None,
                placed: dict[int, str] | None = None, pinned_read=None) -> tuple[list[str], set[int]] | None:
    """The `DoD-deviation:` lines of `branch`'s own plans and spec plans
    (`check_review.own_plans`, the one rule), each stripped but otherwise
    verbatim, in order and without repeats — and the issues they keep open:
    a line that names an open AC (`open AC-3`) or continuing work
    (`continues`) holds the issues it names after that (`of #N`, `#N`), else
    its plan's own issues. A fenced example is no declaration. A closing
    keyword before an issue (`fixes #12`) is copied as `fixes issue 12`, so
    GitHub closes nothing the train did not close. None when git cannot
    list the plans. Content at `tip` (the boarded SHA, #391), identity by
    `branch`; without `tip`, the branch's name. `placed`: as `_branch_issues`."""
    tip = tip or branch

    def read(rel: str) -> str | None:
        shown = _git(root, "show", f"{tip}:{rel}")
        return shown.stdout if shown.returncode == 0 else None

    own = _review.own_plans(root, base, tip, _branch_issues(root, branch, placed), pinned_read or read,
                            (PLANS, _review.SPECS_DIR),
                            lambda rel: _review.record_kind(rel) in ("plan", "plan-archive", "spec-plan"),
                            strict=pinned_read is not None)
    if own is None:
        return None
    lines: list[str] = []
    held: set[int] = set()
    for _rel, plain, _added in own:
        for m in DOD_DEVIATION.finditer(plain):
            line = _CLOSING.sub(r"\1\2\3issue \4", m.group(0).strip())
            if line not in lines:
                lines.append(line)
            hold = _HOLDS.match(m.group(1))
            if hold:
                named = {int(n) for n in re.findall(r"#(\d+)", hold.group("refs"))}
                held |= named or _local_issues(plain)
    return lines, held


def _settle_plans(wt: Path, base: str, branch: str, log, *,
                  tip: str | None = None) -> tuple[list[str], set[int]]:
    """What merging `branch` finishes: its own active plans that are done —
    a declared tier, no open task, a clearing review (or none required) —
    move to the archive in the merge itself, and the issues of its own
    finished plans are closed by the merge message (`Closes #N` — the forge
    closes them when the merge lands on the default branch).

    Downstream, a plan left active after its train merge kept claiming its
    files, and merged issues stayed open, because a train merge carries no
    closing keyword. A plan that must outlive the merge (work in several
    merges) says `plan-stays-active: <why>`: it stays, its issue stays open.

    Own means: added by the branch (git's rename detection: a plan the branch
    only renamed or moved is not new), or already on the base with the
    branch's issue number among its issues — another work's plan the branch
    touched, renamed or archived is never the branch's to finish (a
    refutation closed issues through a slug in a branch name). `tip` is the
    merged SHA (#391): which plans changed is read there, whose they are by
    `branch`. The own-family rule is read at `base`, never at the train's HEAD:
    a wagon that lifts it lifts it for no later wagon."""
    records = _review.record_texts(wt, ("journal",)) or []
    passes = _review.review_passes(wt, (text for _rel, text in records), tip or branch)
    listed = _paths(wt, "ls-files", "-z", "--", PLANS)
    stems = [Path(n).stem for n in listed or () if n.endswith(".md")]
    dedated: dict[str, int] = {}
    for stem in stems:
        key = _review.DATE_PREFIX.sub("", stem)
        dedated[key] = dedated.get(key, 0) + 1

    def read(rel: str) -> str | None:
        f = wt / rel
        return f.read_text(encoding="utf-8", errors="replace") if f.is_file() else None

    archived: list[str] = []
    issues: set[int] = set()
    for rel, plain in _own_plans(wt, base, branch, read, tip=tip) or []:
        stem = Path(rel).stem
        # without the listing no de-dated slug is known to be unique
        unique = listed is not None and dedated.get(_review.DATE_PREFIX.sub("", stem), 0) <= 1
        ids = _review._plan_work_ids(stem, plain, include_dedated=unique)
        tier = _completed_plan_tier(plain)
        if tier is None:
            continue  # no tier (the gate's finding) or tasks still open: not finished
        if _review.record_kind(rel) == "plan":
            if not (tier < 2 or _review.review_waived(plain)
                    or _review._cleared(_review.clearing_passes(wt, passes, tier, base), ids, tier)):
                continue  # not cleared: it stays active, and its issue open
            dest = f"{ARCHIVE}/{Path(rel).name}"
            if (wt / dest).exists():
                log(f"{rel}: not archived — {dest} exists already")
                continue
            (wt / ARCHIVE).mkdir(parents=True, exist_ok=True)
            if _git(wt, "mv", rel, dest).returncode != 0:
                log(f"{rel}: not archived — git mv failed")
                continue
            archived.append(dest)
        issues |= _local_issues(plain)
    return archived, issues


def _changed_by_run(wt: Path) -> bool:
    """Did a run leave anything git would see — a modified file or a new one
    not ignored? Unreadable counts as changed."""
    r = _git(wt, "status", "--porcelain")
    return r.returncode != 0 or bool(r.stdout.strip())


PHASES = ("plan", "preboard", "preflight", "gates", "suite", "retry", "bisect", "push", "deploy",
          "abort_wait", "load_wait")
PHASES_FILE = "phases.jsonl"
LAST_HOLD_FILE = "last-hold.txt"  # the last run that did not depart: when, why, who stayed behind


class EnvironmentRed(Exception):
    """`--preflight` failed: the host cannot run the suite — nobody aboard is to blame."""


class SuiteAborted(EnvironmentRed):
    """A suite run aborted, its repeat too, and the base could not tell load from a
    hang (it aborted as well, is the one that aborted, or has no suite): nobody is
    blamed, nothing merges (`red_path` "suite-aborted")."""


class LoadRed(EnvironmentRed):
    """A red run under host load stayed red-under-load after its quiet repeat, or the
    host stayed loaded past the train's load budget (v2.119 T, #501): nobody is blamed,
    nothing merges, the candidates ride the next train (`red_path` "load-stop")."""


class BaseRed(Exception):
    """A run aborted twice and the fresh base ran red: main is red — `_red_base`, not
    an environment stop."""


class LaneHeld(EnvironmentRed):
    """The lane `full` stayed held past the train's wait: nothing ran, nobody is blamed,
    nothing merges (`red_path` "lane-held"; "lane-busy" is a kind of abort-marker line)."""


class DiskFull(EnvironmentRed):
    """A disk the train writes to is under the floor (less than PROCESS_DISK_FLOOR_GB free)
    before a build, a judge or a suite run (v2.98 B1, #446): no passenger of this run filled
    it — nobody is blamed, nothing merges (`red_path` "disk-full"). The message is the line
    `disk-full <path> <use>% <free> GiB free`; `hint` names what lies on that disk and what
    to clear there."""

    def __init__(self, line: str, hint: str = "") -> None:
        super().__init__(line)
        self.hint = hint


TRAIN_LANE = "full"
# the train's own wait for `full`: at most this, never the lane's `wait` (3600 s by
# default) — a train that cannot start says so and departs later (v2.97 B7, r3 n8)
TRAIN_LANE_WAIT_S = 60.0


def _restore_env(name: str, value: str | None) -> None:
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


def _hold_full(root: Path, stamp: str, log) -> contextlib.ExitStack:
    """The train's hold of `full` (v2.97 B7), taken once after the preboard and let go
    before the push (`.close()`): no other holder comes and goes between two suite runs,
    the abort rule (v2.95) never sees the train's own lane, and the push's pre-push hook,
    which takes `full` itself, does not wait for the train. The rule of `test_select.run`:
    held where the template's lane script is the project's — a project that kept its own
    `scripts/lane.py` holds its lanes in its commands; a configuration without `full`
    has nothing to hold. Every child inherits the hold (`PROCESS_LANE_HELD`, so `lane.py run
    --lane full` in the suite passes through) and this lane directory (`PROCESS_LANE_DIR`,
    so a passenger that moves `lane_dir` meets the same lock). Raises LaneHeld past
    `TRAIN_LANE_WAIT_S` (or the lane's shorter wait)."""
    import lane as _lane  # noqa: PLC0415
    import testing_config  # noqa: PLC0415

    held = contextlib.ExitStack()
    if testing_config.lane_script(root) != root / "scripts/process/lane.py":
        return held
    try:
        settings = _lane.config(root)
    except testing_config.ConfigError as exc:  # main() refused it already; a caller from outside
        log(f"lane {TRAIN_LANE} not held — {exc}")
        return held
    if TRAIN_LANE not in settings["lanes"]:
        return held
    wait = min(TRAIN_LANE_WAIT_S, settings["lanes"][TRAIN_LANE]["wait"])
    try:
        held.enter_context(_lane.hold(TRAIN_LANE, wait=wait, label=f"train {stamp}", settings=settings))
    except _lane.LaneBusy as busy:
        log(f"lane {busy} — the train waited {wait:g} s; nothing ran")
        raise LaneHeld(f"the lane {busy} — waited {wait:g} s") from None
    # absolute: a child in the staging worktree must name the same directory (`_abort_lines`)
    where = str(Path(settings["dir"]).expanduser().resolve())
    held.callback(_restore_env, _lane.DIR_ENV, os.environ.get(_lane.DIR_ENV))
    os.environ[_lane.DIR_ENV] = where
    log(f"lane {TRAIN_LANE} held by this train ({where}) until before the push")
    return held


def stage_markers(wt: Path) -> dict[str, tuple[int, int, int] | None] | None:
    """The `<stage>.time` markers the merge suite left in the merge-suite folder of
    `wt`, for each stage its `stages` file names, in that order: `(start, end, exit)`,
    or None for a missing or unreadable marker. None when the `stages` file or the
    git dir cannot be read. The one marker reader: the stage times, the retry's
    certificate and the red stages of the measure all ask here."""
    gitdir = _out(wt, "rev-parse", "--absolute-git-dir")
    names = certificate.run_stages(wt)
    if not gitdir or names is None:
        return None
    folder = Path(gitdir) / "merge-suite"
    markers: dict[str, tuple[int, int, int] | None] = {}
    for name in names:
        try:
            # one format with `certificate.stage_markers` (m2): seconds may carry a fraction
            a, b, c = (folder / f"{name}.time").read_text(encoding="utf-8").split()[:3]
            t0, t1, verdict = int(float(a)), int(float(b)), int(c)
        except (OSError, ValueError):
            markers[name] = None
            continue
        markers[name] = (t0, t1, verdict)
    return markers


def _collect_stage_times(wt: Path, stages: dict[str, dict], seen: set[tuple[str, int, int]],
                         log) -> None:
    """Folds the `<stage>.time` markers the merge suite left in the merge-suite
    folder of `wt` into `stages` (`docs/process/testing.md`, "Stages"). A stage without a readable marker is
    `skipped`, and a skip never overwrites what an earlier run of that stage said.
    `seen` keeps a run that is collected twice (suite, then retry) from counting twice;
    the state is the one of the last run, the seconds add up over all of them."""
    markers = stage_markers(wt)
    if markers is None:
        return
    for name, marker in markers.items():
        try:
            if marker is None:
                raise ValueError("no readable marker")
            t0, t1, verdict = marker
            if t1 < t0:
                raise ValueError("ends before it starts")
            start = _dt.datetime.fromtimestamp(t0).isoformat(timespec="seconds")
            end = _dt.datetime.fromtimestamp(t1).isoformat(timespec="seconds")
        except (OSError, ValueError, OverflowError):  # a bad marker costs a KPI, never the train
            if name not in stages:
                stages[name] = {"seconds": 0, "runs": 0, "state": "skipped", "start": None, "end": None}
                log(f"stage {name}: skipped")
            continue
        if (name, t0, t1) in seen:
            continue
        seen.add((name, t0, t1))
        entry = stages.setdefault(name, {"seconds": 0, "runs": 0})
        state = "green" if verdict == 0 else "red"
        entry.update(seconds=entry["seconds"] + t1 - t0, runs=entry["runs"] + 1, state=state,
                     start=start, end=end)
        if state == "green":
            entry.pop("environment", None)  # a load-red stage that ran green later (v2.119 T)
        log(f"stage {name}: {state} {t1 - t0} s ({start} → {end})")


def _every_stage_green(wt: Path) -> bool:
    """Does every stage the run's `stages` file names carry a green `<stage>.time`
    marker in `wt`'s merge-suite folder? No stage list (a suite without stages) is no:
    then nothing tells which part a retry covered."""
    markers = stage_markers(wt)
    if not markers:
        return False
    return all(marker is not None and marker[2] == 0 for marker in markers.values())


# The red tests of a suite-red run, read only from pytest's own `lastfailed` files
# (`red_ids` in testing.local.json, v2.88 #378): what a later partial re-run would pick,
# measured first. A measuring error costs a field, never the train.
RED_IDS_MAX = 200
RED_IDS_BYTES = flakes.REPORT_BYTES
IMPLICIT_STAGE = "suite"  # a suite without stages is one stage


# the id readers and the retry rule have one owner (#490): `flakes.py`
_Unread = flakes.Unread
_lastfailed_ids = flakes.lastfailed_ids


def _tree_blobs(wt: Path, ref: str) -> dict[str, str] | None:
    """{path: blob sha} of the tree at `ref` — one `git ls-tree -r` per tree; None when
    git cannot read it."""
    raw = _git_bytes(wt, "ls-tree", "-r", "-z", ref)
    if raw is None:
        return None
    blobs: dict[str, str] = {}
    for entry in raw.split(b"\0"):
        meta, sep, name = entry.partition(b"\t")
        parts = meta.split()
        if sep and len(parts) == 3 and parts[1] == b"blob":
            blobs[name.decode("utf-8", "surrogateescape")] = parts[2].decode("ascii")
    return blobs


def _defines(text: str, name: str) -> bool:
    return re.search(rf"^[ \t]*(?:async[ \t]+)?def[ \t]+{re.escape(name)}[ \t]*\(", text, re.MULTILINE) is not None


def _on_base(node_id: str, rootdir: str, board: dict[str, str], base: dict[str, str], wt: Path,
             blobs: dict[str, str | None]) -> bool | str:
    """Was the red test `node_id` on the base already? True, False or "unknown". A
    parameter case `[...]` goes first, then the id splits at its first `::`: the file is
    `rootdir/<part before>`, the function the last part. False only for a file the base
    lacks or a `def` the board tree adds; True only for an unchanged file that defines the
    function itself; anything else is unknown — a later partial run picks functions, never
    single parameter cases."""
    if node_id.endswith("]") and "[" in node_id:
        node_id = node_id[:node_id.index("[")]
    part, sep, rest = node_id.partition("::")
    name = rest.rsplit("::", 1)[-1]
    if not sep or not part or not name:
        return "unknown"
    rel = posixpath.normpath(posixpath.join(rootdir, part))
    if rel.startswith(("/", "../")) or rel in ("..", "."):
        return "unknown"
    if rel not in board:
        return "unknown"
    if rel not in base:
        return False

    def text(sha: str) -> str | None:
        if sha not in blobs:
            raw = _git_bytes(wt, "cat-file", "blob", sha)
            blobs[sha] = None if raw is None else raw.decode("utf-8", "replace")
        return blobs[sha]
    if board[rel] == base[rel]:
        # an unchanged file holds the test only where it defines it: an inherited mixin
        # method or a star import may be new elsewhere (refute v2.88) — then unknown
        same = text(board[rel])
        return True if same is not None and _defines(same, name) else "unknown"
    new, old = text(board[rel]), text(base[rel])
    if new is None or old is None:
        return "unknown"
    return False if _defines(new, name) and not _defines(old, name) else "unknown"


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
# a removed test definition in a candidate's diff: a rename or a move (refute r3-1)
_REMOVED_TEST = re.compile(r"^-[ \t]*(?:async[ \t]+)?def[ \t]+test\w*[ \t]*\(", re.MULTILINE)


def _resolve_id(wt: Path, rootkey, node_id: str) -> tuple[str, str] | None:
    """#378 rule 1: `(path in the tree, function name)` of a red id, the path from its
    pytest session's rootdir (the sidecar's `key[0]`): an absolute path, or a remote lane's
    tagged `["clone", "", rel]`. None — unknown — for a class or parameter id, a name that
    is no identifier, a path that leaves the tree, or a file the combined tree lacks or that
    does not define the name there."""
    part, sep, name = node_id.partition("::")
    if not sep or not part or "::" in name or not _IDENT.match(name):
        return None
    if isinstance(rootkey, list):
        if len(rootkey) != 3 or rootkey[:2] != ["clone", ""] or not isinstance(rootkey[2], str):
            return None
        rootdir = rootkey[2]
    elif isinstance(rootkey, str) and os.path.isabs(rootkey):
        rootdir = os.path.relpath(os.path.realpath(rootkey), os.path.realpath(wt)).replace(os.sep, "/")
    else:
        return None
    rel = posixpath.normpath(posixpath.join(rootdir, part))
    if rel.startswith(("/", "../")) or rel in ("..", "."):
        return None
    raw = _git_bytes(wt, "cat-file", "blob", f"HEAD:{rel}")
    if raw is None or not _defines(raw.decode("utf-8", "replace"), name):
        return None
    return rel, name


def _resolve_red_ids(wt: Path, plan, ids: list[str]):
    """Each red id in order: `(id, sessions, hit)` — in how many pytest sessions of the heal
    plan `plan` it is, and `_resolve_id`'s answer at `wt`'s HEAD with that session's rootdir.
    An id in more than one session is not resolved (`hit` None): which one failed again is
    unknown (Neon cr1-7). Lazy: a caller that stops at the first bad id resolves no more."""
    for tid in ids:
        sessions = [i for i, k in enumerate(plan.keep) if k and tid in k]
        if len(sessions) > 1:
            yield tid, len(sessions), None
            continue
        n = sessions[0] if sessions else None
        key = (plan.first[n].get("key") or [None]) if n is not None else [None]
        yield tid, len(sessions), _resolve_id(wt, key[0] if key else None, tid)


def _red_files(wt: Path, plan, ids: list[str]) -> set[str] | None:
    """#535 T2: the files of the red tests at `wt`'s HEAD — None (unknown) unless every id
    is in exactly one pytest session and resolves there."""
    files: set[str] = set()
    for _tid, sessions, hit in _resolve_red_ids(wt, plan, ids):
        if sessions != 1 or hit is None:
            return None
        files.add(hit[0])
    return files or None


_FULL_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _commit_sha(root: Path, ref: str) -> str | None:
    """`ref` as a full commit SHA, or None."""
    r = _git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
    sha = r.stdout.strip() if r.returncode == 0 else ""
    return sha if _FULL_SHA.fullmatch(sha) else None


def _reaches(root: Path, base: str, tip: str, red_files, cfg) -> bool | None:
    """#535 T2: does the passenger at `tip` reach a red test? Its own diff — from its one
    fork off the train's `base` to `tip` — through the train's guarded selection
    (`test_select._select_core`, as the armed selection asks it). False only when every red
    file has exactly one owning stack whose selection is a list, no listed target of any
    stack holds a red file, and no pin of a stack that runs full names one. None —
    unknown — for no red files, no `train_select`, refs that are no commits, a criss-cross
    or missing fork, a selection that is off or full, and any error: the caller then
    blames as today."""
    if not red_files or not cfg or "train_select" not in cfg:
        return None
    try:
        import test_select  # noqa: PLC0415
        import testing_config  # noqa: PLC0415
        base_sha, tip_sha = _commit_sha(root, base), _commit_sha(root, tip)
        if base_sha is None or tip_sha is None:
            return None
        r = _git(root, "merge-base", "--all", base_sha, tip_sha)
        forks = r.stdout.split() if r.returncode == 0 else []
        if len(forks) != 1 or not _FULL_SHA.fullmatch(forks[0]):
            return None
        selected, _why, _ = test_select._select_core(
            root, tip_sha, forks[0], cfg, testing_config.train_select_settings(cfg),
            say=lambda _m: None, config_tree=tip_sha, armed=True)
        if selected is None:
            return None
        stacks = cfg["stacks"]
        red = sorted(red_files)
        owners = test_select._train_owner_map(stacks, set(red))
        for path in red:
            names = owners.get(path) or []
            if len(names) != 1 or not isinstance(selected.get(names[0]), list):
                return None
        listed = [t for value in selected.values() if isinstance(value, list) for t in value]
        pinned = [t for s in stacks if selected.get(s["name"]) == "full"
                  for targets in (s.get("pins") or {}).values() for t in targets]
        if any(test_select._dir_contains(t, path) for t in (*listed, *pinned) for path in red):
            return True
        return False
    except Exception:  # noqa: BLE001 — an unknown reach blames as today
        return None


UNATTRIBUTED_ROWS_MAX = 8 << 20


def _unattributed_before(root: Path, tip: str) -> str | None:
    """#535 T3, the cap: why the passenger at `tip` cannot leave unattributed — an earlier
    train left this tip unattributed already, or the train rows cannot be trusted (a
    symlink, no regular file, over UNATTRIBUTED_ROWS_MAX bytes, unreadable, no UTF-8, a
    row that is no object, a malformed `unattributed`). None: it may (no rows yet, the
    first train, included)."""
    try:
        path = _train_dir(root) / PHASES_FILE
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"the train rows cannot be opened ({exc.strerror or exc})"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return "the train rows are no regular file"
        if st.st_size > UNATTRIBUTED_ROWS_MAX:
            return f"the train rows are over {UNATTRIBUTED_ROWS_MAX >> 20} MiB"
        with os.fdopen(fd, "rb", closefd=False) as fh:
            raw = fh.read(UNATTRIBUTED_ROWS_MAX + 1)
    except OSError as exc:
        return f"the train rows cannot be read ({exc.strerror or exc})"
    finally:
        os.close(fd)
    if len(raw) > UNATTRIBUTED_ROWS_MAX:
        return f"the train rows are over {UNATTRIBUTED_ROWS_MAX >> 20} MiB"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "the train rows are no UTF-8"
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            return f"train row {n} is no JSON (truncated or corrupt)"
        if not isinstance(row, dict):
            return f"train row {n} is no object"
        if "unattributed" not in row:
            continue
        left = row["unattributed"]
        if not isinstance(left, list) or not all(isinstance(e, dict) and isinstance(e.get("sha"), str)
                                                 for e in left):
            return f"train row {n} has a malformed `unattributed`"
        if any(e["sha"] == tip for e in left):
            stamp = row.get("stamp") if isinstance(row.get("stamp"), str) else f"row {n}"
            return f"the train of {_clean_output(stamp)[:40]} left this tip unattributed already"
    return None


def _attribute_new(root: Path, base: str, wt: Path, aboard: list[str], shas: dict[str, str],
                   plan, ids: list[str]) -> tuple[str | None, str]:
    """#378 rule 1 (v2.120): the passenger that adds every red test, or None and why not.
    A red id is new when its function is defined nowhere on the base (`git grep` exit 1;
    any other exit is unknown), and exactly one candidate's tip defines it in the id's
    file. Off for stacked candidates (and when git cannot tell), and for a candidate whose
    diff removes a test definition (a rename reads as new, refute r3-1). A red main cannot
    be red on a test main does not have: no probe, no base check."""
    if not ids:
        return None, "no red ids"
    where: list[tuple[str, str]] = []
    for tid, sessions, hit in _resolve_red_ids(wt, plan, ids):
        if sessions > 1:
            # two sessions share the relative id: which one failed again is unknown (Neon cr1-7)
            return None, f"{tid}: in {sessions} pytest sessions"
        if hit is None:
            return None, f"{tid}: file or function unknown"
        where.append(hit)
    for name in sorted({n for _p, n in where}):
        r = _git(root, "grep", "-q", "-E", f"def[[:space:]]+{name}[[:space:]]*\\(", base, "--")
        if r.returncode == 0:
            return None, f"{name} is defined on the base"
        if r.returncode != 1:
            return None, f"git grep for {name} failed ({r.returncode})"
    tips = {b: shas.get(b, b) for b in aboard}
    owner: str | None = None
    for path, name in where:
        have = []
        for b, tip in tips.items():
            raw = _git_bytes(root, "cat-file", "blob", f"{tip}:{path}")
            if raw is not None and _defines(raw.decode("utf-8", "replace"), name):
                have.append(b)
        if len(have) != 1 or (owner is not None and have[0] != owner):
            return None, f"{path}::{name} is defined by {len(have)} candidate(s) or by another than the rest"
        owner = have[0]
    for a in tips:
        for b in tips:
            if a == b:
                continue
            rc = _git(root, "merge-base", "--is-ancestor", tips[a], tips[b]).returncode
            if rc == 0:
                return None, f"{b} contains {a} (stacked)"
            if rc != 1:
                return None, f"git cannot tell whether {b} contains {a} ({rc})"
    # patch text a regex reads: no user color, external diff or textconv (Neon cr2-1)
    diff = _git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--text", "--no-renames", "-U0",
                f"{base}...{tips[owner]}", "--")
    if diff.returncode != 0:
        return None, f"the diff of {owner} cannot be read"
    if _REMOVED_TEST.search(diff.stdout):
        return None, f"{owner} removes or renames a test"
    return owner, ", ".join(f"{p}::{n}" for p, n in where)


def red_tests(wt: Path, base: str, entries: list[dict], cache: dict) -> dict:
    """The red tests of the suite-red run just finished in `wt`: its red stages (from the
    markers; without a `stages` file the stage `suite`), and per `red_ids` entry the ids
    of its `lastfailed` file, each with `on_base` against `base` — or a `reason`. The
    board tree is `wt`'s HEAD. `cache` keeps the base's blobs across rounds. Never raises."""
    try:
        markers = stage_markers(wt)
        names = list(markers) if markers else [IMPLICIT_STAGE]
        red = [n for n, m in (markers or {}).items() if m is not None and m[2] != 0]
        if not markers or not red:
            red = [IMPLICIT_STAGE]  # red, but no marker says where: the whole suite
        board = base_blobs = None
        sources: list[dict] = []
        for e in entries:
            if e.get("stack") is not None:
                continue  # a stack step's source (#490): no stage of the merge suite
            stage = e.get("stage") or IMPLICIT_STAGE
            src: dict = {"lastfailed": e.get("lastfailed"), "rootdir": e.get("rootdir") or ".", "stage": stage}
            sources.append(src)
            if not e.get("lastfailed"):
                src["reason"] = "no lastfailed"  # a JUnit-only entry heals; it is not measured here
                continue
            if stage not in names:
                src["reason"] = "unknown stage"
                continue
            if stage not in red:
                src["reason"] = "stage not red"
                continue
            try:
                ids = _lastfailed_ids(wt / e["lastfailed"])
                if len(ids) > RED_IDS_MAX:
                    src.update(reason="too_many", n=len(ids))
                    continue
                if board is None:
                    board = _tree_blobs(wt, "HEAD")
                    if "base" not in cache:
                        cache["base"] = _tree_blobs(wt, base)
                    base_blobs = cache["base"]
                if board is None or base_blobs is None:
                    src["reason"] = "trees unreadable"
                    continue
                blobs = cache.setdefault("blobs", {})
                src["ids"] = {i: _on_base(i, src["rootdir"], board, base_blobs, wt, blobs) for i in ids}
            except _Unread as exc:
                src["reason"] = str(exc)
            except Exception as exc:  # noqa: BLE001 — a measuring error costs a field, never the train
                src["reason"] = f"unreadable: {type(exc).__name__}"
        return {"stages": red, "sources": sources}
    except Exception as exc:  # noqa: BLE001 — a measuring error costs a field, never the train
        return {"reason": f"unreadable: {type(exc).__name__}"}


def _rounded_rounds(rounds: list[dict]) -> list[dict]:
    """The measure's rounds for the phases row, the seconds to a tenth."""
    out = []
    for r in rounds:
        runs = {kind: {"n": v["n"], "build_gates_s": round(v["build_gates_s"], 1),
                       "suite_s": round(v["suite_s"], 1), "lanes": dict(v.get("lanes", {}))}
                for kind, v in r.get("runs", {}).items()}
        out.append({**r, "runs": runs})
    return out


def _end_round(measure: dict | None, red_path: str) -> None:
    """How the last round's red path ended — set where the run ends it."""
    rounds = (measure or {}).get("rounds")
    if rounds:
        rounds[-1]["red_path"] = red_path


def _record_phases(root: Path, stamp: str, phases: dict[str, float], result: str, aboard: list[str],
                   log, outcome: dict | None = None, stages: dict | None = None,
                   measure: dict | None = None) -> None:
    """One log line and one JSON line per run: where the train's time went.
    `result`: green, red, environment (a red preflight, a suite run that aborted
    with nobody to blame, or the lane `full` held by another run — the last round's
    `red_path` tells them apart; no red
    train) or preboard (the preboard check dropped every candidate — nothing was built).
    `branches` are the ones that landed, `deployed` whether the deploy ran
    green (null: no deploy ran), `ended` when the run finished (UTC) — what
    ties a deploy to an issue for `process_kpis.py flow`. `stages`: the merge-suite
    stage times (`_collect_stage_times`), `{}` when none were collected. `rounds`: the
    red path's runs per kind and round (`docs/process/train.md`), `[]` when none ran.
    `preboard_checks`: what the preboard check decided (`pre_board`) — only when it was
    configured, so a row without it reads as before. `held`: who left before the push
    on a hold set during the run (#335), `[]` when nobody did. `unattributed`: who left a
    round unblamed (#535: `{branch, sha}`) — only when somebody did."""
    spent = {k: round(phases.get(k, 0.0), 1) for k in PHASES}
    with contextlib.suppress(OSError):  # the log line is best effort: the row below matters more
        log(f"phases ({result}): " + ", ".join(f"{k} {v:.0f} s" for k, v in spent.items() if v))
    outcome = outcome or {}
    row = {"stamp": stamp, "result": result, "aboard": len(aboard), **spent,
           "stages": stages or {},
           "branches": list(outcome.get("branches") or []), "held": list(outcome.get("held") or []),
           "deployed": outcome.get("deployed"),
           "started": outcome.get("started"), "landed_head": outcome.get("landed_head"),
           "ended": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
           "rounds": _rounded_rounds((measure or {}).get("rounds") or [])}
    if departure_id := ((measure or {}).get("shadow") or {}).get("departure_id"):
        row.update(shadow=True, departure_id=departure_id)
    if "preboard_checks" in outcome:
        row["preboard_checks"] = outcome["preboard_checks"]
    if isinstance(outcome.get("adaptive"), dict):  # U7.1: only with `train.adaptive` on
        row["adaptive"] = _adaptive_row(outcome["adaptive"], stamp, outcome.get("first_attempt"), row["rounds"])
    if outcome.get("unattributed"):
        # #535 T3: who left unblamed — the next train's cap reads it (`_unattributed_before`)
        row["unattributed"] = [dict(e) for e in outcome["unattributed"]]
    for flag in ("selected", "quiet"):
        if outcome.get(flag):
            row[flag] = True
    try:
        with (_train_dir(root) / PHASES_FILE).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except OSError as exc:
        # a lost timing line costs a KPI, never the merge — but it is said (v2.98: a full disk)
        print(f"train: the phases row of {stamp} ({result}) is not written — {exc}", file=sys.stderr)


SHADOW_CAPTURE_BUDGET_S = 2.0
SHADOW_MAX_ROUNDS = 3
SHADOW_IDS_MAX = 500
SHADOW_WORKER_CAP_S = 120
SHADOW_KEEP_DAYS = 90
SHADOW_CODE_DAYS = 1
SHADOW_JOBS = "shadow-jobs"
SHADOW_MAX_JOBS = 500
SHADOW_JOB_BYTES = 1 << 20

# Standalone boot code: it remains the launcher's code after a fast-forward.
SHADOW_BOOT = r"""
import contextlib
import fcntl
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

ARCHIVE_BYTES = 64 << 20
RUN = r"[0-9]{8}-[0-9]{4}-[0-9]+-[0-9]+(?:-[a-f0-9]{32})?"
CHILD = None
STARTING = None


def cap_expired(_signum, _frame):
    stop_child()
    os._exit(0)


def stop_child():
    pid = CHILD.pid if CHILD is not None else None
    if pid is None and STARTING is not None:
        with contextlib.suppress(BlockingIOError, ValueError):
            pid = int(os.read(STARTING, 32))
    if pid is not None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)


def spawn(argv, *, pass_fds=(), **kwargs):
    global CHILD, STARTING
    # This boot process has one thread. Publish the session leader's pid before
    # exec so the alarm can reach the group even while Popen is still starting.
    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    STARTING = read_fd
    boot_pid = os.getpid()

    def announce():
        os.close(read_fd)
        if os.getppid() != boot_pid:
            os._exit(0)
        os.write(write_fd, str(os.getpid()).encode("ascii"))
        os.close(write_fd)

    try:
        CHILD = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, preexec_fn=announce,
                                 pass_fds=(*pass_fds, write_fd), **kwargs)
    finally:
        STARTING = None
        os.close(read_fd)
        os.close(write_fd)
    return CHILD


def real_directory(path, *, create=False):
    if create:
        path.mkdir(exist_ok=True)
    return stat.S_ISDIR(path.lstat().st_mode)


def load_per_cpu():
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    return os.getloadavg()[0] / (cpus or 1)


class ArchiveTooLarge(Exception):
    pass


class ArchiveReader:
    def __init__(self, stream):
        self.stream = stream
        self.left = ARCHIVE_BYTES

    def read(self, size):
        data = self.stream.read(min(size, self.left + 1))
        self.left -= len(data)
        if self.left < 0:
            raise ArchiveTooLarge
        return data


def extract(stream, dest):
    reader = ArchiveReader(stream)
    with tarfile.open(fileobj=reader, mode="r|") as archive:
        for member in archive:
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("archive path escapes the code directory")
            target = dest.joinpath(*relative.parts)
            if member.type == tarfile.DIRTYPE:
                target.mkdir(parents=True, exist_ok=True)
            elif member.type in {tarfile.REGTYPE, tarfile.AREGTYPE}:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1 << 16)
            else:
                raise ValueError("non-regular archive member")
        while reader.read(1 << 16):
            pass


def mark_oversized(folder, run):
    state = folder / "shadow-state"
    if not real_directory(state, create=True):
        return
    for job in (folder / "shadow-jobs").glob(run + "-r[1-3].json"):
        path = state / job.stem
        with contextlib.suppress(FileExistsError):
            with path.open("x", encoding="utf-8") as handle:
                handle.write("unfinished: archive too large")


def clean_code(code_root, dest):
    for path in code_root.iterdir():
        if not re.fullmatch(RUN + r"-[a-z0-9_]+", path.name):
            continue
        with contextlib.suppress(OSError):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and (path == dest or info.st_mtime < time.time() - 86400):
                shutil.rmtree(path)


def read_marker(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as marker:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular shadow marker")
        return marker.read(256)


def retry_interrupted_job(folder, active):
    with contextlib.suppress(OSError):
        current = read_marker(active).decode("ascii", errors="replace")
        state_dir = folder / "shadow-state"
        if re.fullmatch(r"[A-Za-z0-9_-]+", current) and real_directory(state_dir):
            state = state_dir / current
            if read_marker(state) == b"started":
                state.unlink()


def boot():
    global CHILD
    root, common, launch, scripts, run, cap_arg, pct, floor = sys.argv[1:]
    cap = min(int(cap_arg), 120)
    if cap <= 0 or not re.fullmatch(RUN, run) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", launch):
        return
    rel = PurePosixPath(scripts)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        return
    with contextlib.suppress(OSError):
        os.nice(19)
    deadline = time.monotonic() + cap
    signal.signal(signal.SIGALRM, cap_expired)
    signal.alarm(cap)
    common = Path(common)
    folder = common / "process-train"
    code_root = folder / "shadow-code"
    if not real_directory(common) or not real_directory(folder, create=True):
        return
    if code_root.is_symlink() or load_per_cpu() >= 0.5:
        return
    fd = os.open(folder / "shadow-worker.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b") as lease:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not real_directory(code_root, create=True):
            return
        _, used, free = shutil.disk_usage(code_root)
        available = used + free
        if (free < float(floor) * (1 << 30) + ARCHIVE_BYTES or available <= 0
                or (used + ARCHIVE_BYTES) * 100 >= float(pct) * available):
            return
        dest = Path(tempfile.mkdtemp(prefix=run + "-", dir=code_root))
        active = dest / ".active"
        env = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}
        try:
            archive = spawn(["git", "-C", root, "archive", "--format=tar", launch, "--", scripts],
                            env=env, stdout=subprocess.PIPE)
            with archive.stdout:
                try:
                    extract(archive.stdout, dest)
                except ArchiveTooLarge:
                    stop_child()
                    mark_oversized(folder, run)
                    return
            if archive.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                return
            CHILD = None
            program = dest / rel / "test_select.py"
            if not program.is_file() or load_per_cpu() >= 0.5:
                return
            env.update(_PROCESS_SHADOW_LEASE_FD=str(lease.fileno()), _PROCESS_SHADOW_DEADLINE=str(deadline),
                       _PROCESS_SHADOW_ACTIVE=str(active))
            worker = spawn([sys.executable, "-I", str(program), "shadow-compute", "--root", root],
                           env=env, pass_fds=(fd,), stdout=subprocess.DEVNULL)
            while True:
                try:
                    worker.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    if load_per_cpu() < 0.8:
                        continue
                    stop_child()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        worker.wait(timeout=min(1, max(0, deadline - time.monotonic())))
                    retry_interrupted_job(folder, active)
                break
        finally:
            if CHILD is not None:
                if CHILD.returncode is None:
                    stop_child()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        CHILD.wait(timeout=max(0, deadline - time.monotonic()))
                CHILD = None
            clean_code(code_root, dest)


try:
    boot()
except Exception:
    pass
"""


def _shadow_capture(root: Path, shadow: dict, *args: str) -> list[str]:
    started = time.monotonic()
    if shadow["left"] <= 0:
        raise TimeoutError("shadow capture budget spent")
    try:
        proc = subprocess.run(["git", "-C", str(root), "rev-parse", *args], capture_output=True,
                              timeout=shadow["left"], env=process_git.git_environment(), check=True)
        return os.fsdecode(proc.stdout).splitlines()
    finally:
        shadow["left"] -= time.monotonic() - started


def _shadow_small_file(path: Path) -> bytes | None:
    """Read stage metadata without following symlinks or blocking on a FIFO."""
    import stat  # noqa: PLC0415

    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular marker")
        raw = os.read(fd, 4097)
        if len(raw) > 4096:
            raise OSError("oversized marker")
        return raw
    finally:
        os.close(fd)


def _shadow_cache_problem(path: Path, started: float) -> str | None:
    import stat  # noqa: PLC0415

    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return "unreadable lastfailed"
        # Coarse filesystem clocks can conservatively mark a fresh cache stale.
        if info.st_mtime < started:
            return "stale lastfailed"
    except OSError:
        return "unreadable lastfailed"
    return None


def _shadow_red_stages(gitdir: Path) -> tuple[list[str], bool]:
    folder = gitdir / "merge-suite"
    names = _shadow_small_file(folder / "stages")
    red = []
    complete = True
    for stage in names.decode().split() if names is not None else ():
        try:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", stage):
                raise ValueError("invalid stage")
            marker = _shadow_small_file(folder / f"{stage}.time")
            began, ended, verdict = (marker or b"").split()[:3]
            if not float(began) <= float(ended):
                raise ValueError("invalid stage interval")
            if int(verdict) != 0:
                red.append(stage)
        except (OSError, ValueError):
            complete = False
    return red or [IMPLICIT_STAGE], complete


def _shadow_red_coverage(wt: Path, gitdir: Path, red: dict, started: float) -> dict:
    """Annotate the train's existing measurement while the attempt still exists."""
    sources = []
    for source in red.get("sources", []):
        src = dict(source)
        if "reason" not in src and src.get("stage") in red.get("stages", []) and src.get("lastfailed"):
            if problem := _shadow_cache_problem(wt / src["lastfailed"], started):
                src["reason"] = problem
        sources.append(src)
    coverage = {**red, "sources": sources}
    try:
        _, complete = _shadow_red_stages(gitdir)
    except (OSError, ValueError):
        complete = False
    if not complete:
        coverage["reason"] = "unreadable stage marker"
    return coverage


def _shadow_retry_red(wt: Path, gitdir: Path, entries: list[dict], started: float) -> dict | None:
    """Read retry IDs without the tree and blob lookups used for attribution."""
    stages, complete = _shadow_red_stages(gitdir)
    sources = []
    for entry in entries:
        stage = entry.get("stage") or IMPLICIT_STAGE
        if entry.get("stack") is not None or stage not in stages:
            continue
        src = {"stage": stage, "rootdir": entry.get("rootdir") or "."}
        sources.append(src)
        filename = entry.get("lastfailed")
        if not filename:
            src["reason"] = "no lastfailed"
            continue
        cache = wt / filename
        if problem := _shadow_cache_problem(cache, started):
            src["reason"] = problem
            continue
        try:
            ids = _lastfailed_ids(cache)
        except _Unread as exc:
            src["reason"] = str(exc)
            continue
        if len(ids) > RED_IDS_MAX:
            src["reason"] = "too_many"
        else:
            src["ids"] = dict.fromkeys(ids)
    if not any(src.get("ids") for src in sources):
        return None
    red = {"stages": stages, "sources": sources}
    if not complete:
        red["reason"] = "unreadable stage marker"
    return red


def _shadow_job_red(red_tests):
    if not isinstance(red_tests, dict):
        return red_tests, False
    left = SHADOW_IDS_MAX
    cut = False
    sources = []
    for source in red_tests.get("sources", []):
        src = dict(source)
        if isinstance(src.get("ids"), dict):
            ids = sorted(src["ids"])
            cut |= len(ids) > left
            src["ids"] = ids[:left]
            left -= len(src["ids"])
        sources.append(src)
    return {**red_tests, "sources": sources}, cut


def _shadow_publish(folder: Path, slots: Path, ident: str, data: str) -> bool:
    """Reserve one slot without waiting, then publish the whole job by rename."""
    for number in range(SHADOW_MAX_JOBS):
        slot = slots / str(number)
        try:
            handle = slot.open("x", encoding="utf-8")
        except FileExistsError:
            continue
        temp = folder / f".{ident}.json.tmp"
        published = False
        try:
            with handle:
                handle.write(data)
            os.link(slot, temp)
            os.replace(temp, folder / f"{ident}.json")
            published = True
            return True
        finally:
            temp.unlink(missing_ok=True)
            if not published:
                slot.unlink(missing_ok=True)
    return False


def _shadow_flush(root: Path, stamp: str, measure: dict, log) -> None:
    try:
        shadow = measure.get("shadow") or {}
        if sys.exc_info()[1] is not None:
            if shadow:
                log(f"shadow: skipped — the train is ending on {sys.exc_info()[0].__name__}")
            return
        if not (notes := shadow.get("notes")):
            return
        common, launch = shadow["common"], shadow["launch"]
        now = time.time()
        folder = common / TRAIN_DIR / SHADOW_JOBS
        if folder.is_symlink() or folder.parent.is_symlink():
            return
        slots = common / TRAIN_DIR / "shadow-state" / "slots"
        if slots.is_symlink() or slots.parent.is_symlink():
            return
        slots.mkdir(parents=True, exist_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
        run = f"{stamp}-{int(now)}-{os.getpid()}-{shadow['departure_id']}"
        written = 0
        for note in notes:
            index = note["round_index"]
            round_info = measure["rounds"][index]
            ident = f"{run}-r{index + 1}"
            red, cut = _shadow_job_red(note.get("red_tests", round_info.get("red_tests", "no red_ids")))
            row = {"v": 1, "kind": "job", "id": ident, "run": run, "departure_id": shadow["departure_id"],
                   "stamp": stamp, "t": _dt.datetime.fromtimestamp(now, _dt.timezone.utc).isoformat(),
                   "round": index + 1, "launch": launch, "commit": note["commit"], "base": shadow["base"],
                   "suite_ran": note["suite_ran"], "red_path": round_info.get("red_path"),
                   "suite_s": round_info.get("runs", {}).get("first", {}).get("suite_s", 0),
                   "red_tests": red, "ids_cut": cut, "cfg": shadow["cfg"], "settings": shadow["settings"]}
            if note.get("selected"):
                row["selected"] = True
            blob = json.dumps(row, default=str)
            if len(blob) > SHADOW_JOB_BYTES:
                log(f"shadow: round {index + 1} unrecorded — the job is too large")
                continue
            if not _shadow_publish(folder, slots, ident, blob):
                log("shadow: unrecorded rounds — the job directory is full")
                break
            written += 1
        if not written and not any(folder.glob("*.json")):
            return
        try:
            scripts = Path(__file__).resolve().parent.relative_to(root.resolve())
        except ValueError:
            log("shadow: worker not started (scripts outside the repo)")
            return
        subprocess.Popen([sys.executable, "-I", "-c", SHADOW_BOOT, str(root), str(common), launch, str(scripts), run,
                          str(SHADOW_WORKER_CAP_S), str(process_git.DISK_LIMIT_PCT), str(process_git.DISK_FLOOR_GB)],
                         cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True,
                         env=process_git.git_environment(flakes.clean_env(dict(os.environ))))
        log(f"shadow: {written} job(s) recorded, worker started")
    except Exception as exc:
        with contextlib.suppress(Exception):
            log(f"shadow: {type(exc).__name__}: {exc}")


def _load_train_config(root: Path) -> tuple[dict | None, dict | None]:
    """Decode the launch file once and keep the raw block outside the gate projection."""
    import testing_config  # noqa: PLC0415

    path = root / testing_config.CONFIG
    if not path.exists():
        return None, None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw, testing_config.parse(raw)
    except (OSError, ValueError, testing_config.ConfigError) as exc:
        raise testing_config.ConfigError(f"{testing_config.CONFIG}: {exc}") from exc


def _preflight_command(cfg: dict | None, override: str | None) -> str | None:
    first = override if override is not None else (
        shlex.join(cfg["preflight"]) if cfg and cfg["preflight"] else "")
    checks = [first] if first.strip() else []
    checks += [shlex.join(s["preflight"]) for s in (cfg["stacks"] if cfg else []) if s.get("preflight")]
    return " && ".join(checks) if checks else None


def _certify_merge(wt: Path, suite: str, before: str | None, env_names: list[str], log,
                   scope_argv: list[str] | None = None, sel=None, *,
                   full_attempt: tuple[str, float] | None = None,
                   full_proof: list[str] | None = None, require_full: bool = False,
                   attribution: dict | bool | None = None, **record) -> tuple[bool, str | None]:
    """The `merge` certificate of the tree the suite just ran green on — only
    when the run left the worktree as it found it (S6). `(written, evidence)`. Under a
    Selection (v2.120 I-1) the evidence is its writer form over what ran; none → none.
    `attribution` (v2.135 I4, `checks.receipt_binding`): a dict — written with the green;
    False — no reusable green (the full proof is still taken: the obligation stands);
    None — the base."""
    if not before:
        return False, None
    if _changed_by_run(wt):
        # name what the run left, so it can be ignored or cleaned (downstream #2542)
        log(f"suite green, but the run changed the worktree — no merge certificate"
            f" ({certificate.clean_tree_problem(wt) or 'the tree differs from before the run'})")
        return False, None
    # the hook builds the same evidence (`certificate.merge_evidence`): the same string, or no
    # hit. The scope is the run's `stages` file; missing with `merge_scope` configured = unknown,
    # never recomputed
    evidence = certificate.run_evidence(wt, suite, scope_argv)
    if evidence is None:
        log("suite green, but the scope of the run is unknown — no merge certificate")
        return False, None
    # the names the hook refuses a certificate under are the tree's as well as the train's:
    # a passenger that adds one must not see this run certify (refute cr1-2)
    import testing_config  # noqa: PLC0415
    tree_cfg = testing_config.config_at(wt, "HEAD")
    if tree_cfg is None:
        log("suite green, but the tree's testing config cannot be read — no merge certificate")
        return False, None
    env_names = list(dict.fromkeys([*env_names, *(tree_cfg.get("certificate_env") or [])]))
    if full_attempt is not None and full_proof is not None and sel is None:
        head, started = full_attempt
        expected = tree_cfg.get("train_select", {}).get("full_stages")
        if (head and _out(wt, "rev-parse", "HEAD") == head and expected
                and tree_cfg.get("merge_suite") == suite and tree_cfg.get("merge_scope") == scope_argv
                and certificate.healed_complete(wt, started, expected=set(expected))):
            full_proof.extend(expected)
    if require_full and not full_proof:
        return False, None
    if sel is not None:
        evidence = sel.certify_evidence(evidence) if sel.evidence is not None else None
        if evidence is None:
            log("selected suite green, but the selection has no evidence here — no merge certificate")
            return False, None
    if attribution is False:
        log("suite green, but a failure of this tree is touched or not positively attributed — "
            "no merge certificate (I4)")
        return False, None
    if attribution:
        record["attribution"] = attribution
    ok, why = certificate.write(wt, "merge", evidence, before_tree=before, writer="train",
                                env_names=env_names, **record)
    log(f"merge certificate {'written' if ok else 'not written — ' + why}"
        + (" (selected tests only — not a full run)" if sel is not None else ""))
    return ok, evidence if ok else None


retry_plan = flakes.retry_plan


PREBOARD_SUFFIX = "-preboard"


def _git_directory(root: Path, option: str) -> Path | None:
    raw = _git_bytes(root, "rev-parse", option)
    path = (raw or b"").removesuffix(b"\n")
    if not path:
        return None
    try:
        return (root / os.fsdecode(path)).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None


def _is_linked(root: Path) -> bool | None:
    git_dir = _git_directory(root, "--absolute-git-dir")
    common = _git_directory(root, "--git-common-dir")
    if git_dir is None or common is None:
        return None
    return git_dir != common


def _worktree_fields(root: Path, wt: Path) -> list[bytes] | None:
    """Fields of a registered worktree, [] if unlisted, None if unverifiable."""
    raw = _git_bytes(root, "worktree", "list", "--porcelain", "-z")
    if raw is None or not raw.endswith(b"\0\0"):
        return None
    try:
        target = wt.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    matching_fields = []
    for entry in raw.removesuffix(b"\0\0").split(b"\0\0"):
        path, *fields = entry.split(b"\0")
        if not path.startswith(b"worktree ") or not fields:
            return None
        listed = Path(os.fsdecode(path.removeprefix(b"worktree ")))
        if not listed.is_absolute():
            return None
        # Normalize the parent, but a registered name that now points to a different
        # worktree through a symlink is not a registration of that destination.
        try:
            if not matching_fields and listed.parent.resolve() / listed.name == target:
                matching_fields = fields
        except (OSError, RuntimeError, ValueError):
            continue
    return matching_fields


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not valid JSON")


def _committed_testing(root: Path, ref: str) -> dict | None:
    """Read the regular testing config blob, allowing genuine absence."""
    import testing_config  # noqa: PLC0415

    path = testing_config.CONFIG
    raw = _git_bytes(root, "ls-tree", "-z", "--full-tree", ref, "--", path)
    if raw is None:
        raise ValueError("git ls-tree failed")
    if not raw:
        return None
    metadata, _, name = raw.partition(b"\t")
    fields = metadata.split()
    if (name != os.fsencode(path) + b"\0" or len(fields) != 3
            or fields[0] not in (b"100644", b"100755") or fields[1] != b"blob"):
        raise ValueError("expected a regular file")
    blob = _git_bytes(root, "cat-file", "blob", os.fsdecode(fields[2]))
    if blob is None:
        raise ValueError("git cat-file failed")
    try:
        data = json.loads(blob.decode("utf-8"), parse_constant=_reject_json_constant)
    except (ValueError, RecursionError) as exc:
        raise ValueError("expected valid UTF-8 JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _declared(root: Path) -> bool | str:
    """Read only the location declaration from the regular config blob at HEAD."""
    import testing_config  # noqa: PLC0415

    refusal = f"cannot read the train declaration at HEAD ({testing_config.CONFIG})"
    try:
        data = _committed_testing(root, "HEAD")
    except ValueError as exc:
        return f"{refusal}: {exc}"
    if data is None:
        return False
    value = data.get("train_worktree", False)
    if not isinstance(value, bool):
        return f"{refusal}: train_worktree must be true or false"
    return value


def _train_location(root: Path) -> str | None:
    if _out(root, "rev-parse", "--is-inside-work-tree") != "true":
        return f"{root} is not a working tree — run the train from its checkout"
    linked = _is_linked(root)
    if linked is None:
        return f"cannot tell where the train runs at {root}"
    if linked:
        fields = _worktree_fields(root, root)
        if not fields:
            return f"cannot verify the train home's worktree registration at {root}"
        if any(field == b"locked" or field.startswith(b"locked ") for field in fields):
            return None
        return (f"the train home {root} must be locked before running. Run "
                f'git worktree lock --reason "train home" {shlex.quote(str(root))}')
    declared = _declared(root)
    if isinstance(declared, str):
        return declared
    if declared:
        return ("this project runs its train from a locked worktree of the main checkout "
                f"(`train_worktree`, declared at HEAD). {root} is a repository's main worktree — "
                "the main checkout or a separate clone. A separate clone keeps its own report ledger, "
                "so approvals and holds written in the main checkout do not reach it (#509). "
                "See train.md, 'Where the train runs'")
    return None


COMPARISON_FILE = "comparison.jsonl"
COMPARISON_MAX_BYTES = 64 * 1024 * 1024
TRAIN_ARM_FILE = "train-arm.json"
_ARM_REASON_LIMIT = 300
_ARM_FUTURE = _dt.timedelta(minutes=5)
_ARM_WEEK = _dt.timedelta(days=7)
_ARM_FRESH = _dt.timedelta(days=1)
_ENDPOINT_DIGEST = re.compile(r"[0-9a-f]{64}")
_ARM_GENERATION = re.compile(r"[0-9a-f]{32}")
_ARMED_INTEGRATION = ("main", "master")
_COMPARISON_HOLD_COMPONENTS = frozenset({"migration", "migrations", "data", "secret", "secrets"})


def _checkout_root(path: str | os.PathLike[str]) -> Path:
    try:
        raw = os.fspath(path)
        if not raw.strip():
            raise ValueError("the path is empty")
        resolved = Path(raw).resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise ValueError(f"cannot resolve the Git checkout at {path}: {exc}") from exc
    top = _git_bytes(resolved, "rev-parse", "--show-toplevel")
    if not top or not top.endswith(b"\n"):
        raise ValueError(f"{path} is not a Git checkout")
    return Path(os.fsdecode(top.removesuffix(b"\n"))).resolve()


def _checkout_common(caller: str | os.PathLike[str]) -> tuple[Path, Path]:
    root = _checkout_root(caller)
    common = _git_directory(root, "--git-common-dir")
    if common is None or not common.is_dir():
        raise ValueError(f"cannot verify the Git common directory at {root}")
    return root, common


def _comparison_location(caller: str | os.PathLike[str], home: str | None) -> tuple[Path, Path, str]:
    root, common = _checkout_common(caller)
    if home is not None:
        try:
            root = _checkout_root(home)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"invalid PROCESS_TRAIN_HOME: {exc}") from exc
        if _git_directory(root, "--git-common-dir") != common:
            raise ValueError("PROCESS_TRAIN_HOME must be a checkout of the same project")
    local = local_integration(root)
    if local is None:
        raise ValueError("no local integration branch")
    if _out(root, "symbolic-ref", "--quiet", "HEAD") != f"refs/heads/{local}":
        raise ValueError(f"run from the integration checkout on {local}")
    if refusal := _train_location(root):
        raise ValueError(refusal)
    return root, common, local


def _comparison_thresholds() -> tuple[int, float]:
    try:
        minimum = int(os.environ.get("PROCESS_TRAIN_MIN", "3"))
        if minimum <= 0:
            raise ValueError
    except ValueError:
        raise ValueError("PROCESS_TRAIN_MIN must be a positive integer") from None
    try:
        hours = float(os.environ.get("PROCESS_TRAIN_MAX_WAIT_H", "4"))
        if not math.isfinite(hours) or hours < 0:
            raise ValueError
    except ValueError:
        raise ValueError("PROCESS_TRAIN_MAX_WAIT_H must be finite and nonnegative") from None
    return minimum, hours


def _comparison_board(root: Path, local: str, pin: tuple[str, str] | None) -> tuple[str, list[dict]]:
    remotes = _git(root, "remote")
    if remotes.returncode:
        raise _review.GitReadError("cannot list Git remotes")
    has_origin = "origin" in remotes.stdout.splitlines()
    origin_reports = None
    if has_origin:
        refreshed, problem = _fetch_branches(root, origin_configured=True)
        if not refreshed:
            raise _review.GitReadError(problem or "could not refresh the branches from origin")
        if not _report.fetch_reports(root):
            raise _review.GitReadError("could not fetch the published reports from origin")
        origin_reports = _origin_report_sources(root)

    base = base_ref(root, local) if has_origin else local
    pinned = _snapshot(root, base, local, require_listing=True, local_only=not has_origin)
    sha = pinned.base_sha
    if (not _review.GIT_SHA.fullmatch(sha)
            or _out(root, "rev-parse", "--verify", f"{sha}^{{commit}}") != sha):
        raise _review.GitReadError(f"cannot verify the pinned base {base}")
    if pin is not None:
        branch, tip = pin
        if not (isinstance(branch, str) and branch and _comparison_sha(tip)
                and pinned.origin.get(branch) == tip):
            raise ValueError("offer needs the full, current origin branch and tip")

    board = []
    for candidate in candidates(root, local, base, pinned=pinned, origin_reports=origin_reports):
        row = {key: candidate[key] for key in ("branch", "sha", "eligible", "reasons")}
        if (candidate["by"] or "").startswith(ORIGIN_PASS):
            row["reasons"] = [*row["reasons"], candidate["by"]]
        held = []
        if row["eligible"]:
            paths = _review.paths_in_flight(root, row["sha"], base=sha, strict=True, no_renames=True)
            if paths is None:
                raise _review.GitReadError(f"cannot read paths in flight for {row['branch']}")
            held = sorted(p for p in paths if _COMPARISON_HOLD_COMPONENTS.intersection(p.casefold().split("/")))
            if held:
                row["eligible"] = False
                row["reasons"] = [*row["reasons"], "would hold"]
        row["would_hold"] = held
        board.append({**row, "hours_waiting": candidate.get("hours_waiting")})
    return sha, board


def _comparison_sha(value: object) -> bool:
    return isinstance(value, str) and bool(_review.GIT_SHA.fullmatch(value))


def _utc_timestamp(value: object) -> _dt.datetime:
    if not isinstance(value, str):
        raise ValueError("invalid timestamp")
    parsed = _dt.datetime.fromisoformat(value)
    if parsed.utcoffset() != _dt.timedelta(0):
        raise ValueError("timestamp must be UTC")
    return parsed


def _arm_directory(common: Path) -> Path:
    directory = common / TRAIN_DIR
    try:
        mode = directory.lstat().st_mode
    except FileNotFoundError:
        return directory
    if not stat.S_ISDIR(mode):
        raise ValueError(f"{directory} is not a real train directory")
    return directory


def _arm_evidence_record(evidence: object, armed_at: _dt.datetime) -> None:
    if not isinstance(evidence, dict) or evidence.keys() != {"first", "last", "dates", "rows"}:
        raise ValueError("invalid comparison evidence summary")
    first = _utc_timestamp(evidence["first"])
    last = _utc_timestamp(evidence["last"])
    dates, rows = evidence["dates"], evidence["rows"]
    if (type(dates) is not int or type(rows) is not int
            or not 7 <= dates <= min(rows, (last.date() - first.date()).days + 1)
            or not -_ARM_FUTURE <= armed_at - last <= _ARM_FRESH
            or armed_at - first < _ARM_WEEK):
        raise ValueError("invalid comparison evidence summary")


def _arm_reason(value: object) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= _ARM_REASON_LIMIT
            and bool(value.strip()) and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def arm_state(root: str | os.PathLike[str]) -> dict:
    """Read the owner decision in the verified Git common directory."""
    from test_select import _read_state  # noqa: PLC0415

    try:
        if problem := _git_override_problem(_report._GIT_ENV):
            raise ValueError(problem)
        _, common = _checkout_common(root)
        path = _arm_directory(common) / TRAIN_ARM_FILE
        try:
            row = _read_state(path)
        except FileNotFoundError:
            return {"state": "off", "reason": "no owner arm decision"}
        mode = row.get("mode")
        timestamp = _utc_timestamp(row.get("timestamp"))
        if (mode not in ("armed", "off") or not _arm_reason(row.get("reason"))
                or timestamp > _dt.datetime.now(_dt.timezone.utc) + _ARM_FUTURE):
            raise ValueError("invalid arm mode, reason or timestamp")
        expected = {"v", "mode", "timestamp", "reason"}
        if mode == "armed":
            expected |= {"generation", "evidence", "endpoint_digest"}
            if not (isinstance(row.get("generation"), str) and _ARM_GENERATION.fullmatch(row["generation"])
                    and isinstance(row.get("endpoint_digest"), str)
                    and _ENDPOINT_DIGEST.fullmatch(row["endpoint_digest"])):
                raise ValueError("invalid arm generation or endpoint digest")
            _arm_evidence_record(row.get("evidence"), timestamp)
        if row.keys() != expected:
            raise ValueError("invalid arm fields")
        return {"state": mode, **{key: row[key] for key in expected - {"v", "mode"}}}
    except (OSError, ValueError, ArithmeticError, subprocess.SubprocessError, RecursionError) as exc:
        return {"state": "unknown", "reason": str(exc).strip() or type(exc).__name__}


def arm_hold(root: str | os.PathLike[str]) -> bool:
    return arm_state(root)["state"] != "off"


def arm_findings(root: Path) -> list[dict]:
    state = arm_state(root)
    if state["state"] == "off":
        return []
    if state["state"] == "unknown":
        return [{"kind": "train-arm-unknown", "severity": "high",
                 "what": "train arm state is unknown", "because": state["reason"]}]
    return [{"kind": "train-armed", "severity": "low",
             "what": "train is armed", "because": state["reason"]}]


def _armed_origin(root: Path) -> str:
    """Resolve the single direct endpoint without exposing rejected URL credentials."""
    overrides = {"GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_NAMESPACE"}
    if overrides.intersection(os.environ) or overrides.intersection(_GIT_ENV):
        raise ValueError("inherited Git configuration can change the origin")
    rewrites = _git(root, "config", "--includes", "--get-regexp", r"^url\..*\.(insteadof|pushinsteadof)$")
    if rewrites.returncode != 1:
        raise ValueError("Git URL rewrites are configured or cannot be checked")
    scoped = _git(root, "config", "--includes", "--get-regexp", r"^http\..+\.followredirects$")
    if scoped.returncode != 1:
        raise ValueError("URL-scoped HTTP redirect settings are configured or cannot be checked")
    helper = _git(root, "config", "--includes", "--get-regexp", r"^remote\.origin\.vcs$")
    if helper.returncode != 1:
        raise ValueError("a remote helper transport is configured for origin or cannot be checked")
    fetch = _git(root, "remote", "get-url", "--all", "origin")
    push = _git(root, "remote", "get-url", "--push", "--all", "origin")
    urls = fetch.stdout.splitlines()
    if fetch.returncode or push.returncode or len(urls) != 1 or push.stdout.splitlines() != urls:
        raise ValueError("the train needs one identical fetch and push origin endpoint")

    endpoint = urls[0]
    if not endpoint or any(ord(char) < 32 or ord(char) == 127 for char in endpoint):
        raise ValueError("unsupported origin endpoint")
    path = Path(endpoint)
    if path.is_absolute():
        try:
            canonical = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("the local origin must be a canonical absolute Git repository path") from exc
        if str(canonical) == endpoint and canonical.is_dir() and any(
            _git(root, "rev-parse", "--resolve-git-dir", str(candidate)).returncode == 0
            for candidate in (canonical, canonical / ".git")
        ):
            return endpoint
    else:
        try:
            parsed = urlsplit(endpoint)
            if (parsed.scheme in ("https", "ssh") and parsed.hostname and parsed.path.startswith("/")
                    and not parsed.hostname.startswith("-")
                    and not parsed.query and not parsed.fragment and parsed.password is None
                    and (parsed.username is None if parsed.scheme == "https"
                         else "@" not in parsed.netloc or (bool(parsed.username)
                                                           and not parsed.username.startswith("-")))
                    and (parsed.port is None or parsed.port > 0)
                    and not any(char.isspace() or char == "\\" for char in endpoint)):
                return endpoint
        except ValueError:
            pass
    raise ValueError("unsupported origin endpoint; use direct HTTPS, ssh:// or a canonical local repository")


def _arm_preboard(root: Path) -> list[str] | None:
    import testing_config  # noqa: PLC0415

    head = _out(root, "rev-parse", "--verify", "HEAD^{commit}")
    if not _comparison_sha(head):
        raise ValueError("cannot verify the committed testing configuration")
    data = _committed_testing(root, head)
    return testing_config.parse(data or {})["preboard"]


def _check_comparison_row(row: object) -> None:
    def strings(values: object) -> bool:
        return isinstance(values, list) and all(isinstance(value, str) for value in values)

    if row["kind"] in _ARMED_KINDS:
        _check_armed_row(row)
        return
    if row["kind"] in _DEPART_KINDS:
        _check_departure_row(row)
        return
    if (row["kind"] != "comparison" or not _comparison_sha(row["base_sha"])
            or not isinstance(row["would_depart"], bool) or not isinstance(row["reason"], str)
            or not isinstance(row["timestamp"], str)):
        raise ValueError("invalid comparison fields")
    trigger = row["trigger"]
    if trigger != {"kind": "depart"} and not (
        isinstance(trigger, dict) and trigger.keys() == {"kind", "branch", "tip"}
        and trigger["kind"] == "offer" and isinstance(trigger["branch"], str)
        and trigger["branch"] and _comparison_sha(trigger["tip"])
    ):
        raise ValueError("invalid comparison trigger")
    if not isinstance(row["candidates"], list):
        raise ValueError("invalid comparison candidates")
    for c in row["candidates"]:
        if (not isinstance(c["branch"], str) or not c["branch"] or not _comparison_sha(c["sha"])
                or not isinstance(c["eligible"], bool) or not strings(c["reasons"])
                or not strings(c["would_hold"])):
            raise ValueError("invalid comparison candidate")


_ARMED_KINDS = ("boarded", "held")
_REVIEW_SESSION = ("branch", "started", "phase", "issue", "worktree", "pid", "pid_start", "tmux_window",
                   "evidence", "plan_review", "quick")


def _armed_review(review: object, branch: str) -> dict:
    """C's session identity and O's attestation identity, as dispatch supplies them."""
    if not (isinstance(review, dict) and review.keys() == {"session", "work", "attestation"}
            and isinstance(review["session"], dict) and review["session"].keys() == set(_REVIEW_SESSION)
            and review["session"]["branch"] == branch and type(review["session"]["started"]) is int
            and isinstance(review["work"], str) and review["work"]
            and isinstance(review["attestation"], list) and review["attestation"]
            and all(isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair)
                    for pair in review["attestation"])):
        raise ValueError("invalid review identity")
    json.dumps(review, allow_nan=False)
    return review


def _check_armed_row(row: dict) -> None:
    common = {"kind", "timestamp", "trigger", "base_sha", "reason", "generation"}
    extra = {"boarded": {"endpoint_digest", "review"}, "held": {"paths"}}[row["kind"]]
    trigger = row["trigger"]
    if (row.keys() != common | extra or not isinstance(row["timestamp"], str)
            or not _comparison_sha(row["base_sha"]) or not isinstance(row["reason"], str) or not row["reason"]
            or not isinstance(row["generation"], str) or not _ARM_GENERATION.fullmatch(row["generation"])
            or not isinstance(trigger, dict) or trigger.keys() != {"kind", "branch", "tip"}
            or trigger["kind"] != "offer" or not isinstance(trigger["branch"], str) or not trigger["branch"]
            or not _comparison_sha(trigger["tip"])):
        raise ValueError(f"invalid {row['kind']} fields")
    if row["kind"] == "held":
        if not isinstance(row["paths"], list) or not all(isinstance(p, str) and p for p in row["paths"]):
            raise ValueError("invalid held paths")
        return
    if not isinstance(row["endpoint_digest"], str) or not _ENDPOINT_DIGEST.fullmatch(row["endpoint_digest"]):
        raise ValueError("invalid boarded endpoint")
    _armed_review(row["review"], trigger["branch"])


_DEPART_KINDS = ("wait", "depart")
_PASSENGER = ("branch", "tip", "review", "report_digest")


def _check_departure_row(row: dict) -> None:
    """T2: a dedicated tick's `wait` observation or its `depart` attempt."""
    common = {"kind", "timestamp", "trigger", "base_sha", "reason", "generation"}
    extra = {"wait": set(), "depart": {"endpoint_digest", "passenger"}}[row["kind"]]
    if (row.keys() != common | extra or not isinstance(row["timestamp"], str)
            or not _comparison_sha(row["base_sha"]) or not isinstance(row["reason"], str) or not row["reason"]
            or not isinstance(row["generation"], str) or not _ARM_GENERATION.fullmatch(row["generation"])
            or row["trigger"] != {"kind": "depart"}):
        raise ValueError(f"invalid {row['kind']} fields")
    if row["kind"] == "wait":
        return
    passenger = row["passenger"]
    if (not isinstance(row["endpoint_digest"], str) or not _ENDPOINT_DIGEST.fullmatch(row["endpoint_digest"])
            or not isinstance(passenger, dict) or passenger.keys() != set(_PASSENGER)
            or not isinstance(passenger["branch"], str) or not passenger["branch"]
            or not _comparison_sha(passenger["tip"]) or not isinstance(passenger["report_digest"], str)
            or not _ENDPOINT_DIGEST.fullmatch(passenger["report_digest"])):
        raise ValueError("invalid depart passenger")
    _armed_review(passenger["review"], passenger["branch"])


def _attempt_key(branch: str, tip: str, review: dict) -> str:
    """What a recorded attempt consumes: this session and tip, across arm generations."""
    return json.dumps([branch, tip, review], sort_keys=True)


def _offer_key(row: dict) -> str:
    """The boarded offer a departure must reference."""
    if row["kind"] == "boarded":
        trigger = row["trigger"]
        return json.dumps([row["generation"], row["endpoint_digest"], trigger["branch"], trigger["tip"],
                           row["review"]], sort_keys=True)
    passenger = row["passenger"]
    return json.dumps([row["generation"], row["endpoint_digest"], passenger["branch"], passenger["tip"],
                       passenger["review"]], sort_keys=True)


class _ComparisonLine(NamedTuple):
    raw: bytes
    timestamp: _dt.datetime
    departure: bool
    row: dict


def _comparison_line(raw: bytes) -> _ComparisonLine:
    if not raw.endswith(b"\n"):
        raise ValueError("unfinished comparison line")
    row = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    _check_comparison_row(row)
    return _ComparisonLine(raw, _utc_timestamp(row["timestamp"]),
                           row["kind"] == "comparison" and row["trigger"]["kind"] == "depart", row)


def _read_comparison(path: Path) -> list[_ComparisonLine]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > COMPARISON_MAX_BYTES:
            raise ValueError(f"{path} must be a bounded regular comparison record")
        available = COMPARISON_MAX_BYTES
        lines = []
        while raw := stream.readline(available + 1):
            available -= len(raw)
            if available < 0:
                raise ValueError(f"{path} exceeds the comparison byte limit")
            try:
                lines.append(_comparison_line(raw))
            except (ValueError, KeyError, TypeError, RecursionError) as exc:
                raise ValueError(f"invalid comparison record {path}, line {len(lines) + 1}") from exc
    offered: set[str] = set()
    for number, line in enumerate(lines, 1):
        if line.row["kind"] == "boarded":
            offered.add(_offer_key(line.row))
        elif line.row["kind"] == "depart" and _offer_key(line.row) not in offered:
            raise ValueError(f"invalid comparison record {path}, line {number}: "
                             "a departure without its preceding boarded offer")
    return lines


def _append_comparison(path: Path, row: dict, arm_state_row: dict | None = None) -> None:
    previous = _read_comparison(path)
    new = _comparison_line((json.dumps(row, allow_nan=False) + "\n").encode("utf-8"))
    lines = [*previous, new]
    first_date = new.timestamp.date() - _dt.timedelta(days=8)
    anchors: dict[_dt.date, tuple[int, int]] = {}
    for index, line in enumerate(lines):
        day = line.timestamp.date()
        if line.departure and first_date <= day <= new.timestamp.date():
            first, last = anchors.get(day, (index, index))
            if line.timestamp < lines[first].timestamp:
                first = index
            if line.timestamp >= lines[last].timestamp:
                last = index
            anchors[day] = (first, last)
    # Boarded offers of the current generation are live authority; they stay with the anchors.
    generation = (arm_state_row or {}).get("generation")
    live = {index for index, line in enumerate(previous)
            if line.row["kind"] == "boarded" and line.row["generation"] == generation}
    # Every consumed attempt stays with the offer it references, across generations: a pruned
    # attempt would let its session and tip run again. Retiring them needs C's proof (R22).
    attempts = {_offer_key(line.row) for line in lines if line.row["kind"] == "depart"}
    spent = {index for index, line in enumerate(lines)
             if line.row["kind"] == "depart" or (line.row["kind"] == "boarded" and _offer_key(line.row) in attempts)}
    kept = {len(previous), *live, *spent, *(index for pair in anchors.values() for index in pair)}
    available = COMPARISON_MAX_BYTES - sum(len(lines[index].raw) for index in kept)
    if available < 0:
        raise ValueError("comparison anchors and the new row exceed the byte limit")
    for index in reversed(range(len(previous))):
        if index in kept:
            continue
        size = len(lines[index].raw)
        if size > available:
            break  # the newest observations win; an older, smaller row never displaces them
        kept.add(index)
        available -= size
    process_git.atomic_write_text(path, b"".join(lines[index].raw for index in sorted(kept)).decode("utf-8"))


def _comparison_week(path: Path, now: _dt.datetime) -> dict:
    departures = []
    for line in _read_comparison(path):
        if line.timestamp > now + _ARM_FUTURE:
            raise ValueError("a comparison row is more than five minutes ahead")
        if line.departure:
            departures.append(line.timestamp)
    dates = len({stamp.date() for stamp in departures})
    if dates < 7 or now - min(departures) < _ARM_WEEK:
        raise ValueError("need seven elapsed days of departures on at least seven UTC dates")
    if now - max(departures) > _ARM_FRESH:
        raise ValueError("the latest departure comparison is over 24 hours old")
    return {"first": min(departures).isoformat(), "last": max(departures).isoformat(),
            "dates": dates, "rows": len(departures)}


def _change_arm(args: argparse.Namespace) -> int:
    if args.command == "arm" and args.status:
        state = arm_state(args.root)
        print(f"train {state['state']}: {state['reason']}")
        if "evidence" in state:
            print(f"comparison evidence: {json.dumps(state['evidence'], sort_keys=True)}")
        return 0 if state["state"] == "armed" else 1

    arm = args.command == "arm"
    reason = args.why if arm or args.why is not None else "owner disarmed"
    try:
        if problem := _git_override_problem(_report._GIT_ENV):
            raise ValueError(problem)
        if not _arm_reason(reason):
            raise ValueError(f"provide a nonblank reason of at most {_ARM_REASON_LIMIT} characters")
        if arm and not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ValueError("arming requires stdin and stdout on a TTY")
        now = _dt.datetime.now(_dt.timezone.utc)
        row = {"v": 1, "mode": "armed" if arm else "off", "reason": reason}
        if arm:
            root, common, local = _comparison_location(args.root, None)
            if local not in _ARMED_INTEGRATION:
                raise ValueError("the armed train supports only the integration names main and master")
            directory = _arm_directory(common)
            path = directory / TRAIN_ARM_FILE
            endpoint = _armed_origin(root)
            if _arm_preboard(root):
                raise ValueError("configured preboard requires the manual train")
            evidence = _comparison_week(directory / COMPARISON_FILE, now)
            print(f"origin: {endpoint}\ncommitted preboard: off")
            print(f"comparison evidence: {json.dumps(evidence, sort_keys=True)}")
            if input("Type arm to confirm: ") != "arm":
                raise ValueError("owner confirmation did not match")
            with _TrainLock(root, common=common):
                if _comparison_location(args.root, None) != (root, common, local):
                    raise ValueError("the train checkout changed after confirmation")
                if _armed_origin(root) != endpoint or _arm_preboard(root):
                    raise ValueError("the origin or preboard wiring changed after confirmation")
                now = _dt.datetime.now(_dt.timezone.utc)
                evidence = _comparison_week(_arm_directory(common) / COMPARISON_FILE, now)
                process_git.atomic_write_json(path, {
                    **row, "timestamp": now.isoformat(), "generation": uuid.uuid4().hex,
                    "endpoint_digest": hashlib.sha256(os.fsencode(endpoint)).hexdigest(),
                    "evidence": evidence,
                })
        else:
            _, common = _checkout_common(args.root)
            path = _arm_directory(common) / TRAIN_ARM_FILE
            try:
                process_git.atomic_write_json(path, {**row, "timestamp": now.isoformat()})
            except OSError:
                path.unlink(missing_ok=True)
    except _TrainBusy as exc:
        if not _lock_contention(exc):
            print(f"train {args.command} refused: {exc.__cause__}", file=sys.stderr)
            return 2
        print(f"train {args.command} busy: {exc}", file=sys.stderr)
        return 75
    except (EOFError, OSError, ValueError, subprocess.SubprocessError, RecursionError) as exc:
        print(f"train {args.command} refused: {exc}", file=sys.stderr)
        return 2
    print(f"train {row['mode']}: {reason}")
    return 0


_ARMED_PROTECTED_COMPONENTS = _COMPARISON_HOLD_COMPONENTS | {"migrate"}
_ARMED_PROTECTED_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".sql")
_OID = rb"[0-9a-f]{40}(?:[0-9a-f]{24})?"
_RAW_ENTRY = re.compile(rb"\n?:([0-7]{6}) ([0-7]{6}) " + _OID + rb" " + _OID + rb" ([ADMT])")
_COMMIT_HEADER = re.compile(rb"commit (" + _OID + rb")")
_PARENT_LIST = re.compile(rb"(?:" + _OID + rb"(?: " + _OID + rb")*)?")
_LINK_MODES = (b"120000", b"160000")
# Armed Git reads ignore replacement objects and the user's log/diff presentation config.
_ARMED_GIT = ("--no-replace-objects", "-c", "log.showSignature=false", "-c", "diff.external=",
              "-c", "http.followRedirects=false")


class _History(NamedTuple):
    parents: dict[str, tuple[str, ...]]
    entries: list[tuple[str, bytes, bytes, str]]  # commit, old mode, new mode, path


def _armed_env_problem() -> str | None:
    """An inherited graft file, shallow file, replace base, alternate store or repository
    override reshapes every armed read: the armed train refuses it, so no child sees one."""
    if names := process_git.repository_overrides(os.environ, _GIT_ENV):
        return f"inherited Git repository environment: {', '.join(names)}; unset it for the armed train"
    return None


def _armed_repository_problem(root: Path) -> str | None:
    """Shallow history, grafts and replacement refs make an incoming walk incomplete."""
    if problem := _armed_env_problem():
        return problem
    shallow = _out(root, "rev-parse", "--is-shallow-repository")
    if shallow != "false":
        return "shallow or unreadable history"
    common = _git_directory(root, "--git-common-dir")
    if common is None:
        return "cannot verify the Git common directory"
    for path in (common / "info" / "grafts", common / "shallow"):
        if os.path.lexists(path):
            return f"{path.name} present in the repository"
    replace = _git(root, "for-each-ref", "--count=1", "--format=%(refname)", "refs/replace/")
    if replace.returncode or replace.stdout.strip():
        return "replacement refs are present or cannot be listed"
    return None


def _armed_history(root: Path, base: str, tip: str) -> _History:
    """Every incoming commit of `base..tip` with its parents and raw changes, from one walk.

    NUL-delimited raw records are parsed by structure: a raw header is always
    followed by exactly one path, so no file name can pose as a commit header.
    Renames are split into their delete and add sides. Gitlinks are compared."""
    raw = _git_bytes(root, *_ARMED_GIT, "log", "-z", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff",
                     "--no-textconv", "--ignore-submodules=none", "--diff-merges=first-parent", "--no-color",
                     "--format=commit %H%x00%P", f"{base}..{tip}", "--")
    count = _out(root, *_ARMED_GIT, "rev-list", "--count", f"{base}..{tip}", "--")
    if raw is None or not count.isdigit():
        raise _review.GitReadError("cannot read the incoming history")
    tokens = raw.split(b"\0")
    if tokens and tokens[-1] in (b"", b"\n"):
        tokens.pop()
    parents: dict[str, tuple[str, ...]] = {}
    entries: list[tuple[str, bytes, bytes, str]] = []
    commit, index = None, 0
    while index < len(tokens):
        token = tokens[index]
        if (header := _COMMIT_HEADER.fullmatch(token)) and index + 1 < len(tokens):
            listed = tokens[index + 1]
            if not _PARENT_LIST.fullmatch(listed):
                raise _review.GitReadError("malformed parents in the incoming history")
            commit = header.group(1).decode()
            if commit in parents:
                raise _review.GitReadError("repeated commit in the incoming history")
            parents[commit] = tuple(p.decode() for p in listed.split())
            index += 2
        elif (entry := _RAW_ENTRY.fullmatch(token)) and commit is not None and index + 1 < len(tokens):
            path = os.fsdecode(tokens[index + 1])
            if not path:
                raise _review.GitReadError("empty path in the incoming history")
            entries.append((commit, entry.group(1), entry.group(2), path))
            index += 2
        else:
            raise _review.GitReadError("malformed record in the incoming history")
    if len(parents) != int(count):
        raise _review.GitReadError("incomplete incoming history")
    return _History(parents, entries)


def _armed_protected(path: str, config: str) -> bool:
    folded = path.casefold()
    parts = folded.split("/")
    name = parts[-1]
    return (bool(_ARMED_PROTECTED_COMPONENTS.intersection(parts)) or name == ".env" or name.startswith(".env.")
            or name.endswith(_ARMED_PROTECTED_SUFFIXES) or folded == config.casefold()
            or any(folded.startswith(prefix.casefold()) for prefix in PROCESS_PATHS))


def protected_path(path: str) -> bool:
    """The armed train's protected-path rule for one repo path — what an owner question's
    reversibility asks (`owner_questions.classify`); one rule, read here."""
    import testing_config  # noqa: PLC0415

    return _armed_protected(path, testing_config.CONFIG)


def _armed_holds(history: _History, others: list[tuple[str, str]]) -> tuple[list[str], str | None]:
    """The protected or linked paths of the incoming history, and a shape reason.

    `others` lists every other local or origin passenger head in the pinned listing."""
    import testing_config  # noqa: PLC0415

    paths = sorted({path for _commit, old, new, path in history.entries
                    if old in _LINK_MODES or new in _LINK_MODES or _armed_protected(path, testing_config.CONFIG)})
    if any(len(parents) != 1 for parents in history.parents.values()):
        return paths, "a passenger merge commit needs the manual train"
    carried = sorted({name for name, sha in others if sha in history.parents})
    if carried:
        return paths, f"the passenger carries other branch heads ({', '.join(carried)}); use the manual train"
    if paths:
        return paths, "protected, symlink or gitlink paths in the incoming history need the manual train"
    return paths, None


def _armed_refresh(root: Path, endpoint: str) -> None:
    """Refresh branch and report refs from the literal pinned endpoint."""
    r = _git(root, *_ARMED_GIT, "fetch", "--quiet", "--prune", "--refmap=", "--no-tags", "--no-recurse-submodules",
             "--no-write-fetch-head", "--no-auto-maintenance", endpoint, ORIGIN_REFSPEC)
    if r.returncode:
        raise _review.GitReadError(f"could not fetch the branches from {endpoint}")
    r = _git(root, *_ARMED_GIT, "fetch", "--quiet", "--prune", "--no-tags", "--no-recurse-submodules",
             "--no-write-fetch-head", "--no-auto-maintenance", endpoint,
             f"+{_report.REPORT_REFS}/*:{_report.REPORT_REFS}/*")
    if r.returncode:
        raise _review.GitReadError(f"could not fetch the published reports from {endpoint}")


def _armed_snapshot(root: Path, local: str) -> tuple[str, Snapshot]:
    """(base name, pinned snapshot) with the base taken only from origin's exact ref (T3).

    A missing `refs/remotes/origin/<local>`, or another ref the name `origin/<local>`
    could resolve to, refuses; no local branch stands in for origin's base."""
    exact = f"{ORIGIN_REFS}{local}"
    refs = _listed_refs(root, "refs/", checked=True)
    if exact not in refs:
        raise _review.GitReadError(f"origin has no {local} after the refresh")
    clashes = sorted(ref for ref in (f"refs/origin/{local}", f"refs/tags/origin/{local}",
                                     f"refs/heads/origin/{local}", f"refs/remotes/origin/{local}/HEAD")
                     if ref in refs)
    if clashes:
        raise ValueError(f"origin/{local} is ambiguous ({', '.join(clashes)}); remove the colliding ref")
    base = f"origin/{local}"
    pinned = _snapshot(root, base, local, require_listing=True, substitute=False)
    if pinned.base_sha != refs[exact] or not _comparison_sha(pinned.base_sha) \
            or _out(root, "rev-parse", "--verify", f"{pinned.base_sha}^{{commit}}") != pinned.base_sha:
        raise _review.GitReadError(f"cannot verify the pinned base {base}")
    return base, pinned


def _armed_sources(root: Path) -> dict[str, list[dict]]:
    """One strict snapshot of the local and published reports."""
    try:
        return _report.strict_report_sources(root, remote=True)
    except _report.ReportReadError as exc:
        raise _review.GitReadError(f"cannot read the reports: {exc}") from exc


def _armed_veto(root: Path, sources: dict[str, list[dict]], branch: str, *,
                tip: str | None = None, base: str | None = None) -> str | None:
    """The effective hold or terminal report of one passenger, across every source."""
    rows = [row for source in sources.values() for row in source]
    holds, refused = _origin_report_vetoes(root, sources, rows, _tower.train_holds(root, rows=rows))
    hold = holds.get(branch)
    if tip is not None and base is not None:
        _, critical_blocked = _check_critical_hold(root, tip, base, "armed.offer")
        if critical_blocked:
            return "; ".join(critical_blocked)
    return (f"{branch} is held: {_hold_reason(hold)}" if hold is not None
            else f"{branch} has a terminal report" if branch in refused else None)


def _armed_required_tier(root: Path, base_sha: str, tip: str, candidate: dict) -> int:
    """The tier an armed clearance needs: at least 2, and every plan the passenger carries."""
    tiers = [2, *(int(p["tier"] or 0) for p in candidate.get("plans") or ())]
    changed = _paths(root, "diff", "--name-only", "-z", "--diff-filter=d", f"{base_sha}...{tip}", "--",
                     _tower.PLANS_ACTIVE, _tower.SPECS_DIR)
    if changed is None:
        raise _review.GitReadError("cannot read the passenger's plans")
    for rel in changed:
        if not rel.endswith(".md") or _review.record_kind(rel) not in ("plan", "spec-plan"):
            continue
        data = _git_bytes(root, "show", f"{tip}:{rel}")
        if data is None:
            raise _review.GitReadError(f"cannot read {rel} at the passenger tip")
        tiers.append(_review.plan_tier(_review._unfenced(data.decode("utf-8"))) or 0)
    return max(tiers)


def _armed_work_keys(root: Path, reviewed: str, base: object) -> set[str]:
    """The REVIEW keys that attest O's reviewed work, as `dispatch.phase_attestation` reads them.

    `reviewed` is already canonical (`#<n>` or `slug:<stem>`). An issue or a plan's
    full stem resolves its plan at the attestation's phase base; that plan's ids
    (stem and declared issues, never the de-dated alias) are one work. Anything
    else is only itself, so an attestation for other work never clears."""
    keys = {reviewed}
    if not isinstance(reviewed, str) or not isinstance(base, str) or not _review.GIT_SHA.fullmatch(base):
        return keys
    from attest_evidence import _plan  # noqa: PLC0415

    raw = reviewed.removeprefix("slug:")
    state, rel, text, _ = _plan(root, {_review.work_key(raw)}, base, work=raw, strict_identity=True)
    if state != "ok":
        return keys
    stem = _review.plan_stem(rel)
    if not isinstance(_review.work_key(raw), tuple) and raw != stem:
        return keys  # a de-dated alias names no plan here
    return keys | {_review._verdict_key(w)
                   for w in _review._plan_work_ids(stem, _review._unfenced(text), include_dedated=False)}


def _armed_clearance(root: Path, base_sha: str, tip: str, review: dict, candidate: dict) -> str | None:
    """None when O's one identified attestation clears the passenger for armed boarding.

    The same fresh full-pass coverage as O's origin route, restricted to that one
    record, at tier 2 or the passenger's plan tier, with no standing block on the
    pinned range. An archived plan, a report or a waiver clears nothing here."""
    try:
        identity = tuple(tuple(pair) for pair in review["attestation"])
        record = dict(identity)
        work = record.get("work")
        attested = _armed_work_keys(root, review["work"], record.get("head"))
        if (record.get("verdict") != "pass" or not isinstance(work, str) or not work
                or _review._verdict_key(work) not in attested):
            return "the identified attestation is not a pass for the reviewed work"
        tier = _armed_required_tier(root, base_sha, tip, candidate)
        fr = _fresh_pass(root, base_sha, tip)
        if isinstance(fr, str):
            return fr
        branch_passes = _journal_passes_branch(root, base_sha, tip)
        own = [r for r in branch_passes if _review._record_identity(r) == identity]
        if not own:
            return "the identified attestation is not among the passenger's passes"
        passes = _journal_passes_tree(root, base_sha) + branch_passes
        if problem := _origin_pass_problem(root, base_sha, tip, fr, own, passes, {work}, tier):
            return problem
        if blocks := _standing_blocks(root, base_sha, tip, fr):
            return blocks[0][:300]
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, OSError, subprocess.SubprocessError,
            _review.GitReadError) as exc:
        return f"cannot verify the attestation's coverage: {exc}"
    return None


def _armed_offer(root: Path, common: Path, local: str, state: dict, pin: tuple[str, str],
                 review: object) -> dict:
    """Decide one armed offer: boarded, held, or refused without a row."""
    branch, tip = pin
    if local not in _ARMED_INTEGRATION:
        raise ValueError("the armed train supports only the integration names main and master")
    if not (isinstance(branch, str) and branch and _comparison_sha(tip)):
        raise ValueError("offer needs a branch and its full SHA")
    endpoint = _armed_origin(root)
    digest = hashlib.sha256(os.fsencode(endpoint)).hexdigest()
    if digest != state["endpoint_digest"]:
        raise ValueError("the origin endpoint changed since arming")
    if problem := _armed_repository_problem(root):
        raise ValueError(problem)
    if review is None:
        raise ValueError("no current review identity for this session (C/O)")
    review = _armed_review(review, branch)
    if not _armed_review_current(root, review, tip):
        raise ValueError("the review decision is not the current completed session's pass for this tip (C/O)")
    path = _arm_directory(common) / COMPARISON_FILE
    previous = _read_comparison(path)
    for line in previous:
        row = line.row
        if (row["kind"] in _ARMED_KINDS and row["generation"] == state["generation"]
                and row["trigger"] == {"kind": "offer", "branch": branch, "tip": tip}
                and (row["kind"] == "held" or row["review"] == review)):
            # The same decision for this generation and review is idempotent.
            return {"state": "offered", "outcome": row["kind"], "reason": row["reason"],
                    **({"paths": row["paths"]} if row["kind"] == "held" else {})}
    _armed_refresh(root, endpoint)
    sources = _armed_sources(root)  # a malformed or unreadable report, local or published, refuses
    if _out(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}") != tip:
        raise ValueError("the local branch head is not the offered tip")
    base, pinned = _armed_snapshot(root, local)
    sha = pinned.base_sha
    if pinned.origin.get(branch) != tip:
        raise ValueError("cannot verify the offered origin tip")
    history = _armed_history(root, sha, tip)
    if not history.parents:
        raise ValueError("the passenger has no incoming commits")
    # Local and origin heads both count: a child of origin's copy carries it while the local one lags.
    others = [(name, head) for listing in (pinned.origin, pinned.seen) for name, head in listing.items()
              if name not in (branch, local) and not name.startswith("train/")]
    paths, held = _armed_holds(history, others)
    row = {"timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
           "trigger": {"kind": "offer", "branch": branch, "tip": tip}, "base_sha": sha,
           "generation": state["generation"]}
    if held:
        _append_comparison(path, {"kind": "held", **row, "reason": held, "paths": paths}, state)
        return {"state": "offered", "outcome": "held", "reason": held, "paths": paths}
    candidate = next((c for c in candidates(root, local, base, pinned=pinned, origin_reports=sources)
                      if c["branch"] == branch), None)
    if candidate is None or candidate["sha"] != tip or not candidate["eligible"]:
        why = "; ".join(candidate["reasons"]) if candidate else "not on the board"
        raise ValueError(f"the passenger is not eligible: {why}")
    if veto := _armed_veto(root, sources, branch, tip=tip, base=sha):
        raise ValueError(veto)
    if problem := _armed_clearance(root, sha, tip, review, candidate):
        raise ValueError(f"no armed clearance: {problem}")
    _append_comparison(path, {"kind": "boarded", **row, "reason": "boarded at its attested tip",
                              "endpoint_digest": digest, "review": review}, state)
    return {"state": "offered", "outcome": "boarded", "reason": "boarded at its attested tip"}


def _compare_departure(caller: str | os.PathLike[str], *, pin: tuple[str, str] | None = None,
                       allow_armed: bool = False, review: object = None) -> tuple[int, str | dict]:
    import testing_config  # noqa: PLC0415

    try:
        if problem := _git_override_problem(_report._GIT_ENV):
            raise ValueError(problem)
        home = os.environ.get("PROCESS_TRAIN_HOME") if pin is not None else None
        root, common, local = _comparison_location(caller, home)
        # Keep the legacy service leg short when an armed departure owns the lock.
        if pin is None and not allow_armed:
            state = arm_state(root)
            if state["state"] == "armed":
                return 0, "train armed: departure runs on the dedicated service leg"
            if state["state"] == "unknown":
                return 2, f"train arm state unknown: {state['reason']}"
        directory = _arm_directory(common)
        with _TrainLock(root, common=common):
            state = arm_state(root)
            if state["state"] == "unknown":
                return 2, f"train arm state unknown: {state['reason']}"
            if state["state"] == "armed":
                if pin is None and not allow_armed:
                    return 0, "train armed: departure runs on the dedicated service leg"
                if pin is None:
                    try:
                        return _armed_depart(root, common, local, state)
                    except (OSError, ValueError, _review.GitReadError, subprocess.SubprocessError,
                            RecursionError) as exc:
                        return 2, f"train armed: departure refused before any attempt — {exc}"
                return 0, _armed_offer(root, common, local, state, pin, review)
            minimum, hours = _comparison_thresholds()
            if (settings := adaptive_settings(root)) is not None:  # U7.1: the same threshold as `run`
                minimum = min(minimum, adaptive_state(root, settings)["k"])
            sha, board = _comparison_board(root, local, pin)
            lanes = (testing_config.lane_status(root, env=git_environment(), checked=True)
                     if any(c["eligible"] for c in board) else [])
            ready, reason = departure(board, root, min_candidates=minimum, max_wait_hours=hours, lane_lines=lanes)
            trigger = {"kind": "depart"} if pin is None else {"kind": "offer", "branch": pin[0], "tip": pin[1]}
            _append_comparison(directory / COMPARISON_FILE, {
                "kind": "comparison", "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "trigger": trigger, "base_sha": sha, "candidates": board, "would_depart": ready, "reason": reason,
            })
    except _TrainBusy as exc:
        if not _lock_contention(exc):
            return 2, f"train comparison refused: {exc.__cause__}"
        return 75, f"train comparison busy: {exc}"
    except (OSError, ValueError, _review.GitReadError, subprocess.SubprocessError, RecursionError) as exc:
        return 2, f"train comparison refused: {exc}"
    return 0, f"train comparison recorded: {'would depart' if ready else 'would wait'} — {reason}"


def offer(root: str | os.PathLike[str], *, branch: str, tip: str, review: object = None) -> dict[str, str]:
    """Record a comparison triggered by the exact published review-pass pin.

    When armed, decide the offer instead: `offered` with `outcome` boarded or
    held (held carries `paths`), or `refused` without a decision row."""
    status, reason = _compare_departure(root, pin=(branch, tip), review=review)
    if isinstance(reason, dict):
        return reason
    return {"state": "comparison" if status == 0 else "refused", "reason": reason}


# --- T4: the armed departure (one linear passenger, staged, judged, pushed under a lease) ----

class _ArmedRefusal(Exception):
    """An armed departure stops; `code` 2 before an attempt is recorded, 1 after it."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def _armed_report_digest(sources: dict[str, list[dict]], branch: str) -> str:
    """The passenger's rows per source, in each source's order (T3)."""
    rows = {source: matched for source, found in sources.items()
            if (matched := [row for row in found if row.get("worker") == branch])}
    return hashlib.sha256(json.dumps(rows, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()


def _armed_reports(root: Path, endpoint: str, branch: str) -> tuple[str, str | None]:
    """Refresh from the pinned endpoint, read every report strictly: (digest, effective hold)."""
    _armed_refresh(root, endpoint)
    sources = _armed_sources(root)
    return _armed_report_digest(sources, branch), _armed_veto(root, sources, branch)


_RED_LEDGER_LINE = re.compile(r"(\S+) (\d{4}-\d{2}-\d{2})(?: .*)?")


def _armed_red_ledger(root: Path) -> list[str]:
    """The runner's red ledger, strictly: absent is clear, unreadable or malformed refuses."""
    gitdir = _git_directory(root, "--absolute-git-dir")
    if gitdir is None:
        raise _review.GitReadError("cannot resolve the Git directory for the red ledger")
    path = gitdir / "process-red-ledger"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        raise _review.GitReadError(f"cannot read the red ledger: {exc}") from exc
    reds = []
    for line in text.splitlines():
        if not (match := _RED_LEDGER_LINE.fullmatch(line)):
            raise _review.GitReadError("malformed red ledger line")
        _dt.date.fromisoformat(match.group(2))
        reds.append(match.group(1))
    return reds


def _armed_paths_problem(root: Path) -> str | None:
    """Both train paths must be absent and unregistered (R23): nothing earlier is touched."""
    for path in (_train_worktree(root), _preboard_worktree(root)):
        if os.path.lexists(path):
            return f"{path} exists — the owner clears an earlier train checkout before an armed departure"
        fields = _worktree_fields(root, path)
        if fields is None:
            return f"cannot verify the worktree registration of {path}"
        if fields:
            return f"{path} is still registered as a worktree — the owner prunes it first"
    return None


def _armed_review_current(root: Path, review: dict, tip: str) -> bool:
    try:
        import dispatch as _dispatch  # noqa: PLC0415

        check = getattr(_dispatch, "armed_review_current", None)
        return callable(check) and check(root, review, tip) is True
    except (Exception, SystemExit):  # noqa: BLE001 — an unknown decision never authorizes
        return False


def _armed_gates(wt: Path, log, target: str) -> str:
    """Fresh process gates with B's runner verdict: green, red, git, abort or unknown."""
    import gate_invoke  # noqa: PLC0415

    argv = gate_invoke.gate_runner_argv(wt) if (wt / GATE_RUNNER_REL).is_file() else None
    if argv is None:
        return "unknown"
    argv = [*argv, "--no-cache", "--dispatch-verdict"]
    try:
        r = process_git.run_isolated(argv, cwd=str(wt), capture_output=True, text=True, timeout=3600,
                                     env={**git_environment(_GIT_ENV), _review.PUSH_TARGETS_ENV: target,
                                          "PYTHONDONTWRITEBYTECODE": "1"})
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"armed gates: launch failed — {exc}")
        return "unknown"
    for line in (r.stdout + r.stderr).splitlines()[-40:]:
        log(f"  gates: {line}")
    return {0: "green", gate_invoke.DISPATCH_RED: "red", gate_invoke.DISPATCH_GIT_RED: "git",
            gate_invoke.DISPATCH_ABORT: "abort"}.get(r.returncode, "unknown")


def _armed_staged_problem(wt: Path, staged: str) -> str | None:
    head = _git(wt, "rev-parse", "--verify", "HEAD^{commit}")
    if head.returncode or head.stdout.strip() != staged:
        return "the staged HEAD changed or cannot be read"
    return certificate.clean_tree_problem(wt)


def _armed_select(root: Path, local: str, state: dict, endpoint: str, digest: str, lines: list[_ComparisonLine],
                  log) -> tuple[str, dict | None, str]:
    """(pinned base, the one passenger or None, why). Rechecks every boarded offer against
    this tick's refreshed snapshot; refused inputs raise."""
    consumed = {_attempt_key(line.row["passenger"]["branch"], line.row["passenger"]["tip"],
                             line.row["passenger"]["review"])
                for line in lines if line.row["kind"] == "depart"}
    offers: dict[str, dict] = {}
    for line in lines:
        row = line.row
        if (row["kind"] == "boarded" and row["generation"] == state["generation"]
                and row["endpoint_digest"] == digest):
            key = _attempt_key(row["trigger"]["branch"], row["trigger"]["tip"], row["review"])
            if key not in consumed:
                offers.setdefault(key, row)
    _armed_refresh(root, endpoint)
    sources = _armed_sources(root)
    base, pinned = _armed_snapshot(root, local)
    sha = pinned.base_sha
    if _out(root, "rev-parse", "--verify", "HEAD^{commit}") != sha:
        raise ValueError(f"the integration checkout is not at origin's {local}; fast-forward it first")
    if not offers:
        return sha, None, "no unconsumed boarded offer"
    if reds := _armed_red_ledger(root):
        return sha, None, f"gate red on this clone: {', '.join(reds)}"
    import testing_config  # noqa: PLC0415

    lanes = testing_config.lane_status(root, env=git_environment(), checked=True)
    board = {c["branch"]: c for c in candidates(root, local, base, pinned=pinned, origin_reports=sources)}
    others = [(name, head) for listing in (pinned.origin, pinned.seen) for name, head in listing.items()
              if not name.startswith("train/") and name != local]
    eligible, skipped = [], []
    for row in offers.values():
        branch, tip = row["trigger"]["branch"], row["trigger"]["tip"]
        candidate = board.get(branch)
        if (candidate is None or candidate["sha"] != tip or not candidate["eligible"]
                or pinned.origin.get(branch) != tip
                or _out(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}") != tip):
            skipped.append(f"{branch}: no longer an eligible exact tip")
            continue
        history = _armed_history(root, sha, tip)
        _paths, held = _armed_holds(history, [(n, h) for n, h in others if n != branch])
        if not history.parents or held:
            skipped.append(f"{branch}: {held or 'no incoming commits'}")
            continue
        if not _armed_review_current(root, row["review"], tip):
            skipped.append(f"{branch}: its review decision is no longer current")
            continue
        if veto := _armed_veto(root, sources, branch, tip=tip, base=sha):
            skipped.append(f"{branch}: {veto}")
            continue
        if problem := _armed_clearance(root, sha, tip, row["review"], candidate):
            skipped.append(f"{branch}: no armed clearance — {problem}")
            continue
        eligible.append((candidate, row))
    for note in skipped:
        log(f"armed: {note}")
    if not eligible:
        return sha, None, "; ".join(skipped) or "nobody eligible"
    ready, reason = departure([c for c, _row in eligible], root, min_candidates=1, max_wait_hours=0,
                              lane_lines=lanes)
    if not ready:
        return sha, None, reason
    eligible.sort(key=lambda pair: (-(pair[0].get("hours_waiting") or 0), pair[0]["branch"]))
    candidate, row = eligible[0]
    passenger = {"branch": candidate["branch"], "tip": candidate["sha"], "review": row["review"],
                 "report_digest": _armed_report_digest(sources, candidate["branch"])}
    return sha, passenger, f"{candidate['branch']} departs alone at its attested tip"


def _armed_depart(root: Path, common: Path, local: str, state: dict) -> tuple[int, str]:
    """The dedicated tick of an armed train, under the caller's `_TrainLock`."""
    import merge_route  # noqa: PLC0415
    import testing_config  # noqa: PLC0415

    if local not in _ARMED_INTEGRATION:
        raise ValueError("the armed train supports only the integration names main and master")
    endpoint = _armed_origin(root)
    digest = hashlib.sha256(os.fsencode(endpoint)).hexdigest()
    if digest != state["endpoint_digest"]:
        raise ValueError("the origin endpoint changed since arming")
    if problem := _armed_repository_problem(root):
        raise ValueError(problem)
    if merge_route.process_skips(os.environ) or merge_route.process_skips(_GIT_ENV):
        raise ValueError("PROCESS_SKIP is set; an armed departure skips no check")
    if problem := certificate.clean_tree_problem(root):
        raise ValueError(f"the integration checkout is not clean: {problem}")
    head = _out(root, "rev-parse", "--verify", "HEAD^{commit}")
    committed = _committed_testing(root, head) if _comparison_sha(head) else None
    try:
        _raw, cfg = _load_train_config(root)
    except testing_config.ConfigError as exc:
        raise ValueError(str(exc)) from exc
    if committed is None or cfg is None or testing_config.parse(committed) != cfg:
        raise ValueError("an armed departure needs the committed, unchanged testing configuration")
    if not cfg["merge_suite"]:
        raise ValueError("an armed departure needs a committed merge_suite")
    if cfg["preboard"]:
        raise ValueError("configured preboard requires the manual train")
    if problem := certificate.env_problem(cfg["certificate_env"] or []):
        raise ValueError(f"{problem} — an armed departure needs an unaltered suite environment")
    import test_select  # noqa: PLC0415

    if test_select.standalone_guard(root) is None:
        raise ValueError("an armed departure needs the verified standalone pre-push guard (install_hooks.py)")
    if problem := _armed_paths_problem(root):
        raise ValueError(problem)
    path = _arm_directory(common) / COMPARISON_FILE
    lines = _read_comparison(path)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    logfile = _train_dir(root) / f"{stamp}-armed.log"

    def log(line: str) -> None:
        _append_log(logfile, line)

    sha, passenger, reason = _armed_select(root, local, state, endpoint, digest, lines, log)
    now = _dt.datetime.now(_dt.timezone.utc).isoformat()
    if passenger is None:
        _append_comparison(path, {"kind": "wait", "timestamp": now, "trigger": {"kind": "depart"},
                                  "base_sha": sha, "reason": reason, "generation": state["generation"]}, state)
        return 0, f"train armed: waiting — {reason}"
    # The attempt is recorded before staging: it consumes this session and tip.
    _append_comparison(path, {"kind": "depart", "timestamp": now, "trigger": {"kind": "depart"}, "base_sha": sha,
                              "reason": reason, "generation": state["generation"], "endpoint_digest": digest,
                              "passenger": passenger}, state)
    log(f"armed departure {stamp}: {passenger['branch']} at {passenger['tip']} on {sha}")
    try:
        return _armed_publish(root, local, cfg, state, endpoint, sha, passenger, stamp, log)
    except _ArmedRefusal as refusal:
        log(f"armed departure refused: {refusal}")
        return 1, f"train armed: departure of {passenger['branch']} refused — {refusal} (see {logfile})"
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — after the depart row every failure is exit 1
        log(f"armed departure refused: {type(exc).__name__}: {exc}")
        return 1, f"train armed: departure of {passenger['branch']} refused — {exc} (see {logfile})"


def _armed_publish(root: Path, local: str, cfg: dict, state: dict, endpoint: str, sha: str, passenger: dict,
                   stamp: str, log) -> tuple[int, str]:
    import test_select  # noqa: PLC0415

    branch, tip = passenger["branch"], passenger["tip"]
    try:
        wt, staging, merged, dropped = build_train(root, sha, [branch], f"armed-{stamp}", log,
                                                   shas={branch: tip}, armed=True)
    except _TrainPathRefusal:
        raise _ArmedRefusal("the staging path or ref is taken", 1) from None
    if merged != [branch] or dropped:
        raise _ArmedRefusal("the passenger did not merge cleanly", 1)

    def same_origin(moment: str) -> None:
        # Config active only in the staging checkout (an include, a rewrite) counts too (T3).
        try:
            here = _armed_origin(wt)
        except ValueError as exc:
            raise _ArmedRefusal(f"the staging checkout's Git config {moment}: {exc}", 1) from None
        if here != endpoint:
            raise _ArmedRefusal(f"the staging checkout resolves another origin endpoint {moment}", 1)

    same_origin("after staging")
    staged = _out(wt, "rev-parse", "--verify", "HEAD^{commit}")
    # The exact standalone installer bytes, read once here; the push runs this copy (T4.5).
    guard = test_select.standalone_guard(wt)
    if guard is None:
        raise _ArmedRefusal("the staging checkout has no verified standalone pre-push guard", 1)
    if _out(wt, "rev-list", "--parents", "-n", "1", staged).split() != [staged, sha, tip]:
        raise _ArmedRefusal("the staging merge is not one merge of the passenger onto the base", 1)
    history = _armed_history(root, sha, staged)
    incoming = _armed_history(root, sha, tip)
    if set(history.parents) != {*incoming.parents, staged}:
        raise _ArmedRefusal("the staged history is not the offered commits plus one staging merge", 1)
    paths, held = _armed_holds(history._replace(parents={c: p for c, p in history.parents.items() if c != staged}),
                               [])
    if held or paths:
        raise _ArmedRefusal(f"protected paths in the staged result ({', '.join(paths)})", 1)
    env_names = list(cfg["certificate_env"] or [])

    def checked(moment: str) -> None:
        if problem := _armed_staged_problem(wt, staged):
            raise _ArmedRefusal(f"{problem} {moment}", 1)
        if problem := certificate.env_problem(env_names):
            raise _ArmedRefusal(f"{problem} {moment}", 1)

    checked("before the preflight")
    if preflight := _preflight_command(cfg, None):
        state_, reason, _cause = _marked_verdict(root, stamp, wt, preflight, log, timeout=cfg["preflight_timeout"])
        if state_ != "green":
            raise _ArmedRefusal(f"the preflight is {state_}{' — ' + reason if reason else ''}", 1)
    checked("after the preflight")
    target = f"refs/heads/{local}"
    verdict = _armed_gates(wt, log, target)
    log(f"armed gates: {verdict}")
    if verdict != "green":
        raise _ArmedRefusal(f"the process gates are {verdict}; no retry", 1)
    checked("before the suite")
    suite = cfg["merge_suite"]
    with _hold_full(root, stamp, log):
        before = certificate.evidence_tree(wt)
        before_suffix = certificate.lane_suffix(wt)
        import receipts  # noqa: PLC0415
        if not certificate.clear_run(wt):
            raise _ArmedRefusal("cannot clear the last run's stage markers", 1)
        timeout = _timeout_from_env(SUITE_TIMEOUT_ENV, cfg.get("merge_suite_timeout") or DEFAULT_SUITE_TIMEOUT)
        suite_state, reason, _cause = _marked_verdict(root, stamp, wt, suite, log, timeout=timeout)
        log(f"armed suite: {suite_state}{' — ' + reason if reason else ''}")
        if suite_state != "green":
            raise _ArmedRefusal(f"the merge suite is {suite_state}; no retry", 1)
        if problem := certificate.noop_problem():
            raise _ArmedRefusal(f"the suite ran no recipe ({problem})", 1)
        # v2.135 I4: one first run, no retry — bound, its certificate carries the attribution
        # the hook's bound reader (old...new) asks for
        bound = ({"attribution": receipts.attribution(receipts.touched(wt, sha), base=sha)}
                 if receipts.flags(cfg)["receipt_binding"] else {})
        ok, evidence = _certify_merge(wt, suite, before, env_names, log, cfg.get("merge_scope"),
                                      before_suffix=before_suffix, **bound)
        if not ok or evidence is None:
            raise _ArmedRefusal("no full merge certificate for the staged tree — use the manual train", 1)
    checked("after the suite")
    if _out(root, "symbolic-ref", "--quiet", "HEAD") != f"refs/heads/{local}" or \
            _out(root, "rev-parse", "HEAD") != sha or certificate.clean_tree_problem(root):
        raise _ArmedRefusal("the integration checkout changed during the run", 1)
    context = {"v": 1, "home": str(root), "worktree": str(wt), "endpoint": endpoint,
               "endpoint_digest": state["endpoint_digest"], "generation": state["generation"],
               "ref": target, "old": sha, "new": staged, "attempt": f"{stamp}-{uuid.uuid4().hex}",
               "branch": branch, "tip": tip, "review": passenger["review"],
               "report_digest": passenger["report_digest"], "evidence": evidence}
    same_origin("before the push")
    with tempfile.TemporaryDirectory(prefix="train-armed-hooks-") as hooks:
        hook = Path(hooks) / "pre-push"
        hook.write_bytes(guard)
        hook.chmod(0o700)
        # The armed Git options disable HTTP redirects and replacement objects for the push too.
        r = _git(wt, *_ARMED_GIT, "-c", f"core.hooksPath={hooks}", "push", "--porcelain", "--no-follow-tags",
                 "--recurse-submodules=no", f"--force-with-lease={target}:{sha}", endpoint, f"{staged}:{target}",
                 env={MERGE_ROUTE_ENV: MERGE_ROUTE, ARMED_CONTEXT_ENV: json.dumps(context)})
    for line in (r.stdout + "\n" + r.stderr).strip().splitlines()[-40:]:
        log(f"  push: {line}")
    if r.returncode != 0:
        said = "\n".join((r.stdout.strip() + "\n" + r.stderr.strip()).strip().splitlines()[-20:])
        raise _ArmedRefusal(f"the push to {local} was rejected; the staging ref {staging} stays:\n{said}", 1)
    _record_hold_landing(root, staged, "armed", critical_hold.inspect(root, staged, sha), [branch])
    log(f"pushed {staged} as {target} to the pinned endpoint")
    if (_out(root, "symbolic-ref", "--quiet", "HEAD") != f"refs/heads/{local}"
            or _out(root, "rev-parse", "HEAD") != sha or certificate.clean_tree_problem(root)):
        return 1, (f"train armed: pushed {staged} to {local}; origin advanced, but the local integration "
                   "checkout changed during the push — no local fast-forward was attempted")
    if _git(root, "merge", "--ff-only", staged).returncode != 0:
        return 1, (f"train armed: pushed {staged} to {local}; the local fast-forward failed — "
                   f"run `git merge --ff-only {staged}` in the integration checkout")
    if _git(root, "worktree", "remove", str(wt)).returncode == 0:
        _git(root, "update-ref", "-d", f"refs/heads/{staging}", staged)
    else:
        log(f"the staging checkout {wt} stays for the owner")
    log(f"{local} fast-forwarded to {staged}")
    return 0, f"train armed: {local} → {staged[:12]} with {branch} (pushed)"


def _armed_authorize(context: dict) -> str | None:
    """The frame's last authorization for an armed push (T4.6): None authorizes.

    Runs after the frame's gates and proof check. The re-read of the same arm
    generation comes last; it is the cancellation boundary for a disarm."""
    try:
        if problem := _armed_env_problem():
            return problem
        home = Path(context["home"])
        wt = Path(context["worktree"])
        branch, tip, staged = context["branch"], context["tip"], context["new"]
        if _checkout_root(home) != home:
            return "the train home is not a checkout root"
        endpoint = _armed_origin(home)
        if endpoint != context["endpoint"] or \
                hashlib.sha256(os.fsencode(endpoint)).hexdigest() != context["endpoint_digest"]:
            return "the origin endpoint changed"
        if not _armed_review_current(home, context["review"], tip):
            return f"the review decision for {branch} at {tip} is no longer current"
        digest, veto = _armed_reports(home, endpoint, branch)
        if veto:
            return veto
        if digest != context["report_digest"]:
            return f"the reports of {branch} changed during the departure"
        if problem := _armed_staged_problem(wt, staged):
            return problem
        _, critical_blocked = _check_critical_hold(home, staged, context["old"], "armed.authorize")
        if critical_blocked:
            return "; ".join(critical_blocked)
        if refused := _umbrella_order(home, context["old"], [branch]):  # U3.5 against the pinned target
            return refused[branch]
        state = arm_state(home)
        if (state["state"] != "armed" or state.get("generation") != context["generation"]
                or state.get("endpoint_digest") != context["endpoint_digest"]):
            return f"the train is no longer armed for this attempt ({state['state']}: {state['reason']})"
    except (KeyError, TypeError, OSError, ValueError, _review.GitReadError, subprocess.SubprocessError) as exc:
        return f"cannot authorize the armed push: {exc}"
    return None


def _armed_authorize_main() -> int:
    """`train.py armed-authorize`: the frame hands its context on stdin."""
    try:
        context = json.loads(sys.stdin.read())
        if not isinstance(context, dict):
            raise ValueError("the armed context is not an object")
    except ValueError as exc:
        print(f"armed push refused: {exc}", file=sys.stderr)
        return 1
    if problem := _armed_authorize(context):
        print(f"armed push refused: {problem}", file=sys.stderr)
        return 1
    return 0


def _preboard_worktree(root: Path) -> Path:
    """The probe worktree of the preboard check, a sibling like `<root>-train`."""
    return root.parent / f"{root.name}-train{PREBOARD_SUFFIX}"


def _worktree_branch(root: Path, wt: Path) -> str | None:
    """The branch ref checked out at `wt` if git has a worktree registered there
    ("" for a detached one), else None."""
    for field in _worktree_fields(root, wt) or ():
        if field.startswith(b"branch "):
            return os.fsdecode(field.removeprefix(b"branch "))
        if field == b"detached":
            return ""
    return None


def _own_train_path(root: Path, wt: Path) -> bool:
    """An unregistered empty path or a train worktree with matching Git metadata."""
    try:
        mode = wt.lstat().st_mode
    except FileNotFoundError:
        # A missing directory can still be registered, including on an unmounted
        # volume. A probe cannot build there, and pruning could erase the entry.
        return _worktree_fields(root, wt) == []
    except OSError:
        return False
    if not stat.S_ISDIR(mode) or not (_worktree_branch(root, wt) or "").startswith("refs/heads/train/"):
        return False
    common = _git_directory(root, "--git-common-dir")
    if common is None:
        return False
    gitfile = wt / ".git"
    try:
        if not stat.S_ISREG(gitfile.lstat().st_mode):
            return False
        prefix, _, target = gitfile.read_bytes().rstrip(b"\r\n").partition(b": ")
        if prefix != b"gitdir" or not target:
            return False
        admin = (wt / os.fsdecode(target)).resolve(strict=True)
        if admin.parent != common / "worktrees" or not admin.is_dir():
            return False
        backlink = admin / "gitdir"
        if not stat.S_ISREG(backlink.lstat().st_mode):
            return False
        path = backlink.read_bytes().rstrip(b"\r\n")
        return bool(path) and (admin / os.fsdecode(path)).resolve(strict=True) == gitfile.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return False


def _foreign_train_path(wt: Path) -> None:
    print(f"train: refusing to remove non-train worktree {wt}. "
          "Move the occupant aside or resolve its Git worktree registration and retry.",
          file=sys.stderr)


def _clear_worktree(root: Path, wt: Path) -> bool:
    """Ask Git to remove an owned worktree. Leave the path alone on failure."""
    if not _own_train_path(root, wt):
        _foreign_train_path(wt)
        return False
    try:
        wt.lstat()
    except FileNotFoundError:
        return True
    except OSError as exc:
        print(f"train: cannot inspect worktree {wt}: {exc}", file=sys.stderr)
        return False
    result = _git(root, "worktree", "remove", "--force", str(wt))
    if result.returncode != 0:
        print(f"train: cannot clear worktree {wt}: {result.stderr.strip()}", file=sys.stderr)
        return False
    return True


def pre_board(root: Path, base: str, aboard: list[str], stamp: str, cmd: str, timeout: float | None,
              log, preflight: str | None = None, preflight_timeout: float | None = None,
              checks: dict | None = None, shas: dict[str, str] | None = None,
              load: dict | None = None, notes: list | None = None) -> tuple[list[str], dict]:
    """The preboard check (#386): `cmd`, a check of seconds, on base+candidate before the
    candidate boards — `(still aboard, checks)`, a new list in boarding order. The probe
    trees are `build_train`'s, in `<root>-train-preboard` on `train/<stamp>-preboard`: the
    train's own merge, plans settled. The base first: red or not judgeable there, nobody
    is checked (a broken host, a red main — never a candidate's fault). A candidate red on
    base+it runs once more on a rebuilt tree; red twice, it is reported blocked and stays
    off this train. Not judgeable (undefined, past `timeout`, a conflict, a tree that
    cannot be built, a run that aborted — v2.95) boards, and says so: the full suite
    still judges it (AC-2).
    Before anybody is reported, the base is checked once more and the host by `preflight`
    on the base's tree (refute v2.89: a broken part of the host the base never exercised,
    or a host that broke mid-check, blocked candidates before the preflight ran) — the
    base no longer green: nobody dropped; the preflight red: `EnvironmentRed`, nobody
    blamed. `shas`: the SHAs the candidates boarded with, merged as `build_train`
    merges them (#391).
    `load` (v2.119 T, #501): `{"suite", "signatures", "wait", "backstop", "held"}` from the
    run. A probe red under host load says nothing about the candidate: with a merge suite
    set it boards unchecked (#386), unless its range is quiet (`judge` skips the suite
    there, code review r2); without one (`judge` would merge it untested, round 2 A2) it waits, runs once more quietly — only green boards, red below LOAD_AGAIN (or with
    the backstop active) is red as today, any other state leaves it off this train without
    a report (`checks["load"]`, a `stopped` load line through `held`), also when the base
    recheck turns red (code review r1)."""
    wt = _preboard_worktree(root)
    probe_stamp = f"{stamp}{PREBOARD_SUFFIX}"
    checks = {} if checks is None else checks  # the caller's: it reaches the row on any exit
    checks.update(checked=0, dropped=[], unchecked=0, reason=None)
    if not _clear_worktree(root, wt):  # a killed run's probe tree first: its branch is checked out there
        raise _TrainPathRefusal(2)
    _git(root, "worktree", "prune")
    # probe branches a killed run left (its `finally` never ran)
    stale = (_out(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/train/") or "").split()
    for old_branch in stale:
        if old_branch.endswith(PREBOARD_SUFFIX):
            _git(root, "branch", "-D", old_branch)

    pobs: dict = {}
    load = load or {}

    def load_red(quiet: bool) -> flakes.LoadVerdict | None:
        """The last probe's load verdict when it was red under load, else None."""
        if "samples" not in pobs:
            return None
        v = flakes.classify_load(pobs["scan"], pobs["samples"], pobs["cpus"],
                                 [("preboard", pobs["start"], pobs["end"])], pobs["remote"], pobs["killed"],
                                 loaded=flakes.LOAD_AGAIN if quiet else flakes.LOAD_LOADED, marked=False)
        log(f"preboard: {flakes.load_line(v)}")
        return v if v.load else None

    def suite_skips() -> bool:
        """The probe tree's range is quiet: `judge` skips the merge suite for it, so the
        suite would not judge an unchecked candidate (code review r2, refute A1). Every
        doubt is code: the suite judges."""
        try:
            import quiet as _quiet  # noqa: PLC0415
            paths = _review.paths_in_flight(wt, base=base, no_renames=True)
            return bool(paths) and _quiet.is_quiet(_quiet.classify(wt, paths))
        except Exception:  # noqa: BLE001
            return False

    def probe(subset: list[str], *, fresh_tree: bool = False) -> str:
        """green, red, undefined — or "conflict", "not built", "aborted": not judged. A
        probe that aborted (its marker, v2.95) is not repeated: it boards unchecked."""
        try:
            built, _br, merged, _dropped = build_train(
                root, base, subset, probe_stamp, log, worktree=wt, shas=shas,
                **({"fresh_tree": True} if fresh_tree else {}))
        except (DiskFull, _TrainPathRefusal):
            raise  # an environment refusal stops the train before boarding
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — `_git(check=True)` exits
            # a probe that cannot be built checks nothing, and never aborts the train
            log(f"preboard: probe tree not built — {type(exc).__name__}: {exc}")
            return "not built"
        if any(b not in merged for b in subset):
            return "conflict"  # boards: the train's own build drops it as before
        pobs.clear()
        return _marked_sh(root, stamp, built, cmd, log, timeout, timeout_state="undefined", observe=pobs,
                          signatures=list(load.get("signatures") or []))[0]

    failure = None
    try:
        log(f"preboard `{cmd}` on the base")
        state = probe([])
        if state == "red" and (v := load_red(False)) is not None:
            state = f"undefined (environment: load, peak {v.peak:.1f}/CPU)"  # nothing tells: all unchecked
        if state != "green":
            checks.update(unchecked=len(aboard), reason=f"preboard on the base: {state}")
            log(f"{checks['reason']} — not pre-checked")
            print(f"train: {checks['reason']} — not pre-checked", file=sys.stderr)
            return list(aboard), checks
        kept: list[str] = []
        unjudged: list[str] = []
        for b in aboard:
            log(f"preboard `{cmd}` on base+{b}")
            state = probe([b])
            v = load_red(False) if state == "red" else None
            if v is not None and load.get("suite") and not suite_skips():
                state = f"undefined (environment: load, peak {v.peak:.1f}/CPU — the merge suite judges it)"
            elif v is not None:
                load["wait"](v, "preboard")
                log(f"preboard red under load with {b} — once more, quietly, on a rebuilt tree")
                state = probe([b], fresh_tree=True)
                quiet = load_red(True) if state == "red" else None
                measured = state == "red" and (quiet is None or load["backstop"]())
                if state != "green" and not measured:
                    # only a green quiet repeat boards: nothing else judges it (code review r1)
                    checks.setdefault("load", []).append(b)
                    load.get("held", lambda *_a: None)(quiet or v, b)
                    log(f"preboard red under load with {b}, its quiet repeat {state} — not boarded, nobody "
                        "blamed; it rides the next train")
                    print(f"train: {b} did not board — its preboard check was red under host load and its quiet "
                          f"repeat {state}; nobody is blamed, it rides the next train", file=sys.stderr)
                    continue
            elif state == "red":
                log(f"preboard red with {b} — once more on a rebuilt tree")
                state = probe([b], fresh_tree=True)
            if state == "red":
                checks["dropped"].append(b)
                log(f"preboard red twice with {b} — held back, reported once base and host are confirmed")
                continue
            kept.append(b)
            if state == "green":
                checks["checked"] += 1
                continue
            checks["unchecked"] += 1
            unjudged.append(f"{b}: {state}")
            log(f"preboard {b}: not pre-checked — {state}")
            print(f"train: {b}: not pre-checked — {state}", file=sys.stderr)
        checks["reason"] = "; ".join(unjudged) or None
        if checks["dropped"]:
            again = probe([])  # the base once more: a host or a check that turned red mid-way
            if again != "green":
                checks["reason"] = f"preboard on the base turned {again} — not pre-checked"
                log(checks["reason"])
                print(f"train: {checks['reason']}; nobody held back", file=sys.stderr)
                checks["unchecked"] += len(checks["dropped"])
                checks["dropped"] = []
                held = checks.get("load") or []
                return [b for b in aboard if b not in held], checks  # a load hold stays off (code review r1)
            if preflight:
                # a preflight red on ENOSPC is the disk's, not the environment's (DeepSeek F4)
                _halt_if_disk_full(wt, log)
                started = time.monotonic()
                state = _sh(wt, preflight, log, preflight_timeout)
                checks["preflight_s"] = time.monotonic() - started  # the caller books it as preflight
                if state != "green":
                    # the host cannot run what the candidates' check needs: nobody's fault
                    raise EnvironmentRed(f"the preflight `{preflight}` is red")
    except BaseException as exc:
        failure = exc
        raise
    finally:
        if not isinstance(failure, _TrainPathRefusal):
            if _clear_worktree(root, wt):
                _git(root, "worktree", "prune")
                _git(root, "branch", "-D", f"train/{probe_stamp}")
            elif failure is None:
                raise _TrainPathRefusal(2)
    for b in checks["dropped"]:
        print(f"train: {b} did not board — the preboard check `{cmd}` is red on {base}+{b} twice; "
              "its worker owes a fix (report: blocked)", file=sys.stderr)
        note = f"{_tower.TRAIN_DROP_NOTE} {stamp}: preboard red — {cmd}"
        receipt = (root, b, (shas or {}).get(b), "preboard-red", stamp, [cmd])
        if notes is None:
            _drop_receipt(*receipt, report=_write(root, "blocked", note, b))
        else:  # the run writes it after its final report check (v2.128 O, code review r2); the
            # U1.4 receipt too — a repair started mid-run would change that snapshot as well
            notes.append((b, note, receipt))
    return kept, checks


def _stay(root: Path, said: str, behind: list[str]) -> None:
    """A run that does not depart (#399): what it says and who stays behind, and why —
    printed, and written over `last-hold.txt`, never appended: a polled `run` floods
    no log. A lost file costs the record, never the run."""
    print(said)
    for line in behind:
        print(line)
    now = _dt.datetime.now().isoformat(timespec="seconds")
    try:
        (_train_dir(root) / LAST_HOLD_FILE).write_text(
            "".join(f"{line}\n" for line in [f"{now} {said}", *behind]), encoding="utf-8")
    except OSError:
        pass


DEFAULT_SUITE_TIMEOUT = 3600.0
DEFAULT_DEPLOY_TIMEOUT = 1800.0
SUITE_TIMEOUT_ENV = "PROCESS_TRAIN_SUITE_TIMEOUT"
DEPLOY_TIMEOUT_ENV = "PROCESS_TRAIN_DEPLOY_TIMEOUT"


def _timeout_from_env(env_name: str, default: float) -> float:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def run(root: Path, *, suite: str | None, deploy: str | None, push: bool, min_candidates: int,
        max_wait_hours: float, force: bool, keep_branches: bool, dry_run: bool,
        retry: str | None = None, preflight: str | None = None,
        certificate_env: list[str] | None = None, preflight_timeout: float | None = None,
        merge_scope: list[str] | None = None, suite_note: str | None = None,
        red_ids: list[dict] | None = None, preboard: str | None = None,
        preboard_timeout: float | None = None,
        suite_timeout: float | None = None, deploy_timeout: float | None = None,
        test_workers: int | None = None, timeout_signatures: list[str] | None = None,
        config_check: bool = False, cfg_sha: str | None = None, cfg: dict | None = None,
        shadow_raw: dict | None = None, frontend_lane: bool = False) -> int:
    if frontend_lane and any((suite is not None, deploy is not None, retry is not None, preboard is not None)):
        print("train: frontend lane does not take a suite, deploy, retry or preboard override", file=sys.stderr)
        return 2
    if _refuse_git_overrides():
        return 2
    # v2.120 I-4: a selection reaches a suite only as the train passes it for that run
    os.environ.pop(flakes.SELECT_ENV, None)
    local = local_integration(root)
    if local is None:
        print("train: no local main/master branch", file=sys.stderr)
        return 2
    head = _out(root, "rev-parse", "--abbrev-ref", "HEAD")
    if head != local:
        print(f"train: run from the root worktree on {local} (currently {head})", file=sys.stderr)
        return 2
    if _out(root, "status", "--porcelain"):
        print("train: the root worktree is not clean — commit or stash first", file=sys.stderr)
        return 2
    if refusal := _train_location(root):
        print(f"train: {refusal}", file=sys.stderr)
        return 2
    if (root / GATE_RUNNER_REL).is_file() and gate_runner_argv(root) is None:
        # "not runnable" is a tooling finding, not "main is red" — surface it
        # before any worktree or base check is paid for
        print(f"train: gate runner not runnable — {not_runnable_reason(root)}", file=sys.stderr)
        return 2
    started = time.monotonic()
    options = {"frontend_lane": True} if frontend_lane else {}
    p = plan(root, min_candidates=min_candidates, max_wait_hours=max_wait_hours, **options)
    planned = time.monotonic() - started  # a departing run logs it as `plan`, the others print it
    aboard = [c["branch"] for c in p["candidates"] if c["eligible"]]
    behind = left_behind(p)
    adaptive = p.get("adaptive")
    if not aboard:
        _stay(root, f"train: {p['why']} — nothing to do (planning took {planned:.1f} s)", behind)
        return 0
    if not p["ready"] and not force:
        _stay(root, f"train: holding — {p['why']} (--force departs now; planning took {planned:.1f} s)", behind)
        return 0
    if frontend_lane:
        import testing_config  # noqa: PLC0415

        suite = next(c["frontend_suite"] for c in p["candidates"] if c["eligible"])
        base_cfg = testing_config.config_at(root, p["base_sha"])
        if not base_cfg or "frontend_lane" not in base_cfg:
            print("train: cannot read the frontend lane's pinned base config", file=sys.stderr)
            return 2
        preflight = _preflight_command(base_cfg, preflight)
        preflight_timeout = base_cfg["preflight_timeout"]
        suite_timeout = base_cfg.get("merge_suite_timeout")
        test_workers = base_cfg.get("test_workers")
        timeout_signatures = base_cfg.get("timeout_signatures")
    if config_check:
        # #506: before the departure line, the dry-run exit and the lock — nothing boards
        base_sha = p.get("base_sha") or p["base"]
        ours = cfg_sha or "HEAD"
        keys, note = _config_drift(root, ours, base_sha)
        if keys:
            print(f"train: the train checkout's testing config differs from {p['base']}'s "
                  f"({', '.join(keys)}) — {_drift_reason(keys)}; fast-forward the checkout "
                  f"(`git merge --ff-only {p['base']}`) or push its commits first; nothing boarded",
                  file=sys.stderr)
            return 2
        if note:
            print(f"train: {note}", file=sys.stderr)
        lag = _out(root, "rev-list", "--count", f"{ours}..{base_sha}") or "0"
        if lag.isdigit() and int(lag) > 0:
            print(f"train: the train checkout is {lag} commit(s) behind {p['base']}: its Makefile, "
                  "`--retry` and `--deploy` are older than the tree it merges", file=sys.stderr)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M")
    swapped = _origin_tip_lines(p)

    def announce() -> None:
        print(f"train {stamp}: departing with {', '.join(aboard)} ({p['why']})")
        for line in swapped + behind:
            print(line)
        if not suite:
            print("train: no --suite — only the process gates run; the batch merges without "
                  "its full suite (docs/process/train.md)", file=sys.stderr)
        if suite_note:
            print(f"train: {suite_note}", file=sys.stderr)

    if dry_run:
        _train_dir(root)  # preserve the preview's bookkeeping directory
        announce()
        print("train: dry run — no merge, no suite")
        return 0
    phases: dict[str, float] = {"plan": planned}
    outcome: dict = {}
    stages: dict[str, dict] = {}
    measure: dict = {}  # the red path's rounds (v2.88): filled by _run_batch, ended here too
    if not frontend_lane and shadow_raw is not None and "select_shadow" in shadow_raw:
        with contextlib.suppress(Exception):
            measure["shadow"] = {"departure_id": uuid.uuid4().hex, "raw": shadow_raw,
                                 "left": SHADOW_CAPTURE_BUDGET_S, "notes": []}
    rc = 1
    result = "red"
    eff_suite_timeout = _timeout_from_env(SUITE_TIMEOUT_ENV, suite_timeout if suite_timeout is not None else DEFAULT_SUITE_TIMEOUT)
    eff_deploy_timeout = _timeout_from_env(DEPLOY_TIMEOUT_ENV, deploy_timeout if deploy_timeout is not None else DEFAULT_DEPLOY_TIMEOUT)
    # P4.3 (v2.105 M4): exclusive run lock prevents concurrent `train run` races on
    # `<root>-train` — never held on read-only `plan` or `--dry-run`, exits 75 without
    # touching worktrees or writing a phase history row.
    train_lock = _TrainLock(root)
    try:
        train_lock.__enter__()
    except _TrainBusy as busy:
        print(f"train: {busy} — another train run is active; exiting 75 without touching worktrees",
              file=sys.stderr)
        return 75
    outcome["started"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    if adaptive:
        outcome["adaptive"] = adaptive
    ready = False
    try:
        if config_check and cfg_sha and _out(root, "rev-parse", "HEAD") != cfg_sha:
            # Refute r2-1: compare with the commit whose config the train loaded.
            print("train: the checkout moved while the train planned (another train or a fast-forward) — "
                  "run it again; nothing boarded", file=sys.stderr)
            return 2
        if adaptive and _adaptive_history(root) != adaptive.get("history"):
            # U7.1: another run recorded k or overflow after this plan read them
            print("train: the adaptive history changed while the train planned (another train ran) — "
                  "run it again; nothing boarded", file=sys.stderr)
            return 2
        paths = [_train_worktree(root)]
        if preboard:
            paths.append(_preboard_worktree(root))
        # Check both occupants before changing either. Git must clear an old tree
        # before the first batch, even when a later rebuild can reuse its own tree.
        for path in paths:
            if not _own_train_path(root, path):
                _foreign_train_path(path)
                return 2
        for path in paths:
            if not _clear_worktree(root, path):
                return 2
        logfile = _train_dir(root) / f"{stamp}.log"
        announce()
        ready = True
    finally:
        if not ready:
            train_lock.__exit__(None, None, None)
    prev_sigterm = None
    in_main_thread = threading.current_thread() is threading.main_thread()
    if in_main_thread and hasattr(signal, "SIGTERM"):
        def _on_sigterm(_signum, _frame):
            raise SystemExit(143)
        try:
            prev_sigterm = signal.signal(signal.SIGTERM, _on_sigterm)
        except (ValueError, OSError):
            prev_sigterm = None
    try:
        # the deliberate exception stays on the run's record, beside what it ran; and who
        # stays behind, and why (#399), before the first build
        if record := ([suite_note] if suite_note else []) + swapped + behind:
            _append_log(logfile, *record)
        rc = _run_batch(root, local, p, aboard, stamp, logfile, suite=suite, deploy=deploy, push=push,
                        keep_branches=keep_branches, retry=retry, preflight=preflight, phases=phases,
                        certificate_env=certificate_env or [], preflight_timeout=preflight_timeout,
                        outcome=outcome, stages=stages, merge_scope=merge_scope, measure=measure,
                        red_ids=red_ids, preboard=preboard, preboard_timeout=preboard_timeout,
                        suite_timeout=eff_suite_timeout, deploy_timeout=eff_deploy_timeout,
                        test_workers=test_workers, timeout_signatures=timeout_signatures,
                        config_sha=cfg_sha if config_check else None, cfg=cfg, **options)
        # a result the batch names itself (preboard: nobody left to build) stands
        result = outcome.get("result") or ("green" if rc == 0 else "red")
        return rc
    except _TrainPathRefusal as refusal:
        result = None
        return refusal.code
    except LaneHeld as busy:
        # before the general branch: its own red path, as a suite abort's
        result = "environment"
        _end_round(measure, "lane-held")
        print(f"train: {busy} — another run holds it; nothing ran, nobody is blamed, nothing merged "
              f"(see {logfile})", file=sys.stderr)
        _cleanup(root, stamp)
        return rc
    except DiskFull as full:
        # before the general branch: its own red path, and the disk it halted on (v2.98 B1)
        result = "environment"
        _end_round(measure, "disk-full")
        if measure.get("rounds"):
            measure["rounds"][-1]["disk_full"] = str(full)
        print(f"train: {full} — a disk the train writes to has less room than its floor "
              f"({process_git.DISK_FLOOR_ENV}); nobody is blamed, nothing merged. "
              f"{full.hint or f'Free it (`{process_git.CLEANUP_CMD}`)'} — then the next run departs "
              f"(see {logfile})", file=sys.stderr)
        _cleanup(root, stamp)
        return rc
    except LoadRed as loaded:
        # before the general branch: its own red path (v2.119 T) — nobody aboard is blamed
        result = "environment"
        _end_round(measure, "load-stop")
        print(f"train: {loaded} (see {logfile})", file=sys.stderr)
        _cleanup(root, stamp)
        return rc
    except SuiteAborted as aborted:
        # before the general branch: its own red path, never overwritten as "environment"
        result = "environment"
        _end_round(measure, "suite-aborted")
        print(f"train: {aborted} — no finding about a passenger; nobody is blamed, nothing merged "
              f"(see {logfile})", file=sys.stderr)
        _cleanup(root, stamp)
        return rc
    except EnvironmentRed as env_red:
        result = "environment"
        _end_round(measure, "environment")
        print(f"train: {env_red} — the environment cannot run the suite; "
              f"nobody is blamed, nothing merged, no retry (see {logfile})", file=sys.stderr)
        _cleanup(root, stamp)
        return rc
    except BaseException:
        _end_round(measure, "aborted")
        if _cleanup(root, stamp):
            print(f"train: aborted — staging worktree and branch train/{stamp} cleaned up; log: {logfile}",
                  file=sys.stderr)
        raise
    finally:
        if prev_sigterm is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(signal.SIGTERM, prev_sigterm)
        try:
            _clear_aborts(root, stamp)
            if result is not None:
                _record_phases(root, stamp, phases, result, aboard, lambda line: _append_log(logfile, line),
                               outcome, stages, measure)
        finally:
            train_lock.__exit__(None, None, None)
        if result is not None and not frontend_lane:
            with contextlib.suppress(Exception):
                _shadow_flush(root, stamp, measure, lambda line: _append_log(logfile, line))


def _selection_route(root: Path, wt: Path, *, push: bool, frontend_lane: bool) -> bool:
    """The ordinary train pushes from its staging checkout through the installed guard."""
    if not push or frontend_lane or wt != _train_worktree(root):
        return False
    import merge_route  # noqa: PLC0415
    import test_select  # noqa: PLC0415

    return not (merge_route.process_skips(_GIT_ENV) or merge_route.process_skips(os.environ)) \
        and test_select.selection_guard(wt)


def _run_batch(root: Path, *args, **kwargs) -> int:
    """`_run_batch_body`, and the preboard's drop notes after it, on every way out: the
    train's own `blocked` written mid-run would change the report snapshot an origin
    passenger's recheck compares, and abort every batch (v2.128 O, code review r2)."""
    notes: list[tuple] = []  # (worker, note[, drop receipt])
    try:
        return _run_batch_body(root, *args, preboard_notes=notes, **kwargs)
    finally:
        for worker, note, *receipt in notes:
            written = _write(root, "blocked", note, worker)
            if receipt:
                _drop_receipt(*receipt[0], report=written)


def _run_batch_body(root: Path, local: str, p: dict, aboard: list[str], stamp: str, logfile: Path, *,
               suite: str | None, deploy: str | None, push: bool, keep_branches: bool,
               retry: str | None = None, preflight: str | None = None,
               phases: dict[str, float] | None = None, certificate_env: list[str] | None = None,
               preflight_timeout: float | None = None, outcome: dict | None = None,
               stages: dict | None = None, merge_scope: list[str] | None = None,
               measure: dict | None = None, red_ids: list[dict] | None = None,
               preboard: str | None = None, preboard_timeout: float | None = None,
               suite_timeout: float | None = None, deploy_timeout: float | None = None,
               test_workers: int | None = None, timeout_signatures: list[str] | None = None,
               config_sha: str | None = None, cfg: dict | None = None, frontend_lane: bool = False,
               preboard_notes: list | None = None) -> int:
    def log(line: str) -> None:
        _append_log(logfile, line)

    _DISK_NOTES.clear()  # a note and a disk's warning are said once per run (#446)
    phases = {} if phases is None else phases
    stages = {} if stages is None else stages
    stage_seen: set[tuple[str, int, int]] = set()
    searching = ""  # "retry" or "bisect": a judged tree's time counts there
    # the red path's runs per kind and round (v2.88, #378) — counted, never steering
    measure = {} if measure is None else measure
    rounds: list[dict] = measure.setdefault("rounds", [])
    run_now: dict[str, float] | None = None  # the run being counted: its suite and preflight seconds
    run_lanes: set[str] = set()
    red_cache: dict = {}  # the base's blobs, read once across rounds

    def timed(phase: str, fn, *args):
        started = time.monotonic()
        try:
            return fn(*args)
        finally:
            spent = time.monotonic() - started
            name = searching if searching and phase in ("gates", "suite") else phase
            phases[name] = phases.get(name, 0.0) + spent
            if run_now is not None and phase in ("suite", "retry", "preflight"):
                key = "preflight" if phase == "preflight" else "suite"
                run_now[key] += spent

    @contextlib.contextmanager
    def counted(kind: str):
        """One run of the red path of the current round: build and gates apart from the
        suite (a partial run saves only the suite); the preflight counts in neither."""
        nonlocal run_now
        run_now = {"suite": 0.0, "preflight": 0.0}
        run_lanes.clear()
        started = time.monotonic()
        try:
            yield
        finally:
            wall = time.monotonic() - started
            if rounds:
                entry = rounds[-1]["runs"].setdefault(kind, {"n": 0, "build_gates_s": 0.0, "suite_s": 0.0})
                entry["n"] += 1
                entry["suite_s"] += run_now["suite"]
                entry["build_gates_s"] += max(0.0, wall - run_now["suite"] - run_now["preflight"])
                lanes = entry.setdefault("lanes", {})
                for lane in sorted(run_lanes) or ["no-summary"]:
                    lanes[lane] = lanes.get(lane, 0) + 1
            run_now = None

    preflight_done = not preflight

    suite_before: dict[Path, str | None] = {}  # the tree each suite run started from
    # the narrowed re-run (#490): per worktree the last suite run's attempt, its sidecar
    # folder, its lane suffix before the run (refute 4) and its kept lane lines
    suite_heal: dict[Path, dict] = {}
    narrowing = bool(flakes.narrow_units(red_ids or []))
    # v2.135 I4 / U7.2: the receipt binding and the touched-test rule, both off by default
    import receipts  # noqa: PLC0415
    armed = receipts.flags(cfg)
    binding, never_heal = armed["receipt_binding"], armed["touched_never_heal"]

    def _line(wt: Path) -> str:
        """The memo key's binding suffix (`hp=…`); "" unbound."""
        return receipts.line_suffix(binding)
    tainted: set[str] = set()  # evidence trees a suite run of this invocation saw red
    # the committed tree (HEAD^{tree}) of each worktree's last suite run, and every committed
    # tree a run of this invocation saw red — dirty start or not (review B4-r2 #3)
    suite_head: dict[Path, str] = {}
    red_heads: set[str] = set()
    gate_red: set[str] = set()  # heads whose gates this invocation saw red
    repeated_trees: set[str] = set()  # B4-r3 #4: trees whose suite run was repeated (abort, plugin)

    def _receipt(wt: Path, retried=(), rootkeys=None):
        """The one writer decision: None — not bound (the base); False — no reusable green;
        else the attribution the receipt carries (same atomic write). A tree this invocation
        saw red is reusable only through the narrowed heal of named, untouched ids."""
        if not binding:
            return None
        tree, head_tree = suite_before.get(wt), suite_head.get(wt)
        if tree is None or not head_tree or ((tree in tainted or head_tree in red_heads) and not retried):
            return False
        if tree in repeated_trees or head_tree in repeated_trees:
            return False  # B4-r3 #4: a repeated run's first failures are not all known
        att = receipts.attribution(receipts.touched(wt, base), retried, base=base, root=wt, rootkeys=rootkeys)
        return False if att is None else att

    def _touched_red(wt: Path | None) -> list[str]:
        """U7.2 (`train.touched_never_heal`): the known touched ids of `wt`'s last suite run,
        read before any path retries that red — only from the sidecars this attempt wrote
        (the finished sessions of a partial set too; review B4-r3 #5: never a `lastfailed`,
        which an earlier run may have left); [] when unarmed or none is known (unknown ids
        follow the base decision, and no receipt)."""
        if not never_heal or wt is None or wt not in suite_started:
            return []
        started = suite_started[wt][0]
        ids: list[str] = []
        rootkeys: dict = {}
        h = suite_heal.get(wt) or {}
        if h.get("folder") is not None:
            known = flakes.failed_ids(h["folder"], h["attempt"], started)
            if known:
                ids += known[0]
                for i, keys in known[1].items():
                    rootkeys[i] = (*rootkeys.get(i, ()), *keys)
        if not ids:
            return []
        return receipts.classify(list(dict.fromkeys(ids)), receipts.touched(wt, base), wt, rootkeys)[0]

    def _reader(wt: Path, bare: bool) -> dict | None:
        """The reader's range: base...tree; the bare base is the empty range."""
        if not binding:
            return None
        return receipts.reader_of(frozenset() if bare else receipts.touched(wt, base))

    def _gates_of(wt: Path, target: str | None) -> bool:
        """The process gates; bound, a head that went red here never writes a gate stamp."""
        head = _out(wt, "rev-parse", "HEAD") if binding else ""
        green = _run_gates(wt, log, target, no_cache=bool(head) and head in gate_red)
        if not green and head:
            gate_red.add(head)
        return green
    suite_started: dict[Path, tuple[float, bool]] = {}  # each suite run's start, and a clean clear_run
    last_abort = ""  # the reason of the last suite run that aborted (its marker's first line)
    abort_causes: list[str | None] = []  # the cause of every aborted suite run, in order (#490)
    # the load rule (v2.119 T, #501): the last suite run's observation — reset at every attempt
    # and suite run, empty after an abort (an abort measures nothing) —, the train's load
    # budget, and the fields a quiet re-run certifies with
    signatures = list(timeout_signatures or [])
    obs: dict = {}
    load_left = [LOAD_WAIT_S]
    load_ctx: dict | None = None
    load_greens: dict[str, dict] = {}  # a green_here key a quiet re-run saw green: its context
    hit_ctx: dict | None = None        # the context of this round's green_here hit
    heal_v: flakes.LoadVerdict | None = None  # the last narrowed re-run's verdict, before its markers go back
    backstop_said: list[bool] = [False]

    def _first_log(wt: Path) -> tuple[str | None, str | None]:
        try:
            text = logfile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        return certificate.store_log(wt, f"train-{stamp}", text)

    def _ctx_fields(wt: Path) -> dict:
        """The certificate fields of a green under a quiet re-run: never a plain green."""
        if load_ctx is None:
            return {}
        first_log, log_error = _first_log(wt)
        return {"retried": list(load_ctx["retried"]) or ["suite"], "reason": "load", "load": dict(load_ctx["load"]),
                "first_log": first_log, "first_log_error": log_error}

    def _ctx(v: flakes.LoadVerdict, retried_ids: list[str]) -> dict:
        return {"retried": list(retried_ids) or ["suite"],
                "load": {"peak": round(v.peak or 0.0, 2), "mean": round(v.mean or 0.0, 2), "cpus": v.cpus},
                "verdict": v}

    def _red_stages(wt: Path) -> list[str]:
        """The stages the load-red run left red or without a fresh marker — read before
        `--retry` rewrites them (B4.3, F4); `["suite"]` when none can be named."""
        markers = certificate.stage_markers(wt) or {}
        since = suite_started.get(wt, (0.0, False))[0] - certificate.FRESH_SLACK_S
        names = certificate.run_stages(wt) or []
        return [f"stage:{n}" for n in names
                if n not in markers or markers[n][3] < since or markers[n][2] != 0] or ["suite"]

    def _load_after_red(kind: str, *, quiet: bool) -> flakes.LoadVerdict | None:
        """The load verdict of the suite run that just went red (Neon B2: every red suite
        run passes here). None when the red is not the suite's or nothing was observed.
        `quiet`: the run was a quiet re-run, judged against LOAD_AGAIN."""
        if red_in != "suite" or "samples" not in obs:
            return None
        wt = obs["wt"]
        markers = certificate.stage_markers(wt) or {}
        fresh = {n: m for n, m in markers.items() if m[3] >= obs["start"] - certificate.FRESH_SLACK_S}
        red = [(n, m[0], m[1]) for n, m in fresh.items() if m[2] != 0]
        v = flakes.classify_load(obs["scan"], obs["samples"], obs["cpus"],
                                 red or [(IMPLICIT_STAGE, obs["start"], obs["end"])], obs["remote"], obs["killed"],
                                 loaded=flakes.LOAD_AGAIN if quiet else flakes.LOAD_LOADED, marked=bool(fresh))
        log(f"{kind}: {flakes.load_line(v)}")
        if v.peak is not None:
            for name in v.stages:
                if name in stages:
                    stages[name]["load"] = {"peak": round(v.peak, 2), "mean": round(v.mean or 0.0, 2), "cpus": v.cpus,
                                            "samples": len(obs["samples"])}
                    if v.load:
                        stages[name]["environment"] = "load"
        return v

    def _backstop() -> bool:
        """A passenger SHA stopped LOAD_STOPS trains in a row for load: this train measures
        whatever the load (refute 4, Neon B3)."""
        if backstop_said[0]:
            return True  # once active, for the whole train: its own load lines never reset it
        hit = [b for b in aboard if flakes.load_stops(root, shas.get(b, b)) >= flakes.LOAD_STOPS]
        if hit:
            backstop_said[0] = True
            line = (f"load backstop: {', '.join(hit)} stopped {flakes.LOAD_STOPS} trains in a row for host load "
                    "— this train measures whatever the load")
            log(line)
            print(f"train: {line}", file=sys.stderr)
        return bool(hit)

    def _load_note(v: flakes.LoadVerdict, kind: str, outcome: str, **extra) -> None:
        if rounds:
            rounds[-1].setdefault("load", []).append(
                {"kind": kind, "peak": round(v.peak or 0.0, 2), "mean": round(v.mean or 0.0, 2), "cpus": v.cpus,
                 "outcome": outcome, **extra})

    def _load_ledger(v: flakes.LoadVerdict, outcome: str, members: list[str] | None = None) -> None:
        """One `environment` line per train-level load outcome; best effort, but said.
        `members`: the branches it names (a preboard hold names its candidate only)."""
        board = sorted(shas.get(b, b) for b in (aboard if members is None else members))
        entry = {"event": "environment", "cause": "load", "run": "train", "stamp": stamp,
                 "board": hashlib.sha256(" ".join([base, *board]).encode()).hexdigest()[:16], "shas": board,
                 "peak": round(v.peak or 0.0, 2), "mean": round(v.mean or 0.0, 2), "cpus": v.cpus,
                 "stages": list(v.stages), "outcome": outcome}
        if not flakes.record(root, [entry]):
            line = "the flake ledger cannot be written — the load backstop cannot count"
            log(line)
            print(f"train: {line}", file=sys.stderr)

    def _load_stop(v: flakes.LoadVerdict, why: str) -> None:
        _load_note(v, "stop", "stopped")
        _load_ledger(v, "stopped")
        raise LoadRed(f"environment: load (peak {v.peak or 0.0:.1f}/CPU, mean {v.mean or 0.0:.1f}/CPU) — {why}; "
                      "nobody is blamed, nothing merged; the candidates ride the next train (free the host, or "
                      "route the heavy stages to a remote lane)")

    def _load_wait(v: flakes.LoadVerdict, kind: str) -> None:
        """Wait for the load before the one quiet re-run; `LoadRed` when the train's load
        budget runs out, unless the backstop is active."""
        left = max(0.0, load_left[0])
        line = (f"{kind}: {flakes.load_line(v)} — waiting for the load to fall below the CPUs, then once more, "
                f"quietly ({left:.0f} s of the train's load budget left)")
        log(line)
        print(f"train: {line}", file=sys.stderr)

        def progress(waited: float, load: float, cpus: int) -> None:
            said = f"still waiting for the load: {load:.1f} on {cpus} CPUs after {waited:.0f} s"
            log(said)
            print(f"train: {said}", file=sys.stderr)
        waited, ended = wait_for_load(log, budget=left, progress=progress)
        load_left[0] = left - waited
        phases["load_wait"] = phases.get("load_wait", 0.0) + waited
        _load_note(v, kind, "waited", wait_s=round(waited, 1), ended=ended)
        if ended == "budget":
            if _backstop():
                log(f"the load stayed up for {waited:.0f} s — the backstop is active: the quiet re-run starts anyway")
                return
            _load_stop(v, f"the host stayed loaded for {waited:.0f} s")
        elif ended == "unread":
            log("the load cannot be read — the quiet re-run starts at once")
        else:
            log(f"waited {waited:.0f} s for the load — once more, quietly")

    def _suite_run(wt: Path, cmd: str, kind: str, extra: dict | None = None, keep: list | None = None) -> str:
        """The lower layer (v2.95): one suite run with its own abort marker. It only
        reports — "aborted" decides nothing here; `run_judged` applies the rule.
        With `test_workers` configured every run exports PROCESS_TEST_WORKERS, halved
        after a memory abort (#490). `extra`: the heal plugin's environment; `keep`
        collects the lines the narrowed re-run binds to (`_sh_verdict`)."""
        nonlocal last_abort
        env = dict(extra or {}) or None
        if test_workers:
            memory = bool(abort_causes) and abort_causes[-1] in ("memory-exit", "memory-host")
            env = {**(env or {}), "PROCESS_TEST_WORKERS": str(max(1, test_workers // 2) if memory else test_workers)}
        obs.clear()
        keep_from = len(keep) if keep is not None else 0
        state, reason, cause = _marked_verdict(root, stamp, wt, cmd, log, timeout=suite_timeout, env=env,
                                               keep=keep, observe=obs, signatures=signatures)
        if keep is not None and run_now is not None:
            summaries, _ = flakes.lane_lines("\n".join(keep[keep_from:]))
            run_lanes.update(f"remote:{line.lane}" for line in summaries)
        if state == "aborted":
            obs.clear()  # an abort measures nothing (v2.119 T: never load-red)
            last_abort = reason
            abort_causes.append(cause)
            log(f"{kind}: the suite run aborted ({reason}; cause {cause}) — not measured, nothing judged on it")
        return state

    def full_suite(wt: Path, key: str, kind: str, sel=None, rebound: bool = False, *, board: bool = False) -> str:
        """The suite on `wt`, remembered and — on a tree it left as found — certified.
        An aborted run is passed through untouched: no memo, no certificate, no stage times.
        `sel` (v2.120, S): the run is that Selection — its `env` is passed, its green is
        certified under its writer evidence (none without evidence) and never remembered;
        `rebound` (a base check or a probe of a Selection round) never certifies and leaves
        no green markers."""
        nonlocal narrowing, selected_verdict, certified_full
        fresh_full = board and needs_full
        prove_full = board and sel is None and (fresh_full or (committed_opt_in and push))
        head = _out(wt, "rev-parse", "HEAD") if prove_full else None
        dirty = certificate.clean_tree_problem(wt)
        if dirty:
            log(f"no merge certificate for this run: {dirty} before the suite")
        before = certificate.evidence_tree(wt) if dirty is None else None
        suite_before[wt] = before
        if binding:
            suite_head[wt] = _out(wt, "rev-parse", "HEAD^{tree}")
        attempt = flakes.new_attempt()
        folder = flakes.heal_folder(wt, attempt) if narrowing and not fresh_full and not flakes.unloadable(wt) else None
        # the `stages` file the certificate reads is this run's; a heal (#490) needs it whole
        cleared = certificate.clear_run(wt, keep=folder.name if folder else None)
        suite_started[wt] = (time.time(), cleared)
        keep: list[str] = []
        suite_heal[wt] = {"attempt": attempt, "folder": folder, "suffix": certificate.lane_suffix(wt),
                          "keep": keep}
        if not cleared:
            log("no merge certificate or memo for this run: the train could not clear the last run's "
                "stage markers (an undeletable stale marker may look green)")
        extra = flakes.heal_env(dict(os.environ), folder, "first", attempt) if folder else None
        if sel is not None:
            extra = {**(extra or {}), **sel.env}
        suite_sel[wt] = sel
        state = timed("suite", _suite_run, wt, suite, kind, extra, keep)
        if state != "aborted":
            last_suite.update(wt=wt, kind=kind, state=state, sel=sel, started=suite_started[wt][0])
            # A gate retry can reach the suite after the round's shadow note exists.
            notes = (measure.get("shadow") or {}).get("notes")
            if board and sel is not None and notes and notes[-1]["round_index"] == len(rounds) - 1:
                notes[-1].update(selected=True, suite_ran=False)
        if flakes.plugin_unloaded(state != "green" and any(flakes._PLUGIN_LINE.match(k) for k in keep), folder):
            # S1: the recipe hides the plugin (its own PYTHONPATH): this run measured the plugin,
            # not the tree — once more without it, and not again in this repository for 30 days
            log("the pytest_heal plugin cannot load in this suite — the run once more without it")
            flakes.mark_unloadable(wt)
            narrowing = False
            if binding:  # B4-r3 #4: the repeat's green is no receipt
                repeated_trees.update(t for t in (before, suite_head.get(wt)) if t)
            return full_suite(wt, key, kind, sel, rebound, board=board)
        if state == "aborted":
            # B4-r3 #4: the finished sessions of the aborted run are classified before any
            # repeat — a known touched failure is red now; under binding no repeat of this
            # tree writes a receipt
            if binding:
                repeated_trees.update(t for t in (before, suite_head.get(wt)) if t)
            if (hit := _touched_red(wt)):
                log(f"{kind}: {hit[0]} is in a file the change touches — a touched test never heals; "
                    "the aborted run counts red, no repeat")
                last_suite.update(wt=wt, kind=kind, state="red", sel=sel, started=suite_started[wt][0])
                return "red"  # no memo, no certificate, no stage times — as aborted
            return state
        if state == "red" and binding:
            if before:
                tainted.add(before)
            if suite_head.get(wt):
                red_heads.add(suite_head[wt])
            # r2 #4: a tree that went red keeps no in-memory green either
            green_here.discard(key)
            load_greens.pop(key, None)
        receipt = _receipt(wt) if state == "green" else None
        _collect_stage_times(wt, stages, stage_seen, log)
        if state == "green" and (noop := certificate.noop_problem()):
            # `make -n` exits 0 having run nothing: no green to merge on (#265)
            raise EnvironmentRed(f"the suite ran under an environment that runs no recipe ({noop})")
        # the memo names what ran: a run whose scope differs from the predicted one
        # (the key's) is no green of that key (plan review)
        ran = certificate.run_evidence(wt, suite, merge_scope) if state == "green" and cleared and not fresh_full else None
        if state == "green" and key and ran is not None and sel is None and receipt is not False \
                and key.rsplit(" ", 1)[-1] == certificate.evidence_hash(ran):
            _remember_green_suite(root, key + _line(wt))
            green_here.add(key)
            if load_ctx is not None:
                load_greens[key] = load_ctx
        if state == "green" and rebound:
            # LQ3: a base check or probe of a Selection round localizes only — no certificate,
            # no memo, no green marker a later `--retry` or heal could read
            certificate.clear_run(wt)
            return state
        proof: list[str] = []
        if state == "green" and cleared:
            # Capture full-stage proof while this attempt still owns the markers.
            started = suite_started[wt][0]
            attempt_fields = ({"full_attempt": (head, started), "full_proof": proof, "require_full": fresh_full}
                              if prove_full else {})
            ok, evidence = _certify_merge(wt, suite, before, certificate_env or [], log, merge_scope, sel=sel,
                                          before_suffix=suite_heal[wt]["suffix"], attribution=receipt,
                                          **attempt_fields, **_ctx_fields(wt))
            if ok and proof:
                certified_full = (before, head, evidence, started, proof)
        if state == "green" and fresh_full and not proof:
            raise EnvironmentRed("the suite did not provide fresh coverage of every declared stage")
        if state == "green" and board:
            selected_verdict = sel is not None
        return state

    def _heal_units(wt: Path, plan, *, localize: bool = False) -> tuple[str, str, bool, list]:
        """`how == "unit"` (#490, REPLAN v2): the suite once more on the same tree, each
        first-run pytest session narrowed to its failed ids (`plan`, `flakes.plan_narrow`),
        everything else whole. `("green" | "red" | "aborted", abort reason, failed again,
        the re-run's sidecars)`;
        green only on the tool's proof (`flakes.rerun_proves`), the tree unchanged, every
        stage freshly green and each remote unit bound to its first run (A7) — then
        certified with `retried` and the ledger written. A rejection puts the first
        run's markers back (Neon B2): a later `--retry` reads the first run.
        `localize` (v2.135 U7.2): a touched id failed — the re-run only localizes (#378's
        rule 1 reads a repeat failure); its green is never accepted: red, no ledger, no
        certificate."""
        nonlocal heal_v
        heal_v = None  # an early red return carries no observation (round 2, F1)
        heal = suite_heal[wt]
        folder, attempt = heal["folder"], heal["attempt"]
        saved = flakes.save_markers(wt, folder / "markers")
        try:
            ids = flakes.write_ids(folder, plan)
        except OSError as exc:
            log(f"narrowed re-run: the ids file cannot be written ({exc}) — red")
            return "red", "", False, []
        if not saved or not certificate.clear_run(wt, keep=folder.name):
            flakes.restore_markers(wt, folder / "markers", folder.name)
            log("narrowed re-run: the first run's markers cannot be set aside — red")
            return "red", "", False, []
        suffix1 = certificate.lane_suffix(wt)
        keep: list[str] = []
        start = time.time()
        sel = suite_sel.get(wt)
        state = timed("suite", _suite_run, wt, suite, "retry_unit",
                      {**flakes.heal_env(dict(os.environ), folder, "rerun", attempt, ids=ids),
                       **(sel.env if sel is not None else {})}, keep)
        if state == "aborted":
            flakes.restore_markers(wt, folder / "markers", folder.name)
            return "aborted", last_abort, False, []
        if state == "red":
            # classified before any restore: the re-run's own markers (round 2, F1)
            heal_v = _load_after_red("retry_unit", quiet=load_ctx is not None)
        rejected = None if state == "green" else f"the re-run is {state}"
        again = False
        sidecars, why = flakes.read_sidecars(folder / "rerun", attempt, start)
        proof_sidecars = [] if why else list(sidecars or [])
        if why:
            rejected = rejected or why
        else:
            proof, again = flakes.rerun_proves(plan, sidecars)
            rejected = proof if again else (rejected or proof)
        if rejected is None and (_changed_by_run(wt) or certificate.evidence_tree(wt) != suite_before.get(wt)):
            rejected = "the tree changed during the re-run"
        if rejected is None and not certificate.healed_complete(wt, start):
            rejected = "not every stage has a fresh green marker"
        if rejected is None:
            dropped = [st for st in plan.stages if st not in (certificate.run_stages(wt) or [])]
            if dropped:
                rejected = f"the re-run dropped the stage {dropped[0]} of the first run"
        busy: dict[str, bool] = {}
        if rejected is None:
            hosts = frozenset(certificate._remote_lanes(wt) or ())
            first_lanes = "\n".join(k for k in heal["keep"] if flakes._KEEP_LINE.match(k))
            again_lanes = "\n".join(k for k in keep if flakes._KEEP_LINE.match(k))
            for name, lane in plan.lanes.items():
                why, busy[name] = flakes.lane_binding(lane, hosts, first_lanes, again_lanes,
                                                      [heal["suffix"], suffix1, certificate.lane_suffix(wt)])
                if why:
                    rejected = f"{name}: {why}"
                    break
        if rejected:
            flakes.restore_markers(wt, folder / "markers", folder.name)
            log(f"narrowed re-run: red — {rejected}")
            return "red", "", again, proof_sidecars
        if localize:
            flakes.restore_markers(wt, folder / "markers", folder.name)
            log("narrowed re-run: green, but a touched test never heals — red (U7.2)")
            return "red", "", False, []
        tree = certificate.evidence_tree(wt)
        if not flakes.record(root, [{"event": "healed", "id": tid, "unit": plan.unit_of.get(tid), "tree": tree,
                                     "run": "train", "narrowed": True,
                                     **({"busy_window": True} if busy.get(plan.unit_of.get(tid)) else {}),
                                     **({"load": True} if load_ctx is not None else {})}
                                    for tid in plan.retried]):
            flakes.restore_markers(wt, folder / "markers", folder.name)
            log("narrowed re-run: green, but the flake ledger cannot be written — red")
            return "red", "", False, []
        _collect_stage_times(wt, stages, stage_seen, log)
        for tid in plan.retried:
            if load_ctx is not None:  # after a load wait: the load, never FLAKY (m3)
                log(f"{tid} — environment: load — red under load, green at quiet load")
                continue
            log(f"{tid} — {flakes.FLAKY_SAYS}")
            print(f"train: {tid} — {flakes.FLAKY_SAYS}", file=sys.stderr)
        first_log, log_error = _first_log(wt)
        loaded = {"reason": "load", "load": dict(load_ctx["load"])} if load_ctx is not None else {}
        _certify_merge(wt, suite, suite_before.get(wt), certificate_env or [], log, merge_scope, sel=sel,
                       retried=list(plan.retried), first_log=first_log, first_log_error=log_error,
                       before_suffix=heal["suffix"],
                       attribution=(False if binding and load_ctx is not None
                                    else _receipt(wt, plan.retried, plan.rootkeys)),
                       **loaded)
        return "green", "", False, []

    # what boarding judged (#391): every run builds the SHAs on the base's SHA, so a
    # commit or a fetch after it changes no tree of this train. Without them (a caller
    # from outside, an old plan), the names, as before
    base = p.get("base_sha") or p["base"]
    shas = {c["branch"]: c["sha"] for c in p["candidates"] if c.get("sha")}
    # the local head boarding saw (#445): it differs from `shas` where the branch boarded at
    # origin's tip — after the merge, a local branch at either one has not moved
    seen_heads = {c["branch"]: c.get("seen_sha") or c["sha"] for c in p["candidates"] if c.get("sha")}
    # origin's pre-rebase copy where a local rebase boarded (#445): deleted after the merge
    # under a lease on this SHA, unless origin moved past it
    origin_seen = {c["branch"]: c["origin_sha"] for c in p["candidates"] if c.get("origin_sha")}
    # oldest first: boarding order is waiting order, and the bisection below
    # blames by position, so the order must mean something
    waiting = {c["branch"]: c.get("hours_waiting") or 0 for c in p["candidates"]}
    # U7.1: the adaptive train's seat order (overflow first) comes first; without it, as before
    rank = {c["branch"]: c["board_rank"] for c in p["candidates"] if type(c.get("board_rank")) is int}
    aboard.sort(key=lambda b: (rank.get(b, len(rank)), -waiting[b]))
    if preboard:
        # before the first round, in boarding order; the preflight stays where it is, in
        # the first combined tree's judge — pre_board runs it on the base only before it
        # reports a candidate
        checks: dict = {}
        try:
            preboard_load = {"suite": bool(suite), "signatures": signatures, "wait": _load_wait,
                             "backstop": _backstop,
                             "held": lambda v, b: _load_ledger(v, "stopped", [b])}
            kept, _c = timed("preboard", lambda *a: pre_board(*a, shas=shas, load=preboard_load,
                                                                       notes=preboard_notes), root, base,
                             aboard, stamp, preboard, preboard_timeout, log, preflight, preflight_timeout, checks)
        except EnvironmentRed:
            # the preflight on the base's tree stopped it: an environment round, counts kept (a
            # full disk's too: `run` ends it "disk-full")
            rounds.append({"red_path": "environment", "runs": {}})
            raise
        finally:
            moved = checks.pop("preflight_s", 0.0) or 0.0
            if moved:  # the preflight's seconds are the preflight's, not the check's
                phases["preboard"] = max(0.0, phases.get("preboard", 0.0) - moved)
                phases["preflight"] = phases.get("preflight", 0.0) + moved
            if outcome is not None:
                outcome["preboard_checks"] = checks
        if len(kept) != len(aboard):
            aboard = kept  # rebound, never changed in place: run() keeps the start count
        if not aboard and checks.get("load"):
            # nobody is blamed: they ride the next train (v2.119 T, round 2 A2)
            rounds.append({"red_path": "load-stop", "runs": {}})
            raise LoadRed("environment: load — every candidate's preboard check was red under host load twice; "
                          "nobody is blamed, nothing merged; the candidates ride the next train (free the host)")
        if not aboard:
            if outcome is not None:
                outcome["result"] = "preboard"
            log("preboard red for every candidate — nothing built")
            print(f"train: every candidate is red on the preboard check `{preboard}` — nothing built, "
                  f"nothing merged (see {logfile})", file=sys.stderr)
            return 1
    blamed: list[str] = []
    conflicted: list[str] = []
    branch = ""

    base_from_memo = False  # the base check reused a green verdict
    green_how: str | None = None  # source of the last green without a suite run
    red_in = ""             # where the last judged tree went red: "gates" or "suite"
    last_wt: Path | None = None
    judged_lane_sha: str | None = None
    green_here: set[str] = set()  # trees whose suite this run saw green
    # v2.120 (S wiring): per worktree the Selection its last suite run ran under; the last
    # judged suite run (kind, verdict, Selection); the whole-suite greens this train certified
    # (before-tree → evidence, start) — the full-run record's input; the Selection of the
    # round's last combined-tree run, and the one the base check and the probes rebind
    suite_sel: dict[Path, object] = {}
    last_suite: dict = {}
    certified_full: tuple[str, str, str, float, list[str]] | None = None
    round_sel = search_sel = None
    round_base: str | None = None  # a Selection round's base verdict: round-local (LQ3)
    round_base_memo = False        # … and it came from a memo or a certificate, not a run
    needs_full = selected_verdict = quiet_verdict = False
    committed_opt_in = False
    if cfg and "train_select" in cfg:
        import testing_config  # noqa: PLC0415

        committed_opt_in = "train_select" in (testing_config.config_at(root, config_sha or "HEAD") or {})

    def _selection_for(wt: Path):
        """Read the net again before every eligible board attempt and latch any full obligation."""
        nonlocal needs_full
        if not suite or not cfg or "train_select" not in cfg or frontend_lane or needs_full:
            return None
        if suite != cfg.get("merge_suite"):
            log(f"selection: off — the suite `{suite}` is not the configured merge_suite; the full suite runs")
            return None
        import test_select as _select  # noqa: PLC0415

        decision = _select.selection_decision(root, wt, base, cfg, log=log,
                                              route=lambda: _selection_route(root, wt, push=push,
                                                                             frontend_lane=frontend_lane))
        needs_full = decision.needs_full
        return decision.selection

    def _record_full(tree: str | None, evidence: str | None, verdict: str, **kw) -> None:
        """S I-7: the full-run record, for the configured `merge_suite` only. A refusal or
        an error is a log line, never the train's."""
        if not tree or not committed_opt_in or not suite or suite != cfg.get("merge_suite") or frontend_lane:
            return
        try:
            import test_select as _select  # noqa: PLC0415
            record = getattr(_select, "record_full_run", None)
            if record is None:
                return
            ok = record(root, tree, evidence, verdict, writer="train", **kw)
        except Exception as exc:  # noqa: BLE001
            log(f"full-run record ({verdict}) not written: {exc}")
            return
        log(f"full-run record ({verdict}) {'written' if ok else 'refused (see stderr)'}")

    def _record_base_red() -> None:
        """I-7b (Neon r3-2): the base check just ran the whole suite — no Selection — and the
        suite, not the gates, was red: main is red there, selection goes off."""
        # every caller has just judged the base — its first run or the repeat of an abort
        # (`retry_abort`, refute cr1-1): `judge` empties `last_suite`, a rebound run has `sel`
        if red_in != "suite" or last_suite.get("state") != "red" \
                or last_suite.get("sel") is not None or last_suite.get("wt") != last_wt:
            return
        # a red verdict needs no clean tree, only a certificate does (refute cr1-1)
        # red before the run wrote its `stages` (merge_scope set): the predicted scope, the
        # reader's form as `judge` looks it up — a writer never recomputes (Neon cr2-2)
        evidence = certificate.run_evidence(last_wt, suite, merge_scope)
        if evidence is None:
            import test_select as _select  # noqa: PLC0415
            evidence = _select.merge_certificate_evidence(last_wt, {"merge_suite": suite,
                                                                    "merge_scope": merge_scope})
        _record_full(certificate.evidence_tree(last_wt), evidence, "red", head=_out(root, "rev-parse", f"{base}^{{commit}}") or None, ref=p["base"],
                     started=last_suite.get("started"))

    def _shadow_note(t0: float) -> None:
        shadow = measure.get("shadow")
        if not shadow or len(rounds) > SHADOW_MAX_ROUNDS or last_wt is None:
            return
        try:
            if "settings" not in shadow:
                import testing_config  # noqa: PLC0415

                shadow["settings"] = testing_config.shadow_settings(shadow["raw"])
                shadow["cfg"] = cfg
            if "common" not in shadow:
                common, launch, pinned_base = _shadow_capture(root, shadow, "--git-common-dir", "HEAD",
                                                              f"{base}^{{commit}}")
                shadow.update(common=root / common, launch=launch, base=pinned_base)
            commit, gitdir = _shadow_capture(last_wt, shadow, "HEAD", "--absolute-git-dir")
            suite_ran = bool(suite and suite == (cfg or {}).get("merge_suite")
                             and last_suite.get("wt") == last_wt and last_suite.get("started", 0) >= t0)
            selected = suite_ran and last_suite.get("sel") is not None
            shadow["notes"].append({"round_index": len(rounds) - 1, "commit": commit,
                                    "suite_ran": suite_ran and not selected, "selected": selected,
                                    "gitdir": last_wt / gitdir,
                                    "suite_started": last_suite.get("started")})
        except Exception:
            log(f"shadow: round {len(rounds)} not captured")

    def _shadow_note_retry(ran: str) -> None:
        shadow = measure.get("shadow") or {}
        notes = shadow.get("notes")
        if not notes or notes[-1]["round_index"] != len(rounds) - 1 or not notes[-1]["suite_ran"]:
            return
        note = notes[-1]
        note["red_tests"] = {"reason": "red set is from the first run only"}
        # Only a full red retry with fresh markers can replace the observation.
        if (ran != "full" or red_in != "suite" or not red_ids or last_wt is None
                or last_suite.get("wt") != last_wt or last_suite.get("state") != "red"
                or last_suite["started"] <= note["suite_started"]
                or not suite_started.get(last_wt, (None, False))[1]):
            return
        # A rebuild can assign new merge commit IDs to the same tree.
        retry_tree, first_tree, gitdir = _shadow_capture(
            last_wt, shadow, "HEAD^{tree}", f"{note['commit']}^{{tree}}", "--absolute-git-dir",
        )
        if retry_tree == first_tree:
            if red := _shadow_retry_red(last_wt, last_wt / gitdir, red_ids, last_suite["started"]):
                note["red_tests"] = red

    def merge_target(wt: Path) -> str | None:
        """Where this tree's merge goes, for the gates (v2.94 C2) — only when the
        tree differs from the base: with every passenger already contained the
        tree IS the base, never pushed, and a target there would red the arms
        that need a branch range ("no proper integration base"). Unreadable: none,
        the push hook still judges with one."""
        head = _out(wt, "rev-parse", "HEAD")
        at = _out(wt, "rev-parse", f"{base}^{{commit}}")
        return f"refs/heads/{local}" if head and at and head != at else None

    def judge(wt: Path, *, kind: str, bare_base: bool = False, memo: bool = True, fresh: bool = False,
              board: bool = False, gates_done: bool = False) -> str:
        """"green", "red", "undefined" (the suite does not exist on this tree) or
        "aborted" (passed through from the suite run). With `memo=False`, the base guard
        skips this train's green on the tree, merge certificates and earlier trains' green
        memos. It keeps the Selection rebind. `fresh` also disables the rebind so the
        abort rule's base runs the full suite. A full disk
        halts before the preflight and the gates: a gate red on ENOSPC is no red base."""
        nonlocal base_from_memo, red_in, preflight_done, hit_ctx, green_how
        nonlocal selected_verdict, quiet_verdict, certified_full
        if board:
            selected_verdict = quiet_verdict = False
            certified_full = None
        green_how = None
        last_suite.clear()  # what this judge ran, nothing older (a gate red runs no suite)
        _halt_if_disk_full(wt, log)
        if not preflight_done:
            if timed("preflight", _sh, wt, preflight, log, preflight_timeout) != "green":
                raise EnvironmentRed(f"the preflight `{preflight}` is red")
            preflight_done = True
        red_in = "gates"
        # the bare base runs without a target: it is never pushed (v2.94 C2)
        if not gates_done and not timed("gates", _gates_of, wt, None if bare_base else merge_target(wt)):
            return "red"
        red_in = "suite"
        if not suite:
            return "green"
        # P8.2: a train batch whose combined diff against `base` is quiet (bookkeeping
        # and configured inert paths only) runs the gates above and skips the product suite.
        if not bare_base and not fresh:
            try:
                import quiet as _quiet  # noqa: PLC0415
                paths = _review.paths_in_flight(wt, base=base, no_renames=True)
                if paths:
                    classes = _quiet.classify(wt, paths)
                    if _quiet.is_quiet(classes):
                        log(f"{kind}: range is quiet (bookkeeping/inert only, {len(paths)} path(s)) — "
                            f"skipping merge suite (gates ran)")
                        _echo(f"train: {kind} is quiet ({len(paths)} bookkeeping/inert path(s)) — "
                              f"skipping merge suite")
                        green_how = "quiet"
                        if board:
                            quiet_verdict = committed_opt_in
                        return "green"
                    code_paths = [p for p, c in sorted(classes.items())
                                  if c not in (_quiet.BOOKKEEPING_CLASS, _quiet.INERT_CLASS)]
                    if code_paths:
                        log(f"{kind}: suite required by {code_paths[0]}"
                            + (f" (+{len(code_paths) - 1} more)" if len(code_paths) > 1 else ""))
            except Exception:  # noqa: BLE001 — fail closed: run the suite
                pass
        # v2.120 (S): a board tree's selection, chosen before any certificate is looked up
        # (refute r1-A2); a base check or probe of a Selection round runs the round's
        # selection rebound to its tree (LQ3, I-3); the abort rule's fresh base runs whole
        nonlocal round_sel
        sel = rebound = None
        if board and not fresh:
            sel = round_sel = _selection_for(wt)
        elif search_sel is not None and not fresh:
            try:
                rebound = search_sel.rebind(wt, cfg)
            except Exception as exc:  # noqa: BLE001 — S says it never raises; a doubt is no blame
                raise EnvironmentRed(f"the round's selection cannot be rebound to the {kind} tree ({exc})") from exc
            if rebound is None:  # never a silent full, certifying run in a Selection round (Neon cr2-3)
                raise EnvironmentRed(f"the round's selection gave none when rebound to the {kind} tree")
        if board and needs_full:
            return full_suite(wt, "", kind, board=True)
        key = _suite_key(wt, suite, merge_scope)
        if key and key in green_here and memo and not fresh:
            # a bisection probe went green on this very tree minutes ago; the
            # rebuild after the drop is the same tree (downstream: ~25 minutes
            # paid twice for one tree). Only this run's verdicts: an earlier
            # train's green on a passenger's tree is not trusted for a merge
            log(f"tree {key.split()[0][:12]}: suite green earlier in this train — not run again")
            if key in load_greens:
                hit_ctx = load_greens[key]  # that green came from a quiet re-run (refute 2, B4)
            if bare_base:
                base_from_memo = True
            green_how = "green_here"
            return "green"
        if memo and not fresh and rebound is None:
            # a rebound base or probe localizes by running, never by a certificate (R14, Neon cr1-4)
            import test_select as _select  # noqa: PLC0415
            ev = _select.merge_certificate_evidence(wt, {"merge_suite": suite, "merge_scope": merge_scope})
            if ev is not None:
                hit = certificate.find(wt, ("merge",), {"merge": ev}, reader=_reader(wt, bare_base))
                if hit is not None:
                    log(f"{kind}: {certificate.describe(hit)} — not run again")
                    if bare_base:
                        base_from_memo = True
                    green_how = "certificate"
                    return "green"
            if sel is not None and sel.evidence is not None:
                # LQ2: the full certificate above covers a selection; this one only the selection
                hit = certificate.find(wt, ("merge",), {"merge": sel.evidence}, reader=_reader(wt, bare_base))
                if hit is not None:
                    log(f"{kind}: {certificate.describe(hit)} (selected tests only) — not run again")
                    green_how = "certificate"
                    selected_verdict = True
                    return "green"
        line = _line(wt) if bare_base and memo and not fresh and key else ""
        if bare_base and memo and not fresh and line is not None and _suite_seen_green(root, key + line if key else key):
            log(f"base tree {key.split()[0][:12]}: suite green on an earlier train — not run again")
            base_from_memo = True
            green_how = "memo"
            return "green"
        if rebound is not None:
            return full_suite(wt, key, kind, rebound, rebound=True)
        return full_suite(wt, key, kind, sel, board=board)

    drift_said = False

    def _note_passenger_drift(wt: Path) -> None:
        """#506 case (b), LQ7: a passenger changes the train keys — no stale checkout, so
        no refusal; one note per train, when both sides parse."""
        nonlocal drift_said
        drift_said = True
        import testing_config  # noqa: PLC0415
        tree_cfg, ours = testing_config.config_at(wt, "HEAD"), testing_config.config_at(root, config_sha)
        if tree_cfg is None or ours is None:
            return
        keys = [k for k in train_config_keys() if tree_cfg.get(k) != ours.get(k)
                and not (k == "merge_suite" and suite == tree_cfg.get(k))]
        if not keys:
            return
        hint = (f"; to run its suite here: --suite {shlex.quote(tree_cfg['merge_suite'])} --suite-differs-ok"
                if "merge_suite" in keys and tree_cfg.get("merge_suite") else "")
        line = f"a passenger changes the testing config ({', '.join(keys)}) — {_passenger_effect(keys)}{hint}"
        log(line)
        print(f"train: {line}", file=sys.stderr)

    def require_clean_lane_head(wt: Path, sha: str) -> None:
        if _out(wt, "rev-parse", "HEAD") != sha or certificate.clean_tree_problem(wt):
            raise EnvironmentRed("the frontend lane's staged checkout is dirty, changed or unreadable")

    def judge_frontend_lane(wt: Path, tip: str) -> str:
        from frontend_lane import verdict  # noqa: PLC0415

        nonlocal judged_lane_sha
        _halt_if_disk_full(wt, log)
        merge = _out(wt, "rev-parse", "HEAD")
        parents = _out(wt, "rev-list", "--parents", "-n", "1", merge) if merge else ""
        if not merge or parents.split() != [merge, base, tip]:
            raise EnvironmentRed("the frontend lane's staging merge does not match the pinned base and passenger")
        lane = verdict(wt, base, merge)
        if not lane.ok or not lane.suite or lane.suite != suite:
            raise EnvironmentRed("the frontend lane's staging verdict refused: "
                                 + ("; ".join(lane.reasons) or "the suite differs from boarding"))
        if preflight and timed("preflight", _sh, wt, preflight, log, preflight_timeout) != "green":
            raise EnvironmentRed(f"the preflight `{preflight}` is red")
        require_clean_lane_head(wt, merge)
        if noop := certificate.noop_problem():
            raise EnvironmentRed(f"the suite environment runs no recipe ({noop})")
        state = timed("suite", _suite_run, wt, lane.suite, "frontend lane")
        if state == "aborted":
            raise SuiteAborted(last_abort)
        if state != "green":
            return state
        require_clean_lane_head(wt, merge)
        if not timed("gates", lambda: _run_gates(wt, log, merge_target(wt), lane_pins=(base, merge))):
            return "gates red"
        judged_lane_sha = merge
        return "green"

    def attempt(subset: list[str], *, memo: bool = True, fresh: bool = False,
                kind: str, fresh_tree: bool = False) -> tuple[str, list[str], str]:
        """One build and judge of `subset` — the state as `judge` reads it, "aborted"
        included. Callers that evaluate a run use `run_judged`."""
        nonlocal last_wt
        obs.clear()  # a red without a suite run of its own carries no observation (m2)
        with counted(kind):
            wt, br, merged, dropped = build_train(
                root, base, subset, stamp, log, shas=shas,
                **({"fresh_tree": True} if fresh_tree else {}))
            last_wt = wt
            if frontend_lane:
                if merged != subset or len(merged) != 1:
                    raise EnvironmentRed("the frontend lane could not stage its one passenger")
                return judge_frontend_lane(wt, shas[merged[0]]), merged, br
            if kind == "first" and merged and config_sha and not drift_said:
                _note_passenger_drift(wt)
            for d in dropped:
                if d not in conflicted:
                    conflicted.append(d)
            if not merged and subset:
                return "red", merged, br  # everybody conflicted: nothing to judge
            # U3.7 (review r3 #1): a staged tree that closes an umbrella runs no gate or suite
            # and leaves no memo or certificate — checked before judge reads or writes either
            if merged and (closed := _umbrella_closing(root, base, {"the staged train": _out(wt, "rev-parse", "HEAD")})):
                _report_dropped(conflicts=False)
                raise EnvironmentRed(f"the staged train ({', '.join(merged)}) {closed['the staged train']}")
            return judge(wt, kind=kind, bare_base=not subset, memo=memo, fresh=fresh,
                         board=bool(subset) and list(subset) == list(aboard)), merged, br

    def _note_abort(waited: float = 0.0, ended: str | None = None) -> dict:
        """One aborted run in the round's `aborts`: its reason, the seconds waited before
        its repeat and how the wait ended (None: nothing was repeated after it). Returns
        the entry, for a repeat that comes later (after the fresh base)."""
        entry = {"reason": last_abort, "wait_s": round(waited, 1), "ended": ended,
                 "cause": abort_causes[-1] if abort_causes else None}
        if rounds:
            rounds[-1].setdefault("aborts", []).append(entry)
        return entry

    def _repeat(subset: list[str], *, memo: bool, fresh: bool,
                entry: dict | None = None) -> tuple[str, list[str], str]:
        """The repeat of an aborted run, after the load: a bare `attempt` with the
        aborted run's own features (never `run_judged`: an aborted fresh base must not
        come back green from this train's memory, nor the guard from the memo). `entry`:
        the aborted run's `aborts` entry when it is noted already — its wait is filled in."""
        reason = last_abort if entry is None else entry["reason"]
        disk_abort = process_git.is_disk_full_line(reason)
        if disk_abort:
            # waiting empties no disk (v2.98 B1): the rebuild frees the tree's residue, and the
            # check before the repeat tells a passenger's disk from the host's
            log(f"a suite run aborted ({reason}) — no wait for the load: rebuilding at once")
            waited, ended = 0.0, process_git.DISK_FULL
        else:
            log(f"a suite run aborted ({reason}) — waiting for the load, then once more ({_load()})")
            waited, ended = wait_for_load(log)
            phases["abort_wait"] = phases.get("abort_wait", 0.0) + waited
        if entry is None:
            _note_abort(waited, ended)
        else:
            entry.update(wait_s=round(waited, 1), ended=ended)
        log(f"waited {waited:.0f} s for the load ({ended}) — repeating the run")
        return attempt(subset, kind="retry_abort", memo=memo, fresh=fresh, fresh_tree=disk_abort)

    def abort_rule(subset: list[str], state: str, merged: list[str], br: str, *, kind: str,
                   memo: bool = True, fresh: bool = False) -> tuple[str, list[str], str]:
        """The upper layer (v2.95): what a run of `subset` that aborted counts as —
        `(state, merged, br)` of the subset's last run, never "aborted". Repeated
        ABORT_RETRIES times; aborted still, the fresh base decides: green — the subset
        runs once more, and only if that run aborts too it is red (a test that hangs on
        every run; a load that passed meanwhile blames nobody); red — `BaseRed`;
        aborted, or no base to ask (`subset` is the base, the base has no suite) —
        `SuiteAborted`. A run and its repeat that both filled the disk (`disk-full`) are red
        at once: no wait before the repeat, no fresh base after it (v2.98 B1) — a base with no
        suite included: the subset filled a disk that had room before each run."""
        nonlocal base_state, base_from_memo, retried, load_ctx
        if state != "aborted":
            return state, merged, br
        reasons = [last_abort]  # the abort's and each repeat's: the disk branch needs all of them
        for _ in range(ABORT_RETRIES):
            state, merged, br = _repeat(subset, memo=memo, fresh=fresh)
            if state != "aborted":
                return state, merged, br
            reasons.append(last_abort)
        repeated = _note_abort()
        if not subset:
            raise SuiteAborted(f"the base's suite run aborted, and so did its repeat ({last_abort})")
        if all(process_git.is_disk_full_line(r) for r in reasons):
            # every run of the subset ran on a rebuilt tree whose disks had room (over the floor)
            # before it (else `DiskFull`), and filled them: red, no fresh base (v2.98 B1) — also
            # where the base has no suite, it carries no passenger. The repeat was the flake run,
            # and an abort measures no red tests. One `disk-full` beside a load abort is no such
            # finding: the fresh base below decides
            if kind == "first":
                retried = True
                if red_ids:
                    rounds[-1]["red_tests"] = "suite-aborted"
            log(f"the disk filled on the run and on its repeat with {', '.join(subset)} aboard, with room "
                f"before each ({'; '.join(reasons)}) — counted red")
            return "red", merged, br
        if _known_base() == "undefined":
            # a passenger brings the suite: nothing tells a hang from the load — nobody is blamed
            raise SuiteAborted(f"a suite run aborted, and so did its repeat ({last_abort}); the base has "
                               "no suite to tell a hang from the load")
        log(f"a suite run aborted twice ({last_abort}) — the base runs fresh to tell a hang from the load")
        kept_ctx, load_ctx = load_ctx, None  # never the fresh base's certificate (round 2, A3)
        try:
            bstate, _m, _b = attempt([], kind="base", fresh=True)
            if bstate == "aborted":
                for _ in range(ABORT_RETRIES):
                    bstate, _m, _b = _repeat([], memo=True, fresh=True)
                    if bstate != "aborted":
                        break
                else:
                    _note_abort()
                    raise SuiteAborted(f"a suite run aborted, its repeat and the fresh base too ({last_abort})")
            if bstate == "red":
                # it aborted twice already: no further repeat. Red under load blames nobody —
                # unless the backstop is active, then main is red (round 2, F6)
                v = _load_after_red("base", quiet=False)
                if v is not None and v.load and not _backstop():
                    _load_stop(v, "the fresh base of the abort rule is red under load")
        finally:
            load_ctx = kept_ctx
        if bstate == "red":
            base_state = "red"
            _record_base_red()
            raise BaseRed(last_abort)
        if bstate != "green":
            base_state = bstate
            raise SuiteAborted(f"a suite run aborted, and so did its repeat ({last_abort}); the base reads "
                               f"{bstate} — nothing tells a hang from the load")
        # green on the base, aborted twice with the passengers: the subset once more — a
        # load or a held lane that ended between its repeat and the base blames nobody
        # (refute). Green or red, that run stands as a run of this site
        base_state, base_from_memo = "green", False
        log(f"aborted twice with {', '.join(subset)} aboard, green on the base — once more with them")
        state, merged, br = _repeat(subset, memo=memo, fresh=fresh, entry=repeated)
        if state != "aborted":
            return state, merged, br
        # aborted again on a green base: the run is red (a test of theirs hangs every
        # time); its repeat was the flake run, and no red tests are read from an abort.
        # Not when the host killed for memory this time (#490): the host, not a test
        _note_abort()
        if abort_causes and abort_causes[-1] == "memory-host":
            raise SuiteAborted(f"a suite run aborted three times, the last for the host's memory ({last_abort}) "
                               "— nobody is blamed: free memory or use a remote lane")
        if kind == "first":
            retried = True
            if red_ids:
                rounds[-1]["red_tests"] = "suite-aborted"
        log(f"aborted three times with {', '.join(subset)} aboard, green on the base — counted red")
        return "red", merged, br

    def run_judged(subset: list[str], *, kind: str, memo: bool = True,
                   fresh: bool = False) -> tuple[str, list[str], str]:
        """`attempt` plus the abort rule: every caller that evaluates a run, and none of
        them ever sees "aborted"."""
        state, merged, br = attempt(subset, kind=kind, memo=memo, fresh=fresh)
        return abort_rule(subset, state, merged, br, kind=kind, memo=memo, fresh=fresh)

    def judged_load(subset: list[str], *, kind: str, memo: bool = True,
                    fresh: bool = False) -> tuple[str, list[str], str]:
        """`run_judged` for a bisect probe or the base (v2.119 T): red under load waits and
        repeats once, quietly, with the run's own `memo`/`fresh`; red again at LOAD_AGAIN
        or more — `LoadRed`, never a blame and never "fix main first"."""
        nonlocal load_ctx
        state, merged, br = run_judged(subset, kind=kind, memo=memo, fresh=fresh)
        if state == "red" and last_suite.get("state") == "red" and (hit := _touched_red(last_suite.get("wt"))):
            # U7.2 (review B4-r1 #5): a known touched red gets no quiet repeat either
            log(f"{kind}: {hit[0]} is in a file the change touches — a touched test never heals; no quiet repeat")
            return state, merged, br
        v = _load_after_red(kind, quiet=False) if state == "red" else None
        if v is None or not v.load:
            return state, merged, br
        _load_wait(v, kind)
        load_ctx = _ctx(v, ["suite"])
        try:
            state, merged, br = run_judged(subset, kind=kind, memo=memo, fresh=fresh)
            again = _load_after_red(kind, quiet=True) if state == "red" else None
        finally:
            load_ctx = None
        if again is not None and again.load and not _backstop():
            _load_stop(again, f"the {kind} run was red under load, and red again at {again.peak:.1f}/CPU")
        _load_note(v, kind, state if state != "red" else "measured-red")
        return state, merged, br

    def _report_dropped(*, conflicts: bool = True) -> None:
        """`blocked` for the passengers this train dropped. `conflicts=False` (a stop that
        judged nobody: the environment, a red base): only those dropped for a real red —
        a conflict with a batch that never merged is no news its worker owes a fix for."""
        # a fetch that failed before boarding (#445 AC-3): origin may hold a newer tip that merges
        unfetched = (" — the fetch of origin's branches failed before boarding, so origin may hold a "
                     "newer tip of it than this clone read") if p.get("fetch_problem") else ""
        for b in conflicted if conflicts else []:
            print(f"train: {b} did not board — merge conflict with the batch; its worker rebases "
                  f"(report: blocked){unfetched}")
            written = _write(root, "blocked", f"{_tower.TRAIN_DROP_NOTE} {stamp}: merge conflict — rebase onto "
                             f"{local}" + (" (origin's branches were not fetched)" if unfetched else ""), b)
            _drop_receipt(root, b, shas.get(b), "conflict", stamp, report=written)
        for b in blamed:
            print(f"train: {b} was dropped as the offender — its worker owes a fix (report: blocked)")
            written = _write(root, "blocked", f"{_tower.TRAIN_DROP_NOTE} {stamp}: red with it aboard", b)
            _drop_receipt(root, b, shas.get(b), "red", stamp, blame_sig.get(b), report=written)

    base_state = ""  # the base's verdict, checked once ("": not yet)
    retried = told = False
    # who left before the push: a hold set during the run (#335) — on the row as `held`
    held: list[str] = outcome.setdefault("held", []) if outcome is not None else []
    # #535 T3: who left a round unblamed — red with it aboard, but its own diff reaches no red
    # test and it ran green alone; on the row as `unattributed` ({branch, sha}), no `blocked`
    unattributed: list[dict] = outcome.setdefault("unattributed", []) if outcome is not None else []
    # the files of this round's red tests, read at rule 1 (#535 T2); None: unknown
    red_files: set[str] | None = None
    # U1.4: each blamed passenger's failure signature (its round's red tests' files), kept at blame
    # time — `red_files` is this round's only and is gone by the report
    blame_sig: dict[str, list[str] | None] = {}
    seen = p.get("reports_seen")  # the report identities at boarding; None: no check
    origin_sources = p.get("origin_reports_seen")
    origin_passengers = {c["branch"] for c in p["candidates"] if (c.get("by") or "").startswith(ORIGIN_PASS)}

    def held_during_run() -> bool:
        """After the last green verdict, before the push (#335): a passenger whose
        worker holds it now, or reported a `blocked` since boarding — released or
        not, the release is for its new tip —, leaves, and so does a passenger
        stacked on it (its SHA contains the held one's). The worker's own report
        is the record: the train writes no `blocked`. True when somebody left: the
        smaller board is a new combination and runs as a new round. Known rest: a
        hold that arrives while the push's own pre-push gates run."""
        nonlocal aboard, retried
        order = _umbrella_order(root, p.get("base_sha") or base, aboard)  # U3.5, again before the push
        order.update(_umbrella_closing(root, p.get("base_sha") or base,  # U3.7, again before the push
                                       {b: shas[b] for b in aboard if b not in order and shas.get(b)}))
        if order:
            for b in (b for b in aboard if b in order):
                held.append(b)
                log(f"{b} left before the push — {order[b]}; the rest is rebuilt without it")
                print(f"train: {b} left before the push — {order[b]}", file=sys.stderr)
            aboard = [b for b in aboard if b not in order]
            retried = False
            return True
        try:
            if origin_passengers.intersection(aboard):
                if origin_sources is None:
                    raise EnvironmentRed("origin pass recheck: the boarding report snapshot is missing")
                # only the pointer's passengers boarded at origin's tip; a legacy peer may
                # board at a local SHA origin never had
                rows = _recheck_origin_passengers(
                    root, {b: shas.get(b, "") for b in aboard if b in origin_passengers}, origin_sources)
                found = (_tower.held_since(root, seen, rows=rows) if seen is not None
                         else _tower.train_holds(root, rows=rows))
            else:
                if seen is None:
                    return False
                if not _report.fetch_reports(root):
                    log("hold check: could not fetch the published reports — reading the ones this clone has")
                found = _tower.held_since(root, seen)
            direct = [b for b in aboard if b in found]
            if not direct:
                return False
            why = {b: f"`{found[b]['state']}` ({found[b].get('note') or 'no reason given'})" for b in direct}
            for b in aboard:
                if b in why:
                    continue
                under = next((h for h in direct if _git(root, "merge-base", "--is-ancestor", shas.get(h, h),
                                                        shas.get(b, b)).returncode == 0), None)
                if under:
                    why[b] = f"it contains {under}"
            for b in (b for b in aboard if b in why):
                held.append(b)
                log(f"{b} held during the run — {why[b]}; the rest is rebuilt without it")
                print(f"train: {b} held during the run — {why[b]}; rebuilding without it", file=sys.stderr)
            aboard = [b for b in aboard if b not in why]
            retried = False  # a new combination earns its own flake re-run
            return True
        except (EnvironmentRed, BaseRed):
            raise
        except Exception:
            _report_dropped(conflicts=False)
            raise

    def _new_test_offender(state: str, ran: str | None, again: bool, heal, rerun: list
                           ) -> tuple[str, list[str]] | None:
        """Rule 1's preconditions (plan Z, Decisions #378), then `_attribute_new`. Where they
        hold, the red tests' files on the red tree go to `red_files` first (#535 T2) —
        before `check_base` or a probe rebuilds `last_wt`."""
        nonlocal red_files
        if state != "red" or ran != "unit" or not again or heal is None or last_wt is None:
            return None
        if heal_v is not None and heal_v.load:
            return None  # a load red of the re-run is no verdict on a test (Neon r2-2)
        import testing_config  # noqa: PLC0415
        tree_cfg = testing_config.config_at(last_wt, "HEAD")
        ours = testing_config.config_at(root, config_sha or "HEAD")
        if tree_cfg is None or ours is None or tree_cfg.get("red_ids") != ours.get("red_ids"):
            log("rule 1 off: the tree's red_ids differ from the train's (a passenger changes the opt-in)")
            return None
        ids = flakes.red_again(heal, rerun)
        if not ids:
            return None
        try:
            red_files = _red_files(last_wt, heal, ids)
        except Exception:  # noqa: BLE001 — unknown red files blame as today
            red_files = None
        owner, why = _attribute_new(root, base, last_wt, aboard, shas, heal, ids)
        if owner is None:
            log(f"rule 1: no new-test offender — {why}")
            return None
        return owner, ids

    def solo_verdict(offender: str, *, solo_ran: bool, unclear: bool = False) -> str | None:
        """#535 T3, for a bisected offender whose own diff reaches no red test: its rule —
        "solo" (it ran red alone), "bisect" (as before: no evidence either way) — or None:
        it ran green alone with the suite run, and leaves this departure unattributed.
        A load or environment stop of the solo run passes through: nobody is blamed."""
        files = ", ".join(sorted(red_files or ()))
        if solo_ran:
            log(f"{offender} reaches no red test ({files}), but it already ran red alone — blamed")
            return "solo"
        if unclear:
            # the first prefix, it alone, was no clean red (undefined, or it did not merge alone)
            log(f"{offender} reaches no red test ({files}); its run alone was no clean red — blamed as before")
            return "bisect"
        tip = shas.get(offender)
        if not (isinstance(tip, str) and _FULL_SHA.fullmatch(tip)):
            log(f"{offender} reaches no red test ({files}); no commit SHA to name it by — blamed as before")
            return "bisect"
        if (why := _unattributed_before(root, tip)) is not None:
            log(f"{offender} reaches no red test ({files}), but {why} — blamed as before, no solo run")
            return "bisect"
        log(f"{offender} reaches no red test ({files}) — one run of it alone decides")
        saved = list(conflicted)
        try:
            sstate, smerged, _br = judged_load([offender], kind="probe", memo=False)
            how = green_how
        finally:
            conflicted[:] = saved  # a solo build that conflicts is no conflict with the batch
        if sstate == "red" and smerged == [offender]:
            log(f"{offender} alone: red — blamed")
            return "solo"
        if sstate == "green" and how is None and smerged == [offender]:
            return None
        log(f"{offender} alone: {sstate}" + (f" ({how}, no suite run)" if sstate == "green" and how else "")
            + ("" if smerged == [offender] else " — it did not merge alone") + " — blamed as before")
        return "bisect"

    def _known_base() -> str:
        """The base verdict this round reads: a Selection round's own, else the train's."""
        return round_base if search_sel is not None and round_base is not None else base_state

    def check_base() -> str:
        """The base's verdict. A full round caches it train-wide; a Selection round
        (`search_sel`) runs the base under the rebound Selection and keeps the verdict for
        this round only (LQ3) — a full verdict from an earlier round serves it."""
        nonlocal base_state, base_from_memo, round_base, round_base_memo
        if search_sel is None or base_state:
            if not base_state:
                base_state = judged_load([], kind="base")[0]
                if base_state == "red":
                    _record_base_red()
            return base_state
        if round_base is None:
            kept, base_from_memo = base_from_memo, False
            try:
                round_base = judged_load([], kind="base")[0]
                round_base_memo = base_from_memo
            finally:
                base_from_memo = kept
        return round_base

    def _red_base(aborted: str | None = None) -> int:
        """Main is red: nobody blamed in this round, nothing merged. A passenger dropped
        for a real red in an earlier round of this train is still reported. `aborted`:
        the reason, when a run that aborted twice made the train ask the base."""
        _end_round(measure, "base-red")
        if aborted is None:
            print("train: the combined tree is red and the base is red too — the "
                  "integration branch itself is red (gates or suite fail with nobody aboard); "
                  "no candidate blamed, "
                  "nothing merged — fix main first", file=sys.stderr)
            log("base red and combined red — aborted without blame")
        else:
            print(f"train: a suite run aborted twice ({aborted}), and the base, run fresh, is red — the "
                  "integration branch itself is red (gates or suite fail with nobody aboard); "
                  "no candidate blamed, nothing merged — fix main first", file=sys.stderr)
            log(f"a run aborted twice ({aborted}), the fresh base red — aborted without blame")
        _report_dropped(conflicts=False)
        _cleanup(root, stamp)
        return 1

    # `full` from here to before the push (v2.97 B7): after the preboard, whose probes are
    # seconds; a train that cannot take it ends in a round of its own, nothing built
    try:
        full_lane = _hold_full(root, stamp, log)
    except LaneHeld:
        rounds.append({"red_path": "lane-held", "runs": {}})
        raise
    # the abort rule's two exits (v2.95): a red fresh base is main's, a stop that blames
    # nobody still reports who was dropped for a real red in an earlier round — on every
    # environment stop of a round, the preflight's and a no-op suite's included; a passenger
    # that only conflicted is not reported there
    try:
        while aboard:
            # a round: the first run, and each one after a drop
            rounds.append({"red_path": None, "runs": {}})
            shadow_t0 = time.time()
            load_ctx = hit_ctx = None
            # what the retry below ran and proved is this round's only (refute r3-3): a round
            # whose retry is skipped (the abort rule counted it red) reads nothing stale
            ran, again, heal, rerun = None, False, None, []
            red_files = None
            round_sel = search_sel = round_base = None
            round_base_memo = False
            selected_verdict = quiet_verdict = False
            certified_full = None
            if frontend_lane:
                state, merged, branch = attempt(aboard, kind="frontend lane")
                if state != "green":
                    _end_round(measure, state)
                    line = f"frontend lane verdict: {state}; nobody is blamed, nothing merged"
                    log(line)
                    print(f"train: {line} (see {logfile})", file=sys.stderr)
                    _cleanup(root, stamp)
                    return 1
            else:
                state, merged, branch = attempt(aboard, kind="first")
                if outcome is not None and outcome.get("adaptive") and "first_attempt" not in outcome:
                    # U7.1: the first attempt as it ran, before the abort rule retries it
                    outcome["first_attempt"] = {"verdict": state, "boarded": len(aboard),
                                                "passengers": len(merged)}
                state, merged, branch = abort_rule(aboard, state, merged, branch, kind="first")
            aboard = merged
            with contextlib.suppress(Exception):
                _shadow_note(shadow_t0)
            if state == "green" or not aboard:
                _end_round(measure, "green" if state == "green" else "conflicts")
                if state == "green" and hit_ctx is not None:
                    # the tree a quiet re-run saw green earlier in this train (refute 2, B4)
                    _end_round(measure, "load")
                    log("environment: load — red under load, green at quiet load (earlier in this train); merging")
                    _load_ledger(hit_ctx["verdict"], "merged")
                if state == "green" and held_during_run():
                    continue
                break
            if red_ids and state == "red" and "red_tests" not in rounds[-1]:
                # read only, before any other run rebuilds the worktree: the board tree is this
                # one (after an abort, the last run's with the passengers; "suite-aborted" when
                # that run aborted too)
                rounds[-1]["red_tests"] = "gates-red" if red_in == "gates" else \
                    red_tests(last_wt, base, red_ids, red_cache)
                with contextlib.suppress(Exception):
                    notes = (measure.get("shadow") or {}).get("notes")
                    if notes and notes[-1]["round_index"] == len(rounds) - 1:
                        red = rounds[-1]["red_tests"]
                        if isinstance(red, dict) and notes[-1]["suite_ran"]:
                            # An interrupted metadata read leaves the existing ids as a lower bound.
                            notes[-1]["red_tests"] = {**red, "reason": "coverage metadata unavailable"}
                            notes[-1]["red_tests"] = _shadow_red_coverage(
                                last_wt, notes[-1]["gitdir"], red, last_suite["started"])
            if state == "undefined":
                if check_base() == "undefined":
                    _end_round(measure, "undefined")
                    print(f"train: the suite `{suite}` does not exist on the combined tree — fix the suite "
                          "command (merge_suite in docs/process/testing.local.json, or --suite where none "
                          "is set); nothing merged", file=sys.stderr)
                    log("suite undefined on the combined tree and on the base — aborted without blame")
                    # an offender dropped earlier may have been the one that brought
                    # the suite in: it still owes its fix, say so (downstream refutation)
                    _report_dropped()
                    _cleanup(root, stamp)
                    return 1
                # the base HAS the suite: a passenger removed or broke it (deleted
                # the make target, a script with CRLF line ends) — red, and no
                # flake re-run: a missing suite is not flaky (downstream refutation)
                log(f"suite undefined on the combined tree but defined on the base ({base_state}) — "
                    "a passenger removed or broke it: red")
                print(f"train: `{suite}` exists on the base but not on the combined tree — a passenger "
                      "removed or broke it; searching for it")
                retried = True
            searching = "retry"
            if not retried:
                # one more run of the SAME tree before anybody is blamed: red then
                # green on identical code is a flaky test (observed downstream: a
                # 5 s lock wait and a 5.1 s UI test under load 10 on 6 CPUs), not
                # an offender — bisecting a flake blames whoever sits in the prefix
                retried = True
                # v2.135 U7.2 (`train.touched_never_heal`): decided on the first red, before the
                # load wait and the whole ladder (review B4-r2 #1) — refusing only the narrowed
                # heal would fall through to `--retry` or a whole re-run that heals blind. Only
                # known ids: unknown ones follow the base
                touched_stop: list[str] = (_touched_red(last_wt)
                                           if never_heal and red_in == "suite" and state == "red" else [])
                # v2.119 T: red under host load waits first; that retry is the quiet re-run
                first_v = _load_after_red("first", quiet=False) if state == "red" and not touched_stop else None
                quiet = first_v is not None and first_v.load
                if quiet:
                    _load_wait(first_v, "first")
                heal = None
                if red_in == "suite" and narrowing and not needs_full and not (quiet and not first_v.known) and last_wt is not None and last_wt in suite_started \
                        and (suite_heal.get(last_wt) or {}).get("folder") is not None \
                        and not _changed_by_run(last_wt):
                    start, cleared = suite_started[last_wt]
                    h = suite_heal[last_wt]
                    heal = flakes.plan_narrow(last_wt, red_ids or [], folder=h["folder"], attempt=h["attempt"],
                                              start=start, before_tree=suite_before.get(last_wt),
                                              complete=cleared,
                                              make_failed=flakes.make_failed_targets("\n".join(h["keep"])))
                    if heal.no:
                        log(f"no narrowed re-run: {heal.no}")
                if never_heal and red_in == "suite" and last_wt is not None and heal is not None \
                        and heal.no is None:
                    hit, _unknown = receipts.classify(list(heal.retried), receipts.touched(last_wt, base),
                                                      last_wt, heal.rootkeys)
                    touched_stop = list(dict.fromkeys([*touched_stop, *hit]))
                # under a Selection no `--retry`: it re-runs what failed of the whole suite (T5)
                how, why = retry_plan(red_in, None if round_sel is not None or needs_full else retry,
                                      healable=heal is not None and heal.no is None)
                if quiet and not first_v.known:
                    # a test the thread banner or the suite timeout killed is in no failure list:
                    # never `--retry` or a unit re-run (round 2, A1)
                    how, why = "load", "red set unknown under load — rebuild and run the whole suite"
                elif how != "full" and (last_wt is None or _changed_by_run(last_wt)):
                    # the first run wrote into the tree (a snapshot baseline it
                    # generated, a lockfile): the worktree is no longer the judged
                    # tree, and a retry there could pass on that residue (refutation)
                    how, why = "full", "the first run changed the worktree — rebuild and run the whole suite"
                if touched_stop:
                    how = "unit" if how == "unit" else "none"
                    why = (f"{touched_stop[0]} is in a file the change touches — a touched test never heals"
                           + ("; the narrowed re-run only localizes" if how == "unit" else "; no retry"))
                log(f"red — retry of the same combined tree: {how} — {why} ({_load()})")
                # what the retry really ran decides what a green may claim (#263): only the
                # same suite on the same tree is a flake; a narrower command is a subset
                ran = "full"
                if how == "unit" and last_wt is not None and heal is not None:
                    ran = "unit"
                    if quiet:
                        load_ctx = _ctx(first_v, list(heal.retried))
                    with counted("retry_unit"):
                        state, unit_abort, again, rerun = _heal_units(last_wt, heal, localize=bool(touched_stop))
                    if state == "aborted" and touched_stop:
                        # no whole re-run behind a touched red: the first red stands
                        log(f"narrowed re-run aborted ({unit_abort}) — a touched red stands, no retry")
                        state = "red"
                    if state == "green":
                        selected_verdict = suite_sel.get(last_wt) is not None
                    if state == "aborted":
                        # the repeat rebuilds the tree and runs the whole suite (#490, as `--retry`)
                        last_abort, ran = unit_abort, "full"
                        if quiet:
                            load_ctx = _ctx(first_v, ["suite"])
                        state, merged, branch = abort_rule(aboard, state, aboard, branch, kind="retry_unit")
                        aboard = merged
                    elif state == "red" and quiet and heal_v is not None and heal_v.load:
                        pass  # red again at LOAD_AGAIN or more: decided below, whatever `again` says (B2)
                    elif state == "red" and not again and not touched_stop:
                        # code review B1: a re-run that proved nothing is no verdict on the tree —
                        # the retry it replaced runs (the first run's markers are back)
                        how, why = retry_plan(red_in, None if round_sel is not None or needs_full else retry)
                        if how != "full" and _changed_by_run(last_wt):
                            how, why = "full", "the re-run changed the worktree — rebuild and run the whole suite"
                        log(f"narrowed re-run proved nothing — retry: {how} — {why}")
                        ran = "full"
                    elif state == "red" and (again or not touched_stop):
                        log("a retried test failed again on the identical tree — a deterministic red")
                if how == "load":
                    ran = "full"
                    load_ctx = _ctx(first_v, ["suite"])
                    state, merged, branch = run_judged(aboard, kind="retry_load")
                    aboard = merged
                elif how == "gates" and last_wt is not None:
                    ran = "gates"
                    # the same tree, no judge before it: its own check point (v2.98 B1)
                    _halt_if_disk_full(last_wt, log)
                    with counted("retry_gates"):
                        state = "green" if timed("gates", _gates_of, last_wt, merge_target(last_wt)) else "red"
                    if state == "green" and suite:
                        red_in = "suite"
                        # the suite never ran behind the red gates
                        with counted("retry_full"):
                            if cfg and "train_select" in cfg:
                                state = judge(last_wt, kind="retry_full", board=True, memo=False, gates_done=True)
                            else:
                                state = full_suite(last_wt, _suite_key(last_wt, suite, merge_scope), "retry_full")
                        # U7.2 (review B4-r1 #5): the suite's first red behind a gate retry is
                        # classified before the load rule below can retry it
                        if state == "red":
                            touched_stop = _touched_red(last_wt)
                            if touched_stop:
                                log(f"{touched_stop[0]} is in a file the change touches — "
                                    "a touched test never heals; no retry")
                        # the rule outside the `counted` block: its repeat counts as a run of its own.
                        # A green repeat stays a gate flake, the suite ran green for the first time
                        if state == "aborted":
                            state, merged, branch = abort_rule(aboard, state, aboard, branch, kind="retry_full")
                            aboard = merged
                            if state != "green":
                                ran = "full"
                elif how == "unit":
                    pass  # ran above
                elif how == "none":
                    ran = "none"  # U7.2: no retry — the red stands, the search runs
                elif how == "failed" and last_wt is not None:
                    ran = "retry"
                    if quiet:  # the red stages, before `--retry` rewrites their markers (B4.3)
                        load_ctx = _ctx(first_v, _red_stages(last_wt))
                    with counted("retry_failed"):
                        state = timed("retry", _suite_run, last_wt, retry, "retry_failed")
                        if state != "aborted":
                            _collect_stage_times(last_wt, stages, stage_seen, log)
                        noop = certificate.noop_problem()
                        if noop and state == "green":
                            # `make -n` exits 0 having run nothing: no green to merge on (#265)
                            raise EnvironmentRed(f"the retry ran under an environment that runs no recipe ({noop})")
                    if state == "aborted":
                        # the repeat rebuilds the tree and runs the whole suite: `--retry` does not
                        # run again, and a green is the full suite's
                        ran = "full"
                        if quiet:
                            load_ctx = _ctx(first_v, ["suite"])
                        state, merged, branch = abort_rule(aboard, state, aboard, branch, kind="retry_failed")
                        aboard = merged
                    if state == "undefined" and ran == "retry":  # no such command on this tree: the whole suite
                        log("the --retry command does not exist on this tree — rebuilding for the whole suite")
                        ran = "full"
                        if quiet:
                            load_ctx = _ctx(first_v, ["suite"])
                        state, merged, branch = run_judged(aboard, kind="retry_full")
                        aboard = merged
                else:
                    if quiet:
                        load_ctx = _ctx(first_v, ["suite"])
                    state, merged, branch = run_judged(aboard, kind="retry_full")
                    aboard = merged
                # v2.119 T: every red retry passes the load rule (Neon B2). A quiet re-run red at
                # LOAD_AGAIN or more stops; a retry that was not quiet gets one quiet repeat —
                # always the whole suite on a rebuilt tree, never a second `--retry` (refute 1)
                if state == "red" and not touched_stop:
                    v = heal_v if ran == "unit" else _load_after_red(f"retry_{ran}", quiet=quiet)
                    if v is not None and v.load and quiet:
                        if not _backstop():
                            _load_stop(v, "red under load, and red again on its quiet re-run")
                        _load_ledger(v, "measured-red")
                    elif v is not None and v.load:
                        _load_wait(v, "retry")
                        quiet, first_v, ran = True, v, "full"
                        load_ctx = _ctx(v, ["suite"])
                        state, merged, branch = run_judged(aboard, kind="retry_load")
                        aboard = merged
                        again_v = _load_after_red("retry_load", quiet=True) if state == "red" else None
                        if again_v is not None and again_v.load and not _backstop():
                            _load_stop(again_v, "red under load, and red again on its quiet re-run")
                        if state == "red":
                            _load_ledger(v, "measured-red")
                    elif quiet:
                        _load_ledger(first_v, "measured-red")
                    if state == "red":
                        with contextlib.suppress(Exception):
                            _shadow_note_retry(ran)
                elif state == "red":
                    with contextlib.suppress(Exception):
                        _shadow_note_retry(ran)
                searching = ""
                if state == "green" and quiet:
                    _end_round(measure, "load")
                    if ran == "retry":
                        started, clean = suite_started.get(last_wt, (None, False))
                        if clean and started is not None and _every_stage_green(last_wt) \
                                and certificate.healed_complete(last_wt, started):
                            _certify_merge(last_wt, suite, suite_before.get(last_wt), certificate_env or [], log,
                                           merge_scope, before_suffix=(suite_heal.get(last_wt) or {}).get("suffix"),
                                           attribution=_receipt(last_wt), **_ctx_fields(last_wt))
                        else:
                            log("retry green, but not every stage of the scope ran green on this tree — "
                                "no merge certificate; the push runs the suite")
                    load_ctx = None
                    _load_ledger(first_v, "merged")
                    print(f"train: environment: load — red under load, green at quiet load; merging "
                          f"(see {logfile}; {_load()})", file=sys.stderr)
                    log("environment: load — red under load, green at quiet load; merging")
                    if held_during_run():
                        continue
                    break
                load_ctx = None
                if state == "green":
                    _end_round(measure, "gate-flaky" if ran == "gates" else "flaky")
                    if ran == "unit":
                        print(f"train: FLAKY — {', '.join(heal.red)} red, then green when re-run on the "
                              f"identical tree ({', '.join(heal.retried)}); "
                              f"merging (see {logfile}; {_load()})", file=sys.stderr)
                        log("red, then the red units green on the identical tree — flaky tests, merging")
                    elif ran == "retry":
                        # the suite ran whole on this tree and the retry re-ran what failed, green:
                        # certified only when every stage of the scope has a green marker now — a
                        # stage the first run never reached is no pass the retry made (#265, refute)
                        started, clean = suite_started.get(last_wt, (None, False))
                        if clean and started is not None and _every_stage_green(last_wt) \
                                and certificate.healed_complete(last_wt, started):
                            _certify_merge(last_wt, suite, suite_before.get(last_wt), certificate_env or [], log,
                                           merge_scope,
                                           before_suffix=(suite_heal.get(last_wt) or {}).get("suffix"),
                                           attribution=_receipt(last_wt))
                        else:
                            log("retry green, but not every stage of the scope ran green on this tree — "
                                "no merge certificate; the push runs the suite")
                        print(f"train: green under the retry command `{retry}` (it re-ran only what failed), "
                              f"red under the suite `{suite}` — flaky, or the two runs differ (flags, "
                              f"environment); merging "
                              f"(see {logfile}; {_load()})", file=sys.stderr)
                        log(f"red under `{suite}`, then green under the retry command `{retry}` — flaky or "
                            "the commands differ, merging")
                    elif ran == "gates":
                        print("train: the gates were red, then green on the identical tree — a gate flake"
                              + ("; the suite then ran green for the first time" if suite else "")
                              + f"; merging (see {logfile}; {_load()})", file=sys.stderr)
                        log("gates red then green on the identical tree — gate flake, merging")
                    else:
                        print("train: FLAKY — the combined tree was red, then green on the identical tree; "
                              f"merging, but the suite has a flaky test (see {logfile}; {_load()})", file=sys.stderr)
                        log("red then green on the identical tree — flaky suite, merging")
                    if held_during_run():
                        continue
                    break
            # #378 rule 1 (v2.120): a red test that exactly one passenger adds is that
            # passenger's — no probe, no base check. Only on the proof of this round's unit
            # re-run that failed again, not under load, not superseded by a later retry
            new = _new_test_offender(state, ran, again, heal, rerun)
            if new is not None:
                offender, ids = new
                blamed.append(offender)
                blame_sig[offender] = sorted(red_files) if red_files else None
                retried = False
                searching = ""
                rounds[-1]["offender"] = {"rule": "new-test", "candidate": offender, "ids": ids}
                log(f"red with {offender} aboard — it adds the red test(s) {', '.join(ids)}; dropped "
                    "without a search, rebuilding")
                print(f"train: red with {offender} aboard — it adds the red test(s); dropping it and rebuilding")
                aboard = [b for b in aboard if b != offender]
                _end_round(measure, f"dropped:{offender}")
                continue
            # before blaming anybody: is the base itself red (a broken main)?
            # Then no candidate is the offender.
            searching = "bisect"
            # the base and the probes run the Selection the round's red run ran, rebound (LQ3)
            search_sel = round_sel
            bv = check_base()
            if bv == "red":
                return _red_base()
            if bv == "undefined" and not told:
                # a passenger introduces the suite (its make target): the base
                # cannot be judged by it — that is not a red main
                told = True
                log("suite undefined on the base (a passenger introduces it) — base not comparable")
                print(f"train: `{suite}` does not exist on the base — a passenger introduces it; "
                      "the base is not judged red, the offender search continues")
            # the combination is red: find the first candidate whose prefix turns
            # it red (bisection over prefixes — O(log n) suite runs per offender),
            # drop it, and try the rest. Order is boarding order, so "first red
            # prefix" names the offender, not whoever happened to board last.
            lo, hi = 1, len(aboard)
            prefix_how = None  # source of the green without a suite run for aboard[:lo-1]
            first_red_alone = False  # #535: the prefix [aboard[0]] ran red, merged alone
            while lo < hi:
                mid = (lo + hi) // 2
                pstate, pmerged, _br = judged_load(aboard[:mid], kind="probe")
                if mid == 1:
                    first_red_alone = pstate == "red" and len(pmerged) == 1
                # a prefix without the passenger that defines the suite cannot be
                # judged by it — it is not the offender; where the base has the
                # suite, a prefix without it lost it: red
                if (pstate == "green" or (pstate == "undefined" and bv == "undefined")) \
                        and len(pmerged) == mid:
                    lo = mid + 1
                    prefix_how = green_how if pstate == "green" else None
                else:
                    hi = mid
            offender = aboard[lo - 1]
            # A real green prefix confirms the drop independently of the base's verdict.
            remembered = (round_base_memo if search_sel is not None and round_base is not None
                          else base_from_memo)
            if remembered and (lo == 1 or prefix_how is not None):
                detail = ("first passenger about to be blamed" if lo == 1 else
                          f"passenger {offender} about to be blamed after a prefix green without a run,")
                suffix = " (selection)" if search_sel is not None else ""
                log(f"{detail} on a remembered base — running the base{suffix}")
                if search_sel is not None:
                    # The rebound run decides only this Selection round (LQ3).
                    kept, base_from_memo = base_from_memo, False
                    try:
                        round_base = guard_state = judged_load([], kind="base", memo=False)[0]
                    finally:
                        base_from_memo, round_base_memo = kept, False
                else:
                    # A stop inside the run leaves the full verdict remembered.
                    base_state = guard_state = judged_load([], kind="base", memo=False)[0]
                    base_from_memo = False
                if guard_state == "red":
                    if search_sel is None:
                        _record_base_red()
                    return _red_base()
                if guard_state != "green":
                    raise EnvironmentRed("the base's suite was remembered green; run now it reads "
                                         f"{guard_state} — nobody is blamed (the host or the suite's command changed)")
            # #535 T3: an offender whose own diff provably reaches no red test is blamed only
            # on a red of its own: a first red prefix or a single passenger already is that
            # run; else one solo run decides — green, it leaves this departure unattributed
            rule = "bisect"
            if _reaches(root, base, shas.get(offender, offender), red_files, cfg) is False:
                rule = solo_verdict(offender, solo_ran=(lo == 1 and first_red_alone) or len(aboard) == 1,
                                    unclear=lo == 1 and not first_red_alone)
            if rule is None:
                unattributed.append({"branch": offender, "sha": shas[offender]})
                rounds[-1]["offender"] = {"rule": "unattributed", "candidate": offender}
                retried = False
                searching = ""
                log(f"red with {offender} aboard, but its own diff reaches no red test and it ran green alone "
                    "— left unattributed (no `blocked`: it rides the next train); rebuilding without it")
                print(f"train: red with {offender} aboard, but it does not reach the red test and runs green "
                      "alone — not blamed; it rides the next train. Rebuilding without it")
                aboard = [b for b in aboard if b != offender]
                _end_round(measure, f"dropped:{offender}")
                continue
            blamed.append(offender)
            blame_sig[offender] = sorted(red_files) if red_files else None
            rounds[-1]["offender"] = {"rule": rule, "candidate": offender}
            # the rest is a new combination: it earns its own flake re-run (the
            # base does not change — its verdict is kept)
            retried = False
            searching = ""
            log(f"red with {offender} aboard — dropped, rebuilding")
            print(f"train: red with {offender} aboard — dropping it and rebuilding")
            aboard = [b for b in aboard if b != offender]
            _end_round(measure, f"dropped:{offender}")
    except BaseRed as red_base:
        return _red_base(aborted=str(red_base))
    except EnvironmentRed:
        _report_dropped(conflicts=False)
        raise
    finally:
        full_lane.close()  # before the push: its hook takes `full` itself
    if not aboard:
        if rounds and str(rounds[-1]["red_path"]).startswith("dropped:"):
            _end_round(measure, "none-survived")  # the last drop left nobody aboard
        print("train: nothing survived" + (f" — held during the run: {', '.join(held)}" if held else "")
              + " — see " + str(logfile), file=sys.stderr)
        _report_dropped()
        _cleanup(root, stamp)
        return 1
    if _git(root, "merge-base", "--is-ancestor", local, base).returncode != 0:
        print(f"train: local {local} carries commits that are not on {p['base']} — push or drop them first; "
              f"a fast-forward is impossible and the train would publish a {local} without them",
              file=sys.stderr)
        _cleanup(root, stamp)
        return 2
    # the last check point (DeepSeek F1): the push and the fast-forward write into the
    # clone and the root's checkout — on a full disk that is a half-landed train, never a
    # passenger's fault: nothing merges, nobody is blamed, the earlier real drops are told
    try:
        _halt_if_disk_full(root, log)
    except DiskFull:
        _report_dropped(conflicts=False)
        raise
    if frontend_lane:
        lane_local_head = _out(root, "rev-parse", "HEAD")
        if _out(root, "rev-parse", p["base"]) != base or certificate.clean_tree_problem(root) \
                or _out(root, "symbolic-ref", "--short", "HEAD") != local:
            raise EnvironmentRed("the frontend lane's integration checkout or base changed before landing")
        require_clean_lane_head(last_wt, judged_lane_sha)
    if frontend_lane:
        staged = judged_lane_sha
    else:
        ref = f"refs/heads/{branch}"
        staged = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}", check=True).stdout.strip()
        if staged != _out(last_wt, "rev-parse", "--verify", "HEAD"):
            raise EnvironmentRed("the staging ref and checked-out tree differ before the critical hold")
    if not staged:
        raise EnvironmentRed("cannot identify the staging tree for the critical hold")
    hold_rows, critical_blocked = _check_critical_hold(root, staged, base, "train.staging")
    if critical_blocked:
        _report_dropped(conflicts=False)
        raise EnvironmentRed("; ".join(critical_blocked))
    # U3.7 (review r1 #3): the staged combination itself, before the push or the local
    # fast-forward — passengers that close nothing alone may close an umbrella together
    if closed := _umbrella_closing(root, base, {"the staged train": staged}):
        _report_dropped(conflicts=False)
        raise EnvironmentRed(f"the staged train {staged[:12]} {closed['the staged train']}")
    if push:
        # origin first, local second: a rejected push (branch protection, a
        # race with another push) must leave local main untouched and the
        # train branch in place — never a local main ahead of origin
        # from the staging worktree: a pre-push hook checks the pushed commit
        # against HEAD of the checkout it runs in — from the root that is main
        # the route marker rides on this one push: the pre-push guard
        # (merge_route.py) refuses a push to main that does not name its route
        push_wt = last_wt if frontend_lane else _train_worktree(root)
        push_args = [f"{staged}:refs/heads/{local}"]
        if selected_verdict and not _selection_route(root, push_wt, push=push, frontend_lane=frontend_lane):
            raise EnvironmentRed("a selected landing requires the standalone pre-push guard")
        if frontend_lane:
            hook_path = _out(push_wt, "rev-parse", "--git-path", "hooks/pre-push")
            hook = push_wt / hook_path if hook_path else None
            if hook is None or not hook.is_file() or not os.access(hook, os.X_OK):
                raise EnvironmentRed("frontend lane publication requires the project's executable pre-push hook")
            push_args = ["--no-follow-tags", f"{staged}:refs/heads/{local}"]
        # v2.135 I4 (review B4-r2 #5): the heads whose gates went red here ride on the push;
        # the hook then writes no reusable gate or push stamp of them
        taint = {receipts.GATE_TAINT_ENV: " ".join(sorted(gate_red))} if binding and gate_red else {}
        r = timed("push", lambda: _git(push_wt, "push", "origin", *push_args,
                                       env={MERGE_ROUTE_ENV: MERGE_ROUTE, **taint}))
        if r.returncode != 0:
            _end_round(measure, "push-rejected")
            log(f"push of {branch} to origin/{local} rejected: {r.stderr.strip()}")
            _clear_worktree(root, _train_worktree(root))
            said = "\n".join((r.stdout.strip() + "\n" + r.stderr.strip()).strip().splitlines()[-30:])
            remote = "[remote rejected]" in r.stderr or "protected branch" in r.stderr.lower()
            why = ("origin rejected it (branch protection? then open a PR from it)" if remote else
                   "the local pre-push hook refused it — its reasons are below; they name the gate")
            print(f"train: the push to {local} failed: {why}. Nothing merged locally; the train "
                  f"branch {branch} stays for inspection:\n{said}", file=sys.stderr)
            return 1
        if outcome is not None:
            outcome["landed_head"] = staged
            if selected_verdict:
                outcome["selected"] = True
        _record_hold_landing(root, staged, "train", hold_rows, aboard)
        if selected_verdict:
            for line in (r.stdout + "\n" + r.stderr).splitlines():
                if "merge-select certificate of tree" in line or "a selection certificate is no full pass" in line:
                    log(line)
        log(f"pushed {branch} as origin/{local}")
        if frontend_lane and (_out(root, "rev-parse", "HEAD") != lane_local_head
                              or _out(root, "symbolic-ref", "--short", "HEAD") != local
                              or certificate.clean_tree_problem(root)):
            _end_round(measure, "local-checkout-changed-after-push")
            print(f"train: pushed {judged_lane_sha} to origin/{local}; the local integration checkout "
                  "changed during the push, so no local fast-forward was attempted", file=sys.stderr)
            _cleanup(root, stamp)
            return 1
    _git(root, "merge", "--ff-only", staged, check=True)
    if not push:
        _record_hold_landing(root, staged, "train", hold_rows, aboard)
    if outcome is not None:
        outcome["branches"] = list(aboard)
        if not push and selected_verdict:
            outcome["selected"] = True
        if quiet_verdict:
            outcome["quiet"] = True
    log(f"{local} fast-forwarded to {branch} ({_out(root, 'rev-parse', '--short', 'HEAD')})")
    if push and certified_full is not None:
        tree, head, evidence, started, proof = certified_full
        if _out(root, "rev-parse", "HEAD") == head and certificate.evidence_tree(root) == tree:
            _record_full(tree, evidence, "green", head=head, ref=p["base"], started=started, proved_stages=proof)
    selected_note = "train judged selected tests only" if selected_verdict else ""
    quiet_note = " (no tests: quiet range)" if quiet_verdict else ""
    pushed_note = f" (pushed, {selected_note})" if selected_note else (" (pushed)" if push else "")
    print(f"train: {local} → {_out(root, 'rev-parse', '--short', 'HEAD')} with {', '.join(aboard)}"
          + pushed_note + quiet_note)
    import dispatch as _dispatch  # lazily, as tower does
    # a branch that moved since boarding merged at its boarded SHA (#391): its new
    # commits are unreviewed and unmerged — it stays, with its records and worktree.
    # A local branch at its boarded head or at the SHA that merged has not moved (#445:
    # a fast-forward to origin's tip during the run is none); `at` keeps the value read,
    # the one the local delete is guarded by. A branch that boarded at origin's tip has moved
    # too when origin's copy is no longer that tip, and one whose local rebase boarded when
    # origin's copy is neither the one boarding saw nor the merged SHA (`_origin_moved`);
    # `origin_at` keeps origin's value read, the one origin's delete is leased on
    at: dict[str, str] = {}
    origin_at: dict[str, str] = {}
    # such a branch whose copy on origin moved: its note — its new commits are on origin only
    origin_moved: dict[str, str] = {}

    def moved_since(b: str) -> bool:
        at[b] = _out(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{b}")
        if at[b] not in (seen_heads.get(b, shas[b]), shas[b]):
            return True
        if seen_heads.get(b, shas[b]) != shas[b]:
            expected = {shas[b]}
        elif b in origin_seen:
            expected = {origin_seen[b], shas[b]}
        else:
            return False
        said, theirs = _origin_moved(root, b, shas[b], expected)
        if said:
            origin_moved[b] = said
        elif theirs:
            origin_at[b] = theirs
        return said is not None

    moved = {b: shas[b] for b in aboard if b in shas and moved_since(b)}
    try:
        # merged now: their worktrees (each with its own venv/node_modules) are
        # residue — dispatch says which may go; asked before forget_branch drops records
        worktrees = {wt["branch"]: (wt, why) for wt, why in
                     _dispatch.merged_worktrees(root, local, [b for b in aboard if b not in moved])}
    except Exception as exc:  # noqa: BLE001 — cleanup after the merge: say so, never abort a landed train
        print(f"train: merged worktrees not checked — {exc}", file=sys.stderr)
        worktrees = {}
    remote_deletes: list[tuple[str, str | None, str | None]] = []
    for b in aboard:
        tip = shas.get(b) or b
        if b in shas and b not in moved and moved_since(b):
            # it moved while the merged ones were reported: re-read right before its own
            # report and cleanup (DeepSeek v2.90)
            moved[b] = shas[b]
        # a `Regression-of: #N` trailer names the issue a fix repairs, not one this
        # branch works on — it must neither file the merge under #N nor ask to close it.
        # What merged, against the base it merged on: after the push `origin/main`
        # contains the branch, and `origin/main..b` read nothing
        bodies = REGRESSION_LINE.sub("", _out(root, "log", "--format=%B", f"{base}..{tip}"))
        refs = sorted({int(n) for n in re.findall(r"(?<![\w/])#(\d+)\b", bodies)})
        if refs:
            print(f"train: {b} references issue(s) {', '.join('#' + str(n) for n in refs)} — "
                  "closed by GitHub where a commit says Closes; the steward closes the rest with the merge ref")
            log(f"{b} issues: {refs}")
        if b in moved:
            # no `done`, no forget: its worker is still at it, and its issues with it.
            # Known rest: a `Closes #N` of the boarded commits closes N all the same
            said = origin_moved.get(b) or (f"{b} moved since boarding — merged at {moved[b][:12]}; its new "
                                           "commits need their own review and train")
            print(f"train: {said}")
            log(said)
            continue
        try:
            _report.write_report(root, "done", issue=refs[0] if refs else None,
                                 note=f"merged by train {stamp}" + (f" ({selected_note})" if selected_note else "")
                                 + (f"; issues {refs}" if refs else "") + quiet_note, worker=b)
        except SystemExit:
            pass
        try:
            kept = _dispatch.forget_branch(root, b) or set()  # merged: its issues are placed on it no more
        except Exception as exc:  # noqa: BLE001 — bookkeeping after the merge: say so, never abort a landed train
            print(f"train: dispatch still places {b}'s issues on it — could not forget it: {exc}",
                  file=sys.stderr)
            kept = set()
        if b in kept:
            # v2.142 (C6): its record outlived the wait (`reap-busy` holds it): the worktree and
            # the ref stay, so the next reap finds the branch again and retires the record
            said = f"{b}'s dispatch record is kept — its slot is busy; its worktree and branch stay for the next reap"
            print(f"train: {said}")
            log(said)
            continue
        if b in worktrees:
            wt, why = worktrees[b]
            if why:
                print(f"train: worktree {wt['path']} of {b} kept — {why}")
            else:
                try:
                    failed = _dispatch.remove_worktree(root, wt["path"], local)
                except Exception as exc:  # noqa: BLE001 — a note, never a train failure
                    failed = str(exc)
                print(f"train: worktree {wt['path']} of {b} " + (f"not removed — {failed}" if failed else "removed"))
                log(f"worktree {wt['path']} of {b}: {failed or 'removed'}")
        if not keep_branches and _delete_local_branch(root, b, shas.get(b), local_sha=at.get(b)):
            if push:
                remote_deletes.append((b, shas.get(b), origin_at.get(b)))
    if remote_deletes:
        _delete_remote_branches(root, remote_deletes, log)
    if _report.publish_if_steered(root) is False:
        # the other host counts these issues in progress until a sync carries the `done`
        print("train: the `done` reports are written but not published", file=sys.stderr)
    _cleanup(root, stamp)
    _report_dropped()
    if deploy:
        deployed = timed("deploy", lambda: _sh(root, deploy, log, timeout=deploy_timeout)) == "green"
        if outcome is not None:
            outcome["deployed"] = deployed
        if not deployed:
            print("train: deploy failed — the merge stands, the deploy does not; see " + str(logfile), file=sys.stderr)
            return 1
    return 0


def _origin_moved(root: Path, b: str, sha: str, expected: set[str]) -> tuple[str | None, str | None]:
    """After the merge, for a branch whose origin copy boarding read (#445) — origin's tip
    that merged, or the pre-rebase copy of a local rebase that merged: `(None, origin's SHA)`
    while origin's `b` is one of `expected`, else `(note, None)` — it moved, is gone, or
    cannot be read (unknown counts as moved: `done`, the forget and the deletes would strand
    what a worker pushed during the run). `ls-remote` through `_git`: no prompt, bounded
    like the fetch."""
    r = _git(root, "ls-remote", "origin", f"refs/heads/{b}")
    if r.returncode != 0:
        why = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"exit {r.returncode}"
        return (f"origin's {b} could not be read after the merge ({why}) — merged at {sha[:12]}; "
                "kept with its records and its local branch: if it moved, its new commits need their own "
                "review and train"), None
    theirs = next((line.split()[0] for line in r.stdout.splitlines()
                   if line.split()[1:] == [f"refs/heads/{b}"]), None)
    if theirs in expected:
        return None, theirs
    return (f"origin's {b} moved during the run — its new commits need their own review and train "
            f"(merged at {sha[:12]}, origin now {theirs[:12] if theirs else 'without it'})"), None


def _delete_local_branch(root: Path, b: str, sha: str | None, *,
                         local_sha: str | None = None) -> bool:
    """Delete local branch `b` only as boarded (#391); returns True if deleted."""
    if sha is None:
        d = _git(root, "branch", "-d", b)
    elif _checked_out(root, b):
        d = subprocess.CompletedProcess([], 1, "", "checked out in a worktree")
    else:
        d = _git(root, "update-ref", "-d", f"refs/heads/{b}", local_sha or sha)
    if d.returncode != 0:
        print(f"train: local branch {b} kept — {d.stderr.strip().splitlines()[-1] if d.stderr.strip() else 'delete refused'} "
              "(checked out in a worktree, or moved?); origin copy kept too", file=sys.stderr)
        return False
    return True


def _parse_push_porcelain(stdout: str) -> dict[str, tuple[str, str]]:
    """Map destination ref (`refs/heads/...`) -> `(flag, summary)` from `git push --porcelain`."""
    out: dict[str, tuple[str, str]] = {}
    for line in stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        flag = parts[0].strip()
        refspec = parts[1].strip()
        summary = parts[2].strip() if len(parts) >= 3 else ""
        if ":" in refspec:
            _, to_ref = refspec.split(":", 1)
            out[to_ref] = (flag, summary)
    return out


def _is_lease_reject(flag: str, summary: str) -> bool:
    if flag != "!":
        return False
    low = summary.lower()
    if "[remote rejected]" in low:
        return "stale info" in low or "does not exist" in low
    return "stale info" in low or "[rejected]" in low or "remote ref" in low


def _delete_remote_branches(root: Path, items: list[tuple[str, str | None, str | None]], log,
                            *, chunk_size: int = 50) -> None:
    """Delete merged passenger branches on origin in non-atomic `--porcelain` batches
    (v2.105 P4.4 M5). Never uses `--atomic`; parses per-ref porcelain status so only
    lease/rejected refs enter the batched `ls-remote` / ancestor-retry / moved path."""
    plain = [b for b, sha, _ in items if sha is None]
    for i in range(0, len(plain), chunk_size):
        _git(root, "push", "origin", "--delete", *plain[i:i + chunk_size])

    leased = [(b, sha, osha) for b, sha, osha in items if sha is not None]
    for i in range(0, len(leased), chunk_size):
        batch = leased[i:i + chunk_size]
        leases = [f"--force-with-lease=refs/heads/{b}:{osha or sha}" for b, sha, osha in batch]
        specs = [f":refs/heads/{b}" for b, _, _ in batch]
        r = _git(root, "push", "--porcelain", *leases, "origin", *specs)
        status = _parse_push_porcelain(r.stdout)
        lease_failed: list[tuple[str, str]] = []
        for b, sha, _osha in batch:
            flag, summary = status.get(f"refs/heads/{b}", ("", ""))
            if flag == "-":
                continue
            if _is_lease_reject(flag, summary):
                lease_failed.append((b, sha))
            else:
                why = summary or (r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"exit {r.returncode}")
                print(f"train: origin's {b} not deleted ({why})", file=sys.stderr)
                log(f"origin's {b} not deleted ({why})")
        if not lease_failed:
            continue
        # Single batched ls-remote to classify lease-failed refs: absent vs lagging vs moved
        ls = _git(root, "ls-remote", "origin", *(f"refs/heads/{b}" for b, _ in lease_failed))
        if ls.returncode != 0:
            why = ls.stderr.strip().splitlines()[-1] if ls.stderr.strip() else f"exit {ls.returncode}"
            for b, _ in lease_failed:
                print(f"train: origin's {b} kept — could not read origin ({why})", file=sys.stderr)
                log(f"origin's {b} kept — ls-remote failed ({why})")
            continue
        remote_shas: dict[str, str] = {}
        for line in ls.stdout.splitlines():
            rsha, _, rref = line.partition("\t")
            if rref.strip():
                remote_shas[rref.strip()] = rsha.strip()
        retry: list[tuple[str, str, str]] = []
        for b, sha in lease_failed:
            theirs = remote_shas.get(f"refs/heads/{b}")
            if not theirs:
                continue  # origin never had it or already gone
            if _git(root, "merge-base", "--is-ancestor", theirs, sha).returncode == 0:
                retry.append((b, sha, theirs))
            else:
                print(f"train: origin's {b} kept — it moved since boarding (a push from elsewhere); "
                      f"its new commits need their own review and train", file=sys.stderr)
                log(f"origin's {b} kept — moved since boarding")
        if retry:
            r2 = _git(root, "push", "--porcelain",
                      *(f"--force-with-lease=refs/heads/{b}:{theirs}" for b, _, theirs in retry),
                      "origin", *(f":refs/heads/{b}" for b, _, _ in retry))
            status2 = _parse_push_porcelain(r2.stdout)
            for b, _sha, _theirs in retry:
                flag, summary = status2.get(f"refs/heads/{b}", ("", ""))
                if flag == "-":
                    continue
                if _is_lease_reject(flag, summary):
                    print(f"train: origin's {b} kept — it moved since boarding (a push from elsewhere); "
                          f"its new commits need their own review and train", file=sys.stderr)
                    log(f"origin's {b} kept — moved since boarding")
                else:
                    why = summary or (r2.stderr.strip().splitlines()[-1] if r2.stderr.strip() else f"exit {r2.returncode}")
                    print(f"train: origin's {b} not deleted ({why})", file=sys.stderr)
                    log(f"origin's {b} not deleted ({why})")


def _checked_out(root: Path, b: str) -> bool:
    """Is `b` the branch of a worktree of this clone? None readable counts as yes."""
    r = _git(root, "worktree", "list", "--porcelain")
    return r.returncode != 0 or f"branch refs/heads/{b}" in r.stdout.splitlines()


def _drop_receipt(root: Path, branch: str, oid: str | None, cause: str, stamp: str,
                  signature: list[str] | None = None, *, report: dict | None = None) -> None:
    """v2.135 U1.4 (`autopilot.repair`): the drop receipt next to the prose `blocked` — only with
    the exact boarded OID (dispatch derives the offer id from branch and OID; no OID, no receipt:
    the prose stands). `signature`: the red tests' files, or the preboard command. `report`: the
    train's own `blocked` record just written — the receipt names it, so the launch gate reads
    past exactly that report and no other."""
    if not oid:
        return
    try:
        import dispatch as _dispatch  # noqa: PLC0415
        if _dispatch._repair_armed_quiet(root):
            _dispatch.write_drop_receipt(root, branch=branch, oid=oid, cause=cause, round_=stamp,
                                         signature=signature, report=report)
    except Exception as exc:  # noqa: BLE001 — a lost receipt is no repair; the prose report stands
        print(f"train: drop receipt for {branch} not written — {exc}", file=sys.stderr)


def _write(root: Path, state: str, note: str, worker: str) -> dict | None:
    try:
        # no slot lock: the train holds its own lock (outside the slot order), and its drop
        # lines are `tower._train_written`, read by no slot check (v2.142)
        return _report.write_report(root, state, issue=None, note=note, worker=worker, slot_lock=False,
                                    blocked_class="red" if state == "blocked" else None)
    except SystemExit:
        return None


def _cleanup(root: Path, stamp: str) -> bool:
    if not _clear_worktree(root, _train_worktree(root)):
        return False
    branch = f"train/{stamp}"
    if _git(root, "branch", "-D", branch).returncode == 0:
        return True
    return _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 1


def conflict_hints(root: Path, cands: list[dict]) -> list[dict]:
    """Pairwise conflicts among the candidates that may board, as git's own merge
    of the two tips sees them (`check_review._auto_merge`): {"branches": [a, b],
    "paths": [...]}, `paths` None where git could not tell — never read as clean.
    A note for `plan` only: `run` calls `plan()` and must not pay for it (#379);
    the run itself drops the later of a conflicting pair (`build_train`). Pairs
    come in boarding order — oldest first, the order `_run_batch` sorts by — so
    "the later" is the one the run drops (refute v2.87: listing order named the
    wrong branch)."""
    seated = [c for c in cands if c["eligible"]]
    rank = {c["branch"]: c["board_rank"] for c in seated if type(c.get("board_rank")) is int}
    aboard = [c["branch"] for c in sorted(seated, key=lambda c: (rank.get(c["branch"], len(rank)),
                                                                 -(c.get("hours_waiting") or 0)))]
    tip = {c["branch"]: c.get("sha") or c["branch"] for c in cands}  # as boarding judged them (#391)
    pairs = [(first, second) for i, first in enumerate(aboard) for second in aboard[i + 1:]]
    _review._auto_merges(root, [(tip[first], tip[second]) for first, second in pairs])  # one git for all (#398)
    hints: list[dict] = []
    for first, second in pairs:
        merged = _review._auto_merge(root, tip[first], tip[second])
        if merged is None or merged[1]:
            hints.append({"branches": [first, second],
                          "paths": sorted(merged[1]) if merged is not None else None})
    return hints


def _board_note(c: dict) -> str:
    """Which copy boards and why (#445): `board_note`, with the SHAs where origin's tip boards."""
    if c["sha"] == c["seen_sha"]:
        return c["board_note"]
    return f"{c['board_note']} ({c['seen_sha'][:12]} → {c['sha'][:12]})"


def _origin_tip_lines(p: dict) -> list[str]:
    """The passengers whose local and origin copies differ (#445) — aboard at origin's tip,
    or at a local rebase of it — as `run` says them before the first build."""
    return [f"train: {c['branch']} {_board_note(c)}"
            for c in p["candidates"] if c["eligible"] and c.get("board_note")]


def _candidate_lines(c: dict) -> list[str]:
    """One candidate as `plan` shows it: its line, then its reasons. A branch
    that cannot board was read no further (#426): a short line; so is one whose
    local and origin copies diverged (#445)."""
    reasons = [f"      - {r}" for r in c["reasons"]]
    if c.get("diverged"):
        return [f"  · {c['branch']} (+{c['ahead']}/-{c['behind']}, held: local and origin diverged)"] + reasons
    if c.get("board_note"):
        reasons.insert(0, f"      - {_board_note(c)}")
    if c.get("skipped"):
        return [f"  · {c['branch']} (+{c['ahead']}/-{c['behind']}, not read further: it cannot board)"] + reasons
    mark = "✓" if c["eligible"] else "·"
    extra = f" — {c['by']}" if c.get("by") and c["eligible"] else ""
    held = c.get("keeps_open") or []
    keeps = f", keeps {', '.join(f'#{n}' for n in held)} open" if held else ""
    line = (f"  {mark} {c['branch']} (+{c['ahead']}/-{c['behind']}, {c.get('files', 0)} file(s), "
            f"{c.get('hours_waiting', '?')} h, {c.get('deviations', 0)} DoD deviation(s){keeps}){extra}")
    return [line] + reasons


def _no_lead_lines(p: dict) -> list[str]:
    n = p.get("no_lead") or 0
    return [f"  {n} branch(es) without a lead on {p['base']} — merged or empty, not candidates"] if n else []


def left_behind(p: dict) -> list[str]:
    """Who does not board, and why (#399): every candidate that is not eligible, as
    `render_plan` shows it, and the branches without a lead."""
    return [line for c in p["candidates"] if not c["eligible"] for line in _candidate_lines(c)] + _no_lead_lines(p)


def render_plan(p: dict) -> str:
    lines = [f"train plan — base {p['base']}: {'READY' if p['ready'] else 'hold'} ({p['why']})"]
    if a := p.get("adaptive"):
        lines.append(f"  adaptive train: k={a['k']} (max {a['max_aboard']})"
                     + (f"; next time first: {', '.join(o['branch'] for o in a['overflow'])}" if a["overflow"] else ""))
    for c in p["candidates"]:
        lines += _candidate_lines(c)
    lines += _no_lead_lines(p)
    for h in p.get("conflicts") or []:
        first, second = h["branches"]
        if h["paths"] is None:
            lines.append(f"  note: {first} × {second}: could not check for a conflict (git merge-tree)")
        else:
            lines.append(f"  note: {first} × {second} conflict ({', '.join(h['paths'])}) — merged in "
                         f"this order, the train drops {second} unless {first} is dropped first")
    if deploy_risks := p.get("deploy_risks"):
        lines.extend(deploy_risks["lines"])
    return "\n".join(lines)


# #506: the keys of the testing config the train's certificates and heal read. The
# push hook reads the pushed tree's committed file, so a launching checkout whose
# committed config differs from the base's certifies under evidence the hook never
# looks up (S's selection keys join where S ships, I-5)
TRAIN_CONFIG_KEYS = ("merge_suite", "merge_scope", "certificate_env", "red_ids")
_DRIFT_HOOK = "the push hook reads the tree's, so the merge certificate would not match"
_DRIFT_WHY = {"red_ids": "the train would heal by a list the tree no longer has",
              "certificate_env": "the train would certify under names the tree no longer lists"}
# what a passenger's own change of a key means for this train (LQ7, a note; refute cr1-2)
_PASSENGER_EFFECT = {
    "merge_suite": "the push runs the tree's suite again",
    "merge_scope": "the push runs the tree's suite again",
    "certificate_env": "the train certifies under the tree's names as well",
    "red_ids": "this train heals by its own red_ids; rule 1 is off",
}


def _passenger_effect(keys: list[str]) -> str:
    return "; ".join(dict.fromkeys(_PASSENGER_EFFECT.get(k, "the push reads the tree's config") for k in keys))


def train_config_keys() -> tuple[str, ...]:
    import testing_config  # noqa: PLC0415
    extra = tuple(k for k in getattr(testing_config, "SELECTION_KEYS", ()) if k not in TRAIN_CONFIG_KEYS)
    return TRAIN_CONFIG_KEYS + extra


def _config_drift(root: Path, ours: str, theirs: str) -> tuple[list[str], str | None]:
    """The train keys whose committed values differ between `ours` and `theirs` (each
    read with `.get`: absent on both is equal), or `([], note)` when a side cannot be
    read — a broken config may be fixed by a passenger, the hook judges the tree."""
    import testing_config  # noqa: PLC0415
    mine, base = testing_config.config_at(root, ours), testing_config.config_at(root, theirs)
    if mine is None or base is None:
        side = f"{ours[:12]}'s" if mine is None else f"{theirs[:12]}'s"
        return [], (f"{side} committed testing config cannot be read — not compared with the "
                    "train's (#506); the push hook judges the tree's")
    return [k for k in train_config_keys() if mine.get(k) != base.get(k)], None


def _drift_reason(keys: list[str]) -> str:
    whys = [_DRIFT_WHY.get(k, _DRIFT_HOOK) for k in keys]
    return "; ".join(dict.fromkeys(whys))


def resolve_suite(cli: str | None, merge_suite: str | None, *,
                  differs_ok: bool) -> tuple[str | None, str | None, str | None]:
    """(suite to run, refusal, note to log) for `run --suite`. With `merge_suite`
    configured, the push to main looks the merge certificate up under that
    command, so `--suite` must be it — finish.py's rule, equal after `strip` —
    and the run uses `merge_suite` itself: the certificate's evidence is then the
    hook's string exactly (#381). `--suite-differs-ok` lets a deliberate
    difference through and names it for the train log. Without `merge_suite`
    the caller's command runs as before."""
    if not cli or not merge_suite:
        return cli or merge_suite, None, None
    if cli.strip() == merge_suite:
        return merge_suite, None, None
    if differs_ok:
        return cli, None, (f"--suite-differs-ok: running `{cli}`, not merge_suite `{merge_suite}` — "
                           "its merge certificate will not match the push, which runs merge_suite again")
    return None, (f"train: --suite `{cli}` is not merge_suite `{merge_suite}` of "
                  "docs/process/testing.local.json — the push to main looks the merge certificate up "
                  "under merge_suite, so a certificate of this run would never match and the push "
                  "runs the suite again. Drop --suite (it defaults to merge_suite) or make it equal; "
                  "--suite-differs-ok only when the difference is deliberate — a passenger changes "
                  "merge_suite itself; nothing boarded"), None


def main(argv: list[str]) -> int:
    # a parent's marker is no run of this train: no selector, check or other child of
    # the train inherits it — the suite runs get their own (`_marked_sh`)
    os.environ.pop(SUITE_ABORT_ENV, None)
    os.environ.pop(flakes.SELECT_ENV, None)  # only the train's own runs carry one (I-4)
    os.environ.pop(ARMED_CONTEXT_ENV, None)  # only the armed push carries it, to its frame
    if argv == ["armed-authorize"]:
        return _armed_authorize_main()
    p = argparse.ArgumentParser(prog="train.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    comparison = sub.add_parser("depart", help="record a comparison decision")
    comparison.add_argument("--root", default=".")
    comparison.add_argument("--allow-armed", action="store_true")
    arm = sub.add_parser("arm", help="arm departure after a comparison week")
    arm.add_argument("--root", default=".")
    mode = arm.add_mutually_exclusive_group(required=True)
    mode.add_argument("--why")
    mode.add_argument("--status", action="store_true")
    disarm = sub.add_parser("disarm", help="revoke the current arm decision")
    disarm.add_argument("--root", default=".")
    disarm.add_argument("--why")
    for name in ("plan", "run"):
        s = sub.add_parser(name)
        s.add_argument("--min-candidates", type=int)
        s.add_argument("--max-wait-hours", type=float, default=os.environ.get("PROCESS_TRAIN_MAX_WAIT_H", "4"))
        s.add_argument("--root", default=".")
    sub.choices["plan"].add_argument("--json", action="store_true")
    r = sub.choices["run"]
    r.add_argument("--suite", help="the full suite command, run once on the combined tree "
                                   "(default: merge_suite of docs/process/testing.local.json; with "
                                   "merge_suite set, another command is refused)")
    r.add_argument("--suite-differs-ok", action="store_true",
                   help="run a --suite other than merge_suite on purpose (a passenger changes "
                        "merge_suite itself); logged in the train log")
    r.add_argument("--preflight", help="an environment check run once before the gates; red stops the "
                                       "run without blaming anybody (default: preflight of "
                                       "docs/process/testing.local.json)")
    r.add_argument("--preboard", help="a check of seconds run on base+candidate before each candidate "
                                      "boards; red twice keeps it off the train (default: preboard of "
                                      "docs/process/testing.local.json; \"\" runs none)")
    r.add_argument("--retry", help="after a red suite: re-run what failed and what did not run, on the same "
                                   "tree (default: the whole suite again)")
    r.add_argument("--deploy", help="run once after the fast-forward (and push)")
    r.add_argument("--push", action="store_true")
    r.add_argument("--frontend-lane", action="store_true", help="judge and land one opted-in frontend passenger")
    r.add_argument("--force", action="store_true", help="depart regardless of min/max-wait")
    r.add_argument("--keep-branches", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    if a.command in ("arm", "disarm"):
        return _change_arm(a)
    if a.command == "depart":
        status, message = _compare_departure(a.root, allow_armed=a.allow_armed)
        print(message, file=sys.stderr if status else sys.stdout)
        return status
    if a.command == "run" and a.frontend_lane:
        refused = [f"--{name.replace('_', '-')}" for name in
                   ("deploy", "suite", "min_candidates", "preboard", "retry") if getattr(a, name) is not None]
        if a.suite_differs_ok:
            refused.append("--suite-differs-ok")
        if refused:
            print(f"train: --frontend-lane refuses {', '.join(refused)}", file=sys.stderr)
            return 2
    min_candidates = a.min_candidates if a.min_candidates is not None else int(os.environ.get("PROCESS_TRAIN_MIN", "3"))
    if a.command == "run" and _refuse_git_overrides():
        return 2
    root = Path(_out(Path(a.root).resolve(), "rev-parse", "--show-toplevel") or a.root).resolve()
    if a.command == "plan":
        if local_integration(root) is None:
            # a fresh repo without commits: nothing can board yet — a state, not an error
            print("train plan: hold — no local main/master branch yet (no commits)")
            return 0
        import testing_config  # noqa: PLC0415

        try:
            result = plan(root, min_candidates=min_candidates, max_wait_hours=a.max_wait_hours)
        except testing_config.ConfigError as exc:
            print(f"train: {exc} — fix it first", file=sys.stderr)
            return 2
        # computed here, not in plan(): `run` calls plan() and must not pay for the hint (#379)
        result["conflicts"] = conflict_hints(root, result["candidates"])
        from risks import Snapshot, collect, deploy_result, is_object_id  # noqa: PLC0415

        base_sha = result.get("base_sha")
        if is_object_id(base_sha):
            try:
                snapshot = collect(root, base_sha, exact=True)
            except Exception:  # noqa: BLE001 — the preview is advisory
                snapshot = Snapshot(base_sha, error="risk register unavailable")
        else:
            snapshot = Snapshot(None, error="integration base is missing or is not a full object ID")
        result["deploy_risks"] = deploy_result(snapshot)
        result.pop("reports_seen", None)  # the run's comparison set, not the plan's word
        result.pop("origin_reports_seen", None)
        print(json.dumps(result, indent=2) if a.json else render_plan(result))
        return 0
    import testing_config  # noqa: PLC0415

    # #506, refute r2-1: the commit whose config the train loads — compared, not a later HEAD
    cfg_sha = _out(root, "rev-parse", "HEAD")
    try:
        raw_cfg, cfg = _load_train_config(root)
    except testing_config.ConfigError as exc:
        print(f"train: {exc} — fix it first; the suite and the certificates read it", file=sys.stderr)
        return 2
    suite, refusal, suite_note = ((None, None, None) if a.frontend_lane else
                                 resolve_suite(a.suite, cfg["merge_suite"] if cfg else None,
                                               differs_ok=a.suite_differs_ok))
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    # the configured environment check is the train's too; an explicit one wins,
    # `--preflight ""` included (none for this run)
    # and every stack's own after it (#373) — always, `--preflight` replaces only the
    # global one: a merge runs every stack, so any non-zero exit, 3 ("this host cannot
    # run it") included, is the environment, never a red train
    preflight = a.preflight if a.frontend_lane else _preflight_command(cfg, a.preflight)
    # the configured preboard check likewise; `--preboard ""` runs none for this run (#386)
    preboard = a.preboard if a.preboard is not None else (
        shlex.join(cfg["preboard"]) if cfg and cfg["preboard"] else "")
    return run(root, suite=suite, deploy=a.deploy, push=a.push, min_candidates=min_candidates,
               max_wait_hours=a.max_wait_hours, force=a.force, keep_branches=a.keep_branches,
               dry_run=a.dry_run, retry=a.retry, preflight=preflight,
               certificate_env=cfg["certificate_env"] if cfg else [],
               merge_scope=cfg["merge_scope"] if cfg else None, suite_note=suite_note,
               red_ids=cfg["red_ids"] if cfg else None,
               test_workers=cfg.get("test_workers") if cfg else None,
               timeout_signatures=cfg.get("timeout_signatures") if cfg else None,
               preflight_timeout=cfg["preflight_timeout"] if cfg else testing_config.DEFAULT_PREFLIGHT_TIMEOUT,
               preboard=preboard if not a.frontend_lane and preboard.strip() else None,
               preboard_timeout=cfg["preboard_timeout"] if cfg else testing_config.DEFAULT_PREBOARD_TIMEOUT,
               suite_timeout=cfg.get("merge_suite_timeout") if cfg else None,
               deploy_timeout=cfg.get("deploy_timeout") if cfg else None,
               config_check=True, cfg_sha=cfg_sha or None, cfg=cfg, shadow_raw=raw_cfg,
               **({"frontend_lane": True} if a.frontend_lane else {}))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
