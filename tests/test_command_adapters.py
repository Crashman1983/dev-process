import re
import subprocess
import sys

KENNI = ["Kenni", "KenniNext", "Seb", "Signal", "SvelteKit", "user_id=1", "surface:ios"]
# structural Kenni anchors that must never leak into a neutral command pointer
# (each has zero legitimate use in a thin harness-agnostic command file)
KENNI_STRUCTURAL = ["PRD.md", "ARCHITECTURE.md", "api-contract.md", "make test", "make dev-context"]

COMMANDS = ["brainstorm", "plan", "execute", "review", "quick", "debug", "commit", "prime"]


def _run_gate(out):
    script = out / "scripts/process/check_doc_drift.py"
    return subprocess.run(
        [sys.executable, str(script), str(out)], capture_output=True, text=True
    )


# --- enforcement hook: doc_drift must actually scan the command directories ---
# A positive (clean-tree) test proves nothing about scan scope — it is green
# whether or not the dir is scanned. Only a planted-broken-ref test per new
# SCAN_DIR proves the wiring; a typo in one SCAN_DIRS entry would silently scan
# nothing and every positive test would still pass.


def test_doc_drift_scans_claude_commands(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"doc_drift_gate": True}})
    cmds = out / ".claude/commands"
    cmds.mkdir(parents=True, exist_ok=True)
    (cmds / "broken.md").write_text("See `docs/process/does-not-exist.md`.")
    r = _run_gate(out)
    assert r.returncode == 1
    assert "does-not-exist.md" in (r.stdout + r.stderr)


def test_doc_drift_scans_copilot_prompts(render, tmp_path):
    out = render(
        tmp_path,
        {"project_name": "d", "modules": {"doc_drift_gate": True}, "harnesses": {"copilot": True}},
    )
    prompts = out / ".github/prompts"
    prompts.mkdir(parents=True, exist_ok=True)
    (prompts / "broken.prompt.md").write_text("See `docs/process/does-not-exist.md`.")
    r = _run_gate(out)
    assert r.returncode == 1
    assert "does-not-exist.md" in (r.stdout + r.stderr)


# --- ship-set behaviour ---


def test_claude_commands_always_ship(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})  # every module + harness off
    for name in COMMANDS:
        assert (out / ".claude/commands" / f"{name}.md").is_file(), name


def test_shipped_commands_drift_clean(render, tmp_path):
    # render everything; every real slash-ref in every shipped command file
    # (and the AGENTS.md section) must resolve, so the gate exits 0.
    out = render(
        tmp_path,
        {
            "project_name": "d",
            "modules": {"doc_drift_gate": True},
            "harnesses": {"copilot": True, "agents_md": True},
        },
    )
    r = _run_gate(out)
    assert r.returncode == 0, r.stdout + r.stderr


def test_copilot_prompts_gated(render, tmp_path):
    off = render(tmp_path / "off", {"project_name": "d"})
    assert not (off / ".github/prompts").exists()
    # dir-absence alone would stay green if copier ever collapsed the empty
    # path segment and leaked the files into .github/ directly — assert the
    # stronger property: no prompt file anywhere when copilot is off.
    assert not list(off.rglob("*.prompt.md")), "prompt files leaked with copilot off"
    on = render(tmp_path / "on", {"project_name": "d", "harnesses": {"copilot": True}})
    for name in COMMANDS:
        assert (on / ".github/prompts" / f"{name}.prompt.md").is_file(), name


def test_agents_md_lists_commands(render, tmp_path):
    off = render(tmp_path / "off", {"project_name": "d"})
    assert not (off / "AGENTS.md").exists()
    on = render(tmp_path / "on", {"project_name": "d", "harnesses": {"agents_md": True}})
    text = (on / "AGENTS.md").read_text()
    assert "Process commands" in text
    for name in COMMANDS:
        assert name in text, name


