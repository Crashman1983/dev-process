#!/usr/bin/env python3
"""make_review_bundle: assemble the read-only bundle an independent reviewer
consumes — the process's portable interface to ANY reviewing model.

Verification independence (verification-independence.md) says a Tier 2+ review
runs in a fresh process over a read-only bundle, not in the producing context —
and a Tier 3 review preferably on another model family. What makes that
portable is the *artifact*: one self-contained markdown document any model can
take as its whole input. This tool assembles it:

  1. the reviewer preamble (role, independence expectations, read-only rule);
  2. the kernel block (the binding rules, from docs/process/kernel.md);
  3. the review checklist (what a review actually checks);
  4. the product frame (PRODUCT.md — direction to judge the change against);
  5. the plan(s) under review — the plans the branch touches;
  6. the diff (BASE...HEAD, three-dot: what the branch adds) and the list of
     its files;
  7. the output grammar: the REVIEW line imported from check_review.py (the
     gate that parses it — that half cannot drift), plus the FINDING line whose
     owner is the github-issues module's report gate (journal-state-plans.md);
     a template test pins the FINDING tokens to that gate's enums.

Plus the fix-streak note (check_fix_streak.py, rules 4 and 6) when the branch
has one — its only call site, once per review round.

Sources that cannot be read are named in place, never silently skipped.

Usage:
    make_review_bundle.py [--skip-preflight] [--base REF] [--plan SLUG]
        [--plan-review] [--work ID] [--tier N] [--since REF] [-o FILE]

The plans under review are the plans the branch touches (`BASE...HEAD`):
active, archived or `specs/<dir>/plan.md` — never every plan in the repo.
--plan names them explicitly instead: every plan whose file name (a Spec Kit
plan: its path) contains SLUG, archived ones included; no match is an error.
--plan-review marks the bundle as a plan review (the report header then
carries `phase: plan`); --plan alone also serves a code review whose plans
detection misses. A plan review runs neither the merge-conflict check nor the
preflight gates: its reviewer reads no code, and the plan's own push runs the
gates (plan.md runs them after the plan commit, before the bundle).
--work binds a code bundle's judging block to the work's plan when its report
keys are unique. --skip-preflight skips the preflight of a code bundle.

--tier asserts the caller's tier — a floor, never a discount: where a bundled
plan declares a higher one, that one wins. --since shows the reviewer only
the changes since REF (a fix round), with the previous round's findings and
the full branch's file surface — a reading aid: the REVIEW_ARTIFACT line, and
so the verdict, always names the whole branch (verification-independence.md,
"What each round judges").

--base defaults to the first of origin/main, main, origin/master, master that
git can resolve. Output goes to stdout unless -o is given. The repo root is
resolved via git (works from a subdirectory); read-only; never a gate, never in
CI. Stdlib only.
"""
from __future__ import annotations

import itertools
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

# check_review.py owns the REVIEW grammar; check_kernel.py owns kernel-block
# extraction — importing both keeps this tool byte-honest with the gates
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from process_git import fork_point, git_environment, git_ignored, path_matches  # noqa: E402
import check_kernel as _kernel_gate  # noqa: E402
import check_review as _review_gate  # noqa: E402
import gate_invoke as _launch  # noqa: E402  (one owner for "how to start the runner")
import ui_evidence as _ui  # noqa: E402  (one owner of UI evidence: pairs, void, visibility)
import process_rules as _rules  # noqa: E402  (one source per rule: docs/process/rules/)

CHECKLIST = "docs/process/review-checklist.md"
# the project's own review dimensions (stack, domain) — owned by the project, carried here
LOCAL_CHECKLIST = "docs/process/review.local.md"
# checklist sections scoped by the path classes a diff touches (#281)
REVIEW_SECTIONS = "docs/process/review-sections.local.json"
PRODUCT = "PRODUCT.md"
PLANS = _review_gate.PLANS_ACTIVE
# where a plan under review may live: active, archived (the plan is archived
# before the bundle is built — workflow.md), or a Spec Kit plan
PLAN_HOMES = (*_review_gate.PLAN_KINDS, "plan-archive")
REVIEWS = ".process-work/reviews"
DEFAULT_BASES = _review_gate.INTEGRATION_REFS
PREFLIGHT_TIMEOUT_S = 600


def _read(root: Path, rel: str) -> str | None:
    p = root / rel
    try:
        return p.read_text(encoding="utf-8") if p.is_file() else None
    except (UnicodeDecodeError, OSError):
        return None


def _kernel_block(root: Path) -> str | None:
    text = _read(root, _kernel_gate.KERNEL_DOC)
    if text is None:
        return None
    # >1 START marker is ambiguous (the kernel gate hard-fails it) — refusing
    # here beats silently bundling whichever block happens to come first
    if text.count(_kernel_gate._START) > 1:
        return None
    return _kernel_gate._block(text)


