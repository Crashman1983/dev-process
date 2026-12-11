"""ui-check (#368, v2.84 C): a plan whose branch carries UI says how the UI was
considered; the gate checks that every axis is answered, never the answers. A
template gate in every project (`ALWAYS`), starting as `shadow --observe`
(`gate_modes.fold`), armed by `restore`."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BLOCK = """ui-check:
- board: see Design Contract Trace
- viewports: 320, 1440
- themes: light, dark
- states: loading, empty, error, unknown
- navigation: in from the list, back to it with the selection kept
- interaction: keyboard and touch
- content extremes: an 80-char label
- accessibility: names, focus order
- rules: `docs/design/rules.md` — reused the row; no deviation
"""
TRACE = "## Design Contract Trace\n\n- C1 the list row\n"


def _env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("CI", "PRE_COMMIT_TO_REF") and not k.startswith(("PROCESS_", "GIT_"))}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "commit.gpgsign", "GIT_CONFIG_VALUE_0": "false"}


def _git(out: Path, *a: str) -> str:
    return subprocess.run(["git", *a], cwd=out, check=True, capture_output=True, text=True,
                          env=_env()).stdout


def _write(out: Path, rel: str, text: str = "x\n") -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _registry(**extra) -> str:
    return json.dumps({"surface": "web", "contract": "docs/design/web.md", "status": "draft",
                       "pin": "x", "id_prefixes": ["C"], "paths": ["web/**"], **extra})


@pytest.fixture
def project(render, tmp_path):
    """main on a bare origin with a `web` registry and `areas.ui`; `feature` checked out."""
    out = render(tmp_path / "p", {"project_name": "d", "modules": {"design_contracts": True,
                                                                  "speckit": True}})
    _write(out, "docs/process/design-contracts/web.json", _registry())
    _write(out, "docs/process/testing.local.json", json.dumps({"areas": {"ui": ["app/ui/**"]}}))
    _write(out, "docs/design/rules.md", "# rules\n")
    _write(out, "server/api.py")
    from _helpers import init_repo
    init_repo(out)
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], check=True)
    _git(out, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(out, "push", "-q", "-u", "origin", "main")
    _git(out, "checkout", "-q", "-b", "feature")
    return out


def _plan(out: Path, body: str, name: str = "2026-11-03-x.md", tier: int = 2) -> str:
    rel = f".process-work/plans/{name}"
    _write(out, rel, f"# Plan\n\ntier: {tier}\nissue: #1\n\n{body}\n")
    return rel


def _commit(out: Path, *paths: str) -> None:
    for rel in paths:
        _write(out, rel)
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "work")


def _check(out: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "scripts/process/check_ui.py", "."], cwd=out,
                          capture_output=True, text=True, env=_env())


def _modes(out: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "scripts/process/gate_modes.py", *args], cwd=out,
                          capture_output=True, text=True, env=_env())


# --- who owes the block ---------------------------------------------------------

def test_a_plan_declaring_a_contract_owes_the_block(project):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE)
    _commit(out)
    r = _check(out)
    assert r.returncode == 1 and "no `ui-check:` block — it declares web" in r.stdout, r.stdout
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK)
    _commit(out)
    r = _check(out)
    assert r.returncode == 0, r.stdout


def test_ui_in_the_branch_makes_every_bound_plan_answer_or_opt_out(project):
    out = project
    rel = _plan(out, "design-contract: n/a — backend only")
    _commit(out, "app/ui/view.tsx")
    r = _check(out)
    assert r.returncode == 1 and "the branch changes UI paths" in r.stdout, r.stdout
    _plan(out, "design-contract: n/a — backend only\n\nui-check: n/a — carries the label rename only")
    _commit(out)
    assert _check(out).returncode == 0
    # a plan that declares a contract cannot opt out
    _plan(out, "design-contract: web\n\n" + TRACE + "\nui-check: n/a — not really")
    _commit(out)
    r = _check(out)
    assert r.returncode == 1 and "a contract's UI is never only carried along" in r.stdout, r.stdout
    assert rel


def test_a_backend_branch_owes_nothing(project):
    out = project
    _plan(out, "design-contract: n/a — backend only")
    _commit(out, "server/api.py")
    r = _check(out)
    assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout


@pytest.mark.parametrize("line, finding", [
    ("- viewports:", "`viewports` is empty"),
    ("- colours: red", "unknown ui-check axis `colours`"),
    ("- themes: again", "`themes` twice"),
    ("- viewports: inherited", "`viewports: inherited`, but no registry names a default"),
])
def test_each_axis_is_answered_once_and_known(project, line, finding):
    out = project
    block = BLOCK.replace("- viewports: 320, 1440\n", "") if "viewports" in line else BLOCK
    block = block.rstrip("\n") + "\n" + line + "\n"
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + block)
    _commit(out)
    r = _check(out)
    assert r.returncode == 1 and finding in r.stdout, r.stdout


def test_a_missing_axis_is_named(project):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace("- states: loading, empty, error, unknown\n", ""))
    _commit(out)
    r = _check(out)
    assert r.returncode == 1 and "ui-check has no `states` line" in r.stdout, r.stdout


def test_rules_name_an_existing_file_and_a_declared_source(project):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace("`docs/design/rules.md`", "`docs/nope.md`"))
    _commit(out)
    assert "`rules` names no existing file" in _check(out).stdout
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace(
        "- rules: `docs/design/rules.md` — reused the row; no deviation", "- rules: inherited"))
    _commit(out)
    assert "`rules` cannot be inherited" in _check(out).stdout
    # with rule_sources, rules must cite one of them, and n/a is a finding
    _write(out, "docs/design/ui-handwerk.md")
    _write(out, "docs/process/design-contracts/web.json",
           _registry(rule_sources=["docs/design/ui-handwerk.md"], defaults={"viewports": "320, 1440"}))
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK)
    _commit(out)
    assert "cites none of the project's rule sources" in _check(out).stdout
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace(
        "- rules: `docs/design/rules.md` — reused the row; no deviation", "- rules: n/a — none apply"))
    _commit(out)
    assert "`rules: n/a`, but the project names its UI rules" in _check(out).stdout
    good = BLOCK.replace("`docs/design/rules.md`", "`docs/design/ui-handwerk.md`").replace(
        "- viewports: 320, 1440", "- viewports: inherited")
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + good)
    _commit(out)
    r = _check(out)
    assert r.returncode == 0, r.stdout


def test_a_block_in_a_fence_or_a_comment_counts_for_nothing(project):
    out = project
    for wrapped in (f"```\n{BLOCK}```\n", f"<!--\n{BLOCK}-->\n"):
        _plan(out, "design-contract: web\n\n" + TRACE + "\n" + wrapped)
        _commit(out)
        r = _check(out)
        assert r.returncode == 1 and "no `ui-check:` block" in r.stdout, (wrapped, r.stdout)


def test_ui_is_known_from_areas_or_registry_paths_and_nothing_declared_is_a_note(project):
    out = project
    _plan(out, "design-contract: n/a — backend only")
    _commit(out, "web/page.tsx")  # registry paths alone
    assert "the branch changes UI paths" in _check(out).stdout
    # nothing declared anywhere: a note, and no finding
    _git(out, "rm", "-q", "docs/process/design-contracts/web.json", "docs/process/testing.local.json")
    _git(out, "commit", "-qm", "undeclare")
    _git(out, "push", "-q", "origin", "HEAD:main")
    _plan(out, "design-contract: n/a — backend only", name="2026-11-04-next.md")
    _commit(out, "web/page.tsx")
    r = _check(out)
    assert r.returncode == 0 and "no UI paths declared" in r.stdout, r.stdout
    _write(out, "docs/process/testing.local.json", json.dumps({"areas": {"ui": []}}))
    _commit(out)
    r = _check(out)
    assert r.returncode == 0 and "no UI paths declared" not in r.stdout, r.stdout


def test_spec_kit_and_archived_plans_are_bound_old_ones_are_not(project):
    out = project
    _write(out, ".process-work/plans/2026-01-01-old.md", "# old\n\ntier: 2\nissue: #2\n\ndesign-contract: web\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "old plan")
    _git(out, "push", "-q", "origin", "HEAD:main")
    _git(out, "commit", "-q", "--allow-empty", "-m", "tip")
    assert _check(out).returncode == 0  # at the ref already: history
    _write(out, "specs/007-x/plan.md", "# Plan\n\ntier: 2\nissue: #3\n\ndesign-contract: web\n\n" + TRACE)
    _write(out, ".process-work/plans/archive/2026-11-02-y.md", "# y\n\ntier: 2\nissue: #4\n\ndesign-contract: web\n")
    _commit(out)
    r = _check(out)
    assert "specs/007-x/plan.md: no `ui-check:` block" in r.stdout, r.stdout
    assert "archive/2026-11-02-y.md: no `ui-check:` block" in r.stdout, r.stdout


def test_two_surfaces_need_two_blocks(project):
    out = project
    _write(out, "docs/process/design-contracts/ios.json", json.dumps(
        {"surface": "ios", "contract": "docs/design/ios.md", "status": "draft", "pin": "x",
         "id_prefixes": ["I"], "paths": ["ios/**"]}))
    _plan(out, "design-contract: web\ndesign-contract: ios\n\n" + TRACE + "\n" + BLOCK.replace("ui-check:", "ui-check web:"))
    _commit(out)
    r = _check(out)
    assert r.returncode == 1 and "declares ios but has no `ui-check ios:` block" in r.stdout, r.stdout


# --- mode: observing by default, armed by restore -----------------------------------

def test_ui_check_runs_without_a_module_key_and_observes_by_default(project):
    out = project
    r = subprocess.run([sys.executable, "scripts/process/gate_runner.py", "--list"], cwd=out,
                       capture_output=True, text=True, env=_env())
    assert "ui-check" in r.stdout.split(), r.stdout
    r = _modes(out, "status")
    assert "ui-check" in r.stdout and "shadow" in r.stdout and "template-default" in r.stdout, r.stdout


def test_a_project_gate_named_ui_check_keeps_its_mode(project):
    out = project
    _write(out, "scripts/own.py", "import sys; sys.exit(0)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({"ui-check": {"module": None, "command": ["scripts/own.py"]}}))
    _commit(out)
    r = _modes(out, "status")
    assert "ui-check" not in r.stdout, r.stdout  # no record, no default: it blocks


def test_dropping_a_local_ui_check_needs_a_record(project):
    out = project
    _write(out, "scripts/own.py", "import sys; sys.exit(0)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({"ui-check": {"module": None, "command": ["scripts/own.py"]}}))
    _commit(out)
    _git(out, "push", "-q", "origin", "HEAD:main")
    _write(out, "docs/process/gates.local.json", "{}")
    _commit(out)
    r = _modes(out, "check")
    assert r.returncode == 1 and "record the handover" in r.stdout, r.stdout
    assert _modes(out, "restore", "ui-check", "--reason", "keep it blocking").returncode == 0
    r = _modes(out, "check")
    assert r.returncode == 0 and "handover" not in r.stdout, r.stdout
    assert "ui-check" in _modes(out, "status").stdout and "block" in _modes(out, "status").stdout


def test_the_sentinel_leaves_observed_gates_alone_on_a_breached_guardrail(project):
    out = project
    _write(out, "scripts/bad.py", "import sys; sys.exit(1)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({
        "bad": {"module": None, "command": ["scripts/bad.py"]},
        "new": {"module": None, "command": ["scripts/bad.py"]}}))
    _write(out, "docs/process/optimization.local.json", json.dumps({"guardrails": {
        "limits": [{"name": "escapes", "metric": "regressions", "max": 0, "window_days": 30}]}}))
    _commit(out)
    _modes(out, "weaken", "bad", "--to", "off", "--decision", "owner: one")
    _modes(out, "weaken", "new", "--to", "shadow", "--observe", "--decision", "owner: count it first")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "fix: crash\n\nRegression-of: #12")
    _git(out, "push", "-q", "origin", "HEAD:main")
    r = _modes(out, "sentinel")
    restored = [ln.split()[2] for ln in r.stdout.splitlines() if ln.startswith("gate-modes: restored")]
    assert restored == ["bad"], r.stdout  # ui-check (template default) and `new` keep observing


def test_after_restore_a_finding_blocks(project):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE)
    _commit(out)
    r = subprocess.run([sys.executable, "scripts/process/gate_runner.py"], cwd=out,
                       capture_output=True, text=True, env=_env())
    assert "ui-check failed in shadow mode" in r.stderr and "restore ui-check` arms it" in r.stderr, r.stderr
    assert "ui-check" not in r.stdout.split("FAILED gates:")[-1] if "FAILED gates:" in r.stdout else True
    _modes(out, "restore", "ui-check", "--reason", "armed")
    r = subprocess.run([sys.executable, "scripts/process/gate_runner.py"], cwd=out,
                       capture_output=True, text=True, env=_env())
    assert r.returncode == 1 and "ui-check" in r.stdout.split("FAILED gates:")[-1], r.stdout


# --- visibility ------------------------------------------------------------------------

def test_the_bundle_and_digest_show_the_block_and_every_opt_out(project):
    out = project
    code = ("import sys; sys.path.insert(0, 'scripts/process'); import check_ui; from pathlib import Path; "
            "print('\\n'.join(check_ui.summary(Path('.'), {"
            "'a.md': open(sys.argv[1]).read(), 'b.md': open(sys.argv[2]).read()})))")
    a = _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK, name="a.md")
    b = _plan(out, "ui-check: n/a — only the label", name="b.md")
    r = subprocess.run([sys.executable, "-c", code, a, b], cwd=out, capture_output=True, text=True, env=_env())
    assert "`a.md` ui-check: 9 axes, 0 n/a, 0 inherited; rules: `docs/design/rules.md`" in r.stdout, r.stdout + r.stderr
    assert "ui-check **n/a** — only the label" in r.stdout, r.stdout


# --- refute v2.84 ------------------------------------------------------------------

def test_wrapped_axis_lines_continue_the_axis(project):
    out = project
    wrapped = BLOCK.replace("- navigation: in from the list, back to it with the selection kept",
                            "- navigation: in from the list,\n  back to it with the selection kept: and\n  the filter")
    wrapped = wrapped.replace("- rules: `docs/design/rules.md` — reused the row; no deviation",
                              "- rules: `docs/design/rules.md:12` — reused the row;\n  no deviation")
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + wrapped)
    _commit(out)
    r = _check(out)
    assert r.returncode == 0, r.stdout


def test_a_header_then_a_blank_line_then_the_list_is_one_block(project):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace("ui-check:\n", "**ui-check:**\n\n"))
    _commit(out)
    assert _check(out).returncode == 0


def test_a_header_with_no_axes_is_named_at_its_own_line(project):
    out = project
    rel = _plan(out, "design-contract: web\n\n" + TRACE + "\nui-check:\n\nsome prose\n")
    _commit(out)
    r = _check(out)
    line = (out / rel).read_text().splitlines().index("ui-check:") + 1
    assert f"{rel}:{line}: `ui-check:` with no axis line" in r.stdout, r.stdout


def test_a_commented_skeleton_or_fenced_example_does_not_disturb_the_real_block(project):
    out = project
    for before in (f"<!--\n{BLOCK}-->\n\n", f"```\n{BLOCK}```\n\n", "<!-- inline --> note\n\n"):
        _plan(out, "design-contract: web\n\n" + TRACE + "\n" + before + BLOCK)
        _commit(out)
        r = _check(out)
        assert r.returncode == 0, (before, r.stdout)


def test_a_block_in_indented_code_counts_for_nothing(project):
    out = project
    indented = "\n".join("    " + ln for ln in BLOCK.splitlines())
    _plan(out, "design-contract: web\n\n" + TRACE + "\nAn example:\n\n" + indented + "\n")
    _commit(out)
    r = _check(out)
    assert "no `ui-check:` block" in r.stdout, r.stdout


@pytest.mark.parametrize("cite, ok", [
    ("`docs/design/rules.md:12`", True),
    ("`docs/design/rules.md#reuse`", True),
    ("[UI rules](docs/design/rules.md)", True),
    ("`/etc/hostname`", False),
    ("`../../../../../../etc/hostname`", False),
])
def test_rules_accept_the_usual_citations_and_nothing_outside_the_repository(project, cite, ok):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace("`docs/design/rules.md`", cite))
    _commit(out)
    r = _check(out)
    assert (r.returncode == 0) is ok, (cite, r.stdout)


def test_one_contract_answered_in_another_surfaces_block_is_a_finding(project):
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace("ui-check:", "ui-check ios:"))
    _commit(out)
    r = _check(out)
    assert "declares web but has no `ui-check web:` block" in r.stdout, r.stdout


def test_observe_is_refused_for_a_gate_that_blocked(project):
    out = project
    # a template gate blocked from its first run
    r = _modes(out, "weaken", "design-contracts", "--to", "shadow",
               "--observe", "--decision", "owner: try")
    assert r.returncode == 1 and "never blocked" in r.stderr, r.stderr
    # ui-check, once restored, has blocked: observing again is refused
    assert _modes(out, "restore", "ui-check", "--reason", "armed").returncode == 0
    r = _modes(out, "weaken", "ui-check", "--to", "shadow", "--observe", "--decision", "owner: back")
    assert r.returncode == 1 and "never blocked" in r.stderr, r.stderr


def test_a_local_gate_main_added_after_the_fork_is_no_handover(project):
    out = project
    _git(out, "checkout", "-q", "-b", "later", "main")
    _write(out, "scripts/own.py", "import sys; sys.exit(0)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({"ui-check": {"module": None, "command": ["scripts/own.py"]}}))
    _commit(out)
    _git(out, "push", "-q", "origin", "HEAD:main")
    _git(out, "checkout", "-q", "feature")
    r = _modes(out, "check")
    assert "handover" not in r.stdout, r.stdout


def test_a_local_gate_only_on_the_ref_keeps_the_default_off(project):
    out = project
    _write(out, "scripts/own.py", "import sys; sys.exit(0)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({"ui-check": {"module": None, "command": ["scripts/own.py"]}}))
    _commit(out)
    _git(out, "push", "-q", "origin", "HEAD:main")
    _write(out, "docs/process/gates.local.json", "{}")
    _commit(out)
    result = _modes(out, "status", "ui-check")
    assert result.returncode == 0, result.stderr
    [line] = [line for line in result.stdout.splitlines() if line.strip().startswith("ui-check ")]
    assert "block" in line and "template-default" not in line, line


def test_always_is_no_module_name(project):
    out = project
    code = ("import sys; sys.path.insert(0, 'scripts/process'); import gate_runner; "
            "print('always' in gate_runner.KNOWN_MODULES)")
    r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True, env=_env())
    assert r.stdout.strip() == "False", r.stdout + r.stderr


def test_the_bundle_keeps_the_d8_hint_beside_a_ui_check_opt_out(project):
    out = project
    (out / "docs/process/design-contracts/web.json").unlink()  # no contract: the bare D8 case
    rel = _plan(out, "ui-check: n/a — only the label")
    code = ("import sys; sys.path.insert(0, 'scripts/process'); import make_review_bundle as m; "
            "from pathlib import Path; print(m._ui_evidence(Path('.'), None, [Path(sys.argv[1])]))")
    r = subprocess.run([sys.executable, "-c", code, rel], cwd=out, capture_output=True, text=True, env=_env())
    assert "no screenshots" in r.stdout and "ui-check **n/a** — only the label" in r.stdout, r.stdout + r.stderr


def test_a_project_axis_with_a_hyphen_is_read(project):
    out = project
    _write(out, "docs/process/design-contracts/web.json", _registry(extra_axes=["dark-mode"]))
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + BLOCK.replace(
        "- themes: light, dark\n", "- themes: light, dark\n- dark-mode: contrast checked\n"))
    _commit(out)
    r = _check(out)
    assert r.returncode == 0, r.stdout


# --- code review round 2 -------------------------------------------------------------

def test_a_line_fold_does_not_honour_is_no_handover_record(project):
    out = project
    _write(out, "scripts/own.py", "import sys; sys.exit(0)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({"ui-check": {"module": None, "command": ["scripts/own.py"]}}))
    _commit(out)
    _git(out, "push", "-q", "origin", "HEAD:main")
    _write(out, "docs/process/gates.local.json", "{}")
    _write(out, "docs/process/gate-changes.local.jsonl",
           json.dumps({"gate": "ui-check", "action": "weaken", "to": "shadow", "decision": "no owner"}) + "\n")
    _commit(out)
    r = _modes(out, "check")
    assert "record the handover" in r.stdout, r.stdout


def test_two_blocks_for_one_surface_count_together(project):
    out = project
    first, second = BLOCK.split("- states:")
    _plan(out, "design-contract: web\n\n" + TRACE + "\n" + first + "\nprose between\n\nui-check:\n- states:" + second)
    _commit(out)
    r = _check(out)
    assert r.returncode == 0, r.stdout


def test_a_tab_indented_example_is_code(project):
    out = project
    tabbed = "\n".join("\t" + ln for ln in BLOCK.splitlines())
    _plan(out, "design-contract: web\n\n" + TRACE + "\nAn example:\n\n" + tabbed + "\n")
    _commit(out)
    assert "no `ui-check:` block" in _check(out).stdout


def test_a_shallow_clone_without_a_fork_point_refuses(project, tmp_path):
    """v2.86 (#302): ui-check, like plan-structure, never passes a branch it cannot range."""
    out = project
    _plan(out, "design-contract: web\n\n" + TRACE)
    _commit(out)
    _git(out, "checkout", "-q", "main")
    _write(out, "m.txt", "main moves on\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "main moves on")  # the fork is no longer main's tip
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-single-branch", "-b", "feature",
                    f"file://{out}", str(shallow)], check=True, env=_env())
    r = subprocess.run([sys.executable, "scripts/process/check_ui.py", "."], cwd=shallow,
                       capture_output=True, text=True, env=_env())
    assert r.returncode == 1 and "git fetch --unshallow" in r.stdout, r.stdout + r.stderr


