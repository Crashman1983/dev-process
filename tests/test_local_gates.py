"""Project gates without owning the runner (#130, P1): `docs/process/gates.local.json`
adds gates to the template's list, or replaces one by name. A downstream project kept
gate_runner.py in `.process-owned` only for three gates of its own; every template
release then needed a hand port."""
import json
import subprocess
import sys
from pathlib import Path

import pytest


def _project(render, tmp_path: Path, local: object | None, modules: dict | None = None) -> Path:
    out = render(tmp_path / "p", {"project_name": "d", "modules": modules or {}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    if local is not None:
        text = local if isinstance(local, str) else json.dumps(local)
        (out / "docs/process/gates.local.json").write_text(text, encoding="utf-8")
    return out


def _gate(out: Path, rel: str, rc: int, say: str) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"import sys\nprint({say!r})\nsys.exit({rc})\n", encoding="utf-8")


def _run(out: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py"), *args],
                          cwd=out, capture_output=True, text=True)


def test_a_local_gate_runs_and_its_failure_fails_the_run(render, tmp_path):
    out = _project(render, tmp_path, {"owner-bypass": {"module": None,
                                                       "command": ["scripts/check_owner_bypass.py", "."]}})
    _gate(out, "scripts/check_owner_bypass.py", 1, "owner-bypass: FAIL x")

    r = _run(out)

    assert "== running owner-bypass ==" in r.stdout and "owner-bypass: FAIL x" in r.stdout
    assert r.returncode == 1 and "FAILED gates: owner-bypass" in r.stdout, r.stdout + r.stderr


def test_a_local_gate_is_listed(render, tmp_path):
    out = _project(render, tmp_path, {"kit-tokens": {"module": None, "command": ["scripts/k.py"]}})

    assert "kit-tokens" in _run(out, "--list").stdout.split()


def test_a_local_gate_of_an_inactive_module_does_not_run(render, tmp_path):
    out = _project(render, tmp_path, {"x": {"module": "speckit", "command": ["scripts/x.py"]}})

    assert "x" not in _run(out, "--list").stdout.split()


def _speckit_project(render, tmp_path: Path, local: object) -> Path:
    out = render(tmp_path / "p", {"project_name": "d", "modules": {"speckit": True}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    (out / "docs/process/gates.local.json").write_text(json.dumps(local), encoding="utf-8")
    return out


def test_replacing_a_module_gate_by_name_is_said_where_a_passing_hook_shows_it(render, tmp_path):
    """stderr: pre-commit hides a passing hook's stdout, and the replacement must be seen."""
    out = _speckit_project(render, tmp_path, {"speckit": {"module": "speckit",
                                                          "command": ["scripts/my_spec.py", "."]}})
    _gate(out, "scripts/my_spec.py", 0, "mine: OK")

    r = _run(out)

    assert r.returncode == 0 and "mine: OK" in r.stdout, r.stdout + r.stderr
    assert "gates.local.json replaces the template's speckit gate" in r.stderr


@pytest.mark.parametrize("core", ["review", "kernel", "decision-records"])
def test_a_core_gate_cannot_be_replaced(render, tmp_path, core):
    """Refute F2: a branch's own gates.local.json replaced `review` with a script that
    exits 0 — and with it the standing block — and the push to main passed."""
    out = _project(render, tmp_path, {core: {"module": None, "command": ["scripts/ok.py"]}})
    _gate(out, "scripts/ok.py", 0, "ok")

    r = _run(out)

    assert r.returncode == 1 and f"{core} is a core gate" in r.stderr, r.stdout + r.stderr


def test_a_core_gate_cannot_be_moved_into_a_module(render, tmp_path):
    out = _project(render, tmp_path, {"review": {"module": "sbom", "command": ["scripts/ok.py"]}})

    r = _run(out, "--list")

    assert r.returncode == 1 and "review is a core gate" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("bad", [
    "{not json",
    [],
    {"x": {"command": ["a.py"]}},                      # no module key
    {"x": {"module": "nope", "command": ["a.py"]}},     # unknown module
    {"x": {"module": None, "command": []}},             # empty command
    {"x": {"module": None, "command": "a.py"}},         # not a list
    {"x": {"module": None, "command": ["/abs/a.py"]}},  # outside the repository
    {"x": {"module": None, "command": ["../a.py"]}},
], ids=["unparseable", "not-a-mapping", "no-module", "unknown-module", "empty",
        "string", "absolute", "parent"])
def test_a_malformed_local_file_is_a_hard_failure(render, tmp_path, bad):
    """Load-bearing like the manifest: a broken file must not read as 'no local gates'."""
    out = _project(render, tmp_path, bad)

    r = _run(out)

    assert r.returncode == 1 and "gates.local.json" in r.stderr, r.stdout + r.stderr


def test_without_a_local_file_nothing_changes(render, tmp_path):
    out = _project(render, tmp_path, None)

    r = _run(out)

    assert r.returncode == 0 and "gates.local.json" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_child_output_is_utf8_even_when_the_runners_locale_is_cp1252(render, tmp_path):
    import os
    out = _project(render, tmp_path, {'unicode': {'module': None,
                                                 'command': ['scripts/unicode_gate.py']}})
    _gate(out, 'scripts/unicode_gate.py', 0, 'unicode: €')
    result = subprocess.run(
        [sys.executable, str(out / 'scripts/process/gate_runner.py')], cwd=out,
        capture_output=True, text=True, encoding='cp1252',
        env={**os.environ, 'PYTHONIOENCODING': 'cp1252'})
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'unicode: €' in result.stdout


def _committed(out: Path) -> None:
    for args in (["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["config", "commit.gpgsign", "false"], ["add", "-A"], ["commit", "-qm", "base"],
                 ["checkout", "-qb", "feature"]):
        subprocess.run(["git", *args], cwd=out, check=True, capture_output=True)


def _change(out: Path, rel: str) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-qm", "change"], cwd=out, check=True)


def test_a_path_triggered_gate_runs_only_when_a_path_in_flight_matches(render, tmp_path):
    """#206: a backend lint gate need not run for a docs-only push."""
    out = _project(render, tmp_path, {"lint": {"module": None, "command": ["scripts/lint.py"],
                                               "paths": ["backend/**"]}})
    _gate(out, "scripts/lint.py", 1, "lint: FAIL")
    _committed(out)
    _change(out, "docs/note.md")
    r = _run(out)
    assert r.returncode == 0 and "lint: no path in flight matches" in r.stdout, r.stdout + r.stderr
    _change(out, "backend/app/x.py")
    r = _run(out)
    assert r.returncode == 1 and "lint: FAIL" in r.stdout, r.stdout + r.stderr


def test_a_path_triggered_gate_runs_when_git_cannot_name_the_paths(render, tmp_path):
    """No integration base: the paths in flight are unknown, so the gate runs (fail closed)."""
    out = _project(render, tmp_path, {"lint": {"module": None, "command": ["scripts/lint.py"],
                                               "paths": ["backend/**"]}})
    _gate(out, "scripts/lint.py", 1, "lint: FAIL")
    _committed(out)
    subprocess.run(["git", "branch", "-D", "main"], cwd=out, check=True, capture_output=True)
    r = _run(out)
    assert r.returncode == 1 and "lint: FAIL" in r.stdout, r.stdout + r.stderr


def test_an_exec_gate_runs_its_argv_as_given(render, tmp_path):
    out = _project(render, tmp_path, {"make-lint": {"module": None, "exec": [
        sys.executable, "-c", "import sys; print('exec ran', sys.argv[1:]); sys.exit(1)", "a b"]}})
    r = _run(out)
    assert "exec ran ['a b']" in r.stdout and "FAILED gates: make-lint" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("bad", [
    {"x": {"module": None, "command": ["a.py"], "exec": ["make"]}},  # both
    {"x": {"module": None}},                                          # neither
    {"x": {"module": None, "exec": "make lint"}},                     # not an argv
    {"x": {"module": None, "exec": ["make"], "paths": []}},           # empty trigger
    {"x": {"module": None, "exec": ["make"], "paths": "backend/"}},
    {"x": {"module": None, "exec": ["make"], "when": ["x"]}},         # unknown key
    {"x": {"module": None, "exec": ["make"], "areas": []}},           # empty areas
    {"x": {"module": None, "exec": ["make"], "areas": "ui"}},
], ids=["both", "neither", "exec-string", "paths-empty", "paths-string", "unknown-key",
        "areas-empty", "areas-string"])
def test_a_malformed_exec_or_paths_entry_is_a_hard_failure(render, tmp_path, bad):
    out = _project(render, tmp_path, bad)
    r = _run(out)
    assert r.returncode == 1 and "gates.local.json" in r.stderr, r.stdout + r.stderr
    if "areas" in bad["x"]:  # the new key's own rule, not "unknown key"
        assert "'areas' must be a non-empty list of area names" in r.stderr, r.stderr


def test_a_file_moved_out_of_the_trigger_paths_still_runs_the_gate(render, tmp_path):
    """Review F10: git names only the new side of a rename unless asked for both."""
    out = _project(render, tmp_path, {"lint": {"module": None, "command": ["scripts/lint.py"],
                                               "paths": ["backend/**"]}})
    _gate(out, "scripts/lint.py", 1, "lint: FAIL")
    (out / "backend").mkdir()
    (out / "backend/x.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    _committed(out)
    subprocess.run(["git", "mv", "backend/x.py", "docs/x.py"], cwd=out, check=True)
    subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-qm", "move"], cwd=out, check=True)
    r = _run(out)
    assert r.returncode == 1 and "lint: FAIL" in r.stdout, r.stdout + r.stderr


# --- #369: areas — local gates by the content of a change -------------------

def _areas(out: Path, areas: dict) -> None:
    (out / "docs/process/testing.local.json").write_text(json.dumps({"areas": areas}),
                                                         encoding="utf-8")


def _ui_lint(render, tmp_path, areas=None):
    out = _project(render, tmp_path, {"ui-lint": {"module": None, "command": ["scripts/ui.py"],
                                                  "areas": ["ui"]}})
    _gate(out, "scripts/ui.py", 1, "ui-lint: FAIL")
    _areas(out, areas if areas is not None else {"ui": ["frontend/**"]})
    _committed(out)
    return out


def test_an_area_gate_runs_only_when_its_area_is_in_the_change(render, tmp_path):
    out = _ui_lint(render, tmp_path)
    _change(out, "backend/app.py")
    r = _run(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ui-lint: no path in flight matches areas ui" in r.stdout
    assert "1 skipped (not in this change: ui-lint)" in r.stdout
    events = [json.loads(ln) for ln in (out / ".git/process-gate-events.jsonl").read_text().splitlines()]
    skip = [e for e in events if e["gate"] == "ui-lint"][-1]
    assert skip["outcome"] == "skipped" and "areas ui" in skip["reason"]
    _change(out, "frontend/page.tsx")
    r = _run(out)
    assert r.returncode == 1 and "ui-lint: FAIL" in r.stdout, r.stdout + r.stderr


def test_an_area_named_nowhere_is_a_hard_failure(render, tmp_path):
    out = _ui_lint(render, tmp_path, areas={"ios": ["ios/**"]})
    _change(out, "backend/app.py")
    r = _run(out)
    assert r.returncode == 1 and "area 'ui' is in no" in r.stderr, r.stdout + r.stderr


def test_a_branch_introduces_an_area_and_its_gate_together(render, tmp_path):
    # the area exists only in the working tree: the gate runs and a note says why
    out = _project(render, tmp_path, None)
    _committed(out)
    (out / "docs/process/gates.local.json").write_text(json.dumps(
        {"ui-lint": {"module": None, "command": ["scripts/ui.py"], "areas": ["ui"]}}), encoding="utf-8")
    _gate(out, "scripts/ui.py", 0, "ui-lint: OK")
    _areas(out, {"ui": ["frontend/**"]})
    _change(out, "backend/app.py")
    r = _run(out)
    assert "not on the integration branch yet" in r.stdout, r.stdout + r.stderr
    assert "== running ui-lint ==" in r.stdout and r.returncode == 0


def test_a_branch_cannot_narrow_an_area_to_skip_its_gate(render, tmp_path):
    out = _ui_lint(render, tmp_path)
    _areas(out, {"ui": ["nothing/**"]})  # the branch's own narrowing
    _change(out, "frontend/page.tsx")
    r = _run(out)
    assert r.returncode == 1 and "ui-lint: FAIL" in r.stdout, r.stdout + r.stderr


def test_an_empty_area_is_a_statement_not_an_error(render, tmp_path):
    out = _ui_lint(render, tmp_path, areas={"ui": []})
    _change(out, "frontend/page.tsx")
    r = _run(out)
    assert r.returncode == 0 and "ui-lint: no path in flight matches" in r.stdout, r.stdout + r.stderr


def test_an_area_gate_runs_when_git_cannot_name_the_paths(render, tmp_path):
    out = _ui_lint(render, tmp_path)
    subprocess.run(["git", "branch", "-D", "main"], cwd=out, check=True, capture_output=True)
    r = _run(out)
    assert r.returncode == 1 and "ui-lint: FAIL" in r.stdout, r.stdout + r.stderr


def test_without_skips_the_summary_keeps_its_wording(render, tmp_path):
    out = _project(render, tmp_path, {"ok": {"module": None, "command": ["scripts/ok.py"]}})
    _gate(out, "scripts/ok.py", 0, "ok: OK")
    r = _run(out)
    assert r.returncode == 0 and "active gate(s) passed" in r.stdout and "all " in r.stdout, r.stdout


def test_an_unreadable_testing_config_fails_the_area_gate_with_its_cause_and_goes_on(render, tmp_path):
    out = _ui_lint(render, tmp_path, areas={})  # the integration branch knows no area yet
    (out / "docs/process/testing.local.json").write_text(
        json.dumps({"areas": {"ui": ["frontend/**"]}, "stacks": 5}), encoding="utf-8")
    _change(out, "backend/app.py")
    r = _run(out)
    assert r.returncode == 1 and "cannot be read here" in r.stderr and "stacks" in r.stderr, r.stderr
    assert "FAILED gates: ui-lint" in r.stdout, r.stdout  # the run finished: summary printed


def test_an_unreadable_branch_config_runs_a_gate_whose_area_it_may_have_widened(render, tmp_path):
    out = _ui_lint(render, tmp_path)  # the integration branch: ui = frontend/**
    (out / "docs/process/testing.local.json").write_text(
        json.dumps({"areas": {"ui": ["frontend/**", "web/**"]}, "stacks": 5}), encoding="utf-8")
    _change(out, "web/page.tsx")
    r = _run(out)
    assert "== running ui-lint ==" in r.stdout and "cannot be read" in r.stdout, r.stdout + r.stderr


def test_p31_parallel_gates_preserve_active_order_and_validate_jobs_flag(render, tmp_path):
    """P3.1: parallel gate execution emits output in exact `active` order even when the first
    gate sleeps longer than the second, and rejects invalid `--jobs` values with exit 2."""
    out = _project(render, tmp_path, {
        "slow-first": {"module": None, "command": ["scripts/slow_first.py"]},
        "fast-second": {"module": None, "command": ["scripts/fast_second.py"]},
    })
    (out / "scripts").mkdir(exist_ok=True)
    (out / "scripts/slow_first.py").write_text(
        "import time\ntime.sleep(0.15)\nprint('slow-first: OK')\n", encoding="utf-8")
    (out / "scripts/fast_second.py").write_text(
        "print('fast-second: OK')\n", encoding="utf-8")
    r = _run(out, "--jobs", "2", "--no-cache")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.index("== running slow-first ==") < r.stdout.index("== running fast-second ==")
    bad = _run(out, "--jobs", "0")
    assert bad.returncode == 2 and "--jobs" in bad.stderr


def test_p32_clean_head_stamp_caches_default_repo_and_rejects_fail_open_vectors(render, tmp_path):
    """P3.2: clean-HEAD stamp hits on a default clean repo (with `ui-check shadow --observe`),
    clears stale per-worktree red ledger on hit, and refuses every fail-open vector:
    branch change (`train/x` vs `feature` on same HEAD), merge target, moved `main`,
    untracked file, edited gitignored `docs/process/*.local.*`, `SKIP_SBOM=1`, `CI=1`,
    `--no-cache`, and `--all-notes`."""
    import os
    marker = tmp_path / "gate_hits.log"
    out = _project(render, tmp_path / "repo", {
        "probe": {"module": None, "command": ["scripts/probe.py"]},
    })
    (out / "scripts").mkdir(exist_ok=True)
    (out / "scripts/probe.py").write_text(
        f"from pathlib import Path\n"
        f"p = Path({str(marker)!r})\n"
        f"p.write_text((p.read_text() if p.exists() else '') + 'hit\\n')\n"
        f"print('probe: OK')\n",
        encoding="utf-8",
    )
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"],
                ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "base"],
                ["checkout", "-q", "-b", "train/20261129-0100"]):
        subprocess.run(["git", *cmd], cwd=out, check=True, capture_output=True)

    def run_env(*args, extra=None):
        env = {k: v for k, v in os.environ.items()
               if k not in ("CI", "GITHUB_ACTIONS", "SKIP_SBOM", "PROCESS_PUSH_TARGETS",
                            "PRE_COMMIT_REMOTE_BRANCH", "PRE_COMMIT_TO_REF")}
        if extra:
            env.update(extra)
        return subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py"), *args],
                              cwd=out, capture_output=True, text=True, env=env)

    # First run executes gates and writes stamp (default repo has ui-check shadow --observe)
    r1 = run_env()
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert marker.read_text().count("hit") == 1

    # Seed a stale per-worktree red ledger entry; cache hit must clear it and not re-run probe
    red_path = out / ".git/process-red-ledger"
    red_path.write_text("probe 2026-01-01 old\n", encoding="utf-8")
    r2 = run_env()
    assert r2.returncode == 0 and "— cached" in r2.stdout, r2.stdout + r2.stderr
    assert marker.read_text().count("hit") == 1
    assert red_path.read_text(encoding="utf-8").strip() == ""

    # B1: switching branch name on identical HEAD (`train/*` -> `feature`) MUST miss cache
    subprocess.run(["git", "checkout", "-q", "-b", "feature"], cwd=out, check=True, capture_output=True)
    r3 = run_env()
    assert r3.returncode == 0 and "— cached" not in r3.stdout, r3.stdout + r3.stderr
    assert marker.read_text().count("hit") == 2

    # Merge-mode push target MUST miss branch-mode stamp
    r4 = run_env(extra={"PROCESS_PUSH_TARGETS": "refs/heads/main"})
    assert r4.returncode == 0 and "— cached" not in r4.stdout, r4.stdout + r4.stderr
    assert marker.read_text().count("hit") == 3

    # Untracked file MUST miss cache
    untracked = out / "scratch_untracked.txt"
    untracked.write_text("dirty\n", encoding="utf-8")
    r5 = run_env()
    assert r5.returncode == 0 and "— cached" not in r5.stdout, r5.stdout + r5.stderr
    assert marker.read_text().count("hit") == 4
    untracked.unlink()

    # B2: edited gitignored docs/process/*.local.* MUST miss cache
    (out / ".git/info/exclude").write_text("docs/process/plan-structure.local.json\n", encoding="utf-8")
    (out / "docs/process/plan-structure.local.json").write_text("{}\n", encoding="utf-8")
    r6 = run_env()
    assert r6.returncode == 0 and "— cached" not in r6.stdout, r6.stdout + r6.stderr
    assert marker.read_text().count("hit") == 5

    # CI=1, SKIP_SBOM=1, --no-cache, --all-notes MUST all bypass cache
    for extra, args in (
        ({"CI": "true"}, ()),
        ({"SKIP_SBOM": "1"}, ()),
        ({}, ("--no-cache",)),
        ({}, ("--all-notes",)),
    ):
        before = marker.read_text().count("hit")
        rx = run_env(*args, extra=extra)
        assert rx.returncode == 0 and "— cached" not in rx.stdout, rx.stdout + rx.stderr
        assert marker.read_text().count("hit") == before + 1

    # Refute BUG 2: mutating a gitignored local gate script MUST invalidate the stamp
    (out / ".git/info/exclude").write_text(
        "docs/process/plan-structure.local.json\nscripts/gitignored_gate.py\n", encoding="utf-8")
    gscript = out / "scripts/gitignored_gate.py"
    gscript.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    gfile = out / "docs/process/gates.local.json"
    gates_cfg = json.loads(gfile.read_text(encoding="utf-8"))
    gates_cfg["ignored-local"] = {"module": None, "command": ["scripts/gitignored_gate.py"]}
    gfile.write_text(json.dumps(gates_cfg), encoding="utf-8")
    subprocess.run(["git", "add", "docs/process/gates.local.json"], cwd=out, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "add gitignored local gate"], cwd=out, check=True, capture_output=True)
    assert run_env().returncode == 0
    assert "— cached" in run_env().stdout  # warm hit while script unchanged
    gscript.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    r_fail = run_env()
    assert r_fail.returncode == 1 and "— cached" not in r_fail.stdout, r_fail.stdout + r_fail.stderr


def test_skipped_exec_gate_allows_clean_head_stamp(render, tmp_path):
    """P8.3 (AC-10): a path-filtered `exec` local gate that does not match the current
    branch's diff must not disable clean-HEAD stamp caching; branch-target `PROCESS_PUSH_TARGETS`
    shares the stamp with unset targets."""
    import os
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=out, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=out, check=True)
    (out / "docs/process/gates.local.json").write_text(json.dumps({
        "backend-exec": {
            "module": None,
            "exec": [sys.executable, "-c", "print('exec ran')"],
            "paths": ["backend/**"],
        }
    }), encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=out, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "init with exec gate"], cwd=out, check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feat/docs"], cwd=out, check=True, capture_output=True)
    (out / "README.md").write_text("# changed\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=out, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "docs change"], cwd=out, check=True, capture_output=True)

    env = {k: v for k, v in os.environ.items() if not k.startswith(("CI", "GITHUB_", "PROCESS_"))}
    r1 = subprocess.run([sys.executable, "scripts/process/gate_runner.py"], cwd=out,
                        capture_output=True, text=True, env=env)
    assert r1.returncode == 0 and "skipped" in r1.stdout, r1.stdout + r1.stderr

    # Second run with non-integration PROCESS_PUSH_TARGETS hits the exact same stamp!
    env2 = {**env, "PROCESS_PUSH_TARGETS": "refs/heads/feat/docs"}
    r2 = subprocess.run([sys.executable, "scripts/process/gate_runner.py"], cwd=out,
                        capture_output=True, text=True, env=env2)
    assert r2.returncode == 0 and "— cached" in r2.stdout, r2.stdout + r2.stderr





def test_feature_registry_name_is_reserved_for_the_template(render, tmp_path):
    """AC-12."""
    out = _project(render, tmp_path, {"feature-registry": {"module": None, "command": ["scripts/ok.py"]}})
    _gate(out, "scripts/ok.py", 0, "fake registry: OK")
    result = _run(out, "--list")
    assert result.returncode == 1 and "feature-registry.local.json" in result.stderr, result.stderr
    (out / "docs/process/gates.local.json").write_text(json.dumps({
        "extra-registry": {"module": None, "command": ["scripts/ok.py"]},
        "ui-check": {"module": None, "command": ["scripts/ok.py"]},
    }))
    result = _run(out, "--list")
    assert result.returncode == 0 and {"extra-registry", "ui-check"} <= set(result.stdout.split())


def test_registry_failure_uses_runner_mode_and_is_outside_form_check(render_git, tmp_path, monkeypatch):
    """AC-12. Form validation covers committed plan shape only."""
    from _helpers import load_script
    from test_form import BASE_TEXT, PLAN, git, sealed

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("PRE_COMMIT_TO_REF", raising=False)
    out = render_git(tmp_path, {"project_name": "d", "modules": {"feature_registry": True}})
    git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(out, "checkout", "-qb", "7-widget")
    (out / PLAN).parent.mkdir(parents=True, exist_ok=True)
    (out / PLAN).write_text(BASE_TEXT + "\n" + sealed())
    git(out, "add", PLAN)
    git(out, "commit", "-qm", "feat: plan")
    tip = git(out, "rev-parse", "HEAD")
    registry = out / "docs/process/feature-registry.local.json"
    registry.write_text("{bad registry config")
    mod = load_script(out / "scripts/process/form.py")
    assert mod.validate_work(out, work="widget", tip=tip) == []
    r = _run(out)
    assert r.returncode == 1 and "FAILED gates: feature-registry" in r.stdout, r.stdout + r.stderr
    git(out, "checkout", "-q", "main")
    decision = subprocess.run(
        [sys.executable, "scripts/process/gate_modes.py", "weaken", "feature-registry",
         "--to", "shadow", "--decision", "owner: observe registry migration"],
        cwd=out, capture_output=True, text=True)
    assert decision.returncode == 0, decision.stdout + decision.stderr
    git(out, "add", "docs/process/gate-changes.local.jsonl")
    git(out, "commit", "-qm", "docs: shadow registry")
    git(out, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(out, "checkout", "-q", "7-widget")
    r = _run(out)
    assert r.returncode == 0 and "feature-registry failed in shadow mode" in r.stderr, r.stdout + r.stderr


# --- v2.135 U6.2 (`checks.reuse_gates`): one gate run per head across stations ------------

def _reuse_project(render, tmp_path, *, armed: bool, binding: bool = False, stacks: dict | None = None,
                   hooks: bool = False):
    """A rendered project on a feature branch with a probe gate that counts its runs and
    goes red while `.process-work/probe-state` says so; `checks.reuse_gates` armed in the
    gitignored testing.local.json (an untracked config changes no tree)."""
    import os
    marker = tmp_path / "probe.log"
    out = _project(render, tmp_path / "repo", {
        "probe": {"module": None, "command": ["scripts/probe.py"]},
    }, {"git_hooks": True} if hooks else None)
    (out / "scripts").mkdir(exist_ok=True)
    (out / "scripts/probe.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        f"m = Path({str(marker)!r})\n"
        "m.write_text((m.read_text() if m.exists() else '') + 'hit\\n')\n"
        "s = Path('.process-work/probe-state')\n"
        "red = s.exists() and s.read_text().strip() == 'red'\n"
        "print('probe: FAIL' if red else 'probe: OK')\nsys.exit(1 if red else 0)\n",
        encoding="utf-8")
    checks = {**({"reuse_gates": True} if armed else {}), **({"receipt_binding": True} if binding else {})}
    cfg = {"stacks": stacks or {}, **({"checks": checks} if checks else {})}
    (out / "docs/process/testing.local.json").write_text(json.dumps(cfg), encoding="utf-8")
    for cmd in (["config", "user.email", "t@t"], ["config", "user.name", "t"], ["add", "-A"],
                ["commit", "-qm", "base"], ["checkout", "-q", "-b", "feature"]):
        subprocess.run(["git", *cmd], cwd=out, check=True, capture_output=True)
    (out / ".git/info/exclude").write_text("docs/process/testing.local.json\ntools/\n", encoding="utf-8")
    subprocess.run(["git", "rm", "-q", "--cached", "docs/process/testing.local.json"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "untrack the local config"], cwd=out, check=True)
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("CI", "GITHUB_", "PROCESS_", "PRE_COMMIT_")) and k != "SKIP_SBOM"}

    if hooks:  # a bare origin and the installed guard: `push` is a real `git push` through the hook
        bare = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=out, check=True)
        subprocess.run(["git", "push", "-q", "--no-verify", "origin", "main"], cwd=out, check=True,
                       capture_output=True)
        r = subprocess.run([sys.executable, "scripts/process/install_hooks.py"], cwd=out, capture_output=True,
                           text=True, env=clean)
        assert r.returncode == 0, r.stdout + r.stderr

    def push(extra=None):
        """The gate runner as a branch push launches it (`pre_push._gates`); with `hooks`, a
        real `git push` of `feature` through the installed hook."""
        if hooks:
            return subprocess.run(["git", "push", "origin", "feature"], cwd=out, capture_output=True, text=True,
                                  env={**clean, **(extra or {})})
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True, text=True).stdout.strip()
        env = {**clean, "PROCESS_PUSH_TARGETS": "refs/heads/feature", "PRE_COMMIT_TO_REF": head,
               "PROCESS_FORM_GATE_RECEIPT": str(tmp_path / "form-receipt"), "PROCESS_GATE_STATION": "push",
               **(extra or {})}
        return subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py")],
                              cwd=out, capture_output=True, text=True, env=env)

    def preflight():
        """The review-bundle preflight, through the real caller (`make_review_bundle._preflight`)."""
        code = ("import sys; sys.path.insert(0, 'scripts/process'); from pathlib import Path; "
                "import make_review_bundle as m; ok, rc, msg = m._preflight(Path('.')); "
                "print(msg); sys.exit(rc)")
        return subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True, env=clean)

    def runs() -> int:
        return marker.read_text().count("hit") if marker.exists() else 0

    return out, push, preflight, runs


