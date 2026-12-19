"""pytest_heal — the evidence a narrowed re-run needs (#490, docs/process/testing.md,
"Healing a red run").

Loaded through `PYTEST_PLUGINS` in a certifying run, inert unless
`PROCESS_HEAL_DIR` names a folder. Every top-level pytest session claims the next
place `n` in that folder and, at its very end, writes `<n>.json`: its key (rootdir,
args, cwd, interpreter; on a remote lane relative to its run clone), the items it kept, each item's phase outcomes, the failed
ids with their parameters, collection errors, early stops, the plugins that can
change the exit, and the exit pytest returns.

With `PROCESS_HEAL_IDS` (the re-run) a session reads the entry at its own place:
with the same key and a list of ids it keeps exactly those items (deselected after
`-k`/`-m`, never by skipping collection: a collection error stays visible); with
`ids: null`, an unknown key or no entry it runs whole. A session asked to keep
nothing, whose items all passed in the first run, exits 0 instead of 5.

v2.136 Q (#490): an ids file with `"mode": "quarantine"` whose `attempt` is this
session's `PROCESS_HEAL_ATTEMPT` is a quarantine replay: the session runs whole except
the entry's `skip` ids, deselected after collection like the narrowed re-run's. Every
other attempt reads the file as above and ignores `skip`.

A nested pytest (a test that runs pytest, in a subprocess or in-process) is no top
session: the first session of a process tree claims `PROCESS_HEAL_TOP`, and an
in-process session has its own plugin manager, which the recorder never joins.
xdist workers act only on what their controller hands them (`workerinput`).
Kept importable by old interpreters: no syntax newer than Python 3.6.
"""
import json
import os
import sys
import time

import pytest

DIR_ENV = "PROCESS_HEAL_DIR"
IDS_ENV = "PROCESS_HEAL_IDS"
TOP_ENV = "PROCESS_HEAL_TOP"
# set by a remote lane (lane.py) to its run clone: each run has its own clone, so the
# key names paths inside it relative to it — the first run and the re-run compare equal
BASE_ENV = "PROCESS_HEAL_BASE"
SIDE_KEY = "process_heal"
# plugins whose sessionfinish / terminal_summary hooks are known: the core, xdist,
# pytest-cov (its fail-under shows as testsfailed above the failed ids), this one
ALLOWED = ("_pytest", "xdist", "pytest_cov", "pytest_heal", "pluggy")
_CLAIMED = []


def _module(plugin):
    if type(plugin).__name__ == "module":
        return getattr(plugin, "__name__", "?")
    return type(plugin).__module__ or "?"


def _foreign_hooks(config):
    out = set()
    for hook in ("pytest_sessionfinish", "pytest_terminal_summary"):
        caller = getattr(config.pluginmanager.hook, hook, None)
        for impl in (caller.get_hookimpls() if caller is not None else []):
            mod = _module(impl.plugin)
            if not any(mod == a or mod.startswith(a + ".") for a in ALLOWED):
                out.add("%s:%s" % (hook, mod))
    return sorted(out)


