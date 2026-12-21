"""The launch seam: one `launch()` owns every spawn of `dispatch start`.

Characterization first: the goldens under `tests/fixtures/launch_seam/` were written once on
the base, before `launch()` existed, through `d.start` and the real primitives (only the
worker and the supervisor process are swapped for stand-ins). They pin argv, cwd, the
`PROCESS_*` environment, the record, rc, the output lines and the spawn evidence of every arm;
the refactor must leave them byte-identical. `LAUNCH_SEAM_WRITE=1` rewrites them — only on the
base, never to make a refactor pass.

Normalised (and only these): the tmp root, the test's python, 32-hex ids (invocation, launch id), commit SHAs by
order of first appearance (each start's commits differ per run) and the 64-hex digests built
from them, dates and times (`started`,
`ts`, the log name's stamp, epoch seconds in a grant name), pids and process start times
(`pid`, `pid_start`). Long text (the prompt) is kept as a digest of its normalised form."""
import ast
import contextlib
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_dispatch_codex import PASS, fake_codex, review_repo as review_repo  # noqa: F401

sys.dont_write_bytecode = True

MODULES = ("dispatch", "_dispatch_codex", "publish_guard", "attest", "attest_evidence", "check_review", "report",
           "process_git", "tower", "lane", "gate_invoke", "merge_route", "check_fix_streak", "plan_drift",
           "execute_publish", "owner_questions")
AGY_ONLY = {"project_name": "d", "harness": "antigravity", "harnesses": {"claude": False, "antigravity": True},
            "modules": {}}
GOLDEN = Path(__file__).parent / "fixtures" / "launch_seam"
NEW_FIELDS = ("launcher", "handle", "session_id")  # L2: absent while the spec leaves them unset
# v2.142 (run identity): the record's `run_id` and the spawn's `PROCESS_RUN_ID` are asserted, then
# stripped — the fixtures stay byte-identical (the precedent of NEW_FIELDS)
RUN_FIELDS = ("run_id",)
SPAWN_RUN_IDS: list[str] = []  # each captured spawn's PROCESS_RUN_ID, checked against its record
NORMALISED_KEYS = ("started", "ts", "pid", "pid_start")
WORKER_WORDS = ("claude", "codex", "agy")


# --- normalisation and goldens -----------------------------------------------------------------

