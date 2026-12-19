"""v2.135 U3.7 (AC-12 closing cases): invariant I5 through the real entry points.

I5: where `umbrella.authoritative_integration` is on, no umbrella closes — the tower's
`umbrella-closed` report or the closing landing (the archive move, or the drop of the last
open part) — without a green run of the configured `merge_suite` on the closing commit
itself, which then lands with the lease on the exact target. No certificate stands in for
that run (plan review B1 finding 7). Every route: finish, the pre-push hook, the train; an
unreadable flag refuses the closing landing. Flag off, every decision is the base's [P].
Moved in from spike S4; the reuse cases flipped with the struck reuse clause.
"""
import json
import os
import shutil
import sys

import pytest

import shlex

from _helpers import run_py, write
from test_pre_push import _env, _make_project, _remote
import test_train
import test_umbrella
from test_umbrella import A, PLAN, POLICY, POLICY_TEXT, STEM, U, cli, commit, register, tower

repo = test_umbrella.repo  # the rendered project with origin, push guard and an executable merge suite

ARCHIVED = f"{U}/archive/{STEM}.md"
DROPPED = POLICY_TEXT + "umbrella-drop: b — superseded\n"
CUSTOM = f"{sys.executable} -c pass"  # a project command that is not the configured suite: no certificate
SUITE = "import os\nwith open(os.environ['PROBE'], 'a') as probe:\n    probe.write('m\\n')\n"


def arm(root, on=True):
    with open(root / ".git/info/exclude", "a", encoding="utf-8") as f:  # never rides a commit
        f.write("docs/process/model-policy.local.json\n")
    write(root, "docs/process/model-policy.local.json",
          json.dumps({"umbrella": {"authoritative_integration": on}}))


def suite(tmp_path, tail=""):
    (tmp_path / "merge-suite.py").write_text(SUITE + tail)


def runs(tmp_path):
    p = tmp_path / "probe"
    return p.read_text().splitlines().count("m") if p.exists() else 0


def land_a(repo, tmp_path, *tests):
    root, _, git = repo
    git("checkout", "-q", "-B", "41-alpha", "origin/main")
    write(root, A, PLAN)
    write(root, "app/code.py", "x = 3\n")
    commit(git, "alpha (#41)")
    r = cli(repo, tmp_path, "finish", "--apply", *tests)
    assert r.returncode == 0, r.stdout + r.stderr
    git("fetch", "-q", "origin")


def archive_branch(repo):
    root, _, git = repo
    git("checkout", "-q", "-B", "lead", "origin/main")
    (root / U / "archive").mkdir(exist_ok=True)
    git("mv", POLICY, ARCHIVED)
    commit(git, "archive umbrella")


def drop_branch(repo, part="b"):
    root, _, git = repo
    git("checkout", "-q", "-B", "lead", "origin/main")
    with open(root / POLICY, "a", encoding="utf-8") as f:
        f.write(f"umbrella-drop: {part} — superseded\n")
    commit(git, "drop b")


def closing(repo, tmp_path):
    return {f["kind"] for f in tower(repo, tmp_path)["findings"] if f.get("what") == STEM}


def archived(repo):
    _, origin, git = repo
    return git("ls-tree", "--name-only", _remote(origin, "main"), "--", ARCHIVED).stdout.strip() == ARCHIVED


def move_target(repo, path="other/x.py"):
    """Origin's integration branch moves on with a code change outside the umbrella."""
    root, origin, git = repo
    here = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    git("checkout", "-q", "-B", "elsewhere", "origin/main")
    write(root, path, "y = 1\n")
    commit(git, "unrelated code")
    git("push", "-q", "--no-verify", "origin", "HEAD:main")
    git("fetch", "-q", "origin")
    git("checkout", "-q", here)
    return _remote(origin, "main")


