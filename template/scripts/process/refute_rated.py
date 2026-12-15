#!/usr/bin/env python3
"""refute_rated — the refuter's report, rated by the reviewer, as `refute_line.py` counts it.

    refute_rated.py REPORT --rate "<label>: <BLOCKER|MAJOR|MINOR> <NEW|PRE-EXISTING>" …
                    [-o OUT] [root]

The refuter reports what it saw and no severity (`docs/process/refute.md`):

    SCENARIO <label>: HELD
    SCENARIO <label>: CONFIRMED — <input, path, observed result>
    PATTERN: <the shared cause and its one owner, or "no common cause">

The reviewer weighs each CONFIRMED scenario and rates it by its unchanged label. This
tool renders the rated file — every scenario in `refute_line.py`'s grammar, the PATTERN
line kept, the original named with its digest — beside the report (default
`<report>.rated.md`), and leaves the original as it is. It refuses a CONFIRMED scenario
without a rating, a rating that names no CONFIRMED scenario or names one twice, a
refuter line that already carries a severity, and a report without a scenario or a
PATTERN line. The unchanged `refute_line.py` then counts the rated file into the plan's
REFUTE line; it refuses the unrated report. Stdlib only.

The refuter's report lives at `.process-work/reviews/<work>-refute-r<round>.md`
(optionally dated); `reports` finds those of a plan at a commit — the supervised review
binds the newest one at start (`_dispatch_codex.prepare_review`).
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
# one grammar: the writer's own markup lead, scenario start and PATTERN line
from refute_line import _LEAD, PATTERN, SCENARIO_START  # noqa: E402
from check_review import readable  # noqa: E402

REVIEWS = ".process-work/reviews"
SEVERITIES = ("BLOCKER", "MAJOR", "MINOR")
ORIGINS = ("NEW", "PRE-EXISTING")
UNRATED = re.compile(_LEAD + r"SCENARIO[*_]*\s+(?P<label>.+?)\s*:\s*[*_]*(?:(?P<held>HELD)|(?P<confirmed>CONFIRMED))"
                     r"(?![\w-])[*_]*\s*(?P<rest>.*)$")
RATED_ALREADY = re.compile(r"^[—–-]?\s*(?:BLOCKER|MAJOR|MINOR)\b")
RATING = re.compile(r"^\s*(?P<label>.+?)\s*:\s*(?P<severity>BLOCKER|MAJOR|MINOR)\s+(?P<origin>NEW|PRE-EXISTING)\s*$")
RATING_FORM = "`<label>: <BLOCKER|MAJOR|MINOR> <NEW|PRE-EXISTING>`"
NAME = re.compile(r"^(?:\d{4}-\d{2}-\d{2}-)?(?P<work>.+)-refute-r(?P<round>\d+)\.md$")


def _key(label: str) -> str:
    return " ".join(label.split()).lower()


def parse(text: str) -> tuple[list[dict], str | None, list[str]]:
    """(scenarios, the PATTERN line, problems) of an unrated refuter report, read as it
    renders. Each scenario: label, held, rest (what the refuter observed)."""
    scenarios: list[dict] = []
    problems: list[str] = []
    seen: set[str] = set()
    lines = readable(text).splitlines()
    for i, line in enumerate(lines, start=1):
        if not SCENARIO_START.match(line):
            continue
        m = UNRATED.match(line)
        if not m:
            problems.append(f"line {i}: not `SCENARIO <label>: HELD` or `SCENARIO <label>: CONFIRMED — …`: "
                            f"{line.strip()}")
            continue
        if m.group("confirmed") and RATED_ALREADY.match(m.group("rest")):
            problems.append(f"line {i}: the refuter writes no severity — the reviewer rates: {line.strip()}")
            continue
        key = _key(m.group("label"))
        if key in seen:
            problems.append(f"line {i}: scenario {m.group('label')!r} reported twice")
            continue
        seen.add(key)
        rest = re.sub(r"^[*_]*\s*[—–-]?\s*", "", m.group("rest")).strip()
        scenarios.append({"label": m.group("label").strip("*_ "), "held": bool(m.group("held")), "rest": rest})
    pattern = next((ln.strip() for ln in lines if PATTERN.match(ln)), None)
    if not scenarios and not problems:
        problems.append("no SCENARIO line — the report says nothing that can be rated")
    if pattern is None:
        problems.append("no `PATTERN: …` line — the brief asks for the shared cause (or \"no common cause\")")
    return scenarios, pattern, problems


def confirmed(text: str) -> list[str]:
    """The labels a reviewer must rate (the CONFIRMED scenarios), or [] for an unreadable report."""
    scenarios, _pattern, problems = parse(text)
    return [] if problems else [s["label"] for s in scenarios if not s["held"]]


def ratings(lines: list[str], labels: list[str]) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """({label key: (severity, origin)}, problems): exactly one rating per CONFIRMED label."""
    want = {_key(x): x for x in labels}
    got: dict[str, tuple[str, str]] = {}
    problems: list[str] = []
    for raw in lines:
        m = RATING.match(raw)
        if not m:
            problems.append(f"{raw!r} is not {RATING_FORM}")
            continue
        key = _key(m.group("label"))
        if key not in want:
            problems.append(f"{m.group('label')} names no CONFIRMED scenario of the report")
        elif key in got:
            problems.append(f"{m.group('label')} is rated twice")
        else:
            got[key] = (m.group("severity"), m.group("origin"))
    problems += [f"{label} is CONFIRMED and has no rating" for key, label in want.items() if key not in got]
    return got, problems


def render(text: str, rates: list[str], source: str, refuted: str | None = None) -> tuple[str, list[str]]:
    """(the rated file's text, problems) — nothing is rendered while a problem stands.
    `refuted`: the range the refuter saw (`refuted: base=… head=… gate_sha256=…`)."""
    scenarios, pattern, problems = parse(text)
    if problems:
        return "", problems
    got, problems = ratings(rates, [s["label"] for s in scenarios if not s["held"]])
    if problems:
        return "", problems
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    out = [f"refute-rated: from `{source}` sha256={digest}", *([refuted] if refuted else []), ""]
    for s in scenarios:
        if s["held"]:
            out.append(f"SCENARIO {s['label']}: HELD" + (f" {s['rest']}" if s["rest"] else ""))
        else:
            sev, origin = got[_key(s["label"])]
            out.append(f"SCENARIO {s['label']}: CONFIRMED {sev} {origin} — {s['rest'] or 'see the original'}")
    out += ["", pattern or ""]
    return "\n".join(out) + "\n", []


def rated_path(report: str) -> str:
    """Where the rated file of `report` goes: beside it."""
    return report[: -len(".md")] + ".rated.md" if report.endswith(".md") else report + ".rated.md"


def reports(root: Path, ref: str, binds) -> list[tuple[int, str]]:
    """The refuter reports at `ref` whose work id `binds` accepts, as (round, path), newest
    round last. A git failure reads as none: the attest refuses an unrefuted pass anyway."""
    r = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{REVIEWS}"], cwd=root,
                       capture_output=True, text=True, check=False)
    found = []
    for name in r.stdout.splitlines() if r.returncode == 0 else []:
        m = NAME.match(name)
        if m and not name.endswith(".rated.md"):
            dated = re.match(r"^(\d{4}-\d{2}-\d{2}-)", name)
            works = {m.group("work"), *([dated.group(1) + m.group("work")] if dated else [])}
            if any(binds(w) for w in works):
                found.append((int(m.group("round")), f"{REVIEWS}/{name}"))
    return sorted(found)


def plan_reports(root: Path, ref: str, plan: str) -> list[tuple[int, str]]:
    """The refuter reports at `ref` bound to exactly `plan` (code review r1, ruling 6): the
    report's work id must resolve to this one plan through the work resolver attest uses
    (`attest_evidence.work_plan`) and be no key of another plan at `ref` (the keys
    `ui_evidence.shared_plan_keys` compares) — an issue two sibling plans declare binds
    neither, so one report never clears both; each binds its report by its slug."""
    import check_review  # noqa: PLC0415
    import ui_evidence  # noqa: PLC0415
    from attest_evidence import work_plan  # noqa: PLC0415 — attest_evidence imports the gate stack

    try:
        plans = ui_evidence.regular_plans(root, ref, own_rel=plan)
    except ui_evidence.GitFailed:
        return []

    def keys(path: str, text: str) -> set:  # the keys `ui_evidence.shared_plan_keys` compares
        ids = check_review._plan_work_ids(check_review.plan_stem(path), check_review._unfenced(text),
                                          include_dedated=True)
        slugs, issues = check_review.plan_report_keys(path, text)
        return {check_review.work_key(i) for i in ids} | set(slugs) | set(issues)

    others = set().union(*(keys(p, t) for p, t in plans.items() if p != plan))
    cache: dict[str, bool] = {}

    def binds(work: str) -> bool:
        if work not in cache:
            try:
                state, rel = work_plan(root, work, ref)
                shared = check_review.work_key(work) in others or check_review.DATE_PREFIX.sub("", work) in others
            except (ValueError, OSError):
                state, rel, shared = "unreadable", "", True
            cache[work] = state == "ok" and rel == plan and not shared
        return cache[work]
    return reports(root, ref, binds)


REFUTED = re.compile(r"^refuted: base=(?P<base>\S+) head=(?P<head>\S+) gate_sha256=(?P<gate>[0-9a-f]{64})$", re.M)


def gate_digest(root: Path, base: str, ref: str) -> str | None:
    """The gate delta of base..ref: each gate-path file the range changes, with its blob at
    `ref` (or `deleted`), hashed — a later gate change on the branch changes it. None: git
    cannot tell."""
    from check_review import is_gate_path  # noqa: PLC0415

    r = subprocess.run(["git", "diff", "--name-only", "--no-renames", base, ref], cwd=root,
                       capture_output=True, text=True, check=False)
    if r.returncode:
        return None
    rows = []
    for rel in sorted(p for p in r.stdout.splitlines() if p and is_gate_path(p)):
        blob = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{ref}:{rel}"], cwd=root,
                              capture_output=True, text=True, check=False)
        rows.append(f"{rel} {blob.stdout.strip() if blob.returncode == 0 else 'deleted'}")
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def refuted_head(root: Path, ref: str, report: str) -> str | None:
    """The commit that last wrote the report at `ref`: what the refuter saw."""
    r = subprocess.run(["git", "log", "-1", "--format=%H", ref, "--", report], cwd=root,
                       capture_output=True, text=True, check=False)
    return r.stdout.strip() or None if r.returncode == 0 else None


def stale(root: Path, rated_text: str, head: str) -> bool:
    """Does the rated file's refuted range no longer cover the gate delta at `head` (from the
    same base)? A rated file without a `refuted:` line (before this check) is read as it was."""
    m = REFUTED.search(rated_text)
    if m is None:
        return False
    now = gate_digest(root, m.group("base"), head)
    return now is None or now != m.group("gate")


def refuted_range(root: Path, report: str, base: str | None) -> tuple[str | None, str]:
    """(the `refuted:` line, refusal) for a committed report (code review r1, ruling 6): the
    range the refuter saw — base, the commit that last wrote the report, the gate digest. A
    gate change after it is a revision the refuter never saw: refused. An uncommitted report
    or an unresolvable base gets no line (attest reads such a rated file as before)."""
    seen = refuted_head(root, "HEAD", report)
    if seen is None:
        return None, ""
    if base is None:
        from check_review import GitReadError, merge_base  # noqa: PLC0415
        try:
            base = merge_base(root, "HEAD")
        except GitReadError:
            base = None
        if base is None:
            return None, ""
    then, now = gate_digest(root, base, seen), gate_digest(root, base, "HEAD")
    if then is None or then != now:
        return None, (f"the gate code changed after `{report}` was written ({seen[:12]}): it covers a "
                      "revision the refuter never saw — run a new refute round")
    return f"refuted: base={base} head={seen} gate_sha256={then}", ""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="render the refuter's report rated by the reviewer")
    ap.add_argument("report", help="the refuter's report (it stays as it is)")
    ap.add_argument("--rate", action="append", default=[], metavar="RATING",
                    help=f"one per CONFIRMED scenario: {RATING_FORM}")
    ap.add_argument("-o", "--out", help="default: <report>.rated.md beside it")
    ap.add_argument("--base", help="the integration base of the refuted range (default: the branch's fork point)")
    ap.add_argument("root", nargs="?", default=str(ROOT))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    report = Path(args.report)
    report = report if report.is_absolute() else root / report
    try:
        text = report.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"refute_rated: cannot read: {exc}", file=sys.stderr)
        return 2
    try:
        source = report.resolve().relative_to(root).as_posix()
    except ValueError:
        source = report.as_posix()
    refuted, why = refuted_range(root, source, args.base)
    if why:
        print(f"refute_rated: {why}", file=sys.stderr)
        return 1
    rated, problems = render(text, args.rate, source, refuted)
    if problems:
        for p in problems:
            print(f"refute_rated: {p}", file=sys.stderr)
        return 1
    out = Path(args.out) if args.out else Path(rated_path(str(report)))
    out = out if out.is_absolute() else root / out
    out.write_text(rated, encoding="utf-8")
    try:
        print(out.resolve().relative_to(root).as_posix())
    except ValueError:
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