class Norm:
    def __init__(self, *roots: Path):
        self.roots = sorted({str(r) for root in roots for r in (root, root.resolve())}, key=len, reverse=True)
        self.shas: dict[str, str] = {}

    def text(self, s: str) -> str:
        for r in self.roots:
            s = s.replace(r, "<tmp>")
        s = s.replace(sys.executable, "<python>")
        s = re.sub(r"\b[0-9a-f]{64}\b", "<sha256>", s)  # the bundle and diff digests hold the commits
        s = re.sub(r"\b[0-9a-f]{40}\b", lambda m: self.shas.setdefault(m.group(0), f"<sha{len(self.shas)}>"), s)
        s = re.sub(r"\b[0-9a-f]{32}\b", "<id>", s)
        s = re.sub(r"\d{8}-\d{6}", "<stamp>", s)
        s = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d)?", "<ts>", s)
        s = re.sub(r"\d{4}-\d\d-\d\d", "<date>", s)
        s = re.sub(r"\b1\d{9}\b", "<epoch>", s)
        s = re.sub(r"\bpid \d+", "pid <n>", s)
        if len(s) > 300:
            s = f"<text {len(s)} {hashlib.sha256(s.encode()).hexdigest()[:16]}>"
        return s

    def __call__(self, v):
        if isinstance(v, dict):
            return {k: ("<n>" if k in NORMALISED_KEYS and v[k] is not None else self(x)) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [self(x) for x in v]
        if isinstance(v, str):
            return self.text(v)
        return v


def golden(name: str, got) -> None:
    path = GOLDEN / f"{name}.json"
    text = json.dumps(got, indent=1, sort_keys=True) + "\n"
    if os.environ.get("LAUNCH_SEAM_WRITE") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert path.is_file(), f"no golden {path.name} — written on the base only"
    assert json.loads(text) == json.loads(path.read_text()), name


def _process_env(env: dict | None) -> dict:
    got = {k: v for k, v in sorted((env or {}).items()) if k.startswith("PROCESS_")}
    if "PROCESS_RUN_ID" in got:
        SPAWN_RUN_IDS.append(got.pop("PROCESS_RUN_ID"))
    if "PROCESS_SLOT_LOCK_HELD" in got:  # v2.142: the remote hand-over's only, naming its branch
        assert got.pop("PROCESS_SLOT_LOCK_HELD") == got.get("PROCESS_WORKER"), got
    return got


def _handover_env(mark: Path, rec: dict) -> dict:
    """The remote hand-over's own captured environment, its PROCESS_RUN_ID asserted and dropped."""
    got = json.loads(mark.read_text())
    assert got["env"].pop("PROCESS_RUN_ID", None) == rec.get("run_id")
    assert got["env"].pop("PROCESS_SLOT_LOCK_HELD", None) == rec.get("branch")  # v2.142 (CR r3 B2)
    return got


# --- the primitives, observed -------------------------------------------------------------------

class Spy:
    """Each spawn primitive, logged at entry with the spawn evidence and the launch check it
    sees; the worker and the supervisor run as short stand-ins, everything else passes through."""

    def __init__(self, d, codex, mp, tmp: Path):
        self.d, self.codex, self.mp, self.tmp = d, codex, mp, tmp
        SPAWN_RUN_IDS.clear()
        self.calls: list[dict] = []
        self.order: list[str] = []
        self.tmux_result: tuple = ("@7", "")
        self.popen_error: OSError | None = None
        self.dead_windows: set[str] = set()
        self.killed: list[str] = []
        self.children: list[subprocess.Popen] = []
        self.watch: set[str] = set()  # a remote hand-over script: `subprocess.run(argv)` reaches Popen
        real_popen = subprocess.Popen
        spy = self

        def popen(argv, *a, **k):
            argv = list(argv)
            if "--supervise" in argv:
                spy._log("supervisor", argv=argv, cwd=str(k.get("cwd")), env=_process_env(k.get("env")))
                child = real_popen([sys.executable, "-c", "import time; time.sleep(3)"], *a, **k)
                spy.children.append(child)
                return child
            if argv and str(argv[0]) in spy.watch:
                spy._log("run", argv=argv, cwd=str(k.get("cwd")), env=_process_env(k.get("env")))
                return real_popen(argv, *a, **k)
            if "app-server" not in argv and any(Path(str(x)).name in WORKER_WORDS for x in argv[:6]):
                spy._log("popen", argv=argv, cwd=str(k.get("cwd")), env=_process_env(k.get("env")))
                if spy.popen_error is not None:
                    raise spy.popen_error
                child = real_popen(["true"], *a, **k)
                spy.children.append(child)
                return child
            return real_popen(argv, *a, **k)
        mp.setattr(d.subprocess, "Popen", popen)

        def tmux_start(session, window, cwd, argv, extra, log, **k):
            spy._log("tmux_start", session=session, window=window, cwd=str(cwd), argv=list(argv),
                     env=_process_env(extra), log=Path(log).name,
                     exit_file=str(k["exit_file"]) if k.get("exit_file") else None)
            return spy.tmux_result
        mp.setattr(d, "_tmux_start", tmux_start)

        def tmux(*args):
            if args[:1] == ("kill-window",):
                spy.killed.append(args[-1])
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[:1] == ("display-message",):
                target = args[args.index("-t") + 1]
                dead = target in spy.dead_windows
                fmt = args[-1]
                if fmt == "#{pane_dead}":
                    return subprocess.CompletedProcess(args, 0, "1\n" if dead else "0\n", "")
                if "pane_dead_status" in fmt:
                    return subprocess.CompletedProcess(args, 0, "1:0\n" if dead else "0:\n", "")
                return subprocess.CompletedProcess(args, 0, "", "")
            return subprocess.CompletedProcess(args, 0, "", "")
        mp.setattr(d, "_tmux", tmux)

    def _log(self, kind: str, **payload) -> None:
        seen = self.d._SPAWNED.get()
        self.calls.append({"kind": kind, "marked_at_entry": None if seen is None else len(seen),
                           "launch_check": self.d._LAUNCH_CHECK.get() is not None, **payload})
        self.order.append(kind)

    def wrap(self, owner, name: str, label: str | None = None) -> None:
        real = getattr(owner, name)

        def logged(*a, **k):
            self.order.append(label or name)
            return real(*a, **k)
        self.mp.setattr(owner, name, logged)

    def reap(self) -> None:
        for child in self.children:
            with contextlib.suppress(OSError):
                child.kill()
            with contextlib.suppress(Exception):
                child.wait(timeout=5)


def _start(d, spy: Spy, capsys, **kw) -> dict:
    """One `d.start` with the spawn evidence on; rc, the marks, the output lines."""
    seen: list = []
    token = d._SPAWNED.set(seen)
    try:
        rc = d.start(**{"title": None, "dry_run": False, **kw})
    finally:
        d._SPAWNED.reset(token)
    said = capsys.readouterr()
    return {"rc": rc, "marked": len(seen), "out": said.out.splitlines(), "err": said.err.splitlines()}


def _record(d, out: Path, branch: str) -> dict | None:
    """The record file as written (no derived liveness fields)."""
    path = d._record_path(out, branch)
    return json.loads(path.read_text()) if path.is_file() else None


def _no_new_fields(rec: dict | None, launch: dict | None = None) -> None:
    for name in NEW_FIELDS:
        assert rec is None or name not in rec, name
        assert launch is None or name not in launch["record"], name


def _golden_fields(rec: dict | None, launch: dict | None = None) -> None:
    """The goldens' records after stream R: every start names its `launcher` (always-on
    visibility, #382), `session_id` stays absent until a launcher knows one."""
    for got in (rec, None if launch is None else launch["record"]):
        if got is not None:
            assert isinstance(got.get("launcher"), str) and "session_id" not in got, got
    # v2.142: the run id — 32-hex, one per record (the launch.json copy names the same), and
    # every captured spawn env of this start carried it as PROCESS_RUN_ID (then stripped)
    if rec is not None:
        rid = rec.get("run_id")
        assert isinstance(rid, str) and re.fullmatch(r"[0-9a-f]{32}", rid), rec
        assert launch is None or launch["record"].get("run_id") == rid
        assert all(seen == rid for seen in SPAWN_RUN_IDS), (SPAWN_RUN_IDS, rid)
    SPAWN_RUN_IDS.clear()


# R4's one allowed output difference: an unsupervised `codex` word warns (by its exact text)
R4_WARNING = ('dispatch: WARNING: plan runs the codex command word without the supervisor — '
              'set "launcher": "codex" on the cell to supervise it')


def _strip_new(rec: dict | None) -> dict | None:
    return None if rec is None else {k: v for k, v in rec.items() if k not in NEW_FIELDS + RUN_FIELDS}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _fake_bin(where: Path, name: str, body: str = "exit 0\n") -> Path:
    where.mkdir(parents=True, exist_ok=True)
    f = where / name
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return f


@pytest.fixture
def lab(render, tmp_path, monkeypatch):
    """A rendered project with a bare origin and fake CLIs on PATH, its modules loaded the
    way `_dispatch_codex` imports them (`dispatch` by name)."""
    for key in [k for k in os.environ if k.startswith("PROCESS_")]:
        monkeypatch.delenv(key)
    state: dict = {}

    def build(data=None, *, branch="7-seam"):
        out = render(tmp_path / "repo", data or {"project_name": "d", "modules": {}})
        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                     ["remote", "add", "origin", str(origin)], ["add", "-A"], ["commit", "-q", "-m", "base"],
                     ["push", "-q", "origin", "main"], ["branch", branch], ["push", "-q", "origin", branch]):
            _git(out, *args)
        bin_dir = tmp_path / "bin"
        for word in ("claude", "agy", "bwrap"):
            _fake_bin(bin_dir, word)
        fake_codex(bin_dir)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        path = str(out / "scripts/process")
        sys.path.insert(0, path)
        state["path"] = path
        for name in MODULES:
            sys.modules.pop(name, None)
        d = importlib.import_module("dispatch")
        codex = importlib.import_module("_dispatch_codex")
        for name in ("held_lanes",):
            monkeypatch.setattr(d, name, lambda _: set())
        monkeypatch.setattr(d, "disk_refusal", lambda _: None)
        monkeypatch.setattr(d, "override_refusal", lambda *a: None)
        monkeypatch.setattr(codex, "_hidden", lambda: [])
        spy = Spy(d, codex, monkeypatch, tmp_path)
        state["spy"] = spy
        return out, d, codex, spy, Norm(tmp_path)
    yield build
    if "spy" in state:
        state["spy"].reap()
    if state.get("path") in sys.path:
        sys.path.remove(state["path"])
    for name in MODULES:
        sys.modules.pop(name, None)


