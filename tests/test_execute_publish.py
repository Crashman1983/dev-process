"""v2.135 U2 (#556, AC-6): controller publication of a supervised execute run, invariant I3
(and I4 for the publish proof). Moved in from spike S2 and extended.

Real pieces: a rendered project, a bare origin, a linked worktree, the Codex supervisor with
a python worker (a real terminal receipt), the tick (`dispatch.autopilot`) in its own process
limited to the exit-hold and publication steps (or unstubbed), the pinned process hook (the
home's `pre_push.py`), and — for the launch wiring and the chain after `pushed` — the
dispatcher's command line with a scripted Codex CLI. A kill is `os._exit(137)` at a named
write, injected by the tick's driver or the hook wrapper (nothing in the product); a stop is
the real `dispatch.stop`; a veto commits on the branch under the branch lock, as `veto()`
does while the flag is armed (B2). Synthetic data only.

[R] = fails on the base (no controller publisher exists there); [P] = holds on the base too.
"""
from __future__ import annotations

import importlib
import json
import os
import shlex
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

MODULES = ("dispatch", "_dispatch_codex", "publish_guard", "owner_questions", "report", "process_git",
           "execute_publish", "merge_route", "pre_push", "receipts", "test_select", "tower", "check_review",
           "testing_config", "certificate")
BRANCH = "feat/x"


def _env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PROCESS_", "PRE_COMMIT", "SKIP", "GIT_"))}
    return {**env, "PROCESS_LANE_DIR": os.environ.get("PROCESS_LANE_DIR", ""), **(extra or {})}


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=_env(), check=False)
    if check and r.returncode:
        raise AssertionError(f"git {args}: {r.stderr}")
    return r.stdout.strip()


def _remote(bare: Path) -> str:
    r = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}"],
                       capture_output=True, text=True)
    return r.stdout.strip()


class Project:
    def __init__(self, home: Path, bare: Path, wt: Path, tmp: Path):
        self.home, self.bare, self.wt, self.tmp = home, bare, wt, tmp
        self.rec: dict = {}

    def mod(self, name: str):
        return importlib.import_module(name)

    @property
    def queue(self) -> Path:
        return self.mod("dispatch")._queue_dir(self.home)

    def journal(self) -> list[dict]:
        p = self.queue / "publish.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def holds(self) -> list[dict]:
        p = self.queue / "holds.jsonl"
        rows = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
        closed = {r["id"] for r in rows if r.get("kind") == "close"}
        return [r for r in rows if r.get("kind") == "hold" and r["id"] not in closed]

    def hold_reasons(self) -> list[str]:
        return [h["reason"] for h in self.holds() if h.get("source") == "publish"]

    def pushed(self) -> list[dict]:
        return [r for r in self.mod("report").read_reports(self.home) if r.get("state") == "pushed"]

    def proofs(self) -> list[dict]:
        d = self.queue / "publish-proof"
        files = sorted(d.glob("*.json"), key=lambda f: f.stat().st_mtime_ns) if d.exists() else []
        return [json.loads(f.read_text()) for f in files]  # in the order they were written

    def head(self) -> str:
        return _git(self.wt, "rev-parse", "HEAD")

    def launch_worker(self, *, commit: bool = True, completion: bool = True, files: dict | None = None) -> dict:
        d, codex = self.mod("dispatch"), self.mod("_dispatch_codex")
        # the launch's path: git-ignored, inside the worktree (`execute_publish.completion_path`)
        completion_path = self.wt / ".process-work/publish" / f"completion-{time.time_ns()}.json"
        completion_path.parent.mkdir(parents=True, exist_ok=True)
        script = textwrap.dedent(f"""
            import json, pathlib, subprocess
            for rel, text in {files or {}!r}.items():
                pathlib.Path(rel).parent.mkdir(parents=True, exist_ok=True)
                pathlib.Path(rel).write_text(text)
            if {commit!r}:
                pathlib.Path('code.py').write_text('x = 2\\n')
                subprocess.run(['git', 'add', '-A'], check=True)
                subprocess.run(['git', 'commit', '-q', '-m', 'feat: the work'], check=True)
            head = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
            if {completion!r}:
                pathlib.Path({str(completion_path)!r}).write_text(json.dumps({{'head': head}}))
        """)
        start = self.head()
        try:  # what `launch_plan` binds: the approved hook chain (the base has no such module)
            hook = self.mod("execute_publish").hook_state(self.wt)
        except ImportError:
            hook = "guard"
        meta = {"branch": BRANCH, "issue": 7, "phase": "execute", "tier": 2, "model": "m", "worktree": str(self.wt),
                "harness": "codex", "publisher": "controller", "result": str(completion_path),
                "publish_hook": hook, "publish_base": _remote(self.bare),
                "started": int(time.time()) - 1, "start_head": start, "plan_review": False}
        rec = codex.launch(d._records_dir(self.home) / "codex", [sys.executable, "-c", script], self.wt,
                           _env(), meta, deadline_s=60)
        d._write_record(self.home, BRANCH, rec)
        codex.activate(rec)
        until = time.monotonic() + 60
        while codex.outcome(rec, d._same_process(rec)) == "running" and time.monotonic() < until:
            time.sleep(0.05)
        assert codex.outcome(rec, False) == "completed"
        self.rec = rec
        return rec

    def py(self, stmt: str) -> str:
        """A shell line running `stmt` with the home's dispatch as `d` and `root`."""
        code = (f"import sys; sys.path.insert(0, {str(self.home / 'scripts/process')!r})\n"
                f"from pathlib import Path\nimport dispatch as d\nroot = Path({str(self.home)!r})\n{stmt}\n")
        return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"

    def tick(self, *, driver: str = "", full: bool = False, env: dict | None = None) -> subprocess.CompletedProcess:
        """The real tick in its own process, limited to the steps this suite owns unless `full`."""
        code = textwrap.dedent(f"""
            import os, sys
            from pathlib import Path
            sys.path.insert(0, {str(self.home / 'scripts/process')!r})
            import dispatch as d
            import execute_publish as ep
            for _name, _run, _actor in d.TICK_STEPS:  # the other steps are not this suite's
                if not {full!r} and _name not in ('exit_holds', 'execute_publish'):
                    setattr(d, _run, lambda root, **k: 0)
            root = Path({str(self.home)!r})
        """) + textwrap.dedent(driver) + "\nraise SystemExit(d.autopilot(root))\n"
        return subprocess.run([sys.executable, "-c", code], cwd=self.home, capture_output=True, text=True,
                              env=_env(env), timeout=600)

    def hook(self, *, before: str = "", patch: str = "", after: str = "") -> str:
        """A driver that replaces the pinned hook with one that runs `before` (shell), the home's
        frame with `patch` (python, in the hook's process: `ep`, `pre_push`, `d`), then `after`."""
        scripts = str(self.home / "scripts/process")
        code = (f"import sys, os, time\nsys.path.insert(0, {scripts!r})\nfrom pathlib import Path\n"
                f"import pre_push, execute_publish as ep, dispatch as d\nroot = Path({str(self.home)!r})\n"
                f"{patch}\nraise SystemExit(pre_push.main(sys.argv[1:]))\n")
        body = (f"#!/bin/sh\n{before or ':'}\n{shlex.quote(sys.executable)} -c {shlex.quote(code)} \"$@\"\n"
                f"rc=$?\n{after or ':'}\nexit $rc\n")
        return f"ep.hook_script = lambda home: {body!r}\n"


FAKE_SSH = """#!/bin/sh
# a stand-in ssh for `ssh://testhost/<abs path>` (ssh.variant simple: `host command`): the
# command runs locally, so origin is an absolute remote URL backed by a bare repository here
for a; do last=$a; done
PATH="$(git --exec-path):$PATH" exec sh -c "$last"
"""


def ssh_origin(repo: Path, bare: Path, tmp: Path) -> str:
    """Point `repo`'s origin at `bare` through an absolute remote URL (r2 F4: a local or
    relative URL is unsupported for a controller publication)."""
    ssh = tmp / "fake-ssh"
    if not ssh.exists():
        ssh.write_text(FAKE_SSH)
        ssh.chmod(0o755)
    url = f"ssh://testhost{bare}"
    for args in (("remote", "set-url", "origin", url), ("config", "core.sshCommand", str(ssh)),
                 ("config", "ssh.variant", "simple")):
        _git(repo, *args)
    return url


def _setup(render, tmp_path: Path, *, hooks: bool = True, flag: bool = True) -> Project:
    home = render(tmp_path / "home", {"project_name": "d", "modules": {"git_hooks": hooks}})
    pol = home / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    if flag:
        data["autopilot"] = {**(data.get("autopilot") or {}), "execute_publish": True}
    pol.write_text(json.dumps(data, indent=2))
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
                 ("add", "-A"), ("commit", "-q", "-m", "base"), ("remote", "add", "origin", str(bare)),
                 ("push", "-q", "--no-verify", "origin", "main"), ("branch", BRANCH),
                 ("push", "-q", "--no-verify", "origin", BRANCH)):
        _git(home, *args)
    if hooks:
        r = subprocess.run([sys.executable, "scripts/process/install_hooks.py"], cwd=home, capture_output=True,
                           text=True, env=_env())
        assert r.returncode == 0, r.stderr
    ssh_origin(home, bare, tmp_path)
    wt = tmp_path / "wt"
    _git(home, "worktree", "add", "-q", str(wt), BRANCH)
    return Project(home, bare, wt, tmp_path)


