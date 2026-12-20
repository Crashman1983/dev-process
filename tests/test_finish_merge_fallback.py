"""v2.139 M1 (#536, #394 for finish): the `finish` merge fallback and the first-parent
rule, behind `checks.finish_merge`. Real repositories with a bare origin, a second
clone that moves origin, and the template's own hooks where a test names them."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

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


def _project(render, tmp_path, *, hooks: bool = False, tier: int | None = 2, remote: bool = True,
             edits: tuple[str, ...] = ("one\nTWO-feature\nthree\nfour\nfive\n",), before_review=None,
             testing: dict | None = None, armed: bool = True):
    """main with `shared.txt`, on origin when `remote`; `feature` writes each of `edits` to
    `shared.txt` in its own commit, adds `app/widget.py` and (with `tier`) a tier-`tier` plan,
    reviewed (base = fork, head = that commit), then attested. `before_review(out)` runs on
    `feature` before the reviewed commit. `testing` is main's committed testing config;
    `armed` arms `checks.finish_merge` in the reviewed commit (a later commit would be unreviewed)."""
    modules = {"git_hooks": True} if hooks else {}
    out = render(tmp_path / "work", {"project_name": "demo", "modules": modules})
    bare = tmp_path / "origin.git"
    _write(out, "shared.txt", "one\ntwo\nthree\nfour\nfive\n")
    if testing is not None:
        _write(out, "docs/process/testing.local.json", json.dumps(testing))
    if hooks:  # the standalone push guard, without the pre-commit framework's doctor
        (out / ".pre-commit-config.yaml").unlink()
    init_repo(out)
    if remote:
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        _git(out, "remote", "add", "origin", str(bare))
        _git(out, "push", "-q", "--no-verify", "-u", "origin", "main")
    fork = _rev(out, "HEAD")
    _git(out, "checkout", "-q", "-b", "feature")
    for i, text in enumerate(edits):
        _write(out, "shared.txt", text)
        _git(out, "commit", "-q", "-am", f"feat: shared edit {i}")
    if before_review is not None:
        before_review(out)
    if tier is not None:
        _write(out, f"{PLANS}/2026-12-20-widget.md", f"# Plan\n\ntier: {tier}\nissue: none\n")
    _write(out, "app/widget.py", "w = 1\n")
    if armed:
        _arm(out, commit=False)
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: widget")
    head = _rev(out, "HEAD")
    if tier is not None:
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
    lanes = {"PROCESS_LANE_DIR": str(root.parent / "lanes")}
    return subprocess.run([sys.executable, str(root / "scripts/process/finish.py"), *args, "."],
                          cwd=root, capture_output=True, text=True, env=_env({**lanes, **(env or {})}))


def _land(root: Path, site: str, *extra: str, env: dict | None = None):
    """finish --apply on `site`: 1 and 2 push (main elsewhere / here), 3 and 4 merge locally."""
    args = ("--tests", *extra) if extra else ("--tests-passed",) if site in ("1", "2") else ("--tests", "true")
    return _finish(root, "--apply", *args, env=env)


def _site(render, tmp_path, site: str, **kw):
    """The project for `site`; sites 1 and 3 hold main in another worktree."""
    out, bare = _project(render, tmp_path, remote=site in ("1", "2"), **kw)
    if site in ("1", "3"):
        _git(out, "worktree", "add", "-q", str(tmp_path / "main-wt"), "main")
    return out, bare


def _main(out: Path, bare: Path, site: str) -> str:
    return _remote(bare) if site in ("1", "2") else _rev(out, "refs/heads/main")


def _merge_main_by_hand(out: Path, bare: Path, tmp_path: Path, site: str,
                        text: str = "one\ntwo\nthree\nfour\nFIVE-main\n") -> str:
    """main moves (origin, or the local default without a remote); the branch merges it by
    hand, cleanly. Returns main's new tip T."""
    if site in ("1", "2"):
        tip = _advance_main(bare, tmp_path, text=text)
        _git(out, "fetch", "-q", "origin", "main")
        _git(out, "merge", "-q", "--no-edit", "origin/main")
        return tip
    where = tmp_path / "main-wt" if site == "3" else None
    if where is None:
        _git(out, "checkout", "-q", "main")
    _write(where or out, "shared.txt", text)
    _git(where or out, "commit", "-q", "-am", "feat: main moves")
    tip = _rev(out, "refs/heads/main")
    if where is None:
        _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-edit", "main")
    return tip