@pytest.fixture
def sup(review_repo, tmp_path, monkeypatch):  # noqa: F811
    """`review_repo` (the Codex variant on a fake CLI, branch 7-widget on origin) with the
    spawn primitives observed and the host's sandbox inputs pinned."""
    for key in [k for k in os.environ if k.startswith("PROCESS_") and k != "PROCESS_PHASE"]:
        monkeypatch.delenv(key)
    spies: list[Spy] = []

    def build(**kw):
        out, d, codex = review_repo(PASS, **kw)
        bin_dir = tmp_path / "bin"
        _fake_bin(bin_dir, "bwrap")
        _fake_bin(bin_dir, "agy")
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(codex, "_hidden", lambda: [])
        monkeypatch.setattr(d, "route_review", lambda *a, **k: None)
        spy = Spy(d, codex, monkeypatch, tmp_path)
        spies.append(spy)
        return out, d, codex, spy, Norm(tmp_path)
    yield build
    for spy in spies:
        spy.reap()


def _policy(out: Path, edit) -> None:
    p = out / "docs/process/model-policy.json"
    data = json.loads(p.read_text())
    edit(data)
    p.write_text(json.dumps(data))


def _local_policy(out: Path, data: dict, name: str = "model-policy.local.json") -> None:
    """The untracked overlay (a review needs a clean worktree), merged key by key."""
    path = out / "docs/process" / name
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write(f"\n/docs/process/{name}\n")
    old = json.loads(path.read_text()) if path.is_file() else {}
    path.write_text(json.dumps({**old, **data}))


def _launch_json(rec: dict) -> dict:
    return json.loads((Path(rec["evidence"]) / "launch.json").read_text())


def _codex_cell(out: Path, phase: str, binary: Path) -> None:
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    sandbox = "read-only" if phase == "review" else "workspace-write"
    cell = {"model": "gpt-6-sol", "command": f"{binary} exec --model {{model}} --sandbox {sandbox} {{prompt}}"}
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], phase: cell}}})


# --- AC-1 to AC-4: the goldens ------------------------------------------------------------------