@pytest.mark.parametrize("armed", [True, False])
def test_i5_close_without_integration_run(repo, tmp_path, armed):
    """No run: part a landed through a project command, the archive is a quiet range."""
    root, _, _ = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root, armed)
    assert closing(repo, tmp_path) == ({"umbrella-integration-due"} if armed else {"umbrella-closed"})
    archive_branch(repo)
    before = runs(tmp_path)  # the hook ran the suite at a's push to main: unrecorded (certify=False)
    bare = cli(repo, tmp_path, "finish", "--apply")
    if not armed:  # the base: a quiet archive lands with no run
        assert bare.returncode == 0 and archived(repo) and runs(tmp_path) == before, bare.stdout + bare.stderr
        return
    assert bare.returncode != 0 and not archived(repo), bare.stdout + bare.stderr
    assert "finish.py --apply --tests" in bare.stdout and runs(tmp_path) == before
    claim = cli(repo, tmp_path, "finish", "--apply", "--tests-passed")
    assert claim.returncode != 0 and not archived(repo), claim.stdout + claim.stderr
    custom = cli(repo, tmp_path, "finish", "--apply", "--tests", CUSTOM)
    assert custom.returncode != 0 and not archived(repo), custom.stdout + custom.stderr
    done = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert done.returncode == 0 and archived(repo) and runs(tmp_path) == before + 1, done.stdout + done.stderr


def test_i5_close_with_red_run(repo, tmp_path):
    root, _, _ = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    suite(tmp_path, "raise SystemExit(1)\n")
    archive_branch(repo)
    before = runs(tmp_path)
    red = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert red.returncode != 0 and not archived(repo) and runs(tmp_path) > before, red.stdout + red.stderr
    assert closing(repo, tmp_path) == {"umbrella-integration-due"}