def _parents(root: Path, rev: str) -> list[str]:
    return _git(root, "rev-list", "--parents", "-n", "1", rev).stdout.split()[1:]


def _tree(root: Path, rev: str) -> str:
    return _rev(root, f"{rev}^{{tree}}")


def _script(tmp_path: Path, body: str) -> str:
    path = tmp_path / "race.sh"
    path.write_text("set -e\n" + body)
    return f"sh {path}"


def _fake_git(tmp_path: Path, rule: str) -> dict:
    """A `git` first on PATH that logs each call and applies `rule` (shell) before the real one."""
    import shutil
    real = shutil.which("git")
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "git.log"
    (bin_dir / "git").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\nREAL="{real}"\n{rule}\nexec "$REAL" "$@"\n')
    (bin_dir / "git").chmod(0o755)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}


CONFLICT_THEN_CLEAN = ("one\nX-feature\nthree\nfour\nfive\n", "one\ntwo\nthree\nfour\nfive\n")
MAIN_LINE_TWO = "one\nY-main\nthree\nfour\nfive\n"


@pytest.fixture
def umbrella_repo(render, tmp_path):
    import test_umbrella
    return test_umbrella.repo.__wrapped__(render, tmp_path)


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


# --- M1: the fallback in step 2 --------------------------------------------------------

def test_conflicting_rebase_lands_by_merge(render, tmp_path):
    """AC-1: the rebase conflicts, git's merge is clean: finish merges on the branch, judges
    again, and lands `L` with main's old tip as first parent."""
    out, bare = _project(render, tmp_path, edits=CONFLICT_THEN_CLEAN, hooks=True)
    t = _advance_main(bare, tmp_path, text=MAIN_LINE_TWO)
    r = _land(out, "2")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "review: OK" in r.stdout + r.stderr  # the installed hook judged the landing
    landed = _remote(bare)
    first, merged = _parents(out, landed)
    assert first == t
    assert _parents(out, merged)[1] == t
    assert "(finish fallback)" in _git(out, "log", "-1", "--format=%s", merged).stdout
    assert _tree(out, merged) == _git(out, "merge-tree", "--write-tree", f"{merged}^1", t).stdout.split()[0]
    assert _tree(out, landed) == _tree(out, merged)
    assert t in _first_parents(out, landed)
    assert "the gates below judge" in r.stdout


def test_both_conflict_stops_unchanged(render, tmp_path):
    """AC-2: rebase and merge both conflict: the base stop plus `a merge conflicts too`; the
    branch is as before the run (no plan: no archive commit)."""
    out, bare = _project(render, tmp_path, tier=None)
    _advance_main(bare, tmp_path, text=MAIN_LINE_TWO)
    tip, tree = _rev(out, "HEAD"), _tree(out, "HEAD")
    r = _land(out, "2")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "rebase stopped" in r.stdout and "a merge conflicts too" in r.stdout, r.stdout
    assert (_rev(out, "HEAD"), _tree(out, "HEAD")) == (tip, tree)
    assert _git(out, "status", "--porcelain").stdout == ""


def test_non_conflict_failure_keeps_base(render, tmp_path):
    """AC-3: a rebase that fails with no unmerged path: the base message, no abort, no merge."""
    out, bare = _project(render, tmp_path, edits=CONFLICT_THEN_CLEAN)
    _advance_main(bare, tmp_path, text=MAIN_LINE_TWO)
    env = _fake_git(tmp_path, 'if [ "$1" = rebase ] && [ "$2" = -q ]; then exit 1; fi')
    r = _land(out, "2", env=env)
    assert r.returncode == 1 and "rebase stopped" in r.stdout, r.stdout + r.stderr
    calls = (tmp_path / "git.log").read_text()
    assert "rebase --abort" not in calls and "merge-tree" not in calls and "commit-tree" not in calls


