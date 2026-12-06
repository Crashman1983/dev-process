"""Linux live-preview launch, observation and crash settlement."""
import errno
import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from _helpers import commit, git, git_out, load_script, run_py, write

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux supervisor")
POLICY = "docs/process/live-preview.local.json"
TESTING = "docs/process/testing.local.json"
SCRIPT = "scripts/process/live.py"
MARKER = ".synthetic/synthetic.json"
STATE = ".git/process-live"


def _eventually(read, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        result = read()
        if result:
            return result
        time.sleep(0.025)
    pytest.fail(f"condition did not arrive within {timeout}s")


@pytest.fixture
def tcp_available():
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
    except PermissionError as exc:
        pytest.skip(f"TCP sockets unavailable: {exc}")


def _port():
    try:
        sock = socket.socket()
    except PermissionError:
        # CLI-only cases still read the real tables and need no TCP socket.
        return 39819
    with sock as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _json(root, rel, data):
    return write(root, rel, json.dumps(data))


def _read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


WORKLOAD = """
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

port, mode = int(sys.argv[1]), sys.argv[2]
Path(".synthetic/workload").write_text(str(os.getpid()))
Path(".synthetic/env").write_text(json.dumps(dict(os.environ)))
if mode == "adopt":
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"],
                     start_new_session=True)
elif mode == "orphan":
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"],
                            start_new_session=True)
    Path(".synthetic/orphan").write_text(str(proc.pid))
if mode == "child-listens":
    subprocess.Popen([sys.executable, __file__, str(port), "normal"])
    time.sleep(90)
sock = socket.socket()
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("0.0.0.0" if mode == "lan" else "127.0.0.1", port))
sock.listen()
if mode == "before":
    extra = socket.socket()
    extra.bind(("0.0.0.0", 0))
    extra.listen()
handled = False
while True:
    if Path(".synthetic/change").exists() and not handled:
        handled = True
        if mode == "drop":
            sock.close()
        elif mode == "exit":
            sys.exit(0)
        elif mode in ("extra", "lan"):
            extra = socket.socket()
            extra.bind(("0.0.0.0", 0))
            extra.listen()
    time.sleep(0.02)
"""


@pytest.fixture
def project(render_git, tmp_path, monkeypatch):
    root = render_git(tmp_path / "project", {
        "project_name": "demo", "modules": {"live_preview": True, "git_hooks": False},
    })
    for name in tuple(os.environ):
        if name.startswith(("PROCESS_LANE_", "PROCESS_SUITE_")):
            monkeypatch.delenv(name)
    port = _port()
    write(root, ".gitignore", "/.synthetic/\n")
    _json(root, MARKER, {"synthetic": True, "source": "fixture"})
    write(root, "workload.py", WORKLOAD)
    _json(root, TESTING, {"lane_dir": str(tmp_path / "lanes"), "lanes": {"full": {"wait": 0}}})
    policy = {
        "processes": {"preview": {"start": [sys.executable, "{root}/workload.py", "{port:preview}", "normal"],
                                  "port": port}},
        "data_dir": ".synthetic", "deadline_minutes": 5, "window_wait": 4, "ready_timeout": 4,
    }
    commit(root, POLICY, json.dumps(policy), "policy")
    origin = tmp_path / "origin.git"
    git(root, "init", "--bare", str(origin))
    git(root, "remote", "add", "origin", str(origin))
    git(root, "push", "-u", "origin", "main")
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    git(root, "checkout", "-qb", "work")
    commit(root, "work.txt", "work", "work")
    p = Project(root, policy, port, tmp_path / "lanes" / "test-lane-full.lock")
    yield p
    if not sys.platform.startswith("linux") or not (root / STATE).exists():
        return
    state = _read(root / STATE / "state.json")
    if state and "run_id" in state and not _read(root / STATE / "results" / f"{state['run_id']}.json"):
        p.live("stop", state["run_id"])
    for pid in p.owned:
        stat = Path(f"/proc/{pid}/stat")
        try:
            live = stat.read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
        except FileNotFoundError:
            live = False
        if live:
            os.kill(pid, signal.SIGKILL)
            pytest.fail(f"test workload leaked PID {pid}")


class Project:
    def __init__(self, root, policy, port, lane_lock):
        self.root, self.policy, self.port, self.lane_lock = root, policy, port, lane_lock
        self.control = root / STATE
        self.owned = set()

    def pin(self):
        main = git_out(self.root, "rev-parse", "refs/remotes/origin/main")
        git(self.root, "checkout", "-q", "--detach", main)
        commit(self.root, POLICY, json.dumps(self.policy), "changed policy")
        git(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.root, "checkout", "-q", "work")
        git(self.root, "merge", "--no-edit", "refs/remotes/origin/main")

    def live(self, *args, cwd=None):
        return run_py(self.root / SCRIPT, *args, cwd=cwd or self.root)

    def launch(self, *args):
        return subprocess.Popen([sys.executable, str(self.root / SCRIPT), "start", *args],
                                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def state(self):
        return _read(self.control / "state.json")

    def result(self, ident):
        return _read(self.control / "results" / f"{ident}.json")

    def mode(self, name):
        self.policy["processes"]["preview"]["start"][-1] = name
        if name == "lan":
            self.policy["processes"]["preview"].update(lan=True, bind="0.0.0.0")
        self.pin()

    def assert_live(self, *, cwd=None):
        got = self.live("start", cwd=cwd)
        assert got.returncode == 0, got.stdout + got.stderr
        state = self.state()
        self.owned.update(row["pid"] for row in state["tree"])
        assert state["run_id"] in got.stdout and state["phase"] == "running"
        assert f":{self.port}" in got.stdout and str(self.lane_lock) in got.stdout
        return state


def _expect(result, rc, diagnostic):
    assert (result.returncode, diagnostic in result.stdout + result.stderr) == (rc, True), (
        result.stdout, result.stderr)


def test_read_only_preflight_and_nested_root(project):
    """AC-11b/35 red: reserved start/stop diagnostic instead of a successful read-only check."""
    got = project.live("preflight", cwd=project.root / "docs/process")
    _expect(got, 0, "preflight passed")
    assert not project.control.exists()
    assert not project.lane_lock.exists()
    assert not (project.root / ".synthetic/workload").exists()


@pytest.mark.parametrize(("scenario", "diagnostic"), [
    ("remote", "exactly one configured remote"),
    ("symref", "origin/HEAD"),
    ("default-other", "origin/HEAD"),
    ("tip-absent", "refs/remotes/origin/main"),
    ("equal", "strict descendant"),
    ("stale", "strict descendant"),
    ("policy-absent", POLICY),
])
def test_config_refusals_name_the_input(project, scenario, diagnostic):
    """AC-5/5b red: old CLI rejects the subcommand without the config reason."""
    root = project.root
    if scenario == "remote":
        git(root, "remote", "add", "other", ".")
    elif scenario == "symref":
        git(root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    elif scenario == "default-other":
        git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/other")
    elif scenario == "tip-absent":
        git(root, "tag", "refs/remotes/origin/main", "refs/remotes/origin/main")
        git(root, "update-ref", "-d", "refs/remotes/origin/main")
    elif scenario == "equal":
        git(root, "checkout", "-q", "main")
    else:
        git(root, "checkout", "-q", "main")
        if scenario == "stale":
            commit(root, "new.txt", "new", "diverge")
        else:
            git(root, "rm", POLICY)
            git(root, "commit", "-qm", "remove policy")
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(root, "checkout", "-q", "work")
        if scenario == "policy-absent":
            git(root, "merge", "--no-edit", "refs/remotes/origin/main")
    _expect(project.live("preflight"), 2, diagnostic)
    assert not project.control.exists()


@pytest.mark.parametrize("minutes", ["0", "5", "6"])
def test_deadline_override_must_shorten_committed_limit(project, minutes):
    """AC-6 red on the reserved CLI: no positive-and-lower deadline diagnostic."""
    _expect(project.live("start", "--minutes", minutes), 2,
            "--minutes must be positive and lower than deadline_minutes (5)")
    assert project.state() is None


def test_branch_policy_and_shadowing_local_ref_do_not_override_snapshot(project):
    """AC-5 red: valid pinned policy cannot pass old CLI."""
    commit(project.root, POLICY, "broken", "branch policy")
    git(project.root, "branch", "origin/main")
    _expect(project.live("preflight"), 0, "preflight passed")


@pytest.mark.parametrize(("change", "diagnostic"), [
    ({"processes": {"backend": {}, "frontend": {}}}, "exactly one workload"),
    ({"deadline_minutes": True}, "deadline_minutes"),
    ({"forbidden_ports": [0]}, "forbidden_ports"),
    ({"forbidden_paths": [".synthetic"]}, "absolute"),
    ({"forbidden_env": ["("]}, "forbidden_env"),
    ({"stop": ["./stop"]}, "stop must be null"),
    ({"unexpected": 1}, "unexpected"),
])
def test_live_policy_schema_is_closed(project, change, diagnostic):
    """AC-6/7 red: old CLI gives no diagnostic for the bad input."""
    project.policy.update(change)
    project.pin()
    _expect(project.live("preflight"), 2, diagnostic)


@pytest.mark.parametrize(("bind", "lan", "diagnostic"), [
    ("0.0.0.0", False, "bind must be loopback when lan is false"),
    ("example.com", False, "bind must be localhost or a numeric IP"),
    ("fe80::1%eth0", True, "bind must be localhost or a numeric IP"),
])
def test_live_policy_refuses_unsupported_bind(project, bind, lan, diagnostic):
    """AC-6/7 red on the reserved CLI: it cannot report the bind refusal."""
    project.policy["processes"]["preview"].update(bind=bind, lan=lan)
    project.pin()
    _expect(project.live("preflight"), 2, diagnostic)


@pytest.mark.parametrize(("case", "diagnostic"), [
    ("nonbool", "synthetic.json"),
    ("marker-link", "synthetic.json"),
    ("tracked-target", "git check-ignore"),
    ("forbidden", "forbidden path"),
    ("cwd", "cwd"),
    ("port", "forbidden port"),
    ("placeholder", "placeholder"),
])
def test_data_path_and_port_guards(project, case, diagnostic):
    """AC-6/7/11 red: old CLI cannot identify the failed guard."""
    if case == "nonbool":
        _json(project.root, MARKER, {"synthetic": 1})
    elif case == "marker-link":
        marker = project.root / MARKER
        marker.rename(marker.with_name("real.json"))
        marker.symlink_to("real.json")
    elif case == "tracked-target":
        commit(project.root, "tracked/synthetic.json", '{"synthetic": true}', "tracked marker")
        (project.root / ".synthetic/link").symlink_to("../tracked")
        project.policy["data_dir"] = ".synthetic/link"
    elif case == "forbidden":
        project.policy["forbidden_paths"] = [str(project.root / ".synthetic" / "nested")]
    elif case == "cwd":
        project.policy["processes"]["preview"]["cwd"] = ".."
    elif case == "port":
        project.policy["forbidden_ports"] = [project.port]
    else:
        project.policy["processes"]["preview"]["start"].append("{secret}")
    if case not in ("nonbool", "marker-link"):
        project.pin()
    _expect(project.live("preflight"), 2, diagnostic)


@pytest.mark.parametrize(("name", "value", "code"), [
    ("TRUST_AUTH_HEADER_ENABLED", "true", 2),
    ("APP_TRUST_REMOTE_USER_HEADER", "1", 2),
    ("SKIP_SSO", "1", 2),
    ("app_login_disabled", "1", 2),
    ("APP_SSO_USER_HEADERS", "1", 2),
    ("DISABLE_LOGIN", "OFF", 0),
    ("NODE_AUTH_TOKEN", "1", 0),
    ("PREFIX_CUSTOM_BLOCK", "1", 0),
    ("CUSTOM_BLOCK", "1", 2),
])
def test_pass_env_uses_boundary_search_and_project_fullmatch(project, monkeypatch, name, value, code):
    """AC-12/12b red: old CLI returns neither a passing check nor the env name."""
    project.policy.update(pass_env=[name], forbidden_env=["custom_block"])
    project.pin()
    monkeypatch.setenv(name, value)
    _expect(project.live("preflight"), code, name if code else "preflight passed")


@pytest.mark.parametrize(("kind", "diagnostic"), [
    ("missing", TESTING), ("project-script", "scripts/lane.py"),
    ("template-script", "scripts/process/lane.py"), ("relative", "lane_dir"),
    ("env-relative", "PROCESS_LANE_DIR"), ("xdg-relative", "effective lane directory"),
    ("policy-env", "PROCESS_LANE_POLICY"), ("missing-full", "full lane"), ("slots", "single-slot"),
    ("bad-json", TESTING),
])
def test_lane_layout_refusals(project, monkeypatch, kind, diagnostic):
    """AC-23 red: old CLI cannot distinguish unsupported lane inputs."""
    if kind == "missing":
        (project.root / TESTING).unlink()
    elif kind == "project-script":
        write(project.root, "scripts/lane.py", "")
    elif kind == "template-script":
        (project.root / "scripts/process/lane.py").unlink()
    elif kind == "env-relative":
        monkeypatch.setenv("PROCESS_LANE_DIR", "relative")
    elif kind == "policy-env":
        monkeypatch.setenv("PROCESS_LANE_POLICY", "bogus")
    elif kind == "xdg-relative":
        _json(project.root, TESTING, {})
        monkeypatch.setenv("XDG_STATE_HOME", "relative")
    elif kind == "bad-json":
        write(project.root, TESTING, "{")
    else:
        config = {"relative": {"lane_dir": "relative"}, "missing-full": {"lanes": {"light": {}}},
                  "slots": {"lanes": {"full": {"slots": 2}}}}[kind]
        _json(project.root, TESTING, config)
    _expect(project.live("preflight"), 2, diagnostic)


def test_foreign_port_blocks_preflight_without_touching_holder(project, tcp_available):
    """AC-8 red: busy port must return 75 with the port number."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", project.port))
        listener.listen()
        _expect(project.live("preflight"), 75, f"busy port {project.port}")
        assert listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)


def test_run_lifetime_and_explicit_stop(project, monkeypatch, tcp_available):
    """AC-12c/13/14/18/19/26 red: old CLI cannot launch, publish, or stop by ID."""
    monkeypatch.setenv("UNRELATED_SECRET", "test-only")
    monkeypatch.setenv("PROCESS_LANE_HELD", json.dumps([f"{project.lane_lock.parent}\nfull"]))
    monkeypatch.setenv("PROCESS_SUITE_DEADLINE", "1")
    state = project.assert_live()
    ident = state["run_id"]
    assert project.live("status").returncode == 0
    assert _read(project.root / ".synthetic/env")["PROCESS_LIVE_RUN"] == ident
    assert {"UNRELATED_SECRET", "PROCESS_LANE_HELD", "PROCESS_SUITE_DEADLINE"}.isdisjoint(
        _read(project.root / ".synthetic/env"))
    assert project.lane_lock.is_file()
    _expect(project.live("start"), 75, "live.lock")
    _expect(project.live("stop"), 75, "stop <run_id>")
    _expect(project.live("stop", ident), 0, "cancelled")
    assert project.result(ident)["phase"] == "stopped"
    _expect(project.live("status"), 3, "stopped")


@pytest.mark.parametrize(("mode", "reason"), [
    ("before", "non-loopback"), ("child-listens", "configured port"),
])
def test_pre_ready_listener_refusals(project, mode, reason, tcp_available):
    """AC-8b/9/24b red: missing watch cannot report the offending listener."""
    project.mode(mode)
    _expect(project.live("start"), 1, reason)
    assert project.result(project.state()["run_id"])["phase"] == "stopped"


@pytest.mark.parametrize(("mode", "reason"), [
    ("drop", "lost qualifying listener"), ("extra", "non-loopback"), ("lan", "non-loopback"),
    ("exit", "workload exited"),
])
def test_post_ready_listener_policy(project, mode, reason, tcp_available):
    """AC-10/24/L-V3 red: start never passes, so the watch cannot report the change."""
    project.mode(mode)
    state = project.assert_live()
    write(project.root, ".synthetic/change", "")
    result = _eventually(lambda: project.result(state["run_id"]))
    assert result["phase"] == "stopped" and reason in result["reason"]


def test_teardown_reaps_adopted_child(project, tcp_available):
    """AC-15/25 red: detached descendants do not reach supervised teardown."""
    project.mode("adopt")
    state = project.assert_live()
    tree = _eventually(lambda: (rows if len(rows := project.state()["tree"]) >= 2 else None))
    project.owned.update(row["pid"] for row in tree)
    _expect(project.live("stop", state["run_id"]), 0, "cancelled")
    assert all(not Path(f"/proc/{pid}").exists() for pid in project.owned)


@pytest.mark.parametrize("with_child", [False, True])
def test_abandoned_run_is_always_unresolved(project, with_child, tcp_available):
    """AC-16/17/36, L-V1/L-V7 red: old CLI cannot record a crash or refuse a successor."""
    if with_child:
        project.mode("orphan")
    state = project.assert_live()
    ident = state["run_id"]
    child = None
    if with_child:
        child = int((project.root / ".synthetic/orphan").read_text())
        project.owned.add(child)
        _eventually(lambda: child in {row["pid"] for row in project.state()["tree"]})
    try:
        os.kill(state["supervisor"]["pid"], signal.SIGKILL)
        _eventually(lambda: project.live("status").returncode == 1)
        _expect(project.live("stop"), 1, "manual")
        result = project.result(ident)
        assert result["phase"] == "unresolved" and "supervisor" in result["reason"]
        if child is not None:
            assert str(child) in str(result["detail"])
        _expect(project.live("status"), 1, "unresolved")
        _expect(project.live("start"), 1, "manual")
    finally:
        if child is not None:
            os.kill(child, signal.SIGKILL)
            project.owned.discard(child)


def test_canonical_invalid_state_is_preserved(project):
    """AC-26 red: invalid state is currently ignored by the reserved CLI."""
    bad = write(project.root, f"{STATE}/state.json", '{"v":999}')
    for args in [("status",), ("stop",), ("start",)]:
        _expect(project.live(*args), 1, "state.json")
        assert bad.read_text() == '{"v":999}'


@pytest.mark.parametrize(("trigger", "reason", "code"), [
    ("stop", "cancelled", 1), ("busy-port", "busy port", 75), ("marker", "synthetic.json", 2),
    ("cwd", "cwd", 2), ("forbidden-loop", "cannot resolve forbidden_paths", 2),
    ("lane-timeout", "busy lane", 75),
])
def test_queue_has_no_launch_on_refusal(project, trigger, reason, code, request):
    """AC-22/32/34, L-V6 red: no queued guards, or a new forbidden path loop lets it spawn."""
    import fcntl

    if trigger == "busy-port":
        request.getfixturevalue("tcp_available")
    if trigger == "cwd":
        (project.root / ".synthetic/cwd").mkdir()
        project.policy["processes"]["preview"]["cwd"] = ".synthetic/cwd"
        project.pin()
    if trigger == "forbidden-loop":
        forbidden = project.root.parent / "forbidden"
        project.policy["forbidden_paths"] = [str(forbidden)]
        project.pin()
    project.lane_lock.parent.mkdir()
    with project.lane_lock.open("w") as lock, socket.socket(
        socket.AF_INET if trigger == "busy-port" else socket.AF_UNIX
    ) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with project.launch() as starter:
            try:
                assert select.select([starter.stdout], [], [], 8)[0]
                line = starter.stdout.readline()
                assert "run " in line, (line, starter.stderr.read() if starter.poll() is not None else "")
                state = _eventually(project.state)
                assert state["phase"] == "starting" and state["ports"] == []
                if trigger == "stop":
                    _expect(project.live("stop", state["run_id"]), 0, "cancelled")
                elif trigger == "busy-port":
                    listener.bind(("127.0.0.1", project.port))
                    listener.listen()
                elif trigger == "marker":
                    _json(project.root, MARKER, {"synthetic": False})
                elif trigger == "cwd":
                    (project.root / ".synthetic/cwd").rmdir()
                    (project.root / ".synthetic/cwd").symlink_to(project.root.parent)
                elif trigger == "forbidden-loop":
                    forbidden.symlink_to(forbidden.name)
                if trigger != "lane-timeout":
                    fcntl.flock(lock, fcntl.LOCK_UN)
                out, err = starter.communicate(timeout=14)
                assert starter.returncode == code and reason in out + err, (out, err)
                assert not (project.root / ".synthetic/workload").exists()
                assert project.result(state["run_id"])["phase"] == "stopped"
                assert project.state()["ports"] == []
            finally:
                if starter.poll() is None:
                    starter.terminate()
                    starter.wait(timeout=5)


def test_start_survives_a_closed_launcher_and_reacts_to_sigterm(project, tcp_available):
    """AC-13/29 red: no detached supervisor to receive SIGTERM."""
    state = project.assert_live()
    os.kill(state["supervisor"]["pid"], signal.SIGTERM)
    result = _eventually(lambda: project.result(state["run_id"]))
    assert result["phase"] == "stopped" and result["reason"] == "cancelled"


def test_internal_command_cannot_touch_state_without_inherited_fds(project):
    """AC-4 red: old CLI has no internal descriptor validation."""
    _expect(project.live("_supervise", str(project.control), "0" * 16, "0", "1"), 2,
            "inherited control descriptors")
    assert not project.control.exists()


@pytest.fixture
def supervise(project):
    return load_script(project.root / "scripts/process/live_supervise.py")


def test_a_process_that_exits_during_the_scan_is_skipped_not_an_error(supervise, monkeypatch, tmp_path):
    """CI 2026-12-06: a PID that vanished between the /proc listing and its stat read
    (ESRCH or ENOENT) failed the whole supervision; it is simply no longer running."""
    for name in ("1", "2", "3"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(supervise, "PROC", tmp_path)

    def stat(pid):
        if pid == 2:
            raise ProcessLookupError(errno.ESRCH, "No such process")
        if pid == 3:
            raise FileNotFoundError(errno.ENOENT, "gone")
        return SimpleNamespace(pid=pid, ppid=0, starttime=1)

    monkeypatch.setattr(supervise, "_stat", stat)
    rows, errors = supervise._rows()
    assert [row.pid for row in rows] == [1] and errors == []

    def denied(pid):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(supervise, "_stat", denied)
    assert supervise._rows()[1]  # any other read failure still stops supervision


def test_platform_reports_missing_pidfd_api(supervise, monkeypatch):
    """AC-3 red: preflight cannot explain a missing kernel API."""
    monkeypatch.delattr(supervise.os, "pidfd_open", raising=False)
    monkeypatch.setattr(supervise.ctypes, "CDLL", lambda *_args, **_kwargs: object())
    with pytest.raises(supervise.Refusal, match="pidfd.*required") as refusal:
        supervise._platform()
    assert refusal.value.code == 2


def test_platform_uses_linux_apis_without_python_pidfd_wrappers(supervise, monkeypatch):
    """AC-3 red: Python builds without pidfd wrappers refuse a capable Linux host."""
    libc = supervise.ctypes.CDLL(None)
    if not all(hasattr(libc, name) for name in ("pidfd_open", "pidfd_send_signal")):
        pytest.skip("native libc pidfd functions unavailable")
    monkeypatch.delattr(supervise.os, "pidfd_open", raising=False)
    monkeypatch.delattr(supervise.signal, "pidfd_send_signal", raising=False)
    assert supervise._platform()


def test_pinned_git_snapshot_survives_moving_ref(project, supervise, monkeypatch):
    """AC-5c red: no pinned config reader supplies the original policy."""
    root = project.root
    before, old = git_out(root, "rev-parse", "HEAD"), git_out(root, "rev-parse", "origin/main")
    original_git = supervise._git

    def moving(worktree, *args):
        result = original_git(worktree, *args)
        if args == ("show-ref", "--verify", "--hash", supervise.TIP):
            assert result.strip().decode() == old
            git(root, "update-ref", supervise.TIP, before)
        return result

    monkeypatch.setattr(supervise, "_git", moving)
    head, branch, raw = supervise._pinned(root)
    assert (head, branch, raw) == (before, "work", project.policy)


def _fake_stat(root, rel, pid, ppid, start, state="S"):
    fields = [state, str(ppid), *["0"] * 17, str(start)]
    return write(root, rel, f"{pid} (a name ) with ) parens) {' '.join(fields)}\n")


def _tcp_table(root, table, *rows):
    fmt = ("  0: {0}:{1:04X} {2}:0000 0A 00000000:00000000 00:00000000 00000000 0 0 {3}\n")
    return write(root, f"self/net/{table}", "  sl  local_address rem_address   st\n" + "".join(
        fmt.format(addr, port, "0" * len(addr), ino) for addr, port, ino in rows))


def test_ipv4_ipv6_and_mapped_addresses(tmp_path, supervise, monkeypatch):
    """AC-9/10a red: no proc TCP decoder or wildcard URL generation."""
    proc = tmp_path / "fake"
    monkeypatch.setattr(supervise, "PROC", proc)
    _tcp_table(proc, "tcp", ("0200007F", 8181, 10), ("00000000", 8182, 11))
    _tcp_table(proc, "tcp6", ("0000000000000000FFFF00000100007F", 8181, 12),
               ("00000000000000000000000001000000", 8181, 13),
               ("00000000000000000000000000000000", 8182, 14))
    rows = supervise._tcp()
    assert [row.address for row in (rows[0], rows[1], rows[3], rows[4])] == [
        "127.0.0.2", "0.0.0.0", "::1", "::",
    ]
    assert str(supervise._ip(rows[2].address).ipv4_mapped) == "127.0.0.1"
    assert [row.inode for row in rows if supervise._loopback(row.address)] == [10, 12, 13]
    assert set(supervise._urls(row for row in rows if row.port == 8182)) == {
        "http://127.0.0.1:8182", "http://[::1]:8182", "http://<LAN-address>:8182",
    }
    (proc / "self/net/tcp6").unlink()
    assert len(supervise._tcp()) == 2
    (proc / "sys/net/ipv6").mkdir(parents=True)
    with pytest.raises(OSError, match="tcp6"):
        supervise._tcp()
    write(proc, "self/net/tcp6", "sl local_address rem_address st\n   busted\n")
    with pytest.raises(supervise.Unobservable, match="malformed TCP row.*tcp6"):
        supervise._tcp()


@pytest.fixture
def observed_proc(tmp_path, supervise, monkeypatch):
    proc, pid, tid, parent = tmp_path / "proc", 300, 301, 239
    monkeypatch.setattr(supervise, "PROC", proc)
    leading = _fake_stat(proc, f"{pid}/stat", pid, parent, 100, "Z")
    task = _fake_stat(proc, f"{pid}/task/{tid}/stat", tid, parent, 101).parent
    (task / "fd").mkdir()
    (task / "fd/9").symlink_to("socket:[12345]")
    (task / "ns").mkdir()
    (task / "ns/net").symlink_to("net:[42]")
    (proc / "self/ns").mkdir(parents=True)
    (proc / "self/ns/net").symlink_to("net:[42]")
    _tcp_table(proc, "tcp", ("0100007F", 8123, 12345))
    # Stub only pidfd acquisition for the fixture's synthetic PID.
    real_pidfd = supervise._pidfd_open
    monkeypatch.setattr(supervise, "_pidfd_open", lambda _pid: real_pidfd(os.getpid()))
    return proc, leading, task, pid, parent


def _scan(supervise, *args):
    with supervise.MemberPins() as pins:
        return supervise._watch(*args, pins)


def test_zombie_leader_with_active_task_contributes_listener(supervise, observed_proc):
    """AC-10b, L-V2 red: a zombie leader's active thread must still be watched."""
    _proc, _leading, _task, pid, parent = observed_proc
    row = supervise._stat(pid)
    state = {"tree": [], "listeners": []}
    path = _proc / "state.json"
    assert _scan(supervise, path, state, parent, row, {"port": 8123, "lan": False,
                                                       "forbidden_ports": []})
    assert state["tree"] == [{"pid": pid, "starttime": 100, "ppid": parent}]


def test_watch_refuses_forbidden_loopback_listener(supervise, observed_proc):
    """AC-9/10 red without the port guard: an extra forbidden listener passes."""
    proc, _leading, task, pid, parent = observed_proc
    original = supervise._stat(pid)
    path, state = proc / "state.json", {"tree": [], "listeners": []}
    policy = {"port": 8123, "lan": False, "forbidden_ports": [8124]}
    with supervise.MemberPins() as pins:
        assert supervise._watch(path, state, parent, original, policy, pins)
        (task / "fd/10").symlink_to("socket:[12346]")
        _tcp_table(proc, "tcp", ("0100007F", 8123, 12345), ("0100007F", 8124, 12346))
        with pytest.raises(supervise.Refusal, match=r"forbidden listener 127\.0\.0\.1:8124"):
            supervise._watch(path, state, parent, original, policy, pins)


def test_watch_refuses_lan_listener_shared_with_child(supervise, observed_proc):
    """L-V3 / AC-10 red without the owner check: the child-shared socket passes."""
    proc, _leading, _task, pid, parent = observed_proc
    original = supervise._stat(pid)
    path, state = proc / "state.json", {"tree": [], "listeners": []}
    policy = {"port": 8123, "lan": True, "forbidden_ports": []}
    _tcp_table(proc, "tcp", ("00000000", 8123, 12345))
    with supervise.MemberPins() as pins:
        assert supervise._watch(path, state, parent, original, policy, pins)
        child = pid + 2
        _fake_stat(proc, f"{child}/stat", child, pid, 102)
        task = _fake_stat(proc, f"{child}/task/{child}/stat", child, pid, 102).parent
        (task / "fd").mkdir()
        (task / "fd/9").symlink_to("socket:[12345]")
        (task / "ns").mkdir()
        (task / "ns/net").symlink_to("net:[42]")
        with pytest.raises(supervise.Refusal, match=r"non-loopback listener 0\.0\.0\.0:8123"):
            supervise._watch(path, state, parent, original, policy, pins)


@pytest.mark.parametrize(("damage", "diagnostic"), [
    ("missing-stat", "missing stat"), ("denied-stat", "denied stat"),
    ("malformed-stat", "malformed stat"), ("denied-fd", "denied fd"),
    ("lost-fd", "missing live PID"), ("denied-ns", "denied netns"),
    ("moved-ns", "namespace mismatch"), ("reused-pid", "changed identity"),
])
def test_watch_refuses_unobservable_process_data(supervise, observed_proc, monkeypatch, damage, diagnostic):
    """AC-10/10b/24c red: incomplete observations cannot produce a ready pass."""
    proc, leading, task, pid, parent = observed_proc
    row = supervise._stat(pid)
    if damage == "missing-stat":
        leading.unlink()
    elif damage == "malformed-stat":
        leading.write_text("garbage")
    elif damage == "lost-fd":
        (task / "fd").rename(task / "fd-gone")
    elif damage == "moved-ns":
        (task / "ns/net").unlink()
        (task / "ns/net").symlink_to("net:[55]")
    elif damage == "reused-pid":
        original = supervise._stat
        calls = 0

        def racing(ident):
            nonlocal calls
            calls += 1
            item = original(ident)
            return item if calls == 1 else item._replace(starttime=999)

        monkeypatch.setattr(supervise, "_stat", racing)
    else:
        attribute = {"denied-stat": "read_text", "denied-fd": "iterdir", "denied-ns": "readlink"}[damage]
        path = {"denied-stat": leading, "denied-fd": task / "fd", "denied-ns": task / "ns/net"}[damage]
        owner = supervise.os if attribute == "readlink" else Path
        original = getattr(owner, attribute)

        def denied(candidate, *args, **kwargs):
            if Path(candidate) == path:
                hint = damage.removeprefix("denied-").replace("ns", "netns")
                raise PermissionError(f"denied {hint}")
            return original(candidate, *args, **kwargs)

        monkeypatch.setattr(owner, attribute, denied)
    with pytest.raises((ValueError, OSError), match=diagnostic):
        _scan(supervise, proc / "state.json", {"tree": [], "listeners": []},
                         parent, row, {"port": 8123, "lan": False, "forbidden_ports": []})


def test_tcp_first_and_fd_reread_prevent_startup_false_conflict(supervise, observed_proc, monkeypatch):
    """AC-24b, L-V5 red: a startup listener needs the TCP-first FD retry."""
    proc, _leading, task, pid, parent = observed_proc
    inode = task / "fd/9"
    original = supervise.os.readlink
    trace = []
    tcp = supervise._tcp

    def tables():
        trace.append("tables")
        return tcp()

    def churn(path):
        if path == inode:
            trace.append("fd")
            if trace.count("fd") == 1:
                raise FileNotFoundError("first link vanished")
        return original(path)

    monkeypatch.setattr(supervise, "_tcp", tables)
    monkeypatch.setattr(supervise.os, "readlink", churn)
    rows = _scan(supervise, proc / "s.json", {"tree": [], "listeners": []}, parent, supervise._stat(pid),
                            {"port": 8123, "lan": False, "forbidden_ports": []})
    assert [row.inode for row in rows] == [12345]
    assert trace == ["tables", "fd", "fd"]


@pytest.mark.parametrize("event", ["mismatch", "replaced-after-open", "not-child", "exited", "live"])
def test_only_kernel_confirmed_live_child_is_signalled(supervise, monkeypatch, event):
    """AC-25/30 red: a PPID candidate alone cannot authorize an operation."""
    row = supervise.Row(os.getpid(), 2, os.getpid(), "S")
    calls = []

    def wait(kind, fd, flags):
        assert kind == supervise.P_PIDFD and flags == supervise.PEEK_FLAGS
        if event == "not-child":
            raise ChildProcessError(errno.ECHILD, "child gone")
        return 0 if event == "exited" else None

    reads = 0

    def observed(_pid):
        nonlocal reads
        reads += 1
        if event == "mismatch":
            return row._replace(ppid=1)
        if event == "replaced-after-open" and reads > 1:
            return row._replace(starttime=999)
        return row

    monkeypatch.setattr(supervise, "_stat", observed)
    monkeypatch.setattr(supervise.os, "waitid", wait)
    monkeypatch.setattr(supervise, "_pidfd_signal", lambda fd, sig: calls.append(sig))
    supervise._signal_child(row, signal.SIGTERM)
    assert calls == ([signal.SIGTERM] if event == "live" else [])


SYNTHETIC_LISTENER = """
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

port, mode = int(sys.argv[1]), sys.argv[2]
sock, peer = socket.socketpair()
fd = sock.fileno()
ino = os.readlink(f"/proc/self/fd/{fd}")
if mode == "adopt":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(90)"],
                             start_new_session=True)
    Path(".synthetic/orphan").write_text(str(child.pid))
tmp = Path(".synthetic/publish")
tmp.write_text(json.dumps([os.getpid(), fd, ino, port]))
tmp.rename(".synthetic/listeners")
while True:
    if Path(".synthetic/change").exists():
        sock.close()
    time.sleep(0.01)
"""


INSTRUMENTATION = """
from pathlib import Path
import json
import os
import sys
import live_supervise as supervisor

tcp = supervisor._tcp

def observed():
    # Keep kernel PID/task/FD checks. Supply only the TCP table row for the
    # fixture's real Unix socket so these cases also run without AF_INET.
    records = tcp()
    try:
        pid, fd, link, port = json.loads(Path(".synthetic/listeners").read_text())
        if os.readlink(f"/proc/{pid}/fd/{fd}") == link:
            records.append(supervisor.Listener("127.0.0.1", port, int(link[8:-1])))
    except FileNotFoundError:
        pass
    return records

supervisor._tcp = observed
"""


@pytest.fixture
def simulated(project):
    _instrument(project, INSTRUMENTATION)
    write(project.root, "workload.py", SYNTHETIC_LISTENER)
    git(project.root, "add", "-A")
    git(project.root, "commit", "-qm", "instrument fixture")
    return project


def test_real_supervisor_and_adopted_child_outlive_starter(simulated):
    """AC-13/15/25 red: no detached ready handshake or descendant teardown."""
    simulated.mode("adopt")
    state = simulated.assert_live(cwd=simulated.root / "docs/process")
    child = int((simulated.root / ".synthetic/orphan").read_text())
    simulated.owned.add(child)
    assert simulated.live("status").returncode == 0
    assert simulated.result(state["run_id"]) is None
    _expect(simulated.live("stop", state["run_id"]), 0, "cancelled")
    assert all(not Path(f"/proc/{pid}").exists() for pid in simulated.owned)


def test_shorter_deadline_is_pinned_and_used(simulated):
    """AC-6/29 red on the reserved CLI: no shortened deadline in the launch or state."""
    now = time.time()
    _expect(simulated.live("start", "--minutes", "2"), 0, "deadline")
    state = simulated.state()
    simulated.owned.update(row["pid"] for row in state["tree"])
    ident = state["run_id"]
    assert _read(simulated.control / "run" / f"{ident}.json")["minutes"] == 2
    assert int(now) + 120 <= state["deadline"] <= int(time.time()) + 120
    _expect(simulated.live("stop", ident), 0, "cancelled")


def test_certifying_merge_execution_waits_on_the_matching_lock(simulated, tmp_path, monkeypatch):
    """AC-20/21/31 red: no live hold blocks the real certifying entry point."""
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    cfg = _read(simulated.root / TESTING)
    cfg.update(merge_suite="mkdir -p .synthetic && touch .synthetic/ran-merge")
    commit(simulated.root, TESTING, json.dumps(cfg), "fixture merge suite")
    # Keep the whole live run in one checkout and the gate in another.
    gate = tmp_path / "certifying"
    git(simulated.root, "worktree", "add", "--detach", str(gate), "HEAD")
    state = simulated.assert_live()
    select_script = gate / "scripts/process/test_select.py"
    args = ("run", "--class", "merge", "--certify")
    blocked = run_py(select_script, *args, cwd=gate)
    _expect(blocked, 75, "wait budget")
    assert not (gate / ".synthetic/ran-merge").exists()
    certs = simulated.root / ".git/process-certificates/merge"
    assert not certs.exists() or not list(certs.iterdir())

    separate = tmp_path / "divergent"
    git(simulated.root, "worktree", "add", "--detach", str(separate), "HEAD")
    commit(separate, TESTING, json.dumps({**cfg, "lane_dir": str(tmp_path / "other-lanes")}), "other lane")
    _expect(run_py(separate / "scripts/process/test_select.py", *args, cwd=separate), 0,
            "merge certificate written")
    assert (separate / ".synthetic/ran-merge").is_file()
    assert simulated.live("status").returncode == 0

    _expect(simulated.live("stop", state["run_id"]), 0, "cancelled")
    _expect(run_py(select_script, *args, cwd=gate), 0, "merge certificate written")
    assert (gate / ".synthetic/ran-merge").is_file()
    assert list(certs.iterdir())


def test_stop_for_another_run_does_not_cancel_current_run(simulated):
    """AC-33/36 red: stop cannot bind a request to the supplied ID."""
    state = simulated.assert_live()
    other = "a" * 16
    _expect(simulated.live("stop", other), 75, "not the published active run")
    assert not (simulated.control / "stop" / other).exists()
    assert simulated.live("status").returncode == 0
    _expect(simulated.live("stop", state["run_id"]), 0, "cancelled")


def test_member_is_kept_until_pidfd_and_task_directory_prove_departure(supervise, observed_proc, monkeypatch):
    """L-V2 red: a PID missing from the new PPID walk has no retained proof."""
    proc, leading, task, pid, parent = observed_proc
    row = supervise._stat(pid)
    path, state = proc / "state.json", {"tree": [], "listeners": []}
    normal = supervise._polled
    readable = False

    def polled(fd, events):
        return readable or normal(fd, events)

    monkeypatch.setattr(supervise, "_polled", polled)
    policy = {"port": 8123, "lan": False, "forbidden_ports": []}
    with supervise.MemberPins() as pins:
        assert supervise._watch(path, state, parent, row, policy, pins)
        # Reparent between proc enumeration and teardown. Keep the known
        # identity until the pinned process has exited and tasks are gone.
        _fake_stat(proc, leading.relative_to(proc), pid, parent + 8, 100, "Z")
        readable = True
        assert supervise._watch(path, state, parent, row, policy, pins)
        assert state["tree"][0]["pid"] == pid
        (task / "fd/9").unlink()
        (task / "fd").rmdir()
        (task / "ns/net").unlink()
        (task / "ns").rmdir()
        (task / "stat").unlink()
        task.rmdir()
        _tcp_table(proc, "tcp")
        assert supervise._watch(path, state, parent, row, policy, pins) == []
        assert state["tree"] == []


@pytest.mark.parametrize("stage", [
    "stat", "netns", "fd", "after-fd", "dead-netns", "dead-fd", "dead-after-fd",
])
def test_thread_exit_does_not_hide_surviving_listener(supervise, observed_proc, monkeypatch, stage):
    """AC-10b, L-V2 red: ordinary thread exit aborts the scan or credits stale sockets."""
    proc, _leader, _task, pid, parent = observed_proc
    tid = pid + 2
    rel = f"{pid}/task/{tid}/stat"
    task = _fake_stat(proc, rel, tid, parent, 102).parent
    (task / "fd").mkdir()
    (task / "fd/9").symlink_to("socket:[54321]")
    (task / "ns").mkdir()
    (task / "ns/net").symlink_to("net:[42]")
    parse_stat, readlink, fd_links = supervise._parse_stat, os.readlink, supervise._fd_links

    def exit_task():
        if stage.startswith("dead-"):
            _fake_stat(proc, rel, tid, parent, 102, "Z")
        else:
            shutil.rmtree(task)

    def parse(path, ident):
        if ident == tid and stage == "stat":
            exit_task()
        return parse_stat(path, ident)

    def link(path, *args, **kwargs):
        if path == task / "ns/net" and stage in ("netns", "dead-netns"):
            exit_task()
            if stage == "dead-netns":
                raise PermissionError("task exited during namespace read")
        return readlink(path, *args, **kwargs)

    def links(path):
        if path != task / "fd":
            return fd_links(path)
        if stage in ("fd", "dead-fd"):
            exit_task()
            if stage == "dead-fd":
                raise PermissionError("task exited during FD scan")
        sockets = fd_links(path)
        if stage in ("after-fd", "dead-after-fd"):
            exit_task()
        return sockets

    monkeypatch.setattr(supervise, "_parse_stat", parse)
    monkeypatch.setattr(os, "readlink", link)
    monkeypatch.setattr(supervise, "_fd_links", links)
    with supervise.MemberPins() as pins:
        row = supervise._stat(pid)
        pins.update({pid: row})
        assert supervise._member_fds(row, pins.rows[pid][1], "net:[42]") == {12345}


@pytest.mark.parametrize("last_check", [False, True])
def test_member_can_exit_during_identity_check(supervise, observed_proc, monkeypatch, last_check):
    """AC-10b, L-V2 red: reaping between pidfd poll and stat raises changed identity."""
    _proc, leading, _task, pid, _parent = observed_proc
    stat_for = supervise._stat
    row = stat_for(pid)
    checks = 0
    exited = False

    def stat_with_exit(ident):
        nonlocal checks, exited
        checks += 1
        if checks == (2 if last_check else 1):
            shutil.rmtree(leading.parent)
            exited = True
        return stat_for(ident)

    monkeypatch.setattr(supervise, "_stat", stat_with_exit)
    monkeypatch.setattr(supervise, "_polled", lambda _fd, _events: exited)
    fd = supervise._pidfd_open(pid)
    try:
        assert supervise._member_fds(row, fd, "net:[42]") is None
    finally:
        os.close(fd)


@pytest.mark.parametrize("reuse", ["before-scan", "during-scan", "denied-during-scan"])
def test_exited_pin_is_not_kept_for_a_reused_pid(supervise, observed_proc, monkeypatch, reuse):
    """AC-10b/30, L-V2 red: the successor's task directory keeps a reaped pin alive."""
    proc, leading, _task, pid, parent = observed_proc
    task_dir = leading.parent / "task"
    row = supervise._stat(pid)
    iterdir = Path.iterdir

    def replace():
        _fake_stat(proc, leading.relative_to(proc), pid, parent + 8, 999)

    def scan(path):
        if path == task_dir:
            replace()
            if reuse == "denied-during-scan":
                raise PermissionError("replacement task directory is private")
        return iterdir(path)

    with supervise.MemberPins() as pins:
        pins.update({pid: row})
        monkeypatch.setattr(supervise, "_polled", lambda _fd, _events: True)
        if reuse == "before-scan":
            replace()
        else:
            monkeypatch.setattr(Path, "iterdir", scan)
        tree = {}
        pins.update(tree)
        assert tree == pins.rows == {}
        assert supervise._stat(pid).starttime == 999


@pytest.mark.parametrize("outcome", ["gone", "reused", "still-present"])
def test_child_exit_before_pidfd_open(supervise, observed_proc, monkeypatch, outcome):
    """AC-10b/30, L-V2 red: ESRCH from a vanished child aborts observation."""
    proc, leading, _task, pid, parent = observed_proc
    tree = {pid: supervise._stat(pid)}

    def lookup(_pid):
        if outcome != "still-present":
            shutil.rmtree(leading.parent)
        if outcome == "reused":
            _fake_stat(proc, leading.relative_to(proc), pid, parent + 8, 999)
        raise ProcessLookupError(errno.ESRCH, "child exited before pin")

    monkeypatch.setattr(supervise, "_pidfd_open", lookup)
    with supervise.MemberPins() as pins:
        if outcome == "still-present":
            with pytest.raises(supervise.Unobservable, match=f"cannot pin observed PID {pid}"):
                pins.update(tree)
        else:
            pins.update(tree)
            assert tree == pins.rows == {}


def test_stat_accepts_raw_bytes_in_process_name(supervise, observed_proc):
    """AC-10b red: a foreign process name outside UTF-8 aborts the proc walk."""
    _proc, leading, _task, pid, _parent = observed_proc
    row = supervise._stat(pid)
    leading.write_bytes(leading.read_bytes().replace(b"a name", b"a \xff name"))
    assert supervise._stat(pid) == row


def test_reap_consumes_adopted_child_with_reused_workload_pid(supervise, monkeypatch):
    """AC-15/25 red: Popen.poll leaves the adopted zombie pending forever."""
    reaped, peeks = [], 0
    workload = SimpleNamespace(pid=300, returncode=0, poll=lambda: 0)

    def waitid(which, ident, flags):
        nonlocal peeks
        assert (which, ident, flags) == (os.P_ALL, 0, supervise.PEEK_FLAGS)
        if reaped:
            raise ChildProcessError
        peeks += 1
        assert peeks == 1, "adopted zombie is still pending"
        return SimpleNamespace(si_pid=workload.pid)

    def waitpid(pid, flags):
        assert flags == os.WNOHANG
        reaped.append(pid)
        return pid, 0

    monkeypatch.setattr(os, "waitid", waitid)
    monkeypatch.setattr(os, "waitpid", waitpid)
    assert supervise._reap(workload)
    assert reaped == [workload.pid]


def test_teardown_reports_only_final_pass_errors(supervise, monkeypatch, tmp_path):
    """AC-15/25 red: each reap failure keeps errors from earlier passes."""
    now = time.monotonic()
    ticks = iter([now, now + 1, now + supervise.KILL_BUDGET_S + 1])
    failures = iter(["previous reap failure", "current reap failure"])

    def reap(_workload):
        raise OSError(next(failures))

    monkeypatch.setattr(supervise, "_clock", lambda: next(ticks))
    monkeypatch.setattr(supervise, "_reap", reap)
    monkeypatch.setattr(supervise.time, "sleep", lambda _seconds: None)
    assert supervise._teardown(tmp_path / "state.json", {}, None, None) == "current reap failure"


def test_teardown_retains_child_evidence_with_unreadable_tcp(supervise, observed_proc, monkeypatch):
    """AC-16/24d/25 red: a TCP read error drops the newly observed child evidence."""
    proc, leading, _task, pid, _parent = observed_proc
    _fake_stat(proc, leading.relative_to(proc), pid, os.getpid(), 100)
    (proc / "self/net/tcp").unlink()
    now = time.monotonic()
    ticks = iter([now, now + 1, now + supervise.KILL_BUDGET_S + 1])
    monkeypatch.setattr(supervise, "_clock", lambda: next(ticks))
    monkeypatch.setattr(supervise, "_reap", lambda _workload: False)
    monkeypatch.setattr(supervise, "_signal_child", lambda _row, _sig: None)
    previous_listeners = [{"address": "127.0.0.1", "port": 8123}]
    state = {"tree": [], "listeners": previous_listeners, "ports": [8123]}
    path = proc / "state.json"
    with supervise.MemberPins() as pins:
        detail = supervise._teardown(path, state, None, pins)
        assert f"child absence unproven; observed PIDs [{pid}]" in detail
        assert "self/net/tcp" in detail
        assert set(pins.rows) == {pid}
    saved = _read(path)
    assert saved["tree"] == [supervise._stat(pid).saved()]
    assert saved["listeners"] == previous_listeners


def _instrument(project, source):
    path = project.root / SCRIPT
    text = path.read_text()
    write(project.root, SCRIPT, text.replace('if __name__ == "__main__":', source +
                                              '\nif __name__ == "__main__":'))


@pytest.fixture
def status_state(project, supervise):
    row = supervise._stat(os.getpid())
    return {
        "v": 1, "run_id": "d" * 16, "boot_id": supervise._platform(),
        "supervisor": {"pid": row.pid, "starttime": row.starttime}, "worktree": str(project.root),
        "branch": "work", "start_head": git_out(project.root, "rev-parse", "HEAD"),
        "deadline": None, "lane_lock": str(project.lane_lock), "lane_held": False,
        "ports": [], "tree": [], "listeners": [], "phase": "starting",
    }


@pytest.mark.parametrize(("scenario", "code", "diagnostic", "show_id"), [
    ("idle", 3, "no live run", False),
    ("locked-empty", 75, "no published active run", False),
    ("starting", 75, "starting", True),
    ("running", 0, "running", True),
    ("stopping", 75, "stopping", True),
    ("locked-result", 75, "no published active run", False),
    ("stopped", 3, "stopped — cancelled", True),
    ("abandoned", 1, "live.lock is free without a result", True),
    ("unresolved", 1, "unresolved", True),
    ("old-boot", 75, "no published active run", False),
    ("reused-pid", 75, "published supervisor identity is no longer live", False),
    ("unknown-lock", 1, "cannot determine live.lock status", False),
    ("unknown-identity", 1, "restricted supervisor stat", False),
])
def test_status_transition_and_error_diagnostics(project, supervise, status_state, scenario, code,
                                                 diagnostic, show_id):
    """AC-18, L-V7 red on the reserved CLI: no status transition or reason is reported."""
    ident = status_state["run_id"]
    if scenario == "old-boot":
        status_state["boot_id"] = "aa0db9d4-dfcf-4bfc-9933-2b310209caf8"
    if scenario == "reused-pid":
        status_state["supervisor"]["starttime"] += 1
    if scenario in ("running", "stopping"):
        status_state["phase"] = scenario
    if scenario not in ("idle", "locked-empty"):
        _json(project.root, f"{STATE}/state.json", status_state)
    if scenario in ("locked-result", "stopped", "unresolved"):
        phase = "unresolved" if scenario == "unresolved" else "stopped"
        supervise._publish_result(project.control, ident, phase, "cancelled", 1)
    if scenario == "unknown-lock":
        _instrument(project, '''
import lane
lane.peek = lambda _lock: None
''')
    if scenario == "unknown-identity":
        _instrument(project, '''
import live_supervise as supervisor
def denied(_pid):
    raise PermissionError("restricted supervisor stat")
supervisor._stat = denied
''')
    lock = None
    if scenario not in ("idle", "stopped", "abandoned", "unresolved"):
        lock = supervise._lock(project.control)
        assert lock is not None
    try:
        got = project.live("status")
        _expect(got, code, diagnostic)
        assert (ident in got.stdout + got.stderr) is show_id
        assert (supervise.CLEAR in got.stdout) is (scenario in ("abandoned", "unresolved"))
    finally:
        if lock is not None:
            os.close(lock)


@pytest.mark.parametrize(("finish", "code", "diagnostic"), [
    (None, 75, "starting"),
    ("stopped", 3, "stopped — deadline"),
    ("unresolved", 1, "unresolved — deadline"),
])
def test_status_rechecks_snapshot_after_concurrent_publication(
    project, supervise, status_state, monkeypatch, capsys, finish, code, diagnostic,
):
    """AC-18/L-V7 red: a stale free lock and missing result print bogus clearing advice."""
    ident = status_state["run_id"]
    probes = 0

    def peek(control):
        nonlocal probes
        probes += 1
        if probes == 1:
            _json(project.root, f"{STATE}/state.json", status_state)
            return True  # A start published after the first free probe.
        if finish:
            supervise._publish_result(control, ident, finish, "deadline", 1)
        return finish is not None

    monkeypatch.setattr(supervise, "_peek", peek)
    assert supervise._status(project.control, status_state["boot_id"]) == code
    out = capsys.readouterr().out
    assert f"run {ident} {diagnostic}" in out
    assert (supervise.CLEAR in out) is (finish == "unresolved")


@pytest.mark.parametrize(("damage", "diagnostic"), [
    ("corrupt", "failed config/platform"), ("platform", "unsupported platform"),
    ("subreaper", "subreaper verification failed"),
])
def test_early_failure_has_own_result_and_preserves_prior_state(project, supervise, damage, diagnostic):
    """AC-4 red: no attributable early refusal result or preserved state."""
    old_id = "0" * 16
    row = supervise._stat(os.getpid())
    prior = {
        "v": 1, "run_id": old_id, "boot_id": supervise._platform(),
        "supervisor": {"pid": row.pid, "starttime": row.starttime}, "worktree": str(project.root),
        "branch": "old", "start_head": git_out(project.root, "rev-parse", "HEAD"),
        "deadline": None, "lane_lock": str(project.lane_lock), "lane_held": False,
        "ports": [], "tree": [], "listeners": [], "phase": "starting",
    }
    _json(project.root, f"{STATE}/state.json", prior)
    supervise._publish_result(project.control, old_id, "stopped", "cancelled", 1)
    override = {
        "corrupt": '    (Path(sys.argv[2]) / "run" / (sys.argv[3] + ".json")).write_text("{")',
        "platform": '    def denied_pidfd(_pid): raise OSError("pidfd denied by fixture")\n'
                    '    supervisor._pidfd_open = denied_pidfd',
        "subreaper": '    supervisor._prctl = lambda _option, _arg: None',
    }[damage]
    _instrument(project, 'from pathlib import Path\nimport live_supervise as supervisor\n'
                         'if sys.argv[1] == "_supervise":\n' + override + '\n')
    got = project.live("start")
    _expect(got, 2, diagnostic)
    ident = got.stdout.split()[1]
    assert ident != old_id and project.state() == prior
    assert project.result(ident)["phase"] == "stopped"
    assert project.result(ident)["start_exit"] == 2


def test_crash_recovery_reports_live_child_and_blocks_successor(simulated):
    """AC-16/17/36, L-V1 and L-V7 red: abandoned runs need immutable unresolved evidence."""
    simulated.mode("adopt")
    state = simulated.assert_live()
    child = int((simulated.root / ".synthetic/orphan").read_text())
    simulated.owned.add(child)
    _eventually(lambda: child in {row["pid"] for row in simulated.state()["tree"]})
    try:
        os.kill(state["supervisor"]["pid"], signal.SIGKILL)
        _eventually(lambda: simulated.live("status").returncode == 1)
        _expect(simulated.live("stop"), 1, f"surviving PID {child}")
        assert simulated.result(state["run_id"])["phase"] == "unresolved"
        _expect(simulated.live("status"), 1, "unresolved")
        (simulated.root / TESTING).unlink()
        _expect(simulated.live("start"), 1, "manual inspection")
        assert Path(f"/proc/{child}").exists()
    finally:
        os.kill(child, signal.SIGKILL)
        simulated.owned.discard(child)


@pytest.mark.parametrize("message", [b"", b"ready garbage\n", b"busy anything\n"])
def test_nonready_pipe_never_returns_zero(project, supervise, message):
    """L-V4 red: no explicit ready attestation on EOF or malformed replies."""
    ident = "1" * 16
    supervise._publish_result(project.control, ident, "stopped", "deadline", 0)

    class Starter:
        def wait(self, *, timeout):
            assert timeout == supervise.STOP_WAIT_S

    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, message)
        os.close(write_fd)
        assert supervise._startup_outcome(Starter(), read_fd, project.control, ident,
                                          supervise._policy(project.policy), str(project.lane_lock.parent)) == 1
    finally:
        os.close(read_fd)


def test_timed_out_starter_only_terminates_its_owned_process(project, supervise, monkeypatch):
    """AC-29/L-V4 red: a stalled launch must report its retained lock."""
    calls = []

    class StalledStarter:
        def terminate(self):
            calls.append("terminate")

        def wait(self, *, timeout):
            calls.append(timeout)
            raise subprocess.TimeoutExpired("stalled", timeout)

    monkeypatch.setattr(supervise, "_receive", lambda *_args: (None, True))
    with pytest.raises(supervise.Refusal, match="live.lock may still be held") as refusal:
        supervise._startup_outcome(StalledStarter(), 3, project.control, "1" * 16,
                                   supervise._policy(project.policy), str(project.lane_lock.parent))
    assert refusal.value.code == 1 and calls == ["terminate", supervise.STOP_WAIT_S]


@pytest.mark.parametrize(("change", "reason"), [("drop", "lost qualifying listener"), ("expire", "deadline")])
def test_watch_ends_real_workload_on_listener_loss_or_deadline(simulated, change, reason):
    """AC-10/14/24 red: no running watch with loss and deadline transitions."""
    _instrument(simulated, """
if sys.argv[1] == "_supervise":
    boottime = supervisor._clock
    supervisor._clock = lambda: boottime() + (900 if Path(".synthetic/expire").exists() else 0)
""")
    state = simulated.assert_live()
    write(simulated.root, ".synthetic/change" if change == "drop" else ".synthetic/expire", "")
    result = _eventually(lambda: simulated.result(state["run_id"]))
    assert result["phase"] == "stopped" and result["reason"] == reason


@pytest.mark.parametrize("fatal", [True, False])
def test_child_setup_parent_death_is_required_and_oom_is_best_effort(supervise, monkeypatch, capfd, fatal):
    """AC-29 red: child must refuse missing parent-death protection but tolerate OOM adjustment errors."""
    calls = []

    def prctl(option, sig):
        calls.append((option, sig))
        if fatal:
            raise OSError("parent-death denied")

    def denied(_path, *_args, **_kwargs):
        raise OSError("OOM adjustment denied")

    def exit_child(code):
        raise SystemExit(code)

    monkeypatch.setattr(supervise, "_prctl", prctl)
    monkeypatch.setattr(supervise.os, "_exit", exit_child)
    monkeypatch.setattr(Path, "write_text", denied)
    if fatal:
        with pytest.raises(SystemExit) as exc:
            supervise._child_setup(os.getppid())
        assert exc.value.code == 127
        assert "parent-death setup failed" in capfd.readouterr().err
    else:
        supervise._child_setup(os.getppid())
    assert calls == [(1, signal.SIGKILL)]


def test_detached_result_is_published_after_the_lane_is_released(simulated):
    """AC-21/31/36 red: need pinned metadata without Git and ordered result publication."""
    _instrument(simulated, """
if sys.argv[1] == "_supervise":
    import lane
    def forbidden(*args, **kwargs):
        raise AssertionError("Git after detach")
    supervisor.process_git.git_run = forbidden
    lane._registered = forbidden
    publish = supervisor._publish_result
    def result(control, ident, *args):
        state = supervisor._read_state(control)
        assert lane.peek(Path(state["lane_lock"])) is True, "result before lane release"
        return publish(control, ident, *args)
    supervisor._publish_result = result
""")
    state = simulated.assert_live()
    _expect(simulated.live("stop", state["run_id"]), 0, "cancelled")
    assert simulated.result(state["run_id"])["phase"] == "stopped"


def test_foreign_listener_after_ready_survives_and_leaves_result_unresolved(simulated):
    """AC-24b/24d red: an armed foreign listener must block a clean terminal result."""
    _instrument(simulated, """
tcp_with_workload = supervisor._tcp
def with_foreign():
    rows = tcp_with_workload()
    try:
        pid, fd, link, port = json.loads(Path(".synthetic/foreign").read_text())
        if os.readlink(f"/proc/{pid}/fd/{fd}") == link:
            rows.append(supervisor.Listener("127.0.0.2", port, int(link[8:-1])))
    except FileNotFoundError:
        pass
    return rows
supervisor._tcp = with_foreign
supervisor.KILL_BUDGET_S = 2.5
supervisor.KILL_AFTER_S = 1.0
""")
    state = simulated.assert_live()
    first, second = socket.socketpair()
    with first, second:
        fd = first.fileno()
        link = os.readlink(f"/proc/self/fd/{fd}")
        _json(simulated.root, ".synthetic/add-foreign", [os.getpid(), fd, link, simulated.port]).rename(
            simulated.root / ".synthetic/foreign")
        result = _eventually(lambda: simulated.result(state["run_id"]))
        assert result["phase"] == "unresolved" and "conflict on configured port" in result["reason"]
        assert "armed ports still listening" in result["detail"]
        assert os.write(fd, b"still owned") == len(b"still owned")
        assert os.read(second.fileno(), 32) == b"still owned"
    _expect(simulated.live("stop"), 1, "manual inspection")


def test_ready_timeout_has_log_tail_and_releases_lane(project):
    """AC-14/22/24 red: a workload without a listener must report not-ready with evidence."""
    write(project.root, "workload.py", "import time\nprint('started without a listener', flush=True)\ntime.sleep(90)\n")
    # Keep the fixture change on the work side when its policy is updated.
    git(project.root, "add", "workload.py")
    git(project.root, "commit", "-qm", "listener never starts")
    project.policy["ready_timeout"] = 1
    project.pin()
    _expect(project.live("start"), 1, "not-ready")
    state = project.state()
    result = project.result(state["run_id"])
    assert "started without a listener" in result["detail"]
    assert result["phase"] == "stopped" and result["start_exit"] == 1
    _expect(project.live("stop"), 0, "not-ready")


@pytest.mark.parametrize("replace_before_read", [True, False])
def test_stop_pins_old_result_when_successor_is_published(project, supervise, monkeypatch, capsys,
                                                         replace_before_read):
    """AC-33/36 red: a racing stop must still resolve only the caller's original ID."""
    old, successor = "b" * 16, "c" * 16
    monkeypatch.setattr(supervise, "_lock", lambda _control: None)

    def state(_control):
        seen = {"run_id": successor if replace_before_read else old}
        supervise._publish_result(project.control, old, "stopped", "deadline", 0)
        return seen

    monkeypatch.setattr(supervise, "_read_state", state)
    assert supervise._stop(project.control, supervise._platform(), old) == 0
    assert f"run {old} stopped — deadline" in capsys.readouterr().out
    assert not (project.control / "stop" / successor).exists()
    assert not (project.control / "stop" / old).exists()


def test_recovery_reports_only_matching_boot_and_pid_generation(supervise, monkeypatch):
    """AC-17, L-V1 red: boot or PID reuse cannot identify a recorded survivor."""
    boot = "a747f6e1-bd5e-47dd-a272-fbdb2c12f828"
    current = {
        101: supervise.Row(101, 29, 0, "S"),
        102: supervise.Row(102, 12, 0, "S"),
        103: supervise.Row(103, 44, 0, "S"),
    }

    def stat_for(pid):
        if pid == 103:
            raise PermissionError("restricted stat")
        return current[pid]

    monkeypatch.setattr(supervise, "_stat", stat_for)
    state = {"boot_id": boot, "ports": [],
             "supervisor": {"pid": 101, "starttime": 28},
             "tree": [{"pid": 102, "starttime": 12}, {"pid": 103, "starttime": 44}]}
    detail = supervise._recovery_evidence(state, boot)
    assert "surviving PID 102 start 12" in detail
    assert "unreadable identity PID 103: restricted stat" in detail
    assert "101" not in detail
    assert supervise._recovery_evidence(state, "aa0db9d4-dfcf-4bfc-9933-2b310209caf8") == "boot ID changed"


def test_failed_lane_status_write_does_not_run_git_or_start_workload(project):
    """AC-31 red: an error unwinding a hold must keep the original worktree and release the lock."""
    _instrument(project, """
import live_supervise as supervisor
if sys.argv[1] == "_supervise":
    import lane
    def forbidden(*args, **kwargs):
        raise AssertionError("Git after detach")
    def denied(*args, **kwargs):
        raise OSError("lane status write denied")
    lane._registered = forbidden
    lane._write_status = denied
""")
    _expect(project.live("start"), 1, "lane status write denied")
    assert not (project.root / ".synthetic/workload").exists()
    assert project.state()["ports"] == []
    lock = load_script(project.root / "scripts/process/lane.py")
    assert lock.peek(project.lane_lock) is True
