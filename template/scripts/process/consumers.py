#!/usr/bin/env python3
"""consumers — who reads what a plan renames or removes (U8.4), searched by tool.

    consumers.py <plan> [--base REF] [--head REF] [root]

A plan declares its renames and removals in a fenced `consumers` block under
`## Consumers`, one per line:

    ```consumers
    rename scripts/old_name.py -> scripts/new_name.py
    rename parse_order -> read_order
    remove legacy_total
    ```

For each declaration the tool lists, in Python and JS/TS files at `--head`: definitions,
imports (`import … as`, `from … import … as`, `import { … as … }`, `require`), re-exports
(`export … from`, `__all__`), string paths and calls. "No block" is said apart from
"zero hits". With `--base` it also lists, as advisory input, what Git sees renamed or
deleted (`git diff -M --name-status`) and the exported symbols removed from changed
Python and JS/TS files, where no declaration names them — with the uses a removed symbol
still has at `--head`. `--base` is the review's fork point. Evidence only: nothing here
blocks. Stdlib only.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from markdown_read import headings  # noqa: E402

LANG = ("*.py", "*.pyi", "*.js", "*.jsx", "*.mjs", "*.cjs", "*.ts", "*.tsx", "*.mts", "*.cts")
_DECL = re.compile(r"^\s*(?:rename\s+(?P<old>\S+)\s*->\s*(?P<new>\S+)|remove\s+(?P<gone>\S+))\s*$")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*consumers\s*$")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")


class Declaration(NamedTuple):
    kind: str  # rename | remove
    target: str
    new: str = ""


def block(text: str) -> list[Declaration] | None:
    """The declarations of the plan's `consumers` block; None when the plan has none
    under `## Consumers` (an empty block is `[]`). A line the grammar does not read is
    kept as `invalid`."""
    lines = text.splitlines()
    marks = headings(text)
    for i, h in enumerate(marks):
        if h.level != 2 or not h.text.lower().startswith("consumers"):
            continue
        end = next((n.lineno - 1 for n in marks[i + 1:] if n.level <= 2), len(lines))
        for n in range(h.lineno, end):
            if m := _FENCE.match(lines[n]):
                out = []
                for row in lines[n + 1:end]:
                    if row.strip().startswith(m.group(1)[0] * 3):
                        return out
                    if not row.strip():
                        continue
                    d = _DECL.match(row)
                    out.append(Declaration("rename", d["old"], d["new"]) if d and d["old"]
                               else Declaration("remove", d["gone"]) if d else Declaration("invalid", row.strip()))
                return out
    return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    from process_git import git_environment  # noqa: PLC0415
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=git_environment())


def _keys(target: str) -> tuple[str, list[str]]:
    """(the word to search, the string forms of a path) of one target: a path's module
    stem and its spellings without extension; a symbol's last dotted part."""
    if "/" in target or re.search(r"\.(?:py|pyi|[cm]?[jt]sx?)$", target):
        stem = re.sub(r"\.[^./]+$", "", target)
        return stem.rsplit("/", 1)[-1], [target, stem, stem.replace("/", ".")]
    return target.rsplit(".", 1)[-1], []


def _kind(line: str, word: str, strings: list[str]) -> str | None:
    w = re.escape(word)
    if re.search(rf"^\s*(?:async\s+)?(?:def|class)\s+{w}\b|^\s*(?:export\s+)?(?:default\s+)?"
                 rf"(?:async\s+)?(?:function\*?|class|const|let|var|interface|type|enum)\s+{w}\b|^{w}\s*[:=]", line):
        return "definition"
    if re.search(r"^\s*export\b.*\bfrom\b", line) or re.search(rf"__all__.*['\"]{w}['\"]", line) \
            or re.search(rf"^\s*export\s*\{{[^}}]*\b{w}\b", line):
        return "re-export"
    if re.search(r"^\s*(?:from\s+\S+\s+import\b|import\b)|\brequire\s*\(|\bimport\s*\(", line):
        return "import"
    if any(s and (f"'{s}" in line or f'"{s}' in line or f"`{s}" in line or f"/{s.rsplit('/', 1)[-1]}'" in line
                  or f'/{s.rsplit("/", 1)[-1]}"' in line) for s in strings) \
            or re.search(rf"['\"`][^'\"`]*\b{w}\b[^'\"`]*['\"`]", line):
        return "string"
    if re.search(rf"\b{w}\s*\(", line):
        return "call"
    return None


def _grep(root: Path, word: str, ref: str, paths: tuple[str, ...]) -> list[tuple[str, str, str]]:
    """(path, line number, text) of each `git grep -w` hit at `ref`."""
    r = _git(root, "grep", "-n", "-I", "-w", "-e", word, ref, "--", *paths)
    out = []
    for row in r.stdout.splitlines() if r.returncode == 0 else ():
        _ref, rel, loc, line = (row.split(":", 3) + ["", "", ""])[:4]
        out.append((rel, loc, line))
    return out


