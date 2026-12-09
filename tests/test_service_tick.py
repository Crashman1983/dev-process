"""Service tick child ordering, checkout validation and scheduler behavior."""

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from _helpers import git, init_repo, load_script

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX Git, shell and scheduler fixtures")
SCRIPTS = "scripts/process"


@pytest.fixture
def tick_checkouts(render, tmp_path, monkeypatch):
    primary = render(tmp_path / "primary checkout", {"project_name": "d", "modules": {}})
    init_repo(primary)
    linked = tmp_path / "linked checkout"
    git(primary, "worktree", "add", "--detach", str(linked))
    git(primary, "worktree", "lock", "--reason", "train home", str(linked))

    commands = tmp_path / "fixture bin"
    commands.mkdir()
    uv = commands / "uv"
    uv.write_text(f'#!/bin/sh\n[ "$1" = run ] || exit 99\nshift\nexec {shlex.quote(sys.executable)} "$@"\n')
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(commands) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("TICK_COMMAND_LOG", str(tmp_path / "legs.jsonl"))
    monkeypatch.delenv("PROCESS_TRAIN_HOME", raising=False)
    return primary.resolve(), linked.resolve(), commands


def _fixture_legs(controller, home):
    for root, name in ((controller, "dispatch"), (home, "train")):
        (root / SCRIPTS / f"{name}.py").write_text(f"""
import json
import os
from pathlib import Path
import signal
import sys

log = Path(os.environ["TICK_COMMAND_LOG"])
assert sys.stdin.read() == ""
if {name!r} == "train":
    assert log.read_text().endswith("dispatch finished\\n")
print({name!r} + " stdout", flush=True)
print({name!r} + " stderr", file=sys.stderr, flush=True)
with log.open("a") as stream:
    print(json.dumps([os.getcwd(), sys.argv]), file=stream)
    print({name!r} + " finished", file=stream)
status = int(os.environ.get("TICK_{name.upper()}_STATUS", 0))
if status < 0:
    os.kill(os.getpid(), -status)
sys.exit(status)
""")


def _tick(root, tmp_path, monkeypatch, *, home=None, dispatch=0, depart=0):
    if home is not None:
        monkeypatch.setenv("PROCESS_TRAIN_HOME", str(home))
    monkeypatch.setenv("TICK_DISPATCH_STATUS", str(dispatch))
    monkeypatch.setenv("TICK_TRAIN_STATUS", str(depart))
    return subprocess.run(
        [sys.executable, str(root / SCRIPTS / "service_tick.py"), "--root", str(root)],
        cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )


def _legs(tmp_path):
    log = tmp_path / "legs.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines() if line.startswith("[")]


@pytest.mark.parametrize("linked_home", [False, True])
@pytest.mark.parametrize("dispatch_status", [0, 75])
def test_tick_runs_autopilot_then_home_depart(
        tick_checkouts, tmp_path, monkeypatch, linked_home, dispatch_status):
    """AC-1/2: an idle or busy dispatcher yields to the configured existing train location."""
    primary, linked, _ = tick_checkouts
    controller, home = (primary, linked) if linked_home else (linked, primary)
    _fixture_legs(controller, home)
    result = _tick(controller, tmp_path, monkeypatch, home=home, dispatch=dispatch_status)
    assert result.returncode == dispatch_status, result.stderr
    assert _legs(tmp_path) == [
        [str(controller), [str(controller / SCRIPTS / "dispatch.py"), "--root", str(controller),
                           "autopilot", "--service-tick"]],
        [str(home), [str(home / SCRIPTS / "train.py"), "depart", "--root", str(home)]],
    ]
    assert result.stdout.splitlines() == ["dispatch stdout", "train stdout"]
    assert "dispatch stderr" in result.stderr and "train stderr" in result.stderr


def test_tick_uses_controller_train_with_python_safe_path(tick_checkouts, tmp_path, monkeypatch):
    """AC-2: Python safe-path mode still uses the controller's train module."""
    controller, home, _ = tick_checkouts
    _fixture_legs(controller, home)
    (tmp_path / "train.py").write_text('raise RuntimeError("imported unrelated train module")\n')
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))

    result = _tick(controller, tmp_path, monkeypatch, home=home)

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["dispatch stdout", "train stdout"]


