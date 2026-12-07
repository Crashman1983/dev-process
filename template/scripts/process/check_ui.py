#!/usr/bin/env python3
"""ui-check gate (#368): a plan whose branch carries UI says how the UI was
considered — not judged. Judging the design is the owner's and the reviewer's,
against the board; this gate only makes sure the questions were answered.

Who owes the block. A Tier 2+ plan the branch adds (`check_plan_structure._bound`:
`.process-work/plans/` with its archive, and `specs/*/plan.md`) owes it when

  - it declares a design contract (`design-contract: <surface>`, not `n/a`), or
  - the branch diff (both sides of every rename) touches UI: the area `ui` in
    `testing.local.json` (the integration branch's and this checkout's, the
    union) and the `paths` of every design-contract registry.

A plan that only carries UI along — a backend plan beside a UI plan, a label in
a backend change — writes `ui-check: n/a — <reason>`. A plan that declares a
contract cannot. Every such line is shown in the review bundle and the digest:
whether the UI is really only carried along is the reviewer's call.

The block, one line per axis, in a plan section of its own or anywhere:

    ui-check:                 (or `ui-check <surface>:` — one per declared surface)
    - board: …                (may say `see Design Contract Trace`)
    - viewports: …
    - themes: …
    - states: …
    - navigation: …           (the way in and the way back)
    - interaction: …
    - content extremes: …
    - accessibility: …
    - rules: …                (the rule files checked against, the reuse decision —
                               used, variant, new with a reason — and every
                               deviation with its reason)

plus a registry's `extra_axes`. A value is coverage or a reference, `n/a — <reason>`,
or `inherited` where the surface's registry names a default for that axis (never
for `rules`). `rules` names at least one existing repository path; where a
registry lists `rule_sources`, at least one of those, and `n/a` is a finding
there. Fenced blocks and HTML comments are quotations — a commented skeleton in
a template counts for nothing.

Nothing declared as UI (no `areas.ui`, no registry `paths`) is a note while a
bound plan is on the branch; `"ui": []` says the repository has none. The gate
starts observing (`gate_modes`: `OBSERVE_FIRST`); `gate_modes.py restore
ui-check` arms it. Python stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_review import (  # noqa: E402
    GitReadError,
    _git_bytes,
    fenced_lines,
    integration_ref,
    name_status,
    plan_tier,
)
from process_git import GitUnavailable, fork_point, git_environment, path_matches  # noqa: E402

import testing_config  # noqa: E402

PLANS_ACTIVE = ".process-work/plans"
SPECS_DIR = "specs"
REGISTRY_DIR = "docs/process/design-contracts"
HYGIENE_CONFIG = "docs/process/ui-hygiene.local.json"
AXES = ("board", "viewports", "themes", "states", "navigation", "interaction",
        "content extremes", "accessibility", "rules")
_HEADER = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?[*_]*ui-check(?:[ \t]+`?(?P<surface>[\w.-]+)`?)?[*_]*"
                     r"[ \t]*:[ \t]*(?P<rest>.*?)[ \t]*$", re.IGNORECASE)
_AXIS = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?[*_]*(?P<axis>[a-z][a-z0-9 _-]*?)[*_]*[ \t]*:[ \t]*(?P<value>.*?)[ \t]*$",
                   re.IGNORECASE)
_NA = re.compile(r"^n/?a\b[\s—–:-]*(.*)$", re.IGNORECASE)
_TOKEN = re.compile(r"`([^`]+)`|(\S+)")
# Every key a design-contract registry entry may carry: the design-contracts gate's own
# fields, the ones this gate reads (`registries`), its `state_catalogue` and `_comment`.
# The one list — that gate composes its unknown-key note from it, so a key either gate
# learns is known to both (this file is core, the module's gate imports it lazily).
REGISTRY_UI_KEYS = ("defaults", "extra_axes", "rule_sources")
REGISTRY_KEYS = ("surface", "contract", "status", "pin", "id_prefixes", "adr", "review", "reference",
                 "paths", "notes", *REGISTRY_UI_KEYS, "state_catalogue", "_comment")


# --- what the project declares --------------------------------------------------

def _registry_texts(root: Path, ref: str | None) -> list[tuple[str, str]]:
    """(file stem, text) of each registry file — in the working tree, or at `ref`."""
    if ref is None:
        d = root / REGISTRY_DIR
        out = []
        for p in sorted(d.glob("*.json")) if d.is_dir() else []:
            try:
                out.append((p.stem, p.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError):
                continue
        return out
    raw = _git_bytes(root, "ls-tree", "-z", "--name-only", f"{ref}:{REGISTRY_DIR}")
    out = []
    for name in sorted((raw or b"").decode("utf-8", "surrogateescape").split("\0")):
        if not name.endswith(".json"):
            continue
        blob = _git_bytes(root, "show", f"{ref}:{REGISTRY_DIR}/{name}")
        if blob is not None:
            out.append((name[:-len(".json")], blob.decode("utf-8", "replace")))
    return out


def registries(root: Path, ref: str | None = None) -> list[dict]:
    """The design-contract registries as plain data (`surface`, `paths`, `defaults`,
    `extra_axes`, `rule_sources`); the design-contracts gate owns their validity.
    `ref`: as they stand at that commit (the D8 gate reads trees, never the work tree)."""
    out = []
    for stem, text in _registry_texts(root, ref):
        if stem.endswith(".example"):
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if isinstance(data, dict):
            out.append({"surface": str(data.get("surface") or stem).lower(),
                        "paths": _strs(data.get("paths")),
                        "defaults": data.get("defaults") if isinstance(data.get("defaults"), dict) else {},
                        "extra_axes": [a.lower() for a in _strs(data.get("extra_axes"))],
                        "rule_sources": _strs(data.get("rule_sources"))})
    return out


def _strs(value) -> list[str]:
    return [v for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def ui_globs(root: Path, ref: str | None, regs: list[dict]) -> tuple[list[str], bool]:
    """(the globs that are UI, whether anything was declared at all)."""
    globs: list[str] = []
    declared = False
    for where in (None, ref) if ref else (None,):
        cfg = testing_config.config_at(root, where)
        if cfg is not None and "ui" in cfg["areas"]:
            declared = True
            globs += cfg["areas"]["ui"]
    for reg in regs:
        if reg["paths"]:
            declared = True
            globs += reg["paths"]
    return sorted(set(globs)), declared


# --- the plans --------------------------------------------------------------------

def bound_plans(root: Path, ref: str) -> dict[str, str]:
    """rel → text of the Tier 2+ plans this branch answers for."""
    from check_plan_structure import bound_set  # noqa: PLC0415 — one owner of binding

    pdir = root / PLANS_ACTIVE
    found: list[Path] = []
    if pdir.is_dir():
        found += [p for p in sorted(pdir.glob("*.md")) if not p.name.startswith("design-")]
        if (pdir / "archive").is_dir():
            found += sorted((pdir / "archive").glob("*.md"))
    if (root / SPECS_DIR).is_dir():
        found += sorted((root / SPECS_DIR).glob("*/plan.md"))
    tiered: dict[str, str] = {}
    for p in found:
        rel = p.relative_to(root).as_posix()
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if (plan_tier(text) or 0) >= 2:
            tiered[rel] = text
    bound = bound_set(root, ref, list(tiered))
    return {rel: text for rel, text in tiered.items() if rel in bound}


def _readable(text: str) -> str:
    """What a reader sees, line for line with the file: fenced lines (the review
    gate's fence walk) and HTML comments blank, everything else as written."""
    kept = dict(fenced_lines(text)[0])
    out: list[str] = []
    in_comment = False
    for i in range(1, len(text.splitlines()) + 1):
        line, rest, pos = kept.get(i, ""), "", 0
        while pos < len(line):
            if in_comment:
                end = line.find("-->", pos)
                if end < 0:
                    break
                in_comment, pos = False, end + 3
            else:
                start = line.find("<!--", pos)
                if start < 0:
                    rest += line[pos:]
                    break
                rest += line[pos:start]
                in_comment, pos = True, start + 4
        out.append(rest if rest.strip() else "")
    return "\n".join(out)


def declared_contracts(text: str, regs: list[dict]) -> list[str]:
    """The registered surfaces the plan's `design-contract:` lines declare (not `n/a`)."""
    try:
        from check_design_contracts import declarations, declared_surface  # noqa: PLC0415
    except ImportError:
        return []
    known = {r["surface"] for r in regs}
    known_lower = {surface.lower() for surface in known}
    out = []
    for value in declarations(text):
        if _NA.match(value):
            continue
        surface = declared_surface(value, known_lower)
        if surface in known and surface not in out:
            out.append(surface)
    return out


def parse_blocks(text: str) -> tuple[dict[str, tuple[int, list[tuple[int, str, str]]]],
                                     list[tuple[int, str]]]:
    """({surface or "": (header line, [(line, axis, value)])}, [(line, n/a reason)]) from the readable
    text. A header indented four spaces or more is code, not a header. Blank lines may
    follow the header; an indented line without a list marker continues the axis above."""
    blocks: dict[str, tuple[int, list[tuple[int, str, str]]]] = {}
    opt_outs: list[tuple[int, str]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _HEADER.match(lines[i])
        if not m or _indent(lines[i]) >= 4:
            i += 1
            continue
        surface = (m.group("surface") or "").lower()
        rest = m.group("rest").strip().strip("*_").strip()
        if rest:
            na = _NA.match(rest)
            if na is not None:
                opt_outs.append((i + 1, na.group(1).strip()))
            i += 1
            continue
        # a second block for the same surface continues the first: its axes count, twice is a finding
        entries = blocks.setdefault(surface, (i + 1, []))[1]
        start = len(entries)
        j = i + 1
        while j < len(lines) and not lines[j].strip() and len(entries) == start:
            j += 1  # `**ui-check:**`, a blank line, then the list
        while j < len(lines) and lines[j].strip():
            line = lines[j]
            a = _AXIS.match(line)
            marker = re.match(r"^[ \t]*[-*+][ \t]", line) is not None
            if len(entries) > start and _indent(line) > 0 and not marker:
                n, axis, value = entries[-1]
                entries[-1] = (n, axis, f"{value} {line.strip()}".strip())
            elif a and (marker or _indent(line) < 4):
                entries.append((j + 1, a.group("axis").strip().lower(),
                                a.group("value").strip().strip("*_").strip()))
            else:
                break
            j += 1
        i = j
    return blocks, opt_outs


def _indent(line: str) -> int:
    """Columns of leading whitespace; a tab reaches the next multiple of four (CommonMark)."""
    col = 0
    for ch in line:
        if ch == " ":
            col += 1
        elif ch == "\t":
            col += 4 - col % 4
        else:
            break
    return col


_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


_NON_UI_SUFFIXES = frozenset({".md", ".rst", ".adoc"})
_NON_UI_NAMES = frozenset({
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "bun.lock", "bun.lockb", "tsconfig.json",
})


def _is_non_ui_path(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    low = name.lower()
    if low in _NON_UI_NAMES or (low.startswith("tsconfig.") and low.endswith(".json")):
        return True
    stem, dot, suffix = name.rpartition(".")
    return bool(stem) and bool(dot) and f".{suffix.lower()}" in _NON_UI_SUFFIXES


def _cited_paths(root: Path, value: str, plan_path: Path | None = None) -> list[str]:
    """The repository files a `rules` value cites: `path`, `path:12`, `path#anchor`,
    `[text](path)`. Resolves relative links against `plan_path.parent` then `root`,
    stays strictly inside `root`, and returns normalized repo-relative POSIX paths."""
    out: list[str] = []
    top = root.resolve()
    tokens = [m.group(1) for m in _LINK.finditer(value)]
    tokens += [(m.group(1) or m.group(2) or "") for m in _TOKEN.finditer(_LINK.sub(" ", value))]
    bases = [plan_path.parent, root] if plan_path is not None else [root]
    for token in tokens:
        token = token.lstrip(",;:()[]\"'").rstrip(".,;:()[]\"'")
        token = re.sub(r"#.*$", "", token)
        token = re.sub(r":\d+(?:-\d+)?$", "", token)
        if not token or token.startswith(("http://", "https://", "/")):
            continue
        for base in bases:
            try:
                target = (base / token).resolve()
            except OSError:
                continue
            if top in target.parents and target.is_file():
                norm = target.relative_to(top).as_posix()
                if norm not in out:
                    out.append(norm)
                break
    return out


def block_findings(root: Path, rel: str, header: int, entries: list[tuple[int, str, str]],
                   reg: dict | None, regs: list[dict]) -> list[str]:
    # Only a surface bound to `reg` owes that surface's `extra_axes` (never bleed iOS
    # extra_axes onto a web or unbound plan).
    extra = reg["extra_axes"] if reg else []
    defaults = {k.lower() for k in (reg["defaults"] if reg else
                                   {k for r in regs for k in r["defaults"]})}
    sources = reg["rule_sources"] if reg else sorted({s for r in regs for s in r["rule_sources"]})
    wanted = [*AXES, *[a for a in extra if a not in AXES]]
    out: list[str] = []
    if not entries:
        return [f"{rel}:{header}: `ui-check:` with no axis line under it — one line per axis "
                f"({', '.join(wanted)})"]
    seen: dict[str, int] = {}
    plan_path = root / rel
    for line, axis, value in entries:
        where = f"{rel}:{line}"
        if axis not in wanted:
            out.append(f"{where}: unknown ui-check axis `{axis}` — the axes are {', '.join(wanted)}")
            continue
        if axis in seen:
            out.append(f"{where}: `{axis}` twice (first at line {seen[axis]})")
            continue
        seen[axis] = line
        na = _NA.match(value)
        if not value:
            out.append(f"{where}: `{axis}` is empty — say what is covered, point to it, "
                       f"or `n/a — <reason>`")
        elif value.lower() == "inherited":
            if axis == "rules":
                out.append(f"{where}: `rules` cannot be inherited — name the rule files this work "
                           f"was checked against")
            elif axis not in defaults:
                out.append(f"{where}: `{axis}: inherited`, but no registry names a default for it")
        elif na is not None:
            if not re.search(r"\w", na.group(1)):
                out.append(f"{where}: `{axis}: n/a` without a reason")
            elif axis == "rules" and sources:
                out.append(f"{where}: `rules: n/a`, but the project names its UI rules "
                           f"({', '.join(sources)}) — say which were checked")
        elif axis == "rules":
            cited = _cited_paths(root, value, plan_path=plan_path)
            if not cited:
                out.append(f"{where}: `rules` names no existing file — the rule files this work "
                           f"was checked against, the reuse decision and every deviation")
            elif sources and not set(cited) & set(sources):
                out.append(f"{where}: `rules` cites none of the project's rule sources "
                           f"({', '.join(sources)})")
    for axis in wanted:
        if axis not in seen:
            out.append(f"{rel}:{header}: ui-check has no `{axis}` line")
    return out


# --- opt-in UI hygiene (`docs/process/ui-hygiene.local.json`) & consumer blast-radius ---

_HYGIENE_KEYS = frozenset({
    "token_owners", "token_paths", "token_allowlist",
    "component_dirs", "component_catalog",
    "require_plan_for_shared", "check_color_literals", "check_raw_sinks",
    "_comment",
})
_HYGIENE_LIST_KEYS = ("token_owners", "token_paths", "token_allowlist", "component_dirs")
_HYGIENE_BOOL_DEFAULTS = {
    "require_plan_for_shared": False,
    "check_color_literals": True,
    "check_raw_sinks": True,
}
_HYGIENE_CODE_EXTS = frozenset({
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".css", ".scss", ".sass", ".less",
    ".vue", ".svelte", ".html", ".htm", ".swift", ".kt", ".dart",
})
_STYLE_EXTS = frozenset({".css", ".scss", ".sass", ".less"})
_NON_IMPL_COMPONENT_EXTS = frozenset({".css", ".scss", ".sass", ".less", ".json", ".md", ".svg"})
_BARREL_NAMES = frozenset({"index.ts", "index.tsx", "index.js", "index.jsx", "index.mjs", "index.cjs"})
_TEST_STORY_RE = re.compile(
    r"(?:^|/)(?:__tests__|__mocks__)/|\.(?:test|spec|stories|story)\.[^./]+$",
    re.IGNORECASE,
)
_MAX_FINDINGS_PER_FILE = 5
_MAX_CONSUMER_FILES = 5000
_MAX_CONSUMER_BYTES = 256 * 1024

_LEADING_CLOSER_RE = re.compile(r"^[ \t]*(?:\*/|-->)[ \t]*")
_URL_FRAGMENT_RE = re.compile(r"https?://[^\s'\"`<>)]+")
_CSS_URL_HASH_RE = re.compile(r"url\s*\(\s*['\"]?#[^)]*\)", re.IGNORECASE)
_HREF_HASH_RE = re.compile(r"\bhref\s*=\s*['\"]#[^'\"]*['\"]", re.IGNORECASE)
_HTML_ENTITY_RE = re.compile(r"&#(?:x[0-9a-fA-F]+|[0-9]+);")
_COLOR_FUNC_RE = re.compile(r"(?<![\w-])(?:rgba?|hsla?)\s*\(\s*-?[0-9.%]+", re.IGNORECASE)
_HEX_6_8_RE = re.compile(r"(?<![\w&/-])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6})(?![\w-])")
_HEX_3_4_STYLE_RE = re.compile(r"(?<![\w&/-])#(?:[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![\w-])")
_HEX_3_4_CODE_RE = re.compile(r"(?:['\"`\[=:]\s*)(#(?:[0-9a-fA-F]{4}|[0-9a-fA-F]{3}))(?![\w-])")
_RAW_SINK_RE = re.compile(
    r"\bdangerouslySetInnerHTML\b|\.\s*(?:innerHTML|outerHTML)\b|"
    r"\.\s*insertAdjacentHTML\s*\(|\bv-html\b|\{@html\b"
)
_HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_GIT_TIMEOUT = 60


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=git_environment(), timeout=_GIT_TIMEOUT, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def _is_test_or_story_path(rel: str) -> bool:
    return bool(_TEST_STORY_RE.search(rel))


def _is_component_impl_path(rel: str) -> bool:
    if _is_non_ui_path(rel) or _is_test_or_story_path(rel):
        return False
    name = rel.rsplit("/", 1)[-1]
    low = name.lower()
    if low in _BARREL_NAMES or low.endswith(".d.ts"):
        return False
    suffix = Path(name).suffix.lower()
    return suffix not in _NON_IMPL_COMPONENT_EXTS and suffix in _HYGIENE_CODE_EXTS


def _is_hygiene_code_path(rel: str) -> bool:
    if _is_non_ui_path(rel) or _is_test_or_story_path(rel):
        return False
    return Path(rel).suffix.lower() in _HYGIENE_CODE_EXTS


def _matches_any(globs: list[str], rel: str) -> bool:
    return any(path_matches(g, rel) for g in globs)


def _hygiene_blob_at_ref(root: Path, ref: str) -> tuple[str | None, str | None]:
    """Read `HYGIENE_CONFIG` at `ref` via `ls-tree` + `show` so absence is never
    confused with a git failure or a symlink blob (`120000`)."""
    listed = _run_git(root, "--no-optional-locks", "ls-tree", ref, "--", HYGIENE_CONFIG)
    if listed.returncode != 0:
        err = listed.stderr.strip() or f"git ls-tree exit {listed.returncode}"
        return None, f"{HYGIENE_CONFIG}: cannot read at {ref} ({err})"
    line = listed.stdout.strip()
    if not line:
        return None, None
    mode = line.split(None, 1)[0]
    if mode == "120000":
        return None, f"{HYGIENE_CONFIG}: symlink at {ref} is not allowed"
    shown = _run_git(root, "--no-optional-locks", "show", f"{ref}:{HYGIENE_CONFIG}")
    if shown.returncode != 0:
        err = shown.stderr.strip() or f"git show exit {shown.returncode}"
        return None, f"{HYGIENE_CONFIG}: cannot read at {ref} ({err})"
    return shown.stdout, None


def _parse_hygiene_json(raw: str, where: str, root: Path) -> tuple[dict | None, list[str]]:
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return None, [f"{where}: invalid JSON ({exc})"]
    if not isinstance(data, dict):
        return None, [f"{where}: must be a JSON object"]
    unknown = sorted(k for k in data if k not in _HYGIENE_KEYS)
    if unknown:
        return None, [f"{where}: unknown key(s) {', '.join(unknown)} "
                      f"(allowed: {', '.join(sorted(_HYGIENE_KEYS))})"]
    errors: list[str] = []
    parsed: dict = {}
    for key in _HYGIENE_LIST_KEYS:
        val = data.get(key, [])
        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
            errors.append(f"{where}: `{key}` must be a list of non-empty glob strings")
        else:
            parsed[key] = [x.strip() for x in val]
    for key, default in _HYGIENE_BOOL_DEFAULTS.items():
        val = data.get(key, default)
        if not isinstance(val, bool):
            errors.append(f"{where}: `{key}` must be a boolean")
        else:
            parsed[key] = val
    catalog = data.get("component_catalog")
    if catalog is None or catalog == "":
        parsed["component_catalog"] = ""
    elif not isinstance(catalog, str) or not catalog.strip():
        errors.append(f"{where}: `component_catalog` must be a repository-relative file path")
    else:
        s = catalog.strip()
        p = Path(s)
        if ("\\" in s or s.startswith(("/", "~", "-")) or p.is_absolute()
                or ".." in p.parts or p == Path(".")):
            errors.append(f"{where}: `component_catalog` ({s!r}) must be a clean repository-relative path")
        else:
            top = root.resolve()
            cat_candidate = root / p
            try:
                try:
                    cat_res = cat_candidate.resolve(strict=True)
                except FileNotFoundError:
                    cat_res = cat_candidate.resolve()
                cat_res.relative_to(top)
            except (OSError, ValueError, RuntimeError):
                errors.append(f"{where}: `component_catalog` ({s!r}) resolves outside the repository root")
            else:
                parsed["component_catalog"] = p.as_posix()
    if errors:
        return None, errors
    parsed["color_token_owners"] = list(parsed["token_owners"])
    parsed["color_includes_ui"] = not bool(parsed["token_paths"])
    return parsed, []


def _load_hygiene_config(root: Path, ref: str | None) -> tuple[dict | None, list[str]]:
    """Load opt-in `docs/process/ui-hygiene.local.json` with `ref` as the
    authoritative floor when present there (a branch cannot delete or weaken
    enforcement). Returns `(None, [])` when absent in both `ref` and working tree."""
    errors: list[str] = []
    wt_cfg: dict | None = None
    wt_path = root / HYGIENE_CONFIG
    if wt_path.is_symlink() or wt_path.exists():
        top = root.resolve()
        try:
            resolved = wt_path.resolve(strict=True)
            resolved.relative_to(top)
        except (OSError, ValueError, RuntimeError):
            errors.append(f"{HYGIENE_CONFIG}: resolves outside the repository root or cannot be resolved")
        else:
            if not resolved.is_file():
                errors.append(f"{HYGIENE_CONFIG}: must be a regular file")
            else:
                try:
                    raw_wt = resolved.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append(f"{HYGIENE_CONFIG}: unreadable ({exc})")
                else:
                    wt_cfg, wt_errs = _parse_hygiene_json(raw_wt, HYGIENE_CONFIG, root)
                    errors.extend(wt_errs)

    ref_cfg: dict | None = None
    if ref:
        raw_ref, ref_err = _hygiene_blob_at_ref(root, ref)
        if ref_err:
            errors.append(ref_err)
        elif raw_ref is not None:
            ref_cfg, ref_errs = _parse_hygiene_json(raw_ref, f"{ref}:{HYGIENE_CONFIG}", root)
            errors.extend(ref_errs)

    if errors:
        return None, errors
    if ref_cfg is None and wt_cfg is None:
        return None, []
    if ref_cfg is None:
        return wt_cfg, []
    if wt_cfg is None:
        return ref_cfg, []

    return {
        "token_owners": sorted(set(ref_cfg["token_owners"]) | set(wt_cfg["token_owners"])),
        # Color-literal exemptions stay pinned to `ref` so a branch cannot exempt its own feature files
        "color_token_owners": list(ref_cfg["token_owners"]),
        "token_paths": sorted(set(ref_cfg["token_paths"]) | set(wt_cfg["token_paths"])),
        # If `ref` leaves `token_paths` empty (scanning all UI), a branch setting `token_paths`
        # cannot narrow color checks away from `ui_set`.
        "color_includes_ui": ref_cfg["color_includes_ui"] or wt_cfg["color_includes_ui"],
        "token_allowlist": list(ref_cfg["token_allowlist"]),
        "component_dirs": sorted(set(ref_cfg["component_dirs"]) | set(wt_cfg["component_dirs"])),
        "component_catalog": ref_cfg["component_catalog"] or wt_cfg["component_catalog"],
        "require_plan_for_shared": ref_cfg["require_plan_for_shared"] or wt_cfg["require_plan_for_shared"],
        "check_color_literals": ref_cfg["check_color_literals"] or wt_cfg["check_color_literals"],
        "check_raw_sinks": ref_cfg["check_raw_sinks"] or wt_cfg["check_raw_sinks"],
    }, []


def _resolve_fork_point(root: Path, ref: str) -> tuple[str | None, str | None]:
    """Single owner (`process_git.fork_point`): fails closed on criss-cross merges or git failure."""
    try:
        return fork_point(root, ref, "HEAD"), None
    except (ValueError, GitUnavailable) as exc:
        return None, f"ui-hygiene: cannot determine fork point against {ref} ({exc})"


def _hygiene_diff_entries(root: Path, base: str) -> list[tuple[str, str | None, str]] | None:
    raw = _git_bytes(
        root, "--literal-pathspecs", "-c", "core.quotepath=false",
        "--no-optional-locks", "diff", "--no-ext-diff", "--no-textconv",
        "--no-color", "--no-renames", "--name-status", "-z", base, "HEAD",
    )
    return name_status(raw)


def _unescape_git_cquote(text: str) -> str:
    """Decode git's C-quoted path (`"b/..."`) preserving UTF-8 octal bytes and escapes."""
    buf = bytearray()
    i = 0
    n = len(text)
    escapes = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt in escapes:
                buf.append(escapes[nxt])
                i += 2
                continue
            if i + 3 < n and all(c in "01234567" for c in text[i + 1:i + 4]):
                buf.append(int(text[i + 1:i + 4], 8))
                i += 4
                continue
        buf.extend(ch.encode("utf-8", errors="surrogateescape"))
        i += 1
    return buf.decode("utf-8", errors="surrogateescape")


def _parse_diff_plus_path(raw_line: str, scan_set: set[str]) -> str | None:
    """Parse `+++ b/<path>` or `+++ "b/<c-quoted>"` (handling git's trailing `\\t` on paths
    with spaces) and match cleanly against `scan_set`."""
    if raw_line.startswith("+++ /dev/null"):
        return None
    if raw_line.startswith("+++ b/"):
        cand = raw_line[6:]
        if cand in scan_set:
            return cand
        if cand.endswith("\t") and cand[:-1] in scan_set:
            return cand[:-1]
        return cand.rstrip("\t")
    if raw_line.startswith('+++ "'):
        body = raw_line[4:].rstrip("\t")
        if len(body) >= 2 and body[0] == '"' and body[-1] == '"':
            decoded = _unescape_git_cquote(body[1:-1])
            if decoded.startswith("b/"):
                return decoded[2:]
    return None


def _added_lines_by_file(root: Path, base: str, files: list[str]) -> tuple[dict[str, list[tuple[int, str]]] | None, str | None]:
    if not files:
        return {}, None
    scan_set = set(files)
    added: dict[str, list[tuple[int, str]]] = {}
    chunk_size = 200
    for i in range(0, len(files), chunk_size):
        chunk = files[i:i + chunk_size]
        # bytes, split at "\n" alone: a lone "\r", U+2028 or a form feed inside an added
        # line is no line break of git's, and counting it as one skews the hunk count
        try:
            r = subprocess.run(
                ["git", "-C", str(root), "--literal-pathspecs", "-c", "core.quotepath=false",
                 "--no-optional-locks", "diff", "--no-ext-diff", "--no-textconv",
                 "--no-color", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
                 "-U0", base, "HEAD", "--", *chunk],
                capture_output=True, env=git_environment(), timeout=_GIT_TIMEOUT, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"ui-hygiene: cannot inspect diff ({exc})"
        if r.returncode != 0:
            err = r.stderr.decode("utf-8", "replace").strip() or f"git diff exit {r.returncode}"
            return None, f"ui-hygiene: cannot inspect diff ({err})"
        current: str | None = None
        lineno = 0
        add_rem = 0
        out_text = r.stdout.decode("utf-8", "replace")
        for raw_line in out_text.split("\n"):
            raw_line = raw_line.removesuffix("\r")
            if add_rem > 0:
                if raw_line.startswith("+"):
                    if current is not None:
                        added.setdefault(current, []).append((lineno, raw_line[1:]))
                    lineno += 1
                    add_rem -= 1
                    continue
                if raw_line.startswith(("-", "\\")):
                    continue
                if raw_line.startswith(" "):
                    lineno += 1
                    add_rem -= 1
                    continue
                # Unexpected non-hunk header resets hunk state cleanly
                add_rem = 0
            if raw_line.startswith("+++ "):
                current = _parse_diff_plus_path(raw_line, scan_set)
                lineno = 0
            elif raw_line.startswith("@@ "):
                m = _HUNK_HEADER_RE.match(raw_line)
                if m:
                    lineno = int(m.group(1))
                    add_rem = int(m.group(2)) if m.group(2) is not None else 1
    return added, None


def _strip_comments(line: str, *, line_comments: bool = True) -> str:
    """Single-pass quote-aware comment stripper. Strips leading closing comment tokens
    (`*/`, `-->`) without discarding code that follows, and strips unquoted `/* ... */`,
    `<!-- ... -->`, and `//...` while preserving `//`, `/*`, `<!--` inside strings.
    `//` opens a comment only at the line's start or after a space or `;{},)` — after `:`,
    `(`, `=` or a slash it is a URL (`http://`, `url(//cdn…)`, `href=//x`) or part of a
    regex (`/\\/\\//g`) — and a language without line comments (plain CSS:
    `line_comments=False`) has none."""
    text = _LEADING_CLOSER_RE.sub("", line)
    buf: list[str] = []
    quote: str | None = None
    escape = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if text[i:i + 2] == "//" and line_comments and (i == 0 or text[i - 1].isspace()
                                                         or text[i - 1] in ";{},)"):
            break
        if text[i:i + 2] == "/*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            buf.append(" ")
            i = end + 2
            continue
        if text[i:i + 4] == "<!--":
            end = text.find("-->", i + 4)
            if end == -1:
                break
            buf.append(" ")
            i = end + 3
            continue
        buf.append(ch)
        i += 1
    cleaned = "".join(buf).strip()
    if not cleaned or cleaned == "*":
        return ""
    return cleaned


def _find_color_literal(line: str, *, is_style: bool) -> str | None:
    scan = _URL_FRAGMENT_RE.sub(" ", line)
    scan = _CSS_URL_HASH_RE.sub(" ", scan)
    scan = _HREF_HASH_RE.sub(" ", scan)
    scan = _HTML_ENTITY_RE.sub(" ", scan)
    m = _COLOR_FUNC_RE.search(scan)
    if m:
        return m.group(0).strip()
    m = _HEX_6_8_RE.search(scan)
    if m:
        return m.group(0)
    if is_style:
        m = _HEX_3_4_STYLE_RE.search(scan)
        return m.group(0) if m else None
    m = _HEX_3_4_CODE_RE.search(scan)
    return m.group(1) if m else None


def _lane_rule_four(root: Path, base: str, pins: tuple[str, str] | None) -> bool:
    if pins is None or pins[0] != base:
        return False
    from certificate import clean_tree_problem  # noqa: PLC0415
    from frontend_lane import verdict  # noqa: PLC0415

    _, head = pins
    try:
        parents = (_git_bytes(root, "rev-list", "--parents", "-n", "1", "HEAD") or b"").split()
        return (len(parents) == 3 and parents[:2] == [head.encode(), base.encode()]
                and clean_tree_problem(root) is None and verdict(root, base, head).ok)
    except (GitReadError, OSError, subprocess.TimeoutExpired):
        return False


def hygiene_findings(root: Path, ref: str, plans: dict[str, str], regs: list[dict], *,
                     cfg: dict | None = None, base: str | None = None,
                     entries: list[tuple[str, str | None, str]] | None = None,
                     lane_pins: tuple[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Evaluate opt-in `docs/process/ui-hygiene.local.json` rules against the branch diff.
    Runs even when `plans` is empty (Tier 1 branches); returns `([], [])` when unconfigured."""
    hard: list[str] = []
    soft: list[str] = []
    if cfg is None:
        cfg, errs = _load_hygiene_config(root, ref)
        if errs:
            return errs, soft
        if cfg is None:
            return hard, soft

    if base is None:
        base, fork_err = _resolve_fork_point(root, ref)
        if fork_err or not base:
            return [fork_err or f"ui-hygiene: cannot determine fork point against {ref}"], soft
    if entries is None:
        entries = _hygiene_diff_entries(root, base)
        if entries is None:
            return [f"ui-hygiene: cannot list changed files against {ref}"], soft
    if not entries:
        return hard, soft

    globs, _declared = ui_globs(root, ref, regs)
    ui_set = set(globs) | set(cfg["component_dirs"])
    color_globs = sorted(set(cfg["token_paths"]) | (ui_set if cfg["color_includes_ui"] else set()))
    sink_globs = sorted(ui_set | set(cfg["token_paths"]))

    if cfg["check_color_literals"] and not color_globs:
        soft.append("ui-hygiene: `check_color_literals` is enabled, but no UI globs are configured "
                    "(`token_paths`, `component_dirs`, `areas.ui`, or design-contract `paths`)")
    if cfg["check_raw_sinks"] and not sink_globs:
        soft.append("ui-hygiene: `check_raw_sinks` is enabled, but no UI globs are configured "
                    "(`token_paths`, `component_dirs`, `areas.ui`, or design-contract `paths`)")

    # Rule 4: shared primitives / design tokens require a bound Tier 2+ plan when enabled
    if cfg["require_plan_for_shared"] and not plans:
        shared_globs = cfg["component_dirs"] + cfg["token_owners"]
        touched_shared = sorted({
            path for _st, _old, path in entries
            if shared_globs and _matches_any(shared_globs, path)
            and not _is_non_ui_path(path) and not _is_test_or_story_path(path)
        })
        if touched_shared and not _lane_rule_four(root, base, lane_pins):
            shown = ", ".join(touched_shared[:5])
            more = f" (+{len(touched_shared) - 5} more)" if len(touched_shared) > 5 else ""
            hard.append(
                f"ui-hygiene: branch touches shared UI primitives/tokens ({shown}{more}) without a "
                f"bound Tier 2+ plan — shared primitives and design tokens are Tier 2 (risk-tiers.md)"
            )

    # Rule 3: new shared components under `component_dirs` must appear in `component_catalog`
    if cfg["component_dirs"] and cfg["component_catalog"]:
        added_components = sorted({
            path for st, _old, path in entries
            if st == "A" and _matches_any(cfg["component_dirs"], path) and _is_component_impl_path(path)
        })
        if added_components:
            cat_rel = cfg["component_catalog"]
            cat_path = root / cat_rel
            top = root.resolve()
            try:
                cat_res = cat_path.resolve(strict=True)
                cat_res.relative_to(top)
                cat_text = cat_res.read_text(encoding="utf-8") if cat_res.is_file() else None
            except (OSError, UnicodeDecodeError, ValueError, RuntimeError):
                cat_text = None
            if cat_text is None:
                hard.append(f"ui-hygiene: configured `component_catalog` `{cat_rel}` is missing or unreadable")
            else:
                for rel in added_components:
                    name = Path(rel).name
                    stem = Path(rel).stem
                    present = (rel in cat_text or name in cat_text
                               or bool(re.search(rf"\b{re.escape(stem)}\b", cat_text)))
                    if not present:
                        hard.append(
                            f"{rel}: new shared component is not listed in `{cat_rel}` — register "
                            f"it in the single-owner component catalog or reuse an existing primitive"
                        )

    # Rules 1 & 2: inspect added lines of non-deleted UI code/style files
    color_targets: set[str] = set()
    sink_targets: set[str] = set()
    for st, _old, path in entries:
        if st == "D" or not _is_hygiene_code_path(path):
            continue
        if (cfg["check_color_literals"] and color_globs and _matches_any(color_globs, path)
                and not _matches_any(cfg["color_token_owners"], path)
                and not _matches_any(cfg["token_allowlist"], path)):
            color_targets.add(path)
        if cfg["check_raw_sinks"] and not plans and sink_globs and _matches_any(sink_globs, path):
            sink_targets.add(path)

    scan_files = sorted(color_targets | sink_targets)
    if scan_files:
        added_by_file, diff_err = _added_lines_by_file(root, base, scan_files)
        if diff_err or added_by_file is None:
            hard.append(diff_err or "ui-hygiene: cannot inspect diff")
            return hard, soft
        for path in scan_files:
            is_style = Path(path).suffix.lower() in _STYLE_EXTS
            color_hits: list[tuple[int, str]] = []
            sink_hits: list[tuple[int, str]] = []
            for lineno, raw_line in added_by_file.get(path, ()):
                code_line = _strip_comments(raw_line,
                                            line_comments=Path(path).suffix.lower() != ".css")
                if not code_line:
                    continue
                if path in color_targets:
                    lit = _find_color_literal(code_line, is_style=is_style)
                    if lit:
                        color_hits.append((lineno, lit))
                if path in sink_targets:
                    m = _RAW_SINK_RE.search(code_line)
                    if m:
                        sink_hits.append((lineno, m.group(0).strip()))
            for lineno, lit in color_hits[:_MAX_FINDINGS_PER_FILE]:
                hard.append(
                    f"{path}:{lineno}: raw color literal `{lit}` outside token owners — "
                    f"use a design token/CSS variable"
                )
            if len(color_hits) > _MAX_FINDINGS_PER_FILE:
                hard.append(f"{path}: … (+{len(color_hits) - _MAX_FINDINGS_PER_FILE} more raw color literals)")
            for lineno, sink in sink_hits[:_MAX_FINDINGS_PER_FILE]:
                hard.append(
                    f"{path}:{lineno}: raw HTML sink `{sink}` added without a bound Tier 2+ plan "
                    f"(risk-tiers.md: raw HTML sinks require a Tier 2+ plan and independent review)"
                )
            if len(sink_hits) > _MAX_FINDINGS_PER_FILE:
                hard.append(f"{path}: … (+{len(sink_hits) - _MAX_FINDINGS_PER_FILE} more raw HTML sinks)")

    return hard, soft


def _find_consumers(root: Path, targets: list[str]) -> dict[str, list[str]] | None:
    """Static consumer lookup across tracked UI/code files (stdlib-only, bounded,
    symlink-confined, excluding test/story files and each target itself).
    Returns `None` if `git ls-files` fails."""
    if not targets:
        return {}
    raw = _git_bytes(root, "--no-optional-locks", "ls-files", "-z")
    if raw is None:
        return None
    candidates = [
        p for p in raw.decode("utf-8", errors="surrogateescape").split("\0")
        if p and _is_hygiene_code_path(p)
    ][:_MAX_CONSUMER_FILES]

    patterns: dict[str, list[re.Pattern[str]]] = {}
    for target in targets:
        p = Path(target)
        stem = p.stem
        name = p.name
        is_style = p.suffix.lower() in _STYLE_EXTS
        pats: list[re.Pattern[str]] = []
        if stem:
            name_alt = f"(?:{re.escape(name)}|{re.escape(stem)})" if name != stem else re.escape(stem)
            path_tail = r"""(?:[^'"()\s]*/|\./)?""" + name_alt + r"""(?:\.[a-z0-9]+)?(?:\?[^'"()\s]*)?"""
            pats.append(re.compile(
                r"""(?:(?:from\s+|import\s*\(\s*|require\s*\(\s*|import\s+|@import\s+(?:url\(\s*)?)"""
                r"""['"]""" + path_tail + r"""['"]"""
                r"""|@import\s+url\(\s*""" + path_tail + r"""\s*\))""",
                re.IGNORECASE,
            ))
            if not is_style and len(stem) >= 2 and stem[0].isupper():
                pats.append(re.compile(
                    r"\bimport\s+(?:type\s+)?(?:[A-Za-z_$][\w$]*\s*,\s*)?\{[^}]*\b"
                    + re.escape(stem) + r"\b[^}]*\}\s*from\b",
                    re.DOTALL,
                ))
        patterns[target] = pats

    top = root.resolve()
    hits: dict[str, list[str]] = {t: [] for t in targets}
    for cand in candidates:
        try:
            cpath = (root / cand).resolve(strict=True)
            cpath.relative_to(top)
            if not cpath.is_file() or cpath.stat().st_size > _MAX_CONSUMER_BYTES:
                continue
            text = cpath.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError, RuntimeError):
            continue
        for target, pats in patterns.items():
            if cand == target:
                continue
            if any(rx.search(text) for rx in pats):
                hits[target].append(cand)
    return {t: sorted(v) for t, v in hits.items()}


def hygiene_bundle_lines(root: Path, base_ref: str | None) -> list[str]:
    """For the review bundle: shared-primitive consumer blast-radius, newly added
    shared components, and any UI hygiene findings. Returns `[]` when unconfigured."""
    cfg, errs = _load_hygiene_config(root, base_ref)
    if errs:
        return [f"- {e}" for e in errs]
    if cfg is None or not base_ref:
        return []
    base, fork_err = _resolve_fork_point(root, base_ref)
    if fork_err or not base:
        return [f"- {fork_err or f'ui-hygiene: cannot determine fork point against {base_ref}'}"]
    entries = _hygiene_diff_entries(root, base)
    if entries is None:
        return [f"- ui-hygiene: cannot list changed files against {base_ref}"]

    out: list[str] = []
    added_shared = sorted({
        path for st, _old, path in entries
        if st == "A" and cfg["component_dirs"] and _matches_any(cfg["component_dirs"], path)
        and _is_component_impl_path(path)
    })
    if added_shared:
        shown = ", ".join(f"`{p}`" for p in added_shared[:10])
        more = f" (+{len(added_shared) - 10} more)" if len(added_shared) > 10 else ""
        out.append(f"- New shared component(s): {shown}{more}")

    shared_globs = cfg["component_dirs"] + cfg["token_owners"]
    modified_shared = sorted({
        path for st, _old, path in entries
        if st in ("M", "D") and shared_globs and _matches_any(shared_globs, path)
        and not _is_non_ui_path(path) and not _is_test_or_story_path(path)
        and Path(path).name.lower() not in _BARREL_NAMES
    })
    if modified_shared:
        consumers = _find_consumers(root, modified_shared)
        if consumers is None:
            out.append("- Blast radius unavailable (`git ls-files` failed)")
        else:
            for target in modified_shared:
                c_list = consumers.get(target, [])
                if not c_list:
                    out.append(f"- Blast radius `{target}`: 0 static consumers found")
                else:
                    top5 = ", ".join(f"`{c}`" for c in c_list[:5])
                    more = f", … (+{len(c_list) - 5} more)" if len(c_list) > 5 else ""
                    out.append(f"- Blast radius `{target}`: {len(c_list)} consumer(s) — {top5}{more}")

    try:
        plans = bound_plans(root, base_ref)
    except Exception:  # noqa: BLE001 — bundle should still report hygiene
        plans = {}
    h_hard, h_soft = hygiene_findings(root, base_ref, plans, registries(root),
                                      cfg=cfg, base=base, entries=entries)
    for item in h_hard[:10]:
        out.append(f"- **Hygiene finding:** {item}")
    if len(h_hard) > 10:
        out.append(f"- … (+{len(h_hard) - 10} more hygiene findings)")
    for note in h_soft:
        out.append(f"- Hygiene note: {note}")
    return out


# --- the gate -----------------------------------------------------------------------

def _branch_paths(root: Path) -> set[str] | None:
    import test_select  # noqa: PLC0415

    try:
        return test_select.changed_paths(root, None)
    except test_select.Unjudgeable:
        return None


def check(root: Path, *, lane_pins: tuple[str, str] | None = None) -> tuple[list[str], list[str]]:
    hard: list[str] = []
    soft: list[str] = []
    wt_hygiene = root / HYGIENE_CONFIG
    has_wt_hygiene = wt_hygiene.is_symlink() or wt_hygiene.exists()
    try:
        ref = integration_ref(root)
    except GitReadError as exc:
        return [f"cannot read the integration ref: {exc}"], soft
    if ref is None:
        if has_wt_hygiene:
            _cfg, h_errs = _load_hygiene_config(root, None)
            if h_errs:
                return h_errs, soft
        if not ((root / PLANS_ACTIVE).is_dir() or (root / SPECS_DIR).is_dir() or has_wt_hygiene):
            return hard, soft  # no plan or hygiene config anywhere: nothing a fork point could decide
        from check_review import forkless_refs, is_shallow  # noqa: PLC0415

        try:
            forkless = forkless_refs(root)
        except GitReadError as exc:  # git that cannot run (#430)
            return [f"cannot read the integration ref: {exc}"], soft
        if forkless:  # a ref exists but no fork point: unknown is no pass (#302)
            remedy = ("this clone is shallow: `git fetch --unshallow`" if is_shallow(root)
                      else f"fetch the history of {forkless[0]} the branch forked from")
            return [f"no fork point with {', '.join(forkless)} in this history — which plans this "
                    f"branch adds is unknown, so none is checked; {remedy}"], soft
        return hard, ["no branch range against an integration ref — no plan is checked"]

    hygiene_cfg, hygiene_errs = _load_hygiene_config(root, ref)
    hard.extend(hygiene_errs)
    plans = bound_plans(root, ref)
    if not plans:
        if hygiene_cfg is not None:
            h_hard, h_soft = hygiene_findings(root, ref, plans, registries(root), cfg=hygiene_cfg,
                                             lane_pins=lane_pins)
            hard.extend(h_hard)
            soft.extend(h_soft)
        return hard, soft
    regs = registries(root)
    globs, declared = ui_globs(root, ref, regs)
    if not declared:
        soft.append("no UI paths declared (`areas.ui` in testing.local.json, or a design "
                    "contract's `paths`) — the gate cannot tell UI work; `\"ui\": []` says there is none")
    changed = _branch_paths(root)
    if changed is None:
        branch_ui = True
        soft.append("the branch's change cannot be listed — every bound plan is held to the block")
    else:
        branch_ui = any(path_matches(g, p) for p in changed if not _is_non_ui_path(p) for g in globs)
    by_surface = {r["surface"]: r for r in regs}
    for rel, raw in sorted(plans.items()):
        text = _readable(raw)
        contracts = declared_contracts(text, regs)
        blocks, opt_outs = parse_blocks(text)
        if opt_outs and not blocks:
            line, reason = opt_outs[0]
            if contracts:
                hard.append(f"{rel}:{line}: `ui-check: n/a`, but the plan declares "
                            f"{', '.join(contracts)} — a contract's UI is never only carried along")
            elif not re.search(r"\w", reason):
                hard.append(f"{rel}:{line}: `ui-check: n/a` without a reason")
            continue
        if not (contracts or branch_ui or blocks):
            continue
        if not blocks:
            why = (f"it declares {', '.join(contracts)}" if contracts else
                   "the branch changes UI paths")
            hard.append(f"{rel}: no `ui-check:` block — {why}; answer each axis ({', '.join(AXES)}), "
                        f"or `ui-check: n/a — <reason>` if this plan only carries UI along")
            continue
        for surface in contracts:
            # one contract may answer in an unnamed block; several each need their own
            if surface not in blocks and not (len(contracts) == 1 and "" in blocks):
                hard.append(f"{rel}: declares {surface} but has no `ui-check {surface}:` block — "
                            f"one block per surface")
        for surface, (header, entries) in blocks.items():
            reg = by_surface.get(surface) or (by_surface.get(contracts[0]) if len(contracts) == 1 else None)
            hard += block_findings(root, rel, header, entries, reg, regs)
    if hygiene_cfg is not None:
        h_hard, h_soft = hygiene_findings(root, ref, plans, regs, cfg=hygiene_cfg, lane_pins=lane_pins)
        hard.extend(h_hard)
        soft.extend(h_soft)
    return hard, soft


def summary(root: Path, texts: dict[str, str]) -> list[str]:
    """For the review bundle and the digest: each plan's block with its counts, and
    every `ui-check: n/a` line with its reason — what the reviewer has to judge."""
    out: list[str] = []
    for rel, raw in sorted(texts.items()):
        blocks, opt_outs = parse_blocks(_readable(raw))
        for line, reason in opt_outs:
            out.append(f"- `{rel}:{line}` ui-check **n/a** — {reason or '(no reason)'}: is its UI "
                       f"really only carried along?")
        for surface, (_header, entries) in blocks.items():
            na = sum(1 for _l, _a, v in entries if _NA.match(v))
            inherited = sum(1 for _l, _a, v in entries if v.lower() == "inherited")
            rules = next((v for _l, a, v in entries if a == "rules"), "")
            out.append(f"- `{rel}` ui-check{' ' + surface if surface else ''}: {len(entries)} axes, "
                       f"{na} n/a, {inherited} inherited; rules: {rules or '(none)'}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--frontend-lane", nargs=2, metavar=("BASE", "STAGED"))
    args = parser.parse_args()
    pins = tuple(args.frontend_lane) if args.frontend_lane else None
    hard, soft = check(Path(args.root).resolve(), lane_pins=pins)
    for note in soft:
        print(f"ui-check: note: {note}")
    if hard:
        print("ui-check: FAILED:")
        for h in hard:
            print(f"  - {h}")
        return 1
    print("ui-check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