def test_golden_local_detached(lab, capsys):
    """AC-1: the local detached arm — the default claude cell, and an unsupervised `codex`
    cell (parity off): argv under `nice`, cwd, env, record, rc 0, the mark after Popen."""
    out, d, _codex, spy, norm = lab()
    got = {}
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    rec = _record(d, out, "7-seam")
    _golden_fields(rec)
    got["claude"] = {**run, "calls": spy.calls[:], "record": _strip_new(rec)}
    assert run["rc"] == 0 and run["marked"] == 1 and spy.calls[-1]["marked_at_entry"] == 0
    assert spy.calls[-1]["argv"][0] == "nice"
    d._record_path(out, "7-seam").unlink()
    spy.calls.clear()
    _codex_cell(out, "plan", Path(os.environ["PATH"].split(os.pathsep)[0]) / "codex")
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    rec = _record(d, out, "7-seam")
    _golden_fields(rec)
    assert run["rc"] == 0 and "invocation" not in rec and [c["kind"] for c in spy.calls] == ["popen"]
    assert run["out"].count(R4_WARNING) == 1
    run = {**run, "out": [line for line in run["out"] if line != R4_WARNING]}
    got["codex_cell"] = {**run, "calls": spy.calls[:], "record": _strip_new(rec)}
    golden("local_detached", norm(got))


def test_golden_local_tmux_and_agy_grants(lab, capsys):
    """AC-2: the local tmux arm — an agy plan with its session grant file; the second start
    replaces a dead prior window (killed) and its grant file (dropped)."""
    out, d, _codex, spy, norm = lab(AGY_ONLY)
    got = {}
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    first = _record(d, out, "7-seam")
    _golden_fields(first)
    assert run["rc"] == 0 and run["marked"] == 1 and spy.calls[-1]["kind"] == "tmux_start"
    assert Path(first["grant_file"]).is_file()
    got["first"] = {**run, "calls": spy.calls[:], "record": _strip_new(first),
                    "grant": json.loads(Path(first["grant_file"]).read_text())}
    spy.calls.clear()
    spy.dead_windows.add("@7")
    spy.tmux_result = ("@8", "")
    time.sleep(1.05)  # another start second: another grant file name
    first_grant = Path(first["grant_file"])
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    second = _record(d, out, "7-seam")
    _golden_fields(second)
    assert run["rc"] == 0 and spy.killed == ["@7"]
    got["second"] = {**run, "calls": spy.calls[:], "record": _strip_new(second), "killed": spy.killed,
                     "first_grant_left": first_grant.exists() and first_grant != Path(second["grant_file"])}
    golden("local_tmux_agy", norm(got))


def test_golden_supervised_arms(sup, capsys, monkeypatch):
    """AC-3: the supervised arms through the real `C.launch` — Codex execute, Codex review
    (the schema rewrite `--output-schema … -o …`) and an agy review: the worker argv, cwd,
    deadline and record in `launch.json`, the supervisor's env, the dispatch record."""
    out, d, codex, spy, norm = sup()
    got = {}
    for name, kw in (("codex_execute", {"phase": "execute", "harness": "codex"}),
                     ("codex_review", {"phase": "review", "harness": "codex"})):
        spy.calls.clear()
        run = _start(d, spy, capsys, root=out, issue=7, tier=2, branch="7-widget", **kw)
        rec = _record(d, out, "7-widget")
        assert run["rc"] == 0, run
        launch = _launch_json(rec)
        _golden_fields(rec, launch)
        if name == "codex_review":
            assert "--output-schema" in launch["argv"] and "-o" in launch["argv"]
        got[name] = {**run, "calls": spy.calls[:], "record": _strip_new(rec),
                     "launch": {**launch, "record": _strip_new(launch["record"])}}
        spy.reap()
        d._record_path(out, "7-widget").unlink()
    got["agy_review"] = _agy_review(out, d, spy, capsys)
    # AC-6: a direct start reaches the supervisor with no launch check
    assert all(c["kind"] == "supervisor" and not c["launch_check"] for g in got.values() for c in g["calls"])
    golden("supervised", norm(got))


def _agy_review(out, d, spy, capsys) -> dict:
    spy.calls.clear()
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gemini-4-neon", "command": "agy -p {prompt} --model {model}"}
    _local_policy(out, {"tiers": {"2": {**pol["tiers"]["2"], "review": cell}}})
    run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-widget")
    rec = _record(d, out, "7-widget")
    assert run["rc"] == 0, run
    launch = _launch_json(rec)
    _golden_fields(rec, launch)
    assert rec["harness"] == "antigravity" and launch["argv"][0].endswith("bwrap")
    return {**run, "calls": spy.calls[:], "record": _strip_new(rec),
            "launch": {**launch, "record": _strip_new(launch["record"])}}


def _remote_script(tmp: Path, *, code: int = 0) -> tuple[Path, Path]:
    mark = tmp / "handover.json"
    script = tmp / "start-cloud.py"
    script.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                      f"json.dump({{'argv': sys.argv[1:], 'cwd': os.getcwd(), 'env': {{k: v for k, v in "
                      f"sorted(os.environ.items()) if k.startswith('PROCESS_')}}}}, open({str(mark)!r}, 'w'))\n"
                      f"print('session-abc')\nraise SystemExit({code})\n")
    script.chmod(0o755)
    return script, mark


def _remote(out: Path, script: Path, runner: str | None) -> None:
    def edit(data):
        data["phases"] = {"review": {"command": f"{script} {{branch}} {{model}} {{prompt}}", "remote": True,
                                     **({"runner": runner} if runner else {})}}
    _policy(out, edit)


