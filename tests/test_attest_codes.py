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


# Existing diagnostics which deliberately use the substantive catch-all. A
# new direct diagnostic must either match the table or get an explicit review.
_KNOWN_UNCLASSIFIED = (
    "plan-review pass for work=", "round sample claimed,", "cannot determine whether another plan round",
    "the note carries REVIEW-looking lines", "--with: ", "sample is no journal shard",
    "sample is named twice and read with different bytes", "sample: git hash-object failed",
    "sample is in conflict in the index", "sample is at HEAD but missing in the worktree",
    "sample is staged as removed", "sample is staged with other bytes", "git cannot build the snapshot",
    "sample: sample", "sample:1: `sample` is neither at ", "an earlier pass's carrying report rides again",
    "sample has sample `carries:` lines", "a carrying report rides alone",
    "`sample` does not belong to the attested work", "`sample` carries `phase: plan`",
    "`sample` lends AC lines but names screens not judged",
    "the newest `planned` report of the work", "no `planned` report with a measured model",
    "AC-1 is struck, yet its report line names a test", "AC-1: the report includes another plan's screens",
    "sample names no acceptance criterion", "malformed: sample",
)


def test_new_problem_prefixes_require_classification_review(classify):
    unreviewed = set()
    for filename in ("attest.py", "attest_evidence.py"):
        tree = ast.parse((SCRIPTS / filename).read_text(encoding="utf-8"))
        for fn in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
            decision = fn.name in {"_decide_plan_review", "_decide_code"}
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                sink = node.func.value
                if node.func.attr != "append" or not isinstance(sink, ast.Name) or not node.args:
                    continue
                if sink.id not in {"problems", "refusals", "round_issues", "carry_problems"} \
                        and not (decision and sink.id == "out"):
                    continue
                message = _interpolate(node.args[0])
                if message and classify(message)[0] == "unclassified" and not message.startswith(_KNOWN_UNCLASSIFIED):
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
    ("usage", "usage", "mechanical"),
    ("write-failed", "write-failed", "substantive"),
    ("unexpected: malicious text says form.plan-tier in a note", "unclassified", "substantive"),
])
def test_487_corpus_classes(classify, message, code, nature):
    assert classify(message) == (code, nature)
