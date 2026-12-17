#!/usr/bin/env python3
"""ac_base — an acceptance test must fail on the base (U8.2).

    ac_base.py admit   <plan>                                  [root]
    ac_base.py measure <plan> --base REF [--candidate REF]     [root]

A criterion whose test passes before the change proves nothing about the change. Plan
admission (`admit`) reads the declarations only: each proof a test reference
(`<path>::<test>`, the three formats `attest_evidence.criteria_rows` reads), its path
under the test roots, and a reason on `[no-base: <reason>]`. The test may not exist yet.

Code-review admission (`measure`) runs each criterion's test in two detached worktrees:

- **base** — the merge base of the candidate and REF, with the regular files under the
  test roots that the candidate adds or changes (support files like `conftest.py` and
  fixtures included) copied in from the candidate commit — never from the working tree;
- **candidate** — the candidate commit itself.

Runner and case identity are `red_evidence.py`'s and `test_select.py`'s (the project's
stack runner, a JUnit report, `(file, classname, name)`). A criterion is `accepted` when
its test fails at base with an assertion in the test body — or with the exception its
line declares as `expect=<ExceptionType>` — and passes at the candidate. `base-pass` and
`candidate-red` are findings. A collection or setup error, a failed import of a copied
file, a missing case, a skip or an ambiguous identity is `unknown`; `[no-base: …]`
criteria are listed without a measure and judged in review. A symlink or a non-test
file in the copy, or a symlink in a folder above a copied file, is refused. Each
criterion is read again here: an empty `[no-base: ]` is refused and a criterion whose
proof resolves to no test is `unknown`; a measurement that fails is `unknown`.

Shadow by default: the bundle lists the outcomes. With `plan_quality.ac_base` armed
(`docs/process/plan-structure.local.json`, read at the integration ref) any outcome but
`accepted` and `no-base` holds admission; the bundle measures only then — in shadow it
reads the declarations. Nothing is cached: each admission measures afresh. A parametrized
reference or case (`test_x[a]`) is `unknown`: one function names several cases. Stdlib only.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import
from attest_evidence import (  # noqa: E402  (one reading of criteria and test references)
    _NAMES_A_TEST, DEFAULTS, TEST_SEGMENTS, attest_name, claimed_tests, criteria_rows,
    table_test_reference)
from check_review import fenced_lines  # noqa: E402

EXPECT = re.compile(r"\bexpect=(?P<exc>[A-Za-z_][\w.]*)")
_PARAM_REF = re.compile(r"::[^\s`|]*\[")
NO_BASE = re.compile(r"\[no-base:[ \t]*(?P<reason>[^\]\n]*)\]")
ACCEPTED, BASE_PASS, CANDIDATE_RED, UNKNOWN, NO_BASE_V, REFUSED = (
    "accepted", "base-pass", "candidate-red", "unknown", "no-base", "refused")
HOLDS = (BASE_PASS, CANDIDATE_RED, UNKNOWN, REFUSED)
_ENV_DROP = ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT",
             "PYTEST_XDIST_TESTRUNUID", "PYTEST_CURRENT_TEST", "PYTEST_PLUGINS")


class Criterion(NamedTuple):
    key: str
    line: int
    refs: tuple[str, ...]  # each proof as written, the marks taken out
    expect: str | None
    no_base: str | None  # the reason; "" when the mark names none


class Result(NamedTuple):
    key: str
    verdict: str
    reason: str


def _unfenced(text: str) -> str:
    kept = dict(fenced_lines(text)[0])
    return "\n".join(kept.get(i, "") for i in range(1, len(text.splitlines()) + 1))


def criteria(text: str | tuple[str, ...]) -> list[Criterion]:
    """Every criterion that is not struck, with its proofs and marks. The marks may stand
    on the requirement or the proof; a proof is read without them. Several texts (a Spec
    Kit plan and its spec): each is read on its own — a strike there strikes only that
    file's row — and merged by id: every file's proofs of a live id are kept (each is
    measured), and `[no-base]` exempts the id only when every file's row declares it."""
    if isinstance(text, tuple):
        merged: dict[str, Criterion] = {}
        for one in text:
            for c in criteria(one):
                was = merged.get(c.key)
                merged[c.key] = c if was is None else was._replace(
                    refs=was.refs + c.refs, expect=was.expect or c.expect,
                    no_base=was.no_base if was.no_base is not None and c.no_base is not None else None)
        return list(merged.values())
    rows = list(criteria_rows(_unfenced(text)))
    struck = {r.key for r in rows if r.struck}
    found: dict[str, dict] = {}
    for r in rows:
        if not r.key or r.key in struck or r.malformed:
            continue
        entry = found.setdefault(r.key, {"line": r.line, "refs": [], "expect": None, "no_base": None})
        for part in (r.body, r.proof):
            if m := EXPECT.search(part):
                entry["expect"] = m["exc"]
            if m := NO_BASE.search(part):
                entry["no_base"] = m["reason"].strip()
        for part in ((r.proof,) if r.table else ()) + ((r.body,) if not r.requirement else ()):
            bare = NO_BASE.sub("", EXPECT.sub("", part)).strip()
            if bare:
                entry["refs"].append(bare)
    return [Criterion(k, v["line"], tuple(v["refs"]), v["expect"], v["no_base"]) for k, v in found.items()]


