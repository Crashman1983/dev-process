"""V-a module rendering and real Copier upgrades."""
import json
import shutil

import copier
import pytest
import yaml

from _helpers import git, init_repo, run_py

DOC = "docs/process/modules/live-preview.md"
CONFIG = "docs/process/live-preview.example.json"
SCRIPT = "scripts/process/live.py"
SUPERVISOR = "scripts/process/live_supervise.py"
FILES = (DOC, CONFIG, SCRIPT, SUPERVISOR)


def test_module_on_ships_its_files(render_ro):
    """AC-1/27 red: supervisor does not render and the example has two workloads."""
    out = render_ro({"project_name": "d", "modules": {"live_preview": True}})
    assert all((out / rel).is_file() for rel in FILES)
    config = json.loads((out / CONFIG).read_text(encoding="utf-8"))
    workload, = config["processes"].values()
    assert workload["bind"] == "127.0.0.1"
    assert "pinned" in config["_note"]
    assert {"pass_env", "ready_timeout", "window_wait"} <= config.keys()
    off = render_ro({"project_name": "d", "modules": {"live_preview": False}})
    assert _gates(out) == _gates(off)


@pytest.mark.parametrize("modules", [{}, {"live_preview": False}], ids=["absent", "off"])
def test_module_off_or_unrecorded_ships_nothing(render_ro, modules):
    out = render_ro({"project_name": "d", "modules": modules}, raw=True)
    assert all(not (out / rel).exists() for rel in FILES)


@pytest.mark.parametrize("harness,rel", [
    ("claude", "CLAUDE.md"), ("agents_md", "AGENTS.md"),
    ("copilot", ".github/copilot-instructions.md"),
])
def test_harness_lists_the_module_doc(render_ro, harness, rel):
    data = {"project_name": "d", "harnesses": {harness: True}, "modules": {"live_preview": True}}
    assert DOC in (render_ro(data) / rel).read_text(encoding="utf-8")