@pytest.fixture
def project(render, tmp_path):
    made: list[Project] = []

    def make(**kw) -> Project:
        p = _setup(render, tmp_path / f"p{len(made)}", **kw)
        made.append(p)
        sys.path.insert(0, str(p.home / "scripts/process"))
        for name in MODULES:
            sys.modules.pop(name, None)
        return p

    try:
        yield make
    finally:
        for p in made:
            sys.path.remove(str(p.home / "scripts/process"))
        for name in MODULES:
            sys.modules.pop(name, None)


def _assert_i3(p: Project) -> None:
    """I3 over every pushed report and every intent: a report needs a recorded successful
    transport (outcome rc 0) for its attempt, a green proof for (old, new) and remote == OID,
    and the journal's report claim; never two reports for one invocation."""
    rows = p.journal()
    proofs = {(x["invocation"], x["nonce"]): x for x in p.proofs()}
    for rep in p.pushed():
        key = (rep.get("invocation"), rep.get("nonce"))
        assert any(r["kind"] == "outcome" and (r["invocation"], r["nonce"]) == key and r["rc"] == 0 for r in rows)
        assert any(r["kind"] == "report" and (r["invocation"], r["nonce"]) == key for r in rows)
        intent = next(r for r in rows if r["kind"] == "intent" and (r["invocation"], r["nonce"]) == key)
        assert proofs[key]["verdict"] == "green" and proofs[key]["new"] == intent["new"]
        assert proofs[key]["old"] == intent["old"]
        assert _remote(p.bare) == intent["new"] == rep["head"]
    assert len({r.get("invocation") for r in p.pushed()}) == len(p.pushed())  # never twice
    for r in rows:  # clause 1: a successful transport only behind a green proof of that attempt
        if r["kind"] == "outcome" and r["rc"] == 0:
            assert proofs[(r["invocation"], r["nonce"])]["verdict"] == "green"


def _exit_on_append(kind: str, *, after: bool) -> str:
    """A driver: the controller dies right before (or after) appending a `kind` row."""
    return (f"orig = ep._append\n"
            f"def _append(d_, root_, row):\n"
            f"    if row.get('kind') == {kind!r} and not {after!r}:\n        os._exit(137)\n"
            f"    orig(d_, root_, row)\n"
            f"    if row.get('kind') == {kind!r}:\n        os._exit(137)\n"
            f"ep._append = _append\n")


KILL = {
    "after-intent": "ep._transport = lambda *a, **k: os._exit(137)\n",
    "after-transport": _exit_on_append("outcome", after=False),
    "after-outcome": _exit_on_append("outcome", after=True),
    # r3 F6: the live append the publication calls (`report.append_report`)
    "after-report": ("import report\norig_w = report.append_report\n"
                     "report.append_report = lambda *a, **k: (orig_w(*a, **k), os._exit(137))\n"),
}


# --- the sequence ------------------------------------------------------------------------------

def test_happy_path_publishes_once_with_proof_and_exact_read(project):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    r = p.tick()
    assert r.returncode == 0, r.stderr
    assert _remote(p.bare) == oid
    assert [x["state"] for x in p.pushed()] == ["pushed"] and p.pushed()[0]["invocation"] == p.rec["invocation"]
    assert p.pushed()[0]["phase"] == "execute" and p.pushed()[0]["publisher"] == "controller"
    assert (p.pushed()[0]["branch"], p.pushed()[0]["head"]) == (BRANCH, oid)  # r2 F5: the verified identity
    assert [x["kind"] for x in p.journal()] == ["intent", "outcome", "report", "reported"]
    assert p.holds() == []  # no publish hold and no U2.4 exit hold
    _assert_i3(p)
    p.tick()
    assert len(p.pushed()) == 1 and [x["kind"] for x in p.journal()] == ["intent", "outcome", "report", "reported"]


@pytest.mark.parametrize("fault, first, then", [
    ("after-intent", "start", "transport-outcome-missing"),  # no outcome: unknown, hold (r2 F7)
    ("after-proof", "start", "reported"),        # the hook died after its proof: git refused, retry
    ("after-outcome", "oid", "reported"),        # transport recorded: recover the report once
    ("after-report", "oid", "reported"),         # reported: nothing more
    ("after-transport", "oid", "transport-unrecorded"),  # green proof, remote == OID, no outcome (I3)
])
def test_kill_after_each_write(project, fault, first, then):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    driver = p.hook(after="exit 137") if fault == "after-proof" else KILL[fault]
    r = p.tick(driver=driver)
    assert fault == "after-proof" or r.returncode == 137, (r.returncode, r.stderr)  # the injected kill ran
    assert _remote(p.bare) == (oid if first == "oid" else p.rec["start_head"])
    p.tick()
    if then == "reported":
        assert len(p.pushed()) == 1 and _remote(p.bare) == oid
    else:
        assert p.pushed() == [] and then in p.hold_reasons()
        assert len([r for r in p.journal() if r["kind"] == "intent"]) == 1  # never a second transport
    p.tick()
    assert len(p.pushed()) == (1 if then == "reported" else 0)
    _assert_i3(p)


def test_kill_after_the_report_claim_recovers_the_journals_line_once(project):
    """[R] r2 F6: the claim row carries the whole line; a crash between the claim and the
    stream append is recovered by appending that same line, once."""
    p = project()
    p.launch_worker()
    oid = p.head()
    r = p.tick(driver=_exit_on_append("report", after=True))
    assert r.returncode == 137 and p.pushed() == []
    p.tick()
    p.tick()
    pushed, = p.pushed()
    claim, = [r for r in p.journal() if r["kind"] == "report"]
    assert pushed == {**claim["line"], "host": pushed["host"]} and pushed["head"] == oid
    assert "report-claimed-not-visible" not in p.hold_reasons()
    _assert_i3(p)


def test_a_crash_after_the_report_then_a_trimmed_stream_re_appends_the_same_line_once(project):
    """[R] B1 finding 5, r2 F6: the once-only report is keyed in `publish.jsonl`; a stream
    trimmed while the session is still open gets the journal's own line again, never a second."""
    p = project()
    p.launch_worker()
    r = p.tick(driver=KILL["after-report"])
    assert r.returncode == 137  # killed right after the live append, before the journal closed it
    first, = p.pushed()
    report = p.mod("report")
    path = report.reports_path(p.home)
    filler = {"worker": "other", "state": "idle", "epoch": int(time.time()), "note": "", "model": "m"}
    for _ in range(report.MAX_REPORT_LINES + 1):  # the real writer's append, which trims
        report._append_report(path, filler)
    assert p.pushed() == []  # our line was trimmed away
    p.tick()
    p.tick()
    again, = p.pushed()
    assert again == first and [x["kind"] for x in p.journal()].count("report") == 1
    _assert_i3(p)


# --- stop and veto at the pause points ---------------------------------------------------------

STOP = "assert d.stop(root, 'feat/x', force=True) == 0"  # the real stop: branch lock, record removal
ASKED = "datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)"
QPLAN = ".process-work/plans/2026-12-09-x.md"


def _ask(p: Project) -> str:
    """A real proceeded owner question in the branch's own plan (`owner_questions.ask`), committed
    before the worker runs; its qid."""
    from test_dispatch import Q_BLOCK, Q_PLAN_TEXT
    plan = p.wt / QPLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(Q_PLAN_TEXT)
    _git(p.wt, "add", "-A")
    _git(p.wt, "commit", "-qm", "plan")
    oq = p.mod("owner_questions")
    import datetime  # noqa: PLC0415
    asked = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)  # ASKED
    assert oq.ask(p.wt, QPLAN, Q_BLOCK.encode(), now=asked) == 0
    _git(p.wt, "push", "-q", "--no-verify", "origin", f"HEAD:refs/heads/{BRANCH}")  # the plan phase published it
    return _git(p.wt, "log", "-1", "--format=%s").rsplit("=", 1)[1]


def _veto(qid: str, *, waiting: Path | None = None, done: Path | None = None) -> str:
    """The real `owner_questions.veto()` (it commits the plan on the branch under the branch lock
    while the flag is armed, B2). `waiting` is touched when it asks for the branch lock; `done`
    gets `<rc> <time>` once it returned."""
    wrap = (f"orig_lock = d._review_slot_lock\n"
            f"def lock(r, b):\n    Path({str(waiting)!r}).write_text('')\n    return orig_lock(r, b)\n"
            f"d._review_slot_lock = lock\n") if waiting else ""
    tail = (f"Path({str(done)!r}).write_text(f'{{rc}} {{time.time()}}')" if done else "assert rc == 0")
    return (f"import datetime, time\nimport owner_questions as oq\n{wrap}"
            f"rc = oq.veto(root, {qid!r}, b'no, by name', now={ASKED} + datetime.timedelta(hours=2))\n{tail}")


