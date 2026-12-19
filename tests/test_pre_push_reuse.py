"""v2.119 plan P (#499): a push on a tree that already passed runs no tests again.

T1 — uncommitted notes (prose or media under `.process-work/`) do not cost the stamp;
T2 — a notes-only commit made during the run does not cost it either;
T3 — the delta rule: a branch push whose change since the newest stamped ancestor
     with the same `reach` (configuration, lane, code-path set) is quiet runs the gates only.

Real pushes through the installed guard, as in `test_pre_push.py` (whose fixture and
probes this module reuses). Plan: docs/analysis/2026-12-02-v2.119-push.md.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_pre_push import (STACK, _certify, _env, _lane_cache, _make_project, _probe, _push, _remote,
                           _remote_cfg, _write)

CFG = "docs/process/testing.local.json"


@pytest.fixture
def project(render, tmp_path):
    return _make_project(render, tmp_path)

DELTA = "only in bookkeeping and inert paths — passed before, no tests to run"
ROUTE = {"PROCESS_MERGE_ROUTE": "finish"}


def _cfg(out, **extra) -> dict:
    data = json.loads((out / CFG).read_text())
    data.update(extra)
    return data


def _land_inert(out, git, globs=("docs/notes/**",), cfg: dict | None = None):
    """`areas.inert` on the integration branch (pushed, so `origin/main` has it), merged into `feature`."""
    git("checkout", "-q", "main")
    data = cfg or _cfg(out)
    data["areas"] = {"inert": list(globs)}
    _write(out, CFG, json.dumps(data))
    git("commit", "-qam", "inert")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("merge", "-q", "--no-edit", "main")


def _commit(out, git, files: dict, msg="change"):
    for rel, text in files.items():
        _write(out, rel, text)
    git("add", "-A")
    git("commit", "-qm", msg)
    return git("rev-parse", "HEAD").stdout.strip()


def _stamps(out, git) -> list[str]:
    p = git("rev-parse", "--git-path", "process-push-ok").stdout.strip()
    path = Path(p) if Path(p).is_absolute() else out / p
    return path.read_text().splitlines() if path.exists() else []


def _runner(code: str) -> dict:
    """A stack whose runner probes `t` and then runs `code` (git calls in the checkout)."""
    full = ("import os, subprocess, sys; open(os.environ['PROBE'], 'a').write('t\\n')\n"
            "def g(*a): subprocess.run(['git', *a], check=True, stdout=subprocess.DEVNULL)\n" + code)
    return {**STACK, "runner": [sys.executable, "-c", full, "{paths}"]}


def _head(git) -> str:
    return git("rev-parse", "HEAD").stdout.strip()


# --- T1: notes left uncommitted --------------------------------------------------------

def test_uncommitted_notes_keep_the_tree_stamp(project, tmp_path):
    """F2 (the #3174 shape): a review note sat untracked while the code push ran."""
    out, bare, git = project
    _write(out, ".process-work/reviews/r.md", "review\n")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "uncommitted notes left aside (1 file(s))" in r.stderr, r.stderr
    _probe(tmp_path)
    _commit(out, git, {}, "attest")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "gates only" in r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]


def test_a_deleted_note_keeps_the_tree_stamp(project, tmp_path):
    """F2, second case: a tracked note deleted in the working tree (` D`)."""
    out, bare, git = project
    _commit(out, git, {".process-work/journal/j.md": "old\n"}, "journal")
    (out / ".process-work/journal/j.md").unlink()
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "uncommitted notes left aside (1 file(s))" in r.stderr, r.stderr
    _probe(tmp_path)
    git("add", "-A")
    git("commit", "-qm", "drop journal")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "gates only" in r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]


def test_an_uncommitted_script_under_process_work_blocks_the_stamp(project, tmp_path):
    """L12: a `conftest.py` there could steer a recursing run."""
    out, bare, git = project
    _write(out, ".process-work/conftest.py", "x = 1\n")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — the worktree is not clean (.process-work/conftest.py)" in r.stderr, \
        r.stderr


