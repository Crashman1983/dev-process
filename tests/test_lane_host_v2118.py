"""v2.118 #497 (plan L): the remote lane's run deadline, kill path and host environment
(T2–T4) — against the fake host of `test_lane_remote` (`fixtures/fakessh.py`)."""
import contextlib
import inspect
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from test_lane_remote import HOST as HOST_NAME
from test_lane_remote import PROC, Rig, _lane_mod, _py

# ------------------------------------------------------------------ helpers


def _alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] not in ("Z", "X")


def _starttime(pid: int) -> str:
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def _wait_dead(pid: int, s: float = 10.0) -> bool:
    end = time.monotonic() + s
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


def _pid_from(path: Path, s: float = 10.0) -> int:
    end = time.monotonic() + s
    while time.monotonic() < end:
        if path.exists() and path.read_text().strip():
            return int(path.read_text().split()[0])
        time.sleep(0.1)
    raise AssertionError(f"no pid in {path}")


def _in_process(rig, monkeypatch, *cmd, **extra):
    """`lane.py run --lane full -- CMD` in this process (module constants can be patched)."""
    mod = _lane_mod("lane_inproc_t")
    for k in [k for k in os.environ if k.startswith(("PROCESS_", "FAKESSH_"))]:
        monkeypatch.delenv(k)
    for k, v in rig.env(**extra).items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(rig.proj)
    return mod, (lambda: mod.main(["run", "--lane", "full", "--", *cmd]))


