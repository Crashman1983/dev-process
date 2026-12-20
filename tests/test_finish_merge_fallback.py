"""v2.139 M1 (#536, #394 for finish): the `finish` merge fallback and the first-parent
rule, behind `checks.finish_merge`. Real repositories with a bare origin, a second
clone that moves origin, and the template's own hooks where a test names them."""
import json
import os
import subprocess
import sys
from pathlib import Path

from _helpers import init_repo

PLANS = ".process-work/plans"
JOURNAL = ".process-work/journal"
ROUTE = {"PROCESS_MERGE_ROUTE": "finish"}


def _env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PROCESS_", "PRE_COMMIT", "SKIP", "GIT_"))}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "commit.gpgsign", "GIT_CONFIG_VALUE_0": "false", **(extra or {})}


def _git(root: Path, *args: str, check: bool = True, env: dict | None = None):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          check=check, env=_env(env))


def _rev(root: Path, ref: str) -> str:
    return _git(root, "rev-parse", ref).stdout.strip()


def _remote(bare: Path, ref: str = "main") -> str:
    return subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "--verify", "-q", ref],
                          capture_output=True, text=True).stdout.strip()


def _first_parents(root: Path, ref: str) -> list[str]:
    return _git(root, "rev-list", "--first-parent", ref).stdout.split()


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _arm(root: Path, *, commit: bool = True, **extra) -> None:
    """Arm `checks.finish_merge` in the worktree's testing config (as `merge_suite` is read)."""
    path = root / "docs/process/testing.local.json"
    cfg = json.loads(path.read_text()) if path.is_file() else {}
    cfg.setdefault("checks", {})["finish_merge"] = True
    cfg.update(extra)
    _write(root, "docs/process/testing.local.json", json.dumps(cfg))
    if commit:
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "chore: arm finish_merge")


def _project(render, tmp_path, *, hooks: bool = False, tier: int = 2):
    """main with `shared.txt` on origin; `feature` adds a tier-`tier` plan, `app/widget.py` and
    edits line 2 of `shared.txt`, reviewed (base = fork, head = that commit), then attested."""
    modules = {"git_hooks": True} if hooks else {}
    out = render(tmp_path / "work", {"project_name": "demo", "modules": modules})
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    _write(out, "shared.txt", "one\ntwo\nthree\nfour\nfive\n")
    init_repo(out)
    _git(out, "remote", "add", "origin", str(bare))
    _git(out, "push", "-q", "--no-verify", "-u", "origin", "main")
    fork = _rev(out, "HEAD")
    _git(out, "checkout", "-q", "-b", "feature")
    _write(out, f"{PLANS}/2026-12-20-widget.md", f"# Plan\n\ntier: {tier}\nissue: none\n")
    _write(out, "app/widget.py", "w = 1\n")
    _write(out, "shared.txt", "one\nTWO-feature\nthree\nfour\nfive\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    head = _rev(out, "HEAD")
    _write(out, f"{JOURNAL}/2026-12-20.md",
           f"REVIEW work=widget tier={tier} reviewer=fresh model=cross "
           f"independence=bundle,non-implementing verdict=pass round=1 base={fork} head={head}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "docs: attest")
    if hooks:
        r = subprocess.run([sys.executable, "scripts/process/install_hooks.py"], cwd=out,
                           capture_output=True, text=True, env=_env())
        assert r.returncode == 0, r.stderr
    return out, bare


def _racer(bare: Path, tmp_path: Path, name: str = "racer") -> Path:
    racer = tmp_path / name
    if not racer.exists():
        subprocess.run(["git", "clone", "-q", "-b", "main", str(bare), str(racer)], check=True,
                       capture_output=True, env=_env())
        _git(racer, "config", "user.email", "r@example.com")
        _git(racer, "config", "user.name", "Racer")
    return racer


def _advance_main(bare: Path, tmp_path: Path, rel: str = "shared.txt",
                  text: str = "one\ntwo\nthree\nfour\nFIVE-main\n", msg: str = "feat: main moves") -> str:
    """A second clone moves origin's main (no hooks there) and returns the new tip."""
    racer = _racer(bare, tmp_path)
    _git(racer, "pull", "-q", "--ff-only", "origin", "main")
    _write(racer, rel, text)
    _git(racer, "add", "-A")
    _git(racer, "commit", "-q", "-m", msg)
    _git(racer, "push", "-q", "origin", "main")
    return _rev(racer, "HEAD")


def _finish(root: Path, *args: str, env: dict | None = None):
    return subprocess.run([sys.executable, str(root / "scripts/process/finish.py"), *args, "."],
                          cwd=root, capture_output=True, text=True, env=_env(env))


# --- Task 0: does the merge push accept the landing commit L? -------------------------

def test_task0_a_hand_built_landing_passes_the_real_merge_push(render, tmp_path):
    """Task 0 on the base code: a branch merged main by hand; `L = commit-tree <tip tree>
    -p T -p tip` is pushed to main through the template's installed pre-push and gates."""
    out, bare = _project(render, tmp_path, hooks=True)
    _advance_main(bare, tmp_path)
    _git(out, "fetch", "-q", "origin", "main")
    _git(out, "merge", "-q", "--no-edit", "origin/main")
    archive = f"{PLANS}/archive"
    (out / archive).mkdir(parents=True, exist_ok=True)
    _git(out, "mv", f"{PLANS}/2026-12-20-widget.md", f"{archive}/2026-12-20-widget.md")
    _git(out, "commit", "-q", "-m", "docs: archive plan(s) on merge — 2026-12-20-widget.md")
    tip, t = _rev(out, "HEAD"), _rev(out, "origin/main")
    landing = _git(out, "commit-tree", f"{tip}^{{tree}}", "-p", t, "-p", tip,
                   "-m", "merge: feature into main (finish)").stdout.strip()
    _git(out, "merge", "-q", "--ff-only", landing)
    r = _git(out, "push", "origin", "HEAD:refs/heads/main", check=False, env=ROUTE)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _remote(bare) == landing
    assert t in _first_parents(out, landing)
