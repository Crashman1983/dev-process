"""Remote lane handoff, deadlines and caller verdicts over the fake SSH host."""
import errno
import json
import re
import shlex
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from test_lane_host_v2118 import _in_process
from test_lane_remote import PROC, Rig, _hold_host_lock, _hold_local_lock, _lane_mod, _wait_for


def _run(rig, *cmd, wait=None, options=(), timeout_s=30, **env):
    argv = rig.lane_argv(*cmd, wait=wait)
    separator = argv.index("--")
    argv[separator:separator] = options
    return subprocess.run(argv, cwd=rig.proj, env=rig.env(**env), capture_output=True,
                          text=True, timeout=timeout_s)


def _timeout(seconds):
    return ("--timeout", str(seconds))


def _artifact(rig, name):
    return json.loads((rig.proj / "out" / name).read_text())


_SLOT_LINE = 'mkdir -p out; printf "%s %s\n" "$PROCESS_LANE_SLOT" "$PROCESS_LANE_RESOURCE"'
_NOTICE = "runs here, on this host's CPU"


def test_setup_preflight_and_command_see_their_slot(tmp_path):
    checks = [
        ["sh", "-ec", 'test -n "$PROCESS_LANE_HELD"; test "$PROCESS_LANE_REMOTE_RUN" = full; '
         + _SLOT_LINE + f" >> out/slots.txt; echo {phase} >> out/phases"]
        for phase in ("preflight", "setup", "command")
    ]
    rig = Rig(tmp_path, lane={"slots": 2, "resources": ["a", "b"], "artifacts": ["out"], "setup": checks[1]},
              cfg={"preflight": checks[0]})
    r = _run(rig, *checks[2])
    assert r.returncode == 0, r.stderr
    assert (rig.proj / "out/slots.txt").read_text().splitlines() == ["0 a"] * 3
    assert (rig.proj / "out/phases").read_text().splitlines() == ["preflight", "setup", "command"]


@pytest.mark.parametrize("lane,expected", [({"resources": ["a"]}, ["0", "a"]), ({}, [None, None])])
def test_one_resource_lane_is_slot_mode_and_plain_lanes_have_none(tmp_path, lane, expected):
    rig = Rig(tmp_path, lane={**lane, "artifacts": ["out"]},
              host_env={"PROCESS_LANE_SLOT": "host-spoof", "PROCESS_LANE_RESOURCE": "host-spoof"})
    r = _run(rig, "python3", "-c",
             "import json, os, pathlib; pathlib.Path('out').mkdir(); "
             "pathlib.Path('out/where.json').write_text(json.dumps("
             "[os.environ.get('PROCESS_LANE_' + name) for name in ('SLOT', 'RESOURCE')]))",
             PROCESS_LANE_SLOT="caller-spoof", PROCESS_LANE_RESOURCE="caller-spoof")
    assert r.returncode == 0, r.stderr
    assert _artifact(rig, "where.json") == expected