def in_test_root(path: str, policy: dict) -> bool:
    """A path under the test roots: a test module, a test file, or a file in a test folder
    (`attest_evidence.moves_tests`' reading without its runner files)."""
    name, parts = path.rsplit("/", 1)[-1], path.split("/")[:-1]
    return (any(fnmatch.fnmatchcase(name, g) for g in policy.get("python_files", ()))
            or any(fnmatch.fnmatchcase(path, g) for g in policy.get("test_files", ()))
            or any(p.lower() in TEST_SEGMENTS for p in parts))


def _tests(ref: str) -> list[tuple[str, str]]:
    """(file, test) of one proof; a table's bare test file names its file only."""
    named = claimed_tests(ref)
    if named:
        return named
    value = ref.strip("`*_").strip()
    return [(value, "")] if table_test_reference(value) else []


def scoped(root: Path, rel: str, ref: str, text: str) -> str | tuple[str, ...]:
    """The criteria scope attest reads: a Spec Kit plan and its `spec.md` at `ref`, kept
    apart for `criteria`."""
    from check_review import record_kind  # noqa: PLC0415
    if record_kind(rel) != "spec-plan":
        return text
    spec = _git(root, "show", f"{ref}:{rel.rsplit('/', 1)[0]}/spec.md")
    return (text, spec.stdout) if spec.returncode == 0 else text


def admission_findings(rel: str, text: str | tuple[str, ...], policy: dict | None = None, *, require: bool = False) -> list[str]:
    """Plan admission: the declarations only — never a run. `require` (armed): a work item
    with no criterion at all is a finding."""
    policy = policy or DEFAULTS
    out = [] if criteria(text) or not require else [f"{rel}: no acceptance criterion declared (plan and spec)"]
    for c in criteria(text):
        if c.no_base is not None:
            if not c.no_base:
                out.append(f"{rel}:{c.line}: AC-{c.key} `[no-base: …]` names no reason")
            continue
        if not any(_tests(ref) for ref in c.refs):
            out.append(f"{rel}:{c.line}: AC-{c.key} names no test reference (`<path>::<test>`) and no "
                       f"`[no-base: <reason>]`")
            continue
        for ref in c.refs:
            tests = _tests(ref)
            if not tests and not _NAMES_A_TEST.search(ref):
                continue  # a requirement's text, not a proof
            if not tests:
                out.append(f"{rel}:{c.line}: AC-{c.key} proof `{ref}` is no test reference")
            for file, _name in tests:
                if not in_test_root(file, policy):
                    out.append(f"{rel}:{c.line}: AC-{c.key} proof {file} is not under the test roots")
    return out


# --- measurement -----------------------------------------------------------------------

def _git(root: Path, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
    from process_git import git_environment  # noqa: PLC0415
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=not binary,
                          env=git_environment())


def _sha(root: Path, ref: str) -> str:
    return _git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").stdout.strip()


def failure_kind(message: str, type_: str) -> str | None:
    """The exception a JUnit failure names: the element's `type`, else the message's
    leading `Name:` (pytest writes a bare `assert …` for a rewritten assertion); None
    when neither says."""
    if type_.strip():
        return type_.strip().rsplit(".", 1)[-1]
    msg = message.strip()
    if msg == "assert" or msg.startswith("assert "):
        return "AssertionError"
    m = re.match(r"([A-Za-z_][\w.]*)(?::|$)", msg)
    return m.group(1).rsplit(".", 1)[-1] if m else None


