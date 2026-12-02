"""Overlays (Kenni backport II, owner 2026-10-15): a project's notes on a template doc
live in an anchored `*.local.md`; the core `overlays` gate turns red when a central
change removes or changes a section an overlay builds on — a possible breaking change
until someone re-read both and re-stamped the overlay."""
import subprocess
import sys

OVERLAY = ('overlay-of: docs/process/testing.md\n'
           'extends: "{heading}" @new\n\n## Our notes\n\nThe project runs its merge suite in stages.\n')


def _run(out, *args):
    return subprocess.run([sys.executable, str(out / "scripts/process/check_overlays.py"), *args], cwd=out,
                          capture_output=True, text=True)


def _heading(out):
    text = (out / "docs/process/testing.md").read_text()
    return next(ln for ln in text.splitlines() if ln.startswith("## "))


def test_an_overlay_is_checked_stamped_and_breaks_on_a_central_change(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    assert _run(out).returncode == 0  # no overlay: nothing to fit
    heading = _heading(out)
    ov = out / "docs/process/testing.local.md"
    ov.write_text(OVERLAY.format(heading=heading))
    r = _run(out)
    assert r.returncode == 1 and "not stamped yet" in r.stdout
    assert _run(out, "--stamp", str(ov)).returncode == 0
    assert "@new" not in ov.read_text()
    r = _run(out)
    assert r.returncode == 0 and "1 overlay fit" in r.stdout
    # the template changes the anchored section: a possible breaking change
    doc = out / "docs/process/testing.md"
    doc.write_text(doc.read_text().replace(heading, heading + "\n\nA new central rule.", 1))
    r = _run(out)
    assert r.returncode == 1 and "changed this section" in r.stdout and "testing.local.md" in r.stdout
    assert _run(out, "--stamp", str(ov)).returncode == 0 and _run(out).returncode == 0
    # the template renames the section: breaking, and stamping cannot paper over it
    doc.write_text(doc.read_text().replace(heading, heading + " (renamed)", 1))
    r = _run(out)
    assert r.returncode == 1 and "section is gone" in r.stdout
    assert _run(out, "--stamp", str(ov)).returncode == 1


def test_an_overlay_without_anchor_or_template_file_is_refused(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    ov = out / "docs/process/commands/quick.local.md"
    ov.parent.mkdir(parents=True)
    ov.write_text("overlay-of: .claude/commands/quick.md\n\nproject escalation rules\n")
    r = _run(out)
    assert r.returncode == 1 and "no anchor line" in r.stdout
    ov.write_text('overlay-of: docs/process/gone.md\nextends: "## X" @new\n')
    r = _run(out)
    assert r.returncode == 1 and "is gone" in r.stdout
    # a local note that names no template file is no overlay (review.local.md and the like)
    ov.unlink()
    (out / "docs/process/review.local.md").write_text("# project review notes\n")
    assert _run(out).returncode == 0


def test_a_heading_inside_a_code_fence_is_no_section(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import check_overlays
        secs = check_overlays.sections("## A\ntext\n```\n## B\n```\nmore\n## C\nc\n")
        assert list(secs) == ["## A", "## C"] and "## B" in secs["## A"]
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("check_overlays", None)


def test_the_gate_runs_in_core_and_sessions_see_the_overlays(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    runner = (out / "scripts/process/gate_runner.py").read_text()
    assert '"overlays": (None,' in runner
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    (out / "docs/process/testing.local.md").write_text(OVERLAY.format(heading=_heading(out)))
    ctx = subprocess.run([sys.executable, str(out / "scripts/process/rehydrate.py")], cwd=out,
                         capture_output=True, text=True, check=True).stdout
    assert "`docs/process/testing.md` → `docs/process/testing.local.md`" in ctx
    assert "docs/process/overlays.md" in (out / "docs/process/start-here.md").read_text()


def _mod(out):
    sys.path.insert(0, str(out / "scripts/process"))
    import importlib
    sys.modules.pop("check_overlays", None)
    return importlib.import_module("check_overlays")


def test_no_false_green_from_lines_that_do_not_parse(render, tmp_path):
    """Refute round 2: a malformed anchor or head was skipped, so a changed section stayed green."""
    out = render(tmp_path, {"project_name": "d"})
    heading = _heading(out)
    ov = out / "docs/process/testing.local.md"
    for bad in (f'overlay-of: docs/process/testing.md\nreplaces: "{heading}" @NEW\n',
                f"overlay-of: docs/process/testing.md\nextends: '{heading}' @new\n",
                f'overlay-of: docs/process/testing.md\nreplace: "{heading}" @new\n',
                f'overlay-of: docs/process/testing.md  # note\nextends: "{heading}" @new\n',
                f'﻿overlay-of: docs/process/testing.md # x\nextends: "{heading}" @new\n'):
        ov.write_text(bad, encoding="utf-8")
        r = _run(out)
        assert r.returncode == 1 and "does not parse" in r.stdout, bad


def test_fences_and_closing_hashes_follow_commonmark(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    co = _mod(out)
    try:
        secs = co.sections("## A\n```bash\n## setup\n```\nall tests run\n## B\nb\n")
        assert "all tests run" in secs["## A"] and "## setup" not in secs
        secs = co.sections("## A\n````\n```\n## x\n````\ntail\n")  # a shorter fence does not close
        assert "tail" in secs["## A"] and "## x" not in secs
        secs = co.sections("## C#\nsharp\n## C\nplain\n")
        assert secs["## C#"] == "## C#\nsharp" and secs["## C"] == "## C\nplain"
        assert co._norm("## Title ##") == "## Title"
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("check_overlays", None)


def test_an_overlay_names_a_file_of_this_repository_only(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    ov = out / "docs/process/x.local.md"
    for target in ("/dev/zero", "/etc/hostname", "../../../../etc/passwd", "docs/process"):
        ov.write_text(f'overlay-of: {target}\nextends: "## A" @new\n')
        r = subprocess.run([sys.executable, str(out / "scripts/process/check_overlays.py")], cwd=out,
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 1 and "outside the repository" in r.stdout, target


def test_stamp_refuses_what_the_gate_does_not_check(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    stray = out / "notes/x.local.md"
    stray.parent.mkdir()
    stray.write_text(OVERLAY.format(heading=_heading(out)))
    r = _run(out, "--stamp", str(stray))
    assert r.returncode == 1 and "not an overlay the gate checks" in r.stderr
    r = _run(out, "--stamp", str(out / "docs/process/missing.local.md"))
    assert r.returncode == 1 and "Traceback" not in r.stderr
    # from a subdirectory: the repository root is git's, not the cwd
    ov = out / "docs/process/testing.local.md"
    ov.write_text(OVERLAY.format(heading=_heading(out)))
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_overlays.py"), "--stamp", str(ov)],
                       cwd=out / "docs", capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_an_overlay_of_the_rules_reaches_the_session_whole(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    rules = (out / "docs/process/mandatory-rules.md").read_text()
    heading = next(ln for ln in rules.splitlines() if ln.startswith("#"))
    (out / "docs/process/mandatory-rules.local.md").write_text(
        f'overlay-of: docs/process/mandatory-rules.md\nextends: "{heading}" @new\n\nProse follows the operator.\n')
    ctx = subprocess.run([sys.executable, str(out / "scripts/process/rehydrate.py")], cwd=out,
                         capture_output=True, text=True, check=True).stdout
    assert "Prose follows the operator." in ctx
    codex = subprocess.run([sys.executable, str(out / "scripts/process/rehydrate.py"), "--codex"], cwd=out,
                           capture_output=True, text=True, check=True).stdout
    assert "Prose follows the operator." in codex


def test_the_kernel_takes_no_overlay(render, tmp_path):
    """Code review round 2 (M2): the kernel is copied byte for byte into the anchors — an
    overlay of it would never reach the always-on block; the project keeps its own copy."""
    out = render(tmp_path, {"project_name": "d"})
    kernel = (out / "docs/process/kernel.md").read_text()
    heading = next(ln for ln in kernel.splitlines() if ln.startswith("#"))
    (out / "docs/process/kernel.local.md").write_text(
        f'overlay-of: docs/process/kernel.md\nreplaces: "{heading}" @new\n\nProse follows the operator.\n')
    r = _run(out)
    assert r.returncode == 1 and "takes no overlay" in r.stdout and ".process-owned" in r.stdout
    # the same file under another spelling of its path (delta review round 3)
    (out / "docs/process/kernel.local.md").write_text(
        f'overlay-of: ./docs/process/kernel.md\nreplaces: "{heading}" @new\n')
    r = _run(out)
    assert r.returncode == 1 and "takes no overlay" in r.stdout
    assert _run(out, "--stamp", str(out / "docs/process/kernel.local.md")).returncode == 1


def test_every_command_sends_the_session_to_its_overlay(render, tmp_path):
    """Code review round 2 (M1): the context hook runs only after a compaction or resume —
    a fresh or headless session learns of a command's overlay from the command itself."""
    out = render(tmp_path, {"project_name": "d"})
    out = render(tmp_path / "all", {"project_name": "d", "harnesses": {"claude": True, "copilot": True}})
    commands = sorted((out / ".claude/commands").glob("*.md"))
    prompts = sorted((out / ".github/prompts").glob("*.prompt.md"))  # Copilot runs these headless
    assert commands and prompts
    for cmd in commands + prompts:
        text = cmd.read_text()
        name = cmd.name.split(".")[0]
        assert f"`docs/process/commands/{name}.local.md`" in text, cmd.name
        assert "docs/process/overlays.md" in text, cmd.name


def test_an_example_inside_a_fence_is_no_head_or_anchor(render, tmp_path):
    """Code review round 2 (m7): an overlay that shows an anchor in a code block claims nothing."""
    out = render(tmp_path, {"project_name": "d"})
    heading = _heading(out)
    ov = out / "docs/process/testing.local.md"
    example = '```\nreplaces: "## Z" @new\noverlay-of: docs/process/gone.md\n```\n'
    ov.write_text(OVERLAY.format(heading=heading) + "\nFor example:\n\n" + example)
    assert _run(out, "--stamp", str(ov)).returncode == 0
    assert example in ov.read_text()  # the stamp leaves the example as written
    r = _run(out)
    assert r.returncode == 0, r.stdout
    # an overlay that only shows a head in a fence is no overlay at all
    (out / "docs/process/notes.local.md").write_text("# notes\n\n" + example)
    assert _run(out).returncode == 0
    # a fence never closed would swallow the anchors after it: red, never a silent skip
    ov.write_text(OVERLAY.format(heading=heading) + '\n```\nforgot to close\n\nreplaces: "## Z" @new\n')
    r = _run(out)
    assert r.returncode == 1 and "never closed" in r.stdout


def test_template_update_names_the_overlays_to_re_check(render, tmp_path, monkeypatch, capsys):
    out = render(tmp_path, {"project_name": "d"})
    (out / "docs/process/testing.local.md").write_text(OVERLAY.format(heading=_heading(out)))
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base"]):
        subprocess.run(["git", *args], cwd=out, check=True)
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib
        sys.modules.pop("template_update", None)
        tu = importlib.import_module("template_update")
        monkeypatch.setattr(tu, "answers", lambda *a, **k: ("gh:x/dev-process", "v1.0.0", {}))
        monkeypatch.setattr(tu, "_copier", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
        monkeypatch.setattr(tu, "render", lambda *a, **k: True)
        monkeypatch.setattr(tu, "write_deltas", lambda *a, **k: [])
        assert tu.main([str(out), "--ref", "v1.0.1"]) == 0
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for name in ("template_update", "check_overlays", "template_verify"):
            sys.modules.pop(name, None)
    printed = capsys.readouterr().out
    assert "re-check an overlay" in printed and "testing.local.md" in printed


def test_section_changes_names_changed_and_gone_sections_only():
    """v2.96 A5: one owner of the section comparison, for release.py and template_update."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "overlays_section_changes", Path(__file__).resolve().parents[1] / "template/scripts/process/check_overlays.py")
    mod = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = keep
    old = "# X\n\n## A\n\na\n\n## B\n\nb\n\n## C\n\nc\n"
    new = "# X\n\n## A\n\na\n\n## B\n\nb, sharper\n\n## D\n\nnew\n"
    assert mod.section_changes(old, new) == {"# X": "changed", "## B": "changed", "## C": "gone"}
    assert mod.section_changes(old, old) == {}
    assert mod.section_changes(old, "") == {"# X": "gone", "## A": "gone", "## B": "gone", "## C": "gone"}


# --- v2.102 (#443): sections read through markdown_read ----------------------------------

def test_a_heading_in_a_comment_or_a_bare_run_reads_as_rendered(render, tmp_path):
    """v2.102 named changes: a commented heading opens no section; `##` alone is an empty
    heading and never takes the next line as its text."""
    out = render(tmp_path, {"project_name": "d"})
    co = _mod(out)
    try:
        secs = co.sections("## A\na\n<!--\n## B\n-->\nb\n")
        assert list(secs) == ["## A"] and secs["## A"].endswith("-->\nb")
        secs = co.sections("## A\na\n##\nRegel\n")
        assert list(secs) == ["## A", "##"] and "## Regel" not in secs
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("check_overlays", None)


def test_a_template_file_that_reads_two_ways_is_red(render, tmp_path):
    """#443 AC-3..AC-5: the sections an anchor hashes could be ones the rendered doc does
    not show — the gate asks instead of hashing a guess."""
    out = render(tmp_path, {"project_name": "d"})
    doc = out / "docs/process/testing.md"
    clean = doc.read_text()
    ov = out / "docs/process/testing.local.md"
    ov.write_text(OVERLAY.format(heading=_heading(out)))
    assert _run(out, "--stamp", str(ov)).returncode == 0
    for tail, needle in (("```md\n```suffix\n## Regel\n```\n", "reads as text, but as quoted"),
                         ("<!--\n```\n-->\n\n## Regel\n", "a code fence stands inside the HTML comment"),
                         ("## Regel ## Zwei\n", "U+2028")):
        doc.write_text(clean + "\n" + tail, encoding="utf-8")
        r = _run(out)
        assert r.returncode == 1 and "testing.md reads two ways" in r.stdout and needle in r.stdout, r.stdout


# the v2.101 reader of sections, frozen: the template's docs must read the same through
# the new one (AC-4) — compared section by section, never against fixed hashes
_V2101_HEADING = __import__("re").compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_V2101_FENCE_OPEN = __import__("re").compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")


def _v2101_norm(heading):
    m = _V2101_HEADING.match(heading.strip())
    return f"{m.group(1)} {m.group(2).strip()}" if m else heading.strip()


def _v2101_scan(lines):
    out, fence, opened = [], "", None
    for i, line in enumerate(lines):
        if fence:
            stripped = line.strip()
            indent = len(line) - len(line.lstrip(" "))
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence) and indent <= 3:
                fence = ""
            out.append(True)
            continue
        f = _V2101_FENCE_OPEN.match(line)
        if f and not (f.group("fence")[0] == "`" and "`" in f.group("info")):
            fence, opened = f.group("fence"), i
        out.append(bool(fence))
    return out, (opened if fence else None)


def _v2101_sections(text):
    lines = text.splitlines()
    heads = []
    for i, (line, code) in enumerate(zip(lines, _v2101_scan(lines)[0])):
        m = None if code else _V2101_HEADING.match(line)
        if m:
            heads.append((i, len(m.group(1)), _v2101_norm(line)))
    out = {}
    for n, (i, level, name) in enumerate(heads):
        end = next((j for j, lv, _ in heads[n + 1:] if lv <= level), len(lines))
        out.setdefault(name, "\n".join(ln.rstrip() for ln in lines[i:end]).strip())
    return out


ALL_MODULES = {m: True for m in ("speckit", "doc_drift_gate", "arch_onboarding", "feature_registry",
                                 "github_issues", "contracts", "git_hooks", "security_floor", "sbom",
                                 "telemetry", "arch_docs", "github_master", "design_contracts")}


def test_the_template_docs_read_one_way_and_keep_their_sections(render, tmp_path):
    """v2.102 M3 (AC-4): every rendered `.md`, with the minimal and with the full module and
    harness set, reads one way (`ambiguity_problem`) and yields the sections the v2.101
    reader yields — an adopter's overlay anchors keep their hashes."""
    import importlib
    found = []
    checked = 0
    for name, data in (("minimal", {"project_name": "d", "modules": {}}),
                       ("full", {"project_name": "d", "modules": ALL_MODULES,
                                 "harnesses": {"claude": True, "copilot": True, "agents_md": True}})):
        out = render(tmp_path / name, data)
        co = _mod(out)
        try:
            sys.modules.pop("markdown_read", None)
            md = importlib.import_module("markdown_read")
            for p in sorted(out.rglob("*.md")):
                if ".git" in p.parts:
                    continue
                rel = p.relative_to(out).as_posix()
                text = p.read_text(encoding="utf-8")
                checked += 1
                problem = md.ambiguity_problem(text)
                if problem:
                    found.append(f"{name}: {rel}: {problem}")
                if co.sections(text) != _v2101_sections(text):
                    found.append(f"{name}: {rel}: sections differ from v2.101")
        finally:
            sys.path.remove(str(out / "scripts/process"))
            sys.modules.pop("check_overlays", None)
            sys.modules.pop("markdown_read", None)
    assert checked > 100 and not found, "\n".join(found)


def test_a_leftover_steward_overlay_is_named_not_silently_dropped(render, tmp_path):
    """#484: v2.118 no longer reads docs/process/commands/steward.local.md. A project
    that skipped the rename would lose its steward rules without a word, even with a
    head that already names tower.md — the gate names the file and the move."""
    out = render(tmp_path, {"project_name": "d"})
    old = out / "docs/process/commands/steward.local.md"
    old.parent.mkdir(parents=True)
    old.write_text("# project steward rules\n")
    r = _run(out)
    assert r.returncode == 1 and "steward.local.md" in r.stdout and "tower.local.md" in r.stdout
    old.write_text("overlay-of: .claude/commands/tower.md\n\nproject steward rules\n")
    r = _run(out)
    assert r.returncode == 1 and "git mv" in r.stdout
    # integration review (neon 1): a valid, stamped head is still not an overlay the
    # template reads — one message (the move), no `--stamp` hint, no stamping, and the
    # session rehydration does not inject it
    co = _mod(out)
    try:
        sys.modules.pop("rehydrate", None)
        import importlib
        rh = importlib.import_module("rehydrate")
        tower = (out / ".claude/commands/tower.md").read_text()
        stamped = co.section_hash(co.sections(tower)["# /tower"])
        valid = f'overlay-of: .claude/commands/tower.md\nextends: "# /tower" @{stamped}\n\nproject steward rules\n'
        old.write_text(valid)
        r = _run(out)
        assert r.returncode == 1 and "git mv" in r.stdout and "--stamp" not in r.stdout, r.stdout
        assert r.stdout.count("steward.local.md:") == 1, r.stdout
        old.write_text(valid.replace(f"@{stamped}", "@new"))
        s = _run(out, "--stamp", str(old))
        assert s.returncode == 1 and "git mv" in s.stderr, s.stderr
        assert "@new" in old.read_text()  # untouched
        assert not [ov for _doc, ov in rh._overlay_pairs(out) if ov.endswith("steward.local.md")]
        assert not [a for a in co.anchored(out) if a[0].endswith("steward.local.md")]
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("check_overlays", None)
        sys.modules.pop("rehydrate", None)
    old.unlink()
    assert "steward.local.md" not in _run(out).stdout
    # integration review round 2 (neon 2): a missing retired file is not stamped either
    s = _run(out, "--stamp", str(old))
    assert s.returncode == 1 and "stamped" not in s.stdout and not old.exists(), s.stdout + s.stderr