def _gate_stamps(out):
    store = out / ".git/process-gates-ok"
    return sorted((p for p in store.iterdir() if not p.name.startswith(".")), key=lambda p: p.stat().st_mtime) \
        if store.is_dir() else []


@pytest.mark.parametrize("armed", [
    pytest.param(False, marks=pytest.mark.xfail(strict=True, reason="base: the hook and the preflight name the "
                                                                    "gate interpreter differently (python, python3)"),
                 id="flags-off"),
    pytest.param(True, id="armed")])
def test_reuse_branch_push_then_review_preflight_runs_gates_once(render, tmp_path, armed):
    """AC-14 [R], through a real `git push` and the installed hook (review B4-r2 #7): armed,
    the same-head review preflight reads the branch push's affirmative gate receipt
    (`result: green`, versioned, the station as provenance) and runs no gate. Flags off the
    base writes its stamp, but the hook names the gate interpreter `python`, the preflight
    `python3`: two keys, two runs (strict xfail)."""
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=armed, hooks=True)
    r1 = push()
    assert r1.returncode == 0 and runs() == 1, r1.stdout + r1.stderr
    (stamp,) = _gate_stamps(out)
    body = json.loads(stamp.read_text())
    if armed:
        assert body["v"] == 3 and body["result"] == "green" and body["station"] == "push", body
        assert body["attribution"]["heal_policy"] == 1 and "env" not in body["attribution"], body  # unbound
    else:
        assert set(body) == {"head", "branch", "mode", "shadow_failed"}, body  # the base format
    r2 = preflight()
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert runs() == 1, (r2.stdout, r2.stderr)