@pytest.mark.parametrize("status", [0, 75, 4])
def test_tick_without_home_runs_only_autopilot(tick_checkouts, tmp_path, monkeypatch, status):
    """AC-2: no configured home, no departure."""
    controller, home, _ = tick_checkouts
    _fixture_legs(controller, home)
    result = _tick(controller, tmp_path, monkeypatch, dispatch=status)
    assert result.returncode == status, result.stderr
    assert len(_legs(tmp_path)) == 1
    assert "train stdout" not in result.stdout


@pytest.mark.parametrize(("shape", "reason"), [
    ("empty", "absolute path"),
    ("relative", "absolute path"),
    ("missing", "No such file"),
    ("nested", "checkout root"),
    ("wrong project", "common Git directory"),
    ("unlocked", "git worktree lock"),
    ("primary declared", "train_worktree"),
    ("Git lookup fails", "common Git directory"),
    ("Git override", "inherited Git environment: GIT_DIR"),
    ("no script", "train.py"),
    ("script is a directory", "regular file"),
    ("script outside home", "inside"),
])
def test_tick_refuses_unverified_train_home(tick_checkouts, tmp_path, monkeypatch, shape, reason):
    """AC-2: the trusted controller checks the location before invoking home code."""
    controller, home, commands = tick_checkouts
    _fixture_legs(controller, home)
    candidate = home
    script = home / SCRIPTS / "train.py"
    if shape == "empty":
        candidate = ""
    elif shape == "relative":
        candidate = "linked checkout"
    elif shape == "missing":
        candidate = tmp_path / "missing"
    elif shape == "nested":
        candidate = home / "scripts"
    elif shape == "wrong project":
        candidate = tmp_path / "independent clone"
        git(tmp_path, "clone", "--quiet", str(controller), str(candidate))
        shutil.copyfile(script, candidate / SCRIPTS / "train.py")
    elif shape == "unlocked":
        git(controller, "worktree", "unlock", str(home))
    elif shape == "primary declared":
        config = controller / "docs/process/testing.local.json"
        config.write_text('{"train_worktree": true}')
        git(controller, "add", "-f", str(config))
        git(controller, "commit", "-m", "declare train worktree")
        candidate = controller
    elif shape == "Git lookup fails":
        git_bin = shlex.quote(shutil.which("git"))
        shim = commands / "git"
        shim.write_text(
            '#!/bin/sh\n'
            f'if [ "$2" = {shlex.quote(str(home))} ] && [ "$4" = --git-common-dir ]; then exit 1; fi\n'
            f'exec {git_bin} "$@"\n'
        )
        shim.chmod(0o755)
    elif shape == "Git override":
        monkeypatch.setenv("GIT_DIR", "")
    else:
        script.unlink()
        if shape == "script is a directory":
            script.mkdir()
        if shape == "script outside home":
            external = tmp_path / "external.py"
            external.write_text("print('external script ran')")
            script.symlink_to(external)

    result = _tick(controller, tmp_path, monkeypatch, home=candidate)
    assert result.returncode == 2, result.stderr
    assert result.stdout.splitlines() == ["dispatch stdout"]
    assert reason in result.stderr
    assert len(_legs(tmp_path)) == 1


@pytest.mark.parametrize(("dispatch", "depart", "status"), [
    (0, 0, 0), (0, 75, 75), (75, 0, 75), (75, 2, 2),
    (0, 2, 2), (6, 0, 6), (7, 75, 7), (6, 2, 6),
    (-signal.SIGTERM, 0, 128 + signal.SIGTERM),
    (0, -signal.SIGTERM, 128 + signal.SIGTERM),
])
def test_tick_exit_status_preserves_hard_failures(
        tick_checkouts, tmp_path, monkeypatch, dispatch, depart, status):
    """AC-3: the first hard failure wins, and both legs still run."""
    controller, home, _ = tick_checkouts
    _fixture_legs(controller, home)
    result = _tick(controller, tmp_path, monkeypatch, home=home, dispatch=dispatch, depart=depart)
    assert result.returncode == status, result.stderr
    assert len(_legs(tmp_path)) == 2
    for leg, rc in (("autopilot", dispatch), ("depart", depart)):
        if rc:
            assert f"{leg} exited {rc if rc > 0 else 128 - rc}" in result.stderr