def test_a_staged_rename_into_notes_blocks_the_stamp(project, tmp_path):
    """L12b: a rename entry is never a note."""
    out, bare, git = project
    _commit(out, git, {".process-work/a.md": "a\n"}, "note")
    (out / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    git("mv", ".process-work/a.md", ".process-work/reviews/x.md")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — the worktree is not clean" in r.stderr, r.stderr


def test_an_untracked_symlink_named_like_a_note_blocks_the_stamp(project, tmp_path):
    """L12b: a symlink to a regular file is listed as a file — only the symlink rule catches it."""
    out, bare, git = project
    (out / ".process-work/reviews").mkdir(parents=True, exist_ok=True)
    (out / ".process-work/reviews/x.md").symlink_to(out / "app/code.py")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — the worktree is not clean (.process-work/reviews/x.md)" in r.stderr, \
        r.stderr


def test_a_note_does_not_lift_another_stamp_condition(project, tmp_path):
    """L12c: a narrowing variable still refuses the stamp, and nothing is said about notes."""
    out, bare, git = project
    _write(out, CFG, json.dumps({"certificate_env": ["NARROW"], "stacks": {"app": STACK}}))
    git("commit", "-qam", "narrow")
    _write(out, ".process-work/reviews/r.md", "review\n")
    r = _push(git, "origin", "feature", env={"NARROW": "1"})
    assert r.returncode == 0 and "no stamp — NARROW is set" in r.stderr, r.stderr
    assert "left aside" not in r.stderr


def test_stamp_clean_parses_status_nul(project, tmp_path):
    """L12d: the trailing NUL of `status -z`; a clean tree and a notes-only tree."""
    out, bare, git = project
    code = ("import sys; sys.path.insert(0, 'scripts/process'); from pathlib import Path; "
            "import pre_push; print(pre_push._stamp_clean(Path('.')))")
    run = lambda: subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True,  # noqa: E731
                                 text=True, env=_env(tmp_path)).stdout.strip()
    assert run() == "(None, 0)"
    _write(out, ".process-work/a.md", "a\n")
    _write(out, ".process-work/sub/b.png", "b")
    assert run() == "(None, 2)"


def _call(out, tmp_path, expr: str) -> str:
    code = ("import sys; sys.path.insert(0, 'scripts/process'); from pathlib import Path; "
            f"import pre_push; print({expr})")
    return subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True,
                          env=_env(tmp_path)).stdout.strip()


def test_raw_entries_parses_and_rejects(project, tmp_path):
    """Code review r1: only the trailing NUL is dropped; every malformed record is None."""
    out, bare, git = project
    z = "0" * 40
    ok = f":100644 100644 {z} {z} M\\0a.md\\0:000000 100644 {z} {z} A\\0b.md\\0"
    assert _call(out, tmp_path, f"pre_push._raw_entries(b'{ok}')") == \
        "[('100644', '100644', 'a.md'), ('000000', '100644', 'b.md')]"
    assert _call(out, tmp_path, "pre_push._raw_entries(b'')") == "[]"
    for bad in ("\\0", "\\0\\0", f"::100644 100644 100644 {z} {z} {z} MM\\0a.md\\0",
                f":100644 100644 {z} {z} R100\\0a.md\\0b.md\\0", f":100644 100644 {z} {z} M\\0\\0",
                f":100644 100644 {z} {z} M\\0", f":100644 100644 {z} M\\0a.md\\0",
                f":100644 100644 {z} {z} \\0a.md\\0", f"\\0:100644 100644 {z} {z} M\\0a.md\\0"):
        assert _call(out, tmp_path, f"pre_push._raw_entries(b'{bad}')") == "None", bad


def test_a_note_that_made_the_gates_green_leaves_no_sha_stamp(project, tmp_path):
    """L18 (refute r1 attack 3): the gates read the working tree, so a stamp written
    with a note left aside must not let the same commit skip them later."""
    out, bare, git = project
    _write(out, ".process-work/reviews/r.md", "review\n")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "left aside" in r.stderr, r.stderr
    assert not any(line.startswith("sha ") for line in _stamps(out, git))
    (out / ".process-work/reviews/r.md").unlink()
    _probe(tmp_path)
    r = _push(git, "origin", "feature:refs/heads/copy")
    assert r.returncode == 0 and "gates only" in r.stderr, r.stderr
    assert "— nothing to run" not in r.stderr
    assert _probe(tmp_path) == ["g"]


# --- T2: commits made during the run ---------------------------------------------------

def _run_during(out, git, code: str):
    _write(out, CFG, json.dumps({"stacks": {"app": _runner(code)}}))
    git("commit", "-qam", "committing runner")


def test_a_notes_commit_made_during_the_run_keeps_the_tree_stamp(project, tmp_path):
    """F3: the attest commit written while the push's tests ran."""
    out, bare, git = project
    _run_during(out, git, "import os; os.makedirs('.process-work', exist_ok=True)\n"
                          "open('.process-work/r.md', 'w').write('attest')\n"
                          "g('add', '.process-work/r.md'); g('commit', '-qm', 'attest')")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp" not in r.stderr, r.stderr
    _probe(tmp_path)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "gates only" in r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]


def test_a_script_committed_under_process_work_during_the_run_voids_the_stamp(project, tmp_path):
    """L19 (refute r1 attack 4)."""
    out, bare, git = project
    _run_during(out, git, "import os; os.makedirs('.process-work', exist_ok=True)\n"
                          "open('.process-work/conftest.py', 'w').write('x = 1')\n"
                          "g('add', '.process-work/conftest.py'); g('commit', '-qm', 'script')")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — HEAD or the tree moved during the run" in r.stderr, r.stderr
    assert ".process-work/conftest.py" in r.stderr


