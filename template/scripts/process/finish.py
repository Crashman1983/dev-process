#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6,<7"]
# ///
"""finish: the merge-tail checker — is this branch actually done?

The failures this exists for are all tail failures observed in production:
a plan merged without its clearing pass, a pass recorded but the plan never
archived, a merge that left branch and worktree behind. `/finish` runs the
tail as ONE readable verdict instead of a ritual scattered over four docs.

Read-only by default: it verifies and then PRINTS the exact remaining
commands. With `--apply` it executes the deterministic part itself
(cost commit, archive commit, rebase; then merge, push and branch delete only behind the
batch's full suite, `--tests CMD` or `--tests-passed`, or for a quiet range
(bookkeeping and inert paths only, `quiet.py`) without a test run and without
a certificate) — every step prints its command and the first failure stops in
a state git explains. A green
`--tests` that is the project's `merge_suite` (`testing.local.json`) on a
clean tree writes the `merge` certificate, so the push to main runs no suite
again; `--tests` alone runs that `merge_suite`. `--tests-passed` is a claim
and certifies nothing — it is refused while `merge_suite` is set (#255), and
without one the push runs the suite itself.

The `--tests` run (its host check included) holds the lane `full`, as the
train does (v2.97 B7): one heavy run per host. Past the lane's wait it exits
75 naming the holder — the suite did not run, nothing is merged. A project
with its own `scripts/lane.py` holds its lanes itself; finish holds none.

The cost commit (v2.94 E2, only with the telemetry module) comes right before the
archive commit, in the run that writes it: `docs: record cost — #<issue>`, the journal's
COST lines per phase of the branch's issue (wall time including waits). No line for a
work without a dispatch record or an issue in its branch name, none twice on a branch,
and a cost commit that fails leaves the journal as it was and merges on.

A repository without any remote (`git remote` prints nothing, #330) merges
locally: no fetch (a local `<default>` ahead of the branch is rebased in), the
gates run with the merge target as the push to main would run them, then the
fast-forward — no push, no route marker, no certificate — and the merged
branch is deleted. `--tests-passed` is refused there: no pre-push runs the
suite behind the claim, so `--tests CMD` runs it. A remote-tracking ref the
gates anchor on is stale there by construction; it blocks until removed, and
one git cannot list blocks too.

Checks, in order:
  1. on a feature branch (finishing main is meaningless)
  2. worktree clean (an unfinished tree cannot be finished)
  3. every active tier-2+ plan THIS BRANCH OWNS has its clearing REVIEW pass
     (verdict=pass, matching work id, tier>=plan tier) or a review-waived
     line — the exact arithmetic of the review gate, imported from
     check_review (one owner). Owned = the plan file is in the branch's
     committed range, or a commit in that range claims the plan's issue;
     somebody else's decision paper sitting in the tree is neither this
     branch's review debt nor its archiving duty. Without a determinable
     merge base the check stays conservative (every active plan).
  4. the registered local hooks can actually run (gate_invoke's hook doctor)
     — a check that is missing is a blocker, never a skip
  5. the gate suite is green (gate_runner, launched via gate_invoke) with the
     merge target (`PROCESS_PUSH_TARGETS=refs/heads/<default>`), as the push
     to main runs it: a merge finding blocks here, not first at the push;
     "not runnable" is reported distinctly from "red"
Then it prints the tail: archive plan(s) -> merge -> delete branch ->
remove worktree -> publish/prune where those modules are installed, for the
finished spec dirs this branch's range touches (every one, marked, when the
range is unknown).

Exit 0 = ready (tail printed); exit 1 = blocked (blockers printed).
Pure stdlib + sibling imports.
"""
from __future__ import annotations

import contextlib
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

# the checker must not dirty the tree it is judging clean: the sibling import
# below would otherwise drop a __pycache__ into scripts/process
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]
GATE_LINES = 15  # at most this many lines of the red gate run a blocker carries
GATE_LINE_CHARS = 400  # … each at most this long
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from process_git import commit_of, git_environment  # noqa: E402
import certificate  # noqa: E402
import flakes  # noqa: E402  (the one retry rule, #490)
import lane  # noqa: E402
import quiet  # noqa: E402
import testing_config  # noqa: E402
import umbrella  # noqa: E402
from check_review import (  # noqa: E402  (one owner for grammar + arithmetic)
    JOURNAL_DIR,
    PLANS_ACTIVE,
    PUSH_TARGETS_ENV,
    TELEMETRY_MODULE,
    cost_line,
    fenced_lines,
    integration_targets,
    PLANS_ARCHIVE,
    SPECS_DIR,
    plan_tier,
    review_waived,
    IN_FLIGHT_UNKNOWN,
    _cleared,
    _integration_base,
    _plan_issue_numbers,
    _plan_work_ids,
    _unfenced,
    GitReadError,
    branch_issue,
    clearing_passes,
    own_family_missing,
    own_family_rule,
    integration_ref,
    integration_refs,
    issue_refs_in_range,
    merge_base,
    no_clearing_review,
    own_spec,
    paths_in_flight,
    review_passes,
    spec_plan_findings,
    speckit_unreviewed,
    stale_review,
    verified_template_plan,
    template_review_findings,
    waiver_owner_findings,
)
from gate_invoke import (  # noqa: E402  (one owner for "how to launch")
    gate_runner_argv,
    hook_wiring_findings,
    not_runnable_reason,
)


def _git(*args: str) -> str | None:
    proc = subprocess.run(["git", *args], capture_output=True, text=True,
                          cwd=str(ROOT), env=git_environment())
    return proc.stdout.strip() if proc.returncode == 0 else None


class UmbrellaLanding(NamedTuple):
    snapshot: umbrella.Snapshot
    branch: str
    fork: str
    paths: set[str]


def _umbrella_current(landing: UmbrellaLanding) -> bool:
    snapshot = landing.snapshot
    try:
        return (_git("symbolic-ref", "--quiet", "--short", "HEAD") == landing.branch
                and _git("status", "--porcelain") == ""
                and _git("rev-parse", "HEAD") == snapshot.tip
                and umbrella.commit_at(ROOT, snapshot.target_ref) == snapshot.target
                and umbrella.default_branch(ROOT, origin=True) == snapshot.default)
    except GitReadError:
        return False


def _umbrella_moved() -> int:
    print("finish: umbrella checkout or integration ref changed — run a fresh finish check", file=sys.stderr)
    return 1


def _local_only() -> bool:
    """The repository has no remote at all (#330): `git remote` prints nothing.
    Not "no origin" — a repository with only `upstream` keeps the push path and
    fails at the push as before — and not "no origin/<default>": a tracking ref
    can outlive its remote. A git failure reads as "has a remote" (fail closed)."""
    return _git("remote") == ""


def _upstream(default: str, local_only: bool) -> str:
    """What the branch rebases onto and is merged into: the local default without a remote."""
    return default if local_only else f"origin/{default}"


def _anchoring_tracking_refs(default: str) -> list[str] | None:
    """The remote-tracking refs the gates anchor on (`check_review._integration_base`:
    `<remote>/main`, `/master`, the default and `/HEAD`). Without a remote each is
    stale by construction, and the gates would judge against it. A left-over
    `old/feature` anchors nothing and is not named. None when git cannot list
    them — unknown, never "none"."""
    names = dict.fromkeys(("main", "master", default, "HEAD"))
    out = _git("for-each-ref", "--format=%(refname)", *(f"refs/remotes/*/{n}" for n in names))
    if out is None:
        return None
    return [ref.removeprefix("refs/remotes/") for ref in out.splitlines() if ref.strip()]


def _branches_to_finish(root: Path, default: str, limit: int = 8) -> str:
    """Where the work to finish is, when finish runs on the integration branch:
    each branch not merged into it — in the worktree that holds it, or to check
    out (observed: finish run from the main checkout while the work sat in a
    dispatched worktree)."""
    out = _git("branch", "--no-merged", default, "--format=%(refname:short)")
    if out is None:
        return f"git cannot list the branches not merged into {default} — check out the branch first"
    unmerged = [b for b in out.splitlines() if b.strip()]
    if not unmerged:
        return f"no branch is left unmerged into {default}"
    try:
        import dispatch as _dispatch  # lazy, as `usage`: a listing never blocks the message
        held = {e["branch"]: e["path"] for e in _dispatch.worktree_entries(root) if e["branch"]}
    except Exception:  # noqa: BLE001
        held = {}
    ways = [f"cd {held[b]} (holds {b})" if b in held else f"git checkout {b}"
            for b in unmerged[:limit]]
    more = f" | … {len(unmerged) - limit} more (git branch --no-merged {default})" \
        if len(unmerged) > limit else ""
    return "check out the branch first: " + " | ".join(ways) + more


# the gate runner's output (gate_runner.py): `== running <gate> ==` opens a gate's section,
# a red gate says `<gate>: FAILED` and its findings below, the run ends `FAILED gates: …`.
# A note is a line `<tool>: note …` — by its prefix, never a finding that quotes the word
_GATE_HEADER = re.compile(r"^== running \S")
_GATE_FAILED = re.compile(r"^[\w.-]+: FAILED\b")
_GATE_SUMMARY = re.compile(r"^FAILED gates:")
_GATE_NOTE = re.compile(r"^\s*[\w.-]+: note\b")


