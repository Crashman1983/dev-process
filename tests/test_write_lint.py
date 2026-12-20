"""write-lint: an opt-in Claude Code PostToolUse hook that lints the one edited
Python file with ruff and hands the findings back to the agent as
`hookSpecificOutput.additionalContext` (stdout, exit 0). It never blocks and
never edits: no ruff, a non-Python file or a timeout is silent with exit 0.

The hook runs as a subprocess with the payload Claude Code sends on stdin."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOOK = "scripts/process/write_lint.py"


def _render(render, tmp_path, **data):
    answers = {"project_name": "d", "modules": {"git_hooks": True}}
    answers.update(data)
    return render(tmp_path / "proj", answers)


def _fake_ruff(bindir: Path, body: str) -> Path:
    """A `ruff` stand-in written in Python (no shell child that could outlive a kill)."""
    bindir.mkdir(parents=True, exist_ok=True)
    fake = bindir / "ruff"
    fake.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{body}\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake


LOGGING_RUFF = """
log = os.environ["FAKE_RUFF_LOG"]
with open(log, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
"""


def _hook(out: Path, payload, path: str, timeout=60, log: Path | None = None):
    env = dict(os.environ)
    env["PATH"] = path
    if log is not None:
        env["FAKE_RUFF_LOG"] = str(log)
    env.pop("VIRTUAL_ENV", None)
    started = time.monotonic()
    r = subprocess.run([sys.executable, str(out / HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, cwd=out, timeout=timeout)
    return r, time.monotonic() - started


def _payload(out: Path, file_path: Path, tool="Edit"):
    return {"session_id": "s", "hook_event_name": "PostToolUse", "cwd": str(out),
            "tool_name": tool, "tool_input": {"file_path": str(file_path)},
            "tool_response": {"success": True}}


def _python_only_bin(bindir: Path) -> Path:
    """A PATH directory with `python` (no `python3`) — the installed command must find it."""
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / "python").symlink_to(sys.executable)
    return bindir


def _registered_context(out: Path, payload: dict, path: str, log: Path | None = None,
                        extra_env: dict | None = None) -> str:
    """Install the opt-in, then run every PostToolUse command the project's settings register
    for the payload's tool, as Claude Code does (a shell, the payload on stdin). No registered
    hook is no context."""
    subprocess.run(["git", "init", "-q", str(out)], check=True)
    subprocess.run([sys.executable, str(out / "scripts/process/install_hooks.py"), "--write-lint"],
                   cwd=out, capture_output=True, text=True)
    settings = out / ".claude/settings.json"
    groups = json.loads(settings.read_text(encoding="utf-8")).get("hooks", {}).get(
        "PostToolUse", []) if settings.is_file() else []
    env = {"PATH": path, "CLAUDE_PROJECT_DIR": str(out), "HOME": os.environ.get("HOME", "")}
    if log is not None:
        env["FAKE_RUFF_LOG"] = str(log)
    env.update(extra_env or {})
    contexts = []
    for group in groups:
        if not re.fullmatch(group.get("matcher", ""), payload["tool_name"]):
            continue
        for hook in group.get("hooks", []):
            r = subprocess.run(hook["command"], shell=True, input=json.dumps(payload), env=env,
                               cwd=out, capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, r.stderr
            if r.stdout.strip():
                contexts.append(json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])
    return "\n".join(contexts)


def test_flagged_file_returns_findings(render, tmp_path):
    out = _render(render, tmp_path)
    src = out / "pkg" / "mod.py"
    src.parent.mkdir()
    src.write_text("import os\n", encoding="utf-8")
    before = src.read_bytes()
    log = tmp_path / "ruff.log"
    bindir = _python_only_bin(tmp_path / "bin")
    _fake_ruff(bindir, LOGGING_RUFF + """
if sys.argv[1] == "check":
    print("pkg/mod.py:1:8: F401 [*] `os` imported but unused")
    sys.exit(1)
print("Would reformat: pkg/mod.py")
sys.exit(1)
""")
    context = _registered_context(out, _payload(out, src), str(bindir), log=log)
    assert "F401" in context, context
    assert "Would reformat: pkg/mod.py" in context
    assert src.read_bytes() == before
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    # ruff check and ruff format --check on that one file, from the repository root
    assert [c["argv"][0] for c in calls] == ["check", "format"]
    assert "--check" in calls[1]["argv"]
    assert {"--no-fix", "--no-fix-only"} <= set(calls[0]["argv"])
    for c in calls:
        assert Path(c["cwd"]).resolve() == out.resolve()
        assert c["argv"][-2:] == ["--", "pkg/mod.py"]   # the path is never read as an option
        assert "--fix" not in c["argv"]


def test_nested_config_applies(render, tmp_path):
    ruff = shutil.which("ruff")
    assert ruff, "real ruff is a dev dependency and must be on PATH (no skip)"
    out = _render(render, tmp_path)
    (out / "ruff.toml").write_text('[lint]\nselect = ["E9"]\n', encoding="utf-8")
    nested = out / "tools" / "nested"
    nested.mkdir(parents=True)
    (nested / "ruff.toml").write_text('[lint]\nselect = ["T20"]\n', encoding="utf-8")
    body = "print(1)\n"
    inner = nested / "script.py"
    outer = out / "script.py"
    inner.write_text(body, encoding="utf-8")
    outer.write_text(body, encoding="utf-8")
    bindir = _python_only_bin(tmp_path / "bin")
    (bindir / "ruff").symlink_to(ruff)

    assert "T201" in _registered_context(out, _payload(out, inner, tool="Write"), str(bindir))
    assert _registered_context(out, _payload(out, outer, tool="Write"), str(bindir)) == ""

    assert inner.read_text(encoding="utf-8") == body and outer.read_text(encoding="utf-8") == body
    assert not (out / ".ruff_cache").exists()


def test_non_python_file_is_silent(render, tmp_path):
    out = _render(render, tmp_path)
    doc = out / "notes.md"
    doc.write_text("# notes\n", encoding="utf-8")
    log = tmp_path / "ruff.log"
    bindir = tmp_path / "bin"
    _fake_ruff(bindir, LOGGING_RUFF + "sys.exit(1)")
    r, _ = _hook(out, _payload(out, doc), str(bindir), log=log)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert doc.read_text(encoding="utf-8") == "# notes\n"
    assert not log.exists()


def test_timeout_and_missing_linter_are_silent(render, tmp_path):
    out = _render(render, tmp_path)
    src = out / "slow.py"
    src.write_text("import os\n", encoding="utf-8")

    bindir = tmp_path / "bin"
    _fake_ruff(bindir, "time.sleep(60)\nprint('late')\nsys.exit(1)")
    r, took = _hook(out, _payload(out, src), str(bindir), timeout=45)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert took < 30, took                       # the hook's own 10 s budget, not the fake's sleep

    empty = tmp_path / "empty-bin"
    empty.mkdir()
    r, _ = _hook(out, _payload(out, src), str(empty))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert src.read_text(encoding="utf-8") == "import os\n"


def test_unreadable_payload_is_silent(render, tmp_path):
    out = _render(render, tmp_path)
    env = dict(os.environ)
    r = subprocess.run([sys.executable, str(out / HOOK)], input="not json",
                       capture_output=True, text=True, env=env, cwd=out)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_hook_renders_only_with_git_hooks_and_claude(render, tmp_path):
    assert (_render(render, tmp_path / "a") / HOOK).is_file()
    other = render(tmp_path / "b", {"project_name": "d", "modules": {"git_hooks": True},
                                    "harnesses": {"claude": False, "copilot": True}})
    assert not (other / HOOK).exists()
    assert (other / "scripts/process/install_hooks.py").is_file()
    off = render(tmp_path / "c", {"project_name": "d", "modules": {"git_hooks": False}})
    assert not (off / HOOK).exists()


def test_project_autofix_settings_leave_edited_file_unchanged(render, tmp_path):
    ruff = shutil.which("ruff")
    assert ruff, "real ruff is a dev dependency and must be on PATH (no skip)"
    out = _render(render, tmp_path)
    # fix settings are read from the configuration at the root ruff runs from
    for name, cfg in (("fix", "fix = true\n"), ("fix-only", "fix-only = true\n")):
        (out / "ruff.toml").write_text(cfg + '[lint]\nselect = ["F401"]\n', encoding="utf-8")
        src = out / "mod.py"
        src.write_text("import os\n", encoding="utf-8")
        r, _ = _hook(out, _payload(out, src), str(Path(ruff).parent))
        assert r.returncode == 0, r.stderr
        assert src.read_text(encoding="utf-8") == "import os\n", name
        assert "F401" in json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"], name


def test_registered_hook_cannot_redirect_ruff_output(render, tmp_path):
    ruff = shutil.which("ruff")
    assert ruff, "real ruff is a dev dependency and must be on PATH (no skip)"
    out = _render(render, tmp_path)
    victim = out / "report.txt"
    victim.write_text("keep me\n", encoding="utf-8")
    src = out / "-dash.py"                       # a path that looks like an option
    src.write_text("import os\n", encoding="utf-8")
    bindir = _python_only_bin(tmp_path / "bin")
    (bindir / "ruff").symlink_to(ruff)
    context = _registered_context(out, _payload(out, src), str(bindir),
                                  extra_env={"RUFF_OUTPUT_FILE": str(victim)})
    assert victim.read_text(encoding="utf-8") == "keep me\n"
    assert "F401" in context, context
    assert src.read_text(encoding="utf-8") == "import os\n"
