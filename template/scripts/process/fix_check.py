#!/usr/bin/env python3
"""fix_check — a fix may not create the next round's blocker (U8.1).

    fix_check.py --blocked <commit> [--head REF] [--report PATH] [--armed] [root]

Run against the standing block's reviewed artifact (its REVIEW line's `head=`), at the
repair-to-review boundary (`dispatch.py start --phase review`) and in every bundle
`make_review_bundle.py` builds while a block stands:

(a) **Dropped ids** — an `AC-<id>` (`attest_evidence.criteria_rows`, all three proof
    formats) or a task id (`check_plan_structure.task_ids`) of a plan or `tasks.md` at
    the blocked commit that its successor at the fix head (same path, else its Git
    rename) no longer names. An id moved into an artifact the fix adds is kept; an
    unrelated plan naming the same id is no successor. Declared removals, read in the
    successor only, cover only the ids they name: a struck criterion (`struck — …`,
    `moved to #N`), a task marked `struck:` or `moved: #N`, and a `REPLAN … rebuild`
    line naming the id. `sites: none` keeps its own meaning — no code defect — and
    excuses no id.
(b) **Named tests** — each test the round's new `ROOT-CAUSE` lines name stands at head
    (`attest_evidence.test_status`) and, where asked, runs green there (the stack runner,
    as `ac_base.py` runs it). A round whose blocking report names a test and whose
    ROOT-CAUSE lines name none (a `sites: none` round aside) is a finding.
(c) **Signals**, never blocking: files the fix changes outside the findings' and the
    ROOT-CAUSE sites' files, a changed `## Transitions` section, a plan that lost half
    its lines or headings (possible truncation).

Shadow by default (notes). `plan_quality.fix_check` in `docs/process/plan-structure.local.json`,
read at the integration ref, arms (a) and (b): the start is refused and the bundle is not
built. An artifact that cannot be read is a finding when armed (fail closed). Stdlib only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from attest_evidence import (  # noqa: E402  (one reading of criteria and tests)
    _NAMES_A_TEST, AC_ID, DEFAULTS, ac_key, claimed_tests, criteria_rows, test_status)
from check_plan_structure import _TASK_ID, _quoted_blank, task_ids  # noqa: E402
from check_review import (  # noqa: E402
    PLANS_ACTIVE, REPLAN_LINE, ROOT_CAUSE_LINE, SPECS_DIR, _git_bytes, _verdict_key,
    _verdict_rank, latest_verdicts, parse_review_lines, readable, root_cause_parts)
from markdown_read import headings  # noqa: E402

ARTIFACT_DIRS = (PLANS_ACTIVE, SPECS_DIR)


class Report(NamedTuple):
    findings: list[str]  # hold when armed
    signals: list[str]  # never hold


def _show(root: Path, ref: str, rel: str) -> str | None:
    out = _git_bytes(root, "show", f"{ref}:{rel}")
    return None if out is None else out.decode("utf-8", errors="replace")


def _artifact(rel: str) -> bool:
    if not rel.endswith(".md") or rel.rsplit("/", 1)[-1].startswith("design-"):
        return False
    if rel.startswith(PLANS_ACTIVE + "/"):
        return True
    parts = rel.split("/")
    return len(parts) == 3 and parts[0] == SPECS_DIR and parts[2] in ("plan.md", "tasks.md")


def _artifacts(root: Path, ref: str) -> dict[str, str] | None:
    listed = _git_bytes(root, "ls-tree", "-r", "-z", "--name-only", ref, "--", *ARTIFACT_DIRS)
    if listed is None:
        return None
    out = {}
    for rel in (p.decode("utf-8", "surrogateescape") for p in listed.split(b"\0") if p):
        if _artifact(rel):
            text = _show(root, ref, rel)
            if text is None:
                return None
            out[rel] = text
    return out


def ids_of(text: str) -> dict[str, int]:
    """`AC-<id>` and task id → line, of one artifact."""
    out: dict[str, int] = {}
    for row in criteria_rows(_quoted_blank(text)):
        if row.key and not row.malformed:
            out.setdefault(f"AC-{row.key}", row.line)
    for tid, (line, _settled) in task_ids(text).items():
        out.setdefault(tid, line)
    return out


def declared(texts: list[str]) -> set[str]:
    """The ids a removal names: struck criteria, settled tasks, ids in a REPLAN rebuild."""
    out: set[str] = set()
    for text in texts:
        plain = _quoted_blank(text)
        out |= {f"AC-{row.key}" for row in criteria_rows(plain) if row.struck and row.key}
        out |= {tid for tid, (_line, settled) in task_ids(text).items() if settled}
        for m in REPLAN_LINE.finditer(plain):
            if m["mode"] != "rebuild":
                continue
            out |= {f"AC-{ac_key(a)}" for a in AC_ID.finditer(m.group(0))}
            out |= {t["id"] for t in re.finditer(r"(?<![\w-])(?P<id>[A-Z]{1,3}\d+(?:\.\d+)?)(?![\w.])",
                                                  m["text"]) if _TASK_ID.match(t["id"])}
    return out


def successors(root: Path, blocked: str, head: str) -> dict[str, str]:
    """old path → new path of the artifacts Git sees renamed between the two commits."""
    out = _git_bytes(root, "diff", "-M", "-z", "--name-status", blocked, head, "--", *ARTIFACT_DIRS)
    parts = [p.decode("utf-8", "surrogateescape") for p in (out or b"").split(b"\0")]
    renamed, i = {}, 0
    while i < len(parts) - 1:
        status = parts[i]
        if status.startswith(("R", "C")):
            renamed[parts[i + 1]] = parts[i + 2]
            i += 3
        else:
            i += 2
    return renamed


_ISSUE_LEAD = re.compile(r"^(?:\d{4}-\d{2}-\d{2}-)?(?P<n>\d+)(?:-|$)")


def work_of(rel: str, text: str = "") -> object:
    """The work item of an artifact: a Spec Kit folder; the plan's declared `issue:` (a
    declaration that names no issue: the artifact alone); only when nothing is declared,
    the issue number after the file's date, else its name without the date."""
    from check_review import ISSUE_DECL, issue_key, ref_token  # noqa: PLC0415
    parts = rel.split("/")
    if parts[0] == SPECS_DIR and len(parts) == 3:
        return f"spec:{parts[1]}"
    decl = ISSUE_DECL.search(readable(text))
    if decl:
        key = issue_key(ref_token(decl.group(1)))
        return key if key is not None else ("only", rel)
    stem = parts[-1].removesuffix(".md")
    m = _ISSUE_LEAD.match(stem)
    return (None, int(m['n'])) if m else re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem)