@pytest.mark.parametrize(("leg", "status"), [("autopilot", 1), ("depart", 2)])
def test_tick_reports_launch_failures(tick_checkouts, monkeypatch, capfd, leg, status):
    """AC-3: a process that could not start fails its own leg."""
    controller, home, _ = tick_checkouts
    path = controller / SCRIPTS / "service_tick.py"
    assert path.is_file()
    mod = load_script(path)
    monkeypatch.syspath_prepend(str(path.parent))
    monkeypatch.delitem(sys.modules, "train", raising=False)
    monkeypatch.setenv("PROCESS_TRAIN_HOME", str(home))
    run = subprocess.run
    attempted = []

    def fail_one(argv, **kwargs):
        if argv[0] == "uv":
            name = {"dispatch.py": "autopilot", "train.py": "depart"}[Path(argv[2]).name]
            attempted.append(name)
            assert kwargs["stdin"] == subprocess.DEVNULL
            if name == leg:
                raise FileNotFoundError("fixture cannot start uv")
            return subprocess.CompletedProcess(argv, 0)
        return run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail_one)
    assert mod.main(["--root", str(controller)]) == status
    assert attempted == ["autopilot", "depart"]
    assert f"{leg}: cannot start" in capfd.readouterr().err


def _documented_units(tick_checkouts, tmp_path):
    controller, _, commands = tick_checkouts
    doc = (controller / "docs/process/tower.md").read_text()
    basename = f"process-autopilot-smoke-{uuid.uuid4().hex}"
    units = []
    for kind in ("service", "timer"):
        match = re.search(rf"`process-autopilot-PROJECT\.{kind}`\n\n```ini\n(.*?)\n```", doc, re.S)
        assert match, f"the project step must document its {kind} unit"
        text = (match[1].replace("process-autopilot-PROJECT", basename)
                .replace("/absolute/controller", str(controller))
                .replace("/absolute/user/bin", str(commands))
                .replace('Environment="PROCESS_TRAIN_HOME=/absolute/train-home"',
                         "UnsetEnvironment=PROCESS_TRAIN_HOME"))
        unit = tmp_path / f"{basename}.{kind}"
        unit.write_text(text + "\n")
        units.append(unit)
    return units


def test_documented_user_units_configure_oneshot(tick_checkouts, tmp_path):
    """AC-7: scheduler directives can be checked without a user manager."""
    controller, _, commands = tick_checkouts
    service, timer = _documented_units(tick_checkouts, tmp_path)
    service_text, timer_text = service.read_text(), timer.read_text()
    assert all(f"\n{line}\n" in service_text for line in [
        f"WorkingDirectory={controller}",
        f'ExecStart="{commands}/uv" run "{controller}/{SCRIPTS}/service_tick.py" --root "{controller}" --leg autopilot',
        "UnsetEnvironment=PROCESS_TRAIN_HOME",
        "Type=oneshot", "SuccessExitStatus=75", "KillMode=process",
        "StandardOutput=journal", "StandardError=journal",
    ])
    assert "RemainAfterExit=" not in service_text
    assert all(f"\n{line}\n" in timer_text for line in [
        "OnActiveSec=2min", "OnUnitInactiveSec=2min", f"Unit={service.name}",
    ])


