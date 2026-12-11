"""Push-to-full acceptance tests using the rendered hook and a disposable SSH host."""
import contextlib
import fcntl
import json
import re
import subprocess
import sys
import time

import pytest
from _helpers import init_repo
from test_lane_remote import Rig, _wait_for
from test_pre_push import PROBE_GATE, _git, _probe, _remote, _write

CFG = "docs/process/testing.local.json"
PROBE = """\
import json, os, subprocess, sys
from pathlib import Path

sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
with open(os.environ.get("PROBE") or Path.home() / "host-probe", "a") as out:
    print(json.dumps([Path.cwd().name, sha, sys.argv[1:]]), file=out)
if Path("red-flag").exists() and sys.argv[1:] != ["tests/deleted.py"]:
    raise SystemExit(1)
"""
DRIVER = """\
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, "scripts/process")
import pre_push, process_git, lane, testing_config, test_select, certificate, check_review

root = Path.cwd()
"""


class PushRig:
    def __init__(self, render, tmp):
        self.tmp = tmp
        self.host = Rig(tmp / "host")
        self.host_probe = self.host.home / "host-probe"
        self.root = render(tmp / "work", {"project_name": "d", "modules": {"git_hooks": True}})
        self.bare = tmp / "origin.git"
        self.cfg = self.host.cfg
        self.cfg.update(scoped_lane="full", lane_dir=str(self.host.local_lanes),
                        merge_suite='echo m >> "$PROBE"', stacks={"app": self.stack()})
        self.full.update(run_timeout=60)
        self.cfg["lanes"]["scoped"]["wait"] = 0
        self.write_config()
        _write(self.root, "docs/process/gates.local.json", json.dumps(PROBE_GATE))
        _write(self.root, "scripts/test-probe.py", PROBE)
        for path in ("app/code", "outside/deleted", "tests/with space.py", "tests/deleted.py"):
            _write(self.root, path, "baseline\n")
        init_repo(self.root)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True)
        self.git("remote", "add", "origin", str(self.bare))
        self.git("push", "-q", "--no-verify", "origin", "main")
        self.git("checkout", "-qb", "feature")
        installed = self.python(["scripts/process/install_hooks.py"])
        assert installed.returncode == 0, installed.stderr

    @staticmethod
    def stack():
        return {"paths": ["app/"], "runner": ["python3", "scripts/test-probe.py", "{paths}"],
                "full": ["python3", "scripts/test-probe.py", "full-suite"],
                "tests": ["tests/*.py"], "map": [{"from": "app/code", "to": ["tests/with space.py"]}],
                "pins": {"outside/deleted": ["tests/deleted.py"]}, "unmapped": "full", "timeout": 30}

    @property
    def full(self):
        return self.cfg["lanes"]["full"]

    def write_config(self):
        _write(self.root, CFG, json.dumps(self.cfg))

    def git(self, *args, **kwargs):
        return _git(self.root, self.tmp, *args, **kwargs)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "change")
        return self.head

    @property
    def head(self):
        return self.git("rev-parse", "HEAD").stdout.strip()

    def change(self, path="app/code"):
        _write(self.root, path, "branch edit\n")
        return self.commit()

    def integrate(self, *, write_config=True):
        if write_config:
            self.write_config()
        self.commit()
        self.git("push", "-q", "--no-verify", "origin", "HEAD:main")

    def python(self, args, *, text=None, env=None):
        environ = self.host.env(PROBE=str(self.tmp / "probe"), **(env or {}))
        # The route must choose the integrated lane_dir even with a caller override.
        environ["PROCESS_LANE_DIR"] = str(self.tmp / "other-lanes")
        return subprocess.run([sys.executable, *args], cwd=self.root, env=environ,
                              input=text, capture_output=True, text=True, timeout=60)

    def line(self, sha=None, target="feature", old=None):
        return f"refs/heads/feature {sha or self.head} refs/heads/{target} {old or '0' * 40}\n"

    def hook(self, *, lines=None, env=None, shim=""):
        args = ["-c", DRIVER + shim + "\nraise SystemExit(pre_push.main([]))"] if shim else [
            "scripts/process/pre_push.py"]
        return self.python(args, text=self.line() if lines is None else lines, env=env)

    def push(self, *, env=None):
        return self.git("push", "origin", "feature", check=False, env=self.host.env(**(env or {})) | {
            "PROBE": str(self.tmp / "probe")})

    def remote(self):
        return _remote(self.bare, "refs/heads/feature")

    def commands(self):
        if not self.host_probe.exists():
            return []
        return [json.loads(line) for line in self.host_probe.read_text().splitlines()]

    def assert_command(self, sha, *args):
        [[cwd, got_sha, argv]] = self.commands()
        assert got_sha == sha and argv == list(args)
        assert f"/runs/{cwd}/scripts/process/lane.py" in self.host_run()
        assert cwd != self.root.name

    def host_run(self):
        [command] = [c["command"] for c in self.host.calls() if "--remote-dir" in c["command"]]
        return command