@pytest.mark.parametrize("moved", [False, True])
def test_i5_exact_certificate_does_not_close(repo, tmp_path, moved):
    """Part a landed green with the configured suite (an exact merge certificate for the
    target's code tree). It is no closing run (B1 finding 7): the tower is due, and the
    archive pays a fresh run — on the unchanged target, and after origin moved on with code."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests")
    assert runs(tmp_path) == 1
    arm(root)
    assert closing(repo, tmp_path) == {"umbrella-integration-due"}
    if moved:
        move_target(repo)
        assert closing(repo, tmp_path) == {"umbrella-integration-due"}
    archive_branch(repo)
    assert cli(repo, tmp_path, "finish", "--apply").returncode != 0 and not archived(repo)
    done = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert done.returncode == 0 and archived(repo) and runs(tmp_path) == 2, done.stdout + done.stderr


@pytest.mark.parametrize("part_a", ["configured", "custom"])
def test_i5_closing_drop_runs_on_the_final_policy(repo, tmp_path, part_a):
    """The last open part is dropped: that lead edit closes the umbrella (another policy version
    on the same code). The suite runs fresh on the closing commit even where an exact merge
    certificate covers the same code tree (B1 finding 7: a suite may read the policy). Once
    that landing is on the target the tower reports closed; the archive is a closing landing
    too and is refused bare."""
    root, _, _ = repo
    register(repo, following="41-alpha")
    land_a(repo, tmp_path, *(("--tests",) if part_a == "configured" else ("--tests", CUSTOM)))
    before = runs(tmp_path)
    arm(root)
    assert closing(repo, tmp_path) == set()  # b is open: nothing closes
    drop_branch(repo)
    bare = cli(repo, tmp_path, "finish", "--apply")
    assert bare.returncode != 0 and "finish.py --apply --tests" in bare.stdout, bare.stdout + bare.stderr
    done = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert done.returncode == 0, done.stdout + done.stderr
    assert runs(tmp_path) == before + 1
    assert closing(repo, tmp_path) == {"umbrella-closed"}
    archive_branch(repo)
    again = cli(repo, tmp_path, "finish", "--apply")
    assert again.returncode != 0 and not archived(repo) and runs(tmp_path) == before + 1, again.stdout


def _git_shim(tmp_path):
    """A `git` that SIGKILLs its caller at the umbrella's leased push: a kill after the green run
    and its certificate, before the archive reaches origin."""
    real = shutil.which("git")
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "git").write_text(
        f"#!{sys.executable}\nimport os, signal, sys\n"
        "if 'push' in sys.argv and any(a.startswith('--force-with-lease') for a in sys.argv):\n"
        "    os.kill(os.getppid(), signal.SIGKILL)\n    sys.exit(1)\n"
        f"os.execv({real!r}, [{real!r}, *sys.argv[1:]])\n")
    (shim / "git").chmod(0o755)
    return {"PATH": f"{shim}{os.pathsep}{os.environ['PATH']}"}


@pytest.mark.parametrize("at", ["after-suite", "before-push"])
def test_i5_kill_between_green_run_and_archive(repo, tmp_path, at):
    """A kill after the green suite or at the leased push leaves origin unchanged; a later
    direct push of the same commit is refused (review r1 #1: the authorization was one-shot,
    bound to the killed invocation's push), and the rerun runs fresh."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    archive_branch(repo)
    before = runs(tmp_path)
    env = None
    if at == "after-suite":  # the suite is green, its caller dies before any certificate
        suite(tmp_path, "import signal\nos.kill(os.getppid(), signal.SIGKILL)\n")
    else:
        env = _git_shim(tmp_path)
    killed = cli(repo, tmp_path, "finish", "--apply", "--tests", env=env)
    assert killed.returncode != 0 and not archived(repo) and runs(tmp_path) == before + 1, \
        killed.stdout + killed.stderr
    suite(tmp_path)
    direct = git("push", "-q", "origin", "HEAD:main", env=ROUTED, check=False)
    assert direct.returncode != 0 and not archived(repo), direct.stdout + direct.stderr
    # nothing closed on the target; the rerun runs fresh, its certificate notwithstanding
    assert closing(repo, tmp_path) == {"umbrella-integration-due"}
    done = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert done.returncode == 0 and archived(repo), done.stdout + done.stderr
    assert runs(tmp_path) == before + 2


def test_i5_stale_green_after_target_moved(repo, tmp_path):
    """The archive's own green run goes stale: origin moves with code while it runs."""
    root, origin, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    target = _remote(origin, "main")
    moved = move_target(repo)
    git(f"--git-dir={origin}", "update-ref", "refs/heads/main", target)  # staged: origin back at target
    git("update-ref", "refs/remotes/origin/main", target)
    archive_branch(repo)
    before = runs(tmp_path)
    once = tmp_path / "moved-once"
    suite(tmp_path, f"import subprocess\nif not os.path.exists({str(once)!r}):\n"
                    f"    open({str(once)!r}, 'w').close()\n"
                    f"    subprocess.run(['git', '--git-dir={origin}', 'update-ref', 'refs/heads/main', '{moved}'],"
                    " check=True)\n")
    stale = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert stale.returncode != 0 and not archived(repo) and runs(tmp_path) == before + 1, \
        stale.stdout + stale.stderr
    done = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert done.returncode == 0 and archived(repo), done.stdout + done.stderr
    assert runs(tmp_path) == before + 2  # the rebased archive carries other code: a fresh run


ROUTED = {"PROCESS_MERGE_ROUTE": "finish"}  # set by hand: the route marker without finish's run
OVERRIDE = {"PROCESS_OWNER_OVERRIDE": "push it past the train"}


@pytest.mark.parametrize("route", ["routed", "override"])
@pytest.mark.parametrize("armed", [True, False])
def test_i5_hook_refuses_a_closing_push_past_finish(repo, tmp_path, armed, route):
    """A closing push straight to main (the hand-set route marker, the owner's logged
    override) is refused by the pre-push hook while the flag is on: no closing run of that
    commit is recorded. Flag off, the same push lands as on the base."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root, armed)
    archive_branch(repo)
    pushed = git("push", "-q", "origin", "HEAD:main", env=ROUTED if route == "routed" else OVERRIDE, check=False)
    if not armed:
        assert pushed.returncode == 0 and archived(repo), pushed.stdout + pushed.stderr
        return
    assert pushed.returncode != 0 and not archived(repo), pushed.stdout + pushed.stderr
    assert "finish.py --apply --tests" in pushed.stderr


def test_i5_hook_refuses_a_closing_drop_past_finish(repo, tmp_path):
    root, _, git = repo
    register(repo, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    drop_branch(repo)
    pushed = git("push", "-q", "origin", "HEAD:main", env=ROUTED, check=False)
    assert pushed.returncode != 0 and "closes" in pushed.stderr, pushed.stdout + pushed.stderr
    assert git("show", f"{_remote(repo[1], 'main')}:{POLICY}").stdout == POLICY_TEXT


def test_i5_unreadable_flag_refuses_the_closing_landing(repo, tmp_path):
    """The flag read fails closed for this gate: an unreadable model policy refuses the closing
    landing in every form — finish (the configured suite too, before any run), the hook — and
    the tower reports the close due."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    write(root, "docs/process/model-policy.local.json", "{ not json")
    assert closing(repo, tmp_path) == {"umbrella-integration-due"}
    archive_branch(repo)
    before = runs(tmp_path)
    for args in ((), ("--tests",)):
        r = cli(repo, tmp_path, "finish", "--apply", *args)
        assert r.returncode != 0 and not archived(repo), r.stdout + r.stderr
        assert "cannot be read" in r.stdout and runs(tmp_path) == before, r.stdout
    pushed = git("push", "-q", "origin", "HEAD:main", env=ROUTED, check=False)
    assert pushed.returncode != 0 and not archived(repo), pushed.stdout + pushed.stderr


TRAIN_POLICY = (".process-work/umbrellas/2026-09-20-package.md",
                "# Package\n\n- umbrella-part: a issue=#41 branch=41-alpha plan=2026-09-20-41-alpha owns=app/\n"
                "umbrella-part: b issue=#42 branch=42-beta plan=2026-09-20-42-beta owns=frontend/\n"
                "umbrella-drop: b — superseded\n")
TRAIN_LANDED_A = (".process-work/plans/archive/2026-09-20-41-alpha.md",
                  "# 41-alpha\n\ntier: 1\nissue: #41\n\n## Decisions\n")


@pytest.mark.parametrize("armed", [True, False])
def test_i5_train_refuses_a_closing_passenger(render, tmp_path, armed):
    """A reviewed lead branch that archives the closed umbrella is a quiet passenger: the train
    would merge it with no run. Armed, it does not board, with the finish command; flag off it
    rides as on the base."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    test_train._repo(out)
    with open(out / ".git/info/exclude", "a", encoding="utf-8") as f:
        f.write("docs/process/model-policy.local.json\n")
    write(out, "docs/process/model-policy.local.json",
          json.dumps({"umbrella": {"authoritative_integration": armed}}))
    test_train._main_commit(out, dict([TRAIN_POLICY, TRAIN_LANDED_A]), "umbrella, a landed, b dropped")
    archived_at = TRAIN_POLICY[0].replace("umbrellas/", "umbrellas/archive/")
    test_train._branch(out, "lead", {archived_at: TRAIN_POLICY[1]}, delete=(TRAIN_POLICY[0],))
    test_train._branch(out, "other", {"src/o.py": "o\n"})
    cands = {c["branch"]: c for c in json.loads(test_train._train(out, "plan", "--json").stdout)["candidates"]}
    assert cands["other"]["eligible"] is True
    if armed:
        assert cands["lead"]["eligible"] is False, cands["lead"]
        assert any("closes umbrella" in r and "finish.py --apply --tests" in r for r in cands["lead"]["reasons"])
    else:
        assert cands["lead"]["eligible"] is True, cands["lead"]
    r = test_train._train(out, "run", "--force", "--suite", "true")
    assert r.returncode == 0, r.stdout + r.stderr
    log = test_train._git(out, "log", "--oneline", "main").stdout
    assert "train: merge other" in log and ("train: merge lead" in log) is not armed


def test_i5_closing_landing_needs_a_configured_suite(repo, tmp_path):
    """No configured `merge_suite`: the closing landing is refused bare and with another
    command, naming the missing suite; nothing runs, nothing lands."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    git("checkout", "-q", "-B", "unconfigure", "origin/main")
    config = root / "docs/process/testing.local.json"
    testing = json.loads(config.read_text())
    testing.pop("merge_suite")
    config.write_text(json.dumps(testing))
    commit(git, "no merge suite")
    git("push", "-q", "--no-verify", "origin", "HEAD:main")
    git("fetch", "-q", "origin")
    archive_branch(repo)
    before = runs(tmp_path)
    for args in ((), ("--tests", CUSTOM)):
        r = cli(repo, tmp_path, "finish", "--apply", *args)
        assert r.returncode != 0 and not archived(repo), r.stdout + r.stderr
        assert "merge_suite" in r.stdout and runs(tmp_path) == before, r.stdout



def test_i5_flag_from_a_linked_worktree(repo, tmp_path):
    """Review r1 #2: the flag lives in the main worktree's ignored local overlay; a lead
    landing from a linked worktree reads the same source — bare is refused, `--tests` runs."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    wt = tmp_path / "lead-wt"
    git("worktree", "add", "-q", "-b", "lead", str(wt), "origin/main")
    (wt / U / "archive").mkdir(exist_ok=True)
    wgit = lambda *a, **k: git("-C", str(wt), *a, **k)  # noqa: E731
    wgit("mv", POLICY, ARCHIVED)
    wgit("commit", "-qm", "archive umbrella")
    before = runs(tmp_path)

    def finish(*args):
        return run_py(wt / "scripts/process/finish.py", "--apply", *args, cwd=wt, env=_env(tmp_path))

    bare = finish()
    assert bare.returncode != 0 and not archived(repo) and runs(tmp_path) == before, bare.stdout + bare.stderr
    assert "finish.py --apply --tests" in bare.stdout
    done = finish("--tests")
    assert done.returncode == 0 and archived(repo) and runs(tmp_path) == before + 1, done.stdout + done.stderr


def test_i5_unknown_close_touching_a_policy_refuses(repo, tmp_path):
    """Review r1 #4: an unreadable model overlay and an unrelated malformed active umbrella
    make the closing status unknown; a push that touches umbrella policy is refused — the
    drop of the last open part does not pass on the base's say."""
    root, _, git = repo
    register(repo, DROPPED, following="x")
    git("checkout", "-q", "main")
    write(root, f"{U}/2026-07-05-broken.md", "# Broken\n\numbrella-part a\n")
    commit(git, "a malformed umbrella")
    git("push", "-q", "--no-verify", "origin", "main")
    git("fetch", "-q", "origin")
    arm(root)
    write(root, "docs/process/model-policy.local.json", "{ not json")
    drop_branch(repo, part="a")
    pushed = git("push", "-q", "origin", "HEAD:main", env=ROUTED, check=False)
    assert pushed.returncode != 0 and "cannot tell" in pushed.stderr, pushed.stdout + pushed.stderr
    assert "umbrella-drop: a" not in git("show", f"{_remote(repo[1], 'main')}:{POLICY}").stdout


SKIPPED = {**ROUTED, "PROCESS_SKIP": "gates", "PROCESS_SKIP_REASON": "owner emergency"}


@pytest.mark.parametrize("armed", [True, False])
def test_i5_gate_skip_does_not_pass_a_closing_push(repo, tmp_path, armed):
    """Review r1 #5: while armed the closing check runs whatever `PROCESS_SKIP` says; flag off
    the owner's logged skip behaves as on the base."""
    root, _, git = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root, armed)
    archive_branch(repo)
    pushed = git("push", "-q", "origin", "HEAD:main", env=SKIPPED, check=False)
    assert (pushed.returncode == 0) is (not armed) and archived(repo) is (not armed), pushed.stdout + pushed.stderr


def test_i5_legacy_umbrella_value_is_off(repo, tmp_path):
    """Review r1 #6: a readable policy whose `umbrella` value is no mapping (the validator
    accepts it and reads no flag) is off: the quiet archive lands bare, as on the base."""
    root, _, _ = repo
    register(repo, DROPPED, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    with open(root / ".git/info/exclude", "a", encoding="utf-8") as f:
        f.write("docs/process/model-policy.local.json\n")
    write(root, "docs/process/model-policy.local.json", json.dumps({"umbrella": []}))
    assert closing(repo, tmp_path) == {"umbrella-closed"}
    archive_branch(repo)
    before = runs(tmp_path)
    bare = cli(repo, tmp_path, "finish", "--apply")
    assert bare.returncode == 0 and archived(repo) and runs(tmp_path) == before, bare.stdout + bare.stderr


TWO_POLICY = (".process-work/umbrellas/2026-09-20-package.md",
              "# Package\n\n- umbrella-part: a issue=#41 branch=41-alpha plan=2026-09-20-41-alpha owns=app/\n\n"
              "Prose one.\nProse two.\nProse three.\nProse four.\n\n"
              "- umbrella-part: b issue=#42 branch=42-beta plan=2026-09-20-42-beta owns=frontend/\n")


@pytest.mark.parametrize("armed", [True, False])
def test_i5_train_refuses_a_closing_combination(render, tmp_path, armed):
    """Review r1 #3: two reviewed lead branches drop different open parts in separate hunks;
    neither closes alone, their staged merge does. Armed, the train checks the staged commit
    before its local fast-forward and lands nothing; flag off both ride as on the base."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    test_train._repo(out)
    with open(out / ".git/info/exclude", "a", encoding="utf-8") as f:
        f.write("docs/process/model-policy.local.json\n")
    write(out, "docs/process/model-policy.local.json",
          json.dumps({"umbrella": {"authoritative_integration": armed}}))
    test_train._main_commit(out, dict([TWO_POLICY]), "umbrella, a and b open")
    path, text = TWO_POLICY
    head, tail = text.split("Prose one.")
    test_train._branch(out, "drop-a", {path: head + "umbrella-drop: a — x\n\nProse one." + tail})
    test_train._branch(out, "drop-b", {path: text + "umbrella-drop: b — y\n"})
    cands = {c["branch"]: c for c in json.loads(test_train._train(out, "plan", "--json").stdout)["candidates"]}
    assert cands["drop-a"]["eligible"] is True and cands["drop-b"]["eligible"] is True, cands
    before = test_train._git(out, "rev-parse", "main").stdout
    r = test_train._train(out, "run", "--force", "--suite", "true")
    log = test_train._git(out, "log", "--oneline", "main").stdout
    if armed:
        assert test_train._git(out, "rev-parse", "main").stdout == before, log
        assert "closes umbrella" in r.stdout + r.stderr, r.stdout + r.stderr
    else:
        assert r.returncode == 0 and "train: merge drop-a" in log and "train: merge drop-b" in log, r.stdout + r.stderr


@pytest.fixture
def hooks_repo(render, tmp_path):
    """The rendered project with only `git_hooks` (no telemetry forced), origin, the push guard
    and an executable merge suite that records the commit and policy bytes it sees."""
    root, origin, git = _make_project(render, tmp_path)
    git("checkout", "-q", "main")
    git("rm", "-q", ".pre-commit-config.yaml")
    config = root / "docs/process/testing.local.json"
    testing = json.loads(config.read_text())
    (tmp_path / "merge-suite.py").write_text(SUITE + SEEN)
    testing["merge_suite"] = shlex.join([sys.executable, str(tmp_path / "merge-suite.py")])
    config.write_text(json.dumps(testing))
    git("commit", "-qam", "use standalone push guard and executable suite")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("rebase", "-q", "main")
    return root, origin, git


SEEN = (f"import json, subprocess\nhead = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, "
        f"text=True).stdout.strip()\npolicy = open({POLICY!r}).read() if os.path.exists({POLICY!r}) else None\n"
        "with open(os.environ['PROBE'] + '.seen', 'a') as seen:\n    seen.write(json.dumps([head, policy]) + '\\n')\n")


def test_i5_closing_drop_suite_sees_the_closing_commit(hooks_repo, tmp_path):
    """Review r1 #7: in a render with only git hooks, the closing drop's run executes on the
    closing commit itself — the SHA that lands and the final policy bytes."""
    repo = hooks_repo
    root, origin, git = repo
    register(repo, following="41-alpha")
    land_a(repo, tmp_path, "--tests", CUSTOM)
    arm(root)
    drop_branch(repo)
    seen = tmp_path / "probe.seen"
    lines = seen.read_text().splitlines() if seen.exists() else []
    done = cli(repo, tmp_path, "finish", "--apply", "--tests")
    assert done.returncode == 0, done.stdout + done.stderr
    new = seen.read_text().splitlines()[len(lines):]
    assert len(new) == 1, new
    head, policy = json.loads(new[0])
    assert head == _remote(origin, "main") and policy == DROPPED
    assert closing(repo, tmp_path) == {"umbrella-closed"}