def test_stop_before_transport_publishes_nothing(project):
    """[R]: the real stop succeeds under the branch lock before the intent; no intent, no push."""
    p = project()
    p.launch_worker()
    mark = p.tmp / "stopped"
    driver = ("orig = d._review_slot_lock\nn = [0]\n"
              "def lock(r, b):\n    n[0] += 1\n    if n[0] == 1:\n"
              f"        assert d.stop(root, 'feat/x', force=True) == 0\n        Path({str(mark)!r}).write_text('0')\n"
              "    return orig(r, b)\nd._review_slot_lock = lock\n")
    p.tick(driver=driver)
    assert mark.read_text() == "0" and p.mod("dispatch")._load_record(p.home, BRANCH) is None
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert not any(r["kind"] == "intent" for r in p.journal())


@pytest.mark.parametrize("what", ["stop", "veto"])
def test_stop_or_veto_in_the_hook_before_its_final_check_refuses_the_push(project, what):
    """[R]"""
    p = project()
    qid = _ask(p)
    p.launch_worker()
    p.tick(driver=p.hook(before=p.py(STOP if what == "stop" else _veto(qid))))
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert [x["verdict"] for x in p.proofs()] in (["revoked"], ["red"])
    _assert_i3(p)


def test_a_veto_during_the_final_authorization_waits_for_it_and_is_late(project):
    """[R] B1 finding 3: the final authorization holds the branch lock the veto takes. A veto
    that arrives while it runs commits only after it: the proof stands, git sends (I3: after
    the final check a veto cannot stop the transport), the report is withheld and held."""
    p = project()
    qid = _ask(p)
    p.launch_worker()
    oid = p.head()
    waiting, done = p.tmp / "veto-waiting", p.tmp / "veto-done"
    veto = p.py(_veto(qid, waiting=waiting, done=done))
    patch = (f"orig = ep._stopped\n"
             f"def _stopped(root_, rec, oid, d_):\n"
             f"    import subprocess\n"
             f"    subprocess.Popen(['sh', '-c', {veto!r}])\n"
             f"    while not Path({str(waiting)!r}).exists():\n        time.sleep(0.01)\n"
             f"    time.sleep(0.3)  # the veto now waits on the branch lock\n"
             f"    return orig(root_, rec, oid, d_)\n"
             f"ep._stopped = _stopped\n")
    after = f"while [ ! -f {shlex.quote(str(done))} ]; do sleep 0.05; done"
    p.tick(driver=p.hook(patch=patch, after=after))
    proof, = p.proofs()
    assert proof["verdict"] == "green"
    proof_file = next((p.queue / "publish-proof").glob("*.json"))
    rc, at = done.read_text().split()
    assert rc == "0"  # the real veto succeeded ...
    assert float(at) >= proof_file.stat().st_mtime  # ... only after the authorization released the lock
    assert _remote(p.bare) == oid and p.pushed() == []
    assert "revoked-after-transport" in p.hold_reasons()
    p.tick()
    assert p.pushed() == []
    _assert_i3(p)


@pytest.mark.parametrize("what", ["stop", "veto"])
def test_stop_or_veto_right_after_the_hooks_final_check_is_late_the_push_lands_no_report(project, what):
    """[R] The boundary: git sends after the hook exits. A stop or veto in that window cannot be
    honoured for the transport (I3 as worded); the report is withheld and held."""
    p = project()
    qid = _ask(p)
    p.launch_worker()
    oid = p.head()
    p.tick(driver=p.hook(after=p.py(STOP if what == "stop" else _veto(qid))))
    assert _remote(p.bare) == oid  # the late stop or veto did not stop the transport
    assert p.pushed() == []
    assert set(p.hold_reasons()) & {"stopped-after-transport", "revoked-after-transport"}
    _assert_i3(p)


@pytest.mark.parametrize("what", ["stop", "veto"])
def test_stop_or_veto_between_transport_and_report_withholds_the_report(project, what):
    """[R]"""
    p = project()
    qid = _ask(p)
    p.launch_worker()
    oid = p.head()
    stmt = STOP if what == "stop" else _veto(qid)
    driver = f"orig_r = ep._report\nep._report = lambda *a, **k: (exec({stmt!r}), orig_r(*a, **k))[1]\n"
    p.tick(driver=driver)
    assert _remote(p.bare) == oid and p.pushed() == []
    assert set(p.hold_reasons()) & {"stopped-after-transport", "revoked-after-transport",
                                    "publication-without-session"}
    p.tick()
    assert p.pushed() == []
    _assert_i3(p)


# --- foreign publisher, rejected transport, unreadable remote ----------------------------------

def test_a_foreign_push_of_the_same_oid_before_publication_holds(project):
    """[R] A worker that pushes anyway (it was told not to) makes the controller hold."""
    p = project()
    p.launch_worker()
    oid = p.head()
    _git(p.wt, "push", "-q", "--no-verify", "origin", f"{oid}:refs/heads/{BRANCH}")
    p.tick()
    assert p.pushed() == [] and "already-current" in p.hold_reasons()


def test_a_foreign_push_after_our_intent_holds(project):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    assert p.tick(driver=KILL["after-intent"]).returncode == 137
    _git(p.wt, "push", "-q", "--no-verify", "origin", f"{oid}:refs/heads/{BRANCH}")
    p.tick()
    assert p.pushed() == [] and "remote-equals-oid-without-green-proof" in p.hold_reasons()


def test_a_foreign_push_after_our_green_proof_and_dead_hook_holds(project):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    p.tick(driver=p.hook(after="exit 137"))  # our hook proved green, then died: git refused
    _git(p.wt, "push", "-q", "--no-verify", "origin", f"{oid}:refs/heads/{BRANCH}")
    p.tick()
    assert p.pushed() == []
    assert "remote-equals-oid-after-failed-transport" in p.hold_reasons()


def _reject(p: Project, on: bool) -> None:
    hook = p.bare / "hooks" / "pre-receive"
    if on:
        hook.write_text("#!/bin/sh\necho 'rejected by the receiving side' >&2\nexit 1\n")
        hook.chmod(0o755)
    else:
        hook.unlink()


def test_a_rejected_transport_gets_one_fresh_attempt_then_holds(project):
    """[R] B1 finding 5: a receiving hook rejects the green push, the ref stays at the old OID:
    one fresh guarded attempt (new nonce, new proof), then one hold, never a third."""
    p = project()
    p.launch_worker()
    _reject(p, True)
    p.tick()
    assert _remote(p.bare) == p.rec["start_head"]
    assert [(r["kind"], r.get("rc")) for r in p.journal()] == [("intent", None), ("outcome", 1)]
    p.tick()
    intents = [r for r in p.journal() if r["kind"] == "intent"]
    assert len(intents) == 2 and intents[0]["nonce"] != intents[1]["nonce"]
    assert intents[1]["old"] == intents[0]["old"] == p.rec["start_head"]
    assert [x["verdict"] for x in p.proofs()] == ["green", "green"]
    p.tick()
    p.tick()
    assert len([r for r in p.journal() if r["kind"] == "intent"]) == 2
    assert p.pushed() == [] and "transport-failed" in p.hold_reasons()
    _assert_i3(p)


def test_a_rejection_lifted_before_the_fresh_attempt_reports_once(project):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    _reject(p, True)
    p.tick()
    _reject(p, False)
    p.tick()
    p.tick()
    assert _remote(p.bare) == oid and len(p.pushed()) == 1
    _assert_i3(p)


def test_an_unreadable_remote_holds_and_recovers(project):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    _git(p.home, "remote", "set-url", "origin", f"ssh://testhost{p.tmp / 'nowhere.git'}")
    p.tick()
    assert "remote-unread" in p.hold_reasons() and p.journal() == []
    _git(p.home, "remote", "set-url", "origin", f"ssh://testhost{p.bare}")
    p.tick()
    assert len(p.pushed()) == 1 and _remote(p.bare) == oid
    assert "remote-unread" not in p.hold_reasons()
    _assert_i3(p)


def test_unreadable_after_transport_holds_then_recovers_once(project):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    driver = ("orig_rr = ep.remote_read\nn = [0]\n"
              "def rr(root, b, url):\n    n[0] += 1\n    return ('unread', None) if n[0] == 2 else orig_rr(root, b, url)\n"
              "ep.remote_read = rr\n")
    p.tick(driver=driver)
    assert _remote(p.bare) == oid and p.pushed() == [] and "remote-unread" in p.hold_reasons()
    p.tick()
    assert len(p.pushed()) == 1
    _assert_i3(p)


# --- pinning, hookless, the proof (I4), exit without result, red frame -------------------------

def test_the_pinned_hook_runs_without_the_installed_one_and_in_a_hookless_render(project):
    """[R]"""
    p = project(hooks=False)
    p.launch_worker()
    p.tick()
    assert len(p.pushed()) == 1 and [x["verdict"] for x in p.proofs()] == ["green"]
    _assert_i3(p)