def gate_findings(output: str, said: list[str]) -> list[str]:
    """What a red gate run's blocker carries: each red gate's `<gate>: FAILED` line and its
    findings (up to the next `== running` header), and the final `FAILED gates: …` line — no
    OK lines, no headers, no notes, no finding whose text a blocker in `said` already carries
    (finish names it there itself). Output without a red section (a runner that crashed):
    its last lines. At most GATE_LINES lines (the summary kept), each GATE_LINE_CHARS — a
    longer one keeps its head and its tail, where a finding names the way out."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip() and not _GATE_NOTE.match(ln)]
    picked: list[str] = []
    inside = False
    for ln in lines:
        if _GATE_HEADER.match(ln):
            inside = False
        elif _GATE_FAILED.match(ln) or _GATE_SUMMARY.match(ln):
            inside = not _GATE_SUMMARY.match(ln)
            picked.append(ln)
        elif inside:
            text = ln.removeprefix("- ").strip()
            if not any(text in b for b in said):
                picked.append(ln)
    if not picked:
        picked = lines[-GATE_LINES:]
    elif len(picked) > GATE_LINES:
        picked = picked[:GATE_LINES - 1] + picked[-1:]
    half = (GATE_LINE_CHARS - 3) // 2
    return [ln if len(ln) <= GATE_LINE_CHARS else f"{ln[:GATE_LINE_CHARS - 3 - half]} … {ln[-half:]}"
            for ln in picked]


def _journal_passes(root: Path) -> list[dict]:
    texts: list[str] = []
    jdir = root / JOURNAL_DIR
    if not jdir.is_dir():
        return []
    for f in sorted(jdir.glob("**/*.md")):
        try:
            texts.append(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return review_passes(root, texts)


def _owner_veto_blockers(root: Path, branch: str) -> list[str]:
    """Q: an open owner-veto rework line in the branch's own plans (archive and Spec Kit
    included, `owner_questions.own_plan_texts`) refuses the finish — the owner sent the work
    back. A malformed Q line refuses, and unreadable own plans refuse too, once any plan
    carries a question id at all."""
    import owner_questions as _oq  # noqa: PLC0415  (Q's lines and the one own-plan helper)

    head = _git("rev-parse", "--verify", "--quiet", "HEAD")
    if not head:
        return []
    # the exhaustive prefilter (`owner_questions.Q_MARK`): no plan carries a Q line at all
    found = subprocess.run(["git", "-C", str(root), "grep", "-q", "-F", "-e", _oq.Q_MARK,
                            head, "--", *_oq.PLAN_HOMES], capture_output=True, env=git_environment())
    if found.returncode == 1:
        return []
    texts = _oq.own_plan_texts(root, head, branch) if found.returncode == 0 else None
    if texts is None:
        return ["owner veto: git cannot tell this branch's own plans, and a plan carries a question id — "
                "the steward looks before anything merges"]
    out = []
    for rel, text in texts:
        for ln in _oq.q_lines(text):
            if ln.role == "rework" and ln.open:
                out.append(f"{rel}: owner veto q={ln.id} is open — redo the {ln.phase} phase without option "
                           f"{ln.option} (the owner's words are in the line above it), then mark the rework "
                           "line `(answered <date>)`")
            elif ln.role == "malformed":
                # the line number of the unfenced text is not the file's (review R2 F7): quote the line
                out.append(f"{rel}: a line ends in a question id but reads as none of the owner question "
                           f"lines (docs/process/tower.md): {ln.raw.strip()[:120]!r} — fix it before anything "
                           "merges")
    return out


def critical_hold_blockers(root: Path, branch: str, *, require_base: bool = False,
                           expected_head: str | None = None) -> list[str]:
    """Run on live HEAD or on the exact tip pinned for an umbrella push."""
    from train import _check_critical_hold

    head = _git("rev-parse", "--verify", "HEAD")
    if expected_head is not None and head != expected_head:
        return [f"critical hold: {branch}: HEAD differs from the checked tip"]
    if not head:
        return [f"critical hold: {branch}: cannot read HEAD"]
    tip = expected_head or head
    try:
        found = _integration_base(root, tip)
    except GitReadError as exc:
        return [f"critical hold: {branch}: cannot determine the integration merge base ({exc})"]
    base = found[1] if found else next(
        (sha for ref in integration_refs(root)
         if (sha := _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"))), None)
    if base is None and require_base:
        return [f"critical hold: {branch}: cannot determine the integration ref"]
    # A standalone preview can still name what is in its own committed tree.
    return _check_critical_hold(root, tip, base or tip, "finish")[1]


def _landing_hold_clear(root: Path, branch: str, *, expected_head: str | None = None) -> bool:
    # A test run or a local gate may have changed the live branch since check().
    blockers = critical_hold_blockers(root, branch, require_base=True, expected_head=expected_head)
    for reason in blockers:
        print(f"finish: {reason} — nothing merged", file=sys.stderr)
    return not blockers


def check(root: Path, *, snapshot: umbrella.Snapshot | None = None,
          keep_umbrella_route: bool = False) -> tuple[list[str], list[str]]:
    """(blockers, tail) — tail is the printable remaining ritual."""
    blockers: list[str] = []
    tail: list[str] = []

    global ROOT
    ROOT = root
    check.green_at = None  # (HEAD SHA, merge target) of a green gate run on a clean tree
    check.last_snapshot = check.last_umbrella = check.last_closes = None
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch is None:
        return ["not a git repository (or git missing)"], []
    if f"refs/heads/{branch}" in integration_targets(root):
        return [f"on {branch} — there is no feature branch to finish; "
                + _branches_to_finish(root, branch)], []

    dirty = _git("status", "--porcelain")
    if dirty:
        blockers.append(f"worktree not clean ({len(dirty.splitlines())} "
                        f"entr(y/ies)) — commit or stash before finishing")
    blockers += _owner_veto_blockers(root, branch)
    blockers += critical_hold_blockers(root, branch)
    try:
        snapshot = snapshot or umbrella.probe(root)
    except (GitReadError, umbrella.PolicyError) as exc:
        return [*blockers, f"umbrella: {exc}"], []
    check.last_snapshot = snapshot
    default = snapshot.default
    local_only = snapshot.target_ref.startswith("refs/heads/")
    umbrella_route = snapshot.active or keep_umbrella_route
    stale_refs = _anchoring_tracking_refs(default) if local_only else []
    if stale_refs is None:
        blockers.append("the repository has no remote, and git could not list remote-tracking "
                        "refs (`git for-each-ref refs/remotes`) — a stale one would anchor the "
                        "gates; repair the ref store (`git fsck`) and run finish again")
    elif stale_refs:
        blockers.append(f"the repository has no remote, but the gates anchor on the stale "
                        f"tracking ref(s) {', '.join(stale_refs)} — remove them: "
                        + " && ".join(f"git branch -r -d {ref}" for ref in stale_refs))

    # --- clearing pass per active tier-2+ plan (review-gate arithmetic) ---
    passes = _journal_passes(root)
    # the same scope as the review gate's push-anchored arm: a plan is this
    # branch's business when the branch carries its file or claims its issue
    # a base whose diff git cannot list leaves in_flight None: every active
    # plan counts as this branch's (fail closed), and the broken read is named
    # an ambiguous fork point is a blocker, never "no base" (downstream #2381)
    judgment = None
    ref = None
    base_error = None
    if umbrella_route:
        try:
            anchored = _integration_base(root, snapshot.tip)
            if (local_only or not snapshot.target or not anchored
                    or commit_of(root, anchored[0]) != snapshot.target):
                raise GitReadError(f"the gate fork must be anchored to {snapshot.target_ref}")
            ref, fork = anchored
            judgment = umbrella.check_range(root, snapshot, branch, fork, landing=True)
            check.last_umbrella = UmbrellaLanding(snapshot, branch, fork, judgment.paths)
            check.last_closes = _closing(root, snapshot)
            has_base = True
        except (GitReadError, umbrella.PolicyError) as exc:
            return [*blockers, f"umbrella: {exc}"], []
    else:
        try:
            fork = merge_base(root)  # the reviewed base: where the gate and attest read the policy
            has_base = fork is not None
        except GitReadError as exc:
            fork, has_base, base_error = None, False, exc
            blockers.append(f"cannot bound this branch's range: {exc}")
    in_flight = judgment.paths if judgment else paths_in_flight(root) if has_base else None
    if has_base:
        from template_verify import verify
        try:
            # the ref, not the fork SHA: verify demands one fork point itself
            ref = ref or integration_ref(root)
            if ref is None:
                raise ValueError('the integration ref behind the merge base disappeared')
            update = verify(root, ref)
            blockers.extend(template_review_findings(root, update, passes))
        except (GitReadError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
            blockers.append(f'template verification failed: {exc}')
    if has_base and in_flight is None:
        blockers.append(f"{IN_FLIGHT_UNKNOWN} — every active plan counts as this branch's; "
                        f"repair the clone (`git fsck`, fetch) and run finish again")
    claimed_issues = judgment.claims if judgment else issue_refs_in_range(root) if base_error is None else set()
    to_archive: list[str] = []
    pdir = root / PLANS_ACTIVE
    if pdir.is_dir():
        for p in sorted(pdir.glob("*.md")):
            if p.name.startswith("design-") or not p.is_file():
                continue
            text = _unfenced(p.read_text(encoding="utf-8", errors="replace"))
            if (in_flight is not None
                    and f"{PLANS_ACTIVE}/{p.name}" not in in_flight
                    and not (_plan_issue_numbers(text) & claimed_issues)):
                continue  # somebody else's plan — not this branch's tail
            tier = plan_tier(text)
            if tier is None:
                continue
            if tier < 2:
                to_archive.append(p.name)
                continue
            if verified_template_plan(root, f"{PLANS_ACTIVE}/{p.name}", text):
                to_archive.append(p.name)
                continue
            if review_waived(text):
                # the owner's word is due before the archive, not first at the merge push (#282)
                owed = waiver_owner_findings(f"{PLANS_ACTIVE}/{p.name}", text, tier,
                                             own_family_rule(root, fork)[1])
                if owed:
                    blockers.extend(owed)
                else:
                    to_archive.append(p.name)
                continue
            ids = _plan_work_ids(p.stem, text, include_dedated=True)
            own = clearing_passes(root, passes, tier, fork)  # the gate's answer, at its base (#241)
            if _cleared(own, ids, tier):
                stale = stale_review(root, own, ids, tier, in_flight or set())
                if stale:
                    blockers.append(f"{PLANS_ACTIVE}/{p.name}: {stale}")
                else:
                    to_archive.append(p.name)
            elif _cleared(passes, ids, tier):  # cleared, but only by another model family (#241)
                blockers.append(own_family_missing(f"{PLANS_ACTIVE}/{p.name}", tier,
                                                   own_family_rule(root, fork)[0]))
            else:
                blockers.append(no_clearing_review(f"{PLANS_ACTIVE}/{p.name}", tier, ids)
                                + " — run /review before /finish")

    if judgment and judgment.bound:
        expected = [judgment.archive_name] if judgment.archive_name else []
        if to_archive != expected:
            blockers.append(f"umbrella: archive batch {to_archive} must match {expected} after normal clearance")

    # --- speckit-path plans: same presence question, different home — the
    # spec dir's plan never enters the archive, its completion signal is the
    # fully-ticked tasks.md (the review gate's blind spot; this IS the stop)
    done_spec_dirs: list[str] = []
    sdir = root / SPECS_DIR
    if sdir.is_dir():
        in_flight_specs = spec_plan_findings(root, passes, in_flight, fork)  # the gate's duty (#266), at its base
        blockers.extend(f"{f}; run /review before /finish" for f in in_flight_specs)
        for name, tier, ids in speckit_unreviewed(root, passes):
            if any(f.startswith(f"{SPECS_DIR}/{name}/") for f in in_flight_specs):
                continue  # already named above
            blockers.append(no_clearing_review(f"{SPECS_DIR}/{name}", tier, ids)
                            + " — its tasks are all ticked; run /review before /finish")
        for d in sorted(p for p in sdir.iterdir() if p.is_dir()):
            if not own_spec(f"{SPECS_DIR}/{d.name}", in_flight):
                continue  # somebody else's finished spec: not this branch's tail (the gate's rule)
            tasks = d / "tasks.md"
            if tasks.is_file():
                ttext = tasks.read_text(encoding="utf-8", errors="replace")
                if not re.search(r"^\s*- \[ \] ", ttext, re.MULTILINE) \
                        and re.search(r"^\s*- \[[xX]\] ", ttext, re.MULTILINE):
                    done_spec_dirs.append(d.name)
    spec_steps = _publish_steps(root, done_spec_dirs, range_known=in_flight is not None)

    # --- hook wiring: a registered check that cannot run is a missing check,
    # and a missing check is a blocker, never a skip
    hook_hard, hook_soft = hook_wiring_findings(root)
    for finding in hook_hard + hook_soft:
        blockers.append(f"hooks: {finding}")

    # --- gates --- ("not runnable" and "red" are different failures with
    # different owners; naming them apart is the whole point of the launcher)
    argv = gate_runner_argv(root)
    if argv is None:
        blockers.append(f"gate suite NOT RUNNABLE (not red): "
                        f"{not_runnable_reason(root)}")
    else:
        # with the merge target, as the push to main runs them: a merge finding blocks
        # here, before the archive commit, not first at the push (v2.94 C1);
        # git_environment(extra) replaces os.environ, so the inherited one is spread in
        target = f"refs/heads/{default}"
        head = _git("rev-parse", "HEAD")
        gr = subprocess.run(argv, cwd=str(root), capture_output=True, text=True,
                            env=git_environment({**os.environ, PUSH_TARGETS_ENV: target,
                                                 "PROCESS_GATE_STATION": "finish"}))
        if gr.returncode != 0:
            # the findings, not only the summary: a red gate's own lines say what to do
            # (v2.98: the issue arm names the claiming commit and the way out)
            blockers.append("gate suite red: " + " | ".join(gate_findings(gr.stdout + gr.stderr, blockers)))
        elif head and not dirty:
            check.green_at = (head, target)  # the local merge reuses it (v2.94 B3)

    check.last_archive = list(to_archive)  # apply() reuses the same verdict
    check.last_spec_steps = list(spec_steps)  # … and prints these after the merge
    if check.last_umbrella and not _umbrella_current(check.last_umbrella):
        blockers.append("umbrella: the checkout or integration ref changed during the check")
    if check.last_closes:  # U3.7: the closing landing needs a readable flag and a configured suite
        stems, armed, why = check.last_closes
        suite, broken = _configured_merge_suite(root)
        _url, url_problem = _closing_url()
        if armed is None:
            blockers.append(f"umbrella: this landing closes {', '.join(stems)} and {why} "
                            f"(`umbrella.authoritative_integration` fails closed) — repair it, then "
                            f"`{umbrella.INTEGRATE}`")
        elif url_problem:
            blockers.append(f"umbrella: this landing closes {', '.join(stems)} — {url_problem}")
        elif not suite:
            blockers.append(f"umbrella: this landing closes {', '.join(stems)} — authoritative integration "
                            f"needs a configured `merge_suite` ({broken or 'docs/process/testing.local.json'}), "
                            f"then `{umbrella.INTEGRATE}`")
    if blockers:
        return blockers, []

    if umbrella_route:
        command = "uv run scripts/process/finish.py --apply"
        if check.last_closes:
            return [], [f"`{umbrella.INTEGRATE}` — closes {', '.join(check.last_closes[0])}: the configured "
                        f"suite runs fresh on this commit, then the leased landing"]
        if not quiet.quiet_paths(root, judgment.paths, snapshot.tip):
            suite, _ = _configured_merge_suite(root)
            command += " --tests" if suite else " --tests CMD"
            return [], [f"`{command}` — run the project's full suite and land the checked branch"]
        return [], [f"`{command}` — land the checked quiet range"]

    # --- the remaining tail, in execution order ---
    for name in to_archive:
        tail.append(f"git mv {PLANS_ACTIVE}/{name} {PLANS_ARCHIVE}/{name} "
                    f"&& git commit  # archive the plan ON the branch (last "
                    f"commit before merge), after the clearing pass is attested — "
                    f"attest itself moves no plan")
    behind = _git("rev-list", "--count", f"{branch}..{_upstream(default, local_only)}")
    if behind and behind != "0":
        tail.append((f"git rebase {default}" if local_only else
                     f"git fetch origin {default} && git rebase origin/{default}")
                    + f"  # {behind} commit(s) behind — a rebase that applies cleanly "
                    f"keeps the review (the gate compares content); a conflict resolution "
                    f"needs a new round (`make_review_bundle.py --since <reviewed head>`)")
    tail.append("run the FULL test suite now — the whole batch pays it once "
                "here; scoped runs during the loop were evidence, not the "
                "verdict (docs/process/testing.md, test economy)")
    if local_only:
        tail.append(f"merge: locally, the repository has no remote — `finish.py --apply`, "
                    f"or `git checkout {default} && git merge --ff-only {branch} "
                    f"&& git branch -d {branch}` after the gates ran with the merge target "
                    f"(`{PUSH_TARGETS_ENV}=refs/heads/{default}`)")
    else:
        tail.append(f"merge: PR with linear-history merge, or locally "
                    f"`git checkout {default} && git merge --ff-only {branch} "
                    f"&& git push`")
        tail.append(f"git push origin --delete {branch}  # or let the platform "
                    f"auto-delete / `tidy.py --apply` (retarget a PR stacked on it "
                    f"first — GitHub closes a PR whose base vanishes)")
    tail.append("git worktree remove <path> && git worktree prune  # if this "
                "branch rode a worktree")
    if (root / "scripts/process/publish_and_prune.py").is_file():
        if spec_steps:
            tail.extend(spec_steps)
        else:
            tail.append("only if this change ran through a spec (not spec-waived): "
                        "python3 scripts/process/publish_and_prune.py "
                        "<feature-dir>  # publish the outcome, prune the spec "
                        "working set")
    tail.append("close the tracking issue with the merge commit ref (DoD)")
    return [], tail


def _publish_steps(root: Path, names: list[str], *, range_known: bool) -> list[str]:
    """The `publish_and_prune.py` command per finished spec dir of this branch; without
    the module, none. Without a range every finished spec dir is named, marked."""
    if not (root / "scripts/process/publish_and_prune.py").is_file():
        return []
    caution = "" if range_known else " (range unknown — run only your own)"
    return [f"python3 scripts/process/publish_and_prune.py {SPECS_DIR}/{name}  # publish the "
            f"outcome, prune the finished working set{caution}" for name in names]


# The route marker the pre-push guard reads to tell finish's push to main
# from any other (owner of the name: merge_route.py). Set for that one push only.
MERGE_ROUTE_ENV = "PROCESS_MERGE_ROUTE"
MERGE_ROUTE = "finish"


def _sh(root: Path, argv: list[str], env: dict[str, str] | None = None) -> bool:
    """Run one tail command visibly; False on failure (the caller stops)."""
    print(f"finish: $ {' '.join(argv)}", flush=True)  # before the step's own output
    # a marker inherited from an enclosing push (gates running under the hook)
    # must not mark a step that never asked for it
    inherited = {k: v for k, v in os.environ.items() if k != MERGE_ROUTE_ENV}
    return subprocess.run(argv, cwd=str(root), env=git_environment({**inherited, **(env or {})})).returncode == 0


_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def tests_argv(cmd: str) -> tuple[list[str], dict[str, str]] | str:
    """`--tests CMD` as (argv, leading variable assignments) it runs, without
    a shell (#199: consumers' security floors flagged a shell run of argv
    text) — or why it cannot run: unbalanced quotes, no command after the
    assignments (refute: `CI=1` alone ran `env` and merged), or a shell
    operator (`&&`, `|`, `;`, a redirection, a newline) a command without a
    shell would pass on as a word. `#` is no comment here: it is an argument,
    as `shlex.split` reads it. Several stages belong in one make target or
    script (`make test-merge`)."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""
        tokens = list(lex)
        argv = shlex.split(cmd)
    except ValueError as exc:
        return f"cannot be read ({exc})"
    operators = [t for t in tokens if t and set(t) <= set("();<>|&")]
    if "\n" in cmd or "\r" in cmd:
        operators.insert(0, "newline")
    if operators:
        return (f"carries the shell operator {operators[0]!r}; it runs without a shell — "
                f"put the stages in one make target or script")
    assigned: dict[str, str] = {}
    while argv and _ASSIGNMENT.match(argv[0]):
        name, _eq, value = argv.pop(0).partition("=")
        assigned[name] = value  # `FOO=1 make test`, as the shell ran it
    if not argv:
        return "names no command"
    return argv, assigned