def dropped_ids(before: dict[str, str], after: dict[str, str], blocked: str,
                renamed: dict[str, str] | None = None) -> list[str]:
    """Findings for ids of each artifact of `before` that its successor at `after` (the
    same path, else its Git rename) no longer names and no removal in that successor
    declares. An id another artifact of the same work item (`work_of`) gains in the fix
    is moved, once per gain; an artifact that already named the id is no successor."""
    from collections import Counter  # noqa: PLC0415
    renamed = renamed or {}
    source = {new: old for old, new in renamed.items()}
    # ids each artifact of `after` gained in the fix, by work item — each takes in one lost
    # id of the same work item; an unrelated work's plan gaining the same id covers nothing
    gained: Counter[tuple[str, str]] = Counter()
    for rel, text in after.items():
        gained.update((work_of(rel, text), i) for i in set(ids_of(text)) - set(ids_of(before.get(source.get(rel, rel), ""))))
    out = []
    for rel, text in sorted(before.items()):
        succ = after.get(rel, after.get(renamed.get(rel, ""), ""))
        present, excused = set(ids_of(succ)), declared([succ])
        for ident, line in sorted(ids_of(text).items(), key=lambda kv: kv[1]):
            if ident in present or ident in excused:
                continue
            if gained[(work_of(rel, text), ident)] > 0:  # moved within its work item
                gained[(work_of(rel, text), ident)] -= 1
                continue
            out.append(f"{rel}:{line}: {ident} stood at the blocked artifact {blocked[:12]} and is gone "
                       f"at the fix head — restore it, strike it with a reason, or name it in a "
                       f"`REPLAN … rebuild` line")
    return out


def _root_causes(root: Path, ref: str, paths: tuple[str, ...] | None = None) -> set[str] | None:
    """The ROOT-CAUSE lines at `ref`: the records', or (`paths`) those files' own."""
    import check_review  # noqa: PLC0415
    texts = (check_review.record_texts(root, ref=ref) if paths is None
             else [(rel, t) for rel in paths if (t := _show(root, ref, rel)) is not None])
    if texts is None:
        return None
    return {m.group(0).strip() for _rel, t in texts for m in ROOT_CAUSE_LINE.finditer(readable(t))}