def search(root: Path, decl: Declaration, ref: str = "HEAD") -> dict[str, list[str]]:
    """kind → `path:line` hits of one declaration's target at `ref`; a name an import
    binds with `as` is followed in its file (its calls count as the target's)."""
    word, strings = _keys(decl.target)
    if not _IDENT.fullmatch(word):
        return {}
    out: dict[str, list[str]] = {}
    for rel, loc, line in _grep(root, word, ref, LANG):
        kind = _kind(line, word, strings)
        if not kind:
            continue
        out.setdefault(kind, []).append(f"{rel}:{loc}")
        alias = re.search(rf"\b{re.escape(word)}\s+as\s+(?P<a>[A-Za-z_$][\w$]*)", line) if kind == "import" else None
        if alias:
            for _rel, n, text in _grep(root, alias["a"], ref, (rel,)):
                if _kind(text, alias["a"], []) == "call":
                    out.setdefault("call", []).append(f"{rel}:{n} (as {alias['a']})")
    return out


_PY_EXPORT = re.compile(r"^(?:async\s+)?(?:def|class)\s+(?P<name>[A-Za-z]\w*)|^(?P<var>[A-Za-z]\w*)\s*[:=]", re.M)
_JS_EXPORT = re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var|interface|type|enum)"
                        r"\s+(?P<name>[A-Za-z_$][\w$]*)", re.M)


def _exports(rel: str, text: str) -> set[str]:
    rx = _PY_EXPORT if rel.endswith((".py", ".pyi")) else _JS_EXPORT
    return {m.group("name") or m.group("var") for m in rx.finditer(text)} - {None}


def advisory(root: Path, base: str, head: str, decls: list[Declaration] | None) -> list[str]:
    """Renames, deletions and removed exported symbols Git sees that no declaration names;
    a removed symbol still used at `head` lists its uses (`search`)."""
    named = {d.target for d in decls or []} | {_keys(d.target)[0] for d in decls or []}
    r = _git(root, "diff", "-M", "--name-status", base, head, "--")
    out = []
    for row in r.stdout.splitlines() if r.returncode == 0 else ():
        parts = row.split("\t")
        status, path = parts[0], parts[1]
        if status.startswith(("R", "D")) and path not in named and _keys(path)[0] not in named:
            out.append(f"{'renamed' if status[0] == 'R' else 'deleted'} {path}"
                       + (f" -> {parts[2]}" if status[0] == "R" else "") + " — not declared")
        if status[0] in "MR" and any(Path(path).match(g) for g in LANG):
            new_path = parts[-1]
            old = _git(root, "show", f"{base}:{path}")
            new = _git(root, "show", f"{head}:{new_path}")
            if old.returncode == 0 and new.returncode == 0:
                for name in sorted(_exports(path, old.stdout) - _exports(new_path, new.stdout) - named):
                    if not name.startswith("_"):
                        hits = search(root, Declaration("remove", name), head)
                        uses = [h for k, v in sorted(hits.items()) if k != "definition" for h in v]
                        out.append(f"{path}: exported `{name}` removed — not declared"
                                   + (f"; still used: {', '.join(uses[:5])}{' …' if len(uses) > 5 else ''}"
                                      if uses else ""))
    return out


def evidence(root: Path, text: str, *, base: str | None = None, head: str = "HEAD") -> list[str]:
    """The lines a bundle shows: per declaration its hits, "no block", and the advisory."""
    decls = block(text)
    out = []
    if decls is None:
        out.append("no `consumers` block under `## Consumers` — nothing declared, nothing searched")
    elif not decls:
        out.append("the `consumers` block declares nothing")
    for d in decls or []:
        if d.kind == "invalid":
            out.append(f"`{d.target}`: not `rename <old> -> <new>` or `remove <path-or-symbol>`")
            continue
        hits = search(root, d, head)
        label = f"{d.kind} {d.target}" + (f" -> {d.new}" if d.new else "")
        if not hits:
            out.append(f"{label}: zero hits")
            continue
        out.append(f"{label}: " + "; ".join(f"{k} {len(v)} ({', '.join(v[:5])}{' …' if len(v) > 5 else ''})"
                                            for k, v in sorted(hits.items())))
    if base:
        out += [f"advisory: {a}" for a in advisory(root, base, head, decls)]
    return out


def main(argv: list[str]) -> int:
    import argparse  # noqa: PLC0415
    p = argparse.ArgumentParser(prog="consumers.py", description=__doc__.split("\n\n")[0])
    p.add_argument("plan")
    p.add_argument("root", nargs="?", default=".")
    p.add_argument("--base")
    p.add_argument("--head", default="HEAD")
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    text = (root / a.plan).read_text(encoding="utf-8", errors="replace")
    for line in evidence(root, text, base=a.base, head=a.head):
        print(f"consumers: {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
