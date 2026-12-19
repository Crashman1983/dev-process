"""Opt-in umbrella contracts through the rendered process entry points."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

import pytest

from _helpers import TEMPLATE_SCRIPTS, load_script, run_py, write
from test_dispatch import _fake_command
from test_pre_push import _env, _make_project, _probe, _push, _remote

U = ".process-work/umbrellas"
P = ".process-work/plans"
J = ".process-work/journal"
STEM = "2026-07-04-package"
POLICY = f"{U}/{STEM}.md"
A_PLAN = "2026-07-04-alpha"
A = f"{P}/{A_PLAN}.md"
B = f"{P}/2026-07-04-beta.md"
ARCHIVED_A = f"{P}/archive/{A_PLAN}.md"
PART_A = f"umbrella-part: a issue=#41 branch=41-alpha plan={A_PLAN} owns=app/ rounds=2"
PART_B = "umbrella-part: b issue=#42 branch=42-beta plan=2026-07-04-beta owns=frontend/"
POLICY_TEXT = f"# Package\n\n- {PART_A}\n{PART_B}\n"
PLAN = "# Alpha\n\ntier: 1\nissue: #41\n\n- [x] Implement\n"


@pytest.fixture
def repo(render, tmp_path):
    def with_telemetry(path, data):
        return render(path, {**data, "modules": {**data["modules"], "telemetry": True}})

    root, origin, git = _make_project(with_telemetry, tmp_path)
    # This fixture installs the standalone Git push guard. It has no
    # pre-commit framework installation for the finish hook doctor to check.
    git("checkout", "-q", "main")
    git("rm", ".pre-commit-config.yaml")
    config = root / "docs/process/testing.local.json"
    testing = json.loads(config.read_text())
    suite = tmp_path / "merge-suite.py"
    suite.write_text("import os\nwith open(os.environ['PROBE'], 'a') as probe:\n    probe.write('m\\n')\n")
    testing["merge_suite"] = shlex.join([sys.executable, str(suite)])
    config.write_text(json.dumps(testing))
    git("commit", "-qam", "use standalone push guard and executable suite")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("rebase", "-q", "main")
    return root, origin, git


def commit(git, message="change"):
    git("add", "-A")
    git("commit", "-qm", message)


def register(repo, policy=POLICY_TEXT, *, following="work"):
    root, _, git = repo
    git("checkout", "-q", "main")
    write(root, POLICY, policy)
    commit(git, "register umbrella")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-qb", following)


def cli(repo, tmp_path, script, *args, env=None):
    root, _, _ = repo
    return run_py(root / "scripts/process" / f"{script}.py", *args, cwd=root, env=_env(tmp_path, env))


def start(repo, tmp_path, issue="41", *args, phase="plan"):
    return cli(repo, tmp_path, "dispatch", "start", "--issue", issue, "--phase", phase, "--tier", "2", *args)


def tower(repo, tmp_path, *args):
    return json.loads(cli(repo, tmp_path, "tower", "--json", *args).stdout)


@pytest.mark.parametrize("line", [
    PART_A + " extra=value", PART_A + " rounds=3", PART_A.replace(" rounds=2", " rounds=0"),
    PART_A.replace("app/", "./app"), PART_A.replace("app/", "app//"),
    PART_A.replace("app/", ".process-work/**"), PART_A.replace("app/", "app\\sub"),
    PART_A.replace("app/", "/app"), PART_A.replace("41-alpha", "issue-41-alpha"),
    PART_A.replace("41-alpha", "41-alpha.lock"), PART_A.replace(A_PLAN, A_PLAN + "-plan"),
    PART_A.replace(A_PLAN, "2026-08-03-42"), PART_A.replace("#41", "#0042").replace("41-alpha", "42-alpha"),
    PART_A.replace(A_PLAN, "2026-08-03-beta"), "umbrella-drop: nonexistent — because",
    "umbrella-grant: branch=42-beta path=app/ — because", "umbrella-part a",
    "umbrella-grnat: to=a path=app/ — because",
])
def test_ac2_unreadable_authority_refuses_feature_push(repo, line):
    _, _, git = repo
    register(repo, POLICY_TEXT + line + "\n" if line.startswith(("umbrella-drop", "umbrella-grant")) else
             f"{line}\n{PART_B}\n", following="outside")
    git("commit", "--allow-empty", "-qm", "outside")
    r = _push(git, "origin", "outside")
    assert "umbrella" in r.stderr and "unjudgeable" in r.stderr, r.stderr


def test_ac2_policy_accepts_prose_starting_with_umbrella_terms(repo):
    _, _, git = repo
    register(repo, POLICY_TEXT + "\n- umbrella-closed flags an archive candidate.\n"
             "umbrella-part-specific notes go here.\n"
             "umbrella-only lead changes land through finish.\n", following="outside")
    git("commit", "--allow-empty", "-qm", "outside")
    push = _push(git, "origin", "outside")
    assert push.returncode == 0, push.stderr


@pytest.mark.parametrize("entry", ["root-link", "file-link", "file-tree", "bad-utf8"])
def test_ac2_wrong_policy_entry(repo, tmp_path, entry):
    root, _, git = repo
    git("checkout", "-q", "main")
    path = root / (U if entry == "root-link" else POLICY)
    path.parent.mkdir(parents=True, exist_ok=True)
    if entry.endswith("link"):
        path.symlink_to("elsewhere")
    elif entry == "file-tree":
        path.mkdir()
        (path / "nested").write_text("prose")
    else:
        path.write_bytes(b"\xff")
    commit(git)
    git("push", "-q", "--no-verify", "origin", "main")
    assert any(f["kind"] == "umbrella-unreadable" for f in tower(repo, tmp_path)["findings"])


def test_ac2_ac5_wrong_candidate_mode_only_blocks_push_and_finish(repo, tmp_path):
    root, _, git = repo
    register(repo)
    (root / POLICY).unlink()
    (root / POLICY).symlink_to("elsewhere")
    commit(git)
    push = _push(git, "origin", "work")
    assert "must be a regular Markdown file" in push.stderr and "unjudgeable" not in push.stderr
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 1 and "must be a regular Markdown file" in finish.stdout
    result = tower(repo, tmp_path)
    assert result["umbrellas"][0]["parts"][0]["branch"] == "41-alpha"
    assert not any(f["kind"] == "umbrella-unreadable" for f in result["findings"])
    r = start(repo, tmp_path, "41", "--dry-run")
    assert r.returncode == 0 and "on 41-alpha " in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("fence", ["```text\n", "```text\n```quoted\n"])
def test_ac2_ac6_lead_refuses_ambiguous_policy_fences(repo, tmp_path, fence):
    root, _, git = repo
    git("checkout", "-qb", "lead", "main")
    write(root, POLICY, f"{PART_A}\n{fence}{PART_B}\n")
    commit(git)
    push = _push(git, "origin", "lead")
    assert push.returncode != 0 and "fence" in push.stderr, push.stderr
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 1 and "umbrella" in finish.stdout and "fence" in finish.stdout, finish.stdout


@pytest.mark.parametrize("kind", ["sibling", "unowned", "delete", "rename", "non-utf8", "directory-name"])
def test_ac3_bound_push_checks_both_rename_paths_and_globs(repo, kind):
    root, _, git = repo
    register(repo, following="41-alpha")
    if kind == "delete":
        (root / "app_tests/test_code.py").unlink()
    elif kind == "rename":
        git("mv", "app_tests/test_code.py", "app/test_code.py")
    elif kind == "non-utf8":
        with open(os.fsencode(root / "app") + b"/bad-\xff.py", "wb") as stream:
            stream.write(b"# invalid path")
    else:
        if kind == "directory-name":
            git("rm", "-r", "app")
        rel = {"sibling": "frontend/ui.ts", "unowned": "notes.txt", "directory-name": "app"}[kind]
        write(root, rel, "change")
    commit(git)
    r = _push(git, "origin", "41-alpha")
    assert "umbrella" in r.stderr and ("not owned" in r.stderr or "non-UTF-8" in r.stderr), r.stderr


def test_ac3_part_grant_can_release_an_overlap(repo):
    root, _, git = repo
    register(repo, POLICY_TEXT.replace("owns=frontend/", "owns=app/,frontend/")
             + "umbrella-grant: to=a path=app/code.py — Alpha owns this edit\n", following="41-alpha")
    write(root, "app/code.py", "x = 4\n")
    commit(git)
    assert _push(git, "origin", "41-alpha").returncode == 0
    write(root, "app/overlap.py", "x = 5\n")
    commit(git)
    r = _push(git, "origin", "41-alpha")
    assert "not owned" in r.stderr, r.stderr


@pytest.mark.parametrize("kind", ["path", "claim", "plan", "plan-tree"])
def test_ac4_unbound_reservations_push_and_finish(repo, tmp_path, kind):
    root, _, git = repo
    register(repo, POLICY_TEXT + ("umbrella-grant: branch=renamed path=app/ — temporary\n"
                                  if kind == "claim" else ""), following="renamed")
    rel = {"path": "frontend/ui.ts", "claim": "outside.txt", "plan": A, "plan-tree": f"{A}/payload"}[kind]
    write(root, rel, PLAN if rel == A else "edit")
    commit(git, "change (#41)" if kind == "claim" else "change")
    push = _push(git, "origin", "renamed")
    assert "umbrella" in push.stderr and "reserved" in push.stderr, push.stderr
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 1 and "umbrella" in finish.stdout and "reserved" in finish.stdout, finish.stdout


def test_ac4_strict_issue_log_failure_refuses(repo, tmp_path):
    root, _, git = repo
    register(repo, following="outside")
    write(root, "unrelated.txt", "no protected paths")
    commit(git)
    real_git = shlex.quote(shutil.which("git"))
    script = write(tmp_path, "bin/git",
                   '#!/bin/sh\ncase "$*" in *"log --reverse --format=%H%n%B%x00"*) exit 42 ;; esac\n'
                   f'exec {real_git} "$@"\n')
    script.chmod(0o755)
    env = {"PATH": f"{script.parent}{os.pathsep}{os.environ['PATH']}"}
    head = git("rev-parse", "HEAD").stdout.strip()
    # Git prepends its exec path to a real hook's PATH. Feed the installed
    # entry point the exact ref line so only this test's Git read fails.
    pushed = subprocess.run(
        [sys.executable, "scripts/process/pre_push.py"], cwd=root, env=_env(tmp_path, env),
        input=f"refs/heads/outside {head} refs/heads/outside {'0' * 40}\n",
        text=True, capture_output=True,
    )
    assert pushed.returncode == 2 and "umbrella unjudgeable: git log failed" in pushed.stderr, pushed.stderr
    finish = cli(repo, tmp_path, "finish", env=env)
    assert finish.returncode == 1 and "umbrella: git log failed" in finish.stdout, finish.stdout


def test_ac4_branch_grant_releases_its_path_and_keeps_plan_reservation(repo):
    root, _, git = repo
    register(repo, POLICY_TEXT + "umbrella-grant: branch=outside path=app/ — compatibility edit\n",
             following="outside")
    write(root, "app/code.py", "x = 8\n")
    commit(git)
    assert _push(git, "origin", "outside").returncode == 0
    write(root, A, PLAN)
    commit(git)
    r = _push(git, "origin", "outside")
    assert "reserved" in r.stderr


def test_ac4_ac6_catchall_reserves_product_paths_without_preventing_lead_edit(repo, tmp_path):
    root, _, git = repo
    policy = POLICY_TEXT.replace("owns=app/", "owns=**")
    register(repo, policy, following="outside")
    write(root, f"{P}/2026-07-04-other.md", PLAN.replace("#41", "#99"))
    write(root, f"{J}/2026-07-04.md", "Independent bookkeeping\n")
    commit(git)
    push = _push(git, "origin", "outside")
    assert push.returncode == 0, push.stderr
    write(root, "unrelated.txt", "product path")
    commit(git)
    push = _push(git, "origin", "outside")
    assert push.returncode != 0 and "unrelated.txt" in push.stderr and "reserved" in push.stderr, push.stderr

    git("checkout", "-qb", "lead", "main")
    write(root, POLICY, policy.replace("rounds=2", "rounds=3"))
    commit(git)
    push = _push(git, "origin", "lead")
    assert push.returncode == 0, push.stderr
    finish = cli(repo, tmp_path, "finish", "--apply")
    assert finish.returncode == 0, finish.stdout + finish.stderr


def test_ac4_dropped_part_releases_paths_plans_and_claims(repo, tmp_path):
    root, _, git = repo
    register(repo, POLICY_TEXT + "umbrella-drop: a — superseded\n", following="outside")
    write(root, A, PLAN)
    write(root, "app/code.py", "x = 4\n")
    commit(git, "take over dropped work (#41)")
    push = _push(git, "origin", "outside")
    assert push.returncode == 0, push.stderr
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 0, finish.stdout + finish.stderr


@pytest.mark.parametrize("reused_plan", [A, ARCHIVED_A])
def test_ac4_dropped_part_ignores_reused_plan_on_integration(repo, tmp_path, reused_plan):
    root, _, git = repo
    register(repo, POLICY_TEXT + "umbrella-drop: a — superseded\n", following="42-beta")
    git("checkout", "-q", "main")
    write(root, reused_plan, PLAN.replace("issue: #41", "issue: #99"))
    commit(git, "reuse released plan (#99)")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "42-beta")
    git("rebase", "-q", "main")
    write(root, B, PLAN.replace("issue: #41", "issue: #42"))
    write(root, "frontend/ui.ts", "export const value = 2;\n")
    commit(git, "implement beta (#42)")

    push = _push(git, "origin", "42-beta")
    assert push.returncode == 0, push.stderr
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 0, finish.stdout + finish.stderr
    assert [part["state"] for part in tower(repo, tmp_path)["umbrellas"][0]["parts"]] == ["dropped", "open"]


def test_ac5_hook_uses_origin_even_if_mirror_head_lags(repo):
    root, _, git = repo
    initial = git("rev-parse", "origin/main").stdout.strip()
    git("update-ref", "refs/remotes/mirror/main", initial)
    git("symbolic-ref", "refs/remotes/mirror/HEAD", "refs/remotes/mirror/main")
    register(repo, following="renamed")
    git("reset", "--hard", initial)
    write(root, "app/code.py", "x = 4\n")
    commit(git)
    r = _push(git, "origin", "renamed")
    assert "umbrella" in r.stderr and "reserved" in r.stderr, r.stderr


def test_ac5_origin_main_policy_without_local_main(repo, tmp_path):
    root, origin, git = repo
    initial = git("rev-parse", "origin/main").stdout.strip()
    register(repo, following="outside")
    git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    git("branch", "-D", "main")
    git("reset", "--hard", initial)
    write(root, "app/code.py", "x = 4\n")
    commit(git)
    push = _push(git, "origin", "outside")
    assert push.returncode != 0 and "umbrella" in push.stderr and "reserved" in push.stderr, push.stderr
    r = start(repo, tmp_path, "41", "--dry-run")
    assert r.returncode == 0 and "on 41-alpha " in r.stdout, r.stdout + r.stderr
    assert tower(repo, tmp_path)["umbrellas"][0]["parts"][0]["branch"] == "41-alpha"
    git("checkout", "-qb", "lead", "origin/main")
    write(root, POLICY, POLICY_TEXT.replace("rounds=2", "rounds=3"))
    commit(git)
    head = git("rev-parse", "HEAD").stdout.strip()
    finish = cli(repo, tmp_path, "finish", "--apply")
    assert finish.returncode == 0, finish.stdout + finish.stderr
    assert _remote(origin, "refs/heads/main") == head
    assert git("show-ref", "--verify", "refs/heads/main", check=False).returncode != 0


def test_ac5_missing_target_refuses_adoption(repo):
    root, _, git = repo
    git("update-ref", "-d", "refs/remotes/origin/main")
    write(root, POLICY, POLICY_TEXT)
    commit(git)
    r = _push(git, "origin", "feature")
    assert "unjudgeable" in r.stderr and "refs/remotes/origin/main" in r.stderr, r.stderr


def test_ac5_unrelated_tip_refuses_and_contained_tip_carries_no_range(repo):
    _, _, git = repo
    initial = git("rev-parse", "origin/main").stdout.strip()
    register(repo, following="outside")
    unrelated = git("commit-tree", "HEAD^{tree}", "-m", "unrelated tip").stdout.strip()
    git("reset", "--hard", unrelated)
    refused = _push(git, "origin", "outside")
    assert "umbrella unjudgeable" in refused.stderr and "no common ancestor" in refused.stderr, refused.stderr
    git("reset", "--hard", initial)
    contained = _push(git, "origin", "outside")
    assert contained.returncode == 0, contained.stderr


def test_ac5_criss_cross_fork_blocks_push_and_finish(repo, tmp_path):
    root, origin, git = repo
    register(repo, following="outside")
    base = git("rev-parse", "origin/main").stdout.strip()
    tree = f"{base}^{{tree}}"
    left = git("commit-tree", tree, "-p", base, "-m", "left").stdout.strip()
    right = git("commit-tree", tree, "-p", base, "-m", "right").stdout.strip()
    target = git("commit-tree", tree, "-p", left, "-p", right, "-m", "merge on main").stdout.strip()
    tip = git("commit-tree", tree, "-p", right, "-p", left, "-m", "merge on outside").stdout.strip()
    git("push", "-q", "--no-verify", "origin", f"{target}:refs/heads/main")
    git("reset", "--hard", tip)

    push = subprocess.run(
        [sys.executable, "scripts/process/pre_push.py", "origin", str(origin)], cwd=root,
        input=f"refs/heads/outside {tip} refs/heads/outside {'0' * len(tip)}\n",
        capture_output=True, text=True, env=_env(tmp_path),
    )
    assert push.returncode == 2 and "umbrella unjudgeable" in push.stderr, push.stderr
    assert "the fork point is ambiguous" in push.stderr, push.stderr
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 1 and "umbrella:" in finish.stdout, finish.stdout + finish.stderr
    assert "the fork point is ambiguous" in finish.stdout, finish.stdout


@pytest.mark.parametrize("kind", ["bound-edit", "delete", "identity", "existing-plan", "collision"])
def test_ac6_only_lead_can_land_valid_policy_changes(repo, kind):
    root, _, git = repo
    if kind == "existing-plan":
        git("checkout", "-q", "main")
        write(root, ARCHIVED_A, PLAN)
        commit(git)
        git("push", "--no-verify", "-q", "origin", "main")
        git("checkout", "-qb", "lead")
        write(root, POLICY, POLICY_TEXT)
    else:
        register(repo, following="41-alpha" if kind == "bound-edit" else "lead")
        if kind == "delete":
            (root / POLICY).unlink()
        elif kind == "bound-edit":
            write(root, POLICY, POLICY_TEXT + "\nUpdated prose.\n")
        elif kind == "identity":
            write(root, POLICY, POLICY_TEXT.replace("41-alpha", "41-new"))
        else:
            write(root, U + "/2026-07-05-other.md", PART_A + "\n")
    commit(git)
    r = _push(git, "origin", "HEAD")
    assert r.returncode != 0 and "umbrella" in r.stderr and "unjudgeable" not in r.stderr, r.stderr


@pytest.mark.parametrize("kind", ["open", "changed-mode"])
def test_ac6_archive_needs_closed_parts_and_exact_mode(repo, tmp_path, kind):
    root, _, git = repo
    drops = "umbrella-drop: a — retired\numbrella-drop: b — replaced\n" if kind == "changed-mode" else ""
    register(repo, POLICY_TEXT + drops, following="lead")
    archived = f"{U}/archive/{STEM}.md"
    (root / U / "archive").mkdir()
    git("mv", POLICY, archived)
    if kind == "changed-mode":
        (root / archived).chmod(0o755)
    commit(git)
    r = cli(repo, tmp_path, "finish")
    assert r.returncode == 1 and "archive the exact committed umbrella" in r.stdout, r.stdout + r.stderr


def test_ac6_lead_recheck_rejects_a_collision_introduced_by_fetch(repo, tmp_path):
    root, origin, git = repo
    git("checkout", "-qb", "lead", "main")
    write(root, POLICY, POLICY_TEXT)
    commit(git, "propose package")
    git("checkout", "-qb", "concurrent-lead", "main")
    existing = f"{U}/2026-07-05-other.md"
    write(root, existing, POLICY_TEXT)
    commit(git, "integrate competing package")
    target = git("rev-parse", "HEAD").stdout.strip()
    git("push", "--no-verify", "-q", "origin", "HEAD:refs/heads/server-source")
    git(f"--git-dir={origin}", "update-ref", "refs/heads/main", target)
    git("checkout", "-q", "lead")
    r = cli(repo, tmp_path, "finish", "--apply")
    assert r.returncode == 1 and "BLOCKED after rebase" in r.stdout, r.stdout + r.stderr
    assert "duplicate branch or review work identity" in r.stdout
    assert _remote(origin, "main") == target


@pytest.mark.parametrize("kind", ["extra", "fenced", "foreign", "other-plan", "claim", "marker"])
def test_ac7_push_plan_binding_and_claims(repo, kind):
    root, _, git = repo
    if kind == "marker":
        git("checkout", "-q", "main")
        write(root, ARCHIVED_A, PLAN + "\n- ISSUE: 42\n")
        commit(git)
    register(repo, following="41-alpha")
    body = {"extra": PLAN + "\n- ISSUE: 42\n", "foreign": PLAN.replace("#41", "#42"),
            "fenced": PLAN + "\n```md\nissue: #42\n```\n"}.get(kind, PLAN)
    write(root, B if kind == "other-plan" else A, body)
    commit(git, "change (#42)" if kind == "claim" else "change")
    r = _push(git, "origin", "41-alpha")
    assert r.returncode != 0 and "umbrella" in r.stderr, r.stderr
    assert ("unjudgeable" in r.stderr) == (kind == "marker"), r.stderr


@pytest.mark.parametrize("sibling", [B, B.replace(f"{P}/", f"{P}/archive/")])
def test_ac7_bound_part_cannot_create_a_tree_at_sibling_plan(repo, tmp_path, sibling):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, A, PLAN)
    write(root, f"{sibling}/payload", "edit")
    commit(git)
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 1 and "outside the part plan binding" in finish.stdout, finish.stdout
    push = _push(git, "origin", "41-alpha")
    assert push.returncode != 0 and "outside the part plan binding" in push.stderr, push.stderr


@pytest.mark.parametrize("body", [None, PLAN.replace("[x]", "[ ]"), PLAN + "\nplan-stays-active: follow-up\n",
                                 PLAN + "\n- ISSUE: 42\n", PLAN + "\n```\nissue: #42\n```\n",
                                 PLAN + "\n```text\n- [ ] unfinished work\n",
                                 PLAN + "\n```text\nplan-stays-active: follow-up\n"])
def test_ac7_finish_requires_one_complete_literal_plan(repo, tmp_path, body):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, "app/code.py", "x = 3\n")
    if body is not None:
        write(root, A, body)
    commit(git)
    r = cli(repo, tmp_path, "finish")
    assert r.returncode == 1 and "umbrella" in r.stdout, r.stdout + r.stderr


def review(work, round_, verdict="block"):
    return (f"REVIEW work={work} tier=2 reviewer=fresh model=same "
            f"independence=bundle,non-implementing verdict={verdict} round={round_}\n")


def phase_history(root):
    now = time.time()
    return write(root, ".git/process-dispatch/phases/41.json", json.dumps({
        "phase": "execute", "branches": {"41-alpha": {
            "windows": [[now - 1000, now - 900]], "worktrees": [],
            "starts": [["execute", now - 1000]],
        }},
    }))


@pytest.mark.parametrize("queued", [False, True])
def test_ac8_dispatch_derives_bound_branch_and_includes_prompt(repo, tmp_path, queued):
    root, _, git = repo
    register(repo)
    git("checkout", "-q", "main")
    marker = tmp_path / "prompt"
    scratch = shlex.quote(str(marker.with_suffix(".writing")))
    _fake_command(root, f'printf "%s" "$3" > {scratch}\nmv {scratch} {shlex.quote(str(marker))}\n')
    if queued:
        added = cli(repo, tmp_path, "dispatch", "queue", "add", "--issue", "41", "--phase", "plan", "--tier", "2")
        assert added.returncode == 0, added.stdout + added.stderr
        r = cli(repo, tmp_path, "dispatch", "drain")
    else:
        r = start(repo, tmp_path)
    assert r.returncode == 0 and "on 41-alpha" in r.stdout, r.stdout + r.stderr
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    prompt = marker.read_text()
    assert STEM in prompt and A_PLAN in prompt and "issue: #41" in prompt and "app/" in prompt


@pytest.mark.parametrize("issue,branch", [("41", "renamed"), ("43", "41-alpha")])
def test_ac8_wrong_branch_refuses(repo, tmp_path, issue, branch):
    _, _, git = repo
    register(repo)
    git("checkout", "-q", "main")
    r = start(repo, tmp_path, issue, "--branch", branch, "--dry-run")
    assert r.returncode == 3 and "umbrella" in r.stderr, r.stdout + r.stderr


def test_ac8_existing_branch_lookup_must_also_match(repo, tmp_path):
    _, _, git = repo
    register(repo)
    git("checkout", "-q", "main")
    git("branch", "41-other")
    r = start(repo, tmp_path, "41", "--branch", "41-alpha", "--dry-run")
    assert r.returncode == 3 and "bound to branch 41-alpha" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("state", ["dropped", "landed"])
def test_ac8_closed_part_refuses_dispatch(repo, tmp_path, state):
    root, _, git = repo
    if state == "landed":
        git("checkout", "-q", "main")
        write(root, ARCHIVED_A, PLAN)
        commit(git)
    register(repo, POLICY_TEXT + ("umbrella-drop: a — superseded\n" if state == "dropped" else ""))
    r = start(repo, tmp_path, "41", "--dry-run")
    assert r.returncode == 3 and f"{STEM}/a is {state}" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("flag,value", [("--umbrella", STEM), ("--part", "a")])
def test_ac8_dispatch_requires_both_assertion_flags(repo, tmp_path, flag, value):
    register(repo)
    r = start(repo, tmp_path, "41", flag, value, "--dry-run")
    assert r.returncode == 3 and "must be supplied together" in r.stderr, r.stdout + r.stderr


def test_ac8_code_review_prompt_omits_umbrella_instructions(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, "app/code.py", "x = 3\n")
    commit(git)
    git("push", "-q", "--no-verify", "origin", "41-alpha")
    git("checkout", "-q", "main")
    marker = tmp_path / "prompt"
    scratch = shlex.quote(str(marker.with_suffix(".writing")))
    _fake_command(root, f'printf "%s" "$3" > {scratch}\nmv {scratch} {shlex.quote(str(marker))}\n')
    r = start(repo, tmp_path, phase="review")
    assert r.returncode == 0 and "review for #41 on 41-alpha" in r.stdout, r.stdout + r.stderr
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    prompt = marker.read_text()
    assert "/review" in prompt and STEM not in prompt and "Owned paths" not in prompt


@pytest.mark.parametrize("mode", ["cap", "shard-link", "nested-link", "root-link", "process-link",
                                   "journal-file", "unclosed-fence", "fence-drift", "malformed"])
def test_ac8_local_cap_uses_committed_synchronized_head(repo, tmp_path, mode):
    root, _, git = repo
    register(repo, following="41-alpha")
    git("push", "-q", "--no-verify", "origin", "41-alpha")
    if mode.endswith("link"):
        rel = {"shard-link": f"{J}/shard.md", "nested-link": f"{J}/nested",
               "root-link": J, "process-link": ".process-work"}[mode]
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if mode in ("root-link", "process-link"):
            git("rm", "-r", rel)
        p.symlink_to("elsewhere")
    elif mode == "journal-file":
        git("rm", "-r", J)
        write(root, J, "file in place of the journal directory")
    elif mode in ("unclosed-fence", "fence-drift"):
        fence = "```text\n" if mode == "unclosed-fence" else "```text\n```quoted\n"
        write(root, f"{J}/2026-07-04.md", fence + review("41", 1) + review("alpha", 2))
    elif mode == "cap":
        write(root, J + "/2026-07-04.md", review("owner/repo#41", 1) + review("#41", 1)
              + review("alpha", 8) + review("41-plan", 9))
    else:
        write(root, J + "/2026-07-04.md", "REVIEW work=#41\n")
    commit(git)
    git("checkout", "-q", "main")
    marker = tmp_path / "launched"
    _fake_command(root, f"touch {shlex.quote(str(marker))}\n")
    r = start(repo, tmp_path, phase="execute")
    assert r.returncode == 3 and "umbrella" in r.stderr, r.stdout + r.stderr
    assert not marker.exists()
    if mode != "cap":
        result = tower(repo, tmp_path, "--section", "umbrellas", "--section", "findings")
        part = result["umbrellas"][0]["parts"][0]
        assert part["review_state"] == "unknown" and part["blocking_rounds"] is None
        assert any(f["kind"] == "umbrella-unreadable" for f in result["findings"])


@pytest.mark.parametrize("problem", ["cap", "bad-journal"])
def test_ac8_new_part_dry_run_checks_pinned_start_tree(repo, tmp_path, problem):
    root, _, git = repo
    git("checkout", "-q", "main")
    if problem == "cap":
        write(root, f"{J}/2026-07-04.md", review("41", 1) + review("alpha", 2))
        expected = "2/2 blocking"
    else:
        (root / J / "shard.md").symlink_to("elsewhere")
        expected = "shard must be a plain file"
    commit(git)
    register(repo)
    marker = tmp_path / "launched"
    _fake_command(root, f"touch {shlex.quote(str(marker))}\n")
    for args in [("--dry-run",), ()]:
        r = start(repo, tmp_path, "41", *args)
        assert r.returncode == 3 and expected in r.stderr, r.stdout + r.stderr
        assert not marker.exists()


def test_ac10_tower_reports_observed_rounds_and_states(repo, tmp_path):
    root, _, git = repo
    register(repo, POLICY_TEXT + "umbrella-drop: b — replaced\n", following="41-alpha")
    write(root, J + "/2026-07-04.md", review("41-plan", 3, "pass") + review("alpha", 5, "pass")
          + review("owner/repo#41", 5) + review("#41", 2))
    commit(git)
    result = tower(repo, tmp_path)
    part_a, part_b = result["umbrellas"][0]["parts"]
    assert part_a["state"] == "open" and part_b["state"] == "dropped"
    assert part_a["plan_review"] == {"round": 3, "verdict": "pass"}
    assert part_a["code_review"] == {"round": 5, "verdict": "block"}
    assert part_a["blocking_rounds"] == 2 and part_a["source_sha"] == git("rev-parse", "HEAD").stdout.strip()
    assert part_a["runtime_seconds"] is None
    plain = cli(repo, tmp_path, "tower")
    assert STEM in plain.stdout and "recorded" in plain.stdout and "local history" in plain.stdout
    projected = tower(repo, tmp_path, "--section", "umbrellas", "--section", "findings")
    assert set(projected) == {"umbrellas", "findings"}


@pytest.mark.parametrize("skip", [{}, {"PROCESS_SKIP": "tests"}, {"PROCESS_SKIP": "gates"},
                                 {"SKIP": "process-gates"}])
def test_ac11_ownership_before_routing_and_test_only_skip(repo, skip):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, "frontend/ui.ts", "unowned")
    commit(git)
    env = {"PROCESS_MERGE_ROUTE": "finish", **skip}
    if skip:
        env["PROCESS_SKIP_REASON"] = "owner: host down"
    r = _push(git, "origin", "HEAD:main", "HEAD:41-alpha", env=env)
    if skip and skip != {"PROCESS_SKIP": "tests"}:
        assert r.returncode == 0 and "skipped" in r.stderr, r.stderr
    else:
        assert r.returncode != 0 and "umbrella" in r.stderr, r.stderr


@pytest.mark.parametrize("kind", ["part", "part-unconfigured", "lead", "inert"])
def test_ac14_finish_previews_supported_commands(repo, tmp_path, kind):
    root, _, git = repo
    if kind.startswith("part"):
        if kind == "part-unconfigured":
            git("checkout", "-q", "main")
            config = root / "docs/process/testing.local.json"
            testing = json.loads(config.read_text())
            del testing["merge_suite"]
            config.write_text(json.dumps(testing))
            commit(git, "leave the merge suite unconfigured")
        register(repo, following="41-alpha")
        write(root, A, PLAN)
        write(root, "app/code.py", "x = 3\n")
    elif kind == "lead":
        git("checkout", "-qb", "lead", "main")
        write(root, POLICY, POLICY_TEXT)
    else:
        assert "merge: PR with linear-history merge" in cli(repo, tmp_path, "finish").stdout
        return
    commit(git)
    r = cli(repo, tmp_path, "finish")
    suite = {"part": " --tests", "part-unconfigured": " --tests CMD", "lead": ""}[kind]
    assert r.returncode == 0 and f"finish.py --apply{suite}`" in r.stdout, r.stdout
    assert "merge: PR" not in r.stdout and "git mv" not in r.stdout


def test_ac15_last_part_archives_its_plan_then_lead_archives_policy(repo, tmp_path):
    root, origin, git = repo
    register(repo, POLICY_TEXT + "umbrella-drop: b — superseded\n", following="41-alpha")
    write(root, A, PLAN)
    write(root, "app/code.py", "x = 3\n")
    commit(git)
    phase_history(root)
    target = _remote(origin, "main")
    moved = git("commit-tree", f"{target}^{{tree}}", "-p", target, "-m", "remote update").stdout.strip()
    git("push", "--no-verify", "-q", "origin", f"{moved}:refs/heads/server-source")
    git(f"--git-dir={origin}", "update-ref", "refs/heads/main", moved)
    first = cli(repo, tmp_path, "finish", "--apply")
    assert first.returncode == 0 and "stopped before the merge" in first.stdout and "rebased" in first.stdout, (
        first.stdout + first.stderr
    )
    second = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert second.returncode == 0, second.stdout + second.stderr
    assert git("branch", "--show-current").stdout.strip() == "41-alpha"
    assert git("show", f"origin/main:{ARCHIVED_A}").stdout == PLAN
    assert git("show", f"origin/main:{POLICY}").stdout.startswith("# Package")
    subjects = git("log", "--format=%s", "origin/main").stdout
    assert subjects.count("archive plan(s)") == subjects.count("record cost") == 1
    assert any(f["kind"] == "umbrella-closed" for f in tower(repo, tmp_path)["findings"])
    git("checkout", "-qb", "lead", "origin/main")
    (root / U / "archive").mkdir()
    archived = f"{U}/archive/{STEM}.md"
    git("mv", POLICY, archived)
    commit(git, "archive umbrella")
    done = cli(repo, tmp_path, "finish", "--apply")
    assert done.returncode == 0, done.stdout + done.stderr
    assert _remote(origin, "main") == git("rev-parse", "HEAD").stdout.strip()
    assert git("show", f"origin/main:{archived}").stdout.startswith("# Package")


@pytest.mark.parametrize("change", ["feature", "server", "server-ancestor"])
def test_ac16_finish_refuses_post_check_ref_movement(repo, tmp_path, change):
    root, origin, git = repo
    register(repo, following="41-alpha")
    target = _remote(origin, "main")
    write(root, A, PLAN)
    write(root, "app/code.py", "x = 3\n")
    commit(git)
    ancestor = git("rev-parse", "HEAD").stdout.strip()
    if change == "feature":
        argv = ["git", "commit", "--allow-empty", "-qm", "moved"]
        expected = target
    else:
        if change == "server":
            source = git("commit-tree", f"{target}^{{tree}}", "-p", target, "-m", "remote move").stdout.strip()
        else:
            source = ancestor
        git("push", "--no-verify", "-q", "origin", f"{source}:refs/heads/server-source")
        expected = source
        argv = ["git", f"--git-dir={origin}", "update-ref", "refs/heads/main", source]
    script = tmp_path / "merge-suite.py"
    script.write_text(f"import subprocess\nsubprocess.run({argv!r}, check=True)\n")
    r = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert r.returncode == 1, r.stdout + r.stderr
    assert _remote(origin, "main") == expected
    if change == "feature":
        assert "umbrella checkout or integration ref changed" in r.stderr
        assert "certificate written" not in r.stdout
    else:
        assert "stale info" in r.stderr


def test_ac16_local_only_umbrella_check_refuses(repo, tmp_path):
    _, _, git = repo
    register(repo, following="41-alpha")
    git("remote", "remove", "origin")
    r = cli(repo, tmp_path, "finish")
    assert r.returncode == 1 and "umbrella" in r.stdout and "origin" in r.stdout, r.stdout


def test_ac8_remote_cap_requires_local_runner(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    git("push", "--no-verify", "-q", "origin", "41-alpha")
    git("checkout", "-q", "main")
    path = root / "docs/process/model-policy.json"
    policy = json.loads(path.read_text())
    policy["phases"] = {"plan": {"command": "echo {prompt}", "remote": True}}
    path.write_text(json.dumps(policy))
    r = start(repo, tmp_path, "41", "--dry-run")
    assert r.returncode == 3 and "umbrella" in r.stderr and "local runner" in r.stderr, r.stdout + r.stderr


def test_ac10_unreadable_policy_is_projected_without_group_rows(repo, tmp_path):
    register(repo, PART_A + " rounds=bad\n")
    full = tower(repo, tmp_path)
    assert any(f["kind"] == "umbrella-unreadable" for f in full["findings"])
    selected = tower(repo, tmp_path, "--section", "umbrellas", "--section", "findings")
    assert "umbrellas" not in selected
    assert any(f["kind"] == "umbrella-unreadable" for f in selected["findings"])


def test_ac10_tower_displays_recorded_pass_when_evidence_cannot_clear_finish(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, A, PLAN.replace("tier: 1", "tier: 2"))
    write(root, "app/code.py", "x = 3\n")
    commit(git)
    head = git("rev-parse", "HEAD").stdout.strip()
    write(root, J + "/2026-07-04.md", review("alpha", 1, "pass").strip() + f" base={'0' * 40} head={head}\n")
    commit(git)
    result = tower(repo, tmp_path)
    assert result["umbrellas"][0]["parts"][0]["code_review"] == {"round": 1, "verdict": "pass"}
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 1 and "no clearing REVIEW" in finish.stdout, finish.stdout + finish.stderr


def test_ac10_tower_preserves_part_state_when_rounds_are_unknown(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, J + "/2026-07-04.md", "REVIEW work=#41\n")
    commit(git)
    result = tower(repo, tmp_path)
    part = result["umbrellas"][0]["parts"][0]
    assert part["state"] == "open" and part["review_state"] == "unknown"
    assert part["blocking_rounds"] is None and part["source_sha"]
    assert any(f["kind"] == "umbrella-unreadable" and f["severity"] == "high" for f in result["findings"])
    assert "recorded reviews: unknown" in cli(repo, tmp_path, "tower").stdout


def test_ac9_archive_rechecks_without_rebase_and_leaves_sibling_open(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, A, PLAN)
    write(root, "app/code.py", "x = 3\n")
    commit(git)
    base = git("rev-parse", "origin/main").stdout.strip()
    payload = git("rev-parse", "HEAD").stdout.strip()
    checkout = tmp_path / "integration-checkout"
    git("worktree", "add", "-q", str(checkout), "main")
    applied = cli(repo, tmp_path, "finish", "--apply")
    assert applied.returncode == 0 and "stopped before the merge" in applied.stdout, applied.stdout + applied.stderr
    assert "rebased" not in applied.stdout
    assert _probe(tmp_path).count("g") == 2  # green initial and archived-head checks
    assert git("diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", "HEAD").stdout.split() == [
        A, ARCHIVED_A,
    ]
    git("checkout", "-qb", "bundle-probe")
    write(root, J + "/2026-07-04.md", review("alpha", 1).strip() + f" base={base} head={payload}\n")
    commit(git, "docs: attest alpha round 1")
    bundle = cli(repo, tmp_path, "make_review_bundle", "--base", "origin/main", "--plan", A_PLAN)
    assert bundle.returncode == 0 and "attest.py --round 1" in bundle.stdout, bundle.stdout + bundle.stderr
    git("checkout", "-q", "41-alpha")
    landed = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert landed.returncode == 0, landed.stdout + landed.stderr
    assert git("-C", str(checkout), "rev-parse", "HEAD").stdout == git("rev-parse", "origin/main").stdout
    assert [p["state"] for p in tower(repo, tmp_path)["umbrellas"][0]["parts"]] == ["landed", "open"]
    git("checkout", "-qb", "unbound", "origin/main")
    write(root, "app/code.py", "x = 7\n")
    commit(git, "follow-up (#41)")
    assert _push(git, "origin", "unbound").returncode == 0  # released path and issue


def test_ac9_archived_part_cannot_archive_a_different_plan_on_retry(repo, tmp_path):
    root, _, git = repo
    other_plan = f"{P}/2026-07-04-other.md"
    git("checkout", "-q", "main")
    write(root, other_plan, PLAN)
    commit(git, "existing plan for issue 41")
    register(repo, following="41-alpha")
    write(root, ARCHIVED_A, PLAN)
    write(root, "app/code.py", "x = 3\n")
    commit(git, "complete alpha (#41)")
    head = git("rev-parse", "HEAD").stdout

    finish = cli(repo, tmp_path, "finish", "--apply")
    assert finish.returncode == 1, finish.stdout + finish.stderr
    assert "umbrella: archive batch" in finish.stdout, finish.stdout + finish.stderr
    assert git("rev-parse", "HEAD").stdout == head
    assert (root / other_plan).read_text() == (root / ARCHIVED_A).read_text() == PLAN
    assert not git("status", "--porcelain").stdout


@pytest.mark.parametrize("failure", ["move", "commit"])
def test_ac9_part_archive_failure_leaves_the_plan_and_index_intact(repo, tmp_path, failure):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, A, PLAN)
    write(root, "app/code.py", "x = 3\n")
    commit(git)
    head = git("rev-parse", "HEAD").stdout
    env = None
    if failure == "move":
        real_git = shlex.quote(shutil.which("git"))
        script = write(tmp_path, "bin/git",
                       f'#!/bin/sh\ncase "$*" in "mv {A} "*) exit 42 ;; esac\nexec {real_git} "$@"\n')
        env = {"PATH": f"{script.parent}{os.pathsep}{os.environ['PATH']}"}
    else:
        script = write(root, ".git/hooks/commit-msg", "#!/bin/sh\nexit 42\n")
    script.chmod(0o755)
    r = cli(repo, tmp_path, "finish", "--apply", env=env)
    assert r.returncode == 1 and "rolling back" in r.stderr, r.stdout + r.stderr
    assert (root / A).read_text() == PLAN and not (root / ARCHIVED_A).exists()
    assert git("rev-parse", "HEAD").stdout == head and not git("status", "--porcelain").stdout


def test_ac8_landed_cap_edit_reopens_local_dispatch_only_for_its_part(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    write(root, J + "/2026-07-04.md", review("#41", 2) + review("owner/repo#41", 2)
          + review("alpha", 8) + review("41-plan", 10))
    commit(git)
    git("checkout", "-q", "main")
    args = ("--umbrella", STEM, "--part", "a", "--dry-run")
    capped = start(repo, tmp_path, "41", *args)
    assert capped.returncode == 3 and "2/2 blocking" in capped.stderr, capped.stdout + capped.stderr
    assert start(repo, tmp_path, "42", "--dry-run").returncode == 0
    assert start(repo, tmp_path, "42", *args).returncode == 3
    git("checkout", "-qb", "lead")
    write(root, POLICY, POLICY_TEXT.replace("rounds=2", "rounds=3"))
    commit(git)
    applied = cli(repo, tmp_path, "finish", "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    git("checkout", "-q", "main")
    assert start(repo, tmp_path, "41", *args).returncode == 0
    assert start(repo, tmp_path, "42", "--dry-run").returncode == 0


def test_ac13_runtime_is_local_history_and_dispatch_still_refuses_corrupt_history(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    record = phase_history(root)
    assert tower(repo, tmp_path)["umbrellas"][0]["parts"][0]["runtime_seconds"] == 100
    broken = json.loads(record.read_text())
    broken["branches"]["41-alpha"]["windows"] = [[float("nan"), 100]]
    record.write_text(json.dumps(broken))
    assert tower(repo, tmp_path)["umbrellas"][0]["parts"][0]["runtime_seconds"] is None
    record.write_text("{bad")
    part = tower(repo, tmp_path)["umbrellas"][0]["parts"][0]
    assert part["runtime_seconds"] is None and part["blocking_rounds"] == 0
    git("checkout", "-q", "main")
    r = start(repo, tmp_path, "41", "--dry-run")
    assert r.returncode == 3 and "unreadable phase history" in r.stderr


def test_ac12_part_review_keys_and_plan_records_are_isolated(repo):
    root, _, git = repo
    gate = load_script(TEMPLATE_SCRIPTS / "check_review.py")
    ruling = "DECISION 2026-07-04 owner: round-cap work=#41 — authorize one more round"
    waiver = "review-waived: accepted by owner, tracked #41"
    register(repo, POLICY_TEXT + f"\n{ruling}\n{waiver}\n", following="41-alpha")
    b_plan = PLAN.replace("#41", "#42")
    alpha = gate._plan_work_ids(A_PLAN, PLAN, include_dedated=True)
    beta = gate._plan_work_ids("2026-07-04-beta", b_plan, include_dedated=True)
    assert gate.has_cap_owner_decision([ruling], alpha)
    assert not gate.has_cap_owner_decision([ruling], beta)
    # Q (T7): a question-id owner line backs no cap, and no waiver, even when it says round-cap
    q_line = 'DECISION 2026-07-04 owner ("go"): option A (round-cap work=#41) — more rounds? — q=0123456789'
    assert not gate.has_cap_owner_decision([q_line], alpha)
    rules = {"required_records_extra": [{"kind": "owner-decision", "when": {"tier_from": 2}}]}
    assert gate.waiver_owner_findings("p.md", PLAN + "\n" + waiver + "\n- " + q_line + "\n", 3, rules)
    assert not gate.waiver_owner_findings("p.md", PLAN + "\n" + waiver + "\n" + ruling + "\n", 3, rules)
    assert gate.review_waived(PLAN + "\n" + waiver)
    assert not gate.review_waived(b_plan)
    assert gate.record_kind(POLICY) is None
    assert not gate.has_cap_owner_decision(
        [text for _, text in gate.record_texts(root, ref="origin/main")], alpha,
    )
    a_pass = gate.parse_review_lines(review("alpha", 1, "pass"))[0][0][1]
    assert gate._cleared([a_pass], alpha, 2) and not gate._cleared([a_pass], beta, 2)
    write(root, A, PLAN)
    write(root, J + "/2026-07-04.md", review("alpha", 2) + review("#42", 3, "pass"))
    commit(git, "own edit (#41)")
    assert any("alpha" in finding for finding in gate.standing_block_findings(root))


def test_ac11_ownership_runs_even_with_a_proof_for_the_pushed_tip(repo, tmp_path):
    _, _, git = repo
    git("push", "-q", "origin", "feature")
    proof = git("push", "-q", "origin", "feature:refs/heads/proof-copy")
    assert "passed this push before" in proof.stderr, proof.stderr
    _probe(tmp_path)
    register(repo, following="unused")
    git("checkout", "-q", "feature")
    r = _push(git, "origin", "feature:refs/heads/renamed")
    assert "reserved" in r.stderr and not _probe(tmp_path), r.stderr


def test_ac11_ownership_runs_before_remote_scoped_routing(repo, tmp_path):
    root, _, git = repo
    git("checkout", "-q", "main")
    config = root / "docs/process/testing.local.json"
    testing = json.loads(config.read_text())
    testing["scoped_lane"] = "full"
    testing["lanes"] = {"scoped": {"wait": 0}, "full": {"host": "disposable", "remote_root": "/srv/lane"}}
    testing["stacks"]["app"]["full"] = [sys.executable, "-c", "raise SystemExit(0)"]
    config.write_text(json.dumps(testing))
    commit(git, "configure scoped lane")
    register(repo, following="outside")
    write(root, "app/code.py", "x = 8\n")
    commit(git)
    script = write(tmp_path, "bin/ssh", '#!/bin/sh\necho "ssh invoked" >&2\nexit 1\n')
    script.chmod(0o755)
    r = _push(git, "origin", "outside", env={"PATH": f"{script.parent}{os.pathsep}{os.environ['PATH']}"})
    assert "reserved" in r.stderr and "ssh invoked" not in r.stderr and not _probe(tmp_path), r.stderr


def test_ac5_inert_dispatch_refuses_asserted_umbrella(repo, tmp_path):
    r = start(repo, tmp_path, "41", "--umbrella", STEM, "--part", "a", "--dry-run")
    assert r.returncode == 3 and "do not match" in r.stderr, r.stderr
    assert "umbrellas" not in tower(repo, tmp_path)


def test_ac1_archive_only_history_uses_the_ordinary_routes(repo, tmp_path):
    root, _, git = repo
    git("checkout", "-q", "main")
    write(root, f"{U}/archive/{STEM}.md", POLICY_TEXT)
    commit(git, "historical umbrella")
    git("push", "--no-verify", "-q", "origin", "main")
    git("checkout", "-q", "feature")
    git("rebase", "-q", "main")
    finish = cli(repo, tmp_path, "finish")
    assert finish.returncode == 0 and "merge: PR with linear-history merge" in finish.stdout
    started = start(repo, tmp_path, "41", "--dry-run")
    assert started.returncode == 0 and "would start plan for #41 on issue-41 " in started.stdout
    result = tower(repo, tmp_path)
    assert "umbrellas" not in result and not any(f["kind"].startswith("umbrella-") for f in result["findings"])
    push = _push(git, "origin", "feature")
    assert push.returncode == 0 and "umbrella" not in push.stderr


def test_ac1_inert_forkless_feature_push_keeps_ordinary_route(repo):
    root, _, git = repo
    # Isolate the pre-push frame from the gate suite's own no-fork checks.
    write(root, "scripts/process/gate_runner.py", "raise SystemExit(0)\n")
    commit(git)
    unrelated = git("commit-tree", "HEAD^{tree}", "-m", "unrelated history").stdout.strip()
    git("reset", "--hard", unrelated)
    ordinary = _push(git, "origin", "feature")
    assert ordinary.returncode != 0 and "cannot select tests: no fork point" in ordinary.stderr, ordinary.stderr
    r = _push(git, "origin", "feature", env={"PROCESS_SKIP": "tests", "PROCESS_SKIP_REASON": "owner: host down"})
    assert r.returncode == 0 and "tests skipped" in r.stderr and "umbrella" not in r.stderr, r.stderr


def test_ac1_unborn_head_keeps_dispatch_and_tower_inert(render, tmp_path):
    root = render(tmp_path / "unborn", {"project_name": "d"})
    subprocess.run(["git", "init", "-qb", "main"], cwd=root, check=True)
    repo = root, None, None
    result = tower(repo, tmp_path, "--section", "umbrellas", "--section", "findings")
    assert "umbrellas" not in result and not any(f["kind"].startswith("umbrella-") for f in result["findings"])
    r = start(repo, tmp_path, "41", "--dry-run")
    assert r.returncode == 0 and "on issue-41 " in r.stdout, r.stdout + r.stderr


# --- U3.5 umbrella order (`after=`) ------------------------------------------------------

B_PLAN = "# Beta\n\ntier: 1\nissue: #42\n\n- [x] Implement\n"
ORDERED = POLICY_TEXT.replace("owns=frontend/", "owns=frontend/ after=a")


def _land(repo, tmp_path, branch, plan_path, plan, product):
    root, _, git = repo
    git("checkout", "-q", "-B", branch, "origin/main")
    write(root, plan_path, plan)
    write(root, product, "x = 1\n")
    commit(git, f"work on {branch}")
    return cli(repo, tmp_path, "finish", "--apply", "--tests")


@pytest.mark.parametrize("order", ["cyclic", "acyclic"])
def test_after_order_cyclic_refused(repo, order):
    root, _, git = repo
    register(repo, following="lead")
    after = " after=b" if order == "cyclic" else ""
    write(root, POLICY, ORDERED.replace("rounds=2", "rounds=2" + after))
    commit(git, "order the parts")
    r = _push(git, "origin", "HEAD")
    if order == "cyclic":
        assert r.returncode != 0 and "after= order is cyclic" in r.stderr, r.stderr
    else:
        assert r.returncode == 0, r.stderr


def test_after_order_landing_before_predecessor_refused(repo, tmp_path):
    root, origin, git = repo
    register(repo, ORDERED, following="lead")
    shown = tower(repo, tmp_path, "--section", "umbrellas")["umbrellas"][0]["parts"]
    assert shown[1]["after"] == ["a"] and shown[1]["waiting"] == ["a"] and "waiting" not in shown[0]
    early = _land(repo, tmp_path, "42-beta", B, B_PLAN, "frontend/app.py")
    assert early.returncode != 0 and "lands after a, which has not landed" in early.stdout, (
        early.stdout + early.stderr)
    bare = cli(repo, tmp_path, "finish", "--apply")
    assert bare.returncode != 0 and "lands after a" in bare.stdout, bare.stdout + bare.stderr
    first = _land(repo, tmp_path, "41-alpha", A, PLAN, "app/code.py")
    assert first.returncode == 0, first.stdout + first.stderr
    git("checkout", "-q", "42-beta")
    later = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert later.returncode == 0, later.stdout + later.stderr
    assert git("show", f"origin/main:{P}/archive/2026-07-04-beta.md").stdout == B_PLAN


def test_after_order_absent_keeps_landing_unchanged(repo, tmp_path):
    register(repo, following="lead")
    shown = tower(repo, tmp_path, "--section", "umbrellas")["umbrellas"][0]["parts"]
    assert all("waiting" not in part and "after" not in part for part in shown)
    r = _land(repo, tmp_path, "42-beta", B, B_PLAN, "frontend/app.py")
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("order", [True, False])
def test_after_order_dropped_predecessor_holds_once(repo, tmp_path, order):
    root, _, git = repo
    policy = (ORDERED if order else POLICY_TEXT) + "umbrella-drop: a — superseded\n"
    register(repo, policy, following="lead")
    git("checkout", "-q", "main")
    for _ in range(2):
        r = cli(repo, tmp_path, "dispatch", "autopilot")
        assert r.returncode == 0, r.stdout + r.stderr
    board = tower(repo, tmp_path, "--section", "board")["board"]
    held = [h for h in board if h.get("reason") == "dropped-predecessor"]
    if not order:
        assert held == []
        return
    assert len(held) == 1, board
    detail = held[0]["detail"]
    assert detail["dependents"] == ["b"] and detail["recommendation"] == "A"
    assert "roll b too" in detail["options"][0]["text"] and "drop the dependency" in detail["options"][1]["text"]
    rows = (root / ".git/process-dispatch/queue/holds.jsonl").read_text().splitlines()
    assert sum('"dropped-predecessor"' in row and '"kind": "hold"' in row for row in rows) == 1
    asked = json.loads(cli(repo, tmp_path, "owner_questions", "digest", "--umbrella", STEM, "--json").stdout)
    assert [i["kind"] for i in asked["items"]] == ["hold"] and asked["items"][0]["recommendation"] == "A"
    landing = _land(repo, tmp_path, "42-beta", B, B_PLAN, "frontend/app.py")
    assert landing.returncode != 0 and "a dropped" in landing.stdout, landing.stdout + landing.stderr


# --- U3.6 cap roll (`umbrella.cap_roll`, off by default) --------------------------------------

ROLL_LINE = "umbrella-drop: a — round cap, rolls to next release"


def _ticks(repo, tmp_path, n=2):
    for _ in range(n):
        r = cli(repo, tmp_path, "dispatch", "autopilot")
        assert r.returncode == 0, r.stdout + r.stderr


def _rolled(repo, tmp_path):
    board = tower(repo, tmp_path, "--section", "board")["board"]
    return [h for h in board if h.get("reason", "").startswith("cap-roll")]


def _bound(work, round_, verdict, base, head):
    return review(work, round_, verdict).strip() + f" base={base} head={head}\n"


@pytest.mark.parametrize("mode", ["code", "plan", "off", "legacy"])
def test_cap_rolls_part_without_owner_decision(repo, tmp_path, mode):
    """At the plan or the code cap the tick raises one `cap-roll` hold naming the drop line —
    only on origin's standing block, never a local-only one; nothing is written but the hold.
    Off (and a policy with other `umbrella` metadata) the tick and dispatch stay the base's."""
    root, origin, git = repo
    register(repo, following="41-alpha")
    base = git("rev-parse", "origin/main").stdout.strip()
    write(root, A, PLAN)
    commit(git, "plan (#41)")
    head = git("rev-parse", "HEAD").stdout.strip()
    work = "alpha-plan" if mode == "plan" else "alpha"
    write(root, J + "/2026-07-04.md", _bound(work, 1, "block", base, head) + _bound(work, 2, "block", base, head))
    commit(git, "two blocking rounds")  # 2/2 at the cap — local only
    git("checkout", "-q", "main")
    target = _remote(origin, "main")
    local = root / "docs/process/model-policy.local.json"
    local.write_text(json.dumps({"umbrella": {"cap_roll": True} if mode in ("code", "plan")
                                 else {"lead": "release"} if mode == "legacy" else {"cap_roll": False}}))
    _ticks(repo, tmp_path)
    assert _rolled(repo, tmp_path) == []  # a local-only block counts for nothing
    git("push", "-q", "--no-verify", "origin", "41-alpha")
    dry = cli(repo, tmp_path, "dispatch", "autopilot", "--dry-run")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    branches = git("branch", "--list").stdout
    _ticks(repo, tmp_path)
    rolled = _rolled(repo, tmp_path)
    assert git("branch", "--list").stdout == branches and _remote(origin, "main") == target  # writes nothing
    if mode in ("off", "legacy"):
        assert rolled == []
        status = cli(repo, tmp_path, "dispatch", "policy")
        assert status.returncode == 0, status.stdout + status.stderr
        return
    assert [h["reason"] for h in rolled] == ["cap-roll"], rolled
    detail = rolled[0]["detail"]
    assert detail["phase"] == mode and detail["line"] == ROLL_LINE and ROLL_LINE in detail["command"]
    holds = (root / ".git/process-dispatch/queue/holds.jsonl").read_text()
    assert "DECISION" not in holds and "round-cap" not in holds
    assert detail["command"].startswith("on a lead branch") and "finish.py --apply" in detail["command"]
    assert POLICY in detail["command"]  # the lead route is named; the controller lands nothing itself
    if mode == "plan":
        return
    # the trigger clears from another clone: the cached origin/41-alpha stays stale, the tick
    # reads origin itself (and fetches the new tip), so the newer pass closes the hold
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", "-b", "41-alpha", str(origin), str(other)], check=True)

    def og(*args):
        return subprocess.run(["git", "-C", str(other), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              capture_output=True, text=True, check=True)

    write(other, A, PLAN + "- [x] Fix the blocks\n")
    og("commit", "-qam", "fix (#41)")
    fixed = og("rev-parse", "HEAD").stdout.strip()
    write(other, J + "/2026-07-04.md", _bound(work, 1, "block", base, head) + _bound(work, 2, "block", base, head)
          + _bound(work, 3, "pass", base, fixed))
    og("commit", "-qam", "round 3 passes")
    og("push", "-q", "--no-verify", "origin", "41-alpha")
    stale = git("rev-parse", "origin/41-alpha").stdout.strip()
    d = load_script(root / "scripts/process/dispatch.py")
    d._umbrella_cap_rolls(root, d._umbrella_policies(root), dry_run=False)  # the step alone: no fetch first
    assert git("rev-parse", "origin/41-alpha").stdout.strip() == stale  # the cached ref is still the old tip
    assert [h for h in d.open_holds(root) if h.get("source") == "umbrella-cap"] == []
    _ticks(repo, tmp_path, 1)
    assert _rolled(repo, tmp_path) == []


def test_cap_roll_waits_for_an_owner_veto(repo, tmp_path, monkeypatch):
    """A part whose veto window is open gets no roll."""
    root, origin, git = repo
    register(repo, following="41-alpha")
    base = git("rev-parse", "origin/main").stdout.strip()
    head = git("rev-parse", "HEAD").stdout.strip()
    write(root, J + "/2026-07-04.md", _bound("alpha", 1, "block", base, head) + _bound("alpha", 2, "block", base, head))
    commit(git, "two blocking rounds")
    git("push", "-q", "--no-verify", "origin", "41-alpha")
    git("checkout", "-q", "main")
    (root / "docs/process/model-policy.local.json").write_text(json.dumps({"umbrella": {"cap_roll": True}}))
    d = load_script(root / "scripts/process/dispatch.py")
    monkeypatch.setattr(d, "_veto_windows", lambda _root: {"41-alpha": "open"})
    policies = d._umbrella_policies(root)
    d._umbrella_cap_rolls(root, policies, dry_run=False)
    assert [h for h in d.open_holds(root) if h.get("source") == "umbrella-cap"] == []
    monkeypatch.setattr(d, "_veto_windows", lambda _root: {})
    d._umbrella_cap_rolls(root, policies, dry_run=False)
    assert [h["reason"] for h in d.open_holds(root) if h.get("source") == "umbrella-cap"] == ["cap-roll"]
    monkeypatch.setattr(d, "_remote_head_or_none", lambda _root, _branch: None)  # origin unreadable
    d._umbrella_cap_rolls(root, policies, dry_run=False)
    assert [h["reason"] for h in d.open_holds(root) if h.get("source") == "umbrella-cap"] == ["cap-roll"]  # kept