def test_each_command_surface_ref_is_enforced(render, tmp_path):
    # Durability of the v1.0.0 claim "command pointers are drift-checked".
    # test_shipped_commands_drift_clean (exit 0) is green whether the refs
    # resolve OR there are zero checkable refs — so it cannot notice a file
    # regressing to a bare `workflow.md` (no slash => _is_local_path skips it,
    # silently un-checked). Prove the guarantee directly: break each shipped
    # surface's real docs/process ref and assert the gate catches THAT file.
    out = render(
        tmp_path,
        {
            "project_name": "d",
            "modules": {"doc_drift_gate": True},
            "harnesses": {"copilot": True, "agents_md": True},
        },
    )
    files = list((out / ".claude/commands").glob("*.md"))
    files += list((out / ".github/prompts").glob("*.prompt.md"))
    files.append(out / "AGENTS.md")
    assert _run_gate(out).returncode == 0, "baseline tree should be drift-clean"
    # break a real file ref (docs/process/<name>.md), not the bare directory
    # reference — the gate only checks refs carrying an extension.
    ref = re.compile(r"docs/process/[a-z-]+\.md")
    for f in files:
        original = f.read_text()
        assert ref.search(original), f"{f.name}: no enforceable docs/process/*.md ref"
        f.write_text(ref.sub("docs/process/missing.md", original, count=1))
        r = _run_gate(out)
        f.write_text(original)  # restore before next iteration
        assert r.returncode == 1, f"{f.name}: gate did not catch a broken ref"
        assert f.name in (r.stdout + r.stderr), f"{f.name}: gate did not name the file"


def test_commands_are_neutral(render, tmp_path):
    out = render(
        tmp_path,
        {"project_name": "d", "harnesses": {"copilot": True, "agents_md": True, "antigravity": True}},
    )
    files = list((out / ".claude/commands").glob("*.md"))
    files += list((out / ".agents/skills").glob("*/SKILL.md"))
    files += list((out / ".github/prompts").glob("*.prompt.md"))
    files.append(out / "AGENTS.md")
    for f in files:
        text = f.read_text()
        for term in KENNI + KENNI_STRUCTURAL:
            assert term not in text, f"{f.name}: leaked {term!r}"


def test_doc_drift_scans_antigravity_skills_and_all_skills_ship(render, tmp_path):
    out = render(
        tmp_path,
        {"project_name": "d", "modules": {"doc_drift_gate": True}, "harnesses": {"antigravity": True}},
    )
    claude_names = {p.stem for p in (out / ".claude/commands").glob("*.md")}
    skill_dirs = {p.parent.name for p in (out / ".agents/skills").glob("*/SKILL.md")}
    assert skill_dirs == claude_names
    for name in sorted(skill_dirs):
        text = (out / ".agents/skills" / name / "SKILL.md").read_text()
        assert f"name: {name}\n" in text and "description:" in text
        assert "{{" not in text and "{%" not in text
    assert _run_gate(out).returncode == 0
    # v2.133 Q5 (#475 parity): a failed method is diagnosed and a permitted equivalent tried;
    # a contradiction, a required lane down or a hold stays a real stop in both adapters
    for rel in (".claude/commands/execute.md", ".agents/skills/execute/SKILL.md"):
        text = " ".join((out / rel).read_text().split())
        assert "on any block" not in text, rel
        # a recoverable tool error: diagnose and try an equivalent; only a block or hold that stops
        # THIS work is a stop — a global stop is one, an integration-only hold is not
        assert ("Diagnose failed methods; try permitted equivalents. Continue only authorized independent "
                "work. On a block or a hold that stops this work, or a") in text, rel
        assert "write `DECISION NEEDED <date> <you>: <question> — options: A …, B …; recommendation: …`" in text, rel
        assert "report.py blocked --class decision" in text, rel
        assert "a required test lane down or a hold," not in text, rel
    assert "Never report `pushed` with an open contradiction" in (out / ".claude/commands/execute.md").read_text()
    workflow = " ".join((out / "docs/process/workflow.md").read_text().split())
    assert "Build and review can proceed while owner confirmation is pending." in workflow  # integration-only
    broken = out / ".agents/skills/broken/SKILL.md"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("---\nname: broken\ndescription: x\n---\nSee `docs/process/does-not-exist.md`.\n")
    r = _run_gate(out)
    assert r.returncode == 1
    assert "does-not-exist.md" in (r.stdout + r.stderr)



def test_every_harness_names_the_probe(render, tmp_path):
    """AC-4. Every review surface names the same write, probe and commit order."""
    out = render(tmp_path, {
        "project_name": "d",
        "harnesses": {"claude": True, "copilot": True, "agents_md": True, "antigravity": True},
    })
    for rel in (".claude/commands/review.md", ".agents/skills/review/SKILL.md",
                ".github/prompts/review.prompt.md", "AGENTS.md"):
        text = (out / rel).read_text()
        assert "form.py evidence set" in text, rel
        assert text.index("form.py report verdict") < text.index("--dry-run"), rel
