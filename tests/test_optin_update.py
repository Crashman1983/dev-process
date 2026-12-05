"""v2.113.0 made four modules opt-in and v2.114.0 added the antigravity harness, but
the answers files of those releases did not record the new keys. An update replays
the recorded answers as --data (template_update.py — the project's own, older copy
on the first update), so the template must read an unrecorded key as what the
project has, never as `false` (review of v2.108–v2.114, findings H1/H2)."""
import importlib.util
from pathlib import Path

import yaml

CORE = {"speckit": False, "doc_drift_gate": False, "arch_onboarding": False,
        "feature_registry": False, "github_issues": False, "git_hooks": False,
        "sbom": False, "telemetry": False, "design_contracts": False}
OPT_IN_FILES = {
    "sim_pool": "scripts/process/sim_pool.py",
    "tower_ui": "scripts/process/tower_ui.py",
    "optimization": "scripts/process/optimize.py",
    "inventories": "scripts/process/inventory.py",
}


def _answers(out: Path) -> dict:
    return yaml.safe_load((out / ".copier-answers.yml").read_text(encoding="utf-8"))


def _template_update(out: Path):
    path = out / "scripts/process/template_update.py"
    spec = importlib.util.spec_from_file_location("template_update_optin", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_pre_v2_113_replay_keeps_the_opt_in_modules(render_raw, tmp_path):
    # a project installed before v2.113.0 records only the core modules; its
    # update must not delete the scripts it has had all along
    out = render_raw(tmp_path / "p", {"project_name": "d", "modules": dict(CORE)})
    for rel in OPT_IN_FILES.values():
        assert (out / rel).is_file(), rel
    mods = _answers(out)["modules"]
    assert all(mods[k] is True for k in OPT_IN_FILES)


def test_a_recorded_false_still_switches_an_opt_in_module_off(render_raw, tmp_path):
    mods = {**CORE, **{k: False for k in OPT_IN_FILES}}
    out = render_raw(tmp_path / "p", {"project_name": "d", "modules": mods})
    for rel in OPT_IN_FILES.values():
        assert not (out / rel).exists(), rel
    assert all(_answers(out)["modules"][k] is False for k in OPT_IN_FILES)


def test_the_antigravity_harness_follows_the_harness_answer(render_raw, tmp_path):
    # v2.113–v2.114.1 answers lack `antigravity`; v2.114.2 wrote it `false`
    stale = {"claude": False, "antigravity": False, "copilot": False, "agents_md": False}
    out = render_raw(tmp_path / "p", {"project_name": "d", "harness": "antigravity",
                                      "harnesses": stale})
    assert (out / ".agents/skills/plan/SKILL.md").is_file()
    assert (out / "AGENTS.md").is_file()
    assert '"agy -p' in (out / "docs/process/model-policy.json").read_text(encoding="utf-8")
    assert _answers(out)["harnesses"]["antigravity"] is True


def test_migrate_reads_an_opt_in_module_from_the_project_files(render_raw, tmp_path):
    out = render_raw(tmp_path / "p", {"project_name": "d"})
    tu = _template_update(out)
    (out / OPT_IN_FILES["tower_ui"]).parent.mkdir(parents=True, exist_ok=True)
    (out / OPT_IN_FILES["tower_ui"]).write_text("# kept\n", encoding="utf-8")
    (out / OPT_IN_FILES["inventories"]).write_text("# kept\n", encoding="utf-8")
    loaded = {"modules": {**CORE, "tower_ui": False, "sim_pool": False}}
    tu._migrate(loaded, out)
    mods = loaded["modules"]
    assert mods["tower_ui"] is True        # v2.114.2's `false` beside the file: lost record
    assert mods["inventories"] is True     # unrecorded, file present: installed before v2.113
    assert mods["sim_pool"] is False       # recorded off, no file: a real opt-out
    assert mods["optimization"] is False   # unrecorded, no file: never had it


def test_answers_without_pyyaml_still_migrates_the_modules(render_raw, tmp_path, monkeypatch):
    # `uv run scripts/process/template_update.py` in a project has no PyYAML
    out = render_raw(tmp_path / "p", {"project_name": "d", "modules": {**CORE, "sim_pool": False}})
    tu = _template_update(out)
    (out / OPT_IN_FILES["optimization"]).unlink()
    answers = out / ".copier-answers.yml"
    text = answers.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("modules:"))
    answers.write_text(text.replace(line, line.replace(", optimization: true", "").replace(
        "tower_ui: true", "tower_ui: false")), encoding="utf-8")
    monkeypatch.setitem(__import__("sys").modules, "yaml", None)
    _src, _commit, data = tu.answers(out)
    mods = dict(pair.split(": ") for pair in data["modules"].strip("{}").split(", "))
    assert mods["sim_pool"] == "false"       # recorded off, no file
    assert mods["tower_ui"] == "true"        # recorded `false` beside its file
    assert mods["optimization"] == "false"   # unrecorded, no file
    assert mods["inventories"] == "true"


