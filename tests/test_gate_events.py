"""v2.68 P1: every gate run is an observation, and `nodes` weighs a gate's
cost against its blocks without claiming more than the data shows
(docs/analysis/2026-10-12-closed-loop-plan.md, §5)."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
import pytest

from _helpers import git, load_script, write

_PASS = "import sys; sys.exit(0)\n"
_FAIL = "import sys; print('nope'); sys.exit(1)\n"
_FLIP = ("import pathlib, sys\n"
         "p = pathlib.Path('.git/flip-count'); n = int(p.read_text()) if p.exists() else 0\n"
         "p.write_text(str(n + 1)); sys.exit(n % 2)\n")


def _project(render, tmp_path: Path) -> Path:
    out = render(tmp_path / "p", {"project_name": "d", "modules": {"telemetry": True}})

    def git(*a):
        subprocess.run(["git", *a], cwd=out, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    for name, code in (("ok", _PASS), ("bad", _FAIL), ("flip", _FLIP)):
        (out / f"scripts/{name}_gate.py").write_text(code, encoding="utf-8")
    (out / "docs/process/gates.local.json").write_text(json.dumps({
        "ok": {"module": None, "command": ["scripts/ok_gate.py"]},
        "bad": {"module": None, "command": ["scripts/bad_gate.py"]},
        "flip": {"module": None, "command": ["scripts/flip_gate.py"]},
    }), encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    return out


def _run(out: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "PRE_COMMIT_TO_REF")}
    return subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py"), *args],
                          cwd=out, capture_output=True, text=True, env=env)


def _events(out: Path) -> list[dict]:
    return [json.loads(ln) for ln in (out / ".git/process-gate-events.jsonl").read_text().splitlines()]


def _kpis(out: Path):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("kpis_nodes_under_test", out / "scripts/process/process_kpis.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_each_gate_run_leaves_one_event_with_cost_outcome_and_input(render, tmp_path):
    out = _project(render, tmp_path)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True,
                          text=True, check=True).stdout.strip()
    r = _run(out)
    assert r.returncode == 1  # `bad` fails; the log changes no verdict
    ev = {e["gate"]: e for e in _events(out)}
    assert ev["ok"]["outcome"] == "pass" and ev["ok"]["rc"] == 0
    assert ev["bad"]["outcome"] == "fail" and ev["bad"]["rc"] == 1
    for e in ev.values():
        assert e["head"] == head and e["dirty"] is False and e["branch"] == "main"
        # ui-check and form-strict observe by template default.
        assert e["mode"] == ("shadow" if e["gate"] in ("ui-check", "form-strict") else "block")
        assert e["ci"] is False
        assert e["duration_s"] >= 0 and e["ts"].endswith("+00:00")
    # the runner goes on after a failing gate: the verdicts on one commit sit side by side
    assert {"kernel", "ok", "bad", "flip"} <= set(ev)
    _run(out, "--warn")
    assert {e["mode"] for e in _events(out) if e["gate"] == "ok"} == {"block", "warn"}


def test_a_dirty_tree_is_recorded_as_such(render, tmp_path):
    out = _project(render, tmp_path)
    (out / "scripts/ok_gate.py").write_text(_PASS + "# edited\n", encoding="utf-8")
    _run(out)
    assert {e["dirty"] for e in _events(out)} == {True}


def test_an_untracked_file_makes_the_tree_dirty_too(render, tmp_path):
    out = _project(render, tmp_path)
    (out / "stray.txt").write_text("a gate may scan this\n", encoding="utf-8")
    _run(out)
    assert {e["dirty"] for e in _events(out)} == {True}


def test_timeouts_and_missing_scripts_are_recorded_with_their_outcome(render, tmp_path):
    out = _project(render, tmp_path)
    (out / "scripts/slow_gate.py").write_text("import time; time.sleep(30)\n", encoding="utf-8")
    (out / "docs/process/gates.local.json").write_text(json.dumps({
        "slow": {"module": None, "command": ["scripts/slow_gate.py"]},
        "gone": {"module": None, "command": ["scripts/gone_gate.py"]},
    }), encoding="utf-8")
    runner = out / "scripts/process/gate_runner.py"
    code = ("import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('gr', {str(runner)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "m.GATE_TIMEOUT_S = 2\nsys.exit(m.main())\n")
    subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)
    ev = {e["gate"]: e for e in _events(out)}
    assert ev["slow"]["outcome"] == "timeout" and ev["slow"]["rc"] is None and ev["slow"]["duration_s"] >= 2
    assert ev["gone"]["outcome"] == "missing"


def test_an_unwritable_log_changes_no_verdict(render, tmp_path):
    out = _project(render, tmp_path)
    (out / ".git/process-gate-events.jsonl").mkdir()  # cannot be opened for append
    r = _run(out)
    assert r.returncode == 1 and "FAILED gates" in r.stdout and "bad" in r.stdout


def test_nodes_weighs_cost_against_blocks_and_keeps_inference_estimated(render, tmp_path):
    out = _project(render, tmp_path)
    _run(out)
    _run(out)  # same commit again: more runs, not more inputs
    (out / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=out, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "two"], cwd=out, check=True, capture_output=True)
    _run(out)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True,
                          text=True, check=True).stdout.strip()
    (out / ".process-work").mkdir(exist_ok=True)
    (out / ".process-work/gate-triage.jsonl").write_text(
        json.dumps({"gate": "bad", "commit": head, "category": "confirmed-defect",
                    "class": "contract", "fix": "abc123"}) + "\n"
        + json.dumps({"gate": "bad", "commit": "f00", "category": "unknown"}) + "\n"
        + json.dumps({"gate": "bad", "commit": "f01", "category": "probably-fine"}) + "\n"
        + "not json\n", encoding="utf-8")
    table = _kpis(out).nodes_table(out)
    nd = {n["gate"]: n for n in table["nodes"]}
    assert nd["bad"]["runs"] == 3 and nd["bad"]["inputs"]["value"] == 2
    assert nd["bad"]["blocks"] == {"runs": 3, "inputs": 2, "quality": "measured"}
    # `flip` failed beside `bad` on its commits: no sole block can be claimed for either there
    assert nd["bad"]["sole_blocks"] == {"value": 1, "quality": "estimated"}  # the second commit only
    assert nd["flip"]["flips"]["value"] == 1  # passed and failed on the first commit
    assert nd["ok"]["blocks"]["inputs"] == 0 and nd["ok"]["cost_s"]["quality"] == "measured"
    # f00 names no block of this window: it does not count
    assert nd["bad"]["triage"]["value"] == {"confirmed-defect": 1, "accepted-risk": 0,
                                            "infra-or-flake": 0, "unknown": 0}
    assert nd["bad"]["triage"]["of_blocked_inputs"] == 1
    assert nd["ok"]["triage"]["quality"] == "missing"
    assert len(table["triage_problems"]) == 2  # a bad category and a non-JSON line are named


def test_nodes_reads_the_rolled_over_log_matches_short_shas_and_skips_bad_rows(render, tmp_path):
    out = _project(render, tmp_path)
    _run(out)
    log = out / ".git/process-gate-events.jsonl"
    log.rename(out / ".git/process-gate-events.jsonl.1")  # as the rollover leaves it
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True,
                          text=True, check=True).stdout.strip()
    bad = {"ts": "2099-01-01T00:00:00+00:00", "gate": "bad", "outcome": "fail",
           "head": ["not", "a", "sha"], "duration_s": "slow", "dirty": False}
    log.write_text(json.dumps(bad) + "\n", encoding="utf-8")
    (out / ".process-work").mkdir(exist_ok=True)
    (out / ".process-work/gate-triage.jsonl").write_text(
        json.dumps({"gate": "bad", "commit": head[:8], "category": "infra-or-flake"}) + "\n", encoding="utf-8")
    nd = {n["gate"]: n for n in _kpis(out).nodes_table(out)["nodes"]}
    assert nd["bad"]["runs"] == 1 and nd["bad"]["blocks"]["inputs"] == 1  # the bad row is not a run
    assert nd["bad"]["triage"]["value"]["infra-or-flake"] == 1 and nd["bad"]["triage"]["of_blocked_inputs"] == 1


def test_sole_blocks_count_only_commits_no_other_gate_failed_on(render, tmp_path):
    out = _project(render, tmp_path)
    (out / "docs/process/gates.local.json").write_text(json.dumps({
        "ok": {"module": None, "command": ["scripts/ok_gate.py"]},
        "bad": {"module": None, "command": ["scripts/bad_gate.py"]},
    }), encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "two gates"], cwd=out, check=True, capture_output=True)
    _run(out)
    nd = {n["gate"]: n for n in _kpis(out).nodes_table(out)["nodes"]}
    assert nd["bad"]["sole_blocks"]["value"] == 1


def test_nodes_cli_prints_and_says_so_when_nothing_ran(render, tmp_path):
    out = _project(render, tmp_path)
    cli = [sys.executable, str(out / "scripts/process/process_kpis.py"), "nodes"]
    r = subprocess.run(cli, cwd=out, capture_output=True, text=True)
    assert r.returncode == 0 and "no gate run recorded yet" in r.stdout
    _run(out)
    r = subprocess.run(cli, cwd=out, capture_output=True, text=True)
    assert r.returncode == 0 and "bad" in r.stdout and "blocked 1 commits" in r.stdout
    r = subprocess.run([*cli, "--json"], cwd=out, capture_output=True, text=True)
    assert json.loads(r.stdout)["days"] == 30


@pytest.mark.parametrize(("stdout", "stderr", "expected"), [
    ("form FAILED:\n  - error: generic\n", "  - .process-work/r.md: form.report.layout: missing row\n",
     "form.report.layout .process-work/r.md: missing row"),
    ("check FAILED:\n\n  - rule broke\n  - another finding\n", "", "rule broke"),
    ("bare output\n", "\n  stderr detail\nother\n", "stderr detail"),
    ("progress\nERROR tests/test_gate.py\n", "stderr detail\n", "ERROR tests/test_gate.py"),
    ("progress\nError loading policy\n", "stderr detail\n", "Error loading policy"),
    ("progress\npolicy check refused input\n", "stderr detail\n", "policy check refused input"),
    ("check: note: setup\ncheck FAILED:\n", "\n  stderr detail\nother\n", "stderr detail"),
    ("== Running local check ==\n", "gate-phase: check start 1.0\n", "exit 1"),
    ("platform linux -- Python\nrootdir: /tmp\nconfigfile: pytest.ini\nplugins: xdist\n"
     "collected 0 items\ncachedir: .pytest_cache\n--- session summary ---\n", "", "exit 1"),
    ("form: .process-work/r.md: form.report.layout: missing row\n", "ordinary failure\n",
     "form.report.layout .process-work/r.md: missing row"),
    ("", "", "exit 1"),
    ("", "x" * 250 + "\nextra", "x" * 240),
])
def test_fail_event_reason(render_ro, stdout, stderr, expected):
    """AC-5. A form rule takes precedence, with bounded fallbacks."""
    runner = load_script(render_ro({"project_name": "d"}) / "scripts/process/gate_runner.py")
    assert runner.fail_reason(stdout, stderr, 1) == expected


def test_failing_pytest_gate_records_the_failure(render, tmp_path, monkeypatch):
    """AC-5. A real pytest run records an assertion or failed test node."""
    out = _project(render, tmp_path)
    rel = "tests/test_failing.py"
    write(out, rel, "def test_failure():\n    assert 1 == 2\n")
    write(out, "docs/process/gates.local.json", json.dumps({
        "pytest": {"module": None, "exec": [sys.executable, "-m", "pytest", "--color=no", rel]},
    }))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)

    run = _run(out)
    assert run.returncode == 1 and f"FAILED {rel}::test_failure" in run.stdout
    event, = (event for event in _events(out) if event["gate"] == "pytest")
    assert event["outcome"] == "fail"
    reason = event["reason"]
    assert reason.startswith(f"FAILED {rel}::test_failure") or reason.split(maxsplit=1) == ["E", "assert 1 == 2"]


def test_failing_gate_records_stderr_error_after_stdout_progress(render, tmp_path):
    """AC-5. The event names the error from a gate that uses both streams."""
    out = _project(render, tmp_path)
    write(out, "scripts/bad_gate.py", "import sys\nprint('running checks...')\n"
          "print('loading policy', file=sys.stderr)\n"
          "sys.exit('error: invalid policy')\n")

    run = _run(out)
    assert run.returncode == 1 and "running checks..." in run.stdout
    assert "error: invalid policy" in run.stderr
    event, = (event for event in _events(out) if event["gate"] == "bad")
    assert event["outcome"] == "fail"
    assert event["reason"] == "error: invalid policy"


def test_gate_output_pinned(render, tmp_path):
    """AC-5. The event gains a reason while the emitted gate text stays exact."""
    out = _project(render, tmp_path)
    head = git(out, "rev-parse", "HEAD").stdout.strip()
    run = _run(out)
    assert run.returncode == 1
    assert run.stdout == f"""\