def _claim(folder):
    os.makedirs(folder, exist_ok=True)
    n = 0
    while True:
        try:
            fd = os.open(os.path.join(folder, "%04d.claim" % n), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return n
        except FileExistsError:
            n += 1


def _base():
    """The run clone a remote lane names, or None: only an absolute folder that is no
    file-system root (a relative or `/` base would make every path "inside" it)."""
    base = os.environ.get(BASE_ENV)
    if not base or not os.path.isabs(base):
        return None
    base = os.path.realpath(base)
    return None if os.path.dirname(base) == base else base


def _key(config):
    """rootdir, args, cwd, interpreter. Under a run clone (`PROCESS_HEAL_BASE`) a path
    inside it — also the value of a `--flag=value` arg, also the interpreter (a venv in
    the clone: its folder resolved, its name kept, a venv's python is a symlink out) —
    is the tagged pair ["clone", "<prefix>", "<path relative to the clone>"], which no
    literal arg can equal."""
    p = config.invocation_params
    base = _base()

    def inside(path):
        real = os.path.realpath(path)
        if real == base or real.startswith(base.rstrip(os.sep) + os.sep):
            return os.path.relpath(real, base).replace(os.sep, "/")
        return None

    def rel(path, flag=True):
        path = str(path)
        if base is None:
            return path
        prefix, value = "", path
        if flag and path.startswith("-") and "=" in path:
            prefix, value = path.split("=", 1)
            prefix += "="
            word, colon, rest = value.partition(":")
            # v2.118 #497 B5: `--cov-report=json:<clone>/c.json` — a `<word>:` sub-prefix
            if colon and word.isidentifier() and os.path.isabs(rest) and inside(rest) is not None:
                prefix, value = prefix + word + ":", rest
        if os.path.isabs(value):
            r = inside(value)
            if r is not None:
                return ["clone", prefix, r]
        return path

    exe = sys.executable
    if base is not None and exe and os.path.isabs(exe):
        r = inside(os.path.dirname(exe))
        if r is not None:
            exe = ["clone", "", r + "/" + os.path.basename(exe)]
    return [rel(config.rootpath, False), [rel(a) for a in p.args], rel(p.dir, False), exe]


def _state(config):
    return getattr(config, "_process_heal", None)


class _Recorder:
    """Registered on the top session's own plugin manager only: an in-process nested
    session (pytester) has its own manager and never reaches it. Under xdist the
    controller receives every worker's reports here."""

    def __init__(self, st):
        self.st = st

    def pytest_runtest_logreport(self, report):
        st = self.st
        phases = st["phases"].setdefault(report.nodeid, {})
        if report.failed and not hasattr(report, "wasxfail"):
            st["testsfailed_reports"] += 1
        outcome = "failed" if report.failed else ("skipped" if report.skipped else "passed")
        if hasattr(report, "wasxfail"):
            outcome = "xfail"
        if phases.get(report.when) not in ("failed",):
            phases[report.when] = outcome
        params = getattr(report, "process_heal_params", None)
        if params is not None:
            st["params"].setdefault(report.nodeid, [])
            if params not in st["params"][report.nodeid]:
                st["params"][report.nodeid].append(params)

    def pytest_collectreport(self, report):
        if report.failed:
            self.st["collect_errors"] += 1

    def pytest_keyboard_interrupt(self, excinfo):
        self.st["interrupted"] = True

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        if error:
            self.st["nodes_down"] += 1

    @pytest.hookimpl(optionalhook=True)
    def pytest_handlecrashitem(self, crashitem, report, sched):
        self.st["nodes_down"] += 1

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):
        if self.st["items"] is None:
            self.st["items"] = list(ids)

    def pytest_sessionstart(self, session):
        self.st["session"] = session