def _gates(out):
    result = run_py(out / "scripts/process/gate_runner.py", "--list", cwd=out)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _update(src, tmp_path, initial):
    repo = tmp_path / "template-repo"
    shutil.copytree(src, repo)
    answers = repo / "template/.copier-answers.yml.jinja"
    config = repo / "copier.yml"
    original_answers = answers.read_text(encoding="utf-8")
    original_config = config.read_text(encoding="utf-8")
    if initial is None:
        answers.write_text(original_answers.replace(
            ", live_preview: {{ modules.live_preview | default(false) | lower }}", ""),
            encoding="utf-8")
        config.write_text(original_config.replace(", live_preview: false", ""), encoding="utf-8")
        for path in (repo / "template").rglob("*live*"):
            if path.is_file() and "modules.live_preview" in str(path.relative_to(repo)):
                path.unlink()
    init_repo(repo)
    git(repo, "tag", "9.0.0")
    dst = tmp_path / "project"
    data = {"project_name": "d", "modules": {"git_hooks": False}}
    if initial is not None:
        data["modules"]["live_preview"] = initial
    copier.run_copy(str(repo), str(dst), vcs_ref="9.0.0", data=data, defaults=True,
                    unsafe=True, quiet=True)

    def recorded():
        return yaml.safe_load((dst / ".copier-answers.yml").read_text(encoding="utf-8"))

    assert ("live_preview" in recorded()["modules"]) == (initial is not None)
    if initial is not None:
        assert recorded()["modules"]["live_preview"] is initial
    init_repo(dst)
    before = _gates(dst)
    if initial is None:
        shutil.copytree(src, repo, dirs_exist_ok=True)
    with config.open("a", encoding="utf-8") as fh:
        fh.write("# update fixture\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "template update")
    git(repo, "tag", "9.0.1")
    copier.run_update(str(dst), vcs_ref="9.0.1", defaults=True, unsafe=True,
                      quiet=True, overwrite=True, conflict="inline")
    assert recorded()["modules"]["live_preview"] is bool(initial)
    assert [rel for rel in FILES if (dst / rel).exists()] == (list(FILES) if initial else [])
    assert _gates(dst) == before


@pytest.mark.parametrize("initial", [None, False], ids=["legacy-absent", "explicit-off"])
def test_update_from_legacy_answers_keeps_it_off(_template_src, tmp_path, initial):
    _update(_template_src, tmp_path, initial)


def test_update_keeps_an_enabled_module(_template_src, tmp_path):
    _update(_template_src, tmp_path, True)


@pytest.fixture
def installed(render_ro):
    return render_ro({"project_name": "d", "modules": {"live_preview": True}})


def test_doc_tryout_uses_its_own_workflow(installed):
    """AC-1, L-T1 and L-T2 cover the rendered agent procedure."""
    doc = (installed / DOC).read_text(encoding="utf-8")
    start = doc.index("## Try-out round\n")
    end = doc.index("## During\n")
    assert doc.index("## Supervised start") < start < end
    procedure = " ".join(doc[start:end].split())
    for requirement in (
        "replaces During and Final checklist", "git symbolic-ref -q HEAD",
        "--ignore-submodules=none", "provisional Tier 1", "fonts, primitives and tokens",
        "attest_evidence.work_plan_scope", "live.py preflight",
        "git stash push --include-untracked", ":(literal)", "git stash apply <oid>",
        "Keep the stash entry", "discard simply leaves the parked try",
        "T-R11", "T-R10", "name the required tier",
    ):
        assert requirement in procedure
    milestones = (
        "ui_evidence.py fixture", "then says “keep”", "Immediately after", "follow Stop",
        "Run any deferred focused checks then", "Keep the change", "Keep the record",
        "--show-frontend-lane", "Hand off",
    )
    offsets = [procedure.index(step) for step in milestones]
    assert offsets == sorted(offsets)
    for heading in ("During", "Final checklist"):
        assert f"## {heading}\n\nFor the ordinary workflow." in doc


def test_doc_final_checklist_order(installed):
    doc = (installed / DOC).read_text(encoding="utf-8")
    final = doc.split("## Final checklist\n", 1)[1].split("\n## ", 1)[0].lower()
    milestones = ("stop the instance", "parallel plan review", "finish the ui",
                  "commit the final pairs", "last look", "live.py accept", "git commit --only",
                  "accept --check", "cross-family code review")
    offsets = [final.index(step) for step in milestones]
    assert offsets == sorted(offsets)
    assert "usability block" in final


def test_doc_states_the_procedure_rules(installed):
    doc = (installed / DOC).read_text(encoding="utf-8")
    plain = " ".join(" ".join(line.removeprefix("> ") for line in doc.splitlines()).split())
    for rule in (
        "never a production port or production data",
        "only the frontend dev server may bind the LAN, and the backend binds loopback",
        "no login through header trust or an auth bypass",
        "no secret in a committed file",
        "plain HTTP on a trusted LAN only",
        "Live edits do not wait for plan review; the plan review runs in parallel.",
        "scope question → owner → plan line, without stopping the session",
        "The acceptance record is written only on the owner's real word in this session, "
        "the same rule as `DECISION … owner:` lines. An agent never writes it from a summary, "
        "an earlier session or its own reading of a screenshot.",
        "git check-ignore",
    ):
        assert rule in plain, rule
    checklist = doc.split("## Final checklist\n", 1)[1].split("## Honesty rule", 1)[0].strip()
    _, carry, fallback = checklist.rsplit("\n\n", 2)
    carry = " ".join(carry.split())
    assert "backend-only integration merge" in carry
    assert "A rebase or cherry-pick" in carry
    assert "submodule pointers or symlinks in the record commit or between `head=` and the tree it checks" in carry
    assert fallback == (
        "Without a declared design contract, everything outside `.process-work/` and `docs/` counts as UI."
    )
    opt_in = doc.split("## Opt-in and daily check\n", 1)[1].split("\n## ", 1)[0].strip()
    last = " ".join(opt_in.rsplit("\n\n", 1)[1].split())
    assert "If the work needs a newer fork point, merge the integration branch in step 3" in last
    assert "before the last owner look in step 5" in last
    assert "#520" in last and "#455" in last
    assert doc.index("storage targets") < doc.index("Run the seed") < doc.index("synthetic.json")


def test_doc_daily_digest_sends_before_marking(installed):
    doc = " ".join((installed / DOC).read_text(encoding="utf-8").split())
    steps = (
        "`uv run scripts/process/ui_evidence.py today`",
        "`--url <tower URL>` when Tower UI runs",
        "Send any non-empty output to the owner.",
        "Only after sending, run `uv run scripts/process/ui_evidence.py today --mark`",
    )
    offsets = [doc.index(step) for step in steps]
    assert offsets == sorted(offsets)


@pytest.mark.parametrize("needle", [
    '--expected-line="$expected_line"',
    'git commit --only -m "docs(plan): live acceptance" -- "$plan"',
    "only when the checked commit changes just the plan",
    "split the record into its own commit",
    "PROCESS_LANE_HERE=1 uv run scripts/process/lane.py run --lane full --",
    "Always run the instance on the host where you performed the checklist.",
])
def test_doc_command_recipe(installed, needle):
    doc = " ".join((installed / DOC).read_text(encoding="utf-8").split())
    assert needle in doc


def test_module_stays_generic(installed):
    for rel in FILES:
        content = (installed / rel).read_text(encoding="utf-8").lower()
        assert all(term not in content for term in ("kenni", "8213", "5296", "frontend-react"))


def test_accept_uses_the_attest_formatter(installed):
    script = (installed / SCRIPT).read_text(encoding="utf-8")
    assert "live_acceptance_line(" in script
    assert "LIVE-ACCEPT" not in script


def test_supervised_procedure_keeps_manual_default(installed):
    """AC-2/28 red: the procedure lacks the opt-in commands and recovery instructions."""
    doc = " ".join((installed / DOC).read_text().split())
    for text in (
        "manual procedure is the default", "Supervised start (optional, Linux)",
        "refs/remotes/origin/HEAD", "refs/remotes/origin/main", "git fetch origin",
        "live.py preflight", "live.py start", "live.py status", "live.py stop <run_id>",
        "window_wait + ready_timeout + 30", "another 30 seconds",
        "same lock path", "unresolved", "manual inspection",
    ):
        assert text in doc, text