def test_golden_remote_arms(lab, capsys, tmp_path):
    """AC-4: the remote tmux and remote run arms: argv, the main checkout as cwd, env, the
    record with `exit_file` (tmux) and `handover` (run)."""
    out, d, _codex, spy, norm = lab()
    script, mark = _remote_script(tmp_path)
    got = {}
    _remote(out, script, "tmux")
    run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-seam")
    rec = _record(d, out, "7-seam")
    _golden_fields(rec)
    assert run["rc"] == 0 and rec["exit_file"] and spy.calls[-1]["cwd"] == str(out)
    got["tmux"] = {**run, "calls": spy.calls[:], "record": _strip_new(rec)}
    d._record_path(out, "7-seam").unlink()
    spy.calls.clear()
    _remote(out, script, None)
    run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-seam")
    rec = _record(d, out, "7-seam")
    _golden_fields(rec)
    assert run["rc"] == 0 and rec["handover"] == "session-abc"
    got["run"] = {**run, "record": _strip_new(rec), "handover": _handover_env(mark, rec)}
    golden("remote", norm(got))


# --- AC-5: failure per arm ----------------------------------------------------------------------

def _grant_files(d, out: Path) -> list[Path]:
    return sorted((d.common_dir(out) / d.GRANT_DIR).glob("*.json"))


def test_failure_paths_per_arm(lab, capsys, tmp_path):
    """AC-5: rc, mark and cleanup per arm, as on the base. The marks guard I2 (an ambiguous
    start holds, next to `test_dispatch_handoff_invariants.py::test_i2_two_ticks_one_launch`)."""
    out, d, _codex, spy, _norm = lab(AGY_ONLY)
    # local tmux: no window — rc 1, marked, the grant file dropped
    spy.tmux_result = (None, "tmux refused")
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert (run["rc"], run["marked"]) == (1, 1) and run["err"] == ["dispatch: tmux refused"]
    assert _grant_files(d, out) == [] and _record(d, out, "7-seam") is None
    # resume worktree changed at the recheck: `_AnswerResumeChanged`, the grant file dropped
    spy.tmux_result = ("@7", "")
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")["rc"] == 0
    prior = _record(d, out, "7-seam")
    spy.dead_windows.add("@7")
    oq = d._owner_questions()
    head = _git(Path(prior["worktree"]), "rev-parse", "HEAD")
    calls = len(spy.calls)
    time.sleep(1.05)  # another start second: another grant file name
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(oq, "newest_block", lambda *a, **k: None)
        with pytest.raises(d._AnswerResumeChanged, match="blocked report changed or tied"):
            d.start(out, issue=7, phase="plan", tier=2, branch="7-seam", title=None, dry_run=False,
                    _resume={"answer": head, "blocked": [], "q": "q1"})
    capsys.readouterr()
    assert len(spy.calls) == calls and _grant_files(d, out) == [Path(prior["grant_file"])]


def test_failure_paths_detached_and_remote(lab, capsys, tmp_path):
    """AC-5, the detached and remote arms: a Popen OSError is rc 1 and unmarked; a remote
    hand-over that exits non-zero is rc 1 and marked."""
    out, d, _codex, spy, _norm = lab()
    spy.popen_error = OSError("no such file")
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")
    assert (run["rc"], run["marked"]) == (1, 0) and _record(d, out, "7-seam") is None
    assert run["err"][-1].startswith("dispatch: cannot start ") and "no such file" in run["err"][-1]
    script, mark = _remote_script(tmp_path, code=4)
    _remote(out, script, None)
    run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-seam")
    assert (run["rc"], run["marked"]) == (1, 1) and mark.exists() and _record(d, out, "7-seam") is None
    assert run["err"] == ["dispatch: remote start command exited 4: session-abc"]


def test_failure_paths_supervised(sup, capsys, monkeypatch, tmp_path):
    """AC-5, the supervised arm: a supervisor that fails its identity check is rc 3, marked,
    its bundle removed; a refused provider probe is rc 3 through `codex_refused`, unmarked;
    a head that moved after the delta choice drops the delta note and keeps `since: null`."""
    out, d, codex, spy, _norm = sup()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(d, "_proc_start", lambda pid: "")
        run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-widget", harness="codex")
    assert (run["rc"], run["marked"]) == (3, 1) and _record(d, out, "7-widget") is None
    assert run["err"] == ["dispatch: codex launch refused — cannot verify the supervisor's process identity; "
                          "no worker started"]
    bundles = [p for p in (d._records_dir(out) / "codex").iterdir() if p.is_dir() and (p / "schema.json").exists()]
    assert bundles == []
    # a refused probe: the catalog has no logged-in account
    spy.calls.clear()
    with pytest.MonkeyPatch.context() as mp:
        def refuse(binary, cwd, env, model, effort=None, **k):
            raise codex.ProviderUnavailable("auth", "no logged-in account")
        mp.setattr(codex, "probe", refuse)
        run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-widget", harness="codex")
    assert (run["rc"], run["marked"]) == (3, 0) and spy.calls == []
    assert "dispatch: not starting — no logged-in account" in run["err"]
    assert _record(d, out, "7-widget")["launch_refusal"] is True  # the eligible refusal binds its slot
    d._record_path(out, "7-widget").unlink()
    # the head moved between the delta choice and the sync
    _delta_moved(out, d, spy, capsys, monkeypatch)