def test_documented_departure_timer_is_dedicated(tick_checkouts):
    controller, _, _ = tick_checkouts
    doc = (controller / "docs/process/tower.md").read_text()
    service = re.search(r"`process-train-PROJECT\.service`\n\n```ini\n(.*?)\n```", doc, re.S)
    timer = re.search(r"`process-train-PROJECT\.timer`\n\n```ini\n(.*?)\n```", doc, re.S)
    assert service and timer
    assert 'Environment="PROCESS_TRAIN_HOME=/absolute/train-home"' in service[1]
    assert "SuccessExitStatus=75" in service[1]
    assert any(line.startswith("ExecStart=") and line.endswith("--leg depart")
               for line in service[1].splitlines())
    assert "Unit=process-train-PROJECT.service" in timer[1]


def test_documented_user_units_verify(tick_checkouts, tmp_path, monkeypatch):
    """AC-7: ask systemd to parse the documented unit files."""
    if not shutil.which("systemd-analyze"):
        pytest.skip("systemd-analyze unavailable")
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    service, timer = _documented_units(tick_checkouts, tmp_path)
    result = subprocess.run(
        ["systemd-analyze", "--user", "verify", "--man=no", str(service), str(timer)],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode and "SO_PASSCRED failed: Operation not permitted" in result.stderr:
        pytest.skip("the sandbox blocks systemd-analyze's SO_PASSCRED socket option")
    assert result.returncode == 0, result.stderr


def _wait_for(check, reason):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.1)
    pytest.fail(reason)


def test_user_timer_oneshot_status_and_worker_lifetime(
        tick_checkouts, tmp_path, monkeypatch):
    """AC-7: use uniquely named runtime units on a host with a running user manager."""
    if not shutil.which("systemctl") or not shutil.which("journalctl"):
        pytest.skip("systemd user manager and journal tools required")
    if not os.environ.get("XDG_RUNTIME_DIR"):
        monkeypatch.setenv("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

    def systemctl(*args, check=True):
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                              check=check, timeout=15)

    bus = systemctl("show-environment", check=False)
    if bus.returncode:
        pytest.skip(f"systemd user manager unavailable: {bus.stderr.strip()}")
    service, timer = _documented_units(tick_checkouts, tmp_path)
    # Shorten the actual timer intervals for the disposable smoke.
    timer.write_text(timer.read_text().replace("OnActiveSec=2min", "OnActiveSec=1s")
                     .replace("OnUnitInactiveSec=2min", "OnUnitInactiveSec=2s")
                     .replace("AccuracySec=1s", "AccuracySec=100ms"))
    controller, _, _ = tick_checkouts
    script = controller / SCRIPTS / "dispatch.py"
    events, release, mode = (tmp_path / name for name in ("events", "release worker", "exit status"))
    mode.write_text("75")
    script.write_text(f"""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time

events = Path({str(events)!r})
release = Path({str(release)!r})
invocation = os.environ["INVOCATION_ID"]

def event(text):
    with events.open("a") as out:
        print(text, file=out)

if sys.argv[1:] == ["worker"]:
    deadline = time.monotonic() + 30
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    if release.exists():
        event(f"worker survived {{invocation}}")
    sys.exit(0)

assert sys.argv[1:] == ["--root", os.getcwd(), "autopilot", "--service-tick"]
with events.with_suffix(".lock").open("a") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        event("overlap")
        sys.exit(99)
    event(f"start {{invocation}}")
    status = int(Path({str(mode)!r}).read_text())
    if status == 75:
        subprocess.Popen([sys.executable, __file__, "worker"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.25)
    event(f"finish {{invocation}}")
    print(f"fixture exit {{status}}", file=sys.stderr)
    sys.exit(status)
""")

    def read_events():
        return events.read_text().splitlines() if events.exists() else []

    def properties():
        output = systemctl("show", "-p", "ActiveState", "-p", "Result",
                           "-p", "ExecMainStatus", service.name).stdout
        return dict(line.split("=", 1) for line in output.splitlines())

    def inactive_properties():
        props = properties()
        return props if props["ActiveState"] == "inactive" else None

    def has_journal_output(status):
        journal = subprocess.run(["journalctl", "--user", "-u", service.name, "--no-pager"],
                                 capture_output=True, text=True, timeout=15)
        return journal.returncode == 0 and f"fixture exit {status}" in journal.stdout

    try:
        systemctl("link", "--runtime", str(service), str(timer))
        systemctl("start", timer.name)
        _wait_for(lambda: sum(event.startswith("start ") for event in read_events()) >= 2,
                  "timer did not start a second tick")
        first, finished, second = read_events()[:3]
        assert first.startswith("start ") and second.startswith("start ") and first != second
        invocation = first.removeprefix("start ")
        assert finished == f"finish {invocation}"
        # The active timer keeps the inactive service and its exit status loaded.
        props = _wait_for(inactive_properties, "oneshot did not finish")
        assert props == {"ActiveState": "inactive", "Result": "success", "ExecMainStatus": "75"}
        systemctl("stop", timer.name)
        _wait_for(inactive_properties, "oneshot was still active after stopping the timer")
        release.touch()
        _wait_for(lambda: f"worker survived {invocation}" in read_events(), "the worker died with its tick")
        assert "overlap" not in read_events()
        for status in (2, 6):
            mode.write_text(str(status))
            assert systemctl("start", service.name, check=False).returncode != 0
            assert properties() == {"ActiveState": "failed", "Result": "exit-code", "ExecMainStatus": str(status)}
            _wait_for(lambda: has_journal_output(status), f"exit {status} output missing from journal")
    finally:
        release.touch()
        systemctl("stop", timer.name, service.name, check=False)
        systemctl("reset-failed", service.name, check=False)
        systemctl("disable", "--runtime", timer.name, service.name, check=False)