def test_two_holders_get_distinct_slots(tmp_path):
    rig = Rig(tmp_path, lane={"slots": 2, "resources": ["a", "b"], "artifacts": ["out"]})
    command = '''
import json, os, pathlib, sys, time
name = sys.argv[1]
home = pathlib.Path.home()
start = time.time()
(home / name).touch()
until = time.monotonic() + 20
while not (home / "release").exists() and time.monotonic() < until:
    time.sleep(0.05)
out = pathlib.Path("out")
out.mkdir()
(out / name).write_text(json.dumps([os.environ.get("PROCESS_LANE_SLOT"),
                                    os.environ.get("PROCESS_LANE_RESOURCE"), start, time.time()]))
'''
    jobs = [subprocess.Popen(rig.lane_argv("python3", "-c", command, name), cwd=rig.proj, env=rig.env(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for name in ("first.json", "second.json")]
    try:
        assert _wait_for(lambda: all((rig.home / name).exists() for name in ("first.json", "second.json")))
        third = _run(rig, "true", wait=1)
        assert third.returncode == 75, third.stderr
    finally:
        (rig.home / "release").touch()
        for job in jobs:
            try:
                _, err = job.communicate(timeout=25)
            except subprocess.TimeoutExpired:
                job.kill()
                job.communicate()
                raise
            assert job.returncode == 0, err
    rows = [_artifact(rig, name) for name in ("first.json", "second.json")]
    assert {(slot, resource) for slot, resource, _, _ in rows} == {("0", "a"), ("1", "b")}
    assert max(row[2] for row in rows) < min(row[3] for row in rows)


def _nested(lane, *cmd):
    return ["python3", "scripts/process/lane.py", "run", "--lane", lane, "--", *cmd]


def test_nested_same_lane_passes_through(tmp_path):
    rig = Rig(tmp_path, lane={"wait": 3600, "run_timeout": 60, "artifacts": ["out"]})
    r = _run(rig, *_nested("full", "python3", "-c",
                           "import json, os, pathlib; pathlib.Path('out').mkdir(); "
                           "pathlib.Path('out/where.json').write_text(json.dumps(os.getcwd()))"))
    assert r.returncode == 0, r.stderr
    assert str(rig.rroot / "runs") in _artifact(rig, "where.json")
    assert _NOTICE not in r.stderr


def test_nested_same_lane_timeout_uses_the_outer_remote_deadline(tmp_path):
    rig = Rig(tmp_path)
    r = _run(rig, "python3", "scripts/process/lane.py", "run", "--lane", "full",
             *_timeout(0.01), "--", "echo", "nested-on-host", options=_timeout(60))
    assert r.returncode == 0 and "nested-on-host" in r.stdout, r.stderr
    assert "the outer remote run controls the deadline" in r.stderr
    assert "only applies to remote execution" not in r.stderr


def test_nested_other_remote_lane_is_refused(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    rig.cfg["lanes"]["gpu"] = {"host": "other", "remote_root": "/srv/gpu", "require": ["false"]}
    rig.write_cfg()
    rig.commit()
    r = _run(rig, *_nested("gpu", "sh", "-c", "mkdir -p out; touch out/gpu-ran"))
    assert r.returncode == 2, r.stderr
    assert "already runs on remote lane full" in r.stderr
    assert not (rig.proj / "out/gpu-ran").exists()
    assert all(call["host"] != "other" for call in rig.calls())


def test_nested_local_lane_still_runs(tmp_path):
    rig = Rig(tmp_path)
    r = _run(rig, *_nested("scoped", "echo", "local-on-host"))
    assert r.returncode == 0 and "local-on-host" in r.stdout, r.stderr


def test_host_run_marker_is_reserved(tmp_path):
    rig = Rig(tmp_path, lane={"env": ["PROCESS_LANE_REMOTE_RUN"]})
    r = _run(rig, "true")
    assert r.returncode == 2 and "reserved" in r.stderr, r.stderr
    assert rig.calls() == []


def test_an_unrelated_host_preflight_refusal_is_75(tmp_path):
    rig = Rig(tmp_path, cfg={"stacks": {"other": {
        "paths": ["other/"], "runner": ["echo", "{paths}"], "full": ["true"],
        "preflight": ["sh", "-c", "exit 3"],
    }}})
    r = _run(rig, "echo", "not-reached")
    assert r.returncode == 75 and "env: preflight of other" in r.stderr, r.stderr
    assert "not-reached" not in r.stdout


def test_run_timeout_starts_at_the_host(tmp_path):
    rig = Rig(tmp_path, lane={"run_timeout": 2})
    holder = _hold_local_lock(rig, 15)
    try:
        # Both caller phases outlast the host budget, with separate headroom
        # for the host's clone, checks, command, and collection.
        r = _run(rig, "echo", "measured", wait=60, options=_timeout(12),
                 FAKESSH_PUSH_DELAY="14", timeout_s=65)
    finally:
        holder.kill()
        holder.wait()
    assert r.returncode == 0 and "measured" in r.stdout, r.stderr


@pytest.mark.parametrize("timeout,status", [(25, 0), (12, 75)])
def test_timeout_option_sets_this_calls_budget(tmp_path, timeout, status):
    rig = Rig(tmp_path, lane={"run_timeout": 2})
    r = _run(rig, "sh", "-c", "echo started; sleep 15", options=_timeout(timeout), timeout_s=40)
    assert r.returncode == status, r.stderr
    assert "started" in r.stdout
    if status == 75:
        assert "deadline: command" in r.stderr


def test_explicit_timeout_arms_watchdog_on_a_hung_link(tmp_path, monkeypatch, capsys):
    rig = Rig(tmp_path)
    mod, _ = _in_process(rig, monkeypatch, FAKESSH_STALL="--remote-dir")
    monkeypatch.setattr(mod, "LINK_GRACE_S", 1.0)
    popen = subprocess.Popen

    def bounded_popen(argv, *args, **kwargs):
        proc = popen(argv, *args, **kwargs)
        if "--remote-dir" in argv[-1]:
            wait = proc.wait

            def bounded_wait(timeout=None):
                try:
                    return wait(timeout=10 if timeout is None else timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    wait()
                    raise

            proc.wait = bounded_wait
        return proc

    monkeypatch.setattr(mod.subprocess, "Popen", bounded_popen)
    assert mod.main(["run", "--lane", "full", "--timeout", "1.5", "--", "true"]) == 75
    assert "deadline: link — no answer 1 s" in capsys.readouterr().err


def test_fractional_timeout_counts_host_bootstrap(tmp_path):
    rig = Rig(tmp_path)
    r = _run(rig, "echo", "not-reached", options=_timeout(0.5), FAKESSH_SLOW_CLONE="2")
    assert r.returncode == 75 and "deadline:" in r.stderr, r.stderr
    assert "not-reached" not in r.stdout
    (execution,) = [call["command"] for call in rig.calls() if "--remote-dir" in call["command"]]
    assert "--timeout=0.5 " in execution


@pytest.mark.parametrize("value", ["0", "-1", "inf", "nan", "seconds"])
def test_invalid_timeout_is_refused_before_transport(tmp_path, value):
    rig = Rig(tmp_path)
    r = _run(rig, "true", options=_timeout(value))
    assert r.returncode == 2 and "positive finite" in r.stderr, r.stderr
    assert rig.calls() == []


@pytest.mark.parametrize("lane,here", [("scoped", ""), ("full", "1")])
def test_timeout_is_accepted_on_local_runs(tmp_path, lane, here):
    rig = Rig(tmp_path)
    r = _run(rig, "echo", "local", options=(*_timeout(0.01), "--lane", lane), PROCESS_LANE_HERE=here)
    assert r.returncode == 0 and "local" in r.stdout, r.stderr
    assert rig.calls() == []
    assert "only applies to remote execution" in r.stderr


@pytest.mark.parametrize("queued", [True, False])
def test_suite_deadline_still_caps_queue_and_run(tmp_path, queued):
    rig = Rig(tmp_path)
    holder = _hold_local_lock(rig, 30) if queued else None
    budget = 8 if queued else 15
    try:
        r = _run(rig, "sh", "-c", "echo entered; sleep 35", options=_timeout(3600),
                 PROCESS_SUITE_DEADLINE=str(time.time() + _lane_mod().RESERVE_S + budget))
    finally:
        if holder:
            holder.kill()
            holder.wait()
    assert r.returncode == 75, r.stderr
    if queued:
        assert "deadline: queue" in r.stderr
        assert rig.calls() == []
    else:
        assert "deadline: command" in r.stderr and "entered" in r.stdout


def test_suite_deadline_caps_push_with_explicit_timeout(tmp_path):
    rig = Rig(tmp_path)
    r = _run(rig, "true", wait=0, options=_timeout(3600), FAKESSH_PUSH_DELAY="30",
             PROCESS_SUITE_DEADLINE=str(time.time() + _lane_mod().RESERVE_S + 10))
    assert r.returncode == 75 and "deadline: push" in r.stderr, r.stderr
    assert not any("--remote-dir" in call["command"] for call in rig.calls())


def test_doctor_run_timeout_rule_unchanged(tmp_path):
    rig = Rig(tmp_path, lane={"run_timeout": 300}, cfg={"merge_suite_timeout": 400})
    r = rig.doctor()
    assert r.returncode == 1 and "run_timeout 300 s ≥ merge_suite_timeout 400 s" in r.stdout


def test_host_busy_names_the_way_out(tmp_path):
    rig = Rig(tmp_path)
    holder = _hold_host_lock(rig)
    marker = tmp_path / "abort"
    marker.touch()
    try:
        r = _run(rig, "true", wait=0, PROCESS_SUITE_ABORT=str(marker))
    finally:
        holder.kill()
        holder.wait()
    assert r.returncode == 75, r.stderr
    assert "→" in r.stderr and "PROCESS_LANE_HERE=1" in r.stderr
    (line,) = marker.read_text().splitlines()
    assert "remote fakehost held by pid" in line and "→" not in line


def test_lost_at_push_names_doctor(tmp_path):
    rig = Rig(tmp_path, lane={"remote_root": str(tmp_path / "absent")})
    r = _run(rig, "true")
    assert r.returncode == 75 and "lost at push" in r.stderr, r.stderr
    assert "lane.py doctor --lane full" in r.stderr


def test_here_prints_one_notice(tmp_path):
    rig = Rig(tmp_path)
    r = _run(rig, "true", PROCESS_LANE_HERE="1")
    assert r.returncode == 0, r.stderr
    assert r.stderr.count(_NOTICE) == 1
    assert "evidence is keyed as local" in r.stderr
    assert rig.calls() == []


def test_invalid_here_output_does_not_announce_a_run(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    r = _run(rig, "echo", "not-reached", options=("--out", "undeclared"), PROCESS_LANE_HERE="1")
    assert r.returncode == 2 and "--out" in r.stderr, r.stderr
    assert _NOTICE not in r.stderr
    assert "not-reached" not in r.stdout and rig.calls() == []


@pytest.mark.parametrize("old_cache", [False, True])
def test_install_rollback_uses_only_a_local_backup(tmp_path, monkeypatch, old_cache):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    mod = _lane_mod()
    cache = mod.cache_path(rig.proj, "full")
    cache.parent.mkdir(parents=True)
    before = b'{"fp":"before"}\n'
    if old_cache:
        cache.write_bytes(before)

    got = tmp_path / "fetched"
    (got / "art/out").mkdir(parents=True)
    (got / "art/out/file").write_text("remote")
    (got / "previous-fingerprint").write_text("unmanifested archive content")
    replace = mod.os.replace

    def replace_on_same_filesystem(src, dst):
        if old_cache and dst == cache and got in Path(src).parents:
            raise OSError(errno.EXDEV, "cross-device rename")
        if dst == rig.proj / "out/file":
            raise OSError("artifacts cannot be published")
        return replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", replace_on_same_filesystem)
    problem = mod._install_remote_result(rig.proj, "full", rig.cfg["lanes"]["full"], None, got,
                                         None, "new-fingerprint", [])
    assert problem and "artifacts cannot be published" in problem
    if old_cache:
        assert cache.read_bytes() == before
    else:
        assert not cache.exists()


def test_artifact_validation_precedes_fingerprint_publication(tmp_path, monkeypatch):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    mod = _lane_mod()
    spec = rig.cfg["lanes"]["full"]
    assert mod._write_cache(rig.proj, "full", spec, "previous", [])
    got = tmp_path / "fetched"
    (got / "art/out").mkdir(parents=True)
    (got / "art/out/file").write_text("remote")
    (rig.proj / "out/file").mkdir(parents=True)
    observed = []
    git_rc = mod._git_rc

    def observe_validation(*args):
        observed.append(rig.cache()["fp"])
        return git_rc(*args)

    monkeypatch.setattr(mod, "_git_rc", observe_validation)
    problem = mod._install_remote_result(rig.proj, "full", spec, None, got, None, "new-fp", [])
    assert problem == "out/file would land on a directory"
    assert observed and set(observed) == {"previous"}
    assert rig.cache()["fp"] == "previous"


_PROBE_FAKE = r"""
    python3() {
        if [ "$2" = doctor ]; then
            echo 'holders: 2'
        else
            echo 'preflight logs to stdout'
            if [ /dev/stdout -ef "$check/a" ]; then
                resource=a
            elif [ /dev/stdout -ef "$check/b" ]; then
                resource=b
            else
                echo "fake python3: stdout is neither of the probe's output files" >&2
                exit 97
            fi
            date() {
                offset=0
                if [ "$PROBE_MODE" = sequential ] && [ "$resource" = b ]; then offset=20; fi
                if [ -e "$check/start-$resource" ]; then
                    echo $((20 + offset))
                else
                    : > "$check/start-$resource"
                    echo $((10 + offset))
                fi
            }
            sleep() { :; }
            PROCESS_LANE_RESOURCE=$resource
            if [ "$PROBE_MODE" = same-resource ]; then PROCESS_LANE_RESOURCE=a; fi
            export PROCESS_LANE_RESOURCE
            eval "$8"
            echo 'transport emits another line'
        fi
    }
    lane=full
    """


def _check_migration_probe(tmp_path, mode, exit_code, *, as_indented=False, mkdir_shell=""):
    plan = (PROC.parents[2] / "docs/analysis/2026-12-04-v2.121-remote.md").read_text()
    recipe = plan.split("2. **Several holders (R-a).**", 1)[1].split("```sh", 1)[1].split("```", 1)[0]
    script = mkdir_shell + _PROBE_FAKE + (recipe if as_indented else textwrap.dedent(recipe))
    trace = tmp_path / "xtrace"
    # Keep the trace and the recipe's stderr separate (#515).
    traced = f"exec 9>{shlex.quote(str(trace))}\nBASH_XTRACEFD=9\nset -x\n" + script
    result = subprocess.run(["bash", "-c", traced], capture_output=True, text=True, timeout=10)
    detail = trace.read_text()
    assert result.returncode == exit_code, (result.stderr, detail[-4000:])
    assert result.stderr == ""
    if mode != "overlap":
        predicate = {"same-resource": "test a '!=' a", "sequential": "test 30 -lt 20"}[mode]
        tests = re.findall(r"^\++ (test .*)$", detail, re.MULTILINE)
        assert tests and tests[-1] == predicate, detail[-4000:]


@pytest.mark.parametrize("as_indented", [False, True])
@pytest.mark.parametrize("mode,exit_code", [("overlap", 0), ("same-resource", 1), ("sequential", 1)])
def test_migration_capacity_probe_reads_only_holder_records(as_indented, mode, exit_code, monkeypatch, tmp_path):
    monkeypatch.setenv("PROBE_MODE", mode)
    _check_migration_probe(tmp_path, mode, exit_code, as_indented=as_indented)


@pytest.mark.parametrize("mode,exit_code", [("overlap", 0), ("same-resource", 1), ("sequential", 1)])
def test_migration_capacity_probe_needs_no_mkdir_exclusion(mode, exit_code, monkeypatch, tmp_path):
    monkeypatch.setenv("PROBE_MODE", mode)
    _check_migration_probe(tmp_path, mode, exit_code, mkdir_shell='mkdir() { command mkdir -p "$@"; }\n')
    assert "mkdir" not in _PROBE_FAKE


def test_migration_capacity_probe_fake_refuses_an_unknown_job(monkeypatch, tmp_path):
    monkeypatch.setenv("PROBE_MODE", "overlap")
    script = _PROBE_FAKE + 'check="$1"\npython3 scripts/process/lane.py run --lane full -- sh -c true > "$check/c"'
    result = subprocess.run(["bash", "-c", script, "probe", str(tmp_path)],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 97
    assert "fake python3: stdout is neither of the probe's output files" in result.stderr


def _block_cache(rig):
    (rig.proj / ".git/process-lanes/remote/full.json").mkdir(parents=True)


def test_a_failed_cache_write_is_not_measured_and_installs_nothing(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"]})
    _block_cache(rig)
    old = rig.proj / "out/old.txt"
    old.parent.mkdir()
    old.write_text("before")
    r = _run(rig, "sh", "-c", 'echo new > "$PROCESS_LANE_OUT/new.txt"',
             options=("--out", "out/run"))
    assert r.returncode == 75 and "fingerprint cache cannot be written" in r.stderr, r.stderr
    assert old.read_text() == "before"
    assert list(old.parent.rglob("*.txt")) == [old]
    assert not list(old.parent.rglob(".lane.json"))


def test_install_failure_keeps_the_previous_fingerprint(tmp_path):
    rig = Rig(tmp_path, lane={"artifacts": ["out"], "tools": ['cat "$HOME/version"']})
    version = rig.home / "version"
    version.write_text("before\n")
    doctor = rig.doctor()
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    before = rig.cache()
    version.write_text("after\n")
    blocked = rig.proj / "out/blocked"
    blocked.mkdir(parents=True)

    r = _run(rig, "sh", "-c", "mkdir -p out; echo remote > out/blocked")

    assert r.returncode == 75 and "would land" in r.stderr, r.stderr
    assert blocked.is_dir()
    assert rig.cache() == before


def test_doctor_reports_a_failed_cache_write(tmp_path):
    rig = Rig(tmp_path)
    _block_cache(rig)
    r = rig.doctor()
    assert r.returncode == 1 and "✗ fingerprint not cached:" in r.stdout, r.stdout + r.stderr
    assert " cached\n" not in r.stdout


def test_doctor_names_holders_and_a_relative_lane_dir(tmp_path):
    rig = Rig(tmp_path, lane={"slots": 2}, cfg={"lane_dir": "relative-lanes"})
    r = rig.doctor()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "· holders: 2" in r.stdout and "after draining" in r.stdout
    assert "· lane_dir is relative" in r.stdout


@pytest.mark.parametrize("reason", ["busy", "env"])
def test_wrapped_lane_abort_reaches_train_and_push_gate(tmp_path, reason):
    rig = Rig(tmp_path, lane={"require": ["false"]} if reason == "env" else {})
    wrapper = rig.proj / "wrapper.sh"
    wrapper.write_text("#!/bin/sh\n" + shlex.join(rig.lane_argv("true", wait=0)) + '\n'
                       'printf "%s\n" "$?" > out/lane-exit\n'
                       'cp "$PROCESS_SUITE_ABORT" out/seen-abort\n'
                       'exit 2\n')
    (rig.proj / "out").mkdir()
    rig.cfg.update(lane_dir=str(rig.local_lanes), stacks={"py": {
        "paths": ["src/"], "tests": ["src/test_*.py"],
        "runner": ["sh", "wrapper.sh", "{paths}"], "full": ["sh", "wrapper.sh"],
    }})
    rig.write_cfg()
    source = rig.proj / "src"
    source.mkdir()
    (source / "test_thing.py").write_text("pass\n")
    rig.commit()
    driver = (
        "import sys; sys.path.insert(0, 'scripts/process'); "
        "import train; from pathlib import Path; root = Path.cwd(); "
        "print(train._marked_verdict(root, 'test', root, 'sh wrapper.sh', print))"
    )
    holder = _hold_host_lock(rig) if reason == "busy" else None
    try:
        train = subprocess.run([sys.executable, "-c", driver], cwd=rig.proj, env=rig.env(),
                               capture_output=True, text=True, timeout=30)
        assert train.returncode == 0, train.stderr
        assert "('aborted', 'lane-busy full " in train.stdout and ", 'marker')" in train.stdout, train.stdout
        _assert_abort_marker(rig, reason)
        (rig.proj / "out/seen-abort").unlink()
        gate = subprocess.run([sys.executable, "scripts/process/test_select.py", "run", "--base", "origin/main"],
                              cwd=rig.proj, env=rig.env(), capture_output=True, text=True, timeout=30)
        assert gate.returncode == 75, gate.stdout + gate.stderr
        _assert_abort_marker(rig, reason)
    finally:
        if holder:
            holder.kill()
            holder.wait()


def _assert_abort_marker(rig, reason):
    assert (rig.proj / "out/lane-exit").read_text().strip() == "75"
    (line,) = (rig.proj / "out/seen-abort").read_text().splitlines()
    assert line.startswith(f"lane-busy full dir={rig.local_lanes} remote fakehost")
    assert ("held by pid" if reason == "busy" else "env:") in line