def _template_repo(src: Path, root: Path) -> Path:
    import shutil
    import subprocess
    repo = root / "tpl"
    shutil.copytree(src, repo)
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True,  # noqa: E731
                                    capture_output=True)
    run("init", "-q", "-b", "main")
    run("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    run("tag", "v9.0.0")
    with (repo / "copier.yml").open("a", encoding="utf-8") as fh:
        fh.write("# a later release\n")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "b")
    run("tag", "v9.0.1")
    return repo


def test_a_plain_copier_update_keeps_the_modules_the_project_has(_template_src, tmp_path):
    # copier renders an update's comparison copy only from answers it does not
    # hide: a hidden `modules` fell back to its default there, and the update
    # deleted every opt-in module's files (and re-enabled a core opt-out)
    import subprocess

    import copier
    repo = _template_repo(_template_src, tmp_path)
    dst = tmp_path / "proj"
    mods = {**{k: True for k in CORE}, "git_hooks": False, "sim_pool": True, "tower_ui": True,
            "optimization": False, "inventories": False, "live_preview": False}
    copier.run_copy(str(repo), str(dst), vcs_ref="v9.0.0", defaults=True, unsafe=True, quiet=True,
                    data={"project_name": "d", "modules": mods})
    git = lambda *a: subprocess.run(["git", "-C", str(dst), *a], check=True,  # noqa: E731
                                    capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    copier.run_update(str(dst), vcs_ref="v9.0.1", defaults=True, unsafe=True, quiet=True,
                      overwrite=True, conflict="inline")
    for key in ("sim_pool", "tower_ui"):
        assert (dst / OPT_IN_FILES[key]).is_file(), key
    assert not (dst / OPT_IN_FILES["optimization"]).exists()
    assert not (dst / ".pre-commit-config.yaml").exists()
    recorded = _answers(dst)
    assert recorded["_commit"] == "v9.0.1"
    assert recorded["modules"] == mods
    text = (dst / ".copier-answers.yml").read_text(encoding="utf-8")
    assert text.count("\nmodules:") == 1 and text.count("\nharnesses:") == 1
    assert git("status", "--porcelain").stdout.splitlines() == [" M .copier-answers.yml"]


def test_an_update_removes_the_shadowed_steward_command(_template_src, tmp_path):
    # #453: the command moved from steward to tower; an update must not leave the old file
    # behind, or the project keeps a command Claude Code refuses to load and an overlay
    # anchored on it stays silently green
    import shutil
    import subprocess

    import copier
    repo = tmp_path / "tpl"
    shutil.copytree(_template_src, repo)
    claude = repo / "template" / "{% if harnesses.claude %}.claude{% endif %}" / "commands"
    agents = repo / "template" / "{% if harnesses.antigravity or 'antigravity' in harness %}.agents{% endif %}" / "skills"
    run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t",  # noqa: E731
                                     "-c", "user.email=t@t", *a], check=True, capture_output=True)
    (claude / "tower.md").rename(claude / "steward.md")
    (agents / "tower").rename(agents / "steward")
    run("init", "-q", "-b", "main")
    run("add", "-A")
    run("commit", "-qm", "a")
    run("tag", "v9.0.0")
    (claude / "steward.md").rename(claude / "tower.md")
    (agents / "steward").rename(agents / "tower")
    run("add", "-A")
    run("commit", "-qm", "b")
    run("tag", "v9.0.1")
    dst = tmp_path / "proj"
    copier.run_copy(str(repo), str(dst), vcs_ref="v9.0.0", defaults=True, unsafe=True, quiet=True,
                    data={"project_name": "d", "harness": "claude+antigravity"})
    assert (dst / ".claude/commands/steward.md").is_file()
    git = lambda *a: subprocess.run(["git", "-C", str(dst), "-c", "user.name=t",  # noqa: E731
                                     "-c", "user.email=t@t", *a], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-qm", "init")
    copier.run_update(str(dst), vcs_ref="v9.0.1", defaults=True, unsafe=True, quiet=True,
                      overwrite=True, conflict="inline")
    assert (dst / ".claude/commands/tower.md").is_file()
    assert (dst / ".agents/skills/tower/SKILL.md").is_file()
    assert not (dst / ".claude/commands/steward.md").exists()
    assert not (dst / ".agents/skills/steward").exists()