# --- v2.93 B1: one list of the registry entry's keys -----------------------------------

def test_the_registry_key_list_knows_the_seed_and_every_key_this_gate_reads(project):
    """The design-contracts gate notes unknown entry keys from `check_ui.REGISTRY_KEYS`:
    a key the seed ships or this gate reads must never read as a typo."""
    code = ("import sys, json; sys.path.insert(0, 'scripts/process'); import check_ui; "
            "from pathlib import Path; "
            "seed = json.load(open('docs/process/design-contracts/surface.example.json')); "
            "read = {k for r in check_ui.registries(Path('.')) for k in r}; "
            "known = set(check_ui.REGISTRY_KEYS); "
            "print(sorted((set(seed) | read | {'state_catalogue', '_comment'}) - known))")
    r = subprocess.run([sys.executable, "-c", code], cwd=project, capture_output=True, text=True, env=_env())
    assert r.returncode == 0 and r.stdout.strip() == "[]", r.stdout + r.stderr


def test_docs_no_ui_trigger_and_no_cross_surface_extra_axes(project):
    """P9.3 (AC-12): non-UI docs/lockfiles under a UI path do not trigger ui-check,
    an undeclared surface does not bleed another surface's extra_axes, and relative
    paths in `rules:` normalize cleanly."""
    out = project
    # 1. Docs-only change under web/** must NOT require a ui-check block
    _plan(out, "Just updating frontend docs.\n")
    _commit(out, "web/README.md", "web/package.json")
    r = _check(out)
    assert r.returncode == 0 and "no `ui-check:` block" not in r.stdout, r.stdout

    # 2. Add an ios surface with extra_axes; a plan without design-contract touching app/ui/**
    # must NOT require ios's extra_axes, and relative rules path `./docs/design/rules.md` passes.
    _write(out, "docs/process/design-contracts/ios.json", json.dumps({
        "surface": "ios", "contract": "docs/design/ios.md", "status": "draft",
        "pin": "x", "id_prefixes": ["I"], "paths": ["ios/**"],
        "extra_axes": ["dynamic-type"],
    }))
    rel_block = BLOCK.replace("`docs/design/rules.md`", "`./docs/design/rules.md`")
    _plan(out, rel_block)
    _commit(out, "app/ui/button.tsx")
    r2 = _check(out)
    assert r2.returncode == 0 and "dynamic-type" not in r2.stdout, r2.stdout