def _sections(text: str, title: str) -> dict[str, str]:
    lines = text.splitlines()
    marks = headings(text)
    out = {}
    for i, h in enumerate(marks):
        if h.text.lower().startswith(title):
            end = next((n.lineno - 1 for n in marks[i + 1:] if n.level <= h.level), len(lines))
            out[h.text] = "\n".join(lines[h.lineno:end]).strip()
    return out


def _signals(root: Path, blocked: str, head: str, before: dict[str, str], after: dict[str, str],
             known: str) -> list[str]:
    out = []
    names = _git_bytes(root, "diff", "-z", "--name-only", blocked, head)
    changed = [p.decode("utf-8", "surrogateescape") for p in (names or b"").split(b"\0") if p]
    wide = [p for p in changed if not p.startswith(".process-work/") and not _artifact(p)
            and p not in known and p.rsplit("/", 1)[-1] not in known]
    if wide:
        out.append(f"fix spread: {len(wide)} file(s) outside the findings' and ROOT-CAUSE sites' files — "
                   + ", ".join(wide[:5]))
    for rel, text in sorted(before.items()):
        now = after.get(rel)
        if now is None:
            continue
        if _sections(text, "transitions") != _sections(now, "transitions"):
            out.append(f"{rel}: the Transitions section changed in the fix — the reviewer reads it again")
        if (len(now.splitlines()) * 2 < len(text.splitlines())
                or len(headings(now)) * 2 < len(headings(text))):
            out.append(f"{rel}: lost half its lines or headings since {blocked[:12]} — possible truncation")
    return out


def _same_work(a: str, b: str) -> bool:
    return _verdict_key(a.removesuffix("-plan")) == _verdict_key(b.removesuffix("-plan"))


def check(root: Path, *, blocked: str, head: str = "HEAD", block_report: str | None = None,
          policy: dict | None = None, run: bool = False, paths: tuple[str, ...] | None = None,
          stacks: list[dict] | None = None, work: str | None = None, round_: str | None = None,
          rewrite=None) -> Report:
    """The fix since `blocked` (the standing block's reviewed commit) up to `head`.
    `paths`: compare these files only and read their ROOT-CAUSE lines (a repository
    without the process journal); `stacks`: the runners, else `testing.local.json`'s;
    `work`/`round_`: only the ROOT-CAUSE lines of the blocked work and round count;
    `rewrite`: applied to each artifact's text before it is read."""
    policy = policy or DEFAULTS

    def read(ref: str) -> dict[str, str] | None:
        if paths is None:
            return _artifacts(root, ref)
        texts = {rel: _show(root, ref, rel) for rel in paths}
        if None in texts.values():
            return None
        return {rel: rewrite(t) for rel, t in texts.items()} if rewrite else texts
    before, after = read(blocked), read(head)
    if before is None or after is None:
        return Report([f"the plans at {blocked[:12]} or {head} cannot be read — the fix is unchecked"], [])
    findings = dropped_ids(before, after, blocked, successors(root, blocked, head))
    new, old = _root_causes(root, head, paths), _root_causes(root, blocked, paths)
    if new is None or old is None:
        return Report(findings + ["the ROOT-CAUSE records cannot be read — the named tests are unchecked"], [])
    tests: list[tuple[str, str]] = []
    no_code = False
    sites_text = ""
    for line in sorted(new - old):
        m = ROOT_CAUSE_LINE.match(line)
        if not m or work and not _same_work(m["work"], work) or round_ and m["round"] != str(round_):
            continue
        _cause, sites, named = root_cause_parts(m["text"])
        if sites is not None and sites.lower().startswith("none"):
            no_code = True
            continue
        sites_text += f" {sites or ''} {named}"
        tests += claimed_tests(named)
    for file, name in tests:
        why = test_status(root, head, file, name, policy)
        if why:
            findings.append(f"named test {file}::{name}: {why}")
    signals: list[str] = []
    if run and tests and not any(f.startswith("named test") for f in findings):
        ran, signals = _run_green(root, head, tests, stacks)
        findings += ran
    if block_report and _NAMES_A_TEST.search(block_report) and not tests and not no_code:
        findings.append("the blocking review names a test, the fix's ROOT-CAUSE lines name none")
    known = f"{block_report or ''} {sites_text}"
    return Report(findings, signals + _signals(root, blocked, head, before, after, known))


