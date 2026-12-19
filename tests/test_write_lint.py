"""write-lint: an opt-in Claude Code PostToolUse hook that lints the one edited
Python file with ruff and hands the findings back to the agent as
`hookSpecificOutput.additionalContext` (stdout, exit 0). It never blocks and
never edits: no ruff, a non-Python file or a timeout is silent with exit 0.

The hook runs as a subprocess with the payload Claude Code sends on stdin."""
import json
import os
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


def test_flagged_file_returns_findings(render, tmp_path):
    out = _render(render, tmp_path)
    src = out / "pkg" / "mod.py"
    src.parent.mkdir()
    src.write_text("import os\n", encoding="utf-8")
    before = src.read_bytes()
    log = tmp_path / "ruff.log"
    bindir = tmp_path / "bin"
    _fake_ruff(bindir, LOGGING_RUFF + """
if sys.argv[1] == "check":
    print("pkg/mod.py:1:8: F401 [*] `os` imported but unused")
    sys.exit(1)
print("Would reformat: pkg/mod.py")
sys.exit(1)
""")
    r, _ = _hook(out, _payload(out, src), str(bindir), log=log)
    assert r.returncode == 0, r.stderr
    reply = json.loads(r.stdout)
    spec = reply["hookSpecificOutput"]
    assert spec["hookEventName"] == "PostToolUse"
    assert "F401" in spec["additionalContext"]
    assert "Would reformat: pkg/mod.py" in spec["additionalContext"]
    assert src.read_bytes() == before
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    # ruff check and ruff format --check on that one file, from the repository root
    assert [c["argv"][0] for c in calls] == ["check", "format"]
    assert "--check" in calls[1]["argv"]
    for c in calls:
        assert Path(c["cwd"]).resolve() == out.resolve()
        assert c["argv"][-1] == "pkg/mod.py"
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
    path = str(Path(ruff).parent)

    r, _ = _hook(out, _payload(out, inner, tool="Write"), path)
    assert r.returncode == 0, r.stderr
    assert "T201" in json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    r, _ = _hook(out, _payload(out, outer, tool="Write"), path)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "", r.stdout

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
