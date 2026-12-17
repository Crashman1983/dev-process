#!/usr/bin/env python3
"""plan_quality: the plan-quality checks, blocking, on dev-process's own plans (U8).

Maintainer tool, not shipped. Rendered projects run the same checks from the template in
shadow and arm them per project (`checks.*`); this repository runs them armed on its own
plans under `docs/analysis/` and their fix rounds (MAINTAINING.md, "Weg einer Änderung"):

    uv run tools/plan_quality.py facts   <plan>                    # before the plan review
    uv run tools/plan_quality.py fix     <plan> --blocked <commit> # before each round after a block
    uv run tools/plan_quality.py ac-base <plan> --base <ref>       # before the code review

- `facts`: anchors in "Current state" against the `Base:` commit (a path is also tried
  under `template/scripts/process/` and `template/`, the short form these plans use),
  each `[assumption]` names a spike or DECISION, no open `DECISION NEEDED`.
- `fix`: no `AC-<id>` or task id of the plan at the blocked commit is gone at HEAD
  without a strike or a `REPLAN … rebuild` naming it.
- `ac-base`: each criterion's test fails at the merge base with an assertion and passes
  at HEAD, run with `uv run pytest`.

Exit 1 on any finding.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "template/scripts/process"))
PREFIXES = ("", "template/scripts/process/", "template/")
STACK = {"name": "dev-process", "paths": ["tests/**"], "tests": ["tests/**"], "cwd": ".",
         "runner": ["uv", "run", "pytest", "-q", "{paths}"], "full": None, "timeout": 1800.0}


def facts(root: Path, rel: str, text: str) -> list[str]:
    import check_plan_structure as cps
    found = cps.plan_facts(root, rel, text, prefixes=PREFIXES)
    return found.findings + found.signals + cps.open_decisions([(rel, text)])


def fix(root: Path, rel: str, text: str, blocked: str) -> list[str]:
    import fix_check
    shown = subprocess.run(["git", "-C", str(root), "show", f"{blocked}:{rel}"], capture_output=True, text=True)
    if shown.returncode != 0:
        return [f"{rel} cannot be read at {blocked} — the fix is unchecked"]
    return fix_check.dropped_ids({rel: shown.stdout}, {rel: text}, blocked)


def ac_base(root: Path, text: str, base: str) -> list[str]:
    import ac_base as acb
    return acb.lines(acb.holds(acb.measure(root, text, base=base, cfg={"stacks": [STACK]})))


def main(argv: list[str]) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="plan_quality.py", description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=("facts", "fix", "ac-base"))
    p.add_argument("plan")
    p.add_argument("--blocked")
    p.add_argument("--base")
    p.add_argument("--root", default=str(REPO))
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    rel = Path(a.plan).resolve().relative_to(root).as_posix()
    text = (root / rel).read_text(encoding="utf-8")
    if a.mode == "fix" and not a.blocked or a.mode == "ac-base" and not a.base:
        p.error(f"{a.mode} needs {'--blocked' if a.mode == 'fix' else '--base'}")
    found = (facts(root, rel, text) if a.mode == "facts" else fix(root, rel, text, a.blocked)
             if a.mode == "fix" else ac_base(root, text, a.base))
    for line in found:
        print(line)
    print(f"plan-quality {a.mode}: {'FAILED' if found else 'OK'}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