def test_a_code_commit_and_its_revert_during_the_run_void_the_stamp(project, tmp_path):
    """L19b (refute r2 attack 2): the end tree is unchanged, a commit in between was code."""
    out, bare, git = project
    _run_during(out, git, "old = open('app/code.py').read()\n"
                          "open('app/code.py', 'w').write('x = 99\\n'); g('commit', '-qam', 'code')\n"
                          "open('app/code.py', 'w').write(old); g('commit', '-qam', 'revert')")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — HEAD or the tree moved during the run (app/code.py)" in r.stderr, \
        r.stderr


def test_a_gitlink_bump_and_revert_during_the_run_void_the_stamp(project, tmp_path):
    """L19c (r3, isolated in r4): a submodule under `ignore = all` is bumped and reverted,
    each with a note — the end tree is unchanged, only T2's listing sees the gitlink."""
    out, bare, git = project
    one = _head(git)
    two = git("rev-parse", "HEAD~1").stdout.strip()
    _write(out, ".gitmodules", '[submodule "vendor/lib"]\n\tpath = vendor/lib\n\turl = ./lib\n\tignore = all\n')
    (out / "vendor/lib").mkdir(parents=True)  # an unpopulated submodule: `add -A` keeps the gitlink
    git("update-index", "--add", "--cacheinfo", f"160000,{one},vendor/lib")
    git("add", ".gitmodules")
    git("commit", "-qm", "submodule")
    bump = ("import os; os.makedirs('.process-work', exist_ok=True)\n"
            f"g('update-index', '--cacheinfo', '160000,{two},vendor/lib')\n"
            f"open('.process-work/a.md', 'w').write('a'); g('add', '.process-work/a.md'); g('commit', '-qm', 'bump')\n"
            f"g('update-index', '--cacheinfo', '160000,{one},vendor/lib')\n"
            f"open('.process-work/b.md', 'w').write('b'); g('add', '.process-work/b.md'); g('commit', '-qm', 'back')")
    _run_during(out, git, bump)
    git("config", "diff.ignoreSubmodules", "all")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — HEAD or the tree moved during the run (vendor/lib)" in r.stderr, \
        r.stderr


def test_an_amend_during_the_run_voids_the_stamp(project, tmp_path):
    """Code review r1: HEAD moved to a commit that does not descend from the pushed one
    (a note amended in) — the evidence tree is equal, the ancestry guard refuses."""
    out, bare, git = project
    _run_during(out, git, "import os; os.makedirs('.process-work', exist_ok=True)\n"
                          "open('.process-work/r.md', 'w').write('n')\n"
                          "g('add', '.process-work/r.md'); g('commit', '-q', '--amend', '--no-edit')")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "no stamp — HEAD or the tree moved during the run (to a commit that does not " \
        "descend from" in r.stderr, r.stderr


def test_a_notes_commit_during_the_gates_leaves_no_sha_stamp_for_the_unjudged_head(project, tmp_path):
    """L20 (Neon r1/r2): the gates judged a later HEAD than the pushed one."""
    out, bare, git = project
    flag = tmp_path / "committed"
    gate = ("import os, subprocess; open(os.environ['PROBE'], 'a').write('g\\n')\n"
            f"if not os.path.exists({str(flag)!r}):\n"
            f"    open({str(flag)!r}, 'w').close(); os.makedirs('.process-work', exist_ok=True)\n"
            "    open('.process-work/n.md', 'w').write('n')\n"
            "    subprocess.run(['git', 'add', '.process-work/n.md'], check=True)\n"
            "    subprocess.run(['git', 'commit', '-qm', 'note'], check=True)\n")
    _write(out, "docs/process/gates.local.json", json.dumps({"probe": {"module": None, "exec": [
        sys.executable, "-c", gate]}}))
    git("commit", "-qam", "committing gate")
    h0 = _head(git)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0, r.stderr
    assert _head(git) != h0 and not any(line.startswith(f"sha {h0}") for line in _stamps(out, git))
    git("checkout", "-q", h0)
    _probe(tmp_path)
    r = _push(git, "origin", "HEAD:refs/heads/copy")
    assert r.returncode == 0 and "gates only" in r.stderr, r.stderr
    assert "— nothing to run" not in r.stderr
    assert _probe(tmp_path) == ["g"]


# --- T3: the delta rule ----------------------------------------------------------------

def _stamped(out, git, tmp_path, globs=("docs/notes/**",)):
    _land_inert(out, git, globs)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr
    return _head(git)


