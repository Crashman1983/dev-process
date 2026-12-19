#!/usr/bin/env python3
"""route_words: delivered words and required reads per route (structural rebuild, T0).

Maintainer tool, not shipped. It renders a release from a `git archive` snapshot of
`copier.yml` + `template/` (or from the working tree), seeds the in-repo fixtures of
`tests/fixtures/route-words/` into each rendered project, and builds every bundle,
prompt and adapter input with that render's OWN scripts (one subprocess per project),
so an old tag is measured by its old code.

    uv run tools/route_words.py --ref <tag> [--json FILE]     # a committed release
    uv run tools/route_words.py --worktree [--json FILE]      # this checkout as it is

Counting convention (one convention, applied identically to both renders):

- A route is a list of model calls. A call's delivered words are the whitespace words
  of everything it is handed: the start prompt, the adapter a slash command loads, the
  bundle the prompt points at, the refuter brief.
- Required reads: every document a path pointer in the call's input names (any path
  ending in `.md`, with or without a verb, negated or not — "Answer
  docs/process/rules/phase-implement.md", "do not re-read (docs/process/x.md)" alike),
  as a whole file, or only the named section when a heading is quoted, named after a
  comma, or linked by anchor; transitively through the read texts, each document
  (section) once per call. No sentence is parsed for obligation: what is pointed at is
  counted, on both renders the same. A pointer to a
  rule file whose text the call already carries is the same delivery and counts
  nothing. A file that does not exist in the render (an absent `.local` overlay)
  counts nothing.
- Supervised calls: the output schema handed to each attempt is part of its input.
- Schema retry: one more call with the same input (`schema-retry`, pinned as such).
- AC-2: `no_growth` — with every flag off no row grows against the previous release:
  words and reads at most the pin's (lead decision T9; v2.134's strict drop was a one-time
  aim), the supervised rows at the pin (`SUPERVISED_AT_PIN`, owner decision "Supervised
  input = previous release"), the review bundle's plan-quality shadow section the one
  allowance (`PLAN_QUALITY_WORDS`).
- Entries: each standalone harness selection is rendered; a phase is entered through
  that harness's own adapter (a dispatched worker loads its harness's command), and a
  document-only harness (`agents_md`) enters a phase by `AGENTS.md` and the process
  file its bullet names. Coverage is compared by full route ID (project, entry,
  variant), both ways.
"""
from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests/fixtures/route-words"
PIN = FIXTURES / "previous.json"
# the previous release is the tag the pin measured (its "ref"); no version string lives
# here, so a release bump has nothing to find in this file (test_release_tool)

_ALL_MODULES = ("speckit", "doc_drift_gate", "arch_onboarding", "feature_registry", "github_issues",
                "contracts", "git_hooks", "security_floor", "sbom", "telemetry", "arch_docs",
                "github_master", "design_contracts", "sim_pool", "tower_ui", "optimization",
                "inventories", "live_preview")
PROJECTS = {
    # copier's own defaults with the Claude harness
    "defaults": {"project_name": "demo"},
    # every module off (the tests' minimal project)
    "module-off": {"project_name": "demo", "harness": "claude",
                   "harnesses": {"claude": True, "antigravity": False, "copilot": False, "agents_md": False},
                   "modules": dict.fromkeys(_ALL_MODULES, False)},
    # each standalone harness selection besides Claude (copier's defaults otherwise)
    "antigravity": {"project_name": "demo", "harness": "antigravity"},
    "copilot": {"project_name": "demo", "harness": "copilot"},
    "agents-md": {"project_name": "demo", "harness": "agents_md"},
    # every module and every harness
    "all": {"project_name": "demo", "harness": "claude+antigravity",
            "harnesses": {"claude": True, "antigravity": True, "copilot": True, "agents_md": True},
            "modules": dict.fromkeys(_ALL_MODULES, True)},
}

# branch name, fixture overlays (one commit each), the issue the branch carries
BRANCHES = {
    "non-ui": ("feat/7-calc", ["non-ui", "delta", "post-pass"], 7),
    "ui-indirect": ("feat/8-format", ["ui-indirect"], 8),
    "ui-screens": ("feat/9-button", ["ui-screens"], 9),
    "gate": ("feat/10-probe", ["gate"], 10),
    # T5: the same gate change with its separate refuter's report committed — the real
    # supervised gate route where a separate refute is required (the reviewer rates it)
    "gate-refuted": ("feat/10-probe-refuted", ["gate", "refuted"], 10),
    "plan": ("plan/11-widget", ["plan", "plan-delta"], 11),
}
PLAN_REL = ".process-work/plans/2026-12-01-widget.md"
REVIEW_ADAPTERS = {"claude": ".claude/commands/review.md", "antigravity": ".agents/skills/review/SKILL.md",
                   "copilot": ".github/prompts/review.prompt.md", "agents_md": "AGENTS.md"}