def pytest_configure(config):
    worker = getattr(config, "workerinput", None)
    if worker is not None:
        config._process_heal_worker = worker.get(SIDE_KEY)
        return
    folder = os.environ.get(DIR_ENV)
    if not folder or os.environ.get(TOP_ENV) or _CLAIMED:
        return
    _CLAIMED.append(os.getpid())
    os.environ[TOP_ENV] = str(os.getpid())
    n = _claim(folder)
    key = _key(config)
    select, known, skip = None, False, None
    ids = os.environ.get(IDS_ENV)
    if ids:
        try:
            with open(ids, encoding="utf-8") as fh:
                data = json.load(fh)
            sessions = data.get("sessions", [])
        except (OSError, ValueError, AttributeError):
            data, sessions = {}, []
        if not isinstance(sessions, list):
            sessions = []
        attempt = os.environ.get("PROCESS_HEAL_ATTEMPT")
        # the quarantine replay: only the attempt the file names (never a narrowed re-run)
        replay = data.get("mode") == "quarantine" and bool(attempt) and data.get("attempt") == attempt
        entry = sessions[n] if n < len(sessions) and isinstance(sessions[n], dict) else None
        if entry is not None and entry.get("key") == key:
            known = True
            if replay:
                skip = sorted(str(i) for i in entry["skip"]) if isinstance(entry.get("skip"), list) else []
            elif isinstance(entry.get("ids"), list):
                select = [str(i) for i in entry["ids"]]
    st = {"folder": folder, "n": n, "key": key, "select": select, "known": known, "skip": skip,
          "start": time.time(),
          "items": None, "phases": {}, "params": {}, "testsfailed_reports": 0, "collect_errors": 0,
          "interrupted": False, "nodes_down": 0, "session": None}
    config._process_heal = st
    config.pluginmanager.register(_Recorder(st), "process_heal_recorder")


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    st = _state(node.config)
    if st is not None:
        node.workerinput[SIDE_KEY] = {"select": st["select"], "skip": st["skip"]}


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    st = _state(config)
    side = st if st is not None else (getattr(config, "_process_heal_worker", None) or {})
    skip = side.get("skip")
    if skip:  # the quarantine replay: those ids out, everything else whole
        gone = set(skip)
        drop = [i for i in items if i.nodeid in gone]
        if drop:
            config.hook.pytest_deselected(items=drop)
        items[:] = [i for i in items if i.nodeid not in gone]
    select = side.get("select")
    if select is None:
        return
    want = set(select)
    keep = [i for i in items if i.nodeid in want]
    drop = [i for i in items if i.nodeid not in want]
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep


def pytest_collection_finish(session):
    st = _state(session.config)
    if st is not None and st["items"] is None and session.items:
        st["items"] = [i.nodeid for i in session.items]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    if call.when != "call":
        return
    spec = getattr(item, "callspec", None)
    if spec is not None:
        try:
            value = repr(sorted(spec.params.items()))
        except Exception:  # noqa: BLE001 — an unprintable parameter: unstable
            value = "<unprintable at 0x0>"
        outcome.get_result().process_heal_params = value


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """The sidecar, written last: after every sessionfinish hook and the terminal
    summary, so the exit it records is the one pytest returns (`wrap_session`
    returns `session.exitstatus` after unconfigure)."""
    st = _state(config)
    session = st.get("session") if st is not None else None
    if session is None:
        return
    if st["select"] == [] and st["known"] and int(session.exitstatus) == 5 and not st["collect_errors"]:
        session.exitstatus = 0  # nothing of this session failed in the first run: nothing to run
    phases = st["phases"]
    failed = sorted(n for n, ph in phases.items() if "failed" in ph.values())
    rec = {
        "n": st["n"], "key": st["key"], "pid": os.getpid(), "start": st["start"], "end": time.time(),
        "attempt": os.environ.get("PROCESS_HEAL_ATTEMPT"), "stage": os.environ.get("PROCESS_HEAL_STAGE"),
        "known": st["known"], "select": st["select"], "skip": st["skip"],
        "items": st["items"] if st["items"] is not None else [], "phases": phases, "failed": failed,
        "testsfailed": int(session.testsfailed), "testsfailed_reports": st["testsfailed_reports"],
        "collect_errors": st["collect_errors"],
        "params": {n: st["params"][n] for n in sorted(set(failed) | set(st["select"] or [])) if n in st["params"]},
        "shouldfail": bool(session.shouldfail), "shouldstop": bool(session.shouldstop),
        "interrupted": st["interrupted"], "nodes_down": st["nodes_down"],
        "foreign_hooks": _foreign_hooks(config), "exit": int(session.exitstatus),
    }
    path = os.path.join(st["folder"], "%04d.json" % st["n"])
    tmp = path + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh)
        os.replace(tmp, path)
    except OSError:
        pass