def test_an_inert_edit_and_an_attest_on_a_stamped_head_run_the_gates_only(project, tmp_path):
    """F1."""
    out, bare, git = project
    s = _stamped(out, git, tmp_path)
    p1 = _commit(out, git, {"docs/notes/plan.md": "x\n", ".process-work/reviews/r.md": "x\n"}, "attest")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and f"{p1[:10]} differs from {s[:10]} {DELTA}" in r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]
    assert not any(line.startswith(f"reach {p1}") for line in _stamps(out, git))
    r = _push(git, "origin", "feature:refs/heads/copy")
    assert r.returncode == 0 and "passed this push before" in r.stderr, r.stderr
    p2 = _commit(out, git, {"docs/notes/more.md": "y\n"}, "more")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and f"{p2[:10]} differs from {s[:10]}" in r.stderr, r.stderr


def test_the_delta_rule_reaches_back_over_an_unstamped_inert_commit(project, tmp_path):
    """F4."""
    out, bare, git = project
    s = _stamped(out, git, tmp_path)
    _commit(out, git, {"docs/notes/plan.md": "x\n"}, "plan")
    _commit(out, git, {".process-work/reviews/r.md": "x\n"}, "attest")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and f"differs from {s[:10]}" in r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]


def test_a_code_file_beside_the_attest_runs_the_selection(project, tmp_path):
    """L2 (the issue's second test)."""
    out, bare, git = project
    _stamped(out, git, tmp_path)
    _commit(out, git, {"app/code.py": "x = 3\n", ".process-work/r.md": "x\n"})
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_an_unstamped_code_commit_before_an_inert_commit_runs_the_selection(project, tmp_path):
    """L2b: the delta is S..head, not head~1..head."""
    out, bare, git = project
    _stamped(out, git, tmp_path)
    _commit(out, git, {"app/code.py": "x = 4\n"}, "code")
    _commit(out, git, {"docs/notes/plan.md": "x\n", ".process-work/r.md": "x\n"}, "attest")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr
    assert DELTA not in r.stderr


def test_a_submodule_bump_under_ignore_all_runs_the_selection(project, tmp_path):
    """L2c (r3 block): `ignore = all` hides the gitlink from a plain `git diff`."""
    out, bare, git = project
    one = _head(git)
    two = git("rev-parse", "HEAD~1").stdout.strip()
    _write(out, ".gitmodules", '[submodule "vendor/lib"]\n\tpath = vendor/lib\n\turl = ./lib\n\tignore = all\n')
    (out / "vendor/lib").mkdir(parents=True)  # an unpopulated submodule: `add -A` keeps the gitlink
    git("update-index", "--add", "--cacheinfo", f"160000,{one},vendor/lib")
    git("add", ".gitmodules")
    git("commit", "-qm", "submodule")
    git("config", "diff.ignoreSubmodules", "all")
    _stamped(out, git, tmp_path)
    git("update-index", "--cacheinfo", f"160000,{two},vendor/lib")
    _commit(out, git, {".process-work/reviews/r.md": "x\n", "docs/notes/n.md": "n\n"}, "bump")
    assert git("ls-tree", "HEAD", "vendor/lib").stdout.split()[2] == two
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr
    assert DELTA not in r.stderr


def test_an_inert_path_turned_into_a_symlink_runs_the_selection(project, tmp_path):
    """L2d (r3 sweep)."""
    out, bare, git = project
    _land_inert(out, git)
    _commit(out, git, {"docs/notes/plan.md": "x\n"}, "plan")
    assert _push(git, "origin", "feature").returncode == 0
    _probe(tmp_path)
    (out / "docs/notes/plan.md").unlink()
    (out / "docs/notes/plan.md").symlink_to("../../app/code.py")
    _commit(out, git, {".process-work/r.md": "x\n"}, "link")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_a_committed_testing_config_change_in_the_delta_runs_the_selection(project, tmp_path):
    """L3 (the issue's third test, first half)."""
    out, bare, git = project
    _stamped(out, git, tmp_path)
    data = _cfg(out)
    data["stacks"]["app"]["timeout"] = 1234
    _commit(out, git, {CFG: json.dumps(data), ".process-work/r.md": "x\n"}, "config")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_an_untracked_config_change_defeats_the_delta_rule(project, tmp_path):
    """L4."""
    out, bare, git = project
    _land_inert(out, git)
    git("rm", "-q", "--cached", CFG)
    (out / ".git/info/exclude").write_text(CFG + "\n")
    git("commit", "-qm", "local config")
    assert _push(git, "origin", "feature").returncode == 0
    red = _cfg(out)
    red["stacks"]["app"] = {**STACK, "runner": [sys.executable, "-c", "raise SystemExit(1)", "{paths}"]}
    _write(out, CFG, json.dumps(red))
    _commit(out, git, {"docs/notes/plan.md": "x\n"}, "plan")
    r = _push(git, "origin", "feature:refs/heads/copy")
    assert r.returncode != 0 and not _remote(bare, "copy"), r.stderr