def test_reuse_reruns_on_a_red_malformed_or_old_stamp(render, tmp_path):
    """AC-14 [P/R]: armed (with `checks.receipt_binding`), only a complete affirmative
    receipt of this version and this lookup's context is reused — a red, malformed,
    base-format, older-version, minimal, other-head/branch/route/destination, healed or
    old-heal-policy body at the key reruns (review B4-r3 #6); a red run writes nothing, and
    a stamp written with the flags off is not read once armed."""
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=False)
    assert push().returncode == 0 and runs() == 1
    (out / "docs/process/testing.local.json").write_text(
        json.dumps({"stacks": {}, "checks": {"reuse_gates": True, "receipt_binding": True}}), encoding="utf-8")
    assert push().returncode == 0 and runs() == 2  # the flag-off (v2) stamp is another key
    stamp = _gate_stamps(out)[-1]
    good = json.loads(stamp.read_text())
    assert good["destinations"] == {"PROCESS_PUSH_TARGETS": "refs/heads/feature", "PRE_COMMIT_REMOTE_BRANCH": ""} \
        and "env" not in good["attribution"], good
    assert push().returncode == 0 and runs() == 2  # the warm hit
    att = good["attribution"]
    minimal = {"v": good["v"], "result": "green", "attribution": att}  # no head, branch, route, destinations
    for body in ({**good, "result": "red"}, "not json", {k: good[k] for k in ("head", "branch", "mode", "shadow_failed")},
                 {**good, "v": 2}, minimal, {**minimal, "shadow_failed": []},
                 {**good, "head": "0" * 40}, {**good, "branch": "other"},
                 {**good, "route": {**good["route"], "merge_route": "train"}},
                 {**good, "destinations": {**good["destinations"], "PROCESS_PUSH_TARGETS": "refs/heads/other"}}, {k: v for k, v in good.items() if k != "station"},
                 {**good, "attribution": {**att, "healed": ["t.py::x"]}},
                 {**good, "attribution": {**att, "heal_policy": 0}}):
        before = runs()
        stamp.write_text(body if isinstance(body, str) else json.dumps(body))
        r = push()
        assert r.returncode == 0 and "— cached" not in r.stdout and runs() == before + 1, (body, r.stdout)
    # a red gate writes no receipt: the head stays red, and the fix runs fresh
    for p in _gate_stamps(out):
        p.unlink()
    (out / ".process-work").mkdir(exist_ok=True)
    (out / ".git/info/exclude").write_text("docs/process/testing.local.json\n.process-work/probe-state\n")
    (out / ".process-work/probe-state").write_text("red")
    before = runs()
    assert push().returncode == 1 and not _gate_stamps(out) and runs() == before + 1


