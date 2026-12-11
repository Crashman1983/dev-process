"""Pin attest observation codes to the diagnostics that callers actually emit."""
import ast
from pathlib import Path

import pytest

from _helpers import load_script

SCRIPTS = Path(__file__).resolve().parents[1] / "template/scripts/process"


@pytest.fixture
def classify(render_ro):
    root = render_ro({"project_name": "d", "modules": {"telemetry": True}})
    script = root / "scripts/process/attest_codes.py"
    assert script.is_file(), "the telemetry module must ship the classifier"
    return load_script(script).classify


_PLACEHOLDERS = {
    "n": "1", "key": "head", "value": "HEAD", "ROUND_CAP": "3", "ev.tier": "2",
    "what": "a pass at tier 2", "why": "not checked at head", "len(heads)": "2", "bad[0]": "head",
    "len(c)": "2", "data": "report.md is a symlink — refused, not followed",
}


def _interpolate(node):
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant)
                       else _PLACEHOLDERS.get(ast.unparse(part.value), "sample")
                       for part in node.values)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _interpolate(node.left)
    return ""


# Direct message families in attest and its evidence reader. Render interpolation
# with fixed tokens so the assertions exercise the classifier, not an AST regex.
@pytest.mark.parametrize(("filename", "fragment", "code", "nature"), [
    ("attest.py", "no reviewed range", "range", "mechanical"),
    ("attest.py", "the riding review reports name different ranges", "range", "mechanical"),
    ("attest.py", "— a ref counts only", "sha", "mechanical"),
    ("attest.py", "names no plan or issue", "work-id", "mechanical"),
    ("attest.py", "-round cap; ", "round-cap", "substantive"),
    ("attest_evidence.py", ": qualify `AC", "ac-unqualified", "mechanical"),
    ("attest_evidence.py", "has no line in the report", "ac-row", "mechanical"),
    ("attest_evidence.py", "` names no `<path>::<test>`", "ac-row", "mechanical"),
    ("attest_evidence.py", "declares single-family without a reason", "skip-missing", "mechanical"),
    ("attest_evidence.py", "is unproven — no test goes red", "ac-unproven", "substantive"),
    ("attest_evidence.py", "has no ROOT-CAUSE line (its plan at head", "root-cause", "substantive"),
    ("attest_evidence.py", "the pass declares 'cross-model', but", "independence", "substantive"),
])
def test_every_problem_prefix_has_a_code(classify, filename, fragment, code, nature):
    tree = ast.parse((SCRIPTS / filename).read_text(encoding="utf-8"))
    messages = {message for node in ast.walk(tree) if (message := _interpolate(node))
                and fragment in message and not message.startswith(" ")}
    # Joined strings also expose their fragments as constants. Keep whole messages.
    messages = {message for message in messages
                if not any(message != other and message in other for other in messages)}
    assert messages
    assert {classify(message) for message in messages} == {(code, nature)}


# These refusals require new evidence or a substantive review decision.
_KNOWN_UNCLASSIFIED = {
    "plan-review pass for work=": "Predecessor blocking verdicts must be attested.",
    "round sample claimed,": "A verdict on the older round must be revisited against current work.",
    "cannot determine whether another plan round": "The owner's authority for another round cannot be established.",
    "`sample` lends AC lines but names screens not judged": "The claimed screens need fresh review at this head.",
    "the newest `planned` report of the work": "The plan session's actual reviewer family is unproven.",
    "no `planned` report with a measured model": "The plan session's model is unproven.",
    "AC-1 is struck, yet its report line names a test": "A struck criterion conflicts with the coverage claim.",
    "AC-1: the report includes another plan's screens": "Evidence must be deliberated for the correct criterion.",
    "sample names no acceptance criterion": "The plan lacks a criterion to substantiate the verdict.",
}

# Include message-producing helpers that feed snap.problems and the early
# journal-directory refusal, as well as messages appended directly.
_PROBLEM_RETURNS = {"journal_dir_problem", "_lexical_rel", "_link_problem", "_repo_file"}


def _literal_parts(node):
    if isinstance(node, (ast.List, ast.Tuple)):
        return (message for child in node.elts for message in _literal_parts(child))
    if isinstance(node, ast.IfExp):
        return (*_literal_parts(node.body), *_literal_parts(node.orelse))
    return (_interpolate(node),)


def test_new_problem_prefixes_require_classification_review(classify):
    unreviewed = set()
    for filename in ("attest.py", "attest_evidence.py"):
        tree = ast.parse((SCRIPTS / filename).read_text(encoding="utf-8"))
        for fn in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
            decision = fn.name in {"_decide_plan_review", "_decide_code"}
            for node in ast.walk(fn):
                candidates = ()
                if isinstance(node, ast.Return) and fn.name in _PROBLEM_RETURNS:
                    candidates = _literal_parts(node.value)
                elif isinstance(node, ast.Assign) and isinstance(node.value, ast.List) and any(
                    isinstance(item, ast.Starred) and ast.unparse(item.value) == "snap.problems"
                    for item in node.value.elts
                ):
                    candidates = _literal_parts(node.value)
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
                    sink = ast.unparse(node.func.value)
                    if node.func.attr == "append" and (sink in {
                        "problems", "refusals", "round_issues", "carry_problems", "snap.problems",
                    } or (decision and sink == "out") or (fn.name == "with_problems" and sink == "out")):
                        candidates = (_interpolate(node.args[0]),)
                for message in candidates:
                    if (message and classify(message)[0] == "unclassified"
                            and not message.startswith(tuple(_KNOWN_UNCLASSIFIED))):
                        unreviewed.add(f"{filename}:{node.lineno}: {message}")
    assert not unreviewed, "\n".join(sorted(unreviewed))


@pytest.mark.parametrize(("message", "code", "nature"), [
    (".process-work/plans/test.md:3: form.plan-tier — add tier", "form.plan-tier", "mechanical"),
    ("form.no-tier: fix the declared tier", "form.no-tier", "mechanical"),
    ("--head HEAD names abcdef — a ref counts only when the bundle names it", "sha", "mechanical"),
    ("malformed: head must be a full 40/64-hex SHA", "sha", "mechanical"),
    ("AC-7: tests/test_x.py has no test test_x at head", "test-at-head", "substantive"),
    ("AC-7 is unproven — no test goes red when it breaks", "ac-unproven", "substantive"),
    ("work=issue-22 has no ROOT-CAUSE line (its plan at head)", "root-cause", "substantive"),
    ("a pass without its review report — `--with …`", "ac-row", "mechanical"),
    ("--journal-dir .process-work/journal/widget is the shard attest adds itself", "snapshot", "mechanical"),
    ("--with: source.py is not a process record (under .process-work/ or a plan)", "snapshot", "mechanical"),
    ("report.md is staged with other bytes than the worktree and HEAD hold", "snapshot", "mechanical"),
    ("git cannot build the snapshot's trees — refused", "snapshot", "mechanical"),
    ("a carrying report rides alone — one new review report", "ac-row", "mechanical"),
    ("`report.md` does not belong to the attested work", "work-id", "mechanical"),
    ("malformed: REVIEW needs key=value", "usage", "mechanical"),
    ("usage", "usage", "mechanical"),
    ("write-failed", "write-failed", "substantive"),
    ("unexpected: malicious text says form.plan-tier in a note", "unclassified", "substantive"),
])
def test_487_corpus_classes(classify, message, code, nature):
    assert classify(message) == (code, nature)