def test_a_lane_fingerprint_change_defeats_the_delta_rule(project, tmp_path):
    """L5 (the issue's third test, second half)."""
    out, bare, git = project
    _land_inert(out, git, cfg=_remote_cfg())
    _lane_cache(out, "a" * 16)
    assert _push(git, "origin", "feature").returncode == 0
    assert "t app_tests" in _probe(tmp_path)
    _commit(out, git, {"docs/notes/plan.md": "x\n"}, "plan")
    _lane_cache(out, "b" * 16)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_an_inert_named_test_input_in_the_delta_runs_the_selection(project, tmp_path):
    """L6."""
    out, bare, git = project
    _stamped(out, git, tmp_path, globs=("docs/notes/**", "app_tests/**"))
    _commit(out, git, {"app_tests/data.md": "x\n"}, "fixture")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_a_merge_push_of_a_stamped_head_plus_inert_runs_the_merge_suite(project, tmp_path):
    """L7."""
    out, bare, git = project
    _stamped(out, git, tmp_path)
    _commit(out, git, {"docs/notes/plan.md": "x\n", ".process-work/r.md": "x\n"}, "attest")
    r = _push(git, "origin", "HEAD:main", env=ROUTE)
    assert r.returncode == 0 and "m" in _probe(tmp_path), r.stderr


def test_a_merge_stamp_plus_inert_still_runs_the_merge_suite(project, tmp_path):
    """L7b."""
    out, bare, git = project
    _land_inert(out, git)
    base = git("rev-parse", "origin/main").stdout.strip()
    r = _push(git, "origin", "HEAD:main", env=ROUTE)
    assert r.returncode == 0 and "m" in _probe(tmp_path), r.stderr
    git("update-ref", "refs/remotes/origin/main", base)
    _commit(out, git, {"docs/notes/plan.md": "x\n", ".process-work/r.md": "x\n"}, "attest")
    r = _push(git, "origin", "HEAD:main", env=ROUTE)
    assert r.returncode == 0 and "m" in _probe(tmp_path), r.stderr


def test_inert_only_on_the_branch_defeats_the_delta_rule(project, tmp_path):
    """L8."""
    out, bare, git = project
    _commit(out, git, {CFG: json.dumps(_cfg(out, areas={"inert": ["docs/notes/**"]}))}, "inert here")
    assert _push(git, "origin", "feature").returncode == 0
    _probe(tmp_path)
    _commit(out, git, {"docs/notes/plan.md": "x\n"}, "plan")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_an_amended_head_gets_no_delta_reuse(project, tmp_path):
    """L9."""
    out, bare, git = project
    _stamped(out, git, tmp_path)
    _write(out, "docs/notes/plan.md", "x\n")
    git("add", "-A")
    git("commit", "-q", "--amend", "--no-edit")
    r = _push(git, "origin", "feature:refs/heads/copy")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_a_red_gate_refuses_an_attest_push_on_a_delta_hit(project, tmp_path):
    """L11."""
    out, bare, git = project
    flag = tmp_path / "red"
    gate = ("import os; open(os.environ['PROBE'], 'a').write('g\\n'); "
            f"raise SystemExit(1 if os.path.exists({str(flag)!r}) else 0)")
    _write(out, "docs/process/gates.local.json", json.dumps({"probe": {"module": None, "exec": [
        sys.executable, "-c", gate]}}))
    git("commit", "-qam", "gate with a switch")
    _stamped(out, git, tmp_path)
    before = _remote(bare, "feature")
    _commit(out, git, {"docs/notes/plan.md": "x\n"}, "plan")
    flag.write_text("")
    r = _push(git, "origin", "feature")
    assert r.returncode != 0 and _remote(bare, "feature") == before, r.stderr


def test_a_reverted_main_file_after_a_merge_defeats_the_delta_rule(project, tmp_path):
    """L15 (refute r1 attack 1, the r2 setup): the fork point moved, the delta is quiet,
    `proved` is equal — only the code-path set in `reach` differs."""
    out, bare, git = project
    git("checkout", "-q", "main")
    _commit(out, git, {"app/pay.py": "p = 1\n"}, "pay")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("merge", "-q", "--no-edit", "main")
    s = _stamped(out, git, tmp_path)
    git("checkout", "-q", "main")
    _commit(out, git, {"app/pay.py": "p = 2\n"}, "pay 2")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("merge", "-q", "--no-edit", "main")
    git("checkout", s, "--", "app/pay.py")
    _commit(out, git, {"docs/notes/why.md": "why\n"}, "keep the old pay")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr
    assert DELTA not in r.stderr