def test_reuse_reruns_on_a_changed_base_or_route(render, tmp_path):
    """AC-14 [P]: armed, a moved comparison base (`main`), another route (a merge target,
    the train's merge route) is another key — the gates run again."""
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=True)
    assert push().returncode == 0 and runs() == 1
    assert preflight().returncode == 0 and runs() == 1
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "base moves"], cwd=out, check=True)
    subprocess.run(["git", "update-ref", "refs/heads/main", "HEAD"], cwd=out, check=True)
    subprocess.run(["git", "reset", "-q", "--hard", "HEAD~1"], cwd=out, check=True)
    assert push().returncode == 0 and runs() == 2  # the base moved
    assert push(extra={"PROCESS_MERGE_ROUTE": "train"}).returncode == 0 and runs() == 3  # another route
    r = push(extra={"PROCESS_PUSH_TARGETS": "refs/heads/main"})
    assert "— cached" not in r.stdout and runs() == 4, r.stdout + r.stderr  # a merge push: another mode


def test_reuse_reruns_on_a_changed_gitignored_local_gate_script(render, tmp_path):
    """AC-14 [P]: armed, an edit to a gitignored local gate script misses (it is in the key)."""
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=True)
    (out / ".git/info/exclude").write_text("docs/process/testing.local.json\nscripts/probe.py\n")
    subprocess.run(["git", "rm", "-q", "--cached", "scripts/probe.py"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "the probe is local"], cwd=out, check=True)
    assert push().returncode == 0 and runs() == 1
    assert preflight().returncode == 0 and runs() == 1
    probe = out / "scripts/probe.py"
    probe.write_text(probe.read_text().replace("sys.exit(1 if red else 0)", "sys.exit(1)"))
    r = preflight()
    assert r.returncode == 1 and runs() == 2, r.stdout + r.stderr