def _run_green(root: Path, head: str, tests: list[tuple[str, str]],
               stacks: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """(findings, signals): each named test runs green at head through the stack runner
    (`ac_base`'s run, pytest only); a test of another runner is not run — a finding."""
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    import ac_base  # noqa: PLC0415
    import red_evidence  # noqa: PLC0415
    import test_select  # noqa: PLC0415
    import testing_config  # noqa: PLC0415
    if stacks is None:
        stacks = (testing_config.config_at(root, head) or {}).get("stacks") or []
    tmp = Path(tempfile.mkdtemp(prefix="fix-check-"))
    tree = tmp / "head"
    out: list[str] = []
    signals: list[str] = []
    try:
        if ac_base._git(root, "worktree", "add", "--detach", "-q", str(tree), head).returncode != 0:
            return [f"no worktree at {head} — the named tests did not run"], []
        red_evidence._link_dependencies(root, tree)
        for n, (file, name) in enumerate(tests):
            stack = test_select._stack_of(stacks, file)
            if stack is None:
                out.append(f"named test {file}::{name}: no test stack runs it")
                continue
            if not test_select._uses_pytest(stack):
                out.append(f"named test {file}::{name} not run: runner unsupported")
                continue
            _code, outcomes, problem = ac_base._run_side(tree, stack, file, tmp / f"{n}.xml")
            occ, why = ac_base._one(outcomes, file, name, stack["cwd"]) if not problem else (None, problem)
            if occ is None or occ.state != red_evidence.PASSED:
                out.append(f"named test {file}::{name} is not green at head: {why or occ.state}")
        return out, signals
    finally:
        ac_base._git(root, "worktree", "remove", "--force", str(tree))
        ac_base._git(root, "worktree", "prune")
        shutil.rmtree(tmp, ignore_errors=True)


def standing_block(root: Path, works: set[str], *, plan: bool, tip: str = "HEAD") -> dict | None:
    """The standing `block` of `works` at `tip` (the plan review's `<id>-plan` with
    `plan`), read from the journal like `dispatch._standing_review`; None when none
    stands or the journal cannot be read."""
    import check_review  # noqa: PLC0415
    plain = [w for w in works if w and not w.endswith("-plan")]
    keys = ({_verdict_key(f"{p}{w}-plan") for w in plain for p in ("", *(("#",) if w.isdigit() else ()))}
            if plan else {_verdict_key(w) for w in plain})
    texts = check_review.record_texts(root, ("journal",), ref=tip)
    if not texts:
        return None
    fields = [f for _rel, t in texts for _ln, f in parse_review_lines(t)[0]]
    standing = latest_verdicts(fields, canonical=True)
    winner = max((standing[k] for k in keys if k in standing), key=_verdict_rank, default=None)
    return winner if winner is not None and winner["verdict"] == "block" else None


def gate(root: Path, block: dict | None, *, head: str = "HEAD", block_report: str | None = None,
         armed: bool | None = None, run: bool = True) -> tuple[bool, Report, str]:
    """(armed, report, why armed) of the fix against a standing block; an empty report
    without one. The named tests run only when armed and `run` (a dry run runs none).
    Only the block's own work and round count; no single report bound to the block
    (`block_report` None: missing or ambiguous) is a finding — it holds when armed."""
    if not block or not block.get("head"):
        return False, Report([], []), ""
    why = ""
    if armed is None:
        import check_plan_structure  # noqa: PLC0415
        armed, why = check_plan_structure.check_armed(root, "fix_check")
    result = check(root, blocked=block["head"], head=head, block_report=block_report, run=armed and run,
                   work=block.get("work"), round_=block.get("round"))
    if block_report is None:
        result.findings.append("no single committed review report is bound to the standing block — "
                               "the fix cannot be checked against it")
    return armed, result, why


def main(argv: list[str]) -> int:
    import argparse  # noqa: PLC0415
    p = argparse.ArgumentParser(prog="fix_check.py", description=__doc__.split("\n\n")[0])
    p.add_argument("root", nargs="?", default=".")
    p.add_argument("--blocked", required=True, help="the commit the blocking review read")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--report", help="the blocking review's report file")
    p.add_argument("--armed", action="store_true", help="block as if `plan_quality.fix_check` were armed")
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    report = Path(a.report).read_text(encoding="utf-8", errors="replace") if a.report else None
    armed, result, why = gate(root, {"head": a.blocked}, head=a.head, block_report=report,
                              armed=True if a.armed else None)
    for s in result.signals:
        print(f"fix-check: signal: {s}")
    for f in result.findings:
        print(f"fix-check: {'FAILED' if armed else 'note (shadow)'}: {f}", file=sys.stderr)
    if why:
        print(f"fix-check: plan-quality policy — {why}", file=sys.stderr)
    return 1 if armed and result.findings else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