@pytest.fixture
def project(render, tmp_path):
    return PushRig(render, tmp_path)


@pytest.mark.parametrize("full", [False, True])
def test_ac1_pushed_argv_and_working_directory(project, full):
    if full:
        sha = project.change("app/unmapped")
        expected = ["full-suite"]
    else:
        _write(project.root, "app/code", "code\n")
        (project.root / "outside/deleted").unlink()
        sha = project.commit()
        expected = ["tests/deleted.py", "tests/with space.py"]
    run = project.push()
    assert run.returncode == 0 and f"passed on full at {sha}" in run.stderr, run.stderr
    project.assert_command(sha, *expected)
    assert project.remote() == sha and _probe(project.tmp) == ["g"]


def test_ac1_red_command_does_not_move_the_destination(project):
    project.change()
    project.change("red-flag")
    run = project.push()
    assert run.returncode == 1 and project.remote() == "", run.stderr
    assert len(project.commands()) == 1 and "passed on full" not in run.stderr
    assert _probe(project.tmp) == ["g"]


def test_ac1_missing_pinned_target_refuses_before_transport(project):
    pinned_target = "tests/missing.py"
    project.cfg["stacks"]["app"]["pins"]["outside/deleted"] = [pinned_target]
    project.integrate()
    _write(project.root, "app/code", "branch edit\n")
    (project.root / "outside/deleted").unlink()
    project.commit()

    run = project.hook()
    assert run.returncode == 2, run.stderr
    assert f"missing pinned targets: {pinned_target}" in run.stderr
    assert not project.host.calls() and _probe(project.tmp) == ["g"]


@pytest.mark.parametrize("script", ["replacement", "missing"])
def test_ac1_requires_the_template_lane_script(project, script):
    if script == "replacement":
        _write(project.root, "scripts/lane.py", "print('project lane ran')\n")
    else:
        (project.root / "scripts/process/lane.py").unlink()
    project.change()

    run = project.hook()
    assert run.returncode == 2, run.stderr
    assert "needs the template's scripts/process/lane.py" in run.stderr
    assert "PROCESS_LANE_HERE=1" in run.stderr
    assert "project lane ran" not in run.stdout and not project.host.calls()


def test_ac1_live_inert_classification_does_not_suppress_routed_tests(project):
    source = "app/banner.svg"
    project.cfg["areas"] = {"inert": [source]}
    project.cfg["stacks"]["app"]["map"][0]["from"] = source
    project.integrate()
    sha = project.change(source)
    # quiet protects mapped paths in real profiles. Isolate that protection to
    # exercise a live inert classification alongside a committed test mapping.
    shim = f"""
test_input_of = pre_push.quiet.test_input_of
def test_input(cfg, path):
    return None if path == {source!r} else test_input_of(cfg, path)
pre_push.quiet.test_input_of = test_input
"""
    here = project.hook(shim=shim, env={"PROCESS_LANE_HERE": "1"})
    assert here.returncode == 0 and f"inert: {source}" in here.stderr, here.stderr
    assert not project.host.calls() and _probe(project.tmp) == ["g"]

    routed = project.hook(shim=shim)
    assert routed.returncode == 0 and f"passed on full at {sha}" in routed.stderr, routed.stderr
    project.assert_command(sha, "tests/with space.py")
    assert _probe(project.tmp) == ["g"]


@pytest.mark.parametrize("stub_gates", [False, True])
def test_ac2_checkout_moves_after_validation(project, stub_gates):
    sha = project.change()
    later = project.change("app/unmapped")
    project.git("checkout", "--detach", sha)
    shim = f"""
original = testing_config.load
def load(root):
    cfg = original(root)
    subprocess.run(["git", "checkout", "--detach", {later!r}], check=True)
    testing_config.load = original
    return cfg
testing_config.load = load
"""
    if stub_gates:
        shim += "\npre_push._gates = lambda *args: 0\n"
    run = project.hook(lines=project.line(sha), shim=shim)
    assert run.returncode == (75 if stub_gates else 1), run.stderr
    expected = "expected HEAD" if stub_gates else f"gate-runner: the push carries {sha[:10]}"
    assert expected in run.stderr, run.stderr
    assert not project.host.calls() and not project.remote()