def _certifiable_tree(root: Path, tests: str) -> tuple[str, str, list[str], list[str] | None] | None:
    """(evidence tree, merge_suite, certificate_env, merge_scope) when a green `--tests`
    run may certify this tree for the merge push: the command is the
    project's `merge_suite` and the worktree is clean. `--tests-passed` is a
    claim, not evidence — it never certifies; the push then runs the suite."""
    try:
        cfg = testing_config.load(root)
    except testing_config.ConfigError:
        return None  # the push names the broken file
    if not cfg or cfg["merge_suite"] != tests.strip():
        return None
    if certificate.clean_tree_problem(root) or certificate.env_problem(cfg["certificate_env"]):
        return None
    tree = certificate.evidence_tree(root)
    return (tree, cfg["merge_suite"], cfg["certificate_env"], cfg["merge_scope"]) if tree else None


FULL_LANE = "full"


def _full_lane(root: Path) -> contextlib.AbstractContextManager:
    """The lane `full` around finish's suite (v2.97 B7): another `finish --tests` or a train
    on this host waits, and the suite's own `lane.py run --lane full` passes through
    (`PROCESS_LANE_HELD`). The rule of `test_select.run`: held where the template's lane
    script is the project's — a project that kept its own `scripts/lane.py` holds its lanes
    in its commands, and finish takes no lock first; a configuration without `full` has
    nothing to hold. Entering raises `lane.LaneBusy` past the lane's wait."""
    if testing_config.lane_script(root) != root / "scripts/process/lane.py":
        return contextlib.nullcontext()
    settings = lane.config(root)
    if FULL_LANE not in settings["lanes"]:
        return contextlib.nullcontext()
    return lane.hold(FULL_LANE, label="finish --tests", settings=settings)


