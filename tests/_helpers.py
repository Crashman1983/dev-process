"""Shared test helpers to avoid repeating git/write/script-loading boilerplate across suites."""
from __future__ import annotations

import functools
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

TEMPLATE_SCRIPTS = Path(__file__).resolve().parents[1] / "template" / "scripts" / "process"

# Populated by conftest.py so `init_repo()` can graft cached `.git` trees in ~1 ms.
_RENDER_ORIGINS: dict[Path, tuple[bool, dict, dict]] = {}
_GIT_CACHE_FN = None


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=check)


def git_out(root: Path, *args: str) -> str:
    return git(root, *args).stdout.strip()


def write(root: Path, rel: str, text: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def commit(root: Path, rel: str, text: str | bytes, msg: str) -> str:
    write(root, rel, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)
    return git_out(root, "rev-parse", "HEAD")


def init_repo(out: Path, *, branch: str = "main", msg: str = "base") -> None:
    """Initialize a git repo in `out` with an initial commit.

    When `out` was just produced by `render()`, grafts the cached `.git` directory
    (avoiding `git init`, `git config` x2, 164-file `git add -A`, and `git commit`)
    and amends only if files were modified between `render()` and `init_repo()`.
    """
    key = out.resolve()
    origin = _RENDER_ORIGINS.pop(key, None)
    if os.name != "nt" and origin is not None and _GIT_CACHE_FN is not None and not (out / ".git").exists():
        raw, data, kwargs = origin
        cached = _GIT_CACHE_FN(raw, data, kwargs, branch=branch, message=msg)
        shutil.copytree(cached / ".git", out / ".git", symlinks=True)
        if git_out(out, "status", "--porcelain"):
            git(out, "add", "-A")
            git(out, "commit", "-q", "--amend", "--no-edit")
        return
    git(out, "init", "-q", "-b", branch)
    git(out, "config", "user.email", "t@t")
    git(out, "config", "user.name", "t")
    git(out, "add", "-A")
    git(out, "commit", "-q", "-m", msg)


def run_py(script: Path, *args: str, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=cwd or script.parent,
        capture_output=True,
        text=True,
        env=env,
    )


@functools.lru_cache(maxsize=None)
def load_script(path: Path, mod_name: str | None = None):
    """Load a process script once per path (cached, bytecode-free, sibling imports wired)."""
    script_dir = str(path.parent)
    added = script_dir not in sys.path
    if added:
        sys.path.insert(0, script_dir)
    try:
        name = mod_name or f"_cached_{path.stem}"
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        if added and script_dir in sys.path:
            sys.path.remove(script_dir)