def test_ac2_two_refs_of_one_detached_oid_run_once(project):
    sha = project.change()
    project.git("checkout", "--detach", sha)
    run = project.hook(lines=project.line() + project.line(target="copy"))
    assert run.returncode == 0, run.stderr
    project.assert_command(sha, "tests/with space.py")


@pytest.mark.parametrize("other", ["previous", "not-an-oid"])
@pytest.mark.parametrize(("env", "message"), [
    ({}, "OID"),
    ({"PROCESS_LANE_HERE": "0"}, "PROCESS_LANE_HERE='0' is invalid"),
], ids=["routed", "invalid-here"])
def test_ac2_ac9_mixed_or_invalid_pushed_oids_refuse(project, other, env, message):
    previous = project.head
    project.change()
    run = project.hook(lines=project.line() + project.line(
        sha=previous if other == "previous" else other, target="copy"), env=env)
    assert run.returncode == 2 and message in run.stderr, run.stderr
    assert not project.host.calls()


@contextlib.contextmanager
def _hold(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _lock(project, where, lane="full"):
    directory = project.host.local_lanes if where == "local" else project.host.rroot / "lanes"
    return directory / f"test-lane-{lane}.lock"


@pytest.mark.parametrize("where", ["local", "host", "unreachable"])
def test_ac4_refusal_has_retry_and_here_without_touching_suite_abort(project, where):
    project.change()
    abort = project.tmp / "suite-abort"
    abort.write_bytes(b"existing\n")
    env = {
        "PROCESS_SUITE_ABORT": str(abort),
        "PROCESS_LANE_HELD": json.dumps([f"{project.host.local_lanes}\nfull"]),
        "PROCESS_LANE_POLICY": str(project.tmp / "unrelated-policy"),
        "PROCESS_LANE_REMOTE_RUN": "unrelated-lane",
    }
    with contextlib.ExitStack() as stack:
        if where == "unreachable":
            env["PROCESS_LANE_SSH"] = str(project.tmp / "missing-ssh")
        else:
            stack.enter_context(_hold(_lock(project, where)))
        run = project.hook(env=env)
    assert run.returncode == 75, run.stderr
    assert "retry" in run.stderr and "PROCESS_LANE_HERE=1" in run.stderr
    assert "lane.py status" in run.stderr and "lane.py doctor --lane full" in run.stderr
    assert not project.commands() and not project.remote()
    assert abort.read_bytes() == b"existing\n"
    if where == "local":
        assert not project.host.calls()
    if where == "host":
        assert "--wait=0.000" in project.host_run()


def test_ac4_host_scoped_hold_does_not_block_the_full_route(project):
    sha = project.change()
    with _hold(_lock(project, "host", "scoped")):
        run = project.hook()
    assert run.returncode == 0, run.stderr
    project.assert_command(sha, "tests/with space.py")


def _advance_baseline(project):
    base = project.git("rev-parse", "origin/main").stdout.strip()
    tree = project.git("rev-parse", f"{base}^{{tree}}").stdout.strip()
    tip = project.git("commit-tree", tree, "-p", base, "-m", "advance integration").stdout.strip()
    return base, tip


def test_ac5_scope_uses_one_pinned_fork_even_when_origin_advances(project):
    base, tip = _advance_baseline(project)
    sha = project.change()
    run = project.hook(shim=f"""
forks = []
fork_point = process_git.fork_point
def fork(root, base, tip):
    forks.append((base, tip))
    return fork_point(root, base, tip)
process_git.fork_point = fork
paths_in_flight = check_review.paths_in_flight
def paths(*args, **kwargs):
    result = paths_in_flight(*args, **kwargs)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", {tip!r}], check=True)
    return result
check_review.paths_in_flight = paths
pre_push.paths_in_flight = paths
import atexit
atexit.register(lambda: print("scoped forks:", forks))
""")
    assert run.returncode == 0, run.stderr
    assert f"scoped forks: {[(base, sha)]}" in run.stdout
    project.assert_command(sha, "tests/with space.py")


def test_ac5_behind_fetched_integration_refuses(project):
    _base, tip = _advance_baseline(project)
    project.change()
    project.git("update-ref", "refs/remotes/origin/main", tip)
    run = project.hook()
    assert run.returncode == 2 and "rebase" in run.stderr and "PROCESS_LANE_HERE=1" in run.stderr
    assert not project.host.calls()


def test_ac5_remote_sha_fallback_only_under_here(project):
    old = project.change()
    project.git("push", "-q", "--no-verify", "origin", "feature")
    project.change("outside/deleted")
    project.git("update-ref", "-d", "refs/remotes/origin/main")
    project.git("branch", "-D", "main")
    lines = project.line(old=old)
    control = project.hook(lines=lines, env={"PROCESS_LANE_HERE": "1"})
    assert control.returncode == 0 and _probe(project.tmp)[-1].endswith('["tests/deleted.py"]]'), control.stderr
    run = project.hook(lines=lines)
    assert run.returncode == 2 and "PROCESS_LANE_HERE=1" in run.stderr, run.stderr
    push = project.push()
    assert push.returncode != 0 and "PROCESS_LANE_HERE=1" in push.stderr, push.stderr
    assert not project.host.calls() and project.remote() == old


@pytest.mark.parametrize(("problem", "exit_code", "message"), [
    ("uncommitted", 75, "differs from"), ("filtered", 75, "differs from"),
    ("symlink", 75, "regular"), ("truncated", 2, "tree"), ("malformed", 2, "tree"),
])
def test_ac6_hook_checks_committed_raw_policy_and_tree(project, problem, exit_code, message):
    shim = ""
    if problem == "uncommitted":
        project.cfg.pop("scoped_lane")
        project.integrate()
        project.cfg["scoped_lane"] = "full"
    if problem == "filtered":
        _write(project.root, ".gitattributes", f"{CFG} filter=normalize\n")
        project.integrate()
        project.git("config", "filter.normalize.clean", r"tr -d '\n'")
    if problem == "symlink":
        cfg = project.root / CFG
        cfg.rename(project.root / "testing-json")
        cfg.symlink_to("../../testing-json")
        project.integrate(write_config=False)
    project.change()
    if problem == "uncommitted":
        project.write_config()
    if problem == "filtered":
        cfg = project.root / CFG
        # The alternate raw map still has the same clean-filtered Git blob.
        cfg.write_text(cfg.read_text().replace('"map": [', '"map": [\n'))
        assert project.git("hash-object", CFG).stdout == project.git("rev-parse", f"HEAD:{CFG}").stdout
    if problem in ("truncated", "malformed"):
        result = b"x" if problem == "truncated" else b"100644 commit incorrect\tfile\0"
        shim = f"""
git_bytes = process_git.git_bytes
def corrupted(root, *args, **kwargs):
    return {result!r} if args[0] == "ls-tree" else git_bytes(root, *args, **kwargs)
process_git.git_bytes = corrupted
"""
    run = project.hook(shim=shim)
    assert run.returncode == exit_code and message in run.stderr, run.stderr
    assert not project.host.calls() and not project.remote()


@pytest.mark.parametrize("remove", ["key", "file"])
def test_ac6_pre_activation_removal_preserves_legacy(project, remove):
    project.change()
    if remove == "key":
        project.cfg.pop("scoped_lane")
        project.write_config()
    else:
        (project.root / CFG).unlink()
    run = project.hook()
    assert run.returncode == 0 and not project.host.calls(), run.stderr
    assert len(_probe(project.tmp)) == (2 if remove == "key" else 1)


def test_ac7_gitlink_refuses_even_ignored_and_removal_selects(project):
    initial = project.head
    project.git("update-index", "--add", "--cacheinfo", f"160000,{initial},outside/deleted-submodule")
    _write(project.root, ".gitmodules",
           '[submodule "old"]\n path = outside/deleted-submodule\n url = /unused\n ignore = all\n')
    project.cfg["stacks"]["app"]["pins"]["outside/deleted-submodule"] = ["tests/deleted.py"]
    project.write_config()
    project.git("add", ".gitmodules", CFG)
    project.git("commit", "-qm", "submodule")
    project.git("push", "-q", "--no-verify", "origin", "HEAD:main")
    _write(project.root, "app/code", "branch edit\n")
    project.git("add", "app/code")
    project.git("commit", "-qm", "change")
    run = project.hook()
    assert run.returncode == 2 and "gitlink" in run.stderr, run.stderr
    assert not project.host.calls()
    project.git("rm", "--cached", "outside/deleted-submodule")
    project.git("commit", "-qm", "remove gitlink")
    run = project.hook()
    assert run.returncode == 0, run.stderr
    project.assert_command(project.head, "tests/deleted.py", "tests/with space.py")


@pytest.mark.parametrize("path", [".process-work/journal/note.md", "elsewhere.txt", None, "app/code"])
def test_ac7_ac12_gates_handoff_once_with_or_without_remote_work(project, path):
    if path:
        project.change(path)
    else:
        project.git("commit", "--allow-empty", "-qm", "empty change")
    sha = project.head
    run = project.hook()
    assert run.returncode == 0, run.stderr
    if path == "app/code":
        project.assert_command(sha, "tests/with space.py")
    else:
        assert not project.host.calls() and "passed on full" not in run.stderr
        assert ("no scoped tests were selected" if path == "elsewhere.txt" else "gates only") in run.stderr
    assert _probe(project.tmp) == ["g"]
    cmd = ["scripts/process/gate_runner.py", "--unless-frame-ran", "--no-cache"]
    env = {"PRE_COMMIT_REMOTE_BRANCH": "refs/heads/feature", "PRE_COMMIT_TO_REF": sha}
    handoff = project.python(cmd, env=env)
    assert handoff.returncode == 0 and "not again" in handoff.stderr, handoff.stderr
    assert not _probe(project.tmp)
    consumed = project.python(cmd, env=env)
    assert consumed.returncode == 0 and _probe(project.tmp) == ["g"], consumed.stderr


@pytest.mark.parametrize("first_exit", [0, 3])
def test_ac8_wrapper_runs_stack_preflight_once(project, first_exit):
    _write(project.root, "scripts/preflight-probe.py",
           "from pathlib import Path\n"
           "p = Path('.git/preflight-count')\n"
           "already = p.exists()\n"
           "p.touch()\n"
           "print('stack preflight')\n"
           f"raise SystemExit(3 if already else {first_exit})\n")
    project.cfg["stacks"]["app"]["preflight"] = ["python3", "scripts/preflight-probe.py"]
    project.integrate()
    project.change()
    run = project.hook()
    assert run.returncode == (75 if first_exit else 0), run.stderr
    assert len(project.commands()) == (0 if first_exit else 1)
    if first_exit:
        assert "preflight of app" in run.stderr and "exited 3" in run.stderr


@pytest.mark.parametrize(("here", "exit_code"), [("1", 0), ("true", 0), ("yes", 0), ("0", 2)])
def test_ac9_here_override_is_explicit(project, here, exit_code):
    project.change()
    run = project.hook(env={"PROCESS_LANE_HERE": here})
    assert run.returncode == exit_code, run.stderr
    assert not project.host.calls()
    if exit_code == 0:
        assert len(_probe(project.tmp)) == 2
    else:
        assert "PROCESS_LANE_HERE" in run.stderr


@pytest.mark.parametrize(("deadline", "exit_code"), [("invalid", 2), ("spent", 75)])
def test_ac9_rejects_bad_deadline_or_spent_run_budget(project, deadline, exit_code):
    project.change()
    env = {"PROCESS_SUITE_DEADLINE": deadline if deadline == "invalid" else str(time.time() - 10)}
    run = project.hook(env=env)
    assert run.returncode == exit_code and "deadline" in run.stderr.lower(), run.stderr
    assert not project.host.calls() and not project.remote()


@pytest.mark.parametrize("key", ["host", "remote_root", "lane_dir", "slots", "resources"])
def test_ac11_branch_queue_changes_refuse_before_transport(project, key):
    project.change()
    ledger = project.root / ".git/process-lanes/remote/full.cleanup.json"
    ledger.parent.mkdir(parents=True)
    debt = json.dumps({"host": project.full["host"], "remote_root": project.full["remote_root"],
                       "owed": ["a" * 12 + "-20261206000000-42"], "time": time.time()}).encode()
    ledger.write_bytes(debt)
    new_values = {"host": "changed", "remote_root": "/different/root", "lane_dir": "/different/dir",
                  "slots": 2, "resources": ["only"]}
    if key == "lane_dir":
        project.cfg[key] = new_values[key]
    else:
        project.full[key] = new_values[key]
    project.write_config()
    project.commit()
    run = project.hook()
    assert run.returncode == 2, run.stderr
    assert ("remove scoped_lane" if key in ("slots", "resources") else "PROCESS_LANE_HERE=1") in run.stderr
    assert not project.host.calls() and not project.remote()
    assert ledger.read_bytes() == debt


LEGACY = """
# Keep the normalized config in the hashes, and bypass dispatch alone.
lane._lane_here = lambda env=None: False if env is None else True
"""


def _stores(project):
    files = ("process-push-ok", "process-certificates", "process-lanes/remote/full.json",
             "merge-suite", "process-flakes.jsonl", "out")
    snapshots = {}
    for rel in files:
        p = project.root / (rel if rel == "out" else f".git/{rel}")
        paths = p.rglob("*") if p.is_dir() else [p]
        snapshots.update({path: path.read_bytes() for path in paths if path.is_file()})
    return snapshots


@pytest.mark.parametrize(("hit", "message"), [
    ("sha", "passed this push before"), ("tree", "gates only"),
    ("reach", "passed before, no tests"), ("push", "push certificate"),
    ("merge", "merge certificate"),
])
def test_ac3_routed_command_bypasses_each_legacy_hit(project, hit, message):
    project.cfg["red_ids"] = [{"lastfailed": "out/lastfailed.json"}]
    project.full["artifacts"] = ["out/coverage.txt"]
    with (project.root / ".gitignore").open("a", encoding="utf-8") as ignore:
        ignore.write("\n/out/\n")
    _write(project.root, "scripts/test-probe.py", PROBE + """
Path("out").mkdir(exist_ok=True)
Path("out/lastfailed.json").write_text('{"host-test": true}')
Path("out/coverage.txt").write_text("host coverage")
Path(".git/merge-suite").mkdir(exist_ok=True)
Path(".git/merge-suite/stages").write_text("host stage")
""")
    project.integrate()
    _write(project.root, "out/lastfailed.json", '{"existing-test": true}')
    _write(project.root, "out/coverage.txt", "existing coverage")
    _write(project.root, ".git/merge-suite/stages", "existing-stage\n")
    _write(project.root, ".git/process-flakes.jsonl", '{"event": "existing"}\n')
    ancestor = project.change()
    if hit == "reach":
        project.change(".process-work/journal/note.md")
    seed = project.python(["-c", DRIVER + f"""
cfg = testing_config.load(root)
cache = root / ".git/process-lanes/remote/full.json"
cache.parent.mkdir(parents=True)
import json
spec = cfg["lanes"]["full"]
cache.write_text(json.dumps({{"host": spec["host"], "remote_root": spec["remote_root"],
                             "profile": lane.profile(spec), "fp": "a" * 64}}))
suffix = lane.evidence_suffix(root)
assert suffix
proved = certificate.evidence_hash(json.dumps(cfg, sort_keys=True) + suffix)
tree = certificate.evidence_tree(root)
head = process_git.git_out(root, "rev-parse", "HEAD")
kind = {hit!r}
if kind in ("push", "merge"):
    evidence = (test_select.push_evidence(cfg, root) if kind == "push"
                else test_select.merge_certificate_evidence(root, cfg))
    ok, detail = certificate.write(root, kind, evidence, before_tree=tree, writer="test")
    assert ok, detail
else:
    key = {{"sha": head, "tree": tree, "reach": {ancestor!r}}}[kind]
    if kind == "reach":
        proved = certificate.evidence_hash(proved + "\\0app/code")
        proof = proved
    else:
        from form_strict import comparison_base
        from gate_modes_core import form_mode

        mode = certificate.evidence_hash(form_mode(root)[0])
        base = comparison_base(root, head) or "none"
        proof = f"{{proved}} modes={{mode}} base={{base}}"
    pre_push._stamp_path(root).write_text(f"{{kind}} {{key}} branch code {{proof}}\\n")
"""])
    assert seed.returncode == 0, seed.stderr
    before = _stores(project)
    host_calls = project.host.calls()
    control = project.hook(shim=LEGACY)
    assert control.returncode == 0 and message in control.stdout + control.stderr, control.stderr + control.stdout
    assert all(probe == "g" for probe in _probe(project.tmp))
    assert project.host.calls() == host_calls
    for extra in _stores(project).keys() - before.keys():
        extra.unlink()
    for path, data in before.items():
        path.write_bytes(data)
    run = project.hook()
    assert run.returncode == 0, run.stderr
    project.assert_command(project.head, "tests/with space.py")
    assert _stores(project) == before


def test_ac3_host_selector_control_hits_certificate_but_direct_command_stays_red(project):
    _write(project.root, "scripts/cert-probe.py", DRIVER + """
assert os.environ["PROCESS_LANE_HERE"] == "1"
assert certificate.lane_suffix(root) == ""
cfg = testing_config.load(root)
tree = certificate.evidence_tree(root)
evidence = test_select.push_evidence(cfg, root)
if sys.argv[1] == "seed":
    ok, detail = certificate.write(root, "push", evidence, before_tree=tree, writer="host setup")
    assert ok, detail
else:
    base = process_git.git_out(root, "rev-parse", "refs/remotes/origin/main")
    tip = process_git.git_out(root, "rev-parse", "HEAD")
    changed = check_review.paths_in_flight(root, tip=tip, base=base, strict=True, no_renames=True)
    hits = []
    rc = test_select.run(root, cfg, changed, "branch", certify=False, tree=tree, hits=hits)
    assert hits == ["push"], hits
    raise SystemExit(rc)
""")
    project.full["setup"] = ["python3", "scripts/cert-probe.py", "seed"]
    project.integrate()
    project.change()
    sha = project.change("red-flag")
    control = project.python(["scripts/process/lane.py", "run", "--lane", "full", "--",
                              "python3", "scripts/cert-probe.py", "legacy"])
    assert control.returncode == 0 and "push certificate" in control.stdout, control.stderr + control.stdout
    assert project.commands() == []
    project.host.log.unlink()
    run = project.push()
    assert run.returncode == 1 and not project.remote(), run.stderr
    project.assert_command(sha, "tests/with space.py")


def _lane_child(code, *, before=""):
    """Run the real lane entry point with instrumentation specific to this child."""
    return f"""
launch = pre_push.run_isolated
def launch_lane(argv, **kwargs):
    if len(argv) > 1 and argv[1].endswith("/lane.py"):
        {before or "pass"}
        argv = [argv[0], "-c", {DRIVER + code!r}, *argv[2:]]
    return launch(argv, **kwargs)
pre_push.run_isolated = launch_lane
"""


def _queued_child(marker):
    return f"""
describe = lane.describe
def queued(*args, **kwargs):
    result = describe(*args, **kwargs)
    Path({str(marker)!r}).touch()
    return result
lane.describe = queued
raise SystemExit(lane.main(sys.argv[1:]))
"""


@contextlib.contextmanager
def _async_hook(project, shim, **env):
    proc = subprocess.Popen([sys.executable, "-c", DRIVER + shim + "\nraise SystemExit(pre_push.main([]))"],
                            cwd=project.root, env=project.host.env(PROBE=str(project.tmp / "probe"), **env),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        proc.stdin.write(project.line())
        proc.stdin.close()
        proc.stdin = None
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=10)


@pytest.mark.parametrize("damage", ["delete", "corrupt"])
def test_ac6_failure_between_hook_and_lane_startup(project, damage):
    project.change()
    cfg = f"(root / {CFG!r})"
    mutation = f"{cfg}.unlink()" if damage == "delete" else f"{cfg}.write_text('{{bad json')"
    run = project.hook(shim=_lane_child("\nraise SystemExit(lane.main(sys.argv[1:]))\n", before=mutation))
    assert run.returncode == 2 and not project.host.calls(), run.stderr
    assert ("remote lane" if damage == "delete" else "testing.local.json") in run.stderr, run.stderr
    assert not project.remote()


@pytest.mark.parametrize("damage", ["delete", "corrupt"])
def test_ac6_failure_after_the_lane_loaded_policy_and_queued(project, damage):
    project.cfg["lanes"]["scoped"]["wait"] = 20
    project.integrate()
    project.change()
    project.git("update-index", "--skip-worktree", CFG)
    marker = project.tmp / "queued"
    with contextlib.ExitStack() as stack:
        # Keep the child alive until after we release the lock, including on assertion failure.
        holder = stack.enter_context(contextlib.ExitStack())
        holder.enter_context(_hold(_lock(project, "local")))
        proc = stack.enter_context(_async_hook(project, _lane_child(_queued_child(marker))))
        _wait_for(marker.exists)
        assert marker.exists()
        path = project.root / CFG
        if damage == "delete":
            path.unlink()
        else:
            path.write_text("{bad json")
        holder.close()
        stdout, stderr = proc.communicate(timeout=45)
    assert proc.returncode == 75 and "testing.local.json" in stderr, stdout + stderr
    assert not project.host.calls() and not project.remote()


def test_ac4_wait_budget_remaining_on_host_after_local_queue(project):
    project.cfg["lanes"]["scoped"]["wait"] = 9
    project.integrate()
    project.change()
    marker = project.tmp / "queued"
    abort = project.tmp / "suite-abort"
    abort.write_bytes(b"existing\n")
    with contextlib.ExitStack() as stack:
        stack.enter_context(_hold(_lock(project, "host")))
        holder = stack.enter_context(contextlib.ExitStack())
        holder.enter_context(_hold(_lock(project, "local")))
        proc = stack.enter_context(_async_hook(project, _lane_child(_queued_child(marker)),
                                               PROCESS_SUITE_ABORT=str(abort)))
        _wait_for(marker.exists)
        assert marker.exists()
        time.sleep(2)
        holder.close()
        stdout, stderr = proc.communicate(timeout=45)
    assert proc.returncode == 75 and "PROCESS_LANE_HERE=1" in stderr, stdout + stderr
    remaining = float(re.search(r"--wait=([\d.]+)", project.host_run())[1])
    assert 0 < remaining < 7.2
    assert not project.commands() and not project.remote()
    assert abort.read_bytes() == b"existing\n"


def test_ac8_red_command_is_never_retried_on_a_narrowed_target(project):
    project.cfg["red_ids"] = [{"stack": "app", "narrow": True, "lane": "full"}]
    project.integrate()
    project.change()
    sha = project.change("red-flag")
    project.host.log.unlink(missing_ok=True)
    for count in (1, 2):
        run = project.push()
        assert run.returncode == 1 and not project.remote(), run.stderr
        assert [command[1:] for command in project.commands()] == [[sha, ["tests/with space.py"]]] * count
    narrow = project.python(["scripts/test-probe.py", "tests/deleted.py"])
    assert narrow.returncode == 0


def test_ac9_run_cutoff_and_report_fetch_reserve(project):
    project.change()
    # Scale the lane's two reserves in the child fixture so a real stalled fetch
    # verifies the earlier inherited deadline without a minutes-long test.
    shim = _lane_child("""
lane.RESERVE_S = 10
lane.FETCH_MARGIN_S = 6
raise SystemExit(lane.main(sys.argv[1:]))
""", before='print("lane launch", __import__("time").time(), flush=True)')
    deadline = time.time() + 21
    run = project.hook(shim=shim, env={"PROCESS_SUITE_DEADLINE": str(deadline),
                                      "FAKESSH_STALL": "tar -czf"})
    ended = time.time()
    assert run.returncode == 75 and "lost at fetch: deadline" in run.stderr, run.stderr
    launched = float(re.search(r"lane launch ([\d.]+)", run.stdout)[1])
    budget = int(re.search(r"--deadline-epoch=\$\(\(t0 \+ (\d+)\)\)", project.host_run())[1])
    assert deadline - 10 - launched - 4 < budget <= deadline - 10 - launched
    assert any("tar -czf" in c["command"] for c in project.host.calls())
    assert deadline - 7 < ended < deadline - 6 + 4
    assert project.commands() and not project.remote() and "passed on full" not in run.stderr


@pytest.mark.parametrize("kind", ["merge", "tag", "delete", "tests-skip"])
def test_ac9_non_scoped_pushes_keep_existing_behavior(project, kind):
    sha = project.change()
    base = project.git("rev-parse", "origin/main").stdout.strip()
    lines = {"merge": project.line(target="main", old=base),
             "tag": f"refs/tags/a {sha} refs/tags/a {'0' * 40}\n",
             "delete": f"(delete) {'0' * 40} refs/heads/feature {sha}\n",
             "tests-skip": project.line()}
    envs = {"merge": {"PROCESS_MERGE_ROUTE": "finish"},
            "tests-skip": {"PROCESS_SKIP": "tests", "PROCESS_SKIP_REASON": "operator"}}
    run = project.hook(lines=lines[kind], env=envs.get(kind))
    assert run.returncode == 0 and not project.host.calls(), run.stderr
    assert _probe(project.tmp) == {"merge": ["g", "m"], "tag": [], "delete": [], "tests-skip": ["g"]}[kind]