def test_abort_must_restore_the_tip(render, tmp_path):
    """AC-4: an abort that leaves HEAD elsewhere stops finish; nothing is merged or pushed."""
    out, bare = _project(render, tmp_path, edits=CONFLICT_THEN_CLEAN)
    t = _advance_main(bare, tmp_path, text=MAIN_LINE_TWO)
    env = _fake_git(tmp_path, 'if [ "$1" = rebase ] && [ "$2" = --abort ]; then '
                              '"$REAL" rebase --abort && "$REAL" reset -q --hard HEAD~1; exit $?; fi')
    r = _land(out, "2", env=env)
    assert r.returncode == 1 and "did not restore" in r.stdout + r.stderr, r.stdout + r.stderr
    assert _remote(bare) == t
    assert "finish fallback" not in _git(out, "log", "--format=%s", "HEAD").stdout


# --- M1: the first-parent rule at every site that moves main ---------------------------

@pytest.mark.parametrize("site", ["1", "2", "3", "4"])
def test_first_parent_rule_per_site(render, tmp_path, site):
    """AC-5: a branch that merged main by hand lands on `L` (first parent T, second the branch
    tip, same tree) on sites 1, 2 and 4; site 3 refuses by name."""
    out, bare = _site(render, tmp_path, site)
    t = _merge_main_by_hand(out, bare, tmp_path, site)
    r = _land(out, site)
    if site == "3":
        assert r.returncode == 1 and "is checked out in" in r.stdout + r.stderr, r.stdout + r.stderr
        assert _main(out, bare, site) == t
        return
    assert r.returncode == 0, r.stdout + r.stderr
    landed = _main(out, bare, site)
    first, second = _parents(out, landed)
    assert (first, _tree(out, landed)) == (t, _tree(out, second))


@pytest.mark.parametrize("site", ["1", "2", "3", "4"])
def test_linear_branch_fast_forwards(render, tmp_path, site):
    """AC-6: a linear branch lands by fast-forward through the conditional update; site 3 refuses."""
    out, bare = _site(render, tmp_path, site)
    r = _land(out, site)
    if site == "3":
        assert r.returncode == 1 and "is checked out in" in r.stdout + r.stderr, r.stdout + r.stderr
        return
    assert r.returncode == 0, r.stdout + r.stderr
    landed = _main(out, bare, site)
    assert len(_parents(out, landed)) == 1
    assert "archive plan(s)" in _git(out, "log", "-1", "--format=%s", landed).stdout


def _side_branch(out: Path) -> None:
    _git(out, "checkout", "-q", "-b", "side", "main")
    _write(out, "side.txt", "side\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: side")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-edit", "side")


@pytest.mark.parametrize("reach", ["first-parent", "second-parent"])
def test_linear_path_refuses_remote_moved_without_fetch(render, tmp_path, reach):
    """AC-20: origin's main moves to B, an ancestor of HEAD, and finish does not fetch: the
    lease against T refuses and main stays at B."""
    out, bare = _project(render, tmp_path, before_review=_side_branch if reach == "second-parent" else None)
    racer = _racer(bare, tmp_path)
    ref = "side" if reach == "second-parent" else "feature"
    pick = "FETCH_HEAD" if reach == "second-parent" else "FETCH_HEAD~1"
    script = _script(tmp_path, f"git -C '{racer}' fetch -q '{out}' {ref}\n"
                               f"git -C '{racer}' push -q origin {pick}:refs/heads/main\n")
    r = _land(out, "2", script)
    assert r.returncode == 1 and "the landing is refused" in r.stderr, r.stdout + r.stderr
    b = _rev(out, "side" if reach == "second-parent" else "feature~1")
    assert _remote(bare) == b
    if reach == "second-parent":
        assert b not in _first_parents(out, "feature")


def test_refuses_to_wrap_branch_missing_refreshed_main(render, tmp_path):
    """AC-7: after the suite main moves to B and a fetch moves the tracking ref; finish stops
    and builds no `L` from B."""
    out, bare = _project(render, tmp_path)
    racer = _racer(bare, tmp_path)
    script = _script(tmp_path, f"echo b > '{racer}/b.txt'\n"
                               f"git -C '{racer}' add -A\n"
                               f"git -C '{racer}' commit -q -m 'feat: b'\n"
                               f"git -C '{racer}' push -q origin main\n"
                               "git fetch -q origin main\n")
    r = _land(out, "2", script)
    assert r.returncode == 1 and "main moved during the run" in r.stdout + r.stderr, r.stdout + r.stderr
    assert _remote(bare) == _rev(racer, "HEAD")