def _observe_landing(root: Path, base: str | None, sha: str | None, branch: str) -> None:
    if base is None or sha is None:
        return
    import critical_hold
    from train import _record_hold_landing

    _record_hold_landing(root, sha, "finish", critical_hold.inspect(root, sha, base), [branch])


def apply(root: Path, *, tests: str | None, tests_passed: bool) -> int:
    """--apply: execute the deterministic part of the tail instead of
    printing it for an agent to retype. Cost commit (`_record_cost`), archive
    commit and rebase always;
    the merge only behind the batch's full suite — run here via --tests
    CMD, or asserted with --tests-passed. Every step prints its command and
    the first failure stops the run: the tree is then in a state git
    explains (a rebase conflict, a rejected push), never half-merged."""
    run_tests = tests_argv(tests) if tests else ([], {})
    if isinstance(run_tests, str):
        # judged before step 1: a command that cannot run leaves no archive commit behind
        print(f"finish: --tests {run_tests} — nothing applied")
        return 1
    blockers, _tail = check(root)
    if blockers:
        print("finish: BLOCKED — nothing applied:")
        for b in blockers:
            print(f"  - {b}")
        return 1
    initial = getattr(check, "last_snapshot", None)
    landing = getattr(check, "last_umbrella", None)
    if initial is None:
        try:
            initial = umbrella.probe(root)
        except (GitReadError, umbrella.PolicyError) as exc:
            print(f"finish: umbrella: {exc}", file=sys.stderr)
            return 1
        if initial.active:
            return _umbrella_moved()
    if landing and not _umbrella_current(landing):
        return _umbrella_moved()
    if refused := _closing_refusal(root, tests, tests_passed):
        print(refused)
        return 1
    branch = landing.branch if landing else _git("rev-parse", "--abbrev-ref", "HEAD")
    default = initial.default
    local_only = _local_only()
    if local_only and tests_passed and not tests:
        # the claim is checked by the push's pre-push only; a local merge pushes nothing
        print("finish: `--tests-passed` is refused — without a remote no pre-push runs the "
              "suite: pass --tests <command> (nothing applied)")
        return 1
    upstream = landing.snapshot.target_ref if landing else _upstream(default, local_only)
    # v2.139 M1 (#536, #394 for finish): armed, never on an umbrella landing (its lease push is the base)
    armed_merge = landing is None and _finish_merge_armed(root)
    tip_t: str | None = None  # main's tip T, taken once after the fetch (armed only)
    # 1. archive the branch-owned plans ON the branch
    to_archive = list(getattr(check, "last_archive", []))
    if to_archive:
        # Validate the whole batch before staging the first rename.
        for name in to_archive:
            source, target = root / PLANS_ACTIVE / name, root / PLANS_ARCHIVE / name
            if not source.is_file() or target.exists():
                print(f"finish: cannot archive {name}: source missing or target exists; nothing moved", file=sys.stderr)
                return 1
        # the work's cost per phase, in a commit of its own right before the archive commit,
        # which stays the branch's last and pure (v2.94 E2); a failure merges on
        _record_cost(root, branch)
        (root / PLANS_ARCHIVE).mkdir(parents=True, exist_ok=True)
        moved = []
        for name in to_archive:
            if not _sh(root, ["git", "mv", f"{PLANS_ACTIVE}/{name}", f"{PLANS_ARCHIVE}/{name}"]):
                print(f"finish: cannot archive {name}: git mv failed; rolling back earlier moves", file=sys.stderr)
                for previous in reversed(moved):
                    if not _sh(root, ["git", "mv", f"{PLANS_ARCHIVE}/{previous}", f"{PLANS_ACTIVE}/{previous}"]):
                        print(f"finish: rollback failed for {previous}; restore that plan before retrying", file=sys.stderr)
                return 1
            moved.append(name)
        if not _sh(root, ["git", "commit", "-q", "-m", f"docs: archive plan(s) on merge — {', '.join(to_archive)}"]):
            print(f"finish: archive commit failed for {to_archive}; rolling back moves", file=sys.stderr)
            for name in reversed(moved):
                if not _sh(root, ["git", "mv", f"{PLANS_ARCHIVE}/{name}", f"{PLANS_ACTIVE}/{name}"]):
                    print(f"finish: rollback failed for {name}; restore it before retrying", file=sys.stderr)
            return 1
    # 2. rebase onto the moved integration branch (gates re-run below);
    # without a remote there is nothing to fetch — the local default is the one that moved
    rebased = merged = False
    if local_only or _git("rev-parse", "--verify", "--quiet", upstream) is not None:
        if not local_only and not _sh(root, ["git", "fetch", "-q", "origin", default]):
            return 1
        if armed_merge:
            tip_t = _git("rev-parse", "--verify", "--quiet", _main_ref(default, local_only))
        onto = tip_t or upstream
        behind = _git("rev-list", "--count", f"{branch}..{onto}")
        if behind and behind != "0":
            saved = _git("rev-parse", "--verify", "HEAD") if armed_merge and not local_only else None
            if not _sh(root, ["git", "rebase", "-q", onto]):
                if saved and tip_t and _rebase_conflicted(root):
                    if not _merge_fallback(root, branch, default, saved, tip_t):
                        return 1
                    merged = True
                else:
                    print("finish: rebase stopped — resolve, `git rebase "
                          "--continue`, then re-run /finish --apply")
                    return 1
            else:
                print("finish: rebased — a clean rebase keeps the review; the gates "
                      "below judge whether it still covers the tip")
                rebased = True
    # An archive commit or a fetch can change the judged pair even without a rebase.
    try:
        final = umbrella.probe(root)
    except (GitReadError, umbrella.PolicyError) as exc:
        print(f"finish: umbrella: {exc}", file=sys.stderr)
        return 1
    if rebased or merged or ((landing or final.active) and
                   (final.tip, final.target_ref, final.target) != (initial.tip, initial.target_ref, initial.target)):
        if landing or final.active:
            blockers, _tail = check(root, snapshot=final, keep_umbrella_route=landing is not None)
        else:
            blockers, _tail = check(root)
        if blockers:
            print(f"finish: BLOCKED after {'rebase' if rebased else 'merge' if merged else 'archive or fetch'}:")
            for b in blockers:
                print(f"  - {b}")
            return 1
        landing = getattr(check, "last_umbrella", None)
        if refused := _closing_refusal(root, tests, tests_passed):
            print(refused)
            return 1
    closes = getattr(check, "last_closes", None) if landing else None
    closes_url = _closing_url()[0] if closes else None  # pinned before the suite runs (review r2 #5)
    # ... and the suite configuration the run uses (review r3 #5): a change during the run refuses
    closes_suite = certificate.suite_fingerprint(root) if closes else None
    if landing:
        if (landing.branch != branch or landing.fork != landing.snapshot.target
                or check.last_archive or landing.snapshot.default != default):
            print("finish: umbrella needs a fresh finish from the current integration target", file=sys.stderr)
            return 1
        if not _umbrella_current(landing):
            return _umbrella_moved()
    # 3. the batch pays completeness once, here — unless the range is quiet:
    # bookkeeping and inert paths only, judged now, after the rebase (#366).
    # When `--tests` runs the configured `merge_suite` (never a custom command),
    # honour both a quiet range and an already-matching local merge certificate.
    configured_suite, _broken_suite = _configured_merge_suite(root)
    is_configured_suite = bool(tests and configured_suite and tests.strip() == configured_suite)
    quiet_range = (not closes and not tests_passed and (not tests or is_configured_suite) and
                   (_quiet_range(root, paths=landing.paths, tip=landing.snapshot.tip)
                    if landing else _quiet_range(root)))
    if quiet_range:
        print("finish: the range is quiet (bookkeeping and inert paths only) — merging "
              "without a test run; no merge certificate (#255: none without a run)")
    if tests and not quiet_range:
        argv, assigned = run_tests
        shown = shlex.join([*(f"{k}={v}" for k, v in assigned.items()), *argv])
        # the host checks first, as the train's (#373): a red one is the host's, not the suite's
        try:
            cfg = testing_config.load(root)
        except testing_config.ConfigError as exc:
            print(f"finish: {exc} — not merging")
            return 1
        cert_hit = None
        # v2.135 I4/U7.2: the range since the fork, read once for the reader, the touched-test
        # rule and the writer's attribution (only when a flag needs it: flags off, the base)
        import receipts  # noqa: PLC0415
        armed = receipts.flags(cfg)
        fork_range = receipts.touched(root, None) if armed["receipt_binding"] or armed["touched_never_heal"] else None
        if is_configured_suite and cfg and not local_only and not closes:  # U3.7: a closing run is fresh
            import test_select as _select  # noqa: PLC0415
            ev = _select.merge_certificate_evidence(root, cfg)
            if ev is not None:
                cert_hit = certificate.find(root, ("merge",), {"merge": ev},
                                            reader=receipts.reader_of(fork_range) if armed["receipt_binding"] else None)
        if cert_hit is not None:
            print(f"finish: {certificate.describe(cert_hit)} — skipping redundant full suite")
            green = True
            before = None
        else:
            # one heavy run per host (v2.97 B7): the host check and the suite under the lane
            # `full`, as `test_select.run` holds it; a held lane past its wait merges nothing
            try:
                with _full_lane(root):
                    if cfg:
                        import test_select  # noqa: PLC0415

                        problem = test_select.merge_environment_problem(root, cfg)
                        if problem:
                            print(f"finish: environment — {problem}; the suite did not run, not merging "
                                  f"(fix the host, or merge on the gate host)")
                            return 1
                    # the certificate serves the pre-push only; a local merge pushes nothing
                    if landing and not _umbrella_current(landing):
                        return _umbrella_moved()
                    before = None if local_only else _certifiable_tree(root, tests)
                    if closes and not before:
                        print("finish: this landing closes an umbrella, and its run could not certify this "
                              "tree (a clean worktree and the configured suite) — nothing merged")
                        return 1
                    full_tree = _git("rev-parse", "HEAD^{tree}") if closes else None
                    print(f"finish: $ {shown}   # the FULL suite, once per batch")
                    # one retry rule (#490, `flakes.py`): each attempt clears the last run's
                    # markers first; only the configured `merge_suite` may heal a red stage
                    try:
                        result = flakes.certifying_run(
                            root, argv, env={**git_environment(), **assigned},
                            red_ids=cfg["red_ids"] if cfg else [], run="finish",
                            before_tree=before[0] if before else certificate.evidence_tree(root),
                            workers=cfg.get("test_workers") if cfg else None,
                            heal=bool(is_configured_suite and cfg), certify=before is not None,
                            host_lanes=frozenset(certificate._remote_lanes(root) or ()),
                            timeout=cfg.get("merge_suite_timeout") if cfg and is_configured_suite else None,
                            touched=fork_range if armed["touched_never_heal"] else flakes.NOT_ARMED)
                    except RuntimeError as exc:  # no such command, not executable
                        print(f"finish: --tests cannot run ({exc}) — not merging")
                        return 1
                    if result.state == "aborted":
                        print(f"finish: {result.reason}; the suite measured nothing, nothing merged. "
                              "Not a red suite: re-run once the host has room", file=sys.stderr)
                        return lane.EX_TEMPFAIL
                    green = result.state == "green"
                    if not result.complete:
                        before = None  # an earlier run's marker stayed: this run certifies nothing
            except lane.LaneBusy as busy:
                lane.give_up(FULL_LANE, str(busy), settings=lane.config(root))  # finish stops here
                print(f"finish: lane {busy} — its wait ran out; the suite did not run, nothing merged. "
                      f"Not a red suite: re-run once it is free (`scripts/process/lane.py status`)",
                      file=sys.stderr)
                return lane.EX_TEMPFAIL
        if not green:
            print("finish: full suite red — not merging")
            return 1
        if landing and not _umbrella_current(landing):
            return _umbrella_moved()
        if closes and not before:
            print("finish: this landing closes an umbrella, and its run certifies nothing — nothing merged")
            return 1
        if before:
            # a configured scope with no `stages` file is an unknown scope — never recomputed here
            evidence = certificate.run_evidence(root, before[1], before[3])
            bound = {}
            if armed["receipt_binding"]:
                att = receipts.attribution(fork_range, result.retried, root=root, rootkeys=result.rootkeys)
                bound = {"attribution": att} if att is not None and not result.repeated else {}
            if evidence is None:
                ok, why = False, "the scope of the run is unknown"
            elif armed["receipt_binding"] and result.repeated:  # B4-r3 #4
                ok, why = False, "the green came on a repeated run (I4)"
            elif armed["receipt_binding"] and not bound:
                ok, why = False, "a healed failure is touched or cannot be attributed (I4)"
            elif closes:  # U3.7 / I5 (review r2 #1): only the commit-bound closing receipt, no reusable
                # merge certificate — that one omits `.process-work/` and would outlive this policy
                if landing and not _umbrella_current(landing):
                    return _umbrella_moved()
                if (problem := certificate.env_problem(before[2])) is None and (
                        not closes_suite or certificate.suite_fingerprint(root) != closes_suite):
                    problem = "the testing configuration changed during the closing run"
                ok, why = (False, problem) if problem else \
                    certificate.write_close(root, landing.snapshot.tip, stems=closes[0], evidence=evidence,
                                            tree=full_tree or "", before_suffix=result.before_suffix)
            else:
                if landing and not _umbrella_current(landing):
                    return _umbrella_moved()
                ok, why = certificate.write(root, "merge", evidence, before_tree=before[0],
                                            writer="finish --tests", env_names=before[2],
                                            retried=list(result.retried) or None, first_log=result.first_log,
                                            first_log_error=result.first_log_error,
                                            before_suffix=result.before_suffix, **bound)
            if closes:
                if not ok:
                    print(f"finish: this landing closes {', '.join(closes[0])} — {why}; nothing merged")
                    return 1
                print(f"finish: closing run recorded for {landing.snapshot.tip[:12]} ({', '.join(closes[0])}); "
                      "no reusable merge certificate")
            else:
                print(f"finish: merge certificate {'written — the push runs no suite again' if ok else 'not written — ' + why}")
    elif not tests_passed and not quiet_range:
        suite, _broken = _configured_merge_suite(root)
        certifies = "" if local_only else " and writes the merge certificate"
        print("finish: applied archive + rebase; stopped before the merge — "
              + (f"re-run with `--apply --tests` (it runs `{suite}`{certifies})"
                 if suite else "re-run with `--apply --tests CMD` (it runs the FULL test "
                 "suite here; without a remote a claim has no pre-push to check it)"
                 if local_only else "re-run with `--apply --tests CMD` for the project's full suite"
                 if landing else "run the FULL test suite now, then re-run with "
                 "`--apply --tests-passed` (or pass `--tests CMD` to run it here)"))
        for step in getattr(check, "last_spec_steps", []):
            print(f"finish: after the merge $ {step}")
        return 0
    # 4. A worktree must not check out main while another checkout owns it.
    route = {MERGE_ROUTE_ENV: MERGE_ROUTE}
    raw_worktrees = _git("worktree", "list", "--porcelain", "-z") or ""
    integration_checkout = None
    path = None
    for field in raw_worktrees.split("\0"):
        if field.startswith("worktree "):
            path = Path(field.removeprefix("worktree "))
        elif field == f"branch refs/heads/{default}" and path is not None:
            integration_checkout = path
    elsewhere = integration_checkout is not None and integration_checkout.resolve() != root.resolve()
    armed_merge = armed_merge and landing is None  # an umbrella landing found late keeps the base
    if local_only:
        return _merge_locally(root, branch, default, integration_checkout if elsewhere else None,
                              tip=tip_t if armed_merge else None, armed=armed_merge)
    if not landing and not _landing_hold_clear(root, branch):
        return 1
    if armed_merge:
        if not _land_from_tip(root, branch, default, tip_t, integration_checkout if elsewhere else None, route):
            return 1
        return _landed(root, branch, default)
    previous = _git("rev-parse", "--verify", upstream) or _git("rev-parse", "--verify", default)
    if landing or elsewhere:
        if landing:
            checked = landing.snapshot
            if not _landing_hold_clear(root, branch, expected_head=checked.tip):
                return 1
            if not _umbrella_current(landing):
                return _umbrella_moved()
            dest = f"refs/heads/{default}"
            nonce = None
            remote = "origin"
            if closes:  # U3.7 (review r1 #1, r2 #5): one authorization, for exactly this push to one URL
                url, problem = _closing_url()
                if url != closes_url:
                    print(f"finish: {problem or 'the push URL of origin changed during the run'} — nothing merged",
                          file=sys.stderr)
                    return 1
                if not closes_suite or certificate.suite_fingerprint(root) != closes_suite:
                    print("finish: the testing configuration changed during the closing run — nothing merged",
                          file=sys.stderr)
                    return 1
                nonce = certificate.authorize_close(root, url=url, ref=dest, old=checked.target, new=checked.tip,
                                                    suite=closes_suite)
                if not nonce:
                    print("finish: cannot write the closing push authorization — nothing merged", file=sys.stderr)
                    return 1
                remote = url
            try:
                pushed = _sh(root, ["git", "push", "-q", f"--force-with-lease={dest}:{checked.target}",
                                    remote, f"{checked.tip}:{dest}"],
                             {**route, certificate.CLOSE_AUTH_ENV: nonce} if nonce else route)
            finally:
                certificate.drop_close_auth(root, nonce)
            if not pushed:
                print("finish: umbrella push refused — run a fresh finish check", file=sys.stderr)
                return 1
            if nonce:  # the push went to the URL: origin's tracking ref follows by hand
                _sh(root, ["git", "update-ref", f"refs/remotes/origin/{default}", checked.tip, checked.target])
            published = published_sha = checked.tip
            previous = checked.target
        else:
            if _git("merge-base", "--is-ancestor", f"origin/{default}", "HEAD") is None:
                print(f"finish: origin/{default} is not an ancestor of HEAD — rebase onto origin/{default} and retry", file=sys.stderr)
                return 1
            published_sha = _git("rev-parse", "--verify", "HEAD")
            if not _sh(root, ["git", "push", "-q", "origin", f"HEAD:{default}"], route):
                return 1
            published = f"origin/{default}"
        _observe_landing(root, previous, published_sha, branch)
        if elsewhere:
            _refresh_integration(integration_checkout, default, published)
    else:
        for argv, env in ((["git", "checkout", "-q", default], None),
                          (["git", "merge", "--ff-only", branch], None),
                          (["git", "push", "-q", "origin", default], route)):
            if not _sh(root, argv, env):
                return 1
        _observe_landing(root, previous, _git("rev-parse", "--verify", default), branch)
    return _landed(root, branch, default)


