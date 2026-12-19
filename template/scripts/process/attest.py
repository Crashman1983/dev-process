#!/usr/bin/env python3
"""attest: write the REVIEW line — computed, validated, never typed.

Why a writer exists: the REVIEW attestation is the artifact the review gate
enforces, and every field of it was typed by hand — malformed lines, and
values written to look right (downstream, 15 of 16 recorded digests matched
no commit). Evidence that can be typed will be typed.

This tool closes the typing path. It takes the review's fields as flags,
takes base/head from the bundle's `REVIEW_ARTIFACT` line (or `--base`/
`--head`), checks that both commits exist here and that a full round's base
is the fork point of its head, validates the finished line through the
gate's parser, and appends it to the journal shard. Two SHAs name the
reviewed change exactly; the diff digest older lines carry is no longer
written. What this cannot do — and does not claim — is prove the review
happened; it proves the line names a range that exists.

The round is counted, not claimed: round = the highest blocking REVIEW round + 1 (gaps included, #397)
already recorded for this work. A re-check after a pass, a rebase or a
"short look" keeps the round — only a block starts a new one (observed
downstream: rounds numbered 6 with one line in the journal, re-checks counted
as rounds, plan and code rounds on one counter). Plan reviews count apart
(`--plan-review` records work=<id>-plan). A claimed `--round` above the count
is corrected to the count, with a note; one below the last blocked round is
refused — a late pass of an old round must not outrank the blocks since.

Before any round after a block, each block's fix names its cause: a line
`ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sites> — <path>::<test>` (the
test that failed before the fix; `sites: none — <reason>` for a round without a code
defect; the older `<cause> — <test>` still names a cause, but is no class test)
in the journal or the plan (a Spec Kit plan too). A fix that names no cause is a patch, and
patches on patches were the largest source of extra rounds downstream. A
missing cause is a note here, not a refusal: by the time a verdict is
attested the review has run, and refusing its record bought no cause — only a
mechanical round (downstream: a pass of two families refused over a cause
labelled round=6 instead of 5). The duty sits where the fix is made: the
execute session's `--dry-run` must name no missing cause before it reports.
v2.77 turns that around for a Tier 2+ pass, on purpose (the owner's class test,
#297): per blocked code round the branch adds, a cause in the class-test form
(`… — sites: … — <path>::<test>`), and from the second such round a `REPLAN`
line per follow-up block in the plan (`attest_evidence`, required_records).
`--exception TEXT` records an owner's override as `REVIEW-EXCEPTION`, where it
can be counted.

Usage:
  attest.py --work ID --tier N --reviewer R --model M --independence a,b
            --verdict pass|block [--round N] [--plan-review]
            [--bundle FILE | --base SHA --head SHA] [--note TEXT]
            [--exception TEXT] [--journal-dir DIR] [--dry-run]
            [--commit] [--with PATH ...]

A Tier 2+ pass shows its evidence first (`attest_evidence.py`, #225): its
review report with one test per acceptance criterion, a refute for gate code,
cross-model or a reasoned single-family from the project's tier, a plan
reviewer of no lower class than the plan session. Plan lines (REFUTE,
ROOT-CAUSE, DECISION, skips) are committed before the bundle is built, or
appended after the plan's last line and ridden here with `--with` the plan.

`--with PATH` adds the round's other records — its review report, plan lines —
so the round is one commit and one push (each bookkeeping push paid the
push-time gates downstream; half the commits of two weeks were bookkeeping);
`--commit` makes that one commit. Every refusal comes before the first write.

What counts is read once, as git objects (#308): the snapshot fixes `old` (HEAD), the
bytes of today's shard and every `--with` record through checked descriptors, and two
trees — `E` (the reviewed head plus them: the evidence) and `T0` (`old` plus them: the
round counter). The worktree and the index are read after it only to refuse. The write
phase (v2.113.0: native git) refuses before its first write when HEAD moved, a path's
index entry changed, a `--with` record's bytes changed since the snapshot, git's
`index.lock` is held or a path is ignored by git (`git add` would skip it); it then appends today's shard, stages the paths with `git add` and
commits them with `git commit --only -- <paths>` (git's own commit hooks run; there is no
`--no-verify`). A failed `git add` takes the appended line back out. Right before the
commit the worktree must still hold the checked bytes, and the commit must record them;
a hook that refuses leaves the line written and staged, HEAD unmoved.
- R-1: without `--commit` the staging is the product — `--with` stages its records,
  no flags only appends the line (no index).
- The archive: attest moves no plan. After the attestation, `git mv <plan> <archive>` and
  `git commit` — a commit of its own, which the round counter walks through.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
from collections import Counter
import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from process_git import git_environment  # noqa: E402
from check_fix_streak import notes as fix_streak_notes  # noqa: E402
from attest_evidence import (  # noqa: E402  (one file-set owner)
    _lexical_rel,
    _link_problem,
    _rev,
    evidence_problems,
    family_line,
    blocker_field_armed,
    blocker_field_problems,
    blocker_hold_problems,
    amendment_rels,
    report_carries,
    review_floor_problems,
    trusted_policy,
    riding_report_path,
    snapshot,
    with_head,
)
from check_review import (  # noqa: E402  (one owner for grammar, digest, record homes)
    BOOKKEEPING,
    COST_LINE,
    JOURNAL_DIR,
    ROUND_CAP,
    TELEMETRY_MODULE,
    GIT_SHA,
    GitReadError,
    _integration_base,
    full_round_base_problem,
    has_cap_owner_decision,
    integration_targets,
    PLAN_KINDS,
    PLANS_ARCHIVE,
    ROOT_CAUSE_LINE,
    _commit_id,
    _known_work,
    _plan_work_ids,
    _unfenced,
    branch_issue,
    canonical_diff_digest,
    committed_plan_caps,
    merged_pass_round,
    plan_stem,
    report_header,
    SPEC_PLAN,
    SPECS_DIR,
    DATE_PREFIX,
    _slug_in_name,
    work_key,
    independence_problems,
    parse_review_lines,
    readable,
    record_kind,
    record_texts,
    records_only,
    review_lines,
)

# TELEMETRY_MODULE (check_review): the SIZE line is a measure kept for later evaluation (no
# reader computes from it yet; one per work and round counts), so a project without the
# module gets none (human_digest reads it so)

def size_line(root: Path, record: dict, *, plan_review: bool) -> str | None:
    """`SIZE work=<id> round=<r> lines=<n> files=<n>`, written next to a code review's
    REVIEW line (v2.94 E3): the size of the whole branch at that round
    (`check_review.review_lines` over the line's own base...head), not the round's delta,
    so `--bundle` and `--base/--head` give one value. A line of its own: every reader of
    the REVIEW line refuses an unknown key. None (nothing written, never a guess) for a
    plan review, a line without base and head, a project without the telemetry module,
    or a size git cannot count."""
    if plan_review or not (record.get("base") and record.get("head")):
        return None
    if not (root / TELEMETRY_MODULE).is_file():
        return None
    size = review_lines(root, record["base"], record["head"])
    if size is None:
        return None
    return f"SIZE work={record['work']} round={record['round']} lines={size.lines} files={size.files}"


# a ROOT-CAUSE line — the review gate owns its shape (`check_review.ROOT_CAUSE_LINE`),
# read through `readable`: a fenced, commented or placeholder line is no cause
ROOT_CAUSE = ROOT_CAUSE_LINE

# an older bundle's line also carries `diff=` and `mode=` — read past, never used
ARTIFACT_LINE = re.compile(
    r"^REVIEW_ARTIFACT\s+base=(?P<base>\S+)\s+head=(?P<head>\S+)(?:\s+diff=\S+)?(?:\s+mode=(?P<mode>full|delta))?\s*$",
    re.MULTILINE)


def _git(root: Path, *args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=git_environment())
    return r.stdout.strip() if r.returncode == 0 else None



def _git_out(root: Path, *args: str) -> bytes:
    """git's stdout, or ValueError when it fails — the moved round rule keeps its
    `except ValueError` branches word for word."""
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False, timeout=60,
                       env=git_environment())
    if r.returncode:
        raise ValueError(f"git {' '.join(args[:2])} failed: {r.stderr.decode(errors='replace').strip()[-200:]}")
    return r.stdout


def _journal_shard(root: Path) -> str | None:
    """The shard directory of this branch (`_journal_target`), or None for the flat file."""
    branch = _git(root, "symbolic-ref", "--short", "HEAD") or ""
    issue = branch_issue(branch)
    if issue:
        return f"issue-{issue}"
    slug = branch.replace("/", "-")
    if slug and f"refs/heads/{branch}" not in integration_targets(root):
        return slug
    return None


def _journal_target(root: Path, journal_dir: Path) -> Path:
    """Today's shard: on a work branch always its own directory
    (journal-state-plans.md) — two parallel branches appending one shared daily
    file collide at merge (observed downstream: attestations of parallel
    reviews conflicting in the same file). A numbered branch writes
    `issue-<N>/`: one issue, one shard, found without knowing the slug (two
    branches of one issue wrote two shards downstream). Any other branch writes
    its slug; the integration branch or a detached HEAD, the flat daily file."""
    today = dt.date.today().isoformat()
    shard = _journal_shard(root)
    return journal_dir / shard / f"{today}.md" if shard else journal_dir / f"{today}.md"


def journal_dir_problem(root: Path, journal_dir: Path) -> str | None:
    """Why `--journal-dir` is refused, or None: it names the very shard `_journal_target`
    appends (`…/issue-7` on branch `7-login`), so the record would land in
    `issue-7/issue-7/` where no reader looks (#332). The default stands on a branch named
    like it (`journal`); `…/7-login` on `7-login` is no shard (attest adds `issue-7`)."""
    shard = _journal_shard(root)
    if shard is None or journal_dir.name != shard or journal_dir == root / JOURNAL_DIR:
        return None
    return (f"--journal-dir {_shown(root, journal_dir)} is the shard attest adds itself; pass the "
            f"journal root {_shown(root, journal_dir.parent)}")


def archive_rel(rel: str) -> str:
    """Where the archive takes the plan at the repository path `rel`. A Spec Kit plan is
    always `plan.md`: it takes its feature directory's name, or every Spec Kit plan would
    collide in the archive. `_attest_commit` pairs an archive move by it."""
    parts = rel.split("/")
    if len(parts) == 3 and parts[0] == SPECS_DIR and parts[2] == SPEC_PLAN:
        return f"{PLANS_ARCHIVE}/{parts[1]}.md"
    return f"{PLANS_ARCHIVE}/{parts[-1]}"


def _shown(root: Path, p: Path) -> str:
    return str(p.relative_to(root)) if p.is_relative_to(root) else str(p)


def with_problems(args, root: Path, snap) -> list[str]:
    """`--with` carries records only: a source file riding an attestation commit
    would be code no review saw, under a commit the tools read as bookkeeping. The
    path itself is checked by `snapshot` (one owner); here only the record home of the
    `--with` paths the snapshot carries is read — lexically, on its paths, no file
    system call (design §9: a path swapped after the snapshot is still checked)."""
    out = []
    held = {f.rel for f in snap.files if f.data is not None}
    root = Path(os.path.realpath(root))  # the root as `snapshot` holds it
    for rel in args.with_ or []:
        r, _why = _lexical_rel(root, Path(rel))
        if r is None or r not in held:
            continue  # the snapshot names the path, the symlink or the missing file
        if not (r.startswith(BOOKKEEPING) or record_kind(r) is not None):
            out.append(f"--with: {rel} is not a process record (under {BOOKKEEPING} or a plan) — "
                       f"commit code with its own message")
    return out


def _plan_records(root: Path, kinds: tuple[str, ...], records: list | None) -> list[tuple[str, str]]:
    """The plans of `kinds`: from `records` (a tree's record set, `Snapshot.records_T0`),
    or — `records` None, the preview callers (D-7) — from the worktree."""
    if records is None:
        return record_texts(root, kinds) or []
    return [(rel, text) for rel, text in records if record_kind(rel) in kinds]


def _placed_issues(root: Path, branch: str) -> set[str]:
    """The issues the branch belongs to by `dispatch.branch_issues` — the train's
    own rule: a quick run dispatched onto a branch whose name does not lead with
    its issue attests that issue (v2.87 review). Nothing without dispatch."""
    if not branch:
        return set()
    try:
        import dispatch as _dispatch  # noqa: PLC0415 — lazily, as the train does
        return _dispatch.branch_issues(root, branch)
    except Exception:  # noqa: BLE001 — no dispatch, no records: the name alone decides
        return set()


def work_problems(args, root: Path, records: list | None = None) -> list[str]:
    """A `--work` no plan names clears nothing. A number no plan declares and the
    branch does not lead with is most likely the PR's number (observed: rounds
    attested as work=<PR>, which no gate ever matched) — refused; any other
    unknown id is a note, since a plan may still be written. The plans are those of
    `records` (T0, I12), else the worktree's."""
    work = args.work[:-len("-plan")] if args.work.endswith("-plan") else args.work
    known = _known_work(root) if records is None else {
        i for rel, text in _plan_records(root, PLAN_KINDS + ("plan-archive",), records)
        for i in _plan_work_ids(plan_stem(rel), _unfenced(text), include_dedated=True)}
    if work in known:
        return []
    branch = _git(root, "symbolic-ref", "--short", "HEAD") or ""
    if work.isascii() and work.isdigit() and branch_issue(branch) != work \
            and work not in _placed_issues(root, branch):
        active = sorted({i for rel, text in _plan_records(root, PLAN_KINDS, records)
                         for i in _plan_work_ids(plan_stem(rel), _unfenced(text), include_dedated=True)})
        return [f"work={work} names no plan or issue — it looks like a PR number; the work id "
                f"is the plan slug or its issue: line. Active plans: "
                f"{', '.join(active) if active else 'none'}. Issue work without a plan: "
                f"attest with --exception \"<reason>\""]
    print(f"attest: note — work={work} names no plan (active, archived or Spec Kit) yet; "
          f"no plan's review is cleared by it until one does", file=sys.stderr)
    return []


def _texts(root: Path, journal_dir: Path, records: list | None = None) -> list[str]:
    """Every file where REVIEW and ROOT-CAUSE lines live — journal shards,
    plans (active and archived), Spec Kit plans; check_review owns the list.
    The journal raw, as the gate reads REVIEW lines there: a block the gate
    counts is a block here too, or a round slips through without its root
    cause (refutation). Plans, which the gate does not read for REVIEW
    lines, as rendered: a commented example there is no round.
    `records` is a tree's record set (`Snapshot.records_T0`: the repository's
    journal and the `--journal-dir` shards, which carry no record kind of their
    own); None reads the worktree for the preview callers (D-7), where
    `--journal-dir` replaces the repository's journal (it does not add to it) —
    a known limit of the override, meant for tests and dry runs."""
    if records is not None:
        return [text if record_kind(rel) in ("journal", None) else readable(text) for rel, text in records]
    return [text if record_kind(rel) == "journal" or rel.startswith(str(journal_dir)) else readable(text)
            for rel, text in record_texts(root, journal_dir=journal_dir) or []]


def round_ids(args, root: Path, records: list | None = None) -> set[str]:
    """The work ids whose rounds and root causes are this round's: a plan's slug
    and its issue are one work — switching `--work 9` to `--work widget`
    restarted the count at round 1 and skipped the root cause (refutation). But
    only within ONE plan: an issue shared by several plans would lend plan A's
    rounds to plan B (refutation). A slug names its plan (an active one first);
    an issue names the active plans declaring it, narrowed to the one whose slug
    the branch carries when several do. No single plan: the literal id alone. The
    plans are those of `records` (T0: a plan only in the worktree is no alias, D-3),
    else the worktree's (D-7)."""
    work = args.work
    if work.endswith("-plan"):  # plan reviews count apart, literally
        return {work}
    cands = plan_candidates(work, root, records)
    return {work} | cands[0][1] if len(cands) == 1 else {work}


def plan_candidates(work: str, root: Path, records: list | None = None) -> list[tuple[str, set]]:
    """(plan path, its ids) of the plans `work` names — `round_ids`' resolver, apart so
    a caller can tell none (`[]`) from several (more than one) — R2-8: an ambiguous id
    is no absent one. Active plans first; several narrowed to the branch's slug."""
    key = work_key(work)
    plans = [(rel, _plan_work_ids(plan_stem(rel), _unfenced(text), include_dedated=True))
             for rel, text in _plan_records(root, PLAN_KINDS + ("plan-archive",), records)]
    hits = [(rel, ids) for rel, ids in plans if key in {work_key(i) for i in ids}]
    active = [(rel, ids) for rel, ids in hits if record_kind(rel) != "plan-archive"]
    cands = active if (isinstance(key, tuple) or active) else hits
    if len(cands) > 1:
        leaf = (_git(root, "symbolic-ref", "--short", "HEAD") or "").rsplit("/", 1)[-1]
        narrowed = [(rel, ids) for rel, ids in cands
                    if _slug_in_name(DATE_PREFIX.sub("", plan_stem(rel)), leaf)]
        cands = narrowed if len(narrowed) == 1 else cands
    return cands


def plan_review_work(work: str, root: Path, records: list | None) -> tuple[str, str, str]:
    """(the work id a plan review writes, a note, a refusal) — #487: `--plan-review
    --work X-plan` read once. `--plan-review` appends `-plan`; a given `X-plan` is read as
    `X` only when `X` names exactly one plan and `X-plan` none (the T0 plans). A slug that
    itself ends in `-plan` keeps `X-plan-plan` (e1e49d5f: its plan review must not clear
    its code); both resolving is refused; an ambiguous `X` never strips the suffix."""
    if not work.endswith("-plan"):
        return work + "-plan", "", ""
    plain = work.removesuffix("-plan")
    as_plain, as_given = plan_candidates(plain, root, records), plan_candidates(work, root, records)
    if as_plain and as_given:
        return work + "-plan", "", (
            f"--work {work} names two plans: {', '.join(r for r, _ in as_plain)} (as {plain}) and "
            f"{', '.join(r for r, _ in as_given)} (as {work}) — pass the plan slug itself; "
            f"--plan-review appends -plan")
    if len(as_plain) == 1 and not as_given:
        return work, (f"--work {work} read as the plan review of {plain} (written work={work}); "
                      f"--plan-review appends -plan — pass the plain id"), ""
    return work + "-plan", "", ""


def _block_lines(texts: list[str], mine: set) -> list[tuple[int, str]]:
    """(round, line) of every blocking REVIEW line of the work `mine` in `texts`."""
    out: list[tuple[int, str]] = []
    for t in texts:
        lines = t.splitlines()
        out += [(int(f["round"]), lines[ln - 1]) for ln, f in parse_review_lines(t)[0]
                if work_key(f["work"]) in mine and f["verdict"] == "block"]
    return out


def block_lines(args, root: Path, journal_dir: Path, records: list | None = None) -> list[tuple[int, str]]:
    """The blocks `round_problems` counts, line by line — what attest_evidence reads for
    the blocked code rounds a branch adds (v2.77 `replan`, `class-test`): the duty and
    the round number read one set (`records`, T0). Apart from `round_problems`, whose
    return value its other caller (`_dispatch_codex`) reads as it is."""
    return _block_lines(_texts(root, journal_dir, records),
                        {work_key(w) for w in round_ids(args, root, records)})


def uncommitted_blocks(args, root: Path, journal_dir: Path, records: list) -> list[str]:
    """D-2: a blocking REVIEW line of the work in the worktree that T0 (`records`: the
    committed records plus this attestation's) does not hold is refused by name — it
    was counted silently before, from a file neither committed nor carried. A refusal
    reader (I5): the worktree is read here, never counted."""
    mine = {work_key(w) for w in round_ids(args, root, records)}
    fixed = {line.strip() for _r, line in _block_lines(_texts(root, journal_dir, records), mine)}
    out = []
    for rel, text in record_texts(root, journal_dir=journal_dir) or []:
        view = text if record_kind(rel) in ("journal", None) else readable(text)
        for _r, line in _block_lines([view], mine):
            if line.strip() not in fixed:
                out.append(f"{rel}: `{line.strip()}` is a block of work={args.work} that is neither "
                           f"committed nor carried by this attestation — commit it, or pass {rel} "
                           f"with --with")
    return out


def report_round(value: str) -> int | None:
    m = re.fullmatch(r"r?(\d+)", value.strip(), re.IGNORECASE)
    if m:
        try:
            return int(m[1]) or None
        except ValueError:
            return None
    return None


def _report_claimed_rounds(snap) -> list[int]:
    """Integer rounds >= 1 claimed in the `round:` header of any report file in `snap`."""
    if snap is None:
        return []
    out: list[int] = []
    for f in snap.files:
        if not (riding_report_path(f.rel) and f.data is not None):
            continue
        hdr = report_header(f.data.decode("utf-8", errors="replace"))
        for val in hdr.get("round", []):
            if (round_ := report_round(val)) is not None:
                out.append(round_)
    return out


def _accepted_ids(ids: set[str]) -> list[str]:
    """The ids a round-cap owner line may name: slugs first, longest (the full slug)
    first, then issue forms."""
    return sorted(ids, key=lambda i: (work_key(i) != i, -len(i), i))


def round_problems(args, root: Path, journal_dir: Path, records: list | None = None,
                   *, snapshot=None) -> tuple[int, list[str], list[str]]:
    """(the round to write, notes, refusals). A claim above the count and a
    missing cause are bookkeeping about a review that already ran — notes, since
    a refusal there cost a whole mechanical round downstream and caught nothing.
    A claim below the last blocked round is refused: written as the count, a late
    pass of an old round would outrank the blocks recorded since (refutation).
    (#449) A plan-review pass claiming round >= 2 (via --round or report header)
    is refused before any silent downgrade unless every prior round 1..r-1 is
    attested as a block. After `ROUND_CAP` (3) distinct prior blocking rounds,
    starting a further round requires a cap-bound owner decision (`DECISION
    <YYYY-MM-DD> owner: round-cap work=<id> …`).
    The blocks are those of `records` (T0, D-1), else the worktree's (D-7)."""
    texts = _texts(root, journal_dir, records)
    rids = round_ids(args, root, records)
    mine = {work_key(w) for w in rids}
    # distinct rounds, not lines: several reviewers (lenses) of one round each
    # write their block line — that is one round (observed downstream: 21
    # duplicated block lines would have over-counted)
    blocks = sorted({r for r, _line in _block_lines(texts, mine)})
    # P10.1: phased-issue isolation — read last merged pass exclusively from
    # the integration ref (fail-closed 0). `round` stays strictly monotonic so
    # an earlier merged pass never outranks a later phase's block; only the
    # ROUND_CAP count and plan-review predecessor chain reset after it.
    merged_pass = merged_pass_round(root, mine)
    phase_blocks = [b for b in blocks if b > merged_pass]
    # past the highest block round (and any merged pass round), gaps included (#397)
    counted = max(blocks[-1] if blocks else 0, merged_pass) + 1
    last = phase_blocks[-1] if phase_blocks else None
    notes: list[str] = []
    refusals: list[str] = []
    # P1.6 (#449): check plan-review pass predecessor chain BEFORE silently downgrading --round
    # Key on both `--plan-review` and literal `work=<id>-plan` (matches attest.round_ids & check_review)
    is_plan_review = bool(getattr(args, "plan_review", False) or str(getattr(args, "work", "")).endswith("-plan"))
    plan_chain_refused = False
    if is_plan_review and getattr(args, "verdict", "") == "pass":
        min_round = merged_pass + 1
        claimed_plan = [r for r in _report_claimed_rounds(snapshot) if r > merged_pass and r >= 2]
        if args.round_ is not None and str(args.round_).isdigit() and int(args.round_) >= 2:
            claimed_plan.append(int(args.round_))
        if counted >= 2:
            claimed_plan.append(counted)
        if claimed_plan:
            target_r = max(claimed_plan)
            missing_prior = [k for k in range(min_round, target_r) if k not in set(blocks)]
            if missing_prior:
                plan_chain_refused = True
                refusals.append(
                    f"plan-review pass for work={args.work} claims round {target_r}, but prior "
                    f"blocking round(s) {', '.join(map(str, missing_prior))} are not attested in "
                    f"the journal — attest every prior plan-review block first (or override with "
                    f"--exception)")
    claimed = str(args.round_) if args.round_ is not None else str(counted)
    # the next round, or another reviewer (lens) of the round that just blocked
    allowed = {str(counted)} | ({str(last)} if last is not None else set())
    written = int(claimed) if claimed in allowed else counted
    if claimed not in allowed and not (claimed.isdigit() and int(claimed) > counted):
        refusals.append(
            f"round {args.round_} claimed, but {len(phase_blocks)} blocking round(s) are recorded for "
            f"work={args.work} — this is round {counted}"
            + (f" (or {last}, for another reviewer of that round)" if last is not None else "")
            + "; a verdict on an older round no longer stands against the blocks since — "
            "review the current head")
    elif claimed not in allowed and not plan_chain_refused:
        notes.append(
            f"round {args.round_} claimed, but {len(phase_blocks)} blocking round(s) are recorded for "
            f"work={args.work} — written as round {counted}"
            + (f" (pass --round {last} for another reviewer of that round)" if last is not None else "")
            + "; a re-check after a pass or a rebase keeps the round")
    # P1.4 (#449) + P10.1: after ROUND_CAP (3) distinct prior blocking rounds
    # in the current phase (> merged_pass), starting a new round requires a
    # cap-bound owner decision in the snapshot/plan/journal
    prior_blocks = [b for b in blocks if merged_pass < b < written]
    if len(prior_blocks) >= ROUND_CAP:
        if is_plan_review:
            plain = args.work.removesuffix("-plan")
            cap_ids = {args.work} | round_ids(argparse.Namespace(work=plain), root, records)
        else:
            cap_ids = set(rids)
        if not has_cap_owner_decision(texts, cap_ids):
            # every id the owner line may name, the full slug first (#487: a shortened
            # slug matched none, and the message named one id)
            accepted = _accepted_ids(cap_ids)
            refusals.append(
                f"work={args.work} has {len(prior_blocks)} prior blocking round(s) "
                f"({', '.join(map(str, prior_blocks))}) — reached the {ROUND_CAP}-round cap; "
                f"record `DECISION <YYYY-MM-DD> owner: round-cap work={accepted[0]} …` in the "
                f"plan or journal before starting round {written} (or override with --exception); "
                f"accepted work ids: {', '.join(accepted)}")
    # a cause is read as rendered: a quoted example or a commented line is no cause
    causes = {int(m.group("round")) for t in texts for m in ROOT_CAUSE.finditer(readable(t))
              if work_key(m.group("work")) in mine}
    # the duty is per code round: a plan review owes no ROOT-CAUSE (#487)
    missing = [] if is_plan_review else [r for r in blocks if merged_pass < r < written and r not in causes]
    if missing:
        notes.append(
            "no root cause for the fix of blocking round(s) " + ", ".join(map(str, missing))
            + f" — where owed, record `ROOT-CAUSE work={args.work} round=<r>: <cause> — sites: <sibling sites> — "
            "<path>::<the test that failed before the fix>` (or `… — sites: none — <reason>`) in the "
            "journal or the plan (docs/process/review-checklist.md, round economy)")
    return written, notes, refusals


def artifact_range(args, *, bundle_text: str | None = None
                   ) -> tuple[str | None, str | None, list[str]]:
    """(base, head, problems) from the bundle's `REVIEW_ARTIFACT` line or the flags — an
    input read once, before the snapshot (D-6)."""
    problems: list[str] = []
    base = head = None
    if args.bundle:
        if bundle_text is None:
            data = Path(args.bundle).read_bytes()
            args.bundle_digest = hashlib.sha256(data).hexdigest()
            text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        else:
            text = bundle_text
        args.bundle_requires_form = "form: required" in text.split("\n\n", 1)[0].splitlines()
        m = ARTIFACT_LINE.search(text)
        if not m:
            problems.append(f"no REVIEW_ARTIFACT line in {args.bundle}")
        elif m.group("mode") == "delta":
            problems.append(f"{args.bundle} is an older delta bundle (its base is the last round's "
                            f"head) — rebuild it: a REVIEW binds the whole branch")
        else:
            base, head = m.group("base"), m.group("head")
    # the bundle's own range, kept for resolve_range: the bundle is read once (Neon 9)
    args.bundle_range = (base, head) if base and head else None
    if args.base or args.head:
        if not (args.base and args.head):
            problems.append("--base and --head go together")
        base, head = args.base, args.head
    return base, head, problems


def _form_range_arg(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value.lower() if re.fullmatch(r"[a-fA-F0-9]{4,64}", value) else value


def _report_origin_findings(root: Path, args, carried, head: str | None) -> tuple[list[str], list[str]]:
    from form import Finding, form_observation, required_marker
    from gate_modes_core import form_mode

    findings, notes = [], []
    reports = [(rel, data) for rel, data in carried if data is not None and riding_report_path(rel)]
    targets: set[str] = set()
    if not args.plan_review and not args.exception and args.verdict == "pass" and args.tier in ("2", "3"):
        # The evidence checker requires the carrier to ride alone and reads the old
        # claims from their original attest commit. Keep checking the carrier's digest.
        targets = {links[0] for rel, data in reports if len(links := report_carries(data)) == 1
                   and links[0] != rel}
    for rel, data in reports:
        if rel in targets and not report_carries(data):
            continue
        marked = required_marker(rel, data)
        if args.bundle and getattr(args, "bundle_requires_form", False) and not marked:
            findings.append(Finding("form.report-unmarked", rel, "the bundle requires a form report",
                                    "use form.py report new --bundle on the reviewed bundle"))
        if not marked:
            continue
        if not args.bundle:
            notes.append(f"{rel}: form.bundle-unchecked: no --bundle supplied; using the report's artifact range")
            continue
        header = data.decode("utf-8", errors="replace").splitlines()
        end = next((i for i, line in enumerate(header) if not line.strip()), len(header))
        hashes = [line.partition(":")[2].strip() for line in header[:end]
                  if line.lower().startswith("bundle:")]
        if hashes != [f"sha256={args.bundle_digest}"]:
            findings.append(Finding("form.bundle-mismatch", rel, "the report names different bundle bytes",
                                    "use the reviewed bundle or regenerate with form.py report new --bundle"))
    if findings:
        mode, problems = form_mode(root)
        for problem in problems:
            print(f"attest: note — {problem}", file=sys.stderr)
        if mode == "shadow":
            for finding in findings:
                note = str(finding)
                notes.append(note)
                form_observation(root, entry="attest", mode=mode, work=args.work, head=head,
                                 eligible=True, findings=[note], rel=finding.rel)
            return [], notes
    return [str(finding) for finding in findings], notes


_HEX_PREFIX = re.compile(r"[0-9a-f]{4,63}")
_ARTIFACT_HEADER = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*artifact[*_]*\s*:\s*(.*)$", re.IGNORECASE)


def report_ranges(snap) -> tuple[list[tuple[str, str | None, str | None]], list[str]]:
    """(path, base, head) of every riding review report's `artifact:` header, read from the
    snapshot's checked bytes (#308), and the problems: two `artifact:` lines, a repeated key,
    or a base/head that is no full SHA (T1, R1-4)."""
    out: list[tuple[str, str | None, str | None]] = []
    problems: list[str] = []
    for f in getattr(snap, "files", ()):
        if not (riding_report_path(f.rel) and f.data is not None):
            continue
        heads = []
        for line in _unfenced(f.data.decode("utf-8", errors="replace")).splitlines():
            if not line.strip():
                break
            m = _ARTIFACT_HEADER.match(line)
            if m:
                heads.append(m.group(1))
        if not heads:
            continue
        if len(heads) > 1:
            problems.append(f"{f.rel} carries {len(heads)} `artifact:` lines — one names the reviewed range")
            continue
        pairs = [tok.split("=", 1) for tok in heads[0].split() if "=" in tok]
        keys = [k for k, _v in pairs]
        if len(keys) != len(set(keys)):
            problems.append(f"{f.rel}: its `artifact:` line repeats a key — refused")
            continue
        got = dict(pairs)
        base, head = got.get("base"), got.get("head")
        if base is None and head is None:
            continue
        bad = [k for k, v in (("base", base), ("head", head)) if not (v and GIT_SHA.fullmatch(v))]
        if bad:
            problems.append(f"{f.rel}: its `artifact:` {bad[0]} is no full 40/64-hex SHA — the range "
                            f"the reviewer saw must be named whole")
            continue
        out.append((f.rel, base, head))
    return out, problems


def _full_or_none(root: Path, sha: str | None) -> str | None:
    """A full SHA git resolves to a commit, else None (the evidence stays unknown)."""
    return sha if sha and GIT_SHA.fullmatch(sha) and _commit_id(root, sha) == sha else None


def resolve_range(root: Path, args, rng, snap) -> tuple[str | None, str | None, list[str], list[str]]:
    """(base, head, problems, notes) — T1 (#487): the range bound to what the reviewer saw.
    A unique hex prefix resolves to its commit (the mapping is printed); a ref (`HEAD`, a
    branch) counts only when the bundle or a riding report's `artifact:` names the same
    commit (R1 attack 4: HEAD may hold commits the reviewer never saw). Without flags or
    bundle the report's own header is the range. Every report naming a range agrees on
    base and head. No head is ever taken from HEAD alone."""
    base, head, problems = rng
    problems, notes = list(problems), []
    ranges, header_problems = report_ranges(snap)
    problems += header_problems
    bundle = getattr(args, "bundle_range", None) if args.bundle and not rng[2] else None
    if len({(b, h) for _rel, b, h in ranges}) > 1:
        problems.append("the riding review reports name different ranges ("
                        + "; ".join(f"{rel}: {b[:12]}..{h[:12]}" for rel, b, h in ranges) + ") — one "
                        "attestation binds one reviewed range")
        return base, head, problems, notes
    if base is None and head is None:
        if problems:
            return base, head, problems, notes  # the range's own problem, no `?..?` beside it
        if ranges:
            _rel, base, head = ranges[0]
            notes.append(f"range from {ranges[0][0]}'s artifact: base={base[:12]} head={head[:12]}")
        elif args.verdict == "pass" and args.tier.isascii() and args.tier.isdigit() and int(args.tier) >= 2:
            # where the evidence check needs a range (a block or Tier 0/1 line may go without)
            tip = _commit_id(root, "HEAD")
            try:
                fork = _integration_base(root, tip) if tip else None
            except GitReadError:
                fork = None  # an ambiguous fork point: the hint names its placeholder
            problems.append(
                "no reviewed range — pass --bundle, --base/--head, or a review report with its "
                "`artifact: base=… head=…` header; check that this is the reviewed range, then: "
                f"attest.py … --base {fork[1] if fork else '<fork point>'} --head {tip or '<head>'}")
        return base, head, problems, notes
    confirmed = {"base": {b for _r, b, _h in ranges} | ({bundle[0]} if bundle else set()),
                 "head": {h for _r, _b, h in ranges} | ({bundle[1]} if bundle else set())}
    resolved: dict[str, str | None] = {}
    for key, value in (("base", base), ("head", head)):
        if not value:
            resolved[key] = value
            continue
        full = _commit_id(root, value)
        if GIT_SHA.fullmatch(value) or not full:
            resolved[key] = value  # a full SHA, or nothing git resolves: build_line names it
        elif _HEX_PREFIX.fullmatch(value) and full.startswith(value):
            resolved[key] = full
            notes.append(f"--{key} {value} resolved to {full}")
        elif full in confirmed[key]:
            resolved[key] = full
            notes.append(f"--{key} {value} resolved to {full}, as the review's artifact names it")
        else:
            resolved[key] = value
            problems.append(f"--{key} {value} names {full} — a ref counts only when the bundle or the "
                            f"review report's `artifact:` names the same commit; check it is the "
                            f"reviewed one and pass --{key} {full}")
    base, head = resolved["base"], resolved["head"]
    for rel, b, h in ranges:
        if (b, h) != (base, head):
            problems.append(f"{rel} names the range {b[:12]}..{h[:12]}, this attestation "
                            f"{(base or '?')[:12]}..{(head or '?')[:12]} — attest the range the "
                            f"reviewer saw")
    if bundle and (args.base or args.head) and bundle != (base, head):
        problems.append(f"{args.bundle} names {bundle[0][:12]}..{bundle[1][:12]}, the flags another "
                        f"range — pass one")
    return base, head, problems, notes


def build_line(args, root: Path, journal_dir: Path | None = None,
               rng: tuple[str | None, str | None, list[str]] | None = None, *,
               delta_fork: str | None = None) -> tuple[str, list[str]]:
    """(REVIEW line, problems). Base and head come from the bundle or the flags
    (`artifact_range`, or `rng` as main read it before the snapshot)."""
    base, head, problems = rng if rng is not None else artifact_range(args)
    problems = list(problems)
    fields = [f"work={args.work}", f"tier={args.tier}", f"reviewer={args.reviewer}",
              f"model={args.model}", f"independence={args.independence}",
              f"verdict={args.verdict}", f"round={args.round_}"]
    if base and head and not problems:
        missing = [sha for sha in (base, head) if _git(root, "cat-file", "-e", f"{sha}^{{commit}}") is None]
        if missing:
            problems.append(f"commit {missing[0][:12]} does not exist in this clone — fetch it, "
                            f"or rebuild the bundle here")
        else:
            why = None if delta_fork else full_round_base_problem(root, base, head)
            if why:
                problems.append(why)
            fields += [f"base={base}", f"head={head}"]
            if (getattr(args, "plan_review", False) and args.verdict == "block"
                    and args.tier in ("2", "3") and not getattr(args, "exception", None)):
                fields.append("phase=plan")
            digest = None if delta_fork else canonical_diff_digest(root, base, head)
            if digest:
                fields.append(f"patch={digest}")
    line = "REVIEW " + " ".join(fields)
    # a short SHA that resolves names the one to pass (#332); an ambiguous one names none
    full = {key: _commit_id(root, sha) for key, sha in (("base", base), ("head", head)) if sha}
    parsed, malformed = parse_review_lines(line)
    for _ln, msg in malformed:
        key = msg.split(" ", 1)[0]
        hint = f" — use the full SHA {full[key]}" if full.get(key) and "SHA" in msg else ""
        problems.append(f"malformed: {msg}{hint}")
    # the gate's own arithmetic (#418): a line the gate rejects is never written
    problems += [f"independence: {problem}" for _ln, f in parsed
                 for problem in independence_problems(int(f["tier"]), f["verdict"],
                                                      f["independence"].split(","))]
    return line, problems




def blocked_round_at(root: Path, args: argparse.Namespace, head: str) -> int | None:
    """The round of a blocking REVIEW line of the work (`round_ids`) on this head —
    another lens already blocked the round this review is a lens of — or None. "This head"
    is the line's own head, or one only attest commits, pure archive commits and the cost
    commit before the archive (v2.94 E2) lie above (`_attest_commit`, `_archive_only`,
    `_cost_only`), as a lens built after the first lens's attest
    commit — or after the plan's own archive commit (#308) — sees it. Rebuilt in the v2.77
    cross-model review (round 3): a rule over paths read the reviewed plan as bookkeeping,
    or the records an attest commit carries as content."""
    mine = {work_key(w) for w in round_ids(args, root)}
    attests: list[str] = []  # head, then each first parent while the commit is an attest commit
    at = head
    while len(attests) < 100:
        attests.append(at)
        try:
            parents = _git_out(root, "rev-list", "--parents", "-n", "1", at).decode().split()[1:]
        except ValueError:
            break  # git cannot tell: this head alone
        if len(parents) != 1 or not (_attest_commit(root, parents[0], at, mine)
                                     or _archive_only(root, parents[0], at)
                                     or _cost_only(root, parents[0], at)):
            break
        at = parents[0]
    rounds = [int(f["round"]) for t in _texts(root, root / JOURNAL_DIR) for _ln, f in parse_review_lines(t)[0]
              if f["verdict"] == "block" and f.get("head") in attests and work_key(f["work"]) in mine]
    return max(rounds) if rounds else None


def _attest_commit(root: Path, parent: str, commit: str, mine: set) -> bool:
    """Is `commit` over `parent` an attest commit of the work `mine`: it adds a REVIEW line
    of the work and changes nothing else than reports and journal (`.process-work/`, plans
    aside) and records appended to a plan (`check_review.records_only`, as attest `--with`
    lets them ride), the plan moved to the archive by `--archive` included? A plan changed
    in its content, added or deleted is a fix, and so is a commit without a REVIEW line — a
    decision answering a block included. Unreadable is no."""

    def plan(rel: str) -> bool:
        return record_kind(rel) in (*PLAN_KINDS, "plan-archive")

    try:
        status = _git_out(root, "diff", "--name-status", "-z", "--no-renames", parent, commit).decode().split("\0")
        changes = dict(zip(status[1::2], status[0::2]))  # path -> A|D|M|T
        pairs = [(rel, rel) for rel, kind in changes.items() if kind == "M" and plan(rel)]
        # an older `attest --archive` (v2.77, still in history) moved the plan it appended
        # to: the deleted plan and its archived copy pair by the archive rule, never by
        # git's rename guess (round 5)
        pairs += [(rel, archive_rel(rel)) for rel, kind in changes.items() if kind == "D" and plan(rel)]
        paired = {p for pair in pairs for p in pair}
        for rel in changes:
            if rel in paired:
                continue
            if plan(rel) or not rel.startswith(".process-work/"):
                return False  # a plan added or deleted unpaired, or a path outside bookkeeping
        for old, new in pairs:
            if changes.get(new) != ("M" if new == old else "A") or not plan(new):
                return False
            before = _git_out(root, "show", f"{parent}:{old}").decode("utf-8")
            after = _git_out(root, "show", f"{commit}:{new}").decode("utf-8")
            if not records_only(before, after):
                return False

        def lines(rev: str, rel: str) -> Counter[str]:
            try:
                return Counter(_git_out(root, "show", f"{rev}:{rel}").decode("utf-8", errors="replace").splitlines())
            except ValueError:
                return Counter()  # not there at that side
        # the lines the commit adds, counted per path and per archive pair: a moved plan adds
        # none of its old lines, a lens line equal to one already there still counts (round 6)
        sides = pairs + [(rel, rel) for rel in changes if rel not in paired]
        added = "\n".join((sum((lines(commit, new) - lines(parent, old) for old, new in sides), Counter()))
                          .elements())
    except (ValueError, UnicodeDecodeError):
        return False
    return any(work_key(f["work"]) in mine for _ln, f in parse_review_lines(added)[0])


def _archive_only(root: Path, parent: str, commit: str) -> bool:
    """Is `commit` over `parent` a pure archive commit (#308, design §10): every change a
    pair `D rel` + `A archive_rel(rel)` of a plan with the same blob, nothing else? The
    archive is a commit of its own after the attestation; it adds no line and changes no
    plan, so the round another lens blocked stays this head's. A plan changed on the way
    is a fix. Unreadable is no."""
    try:
        status = _git_out(root, "diff", "--name-status", "-z", "--no-renames", parent, commit).decode().split("\0")
        changes = dict(zip(status[1::2], status[0::2]))  # path -> A|D|M|T
        moved = [rel for rel, kind in changes.items()
                 if kind == "D" and record_kind(rel) in PLAN_KINDS and archive_rel(rel) != rel]
        if not moved or len(changes) != 2 * len(moved):
            return False
        for rel in moved:
            dest = archive_rel(rel)
            if changes.get(dest) != "A":
                return False
            if _git_out(root, "rev-parse", f"{parent}:{rel}") != _git_out(root, "rev-parse", f"{commit}:{dest}"):
                return False
    except ValueError:
        return False
    return True


def _cost_only(root: Path, parent: str, commit: str) -> bool:
    """Is `commit` over `parent` the cost commit `finish --apply` writes before the archive
    commit (v2.94 E2): it adds COST lines (`check_review.COST_LINE`) to journal files and
    nothing else — no other line, blank lines aside, no line removed, no path outside the
    journal? Narrow on purpose: a commit adding any other journal record (a decision, a
    note) would carry a block across it. Unreadable is no."""
    try:
        status = _git_out(root, "diff", "--name-status", "-z", "--no-renames", parent, commit).decode().split("\0")
        changes = dict(zip(status[1::2], status[0::2]))  # path -> A|D|M|T
        if not changes:
            return False
        costs = 0
        for rel, kind in changes.items():
            if kind not in ("A", "M") or not (rel.startswith(f"{JOURNAL_DIR}/") and rel.endswith(".md")):
                return False
            after = Counter(_git_out(root, "show", f"{commit}:{rel}").decode("utf-8").splitlines())
            before = (Counter(_git_out(root, "show", f"{parent}:{rel}").decode("utf-8").splitlines())
                      if kind == "M" else Counter())
            if before - after:
                return False  # a line removed or changed
            for line in (after - before).elements():
                if line.strip() and not COST_LINE.match(line):
                    return False
                costs += bool(line.strip())
    except (ValueError, UnicodeDecodeError):
        return False
    return costs > 0


class _Refused(Exception):
    """A refusal inside the write phase: HEAD and unrelated staged files stay unchanged."""


def _git_run(root: Path, *args: str, env: dict | None = None, data: bytes | None = None
             ) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True,
                          env=env or git_environment(), check=False)


def _write_phase(root: Path, snap, target_rel: str, target_bytes: bytes, message: str,
                 commit: bool, index_too: bool = True) -> bool:
    """Append the validated REVIEW line to `target_rel` and, when `index_too` is set,
    stage only the attestation's paths (`target_rel` + `--with`) and optionally commit
    them via `git commit --only -- <paths>` (preserving unrelated staged files and
    running git's native commit hooks)."""
    try:
        return _write_phase_steps(root, snap, target_rel, target_bytes, message, commit, index_too)
    except _Refused as why:
        print(f"attest: REFUSED — {why}", file=sys.stderr)
        if _OBS is not None:
            _OBS["problems"] = [str(why)]
        return False


def _index_entries(root: Path, rels: list[str]) -> dict[str, str]:
    """path -> the oid its index entry holds now (no entry: absent)."""
    out = _git_run(root, "--literal-pathspecs", "ls-files", "-s", "-z", "--", *rels).stdout
    entries: dict[str, str] = {}
    for raw in out.decode("utf-8", "surrogateescape").split("\0"):
        meta, _tab, path = raw.partition("\t")
        if path and len(meta.split()) == 3:
            entries[path] = meta.split()[1]
    return entries


def _changed_since_snapshot(root: Path, files, target_rel: str, target_bytes: bytes) -> str | None:
    """The first path whose worktree bytes are not what the attestation checked (the
    `--with` records) and writes (today's shard), or None."""
    for f in files:
        want = target_bytes if f.rel == target_rel else f.data
        if want is None:
            continue
        try:
            if (root / f.rel).read_bytes() != want:
                return f.rel
        except OSError:
            return f.rel
    return None


def _take_back(path: Path, before: bytes | None) -> None:
    """Undo the append: the shard as the snapshot held it (none: removed)."""
    try:
        if before is None:
            path.unlink()
        else:
            with path.open("r+b") as fh:
                fh.truncate(len(before))
    except OSError:
        pass


def _write_phase_steps(root: Path, snap, target_rel: str, target_bytes: bytes, message: str,
                       commit: bool, index_too: bool) -> bool:
    root_p = Path(os.path.realpath(root))
    if index_too:
        if not snap.old:
            raise _Refused("no HEAD to attest onto — nothing written")
        if _rev(root_p, "HEAD^{commit}") != snap.old:
            raise _Refused("HEAD moved since the snapshot (another commit) — nothing written; rerun attest")
        lock = _git_run(root_p, "rev-parse", "--git-path", "index.lock").stdout.decode().strip()
        if lock and (root_p / lock).exists():
            raise _Refused(f"git's index is locked ({lock}: another git process) — nothing written; "
                           f"rerun attest when it is done")
        # `git add` refuses an ignored path yet stages the others: refuse before the first write
        ignored = _git_run(root_p, "check-ignore", "--",  # takes paths, not pathspecs
                           *[f.rel for f in snap.files if f.blob or f.rel == target_rel])
        if ignored.returncode == 0:
            first = ignored.stdout.decode(errors="replace").splitlines()[0]
            raise _Refused(f"{first} is ignored by git (.gitignore) — `git add` would not stage it; "
                           f"nothing written")
        now = _index_entries(root_p, [f.rel for f in snap.files])
        for f in snap.files:
            if now.get(f.rel) != f.index:
                raise _Refused(f"{f.rel} was staged anew after the snapshot — foreign work in the index; "
                               f"nothing written")
    for f in snap.files:
        why = _link_problem(root_p, f.rel)
        if why:
            raise _Refused(f"{why} — nothing written")
        if f.rel != target_rel and f.data is not None and (
                not (root_p / f.rel).is_file() or (root_p / f.rel).read_bytes() != f.data):
            raise _Refused(f"{f.rel} changed after the snapshot — nothing written; rerun attest")
    target = next(f for f in snap.files if f.rel == target_rel)
    target_path = root_p / target_rel
    if target.data is None:
        if target_path.exists():
            raise _Refused(f"{target_rel} appeared after the snapshot — nothing written; rerun attest")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(target_bytes)
    else:
        if not target_path.is_file() or target_path.read_bytes() != target.data:
            raise _Refused(f"{target_rel} changed after the snapshot — nothing written; rerun attest")
        with target_path.open("ab") as fh:
            fh.write(target_bytes[len(target.data):])
    if not index_too:
        return True
    staged_rels = [f.rel for f in snap.files if f.blob or f.rel == target_rel]
    # `:(literal)` per path: a record named `r[1].md` must not stage `r1.md` beside it
    # (the global --literal-pathspecs would reach the commit hooks through the environment)
    literal = [f":(literal){rel}" for rel in staged_rels]
    add = _git_run(root_p, "add", "--", *literal)
    if add.returncode:
        why = add.stderr.decode(errors="replace").strip() or f"exit {add.returncode}"
        _take_back(target_path, target.data)
        if _OBS is not None:
            _OBS["problems"] = [f"git add failed ({why})"]
        print(f"attest: REFUSED — git add failed ({why}); the line is taken back out of "
              f"{target_rel} — git may have staged some paths before it failed: check "
              f"`git status`, then rerun attest", file=sys.stderr)
        return False
    if not commit:
        return True
    # `git commit --only` records the worktree's bytes: they must be the checked ones
    moved = _changed_since_snapshot(root_p, snap.files, target_rel, target_bytes)
    if moved:
        if _OBS is not None:
            _OBS["outcome"] = "written-uncommitted"
        print(f"attest: REFUSED — {moved} changed while attest wrote; the attestation is staged, "
              f"nothing committed — check {moved} and rerun attest", file=sys.stderr)
        return False
    res = _git_run(root_p, "commit", "--only", "-m", message, "--", *literal)
    if res.returncode:
        if _OBS is not None:
            _OBS["outcome"] = "written-uncommitted"
        said = (res.stdout + res.stderr).decode(errors="replace").strip()
        if said:
            print(said, file=sys.stderr)
        paths = " ".join(staged_rels)
        print(f"attest: git commit failed — the attestation is written and staged, nothing committed; "
              f"finish with: git commit -m \"{message}\" -- {paths}", file=sys.stderr)
        return False
    return True


def review_delta_fork(root: Path, base: str, head: str, *, tier: int | None, verdict: str,
                      plan_review: bool) -> str | None:
    """The policy fork for a possible Tier 2 code-pass delta on a resolved range."""
    if tier != 2 or verdict != "pass" or plan_review:
        return None
    try:
        integration = _integration_base(root, head, lagging=False)
    except GitReadError:
        return None  # build_line reports the ordinary range problem
    return integration[1] if integration and integration[1] != base else None


def _without(snap, rels: set[str]):
    """The snapshot without the files `rels` names (its trees and records unchanged)."""
    return dataclasses.replace(snap, files=tuple(f for f in snap.files if f.rel not in rels)) if rels else snap


def _amendments(args, root: Path, journal_dir: Path, snap, rng, head: str) -> set[str]:
    """C6, armed at the integration target: the riding reports that amend the standing
    block's report (`amendment_rels`). Unarmed, or no code round: none — the base."""
    if args.plan_review or snap.records_T0 is None:
        return set()
    if blocker_field_armed(trusted_policy(root, None, head or None)) is not True:
        return set()
    records = snap.records_T0
    return amendment_rels(
        root, carried=snap.carried, keys={work_key(w) for w in round_ids(args, root, records)},
        blocks=block_lines(args, root, journal_dir, records), head=head or _commit_id(root, "HEAD") or None,
        base=_full_or_none(root, rng[0]), jrel=snap.jrel, old=snap.old)


def _blocker_field(args, root: Path, journal_dir: Path, records, snap, record: dict, rng, trusted,
                   counted: int, amend: set[str] = frozenset()) -> list[str]:
    """C6, armed at a trusted ref: a block is written and its blockers without the field are
    named; a pass whose riding report has one is refused; a later round is held while the
    standing block's report lacks it."""
    armed = blocker_field_armed(trusted)
    if armed is None:
        print(f"attest: note — blocker field: {trusted.problem}", file=sys.stderr)
        return []
    if not armed:
        return []
    out: list[str] = []
    for rel, data in snap.carried:
        if data is None or not rel.endswith(".md") or not riding_report_path(rel) or rel in amend:
            continue  # a review report of this round only, never a plan, a shard or an amendment
        for problem in blocker_field_problems(data.decode("utf-8", "replace")):
            if args.verdict == "pass":
                out.append(f"{rel}: {problem} (review_evidence.blocker_red_field)")
            else:
                print(f"attest: note — {rel}: {problem}", file=sys.stderr)
    out += blocker_hold_problems(
        root, keys={work_key(w) for w in round_ids(args, root, records)},
        blocks=block_lines(args, root, journal_dir, records), round_=counted,
        head=record.get("head") or _full_or_none(root, rng[1]) or _commit_id(root, "HEAD") or None,
        base=record.get("base") or _full_or_none(root, rng[0]), carried=snap.carried, jrel=snap.jrel,
        old=snap.old)
    return out


_OBS: dict | None = None


def _main() -> int:
    ap = argparse.ArgumentParser(description="write a computed, validated REVIEW line")
    ap.add_argument("--work", required=True)
    ap.add_argument("--tier", required=True)
    ap.add_argument("--reviewer", default="fresh-agent")
    ap.add_argument("--model", required=True)
    ap.add_argument("--independence", required=True)
    ap.add_argument("--verdict", required=True)
    ap.add_argument("--round", default=None, dest="round_",
                    help="optional: another reviewer of the last blocked round; a round above the count "
                         "of recorded blocks is written as the counted one, one below the last block "
                         "is refused")
    ap.add_argument("--plan-review", action="store_true",
                    help="a review of the plan, not the code: counted apart as work=<id>-plan")
    ap.add_argument("--exception", help="an owner's override, recorded as REVIEW-EXCEPTION with what it overrides")
    ap.add_argument("--bundle")
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--note", help="prose paragraph written above the line")
    ap.add_argument("--commit", action="store_true",
                    help="one commit of the line and the --with records; without it they are "
                         "staged, the commit named")
    ap.add_argument("--with", dest="with_", action="append", metavar="PATH",
                    help="another record of this round (its review report, the plan) — staged and "
                         "committed with the line")
    ap.add_argument("--journal-dir", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("root", nargs="?", default=str(ROOT))
    args = ap.parse_args(namespace=_OBS["args"] if _OBS is not None else None)
    args.work = args.work.strip()
    args.base, args.head = _form_range_arg(args.base), _form_range_arg(args.head)
    root = Path(args.root).resolve()
    if _OBS is not None:
        _OBS["root"] = root
    journal_dir = Path(args.journal_dir) if args.journal_dir else Path(JOURNAL_DIR)
    if not journal_dir.is_absolute():
        journal_dir = root / journal_dir
    refused = journal_dir_problem(root, journal_dir)
    if refused:
        if _OBS is not None:
            _OBS.update(outcome="refused", problems=[refused])
        print(f"attest: REFUSED — nothing written:\n  - {refused}", file=sys.stderr)
        return 1
    # lexical on purpose: `snapshot` checks every component before any read, so a
    # symlink in `--journal-dir` (or the default) cannot be hidden by dereferencing
    target = _journal_target(root, journal_dir)
    # D-6: the range (an input), then the one snapshot this attestation fixes — `old`
    # first, the file set read through checked descriptors, E and T0 (design §4) — and
    # only then the count, the line, the evidence and the refusals, all from it
    rng = artifact_range(args)
    head = _commit_id(root, rng[1]) if rng[1] else ""
    if _OBS is not None:
        _OBS["head"] = head
    with_files = [root / rel for rel in args.with_ or []]
    snap = snapshot(root, target, with_files, journal_dir, head=head or None)
    # C6 armed: an amended report of the standing block rides for the hold alone — the
    # current round's range, rounds, bundle and evidence read `cur`, the rest `snap`
    amend = _amendments(args, root, journal_dir, snap, rng, head)
    cur = _without(snap, amend)
    # T1: the range bound to what the reviewer saw — the report's range from the snapshot's
    # checked bytes, then E rebuilt at the resolved head from the same files
    base_r, head_r, range_problems, range_notes = resolve_range(root, args, rng, cur)
    rng = (base_r, head_r, range_problems)
    for note in range_notes:
        print(f"attest: note — {note}", file=sys.stderr)
    resolved_head = _commit_id(root, head_r) if head_r else ""
    if _OBS is not None:
        _OBS["head"] = resolved_head
    if resolved_head and resolved_head != snap.head:
        snap = with_head(root, snap, resolved_head)
        cur = _without(snap, amend)
    records = snap.records_T0
    if records is None or snap.records_E is None:
        # unknown is no "no records" (design §7): a symlink or submodule as a record or
        # as a directory records lie under, or a tree git cannot read
        print("attest: REFUSED — nothing written:", file=sys.stderr)
        problems = [*snap.problems, "the records of the snapshot cannot be read — a symlink or submodule "
                    "is committed as a record or as a directory records lie under (or git cannot read "
                    "the tree); replace it by the file or directory itself"]
        if _OBS is not None:
            _OBS.update(outcome="refused", problems=problems)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    suffix_refusal = ""
    if args.plan_review:
        # after the snapshot, against its plans (T2, #487): `-plan` appended once; a plan
        # whose own id ends in `-plan` keeps its review apart from its code (refutation)
        args.work, suffix_note, suffix_refusal = plan_review_work(args.work, root, records)
        if suffix_note:
            print(f"attest: note — {suffix_note}", file=sys.stderr)
    counted, round_notes, round_issues = round_problems(
        args, root, journal_dir, records, snapshot=cur)
    round_issues += work_problems(args, root, records)  # an owner exception overrides it too
    round_issues += [suffix_refusal] if suffix_refusal else []
    if args.plan_review and not suffix_refusal:
        try:
            if committed_plan_caps(root, snap.old, work=args.work, jrel=snap.jrel):
                round_issues.append(
                    "plan review capped — build: revise the plan and use the existing steward "
                    "handoff to report planned (or log an owner --exception)")
        except GitReadError as exc:
            round_issues.append(f"cannot determine whether another plan round is allowed: {exc}")
    args.round_ = counted
    delta_fork = None
    if (not args.exception and not range_problems and base_r and GIT_SHA.fullmatch(base_r)
            and resolved_head):
        delta_fork = review_delta_fork(root, base_r, resolved_head,
                                       tier=2 if args.tier == "2" else None,
                                       verdict=args.verdict, plan_review=args.plan_review)
    line, problems = build_line(args, root, journal_dir, rng, delta_fork=delta_fork)
    # the evidence a Tier 2+ pass must show (attest_evidence.py), read at the
    # range the line names — known only once build_line has it
    record = next((f for _ln, f in parse_review_lines(line)[0]), {})
    plain = args.work.removesuffix("-plan") if args.plan_review else args.work
    from form import form_findings

    from form import verdict_mismatch

    carried, carried_problems = snap.carried, list(snap.problems)
    for rel, data in carried:
        if data is not None:
            carried_problems += form_findings(rel, data)
            # the pre-submit check: a mismatch is named, never refused (a block always stands)
            if (rel.endswith(".md") and record_kind(rel) is None  # a review report, never a plan or shard
                    and rel not in amend and (note := verdict_mismatch(data.decode("utf-8", "replace"), args.verdict))):
                print(f"attest: note — verdict mismatch in {rel}: {note}", file=sys.stderr)
    origin_problems, origin_notes = _report_origin_findings(root, args, cur.carried, resolved_head or None)
    carried_problems += origin_problems
    for note in origin_notes:
        print(f"attest: note — {note}", file=sys.stderr)
    origin_code = {"code": origin_notes[0]} if origin_notes else {}
    family: dict = {}
    evidence = evidence_problems(
        root, work=args.work, ids=round_ids(argparse.Namespace(work=plain), root, records),
        tier=int(args.tier) if args.tier.isascii() and args.tier.isdigit() else 0,
        verdict=args.verdict, independence=args.independence,
        # T4 (#487): the resolved range, also when the line has other problems — a
        # malformed field must not mask the evidence refusals behind "range unreadable"
        base=record.get("base") or _full_or_none(root, rng[0]),
        head=record.get("head") or _full_or_none(root, rng[1]),
        plan_review=args.plan_review, model=args.model,
        reports=[],  # the snapshot's files under the reports' home (gather, lexical)
        # a plan review asks no code round's records
        blocks=None if args.plan_review else block_lines(args, root, journal_dir, records),
        journal_dir=journal_dir, snapshot=cur, round_=counted, family=family,
        exception=bool(args.exception), delta_fork=delta_fork)
    # #267: every pass at tier 1+, a range or none — beside the evidence, never inside it;
    # the policy at the reviewed base and the integration tip (C2's trusted lookup)
    # (a delta review's line base is the branch's own commit: its fork point is the reviewed base)
    trusted_base = delta_fork or record.get("base") or _full_or_none(root, rng[0])
    trusted = trusted_policy(root, trusted_base, record.get("head") or _full_or_none(root, rng[1]))
    floor, floor_notes = review_floor_problems(
        root, tier=int(args.tier) if args.tier.isascii() and args.tier.isdigit() else 0,
        verdict=args.verdict, model=args.model, plan_review=args.plan_review,
        base=trusted_base, trusted=trusted)
    evidence += floor
    for note in floor_notes:
        print(f"attest: note — {note}", file=sys.stderr)
    evidence += _blocker_field(args, root, journal_dir, records, snap, record, rng, trusted, counted, amend)
    if family.get("rewrite") and not args.exception:
        # T7: a same-family lens beside a recorded cross-model lens of this tree — attest
        # writes what was measured, not what was declared; no skip line is owed
        args.independence = ",".join("single-family" if t == "cross-model" else t
                                     for t in args.independence.split(","))
        line, problems = build_line(args, root, journal_dir, rng, delta_fork=delta_fork)
        record = next((f for _ln, f in parse_review_lines(line)[0]), {})
    if delta_fork and evidence:
        ordinary_problem = full_round_base_problem(root, base_r, resolved_head)
        if ordinary_problem:
            problems.append(ordinary_problem)
    round_issues += uncommitted_blocks(args, root, journal_dir, records)
    exception_note = ""
    if args.exception:
        # always written: an owner exception that trips no rule here (a round
        # beyond the cap) must be countable too, never lost in silence
        named = round_issues + round_notes + evidence
        overrides = "; ".join(named) if named else "no attest rule tripped"
        exception_note = (f"REVIEW-EXCEPTION work={args.work} round={counted}: "
                          f"{args.exception} (overrides: {overrides})")
        round_issues = round_notes = evidence = []
    for note in round_notes:
        print(f"attest: note — {note}", file=sys.stderr)
    problems = round_issues + problems + evidence + carried_problems + with_problems(args, root, snap)
    if args.note and any(ln.lstrip().startswith("REVIEW") for ln in args.note.splitlines()):
        problems.append("the note carries REVIEW-looking lines — the validated line is the "
                        "only REVIEW writer")
    if problems:
        if _OBS is not None:
            _OBS.update(outcome="refused", problems=problems)
        print("attest: REFUSED — nothing written:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    total_blocks = (len({r for r, _line in block_lines(args, root, journal_dir, records)} | {counted})
                    if args.verdict == "block" else 0)
    print(line)
    if args.dry_run:
        print(f"attest: dry run — would append to {target.relative_to(root) if target.is_relative_to(root) else target}")
        _fix_streak_notes(root, args.verdict)
        _block_notes(args, written=False, total_blocks=total_blocks)
        if _OBS is not None:
            _OBS.update(outcome="would-write", **origin_code)
        return 0
    # what the evidence check read is what this attestation writes: the checked bytes,
    # never a fresh read after the validation (R4 TOCTOU)
    target_rel, target_old = carried[0]
    appended = ""
    if not target_old:
        appended += f"# {dt.date.today().isoformat()}\n\n"
    if exception_note:
        appended += exception_note + "\n\n"
    if args.note:
        appended += args.note.rstrip() + "\n\n"
    appended += line + "\n"
    size = size_line(root, record, plan_review=args.plan_review)
    if size:
        appended += size + "\n"
    fam = _family_record(args, record, family)
    if fam:
        appended += fam + "\n"
    target_bytes = (target_old or b"") + appended.encode("utf-8")
    message = f"docs: attest {args.work} round {args.round_}"
    # one write phase (design §8): only the attestation's own paths — anything else staged
    # stays staged (refutation: a staged source file rode along into this commit); without
    # flags the line alone, through the checked descriptor (R-1)
    staged = bool(args.commit or args.with_)
    if not _write_phase(root, snap, target_rel, target_bytes, message, commit=args.commit,
                        index_too=staged):
        if _OBS is not None and _OBS.get("outcome") != "written-uncommitted":
            _OBS.update(outcome="refused", code="write-failed")
        return 1
    print(f"attest: appended to {_shown(root, target)}")
    _fix_streak_notes(root, args.verdict)
    _block_notes(args, written=True, total_blocks=total_blocks)
    if args.commit:
        print(f"attest: committed: {message}")
    elif staged:
        print(f'attest: staged — commit with: git commit -m "{message}"')
    if _OBS is not None:
        _OBS.update(outcome="written", **origin_code)
    return 0


def main() -> int:
    """Observe the attempt without substituting a verdict or changing the CLI result."""
    global _OBS
    try:
        import observe_events
        from attest_codes import classify
    except Exception:  # an optional observer cannot change the verdict
        observe_events = None
    observation = {"args": argparse.Namespace(), "root": ROOT}
    _OBS = observation if observe_events is not None else None
    try:
        return _main()
    except SystemExit as exc:
        if exc.code == 2:
            observation.update(outcome="usage", code="usage", problems=["usage"])
        elif exc.code != 0:
            observation.update(outcome="error", code="unclassified", exception=type(exc).__name__)
        raise
    except BaseException as exc:
        observation.update(outcome="error", code="unclassified", exception=type(exc).__name__)
        raise
    finally:
        _OBS = None
        if observe_events is not None and "outcome" in observation:
            args = observation["args"]
            problems = observation.get("problems", [])
            try:
                observe_events.append(observation["root"], {
                    "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "kind": "attest",
                    "outcome": observation["outcome"],
                    "mode": ("dry-run" if getattr(args, "dry_run", False) else
                             "commit" if getattr(args, "commit", False) else "stage"),
                    "work": getattr(args, "work", None),
                    "head": observation.get("head") or None,
                    "plan_review": getattr(args, "plan_review", False),
                    "round": getattr(args, "round_", None),
                    "tier": getattr(args, "tier", None),
                    "n_problems": len(problems),
                    "first_problem": problems[0][:240] if problems else None,
                    "codes": ([classify(observation["code"])] if "code" in observation else
                              [classify(problem) for problem in problems]),
                    **({"exception": observation["exception"]} if "exception" in observation else {}),
                })
            except Exception:
                # The observation sink is best effort, even on an already failing invocation.
                pass


def _family_record(args, record: dict, family: dict) -> str | None:
    """The FAMILY line after a Tier 2+ pass (T7, #478): the measured families, bound to
    work, round, tier, base and the head's evidence tree — computed, never a flag. None
    under an owner's exception (its pass is no measured lens), for a block, or where the
    range or the tree is unknown."""
    if args.exception or record.get("verdict") != "pass" or not record.get("tier", "").isdigit() \
            or int(record["tier"]) < 2 or not (record.get("base") and record.get("head")) \
            or not family.get("tree"):
        return None
    return family_line(work=record["work"], round_=record["round"], tier=record["tier"],
                       base=record["base"], head=record["head"], tree=family["tree"],
                       authors=family.get("authors") or (), reviewer=family.get("reviewer"),
                       rel=family.get("relation", "unknown"))


def _block_notes(args, *, written: bool, total_blocks: int = 0) -> None:
    """What a code review's block leaves the fix to record (#332): the round the
    ROOT-CAUSE (and from the second block the REPLAN) line names, and, once the block is
    written, what the pass will ask. A plan review owes neither. Once a work reaches
    `ROUND_CAP` (3) blocking rounds, both code and plan reviews warn that the next
    round requires a cap-bound owner decision (#449)."""
    if args.verdict != "block":
        return
    if total_blocks >= ROUND_CAP:
        print(f"attest: note — work={args.work} reached {total_blocks} blocking round(s) "
              f"(round-cap={ROUND_CAP}): before starting the next round, get an owner decision "
              f"and record `DECISION <YYYY-MM-DD> owner: round-cap work={args.work} …` in the "
              f"plan or journal", file=sys.stderr)
    if args.plan_review:
        return
    r = args.round_
    if not written:
        print(f"attest: note — this is round {r}: write ROOT-CAUSE where owed (and REPLAN from the second "
              f"block) with round={r}", file=sys.stderr)
        return
    print("attest: note — where full evidence is owed, the pass needs one `AC-<id>: <path>::<test>` line per criterion in the "
          f"report. Where owed, write the ROOT-CAUSE line with `red_evidence.py --work {args.work} --round {r} --before <ref> "
          "--cause … --sites … -- <test command>`", file=sys.stderr)


def _fix_streak_notes(root: Path, verdict: str) -> None:
    """A block is where the next patch gets stacked: rules 4/6 ask their
    structural question there (check_fix_streak owns the note; never blocks)."""
    if verdict != "block":
        return
    try:
        found = fix_streak_notes(root) or []
    except (OSError, ValueError):
        return
    for note in found:
        print(note, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
