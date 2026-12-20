"""v2.139 M2 (#537, first part): D8 keeps a branch's `ui-check: n/a` across a clean merge
of main on an ordinary push, behind `checks.d8_clean_merge` read from the fork point's
committed config. Any other shape (a later commit, an evil merge, a resolution, a merge of a
non-integration branch, a veto, a train leg) keeps the base exactly."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import TEMPLATE_SCRIPTS

UI = "app/ui/button.tsx"
BASE_UI = "a\nb\nc\nd\ne\n"
NA = "chore: label only\n\nui-check: n/a — the visible text is unchanged"
CONFIG = "docs/process/testing.local.json"


def _env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("CI", "PRE_COMMIT_TO_REF", "PRE_COMMIT_REMOTE_BRANCH")
           and not k.startswith(("PROCESS_", "GIT_"))}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "commit.gpgsign", "GIT_CONFIG_VALUE_0": "false"}


def _git(out: Path, *a: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *a], cwd=out, check=check, capture_output=True, text=True, env=_env())


def _write(out: Path, rel: str, data: str) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data)


def _commit(out: Path, msg: str = "work", *, empty: bool = False, **files: str) -> str:
    for rel, data in files.items():
        _write(out, rel.replace("__", "/"), data)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", *(["--allow-empty"] if empty else []), "-m", msg)
    return _git(out, "rev-parse", "HEAD").stdout.strip()


def _cfg(armed: bool) -> str:
    return json.dumps({"areas": {"ui": ["app/ui/**"]}, **({"checks": {"d8_clean_merge": True}} if armed else {})})


@pytest.fixture
def project(render, tmp_path):
    """main carries a five-line UI file; a later main commit arms the flag (the fork point's
    committed config); `feature` forks after it."""
    out = render(tmp_path / "p", {"project_name": "d"})
    _write(out, CONFIG, _cfg(False))
    _write(out, UI, BASE_UI)
    from _helpers import init_repo
    init_repo(out)
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], check=True)
    _git(out, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _commit(out, "chore: arm d8_clean_merge", **{CONFIG: _cfg(True)})
    _git(out, "push", "-q", "-u", "origin", "main")
    _git(out, "checkout", "-q", "-b", "feature")
    return out


def _main_edits(out: Path, text: str = "a\nb\nc\nd\nE-main\n", **more: str) -> str:
    """main moves on origin (UI line 5 by default); the branch fetches it."""
    _git(out, "checkout", "-q", "main")
    sha = _commit(out, "feat: main edits the UI file", **{UI: text, **more})
    _git(out, "push", "-q", "origin", "main")
    _git(out, "checkout", "-q", "feature")
    _git(out, "fetch", "-q", "origin")
    return sha


def _merge_main(out: Path) -> subprocess.CompletedProcess:
    return _git(out, "merge", "-q", "--no-edit", "origin/main", check=False)


def _check(out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(out / "scripts/process/ui_evidence.py"), "check"],
                          cwd=out, capture_output=True, text=True, env=_env())


def _asks_for_pair(r: subprocess.CompletedProcess) -> bool:
    return r.returncode == 1 and "without a fresh before/after pair" in r.stdout


def _ui_then_na(out: Path) -> str:
    _commit(out, "feat: button label", **{UI: "A-branch\nb\nc\nd\ne\n"})
    return _commit(out, NA, empty=True)


def test_clean_merge_keeps_the_na(project):
    """AC-12: the observed case — UI edit, `ui-check: n/a`, a clean merge of main that
    edited another line of the same file: no D8 finding on the branch push."""
    _ui_then_na(project)
    _main_edits(project)
    assert _merge_main(project).returncode == 0
    r = _check(project)
    assert r.returncode == 0 and "without a fresh before/after pair" not in r.stdout, r.stdout


def test_evil_merge_still_counts(project):
    """AC-13: the merge commit also edits the UI file."""
    _ui_then_na(project)
    _main_edits(project)
    assert _git(project, "merge", "-q", "--no-commit", "--no-ff", "origin/main").returncode == 0
    _write(project, UI, "A-branch\nb\nC-evil\nd\nE-main\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "--no-edit")
    assert _asks_for_pair(_check(project))


def test_ui_commit_after_na_still_counts(project):
    """AC-14: a UI commit after the `n/a`, then the clean merge."""
    _ui_then_na(project)
    _commit(project, "feat: more label", **{UI: "A-branch\nB-branch\nc\nd\ne\n"})
    _main_edits(project)
    assert _merge_main(project).returncode == 0
    assert _asks_for_pair(_check(project))


def test_non_integration_merge_still_counts(project):
    """AC-15: the branch merges a non-integration branch that changes the UI file."""
    _ui_then_na(project)
    _git(project, "checkout", "-q", "-b", "other", "origin/main")
    _commit(project, "feat: other", **{UI: "a\nb\nc\nD-other\ne\n"})
    _git(project, "checkout", "-q", "feature")
    assert _git(project, "merge", "-q", "--no-edit", "other", check=False).returncode == 0
    assert _asks_for_pair(_check(project))


def test_resolution_still_counts(project):
    """AC-16: a merge conflict on the UI file, resolved by hand."""
    _ui_then_na(project)
    _main_edits(project, text="A-main\nb\nc\nd\ne\n")
    assert _merge_main(project).returncode != 0
    _write(project, UI, "A-both\nb\nc\nd\ne\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "--no-edit")
    assert _asks_for_pair(_check(project))


def test_merge_retaining_vetoed_ui_still_blocks(project):
    """AC-17: `C` records a `usability: not usable` veto; main edits another line of the same
    file; the merge keeps C's version; a later `ui-check: n/a` follows. D8 still blocks."""
    _commit(project, "feat: button\n\nusability: not usable — the label overflows the button",
            **{UI: "A-branch\nb\nc\nd\ne\n"})
    _main_edits(project)
    assert _git(project, "merge", "-q", "--no-commit", "--no-ff", "origin/main").returncode == 0
    _git(project, "checkout", "HEAD", "--", UI)  # keep C's version of the file
    _git(project, "commit", "-q", "--no-edit")
    _commit(project, NA, empty=True)
    r = _check(project)
    assert r.returncode == 1 and "not usable" in r.stdout, r.stdout