def _git(root: Path, *args: str) -> str | None:
    try:
        # errors="replace": a non-UTF-8 tracked text file must degrade to
        # replacement chars in the diff, not crash the whole bundle
        r = subprocess.run(["git", "-C", str(root), *args],
                           capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace", env=git_environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _git_bytes(root: Path, *args: str) -> bytes | None:
    """Raw Git stdout for artifact hashing; decoding must not change bytes."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            timeout=60,
            env=git_environment(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _repo_root(cwd: Path) -> Path:
    """The git toplevel when available — running from a subdirectory must not
    silently lose the root-level plan/kernel/PRODUCT sources."""
    top = _git(cwd, "rev-parse", "--show-toplevel")
    return Path(top.strip()) if top and top.strip() else cwd


def _resolve_base(root: Path, base: str | None) -> str | None:
    candidates = (base,) if base else _review_gate.integration_refs(root)
    for c in candidates:
        if c and _git(root, "rev-parse", "--verify", "--quiet", f"{c}^{{commit}}") is not None:
            _fork(root, c)  # a range without one fork point is refused here, by name
            return c
    return None


def _fork(root: Path, base_ref: str) -> str:
    """The fork point of HEAD from `base_ref` (`process_git.fork_point`, the
    one owner): a criss-cross picked one base silently, and the bundle bound
    a range the gate and the template check read differently."""
    try:
        return fork_point(root, base_ref, "HEAD")
    except ValueError as exc:
        raise SystemExit(f"make_review_bundle: cannot bound {base_ref}...HEAD — {exc}") from None


def _same_branch_targets(root: Path) -> dict[str, str]:
    """v2.135 U6.2 (verify #2): armed gate reuse, the preflight tells its gates what an
    ordinary push of this branch tells them (`refs/heads/<branch>`), so both read one
    receipt; flags off, a detached HEAD, an integration branch or a caller that names
    targets itself — nothing added (the base)."""
    if os.environ.get(_review_gate.PUSH_TARGETS_ENV):
        return {}
    try:
        import receipts  # noqa: PLC0415
        import testing_config  # noqa: PLC0415
        armed = receipts.flags(testing_config.load(root))
    except Exception:  # noqa: BLE001 — unreadable: the base
        return {}
    if not (armed["reuse_gates"] or armed["receipt_binding"]):
        return {}
    r = subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=root, capture_output=True, text=True,
                       env=git_environment())
    ref = r.stdout.strip()
    if r.returncode or not ref.startswith("refs/heads/") or ref in set(_review_gate.integration_targets(root)):
        return {}
    return {_review_gate.PUSH_TARGETS_ENV: ref}


def _preflight(root: Path) -> tuple[bool, int, str]:
    """Run the authoritative gate runner before dispatching a review."""
    argv = _launch.gate_runner_argv(root)
    if argv is None:
        # exit 2 = unavailable, distinct from 1 = gates red: a runner that
        # cannot start is a launch problem, not a finding about the branch
        return False, 2, (f"review bundle unavailable: preflight runner not "
                          f"runnable — {_launch.not_runnable_reason(root)}")
    try:
        result = subprocess.run(
            argv, cwd=root, capture_output=True, text=True,
            timeout=PREFLIGHT_TIMEOUT_S, encoding="utf-8", errors="replace",
            env=git_environment({**os.environ, "PROCESS_GATE_STATION": "review", **_same_branch_targets(root)}),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, 2, (
            f"review bundle unavailable: preflight runner could not run "
            f"({type(exc).__name__})"
        )
    if result.returncode:
        detail = (result.stdout + result.stderr).strip()
        return False, 1, (
            "review bundle blocked: preflight gates failed"
            + (f"\n{detail}" if detail else "")
        )
    return True, 0, ""


FIX_STREAK = Path(__file__).resolve().parent / "check_fix_streak.py"


def _fix_streak(root: Path) -> str:
    """Rules 4/6 as a note in the bundle — once per review round, never blocking. Not a
    gate: the runner's output stays hidden unless it fails, and the note never fails."""
    try:
        r = subprocess.run([sys.executable, str(FIX_STREAK), "."], cwd=root,
                           capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace", env=git_environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"## Fix streak\nfix-streak: not evaluated ({type(exc).__name__})\n"
    if r.returncode:
        why = (r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]
        return f"## Fix streak\nfix-streak: not evaluated ({why})\n"
    notes = [ln for ln in r.stdout.splitlines() if ln.startswith("fix-streak: note:")]
    return "## Fix streak\n" + "\n".join(notes) + "\n" if notes else ""


def _read_plan(plan: Path) -> str:
    """A plan's text; a byte that is not UTF-8 becomes a replacement char —
    the rest of the plan (its tier, its REFUTE lines) must not vanish with
    it (downstream refute: one bad byte read the whole plan as empty)."""
    try:
        return plan.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _rel(root: Path, plan: Path) -> str:
    return plan.relative_to(root).as_posix()


def _label(root: Path, plan: Path) -> str:
    """How the bundle names a plan: its file name, or `specs/<dir>/plan.md`
    for a Spec Kit plan (every one of them is called plan.md)."""
    rel = _rel(root, plan)
    # `_shown`: a name with a control character (a newline) or a byte that is
    # no UTF-8 is printed escaped — raw, it broke the heading or the write
    return _shown(rel if _review_gate.record_kind(rel) == "spec-plan" else plan.name)


def _plans_from_filter(root: Path, plan_filter: str) -> list[Path]:
    """`--plan`: every plan whose file name contains the filter — active or
    archived — or a Spec Kit plan whose path does (its directory or its
    printed label `specs/<dir>/plan.md`); an issue (`2631`, `#2631`) also
    finds the plans that declare it (`issue: #2631`) whatever their file name
    (#207; active and Spec Kit plans). A filter matching nothing is an error: a bundle without the plan
    asked for would be reviewed as if the work had none."""
    issue = plan_filter.lstrip("#")
    by_issue = issue.isascii() and issue.isdigit()

    def declares(rel: str, f: Path) -> bool:
        # read as the gate reads work ids: a fenced `issue:` is an example; an archived
        # plan of a reopened issue is history, found by its name only (refute v2.75 r3)
        if not by_issue or _review_gate.record_kind(rel) == "plan-archive":
            return False
        text = _review_gate._unfenced(_read_plan(f))
        return issue in _review_gate._plan_work_ids(_review_gate.plan_stem(rel), text, include_dedated=False)

    hits = [f for rel, f in _review_gate.record_files(root, PLAN_HOMES)
            if plan_filter in (rel if _review_gate.record_kind(rel) == "spec-plan" else f.name)
            or declares(rel, f)]
    if not hits:
        raise SystemExit(
            f"make_review_bundle: --plan {plan_filter!r} matches no plan. Searched:\n"
            f"  {PLANS}/*{plan_filter}*.md\n"
            f"  {_review_gate.PLANS_ARCHIVE}/**/*{plan_filter}*.md\n"
            f"  {_review_gate.SPECS_DIR}/*{plan_filter}*/{_review_gate.SPEC_PLAN}")
    return hits


def _plans_under_review(root: Path, base_ref: str | None, plan_filter: str | None) -> list[Path]:
    """The plans this review is about: with `--plan`, the ones it names;
    otherwise the plans the branch touches (`base_ref...HEAD`) — active,
    archived or Spec Kit — plus every plan whose issue a commit of the range
    claims (the review gate's own join), and nothing else.

    Bundling every active plan buried the reviewed one downstream (29 active
    plans, some 12,000 lines of other work's text) and let a foreign plan's
    `tier:` refuse a delta. A plan the branch never touched is not the plan
    under review. No base: nothing can be listed, so no plan is bundled."""
    if plan_filter:
        return _plans_from_filter(root, plan_filter)
    if base_ref is None:
        return []
    # -z through the owner of the names: a quoted non-ASCII plan name would
    # match no file and the plan the branch carries would be missing
    names = _review_gate._names(_review_gate._git_bytes(
        root, "diff", "--name-only", "--no-renames", "-z", f"{base_ref}...HEAD"))
    if names is None:
        # a list git cannot give is no "no plan under review": the bundle would
        # carry no plan, no tier and no refute warning, and say nothing
        raise SystemExit(f"make_review_bundle: git cannot list the files of {base_ref}...HEAD "
                         "— repair the clone (`git fsck`, fetch) and build again")
    plans = {rel for rel in names
             if _review_gate.record_kind(rel) in PLAN_HOMES and (root / rel).is_file()}
    # a feature is touched when any file of its spec directory changes: a branch that
    # only ticks tasks.md implements that plan (it had no plan, tier or refute warning)
    specs = _review_gate.SPECS_DIR + "/"
    for rel in names:
        parts = rel[len(specs):].split("/") if rel.startswith(specs) else []
        spec_plan = f"{specs}{parts[0]}/{_review_gate.SPEC_PLAN}" if len(parts) > 1 else ""
        if spec_plan and (root / spec_plan).is_file():
            plans.add(spec_plan)
    # the gate's second join: a plan is this work's when a commit of the range
    # CLAIMS its issue (`check_review.issue_refs_in_range`), touched or not —
    # otherwise the gate enforced a Tier 3 plan the bundle never showed, and a
    # delta was accepted on a caller's --tier 2 (refutation)
    fork = _fork(root, base_ref)
    try:
        claimed = _review_gate.issue_refs_in_range(root, "HEAD", base=fork, strict=True)
    except _review_gate.GitReadError:
        raise SystemExit(f"make_review_bundle: git cannot read the commits of {base_ref}..HEAD "
                         "— repair the clone and build again") from None
    if claimed:
        for rel, f in _review_gate.record_files(root, PLAN_HOMES):
            text = _review_gate._unfenced(_read_plan(f))
            if claimed & _review_gate._plan_issue_numbers(text):
                plans.add(rel)
    return [root / rel for rel in sorted(plans)]


def _declared_tier(texts: list[str]) -> int | None:
    """The highest tier the plans declare, each read as the review gate reads
    it (`check_review.plan_tier`) — a fenced example or a second `tier:` line
    is no declaration (refutation: the bundle warned and refused on tiers the
    gate never saw)."""
    tiers = [t for t in (_review_gate.plan_tier(text) for text in texts) if t is not None]
    return max(tiers) if tiers else None


_DATED = re.compile(r"^\d{4}-\d{2}-\d{2}-")


class _ReviewedDiff(NamedTuple):
    """The reviewed range and what the reviewer reads of it.

    `base` is the fork point of `head` with the integration branch: a REVIEW
    always binds the whole branch, also when the reviewer reads only a fix
    round's delta (`since`). `text` is the diff without `--binary`: a binary
    file reads as one `Binary files … differ` line instead of its base85
    payload, which no reviewer can read and which alone once pushed a bundle
    past a model's prompt limit (downstream: 24 PNG baselines)."""

    base: str
    head: str
    text: str
    range_spec: str
    binaries: bool
    since: str | None


# every git-config knob pinned, so the text read is the same on every clone
READABLE_DIFF = tuple(a for a in _review_gate.CANONICAL_DIFF if a not in ("--binary", "--full-index"))
_BINARY_LINE = re.compile(r"^Binary files .* differ$", re.MULTILINE)


def _review_artifact(root: Path, base_ref: str, since: str | None = None) -> _ReviewedDiff | None:
    """The reviewed range (fork point..HEAD) and its readable text — with
    `since`, the text of the fix round since that head only (a reading aid:
    own first-parent changes and merge resolutions, never main's side)."""
    base = _fork(root, base_ref)
    head = _git(root, "rev-parse", "HEAD")
    if not base or not head:
        return None
    base_sha, head_sha = base.strip(), head.strip()
    range_spec = f"{base_sha}...{head_sha}"
    since_sha = None
    if since:
        since_sha = (_git(root, "rev-parse", "--verify", "--quiet", f"{since}^{{commit}}") or "").strip()
        shown = _review_gate.delta_diff(root, since_sha, head_sha, binary=False) if since_sha else None
    else:
        shown = _git_bytes(root, *READABLE_DIFF, range_spec)
    if shown is None:
        return None
    text = shown.decode("utf-8", errors="replace")
    return _ReviewedDiff(base_sha, head_sha, text, range_spec,
                         _BINARY_LINE.search(text) is not None, since_sha)


def _fenced(body: str, info: str = "") -> str:
    """`body` in a fence longer than any backtick run inside it (min 4): a
    diff of a markdown file, or a file name, carries its own ``` runs, which
    would close a plain fence early and corrupt everything after it."""
    longest = max((len(m) for m in re.findall(r"`+", body)), default=0)
    fence = "`" * max(4, longest + 1)
    return f"{fence}{info}\n" + body + ("" if body.endswith("\n") else "\n") + fence + "\n"


# the test-evidence question (#225) of the bundle-only grammar; the supervised grammar keeps the
# previous release's wording of it — each AC-asking input carries one, whatever a project's
# section map leaves of the checklist (code review r1, ruling 8)
TEST_EVIDENCE_QUESTION = ("Would the named test fail if the behaviour were deleted, or pass on a stub, a "
                          "mocked-away call, state outside its temp dir?")


# C6, armed only (`review_evidence.blocker_red_field`): unarmed, the grammar lines and
# the route words stay as they are
BLOCKER_NOTE = ("\n\nA `blocker` ends its title with `— red: <path>::<test>` (the test that goes red) "
                "or `— no red test: <one sentence why none can>`.")


def _grammar_section(plan_review: bool = False, review_round: int | None = None,
                     lens: bool = False, *, work: str | None = None, blocker_field: bool = False) -> str:
    # One executable example per output route (structural rebuild T4): the commands, and
    # the judgment the evidence needs; what form.py and attest.py check is not restated.
    # The FINDING line's owner is check_issues.py (github-issues module — not importable
    # here, it renders conditionally); its tokens are pinned to that gate's enums by a test.
    plan_note = (" Pass `--plan-review` to attest too. The writer puts `phase: plan` in the report."
                 if plan_review else "")
    round_note = ""
    if review_round is not None:
        round_note = f"The writer puts `round: {review_round}` in the report header block. "
        if lens:
            round_note += (f"This head already carries a block of this round. For another lens "
                           f"of that round, pass `attest.py --round {review_round}`.\n\n")
        else:
            round_note += ("A second lens of a round that already blocked uses that round in the "
                           "report writer and passes `attest.py --round <that round>`.\n\n")
    work_arg = shlex.quote(_shown(work)) if work else '"<exact plan slug>"'
    blocker_note = BLOCKER_NOTE if blocker_field else ""
    phase_arg = " --plan-review" if plan_review else ""
    round_arg = f" --round {review_round}" if review_round is not None else ""
    attest_cmd = (f'python scripts/process/attest.py --bundle "<this file>" --work {work_arg} '
                  '--tier "<tier>" --reviewer "<name>" --model "<model>" --independence "<tokens>" '
                  f'--verdict "<pass or block>" --with "<report>"{phase_arg}{round_arg}')
    # #225: attest.py refuses a Tier 2+ code-review pass whose report misses this
    ac_note = ("" if plan_review else
               "One line per acceptance criterion the plan names, the test that goes red when it breaks "
               "(`form.py evidence set` replaces the rows; `--struck` or `--unproven` instead of `--test`):\n\n"
               '    python scripts/process/form.py evidence add --report "<report>" --ac "<id>" '
               '--test "<path>::<test>"\n\n'
               f"{TEST_EVIDENCE_QUESTION}\n\n")
    return f"""Create the report from this bundle's pinned range; write findings above `## Acceptance`.{plan_note}

    python scripts/process/form.py report new --bundle "<this file>" --work {work_arg} --reviewer "<name>" --model "<model>"{phase_arg}{round_arg}

{ac_note}Record the verdict (`pass` or `block`), probe with it and every record you carry
(`--with`), fix what the probe names and rerun it; when it accepts, commit with the same arguments:

    python scripts/process/form.py report verdict --report "<report>" pass

    {attest_cmd} --dry-run

    {attest_cmd} --commit

`--bundle` binds the reviewed range: do NOT type `base=… head=…` yourself; code committed
after that head is unreviewed. `--independence`: tokens from {sorted(_review_gate.INDEP_TOKENS)} —
`bundle,non-implementing` in a fresh context, plus `cross-model` if your model family differs
from the implementer's, else `single-family`. `--model`: your own model id, verbatim.

One line per finding:

    FINDING sev=<blocker|major|minor|nit> action=<fix|accept|follow-up> issue=<ref|-> gate=<judgement|possible|name> [origin=<draft|fix|late>] [kind=<knowledge-gap|requirement|implementation|test-gap|process|environment>] [by=<your family: claude|codex|…>] [class=<mechanical|testable|judgment>] [rule=<check-name>] [at=<path>:<line>|<path>:<first>-<last>|<path>|->] <title>{blocker_note}

`gate`: the checklist's "could a check have found it?" — `judgement` (a reader), `possible`
(no rule yet) or the rule's name. `origin`: `draft` as first reviewed, `fix` brought in by a
fix round, `late` in the draft but found only now. `kind`: `knowledge-gap` = the author
did not know something that already existed (a note, a story, an ADR, a module). `class`: required on every
`blocker` and `major`, like `at` — `mechanical` (a static rule), `testable` (a deterministic
test technique) or `judgment` (only a reader); for the first two, `rule` names the check in
one token. `at`: the place at the reviewed head, or `-`; a space in a path is `%20`.

{round_note}Judge against the checklist and the rules above; cite file:line evidence; a
`pass` with unfixed blockers is a false green — verdict `block` instead."""



def _supervised_grammar(plan_review: bool = False, review_round: int | None = None,
                     lens: bool = False, *, work: str | None = None, blocker_field: bool = False) -> str:
    """The Codex review's grammar: the previous release's text, word for word (Study A
    placement fix). Its reviewer read this section as evidence and
    answered the trusted prompt's JSON; the leaner `_grammar_section` serves bundle-only
    routes, whose reviewer runs these commands."""
    fields = " ".join(f"{k}=…" for k in sorted(_review_gate.REQUIRED))
    plan_note = ("\n\nPass `--plan-review` to attest too. The writer puts `phase: plan` in "
                 "the report so plan and code rounds count separately."
                 if plan_review else "")
    round_note = ""
    if review_round is not None:
        round_note = (f"The writer records `round: {review_round}` in the report header block "
                      "so findings count toward the round this bundle covers. ")
        if lens:
            round_note += (f"This head already carries a block of this round. For another lens "
                           f"of that round, pass `attest.py --round {review_round}`.\n\n")
        else:
            round_note += ("A second lens of a round that already blocked uses that round in the "
                           "report writer and passes `attest.py --round <that round>`.\n\n")
    work_arg = shlex.quote(_shown(work)) if work else '"<exact plan slug>"'
    blocker_note = BLOCKER_NOTE if blocker_field else ""
    phase_arg = " --plan-review" if plan_review else ""
    round_arg = f" --round {review_round}" if review_round is not None else ""
    attest_cmd = (f'python scripts/process/attest.py --bundle "<this file>" --work {work_arg} '
                  '--tier "<tier>" --reviewer "<name>" --model "<model>" --independence "<tokens>" '
                  f'--verdict "<pass or block>" --with "<report>"{phase_arg}{round_arg}')
    # #225: attest.py refuses a Tier 2+ code-review pass whose report misses this
    ac_note = ("" if plan_review else
               "One line per acceptance criterion the plan names — the test that goes red "
               "when that behaviour breaks, or `unproven`:\n\n"
               '    python scripts/process/form.py evidence add --report "<report>" --ac "<id>" '
               '--test "<path>::<test>"\n\n'
               "Use `form.py evidence set` with the same arguments to replace the criterion's rows.\n\n"
               "Use `--struck` to confirm a strike or `--unproven` to record missing proof.\n\n"
               "Ask of each named test: would it fail if the behaviour were deleted, or does it "
               "pass on a stub, a mocked-away call, state outside its temp dir? An `unproven` "
               "criterion is a `kind=test-gap` finding and refuses a pass.\n\n")
    return f"""Attest writes a REVIEW record with these fields:

    REVIEW {fields}

Create the report from this bundle's pinned range and use the plain work id.

    python scripts/process/form.py report new --bundle "<this file>" --work {work_arg} --reviewer "<name>" --model "<model>"{phase_arg}{round_arg}

Write findings and observations above `## Acceptance`.

{ac_note}Record the verdict
with `python scripts/process/form.py report verdict --report "<report>" pass`
or use `block`. Probe those bytes, using the verdict you wrote and including
the report and any other records you intend to carry with `--with`.

    {attest_cmd} --dry-run

Apply the fixes the probe names and rerun it after each edit. When it
accepts, use the same arguments and `--with` files to commit.

    {attest_cmd} --commit

Attest takes the reviewed range from the `REVIEW_ARTIFACT` line above. Use
`--bundle` and do NOT type `base=… head=…` yourself.
Code committed after that head is unreviewed for the gate.

- `verdict`: one of {sorted(_review_gate.VERDICTS)}.
- `independence`: comma-joined tokens from {sorted(_review_gate.INDEP_TOKENS)} —
  attest honestly what you are: reading this bundle in a fresh context is
  `bundle,non-implementing`; add `cross-model` only if you are a different
  model family than the implementer, else declare `single-family`.
- `tier`/`round`: integers; `work`: the issue number or plan slug under review.
- `model`: your own model's id, verbatim — the *relation* to the implementer is
  what `independence` records, so `same`/`cross` there says nothing new.

For each finding, one line:

    FINDING sev=<blocker|major|minor|nit> action=<fix|accept|follow-up> issue=<ref|-> gate=<judgement|possible|name> [origin=<draft|fix|late>] [kind=<knowledge-gap|requirement|implementation|test-gap|process|environment>] [by=<your family: claude|codex|…>] [class=<mechanical|testable|judgment>] [rule=<check-name>] [at=<path>:<line>|<path>:<first>-<last>|<path>|->] <title>{blocker_note}

- `gate`: could a linter, type checker or gate rule have produced this finding?
  `judgement` = no, it needed a reader; `possible` = yes, but no rule exists
  yet; otherwise the name of the rule that now catches it. `possible` is the
  one that matters: it marks a finding every future change will pay a reader
  to rediscover until somebody writes the rule.
- `origin` (optional): `draft` = in the change as first reviewed, `fix` =
  introduced by a fix round, `late` = in the draft but found only now.
- `kind` (optional): what sort of defect — `knowledge-gap` = the author did not
  know something that already existed (a note, a story, an ADR, a module);
  `requirement`, `implementation`, `test-gap`, `process`, `environment` as named.
- `class`: required on every `blocker` and `major` finding (the report gate refuses
  one without it), optional below — what could have caught it: `mechanical` = a
  static rule over files or the diff, `testable` = a deterministic test
  technique (property, mutation, fault injection, contract), `judgment` = only a
  reader. For `mechanical` and `testable`, `rule` names the check in one token
  (`rule=mutation-of-changed-lines`); a class that keeps coming back is the next
  gate to write (`process_kpis.py findings`).
- `at`: required on every `blocker` and `major` finding, like `class` — where the
  defect is at the reviewed head: `<path>:<line>`, `<path>:<first>-<last>`, the file
  `<path>`, or `-` when there is no single place (something missing, the design).
  Lines count from 1; write a space in a path as `%20`. `process_kpis.py rounds`
  reads it to tell a block on code round 1 already saw from one on new code.

{round_note}Judge against the checklist and the rules above; cite file:line evidence; a
`pass` with unfixed blockers is a false green — verdict `block` instead.{plan_note}"""


def _review_round(root: Path, work: set[str], plan_review: bool,
                  head: str | None = None) -> tuple[int | None, bool]:
    """(the round this bundle's report belongs to, whether it is another lens) — the
    same round the Codex handoff attests (`attest.blocked_round_at`) when a blocking
    review already sits on this head, else the next count (`attest.round_problems`).
    None when there is no work, or its ids count differently (a plan review's ids
    count apart, literally): the report then carries no `round:` header rather than
    a guessed one."""
    if not work:
        return None, False
    import argparse  # noqa: PLC0415
    import attest  # noqa: PLC0415 — the round counter; it imports check_review
    journal = root / _review_gate.JOURNAL_DIR
    rounds: set[int] = set()
    lens = False
    for w in work:
        args = argparse.Namespace(work=w + ("-plan" if plan_review else ""), round_=None)
        blocked = attest.blocked_round_at(root, args, head) if head is not None else None
        if blocked is not None:
            lens = True
        rounds.add(blocked if blocked is not None else attest.round_problems(args, root, journal)[0])
    return (rounds.pop() if len(rounds) == 1 else None), lens

def _section_map(root: Path, ref: str | None) -> tuple[dict | None, str]:
    """(the project's section map, problem) — read at the base, like every rule a
    branch must not lift for itself. None without a file: every section applies."""
    if ref is None:
        return None, ""
    raw = _review_gate._git_bytes(root, "show", f"{ref}:{REVIEW_SECTIONS}")
    if raw is None:
        return None, ""
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        return None, f"{REVIEW_SECTIONS} is not valid JSON ({exc})"
    classes, sections = (data.get("classes"), data.get("sections")) if isinstance(data, dict) else (None, None)
    if not (isinstance(classes, dict) and all(isinstance(g, list) and g and all(isinstance(x, str) for x in g)
                                              for g in classes.values())):
        return None, f"{REVIEW_SECTIONS}: classes must map a name to a list of path globs"
    if not (isinstance(sections, dict) and all(isinstance(c, list) and c and set(c) <= set(classes)
                                               for c in sections.values())):
        return None, f"{REVIEW_SECTIONS}: sections must map a heading to a list of known class names"
    return {"classes": classes, "sections": sections}, ""


def _scoped_checklist(text: str, paths: list[str] | None, cfg: dict | None) -> tuple[str, str]:
    """(the checklist with only the sections the diff's path classes reach, the note
    naming what was left out). Fail closed: no map, no path list, or a path no class
    knows keeps every section — leaving out what a diff may touch is a silent gap."""
    if cfg is None or not paths:  # no paths: nothing tells which sections the diff reaches
        return text, ""
    unknown = [p for p in paths if not any(path_matches(g, p) for globs in cfg["classes"].values() for g in globs)]
    if unknown:
        return text, f"*(every section kept: {_shown(unknown[0])} is in no path class of {REVIEW_SECTIONS})*\n"
    touched = {name for name, globs in cfg["classes"].items() if any(path_matches(g, p) for g in globs for p in paths)}
    parts = re.split(r"(?m)^(?=## )", text)
    heads = [part.splitlines()[0][3:].strip() for part in parts[1:]]
    for key in cfg["sections"]:
        if sum(h.startswith(key) for h in heads) != 1:
            return text, (f"*(every section kept: `{key}` in {REVIEW_SECTIONS} names no single checklist "
                          f"heading)*\n")
    kept, omitted = [parts[0]], []
    for part, head in zip(parts[1:], heads):
        key = next((k for k in cfg["sections"] if head.startswith(k)), None)
        if key is None or set(cfg["sections"][key]) & touched:
            kept.append(part)
        else:
            omitted.append(head)
    note = (f"*(omitted for this diff — none of their path classes is touched, {REVIEW_SECTIONS}: "
            f"{'; '.join(omitted)})*\n") if omitted else ""
    return "".join(kept), note


_PLAN_FULL_SECTIONS = (
    "Does the declared tier hold?",
    "Decisions",
    "Product frame",
    "Specification quality",
)
_PLAN_BULLET_START = ("- In a plan review:", "- A plan that ")


def _plan_review_checklist(text: str) -> tuple[str, str]:
    """(plan-review subset of `review-checklist.md`, note naming omitted sections).
    Keeps (1) the intro before the first `## `, (2) full plan-review sections
    (`Does the declared tier hold?`, `Decisions`, `Product frame`, `Specification quality`),
    and (3) from every other section its `**Plan decides:**` paragraphs and
    `- In a plan review:` / `- A plan that ` bullets. Fail closed: if no
    `**Plan decides:**` block exists in `text`, returns the full checklist unchanged."""
    parts = re.split(r"(?m)^(?=## )", text)
    if len(parts) <= 1 or "**Plan decides:**" not in text:
        return text, ""
    kept, omitted = [parts[0]], []
    for part in parts[1:]:
        lines = part.splitlines()
        head_line = lines[0]
        head = head_line[3:].strip()
        if any(head.startswith(prefix) for prefix in _PLAN_FULL_SECTIONS):
            kept.append(part)
            continue
        blocks: list[str] = []
        i = 1
        while i < len(lines):
            ln = lines[i]
            if ln.startswith("**Plan decides:**"):
                chunk = [ln]
                i += 1
                while i < len(lines) and lines[i].strip():
                    chunk.append(lines[i])
                    i += 1
                blocks.append("\n".join(chunk))
            elif ln.startswith(_PLAN_BULLET_START):
                chunk = [ln]
                i += 1
                while i < len(lines) and lines[i].strip() and not lines[i].startswith("- "):
                    chunk.append(lines[i])
                    i += 1
                blocks.append("\n".join(chunk))
            else:
                i += 1
        if blocks:
            kept.append(head_line + "\n\n" + "\n\n".join(blocks) + "\n\n")
        else:
            omitted.append(head)
    note = (f"*(plan-review checklist: kept `Plan decides` criteria, plan-review rules and full "
            f"plan sections; omitted code-only sections: {'; '.join(omitted)})*\n") if omitted else ""
    return "".join(kept), note


def _strip_added_bundled_hunks(diff: str, omit_paths: set[str]) -> tuple[str, set[str]]:
    """Drop unified diff chunks strictly for newly added (`--- /dev/null`) files whose
    path is in `omit_paths` (bundled verbatim above and byte-identical to HEAD:<path>).
    Returns `(rendered_diff, actually_omitted)` so `Files in this diff` only annotates
    paths whose hunks were actually dropped (never contradicts quoted non-ASCII diffs)."""
    if not omit_paths:
        return diff, set()
    chunks = re.split(r"(?m)^(?=diff --git )", diff)
    kept: list[str] = []
    omitted: set[str] = set()
    for chunk in chunks:
        if not chunk:
            continue
        if not chunk.startswith("diff --git "):
            kept.append(chunk)
            continue
        b_path = None
        is_new = False
        for ln in chunk.splitlines()[:12]:
            if ln == "--- /dev/null":
                is_new = True
            elif ln.startswith("+++ b/"):
                b_path = ln[6:]
                break
        if is_new and b_path and b_path in omit_paths:
            omitted.add(b_path)
            continue
        kept.append(chunk)
    return "".join(kept), omitted


def _round_cap_warning(root: Path, work: set[str], plan_review: bool) -> str | None:
    """(#449 P1.4) Warn in the bundle header when a work has reached `ROUND_CAP` (3)
    distinct blocking rounds without a cap-bound owner decision."""
    if not work:
        return None
    if plan_review:
        try:
            head = _review_gate._commit_id(root, "HEAD")
            for name in sorted(work):
                if _review_gate.committed_plan_caps(root, head, work=f"{name}-plan"):
                    return "**ROUND-CAP WARNING:** plan review capped — build after committing the revised plan.\n"
        except _review_gate.GitReadError:
            pass
        return None
    journal_texts = _review_gate.record_texts(root, ("journal",)) or []
    if not journal_texts:
        return None
    all_texts = [t for _rel, t in (_review_gate.record_texts(root) or [])]
    seen_groups: set[frozenset] = set()
    for w in sorted(work):
        effective = w
        cap_ids = _review_gate.round_work_ids(root, w)
        round_keys = {_review_gate.work_key(i) for i in cap_ids}
        group = frozenset(round_keys)
        if group in seen_groups:
            continue
        seen_groups.add(group)
        blocks = sorted({int(f["round"]) for _rel, t in journal_texts
                         for _ln, f in _review_gate.parse_review_lines(t)[0]
                         if f["verdict"] == "block" and _review_gate.work_key(f["work"]) in round_keys})
        if len(blocks) >= _review_gate.ROUND_CAP and not _review_gate.has_cap_owner_decision(all_texts, cap_ids):
            return (f"**ROUND-CAP WARNING:** work `{effective}` has {len(blocks)} blocking "
                    f"round(s) ({', '.join(map(str, blocks))}, cap={_review_gate.ROUND_CAP}) "
                    f"without a cap-bound owner decision — `attest.py` will refuse the next "
                    f"round until `DECISION <YYYY-MM-DD> owner: round-cap work={effective} …` "
                    f"is recorded in the plan or journal (or attested with `--exception`).\n")
    return None


def _fix_round_record_warning(root: Path, resolved: str | None, work: set[str],
                              tier: int | None) -> str | None:
    """(P1.7 D1) Early warning on Tier 2+ `--since` code bundles: delegates to
    `attest_evidence.fix_round_record_problems` (one owner for `replan`/`class-test`
    and their `skipped` lines)."""
    if tier is None or tier < 2 or not work:
        return None
    import attest_evidence  # noqa: PLC0415
    fork = _fork(root, resolved) if resolved else None
    head = (_git(root, "rev-parse", "HEAD") or "").strip() or None
    problems: list[str] = []
    seen_groups: set[frozenset] = set()
    for w in sorted(work):
        exp = _review_gate.expand_work(root, {w}, ref=head)[0]
        group = frozenset(_review_gate.work_key(i) for i in exp)
        if group in seen_groups:
            continue
        seen_groups.add(group)
        for p in attest_evidence.fix_round_record_problems(
                root, work=w, ids=exp, tier=tier, base=fork, head=head):
            if p not in problems:
                problems.append(p)
    if not problems:
        return None
    bullets = "\n".join(f"- {p}" for p in problems)
    return (f"**MISSING RECORD WARNING:** fix-round evidence owed before attesting pass "
            f"(pass `--strict-records` to fail the bundle build on these):\n{bullets}\n")


HOLD_MARKS = ("**FIX-CHECK HOLD:**", "**AC-BASE HOLD:**", "**PLAN-FACTS HOLD:**")


def _quality_section(name: str, hold: bool, findings: list[str], armed: bool | None = None) -> str:
    """`hold`: the armed check holds on these; else a note (`armed` False: in shadow)."""
    head = (f"**{name} HOLD:**" if hold else f"**{name} NOTE (shadow):**" if not (armed or hold)
            else f"**{name}:**")
    return head + "\n" + "\n".join(f"- {f}" for f in findings) + "\n"


def _plan_quality(root: Path, resolved: str | None, plan_texts: dict[Path, str], work: set[str],
                  plan_review: bool) -> list[str]:
    """U8 at review admission, each section only when it has something to say: the fix
    against its standing block (`fix_check.py`, plan and code rounds alike), the
    acceptance tests against the base (`ac_base.py`: declarations at plan admission, a
    measure at code admission), the plan's facts at plan admission, and the consumers a
    plan declares (`consumers.py`, evidence only). Shadow unless armed (`plan_quality.*`)."""
    import ac_base  # noqa: PLC0415
    import check_plan_structure as cps  # noqa: PLC0415
    import consumers  # noqa: PLC0415
    import fix_check  # noqa: PLC0415
    out: list[str] = []
    plans = {_rel(root, p): t for p, t in plan_texts.items()
             if t and not p.name.startswith(_review_gate.DESIGN_DOC_PREFIX)}

    def fix() -> None:
        block = fix_check.standing_block(root, work, plan=plan_review)
        if block is None:
            return
        match = _review_gate.blocking_report(root, tip="HEAD", block=block, plan=plan_review)
        armed, result, _why = fix_check.gate(root, block, block_report=match[1] if match else None)
        if result.findings:
            out.append(_quality_section("FIX-CHECK", armed, result.findings))
        if result.signals:
            out.append("**FIX-CHECK SIGNALS:**\n" + "\n".join(f"- {x}" for x in result.signals) + "\n")

    def acb() -> None:
        # shadow, plan review and code review alike: the declarations only. The measure runs
        # tests and takes time — only an armed check may spend it.
        armed, note = cps.check_armed(root, "ac_base")
        if note:
            out.append(f"**PLAN-QUALITY POLICY:** {note}\n")
        if plan_review or not armed:
            found = [f for rel, t in plans.items()
                     for f in ac_base.admission_findings(rel, ac_base.scoped(root, rel, "HEAD", t), require=armed)]
            if found:
                out.append(_quality_section("AC-BASE", armed, found))
            return
        results = {rel: (ac_base.measure(root, t, base=resolved, rel=rel) if resolved else
                         [ac_base.Result("?", ac_base.UNKNOWN, "the comparison ref cannot be resolved")])
                   for rel, t in plans.items()}
        listed = [f"{rel}: {line}" for rel, rs in results.items() for line in ac_base.lines(rs)]
        if listed:
            out.append(_quality_section(
                "AC-BASE", any(ac_base.holds(rs) for rs in results.values()), listed, armed))

    def facts() -> None:
        fork = _fork(root, resolved) if resolved else None
        armed = cps.check_armed(root, "plan_facts")[0]
        for rel, t in plans.items():
            got = cps.plan_facts(root, rel, t, admission=fork)
            if got.findings:
                out.append(_quality_section("PLAN-FACTS", armed, got.findings))
            out.append(f"**PLAN-FACTS** ({rel}): anchors {got.verdict}"
                       + "".join(f"\n- {x}" for x in got.signals) + "\n")

    def users() -> None:
        fork = _fork(root, resolved) if resolved else None  # the review's own range, not main's tip
        for rel, t in plans.items():
            ev = consumers.evidence(root, t, base=fork)
            if consumers.block(t) is not None or any(line.startswith("advisory:") for line in ev):
                out.append(f"**CONSUMERS** ({rel}, `consumers.py`, evidence only):\n"
                           + "\n".join(f"- {line}" for line in ev) + "\n")

    checks = [("FIX-CHECK", "fix_check", fix)]
    checks += [("AC-BASE", "ac_base", acb)] if plans else []
    checks += [("PLAN-FACTS", "plan_facts", facts)] if plan_review and plans else []
    checks += [("CONSUMERS", None, users)]
    for name, key, run in checks:
        try:
            run()
        except Exception as exc:  # noqa: BLE001 — a check that cannot run is visible; it holds only armed
            why = f"{name.lower()} could not run ({type(exc).__name__}: {str(exc)[:120]})"
            armed = bool(key) and cps.check_armed(root, key)[0]
            out.append(_quality_section(name, armed, [why]) if key else f"**{name}:** {why}\n")
    return out


def _refute_rows(root: Path, ref: str | None) -> tuple[list[dict], str]:
    """(the required-records table's refute rows, problem) — read at the base attest
    reads (#282), so the warning names the duty attest enforces, not a second copy of
    it. Unreadable: the template's rows, said so."""
    import attest_evidence  # noqa: PLC0415 — the policy reader; it imports check_review
    import required_records  # noqa: PLC0415
    rules, problem = attest_evidence.review_policy(root, ref or "HEAD")
    if problem:
        rules = attest_evidence.DEFAULTS
    return [r for r in required_records.table(rules) if r["kind"] == "refute"], problem


def _refute_owed(rows: list[dict], tier: int | None, gate_code: bool | None) -> bool | None:
    """Does one plan owe a refute by `rows`? None: a fact a row needs is unknown —
    `required_records.owed` decides, every row and every fact alike."""
    import required_records  # noqa: PLC0415
    owed, undecided = required_records.owed(rows, {"tier_from": tier or 0, "gate_code": gate_code},
                                            set(), set())
    return True if owed else (None if undecided else False)


# the round-1 order and the judgment rule (blocker rubric, the strongest contrary evidence)
# have one source each: docs/process/rules/, read by process_rules
# from this checkout. A bundle-only plan bundle carries the plan brief, never the code attack;
# the supervised one carries the previous release's Tier 2 attack.
PLAN_BRIEF = 'Attack the plan with the plan brief of `docs/process/refute.md` ("Refuting a plan").'


def _judgment(supervised: bool) -> str:
    """The judgment rule as one paragraph. The supervised (Codex, Antigravity) bundle carries
    the previous release's input exactly (owner decision, "Supervised input = previous
    release"): the rule's first paragraph, without its closing paragraph C ("Weigh each
    blocker against the strongest contrary evidence …"); bundle-only routes keep C. The rule
    file itself is unchanged — the other adapters still read C from it."""
    text = _rules.rule("review-judgment")
    return " ".join((text.split("\n\n", 1)[0] if supervised else text).split())
DELTA_ROUND_RULE = ("Judge the fix diff and the open findings, and re-check the fixed failure "
                    "class everywhere it can recur, not only at the fixed spot. If the fix "
                    "changed a contract, the architecture or the risk scope, say so and ask "
                    "for a full bundle instead of judging the delta.")


# above this a review stops being one review: downstream, the works that ran
# five to seven rounds were 3,000–5,500 changed lines or a batch of issues
REVIEW_MAX_FILES = int(os.environ.get("PROCESS_REVIEW_MAX_FILES", "30"))
REVIEW_MAX_LINES = int(os.environ.get("PROCESS_REVIEW_MAX_LINES", "1500"))
# what a size leaves out has one owner, the review gate (v2.94 E3): bookkeeping and lock
# files here; tests and changelogs too for a fix pass and the journal's SIZE line
SIZE_IGNORED = _review_gate.SIZE_IGNORED
_is_test_path, _fix_pass_counted = _review_gate._is_test_path, _review_gate._fix_pass_counted
_numstat = _review_gate._numstat


# gate code as `docs/process/refute.md` defines it — the review gate owns the paths
GATE_PATHS, GATE_FILES = _review_gate.GATE_PATHS, _review_gate.GATE_FILES
# a real REFUTE line — the review gate owns its shape (`check_review.REFUTE_LINE`)
REFUTE_LINE = _review_gate.REFUTE_LINE
# Known limit: an item nested four spaces deep reads as a code block and does
# not count (a false warning, never a silent pass). Fenced blocks and HTML
# comments are removed first, as check_review.readable renders them (its
# known limits apply here too).


NESTED_ANCHORS = ("CLAUDE.md", "AGENTS.md")


def _nested_anchors(root: Path, base_ref: str | None) -> list[tuple[str, str]]:
    """(path, text) of the anchors in the top-level folders the diff touches —
    a monorepo keeps its stack rules there, and a reviewer without tools sees
    only the bundle (#253). Nothing without a base or a list git can give:
    the bundle then stays as it was."""
    if base_ref is None:
        return []
    out = _git(root, "diff", "--name-only", "--no-renames", "-z", f"{base_ref}...HEAD")
    if out is None:
        return []
    tops = sorted({n.split("/", 1)[0] for n in out.split("\0") if "/" in n})
    found = []
    for top in tops:
        for name in NESTED_ANCHORS:
            rel = f"{top}/{name}"
            # a link out of the repository is no anchor of it (refute v2.75 r3)
            if not (root / rel).resolve().is_relative_to(root.resolve()):
                continue
            text = _read(root, rel)
            if text:
                found.append((rel, text))
    return found


def _gate_files(root: Path, base_ref: str) -> list[str] | None:
    """Gate code the branch changes (`docs/process/refute.md`) — None when git
    cannot tell. `--no-renames`: a gate file moved out of the gate paths is a
    deletion there, not a silent new name elsewhere; `-z`: non-ASCII names
    arrive unquoted."""
    out = _git(root, "diff", "--name-only", "--no-renames", "-z", f"{base_ref}...HEAD")
    if out is None:
        return None
    return sorted(n for n in out.split("\0")
                  if n and _review_gate.is_gate_path(n))


def _parcel_summary(root: Path, base_ref: str) -> str:
    """List logical parcels (from testing.local.json `parcels`) touched by this branch,
    plus a non-blocking split advisory when more than two parcels are touched."""
    try:
        import testing_config  # noqa: PLC0415
        cfg = testing_config.load(root)
    except Exception:
        return ""
    if not cfg:
        return ""
    parcels = cfg.get("parcels") or {}
    if not parcels:
        return ""
    out = _git(root, "diff", "--name-only", "--no-renames", "-z", f"{base_ref}...HEAD")
    if out is None:
        return ""
    changed = [n for n in out.split("\0") if n]
    touched = sorted(
        name for name, globs in parcels.items()
        if any(path_matches(g, path) for path in changed for g in globs)
    )
    if not touched:
        return ""
    line = f"Parcels touched ({len(touched)}): {', '.join(touched)}."
    if len(touched) > 2:
        line += (" **PARCEL SPLIT ADVISORY:** this branch touches more than 2 parcels — "
                 "consider splitting by parcel (or peeling risk-bearing code into its own small "
                 "parcel; see `docs/process/risk-tiers.md`) to keep the tier and review rounds low.")
    return line + "\n"


def _refute_entries(text: str) -> set[tuple[str, int, str]]:
    """(work, round, what was found — whitespace-normalized) of the REFUTE
    lines a reader sees: outside fenced blocks and HTML comments — an example
    quoted from the brief does not count; an unchecked `- [ ]` item is a
    to-do, not a record."""
    return {(m.group("work"), int(m.group("round")), " ".join(m.group("text").split()))
            for m in REFUTE_LINE.finditer(_review_gate.readable(text or ""))}


def _plan_ids(rel: str, text: str) -> set[str]:
    return _review_gate._plan_work_ids(_review_gate.plan_stem(rel), text, include_dedated=True)


def _plans_at(root: Path, ref: str) -> dict[str, str] | None:
    """Every plan at `ref` — active, archived and Spec Kit, as check_review
    lists them (path -> text). None when git cannot tell."""
    texts = _review_gate.record_texts(
        root, (*_review_gate.PLAN_KINDS, "plan-archive"), ref=ref)
    return None if texts is None else dict(texts)


def _unrefuted(root: Path, plans: dict[Path, str], before: dict[str, str] | None = None) -> list[str]:
    """Plans without a REFUTE line of their OWN work — a line of one stacked
    plan does not cover another (downstream review).

    With `before` (every plan at the delta's start, archived ones included),
    the plan needs a NEW record of its own work. A record is old when
      - the plan's own path at the start already had that round for one of
        the plan's CURRENT work ids (a reformatted or edited old line; a line
        that only starts to count because the plan gained an id), or
      - a plan at the start carried the same record — same round, same text
        after the colon (whitespace aside) — for this plan's work, or in a
        plan that is gone from its path since (moved, archived or merged,
        its id maybe changed along). A plan still in place keeps its lines:
        another work's identical line is not this plan's (refutation).
    No similarity score decides it (git's rename detection flipped with the
    edit size, downstream refute), and a second plan of one issue neither
    lends nor takes a round: its own new line differs in what it found.
    Known limit: an old line whose text is edited AND that moved to another
    path reads as new."""
    missing: list[str] = []
    earlier = {old: _refute_entries(t) for old, t in (before or {}).items()}
    for plan, text in plans.items():
        rel = _rel(root, plan)
        ids = _plan_ids(rel, text)
        records = {(r, t) for w, r, t in _refute_entries(text) if w in ids}
        if before is not None:
            old_rounds = {r for w, r, _t in earlier.get(rel, ()) if w in ids}
            # a line of this work anywhere; any line of a plan that is gone
            # from its path since (moved, archived, merged — its id may have
            # changed along); a plan still in place keeps its lines to itself
            pool = {(r, t) for old, entries in earlier.items() for w, r, t in entries
                    if w in ids or not (root / old).exists()}
            records = {(r, t) for r, t in records if r not in old_rounds and (r, t) not in pool}
        if not records:
            missing.append(_label(root, plan))
    return missing


def _to_rate(root: Path, plans: dict[Path, str], missing: list[str], since: str | None) -> dict[str, str]:
    """{plan label: its refuter report} for the plans in `missing` whose separate refuter
    report is committed and not yet counted (T5, AC-10): the refute ran, and its record waits
    for the reviewer's ratings (`refute_rated.py`) — no warning that it did not run. A report
    a REFUTE line already names, or (on a delta) one the delta's start already had, is old."""
    import refute_rated  # noqa: PLC0415
    out: dict[str, str] = {}
    def rateable(rel: str) -> bool:  # a refuter report in its grammar, not any file of that name
        body = _git(root, "show", f"HEAD:{rel}")
        return body is not None and not refute_rated.parse(body)[2]
    for plan, text in plans.items():
        label = _label(root, plan)
        if label not in missing:
            continue
        # bound to this one plan by the work resolver: sibling plans sharing an issue share no report
        fresh = [rel for _r, rel in refute_rated.plan_reports(root, "HEAD", _rel(root, plan))
                 if f"`{rel}`" not in text and not (since and _git(root, "cat-file", "-e", f"{since}:{rel}") is not None)
                 and rateable(rel)]
        if fresh:
            out[label] = fresh[-1]
    return out


def _bound_to_rate(root: Path, work_rel: str | None, base_ref: str | None, missing: list[str]) -> dict[str, str]:
    """The supervised bundle's {plan label: refuter report} — the controller's own binding
    decision (`refute_rated.bind` on the work's plan, this HEAD and its fork point, as
    `_dispatch_codex.prepare_review` binds it): `REFUTE TO RATE` exactly when the trusted
    prompt asks for ratings. A stale, foreign or all-HELD report rates nothing, and the plan
    keeps the previous release's `REFUTE WARNING`."""
    import refute_rated  # noqa: PLC0415
    label = _label(root, root / work_rel) if work_rel else None
    if label is None or label not in missing:
        return {}
    base = (_fork(root, base_ref) or "").strip() or None if base_ref else None
    bound = refute_rated.bind(root, "HEAD", work_rel, base)
    return {label: bound["path"]} if refute_rated.to_rate(bound) else {}


def _rate_note(to_rate: dict[str, str]) -> str:
    named = ", ".join(f"`{rel}` ({label})" for label, rel in list(to_rate.items())[:3])
    return (f"**REFUTE TO RATE:** {named} — rate each CONFIRMED scenario of the separate refuter's report "
            '(`refute.md`, "What happens with the findings").\n')


def _tier_warning(by_tier: list[str], tiers: dict[str, int | None]) -> str:
    named = ", ".join(f"{label} (tier: {tiers[label]})" for label in by_tier[:3])
    return (f"**REFUTE WARNING:** {named}{' …' if len(by_tier) > 3 else ''} carries no "
            "`REFUTE work=<its id> round=<r>: …` line — from Tier 3 on, a fresh agent attacks "
            "the change before its first review round "
            "(`docs/process/refute.md`). Say in the verdict that it was not.\n")


def _shown(path: str) -> str:
    """A path as a Markdown line can carry it: a control character (a newline
    in a file name) is escaped, so the bullet stays one line."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)


def review_size(root: Path, base_ref: str) -> tuple[int, int]:
    """(files, changed lines) of the whole branch — process bookkeeping,
    lock files and binaries left out."""
    out = _review_gate._git_bytes(root, "diff", "--numstat", "-z", f"{base_ref}...HEAD") or b""
    kept = [changed for path, changed in _numstat(out) if not SIZE_IGNORED.search(path)]
    return len(kept), sum(kept)


# above this a fix pass is no longer one fix: downstream, passes above 300 production
# lines were followed by a fix-induced blocker in 67–100 % of next rounds (n=13); by
# findings, six to nine in 46 % of rounds, ten or more in 86 %
FIX_PASS_MAX_LINES = 300


def fix_pass_size(root: Path, since: str, head: str) -> int | None:
    """Changed lines of the delta the bundle shows — `check_review.delta_commands`:
    own first-parent commits and merge resolutions, never what a merge of main
    brings — counted per `--numstat` outside `_fix_pass_counted`'s exclusions, with
    renames detected, so a pure move counts its edits, not twice its size. None when
    git cannot tell. Known limits: a test folder without a test segment (Xcode's
    `FooTests/`) counts as product; a conflict resolution that keeps one side shows
    in its remerge diff (a high count, never a hidden one — the warning only advises)."""
    commands = _review_gate.delta_commands(root, since, head, names=True)
    if commands is None:
        return None
    counted = {"--name-status": "--numstat", "--no-renames": "--find-renames"}
    lines = 0
    for command in commands:
        out = _review_gate._git_bytes(root, *(counted.get(a, a) for a in command))
        if out is None:
            return None
        lines += sum(changed for path, changed in _numstat(out) if _fix_pass_counted(path))
    return lines


def _fix_pass_warning(root: Path, since: str) -> str:
    """The FIX-PASS WARNING of a delta round above FIX_PASS_MAX_LINES — advisory,
    never a refusal; a size git cannot count is said, not read as small."""
    sha = (_git(root, "rev-parse", "--verify", "--quiet", f"{since}^{{commit}}") or "").strip()
    head = (_git(root, "rev-parse", "HEAD") or "").strip()
    lines = fix_pass_size(root, sha, head) if sha and head else None
    if lines is None:
        return "*(FIX-PASS check unavailable: git could not count the delta's changed lines)*\n"
    if lines <= FIX_PASS_MAX_LINES:
        return ""
    return (f"**FIX-PASS WARNING:** this fix pass changes {lines} lines outside tests and bookkeeping "
            f"(limit {FIX_PASS_MAX_LINES}). Downstream, passes above {FIX_PASS_MAX_LINES} lines were "
            "followed by a fix-induced blocker in two of three next rounds or more; by findings, "
            "six to nine findings in about half, ten or more in most. Attack "
            "the sibling paths of every change: each caller of a changed function, each other writer "
            "of a changed state, each window the fix opens — not only the reported spot.\n")


def _bundled_work(root: Path, plan_filter: str | None, plan_texts: dict[Path, str]) -> set[str]:
    """The work ids of the bundled plans (`--plan`'s slug when none is bundled) —
    what this bundle hands `check_review.expand_work`, the owner of the rest."""
    ids = {i for p, t in plan_texts.items() if t for i in _plan_ids(_rel(root, p), t)}
    return ids or ({_DATED.sub("", plan_filter)} if plan_filter else set())


def _delta_files(root: Path, since: str) -> list[str] | None:
    sha = _git(root, "rev-parse", "--verify", "--quiet", f"{since}^{{commit}}")
    head = _git(root, "rev-parse", "HEAD")
    if not sha or not head:
        return None
    entries = _review_gate.name_status(
        _review_gate.delta_diff(root, sha.strip(), head.strip(), names=True))
    return None if entries is None else list(dict.fromkeys(path for _l, _s, path in entries))


# words of state-machine and event-driven work: a plan using two or more of
# them without a `## Transitions` table likely lacks one (design-template.md);
# a project adds its own with `transitions-vocabulary: a, b` in LOCAL_CHECKLIST
TRANSITION_VOCABULARY = ("state", "event", "transition", "replay", "projection",
                         "append", "expire", "revoke")
_LOCAL_VOCABULARY = re.compile(r"^\s*transitions-vocabulary\s*:(.*)$", re.MULTILINE | re.IGNORECASE)
_VOCABULARY_WORD = re.compile(r"[a-z][\w-]*")


def _transition_vocabulary(local: str | None) -> tuple[str, ...]:
    """The built-in words plus the project's (`transitions-vocabulary:` lines
    of LOCAL_CHECKLIST); a token that is no plain word is ignored."""
    extra = [w for m in _LOCAL_VOCABULARY.finditer(local or "")
             for w in (t.strip().lower() for t in m.group(1).split(","))
             if _VOCABULARY_WORD.fullmatch(w)]
    return tuple(dict.fromkeys([*TRANSITION_VOCABULARY, *extra]))


def _transitions_note(text: str, vocabulary: tuple[str, ...]) -> str | None:
    """Advisory: a plan that speaks of states and events (two or more distinct
    vocabulary words outside fenced blocks) but has no `## Transitions` table."""
    body = _review_gate._unfenced(text)
    if _review_gate.TRANSITIONS_HEADING.search(text):  # the review gate owns the heading rule
        return None
    hits = [w for w in vocabulary if re.search(rf"\b{re.escape(w)}\b", body, re.IGNORECASE)]
    if len(hits) < 2:
        return None
    return (f"*(note: transitions table likely missing — the plan speaks of {', '.join(hits)} "
            "but has no `## Transitions` section; design-template.md asks for state × event → result)*\n")


_PROSE = (".md", ".rst", ".txt")
_CONFIG = (".json", ".yaml", ".yml", ".toml", ".lock", ".ini", ".cfg", ".env")


def _is_code_path(rel: str) -> bool:
    """Code a fix may change: not bookkeeping, prose, docs, config or a test."""
    name = rel.rsplit("/", 1)[-1].lower()
    return not (rel.startswith(_review_gate.BOOKKEEPING) or rel.startswith("docs/")
                or name.endswith(_PROSE) or name.endswith(_CONFIG) or _is_test_path(rel))


def _regression_pin_note(touches: list[str]) -> str | None:
    """A fix round that changes code but no test leaves its findings unpinned
    (testing.md, regression pins) — advisory, never a refusal."""
    code = [p for p in touches if _is_code_path(p)]
    if not code or any(_is_test_path(p) for p in touches):
        return None
    return (f"*(note: regression pin missing for the fixed findings (testing.md): "
            f"{len(code)} code file(s) changed, no test file)*\n")


def build(root: Path, base: str | None, plan_filter: str | None = None,
          since: str | None = None, plans: list[Path] | None = None,
          declared_tier: int | None = None, plan_review: bool = False, *, work: str | None = None) -> str:
    text, _ = _build(root, base, plan_filter, since, plans, declared_tier, plan_review, work=work)
    return text


class FormContractError(ValueError):
    """The armed form gate refused a marked plan before bundle publication."""


def _check_plan_forms(root: Path, plan_texts: dict[Path, str], *, plan_review: bool) -> None:
    from attest_evidence import _repo_file, form_encoding_ok
    from form import contract_findings, form_observation, observe_reality, required_marker
    from gate_modes_core import form_mode

    def read(rel: str) -> str | None:
        checked, data, _ = _repo_file(root, Path(rel), may_be_missing=True)
        if checked is None or data is None:
            return None
        text = data.decode("utf-8", errors="replace")
        return text if form_encoding_ok(text) else None

    mode, problems = form_mode(root)
    for problem in problems:
        print(f"make_review_bundle: {problem}", file=sys.stderr)
    head = (_git(root, "rev-parse", "--verify", "HEAD") or "").strip() or None
    refused = False
    for plan, raw in plan_texts.items():
        rel = _rel(root, plan)
        data = raw.encode("utf-8")
        slug = _review_gate.DATE_PREFIX.sub("", _review_gate.plan_stem(rel))
        work = f"{slug}-plan" if plan_review else slug
        observe_reality(root, rel, data, entry="bundle", work=work, head=head, mode=mode)
        findings = contract_findings(rel, data, read=read)
        if not findings:
            continue
        eligible = required_marker(rel, data)
        refused |= eligible and mode == "armed"
        for finding in findings:
            print(f"make_review_bundle: {finding}", file=sys.stderr)
        form_observation(root, entry="bundle", mode=mode, work=work, head=head,
                         eligible=eligible, findings=findings, rel=rel)
    if refused:
        raise FormContractError("form-strict refused the marked plan — apply the fixes and rebuild")


def _build(root: Path, base: str | None, plan_filter: str | None, since: str | None,
           plans: list[Path] | None, declared_tier: int | None, plan_review: bool, *,
           work: str | None, supervised: bool = False, held: list[str] | None = None) -> tuple[str, list[Path]]:
    """`supervised`: the Codex and Antigravity review's bundle — the previous release's, word for
    word (owner decision "Supervised input = previous release"): the judgment rule without C,
    the Tier 2 attack on code and plan alike, and the full report grammar of the previous
    release; the trusted prompt names only the answer's JSON fields."""
    out: list[str] = []
    add = out.append
    resolved = _resolve_base(root, base)
    if plans is None:
        plans = _plans_under_review(root, resolved, plan_filter)
    plan_texts = {plan: _read_plan(plan) for plan in plans}
    if plan_review or plan_filter is not None:
        _check_plan_forms(root, plan_texts, plan_review=plan_review)
    work_rel = None
    work_note = None
    state = None
    prior_work = None
    shared = []
    if work is not None:
        import attest_evidence

        state, rel, shared = attest_evidence.work_plan_scope(root, work, "HEAD")
        if state == "ok":
            work_rel = rel
            if root / rel not in plan_texts:
                raw = _review_gate._git_bytes(root, "show", f"HEAD:{rel}")
                if raw is not None:
                    plans = [*plans, root / rel]
                    plan_texts[root / rel] = raw.decode("utf-8", "replace")
        else:
            labels = ", ".join(_shown(path) for path in [rel, *shared] if path)
            work_note = (f"*(--work {_shown(work)}: {state} at HEAD"
                         + (f" ({labels})" if labels else "")
                         + f" — {_ui.MANUAL_REVIEW})*")
        if work_rel or (shared and not isinstance(_review_gate.work_key(work), tuple)
                        and all(set(_ui.plan_slugs(other)).isdisjoint(_ui.plan_slugs(rel)) for other in shared)):
            prior_work = rel
    plan_tier = _declared_tier([text for plan, text in plan_texts.items()
                                  if not plan.name.startswith(_review_gate.DESIGN_DOC_PREFIX)
                                  and not _review_gate.review_waived(text)])
    # a caller's --tier is a floor, never a discount: the higher one decides
    tier = plan_tier if declared_tier is None else max(plan_tier or 0, declared_tier)
    # the plans a refute is asked of by tier: not a design doc, not a plan
    # that waives its review — as the review gate judges both
    tiers = {_label(root, plan): _review_gate.plan_tier(text) for plan, text in plan_texts.items()
             if not plan.name.startswith(_review_gate.DESIGN_DOC_PREFIX) and not _review_gate.review_waived(text)}
    touches = _delta_files(root, since) if since else None

    add("# Review bundle — read-only\nform: required\n")
    add("You are an INDEPENDENT reviewer. This bundle is your complete input: "
        "do not consult the implementing agent's context, do not edit anything, "
        "and do not trust claims you can check in the diff. Your deliverable is "
        "a verdict plus findings in the exact grammar at the end. The edge cases to try are "
        "the classes of `docs/process/failure-catalog.md` the change touches.\n")
    if since:
        add("**Delta re-review.** The diff below is limited to changes since "
            f"`{since}`. Previous findings and the full branch file surface are "
            "included so fixes are judged in their original scope. " + DELTA_ROUND_RULE + "\n")
        add(_judgment(supervised) + "\n")
        add("Your verdict binds the whole branch (the `REVIEW_ARTIFACT` line): the delta is "
            "where to look, not the limit of what you vouch for.\n")
        add("DELTA_TOUCHES files=" + (",".join(_shown(p) for p in touches)
                                      if touches is not None else "(unknown)") + "\n")
        pin = _regression_pin_note(touches or [])
        if pin:
            add(pin)
        fix_pass = _fix_pass_warning(root, since)
        if fix_pass:
            add(fix_pass)
    else:  # one paragraph, as the previous release placed it; C closes it on bundle-only routes
        add(_rules.flat("review-first-round") + " " + _judgment(supervised) + "\n")
    add("Give every residual a stable label and backticked paths in the plan's Residuals list, "
        "REFUTE summary (residual <label>: <reason>), accepted FINDING title or DoD-deviation: line. "
        "Optional tags [production], [data] and [security] can be combined. See docs/process/risks.md "
        "for vocabulary and refute.md, What happens with the findings, for issue routing.\n")
    if plan_review and not supervised:  # supervised: the previous release's Tier 2 attack, plan or code
        add(PLAN_BRIEF + "\n")
    elif tier == 2:
        add(_rules.rule("review-refuter") + "\n")

    if resolved is not None:
        files, lines = review_size(root, resolved)
        if files > REVIEW_MAX_FILES or lines > REVIEW_MAX_LINES:
            add(f"**SIZE WARNING:** this branch changes {files} files / {lines} lines (limit "
                f"{REVIEW_MAX_FILES} / {REVIEW_MAX_LINES}, `PROCESS_REVIEW_MAX_FILES`/`_LINES`). "
                "Reviews this large ran five to seven rounds downstream. Split it before the "
                "first round if the plan allows; otherwise say so in the verdict and review "
                "it slice by slice.\n")
        if not plan_review:
            # the number attest records as this round's SIZE line (v2.94 E3): the same range
            size = _review_gate.review_lines(root, resolved, "HEAD")
            add(f"Review size: {size.lines} changed lines in {size.files} file(s), tests, bookkeeping, "
                "lock files and changelogs left out (the round's `SIZE` journal line).\n" if size else
                "*(review size unavailable: git could not count the branch's changed lines)*\n")
            parcel_line = _parcel_summary(root, resolved)
            if parcel_line:
                add(parcel_line)

    bundled = _bundled_work(root, plan_filter, plan_texts)
    round_work = {work} if prior_work else bundled
    cap_warn = _round_cap_warning(root, round_work, plan_review)
    if cap_warn:
        add(cap_warn)
    if since and not plan_review:
        rec_warn = _fix_round_record_warning(root, resolved, round_work, tier)
        if rec_warn:
            add(rec_warn)
    # admission runs for every bundle; the supervised input is the previous release's, word for
    # word, so there its sections go to `held` (an armed hold) or stderr (a note), not the text
    for section in _plan_quality(root, resolved, plan_texts, round_work, plan_review):
        if not supervised:
            add(section)
        elif held is not None and section.startswith(HOLD_MARKS):
            held.append(section)
        else:
            for ln in section.splitlines():
                print(f"make_review_bundle: {ln.replace('**', '')}", file=sys.stderr)

    if not plan_review:
        # read where attest reads it: at the fork point the REVIEW_ARTIFACT names, not main's tip
        refute_rows, rows_problem = _refute_rows(root, _fork(root, resolved) if resolved else None)
        if rows_problem:
            add(f"*(required-records table not read ({rows_problem}) — the template's refute rule "
                f"applies here)*\n")
        # a fix round owes a refute again only where a row names gate code: outside it, regression
        # tests and the delta review (downstream, a refute after every fix round turned each Tier 3
        # round into two)
        gate_rows = [r for r in refute_rows if "gate_code" in r["when"]]

        if resolved is None and not since and plan_texts:
            # no base, so no gate-code check — the tier needs no git (refutation:
            # the tier warning vanished silently without a base)
            missing = _unrefuted(root, plan_texts)
            to_rate = (_bound_to_rate(root, work_rel, None, missing) if supervised
                       else _to_rate(root, plan_texts, missing, None))
            if to_rate:
                add(_rate_note(to_rate))
                missing = [label for label in missing if label not in to_rate]
            owes = {label: _refute_owed(refute_rows, tiers.get(label), None) for label in missing}
            by_tier = [label for label in missing if owes[label]]
            if by_tier:
                add(_tier_warning(by_tier, tiers))
            elif any(v is None for v in owes.values()):
                add("*(REFUTE check unavailable: no base ref, so gate code cannot be detected — "
                    "if this change touches gate code, it needs a `REFUTE` line)*\n")
        if resolved is not None or since:
            # a delta re-review: the fix round's own gate code, refuted anew
            gate_files = _gate_files(root, since or resolved)
            before = _plans_at(root, since) if since else None
            if since and before is None:
                gate_files = None
            missing = _unrefuted(root, plan_texts, before) if plan_texts else ["(no plan under review)"]
            to_rate = (_bound_to_rate(root, work_rel, resolved, missing) if supervised
                       else _to_rate(root, plan_texts, missing, since) if plan_texts else {})
            if to_rate:
                add(_rate_note(to_rate))
                missing = [label for label in missing if label not in to_rate]
            gate_code = None if gate_files is None else bool(gate_files)
            by_gate = [label for label in missing if gate_code and _refute_owed(gate_rows, tiers.get(label), True)]
            by_tier = [] if since else [label for label in missing if label not in by_gate
                                        and _refute_owed(refute_rows, tiers.get(label), gate_code)]
            if gate_files is None:
                add("*(REFUTE check unavailable: git could not list the branch's files — a shallow clone "
                    "or no merge base; check by hand whether gate code changed)*\n")
            elif by_gate:
                add(f"**REFUTE WARNING:** this {'delta' if since else 'diff'} changes gate code "
                    f"({', '.join(gate_files[:3])}{', …' if len(gate_files) > 3 else ''}) and "
                    f"{', '.join(by_gate[:3])}{' …' if len(by_gate) > 3 else ''} carries no "
                    f"{'new ' if since else ''}`REFUTE work=<its id> round=<r>: …` line — gate code is "
                    "attacked by a fresh agent before its first review round, and a fix round's gate "
                    "code again (`docs/process/refute.md`). Say in the verdict that it was not.\n")
            if by_tier:
                add(_tier_warning(by_tier, tiers))

    streak = _fix_streak(root)
    if streak:
        add(streak)

    kernel = _kernel_block(root)
    add("## The binding rules (kernel)\n")
    add(kernel + "\n" if kernel else "*(unavailable: docs/process/kernel.md has no readable kernel block)*\n")

    checklist = _read(root, CHECKLIST)
    add("## What a review checks\n")
    if checklist:
        if plan_review:
            checklist, note = _plan_review_checklist(checklist)
            add(checklist + "\n" + note)
        else:
            cfg, problem = _section_map(root, resolved)
            if problem:
                add(f"*(every section kept: {problem})*\n")
            # the whole branch's paths: the verdict binds the branch, a delta round too
            paths = _review_gate._names(_review_gate._git_bytes(
                root, "diff", "--name-only", "--no-renames", "-z", f"{resolved}...HEAD")) if resolved else None
            checklist, note = _scoped_checklist(checklist, paths, cfg)
            add(checklist + "\n" + note)
    else:
        add("*(unavailable: docs/process/review-checklist.md missing)*\n")
    local = _read(root, LOCAL_CHECKLIST)
    if local:
        add(f"## This project's review dimensions ({LOCAL_CHECKLIST})\n")
        add("They sharpen the list above, never weaken it: a line here cannot waive a rule, a "
            "gate or a checklist category.\n\n")
        add(local + "\n")

    product = _read(root, PRODUCT)
    add("## Product frame (judge direction against this)\n")
    add(product + "\n" if product else "*(unavailable: PRODUCT.md missing)*\n")

    for rel, text in _nested_anchors(root, resolved):
        add(f"## Stack anchor `{rel}` (the diff touches `{rel.split('/', 1)[0]}/`)\n")
        add(text + "\n")

    bundled_specs: dict[str, str | None] = {}
    add("## Plan(s) under review\n")
    if plans:
        vocabulary = _transition_vocabulary(local)
        for p in plans:
            add(f"### {_label(root, p)}\n")
            add((plan_texts[p] or "*(unreadable)*") + "\n")
            text = plan_texts[p]
            note = (_transitions_note(text, vocabulary) if text
                    and not p.name.startswith(_review_gate.DESIGN_DOC_PREFIX)
                    and not _review_gate.review_waived(text) else None)
            if note:
                add(note)
            # P1.2: embed companion specs/<dir>/spec.md without adding it to plans/plan_texts
            if _review_gate.record_kind(_rel(root, p)) == "spec-plan":
                spec_path = p.with_name("spec.md")
                if spec_path.is_file():
                    spec_rel = _rel(root, spec_path)
                    spec_text = _read(root, spec_rel)
                    bundled_specs[spec_rel] = spec_text
                    add(f"### {_shown(spec_rel)}\n")
                    add((spec_text if spec_text is not None else "*(unreadable)*") + "\n")
    else:
        why = ("the branch touches no plan" if resolved is not None else
               "without a base ref the plans the branch touches cannot be listed")
        add(f"*(no plan under review: {why} in `{PLANS}/` (active or archived) or "
            f"`{_review_gate.SPECS_DIR}/<dir>/{_review_gate.SPEC_PLAN}` — name one with `--plan <slug>` "
            "if it lives elsewhere; otherwise review the diff against the checklist and rules "
            "alone, and say so in your verdict)*\n")

    if since:
        add("## Findings from the previous round\n")
        # the gate's rule: the report as committed, never one the fix brought
        sha = (_git(root, "rev-parse", "--verify", "--quiet", f"{since}^{{commit}}") or "").strip()
        head = (_git(root, "rev-parse", "HEAD") or "").strip()
        prior_ids = bundled
        if prior_work:
            prior_text = plan_texts.get(root / prior_work)
            if prior_text is None:
                raw = _review_gate._git_bytes(root, "show", f"{head}:{prior_work}")
                prior_text = raw.decode("utf-8", "replace") if raw is not None else ""
            prior_ids = _plan_ids(prior_work, prior_text)
        slugs, issues = _review_gate.expand_work(root, prior_ids, ref=head or None)[1]
        if prior_work and shared:
            issues = ()  # a numeric report cannot supply findings for either phase
        if state == "ambiguous" and not prior_work:
            slugs, issues = (), ()  # the selected report identity cannot be distinguished
        # #345: another plan of the same issue (a stacked phase) lends its slug to
        # expand_work's work, but its reports are not this plan's previous round
        own = set(_review_gate.work_keys(prior_ids)[0])
        if prior_work:
            own = set(_ui.plan_slugs(prior_work))
        siblings = tuple(s for s in slugs if own and s not in own)
        slugs = tuple(s for s in slugs if s not in siblings)
        found = (_review_gate.prior_report(root, slugs, issues, sha, head, siblings)
                 if sha and head else None)
        if found:
            add(f"### {_shown(found[0])}\n{found[1]}\n")
        else:
            named = ", ".join([*dict.fromkeys(s for s in slugs if s),
                               *(f"{repo or ''}#{n}" for repo, n in issues)]) or "no plan or issue"
            add(f"*(no review report for this work item ({named}) under {REVIEWS}; prior "
                f"findings unavailable — deliberately not another item's report)*\n")

    add("## Diff under review\n")
    artifact = None
    if resolved is None:
        add("*(unavailable: no usable base ref — pass --base explicitly; "
            "git may be absent or the repo unborn)*\n")
    else:
        if since and not (_git(root, "rev-parse", "--verify", "--quiet", f"{since}^{{commit}}") or "").strip():
            raise SystemExit(f"make_review_bundle: --since {since} names no commit in this clone")
        artifact = _review_artifact(root, resolved, since)
        if artifact is None and since:
            raise SystemExit("make_review_bundle: cannot read this delta — use a full bundle "
                             "for non-first-parent, feature merge or octopus histories")
        why = (_review_gate.full_round_base_problem(root, artifact.base, artifact.head)
               if artifact is not None else None)
        if why:
            # a bundle against another base reviews a slice as the whole (#160)
            raise SystemExit(f"make_review_bundle: bundle refused — {why}")
        if artifact is None:
            add(f"*(unavailable: `git diff {resolved}...HEAD` failed)*\n")
        else:
            add(f"REVIEW_ARTIFACT base={artifact.base} head={artifact.head}\n")
            diff = artifact.text
            if since:
                # the verdict binds the whole branch: its surface is always shown,
                # also when the delta is empty (refutation: an empty delta showed no
                # code at all and still vouched for the branch)
                stat = _git(root, "diff", "--stat", f"{resolved}...HEAD")
                if stat and stat.strip():
                    add("Full branch surface:\n```\n" + stat.rstrip() + "\n```\n")
            if not diff.strip():
                add(f"*(empty: nothing was committed since `{since}` — this round re-checks the "
                    f"branch above; build a full bundle to read its code)*\n" if since
                    else f"*(empty: HEAD adds nothing over {resolved})*\n")
            else:
                lines = diff.count("\n")
                label = (f"Delta: `{since}..HEAD`" if since else
                         f"Base: `{resolved}` resolved to `{artifact.base}` (three-dot: what the branch adds)")
                add(f"{label}. "
                    f"{lines} diff lines.\n")
                # the reviewer checks completeness against this list instead of
                # hunting `diff --git` lines (downstream: two reviewers spent a
                # full round on an artifact that lacked five files); -z through
                # the owner, so a name arrives unquoted
                entries = _review_gate.name_status(
                    _review_gate.delta_diff(root, artifact.since, artifact.head, names=True) if since
                    else _review_gate._git_bytes(root, "diff", "--name-status", "--no-renames", "-z", artifact.range_spec))
                if entries is not None:
                    entries = list(dict.fromkeys(entries))
                if entries is None:
                    raise SystemExit(f"make_review_bundle: git cannot list the files of "
                                     f"{artifact.range_spec} — repair the clone and build again")
                # P1.3: omit diff hunks strictly for newly added (`A`) bundled plans/specs
                # whose worktree bytes equal HEAD:<rel>, never under --since and never for `M`
                omit_paths: set[str] = set()
                if not since and entries:
                    bundled_rels = {_rel(root, p): p for p in plans if plan_texts[p] is not None}
                    for srel, stext in bundled_specs.items():
                        if stext is not None:
                            bundled_rels[srel] = root / srel
                    for letter, _source, path in entries:
                        if letter == "A" and path in bundled_rels:
                            head_bytes = _review_gate._git_bytes(root, "show", f"{artifact.head}:{path}")
                            try:
                                wt_bytes = bundled_rels[path].read_bytes()
                            except OSError:
                                wt_bytes = None
                            if head_bytes is not None and wt_bytes == head_bytes:
                                omit_paths.add(path)
                rendered_diff, omitted = _strip_added_bundled_hunks(diff, omit_paths) if omit_paths else (diff, set())
                if entries:
                    add(f"Files in this diff ({len(entries)}):\n" + _fenced(
                        "\n".join(f"{letter}\t{_shown(path)}" for letter, _source, path in entries)))
                if omitted:
                    shown_omitted = ", ".join(f"`{_shown(p)}`" for p in sorted(omitted))
                    add("*(new plan/spec file(s) already bundled in full above — duplicate diff hunks "
                        f"skipped: {shown_omitted})*\n")
                if artifact.binaries:
                    # a binary reads as `Binary files … differ`, without a size:
                    # the stat block names path and bytes, so the gap is not
                    # mistaken for completeness (P1.1: delta uses --stat=200 via check_review).
                    if since:
                        raw_stat = _review_gate.delta_diff(root, artifact.since, artifact.head, stat=True)
                        stat = None if raw_stat is None else raw_stat.decode("utf-8", errors="replace")
                    else:
                        stat = _git(root, "diff", "--stat=200", "--no-renames", artifact.range_spec)
                    add("*(binary files carry no content in this bundle — their encoded payload "
                        "is unreadable to you. Judge them by path, status and size:)*\n")
                    if stat and stat.strip():
                        add(_fenced(stat.rstrip()))
                    else:
                        add("*(binary stat unavailable)*\n")
                if lines > 4000:
                    truncated = "no text was truncated" if artifact.binaries else "nothing was truncated"
                    add(f"*(large diff — consider a per-area pass; {truncated})*\n")
                status = _git(root, "status", "--porcelain")
                if status and status.strip():
                    add("*(working tree dirty — uncommitted changes are NOT in this "
                        "diff; only committed work is under review)*\n")
                if omitted and not rendered_diff.strip():
                    add("*(all newly added plan/spec file(s) in this diff are bundled verbatim "
                        "above — diff hunks omitted)*\n")
                else:
                    add(_fenced(rendered_diff, "diff"))

    if not plan_review:
        add("## UI evidence (open the files — a bundle cannot carry pixels)\n")
        add(_ui_evidence(root, resolved, plans, work_rel=work_rel, work_note=work_note) + "\n")

    add("## Required output grammar\n")
    if work_rel:
        add(f"This review is for work `{_shown(work)}`: plan `{_label(root, root / work_rel)}`. "
            "Write the AC lines and the usability block for this plan only.\n")
    review_round, lens = _review_round(root, round_work, plan_review,
                                       head=artifact.head if artifact else None)
    report_plan = prior_work or (_rel(root, plans[0]) if work is None and len(plans) == 1 else None)
    report_work = _review_gate.plan_stem(report_plan) if report_plan else None
    grammar = _supervised_grammar if supervised else _grammar_section
    add(grammar(plan_review=plan_review, review_round=review_round, lens=lens, work=report_work,
                blocker_field=_blocker_field_armed(root, artifact.base if artifact else None)) + "\n")
    return "\n".join(out), plans


def _blocker_field_armed(root: Path, base: str | None) -> bool:
    """C6 at the trusted refs (`attest_evidence.trusted_policy`); unreadable: unarmed — the
    writer still refuses, the bundle only words its grammar."""
    import attest_evidence  # noqa: PLC0415
    return bool(attest_evidence.blocker_field_armed(attest_evidence.trusted_policy(root, base)))


# Who judges the pixels of a judged pair (v2.118 T4, measured): "reviewer" — the
# cross-model reviewer opens the images and writes the usability block; "refute" — the
# Claude-family refuter does, into its report of the round, and the cross-model pass
# covers the code only (refute.md, When table). The block is the same under both (v2.119).
VISUAL_ROUTE = "reviewer"


def _judging_block(root: Path, base_ref: str | None, plans: list[Path], found_any: bool, *,
                   work_rel: str | None = None) -> list[str]:
    """The usability judging block (v2.119 U, #498): the pairs the gate will ask a verdict
    for — `ui_evidence.judged_pairs` at HEAD against the fork point, read from git, never
    the work tree — with the six keys, one SCREEN/DELTA prompt per pair (bound to the AFTER
    blob), the verdict rule, the stress fixture of each directory, the steward lines that
    cover the current AFTERs and a warning for pixels older than the last UI commit."""
    if base_ref is None:
        return ["*(no base ref: the screenshots that owe a usability verdict cannot be listed — no "
                "judging block; name the base with `--base <ref>`)*"] if found_any else []
    fork = _fork(root, base_ref)
    rels = [work_rel] if work_rel else [_rel(root, p) for p in plans]
    dirs_by_plan = {rel: {f"{_ui.EVIDENCE_DIR}/{s}" for s in _ui.plan_slugs(rel)} for rel in rels}
    dirs = sorted(set().union(*dirs_by_plan.values())) if rels else None
    try:
        fresh = {sha for _m, sha, _p in _ui.tree_entries(root, fork, None)}
        void = _ui._void_blobs(root, [fork, "HEAD"])
        entries = _ui.tree_entries(root, "HEAD")
        pairs = _ui.judged_pairs(root, "HEAD", dirs, fresh, void, entries)
    except _ui.GitFailed as exc:
        return [f"*(the screenshots to judge cannot be read ({exc}) — the gate will ask for them anyway)*"]
    if not pairs:
        return []
    data = _ui.blobs(root, [b for p in pairs for b in (p.after_blob, p.before_blob) if b])
    head = ("USABILITY — for the Claude-family refuter: write this block into your report under "
            "`.process-work/reviews/` (header `round: <N>`); the cross-model pass covers the code only:"
            if VISUAL_ROUTE == "refute" else
            "USABILITY — judge each screen, do not only describe it; write this block into your report "
            "(attest and the merge gate read it):")
    out = [head,
           "- Whole screen first: read the AFTER as a user who has never seen it, top to bottom, before "
           "you look at the BEFORE.",
           "- One line per key, each with a reason (`ok`, `issue` or `n/a`):"]
    out += [f"  - `UX {k}: ok|issue|n/a — <reason>` — {_ui.UX_MEANING[k]}" for k in _ui.UX_KEYS]
    pair_rule = ("- Per judged pair, the SCREEN line above its DELTA line (the `@<id>` binds your verdict "
                 "to these pixels):")
    verdict_rule = [
        "- Then exactly one `Usability: usable|limited|not usable — <reasons>`; `usable` beside any "
        "`UX … issue` is malformed.",
        "- `limited` or `not usable` is a blocking review: write the FINDING with a fix. Where the fix "
        "departs from the reference board, say so; the owner decides. `limited` blocks unless a "
        "steward's `usability-limited` line covers the current AFTERs; `not usable` always blocks.",
    ]
    groups = [(rel, [p for p in pairs if p.dir in prefixes]) for rel, prefixes in dirs_by_plan.items()]
    groups = [(rel, judged) for rel, judged in groups if judged]
    live = {}
    needs_block = {}
    if _ui.live_acceptance_on(root, fork):
        for rel, judged in groups:
            text = _ui._show(root, "HEAD", rel) or ""
            if _ui._plan_tier(text) >= 2:
                record = _ui.live_acceptance(root, rel, "HEAD", base=fork)
                if record.counts:
                    slugs, _ = _review_gate.plan_report_keys(rel, text)
                    live[rel] = record, next(iter(slugs), None)
                    try:
                        if _ui.live_vetoes(root, rel, text, fork, "HEAD", "HEAD", [], judged):
                            needs_block[rel] = "A full usable block from a higher round is required to lift the veto."
                    except (_ui.GitFailed, _review_gate.GitReadError):
                        needs_block[rel] = "Usability veto history could not be read. Write the full usability block."

    def acceptance_lines(rel: str) -> list[str]:
        record, slug = live[rel]
        lines = [record.line, f"Acceptance commit `{record.commit}`."]
        if slug:
            lines.append(f"Use `work: {_shown(slug)}` in the code report's work headers and omit `phase: plan`.")
        if rel in needs_block:
            return [*lines, needs_block[rel]]
        return [*lines,
                "Owner accepted live — no usability block owed. Judge the invisible side and question "
                "whether this acceptance reflects the owner's words. Any `Usability:` line other than "
                "`usable — <reason>` still blocks, subject to the dated steward decision for `limited`."]

    if groups and len(live) == len(groups) and not needs_block:
        return [line for rel, _ in groups for line in
                [f"Live acceptance for {_label(root, root / rel)}", *acceptance_lines(rel)]]
    if len(groups) < 2:
        for rel in live:
            out += [f"Live acceptance for {_label(root, root / rel)}", *acceptance_lines(rel)]
        out.append(pair_rule)
        out += _pair_prompts(pairs, data) + verdict_rule
        out += _fixture_lines(root, fork, pairs, entries)
        out += _steward_lines(root, fork, rels, pairs)
        out += _stale_pixel_lines(root, fork, pairs)
        return out
    out += [("- a review report speaks for one work (its `work:` header): write the AC lines and the block "
             "of that work only; for a `--since` round rebuild with `--work <gid> --since <head>`"),
            pair_rule, *verdict_rule]
    head = (_git(root, "rev-parse", "HEAD") or "").strip() or None
    try:
        plan_texts = _ui.regular_plans(root, head) if head else None
    except _ui.GitFailed:
        plan_texts = None
    for rel, judged in groups:
        scoped = plan_texts
        if head and plan_texts is not None and rel not in plan_texts and _review_gate.record_kind(rel) == "plan-archive":
            try:
                scoped = _ui.regular_plans(root, head, own_rel=rel)
            except _ui.GitFailed:
                scoped = None
        gid, note = _group_work(root, rel, head, scoped)
        rnd, _ = _review_round(root, {gid}, False, head)
        report_round = str(rnd) if rnd is not None else f"see attest.py --dry-run --work {_shown(gid)}"
        slug = live[rel][1] if rel in live else None
        out += [f"work `{_shown(slug or gid)}` (plan {_label(root, root / rel)}; report header "
                f"`round: {report_round}`){note}:"]
        if rel in live:
            out += acceptance_lines(rel)
            if rel not in needs_block:
                continue
        out += _pair_prompts(judged, data)
        out += _fixture_lines(root, fork, judged, entries)
        out += _steward_lines(root, fork, [rel], judged)
        out += _stale_pixel_lines(root, fork, judged)
    return out


def _group_work(root: Path, rel: str, head: str | None, plans: dict[str, str] | None) -> tuple[str, str]:
    from attest_evidence import work_plan

    stem = _review_gate.plan_stem(rel)
    if not head or plans is None or rel not in plans:
        return stem, " (attest resolves no single plan for it)"
    slugs, issues = _review_gate.plan_report_keys(rel, plans[rel])
    shared = _ui.shared_plan_keys(rel, plans)
    candidates = [str(n) for _repo, n in issues] + list(slugs) + [stem]
    if shared:
        # A shared issue cannot name either phase. Date collisions need full stems.
        slug_shared = any(set(slugs) & set(_ui.plan_slugs(other)) for other in shared)
        candidates = [stem] if slug_shared else list(slugs) + [stem]
    for candidate in dict.fromkeys(candidates):
        if work_plan(root, candidate, head) == ("ok", rel):
            return candidate, f" ({_ui.MANUAL_REVIEW})" if shared else ""
    return stem, " (attest resolves no single plan for it)"


def _pair_prompts(pairs: list[_ui.Pair], data: dict[str, bytes]) -> list[str]:
    out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for p in pairs:
        if (p.rest, p.after_blob) in seen:
            continue
        seen.add((p.rest, p.after_blob))
        before = data.get(p.before_blob) if p.before_blob else None
        v = _ui.verdict(before, data.get(p.after_blob))
        if p.before_blob is None:
            mark, delta = "new screen, no BEFORE", "<what this new screen adds>"
        elif not v["measured"]:
            mark, delta = f"not measured: {v['reason']}", "<what changed against BEFORE, or none>"
        elif not v["visible"]:
            mark, delta = "pixels equal", "none"
        else:
            mark, delta = "visible change", "<what changed against BEFORE>"
        shown = " and ".join(f"`{x}`" for x in (p.after_path, p.before_path) if x)
        out.append(f"  - open {shown} ({mark}):")
        out.append(f"    `SCREEN {p.rest} @{p.after_blob[:7]}: <the whole AFTER screen: what the eye meets "
                   f"first, what each region is for, what is wrong>`")
        out.append(f"    `DELTA {p.rest} @{p.after_blob[:7]}: {delta}`")
    return out


def _fixture_lines(root: Path, fork: str, pairs, entries) -> list[str]:
    """What each judged directory shows of the stress fixture — never an instruction to
    write `issue`."""
    try:
        cfg = _ui.ui_fixture_at(root, [fork, "HEAD"])
    except ValueError as exc:
        return [f"- stress fixture: the config cannot be read ({exc})"]
    out: list[str] = []
    manifests = {path.rpartition("/")[0]: (mode, sha, path) for mode, sha, path in entries
                 if path.rpartition("/")[2] == _ui.FIXTURE_FILE}
    rests_by_dir: dict[str, list[str]] = {}
    for p in pairs:
        rests_by_dir.setdefault(p.dir, []).append(p.rest)
    on_disk = _ui.pairs_at(entries)
    for d in rests_by_dir:
        if cfg is None:
            out.append(f"- `{d}/`: no stress fixture declared: say in `UX volume` whether this render shows "
                       f"real lengths and volumes")
        elif "none" in cfg:
            out.append(f"- `{d}/`: stress fixture: none — {cfg['none']}")
        else:
            entry = manifests.get(d)
            raw = _ui.blobs(root, [entry[1]]).get(entry[1]) if entry else None
            problem = _ui.fixture_problem(entry, raw, cfg)
            if problem:
                out.append(f"- `{d}/`: {problem} — the D8 gate blocks this pair")
            else:
                m = json.loads(raw.decode("utf-8"))
                out.append(f"- `{d}/{_ui.FIXTURE_FILE}`: {m['entries']} entries, longest name "
                           f"{m['longest']} characters, empty state seeded: {'yes' if m['empty'] else 'no'}")
        empty = any(dd == d and r.endswith("-empty") for dd, r in on_disk)
        out.append(f"  - an `…-empty` pair is {'present' if empty else 'missing'} (judge it under `UX states`)")
    return out


def _steward_lines(root: Path, fork: str, rels: list[str], pairs) -> list[str]:
    """The steward's `usability-limited` lines added on this branch that cover the current
    AFTERs — the ones that let a `limited` verdict pass."""
    lines: list[str] = []
    for rel in rels:
        text = _ui._show(root, "HEAD", rel)
        if text is None:
            continue
        ids = _review_gate._plan_work_ids(_review_gate.plan_stem(rel), _review_gate._unfenced(text),
                                          include_dedated=True)
        mine = [p for p in pairs if p.dir in {f"{_ui.EVIDENCE_DIR}/{s}" for s in _ui.plan_slugs(rel)}]
        try:
            added = _ui.added_lines(root, fork, "HEAD", _ui.steward_paths(root, rel, fork, "HEAD"))
        except _ui.GitFailed:
            continue
        lines += [ln.strip() for ln in added if mine and _ui.steward_line_ok(ln, mine, ids)]
    if not lines:
        return []
    return ["- Steward decisions that cover the current AFTERs (a `limited` verdict may pass):",
            *[f"  - {ln}" for ln in dict.fromkeys(lines)]]


def _stale_pixel_lines(root: Path, fork: str, pairs) -> list[str]:
    """A warning for each AFTER last changed before the branch's last UI commit (R-U8): the
    verdict follows the pixels, not the code."""
    try:
        import check_ui  # noqa: PLC0415 — sibling; sys.path set at import

        globs, _declared, _notes = _ui.ui_globs_at(root, [fork, "HEAD"])
    except Exception:  # noqa: BLE001 — a warning only; the gate reads the config itself
        return []
    if not globs:
        return []
    changed = (_git(root, "diff", "--name-only", f"{fork}..HEAD") or "").splitlines()
    ui = [p for p in changed if not check_ui._is_non_ui_path(p) and any(path_matches(g, p) for g in globs)]
    if not ui:
        return []
    last_ui = (_git(root, "log", "-1", "--format=%H", f"{fork}..HEAD", "--", *ui) or "").strip()
    out: list[str] = []
    for p in pairs:
        last = (_git(root, "log", "-1", "--format=%H", f"{fork}..HEAD", "--", p.after_path) or "").strip()
        if last and last_ui and last != last_ui and \
                _git(root, "merge-base", "--is-ancestor", last, last_ui) is not None:
            out.append(f"- WARNING: `{p.after_path}` was last rendered before the last UI commit "
                       f"({last_ui[:10]}) — the verdict follows the pixels: ask for a re-render, or say why "
                       f"this render still shows the change")
    return out


def _ui_evidence(root: Path, base_ref: str | None, plans: list[Path], *,
                 work_rel: str | None = None, work_note: str | None = None) -> str:
    """The screenshots this change carries: the before/after evidence pair the
    DoD asks for (D8: `.process-work/reviews/<slug>/`) and every image the
    diff adds or changes (pixel baselines). A reviewer judges a UI story
    against the rendered state, and "matches the intent" needs the after
    picture beside the spec — listing the paths is what makes that judgment
    possible instead of skipped."""
    lines: list[str] = []
    dirs: list[Path] = []
    entries = []
    if base_ref:
        # -z through the owner: a quoted non-ASCII name sends the reviewer
        # to a path that does not exist
        entries = _review_gate.name_status(_review_gate._git_bytes(root, "diff", "--name-status", "-z",
                                                                   f"{base_ref}...HEAD")) or []
    found: list[tuple[str, Path]] = [(_shown(plan.name), cand) for plan in plans
                                     for cand in _ui.evidence_dirs(root, plan)]
    if not plans:
        # a planless review: the pairs this range adds under reviews/<branch-leaf>/
        added = {(root / path).parent for letter, _source, path in entries
                 if letter[0] in "AMR" and path.startswith(_ui.EVIDENCE_DIR + "/")
                 and _ui.IMAGE_RE.search(path)}
        found = [("this change", d) for d in sorted(added) if d.is_dir()]
    for label, cand in found:
        imgs = sorted(p for p in cand.rglob("*") if p.is_file() and _ui.IMAGE_RE.search(p.name))
        if not imgs:
            continue
        dirs.append(cand)
        lines.append(f"Evidence for `{label}` in `{cand.relative_to(root)}/`:")
        lines += [f"- {p.relative_to(root)}" for p in imgs]
        found_lines = _ui.void_findings(root, imgs)
        void = [v for v in found_lines if v.startswith("- VOID")]
        invisible = [v for v in found_lines if v.startswith("- INVISIBLE")]
        if void:
            lines.append("**Void evidence — these prove nothing; a UI story resting on "
                         "them is not done (DoD D8), a pass on them is a finding:**")
            lines += void
        if invisible:
            lines.append("**No pixel changed — a finding when the plan promises a visible change:**")
            lines += invisible
    judging_start = len(lines)
    lines += _judging_block(root, base_ref, plans, bool(found), work_rel=work_rel)
    changed = [f"- {letter} {_shown(path)}" for letter, _source, path in entries if _ui.IMAGE_RE.search(path)]
    if changed:
        lines.append(f"Images added/modified/deleted by the diff ({len(changed)}):")
        lines += changed[:60]
        if len(changed) > 60:
            lines.append(f"- … {len(changed) - 60} more")
    contracts = _design_contracts(root, plans)
    checks = _ui_checks(root, plans)
    checks_text = ("How the plans considered the UI (`ui-check`; the gate checks that each "
                   "axis is answered, not the answers — judge them, and question every `n/a`):\n"
                   + "\n".join(checks)) if checks else ""
    hygiene = _ui_hygiene(root, base_ref)
    hygiene_text = ("UI hygiene & shared-component blast radius (`docs/process/ui-hygiene.local.json`):\n"
                    + "\n".join(hygiene)) if hygiene else ""
    extra = "\n\n".join(part for part in (checks_text, hygiene_text) if part)
    if not lines and not contracts:
        # the D8 hint stands whatever the plans say about their UI
        hint = ("*(no screenshots: no evidence directory for the plan and no image "
                "in the diff — for a change with a UI surface this is a finding, not a pass; DoD D8)*")
        return "\n\n".join(part for part in (work_note, hint, extra) if part)
    if work_note:
        lines.insert(judging_start, work_note)
    if checks_text:
        lines.append(checks_text)
    if hygiene_text:
        lines.append(hygiene_text)
    if contracts:
        lines.append("Design contracts governing this change (judge the AFTER picture "
                     "against the sealed reference board of each cited ID; a plan "
                     "citing no ID for a surface change is a finding):")
        lines += contracts
    if lines and not lines[-1].startswith("*(no screenshots"):
        lines.append("")
    lines.append("Judge the AFTER picture against the spec's intent and the four "
                 "states, not only against the acceptance floor; a baseline that "
                 "is byte-identical to another name proves nothing.")
    return "\n".join(lines)


def _ui_checks(root: Path, plans: list[Path]) -> list[str]:
    """The plans' `ui-check` blocks and `n/a` lines (check_ui.summary)."""
    try:
        import check_ui  # noqa: PLC0415 — sibling; sys.path set at import
        texts = {str(p.relative_to(root)): p.read_text(encoding="utf-8", errors="replace")
                 for p in plans}
        return check_ui.summary(root, texts)
    except Exception as exc:  # noqa: BLE001 — the bundle must not die on it
        return [f"- (ui-check unreadable: {exc})"]


def _ui_hygiene(root: Path, base_ref: str | None) -> list[str]:
    """Opt-in UI hygiene findings and shared-component consumer blast-radius
    (check_ui.hygiene_bundle_lines); empty when unconfigured."""
    try:
        import check_ui  # noqa: PLC0415 — sibling; sys.path set at import
        return check_ui.hygiene_bundle_lines(root, base_ref)
    except Exception as exc:  # noqa: BLE001 — the bundle must not die on it
        return [f"- (ui-hygiene unreadable: {exc})"]


def _design_contracts(root: Path, plans: list[Path]) -> list[str]:
    """The surface contracts and the IDs the plans cite — from the optional
    design-contracts module's gate, when installed; nothing otherwise."""
    gate = Path(__file__).resolve().parent / "check_design_contracts.py"
    if not gate.is_file():
        return []
    try:
        import check_design_contracts as _dc  # sibling; sys.path set at import
        texts = {str(p.relative_to(root)): p.read_text(encoding="utf-8", errors="replace")
                 for p in plans}
        return _dc.bundle_lines(root, texts)
    except Exception as exc:  # the bundle must not die on a module's oddity
        return [f"- (design-contracts unreadable: {exc})"]


USAGE = ("usage: make_review_bundle.py [--skip-preflight] [--base REF] [--plan SLUG] "
         "[--plan-review] [--work ID] [--tier N] [--since REF] [--strict-records] [--supervised] "
         "[-o FILE] — --plan-review runs no preflight; --supervised (the Codex review) carries "
         "the full report grammar")


def _opt(argv: list[str], flag: str) -> str | None:
    if flag not in argv:
        return None
    i = argv.index(flag)
    if i + 1 >= len(argv):
        raise SystemExit(f"{USAGE} — {flag} needs a value")
    return argv[i + 1]


def _untracked_bundle_note(root: Path, target: Path) -> str | None:
    """A bundle written into the worktree where git does not ignore it is an
    untracked file: finish.py reports the tree dirty, and the review gate reads
    the bundled plan's `tier:` line as a plan without a home (observed
    downstream). `.process-work/` ignores `*.bundle.md`."""
    path, top = target.resolve(), root.resolve()
    if not path.is_relative_to(top):
        return None
    rel = path.relative_to(top).as_posix()
    ignored = git_ignored(top, [rel])
    if ignored is None or rel in ignored:  # git cannot tell, or ignored — nothing to say
        return None
    return (f"make_review_bundle: note — {target} is untracked in the worktree — finish.py "
            f"reports it dirty and the review gate reads its tier: line as an unhomed plan; "
            f"write <slug>.bundle.md under {REVIEWS}/ or outside the tree")


def main(argv: list[str]) -> int:
    # Validate the raw work value before a switch can be interpreted as help or
    # removed from argv. Keep stale output cleanup on the usage error path.
    work_indices = [i + 1 for i, arg in enumerate(argv) if arg == "--work"]
    invalid_values = {i for i in work_indices if i == len(argv) or not argv[i] or argv[i].startswith("-")}
    duplicate_work = len(work_indices) > 1
    if not (invalid_values or duplicate_work) and ("-h" in argv or "--help" in argv):
        print(USAGE)
        return 0
    output_args = [arg for i, arg in enumerate(argv) if i not in invalid_values]
    out_file = _opt(output_args, "-o")
    # a stale output is unsafe whatever fails next (a bad flag, a red preflight):
    # the caller could hand the previous bundle — an old head — to a
    # reviewer. Remove it before anything is validated (observed downstream).
    target = Path(out_file) if out_file else None
    partial = target.with_name(target.name + ".partial") if target else None
    if target is not None and partial is not None:
        target.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
    if duplicate_work:
        print(f"{USAGE} — --work may be given only once", file=sys.stderr)
        return 2
    if invalid_values:
        print(f"{USAGE} — --work needs a non-empty ID that does not start with '-'", file=sys.stderr)
        return 2
    skip_preflight = "--skip-preflight" in argv
    argv = [arg for arg in argv if arg != "--skip-preflight"]
    base = _opt(argv, "--base")
    plan_filter = _opt(argv, "--plan")
    work = _opt(argv, "--work")
    since = _opt(argv, "--since")
    tier_opt = _opt(argv, "--tier")
    if tier_opt is not None and not (tier_opt.isascii() and tier_opt.isdigit()):
        raise SystemExit(f"{USAGE} — --tier needs an integer, got {tier_opt!r}")
    declared_tier = int(tier_opt) if tier_opt is not None else None
    plan_review = "--plan-review" in argv
    argv = [a for a in argv if a != "--plan-review"]
    strict_records = "--strict-records" in argv
    argv = [a for a in argv if a != "--strict-records"]
    supervised = "--supervised" in argv
    argv = [a for a in argv if a != "--supervised"]
    # an unknown flag must be a hard error, not silently ignored — a typo'd
    # --base would hand the reviewer a bundle diffed against the wrong ref
    if work is not None and plan_review:
        print(f"{USAGE} — --work requires a code review", file=sys.stderr)
        return 2
    known = {"--base", "-o", "--plan", "--work", "--since", "--tier"}
    consumed = {i for f in known if f in argv
                for i in (argv.index(f), argv.index(f) + 1)}
    extra = [a for i, a in enumerate(argv) if i not in consumed]
    if extra:
        raise SystemExit(f"{USAGE} — unknown argument(s): {' '.join(extra)}")
    root = _repo_root(Path.cwd())
    merge_note = None
    if not plan_review:
        # a code review of a branch that cannot merge is wasted (#379): asked
        # before the preflight, which takes minutes; a plan reviewer reads no code
        branch = (_git(root, "symbolic-ref", "-q", "--short", "HEAD") or "").strip()
        refusal, merge_note = _review_gate.integration_conflict(root, "HEAD", branch, base)
        if refusal:
            print(f"review bundle blocked: {refusal}", file=sys.stderr)
            return 1
        if merge_note:
            print(f"make_review_bundle: {merge_note}", file=sys.stderr)
    if not skip_preflight and not plan_review:  # a plan reviewer reads no code (v2.94 C3)
        ok, status, detail = _preflight(root)
        if not ok:
            print(detail, file=sys.stderr)
            return status
    try:
        held_sections: list[str] = []
        text, included = _build(root, base, plan_filter, since, None, declared_tier, plan_review, work=work,
                                supervised=supervised, held=held_sections)
    except (FormContractError, _rules.RuleFileError) as exc:
        print(f"make_review_bundle: {exc}", file=sys.stderr)
        return 2
    if merge_note:  # the reviewer reads the bundle, not this stderr (refute v2.87)
        header, sep, rest = text.partition("\n\n")
        text = f"{header}{sep}**MERGE WARNING:** {merge_note}{sep}{rest}"
    preamble_lines = text.split("\n## The binding rules (kernel)\n", 1)[0].splitlines()
    for warn in (ln for ln in preamble_lines if ln.startswith(("**SIZE WARNING:**", "**REFUTE WARNING:**",
                                                               "**FIX-PASS WARNING:**", "**ROUND-CAP WARNING:**",
                                                               "**MISSING RECORD WARNING:**", "DELTA_TOUCHES "))):
        print("make_review_bundle: " + warn.replace("**", ""), file=sys.stderr)
    held = held_sections + ["\n".join(itertools.takewhile(str.strip, preamble_lines[n:]))
                            for n, ln in enumerate(preamble_lines) if ln.startswith(HOLD_MARKS)]
    if held:
        # no bundle is written: the held sections' findings go to stderr, the only place they show
        print("make_review_bundle: blocked by an armed plan-quality check — no bundle written", file=sys.stderr)
        for ln in (ln for section in held for ln in section.splitlines() if ln.strip()):
            print(f"make_review_bundle: {ln.replace('**', '')}", file=sys.stderr)
        return 1
    if strict_records and any(ln.startswith("**MISSING RECORD WARNING:**") for ln in preamble_lines):
        print("make_review_bundle: blocked by --strict-records — commit the missing fix-round "
              "records before building the bundle", file=sys.stderr)
        return 1
    # an over-wide bundle was invisible until a reviewer read it (downstream:
    # 14,103 lines, mostly other work's plans) — say size and plans at build time
    summary = (f"{text.count(chr(10)) + 1} lines; plans included: "
               + (", ".join(_shown(_rel(root, p)) for p in included) if included else "none")
               + (f"; tier asserted via --tier {declared_tier}" if declared_tier is not None else ""))
    if target is not None and partial is not None:
        try:  # atomic: a reader never sees half a bundle
            partial.parent.mkdir(parents=True, exist_ok=True)
            partial.write_text(text, encoding="utf-8")
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
        print(f"review bundle written to {out_file} — {summary}")
        note = _untracked_bundle_note(root, target)
        if note:
            print(note, file=sys.stderr)
    else:
        print(text)
        # stderr: stdout is the bundle itself (attest.py --bundle reads it)
        print(f"review bundle: {summary}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
