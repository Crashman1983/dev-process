"""git-hooks module: local enforcement delegated to the standard pre-commit
framework (lean pass) — the module renders a .pre-commit-config.yaml instead
of a custom installer/launcher pair."""
import json
import os
import shlex
import subprocess
import sys

import pytest
import yaml


def _render(render, tmp_path, **mods):
    modules = {"git_hooks": True}
    modules.update(mods)
    return render(tmp_path, {"project_name": "d", "modules": modules})


def test_module_on_renders_pre_commit_config(render, tmp_path):
    out = _render(render, tmp_path)
    cfg_file = out / ".pre-commit-config.yaml"
    assert cfg_file.is_file()
    cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    hooks = {h["id"]: h for repo in cfg["repos"] for h in repo["hooks"]}
    # branch discipline via the upstream standard hook
    assert "no-commit-to-branch" in hooks
    assert "--branch" in hooks["no-commit-to-branch"]["args"]
    # the gates run at pre-push through the manifest-aware runner
    gates = hooks["process-gates"]
    assert "gate_runner.py" in gates["entry"]
    assert gates["stages"] == ["pre-push"]
    assert gates["always_run"] is True
    assert gates["pass_filenames"] is False


def test_module_off_renders_nothing(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    assert not (out / ".pre-commit-config.yaml").exists()
    assert not (out / "scripts/process/install_hooks.py").exists()
    assert not (out / "scripts/process/run_hook.py").exists()


def test_config_documents_sanctioned_bypass(render, tmp_path):
    # the onboarding baseline commit on main is the one sanctioned bypass —
    # it must be named in the config header, not tribal knowledge
    out = _render(render, tmp_path)
    text = (out / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "SKIP=no-commit-to-branch" in text
    assert "mandatory rule 8" in text


def test_module_doc_names_install_command(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/git-hooks.md").read_text(encoding="utf-8")
    assert "pre-commit install --hook-type pre-commit --hook-type pre-push" in doc
    assert "pre-commit.com" in doc


def _hook_run(out, entry, env):
    # the framework runs `entry` from the repository root with no file names
    # (pass_filenames: false); the push target arrives as PRE_COMMIT_REMOTE_BRANCH
    argv = shlex.split(entry)
    if argv[:2] == ["uv", "run"]:
        rest = argv[2:]
    elif argv[:1] in (["python"], ["python3"]):
        rest = argv[1:]
    else:
        raise AssertionError(f"unexpected hook entry launcher: {argv!r}")
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_", "PRE_COMMIT_", "SKIP"))}
    return subprocess.run([sys.executable, *rest], cwd=out, capture_output=True, text=True,
                          env={**clean, **env})


def test_the_merge_route_guard_is_its_own_pre_push_hook(render, tmp_path):
    # its own hook: SKIP=process-gates skips the gates, never the guard on main
    out = _render(render, tmp_path)
    cfg = yaml.safe_load((out / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    local = next(repo["hooks"] for repo in cfg["repos"] if repo["repo"] == "local")
    ids = [h["id"] for h in local]
    assert ids.index("merge-route") < ids.index("process-gates")
    guard = local[ids.index("merge-route")]
    assert guard["entry"].endswith("scripts/process/merge_route.py --hook-check")
    assert guard["stages"] == ["pre-push"]
    assert guard["always_run"] is True and guard["pass_filenames"] is False
    for k, v in (("init", "-q"), ("config", "user.email t@t"), ("config", "user.name t")):
        subprocess.run(["git", k, *v.split()], cwd=out, check=True)
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=out, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True,
                          text=True, check=True).stdout.strip()
    main = {"PRE_COMMIT_REMOTE_BRANCH": "refs/heads/main", "PRE_COMMIT_TO_REF": head}
    # the stdin guard did not run for this push: main is refused, a route does not help
    refused = _hook_run(out, guard["entry"], {**main, "PROCESS_MERGE_ROUTE": "train"})
    assert refused.returncode == 1 and "install_hooks.py" in refused.stderr
    assert _hook_run(out, guard["entry"], {"PRE_COMMIT_REMOTE_BRANCH": "refs/heads/7-x"}).returncode == 0
    # the guard (pre-push.legacy) saw the line: the hook passes, once
    line = f"refs/heads/main {head} refs/heads/main {'0' * 40}\n"
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_", "PRE_COMMIT_", "SKIP"))}
    ran = subprocess.run([sys.executable, "scripts/process/merge_route.py", "--stdin", "origin", "url"],
                         cwd=out, input=line, capture_output=True, text=True,
                         env={**clean, "PROCESS_MERGE_ROUTE": "train"})
    assert ran.returncode == 0, ran.stderr
    assert _hook_run(out, guard["entry"], main).returncode == 0
    assert _hook_run(out, guard["entry"], main).returncode == 1  # the stamp was consumed


def test_the_module_doc_names_the_guard_and_its_bypass(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/git-hooks.md").read_text(encoding="utf-8")
    assert "merge-route" in doc and "SKIP=merge-route" in doc
    assert "process-owner-overrides.log" in doc
    # the install line installs the guard too, after pre-commit
    assert ("pre-commit install --hook-type pre-commit --hook-type pre-push\n"
            "python3 scripts/process/install_hooks.py") in doc


# --- opt-in write-time lint (Claude Code PostToolUse hook) ---

def _install(out, *flags):
    return subprocess.run([sys.executable, "scripts/process/install_hooks.py", *flags],
                          cwd=out, capture_output=True, text=True)


def _git_init(out):
    subprocess.run(["git", "init", "-q", str(out)], check=True)


FOREIGN = {
    "permissions": {"allow": ["Bash(ls:*)"]},
    "env": {"FOO": "1"},
    "hooks": {
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo pre"}]}],
        "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo post"}]}],
    },
}


def _write_lint_entries(settings):
    return [(group, hook) for group in settings.get("hooks", {}).get("PostToolUse", [])
            for hook in group.get("hooks", [])
            if hook.get("type") == "command" and hook.get("command", "").endswith(
                '"$CLAUDE_PROJECT_DIR/scripts/process/write_lint.py"')]


def test_write_lint_install_is_idempotent(render, tmp_path):
    out = _render(render, tmp_path)
    _git_init(out)
    settings = out / ".claude/settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps(FOREIGN, indent=2) + "\n", encoding="utf-8")

    r = _install(out, "--write-lint")
    first = settings.read_bytes()
    data = json.loads(first)
    entries = _write_lint_entries(data)
    assert len(entries) == 1, (data, r.stdout + r.stderr)  # the settings entry first
    assert r.returncode == 0, r.stdout + r.stderr
    assert ".claude/settings.json" in r.stdout            # it prints what it wrote
    group, hook = entries[0]
    assert group["matcher"] == "Edit|Write|MultiEdit"
    # every foreign key kept as it was
    assert data["permissions"] == FOREIGN["permissions"] and data["env"] == FOREIGN["env"]
    assert data["hooks"]["PreToolUse"] == FOREIGN["hooks"]["PreToolUse"]
    assert FOREIGN["hooks"]["PostToolUse"][0] in data["hooks"]["PostToolUse"]
    assert len(data["hooks"]["PostToolUse"]) == 2
    # the guard install is unchanged by the flag
    assert "merge guard installed" in r.stdout

    # a second run changes nothing
    r = _install(out, "--write-lint")
    assert r.returncode == 0, r.stdout + r.stderr
    assert settings.read_bytes() == first

    # the installed command launches the hook (a Python file with a logging fake ruff)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python").symlink_to(sys.executable)         # `python` only, no `python3`
    fake = bindir / "ruff"
    fake.write_text(f"#!{sys.executable}\nimport os, sys\n"
                    "open(os.environ['FAKE_RUFF_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n",
                    encoding="utf-8")
    fake.chmod(0o755)
    src = out / "x.py"
    src.write_text("x = 1\n", encoding="utf-8")
    log = tmp_path / "ruff.log"
    env = {"CLAUDE_PROJECT_DIR": str(out), "FAKE_RUFF_LOG": str(log), "PATH": str(bindir)}
    payload = {"hook_event_name": "PostToolUse", "tool_name": "Edit", "cwd": str(out),
               "tool_input": {"file_path": str(src)}}
    ran = subprocess.run(hook["command"], shell=True, input=json.dumps(payload), env=env,
                         cwd=out, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    assert "x.py" in log.read_text(encoding="utf-8")

    # --no-write-lint removes exactly that entry
    r = _install(out, "--no-write-lint")
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(settings.read_text(encoding="utf-8")) == FOREIGN

    # a foreign hook the user put into the write-lint group survives the removal
    _install(out, "--write-lint")
    mixed = json.loads(settings.read_text(encoding="utf-8"))
    group = next(g for g, _ in _write_lint_entries(mixed))
    group["hooks"].append({"type": "command", "command": "echo mine"})
    settings.write_text(json.dumps(mixed, indent=2), encoding="utf-8")
    r = _install(out, "--no-write-lint")
    assert r.returncode == 0, r.stdout + r.stderr
    left = json.loads(settings.read_text(encoding="utf-8"))
    assert _write_lint_entries(left) == []
    assert {"matcher": "Edit|Write|MultiEdit",
            "hooks": [{"type": "command", "command": "echo mine"}]} in left["hooks"]["PostToolUse"]

    # an unparseable file is refused and left untouched
    broken = b'{"permissions": {"allow": [}\n'
    settings.write_bytes(broken)
    r = _install(out, "--write-lint")
    assert r.returncode != 0
    assert "settings.json" in r.stderr
    assert settings.read_bytes() == broken


def test_plain_install_writes_no_settings(render, tmp_path):
    out = _render(render, tmp_path)
    _git_init(out)
    r = _install(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (out / ".claude/settings.json").exists()


def test_module_doc_names_the_write_lint_opt_in(render, tmp_path):
    doc = (_render(render, tmp_path) / "docs/process/modules/git-hooks.md").read_text(encoding="utf-8")
    flat = " ".join(doc.split("## Install (once per clone)", 1)[1].split("\n## ", 1)[0].split())
    assert ("Optional (Claude): `install_hooks.py --write-lint` adds a non-blocking hook showing "
            "ruff's findings per edited `*.py` file; `--no-write-lint` removes it.") in flat


def test_write_lint_preserves_foreign_commands_with_similar_paths(render, tmp_path):
    out = _render(render, tmp_path)
    _git_init(out)
    settings = out / ".claude/settings.json"
    settings.parent.mkdir(exist_ok=True)
    similar = {"type": "command", "command": "python3 scripts/process/write_lint.py.audit.py"}
    other_type = {"type": "prompt", "prompt": "python3 \"$CLAUDE_PROJECT_DIR/scripts/process/write_lint.py\""}
    mine = {"hooks": {"PostToolUse": [{"matcher": "Edit|Write|MultiEdit",
                                       "hooks": [similar, other_type]}]}}
    settings.write_text(json.dumps(mine), encoding="utf-8")
    r = _install(out, "--write-lint")
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert len(_write_lint_entries(data)) == 1, (data, r.stdout + r.stderr)
    assert data["hooks"]["PostToolUse"][0] == mine["hooks"]["PostToolUse"][0]
    r = _install(out, "--no-write-lint")
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(settings.read_text(encoding="utf-8")) == mine


def _load_installer(out):
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("install_hooks_under_test", out / "scripts/process/install_hooks.py")
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_failed_write_lint_update_preserves_settings_bytes(render, tmp_path):
    resource = pytest.importorskip("resource")  # POSIX: a real write that fails part-way
    out = _render(render, tmp_path)
    _git_init(out)
    settings = out / ".claude/settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps(FOREIGN, indent=2) + "\n", encoding="utf-8")
    assert _install(out, "--write-lint").returncode == 0
    settings.chmod(0o640)
    original = settings.read_bytes()
    limit = 64                                   # far below the rewritten settings

    def small_files():                           # writes past `limit` bytes fail (EFBIG)
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

    r = subprocess.run([sys.executable, "scripts/process/install_hooks.py", "--no-write-lint"],
                       cwd=out, capture_output=True, text=True, preexec_fn=small_files)
    assert settings.read_bytes() == original, r.stdout + r.stderr
    assert settings.stat().st_mode & 0o777 == 0o640
    assert r.returncode == 1, r.stdout + r.stderr
    assert "left unchanged" in r.stderr
    assert not [p.name for p in settings.parent.iterdir() if p.name.endswith(".tmp")]


def test_write_lint_preserves_concurrent_settings_update(render, tmp_path, monkeypatch):
    out = _render(render, tmp_path)
    _git_init(out)
    settings = out / ".claude/settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps(FOREIGN, indent=2) + "\n", encoding="utf-8")
    mod = _load_installer(out)
    real_dumps = json.dumps
    concurrent = dict(FOREIGN, permissions={"allow": ["Bash(ls:*)"], "deny": ["Bash(rm:*)"]})
    saved = (real_dumps(concurrent, indent=2) + "\n").encode()

    def dumps_while_another_save_lands(*a, **k):
        settings.write_bytes(saved)              # another writer saves after our read
        return real_dumps(*a, **k)

    monkeypatch.setattr(mod.json, "dumps", dumps_while_another_save_lands)
    code = mod.main(["--write-lint", str(out)])
    monkeypatch.undo()
    assert settings.read_bytes() == saved        # the new deny survives
    assert code == 1
    assert not [p.name for p in settings.parent.iterdir() if p.name.endswith(".tmp")]


def test_write_lint_can_be_removed_with_a_foreign_pre_push_hook(render, tmp_path):
    out = _render(render, tmp_path)
    _git_init(out)
    assert _install(out, "--write-lint").returncode == 0
    pre_push = out / ".git/hooks/pre-push"
    pre_push.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    pre_push.chmod(0o755)
    r = _install(out, "--no-write-lint")
    settings = json.loads((out / ".claude/settings.json").read_text(encoding="utf-8"))
    assert _write_lint_entries(settings) == [], r.stdout + r.stderr
    assert r.returncode == 0, r.stdout + r.stderr
    assert pre_push.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"


def test_plain_install_accepts_dash_prefixed_root(render, tmp_path):
    out = render(tmp_path / "-app", {"project_name": "d", "modules": {"git_hooks": True}})
    _git_init(out)
    r = subprocess.run([sys.executable, str(out / "scripts/process/install_hooks.py"), "-app"],
                       cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "merge guard installed" in r.stdout
    assert not (out / ".claude/settings.json").exists()