def test_reuse_reruns_on_a_process_work_only_edit_that_turns_a_gate_red(render, tmp_path):
    """AC-14 [P] (the commit moves HEAD, which the base keys on too): armed, the gate key is the head, not the evidence tree — a commit that
    touches `.process-work/` alone (bookkeeping to the test certificates) and turns a gate
    red is a new key: the gates run and the preflight is red."""
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=True)
    assert push().returncode == 0 and runs() == 1
    (out / ".process-work").mkdir(exist_ok=True)
    (out / ".process-work/probe-state").write_text("red")
    subprocess.run(["git", "add", ".process-work/probe-state"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "bookkeeping only"], cwd=out, check=True)
    r = preflight()
    assert r.returncode == 1 and runs() == 2 and "probe" in r.stdout, r.stdout + r.stderr


def test_reuse_binding_alone_governs_gate_stamps(render, tmp_path):
    """Review B4-r1 #3: `checks.receipt_binding` without `checks.reuse_gates` — no legacy
    stamp is read or written: the stamp is the bound receipt; without `reuse_gates` the
    station is in the key, so a station reuses only its own runs. (`env` is not bound in
    this release — rolled to the next.)"""
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=False, binding=True)
    r = push()
    assert r.returncode == 0 and runs() == 1, r.stdout + r.stderr
    (stamp,) = _gate_stamps(out)
    body = json.loads(stamp.read_text())
    assert body["v"] == 3 and body["result"] == "green" and "env" not in body["attribution"], body
    assert push().returncode == 0 and runs() == 1  # the same station: its own receipt
    assert preflight().returncode == 0 and runs() == 2  # another station: no cross-station reuse