def _landed(root: Path, branch: str, default: str) -> int:
    """The tail after main moved on origin: done, the remote branch deleted, the by-hand rest."""
    _done(root, branch)  # the merge is pushed: whatever fails next, it is done
    remote_branch = _git("ls-remote", "--heads", "origin", f"refs/heads/{branch}")
    if remote_branch:
        if not _sh(root, ["git", "push", "-q", "origin", "--delete", branch]):
            return 1
    else:
        print(f"finish: remote branch {branch} absent or unreadable — no remote delete")
    print(f"finish: merged {branch} into {default} and pushed. {_by_hand()}")
    return 0


def _finish_merge_armed(root: Path) -> bool:
    """`checks.finish_merge` in the worktree's testing config, read as `merge_suite` is;
    unreadable is off (the base)."""
    try:
        cfg = testing_config.load(root)
    except testing_config.ConfigError:
        return False
    return bool(((cfg or {}).get("checks") or {}).get("finish_merge"))


def _main_ref(default: str, local_only: bool) -> str:
    """Where main's tip T is read: origin's tracking ref, or the local default without a remote."""
    return f"refs/heads/{default}" if local_only else f"refs/remotes/origin/{default}"


def _rebase_conflicted(root: Path) -> bool:
    """The failed rebase stopped on unmerged paths: a rebase is in progress and git names one."""
    gitdir = _git("rev-parse", "--absolute-git-dir")
    if not gitdir or not any((Path(gitdir) / d).is_dir() for d in ("rebase-merge", "rebase-apply")):
        return False
    return bool(_git("diff", "--name-only", "--diff-filter=U"))