# --- v2.109: opt-in UI hygiene (`ui-hygiene.local.json`) & consumer blast-radius ---

def _commit_main(out: Path, *paths: tuple[str, str]) -> None:
    _git(out, "checkout", "-q", "main")
    for rel, content in paths:
        _write(out, rel, content)
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "main update")
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "-B", "feature", "main")


def test_v2109_ui_hygiene_absent_is_zero_noise_on_tier1(project):
    """Without `docs/process/ui-hygiene.local.json`, Tier 1 branches produce zero findings."""
    out = project
    _write(out, "app/ui/page.tsx",
           'export const P = () => <div style={{color: "#ff0000"}} dangerouslySetInnerHTML={{__html: "x"}} />;\n')
    _commit(out)
    r = _check(out)
    assert r.returncode == 0 and "ui-hygiene" not in r.stdout, r.stdout


def test_v2109_ui_hygiene_tier1_color_literals_sinks_catalog_and_shared_guard(project):
    """Opt-in `ui-hygiene.local.json` enforces raw colors, raw HTML sinks, single-owner
    component catalog, and `require_plan_for_shared` even on Tier 1 (planless) branches."""
    out = project
    hygiene = {
        "token_owners": ["src/styles/tokens.css"],
        "token_allowlist": ["src/legacy/**"],
        "component_dirs": ["src/components/ui/**"],
        "component_catalog": "docs/design/components.md",
        "require_plan_for_shared": True,
        "check_color_literals": True,
        "check_raw_sinks": True,
    }
    _commit_main(
        out,
        ("docs/process/testing.local.json", json.dumps({"areas": {"ui": ["src/**"]}})),
        ("docs/process/ui-hygiene.local.json", json.dumps(hygiene)),
        ("docs/design/components.md", "# Components\n\n- Button (`src/components/ui/Button.tsx`)\n"),
        ("src/styles/tokens.css", ":root { --brand: #112233; }\n"),
        ("src/components/ui/Button.tsx", "export const Button = () => <button />;\n"),
    )

    # Allowed patterns on Tier 1: token_owners exempt from colors (only hits shared guard if touched),
    # token_allowlist, rgb(var(--...)), URLs, href="#abc", HTML entities, pure comments, tests/stories
    _write(out, "src/legacy/old.tsx", 'export const Old = () => <div style={{color: "#ff0000"}} />;\n')
    _write(out, "src/pages/Clean.tsx",
           "// #ff0000 in comment\n"
           "/* #abcdef */\n"
           "export const Clean = () => (\n"
           '  <a href="#abc" data-url="https://example.com/#fff" title="Issue #123 &#123;">\n'
           '    <span style={{ color: "rgb(var(--brand))" }}>ok</span>\n'
           "  </a>\n"
           ");\n")
    _write(out, "src/pages/Clean.test.tsx", 'const c = "#ff0000"; const x = el.innerHTML;\n')
    _commit(out)
    r_ok = _check(out)
    assert r_ok.returncode == 0, r_ok.stdout

    # Dynamic Next.js route `[id]` with Tailwind raw color + inline comment bypass attempt + raw HTML sink
    _write(out, "src/app/users/[id]/page.tsx",
           'export const Page = () => (\n'
           '  /* ok */ <div className="bg-[#ff0000]" dangerouslySetInnerHTML={{ __html: "x" }} />\n'
           ");\n")
    # Unlisted new shared component + shared primitive edit on Tier 1
    _write(out, "src/components/ui/Dialog.tsx", "export const Dialog = () => <dialog />;\n")
    _write(out, "src/components/ui/Dialog.test.tsx", "export const t = 1;\n")
    _write(out, "src/components/ui/index.ts", "export * from './Dialog';\n")
    _commit(out)
    r_bad = _check(out)
    assert r_bad.returncode == 1, r_bad.stdout
    assert "src/app/users/[id]/page.tsx" in r_bad.stdout
    assert "raw color literal `#ff0000`" in r_bad.stdout
    assert "raw HTML sink `dangerouslySetInnerHTML`" in r_bad.stdout
    assert "src/components/ui/Dialog.tsx: new shared component is not listed" in r_bad.stdout
    assert "Dialog.test.tsx" not in r_bad.stdout
    assert "index.ts: new shared component" not in r_bad.stdout
    assert "without a bound Tier 2+ plan" in r_bad.stdout

    # Moving a page file INTO component_dirs is also caught as a new shared component (--no-renames)
    _commit_main(
        out,
        ("src/pages/Widget.tsx", "export const Widget = () => <div />;\n"),
    )
    _git(out, "mv", "src/pages/Widget.tsx", "src/components/ui/Widget.tsx")
    _git(out, "commit", "-qm", "refactor: move Widget into shared ui")
    r_mv = _check(out)
    assert r_mv.returncode == 1 and "src/components/ui/Widget.tsx: new shared component is not listed" in r_mv.stdout

    # Once a bound Tier 2 plan + catalog entry exist (and no raw colors), sink + shared edit pass!
    _write(out, "docs/design/components.md",
           "# Components\n\n- Button\n- Widget (`src/components/ui/Widget.tsx`)\n")
    _write(out, "src/pages/Rich.tsx",
           'export const Rich = () => <div dangerouslySetInnerHTML={{ __html: "safe" }} />;\n')
    _plan(out, BLOCK.replace("`docs/design/rules.md`", "`docs/design/components.md`"))
    _commit(out)
    r_t2 = _check(out)
    assert r_t2.returncode == 0, r_t2.stdout