def test_a_stamp_of_an_empty_change_defeats_the_delta_rule(project, tmp_path):
    """L16 (refute r1 attack 2): a branch made on a main commit that main later dropped."""
    out, bare, git = project
    _land_inert(out, git)
    git("checkout", "-q", "main")
    m0 = _head(git)
    _commit(out, git, {"app/code.py": "x = 7\n"}, "m1")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "-b", "work")
    assert _push(git, "origin", "work").returncode == 0
    _probe(tmp_path)
    git("push", "-q", "--no-verify", "-f", "origin", f"{m0}:main")
    git("branch", "-f", "main", m0)
    git("fetch", "-q", "origin")
    _commit(out, git, {"docs/notes/why.md": "why\n"}, "why")
    r = _push(git, "origin", "work")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_a_tree_hit_after_merge_ours_seeds_no_delta(project, tmp_path):
    """L16b (r2 block): `merge -s ours main` keeps the tree — a `tree` hit, no test ran —
    while the code set gains main's file; no `reach` may be written for it."""
    out, bare, git = project
    _stamped(out, git, tmp_path)
    git("checkout", "-q", "main")
    _commit(out, git, {"app/pay.py": "p = 1\n"}, "pay")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("merge", "-q", "-s", "ours", "--no-edit", "main")
    merged = _head(git)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "gates only" in r.stderr, r.stderr
    _probe(tmp_path)
    assert not any(line.startswith(f"reach {merged}") for line in _stamps(out, git))
    _commit(out, git, {"docs/notes/why.md": "why\n"}, "why")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_a_certificate_hit_seeds_no_delta(project, tmp_path):
    """L16c (r2 block): a push certificate spares the push its tests — no `reach`."""
    out, bare, git = project
    _land_inert(out, git)
    certified = _head(git)
    _certify(out, tmp_path, "push", None)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "push certificate of tree" in r.stdout + r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]
    assert not any(line.startswith(f"reach {certified}") for line in _stamps(out, git))
    _commit(out, git, {"docs/notes/why.md": "why\n"}, "why")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr


def test_a_path_that_became_a_test_input_breaks_the_chain(project, tmp_path):
    """L17 (refute r1 attack 5)."""
    out, bare, git = project
    s = _stamped(out, git, tmp_path)
    _commit(out, git, {"docs/notes/a.md": "a\n"}, "a")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and f"differs from {s[:10]}" in r.stderr, r.stderr
    _probe(tmp_path)
    git("checkout", "-q", "main")
    data = _cfg(out)
    data["stacks"]["app"]["pins"] = {"docs/notes/a.md": ["app_tests"]}
    _commit(out, git, {CFG: json.dumps(data)}, "pin")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")  # the pin lives on origin/main only: `proved` stays equal
    _commit(out, git, {"docs/notes/b.md": "b\n"}, "b")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr
    assert DELTA not in r.stderr


def test_ui_fixture_manifest_is_a_note_but_other_json_is_not(render, tmp_path):
    """Integration review (Neon 2): plan U makes `reviews/<story>/ui-fixture.json` the
    first tracked JSON under `.process-work/`; leaving it aside must not cost the stamp,
    while any other JSON there (config-like) still does."""
    import importlib
    out = render(tmp_path, {"project_name": "n", "modules": {}})
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        for m in ("pre_push", "quiet", "certificate"):
            sys.modules.pop(m, None)
        pp = importlib.import_module("pre_push")
        assert pp._is_note(".process-work/reviews/card/ui-fixture.json")
        assert pp._is_note(".process-work/reviews/card/after-x.png")
        assert not pp._is_note(".process-work/reviews/card/other.json")
        assert not pp._is_note(".process-work/ui-fixture.json")
        assert not pp._is_note("src/ui-fixture.json")
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for m in ("pre_push", "quiet", "certificate"):
            sys.modules.pop(m, None)


def test_a_shadow_key_keeps_the_push_stamp(project, tmp_path):
    out, bare, git = project
    git("rm", "-q", "--cached", CFG)
    (out / ".git/info/exclude").write_text(CFG + "\n")
    git("commit", "-qm", "ignore local test config")
    assert _push(git, "origin", "feature").returncode == 0
    before = _stamps(out, git)
    assert any(line.startswith(f"sha {_head(git)} branch ") for line in before)
    (tmp_path / "probe").unlink(missing_ok=True)
    _write(out, CFG, json.dumps(_cfg(out, select_shadow={"select_stacks": ["app"], "full_paths": []})))
    r = _push(git, "origin", "feature:refs/heads/copy")
    assert r.returncode == 0 and _remote(bare, "copy") == _head(git), r.stderr
    assert _probe(tmp_path) == []
    assert _stamps(out, git) == before