def test_moved_main_refuses_the_landing(render, tmp_path):
    """AC-8: a second clone pushes the branch's own merge (`L^2`) to main after T was taken:
    the lease push refuses, the branch is back at its tip."""
    out, bare = _site(render, tmp_path, "1")
    _merge_main_by_hand(out, bare, tmp_path, "1")
    racer = _racer(bare, tmp_path)
    script = _script(tmp_path, f"git -C '{racer}' fetch -q '{out}' feature\n"
                               f"git -C '{racer}' push -q origin FETCH_HEAD:refs/heads/main\n")
    r = _land(out, "1", script)
    assert r.returncode == 1 and "the landing is refused" in r.stderr, r.stdout + r.stderr
    tip = _rev(out, "feature")
    assert _remote(bare) == tip and len(_parents(out, tip)) == 1  # the racer's push, no L
    assert _git(out, "status", "--porcelain").stdout == ""


def test_local_landing_is_compare_and_swap(render, tmp_path):
    """AC-9: site 4, the local default moves right before the update of main: the
    compare-and-swap refuses and nothing moves."""
    out, _bare = _site(render, tmp_path, "4")
    env = _fake_git(tmp_path, 'if [ "$1" = update-ref ] && [ "$2" = refs/heads/main ]; then '
                              '"$REAL" update-ref refs/heads/main HEAD~1; fi')
    r = _land(out, "4", env=env)
    assert r.returncode == 1 and "is no longer at" in r.stderr, r.stdout + r.stderr
    assert _rev(out, "refs/heads/main") == _rev(out, "feature~1")


# --- M1: the landing through the real merge push ---------------------------------------

@pytest.mark.parametrize("site,lane", [("2", "no-lane"), ("2", "frontend-lane"), ("1", "no-lane")])
def test_landing_passes_the_merge_push(render, tmp_path, site, lane):
    """AC-10: `L` passes the installed pre-push and review gate, with the merge certificate of
    the branch's tree reused (the suite runs once, in finish)."""
    probe = tmp_path / "probe"
    suite = f"{sys.executable} -c \"open({str(probe)!r}, 'a').write('m\\n')\""
    testing = {"merge_suite": suite}
    if lane == "frontend-lane":
        testing.update({"areas": {"ui": ["frontend/ui/**"]},
                        "frontend_lane": {"paths": ["frontend/**"], "contract": ["frontend/api/**"], "excluded": ["frontend/auth/**"],
                                         "suite": "true", "screens": ["home"]}})
    out, bare = _project(render, tmp_path, hooks=True, testing=testing)
    if site == "1":
        _git(out, "worktree", "add", "-q", str(tmp_path / "main-wt"), "main")
    t = _merge_main_by_hand(out, bare, tmp_path, site)
    r = _finish(out, "--apply", "--tests")
    assert r.returncode == 0, r.stdout + r.stderr
    landed = _remote(bare)
    assert _parents(out, landed)[0] == t
    assert probe.read_text().splitlines() == ["m"], r.stdout + r.stderr
    assert "review: OK" in r.stdout + r.stderr and "merge certificate of tree" in r.stdout + r.stderr


# --- flag off and the umbrella landing: the base ---------------------------------------