def _merge_fallback(root: Path, branch: str, default: str, saved: str, tip: str) -> bool:
    """M1 (#536): the rebase onto `tip` conflicted. Abort it, prove the abort, and merge
    `tip` on the branch with git's own tree when that merge is clean. False stops finish."""
    if not _sh(root, ["git", "rebase", "--abort"]) or _git("rev-parse", "--verify", "HEAD") != saved \
            or _git("status", "--porcelain") != "":
        print(f"finish: the rebase abort did not restore {saved[:12]} — nothing merged")
        return False
    print(f"finish: $ git merge-tree --write-tree HEAD {tip}", flush=True)
    proc = subprocess.run(["git", "merge-tree", "--write-tree", "HEAD", tip], capture_output=True,
                          text=True, cwd=str(root), env=git_environment())
    tree = proc.stdout.split("\n", 1)[0].strip() if proc.returncode == 0 else ""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree):
        print(f"finish: rebase stopped — a merge conflicts too; the rebase is aborted and {branch} is "
              f"unchanged: rebase onto {default} and resolve, then re-run /finish --apply")
        return False
    subject = f"merge: {default} into {branch} (finish fallback)"
    print(f"finish: $ git commit-tree {tree} -p {saved} -p {tip} -m '{subject}'", flush=True)
    new = _git("commit-tree", tree, "-p", saved, "-p", tip, "-m", subject)
    if not new or not _sh(root, ["git", "merge", "-q", "--ff-only", new]):
        print("finish: the fallback merge could not be written — nothing merged")
        return False
    print(f"finish: the rebase conflicts and git's own merge of {default} is clean — merged on the branch; "
          "the gates below judge whether the review still covers the tip")
    return True


def _landing_target(branch: str, default: str, tip: str) -> str | None:
    """What main moves to from `tip` (M1, #394): HEAD when its first-parent chain holds `tip`;
    else `L` (first parent `tip`, second HEAD, HEAD's tree) when HEAD contains `tip`. None stops."""
    head = _git("rev-parse", "--verify", "HEAD")
    chain = _git("rev-list", "--first-parent", head) if head else None
    if not head or chain is None:
        print("finish: cannot read the branch's history — nothing merged", file=sys.stderr)
        return None
    if tip in chain.split():
        return head
    if _git("merge-base", "--is-ancestor", tip, head) is None:
        print(f"finish: the branch does not contain main's tip {tip[:12]} — merge or rebase first "
              "(nothing merged)", file=sys.stderr)
        return None
    tree = _git("rev-parse", f"{head}^{{tree}}")
    landing = _git("commit-tree", tree, "-p", tip, "-p", head, "-m",
                   f"merge: {branch} into {default} (finish)") if tree else None
    parents = (_git("rev-list", "--parents", "-n", "1", landing) or "").split()[1:] if landing else []
    if not landing or parents != [tip, head] or _git("rev-parse", f"{landing}^{{tree}}") != tree:
        print("finish: the landing commit does not have main's tip first and the judged tree — "
              "nothing merged", file=sys.stderr)
        return None
    print(f"finish: the branch merged {default} — it lands as a merge from {default}'s side "
          f"({landing[:12]}: first parent {tip[:12]}, the judged tree)")
    return landing


def _land_from_tip(root: Path, branch: str, default: str, tip: str | None, other: Path | None,
                   route: dict[str, str]) -> bool:
    """M1 sites 1–2: main moves on origin only from `tip` (a lease push), to HEAD or to `L`."""
    if tip is None:
        print(f"finish: origin/{default}'s tip was not read after the fetch — nothing merged", file=sys.stderr)
        return False
    if _git("rev-parse", "--verify", "--quiet", _main_ref(default, False)) != tip:
        print("finish: main moved during the run — run finish again (nothing merged)", file=sys.stderr)
        return False
    target = _landing_target(branch, default, tip)
    head = _git("rev-parse", "--verify", "HEAD")
    if target is None or head is None:
        return False
    if other is not None:  # site 1: the hook checks that the pushed commit is HEAD
        if target != head and not _sh(root, ["git", "merge", "-q", "--ff-only", target]):
            return False
        if not _push_landing(root, default, tip, target, route):
            if target != head:
                _sh(root, ["git", "reset", "-q", "--keep", head])
            print(f"finish: {branch} is back at its tip", file=sys.stderr)
            return False
        _observe_landing(root, tip, target, branch)
        _refresh_integration(other, default, target)
        return True
    for argv, env in ((["git", "checkout", "-q", default], None),
                      (["git", "merge", "--ff-only", target], None)):
        if not _sh(root, argv, env):
            return False
    if not _push_landing(root, default, tip, target, route):
        print(f"finish: your local {default} is at {target[:12]}", file=sys.stderr)
        return False
    _observe_landing(root, tip, target, branch)
    return True


def _origin_tip(default: str) -> str | None:
    """origin's `default` as `ls-remote` reads it now; None when it cannot be read or is absent."""
    out = _git("ls-remote", "origin", f"refs/heads/{default}")
    return out.split()[0] if out else None