def test_v2109_ui_hygiene_ref_floor_trust_boundary_and_fail_closed_config(project, tmp_path):
    """Deleting or weakening `ui-hygiene.local.json` on a branch never bypasses main's floor;
    `token_paths` never disables `check_raw_sinks` on `component_dirs`; bad/escaping config fails closed."""
    out = project
    hygiene = {
        "token_owners": ["src/styles/tokens.css"],
        "token_paths": ["src/styles/**"],
        "component_dirs": ["src/components/ui/**"],
        "require_plan_for_shared": True,
        "check_color_literals": True,
        "check_raw_sinks": True,
    }
    _commit_main(
        out,
        ("docs/process/testing.local.json", json.dumps({"areas": {"ui": ["src/**"]}})),
        ("docs/process/ui-hygiene.local.json", json.dumps(hygiene)),
        ("src/components/ui/Button.tsx", "export const Button = () => <button />;\n"),
    )

    # 1. `check_raw_sinks` still fires on `component_dirs` even when `token_paths` is scoped to `src/styles/**`
    # AND deleting `ui-hygiene.local.json` on the branch does NOT disable main's floor!
    (out / "docs/process/ui-hygiene.local.json").unlink()
    _write(out, "src/components/ui/Button.tsx",
           'export const Button = () => <button dangerouslySetInnerHTML={{__html: "x"}} />;\n')
    _commit(out)
    r_del = _check(out)
    assert r_del.returncode == 1
    assert "raw HTML sink `dangerouslySetInnerHTML`" in r_del.stdout
    assert "without a bound Tier 2+ plan" in r_del.stdout

    # 2. Weakening booleans or adding feature files to token_owners / token_allowlist on branch fails
    _write(out, "docs/process/ui-hygiene.local.json", json.dumps({
        "token_owners": ["src/styles/tokens.css", "src/styles/hack.css"],
        "token_allowlist": ["**"],
        "component_dirs": [],
        "require_plan_for_shared": False,
        "check_color_literals": False,
        "check_raw_sinks": False,
    }))
    _write(out, "src/styles/hack.css", ".x { color: #123456; }\n")
    _commit(out)
    r_weak = _check(out)
    assert r_weak.returncode == 1
    assert "raw color literal `#123456`" in r_weak.stdout
    assert "raw HTML sink `dangerouslySetInnerHTML`" in r_weak.stdout
    assert "without a bound Tier 2+ plan" in r_weak.stdout

    # 3. GATE_FILES includes docs/process/ui-hygiene.local.json
    code = ("import sys; sys.path.insert(0, 'scripts/process'); import check_review; "
            "assert check_review.is_gate_path('docs/process/ui-hygiene.local.json')")
    assert subprocess.run([sys.executable, "-c", code], cwd=out, env=_env()).returncode == 0

    # 4. Malformed config & symlink escape fail closed
    outside = tmp_path / "outside.json"
    outside.write_text('{"check_color_literals": false}\n', encoding="utf-8")
    for bad_setup in (
        lambda: _write(out, "docs/process/ui-hygiene.local.json", "{not json"),
        lambda: _write(out, "docs/process/ui-hygiene.local.json", '{"unknown_key": true}'),
        lambda: _write(out, "docs/process/ui-hygiene.local.json", '{"component_catalog": "../outside.json"}'),
        lambda: ((out / "docs/process/ui-hygiene.local.json").unlink(),
                 (out / "docs/process/ui-hygiene.local.json").symlink_to(outside)),
    ):
        bad_setup()
        r_err = _check(out)
        assert r_err.returncode == 1, r_err.stdout