ADAPTER_GLOBS = {"claude": ".claude/commands/*.md", "antigravity": ".agents/skills/*/SKILL.md",
                 "copilot": ".github/prompts/*.prompt.md", "agents_md": "AGENTS.md"}
# the documented bundle-only dispatches (verification-independence.md, "Dispatching")
BUNDLE_ONLY = {"Claude Code": "claude-p", "Codex CLI": "codex-exec",
               "An OpenAI-compatible model through opencode": "opencode", "Any chat model": "chat"}


# --- the render -------------------------------------------------------------------------

def _sh(cwd: Path, *argv: str, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, env=env)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(argv)} failed in {cwd}: {r.stderr[-800:]}")
    return r


def snapshot(ref: str | None, dest: Path) -> Path:
    """`copier.yml` + `template/` at `ref` (git archive), or the working tree for None."""
    dest.mkdir(parents=True)
    if ref is None:
        shutil.copy2(REPO / "copier.yml", dest / "copier.yml")
        shutil.copytree(REPO / "template", dest / "template",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        return dest
    blob = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", ref, "copier.yml", "template"],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        tar.extractall(dest, filter="data")
    return dest


def _git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1")
    return env


def _overlay(proj: Path, name: str) -> None:
    src = FIXTURES / name
    for path in sorted(src.rglob("*")):
        if path.is_file():
            target = proj / path.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            # a fresh mtime: a copied one can equal the index's and hide a same-size edit from git
            shutil.copyfile(path, target)


def render(src: Path, dest: Path, data: dict) -> Path:
    import copier  # noqa: PLC0415 — a maintainer dependency of this repository

    copier.run_copy(str(src), str(dest), data=data, defaults=True, unsafe=True, quiet=True)
    env = _git_env()
    _sh(dest, "git", "init", "-q", "-b", "main", env=env)
    cfg = dest / "docs/process/testing.local.json"
    local = json.loads(cfg.read_text()) if cfg.exists() else {}
    local.setdefault("areas", {})["ui"] = ["app/ui/**"]
    cfg.write_text(json.dumps(local, indent=2) + "\n")
    _overlay(dest, "base")
    # fixed, increasing commit times: what the bundle says about the age of screenshots
    # against the last UI commit must not depend on two commits sharing a second
    stamp = iter(range(1_765_000_000, 1_765_000_000 + 3600, 60))

    def commit(message: str) -> None:
        when = f"@{next(stamp)} +0000"
        _sh(dest, "git", "add", "-A", env=env)
        _sh(dest, "git", "commit", "-qm", message, env={**env, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
    commit("base")
    for branch, overlays, _issue in BRANCHES.values():
        _sh(dest, "git", "checkout", "-q", "-b", branch, "main", env=env)
        for name in overlays:
            _overlay(dest, name)
            commit(f"fixture: {name}")
            if _sh(dest, "git", "tag", "-l", f"fx-{name}", env=env).stdout.strip() == "":  # first use names it
                _sh(dest, "git", "tag", f"fx-{name}", env=env)
    _sh(dest, "git", "checkout", "-q", "main", env=env)
    return dest


# --- what runs inside a rendered project (its own scripts) ------------------------------

PROBE = r'''
import ast, json, subprocess, sys, tempfile
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root / "scripts/process"))
spec = json.loads(sys.argv[1])
out = {"bundles": {}, "prompts": {}, "supervised": {}, "returns": []}

def git(*a):
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)

def bundle(branch, args):
    git("checkout", "-q", branch)
    r = subprocess.run([sys.executable, "scripts/process/make_review_bundle.py", "--skip-preflight", *args],
                       cwd=root, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else "BUNDLE FAILED " + r.stderr[-400:]

for key, (branch, args) in spec["bundles"].items():
    out["bundles"][key] = bundle(branch, args)

import dispatch
src = Path(dispatch.__file__).read_text()
fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "prompt_for")
returns = sorted(n.lineno for n in ast.walk(fn) if isinstance(n, ast.Return))
out["returns"] = returns
seen = set()
def tracer(frame, event, arg):
    if frame.f_code is dispatch.prompt_for.__code__:
        def local(f, e, a):
            if e == "line":
                seen.add(f.f_lineno)
            return local
        return local
    return None
for key, kwargs in spec["prompts"].items():
    seen.clear()
    sys.settrace(tracer)
    try:
        text = dispatch.prompt_for(**kwargs)
    finally:
        sys.settrace(None)
    out["prompts"][key] = {"text": text, "returns": sorted(seen & set(returns))}

import _dispatch_codex as codex
real_run = codex.subprocess.run
def run(argv, *a, **k):
    if argv and str(argv[1]).endswith("make_review_bundle.py") and "--skip-preflight" not in argv:
        argv = [argv[0], argv[1], "--skip-preflight", *argv[2:]]
    return real_run(argv, *a, **k)
codex.subprocess.run = run
for key, (branch, kwargs) in spec["supervised"].items():
    git("checkout", "-q", branch)
    lens = kwargs.pop("blocked_lens", None)
    if lens:  # another lens of a round that already blocked this head: lens A's attest commit
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                              text=True).stdout.strip()
        base = subprocess.run(["git", "merge-base", "main", "HEAD"], cwd=root, check=True,
                              capture_output=True, text=True).stdout.strip()
        git("checkout", "-q", "-b", "probe-blocked-lens")
        shard = root / ".process-work/journal/2026-12-01-lens.md"
        shard.parent.mkdir(parents=True, exist_ok=True)
        shard.write_text(f"REVIEW work={lens} tier=2 reviewer=r model=m independence=bundle,non-implementing "
                         f"base={base} head={head} verdict=block round=1\n")
        git("add", "-A")
        git("commit", "-q", "-m", f"docs: attest {lens} round 1, lens a")
    parent = Path(tempfile.mkdtemp())
    try:
        review = codex.prepare_review(root, parent, **kwargs)
        prompt = codex.review_prompt(review)
        out["supervised"][key] = {"prompt": prompt,
                                  "bundle": Path(review["binding"]["bundle"]).read_text(),
                                  # the output schema every attempt is handed (--output-schema / --json-schema)
                                  "schema": Path(review["schema"]).read_text(),
                                  "gate_code": review["gate_code"]}
    except Exception as exc:  # measured as a failure, never as zero words
        out["supervised"][key] = {"error": f"{type(exc).__name__}: {exc}"}
git("checkout", "-q", "main")
print(json.dumps(out))
'''


def probe_spec() -> dict:
    model = "test-model"
    calc, fmt, button, gate, plan = (BRANCHES[k][0] for k in ("non-ui", "ui-indirect", "ui-screens", "gate", "plan"))
    common = {"issue": 7, "tier": 2, "branch": calc, "model": model}
    return {
        "bundles": {
            "code-non-ui": (calc + "~2", ["--base", "main", "--tier", "2"]),
            "code-ui-indirect": (fmt, ["--base", "main", "--tier", "2"]),
            "code-ui-screens": (button, ["--base", "main", "--tier", "2"]),
            "code-gate": (gate, ["--base", "main", "--tier", "2"]),
            "code-delta": (calc + "~1", ["--base", "main", "--since", "fx-non-ui"]),
            "code-post-pass": (calc, ["--base", "main", "--since", "fx-delta"]),
            "plan": (plan + "~1", ["--base", "main", "--plan", "widget", "--plan-review"]),
            "plan-delta": (plan, ["--base", "main", "--plan", "widget", "--plan-review", "--since", "fx-plan"]),
        },
        "prompts": {
            "brainstorm": {**common, "phase": "brainstorm"},
            "plan": {**common, "phase": "plan"},
            "execute": {**common, "phase": "execute"},
            "execute-fix": {**common, "phase": "execute", "fix_report": ".process-work/reviews/r1.md"},
            "execute-quick": {**common, "phase": "execute", "tier": 1, "quick": True},
            "execute-warm-t1": {**common, "phase": "execute", "tier": 1, "warm": True},
            "execute-warm-t2": {**common, "phase": "execute", "warm": True},
            "review-plan": {**common, "phase": "review", "plan_review": True, "plan_paths": [PLAN_REL]},
            "review-plan-text": {**common, "phase": "review", "plan_review": True, "plan_paths": [PLAN_REL],
                                 "attests": False},
            "review-text": {**common, "phase": "review", "attests": False},
            "review": {**common, "phase": "review"},
        },
        "supervised": {
            "code": (calc + "~2", {"tier": 2, "plan_review": False, "plan_paths": [], "work": "7"}),
            "plan": (plan + "~1", {"tier": 2, "plan_review": True, "plan_paths": [PLAN_REL]}),
            "gate": (gate, {"tier": 2, "plan_review": False, "plan_paths": [], "work": "10"}),
            "gate-refuted": (BRANCHES["gate-refuted"][0],
                             {"tier": 2, "plan_review": False, "plan_paths": [], "work": "10"}),
        },
    }


def probe(proj: Path) -> dict:
    r = subprocess.run([sys.executable, "-c", PROBE, json.dumps(probe_spec())], cwd=proj,
                       capture_output=True, text=True, env=_git_env())
    if r.returncode:
        raise RuntimeError(f"probe failed in {proj}: {r.stderr[-1500:]}")
    return json.loads(r.stdout)


# --- the supervised review input, against the previous release's -----------------------

# owner decision "Supervised input = previous release": the supervised prompt and bundle of a
# Tier 2 code review, a gate-code review (with and without a bound refuter report) and a plan
# review, rendered on the fixtures above from the previous release and masked, are committed
# here; `tests/test_supervised_input.py` renders this tree the same way and compares
SUPERVISED_INPUT = FIXTURES / "supervised-input"
SUPERVISED_INPUT_PROJECT = "module-off"
# pinned only, never measured (no route-words row): the Tier 2 code review as another lens of a
# round that already blocked its head — the grammar's `attest.py --round` instruction
SUPERVISED_INPUT_ONLY = {
    "code-lens": (BRANCHES["non-ui"][0] + "~2",
                  {"tier": 2, "plan_review": False, "plan_paths": [], "work": "7", "blocked_lens": "7"}),
}


def mask(text: str, proj: Path, shas: list[str]) -> str:
    """What differs between two renders of the same input: the temp bundle path, the render
    root, commit SHAs (full or abbreviated) and dates (the plan slug's among them)."""
    text = re.sub(r"(Read the review bundle at )\S+", r"\1<BUNDLE>", text)
    text = text.replace(str(proj), "<ROOT>")
    for sha in shas:
        text = re.sub(rf"\b{sha[:7]}[0-9a-f]{{0,33}}\b", "<SHA>", text)
    return re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "<DATE>", text)


def supervised_inputs(ref: str | None, work: Path | None = None) -> dict[str, str]:
    """{"<kind>.prompt" | "<kind>.bundle": masked text} for the supervised kinds, rendered
    from `ref` (None: this working tree) with that render's own scripts."""
    tmp = Path(tempfile.mkdtemp(prefix="supervised-input-", dir=work))
    try:
        proj = render(snapshot(ref, tmp / "src"), tmp / "p", PROJECTS[SUPERVISED_INPUT_PROJECT])
        spec = {"bundles": {}, "prompts": {}, "supervised": {**probe_spec()["supervised"], **SUPERVISED_INPUT_ONLY}}
        env = {**_git_env(), "TMPDIR": str(tmp)}  # the probe's review folders go with the render
        r = subprocess.run([sys.executable, "-c", PROBE, json.dumps(spec)], cwd=proj,
                           capture_output=True, text=True, env=env)
        if r.returncode:
            raise RuntimeError(f"probe failed in {proj}: {r.stderr[-1500:]}")
        shas = _sh(proj, "git", "rev-list", "--all", env=_git_env()).stdout.split()
        # a journal line names commit SHAs, so its blob id (a diff's `index` line) differs too
        shas += [row.split()[0] for row in _sh(proj, "git", "rev-list", "--all", "--objects", "--",
                                               ".process-work/journal", env=_git_env()).stdout.splitlines()
                 if row.split()[1:] and row.split()[1].startswith(".process-work/journal/")]
        out = {}
        for kind, sup in json.loads(r.stdout)["supervised"].items():
            if "error" in sup:
                raise RuntimeError(f"supervised {kind}: {sup['error']}")
            for part in ("prompt", "bundle"):
                out[f"{kind}.{part}"] = mask(sup[part], proj, shas)
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- reads ------------------------------------------------------------------------------

_SENTENCE = re.compile(r"(?<=[.!?:;])\s+(?=[A-Z`*\[(])|\n\s*\n|\n[-*] ")
_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.md)(#[\w-]+)?")
_SECTION = re.compile(r'^\s*(?:\)|`)?\s*(?:,|\(|—)?\s*[("“]+([^"”)]{3,80})["”]')
# an implicit pointer: a path inside a parenthesis; a section may follow it after a comma
_PAREN = re.compile(r"\(([^()]*\.md\b[^()]*)\)")
_BARE_SECTION = re.compile(r"^`?\s*,\s*([A-Z][\w -]{2,40}?)\s*(?=[;)]|$)")


def pointers(text: str) -> list[tuple[str, str | None, str | None]]:
    """(path, section name, anchor) of every path pointer in `text` — no verb or negation parsed."""
    found = []

    def take(m: re.Match, rest: str) -> None:
        rel, anchor = m.group(1), (m.group(2) or "")[1:] or None
        if rel.startswith((".process-work", "/")) or "<" in rel:
            return
        after = _SECTION.match(rest) or _BARE_SECTION.match(rest)
        found.append((rel, after.group(1) if after else None, anchor))

    # a path in a parenthesis may name its section after a comma; the sentences below no
    # longer see it
    for paren in _PAREN.finditer(text):
        body = paren.group(1)
        for m in _PATH.finditer(body):
            take(m, body[m.end():])
    text = _PAREN.sub(lambda m: " " * len(m.group(0)), text)
    for sentence in _SENTENCE.split(text):
        if not sentence:
            continue
        for m in _PATH.finditer(sentence):
            take(m, sentence[m.end():])
    return found


def _resolve(proj: Path, rel: str) -> Path | None:
    for cand in (proj / rel, proj / "docs/process" / rel, proj / "docs/process" / Path(rel).name):
        if cand.is_file() and cand.resolve().is_relative_to(proj.resolve()):
            return cand
    return None


def _slug(heading: str) -> str:
    return re.sub(r"[^\w\s-]", "", heading.lower()).strip().replace(" ", "-")


def _section(text: str, name: str | None, anchor: str | None) -> str | None:
    """The section under the heading named (by text or by anchor), else None."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s+(.*)$", line)
        bold = re.match(r"^\*\*(.+?)\.?\*\*", line)
        title = m.group(2).strip() if m else (bold.group(1).strip() if bold else None)
        if title is None:
            continue
        if (name and title.lower().startswith(name.lower().rstrip("."))) or (anchor and _slug(title) == anchor):
            if m:
                level = len(m.group(1))
                end = next((j for j in range(i + 1, len(lines))
                            if re.match(rf"^#{{1,{level}}}\s", lines[j])), len(lines))
            else:
                end = next((j for j in range(i + 1, len(lines)) if re.match(r"^\*\*.+?\*\*", lines[j])
                            or re.match(r"^#+\s", lines[j])), len(lines))
            return "\n".join(lines[i:end])
    return None


def reads(proj: Path, delivered: str, trace: list | None = None, scope: str | None = None) -> int:
    """Words of every required read reached from `delivered`, each once (see the docstring).
    `scope`: the part of `delivered` whose pointers this entry follows (a document-only
    harness's phase bullet and its shared text), when that is not all of it."""
    flat = " ".join(delivered.split())
    seen: set[tuple[str, str]] = set()
    sections: dict[str, int] = {}  # words counted per file for its sections, until the whole file comes
    total = 0
    queue = [delivered if scope is None else scope]
    while queue:
        text = queue.pop()
        for rel, name, anchor in pointers(text):
            path = _resolve(proj, rel)
            if path is None:
                continue
            body = path.read_text(encoding="utf-8", errors="replace")
            part = _section(body, name, anchor) if (name or anchor) else None
            key = (str(path), (name or anchor or "") if part is not None else "")
            if key in seen or (str(path), "") in seen:
                continue
            seen.add(key)
            chosen = part if part is not None else body
            # the call already carries it (a rule file without its marker line): same delivery
            if " ".join(re.sub(r"\A<!-- rule: [^>]* -->\n", "", chosen).split()) in flat:
                continue
            words = len(chosen.split())
            if part is None:  # the whole file replaces the sections already counted
                total -= sections.pop(str(path), 0)
            else:
                sections[str(path)] = sections.get(str(path), 0) + words
            total += words
            if trace is not None:
                trace.append((rel, key[1], words))
            queue.append(chosen)
    return total


# --- the manifest -----------------------------------------------------------------------

def _adapter(proj: Path, rel: str) -> str:
    path = proj / rel
    return path.read_text(encoding="utf-8") if path.is_file() else ""


# the review inputs an adapter review row is measured with (a bundle each), and the bundle-only set
REVIEW_KINDS = ("code-non-ui", "code-ui-indirect", "code-ui-screens", "code-gate", "code-delta", "plan", "plan-delta")
BUNDLE_KINDS = ("code-non-ui", "code-ui-indirect", "code-ui-screens", "code-gate", "code-delta",
                "code-post-pass", "plan", "plan-delta")
SUPERVISED_KINDS = ("code", "plan", "gate", "gate-refuted")
SUPERVISED_HARNESSES = ("codex", "antigravity")
# every supervised route's first answer and its schema retry: the previous release measured the
# same two calls as its `major-only-retry` row (that release had no return turn)
SCHEMA_RETRY = "schema-retry"
# a dispatched worker loads its own harness's command for the prompt's slash command
WORKER_ADAPTERS = {"claude": ".claude/commands/{}.md", "antigravity": ".agents/skills/{}/SKILL.md"}
AGENTS = "AGENTS.md"
DOCUMENT_ONLY = "invoke a phase by reading the named process file"
_BULLET = re.compile(r"^- \*\*(\w+)\*\* — ", re.M)


def agents_phases(text: str) -> dict[str, str]:
    """A document-only `AGENTS.md`'s phase entries: {phase: the text that entry follows —
    the file without the other phases' bullets}. {} where the harness has native commands."""
    if DOCUMENT_ONLY not in " ".join(text.split()):
        return {}
    marks = list(_BULLET.finditer(text))
    spans = {}
    for i, m in enumerate(marks):
        blank = text.find("\n\n", m.start())
        end = marks[i + 1].start() if i + 1 < len(marks) else (blank if blank != -1 else len(text))
        spans[m.group(1)] = (m.start(), end)
    out = {}
    for name in spans:
        scope = text
        for other, (a, b) in sorted(spans.items(), key=lambda kv: -kv[1][0]):
            if other != name:
                scope = scope[:a] + scope[b:]
        out[name] = scope
    return out


def _review_rows(row, project: str, entry: str, text: str, b: dict, scope: str | None = None) -> None:
    sc = None if scope is None else [scope]
    for kind in REVIEW_KINDS:
        row(f"{project}/{entry}/{kind}", "review", entry, project, [[text, b[kind]]], sc)
    # the P..H report-and-attest flow (no bundle): its own row where the adapter documents it
    if "P..H" in text:
        row(f"{project}/{entry}/post-pass-no-bundle", "review", entry, project, [[text]], sc)
    row(f"{project}/{entry}/post-pass-bundle", "review", entry, project, [[text, b["code-post-pass"]]], sc)


def manifest(projects: dict[str, Path], probes: dict[str, dict]) -> list[dict]:
    """Every row: id, group, entry (the entry point it measures), project, calls (each a
    list of delivered texts) and, where an entry follows only part of its input, scopes."""
    rows: list[dict] = []

    def row(rid: str, group: str, entry: str, project: str, calls: list[list[str]],
            scopes: list | None = None) -> None:
        rows.append({"id": rid, "group": group, "entry": entry, "project": project, "calls": calls,
                     **({"scopes": scopes} if scopes else {})})

    for project, proj in projects.items():
        p = probes[project]
        b = p["bundles"]
        # native adapters: every rendered adapter is an entry point
        for harness, pattern in ADAPTER_GLOBS.items():
            if harness == "agents_md":
                continue
            for path in sorted(proj.glob(pattern)):
                rel = path.relative_to(proj).as_posix()
                name = path.parent.name if harness == "antigravity" else path.name.split(".")[0]
                entry = f"adapter:{harness}:{name}"
                if rel == REVIEW_ADAPTERS.get(harness):
                    _review_rows(row, project, entry, _adapter(proj, rel), b)
                else:
                    row(f"{project}/{entry}", "phase", entry, project, [[_adapter(proj, rel)]])
        # the document-only harness: each phase bullet of AGENTS.md, which names the process file it reads
        agents = _adapter(proj, AGENTS)
        for name, scope in agents_phases(agents).items():
            entry = f"adapter:agents_md:{name}"
            if name == "review":
                _review_rows(row, project, entry, agents, b, scope)
            else:
                row(f"{project}/{entry}", "phase", entry, project, [[agents]], [scope])
        # bundle-only dispatches: the bundle is the whole input
        for label, key in BUNDLE_ONLY.items():
            entry = f"bundle-only:{key}"
            for kind in BUNDLE_KINDS:
                row(f"{project}/{entry}/{kind}", "review", entry, project, [[b[kind]]])
        # dispatched start prompts: every prompt_for branch; the worker's harness loads its own command
        for harness, pattern in WORKER_ADAPTERS.items():
            if not (proj / pattern.format("x")).parent.parent.is_dir():
                continue
            for key, prompt in p["prompts"].items():
                text = prompt["text"]
                entry = "prompt_for:" + ",".join(str(n) for n in prompt["returns"])
                command = re.match(r"/(\w+)", text)
                adapter = _adapter(proj, pattern.format(command.group(1))) if command else ""
                rid = f"{project}/prompt/{harness}/{key}"
                if key.startswith("review"):
                    kind = "plan" if "plan" in key else "code-non-ui"
                    row(rid, "review", entry, project, [[text, adapter, b[kind]]])
                else:
                    row(rid, "phase", entry, project, [[text, adapter]])
        # the warm Tier 2 execute's fresh plan check runs on the plan bundle
        row(f"{project}/warm-plan-review", "review", "warm-plan-review", project, [[b["plan"]]])
        # supervised Codex and Antigravity: the same prompt, bundle and schema on both
        for harness in SUPERVISED_HARNESSES:
            for kind, sup in p["supervised"].items():
                entry = f"supervised:{harness}:{kind}"
                if "error" in sup:
                    row(f"{project}/{entry}", "review", entry, project, [["SUPERVISED FAILED " + sup["error"]]])
                    continue
                call = [sup["prompt"], sup["bundle"], sup["schema"]]
                row(f"{project}/{entry}", "review", entry, project, [call])
                row(f"{project}/{entry}/{SCHEMA_RETRY}", "review", f"retry:{harness}", project, [call] * 2)
        # the standalone refuter: its brief beside the change
        refute = _adapter(proj, "docs/process/refute.md")
        row(f"{project}/refuter/code", "refute", "refuter:code", project, [[refute, b["code-non-ui"]]])
        row(f"{project}/refuter/plan", "refute", "refuter:plan", project, [[refute, b["plan"]]])
        row(f"{project}/refuter/gate-fix", "refute", "refuter:gate-fix", project, [[refute, b["code-gate"]]])
    return rows


# rows compared with another pinned row: none since the pin measures the release whose rows
# these are (the schema retry as `schema-retry`, the gate review with its refuter's report as
# `gate-refuted`); kept so a renamed row can name its pinned one
PINNED_AS: dict[str, str] = {}


def pinned(rid: str) -> str:
    """The pinned row a measured row is compared with."""
    for new, old in PINNED_AS.items():
        if new in rid:
            rid = rid.replace(new, old)
    return rid


# Owner decision "Supervised input = previous release" (structural rebuild plan): the
# supervised review input (Codex, Antigravity) is the previous release's prompt and bundle word
# for word, so its rows stay at the pin.
SUPERVISED_AT_PIN = ("*/supervised:*",)
# Lead decision T9 (autopilot plan, owner autonomy mandate): the one always-on growth on a
# non-supervised review or refuter row — the review bundle's plan-quality section in shadow
# (`make_review_bundle._plan_quality`: the AC-BASE note and the PLAN-FACTS verdict that U8 puts
# in front of the reviewer unarmed). Words only, per call, at most the measured maximum; reads
# never grow.
PLAN_QUALITY_WORDS = 32
PLAN_QUALITY_GROUPS = ("review", "refute")


def no_growth(rid: str, old: dict, new: dict) -> bool:
    """AC-2 since v2.135 (lead decision T9): with every flag off no row grows against its
    pinned row — words and reads at most the pin's; a non-supervised review or refuter row
    may carry the plan-quality shadow section on top (`PLAN_QUALITY_WORDS` per call)."""
    allowance = 0
    if (new.get("group") in PLAN_QUALITY_GROUPS
            and not any(fnmatch.fnmatchcase(rid, pattern) for pattern in SUPERVISED_AT_PIN)):
        allowance = PLAN_QUALITY_WORDS * new["calls"]
    return new["words"] <= old["words"] + allowance and new["reads"] <= old["reads"]


def discover(projects: dict[str, Path], probes: dict[str, dict]) -> tuple[set[str], set[str]]:
    """(the full route IDs, the `prompt_for` branches), found from the renders themselves:
    the adapter files present, AGENTS.md's phase bullets, the documented bundle-only
    dispatches, the supervised runner, the refuter's brief — each with its variants."""
    found: set[str] = set()
    branches: set[str] = set()
    kinds_for = {"review": [*REVIEW_KINDS, "post-pass-bundle"]}
    for project, proj in projects.items():
        for harness, pattern in ADAPTER_GLOBS.items():
            if harness == "agents_md":
                continue
            for path in proj.glob(pattern):
                name = path.parent.name if harness == "antigravity" else path.name.split(".")[0]
                base = f"{project}/adapter:{harness}:{name}"
                if path.relative_to(proj).as_posix() == REVIEW_ADAPTERS[harness]:
                    found.update(f"{base}/{k}" for k in kinds_for["review"])
                    if "P..H" in path.read_text(encoding="utf-8"):
                        found.add(f"{base}/post-pass-no-bundle")
                else:
                    found.add(base)
        agents = _adapter(proj, AGENTS)
        for name in re.findall(_BULLET, agents) if DOCUMENT_ONLY in " ".join(agents.split()) else []:
            base = f"{project}/adapter:agents_md:{name}"
            if name == "review":
                found.update(f"{base}/{k}" for k in kinds_for["review"])
                if "P..H" in agents:
                    found.add(f"{base}/post-pass-no-bundle")
            else:
                found.add(base)
        doc = _adapter(proj, "docs/process/verification-independence.md")
        for label in re.findall(r"^- \*\*([^*]+?):?\*\*", doc.split("Dispatching is harness-plumbing", 1)[-1]
                                .split("\n\n**", 1)[0], re.M):
            found.update(f"{project}/bundle-only:{BUNDLE_ONLY.get(label, label)}/{k}" for k in BUNDLE_KINDS)
        dispatch = _adapter(proj, "scripts/process/dispatch.py")
        branches.update(f"prompt_for:{n}" for n in probes[project]["returns"])
        for harness, pattern in WORKER_ADAPTERS.items():
            if (proj / pattern.format("x")).parent.parent.is_dir():
                found.update(f"{project}/prompt/{harness}/{key}" for key in probe_spec()["prompts"])
        if "warm" in dispatch and "plan check" in dispatch:
            found.add(f"{project}/warm-plan-review")
        if (proj / "scripts/process/_dispatch_codex.py").is_file():
            for harness in SUPERVISED_HARNESSES:
                for kind in SUPERVISED_KINDS:
                    found.update({f"{project}/supervised:{harness}:{kind}",
                                  f"{project}/supervised:{harness}:{kind}/{SCHEMA_RETRY}"})
        refute = _adapter(proj, "docs/process/refute.md")
        if "## Refuting a plan" in refute:
            found.add(f"{project}/refuter/plan")
        if "Gate code needs it" in refute:
            found.update({f"{project}/refuter/code", f"{project}/refuter/gate-fix"})
    return found, branches


def entries(rows: list[dict]) -> set[str]:
    """The `prompt_for` branches the rows reach."""
    out = set()
    for r in rows:
        if r["entry"].startswith("prompt_for:"):
            out.update(f"prompt_for:{n}" for n in r["entry"].split(":", 1)[1].split(",") if n)
    return out


def measure(projects: dict[str, Path], rows: list[dict]) -> dict[str, dict]:
    out = {}
    memo: dict[tuple, int] = {}
    for r in rows:
        proj = projects[r["project"]]
        words = sum(len(part.split()) for call in r["calls"] for part in call)
        read = 0
        for i, call in enumerate(r["calls"]):
            text, scope = "\n\n".join(call), (r.get("scopes") or [None] * len(r["calls"]))[i]
            key = (r["project"], text, scope)
            if key not in memo:
                memo[key] = reads(proj, text, scope=None if scope is None else scope + "\n\n" + "\n\n".join(call[1:]))
            read += memo[key]
        failed = any("FAILED" in part[:40] for call in r["calls"] for part in call)
        out[r["id"]] = {"group": r["group"], "entry": r["entry"], "words": words, "reads": read,
                        "calls": len(r["calls"]), **({"failed": True} if failed else {})}
    return out


def _render_probe(name: str, src: str, dest: str) -> tuple[str, dict]:
    proj = render(Path(src), Path(dest), PROJECTS[name])
    return name, probe(proj)


def run(ref: str | None, work: Path | None = None, keep: bool = False) -> tuple[dict, set[str], set[str], set[str]]:
    """(values per row, the rows' IDs, the discovered route IDs, the `prompt_for` branches
    the rows miss) for one render; `keep` leaves the renders in place (printed)."""
    import multiprocessing  # noqa: PLC0415
    from concurrent.futures import ProcessPoolExecutor  # noqa: PLC0415

    tmp = Path(tempfile.mkdtemp(prefix="route-words-", dir=work))
    try:
        src = snapshot(ref, tmp / "src")
        projects = {name: tmp / name for name in PROJECTS}
        # fork where the platform has it: the workers inherit this module however it was loaded
        ctx = multiprocessing.get_context("fork") if "fork" in multiprocessing.get_all_start_methods() else None
        with ProcessPoolExecutor(max_workers=min(4, len(PROJECTS)), mp_context=ctx) as pool:
            probes = dict(pool.map(_render_probe, PROJECTS, [str(src)] * len(PROJECTS),
                                   [str(p) for p in projects.values()]))
        rows = manifest(projects, probes)
        found, branches = discover(projects, probes)
        return measure(projects, rows), {r["id"] for r in rows}, found, branches - entries(rows)
    finally:
        if keep:
            print(f"renders kept in {tmp}", file=sys.stderr)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--ref", help="a committed ref, e.g. the previous release tag")
    which.add_argument("--worktree", action="store_true", help="this checkout's working tree")
    ap.add_argument("--supervised-input", action="store_true",
                    help=f"write the masked supervised inputs to {SUPERVISED_INPUT.relative_to(REPO)} and stop")
    ap.add_argument("--json", help="write the values here (the pin: tests/fixtures/route-words/previous.json)")
    ap.add_argument("--compare", help="a pinned file to compare against")
    ap.add_argument("--keep", action="store_true", help="keep the rendered projects to inspect")
    args = ap.parse_args(argv)
    if args.supervised_input:
        SUPERVISED_INPUT.mkdir(parents=True, exist_ok=True)
        for name, text in supervised_inputs(None if args.worktree else args.ref).items():
            (SUPERVISED_INPUT / f"{name}.txt").write_text(text, encoding="utf-8")
        return 0
    values, rows, found, missed = run(None if args.worktree else args.ref, keep=args.keep)
    if rows != found or missed:
        print(f"manifest/route mismatch: rows only {sorted(rows - found)}; routes only {sorted(found - rows)}; "
              f"prompt_for branches without a row {sorted(missed)}", file=sys.stderr)
    payload = {"ref": args.ref or "worktree", "rows": values}
    if args.json:
        Path(args.json).write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    old = json.loads(Path(args.compare).read_text())["rows"] if args.compare else {}
    # with --compare, AC-2 decides the exit status too (fix check): no pin row, no growth (`no_growth`:
    # at most the pin, the plan-quality allowance on review rows), a failed render
    worse = []
    for rid, v in sorted(values.items()):
        o = old.get(pinned(rid))
        prev = f"{o['words']:>6} {o['reads']:>6} → " if o else ""
        print(f"{rid:<72} {prev}{v['words']:>6} {v['reads']:>6}{'  FAILED' if v.get('failed') else ''}")
        if v.get("failed"):
            worse.append(f"{rid}: render failed")
        if args.compare and not o:
            worse.append(f"{rid}: no pinned row")
        elif args.compare and not no_growth(rid, o, v):
            worse.append(f"{rid}: {o['words']}/{o['reads']} -> {v['words']}/{v['reads']}")
    for w in worse:
        print(f"grows: {w}", file=sys.stderr)
    return 0 if rows == found and not missed and not worse else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