def _push_landing(root: Path, default: str, tip: str, target: str, route: dict[str, str]) -> bool:
    """Push exactly the validated `target` OID to origin's `default`, leased on `tip`. True only
    when origin was at `tip`, the push updated the ref (never `up to date`), and a fresh
    `ls-remote` reads `target` afterwards; anything else refuses with nothing recorded."""
    dest = f"refs/heads/{default}"
    refused = "the landing is refused: no landing recorded, nothing deleted"
    if (now := _origin_tip(default)) != tip:
        print(f"finish: origin's {default} is not at {tip[:12]} (it reads {(now or 'nothing')[:12]}) — "
              f"{refused}", file=sys.stderr)
        return False
    if _git("rev-parse", "--verify", "HEAD") != target:
        print(f"finish: HEAD is not the validated {target[:12]} — {refused}", file=sys.stderr)
        return False
    argv = ["git", "push", "--porcelain", f"--force-with-lease={dest}:{tip}", "origin", f"{target}:{dest}"]
    print(f"finish: $ {' '.join(argv)}", flush=True)
    inherited = {k: v for k, v in os.environ.items() if k != MERGE_ROUTE_ENV}
    proc = subprocess.run(argv, cwd=str(root), stdout=subprocess.PIPE, text=True,
                          env=git_environment({**inherited, **route}))
    print(proc.stdout, end="", flush=True)
    flags = [ln.split("\t", 1)[0] for ln in proc.stdout.splitlines() if f":{dest}\t" in ln]
    if proc.returncode != 0 or flags not in ([" "], ["+"]):
        print(f"finish: the push of {default} from {tip[:12]} did not update it (origin moved, it was "
              f"already published, or its push hook refused) — {refused}", file=sys.stderr)
        return False
    if (now := _origin_tip(default)) != target:
        print(f"finish: origin's {default} is not the validated {target[:12]} after the push (it reads "
              f"{(now or 'nothing')[:12]}) — {refused}", file=sys.stderr)
        return False
    return True


def _refresh_integration(checkout: Path, default: str, published: str) -> None:
    # Keep the other checkout's files and ref together.
    status = subprocess.run(["git", "-C", str(checkout), "status", "--porcelain"],
                            capture_output=True, text=True, env=git_environment())
    branch = subprocess.run(["git", "-C", str(checkout), "symbolic-ref", "--quiet", "--short", "HEAD"],
                            capture_output=True, text=True, env=git_environment())
    if status.returncode == 0 and not status.stdout.strip() and branch.returncode == 0 and branch.stdout.strip() == default:
        if not _sh(checkout, ["git", "merge", "--ff-only", published]):
            print(f"finish: push succeeded; refresh {checkout} manually", file=sys.stderr)
    else:
        print(f"finish: push succeeded; {checkout} was kept unchanged; refresh it manually")


COST_SUBJECT = "docs: record cost — #{issue}"


def _record_cost(root: Path, branch: str) -> None:
    """The cost commit (v2.94 E2): one COST line per phase of the branch's issue
    (`dispatch.phase_costs`: wall time including waits, tokens or `not-measured: <reason>`)
    appended to the journal shard attest writes (`attest._journal_target`), committed on its
    own — `finish --apply` is its one writer, in the run that writes the archive commit,
    right before it. Nothing is written without the telemetry module, without an issue in
    the branch name (`branch_issue`), without a phase record (no dispatch chain), or when
    the branch's range already carries the issue's COST lines (an earlier run that stopped
    before its archive commit) or cannot be read. A commit that fails leaves the journal as
    it was — nothing of it may ride into the archive commit — and the merge goes on."""
    number = branch_issue(branch) if branch else None
    if not number or not (root / TELEMETRY_MODULE).is_file():
        return
    issue = int(number)
    try:
        import dispatch as _dispatch  # lazy, as `usage`: bookkeeping never blocks the merge
        costs = _dispatch.phase_usage_details(root, issue, branch)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"finish: the cost of #{issue} was not recorded ({exc})", file=sys.stderr)
        return
    if not costs:
        return
    recorded = _cost_recorded(root, issue)
    if recorded is None:
        print(f"finish: the cost of #{issue} was not recorded — the branch's range cannot be read",
              file=sys.stderr)
        return
    if recorded:
        print(f"finish: the cost of #{issue} is already recorded on this branch — no second cost commit")
        return
    try:
        import attest as _attest  # the one owner of the journal shard
        shard = _attest._journal_target(root, root / JOURNAL_DIR)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"finish: the cost of #{issue} was not recorded ({exc})", file=sys.stderr)
        return
    rel = shard.relative_to(root).as_posix()
    try:
        old = shard.read_bytes() if shard.is_file() else None
    except OSError as exc:
        print(f"finish: the cost of #{issue} was not recorded ({exc})", file=sys.stderr)
        return
    text = (old or b"").decode("utf-8", errors="surrogateescape")
    if text:
        text += "\n" if text.endswith("\n") else "\n\n"
    text += "".join(
        cost_line(issue, c.phase, c.wall_seconds, c.tokens, c.reason,
                  input_tokens=c.input_tokens, cache_read=c.cache_read,
                  cache_write=c.cache_write, compactions=c.compactions) + "\n"
        for c in costs
    )
    try:
        shard.parent.mkdir(parents=True, exist_ok=True)
        shard.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    except OSError as exc:
        print(f"finish: the cost of #{issue} was not recorded ({exc})", file=sys.stderr)
        _restore(root, shard, rel, old)
        return
    if _sh(root, ["git", "add", "--", rel]) and _sh(root, ["git", "commit", "-q", "-m",
                                                          COST_SUBJECT.format(issue=issue), "--", rel]):
        return
    _restore(root, shard, rel, old)
    print(f"finish: the cost commit failed — {rel} is restored, nothing of it rides into the "
          f"archive commit; the merge goes on", file=sys.stderr)


def _cost_recorded(root: Path, issue: int) -> bool | None:
    """Does the branch's range (its fork point to HEAD) already add COST lines of `issue` to
    the journal? None when the range cannot be read: nothing is written then."""
    try:
        base = merge_base(root)
    except GitReadError:
        return None
    if base is None:
        return None
    names = _git("diff", "--name-only", "--no-renames", base, "HEAD", "--", JOURNAL_DIR)
    if names is None:
        return None
    want = f"COST work={issue} "

    def costs(text: str | None) -> int:
        # a fenced block is a quotation, as for every record reader (v2.94 code review)
        return sum(1 for _i, ln in fenced_lines(text or "")[0] if ln.strip().startswith(want))
    for rel in filter(None, names.splitlines()):
        if costs(_git("show", f"HEAD:{rel}")) > costs(_git("show", f"{base}:{rel}")):
            return True
    return False


def _restore(root: Path, shard: Path, rel: str, old: bytes | None) -> None:
    """The journal shard as it was before the cost commit: unstaged, its bytes back, or gone."""
    subprocess.run(["git", "reset", "-q", "--", rel], cwd=str(root), capture_output=True,
                   env=git_environment())
    try:
        if old is None:
            shard.unlink(missing_ok=True)
        else:
            shard.write_bytes(old)
    except OSError as exc:
        print(f"finish: restore {rel} by hand ({exc})", file=sys.stderr)


_BY_HAND = ("Remaining by hand: remove the worktree if one carried the branch "
            "(`git worktree remove <path> && git worktree prune`), publish/prune finished "
            "spec dirs, close the tracking issue with the merge commit ref (DoD)")


def _by_hand() -> str:
    """The by-hand remainder, with the `publish_and_prune.py` command of each finished
    spec dir of this branch (the tail's own lines) in place of the general words."""
    steps = list(getattr(check, "last_spec_steps", []))
    if not steps:
        return _BY_HAND
    return (_BY_HAND.replace("publish/prune finished spec dirs", "publish/prune each finished "
                             "spec dir of this branch (below)")
            + "".join(f"\nfinish: then $ {step}" for step in steps))


