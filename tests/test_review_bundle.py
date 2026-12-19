import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import init_repo


def _run(out: Path, *args):
    return subprocess.run(
        [sys.executable, str(out / "scripts/process/make_review_bundle.py"), *args],
        cwd=out, capture_output=True, text=True)


def _git(out: Path, *args, **kwargs):
    return subprocess.run(
        ["git", *args], cwd=out, capture_output=True, text=True, **kwargs
    )


def _artifact(text: str) -> dict[str, str]:
    match = re.search(
        r"^REVIEW_ARTIFACT base=(?P<base>[0-9a-f]{40,64}) "
        r"head=(?P<head>[0-9a-f]{40,64})$",
        text,
        re.MULTILINE,
    )
    assert match, text
    return match.groupdict()


def _seed_repo(out: Path):
    """main with a base commit, a feature branch with a change and a plan."""
    init_repo(out)
    _git(out, "checkout", "-q", "-b", "feat")
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-07-09-widget.md").write_text(
        "# Plan\n\ntier: 2\nissue: #9\n\nBuild the widget.\n")
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")


def test_a_bundle_under_process_work_is_ignored_and_one_elsewhere_in_the_tree_is_named(render, tmp_path):
    """Downstream: a bundle written into the tree was an untracked file — finish.py
    reported the tree dirty and the review gate read its tier: line as an unhomed plan."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    gate = [sys.executable, str(out / "scripts/process/check_review.py"), "."]
    rel = ".process-work/reviews/w/r1.bundle.md"
    r = _run(out, "--base", "main", "-o", rel, "--skip-preflight")
    assert r.returncode == 0 and (out / rel).is_file(), r.stderr
    assert "untracked in the worktree" not in r.stderr
    assert _git(out, "status", "--porcelain").stdout == ""
    assert "r1.bundle.md" not in subprocess.run(gate, cwd=out, capture_output=True, text=True).stdout
    r = _run(out, "--base", "main", "-o", "bundle.md", "--skip-preflight")
    assert r.returncode == 0
    assert "bundle.md is untracked in the worktree" in r.stderr and ".process-work/reviews/" in r.stderr
    assert "bundle.md" in subprocess.run(gate, cwd=out, capture_output=True, text=True).stdout


def test_generated_review_files_are_ignored_and_reports_and_images_are_not(render, tmp_path):
    """v2.80 R3: logs, transcripts and JSON under reviews/ went into git downstream; a report
    must stay tracked — check_issues skips an ignored report, and other readers need them."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _git(out, "init", "-q", "-b", "main")
    reviews = ".process-work/reviews/"
    ignored = ["x.log", "a/b.jsonl", "lens.json", "a/b/out.txt", "t.gz", "fix.patch",
               "r2.diff", "w/r1.bundle.md"]
    kept = ["r.md", "a/r.md", "s/shot.png", "s/a.jpg", "s/a.jpeg", "s/a.webp", "s/a.gif"]
    for rel in ignored:
        assert _git(out, "check-ignore", "-q", reviews + rel).returncode == 0, rel
    for rel in kept:
        assert _git(out, "check-ignore", "-q", reviews + rel).returncode == 1, rel
    # the patterns stay under reviews/: other working memory is not swept up
    for rel in (".process-work/state/x.json", ".process-work/journal/x.log"):
        assert _git(out, "check-ignore", "-q", rel).returncode == 1, rel
    doc = " ".join((out / "docs/process/journal-state-plans.md").read_text().split())
    assert "`reviews/` versions only reports (`*.md`) and UI evidence (images)" in doc
    assert "git rm -r --cached" in doc