@pytest.mark.parametrize("case", ["off-merged", "off-conflict", "umbrella"])
def test_flag_off_and_umbrella_equal_base(render, tmp_path, case, request):
    """AC-11: flag off, every step equals the base: a branch that merged main by hand is
    fast-forwarded onto main (the #394 trap stays), a conflicting rebase stops as before.
    Armed, an umbrella landing keeps the base's lease push of the checked tip."""
    if case == "umbrella":
        import test_umbrella
        from test_umbrella_integration import CUSTOM
        repo = request.getfixturevalue("umbrella_repo")
        root, origin, git = repo
        git("checkout", "-q", "main")
        cfg = json.loads((root / "docs/process/testing.local.json").read_text())
        _write(root, "docs/process/testing.local.json", json.dumps({**cfg, "checks": {"finish_merge": True}}))
        git("commit", "-qam", "arm finish_merge")
        git("push", "-q", "--no-verify", "origin", "main")
        test_umbrella.register(repo, test_umbrella.POLICY_TEXT + "umbrella-drop: b — superseded\n",
                               following="41-alpha")
        git("checkout", "-q", "-B", "41-alpha", "origin/main")
        _write(root, test_umbrella.A, test_umbrella.PLAN)
        _write(root, "app/code.py", "x = 3\n")
        test_umbrella.commit(git, "alpha (#41)")
        target = _rev(root, "origin/main")
        r = test_umbrella.cli(repo, tmp_path, "finish", "--apply", "--tests", CUSTOM)
        assert r.returncode == 0, r.stdout + r.stderr
        tip = _rev(root, "41-alpha")  # the archive commit
        assert f"--force-with-lease=refs/heads/main:{target} origin {tip}:refs/heads/main" in r.stdout, r.stdout
        assert _remote(origin) == tip
        return
    if case == "off-merged":
        out, bare = _project(render, tmp_path, armed=False)
        _merge_main_by_hand(out, bare, tmp_path, "2")
        r = _land(out, "2")
        assert r.returncode == 0, r.stdout + r.stderr
        steps = [ln.removeprefix("finish: $ ") for ln in r.stdout.splitlines() if ln.startswith("finish: $ ")]
        assert steps[2:] == ["git fetch -q origin main", "git checkout -q main", "git merge --ff-only feature",
                             "git push -q origin main"], steps
        assert _remote(bare) == _rev(out, "feature")
        return
    out, bare = _project(render, tmp_path, edits=CONFLICT_THEN_CLEAN, armed=False)
    _advance_main(bare, tmp_path, text=MAIN_LINE_TWO)
    r = _land(out, "2")
    assert r.returncode == 1 and "rebase stopped" in r.stdout, r.stdout + r.stderr
    assert "finish: $ git rebase -q origin/main" in r.stdout
    assert "--abort" not in r.stdout and "merge-tree" not in r.stdout


# --- code review round 1 --------------------------------------------------------------

def _done_reports(out: Path) -> list[dict]:
    common = Path(_git(out, "rev-parse", "--git-common-dir").stdout.strip())
    ledger = (common if common.is_absolute() else out / common) / "process-tower/reports.jsonl"
    rows = [json.loads(ln) for ln in ledger.read_text().splitlines()] if ledger.is_file() else []
    return [r for r in rows if r.get("state") == "done"]


def test_up_to_date_push_by_another_clone_is_refused(render, tmp_path):
    """r1 #1: another clone publishes the exact landing target after T was read; git calls the
    push `up to date` and exits zero. finish refuses: no landing record, the feature branch
    stays on origin."""
    out, bare = _project(render, tmp_path)
    racer = _racer(bare, tmp_path)
    script = _script(tmp_path, f"git push -q --no-verify origin HEAD:refs/heads/feature\n"
                               f"git -C '{racer}' fetch -q '{out}' feature\n"
                               f"git -C '{racer}' push -q origin FETCH_HEAD:refs/heads/main\n")
    r = _land(out, "2", script)
    assert r.returncode == 1 and "origin's main is not" in r.stderr, r.stdout + r.stderr
    assert _remote(bare, "feature") and not _done_reports(out)


def test_the_validated_oid_is_pushed_not_a_moving_ref(render, tmp_path):
    """r1 #2: the local default moves (a rewind) between validation and the leased push; the
    push sends the validated OID, so origin never loses T."""
    out, bare = _project(render, tmp_path)
    t = _merge_main_by_hand(out, bare, tmp_path, "2")
    fork = _rev(out, f"{t}~1")
    env = _fake_git(tmp_path, 'case "$*" in *force-with-lease*) '
                              f'"$REAL" update-ref refs/heads/main {fork};; esac')
    _land(out, "2", env=env)
    assert t in _first_parents(out, _remote(bare))


def test_local_landing_refuses_a_tree_the_suite_dirtied(render, tmp_path):
    """r1 #4: site 4, the suite rewrites a tracked file and passes: main does not move."""
    out, _bare = _site(render, tmp_path, "4")
    t = _rev(out, "refs/heads/main")
    script = _script(tmp_path, "echo 'w = 2' > app/widget.py\n")
    r = _land(out, "4", script)
    assert r.returncode == 1 and "not clean" in r.stdout + r.stderr, r.stdout + r.stderr
    assert _rev(out, "refs/heads/main") == t