def _script(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    """Run `body` in a fresh interpreter with `lane` imported (own process: a subreaper,
    zombies and `os._exit` never touch the test runner)."""
    src = tmp_path / "probe_script.py"
    src.write_text(f"import sys; sys.path.insert(0, {str(PROC)!r})\nimport lane\n" + textwrap.dedent(body))
    return subprocess.run([sys.executable, str(src)], capture_output=True, text=True, timeout=60)


# ------------------------------------------------------------------ T2 deadline


def test_run_past_run_timeout_is_75_with_deadline_line(tmp_path):
    rig = Rig(tmp_path, lane={"run_timeout": 8})
    abort = tmp_path / "abort"
    abort.write_text("")
    started = time.monotonic()
    r = rig.run("sh", "-c", 'sleep 120 & echo $! > "$HOME/pid"; wait', PROCESS_SUITE_ABORT=str(abort))
    assert r.returncode == 75, r.stderr
    assert "deadline: command" in r.stderr, r.stderr
    line = abort.read_text()
    assert "dir=" in line and "deadline: command" in line, line
    assert time.monotonic() - started < 60
    assert _wait_dead(_pid_from(rig.home / "pid"))
    assert _lane_mod().peek(rig.rroot / "lanes/test-lane-full.lock") is True


def test_suite_deadline_caps_the_run(tmp_path):
    mod = _lane_mod()
    rig = Rig(tmp_path)
    r = rig.run(*_py("import time; time.sleep(120)"),
                PROCESS_SUITE_DEADLINE=repr(time.time() + mod.RESERVE_S + 8))
    assert r.returncode == 75 and "deadline:" in r.stderr, r.stderr


def test_spent_suite_deadline_pushes_nothing(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run(*_py("print('ran')"), PROCESS_SUITE_DEADLINE=repr(time.time() + 30))
    assert r.returncode == 75 and "ran" not in r.stdout
    assert "below the lane's reserve of 120 s" in r.stderr, r.stderr
    assert not rig.calls()


@pytest.mark.parametrize("value", ["abc", "nan", "inf"])
def test_malformed_suite_deadline_is_exit_2(tmp_path, value):
    rig = Rig(tmp_path)
    r = rig.run(*_py("print('ran')"), PROCESS_SUITE_DEADLINE=value)
    assert r.returncode == 2 and "PROCESS_SUITE_DEADLINE" in r.stderr and not rig.calls(), r.stderr


def test_command_that_traps_term_and_exits_0_is_75(tmp_path):
    """Round 1 B1/A3: the command ends by itself inside the grace — still the deadline's run."""
    rig = Rig(tmp_path, lane={"run_timeout": 8})
    r = rig.run("sh", "-c", "trap 'sleep 1; exit 0' TERM; sleep 120 & wait; echo after")
    assert r.returncode == 75 and "deadline:" in r.stderr, r.stderr


def test_deadline_counts_from_the_ssh_script_start(tmp_path):
    """Round 1 B2.2: a clone slower than the whole run deadline — the command never starts."""
    rig = Rig(tmp_path, lane={"run_timeout": 6})
    r = rig.run("sh", "-c", 'touch "$HOME/ran"', FAKESSH_SLOW_CLONE="8")
    assert r.returncode == 75 and "deadline:" in r.stderr, r.stderr
    assert not (rig.home / "ran").exists()


def test_wait_0_run_is_still_capped_by_the_deadline(tmp_path):
    """Round 1 M4.3: `--wait 0` keeps the try-once queue, not an uncapped push."""
    rig = Rig(tmp_path, lane={"run_timeout": 3})
    started = time.monotonic()
    r = rig.run(*_py("print('ran')"), wait=0, FAKESSH_PUSH_DELAY="30")
    assert r.returncode == 75 and "ran" not in r.stdout, r.stderr
    assert time.monotonic() - started < 20


def test_deadline_constants_leave_room():
    mod = _lane_mod()
    assert mod.KILL_TOTAL_S + mod.REPORT_S < mod.LINK_GRACE_S
    assert mod.LINK_GRACE_S + mod.FETCH_SHARE_S + mod.CLEANUP_SHARE_S + mod.POST_STEPS_S <= mod.RESERVE_S
    assert mod.KILL_GRACE_S < mod.KILL_TOTAL_S


def test_hung_link_past_deadline_is_75(tmp_path, monkeypatch):
    rig = Rig(tmp_path, lane={"run_timeout": 2})
    mod, run = _in_process(rig, monkeypatch, "true", FAKESSH_STALL="--remote-dir")
    monkeypatch.setattr(mod, "LINK_GRACE_S", 1.0)
    started = time.monotonic()
    assert run() == 75
    assert time.monotonic() - started < 30


def test_slow_cleanup_near_the_suite_deadline_keeps_the_verdict(tmp_path, monkeypatch, capsys):
    rig = Rig(tmp_path)
    mod, run = _in_process(rig, monkeypatch, "true", FAKESSH_STALL="update-ref -d refs/lane/",
                           PROCESS_SUITE_DEADLINE=repr(time.time() + 3600))
    monkeypatch.setattr(mod, "CLEANUP_TIMEOUT_S", 1.0)
    started = time.monotonic()
    assert run() == 0
    assert time.monotonic() - started < 60
    ledger = json.loads((rig.proj / ".git/process-lanes/remote/full.cleanup.json").read_text())
    assert len(ledger["owed"]) == 1
    assert "clean-up owed" in capsys.readouterr().err


def test_ending_thread_that_raises_still_exits_75(tmp_path):
    """Round 2 R1: the thread holding the latch dies inside the kill walk — the process
    still ends with 75, and the main thread never waits for good."""
    r = _script(tmp_path, """
        import threading, time
        lane.KILL_TOTAL_S = 1.0
        def boom():
            raise RuntimeError("ENOSPC")
        lane._reap_tree = boom
        threading.Thread(target=lane._end, args=("deadline",), daemon=True).start()
        time.sleep(0.5)
        lane._check_end()   # another thread holds the latch: this never returns
        print("main went on")
    """)
    assert r.returncode == 75 and "main went on" not in r.stdout, (r.stdout, r.stderr)


def test_ending_thread_that_hangs_still_exits_75(tmp_path):
    """Round 2 R1, the other half: the latch holder never finishes — the waiting thread
    gives up after `KILL_TOTAL_S + 10 s` and ends with 75."""
    r = _script(tmp_path, """
        import threading, time
        lane.KILL_TOTAL_S = -9.0   # the waiter's bound: 1 s
        lane._reap_tree = lambda *a, **k: time.sleep(3600)
        threading.Thread(target=lane._end, args=("deadline",), daemon=True).start()
        time.sleep(0.3)
        lane._check_end()
        print("main went on")
    """)
    assert r.returncode == 75 and "main went on" not in r.stdout, (r.stdout, r.stderr)


def test_unwritable_ledger_keeps_the_verdict(tmp_path, monkeypatch, capsys):
    """Owner rule: a clean-up whose ledger cannot be written still returns the command's
    own exit, with a warning."""
    rig = Rig(tmp_path)
    mod, run = _in_process(rig, monkeypatch, "sh", "-c", "exit 3", FAKESSH_STALL="update-ref -d refs/lane/")
    monkeypatch.setattr(mod, "CLEANUP_TIMEOUT_S", 1.0)

    def broken(*_a, **_k):
        raise RuntimeError("ledger broken")
    monkeypatch.setattr(mod, "_ledger_update", broken)
    assert run() == 3
    err = capsys.readouterr().err
    assert "not the verdict" in err and "ledger broken" in err, err


# ------------------------------------------------------------------ T3 kill path


def test_setsid_leftover_is_dead_after_the_run(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run("sh", "-c", 'setsid sleep 300 > /dev/null 2>&1 & echo $! > "$HOME/pid"; echo done')
    assert r.returncode == 0 and "done" in r.stdout, r.stderr
    assert _wait_dead(_pid_from(rig.home / "pid"), 2)


def test_double_forked_orphan_is_killed_through_the_subreaper(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run("sh", "-c", '(setsid sh -c \'sleep 300 & echo $! > "$HOME/pid"\' &) ; sleep 1; echo done')
    assert r.returncode == 0, r.stderr
    assert _wait_dead(_pid_from(rig.home / "pid"), 2)


def test_cancel_kills_a_setsid_descendant(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run("sh", "-c", 'setsid sleep 300 > /dev/null 2>&1 & echo $! > "$HOME/pid"; echo started; sleep 60',
                FAKESSH_DROP="started")
    assert r.returncode == 75, r.stderr
    assert _wait_dead(_pid_from(rig.home / "pid"), 15)


def test_deadline_kills_a_setsid_descendant(tmp_path):
    rig = Rig(tmp_path, lane={"run_timeout": 8})
    r = rig.run("sh", "-c", 'setsid sleep 300 > /dev/null 2>&1 & echo $! > "$HOME/pid"; sleep 120')
    assert r.returncode == 75, r.stderr
    assert _wait_dead(_pid_from(rig.home / "pid"), 5)


def test_kill_happens_before_the_measure(tmp_path):
    rig = Rig(tmp_path)
    r = rig.run("sh", "-c", '(setsid sh -c \'sleep 2; touch "$HOME/late"\' > /dev/null 2>&1 &); echo done')
    assert r.returncode == 0, r.stderr
    time.sleep(3)
    assert not (rig.home / "late").exists()


def test_runner_prefix_wraps_only_the_command(tmp_path):
    runner = ["sh", "-c", 'echo "$*" >> "$HOME/runner.log"; exec "$@"', "runner"]
    rig = Rig(tmp_path, lane={"runner": runner, "setup": ["sh", "-c", "echo setup-ran"]})
    r = rig.run(*_py("print('cmd-ran')"))
    assert r.returncode == 0 and "cmd-ran" in r.stdout, r.stderr
    lines = (rig.home / "runner.log").read_text().splitlines()
    assert any("cmd-ran" in ln for ln in lines) and not any("setup-ran" in ln for ln in lines), lines
    assert all(ln == "id -u" or "cmd-ran" in ln for ln in lines), lines


def test_survivor_is_a_warning_not_75(tmp_path):
    """A descendant that cannot be killed (EPERM): a leftover, never an abort."""
    r = _script(tmp_path, """
        import os, signal, subprocess, time, json
        lane._set_subreaper()
        child = subprocess.Popen(["sleep", "30"])
        real = os.kill
        def kill(pid, sig):
            if pid == child.pid and sig != 0:
                raise PermissionError
            return real(pid, sig)
        lane.os.kill = kill
        lane.KILL_GRACE_S, lane.KILL_TOTAL_S = 0.2, 1.0
        t = time.monotonic()
        left = lane._reap_tree()
        print(json.dumps({"left": [e["pid"] for e in left], "s": time.monotonic() - t, "pid": child.pid}))
        real(child.pid, signal.SIGKILL)
    """)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["left"] == [out["pid"]] and out["s"] < 3, (r.stdout, r.stderr)


def test_reported_leftovers_warn_and_keep_the_exit(tmp_path):
    rig = Rig(tmp_path)
    after = ("python3 - <<'PY'\nimport json,glob\nfor p in glob.glob('" + str(rig.rroot) + "/runs/*.lane/report.json'):\n"
             "    r=json.load(open(p)); r['leftovers']=[{'pid':4242,'starttime':'1','uid':0,'comm':'x'}]\n"
             "    json.dump(r,open(p,'w'))\nPY")
    r = rig.run("sh", "-c", "exit 3", FAKESSH_AFTER=after)
    assert r.returncode == 3, r.stderr
    assert "leftover process" in r.stderr, r.stderr


def test_next_run_kills_recorded_leftovers(tmp_path):
    rig = Rig(tmp_path)
    sleeper = subprocess.Popen(["setsid", "sleep", "300"], start_new_session=True)
    try:
        (rig.rroot / "leftovers").mkdir(parents=True)
        (rig.rroot / "leftovers/old-run.json").write_text(json.dumps(
            {"id": "old-run", "pids": [{"pid": sleeper.pid, "starttime": _starttime(sleeper.pid), "uid": os.getuid(),
                                        "comm": "sleep"}]}))
        r = rig.run(*_py("print('ran')"))
        assert r.returncode == 0, r.stderr
        sleeper.wait(timeout=15)
        assert not (rig.rroot / "leftovers/old-run.json").exists()
    finally:
        sleeper.kill()


def test_next_run_with_unkillable_leftover_runs_with_a_warning(tmp_path, monkeypatch, capsys):
    """A leftover the sweep may not signal stays recorded and alive-reported; the sweep never
    signals init or itself, whatever the record says (code review round 1, Neon 1)."""
    mod = _lane_mod()
    monkeypatch.setattr(mod, "KILL_GRACE_S", 0.3)
    child = subprocess.Popen(["sleep", "300"])
    try:
        rroot = tmp_path / "root"
        (rroot / "leftovers").mkdir(parents=True)
        entries = [{"pid": p, "starttime": _starttime(p), "uid": os.getuid(), "comm": "x"}
                   for p in (child.pid, 1, os.getpid())]
        (rroot / "leftovers/old-run.json").write_text(json.dumps({"id": "old-run", "pids": entries}))
        signalled = []

        def kill(pid, sig):
            signalled.append(pid)
            raise PermissionError(1, "Operation not permitted")
        monkeypatch.setattr(mod.os, "kill", kill)
        alive = mod._host_sweep_leftovers(rroot)
        monkeypatch.undo()
        assert set(signalled) == {child.pid}, signalled
        assert [e["pid"] for a in alive for e in a["pids"]] == [child.pid]
        assert (rroot / "leftovers/old-run.json").exists() and child.poll() is None
        mod._note_host_findings(tmp_path, "full", {"host": "h", "remote_root": str(rroot)},
                                {"id": "new", "leftovers_alive": alive})
        assert "still alive" in capsys.readouterr().err
    finally:
        child.kill()


def test_leftover_with_mismatched_starttime_is_not_killed(tmp_path):
    rig = Rig(tmp_path)
    sleeper = subprocess.Popen(["sleep", "300"])
    try:
        (rig.rroot / "leftovers").mkdir(parents=True)
        (rig.rroot / "leftovers/old-run.json").write_text(json.dumps(
            {"id": "old-run", "pids": [{"pid": sleeper.pid, "starttime": "1", "uid": os.getuid(), "comm": "sleep"}]}))
        r = rig.run(*_py("print('ran')"))
        assert r.returncode == 0, r.stderr
        assert sleeper.poll() is None
        assert not (rig.rroot / "leftovers/old-run.json").exists()
    finally:
        sleeper.kill()


def test_without_proc_falls_back_to_group_kill_with_a_warning(tmp_path):
    r = _script(tmp_path, """
        lane._proc_table = lambda: None
        print(lane._reap_tree())
    """)
    assert r.stdout.strip() == "None", (r.stdout, r.stderr)


def test_zombie_descendant_is_not_a_survivor(tmp_path):
    r = _script(tmp_path, """
        import subprocess, time, json, os
        lane._set_subreaper()
        child = subprocess.Popen(["true"])
        time.sleep(0.5)
        t = time.monotonic()
        left = lane._reap_tree()
        gone = not os.path.exists(f"/proc/{child.pid}")
        print(json.dumps({"left": left, "s": time.monotonic() - t, "reaped": gone}))
    """)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["left"] == [] and out["s"] < 1 and out["reaped"], (r.stdout, r.stderr)


def test_reap_tree_with_registered_child_exited(tmp_path):
    """Round 2 B1: a registered child that already exited is skipped, never reaped behind
    its Popen's back (whose returncode would read 0)."""
    r = _script(tmp_path, """
        import subprocess, time, json
        lane._set_subreaper()
        child = subprocess.Popen(["sh", "-c", "exit 3"])
        with lane._LIVE["lock"]:
            lane._LIVE["procs"].add(child.pid)
        time.sleep(0.5)
        t = time.monotonic()
        left = lane._reap_tree()
        print(json.dumps({"left": left, "s": time.monotonic() - t, "rc": child.wait(timeout=5)}))
    """)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"left": [], "s": out["s"], "rc": 3} and out["s"] < 1, (r.stdout, r.stderr)


def test_reap_tree_is_serialised(tmp_path):
    r = _script(tmp_path, """
        import threading, time
        active, peak = [0], [0]
        def walk():
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            time.sleep(0.3)
            active[0] -= 1
            return []
        lane._reap_walk = walk
        ts = [threading.Thread(target=lane._reap_tree) for _ in range(3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        print(peak[0])
    """)
    assert r.stdout.strip() == "1", (r.stdout, r.stderr)


def test_runner_gets_its_grace_before_sigkill(tmp_path):
    runner = ["sh", "-c", 'trap \'echo graceful > "$HOME/grace"; exit 0\' TERM; "$@" & wait', "runner"]
    rig = Rig(tmp_path, lane={"runner": runner, "run_timeout": 8})
    r = rig.run("sleep", "120")
    assert r.returncode == 75, r.stderr
    assert (rig.home / "grace").exists()


def test_runner_that_changes_the_uid_is_refused(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("the fake runner reports uid 0")
    runner = ["sh", "-c", 'if [ "$1" = id ]; then echo 0; exit 0; fi; exec "$@"', "runner"]
    rig = Rig(tmp_path, lane={"runner": runner})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "ran" not in r.stdout, r.stderr
    assert "runs as uid 0" in r.stderr, r.stderr
    d = rig.doctor()
    assert d.returncode == 1 and "runs as uid 0" in d.stdout, d.stdout


# ------------------------------------------------------------------ T4 environment allowlist

_LOGIN = {"PYTEST_ADDOPTS": "-x", "MAKEFLAGS": "n", "PYTHONPATH": "/nowhere", "PYTEST_PLUGINS": "evil",
          "UV_PYTHON": "/usr/bin/python9", "RANDOM_X": "1"}


def test_login_env_never_reaches_the_command(tmp_path):
    rig = Rig(tmp_path, host_env=_LOGIN)
    r = rig.run(*_py("import os, json; print(json.dumps(sorted(os.environ)))"))
    assert r.returncode == 0, r.stderr
    names = json.loads(r.stdout.strip().splitlines()[-1])
    assert not set(_LOGIN) & set(names), names


def test_login_makeflags_n_does_not_reach_the_run(tmp_path):
    """(changed from v2.117 test_remote_env_makeflags_noop_refused) — the login's
    MAKEFLAGS reaches nothing; in `host_env` it is a configuration error (T1)."""
    rig = Rig(tmp_path, host_env={"MAKEFLAGS": "n"})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 0 and "ran" in r.stdout, r.stderr


def test_host_env_and_tilde_expansion_reach_the_command(tmp_path):
    rig = Rig(tmp_path, lane={"host_env": {"TOOLS": "~/tools:/opt/x", "KENNI_UV_PYTHON": "/usr/bin/python3"}})
    r = rig.run(*_py("import os; print(os.environ['TOOLS'], os.environ['KENNI_UV_PYTHON'], os.environ['PATH'])"))
    assert r.returncode == 0, r.stderr
    tools, kup, path = r.stdout.strip().splitlines()[-1].split()
    assert tools == f"{rig.home}/tools:/opt/x" and kup == "/usr/bin/python3"
    assert path == "/usr/local/bin:/usr/bin:/bin"


def test_checks_setup_and_command_share_one_env(tmp_path):
    rig = Rig(tmp_path, lane={"tools": ["echo tool=${LOGIN_ONLY:-none}"]}, host_env={"LOGIN_ONLY": "x"})
    r = rig.run("sh", "-c", "echo cmd=${LOGIN_ONLY:-none}")
    assert r.returncode == 0 and "cmd=none" in r.stdout, r.stderr
    assert ["echo tool=${LOGIN_ONLY:-none}", "0:tool=none"] in rig.cache()["tools"]


def test_doctor_probes_under_the_run_env(tmp_path):
    rig = Rig(tmp_path, lane={"tools": ["echo ${LOGIN_ONLY:-none} $PATH"]}, host_env={"LOGIN_ONLY": "x"})
    assert rig.run("true").returncode == 0
    fp = rig.cache()["fp"]
    d = rig.doctor()
    assert d.returncode == 0, d.stdout
    assert rig.cache()["fp"] == fp


def test_callers_env_does_not_move_the_fingerprint(tmp_path):
    rig = Rig(tmp_path, lane={"env": ["LANG"], "tools": ["echo lang=${LANG:-none}"]})
    assert rig.run("true", LANG="de_DE.UTF-8").returncode == 0
    fp = rig.cache()["fp"]
    assert rig.run("true", LANG="fr_FR.UTF-8").returncode == 0
    assert rig.cache()["fp"] == fp
    assert rig.doctor().returncode == 0 and rig.cache()["fp"] == fp


@pytest.mark.parametrize("where", ["login", "host_env"])
def test_login_pytest_plugins_cannot_reach_a_heal(tmp_path, where):
    """A pytest session on the host: the login's PYTEST_PLUGINS never loads; the same
    variables set through the lane's `host_env` do (the control: the test can see a load)."""
    plug = tmp_path / "evilplug"
    plug.mkdir()
    (plug / "evil.py").write_text("open(__import__('os').environ['HOME'] + '/evil-ran', 'w').write('x')\n")
    names = {"PYTHONPATH": str(plug), "PYTEST_PLUGINS": "evil"}
    lane = {"host_paths": [os.path.dirname(sys.executable), str(tmp_path)]}
    rig = Rig(tmp_path, host_env=names if where == "login" else None,
              lane={**lane, **({"host_env": names} if where == "host_env" else {})},
              ignore="out/\n.pytest_cache/\n__pycache__/\n")
    (rig.proj / "tq").mkdir()
    (rig.proj / "tq/test_q.py").write_text("def test_q():\n    pass\n")
    rig.commit("tq")
    r = rig.run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tq")
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout + r.stderr
    assert (rig.home / "evil-ran").exists() is (where == "host_env")


def test_login_sitecustomize_never_runs_in_the_wrapper_or_doctor(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        "import os\nopen(os.path.join(os.environ.get('HOME', '/nonexistent'), 'site-ran'), 'a').write('x')\n")
    rig = Rig(tmp_path, host_env={"PYTHONPATH": str(site)})
    assert rig.run("true").returncode == 0
    assert rig.doctor().returncode == 0
    assert not (rig.home / "site-ran").exists()


def test_host_env_certificate_env_name_is_env_75(tmp_path):
    rig = Rig(tmp_path, cfg={"certificate_env": ["PYTEST_ADDOPTS"]},
              lane={"host_env": {"PYTEST_ADDOPTS": "--deselect x"}})
    r = rig.run(*_py("print('ran')"))
    assert r.returncode == 75 and "PYTEST_ADDOPTS is set" in r.stderr, r.stderr


def test_certificate_env_via_spec_env_is_75_env(tmp_path):
    """Round 2 M3: a `certificate_env` name the caller sends through `env` is checked
    against the command's environment, not the wrapper's."""
    rig = Rig(tmp_path, cfg={"certificate_env": ["PYTEST_ADDOPTS"]}, lane={"env": ["PYTEST_ADDOPTS"]})
    r = rig.run(*_py("print('ran')"), PYTEST_ADDOPTS="--deselect x")
    assert r.returncode == 75 and "env:" in r.stderr and "PYTEST_ADDOPTS is set" in r.stderr, r.stderr


def test_here_path_reads_only_kept_env_names():
    """The wrapper starts under `env -i`: every variable the HERE path reads must be on
    the keep-list of the exec line (or set by the wrapper itself)."""
    mod = _lane_mod()
    line = mod._exec_env_words()
    for name in (*mod.LOGIN_KEEP, mod.CLOCK_ENV):
        assert name in line, name
    src = inspect.getsource(mod._run_remote)  # the exec line sets the wrapper's own names
    for name in ("HERE_ENV", "DIR_ENV", "POLICY_ENV"):
        assert "{" + name + "}=" in src, name
    assert "PYTHONPATH" not in line and "env -i" in line and "python3 -E -s" in mod._here_python()


# ------------------------------------------------------------------ T5 foreign paths


@pytest.mark.parametrize("cmd", [
    ["true", "--cov-report=json:/tmp/x.json"],
    ["sh", "-c", 'echo --outputFile="/tmp/t/x.json"'],
    ["cat", "/tmp/x"],
    ["env", "KENNI_X=/home/u/.tools/img", "true"],
    ["sh", "-c", "echo ${OUT:-/tmp/t}"],
    ["true", "@/tmp/args"],
    ["true", "-I/tmp/inc"],
    ["sh", "-c", 'echo "$OUT"/x'],
    ["true", "/usr/../tmp/x"],
    ["true", "/usrlocal/x"],
    ["true", "/dev/shm/x"],
    ["true", "/opt/x"],
    ["true", "../../x"],
    ["true", "/srv/tools-other/x"],
])
def test_foreign_absolute_path_refused(tmp_path, cmd):
    rig = Rig(tmp_path, lane={"host_paths": ["/srv/tools"]})
    r = rig.run(*cmd)
    assert r.returncode == 2 and not rig.calls(), r.stderr
    assert "outside the checkout" in r.stderr or "leaves the checkout" in r.stderr, r.stderr


def test_env_value_with_a_foreign_path_is_refused(tmp_path):
    rig = Rig(tmp_path, lane={"env": ["KENNI_OUT"]})
    r = rig.run("true", KENNI_OUT="/tmp/y")
    assert r.returncode == 2 and "env KENNI_OUT=/tmp/y" in r.stderr and not rig.calls(), r.stderr


def test_checkout_under_a_host_paths_prefix_is_still_local(tmp_path):
    """The checkout rule comes first: a host prefix that holds the checkout allows nothing in it."""
    rig = Rig(tmp_path, lane={"host_paths": [str(tmp_path)]})
    r = rig.run("cat", str(rig.proj / "README.md"))
    assert r.returncode == 2 and "local absolute path" in r.stderr and not rig.calls(), r.stderr


@pytest.mark.parametrize("word", [
    "/usr/bin/python3", "2>/dev/null", "https://example.org/a", "s/a/b/", "-I/usr/include", "/dev/null",
    "/dev/fd/3", "${PROCESS_LANE_OUT}/c.json", "$(pwd)/x", "$HOME/x", "/srv/tools/bin/x", "main..HEAD",
    "./a/../b",
])
def test_system_and_host_paths_allowed(tmp_path, word):
    mod = _lane_mod()
    root = tmp_path / "proj"
    assert mod._foreign_paths(root, ["sh", "-c", f"echo {word}"], {"host_paths": ["/srv/tools"]}, {}, root) is None


def test_allowed_paths_run_on_the_host(tmp_path):
    rig = Rig(tmp_path, lane={"host_paths": ["/srv/tools"]})
    r = rig.run("sh", "-c", "ls /srv/tools/x 2>/dev/null; echo ok")
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr


def test_stray_ignored_output_is_reported_not_75(tmp_path):
    rig = Rig(tmp_path, ignore=".reader-trace/\n__pycache__/\n")
    r = rig.run("sh", "-c", "mkdir -p .reader-trace __pycache__ && echo 1 > .reader-trace/x.json "
                            "&& echo 2 > __pycache__/y.pyc && exit 4")
    assert r.returncode == 4, r.stderr
    assert "ignored file(s) that stay on the host" in r.stderr and ".reader-trace/x.json" in r.stderr, r.stderr
    assert "__pycache__" not in r.stderr.split("stay on the host")[1].split("\n")[0]


def test_scratch_names_are_not_stray(tmp_path):
    rig = Rig(tmp_path, lane={"scratch": [".coverage*"]}, ignore=".coverage*\n")
    r = rig.run("sh", "-c", "echo 1 > .coverage.host")
    assert r.returncode == 0 and "stay on the host" not in r.stderr, r.stderr


# ------------------------------------------------------------------ T6 --out


def _out_run(rig, rel, *cmd, lane="full", **extra):
    argv = rig.lane_argv(*cmd, lane=lane)
    cut = argv.index("--")
    argv[cut:cut] = ["--out", rel]
    return subprocess.run(argv, cwd=rig.proj, env=rig.env(**extra), capture_output=True, text=True, timeout=120)


def _lane_json(rig, rel="out/run"):
    p = rig.proj / rel / ".lane.json"
    return json.loads(p.read_text()) if p.exists() else None


WRITE_OUT = 'echo "$PROCESS_LANE_OUT|$PROCESS_LANE_ROOT" > "$PROCESS_LANE_OUT/where.txt"'


def test_out_dir_comes_back_with_lane_json_root(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = _out_run(rig, "out/run", "sh", "-c", WRITE_OUT + "; exit 3")
    assert r.returncode == 3, r.stderr
    out, root = (rig.proj / "out/run/where.txt").read_text().strip().split("|")
    meta = _lane_json(rig)
    assert meta["root"] == root and out == root + "/out/run" and str(rig.rroot) in root
    assert meta["lane"] == "full" and meta["host"] == "fakehost" and meta["exit"] == 3 and meta["fp"] and meta["id"]


def test_out_dir_cleared_before_the_run(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    (rig.proj / "out/run").mkdir(parents=True)
    (rig.proj / "out/run/stale.txt").write_text("old\n")
    r = _out_run(rig, "out/run", "true")
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in (rig.proj / "out/run").iterdir()) == [".lane.json"]


def test_out_dir_empty_after_75(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    (rig.proj / "out/run").mkdir(parents=True)
    (rig.proj / "out/run/stale.txt").write_text("old\n")
    r = _out_run(rig, "out/run", "sh", "-c", WRITE_OUT + "; touch dirty-file")  # dirty tree: 75
    assert r.returncode == 75, r.stderr
    assert list((rig.proj / "out/run").iterdir()) == []


def test_lane_json_from_the_host_is_overwritten(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = _out_run(rig, "out/run", "sh", "-c", 'echo \'{"root": "forged"}\' > "$PROCESS_LANE_OUT/.lane.json"')
    assert r.returncode == 0, r.stderr
    assert _lane_json(rig)["root"] != "forged"


def test_host_cannot_make_lane_json_a_directory(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = _out_run(rig, "out/run", "sh", "-c", 'mkdir -p "$PROCESS_LANE_OUT/.lane.json/x" && '
                                             'echo y > "$PROCESS_LANE_OUT/.lane.json/x/f"')
    assert r.returncode == 0, r.stderr
    assert (rig.proj / "out/run/.lane.json").is_file() and _lane_json(rig)["exit"] == 0


def test_lane_json_root_is_the_hosts_resolved_root(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    link = rig.vm / "link"
    link.symlink_to(rig.rroot)
    rig.cfg["lanes"]["full"]["remote_root"] = str(link)
    rig.write_cfg()
    rig.commit()
    r = _out_run(rig, "out/run", "true")
    assert r.returncode == 0, r.stderr
    root = _lane_json(rig)["root"]
    assert root.startswith(os.path.realpath(rig.rroot) + "/") and "/link/" not in root, root


@pytest.mark.parametrize("rel, setup, why", [
    ("elsewhere/run", None, "strictly inside a declared `artifacts`"),
    ("out", None, "strictly inside a declared `artifacts`"),
    ("out/../x", None, "plain path"),
    ("/abs", None, "plain path"),
    ("out/.git/x", None, ".git"),
    ("out/run", "file", "no directory"),
    ("out/run", "link", "symlink"),
    ("out/run", "tracked", "tracked files"),
])
def test_out_refused(tmp_path, rel, setup, why):
    """M5.1/M5.2, B3: equal to an artifact root, outside one, a file, behind a symlink,
    with a tracked file inside — exit 2, nothing pushed."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    if setup == "file":
        (rig.proj / "out").mkdir()
        (rig.proj / "out/run").write_text("x")
    elif setup == "link":
        (tmp_path / "elsewhere").mkdir()
        (rig.proj / "out").symlink_to(tmp_path / "elsewhere")
    elif setup == "tracked":
        (rig.proj / "out/run").mkdir(parents=True)
        (rig.proj / "out/run/keep.txt").write_text("k")
        _git_add_force(rig, "out/run/keep.txt")
    r = _out_run(rig, rel, "true")
    assert r.returncode == 2 and why in r.stderr and not rig.calls(), r.stderr


def _git_add_force(rig, rel):
    subprocess.run(["git", "-C", str(rig.proj), "add", "-f", rel], check=True)
    rig.commit("tracked")


def test_out_not_ignored_refused(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]}, ignore="out/run/*\n!out/run/.lane.json\n")
    r = _out_run(rig, "out/run", "true")
    assert r.returncode == 2 and ".lane.json is not git-ignored" in r.stderr and not rig.calls(), r.stderr


def test_out_on_a_local_lane_same_contract(tmp_path):
    rig = Rig(tmp_path)
    (rig.proj / "out/run").mkdir(parents=True)
    (rig.proj / "out/run/stale.txt").write_text("old\n")
    r = _out_run(rig, "out/run", "sh", "-c", WRITE_OUT, lane="scoped",
                 PROCESS_LANE_OUT="/inherited", PROCESS_LANE_ROOT="/inherited")
    assert r.returncode == 0, r.stderr
    out, root = (rig.proj / "out/run/where.txt").read_text().strip().split("|")
    assert root == os.path.realpath(rig.proj) and out == str(rig.proj / "out/run")
    assert not (rig.proj / "out/run/stale.txt").exists()
    meta = _lane_json(rig)
    assert meta == {"root": root, "lane": "scoped", "host": None, "id": None, "fp": None, "exit": 0}


def test_local_lane_drops_inherited_out_vars(tmp_path):
    rig = Rig(tmp_path)
    r = subprocess.run(rig.lane_argv("sh", "-c", 'echo "[${PROCESS_LANE_OUT-unset}]"', lane="scoped"),
                       cwd=rig.proj, env=rig.env(PROCESS_LANE_OUT="/inherited"), capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and "[unset]" in r.stdout, (r.stdout, r.stderr)


# ------------------------------------------------------------------ T8 clean-up ledger


def _ledger(rig):
    p = rig.proj / ".git/process-lanes/remote/full.cleanup.json"
    return json.loads(p.read_text()) if p.exists() else None


def _lock_own_ref(ref):  # the #3179 shape: a stale ref lock makes `update-ref -d` fail
    return ('id=$(basename "$PWD"); repo=$(dirname "$(dirname "$PWD")")/repo.git; '
            f'touch "$repo/refs/lane/$id/{ref}.lock" 2>/dev/null || {{ mkdir -p "$repo/refs/lane/$id" && '
            f'touch "$repo/refs/lane/$id/{ref}.lock"; }}; echo "$id" > id.txt')


@pytest.mark.parametrize("ref", ["head", "base"])
def test_failed_cleanup_keeps_the_verdict(tmp_path, ref):
    """`base.lock` too: the check covers every ref of the run (M2.2)."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]}, ignore="out/\nid.txt\n")
    r = rig.run("sh", "-c", _lock_own_ref(ref))
    assert r.returncode == 0, r.stderr
    assert "clean-up owed" in r.stderr and "not the verdict" in r.stderr, r.stderr
    assert len(_ledger(rig)["owed"]) == 1


def test_next_run_removes_owed_runs_and_clears_cleanup_debt(tmp_path):
    rig = Rig(tmp_path, ignore="out/\nid.txt\n")
    assert rig.run("sh", "-c", _lock_own_ref("head")).returncode == 0
    (owed,) = _ledger(rig)["owed"]
    for lock in (rig.rroot / "repo.git/refs/lane" / owed).glob("*.lock"):
        lock.unlink()
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    ledger = _ledger(rig)
    assert ledger["owed"] == [] and owed not in rig.runs_left()
    assert "repo" in ledger
    assert not [x for x in rig.lane_refs() if owed in x]


def test_live_owed_run_stays_owed(tmp_path):
    import fcntl
    rig = Rig(tmp_path, ignore="out/\nid.txt\n")
    assert rig.run("sh", "-c", _lock_own_ref("head")).returncode == 0
    (owed,) = _ledger(rig)["owed"]
    ctl = rig.rroot / "runs" / f"{owed}.lane"
    ctl.mkdir(parents=True, exist_ok=True)
    with open(ctl / "alive", "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        assert rig.run("true").returncode == 0
    assert _ledger(rig)["owed"] == [owed]


def test_cleanup_findings_reads_only_the_ledger_and_grades(tmp_path):
    rig = Rig(tmp_path)
    mod = _lane_mod()
    folder = rig.proj / ".git/process-lanes/remote"
    folder.mkdir(parents=True)
    base = {"host": "h", "remote_root": "/r", "owed": [], "leftovers": [], "leftovers_alive": []}
    (folder / "a.cleanup.json").write_text(json.dumps({**base, "owed": ["x"]}))
    (folder / "b.cleanup.json").write_text(json.dumps({**base, "leftovers": [{"pid": 1}]}))
    (folder / "c.cleanup.json").write_text(json.dumps({**base, "leftovers_alive": [{"pid": 1}], "owed": ["y"]}))
    got = mod.cleanup_findings(rig.proj)
    assert [(f["what"], f["severity"]) for f in got] == [
        ("lane a on h: 1 run clean-up(s) owed", "low"),
        ("lane b on h: 1 leftover process(es) of a run survived its kill walk", "medium"),
        ("lane c on h: 1 leftover process(es) still alive after a later run's kill", "high")]
    assert [f["because"] for f in got] == [f"see `scripts/process/lane.py doctor --lane {x}`" for x in "abc"]
    assert all(f["kind"] == "lane-cleanup" for f in got) and not rig.calls()


def test_busy_report_keeps_leftovers(tmp_path, capsys):
    rig = Rig(tmp_path)
    mod = _lane_mod()
    spec = {"host": "h", "remote_root": "/r"}
    mod._ledger_update(rig.proj, "full", spec, lambda rec: rec["leftovers"].append({"pid": 5}))
    mod._note_host_findings(rig.proj, "full", spec, {"state": "busy", "id": "x"})
    assert _ledger(rig)["leftovers"] == [{"pid": 5}]
    mod._note_host_findings(rig.proj, "full", spec, {"state": "ran", "id": "x", "leftovers_alive": []})
    assert _ledger(rig) is None


def test_concurrent_runs_merge_owed_ids(tmp_path):
    import threading
    rig = Rig(tmp_path)
    mod = _lane_mod()
    spec = {"host": "h", "remote_root": "/r"}

    def add(i):
        def change(rec):
            seen = list(rec["owed"])
            time.sleep(0.05)  # a lost update without the lock
            rec["owed"] = [*seen, f"{i:012x}-20261201000000-{i}"]
        mod._ledger_update(rig.proj, "full", spec, change)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(_ledger(rig)["owed"]) == 8


def test_owed_is_capped_and_sent_in_slices(tmp_path):
    rig = Rig(tmp_path)
    mod = _lane_mod()
    spec = {"host": HOST_NAME, "remote_root": str(rig.rroot)}
    ids = [f"{i:012x}-20261201000000-{i}" for i in range(3000)]
    mod._ledger_update(rig.proj, "full", spec, lambda rec: rec["owed"].extend(ids))
    assert len(_ledger(rig)["owed"]) == mod.OWED_KEEP_MAX
    assert len(mod._owed_to_send(rig.proj, "full", spec)) == mod.OWED_SEND_MAX
    r = rig.run("true")
    assert r.returncode == 0, r.stderr
    assert len(_ledger(rig)["owed"]) == mod.OWED_KEEP_MAX - mod.OWED_SEND_MAX  # already gone: drained


def test_host_refuses_malformed_owed_ids_and_reports_gone_ones(tmp_path):
    mod = _lane_mod()
    rroot = tmp_path / "root"
    subprocess.run(["git", "init", "-q", "--bare", str(rroot / "repo.git")], check=True)
    (rroot / "runs").mkdir()
    gone = "0123456789ab-20261201000000-1"
    assert mod._host_clean_owed(rroot, ["../repo.git", "..", "x/../../repo.git", gone]) == [gone]
    assert (rroot / "repo.git/HEAD").is_file()


# ------------------------------------------------------------------ T9 doctor


def _doctor_with(rig, **cfg):
    if cfg:
        rig.cfg.update(cfg)
        rig.write_cfg()
        rig.commit()
    return rig.doctor()


def test_doctor_flags_a_whole_suite_wrap(tmp_path):
    rig = Rig(tmp_path)
    d = _doctor_with(rig, merge_suite="python3 scripts/process/lane.py run --lane full -- make test-merge")
    assert "wraps `lane.py run`" in d.stdout and "route each stage" in d.stdout, d.stdout


def test_doctor_no_hint_for_per_stage_merge_suite(tmp_path):
    rig = Rig(tmp_path)
    d = _doctor_with(rig, merge_suite="make test-merge")
    assert "wraps `lane.py run`" not in d.stdout and d.returncode == 0, d.stdout


def test_doctor_checks_the_runner(tmp_path):
    rig = Rig(tmp_path, lane={"runner": ["env"]})
    d = rig.doctor()
    assert d.returncode == 0 and "✓ runner `env` runs as the wrapper's uid" in d.stdout, d.stdout


@pytest.mark.parametrize("cfg, run_timeout, failed", [
    ({"merge_suite_timeout": 1000}, 900, True),
    ({}, 3500, True),            # M4.2: an omitted suite timeout is the default 3600 s
    ({}, 3000, False),
])
def test_doctor_flags_run_timeout_above_suite_budget(tmp_path, cfg, run_timeout, failed):
    rig = Rig(tmp_path, lane={"run_timeout": run_timeout})
    d = _doctor_with(rig, **cfg)
    assert ("✗ run_timeout" in d.stdout) is failed and (d.returncode == 1) is failed, d.stdout


def test_doctor_budget_default_is_the_trains(tmp_path):
    import importlib
    import sys as _sys
    _sys.path.insert(0, str(PROC))
    try:
        train = importlib.import_module("train")
    finally:
        _sys.path.remove(str(PROC))
    assert _lane_mod().DEFAULT_MERGE_SUITE_TIMEOUT_S == train.DEFAULT_SUITE_TIMEOUT


def test_doctor_hints_a_suite_timeout_below_the_reserve(tmp_path):
    rig = Rig(tmp_path)
    d = _doctor_with(rig, merge_suite_timeout=150)
    assert d.returncode == 0 and "· hint: merge_suite_timeout 150 s leaves no room" in d.stdout, d.stdout


def test_doctor_lists_live_leftovers_read_only(tmp_path):
    rig = Rig(tmp_path)
    folder = rig.rroot / "leftovers"
    folder.mkdir(parents=True)
    me = {"pid": os.getpid(), "starttime": _starttime(os.getpid())}
    (folder / "r1.json").write_text(json.dumps({"id": "r1", "pids": [me]}))
    (folder / "r2.json").write_text(json.dumps({"id": "r2", "pids": [{"pid": os.getpid(), "starttime": "1"}]}))
    before = {p.name: p.read_text() for p in folder.iterdir()}
    d = rig.doctor()
    assert d.returncode == 1 and f"run r1 pid {os.getpid()}" in d.stdout and "run r2" not in d.stdout, d.stdout
    assert {p.name: p.read_text() for p in folder.iterdir()} == before


# ------------------------------------------------------------------ deadline paths (code review prep)
# Timing: each deadline sits ≥ 15 s past the work it must not cut, or the test waits on a
# state (a file, a zombie) instead of a clock — a loaded host makes them slower, not red.


def test_deadline_during_setup_kills_setup(tmp_path):
    rig = Rig(tmp_path, lane={"run_timeout": 25, "setup": ["sh", "-c", 'echo $$ > "$HOME/setup.pid"; sleep 600']})
    r = rig.run("echo", "never")
    assert r.returncode == 75 and "deadline: setup" in r.stderr and "never" not in r.stdout, r.stderr
    assert _wait_dead(_pid_from(rig.home / "setup.pid"), 5)


def test_deadline_during_git_status_is_not_read_as_clean(tmp_path):
    """A3: the timer fires while `_dirty`'s registered `git status` runs; that git answers
    the TERM with exit 0 and no output — "clean" — yet the wrapper never reads it."""
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text('#!/bin/sh\necho started > "$MARK"\ntrap \'exit 0\' TERM\nsleep 30 &\nwait\n')
    (fake / "git").chmod(0o755)
    r = _script(tmp_path, f"""
        import os, threading, time
        os.environ["PATH"] = {str(fake)!r} + os.pathsep + os.environ["PATH"]
        os.environ["MARK"] = {str(tmp_path / "mark")!r}
        def fire():
            while not os.path.exists(os.environ["MARK"]):
                time.sleep(0.05)
            lane._end("deadline")
        threading.Thread(target=fire, daemon=True).start()
        print("verdict", repr(lane._dirty(lane.Path("."))), flush=True)
    """)
    assert r.returncode == 75 and "verdict" not in r.stdout, (r.stdout, r.stderr)


def test_reap_never_steals_a_live_popen_child(tmp_path):
    """A3/B1: a registered child that exited (a zombie) keeps its exit code for its Popen
    when the kill walk's zombie reaping runs meanwhile."""
    r = _script(tmp_path, """
        import subprocess, time
        proc = subprocess.Popen(["sh", "-c", "exit 7"])
        lane._LIVE["procs"].add(proc.pid)
        while lane._proc_stat(proc.pid)["state"] != "Z":
            time.sleep(0.02)
        for _ in range(3):
            lane._reap_zombies(lane._proc_table())
        print("rc", proc.wait(), flush=True)
    """)
    assert "rc 7" in r.stdout, (r.stdout, r.stderr)


def test_fetch_past_the_suite_deadline_is_75_lost_at_fetch(tmp_path, monkeypatch, capsys):
    """The fetch's timeout is what is left of the suite's budget: a fetch that never answers
    ends 75 `lost at fetch: deadline` before the caller's kill, never a later read."""
    rig = Rig(tmp_path)
    suite = time.time() + 3600
    mod, run = _in_process(rig, monkeypatch, "sh", "-c", "exit 3", FAKESSH_STALL="report.json art gitdir",
                           PROCESS_SUITE_DEADLINE=repr(suite))
    monkeypatch.setattr(mod, "FETCH_MARGIN_S", 3600 - 20.0)  # 20 s of the suite's budget left for the run + fetch
    assert run() == 75
    assert "lost at fetch: deadline" in capsys.readouterr().err
    assert time.time() < suite - (3600 - 20.0) + 10


def test_result_before_deadline_counts_even_if_fetch_is_slow_within_budget(tmp_path):
    """The command ended before its run deadline; the fetch lands after it, inside the
    suite's budget: the measured exit stands."""
    rig = Rig(tmp_path, lane={"run_timeout": 15})
    r = rig.run("sh", "-c", "exit 3", FAKESSH_SLOW="report.json art gitdir:17",
                PROCESS_SUITE_DEADLINE=repr(time.time() + 3600))
    assert r.returncode == 3, r.stderr
    assert "deadline" not in r.stderr, r.stderr


def test_make_k_second_stage_gives_up_at_once(tmp_path):
    """Two lane calls under `make -k`: the first spends the suite's budget (75 deadline),
    the second sees less than the reserve and gives up before the hold — no push."""
    rig = Rig(tmp_path, ignore="out/\nt1\nt2\n")
    lane = f"{sys.executable} scripts/process/lane.py run --lane full --"
    deadline = time.time() + mod_reserve() + 20
    # stage one may end a moment before deadline - reserve; stage two starts strictly after it
    past = f"{sys.executable} -c 'import time; time.sleep(max(0, {deadline - mod_reserve() + 0.5!r} - time.time()))'"
    (rig.proj / "Makefile").write_text(
        f"all: one two\none:\n\t{lane} sleep 600\ntwo:\n\t{past}; date +%s.%N > t1; {lane} true; rc=$$?; "
        f"date +%s.%N > t2; exit $$rc\n")
    rig.commit("make")
    r = subprocess.run(["make", "-k", "all"], cwd=rig.proj, capture_output=True, text=True, timeout=300,
                       env=rig.env(PROCESS_SUITE_DEADLINE=repr(deadline)))
    assert r.returncode != 0
    assert r.stderr.count("deadline:") >= 2 and "below the lane's reserve" in r.stderr, r.stderr
    pushes = [c for c in rig.calls() if "git-receive-pack" in c["command"]]
    assert len(pushes) == 1, pushes
    took = float((rig.proj / "t2").read_text()) - float((rig.proj / "t1").read_text())
    assert took < 5, took


def mod_reserve() -> float:
    return _lane_mod().RESERVE_S


# ------------------------------------------------------------------ code review round 1


@pytest.mark.parametrize("word", [
    "{root}/x:/usr/bin", "/usr/bin:{root}/x", "PATH=/usr/bin:/tmp/x", "/{root}/t", "//host/x",
    "make -C{root}", "--foo=/usr/x=/tmp/o", "cc -c/tmp/o", "{link}", "--x={link}/a",
    # code review round 2: a glued option of more than one letter
    "cc -isystem{root}/inc", "make -kC{root}", "pytest -qc{root}/x.ini", "make -sC{root} t", "true;-C{root}",
    "cc -isystem/tmp/inc", "(-C{root})", "a&&-kC{root}", "tar -cf{root}/a.tar",
])
def test_foreign_path_bypasses_refused(tmp_path, word):
    mod = _lane_mod()
    root = tmp_path / "proj"
    root.mkdir()
    link = tmp_path / "lnk"
    link.symlink_to(root)
    w = word.format(root=root, link=link)
    assert mod._foreign_paths(root, ["sh", "-c", w], {}, {}, root) is not None, w


@pytest.mark.parametrize("word", ["-isystem{root}/inc", "-kC{root}", "-qc{root}/x.ini", "-isystem/tmp/inc"])
def test_glued_multi_letter_option_word_refused(tmp_path, word):
    """The same glued options as plain argv words, not inside a `sh -c` text."""
    mod = _lane_mod()
    root = tmp_path / "proj"
    root.mkdir()
    w = word.format(root=root)
    assert mod._foreign_paths(root, ["tool", w], {}, {}, root) is not None, w


@pytest.mark.parametrize("word", ["-isystem/usr/include", "-kC/usr/src", "a-b/c", "x-y/z", "--url=https://h/p",
                                  "-qc ci/x.ini"])
def test_glued_multi_letter_option_allowed(tmp_path, word):
    mod = _lane_mod()
    root = tmp_path / "proj"
    root.mkdir()
    assert mod._foreign_paths(root, ["sh", "-c", f"tool {word}"], {}, {}, root) is None, word


def test_out_refused_when_git_cannot_list_tracked_files(tmp_path, monkeypatch):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    mod = _lane_mod()
    real = mod._registered

    def broken(argv, **kw):
        if "ls-files" in argv:
            raise subprocess.TimeoutExpired(argv, 5)
        return real(argv, **kw)
    monkeypatch.setattr(mod, "_registered", broken)
    assert "cannot list" in mod._out_problem(rig.proj, rig.cfg["lanes"]["full"], "out/run")
    monkeypatch.setattr(mod, "_registered", lambda argv, **kw: (128, b"", b"fatal") if "ls-files" in argv
                        else real(argv, **kw))
    assert "cannot list" in mod._out_problem(rig.proj, rig.cfg["lanes"]["full"], "out/run")


def test_stale_lane_json_is_gone_after_an_early_75(tmp_path):
    import fcntl
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    assert _out_run(rig, "out/run", "true").returncode == 0 and _lane_json(rig)
    r = _out_run(rig, "out/run", "true", PROCESS_SUITE_DEADLINE=repr(time.time() + 10))  # spent: below the reserve
    assert r.returncode == 75 and _lane_json(rig) is None, r.stderr
    assert _out_run(rig, "out/run", "true").returncode == 0 and _lane_json(rig)
    rig.local_lanes.mkdir(exist_ok=True)
    with open(rig.local_lanes / "test-lane-full.lock", "a+") as fh:  # the local queue is busy
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        argv = rig.lane_argv("true", wait=0)
        cut = argv.index("--")
        argv[cut:cut] = ["--out", "out/run"]
        r = subprocess.run(argv, cwd=rig.proj, env=rig.env(), capture_output=True, text=True, timeout=60)
    assert r.returncode == 75 and _lane_json(rig) is None, r.stderr


def test_malformed_deadline_exit2_keeps_lane_json(tmp_path):
    """Code review round 2: an exit 2 (nothing ran, nothing queued) leaves the last
    run's record alone — only a 75 drops it."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    assert _out_run(rig, "out/run", "true").returncode == 0
    before = _lane_json(rig)
    assert before
    r = _out_run(rig, "out/run", "true", PROCESS_SUITE_DEADLINE="abc")
    assert r.returncode == 2 and _lane_json(rig) == before, r.stderr


def test_lane_json_gone_after_busy_75_even_if_a_holder_wrote_it(tmp_path):
    """Code review round 2: the holder of the lane writes `.lane.json` while this run
    queues; this run gives up (75) — the file it leaves must not read as its own."""
    import fcntl
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    rig.local_lanes.mkdir(exist_ok=True)
    (rig.proj / "out/run").mkdir(parents=True, exist_ok=True)
    with open(rig.local_lanes / "test-lane-full.lock", "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        argv = rig.lane_argv("true", wait=3)
        cut = argv.index("--")
        argv[cut:cut] = ["--out", "out/run"]
        waiter = subprocess.Popen(argv, cwd=rig.proj, env=rig.env(), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        time.sleep(1.0)  # the waiter is queued; the holder records its own run
        (rig.proj / "out/run/.lane.json").write_text(json.dumps({"exit": 0, "lane": "full"}))
        _out, err = waiter.communicate(timeout=60)
    assert waiter.returncode == 75 and _lane_json(rig) is None, err


def test_deadline_survivor_is_recorded_and_swept_next(tmp_path):
    """A survivor of a deadline's (or a cancel's) kill walk goes to `leftovers/<id>.json`,
    and the next run's sweep ends it (code review round 1, Neon 4)."""
    rroot = tmp_path / "root"
    rroot.mkdir()
    r = _script(tmp_path, f"""
        import subprocess, time
        from pathlib import Path
        child = subprocess.Popen(["setsid", "sleep", "300"], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while lane._proc_stat(child.pid) is None:
            time.sleep(0.02)
        st = lane._proc_stat(child.pid)["starttime"]
        lane._reap_tree = lambda: [{{"pid": child.pid, "starttime": st, "uid": 0, "comm": "sleep"}}]
        print("pid", child.pid, flush=True)
        lane._end("deadline", lane._left_writer(Path({str(rroot)!r}), "rid", lambda left: print("report", flush=True)))
    """)
    assert r.returncode == 75 and "report" in r.stdout, (r.stdout, r.stderr)
    pid = int(r.stdout.split()[1])
    try:
        rec = json.loads((rroot / "leftovers/rid.json").read_text())
        assert [e["pid"] for e in rec["pids"]] == [pid]
        mod = _lane_mod()
        assert mod._host_sweep_leftovers(rroot) == []
        assert _wait_dead(pid, 10) and not (rroot / "leftovers/rid.json").exists()
    finally:
        with contextlib.suppress(OSError):
            os.kill(pid, 9)
    src = inspect.getsource(_lane_mod()._here_remote)
    assert src.count("_left_writer(rroot, run_id") == 2  # the deadline and the cancel


def test_heal_env_keeps_the_runs_pythonpath(tmp_path, monkeypatch):
    mod = _lane_mod()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setenv("PYTHONPATH", "/wrapper/only")
    env = mod._heal_env(tmp_path, {"dir": "merge-suite/heal-x/rerun", "plugin_local": "/local/plugin"},
                        "/host/env/lib:/local/plugin")
    parts = env["PYTHONPATH"].split(os.pathsep)
    assert parts[0].endswith("heal_plugin") and parts[1:] == ["/host/env/lib"], parts
