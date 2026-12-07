"""v2.117 #488: a remote test lane over ssh — against a fake host (`fixtures/fakessh.py`):
a local shim for ssh, a bare repo under tmp_path. No real host is ever contacted."""
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "template/scripts/process"
SHIM = ROOT / "tests/fixtures/fakessh.py"
HOST = "fakehost"


def _git(cwd, *args, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=check)


class Rig:
    """One project clone (`proj`) with a remote lane `full`, and its fake host (`vm`)."""

    def __init__(self, tmp_path: Path, lane: dict | None = None, cfg: dict | None = None,
                 host_env: dict | None = None, ignore: str = "out/\n.pytest_cache/\n"):
        self.tmp = tmp_path
        self.proj = tmp_path / "proj"
        self.vm = tmp_path / "vm"
        self.rroot = self.vm / "root"
        self.home = self.vm / "home"
        (self.home / "tmp").mkdir(parents=True)
        (self.home / ".gitconfig").write_text("[user]\n\tname = Lane Host\n\temail = lane@host\n")
        _git(tmp_path, "init", "-q", "--bare", str(self.rroot / "repo.git"))
        dest = self.proj / "scripts/process"
        dest.mkdir(parents=True)
        for p in PROC.glob("*.py"):
            if "{" not in p.name:
                shutil.copy(p, dest / p.name)
        spec = {"wait": 30, "host": HOST, "remote_root": str(self.rroot), **(lane or {})}
        self.cfg = {"lanes": {"scoped": {"wait": 30}, "full": spec}, **(cfg or {})}
        (self.proj / "docs/process").mkdir(parents=True)
        self.write_cfg()
        (self.proj / ".gitignore").write_text(ignore)
        (self.proj / "README.md").write_text("x\n")
        _git(self.proj.parent, "init", "-q", str(self.proj))
        for k, v in (("user.name", "T"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            _git(self.proj, "config", k, v)
        _git(self.proj, "add", "-A")
        _git(self.proj, "commit", "-q", "-m", "init")
        _git(self.proj, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.log = tmp_path / "ssh.log"
        self.local_lanes = tmp_path / "local-lanes"
        self.host_env = host_env or {}

    def write_cfg(self):
        (self.proj / "docs/process/testing.local.json").write_text(json.dumps(self.cfg))

    def commit(self, msg="change"):
        _git(self.proj, "add", "-A")
        _git(self.proj, "commit", "-q", "-m", msg)

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_", "FAKESSH_"))}
        env.update({"PROCESS_LANE_SSH": f"{sys.executable} {SHIM}", "FAKESSH_HOME": str(self.home),
                    "FAKESSH_LOG": str(self.log), "FAKESSH_ENV": json.dumps(self.host_env),
                    "PROCESS_LANE_DIR": str(self.local_lanes), "PYTHONDONTWRITEBYTECODE": "1"})
        env.update(extra)
        return env

    def lane_argv(self, *cmd, sub="run", lane="full", wait=None):
        argv = [sys.executable, str(self.proj / "scripts/process/lane.py"), sub, "--lane", lane]
        if wait is not None:
            argv += ["--wait", str(wait)]
        return argv + (["--", *cmd] if sub == "run" else [])

    def run(self, *cmd, wait=None, cwd=None, timeout_s=120, **extra):
        try:
            return subprocess.run(self.lane_argv(*cmd, wait=wait), cwd=cwd or self.proj, env=self.env(**extra),
                                  capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            raise AssertionError(f"lane.py run hung past {timeout_s} s") from exc

    def doctor(self, **extra):
        return subprocess.run(self.lane_argv(sub="doctor"), cwd=self.proj, env=self.env(**extra),
                              capture_output=True, text=True, timeout=120)

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(ln) for ln in self.log.read_text().splitlines()]

    def runs_left(self):
        runs = self.rroot / "runs"
        return sorted(p.name for p in runs.iterdir()) if runs.exists() else []

    def lane_refs(self):
        return _git(self.rroot / "repo.git", "for-each-ref", "refs/lane").stdout.split("\n")[:-1]

    def cache(self):
        p = self.proj / ".git/process-lanes/remote/full.json"
        return json.loads(p.read_text()) if p.exists() else None


def _py(code: str) -> list[str]:
    return ["python3", "-c", code]


def _lane_mod(name="lane_remote_t"):
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location(name, PROC / "lane.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PROC))
    return mod


def _summary(stderr: str) -> list[str]:
    return [ln for ln in stderr.splitlines() if ln.startswith("lane: remote ")]


# ------------------------------------------------------------------ the run itself (T2, T3)

def test_green_fake_run_counts_as_measured(tmp_path):
    """R2 #5 (75): the wrapper's control files live outside the run clone — a green run
    is measured, exit 0, with the summary line A parses, and the cache written."""
    rig = Rig(tmp_path)
    r = rig.run(*_py("print('hello from the host')"))
    assert r.returncode == 0, r.stderr
    assert "hello from the host" in r.stdout
    lines = _summary(r.stderr)
    assert len(lines) == 1, r.stderr
    words = lines[0].split()
    assert words[2] == HOST and words[3] == "lane=full" and words[4].startswith("fp=")
    assert words[5].startswith("id=") and words[6] == "busy_window=0"
    cache = rig.cache()
    assert cache["host"] == HOST and cache["fp"] == words[4].removeprefix("fp=")


def test_remote_run_passes_the_exit_code(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run(*_py("import sys; print('red'); sys.exit(3)"))
    assert r.returncode == 3, r.stderr
    assert "red" in r.stdout and len(_summary(r.stderr)) == 1


def test_remote_run_ran_on_the_host_not_here(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run(*_py("import os; print('HOME=' + os.environ['HOME']); print('HERE=' + os.environ.get("
                     "'PROCESS_LANE_HERE', ''))"))
    assert r.returncode == 0, r.stderr
    assert f"HOME={rig.home}" in r.stdout and "HERE=1" in r.stdout  # the recursion guard


def test_remote_run_pushes_exact_head_and_own_base(tmp_path):
    rig = Rig(tmp_path)
    head = _git(rig.proj, "rev-parse", "HEAD").stdout.strip()
    r = rig.run("sh", "-c", "git rev-parse HEAD; git rev-parse origin/main")
    assert r.returncode == 0, r.stderr
    out = r.stdout.split()
    assert out[0] == head and out[1] == head


def test_concurrent_callers_see_their_own_base(tmp_path):
    """R-A3/C6: each run has its own clone and base ref — a second caller's push never
    moves the base a running command sees."""
    rig = Rig(tmp_path, lane={"host_paths": [str(tmp_path)]}) # v2.118 T5: a path outside the checkout needs `host_paths`
    first = _git(rig.proj, "rev-parse", "HEAD").stdout.strip()
    (rig.proj / "b.txt").write_text("b\n")
    rig.commit()
    second = _git(rig.proj, "rev-parse", "HEAD").stdout.strip()
    _git(rig.proj, "update-ref", "refs/remotes/origin/main", first)
    gate = tmp_path / "gate"
    slow = rig.lane_argv("sh", "-c", f"while [ ! -e {gate} ]; do sleep 0.1; done; git rev-parse origin/main")
    a = subprocess.Popen(slow, cwd=rig.proj, env=rig.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True)
    try:
        deadline = time.time() + 30
        while time.time() < deadline and not any((rig.rroot / "runs").glob("*/README.md")):
            time.sleep(0.1)
        _git(rig.proj, "update-ref", "refs/remotes/origin/main", second)
        # the second caller pushes its base while the first runs; the host's lock makes it wait
        b = subprocess.Popen(rig.lane_argv("sh", "-c", "git rev-parse origin/main"), cwd=rig.proj,
                             env=rig.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(2)
        gate.write_text("go")
        out_a, err_a = a.communicate(timeout=60)
        out_b, err_b = b.communicate(timeout=60)
    finally:
        a.kill()
    assert a.returncode == 0 and out_a.split()[-1] == first, err_a
    assert b.returncode == 0 and out_b.split()[-1] == second, err_b


def test_remote_run_refuses_dirty_worktree(tmp_path):
    rig = Rig(tmp_path)
    (rig.proj / "README.md").write_text("changed\n")
    abort = tmp_path / "abort"
    abort.write_text("")
    r = rig.run(*_py("print('ran')"), PROCESS_SUITE_ABORT=str(abort))
    assert r.returncode == 75 and "ran" not in r.stdout
    assert "refused: worktree dirty (README.md)" in r.stderr
    line = abort.read_text()
    assert line.startswith("lane-busy full dir=") and "remote fakehost refused" in line
    assert rig.lane_refs() == [] and not rig.calls()  # nothing pushed, no ssh at all


def test_remote_run_cleans_clone_and_refs(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run(*_py("print(1)")).returncode == 0
    assert rig.runs_left() == [] and rig.lane_refs() == []


def test_remote_runs_share_one_vm_queue(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run(*_py("print(1)")).returncode == 0
    assert (rig.rroot / "lanes/test-lane-full.lock").exists()


def test_remote_run_uses_relative_cwd_and_env_allowlist(tmp_path):
    rig = Rig(tmp_path, lane={"env": ["LANE_SENT"]})
    (rig.proj / "sub").mkdir()
    (rig.proj / "sub/keep.txt").write_text("k\n")
    rig.commit()
    r = rig.run(*_py("import os; print(os.getcwd()); print(os.environ.get('LANE_SENT'), "
                     "os.environ.get('LANE_KEPT'))"), cwd=rig.proj / "sub", LANE_SENT="yes", LANE_KEPT="no")
    assert r.returncode == 0, r.stderr
    cwd, values = r.stdout.splitlines()[-2:]
    assert cwd.endswith("/sub") and cwd.startswith(str(rig.rroot / "runs"))
    assert values == "yes None"


def test_held_pass_through_still_goes_remote(tmp_path):
    rig = Rig(tmp_path)
    mark = json.dumps([f"{rig.local_lanes.resolve()}\nfull"])
    rig.local_lanes.mkdir()
    r = rig.run(*_py("import os; print(os.environ['HOME'])"), PROCESS_LANE_HELD=mark)
    assert r.returncode == 0 and str(rig.home) in r.stdout, r.stderr


@pytest.mark.parametrize("here", ["1", "true", "yes"])
def test_lane_here_ignores_host(tmp_path, here):
    """The recursion guard and the explicit local override."""
    rig = Rig(tmp_path)
    r = rig.run(*_py("import os; print(os.environ['HOME'])"), PROCESS_LANE_HERE=here)
    assert r.returncode == 0 and str(rig.home) not in r.stdout and not rig.calls()


def test_lane_here_zero_is_refused_before_running_any_command(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    r = rig.run("echo", "command-ran", PROCESS_LANE_HERE="0")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "PROCESS_LANE_HERE" in r.stderr and "1, true, yes" in r.stderr
    assert "command-ran" not in r.stdout and not rig.calls()

    monkeypatch.setenv("PROCESS_LANE_HERE", "0")
    assert _lane_mod().evidence_suffix(rig.proj) is None


@pytest.mark.parametrize("form", ["flag", "bare", "resolved"])
def test_absolute_report_path_refused(tmp_path, form):
    """CR1 Neon 9: `--flag=<abs>` alone, a bare `<abs>`, and the resolved checkout path."""
    rig = Rig(tmp_path)
    link = tmp_path / "via-link"
    link.symlink_to(rig.proj)
    arg = {"flag": f"--junitxml={rig.proj}/out/j.xml", "bare": str(rig.proj / "out/j.xml"),
           "resolved": f"--junitxml={rig.proj.resolve()}/out/j.xml"}[form]
    r = rig.run("pytest", arg, cwd=link if form == "resolved" else None)
    assert r.returncode == 2 and "local absolute path" in r.stderr and not rig.calls()


def test_command_moving_head_is_not_measured(tmp_path):
    """C2: a command that leaves a clean checkout at another commit certifies nothing."""
    rig = Rig(tmp_path)
    r = rig.run("sh", "-c", "git commit -q --allow-empty -m moved")
    assert r.returncode == 75 and "not measured: after the run: HEAD is" in r.stderr, r.stderr
    assert rig.cache() is None


def test_remote_dirty_after_is_not_measured(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run(*_py("open('stray.txt','w').write('x')"))
    assert r.returncode == 75 and "the checkout is dirty (stray.txt)" in r.stderr


def test_dirty_after_with_show_untracked_no_is_not_measured(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run("sh", "-c", "git config status.showUntrackedFiles no; echo x > stray.txt")
    assert r.returncode == 75 and "stray.txt" in r.stderr


def test_tools_change_during_run_is_not_measured(tmp_path):
    rig = Rig(tmp_path, lane={"tools": [f"cat {tmp_path}/toolver"], "host_paths": [str(tmp_path)]})
    (tmp_path / "toolver").write_text("1\n")
    r = rig.run("sh", "-c", f"echo 2 > {tmp_path}/toolver")
    assert r.returncode == 75 and "tools changed during the run" in r.stderr


# ------------------------------------------------------------------ the host (T4)

def test_remote_env_makeflags_noop_refused(tmp_path):
    """R-A1/#265: a `make -n` in the run's environment runs nothing. v2.118: the login's
    environment no longer reaches the run (#497); the lane's `host_env` cannot name it (a
    reserved name: a config error before anything is pushed)."""
    rig = Rig(tmp_path, lane={"host_env": {"MAKEFLAGS": "n"}})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 2 and "ran" not in r.stdout and "MAKEFLAGS" in r.stderr, r.stderr
    assert not rig.calls()
    login = Rig(tmp_path / "login", host_env={"MAKEFLAGS": "n"}).run(*_py("print('ran')"))
    assert login.returncode == 0 and "ran" in login.stdout, login.stderr


def test_remote_certificate_env_var_in_the_login_is_dropped(tmp_path):
    """v2.118 (#497): a certificate variable of the host's login never reaches the run;
    one set by the lane's `host_env` is refused (`test_host_env_certificate_env_name_is_env_75`)."""
    rig = Rig(tmp_path, cfg={"certificate_env": ["PYTEST_ADDOPTS"]},
              host_env={"PYTEST_ADDOPTS": "--deselect x"})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 0 and "ran" in r.stdout, r.stderr


def test_excluded_config_is_refused(tmp_path):
    """CR1 refute 1 (supersedes R2 #4): an untracked, excluded `testing.local.json` is not in
    the pushed tree — every reader on the host would see no configuration and select
    nothing. Refused before anything is pushed."""
    rig = Rig(tmp_path)
    _git(rig.proj, "rm", "-q", "--cached", "docs/process/testing.local.json")
    (rig.proj / ".git/info/exclude").write_text("docs/process/testing.local.json\n")
    rig.commit("untrack")
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "ran" not in r.stdout, r.stderr
    assert "refused: docs/process/testing.local.json is not committed" in r.stderr, r.stderr
    assert not rig.calls()
    d = rig.doctor()  # doctor says so before the first run
    assert d.returncode == 1 and "✗ docs/process/testing.local.json is HEAD's — " in d.stdout, d.stdout


def test_unreadable_config_fails_closed(tmp_path):
    """CR1 Neon 6: a configuration that cannot be read refuses — never an empty policy."""
    if os.geteuid() == 0:
        pytest.skip("root reads anything")
    mod = _lane_mod()
    rig = Rig(tmp_path)
    path = rig.proj / "docs/process/testing.local.json"
    os.chmod(path, 0)
    try:
        data, problem = mod._config_state(rig.proj)
    finally:
        os.chmod(path, 0o644)
    assert data is None and problem.startswith("cannot read docs/process/testing.local.json")
    assert mod._config_state(rig.proj) == (path.read_bytes(), None)


def test_untracked_config_false_green_refused(tmp_path):
    """CR1 refute 1, the reviewer's repro: `test_select` on the host would find no
    configuration and exit 0 where the local run is red."""
    cfg = {"stacks": {"py": {"paths": ["**"], "runner": ["sh", "-c", "exit 1", "x", "{paths}"],
                             "full": ["sh", "-c", "exit 1"]}}}
    rig = Rig(tmp_path, cfg=cfg, ignore="out/\n.pytest_cache/\ndocs/process/testing.local.json\n")
    assert _git(rig.proj, "ls-files", "docs/process/testing.local.json").stdout == ""
    r = rig.run("python3", "scripts/process/test_select.py", "run", "--class", "merge")
    assert r.returncode == 75, r.stderr


def test_skip_worktree_config_change_is_refused(tmp_path):
    """CR1 refute 1: a tracked configuration changed under skip-worktree — status is
    clean, but the host would read another policy than this checkout."""
    rig = Rig(tmp_path)
    _git(rig.proj, "update-index", "--skip-worktree", "docs/process/testing.local.json")
    rig.cfg["lanes"]["full"]["wait"] = 31
    rig.write_cfg()
    assert _git(rig.proj, "status", "--porcelain").stdout == ""
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "refused: docs/process/testing.local.json differs from HEAD" in r.stderr, \
        r.stderr
    assert not rig.calls()


def test_remote_runs_project_preflight_on_host(tmp_path):
    """R-A2: the project's preflight runs in the host's run clone (here it fails there only)."""
    rig = Rig(tmp_path, cfg={"preflight": ["sh", "-c", 'test "$HOME" != "' + str(tmp_path / "vm/home") + '"']})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "ran" not in r.stdout
    assert "env: preflight sh -c" in r.stderr and "exited 1" in r.stderr, r.stderr


def test_require_failure_runs_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"require": ["command -v no-such-tool-here"]})
    abort = tmp_path / "abort"
    abort.write_text("")
    r = rig.run(*_py("print('ran')"), PROCESS_SUITE_ABORT=str(abort))
    assert r.returncode == 75 and "ran" not in r.stdout
    assert "env: require `command -v no-such-tool-here` exited" in abort.read_text()


def test_generic_identity_check(tmp_path):
    rig = Rig(tmp_path)
    (rig.home / ".gitconfig").unlink()
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "env: git identity failed" in r.stderr


def test_match_local_mismatch_runs_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"match_local": ['echo "$HOME"']})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "match_local `echo \"$HOME\"`" in r.stderr


def test_match_local_equal_runs(tmp_path):
    rig = Rig(tmp_path, lane={"match_local": ["echo same"]})
    assert rig.run(*_py("print('ran')")).returncode == 0


def test_setup_runs_in_run_clone(tmp_path):
    rig = Rig(tmp_path, lane={"setup": ["sh", "-c", "echo ready > .venv-ready"]}, ignore="out/\n.venv-ready\n")
    r = rig.run("cat", ".venv-ready")
    assert r.returncode == 0 and "ready" in r.stdout, r.stderr


# ------------------------------------------------------------------ deadline, cancel, abort (T5)

def _hold_host_lock(rig, seconds=60, *, lane="full"):
    """A process on the "host" holding the lane lock."""
    (rig.rroot / "lanes").mkdir(parents=True, exist_ok=True)
    env = {**rig.env(), "PROCESS_LANE_DIR": str(rig.rroot / "lanes"), "PROCESS_LANE_HERE": "1"}
    proc = subprocess.Popen([sys.executable, str(PROC / "lane.py"), "run", "--lane", lane, "--label",
                             "host holder", "--", "sleep", str(seconds)], cwd=rig.proj, env=env)
    for _ in range(200):
        if (rig.rroot / f"lanes/test-lane-{lane}.status").exists():
            return proc
        time.sleep(0.05)
    proc.kill()
    raise AssertionError("no holder")


def test_remote_busy_gives_up_locally(tmp_path):
    rig = Rig(tmp_path)
    holder = _hold_host_lock(rig)
    abort = tmp_path / "abort"
    abort.write_text("")
    try:
        # budget enough for the push under load (CR1 Neon 7: a push past it is busy here)
        r = rig.run(*_py("print('ran')"), wait=4, PROCESS_SUITE_ABORT=str(abort))
    finally:
        holder.kill()
        holder.wait()
    assert r.returncode == 75 and "ran" not in r.stdout
    line = abort.read_text()
    assert line.startswith(f"lane-busy full dir={rig.local_lanes.resolve()} remote fakehost held by pid"), line
    assert "host holder" in line


def _hold_local_lock(rig, seconds, *, lane="full"):
    """A local holder of the lane (this machine's queue), for `seconds`."""
    env = {**rig.env(), "PROCESS_LANE_HERE": "1"}
    proc = subprocess.Popen([sys.executable, str(PROC / "lane.py"), "run", "--lane", lane, "--label",
                             "local holder", "--", "sleep", str(seconds)], cwd=rig.proj, env=env)
    for _ in range(200):
        if (rig.local_lanes / f"test-lane-{lane}.status").exists():
            return proc
        time.sleep(0.05)
    proc.kill()
    raise AssertionError("no local holder")


def test_local_wait_consumes_vm_budget(tmp_path):
    """One deadline: the budget left after the local wait is what the host waits
    (CR1 Neon 11: a real local holder, so the subtraction is what is tested)."""
    rig = Rig(tmp_path)
    holder = _hold_host_lock(rig)
    local = _hold_local_lock(rig, 2.0)
    try:
        # a budget well above the local wait: under host load the push must still
        # fit, else no remote call is made and nothing is measured (v2.118 suite flake)
        r = rig.run(*_py("print('ran')"), wait=10)
    finally:
        local.wait()
        holder.kill()
        holder.wait()
    assert r.returncode == 75, r.stderr
    script = [c["command"] for c in rig.calls() if "--remote-dir" in c["command"]][0]
    waited = float(script.split("--wait")[1].split()[0].lstrip("="))
    assert waited < 8.2, waited  # at least the 2 s local wait came off the 10 s budget


def test_deadline_spent_locally_runs_nothing_remote(tmp_path):
    """CR1 Neon 7: the local wait used the whole budget — 75 before anything is pushed."""
    rig = Rig(tmp_path)
    local = _hold_local_lock(rig, 2.5)
    try:
        r = rig.run(*_py("print('ran')"), wait=1)
    finally:
        local.wait()
    assert r.returncode == 75 and "ran" not in r.stdout, r.stderr
    assert not [c for c in rig.calls() if "--remote-dir" in c["command"]]


def test_slow_push_is_capped_by_the_deadline(tmp_path):
    """CR1 Neon 7: the push's timeout is the remaining budget, not a fixed 300 s."""
    rig = Rig(tmp_path)
    started = time.monotonic()
    r = rig.run(*_py("print('ran')"), wait=1.5, FAKESSH_PUSH_DELAY="20")
    took = time.monotonic() - started
    assert r.returncode == 75 and "lost at push" in r.stderr, r.stderr
    assert took < 12, took
    assert not [c for c in rig.calls() if "--remote-dir" in c["command"]]


def test_dropped_connection_aborts(tmp_path):
    """#488: a dropped connection fails — 75 and an abort line, never green, never red.
    The train counts it for its own lane directory and not for a foreign one (#448)."""
    rig = Rig(tmp_path)
    abort = tmp_path / "abort"
    abort.write_text("")
    r = rig.run("sh", "-c", "echo started; sleep 30; echo done", FAKESSH_DROP="started",
                PROCESS_SUITE_ABORT=str(abort))
    assert r.returncode == 75 and "done" not in r.stdout
    line = abort.read_text().strip()
    assert "remote fakehost lost at run" in line, line
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location("train_drop_t", PROC / "train.py")
        train = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(train)
    finally:
        sys.path.remove(str(PROC))
    assert train._abort_lines(abort, rig.local_lanes.resolve()) == (line,)
    assert train._abort_lines(abort, (tmp_path / "foreign").resolve()) == ()


def _host_lock_free(rig):
    mod = _lane_mod()
    return mod.peek(rig.rroot / "lanes/test-lane-full.lock")


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_local_signal_frees_remote_lock(tmp_path, sig):
    rig = Rig(tmp_path)
    proc = subprocess.Popen(rig.lane_argv("sh", "-c", "echo started; sleep 60"), cwd=rig.proj, env=rig.env(),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        assert proc.stdout.readline().strip() == "started"
        assert _host_lock_free(rig) is False
        proc.send_signal(sig)
        proc.wait(timeout=30)
        for _ in range(100):
            if _host_lock_free(rig):
                break
            time.sleep(0.1)
        assert _host_lock_free(rig) is True
    finally:
        proc.kill()


def test_disconnect_while_queued_never_runs(tmp_path):
    rig = Rig(tmp_path)
    holder = _hold_host_lock(rig)
    marker = tmp_path / "ran"
    try:
        proc = subprocess.Popen(rig.lane_argv("touch", str(marker)), cwd=rig.proj, env=rig.env(),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)
        proc.kill()
        proc.wait()
    finally:
        holder.kill()
        holder.wait()
    time.sleep(3)
    assert not marker.exists()


def test_prune_spares_live_run(tmp_path):
    mod = _lane_mod()
    runs = tmp_path / "root/runs"
    (tmp_path / "root").mkdir()
    _git(tmp_path, "init", "-q", "--bare", str(tmp_path / "root/repo.git"))
    old, live = runs / "old.lane", runs / "live.lane"
    for d in (old, live, runs / "old", runs / "live"):
        d.mkdir(parents=True)
    (old / "alive").write_text("")
    (live / "alive").write_text("")
    import fcntl
    held = open(live / "alive", "a+")
    fcntl.flock(held.fileno(), fcntl.LOCK_EX)
    past = time.time() - 2 * 24 * 3600
    for d in (old, live):
        os.utime(d, (past, past))
    try:
        mod._prune(runs, "own")
    finally:
        held.close()
    assert not old.exists() and not (runs / "old").exists()
    assert live.exists() and (runs / "live").exists()


# ------------------------------------------------------------------ artifacts (T6)

def test_artifacts_and_stages_copied_back(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    cmd = ("import os, subprocess; os.makedirs('out', exist_ok=True); open('out/cov.xml','w').write('cov');"
           "g = subprocess.check_output(['git','rev-parse','--absolute-git-dir'], text=True).strip();"
           "m = os.path.join(g, 'merge-suite'); os.makedirs(m, exist_ok=True);"
           "open(os.path.join(m, 'stages'),'w').write('unit\\nlint\\n');"
           "open(os.path.join(m, 'unit.time'),'w').write('12')")  # v2.118 T5: no '/…' literal
    r = rig.run(*_py(cmd))
    assert r.returncode == 0, r.stderr
    assert (rig.proj / "out/cov.xml").read_text() == "cov"
    assert (rig.proj / ".git/merge-suite/stages").read_text().split() == ["unit", "lint"]
    assert (rig.proj / ".git/merge-suite/unit.time").read_text() == "12"
    assert time.time() - (rig.proj / "out/cov.xml").stat().st_mtime < 60
    assert _git(rig.proj, "status", "--porcelain").stdout == ""


def test_artifact_to_tracked_destination_installs_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["README.md", "out"]})
    r = rig.run("sh", "-c", "mkdir -p out; echo cov > out/cov.xml; git update-index --assume-unchanged "
                "README.md; echo host > README.md")
    assert r.returncode == 75 and "README.md would land on a tracked path" in r.stderr, r.stderr
    assert (rig.proj / "README.md").read_text() == "x\n" and not (rig.proj / "out").exists()


def test_invalid_member_installs_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out", "notignored.txt"]})
    r = rig.run("sh", "-c", "mkdir -p out; echo a > out/a.xml; echo b > notignored.txt; git update-index "
                "--add notignored.txt 2>/dev/null; git rm -q --cached notignored.txt; echo notignored.txt "
                ">> .git/info/exclude")
    assert r.returncode == 75 and "notignored.txt would land on a not ignored path" in r.stderr, r.stderr
    assert not (rig.proj / "out").exists()


_UNION = ("import sys; sys.path.insert(0, sys.argv[1]); import importlib.util, pathlib\n"
          "spec = importlib.util.spec_from_file_location('l', sys.argv[1] + '/lane.py')\n"
          "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
          "root, got = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])\n"
          "for i in range(20):\n"
          "    g = got / str(i); (g / 'gitdir/merge-suite').mkdir(parents=True)\n"
          "    (g / 'gitdir/merge-suite/stages').write_text(sys.argv[4] + str(i) + '\\n')\n"
          "    assert m._install(root, {}, None, g) is None\n")


def test_parallel_stage_invocations_union(tmp_path):
    """Two invocations in one attempt, at the same time (CR1 Neon 11): every stage
    either wrote survives — the union is taken under the lock."""
    rig = Rig(tmp_path)
    procs = [subprocess.Popen([sys.executable, "-c", _UNION, str(PROC), str(rig.proj), str(tmp_path / f"g-{s}"),
                               s], cwd=rig.proj) for s in ("unit", "e2e")]
    assert [p.wait(timeout=60) for p in procs] == [0, 0]
    got = set((rig.proj / ".git/merge-suite/stages").read_text().split())
    assert got == {f"{s}{i}" for s in ("unit", "e2e") for i in range(20)}


def test_stale_red_ids_not_copied(tmp_path):
    """A `lastfailed` the host did not write in this run is not brought back."""
    rig = Rig(tmp_path, cfg={"red_ids": [{"lastfailed": ".pytest_cache/v/cache/lastfailed"}]})
    first = rig.run("sh", "-c", "mkdir -p .pytest_cache/v/cache; echo '{}' > .pytest_cache/v/cache/lastfailed")
    assert first.returncode == 0, first.stderr
    assert (rig.proj / ".pytest_cache/v/cache/lastfailed").exists()
    (rig.proj / ".pytest_cache/v/cache/lastfailed").unlink()
    second = rig.run("true")  # a fresh clone writes nothing
    assert second.returncode == 0
    assert not (rig.proj / ".pytest_cache/v/cache/lastfailed").exists()


# ------------------------------------------------------------------ busy window (T7)

def test_busy_window_warns_and_prints_summary(tmp_path):
    rig = Rig(tmp_path, lane={"busy_window": {"from": "02:30", "to": "05:00"}},
              host_env={"PROCESS_LANE_CLOCK": "03:00"})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 0 and "ran" in r.stdout
    assert "busy window (02:30–05:00) — slower, not wrong" in r.stderr
    assert _summary(r.stderr)[0].endswith("busy_window=1")


def test_busy_window_defer_is_lane_busy(tmp_path):
    rig = Rig(tmp_path, lane={"busy_window": {"from": "02:30", "to": "05:00", "policy": "defer"}},
              host_env={"PROCESS_LANE_CLOCK": "03:00"})
    abort = tmp_path / "abort"
    abort.write_text("")
    r = rig.run(*_py("print('ran')"), PROCESS_SUITE_ABORT=str(abort))
    assert r.returncode == 75 and "ran" not in r.stdout
    assert "remote fakehost busy window until 05:00" in abort.read_text()


def test_busy_window_across_midnight():
    mod = _lane_mod()
    spec = {"busy_window": {"from": "23:00", "to": "01:00", "policy": "warn"}}
    assert mod.in_busy_window(spec, "23:30") and mod.in_busy_window(spec, "00:59")
    assert not mod.in_busy_window(spec, "01:00") and not mod.in_busy_window(spec, "22:59")


# ------------------------------------------------------------------ doctor (T8)

def test_doctor_on_fresh_empty_bare_repo_passes(tmp_path):
    rig = Rig(tmp_path, cfg={"preflight": ["./scripts/check-host.sh"]})
    r = rig.doctor()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "✓ bare repo" in r.stdout and "checked at the first run" in r.stdout
    assert rig.cache() is not None


def test_doctor_reports_each_failing_check(tmp_path):
    rig = Rig(tmp_path, lane={"require": ["false"], "match_local": ['echo "$HOME"'], "artifacts": ["kept.txt"]})
    shutil.rmtree(rig.rroot / "repo.git")
    (rig.home / ".gitconfig").unlink()
    r = rig.doctor()
    assert r.returncode == 1
    for text in ("✗ bare repo", "git init --bare", "✗ git identity", "✗ require `false`",
                 "✗ match_local", "✗ artifact kept.txt"):
        assert text in r.stdout, (text, r.stdout)
    assert rig.cache() is None


def test_doctor_does_not_mutate_host(tmp_path):
    rig = Rig(tmp_path)
    lanes = rig.rroot / "lanes"
    lanes.mkdir(parents=True)
    (lanes / "test-lane-full.status").write_text("{\"pid\": 1}")  # stale, lock file missing

    def snapshot():
        return sorted((str(p.relative_to(rig.vm)), p.stat().st_mtime_ns) for p in rig.vm.rglob("*")
                      if "tmp" not in p.parts)

    before = snapshot()
    r = rig.doctor()
    assert r.returncode == 0, r.stdout
    assert "host lock of full: free" in r.stdout
    assert snapshot() == before


def test_doctor_flags_retry_not_on_lane(tmp_path):
    rig = Rig(tmp_path)
    rig.cfg["merge_suite"] = "make test-merge"
    rig.write_cfg()
    r = rig.doctor()
    # v2.118 (#497): inverted — per-stage routing is the way; only a whole-suite wrap warns
    assert "merge_suite does not mention" not in r.stdout and "wraps `lane.py run`" not in r.stdout
    assert "hint: PROCESS_TEST_WORKERS is not in `env`" in r.stdout


def test_doctor_local_lane_says_local(tmp_path):
    rig = Rig(tmp_path)
    r = subprocess.run(rig.lane_argv(sub="doctor", lane="scoped"), cwd=rig.proj, env=rig.env(),
                       capture_output=True, text=True)
    assert r.returncode == 0 and "local lane" in r.stdout and not rig.calls()


# ------------------------------------------------------------------ reuse keys (T9), status (T10)

def test_evidence_suffix_follows_the_cache(tmp_path):
    mod = _lane_mod()
    rig = Rig(tmp_path)
    assert mod.evidence_suffix(rig.proj) is None  # remote lane, no fingerprint yet
    assert rig.run("true").returncode == 0
    fp = rig.cache()["fp"]
    assert mod.evidence_suffix(rig.proj) == f"\nlanes=full@{HOST}:{fp}"
    for key, value in (("host", "otherhost"), ("remote_root", "/srv/other")):
        saved = rig.cfg["lanes"]["full"][key]
        rig.cfg["lanes"]["full"][key] = value  # CR1 Neon 11: another host or root misses too
        rig.write_cfg()
        assert mod.evidence_suffix(rig.proj) is None, key
        rig.cfg["lanes"]["full"][key] = saved
    rig.cfg["lanes"]["full"]["require"] = ["true"]  # another profile: the cache is not this lane's
    rig.write_cfg()
    assert mod.evidence_suffix(rig.proj) is None


def test_reader_misses_after_cache_refresh(tmp_path):
    mod = _lane_mod()
    rig = Rig(tmp_path, lane={"tools": [f"cat {tmp_path}/toolver"]})
    (tmp_path / "toolver").write_text("1\n")
    assert rig.run("true").returncode == 0
    first = mod.evidence_suffix(rig.proj)
    (tmp_path / "toolver").write_text("2\n")
    assert rig.doctor().returncode == 0  # the refresh after re-provisioning
    assert mod.evidence_suffix(rig.proj) not in (None, first)


def test_here_override_keys_as_local(tmp_path, monkeypatch):
    mod = _lane_mod()
    rig = Rig(tmp_path)
    monkeypatch.setenv("PROCESS_LANE_HERE", "1")
    assert mod.evidence_suffix(rig.proj) == ""


def test_no_remote_lane_suffix_is_empty(tmp_path):
    mod = _lane_mod()
    rig = Rig(tmp_path)
    del rig.cfg["lanes"]["full"]["host"], rig.cfg["lanes"]["full"]["remote_root"]
    rig.write_cfg()
    assert mod.evidence_suffix(rig.proj) == ""


def test_lane_suffix_parity_under_here_values(tmp_path, monkeypatch):
    """v2.121 G3 + A1: an invalid PROCESS_LANE_HERE certifies nothing in BOTH readers,
    with or without a remote lane; a valid one is "" in both."""
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location("certificate_parity_h", PROC / "certificate.py")
        cert = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cert)
    finally:
        sys.path.remove(str(PROC))
    mod = _lane_mod()
    plain = tmp_path / "plain"
    plain.mkdir()
    subprocess.run(["git", "init", "-q", str(plain)], check=True)
    rig = Rig(tmp_path / "rig")
    assert rig.run("true").returncode == 0
    for root in (plain, rig.proj):
        for value, want in (("0", None), ("false", None), ("1", ""), ("yes", "")):
            monkeypatch.setenv("PROCESS_LANE_HERE", value)
            assert cert.lane_suffix(root) == mod.evidence_suffix(root) == want, (root, value)


def test_lane_suffix_parity_with_certificate(tmp_path):
    """Plan A1: `certificate.lane_suffix` and `lane.evidence_suffix` name the same string."""
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location("certificate_parity_t", PROC / "certificate.py")
        cert = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cert)
    finally:
        sys.path.remove(str(PROC))
    if not hasattr(cert, "lane_suffix"):
        pytest.skip("certificate.lane_suffix is plan A's (A1) — merged before E; checked at the merge")
    mod = _lane_mod()
    rig = Rig(tmp_path)
    assert rig.run("true").returncode == 0
    assert cert.lane_suffix(rig.proj) == mod.evidence_suffix(rig.proj)


def test_status_of_remote_lane_runs_no_ssh(tmp_path):
    rig = Rig(tmp_path)
    r = subprocess.run([sys.executable, str(rig.proj / "scripts/process/lane.py"), "status"], cwd=rig.proj,
                       env=rig.env(), capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.splitlines() == ["scoped: free", "full: free"]
    assert not rig.calls()


# ------------------------------------------------------------------ remote heals (lead decision, A7)

FLAKY = ("import json, os, sys\n"
         "ids = sys.argv[1:]\n"
         "os.makedirs('out', exist_ok=True)\n"
         "red = [] if ids else ['tests/test_x.py::test_flaky[a b]']\n"
         "open('out/junit.xml', 'w').write(json.dumps({'ran': ids or 'all', 'red': red}))\n"
         "os.makedirs('.pytest_cache/v/cache', exist_ok=True)\n"
         "open('.pytest_cache/v/cache/lastfailed', 'w').write(json.dumps({i: True for i in red}))\n"
         "sys.exit(1 if red else 0)\n")


def _heal_rig(tmp_path, tools=None):
    lane = {"artifacts": ["out"], **({"tools": tools} if tools else {})}
    rig = Rig(tmp_path, lane=lane, cfg={"red_ids": [{"lastfailed": ".pytest_cache/v/cache/lastfailed",
                                                     "stage": "unit"}]})
    (rig.proj / "flaky.py").write_text(FLAKY)
    rig.commit("flaky")
    return rig


def test_remote_heal_round_trip(tmp_path):
    """Lead decision (#490 on remote lanes): the first remote run fails one ID; A's re-run
    goes through the same lane with the IDs, unchanged, and passes. Both reports come home
    as validated, fresh artifacts, and both summary lines carry the same lane and `fp`."""
    rig = _heal_rig(tmp_path)
    first = rig.run("python3", "flaky.py")
    assert first.returncode == 1, first.stderr
    lastfailed = json.loads((rig.proj / ".pytest_cache/v/cache/lastfailed").read_text())
    assert list(lastfailed) == ["tests/test_x.py::test_flaky[a b]"]
    assert json.loads((rig.proj / "out/junit.xml").read_text())["red"] == list(lastfailed)
    rerun = rig.run("python3", "flaky.py", *lastfailed)
    assert rerun.returncode == 0, rerun.stderr
    report = json.loads((rig.proj / "out/junit.xml").read_text())
    assert report == {"ran": list(lastfailed), "red": []}  # the ID reached the host byte for byte
    assert time.time() - (rig.proj / "out/junit.xml").stat().st_mtime < 60
    one, two = _summary(first.stderr), _summary(rerun.stderr)
    assert len(one) == len(two) == 1
    w1, w2 = one[0].split(), two[0].split()
    assert w1[3] == w2[3] == "lane=full" and w1[4] == w2[4] and w1[5] != w2[5]
    assert _git(rig.proj, "status", "--porcelain").stdout == ""


def test_remote_rerun_with_changed_fp_is_visible(tmp_path):
    """The host's tools changed between the first run and the re-run: the summary lines
    differ in `fp`, so A withholds the heal (A7)."""
    rig = _heal_rig(tmp_path, tools=[f"cat {tmp_path}/toolver"])
    (tmp_path / "toolver").write_text("1\n")
    first = rig.run("python3", "flaky.py")
    (tmp_path / "toolver").write_text("2\n")
    rerun = rig.run("python3", "flaky.py", "tests/test_x.py::test_flaky[a b]")
    assert first.returncode == 1 and rerun.returncode == 0
    assert _summary(first.stderr)[0].split()[4] != _summary(rerun.stderr)[0].split()[4]


# ------------------------------------------------------------------ code review round 1

def test_green_run_leaves_no_interpreter_noise(tmp_path):
    """CR1 watcher nit: the stdin watcher reads with `os.read`, so the host's interpreter
    shuts down cleanly (no "Fatal Python error" about a busy buffered stdin)."""
    rig = Rig(tmp_path)
    r = rig.run(*_py("print('ok')"))
    assert r.returncode == 0 and "Fatal Python error" not in r.stderr, r.stderr


@pytest.mark.parametrize("cut", ["200", "200:0"])
def test_incomplete_transfer_installs_nothing(tmp_path, cut):
    """CR1 refute 3 / Neon 1: a fetch cut short (ssh 255, or a clean exit with a short
    stream) is "lost at fetch": 75, nothing installed, no fingerprint cached, and the
    host keeps the run's files (cleanup only after a verified fetch)."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = rig.run("sh", "-c", "mkdir -p out && echo junit > out/junit.xml && exit 1", FAKESSH_CUT=cut)
    assert r.returncode == 75 and "lost at fetch" in r.stderr, r.stderr
    assert not (rig.proj / "out").exists() and rig.cache() is None
    assert rig.runs_left() and rig.lane_refs()


def test_lost_fetch_leaves_no_stamp_and_a_retry_measures(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    assert rig.run("true", FAKESSH_CUT="200").returncode == 75
    r = rig.run("sh", "-c", "mkdir -p out && echo junit > out/junit.xml")
    assert r.returncode == 0, r.stderr
    assert (rig.proj / "out/junit.xml").read_text() == "junit\n" and rig.cache() is not None


def test_report_with_foreign_id_is_not_measured(tmp_path):
    rig = Rig(tmp_path)
    tamper = ("python3 -c \"import json, glob; p = glob.glob('" + str(rig.rroot) + "/runs/*.lane/report.json')[0];"
              " d = json.load(open(p)); d['id'] = 'someone-else'; json.dump(d, open(p, 'w'))\"")
    r = rig.run(*_py("print('ran')"), FAKESSH_AFTER=tamper)
    assert r.returncode == 75 and "the report is not this run's" in r.stderr, r.stderr
    assert rig.cache() is None


def test_file_outside_the_manifest_installs_nothing(tmp_path):
    """CR1 refute 3: the manifest names every file of the run; one more is refused."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    plant = f"mkdir -p {rig.rroot}/runs/x && for d in {rig.rroot}/runs/*.lane; do echo y > $d/art/out/extra; done"
    r = rig.run("sh", "-c", "mkdir -p out && echo a > out/a", FAKESSH_AFTER=plant)
    assert r.returncode == 75 and "manifest" in r.stderr, r.stderr
    assert not (rig.proj / "out").exists()


@pytest.mark.parametrize("report", [
    {"state": "ran", "exit": True, "fp": "f" * 16},
    {"state": "ran", "exit": 0, "fp": ""},
    {"state": "ran", "exit": 0},
    {"state": "done", "exit": 0, "fp": "f" * 16},
])
def test_malformed_report_is_not_measured(tmp_path, report):
    """CR1 Neon 6: `exit` an int (not a bool), `fp` a non-empty string, state `ran`."""
    rig = Rig(tmp_path)
    tamper = ("python3 -c \"import json, glob; p = glob.glob('" + str(rig.rroot) + "/runs/*.lane/report.json')[0];"
              f" d = json.load(open(p)); d.update({report!r}); [d.pop(k) for k in ('fp',) if k not in {report!r}];"
              " json.dump(d, open(p, 'w'))\"")
    r = rig.run("true", FAKESSH_AFTER=tamper)
    assert r.returncode == 75, r.stderr
    assert rig.cache() is None


def test_artifact_path_escape_rejected(tmp_path):
    """T6 / CR1 Neon 11: `_extract` refuses `..`, absolute names and links, and writes
    nothing outside its destination."""
    import io
    import tarfile
    mod = _lane_mod()

    def archive(*members):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name, kind in members:
                info = tarfile.TarInfo(name)
                if kind == "link":
                    info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                    tar.addfile(info)
                else:
                    info.size = 1
                    tar.addfile(info, io.BytesIO(b"x"))
        return buf.getvalue()

    for bad in (("../escape", "file"), ("/abs/escape", "file"), ("art/out/l", "link"),
                ("art/../../escape", "file")):
        dest = tmp_path / "dest"
        dest.mkdir()
        assert mod._extract(archive(("report.json", "file"), bad), dest) is not None, bad
        assert not (tmp_path / "escape").exists() and not list(dest.rglob("l"))
        shutil.rmtree(dest)


def test_install_failure_is_75_and_installs_nothing(tmp_path):
    """CR1 refute 2: one destination cannot be written — 75 "not measured", and the
    other artifact is not installed either (all or nothing)."""
    if os.geteuid() == 0:
        pytest.skip("root writes anywhere")
    rig = Rig(tmp_path, lane={"artifacts": ["out", "res"]}, ignore="out/\nres/\n")
    (rig.proj / "res").mkdir()
    os.chmod(rig.proj / "res", 0o555)
    try:
        r = rig.run("sh", "-c", "mkdir -p out res && echo a > out/a.txt && echo b > res/b.txt")
    finally:
        os.chmod(rig.proj / "res", 0o755)
    assert r.returncode == 75 and "not measured" in r.stderr, r.stderr
    assert not (rig.proj / "out/a.txt").exists() and not (rig.proj / "res/b.txt").exists()
    assert rig.cache() is None
    assert rig.runs_left()  # the host keeps what could not be installed


def test_install_rolls_back_when_a_replace_fails(tmp_path, monkeypatch):
    mod = _lane_mod()
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    (rig.proj / "out").mkdir()
    (rig.proj / "out/a").write_text("old a\n")
    got = tmp_path / "got"
    (got / "art/out").mkdir(parents=True)
    (got / "art/out/a").write_text("new a\n")
    (got / "art/out/b").write_text("new b\n")
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(dst)
        if str(dst).endswith("out/b"):
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(mod.os, "replace", flaky)
    problem = mod._install(rig.proj, rig.cfg["lanes"]["full"], None, got)
    monkeypatch.undo()
    assert problem and "disk full" in problem
    assert (rig.proj / "out/a").read_text() == "old a\n" and not (rig.proj / "out/b").exists()
    assert sorted(p.name for p in (rig.proj / "out").iterdir()) == ["a"]


def test_install_refuses_symlinked_destination(tmp_path):
    """CR1 Neon 3: an ignored local symlink must not carry an artifact out of the checkout."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]}, ignore="out\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (rig.proj / "out").symlink_to(elsewhere)
    r = rig.run("sh", "-c", "rm -f out && mkdir -p out && echo a > out/a.txt")
    assert r.returncode == 75 and "symlink" in r.stderr, r.stderr
    assert not list(elsewhere.iterdir())


def test_collect_does_not_follow_symlinks(tmp_path):
    """CR1 Neon 3: a declared artifact that is a symlink on the host brings nothing back."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"], "host_paths": [str(tmp_path)]}, ignore="out\n")
    secret = tmp_path / "hostdir"
    secret.mkdir()
    (secret / "secret.txt").write_text("host only\n")
    r = rig.run("ln", "-s", str(secret), "out")
    assert r.returncode == 0, r.stderr
    assert not (rig.proj / "out").exists()


def test_tracked_placeholder_in_artifact_dir_not_collected(tmp_path):
    """CR1 Neon 4: only what the run wrote comes back — not a tracked file the checkout
    wrote a moment before."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]}, ignore="out/*\n!out/.gitkeep\n")
    (rig.proj / "out").mkdir()
    (rig.proj / "out/.gitkeep").write_text("")
    rig.commit("keep out/")
    r = rig.run("sh", "-c", "echo cov > out/cov.xml")
    assert r.returncode == 0, r.stderr
    assert (rig.proj / "out/cov.xml").read_text() == "cov\n"


def test_match_local_failing_on_both_hosts_is_refused(tmp_path):
    """CR1 Neon 10: an equal failure is no match — both probes must exit 0."""
    rig = Rig(tmp_path, lane={"match_local": ["exit 3"]})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "ran" not in r.stdout and "match_local" in r.stderr, r.stderr


def _pid_dead(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
    except OSError:
        return True
    return state in ("Z", "X")


def _wait_for(cond, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def test_cancel_during_setup_frees_lock(tmp_path):
    """CR1 Neon 2 (R2 #8): the caller goes away while `setup` runs — setup is killed
    with its group, and only then is the host's lock free."""
    pidfile = tmp_path / "setup.pid"
    setup = ["python3", "-c", f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid()));"
             "print('setup-started', flush=True); time.sleep(60)"]
    rig = Rig(tmp_path, lane={"setup": setup})
    r = rig.run(*_py("print('ran')"), FAKESSH_DROP="setup-started")
    assert r.returncode == 75 and "ran" not in r.stdout, r.stderr
    pid = int(pidfile.read_text())
    assert _wait_for(lambda: _host_lock_free(rig) is True)
    assert _pid_dead(pid)


def test_cancel_through_callers_process_group(tmp_path):
    """T5: Ctrl-C reaches the caller's whole process group (e.g. `test_select.run`):
    the caller exits by the signal without fetching, the host's command dies, the lock frees."""
    pidfile = tmp_path / "cmd.pid"
    rig = Rig(tmp_path, lane={"host_paths": [str(tmp_path)]}) # v2.118 T5: a path outside the checkout needs `host_paths`
    code = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    proc = subprocess.Popen(rig.lane_argv("python3", "-c", code), cwd=rig.proj, env=rig.env(),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        assert _wait_for(pidfile.exists)
        os.killpg(proc.pid, signal.SIGINT)
        assert proc.wait(timeout=30) == 128 + signal.SIGINT
    finally:
        proc.kill()
    pid = int(pidfile.read_text())
    assert _wait_for(lambda: _host_lock_free(rig) is True)
    assert _wait_for(lambda: _pid_dead(pid))
    assert not [c for c in rig.calls() if "tar " in c["command"]]  # no fetch after a cancel


def test_no_nice_and_dash_label_reach_the_host(tmp_path):
    """CR1 Neon 13."""
    rig = Rig(tmp_path)
    argv = [sys.executable, str(rig.proj / "scripts/process/lane.py"), "run", "--lane", "full", "--no-nice",
            "--label=-v2", "--", "python3", "-c", "import os; print('nice', os.nice(0))"]
    r = subprocess.run(argv, cwd=rig.proj, env=rig.env(), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert f"nice {os.nice(0)}" in r.stdout
    script = [c["command"] for c in rig.calls() if "--remote-dir" in c["command"]][0]
    assert "--no-nice" in script


def test_policy_env_does_not_reach_the_command(tmp_path):
    """CR1 Neon 14: the command's own lane calls read their checkout's configuration."""
    rig = Rig(tmp_path)
    r = rig.run(*_py("import os; print('policy=' + str(os.environ.get('PROCESS_LANE_POLICY')))"))
    assert r.returncode == 0 and "policy=None" in r.stdout, r.stdout + r.stderr


def test_doctor_accepts_dir_ignore_rule_for_missing_artifact_dir(tmp_path):
    """CR1 Neon 5: `out/` in .gitignore, no `out` yet — that is ignored."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = rig.doctor()
    assert r.returncode == 0 and "✓ artifact out" in r.stdout, r.stdout


def test_doctor_refuses_non_bare_repo(tmp_path):
    rig = Rig(tmp_path)
    shutil.rmtree(rig.rroot / "repo.git")
    _git(tmp_path, "init", "-q", str(rig.rroot / "repo.git"))
    r = rig.doctor()
    assert r.returncode == 1 and "✗ bare repo" in r.stdout, r.stdout


def test_doctor_hints_the_lane_on_narrowed_red_ids(tmp_path):
    """A stage that runs on the host binds its heal with `"lane": "full"` on its narrowed
    red_ids entry (no `retry` key any more): doctor names a missing one, and is quiet once set."""
    rig = Rig(tmp_path, cfg={"red_ids": [{"stage": "unit", "narrow": True}]})
    r = rig.doctor()
    assert 'hint: no narrowed red_ids entry names `"lane": "full"`' in r.stdout and "(unit)" in r.stdout, r.stdout
    assert "retry" not in r.stdout
    rig.cfg["red_ids"] = [{"stage": "unit", "narrow": True, "lane": "full"}]
    rig.write_cfg()
    rig.commit("lane on the entry")
    assert "red_ids" not in rig.doctor().stdout

def test_doctor_and_run_agree_on_the_fingerprint(tmp_path):
    """CR1: a tool that writes to stderr first — the run's probe and doctor's read its
    output the same way (stdout, then stderr), so doctor keeps the run's fingerprint."""
    rig = Rig(tmp_path, lane={"tools": ["echo w >&2; echo v"]})
    assert rig.run("true").returncode == 0
    fp = rig.cache()["fp"]
    assert rig.doctor().returncode == 0
    assert rig.cache()["fp"] == fp


# ------------------------------------------------------------------ code review round 2

@pytest.mark.parametrize("leftover", ["sleep 60 &", "setsid sleep 60 &", "nohup sleep 60 &"])
def test_background_leftover_does_not_hold_the_session(tmp_path, leftover):
    """CR2 refute R1: a process the command leaves behind keeps the host's pipes open;
    the session (fakessh, like sshd, waits for them) must still end with the command."""
    rig = Rig(tmp_path)
    started = time.monotonic()
    r = rig.run("sh", "-c", f"{leftover} echo done", timeout_s=40)
    assert r.returncode == 0 and "done" in r.stdout, r.stderr
    assert time.monotonic() - started < 30


def test_setup_leftover_does_not_hold_the_session(tmp_path):
    rig = Rig(tmp_path, lane={"setup": ["sh", "-c", "sleep 60 &"]})
    started = time.monotonic()
    r = rig.run(*_py("print('ran')"), timeout_s=40)
    assert r.returncode == 0 and "ran" in r.stdout, r.stderr
    assert time.monotonic() - started < 30


def test_ssh_that_cannot_start_is_75(tmp_path):
    """CR2 N1: the run step's ssh cannot start (here: a policy past the kernel's 128 KiB
    argument limit) — 75 "lost at run", no traceback, never red."""
    rig = Rig(tmp_path, lane={"match_local": ["python3 -c \"print('x' * 200000)\""]})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "lost at run" in r.stderr and "Traceback" not in r.stderr, r.stderr


def test_install_refuses_git_dir_paths_and_bad_stages(tmp_path):
    """CR2 N3, N8: an artifact under `.git` never installs (whatever the ignore rules
    say); an undecodable stages file is a problem string, not a crash."""
    mod = _lane_mod()
    rig = Rig(tmp_path)
    got = tmp_path / "got"
    (got / "art/.git/hooks").mkdir(parents=True)
    (got / "art/.git/hooks/pre-push").write_text("evil\n")
    problem = mod._install(rig.proj, {"artifacts": ["."]}, None, got)
    assert problem and ".git" in problem and not (rig.proj / ".git/hooks/pre-push").exists()
    bad = tmp_path / "bad"
    (bad / "gitdir/merge-suite").mkdir(parents=True)
    (bad / "gitdir/merge-suite/stages").write_bytes(b"\xff\xfe\n")
    (rig.proj / ".git/merge-suite").mkdir()
    (rig.proj / ".git/merge-suite/stages").write_bytes(b"\xff\n")
    assert mod._install(rig.proj, {}, None, bad)


def test_lane_changed_while_queued_is_refused(tmp_path):
    """CR2 N4: the lane's spec was read before the local wait; a committed configuration
    that changed it meanwhile is not run under the old spec — 75."""
    rig = Rig(tmp_path)
    local = _hold_local_lock(rig, 3)
    try:
        proc = subprocess.Popen(rig.lane_argv(*_py("print('ran')"), wait=30), cwd=rig.proj, env=rig.env(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1)
        rig.cfg["lanes"]["full"]["require"] = ["true"]
        rig.write_cfg()
        rig.commit("another host profile")
        out, err = proc.communicate(timeout=60)
    finally:
        local.wait()
    assert proc.returncode == 75 and "ran" not in out, err
    assert "changed while" in err, err


def test_doctor_accepts_artifact_dir_with_tracked_placeholder(tmp_path):
    """CR2 N7: `out/*` plus a tracked `out/.gitkeep` — `run` brings `out/cov.xml` home,
    so doctor passes it too."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]}, ignore="out/*\n!out/.gitkeep\n")
    (rig.proj / "out").mkdir()
    (rig.proj / "out/.gitkeep").write_text("")
    rig.commit("keep out/")
    r = rig.doctor()
    assert r.returncode == 0 and "✓ artifact out" in r.stdout, r.stdout


def test_doctor_peeks_the_slot_lock_of_a_one_resource_lane(tmp_path):
    """CR2 N7: one resource is one slot lock (`test-lane-full-slot-0.lock`), as `hold` names it."""
    rig = Rig(tmp_path, lane={"resources": ["gpu0"]})
    r = rig.doctor()
    assert "host lock of full slot 0: free" in r.stdout, r.stdout + r.stderr


SIDE = ("import json, os, sys\n"
        "env = {k: os.environ.get(k) for k in ('PROCESS_HEAL_NARROW', 'PYTEST_PLUGINS', 'PROCESS_HEAL_ATTEMPT',"
        " 'PROCESS_HEAL_TOP')}\n"
        "ids = json.load(open(os.environ['PROCESS_HEAL_IDS']))\n"
        "first = os.environ['PYTHONPATH'].split(os.pathsep)[0]\n"
        "assert first.endswith('scripts/process/heal_plugin') and os.sep + 'runs' + os.sep in first, first\n"
        "open(os.path.join(os.environ['PROCESS_HEAL_DIR'], '1.json'), 'w').write(json.dumps({'env': env, 'ids': ids}))\n")


def test_heal_sidecars_come_home_and_heal_env_reaches_the_host(tmp_path):
    """Plan A's narrowed re-test (#490, REPLAN v2 "E interface"): the re-run's
    `PROCESS_HEAL_NARROW` and `PYTEST_PLUGINS` reach the command unchanged; the ids
    file and the sidecar folder map to the run clone's git dir, the clone's
    `heal_plugin` comes first on PYTHONPATH; the sidecar comes home, manifest-checked."""
    rig = Rig(tmp_path)
    heal = rig.proj / ".git/merge-suite/heal-17-42"
    (heal / "rerun").mkdir(parents=True)
    (heal / "ids.json").write_text(json.dumps(["tests/test_x.py::test_a[1]"]))
    r = rig.run(*_py(SIDE), PROCESS_HEAL_DIR=str(heal / "rerun"), PROCESS_HEAL_IDS=str(heal / "ids.json"),
                PROCESS_HEAL_NARROW="1", PYTEST_PLUGINS="theirs,pytest_heal", PROCESS_HEAL_ATTEMPT="17-42",
                PROCESS_HEAL_TOP="outer", PYTHONPATH=str(rig.proj / "scripts/process/heal_plugin"))
    assert r.returncode == 0, r.stderr
    side = json.loads((heal / "rerun/1.json").read_text())
    assert side["env"] == {"PROCESS_HEAL_NARROW": "1", "PYTEST_PLUGINS": "theirs,pytest_heal",
                           "PROCESS_HEAL_ATTEMPT": "17-42", "PROCESS_HEAL_TOP": None}
    assert side["ids"] == ["tests/test_x.py::test_a[1]"]


def test_heal_dir_outside_the_git_dir_is_refused(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run("true", PROCESS_HEAL_DIR=str(tmp_path / "elsewhere/rerun"))
    assert r.returncode == 75 and "PROCESS_HEAL_DIR" in r.stderr and not rig.calls(), r.stderr


def test_heal_file_outside_this_runs_folder_installs_nothing(tmp_path):
    """The allowlist is the run's own heal folder, flat; another attempt's is refused."""
    mod = _lane_mod()
    rig = Rig(tmp_path)
    got = tmp_path / "got"
    (got / "gitdir/merge-suite/heal-1-1/rerun").mkdir(parents=True)
    (got / "gitdir/merge-suite/heal-1-1/rerun/1.json").write_text("{}")
    (got / "gitdir/merge-suite/heal-9-9/first").mkdir(parents=True)
    (got / "gitdir/merge-suite/heal-9-9/first/1.json").write_text("{}")
    assert mod._install(rig.proj, {}, None, got, "merge-suite/heal-1-1/rerun")
    assert not (rig.proj / ".git/merge-suite/heal-1-1").exists()
    shutil.rmtree(got / "gitdir/merge-suite/heal-9-9")
    assert mod._install(rig.proj, {}, None, got, "merge-suite/heal-1-1/rerun") is None
    assert (rig.proj / ".git/merge-suite/heal-1-1/rerun/1.json").read_text() == "{}"


# ------------------------------------------------------------------ narrowed heal over a remote lane (A + E)

HEAL_SUITE = '''import os, subprocess, sys, time
from pathlib import Path
gd = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], capture_output=True, text=True).stdout.strip())
folder = gd / "merge-suite"
folder.mkdir(exist_ok=True)
(folder / "stages").write_text(" ".join(s[0] for s in STAGES) + "\\n")
rc = 0
for name, tests, remote in STAGES:  # each stage: one pytest session, remote through the lane or here
    start = time.time()
    pytest = [PY if remote else sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", tests]
    argv = [sys.executable, "scripts/process/lane.py", "run", "--lane", "full", "--", *pytest] if remote else pytest
    code = subprocess.run(argv, env={**os.environ, "PROCESS_HEAL_STAGE": name}).returncode
    (folder / f"{name}.time").write_text(f"{start} {time.time()} {code}\\n")
    rc = rc or code
flip = Path(FLIP)
if os.environ.get("PROCESS_HEAL_NARROW") != "1" and flip.exists():
    Path(TOOLVER).write_text("2\\n")  # the host is re-provisioned between the two runs
sys.exit(rc)
'''

HEAL_DRIVER = '''import json, os, shlex, sys
sys.path.insert(0, "scripts/process")
from pathlib import Path
import certificate, flakes, testing_config
root = Path.cwd()
cfg = testing_config.load(root)
before = certificate.evidence_tree(root)
r = flakes.certifying_run(root, shlex.split(cfg["merge_suite"]), env=dict(os.environ), red_ids=cfg["red_ids"],
                          run="finish", before_tree=before, host_lanes=frozenset(certificate._remote_lanes(root)),
                          out=lambda text, end="\\n": print(text, file=sys.stderr))
ok, why, record = False, "not green", None
if r.state == "green":
    evidence = certificate.run_evidence(root, cfg["merge_suite"], cfg["merge_scope"])
    ok, why = certificate.write(root, "merge", evidence, before_tree=before, writer="test",
                                retried=list(r.retried) or None, first_log=r.first_log,
                                first_log_error=r.first_log_error, before_suffix=r.before_suffix)
    record = json.loads(Path(why).read_text()) if ok else None
print(json.dumps({"state": r.state, "reason": r.reason, "retried": list(r.retried), "ok": ok, "why": why,
                  "before_suffix": r.before_suffix, "record": record}))
'''


def _flaky_tests(flakes: list[Path]) -> str:
    out = "from pathlib import Path\ndef test_ok():\n    pass\n"
    for i, flake in enumerate(flakes):
        flake.write_text("x")
        out += (f"def test_flaky_{i}():\n    p = Path({str(flake)!r})\n"
                "    if p.exists():\n        p.unlink()\n        assert False, 'flaky'\n")
    return out


def _venv(proj: Path) -> None:
    """A venv inside the checkout, the way a project keeps `backend/.venv` (its python
    a symlink out of it), so the run clone's interpreter path lies inside the clone."""
    real = Path(sys.prefix)
    (proj / "venv/bin").mkdir(parents=True)
    shutil.copyfile(real / "pyvenv.cfg", proj / "venv/pyvenv.cfg")
    (proj / "venv/bin/python").symlink_to(os.path.realpath(sys.executable))
    (proj / "venv/lib").symlink_to(real / "lib")


def _narrow_rig(tmp_path, stages=(("unit", "tu", True, 1),), venv=False):
    """A merge suite of `stages` (name, test dir, remote, flaky tests in it), each opted
    into the narrowed re-run; one flaky test fails once (a marker file the clone sees)."""
    toolver, flip = tmp_path / "toolver", tmp_path / "flip"
    toolver.write_text("1\n")
    rig = Rig(tmp_path, lane={"tools": [f"cat {toolver}"],  # v2.118 T5: the suite names both
                              "host_paths": [str(tmp_path), os.path.dirname(sys.executable)]},
              cfg={"merge_suite": f"{sys.executable} suite.py",
                   "red_ids": [{"stage": name, "narrow": True, **({"lane": "full"} if remote else {})}
                               for name, _d, remote, _n in stages]},
              ignore="out/\n.pytest_cache/\n__pycache__/\n")
    shutil.copytree(PROC / "heal_plugin", rig.proj / "scripts/process/heal_plugin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    plan = [[name, d, remote] for name, d, remote, _n in stages]
    if venv:
        _venv(rig.proj)
    py = "venv/bin/python" if venv else sys.executable
    (rig.proj / "suite.py").write_text(f"FLIP = {str(flip)!r}\nTOOLVER = {str(toolver)!r}\nSTAGES = {plan!r}\n"
                                       f"PY = {py!r}\n"
                                       + HEAL_SUITE)
    for name, d, _remote, n in stages:
        (rig.proj / d).mkdir()
        (rig.proj / d / f"test_{d}.py").write_text(_flaky_tests([tmp_path / f"FLAKE-{d}-{i}" for i in range(n)]))
    rig.commit("suite")
    assert rig.doctor().returncode == 0  # the fingerprint is known before the first attempt
    return rig, flip


def _certify(rig):
    r = subprocess.run([sys.executable, "-c", HEAL_DRIVER], cwd=rig.proj, env=rig.env(), capture_output=True,
                       text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1]), r.stderr


def test_narrowed_heal_end_to_end_over_a_remote_lane(tmp_path):
    """A + E: a merge suite whose pytest stage runs through `lane.py run --lane full`; the
    stage is opted in and holds one flaky test. The first run is red; the heal re-runs
    only the failed id on the host, its `rerun` sidecars come home through the manifest,
    and the certificate names `retried` with the lane suffix the run started on."""
    rig, _flip = _narrow_rig(tmp_path)
    out, err = _certify(rig)
    assert out["state"] == "green" and out["retried"] == ["tu/test_tu.py::test_flaky_0"], (out, err[-3000:])
    assert "flaky" in err  # the first run was red
    (heal,) = (rig.proj / ".git/merge-suite").glob("heal-*")
    first = [json.loads(p.read_text()) for p in sorted((heal / "first").glob("*.json"))]
    rerun = [json.loads(p.read_text()) for p in sorted((heal / "rerun").glob("*.json"))]
    assert first and first[0]["failed"] == ["tu/test_tu.py::test_flaky_0"]
    assert rerun and rerun[0]["select"] == ["tu/test_tu.py::test_flaky_0"]
    assert rerun[0]["items"] == ["tu/test_tu.py::test_flaky_0"]  # only the failed id ran on the host
    lines = _summary(err)
    assert len(lines) == 2 and lines[0].split()[4] == lines[1].split()[4], lines  # same lane, same fp
    record = out["record"]
    assert out["ok"] and record["retried"] == ["tu/test_tu.py::test_flaky_0"], out
    suffix = out["before_suffix"]
    assert suffix.startswith("\nlanes=full@") and record["evidence"].endswith(suffix), record


def test_narrowed_heal_over_a_remote_lane_refuses_a_fingerprint_change(tmp_path):
    rig, flip = _narrow_rig(tmp_path)
    flip.write_text("")
    out, err = _certify(rig)
    assert out["state"] == "red" and not out["ok"] and out["record"] is None, (out, err[-3000:])
    assert "lane host changed" in out["reason"] or "fingerprint" in out["reason"], out["reason"]
    lines = _summary(err)
    assert len(lines) == 2 and lines[0].split()[4] != lines[1].split()[4], lines


# integration review (merge fixes): two lane runs in one attempt must not share a sidecar place

@pytest.mark.parametrize("first_remote", [True, False])
def test_two_stages_each_heal_their_own_flaky_test(tmp_path, first_remote):
    """Refute A1 / Neon 1: each stage's session keeps its own place (unique across the
    lane runs of an attempt), so both flaky tests are retried and named — not one
    stage's record lost and that stage run whole. `first_remote=False`: here, then remote."""
    rig, _ = _narrow_rig(tmp_path, stages=(("unit", "tu", first_remote, 1), ("integ", "tv", True, 1)))
    out, err = _certify(rig)
    assert out["state"] == "green", (out, err[-3000:])
    assert sorted(out["retried"]) == ["tu/test_tu.py::test_flaky_0", "tv/test_tv.py::test_flaky_0"], out
    assert sorted(out["record"]["retried"]) == sorted(out["retried"])
    (heal,) = (rig.proj / ".git/merge-suite").glob("heal-*")
    assert sorted(p.name for p in (heal / "first").glob("*.json")) == ["0000.json", "0001.json"]


def test_over_budget_stage_beside_a_remote_stage_is_not_healed(tmp_path):
    """Refute A1 variant: 6 failures in one stage (budget 5), 1 in the other — red."""
    rig, _ = _narrow_rig(tmp_path, stages=(("unit", "tu", True, 6), ("integ", "tv", True, 1)))
    out, err = _certify(rig)
    assert out["state"] == "red" and "over the budget" in out["reason"] and not out["ok"], (out, err[-3000:])


def test_installing_a_heal_sidecar_never_overwrites_one(tmp_path):
    mod = _lane_mod()
    rig = Rig(tmp_path)
    home = rig.proj / ".git/merge-suite/heal-1-1/first"
    home.mkdir(parents=True)
    (home / "0000.json").write_text("mine")
    got = tmp_path / "got"
    (got / "gitdir/merge-suite/heal-1-1/first").mkdir(parents=True)
    (got / "gitdir/merge-suite/heal-1-1/first/0000.json").write_text("theirs")
    problem = mod._install(rig.proj, {}, None, got, "merge-suite/heal-1-1/first")
    assert problem and "overwrite" in problem and (home / "0000.json").read_text() == "mine"


def test_narrowed_heal_over_a_remote_lane_with_a_venv_inside_the_clone(tmp_path):
    """Neon 3: the interpreter is the clone's own venv (Kenni: `backend/.venv/bin/python`),
    another absolute path in each run's clone — the key names it relative to the clone."""
    if not (Path(sys.prefix) / "pyvenv.cfg").is_file():
        pytest.skip("the tests do not run from a venv")
    rig, _ = _narrow_rig(tmp_path, venv=True)
    out, err = _certify(rig)
    assert out["state"] == "green" and out["retried"] == ["tu/test_tu.py::test_flaky_0"], (out, err[-3000:])


def _bound_run(rig, flags, cmd, *, lane="full", **env):
    return subprocess.run([*rig.lane_argv(lane=lane)[:-1], *flags, "--", *cmd], cwd=rig.proj,
                          env=rig.env(**env), capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize(("lane", "flags", "here", "message"), [
    ("full", ["--expect-head", "not-an-oid"], "", "OID"),
    ("full", ["--expect-head", "a" * 40], "1", "remote lane"),
    ("full", ["--no-install"], "yes", "remote lane"),
    pytest.param("scoped", ["--expect-head", "a" * 40, "--no-install"], "", "remote lane", id="local-scoped"),
    ("full", ["--no-install", "--out", "out"], "", "--out"),
    ("full", ["--expect-head", "a" * 40, "--remote-dir", "unused"], "", "--remote-dir"),
    ("full", ["--no-install", "--remote-dir", "unused"], "", "--remote-dir"),
])
def test_bound_flags_refuse_incompatible_runs(tmp_path, lane, flags, here, message):
    rig = Rig(tmp_path)
    run = _bound_run(rig, flags, _py("print('command ran')"), lane=lane, PROCESS_LANE_HERE=here)
    assert run.returncode == 2 and message in run.stderr, run.stderr
    assert "command ran" not in run.stdout and rig.calls() == []


@pytest.mark.parametrize("exit_code", [0, 1, 75])
def test_no_install_keeps_measured_exit_without_installing(tmp_path, exit_code):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    sha = _git(rig.proj, "rev-parse", "HEAD").stdout.strip()
    cmd = _py(f"from pathlib import Path; Path('out').mkdir(); Path('out/data').write_text('x'); "
              f"raise SystemExit({min(exit_code, 1)})")
    env = {"FAKESSH_CUT": "1"} if exit_code == 75 else {}
    run = _bound_run(rig, ["--expect-head", sha, "--no-install"], cmd, **env,
                     PROCESS_HEAL_DIR="/not-a-valid-heal-dir")
    assert run.returncode == exit_code, run.stderr
    assert bool(_summary(run.stderr)) == (exit_code != 75)
    assert rig.cache() is None and not (rig.proj / "out").exists()
    if exit_code != 75:
        assert not rig.runs_left()
        legacy = rig.run(*cmd)
        assert legacy.returncode == exit_code and rig.cache(), legacy.stderr
        assert (rig.proj / "out/data").read_text() == "x"


def test_expect_head_refuses_moved_checkout_before_transport(tmp_path):
    rig = Rig(tmp_path)
    sha = _git(rig.proj, "rev-parse", "HEAD").stdout.strip()
    (rig.proj / "README.md").write_text("new checkout")
    rig.commit()
    run = _bound_run(rig, ["--expect-head", sha], _py("print('command ran')"))
    assert run.returncode == 75 and "expected HEAD" in run.stderr, run.stderr
    assert "command ran" not in run.stdout and not rig.calls()


def test_expect_head_hashes_raw_config_when_git_clean_accepts_a_filter(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    (rig.proj / ".gitattributes").write_text("docs/process/testing.local.json filter=normalize\n")
    rig.commit()
    _git(rig.proj, "config", "filter.normalize.clean", r"tr -d '\n'")
    path = rig.proj / "docs/process/testing.local.json"
    path.write_text(path.read_text() + "\n")
    assert _git(rig.proj, "hash-object", "docs/process/testing.local.json").stdout == (
        _git(rig.proj, "rev-parse", "HEAD:docs/process/testing.local.json").stdout)
    _git(rig.proj, "update-index", "--skip-worktree", "docs/process/testing.local.json")
    assert not _git(rig.proj, "status", "--porcelain").stdout
    cmd = _py("from pathlib import Path; Path('out').mkdir(); Path('out/data').write_text('x')")
    sha = _git(rig.proj, "rev-parse", "HEAD").stdout.strip()
    run = _bound_run(rig, ["--expect-head", sha], cmd)
    assert run.returncode == 75 and "differs from" in run.stderr, run.stderr
    assert not rig.calls()
    legacy = rig.run(*cmd)
    assert legacy.returncode == 0 and rig.cache(), legacy.stderr
    assert (rig.proj / "out/data").read_text() == "x"