def test_a_committed_opt_in_is_an_ordinary_config_change(project, tmp_path):
    out, _, git = project
    _stamped(out, git, tmp_path)
    before = _stamps(out, git)
    data = _cfg(out, select_shadow={"select_stacks": ["app"], "full_paths": []})
    head = _commit(out, git, {CFG: json.dumps(data)}, "opt into shadow")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "t app_tests" in _probe(tmp_path), r.stderr
    old_sha = next(row for row in before if row.startswith("sha "))
    _, _, klass, scope, proved, modes, base = old_sha.split()
    assert modes.startswith("modes=") and base.startswith("base=")
    assert f"sha {head} {klass} {scope} {proved} {modes} {base}" in _stamps(out, git)


def test_no_train_select_keeps_the_stamp(project, tmp_path):
    out, bare, git = project
    _stamped(out, git, tmp_path)
    before = _stamps(out, git)
    result = _push(git, "origin", "feature:refs/heads/copy")
    assert result.returncode == 0 and _remote(bare, "copy") == _head(git), result.stderr
    assert _probe(tmp_path) == [] and _stamps(out, git) == before


def test_a_selection_hit_writes_no_stamp(project, tmp_path):
    # Exercise the frame with a certified response from its suite boundary.
    out, _, git = project
    _commit(out, git, {"app/code.py": "x = 723\n"})
    snippet = """
import os, sys
from pathlib import Path
sys.path.insert(0, "scripts/process")
import merge_route, pre_push, test_select

def selected(*args, hits, **kwargs):
    hits.append("merge-select")
    return 0

test_select.run = selected
pre_push._gates = lambda *args: 0
line = merge_route.parse_ref_lines(sys.argv[1])
raise SystemExit(pre_push.run(Path.cwd(), line, {**os.environ, "PROCESS_MERGE_ROUTE": "train"}))
"""
    line = f"HEAD {_head(git)} refs/heads/main {git('rev-parse', 'origin/main').stdout.strip()}"
    result = subprocess.run([sys.executable, "-c", snippet, line], cwd=out, env=_env(tmp_path),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "a selection certificate is no full pass" in result.stderr
    assert not _stamps(out, git)


# --- v2.135 U6.2 (`checks.reuse_gates`): the exact-SHA push asks the gate runner ------------

@pytest.mark.parametrize("armed", [False, True], ids=["flags-off", "armed"])
def test_gate_lookup_on_exact_sha(project, tmp_path, armed):
    """AC-14: armed, the exact-SHA hit no longer returns early — it reuses the tests and
    launches the gate runner. The gate receipt is bound to the push destinations the gates
    are told (review B4-r3 #2): a push of the same head to another ref runs the gates; the
    same destination again reuses its receipt; without that receipt the gates run and the
    tests stay reused. Flags off: the base early return."""
    import shutil
    out, bare, git = project
    # a cacheable probe gate (`exec` local gates never stamp)
    _write(out, "scripts/probe_gate.py", "import os; open(os.environ['PROBE'], 'a').write('g\\n')\n")
    _write(out, "docs/process/gates.local.json",
           json.dumps({"probe": {"module": None, "command": ["scripts/probe_gate.py"]}}))
    if armed:
        _write(out, CFG, json.dumps(_cfg(out, checks={"reuse_gates": True})))
    git("add", "-A")
    git("commit", "-qm", "a cacheable probe gate")
    r = _push(git, "origin", "feature")
    assert r.returncode == 0, r.stderr
    assert _probe(tmp_path) == ["g", "t app_tests"]
    r = _push(git, "origin", "feature:refs/heads/copy")
    assert r.returncode == 0 and "passed this push before" in r.stderr, r.stderr
    if not armed:
        assert _probe(tmp_path) == []
        assert "nothing to run" in r.stderr, r.stderr
        return
    assert "tests not run again" in r.stderr and "nothing to run" not in r.stderr, r.stderr
    # another destination: the first push's receipt does not answer — the gates run
    assert "— cached" not in r.stdout + r.stderr, r.stdout + r.stderr
    assert _probe(tmp_path) == ["g"]
    git("push", "-q", "--no-verify", "origin", ":refs/heads/copy")
    r = _push(git, "origin", "feature:refs/heads/copy")  # the same destination again
    assert r.returncode == 0 and "tests not run again" in r.stderr, r.stderr
    assert "— cached" in r.stdout + r.stderr, r.stdout + r.stderr  # the runner's receipt answered
    assert _probe(tmp_path) == []
    shutil.rmtree(out / ".git/process-gates-ok")  # no receipt: the runner runs the gates
    r = _push(git, "origin", "feature:refs/heads/copy2")
    assert r.returncode == 0 and "tests not run again" in r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]


