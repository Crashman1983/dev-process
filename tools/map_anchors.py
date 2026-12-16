#!/usr/bin/env python3
"""map_anchors: every protection-map row's named anchor exists (structural rebuild, AC-8).

Maintainer tool, not shipped. It reads the "Protection map" section of a release plan and
checks, for every table row, the last column ("where the protection lives now"):

- a row with an empty last column is named (a row with no location stops the removal);
- every named test (`tests/x.py::test_y`, `x.py::test_y`, or `::test_y` after a file
  named earlier in the same cell, else in any test file) is defined;
- every named file (`rules/x.md`, `attest.py`, `cc/report.md:22`) exists in the template
  or the repository, and a `:line` lies inside it.

It checks anchors only. Whether the anchor protects what the row says (the original
failure, the same reader, equivalent enforcement) is judged by the reviews and the refute.

    uv run tools/map_anchors.py docs/analysis/<plan>.md
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# the abbreviations the plan's row headers define
ABBREV = {"cc/": ".claude/commands/", "cp/": ".github/prompts/", "mrb:": "make_review_bundle.py:",
          "rc:": "review-checklist.md:", "ov:": "overlays.md:"}
_CODE = re.compile(r"`([^`]+)`")
_TEST = re.compile(r"^(?:(?P<file>[\w./-]+\.py))?::(?P<name>test_\w+)$")
_FILE = re.compile(r"^(?P<path>[\w./-]+\.(?:py|md|json|jinja|ya?ml))(?::(?P<line>\d+)(?:[–-]\d+)?)?$")
_JINJA_DIR = re.compile(r"\{%[^%]*%\}([^{]*)\{%[^%]*%\}")


def _tracked(root: Path) -> dict[str, Path]:
    """Every tracked file under its rendered name (`{% if … %}X{% endif %}` → X, no
    `.jinja`), relative to the repository, mapped to its source path."""
    out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout
    names = {}
    for rel in out.splitlines():
        name = _JINJA_DIR.sub(r"\1", rel)
        names[name.removesuffix(".jinja")] = root / rel
    return names


def _find(token: str, files: dict[str, Path]) -> Path | None:
    token = token.removesuffix(".jinja")
    for name, path in files.items():
        if name == token or name.endswith("/" + token):
            return path
    return None


def rows(text: str) -> list[tuple[int, list[str]]]:
    """(line number, cells) of every table row in the "Protection map" section."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("## Protection map"))
    out = []
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.startswith("## "):
            break
        if not line.startswith("|") or re.match(r"^\|[\s|:-]+\|$", line):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if cells and not cells[0].startswith(("Old `file:line`", "Planned deletion")):
            out.append((i + 1, cells))
    return out


def problems(text: str, root: Path = REPO) -> list[str]:
    files = _tracked(root)
    tests = {path.name: path for name, path in files.items() if name.startswith("tests/") and path.suffix == ".py"}
    defined: dict[Path, str] = {}

    def has(path: Path, name: str) -> bool:
        if path not in defined:
            defined[path] = path.read_text(encoding="utf-8", errors="replace")
        return re.search(rf"^\s*(?:async )?def {name}\(", defined[path], re.M) is not None

    bad = []
    for number, cells in rows(text):
        where = cells[-1]
        if not where:
            bad.append(f"line {number}: no location")
            continue
        last_file: Path | None = None
        for token in _CODE.findall(where):
            token = token.split()[0] if token.split() else token
            for short, full in ABBREV.items():
                if token.startswith(short):
                    token = full + token[len(short):]
            if m := _TEST.match(token):
                path = tests.get(Path(m["file"]).name) if m["file"] else last_file
                if m["file"] and path is None:
                    bad.append(f"line {number}: {m['file']} does not exist")
                    continue
                pool = [path] if path else list(tests.values())
                if not any(has(p, m["name"]) for p in pool):
                    bad.append(f"line {number}: {token} is not defined")
                last_file = path
            elif m := _FILE.match(token):
                path = tests.get(token) if token.startswith("test_") else _find(m["path"], files)
                if path is None:
                    bad.append(f"line {number}: {m['path']} does not exist")
                    continue
                if path.name.startswith("test_"):
                    last_file = path
                if m["line"] and int(m["line"]) > len(path.read_text(encoding="utf-8").splitlines()):
                    bad.append(f"line {number}: {token} lies past the end of the file")
    return bad


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    text = Path(argv[0]).read_text(encoding="utf-8")
    bad = problems(text)
    for line in bad:
        print(line)
    table = rows(text)
    bare = [n for n, cells in table if not any(_TEST.match(t.split()[0]) or _FILE.match(t.split()[0])
                                                for t in _CODE.findall(cells[-1]) if t.split())]
    print(f"{len(table)} rows, {len(table) - len(bare)} with a checked anchor; prose only (review judges): "
          f"lines {', '.join(map(str, bare)) or 'none'}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
