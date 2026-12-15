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
- Required reads: every document a read obligation in the call's input names
  (a sentence with re-read / read / consult / work through / follow / per / attack …
  and a path ending in `.md`), as a whole file, or only the named section when a
  heading is quoted or linked by anchor; transitively through the read texts, each
  document (section) once per call. A pointer to a rule file whose text the call
  already carries is the same delivery and counts nothing. A file that does not
  exist in the render (an absent `.local` overlay) counts nothing.
- Return turn and schema retry: a schema retry is one more call with the same input;
  the return turn (B) is a further call with its continuation. Where a release has no
  return, its invocation ends after the first answer.
"""
from __future__ import annotations

import argparse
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
    parent = Path(tempfile.mkdtemp())
    try:
        review = codex.prepare_review(root, parent, **kwargs)
        prompt = codex.review_prompt(review)
        out["supervised"][key] = {"prompt": prompt,
                                  "bundle": Path(review["binding"]["bundle"]).read_text(),
                                  "gate_code": review["gate_code"]}
        # B's return call, built by this render's own code from the same MAJOR-only first answer;
        # a release without it has no return (its invocation ends after the block)
        if hasattr(codex, "return_prompt"):
            out["supervised"][key]["return"] = codex.return_prompt(
                spec["major_only"], Path(review["schema"]).parent / "answer.1.json")
    except Exception as exc:  # measured as a failure, never as zero words
        out["supervised"][key] = {"error": f"{type(exc).__name__}: {exc}"}
git("checkout", "-q", "main")
print(json.dumps(out))
'''


# AC-2 for the B return rows (first call + return call): pending until T4's trimming, which
# set it to None — every row strict on words and reads.
RETURN_WORDS_PENDING = None

# the one schema-valid, MAJOR-only first answer both tags replay through the return turn
MAJOR_ONLY = {"verdict": "block", "stop": "none", "criteria": ["AC-1: tests/test_calc.py::test_add"], "refute": [],
              "findings": [{"sev": "major", "action": "fix", "kind": "implementation", "issue": "-",
                            "class": "testable", "rule": "-", "at": "src/calc.py:3", "origin": "draft",
                            "title": "add() drops the carry on a negative operand"},
                           {"sev": "minor", "action": "accept", "kind": "test-gap", "issue": "-",
                            "class": "judgment", "rule": "-", "at": "-", "origin": "draft",
                            "title": "the test names no boundary"}]}


def probe_spec() -> dict:
    model = "test-model"
    calc, fmt, button, gate, plan = (BRANCHES[k][0] for k in ("non-ui", "ui-indirect", "ui-screens", "gate", "plan"))
    common = {"issue": 7, "tier": 2, "branch": calc, "model": model}
    return {
        "major_only": MAJOR_ONLY,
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


# --- reads ------------------------------------------------------------------------------

_SENTENCE = re.compile(r"(?<=[.!?:;])\s+(?=[A-Z`*\[(])|\n\s*\n|\n[-*] ")
_VERB = re.compile(r"\b(re-read|read|reads|consult|work(?:ing)? through|follow|per|attack)\b", re.I)
_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.md)(#[\w-]+)?")
_SECTION = re.compile(r'^\s*(?:\)|`)?\s*(?:,|\(|—)?\s*[("“]+([^"”)]{3,80})["”]')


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


def pointers(text: str) -> list[tuple[str, str | None, str | None]]:
    """(path, section name, anchor) of every read obligation in `text`."""
    found = []
    for sentence in _SENTENCE.split(text):
        if not sentence or not _VERB.search(sentence):
            continue
        for m in _PATH.finditer(sentence):
            rel, anchor = m.group(1), (m.group(2) or "")[1:] or None
            if rel.startswith((".process-work", "/")) or "<" in rel:
                continue
            after = _SECTION.match(sentence[m.end():])
            found.append((rel, after.group(1) if after else None, anchor))
    return found


def reads(proj: Path, delivered: str, trace: list | None = None) -> int:
    """Words of every required read reached from `delivered`, each once (see the docstring)."""
    flat = " ".join(delivered.split())
    seen: set[tuple[str, str]] = set()
    sections: dict[str, int] = {}  # words counted per file for its sections, until the whole file comes
    total = 0
    queue = [delivered]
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


def manifest(projects: dict[str, Path], probes: dict[str, dict]) -> list[dict]:
    """Every row: id, group, entry (the entry point it measures), project, calls (each a
    list of delivered texts)."""
    rows: list[dict] = []

    def row(rid: str, group: str, entry: str, project: str, calls: list[list[str]]) -> None:
        rows.append({"id": rid, "group": group, "entry": entry, "project": project, "calls": calls})

    for project, proj in projects.items():
        p = probes[project]
        b = p["bundles"]
        # native adapters: every rendered adapter is an entry point
        for harness, pattern in ADAPTER_GLOBS.items():
            for path in sorted(proj.glob(pattern)):
                rel = path.relative_to(proj).as_posix()
                name = path.parent.name if harness == "antigravity" else path.name.split(".")[0]
                entry = f"adapter:{harness}:{name}"
                if rel == REVIEW_ADAPTERS.get(harness):
                    text = _adapter(proj, rel)
                    for kind in ("code-non-ui", "code-ui-indirect", "code-ui-screens", "code-gate",
                                 "code-delta", "plan", "plan-delta"):
                        row(f"{project}/{entry}/{kind}", "review", entry, project, [[text, b[kind]]])
                    # the P..H report-and-attest flow (no bundle): its own row where the adapter documents it
                    if "P..H" in text:
                        row(f"{project}/{entry}/post-pass-no-bundle", "review", entry, project, [[text]])
                    row(f"{project}/{entry}/post-pass-bundle", "review", entry, project,
                        [[text, b["code-post-pass"]]])
                else:
                    row(f"{project}/{entry}", "phase", entry, project, [[_adapter(proj, rel)]])
        # bundle-only dispatches: the bundle is the whole input
        for label, key in BUNDLE_ONLY.items():
            entry = f"bundle-only:{key}"
            for kind in ("code-non-ui", "code-ui-indirect", "code-ui-screens", "code-gate", "code-delta",
                         "code-post-pass", "plan", "plan-delta"):
                row(f"{project}/{entry}/{kind}", "review", entry, project, [[b[kind]]])
        # dispatched start prompts: every prompt_for branch; a slash command loads its adapter
        claude = ".claude/commands/{}.md"
        for key, prompt in p["prompts"].items():
            text = prompt["text"]
            entry = "prompt_for:" + ",".join(str(n) for n in prompt["returns"])
            command = re.match(r"/(\w+)", text)
            adapter = _adapter(proj, claude.format(command.group(1))) if command else ""
            if key.startswith("review"):
                kind = "plan" if "plan" in key else "code-non-ui"
                row(f"{project}/prompt/{key}", "review", entry, project, [[text, adapter, b[kind]]])
            elif key == "execute-warm-t2":
                # the session, then the fresh plan check it runs on the plan bundle
                row(f"{project}/prompt/{key}", "phase", entry, project, [[text, adapter]])
                row(f"{project}/warm-plan-review", "review", "warm-plan-review", project, [[b["plan"]]])
            else:
                row(f"{project}/prompt/{key}", "phase", entry, project, [[text, adapter]])
        # supervised Codex and Antigravity: the same prompt and bundle on both
        for harness in ("codex", "antigravity"):
            for kind, sup in p["supervised"].items():
                entry = f"supervised:{harness}:{kind}"
                if "error" in sup:
                    row(f"{project}/{entry}", "review", entry, project, [["SUPERVISED FAILED " + sup["error"]]])
                    continue
                call = [sup["prompt"], sup["bundle"]]
                row(f"{project}/{entry}", "review", entry, project, [call])
                # the return turn: a schema-valid, MAJOR-only first answer, without and with a schema
                # retry, then (where the release has B) the return call: the continuation alone (rule,
                # majors, first answer) — no replayed prompt, no required read
                if kind == "code":
                    back = [[sup["return"]]] if sup.get("return") else []
                    for retry in (False, True):
                        rid = f"{project}/{entry}/major-only{'-retry' if retry else ''}"
                        row(rid, "review", f"return:{harness}", project, [call] * (2 if retry else 1) + back)
        # the standalone refuter: its brief beside the change
        refute = _adapter(proj, "docs/process/refute.md")
        row(f"{project}/refuter/code", "refute", "refuter:code", project, [[refute, b["code-non-ui"]]])
        row(f"{project}/refuter/plan", "refute", "refuter:plan", project, [[refute, b["plan"]]])
        row(f"{project}/refuter/gate-fix", "refute", "refuter:gate-fix", project, [[refute, b["code-gate"]]])
    return rows


# rows compared with another pinned row: the gate review with its refuter's report against the
# previous release's gate review (that release bound no report, so its row is the same input)
PINNED_AS = {":gate-refuted": ":gate"}


def pinned(rid: str) -> str:
    """The pinned row a measured row is compared with."""
    for new, old in PINNED_AS.items():
        if rid.endswith(new):
            return rid[: -len(new)] + old
    return rid


def discover(projects: dict[str, Path], probes: dict[str, dict]) -> set[str]:
    """The entry points, found from the renders themselves (not from the manifest)."""
    found: set[str] = set()
    for project, proj in projects.items():
        for harness, pattern in ADAPTER_GLOBS.items():
            for path in proj.glob(pattern):
                name = path.parent.name if harness == "antigravity" else path.name.split(".")[0]
                found.add(f"adapter:{harness}:{name}")
        doc = _adapter(proj, "docs/process/verification-independence.md")
        for label in re.findall(r"^- \*\*([^*]+?):?\*\*", doc.split("Dispatching is harness-plumbing", 1)[-1]
                                .split("\n\n**", 1)[0], re.M):
            found.add(f"bundle-only:{BUNDLE_ONLY.get(label, label)}")
        returns = probes[project]["returns"]
        found.update(f"prompt_for:{n}" for n in returns)
        for harness in ("codex", "antigravity"):
            for kind in ("code", "plan", "gate", "gate-refuted"):
                found.add(f"supervised:{harness}:{kind}")
            found.add(f"return:{harness}")
        refute = _adapter(proj, "docs/process/refute.md")
        if "## Refuting a plan" in refute:
            found.add("refuter:plan")
        if "Gate code needs it" in refute:
            found.update({"refuter:code", "refuter:gate-fix"})
        if "warm" in Path(proj / "scripts/process/dispatch.py").read_text() and "plan check" in \
                Path(proj / "scripts/process/dispatch.py").read_text():
            found.add("warm-plan-review")
    return found


def entries(rows: list[dict]) -> set[str]:
    out = set()
    for r in rows:
        if r["entry"].startswith("prompt_for:"):
            out.update(f"prompt_for:{n}" for n in r["entry"].split(":", 1)[1].split(",") if n)
        else:
            out.add(r["entry"])
    return out


def measure(projects: dict[str, Path], rows: list[dict]) -> dict[str, dict]:
    out = {}
    for r in rows:
        proj = projects[r["project"]]
        words = sum(len(part.split()) for call in r["calls"] for part in call)
        read = sum(reads(proj, "\n\n".join(call)) for call in r["calls"])
        failed = any("FAILED" in part[:40] for call in r["calls"] for part in call)
        pending = RETURN_WORDS_PENDING if r["entry"].startswith("return:") and RETURN_WORDS_PENDING else None
        out[r["id"]] = {"group": r["group"], "entry": r["entry"], "words": words, "reads": read,
                        "calls": len(r["calls"]), **({"failed": True} if failed else {}),
                        **({"words_pending": pending} if pending else {})}
    return out


def run(ref: str | None, work: Path | None = None, keep: bool = False) -> tuple[dict, set[str], set[str]]:
    """(values per row, entry points of the rows, discovered entry points) for one render;
    `keep` leaves the renders in place (printed) to inspect a row."""
    tmp = Path(tempfile.mkdtemp(prefix="route-words-", dir=work))
    try:
        src = snapshot(ref, tmp / "src")
        projects = {name: render(src, tmp / name, data) for name, data in PROJECTS.items()}
        probes = {name: probe(proj) for name, proj in projects.items()}
        rows = manifest(projects, probes)
        return measure(projects, rows), entries(rows), discover(projects, probes)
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
    ap.add_argument("--json", help="write the values here (the pin: tests/fixtures/route-words/previous.json)")
    ap.add_argument("--compare", help="a pinned file to compare against")
    ap.add_argument("--keep", action="store_true", help="keep the rendered projects to inspect")
    args = ap.parse_args(argv)
    values, rows, found = run(None if args.worktree else args.ref, keep=args.keep)
    if rows != found:
        print(f"manifest/entry mismatch: rows only {sorted(rows - found)}; entries only {sorted(found - rows)}",
              file=sys.stderr)
    payload = {"ref": args.ref or "worktree", "rows": values}
    if args.json:
        Path(args.json).write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    old = json.loads(Path(args.compare).read_text())["rows"] if args.compare else {}
    for rid, v in sorted(values.items()):
        o = old.get(rid)
        prev = f"{o['words']:>6} {o['reads']:>6} → " if o else ""
        print(f"{rid:<72} {prev}{v['words']:>6} {v['reads']:>6}{'  FAILED' if v.get('failed') else ''}")
    return 0 if rows == found else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