def test_resolution_matching_earlier_auto_merge_still_counts(project):
    """AC-21: after C's `n/a`, a UI edit that conflicts with main; the merge is resolved by
    hand to main's line, so the tip equals git's merge of C with main. D8 asks for the pair."""
    c = _ui_then_na(project)
    _commit(project, "feat: relabel", **{UI: "A-branch\nb\nc\nD-branch\ne\n"})
    _main_edits(project, text="a\nb\nc\nD-main\ne\n")
    assert _merge_main(project).returncode != 0
    _write(project, UI, "A-branch\nb\nc\nD-main\ne\n")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "--no-edit")
    auto = _git(project, "merge-tree", "--write-tree", c, "origin/main").stdout.split()[0]
    assert _git(project, "rev-parse", f"{auto}:{UI}").stdout == _git(project, "rev-parse", f"HEAD:{UI}").stdout
    assert _asks_for_pair(_check(project))


def test_branch_cannot_arm_d8_for_itself(render, tmp_path):
    """AC-18: armed only in the branch's own config, not at the fork point: the base."""
    out = render(tmp_path / "p", {"project_name": "d"})
    _write(out, CONFIG, _cfg(False))
    _write(out, UI, BASE_UI)
    from _helpers import init_repo
    init_repo(out)
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], check=True)
    _git(out, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(out, "push", "-q", "-u", "origin", "main")
    _git(out, "checkout", "-q", "-b", "feature")
    _commit(out, "chore: arm here", **{CONFIG: _cfg(True)})
    _ui_then_na(out)
    _main_edits(out)
    assert _merge_main(out).returncode == 0
    assert _asks_for_pair(_check(out))


def _module():
    sys.path.insert(0, str(TEMPLATE_SCRIPTS))
    spec = importlib.util.spec_from_file_location("_m2_ui_evidence", TEMPLATE_SCRIPTS / "ui_evidence.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_train_leg_equals_base(project, monkeypatch):
    """AC-19: a train leg (`train: merge` of a passenger that merged main after its `n/a`):
    D8's findings equal the base exactly."""
    _ui_then_na(project)
    _main_edits(project)
    assert _merge_main(project).returncode == 0
    _git(project, "checkout", "-q", "-b", "staging", "origin/main")
    _git(project, "merge", "-q", "--no-ff", "-m", "train: merge feature", "feature")
    ue = _module()
    base = _git(project, "rev-parse", "origin/main").stdout.strip()
    assert ue.legs(project, base)[0][2].startswith("train merge")
    armed = ue.d8_findings(project, base)
    monkeypatch.setattr(ue, "_clean_merge_armed", lambda *_a: False, raising=False)
    assert ue.d8_findings(project, base) == armed


def test_a_remote_named_like_the_default_vouches_for_nothing(project, tmp_path):
    """r1 #3: origin's default is `release/train`; a remote named `release` has a branch
    `train` with a UI change. Merging it cleanly after the `n/a` still asks for the pair."""
    _git(project, "push", "-q", "origin", "origin/main:refs/heads/release/train")
    _git(project, "fetch", "-q", "origin")
    _git(project, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release/train")
    other = tmp_path / "release.git"
    subprocess.run(["git", "init", "-q", "--bare", str(other)], check=True)
    _ui_then_na(project)
    _git(project, "checkout", "-q", "-b", "rogue", "origin/main")
    _commit(project, "feat: rogue", **{UI: "a\nb\nc\nD-rogue\ne\n"})
    _git(project, "push", "-q", str(other), "rogue:refs/heads/train")
    _git(project, "checkout", "-q", "feature")
    _git(project, "remote", "add", "release", str(other))
    _git(project, "fetch", "-q", "release")
    assert _git(project, "merge", "-q", "--no-edit", "release/train", check=False).returncode == 0
    assert _asks_for_pair(_check(project))