def test_v2109_consumer_blast_radius_counts_direct_barrel_and_css_imports(project):
    """`hygiene_bundle_lines` counts direct, side-effect CSS, and multi-line named/type
    barrel imports while ignoring self and test/story files."""
    out = project
    _commit_main(
        out,
        ("docs/process/ui-hygiene.local.json", json.dumps({
            "token_owners": ["src/styles/tokens.css"],
            "component_dirs": ["src/components/ui/**"],
        })),
        ("src/styles/tokens.css", ":root { --brand: #112233; }\n"),
        ("src/components/ui/Dialog.tsx", "export const Dialog = () => <dialog />;\n"),
        ("src/components/ui/Dialog.test.tsx", "import { Dialog } from './Dialog';\n"),
        ("src/pages/Home.tsx", "import { Dialog } from '../components/ui/Dialog';\nimport '../styles/tokens.css';\n"),
        ("src/pages/Settings.tsx", "import type {\n  Dialog,\n} from '@/components/ui';\n"),
    )
    _write(out, "src/components/ui/Dialog.tsx", "export const Dialog = () => <dialog open />;\n")
    _write(out, "src/styles/tokens.css", ":root { --brand: #223344; }\n")
    _write(out, "src/components/ui/Toast.tsx", "export const Toast = () => <div />;\n")
    _commit(out)

    code = (
        "import json, sys; from pathlib import Path; sys.path.insert(0, 'scripts/process'); "
        "import check_ui; print(json.dumps(check_ui.hygiene_bundle_lines(Path('.'), 'main')))"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True, env=_env())
    assert r.returncode == 0, r.stderr
    lines = json.loads(r.stdout)
    joined = "\n".join(lines)
    assert "New shared component(s): `src/components/ui/Toast.tsx`" in joined
    assert "Blast radius `src/components/ui/Dialog.tsx`: 2 consumer(s)" in joined
    assert "`src/pages/Home.tsx`" in joined and "`src/pages/Settings.tsx`" in joined
    assert "Dialog.test.tsx" not in joined
    assert "Blast radius `src/styles/tokens.css`: 1 consumer(s) — `src/pages/Home.tsx`" in joined