# --- review B4-r1 #7: a bound stamp names the selection's own range -------------------------

@pytest.mark.parametrize("flags", [
    pytest.param(None, marks=pytest.mark.xfail(strict=True, reason="base: the tree stamp ignores the range"),
                 id="off"),
    pytest.param({"checks": {"receipt_binding": True}}, id="armed")])
def test_a_bound_stamp_is_not_reused_under_another_selection_range(project, tmp_path, flags):
    """No integration ref: the selector falls back to the advertised old ref, while the form
    gate's base is `none`. The same tree pushed over two different old refs selects from two
    ranges; bound, the second push tests again."""
    out, bare, git = project
    if flags:
        _write(out, CFG, json.dumps(_cfg(out, **flags)))
        git("commit", "-qam", "arm")
    c1 = _head(git)
    main = git("rev-parse", "main").stdout.strip()
    git("push", "-q", "--no-verify", "origin", f"{main}:refs/heads/x", f"{c1}:refs/heads/y")
    c2 = _commit(out, git, {"app/more.py": "y = 1\n"})
    git("branch", "-q", "-D", "main")
    git("update-ref", "-d", "refs/remotes/origin/main")
    git("update-ref", "-d", "refs/remotes/origin/feature")
    r = _push(git, "origin", "feature:refs/heads/x")  # old ref = main: the range main..c2
    assert r.returncode == 0, r.stderr
    assert any(line.startswith("t") for line in _probe(tmp_path)), r.stderr
    r = _push(git, "origin", "feature:refs/heads/y")  # the same tree, old ref c1: the range c1..c2
    assert r.returncode == 0 and _head(git) == c2, r.stderr
    assert any(line.startswith("t") for line in _probe(tmp_path)), r.stderr


# --- review B4-r3 #3: under binding, a certificate's green leaves no push stamp --------------

@pytest.mark.parametrize("armed", [False, True], ids=["flags-off", "armed"])
def test_a_bound_certificate_hit_writes_no_push_stamp(project, tmp_path, armed):
    """A branch push whose tests are spared by a push certificate. Flags off: the base
    stamps the head (SHA/tree/reach). Bound: the green came from a certificate, so no stamp
    of that head is written — a later push reads the certificate again, never a stamp."""
    out, bare, git = project
    if armed:
        _write(out, CFG, json.dumps(_cfg(out, checks={"receipt_binding": True})))
        git("commit", "-qam", "arm")
    code = ("import sys; sys.path.insert(0, 'scripts/process'); import certificate, receipts, test_select, "
            "testing_config; from pathlib import Path; "
            "ok, why = certificate.write(Path('.'), 'push', test_select.push_evidence(testing_config.load(Path('.'))), "
            "before_tree=certificate.evidence_tree(Path('.')), writer='test', "
            f"attribution={'receipts.attribution(frozenset())' if armed else 'None'}); assert ok, why")
    subprocess.run([sys.executable, "-c", code], cwd=out, check=True, env=_env(tmp_path))
    head = _head(git)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and "push certificate of tree" in r.stdout + r.stderr, r.stderr
    assert _probe(tmp_path) == ["g"]
    mine = [line for line in _stamps(out, git) if head in line]
    if armed:
        assert not mine, _stamps(out, git)
        assert "no stamp — the tests' green came from a certificate" in r.stderr, r.stderr
    else:
        assert mine, _stamps(out, git)


# --- B4 verify #4: a green memory retry is no bound push stamp --------------------------------

@pytest.mark.parametrize("armed", [False, True], ids=["flags-off", "armed"])
def test_a_green_memory_retry_writes_no_bound_push_stamp(project, tmp_path, armed):
    """The branch push's runner is killed for memory (137) once; the repeat is green and the
    push goes through. Flags off: the base stamps the head. Bound: the killed attempt's
    failures are not known — no stamp of that head."""
    out, bare, git = project
    once = tmp_path / "KILL"
    once.write_text("x")
    code = (f"k = __import__('pathlib').Path({str(once)!r})\n"
            "if k.exists():\n    k.unlink()\n    sys.exit(137)\n")
    _write(out, CFG, json.dumps(_cfg(out, stacks={"app": _runner(code)},
                                     **({"checks": {"receipt_binding": True}} if armed else {}))))
    git("commit", "-qam", "a runner killed once")
    head = _head(git)
    r = _push(git, "origin", "feature")
    assert r.returncode == 0 and not once.exists(), r.stdout + r.stderr
    assert "killed for memory" in r.stdout + r.stderr, r.stdout + r.stderr
    mine = [line for line in _stamps(out, git) if head in line]
    if armed:
        assert not mine, _stamps(out, git)
        assert "no stamp — the tests were green only on a repeated run" in r.stderr, r.stderr
    else:
        assert mine, _stamps(out, git)