_KEYS = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, "scripts/process")
import gate_runner as g
d = Path(sys.argv[1])
real = (sys.executable, sys.prefix)

def key(exe, prefix, env):
    sys.executable, sys.prefix = exe, prefix
    try:
        ctx = g._stamp_context(Path("."), ["probe"], {"probe": (None, [exe, "scripts/probe.py"])},
                               {"probe": {"command": ["scripts/probe.py"]}}, {}, env, None)
    finally:
        sys.executable, sys.prefix = real
    return ctx[1]

push = {"PROCESS_PUSH_TARGETS": "refs/heads/feature"}
print(json.dumps({
    "py399": key(str(d / "python3.99"), "/venv", push),
    "alias": key(str(d / "python"), "/venv", push),
    "py398": key(str(d / "python3.98"), "/venv", push),
    "base": key(str(d / "python3.99"), "/base", push),
    "targetless": key(str(d / "python3.99"), "/venv", {}),
}))
"""


def test_the_bound_gate_key_names_the_interpreter_and_the_literal_targets(render, tmp_path):
    """B4 verify #1/#2: the bound gate key names the runner's interpreter by its real binary,
    its environment (`sys.prefix`) and its version — `python` and `python3.99` of one venv
    (one binary) share a key; another binary in the same directory or the same binary under
    another prefix (a venv and its base) do not. The push targets enter literally: a
    targetless run keys apart from an explicit same-branch push."""
    import os
    out, push, preflight, runs = _reuse_project(render, tmp_path, armed=True)
    d = tmp_path / "bin"
    d.mkdir()
    for name in ("python3.99", "python3.98"):
        (d / name).write_text(f"#!/bin/sh\n# {name}\n")
    (d / "python").symlink_to("python3.99")
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("CI", "GITHUB_", "PROCESS_", "PRE_COMMIT_")) and k != "SKIP_SBOM"}
    r = subprocess.run([sys.executable, "-c", _KEYS, str(d)], cwd=out, capture_output=True, text=True, env=clean)
    assert r.returncode == 0, r.stderr
    keys = json.loads(r.stdout)
    assert keys["py399"] and keys["alias"] == keys["py399"], keys
    assert len({keys["py399"], keys["py398"], keys["base"], keys["targetless"]}) == 4, keys