def test_v2109_ui_hygiene_r1_refutation_hardening(project, tmp_path):
    """Covers all R1 code-review & refutation breaks:
    - branch setting `token_paths` cannot narrow main's default `ui_set` color scope
    - paths with spaces (`src/My Screen.tsx`) are inspected
    - hunk-aware diff parser resists `++ /dev/null`, `++ b/fake.tsx`, `++ c;`, and `diff.noprefix=true`
    - quote-aware comment stripper catches sinks/colors after `"a // b"`, `*/`, `-->`, `"/*"`, `* 2;`
    - criss-cross merge fails closed via `process_git.fork_point`
    - symlink loop does not crash `check_ui` or `_find_consumers`
    - malformed `ui-hygiene.local.json` fails closed even when `ref is None`."""
    out = project
    _commit_main(
        out,
        ("docs/process/testing.local.json", json.dumps({"areas": {"ui": ["src/**"]}})),
        ("docs/process/ui-hygiene.local.json", json.dumps({
            "token_owners": ["src/styles/tokens.css"],
            "component_dirs": ["src/components/ui/**"],
            "check_color_literals": True,
            "check_raw_sinks": True,
        })),
        ("src/components/ui/Button.tsx", "export const Button = () => <button />;\n"),
    )

    # 1. Branch narrows token_paths to nonexistent/** -> main's ui_set color floor STILL holds!
    _write(out, "docs/process/ui-hygiene.local.json", json.dumps({
        "token_owners": ["src/styles/tokens.css"],
        "token_paths": ["nonexistent/**"],
        "component_dirs": ["src/components/ui/**"],
        "check_color_literals": True,
        "check_raw_sinks": True,
    }))
    # 2. Space in filename + negative hsl hue
    _write(out, "src/My Screen.tsx",
           'export const S = () => <div style={{ color: "hsl(-120, 50%, 50%)" }} />;\n')
    # 3. Diff header spoofing (`++ /dev/null`, `++ b/fake.tsx`, `++ c;`) + quote-aware comment bypasses
    _write(out, "src/Spoof.tsx",
           "export const s = `\n"
           "++ /dev/null\n"
           "++ b/fake.tsx\n"
           "`;\n"
           '++ c; const col1 = "#112233";\n'
           'const s2 = "a // b"; el.innerHTML = raw;\n'
           '*/ const col2 = "#445566";\n'
           '--> <div v-html="x" />\n'
           'const a = "/*"; el.outerHTML = raw; /* end */\n'
           "* 2; el.insertAdjacentHTML('beforeend', raw);\n")
    _commit(out)

    # 4. Also enable `diff.noprefix=true` in local git config
    _git(out, "config", "diff.noprefix", "true")
    r = _check(out)
    _git(out, "config", "--unset", "diff.noprefix")
    assert r.returncode == 1, r.stdout
    assert "src/My Screen.tsx:1: raw color literal `hsl(-120`" in r.stdout
    assert "src/Spoof.tsx:5: raw color literal `#112233`" in r.stdout
    assert "src/Spoof.tsx:6: raw HTML sink `.innerHTML`" in r.stdout
    assert "src/Spoof.tsx:7: raw color literal `#445566`" in r.stdout
    assert "src/Spoof.tsx:8: raw HTML sink `v-html`" in r.stdout
    assert "src/Spoof.tsx:9: raw HTML sink `.outerHTML`" in r.stdout
    assert "src/Spoof.tsx:10: raw HTML sink `.insertAdjacentHTML(`" in r.stdout

    # 5. Symlink loop in tracked files does not crash `_find_consumers` or `check_ui`
    _git(out, "checkout", "-q", "-B", "feature", "main")
    (out / "src/loop_a.tsx").symlink_to("loop_b.tsx")
    (out / "src/loop_b.tsx").symlink_to("loop_a.tsx")
    _write(out, "src/components/ui/Button.tsx", "export const Button = () => <button>ok</button>;\n")
    _commit(out)
    code = (
        "import sys; from pathlib import Path; sys.path.insert(0, 'scripts/process'); "
        "import check_ui; lines = check_ui.hygiene_bundle_lines(Path('.'), 'main'); "
        "assert any('Blast radius `src/components/ui/Button.tsx`' in ln for ln in lines), lines"
    )
    assert subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True,
                          env=_env()).returncode == 0

    # 6. Criss-cross merge fails closed (via process_git.fork_point)
    _git(out, "checkout", "-q", "-B", "feature", "main")
    _write(out, "src/a.tsx", "export const a = 1;\n")
    _commit(out)
    feat_sha = _git(out, "rev-parse", "HEAD").strip()
    _git(out, "checkout", "-q", "main")
    _write(out, "src/b.tsx", "export const b = 1;\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "main b")
    main_sha = _git(out, "rev-parse", "HEAD").strip()
    _git(out, "merge", "-q", "--no-ff", "-m", "main takes feat", feat_sha)
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-ff", "-m", "feat takes main", main_sha)
    r_cc = _check(out)
    assert r_cc.returncode == 1 and "merge bases" in r_cc.stdout, r_cc.stdout

    # 7. Malformed ui-hygiene.local.json fails closed even when `ref is None` (repo without remote/main)
    solo = tmp_path / "solo"
    solo.mkdir()
    _git(solo, "init", "-q", "-b", "work")
    _git(solo, "config", "user.email", "t@t")
    _git(solo, "config", "user.name", "t")
    _write(solo, "docs/process/ui-hygiene.local.json", "{bad json")
    _git(solo, "add", "-A")
    _git(solo, "commit", "-qm", "init")
    r_solo = subprocess.run([sys.executable, str(out / "scripts/process/check_ui.py"), "."],
                            cwd=solo, capture_output=True, text=True, env=_env())
    assert r_solo.returncode == 1 and "invalid JSON" in r_solo.stdout, r_solo.stdout





def test_ui_hygiene_reads_urls_plain_css_and_odd_line_breaks(project):
    """A URL's `//` is no comment, plain CSS has no `//` comments, and a lone CR or U+2028
    inside an added line does not skew the hunk count (review of v2.109's scanner)."""
    out = project
    _commit_main(
        out,
        ("docs/process/testing.local.json", json.dumps({"areas": {"ui": ["src/**"]}})),
        ("docs/process/ui-hygiene.local.json", json.dumps(
            {"token_owners": ["src/styles/tokens.css"], "check_color_literals": True,
             "check_raw_sinks": True})),
    )
    _write(out, "src/pages/a.css", ".a{background:url(//cdn.x/y.png) no-repeat #ff0000}\n")
    _write(out, "src/pages/V.vue", '<template><div>see http://x</div><div v-html="raw"></div></template>\n')
    _write(out, "src/pages/c.js", 'path = s.replace(/\\/\\//g, "/"); el.innerHTML = raw;\n')
    _write(out, "src/pages/W.vue", '<template><a href=//x.org>x</a><div v-html="raw"></div></template>\n')
    _write(out, "src/pages/b.css", "/* note   */\n.c{content:'a\rb'}\n.d{color:#00ff00}\n")
    _commit(out)
    r = _check(out)
    assert r.returncode == 1, r.stdout
    assert "src/pages/a.css" in r.stdout and "#ff0000" in r.stdout
    assert "src/pages/V.vue" in r.stdout and "v-html" in r.stdout
    assert "src/pages/b.css:3" in r.stdout and "#00ff00" in r.stdout
    assert "src/pages/c.js" in r.stdout and "innerHTML" in r.stdout    # a regex's `//`
    assert "src/pages/W.vue" in r.stdout                                # an unquoted `href=//`