form-strict: mode=shadow base={head}
== running kernel ==
kernel: OK
== running decision-records ==
decision-records: OK
== running review ==
review: note: git could not list the paths this push carries (`git diff <base>...HEAD` failed) — every active plan is treated as in flight
review: note: no REVIEW attestations yet — expected pre-adoption
review: OK
== running clarification ==
clarification: OK
== running plan-structure ==
plan-structure: note: no branch range against an integration ref — no plan is checked
plan-structure: OK
== running product-frame ==
product-frame: note: product frame not onboarded yet — fill it in the start-here onboarding dialogue and flip 'status:' to 'onboarded'
product-frame: OK
== running overlays ==
overlays: OK (0 overlays fit the template)
== running ui-check ==
ui-check: note: no branch range against an integration ref — no plan is checked
ui-check: OK
== running form-strict ==
== running ok ==
== running bad ==
nope
== running flip ==
FAILED gates: bad
"""
    assert run.stderr == ""
    bad, = (event for event in _events(out) if event["gate"] == "bad")
    assert bad["reason"] == "nope"


def test_review_failure_reason_skips_phase_and_traceback_framing(render, tmp_path):
    """AC-5. A crash inside the real review gate leaves the error in the event."""
    out = _project(render, tmp_path)
    script = out / "scripts/process/check_review.py"
    script.write_text(script.read_text().replace('phases.enter("records")',
                      'phases.enter("records")\n    raise RuntimeError("could not read records")', 1))

    run = _run(out)
    assert run.returncode == 1 and "RuntimeError: could not read records" in run.stderr
    assert "gate-phase:" not in run.stderr
    review, = (event for event in _events(out) if event["gate"] == "review")
    assert review["outcome"] == "fail"
    assert review["reason"] == "RuntimeError: could not read records"


def test_plan_structure_event_prefers_form_finding(render, tmp_path):
    """AC-5. The built-in gate's legacy form text identifies the failed rule."""
    out = _project(render, tmp_path)
    git(out, "checkout", "-qb", "7-widget")
    rel = ".process-work/plans/2026-10-14-widget.md"
    write(out, rel, "# Widget\n\ntier: 2\n\n<!-- form:criteria v1 seal=0000000000000000 -->\n"
          "- AC-1: unsealed\n<!-- /form:criteria -->\n\n<!-- left open\n")
    git(out, "add", rel)
    git(out, "commit", "-qm", "docs: add a plan with a damaged criteria block")

    run = _run(out)
    assert run.returncode == 1
    assert run.stdout.index("an HTML comment opens here") < run.stdout.index(f"  - {rel}:5: form criteria")
    plan, = (event for event in _events(out) if event["gate"] == "plan-structure")
    assert plan["outcome"] == "fail"
    assert plan["reason"].startswith(f"form.plan.criteria {rel}:5:")