def test_a_branch_that_rewrites_its_own_frame_cannot_forge_the_proof(project):
    """[R]"""
    p = project()
    frame = p.wt / "scripts/process/pre_push.py"
    frame.write_text("import sys\nsys.exit(0)\n")
    _git(p.wt, "commit", "-qam", "chore: a frame that passes everything")
    p.launch_worker()
    p.tick()
    # the branch's frame writes no proof: a proof exists only because the home's frame judged it
    assert [x["verdict"] for x in p.proofs()] == ["green"] and len(p.pushed()) == 1
    _assert_i3(p)


RED_GATE = {"red": {"module": None, "exec": [sys.executable, "-c", "raise SystemExit(1)"]}}


def test_a_red_frame_holds_and_is_never_rerun(project):
    """[R] A real red: the pushed commit's own gate fails in the home's frame."""
    p = project()
    p.launch_worker(files={"docs/process/gates.local.json": json.dumps(RED_GATE)})
    p.tick()
    assert "frame-red" in p.hold_reasons()
    p.tick()
    assert [r["kind"] for r in p.journal()] == ["intent", "outcome"]  # exactly one attempt
    assert [x["verdict"] for x in p.proofs()] == ["red"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


@pytest.mark.parametrize("ran, verdict", [
    ({"green": "run", "healed": True}, "red"),          # green only through a heal (I4)
    ({"green": "run", "owed": ["app"]}, "unknown"),     # a lane owed on the gate host
    ({}, "unknown"),                                    # a frame exit 0 on no named route
])
def test_a_healed_owed_or_unnamed_green_is_no_proof_and_holds_without_rerun(project, ran, verdict):
    """[R] B1 finding 4: the publish proof is one of I4's reusable greens. The frame's green is
    replaced, in the hook's own process, by one that healed, owed a lane or named no route."""
    p = project()
    p.launch_worker()
    patch = (f"def _run(root_, lines, env, ran_, url=None):\n    ran_.update({ran!r})\n    return 0\n"
             f"pre_push._run = _run\n")
    p.tick(driver=p.hook(patch=patch))
    p.tick()
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == [verdict]
    assert len([r for r in p.journal() if r["kind"] == "intent"]) == 1  # never re-run
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert f"frame-{verdict}" in p.hold_reasons()


def test_a_reused_green_is_never_a_publication_proof(project):
    """[R] r3 F2: a publication proof never accepts reused evidence — bound or not — and a
    fresh run is green."""
    p = project()
    ep = p.mod("execute_publish")
    line = type("L", (), {"remote_ref": "refs/heads/x", "remote_sha": "a" * 40, "local_sha": "b" * 40})
    ctx = {"ref": "refs/heads/x", "old": "a" * 40, "new": "b" * 40}
    (p.home / "docs/process/testing.local.json").write_text(json.dumps({"checks": {"receipt_binding": True}}))
    for route in ("sha-stamp", "tree-stamp", "delta-stamp", "certificate"):
        assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": route, "binding": True})[0] == "unknown"
    assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": "run", "binding": True})[0] == "green"
    assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": "run", "healed": True})[0] == "red"


def test_an_exit_without_a_completion_result_publishes_nothing(project):
    """[R]"""
    p = project()
    p.launch_worker(completion=False)
    p.tick()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == [] and p.journal() == []
    assert "no-completion-result" in p.hold_reasons()


# --- the board, the full tick, flag off ---------------------------------------------------------

def test_an_open_publication_stays_on_the_board_after_its_session_is_stopped(project):
    """[R] Recovery reads `publish.jsonl`, not only the records."""
    p = project()
    p.launch_worker()
    assert p.tick(driver=KILL["after-transport"]).returncode == 137
    d = p.mod("dispatch")
    assert d.stop(p.home, BRANCH, force=True) == 0
    p.tick()
    assert "publication-without-session" in p.hold_reasons() and p.pushed() == []
    board = p.mod("tower").board(p.home)
    assert any(h.get("source") == "publish" and h.get("scope") == f"publish:{BRANCH}" for h in board)


def test_the_unstubbed_tick_keeps_a_held_publication_and_launches_nothing(project):
    """[R] The whole tick (chain included) on a held publication: the record stays, no new run."""
    p = project()
    p.launch_worker()
    assert p.tick(driver=KILL["after-transport"]).returncode == 137
    p.tick(full=True)
    assert p.mod("dispatch")._load_record(p.home, BRANCH) is not None
    assert p.pushed() == [] and "transport-unrecorded" in p.hold_reasons()
    p.tick(full=True)
    assert p.mod("dispatch")._load_record(p.home, BRANCH)[1]["invocation"] == p.rec["invocation"]


def test_a_workers_own_pushed_report_does_not_move_a_controller_run(project):
    """[R] Only the controller's `pushed` (this invocation) counts for a controller-published run."""
    p = project()
    rec = p.launch_worker()
    d, report = p.mod("dispatch"), p.mod("report")
    report.write_report(p.wt, "pushed", issue=7, worker=BRANCH, note="the worker pushed anyway", model="m")
    assert d.session_report(rec, report.read_reports(p.home)) is None
    legacy = {k: v for k, v in rec.items() if k != "publisher"}
    assert d.session_report(legacy, report.read_reports(p.home))["state"] == "pushed"


def test_flag_off_the_real_dispatcher_tick_decides_as_the_base(project):
    """[P] r2 F8: a legacy supervised execute record (no publisher), the flag off, through the
    real dispatcher CLI (`dispatch.py autopilot`, every step): the tick succeeds and decides as
    the base — no journal, no publish hold, no push, the same hold reasons."""
    p = project(flag=False)
    d = p.mod("dispatch")
    rec = p.launch_worker(completion=False)  # a legacy worker writes no completion result
    rec.pop("publisher")
    rec.pop("result")
    d._write_record(p.home, BRANCH, rec)
    r = subprocess.run([sys.executable, "scripts/process/dispatch.py", "autopilot"], cwd=p.home,
                       capture_output=True, text=True, env=_env(), timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (p.queue / "publish.jsonl").exists() and p.pushed() == []
    assert [h for h in p.holds() if h.get("source") == "publish"] == []
    assert _remote(p.bare) == rec["start_head"]
    # the base's decisions for this record (measured on e4c54c32 through the same CLI): no hold
    # of any source, the session record kept
    assert p.holds() == [] and d._load_record(p.home, BRANCH) is not None


def test_flag_armed_but_disarmed_after_launch_holds(project):
    """[R] Rollback: a record launched armed is never published once the flag is off."""
    p = project()
    p.launch_worker()
    pol = p.home / "docs/process/model-policy.json"
    data = json.loads(pol.read_text())
    data["autopilot"]["execute_publish"] = False
    pol.write_text(json.dumps(data))
    p.tick()
    assert p.journal() == [] and p.pushed() == [] and "flag-disarmed" in p.hold_reasons()


# --- the base: what the worker route proves today ---------------------------------------------

def test_base_pushed_report_accepts_origin_ahead_of_head(project):
    """[P] `report.py pushed` (the worker route) is not an exact read: origin ahead of HEAD passes."""
    p = project()
    _git(p.wt, "commit", "-q", "--allow-empty", "-m", "one")
    _git(p.wt, "commit", "-q", "--allow-empty", "-m", "two")
    _git(p.wt, "push", "-q", "--no-verify", "origin", f"HEAD:refs/heads/{BRANCH}")
    _git(p.wt, "reset", "-q", "--hard", "HEAD~1")
    assert p.mod("report").pushed_refusal(p.wt) is None


def test_base_a_worker_push_without_the_hook_transports_without_any_proof(project):
    """[P]"""
    p = project(hooks=False)
    _git(p.wt, "commit", "-q", "--allow-empty", "-m", "work")
    _git(p.wt, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    assert _remote(p.bare) == p.head() and p.proofs() == []


# --- review r1: one test per finding through the real entry points ----------------------------

def test_r1_1_the_completion_path_is_a_verified_ignored_path_inside_the_worktree(project, tmp_path):
    """[R] r1 F1: the launch's completion path lies in the worktree (a sandboxed worker can write
    it) under a path git ignores there; where git does not ignore it the run keeps the worker route."""
    p = project()
    ep, d = p.mod("execute_publish"), p.mod("dispatch")
    chosen, why = ep.launch_plan(p.home, d, p.wt, harness="codex", phase="execute", quick=False, warm=False,
                                 remote=False, base="b" * 40)
    path = Path(chosen["result"])
    assert why is None and path.parent == p.wt / ".process-work/publish"
    assert (chosen["publisher"], chosen["publish_hook"], chosen["publish_base"]) == ("controller", "guard", "b" * 40)
    rel = path.relative_to(p.wt).as_posix()
    assert subprocess.run(["git", "-C", str(p.wt), "check-ignore", "-q", "--no-index", rel]).returncode == 0
    ignore = p.wt / ".process-work/.gitignore"
    ignore.write_text("\n".join(x for x in ignore.read_text().splitlines() if "publish/" not in x) + "\n")
    chosen, why = ep.launch_plan(p.home, d, p.wt, harness="codex", phase="execute", quick=False, warm=False,
                                 remote=False)
    assert chosen is None and "not git-ignored" in why


def test_r1_2_the_controllers_gate_runner_decides_not_the_candidates(project):
    """[R] r1 F2: the candidate replaces its own gate runner with one that always passes while its
    gate is red; the controller's runner runs that gate against the candidate and the proof is red."""
    p = project()
    p.launch_worker(files={"docs/process/gates.local.json": json.dumps(RED_GATE),
                           "scripts/process/gate_runner.py": "raise SystemExit(0)\n"})
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == ["red"] and "frame-red" in p.hold_reasons()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r1_3_a_retry_runs_the_gates_again_no_sha_stamp_shortcut(project):
    """[R] r1 F3: the first transport is rejected after a green frame (a SHA stamp is written).
    An ignored local gate script turns red before the one retry: the publication's frame skips the
    SHA-stamp early return, the gate runner's own key sees the changed script, the proof is red."""
    p = project()
    script = p.wt / "gate-local.py"
    (p.home / ".git/info").mkdir(exist_ok=True)
    with (p.home / ".git/info/exclude").open("a") as fh:
        fh.write("gate-local.py\n")
    script.write_text("raise SystemExit(0)\n")
    gate = {"local": {"module": None, "exec": [sys.executable, str(script)]}}
    p.launch_worker(files={"docs/process/gates.local.json": json.dumps(gate)})
    _reject(p, True)
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == ["green"]
    _reject(p, False)
    script.write_text("raise SystemExit(1)\n")
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == ["green", "red"] and "frame-red" in p.hold_reasons()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


PYTEST_STACK = {"paths": ["app/"], "runner": [sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                              "{paths}"],
                "tests": ["app_tests/test_*.py"], "map": [{"from": "app/*.py", "to": ["app_tests"]}],
                "unmapped": "skip"}


def test_r1_4_an_evidence_refusal_is_no_proof(project):
    """[R] r1 F4: the configured pytest command runs green while `PYTEST_ADDOPTS` (listed in
    `certificate_env`) is set; the frame refuses its evidence (no stamp) and the publication
    carries that refusal: unknown, a hold, no push."""
    p = project()
    files = {"docs/process/testing.local.json": json.dumps({"certificate_env": ["PYTEST_ADDOPTS"],
                                                            "stacks": {"app": PYTEST_STACK}}),
             "app/code.py": "x = 2\n", "app/__init__.py": "",
             "app_tests/test_code.py": "def test_x():\n    pass\n"}
    p.launch_worker(files=files)
    p.tick(env={"PYTEST_ADDOPTS": "--collect-only", "PYTHONDONTWRITEBYTECODE": "1"})
    proof, = p.proofs()
    assert proof["verdict"] == "unknown" and "PYTEST_ADDOPTS" in proof["reason"], proof
    assert "frame-unknown" in p.hold_reasons()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def _steward_blocked(p: Project) -> str:
    """The documented steward hold: the real report CLI from the steward's own checkout (the home),
    `blocked --worker <branch>` without `--by steward`."""
    return (f"(cd {shlex.quote(str(p.home))} && {shlex.quote(sys.executable)} scripts/process/report.py "
            f"blocked --worker {BRANCH} --class other --note 'steward hold' >/dev/null)")


def test_r1_5_a_steward_hold_before_the_final_check_refuses_the_push(project):
    """[R] r1 F5"""
    p = project()
    p.launch_worker()
    p.tick(driver=p.hook(before=_steward_blocked(p)))
    assert [x["verdict"] for x in p.proofs()] == ["revoked"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r1_5_a_steward_hold_before_the_report_withholds_it(project):
    """[R] r1 F5"""
    p = project()
    p.launch_worker()
    oid = p.head()
    stmt = f"import subprocess\nsubprocess.run({_steward_blocked(p)!r}, shell=True, check=True)"
    driver = f"orig_r = ep._report\nep._report = lambda *a, **k: (exec({stmt!r}), orig_r(*a, **k))[1]\n"
    p.tick(driver=driver)
    assert _remote(p.bare) == oid and p.pushed() == []
    assert "revoked-after-transport" in p.hold_reasons()


def test_r1_5_a_damaged_report_stream_holds_before_transport(project):
    """[R] r1 F5: a strict read — a stream that cannot be read is no clear branch."""
    p = project()
    p.launch_worker()
    path = p.mod("report").reports_path(p.home)
    with path.open("a") as fh:
        fh.write("{not json\n")
    p.tick()
    assert "revoked-before-transport" in p.hold_reasons()
    assert not any(r["kind"] == "intent" for r in p.journal()) and _remote(p.bare) == p.rec["start_head"]


def test_r1_6_a_rollback_after_a_recorded_transport_is_never_pushed_again(project):
    """[R] r1 F6: the push landed and its outcome rc 0 is durable; the controller dies before the
    report and an operator restores the old tip. Recovery holds and transports nothing."""
    p = project()
    p.launch_worker()
    assert p.tick(driver=KILL["after-outcome"]).returncode == 137
    assert _remote(p.bare) == p.head()
    subprocess.run(["git", "--git-dir", str(p.bare), "update-ref", f"refs/heads/{BRANCH}", p.rec["start_head"]],
                   check=True)
    p.tick()
    p.tick()
    assert "remote-changed-after-publication" in p.hold_reasons()
    assert len([r for r in p.journal() if r["kind"] == "intent"]) == 1
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r1_7_a_push_url_other_than_the_fetch_url_holds_before_transport(project):
    """[R] r1 F7"""
    p = project()
    other = p.tmp / "other.git"
    subprocess.run(["git", "init", "-q", "--bare", str(other)], check=True)
    _git(p.home, "config", "remote.origin.pushurl", str(other))
    p.launch_worker()
    p.tick()
    assert "endpoint-unsupported" in p.hold_reasons() and p.journal() == []
    assert _remote(p.bare) == p.rec["start_head"] and _remote(other) == "" and p.pushed() == []


def test_r1_7_the_intent_binds_the_url_the_hook_and_the_reads_use(project):
    """[R] r1 F7"""
    p = project()
    p.launch_worker()
    p.tick()
    intent, = [r for r in p.journal() if r["kind"] == "intent"]
    assert intent["url"] == f"ssh://testhost{p.bare}" and len(p.pushed()) == 1


def test_r1_8_a_scoped_lane_keeps_the_worker_route_with_a_note(project):
    """[R] r1 F8: the remote `scoped_lane: full` run names no bound green yet — the launch keeps
    the legacy route and says so."""
    p = project()
    ep, d = p.mod("execute_publish"), p.mod("dispatch")
    profile = {"scoped_lane": "full", "lane_dir": str(p.tmp / "lanes"),
               "lanes": {"scoped": {"wait": 0},
                         "full": {"host": "testlane", "remote_root": "/srv/lane", "run_timeout": 60, "slots": 1}},
               "stacks": {"app": {"paths": ["app/"], "runner": ["run", "{paths}"], "unmapped": "skip"}}}
    (p.wt / "docs/process/testing.local.json").write_text(json.dumps(profile))
    chosen, why = ep.launch_plan(p.home, d, p.wt, harness="codex", phase="execute", quick=False, warm=False,
                                 remote=False)
    assert chosen is None and why == "a scoped test lane is configured"


def test_r1_9_the_deadline_follows_the_suite_and_a_timeout_kills_the_hooks_group(project):
    """[R] r1 F9, r2 F7: the deadline covers the configured suites; on the deadline the push's
    process group is killed and the publication holds — no retry beside a possible survivor."""
    p = project()
    ep, pre_push = p.mod("execute_publish"), p.mod("pre_push")
    stacks = {"app": {**PYTEST_STACK, "timeout": 7200}, "web": {**PYTEST_STACK, "paths": ["web/"], "timeout": 1800}}
    (p.wt / "docs/process/testing.local.json").write_text(json.dumps({"stacks": stacks}))
    assert ep.transport_deadline(p.wt) >= 7200 + 1800 + pre_push.GATES_TIMEOUT_S  # both stacks, then the gates
    (p.wt / "docs/process/testing.local.json").unlink()
    p.launch_worker()
    oid = p.head()
    pid = p.tmp / "child.pid"
    hang = f"sleep 300 & echo $! > {shlex.quote(str(pid))}; sleep 300"
    p.tick(driver="ep.transport_deadline = lambda wt: 2\n" + p.hook(before=hang))
    outcome, = [r for r in p.journal() if r["kind"] == "outcome"]
    assert outcome["rc"] == 124
    child = int(pid.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    assert "transport-timeout" in p.hold_reasons()
    p.tick()  # r2 F7: a timed-out transport holds — descendants may outlive git; no retry
    assert len([r for r in p.journal() if r["kind"] == "intent"]) == 1
    assert _remote(p.bare) != oid and p.pushed() == []


# --- review r2: one test per finding through the real entry points ----------------------------

def test_r2_1_the_retry_runs_a_cacheable_gate_again(project):
    """[R] r2 F1: a cacheable gate (a local `command` gate: its script is hashed) reads an
    ignored input. The first transport is rejected after a green frame; the input turns red;
    the retry's runner runs with `--no-cache`, so the gate runs again and the proof is red."""
    p = project()
    with (p.home / ".git/info/exclude").open("a") as fh:
        fh.write("gate-input\n")
    (p.wt / "gate-input").write_text("ok\n")
    script = ("import pathlib, sys\n"
              "sys.exit(0 if pathlib.Path('gate-input').read_text().strip() == 'ok' else 1)\n")
    gate = {"local": {"module": None, "command": ["gate_local.py"]}}
    p.launch_worker(files={"docs/process/gates.local.json": json.dumps(gate), "gate_local.py": script})
    _reject(p, True)
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == ["green"]
    _reject(p, False)
    (p.wt / "gate-input").write_text("red\n")
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == ["green", "red"] and "frame-red" in p.hold_reasons()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r2_2_a_healed_publication_run_writes_no_stamp(project):
    """[R] r2 F2: through the real test runner — a flaky test heals on the narrowed re-run
    (`checks.receipt_binding` off). The proof is red and no SHA, tree or reach stamp is written,
    so no later ordinary push can reuse that green."""
    from test_test_select import _FLAKY_RUNNER, _FLAKY_TESTS, BACKEND
    p = project()
    stack = {**BACKEND, "runner": [sys.executable, "run.py", "{paths}"], "full": [sys.executable, "run.py"]}
    cfg = {"stacks": {"backend": stack}, "red_ids": [{"stack": "backend", "narrow": True}]}
    ut, heal = p.tmp / "ut", p.tmp / "heal-state"
    ut.mkdir()
    heal.mkdir()
    (ut / "test_unit.py").write_text(_FLAKY_TESTS)
    (heal / "FLAKE").write_text("x")
    p.launch_worker(files={"docs/process/testing.local.json": json.dumps(cfg), "backend/run.py": _FLAKY_RUNNER,
                           "backend/tests/api/test_api.py": "x = 2\n"})
    r = p.tick(env={"UT": str(ut / "test_unit.py"), "HEAL_STATE": str(heal), "PYTEST_ADDOPTS": "",
                    "PYTHONPATH": "", "PYTEST_PLUGINS": "", "PYTHONDONTWRITEBYTECODE": "1"})
    proof, = p.proofs()
    assert proof["verdict"] == "red" and not (heal / "FLAKE").exists(), (proof, r.stderr)  # it healed
    stamps = Path(_git(p.wt, "rev-parse", "--path-format=absolute", "--git-path", "process-push-ok"))
    assert not stamps.exists() or stamps.read_text().strip() == "", stamps.read_text()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def _report_cli(cwd: Path, state: str, *, phase: str | None = None, extra: str = "") -> str:
    env = f"PROCESS_PHASE={phase} " if phase else ""
    return (f"(cd {shlex.quote(str(cwd))} && {env}{shlex.quote(sys.executable)} scripts/process/report.py "
            f"{state} --worker {BRANCH} --note r2 {extra} >/dev/null)")


def test_r2_3_a_newer_worker_line_does_not_release_a_steward_hold(project):
    """[R] r2 F3: the steward blocks, then the worker's own line arrives (later epoch) before
    the final check: the hold stays — only the steward releases it."""
    p = project()
    p.launch_worker()
    before = (_report_cli(p.home, "blocked", extra="--class other") + "; sleep 1.1; "
              + _report_cli(p.wt, "idle", phase="execute"))
    p.tick(driver=p.hook(before=before))
    assert [x["verdict"] for x in p.proofs()] == ["revoked"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r2_3_a_later_steward_line_releases_the_hold(project):
    """[R] (a control: it passes on the r1 tree too) r2 F3: the steward's own later line from its checkout releases its hold."""
    p = project()
    p.launch_worker()
    oid = p.head()
    before = (_report_cli(p.home, "blocked", extra="--class other") + "; sleep 1.1; "
              + _report_cli(p.home, "idle"))
    p.tick(driver=p.hook(before=before))
    assert [x["verdict"] for x in p.proofs()] == ["green"]
    assert _remote(p.bare) == oid and len(p.pushed()) == 1


@pytest.mark.parametrize("kind", ["absolute", "file", "relative"])
def test_r2_4_a_local_origin_url_holds_before_any_intent(project, kind):
    """[R] r2 F4: a local, file or relative URL resolves per checkout (the controller's and the
    worktree's): unsupported, a hold before the intent, nothing pushed."""
    p = project()
    p.launch_worker()
    url = {"absolute": str(p.bare), "file": f"file://{p.bare}", "relative": "../origin.git"}[kind]
    _git(p.home, "remote", "set-url", "origin", url)
    p.tick()
    assert "endpoint-unsupported" in p.hold_reasons() and p.journal() == []
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r2_5_a_commit_during_the_reports_remote_read_withholds_the_report(project):
    """[R] r2 F5: the report names the verified (branch, oid), and revocation is checked again
    after the remote read: a local commit made during that read withholds the report."""
    p = project()
    p.launch_worker()
    oid = p.head()
    commit = f"subprocess.run(['git', '-C', {str(p.wt)!r}, 'commit', '-q', '--allow-empty', '-m', 'late'], check=True)"
    driver = ("import subprocess\norig_rr = ep.remote_read\nn = [0]\n"
              "def rr(root_, b, url):\n    n[0] += 1\n"
              f"    if n[0] == 3:\n        {commit}\n"
              "    return orig_rr(root_, b, url)\nep.remote_read = rr\n")
    p.tick(driver=driver)
    assert _remote(p.bare) == oid and p.pushed() == []
    assert "revoked-after-transport" in p.hold_reasons()


# --- review r3 (cap): one test per finding through the real entry points ----------------------

def test_r3_1_a_pending_claim_replays_only_after_the_same_checks(project):
    """[R] r3 F1: the tick dies after the claim, before the line; origin is rolled back before
    the next tick. The replay runs the first append's checks: it holds, appends nothing, and the
    claim stays open on the publication board."""
    p = project()
    p.launch_worker()
    r = p.tick(driver=_exit_on_append("report", after=True))
    assert r.returncode == 137 and p.pushed() == []
    subprocess.run(["git", "--git-dir", str(p.bare), "update-ref", f"refs/heads/{BRANCH}", p.rec["start_head"]],
                   check=True)
    p.tick()
    assert p.pushed() == [] and "remote-changed-before-report" in p.hold_reasons()
    ep, d = p.mod("execute_publish"), p.mod("dispatch")
    assert [o["invocation"] for o in ep.open_publications(p.home, d)] == [p.rec["invocation"]]


def test_r3_1_a_stop_after_the_claim_keeps_the_publication_on_the_board(project):
    """[R] r3 F1"""
    p = project()
    p.launch_worker()
    assert p.tick(driver=_exit_on_append("report", after=True)).returncode == 137
    assert p.mod("dispatch").stop(p.home, BRANCH, force=True) == 0
    p.tick()
    assert p.pushed() == [] and "publication-without-session" in p.hold_reasons()
    board = p.mod("tower").board(p.home)
    assert any(h.get("source") == "publish" and h.get("scope") == f"publish:{BRANCH}" for h in board)


def test_r3_2_a_retry_runs_its_tests_fresh(project):
    """[R] r3 F2: the first transport is rejected after a fresh green; the one retry never reuses
    that attempt's stamps or proof — its frame runs the tests again (route `run`) and publishes."""
    p = project()
    p.launch_worker(files={"docs/process/testing.local.json": json.dumps({"stacks": {"app": PYTEST_STACK}}),
                           "app/code.py": "x = 2\n", "app/__init__.py": "",
                           "app_tests/test_code.py": "def test_x():\n    pass\n"})
    env = {"PYTHONDONTWRITEBYTECODE": "1"}
    _reject(p, True)
    p.tick(env=env)
    _reject(p, False)
    p.tick(env=env)
    assert [(x["verdict"], x["route"]) for x in p.proofs()] == [("green", "run"), ("green", "run")]
    assert len(p.pushed()) == 1
    _assert_i3(p)


def _steward_line(state: str) -> dict:
    return {"worker": BRANCH, "state": state, "epoch": int(time.time()), "note": "steward", "model": "m",
            "branch": "main", "phase": ""}


def _publish_report_sh(p: Project, host: str, state: str, fields: dict | None = None) -> str:
    """A shell line: another host's steward publishes `state` (epoch now) to origin only."""
    return p.py(f"import json, subprocess, time\n"
                f"line = json.dumps({{**{ {**_steward_line(state), **(fields or {})}!r}, 'epoch': int(time.time())}}) + '\\n'\n"
                f"blob = subprocess.run(['git', '--git-dir', {str(p.bare)!r}, 'hash-object', '-w', '--stdin'], "
                f"input=line, capture_output=True, text=True, check=True).stdout.strip()\n"
                f"subprocess.run(['git', '--git-dir', {str(p.bare)!r}, 'update-ref', "
                f"'refs/process/reports/{host}', blob], check=True)")


def test_r3_3_a_steward_hold_published_from_another_host_refuses_the_push(project):
    """[R] r3 F3: a steward on another host publishes `blocked` before the final check; the
    final authorization refreshes the published reports and sees it."""
    p = project()
    p.launch_worker()
    p.tick(driver=p.hook(before=_publish_report_sh(p, "stewardhost", "blocked")))
    assert [x["verdict"] for x in p.proofs()] == ["revoked"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r3_3_another_hosts_open_hold_survives_a_local_release(project):
    """[R] r3 F3: holds are judged per source host — a later local block and release do not
    release the other host's older open block."""
    p = project()
    p.launch_worker()
    before = (_publish_report_sh(p, "stewardhost", "blocked") + "; sleep 1.1; "
              + _report_cli(p.home, "blocked", extra="--class other") + "; sleep 1.1; " + _report_cli(p.home, "idle"))
    p.tick(driver=p.hook(before=before))
    assert [x["verdict"] for x in p.proofs()] == ["revoked"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_v3_a_steward_hold_published_while_the_hook_waits_for_the_lock_refuses_the_push(project):
    """[R] verify F3: the steward's `blocked` reaches origin while the hook waits for the branch
    lock (after any earlier refresh); the refresh under the lock sees it."""
    p = project()
    p.launch_worker()
    publish = _publish_report_sh(p, "stewardhost", "blocked")
    patch = ("import contextlib\n_lock = d._review_slot_lock\n"
             "@contextlib.contextmanager\n"
             "def _waiting(home, branch):\n"
             f"    os.system({publish!r})\n"
             "    with _lock(home, branch) as held:\n"
             "        yield held\n"
             "d._review_slot_lock = _waiting\n")
    p.tick(driver=p.hook(patch=patch))
    assert [x["verdict"] for x in p.proofs()] == ["revoked"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_v3_holds_are_grouped_by_report_ref_not_the_rows_host_field(project):
    """[R] verify F3: two report refs whose rows carry the same `host` value — a later release
    on one ref does not release the other ref's open block."""
    p = project()
    p.launch_worker()
    before = (_publish_report_sh(p, "hosta", "blocked", {"host": "shared"}) + "; sleep 1.1; "
              + _publish_report_sh(p, "hostb", "idle", {"host": "shared"}))
    p.tick(driver=p.hook(before=before))
    assert [x["verdict"] for x in p.proofs()] == ["revoked"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r3_3_an_unrefreshable_report_stream_refuses_the_push(project):
    """[R] r3 F3: the refresh before the final authorization fails: no green proof."""
    p = project()
    p.launch_worker()
    p.tick(driver=p.hook(patch="import report\nreport.fetch_reports = lambda *a, **k: False\n"))
    proof, = p.proofs()
    assert proof["verdict"] == "revoked" and "refreshed" in proof["reason"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


OTHER_HOOK = "#!/bin/sh\n# a project's own pre-push chain\nexit 0\n"


def test_r3_4_a_hook_chain_installed_after_launch_holds_before_transport(project):
    """[R] r3 F4"""
    p = project()
    p.launch_worker()
    (p.home / ".git/hooks/pre-push").write_text(OTHER_HOOK)
    p.tick()
    assert "hook-changed" in p.hold_reasons() and p.journal() == []
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r3_4_a_hook_chain_installed_during_the_frame_refuses_the_push(project):
    """[R] r3 F4: rechecked at the final authorization too."""
    p = project()
    p.launch_worker()
    install = f"printf '%s' {shlex.quote(OTHER_HOOK)} > {shlex.quote(str(p.home / '.git/hooks/pre-push'))}"
    p.tick(driver=p.hook(before=install))
    proof, = p.proofs()
    assert proof["verdict"] == "revoked" and "hook chain" in proof["reason"]
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []


def test_r3_5_a_restarted_execute_with_no_new_commit_publishes(project):
    """[R] r3 F5: the work was committed by an earlier run of the phase and never pushed; the
    restarted execute exits clean at its launch HEAD. It lies ahead of the bound execute base
    (origin's branch commit at the phase start), so it publishes."""
    p = project()
    (p.wt / "code.py").write_text("x = 3\n")
    _git(p.wt, "add", "-A")
    _git(p.wt, "commit", "-qm", "feat: the work, from the earlier run")
    p.launch_worker(commit=False)
    oid = p.head()
    assert oid == p.rec["start_head"] and p.rec["publish_base"] != oid
    p.tick()
    assert _remote(p.bare) == oid and len(p.pushed()) == 1
    _assert_i3(p)


def test_r3_7_the_ignore_rule_hides_only_the_completion_files_flags_off(project):
    """[R] r3 F7, flags off: the rule names the generated completion files only — a project's
    own `publish/` folder elsewhere under `.process-work/` stays visible."""
    p = project(flag=False)
    own = ".process-work/reviews/publish/notes.md"
    (p.wt / own).parent.mkdir(parents=True, exist_ok=True)
    (p.wt / own).write_text("mine\n")
    ignored = lambda rel: subprocess.run(["git", "-C", str(p.wt), "check-ignore", "-q", "--no-index", rel]  # noqa: E731
                                         ).returncode == 0
    assert not ignored(own) and not ignored(".process-work/publish/notes.md")
    assert ignored(".process-work/publish/completion-0123abcd.json")


# --- the launch wiring with the flag on, and the chain after `pushed` ---------------------------

def _e2e(render, tmp_path, *, flag: bool, hook: str | None = None):
    """test_publish_e2e's project (default modules, hooks installed), the scripted Codex worker
    writing its completion result when the launch names one."""
    from test_dispatch_codex import PASS
    from test_publish_e2e import DEFAULT, _setup as e2e_setup
    out = render(tmp_path / "p", {"project_name": "d", "modules": DEFAULT})
    out = e2e_setup(out, tmp_path, "default-hooks", PASS)
    binary = tmp_path / "bin" / "codex"
    text = binary.read_text()
    anchor = "        subprocess.run(['git', 'commit', '-q', '-m', 'feat: the work'], check=True)\n"
    assert anchor in text
    binary.write_text(text.replace(anchor, anchor + (
        "        import os\n"
        "        pathlib.Path(os.environ['PROBE_PROMPT']).write_text(sys.argv[-1])\n"
        "        if os.environ.get('PROCESS_COMPLETION'):\n"
        "            head = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()\n"
        "            pathlib.Path(os.environ['PROCESS_COMPLETION']).write_text(json.dumps({'head': head}))\n")))
    local = out / "docs/process/model-policy.local.json"
    data = json.loads(local.read_text())
    if flag:
        data["autopilot"] = {"execute_publish": True}
    local.write_text(json.dumps(data))
    if hook is not None:
        (out / ".git/hooks/pre-push").write_text(hook)
    ssh_origin(out, tmp_path / "origin.git", tmp_path)  # an absolute remote URL (r2 F4)
    return out


def _start_execute(out: Path, tmp_path: Path):
    from test_publish_e2e import _dispatch, _record, _wait
    r = _dispatch(out, "start", "--issue", "7", "--phase", "execute", "--tier", "2", "--branch", "7-widget",
                  "--harness", "codex", env={"PROBE_PROMPT": str(tmp_path / "prompt.txt")})
    assert r.returncode == 0, r.stdout + r.stderr
    row = _wait(out)
    assert row["outcome"] == "completed", row
    return _record(out), row


def test_launch_wiring_with_the_flag_on_and_the_chain_after_pushed(render, tmp_path):
    """[R] The real `dispatch.py start` chooses the controller (standalone guard installed),
    tells the worker not to push, and the real tick publishes; the chain then moves the branch
    to its review on the controller's `pushed`."""
    from test_publish_e2e import _dispatch, _record, _remote, _rows
    out = _e2e(render, tmp_path, flag=True)
    rec, row = _start_execute(out, tmp_path)
    assert rec["publisher"] == "controller" and Path(rec["result"]).is_file()
    assert Path(rec["result"]).parent == Path(rec["worktree"]) / ".process-work/publish"  # r1 F1
    prompt = (tmp_path / "prompt.txt").read_text()
    assert "Do not push and do not run `report.py pushed`" in prompt
    assert _remote(out) != row["head_at_exit"]  # the worker did not push
    r = _dispatch(out, "autopilot")
    assert _remote(out) == row["head_at_exit"], r.stdout + r.stderr
    pushed = [x for x in _rows(out) if x["state"] == "pushed"]
    assert len(pushed) == 1 and pushed[0]["invocation"] == rec["invocation"]
    assert _record(out)["phase"] == "review", (r.stdout, r.stderr)  # the chain read the controller's line
    holds = out / ".git/process-dispatch/queue/holds.jsonl"
    assert not any(h.get("source") == "publish" and h.get("kind") == "hold"
                   for h in (json.loads(x) for x in (holds.read_text().splitlines() if holds.exists() else [])))


def test_launch_keeps_the_worker_route_under_another_hook_chain(render, tmp_path):
    """[P] A pre-push hook that is neither the standalone guard nor absent (a pre-commit chain)
    keeps the legacy route: the pinned hook would replace it."""
    out = _e2e(render, tmp_path, flag=True, hook="#!/bin/sh\n# pre-commit framework\nexit 0\n")
    rec, _ = _start_execute(out, tmp_path)
    assert "publisher" not in rec and "result" not in rec
    assert "Do not push" not in (tmp_path / "prompt.txt").read_text()


def test_v3_origin_down_after_the_start_checks_binds_the_verified_base(render, tmp_path):
    """[P] verify NEW, through `dispatch.py start`: origin goes down after the start's own
    origin check (an execute start that cannot ask origin refuses, rc 3) — the bound execute
    base is that verified read of origin's tip, never an unread `""`."""
    out = _e2e(render, tmp_path, flag=True)
    ssh, marker = tmp_path / "fake-ssh", tmp_path / "origin-down"
    ssh.write_text(ssh.read_text().replace(
        "for a;", f'case "$*" in *upload-pack*) [ -e {shlex.quote(str(marker))} ] && exit 128;; esac\nfor a;'))
    # origin goes down after the start's own checks (at the model probe, right before the base
    # read) and is back when the worker runs
    binary = tmp_path / "bin" / "codex"
    anchor = "if len(sys.argv) > 1 and sys.argv[1] == 'exec':\n"
    text = binary.read_text()
    assert anchor in text
    binary.write_text(text.replace(anchor, (
        f"import pathlib as _pl\n_mark = _pl.Path({str(marker)!r})\n"
        "if sys.argv[1:2] == ['app-server']:\n    _mark.write_text('')\n"
        "elif sys.argv[1:2] == ['exec']:\n    _mark.unlink(missing_ok=True)\n") + anchor, 1))
    from test_publish_e2e import _remote as _origin_tip
    tip = _origin_tip(out)
    rec, _ = _start_execute(out, tmp_path)
    assert marker.exists() is False
    assert tip and rec["publisher"] == "controller" and rec["publish_base"] == tip, rec


def test_v3_an_unread_launch_base_keeps_the_worker_route(project):
    """[R] verify NEW: `launch_plan` given no base read (None: origin could not be asked) keeps
    the worker route instead of binding it as "not on origin"."""
    p = project()
    ep, d = p.mod("execute_publish"), p.mod("dispatch")
    chosen, why = ep.launch_plan(p.home, d, p.wt, harness="codex", phase="execute", quick=False, warm=False,
                                 remote=False, base=None)
    assert chosen is None and "could not be read at launch" in why


def test_launch_with_the_flag_off_is_the_base(render, tmp_path):
    """[P]"""
    out = _e2e(render, tmp_path, flag=False)
    rec, _ = _start_execute(out, tmp_path)
    assert "publisher" not in rec and "result" not in rec
    assert "Do not push" not in (tmp_path / "prompt.txt").read_text()


def test_a_quarantined_red_gives_no_publish_proof(project):
    """[P] v2.136 Q (AC-7): a controller publication ignores the quarantine — armed, with a
    valid entry for its only red (an untouched, opted-in test of a direct pytest step), the
    frame reaches the suite, is red, and the proof is red; no stamp, no transport. A frame
    route named `suppressed` is no green route either."""
    p = project()
    from test_receipt_i4 import Q_ID, Q_STACK, Q_TESTS, _q_entry, _q_ledger
    testing_config = p.mod("testing_config")  # the home's
    heal = p.tmp / "heal-state"
    heal.mkdir()
    (heal / "RED_Q").write_text("x")
    probe = p.tmp / "probe"  # the publication's frame hands the suite no test variables: fixed paths
    tests = Q_TESTS.replace('os.environ["PROBE"]', repr(str(probe))).replace('os.environ["HEAL_STATE"]',
                                                                              repr(str(heal)))
    armed = {"checks": {"quarantine": True}} if "quarantine" in testing_config.CHECK_FLAGS else {}
    # the worker's `code.py` shadows the stdlib under `python -m` (cwd on sys.path): pytest's own script
    stack = {**Q_STACK, "runner": [str(Path(sys.executable).parent / "pytest"), *Q_STACK["runner"][3:]]}
    cfg = {"stacks": {"app": stack}, "red_ids": [{"stack": "app", "narrow": True}], **armed}
    for rel, text in {"pytest.ini": "[pytest]\n", "app_tests/test_q.py": tests, "app/code.py": "x = 1\n",
                      "docs/process/testing.local.json": json.dumps(cfg)}.items():
        (p.wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (p.wt / rel).write_text(text)
    _git(p.wt, "add", "-A")
    _git(p.wt, "commit", "-q", "-m", "the quarantined test, before the work")
    _git(p.wt, "push", "-q", "--no-verify", "origin", BRANCH)
    (p.home / ".git/process-quarantine.json").write_text(json.dumps({"entries": [_q_entry()]}))
    p.launch_worker(files={"app/code.py": "x = 2\n"})
    r = p.tick(env={"PYTEST_ADDOPTS": "", "PYTHONPATH": "",
                    "PYTEST_PLUGINS": "", "PYTHONDONTWRITEBYTECODE": "1"})
    proofs = p.proofs()
    assert len(proofs) == 1 and proofs[0]["verdict"] == "red", (proofs, r.stdout[-3000:], r.stderr[-3000:])
    assert probe.exists() and "t suite" in probe.read_text(), (proofs, r.stderr[-3000:])
    assert "red only from quarantined tests" not in r.stdout + r.stderr, r.stderr[-3000:]
    stamps = Path(_git(p.wt, "rev-parse", "--path-format=absolute", "--git-path", "process-push-ok"))
    assert not stamps.exists() or stamps.read_text().strip() == "", stamps.read_text()
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert not [e for e in _q_ledger(p.home) if e.get("event") == "suppressed"]
    ep = p.mod("execute_publish")
    line = type("L", (), {"remote_ref": "refs/heads/x", "remote_sha": "a" * 40, "local_sha": "b" * 40})
    ctx = {"ref": "refs/heads/x", "old": "a" * 40, "new": "b" * 40}
    assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": "suppressed", "suppressed": [Q_ID]})[0] \
        != "green"


def _foreign_report_cannot_mask_the_current_workers_block(project, case):
    """[R] v2.142 AC-15 (plan review round 1, finding 3): a controller-published execute B
    reported its own `blocked`; another run A's non-blocking worker line stands in the same
    second ahead of it in file order (or later, naming A's run). `steward_held` holds: a
    line of another `run_id` is skipped, and a same-epoch tie that holds a `blocked` holds
    (the case without ids isolates the tie rule; the later foreign line the id skip)."""
    p = project()
    ep, report = p.mod("execute_publish"), p.mod("report")
    a_id, b_id = "a" * 32, "b" * 32
    started = int(time.time()) - 10
    rec = {"branch": BRANCH, "issue": 7, "phase": "execute", "started": started, "run_id": b_id,
           "publisher": "controller", "invocation": "i" * 32, "worktree": str(p.wt)}

    def line(state: str, epoch: int, run_id: str | None) -> dict:
        return {"worker": BRANCH, "branch": BRANCH, "phase": "execute", "state": state, "epoch": epoch,
                "note": "", "model": "m", "issue": 7, **({"run_id": run_id} if run_id else {})}
    t = started + 2
    rows = {"same-second-foreign-first": [line("idle", t, a_id), line("blocked", t, b_id)],
            "later-foreign-run": [line("blocked", t, b_id), line("idle", t + 1, a_id)],
            "same-second-idless": [line("idle", t, None), line("blocked", t, None)]}[case]
    for row in rows:
        report.append_report(p.home, row)
    assert ep.steward_held(p.home, rec) == "the worker reported blocked", f"RED: {case} masks B's block"


def test_foreign_same_second_report_cannot_mask_the_current_workers_block(project):
    """AC-15: A's line first in file order, B's `blocked` in the same second."""
    _foreign_report_cannot_mask_the_current_workers_block(project, "same-second-foreign-first")


def test_later_foreign_run_cannot_mask_the_current_workers_block(project):
    """AC-15's id skip: A's line a second later, naming A's run."""
    _foreign_report_cannot_mask_the_current_workers_block(project, "later-foreign-run")


def test_same_second_idless_tie_holds_the_block(project):
    """AC-15's tie rule: two id-less lines in one second, the `blocked` second in file order."""
    _foreign_report_cannot_mask_the_current_workers_block(project, "same-second-idless")


def test_same_second_steward_hold_survives_start(project):
    """[R] v2.142 guard (round 2, finding 1; green on the base): a `blocked --by steward` line in
    the start second of a foreground execute keeps publication held — `started` is never
    shifted (C5a is a read-time rule), so `steward_held` sees exactly the base's lines."""
    p = project()
    ep, report = p.mod("execute_publish"), p.mod("report")
    rec = p.launch_worker()
    started = int(rec["started"])
    report.append_report(p.home, {"worker": BRANCH, "branch": BRANCH, "phase": "plan", "state": "blocked",
                                  "by": "steward", "epoch": started, "note": "Firm hold", "model": "m", "issue": 7})
    for run in (rec, {**rec, "run_id": "b" * 32}):  # a record from before the run id, and one with it
        assert (ep.steward_held(p.home, run) or "").startswith("a steward hold is open"), run.get("run_id")