def _merge_locally(root: Path, branch: str, default: str, other: Path | None, *,
                   tip: str | None = None, armed: bool = False) -> int:
    """The merge of a repository without a remote (#330). Nothing is pushed, so no
    pre-push runs the gates: they run here first, with the merge target, as the
    push to main would run them — red merges nothing; a green check() of this
    same run on this HEAD and a clean tree already did (`_seen_green`). No route marker and no
    certificate: both have the pre-push as their only reader. `other` is the
    checkout that holds `default` when it is not this one: the fast-forward
    happens there, and this branch stays (it is checked out here)."""
    target = f"refs/heads/{default}"
    if armed and other is not None:  # M1 site 3: no conditional update under another checkout's index
        print(f"finish: {default} is checked out in {other} — land from there (nothing merged)", file=sys.stderr)
        return 1
    if _seen_green(target):
        print(f"finish: the gates ran green in this run on this HEAD with the merge target "
              f"{target}, on a clean tree — not run again")
    else:
        argv = gate_runner_argv(root)
        if argv is None:
            print(f"finish: gate suite NOT RUNNABLE (not red): {not_runnable_reason(root)} — nothing merged")
            return 1
        if not _sh(root, argv, {PUSH_TARGETS_ENV: target}):
            print(f"finish: the gates are red for the merge into {default} — nothing merged")
            return 1
    if not _landing_hold_clear(root, branch):
        return 1
    previous = _git("rev-parse", "--verify", target)
    if armed:  # M1 site 4: a compare-and-swap on the ref from `tip`, while the branch is checked out
        if _git("status", "--porcelain", "--untracked-files=no") != "":
            print(f"finish: the worktree is not clean after the suite — {default} does not move "
                  "(nothing merged)", file=sys.stderr)
            return 1
        if tip is None or previous != tip:
            print("finish: main moved during the run — run finish again (nothing merged)", file=sys.stderr)
            return 1
        landing = _landing_target(branch, default, tip)
        if landing is None:
            return 1
        if not _sh(root, ["git", "update-ref", target, landing, tip]):
            print(f"finish: {default} is no longer at {tip[:12]} — nothing merged", file=sys.stderr)
            return 1
        if not _sh(root, ["git", "checkout", "-q", default]):
            return 1
        _observe_landing(root, tip, landing, branch)
        _done(root, branch)
        kept = "" if _sh(root, ["git", "branch", "-d", branch]) else (
            f" `git branch -d {branch}` failed — it is checked out in another worktree; delete it there.")
    elif other is not None:
        if _git("merge-base", "--is-ancestor", default, "HEAD") is None:
            print(f"finish: {default} is not an ancestor of HEAD — rebase onto {default} "
                  f"and retry", file=sys.stderr)
            return 1
        if not _sh(other, ["git", "merge", "--ff-only", branch]):
            print(f"finish: the fast-forward in {other} failed — nothing merged", file=sys.stderr)
            return 1
        _observe_landing(root, previous, _git("rev-parse", "--verify", target), branch)
        _done(root, branch)
        kept = (f" {branch} stays, it is checked out here — to delete it: "
                f"`cd {other} && git worktree remove {root} && git branch -d {branch}`.")
    else:
        for step in (["git", "checkout", "-q", default], ["git", "merge", "--ff-only", branch]):
            if not _sh(root, step):
                return 1
        _observe_landing(root, previous, _git("rev-parse", "--verify", target), branch)
        _done(root, branch)  # merged is merged: a branch that cannot be deleted changes nothing
        kept = "" if _sh(root, ["git", "branch", "-d", branch]) else (
            f" `git branch -d {branch}` failed — it is checked out in another worktree; "
            f"delete it there.")
    print(f"finish: merged {branch} into {default} locally (the repository has no remote).{kept} {_by_hand()}")
    return 0


def _seen_green(target: str) -> bool:
    """check() saw the gates green in THIS process on the current HEAD, with a clean tree
    and this merge target (v2.94 B3). Nothing is stamped or kept across processes: after
    an archive commit or a rebase HEAD is another commit, and a tree left dirty since —
    or one git cannot read — runs them again."""
    seen = getattr(check, "green_at", None)
    if seen is None or seen[1] != target:
        return False
    return _git("rev-parse", "HEAD") == seen[0] and _git("status", "--porcelain") == ""


def _done(root: Path, branch: str) -> None:
    """The worker's `done`, with the usage line as its note. A pushed merge
    never ends in a traceback over bookkeeping."""
    issue, tokens = usage(root, branch)
    print(f"finish: {tokens}")
    try:
        import dispatch as _dispatch
        _dispatch.forget_branch(root, branch)  # closes token windows, kills dead tmux windows, clears map
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"finish: merged, but dispatch cleanup for {branch} failed ({exc})", file=sys.stderr)
    try:
        import report as _report
        _report.write_report(root, "done", issue=issue, note=tokens,
                             worker=os.environ.get("PROCESS_WORKER") or branch)
        if _report.publish_if_steered(root) is False:
            print("finish: the `done` report is written but not published — the other host "
                  "counts the issue in progress until the next sync", file=sys.stderr)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"finish: merged, but the `done` report was not written ({exc}) — "
              f"`report.py done --issue N` by hand", file=sys.stderr)


def usage(root: Path, branch: str | None) -> tuple[int | None, str]:
    """(issue, `tokens: …` line) — the issue the branch name leads with; the
    count is dispatch's (`issue_tokens`), `not measured` when it cannot tell."""
    number = branch_issue(branch) if branch else None
    issue = int(number) if number else None
    try:
        import dispatch as _dispatch
        return issue, _dispatch.tokens_line(root, issue)
    except Exception:  # noqa: BLE001 — a usage line never blocks the merge
        return issue, "tokens: not measured"


def _quiet_range(root: Path, *, paths: set[str] | None = None, tip: str = "HEAD") -> bool:
    """The branch's change since its fork is quiet (`quiet.py`, the push's own
    owner and path set); anything git cannot list is not quiet."""
    import test_select  # noqa: PLC0415

    if paths is None:
        try:
            paths = test_select.changed_paths(root, None)
        except test_select.Unjudgeable:
            return False
    classes = quiet.classify(root, paths, tip)
    for line in quiet.report(classes):
        print(f"finish: {line}")
    return quiet.is_quiet(classes)


def _closing(root: Path, snapshot: umbrella.Snapshot) -> tuple[list[str], bool | None, str] | None:
    """U3.7: (the umbrellas this landing closes, the flag — None when unreadable —, why), or
    None when it closes none or `umbrella.authoritative_integration` is off. The flag is read
    first, so flag off judges exactly the base."""
    armed, why = umbrella.integration_state(root)
    if armed is False:
        return None
    stems = umbrella.closing(root, snapshot.target, snapshot.tip)
    return (stems, armed, why) if stems else None


def _closing_url() -> tuple[str | None, str | None]:
    """U3.7 (review r2 #5): (the one effective push URL of `origin`, or why there is none).
    The closing landing pushes to that pinned URL only, and its authorization names it."""
    urls = (_git("remote", "get-url", "--push", "--all", "origin") or "").splitlines()
    if len(urls) != 1 or not urls[0].strip():
        return None, (f"the closing landing needs exactly one push URL for origin, found {len(urls)} "
                      f"(`git remote get-url --push --all origin`)")
    return urls[0].strip(), None


def _closing_refusal(root: Path, tests: str | None, tests_passed: bool) -> str | None:
    """U3.7 / I5: the landing that closes an umbrella (its exact archive, or the drop of its last
    open part) runs the configured `merge_suite` itself, fresh — no quiet skip, no claim, no
    other command, no certificate in place of the run."""
    closes = getattr(check, "last_closes", None)
    if not closes:
        return None
    suite, _ = _configured_merge_suite(root)
    url, problem = _closing_url()
    if problem:
        return f"finish: this landing closes umbrella {', '.join(closes[0])} — {problem} (nothing applied)"
    if closes[1] and suite and not tests_passed and tests and tests.strip() == suite:
        return None
    return (f"finish: this landing closes umbrella {', '.join(closes[0])} — authoritative integration runs "
            f"the configured suite: `{umbrella.INTEGRATE}` (nothing applied)")


def _configured_merge_suite(root: Path) -> tuple[str | None, str | None]:
    """(the project's `merge_suite` or None, why testing.local.json cannot be read)."""
    try:
        cfg = testing_config.load(root)
    except testing_config.ConfigError as exc:
        return None, str(exc)
    return (cfg or {}).get("merge_suite") or None, None


def main() -> int:
    args = [a for a in sys.argv[1:]]
    tests: str | None = None
    bare_tests = False
    if "--tests" in args:
        i = args.index("--tests")
        value = args[i + 1] if i + 1 < len(args) else None
        if value is not None and not value.strip():
            print("finish: `--tests ''` names no command", file=sys.stderr)
            return 2
        # a path is the root argument, never a test command (`--tests .`); a bare name is a
        # command even where a folder shares it (`--tests make`, refute v2.75 r2)
        if value is None or value.startswith("--") or (
                Path(value).is_dir() and (value in (".", "..") or "/" in value or os.sep in value)):
            bare_tests = True  # `--tests` alone: the project's merge_suite (#255)
            del args[i]
        else:
            tests = value
            del args[i:i + 2]
    tests_passed = "--tests-passed" in args
    do_apply = "--apply" in args
    positional = [a for a in args if not a.startswith("--")]
    root = Path(positional[0] if positional else ROOT).resolve()
    suite, broken = _configured_merge_suite(root)
    if broken and (bare_tests or tests_passed):
        # whether a merge_suite is set cannot be told — the push refuses the file anyway
        print(f"finish: testing.local.json cannot be read — {broken}", file=sys.stderr)
        return 2
    if bare_tests:
        if not suite:
            print("finish: `--tests` without a command needs `merge_suite` in testing.local.json "
                  "— name the command: `--tests CMD`", file=sys.stderr)
            return 2
        tests = suite
    if tests_passed and suite:
        # a claim where evidence is configured: the push would run the suite again anyway
        print(f"finish: `--tests-passed` certifies nothing while `merge_suite` is set — run "
              f"`--apply --tests` (it runs `{suite}` and writes the merge certificate)", file=sys.stderr)
        return 2
    if do_apply:
        return apply(root, tests=tests, tests_passed=tests_passed)
    blockers, tail = check(root)
    if blockers:
        print("finish: BLOCKED:")
        for b in blockers:
            print(f"  - {b}")
        return 1
    print("finish: ready — remaining tail, in order:")
    for i, step in enumerate(tail, 1):
        print(f"  {i}. {step}")
    if check.last_umbrella:
        pass  # the preview already gave the supported command
    elif _local_only():
        print("finish: `--apply` executes archive + rebase (+ local merge and branch delete "
              "once --tests CMD ran the full suite; without a remote --tests-passed is refused)")
    else:
        print("finish: `--apply` executes archive + rebase (+ merge, push, branch delete once "
              "the full suite is asserted via --tests CMD or --tests-passed — or at once for a "
              "quiet range: bookkeeping and inert paths only, `quiet.py`)")
    print(f"finish: {usage(root, _git('rev-parse', '--abbrev-ref', 'HEAD'))[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