def test_core_tool_present_on_minimal(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    assert (out / "scripts/process/make_review_bundle.py").is_file()


def test_bundle_assembles_all_sections(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = _run(out, "--base", "main")
    assert r.returncode == 0, r.stderr
    t = r.stdout
    # the seven sections, each carrying real content
    assert "INDEPENDENT reviewer" in t
    assert "Mandatory rules" in t                       # kernel block content
    assert "# Review Checklist" in t                    # checklist inlined
    assert "Product frame" in t
    assert "2026-07-09-widget.md" in t and "Build the widget." in t
    assert "def widget():" in t                         # the diff itself
    assert "```diff" in t
    # independence tokens from the gate; attest writes the REVIEW line (T4: not restated)
    assert "attest.py" in t  # the digest is computed by the writer, never typed
    assert "VERBATIM" not in t  # the retired "copy base=… diff=… verbatim" instruction
    assert "'cross-model'" in t and "'single-family'" in t
    assert "FINDING sev=<blocker|major|minor|nit>" in t


def test_the_projects_review_dimensions_ride_along(render, tmp_path):
    """#130 P3: a project's own review dimensions reach a dispatched reviewer, who reads
    only the bundle — the project owned review.md for them before."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)  # the file stays out of the diff, so its one occurrence is the section
    (out / "docs/process/review.local.md").write_text("# Ours\n\nLayering: routes never import repos.\n")

    t = _run(out, "--base", "main").stdout

    local = t.index("Layering: routes never import repos.")
    assert t.index("# Review Checklist") < local < t.index("## Product frame (judge direction"), t[:400]
    assert "sharpen" in t[t.index("# Review Checklist"):local] and "never weaken" in t


def test_without_local_dimensions_no_section(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)

    assert "This project's review dimensions" not in _run(out, "--base", "main").stdout


def test_the_artifact_names_the_fork_point_and_the_head(render, tmp_path):
    """v2.53: two SHAs name the reviewed change; the digest is gone."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    first = _artifact(_run(out, "--base", "main").stdout)
    assert first == {"base": _git(out, "merge-base", "main", "HEAD").stdout.strip(),
                     "head": _git(out, "rev-parse", "HEAD").stdout.strip()}
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "widget.py", check=True)
    _git(out, "commit", "-q", "-m", "fix: change widget", check=True)
    second = _artifact(_run(out, "--base", "main").stdout)
    assert second["base"] == first["base"] and second["head"] != first["head"]


def test_output_file_option(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = _run(out, "--base", "main", "-o", "bundle.md")
    assert r.returncode == 0, r.stderr
    assert "written to bundle.md" in r.stdout
    assert "INDEPENDENT reviewer" in (out / "bundle.md").read_text()


def test_missing_sources_named_not_skipped(render, tmp_path):
    # no git repo, no plan: every gap is named in place, exit still 0
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    (out / "PRODUCT.md").unlink()
    r = _run(out, "--skip-preflight")
    assert r.returncode == 0, r.stderr
    t = r.stdout
    assert "no plan under review" in t
    assert "no usable base ref" in t
    assert "PRODUCT.md missing" in t
    # kernel + checklist still real
    assert "Mandatory rules" in t and "# Review Checklist" in t


def test_bundle_refuses_an_ambiguous_fork_point(render, tmp_path):
    """A criss-cross has two merge bases; the bundle must not pick one silently."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    feature = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")
    (out / "main.md").write_text("b1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "main moves")
    main_tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "merge", "-q", "--no-ff", "-m", "main takes feat", feature)
    _git(out, "checkout", "-q", "feat")
    _git(out, "merge", "-q", "--no-ff", "-m", "feat takes main", main_tip)
    r = _run(out, "--skip-preflight", "--base", "main")
    assert r.returncode != 0
    assert "merge bases" in r.stderr and "REVIEW_ARTIFACT" not in r.stdout, r.stderr


def test_empty_diff_stated(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    r = _run(out, "--base", "main")
    assert "HEAD adds nothing over main" in r.stdout


def test_a_full_bundle_against_a_slice_base_is_refused(render, tmp_path):
    """#160: --base HEAD^ bound a full round to a slice of the branch."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-qam", "fix: widget")
    r = _run(out, "--skip-preflight", "--base", "HEAD^")
    assert r.returncode != 0 and "REVIEW_ARTIFACT" not in r.stdout
    assert "is not the fork point" in r.stderr, r.stderr
    r = _run(out, "--skip-preflight", "--base", "main")
    assert r.returncode == 0, r.stderr
    assert _artifact(r.stdout)["base"] == _git(out, "merge-base", "main", "HEAD").stdout.strip()


def test_finding_tokens_pinned_to_their_owning_gate(render, tmp_path):
    # the FINDING line is hand-written in the bundle (its owner, check_issues,
    # renders only with github_issues) — this pins the duplicate to the enums
    import importlib.util
    out = render(tmp_path, {"project_name": "d",
                            "modules": {"github_issues": True}})
    spec = importlib.util.spec_from_file_location(
        "ci_gate", out / "scripts/process/check_issues.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    bundle_src = (out / "scripts/process/make_review_bundle.py").read_text()
    sev_line = "sev=<" + "|".join(sorted(gate.FINDING_SEVS, key="blocker major minor nit".split().index)) + ">"
    act_line = "action=<" + "|".join(sorted(gate.FINDING_ACTIONS, key="fix accept follow-up".split().index)) + ">"
    assert sev_line in bundle_src, sev_line
    assert act_line in bundle_src, act_line
    # the optional origin (blockers by draft/fix/late for `process_kpis.py rounds`)
    org_line = "[origin=<" + "|".join(sorted(gate.FINDING_ORIGINS, key="draft fix late".split().index)) + ">]"
    assert org_line in bundle_src, org_line
    assert "origin" in gate.FINDING_KEYS
    # the optional kind (what sort of defect; `rounds` counts blockers by it)
    kind_line = "[kind=<" + "|".join(sorted(gate.FINDING_KINDS, key="knowledge-gap requirement implementation test-gap process environment".split().index)) + ">]"
    assert kind_line in bundle_src, kind_line
    assert "kind" in gate.FINDING_KEYS
    # the optional reviewer family (#247): a merged pass keeps each finding's origin
    assert "[by=<" in bundle_src and "by" in gate.FINDING_KEYS
    # what could have caught it (#276)
    cls_line = "[class=<" + "|".join(sorted(gate.FINDING_CLASSES, key="mechanical testable judgment".split().index)) + ">]"
    assert cls_line in bundle_src and "[rule=<check-name>]" in bundle_src, cls_line
    assert {"class", "rule"} <= set(gate.FINDING_KEYS)
    # where it is (v2.78, #311): the field the gate owes on blockers and majors
    assert "[at=<path>:<line>|<path>:<first>-<last>|<path>|->]" in bundle_src and "at" in gate.FINDING_KEYS


def test_bundle_asks_for_kind_and_a_plan_bundle_for_the_phase_header(render, tmp_path):
    """The reviewer sees `kind=` in the FINDING format; only a `--plan-review` bundle asks for
    the `phase: plan` header line that `rounds` uses to count plan reviews apart — `--plan`
    alone also names the plans of a code review, which must not count as a plan review."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    code = _bundle(out, "--base", "main").stdout
    assert "[kind=<knowledge-gap|requirement|implementation|test-gap|process|environment>]" in code
    assert "knowledge-gap` = the author did not know something that already existed" in " ".join(code.split())
    assert "phase: plan" not in code
    named = _bundle(out, "--base", "main", "--plan", "widget").stdout
    assert "kind=<knowledge-gap" in named and "phase: plan" not in named
    plan = _bundle(out, "--base", "main", "--plan", "widget", "--plan-review").stdout
    assert "The writer puts `phase: plan`" in plan
    # #225: a code review traces each criterion to the test that goes red; a plan review has none
    asked = "One line per acceptance criterion the plan names"
    assert asked in code and asked not in plan


def test_option_missing_value_is_usage_not_traceback(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    for args in (["--base"], ["-o"]):
        r = _run(out, *args)
        assert r.returncode != 0
        assert "usage" in (r.stdout + r.stderr)
        assert "Traceback" not in r.stderr


def test_nested_fences_do_not_corrupt_bundle(render, tmp_path):
    # a diff of a markdown file carries its own ``` — the bundle's fence must
    # outrun it, or everything after the diff sits inside an open code block
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "notes.md").write_text("intro\n```python\nx = 1\n```\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: notes with fence")
    t = _run(out, "--base", "main").stdout
    lines = t.splitlines()
    # the fence must outrun the diff's own ``` runs: 4 backticks here
    opens = [i for i, ln in enumerate(lines) if ln.startswith("````diff")]
    assert len(opens) == 1, "exactly one diff fence expected"
    closes = [i for i, ln in enumerate(lines[opens[0] + 1:], opens[0] + 1)
              if ln.rstrip() == "````"]
    assert closes, "the 4-backtick fence is never closed"
    inner = "\n".join(lines[opens[0] + 1:closes[0]])
    assert "```python" in inner   # the md file's own fence rides INSIDE the diff
    # the grammar section lives after the closed fence, not swallowed by it
    grammar_at = next(i for i, ln in enumerate(lines)
                      if ln.startswith("## Required output grammar"))
    assert grammar_at > closes[0]
    assert t.rstrip().endswith("verdict `block` instead.")


def test_subdirectory_invocation_finds_root(render, tmp_path):
    import subprocess as sp
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = sp.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"),
                "--base", "main"],
               cwd=out / "docs", capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    # root-level sources found despite subdir cwd
    assert "2026-07-09-widget.md" in r.stdout
    assert "Mandatory rules" in r.stdout
    assert "no active plan" not in r.stdout


def test_non_utf8_tracked_file_does_not_crash(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "latin.txt").write_bytes("café résumé\n".encode("latin-1"))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: latin file")
    r = _run(out, "--base", "main")
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr


def test_dirty_tree_is_disclosed(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "uncommitted.py").write_text("x = 1\n")
    t = _run(out, "--base", "main").stdout
    assert "working tree dirty" in t and "NOT in this diff" in t


def test_bundle_survives_safe_path_python(render, tmp_path):
    # PYTHONSAFEPATH removes the implicit script-dir sys.path entry — the
    # explicit sibling-import shim must keep the tool working (SP50 audit)
    import os
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    env = {**os.environ, "PYTHONSAFEPATH": "1"}
    r = subprocess.run(
        [sys.executable, str(out / "scripts/process/make_review_bundle.py"),
         "--base", "main"],
        cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert "Mandatory rules" in r.stdout


def test_unknown_flag_is_usage_error(render, tmp_path):
    # a typo'd --base must not silently produce a bundle against the wrong ref
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    for args in (["--bases", "main"], ["--base", "main", "extra"]):
        r = _run(out, *args)
        assert r.returncode != 0, args
        assert "usage" in (r.stdout + r.stderr)
        assert "Traceback" not in r.stderr
    r = _run(out, "--help")  # asking for help is not an error
    assert r.returncode == 0 and "usage" in r.stdout


def test_plan_filter_narrows_bundle(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    (plans / "2026-07-11-other.md").write_text("# Other\n\ntier: 2\n")
    r = _run(out, "--base", "main", "--plan", "widget")
    assert r.returncode == 0, r.stderr
    assert "2026-07-09-widget.md" in r.stdout
    assert "2026-07-11-other.md" not in r.stdout
    # a filter matching nothing is an error, naming where it looked — a bundle
    # without the plan asked for would be reviewed as if the work had none
    r2 = _run(out, "--base", "main", "--plan", "nope")
    assert r2.returncode != 0 and "Review bundle" not in r2.stdout
    assert "--plan 'nope' matches no plan" in r2.stderr and "archive" in r2.stderr


def test_preflight_failure_blocks_bundle(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    runner = out / "scripts/process/gate_runner.py"
    runner.write_text("import sys\nprint('gate failed')\nraise SystemExit(1)\n")
    r = _run(out, "--base", "main")
    assert r.returncode == 1
    assert "review bundle blocked: preflight gates failed" in r.stderr
    assert "Review bundle" not in r.stdout


def test_preflight_runner_failure_is_not_a_successful_bundle(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "scripts/process/gate_runner.py").unlink()
    r = _run(out, "--base", "main")
    assert r.returncode == 2
    assert "review bundle unavailable: preflight runner not runnable" in r.stderr
    assert "Review bundle" not in r.stdout


def test_skip_preflight_is_a_deliberate_opt_out(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "scripts/process/gate_runner.py").unlink()
    r = _run(out, "--base", "main", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert "Review bundle" in r.stdout

def test_delta_bundle_carries_findings_and_exact_delta_artifact(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    previous = _git(out, "rev-parse", "HEAD").stdout.strip()
    reports = out / ".process-work/reviews"
    reports.mkdir(parents=True)
    (reports / "2026-07-10-widget.md").write_text("FINDING prior finding\n")
    # a newer report of ANOTHER work item must not stand in for this one's
    (reports / "2026-07-11-gadget.md").write_text("FINDING stranger's finding\n")
    _git(out, "add", "-A", check=True)  # the report lands before the fix (the gate's rule)
    _git(out, "commit", "-q", "-m", "review round 1", check=True)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "fix: widget", check=True)
    text = _run(out, "--base", "main", "--since", previous).stdout
    artifact = _artifact(text)
    # v2.53: the delta is what the reviewer reads; the verdict binds the whole branch
    assert artifact["base"] == _git(out, "merge-base", "main", "HEAD").stdout.strip()
    assert artifact["head"] == _git(out, "rev-parse", "HEAD").stdout.strip()
    shown = text.split("## Diff under review", 1)[1]
    assert "+    return 43" in shown and "+    return 42" not in shown  # the fix, not round 1's code
    findings = text.split("## Findings from the previous round", 1)[1].split("## Diff under review", 1)[0]
    assert "FINDING prior finding" in findings
    assert "stranger" not in findings  # the reports are in the diff, not in the findings
    assert "REVIEW_SCOPE" not in text and "binds the whole branch" in text
    assert "Full branch surface:" in text
    # a fix round re-checks the fixed class, not just the spot (downstream, 2 of 10
    # blockers came from the previous fix), and asks for a full bundle when the fix
    # moved a contract — round 1's "name every blocker" is not repeated here
    preamble = text.split("## The binding rules", 1)[0]
    assert "re-check the fixed failure class everywhere it can recur" in preamble
    assert preamble.count("ask for a full bundle") == 1  # v2.133 Q10: DELTA_ROUND_RULE only
    order = ("Follow the review route; check its tier first and stop on mismatch. Then effects and "
             "counterexamples. Name every blocker.")
    assert order not in preamble
    first = _run(out, "--base", "main").stdout.split("## The binding rules", 1)[0]
    assert order in first
    # the order has one source, docs/process/rules/ (structural rebuild T1); the owner doc links it
    rule = " ".join((out / "docs/process/rules/review-first-round.md").read_text().split("\n", 1)[1].split())
    assert rule == order
    vi = (out / "docs/process/verification-independence.md").read_text()
    assert "(rules/review-first-round.md)" in vi
    tier2 = _run(out, "--base", "main", "--tier", "2").stdout
    assert "**Tier 2: the review is also the attack.** After tier and route, answer each" in tier2
    # v2.133 Q6: the Tier 2 review substitutes for refute, so it carries the sibling variation
    assert "after the first confirmed failure, vary one causal condition in the next applicable sibling" in tier2


def test_delta_bundle_says_so_when_this_item_has_no_report(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reports = out / ".process-work/reviews"
    reports.mkdir(parents=True)
    (reports / "2026-07-11-gadget.md").write_text("FINDING stranger's finding\n")
    text = _run(out, "--base", "main", "--since", "main").stdout
    assert "stranger" not in text
    assert "no review report for this work item (widget, #9)" in text


def test_bundle_lists_evidence_pair_and_changed_images(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-07-panel.md").write_text("# Plan\n\ntier: 2\n")
    ev = out / ".process-work/reviews/panel"
    ev.mkdir(parents=True)
    (ev / "before-panel-375-light.png").write_bytes(b"\x89PNG before")
    (ev / "after-panel-375-light.png").write_bytes(b"\x89PNG after")
    (out / "e2e").mkdir(exist_ok=True)
    (out / "e2e/panel-light.png").write_bytes(b"\x89PNG baseline")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: panel with evidence")
    r = _run(out, "--base", "main")
    assert r.returncode == 0, r.stderr
    assert "## UI evidence" in r.stdout
    assert ".process-work/reviews/panel/after-panel-375-light.png" in r.stdout
    assert "A e2e/panel-light.png" in r.stdout
    assert "against the spec's intent" in r.stdout


def test_identical_pair_reads_invisible_not_void(render, tmp_path):
    # both images of a pair showed only the loading state
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    (plans / "2026-09-07-panel.md").write_text("# Plan\n\ntier: 2\n")
    ev = out / ".process-work/reviews/panel"
    ev.mkdir(parents=True)
    (ev / "before-panel-375-light.png").write_bytes(b"\x89PNG loading")      # identical pair
    (ev / "after-panel-375-light.png").write_bytes(b"\x89PNG loading")
    (ev / "before-panel-1280-dark.png").write_bytes(b"\x89PNG old dark")     # distinct pair
    (ev / "after-panel-1280-dark.png").write_bytes(b"\x89PNG spinner")
    void = out / "docs/process/void-evidence"
    void.mkdir(parents=True)
    (void / "loading.png").write_bytes(b"\x89PNG spinner")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: panel with evidence")
    t = _run(out, "--base", "main").stdout
    assert "Void evidence" in t
    # an identical pair is no void: it says "nothing visible changed", which the
    # reviewer weighs against the plan (v2.118)
    assert ("INVISIBLE: pair `panel-375-light` — `.process-work/reviews/panel/before-panel-375-light.png` and "
            "`.process-work/reviews/panel/after-panel-375-light.png` are byte-identical") in t
    assert "VOID: pair" not in t
    assert "pair `panel-1280-dark`" not in t
    assert "`.process-work/reviews/panel/after-panel-1280-dark.png` is the known void state `loading.png`" in t


def _route(out: Path, route: str) -> None:
    p = out / "scripts/process/make_review_bundle.py"
    p.write_text(re.sub(r'^VISUAL_ROUTE = "\w+"', f'VISUAL_ROUTE = "{route}"',
                        p.read_text(), count=1, flags=re.M))


def _visual_repo(render, tmp_path, tier=2):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / ".process-work/plans/2026-09-07-panel.md").write_text(f"# Plan\n\ntier: {tier}\n")
    ev = out / ".process-work/reviews/panel"
    ev.mkdir(parents=True)
    (ev / "before-p-375-light.png").write_bytes(b"\x89PNG old")
    (ev / "after-p-375-light.png").write_bytes(b"\x89PNG new")
    (ev / "before-same-375-light.png").write_bytes(b"\x89PNG same")
    (ev / "after-same-375-light.png").write_bytes(b"\x89PNG same")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: panel")
    return out


def _blob_id(out: Path, rel: str) -> str:
    return _git(out, "rev-parse", f"HEAD:{rel}").stdout.strip()


def test_visual_route_reviewer_block(render, tmp_path):
    """v2.119 U (#498): the VISUAL description became the usability judging block."""
    out = _visual_repo(render, tmp_path)
    _route(out, "reviewer")
    t = _run(out, "--base", "main").stdout
    assert "USABILITY — judge each screen, do not only describe it" in t
    p = _blob_id(out, ".process-work/reviews/panel/after-p-375-light.png")
    assert (f"`SCREEN p-375-light @{p[:7]}: <the whole AFTER screen: what the eye meets first, what each "
            f"region is for, what is wrong>`") in t
    assert "open `.process-work/reviews/panel/after-p-375-light.png` and " \
           "`.process-work/reviews/panel/before-p-375-light.png`" in t
    assert "for the Claude-family refuter" not in t
    assert "- VISUAL:" not in t
    for k in ("purpose", "primary", "controls", "volume", "states", "tasks"):
        assert f"`UX {k}: ok|issue|n/a — <reason>`" in t
    assert "Whole screen first: read the AFTER as a user who has never seen it" in t
    assert "`limited` or `not usable` is a blocking review: write the FINDING with a fix" in t


def test_visual_route_refute_block(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    _route(out, "refute")
    t = _run(out, "--base", "main").stdout
    assert "USABILITY — for the Claude-family refuter: write this block into your report" in t
    assert "`round: <N>`" in t
    p = _blob_id(out, ".process-work/reviews/panel/after-p-375-light.png")
    assert f"`SCREEN p-375-light @{p[:7]}:" in t


def test_visual_route_refute_tier2_block(render, tmp_path):
    out = _visual_repo(render, tmp_path, tier=2)
    _route(out, "refute")
    assert "the cross-model pass covers the code only" in _run(out, "--base", "main").stdout


def test_bundle_uses_ui_evidence_owner(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    src = (out / "scripts/process/make_review_bundle.py").read_text()
    assert "IMAGE_RE = re.compile" not in src and "def _void_evidence" not in src
    assert "import ui_evidence" in src


def test_bundle_both_candidates_and_planless(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / ".process-work/plans/2026-09-07-panel.md").write_text("# Plan\n\ntier: 2\n")
    for d in ("panel", "2026-09-07-panel"):
        ev = out / ".process-work/reviews" / d
        ev.mkdir(parents=True)
        (ev / f"after-{d}.png").write_bytes(b"\x89PNG " + d.encode())
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: both")
    t = _run(out, "--base", "main").stdout
    assert "reviews/panel/after-panel.png" in t and "reviews/2026-09-07-panel/after-2026-09-07-panel.png" in t
    # planless: no plan in the range, the range's own reviews/<leaf>/ pair is listed
    out2 = render(tmp_path / "b", {"project_name": "d", "modules": {}})
    init_repo(out2)
    _git(out2, "checkout", "-q", "-b", "fix/812-btn")
    ev = out2 / ".process-work/reviews/812-btn"
    ev.mkdir(parents=True)
    (ev / "before-b.png").write_bytes(b"\x89PNG x")
    (ev / "after-b.png").write_bytes(b"\x89PNG y")
    _git(out2, "add", "-A")
    _git(out2, "commit", "-q", "-m", "fix: btn")
    t = _run(out2, "--base", "main").stdout
    assert "Evidence for `this change` in `.process-work/reviews/812-btn/`" in t
    assert "open `.process-work/reviews/812-btn/after-b.png`" in t and "`SCREEN b @" in t


def test_bundle_lists_a_distinct_pair_without_void(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    ev = out / ".process-work/reviews/widget"
    ev.mkdir(parents=True)
    (ev / "before-w-375-light.png").write_bytes(b"\x89PNG a")
    (ev / "after-w-375-light.png").write_bytes(b"\x89PNG b")
    t = _run(out, "--base", "main").stdout
    assert "after-w-375-light.png" in t and "- VOID:" not in t and "Void evidence" not in t

def test_bundle_names_missing_evidence_as_a_finding(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = _run(out, "--base", "main")
    assert r.returncode == 0, r.stderr
    assert "no screenshots" in r.stdout and "DoD D8" in r.stdout


def test_a_failed_run_leaves_no_stale_bundle_behind(render, tmp_path):
    # a previous bundle must not survive a run that fails — the next step
    # would hand a reviewer the old head and digest
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    bundle = out / "bundle.md"
    bundle.write_text("OLD BUNDLE head=deadbeef\n")
    r = _run(out, "--base", "main", "-o", str(bundle), "--no-such-flag")
    assert r.returncode != 0
    assert not bundle.exists()
    r = _run(out, "--base", "main", "-o", str(bundle), "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert "Review bundle" in bundle.read_text() and not (out / "bundle.md.partial").exists()


def test_a_large_branch_gets_a_size_warning(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = _run(out, "--base", "main")
    assert "SIZE WARNING" not in r.stdout
    for i in range(4):
        (out / f"m{i}.py").write_text("x = 1\n" * 10)
    (out / "uv.lock").write_text("lock\n" * 5000)  # lock files do not count
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "more")
    env = dict(__import__("os").environ, PROCESS_REVIEW_MAX_FILES="3")
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--base", "main"],
                       cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert "**SIZE WARNING:** this branch changes 5 files / 42 lines" in r.stdout
    assert "SIZE WARNING" in r.stderr


def test_gate_code_without_a_refute_line_gets_a_warning(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    gate = out / "scripts/process/new_gate.py"
    gate.write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: a new gate")
    r = _run(out, "--base", "main")
    assert r.returncode == 0, r.stderr
    assert "**REFUTE WARNING:** this diff changes gate code (scripts/process/new_gate.py)" in r.stdout
    assert "REFUTE WARNING" in r.stderr
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    _git(out, "commit", "-q", "-am", "docs: refute recorded")
    r = _run(out, "--base", "main")
    assert "REFUTE WARNING" not in r.stdout + r.stderr


def test_tier_one_product_code_needs_no_refute(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text().replace("tier: 2", "tier: 1"))
    _git(out, "commit", "-q", "-am", "tier 1")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main").stdout


def test_tier_two_product_code_is_attacked_inside_the_review(render, tmp_path):
    """Review depth by risk class: a separate refute run before every Tier 2 review
    cost a round of its own; the Tier 2 reviewer answers the refuter's brief instead.
    Tier 3 still warns without a REFUTE line, gate code at any tier (test above)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = _bundle(out, "--base", "main")
    assert "REFUTE WARNING" not in r.stdout + r.stderr
    brief = r.stdout.split("## The binding rules", 1)[0]
    assert "**Tier 2: the review is also the attack.**" in brief
    order = [brief.index(k) for k in ("OWNER", "FAIL-OPEN", "EDGE CASES", "EVIDENCE")]
    assert order == sorted(order)
    assert "docs/process/failure-catalog.md" in brief
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    # a fix round of product code below Tier 3 asks no refute either
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-q", "-am", "fix: widget")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout
    # Tier 3 runs a separate refute and carries no Tier 2 brief
    _plan_commit(out, "# Plan\n\ntier: 3\nissue: #9\n")
    r = _bundle(out, "--base", "main")
    assert ("**REFUTE WARNING:** 2026-07-09-widget.md (tier: 3) carries no `REFUTE work=<its id> "
            "round=<r>: …` line — from Tier 3 on") in r.stdout
    assert "Tier 2: the review is also the attack" not in r.stdout


def test_a_project_row_of_several_facts_warns_like_attest_enforces(render, tmp_path):
    """Refute of #282: the bundle read only one-fact refute rows; a project row naming
    tier and gate code together owed a refute attest enforced and the bundle never named."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"review_evidence": {
        "required_records_extra": [{"kind": "refute", "when": {"tier_from": 2, "gate_code": False}}]}}))
    _seed_repo(out)
    t = _bundle(out, "--base", "main").stdout
    assert "**REFUTE WARNING:** 2026-07-09-widget.md (tier: 2) carries no" in t, t[:2000]


def test_the_bundle_reads_the_table_where_attest_does(render, tmp_path):
    """Cross-model review: the bundle read the required-records table at main's tip, attest
    at the fork point; a row main added after the fork is no duty of this review."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _git(out, "checkout", "-q", "main")
    (out / "docs/process/model-policy.local.json").write_text(json.dumps({"review_evidence": {
        "required_records_extra": [{"kind": "refute", "when": {"tier_from": 2, "gate_code": False}}]}}))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "policy after the fork")
    _git(out, "checkout", "-q", "feat")
    t = _bundle(out, "--base", "main").stdout
    assert "2026-07-09-widget.md (tier: 2) carries no" not in t, t[:1500]


def test_a_tier_two_plan_without_a_line_is_named_next_to_a_refuted_one(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    (plans / "2026-07-09-widget.md").write_text("# Plan\n\ntier: 2\nissue: #9\n\n" + R1_LINE)
    (plans / "2026-07-10-small.md").write_text("# Small\n\ntier: 1\nissue: #11\n")
    (plans / "2026-07-10-other.md").write_text("# Other\n\ntier: 3\nissue: #10\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "three plans")
    t = _bundle(out, "--base", "main").stdout
    assert "**REFUTE WARNING:** 2026-07-10-other.md (tier: 3) carries no" in t
    assert "widget.md (tier" not in t and "small.md (tier" not in t
    # an example line in a code block is no record
    (plans / "2026-07-10-other.md").write_text(
        "# Other\n\ntier: 3\nissue: #10\n\n```\nREFUTE work=10 round=1: 5 scenarios, 0 findings\n```\n")
    _git(out, "commit", "-q", "-am", "example only")
    assert "2026-07-10-other.md (tier: 3) carries no" in _bundle(out, "--base", "main").stdout


def _gate_commit(out, rel, text="x = 1\n", msg="gate change"):
    f = out / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", msg)


def test_moving_a_gate_file_out_of_the_gate_paths_warns(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _git(out, "mv", "scripts/process/tidy.py", "tidy_elsewhere.py")
    _git(out, "commit", "-q", "-m", "move a gate away")
    assert "**REFUTE WARNING:**" in _run(out, "--base", "main").stdout


def test_gate_starters_and_non_ascii_names_warn(render, tmp_path):
    for rel in ("Makefile", ".pre-commit-config.yaml", ".github/workflows/gates.yml",
                "scripts/process/prüfung.py"):
        out = render(tmp_path / rel.replace("/", "_"), {"project_name": "d", "modules": {}})
        _seed_repo(out)
        _gate_commit(out, rel)
        assert "**REFUTE WARNING:**" in _run(out, "--base", "main").stdout, rel


def test_an_example_refute_line_does_not_count(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    base = plan.read_text()
    for example in ("\n```\nREFUTE work=9 round=1: done\n```\n",
                    "\n<!-- REFUTE work=9 round=1: done -->\n",
                    "\n    REFUTE work=9 round=1: indented code block\n",
                    "\nREFUTE work=<id> round=<r>: placeholder\n",
                    "\nREFUTE work=TODO round=1: later\n",
                    # a mention is not a record: no round, no content, backticks
                    "\nREFUTE work=9\n",
                    "\nREFUTE work=9 round=1:\n",
                    "\n`REFUTE work=9 round=1: done`\n",
                    "\nSee `REFUTE work=9 round=1: done` in the brief.\n",
                    # refute of the fix: a lone marker does not lift a code block, a
                    # to-do is not a record
                    "\n-\n\n    REFUTE work=9 round=1: code block\n",
                    "\n- [ ] REFUTE work=9 round=1: run before review\n",
                    "\nREFUTE work=9 round=1: TODO\n",
                    "\nREFUTE work=9 round=1: …\n"):
        plan.write_text(base + example)
        _git(out, "commit", "-q", "-am", "plan")
        assert "**REFUTE WARNING:**" in _run(out, "--base", "main").stdout, example
    # an unclosed comment hides the rest: since #443 the gates refuse the plan before any
    # bundle is built (markdown_read.ambiguity_problem, rule 5)
    plan.write_text(base + "\n<!-- draft\nREFUTE work=9 round=1: done\n")
    _git(out, "commit", "-q", "-am", "plan")
    r = _run(out, "--base", "main")
    assert "**REFUTE WARNING:**" not in r.stdout and "never closes" in r.stdout + r.stderr, \
        r.stdout + r.stderr


def test_list_styles_of_a_real_refute_line_count(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    base = plan.read_text()
    for line in ("- [x] REFUTE work=9 round=1: done", "+ REFUTE work=9 round=1: done",
                 "1. REFUTE work=9 round=1: done", "REFUTE work=2026-07-09-widget round=2: `x` held"):
        plan.write_text(base + "\n" + line + "\n")
        _git(out, "commit", "-q", "-am", "plan")
        assert "REFUTE WARNING" not in _bundle(out, "--base", "main").stdout, line


def test_a_refute_line_of_another_plan_does_not_cover_this_one(render, tmp_path):
    # stacked plans: each one records its own refute
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plans = out / ".process-work/plans"
    (plans / "2026-07-10-other.md").write_text("# Other\n\ntier: 2\nissue: #10\n\n"
                                               "REFUTE work=10 round=1: 5 scenarios, 0 findings\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "stacked plan")
    t = _run(out, "--base", "main").stdout
    assert "**REFUTE WARNING:**" in t and "2026-07-09-widget.md" in t and "2026-07-10-other.md carries" not in t
    widget = plans / "2026-07-09-widget.md"
    widget.write_text(widget.read_text() + "\nREFUTE work=10 round=1: borrowed\n")
    _git(out, "commit", "-q", "-am", "a line naming the other work")
    assert "**REFUTE WARNING:**" in _run(out, "--base", "main").stdout


def test_a_delta_re_review_of_gate_code_needs_a_new_refute_line(render, tmp_path):
    # the fix round's gate code gets refuted, not the first round's line reused
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main").stdout
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    r = _run(out, "--base", "main", "--since", reviewed)
    assert r.returncode == 0, r.stderr
    assert "**REFUTE WARNING:** this delta changes gate code" in r.stdout and "REFUTE WARNING" in r.stderr
    plan.write_text(plan.read_text() + "REFUTE work=9 round=2: 6 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "docs: refute of the fix")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout
    # a delta without gate code needs none
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-q", "-am", "product fix")
    head = _git(out, "rev-parse", "HEAD~1").stdout.strip()
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", head).stdout


def test_a_comment_across_two_fences_does_not_hide_a_real_line(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\n```\n<!--\n```\n\nREFUTE work=9 round=1: 4 scenarios, 0 findings\n"
                    "\n```\n-->\n```\n")
    _git(out, "commit", "-q", "-am", "plan")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main").stdout


def test_a_delta_does_not_take_a_reformatted_or_moved_old_line_as_new(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    plan = plans / "2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    plan.write_text(plan.read_text().replace("REFUTE work=9", "- REFUTE work=9") + "\n")
    _git(out, "commit", "-q", "-am", "reformat")
    assert "**REFUTE WARNING:** this delta" in _run(out, "--base", "main", "--since", reviewed).stdout
    _git(out, "mv", str(plan), str(plans / "2026-07-11-widget.md"))
    _git(out, "commit", "-q", "-m", "rename the plan")
    assert "**REFUTE WARNING:** this delta" in _run(out, "--base", "main", "--since", reviewed).stdout
    moved = plans / "2026-07-11-widget.md"
    moved.write_text(moved.read_text() + "REFUTE work=9 round=2: 6 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "refute of the fix")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_a_delta_without_a_base_still_checks_refute(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    # v2.53: a delta needs no declared tier — it is a reading aid, not a review kind
    r = _run(out, "--base", "nosuchbase", "--since", reviewed)
    assert "**REFUTE WARNING:** this delta" in r.stdout, r.stdout[:400] + r.stderr


def test_no_merge_base_says_the_refute_check_did_not_run(render, tmp_path, monkeypatch):
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("mrb_under_test", out / "scripts/process/make_review_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_gate_files", lambda root, base: None)
    assert "REFUTE check unavailable" in mod.build(out, "main")


# --- one owner for the record homes: Spec Kit plans count, in full and delta


def _spec_kit_repo(out):
    """The widget work planned the Spec Kit way: specs/<dir>/plan.md only."""
    _seed_repo(out)
    _git(out, "rm", "-q", ".process-work/plans/2026-07-09-widget.md")
    spec = out / "specs/001-widget"
    spec.mkdir(parents=True)
    (spec / "plan.md").write_text("# Plan\n\ntier: 2\nissue: #9\n\n"
                                  "REFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    _gate_commit(out, "scripts/process/g.py", msg="gate change with a spec kit plan")
    return spec / "plan.md"


def test_a_spec_kit_plan_is_under_review_and_carries_its_refute_line(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _spec_kit_repo(out)
    t = _bundle(out, "--base", "main").stdout
    assert "### specs/001-widget/plan.md" in t and "REFUTE WARNING" not in t
    assert "### specs/001-widget/plan.md" in _bundle(out, "--base", "main", "--plan", "001-widget").stdout


def test_a_delta_needs_a_new_refute_line_in_a_spec_kit_plan(render, tmp_path):
    # the delta pre-state read only the plan folder: the old round=1 line of a
    # Spec Kit plan passed as new
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plan = _spec_kit_repo(out)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    t = _bundle(out, "--base", "main", "--since", reviewed).stdout
    assert "**REFUTE WARNING:** this delta" in t and "specs/001-widget/plan.md carries no new" in t
    plan.write_text(plan.read_text() + "REFUTE work=9 round=2: 6 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "refute of the fix")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_stacked_plans_of_one_issue_do_not_cancel_each_others_new_round(render, tmp_path):
    # the earlier self of a plan is found by identity (path or rename), not by
    # a work id another plan shares
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    widget = plans / "2026-07-09-widget.md"
    widget.write_text(widget.read_text() + "\nREFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    other = plans / "2026-07-10-other.md"
    other.write_text("# Other\n\ntier: 2\nissue: #9\n\nThe second slice of the same issue.\n")
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    widget.write_text(widget.read_text() + "REFUTE work=9 round=2: 6 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "refute of the fix, first plan")
    t = _bundle(out, "--base", "main", "--since", reviewed).stdout
    assert "**REFUTE WARNING:**" in t and "2026-07-10-other.md carries" in t
    other.write_text(other.read_text() + "\nREFUTE work=9 round=1: 5 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "refute of the fix, second plan")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_a_renamed_and_rewritten_plan_does_not_turn_its_old_line_new(render, tmp_path):
    # past git's rename threshold the old plan is gone, not renamed: its work
    # ids still find it
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    plan = plans / "2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    _git(out, "rm", "-q", str(plan))
    (plans / "2026-07-12-widget-v2.md").write_text(
        "# A rewritten plan\n\ntier: 2\nissue: #9\n\n" + "".join(f"- step {i}\n" for i in range(40))
        + "\nREFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "rewrite the plan")
    assert "**REFUTE WARNING:** this delta" in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_an_inline_comment_opener_in_prose_does_not_hide_a_real_line(render, tmp_path):
    # CommonMark: an unclosed `<!--` hides the rest only when it starts a line
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    base = plan.read_text()
    line = "REFUTE work=9 round=1: 4 scenarios, 0 findings\n"
    for prose in ("\nWrite <!-- to start a comment.\n\n" + line,
                  "\nWrite `<!--` to start a comment.\n\n" + line + "\n<!-- a closed note -->\n",
                  "\nA closed <!-- aside --> comment in running text.\n\n" + line):
        plan.write_text(base + prose)
        _git(out, "commit", "-q", "-am", "plan")
        assert "REFUTE WARNING" not in _bundle(out, "--base", "main").stdout, prose
    # a comment closed later in the same paragraph still hides what it spans
    plan.write_text(base + "\nNote <!-- hidden\n" + line + "--> end.\n")
    _git(out, "commit", "-q", "-am", "plan")
    assert "**REFUTE WARNING:**" in _bundle(out, "--base", "main").stdout


def test_a_delta_finds_the_previous_report_by_its_header(render, tmp_path):
    # the documented report names its work in the header (`work: #N`); its
    # file name carries the review's own slug
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    previous = _git(out, "rev-parse", "HEAD").stdout.strip()
    reports = out / ".process-work/reviews"
    reports.mkdir(parents=True)
    (reports / "2026-07-10-round-one.md").write_text(
        "review: round-one\nwork: #9\npublish-waived: local\n\n## Findings\nFINDING prior finding\n")
    (reports / "2026-07-11-round-one-elsewhere.md").write_text(
        "review: round-one-elsewhere\nwork: #10\n\n## Findings\nFINDING stranger's finding\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review round 1")
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: widget")
    text = _bundle(out, "--base", "main", "--since", previous).stdout
    findings = text.split("## Findings from the previous round", 1)[1].split("## Diff under review", 1)[0]
    assert "FINDING prior finding" in findings and "stranger" not in findings


# --- refute of the record-homes fix


def _bundle(out, *args):
    """A bundle that was really built — a `not in` on an empty stdout proves nothing."""
    r = _run(out, *args, "--skip-preflight")
    assert r.returncode == 0 and "# Review bundle" in r.stdout, r.stdout[-400:] + r.stderr
    return r


R1_LINE = "REFUTE work=9 round=1: 12 scenarios, 2 findings — fixed\n"


def _findings(text):
    return text.split("## Findings from the previous round", 1)[1].split("## Diff under review", 1)[0]


def _spec(out, name, plan, tasks=None):
    d = out / "specs" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.md").write_text(plan)
    if tasks is not None:
        (d / "tasks.md").write_text(tasks)
    return d / "plan.md"


def _spec_only_repo(out, on_main=()):
    """main carries `on_main` (spec dirs written before the base commit); the
    branch works on specs/002-new only."""
    for name, plan, tasks in on_main:
        _spec(out, name, plan, tasks)
    _seed_repo(out)
    _git(out, "rm", "-q", ".process-work/plans/2026-07-09-widget.md")
    plan = _spec(out, "002-new", "# Plan\n\ntier: 2\nissue: #9\n\n" + R1_LINE, "- [ ] T1 build it\n")
    _gate_commit(out, "scripts/process/g.py", msg="gate change")
    return plan


def test_a_finished_spec_kit_plan_is_not_under_review(render, tmp_path):
    # E1: Spec Kit plans never archive — a finished one is not this branch's work
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plan = _spec_only_repo(out, [("001-old", "# Old\n\ntier: 2\nissue: #3\n\n"
                                  "REFUTE work=3 round=1: 4 scenarios, 0 findings\n", "- [x] T1 done\n")])
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    plan.write_text(plan.read_text() + "REFUTE work=9 round=2: 6 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "refute of the fix")
    t = _bundle(out, "--base", "main", "--since", reviewed).stdout
    assert "REFUTE WARNING" not in t and "specs/001-old" not in t, t[:600]
    assert "### specs/002-new/plan.md" in t
    # asked for by name, it is bundled
    assert "### specs/001-old/plan.md" in _bundle(out, "--base", "main", "--plan", "001-old").stdout


def test_an_unfinished_spec_kit_plan_elsewhere_is_not_under_review(render, tmp_path):
    # D2: the plans under review are the ones the branch touches — an unticked
    # task in another spec does not make its plan this branch's work
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _spec_only_repo(out, [("003-wip", "# Wip\n\ntier: 2\nissue: #4\n", "- [x] T1\n- [ ] T2\n")])
    t = _bundle(out, "--base", "main").stdout
    assert "specs/003-wip" not in t and "### specs/002-new/plan.md" in t
    assert "### specs/003-wip/plan.md" in _bundle(out, "--base", "main", "--plan", "003-wip").stdout


def test_a_branch_that_only_ticks_tasks_brings_its_spec_plan(render, tmp_path):
    """D2: a feature is touched when any file of its spec directory changes — a branch
    that only ticks tasks.md implements that plan; without it the bundle had no plan,
    no tier and no refute warning."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _spec_only_repo(out, [("003-wip", "# Wip\n\ntier: 2\nissue: #4\n", "- [ ] T1\n- [ ] T2\n")])
    tasks = out / "specs/003-wip/tasks.md"
    tasks.write_text("- [x] T1\n- [ ] T2\n")
    _git(out, "commit", "-q", "-am", "T1")

    t = _bundle(out, "--base", "main").stdout

    assert "### specs/003-wip/plan.md" in t and "### specs/002-new/plan.md" in t, t[:600]


def test_the_printed_label_of_a_spec_kit_plan_works_as_plan_filter(render, tmp_path):
    # D13b
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _spec_only_repo(out)
    assert "### specs/002-new/plan.md" in _bundle(out, "--base", "main", "--plan", "specs/002-new").stdout


def test_a_report_of_another_work_is_never_this_items(render, tmp_path):
    # R1: `review:` matched inside another word, `work:` naming another issue
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reports = out / ".process-work/reviews"
    reports.mkdir(parents=True)
    (reports / "2026-07-10-r.md").write_text("review: widgets-fix\nwork: #12\n\nFINDING stranger's finding\n")
    (reports / "2026-07-11-widget.md").write_text("review: widget\nwork: #12\n\nFINDING stranger's too\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "reports")  # only committed reports count
    t = _bundle(out, "--base", "main", "--since", "HEAD").stdout
    assert "stranger" not in _findings(t) and "no review report for this work item" in t
    # issues are tried first: a report of #9 beats a newer one named after the slug
    (reports / "2026-07-12-a.md").write_text("review: a\nwork: #9\n\nFINDING by issue\n")
    (reports / "2026-07-13-widget-notes.md").write_text("FINDING by name\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "more reports")
    assert "FINDING by issue" in _findings(_bundle(out, "--base", "main", "--since", "HEAD").stdout)


def test_another_repositorys_issue_is_not_this_repos(render, tmp_path):
    # R2
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reports = out / ".process-work/reviews"
    reports.mkdir(parents=True)
    (reports / "2026-07-10-r.md").write_text("review: r\nwork: other/repo#9\n\nFINDING stranger's finding\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "report")
    assert "stranger" not in _findings(_bundle(out, "--base", "main", "--since", "HEAD").stdout)


def _stacked_phases(out, reports: dict[str, str]):
    """#345: two stacked phases of issue #2257, each its own plan; `reports`
    (name -> text) committed as round 1's, then a fix of phase c's plan.
    Returns the commit round 1 reviewed."""
    _seed_repo(out)
    plans = out / ".process-work/plans"
    (plans / "2026-10-27-2257-b-office-edit-draft.md").write_text(
        "# Plan\n\ntier: 2\nissue: #2257\n\nPhase b: the draft.\n")
    phase_c = plans / "2026-10-28-2257-c-office-edit-publish.md"
    phase_c.write_text("# Plan\n\ntier: 2\nissue: #2257\n\nPhase c: publish.\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plans")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    folder = out / ".process-work/reviews"
    folder.mkdir(parents=True)
    for name, text in reports.items():
        (folder / name).write_text(text)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan reviews round 1")
    phase_c.write_text(phase_c.read_text() + "Fixed: publish only after the draft.\n")
    _git(out, "commit", "-q", "-am", "fix plan c")
    return reviewed


def test_a_delta_takes_the_previous_round_of_this_phase_not_a_sibling_phase(render, tmp_path):
    # #345 AC-1: both phases declare #2257; phase b's report (newer by name, a later
    # round of b) must not stand in for phase c's round 1
    out = render(tmp_path / "headed", {"project_name": "d", "modules": {}})
    reviewed = _stacked_phases(out, {
        "2026-10-27-2257-c-plan-r1.md":
            "review: 2257-c-plan-r1\nwork: #2257\nphase: plan\n\nFINDING phase c's own finding\n",
        "2026-10-28-2257-b-plan-r2.md":
            "review: 2257-b-plan-r2\nwork: #2257\nphase: plan\n\nFINDING phase b's finding\n",
    })
    t = _bundle(out, "--base", "main", "--plan", "2257-c-office-edit-publish", "--since", reviewed).stdout
    found = _findings(t)
    assert "phase c's own finding" in found and "phase b" not in found, found
    # without a header the file name decides the same way
    out2 = render(tmp_path / "plain", {"project_name": "d", "modules": {}})
    reviewed = _stacked_phases(out2, {"2026-10-27-2257-c-plan-r1.md": "FINDING phase c's own finding\n",
                                      "2026-10-28-2257-b-plan-r2.md": "FINDING phase b's finding\n"})
    found = _findings(_bundle(out2, "--base", "main", "--plan", "2257-c-office-edit-publish",
                              "--since", reviewed).stdout)
    assert "phase c's own finding" in found and "phase b" not in found, found


def test_a_delta_without_this_phases_report_says_so_rather_than_take_a_siblings(render, tmp_path):
    # #345 AC-2: only phase b has a report — the bundle names the gap
    out = render(tmp_path / "sibling-only", {"project_name": "d", "modules": {}})
    reviewed = _stacked_phases(out, {"2257-b-plan-r1.md": "FINDING phase b's finding\n"})
    t = _bundle(out, "--base", "main", "--plan", "2257-c-office-edit-publish", "--since", reviewed).stdout
    assert "phase b" not in _findings(t)
    assert "no review report for this work item (2257-c-office-edit-publish, #2257)" in t
    # a report named by the issue alone still counts: it names no other phase
    out2 = render(tmp_path / "bare", {"project_name": "d", "modules": {}})
    reviewed = _stacked_phases(out2, {"2257-b-plan-r1.md": "FINDING phase b's finding\n",
                                      "2257-plan-r1.md": "FINDING the issue's finding\n"})
    found = _findings(_bundle(out2, "--base", "main", "--plan", "2257-c-office-edit-publish",
                              "--since", reviewed).stdout)
    assert "the issue's finding" in found and "phase b" not in found, found


def _delta_repo(out):
    """widget (#9) with round 1 reviewed at `reviewed`, then a fix round of
    gate code."""
    _seed_repo(out)
    plans = out / ".process-work/plans"
    widget = plans / "2026-07-09-widget.md"
    widget.write_text(widget.read_text() + "\n" + R1_LINE)
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    return plans, widget, reviewed


def test_an_archived_plan_line_copied_into_a_new_plan_is_not_new(render, tmp_path):
    # D3: a pure move to archive/ is a rename to git; the copied line is old
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plans, widget, reviewed = _delta_repo(out)
    (plans / "archive").mkdir(exist_ok=True)
    _git(out, "mv", str(widget), str(plans / "archive" / widget.name))
    (plans / "2026-07-11-next.md").write_text("# Next\n\ntier: 2\nissue: #9\n\nA fresh approach.\n\n" + R1_LINE)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "archive and replan")
    assert "**REFUTE WARNING:** this delta" in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_a_new_stacked_plan_keeps_its_round_when_the_old_one_is_archived_with_edits(render, tmp_path):
    # D9: no similarity score decides — the new plan's own line is new
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plans, widget, reviewed = _delta_repo(out)
    (plans / "archive").mkdir(exist_ok=True)
    (plans / "archive" / widget.name).write_text(
        "# Archived\n\ntier: 2\nissue: #9\n\n" + "".join(f"- outcome {i}\n" for i in range(30)) + R1_LINE)
    _git(out, "rm", "-q", str(widget))
    (plans / "2026-07-11-next.md").write_text(
        "# Next\n\ntier: 2\nissue: #9\n\nREFUTE work=9 round=1: 7 scenarios, 1 finding — fixed\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "archive with edits, stacked plan")
    # D2: the archived plan is touched, so it is under review too — its old
    # round is named; the new plan's own round stands
    warning = [ln for ln in _bundle(out, "--base", "main", "--since", reviewed).stdout.splitlines()
               if ln.startswith("**REFUTE WARNING:**")]
    assert len(warning) == 1 and "2026-07-11-next.md" not in warning[0], warning
    assert f"and {widget.name} carries no new" in warning[0], warning


def test_a_line_that_starts_to_count_with_a_new_id_is_not_new(render, tmp_path):
    # D6/D11: old rounds are read with the plan's CURRENT ids
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    widget = out / ".process-work/plans/2026-07-09-widget.md"
    widget.write_text(widget.read_text() + "\nREFUTE work=12 round=1: 5 scenarios, 0 findings\n")
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    widget.write_text(widget.read_text().replace("issue: #9\n", "issue: #9\nissue: #12\n"))
    _git(out, "commit", "-q", "-am", "the plan takes over #12")
    assert "**REFUTE WARNING:** this delta" in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_a_copied_plan_brings_no_new_round(render, tmp_path):
    # D1: a copy keeping the old line
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plans, widget, reviewed = _delta_repo(out)
    widget.write_text(widget.read_text() + "REFUTE work=9 round=2: 6 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "refute of the fix")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout
    (plans / "2026-07-11-copy.md").write_text("# Copy\n\ntier: 2\nissue: #9\n\n" + R1_LINE)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a copy of the plan")
    t = _bundle(out, "--base", "main", "--since", reviewed).stdout
    assert "**REFUTE WARNING:**" in t and "2026-07-11-copy.md carries" in t


def test_a_stacked_plans_old_round_merged_into_the_other_is_not_new(render, tmp_path):
    # D2
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plans, widget, _ = _delta_repo(out)
    other = plans / "2026-07-10-other.md"
    other.write_text("# Other\n\ntier: 2\nissue: #9\n\nREFUTE work=9 round=2: 3 scenarios, 0 findings\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "stacked plan")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 3\n", "second fix round")
    widget.write_text(widget.read_text() + "REFUTE work=9 round=2: 3 scenarios, 0 findings\n")
    _git(out, "rm", "-q", str(other))
    _git(out, "commit", "-q", "-am", "merge the stacked plan into the widget")
    assert "**REFUTE WARNING:** this delta" in _bundle(out, "--base", "main", "--since", reviewed).stdout


def test_a_backtick_inside_a_comment_does_not_unhide_it(render, tmp_path):
    # C1/C2: the comment opened first wins; an escaped backtick opens no span
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    base = plan.read_text()
    for hidden in ("\nNote <!-- a `tick\n" + R1_LINE + "--> and `more` here.\n",
                   "\nEscaped \\` then <!-- hidden\n" + R1_LINE + "--> and ` here.\n"):
        plan.write_text(base + hidden)
        _git(out, "commit", "-q", "-am", "plan")
        assert "**REFUTE WARNING:**" in _bundle(out, "--base", "main").stdout, hidden


def test_many_unclosed_comment_openers_are_read_in_linear_time(render, tmp_path):
    # F5: 40k unclosed `<!--` in one paragraph took 39 s
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nprose " + "x <!-- " * 40000 + "\n\n" + R1_LINE)
    _git(out, "commit", "-q", "-am", "plan")
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--base", "main",
                        "--skip-preflight"], cwd=out, capture_output=True, text=True, timeout=15)
    assert r.returncode == 0 and "REFUTE WARNING" not in r.stdout


def test_a_non_utf8_byte_does_not_empty_a_plan(render, tmp_path):
    # F6
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_bytes(plan.read_bytes() + "caf\xe9\n\n".encode("latin-1") + R1_LINE.encode())
    _git(out, "commit", "-q", "-am", "plan")
    t = _bundle(out, "--base", "main").stdout
    assert "REFUTE WARNING" not in t and "tier: 2" in t


def test_an_old_round_moved_with_a_new_id_is_not_new(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    plan = plans / "2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=widget round=1: 12 scenarios, 2 findings — fixed\n")
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    _git(out, "mv", str(plan), str(plans / "2026-07-09-widget-v2.md"))
    moved = plans / "2026-07-09-widget-v2.md"
    moved.write_text(moved.read_text().replace("work=widget round", "work=widget-v2 round"))
    _git(out, "commit", "-q", "-am", "rename, id changed along")
    assert "**REFUTE WARNING:** this delta" in _run(out, "--base", "main", "--since", reviewed).stdout


def test_another_works_identical_line_in_a_plan_in_place_is_not_this_plans_old_round(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    # the other work's plan is archived on main: in place, and not touched by
    # the branch (a touched one would be under review itself — D2)
    archive = out / ".process-work/plans/archive"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / "2026-06-01-a.md").write_text("# a\n\ntier: 2\nissue: #3\n\nREFUTE work=3 round=1: 5 scenarios, 0 findings\n")
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _gate_commit(out, "scripts/process/g.py", "x = 2\n", "fix round")
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nREFUTE work=9 round=1: 5 scenarios, 0 findings\n")
    _git(out, "commit", "-q", "-am", "own refute")
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main", "--since", reviewed).stdout


# --- refute of the tier warning: the tier is read by the gate's own owner

_PLANS = ".process-work/plans"
_FENCED_TIER = "# Plan\n\ntier: 1\nissue: #9\n\nExample:\n\n```\ntier: 3\n```\n"
_SECOND_TIER = "# Plan\n\ntier: 1\nissue: #9\n\n## Decisions\n\n- tier: 2 was considered, kept at 1\n"


def _plan_commit(out, text, name="2026-07-09-widget.md"):
    (out / _PLANS / name).write_text(text)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan edit")


def test_the_bundle_reads_a_plans_tier_as_the_review_gate_does(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        spec = importlib.util.spec_from_file_location("mrb_tier", out / "scripts/process/make_review_bundle.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    gate = mod._review_gate
    for text in (_FENCED_TIER, _SECOND_TIER, "- tier: 2\n", "**tier:** 2\n", "Tier: 2\n", "tier: 2a\n",
                 "<!--\ntier: 2\n-->\n", "    tier: 2\n", "tier: 2\n\ntier: 1\n"):
        m = gate.TIER_DECL.search(gate._unfenced(text))  # how the presence gate reads it
        assert mod._declared_tier([text]) == (int(m.group(1)) if m else None), text


@pytest.mark.parametrize("text", [_FENCED_TIER, _SECOND_TIER])
def test_an_example_or_a_second_tier_line_asks_no_refute(render, tmp_path, text):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _plan_commit(out, text)
    assert "REFUTE WARNING" not in _bundle(out, "--base", "main").stdout
    # and a fenced tier 3 no longer refuses a delta
    r = _run(out, "--base", "main", "--since", "HEAD~1", "--skip-preflight")
    assert r.returncode == 0, r.stderr


def test_a_design_doc_or_a_waived_plan_asks_no_refute(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _plan_commit(out, "# Plan\n\ntier: 2\nissue: #9\n\n" + R1_LINE)
    _plan_commit(out, "# Design\n\ntier: 2\n", "design-widget.md")
    _plan_commit(out, "# Docs\n\ntier: 2\nissue: #12\nreview-waived: docs only, #12\n", "2026-07-10-docs.md")
    t = _bundle(out, "--base", "main").stdout
    assert "REFUTE WARNING" not in t, [ln for ln in t.splitlines() if "REFUTE" in ln]


def test_a_waiver_quoted_in_a_code_block_waives_nothing(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _plan_commit(out, "# Plan\n\ntier: 3\nissue: #9\n\n```\nreview-waived: docs only, #12\n```\n")
    assert "2026-07-09-widget.md (tier: 3) carries no" in _bundle(out, "--base", "main").stdout


def test_the_tier_warning_needs_no_base(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    # without a base the branch's plans cannot be listed (D2) — named, the
    # plan's tier still asks for its refute
    _plan_commit(out, "# Plan\n\ntier: 3\nissue: #9\n")
    r = _bundle(out, "--base", "nosuchbase", "--plan", "widget")
    assert "**REFUTE WARNING:** 2026-07-09-widget.md (tier: 3) carries no" in r.stdout
    assert "REFUTE WARNING" in r.stderr


def test_a_tier_two_plan_without_a_base_is_told_gate_code_went_unchecked(render, tmp_path):
    """Refute of v2.47: Tier 2 needs no refute run, but without a base nobody can
    see gate code — the bundle said nothing at all."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _plan_commit(out, "# Plan\n\ntier: 2\nissue: #9\n")
    r = _bundle(out, "--base", "nosuchbase", "--plan", "widget")
    assert "REFUTE check unavailable: no base ref, so gate code cannot be detected" in r.stdout
    assert "**REFUTE WARNING:**" not in r.stdout


def test_gate_code_warns_once_and_a_long_list_is_cut(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, "scripts/process/g.py")
    r = _bundle(out, "--base", "main")
    assert r.stdout.count("**REFUTE WARNING:**") == 1 and "changes gate code" in r.stdout
    assert r.stderr.count("REFUTE WARNING") == 1
    out = render(tmp_path / "many", {"project_name": "d", "modules": {}})
    _seed_repo(out)
    for i in range(4):
        _plan_commit(out, f"# P{i}\n\ntier: 3\nissue: #{20 + i}\n", f"2026-07-1{i}-p{i}.md")
    line = [ln for ln in _bundle(out, "--base", "main").stdout.splitlines()
            if ln.startswith("**REFUTE WARNING:**")]
    assert len(line) == 1 and line[0].count("(tier: 3)") == 3 and " … carries no" in line[0], line


# --- R3 (#130): the plans the branch touches, --tier, what the reviewer reads


def _module(out, name="make_review_bundle"):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location(f"{name}_r3", out / f"scripts/process/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _plans_section(text):
    return text.split("## Plan(s) under review", 1)[1].split("## Diff under review", 1)[0]


def test_only_the_plans_the_branch_touches_are_under_review(render, tmp_path):
    # D2: every active plan buried the reviewed one downstream (29 of them), and
    # a foreign plan's tier refused the delta of work that was not its own
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plans = out / _PLANS
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-06-01-foreign.md").write_text("# Foreign\n\ntier: 3\nissue: #1\n\nForeign text.\n")
    _spec(out, "900-foreign", "# Foreign spec\n\ntier: 3\n", "- [ ] T1 open\n")
    _seed_repo(out)
    (plans / "2026-07-12-größe.md").write_text("# Second\n\ntier: 1\nissue: #9\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a second plan with a non-ASCII name")
    t = _bundle(out, "--base", "main", "--since", "main").stdout
    section = _plans_section(t)
    assert "### 2026-07-09-widget.md" in section and "### 2026-07-12-größe.md" in section
    assert "foreign" not in section.lower(), section[:400]
    # asked for by name, the foreign plan is bundled (its tier refuses no delta since v2.53)
    r = _run(out, "--base", "main", "--since", "main", "--plan", "foreign", "--skip-preflight")
    assert r.returncode == 0 and "### 2026-06-01-foreign.md" in _plans_section(r.stdout), r.stderr


def test_an_archived_plan_the_branch_touches_is_under_review(render, tmp_path):
    # the plan is archived before the bundle is built (workflow.md): touched
    # by the branch, it is still the plan under review
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / _PLANS
    (plans / "archive").mkdir(exist_ok=True)
    _git(out, "mv", str(plans / "2026-07-09-widget.md"), str(plans / "archive/2026-07-09-widget.md"))
    _git(out, "commit", "-q", "-m", "archive the plan")
    section = _plans_section(_bundle(out, "--base", "main").stdout)
    assert "### 2026-07-09-widget.md" in section and "Build the widget." in section


def test_plan_filter_searches_the_archive_and_the_spec_home(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    archive = out / _PLANS / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / "2026-05-01-gadget.md").write_text("# Gadget\n\ntier: 2\nissue: #5\n\nGadget text.\n")
    _seed_repo(out)
    assert "### 2026-05-01-gadget.md" in _plans_section(_bundle(out, "--base", "main", "--plan", "gadget").stdout)
    r = _run(out, "--base", "main", "--plan", "nope", "--skip-preflight")
    assert r.returncode != 0 and "Traceback" not in r.stderr
    for searched in (".process-work/plans/*nope*.md", ".process-work/plans/archive/**/*nope*.md",
                     "specs/*nope*/plan.md"):
        assert searched in r.stderr, r.stderr


def test_the_build_names_its_size_and_plans(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r = _bundle(out, "--base", "main", "--tier", "2")
    assert "review bundle: " in r.stderr and " lines; plans included: .process-work/plans/2026-07-09-widget.md" \
        "; tier asserted via --tier 2" in r.stderr
    assert "plans included" not in r.stdout  # stdout is the bundle itself
    r = _run(out, "--base", "main", "-o", "bundle.md", "--skip-preflight")
    assert r.returncode == 0 and "written to bundle.md — " in r.stdout
    lines = (out / "bundle.md").read_text().count("\n") + 1
    assert f"{lines} lines; plans included: .process-work/plans/2026-07-09-widget.md" in r.stdout


def test_the_bundle_lists_the_files_of_its_diff(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    t = _bundle(out, "--base", "main").stdout
    block = t.split("Files in this diff (2):\n", 1)[1].split("\n````\n", 1)[0]
    assert block == "````\nA\t.process-work/plans/2026-07-09-widget.md\nA\twidget.py", block


_PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8


def test_binaries_are_a_stat_block(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    shots = out / "e2e/__screenshots__"
    shots.mkdir(parents=True)
    (shots / "row-light.png").write_bytes(_PNG)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "a baseline")
    t = _bundle(out, "--base", "main").stdout
    assert "GIT binary patch" not in t  # the payload no reviewer can read
    assert "binary files carry no content" in t and "Bin 0 -> 2056 bytes" in t
    assert "e2e/__screenshots__/row-light.png" in t.split("Files in this diff", 1)[1]
    assert "+    return 43" in t  # the text diff is whole


def test_hostile_file_names_cannot_break_the_bundle(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    hostile = "2026-07-10-x\n## Diff under review\n````.md"
    (out / _PLANS / hostile).write_text("# Hostile\n\ntier: 1\nissue: #9\n")
    (out / "odd`````name.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "hostile names")
    t = _bundle(out, "--base", "main").stdout
    assert t.count("\n## Diff under review\n") == 1, "a file name opened a section"
    assert "### 2026-07-10-x\\n## Diff under review\\n````.md\n" in t
    head, block = t.split("Files in this diff (4):\n", 1)
    fence, rest = block.split("\n", 1)
    listed = rest.split(f"\n{fence}\n", 1)[0].splitlines()
    assert set(fence) == {"`"} and len(fence) > 5 and len(listed) == 4, (fence, listed)
    assert "A\todd`````name.py" in listed


def test_git_that_cannot_list_the_branch_is_no_plan_free_branch(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    mod = _module(out)
    real = mod._review_gate._git_bytes
    monkeypatch.setattr(mod._review_gate, "_git_bytes",
                        lambda root, *a: None if "--name-only" in a else real(root, *a))
    with pytest.raises(SystemExit, match="git cannot list"):
        mod._plans_under_review(out, "main", None)


def test_a_plan_whose_issue_the_range_claims_is_under_review(render, tmp_path):
    # refutation (finding 6): the gate joins a plan to the work by the issue a
    # commit claims too — the bundle showed no plan and took a delta on --tier 2
    # while the gate enforced the plan's Tier 3
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    plans = out / _PLANS
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-06-01-auth.md").write_text("# Auth\n\ntier: 3\nissue: #42\n\nAuth plan.\n")
    (plans / "2026-06-02-other.md").write_text("# Other\n\ntier: 3\nissue: #43\n\nOther plan.\n")
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feat")
    (out / "auth.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: auth (#42)")
    r = _bundle(out, "--base", "main")
    section = _plans_section(r.stdout)
    assert "### 2026-06-01-auth.md" in section and "Auth plan." in section
    assert "plans included: .process-work/plans/2026-06-01-auth.md" in r.stderr
    # D2 still holds: a plan of an issue the range does not claim stays out
    assert "other" not in section.lower() and "2026-06-02-other" not in r.stderr


@pytest.mark.parametrize("config", ["docs/process/gates.local.json", "docs/process/model-policy.local.json"])
def test_the_local_gate_configuration_is_gate_code(render, tmp_path, config):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _gate_commit(out, config, "{}\n", "configure the gates")
    t = _bundle(out, "--base", "main").stdout
    assert f"changes gate code ({config})" in t, t[:600]


# --- Tier 3 delta: anchored on a full round, refused on scope growth

_T3_PLAN = "# Plan\n\ntier: 3\nissue: #9\n\n## Decisions\n\n- keep the widget pure\n"


def _t3_record(base, head, *, mode="", verdict="block", rnd=1):
    return (f"REVIEW work=9 tier=3 reviewer=r model=m independence=bundle,non-implementing,cross-model "
            f"verdict={verdict} round={rnd} base={base} head={head} diff={'0' * 64}{mode}\n")


def _t3_full_round(out, *, report=True):
    """A Tier 3 work whose full round 1 blocked on widget.py at the returned head."""
    _plan_commit(out, _T3_PLAN)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "review.md").write_text(_t3_record(base, head))
    if report:
        reports = out / ".process-work/reviews"
        reports.mkdir(parents=True, exist_ok=True)
        (reports / "2026-07-10-widget.md").write_text(
            "review: widget\nwork: #9\n\nFINDING sev=blocker action=fix issue=- gate=judgement "
            "widget.py returns the wrong value\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review round 1")
    return head


def _fix(out, rel, body):
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: round 1")


def _touches(text):
    return text.split("DELTA_TOUCHES files=", 1)[1].split("\n", 1)[0]


def test_an_empty_delta_still_shows_the_branch_it_vouches_for(render, tmp_path):
    """Refutation of v2.53: `--since HEAD` showed no code at all, and the bundle still
    named the whole branch for the verdict. The branch surface is always shown; a
    `--since` that names no commit says so."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    t = _bundle(out, "--base", "main", "--since", "HEAD").stdout
    assert "Full branch surface:" in t and "widget.py" in t.split("Full branch surface:", 1)[1]
    assert "nothing was committed since `HEAD`" in t and "HEAD adds nothing over" not in t
    r = _run(out, "--base", "main", "--since", "no-such-ref", "--skip-preflight")
    assert r.returncode != 0 and "--since no-such-ref names no commit" in r.stderr, r.stderr


def test_tier3_delta_from_a_full_round_builds_and_lists_its_files(render, tmp_path):
    """Downstream, Tier 3 re-read 10-13k-line full bundles every round; a fix round
    reads the fix and names the files it touches. A fix outside gate code asks no new
    refute: regression tests and the delta review (a refute after every fix round
    turned each Tier 3 round into two). The verdict binds the whole branch."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    head = _t3_full_round(out)
    _fix(out, "widget.py", "def widget():\n    return 43\n")
    r = _bundle(out, "--base", "main", "--since", head)
    assert "Delta re-review" in r.stdout and "REVIEW_SCOPE" not in r.stdout
    assert _artifact(r.stdout)["base"] == _git(out, "merge-base", "main", "HEAD").stdout.strip()
    assert "widget.py" in _touches(r.stdout)
    assert "make_review_bundle: DELTA_TOUCHES files=" in r.stderr
    assert "REFUTE WARNING" not in r.stdout, r.stdout


def test_tier2_delta_keeps_its_behaviour_and_lists_its_files(render, tmp_path):
    """Scope growth is judged at Tier 3 only; a Tier 2 delta only gains DELTA_TOUCHES."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _fix(out, "other.py", "x = 1\n")
    t = _bundle(out, "--base", "main", "--since", "HEAD~1").stdout
    assert _touches(t) == "other.py" and "REFUTE WARNING" not in t


def _t3_round_of(out, work):
    """A Tier 3 full round 1 attested as `work=<work>` (the plan is `widget`, issue #9),
    its report headed `work: #9`, and a fix of widget.py after it; returns the round's head."""
    _plan_commit(out, _T3_PLAN)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "review.md").write_text(_t3_record(base, head).replace("work=9", f"work={work}"))
    (out / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/reviews/2026-07-10-round-1.md").write_text(
        "work: #9\n\nFINDING sev=blocker action=fix issue=- gate=judgement widget.py is wrong\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "review round 1")
    _fix(out, "widget.py", "def widget():\n    return 43\n")
    return head


def test_plan_report_keys_read_decorated_issue_tokens_but_not_spec_md(render, tmp_path):
    """`issue: **#9**,` and `[#9](url)` name #9 (one normaliser with report
    headers); spec.md's issue is NOT a bundle key — adding it changed which
    prior report the Tier-3 anchor picks (refute round 3)."""
    out = render(tmp_path, {"project_name": "d", "modules": {"speckit": True}})
    d = out / "specs/001-x"
    d.mkdir(parents=True)
    (d / "plan.md").write_text("# Plan\n\ntier: 2\n")
    (d / "spec.md").write_text("# Spec\n\nissue: #9\n")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        spec = importlib.util.spec_from_file_location("bundle_keys", out / "scripts/process/make_review_bundle.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        work = mod._bundled_work(out, None, {d / "plan.md": (d / "plan.md").read_text()})
        slugs, issues = mod._review_gate.expand_work(out, work)[1]
        assert slugs == ("001-x",) and issues == ()
        for token in ("**#9**,", "[#9](https://x/9)", "#9.", "<#9>"):
            _s, got = mod._review_gate.plan_report_keys(".process-work/plans/p.md", f"issue: {token}\n")
            assert got == ((None, 9),), token
    finally:
        sys.path.remove(str(out / "scripts/process"))


# --- advisory: a fix round's regression pin (testing.md) ---

def _fix_round(out: Path, files: dict[str, str], subject: str = "fix: widget") -> str:
    """The seeded branch, reviewed at its head, then a fix commit: the round's `since`."""
    _seed_repo(out)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    for rel, body in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(body)
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", subject, check=True)
    return reviewed


PIN_NOTE = "regression pin missing for the fixed findings (testing.md)"


def test_a_code_only_fix_round_notes_the_missing_regression_pin(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    reviewed = _fix_round(out, {"widget.py": "def widget():\n    return 43\n",
                                "docs/widget.md": "fixed\n", "pyproject.toml": "[x]\n"})
    r = _run(out, "--base", "main", "--since", reviewed, "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert f"{PIN_NOTE}: 1 code file(s) changed, no test file" in r.stdout


@pytest.mark.parametrize("test_file", ["tests/test_widget.py", "src/widget.spec.ts",
                                       "pkg/__tests__/w.js", "conftest.py", "widget_test.go",
                                       "src/widget.vitest.ts"])  # v2.79 #300: vitest's own name
def test_a_fix_round_with_a_test_carries_no_pin_note(render, tmp_path, test_file):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    reviewed = _fix_round(out, {"widget.py": "def widget():\n    return 43\n", test_file: "pin\n"})
    r = _run(out, "--base", "main", "--since", reviewed, "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert PIN_NOTE not in r.stdout


def test_a_delta_bundle_carries_the_fix_streak(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    reviewed = _fix_round(out, {"widget.py": "def widget():\n    return 43\n"})
    (out / "widget.py").write_text("def widget():\n    return 44\n")
    _git(out, "commit", "-q", "-am", "fix: widget again", check=True)
    r = _run(out, "--base", "main", "--since", reviewed, "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert "## Fix streak\nfix-streak: note: 2 fix commits on widget.py" in r.stdout


# --- advisory: a state-machine plan without a transitions table (design-template.md) ---

TRANSITIONS_NOTE = "transitions table likely missing"


def _plan_bundle(out: Path, body: str, local: str | None = None) -> str:
    _seed_repo(out)
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text("# Plan\n\ntier: 2\nissue: #9\n\n" + body)
    if local is not None:
        (out / "docs/process/review.local.md").write_text(local)
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "plan", check=True)
    r = _run(out, "--base", "main", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_a_plan_of_states_and_events_without_a_table_gets_the_note(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    text = _plan_bundle(out, "Each Event moves the order State; a stale grant must expire.\n")
    plans = text.split("## Plan(s) under review", 1)[1].split("## Diff under review", 1)[0]
    assert f"*(note: {TRANSITIONS_NOTE} — the plan speaks of state, event, expire" in plans


@pytest.mark.parametrize("body", [
    "Each event moves the state.\n\n## Transitions\n\n| State | Event | Result |\n",
    "Render the widget in blue.\n",
    "Rename the event handler.\n\n```\nstate transition replay\n```\n",  # fenced: a quotation
], ids=["with-table", "unrelated", "fenced"])
def test_no_transitions_note_with_a_table_or_without_the_vocabulary(render, tmp_path, body):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    assert TRANSITIONS_NOTE not in _plan_bundle(out, body)


def test_a_project_word_from_review_local_counts(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    body = "The saga emits an event per step.\n"
    assert TRANSITIONS_NOTE not in _plan_bundle(out, body)
    out2 = render(tmp_path / "local", {"project_name": "d", "modules": {}})
    text = _plan_bundle(out2, body, local="# Local\n\ntransitions-vocabulary: Saga, not a word!\n")
    assert f"{TRANSITIONS_NOTE} — the plan speaks of event, saga " in text


def _bundle_module(out: Path, name: str):
    """make_review_bundle loaded from the rendered tree, its siblings importable."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location(name, out / "scripts/process/make_review_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_transitions_heading_has_one_owner(render, tmp_path):
    """v2.77 D1: the bundle's note and plan-structure read one rule for a `## Transitions`
    heading — the review gate's, never a copy in the bundle."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    try:
        mod = _bundle_module(out, "bundle_transitions")
        rule = mod._review_gate.TRANSITIONS_HEADING
        assert rule.search("x\n### Transitions (order)\n") and not rule.search("# Transitions\n")
        # up to three spaces in an ATX heading is still one; four is indented code
        assert rule.search("x\n   ## Transitions\n") and not rule.search("x\n    ## Transitions\n")
        assert not hasattr(mod, "_TRANSITIONS_HEADING")
        src = (out / "scripts/process/make_review_bundle.py").read_text()
        assert "_review_gate.TRANSITIONS_HEADING" in src and "Transitions\\b" not in src
    finally:
        sys.path.remove(str(out / "scripts/process"))


# --- v2.77 G1: the report names its round in its header --------------------------------

def _block(work: str, rnd: int) -> str:
    return (f"REVIEW work={work} tier=2 reviewer=r model=m independence=bundle,non-implementing "
            f"verdict=block round={rnd}\n")


def _round_note(text: str) -> str | None:
    m = re.search(r"form\.py report new[^\n]* --round (\d+)", text)
    return m.group(1) if m else None


def test_the_bundle_asks_for_the_round_attest_will_write(render, tmp_path):
    """#293 AC-5: findings are counted per round only when the report says its round; the
    bundle computes it as attest numbers the REVIEW line (`attest.round_problems`)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    text = _bundle(out, "--base", "main").stdout
    grammar = text.split("## Required output grammar", 1)[1]
    assert _round_note(grammar) == "1" and "header block" in grammar
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    # the slug and the issue are one work, and an uncommitted block counts, as in attest
    (journal / "2026-07-10.md").write_text(_block("widget", 1) + _block("9", 2))
    assert _round_note(_bundle(out, "--base", "main").stdout) == "3"
    # a plan review counts its `-plan` rounds apart
    plan = _bundle(out, "--base", "main", "--plan", "widget", "--plan-review").stdout
    assert _round_note(plan) == "1" and "The writer puts `phase: plan`" in plan


def test_no_round_header_when_the_work_cannot_be_determined(render, tmp_path):
    """Without a plan there is no work to count; ids of the bundle that count differently
    (a plan review's ids count apart, literally) name no one round — the header is left out."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _git(out, "rm", "-q", "-r", ".process-work/plans", check=True)
    _git(out, "commit", "-q", "-m", "no plan", check=True)
    text = _bundle(out, "--base", "main").stdout
    assert _round_note(text) is None and "round: <n>" not in text
    out2 = render(tmp_path / "split", {"project_name": "d", "modules": {}})
    _seed_repo(out2)
    journal = out2 / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-07-10.md").write_text(_block("9-plan", 1))  # widget-plan still counts 1
    assert _round_note(_bundle(out2, "--base", "main", "--plan", "widget", "--plan-review").stdout) is None


def _lines(n: int, word: str = "x") -> str:
    return "".join(f"{word}_{i} = {i}\n" for i in range(n))


FIX_PASS = "**FIX-PASS WARNING:**"


def test_a_large_fix_pass_is_warned_on_the_delta_the_bundle_shows(render, tmp_path):
    """#297 AC-3: downstream, a fix pass of ten or more findings was followed by a
    fix-induced blocker in 86 % of rounds. The warning counts the delta the bundle shows:
    tests, `.process-work/`, CHANGELOG and what a merge of main brings stay out."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text(_lines(900, "t"))
    (out / ".process-work/journal").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/journal/2026-07-10.md").write_text(_lines(400, "j"))
    (out / "CHANGELOG.md").write_text(_lines(400, "c"))
    (out / "widget.py").write_text(_lines(300, "w"))  # 300 added + 2 deleted: 302 lines
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "fix: widget", check=True)
    # main moves on; merging it brings 1,000 lines the fix pass did not write
    _git(out, "checkout", "-q", "main", check=True)
    (out / "vendor.py").write_text(_lines(1000, "v"))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "feat: vendor", check=True)
    _git(out, "checkout", "-q", "feat", check=True)
    _git(out, "merge", "-q", "--no-ff", "-m", "merge main", "main", check=True)
    text = _bundle(out, "--base", "main", "--since", reviewed).stdout
    warning = next(ln for ln in text.splitlines() if ln.startswith(FIX_PASS))
    assert "302 lines" in warning and "sibling paths" in warning, warning
    r = _run(out, "--base", "main", "--since", reviewed, "--skip-preflight")
    assert "make_review_bundle: FIX-PASS WARNING:" in r.stderr


def test_a_small_fix_pass_or_a_first_round_gets_no_warning(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "widget.py").write_text(_lines(298, "w"))  # 298 + 2 = 300: at the limit, not above
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text(_lines(900, "t"))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "fix: widget", check=True)
    stdout = _bundle(out, "--base", "main", "--since", reviewed).stdout
    assert FIX_PASS not in stdout and "FIX-PASS check unavailable" not in stdout  # measured, at the boundary
    (out / "widget.py").write_text(_lines(900, "w"))
    _git(out, "commit", "-q", "-am", "feat: more", check=True)
    assert FIX_PASS not in _bundle(out, "--base", "main").stdout  # a full round is no fix pass


def test_a_fix_pass_counts_a_move_once_and_leaves_lock_files_and_fragments_out(render, tmp_path):
    """Refute v2.77 F: a pure move is no change of twice its size, and what the SIZE WARNING
    leaves out (lock files) plus `changelog.d/` fragments are no production lines either."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "big.py").write_text(_lines(400, "b"))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "feat: big", check=True)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "mv", "big.py", "moved.py", check=True)
    (out / "uv.lock").write_text(_lines(2000, "u"))
    (out / "web").mkdir()
    (out / "web/package-lock.json").write_text(_lines(2000, "l"))
    (out / "changelog.d").mkdir()
    (out / "changelog.d/297.md").write_text(_lines(400, "c"))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "fix: move and lock", check=True)
    assert FIX_PASS not in _bundle(out, "--base", "main", "--since", reviewed).stdout
    # the count still sees what the pass writes into the product, beside a move
    (out / "extra.py").write_text(_lines(301, "e"))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "fix: extra", check=True)
    text = _bundle(out, "--base", "main", "--since", reviewed).stdout
    warning = next(ln for ln in text.splitlines() if ln.startswith(FIX_PASS))
    assert "301 lines" in warning, warning


def test_the_fix_pass_warning_states_the_measured_rates(render, tmp_path):
    """Refute v2.77 F: downstream, passes above 300 lines drew a fix-induced blocker in
    67–100 % of next rounds (n=13); six to nine findings in 46 %, ten or more in 86 %."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reviewed = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "extra.py").write_text(_lines(400, "e"))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "fix: extra", check=True)
    text = _bundle(out, "--base", "main", "--since", reviewed).stdout
    warning = " ".join(next(ln for ln in text.splitlines() if ln.startswith(FIX_PASS)).split())
    assert "about half the rounds" not in warning
    assert "in two of three next rounds or more" in warning, warning
    assert "six to nine findings in about half, ten or more in most" in warning, warning


def _round_problems(out: Path, work: str, round_: str):
    _bundle_module(out, "bundle_round_probe")
    attest = importlib.import_module("attest")
    return attest.round_problems(argparse.Namespace(work=work, round_=round_), out,
                                 out / ".process-work/journal")


def _blocked_head(out: Path, work: str) -> tuple[str, str]:
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-07-10.md").write_text(
        f"REVIEW work={work} tier=2 reviewer=r model=m independence=bundle,non-implementing "
        f"base={base} head={head} verdict=block round=1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", f"docs: attest {work} round 1, lens a")
    return head, base


def test_a_second_lens_on_a_blocked_head_is_named_that_round(render, tmp_path):
    """#303 AC-2: a blocking review on this very head is the round another lens writes —
    the same round `attest.py --round` accepts, not the next counter value."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _blocked_head(out, "9")
    text = _bundle(out, "--base", "main").stdout
    assert _round_note(text) == "1"
    grammar = text.split("## Required output grammar", 1)[1]
    assert "attest.py --round 1" in grammar
    written, _notes, refusals = _round_problems(out, "9", "1")
    assert written == 1 and refusals == [], (written, refusals)
    out2 = render(tmp_path / "plan", {"project_name": "d", "modules": {}})
    _seed_repo(out2)
    _blocked_head(out2, "9-plan")
    plan = _bundle(out2, "--base", "main", "--plan", "widget", "--plan-review").stdout
    assert _round_note(plan) == "1"
    written, _notes, refusals = _round_problems(out2, "9-plan", "1")
    assert written == 1 and refusals == [], (written, refusals)


def test_a_fix_above_the_blocked_head_is_the_next_round(render, tmp_path):
    """A block on an older head does not lower the counter: a fix above it is round 2."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _blocked_head(out, "9")
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "widget.py")
    _git(out, "commit", "-q", "-m", "fix: widget")
    assert _round_note(_bundle(out, "--base", "main").stdout) == "2"


def test_the_round_header_says_a_second_lens_writes_the_blocked_round(render, tmp_path):
    """A block line without `head=` cannot be tied to the bundle's head — it names the
    next round, and the general sentence says what a second lens writes."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-07-10.md").write_text(_block("9", 1))
    text = _bundle(out, "--base", "main").stdout
    assert _round_note(text) == "2"
    flat = " ".join(text.split("## Required output grammar", 1)[1].split())
    assert ("A second lens of a round that already blocked uses that round in the "
            "report writer and passes `attest.py --round <that round>`") in flat


def test_a_measured_regression_scores_100_and_class_is_asked_of_blockers(render, tmp_path):
    """#297 AC-4 and #297 AC-6: the bundle tells the scorer a measured old/new difference
    is not its to lower, and the grammar makes `class=` mandatory for blockers and majors."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    flat = " ".join(_bundle(out, "--base", "main").stdout.split())
    assert "A measured old/new difference scores 100: the scorer may refute the measurement, " \
           "never lower the score." in flat
    assert "`class`: required on every `blocker` and `major`" in flat


def test_the_report_header_reads_the_round(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    try:
        gate = _bundle_module(out, "bundle_round_header")._review_gate
        head = gate.report_header("review: widget\nwork: #9\nround: 3\n\nround: 4\n")
        assert head["round"] == ["3"] and head["work"] == ["#9"]
        assert "round" not in gate.report_header("review: widget\n\nround: 2\n")
    finally:
        sys.path.remove(str(out / "scripts/process"))



def test_the_bundle_carries_the_anchors_of_the_touched_folders(render, tmp_path, tmp_path_factory):
    """#253: a reviewer without tools sees only the bundle; a monorepo keeps its stack
    rules in nested anchors — the touched folders' anchors ride along, others do not."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    (out / "backend").mkdir()
    (out / "backend/CLAUDE.md").write_text("# backend rules\nLayering is directed.\n")
    (out / "web").mkdir()
    (out / "web/AGENTS.md").write_text("# web rules\nTokens only.\n")
    _seed_repo(out)
    plain = _bundle(out, "--base", "main").stdout
    assert "Stack anchor" not in plain
    (out / "backend/app.py").write_text("X = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "backend change")
    r = _bundle(out, "--base", "main").stdout
    assert "## Stack anchor `backend/CLAUDE.md`" in r and "Layering is directed." in r
    assert "web/AGENTS.md" not in r and "Tokens only." not in r
    # AGENTS.md is an anchor too; a link out of the repository is none (refute v2.75 r3)
    outside = tmp_path_factory.mktemp("outside") / "secret.md"
    outside.write_text("TOP-SECRET\n")
    (out / "lib").mkdir()
    (out / "lib/CLAUDE.md").symlink_to(outside)
    (out / "web/page.ts").write_text("x\n")
    (out / "lib/a.py").write_text("x\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "web and lib change")
    r = _bundle(out, "--base", "main").stdout
    assert "## Stack anchor `web/AGENTS.md`" in r and "Tokens only." in r
    assert "TOP-SECRET" not in r and "Stack anchor `lib/CLAUDE.md`" not in r


def test_plan_filter_by_issue_finds_a_plan_without_the_number_in_its_name(render, tmp_path):
    """#207 6c: `--plan 77` matched file names only; a plan declaring `issue: #77` under
    another name was reported as due and then refused."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plans = out / ".process-work/plans"
    (plans / "2026-10-19-widget-polish.md").write_text("# Plan\n\nissue: #77\ntier: 2\n\n## Decisions\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan for #77")
    for flt in ("77", "#77"):
        r = _bundle(out, "--base", "main", "--plan", flt).stdout
        assert "2026-10-19-widget-polish.md" in r, flt
    r = _run(out, "--base", "main", "--plan", "78", "--skip-preflight")
    assert r.returncode != 0 and "matches no plan" in (r.stdout + r.stderr)
    # read as the gate reads work ids: a fenced example and an archived plan of the
    # reopened issue are not this issue's plans (refute v2.75 r3)
    (plans / "2026-10-01-template-docs.md").write_text("# Plan\n\nissue: #5\ntier: 3\n\n```\nissue: #77\n```\n")
    (plans / "archive").mkdir(exist_ok=True)
    (plans / "archive/2026-03-01-first-try.md").write_text("# Plan\n\nissue: #77\ntier: 3\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "other plans")
    r = _bundle(out, "--base", "main", "--plan", "77").stdout
    bundled = [ln for ln in r.splitlines() if ln.startswith("### ")]
    assert any("widget-polish" in ln for ln in bundled), bundled
    assert not any("template-docs" in ln or "first-try" in ln for ln in bundled), bundled


# --- #281: checklist sections scoped by the path classes a diff touches ----------

SECTION_MAP = {"classes": {"code": ["*.py", "scripts/**"], "ui": ["frontend/**"],
                           "records": [".process-work/**"]},
               "sections": {"Surfaces": ["ui"], "Security": ["code", "ui"]}}


def _seed_with_map(out: Path, data) -> None:
    (out / "docs/process/review-sections.local.json").write_text(json.dumps(data))
    _seed_repo(out)


def _checklist_part(text: str) -> str:
    return text.split("## What a review checks", 1)[1].split("## This project's review dimensions", 1)[0]


def test_a_section_no_touched_class_reaches_is_left_out_and_named(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_with_map(out, SECTION_MAP)
    part = _checklist_part(_run(out, "--skip-preflight", "--base", "main").stdout)
    assert "## Surfaces" not in part and "## Security" in part and "## Correctness" in part, part[:400]
    assert "omitted for this diff" in part and "Surfaces — the UI acceptance floor" in part


def test_a_path_no_class_knows_keeps_every_section(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_with_map(out, SECTION_MAP)
    (out / "notes.txt").write_text("x\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "notes")
    part = _checklist_part(_run(out, "--skip-preflight", "--base", "main").stdout)
    assert "## Surfaces" in part and "notes.txt is in no path class" in part, part[-400:]


def test_without_a_map_or_with_a_bad_one_every_section_stays(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    part = _checklist_part(_run(out, "--skip-preflight", "--base", "main").stdout)
    assert "## Surfaces" in part and "omitted" not in part
    out2 = render(tmp_path / "bad", {"project_name": "d", "modules": {}})
    _seed_with_map(out2, {"classes": {"code": ["*.py"]}, "sections": {"Surfaces": ["nope"]}})
    part = _checklist_part(_run(out2, "--skip-preflight", "--base", "main").stdout)
    assert "## Surfaces" in part and "every section kept" in part


def _surfaces(text: str) -> str | None:
    part = _checklist_part(text)
    return part.split("## Surfaces", 1)[1].split("\n## ", 1)[0] if "## Surfaces" in part else None


def test_ac7_without_a_map_an_indirect_ui_consumer_keeps_surfaces(render, tmp_path):
    """T4 AC-7: no path heuristic leaves Surfaces out — a formatter a UI view reads, changed
    alone, keeps it without a section map, in the previous release's wording (owner decision
    "Supervised input = previous release": the one-line skip went with the Surfaces rewrite)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    init_repo(out)
    (out / "app/ui").mkdir(parents=True)
    (out / "app/ui/view.py").write_text("from fmt import label\n\ndef view(x):\n    return label(x)\n")
    (out / "fmt.py").write_text("def label(x):\n    return str(x)\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base: view")
    _git(out, "checkout", "-q", "-b", "feat")
    (out / "fmt.py").write_text("def label(x):\n    return f'{x:,}'\n")
    _git(out, "commit", "-qam", "feat: thousands")
    surfaces = _surfaces(_run(out, "--skip-preflight", "--base", "main").stdout)
    assert surfaces is not None
    flat = " ".join(surfaces.split())
    assert "For any change with a UI surface. These are the defects that ship when nobody opens the page" in flat
    assert "say so in one line and skip" not in flat


def test_ac7_a_ui_change_with_screenshots_keeps_surfaces_and_the_d9_block(render, tmp_path):
    """T4 AC-7: seeded screenshots without a section map: Surfaces and the usability block ride."""
    out = _visual_repo(render, tmp_path)
    t = _run(out, "--skip-preflight", "--base", "main").stdout
    assert _surfaces(t) is not None and "Judge usability, do not only describe" in _surfaces(t)
    assert "USABILITY — judge each screen, do not only describe it" in t


def test_t4_the_output_grammar_is_one_compact_executable_example(render, tmp_path):
    """T4: each command once, the judgment the evidence needs, no restatement of the checks
    form.py and attest.py make (the REVIEW field list, the verdict and integer rules)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    grammar = _run(out, "--skip-preflight", "--base", "main").stdout.split("## Required output grammar", 1)[1]
    for command in ("form.py report new", "form.py evidence add", "form.py report verdict",
                    "attest.py --bundle", "FINDING sev="):
        assert command in grammar, command
    assert grammar.count("form.py report new") == 1
    assert "REVIEW independence=…" not in grammar and "one of ['block', 'pass']" not in grammar
    assert "`tier`/`round`: integers" not in grammar
    assert "'cross-model'" in grammar and "'single-family'" in grammar  # tokens from the gate
    assert len(grammar.split()) < 450, len(grammar.split())


def test_an_empty_path_list_keeps_every_section(render, tmp_path):
    """Refute of #281: an empty diff matched no class, so every mapped section was left out."""
    import importlib.util
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        spec = importlib.util.spec_from_file_location("bundle_scope", out / "scripts/process/make_review_bundle.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    text = "# Checklist\n\n## Surfaces\n\nui\n\n## Security\n\nsec\n"
    assert mod._scoped_checklist(text, [], SECTION_MAP) == (text, "")


def test_a_branch_cannot_scope_its_own_review(render, tmp_path):
    """The map is read at the base: a branch adding one leaves out nothing."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "docs/process/review-sections.local.json").write_text(json.dumps(SECTION_MAP))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "map")
    part = _checklist_part(_run(out, "--skip-preflight", "--base", "main").stdout)
    assert "## Surfaces" in part and "omitted" not in part


# --- #379: a code review starts only on a branch that merges into main -------

def _conflict_on_main(out: Path) -> str:
    """main changes widget.py the way the checked-out branch did not: a
    conflict. Returns main's commit."""
    branch = _git(out, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")
    (out / "widget.py").write_text("def widget():\n    return 7\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "main: widget")
    main_tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", branch)
    return main_tip


def _marking_preflight(out: Path) -> Path:
    marker = out.parent / f"{out.name}-preflight-ran"
    (out / "scripts/process/gate_runner.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n")
    return marker


def test_a_branch_that_conflicts_with_main_is_refused_before_the_preflight(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _seed_repo(out)
    marker = _marking_preflight(out)
    # a clean merge changes nothing
    r = _run(out, "--base", "main")
    assert r.returncode == 0 and "Review bundle" in r.stdout and marker.exists(), r.stderr
    assert "conflict" not in r.stderr and "could not check" not in r.stderr
    marker.unlink()
    _conflict_on_main(out)
    r = _run(out)
    assert r.returncode == 1 and "Review bundle" not in r.stdout
    assert "widget.py" in r.stderr and "merge main into the branch" in r.stderr, r.stderr
    assert not marker.exists(), "the preflight ran before the conflict check"
    # an explicit --base is never what the merge is checked against
    r = _run(out, "--base", "HEAD^")
    assert r.returncode == 1 and "widget.py" in r.stderr and not marker.exists(), r.stderr
    # a plan reviewer reads no code: not checked
    r = _run(out, "--plan-review", "--skip-preflight", "--base", "main")
    assert r.returncode == 0, r.stderr
    assert "conflict" not in r.stderr and "could not check" not in r.stderr


def test_a_plan_review_bundle_runs_no_preflight(render, tmp_path):
    # v2.94 C3: a plan reviewer reads no code — neither a red nor a missing
    # gate runner keeps the plan bundle from being built
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _seed_repo(out)
    marker = _marking_preflight(out)
    r = _run(out, "--plan-review", "--base", "main")
    assert r.returncode == 0 and "Review bundle" in r.stdout, r.stderr
    assert not marker.exists(), "the preflight ran for a plan review"
    (out / "scripts/process/gate_runner.py").write_text("raise SystemExit(1)\n")
    r = _run(out, "--plan-review", "--base", "main")
    assert r.returncode == 0 and "Review bundle" in r.stdout, r.stderr
    (out / "scripts/process/gate_runner.py").unlink()
    r = _run(out, "--plan-review", "--base", "main")
    assert r.returncode == 0 and "Review bundle" in r.stdout, r.stderr
    # guard: a code bundle still blocks on the red runner's absence
    r = _run(out, "--base", "main")
    assert r.returncode == 2 and "Review bundle" not in r.stdout, r.stderr
    assert "--plan-review" in _run(out, "--help").stdout


def test_the_bundle_header_names_the_size_attest_records(render, tmp_path):
    # v2.94 E3: the number of the round's SIZE line, tests and bookkeeping left out
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text("def test_widget():\n    assert True\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "test: widget")
    r = _run(out, "--base", "main", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert "Review size: 2 changed lines in 1 file(s)" in r.stdout, r.stdout[:2000]
    r = _run(out, "--plan-review", "--base", "main")
    assert r.returncode == 0 and "Review size:" not in r.stdout, r.stderr


def test_an_unanswered_merge_check_is_named_with_its_base_never_clean(render, tmp_path):
    import os
    import shutil
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _seed_repo(out)
    main_tip = _conflict_on_main(out)
    fake = tmp_path / "bin"
    fake.mkdir()
    # a git that cannot answer merge-tree (an old one says "unknown option")
    (fake / "git").write_text("#!/bin/sh\n"
                              "for a in \"$@\"; do [ \"$a\" = merge-tree ] && exit 129; done\n"
                              f"exec {shutil.which('git')} \"$@\"\n")
    (fake / "git").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"),
                        "--skip-preflight", "--base", "main"], cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert "could not check (" in r.stderr and main_tip in r.stderr, r.stderr
    assert "Review bundle" in r.stdout
    # the reviewer reads the bundle, not stderr: the note is in it (refute v2.87)
    assert "**MERGE WARNING:** conflict pre-check: could not check (" in r.stdout, r.stdout[:400]
    assert "form: required" in r.stdout.split("\n\n", 1)[0].splitlines()


def test_a_stacked_branch_names_its_conflicting_parent(render, tmp_path):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _seed_repo(out)  # feat changes widget.py
    _conflict_on_main(out)  # and main changes it too: feat conflicts
    _git(out, "checkout", "-q", "-b", "child")
    (out / "gadget.py").write_text("g = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "child: gadget")
    # named with --base: asserted as the parent
    r = _run(out, "--skip-preflight", "--base", "feat")
    assert r.returncode == 1, r.stderr
    assert "widget.py" in r.stderr and "parent branch feat" in r.stderr, r.stderr
    assert "rebase feat onto main" in r.stderr, r.stderr
    # found by the graph alone: a suspect, with both remedies (refute v2.87)
    r = _run(out, "--skip-preflight")
    assert r.returncode == 1, r.stderr
    assert "widget.py" in r.stderr and "which feat carries too" in r.stderr, r.stderr
    assert "if this branch is stacked on feat, rebase feat onto main" in r.stderr, r.stderr
    assert "otherwise merge main into the branch" in r.stderr and "parent branch" not in r.stderr, r.stderr


def test_a_child_or_a_backup_is_never_named_the_parent(render, tmp_path):
    """Refute v2.87: a branch started from the reviewed one, or an older copy
    of it, has the same graph as a parent — never asserted, never the only remedy."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _seed_repo(out)  # feat changes widget.py
    _conflict_on_main(out)
    feat_first = _git(out, "rev-list", "--reverse", "main..HEAD").stdout.split()[0]
    _git(out, "branch", "feat-backup", feat_first)
    _git(out, "checkout", "-q", "-b", "feat-followup", feat_first)
    (out / "other.py").write_text("o = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "followup")
    _git(out, "checkout", "-q", "feat")
    (out / "more.py").write_text("m = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: more")
    r = _run(out, "--skip-preflight")
    assert r.returncode == 1 and "widget.py" in r.stderr, r.stderr
    assert "parent branch" not in r.stderr and "merge main into the branch" in r.stderr, r.stderr


def test_a_parent_that_already_resolved_the_conflict_is_not_told_to_rebase(render, tmp_path):
    """Refute v2.87 r2: the parent merged main and resolved widget.py — the child
    is told to rebase onto it, not to have the parent rebased."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _seed_repo(out)  # feat changes widget.py
    _git(out, "checkout", "-q", "-b", "child")
    (out / "gadget.py").write_text("g = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "child: gadget")
    _git(out, "checkout", "-q", "feat")
    _conflict_on_main(out)  # main changes widget.py too
    _git(out, "merge", "-q", "-X", "ours", "main", "-m", "feat: merge main")
    _git(out, "checkout", "-q", "child")
    r = _run(out, "--skip-preflight", "--base", "feat")
    assert r.returncode == 1 and "widget.py" in r.stderr, r.stderr
    assert "feat already resolves them" in r.stderr and "rebase this branch onto feat" in r.stderr, r.stderr
    assert "rebase feat onto main" not in r.stderr, r.stderr


# --- v2.104 P1: binary delta stat, spec.md, slim plan-review, round-cap, --since records ---

def test_since_with_binary_uses_stat_instead_of_doubling_the_diff(render, tmp_path):
    """P1.1: `--since` with a binary file emits `--stat=200` once, not a second copy of the diff."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x01" * 20)
    (out / "widget.py").write_text("def widget():\n    return 99  # UNIQUE_DELTA_MARKER\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: add binary and change widget")
    text = _bundle(out, "--base", "main", "--since", r1).stdout
    assert text.count("UNIQUE_DELTA_MARKER") == 1, "delta diff was printed twice"
    assert "img.png" in text and "Bin " in text


def test_spec_md_is_embedded_for_spec_plan_without_polluting_plan_metadata(render, tmp_path):
    """P1.2: companion `specs/<dir>/spec.md` is embedded under Plan(s) under review,
    while `_bundled_work` / `_declared_tier` / `plans included:` stay plan.md-only."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "007-alpha")
    sdir = out / "specs/007-alpha"
    sdir.mkdir(parents=True)
    (sdir / "spec.md").write_text("# Spec\n\ntier: 3\nissue: #999\n\n- AC-1: must work\n")
    (sdir / "plan.md").write_text("# Plan\n\ntier: 2\nissue: #7\n\nImplement alpha.\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: add spec and plan")
    r = _bundle(out, "--base", "main")
    assert "### specs/007-alpha/spec.md" in r.stdout
    assert "- AC-1: must work" in r.stdout
    assert "plans included: specs/007-alpha/plan.md" in r.stderr
    assert "spec.md" not in r.stderr.split("plans included:", 1)[1]
    assert "REFUTE WARNING" not in r.stdout  # tier stayed 2 from plan.md, not 3 from spec.md


def test_plan_review_bundle_slims_checklist_drops_code_warnings_and_omits_added_plan_hunks(render, tmp_path):
    """P1.3: `--plan-review` keeps REVIEW_ARTIFACT + all plan-review checklist obligations,
    skips code-only REFUTE WARNING / UI evidence, omits diff hunks ONLY for newly added `A`
    plans byte-identical to HEAD, and keeps hunks for modified `M` plans and `--since`."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "plan-branch")
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    plan = plans / "2026-11-28-myplan.md"
    plan.write_text("# Plan\n\ntier: 3\nissue: #55\n\nUNIQUE_PLAN_LINE\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: add tier-3 plan")

    text = _bundle(out, "--base", "main", "--plan-review").stdout
    assert "REVIEW_ARTIFACT base=" in text
    assert "**REFUTE WARNING:**" not in text
    assert "## UI evidence" not in text
    checklist_part = text.split("## What a review checks", 1)[1].split(
        "## Product frame (judge direction against this)", 1)[0]
    for heading in ("## Does the declared tier hold?", "## Decisions",
                    "## Product frame", "## Specification quality"):
        assert heading in checklist_part, heading
    assert "**Plan decides:**" in checklist_part and "- In a plan review:" in checklist_part
    assert "## Definition of Done" not in checklist_part
    assert "plan-review checklist:" in checklist_part
    assert "duplicate diff hunks skipped:" in text
    assert text.count("UNIQUE_PLAN_LINE") == 1  # bundled once, not duplicated as `+` diff

    # dirty worktree on the plan keeps diff hunks
    plan.write_text(plan.read_text() + "\nUNCOMMITTED_EDIT\n")
    dirty_text = _bundle(out, "--base", "main", "--plan-review").stdout
    assert "duplicate diff hunks skipped:" not in dirty_text
    assert "+UNIQUE_PLAN_LINE" in dirty_text
    plan.write_text("# Plan\n\ntier: 3\nissue: #55\n\nUNIQUE_PLAN_LINE\n")

    # --since delta always shows plan diff hunks
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    plan.write_text(plan.read_text() + "\nROUND2_FIX_LINE\n")
    _git(out, "commit", "-qam", "docs: fix plan r2")
    delta_text = _bundle(out, "--base", "main", "--plan-review", "--since", r1).stdout
    assert "+ROUND2_FIX_LINE" in delta_text

    # modified (`M`) plan committed on main keeps its diff hunks on a full bundle
    _git(out, "checkout", "-q", "main")
    (plans / "2026-11-20-existing.md").write_text("# Existing\n\ntier: 2\nissue: #56\n\nOLD_LINE\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: seed existing plan on main")
    _git(out, "checkout", "-q", "-b", "mod-plan")
    (plans / "2026-11-20-existing.md").write_text("# Existing\n\ntier: 2\nissue: #56\n\nMODIFIED_LINE\n")
    _git(out, "commit", "-qam", "docs: modify existing plan")
    mod_text = _bundle(out, "--base", "main", "--plan-review").stdout
    assert "duplicate diff hunks skipped:" not in mod_text
    assert "+MODIFIED_LINE" in mod_text


def test_round_cap_warning_appears_after_three_blocks(render, tmp_path):
    """P1.4: bundle warns once a work reaches 3 distinct blocking rounds without a cap decision."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-11-28.md").write_text(_block("9", 1) + _block("9", 2) + _block("9", 3))
    r = _bundle(out, "--base", "main")
    assert "**ROUND-CAP WARNING:**" in r.stdout and "ROUND-CAP WARNING:" in r.stderr
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nDECISION 2026-11-28 owner: round-cap work=9 continue\n")
    r2 = _bundle(out, "--base", "main")
    assert "**ROUND-CAP WARNING:**" not in r2.stdout


def test_since_warns_on_missing_fix_round_records_and_strict_records_blocks(render, tmp_path):
    """P1.7 (D1): `--since` on Tier 2+ code bundles warns via attest_evidence when a blocked
    round lacks ROOT-CAUSE/class-test, and `--strict-records` fails with exit 1 only when
    the bundle preamble itself carries the warning (not when quoted in the diff/plan)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text().replace("tier: 2", "tier: 3") +
                    "\nREFUTE work=9 round=1: examined the whole change\n")
    _git(out, "commit", "-qam", "exercise full fix-round duties")
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-11-28.md").write_text(_block("9", 1))
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fix: round 1 without root-cause")

    r = _run(out, "--skip-preflight", "--base", "main", "--since", r1)
    assert r.returncode == 0
    assert "**MISSING RECORD WARNING:**" in r.stdout and "MISSING RECORD WARNING:" in r.stderr
    r_strict = _run(out, "--skip-preflight", "--base", "main", "--since", r1, "--strict-records")
    assert r_strict.returncode == 1 and "strict-records" in r_strict.stderr

    # skipping class-test clears the warning; quoting the marker in the plan must not false-trigger
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text() + "\nNote: mentions **MISSING RECORD WARNING:** in prose.\n"
                    "skipped class-test work=9: test-only scenario\n")
    _git(out, "commit", "-qam", "docs: skip class-test")
    r_ok = _run(out, "--skip-preflight", "--base", "main", "--since", r1, "--strict-records")
    assert r_ok.returncode == 0
    assert "**MISSING RECORD WARNING:**" not in r_ok.stdout.split("\n## The binding rules (kernel)\n", 1)[0]


def test_bundle_reports_touched_parcels_and_split_hint(render, tmp_path):
    """P9.2 (AC-13): make_review_bundle lists touched parcels from testing.local.json and
    emits a split advisory when more than two parcels are touched."""
    import json
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    cfg = out / "docs/process/testing.local.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({
        "parcels": {
            "ui": ["ui/**"],
            "api": ["api/**"],
            "jobs": ["jobs/**"],
        }
    }), encoding="utf-8")
    (out / "ui").mkdir()
    (out / "ui/btn.tsx").write_text("export const Btn = () => null;\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: touch 1 parcel")

    t1 = _bundle(out, "--base", "main").stdout
    assert "Parcels touched (1): ui." in t1
    assert "PARCEL SPLIT ADVISORY" not in t1

    (out / "api").mkdir()
    (out / "api/routes.py").write_text("def route(): return 1\n")
    (out / "jobs").mkdir()
    (out / "jobs/sync.py").write_text("def sync(): return 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: touch 3 parcels")

    t3 = _bundle(out, "--base", "main").stdout
    assert "Parcels touched (3): api, jobs, ui." in t3
    assert "**PARCEL SPLIT ADVISORY:**" in t3


def test_v2109_bundle_shows_ui_hygiene_and_blast_radius_when_configured_only(render, tmp_path):
    """v2.109 T2: make_review_bundle surfaces consumer blast-radius and UI hygiene when
    `docs/process/ui-hygiene.local.json` exists (preserving the D8 hint) and emits nothing
    when the config is absent."""
    import json
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    # Without ui-hygiene.local.json: zero UI hygiene text in bundle
    t0 = _bundle(out, "--base", "main").stdout
    assert "UI hygiene & shared-component blast radius" not in t0

    # Configure ui-hygiene.local.json + shared primitive + consumer on main, then edit primitive on feat
    _git(out, "checkout", "-q", "main")
    cfg = out / "docs/process/ui-hygiene.local.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({
        "token_owners": ["src/styles/tokens.css"],
        "component_dirs": ["src/components/ui/**"],
        "component_catalog": "docs/design/components.md",
    }), encoding="utf-8")
    (out / "docs/design").mkdir(parents=True, exist_ok=True)
    (out / "docs/design/components.md").write_text("# Components\n- Button\n")
    (out / "src/components/ui").mkdir(parents=True, exist_ok=True)
    (out / "src/components/ui/Button.tsx").write_text("export const Button = () => <button />;\n")
    (out / "src/pages").mkdir(parents=True, exist_ok=True)
    (out / "src/pages/Login.tsx").write_text("import { Button } from '../components/ui/Button';\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "chore: ui hygiene baseline")
    _git(out, "checkout", "-q", "-B", "feat", "main")
    (out / "src/components/ui/Button.tsx").write_text("export const Button = () => <button>Go</button>;\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: update shared Button")

    t1 = _bundle(out, "--base", "main").stdout
    assert "no screenshots:" in t1  # DoD D8 hint preserved
    assert "UI hygiene & shared-component blast radius" in t1
    assert "Blast radius `src/components/ui/Button.tsx`: 1 consumer(s) — `src/pages/Login.tsx`" in t1


# --- v2.119 U (#498): the judged set, the fixture and the steward lines in the bundle ------

def _screens(text: str) -> set[tuple[str, str]]:
    return set(re.findall(r"`SCREEN (\S+) @([0-9a-f]{7}):", text))


def test_bundle_judged_set_equals_gate_set(render, tmp_path):
    from test_ui_evidence import ue

    out = _visual_repo(render, tmp_path)
    ev = out / ".process-work/reviews/panel"
    (ev / "after-new-375-light.png").write_bytes(b"\x89PNG brand new")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: a new screen")
    # main moves ahead and happens to carry the branch's AFTER bytes: against the fork
    # point the pair is still fresh, against main it would not be
    _git(out, "checkout", "-q", "main")
    (out / "copied.png").write_bytes(b"\x89PNG new")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "chore: main moves")
    _git(out, "checkout", "-q", "feat")
    t = _run(out, "--base", "main").stdout
    fork = _git(out, "merge-base", "main", "HEAD").stdout.strip()
    fresh = {sha for _m, sha, _p in ue.tree_entries(out, fork, None)}
    dirs = [f".process-work/reviews/{s}" for s in ue.plan_slugs(".process-work/plans/2026-09-07-panel.md")]
    dirs += [f".process-work/reviews/{s}" for s in ue.plan_slugs(".process-work/plans/2026-07-09-widget.md")]
    gate = {(p.rest, p.after_blob[:7]) for p in ue.judged_pairs(out, "HEAD", dirs, fresh, set())}
    assert gate and _screens(t) == gate, (t, gate)
    assert ("p-375-light", _blob_id(out, ".process-work/reviews/panel/after-p-375-light.png")[:7]) in gate


def test_bundle_prints_blob_ids_and_delta_none(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    t = _run(out, "--base", "main").stdout
    same = _blob_id(out, ".process-work/reviews/panel/after-same-375-light.png")
    assert f"`DELTA same-375-light @{same[:7]}: none`" in t
    assert "(pixels equal)" in t or "not measured" in t


def _ui_cfg(out: Path, fixture) -> None:
    cfg = {"areas": {"ui": ["app/ui/**"]}}
    if fixture is not None:
        cfg["ui_fixture"] = fixture
    (out / "docs/process").mkdir(parents=True, exist_ok=True)
    (out / "docs/process/testing.local.json").write_text(json.dumps(cfg))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "cfg")


def test_bundle_fixture_none_gives_no_instruction(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    _ui_cfg(out, "none — a settings page without lists")
    t = _run(out, "--base", "main").stdout
    assert "stress fixture: none — a settings page without lists" in t
    assert "say in `UX volume`" not in t and "as `issue`" not in t


def test_bundle_shows_manifest_problem(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    _ui_cfg(out, {"generator": ["python3", "tools/gen.py"], "min_longest": 48})
    t = _run(out, "--base", "main").stdout
    assert "no `ui-fixture.json`" in t and "the D8 gate blocks this pair" in t
    (out / ".process-work/reviews/panel/ui-fixture.json").write_text(json.dumps(
        {"synthetic": True, "entries": 30, "longest": 60, "empty": False}))
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "fixture")
    t = _run(out, "--base", "main").stdout
    assert "30 entries, longest name 60 characters, empty state seeded: no" in t
    assert "an `…-empty` pair is missing" in t


def test_bundle_undeclared_fixture_asks_about_volume(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    t = _run(out, "--base", "main").stdout
    assert "no stress fixture declared: say in `UX volume` whether this render shows real lengths" in t


def test_bundle_lists_covering_steward_lines(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    ids = [_blob_id(out, f".process-work/reviews/panel/after-{r}-375-light.png")[:7] for r in ("p", "same")]
    line = (f"DECISION 2026-12-02 steward: usability-limited work=panel after={','.join(ids)} — "
            f"the owner accepts the narrow column for now")
    plan = out / ".process-work/plans/2026-09-07-panel.md"
    plan.write_text(plan.read_text() + "\n" + line + "\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "plan: steward decision")
    t = _run(out, "--base", "main").stdout
    assert "Steward decisions that cover the current AFTERs" in t and line in t


def test_bundle_without_base_says_so(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    t = _run(out, "--base", "no-such-ref", "--plan", "panel").stdout
    assert "no base ref: the screenshots that owe a usability verdict cannot be listed" in t
    assert "`SCREEN p-375-light @" not in t  # the checklist text names the grammar; no per-pair prompt


def test_bundle_warns_after_older_than_last_ui_commit(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    _ui_cfg(out, None)
    (out / "app/ui").mkdir(parents=True, exist_ok=True)
    (out / "app/ui/panel.tsx").write_text("changed after the screenshots\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: panel tweak")
    t = _run(out, "--base", "main").stdout
    assert "WARNING: `.process-work/reviews/panel/after-p-375-light.png` was last rendered before" in t



@pytest.mark.parametrize("kind", ["planless", "plan", "design"])
def test_judging_block_golden_unchanged(render, tmp_path, kind):
    """To regenerate, run block() with git show 411c942a:template/scripts/process/make_review_bundle.py
    in the rendered fixture, and write its normalized judging section to the golden file.
    """
    out = _visual_repo(render, tmp_path)
    plans = out / ".process-work/plans"
    (plans / "2026-07-09-widget.md").unlink()
    panel = plans / "2026-09-07-panel.md"
    if kind == "planless":
        panel.unlink()
        (out / ".process-work/reviews/panel").rename(out / ".process-work/reviews/feat")
    else:
        panel.write_text(panel.read_text() + "issue: #12\n")
        if kind == "design":
            (plans / "design-panel.md").write_text("# Design\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "test: select golden fixture")

    def block(*args):
        r = _run(out, "--base", "main", "--skip-preflight", *args)
        assert r.returncode == 0, r.stderr
        body = r.stdout[r.stdout.index("USABILITY —"):r.stdout.index("\nImages added/modified/deleted")] + "\n"
        return re.sub(r"(SCREEN|DELTA) (\S+) @[0-9a-f]{7}", r"\1 \2 <after:\2>", body)

    fixture = Path(__file__).parent / "fixtures" / "bundle_judging" / f"{kind}.txt"
    assert block() == fixture.read_text()
    if kind != "planless":
        assert block("--work", "12") == fixture.read_text()


def _two_visual_plans(render, tmp_path, *, shared_issue=False, same_slug=False):
    out = _visual_repo(render, tmp_path)
    plans = out / ".process-work/plans"
    panel = plans / "2026-09-07-panel.md"
    panel.write_text(panel.read_text() + "issue: #9\n" if shared_issue else panel.read_text() + "issue: #12\n")
    if same_slug:
        (plans / "2026-07-09-widget.md").rename(plans / "2026-07-09-panel.md")
        dirs = (out / ".process-work/reviews")
        (dirs / "panel").rename(dirs / "2026-09-07-panel")
        other = dirs / "2026-07-09-panel"
    else:
        other = out / ".process-work/reviews/widget"
    other.mkdir()
    (other / "after-widget-375-light.png").write_bytes(b"new widget screen")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: two UI works")
    return out


def test_work_narrows_judging_block_to_its_plan(render, tmp_path):
    out = _two_visual_plans(render, tmp_path)
    r = _run(out, "--base", "main", "--work", "9", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert {rest for rest, _ in _screens(r.stdout)} == {"widget-375-light"}
    assert "This review is for work `9`" in r.stdout
    assert "Build the widget." in r.stdout and "2026-09-07-panel" in r.stdout


def test_two_plans_grouped(render, tmp_path):
    out = _two_visual_plans(render, tmp_path)
    body = _run(out, "--base", "main", "--skip-preflight").stdout
    assert "a review report speaks for one work" in body
    sections = re.split(r"work `(?:9|12)` \(plan ", body.split("USABILITY —")[1])
    assert len(sections) == 3
    assert {frozenset(rest for rest, _ in _screens(s)) for s in sections[1:]} == {
        frozenset({"p-375-light", "same-375-light"}), frozenset({"widget-375-light"})}


@pytest.mark.parametrize("kind", ["design-doc", "symlink"])
def test_grouped_work_keys_ignore_nonplans(render, tmp_path, kind):
    out = _two_visual_plans(render, tmp_path)
    if kind == "design-doc":
        (out / _PLANS / "design-widget.md").write_text("# Design\n\ntier: 2\nissue: #9\n")
    else:
        # A symlink blob can contain a valid issue header; its mode still excludes it.
        (out / _PLANS / "2026-07-10-link.md").symlink_to("issue: #9")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: add a non-plan record")
    r = _run(out, "--base", "main", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    block = r.stdout.split("USABILITY —", 1)[1]
    if kind == "design-doc":
        assert re.search(r"work `widget` \(plan 2026-07-09-widget.md; report header `round: [^`]+`\):", block)
    else:
        assert "attest resolves no single plan for it" in block
    assert "--work <full stem>" not in block


def test_grouped_fallback_round_escapes_work(render, tmp_path, monkeypatch):
    out = _two_visual_plans(render, tmp_path)
    mod = _module(out)
    plans = sorted((out / _PLANS).glob("*.md"))
    monkeypatch.setattr(mod, "_group_work", lambda *_: ("work\nbreak", ""))
    monkeypatch.setattr(mod, "_review_round", lambda *_: (None, None))
    lines = mod._judging_block(out, "main", plans, True)
    assert any("round: see attest.py --dry-run --work work\\nbreak`" in line for line in lines), lines
    assert all("work\nbreak" not in line for line in lines)


@pytest.mark.parametrize("work", ["missing", "9"])
def test_work_ambiguous_or_missing_names_it_and_groups(render, tmp_path, work):
    out = _two_visual_plans(render, tmp_path, shared_issue=True)
    r = _run(out, "--base", "main", "--work", work, "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert f"--work {work}:" in r.stdout and "--work <full stem>" in r.stdout
    assert len(_screens(r.stdout)) == 3


def test_group_id_falls_back_to_stem(render, tmp_path):
    out = _two_visual_plans(render, tmp_path, same_slug=True)
    r = _run(out, "--base", "main", "--work", "2026-09-07-panel", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert "ambiguous" in r.stdout and "--work <full stem>" in r.stdout
    for stem in ("2026-09-07-panel", "2026-07-09-panel"):
        assert f"work `{stem}` (plan " in r.stdout
    assert len(_screens(r.stdout)) == 3


def test_work_with_plan_review_is_usage_error(render, tmp_path):
    out = _visual_repo(render, tmp_path)
    r = _run(out, "--work", "9", "--plan-review")
    assert r.returncode == 2 and "--work requires a code review" in r.stderr


@pytest.mark.parametrize("work", [None, "", "-h", "--help", "-o", "--skip-preflight", "--plan-review",
                                  "--strict-records"])
def test_invalid_work_option_is_refused_before_global_flags(render, tmp_path, work):
    out = _visual_repo(render, tmp_path)
    bundle = tmp_path / "bundle.md"
    bundle.write_text("stale bundle")
    r = _run(out, "-o", str(bundle), "--work", *([] if work is None else [work]))
    assert r.returncode == 2 and "--work needs" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert not bundle.exists()


@pytest.mark.parametrize("duplicate", [["-h"], [""], [], ["beta"]])
def test_duplicate_work_option_is_refused_before_help(render, tmp_path, duplicate):
    out = _visual_repo(render, tmp_path)
    bundle = tmp_path / "bundle.md"
    partial = tmp_path / "bundle.md.partial"
    bundle.write_text("stale bundle")
    partial.write_text("stale partial bundle")
    # Keep the second work flag last to exercise a genuinely missing value.
    help_args = [] if duplicate == ["-h"] else ["--help"]
    r = _run(out, "-o", str(bundle), *help_args, "--work", "alpha", "--work", *duplicate)
    assert r.returncode == 2 and "--work" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert not bundle.exists() and not partial.exists()


def test_phased_delta_ignores_untouched_archive(render, tmp_path):
    out = _two_visual_plans(render, tmp_path)
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "checkout", "-q", "main")
    archive = out / _PLANS / "archive/2026-01-01-widget-phase1.md"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text("# Old phase\n\ntier: 2\nissue: #9\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: archive phase one")
    _git(out, "checkout", "-qb", "phased")
    assert _git(out, "cherry-pick", f"main~1..{tip}").returncode == 0
    report = out / ".process-work/reviews/9-r1.md"
    report.write_text("review: 9\nwork: 9\nround: 1\n\nFINDING phase two needs a fix\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "review: phase two")
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-qam", "fix: widget changed")
    r = _run(out, "--base", "main", "--skip-preflight", "--work", "9", "--since", r1)
    assert r.returncode == 0, r.stderr
    assert "FINDING phase two needs a fix" in _findings(r.stdout)
    assert {rest for rest, _ in _screens(r.stdout)} == {"widget-375-light"}

    archived_screen = out / ".process-work/reviews/widget-phase1/after-old-375-light.png"
    archived_screen.parent.mkdir()
    archived_screen.write_bytes(b"fresh screenshot for an explicitly selected archived plan")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "test: review the archived work explicitly")
    grouped = _run(out, "--base", "main", "--skip-preflight", "--plan", "widget")
    assert grouped.returncode == 0, grouped.stderr
    block = grouped.stdout.split("USABILITY —", 1)[1]
    assert "work `widget-phase1` (plan 2026-01-01-widget-phase1.md;" in block
    assert "work `9` (plan 2026-07-09-widget.md;" in block


def test_carried_plan_delta_excludes_shared_issue_sibling(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _git(out, "checkout", "-q", "main")
    plans = out / _PLANS
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-07-09-carried.md").write_text("# Carried\n\ntier: 2\nissue: #99\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: carried plan on main")
    _git(out, "checkout", "-qb", "feature-from-main")
    (plans / "2026-07-10-carried-sibling.md").write_text("# Sibling\n\ntier: 2\nissue: #99\n")
    reports = out / ".process-work/reviews"
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "carried-r1.md").write_text("review: carried\nwork: carried\nround: 1\n\nFINDING own prior finding\n")
    (reports / "carried-sibling-r1.md").write_text("round: 1\n\nFINDING sibling prior finding\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "review: findings for both phases")
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "change.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "fix: change carried work")
    r = _run(out, "--base", "main", "--skip-preflight", "--work", "carried", "--since", r1)
    assert r.returncode == 0, r.stderr
    assert "own prior finding" in _findings(r.stdout) and "sibling prior finding" not in _findings(r.stdout)


def test_one_issue_two_works_since_and_strict(render, tmp_path):
    out = _two_visual_plans(render, tmp_path, shared_issue=True)
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    plan.write_text(plan.read_text().replace("tier: 2", "tier: 3") +
                    "\nREFUTE work=widget round=1: examined the whole change\n")
    _git(out, "branch", "-m", "9-panel")
    reports = out / ".process-work/reviews"
    for work in ("widget", "panel"):
        (reports / f"{work}-r1.md").write_text(f"review: {work}\nwork: {work}\nround: 1\n\n"
                                               f"FINDING {work} asked for this change\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "review: both phases")
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / ".process-work/journal/review.md").write_text(_block("widget", 1))
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "fix: widget changed")
    by_work = {}
    for work in ("panel", "widget"):
        by_work[work] = _run(out, "--base", "main", "--skip-preflight", "--work", work)
        assert by_work[work].returncode == 0, by_work[work].stderr
    assert _round_note(by_work["widget"].stdout) == "2"
    assert _round_note(by_work["panel"].stdout) == "1"
    assert "work `widget` (plan 2026-07-09-widget.md; report header `round: 2`)" in by_work["panel"].stdout
    assert "work `panel` (plan 2026-09-07-panel.md; report header `round: 1`)" in by_work["panel"].stdout
    args = ("--base", "main", "--skip-preflight", "--since", r1, "--strict-records")
    panel = _run(out, *args, "--work", "panel")
    assert panel.returncode == 0, panel.stderr
    assert "panel asked" in _findings(panel.stdout) and "widget asked" not in _findings(panel.stdout)
    widget = _run(out, *args, "--work", "widget")
    assert widget.returncode == 1 and "missing fix-round" in widget.stderr
    (out / ".process-work/journal/review.md").write_text("".join(_block("widget", n) for n in (1, 2, 3)))
    for work in ("panel", "widget"):
        r = _run(out, "--base", "main", "--skip-preflight", "--work", work)
        assert r.returncode == 0, r.stderr
        assert ("**ROUND-CAP WARNING:**" in r.stdout) == (work == "widget")



def test_resolved_plan_absent_from_diff_is_bundled(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    _git(out, "checkout", "-q", "main")
    plan = out / ".process-work/plans/2026-07-09-carried.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("# Carried\n\ntier: 3\nissue: #99\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: carried plan on main")
    _git(out, "checkout", "-qb", "feature-from-main")
    (out / "change.py").write_text("x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: change with no issue claim")
    normal = _run(out, "--base", "main", "--skip-preflight")
    scoped = _run(out, "--base", "main", "--skip-preflight", "--work", "carried")
    assert scoped.returncode == normal.returncode == 0, scoped.stderr
    assert "# Carried" not in _plans_section(normal.stdout)
    assert "# Carried" in _plans_section(scoped.stdout)
    assert "plans included: .process-work/plans/2026-07-09-carried.md" in scoped.stderr
    assert "Tier 3" in scoped.stdout


def test_shared_dir_pair_in_both_groups(render, tmp_path):
    out = _two_visual_plans(render, tmp_path, same_slug=True)
    shared = out / ".process-work/reviews/panel"
    shared.mkdir()
    (shared / "after-shared-375-light.png").write_bytes(b"shared plan evidence")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "test: add shared screenshot directory")
    r = _run(out, "--base", "main", "--skip-preflight")
    assert r.returncode == 0, r.stderr
    assert len(re.findall(r"`SCREEN shared-375-light @", r.stdout)) == 2


def test_bound_pair_check_includes_stem_dir_and_excludes_inherited_after(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    reviews = out / ".process-work/reviews"
    _git(out, "checkout", "-q", "main")
    inherited = reviews / "widget" / "after-inherited-375-light.png"
    inherited.parent.mkdir(parents=True)
    inherited.write_bytes(b"screen already on main")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "docs: inherited screen")
    _git(out, "checkout", "-qb", "fresh-work")
    _git(out, "cherry-pick", "feat")
    stem = reviews / "2026-07-09-widget"
    stem.mkdir()
    fresh = stem / "after-fresh-375-light.png"
    fresh.write_bytes(b"new screen in stem directory")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "feat: render fresh screen")
    bundle = reviews / "widget.bundle.md"
    r = _run(out, "--base", "main", "--work", "widget", "--skip-preflight", "-o", str(bundle))
    assert r.returncode == 0, r.stderr
    plan = (Path(__file__).parents[1] / "docs/analysis/2026-12-04-v2.121-review.md").read_text()
    recipe = plan.split("uv run python - \"$bundle\" \"$plan\" <<'PY'\n", 1)[1].split("\nPY", 1)[0]
    checked = subprocess.run([sys.executable, "-", str(bundle), ".process-work/plans/2026-07-09-widget.md"],
                             cwd=out, input=recipe, capture_output=True, text=True)
    assert checked.returncode == 0, checked.stderr
    assert "fresh-375-light" in checked.stdout and "inherited-375-light" not in checked.stdout


def test_dated_collision_does_not_take_a_siblings_findings(render, tmp_path):
    out = _two_visual_plans(render, tmp_path, same_slug=True)
    reports = out / ".process-work/reviews"
    for work, rnd in (("2026-07-09-panel", 1), ("2026-09-07-panel", 2)):
        (reports / f"{work}-r{rnd}.md").write_text(f"review: {work}\nwork: {work}\nround: {rnd}\n\n"
                                                  f"FINDING from {work}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "review: report identities collide")
    r1 = _git(out, "rev-parse", "HEAD").stdout.strip()
    (out / "widget.py").write_text("def widget():\n    return 43\n")
    _git(out, "commit", "-qam", "fix: one phase")
    result = _run(out, "--base", "main", "--skip-preflight", "--since", r1,
                  "--work", "2026-07-09-panel", "--strict-records")
    assert result.returncode == 0, result.stderr
    assert "FINDING from" not in _findings(result.stdout)
    assert "--work <full stem>" in result.stdout


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("veto", [False, True])
def test_bundle_shows_live_acceptance_instead_of_usability_block(render, tmp_path, mixed, veto):
    from test_ui_evidence import LIVE_PLAN, PLAN, UI_BLOCK, _commit, _enable_live, _live_accept, _pair, _tier2, project

    # Use the same rendered project and fork policy as the gate tests.
    out = project.__wrapped__(render, tmp_path)
    _enable_live(out)
    files = _tier2(out, _pair("btn", rest="btn-375-light"), report=False)
    if mixed:
        rel = LIVE_PLAN.replace("btn", "second")
        _tier2(out, _pair("second", rest="second-375-light"), slug="second", report=False,
               **{rel: PLAN.format(tier=2, body=UI_BLOCK).replace("#1", "#2")})
    commit, record = _live_accept(out, files=files)
    if veto:
        _commit(out, "docs: record a usability veto", **{
            ".process-work/reviews/btn-r1.md": "work: btn\nround: 1\nUsability: not usable — confirmed defect\n",
        })
    from _helpers import load_script

    mod = load_script(out / "scripts/process/make_review_bundle.py")
    plans = sorted((out / ".process-work/plans").glob("*.md"))
    result = "\n".join(mod._judging_block(out, "origin/main", plans, True))
    assert record in result and commit in result, result
    assert "`work: btn`" in result and "omit `phase: plan`" in result, result
    assert ("SCREEN btn-375-light" in result) == veto, result
    if veto:
        assert "full usable block" in result and "lift the veto" in result, result
    if mixed:
        assert "work `btn` (plan" in result, result
        assert "SCREEN second-375-light" in result, result
    elif not veto:
        assert result.startswith("Live acceptance for ") and "USABILITY —" not in result, result


def test_plan_bundle_warns_only_after_a_committed_qualifying_cap(render, tmp_path):
    """AC-7: the bundle's warning follows the same committed cap as the gates."""
    from test_dispatch import _commit_cap_round, _planned_branch

    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _planned_branch(out, 3, plan_pass=False)
    _commit_cap_round(out, 1, "#7-plan")
    assert "plan review capped — build" not in _bundle(out, "--base", "main", "--plan-review").stdout
    _commit_cap_round(out, 2, "7-plan")
    assert "plan review capped — build" in _bundle(out, "--base", "main", "--plan-review").stdout
    assert "plan review capped — build" not in _bundle(out, "--base", "main").stdout
    with (out / ".process-work/journal/cap.md").open("a") as stream:
        stream.write("REVIEW malformed\n")
    _git(out, "commit", "-qam", "damage the cap journal")
    assert "plan review capped — build" not in _bundle(out, "--base", "main", "--plan-review").stdout


def test_bundle_block_rule_matches_the_rendered_scale_and_tags_residuals(render, tmp_path):
    """AC-1/8–10: render the exact scale and the optional tag guidance in the brief."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    # the scale has one source, docs/process/rules/review-judgment.md (structural rebuild T1)
    canon = (out / "docs/process/rules/review-judgment.md").read_text().split("\n", 1)[1]
    rule = " ".join(canon.split())
    body = _bundle(out, "--base", "main").stdout
    assert rule in " ".join(body.split())
    assert "(rules/review-judgment.md)" in (out / "docs/process/verification-independence.md").read_text()
    assert all(token in body for token in ("[production]", "[data]", "[security]", "risks.md", "DoD-deviation:"))


def test_bundle_teaches_form_writer_with_literal_plan_phase_and_round(render, tmp_path):
    """AC-13. A dirty plan supplies no advice about which criteria to omit."""
    from test_form import sealed

    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    plan = next((out / ".process-work/plans").glob("*.md"))
    plan.write_text(plan.read_text() + "\nBare AC-99.\n\n" + sealed())
    text = _bundle(out, "--base", "main", "--plan", "widget", "--plan-review").stdout
    grammar = text.split("## Required output grammar", 1)[1]
    command = next(line for line in grammar.splitlines() if "form.py report new" in line)
    assert "--work 2026-07-09-widget" in command and "--plan-review --round 1" in command
    assert "AC-99" not in grammar
    code = _bundle(out, "--base", "main", "--plan", "widget.md").stdout
    assert "form.py evidence add" in code and "form.py report verdict" in code
    assert "--work 2026-07-09-widget" in code and "--work widget.md" not in code


def test_form_plan_instructions_preserve_the_decisions_example(render, tmp_path):
    """AC-13. The criteria instructions are visible and the example stays quoted."""
    from _helpers import load_script

    out = render(tmp_path, {"project_name": "d", "modules": {}})
    markdown = load_script(out / "scripts/process/markdown_read.py")
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert markdown.ambiguity_problem(text) is None
    shown = [line for _, line in markdown.visible_lines(text)]
    assert "### Writing acceptance criteria" in shown
    assert not any(line.startswith("- DECISION 2026-09-10") for line in shown)


@pytest.mark.parametrize("harness", ["claude", "antigravity"])
def test_form_review_instructions_keep_prose_above_acceptance_and_keep_delta_route(render, tmp_path, harness):
    """AC-13. Both review entry points place Merge danger in the report body."""
    out = render(tmp_path, {"project_name": "d", "harnesses": {harness: True}, "modules": {}})
    rel = {"claude": ".claude/commands/review.md", "antigravity": ".agents/skills/review/SKILL.md"}[harness]
    text = (out / rel).read_text()
    line = next(line for line in text.splitlines() if "**Merge danger**" in line)
    assert "above `## Acceptance`" in line
    assert "Tier 2 post-pass delta" in text and "P..H" in text


@pytest.mark.parametrize("plan_review", [True, False])
def test_bundle_prints_probe_after_verdict(render, tmp_path, plan_review):
    """AC-4. The preview and commit use the same pinned bundle, phase and report."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    phase = ("--plan-review",) if plan_review else ()
    text = _bundle(out, "--base", "main", "--plan", "widget", *phase).stdout
    grammar = text.split("## Required output grammar", 1)[1]
    commands = [line.strip() for line in grammar.splitlines()
                if line.strip().startswith("python scripts/process/attest.py")]
    preview, commit = commands
    assert grammar.index("form.py report verdict") < grammar.index(preview) < grammar.index(commit)
    assert preview.removesuffix(" --dry-run") == commit.removesuffix(" --commit")
    assert '--bundle "<this file>"' in preview and '--with "<report>"' in preview
    assert ("--plan-review" in preview) == plan_review
    assert "do NOT type `base=… head=…` yourself" in grammar
    if not plan_review:
        assert grammar.index("form.py evidence set") < grammar.index("form.py report verdict")


@pytest.mark.parametrize(("marker", "armed"), [(False, False), (False, True), (True, False), (True, True)])
def test_unmarked_plan_bundle_continues_worktree_untouched(render, tmp_path, marker, armed):
    """Only marked plans are refused, only when armed. Always surface the diagnostic."""
    out = render(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    _seed_repo(out)
    plan = out / ".process-work/plans/2026-07-09-widget.md"
    if marker:
        plan.write_text(plan.read_text() + "\n<!-- form:plan v1 required -->\n")
    if armed:
        restored = subprocess.run([sys.executable, "scripts/process/gate_modes.py",
                                   "restore", "form-strict", "--reason", "pilot"],
                                  cwd=out, capture_output=True, text=True)
        assert restored.returncode == 0, restored.stderr
    original = plan.read_bytes()
    status = _git(out, "status", "--porcelain").stdout
    result = subprocess.run([sys.executable, "-S", "scripts/process/make_review_bundle.py",
                             "--base", "main", "--plan", "widget", "--plan-review"],
                            cwd=out, capture_output=True, text=True)
    assert result.returncode == (2 if marker and armed else 0), result.stderr
    assert "form.section-missing" in result.stderr and "fix:" in result.stderr
    assert plan.read_bytes() == original and _git(out, "status", "--porcelain").stdout == status
    [row] = [row for path in (out / ".git").glob("observations-*.jsonl")
             for line in path.read_text().splitlines()
             if (row := json.loads(line))["outcome"] != "observed"]
    assert row["entry"] == "bundle" and row["eligible"] is marker
    assert row["work"] == "widget-plan" and row["head"] == _git(out, "rev-parse", "HEAD").stdout.strip()
    assert row["mode"] == ("armed" if armed else "shadow")
    assert row["outcome"] == ("refused" if marker and armed else "would-refuse")


def test_armed_plan_bundle_checks_example_provenance_and_observes_reality(render, tmp_path):
    from test_form import OWNER_EXAMPLES, ok, risky_form

    out = render(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    _seed_repo(out)
    rel = ".process-work/plans/2026-07-09-widget.md"
    plan = out / rel
    raw = risky_form()
    plan.write_text(raw.replace(OWNER_EXAMPLES, ""))
    arm = subprocess.run([sys.executable, "scripts/process/gate_modes.py", "restore",
                          "form-strict", "--reason", "pilot"], cwd=out, capture_output=True, text=True)
    assert arm.returncode == 0, arm.stderr

    def bundle():
        return subprocess.run([sys.executable, "-S", "scripts/process/make_review_bundle.py",
                               "--base", "main", "--plan", "widget", "--plan-review"],
                              cwd=out, capture_output=True, text=True)

    invalid = bundle()
    assert invalid.returncode == 2 and invalid.stderr.count("form.owner-examples") == 1
    assert "form.section-missing" not in invalid.stderr
    plan.write_text(raw)
    unmapped = bundle()
    assert unmapped.returncode == 2 and unmapped.stderr.count("form.ex-unmapped") == 2
    for n in (1, 2):
        ok(out, "ac", "meta", rel, f"AC-{n}", "--source", f"EX-{n}")
    valid = bundle()
    assert valid.returncode == 0, valid.stderr
    rows = [json.loads(line) for path in (out / ".git").glob("observations-*.jsonl")
            for line in path.read_text().splitlines()]
    advisory = [row for row in rows if row["rules"] == ["form.reality-unset"]]
    assert advisory and all(row["kind"] == "form" and row["entry"] == "bundle"
                            and row["outcome"] == "observed" for row in advisory)


def test_surfaces_keeps_the_previous_releases_after_question(render, tmp_path):
    """Owner decision "Supervised input = previous release": the shared checklist is the previous
    release's text, so Surfaces asks whether the AFTER picture matches the intent (void pairs
    named) and carries no three-dimension rewrite; the judgment rule rides the same bundle."""
    out = _visual_repo(render, tmp_path)
    t = _run(out, "--skip-preflight", "--base", "main").stdout
    s = " ".join(_surfaces(t).split())
    assert "Does the **AFTER picture match the intent**?" in s
    assert "a pair whose images are byte-identical under different names is evidence of nothing" in s
    assert "Judge three dimensions" not in s and "**Design quality:**" not in s
    assert "missed core goal" in " ".join(t.split())


def test_t6_the_d9_veto_and_its_six_keys_stay_unchanged(render, tmp_path):
    """T6: design quality adds no key and no grammar line; the usability veto is untouched."""
    out = _visual_repo(render, tmp_path)
    s = " ".join(_surfaces(_run(out, "--skip-preflight", "--base", "main").stdout).split())
    source = (out / "scripts/process/ui_evidence.py").read_text(encoding="utf-8")
    keys = re.search(r"^UX_KEYS = \(([^)]*)\)", source, re.M).group(1)
    assert re.findall(r"`UX (\w+):`", s) == re.findall(r'"(\w+)"', keys)
    assert "**`limited` and `not usable` block:**" in s
    assert "Any `Usability:` line other than `usable — <reason>` still blocks" in s
    assert "Only a steward's dated `usability-limited` decision lets `limited` pass." in s
    assert "Design quality:" not in "".join(re.findall(r"`[^`]*`", s))


def test_t5_a_committed_refuter_report_waits_for_ratings_not_a_warning(render, tmp_path):
    """AC-10: the refuter reports without severity, so its record is written only once the
    reviewer rates — a committed refuter report is a refute that ran: the bundle asks for the
    ratings instead of warning that no refute ran."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _seed_repo(out)
    (out / "scripts/process/new_gate.py").write_text("x = 1\n")
    report = ".process-work/reviews/9-refute-r1.md"
    (out / report).parent.mkdir(parents=True, exist_ok=True)
    (out / report).write_text("SCENARIO 1 OWNER: CONFIRMED — two readers\nPATTERN: no common cause\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: a new gate, refuted")
    r = _run(out, "--base", "main")
    assert r.returncode == 0, r.stderr
    assert "REFUTE WARNING" not in r.stdout
    assert f"**REFUTE TO RATE:** `{report}`" in r.stdout
    # a file of that name that is no refuter report (a usability block, an empty file) is no refute
    (out / report).write_text("review: widget\nround: 1\n")
    _git(out, "commit", "-qam", "not a refuter report")
    r = _run(out, "--base", "main")
    assert "REFUTE TO RATE" not in r.stdout and "REFUTE WARNING" in r.stdout


# --- U8 at review admission: the plan-quality sections, shadow vs armed (AC-16–AC-18) ---------

QUALITY_PLAN = ("# Plan\n\ntier: 2\nissue: #9\n\n## Acceptance criteria\n\n"
                "- AC-1: When the widget renders, it shall show 42. [no-base: ]\n"
                "- AC-1: `tests/test_widget.py::test_widget`\n\n"
                "## Consumers\n\n```consumers\nremove widget\n```\n")


def _quality_repo(out: Path, *, armed: bool) -> None:
    _seed_repo(out)
    _git(out, "checkout", "-q", "main", check=True)
    (out / "util.py").write_text("def helper():\n    return 1\n")
    (out / "docs/process/plan-structure.local.json").write_text(json.dumps({"plan_quality": {"ac_base": armed}}))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "util and checks", check=True)
    _git(out, "checkout", "-q", "feat", check=True)
    _git(out, "rebase", "-q", "main", check=True)
    _git(out, "mv", "util.py", "helpers.py", check=True)
    (out / ".process-work/plans/2026-07-09-widget.md").write_text(QUALITY_PLAN)
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "plan", check=True)


@pytest.mark.parametrize("armed", [False, True])
def test_u8_the_plan_review_bundle_shows_the_plan_quality_sections_and_holds_only_armed(render, tmp_path, armed):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _quality_repo(out, armed=armed)
    r = _run(out, "--base", "main", "--plan", "widget", "--plan-review", "--skip-preflight")
    if armed:  # no bundle: the held findings show on stderr
        assert r.returncode == 1 and not r.stdout and "blocked by an armed plan-quality check" in r.stderr, r
        assert "AC-BASE HOLD:" in r.stderr and "AC-1" in r.stderr.split("AC-BASE HOLD", 1)[1], r.stderr
        return
    text = r.stdout
    assert r.returncode == 0 and "**AC-BASE NOTE (shadow):**" in text, r.stderr
    assert "AC-1" in text.split("AC-BASE", 1)[1][:600]
    assert "**CONSUMERS**" in text and "remove widget:" in text, text[:3000]
    assert "advisory: renamed util.py -> helpers.py — not declared" in text, text[:3000]


def _measure_repo(out: Path, tmp_path: Path, *, armed: bool) -> dict:
    """A code-review branch whose plan names one runnable criterion; the env breaks
    `tempfile.mkdtemp` in the bundle's process, so a measure that runs says so."""
    _seed_repo(out)
    if armed:  # read at the integration ref
        _git(out, "checkout", "-q", "main", check=True)
        (out / "docs/process/plan-structure.local.json").write_text(json.dumps({"plan_quality": {"ac_base": True}}))
        _git(out, "add", "-A", check=True)
        _git(out, "commit", "-qm", "arm ac_base", check=True)
        _git(out, "checkout", "-q", "feat", check=True)
        _git(out, "rebase", "-q", "main", check=True)
    (out / ".process-work/plans/2026-07-09-widget.md").write_text(
        "# Plan\n\ntier: 2\nissue: #9\n\n## Acceptance criteria\n\n- AC-1: When x, y shall z.\n"
        "- AC-1: `tests/test_widget.py::test_widget`\n")
    write = out / "tests/test_widget.py"
    write.parent.mkdir(parents=True, exist_ok=True)
    write.write_text("import widget\n\n\ndef test_widget():\n    assert widget.widget() == 42\n")
    (out / "docs/process/testing.local.json").write_text(json.dumps({"stacks": {"py": {
        "paths": ["**"], "runner": [sys.executable, "-m", "pytest", "-q", "{paths}"], "full": None,
        "tests": ["tests/test_*.py"], "unmapped": "skip"}}}))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "criteria", check=True)
    inject = tmp_path / "inject"  # no temporary folder can be made in the bundle's process
    inject.mkdir()
    (inject / "sitecustomize.py").write_text(
        "import tempfile\n\n\ndef _none(*_a, **_k):\n    raise OSError('no temporary folder')\n\n\n"
        "tempfile.mkdtemp = _none\n")
    return {**os.environ, "PYTHONPATH": str(inject)}


def _spec_quality_repo(out: Path, spec_md: str) -> None:
    """Armed ac_base at main; the work planned the Spec Kit way, its criteria in spec.md
    only; the named test already passes at the base."""
    init_repo(out)
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text("def test_widget():\n    assert True\n")
    (out / "docs/process/plan-structure.local.json").write_text(json.dumps({"plan_quality": {"ac_base": True}}))
    (out / "docs/process/testing.local.json").write_text(json.dumps({"stacks": {"py": {
        "paths": ["**"], "runner": [sys.executable, "-m", "pytest", "-q", "{paths}"], "full": None,
        "tests": ["tests/test_*.py"], "unmapped": "skip"}}}))
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-qm", "arm ac_base", check=True)
    _git(out, "checkout", "-qb", "feat", check=True)
    spec = out / "specs/001-widget"
    spec.mkdir(parents=True)
    (spec / "plan.md").write_text("# Plan\n\ntier: 2\nissue: #9\n\nBuild the widget.\n")
    (spec / "spec.md").write_text(spec_md)
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-qm", "feat: widget", check=True)


@pytest.mark.parametrize("plan_review", [False, True])
def test_r3_an_armed_spec_kit_criterion_in_spec_md_is_measured_and_none_at_all_holds(render, tmp_path, plan_review):
    """Code review r3, finding 4: the criteria of a Spec Kit plan include its spec.md; a
    spec criterion whose test passes at the base holds the armed code review, and an
    armed work item with no criterion in plan or spec holds at either admission."""
    out = render(tmp_path / "a", {"project_name": "d", "modules": {}})
    _spec_quality_repo(out, "# Spec\n\n## Acceptance criteria\n\n- AC-1: When x, y shall z.\n"
                            "- AC-1: `tests/test_widget.py::test_widget`\n")
    review = ["--plan-review"] if plan_review else []
    r = _run(out, "--base", "main", "--plan", "001-widget", "--skip-preflight", *review)
    if plan_review:  # declarations only: the spec's criterion counts, nothing holds
        assert r.returncode == 0 and "AC-BASE HOLD" not in r.stdout + r.stderr, r.stderr
    else:
        assert r.returncode == 1 and "AC-1: base-pass" in r.stderr, r.stderr
    bare = render(tmp_path / "b", {"project_name": "d", "modules": {}})
    _spec_quality_repo(bare, "# Spec\n\nNo criteria here.\n")
    r = _run(bare, "--base", "main", "--plan", "001-widget", "--skip-preflight", *review)
    assert r.returncode == 1 and "AC-BASE HOLD" in r.stderr and "no " in r.stderr.split("AC-BASE HOLD", 1)[1], r.stderr


def test_r1_an_armed_measure_that_fails_is_a_visible_unknown_not_an_abort(render, tmp_path):
    """Code review r1, finding 2: no temporary folder for the measure — the armed bundle
    names the outcome unknown and holds; it never aborts with an exception."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    env = _measure_repo(out, tmp_path, armed=True)
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--base", "main",
                        "--skip-preflight"], cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "AC-1: unknown — the measurement failed" in r.stderr, r.stderr


@pytest.mark.parametrize("supervised", [False, True])
def test_r2_with_all_flags_off_the_code_review_bundle_measures_nothing(render, tmp_path, supervised):
    """Code review r2, finding 1: in shadow the bundle reads the declarations only — the
    supervised code-review path included; no measure runs, so none can fail or time out."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    env = _measure_repo(out, tmp_path, armed=False)
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"), "--base", "main",
                        "--skip-preflight", *(["--supervised"] if supervised else [])],
                       cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert "measurement failed" not in r.stdout + r.stderr and "AC-BASE" not in r.stdout + r.stderr


def test_r2_the_plan_review_bundle_shows_the_plan_facts_verdict_and_its_signals(render, tmp_path):
    """Code review r2, finding 10: a plan without `Base:` is unchecked — said in the bundle."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _quality_repo(out, armed=False)
    text = _run(out, "--base", "main", "--plan", "widget", "--plan-review", "--skip-preflight").stdout
    assert "**PLAN-FACTS** (.process-work/plans/2026-07-09-widget.md): anchors unchecked" in text, text[:3000]
    assert "no `Base:` line with a commit in backticks" in text


@pytest.mark.parametrize("armed", [False, True])
def test_r1_the_supervised_bundle_runs_admission_and_keeps_its_bytes(render, tmp_path, armed):
    """Code review r1, finding 3: `--supervised` runs the same admission; an armed hold
    stops it, a note goes to stderr, the bundle text carries no new section."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _quality_repo(out, armed=armed)
    r = _run(out, "--base", "main", "--plan", "widget", "--plan-review", "--skip-preflight", "--supervised")
    if armed:
        assert r.returncode == 1 and not r.stdout and "AC-BASE HOLD:" in r.stderr, r
    else:
        assert r.returncode == 0 and "AC-BASE NOTE (shadow):" in r.stderr, r.stderr
        assert "AC-BASE" not in r.stdout and "CONSUMERS" not in r.stdout


# --- C6: armed, the grammar lines state the blocker field ---------------------------

def _blocker_field_repo(out: Path, armed: bool) -> None:
    init_repo(out)
    if armed:
        (out / "docs/process/model-policy.local.json").write_text(
            json.dumps({"review_evidence": {"blocker_red_field": True}}))
        _git(out, "add", "-A", check=True)
        _git(out, "commit", "-q", "-m", "chore: policy", check=True)
    _git(out, "checkout", "-q", "-b", "feat")
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-07-09-widget.md").write_text("# Plan\n\ntier: 2\nissue: #9\n\nBuild the widget.\n")
    (out / "widget.py").write_text("def widget():\n    return 42\n")
    _git(out, "add", "-A", check=True)
    _git(out, "commit", "-q", "-m", "feat: widget", check=True)


def test_armed_bundle_states_the_blocker_field(render, tmp_path):
    clause = "— no red test: <one sentence why none can>"
    for armed in (True, False):
        out = render(tmp_path / str(armed), {"project_name": "d", "modules": {}})
        _blocker_field_repo(out, armed)
        for args in ((), ("--supervised",), ("--plan", "widget", "--plan-review"),
                     ("--plan", "widget", "--plan-review", "--supervised")):
            r = _run(out, "--base", "main", "--skip-preflight", *args)
            assert r.returncode == 0, r.stderr
            grammar = r.stdout.split("## Required output grammar", 1)[1]
            assert (clause in grammar and "— red: <path>::<test>" in grammar) is armed, (armed, args)
