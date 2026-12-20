#!/usr/bin/env python3
"""plan_quality: the plan-quality checks, blocking, on dev-process's own plans (U8).

Maintainer tool, not shipped. Rendered projects run the same checks from the template in
shadow and arm them per project (`plan_quality.*`); this repository runs them armed on its own
plans under `docs/analysis/` and their fix rounds (MAINTAINING.md, "Weg einer Änderung"):

    uv run tools/plan_quality.py facts   <plan> --base <fork>      # before the plan review
    uv run tools/plan_quality.py fix     <plan> --blocked <commit> --report <review.md>
                                                                   # before each round after a block
    uv run tools/plan_quality.py ac-base <plan> --base <ref> [--only AC-16,AC-17]
                                                                   # before the code review

- `facts`: anchors in "Current state" against the `Base:` commit (a path is also tried
  under `template/scripts/process/` and `template/`, the short form these plans use),
  which must be `--base` (the comparison commit the plan is admitted against: a stale
  `Base:` fails); each `[assumption]` names a spike or DECISION, no open `DECISION NEEDED`.
- `fix`: `fix_check.py`'s armed check on this plan: no `AC-<id>` or task id of the plan
  at the blocked commit is gone at HEAD without a strike or a `REPLAN … rebuild` naming
  it; each test the plan's new `ROOT-CAUSE` lines name stands and runs green (`uv run
  pytest`); a blocking review report (`--report`) that names a test needs one named.
  Each blocker of that report (a `sev=blocker` FINDING line or a `**BLOCKER` item) ends
  its title with `— red: <path>::<test>` or `— no red test: <one sentence>` (C6); the
  mode prints `blockers <n>, naming a test <m>` (m counts `red:` clauses only).
- `ac-base`: each criterion's test fails at the merge base with an assertion and passes
  at HEAD, run with `uv run pytest`; the plan is read at HEAD. The plan's AC table under
  `## Acceptance and independent enforcement` is read as the criteria section. No
  criterion found is a failure, never an OK.

An invalid `plan_quality` block in `docs/process/plan-structure.local.json` fails every mode.

Exit 1 on any finding.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "template/scripts/process"))
PREFIXES = ("", "template/scripts/process/", "template/")
STACK = {"name": "dev-process", "paths": ["tests/**"], "tests": ["tests/**"], "cwd": ".",
         "runner": ["uv", "run", "pytest", "-q", "{paths}"], "full": None, "timeout": 1800.0}


def facts(root: Path, rel: str, text: str, base: str) -> list[str]:
    import check_plan_structure as cps
    found = cps.plan_facts(root, rel, text, admission=base, prefixes=PREFIXES)
    return found.findings + found.signals + cps.open_decisions([(rel, text)])


def fix(root: Path, rel: str, blocked: str, report: str | None) -> list[str]:
    import fix_check
    found = fix_check.check(root, blocked=blocked, block_report=report, run=True, paths=(rel,),
                            stacks=[STACK], rewrite=normalized).findings
    if report is not None:
        import attest_evidence
        n, red = attest_evidence.blocker_counts(report)
        print(f"blockers {n}, naming a test {red}", file=sys.stderr)
        found += [f"blocker field: {p}" for p in attest_evidence.blocker_field_problems(report)]
    return found


# this repository's plans title their criteria section so; the shared parser reads it as one
_AC_HEADING = re.compile(r"^## Acceptance and independent enforcement[ \t]*$", re.MULTILINE)


def normalized(text: str) -> str:
    return _AC_HEADING.sub("## Acceptance criteria", text)


def ac_base(root: Path, rel: str, base: str, only: set[str]) -> list[str]:
    import ac_base as acb
    shown = subprocess.run(["git", "-C", str(root), "show", f"HEAD:{rel}"], capture_output=True, text=True)
    if shown.returncode != 0:
        return [f"{rel} is not committed at HEAD — nothing measured"]
    text = normalized(shown.stdout)
    keys = {x.removeprefix("AC-") for x in only} if only else None
    results = acb.measure(root, text, base=base, cfg={"stacks": [STACK]}, keys=keys)
    if not results:
        return [f"{rel}: no criterion found{' of ' + ', '.join(sorted(only)) if only else ''} — nothing measured"]
    for line in acb.lines(results):
        print(f"ac-base: {line}", file=sys.stderr)
    return acb.lines(acb.holds(results))


def main(argv: list[str]) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="plan_quality.py", description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=("facts", "fix", "ac-base"))
    p.add_argument("plan")
    p.add_argument("--blocked")
    p.add_argument("--base")
    p.add_argument("--report", help="fix: the blocking review report")
    p.add_argument("--only", default="", help="ac-base: the criteria to measure, e.g. AC-16,AC-17")
    p.add_argument("--root", default=str(REPO))
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    rel = Path(a.plan).resolve().relative_to(root).as_posix()
    text = (root / rel).read_text(encoding="utf-8")
    if a.mode == "fix" and not a.blocked or a.mode != "fix" and not a.base:
        p.error(f"{a.mode} needs {'--blocked' if a.mode == 'fix' else '--base'}")
    report = Path(a.report).read_text(encoding="utf-8") if a.report else None
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    import check_plan_structure as cps
    if (problem := cps.plan_quality_at(root, "HEAD")[1]):
        # the maintainer route runs armed; a broken policy block is a failure, never a shadow
        found = [f"plan-quality policy: {problem}"]
    else:
        found = (facts(root, rel, text, a.base) if a.mode == "facts" else fix(root, rel, a.blocked, report)
                 if a.mode == "fix" else ac_base(root, rel, a.base, only))
    for line in found:
        print(line)
    print(f"plan-quality {a.mode}: {'FAILED' if found else 'OK'}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