def _matches(case, file: str, name: str, cwd: str) -> bool:
    """Is the JUnit case the referenced test? Python: the module path ends in the case's
    module, the class chain and the function name equal (`red_evidence`'s reading)."""
    import red_evidence  # noqa: PLC0415
    rel = file[len(cwd) + 1:] if cwd != "." and file.startswith(cwd + "/") else file
    if case.file and case.file.lstrip("./") not in (file, rel):
        return False
    if file.endswith(".py"):
        *chain, fn = name.split("::") if name else [""]
        if attest_name(file, case.name) != fn:
            return False
        got = red_evidence._python_chain(file, case.classname)
        if got != chain:
            return False
        parts = case.classname.split(".") if case.classname else []
        module = parts[:len(parts) - len(got)] if got else parts
        path = rel[:-3].split("/")
        return case.file != "" or (bool(module) and path[-len(module):] == module)
    return case.name == name and (bool(case.file) or case.classname in (file, rel, Path(file).name))


def _run_side(tree: Path, stack: dict, file: str, out: Path) -> tuple[int | None, dict | None, str]:
    """(exit, outcomes, problem) of one test file in one tree."""
    import red_evidence  # noqa: PLC0415
    import test_select  # noqa: PLC0415
    if not test_select._uses_pytest(stack):
        return None, None, (f"the {stack['name']} runner is not supported (pytest only) — "
                            f"declare `[no-base: runner unsupported]` for the review to judge")
    argv = [*test_select._argv(stack, [file]), "-p", "no:cacheprovider", f"--junitxml={out}"]
    env = {k: v for k, v in os.environ.items() if k not in _ENV_DROP}
    out.unlink(missing_ok=True)
    try:
        proc = subprocess.run(argv, cwd=tree / stack["cwd"], capture_output=True, text=True,
                              timeout=stack.get("timeout", red_evidence.TIMEOUT), env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, None, f"the run did not finish ({type(exc).__name__})"
    if proc.returncode in red_evidence.NOT_RUN:
        return proc.returncode, None, red_evidence.NOT_RUN[proc.returncode]
    return proc.returncode, red_evidence.junit_outcomes(out, tree / stack["cwd"]), ""


def _one(outcomes: dict | None, file: str, name: str, cwd: str):
    """(outcome, problem) of the referenced test in one run's outcomes."""
    if outcomes is None:
        return None, "no JUnit report"
    hits = [occ for case, occs in outcomes.items() if _matches(case, file, name, cwd) for occ in occs]
    if not hits:
        return None, f"{file}::{name} is missing from the run"
    if any("[" in case.name for case, occs in outcomes.items() if _matches(case, file, name, cwd)):
        return None, f"{file}::{name} runs as a parametrized case (ambiguous identity)"
    if len(hits) > 1:
        return None, f"{file}::{name} names {len(hits)} cases (ambiguous identity)"
    return hits[0], ""


def _judge(base, cand, expect: str | None) -> tuple[str, str]:
    import red_evidence as rev  # noqa: PLC0415
    for side, occ in (("base", base), ("candidate", cand)):
        if occ.state in (rev.ERROR, rev.SKIPPED):
            return UNKNOWN, f"{occ.state} at {side}" + (f": {occ.message[:120]}" if occ.message else "")
    if base.state == rev.PASSED:
        return BASE_PASS, "passes at base — the test does not show the change"
    kind = failure_kind(base.message, base.type)
    wanted = (expect or "").rsplit(".", 1)[-1]
    if kind != "AssertionError" and not (wanted and kind == wanted):
        return UNKNOWN, (f"fails at base with {kind or 'an unnamed exception'}, not an assertion"
                         + (f" or the declared {wanted}" if wanted else "") + " — declare `expect=<Exc>`")
    if cand.state != rev.PASSED:
        return CANDIDATE_RED, "fails at the candidate"
    return ACCEPTED, f"fails at base ({kind}), passes at the candidate"


def _overlay(root: Path, base: str, cand: str, policy: dict) -> tuple[dict[str, bytes], list[str]]:
    """(path → candidate bytes, refusals) of the regular files under the test roots the
    candidate adds or changes over the base."""
    diff = _git(root, "diff", "--raw", "-z", "--no-renames", base, cand, binary=True)
    files: dict[str, bytes] = {}
    refused: list[str] = []
    if diff.returncode != 0:
        return files, [f"git cannot diff {base[:12]}..{cand[:12]}"]
    parts = diff.stdout.split(b"\0")
    for meta, path in zip(parts[0::2], parts[1::2]):
        if not meta.startswith(b":"):
            continue
        _old, mode, _o, blob, status = meta[1:].decode().split()
        rel = os.fsdecode(path)
        if status == "D" or not in_test_root(rel, policy):
            continue
        if mode not in ("100644", "100755"):
            refused.append(f"{rel} is no regular file (mode {mode})")
            continue
        data = _git(root, "cat-file", "blob", blob, binary=True)
        if data.returncode != 0:
            refused.append(f"{rel} cannot be read at the candidate")
            continue
        files[rel] = data.stdout
    return files, refused


def measure(root: Path, text: str | tuple[str, ...], *, base: str, candidate: str = "HEAD",
            cfg: dict | None = None, policy: dict | None = None, rel: str | None = None,
            keys: set[str] | None = None) -> list[Result]:
    """Code-review admission: each criterion measured at the merge base of `candidate` and
    `base` (with the candidate's test files copied in) and at the candidate. `rel`: the
    plan is read at the candidate commit, so its declarations are the reviewed revision's.
    `keys`: measure only these criteria (`16` for AC-16).
    A measurement that fails is `unknown` for every criterion, never an exception."""
    try:
        if rel is not None:
            shown = _git(root, "show", f"{candidate}:{rel}")
            if shown.returncode != 0:
                return [Result("?", UNKNOWN, f"{rel} is not committed at {candidate} — nothing measured")]
            text = scoped(root, rel, candidate, shown.stdout)
        return _measure(root, text, base=base, candidate=candidate, cfg=cfg, policy=policy or DEFAULTS,
                        keys=keys)
    except Exception as exc:  # noqa: BLE001 — a measure that cannot run is unknown, never a pass
        why = f"the measurement failed ({type(exc).__name__}: {str(exc)[:120]})"
        try:
            return ([Result(c.key, UNKNOWN, why) for c in criteria(text) if keys is None or c.key in keys]
                    or [Result("?", UNKNOWN, why)])
        except Exception:  # noqa: BLE001
            return [Result("?", UNKNOWN, why)]


def _measure(root: Path, text: str | tuple[str, ...], *, base: str, candidate: str, cfg: dict | None,
             policy: dict, keys: set[str] | None) -> list[Result]:
    import test_select  # noqa: PLC0415
    import testing_config  # noqa: PLC0415
    cand = _sha(root, candidate)
    target = _sha(root, base)
    fork = _git(root, "merge-base", cand, target).stdout.strip() if cand and target else ""
    crits = [c for c in criteria(text) if keys is None or c.key in keys]
    if not crits:
        return [Result("?", UNKNOWN, "no criterion found (plan and spec) — nothing measured")]
    if not fork:
        return [Result(c.key, UNKNOWN, f"no merge base of {candidate} and {base}") for c in crits]
    cfg = cfg if cfg is not None else testing_config.config_at(root, cand)
    stacks = (cfg or {}).get("stacks") or []
    files, refused = _overlay(root, fork, cand, policy)
    out: list[Result] = []
    todo: list[tuple[Criterion, list[tuple[str, str]], dict]] = []
    for c in crits:
        if c.no_base is not None:  # read again here: plan admission's check is not trusted
            out.append(Result(c.key, NO_BASE_V, c.no_base) if c.no_base
                       else Result(c.key, REFUSED, "`[no-base: ]` names no reason"))
            continue
        tests = [t for ref in c.refs for t in _tests(ref)]
        if not tests:
            out.append(Result(c.key, UNKNOWN, "no proof resolves to a test reference (`<path>::<test>`)"))
            continue
        product = [f for f, _ in tests if not in_test_root(f, policy)]
        if product:
            out.append(Result(c.key, REFUSED, f"{product[0]} is not under the test roots"))
            continue
        if refused:
            out.append(Result(c.key, REFUSED, f"the copy is refused: {refused[0]}"))
            continue
        param = [ref for ref in c.refs if _PARAM_REF.search(ref)]
        if param:
            out.append(Result(c.key, UNKNOWN, f"`{param[0]}` names a parametrized case (ambiguous identity)"))
            continue
        nameless = [f for f, n in tests if not n]
        if nameless:
            out.append(Result(c.key, UNKNOWN, f"{nameless[0]} names no test (ambiguous identity)"))
            continue
        stack = next((s for f, _ in tests for s in [test_select._stack_of(stacks, f)] if s), None)
        if stack is None or any(test_select._stack_of(stacks, f) is not stack for f, _ in tests):
            out.append(Result(c.key, UNKNOWN, "no single test stack runs its tests "
                                              f"({testing_config.CONFIG})"))
            continue
        todo.append((c, tests, stack))
    return out + (_measure_trees(root, fork, cand, files, todo) if todo else [])


def _measure_trees(root: Path, fork: str, cand: str, files: dict[str, bytes],
                   todo: list[tuple[Criterion, list[tuple[str, str]], dict]]) -> list[Result]:
    import red_evidence  # noqa: PLC0415
    tmp = Path(tempfile.mkdtemp(prefix="ac-base-"))
    trees = {"base": tmp / "base", "candidate": tmp / "candidate"}
    try:
        for side, commit in (("base", fork), ("candidate", cand)):
            made = _git(root, "worktree", "add", "--detach", "-q", str(trees[side]), commit)
            if made.returncode != 0:
                return [Result(c.key, UNKNOWN, f"no {side} worktree: {made.stderr.strip()[:120]}")
                        for c, _t, _s in todo]
            red_evidence._link_dependencies(root, trees[side])
        for rel, data in files.items():
            # every component, checked before a directory is made: a symlinked parent at base
            # would carry the write outside the worktree
            parts = Path(rel).parts
            steps = [trees["base"].joinpath(*parts[:n]) for n in range(1, len(parts) + 1)]
            if any(p.is_symlink() for p in steps) or any(p.exists() and not p.is_dir() for p in steps[:-1]) \
                    or (steps[-1].exists() and not steps[-1].is_file()):
                return [Result(c.key, REFUSED, f"the copy is refused: {rel} or a folder above it is no "
                                               f"regular file or folder at base") for c, _t, _s in todo]
            steps[-1].parent.mkdir(parents=True, exist_ok=True)
            steps[-1].write_bytes(data)
        runs: dict[tuple[str, str, str], tuple[int | None, dict | None, str]] = {}
        out: list[Result] = []
        for c, tests, stack in todo:
            verdict = (ACCEPTED, "")
            for file, name in tests:
                seen = {}
                for side in trees:
                    k = (side, stack["name"], file)
                    if k not in runs:
                        runs[k] = _run_side(trees[side], stack, file, tmp / f"{side}-{len(runs)}.xml")
                    code, outcomes, problem = runs[k]
                    occ, missing = _one(outcomes, file, name, stack["cwd"]) if not problem else (None, problem)
                    if occ is None:
                        verdict = (UNKNOWN, f"{side}: {missing}")
                        break
                    seen[side] = occ
                if len(seen) == 2:
                    verdict = _judge(seen["base"], seen["candidate"], c.expect)
                if verdict[0] != ACCEPTED:
                    break
            out.append(Result(c.key, *verdict))
        return out
    finally:
        for tree in trees.values():
            _git(root, "worktree", "remove", "--force", str(tree))
        _git(root, "worktree", "prune")
        shutil.rmtree(tmp, ignore_errors=True)


def holds(results: list[Result]) -> list[Result]:
    return [r for r in results if r.verdict in HOLDS]


def lines(results: list[Result]) -> list[str]:
    return [f"AC-{r.key}: {r.verdict}" + (f" — {r.reason}" if r.reason else "") for r in results]


def main(argv: list[str]) -> int:
    import argparse  # noqa: PLC0415
    p = argparse.ArgumentParser(prog="ac_base.py", description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=("admit", "measure"))
    p.add_argument("plan")
    p.add_argument("root", nargs="?", default=".")
    p.add_argument("--base")
    p.add_argument("--candidate", default="HEAD")
    p.add_argument("--armed", action="store_true", help="block as if `plan_quality.ac_base` were armed")
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    text = (root / a.plan).read_text(encoding="utf-8", errors="replace")
    import check_plan_structure as cps  # noqa: PLC0415
    armed, why = (True, "") if a.armed else cps.check_armed(root, "ac_base")
    if a.mode == "admit":
        found = admission_findings(a.plan, scoped(root, a.plan, "HEAD", text), require=armed)
    else:
        if not a.base:
            p.error("measure needs --base")
        plan = Path(a.plan)
        rel = (plan.resolve().relative_to(root) if plan.is_absolute() else plan).as_posix()
        # the declarations of the pinned candidate commit, never the working tree's
        found = lines(holds(results := measure(root, text, base=a.base, candidate=a.candidate, rel=rel)))
        for line in lines(results):
            print(f"ac-base: {line}")
    for f in found:
        print(f"ac-base: {'FAILED' if armed else 'note (shadow)'}: {f}", file=sys.stderr)
    if why:
        print(f"ac-base: plan-quality policy — {why}", file=sys.stderr)
    return 1 if armed and found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