def _arm(out: Path, flag: str) -> None:
    path = out / "docs/process/model-policy.local.json"
    old = json.loads(path.read_text()) if path.is_file() else {}
    _local_policy(out, {"autopilot": {**(old.get("autopilot") or {}), flag: True}})


def _delta_moved(out, d, spy, capsys, monkeypatch) -> list[str]:
    binary = Path(os.environ["PATH"].split(os.pathsep)[0]) / "codex"
    _codex_cell(out, "review", binary)
    _arm(out, "harness_parity")
    since, chosen = "c" * 40, "b" * 40
    monkeypatch.setattr(d, "reviewed_tip", lambda *a, **k: chosen)
    monkeypatch.setattr(d, "review_delta", lambda *a, **k: {"since": since, "why": "standing block"})
    import _dispatch_codex as codex_run
    note = " " + codex_run.delta_note(since)
    spy.calls.clear()
    run = _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-widget")
    assert run["rc"] == 0, run
    rec = _record(d, out, "7-widget")
    assert rec["delta"] == {"since": None, "why": "the reviewed head moved during start"}
    launch = _launch_json(rec)
    assert not any(note in a for a in launch["argv"])
    spy.reap()
    d._record_path(out, "7-widget").unlink()
    return launch["argv"]


# --- AC-5b: the base step order -----------------------------------------------------------------

def _spy_steps(d, codex, spy: Spy) -> None:
    spy.wrap(d, "sync_worktree")
    spy.wrap(d, "write_grant_file")
    spy.wrap(codex, "probe", "codex_run.probe")
    spy.wrap(codex, "prepare_review")


def _steps(spy: Spy) -> list[str]:
    """The logged steps up to and including the first spawn primitive."""
    spawn = ("popen", "tmux_start", "supervisor")
    order = spy.order
    end = next(i for i, x in enumerate(order) if x in spawn)
    return order[:end + 1]


def test_order_unsupervised_agy_plan(lab, capsys):
    out, d, codex, spy, _norm = lab(AGY_ONLY)
    _spy_steps(d, codex, spy)
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")["rc"] == 0
    assert _steps(spy) == ["sync_worktree", "write_grant_file", "tmux_start"]


def test_order_supervised_review(sup, capsys):
    out, d, codex, spy, _norm = sup()
    _spy_steps(d, codex, spy)
    assert _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-widget",
                  harness="codex")["rc"] == 0
    assert _steps(spy) == ["sync_worktree", "codex_run.probe", "prepare_review", "supervisor"]


def test_order_review_with_a_moved_delta(sup, capsys, monkeypatch):
    out, d, codex, spy, _norm = sup()
    _spy_steps(d, codex, spy)
    real_out = d._out

    def out_(cwd, *args):
        got = real_out(cwd, *args)
        if args == ("rev-parse", "HEAD") and spy.order and spy.order[-1] == "sync_worktree":
            spy.order.append("delta")  # the delta check reads the head right after the sync
        return got
    monkeypatch.setattr(d, "_out", out_)
    spy.order.clear()
    _delta_moved(out, d, spy, capsys, monkeypatch)
    assert _steps(spy) == ["sync_worktree", "delta", "codex_run.probe", "prepare_review", "supervisor"]


def test_order_supervised_execute_publication(sup, capsys, monkeypatch):
    out, d, codex, spy, _norm = sup()
    _arm(out, "execute_publish")
    _spy_steps(d, codex, spy)
    import execute_publish
    spy.wrap(execute_publish, "launch_plan", "execute_publish.launch_plan")
    assert _start(d, spy, capsys, root=out, issue=7, phase="execute", tier=2, branch="7-widget",
                  harness="codex")["rc"] == 0
    assert _steps(spy) == ["sync_worktree", "codex_run.probe", "execute_publish.launch_plan", "supervisor"]


def _resume_ready(out, d, spy, capsys, monkeypatch) -> tuple[dict, dict]:
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")["rc"] == 0
    prior = _record(d, out, "7-seam")
    spy.reap()
    head = _git(Path(prior["worktree"]), "rev-parse", "HEAD")
    oq = d._owner_questions()
    line = {"question": "q1"}
    monkeypatch.setattr(oq, "newest_block", lambda *a, **k: (spy.order.append("newest_block"), line)[1])
    monkeypatch.setattr(oq, "worker_wrote", lambda rec, ln: True)
    monkeypatch.setattr(d._report, "blocked_class", lambda ln: "decision")
    return prior, {"answer": head, "blocked": [], "q": "q1"}


def test_order_owner_answer_resume(lab, capsys, monkeypatch):
    out, d, codex, spy, _norm = lab()
    _spy_steps(d, codex, spy)
    _prior, resume = _resume_ready(out, d, spy, capsys, monkeypatch)
    spy.order.clear()
    monkeypatch.setattr(d, "_same_process", lambda rec: False)  # the prior worker is gone
    run = _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam", _resume=resume)
    assert run["rc"] == 0, run
    assert _steps(spy) == ["sync_worktree", "newest_block", "popen"]