@pytest.mark.parametrize("leg,state,status,diagnostic", [
    (None, "armed", 0, "dedicated"),
    (None, "unknown", 2, "unknown"),
    ("depart", "armed", 2, "departure refused before any attempt"),
    ("depart", "off", 0, "comparison recorded"),
    ("depart", None, 2, "PROCESS_TRAIN_HOME"),
    ("autopilot", "armed", 0, "dispatch stdout"),
])
def test_armed_default_tick_never_runs_train(
        tick_checkouts, tmp_path, monkeypatch, leg, state, status, diagnostic):
    controller, _, commands = tick_checkouts
    uv = commands / "uv"
    uv.write_text(
        '#!/bin/sh\n[ "$1" = run ] || exit 99\nshift\n'
        'printf "%s\\n" "$*" >> "$TICK_COMMAND_LOG"\n'
        'case "$1" in */dispatch.py) echo "dispatch stdout"; exit 0;; esac\n'
        f'exec {shlex.quote(sys.executable)} "$@"\n'
    )
    state_path = controller / ".git/process-train/train-arm.json"
    if state is not None:
        monkeypatch.setenv("PROCESS_TRAIN_HOME", str(controller))
    if state in ("armed", "unknown"):
        from datetime import datetime, timedelta, timezone

        last = datetime.now(timezone.utc) - timedelta(minutes=10)
        state_path.parent.mkdir()
        state_path.write_text(json.dumps({
            "v": 1, "mode": "armed", "timestamp": (last + timedelta(minutes=1)).isoformat(),
            "reason": "week confirmed", "generation": "a" * 32, "endpoint_digest": "b" * 64,
            "evidence": {"first": (last - timedelta(days=7)).isoformat(),
                         "last": last.isoformat(), "dates": 8, "rows": 8},
        }) if state == "armed" else "{")

    result = subprocess.run(
        [sys.executable, str(controller / SCRIPTS / "service_tick.py"), "--root", str(controller),
         *(["--leg", leg] if leg else [])], cwd=controller, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == status, result.stdout + result.stderr
    assert diagnostic in result.stdout + result.stderr
    log = tmp_path / "legs.jsonl"
    invocations = log.read_text().splitlines() if log.exists() else []
    assert sum("dispatch.py" in line for line in invocations) == (leg != "depart")
    assert sum("--allow-armed" in line for line in invocations) == (leg == "depart" and state is not None)
    assert state_path.with_name("comparison.jsonl").exists() == (state == "off")