# --- AC-6: the veto recheck ---------------------------------------------------------------------

def _veto_all(d):
    return d._LAUNCH_CHECK.set(lambda rec: "owner veto (test)")


def _vetoed(d, spy, capsys, **kw) -> None:
    token = _veto_all(d)
    try:
        with pytest.raises(d._LaunchVetoed, match="owner veto"):
            d.start(**{"title": None, "dry_run": False, **kw})
    finally:
        d._LAUNCH_CHECK.reset(token)
    capsys.readouterr()
    assert [c for c in spy.calls if c["kind"] in ("popen", "tmux_start", "supervisor")] == []


def test_every_arm_keeps_the_veto_recheck(lab, capsys, tmp_path):
    """AC-6 (I1, next to `test_dispatch_handoff_invariants.py::test_i1_veto_between_launch_gate_and_spawn`):
    with the drain's launch check refusing, each local and remote arm raises `_LaunchVetoed`,
    reaches no spawn primitive and leaves no record."""
    out, d, _codex, spy, _norm = lab()
    _vetoed(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")  # detached
    assert _record(d, out, "7-seam") is None
    _policy(out, lambda data: data.update(runner="tmux"))
    _vetoed(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")  # local tmux
    assert _record(d, out, "7-seam") is None
    script, mark = _remote_script(tmp_path)
    for runner in ("tmux", "detached"):
        _remote(out, script, runner)
        _vetoed(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-seam")
        assert _record(d, out, "7-seam") is None and not mark.exists()


def test_the_supervised_arm_keeps_the_veto_recheck(sup, capsys):
    """AC-6, the supervised arm: vetoed under the lock, no supervisor, no record, no bundle."""
    out, d, _codex, spy, _norm = sup()
    _vetoed(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-widget", harness="codex")
    assert _record(d, out, "7-widget") is None
    bundles = [p for p in (d._records_dir(out) / "codex").iterdir() if p.is_dir() and (p / "schema.json").exists()]
    assert bundles == []


def test_a_direct_start_has_no_launch_check(lab, capsys, tmp_path):
    """AC-6: a direct `start` reaches every primitive with `_LAUNCH_CHECK.get()` None."""
    out, d, _codex, spy, _norm = lab()
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")["rc"] == 0
    d._record_path(out, "7-seam").unlink()
    _policy(out, lambda data: data.update(runner="tmux"))
    assert _start(d, spy, capsys, root=out, issue=7, phase="plan", tier=2, branch="7-seam")["rc"] == 0
    d._record_path(out, "7-seam").unlink()
    script, _mark = _remote_script(tmp_path)
    spy.watch.add(str(script))
    for runner in ("tmux", "detached"):  # the top-level runner is tmux by now
        _remote(out, script, runner)
        assert _start(d, spy, capsys, root=out, issue=7, phase="review", tier=2, branch="7-seam")["rc"] == 0
        d._record_path(out, "7-seam").unlink()
    assert [c["kind"] for c in spy.calls] == ["popen", "tmux_start", "tmux_start", "run"]
    assert not any(c["launch_check"] for c in spy.calls)


# --- AC-7 to AC-9: the seam itself (red on the base: no `launch`) -------------------------------

SPAWNS = ("_tmux_start", "_spawn_mark", "_fallback_launch")


def _spawn_calls(tree: ast.Module) -> list[tuple[str, str]]:
    """(enclosing top-level function, primitive) for each spawn primitive called in D."""
    aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
               for a in n.names if a.name == "_dispatch_codex"}
    found = []
    for top in tree.body:
        if not isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(top):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = None
            if isinstance(f, ast.Name) and f.id in (*SPAWNS, "launch"):
                name = f.id
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                if f.value.id == "subprocess" and f.attr == "Popen":
                    name = "subprocess.Popen"
                elif f.value.id in aliases and f.attr == "launch":
                    name = "_dispatch_codex.launch"
                elif f.value.id == "subprocess" and f.attr == "run" and node.args and (
                        (isinstance(node.args[0], ast.Name) and node.args[0].id == "argv")
                        or (isinstance(node.args[0], ast.Attribute) and node.args[0].attr == "argv")):
                    name = "subprocess.run(argv)"
            if name:
                found.append((top.name, name))
    return found


def test_only_launch_spawns():
    """AC-7: every spawn primitive is called inside `launch` and its `_launch_*` arms only;
    `_start` calls `launch` (once per path) and none of them (`_write_record` is not claimed: other
    records are written elsewhere)."""
    source = Path(__file__).resolve().parent.parent / "template/scripts/process/dispatch.py"
    calls = _spawn_calls(ast.parse(source.read_text(encoding="utf-8")))
    spawns = [(where, what) for where, what in calls if what != "launch"]
    assert {what for _w, what in spawns} == {"subprocess.Popen", "_tmux_start", "_dispatch_codex.launch",
                                             "_spawn_mark", "_fallback_launch", "subprocess.run(argv)"}
    outside = [(where, what) for where, what in spawns if where != "launch" and not where.startswith("_launch_")]
    assert outside == []
    assert {what for where, what in calls if where == "_start"} == {"launch"}  # one per path: remote, local


def _seam_spec(d, out: Path, tmp: Path, **kw):
    """A spec for the local detached arm with every hook a no-op: what `_start` would hand over."""
    wt = tmp / "wt-seam"
    wt.mkdir(exist_ok=True)
    log = d._records_dir(out) / "7-seam-plan-seam.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    rec = {"branch": "7-seam", "issue": 7, "phase": "plan", "model": "m", "worktree": str(wt), "log": str(log),
           "runner": "detached"}
    ran = kw.pop("ran", [])

    def noop(name):
        def hook(spec):
            ran.append(name)
            return spec
        return hook
    names = kw.pop("names", d._PRE_LAUNCH_ORDER)
    base = {"phase": "plan", "issue": 7, "branch": "7-seam", "runner": "detached", "remote": False,
            "supervised": False, "argv": [str(tmp / "bin" / "claude"), "-p", "x"],
            "extra": {"PROCESS_WORKER": "7-seam"}, "model": "m", "label": "m", "policy": {}, "rec": rec,
            "worktree": wt, "log": log, "hooks": tuple((n, noop(n)) for n in names)}
    return d.LaunchSpec(**{**base, **kw})


def test_a_spec_with_a_wrong_hook_set_is_refused(lab, tmp_path):
    """AC-8: a spec whose hooks are missing one, reordered, or not its arm's set raises before
    any hook or spawn primitive runs."""
    out, d, _codex, spy, _norm = lab()
    order = list(d._PRE_LAUNCH_ORDER)
    assert order == ["sync", "delta", "umbrella_cap", "grants", "probe", "record", "launcher", "resume_recheck"]
    assert list(d._SUPERVISED_ORDER) == ["review_bundle", "publication"]
    swapped = [order[1], order[0], *order[2:]]
    for case in ({"names": order[:4] + order[5:]}, {"names": swapped}, {"names": [*order, "extra"]},
                 {"names": order, "supervised": True, "harness": "codex"},
                 {"names": [*order, "publication", "review_bundle"], "supervised": True, "harness": "codex"},
                 {"names": ["sync"], "remote": True}):
        ran: list[str] = []
        with pytest.raises(ValueError, match="hook"):
            d.launch(out, _seam_spec(d, out, tmp_path, ran=ran, **case))
        assert ran == [] and spy.calls == [], case
    assert not d._record_path(out, "7-seam").exists()
    ran = []
    assert d.launch(out, _seam_spec(d, out, tmp_path, ran=ran)) == 0
    assert ran == order and [c["kind"] for c in spy.calls] == ["popen"]


def test_launch_fields_only_when_known(lab, capsys, tmp_path):
    """AC-9: `launcher` and `session_id` are written when the spec names them, with the arm's
    `handle`; without them none of the three keys is in the record or in `launch.json`."""
    out, d, codex, spy, _norm = lab()
    assert d.launch(out, _seam_spec(d, out, tmp_path)) == 0
    rec = _record(d, out, "7-seam")
    assert not set(NEW_FIELDS) & set(rec)
    d._record_path(out, "7-seam").unlink()
    assert d.launch(out, _seam_spec(d, out, tmp_path, launcher="claude", session_id="s-1")) == 0
    rec = _record(d, out, "7-seam")
    assert (rec["launcher"], rec["session_id"], rec["handle"]) == ("claude", "s-1", rec["pid"])
    d._record_path(out, "7-seam").unlink()
    # the supervised arm: the supervisor invocation is the handle; launch.json carries the record
    for fields in ({}, {"launcher": "codex", "session_id": "s-2"}):
        spec = _seam_spec(d, out, tmp_path, supervised=True, harness="codex",
                          names=(*d._PRE_LAUNCH_ORDER, *d._SUPERVISED_ORDER), **fields)
        assert d.launch(out, spec) == 0
        rec = _record(d, out, "7-seam")
        launch = _launch_json(rec)
        if fields:
            assert (rec["launcher"], rec["session_id"], rec["handle"]) == ("codex", "s-2", rec["invocation"])
            assert (launch["record"]["launcher"], launch["record"]["session_id"]) == ("codex", "s-2")
        else:
            _no_new_fields(rec, launch)
        spy.reap()
        d._record_path(out, "7-seam").unlink()
    capsys.readouterr()


def test_named_remote_run_omits_unknown_handle(lab, capsys, tmp_path):
    """L2 (code review round 1): the synchronous remote arm knows no handle. Its hand-over
    output, empty or a status line, is never recorded as `handle`, even for a named launcher."""
    out, d, _codex, _spy, _norm = lab()
    for text in ("", "handed over, see origin"):
        script = tmp_path / "hand.py"
        script.write_text(f"#!{sys.executable}\nprint({text!r})\n")
        script.chmod(0o755)
        spec = _seam_spec(d, out, tmp_path, remote=True, launcher="claude", argv=[str(script)],
                          names=())
        assert d.launch(out, spec) == 0
        rec = _record(d, out, "7-seam")
        assert rec["launcher"] == "claude" and "handle" not in rec, rec
        d._record_path(out, "7-seam").unlink()
    capsys.readouterr()
